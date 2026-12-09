from pathlib import Path
import yaml

from socialpipe_ports.models import Post
from socialpipe_ports.validation import Rule


def _has_llm_output(post: Post) -> bool:
    """Return True when a post has LLM output (via send_to_llm or classify_all)."""
    return bool(
        post.send_to_llm
        or post.is_relevant
        or post.primary_topic not in (None, "")
        or post.confidence is not None
        or post.reason
        or post.entity_sentiments
    )


class AllowedValuesRule(Rule):
    """Checks that speaker, sentiment, topic, and entity names are in allowed lists."""

    def __init__(
        self,
        allowed_topics: set,
        allowed_speakers: set[str],
        allowed_sentiments: set[str],
        allowed_drugs: set[str],
        non_ms_label: str = "Non-Domain / Noise",
        *,
        non_relevant_label: str | None = None,
        entity_not_mentioned_label: str = "Not Mentioned",
    ) -> None:
        self.allowed_topics = allowed_topics
        self.allowed_speakers = allowed_speakers
        self.allowed_sentiments = allowed_sentiments
        self.allowed_drugs = allowed_drugs
        self.non_relevant_label = (
            non_relevant_label if non_relevant_label is not None else non_ms_label
        )
        self.entity_not_mentioned_label = entity_not_mentioned_label
        self.allowed_entity_sentiments = set(allowed_sentiments)
        if entity_not_mentioned_label:
            self.allowed_entity_sentiments.add(entity_not_mentioned_label)

    @property
    def non_ms_label(self) -> str:
        """Backward-compatible alias for non_relevant_label."""
        return self.non_relevant_label

    @classmethod
    def from_yaml(
        cls,
        taxonomy_path: str | Path,
        dictionary_path: str | Path | None = None,
    ) -> "AllowedValuesRule":
        """Load allowed topics/speakers/sentiments from taxonomy.yaml and drugs from dictionary.yaml."""
        tax_path = Path(taxonomy_path)
        text = tax_path.read_text(encoding="utf-8")
        data = yaml.safe_load(text) or {}

        allowed_topics: set = set()
        for topic in data.get("topics", []):
            topic_id = topic.get("id")
            topic_name = topic.get("name")
            if topic_id is not None:
                allowed_topics.add(topic_id)
            if topic_name:
                allowed_topics.add(topic_name)
                if topic_id is not None:
                    allowed_topics.add(f"{topic_id}. {topic_name}")
            for alias in topic.get("aliases", []):
                allowed_topics.add(alias)
                if topic_id is not None:
                    allowed_topics.add(f"{topic_id}. {alias}")

        allowed_speakers = set(data.get("speaker_voices", []))
        allowed_sentiments = set(data.get("sentiments", []))

        dict_path = (
            Path(dictionary_path)
            if dictionary_path is not None
            else tax_path.with_name("dictionary.yaml")
        )
        if dict_path.is_file():
            dict_data = yaml.safe_load(dict_path.read_text(encoding="utf-8")) or {}
            allowed_drugs = set((dict_data.get("drugs") or {}).keys())
        else:
            allowed_drugs = set(data.get("canonical_drugs", []))

        non_relevant_label = str(
            data.get("non_relevant_topic_label")
            or data.get("non_ms_topic_label")
            or "Non-Domain / Noise"
        )
        entity_not_mentioned_label = str(
            data.get("entity_sentiment_not_mentioned_value") or "Not Mentioned"
        )

        return cls(
            allowed_topics=allowed_topics,
            allowed_speakers=allowed_speakers,
            allowed_sentiments=allowed_sentiments,
            allowed_drugs=allowed_drugs,
            non_relevant_label=non_relevant_label,
            entity_not_mentioned_label=entity_not_mentioned_label,
        )

    def check(self, post: Post) -> list[str]:
        """Return errors for any field value outside the allowed taxonomy."""
        if not _has_llm_output(post) or not post.is_relevant:
            return []

        errors: list[str] = []

        if post.speaker_voice is not None and post.speaker_voice not in self.allowed_speakers:
            errors.append(f"invalid speaker_voice: {post.speaker_voice}")

        if post.entity_sentiments:
            for target_key, target_val in post.entity_sentiments.items():
                if target_val and target_val not in self.allowed_entity_sentiments:
                    errors.append(f"invalid {target_key}: {target_val}")
        elif post.sentiment not in self.allowed_sentiments:
            errors.append(f"invalid sentiment: {post.sentiment}")

        if post.sentiment and post.sentiment not in self.allowed_sentiments:
            msg = f"invalid sentiment: {post.sentiment}"
            if msg not in errors:
                errors.append(msg)

        if post.primary_topic not in (None, "") and post.primary_topic not in self.allowed_topics:
            errors.append(f"invalid primary_topic: {post.primary_topic}")

        drugs = post.drugs_mentioned if post.drugs_mentioned else post.pre_drugs
        for drug in drugs:
            if drug not in self.allowed_drugs:
                errors.append(f"non-canonical drug: {drug}")

        return errors


