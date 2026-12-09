"""Streaming XLSX Sink adapter (Raw Main, Duplicate Posts, Unique Posts, Noise Posts)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Iterable

import openpyxl

from socialpipe_ports.sink import CellLengthExceededError

EXCEL_MAX_CELL_CHARS = 32767


def _sanitize_and_validate_cell(
    value: Any, sheet: str, row_num: int, column: str, fail_on_overflow: bool = True
) -> Any:
    if value is None:
        return None
    if isinstance(value, str) and len(value) > EXCEL_MAX_CELL_CHARS:
        if fail_on_overflow:
            raise CellLengthExceededError(sheet, row_num, column, len(value))
    return value


def _append_sheet_rows(
    wb: openpyxl.Workbook,
    title: str,
    headers: list[str],
    rows: Iterable[dict[str, Any]],
    fail_on_cell_overflow: bool,
) -> None:
    """Append header and validated rows to a write_only worksheet."""
    ws = wb.create_sheet(title=title)
    ws.append(headers)
    for row_idx, row in enumerate(rows, start=2):
        values = [
            _sanitize_and_validate_cell(
                row.get(col),
                title,
                row_idx,
                col,
                fail_on_cell_overflow,
            )
            for col in headers
        ]
        ws.append(values)


def _write_workbook_atomic(
    output_path: Path,
    populate: Callable[[openpyxl.Workbook], None],
) -> str:
    """Populate a write_only workbook and write atomically via a temp file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".tmp.xlsx")
    wb = openpyxl.Workbook(write_only=True)
    try:
        populate(wb)
        wb.save(tmp_path)
        wb.close()
    except Exception:
        wb.close()
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    os.replace(tmp_path, output_path)
    return str(output_path)


class XlsxWorkbookSink:
    """Writes the Phase 1 workbook in write_only mode with atomic rename."""

    def __init__(
        self,
        output_path: str | Path,
        duplicate_columns: list[str],
        unique_columns: list[str],
        noise_columns: list[str] | None = None,
        sheet_names: tuple[str, ...] = (
            "Raw Main",
            "Duplicate Posts",
            "Unique Posts",
            "Noise Posts",
        ),
        fail_on_cell_overflow: bool = True,
    ) -> None:
        self.output_path = Path(output_path)
        self.duplicate_columns = duplicate_columns
        self.unique_columns = unique_columns
        self.noise_columns = noise_columns or []
        self.sheet_names = tuple(sheet_names)
        self.fail_on_cell_overflow = fail_on_cell_overflow

    def _write_sheet(
        self,
        wb: openpyxl.Workbook,
        title: str,
        headers: list[str],
        rows: Iterable[dict[str, Any]],
    ) -> None:
        _append_sheet_rows(
            wb, title, headers, rows, self.fail_on_cell_overflow
        )

    def write_workbook(
        self,
        raw_headers: list[str],
        raw_rows: Iterable[dict[str, Any]],
        duplicate_rows: Iterable[dict[str, Any]],
        unique_rows: Iterable[dict[str, Any]],
        noise_rows: Iterable[dict[str, Any]] = (),
    ) -> str:
        """Write Raw Main, Duplicate Posts, Unique Posts, and Noise Posts atomically."""

        def populate(wb: openpyxl.Workbook) -> None:
            self._write_sheet(wb, self.sheet_names[0], raw_headers, raw_rows)
            self._write_sheet(
                wb, self.sheet_names[1], self.duplicate_columns, duplicate_rows
            )
            self._write_sheet(
                wb, self.sheet_names[2], self.unique_columns, unique_rows
            )
            if self.noise_columns and len(self.sheet_names) >= 4:
                self._write_sheet(
                    wb, self.sheet_names[3], self.noise_columns, noise_rows
                )

        return _write_workbook_atomic(self.output_path, populate)


class ClassifiedXlsxSink:
    """Writes Phase 2 classified posts and QA review rows atomically."""

    def __init__(
        self,
        output_path: str | Path,
        main_sheet: str = "Unique Posts",
        qa_sheet: str = "QA Review",
        fail_on_cell_overflow: bool = True,
    ) -> None:
        self.output_path = Path(output_path)
        self.main_sheet = main_sheet
        self.qa_sheet = qa_sheet
        self.fail_on_cell_overflow = fail_on_cell_overflow

    def write_classified(
        self,
        columns: list[str],
        rows: Iterable[dict[str, Any]],
        qa_rows: Iterable[dict[str, Any]] = (),
        extra_sheets: dict[str, tuple[list[str], Iterable[dict[str, Any]]]]
        | None = None,
    ) -> str:
        """Write classified posts, QA review, and optional Stage 2 summary sheets."""

        def populate(wb: openpyxl.Workbook) -> None:
            _append_sheet_rows(
                wb, self.main_sheet, columns, rows, self.fail_on_cell_overflow
            )
            _append_sheet_rows(
                wb, self.qa_sheet, columns, qa_rows, self.fail_on_cell_overflow
            )
            if extra_sheets:
                for sheet_name, (sheet_cols, sheet_rows) in extra_sheets.items():
                    _append_sheet_rows(
                        wb,
                        sheet_name,
                        sheet_cols,
                        sheet_rows,
                        self.fail_on_cell_overflow,
                    )

        return _write_workbook_atomic(self.output_path, populate)
