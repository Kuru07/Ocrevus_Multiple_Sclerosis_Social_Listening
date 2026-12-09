"""Stage 3: Deterministic rule tagging, Entity Bucket routing, and Sentiment scoring."""

from __future__ import annotations

from socialpipe_core.builtin.dictionary_tagger import RuleSentimentScorer
from socialpipe_ports.models import FilterAuditRecord, Post
from socialpipe_ports.routing import Router
from socialpipe_ports.tagging import RuleTagger


def tag_and_route_posts(
    posts: list[Post],
    tagger: RuleTagger,
    router: Router,
    sentiment_scorer: RuleSentimentScorer,
) -> tuple[list[Post], list[FilterAuditRecord]]:
    """Run deterministic rule tagging, routing, and sentiment; retain all posts for dedup."""
    audit: list[FilterAuditRecord] = []

    for post in posts:
        result = tagger.tag(post)
        post.pre_drugs = result.drugs
        post.domain_matched = result.domain_matched
        post.context_hints = result.context_hints
        post.send_to_llm = result.send_to_llm
        post.noise_reason = result.exclusion_reason
        post.entity_bucket = router.route(post)
        post.sentiment = sentiment_scorer.score(post.clean_text or post.raw_text)

        if not result.send_to_llm:
            audit.append(
                FilterAuditRecord(
                    source_row=post.source_row,
                    post_id=post.post_id,
                    filter_stage="irrelevant_noise",
                    reason=result.exclusion_reason or "certain_noise",
                )
            )

    return posts, audit
