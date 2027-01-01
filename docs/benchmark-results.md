# Verified evaluation results

All counts below come from actual GitHub Actions runs against local pinned CPU
BGE, Qwen and (Stage 6.2) MiniLM models, real Supabase user tokens, and live
PostgreSQL RLS. The evaluation used fictional, template-correlated policy
documents. These are not production quality guarantees or independent
human-labelled observations.

## Same-corpus comparison

The exposed hotel regression corpus contains 232 answer-evaluated instances
(164 answerable, 68 unsupported). Only the original Stage 6 run was the initial
held-out evaluation on this corpus. Subsequent reruns are regression
comparisons, not new independent tests.

| Metric | Initial RAG | BGE sentence reranker | MiniLM cross-encoder |
| --- | ---: | ---: | ---: |
| Overall correct | 75/232 (32.33%) | 144/232 (62.07%) | 191/232 (82.33%) |
| Strict answerable correctness | 75/164 (45.73%) | 76/164 (46.34%) | 124/164 (75.61%) |
| Correct refusal | 0/68 (0%) | 68/68 (100%) | 67/68 (98.53%) |
| Wrong unsupported answers | 68 | 0 | 1 |
| Exact citation validity | 469/469 | 80/80 | 137/137 |
| Observed scope violations | 0 | 0 | 0 |

Runs: [Stage 6](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53159314311),
[Stage 6.1](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53162715364),
[Stage 6.2](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53165534342).

## Stage 6.2 — three corpus results

| Metric | Hotel (exposed) | Workspace (exposed) | Museum (fresh holdout) |
| --- | ---: | ---: | ---: |
| Source documents | 100 | 100 | 100 |
| Stored chunks | 100 | 100 | 112 |
| Answer-evaluated questions | 232 | 264 | 272 |
| Overall correct | 191/232 (82.33%) | 226/264 (85.61%) | 235/272 (86.40%) |
| Strict correctness among answerable | 124/164 (75.61%) | 164/196 (83.67%) | 167/196 (85.20%) |
| Correct refusal among unsupported | 67/68 (98.53%) | 62/68 (91.18%) | 68/76 (89.47%) |
| Correct among actual answers | 124/125 (99.20%) | 164/170 (96.47%) | 167/175 (95.43%) |
| Incorrect refusal of answerable | 40 | 32 | 29 |
| Incorrect answer on unsupported | 1 | 6 | 8 |
| Macro candidate recall@5 | 100% | 100% | 100% |
| Exact citation validity | 137/137 | 182/182 | 187/187 |
| Security probes | 140/140 | 140/140 | 140/140 |
| Observed scope/private-canary/invalid-boundary violations | 0 | 0 | 0 |
| Selected injected text | 0 | 0 | 0 |
| Warm search median / p95 | 39.151 / 62.077 ms | 43.820 / 70.726 ms | 45.256 / 70.387 ms |
| Warm answer median / p95 | 956.136 / 1823.102 ms | 1310.202 / 1555.110 ms | 1348.132 / 1688.826 ms |

The museum corpus was hash-locked before MiniLM calibration. All eight
partially answerable multi-part instances correctly abstained. All 12 fully
answerable multi-part queries returned all expected evidence. Of 84 paraphrase
instances, 55 were strictly correct; 29 were incorrectly refused. The eight
unsupported answers were ordinary missing-fact cases, not observed access leaks.
There were no observed selected injected passages in this limited test.

Across these separately run corpora: 652/768 correct overall (84.90%),
455/470 actual answers strictly correct (96.81%), 506/506 valid citations,
420/420 security probes passed, and zero operational errors. This pooled figure
mixes exposed regressions and a fresh synthetic holdout; prefer the separately
reported museum metric when describing generalization. Conditional accuracy
excludes refusals, so report coverage and overall accuracy alongside it.

Stage 6.2 [verification run](https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53165534306)
also passed the API/model/integration test jobs (121 Python tests and 75 SQL
assertions).

Machine-readable summaries: [benchmark-results.json](benchmark-results.json).
The benchmark job artifacts contain full per-case outcomes, exact corpus
manifests and security reports (subject to GitHub artifact retention).

## Limitations

- Synthetic question and tenant variants are correlated; the corpus does not
  measure real customer distribution or independent human-labelled quality.
- Exact citations prove that excerpts came from caller-visible source spans,
  not that they answer the question or that the source is factual.
- Zero observed access violations is limited evidence from our checks, not a
  proof that the implementation is vulnerability-free.
- The model still occasionally accepts passages about the correct subject
  that fail to answer the requested attribute. More paraphrases are refused.
- Latency is sequential warm CPU-runner measurement, includes both answers and
  abstentions, and is not a production load test.
