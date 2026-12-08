import csv
from pathlib import Path
import re

import openpyxl
import pytest
import yaml

from socialpipe_adapters.sinks.csv import CsvClassifiedSink
from socialpipe_adapters.sinks.xlsx_workbook import (
    EXCEL_MAX_CELL_CHARS,
    ClassifiedXlsxSink,
)
from socialpipe_core.registry import create_classified_sink
from socialpipe_core.stages.postprocess import (
    PHASE2_QA_COLUMNS,
    TopicCatalog,
    build_classified_export,
)
from socialpipe_ports.models import Post
from socialpipe_ports.sink import CellLengthExceededError

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "packs" / "ms-ocrevus"


def _sample_posts() -> list[Post]:
    p1 = Post(
        source_row=2,
        post_id="101",
        raw_text="Ocrevus infusion went smoothly today",
        clean_text="Ocrevus infusion went smoothly today 👍",
        raw_row={},
        group_id=1,
        repeated_count=2,
        created_time="2025-02-10",
        year_month="2025-02",
        country_code="US",
        pre_drugs=["Ocrevus"],
        send_to_llm=True,
        is_ms_related=True,
        speaker_voice="Patient",
        primary_topic="Administration & Treatment Experience",
        sentiment="Positive",
        entity_bucket="Ocrevus Only",
        confidence=0.92,
        reason="Patient shares positive infusion experience.",
        qa_status="approved",
        needs_review=False,
    )
    p2 = Post(
        source_row=3,
        post_id="102",
        raw_text="Ambiguous MS post",
        clean_text="Ambiguous MS post",
        raw_row={},
        group_id=2,
        repeated_count=1,
        send_to_llm=True,
        is_ms_related=True,
        speaker_voice="Unknown",
        primary_topic="Safety, Side Effects & Tolerability",
        sentiment="Neutral",
        entity_bucket="General MS (No Drug)",
        confidence=0.45,
        reason="Low confidence signal.",
        qa_status="needs_review",
        needs_review=True,
        validation_issues=["low confidence"],
    )
    p3 = Post(
        source_row=4,
        post_id="103",
        raw_text="Statins are poison.",
        clean_text="Statins are poison.",
        raw_row={},
        group_id=3,
        repeated_count=1,
        send_to_llm=False,
        is_ms_related=False,
        entity_bucket="Noise",
        noise_reason="no_drug_no_ms_no_hint",
        qa_status="auto_noise",
        needs_review=False,
    )
    return [p1, p2, p3]


def test_build_classified_export_aligns_fieldmap_and_sov_modelling_topics() -> None:
    catalog = TopicCatalog.from_yaml(PACK_DIR / "taxonomy.yaml")
    fieldmap = yaml.safe_load((PACK_DIR / "fieldmap.yaml").read_text(encoding="utf-8"))
    unique_cols = list(fieldmap["unique_posts_columns"])

    cols, rows, qa_rows = build_classified_export(
        _sample_posts(),
        catalog=catalog,
        columns=unique_cols,
        include_qa_columns=True,
    )

    assert cols[: len(unique_cols)] == unique_cols
    assert cols[len(unique_cols) :] == list(PHASE2_QA_COLUMNS)
    assert len(rows) == 3
    assert len(qa_rows) == 1
    assert qa_rows[0]["Post ID"] == "102"

    # sov-modelling expects '<id>. <name>' on MS posts and 'Non-MS / Noise' on non-MS
    assert rows[0]["topics"] == "3. Administration & Treatment Experience"
    assert re.match(r"^\s*(\d+)\.", rows[0]["topics"])
    assert rows[1]["topics"] == "2. Safety, Side Effects & Tolerability"
    assert rows[2]["topics"] == "Non-MS / Noise"
    assert rows[2]["justification"] == "no_drug_no_ms_no_hint"


def test_classified_xlsx_sink_writes_sheets_atomically(tmp_path: Path) -> None:
    catalog = TopicCatalog.from_yaml(PACK_DIR / "taxonomy.yaml")
    cols, rows, qa_rows = build_classified_export(_sample_posts(), catalog=catalog)

    out_xlsx = tmp_path / "step1_classified.xlsx"
    sink = create_classified_sink(out_xlsx)
    assert isinstance(sink, ClassifiedXlsxSink)

    written = sink.write_classified(cols, rows, qa_rows=qa_rows)
    assert Path(written) == out_xlsx
    assert out_xlsx.is_file()
    assert not out_xlsx.with_suffix(".tmp.xlsx").exists()

    wb = openpyxl.load_workbook(out_xlsx, read_only=True, data_only=True)
    try:
        assert wb.sheetnames == ["Unique Posts", "QA Review"]
        main_rows = list(wb["Unique Posts"].iter_rows(values_only=True))
        review_rows = list(wb["QA Review"].iter_rows(values_only=True))
        assert list(main_rows[0]) == cols
        assert len(main_rows) == 4  # 1 header + 3 posts
        assert len(review_rows) == 2  # 1 header + 1 flagged row
        topic_idx = cols.index("topics")
        assert main_rows[1][topic_idx] == "3. Administration & Treatment Experience"
        assert main_rows[3][topic_idx] == "Non-MS / Noise"
    finally:
        wb.close()


def test_classified_xlsx_sink_enforces_excel_cell_limit_and_cleans_tmp(
    tmp_path: Path,
) -> None:
    out_xlsx = tmp_path / "overflow.xlsx"
    sink = ClassifiedXlsxSink(out_xlsx, fail_on_cell_overflow=True)
    with pytest.raises(CellLengthExceededError):
        sink.write_classified(
            ["Post ID", "Message"],
            [{"Post ID": "1", "Message": "x" * (EXCEL_MAX_CELL_CHARS + 1)}],
        )
    assert not out_xlsx.exists()
    assert not out_xlsx.with_suffix(".tmp.xlsx").exists()


def test_csv_classified_sink_writes_utf8_and_qa_csv(tmp_path: Path) -> None:
    catalog = TopicCatalog.from_yaml(PACK_DIR / "taxonomy.yaml")
    cols, rows, qa_rows = build_classified_export(_sample_posts(), catalog=catalog)

    out_csv = tmp_path / "classified.csv"
    qa_csv = tmp_path / "classified_qa.csv"
    sink = create_classified_sink(out_csv, qa_output_path=qa_csv)
    assert isinstance(sink, CsvClassifiedSink)

    written = sink.write_classified(cols, rows, qa_rows=qa_rows)
    assert Path(written) == out_csv
    assert out_csv.is_file()
    assert qa_csv.is_file()
    assert not out_csv.with_suffix(".tmp.csv").exists()

    with out_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        loaded = list(csv.DictReader(fh))
    assert len(loaded) == 3
    assert "👍" in loaded[0]["Message"]
    assert loaded[0]["topics"] == "3. Administration & Treatment Experience"

    with qa_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        qa_loaded = list(csv.DictReader(fh))
    assert len(qa_loaded) == 1
    assert qa_loaded[0]["Post ID"] == "102"
