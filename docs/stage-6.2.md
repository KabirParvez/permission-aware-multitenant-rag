# Stage 6.2 — dedicated cross-encoder relevance reranking

## Verified Stage 6.1 baseline

[Stage 6.1 end-to-end benchmark, run 53162715364](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53162715364) on actual local models and authenticated database requests:
- Exposed hotel regression: 144/232 overall correct (62.07%); 76/164 strictly correct answerable (46.34%); 68/68 correct abstentions.
- Fresh workspace test: 176/264 overall correct (66.67%); 108/196 strictly correct answerable (55.10%); 68/68 correct abstentions. 108/110 answered responses were strictly correct (98.18% conditional accuracy); 86 answerable questions were wrongly refused and two answered incorrectly.
- Exact citation validity 196/196 across both runs, no observed scope violation, private canary, invalid answer boundary, or injection selection. 280 security probes passed across the two runs.
- Answer median/p95: 94.822/1817.113 ms (hotel) and 135.291/1434.680 ms (workspace). Early abstentions affect latency.
- Tested on synthetic correlated instances, not production traffic. Stage 6.1 branch remains intact as a conservative candidate.

## Candidate architecture
Keep the pinned BGE bi-encoder and pgvector retrieval. After database authorization, a dedicated cross-encoder receives each (question, exact source sentence) pair in one model input and emits a raw relevance logit. It does not generate facts. Use the official [MiniLM MS MARCO L6 v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) AVX2 quantized ONNX artifact (23.2 MB), from pinned revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`. Its published weights SHA-256 is pinned; the tokenizer is revision-pinned and checked against the provisioning manifest. CPU ONNX inference is local, batched, capped at 64 candidate spans and rejects overlong pairs without truncating them. It requires an x64 AVX2-compatible CPU. No paid model or new remote service. A relevance logit is not proof of factual entailment or a calibrated probability.

## Experiment lock before calibration
Compare BGE at its already-selected 0.80 threshold and MiniLM on the same 152 development questions: original 80 hotel dev cases plus 72 newly authored repair-workshop dev cases (80 answerable, 72 unanswerable). Use authorized fixture filtering, real chunking and embeddings, same top-five retrieved chunks and exact span labels. No actual database security claim from this in-memory calibration. For MiniLM search a predeclared raw-logit grid -12 to +12 in increments of 0.5; objective = correct positive acceptance + correct negative abstention - 2 * false accepted top spans; highest threshold wins ties. Record every candidate threshold. No held-out data used.

A separate museum-policy held-out set was authored and hash-locked before running calibration: 100 documents, four fictional tenants, 272 questions (196 answerable, 76 unsupported), including 8 partially answerable multi-part queries and 12 extended documents. SHA-256: `0a20a26ecf67442c72179cc3a3032fb1767f1b368aafff145ca756c8b560b23f`. Only evaluate it after locking the new relevance policy. Both prior sets can be rerun as exposed regressions; do not represent them as fresh tests.

## Observed development calibration

[GitHub run 53165090581](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53165090581) completed using actual pinned BGE and MiniLM CPU inference. Development corpus digest `d62fec722c1b74f9167ae54c523b2daedc4da115c1a20904e6f2bd8a06cd159e`.

| Development top-sentence metric | BGE, cosine 0.80 | MiniLM, logit 1.0 |
| --- | ---: | ---: |
| Correct positive acceptances | 27/80 | 45/80 |
| Correct negative refusals | 64/72 | 64/72 |
| All false accepted top sentences | 10 | 8 |
| Predeclared objective | 71 | 93 |

The fixed objective selected raw logit **1.0**. This is not 100% confidence: logit and cosine scales are different. Positive coverage increased from 33.75% to 56.25% at the same negative refusal rate (88.89%). Eight unsupported dev cases still passed the relevance gate. Full grid in [cross-calibration-v1.json](../evaluation/reports/cross-calibration-v1.json). No test corpus was scored or used for this choice.

## End-to-end candidate
Replace BGE sentence scoring with MiniLM scoring, keep BGE chunk retrieval and exact authorization unchanged. Keep the existing two-candidate maximum, single citation per question part, bounded split/abstention policy and fresh authorization recheck. Application reports the pinned reranker identity and server-owned raw-logit threshold. Reranker failure returns 503; no silent downgrade. Stage 6.1 retains its own branch. New benchmark runs the exposed hotel and workspace regressions and the untouched museum test separately. Report conditional accuracy *and* answer coverage, false refusals, unsupported answers, and full overall correctness. The calibrated gate is only a candidate metric; end-to-end results are required before deciding whether to merge.

## Verified results

All three Stage 6.2 benchmark jobs and both integration verification jobs completed successfully. See [the verified results and limitations](benchmark-results.md).
