# Permission-Aware Multi-Tenant RAG

An independent, secure retrieval-augmented generation system for company-specific
document collections. Planned multi-format ingestion, OCR, semantic search,
document-level access control, and grounded AI answers with citations.

**Status:** Stage 1 foundation. Document processing, vector search, authenticated
API retrieval and answer generation are not implemented. The SQL security tests
must run successfully on a disposable Supabase database before Stage 1 is accepted.

## Architecture

```mermaid
flowchart TD
  U[Authenticated user] --> A[FastAPI - planned auth integration]
  A --> R[Permission-scoped retrieval - planned]
  R --> D[(PostgreSQL with pgvector and RLS)]
  R --> L[LLM with authorized evidence - planned]
  I[Document upload - planned] --> E[Parsing and OCR - planned]
  E --> C[Chunking and embedding - planned]
  C --> D
```

The database is the authority for tenant and document access. Authorization
must happen before ranking or sending any content to the LLM.

## Stage 1 setup

Python 3.12 and Git. Docker and Supabase CLI 3.8.0 for the SQL tests. No
paid services, API keys, hosted database or GPU are needed for this stage.

```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/health (liveness only) or
http://127.0.0.1:8000/docs. No document API is enabled yet.

### Database tests

From an isolated local workspace, install the Supabase CLI version listed above,
start Docker, and run:

```bash
supabase start
supabase test db
supabase stop
```

The project uses dedicated local API/database ports 56421/56422, not
MotleyFlow's default ports. Keep published Docker ports bound to localhost and
use only synthetic test data. Never link this project to a hosted database,
reuse an existing company's database, or expose the development stack publicly.
The SQL test uses fictional fixtures inside a rolled-back transaction; it
simulates trusted authenticated SQL role/subject context rather than actual
token sign-in. Later authenticated API tests must cover real user tokens.

## Roadmap

- Stage 1: Database schema, access policy, health endpoint and verification.
- Stage 2: PDF, DOCX, TXT, Markdown and scanned PDF/image ingestion (local OCR).
- Stage 3: Chunking and a local 384-dimensional embedding model.
- Stage 4: Authenticated semantic retrieval, permission filtering and ranking.
- Stage 5: LLM answers, citations and abstention.
- Stage 6: Retrieval and isolation evaluation, including attack/error cases.
- Stage 7: Reproducible demo, benchmarks and portfolio documentation.
- Future: Independently reviewed MotleyFlow integration; no coupling or database sharing now.

See [Stage 1 design and verification](docs/stage-1.md).
