"""Prompt template provider supporting static and pack-driven templates."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from socialpipe_core.config.schema import PackConfig
from socialpipe_ports.classify import PromptProvider
from socialpipe_ports.models import Post


def _render_pack_placeholders(template: str, pack: PackConfig | None) -> str:
    """Substitute pack-derived taxonomy and entity variables when present."""
    if pack is None:
        return template

    topics_table = "\n".join(
        f"{t.id}. {t.name}" for t in pack.taxonomy.topics
    )
    speakers_list = " | ".join(pack.taxonomy.speaker_voices)
    sentiments_list = " | ".join(pack.taxonomy.sentiments)
    drugs_list = ", ".join(pack.dictionary.drugs.keys())

    replacements = {
        "{{ domain_name }}": pack.taxonomy.domain_name,
        "{{ primary_brand }}": pack.routing.primary_brand,
        "{{ domain_label }}": pack.routing.domain_label,
        "{{ taxonomy.topics_table }}": topics_table,
        "{{ taxonomy.speakers_list }}": speakers_list,
        "{{ taxonomy.sentiments_list }}": sentiments_list,
        "{{ non_relevant_reason_prefix }}": pack.taxonomy.non_relevant_reason_prefix,
        "{{ non_relevant_topic_label }}": pack.taxonomy.non_relevant_topic_label,
        "{{ drugs_list }}": drugs_list,
    }
    rendered = template
    for token, value in replacements.items():
        if token in rendered:
            rendered = rendered.replace(token, value)
    return rendered


class PromptTemplateProvider(PromptProvider):
    """Builds prompts by rendering pack context and injecting JSON post batches."""

    def __init__(
        self,
        template: str,
        placeholder: str = "<<POSTS_JSON>>",
        max_text_chars: int = 2000,
        pack: PackConfig | None = None,
        payload_fields: tuple[str, ...] = ("id", "text", "pre_drugs"),
    ) -> None:
        resolved_placeholder = placeholder
        if resolved_placeholder not in template:
            if "{{ posts_json }}" in template:
                resolved_placeholder = "{{ posts_json }}"
            else:
                raise ValueError(f"Template is missing placeholder {placeholder!r}")

        self.raw_template = template
        self.template = _render_pack_placeholders(template, pack)
        self.placeholder = resolved_placeholder
        self.max_text_chars = max_text_chars
        self.payload_fields = tuple(payload_fields)

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        placeholder: str = "<<POSTS_JSON>>",
        max_text_chars: int = 2000,
        pack: PackConfig | None = None,
        payload_fields: tuple[str, ...] = ("id", "text", "pre_drugs"),
    ) -> "PromptTemplateProvider":
        """Load a Markdown prompt template from disk."""
        template = Path(path).read_text(encoding="utf-8")
        return cls(
            template=template,
            placeholder=placeholder,
            max_text_chars=max_text_chars,
            pack=pack,
            payload_fields=payload_fields,
        )

    def trim_text(self, text: str) -> str:
        """Shorten oversized posts while keeping the opening and closing context."""
        if len(text) <= self.max_text_chars:
            return text
        head = text[:1200]
        tail = text[-300:]
        return f"{head} ... {tail}"

    def build_post_payload(self, post: Post) -> dict[str, Any]:
        """Build the per-post JSON object injected into the prompt."""
        text = post.clean_text if post.clean_text else post.raw_text
        available: dict[str, Any] = {
            "id": post.post_id,
            "text": self.trim_text(text),
            "pre_drugs": list(post.pre_drugs),
            "context_hints": list(post.context_hints),
            "entity_bucket": post.entity_bucket,
        }
        return {
            field: available[field]
            for field in self.payload_fields
            if field in available
        }

    def render(self, posts: list[Post]) -> str:
        """Render the full prompt for one batch of posts."""
        payloads = [self.build_post_payload(post) for post in posts]
        posts_json = json.dumps(payloads, ensure_ascii=False, indent=2)
        return self.template.replace(self.placeholder, posts_json)
