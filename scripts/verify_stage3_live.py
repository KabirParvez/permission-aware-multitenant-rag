"""Real pinned-model inference and local-only Supabase/Auth integration."""
from __future__ import annotations

import asyncio
import json
import math
import os
import secrets
from unittest.mock import patch
from uuid import uuid4

import httpx

from verify_stage2_live import local_config, require
from app.embeddings import DIMENSIONS, MODEL_ID, get_embedder, prepare_chunks
from app.main import app


def check_vector(vector):
    if isinstance(vector, str):
        vector = json.loads(vector)
    assert len(vector) == DIMENSIONS
    assert all(math.isfinite(x) for x in vector)
    assert abs(math.hypot(*vector) - 1) < 0.01


async def main():
    embedder = get_embedder()
    probe = prepare_chunks([{"text": "Breakfast is at seven in the morning. " * 120,
                             "page": 4, "method": "pdf_text"}], embedder)
    assert len(probe) > 1
    for chunk in probe:
        assert chunk["source_page"] == 4 and chunk["source_method"] == "pdf_text"
        assert 1 <= chunk["token_count"] == embedder.tokenizer.count(chunk["content"]) <= 200
        check_vector(chunk["embedding"])
    vectors = embedder.embed_documents([
        "Breakfast is served at seven in the morning.",
        "The car engine has a damaged transmission.",
    ])
    q = embedder.embed_query("When is breakfast served?")
    check_vector(q)
    scores = [sum(a * b for a, b in zip(q, vector)) for vector in vectors]
    assert scores[0] > scores[1], scores
    print("Real pinned-model vectors, token limits, provenance and semantic ordering passed")

    url, anon, service = local_config()
    service_headers = {"apikey": service, "Authorization": f"Bearer {service}"}
    tenant_a, tenant_b = str(uuid4()), str(uuid4())
    users = []
    password = secrets.token_urlsafe(32)
    payload = b"Breakfast opens at seven. Lunch is served at noon. " * 90

    with httpx.Client(base_url=url, timeout=30, follow_redirects=False) as admin:
        def create_user(role, tenant):
            email = f"stage3-{uuid4().hex}@example.com"
            user = require(admin.post("/auth/v1/admin/users", headers=service_headers, json={
                "email": email, "password": password, "email_confirm": True,
            }), {200, 201}).json()
            users.append(user["id"])
            require(admin.post("/rest/v1/memberships", headers=service_headers, json={
                "tenant_id": tenant, "user_id": user["id"], "role": role,
            }), {200, 201})
            return require(admin.post("/auth/v1/token", params={"grant_type": "password"},
                headers={"apikey": anon}, json={"email": email, "password": password}), {200}).json()["access_token"]

        def rows(table, token, **params):
            return require(admin.get(f"/rest/v1/{table}",
                headers={"apikey": anon, "Authorization": f"Bearer {token}"}, params=params), {200}).json()

        try:
            require(admin.post("/rest/v1/tenants", headers=service_headers, json=[
                {"id": tenant_a, "name": "Stage 3 fictional A"},
                {"id": tenant_b, "name": "Stage 3 fictional B"},
            ]), {200, 201})
            a = create_user("admin", tenant_a)
            member = create_user("member", tenant_a)
            b = create_user("admin", tenant_b)
            with patch.dict(os.environ, {"SUPABASE_URL": url, "SUPABASE_ANON_KEY": anon}):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                    async def upload(tenant, token, status):
                        response = await api.post(f"/tenants/{tenant}/documents",
                            headers={"X-Filename": "fictional.txt", "Authorization": f"Bearer {token}"},
                            content=payload)
                        assert response.status_code == status, (response.status_code, status, response.text[:200])
                        return response.json()

                    first = await upload(tenant_a, a, 201)
                    assert first["created"] and first["persisted"] and first["publication_status"] == "draft"
                    assert first["embedding_model"] == MODEL_ID and first["chunk_count"] > 1
                    doc_id = first["document_id"]
                    docs = rows("documents", a, select="id,tenant_id,embedding_model,publication_status,access_level",
                                id=f"eq.{doc_id}")
                    assert len(docs) == 1
                    assert docs[0]["tenant_id"] == tenant_a and docs[0]["embedding_model"] == MODEL_ID
                    assert docs[0]["publication_status"] == "draft" and docs[0]["access_level"] == "restricted"
                    chunks = rows("chunks", a, select="tenant_id,content,embedding,source_method,source_page,token_count,chunk_index",
                                  document_id=f"eq.{doc_id}", order="chunk_index")
                    assert len(chunks) == first["chunk_count"]
                    for i, chunk in enumerate(chunks):
                        assert chunk["tenant_id"] == tenant_a and chunk["chunk_index"] == i
                        assert chunk["source_method"] == "text" and chunk["source_page"] is None
                        assert 1 <= chunk["token_count"] == embedder.tokenizer.count(chunk["content"]) <= 200
                        check_vector(chunk["embedding"])
                    duplicate = await upload(tenant_a, a, 200)
                    assert not duplicate["created"] and duplicate["document_id"] == doc_id
                    assert duplicate["chunk_count"] == first["chunk_count"]
                    assert len(rows("documents", a, select="id")) == 1
                    await upload(tenant_a, member, 403)
                    await upload(tenant_a, b, 403)
                    assert rows("documents", b, select="id", id=f"eq.{doc_id}") == []
                    assert rows("chunks", b, select="id", document_id=f"eq.{doc_id}") == []
                    assert rows("chunks", member, select="id", document_id=f"eq.{doc_id}") == []
                    second = await upload(tenant_b, b, 201)
                    assert second["document_id"] != doc_id
                    assert rows("documents", a, select="id", id=f"eq.{second['document_id']}") == []
                    require(admin.patch("/rest/v1/tenants", headers=service_headers,
                                        params={"id": f"eq.{tenant_a}"}, json={"active": False}), {200, 204})
                    await upload(tenant_a, a, 403)
            print("Real-model authenticated ingestion, retry, cross-tenant isolation and suspension passed")
        finally:
            require(admin.delete("/rest/v1/tenants", headers=service_headers,
                                 params={"id": f"in.({tenant_a},{tenant_b})"}), {200, 204})
            for user_id in users:
                require(admin.delete(f"/auth/v1/admin/users/{user_id}", headers=service_headers), {200, 204})


if __name__ == "__main__":
    asyncio.run(main())