class RelevanceContractRule(Rule):
    """Checks consistency between post.is_relevant and LLM classification fields."""

    def __init__(
        self,
        noise_labels: set | None = None,
        reason_prefix: str = "Not MS-related",
    ) -> None:
        if noise_labels is None:
            self.noise_labels = {"", None, "Non-Domain / Noise", "Non-MS / Noise", "Noise"}
        else:
            self.noise_labels = noise_labels
        self.reason_prefix = reason_prefix.strip() or "Not domain-related"

    @classmethod
    def from_yaml(cls, taxonomy_path: str | Path) -> "RelevanceContractRule":
        """Load non-relevant topic label and reason prefix from taxonomy.yaml."""
        data = yaml.safe_load(Path(taxonomy_path).read_text(encoding="utf-8")) or {}
        non_rel_topic = str(
            data.get("non_relevant_topic_label")
            or data.get("non_ms_topic_label")
            or "Non-Domain / Noise"
        )
        prefix = str(data.get("non_relevant_reason_prefix") or "Not MS-related")
        return cls(
            noise_labels={"", None, non_rel_topic, "Noise"},
            reason_prefix=prefix,
        )

    def check(self, post: Post) -> list[str]:
        """Verify non-relevant posts leave fields blank and relevant posts fill topic."""
        if not _has_llm_output(post):
            return []

        errors: list[str] = []
        reason_lower = post.reason.strip().lower()
        prefix_lower = self.reason_prefix.lower()
        reason_is_non_relevant = reason_lower.startswith(prefix_lower) or (
            reason_lower.startswith("not domain-related")
        )

        if not post.is_relevant:
            if post.speaker_voice not in (None, ""):
                errors.append("Non-relevant post must have blank speaker_voice")
            if post.primary_topic not in self.noise_labels:
                errors.append("Non-relevant post must have blank or noise primary_topic")
            if post.sentiment not in (None, ""):
                errors.append("Non-relevant post must have blank sentiment")
            if any(v not in (None, "") for v in post.entity_sentiments.values()):
                errors.append("Non-relevant post must have blank entity_sentiments")
            if post.confidence is not None:
                errors.append("Non-relevant post must have confidence=None")
            if post.reason and not reason_is_non_relevant:
                errors.append(
                    f"Non-relevant post reason must start with '{self.reason_prefix}.'"
                )
            return errors

        if post.primary_topic in self.noise_labels:
            errors.append("Relevant post must have a valid primary_topic")
        if reason_is_non_relevant:
            errors.append(
                f"Relevant post cannot have a '{self.reason_prefix}.' reason"
            )

        return errors


MsRelevanceRule = RelevanceContractRule


class PreDrugMismatchRule(Rule):
    """Flags posts where pre-tagger found a drug that LLM drugs_mentioned left out."""

    def check(self, post: Post) -> list[str]:
        """Return warnings when drugs_mentioned is populated and drops a pre_drug."""
        if not _has_llm_output(post) or not post.drugs_mentioned:
            return []

        warnings: list[str] = []
        for drug in post.pre_drugs:
            if drug not in post.drugs_mentioned:
                warnings.append(f"pre_drug missing from drugs_mentioned: {drug}")
        return warnings


def run_validate(posts: list[Post], rules: list[Rule]) -> list[Post]:
    """Run all validation rules on every post and append issues to validation_issues."""
    for post in posts:
        for rule in rules:
            for issue in rule.check(post):
                if issue not in post.validation_issues:
                    post.validation_issues.append(issue)
    return posts
