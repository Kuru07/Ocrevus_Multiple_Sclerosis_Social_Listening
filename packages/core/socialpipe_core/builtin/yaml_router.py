from pathlib import Path
import yaml

from socialpipe_ports.models import Post
from socialpipe_ports.routing import Router


class YamlRouter(Router):
    """Computes a post's Entity Bucket from routing.yaml rules."""

    def __init__(self, config: dict) -> None:
        self.primary_drug = str(config.get("primary_drug", "Ocrevus")).strip()

        buckets = config.get("buckets", {})
        self.ocrevus_only = buckets.get("ocrevus_only", "Ocrevus Only")
        self.ocrevus_vs_competitor = buckets.get(
            "ocrevus_vs_competitor", "Ocrevus vs. Competitor"
        )
        self.competitor_only = buckets.get("competitor_only", "Competitor Only")
        self.general_ms = buckets.get("general_ms", "General MS (No Drug)")
        self.noise = buckets.get("noise", "Noise")

    @classmethod
    def from_yaml(cls, path: str | Path) -> "YamlRouter":
        """Load routing.yaml from disk and build a YamlRouter."""
        text = Path(path).read_text(encoding="utf-8")
        data = yaml.safe_load(text) or {}
        return cls(data)

    def decide_bucket(self, is_ms_related: bool, drugs_mentioned: list[str]) -> str:
        """Pick one of the 5 Entity Buckets from MS relevance and confirmed drugs."""
        if not is_ms_related:
            return self.noise

        primary_lower = self.primary_drug.lower()
        has_primary = False
        has_other = False

        for drug in drugs_mentioned:
            clean = drug.strip()
            if not clean:
                continue
            if clean.lower() == primary_lower:
                has_primary = True
            else:
                has_other = True

        if has_primary and not has_other:
            return self.ocrevus_only
        if has_primary and has_other:
            return self.ocrevus_vs_competitor
        if has_other:
            return self.competitor_only
        return self.general_ms

    def apply(self, post: Post) -> Post:
        """Set post.entity_bucket using post.is_ms_related and post.drugs_mentioned."""
        post.entity_bucket = self.decide_bucket(
            post.is_ms_related, post.drugs_mentioned
        )
        return post
