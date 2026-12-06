from abc import ABC, abstractmethod

from socialpipe_ports.models import Post


class Router(ABC):
    """Base rulebook for computing a post's Entity Bucket."""

    @abstractmethod
    def apply(self, post: Post) -> Post:
        """Compute and set post.entity_bucket."""
