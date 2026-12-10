"""Explicit, domain-agnostic configuration for the built-in SOV theme engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Any, Iterable


DEFAULT_CONTEXT_TIERS: tuple[tuple[int, int], ...] = (
    (32768, 0),
    (49152, 6),
    (65536, 10),
    (98304, 20),
    (131072, 30),
)


@dataclass
class SovConfig:
    """Explicit runtime configuration passed through all `sov_engine` modules."""

    domain_name: str = "Domain"
    primary_brand: str = ""
    sheet: str = "Unique Posts"
    id_col: str = "Post ID"
    text_col: str = "Message"
    text_col_fallbacks: tuple[str, ...] = ("Cleaned Post Content", "Message")
    topic_col: str = "topics"
    topic_aliases: dict[str, str] = field(default_factory=dict)
    skip_topic_words: tuple[str, ...] = ("non-domain", "noise")
    min_words_to_cluster: int = 5

    embed_repo: str = "Qwen/Qwen3-Embedding-4B-GGUF"
    embed_file: str = "Qwen3-Embedding-4B-Q5_K_M.gguf"
    embed_instruction: str = ""

    llm_repo: str = "unsloth/gemma-4-E4B-it-GGUF"
    llm_file: str = "gemma-4-E4B-it-Q4_K_M.gguf"
    llm_ctx: int = field(default_factory=lambda: int(os.environ.get("SOV_LLM_CTX", 131072)))
    llm_thinking: bool = field(default_factory=lambda: os.environ.get("SOV_LLM_THINKING", "1") != "0")
    llm_thinking_budget: int = field(
        default_factory=lambda: int(os.environ.get("SOV_LLM_THINKING_BUDGET", 8192))
    )
    llm_max_output: int = 1024
    llm_cpu_ffn_layers: str | None = field(
        default_factory=lambda: os.environ.get("SOV_LLM_CPU_FFN_LAYERS")
    )
    context_tiers: tuple[tuple[int, int], ...] = DEFAULT_CONTEXT_TIERS

    llama_server: str = field(default_factory=lambda: os.environ.get("LLAMA_SERVER", "llama-server"))
    port: int = field(default_factory=lambda: int(os.environ.get("SOV_PORT", 8091)))
    cache_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("SOV_CACHE_DIR", Path.cwd() / ".sov_cache"))
    )
    models_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("SOV_MODELS_DIR", Path.cwd() / ".sov_models"))
    )
    output_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("SOV_OUTPUT_DIR", Path.cwd() / "output"))
    )

    system_prompt: str = ""
    naming_examples: str = ""
    merge_examples: str = ""

    def resolved_embed_instruction(self) -> str:
        """Return embedding prompt instruction tailored to `domain_name`."""
        if self.embed_instruction.strip():
            return self.embed_instruction
        return (
            "Instruct: Identify the main claim, topic or theme of the given social media post "
            f"about {self.domain_name}\nQuery: "
        )

    def resolved_system_prompt(self) -> str:
        """Return system prompt tailored to `domain_name` and optional `primary_brand`."""
        if self.system_prompt.strip():
            return self.system_prompt
        brand_clause = f" for a brand team ({self.primary_brand})" if self.primary_brand else ""
        return (
            f"You are a social listening analyst preparing a share of voice report on online "
            f"conversation about {self.domain_name}{brand_clause}. "
            "Read posts carefully and describe what people are actually saying. Don't judge "
            "whether claims are true; just name them accurately. Answer in English."
        )

    def resolved_naming_examples(self) -> str:
        """Return domain-neutral or pack-supplied examples for cluster theme naming."""
        if self.naming_examples.strip():
            return self.naming_examples
        brand_ex = self.primary_brand or "the product"
        return (
            f"Name the actual claim, product, person, event or concern, for example "
            f"'{brand_ex} dosing schedule delays' rather than 'Treatment experience', or "
            f"'Coverage denial appeals for {brand_ex}' rather than 'Cost issues'. "
            f"Don't use generic names like '{self.domain_name} discussion', "
            f"'User experiences' or 'General feedback', and don't just repeat the parent topic."
        )

    def resolved_merge_examples(self) -> str:
        """Return domain-neutral or pack-supplied examples for cluster merge rules."""
        if self.merge_examples.strip():
            return self.merge_examples
        return (
            "For example 'Product X causes skin rash' and 'allergic rash after taking Product X' "
            "are the same theme: both describe the same adverse reaction. Posts that refute a "
            "claim belong with the claim.\n"
            "Count it as different when the core claim or subject differs, even if related. "
            "For example 'Product X causes skin rash' and 'Product X infusion scheduling delays' "
            "are different themes, and so are 'Product X causes skin rash' and "
            "'general distrust of regulators'."
        )


def build_sov_config(
    *,
    domain_name: str | None = None,
    primary_brand: str | None = None,
    sheet: str | None = None,
    id_column: str | None = None,
    text_columns: Iterable[str] | None = None,
    topic_column: str | None = None,
    topic_aliases: dict[str, str] | None = None,
    skip_topic_words: Iterable[str] | None = None,
    min_words_to_cluster: int | None = None,
    embed_instruction: str | None = None,
    system_prompt: str | None = None,
    naming_examples: str | None = None,
    merge_examples: str | None = None,
    cache_dir: str | Path | None = None,
    models_dir: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> SovConfig:
    """Construct a `SovConfig` cleanly from pack/orchestrator settings."""
    cfg = SovConfig()
    if domain_name:
        cfg.domain_name = domain_name
    if primary_brand is not None:
        cfg.primary_brand = primary_brand
    if sheet:
        cfg.sheet = sheet
    if id_column:
        cfg.id_col = id_column
    if text_columns:
        cols = [str(c).strip() for c in text_columns if str(c).strip()]
        if cols:
            cfg.text_col = cols[0]
            cfg.text_col_fallbacks = tuple(cols)
    if topic_column:
        cfg.topic_col = topic_column
    if topic_aliases:
        cfg.topic_aliases = dict(topic_aliases)
    if skip_topic_words:
        words = tuple(str(w).strip().lower() for w in skip_topic_words if str(w).strip())
        if words:
            cfg.skip_topic_words = words
    if min_words_to_cluster is not None:
        cfg.min_words_to_cluster = max(1, int(min_words_to_cluster))
    if embed_instruction:
        cfg.embed_instruction = embed_instruction
    if system_prompt:
        cfg.system_prompt = system_prompt
    if naming_examples:
        cfg.naming_examples = naming_examples
    if merge_examples:
        cfg.merge_examples = merge_examples
    if cache_dir is not None:
        cfg.cache_dir = Path(cache_dir)
    if models_dir is not None:
        cfg.models_dir = Path(models_dir)
    if output_dir is not None:
        cfg.output_dir = Path(output_dir)
    return cfg


def config_signature(cfg: SovConfig) -> dict[str, Any]:
    """Return key config parameters recorded in the SOV run log."""
    return {
        "domain_name": cfg.domain_name,
        "primary_brand": cfg.primary_brand,
        "embed_model": cfg.embed_file,
        "llm_model": cfg.llm_file,
        "llm_thinking": cfg.llm_thinking,
    }
