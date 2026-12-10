"""Thin llama.cpp client for theme naming and merging configured via `SovConfig`."""

from __future__ import annotations

import hashlib
import json
import logging
import re

import requests

from . import progress
from .config import SovConfig
from .server import llama_server, model_path

log = logging.getLogger(__name__)

SEED = 42
EMPTY_THOUGHT = "<|channel>thought\n<channel|>"


def needed_context(prompt_tokens: int, cfg: SovConfig) -> int:
    return prompt_tokens + cfg.llm_thinking_budget + cfg.llm_max_output + 512


def pick_context(prompt_tokens: int, cfg: SovConfig) -> tuple[int, int]:
    """Return smallest context tier `(ctx, cpu_layers)` fitting `prompt_tokens`."""
    need = needed_context(prompt_tokens, cfg)
    tiers = [t for t in cfg.context_tiers if t[0] <= cfg.llm_ctx]
    ctx, layers = tiers[-1]
    for c_size, c_layers in tiers:
        if c_size >= need:
            ctx, layers = c_size, c_layers
            break
    if cfg.llm_cpu_ffn_layers is not None:
        layers = int(cfg.llm_cpu_ffn_layers)
    return ctx, layers


def server_args(ctx: int, cpu_layers: int, cfg: SovConfig) -> list[str]:
    to_cpu = "per_layer_token_embd=CPU"
    if cpu_layers:
        layers = "|".join(str(i) for i in range(cpu_layers))
        to_cpu += rf",blk\.({layers})\.ffn_(up|gate|down)=CPU"
    return [
        "-c",
        str(ctx),
        "-np",
        "1",
        "-fa",
        "on",
        "-ctk",
        "q8_0",
        "-ctv",
        "q8_0",
        "-ngl",
        "99",
        "-ot",
        to_cpu,
        "-b",
        "2048",
        "-ub",
        "256",
        "--jinja",
        "--reasoning",
        "on" if cfg.llm_thinking else "off",
        "--reasoning-budget",
        str(cfg.llm_thinking_budget if cfg.llm_thinking else 0),
        "--cache-ram",
        "0",
    ]


def start(ctx: int, cpu_layers: int, cfg: SovConfig):
    log.info("Starting LLM with %dk context (%d CPU FFN layers)", ctx // 1024, cpu_layers)
    progress.ui.llm_context(ctx, cpu_layers)
    model = model_path(cfg.llm_repo, cfg.llm_file, cfg)
    return llama_server(model, server_args(ctx, cpu_layers, cfg), cfg)


class ContextTooSmall(Exception):
    """Raised when a prompt exceeds the current server context window."""

    def __init__(self, prompt_tokens: int) -> None:
        super().__init__(f"prompt of {prompt_tokens} tokens needs a bigger context")
        self.prompt_tokens = prompt_tokens


class Client:
    def __init__(self, url: str, ctx: int, cfg: SovConfig) -> None:
        self.url = url
        self.ctx = ctx
        self.cfg = cfg
        cfg.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_file = cfg.cache_dir / "llm_answers.jsonl"
        self.cache: dict[str, dict] = {}
        if self.cache_file.exists():
            with open(self.cache_file, encoding="utf-8") as fh:
                for line in fh:
                    item = json.loads(line)
                    self.cache[item["key"]] = item["answer"]

    def _key(self, messages: list[dict], schema: dict, name: str, thinking: bool) -> str:
        blob = json.dumps(
            [
                self.cfg.llm_file,
                thinking,
                self.cfg.llm_thinking_budget,
                SEED,
                name,
                schema,
                messages,
            ],
            sort_keys=True,
        )
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()

    def _prompt(self, messages: list[dict], thinking: bool) -> str:
        r = requests.post(self.url + "/apply-template", json={"messages": messages}, timeout=120)
        r.raise_for_status()
        prompt = r.json()["prompt"]
        return prompt if thinking else prompt + EMPTY_THOUGHT

    def count_tokens(self, messages: list[dict]) -> int:
        r = requests.post(
            self.url + "/tokenize",
            json={"content": self._prompt(messages, self.cfg.llm_thinking), "parse_special": True},
            timeout=120,
        )
        r.raise_for_status()
        return len(r.json()["tokens"])

    def prompt_budget(self) -> int:
        return self.ctx - self.cfg.llm_max_output - self.cfg.llm_thinking_budget - 256

    def chat_json(
        self,
        messages: list[dict],
        schema: dict,
        name: str = "answer",
        tries: int = 2,
        *,
        thinking: bool | None = None,
    ) -> tuple[dict, dict]:
        """Send a chat request and return validated JSON matching `schema`."""
        use_thinking = self.cfg.llm_thinking if thinking is None else thinking
        key = self._key(messages, schema, name, use_thinking)
        if key in self.cache:
            progress.ui.llm_cached()
            return self.cache[key], {"prompt_tokens": 0, "completion_tokens": 0, "cached": True}

        for attempt in range(1, tries + 1):
            try:
                answer, usage = self._chat_json_once(messages, schema, name, use_thinking)
                empty = [k for k, v in answer.items() if isinstance(v, str) and not v.strip()]
                if empty:
                    raise ValueError(f"empty field(s) {empty}")
                self.cache[key] = answer
                with open(self.cache_file, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"key": key, "answer": answer}) + "\n")
                return answer, usage
            except (ValueError, KeyError, requests.HTTPError, requests.Timeout) as exc:
                log.warning("LLM %s answer unusable (try %d of %d): %s", name, attempt, tries, exc)
        raise ValueError(f"no usable answer from the LLM for {name}")

    def chat_json_no_thinking(
        self, messages: list[dict], schema: dict, name: str = "answer"
    ) -> tuple[dict, dict]:
        """Retry once with thinking disabled when thinking output failed."""
        return self.chat_json(messages, schema, name, tries=1, thinking=False)

    def _chat_json_once(
        self, messages: list[dict], schema: dict, name: str, thinking: bool
    ) -> tuple[dict, dict]:
        progress.ui.llm_busy(name)
        if thinking:
            body = {
                "messages": messages,
                "temperature": 0.2,
                "seed": SEED,
                "max_tokens": self.cfg.llm_thinking_budget + self.cfg.llm_max_output,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": name, "schema": schema, "strict": True},
                },
                "chat_template_kwargs": {"enable_thinking": True},
            }
            r = requests.post(self.url + "/v1/chat/completions", json=body, timeout=3600)
            r.raise_for_status()
            out = r.json()
            usage = out["usage"]
            content = out["choices"][0]["message"]["content"]
        else:
            body = {
                "prompt": self._prompt(messages, False),
                "json_schema": schema,
                "temperature": 0.2,
                "seed": SEED,
                "n_predict": self.cfg.llm_max_output,
            }
            r = requests.post(self.url + "/completion", json=body, timeout=3600)
            r.raise_for_status()
            out = r.json()
            usage = {
                "prompt_tokens": out["tokens_evaluated"],
                "completion_tokens": out["tokens_predicted"],
            }
            content = out["content"]
        t = out.get("timings", {})
        progress.ui.llm_done(
            usage["prompt_tokens"],
            usage["completion_tokens"],
            t.get("prompt_per_second", 0),
            t.get("predicted_per_second", 0),
            (t.get("prompt_ms", 0) + t.get("predicted_ms", 0)) / 1000,
        )
        return json.loads(re.sub(r"\s+", " ", content).strip()), usage
