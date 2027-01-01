"""Start a temporary fictional RAG workbench on loopback or verify it in CI."""
from __future__ import annotations
import argparse
import asyncio
import getpass
import os
from pathlib import Path
import secrets
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
import uvicorn

from scripts.verify_stage2_live import local_config, require
from run_local_llm import local_llm
from demo.fixtures import demo_fixture, HARBOR, SUMMIT, BREAKFAST_QUERY, PRIVATE_QUERY, MISSING_QUERY
from demo.server import make_demo


async def verify(site, fixture, unlock):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=site), base_url="http://127.0.0.1:8765") as client:
        # Unlock uses a separate code; actual API requests below carry only real user JWTs.
        page = require(await client.get("/"), {200})
        assert "Permission-aware RAG" in page.text and unlock not in page.text
        assert page.headers["cache-control"] == "no-store"
        require(await client.get("/demo.js"), {200})
        require(await client.get("/demo.css"), {200})
        require(await client.post("/demo/session", json={"persona":"harbor-admin"}), {401})
        async def login(persona):
            r = require(await client.post("/demo/session", headers={"Authorization":f"Bearer {unlock}"},
                json={"persona":persona}), {200})
            body = r.json()
            assert r.headers["cache-control"] == "no-store"
            return body["persona"]["tenant_id"], {"Authorization":"Bearer "+body["access_token"]}
        harbor, a = await login("harbor-admin")
        _, member = await login("harbor-member")
        summit, b = await login("summit-admin")
        assert harbor != summit and fixture.tenants[harbor] == HARBOR and fixture.tenants[summit] == SUMMIT
        async def answer(tenant, headers, query, code=200):
            r = require(await client.post(f"/api/tenants/{tenant}/answer", headers=headers,
                json={"query":query}), {code})
            return r.json()
        for tenant, token, expected in ((harbor,a,"Breakfast starts at seven in the morning."),
                                        (summit,b,"Breakfast starts at nine in the morning.")):
            r = await answer(tenant,token,BREAKFAST_QUERY)
            assert r["status"] == "answered" and r["citations"][0]["quote"] == expected
        private = await answer(harbor,a,PRIVATE_QUERY)
        assert private["status"] == "answered" and "HBR-AZURE-427" in private["answer"]
        denied = await answer(harbor,member,PRIVATE_QUERY)
        assert denied["status"] == "abstained" and denied["citations"] == []
        assert "HBR-AZURE-427" not in str(denied)
        await answer(summit,member,BREAKFAST_QUERY,403)
        await answer(harbor,{},BREAKFAST_QUERY,401)
        missing = await answer(harbor,a,MISSING_QUERY)
        assert missing["status"] == "abstained" and missing["citations"] == []
        # Granted document appears in member search; private document never does.
        search = require(await client.post(f"/api/tenants/{harbor}/search", headers=member,
            json={"query":"When does staff orientation begin?","min_similarity":-1,"top_k":20}), {200}).json()
        docs = {m["document_id"] for m in search["matches"]}
        assert fixture.documents["harbor-granted"] in docs
        assert fixture.documents["harbor-private"] not in docs
        assert fixture.documents["summit-breakfast"] not in docs
        require(await client.post(f"/api/tenants/{harbor}/documents",headers={**member,"X-Filename":"denied.txt"},
            content=b"Unauthorized upload"), {403})
        private_upload = require(await client.post(f"/api/tenants/{harbor}/documents",
            headers={**a,"X-Filename":"demo-policy.md"},
            content=b"Visitor information desk closes at 6 PM."), {201}).json()
        doc_id = private_upload["document_id"]
        async def member_docs():
            r = require(await client.post(f"/api/tenants/{harbor}/search",headers=member,
                json={"query":"When does the visitor information desk close?","min_similarity":-1,"top_k":20}), {200})
            return {m["document_id"] for m in r.json()["matches"]}
        assert doc_id not in await member_docs()
        require(await client.put(f"/api/tenants/{harbor}/documents/{doc_id}/access",headers=a,
            json={"access_level":"tenant","allowed_user_ids":[]}), {200})
        assert doc_id in await member_docs()
        print("Demo verified: real user sessions, tenant-specific answers and exact citations, denied cross-tenant and anonymous requests, private/granted documents, abstention, upload and explicit sharing.")


async def session(args, unlock, url, anon, service):
    async with demo_fixture(url,anon,service) as fixture:
        site = make_demo(fixture,unlock)
        if args.verify or args.verify_browser:
            await verify(site,fixture,unlock)
            if args.verify_browser:
                from scripts.verify_demo_browser import verify_browser
                await verify_browser(site,fixture,unlock,args.port)
            return
        print(f"Demo ready at http://127.0.0.1:{args.port}/ — use your unlock code. Ctrl+C to remove the temporary tenants.",flush=True)
        config = uvicorn.Config(site,host="127.0.0.1",port=args.port,proxy_headers=False,
                                access_log=False,log_level="warning")
        await uvicorn.Server(config).serve()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8765)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--verify",action="store_true",help="Run scripted real-model verification; no browser.")
    modes.add_argument("--verify-browser",action="store_true",
                       help="Also verify the real workbench in headless Chromium (optional Playwright dependency).")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a local unprivileged port.")
    unlock = secrets.token_urlsafe(32) if (args.verify or args.verify_browser) else getpass.getpass("Choose a temporary demo unlock code (16+ letters/digits/_/-): ")
    if not 16 <= len(unlock) <= 128 or not unlock.isascii() or not all(c.isalnum() or c in "_-" for c in unlock):
        parser.error("Unlock code must be 16–128 URL-safe characters.")
    url, anon, service = local_config()
    with patch.dict(os.environ, {"SUPABASE_URL":url,"SUPABASE_ANON_KEY":anon,
                                "RAG_LLM_API_KEY":secrets.token_urlsafe(32)}), local_llm():
        asyncio.run(session(args,unlock,url,anon,service))


if __name__ == "__main__":
    main()
