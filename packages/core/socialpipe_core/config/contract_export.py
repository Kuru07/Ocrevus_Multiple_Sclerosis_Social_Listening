"""Export pack configuration as a JSON contract for dynamic frontends."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from socialpipe_core.config.loader import load_pack_from_dir
from socialpipe_core.config.schema import PackConfig


def build_pack_contract(pack: PackConfig) -> dict[str, Any]:
    """Serialize validated pack schemas into a frontend-ready contract dict."""
    return {
        "pack_id": pack.pack_id,
        "pack_version": pack.pack_version,
        "config_hash": pack.config_hash,
        "domain_name": pack.taxonomy.domain_name,
        "primary_brand": pack.routing.primary_brand,
        "domain_label": pack.routing.domain_label,
        "taxonomy": {
            "topics": [
                {"id": t.id, "name": t.name, "aliases": list(t.aliases)}
                for t in pack.taxonomy.topics
            ],
            "speaker_voices": list(pack.taxonomy.speaker_voices),
            "sentiments": list(pack.taxonomy.sentiments),
            "non_relevant_topic_label": pack.taxonomy.non_relevant_topic_label,
            "non_relevant_reason_prefix": pack.taxonomy.non_relevant_reason_prefix,
            "default_domain_sentiment_key": pack.taxonomy.default_domain_sentiment_key,
        },
        "routing": {
            "primary_brand": pack.routing.primary_brand,
            "buckets": {
                "brand_only": pack.routing.buckets.brand_only,
                "brand_vs_competitor": pack.routing.buckets.brand_vs_competitor,
                "competitor_only": pack.routing.buckets.competitor_only,
                "general_domain": pack.routing.buckets.general_domain,
                "noise": pack.routing.buckets.noise,
            },
        },
        "fieldmap": {
            "required_source_columns": list(pack.fieldmap.required_source_columns),
            "unique_posts_columns": list(pack.fieldmap.unique_posts_columns),
            "duplicate_posts_columns": list(pack.fieldmap.duplicate_posts_columns),
            "noise_posts_columns": list(pack.fieldmap.noise_posts_columns),
        },
        "qa": {
            "confidence_threshold": pack.qa.confidence_threshold,
        },
        "phase2": {
            "model": pack.pipeline.phase2.model,
            "batch_size": pack.pipeline.phase2.batch_size,
            "classify_all_posts": pack.pipeline.phase2.classify_all_posts,
            "output_sheets": list(pack.pipeline.phase2.output_sheets),
            "theme_consolidation_enabled": pack.pipeline.phase2.theme_consolidation.enabled,
        },
    }


def export_pack_contract(
    pack_dir: str | Path,
    output_path: str | Path,
) -> str:
    """Load `pack_dir` and write its JSON contract atomically to `output_path`."""
    pack = load_pack_from_dir(pack_dir)
    contract = build_pack_contract(pack)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.json")
    try:
        tmp.write_text(
            json.dumps(contract, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, out)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    return str(out)
