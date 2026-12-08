from collections import deque
from dataclasses import dataclass, field
import random
import threading
import time
from typing import Any, Callable

from socialpipe_ports.classify import LLMClient
from socialpipe_ports.secrets import SecretsProvider


def _default_client_factory(api_key: str) -> Any:
    """Create a modern google-genai Client for a single API key."""
    from google import genai

    return genai.Client(api_key=api_key)


def _build_generate_config(
    temperature: float,
    response_mime_type: str,
    thinking_level: str | None = "LOW",
) -> Any:
    """Build google.genai.types.GenerateContentConfig for gemini-3.5-flash-lite."""
    from google.genai import types

    thinking_cfg = None
    if thinking_level:
        level_enum = getattr(types.ThinkingLevel, thinking_level.upper())
        thinking_cfg = types.ThinkingConfig(thinking_level=level_enum)

    return types.GenerateContentConfig(
        temperature=temperature,
        response_mime_type=response_mime_type,
        thinking_config=thinking_cfg,
    )


def _classify_error(exc: Exception) -> tuple[str, str]:
    """Classify a Gemini SDK / transport exception as auth_error, rate_limit, or transient."""
    code = getattr(exc, "code", None)
    status = str(getattr(exc, "status", "") or "").upper()
    msg = str(exc).upper()

    if (
        code in (401, 403)
        or status in ("UNAUTHENTICATED", "PERMISSION_DENIED")
        or "API_KEY_INVALID" in msg
    ):
        return "auth_error", str(code or status or "auth_error")

    if code == 429 or status == "RESOURCE_EXHAUSTED":
        return "rate_limit", str(code or status or "429")

    if code in (500, 502, 503, 504) or status in ("INTERNAL", "UNAVAILABLE"):
        return "transient", str(code or status or "5xx")

    return "other", str(code or status or type(exc).__name__)


@dataclass
class KeySlot:
    """Tracks one API key's GenAI client, health status, and RPM timestamps."""

    label: str
    client: Any
    disabled: bool = False
    cooldown_until: float = 0.0
    request_timestamps: deque[float] = field(default_factory=deque)


class GeminiLLMClient(LLMClient):
    """Thread-safe Gemini 3.5 Flash-Lite client with RPM throttling, backoff, and key failover."""

    def __init__(
        self,
        api_keys: list[str] | str,
        model: str = "gemini-3.5-flash-lite",
        temperature: float = 0.0,
        response_mime_type: str = "application/json",
        thinking_level: str | None = "LOW",
        requests_per_minute: int | None = 15,
        cooldown_seconds: float = 60.0,
        transient_backoff_seconds: float = 1.0,
        max_wait_seconds: float = 65.0,
        client_factory: Callable[[str], Any] | None = None,
        config_builder: Callable[[float, str, str | None], Any] | None = None,
    ) -> None:
        if isinstance(api_keys, str):
            raw_keys = [part.strip() for part in api_keys.split(",")]
        else:
            raw_keys = [str(k).strip() for k in api_keys]

        clean_keys: list[str] = []
        for key in raw_keys:
            if key and key not in clean_keys:
                clean_keys.append(key)

        if not clean_keys:
            raise ValueError("At least one Gemini API key is required")

        factory = client_factory or _default_client_factory
        self._config_builder = config_builder or _build_generate_config
        self.model = model
        self.temperature = temperature
        self.response_mime_type = response_mime_type
        self.thinking_level = thinking_level
        self.requests_per_minute = requests_per_minute
        self.cooldown_seconds = cooldown_seconds
        self.transient_backoff_seconds = transient_backoff_seconds
        self.max_wait_seconds = max_wait_seconds

        self._slots = [
            KeySlot(label=f"key#{idx}", client=factory(key))
            for idx, key in enumerate(clean_keys, start=1)
        ]
        self._lock = threading.Lock()
        self._cursor = 0

    @classmethod
    def from_secrets(
        cls,
        secrets: SecretsProvider,
        secret_ref: str = "GEMINI_API_KEYS",
        **kwargs: Any,
    ) -> "GeminiLLMClient":
        """Load 1 or more API keys from a SecretsProvider and build the client."""
        keys = secrets.get_many(secret_ref)
        return cls(api_keys=keys, **kwargs)

    @property
    def recommended_workers(self) -> int:
        """Number of healthy keys available for parallel batch calls."""
        with self._lock:
            active = sum(1 for slot in self._slots if not slot.disabled)
        return max(1, active)

    def _slot_ready_at(self, slot: KeySlot, now: float) -> float:
        """Return monotonic timestamp when `slot` is allowed to send its next request."""
        ready_at = slot.cooldown_until
        if self.requests_per_minute and self.requests_per_minute > 0:
            cutoff = now - 60.0
            while slot.request_timestamps and slot.request_timestamps[0] <= cutoff:
                slot.request_timestamps.popleft()
            if len(slot.request_timestamps) >= self.requests_per_minute:
                rpm_ready = slot.request_timestamps[0] + 60.0
                if rpm_ready > ready_at:
                    ready_at = rpm_ready
        return ready_at

    def _acquire_slot(self) -> tuple[KeySlot | None, float]:
        """Pick the next healthy key slot round-robin, or return wait seconds."""
        now = time.monotonic()
        with self._lock:
            total = len(self._slots)
            earliest_ready: float | None = None

            for offset in range(total):
                idx = (self._cursor + offset) % total
                slot = self._slots[idx]
                if slot.disabled:
                    continue
                ready_at = self._slot_ready_at(slot, now)
                if ready_at <= now:
                    slot.request_timestamps.append(now)
                    self._cursor = (idx + 1) % total
                    return slot, 0.0
                if earliest_ready is None or ready_at < earliest_ready:
                    earliest_ready = ready_at

            if earliest_ready is None:
                return None, -1.0
            return None, max(0.0, earliest_ready - now)

    def _mark_failure(self, slot: KeySlot, kind: str) -> None:
        with self._lock:
            if kind == "auth_error":
                slot.disabled = True
            elif kind == "rate_limit":
                slot.cooldown_until = time.monotonic() + self.cooldown_seconds

    def generate(self, prompt: str) -> str:
        """Call Gemini 3.5 Flash-Lite with RPM pacing, exponential backoff, and key failover."""
        errors: list[str] = []
        max_attempts = max(4, len(self._slots) * 3)
        transient_hits = 0

        for _ in range(max_attempts):
            slot, wait_seconds = self._acquire_slot()
            while slot is None:
                if wait_seconds < 0:
                    break
                if wait_seconds > self.max_wait_seconds:
                    errors.append(f"all keys busy/cooling ({wait_seconds:.1f}s)")
                    break
                time.sleep(wait_seconds + 0.01)
                slot, wait_seconds = self._acquire_slot()

            if slot is None:
                break

            try:
                config = self._config_builder(
                    self.temperature, self.response_mime_type, self.thinking_level
                )
                response = slot.client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=config,
                )
                text = str(getattr(response, "text", "") or "").strip()
                if not text:
                    raise ValueError("Empty response text from Gemini")
                return text
            except Exception as exc:
                kind, detail = _classify_error(exc)
                self._mark_failure(slot, kind)
                errors.append(f"{slot.label} ({kind}: {detail})")

                if kind == "transient" and self.transient_backoff_seconds > 0:
                    delay = self.transient_backoff_seconds * (2**transient_hits)
                    delay += random.uniform(0.0, 0.3)
                    transient_hits += 1
                    time.sleep(delay)

        summary = "; ".join(errors) if errors else "no healthy API keys available"
        raise RuntimeError(f"All Gemini API keys failed: {summary}")
