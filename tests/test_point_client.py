from pathlib import Path
import importlib.util
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4


class PointClientEntryPointTests(TestCase):
    def test_module_entry_point_exists(self):
        path = Path(__file__).resolve().parents[1] / "point_client" / "__main__.py"
        self.assertTrue(path.is_file(), "The point-client CLI is missing")


@skipUnless(importlib.util.find_spec("tenacity") and importlib.util.find_spec("httpx"),
            "Install the point client dependencies first")
class PointClientTests(TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.path = Path(temporary) / "point.sqlite3"

    def store(self):
        from point_client.store import Store

        return self.enterContext(Store(self.path, "A"))

    def central(self, handler):
        import httpx

        from point_client.client import Central

        http = self.enterContext(httpx.Client(
            base_url="http://central.test",
            transport=httpx.MockTransport(handler),
        ))
        return Central(http)

    def seed(self, store):
        from common.families import Family

        store.refresh("R001", [
            Family(id="F001", point_id="A", household_size=3),
            Family(id="F002", point_id="A", household_size=5),
        ])

    def test_offline_records_survive_reopen_and_preserve_identity(self):
        from point_client.store import Store, StoreError

        with Store(self.path, "A") as store:
            self.seed(store)
            original = store.record("F001", [{"code": "FOOD", "quantity": 1}])
            self.assertEqual(original.status, "pending")
        with Store(self.path, "A") as store:
            self.assertEqual(store.pending(), [original])
            self.assertEqual(store.find_family("F001").household_size, 3)
            second = store.record("F002", [{"code": "FOOD", "quantity": 1}])
            self.assertEqual(second.handout.local_seq, original.handout.local_seq + 1)
            with self.assertRaises(StoreError):
                store.record("F001", [{"code": "FOOD", "quantity": 1}])
        with self.assertRaises(StoreError):
            Store(self.path, "B")

    def test_online_retries_use_the_persisted_key_and_payload(self):
        import httpx

        store = self.store()
        self.seed(store)
        row = store.record("F001", [{"code": "FOOD", "quantity": 1}])
        requests = []
        handout_id = str(uuid4())

        def upload(request):
            self.assertEqual(request.url.path, "/distribution/handouts")
            self.assertEqual(store.pending(), [row])
            requests.append((request.headers["Idempotency-Key"], request.content))
            if len(requests) == 1:
                return httpx.Response(503)
            if len(requests) == 2:
                raise httpx.ReadTimeout("Reply lost", request=request)
            return httpx.Response(200, json={"handout_id": handout_id})

        result = self.central(upload).submit(store, row)
        self.assertEqual((result.status, result.handout_id), ("synced", handout_id))
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests, [requests[0]] * 3)
        self.assertEqual(requests[0][0], row.key)

    def test_transport_exhaustion_keeps_pending_and_sync_reconciles_outcomes(self):
        import httpx

        from point_client.client import CentralError

        store = self.store()
        self.seed(store)
        first = store.record("F001", [{"code": "FOOD", "quantity": 1}])
        second = store.record("F002", [{"code": "FOOD", "quantity": 1}])
        outages = []

        def offline(request):
            outages.append(request)
            raise httpx.ConnectError("Offline", request=request)

        with self.assertRaises(CentralError):
            self.central(offline).submit(store, first)
        self.assertEqual(len(outages), 3)
        self.assertEqual(store.pending(), [first, second])

        accepted_id = str(uuid4())

        def sync(request):
            self.assertEqual(request.url.path, "/distribution/sync")
            items = json.loads(request.content)["items"]
            self.assertEqual([item["key"] for item in items], [first.key, second.key])
            return httpx.Response(200, json={"results": [
                {"index": 0, "key": first.key, "status": "replayed", "handout_id": accepted_id},
                {"index": 1, "key": second.key, "status": "conflict", "reason": "already_received"},
            ]})

        self.assertEqual(self.central(sync).sync(store), 2)
        self.assertEqual(store.pending(), [])
        self.assertEqual([(entry.status, entry.reason) for entry in store.records()],
                         [("synced", None), ("conflict", "already_received")])

    def test_wrong_sync_key_cannot_clear_local_record(self):
        import httpx

        from point_client.client import CentralError

        store = self.store()
        self.seed(store)
        row = store.record("F001", [{"code": "FOOD", "quantity": 1}])
        central = self.central(lambda request: httpx.Response(200, json={"results": [
            {"index": 0, "key": str(uuid4()), "status": "created", "handout_id": str(uuid4())},
        ]}))
        with self.assertRaises(CentralError):
            central.sync(store)
        self.assertEqual(store.pending(), [row])

    def test_refresh_loads_every_page_and_supports_offline_lookup(self):
        import httpx

        store = self.store()

        def download(request):
            if request.url.path == "/distribution/rounds/current":
                return httpx.Response(200, json={"id": "R001", "label": "Demo", "is_open": True})
            if request.url.path == "/registry/families/F003":
                return httpx.Response(200, json={"id": "F003", "point_id": "B", "household_size": 2})
            if request.url.params["offset"] == "0":
                return httpx.Response(200, json={
                    "families": [{"id": "F001", "point_id": "A", "household_size": 3}],
                    "next_offset": 1,
                })
            return httpx.Response(200, json={
                "families": [{"id": "F002", "point_id": "A", "household_size": 4}],
                "next_offset": None,
            })

        central = self.central(download)
        self.assertEqual(central.refresh(store), (2, "R001"))
        self.assertEqual(central.fetch_family(store, "F003").point_id, "B")
        self.assertEqual(store.find_family("F002").household_size, 4)
        self.assertEqual(store.record("F003", [{"code": "FOOD", "quantity": 1}]).handout.point_id, "A")

    def test_online_conflict_has_one_attempt_and_is_saved(self):
        import httpx

        store = self.store()
        self.seed(store)
        record = store.record("F001", [{"code": "FOOD", "quantity": 1}])
        calls = []

        def reject(request):
            calls.append(request)
            return httpx.Response(409, json={"detail": {"reason": "already_received"}})

        updated = self.central(reject).submit(store, record)
        self.assertEqual((updated.status, updated.reason), ("conflict", "already_received"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(store.pending(), [])
