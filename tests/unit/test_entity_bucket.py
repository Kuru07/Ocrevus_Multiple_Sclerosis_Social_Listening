from pathlib import Path

import pytest

from socialpipe_core.builtin.yaml_router import YamlRouter
from socialpipe_core.stages.postprocess import run_postprocess
from socialpipe_ports.models import Post
from socialpipe_ports.routing import Router

ROUTING_PATH = (
    Path(__file__).resolve().parents[2] / "packs" / "ms-ocrevus" / "routing.yaml"
)


@pytest.fixture(scope="module")
def router() -> YamlRouter:
    return YamlRouter.from_yaml(ROUTING_PATH)


def test_inherits_router_abc(router: YamlRouter) -> None:
    assert isinstance(router, Router)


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
    router: YamlRouter,
    is_ms_related: bool,
    drugs_mentioned: list[str],
    expected_bucket: str,
) -> None:
    post = Post(
        post_id="1",
        is_ms_related=is_ms_related,
        drugs_mentioned=drugs_mentioned,
    )
    router.apply(post)
    assert post.entity_bucket == expected_bucket


def test_run_postprocess_updates_all_posts(router: YamlRouter) -> None:
    posts = [
        Post(post_id="1", is_ms_related=True, drugs_mentioned=["Ocrevus"]),
        Post(post_id="2", is_ms_related=True, drugs_mentioned=[]),
        Post(post_id="3", is_ms_related=False, drugs_mentioned=[]),
    ]

    result = run_postprocess(posts, router)

    assert len(result) == 3
    assert result[0].entity_bucket == "Ocrevus Only"
    assert result[1].entity_bucket == "General MS (No Drug)"
    assert result[2].entity_bucket == "Noise"
