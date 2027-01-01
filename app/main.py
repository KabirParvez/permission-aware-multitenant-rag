import asyncio
import hashlib
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.auth import bearer_token, get_authorizer
from app.chunking import ChunkingError
from app.embeddings import EmbeddingError, MODEL_ID, prepare_chunks
from app.extraction import ExtractionError, MAX_UPLOAD_BYTES, validate_filename
from app.ingestion import extract_isolated
from app.persistence import persist_document

app = FastAPI(
    title="Permission-Aware Multi-Tenant RAG",
    description="Authenticated extraction preview and persistent document ingestion. Retrieval and generation are not enabled yet.",
    version="0.3.0",
)

# Bound CPU/memory consumption per server process. These are not global quotas.
extraction_slots = asyncio.Semaphore(2)
embedding_slots = asyncio.Semaphore(1)


@app.get("/health", tags=["operations"])
def health() -> dict[str, str]:
    """Process liveness only. This does not assert database or model readiness."""
    return {"status": "ok", "stage": "embeddings"}


async def _acquire(slot: asyncio.Semaphore):
    try:
        await asyncio.wait_for(slot.acquire(), timeout=1)
    except TimeoutError as exc:
        raise HTTPException(503, "Document processing is busy. Try again later.") from exc


async def _read_and_extract(request: Request):
    names = request.headers.getlist("x-filename")
    if len(names) != 1:
        raise ExtractionError("invalid_filename", "Send one X-Filename header.")
    extension = validate_filename(names[0])
    lengths = request.headers.getlist("content-length")
    if lengths:
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
            raise HTTPException(400, "Invalid Content-Length.")
        if len(lengths[0]) > 10 or int(lengths[0]) > MAX_UPLOAD_BYTES:
            raise ExtractionError("file_too_large", "Document exceeds the 10 MiB limit.")
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise HTTPException(415, "Compressed HTTP request bodies are unsupported.")
    await _acquire(extraction_slots)
    try:
        body = bytearray()
        try:
            async with asyncio.timeout(15):
                async for block in request.stream():
                    if len(body) + len(block) > MAX_UPLOAD_BYTES:
                        raise ExtractionError("file_too_large", "Document exceeds the 10 MiB limit.")
                    body.extend(block)
        except TimeoutError:
            raise HTTPException(408, "Upload exceeded its time limit.")
        sha256 = hashlib.sha256(body).hexdigest()
        result = await run_in_threadpool(extract_isolated, bytes(body), extension)
    finally:
        extraction_slots.release()
    return names[0], extension, sha256, result


def _extraction_http_error(exc: ExtractionError) -> HTTPException:
    status = (
        413 if exc.code == "file_too_large" else
        415 if exc.code == "unsupported_format" else
        503 if exc.code == "ocr_unavailable" else
        504 if exc.code in {"ocr_timeout", "extraction_timeout"} else 422
    )
    return HTTPException(status, {"code": exc.code, "message": exc.message})


@app.post("/tenants/{tenant_id}/documents/extract", tags=["ingestion"])
async def preview_document(tenant_id: UUID, request: Request, response: Response) -> dict:
    """Admin-only raw upload preview. Content is not persisted or published."""
    token = bearer_token(request)
    await get_authorizer().require_admin(token, tenant_id)
    try:
        filename, _, _, result = await _read_and_extract(request)
    except ExtractionError as exc:
        raise _extraction_http_error(exc) from exc

    response.headers["Cache-Control"] = "no-store"
    return {"tenant_id": str(tenant_id), "filename": filename, **result, "persisted": False}


@app.post("/tenants/{tenant_id}/documents", tags=["ingestion"])
async def ingest_document(tenant_id: UUID, request: Request, response: Response) -> dict:
    """Admin-only upload, locally embedded and committed atomically as a private draft."""
    token = bearer_token(request)
    authorizer = get_authorizer()
    await authorizer.require_admin(token, tenant_id)
    # Keep a single local model/inference session busy at a time, including extraction.
    await _acquire(embedding_slots)
    try:
        filename, extension, content_hash, result = await _read_and_extract(request)
        chunks = await run_in_threadpool(prepare_chunks, result["sections"])
        persisted = await persist_document(authorizer, token, tenant_id, filename, extension, content_hash, chunks)
    except ExtractionError as exc:
        raise _extraction_http_error(exc) from exc
    except ChunkingError as exc:
        raise HTTPException(422, str(exc)) from exc
    except EmbeddingError as exc:
        raise HTTPException(503, "Local embedding model unavailable or inference failed.") from exc
    finally:
        embedding_slots.release()

    response.headers["Cache-Control"] = "no-store"
    response.status_code = 201 if persisted["created"] else 200
    return {"tenant_id": str(tenant_id), **persisted, "embedding_model": MODEL_ID,
            "persisted": True, "publication_status": "draft"}
