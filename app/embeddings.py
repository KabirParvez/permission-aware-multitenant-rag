"""Local, pinned BGE embeddings. Model weights are provisioned explicitly."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path

from app.chunking import chunk_sections

MODEL_REPO = "Qdrant/bge-small-en-v1.5-onnx-Q"
MODEL_REVISION = "1f3d275a6ce3ce89dcdd43f3332af99a65d34fd6"
MODEL_ID = f"{MODEL_REPO}@{MODEL_REVISION}"
MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384
MODEL_FILES = (
    "model_optimized.onnx", "tokenizer.json", "tokenizer_config.json",
    "special_tokens_map.json", "vocab.txt", "config.json", "ort_config.json",
)


class EmbeddingError(RuntimeError):
    pass


def model_path() -> Path:
    return Path(os.environ.get("RAG_MODEL_DIR", Path(__file__).resolve().parents[1] / "models" / "bge-small-en-v1.5")).resolve()


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify_model_files(path: Path) -> None:
    try:
        manifest = json.loads((path / "rag-model-manifest.json").read_text())
        valid = (
            manifest["repo"] == MODEL_REPO and manifest["revision"] == MODEL_REVISION
            and set(manifest["sha256"]) == set(MODEL_FILES)
            and all(digest(path / name) == manifest["sha256"][name] for name in MODEL_FILES)
        )
    except (OSError, ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        raise EmbeddingError("Pinned local embedding files are unavailable or changed; run the model preparation script.")


class BgeTokenizer:
    def __init__(self, path: Path):
        from tokenizers import Tokenizer
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()

    def offsets(self, text: str) -> list[tuple[int, int]]:
        return [(a, b) for a, b in self.tokenizer.encode(text, add_special_tokens=False).offsets if b > a]

    def count(self, text: str) -> int:
        return len(self.tokenizer.encode(text, add_special_tokens=False).ids)


def unit_vector(values) -> list[float]:
    vector = [float(v) for v in values]
    if len(vector) != DIMENSIONS or not all(math.isfinite(v) for v in vector):
        raise EmbeddingError("Embedding has an invalid dimension or non-finite values.")
    norm = math.hypot(*vector)
    if not math.isfinite(norm) or norm <= 1e-12:
        raise EmbeddingError("Embedding cannot be normalized.")
    return [v / norm for v in vector]


class LocalEmbedder:
    def __init__(self, path: Path):
        verify_model_files(path)
        try:
            from fastembed import TextEmbedding
            self.tokenizer = BgeTokenizer(path)
            self.model = TextEmbedding(
                model_name=MODEL_NAME, specific_model_path=str(path),
                local_files_only=True, threads=2, providers=["CPUExecutionProvider"],
            )
        except Exception as exc:
            raise EmbeddingError("The pinned local embedding model could not be loaded.") from exc

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        try:
            vectors = [unit_vector(v) for v in self.model.passage_embed(texts, batch_size=16)]
        except Exception as exc:
            raise EmbeddingError("Local embedding inference failed.") from exc
        if len(vectors) != len(texts):
            raise EmbeddingError("Embedding count does not match chunk count.")
        return vectors

    def embed_query(self, text: str) -> list[float]:
        # Query-specific encoding in the same pinned model space.
        try:
            return unit_vector(next(iter(self.model.query_embed(text))))
        except Exception as exc:
            raise EmbeddingError("Local query embedding failed.") from exc


@lru_cache(maxsize=1)
def get_embedder() -> LocalEmbedder:
    return LocalEmbedder(model_path())


def prepare_chunks(sections: list[dict], embedder=None) -> list[dict]:
    if embedder is None:
        embedder = get_embedder()
    chunks = chunk_sections(sections, embedder.tokenizer)
    vectors = embedder.embed_documents([chunk.content for chunk in chunks])
    if len(vectors) != len(chunks):
        raise EmbeddingError("Embedding count does not match chunk count.")
    return [{**chunk.as_record(), "embedding": unit_vector(vector)} for chunk, vector in zip(chunks, vectors)]


class QueryValidationError(ValueError):
    pass


def prepare_query(text: str, embedder=None) -> list[float]:
    if embedder is None:
        embedder = get_embedder()
    if not 1 <= embedder.tokenizer.count(text) <= 256:
        raise QueryValidationError("Query must contain 1 to 256 model tokens.")
    return unit_vector(embedder.embed_query(text))
