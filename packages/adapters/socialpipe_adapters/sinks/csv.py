"""Atomic CSV Sink adapter for Phase 2 classified exports."""

from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import Any, Iterable


def _write_csv_atomic(
    path: Path,
    columns: list[str],
    rows: Iterable[dict[str, Any]],
    encoding: str,
) -> str:
    """Write rows to `path` via a temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp.csv")
    try:
        with tmp_path.open("w", encoding=encoding, newline="") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=columns,
                extrasaction="ignore",
                restval="",
            )
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return str(path)


class CsvClassifiedSink:
    """Writes classified posts (and optional QA review rows) to CSV atomically."""

    def __init__(
        self,
        output_path: str | Path,
        qa_output_path: str | Path | None = None,
        encoding: str = "utf-8-sig",
    ) -> None:
        self.output_path = Path(output_path)
        self.qa_output_path = Path(qa_output_path) if qa_output_path else None
        self.encoding = encoding

    def write_classified(
        self,
        columns: list[str],
        rows: Iterable[dict[str, Any]],
        qa_rows: Iterable[dict[str, Any]] = (),
    ) -> str:
        """Write main classified CSV (and optional QA CSV if `qa_output_path` is set)."""
        written = _write_csv_atomic(
            self.output_path,
            columns,
            rows,
            encoding=self.encoding,
        )
        if self.qa_output_path is not None:
            _write_csv_atomic(
                self.qa_output_path,
                columns,
                qa_rows,
                encoding=self.encoding,
            )
        return written
