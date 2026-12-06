from pathlib import Path

import pytest

from socialpipe_core.stages.validate import (
    AllowedValuesRule,
    PreDrugMismatchRule,
    Topic11Rule,
    run_validate,
)
from socialpipe_ports.models import Post
from socialpipe_ports.validation import Rule

TAXONOMY_PATH = (
    Path(__file__).resolve().parents[2] / "packs" / "ms-ocrevus" / "taxonomy.yaml"
)


def make_post(**kwargs) -> Post:
    defaults = {"source_row": 1, "post_id": "1", "raw_text": "", "raw_row": {}}
    defaults.update(kwargs)
    return Post(**defaults)


@pytest.fixture(scope="module")
def allowed_rule() -> AllowedValuesRule:
    return AllowedValuesRule.from_yaml(TAXONOMY_PATH)


def test_rules_inherit_from_rule_abc(allowed_rule: AllowedValuesRule) -> None:
    assert isinstance(allowed_rule, Rule)
    assert isinstance(Topic11Rule(), Rule)
    assert isinstance(PreDrugMismatchRule(), Rule)


@pytest.mark.parametrize(
    "topic_name",
    [
        "Awareness, Community & Misconceptions",
        "Awareness & Community",
        "Misconceptions",
    ],
)
def test_valid_posts_with_mandated_topics_pass(
    allowed_rule: AllowedValuesRule, topic_name: str
) -> None:
    post = make_post(
        post_id="59090",
        raw_text="Rt x.com/amalyapharma/s...",
        group_id=17074,
        ms_matched=True,
        pre_drugs=["Ocrevus"],
        speaker_voice="Unknown",
        primary_topic=topic_name,
        sentiment="Neutral",
        confidence=1.0,
    )
    run_validate([post], [allowed_rule, Topic11Rule(), PreDrugMismatchRule()])
    assert post.validation_issues == []


def test_allowed_values_catches_bad_labels(allowed_rule: AllowedValuesRule) -> None:
    post = make_post(
        post_id="1",
        ms_matched=True,
        drugs_mentioned=["Ocrevus", "FakeDrug"],
        speaker_voice="Alien",
        primary_topic=99,
        sentiment="Angry",
    )
    errors = allowed_rule.check(post)
    assert len(errors) == 4


def test_topic_11_rule_enforces_ms_consistency() -> None:
    rule = Topic11Rule()

    bad_non_ms = make_post(post_id="1", ms_matched=False, primary_topic=2)
    assert len(rule.check(bad_non_ms)) == 1

    bad_ms = make_post(post_id="2", ms_matched=True, primary_topic=11)
    assert len(rule.check(bad_ms)) == 1

    good_noise = make_post(post_id="3", ms_matched=False, primary_topic=11)
    assert rule.check(good_noise) == []

    good_ms = make_post(
        post_id="4",
        ms_matched=True,
        primary_topic="Safety, Side Effects & Tolerability",
    )
    assert rule.check(good_ms) == []


def test_pre_drug_mismatch_rule_checks_only_when_drugs_mentioned_populated() -> None:
    rule = PreDrugMismatchRule()

    no_llm_drugs = make_post(
        post_id="1",
        send_to_llm=True,
        pre_drugs=["Ocrevus"],
        drugs_mentioned=[],
    )
    assert rule.check(no_llm_drugs) == []

    mismatch = make_post(
        post_id="2",
        send_to_llm=True,
        pre_drugs=["Ocrevus", "Kesimpta"],
        drugs_mentioned=["Ocrevus"],
    )
    assert rule.check(mismatch) == ["pre_drug missing from drugs_mentioned: Kesimpta"]
