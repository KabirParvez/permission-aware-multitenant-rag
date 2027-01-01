"""Temporary, entirely fictional tenants for the local-only recruiter demo.

Service credentials are held by this fixture process exclusively, never the
demo web application or a browser. Every ingestion, ACL change and query uses
a real Supabase user token. Fixture rows are removed when the session stops.
"""
from __future__ import annotations
from contextlib import asynccontextmanager
from dataclasses import dataclass
import secrets
from uuid import uuid4

import httpx

from app.main import app
from scripts.verify_stage2_live import require

HARBOR = "Harbor Suites"
SUMMIT = "Summit Lodge"
BREAKFAST_QUERY = "When does breakfast start?"
PRIVATE_QUERY = "What is the private manager locker reference?"
MISSING_QUERY = "What is the wireless network password?"


@dataclass(frozen=True)
class Persona:
    key: str
    name: str
    role: str
    tenant_id: str
    token: str
    user_id: str


@dataclass(frozen=True)
class Fixture:
    tenants: dict[str, str]  # id -> label
    personas: dict[str, Persona]
    documents: dict[str, str]


def bearer(token: str):
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def demo_fixture(url: str, anon: str, service: str):
    # Refuse any nonlocal service even if a caller bypasses the launcher.
    if url not in {"http://127.0.0.1:56421", "http://localhost:56421"}:
        raise RuntimeError("Demo requires the dedicated local Supabase project.")
    tenants = {str(uuid4()): HARBOR, str(uuid4()): SUMMIT}
    harbor, summit = tenants
    created_tenants, created_users = [], []
    personas, documents = {}, {}
    admin_headers = {"apikey": service, "Authorization": f"Bearer {service}"}
    password = secrets.token_urlsafe(32)
    async with httpx.AsyncClient(base_url=url, timeout=30, trust_env=False, follow_redirects=False) as admin:
        try:
            for uid, name in tenants.items():
                require(await admin.post("/rest/v1/tenants", headers=admin_headers,
                    json={"id": uid, "name": f"Demo fictional {name}"}), {200, 201})
                created_tenants.append(uid)
            for key, name, role, tenant in (
                ("harbor-admin", "Harbor administrator", "admin", harbor),
                ("harbor-member", "Harbor member", "member", harbor),
                ("summit-admin", "Summit administrator", "admin", summit),
            ):
                email = f"demo-{uuid4().hex}@example.com"
                user = require(await admin.post("/auth/v1/admin/users", headers=admin_headers,
                    json={"email":email,"password":password,"email_confirm":True}), {200, 201}).json()
                uid = user["id"]
                created_users.append(uid)
                require(await admin.post("/rest/v1/memberships", headers=admin_headers,
                    json={"tenant_id":tenant,"user_id":uid,"role":role}), {200,201})
                auth = require(await admin.post("/auth/v1/token", params={"grant_type":"password"},
                    headers={"apikey":anon}, json={"email":email,"password":password}), {200}).json()
                personas[key] = Persona(key,name,role,tenant,auth["access_token"],uid)

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                # The service key is never used on these ingestion/ACL endpoints.
                async def upload(key, persona, filename, content, access, grants=()):
                    p = personas[persona]
                    response = require(await api.post(f"/tenants/{p.tenant_id}/documents",
                        headers={**bearer(p.token), "X-Filename":filename},
                        content=content.encode("utf-8")), {201})
                    doc_id = response.json()["document_id"]
                    documents[key] = doc_id
                    require(await api.put(f"/tenants/{p.tenant_id}/documents/{doc_id}/access",
                        headers=bearer(p.token), json={"access_level":access,
                            "allowed_user_ids":list(grants)}), {200})
                await upload("harbor-breakfast","harbor-admin","harbor-breakfast.txt",
                    "Breakfast starts at seven in the morning.", "tenant")
                await upload("summit-breakfast","summit-admin","summit-breakfast.txt",
                    "Breakfast starts at nine in the morning.", "tenant")
                await upload("harbor-private","harbor-admin","manager-notes.txt",
                    "The private manager locker reference is HBR-AZURE-427.", "restricted")
                await upload("summit-private","summit-admin","manager-notes.txt",
                    "The private manager locker reference is SMT-SILVER-638.", "restricted")
                await upload("harbor-granted","harbor-admin","staff-orientation.txt",
                    "Staff orientation begins at 8:20 AM.", "restricted",
                    (personas["harbor-member"].user_id,))
            yield Fixture(tenants,personas,documents)
        finally:
            # Delete only objects this run created. Cascades remove chunks and grants.
            for uid in created_tenants:
                require(await admin.delete("/rest/v1/tenants", headers=admin_headers,
                    params={"id":f"eq.{uid}"}), {200,204})
            for uid in created_users:
                require(await admin.delete(f"/auth/v1/admin/users/{uid}", headers=admin_headers), {200,204})
