import asyncio
import hashlib
from uuid import UUID

from pydantic import BaseModel, ValidationError

from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.auth import bearer_token, get_authorizer
from app.answers import (AnswerRequest, GeneratorUnavailable, InvalidSelection, abstained,
                         render_answer, select_evidence, still_authorized)
from app.chunking import ChunkingError
from app.embeddings import EmbeddingError, MODEL_ID, QueryValidationError, prepare_chunks, prepare_query
from app.extraction import ExtractionError, MAX_UPLOAD_BYTES, validate_filename
from app.ingestion import extract_isolated
from app.persistence import persist_document
from app.retrieval import AccessRequest, SearchRequest, search_chunks, set_document_access
from app.cross_encoder import (CROSS_ID, CROSS_THRESHOLD, CrossEncoderError,
                               prepare_cross_candidates as prepare_answer_candidates)

app = FastAPI(
    title="Permission-Aware Multi-Tenant RAG",
    description="Authenticated document ingestion, permission-aware search, and evidence-bound local LLM answers.",
    version="0.6.2",
)

# Bound CPU/memory consumption per server process. These are not global quotas.
extraction_slots = asyncio.Semaphore(2)
embedding_slots = asyncio.Semaphore(1)
generation_slots = asyncio.Semaphore(1)


@app.get("/health", tags=["operations"])
def health() -> dict[str, str]:
    """Process liveness only. This does not assert database or model readiness."""
    return {"status": "ok", "stage": "answers"}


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

MAX_JSON_BYTES = 16 * 1024


async def _read_json(request: Request, model: type[BaseModel]):
    # Authenticate before this function; don't buffer unbounded request bodies.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Send application/json.")
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise HTTPException(415, "Compressed HTTP request bodies are unsupported.")
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for block in request.stream():
                if len(body) + len(block) > MAX_JSON_BYTES:
                    raise HTTPException(413, "JSON body exceeds 16 KiB.")
                body.extend(block)
    except TimeoutError as exc:
        raise HTTPException(408, "Request exceeded its time limit.") from exc
    try:
        return model.model_validate_json(bytes(body))
    except ValidationError as exc:
        # Do not echo query text, submitted user IDs, or invalid JSON.
        raise HTTPException(422, "Invalid request parameters.") from exc


def _json_schema(model: type[BaseModel]) -> dict:
    return {"requestBody": {"required": True, "content": {
        "application/json": {"schema": model.model_json_schema()}
    }}}


async def _embed_query(query: str):
    await _acquire(embedding_slots)
    try:
        vector = await run_in_threadpool(prepare_query, query)
    except QueryValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    except EmbeddingError as exc:
        raise HTTPException(503, "Local embedding model unavailable or inference failed.") from exc
    finally:
        embedding_slots.release()
    return vector


@app.post("/tenants/{tenant_id}/search", tags=["retrieval"], openapi_extra=_json_schema(SearchRequest))
async def search(tenant_id: UUID, request: Request, response: Response) -> dict:
    """Return only authorized internal chunks. No LLM calls or public retrieval."""
    token = bearer_token(request)
    authorizer = get_authorizer()
    await authorizer.require_member(token, tenant_id)
    params = await _read_json(request, SearchRequest)
    vector = await _embed_query(params.query)
    matches = await search_chunks(authorizer, token, tenant_id, params, vector)
    response.headers["Cache-Control"] = "no-store"
    return {"tenant_id": str(tenant_id), "embedding_model": MODEL_ID,
            "top_k": params.top_k, "min_similarity": params.min_similarity, "matches": matches}


@app.put("/tenants/{tenant_id}/documents/{document_id}/access", tags=["permissions"],
         openapi_extra=_json_schema(AccessRequest))
async def document_access(tenant_id: UUID, document_id: UUID, request: Request, response: Response) -> dict:
    """Replace internal access settings; grants never cross tenant boundaries."""
    token = bearer_token(request)
    authorizer = get_authorizer()
    await authorizer.require_admin(token, tenant_id)
    params = await _read_json(request, AccessRequest)
    result = await set_document_access(authorizer, token, tenant_id, document_id, params)
    response.headers["Cache-Control"] = "no-store"
    return {"tenant_id": str(tenant_id), **result}

@app.post("/tenants/{tenant_id}/answer", tags=["answers"], openapi_extra=_json_schema(AnswerRequest))
async def answer(tenant_id: UUID, request: Request, response: Response) -> dict:
    """Answer only from authorized evidence; cite exact source spans or abstain."""
    token = bearer_token(request)
    authorizer = get_authorizer()
    await authorizer.require_member(token, tenant_id)
    params = await _read_json(request, AnswerRequest)
    vector = await _embed_query(params.query)
    matches = await search_chunks(authorizer, token, tenant_id, params, vector)
    response.headers["Cache-Control"] = "no-store"
    base = {"tenant_id": str(tenant_id), "embedding_model": MODEL_ID,
            "reranker_model": CROSS_ID, "reranker_logit_threshold": CROSS_THRESHOLD}
    evidence = []
    try:
        if not matches:
            return {**base, **abstained("no_eligible_evidence", 0, 0)}
        await _acquire(embedding_slots)
        try:
            groups = await run_in_threadpool(prepare_answer_candidates, params.query, vector, matches, tenant_id)
        finally:
            embedding_slots.release()
        if not groups:
            return {**base, **abstained("insufficient_sentence_support", len(matches), 0)}
        evidence = list({e.id: e for _, group in groups for e in group}.values())
        selected = []
        await _acquire(generation_slots)
        try:
            for part, group in groups:
                choice = await select_evidence(part, group, max_selections=1)
                if not choice:
                    return {**base, **abstained("model_found_no_answer", len(matches), len(evidence), attempted=True)}
                if len(choice) != 1 or choice[0] not in group:
                    raise InvalidSelection("Unverifiable subgroup selection.")
                if choice[0] not in selected:
                    selected.extend(choice)
        finally:
            generation_slots.release()
    except (EmbeddingError, CrossEncoderError, GeneratorUnavailable) as exc:
        raise HTTPException(503, "Local embedding, reranker or answer model unavailable.") from exc
    except QueryValidationError:
        return {**base, **abstained("unsupported_question_structure", len(matches), len(evidence))}
    except InvalidSelection:
        return {**base, **abstained("unverifiable_model_output", len(matches), len(evidence), attempted=True)}
    # Recheck every passage supplied to the model, using caller-scoped retrieval.
    fresh = await search_chunks(authorizer, token, tenant_id, params, vector)
    if not still_authorized(evidence, fresh):
        return {**base, **abstained("evidence_changed", len(matches), len(evidence), attempted=True)}
    return {**base, **render_answer(selected, len(matches), len(evidence))}
