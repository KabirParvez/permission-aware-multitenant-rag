"""Local-only real-token integration. Service credentials exist only in this fixture process."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse
from uuid import uuid4

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.main import app  # noqa: E402


def require(response, expected):
    if response.status_code not in expected:
        raise RuntimeError(f"Fixture request failed: {response.request.method} {response.request.url.path} returned {response.status_code}")
    return response


def local_config():
    # Capture status privately; never print the output or persist secrets.
    result = subprocess.run(["supabase", "status", "-o", "json"], check=True, capture_output=True, text=True)
    env = json.loads(result.stdout)
    url = env.get("API_URL", "").rstrip("/")
    origin = urlparse(url)
    if origin.scheme != "http" or origin.hostname not in {"127.0.0.1", "localhost"} or origin.port != 56421:
        raise RuntimeError("Refusing to test outside the dedicated local Supabase project.")
    anon = env.get("ANON_KEY") or env.get("PUBLISHABLE_KEY")
    service = env.get("SERVICE_ROLE_KEY")
    if not anon or not service:
        raise RuntimeError("Local public and service fixture keys are required.")
    return url, anon, service


async def main():
    url, anon, service = local_config()
    service_headers = {"apikey": service, "Authorization": f"Bearer {service}"}
    tenant_a, tenant_b = str(uuid4()), str(uuid4())
    created_users = []
    tokens = {}
    password = secrets.token_urlsafe(32)
    with httpx.Client(base_url=url, timeout=15, follow_redirects=False) as admin:
        def create_user(role, tenant):
            email = f"stage2-{uuid4().hex}@example.com"
            user = require(admin.post("/auth/v1/admin/users", headers=service_headers, json={
                "email": email, "password": password, "email_confirm": True,
            }), {200, 201}).json()
            created_users.append(user["id"])
            require(admin.post("/rest/v1/memberships", headers=service_headers, json={
                "tenant_id": tenant, "user_id": user["id"], "role": role,
            }), {200, 201})
            token = require(admin.post("/auth/v1/token", params={"grant_type": "password"}, headers={"apikey": anon}, json={"email": email, "password": password}), {200}).json()["access_token"]
            return token

        try:
            require(admin.post("/rest/v1/tenants", headers=service_headers, json=[
                {"id": tenant_a, "name": "Stage 2 fictional A"},
                {"id": tenant_b, "name": "Stage 2 fictional B"},
            ]), {200, 201})
            tokens["admin_a"] = create_user("admin", tenant_a)
            tokens["member_a"] = create_user("member", tenant_a)
            tokens["admin_b"] = create_user("admin", tenant_b)

            with patch.dict(os.environ, {"SUPABASE_URL": url, "SUPABASE_ANON_KEY": anon}):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                    async def attempt(tenant, token, expected):
                        headers = {"X-Filename": "fictional.txt"}
                        if token:
                            headers["Authorization"] = "Bearer " + token
                        res = await api.post(f"/tenants/{tenant}/documents/extract", headers=headers, content=b"Fictional document.")
                        assert res.status_code == expected, (res.status_code, expected)
                        return res
                    res = await attempt(tenant_a, tokens["admin_a"], 200)
                    assert res.json()["sections"][0]["text"] == "Fictional document."
                    assert res.json()["persisted"] is False
                    await attempt(tenant_a, tokens["member_a"], 403)
                    await attempt(tenant_a, tokens["admin_b"], 403)
                    await attempt(tenant_b, tokens["admin_a"], 403)
                    await attempt(tenant_a, "invalid-token", 401)
                    await attempt(tenant_a, None, 401)
                    require(admin.patch("/rest/v1/tenants", headers=service_headers, params={"id": f"eq.{tenant_a}"}, json={"active": False}), {200, 204})
                    await attempt(tenant_a, tokens["admin_a"], 403)

            # Preview must not create any document or chunk rows.
            for table in ("documents", "chunks"):
                rows = require(admin.get(f"/rest/v1/{table}", headers=service_headers, params={"select": "id", "tenant_id": f"in.({tenant_a},{tenant_b})"}), {200}).json()
                assert rows == [], table
            print("9 real-token extraction assertions passed (7 access cases + 2 no-write checks)")
        finally:
            require(admin.delete("/rest/v1/tenants", headers=service_headers, params={"id": f"in.({tenant_a},{tenant_b})"}), {200, 204})
            for user_id in created_users:
                require(admin.delete(f"/auth/v1/admin/users/{user_id}", headers=service_headers), {200, 204})


if __name__ == "__main__":
    asyncio.run(main())
