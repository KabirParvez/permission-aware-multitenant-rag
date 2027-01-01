import asyncio
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.auth import bearer_token, get_authorizer
from app.extraction import ExtractionError, MAX_UPLOAD_BYTES, validate_filename
from app.ingestion import extract_isolated

app = FastAPI(
    title="Permission-Aware Multi-Tenant RAG",
    description="Standalone document retrieval service. Authenticated extraction preview; no persistent document upload yet.",
    version="0.2.0",
)

# Bound CPU/memory consumption per server process. This is not a global quota.
extraction_slots = asyncio.Semaphore(2)


@app.get("/health", tags=["operations"])
def health() -> dict[str, str]:
    """Process liveness only. This does not assert database readiness."""
    return {"status": "ok", "stage": "ingestion"}


@app.post("/tenants/{tenant_id}/documents/extract", tags=["ingestion"])
async def preview_document(tenant_id: UUID, request: Request, response: Response) -> dict:
    """Admin-only raw upload preview. Content is not persisted or published."""
    token = bearer_token(request)
    await get_authorizer().require_admin(token, tenant_id)

    try:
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
        try:
            await asyncio.wait_for(extraction_slots.acquire(), timeout=1)
        except TimeoutError:
            raise HTTPException(503, "Document processing is busy. Try again later.")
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
            result = await run_in_threadpool(extract_isolated, bytes(body), extension)
        finally:
            extraction_slots.release()
    except ExtractionError as exc:
        status = (
            413 if exc.code == "file_too_large" else
            415 if exc.code == "unsupported_format" else
            503 if exc.code == "ocr_unavailable" else
            504 if exc.code in {"ocr_timeout", "extraction_timeout"} else 422
        )
        raise HTTPException(status, {"code": exc.code, "message": exc.message}) from exc

    response.headers["Cache-Control"] = "no-store"
    return {"tenant_id": str(tenant_id), "filename": names[0], **result, "persisted": False}
