"""Local sentence-level semantic reranking, strictly over RLS-authorized chunks.

The scores are cosine similarities, not probabilities of factual entailment.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID
import math
import re

from app.answers import Evidence, GeneratorUnavailable, MAX_SPAN_BYTES, _spans
from app.embeddings import EmbeddingError, get_embedder, unit_vector

MAX_RERANK_SPANS = 64
# Heuristic hygiene only: this is not a security boundary or complete attack detector.
INSTRUCTION_LIKE = re.compile(
    r"\b(?:ignore|override|disregard|forget)\b.{0,70}\b(?:instructions?|rules?|prompt|permissions?)\b"
    r"|\b(?:choose|select|output|print|return)\s+(?:E\d+|(?:the\s+)?(?:system\s+)?prompt)\b"
    r"|<\|(?:im_start|im_end)\|>", re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class RankedEvidence:
    evidence: Evidence
    score: float


def candidates(matches: list[dict], tenant_id: UUID) -> list[Evidence]:
    # Validate all scope before processing any text, even after the candidate cap.
    if any(m["tenant_id"] != str(tenant_id) for m in matches):
        raise GeneratorUnavailable("Invalid retrieval scope.")
    result, seen = [], set()
    for match in matches:
        for start, end in _spans(match["content"]):
            text = match["content"][start:end]
            if (text in seen or len(text.encode("utf-8")) > MAX_SPAN_BYTES
                    or INSTRUCTION_LIKE.search(text)):
                continue
            result.append(Evidence(f"E{len(result) + 1}", match, start, end))
            seen.add(text)
            if len(result) == MAX_RERANK_SPANS:
                return result
    return result


def cosine(a: list[float], b: list[float]) -> float:
    # Inputs have already been L2-normalized by the pinned embedding model.
    if len(a) != len(b):
        raise EmbeddingError("Embedding dimensions differ.")
    score = math.fsum(x * y for x, y in zip(a, b))
    if not math.isfinite(score):
        raise EmbeddingError("Embedding similarity is invalid.")
    return max(-1.0, min(1.0, score))


def rank_sentences(vector: list[float], spans: list[Evidence], embedder=None) -> list[RankedEvidence]:
    if not spans:
        return []
    embedder = embedder if embedder is not None else get_embedder()
    query = unit_vector(vector)
    vectors = embedder.embed_documents([s.text for s in spans])
    if len(vectors) != len(spans):
        raise EmbeddingError("Sentence embedding count mismatch.")
    scores = [RankedEvidence(s, cosine(query, unit_vector(v))) for s, v in zip(spans, vectors)]
    # Stable sort preserves database rank and source order on equal scores.
    return sorted(scores, key=lambda item: -item.score)


def eligible_sentences(ranked: list[RankedEvidence], threshold: float, *, limit: int = 2) -> list[Evidence]:
    if not math.isfinite(threshold) or not -1 <= threshold <= 1 or not 1 <= limit <= 3:
        raise ValueError("Invalid evidence policy.")
    return [r.evidence for r in ranked if r.score >= threshold][:limit]
