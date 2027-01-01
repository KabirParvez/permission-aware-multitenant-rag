"""Opt-in loopback-only demo wrapper; the main FastAPI app is unchanged."""
from __future__ import annotations
import hmac
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse

from app.main import app, _read_json
from demo.fixtures import Fixture

STATIC = Path(__file__).resolve().parent / "static"


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    persona: str = Field(min_length=1, max_length=32)


def make_demo(fixture: Fixture, unlock: str) -> FastAPI:
    """The fixture contains only real, unprivileged user JWTs, no service key."""
    if not 16 <= len(unlock) <= 128 or not unlock.isascii() or not all(c.isalnum() or c in "_-" for c in unlock):
        raise ValueError("Demo unlock code must be 16–128 URL-safe characters.")
    site = FastAPI(title="RAG local demo", docs_url=None, redoc_url=None, openapi_url=None)
    failures = 0

    @site.middleware("http")
    async def local_security(request: Request, call_next):
        if not request.client or request.client.host not in {"127.0.0.1", "::1", "localhost"}:
            return JSONResponse({"detail":"Local demo only."}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    site.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @site.get("/")
    async def index():
        return FileResponse(STATIC / "index.html", media_type="text/html")

    @site.get("/demo.js")
    async def javascript():
        return FileResponse(STATIC / "demo.js", media_type="text/javascript")

    @site.get("/demo.css")
    async def stylesheet():
        return FileResponse(STATIC / "demo.css", media_type="text/css")

    @site.post("/demo/session")
    async def session(request: Request):
        nonlocal failures
        # The access code unlocks only temporary synthetic fixture personas.
        # Browser credentials never reside in HTML, URLs, or browser storage.
        origin = request.headers.get("origin")
        if origin and origin != f"http://{request.headers.get('host')}":
            raise HTTPException(403,"Cross-origin demo access denied.")
        if failures >= 12:
            raise HTTPException(429,"Demo locked after failed attempts; restart the launcher.")
        auth = request.headers.getlist("authorization")
        prefix = "Bearer "
        received = auth[0][len(prefix):] if len(auth) == 1 and auth[0].startswith(prefix) else ""
        if (not received.isascii() or len(received) > 128
                or not hmac.compare_digest(received, unlock)):
            failures += 1
            raise HTTPException(401,"Invalid demo unlock code.")
        selection = await _read_json(request, Selection)
        p = fixture.personas.get(selection.persona)
        if not p:
            raise HTTPException(404,"Unknown demo identity.")
        failures = 0
        return {"access_token": p.token, "persona": {"key":p.key,"name":p.name,
                "role":p.role,"tenant_id":p.tenant_id},
                "tenants":[{"id":uid,"name":name} for uid,name in fixture.tenants.items()]}

    # Mount, rather than modify, the actual production API. No service-role client.
    site.mount("/api", app)
    return site
