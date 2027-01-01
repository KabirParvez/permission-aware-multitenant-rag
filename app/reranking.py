"""Local sentence-level semantic reranking, strictly over RLS-authorized chunks.

The scores are cosine similarities, not probabilities of factual entailment.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID
import math
import re

from app.answers import Evidence, GeneratorUnavailable, MAX_SPAN_BYTES, MAX_PROMPT_BYTES, _spans, messages_for, _json_for_prompt
from app.embeddings import EmbeddingError, get_embedder, unit_vector, prepare_query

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


# Selected by the predeclared objective on 80 development cases only:
# GitHub Actions run 53162221604. Not a confidence probability.
SENTENCE_THRESHOLD = 0.80
MAX_QUESTION_PARTS = 3
PART_BOUNDARY = re.compile(
    r"(?:,\s*(?:and\s+)?|;\s*|\s+and\s+)(?=(?:what|when|where|which|who|how|why)\b)",
    re.IGNORECASE,
)


def question_parts(query: str) -> list[str]:
    # A small bounded heuristic for explicit conjunctions, not an LLM planner.
    parts = [p.strip() for p in PART_BOUNDARY.split(query)]
    return parts if len(parts) <= MAX_QUESTION_PARTS and all(parts) else []


def prepare_answer_candidates(query: str, vector: list[float], matches: list[dict],
                              tenant_id: UUID, embedder=None) -> list[tuple[str, list[Evidence]]]:
    # A query that explicitly tries to override instructions may be refused;
    # the real authorization boundary remains in PostgreSQL.
    if INSTRUCTION_LIKE.search(query):
        return []
    parts = question_parts(query)
    spans = candidates(matches, tenant_id)
    if not parts or not spans:
        return []
    embedder = embedder if embedder is not None else get_embedder()
    vectors = embedder.embed_documents([s.text for s in spans])
    if len(vectors) != len(spans):
        raise EmbeddingError("Sentence embedding count mismatch.")
    vectors = [unit_vector(v) for v in vectors]
    groups = []
    for part in parts:
        q = unit_vector(vector if len(parts) == 1 else prepare_query(part, embedder))
        ranked = sorted((RankedEvidence(s, cosine(q, v)) for s, v in zip(spans, vectors)),
                        key=lambda item: -item.score)
        chosen = eligible_sentences(ranked, SENTENCE_THRESHOLD)
        # Enforce prompt budget post-ranking, using the actual one-source prompt.
        bounded = []
        for e in chosen:
            if len(_json_for_prompt(messages_for(part, bounded + [e], 1)).encode("utf-8")) <= MAX_PROMPT_BYTES:
                bounded.append(e)
        if not bounded:
            return []
        groups.append((part, bounded))
    return groups
