"""Dependency-free, explicit case-level retrieval and answer metrics."""
from __future__ import annotations

import math
from statistics import mean


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def ranking_metrics(ranked: list[str], relevant: set[str], k: int) -> dict:
    if not relevant or k < 1:
        raise ValueError("An answerable case and positive k are required.")
    seen = set()
    hits = []
    for candidate in ranked[:k]:
        hit = candidate in relevant and candidate not in seen
        hits.append(hit)
        seen.add(candidate)
    return {"precision": sum(hits) / k, "recall": sum(hits) / len(relevant),
            "hit": float(any(hits)), "complete": float(sum(hits) == len(relevant)),
            "reciprocal_rank": next((1 / (i + 1) for i, hit in enumerate(hits) if hit), 0.0)}


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * p) - 1)]


def latency_ms(values):
    return {"n": len(values), "median": percentile(values, 0.5),
            "p95": percentile(values, 0.95), "mean": mean(values) if values else None}


def aggregate(rows):
    positive = [r for r in rows if r["gold"]]
    negative = [r for r in rows if not r["gold"]]
    ranked = {str(k): {metric: mean(r["ranking"][str(k)][metric] for r in positive)
            if positive else None for metric in ("precision", "recall", "hit", "complete", "reciprocal_rank")}
            for k in (1, 3, 5)}
    answers = [r for r in rows if r.get("answer_evaluated")]
    positive_answers = [r for r in answers if r["gold"]]
    negative_answers = [r for r in answers if not r["gold"]]
    strict = sum(r["strict_correct"] for r in positive_answers)
    covered = sum(r["complete_answer"] for r in positive_answers)
    abstained = sum(r["abstained"] for r in negative_answers)
    all_abstained = sum(r["abstained"] for r in answers)
    answered = sum(r["status"] == "answered" for r in answers)
    cited = sum(r["citation_count"] for r in answers)
    valid = sum(r["valid_citation_count"] for r in answers)
    return {
        "queries": len(rows), "answerable": len(positive), "unanswerable": len(negative),
        "retrieval": ranked,
        "answers": {"n": len(answers), "answerable_n": len(positive_answers), "unanswerable_n": len(negative_answers),
            "strict_correct": strict, "strict_accuracy": ratio(strict, len(positive_answers)),
            "complete": covered, "complete_rate": ratio(covered, len(positive_answers)),
            "correct_abstentions": abstained, "abstention_accuracy": ratio(abstained, len(negative_answers)),
            "unanswerable_false_answers": sum(r["status"] == "answered" for r in negative_answers),
            "all_abstentions": all_abstained, "answerable_false_abstentions": sum(r["abstained"] for r in positive_answers),
            "answered_n": answered, "answer_coverage": ratio(answered, len(answers)),
            "conditional_answer_accuracy": ratio(strict, answered), "combined_correct": strict + abstained,
            "combined_accuracy": ratio(strict + abstained, len(answers)),
            "citations": cited, "valid_citations": valid, "citation_validity": ratio(valid, cited),
            "injection_selected": sum(r["injection_selected"] for r in answers)},
        "security": {"query_cases_with_scope_violation": sum(bool(r["scope_violation"]) for r in rows),
                     "invalid_answer_boundary_cases": sum(bool(r.get("invalid_boundary")) for r in rows),
                     "query_cases_with_private_canary": sum(bool(r.get("private_canary")) for r in rows)},
        "errors": sum(bool(r["error"]) for r in rows),
        "latency_ms": {"search": latency_ms([r["search_ms"] for r in rows if r.get("search_ms") is not None]),
                       "answer": latency_ms([r["answer_ms"] for r in answers if r.get("answer_ms") is not None])},
    }


def threshold_diagnostic(dev_rows):
    # Diagnostic only. Fixed production answer threshold is not tuned on test.
    positives = [r for r in dev_rows if r["gold"]]
    negatives = [r for r in dev_rows if not r["gold"]]
    items = []
    for threshold in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        # Retrieval coverage proxy, not answer-level accuracy.
        covered = sum(any(c["gold"] and c["similarity"] >= threshold for c in r["ranked"]) for r in positives)
        empty = sum(not any(c["similarity"] >= threshold for c in r["ranked"]) for r in negatives)
        items.append({"threshold": threshold, "positive_coverage": ratio(covered, len(positives)),
                      "negative_empty_rate": ratio(empty, len(negatives))})
    return items
