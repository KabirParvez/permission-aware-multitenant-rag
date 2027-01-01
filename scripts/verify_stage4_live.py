"""Actual BGE queries, real sign-in, SQL search and ACL updates on local fixtures."""
from __future__ import annotations

import asyncio
import os
import secrets
from unittest.mock import patch
from uuid import uuid4

import httpx

from verify_stage2_live import local_config, require
from app.main import app


async def main():
    url, anon, service = local_config()
    service_headers = {"apikey": service, "Authorization": f"Bearer {service}"}
    tenant_a, tenant_b = str(uuid4()), str(uuid4())
    users = []
    password = secrets.token_urlsafe(32)

    with httpx.Client(base_url=url, timeout=30, follow_redirects=False) as fixture:
        def create_user(role, tenant):
            email = f"stage4-{uuid4().hex}@example.com"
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
                {"id": tenant_a, "name": "Stage 4 fictional A"},
                {"id": tenant_b, "name": "Stage 4 fictional B"},
            ]), {200, 201})
            _, admin_a = create_user("admin", tenant_a)
            member_id, member_a = create_user("member", tenant_a)
            foreign_id, admin_b = create_user("admin", tenant_b)
            # A user can legitimately belong to two tenants. Search must still scope one tenant.
            require(fixture.post("/rest/v1/memberships", headers=service_headers, json={
                "tenant_id": tenant_b, "user_id": member_id, "role": "member"}), {200, 201})

            with patch.dict(os.environ, {"SUPABASE_URL": url, "SUPABASE_ANON_KEY": anon}):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                    def headers(token):
                        return {"Authorization": f"Bearer {token}"} if token else {}

                    async def upload(tenant, token, file, text):
                        result = await api.post(f"/tenants/{tenant}/documents",
                            headers={**headers(token), "X-Filename": file}, content=text.encode())
                        assert result.status_code == 201, (result.status_code, result.text[:160])
                        return result.json()["document_id"]

                    async def access(tenant, token, document, level, allowed=None, status=200):
                        result = await api.put(f"/tenants/{tenant}/documents/{document}/access",
                            headers=headers(token), json={"access_level": level, "allowed_user_ids": allowed or []})
                        assert result.status_code == status, (result.status_code, status, result.text[:160])
                        if status == 200:
                            assert result.json()["document_id"] == document
                            assert result.json()["granted_count"] == len(allowed or [])

                    async def search(tenant, token, query="When is breakfast served?", top_k=1, threshold=-1, status=200):
                        result = await api.post(f"/tenants/{tenant}/search", headers=headers(token),
                            json={"query": query, "top_k": top_k, "min_similarity": threshold})
                        assert result.status_code == status, (result.status_code, status, result.text[:160])
                        if status != 200:
                            return []
                        assert result.headers["cache-control"] == "no-store"
                        matches = result.json()["matches"]
                        assert len(matches) <= top_k
                        assert all(r["tenant_id"] == tenant and "embedding" not in r for r in matches)
                        assert all(-1 <= threshold <= r["similarity"] <= 1 for r in matches)
                        assert all(x["similarity"] >= y["similarity"] for x, y in zip(matches, matches[1:]))
                        return matches

                    secret = await upload(tenant_a, admin_a, "breakfast.txt",
                                          "Breakfast is served from seven until ten every morning.")
                    shared = await upload(tenant_a, admin_a, "parking.txt",
                                          "Guest vehicles park in the underground garage.")
                    abroad = await upload(tenant_b, admin_b, "breakfast.txt",
                                          "Breakfast is served from seven until ten every morning.")
                    await access(tenant_a, admin_a, shared, "tenant")
                    await access(tenant_b, admin_b, abroad, "tenant")

                    admin_matches = await search(tenant_a, admin_a, top_k=5)
                    assert [m["document_id"] for m in admin_matches] == [secret, shared]
                    assert admin_matches[0]["similarity"] > admin_matches[1]["similarity"]
                    assert admin_matches[0]["filename"] == "breakfast.txt"
                    assert admin_matches[0]["source_method"] == "text" and admin_matches[0]["source_page"] is None
                    member_matches = await search(tenant_a, member_a)
                    assert [m["document_id"] for m in member_matches] == [shared]
                    assert [m["document_id"] for m in await search(tenant_b, member_a)] == [abroad]
                    assert await search(tenant_a, member_a, threshold=1.0) == []
                    await search(tenant_a, None, status=401)
                    await search(tenant_a, admin_b, status=403)
                    await access(tenant_a, member_a, secret, "tenant", status=403)
                    await access(tenant_a, admin_a, abroad, "tenant", status=403)
                    await access(tenant_a, admin_a, secret, "restricted", [foreign_id], status=422)

                    await access(tenant_a, admin_a, secret, "restricted", [member_id])
                    assert [m["document_id"] for m in await search(tenant_a, member_a)] == [secret]
                    await access(tenant_a, admin_a, secret, "restricted")
                    assert [m["document_id"] for m in await search(tenant_a, member_a)] == [shared]
                    await access(tenant_a, admin_a, secret, "tenant")
                    assert [m["document_id"] for m in await search(tenant_a, member_a)] == [secret]
                    await access(tenant_a, admin_a, secret, "restricted")
                    assert [m["document_id"] for m in await search(tenant_a, member_a)] == [shared]
                    await search(tenant_a, admin_a, query="word "*257, status=422)
                    require(fixture.patch("/rest/v1/tenants", headers=service_headers,
                        params={"id": f"eq.{tenant_a}"}, json={"active": False}), {200, 204})
                    await search(tenant_a, admin_a, status=403)
                    assert [m["document_id"] for m in await search(tenant_b, member_a)] == [abroad]
            print("Real-model ranking, tenant scope, restricted grant/revoke, shared access, empty results and suspension passed")
        finally:
            require(fixture.delete("/rest/v1/tenants", headers=service_headers,
                params={"id": f"in.({tenant_a},{tenant_b})"}), {200, 204})
            for user_id in users:
                require(fixture.delete(f"/auth/v1/admin/users/{user_id}", headers=service_headers), {200, 204})


if __name__ == "__main__":
    asyncio.run(main())
