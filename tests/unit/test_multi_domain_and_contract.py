"""Tests proving zero-code-change reuse across a second domain pack and contract export."""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl
import yaml

from socialpipe_core import cli
from socialpipe_core.bootstrap import run_phase1_etl, run_phase2_classify
from socialpipe_core.builtin.jinja_prompt_provider import PromptTemplateProvider
from socialpipe_core.config.contract_export import (
    build_pack_contract,
    export_pack_contract,
)
from socialpipe_core.config.loader import load_pack_from_dir
from socialpipe_ports.models import Post


def _write_opioids_pack(pack_dir: Path) -> None:
    (pack_dir / "prompts").mkdir(parents=True, exist_ok=True)
    (pack_dir / "pipeline.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "pipeline_id": "opioids-demo",
                "phase1": {
                    "batch_size": 50,
                    "source_sheet": "Sheet1",
                    "cleaning_steps": ["remove_urls", "collapse_whitespace"],
                },
                "phase2": {
                    "batch_size": 10,
                    "wave_batches": 1,
                    "classify_all_posts": True,
                },
            }
        ),
        encoding="utf-8",
    )
    (pack_dir / "fieldmap.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "text_resolution": {"fallback_columns": ["Body"], "mode": "fallback"},
                "source_columns": {"post_id": "ID", "created_time": "Date"},
                "required_source_columns": ["ID", "Body", "Date"],
                "unique_posts_columns": [
                    "Group_ID",
                    "Repeated_Count",
                    "Post ID",
                    "Message",
                    "Entity Bucket",
                    "Drug Mentions",
                    "Speaker_Voice",
                    "OxyContin_Sentiment",
                    "Competitor_Sentiment",
                    "Opioid_Sentiment",
                    "topics",
                    "justification",
                ],
                "duplicate_posts_columns": ["Group_ID", "Post ID", "Message"],
                "noise_posts_columns": ["Group_ID", "Post ID", "Message", "noise_reason"],
            }
        ),
        encoding="utf-8",
    )
    (pack_dir / "dictionary.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "drugs": {
                    "OxyContin": ["oxycontin", "oxy"],
                    "Fentanyl": ["fentanyl"],
                },
                "domain_detection": {
                    "strong_terms": ["opioid crisis", "overdose"],
                    "hashtag_prefix": "#Opioid",
                    "standalone_uppercase_token": "OUD",
                    "exclusions": ["loud noise"],
                    "weak_terms": ["painkiller"],
                },
            }
        ),
        encoding="utf-8",
    )
    (pack_dir / "routing.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "primary_brand": "OxyContin",
                "domain_label": "Opioid",
                "buckets": {
                    "brand_only": "OxyContin Only",
                    "brand_vs_competitor": "OxyContin vs. Competitor",
                    "competitor_only": "Competitor Only",
                    "general_domain": "General Opioid (No Brand)",
                    "noise": "Noise",
                },
            }
        ),
        encoding="utf-8",
    )
    (pack_dir / "taxonomy.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "domain_name": "Opioid Misuse",
                "non_relevant_topic_label": "Non-Opioid / Noise",
                "non_relevant_reason_prefix": "Not opioid-related",
                "default_domain_sentiment_key": "opioid_sentiment",
                "topics": [
                    {"id": 1, "name": "Overdose & Harm Reduction"},
                    {"id": 2, "name": "Access & Prescribing"},
                ],
                "speaker_voices": ["Patient", "Clinician", "Unknown"],
                "sentiments": ["Positive", "Negative", "Neutral"],
            }
        ),
        encoding="utf-8",
    )
    (pack_dir / "qa.yaml").write_text("confidence_threshold: 0.7\n", encoding="utf-8")
    (pack_dir / "prompts" / "classify.md").write_text(
        "Domain: {{ domain_name }} | Brand: {{ primary_brand }}\n"
        "Topics:\n{{ taxonomy.topics_table }}\n"
        "Non-relevant prefix: {{ non_relevant_reason_prefix }}\n"
        "Posts:\n{{ posts_json }}\n",
        encoding="utf-8",
    )


