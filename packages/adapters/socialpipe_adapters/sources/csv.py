"""Streaming CSV SourceConnector adapter."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterator

from socialpipe_ports.models import RawRecord


class CsvSourceConnector:
    """Streams rows from a CSV file in memory-bounded batches."""

    def __init__(self, file_path: str | Path, encoding: str = "utf-8-sig") -> None:
        self.file_path = Path(file_path)
        self.encoding = encoding
        if not self.file_path.is_file():
            raise FileNotFoundError(f"CSV input file not found: {self.file_path}")

    def get_headers(self) -> list[str]:
        """Read only the header row from the CSV file."""
        with self.file_path.open("r", encoding=self.encoding, newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if header is None:
                return []
            return [str(col) for col in header]

    def iter_batches(
        self, batch_size: int, skip_batches: int = 0
    ) -> Iterator[tuple[int, list[RawRecord]]]:
        """Stream CSV rows in batches of `batch_size`, skipping committed batches."""
        with self.file_path.open("r", encoding=self.encoding, newline="") as fh:
            reader = csv.DictReader(fh)
            batch: list[RawRecord] = []
            batch_idx = 0
            for row_num, row in enumerate(reader, start=2):  # 1 is header
                batch.append(RawRecord(row_number=row_num, data=dict(row)))
                if len(batch) >= batch_size:
                    batch_idx += 1
                    if batch_idx > skip_batches:
                        yield batch_idx, batch
                    batch = []
            if batch:
                batch_idx += 1
                if batch_idx > skip_batches:
                    yield batch_idx, batch
