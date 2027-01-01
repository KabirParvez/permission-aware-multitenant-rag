import unittest
from unittest.mock import patch

import httpx

from app.auth import SupabaseAuthorizer, _is_public_key
from app.main import app

TENANT_A = "20000000-0000-4000-8000-000000000001"
TENANT_B = "20000000-0000-4000-8000-000000000002"
USER = "10000000-0000-4000-8000-000000000001"
PATH = f"/tenants/{TENANT_A}/documents/extract"
HEADERS = {"Authorization": "Bearer fixture-token", "X-Filename": "test.txt"}


class PublicKeyTests(unittest.TestCase):
    def test_reject_secret_config(self):
        self.assertFalse(_is_public_key("sb_secret_fake"))
        self.assertFalse(_is_public_key("e30.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.fake"))
        self.assertTrue(_is_public_key("e30.eyJyb2xlIjoiYW5vbiJ9.fake"))
        self.assertTrue(_is_public_key("sb_publishable_fixture"))
        self.assertFalse(_is_public_key("not-a-key"))


class IngestionApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.role = "admin"
        self.fail_auth = False
        self.fail_service = False

        def mock(request: httpx.Request):
            self.calls.append(request.url.path)
            assert request.headers["Authorization"] == "Bearer fixture-token"
            assert request.headers["apikey"] == "fixture-anon-key"
            if request.url.path == "/auth/v1/user":
                if self.fail_service:
                    return httpx.Response(503)
                if self.fail_auth:
                    return httpx.Response(401)
                return httpx.Response(200, json={"id": USER})
            if request.url.path == "/rest/v1/memberships":
                if request.url.params["tenant_id"] != "eq." + TENANT_A:
                    return httpx.Response(200, json=[])
                assert request.url.params["user_id"] == "eq." + USER
                return httpx.Response(200, json=[{"tenant_id": TENANT_A, "user_id": USER, "role": self.role}])
            raise AssertionError(request.url)

        authorizer = SupabaseAuthorizer("http://127.0.0.1:56421", "fixture-anon-key", httpx.MockTransport(mock))
        self.patch = patch("app.main.get_authorizer", return_value=authorizer)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_successful_admin_upload_preview(self):
        res = await self.client.post(PATH, headers=HEADERS, content=b"This is fictional.")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["sections"][0]["text"], "This is fictional.")
        self.assertFalse(res.json()["persisted"])
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertEqual(self.calls, ["/auth/v1/user", "/rest/v1/memberships"])

    async def test_missing_auth_does_not_read_body(self):
        async def body():
            raise AssertionError("untrusted body was read before auth")
            yield b""
        res = await self.client.post(PATH, headers={"X-Filename": "test.txt"}, content=body())
        self.assertEqual(res.status_code, 401)
        self.assertEqual(self.calls, [])

    async def test_duplicate_auth_headers_denied(self):
        res = await self.client.post(PATH, headers=[("Authorization", "Bearer fixture-token"), ("Authorization", "Bearer fixture-token"), ("X-Filename", "test.txt")], content=b"data")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(self.calls, [])

    async def test_invalid_token(self):
        self.fail_auth = True
        res = await self.client.post(PATH, headers=HEADERS, content=b"fixture")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(self.calls, ["/auth/v1/user"])

    async def test_member_denied(self):
        self.role = "member"
        res = await self.client.post(PATH, headers=HEADERS, content=b"fixture")
        self.assertEqual(res.status_code, 403)

    async def test_cross_tenant_admin_denied(self):
        res = await self.client.post(f"/tenants/{TENANT_B}/documents/extract", headers=HEADERS, content=b"fixture")
        self.assertEqual(res.status_code, 403)

    async def test_auth_service_failure_denied(self):
        self.fail_service = True
        res = await self.client.post(PATH, headers=HEADERS, content=b"fixture")
        self.assertEqual(res.status_code, 503)

    async def test_unsupported_file(self):
        res = await self.client.post(PATH, headers={**HEADERS, "X-Filename": "test.exe"}, content=b"fixture")
        self.assertEqual(res.status_code, 415)

    async def test_content_length_limit(self):
        res = await self.client.post(PATH, headers={**HEADERS, "Content-Length": str(11*1024*1024)}, content=b"fixture")
        self.assertEqual(res.status_code, 413)

    async def test_streaming_limit_without_content_length(self):
        async def body():
            yield b"x" * (6 * 1024 * 1024)
            yield b"x" * (6 * 1024 * 1024)
        res = await self.client.post(PATH, headers=HEADERS, content=body())
        self.assertEqual(res.status_code, 413)

    async def test_rejects_compressed_transport(self):
        res = await self.client.post(PATH, headers={**HEADERS, "Content-Encoding": "gzip"}, content=b"fixture")
        self.assertEqual(res.status_code, 415)


if __name__ == "__main__":
    unittest.main()
