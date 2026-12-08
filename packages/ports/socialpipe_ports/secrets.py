from abc import ABC, abstractmethod


class SecretsProvider(ABC):
    """Base rulebook for fetching API keys by secret name."""

    @abstractmethod
    def get(self, ref: str) -> str:
        """Return a single secret string for `ref` or raise KeyError."""

    @abstractmethod
    def get_many(self, ref: str) -> list[str]:
        """Return one or more secret strings (e.g. multiple API keys) for `ref`."""
