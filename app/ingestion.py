"""Process wrapper for extraction, deliberately without persistent storage."""
import json
import os
from pathlib import Path
import subprocess
import sys

from app.extraction import ExtractionError

# Do not copy runtime credentials into the native document parser's environment.
WORKER_ENV_KEYS = {
    "PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR",
    "LANG", "LC_ALL", "TESSDATA_PREFIX", "LD_LIBRARY_PATH",
}


def extract_isolated(data: bytes, extension: str) -> dict:
    allowed_env = {k: v for k, v in os.environ.items() if k.upper() in WORKER_ENV_KEYS}
    allowed_env["OMP_THREAD_LIMIT"] = "2"
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.extraction_worker", extension],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=90,
            check=True,
            cwd=Path(__file__).resolve().parent.parent,
            env=allowed_env,
        )
        obj = json.loads(proc.stdout)
    except subprocess.TimeoutExpired as exc:
        raise ExtractionError("extraction_timeout", "Document processing exceeded its time limit.") from exc
    except (subprocess.SubprocessError, ValueError, OSError) as exc:
        raise ExtractionError("extraction_failed", "Document processing failed or exceeded its resources.") from exc
    if not obj["ok"]:
        raise ExtractionError(obj["code"], obj["message"])
    return obj["result"]
