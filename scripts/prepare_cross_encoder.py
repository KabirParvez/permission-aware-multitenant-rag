"""Explicit download of only pinned public ONNX weights and tokenizer."""
from pathlib import Path
import json
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.cross_encoder import (CROSS_REPO, CROSS_REVISION, CROSS_FILES, CROSS_WEIGHTS,
    CROSS_SHA256, cross_path, digest, verify_cross_files)


def main():
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from huggingface_hub import snapshot_download
    path = cross_path()
    path.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=CROSS_REPO, revision=CROSS_REVISION, local_dir=path,
                      allow_patterns=list(CROSS_FILES), token=False)
    hashes = {name: digest(path / name) for name in CROSS_FILES}
    if hashes[CROSS_WEIGHTS] != CROSS_SHA256:
        raise RuntimeError("Downloaded ONNX weights do not match the published SHA-256.")
    (path / "rag-cross-manifest.json").write_text(json.dumps({
        "repo": CROSS_REPO, "revision": CROSS_REVISION, "sha256": hashes,
    }, indent=2) + "\n")
    verify_cross_files(path)
    print("Pinned quantized CPU cross-encoder prepared and verified.")


if __name__ == "__main__":
    main()
