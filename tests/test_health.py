import unittest

import httpx

from app.main import app


class FoundationApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_liveness_is_explicitly_embeddings_stage(self):
        response = await self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "stage": "embeddings"})

    async def test_no_unauthenticated_document_api_exists_yet(self):
        for path in ("/documents", "/retrieve", "/query", "/admin"):
            self.assertEqual((await self.client.get(path)).status_code, 404, path)
            self.assertEqual((await self.client.post(path, json={})).status_code, 404, path)

    async def test_openapi_describes_health(self):
        response = await self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200)
        self.assertIn("/health", response.json()["paths"])


if __name__ == "__main__":
    unittest.main()
