"""End-to-end and performance tests for Phase 1 ETL pipeline."""

from __future__ import annotations

import csv
import json
import sys
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[2]
for pkg in ("packages/ports", "packages/core", "packages/adapters"):
    sys.path.insert(0, str(ROOT / pkg))

from socialpipe_adapters.sinks.xlsx_workbook import XlsxWorkbookSink
from socialpipe_core.bootstrap import run_phase1_etl
from socialpipe_ports.sink import CellLengthExceededError

EXPECTED_UNIQUE_COLUMNS = [
    "Group_ID",
    "Repeated_Count",
    "Post ID",
    "SenderUserId",
    "SenderScreenName",
    "SenderProfileLink",
    "Sender Followers Count",
    "SenderInfluencerScore",
    "SenderAge",
    "SenderGender",
    "Message",
    "CreatedTime",
    "CountryCode",
    "Sentiment",
    "Entity Bucket",
    "Drug Mentions",
    "Year-Month",
    "Speaker_Voice",
    "Ocrevus_Sentiment",
    "Competitor_Sentiment",
    "MS_Sentiment",
    "topics",
    "theme",
    "justification",
]


def _sample_rows() -> tuple[list[str], list[list[str]]]:
    headers = [
        "Post ID",
        "UniversalMessageId",
        "SenderUserId",
        "SenderScreenName",
        "SenderProfileLink",
        "Sender Followers Count",
        "SenderInfluencerScore",
        "SenderAge",
        "SenderGender",
        "Title",
        "Message",
        "CreatedTime",
        "CountryCode",
        "Sentiment",
    ]
    rows = [
        ["101", "U101", "u1", "alice", "https://x.com/alice", "100", "5", "30", "F", "", "RT @bot: Ocrevus is working well 💪 #MSWarrior https://t.co/1", "2026-04-01 10:00:00", "US", "POSITIVE"],
        ["102", "U102", "u2", "bob", "https://x.com/bob", "200", "6", "40", "M", "", "Multiple sclerosis awareness matters", "2026-04-02 11:00:00", "US", "NEUTRAL"],
        ["103", "U103", "u3", "carol", "https://x.com/carol", "50", "2", "25", "F", "", "   ", "2026-04-03 12:00:00", "US", "NEUTRAL"],  # empty
        ["104", "U104", "u4", "dave", "https://x.com/dave", "80", "3", "35", "M", "", "Joining my MS Teams meeting now", "2026-04-04 13:00:00", "US", "NEUTRAL"],  # noise
        ["105", "U105", "u5", "eve", "https://x.com/eve", "90", "4", "28", "F", "", "Ocrevus is working well 💪 #MSWarrior", "2026-04-05 14:00:00", "US", "POSITIVE"],  # dup of 101
        ["106", "U106", "u6", "frank", "https://x.com/frank", "120", "7", "50", "M", "", "multiple sclerosis awareness matters", "2026-04-06 15:00:00", "US", "NEUTRAL"],  # dup of 102
        ["107", "U107", "u7", "grace", "https://x.com/grace", "300", "8", "33", "F", "", "Started my 6-month infusion today", "2026-05-01 09:00:00", "US", "POSITIVE"],  # hint -> keep
    ]
    return headers, rows


