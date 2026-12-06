from pathlib import Path

import pytest
import yaml

from socialpipe_core.builtin.yaml_router import YamlRouter
from socialpipe_core.config.schema import RoutingConfig
from socialpipe_core.stages.postprocess import decide_entity_bucket, run_postprocess
from socialpipe_ports.models import Post
from socialpipe_ports.routing import Router

ROUTING_PATH = (
    Path(__file__).resolve().parents[2] / "packs" / "ms-ocrevus" / "routing.yaml"
)


def make_post(**kwargs) -> Post:
    defaults = {"source_row": 1, "post_id": "1", "raw_text": "", "raw_row": {}}
    defaults.update(kwargs)
    return Post(**defaults)


@pytest.fixture(scope="module")
def routing_config() -> RoutingConfig:
    data = yaml.safe_load(ROUTING_PATH.read_text(encoding="utf-8")) or {}
    return RoutingConfig(**data)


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


def test_run_postprocess_updates_all_posts(routing_config: RoutingConfig) -> None:
    posts = [
        make_post(post_id="1", is_ms_related=True, drugs_mentioned=["Ocrevus"]),
        make_post(post_id="2", is_ms_related=True, drugs_mentioned=[]),
        make_post(post_id="3", is_ms_related=False, drugs_mentioned=[]),
    ]

    result = run_postprocess(posts, config=routing_config)

    assert len(result) == 3
    assert result[0].entity_bucket == "Ocrevus Only"
    assert result[1].entity_bucket == "General MS (No Drug)"
    assert result[2].entity_bucket == "Noise"
