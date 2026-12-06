"""Router port for deterministic Entity Bucket assignment."""

from __future__ import annotations

from typing import Protocol

from socialpipe_ports.models import Post


class Router(Protocol):
    """Computes deterministic Entity Bucket from rule-tagged drug and MS flags."""

    def route(self, post: Post) -> str:
        """Return Entity Bucket label for the given Post."""
        ...
