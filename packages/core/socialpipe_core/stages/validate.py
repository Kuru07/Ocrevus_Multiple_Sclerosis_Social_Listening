from pathlib import Path
import yaml

from socialpipe_ports.models import Post
from socialpipe_ports.validation import Rule


class AllowedValuesRule(Rule):
    """Checks that speaker, sentiment, topic, and drug names are in allowed lists."""

    def __init__(
        self,
        allowed_topics: set,
        allowed_speakers: set[str],
        allowed_sentiments: set[str],
        allowed_drugs: set[str],
    ) -> None:
        self.allowed_topics = allowed_topics
        self.allowed_speakers = allowed_speakers
        self.allowed_sentiments = allowed_sentiments
        self.allowed_drugs = allowed_drugs

    @classmethod
    def from_yaml(cls, taxonomy_path: str | Path) -> "AllowedValuesRule":
        """Load allowed topics, speakers, sentiments, and canonical drugs from taxonomy.yaml."""
        text = Path(taxonomy_path).read_text(encoding="utf-8")
        data = yaml.safe_load(text) or {}

        allowed_topics: set = set()
        for topic in data.get("topics", []):
            if "id" in topic:
                allowed_topics.add(topic["id"])
            if "name" in topic:
                allowed_topics.add(topic["name"])
            for alias in topic.get("aliases", []):
                allowed_topics.add(alias)

        allowed_speakers = set(data.get("speaker_voices", []))
        allowed_sentiments = set(data.get("sentiments", []))
        allowed_drugs = set(data.get("canonical_drugs", []))

        return cls(
            allowed_topics=allowed_topics,
            allowed_speakers=allowed_speakers,
            allowed_sentiments=allowed_sentiments,
            allowed_drugs=allowed_drugs,
        )

    def check(self, post: Post) -> list[str]:
        """Return errors for any field value outside the allowed taxonomy."""
        errors: list[str] = []

        if post.speaker_voice is not None and post.speaker_voice not in self.allowed_speakers:
            errors.append(f"invalid speaker_voice: {post.speaker_voice}")

        if post.sentiment and post.sentiment not in self.allowed_sentiments:
            errors.append(f"invalid sentiment: {post.sentiment}")

        if post.primary_topic is not None and post.primary_topic not in self.allowed_topics:
            errors.append(f"invalid primary_topic: {post.primary_topic}")

        drugs = post.drugs_mentioned if post.drugs_mentioned else post.pre_drugs
        for drug in drugs:
            if drug not in self.allowed_drugs:
                errors.append(f"non-canonical drug: {drug}")

        return errors


class Topic11Rule(Rule):
    """Checks that MS relevance is False if and only if primary_topic is Topic 11."""

    def __init__(self, noise_topics: set | None = None) -> None:
        if noise_topics is None:
            self.noise_topics = {11, "Non-MS / Noise", "Noise"}
        else:
            self.noise_topics = noise_topics

    def check(self, post: Post) -> list[str]:
        """Check consistency between MS relevance (ms_matched / is_ms_related) and Topic 11."""
        if post.primary_topic is None:
            return []

        is_ms = bool(post.ms_matched or post.is_ms_related)
        is_noise_topic = post.primary_topic in self.noise_topics

        if not is_ms and not is_noise_topic:
            return ["MS relevance is False so primary_topic must be Topic 11"]

        if is_ms and is_noise_topic:
            return ["primary_topic cannot be Topic 11 when post is MS-related"]

        return []


class PreDrugMismatchRule(Rule):
    """Flags posts where pre-tagger found a drug that LLM drugs_mentioned left out."""

    def check(self, post: Post) -> list[str]:
        """Return warnings when drugs_mentioned is populated and drops a pre_drug."""
        if not post.send_to_llm or not post.drugs_mentioned:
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
