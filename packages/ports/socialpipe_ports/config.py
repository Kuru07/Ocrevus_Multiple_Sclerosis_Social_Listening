"""ConfigProvider port for loading pack configuration."""

from __future__ import annotations

from typing import Any, Protocol


class ConfigProvider(Protocol):
    """Loads a pipeline pack's YAML configuration and computes its version/hash."""

    def load_pack(self, pack_id: str) -> dict[str, Any]:
        """Return loaded pack data including config_hash and pack_version."""
        ...
