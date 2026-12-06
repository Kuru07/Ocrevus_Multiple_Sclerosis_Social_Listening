from dataclasses import dataclass, field


@dataclass
class Post:
    """One social post passed through the pipeline."""

    # Input & preprocessing fields (PDF p. 3 + Sample Excel / LLM JSON)
    post_id: str
    text: str = ""
    clean_text: str = ""
    group_id: str | None = None
    created_at: str | None = None
    retweet_id: str | None = None
    language: str | None = None
    author_bio: str | None = None

    # Pre-tagging outputs (PDF pp. 4, 9: drugs, MS flag, context hint, send_to_llm)
    pre_drugs: list[str] = field(default_factory=list)
    is_ms_term: bool = False
    has_context_hint: bool = False
    send_to_llm: bool = True

    # Classification & LLM output fields (PDF pp. 4-5 + prompt team JSON)
    is_ms_related: bool = False
    drugs_mentioned: list[str] = field(default_factory=list)
    speaker_voice: str | None = None
    primary_topic: str | int | None = None
    theme: str | None = None
    sentiment: str | None = None
    confidence: float | None = None
    reason: str = ""
    validation_issues: list[str] = field(default_factory=list)
    consolidated_theme: str | None = None
    theme_justification: str = ""

    # Post-processing & QA outputs (Step C)
    entity_bucket: str = ""
    needs_review: bool = False
    qa_status: str = ""
