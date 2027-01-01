"""Pinned local MiniLM cross-encoder. Query/passage pairs never leave the process."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path

from app.answers import Evidence, MAX_PROMPT_BYTES, messages_for, _json_for_prompt
from app.reranking import (RankedEvidence, MAX_RERANK_SPANS, INSTRUCTION_LIKE, candidates, question_parts)

CROSS_REPO = "cross-encoder/ms-marco-MiniLM-L6-v2"
CROSS_REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
CROSS_WEIGHTS = "onnx/model_quint8_avx2.onnx"
CROSS_SHA256 = "c80a8b34256ea453093d612e3ac48d3d965a0c0a48c7906709af8b8e28461bf9"
CROSS_FILES = (CROSS_WEIGHTS, "tokenizer.json")
CROSS_ID = f"{CROSS_REPO}@{CROSS_REVISION}/{CROSS_WEIGHTS}"
MAX_PAIR_TOKENS = 512
BATCH_SIZE = 8


class CrossEncoderError(RuntimeError):
    pass


def cross_path() -> Path:
    return Path(os.environ.get("RAG_CROSS_DIR", Path(__file__).resolve().parents[1] / "models" / "minilm-cross")).resolve()


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify_cross_files(path: Path) -> None:
    try:
        manifest = json.loads((path / "rag-cross-manifest.json").read_text())
        valid = (
            manifest["repo"] == CROSS_REPO and manifest["revision"] == CROSS_REVISION
            and set(manifest["sha256"]) == set(CROSS_FILES)
            and manifest["sha256"][CROSS_WEIGHTS] == CROSS_SHA256
            and all(digest(path / name) == manifest["sha256"][name] for name in CROSS_FILES)
        )
    except (OSError, ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        raise CrossEncoderError("Pinned reranker files are unavailable or changed.")


class LocalCrossEncoder:
    def __init__(self, path: Path):
        verify_cross_files(path)
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            self.session = ort.InferenceSession(str(path / CROSS_WEIGHTS), sess_options=options,
                                                providers=["CPUExecutionProvider"])
            self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
            self.tokenizer.no_truncation()
            self.tokenizer.no_padding()
            self.pad_id = self.tokenizer.token_to_id("[PAD]")
            self.input_names = {x.name for x in self.session.get_inputs()}
            if (not {"input_ids", "attention_mask"} <= self.input_names
                    or not self.input_names <= {"input_ids", "attention_mask", "token_type_ids"}
                    or self.pad_id is None or len(self.session.get_outputs()) != 1):
                raise ValueError("Unexpected cross-encoder interface.")
        except Exception as exc:
            raise CrossEncoderError("Pinned CPU cross-encoder could not be loaded.") from exc

    def scores(self, query: str, texts: list[str]) -> list[float | None]:
        """Raw relevance logits, not probabilities or entailment scores.

        Skip complete pairs exceeding the model context; never silently truncate
        a source excerpt or question and use that truncated pair as evidence.
        """
        if not 0 <= len(texts) <= MAX_RERANK_SPANS:
            raise CrossEncoderError("Too many cross-encoder candidates.")
        try:
            import numpy as np
            result = [None] * len(texts)
            encodings = self.tokenizer.encode_batch([(query, text) for text in texts])
            valid = [(i, e) for i, e in enumerate(encodings) if 0 < len(e.ids) <= MAX_PAIR_TOKENS]
            for start in range(0, len(valid), BATCH_SIZE):
                batch = valid[start:start + BATCH_SIZE]
                width = max(len(e.ids) for _, e in batch)
                ids, masks, types = [], [], []
                for _, e in batch:
                    pad = width - len(e.ids)
                    ids.append(e.ids + [self.pad_id] * pad)
                    masks.append(e.attention_mask + [0] * pad)
                    types.append(e.type_ids + [0] * pad)
                tensor = {"input_ids": np.asarray(ids, dtype=np.int64),
                          "attention_mask": np.asarray(masks, dtype=np.int64),
                          "token_type_ids": np.asarray(types, dtype=np.int64)}
                raw = self.session.run(None, {k: tensor[k] for k in self.input_names})[0]
                if raw.shape not in {(len(batch),), (len(batch), 1)}:
                    raise ValueError("Unexpected relevance score shape.")
                for (i, _), value in zip(batch, raw.reshape(-1)):
                    score = float(value)
                    if not math.isfinite(score):
                        raise ValueError("Nonfinite relevance score.")
                    result[i] = score
            return result
        except Exception as exc:
            raise CrossEncoderError("Cross-encoder inference failed.") from exc


@lru_cache(maxsize=1)
def get_cross_encoder() -> LocalCrossEncoder:
    return LocalCrossEncoder(cross_path())


def rank_cross(query: str, spans: list[Evidence], encoder=None) -> list[RankedEvidence]:
    if not spans:
        return []
    if len(spans) > MAX_RERANK_SPANS:
        raise CrossEncoderError("Too many cross-encoder candidates.")
    encoder = get_cross_encoder() if encoder is None else encoder
    scores = encoder.scores(query, [span.text for span in spans])
    if len(scores) != len(spans):
        raise CrossEncoderError("Incorrect relevance score count.")
    values = []
    for span, score in zip(spans, scores):
        if score is None:
            continue
        if not isinstance(score, (float, int)) or not math.isfinite(score):
            raise CrossEncoderError("Invalid relevance score.")
        values.append(RankedEvidence(span, float(score)))
    return sorted(values, key=lambda r: -r.score)


# Raw logit, chosen by the predeclared objective on 152 dev cases only.
# Reproducible calibration: GitHub Actions run 53165090581.
CROSS_THRESHOLD = 1.0


def prepare_cross_candidates(query: str, vector: list[float], matches: list[dict],
                             tenant_id, encoder=None) -> list[tuple[str, list[Evidence]]]:
    """Cross-rank only caller-scoped source spans. The vector was used upstream for retrieval."""
    if INSTRUCTION_LIKE.search(query):
        return []
    parts = question_parts(query)
    spans = candidates(matches, tenant_id)
    if not parts or not spans:
        return []
    encoder = get_cross_encoder() if encoder is None else encoder
    groups = []
    for part in parts:
        ranked = rank_cross(part, spans, encoder)
        # The server-owned raw-logit cutoffs cannot be lowered via API input.
        chosen = [r.evidence for r in ranked if r.score >= CROSS_THRESHOLD][:2]
        bounded = []
        for e in chosen:
            if len(_json_for_prompt(messages_for(part, bounded + [e], 1)).encode("utf-8")) <= MAX_PROMPT_BYTES:
                bounded.append(e)
        if not bounded:
            return []
        groups.append((part, bounded))
    return groups
