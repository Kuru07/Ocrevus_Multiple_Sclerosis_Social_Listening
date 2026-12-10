"""Unit tests for 3-sentiment parsing, SQLite classification cache, Phase2Orchestrator, and SOV bridge."""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl
import pytest

from socialpipe_adapters.sinks.xlsx_workbook import ClassifiedXlsxSink
from socialpipe_adapters.state.sqlite import SqliteStateStore
from socialpipe_adapters.themes.sov_modelling import (
    SovModellingConsolidator,
    parse_sov_workbook,
)
from socialpipe_core.builtin.jinja_prompt_provider import PromptTemplateProvider
from socialpipe_core.config.loader import load_pack_from_dir
from socialpipe_core.orchestrator import (
    Phase2Orchestrator,
    compute_cache_key,
    compute_prompt_hash,
)
from socialpipe_core.stages.classify import apply_llm_result, run_classify
from socialpipe_core.stages.postprocess import (
    TopicCatalog,
    build_classified_export,
    post_to_classified_row,
)
from socialpipe_core.stages.qa import ThresholdConfidencePolicy, run_qa
from socialpipe_core.stages.validate import (
    AllowedValuesRule,
    MsRelevanceRule,
    run_validate,
)
from socialpipe_ports.models import (
    CachedClassification,
    Post,
    ThemeConsolidationResult,
)

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "packs" / "ms-ocrevus"


def _extract_posts(prompt: str) -> list[dict]:
    marker = "Posts:\n"
    if marker in prompt:
        return json.loads(prompt.split(marker, 1)[1].strip())
    return json.loads(prompt.split("<<END>>")[0].splitlines()[-1])


class _FakeThreeSentimentLLM:
    recommended_workers = 1

    def __init__(self, drop_id: str | None = None) -> None:
        self.seen_ids: list[str] = []
        self.calls = 0
        self.drop_id = drop_id

    def generate(self, prompt: str) -> str:
        self.calls += 1
        items = _extract_posts(prompt)
        out: dict[str, dict] = {}
        for item in items:
            pid = str(item["id"])
            self.seen_ids.append(pid)
            if self.drop_id == pid:
                continue
            out[pid] = {
                "speaker_voice": "Patient",
                "primary_topic": "Switching & Competitor Comparison",
                "ocrevus_sentiment": "Positive",
                "competitor_sentiment": "Negative",
                "ms_sentiment": "Neutral",
                "drugs_mentioned": ["Ocrevus", "Tysabri"],
                "confidence": 0.91,
                "reason": "Evidence: 'switched'. Primary topic: Switching & Competitor Comparison.",
                "theme": "Switching for tolerability",
            }
        return json.dumps(out)


