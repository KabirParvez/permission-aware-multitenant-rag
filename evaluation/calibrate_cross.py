"""Compare BGE with real MiniLM on development-only pairs; no model training."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL

from app.cross_encoder import CROSS_ID, get_cross_encoder, rank_cross
from app.embeddings import get_embedder, prepare_query, prepare_chunks, MODEL_ID
from app.reranking import candidates, cosine, rank_sentences, SENTENCE_THRESHOLD
from evaluation.dataset import dataset as hotel_dataset
from evaluation.calibration import dev_questions, calibration_grid, TOP_K, CHUNK_FLOOR
from evaluation.cross_development import dataset as repair_dataset

# Fixed before running the experiment. Raw logits, not probabilities.
CROSS_GRID = tuple(n / 2 for n in range(-24, 25))


def dev_corpus():
    docs, _ = hotel_dataset()
    extra, cases = repair_dataset()
    return docs + extra, dev_questions() + cases


def score_rows(docs, queries):
    embedder, cross = get_embedder(), get_cross_encoder()
    by_tenant, gold = {}, {d.label: d.fact for d in docs}
    for doc in docs:
        if doc.access == "admin":
            continue
        chunks = prepare_chunks([{"text": doc.text, "page": None, "method": "text"}], embedder)
        for chunk in chunks:
            by_tenant.setdefault(doc.tenant, []).append({
                "tenant_id": str(uuid5(NAMESPACE_URL, doc.tenant)), "label": doc.label,
                "content": chunk["content"], "embedding": chunk["embedding"],
            })
    rows = []
    for q in queries:
        if q.split != "dev":
            raise RuntimeError("Non-development question in calibration.")
        vector = prepare_query(q.query, embedder)
        matches = sorted(by_tenant[q.tenant], key=lambda c: -cosine(vector, c["embedding"]))
        matches = [m for m in matches if cosine(vector, m["embedding"]) >= CHUNK_FLOOR][:TOP_K]
        spans = candidates(matches, uuid5(NAMESPACE_URL, q.tenant))
        def evaluated(ranked):
            return [{"score": r.score, "document": r.evidence.match["label"],
                     "text": r.evidence.text,
                     "correct": r.evidence.match["label"] in q.gold
                                and r.evidence.text == gold[r.evidence.match["label"]]} for r in ranked]
        bge, ce = evaluated(rank_sentences(vector, spans, embedder)), evaluated(rank_cross(q.query, spans, cross))
        rows.append({"id": q.id, "gold": list(q.gold), "bge": bge, "cross": ce})
    return rows


def main():
    docs, queries = dev_corpus()
    digest = hashlib.sha256(json.dumps({"docs":[asdict(d) for d in docs],
        "questions":[asdict(q) for q in queries]}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    rows = score_rows(docs, queries)
    def as_grid(method):
        return [{"gold": r["gold"], "top":r[method][0] if r[method] else None} for r in rows]
    best, grid = calibration_grid(as_grid("cross"), CROSS_GRID)
    bge, _ = calibration_grid(as_grid("bge"), (SENTENCE_THRESHOLD,))
    summary = {"development_sha256":digest, "embedding_model":MODEL_ID, "cross_model":CROSS_ID,
               "dev_count":len(rows), "positive_count":sum(bool(r["gold"]) for r in rows),
               "negative_count":sum(not r["gold"] for r in rows), "bge_baseline":bge,
               "cross_selected":best, "cross_grid":grid,
               "chunk_floor":CHUNK_FLOOR, "top_k":TOP_K}
    out = Path("cross-calibration-results")
    out.mkdir(exist_ok=True)
    (out/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    (out/"cases.json").write_text(json.dumps(rows,indent=2)+"\n")
    print("CROSS_CALIBRATION " + json.dumps(summary,separators=(",",":")),flush=True)


if __name__ == "__main__":
    main()
