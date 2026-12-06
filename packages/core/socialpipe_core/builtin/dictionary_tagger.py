"""Built-in dictionary-driven RuleTagger and rule-based Sentiment scorer."""

from __future__ import annotations

import re

from socialpipe_core.config.schema import DictionaryConfig, SentimentLexiconConfig
from socialpipe_ports.models import Post
from socialpipe_ports.tagging import TagResult


def _compile_phrase_pattern(term: str, case_sensitive: bool = False) -> re.Pattern[str]:
    escaped = re.escape(term.strip())
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(rf"(?<!\w){escaped}(?!\w)", flags)


class DictionaryRuleTagger:
    """Deterministic RuleTagger implementing Ocrevus & MS Social Listening rules."""

    def __init__(self, config: DictionaryConfig) -> None:
        self.config = config
        self._drug_patterns: list[tuple[str, list[re.Pattern[str]]]] = [
            (canonical, [_compile_phrase_pattern(alias) for alias in aliases])
            for canonical, aliases in config.drugs.items()
        ]
        self._strong_patterns = [
            _compile_phrase_pattern(term) for term in config.ms_detection.strong_terms
        ]
        prefix = re.escape(config.ms_detection.hashtag_prefix)
        self._hashtag_pattern = re.compile(rf"(?<!\w){prefix}[A-Za-z0-9_]*", re.IGNORECASE)
        self._exclusion_patterns = [
            _compile_phrase_pattern(excl) for excl in config.ms_detection.exclusions
        ]
        token = re.escape(config.ms_detection.standalone_uppercase_token)
        self._standalone_ms_pattern = re.compile(rf"(?<!\w){token}(?!\w)")
        self._weak_patterns = [
            _compile_phrase_pattern(term) for term in config.ms_detection.weak_terms
        ]
        self._hint_patterns = [
            (hint, _compile_phrase_pattern(hint)) for hint in config.slang_hints
        ]

    def tag(self, post: Post) -> TagResult:
        text = post.clean_text or post.raw_text

        # 1. Canonical drug dictionary
        matched_drugs: list[str] = []
        for canonical, patterns in self._drug_patterns:
            if any(p.search(text) for p in patterns):
                matched_drugs.append(canonical)

        # 2. Strong MS terms & #MS... hashtags
        strong_ms = any(p.search(text) for p in self._strong_patterns) or bool(
            self._hashtag_pattern.search(text)
        )

        # 3. Standalone uppercase "MS" after masking exclusion phrases
        masked_text = text
        had_exclusion = False
        for excl_pat in self._exclusion_patterns:
            if excl_pat.search(masked_text):
                had_exclusion = True
                masked_text = excl_pat.sub(" ", masked_text)
        standalone_ms = bool(self._standalone_ms_pattern.search(masked_text))

        # 4. Weak contextual terms (confirm MS only with a drug or strong MS term)
        weak_ms = any(p.search(text) for p in self._weak_patterns)
        ms_matched = strong_ms or standalone_ms or (weak_ms and (bool(matched_drugs) or strong_ms))

        # 5. Slang / context hints (retain for LLM judgement, do not tag as drug)
        matched_hints = [hint for hint, pat in self._hint_patterns if pat.search(text)]

        # 6. Certain-noise filter & programmatic reason
        send_to_llm = bool(matched_drugs or ms_matched or matched_hints)
        if send_to_llm:
            exclusion_reason = ""
        elif had_exclusion:
            exclusion_reason = "excluded_ms_phrase_only"
        else:
            exclusion_reason = "no_drug_no_ms_no_hint"

        return TagResult(
            drugs=matched_drugs,
            ms_matched=ms_matched,
            context_hints=matched_hints,
            send_to_llm=send_to_llm,
            exclusion_reason=exclusion_reason,
        )


class RuleSentimentScorer:
    """Deterministic lexicon-based sentiment scorer for Phase 1."""

    def __init__(self, lexicon: SentimentLexiconConfig) -> None:
        # Sort longest-first so multi-word phrases like "no relapses" match before single words
        self._pos = [
            _compile_phrase_pattern(w)
            for w in sorted(lexicon.positive, key=len, reverse=True)
        ]
        self._neg = [
            _compile_phrase_pattern(w)
            for w in sorted(lexicon.negative, key=len, reverse=True)
        ]
        neg_words = "|".join(re.escape(w.strip()) for w in lexicon.negation_words if w.strip())
        self._negation_re = (
            re.compile(rf"(?<!\w)(?:{neg_words})\s+(?:\w+\s+){{0,1}}$", re.IGNORECASE)
            if neg_words
            else None
        )

    def score(self, text: str) -> str:
        """Return Positive, Negative, Mixed, or Neutral based on matched lexicon terms."""
        pos_hits = 0
        neg_hits = 0

        for pat in self._pos:
            for m in pat.finditer(text):
                prefix = text[max(0, m.start() - 20) : m.start()]
                if self._negation_re and self._negation_re.search(prefix) and not pat.pattern.startswith("(?<!\\w)no\\ "):
                    neg_hits += 1
                else:
                    pos_hits += 1

        for pat in self._neg:
            for m in pat.finditer(text):
                prefix = text[max(0, m.start() - 20) : m.start()]
                if self._negation_re and self._negation_re.search(prefix):
                    pos_hits += 1
                else:
                    neg_hits += 1

        if pos_hits > 0 and neg_hits > 0:
            return "Mixed"
        if pos_hits > 0:
            return "Positive"
        if neg_hits > 0:
            return "Negative"
        return "Neutral"
