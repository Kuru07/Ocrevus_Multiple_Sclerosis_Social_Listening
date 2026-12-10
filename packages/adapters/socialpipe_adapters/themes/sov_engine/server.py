"""Start and stop a llama.cpp server using explicit `SovConfig`."""

from __future__ import annotations

from contextlib import contextmanager
import logging
from pathlib import Path
import subprocess
import time
from typing import Iterator

import requests

from .config import SovConfig

log = logging.getLogger(__name__)


def model_path(repo: str, filename: str, cfg: SovConfig) -> Path:
    """Return path to a GGUF file in `cfg.models_dir`, downloading if missing."""
    cfg.models_dir.mkdir(parents=True, exist_ok=True)
    local = cfg.models_dir / filename
    if local.exists():
        return local
    try:
        from huggingface_hub import hf_hub_download
    except ImportError as exc:
        raise ImportError(
            "huggingface_hub is required to download SOV GGUF models. "
            "Install optional dependencies with: pip install -e .[sov]"
        ) from exc
    log.info("Downloading %s from %s", filename, repo)
    return Path(hf_hub_download(repo, filename, local_dir=cfg.models_dir))


@contextmanager
def llama_server(
    model: Path,
    args: list[str],
    cfg: SovConfig,
    timeout: int = 600,
) -> Iterator[str]:
    """Start llama-server for `model` on `cfg.port` and terminate cleanly on exit."""
    port = cfg.port
    try:
        requests.get(f"http://127.0.0.1:{port}/health", timeout=2)
        raise RuntimeError(
            f"Something is already listening on port {port}. Stop it or set SOV_PORT."
        )
    except requests.ConnectionError:
        pass

    cmd = [cfg.llama_server, "-m", str(model), "--port", str(port), "--host", "127.0.0.1", *args]
    log.info("Starting: %s", " ".join(cmd))
    cfg.cache_dir.mkdir(parents=True, exist_ok=True)
    logfile = open(cfg.cache_dir / f"llama-server-{port}.log", "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=logfile, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        start = time.time()
        time.sleep(1)
        while True:
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server exited early, see {logfile.name}")
            try:
                if requests.get(url + "/health", timeout=2).status_code == 200:
                    break
            except requests.ConnectionError:
                pass
            if time.time() - start > timeout:
                raise TimeoutError("llama-server did not become ready")
            time.sleep(1)
        log.info("Server ready after %.0fs", time.time() - start)
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()
        logfile.close()
