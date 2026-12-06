"""Built-in YAML-driven Router for deterministic Entity Bucket assignment."""

from __future__ import annotations

from socialpipe_core.config.schema import RoutingConfig
from socialpipe_ports.models import Post


class YamlRouter:
    """Computes Entity Bucket from programmatic drug and MS relevance flags."""

    def __init__(self, config: RoutingConfig) -> None:
        self.config = config

    def route(self, post: Post) -> str:
        """Assign Entity Bucket deterministically."""
        drugs = post.pre_drugs
        brand = self.config.primary_brand
        b = self.config.buckets

        if drugs:
            has_brand = brand in drugs
            has_competitor = any(d != brand for d in drugs)
            if has_brand and not has_competitor:
                return b.ocrevus_only
            if has_brand and has_competitor:
                return b.ocrevus_vs_competitor
            return b.competitor_only

        if post.ms_matched:
            return b.general_ms

        return b.noise