class TestPhase1EndToEnd(unittest.TestCase):
    def test_e2e_csv_and_xlsx_three_sheet_output(self) -> None:
        headers, rows = _sample_rows()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_in = tmp_dir / "raw.csv"
            out_xlsx = tmp_dir / "out.xlsx"
            with csv_in.open("w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(headers)
                w.writerows(rows)

            summary = run_phase1_etl(
                pack_dir=ROOT / "packs" / "ms-ocrevus",
                input_path=csv_in,
                output_path=out_xlsx,
                batch_size=2,
            )
            self.assertEqual(summary.status, "COMPLETED")
            self.assertEqual(summary.total_rows_read, 7)
            self.assertEqual(summary.filtered_empty_count, 1)
            self.assertEqual(summary.filtered_noise_count, 1)
            # Noise post (104) is ALSO retained in Unique Posts with Entity Bucket = Noise
            self.assertEqual(summary.unique_count, 4)
            self.assertEqual(summary.duplicate_count, 2)

            wb = openpyxl.load_workbook(out_xlsx, read_only=True, data_only=True)
            try:
                self.assertEqual(
                    wb.sheetnames, ["Raw Main", "Duplicate Posts", "Unique Posts", "Noise Posts"]
                )

                raw_rows = list(wb["Raw Main"].iter_rows(values_only=True))
                self.assertEqual(len(raw_rows), 8)  # header + 7 original rows
                self.assertEqual(list(raw_rows[0]), headers)

                dup_rows = list(wb["Duplicate Posts"].iter_rows(values_only=True))
                self.assertEqual(len(dup_rows), 3)  # header + 2 dups
                self.assertEqual((dup_rows[1][0], dup_rows[1][1]), (1, "105"))
                self.assertEqual((dup_rows[2][0], dup_rows[2][1]), (2, "106"))

                uniq_rows = list(wb["Unique Posts"].iter_rows(values_only=True))
                self.assertEqual(list(uniq_rows[0]), EXPECTED_UNIQUE_COLUMNS)
                self.assertEqual(len(uniq_rows), 5)  # header + 4 unique (incl. noise 104)

                # Pad trailing None cells omitted by openpyxl read_only=True
                row1 = list(uniq_rows[1]) + [None] * (24 - len(uniq_rows[1]))
                row2 = list(uniq_rows[2]) + [None] * (24 - len(uniq_rows[2]))
                row3 = list(uniq_rows[3]) + [None] * (24 - len(uniq_rows[3]))
                row4 = list(uniq_rows[4]) + [None] * (24 - len(uniq_rows[4]))

                # Row 1 (101): Ocrevus Only, Positive, Drug Mentions = Ocrevus
                self.assertEqual((row1[0], row1[1], row1[2]), (1, 2, "101"))
                self.assertEqual(row1[10], "Ocrevus is working well 💪 #MSWarrior")
                self.assertEqual(row1[13], "Positive")
                self.assertEqual(row1[14], "Ocrevus Only")
                self.assertEqual(row1[15], "Ocrevus")
                self.assertEqual(row1[16], "2026-04")
                # LLM-only fields must remain blank (None), including MS_Sentiment (idx 20)
                for col_idx in (17, 18, 19, 20, 21, 22, 23):
                    self.assertIsNone(row1[col_idx])

                # Row 2 (102): General MS (No Drug), Neutral, Drug Mentions = None
                self.assertEqual((row2[0], row2[1], row2[2]), (2, 2, "102"))
                self.assertEqual(row2[13], "Neutral")
                self.assertEqual(row2[14], "General MS (No Drug)")
                self.assertIsNone(row2[15])

                # Row 3 (104): Noise retained in Unique Posts with Entity Bucket = Noise
                self.assertEqual((row3[0], row3[1], row3[2]), (3, 1, "104"))
                self.assertEqual(row3[14], "Noise")

                # Row 4 (107): Context hint
                self.assertEqual((row4[0], row4[1], row4[2]), (4, 1, "107"))

                # Noise Posts sheet
                noise_rows = list(wb["Noise Posts"].iter_rows(values_only=True))
                self.assertEqual(len(noise_rows), 2)  # header + 1 noise post (104)
                self.assertEqual(noise_rows[1][0], 3)  # Group_ID == 3
                self.assertEqual(noise_rows[1][2], "104")  # Post ID
                self.assertEqual(noise_rows[1][10], "excluded_domain_phrase_only")  # noise_reason
            finally:
                wb.close()

            # Verify audit log
            audit_lines = (tmp_dir / "out.audit.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(audit_lines), 2)
            a0 = json.loads(audit_lines[0])
            a1 = json.loads(audit_lines[1])
            self.assertEqual(a0["filter_stage"], "empty_message")
            self.assertEqual(a1["filter_stage"], "irrelevant_noise")

    def test_e2e_xlsx_interrupt_and_resume(self) -> None:
        headers, rows = _sample_rows()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            xlsx_in = tmp_dir / "raw.xlsx"
            wb_in = openpyxl.Workbook()
            ws_in = wb_in.active
            ws_in.title = "Master Data"
            ws_in.append(headers)
            for r in rows:
                ws_in.append(r)
            wb_in.save(xlsx_in)
            wb_in.close()

            out_xlsx = tmp_dir / "resumed.xlsx"
            db_path = tmp_dir / "state.db"

            with self.assertRaises(InterruptedError):
                run_phase1_etl(
                    pack_dir=ROOT / "packs" / "ms-ocrevus",
                    input_path=xlsx_in,
                    output_path=out_xlsx,
                    state_db_path=db_path,
                    run_id="resume-e2e",
                    batch_size=2,
                    stop_after_batch=1,
                )

            summary = run_phase1_etl(
                pack_dir=ROOT / "packs" / "ms-ocrevus",
                input_path=xlsx_in,
                output_path=out_xlsx,
                state_db_path=db_path,
                run_id="resume-e2e",
                resume=True,
                batch_size=2,
            )
            self.assertEqual(summary.status, "COMPLETED")
            self.assertEqual(summary.unique_count, 4)
            self.assertEqual(summary.duplicate_count, 2)

    def test_cell_length_limit_raises_never_silently_truncates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sink = XlsxWorkbookSink(
                output_path=Path(tmp) / "overflow.xlsx",
                duplicate_columns=["Group_ID", "Message"],
                unique_columns=["Group_ID", "Message"],
            )
            oversized = "A" * 32768
            with self.assertRaises(CellLengthExceededError):
                sink.write_workbook(
                    raw_headers=["Message"],
                    raw_rows=[{"Message": oversized}],
                    duplicate_rows=[],
                    unique_rows=[],
                )

    def test_large_synthetic_streaming_memory_bounded(self) -> None:
        headers, _ = _sample_rows()
        num_rows = 12000
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_in = tmp_dir / "large.csv"
            out_xlsx = tmp_dir / "large_out.xlsx"
            with csv_in.open("w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(headers)
                for i in range(num_rows):
                    # 2,000 unique Ocrevus/MS messages repeated 6x each -> 10k dups
                    msg = f"Ocrevus patient experience #{i % 2000} #MS"
                    w.writerow([str(i + 1), f"U{i+1}", f"u{i}", "user", "https://x.com/u", "10", "1", "30", "F", "", msg, "2026-04-01 10:00:00", "US", "NEUTRAL"])

            tracemalloc.start()
            t0 = time.perf_counter()
            summary = run_phase1_etl(
                pack_dir=ROOT / "packs" / "ms-ocrevus",
                input_path=csv_in,
                output_path=out_xlsx,
                batch_size=1500,
            )
            elapsed = time.perf_counter() - t0
            _, peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            self.assertEqual(summary.total_rows_read, num_rows)
            self.assertEqual(summary.unique_count, 2000)
            self.assertEqual(summary.duplicate_count, 10000)
            # Peak Python heap should stay well below 100 MB
            self.assertLess(peak_bytes, 100 * 1024 * 1024)
            print(f"\n[Perf] 12,000 rows processed in {elapsed:.2f}s, peak Python RAM: {peak_bytes / (1024*1024):.2f} MB")


if __name__ == "__main__":
    unittest.main()