class TestEntitySentimentsAndPostprocess:
    def test_apply_llm_result_captures_three_sentiments_and_clears_on_not_ms(self) -> None:
        post = Post(
            source_row=2,
            post_id="p1",
            raw_text="Switched from Tysabri to Ocrevus",
            raw_row={},
            send_to_llm=True,
        )
        apply_llm_result(
            post,
            {
                "speaker_voice": "Patient",
                "primary_topic": "Switching & Competitor Comparison",
                "ocrevus_sentiment": "Positive",
                "competitor_sentiment": "Negative",
                "ms_sentiment": "Neutral",
                "drugs_mentioned": ["Ocrevus", "Tysabri"],
                "confidence": 0.92,
                "reason": "Evidence: 'Switched'.",
                "theme": "Switch due to side effects",
            },
        )
        assert post.is_ms_related is True
        assert post.entity_sentiments == {
            "ocrevus_sentiment": "Positive",
            "competitor_sentiment": "Negative",
            "ms_sentiment": "Neutral",
        }
        assert post.sentiment == "Neutral"
        assert post.drugs_mentioned == ["Ocrevus", "Tysabri"]
        assert post.theme == "Switch due to side effects"

        apply_llm_result(
            post,
            {
                "speaker_voice": "",
                "primary_topic": "",
                "ocrevus_sentiment": "Positive",
                "confidence": None,
                "reason": "Not MS-related. Financial post.",
            },
        )
        assert post.is_ms_related is False
        assert post.entity_sentiments == {}
        assert post.sentiment == ""

    def test_apply_llm_result_maps_plain_sentiment_to_default_domain_sentiment_key(
        self,
    ) -> None:
        post = Post(
            source_row=2,
            post_id="7857",
            raw_text="Among patients with multiple sclerosis treated long-term with ocrelizumab...",
            raw_row={},
            send_to_llm=True,
        )
        apply_llm_result(
            post,
            {
                "speaker_voice": "Unknown",
                "primary_topic": "Safety, Side Effects & Tolerability",
                "sentiment": "Negative",
                "ocrevus_sentiment": "Negative",
                "competitor_sentiment": "Not Mentioned",
                "confidence": 1.0,
                "reason": "Evidence: 'interstitial lung disease developed'.",
            },
            default_sentiment_key="ms_sentiment",
        )
        assert post.is_relevant is True
        assert post.sentiment == "Negative"
        assert post.entity_sentiments == {
            "ocrevus_sentiment": "Negative",
            "competitor_sentiment": "Not Mentioned",
            "ms_sentiment": "Negative",
        }

        allowed = AllowedValuesRule.from_yaml(
            PACK_DIR / "taxonomy.yaml", PACK_DIR / "dictionary.yaml"
        )
        assert allowed.check(post) == []

        row = post_to_classified_row(
            post,
            catalog=TopicCatalog.from_yaml(PACK_DIR / "taxonomy.yaml"),
            extra_columns=(
                "Ocrevus_Sentiment",
                "Competitor_Sentiment",
                "MS_Sentiment",
            ),
        )
        assert row["Sentiment"] == "Negative"
        assert row["Ocrevus_Sentiment"] == "Negative"
        assert row["Competitor_Sentiment"] == "Not Mentioned"
        assert row["MS_Sentiment"] == "Negative"

        # Generic second domain check
        generic_post = Post(
            source_row=3,
            post_id="99",
            raw_text="OxyContin risk",
            raw_row={},
            send_to_llm=True,
        )
        apply_llm_result(
            generic_post,
            {
                "speaker_voice": "Patient",
                "primary_topic": "Safety",
                "sentiment": "Negative",
                "oxycontin_sentiment": "Negative",
                "competitor_sentiment": "Not Mentioned",
                "confidence": 0.9,
                "reason": "Evidence: 'risk'.",
            },
            default_sentiment_key="opioid_sentiment",
        )
        assert generic_post.entity_sentiments["opioid_sentiment"] == "Negative"

    def test_run_classify_classify_all_sends_rule_noise_posts(self) -> None:
        posts = [
            Post(
                source_row=2,
                post_id="1",
                raw_text="Noise phrase",
                clean_text="Noise phrase",
                raw_row={},
                send_to_llm=False,
                noise_reason="no_drug_no_ms_no_hint",
            ),
            Post(
                source_row=3,
                post_id="2",
                raw_text="Ocrevus post",
                clean_text="Ocrevus post",
                raw_row={},
                send_to_llm=True,
            ),
        ]
        provider = PromptTemplateProvider("Classify Posts:\n<<POSTS_JSON>>")
        llm = _FakeThreeSentimentLLM()

        run_classify(posts, provider, llm, batch_size=20, classify_all=True)

        assert sorted(llm.seen_ids) == ["1", "2"]
        # Preserve original Phase 1 deterministic prediction flags for analysis
        assert posts[0].send_to_llm is False
        assert posts[0].noise_reason == "no_drug_no_ms_no_hint"
        assert posts[0].is_ms_related is True

    def test_validate_and_qa_check_entity_sentiments_and_classify_all(self) -> None:
        p_invalid = Post(
            source_row=2,
            post_id="10",
            raw_text="text",
            raw_row={},
            send_to_llm=False,  # sent via classify_all=True
            is_relevant=True,
            speaker_voice="Patient",
            primary_topic="Efficacy & Clinical Outcomes",
            entity_sentiments={"ocrevus_sentiment": "BogusValue"},
            sentiment="Positive",
            confidence=0.5,
            reason="Evidence: 'text'.",
        )
        p_not_ms = Post(
            source_row=3,
            post_id="11",
            raw_text="off topic",
            raw_row={},
            send_to_llm=False,
            is_relevant=False,
            entity_sentiments={"ms_sentiment": "Neutral"},
            reason="Not MS-related. Financial.",
        )
        rules = [AllowedValuesRule.from_yaml(PACK_DIR / "taxonomy.yaml"), MsRelevanceRule()]
        run_validate([p_invalid, p_not_ms], rules)
        run_qa([p_invalid, p_not_ms], ThresholdConfidencePolicy(0.6))

        assert "invalid ocrevus_sentiment: BogusValue" in p_invalid.validation_issues
        assert p_invalid.needs_review is True
        assert p_invalid.qa_status == "needs_review"
        assert "Non-relevant post must have blank entity_sentiments" in p_not_ms.validation_issues
        assert p_not_ms.qa_status == "not_relevant"

    def test_post_to_classified_row_no_sentiment_fallback_and_separate_themes(self) -> None:
        catalog = TopicCatalog.from_yaml(PACK_DIR / "taxonomy.yaml")
        p_single = Post(
            source_row=2,
            post_id="1",
            raw_text="Ocrevus worked well",
            raw_row={},
            entity_bucket="Ocrevus Only",
            is_relevant=True,
            primary_topic="Efficacy & Clinical Outcomes",
            sentiment="Positive",
            theme="Post-level theme",
            consolidated_theme="Cluster Consolidated Theme",
            theme_justification="Cluster description",
            reason="LLM justification",
            send_to_llm=False,
            noise_reason="rule_check",
        )
        row = post_to_classified_row(p_single, catalog=catalog)
        # Strictly NO fallback derivation from Entity Bucket + sentiment
        assert row["Brand_Sentiment"] is None
        assert row["Competitor_Sentiment"] is None
        assert row["Domain_Sentiment"] is None
        assert row["Sentiment"] == "Positive"
        assert row["theme"] == "Post-level theme"
        assert row["Consolidated Theme"] == "Cluster Consolidated Theme"
        assert row["Theme Description"] == "Cluster description"
        assert row["justification"] == "LLM justification"
        assert row["Rule_Send_To_LLM"] is False
        assert row["Rule_Noise_Reason"] == "rule_check"

        cols, rows, _ = build_classified_export(
            [p_single], catalog=catalog, include_analysis_columns=True
        )
        assert "Consolidated Theme" in cols
        assert rows[0]["topics"] == "1. Efficacy & Clinical Outcomes"


