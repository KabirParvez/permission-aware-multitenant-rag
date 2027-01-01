import math
from pathlib import Path
import re
import tempfile
import unittest

from app.chunking import ChunkingError, chunk_sections
from app.embeddings import DIMENSIONS, EmbeddingError, prepare_chunks, unit_vector, verify_model_files


class WhitespaceTokenizer:
    """Deterministic test double only: not the real BGE tokenizer."""
    def offsets(self, text):
        return [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]

    def count(self, text):
        return len(self.offsets(text))


class FixtureEmbedder:
    tokenizer = WhitespaceTokenizer()

    def embed_documents(self, texts):
        return [[1.0] + [0.0] * (DIMENSIONS - 1) for _ in texts]


class ChunkingTests(unittest.TestCase):
    def setUp(self):
        self.tokenizer = WhitespaceTokenizer()

    def section(self, text, page=1, method="pdf_text"):
        return {"text": text, "page": page, "method": method}

    def test_token_overlap_preserves_words(self):
        text = " ".join(f"word{i}" for i in range(450))
        chunks = chunk_sections([self.section(text)], self.tokenizer)
        self.assertEqual([c.token_count for c in chunks], [200, 200, 114])
        self.assertEqual(chunks[0].content.split()[-32:], chunks[1].content.split()[:32])
        self.assertEqual(chunks[1].content.split()[-32:], chunks[2].content.split()[:32])
        rebuilt = chunks[0].content.split() + chunks[1].content.split()[32:] + chunks[2].content.split()[32:]
        self.assertEqual(rebuilt, text.split())

    def test_separate_pages_and_methods(self):
        chunks = chunk_sections([self.section("Page one"), self.section("Page two", 2, "ocr")], self.tokenizer)
        self.assertEqual([(c.content, c.source_page, c.source_method) for c in chunks],
                         [("Page one", 1, "pdf_text"), ("Page two", 2, "ocr")])

    def test_markdown_preserves_structure_and_no_pagination(self):
        chunks = chunk_sections([self.section("# Menu\n- Breakfast", None, "markdown")], self.tokenizer)
        self.assertEqual(chunks[0].content, "# Menu\n- Breakfast")
        self.assertIsNone(chunks[0].source_page)

    def test_oversized_token_rejected_instead_of_truncated(self):
        with self.assertRaises(ChunkingError):
            chunk_sections([self.section("a"*4097)], self.tokenizer)

    def test_document_chunk_cap(self):
        with self.assertRaises(ChunkingError):
            chunk_sections([self.section("small", page=i+1) for i in range(193)], self.tokenizer)

    def test_empty_text_rejected(self):
        with self.assertRaises(ChunkingError):
            chunk_sections([self.section(" ")], self.tokenizer)

    def test_invalid_size_and_overlap(self):
        with self.assertRaises(ValueError):
            chunk_sections([self.section("example")], self.tokenizer, size=32, overlap=32)

    def test_vector_shape_normalization_and_nonfinite(self):
        vector = unit_vector([3.0, 4.0] + [0.0]*(DIMENSIONS-2))
        self.assertAlmostEqual(math.hypot(*vector), 1.0)
        self.assertAlmostEqual(vector[0], .6)
        for invalid in ([1.0]*383, [0.0]*384, [float("nan")]*384, [float("inf")]*384):
            with self.assertRaises(EmbeddingError):
                unit_vector(invalid)

    def test_model_files_must_exist(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(EmbeddingError):
                verify_model_files(Path(directory))

    def test_prepare_chunks_uses_injected_model(self):
        rows = prepare_chunks([self.section("Seven AM breakfast")], FixtureEmbedder())
        self.assertEqual(rows[0]["source_page"], 1)
        self.assertEqual(rows[0]["token_count"], 3)
        self.assertEqual(len(rows[0]["embedding"]), 384)

    def test_embedding_count_mismatch_fails(self):
        fixture = FixtureEmbedder()
        fixture.embed_documents = lambda texts: []
        with self.assertRaises(EmbeddingError):
            prepare_chunks([self.section("Seven AM breakfast")], fixture)


if __name__ == "__main__":
    unittest.main()
