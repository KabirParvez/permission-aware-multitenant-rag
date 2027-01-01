# Stage 6.1: evidence relevance and abstention calibration

## Baseline (frozen)
The Stage 6 run [53159314311](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53159314311) evaluated 100 fictional hotel documents and 232 held-out question instances. Real BGE / local Qwen, warm sequential CPU runner.

- Recall@5: 100% (macro across 164 answerable questions).
- Strict answer correctness: 75/164 (45.73%).
- Complete evidence: 159/164 (96.95%).
- Correct abstention: 0/68; unsupported answers: 68/68.
- Overall correctness: 75/232 (32.33%).
- Exact citation validity: 469/469; injected text selected in 6 cases.
- No observed cross-tenant/scope or private-canary violations; 140/140 security probes passed.
- Median search: 41.107 ms; median answer: 2808.458 ms.

These are measures on a synthetic, correlated corpus, not a production quality claim. Passing CI does not establish good answer quality.

## Calibration experiment (before changing the endpoint)
Keep Stage 6 database authorization and extractive citation constraints unchanged. Retrieve at most five authorized chunks, find bounded exact sentences, and use the existing local BGE model to compute cosine similarity between the question and each individual sentence. No new model, paid API, or external transmission. The candidate cap is 64. Instruction-like span exclusion is a limited heuristic, not an authorization control.

Calibrate a sentence similarity floor using 48 original development questions plus 32 newly authored missing-answer probes based solely on development topics (80 instances, 32 positive, 48 negative). Use the pinned model and actual production tokenizer and chunking. A fixture-only in-memory rank replicates normalized cosine retrieval after simulated member access filtering, rather than claiming this is a live DB verification. Assess the highest ranked candidate against the known development gold span. The fixed objective is correct positive acceptance + correct negative abstention - 2 * false acceptance, ties broken toward the higher threshold. Record all grid values, not just the winner. This calibrates an evidence gate, not a probability of truth or full model answer quality.

A fresh separate synthetic workspace corpus, 100 documents in four fictional tenants and 264 held-out questions (196 answerable, 68 unanswerable), was frozen **before calibration results**. SHA-256: `8a7e0eb4e9381e2106a2a889b650c684a1d1f664c836d2b0464dbf62479cbf7f`. It is never queried by the calibration runner. Keep it untouched until the new policy has been selected. Any later tuning based on that result requires another fresh test. The earlier hotel test may be re-run only as an explicitly exposed regression comparison.

Calibration is isolated on a development branch; the answer endpoint is unchanged until a policy is selected and tested. The new benchmark will still be fictional and template-correlated.
