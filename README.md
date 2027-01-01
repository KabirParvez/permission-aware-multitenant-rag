# Permission-Aware Multi-Tenant RAG

An independent, secure retrieval-augmented generation system for company-specific
document collections. Multi-format extraction, OCR, local embeddings, permission-aware semantic search,
document-level access control, and evidence-bound AI answers with citations.

**Status:** Verified standalone AI engineering portfolio project with a local,
permission-aware demo. No public chatbot or MotleyFlow integration.

## Measured results

| Benchmark | Overall correct | Correct among actual answers |
| --- | ---: | ---: |
| Original hotel RAG | 75/232 (32.33%) | 75/232 (32.33%) |
| Hotel regression after MiniLM | 191/232 (82.33%) | 124/125 (99.20%) |
| Fresh museum holdout after MiniLM | 235/272 (86.40%) | 167/175 (95.43%) |

Stage 6.2 evaluated 768 synthetic question instances across three separate
corpora; 420 security probes passed, 506 citations were valid, and no scope
violations were observed in those tests. The fresh holdout had eight wrong
unsupported answers and 29 false refusals. Its median warm sequential CPU
response was 1.35 s. This is not production evaluation or proof of security.

[Verified results and limitations](docs/benchmark-results.md) ·
[GitHub benchmark](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53165534342)

## Local demo

Follow the [recruiter walkthrough](docs/recruiter-demo.md) to run the temporary
two-tenant workbench. It uses actual Supabase user tokens, the same FastAPI
routes and local models; switching identity does not bypass RLS. Try differing
tenant answers, a cross-tenant 403, private versus shared documents, citation
inspection, abstention and upload. It is a loopback-only fictional demo, not
a customer-facing login service.

![Authorized answer with a real source citation in the local workbench](docs/demo/authorized-answer.png)

[Cross-tenant access denied](docs/demo/cross-tenant-denied.png) ·
[Mobile layout](docs/demo/mobile-denied.png) ·
[Live Chromium verification](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53168506263).
These are screenshots from an actual CI browser session against the real local
pipeline and fictional records, not mockups.

Once the isolated local stack, dependencies, and pinned BGE, MiniLM and Qwen
artifacts are prepared:
```bash
python scripts/run_demo.py
# Open http://127.0.0.1:8765/ with the temporary unlock code.
```

## Architecture

```mermaid
flowchart TD
  U[Authenticated user] --> A[FastAPI - membership check]
  A --> Q[Local BGE query embedding]
  Q --> R[Permission-scoped exact cosine retrieval]
  R --> D[(PostgreSQL with pgvector and RLS)]
  A --> P[Internal document ACL management]
  P --> D
  R --> M[MiniLM sentence cross-encoder]
  M --> L[Local Qwen evidence selection]
  L --> V[Validate evidence IDs and recheck RLS]
  V --> X[Exact excerpts with citations or abstention]
  I[Authenticated document upload] --> E[Parsing and OCR]
  E --> C[Token-aware chunking and local embeddings]
  C --> T[Atomic admin-only write]
  T --> D
```

The database is the authority for tenant and document access. Authorization
must happen before ranking or sending content to any model. See the full
[architecture and ERD](docs/architecture.md).

## Local setup

Python 3.12 and Git. Docker and Supabase CLI 3.8.0 for the SQL tests. No
paid services, hosted database or GPU are needed. An isolated local Supabase project and Tesseract English OCR are needed for authenticated preview/OCR.

```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/health (liveness only) or
http://127.0.0.1:8000/docs. The extraction preview route is admin-only and requires locally configured Supabase Auth. Persistent ingestion also requires the pinned local model.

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
token sign-in. Stage 2 adds a real-token test, using a local-only synthetic fixture.

### Extraction preview

Install Tesseract with English language data from the official OS package
manager. Set SUPABASE_URL to the isolated local project's API origin and
SUPABASE_ANON_KEY to its public/anon key using the local shell environment.
Do not use a service-role key. An authenticated tenant admin may submit raw
file bytes as a preview:

```bash
curl --fail-with-body -X POST "http://127.0.0.1:8000/tenants/$TENANT_ID/documents/extract" \
  -H "Authorization: Bearer $USER_TOKEN" \
  -H "X-Filename: brochure.pdf" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @brochure.pdf
