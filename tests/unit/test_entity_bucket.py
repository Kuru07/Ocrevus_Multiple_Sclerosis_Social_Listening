from pathlib import Path

import pytest
import yaml

from socialpipe_core.builtin.yaml_router import YamlRouter
from socialpipe_core.config.schema import RoutingConfig
from socialpipe_core.stages.postprocess import (
    TopicCatalog,
    decide_entity_bucket,
    format_numbered_topic,
    run_postprocess,
)
from socialpipe_ports.models import Post
from socialpipe_ports.routing import Router

PACK_DIR = Path(__file__).resolve().parents[2] / "packs" / "ms-ocrevus"
ROUTING_PATH = PACK_DIR / "routing.yaml"
TAXONOMY_PATH = PACK_DIR / "taxonomy.yaml"


def make_post(**kwargs) -> Post:
    defaults = {"source_row": 1, "post_id": "1", "raw_text": "", "raw_row": {}}
    defaults.update(kwargs)
    return Post(**defaults)


@pytest.fixture(scope="module")
def routing_config() -> RoutingConfig:
    data = yaml.safe_load(ROUTING_PATH.read_text(encoding="utf-8")) or {}
    return RoutingConfig(**data)


@pytest.fixture(scope="module")
def topic_catalog() -> TopicCatalog:
    return TopicCatalog.from_yaml(TAXONOMY_PATH)


def test_phase1_yaml_router_matches_protocol(routing_config: RoutingConfig) -> None:
    router: Router = YamlRouter(routing_config)
    assert callable(getattr(router, "route", None))
    post = make_post(pre_drugs=["Ocrevus"], ms_matched=True)
    assert router.route(post) == "Ocrevus Only"


@pytest.mark.parametrize(
    ("is_ms_related", "drugs_mentioned", "expected_bucket"),
    [
        (True, ["Ocrevus"], "Ocrevus Only"),
        (True, ["Ocrevus", "Kesimpta"], "Ocrevus vs. Competitor"),
        (True, ["Kesimpta"], "Competitor Only"),
        (True, ["Kesimpta", "Briumvi"], "Competitor Only"),
        (True, [], "General MS (No Drug)"),
        (False, [], "Noise"),
        (False, ["Rituximab"], "Noise"),
        (False, ["Tysabri"], "Noise"),
    ],
)
def test_decide_entity_bucket(
    routing_config: RoutingConfig,
    is_ms_related: bool,
    drugs_mentioned: list[str],
    expected_bucket: str,
) -> None:
    bucket = decide_entity_bucket(is_ms_related, drugs_mentioned, config=routing_config)
    assert bucket == expected_bucket


def test_format_numbered_topic_for_sov_modelling(topic_catalog: TopicCatalog) -> None:
    assert (
        format_numbered_topic("Diagnosis & Healthcare Navigation", topic_catalog)
        == "9. Diagnosis & Healthcare Navigation"
    )
    assert format_numbered_topic(9, topic_catalog) == "9. Diagnosis & Healthcare Navigation"
    assert (
        format_numbered_topic("Awareness & Community", topic_catalog)
        == "10. Awareness & Community"
    )
    assert (
        format_numbered_topic("Awareness, Community & Misconceptions", topic_catalog)
        == "10. Awareness & Community"
    )
    assert format_numbered_topic("Misconceptions", topic_catalog) == "11. Misconceptions"
    assert (
        format_numbered_topic("", topic_catalog, is_ms_related=False)
        == "Non-MS / Noise"
    )


def test_run_postprocess_keeps_primary_topic_clean_and_routes_entity_bucket(
    routing_config: RoutingConfig,
) -> None:
    posts = [
        make_post(
            post_id="1",
            is_ms_related=True,
            pre_drugs=["Ocrevus"],
            primary_topic="Safety, Side Effects & Tolerability",
        ),
        make_post(
            post_id="2",
            ms_matched=True,
            is_ms_related=False,
            pre_drugs=["Rituximab"],
            primary_topic="",
        ),
        make_post(
            post_id="3",
            is_ms_related=True,
            drugs_mentioned=["Ocrevus", "Kesimpta"],
            primary_topic="Switching & Competitor Comparison",
        ),
    ]

    result = run_postprocess(posts, config=routing_config)

    assert result[0].entity_bucket == "Ocrevus Only"
    assert result[0].primary_topic == "Safety, Side Effects & Tolerability"

    assert result[1].entity_bucket == "Noise"
    assert result[1].primary_topic == ""

    assert result[2].entity_bucket == "Ocrevus vs. Competitor"
