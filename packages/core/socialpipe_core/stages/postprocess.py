from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any
import yaml

from socialpipe_core.config.schema import RoutingConfig
from socialpipe_ports.models import Post


@dataclass
class TopicCatalog:
    """Lookup maps for formatting topics as '<id>. <name>' for sov-modelling."""

    name_to_id: dict[str, int]
    id_to_name: dict[int, str]
    non_ms_label: str = "Non-MS / Noise"

    @classmethod
    def from_yaml(cls, taxonomy_path: str | Path) -> "TopicCatalog":
        """Load canonical topic IDs, names, aliases, and non-MS label from taxonomy.yaml."""
        text = Path(taxonomy_path).read_text(encoding="utf-8")
        data = yaml.safe_load(text) or {}

        name_to_id: dict[str, int] = {}
        id_to_name: dict[int, str] = {}

        for topic in data.get("topics", []):
            topic_id = topic.get("id")
            topic_name = topic.get("name")
            if topic_id is None or not topic_name:
                continue

            tid = int(topic_id)
            canonical = str(topic_name)
            id_to_name[tid] = canonical
            name_to_id[canonical] = tid

            for alias in topic.get("aliases", []):
                name_to_id[str(alias)] = tid

        non_ms_label = str(data.get("non_ms_topic_label", "Non-MS / Noise"))
        return cls(
            name_to_id=name_to_id,
            id_to_name=id_to_name,
            non_ms_label=non_ms_label,
        )


def format_numbered_topic(
    primary_topic: str | int | None,
    catalog: TopicCatalog,
    *,
    is_ms_related: bool = True,
) -> str:
    """Format primary_topic as '<id>. <name>' at export time, or 'Non-MS / Noise'."""
    if not is_ms_related or primary_topic is None:
        return catalog.non_ms_label

    if isinstance(primary_topic, int):
        if primary_topic in catalog.id_to_name:
            return f"{primary_topic}. {catalog.id_to_name[primary_topic]}"
        return str(primary_topic)

    text = str(primary_topic).strip()
    if not text or text.lower() in ("non-ms / noise", "noise"):
        return catalog.non_ms_label

    if re.match(r"^\d+\.\s+", text):
        return text

    if text in catalog.name_to_id:
        tid = catalog.name_to_id[text]
        return f"{tid}. {catalog.id_to_name[tid]}"

    return text


def decide_entity_bucket(
    is_ms_related: bool,
    drugs_mentioned: list[str],
    config: RoutingConfig | None = None,
) -> str:
    """Compute final Entity Bucket from MS relevance and canonical drug list."""
    cfg = config or RoutingConfig()
    if not is_ms_related:
        return cfg.buckets.noise

    brand_lower = cfg.primary_brand.lower()
    has_brand = False
    has_other = False

    for drug in drugs_mentioned:
        clean = drug.strip()
        if not clean:
            continue
        if clean.lower() == brand_lower:
            has_brand = True
        else:
            has_other = True

    if has_brand and not has_other:
        return cfg.buckets.ocrevus_only
    if has_brand and has_other:
        return cfg.buckets.ocrevus_vs_competitor
    if has_other:
        return cfg.buckets.competitor_only
    return cfg.buckets.general_ms


def run_postprocess(
    posts: list[Post],
    config: RoutingConfig | None = None,
) -> list[Post]:
    """Recompute final Entity Bucket from post.is_ms_related without mutating primary_topic."""
    for post in posts:
        drugs = post.drugs_mentioned if post.drugs_mentioned else post.pre_drugs
        post.entity_bucket = decide_entity_bucket(
            post.is_ms_related, drugs, config=config
        )
    return posts


DEFAULT_UNIQUE_COLUMNS: tuple[str, ...] = (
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
)

PHASE2_QA_COLUMNS: tuple[str, ...] = (
    "Confidence",
    "QA_Status",
    "Needs_Review",
    "Validation_Issues",
)

PHASE2_ANALYSIS_COLUMNS: tuple[str, ...] = (
    "Consolidated Theme",
    "Theme Description",
    "Rule_Send_To_LLM",
    "Rule_Noise_Reason",
)


