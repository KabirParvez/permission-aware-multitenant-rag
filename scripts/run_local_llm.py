"""Start a single, loopback-only model worker from verified local artifacts."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import tarfile
import tempfile
import time

import httpx

from prepare_local_llm import ARCHIVE, local_dir, verify_artifacts
from app.answers import LLM_ALIAS, LLM_FILENAME, LLM_ORIGIN, llm_key


@contextmanager
def local_llm():
    key = llm_key()
    directory = local_dir()
    verify_artifacts(directory)
    # Never reuse an unknown process on the dedicated model port.
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", 56423)) == 0:
            raise RuntimeError("Dedicated local model port already in use.")
    with tempfile.TemporaryDirectory(prefix="rag-llm-", dir=directory) as temporary:
        temp = Path(temporary)
        with tarfile.open(directory / ARCHIVE, "r:gz") as archive:
            archive.extractall(temp, filter="data")
        binaries = list(temp.rglob("llama-server"))
        if len(binaries) != 1:
            raise RuntimeError("Verified CPU archive does not contain one llama-server binary.")
        binary = binaries[0]
        key_file = temp / "api-key"
        key_file.write_text(key + "\n")
        key_file.chmod(0o600)
        # Discard ambient LLM/router/proxy config: only our explicit runtime flags.
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "HOME": str(temp), "LD_LIBRARY_PATH": str(binary.parent)}
        command = [str(binary), "--model", str(directory / LLM_FILENAME),
            "--alias", LLM_ALIAS, "--host", "127.0.0.1", "--port", "56423",
            "--ctx-size", "4096", "--parallel", "1", "--threads", "2",
            "--n-gpu-layers", "0", "--no-webui", "--no-context-shift", "--no-cache-prompt",
            "--api-key-file", str(key_file), "--log-disable"]
        # Drop model stdout/stderr; no prompt or document content is logged.
        proc = subprocess.Popen(command, cwd=temp, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            ready = False
            deadline = time.monotonic() + 90
            with httpx.Client(base_url=LLM_ORIGIN, timeout=2, trust_env=False) as client:
                while time.monotonic() < deadline and proc.poll() is None:
                    try:
                        if client.get("/health").status_code == 200:
                            ready = True
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.5)
            if not ready:
                raise RuntimeError(f"Local llama.cpp startup failed (exit={proc.poll()}).")
            yield proc
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    with local_llm() as process:
        print(f"Local answer model ready at {LLM_ORIGIN}. Ctrl+C to stop.", flush=True)
        try:
            process.wait()
        except KeyboardInterrupt:
            pass
