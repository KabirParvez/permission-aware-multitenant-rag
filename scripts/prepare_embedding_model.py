"""One-time explicitly invoked public-model download, no user document data."""
from pathlib import Path
import json
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.embeddings import MODEL_REPO, MODEL_REVISION, MODEL_FILES, digest, model_path, verify_model_files


def main():
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from huggingface_hub import snapshot_download

    path = model_path()
    path.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=MODEL_REPO, revision=MODEL_REVISION, local_dir=path,
        allow_patterns=list(MODEL_FILES), token=False,
    )
    manifest = {
        "repo": MODEL_REPO,
        "revision": MODEL_REVISION,
        "sha256": {name: digest(path / name) for name in MODEL_FILES},
    }
    (path / "rag-model-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    verify_model_files(path)
    print("Pinned CPU model files prepared and verified.")


if __name__ == "__main__":
    main()