class _FakeOpioidLLM:
    recommended_workers = 1

    def generate(self, prompt: str) -> str:
        assert "Domain: Opioid Misuse | Brand: OxyContin" in prompt
        assert "1. Overdose & Harm Reduction" in prompt
        items = json.loads(prompt.split("Posts:\n", 1)[1].strip())
        out = {}
        for item in items:
            pid = str(item["id"])
            if "weather" in item["text"].lower():
                out[pid] = {
                    "speaker_voice": "",
                    "primary_topic": "",
                    "confidence": None,
                    "reason": "Not opioid-related. Mentions weather only.",
                }
            else:
                out[pid] = {
                    "speaker_voice": "Clinician",
                    "primary_topic": "Overdose & Harm Reduction",
                    "oxycontin_sentiment": "Negative",
                    "competitor_sentiment": "Negative",
                    "opioid_sentiment": "Negative",
                    "confidence": 0.9,
                    "reason": "Discusses OxyContin and Fentanyl overdose risk.",
                }
        return json.dumps(out)


def test_contract_export_and_cli(tmp_path: Path) -> None:
    pack_dir = tmp_path / "opioids"
    _write_opioids_pack(pack_dir)
    pack = load_pack_from_dir(pack_dir)

    contract = build_pack_contract(pack)
    assert contract["pack_id"] == "opioids-demo"
    assert contract["domain_name"] == "Opioid Misuse"
    assert contract["primary_brand"] == "OxyContin"
    assert contract["taxonomy"]["non_relevant_topic_label"] == "Non-Opioid / Noise"
    assert contract["qa"]["confidence_threshold"] == 0.7

    out_json = tmp_path / "contract.json"
    assert cli.main(["export-contract", "--pack", str(pack_dir), "--output", str(out_json)]) == 0
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded["config_hash"] == pack.config_hash
    assert export_pack_contract(pack_dir, out_json) == str(out_json)


def test_jinja_prompt_provider_renders_pack_variables(tmp_path: Path) -> None:
    pack_dir = tmp_path / "opioids"
    _write_opioids_pack(pack_dir)
    pack = load_pack_from_dir(pack_dir)

    provider = PromptTemplateProvider.from_file(
        pack_dir / "prompts" / "classify.md", pack=pack
    )
    rendered = provider.render(
        [Post(source_row=2, post_id="1", raw_text="OxyContin overdose risk", raw_row={})]
    )
    assert "Domain: Opioid Misuse | Brand: OxyContin" in rendered
    assert "1. Overdose & Harm Reduction" in rendered
    assert "Not opioid-related" in rendered
    assert "OxyContin overdose risk" in rendered


def test_full_pipeline_runs_on_second_domain_pack_without_code_changes(
    tmp_path: Path,
) -> None:
    pack_dir = tmp_path / "opioids"
    _write_opioids_pack(pack_dir)

    raw_csv = tmp_path / "opioids_raw.csv"
    raw_csv.write_text(
        "ID,Body,Date\n"
        "1,OxyContin and Fentanyl overdose rates are rising,2026-05-01\n"
        "2,Nice sunny weather today,2026-05-02\n",
        encoding="utf-8",
    )

    p1_xlsx = tmp_path / "opioids_p1.xlsx"
    p1_sum = run_phase1_etl(pack_dir, raw_csv, p1_xlsx)
    assert p1_sum.unique_count == 2

    p2_xlsx = tmp_path / "opioids_p2.xlsx"
    p2_sum = run_phase2_classify(
        pack_dir,
        p1_xlsx,
        p2_xlsx,
        llm_client=_FakeOpioidLLM(),
    )
    assert p2_sum.relevant_count == 1
    assert p2_sum.not_relevant_count == 1
    assert p2_sum.validation_issue_count == 0

    wb = openpyxl.load_workbook(p2_xlsx, read_only=True, data_only=True)
    try:
        rows = list(wb["Unique Posts"].iter_rows(values_only=True))
        hdr = list(rows[0])
        by_id = {str(r[hdr.index("Post ID")]): r for r in rows[1:]}
        assert by_id["1"][hdr.index("Entity Bucket")] == "OxyContin vs. Competitor"
        assert by_id["1"][hdr.index("OxyContin_Sentiment")] == "Negative"
        assert by_id["1"][hdr.index("Competitor_Sentiment")] == "Negative"
        assert by_id["1"][hdr.index("Opioid_Sentiment")] == "Negative"
        assert by_id["1"][hdr.index("topics")] == "1. Overdose & Harm Reduction"
        assert by_id["2"][hdr.index("topics")] == "Non-Opioid / Noise"
        assert by_id["2"][hdr.index("Entity Bucket")] == "Noise"
    finally:
        wb.close()


