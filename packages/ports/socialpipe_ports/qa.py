from abc import ABC, abstractmethod

from socialpipe_ports.models import Post


class ConfidencePolicy(ABC):
    """Base rulebook for deciding whether a post needs human review."""

    @abstractmethod
    def needs_review(self, post: Post) -> bool:
        """Return True when this post should go to review."""
