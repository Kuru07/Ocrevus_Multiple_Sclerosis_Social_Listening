"""Stage 2 bridge adapter invoking the external `sov-modelling` pipeline."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable

import openpyxl

from socialpipe_ports.models import ThemeConsolidationResult


def _squash(name: str) -> str:
    return re.sub(r"[\W_]+", "", name.lower())


def _find_col(headers: list[str], *candidates: str) -> int | None:
    by_key = {_squash(h): idx for idx, h in enumerate(headers)}
    for name in candidates:
        pos = by_key.get(_squash(name))
        if pos is not None:
            return pos
    return None


def _default_runner(cmd: list[str], cwd: Path) -> None:
    subprocess.run(cmd, cwd=str(cwd), check=True)


def parse_sov_workbook(workbook_path: str | Path) -> ThemeConsolidationResult:
    """Parse `Posts` and `Theme Summary` sheets produced by `sov-modelling`."""
    path = Path(workbook_path)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    themes_by_post_id: dict[str, tuple[str, str]] = {}
    summary_columns: list[str] = []
    summary_rows: list[dict[str, Any]] = []

    try:
        if "Posts" in wb.sheetnames:
            rows = wb["Posts"].iter_rows(values_only=True)
            header = [str(c or "") for c in next(rows, ())]
            id_idx = _find_col(header, "Post ID", "Post_ID")
            theme_idx = _find_col(header, "Consolidated Theme")
            desc_idx = _find_col(header, "Theme Description")
            if id_idx is not None and theme_idx is not None:
                for row in rows:
                    if id_idx >= len(row) or row[id_idx] is None:
                        continue
                    pid = str(row[id_idx]).strip()
                    raw_theme = (
                        row[theme_idx] if theme_idx < len(row) else None
                    )
                    raw_desc = (
                        row[desc_idx]
                        if desc_idx is not None and desc_idx < len(row)
                        else None
                    )
                    if pid and raw_theme not in (None, ""):
                        themes_by_post_id[pid] = (
                            str(raw_theme).strip(),
                            str(raw_desc or "").strip(),
                        )

        if "Theme Summary" in wb.sheetnames:
            s_rows = wb["Theme Summary"].iter_rows(values_only=True)
            header = [str(c or "") for c in next(s_rows, ())]
            summary_columns = [col for col in header if col]
            for row in s_rows:
                summary_rows.append(
                    {
                        header[i]: (row[i] if i < len(row) else None)
                        for i in range(len(header))
                        if header[i]
                    }
                )
    finally:
        wb.close()

    return ThemeConsolidationResult(
        themes_by_post_id=themes_by_post_id,
        summary_columns=summary_columns,
        summary_rows=summary_rows,
        output_workbook=str(path),
    )


class SovModellingConsolidator:
    """Runs external `sov-modelling` CLI and hydrates Consolidated Theme onto Posts."""

    def __init__(
        self,
        sov_dir: str | Path | None = None,
        python_executable: str | None = None,
        leiden: bool = False,
        runner: Callable[[list[str], Path], None] | None = None,
    ) -> None:
        raw_dir = sov_dir or os.environ.get("SOV_MODELLING_DIR")
        self.sov_dir = Path(raw_dir) if raw_dir else None
        self.python_executable = (
            python_executable
            or os.environ.get("SOV_PYTHON")
            or sys.executable
        )
        self.leiden = leiden
        self._runner = runner or _default_runner

    def consolidate(
        self,
        classified_path: str | Path,
        *,
        sheet_name: str = "Unique Posts",
        topic_numbers: list[int] | None = None,
        output_dir: str | Path | None = None,
    ) -> ThemeConsolidationResult:
        """Invoke `sov-modelling` on `classified_path` and parse Consolidated Themes."""
        if self.sov_dir is None:
            raise FileNotFoundError(
                "sov-modelling directory is not configured. Set phase2.theme_consolidation.sov_dir, "
                "pass --sov-dir, or set SOV_MODELLING_DIR."
            )
        entrypoint = self.sov_dir / "run.py"
        if not entrypoint.is_file():
            raise FileNotFoundError(f"sov-modelling entrypoint not found: {entrypoint}")

        in_path = Path(classified_path).resolve()
        out_root = Path(output_dir).resolve() if output_dir else in_path.parent
        out_root.mkdir(parents=True, exist_ok=True)
        out_name = f"{in_path.stem}_sov"

        cmd = [
            self.python_executable,
            str(entrypoint),
            "-i",
            str(in_path),
            "--sheet",
            sheet_name,
            "-o",
            str(out_root),
            "--output-name",
            out_name,
        ]
        if topic_numbers:
            cmd.extend(["-t", *[str(n) for n in topic_numbers]])
        if self.leiden:
            cmd.append("--leiden")

        self._runner(cmd, self.sov_dir)
        result_path = out_root / f"{out_name}.xlsx"
        if not result_path.is_file():
            raise FileNotFoundError(
                f"Expected sov-modelling output workbook not found: {result_path}"
            )
        return parse_sov_workbook(result_path)
