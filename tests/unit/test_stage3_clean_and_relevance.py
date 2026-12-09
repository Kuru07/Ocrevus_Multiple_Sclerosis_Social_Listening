"""Unit tests for Stage 3: Empty removal, text cleaning, and Ocrevus/MS relevance."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for pkg in ("packages/ports", "packages/core", "packages/adapters"):
    sys.path.insert(0, str(ROOT / pkg))

from socialpipe_core.builtin.clean_steps import build_clean_steps
from socialpipe_core.builtin.dictionary_tagger import (
    DictionaryRuleTagger,
    RuleSentimentScorer,
)
from socialpipe_core.builtin.yaml_router import YamlRouter
from socialpipe_core.config.loader import load_pack_from_dir
from socialpipe_core.stages.clean import filter_and_clean_posts
from socialpipe_core.stages.pretag import tag_and_route_posts
from socialpipe_ports.models import Post


def _make_post(post_id: str, text: str, row: int = 2) -> Post:
    return Post(source_row=row, post_id=post_id, raw_text=text, raw_row={"Message": text})


class TestStage3CleanAndRelevance(unittest.TestCase):
    def setUp(self) -> None:
        pack = load_pack_from_dir(ROOT / "packs" / "ms-ocrevus")
        self.steps = build_clean_steps(pack.pipeline.phase1.cleaning_steps)
        self.tagger = DictionaryRuleTagger(pack.dictionary)
        self.router = YamlRouter(pack.routing)
        self.sentiment = RuleSentimentScorer(pack.dictionary.sentiment_lexicon)

    def test_empty_and_whitespace_removed_but_hashtag_and_emoji_kept(self) -> None:
        posts = [
            _make_post("1", "", row=2),
            _make_post("2", "   \t\n  ", row=3),
            _make_post("3", "#MultipleSclerosis", row=4),
            _make_post("4", "💪🧠", row=5),
        ]
        kept, audit = filter_and_clean_posts(posts, self.steps)
        self.assertEqual([p.post_id for p in kept], ["3", "4"])
        self.assertEqual(len(audit), 2)
        self.assertEqual(audit[0].filter_stage, "empty_message")
        self.assertEqual(audit[0].source_row, 2)
        self.assertEqual(kept[0].clean_text, "#MultipleSclerosis")
        self.assertEqual(kept[1].clean_text, "💪🧠")

    def test_cleaning_rules_preserve_hashtags_and_emojis(self) -> None:
        p = _make_post(
            "10",
            "RT @MS_Gaming: Starting @OcrevusNews   Ocrevus today! 💪 #MSWarrior https://t.co/xyz",
        )
        kept, _ = filter_and_clean_posts([p], self.steps)
        self.assertEqual(kept[0].clean_text, "Starting Ocrevus today! 💪 #MSWarrior")

    def test_drug_aliases_and_strong_weak_ms_terms(self) -> None:
        cases = [
            ("d1", "Switching to Zunovo next month", True, ["Ocrevus"]),
            ("d2", "ofatumumab has been great", True, ["Kesimpta"]),
            ("d3", "ublituximab infusion", True, ["Briumvi"]),
            ("m1", "Living with RRMS is tough", True, []),
            ("m2", "My #MSWarrior journey", True, []),
            ("w1", "New lesions on my MRI", False, []),  # weak term alone -> noise
            ("w2", "New lesions while on Kesimpta", True, ["Kesimpta"]),  # weak + drug -> keep
            ("w3", "CIS before multiple sclerosis", True, []),  # weak + strong -> keep
        ]
        for pid, text, expected_keep, expected_drugs in cases:
            p = _make_post(pid, text)
            cleaned, _ = filter_and_clean_posts([p], self.steps)
            tagged, _ = tag_and_route_posts(cleaned, self.tagger, self.router, self.sentiment)
            self.assertEqual(tagged[0].send_to_llm, expected_keep, msg=f"Failed on {pid}: {text}")
            if expected_keep:
                self.assertEqual(tagged[0].pre_drugs, expected_drugs, msg=f"Drugs mismatch on {pid}")

    def test_standalone_uppercase_ms_and_exclusions(self) -> None:
        cases = [
            ("s1", "Diagnosed with MS, starting treatment", True, ""),
            ("s2", "Living with (MS) is hard", True, ""),
            ("s3", "Ms. Smith went to the store", False, "no_entity_no_domain_no_hint"),
            ("s4", "Latency was 20 ms yesterday", False, "no_entity_no_domain_no_hint"),
            ("s5", "MSFT stock is up", False, "no_entity_no_domain_no_hint"),
            ("e1", "Joining a call on MS Teams now", False, "excluded_domain_phrase_only"),
            ("e2", "Watching MSNBC tonight", False, "excluded_domain_phrase_only"),
            ("e3", "Completed my Master of Science degree", False, "excluded_domain_phrase_only"),
            ("e4", "My MS Teams call about Ocrevus", True, ""),
        ]
        for pid, text, expected_keep, expected_reason in cases:
            p = _make_post(pid, text)
            cleaned, _ = filter_and_clean_posts([p], self.steps)
            tagged, audit = tag_and_route_posts(cleaned, self.tagger, self.router, self.sentiment)
            self.assertEqual(tagged[0].send_to_llm, expected_keep, msg=f"Failed on {pid}: {text}")
            self.assertEqual(tagged[0].noise_reason, expected_reason)
            if not expected_keep:
                self.assertEqual(audit[0].filter_stage, "irrelevant_noise")
                self.assertEqual(tagged[0].entity_bucket, "Noise")

    def test_context_hints_and_entity_bucket_and_sentiment(self) -> None:
        for pid, text in [
            ("h1", "Getting my 6-month infusion tomorrow"),
            ("h2", "Switched to a monthly shot"),
            ("h3", "Waiting on my JCV test results"),
        ]:
            p = _make_post(pid, text)
            cleaned, _ = filter_and_clean_posts([p], self.steps)
            tagged, _ = tag_and_route_posts(cleaned, self.tagger, self.router, self.sentiment)
            self.assertTrue(tagged[0].send_to_llm, msg=f"Hint dropped: {text}")
            self.assertEqual(tagged[0].pre_drugs, [])
            self.assertTrue(tagged[0].context_hints)

        # Verify Entity Bucket and Sentiment rules
        p_pos = _make_post("p1", "Ocrevus is working well and I feel great")
        p_neg = _make_post("p2", "Ocrevus and Kesimpta side effects and fatigue are awful")
        p_gen = _make_post("p3", "Multiple sclerosis awareness")
        cleaned, _ = filter_and_clean_posts([p_pos, p_neg, p_gen], self.steps)
        tagged, _ = tag_and_route_posts(cleaned, self.tagger, self.router, self.sentiment)
        self.assertEqual((tagged[0].entity_bucket, tagged[0].sentiment), ("Ocrevus Only", "Positive"))
        self.assertEqual((tagged[1].entity_bucket, tagged[1].sentiment), ("Ocrevus vs. Competitor", "Negative"))
        self.assertEqual((tagged[2].entity_bucket, tagged[2].sentiment), ("General MS (No Drug)", "Neutral"))


if __name__ == "__main__":
    unittest.main()
