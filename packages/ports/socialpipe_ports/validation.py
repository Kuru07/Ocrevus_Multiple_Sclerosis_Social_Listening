from abc import ABC, abstractmethod

from socialpipe_ports.models import Post


class Rule(ABC):
    """Base rulebook for checking whether a classified post is valid."""

    @abstractmethod
    def check(self, post: Post) -> list[str]:
        """Return a list of error messages for this post (empty if valid)."""