class TestSqliteClassificationCache:
    def test_save_and_get_classifications_round_trip_and_chunking(
        self, tmp_path: Path
    ) -> None:
        store = SqliteStateStore(tmp_path / "cache.state.db")
        try:
            records = [
                CachedClassification(
                    cache_key=f"ck_{i}",
                    dedup_key=f"dk_{i}",
                    model="gemini-3.5-flash-lite",
                    prompt_hash="ph1",
                    is_relevant=True,
                    speaker_voice="Patient",
                    primary_topic="Efficacy & Clinical Outcomes",
                    sentiment="Positive",
                    entity_sentiments={
                        "ocrevus_sentiment": "Positive",
                        "ms_sentiment": "Neutral",
                    },
                    drugs_mentioned=["Ocrevus"],
                    confidence=0.88,
                    reason="Evidence: 'worked'.",
                    qa_status="approved",
                    needs_review=False,
                )
                for i in range(510)
            ]
            assert store.save_classifications(records) == 510

            # Overwrite one entry to confirm upsert updates cleanly
            records[0].confidence = 0.42
            records[0].qa_status = "needs_review"
            records[0].needs_review = True
            store.save_classifications([records[0]])

            loaded = store.get_classifications([f"ck_{i}" for i in range(510)] + ["missing"])
            assert len(loaded) == 510
            assert "missing" not in loaded
            assert loaded["ck_0"].confidence == pytest.approx(0.42)
            assert loaded["ck_0"].needs_review is True
            assert loaded["ck_505"].entity_sentiments == {
                "ocrevus_sentiment": "Positive",
                "ms_sentiment": "Neutral",
            }
            assert loaded["ck_505"].drugs_mentioned == ["Ocrevus"]
        finally:
            store.close()

    def test_compute_cache_key_invalidates_on_prompt_or_model_change(self) -> None:
        h1 = compute_prompt_hash("prompt v1")
        h2 = compute_prompt_hash("prompt v2")
        k1 = compute_cache_key("abc", "gemini-3.5-flash-lite", h1)
        k2 = compute_cache_key("abc", "gemini-3.5-flash-lite", h2)
        k3 = compute_cache_key("abc", "gemini-3.5-flash", h1)
        assert k1 != k2
        assert k1 != k3


