"""End-to-end Phase 2 pipeline tests (CSV/XLSX -> clean -> pretag -> classify -> validate -> postprocess -> QA -> export)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import re
import threading

import openpyxl
import pytest

from socialpipe_adapters.sources.csv import CsvSourceConnector
from socialpipe_adapters.sources.xlsx import XlsxSourceConnector
from socialpipe_core.builtin.clean_steps import build_clean_steps
from socialpipe_core.builtin.dictionary_tagger import (
    DictionaryRuleTagger,
    RuleSentimentScorer,
)
from socialpipe_core.builtin.jinja_prompt_provider import PromptTemplateProvider
from socialpipe_core.builtin.yaml_router import YamlRouter
from socialpipe_core.config.loader import load_pack_from_dir
from socialpipe_core.registry import create_classified_sink
from socialpipe_core.stages.classify import run_classify
from socialpipe_core.stages.clean import filter_and_clean_posts
from socialpipe_core.stages.dedup import LowercaseSha256DedupStrategy, assign_dedup_keys
from socialpipe_core.stages.field_mapper import FieldMapper
from socialpipe_core.stages.postprocess import (
    TopicCatalog,
    build_classified_export,
    run_postprocess,
)
from socialpipe_core.stages.pretag import tag_and_route_posts
from socialpipe_core.stages.qa import ThresholdConfidencePolicy, run_qa
from socialpipe_core.stages.validate import (
    AllowedValuesRule,
    MsRelevanceRule,
    run_validate,
)
from socialpipe_ports.models import Post

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "packs" / "ms-ocrevus"
SAMPLE_XLSX = ROOT / "Data" / "Sample_data_2000_MS_classified.xlsx"


def _extract_prompt_posts(prompt: str) -> list[dict]:
    """Parse the JSON array injected into classify.md by PromptTemplateProvider."""
    marker = "Classify EACH post independently using all instructions above."
    idx = prompt.rfind(marker)
    assert idx != -1, "Prompt is missing posts payload marker"
    return json.loads(prompt[idx + len(marker) :].strip())


class FakeBatchLLMClient:
    """Deterministic offline LLMClient implementing parallel batching and retry testing."""

    recommended_workers = 2

    def __init__(self, drop_once_id: str | None = None) -> None:
        self._drop_once_id = drop_once_id
        self._lock = threading.Lock()
        self._dropped = False
        self.calls = 0

    def generate(self, prompt: str) -> str:
        items = _extract_prompt_posts(prompt)
        with self._lock:
            self.calls += 1
        out: dict[str, dict] = {}
        for item in items:
            pid = str(item["id"])
            text = str(item["text"])
            with self._lock:
                if self._drop_once_id == pid and not self._dropped:
                    self._dropped = True
                    continue

            lower = text.lower()
            if "ppm" in lower and "syndications" in lower:
                out[pid] = {
                    "is_ms_related": False,
                    "speaker_voice": "",
                    "primary_topic": None,
                    "sentiment": "",
                    "confidence": None,
                    "reason": "Not MS-related. Financial syndication PPMs.",
                }
            elif "unclear" in lower:
                out[pid] = {
                    "is_ms_related": True,
                    "speaker_voice": "Unknown",
                    "primary_topic": "Awareness & Community",
                    "sentiment": "Neutral",
                    "confidence": 0.45,
                    "reason": "Ambiguous MS reference.",
                }
            elif "tysabri" in lower and "ocrevus" in lower:
                out[pid] = {
                    "is_ms_related": True,
                    "speaker_voice": "Patient",
                    "primary_topic": "Switching & Competitor Comparison",
                    "sentiment": "Neutral",
                    "confidence": 0.91,
                    "reason": "Comparing Ocrevus and Tysabri switch.",
                }
            elif "infusion" in lower:
                out[pid] = {
                    "is_ms_related": True,
                    "speaker_voice": "Patient",
                    "primary_topic": "Administration & Treatment Experience",
                    "sentiment": "Positive",
                    "confidence": 0.94,
                    "reason": "Patient describes smooth Ocrevus infusion.",
                }
            else:
                out[pid] = {
                    "is_ms_related": True,
                    "speaker_voice": "HCP / Clinical",
                    "primary_topic": "Mechanism, R&D & Approvals",
                    "sentiment": "Neutral",
                    "confidence": 0.88,
                    "reason": "Clinical discussion of MS therapy.",
                }
        return json.dumps(out)


class TestPhase2EndToEnd:
    """Full end-to-end tests covering Phase 1 prep + Phase 2 LLM + QA + exports."""

    def test_e2e_csv_source_through_all_stages_to_xlsx_and_csv_sinks(
        self, tmp_path: Path
    ) -> None:
        pack = load_pack_from_dir(PACK_DIR)
        input_csv = tmp_path / "input.csv"
        rows = [
            {"Post ID": "1", "Message": "   ", "CreatedTime": "2025-01-01"},
            {"Post ID": "2", "Message": "Statins are poison.", "CreatedTime": "2025-01-02"},
            {
                "Post ID": "3",
                "Message": "Ocrevus infusion went super smoothly today!",
                "CreatedTime": "2025-01-03",
                "CountryCode": "US",
            },
            {
                "Post ID": "4",
                "Message": "Thinking about switching from Tysabri to Ocrevus for MS",
                "CreatedTime": "2025-01-04",
            },
            {
                "Post ID": "5",
                "Message": "Fewer real estate syndications and need for PPMs.",
                "CreatedTime": "2025-01-05",
            },
            {
                "Post ID": "6",
                "Message": "Unclear post mentioning multiple sclerosis briefly.",
                "CreatedTime": "2025-01-06",
            },
        ]
        # Force "5" through rule pretag via a weak MS term or include MS mention? Wait:
        # "PPMs" alone may not match uppercase standalone "PPMS"; include "MS" false-positive hashtag/term:
        rows[4]["Message"] = "Syndications for #MS real estate PPMs deal"

        with input_csv.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(
                fh, fieldnames=["Post ID", "Message", "CreatedTime", "CountryCode"]
            )
            writer.writeheader()
            writer.writerows(rows)

        # Stage 1-4: Ingest -> Map -> Clean -> Pretag -> Dedup
        source = CsvSourceConnector(input_csv)
        mapper = FieldMapper(pack.fieldmap)
        mapper.validate_headers(source.get_headers())
        _, raw_records = next(source.iter_batches(batch_size=50, skip_batches=0))
        mapped = [mapper.map_record(rec) for rec in raw_records]

        cleaned, empty_audit = filter_and_clean_posts(
            mapped, build_clean_steps(pack.pipeline.phase1.cleaning_steps)
        )
        assert len(empty_audit) == 1  # blank row dropped

        tagged, _ = tag_and_route_posts(
            cleaned,
            DictionaryRuleTagger(pack.dictionary),
            YamlRouter(pack.routing),
            RuleSentimentScorer(pack.dictionary.sentiment_lexicon),
        )
        assign_dedup_keys(tagged, LowercaseSha256DedupStrategy())
        for idx, p in enumerate(tagged, start=1):
            p.group_id = idx

        # Stage 5: Classify (batch_size=2 forces multiple parallel batches + retry on id "4")
        fake_llm = FakeBatchLLMClient(drop_once_id="4")
        prompt_provider = PromptTemplateProvider.from_file(
            PACK_DIR / "prompts" / "classify.md"
        )
        run_classify(tagged, prompt_provider, fake_llm, batch_size=2, max_retries=1)
        assert fake_llm.calls >= 3  # 2 initial batches + 1 retry batch for dropped id "4"

        # Stage 6-8: Validate -> Postprocess -> QA
        run_validate(
            tagged,
            [AllowedValuesRule.from_yaml(PACK_DIR / "taxonomy.yaml"), MsRelevanceRule()],
        )
        run_postprocess(tagged, config=pack.routing)
        run_qa(tagged, ThresholdConfidencePolicy(threshold=0.6))

        # Stage 9: Export XLSX & CSV
        catalog = TopicCatalog.from_yaml(PACK_DIR / "taxonomy.yaml")
        cols, export_rows, qa_rows = build_classified_export(
            tagged,
            catalog=catalog,
            columns=pack.fieldmap.unique_posts_columns,
            include_qa_columns=True,
        )

        xlsx_path = tmp_path / "phase2_out.xlsx"
        csv_path = tmp_path / "phase2_out.csv"
        qa_csv_path = tmp_path / "phase2_qa.csv"
        create_classified_sink(xlsx_path).write_classified(
            cols, export_rows, qa_rows=qa_rows
        )
        create_classified_sink(csv_path, qa_output_path=qa_csv_path).write_classified(
            cols, export_rows, qa_rows=qa_rows
        )

        # Verify XLSX sheets & sov-modelling compatible output
        wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
        try:
            assert wb.sheetnames == ["Unique Posts", "QA Review"]
            main_data = list(wb["Unique Posts"].iter_rows(values_only=True))
            qa_data = list(wb["QA Review"].iter_rows(values_only=True))
        finally:
            wb.close()

        assert len(main_data) == 6  # 1 header + 5 non-empty posts
        assert len(qa_data) == 2  # 1 header + post "6" (confidence 0.45 < 0.6)

        by_id = {row["Post ID"]: row for row in export_rows}
        assert by_id["2"]["Entity Bucket"] == "Noise"
        assert by_id["2"]["topics"] == "Non-MS / Noise"
        assert by_id["3"]["Entity Bucket"] == "Ocrevus Only"
        assert by_id["3"]["topics"] == "3. Administration & Treatment Experience"
        assert re.match(r"^\s*\d+\.", by_id["3"]["topics"])
        assert by_id["4"]["Entity Bucket"] == "Ocrevus vs. Competitor"
        assert by_id["4"]["topics"] == "4. Switching & Competitor Comparison"
        assert by_id["5"]["Entity Bucket"] == "Noise"
        assert by_id["5"]["QA_Status"] == "not_ms_related"
        assert by_id["6"]["Needs_Review"] is True
        assert by_id["6"]["QA_Status"] == "needs_review"

        with qa_csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            qa_csv_rows = list(csv.DictReader(fh))
        assert [r["Post ID"] for r in qa_csv_rows] == ["6"]

    @pytest.mark.skipif(not SAMPLE_XLSX.is_file(), reason="Sample dataset not present")
    def test_e2e_real_sample_xlsx_pipeline_with_fake_llm(self, tmp_path: Path) -> None:
        pack = load_pack_from_dir(PACK_DIR)
        source = XlsxSourceConnector(SAMPLE_XLSX, sheet_name="Sheet1")
        _, records = next(source.iter_batches(batch_size=25, skip_batches=0))

        posts = [
            Post(
                source_row=rec.row_number,
                post_id=str(rec.data.get("Post ID", "")),
                raw_text=str(rec.data.get("Message") or ""),
                raw_row=rec.data,
                group_id=(
                    int(rec.data["Group_ID"])
                    if rec.data.get("Group_ID") is not None
                    and str(rec.data["Group_ID"]).strip().isdigit()
                    else None
                ),
            )
            for rec in records
        ]

        cleaned, _ = filter_and_clean_posts(
            posts, build_clean_steps(pack.pipeline.phase1.cleaning_steps)
        )
        tagged, _ = tag_and_route_posts(
            cleaned,
            DictionaryRuleTagger(pack.dictionary),
            YamlRouter(pack.routing),
            RuleSentimentScorer(pack.dictionary.sentiment_lexicon),
        )
        assign_dedup_keys(tagged, LowercaseSha256DedupStrategy())

        run_classify(
            tagged,
            PromptTemplateProvider.from_file(PACK_DIR / "prompts" / "classify.md"),
            FakeBatchLLMClient(),
            batch_size=10,
        )
        run_validate(
            tagged,
            [AllowedValuesRule.from_yaml(PACK_DIR / "taxonomy.yaml"), MsRelevanceRule()],
        )
        run_postprocess(tagged, config=pack.routing)
        run_qa(tagged, ThresholdConfidencePolicy(threshold=0.6))

        assert all(not p.validation_issues for p in tagged)

        catalog = TopicCatalog.from_yaml(PACK_DIR / "taxonomy.yaml")
        cols, export_rows, qa_rows = build_classified_export(
            tagged,
            catalog=catalog,
            columns=pack.fieldmap.unique_posts_columns,
        )
        out_xlsx = tmp_path / "sample_e2e_out.xlsx"
        create_classified_sink(out_xlsx).write_classified(
            cols, export_rows, qa_rows=qa_rows
        )
        assert out_xlsx.is_file()
