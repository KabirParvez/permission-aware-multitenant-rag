import hashlib
import unittest
from unittest.mock import patch

import httpx

from app.auth import SupabaseAuthorizer
from app.embeddings import EmbeddingError
from app.main import app

TENANT = "20000000-0000-4000-8000-000000000001"
USER = "10000000-0000-4000-8000-000000000001"
DOC = "30000000-0000-4000-8000-000000000001"
PATH = f"/tenants/{TENANT}/documents"
HEADERS = {"Authorization": "Bearer fixture-token", "X-Filename": "fixture.txt"}
FILE = b"Fictional restaurant breakfast is at seven."


class PersistentIngestionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.role = "admin"
        self.revoked = False
        self.existing = False
        self.requests = []
        def mock(request: httpx.Request):
            self.requests.append(request)
            assert request.headers["authorization"] == "Bearer fixture-token"
            if request.url.path == "/auth/v1/user":
                return httpx.Response(200, json={"id": USER})
            if request.url.path == "/rest/v1/memberships":
                return httpx.Response(200, json=[{"tenant_id": TENANT, "user_id": USER, "role": self.role}])
            if request.url.path == "/rest/v1/rpc/ingest_document":
                if self.revoked:
                    return httpx.Response(403)
                return httpx.Response(200, json=[{"document_id": DOC, "created": not self.existing, "chunk_count": 1}])
            raise AssertionError(request.url)
        authorizer = SupabaseAuthorizer("http://127.0.0.1:56421", "fixture-key", httpx.MockTransport(mock))
        patcher = patch("app.main.get_authorizer", return_value=authorizer)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("app.main.prepare_chunks", return_value=[{
            "content": FILE.decode(), "source_page": None, "source_method": "text",
            "token_count": 7, "embedding": [1.0] + [0.0]*383,
        }])
        self.embedding = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_admin_ingests_and_rpc_uses_user_token(self):
        result = await self.client.post(PATH, headers=HEADERS, content=FILE)
        self.assertEqual(result.status_code, 201)
        self.assertTrue(result.json()["persisted"])
        self.assertEqual(result.json()["publication_status"], "draft")
        self.assertEqual(result.headers["cache-control"], "no-store")
        import json
        body = json.loads(self.requests[-1].content)
        self.assertEqual(body["p_tenant_id"], TENANT)
        self.assertEqual(body["p_content_sha256"], hashlib.sha256(FILE).hexdigest())
        self.assertEqual(len(body["p_chunks"][0]["embedding"]), 384)
        self.assertNotIn("publication_status", body)

    async def test_duplicate_response(self):
        self.existing = True
        result = await self.client.post(PATH, headers=HEADERS, content=FILE)
        self.assertEqual(result.status_code, 200)
        self.assertFalse(result.json()["created"])

    async def test_member_denied_before_embedding_or_rpc(self):
        self.role = "member"
        result = await self.client.post(PATH, headers=HEADERS, content=FILE)
        self.assertEqual(result.status_code, 403)
        self.embedding.assert_not_called()
        self.assertEqual(len(self.requests), 2)

    async def test_unauthenticated_denied(self):
        result = await self.client.post(PATH, headers={"X-Filename": "fixture.txt"}, content=FILE)
        self.assertEqual(result.status_code, 401)
        self.assertEqual(self.requests, [])

    async def test_missing_model_does_not_persist(self):
        self.embedding.side_effect = EmbeddingError("model missing")
        result = await self.client.post(PATH, headers=HEADERS, content=FILE)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(len(self.requests), 2)

    async def test_revocation_at_database_denies_commit(self):
        self.revoked = True
        result = await self.client.post(PATH, headers=HEADERS, content=FILE)
        self.assertEqual(result.status_code, 403)


if __name__ == "__main__":
    unittest.main()
