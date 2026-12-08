import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from socialpipe_adapters.llm.gemini import GeminiLLMClient
from socialpipe_adapters.secrets.env import EnvSecretsProvider
from socialpipe_core.builtin.jinja_prompt_provider import PromptTemplateProvider
from socialpipe_core.stages.classify import run_classify
from socialpipe_ports.models import Post
from socialpipe_ports.secrets import SecretsProvider


class FakeAPIError(Exception):
    def __init__(self, code: int, status: str, message: str = "error") -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class FakeModels:
    def __init__(self, key: str, handler) -> None:
        self.key = key
        self.handler = handler

    def generate_content(self, *, model: str, contents: str, config) -> SimpleNamespace:
        return self.handler(self.key, model, contents, config)


class FakeGenAIClient:
    def __init__(self, key: str, handler) -> None:
        self.models = FakeModels(key, handler)


def _dummy_config_builder(
    temperature: float, response_mime_type: str, thinking_level: str | None
) -> dict:
    return {
        "temperature": temperature,
        "response_mime_type": response_mime_type,
        "thinking_level": thinking_level,
    }


def test_env_secrets_provider_supports_single_comma_numbered_and_dotenv(tmp_path: Path) -> None:
    single = EnvSecretsProvider(environ={"GEMINI_API_KEY": "only-one"})
    assert isinstance(single, SecretsProvider)
    assert single.get_many("GEMINI_API_KEYS") == ["only-one"]
    assert single.get("GEMINI_API_KEYS") == "only-one"

    multi = EnvSecretsProvider(environ={"GEMINI_API_KEYS": "k1, k2, k1"})
    assert multi.get_many("GEMINI_API_KEYS") == ["k1", "k2"]

    numbered = EnvSecretsProvider(
        environ={"GEMINI_API_KEY_2": "k2", "GEMINI_API_KEY_1": "k1"}
    )
    assert numbered.get_many("GEMINI_API_KEYS") == ["k1", "k2"]

    env_file = tmp_path / ".env"
    env_file.write_text('GEMINI_API_KEYS="fk1,fk2"\n', encoding="utf-8")
    from_file = EnvSecretsProvider(env_file=env_file, environ={})
    assert from_file.get_many("GEMINI_API_KEYS") == ["fk1", "fk2"]

    empty = EnvSecretsProvider(environ={})
    with pytest.raises(KeyError):
        empty.get_many("GEMINI_API_KEYS")


def test_gemini_client_single_key_uses_3_5_flash_lite_and_json_config() -> None:
    seen: list[tuple[str, str, dict]] = []

    def handler(key: str, model: str, contents: str, config: dict) -> SimpleNamespace:
        seen.append((key, model, config))
        return SimpleNamespace(text='{"1": {"speaker_voice": "Unknown"}}')

    client = GeminiLLMClient(
        api_keys=["secret-1"],
        client_factory=lambda k: FakeGenAIClient(k, handler),
        config_builder=_dummy_config_builder,
    )
    assert client.recommended_workers == 1
    out = client.generate("hello")

    assert out == '{"1": {"speaker_voice": "Unknown"}}'
    assert seen == [
        (
            "secret-1",
            "gemini-3.5-flash-lite",
            {
                "temperature": 0.0,
                "response_mime_type": "application/json",
                "thinking_level": "LOW",
            },
        )
    ]


def test_gemini_client_disables_bad_401_key_and_falls_back_to_second_key() -> None:
    calls: list[str] = []

    def handler(key: str, model: str, contents: str, config: dict) -> SimpleNamespace:
        calls.append(key)
        if key == "bad-key":
            raise FakeAPIError(401, "UNAUTHENTICATED", "API key not valid")
        return SimpleNamespace(text='{"ok": true}')

    client = GeminiLLMClient(
        api_keys=["bad-key", "good-key"],
        client_factory=lambda k: FakeGenAIClient(k, handler),
        config_builder=_dummy_config_builder,
    )
    assert client.recommended_workers == 2

    out = client.generate("prompt-1")
    assert out == '{"ok": true}'
    assert calls == ["bad-key", "good-key"]
    assert client.recommended_workers == 1

    calls.clear()
    client.generate("prompt-2")
    assert calls == ["good-key"]