def _lookup_entity_sentiment(post: Post, column_name: str) -> str | None:
    """Return LLM-assigned entity sentiment for `column_name`, or None."""
    if not post.entity_sentiments:
        return None
    val = post.entity_sentiments.get(column_name.strip().lower())
    return val if val else None


def post_to_classified_row(
    post: Post,
    catalog: TopicCatalog | None = None,
    extra_columns: Iterable[str] = (),
) -> dict[str, Any]:
    """Convert an enriched Post into a flat Phase 2 export dictionary."""
    drugs = post.drugs_mentioned if post.drugs_mentioned else post.pre_drugs
    if catalog is not None:
        topic_value: str | int | None = format_numbered_topic(
            post.primary_topic,
            catalog,
            is_ms_related=post.is_ms_related,
        )
    elif not post.is_ms_related:
        topic_value = "Non-MS / Noise"
    else:
        topic_value = post.primary_topic

    row: dict[str, Any] = {
        "Group_ID": post.group_id,
        "Repeated_Count": post.repeated_count,
        "Post ID": post.post_id,
        "SenderUserId": post.sender_user_id,
        "SenderScreenName": post.sender_screen_name,
        "SenderProfileLink": post.sender_profile_link,
        "Sender Followers Count": post.sender_followers_count,
        "SenderInfluencerScore": post.sender_influencer_score,
        "SenderAge": post.sender_age,
        "SenderGender": post.sender_gender,
        "Message": post.clean_text or post.raw_text,
        "CreatedTime": post.created_time,
        "CountryCode": post.country_code,
        "Sentiment": post.sentiment or None,
        "Entity Bucket": post.entity_bucket or None,
        "Drug Mentions": ", ".join(drugs) if drugs else None,
        "Year-Month": post.year_month,
        "Speaker_Voice": post.speaker_voice or None,
        "Ocrevus_Sentiment": _lookup_entity_sentiment(post, "Ocrevus_Sentiment"),
        "Competitor_Sentiment": _lookup_entity_sentiment(post, "Competitor_Sentiment"),
        "MS_Sentiment": _lookup_entity_sentiment(post, "MS_Sentiment"),
        "topics": topic_value,
        "theme": post.theme or None,
        "justification": post.reason or post.noise_reason or None,
        "Consolidated Theme": post.consolidated_theme or None,
        "Theme Description": post.theme_justification or None,
        "Rule_Send_To_LLM": bool(post.send_to_llm),
        "Rule_Noise_Reason": post.noise_reason or None,
        "Confidence": post.confidence,
        "QA_Status": post.qa_status or None,
        "Needs_Review": bool(post.needs_review),
        "Validation_Issues": "; ".join(post.validation_issues)
        if post.validation_issues
        else "",
    }

    for col in extra_columns:
        if col not in row and col.lower().endswith("_sentiment"):
            row[col] = _lookup_entity_sentiment(post, col)

    return row


def build_classified_export(
    posts: Iterable[Post],
    catalog: TopicCatalog | None = None,
    columns: list[str] | None = None,
    include_qa_columns: bool = True,
    include_analysis_columns: bool = False,
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build export columns, all classified rows, and QA-flagged review rows."""
    base_cols = list(columns) if columns is not None else list(DEFAULT_UNIQUE_COLUMNS)
    export_columns = list(base_cols)
    if include_qa_columns:
        for col in PHASE2_QA_COLUMNS:
            if col not in export_columns:
                export_columns.append(col)
    if include_analysis_columns:
        for col in PHASE2_ANALYSIS_COLUMNS:
            if col not in export_columns:
                export_columns.append(col)

    all_rows: list[dict[str, Any]] = []
    qa_rows: list[dict[str, Any]] = []
    for post in posts:
        row = post_to_classified_row(
            post, catalog=catalog, extra_columns=export_columns
        )
        all_rows.append(row)
        if post.needs_review or post.validation_issues:
            qa_rows.append(row)

    return export_columns, all_rows, qa_rows
