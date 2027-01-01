"""Tokenizer-aware, page-preserving chunks with explicit overlap."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Protocol

CHUNK_TOKENS = 200
OVERLAP_TOKENS = 32
MAX_CHUNKS = 192
MAX_CHUNK_CHARS = 4096


class ChunkingError(ValueError):
    pass


class Tokenizer(Protocol):
    def offsets(self, text: str) -> list[tuple[int, int]]: ...
    def count(self, text: str) -> int: ...


@dataclass(frozen=True)
class Chunk:
    content: str
    source_page: int | None
    source_method: str
    token_count: int

    def as_record(self) -> dict:
        return asdict(self)


def chunk_sections(
    sections: list[dict], tokenizer: Tokenizer,
    size: int = CHUNK_TOKENS, overlap: int = OVERLAP_TOKENS,
) -> list[Chunk]:
    if not 0 <= overlap < size <= CHUNK_TOKENS:
        raise ValueError("invalid chunk size or overlap")
    chunks: list[Chunk] = []
    for section in sections:
        text = section["text"]
        if not text.strip():
            continue
        offsets = tokenizer.offsets(text)
        if not offsets:
            raise ChunkingError("Readable text produced no tokens.")
        if any(not (0 <= a < b <= len(text)) for a, b in offsets):
            raise ChunkingError("Tokenizer returned invalid source offsets.")
        start = 0
        while start < len(offsets):
            end = min(start + size, len(offsets))
            # Slice the original text, not decoded token IDs: preserve citations and punctuation.
            while end > start:
                a = 0 if start == 0 else offsets[start][0]
                b = len(text) if end == len(offsets) else offsets[end][0]
                content = text[a:b].strip()
                count = tokenizer.count(content) if content else 0
                if 0 < count <= size and len(content) <= MAX_CHUNK_CHARS:
                    break
                end -= 1
            if end <= start:
                raise ChunkingError("A text segment cannot fit the chunk limits without truncation.")
            chunks.append(Chunk(content, section["page"], section["method"], count))
            if len(chunks) > MAX_CHUNKS:
                raise ChunkingError("Document exceeds the 192-chunk limit.")
            if end == len(offsets):
                break
            # Retain nearby context without stalling when a chunk is unusually short.
            start = max(start + 1, end - overlap)
    if not chunks:
        raise ChunkingError("No chunks were produced.")
    return chunks
