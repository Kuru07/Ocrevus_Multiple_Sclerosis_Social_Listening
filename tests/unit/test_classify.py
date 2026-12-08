import json
from pathlib import Path

import openpyxl
import pytest
import yaml

from socialpipe_core.builtin.clean_steps import build_clean_steps
from socialpipe_core.builtin.dictionary_tagger import DictionaryRuleTagger
from socialpipe_core.builtin.jinja_prompt_provider import PromptTemplateProvider
from socialpipe_core.config.schema import DictionaryConfig, RoutingConfig
from socialpipe_core.stages.classify import (
    apply_llm_result,
    chunk_posts,
    parse_llm_response,
    run_classify,
    strip_markdown_fences,
)
from socialpipe_core.stages.postprocess import (
    TopicCatalog,
    format_numbered_topic,
    run_postprocess,
)
from socialpipe_core.stages.qa import ThresholdConfidencePolicy, run_qa
from socialpipe_core.stages.validate import (
    AllowedValuesRule,
    MsRelevanceRule,
    run_validate,
)
from socialpipe_ports.classify import LLMClient, PromptProvider
from socialpipe_ports.models import Post

ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = ROOT / "packs" / "ms-ocrevus"
PROMPT_PATH = PACK_DIR / "prompts" / "classify.md"
SAMPLE_XLSX = ROOT / "Data" / "Sample_data_2000_MS_classified.xlsx"


def make_post(**kwargs) -> Post:
    defaults = {"source_row": 1, "post_id": "1", "raw_text": "", "raw_row": {}}
    defaults.update(kwargs)
    return Post(**defaults)


class FakeLLMClient(LLMClient):
    """Returns canned JSON responses and records every rendered prompt."""

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.prompts_seen: list[str] = []

    def generate(self, prompt: str) -> str:
        self.prompts_seen.append(prompt)
        return self.responses.pop(0)


def test_prompt_provider_loads_classify_md_and_injects_json() -> None:
    provider = PromptTemplateProvider.from_file(PROMPT_PATH)
    assert isinstance(provider, PromptProvider)

    posts = [
        make_post(
            post_id="101",
            clean_text="Started Ocrevus today for MS.",
            pre_drugs=["Ocrevus"],
        )
    ]
    rendered = provider.render(posts)

    assert "<<POSTS_JSON>>" not in rendered
    assert '"id": "101"' in rendered
    assert '"text": "Started Ocrevus today for MS."' in rendered
    assert '"pre_drugs": [\n      "Ocrevus"\n    ]' in rendered


def test_prompt_provider_trims_long_text() -> None:
    provider = PromptTemplateProvider(
        template="Header\n<<POSTS_JSON>>", max_text_chars=2000
    )
    long_text = ("A" * 1500) + ("B" * 800) + ("Z" * 300)
    payload = provider.build_post_payload(make_post(post_id="1", clean_text=long_text))
    assert len(payload["text"]) == 1200 + 5 + 300
    assert payload["text"].startswith("A" * 1200)
    assert payload["text"].endswith("Z" * 300)


def test_chunk_posts_batches_by_20() -> None:
    posts = [make_post(post_id=str(i)) for i in range(45)]
    batches = chunk_posts(posts, batch_size=20)
    assert [len(b) for b in batches] == [20, 20, 5]


def test_strip_fences_and_parse_json() -> None:
    raw = '```json\n{"101": {"speaker_voice": "Patient"}}\n```'
    assert strip_markdown_fences(raw) == '{"101": {"speaker_voice": "Patient"}}'
    parsed = parse_llm_response(raw)
    assert parsed["101"]["speaker_voice"] == "Patient"


