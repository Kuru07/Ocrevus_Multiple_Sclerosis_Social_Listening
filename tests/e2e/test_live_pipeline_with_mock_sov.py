"""Live end-to-end pipeline experiment: real Phase 1 + real Gemini Phase 2 + mock SOV."""

from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import shutil
import sqlite3

import openpyxl
import pytest

from socialpipe_adapters.themes.sov_modelling import parse_sov_workbook
from socialpipe_core import bootstrap, cli
from socialpipe_core.bootstrap import run_phase1_etl, run_phase2_classify
from socialpipe_ports.models import ThemeConsolidationResult

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "packs" / "ms-ocrevus"
_DATA_MASTER = ROOT / "Data" / "Consolidated_Master_Data.xlsx"
MASTER_XLSX = (
    _DATA_MASTER
    if _DATA_MASTER.is_file()
    else ROOT / "Consolidated_Master_Data.xlsx"
)
ENV_FILE = ROOT / ".env"

_RUN_LIVE = os.environ.get("RUN_LIVE_GEMINI_TESTS") == "1"
_HAS_PREREQS = MASTER_XLSX.is_file() and ENV_FILE.is_file()


class _RealisticMockSovConsolidator:
    """Simulates sov-modelling by reading Stage 1 Unique Posts and writing a _sov.xlsx."""

    def consolidate(
        self,
        classified_path: str | Path,
        *,
        sheet_name: str = "Unique Posts",
        topic_numbers: list[int] | None = None,
        output_dir: str | Path | None = None,
    ) -> ThemeConsolidationResult:
        in_path = Path(classified_path)
        wb_in = openpyxl.load_workbook(in_path, read_only=True, data_only=True)
        try:
            rows_iter = wb_in[sheet_name].iter_rows(values_only=True)
            headers = [str(c or "") for c in next(rows_iter)]
            pid_idx = headers.index("Post ID")
            topic_idx = headers.index("topics")
            msg_idx = headers.index("Message")
            topic_rows: list[tuple[str, str, str]] = []
            for row in rows_iter:
                pid = str(row[pid_idx] or "").strip()
                topic = str(row[topic_idx] or "").strip()
                msg = str(row[msg_idx] or "").strip()
                if pid:
                    topic_rows.append((pid, topic, msg))
        finally:
            wb_in.close()

        out_root = Path(output_dir) if output_dir else in_path.parent
        sov_xlsx = out_root / f"{in_path.stem}_sov.xlsx"
        wb_out = openpyxl.Workbook()
        ws_posts = wb_out.active
        ws_posts.title = "Posts"
        ws_posts.append(["Post ID", "Topic", "Consolidated Theme", "Theme Description"])

        topic_counts: Counter[str] = Counter()
        example_by_topic: dict[str, str] = {}
        for pid, topic, msg in topic_rows:
            if not topic or "non-ms" in topic.lower() or "noise" in topic.lower():
                continue
            topic_counts[topic] += 1
            example_by_topic.setdefault(topic, msg[:120])
            short_topic = topic.split(". ", 1)[-1]
            theme_name = f"{short_topic} — Consolidated Subtheme"
            desc = f"Mock SOV cluster summarizing {short_topic} discussion."
            ws_posts.append([pid, topic, theme_name, desc])

        ws_sum = wb_out.create_sheet("Theme Summary")
        ws_sum.append(["Topic", "Consolidated Theme", "Description", "Posts", "Example 1"])
        for topic, cnt in topic_counts.most_common():
            short_topic = topic.split(". ", 1)[-1]
            ws_sum.append(
                [
                    topic,
                    f"{short_topic} — Consolidated Subtheme",
                    f"Mock SOV cluster summarizing {short_topic} discussion.",
                    cnt,
                    example_by_topic.get(topic, ""),
                ]
            )
        wb_out.save(sov_xlsx)
        wb_out.close()

        return parse_sov_workbook(sov_xlsx)


