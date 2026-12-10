"""Post embeddings via llama.cpp with disk `.npz` caching driven by `SovConfig`."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import time

import numpy as np
import requests

from . import progress
from .config import SovConfig
from .server import llama_server, model_path

log = logging.getLogger(__name__)

BATCH = 32
GPU_SETUPS = [(99, 512), (99, 256), (34, 256), (32, 256), (28, 256), (20, 256), (0, 512)]


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _cache_file(cfg: SovConfig) -> Path:
    return cfg.cache_dir / f"embeddings-{cfg.embed_file.removesuffix('.gguf')}.npz"


def _load_cache(cfg: SovConfig) -> dict[str, np.ndarray]:
    path = _cache_file(cfg)
    if not path.exists():
        return {}
    z = np.load(path)
    return dict(zip(z["keys"].tolist(), z["vecs"]))


def _save_cache(cfg: SovConfig, cache: dict[str, np.ndarray]) -> None:
    if not cache:
        return
    cfg.cache_dir.mkdir(parents=True, exist_ok=True)
    keys = np.array(list(cache.keys()))
    vecs = np.stack(list(cache.values())).astype(np.float32)
    np.savez(_cache_file(cfg), keys=keys, vecs=vecs)


def server_args(gpu_layers: int = 99, ubatch: int = 512) -> list[str]:
    return [
        "--embedding",
        "--pooling",
        "last",
        "-ngl",
        str(gpu_layers),
        "-fa",
        "on",
        "-c",
        "8192",
        "-np",
        "1",
        "-b",
        "8192",
        "-ub",
        str(ubatch),
        "-ctk",
        "q8_0",
        "-ctv",
        "q8_0",
        "--cache-ram",
        "0",
    ]


def _start(model: Path, cfg: SovConfig):
    """Start the embedder with the best setup that fits in free GPU memory."""
    for gpu_layers, ubatch in GPU_SETUPS:
        cm = llama_server(model, server_args(gpu_layers, ubatch), cfg)
        try:
            url = cm.__enter__()
        except RuntimeError:
            log.warning(
                "Embedder didn't fit on GPU (%s layers, ubatch %d); trying lighter setup",
                "all" if gpu_layers == 99 else gpu_layers,
                ubatch,
            )
            continue
        return cm, url
    raise RuntimeError("The embedder could not start; see .sov_cache/llama-server-*.log")


def embed_posts(texts: list[str], cfg: SovConfig) -> np.ndarray:
    """Return an (n, dim) array of L2-normalized embedding vectors, one per post."""
    instruction = cfg.resolved_embed_instruction()
    prompts = [instruction + t for t in texts]
    keys = [_key(p) for p in prompts]
    cache = _load_cache(cfg)
    distinct = dict(zip(keys, prompts))
    todo = sorted((k, p) for k, p in distinct.items() if k not in cache)
    log.info(
        "%d posts (%d distinct texts): %d cached, %d to embed",
        len(texts),
        len(distinct),
        len(distinct) - len(todo),
        len(todo),
    )

    if todo:
        model = model_path(cfg.embed_repo, cfg.embed_file, cfg)
        progress.ui.embed_start(len(distinct) - len(todo))
        cm, url = _start(model, cfg)
        try:
            progress.ui.task("Embedding posts", len(todo))
            for i in range(0, len(todo), BATCH):
                chunk = todo[i : i + BATCH]
                t0 = time.time()
                r = requests.post(
                    url + "/v1/embeddings",
                    json={"input": [p for _, p in chunk]},
                    timeout=600,
                )
                r.raise_for_status()
                tokens = r.json().get("usage", {}).get("prompt_tokens", 0)
                progress.ui.embed_done(len(chunk), tokens, time.time() - t0)
                for (k, _), item in zip(
                    chunk, sorted(r.json()["data"], key=lambda d: d["index"])
                ):
                    cache[k] = np.asarray(item["embedding"], dtype=np.float32)
                progress.ui.advance(len(chunk))
                if (i // BATCH) % 20 == 0:
                    _save_cache(cfg, cache)
        finally:
            cm.__exit__(None, None, None)
            _save_cache(cfg, cache)

    vecs = np.stack([cache[k] for k in keys]).astype(np.float32)
    return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)
