"""One bounded, isolated parser process. No secrets are required."""
from __future__ import annotations

import json
import sys


def main() -> int:
    # OS resource limits are an extra guard on POSIX; Windows has the wall-clock
    # timeout and input limits. This process is NOT an OS security sandbox.
    try:
        import resource
    except ImportError:
        pass
    else:
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (60, 65))

    from app.extraction import ExtractionError, MAX_UPLOAD_BYTES, extract_bytes

    try:
        data = sys.stdin.buffer.read(MAX_UPLOAD_BYTES + 1)
        result = extract_bytes(data, sys.argv[1])
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=True))
    except ExtractionError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "message": exc.message}))
    except Exception:
        print(json.dumps({"ok": False, "code": "extraction_failed", "message": "Unable to process this document."}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
