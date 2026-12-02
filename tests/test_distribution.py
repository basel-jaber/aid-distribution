import asyncio
import json
import os
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from postgres_fixture import isolated_postgres


TEST_DSN = os.environ.get("DISTRIBUTION_TEST_DATABASE_URL")


def handout(family_id="F001", point_id="A", round_id="R001"):
    return {
        "family_id": family_id,
        "point_id": point_id,
        "round_id": round_id,
        "items": [{"code": "FOOD", "quantity": 1}],
        "ts": "2026-11-24T10:00:00+02:00",
        "local_seq": 1,
    }


def item(payload, key=None):
    return {"key": key or str(uuid4()), "handout": payload}


@skipUnless(TEST_DSN, "Set DISTRIBUTION_TEST_DATABASE_URL to a disposable PostgreSQL database")
class DistributionTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import httpx

        from distribution import main

        self.connect = self.enterContext(isolated_postgres(TEST_DSN))

        self.enterContext(patch.object(main, "connect", self.connect, create=True))
        for name in ("first", "second"):
            client = await self.enterAsyncContext(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url=f"http://{name}",
            ))
            setattr(self, name, client)

    async def post_handout(self, client, payload, key):
        return await client.post("/handouts", json=payload, headers={"Idempotency-Key": key})

    def events(self):
        with self.connect() as connection:
            return connection.execute(
                "SELECT event_type, event_id, payload FROM outbox ORDER BY event_type"
            ).fetchall()

    async def test_simultaneous_distinct_keys_for_same_entitlement(self):
        attempts = [(handout(), str(uuid4())), (handout(point_id="B"), str(uuid4()))]
        replies = await asyncio.gather(
            self.post_handout(self.first, *attempts[0]),
            self.post_handout(self.second, *attempts[1]),
        )
        self.assertEqual(sorted(reply.status_code for reply in replies), [201, 409])
        winner = next(index for index, reply in enumerate(replies) if reply.status_code == 201)
        accepted = replies[winner].json()
        replay = await self.post_handout(self.second, *attempts[winner])
        self.assertEqual((replay.status_code, replay.json()), (200, accepted))

        changed = {**attempts[winner][0], "local_seq": 2}
        reused_key = await self.post_handout(self.second, changed, attempts[winner][1])
        self.assertEqual(reused_key.status_code, 409)
        self.assertEqual(reused_key.json()["detail"]["reason"], "idempotency_key_reused")

        with self.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM handouts").fetchone()[0], 1)
        [(kind, event_id, event)] = self.events()
        self.assertEqual(kind, "handout.recorded")
        self.assertEqual(event["event_id"], str(event_id))
        self.assertEqual(event["handout_id"], accepted["handout_id"])
        self.assertLess(len(json.dumps(event).encode("utf-8")), 1024)

    async def test_concurrent_retries_with_the_same_key(self):
        key = str(uuid4())
        replies = await asyncio.gather(
            self.post_handout(self.first, handout(), key),
            self.post_handout(self.second, handout(), key),
        )
        self.assertEqual(sorted(reply.status_code for reply in replies), [200, 201])
        self.assertEqual(replies[0].json(), replies[1].json())
        self.assertEqual(len(self.events()), 1)

    async def test_outbox_failure_rolls_back_receipt_and_handout(self):
        from psycopg.errors import CheckViolation

        from distribution.handouts import record_handout
        from distribution.models import HandoutIn

        request = HandoutIn.model_validate(handout())
        key = uuid4()
        with self.connect() as connection:
            connection.execute("ALTER TABLE outbox ADD CONSTRAINT reject_event CHECK (false)")
        with self.assertRaises(CheckViolation), self.connect() as connection:
            record_handout(connection, request, key)
        with self.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM handouts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM idempotency_keys").fetchone()[0], 0)
            connection.execute("ALTER TABLE outbox DROP CONSTRAINT reject_event")
        reply = await self.post_handout(self.second, handout(), str(key))
        self.assertEqual(reply.status_code, 201)
        self.assertEqual(len(self.events()), 1)

    async def test_sync_keeps_results_in_order_and_records_one_conflict_event(self):
        first = await self.post_handout(self.first, handout(), str(uuid4()))
        self.assertEqual(first.status_code, 201)
        duplicate = item(handout(point_id="B"))
        rejected_online = await self.post_handout(self.first, duplicate["handout"], duplicate["key"])
        self.assertEqual(rejected_online.status_code, 409)

        new = item(handout(family_id="F003", point_id="B"))
        wrong_family = item(handout(family_id="F099"))
        bad = {"key": str(uuid4()), "handout": {"family_id": "F002"}}
        batch = {"items": [new, duplicate, bad, wrong_family]}
        first_sync = await self.second.post("/sync", json=batch)
        self.assertEqual(first_sync.status_code, 200)
        results = first_sync.json()["results"]
        self.assertEqual([row["status"] for row in results], ["created", "conflict", "invalid", "invalid"])
        self.assertEqual([row["key"] for row in results], [new["key"], duplicate["key"], bad["key"], wrong_family["key"]])
        self.assertEqual(results[1]["handout_id"], first.json()["handout_id"])
        retry = await self.first.post("/sync", json=batch)
        self.assertEqual([row["status"] for row in retry.json()["results"]], ["replayed", "conflict", "invalid", "invalid"])
        self.assertEqual(retry.json()["results"][0]["handout_id"], results[0]["handout_id"])
        self.assertEqual([kind for kind, _, _ in self.events()],
                         ["handout.conflict", "handout.recorded", "handout.recorded"])

    async def test_round_reads_and_sync_of_a_known_closed_round(self):
        current = await self.first.get("/rounds/current")
        self.assertEqual(current.json()["id"], "R001")
        self.assertEqual((await self.first.get("/handouts?round_id=R001")).json(), [])
        with self.connect() as connection:
            connection.execute("UPDATE rounds SET is_open = false WHERE id = 'R001'")
        self.assertEqual((await self.second.get("/rounds/current")).status_code, 404)
        direct = await self.post_handout(self.first, handout(), str(uuid4()))
        self.assertEqual(direct.json()["detail"]["reason"], "round_closed")
        sync = await self.second.post("/sync", json={"items": [item(handout())]})
        self.assertEqual(sync.json()["results"][0]["status"], "created")
        records = await self.first.get("/handouts?round_id=R001")
        self.assertEqual(records.json()[0]["family_id"], "F001")
        self.assertEqual(records.json()[0]["id"], sync.json()["results"][0]["handout_id"])

    async def test_sync_can_retry_after_only_part_of_a_batch_was_committed(self):
        from psycopg import OperationalError

        from distribution import main

        batch = {"items": [item(handout()), item(handout(family_id="F002"))]}
        with patch.object(main, "connect", side_effect=[self.connect(), OperationalError("offline")]):
            partial_failure = await self.first.post("/sync", json=batch)
        self.assertEqual(partial_failure.status_code, 503)
        self.assertEqual(len(self.events()), 1)

        retried = await self.second.post("/sync", json=batch)
        self.assertEqual([row["status"] for row in retried.json()["results"]], ["replayed", "created"])
        self.assertEqual(len(self.events()), 2)
