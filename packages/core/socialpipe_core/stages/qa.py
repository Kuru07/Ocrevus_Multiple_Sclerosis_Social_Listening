from pathlib import Path
import yaml

from socialpipe_ports.models import Post
from socialpipe_ports.qa import ConfidencePolicy


class ThresholdConfidencePolicy(ConfidencePolicy):
    """Flags posts whose LLM confidence is missing or below the threshold."""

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
        """Return True when LLM confidence is missing or below threshold.

        NOTE: Confidence-only for now; soft validation_issues (such as
        evidence quote length warnings) do not trigger review yet.
        """
        if not post.send_to_llm:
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
        elif not post.send_to_llm:
            post.qa_status = "auto_noise"
        else:
            post.qa_status = "approved"
    return posts
