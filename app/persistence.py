"""Store complete chunks atomically through a user-scoped database RPC."""
from uuid import UUID

import httpx
from fastapi import HTTPException

from app.auth import SupabaseAuthorizer

MEDIA_BY_EXT = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain", ".md": "text/markdown",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
}


async def persist_document(
    authorizer: SupabaseAuthorizer, token: str, tenant_id: UUID,
    filename: str, extension: str, content_sha256: str, chunks: list[dict],
) -> dict:
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, transport=authorizer.transport) as client:
            response = await client.post(
                f"{authorizer.url}/rest/v1/rpc/ingest_document",
                headers={"apikey": authorizer.anon_key, "Authorization": f"Bearer {token}"},
                json={
                    "p_tenant_id": str(tenant_id), "p_filename": filename,
                    "p_media_type": MEDIA_BY_EXT[extension],
                    "p_content_sha256": content_sha256, "p_chunks": chunks,
                },
            )
        if response.status_code == 401:
            raise HTTPException(401, "Invalid or expired authentication.")
        if response.status_code == 403:
            raise HTTPException(403, "Tenant administrator permission required.")
        if response.status_code in {400, 422}:
            raise HTTPException(422, "Database rejected the ingestion payload.")
        if response.status_code != 200:
            raise HTTPException(503, "Document storage unavailable.")
        rows = response.json()
        if not isinstance(rows, list) or len(rows) != 1:
            raise ValueError("invalid RPC result")
        row = rows[0]
        identifier = str(UUID(row["document_id"]))
        created = row["created"]
        count = row["chunk_count"]
        if type(created) is not bool or type(count) is not int or not 1 <= count <= 192:
            raise ValueError("invalid RPC result")
        return {"document_id": identifier, "created": created, "chunk_count": count}
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(503, "Document storage unavailable; retrying the same file is safe.") from exc
