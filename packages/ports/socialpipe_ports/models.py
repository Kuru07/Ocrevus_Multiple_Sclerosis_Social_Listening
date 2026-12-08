"""Shared domain models for SocialPipe (vendor-agnostic)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class RawRecord:
    """Single row read directly from a source file before mapping."""

    row_number: int
    data: dict[str, Any]


@dataclass(slots=True)
class Post:
    """Canonical internal post record enriched across Phase 1 and Phase 2 stages."""

    # --- Phase 1: Ingestion, cleaning, rule tagging & dedup ---
    source_row: int
    post_id: str
    raw_text: str
    raw_row: dict[str, Any]
    universal_message_id: str = ""
    social_network: str = ""
    sender_user_id: str = ""
    sender_screen_name: str = ""
    sender_profile_link: str = ""
    sender_followers_count: Any = ""
    sender_influencer_score: Any = ""
    sender_age: Any = ""
    sender_gender: str = ""
    created_time: str = ""
    country_code: str = ""
    language_code: str = ""
    permalink: str = ""
    year_month: str = ""
    clean_text: str = ""
    pre_drugs: list[str] = field(default_factory=list)
    ms_matched: bool = False
    context_hints: list[str] = field(default_factory=list)
    send_to_llm: bool = False
    noise_reason: str = ""
    entity_bucket: str = ""
    sentiment: str = ""
    dedup_key: str = ""
    group_id: int | None = None
    repeated_count: int = 1

    # --- Phase 2: LLM classification, validation & QA ---
    is_ms_related: bool = False
    drugs_mentioned: list[str] = field(default_factory=list)
    speaker_voice: str | None = None
    primary_topic: str | int | None = None
    theme: str | None = None
    confidence: float | None = None
    reason: str = ""
    validation_issues: list[str] = field(default_factory=list)
    consolidated_theme: str | None = None
    theme_justification: str = ""
    needs_review: bool = False
    qa_status: str = ""


@dataclass(slots=True)
class FilterAuditRecord:
    """Audit record for a post removed or flagged during Phase 1 filtering."""

    source_row: int
    post_id: str
    filter_stage: str  # "empty_message" | "irrelevant_noise"
    reason: str


@dataclass(slots=True)
class RunContext:
    """Execution metadata for a single pipeline run."""

    run_id: str
    pack_id: str
    pack_version: str
    config_hash: str
    input_file: str
    input_file_hash: str
    output_file: str
    batch_size: int = 1500
    resume: bool = False


@dataclass(slots=True)
class Phase1RunSummary:
    """Aggregate counts and status returned at the end of Phase 1 ETL."""

    run_id: str
    status: str
    total_rows_read: int = 0
    filtered_empty_count: int = 0
    filtered_noise_count: int = 0
    unique_count: int = 0
    duplicate_count: int = 0
    last_completed_batch: int = 0
