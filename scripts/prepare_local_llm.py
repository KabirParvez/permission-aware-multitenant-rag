"""Explicitly provision public, pinned model weights and official CPU runtime.

Linux x64/WSL and disposable Linux CI only. No document or query is sent.
"""
from pathlib import Path
import hashlib
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.answers import LLM_REPO, LLM_REVISION, LLM_FILENAME, LLM_SHA256

RELEASE = "b13847"
ARCHIVE = f"llama-{RELEASE}-bin-ubuntu-x64.tar.gz"
ARCHIVE_SHA256 = "d9636c5fb9de6e751a0d4389106c5b01e59e213b1502c0e0bd3141dfb1d2403c"
ARCHIVE_URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{RELEASE}/{ARCHIVE}"


def local_dir():
    return Path(os.environ.get("RAG_LLM_DIR", Path(__file__).resolve().parents[1] / "models" / "local-llm")).resolve()


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify_artifacts(directory):
    for name, expected in ((LLM_FILENAME, LLM_SHA256), (ARCHIVE, ARCHIVE_SHA256)):
        if not (directory / name).is_file() or sha256(directory / name) != expected:
            raise RuntimeError("Pinned local LLM artifacts missing or changed. Run preparation first.")


def main():
    if platform.system() != "Linux" or platform.machine() not in {"x86_64", "AMD64"}:
        raise RuntimeError("The pinned runtime is Linux x64; use WSL on Windows.")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from huggingface_hub import hf_hub_download

    directory = local_dir()
    directory.mkdir(parents=True, exist_ok=True)
    model = directory / LLM_FILENAME
    if not model.is_file() or sha256(model) != LLM_SHA256:
        hf_hub_download(repo_id=LLM_REPO, filename=LLM_FILENAME, revision=LLM_REVISION,
                        local_dir=directory, token=False, force_download=True)
    archive = directory / ARCHIVE
    if not archive.is_file() or sha256(archive) != ARCHIVE_SHA256:
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as out:
            temp = Path(out.name)
            try:
                with urllib.request.urlopen(ARCHIVE_URL, timeout=120) as download:
                    shutil.copyfileobj(download, out)
                out.flush()
                if sha256(temp) != ARCHIVE_SHA256:
                    raise RuntimeError("Runtime checksum mismatch.")
                temp.replace(archive)
            finally:
                temp.unlink(missing_ok=True)
    verify_artifacts(directory)
    print("Pinned Qwen model and llama.cpp CPU runtime verified.")


if __name__ == "__main__":
    main()
