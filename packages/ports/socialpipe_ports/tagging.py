"""Rule-based entity and relevance tagging port."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from socialpipe_ports.models import Post


@dataclass(slots=True)
class TagResult:
    """Output of deterministic rule-based relevance and drug tagging."""

    drugs: list[str] = field(default_factory=list)
    ms_matched: bool = False
    context_hints: list[str] = field(default_factory=list)
    send_to_llm: bool = False
    exclusion_reason: str = ""


class RuleTagger(Protocol):
    """Deterministic tagger driven by pack dictionary configuration."""

    def tag(self, post: Post) -> TagResult:
        """Evaluate cleaned post text and return drug/MS/noise decision."""
        ...