class TestPhase2OrchestratorAndResume:
    def test_wave_interrupt_and_resume_uses_cache_without_recomputing(
        self, tmp_path: Path
    ) -> None:
        pack = load_pack_from_dir(PACK_DIR)
        provider = PromptTemplateProvider("Classify Posts:\n<<POSTS_JSON>>")
        posts = [
            Post(
                source_row=i + 2,
                post_id=str(i + 1),
                raw_text=f"Switched from Tysabri to Ocrevus #{i}",
                clean_text=f"Switched from Tysabri to Ocrevus #{i}",
                raw_row={},
                pre_drugs=["Ocrevus", "Tysabri"],
                send_to_llm=(i % 2 == 0),  # mix True/False to verify classify_all=True
            )
            for i in range(4)
        ]

        store = SqliteStateStore(tmp_path / "p2.state.db")
        try:
            sink = ClassifiedXlsxSink(tmp_path / "out.xlsx")
            llm1 = _FakeThreeSentimentLLM()
            orch1 = Phase2Orchestrator(
                pack=pack,
                prompt_provider=provider,
                llm_client=llm1,
                sink=sink,
                taxonomy_path=PACK_DIR / "taxonomy.yaml",
                cache=store,
                model_name="gemini-3.5-flash-lite",
            )
            with pytest.raises(InterruptedError):
                orch1.run(
                    posts,
                    run_id="r1",
                    classify_all=True,
                    batch_size=2,
                    wave_batches=1,
                    stop_after_wave=1,
                )
            assert sorted(llm1.seen_ids) == ["1", "2"]

            # Fresh orchestrator run with clean Post instances resumes from wave 2 only
            fresh_posts = [
                Post(
                    source_row=p.source_row,
                    post_id=p.post_id,
                    raw_text=p.raw_text,
                    clean_text=p.clean_text,
                    raw_row={},
                    pre_drugs=list(p.pre_drugs),
                    send_to_llm=p.send_to_llm,
                )
                for p in posts
            ]
            llm2 = _FakeThreeSentimentLLM()
            orch2 = Phase2Orchestrator(
                pack=pack,
                prompt_provider=provider,
                llm_client=llm2,
                sink=sink,
                taxonomy_path=PACK_DIR / "taxonomy.yaml",
                cache=store,
                model_name="gemini-3.5-flash-lite",
            )
            summary = orch2.run(
                fresh_posts,
                run_id="r1",
                classify_all=True,
                batch_size=2,
                wave_batches=1,
            )

            assert summary.total_posts == 4
            assert summary.cache_hits == 2
            assert summary.llm_classified == 2
            assert sorted(llm2.seen_ids) == ["3", "4"]
            assert Path(summary.output_file).is_file()
        finally:
            store.close()

    def test_missing_llm_ids_are_not_cached_and_retry_on_resume(
        self, tmp_path: Path
    ) -> None:
        pack = load_pack_from_dir(PACK_DIR)
        provider = PromptTemplateProvider("Classify Posts:\n<<POSTS_JSON>>")
        posts = [
            Post(
                source_row=2,
                post_id="1",
                raw_text="Ocrevus post A",
                clean_text="Ocrevus post A",
                raw_row={},
                send_to_llm=True,
            ),
            Post(
                source_row=3,
                post_id="2",
                raw_text="Ocrevus post B",
                clean_text="Ocrevus post B",
                raw_row={},
                send_to_llm=True,
            ),
        ]
        store = SqliteStateStore(tmp_path / "missing.state.db")
        try:
            sink = ClassifiedXlsxSink(tmp_path / "out.xlsx")
            orch1 = Phase2Orchestrator(
                pack=pack,
                prompt_provider=provider,
                llm_client=_FakeThreeSentimentLLM(drop_id="2"),
                sink=sink,
                taxonomy_path=PACK_DIR / "taxonomy.yaml",
                cache=store,
            )
            sum1 = orch1.run(posts, run_id="r1", classify_all=True, max_retries=0)
            assert sum1.validation_issue_count == 1

            # Resume: id "1" comes from cache; dropped id "2" re-runs through LLM
            posts_retry = [
                Post(
                    source_row=2,
                    post_id="1",
                    raw_text="Ocrevus post A",
                    clean_text="Ocrevus post A",
                    raw_row={},
                    send_to_llm=True,
                ),
                Post(
                    source_row=3,
                    post_id="2",
                    raw_text="Ocrevus post B",
                    clean_text="Ocrevus post B",
                    raw_row={},
                    send_to_llm=True,
                ),
            ]
            llm2 = _FakeThreeSentimentLLM()
            orch2 = Phase2Orchestrator(
                pack=pack,
                prompt_provider=provider,
                llm_client=llm2,
                sink=sink,
                taxonomy_path=PACK_DIR / "taxonomy.yaml",
                cache=store,
            )
            sum2 = orch2.run(posts_retry, run_id="r2", classify_all=True)
            assert sum2.cache_hits == 1
            assert sum2.llm_classified == 1
            assert llm2.seen_ids == ["2"]
            assert sum2.validation_issue_count == 0
        finally:
            store.close()