def test_dynamic_sqlite_payloads_and_custom_llm_outputs(tmp_path: Path) -> None:
    """Custom fieldmap columns and user-defined LLM JSON fields flow through SQLite & export."""
    from socialpipe_adapters.state.sqlite import (
        SqliteStateStore,
        _duplicate_payload,
        _noise_payload,
        _unique_payload,
    )
    from socialpipe_core.stages.classify import apply_llm_result
    from socialpipe_core.stages.postprocess import post_to_classified_row
    from socialpipe_ports.models import CachedClassification, Post

    post = Post(
        source_row=5,
        post_id="p-custom",
        raw_text="Example text",
        clean_text="Example text",
        raw_row={"Region": "EMEA", "Campaign_Tag": "Q4"},
        send_to_llm=True,
        noise_reason="custom_rule",
    )
    apply_llm_result(
        post,
        {
            "speaker_voice": "Patient",
            "primary_topic": "Safety",
            "sentiment": "Negative",
            "severity_score": 4,
            "risk_flags": ["hospitalization", "dosing"],
            "confidence": 0.95,
            "reason": "Evidence: 'hospitalized'.",
        },
        default_sentiment_key="domain_sentiment",
    )

    u_payload = _unique_payload(
        post,
        unique_columns=(
            "Group_ID",
            "Post ID",
            "Region",
            "Domain_Sentiment",
            "Severity Score",
            "Risk_Flags",
        ),
    )
    assert u_payload == {
        "Post ID": "p-custom",
        "Region": "EMEA",
        "Domain_Sentiment": "Negative",
        "Severity Score": 4,
        "Risk_Flags": "hospitalization, dosing",
    }

    n_payload = _noise_payload(
        post,
        group_id=12,
        noise_columns=("Group_ID", "Post ID", "Region", "noise_reason"),
    )
    assert n_payload == {
        "Group_ID": 12,
        "Post ID": "p-custom",
        "Region": "EMEA",
        "noise_reason": "custom_rule",
    }

    d_payload = _duplicate_payload(
        post,
        group_id=12,
        duplicate_columns=("Group_ID", "Post ID", "Campaign_Tag"),
    )
    assert d_payload == {
        "Group_ID": 12,
        "Post ID": "p-custom",
        "Campaign_Tag": "Q4",
    }

    row = post_to_classified_row(
        post,
        extra_columns=("Region", "Severity Label", "Risk_Flags"),
        llm_field_map={"Severity Label": "severity_score"},
    )
    assert row["Region"] == "EMEA"
    assert row["Severity Label"] == 4
    assert row["Risk_Flags"] == "hospitalization, dosing"

    store = SqliteStateStore(tmp_path / "dynamic.state.db")
    try:
        cached = CachedClassification(
            cache_key="ck1",
            dedup_key="dk1",
            model="gemini-3.5-flash-lite",
            prompt_hash="ph1",
            is_relevant=True,
            sentiment="Negative",
            llm_outputs=post.llm_outputs,
        )
        store.save_classifications([cached])
        loaded = store.get_classifications(["ck1"])["ck1"]
        assert loaded.llm_outputs["severity_score"] == 4
        assert loaded.llm_outputs["risk_flags"] == ["hospitalization", "dosing"]
    finally:
        store.close()
