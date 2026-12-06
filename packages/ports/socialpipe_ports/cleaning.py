"""Cleaning and deduplication port definitions."""

from __future__ import annotations

from typing import Protocol

from socialpipe_ports.models import Post


class CleanStep(Protocol):
    """Single deterministic text-cleaning transformation."""

    name: str

    def apply(self, text: str) -> str:
        """Transform text and return the cleaned string."""
        ...


class DedupStrategy(Protocol):
    """Computes a canonical deduplication key for a cleaned Post."""

    def key(self, post: Post) -> str:
        """Return deterministic hash key for global group deduplication."""
        ...
