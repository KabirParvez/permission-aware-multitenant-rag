# Stage 5: Evidence-bound local RAG answers

## Pipeline and model choices

- Authenticated POST /tenants/{tenant_id}/answer accepts a question, top-k
  (1–5) and minimum similarity (0.3–1). The ceiling is smaller than /search
  to bound context. No supplied tenant IDs, source IDs, context, roles, model
  endpoints or instructions are trusted from the caller.
- Reuse Stage 4 BGE embedding and exact caller-scoped RLS search. Split selected
  chunk contents into contiguous sentence/line excerpts. Limit the context to
  12 candidate passages, 600 UTF-8 bytes each, 3200 serialized prompt bytes.
  Omit duplicate and over-budget candidates without inventing or silently
  truncating excerpts. The model's 4096-token context reserves space for chat
  template tokens and up to 128 generated tokens.
- Qwen2.5-0.5B-Instruct Q4_K_M GGUF (official Qwen repo, pinned
  df5bf01389a39c743ab467d734bf501681e041c5, published SHA-256), served with
  official llama.cpp Linux x64 CPU release b13847 (published attested archive
  SHA-256). The model file is about 491 MB; runtime, context and inference
  require additional storage/RAM. No claim that a particular laptop has been
  benchmarked. Explicit preparation downloads only public artifacts; inference
  happens on the local machine. Runtime accepts a dedicated local key, binds
  to loopback only, no external network/proxy, no UI/tools, no response/LLM
  prompt caching or persisted server logs. No Supabase key goes to the model.
- JSON schema constrains the LLM to emit up to three known source IDs or
  an empty array. Validate the emitted response again in Python. The model
  cannot create citations, source filenames or freeform answer text. Render
  exact source excerpts with deterministic citation numbers, and verify access
  against a fresh user-scoped search after generation. No stale-source answer
  if the relevant context disappeared or changed between those snapshots.
- Input documents and questions are untrusted data. JSON encodes them as data
  and literal chat-template angle brackets are escaped; the model has no
  tools or access to other tenants. These controls enforce the output
  boundary, not perfect resistance to semantic prompt injection. A malicious
  authorized document can still cause the model to select irrelevant text.
- No qualifying evidence or context fits: abstain without contacting LLM.
  Invalid/malformed/truncated citation selections: abstain. Explicit model
  abstention: empty citations. Unavailable model or failed backend: HTTP 503;
  forbidden membership: 403. No external fallback.

## What the answer guarantees (and does not)

This is **extractive generation**: the LLM chooses evidence, and the application
renders exact excerpts with chunk-level character offsets, not unconstrained
natural-language synthesis. This prevents unsupported generated words entering
the answer, but it does not establish factual truth, completeness, relevance
or absence of misleading/contradictory authorized source content. Excerpt
boundaries may omit necessary context. Stage 6 evaluates retrieval and answer
quality with a labeled corpus and adversarial fixtures.

The post-generation RLS recheck is a fresh snapshot, not a lock across inference
and response delivery; revocations after the last snapshot cannot retroactively
erase information. Exact search is repeated to fail closed when the candidate
set changes. The local model process is a trusted component; localhost is not
a complete sandbox. The supported launch script verifies the model/archive,
uses a single slot, dedicated random key, no prompt logs and no external
fallback. Production isolation, rate limits and deployment remain future work.

## Verification

90 Python tests (including 20 new answer/transport/evidence tests), 75 SQL
assertions, existing real-token/model tests, and new real local Qwen end-to-end
fixture. Stage 5 live checks actual autoregressive evidence selection, exact
excerpt/citation offsets against caller-readable PostgreSQL rows, distinct
tenant answers, grant/revoke, missing evidence and suspension. See Actions for
actual results. The synthetic test is a functional smoke test, not a claim
of general answer quality.