```

Output includes sections, source page and method, and persisted=false.
Do not use actual customer files in development. To verify real local user
tokens, after starting the disposable Supabase stack:

```bash
python scripts/verify_stage2_live.py
```

### Persistent ingestion (Stage 3)

Provision the public, pinned BGE model once, before running the API. The
document text is encoded locally on CPU; no paid embedding API is called.

```bash
python scripts/prepare_embedding_model.py
python scripts/verify_stage3_live.py  # requires the isolated local Supabase stack
```

Use the same headers/body as the preview example but POST to
`/tenants/$TENANT_ID/documents` (without `/extract`). The route returns
201 for a new document or 200 for a same-tenant duplicate. It writes one
restricted draft document and all its vectors transactionally. Source bytes
are not retained; only metadata, extracted chunks and embeddings are stored.
Normal members cannot read restricted drafts unless explicitly granted access.
No public publication or anonymous retrieval is available. See [Stage 3 design](docs/stage-3.md).

### Semantic search (Stage 4)

An authenticated active member (including admins) can retrieve evidence by
meaning within a single selected tenant:

```bash
curl --fail-with-body -X POST "http://127.0.0.1:8000/tenants/$TENANT_ID/search" \
  -H "Authorization: Bearer $USER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query":"When is breakfast served?", "top_k":5, "min_similarity":0.3}'
```

Returns matching chunk text, document ID, filename, page (if known), source method
and cosine similarity. Empty matches are valid, not errors. No generated answer.
Only eligible ready documents with the same pinned embedding revision enter exact
ranking. 0.3 is an uncalibrated initial threshold, not a confidence probability.

Tenant admins can atomically replace **internal** access settings. For example,
share a draft with all active members (the document remains a draft):

```bash
curl --fail-with-body -X PUT "http://127.0.0.1:8000/tenants/$TENANT_ID/documents/$DOCUMENT_ID/access" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"access_level":"tenant", "allowed_user_ids":[]}'
```

Use `restricted` and same-tenant user UUIDs to create explicit grants, or
`restricted` with an empty array to revoke all non-admin access. These are
complete replacement settings, not additive changes. No access to external
tenants or anonymous visitors is granted.

```bash
python scripts/verify_stage4_live.py  # isolated local Supabase + provisioned model
```

See [Stage 4 design](docs/stage-4.md).

### Evidence-bound LLM answers (Stage 5)

On Linux x64 (including WSL on Windows), provision verified public weights
and the pinned llama.cpp CPU runtime. The model file is about 491 MB and the
runtime archive is additional. No customer documents are sent anywhere.

```bash
python scripts/prepare_local_llm.py
# Stage 6.2: required local CPU cross-encoder (x64 AVX2).
python scripts/prepare_cross_encoder.py
export RAG_LLM_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
# Start in the same environment; use a second terminal for API commands with
# the same RAG_LLM_API_KEY (keep it private, never paste keys into source).
python scripts/run_local_llm.py
```

The model worker binds only to 127.0.0.1:56423 and requires its own local
random key. Start the API with the same key and the Stage 3 model and local
Supabase configuration. The answer endpoint is available to authorized active
tenant members:

```bash
curl --fail-with-body -X POST "http://127.0.0.1:8000/tenants/$TENANT_ID/answer" \
  -H "Authorization: Bearer $USER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query":"When does breakfast start?","top_k":3,"min_similarity":0.3}'
