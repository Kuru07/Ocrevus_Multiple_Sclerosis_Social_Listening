from pathlib import Path
import yaml

from socialpipe_ports.models import Post
from socialpipe_ports.qa import ConfidencePolicy


def _was_classified(post: Post) -> bool:
    """Return True when a post went through LLM classification."""
    return bool(
        post.send_to_llm
        or post.is_ms_related
        or post.primary_topic not in (None, "")
        or post.confidence is not None
        or post.reason
        or post.entity_sentiments
    )


class ThresholdConfidencePolicy(ConfidencePolicy):
    """Flags MS-related LLM posts whose confidence is missing or below threshold."""

    def __init__(self, threshold: float = 0.6) -> None:
        self.threshold = threshold

    @classmethod
    def from_yaml(cls, path: str | Path) -> "ThresholdConfidencePolicy":
        """Load confidence_threshold from qa.yaml."""
        text = Path(path).read_text(encoding="utf-8")
        data = yaml.safe_load(text) or {}
        threshold = float(data.get("confidence_threshold", 0.6))
        return cls(threshold=threshold)

    def needs_review(self, post: Post) -> bool:
        """Return True when an MS-related post has missing or low LLM confidence.

        NOTE: Confidence-only for now; soft validation_issues (such as
        evidence quote length warnings) do not trigger review yet.
        Non-MS posts (is_ms_related=False) have confidence=None by design
        and do not trigger review.
        """
        if not _was_classified(post) or not post.is_ms_related:
            return False

        if post.confidence is None or post.confidence < self.threshold:
            return True

        return False


def run_qa(posts: list[Post], policy: ConfidencePolicy) -> list[Post]:
    """Set needs_review and qa_status directly on each Post."""
    for post in posts:
        post.needs_review = policy.needs_review(post)
        if post.needs_review:
            post.qa_status = "needs_review"
        elif not _was_classified(post):
            post.qa_status = "auto_noise"
        elif not post.is_ms_related:
            post.qa_status = "not_ms_related"
        else:
            post.qa_status = "approved"
    return posts
