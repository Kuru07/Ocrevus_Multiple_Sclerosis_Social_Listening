"""Typed Pydantic configuration schemas for SocialPipe Phase 1 packs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class TextResolutionConfig(BaseModel):
    """Configurable post text extraction across one or more source columns."""

    fallback_columns: list[str] = Field(default_factory=lambda: ["Message"])
    mode: Literal["fallback", "title_plus_message"] = "fallback"


class FieldMapConfig(BaseModel):
    """Source-to-internal column mapping and output column schemas."""

    version: int = 1
    text_resolution: TextResolutionConfig = Field(default_factory=TextResolutionConfig)
    source_columns: dict[str, str]
    required_source_columns: list[str] = Field(default_factory=list)
    unique_posts_columns: list[str]
    duplicate_posts_columns: list[str]
    noise_posts_columns: list[str] = Field(
        default_factory=lambda: [
            "Group_ID",
            "source_row",
            "Post ID",
            "UniversalMessageId",
            "SenderUserId",
            "SenderScreenName",
            "Message",
            "CreatedTime",
            "CountryCode",
            "Year-Month",
            "noise_reason",
        ]
    )


class Phase1Settings(BaseModel):
    """Phase 1 ETL execution settings."""

    batch_size: int = Field(default=1500, ge=1)
    source_sheet: str | None = None
    state_backend: str = "sqlite"
    cleaning_steps: list[str] = Field(
        default_factory=lambda: [
            "remove_rt_prefix",
            "remove_urls",
            "remove_usernames",
            "collapse_whitespace",
        ]
    )
    output_sheets: list[str] = Field(
        default_factory=lambda: ["Raw Main", "Duplicate Posts", "Unique Posts", "Noise Posts"]
    )
    fail_on_cell_overflow: bool = True


class ThemeConsolidationSettings(BaseModel):
    """Optional Stage 2 theme consolidation (sov-modelling) settings."""

    enabled: bool = False
    backend: str = "sov_modelling"
    sov_dir: str | None = None
    python_executable: str | None = None
    topic_numbers: list[int] | None = None
    leiden: bool = False


class Phase2Settings(BaseModel):
    """Phase 2 LLM classification, caching, QA, and export settings."""

    model: str = "gemini-3.5-flash-lite"
    thinking_level: str = "LOW"
    batch_size: int = Field(default=20, ge=1)
    requests_per_minute: int = Field(default=15, ge=1)
    max_retries: int = Field(default=2, ge=0)
    wave_batches: int = Field(default=2, ge=1)
    classify_all_posts: bool = True
    secret_ref: str = "GEMINI_API_KEYS"
    qa_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    prompt_file: str = "prompts/classify.md"
    taxonomy_file: str = "taxonomy.yaml"
    output_sheets: list[str] = Field(
        default_factory=lambda: ["Unique Posts", "QA Review"]
    )
    fail_on_cell_overflow: bool = True
    theme_consolidation: ThemeConsolidationSettings = Field(
        default_factory=ThemeConsolidationSettings
    )


class PipelineConfig(BaseModel):
    """Top-level pipeline.yaml schema for Phase 1 and Phase 2."""

    version: int = 1
    pipeline_id: str
    phase1: Phase1Settings = Field(default_factory=Phase1Settings)
    phase2: Phase2Settings = Field(default_factory=Phase2Settings)


class MSDetectionConfig(BaseModel):
    """MS relevance detection rules."""

    strong_terms: list[str] = Field(default_factory=list)
    hashtag_prefix: str = "#MS"
    standalone_uppercase_token: str = "MS"
    exclusions: list[str] = Field(default_factory=list)
    weak_terms: list[str] = Field(default_factory=list)


class SentimentLexiconConfig(BaseModel):
    """Rule-based sentiment lexicon for Phase 1."""

    positive: list[str] = Field(default_factory=list)
    negative: list[str] = Field(default_factory=list)
    negation_words: list[str] = Field(default_factory=lambda: ["not", "no", "never"])


class DictionaryConfig(BaseModel):
    """Drug dictionary, slang hints, MS detection, and sentiment lexicon."""

    version: int = 1
    drugs: dict[str, list[str]] = Field(default_factory=dict)
    slang_hints: list[str] = Field(default_factory=list)
    ms_detection: MSDetectionConfig = Field(default_factory=MSDetectionConfig)
    sentiment_lexicon: SentimentLexiconConfig = Field(default_factory=SentimentLexiconConfig)


class RoutingBucketsConfig(BaseModel):
    """Canonical Entity Bucket labels."""

    ocrevus_only: str = "Ocrevus Only"
    ocrevus_vs_competitor: str = "Ocrevus vs. Competitor"
    competitor_only: str = "Competitor Only"
    general_ms: str = "General MS (No Drug)"
    noise: str = "Noise"


class RoutingConfig(BaseModel):
    """Entity Bucket routing configuration."""

    version: int = 1
    primary_brand: str = "Ocrevus"
    buckets: RoutingBucketsConfig = Field(default_factory=RoutingBucketsConfig)


class PackConfig(BaseModel):
    """Validated bundle of Phase 1 pack configurations and deterministic hashes."""

    pack_id: str
    pack_version: str
    config_hash: str
    pipeline: PipelineConfig
    fieldmap: FieldMapConfig
    dictionary: DictionaryConfig
    routing: RoutingConfig = Field(default_factory=RoutingConfig)
