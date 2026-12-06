"""Telemetry Reporter port."""

from __future__ import annotations

from typing import Any, Protocol


class Reporter(Protocol):
    """Structured event reporter for pipeline progress and audit metrics."""

    def emit(self, event: str, payload: dict[str, Any] | None = None) -> None:
        """Emit a structured telemetry event."""
        ...
