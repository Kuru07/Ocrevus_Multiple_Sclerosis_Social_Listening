"""Streaming XLSX SourceConnector adapter using openpyxl read_only mode."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import openpyxl

from socialpipe_ports.models import RawRecord


class XlsxSourceConnector:
    """Streams rows from an XLSX worksheet in memory-bounded batches."""

    def __init__(self, file_path: str | Path, sheet_name: str | None = None) -> None:
        self.file_path = Path(file_path)
        self.sheet_name = sheet_name
        if not self.file_path.is_file():
            raise FileNotFoundError(f"XLSX input file not found: {self.file_path}")

    def _open_sheet(self) -> tuple[openpyxl.Workbook, Any]:
        wb = openpyxl.load_workbook(self.file_path, read_only=True, data_only=True)
        if self.sheet_name and self.sheet_name in wb.sheetnames:
            ws = wb[self.sheet_name]
        else:
            ws = wb.active
        return wb, ws

    def get_headers(self) -> list[str]:
        """Read only the header row from the target worksheet."""
        wb, ws = self._open_sheet()
        try:
            rows = ws.iter_rows(values_only=True)
            header = next(rows, None)
            if header is None:
                return []
            return ["" if col is None else str(col) for col in header]
        finally:
            wb.close()

    def iter_batches(
        self, batch_size: int, skip_batches: int = 0
    ) -> Iterator[tuple[int, list[RawRecord]]]:
        """Stream XLSX rows in batches of `batch_size`, skipping committed batches."""
        wb, ws = self._open_sheet()
        try:
            rows = ws.iter_rows(values_only=True)
            header_tuple = next(rows, None)
            if header_tuple is None:
                return
            headers = ["" if col is None else str(col) for col in header_tuple]

            batch: list[RawRecord] = []
            batch_idx = 0
            for row_num, values in enumerate(rows, start=2):
                row_dict = {
                    headers[i]: (values[i] if i < len(values) else None)
                    for i in range(len(headers))
                }
                batch.append(RawRecord(row_number=row_num, data=row_dict))
                if len(batch) >= batch_size:
                    batch_idx += 1
                    if batch_idx > skip_batches:
                        yield batch_idx, batch
                    batch = []
            if batch:
                batch_idx += 1
                if batch_idx > skip_batches:
                    yield batch_idx, batch
        finally:
            wb.close()
