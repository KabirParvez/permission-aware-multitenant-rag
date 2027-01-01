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

## Observed calibration
[Run 53162221604](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53162221604) completed on the pinned CPU BGE model. The selected floor was **0.80**, with 16/32 correct top sentences and 48/48 missing cases rejected, and zero false accepted top sentences. Lower values were not comparably safe under the predeclared objective; e.g. at 0.78 there were 13 false accepted top sentences. All grid results are preserved in [calibration-v1.json](../evaluation/reports/calibration-v1.json). These are development-set candidate metrics, not end-to-end answer accuracy.

## Candidate policy under test
- Leave permission-scoped chunk retrieval and the client chunk threshold unchanged. A separate server-owned sentence floor cannot be reduced by callers.
- Rank up to 64 source spans using BGE; retain up to two candidates over the selected floor for each explicit question part. A bounded conjunction heuristic supports up to three parts.
- Ask Qwen for at most one directly answering excerpt per question part; refuse the whole response if any part lacks eligible evidence or returns no selection. Recheck all passages against fresh RLS-scoped retrieval before returning exact excerpts.
- Obvious instruction-override wording can be refused, but semantic relevance and heuristic filtering are not proof of entailment or robust prompt injection defenses.
- Scores below 0.80 now fail closed before LLM invocation; false abstentions are expected, especially on paraphrases. This policy is more conservative by design. No held-out question informed the threshold.

The benchmark workflow evaluates both the original corpus (exposed regression comparison) and the fresh locked corpus (held-out); their artifacts and results remain separate. Neither is a production accuracy estimate. This is a development branch pending actual end-to-end verification; do not merge or claim an improvement from development calibration alone.
