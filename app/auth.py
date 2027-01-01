"""Validate the caller with Supabase Auth and use user-scoped RLS membership."""
import base64
from dataclasses import dataclass
import json
import os
from urllib.parse import urlparse
from uuid import UUID

import httpx
from fastapi import HTTPException, Request


@dataclass(frozen=True)
class SupabaseAuthorizer:
    url: str
    anon_key: str
    transport: httpx.AsyncBaseTransport | None = None

    async def require_admin(self, token: str, tenant_id: UUID) -> None:
        await self._require_membership(token, tenant_id, admin_only=True)

    async def require_member(self, token: str, tenant_id: UUID) -> None:
        await self._require_membership(token, tenant_id, admin_only=False)

    async def _require_membership(self, token: str, tenant_id: UUID, admin_only: bool) -> None:
        denied = "Tenant administrator permission required." if admin_only else "Active tenant membership required."
        headers = {"apikey": self.anon_key, "Authorization": f"Bearer {token}"}
        try:
            async with httpx.AsyncClient(timeout=5, follow_redirects=False, transport=self.transport) as client:
                who = await client.get(f"{self.url}/auth/v1/user", headers=headers)
                if who.status_code in (400, 401, 403):
                    raise HTTPException(401, "Invalid or expired authentication.")
                if who.status_code != 200:
                    raise HTTPException(503, "Authentication service unavailable.")
                try:
                    user_id = UUID(who.json()["id"])
                except (ValueError, TypeError, KeyError):
                    raise HTTPException(503, "Invalid authentication response.")
                response = await client.get(
                    f"{self.url}/rest/v1/memberships",
                    headers=headers,
                    params={
                        "select": "tenant_id,user_id,role",
                        "tenant_id": f"eq.{tenant_id}",
                        "user_id": f"eq.{user_id}",
                    },
                )
                if response.status_code == 401:
                    raise HTTPException(401, "Invalid or expired authentication.")
                if response.status_code == 403:
                    raise HTTPException(403, denied)
                if response.status_code != 200:
                    raise HTTPException(503, "Membership service unavailable.")
                try:
                    rows = response.json()
                    permitted = isinstance(rows, list) and len(rows) == 1 and (
                        UUID(rows[0]["tenant_id"]) == tenant_id
                        and UUID(rows[0]["user_id"]) == user_id
                        and rows[0]["role"] in ({"admin"} if admin_only else {"admin", "member"})
                    )
                except (ValueError, TypeError, KeyError):
                    permitted = False
                if not permitted:
                    raise HTTPException(403, denied)
        except httpx.HTTPError as exc:
            raise HTTPException(503, "Authentication service unavailable.") from exc


def _is_public_key(key: str) -> bool:
    # Configuration guard, not JWT signature verification (Supabase does that).
    if key.startswith("sb_publishable_"):
        return True
    try:
        _, payload, _ = key.split(".")
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return isinstance(claims, dict) and claims.get("role") == "anon"
    except (ValueError, TypeError):
        return False


def get_authorizer() -> SupabaseAuthorizer:
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_ANON_KEY", "")
    parsed = urlparse(url)
    allowed_origin = (
        parsed.scheme == "https"
        or parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    )
    if (
        not _is_public_key(key) or not parsed.hostname or not allowed_origin
        or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
    ):
        raise HTTPException(503, "Authentication is not configured.")
    # A publishable/anon key is expected. Never configure a service-role key.
    return SupabaseAuthorizer(url, key)


def bearer_token(request: Request) -> str:
    values = request.headers.getlist("authorization")
    if len(values) != 1:
        raise HTTPException(401, "Authentication required.")
    scheme, _, token = values[0].partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 8192 or any(c.isspace() for c in token):
        raise HTTPException(401, "Authentication required.")
    return token
