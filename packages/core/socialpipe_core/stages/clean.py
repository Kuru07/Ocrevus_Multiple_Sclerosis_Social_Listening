"""Stage 1/2: Empty message removal and deterministic text cleaning."""

from __future__ import annotations

from socialpipe_ports.cleaning import CleanStep
from socialpipe_ports.models import FilterAuditRecord, Post


def filter_and_clean_posts(
    posts: list[Post], clean_steps: list[CleanStep]
) -> tuple[list[Post], list[FilterAuditRecord]]:
    """Remove null/empty/whitespace-only posts and populate Post.clean_text."""
    kept: list[Post] = []
    audit: list[FilterAuditRecord] = []

    for post in posts:
        if not post.raw_text or not post.raw_text.strip():
            audit.append(
                FilterAuditRecord(
                    source_row=post.source_row,
                    post_id=post.post_id,
                    filter_stage="empty_message",
                    reason="null_empty_or_whitespace",
                )
            )
            continue

        cleaned = post.raw_text
        for step in clean_steps:
            cleaned = step.apply(cleaned)
        post.clean_text = cleaned
        kept.append(post)

    return kept, audit
