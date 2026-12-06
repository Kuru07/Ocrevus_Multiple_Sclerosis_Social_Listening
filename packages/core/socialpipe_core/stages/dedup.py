"""Stage 4: Global group-based deduplication key generation."""

from __future__ import annotations

import hashlib

from socialpipe_ports.cleaning import DedupStrategy
from socialpipe_ports.models import Post


class LowercaseSha256DedupStrategy:
    """Computes SHA-256 over lowercased, whitespace-trimmed cleaned text."""

    def key(self, post: Post) -> str:
        normalized = (post.clean_text or post.raw_text).lower().strip()
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def assign_dedup_keys(posts: list[Post], strategy: DedupStrategy) -> list[Post]:
    """Populate Post.dedup_key for each surviving post in a batch."""
    for post in posts:
        post.dedup_key = strategy.key(post)
    return posts
