from pathlib import Path

from socialpipe_core.stages.qa import ThresholdConfidencePolicy, run_qa
from socialpipe_ports.models import Post
from socialpipe_ports.qa import ConfidencePolicy

QA_PATH = Path(__file__).resolve().parents[2] / "packs" / "ms-ocrevus" / "qa.yaml"


def make_post(**kwargs) -> Post:
    defaults = {"source_row": 1, "post_id": "1", "raw_text": "", "raw_row": {}}
    defaults.update(kwargs)
    return Post(**defaults)


def test_policy_loads_threshold_from_yaml() -> None:
    policy = ThresholdConfidencePolicy.from_yaml(QA_PATH)
    assert isinstance(policy, ConfidencePolicy)
    assert policy.threshold == 0.6


def test_run_qa_uses_confidence_only_and_handles_not_ms_related() -> None:
    policy = ThresholdConfidencePolicy.from_yaml(QA_PATH)

    approved = make_post(post_id="1", send_to_llm=True, is_ms_related=True, confidence=0.85)
    low_conf = make_post(post_id="2", send_to_llm=True, is_ms_related=True, confidence=0.45)
    missing_conf = make_post(post_id="3", send_to_llm=True, is_ms_related=True, confidence=None)
    soft_issue_high_conf = make_post(
        post_id="4",
        send_to_llm=True,
        is_ms_related=True,
        confidence=1.0,
        validation_issues=["evidence quote not 3-8 words (2)"],
    )
    auto_noise = make_post(post_id="5", send_to_llm=False, confidence=None)
    llm_not_ms = make_post(
        post_id="6",
        send_to_llm=True,
        is_ms_related=False,
        confidence=None,
        reason="Not MS-related. Evidence: 'MS Teams'. Microsoft software.",
    )

    result = run_qa(
        [approved, low_conf, missing_conf, soft_issue_high_conf, auto_noise, llm_not_ms],
        policy,
    )

    assert len(result) == 6

    assert approved.needs_review is False
    assert approved.qa_status == "approved"

    assert low_conf.needs_review is True
    assert low_conf.qa_status == "needs_review"

    assert missing_conf.needs_review is True
    assert missing_conf.qa_status == "needs_review"

    # Confidence-only for now: high confidence stays approved despite soft validation_issues
    assert soft_issue_high_conf.needs_review is False
    assert soft_issue_high_conf.qa_status == "approved"

    assert auto_noise.needs_review is False
    assert auto_noise.qa_status == "auto_noise"

    assert llm_not_ms.needs_review is False
    assert llm_not_ms.qa_status == "not_ms_related"
