"""Rule-based entity and relevance tagging port."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from socialpipe_ports.models import Post


@dataclass(slots=True)
class TagResult:
    """Output of deterministic rule-based relevance and entity tagging."""

    drugs: list[str] = field(default_factory=list)
    domain_matched: bool = False
    context_hints: list[str] = field(default_factory=list)
    send_to_llm: bool = False
    exclusion_reason: str = ""

    @property
    def ms_matched(self) -> bool:
        """Backward-compatible alias for domain_matched."""
        return self.domain_matched


class RuleTagger(Protocol):
    """Deterministic tagger driven by pack dictionary configuration."""

    def tag(self, post: Post) -> TagResult:
        """Evaluate cleaned post text and return entity/domain/noise decision."""
        ...