@pytest.mark.skipif(
    not (_RUN_LIVE and _HAS_PREREQS),
    reason="Set RUN_LIVE_GEMINI_TESTS=1 with .env and Consolidated_Master_Data.xlsx to run live E2E",
)
def test_live_full_pipeline_with_mock_sov(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Run real Phase 1 -> Phase 2 wave 1 -> SQLite resume wave 2 -> Mock SOV -> Final XLSX."""
    # 1. Slice first 20 real rows from Consolidated_Master_Data.xlsx ('Master Data')
    sliced_input = tmp_path / "master_slice_20.xlsx"
    src_wb = openpyxl.load_workbook(MASTER_XLSX, read_only=True, data_only=True)
    dst_wb = openpyxl.Workbook(write_only=True)
    try:
        src_ws = src_wb["Master Data"]
        dst_ws = dst_wb.create_sheet("Master Data")
        for idx, row in enumerate(src_ws.iter_rows(values_only=True)):
            dst_ws.append(list(row))
            if idx >= 20:  # 1 header + 20 data rows
                break
        dst_wb.save(sliced_input)
    finally:
        src_wb.close()
        dst_wb.close()

    # 2. Phase 1 ETL (real Phase1Orchestrator, cleaning, rule tagging, dedup, SQLite, XLSX)
    phase1_xlsx = tmp_path / "phase1_output.xlsx"
    p1_summary = run_phase1_etl(PACK_DIR, sliced_input, phase1_xlsx)
    assert p1_summary.status == "COMPLETED"
    assert p1_summary.total_rows_read == 20
    assert p1_summary.unique_count > 0

    # 3. Phase 2 Wave 1 (real Gemini 3.5 Flash-Lite, stops after wave 1 of 10 posts)
    phase2_xlsx = tmp_path / "phase2_final.xlsx"
    p2_db = tmp_path / "phase2.state.db"
    with pytest.raises(InterruptedError):
        run_phase2_classify(
            PACK_DIR,
            phase1_xlsx,
            phase2_xlsx,
            state_db_path=p2_db,
            env_file=ENV_FILE,
            batch_size=10,
            wave_batches=1,
            classify_all=True,
            stop_after_wave=1,
        )

    conn = sqlite3.connect(str(p2_db))
    cached_after_wave1 = conn.execute(
        "SELECT COUNT(*) FROM classification_cache"
    ).fetchone()[0]
    conn.close()
    assert cached_after_wave1 > 0

    # 4. Resume via CLI + real Gemini for remaining wave + Mock SOV Stage 2
    monkeypatch.setattr(
        bootstrap,
        "create_theme_consolidator",
        lambda *a, **kw: _RealisticMockSovConsolidator(),
    )
    capsys.readouterr()  # clear earlier output
    exit_code = cli.main(
        [
            "phase2",
            "--pack",
            str(PACK_DIR),
            "--input",
            str(phase1_xlsx),
            "--output",
            str(phase2_xlsx),
            "--state-db",
            str(p2_db),
            "--env-file",
            str(ENV_FILE),
            "--batch-size",
            "10",
            "--wave-batches",
            "1",
            "--consolidate-themes",
        ]
    )
    assert exit_code == 0

    cli_stdout = capsys.readouterr().out
    p2_summary = json.loads(cli_stdout)
    assert p2_summary["status"] == "COMPLETED"
    assert p2_summary["cache_hits"] == cached_after_wave1
    assert p2_summary["llm_classified"] == p1_summary.unique_count - cached_after_wave1
    assert p2_summary["validation_issue_count"] == 0

    # 5. Validate final unified workbook sheets and schema
    wb = openpyxl.load_workbook(phase2_xlsx, read_only=True, data_only=True)
    try:
        assert wb.sheetnames == ["Unique Posts", "QA Review", "Theme Summary"]
        u_rows = list(wb["Unique Posts"].iter_rows(values_only=True))
        hdr = list(u_rows[0])
        assert len(u_rows) == p1_summary.unique_count + 1
        assert "Consolidated Theme" in hdr
        assert "Theme Summary" in wb.sheetnames
        sum_rows = list(wb["Theme Summary"].iter_rows(values_only=True))
        if p2_summary["ms_related_count"] > 0:
            assert p2_summary["consolidated_theme_count"] > 0
            assert len(sum_rows) > 1
    finally:
        wb.close()

    default_out = ROOT / "Data" / "output" / "live_pipeline_with_mock_sov.xlsx"
    copy_target = os.environ.get("LIVE_EXPORT_COPY_PATH") or str(default_out)
    target_path = Path(copy_target)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(phase2_xlsx, target_path)
