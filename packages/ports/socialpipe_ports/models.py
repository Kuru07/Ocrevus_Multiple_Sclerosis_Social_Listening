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
    domain_matched: bool = False
    context_hints: list[str] = field(default_factory=list)
    send_to_llm: bool = False
    noise_reason: str = ""
    entity_bucket: str = ""
    sentiment: str = ""
    entity_sentiments: dict[str, str] = field(default_factory=dict)
    dedup_key: str = ""
    group_id: int | None = None
    repeated_count: int = 1

    # --- Phase 2: LLM classification, validation & QA ---
    is_relevant: bool = False
    drugs_mentioned: list[str] = field(default_factory=list)
    speaker_voice: str | None = None
    primary_topic: str | int | None = None
    theme: str | None = None
    confidence: float | None = None
    reason: str = ""
    llm_outputs: dict[str, Any] = field(default_factory=dict)
    validation_issues: list[str] = field(default_factory=list)
    consolidated_theme: str | None = None
    theme_justification: str = ""
    needs_review: bool = False
    qa_status: str = ""

    @property
    def ms_matched(self) -> bool:
        return self.domain_matched

    @ms_matched.setter
    def ms_matched(self, value: bool) -> None:
        self.domain_matched = value

    @property
    def is_ms_related(self) -> bool:
        return self.is_relevant

    @is_ms_related.setter
    def is_ms_related(self, value: bool) -> None:
        self.is_relevant = value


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
    unique_columns: tuple[str, ...] = ()
    duplicate_columns: tuple[str, ...] = ()
    noise_columns: tuple[str, ...] = ()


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


@dataclass(slots=True)
class CachedClassification:
    """Persisted Stage 1 LLM classification record keyed by dedup/model/prompt."""

    cache_key: str
    dedup_key: str
    model: str
    prompt_hash: str
    is_relevant: bool
    speaker_voice: str = ""
    primary_topic: str = ""
    sentiment: str = ""
    entity_sentiments: dict[str, str] = field(default_factory=dict)
    drugs_mentioned: list[str] = field(default_factory=list)
    confidence: float | None = None
    reason: str = ""
    theme: str = ""
    llm_outputs: dict[str, Any] = field(default_factory=dict)
    validation_issues: list[str] = field(default_factory=list)
    qa_status: str = ""
    needs_review: bool = False

    @property
    def is_ms_related(self) -> bool:
        return self.is_relevant


@dataclass(slots=True)
class ThemeConsolidationResult:
    """Outputs produced by a Stage 2 ThemeConsolidator adapter."""

    themes_by_post_id: dict[str, tuple[str, str]] = field(default_factory=dict)
    summary_columns: list[str] = field(default_factory=list)
    summary_rows: list[dict[str, Any]] = field(default_factory=list)
    output_workbook: str | None = None


@dataclass(slots=True)
class Phase2RunSummary:
    """Aggregate counts and output path returned by Phase2Orchestrator."""

    run_id: str
    status: str
    total_posts: int = 0
    skipped_noise: int = 0
    cache_hits: int = 0
    llm_classified: int = 0
    relevant_count: int = 0
    not_relevant_count: int = 0
    qa_flagged_count: int = 0
    validation_issue_count: int = 0
    consolidated_theme_count: int = 0
    output_file: str = ""

    @property
    def ms_related_count(self) -> int:
        return self.relevant_count

    @property
    def not_ms_count(self) -> int:
        return self.not_relevant_count
