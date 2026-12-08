from pathlib import Path

import pytest

from socialpipe_core.stages.validate import (
    AllowedValuesRule,
    MsRelevanceRule,
    PreDrugMismatchRule,
    run_validate,
)
from socialpipe_ports.models import Post
from socialpipe_ports.validation import Rule

TAXONOMY_PATH = (
    Path(__file__).resolve().parents[2] / "packs" / "ms-ocrevus" / "taxonomy.yaml"
)
DICTIONARY_PATH = (
    Path(__file__).resolve().parents[2] / "packs" / "ms-ocrevus" / "dictionary.yaml"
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
    assert isinstance(MsRelevanceRule(), Rule)
    assert isinstance(PreDrugMismatchRule(), Rule)


def test_allowed_values_reads_drugs_from_dictionary_yaml(
    allowed_rule: AllowedValuesRule,
) -> None:
    explicit = AllowedValuesRule.from_yaml(TAXONOMY_PATH, DICTIONARY_PATH)
    expected = {
        "Ocrevus",
        "Kesimpta",
        "Briumvi",
        "Tysabri",
        "Mavenclad",
        "Rituximab",
        "Other_DMT",
    }
    assert allowed_rule.allowed_drugs == expected
    assert explicit.allowed_drugs == expected


@pytest.mark.parametrize(
    "topic_name",
    [
        "Awareness & Community",
        "Misconceptions",
        "9. Diagnosis & Healthcare Navigation",
        "Awareness, Community & Misconceptions",
    ],
)
def test_valid_posts_with_prompt_v2_topics_pass(
    allowed_rule: AllowedValuesRule, topic_name: str
) -> None:
    post = make_post(
        post_id="59090",
        raw_text="Rt x.com/amalyapharma/s...",
        group_id=17074,
        send_to_llm=True,
        is_ms_related=True,
        pre_drugs=["Ocrevus"],
        speaker_voice="Unknown",
        primary_topic=topic_name,
        sentiment="Neutral",
        confidence=1.0,
        reason="Evidence: 'Rt x.com'. Primary topic: Awareness & Community; rejected Misconceptions; tone Neutral.",
    )
    run_validate([post], [allowed_rule, MsRelevanceRule(), PreDrugMismatchRule()])
    assert post.validation_issues == []


def test_not_ms_related_prompt_v2_output_passes(
    allowed_rule: AllowedValuesRule,
) -> None:
    post = make_post(
        post_id="99",
        send_to_llm=True,
        is_ms_related=False,
        speaker_voice="",
        primary_topic="",
        sentiment="",
        confidence=None,
        reason="  not ms-related. Evidence: 'MS Teams crashed'. Microsoft software.",
    )
    run_validate([post], [allowed_rule, MsRelevanceRule(), PreDrugMismatchRule()])
    assert post.validation_issues == []


def test_allowed_values_catches_bad_labels_and_blank_sentiment(
    allowed_rule: AllowedValuesRule,
) -> None:
    post = make_post(
        post_id="1",
        send_to_llm=True,
        is_ms_related=True,
        drugs_mentioned=["Ocrevus", "FakeDrug"],
        speaker_voice="Alien",
        primary_topic=99,
        sentiment="",
    )
    errors = allowed_rule.check(post)
    assert len(errors) == 4


def test_ms_relevance_rule_enforces_prompt_v2_contract() -> None:
    rule = MsRelevanceRule()

    bad_non_ms = make_post(
        post_id="1",
        send_to_llm=True,
        is_ms_related=False,
        speaker_voice="Unknown",
        primary_topic="Awareness & Community",
        sentiment="Neutral",
        confidence=0.9,
        reason="Not MS-related. Evidence: 'MS Teams'. Software.",
    )
    assert len(rule.check(bad_non_ms)) == 4

    bad_non_ms_reason = make_post(
        post_id="2",
        send_to_llm=True,
        is_ms_related=False,
        speaker_voice="",
        primary_topic="",
        sentiment="",
        confidence=None,
        reason="Microsoft Teams software.",
    )
    assert len(rule.check(bad_non_ms_reason)) == 1

    bad_ms_blank_topic = make_post(
        post_id="3",
        send_to_llm=True,
        is_ms_related=True,
        primary_topic="",
        reason="Evidence: 'Ocrevus works'. Primary topic: Efficacy.",
    )
    assert len(rule.check(bad_ms_blank_topic)) == 1

    good_ms = make_post(
        post_id="4",
        send_to_llm=True,
        is_ms_related=True,
        primary_topic="Misconceptions",
        reason="Evidence: 'ivermectin cures MS'. Primary topic: Misconceptions.",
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