class TestSovModellingConsolidator:
    def test_consolidate_invokes_cli_parses_workbook_and_orchestrator_hydrates(
        self, tmp_path: Path
    ) -> None:
        fake_sov_dir = tmp_path / "sov_repo"
        fake_sov_dir.mkdir()
        (fake_sov_dir / "run.py").write_text("print('stub')", encoding="utf-8")

        stage1_xlsx = tmp_path / "classified.xlsx"
        stage1_xlsx.write_bytes(b"placeholder")
        recorded_cmds: list[list[str]] = []

        def fake_runner(cmd: list[str], cwd: Path) -> None:
            recorded_cmds.append(cmd)
            out_dir = Path(cmd[cmd.index("-o") + 1])
            out_name = cmd[cmd.index("--output-name") + 1]
            wb = openpyxl.Workbook()
            ws_posts = wb.active
            ws_posts.title = "Posts"
            ws_posts.append(["Post ID", "Consolidated Theme", "Theme Description"])
            ws_posts.append(
                ["1", "Ocrevus vs Tysabri Switch", "Patients switching due to side effects."]
            )
            ws_sum = wb.create_sheet("Theme Summary")
            ws_sum.append(["Topic", "Consolidated Theme", "Posts"])
            ws_sum.append(["4. Switching & Competitor Comparison", "Ocrevus vs Tysabri Switch", 1])
            wb.save(out_dir / f"{out_name}.xlsx")
            wb.close()

        consolidator = SovModellingConsolidator(
            sov_dir=fake_sov_dir,
            python_executable="python",
            leiden=True,
            runner=fake_runner,
        )
        parsed = consolidator.consolidate(
            stage1_xlsx, sheet_name="Unique Posts", topic_numbers=[4, 8]
        )
        assert isinstance(parsed, ThemeConsolidationResult)
        assert "--leiden" in recorded_cmds[0]
        assert "-t" in recorded_cmds[0]
        assert parsed.themes_by_post_id["1"] == (
            "Ocrevus vs Tysabri Switch",
            "Patients switching due to side effects.",
        )
        assert parsed.summary_columns == ["Topic", "Consolidated Theme", "Posts"]

        # Wire into Phase2Orchestrator end-to-end
        pack = load_pack_from_dir(PACK_DIR)
        provider = PromptTemplateProvider("Classify Posts:\n<<POSTS_JSON>>")
        out_xlsx = tmp_path / "final.xlsx"
        posts = [
            Post(
                source_row=2,
                post_id="1",
                raw_text="Switched from Tysabri to Ocrevus",
                clean_text="Switched from Tysabri to Ocrevus",
                raw_row={},
                pre_drugs=["Ocrevus", "Tysabri"],
                send_to_llm=True,
            )
        ]
        orch = Phase2Orchestrator(
            pack=pack,
            prompt_provider=provider,
            llm_client=_FakeThreeSentimentLLM(),
            sink=ClassifiedXlsxSink(out_xlsx),
            taxonomy_path=PACK_DIR / "taxonomy.yaml",
            theme_consolidator=consolidator,
        )
        summary = orch.run(posts, run_id="sov-run", classify_all=True)
        assert summary.consolidated_theme_count == 1
        assert posts[0].consolidated_theme == "Ocrevus vs Tysabri Switch"

        wb = openpyxl.load_workbook(out_xlsx, read_only=True, data_only=True)
        try:
            assert wb.sheetnames == ["Unique Posts", "QA Review", "Theme Summary"]
            u_rows = list(wb["Unique Posts"].iter_rows(values_only=True))
            hdr = list(u_rows[0])
            assert u_rows[1][hdr.index("Ocrevus_Sentiment")] == "Positive"
            assert u_rows[1][hdr.index("Competitor_Sentiment")] == "Negative"
            assert u_rows[1][hdr.index("MS_Sentiment")] == "Neutral"
            assert u_rows[1][hdr.index("Consolidated Theme")] == "Ocrevus vs Tysabri Switch"
            assert u_rows[1][hdr.index("theme")] == "Switching for tolerability"
        finally:
            wb.close()

        # Also verify standalone parse_sov_workbook helper
        again = parse_sov_workbook(tmp_path / "classified_sov.xlsx")
        assert again.summary_rows[0]["Posts"] == 1

    def test_consolidate_runs_builtin_sov_engine_without_sov_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import re
        import sys
        import types

        from socialpipe_adapters.themes.sov_engine.config import (
            SovConfig,
            build_sov_config,
        )
        from socialpipe_adapters.themes.sov_engine import progress as sov_progress

        assert sov_progress.ui is not None

        # Regression guard: zero MS/Ocrevus hardcoding inside sov_engine Python modules
        sov_dir = ROOT / "packages" / "adapters" / "socialpipe_adapters" / "themes" / "sov_engine"
        forbidden = re.compile(
            r"(ocrevus|sclerosis|ivermectin|applegate|non-ms|covid|pharmaceutical|master data)",
            re.IGNORECASE,
        )
        for py_file in sov_dir.glob("*.py"):
            content = py_file.read_text(encoding="utf-8")
            assert not forbidden.search(content), f"Found domain hardcoding in {py_file.name}"

        cfg = build_sov_config(
            domain_name="Opioid Safety",
            primary_brand="OxyContin",
            text_columns=["Title", "Body"],
            skip_topic_words=("non-opioid", "noise"),
            topic_aliases={"1. Overdose": "1. Overdose & Harm Reduction"},
            cache_dir=tmp_path / ".sov_cache",
        )
        assert isinstance(cfg, SovConfig)
        assert "Opioid Safety" in cfg.resolved_embed_instruction()
        assert "Opioid Safety" in cfg.resolved_system_prompt()
        assert "OxyContin" in cfg.resolved_system_prompt()
        assert "OxyContin" in cfg.resolved_naming_examples()
        assert cfg.text_col == "Title"
        assert cfg.text_col_fallbacks == ("Title", "Body")

        captured: dict[str, object] = {}

        def fake_pipeline_run(**kwargs) -> tuple[None, dict]:
            captured.update(kwargs)
            out_dir = Path(kwargs["output_dir"])
            out_name = str(kwargs["out_name"])
            wb = openpyxl.Workbook()
            ws_posts = wb.active
            ws_posts.title = "Posts"
            ws_posts.append(["Post ID", "Consolidated Theme", "Theme Description"])
            ws_posts.append(["p1", "Naloxone Access", "Requests for wider availability."])
            ws_sum = wb.create_sheet("Theme Summary")
            ws_sum.append(["Topic", "Consolidated Theme", "Posts"])
            ws_sum.append(["1. Harm Reduction", "Naloxone Access", 1])
            wb.save(out_dir / f"{out_name}.xlsx")
            wb.close()
            return None, {}

        fake_mod = types.ModuleType("socialpipe_adapters.themes.sov_engine.pipeline")
        fake_mod.run = fake_pipeline_run  # type: ignore[attr-defined]
        monkeypatch.setitem(
            sys.modules,
            "socialpipe_adapters.themes.sov_engine.pipeline",
            fake_mod,
        )

        stage1_xlsx = tmp_path / "in.xlsx"
        stage1_xlsx.write_bytes(b"placeholder")

        consolidator = SovModellingConsolidator(
            sov_dir=None,
            domain_name="Opioid Safety",
            primary_brand="OxyContin",
            skip_topic_words=("non-opioid", "noise"),
            cache_dir=tmp_path / ".sov_cache",
        )
        res = consolidator.consolidate(stage1_xlsx, sheet_name="Unique Posts", topic_numbers=[1])
        passed_cfg = captured["cfg"]
        assert isinstance(passed_cfg, SovConfig)
        assert passed_cfg.domain_name == "Opioid Safety"
        assert passed_cfg.primary_brand == "OxyContin"
        assert captured["topic_numbers"] == [1]
        assert res.themes_by_post_id["p1"] == (
            "Naloxone Access",
            "Requests for wider availability.",
        )

        # Verify MS-specific SOV aliases live cleanly in pack config (pipeline.yaml)
        ms_pack = load_pack_from_dir(PACK_DIR)
        assert "non-ms" in ms_pack.pipeline.phase2.theme_consolidation.skip_topic_words
        assert (
            ms_pack.pipeline.phase2.theme_consolidation.topic_aliases["9. Healthcare Navigation"]
            == "9. Diagnosis & Healthcare Navigation"
        )
