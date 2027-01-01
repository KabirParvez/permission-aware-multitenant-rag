import json
import unittest
from unittest.mock import patch

import httpx

from app.auth import SupabaseAuthorizer
from app.embeddings import EmbeddingError, QueryValidationError, prepare_query
from app.main import app

TENANT = "20000000-0000-4000-8000-000000000001"
OTHER = "20000000-0000-4000-8000-000000000002"
USER = "10000000-0000-4000-8000-000000000001"
DOC = "30000000-0000-4000-8000-000000000001"
CHUNK = "40000000-0000-4000-8000-000000000001"
SEARCH = f"/tenants/{TENANT}/search"
ACCESS = f"/tenants/{TENANT}/documents/{DOC}/access"
HEADERS = {"Authorization": "Bearer fixture-token"}
VECTOR = [1.0] + [0.0] * 383


class RetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.role = "member"
        self.member = True
        self.rpc_status = 200
        self.requests = []
        self.rows = [{
            "tenant_id": TENANT, "document_id": DOC, "chunk_id": CHUNK,
            "filename": "fixture.pdf", "content": "Breakfast is served at seven.",
            "source_page": 2, "source_method": "pdf_text", "token_count": 6,
            "chunk_index": 0, "similarity": 0.85,
        }]
        self.access_rows = [{"document_id": DOC, "access_level": "restricted", "granted_count": 1}]

        def mock(request: httpx.Request):
            self.requests.append(request)
            assert request.headers["authorization"] == "Bearer fixture-token"
            if request.url.path == "/auth/v1/user":
                return httpx.Response(200, json={"id": USER})
            if request.url.path == "/rest/v1/memberships":
                return httpx.Response(200, json=[{"tenant_id": TENANT, "user_id": USER, "role": self.role}] if self.member else [])
            if request.url.path == "/rest/v1/rpc/search_chunks":
                return httpx.Response(self.rpc_status, json=self.rows)
            if request.url.path == "/rest/v1/rpc/set_document_access":
                return httpx.Response(self.rpc_status, json=self.access_rows)
            raise AssertionError(request.url)

        authorizer = SupabaseAuthorizer("http://127.0.0.1:56421", "fixture-key", httpx.MockTransport(mock))
        patcher = patch("app.main.get_authorizer", return_value=authorizer)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("app.main.prepare_query", return_value=VECTOR)
        self.embedding = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_member_search_user_scoped(self):
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": " When is breakfast? ", "top_k": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["matches"], self.rows)
        self.embedding.assert_called_once_with("When is breakfast?")
        payload = json.loads(self.requests[-1].content)
        self.assertEqual(payload, {"p_tenant_id": TENANT, "p_query": VECTOR, "p_limit": 1, "p_min_similarity": 0.3})
        self.assertNotIn("embedding", response.json()["matches"][0])
        self.assertNotIn("query", response.json())

    async def test_no_bearer(self):
        response = await self.client.post(SEARCH, json={"query": "test"})
        self.assertEqual(response.status_code, 401)
        self.embedding.assert_not_called()
        self.assertEqual(self.requests, [])

    async def test_non_member_denied_before_embedding(self):
        self.member = False
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": "test"})
        self.assertEqual(response.status_code, 403)
        self.embedding.assert_not_called()
        self.assertEqual(len(self.requests), 2)

    async def test_foreign_url_scope(self):
        response = await self.client.post(f"/tenants/{OTHER}/search", headers=HEADERS, json={"query": "test"})
        self.assertEqual(response.status_code, 403)
        self.embedding.assert_not_called()

    async def test_invalid_request_values(self):
        for payload in ({"query": " "}, {"query": "a"*2001}, {"query": "yes", "top_k": 21},
                        {"query": "yes", "top_k": True}, {"query": "yes", "min_similarity": 1.1},
                        {"query": "yes", "tenant_id": OTHER}, {"query": "yes", "user_id": USER}):
            response = await self.client.post(SEARCH, headers=HEADERS, json=payload)
            self.assertEqual(response.status_code, 422, payload.keys())
        self.embedding.assert_not_called()

    async def test_oversized_json(self):
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": "x"*20000})
        self.assertEqual(response.status_code, 413)
        self.embedding.assert_not_called()

    async def test_bad_json_and_media(self):
        response = await self.client.post(SEARCH, headers={**HEADERS, "Content-Type": "application/json"}, content=b"{")
        self.assertEqual(response.status_code, 422)
        response = await self.client.post(SEARCH, headers=HEADERS, content=b"text")
        self.assertEqual(response.status_code, 415)
        self.embedding.assert_not_called()

    async def test_empty_matches_are_valid(self):
        self.rows = []
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": "test"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["matches"], [])

    async def test_embedding_fails_closed(self):
        self.embedding.side_effect = EmbeddingError("not available")
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": "test"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(len(self.requests), 2)

    async def test_long_query_token_rejection(self):
        self.embedding.side_effect = QueryValidationError("too many tokens")
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": "test"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(len(self.requests), 2)

    async def test_revocation_at_rpc(self):
        self.rpc_status = 403
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": "test"})
        self.assertEqual(response.status_code, 403)

    async def test_foreign_result_fails_closed(self):
        self.rows[0]["tenant_id"] = OTHER
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": "test"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("fixture.pdf", response.text)

    async def test_result_below_threshold_fails_closed(self):
        self.rows[0]["similarity"] = 0.2
        response = await self.client.post(SEARCH, headers=HEADERS, json={"query": "test"})
        self.assertEqual(response.status_code, 503)

    async def test_admin_grants_access(self):
        self.role = "admin"
        response = await self.client.put(ACCESS, headers=HEADERS,
            json={"access_level": "restricted", "allowed_user_ids": [USER]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["granted_count"], 1)
        self.assertEqual(json.loads(self.requests[-1].content), {"p_tenant_id": TENANT, "p_document_id": DOC,
            "p_access_level": "restricted", "p_allowed_user_ids": [USER]})
        self.embedding.assert_not_called()

    async def test_member_cannot_edit_access(self):
        response = await self.client.put(ACCESS, headers=HEADERS, json={"access_level": "tenant"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(self.requests), 2)

    async def test_acl_validation(self):
        self.role = "admin"
        for payload in ({"access_level": "tenant", "allowed_user_ids": [USER]},
                        {"access_level": "restricted", "allowed_user_ids": [USER, USER]},
                        {"access_level": "restricted", "allowed_user_ids": ["not-uuid"]},
                        {"access_level": "tenant", "publication_status": "published"}):
            response = await self.client.put(ACCESS, headers=HEADERS, json=payload)
            self.assertEqual(response.status_code, 422, payload)
        self.assertEqual(len(self.requests), 8)

    async def test_access_foreign_document_denied_by_rpc(self):
        self.role = "admin"
        self.rpc_status = 403
        response = await self.client.put(ACCESS, headers=HEADERS, json={"access_level": "tenant"})
        self.assertEqual(response.status_code, 403)


class QueryPreparationTests(unittest.TestCase):
    def test_prepare_query_enforces_length(self):
        class FakeEmbedder:
            class Tokenizer:
                def count(self, text):
                    return len(text.split())
            tokenizer = Tokenizer()
            def embed_query(self, text):
                return VECTOR
        self.assertEqual(prepare_query("one two", FakeEmbedder()), VECTOR)
        for text in ("", "word "*257):
            with self.assertRaises(QueryValidationError):
                prepare_query(text, FakeEmbedder())
