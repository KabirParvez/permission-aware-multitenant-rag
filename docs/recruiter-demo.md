# Recruiter walkthrough

## Run locally

Requirements: Python 3.12, Docker, Supabase CLI 3.8.0, Tesseract English OCR
for scanned documents, Linux x64/WSL with an AVX2-capable CPU, and a freshly
cloned standalone repository. Initial setup needs internet to install
dependencies, Docker containers and pinned public model artifacts. Inference
and document processing thereafter stay local.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
supabase start
python scripts/prepare_embedding_model.py
python scripts/prepare_cross_encoder.py
python scripts/prepare_local_llm.py
python scripts/run_demo.py
```

Choose a temporary unlock code of at least 16 letters/digits/underscores/hyphens
when prompted; the code is read without echo and is not logged or stored.
Visit `http://127.0.0.1:8765/`. The launcher binds only on loopback and
automatically provisions two fictional tenants and three real Supabase user
identities. It starts its own loopback-only model worker; stop any other
instance on port 56423 first. All seeded and demo-uploaded documents are
temporary; they are removed with their users when you stop the launcher
normally (Ctrl+C). Finish with `supabase stop` if you no longer need the stack.

If a crash or hard kill prevents cleanup, remove only the demo-created
fictional tenant rows using the local Supabase administrator, or reset **this
dedicated disposable local database** after verifying there is nothing to
retain. Do not use a real or shared database. User JWTs expire normally;
restart the launcher if the temporary fixture session expires.

The demo unlock code is only a local operator capability to switch among
fictional identities. It is not customer login, OAuth, or a production
identity provider. The real underlying API uses the actual user JWT; the
demo wrapper has no service-role credential. Never deploy this launcher or
port-forward either the API or model worker.

## Two-minute demonstration

1. **Show a tenant-specific answer.** Unlock Harbor administrator, leave
   Harbor Suites selected and ask "When does breakfast start?". Show the
   exact cited text and recorded filename.
2. **Show that knowledge is scoped.** Enter the same unlock code, switch to
   Summit administrator, and ask the same question. The fixture's breakfast
   begins at a different time.
3. **Show isolation.** Switch to Harbor member and deliberately target
   Summit Lodge. Click Ask question; the backend denies the request with 403.
   This is a real authenticated membership check, not a UI-only switch.
4. **Show document ACL and warranted refusal.** Select Harbor Suites and ask
   for the private manager locker reference. A Harbor administrator can
   retrieve it; the ordinary member cannot. Ask about staff orientation to
   see the explicitly granted staff document; use Retrieve chunks if you
   want to inspect visible sources directly. The missing Wi-Fi password is
   deliberately absent. Answers and refusals are actual local model outputs,
   not scripted display text.
5. **Upload and share.** As Harbor administrator, upload a small TXT, MD or PDF
   of your own fictional policy. Newly created documents start as restricted
   drafts. Test member retrieval; then explicitly share the uploaded document
   with the tenant and repeat the member query. Upload and access changes
   are real API operations, and the browser never receives service credentials.

## Suggested spoken explanation

> I built an independent permission-aware multi-tenant RAG engine. That means
> different clients can have their own document collections, and users within
> a tenant can have different document permissions. The database filters
> allowed rows before vector search, so unauthorized content cannot be
> ranked or passed to the models.
>
> After OCR and token-aware chunking, BGE and pgvector shortlist authorized
> chunks. A local MiniLM cross-encoder ranks individual source sentences and
> Qwen selects exact evidence. The application checks permissions again after
> inference, then returns cited excerpts or abstains.
>
> My first synthetic benchmark identified poor abstention. By changing the
> evidence selection architecture and tuning on development questions only,
> I improved correct responses from 32.33% to 82.33% on the same 232-question
> regression. A separate 272-question fictional museum holdout achieved 86.40%
> overall and 95.43% correctness among actual answers. It still gave eight
> unsupported answers and wrongly refused 29 answerable queries, so I would
> not call it production-ready. All 420 security probes across the three
> benchmark runs passed without an observed scope violation.

## CV bullet (measured, not a production claim)

- Developed a permission-aware multi-tenant RAG engine using FastAPI,
  PostgreSQL/pgvector RLS, OCR and local BGE/MiniLM/Qwen models; improved
  overall correctness from 32.3% to 82.3% on a 232-question synthetic
  regression and validated 86.4% on a separate 272-question holdout, with
  420 security probes passed across three synthetic benchmark runs.

## Verify

```bash
python -m unittest discover -s tests -v
python scripts/run_demo.py --verify
```

The second command provisions and cleans temporary fixtures automatically,
exercises the actual mounted API and real tokens, and checks actual local model
answers, denied requests, ACLs and upload/sharing. It requires the local stack
and prepared models. It prints pass only after assertions succeed. It is not
a production load test or an independent penetration test. GitHub CI additionally installs a CI-only headless Chromium browser and runs the same real fixture through the workbench, verifies tenant-specific answers and a denied cross-tenant request, and preserves actual synthetic-data screenshots as the `rag-demo-screenshots` artifact. No browser dependency is required to use the local demo.

See [architecture](architecture.md) and [verified benchmark results](benchmark-results.md)
for the full methodology and caveats.

## Verified Stage 7 result

[GitHub Actions run 53168506263](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53168506263)
passed 128 Python tests, 75 SQL assertions, all live model/API checks, and a real
headless Chromium session. The browser ran the actual local models and
authenticated API, confirmed differing tenant answers with citations, denied
a cross-tenant request with HTTP 403, verified responsive width and locked the
session. The separate live API demo verification checked private/granted
documents, anonymous access, unsupported answers, uploading and explicit
internal sharing.

The three screenshots below are the original synthetic-data captures from
that successful run (artifact ID 18413461762), preserved in the repository.

- [Authorized answer](demo/authorized-answer.png)
- [Cross-tenant denial](demo/cross-tenant-denied.png)
- [Responsive mobile layout](demo/mobile-denied.png)

The browser was installed in CI because the local execution environment did
not have a usable browser binary. No public service was deployed; the demo
is launched locally. The screenshots are examples of real fixture results,
not evidence that all future queries will be correct.