def test_apply_llm_result_handles_ms_and_not_ms() -> None:
    ms_post = make_post(post_id="1", send_to_llm=True)
    apply_llm_result(
        ms_post,
        {
            "speaker_voice": "Patient",
            "primary_topic": "Safety, Side Effects & Tolerability",
            "sentiment": "Negative",
            "confidence": 0.92,
            "reason": "Evidence: 'hives after Ocrevus'. Primary topic: Safety.",
            "theme": "Infusion Reactions",
        },
    )
    assert ms_post.is_ms_related is True
    assert ms_post.speaker_voice == "Patient"
    assert ms_post.primary_topic == "Safety, Side Effects & Tolerability"
    assert ms_post.sentiment == "Negative"
    assert ms_post.confidence == 0.92
    assert ms_post.theme == "Infusion Reactions"

    non_ms_post = make_post(post_id="2", send_to_llm=True)
    apply_llm_result(
        non_ms_post,
        {
            "speaker_voice": "",
            "primary_topic": "",
            "sentiment": "",
            "confidence": None,
            "reason": "Not MS-related. Evidence: 'MS Teams crashed'. Microsoft software.",
        },
    )
    assert non_ms_post.is_ms_related is False
    assert non_ms_post.primary_topic == ""
    assert non_ms_post.confidence is None


def test_run_classify_skips_noise_batches_20_and_retries_missing_ids() -> None:
    provider = PromptTemplateProvider(template="Classify:\n<<POSTS_JSON>>")

    p1 = make_post(post_id="1", clean_text="Ocrevus works well", send_to_llm=True)
    p2 = make_post(post_id="2", clean_text="MS Teams meeting", send_to_llm=True)
    noise = make_post(post_id="3", clean_text="Nice coffee", send_to_llm=False)

    # First LLM call omits post_id "2"; retry call returns only post_id "2".
    resp1 = json.dumps(
        {
            "1": {
                "speaker_voice": "Patient",
                "primary_topic": "Efficacy & Clinical Outcomes",
                "sentiment": "Positive",
                "confidence": 0.95,
                "reason": "Evidence: 'Ocrevus works well'. Primary topic: Efficacy.",
            }
        }
    )
    resp2 = json.dumps(
        {
            "2": {
                "speaker_voice": "",
                "primary_topic": "",
                "sentiment": "",
                "confidence": None,
                "reason": "Not MS-related. Evidence: 'MS Teams meeting'. Software.",
            }
        }
    )
    fake_llm = FakeLLMClient([resp1, resp2])

    result = run_classify([p1, p2, noise], provider, fake_llm, batch_size=20, max_retries=2)

    assert len(result) == 3
    assert len(fake_llm.prompts_seen) == 2
    # Noise post never sent to LLM
    assert '"id": "3"' not in fake_llm.prompts_seen[0]
    # Retry prompt contains ONLY missing post_id "2", not "1"
    assert '"id": "2"' in fake_llm.prompts_seen[1]
    assert '"id": "1"' not in fake_llm.prompts_seen[1]

    assert p1.is_ms_related is True
    assert p1.primary_topic == "Efficacy & Clinical Outcomes"
    assert p2.is_ms_related is False
    assert p2.reason.startswith("Not MS-related.")


def test_run_classify_records_issue_when_still_missing_after_retries() -> None:
    provider = PromptTemplateProvider(template="Classify:\n<<POSTS_JSON>>")
    p1 = make_post(post_id="1", clean_text="Ocrevus post", send_to_llm=True)
    fake_llm = FakeLLMClient(["not json", "{}"])

    run_classify([p1], provider, fake_llm, batch_size=20, max_retries=1)

    assert p1.validation_issues == ["classification missing from LLM response"]


class DynamicBatchFakeLLM(LLMClient):
    """Parses the JSON batch embedded in the prompt and replies for every real post id."""

    def __init__(self) -> None:
        self.batch_sizes: list[int] = []

    def generate(self, prompt: str) -> str:
        json_start = prompt.rfind("\n[\n")
        assert json_start != -1
        batch_items = json.loads(prompt[json_start + 1 :])
        self.batch_sizes.append(len(batch_items))

        reply: dict[str, dict] = {}
        for item in batch_items:
            pid = str(item["id"])
            reply[pid] = {
                "speaker_voice": "Unknown",
                "primary_topic": "Awareness & Community",
                "sentiment": "Neutral",
                "confidence": 0.9,
                "reason": "Evidence: 'visible post text here'. Primary topic: Awareness & Community; rejected Misconceptions because general post; tone Neutral toward MS.",
            }
        return json.dumps(reply)


