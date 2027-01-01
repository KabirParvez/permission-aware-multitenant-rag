"""User-scoped search and explicit internal document access management."""
from __future__ import annotations

import math
from typing import Literal
from uuid import UUID

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.auth import SupabaseAuthorizer


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    min_similarity: float = Field(default=0.3, ge=-1, le=1, allow_inf_nan=False)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        value = value.strip()
        if not value or "\x00" in value:
            raise ValueError("Query must contain readable text.")
        return value


class AccessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    access_level: Literal["tenant", "restricted"]
    allowed_user_ids: list[UUID] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def validate_grants(self):
        if len(set(self.allowed_user_ids)) != len(self.allowed_user_ids):
            raise ValueError("Duplicate users are not allowed.")
        if self.access_level == "tenant" and self.allowed_user_ids:
            raise ValueError("Tenant-wide access must not specify individual grants.")
        return self


class Match(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: UUID
    document_id: UUID
    chunk_id: UUID
    filename: str
    chunk_index: int = Field(ge=0)
    content: str = Field(min_length=1, max_length=4096)
    source_page: int | None = Field(ge=1)
    source_method: Literal["text", "markdown", "docx", "pdf_text", "ocr"]
    token_count: int = Field(ge=1, le=200)
    similarity: float = Field(ge=-1, le=1, allow_inf_nan=False)


async def _rpc(authorizer: SupabaseAuthorizer, token: str, function: str, payload: dict):
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, transport=authorizer.transport) as client:
            response = await client.post(
                f"{authorizer.url}/rest/v1/rpc/{function}",
                headers={"apikey": authorizer.anon_key, "Authorization": f"Bearer {token}"},
                json=payload,
            )
        if response.status_code == 401:
            raise HTTPException(401, "Invalid or expired authentication.")
        if response.status_code == 403:
            raise HTTPException(403, "Permission denied for the requested tenant or document.")
        if response.status_code in {400, 422}:
            raise HTTPException(422, "Database rejected the request.")
        if response.status_code != 200:
            raise HTTPException(503, "Database operation unavailable.")
        result = response.json()
        if not isinstance(result, list):
            raise ValueError("Unexpected RPC result.")
        return result
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise HTTPException(503, "Database operation unavailable.") from exc


async def search_chunks(authorizer: SupabaseAuthorizer, token: str, tenant_id: UUID,
                        request: SearchRequest, vector: list[float]) -> list[dict]:
    rows = await _rpc(authorizer, token, "search_chunks", {
        "p_tenant_id": str(tenant_id), "p_query": vector,
        "p_limit": request.top_k, "p_min_similarity": request.min_similarity,
    })
    try:
        matches = [Match.model_validate(row) for row in rows]
        if len(matches) > request.top_k or len({m.chunk_id for m in matches}) != len(matches):
            raise ValueError("Invalid result count.")
        previous = math.inf
        for match in matches:
            if match.tenant_id != tenant_id or not request.min_similarity <= match.similarity <= previous:
                raise ValueError("Search response violates scope or ranking.")
            previous = match.similarity
        return [match.model_dump(mode="json") for match in matches]
    except (ValueError, TypeError) as exc:
        raise HTTPException(503, "Invalid database search response.") from exc


async def set_document_access(authorizer: SupabaseAuthorizer, token: str, tenant_id: UUID,
                              document_id: UUID, request: AccessRequest) -> dict:
    rows = await _rpc(authorizer, token, "set_document_access", {
        "p_tenant_id": str(tenant_id), "p_document_id": str(document_id),
        "p_access_level": request.access_level,
        "p_allowed_user_ids": [str(user_id) for user_id in request.allowed_user_ids],
    })
    try:
        if len(rows) != 1:
            raise ValueError("Invalid access response.")
        row = rows[0]
        if UUID(row["document_id"]) != document_id or row["access_level"] != request.access_level:
            raise ValueError("Invalid document or access level.")
        if type(row["granted_count"]) is not int or row["granted_count"] != len(request.allowed_user_ids):
            raise ValueError("Invalid grant count.")
        return {"document_id": str(document_id), "access_level": request.access_level,
                "granted_count": row["granted_count"]}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(503, "Invalid database access response.") from exc
