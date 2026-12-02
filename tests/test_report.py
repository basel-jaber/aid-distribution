import json
import os
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from postgres_fixture import isolated_postgres


TEST_DSN = os.environ.get("REPORT_TEST_DATABASE_URL")


@skipUnless(TEST_DSN, "Set REPORT_TEST_DATABASE_URL to a disposable PostgreSQL database")
class ReportTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import httpx

        from report import main

        self.connect = self.enterContext(isolated_postgres(TEST_DSN))
        self.enterContext(patch.object(main, "connect", self.connect, create=True))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test",
        ))

    def create_handout(self, family="F001", point="A", *, from_sync=False, items=None):
        from distribution.handouts import record_handout
        from distribution.models import HandoutIn

        handout = HandoutIn.model_validate({
            "family_id": family, "point_id": point, "round_id": "R001",
            "items": items or [{"code": "FOOD", "quantity": 2}],
            "local_seq": 1, "ts": "2026-11-24T10:00:00+02:00",
        })
        with self.connect() as connection:
            return record_handout(connection, handout, uuid4(), from_sync=from_sync)

    def outbox(self):
        with self.connect() as connection:
            return connection.execute(
                "SELECT event_type, published_at FROM outbox ORDER BY event_type"
            ).fetchall()

    def deliver(self, message, channel=None):
        from report import consumer

        broker_channel = channel if channel is not None else Mock()
        properties = message["properties"]
        with patch.object(consumer, "connect", self.connect):
            consumer.consume_delivery(broker_channel, Mock(delivery_tag=1), properties, message["body"])
        return broker_channel

    async def test_report_routes_are_documented(self):
        openapi = (await self.client.get("/openapi.json")).json()["paths"]
        self.assertIn("/stock/{point_id}", openapi)
        self.assertIn("/reports/round/{round_id}", openapi)

    async def test_broker_failure_leaves_event_pending_and_duplicate_delivery_decrements_once(self):
        from pika.exceptions import NackError

        from distribution import relay

        self.assertEqual(self.create_handout().status_code, 201)
        publisher = Mock()
        with patch.object(relay, "connect", self.connect):
            publisher.basic_publish.side_effect = NackError([])
            with self.assertRaises(NackError):
                relay.publish_next(publisher)
            self.assertEqual(self.outbox(), [("handout.recorded", None)])
            publisher.basic_publish.side_effect = None
            self.assertTrue(relay.publish_next(publisher))
            self.assertFalse(relay.publish_next(publisher))

        self.assertIsNotNone(self.outbox()[0][1])
        message = publisher.basic_publish.call_args.kwargs
        self.assertTrue(message["mandatory"])
        self.assertEqual(message["properties"].delivery_mode, 2)
        self.assertLess(len(message["body"]), 1024)
        before = (await self.client.get("/stock/A")).json()
        self.assertEqual(before["items"][0]["remaining_quantity"], 100)

        channel = Mock()

        def verify_committed_before_ack(*, delivery_tag):
            with self.connect() as connection:
                (issued,) = connection.execute(
                    "SELECT issued_quantity FROM stock WHERE point_id = 'A' AND item_code = 'FOOD'"
                ).fetchone()
            self.assertEqual(issued, 2)

        channel.basic_ack.side_effect = verify_committed_before_ack
        self.deliver(message, channel)
        self.deliver(message, channel)
        self.assertEqual(channel.basic_ack.call_count, 2)
        after = (await self.client.get("/stock/A")).json()
        self.assertEqual(after["items"][0]["remaining_quantity"], 98)
        summary = (await self.client.get("/reports/round/R001")).json()
        self.assertEqual(summary["accepted_total"], 1)

    async def test_conflict_is_reported_without_charging_second_point_and_shortage_is_visible(self):
        from distribution import relay

        self.assertEqual(self.create_handout(items=[{"code": "FOOD", "quantity": 101}]).status_code, 201)
        self.assertEqual(self.create_handout(point="B", from_sync=True).status_code, 409)

        publisher = Mock()
        with patch.object(relay, "connect", self.connect):
            self.assertTrue(relay.publish_next(publisher))
            self.assertTrue(relay.publish_next(publisher))
        for call in publisher.basic_publish.call_args_list:
            self.deliver(call.kwargs)

        stock_a = (await self.client.get("/stock/A")).json()["items"][0]
        stock_b = (await self.client.get("/stock/B")).json()["items"][0]
        self.assertEqual(stock_a["shortage_quantity"], 1)
        self.assertEqual(stock_b["remaining_quantity"], 100)
        result = await self.client.get("/reports/round/R001")
        self.assertEqual(result.json()["accepted_by_point"], [{"point_id": "A", "accepted_count": 1}])
        self.assertEqual(result.json()["conflicts"][0]["point_id"], "B")
        self.assertEqual((await self.client.get("/stock/Z")).status_code, 404)
        self.assertEqual((await self.client.get("/reports/round/R099")).status_code, 404)

    async def test_invalid_event_is_rejected_and_largest_event_is_under_one_kilobyte(self):
        from pika import BasicProperties

        from distribution import relay

        self.assertEqual(self.create_handout(items=[
            {"code": f"LONG_ITEM_CODE_{number}", "quantity": 999} for number in range(8)
        ]).status_code, 201)
        publisher = Mock()
        with patch.object(relay, "connect", self.connect):
            self.assertTrue(relay.publish_next(publisher))
        message = publisher.basic_publish.call_args.kwargs
        body = json.loads(message["body"])
        body.update(family_id="F12345678", point_id="A123456789012345", round_id="R12345678")
        body["ts"] = "2026-11-24T10:00:00.999999+02:00"
        self.assertLess(len(relay.encode_event(body)), 1024)
        rejected = self.deliver({"properties": BasicProperties(type="handout.recorded"), "body": b"{}"})
        rejected.basic_reject.assert_called_once_with(delivery_tag=1, requeue=False)
        rejected.basic_ack.assert_not_called()

    async def test_consumer_does_not_ack_a_rolled_back_report_update(self):
        from psycopg import OperationalError

        from distribution import relay
        from report import consumer

        self.assertEqual(self.create_handout().status_code, 201)
        publisher = Mock()
        with patch.object(relay, "connect", self.connect):
            self.assertTrue(relay.publish_next(publisher))
        message = publisher.basic_publish.call_args.kwargs
        channel = Mock()
        apply = consumer.apply_event

        def interrupt_after_writes(connection, event_type, event):
            apply(connection, event_type, event)
            raise OperationalError("Interrupted transaction")

        with patch.object(consumer, "apply_event", side_effect=interrupt_after_writes):
            with self.assertRaises(OperationalError):
                self.deliver(message, channel)
        channel.basic_ack.assert_not_called()
        before = (await self.client.get("/stock/A")).json()
        self.assertEqual(before["items"][0]["remaining_quantity"], 100)

        self.deliver(message, channel)
        channel.basic_ack.assert_called_once_with(delivery_tag=1)
        after = (await self.client.get("/stock/A")).json()
        self.assertEqual(after["items"][0]["remaining_quantity"], 98)
