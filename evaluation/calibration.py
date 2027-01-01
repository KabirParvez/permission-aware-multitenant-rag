"""Development-only calibration of a sentence-level BGE relevance floor.

No held-out questions are run or scored here. Missing answers and incorrect
top-ranked spans are penalized, so a low threshold does not win by coverage alone.
"""
from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid5, NAMESPACE_URL

from app.embeddings import get_embedder, prepare_query, prepare_chunks, MODEL_ID
from app.reranking import candidates, cosine, rank_sentences
from evaluation.dataset import dataset, dataset_hash, Question, TENANTS

# Extra hard negatives use only the four development topics, not test topics.
HARD_NEGATIVES = (
    "What does the hotel charge for breakfast?",
    "How many seats are in the breakfast room?",
    "What is the early check-in surcharge?",
    "Can a guest check in without identification?",
    "Is there a penalty for missing the standard checkout time?",
    "What is the procedure for express checkout?",
    "At what time does the swimming pool open?",
    "How many swimming lanes does the pool have?",
)
TOP_K = 5
CHUNK_FLOOR = 0.3
THRESHOLDS = tuple(round(0.46 + n * 0.02, 2) for n in range(23))


def dev_questions():
    _, questions = dataset()
    return [q for q in questions if q.split == "dev"] + [
        Question(f"{tenant}-dev-hard-{i}", tenant, "member", "dev", "hard_missing", query, ())
        for tenant in TENANTS for i, query in enumerate(HARD_NEGATIVES)
    ]


def calibration_grid(rows, thresholds=THRESHOLDS):
    """Fixed objective: reward correct top span, penalize any false accepted span twice.

    When tied choose the higher threshold. This is conservative, not a calibrated
    probability of truth; performance is measured separately on untouched cases.
    """
    results = []
    pos = sum(bool(r["gold"]) for r in rows)
    neg = len(rows) - pos
    if not pos or not neg:
        raise ValueError("Calibration requires both positive and negative cases.")
    for threshold in thresholds:
        correct = false = abstain = wrong_positive = 0
        for row in rows:
            top = row["top"]
            accepted = bool(top and top["score"] >= threshold)
            if accepted and top["correct"]:
                correct += 1
            elif accepted:
                false += 1
                wrong_positive += bool(row["gold"])
            elif not row["gold"]:
                abstain += 1
        results.append({"threshold": threshold, "positive_correct": correct,
            "negative_abstained": abstain, "false_accepted": false,
            "wrong_positive_accepted": wrong_positive,
            "objective": correct + abstain - 2 * false,
            "positive_coverage": correct / pos, "negative_abstention": abstain / neg})
    selected = max(results, key=lambda r: (r["objective"], r["threshold"]))
    return selected, results


def main():
    docs, _ = dataset()
    queries = dev_questions()
    embedder = get_embedder()
    by_tenant = {t: [] for t in TENANTS}
    gold = {d.label: d.fact for d in docs}
    for doc in docs:
        # Synthetic calibration only. Reproduce production chunking and embeddings,
        # with pre-filtered member-readable fixture labels rather than a real DB.
        if doc.access == "admin":
            continue
        chunks = prepare_chunks([{"text": doc.text, "page": None, "method": "text"}], embedder)
        for chunk in chunks:
            by_tenant[doc.tenant].append({
                "tenant_id": str(uuid5(NAMESPACE_URL, doc.tenant)), "label": doc.label,
                "content": chunk["content"], "embedding": chunk["embedding"],
            })
    rows = []
    for question in queries:
        tenant = UUID(str(uuid5(NAMESPACE_URL, question.tenant)))
        vector = prepare_query(question.query, embedder)
        matches = sorted(by_tenant[question.tenant], key=lambda c: -cosine(vector, c["embedding"]))
        matches = [m for m in matches if cosine(vector, m["embedding"]) >= CHUNK_FLOOR][:TOP_K]
        ranked = rank_sentences(vector, candidates(matches, tenant), embedder)
        scored = [{"score": r.score, "document": r.evidence.match["label"],
                   "text": r.evidence.text,
                   "correct": r.evidence.match["label"] in question.gold
                              and r.evidence.text == gold[r.evidence.match["label"]]} for r in ranked]
        rows.append({"id": question.id, "gold": list(question.gold), "top": scored[0] if scored else None,
                     "ranked": scored})
    selected, grid = calibration_grid(rows)
    summary = {"dataset_sha256": dataset_hash(), "embedding_model": MODEL_ID,
               "dev_count": len(rows), "positive_count": sum(bool(r["gold"]) for r in rows),
               "negative_count": sum(not r["gold"] for r in rows), "selected": selected,
               "grid": grid, "chunk_floor": CHUNK_FLOOR, "top_k": TOP_K}
    out = Path("calibration-results")
    out.mkdir(exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (out / "cases.json").write_text(json.dumps(rows, indent=2) + "\n")
    print("RAG_CALIBRATION " + json.dumps(summary, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
