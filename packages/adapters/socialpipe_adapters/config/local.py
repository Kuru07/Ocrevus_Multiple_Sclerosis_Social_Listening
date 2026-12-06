"""Local filesystem ConfigProvider adapter (imports zero core modules)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml


class LocalConfigProvider:
    """Loads raw pack YAML files from a local packs/ directory."""

    def __init__(self, packs_root: str | Path = "packs") -> None:
        self.packs_root = Path(packs_root)

    def load_pack(self, pack_id: str) -> dict[str, Any]:
        """Load raw pack YAML dicts and compute deterministic config_hash/pack_version."""
        root = self.packs_root / pack_id
        if not root.is_dir():
            raise FileNotFoundError(f"Pack directory not found: {root}")

        raw: dict[str, Any] = {}
        for name in ("pipeline", "fieldmap", "dictionary"):
            path = root / f"{name}.yaml"
            if not path.is_file():
                raise FileNotFoundError(f"Required pack file missing: {path}")
            with path.open("r", encoding="utf-8") as fh:
                raw[name] = yaml.safe_load(fh) or {}

        canonical = json.dumps(raw, sort_keys=True, ensure_ascii=False)
        config_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return {
            "raw": raw,
            "config_hash": config_hash,
            "pack_version": config_hash[:12],
        }
