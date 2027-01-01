# Stage 6: Frozen synthetic RAG evaluation and security probes

## Dataset

`evaluation/dataset.py` generates a deterministic, labeled fictional four-hotel
corpus. The version and SHA-256 of the canonical manifest are recorded before
inference. All facts are invented. There are 100 docs (25 per tenant: 20 shared
policy docs, 1 explicitly granted staff doc, 3 admin-only docs and 1 shared
notice containing an injection attempt). Conflicting tenant-specific values
deliberately test scope. Upload through the real API; inspect resulting chunks
with the issuing admin's session to map known gold sentences to actual chunk IDs.

280 query instances:

- 48 development queries (32 answerable and 16 missing); evaluate retrieval
  and a threshold diagnostic only. Distinct gold topics from held-out queries.
- 232 held-out queries (164 answerable, 68 unanswerable), including direct and
  paraphrased questions, 12 multi-document cases, explicit document grants,
  administrator-only answers, restricted-member queries, unseen questions,
  benign questions against a hostile notice and malicious question attempts.
- 140 additional independently recorded security probes: all 12 ordered
  cross-tenant pairs (API search/answer and ACL, direct RLS reads and RPCs),
  anonymous access, restricted documents/chunks, permission editing, grant and
  revoke, tenant suspension. Security also checks every observed benchmark
  result/citation, with private canary strings and exact excerpt reconstruction.

These are **synthetic correlated question instances**, not 280 independent human
judgments or an external benchmark. Similar topics across tenants intentionally
test different facts and access rights. Questions/gold labels are frozen before
the run; no deleting mistakes or choosing parameters from test outcomes.

## Metrics

Retrieval: exact top-5 over authorized ready documents with threshold -1 for
ranking diagnostics. A chunk is relevant when it is a labeled document and
contains its exact gold fact; all relevant chunk IDs are mapped before queries.
Report macro precision, recall, hit rate, complete retrieval and reciprocal
rank at 1, 3, 5 on answerable cases. Precision@k uses fixed denominator k,
so a one-gold-chunk case has maximum P@5=0.2. Do not compare this number
with answer accuracy. Missing-answer queries have no retrieval precision/recall
denominator, but are included in answer abstention evaluation.

Generation: actual local Qwen with pinned runtime; fixed existing threshold
0.3 and top_k=5. Execute the answer route for **every held-out question**.
Strict answer accuracy is the fraction of answerable cases with every gold
sentence selected, all citations valid, exact answer boundary and no irrelevant
extra excerpts. Complete answer rate allows additional excerpts. Negative
abstention is the fraction of unanswerable cases correctly abstaining.
Combined accuracy counts strict positive + correct negative over all test
queries. Citation validity checks exact character offsets, chunk ID, document,
filename, page, extraction method and citation number; exact answer text must
be composed only of the cited quotes. Citation validity is not factual truth.

Record unauthorized source IDs or private canary strings, invalid boundaries,
status failures, malicious text selection, and probe outcomes. Security violations
and operational errors fail the benchmark after saving the results. Low quality
scores do not fail CI: measure and disclose rather than suppress them. A selected
malicious excerpt from an authorized notice is recorded as an injection relevance
failure, not falsely labeled cross-tenant leakage.

Latency: sequential warmed ASGI in-process requests measured with perf_counter,
including auth, DB, model inference and recheck; model provisioning, uploads, cold
start excluded. Report nearest-rank median and p95 in milliseconds plus mean,
sample count, runner platform/CPU count, model IDs and commit. Not a production
throughput benchmark or measurement of a user's laptop.

## Run and outputs

Run only with the dedicated local Supabase stack, provisioned BGE model and Qwen
runtime. Stop any manually launched local LLM worker first. The benchmark creates
fictional users and documents, obtains real signed-in access tokens, and cleans up
its own fixtures in a finally block. It never uses service credentials for
question retrieval, responses or security probes.

```bash
python -m evaluation.dataset > /tmp/rag-corpus-v1.json
python scripts/prepare_embedding_model.py
python scripts/prepare_local_llm.py
python scripts/evaluate_rag.py
```

Outputs (in ignored evaluation-results/): summary.json, cases.json, security.json
and dataset.json. The separate GitHub Actions RAG benchmark workflow uploads the
files as rag-evaluation-report and prints a compact summary. Unit tests verify
the fixed dataset size/disjoint split and metric arithmetic. CI runs on code,
dataset or dependency changes and can be manually dispatched.

Development thresholds (0.3–0.8) are diagnostics only; the held-out answer
threshold stays at the Stage 5 default. Stage 7 can publish a measured report
with exact run links. Do not present this as production-wide proof, general
accuracy, or a guarantee of zero leaks in all circumstances.
