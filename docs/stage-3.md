# Stage 3: Chunking, embeddings and atomic ingestion

## Decisions

- Use the actual pinned quantized BGE-small-en-v1.5 ONNX model with FastEmbed
  on CPU (384 dimensions). A separate provisioning command downloads public
  model files and records their SHA-256 hashes. No uploaded text leaves the
  application for embedding. The same model revision must be used for future
  query embeddings. English is the supported MVP language.
- Pin Tokenizers 0.22.2 explicitly: its 1.x API removed original character
  offsets and the padding/truncation methods needed by the chunker. A separate
  real-tokenizer test in CI checks offsets, Unicode, overlap and disabling
  padding/truncation without downloading the model.
- Split extracted sections using the model tokenizer, staying within each
  page/section. Use 200-token maximum windows, 32-token target overlap,
  maximum 192 chunks and 4096 characters per chunk. Reject excess rather than
  silently truncating. Store original text, page when applicable, extraction
  method, token count, ordinal and normalized vector.
- Only an authenticated tenant admin is allowed to ingest. FastAPI checks
  authorization before reading the body and the database checks the current
  membership again before writing. A SECURITY DEFINER RPC has a fixed search
  path, explicit grants, active tenant/admin checks, and bounded payload.
  Direct authenticated table inserts remain prohibited. Database constraints
  keep each chunk and document in the same tenant.
- Write the document and all chunks in a single transaction, as a restricted
  draft. If one insert fails, all changes roll back. A per-tenant file SHA-256
  unique constraint supports safe retries. Different tenants may independently
  upload identical files; duplicates in one tenant return the existing ID.
- Original uploaded file bytes are not saved; the text and its metadata are.
  No publishing or retrieval endpoint yet.

## Verification

Run `python -m unittest discover -s tests -v` (52 tests including mock-inference
and OCR tests), `supabase test db` (27 foundation + 21 ingestion assertions),
then both real-token scripts after provisioning the model. GitHub Actions
performs these checks on the disposable stack. The Stage 3 live script checks
real model shape, finite unit vectors, token counts, source provenance, sample
semantic relevance ordering, authenticated persistence, duplicates, tenant
isolation and revoked/insufficient access. A single synthetic relevance probe
does not establish retrieval quality; that evaluation comes later.

## Remaining limitations

This is synchronous and per-process concurrency-limited, not a durable worker
queue. The 10 MiB upload and extraction resource limits apply, plus the chunk
bound. Large files may need to be split. Duplicate retry still repeats parsing
and inference before the transactional deduplication check. A tenant admin
could directly invoke the authorized RPC with their own same-tenant vectors;
the database validates shape and normalization, not model provenance or actual
token counts. This does not grant cross-tenant access, but an untrusted-admin
model would need a controlled backend write path. No write-back into MotleyFlow,
LLM API, paid service, or production deployment is involved.
