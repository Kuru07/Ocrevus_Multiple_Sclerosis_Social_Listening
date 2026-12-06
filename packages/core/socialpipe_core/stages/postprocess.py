from socialpipe_core.config.schema import RoutingConfig
from socialpipe_ports.models import Post


def decide_entity_bucket(
    is_ms_related: bool,
    drugs_mentioned: list[str],
    config: RoutingConfig | None = None,
) -> str:
    """Compute final Entity Bucket from LLM-confirmed MS and drug fields."""
    cfg = config or RoutingConfig()
    if not is_ms_related:
        return cfg.buckets.noise

    brand_lower = cfg.primary_brand.lower()
    has_brand = False
    has_other = False

    for drug in drugs_mentioned:
        clean = drug.strip()
        if not clean:
            continue
        if clean.lower() == brand_lower:
            has_brand = True
        else:
            has_other = True

    if has_brand and not has_other:
        return cfg.buckets.ocrevus_only
    if has_brand and has_other:
        return cfg.buckets.ocrevus_vs_competitor
    if has_other:
        return cfg.buckets.competitor_only
    return cfg.buckets.general_ms


def run_postprocess(
    posts: list[Post], config: RoutingConfig | None = None
) -> list[Post]:
    """Compute final Entity Bucket on every post after LLM classification."""
    for post in posts:
        post.entity_bucket = decide_entity_bucket(
            post.is_ms_related, post.drugs_mentioned, config=config
        )
    return posts
