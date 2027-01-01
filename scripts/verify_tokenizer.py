"""Exercise the installed tokenizer API, including real character offsets.

A tiny synthetic vocabulary avoids the model download and catches incompatible
tokenizers releases in the fast CI job. Real BGE inference is tested separately.
"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.chunking import chunk_sections
from app.embeddings import BgeTokenizer


def main():
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0, "breakfast": 1, "lunch": 2, "[PAD]": 3}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer.enable_truncation(max_length=2)
    tokenizer.enable_padding(length=8, pad_id=3, pad_token="[PAD]")
    with TemporaryDirectory() as directory:
        path = Path(directory)
        tokenizer.save(str(path / "tokenizer.json"))
        actual = BgeTokenizer(path)
        text = "breakfast lunch breakfast lunch"
        assert actual.count(text) == 4
        assert actual.offsets(text) == [(0, 9), (10, 15), (16, 25), (26, 31)]
        sections = [{"text": text, "page": 1, "method": "pdf_text"}]
        chunks = chunk_sections(sections, actual, size=3, overlap=1)
        assert [c.content for c in chunks] == ["breakfast lunch breakfast", "breakfast lunch"]
        assert [c.token_count for c in chunks] == [3, 2]
        assert actual.offsets("café lunch") == [(0, 4), (5, 10)]
    print("Real tokenizer: original offsets, no silent truncation or padding, chunk overlap and Unicode passed.")


if __name__ == "__main__":
    main()
