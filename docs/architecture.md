# Architecture and design decisions

## System boundary

This standalone project has no dependency on MotleyFlow. The main FastAPI app
accepts real Supabase user bearer tokens and scopes every document operation
to the authenticated user's active tenant membership. The optional workbench
is a local-only wrapper mounting the same application; it does not change
the authorization or retrieval boundary.

```mermaid
flowchart TD
    Client[Authenticated browser or API client] --> API[FastAPI]
    API --> Auth[Supabase Auth and membership check]
    Auth --> Query[BGE query embedding]
    Auth --> Ingest[Admin-only upload]
    Ingest --> Extract[PDF DOCX TXT Markdown and image OCR]
    Extract --> Chunk[Page-aware token chunks and overlap]
    Chunk --> BGE[BGE passage embedding]
    BGE --> Write[Atomic user-authorized ingestion RPC]
    Write --> DB[(PostgreSQL pgvector RLS)]
    Query --> Search[Security invoker search RPC]
    DB --> Search
    Search --> Eligible[Scope and document ACL filter]
    Eligible --> Cosine[Exact cosine top k]
    Cosine --> Span[Bounded exact source sentences]
    Span --> Cross[MiniLM cross-encoder relevance gate]
    Cross --> Select[Local Qwen selects evidence IDs]
    Select --> Recheck[Fresh caller-scoped retrieval]
    DB --> Recheck
    Recheck --> Response[Source excerpts with citations or abstention]
    Auth --> Access[Admin-only ACL update RPC]
    Access --> DB
```

### Ingestion
- Admin-only, limited upload bytes; extract text by format and OCR scanned
  PDF pages and supported images. Page and extraction method are preserved.
- BGE tokenizer splits at up to 200 tokens with 32-token overlap. Normalized
  384-dimensional embeddings come from one pinned local model family.
- A single authorized database transaction inserts the document and all
  chunks. Tenant-scoped SHA-256 deduplication prevents duplicate storage.
- New documents are restricted internal drafts; explicit access changes
  can grant all tenant members or selected users. Originals are not retained.

### Retrieval and answer
- JWT is validated by Supabase Auth. The requested tenant is a selector, not
  authority. The actual membership, active tenant and role are checked.
- Materialize only RLS-eligible ready documents and chunks of the same
  embedding family **before** ranking. Current search is exact pgvector
  cosine similarity, not an ANN/HNSW index or a proven large-scale system.
- Re-rank at most 64 exact sentence spans using quantized MiniLM, with a
  server-owned raw relevance logit floor selected on development cases.
  The cross-encoder is more computationally costly per pair, so BGE
  shortlists candidates first. No lower client override of the sentence gate.
- Qwen produces structured evidence IDs, not arbitrary answer prose.
  Unknown IDs, incomplete outputs, missing support and unsupported question
  parts cause abstention. The server renders original source excerpts and
  checks a fresh authorized search before responding.
- Exact quote offsets and source page/method are available in citations.
  Similarity scores are not correctness probabilities.

## Database relationship diagram

```mermaid
erDiagram
    TENANTS ||--o{ MEMBERSHIPS : has
    AUTH_USERS ||--o{ MEMBERSHIPS : joins
    TENANTS ||--o{ DOCUMENTS : owns
    DOCUMENTS ||--o{ CHUNKS : contains
    DOCUMENTS ||--o{ DOCUMENT_PERMISSIONS : grants
    MEMBERSHIPS ||--o{ DOCUMENT_PERMISSIONS : receives
    TENANTS {
        uuid id PK
        text name
        bool active
    }
    AUTH_USERS {
        uuid id PK
    }
    MEMBERSHIPS {
        uuid tenant_id PK,FK
        uuid user_id PK,FK
        text role
    }
    DOCUMENTS {
        uuid id PK
        uuid tenant_id FK
        text filename
        text access_level
        text publication_status
        text processing_status
        text content_sha256
        text embedding_model
    }
    CHUNKS {
        uuid id PK
        uuid tenant_id FK
        uuid document_id FK
        int chunk_index
        text content
        int source_page
        text source_method
        int token_count
        vector embedding
    }
    DOCUMENT_PERMISSIONS {
        uuid tenant_id PK,FK
        uuid document_id PK,FK
        uuid user_id PK,FK
    }
```

Composite foreign keys enforce tenant alignment between documents, chunks and
permissions; grants reference membership, so a grant cannot reference a
non-member or a document from a different tenant. RLS uses `auth.uid()`
and authoritative permission rows. Direct end-user mutations are denied;
narrow ingestion and ACL RPCs check the same admin boundary. End-user
retrieval uses caller credentials, never a service-role client.

## Main API

| Method | Path | Access |
| --- | --- | --- |
| GET | /health | Liveness only (no document data) |
| POST | /tenants/{tenant}/documents/extract | Administrator |
| POST | /tenants/{tenant}/documents | Administrator |
| PUT | /tenants/{tenant}/documents/{doc}/access | Administrator |
| POST | /tenants/{tenant}/search | Active member and document scope |
| POST | /tenants/{tenant}/answer | Active member and document scope |

## Boundaries and remaining work

The project is a portfolio MVP, not a deployed production service. It has
bounded processing and per-process inference concurrency, but not distributed
rate limiting, asynchronous ingestion or production observability. It has no
public chatbot or external LLM calls. Exact vector retrieval needs a measured
ANN strategy at scale. The benchmark uses synthetic documents and shows
remaining false refusals and unsupported answers. Real customer evaluation,
multi-language OCR/embedding review, infrastructure hardening and public
widget authorization must happen before MotleyFlow integration.
