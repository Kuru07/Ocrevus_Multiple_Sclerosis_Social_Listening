"""Sink port for writing Phase 1 outputs."""

from __future__ import annotations

from typing import Any, Iterable, Protocol


class CellLengthExceededError(ValueError):
    """Raised when a cell value exceeds Excel's 32,767-character limit."""

    def __init__(self, sheet: str, row_num: int, column: str, length: int) -> None:
        self.sheet = sheet
        self.row_num = row_num
        self.column = column
        self.length = length
        super().__init__(
            f"Cell length {length} exceeds Excel limit (32767) at sheet={sheet!r}, "
            f"row={row_num}, column={column!r}"
        )


class Sink(Protocol):
    """Output sink for writing the Phase 1 workbook."""

    def write_workbook(
        self,
        raw_headers: list[str],
        raw_rows: Iterable[dict[str, Any]],
        duplicate_rows: Iterable[dict[str, Any]],
        unique_rows: Iterable[dict[str, Any]],
        noise_rows: Iterable[dict[str, Any]] = (),
    ) -> str:
        """Write Raw Main, Duplicate Posts, Unique Posts, and Noise Posts."""
        ...


class ClassifiedSink(Protocol):
    """Output sink for writing Phase 2 classified posts (CSV or XLSX)."""

    def write_classified(
        self,
        columns: list[str],
        rows: Iterable[dict[str, Any]],
        qa_rows: Iterable[dict[str, Any]] = (),
    ) -> str:
        """Write classified rows (and optional QA review rows) atomically."""
        ...
