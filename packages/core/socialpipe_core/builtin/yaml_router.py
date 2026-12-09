"""Built-in YAML-driven Router for deterministic Entity Bucket assignment."""

from __future__ import annotations

from socialpipe_core.config.schema import RoutingConfig
from socialpipe_core.stages.postprocess import decide_entity_bucket
from socialpipe_ports.models import Post


class YamlRouter:
    """Computes Entity Bucket from programmatic entity and domain relevance flags."""

    def __init__(self, config: RoutingConfig) -> None:
        self.config = config

    def route(self, post: Post) -> str:
        """Assign Entity Bucket deterministically via shared routing rules."""
        return decide_entity_bucket(
            is_relevant=bool(post.domain_matched or post.pre_drugs),
            drugs_mentioned=post.pre_drugs,
            config=self.config,
        )
