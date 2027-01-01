"""Demo wrapper tests with fake fixture tokens. Real stack is verified in CI."""
import unittest
import httpx

from demo.fixtures import Fixture, Persona
from demo.server import make_demo

UNLOCK = "temporary-test-unlock-code"
USER_TOKEN = "synthetic-test-user-token"
T = "20000000-0000-4000-8000-000000000001"
FIXTURE = Fixture({T:"Harbor Suites"}, {"harbor-admin": Persona(
    "harbor-admin","Harbor administrator","admin",T,USER_TOKEN,"test-user")}, {})


class DemoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.site = make_demo(FIXTURE, UNLOCK)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.site),
                                        base_url="http://127.0.0.1:8765")
        self.addAsyncCleanup(self.client.aclose)

    async def test_page_assets_no_credentials_and_security_headers(self):
        for path in ("/","/demo.js","/demo.css"):
            r = await self.client.get(path)
            self.assertEqual(r.status_code, 200)
            self.assertNotIn(USER_TOKEN, r.text)
            self.assertNotIn(UNLOCK, r.text)
            self.assertEqual(r.headers["cache-control"],"no-store")
            self.assertIn("frame-ancestors 'none'",r.headers["content-security-policy"])
        self.assertIn("Permission-aware RAG",(await self.client.get("/")).text)

    async def test_unlock_real_token_channel_only(self):
        r = await self.client.post("/demo/session",headers={"Authorization":"Bearer "+UNLOCK},
            json={"persona":"harbor-admin"})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()["access_token"],USER_TOKEN)
        self.assertEqual(r.json()["persona"]["tenant_id"],T)
        self.assertNotIn(UNLOCK,r.text)

    async def test_unauthorized_unknown_and_injected_persona(self):
        for headers in ({},{"Authorization":"Bearer incorrect"}):
            res = await self.client.post("/demo/session",headers=headers,json={"persona":"harbor-admin"})
            self.assertEqual(res.status_code,401)
            self.assertNotIn(USER_TOKEN,res.text)
        res = await self.client.post("/demo/session",headers={"Authorization":"Bearer "+UNLOCK},
                                     json={"persona":"unknown"})
        self.assertEqual(res.status_code,404)
        res = await self.client.post("/demo/session",headers={"Authorization":"Bearer "+UNLOCK},
                                     json={"persona":"harbor-admin","role":"admin"})
        self.assertEqual(res.status_code,422)

    async def test_foreign_origin_wrong_host_and_remote_client_rejected(self):
        res = await self.client.post("/demo/session",headers={"Authorization":"Bearer "+UNLOCK,
                  "Origin":"https://other.example"},json={"persona":"harbor-admin"})
        self.assertEqual(res.status_code,403)
        self.assertEqual((await self.client.get("/",headers={"Host":"other.example"})).status_code,400)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.site,client=("10.0.0.1",1234)),
                                      base_url="http://127.0.0.1:8765") as remote:
            self.assertEqual((await remote.get("/")).status_code,403)

    async def test_real_api_still_requires_user_token(self):
        r = await self.client.post(f"/api/tenants/{T}/answer",json={"query":"Question?"})
        self.assertEqual(r.status_code,401)

    async def test_failed_attempts_lock_session(self):
        for _ in range(12):
            r = await self.client.post("/demo/session",json={"persona":"harbor-admin"})
            self.assertEqual(r.status_code,401)
        r = await self.client.post("/demo/session",headers={"Authorization":"Bearer "+UNLOCK},
                                   json={"persona":"harbor-admin"})
        self.assertEqual(r.status_code,429)
        self.assertNotIn(USER_TOKEN,r.text)

    def test_short_unlock_code_rejected(self):
        with self.assertRaises(ValueError):
            make_demo(FIXTURE,"short")
