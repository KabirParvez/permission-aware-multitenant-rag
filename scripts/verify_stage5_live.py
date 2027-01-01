"""Actual pinned local Qwen + BGE + PostgreSQL, using only fictional data."""
from __future__ import annotations

import asyncio
import os
import secrets
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx

from verify_stage2_live import local_config, require
from run_local_llm import local_llm
from app.answers import LLM_ID, build_evidence, select_evidence
from app.cross_encoder import CROSS_ID, CROSS_THRESHOLD
from app.main import app


async def main():
    url, anon, service = local_config()
    service_headers = {"apikey": service, "Authorization": f"Bearer {service}"}
    tenant_a, tenant_b = str(uuid4()), str(uuid4())
    users = []
    password = secrets.token_urlsafe(32)
    key = secrets.token_urlsafe(32)

    with patch.dict(os.environ, {"RAG_LLM_API_KEY": key, "SUPABASE_URL": url, "SUPABASE_ANON_KEY": anon}), local_llm():
        # This is real autoregressive generation, not a mock or deterministic selector.
        sample = {"tenant_id": tenant_a, "content": "Breakfast starts at seven. Parking is downstairs."}
        evidence = build_evidence("When does breakfast start?", [sample], UUID(tenant_a))
        selected = await select_evidence("When does breakfast start?", evidence)
        assert selected and selected[0].text == "Breakfast starts at seven.", "Real LLM failed simple evidence selection"
        print("Pinned Qwen generated a valid evidence selection from a two-passage prompt.")

        with httpx.Client(base_url=url, timeout=30, follow_redirects=False) as fixture:
            def create_user(role, tenant):
                email = f"stage5-{uuid4().hex}@example.com"
                user = require(fixture.post("/auth/v1/admin/users", headers=service_headers, json={
                    "email": email, "password": password, "email_confirm": True,
                }), {200, 201}).json()
                uid = user["id"]
                users.append(uid)
                require(fixture.post("/rest/v1/memberships", headers=service_headers, json={
                    "tenant_id": tenant, "user_id": uid, "role": role,
                }), {200, 201})
                token = require(fixture.post("/auth/v1/token", params={"grant_type": "password"},
                    headers={"apikey": anon}, json={"email": email, "password": password}), {200}).json()["access_token"]
                return uid, token

            try:
                require(fixture.post("/rest/v1/tenants", headers=service_headers, json=[
                    {"id": tenant_a, "name": "Stage 5 fictional A"},
                    {"id": tenant_b, "name": "Stage 5 fictional B"},
                ]), {200, 201})
                _, admin_a = create_user("admin", tenant_a)
                member_id, member_a = create_user("member", tenant_a)
                _, admin_b = create_user("admin", tenant_b)

                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                    def headers(token):
                        return {"Authorization": f"Bearer {token}"} if token else {}

                    async def upload(tenant, token, text):
                        result = await api.post(f"/tenants/{tenant}/documents",
                            headers={**headers(token), "X-Filename": "fictional-breakfast.txt"}, content=text.encode())
                        assert result.status_code == 201, (result.status_code, result.text[:140])
                        return result.json()["document_id"]

                    async def answer(tenant, token, status=200, threshold=0.3):
                        result = await api.post(f"/tenants/{tenant}/answer", headers=headers(token),
                            json={"query": "When does breakfast start?", "top_k": 3, "min_similarity": threshold})
                        assert result.status_code == status, (result.status_code, status, result.text[:140])
                        if status != 200:
                            return None
                        assert result.headers["cache-control"] == "no-store"
                        body = result.json()
                        assert body["tenant_id"] == tenant
                        return body

                    async def grant(doc, ids):
                        response = await api.put(f"/tenants/{tenant_a}/documents/{doc}/access",
                            headers=headers(admin_a), json={"access_level": "restricted", "allowed_user_ids": ids})
                        assert response.status_code == 200, response.status_code

                    async def verify_quote(tenant, token, doc, expected):
                        result = await answer(tenant, token)
                        assert result["status"] == "answered", result["reason"]
                        assert result["generation_model"] == LLM_ID
                        assert result["reranker_model"] == CROSS_ID and result["reranker_logit_threshold"] == CROSS_THRESHOLD
                        assert result["answer"] == expected + " [1]", result["answer"]
                        assert len(result["citations"]) == 1
                        c = result["citations"][0]
                        assert c["document_id"] == doc and c["quote"] == expected
                        assert c["filename"] == "fictional-breakfast.txt" and c["source_method"] == "text"
                        # Verify the exact excerpt against the caller's live RLS-visible chunk row.
                        row = require(fixture.get("/rest/v1/chunks", headers={
                            "apikey": anon, "Authorization": f"Bearer {token}"},
                            params={"id": f"eq.{c['chunk_id']}", "select": "content,tenant_id,document_id"}), {200}).json()
                        assert len(row) == 1 and row[0]["tenant_id"] == tenant and row[0]["document_id"] == doc
                        assert row[0]["content"][c["char_start"]:c["char_end"]] == c["quote"]

                    a_text = "Breakfast starts at seven in the morning."
                    b_text = "Breakfast starts at nine in the morning."
                    a = await upload(tenant_a, admin_a, a_text)
                    b = await upload(tenant_b, admin_b, b_text)
                    await verify_quote(tenant_a, admin_a, a, a_text)
                    await verify_quote(tenant_b, admin_b, b, b_text)
                    missing = await api.post(f"/tenants/{tenant_a}/answer", headers=headers(admin_a),
                                             json={"query":"What is the wireless network password?"})
                    assert missing.status_code == 200
                    assert missing.json()["status"] == "abstained" and not missing.json()["citations"]

                    denied = await answer(tenant_a, member_a)
                    assert denied["status"] == "abstained" and denied["reason"] == "no_eligible_evidence"
                    assert denied["citations"] == [] and denied["generation_model"] is None
                    await answer(tenant_a, admin_b, status=403)
                    await answer(tenant_a, None, status=401)
                    await grant(a, [member_id])
                    await verify_quote(tenant_a, member_a, a, a_text)
                    await grant(a, [])
                    assert (await answer(tenant_a, member_a))["status"] == "abstained"
                    empty = await answer(tenant_a, admin_a, threshold=1.0)
                    assert empty["status"] == "abstained" and empty["generation_model"] is None
                    require(fixture.patch("/rest/v1/tenants", headers=service_headers,
                        params={"id": f"eq.{tenant_a}"}, json={"active": False}), {200, 204})
                    await answer(tenant_a, admin_a, status=403)
                print("Real LLM RAG answers, exact citations, tenant isolation, grant/revoke and no-evidence abstention passed.")
            finally:
                require(fixture.delete("/rest/v1/tenants", headers=service_headers,
                    params={"id": f"in.({tenant_a},{tenant_b})"}), {200, 204})
                for user_id in users:
                    require(fixture.delete(f"/auth/v1/admin/users/{user_id}", headers=service_headers), {200, 204})


if __name__ == "__main__":
    asyncio.run(main())
