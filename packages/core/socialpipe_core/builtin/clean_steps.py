"""Built-in deterministic text cleaning steps (preserving hashtags and emojis)."""

from __future__ import annotations

import re

from socialpipe_ports.cleaning import CleanStep

_RT_PREFIX_RE = re.compile(r"^\s*RT\s+@[A-Za-z0-9_]+:?\s*", re.IGNORECASE)
_URL_RE = re.compile(
    r"(?:https?://\S+|(?:www\.|t\.co/|x\.com/|pic\.x\.com/)\S+)",
    re.IGNORECASE,
)
_USERNAME_RE = re.compile(r"(?<![A-Za-z0-9_])@[A-Za-z0-9_]+")
_WHITESPACE_RE = re.compile(r"\s+")


class RemoveRtPrefixStep:
    """Remove leading 'RT @user:' or 'RT @user' prefix."""

    name = "remove_rt_prefix"

    def apply(self, text: str) -> str:
        return _RT_PREFIX_RE.sub("", text)


class RemoveUrlsStep:
    """Remove HTTP(S) and short-link URLs (t.co, x.com, pic.x.com)."""

    name = "remove_urls"

    def apply(self, text: str) -> str:
        return _URL_RE.sub("", text)


class RemoveUsernamesStep:
    """Remove @username handles to prevent handle-based false positives."""

    name = "remove_usernames"

    def apply(self, text: str) -> str:
        return _USERNAME_RE.sub("", text)


class CollapseWhitespaceStep:
    """Collapse repeated whitespace to single spaces while preserving hashtags and emojis."""

    name = "collapse_whitespace"

    def apply(self, text: str) -> str:
        return _WHITESPACE_RE.sub(" ", text).strip()


BUILTIN_CLEAN_STEPS: dict[str, CleanStep] = {
    "remove_rt_prefix": RemoveRtPrefixStep(),
    "remove_urls": RemoveUrlsStep(),
    "remove_usernames": RemoveUsernamesStep(),
    "collapse_whitespace": CollapseWhitespaceStep(),
}


def build_clean_steps(step_names: list[str]) -> list[CleanStep]:
    """Resolve ordered list of CleanStep instances from config names."""
    steps: list[CleanStep] = []
    for name in step_names:
        if name not in BUILTIN_CLEAN_STEPS:
            raise ValueError(f"Unknown cleaning step: {name!r}")
        steps.append(BUILTIN_CLEAN_STEPS[name])
    return steps