def test_classify_with_actual_sample_xlsx_posts() -> None:
    if not SAMPLE_XLSX.is_file():
        pytest.skip(f"Sample dataset not present: {SAMPLE_XLSX}")

    # 1. Load first 45 real rows from Sample_data_2000_MS_classified.xlsx
    wb = openpyxl.load_workbook(SAMPLE_XLSX, read_only=True, data_only=True)
    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        header = [str(c) for c in next(rows_iter)]
        gid_idx = header.index("Group_ID")
        pid_idx = header.index("Post ID")
        msg_idx = header.index("Message")

        posts: list[Post] = []
        for row_num, row in enumerate(rows_iter, start=2):
            raw_msg = str(row[msg_idx] or "")
            if not raw_msg.strip():
                continue
            posts.append(
                Post(
                    source_row=row_num,
                    post_id=str(row[pid_idx]),
                    raw_text=raw_msg,
                    raw_row={"Group_ID": row[gid_idx], "Post ID": row[pid_idx], "Message": raw_msg},
                    group_id=int(row[gid_idx]) if row[gid_idx] is not None else None,
                )
            )
            if len(posts) >= 45:
                break
    finally:
        wb.close()

    assert len(posts) == 45

    # 2. Run Phase 1 cleaning + dictionary pre-tagging on the real messages
    clean_steps = build_clean_steps(
        ["remove_rt_prefix", "remove_urls", "remove_usernames", "collapse_whitespace"]
    )
    dict_data = yaml.safe_load((PACK_DIR / "dictionary.yaml").read_text(encoding="utf-8"))
    tagger = DictionaryRuleTagger(DictionaryConfig(**dict_data))

    for post in posts:
        cleaned = post.raw_text
        for step in clean_steps:
            cleaned = step.apply(cleaned)
        post.clean_text = cleaned
        tag_res = tagger.tag(post)
        post.pre_drugs = tag_res.drugs
        post.ms_matched = tag_res.ms_matched
        post.context_hints = tag_res.context_hints
        post.send_to_llm = tag_res.send_to_llm

    # 3. Pass real cleaned + pretagged posts into Step B (batches of 20)
    provider = PromptTemplateProvider.from_file(PROMPT_PATH)
    fake_llm = DynamicBatchFakeLLM()
    run_classify(posts, provider, fake_llm, batch_size=20, max_retries=2)

    llm_posts = [p for p in posts if p.send_to_llm]
    assert len(llm_posts) > 0
    assert sum(fake_llm.batch_sizes) == len(llm_posts)
    assert all(size <= 20 for size in fake_llm.batch_sizes)

    # 4. Run downstream Step C (validate -> postprocess -> qa) and check export topic format
    routing_data = yaml.safe_load((PACK_DIR / "routing.yaml").read_text(encoding="utf-8"))
    routing_cfg = RoutingConfig(**routing_data)
    catalog = TopicCatalog.from_yaml(PACK_DIR / "taxonomy.yaml")

    run_validate(posts, [AllowedValuesRule.from_yaml(PACK_DIR / "taxonomy.yaml"), MsRelevanceRule()])
    run_postprocess(posts, config=routing_cfg)
    run_qa(posts, ThresholdConfidencePolicy.from_yaml(PACK_DIR / "qa.yaml"))

    for post in llm_posts:
        assert post.validation_issues == []
        assert post.is_ms_related is True
        assert post.qa_status == "approved"
        assert format_numbered_topic(post.primary_topic, catalog) == "10. Awareness & Community"
