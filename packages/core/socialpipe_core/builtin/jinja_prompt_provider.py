import json
from pathlib import Path

from socialpipe_ports.classify import PromptProvider
from socialpipe_ports.models import Post


class PromptTemplateProvider(PromptProvider):
    """Builds prompts by injecting a JSON batch of posts into classify.md."""

    def __init__(
        self,
        template: str,
        placeholder: str = "<<POSTS_JSON>>",
        max_text_chars: int = 2000,
    ) -> None:
        if placeholder not in template:
            raise ValueError(f"Template is missing placeholder {placeholder!r}")
        self.template = template
        self.placeholder = placeholder
        self.max_text_chars = max_text_chars

    @classmethod
    def from_file(
        cls,
        path: str | Path,
        placeholder: str = "<<POSTS_JSON>>",
        max_text_chars: int = 2000,
    ) -> "PromptTemplateProvider":
        """Load a Markdown prompt template from disk."""
        template = Path(path).read_text(encoding="utf-8")
        return cls(
            template=template,
            placeholder=placeholder,
            max_text_chars=max_text_chars,
        )

    def trim_text(self, text: str) -> str:
        """Shorten oversized posts while keeping the opening and closing context."""
        if len(text) <= self.max_text_chars:
            return text
        head = text[:1200]
        tail = text[-300:]
        return f"{head} ... {tail}"

    def build_post_payload(self, post: Post) -> dict:
        """Build the exact {'id', 'text', 'pre_drugs'} object expected by prompt_v2."""
        text = post.clean_text if post.clean_text else post.raw_text
        return {
            "id": post.post_id,
            "text": self.trim_text(text),
            "pre_drugs": list(post.pre_drugs),
        }

    def render(self, posts: list[Post]) -> str:
        """Render the full prompt for one batch of posts."""
        payloads = [self.build_post_payload(post) for post in posts]
        posts_json = json.dumps(payloads, ensure_ascii=False, indent=2)
        return self.template.replace(self.placeholder, posts_json)
