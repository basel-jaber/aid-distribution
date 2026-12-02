import os
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

from postgres_fixture import isolated_postgres

TEST_DSN = os.environ.get("REGISTRY_TEST_DATABASE_URL")


@skipUnless(TEST_DSN, "Set REGISTRY_TEST_DATABASE_URL to a disposable PostgreSQL database")
class RegistryTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import fakeredis
        import httpx

        from registry import main

        self.cache = fakeredis.FakeRedis(decode_responses=True)
        connect = self.enterContext(isolated_postgres(TEST_DSN))
        self.enterContext(patch.object(main, "connect", connect))
        self.enterContext(patch.object(main, "cache", self.cache, create=True))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test",
        ))

    async def test_register_lookup_duplicate_and_invalid_family(self):
        family = {"id": "F005", "point_id": "A", "household_size": 3}
        created = await self.client.post("/families", json=family)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json(), family)
        self.assertEqual(created.headers["location"], "/families/F005")
        found = await self.client.get("/families/F005")
        self.assertEqual((found.status_code, found.json()), (200, family))
        self.assertEqual((await self.client.get("/families/F099")).status_code, 404)
        self.assertEqual((await self.client.post("/families", json=family)).status_code, 409)
        invalid = await self.client.post("/families", json={**family, "household_size": 0})
        self.assertEqual(invalid.status_code, 422)
        unknown_point = await self.client.post("/families", json={**family, "id": "F006", "point_id": "Z"})
        self.assertEqual(unknown_point.status_code, 422)

    async def test_point_pages_and_fallback_after_cache_outage(self):
        from redis.exceptions import ConnectionError

        url = "/families?point_id=A&limit=2"
        first = await self.client.get(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual([family["id"] for family in first.json()["families"]], ["F001", "F002"])
        self.assertIsNone(first.json()["next_offset"])
        self.assertEqual(len(self.cache.keys()), 1)
        other = await self.client.get("/families?point_id=B")
        self.assertEqual([family["id"] for family in other.json()["families"]], ["F003", "F004"])

        with patch.object(self.cache, "get", side_effect=ConnectionError("Redis offline")):
            with patch.object(self.cache, "setex", side_effect=ConnectionError("Redis offline")):
                family = {"id": "F005", "point_id": "A", "household_size": 3}
                self.assertEqual((await self.client.post("/families", json=family)).status_code, 201)
                fallback = await self.client.get(url)
                self.assertEqual(fallback.status_code, 200)
                self.assertEqual(fallback.json()["next_offset"], 2)

        refreshed = await self.client.get(url)
        self.assertEqual(refreshed.json()["next_offset"], 2)
        next_page = await self.client.get(f"{url}&offset=2")
        self.assertEqual(next_page.json()["families"], [family])
        self.assertIsNone(next_page.json()["next_offset"])


@skipUnless(os.environ.get("RUN_REGISTRY_CONTRACT_TESTS"), "Install Registry test dependencies first")
class RegistryContractTests(IsolatedAsyncioTestCase):
    async def test_family_routes_are_documented(self):
        import httpx

        from registry.main import app

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            spec = (await client.get("/openapi.json")).json()["paths"]
        self.assertIn("/families", spec)
        self.assertIn("201", spec["/families"]["post"]["responses"])
        self.assertIn("409", spec["/families"]["post"]["responses"])
        self.assertIn("404", spec["/families/{id}"]["get"]["responses"])
