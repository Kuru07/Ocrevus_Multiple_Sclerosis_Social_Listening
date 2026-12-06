"""Unit tests for Stage 2: CSV/XLSX ingestion and configurable column mapping."""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[2]
for pkg in ("packages/ports", "packages/core", "packages/adapters"):
    sys.path.insert(0, str(ROOT / pkg))

from socialpipe_adapters.sources.csv import CsvSourceConnector
from socialpipe_adapters.sources.xlsx import XlsxSourceConnector
from socialpipe_core.config.loader import load_pack_from_dir
from socialpipe_core.stages.field_mapper import FieldMapper
from socialpipe_ports.source import SourceValidationError


class TestStage2IngestionAndMapping(unittest.TestCase):
    def setUp(self) -> None:
        self.pack = load_pack_from_dir(ROOT / "packs" / "ms-ocrevus")
        self.mapper = FieldMapper(self.pack.fieldmap)

    def test_csv_streaming_and_fallback_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "test.csv"
            headers = ["Post ID", "Post Id", "Title", "Message", "Syndicated text", "CreatedTime"]
            rows = [
                ["101", "999", "", "Ocrevus infusion today", "", "2026-04-01 10:00:00"],
                ["102", "888", "Fallback Title Text", "   ", "", "2026-05-15 12:30:00"],
                ["103", "777", "", "", "Syndicated MS post", "2026-06-01 08:00:00"],
            ]
            with csv_path.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(headers)
                writer.writerows(rows)

            src = CsvSourceConnector(csv_path)
            self.mapper.validate_headers(src.get_headers())
            batches = list(src.iter_batches(batch_size=2))
            self.assertEqual(len(batches), 2)
            self.assertEqual(batches[0][0], 1)
            self.assertEqual(len(batches[0][1]), 2)
            self.assertEqual(batches[1][0], 2)
            self.assertEqual(len(batches[1][1]), 1)

            p1 = self.mapper.map_record(batches[0][1][0])
            p2 = self.mapper.map_record(batches[0][1][1])
            p3 = self.mapper.map_record(batches[1][1][0])

            # Must use "Post ID" (101), not "Post Id" (999)
            self.assertEqual(p1.post_id, "101")
            self.assertEqual(p1.raw_text, "Ocrevus infusion today")
            self.assertEqual(p1.year_month, "2026-04")
            self.assertEqual(p2.raw_text, "Fallback Title Text")
            self.assertEqual(p2.year_month, "2026-05")
            self.assertEqual(p3.raw_text, "Syndicated MS post")
            self.assertEqual(p3.year_month, "2026-06")

    def test_xlsx_streaming_and_case_sensitive_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            xlsx_path = Path(tmp) / "test.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Master Data"
            # Missing "Post ID" (only has "Post Id" with lowercase d!)
            ws.append(["Post Id", "Message", "CreatedTime"])
            ws.append(["101", "Ocrevus test", "2026-04-01 10:00:00"])
            wb.save(xlsx_path)
            wb.close()

            src = XlsxSourceConnector(xlsx_path, sheet_name="Master Data")
            with self.assertRaises(SourceValidationError):
                self.mapper.validate_headers(src.get_headers())

            # Now test valid XLSX
            wb2 = openpyxl.Workbook()
            ws2 = wb2.active
            ws2.title = "Master Data"
            ws2.append(["Post ID", "Message", "CreatedTime", "CountryCode"])
            ws2.append(["201", "MS awareness", "2026-04-10 09:00:00", "US"])
            ws2.append(["202", "Kesimpta update", "2026-04-11 09:00:00", "US"])
            wb2.save(xlsx_path)
            wb2.close()

            src2 = XlsxSourceConnector(xlsx_path, sheet_name="Master Data")
            self.mapper.validate_headers(src2.get_headers())
            batches = list(src2.iter_batches(batch_size=10))
            self.assertEqual(len(batches), 1)
            posts = [self.mapper.map_record(r) for r in batches[0][1]]
            self.assertEqual(posts[0].post_id, "201")
            self.assertEqual(posts[1].country_code, "US")


if __name__ == "__main__":
    unittest.main()
