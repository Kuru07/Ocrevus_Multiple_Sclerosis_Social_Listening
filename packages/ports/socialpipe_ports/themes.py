"""ThemeConsolidator port for Stage 2 sub-theme clustering and naming."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from socialpipe_ports.models import ThemeConsolidationResult


class ThemeConsolidator(Protocol):
    """Port for Stage 2 sub-theme consolidation (e.g., sov-modelling)."""

    def consolidate(
        self,
        classified_path: str | Path,
        *,
        sheet_name: str = "Unique Posts",
        topic_numbers: list[int] | None = None,
        output_dir: str | Path | None = None,
    ) -> ThemeConsolidationResult:
        """Group posts within each topic into named consolidated themes."""
        ...