def test_gemini_client_cools_down_429_key_and_uses_healthy_key() -> None:
    calls: list[str] = []

    def handler(key: str, model: str, contents: str, config: dict) -> SimpleNamespace:
        calls.append(key)
        if key == "rate-limited-key":
            raise FakeAPIError(429, "RESOURCE_EXHAUSTED", "Quota exceeded")
        return SimpleNamespace(text='{"ok": 2}')

    client = GeminiLLMClient(
        api_keys=["rate-limited-key", "backup-key"],
        cooldown_seconds=30.0,
        client_factory=lambda k: FakeGenAIClient(k, handler),
        config_builder=_dummy_config_builder,
    )

    out = client.generate("prompt-1")
    assert out == '{"ok": 2}'
    assert calls == ["rate-limited-key", "backup-key"]

    calls.clear()
    client.generate("prompt-2")
    assert calls == ["backup-key"]


def test_gemini_client_retries_503_transient_with_backoff() -> None:
    attempts = 0

    def handler(key: str, model: str, contents: str, config: dict) -> SimpleNamespace:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise FakeAPIError(503, "UNAVAILABLE", "high demand")
        return SimpleNamespace(text='{"recovered": true}')

    client = GeminiLLMClient(
        api_keys=["k1"],
        transient_backoff_seconds=0.01,
        client_factory=lambda k: FakeGenAIClient(k, handler),
        config_builder=_dummy_config_builder,
    )

    out = client.generate("prompt")
    assert out == '{"recovered": true}'
    assert attempts == 3


def test_gemini_client_rpm_throttle_switches_to_other_key() -> None:
    calls: list[str] = []

    def handler(key: str, model: str, contents: str, config: dict) -> SimpleNamespace:
        calls.append(key)
        return SimpleNamespace(text='{"ok": true}')

    client = GeminiLLMClient(
        api_keys=["k1", "k2"],
        requests_per_minute=1,
        client_factory=lambda k: FakeGenAIClient(k, handler),
        config_builder=_dummy_config_builder,
    )

    client.generate("p1")
    client.generate("p2")
    assert calls == ["k1", "k2"]


def test_gemini_client_all_keys_fail_raises_without_leaking_raw_keys() -> None:
    def handler(key: str, model: str, contents: str, config: dict) -> SimpleNamespace:
        raise FakeAPIError(403, "PERMISSION_DENIED", "forbidden")

    client = GeminiLLMClient(
        api_keys=["super-secret-alpha", "super-secret-beta"],
        client_factory=lambda k: FakeGenAIClient(k, handler),
        config_builder=_dummy_config_builder,
    )

    with pytest.raises(RuntimeError) as exc_info:
        client.generate("prompt")

    err_msg = str(exc_info.value)
    assert "All Gemini API keys failed" in err_msg
    assert "super-secret-alpha" not in err_msg
    assert "super-secret-beta" not in err_msg


def test_run_classify_parallel_batches_across_two_keys() -> None:
    keys_used: list[str] = []

    def handler(key: str, model: str, contents: str, config: dict) -> SimpleNamespace:
        keys_used.append(key)
        idx = contents.rfind("\n[\n")
        items = json.loads(contents[idx + 1 :])
        reply = {
            str(item["id"]): {
                "speaker_voice": "Unknown",
                "primary_topic": "Awareness & Community",
                "sentiment": "Neutral",
                "confidence": 0.9,
                "reason": "Evidence: 'post text'. Primary topic: Awareness & Community.",
            }
            for item in items
        }
        return SimpleNamespace(text=json.dumps(reply))

    client = GeminiLLMClient(
        api_keys=["k1", "k2"],
        client_factory=lambda k: FakeGenAIClient(k, handler),
        config_builder=_dummy_config_builder,
    )
    provider = PromptTemplateProvider(template="Header\n<<POSTS_JSON>>")
    posts = [
        Post(
            source_row=i,
            post_id=str(i),
            raw_text=f"Post {i}",
            raw_row={},
            clean_text=f"Post {i}",
            send_to_llm=True,
        )
        for i in range(1, 9)
    ]

    run_classify(posts, provider, client, batch_size=2, max_retries=1)

    assert len(keys_used) == 4
    assert all(p.is_ms_related and p.primary_topic == "Awareness & Community" for p in posts)
