"""Pack configuration loader and deterministic hash calculator."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from socialpipe_core.config.schema import (
    DictionaryConfig,
    FieldMapConfig,
    PackConfig,
    PipelineConfig,
    QAConfig,
    RoutingConfig,
    TaxonomyConfig,
)


def _compute_config_hash(raw_payloads: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hash over fieldmap, dictionary, and pipeline configs."""
    canonical = json.dumps(raw_payloads, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_pack_from_dir(pack_dir: str | Path) -> PackConfig:
    """Load and validate pipeline.yaml, fieldmap.yaml, and dictionary.yaml from a pack folder."""
    root = Path(pack_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Pack directory not found: {root}")

    files = {
        "pipeline": root / "pipeline.yaml",
        "fieldmap": root / "fieldmap.yaml",
        "dictionary": root / "dictionary.yaml",
    }
    raw: dict[str, Any] = {}
    for name, path in files.items():
        if not path.is_file():
            raise FileNotFoundError(f"Required pack file missing: {path}")
        with path.open("r", encoding="utf-8") as fh:
            raw[name] = yaml.safe_load(fh) or {}

    pipeline = PipelineConfig.model_validate(raw["pipeline"])
    fieldmap = FieldMapConfig.model_validate(raw["fieldmap"])
    dictionary = DictionaryConfig.model_validate(raw["dictionary"])

    routing_path = root / "routing.yaml"
    routing_raw: dict[str, Any] = {}
    if routing_path.is_file():
        with routing_path.open("r", encoding="utf-8") as fh:
            routing_raw = yaml.safe_load(fh) or {}
    routing = RoutingConfig.model_validate(routing_raw)
    raw["routing"] = routing_raw

    taxonomy_path = root / pipeline.phase2.taxonomy_file
    taxonomy_raw: dict[str, Any] = {}
    if taxonomy_path.is_file():
        with taxonomy_path.open("r", encoding="utf-8") as fh:
            taxonomy_raw = yaml.safe_load(fh) or {}
    taxonomy = TaxonomyConfig.model_validate(taxonomy_raw)
    raw["taxonomy"] = taxonomy_raw

    qa_path = root / "qa.yaml"
    qa_raw: dict[str, Any] = {}
    if qa_path.is_file():
        with qa_path.open("r", encoding="utf-8") as fh:
            qa_raw = yaml.safe_load(fh) or {}
    qa = QAConfig.model_validate(qa_raw)
    raw["qa"] = qa_raw

    config_hash = _compute_config_hash(raw)

    return PackConfig(
        pack_id=pipeline.pipeline_id,
        pack_version=config_hash[:12],
        config_hash=config_hash,
        pipeline=pipeline,
        fieldmap=fieldmap,
        dictionary=dictionary,
        routing=routing,
        taxonomy=taxonomy,
        qa=qa,
    )