```

The answer response is either `answered` with exact excerpts and citations
(document, chunk, filename, page, offsets and quote), or `abstained` with no
citations. Provider failure is an explicit 503, not a fabricated response.
The small instruction model generates structured evidence IDs; the server
renders their original wording. This is extractive RAG, not unrestricted
paraphrasing. Document accuracy and relevance aren't guaranteed by citations.

To verify the full local pipeline with fictional real-token fixtures, stop any
manually started model worker, start the isolated Supabase stack and run:

```bash
python scripts/verify_stage5_live.py
```

See [Stage 5 design](docs/stage-5.md).

### Evaluation (Stage 6)

The versioned synthetic benchmark contains 100 documents across four fictional
tenants and 280 labeled queries (48 dev retrieval-only, 232 held-out full RAG),
plus 140 independently counted security probes. It uses actual BGE, Qwen,
Supabase, user tokens and our API, not mocked answers. Quality metrics and
failures are reported without filtering; data are synthetic correlated variants,
not a production benchmark. A separate GitHub Actions workflow preserves
JSON summary, per-case outcomes, security checks and the exact dataset.

```bash
RAG_EVAL_DATASET=legacy python scripts/evaluate_rag.py  # original exposed regression corpus
RAG_EVAL_DATASET=fresh python scripts/evaluate_rag.py   # exposed workspace regression
RAG_EVAL_DATASET=museum python scripts/evaluate_rag.py  # newly frozen museum holdout
```

See [Stage 6 evaluation protocol](docs/stage-6.md) for metric definitions and limitations.

### Answer-quality optimisation (Stage 6.1)

The initial benchmark measured only 32.33% strict overall answer accuracy and
no correct abstentions despite excellent retrieval and exact citations. A
development-only calibration selected a sentence-level cosine floor of 0.80.
The API now reranks authorized sentences with the existing BGE model and asks
the local Qwen model for at most one exact excerpt per explicitly separated
question part; any unsupported part causes abstention. The floor is server-owned
and is not the caller's chunk retrieval threshold. No additional model is needed.

On the 80 synthetic development instances, the selected threshold rejected
all 48 unsupported questions but accepted only 16 of 32 correct top spans.
This is a deliberate conservative trade-off, **not** end-to-end answer accuracy.
The fresh test set contains 264 questions across 100 separately authored
fictional workspace documents. Its hash was frozen before calibration results.
See [Stage 6.1 design and calibration](docs/stage-6.1.md) and the [full development grid](evaluation/reports/calibration-v1.json).

### Dedicated cross-encoder reranker (Stage 6.2 candidate)

The Stage 6.1 BGE sentence reranker improved refusal behavior, but coverage was
low. Stage 6.2 retains BGE for database retrieval and uses the pinned quantized
MiniLM MS MARCO cross-encoder to jointly score the question and each eligible
source span. It requires an AVX2-compatible x64 CPU and approximately 23.2 MB
of additional model weights, plus the tokenizer. Download explicitly with
`python scripts/prepare_cross_encoder.py`; no document content is sent to a
model provider. The server-owned relevance floor is a raw logit of 1.0, not a
probability. Missing or invalid reranker weights fail closed with 503.

On the same 152 development questions, correct top-span positive acceptance
rose from 27/80 to 45/80; both policies rejected 64/72 unsupported questions.
The selection method still makes mistakes. A fresh 272-question fictional
museum test (including longer policies and partially answerable questions)
was locked before calibration. The full benchmark compares both earlier
exposed sets and the new holdout. The cross-encoder improved the exposed hotel regression to 82.33% overall correctness and achieved 86.40% on the newly frozen museum test.

See [Stage 6.2 experiment](docs/stage-6.2.md) and the [verified benchmark results](docs/benchmark-results.md).

## Roadmap

- Stage 1: Database schema, access policy, health endpoint and verification (passed).
- Stage 2: Authorized extraction preview for PDF, DOCX, TXT, Markdown and scanned PDF/image ingestion (passed).
- Stage 3: Chunking, local 384-dimensional embedding model and durable ingestion (passed).
- Stage 4: Authenticated semantic retrieval, permission filtering and ranking (passed).
- Stage 5: Local evidence-bound LLM answers, citations and abstention (passed).
- Stage 6: Retrieval and isolation evaluation, including attack/error cases (benchmark completed; answer-quality gap identified).
- Stage 6.1: BGE sentence reranking and conservative abstention (verified benchmark; separate candidate branch).
- Stage 6.2: Dedicated MiniLM cross-encoder (actual calibration, verification and three-corpus evaluation passed).
- Stage 7: Local real-token workbench, verified-results documentation, architecture, recruiter walkthrough and actual Chromium demo (verified).
- Future: Independently reviewed MotleyFlow integration; no coupling or database sharing now.

See [Stage 1 design](docs/stage-1.md) and [Stage 2 design, limitations and verification](docs/stage-2.md).
