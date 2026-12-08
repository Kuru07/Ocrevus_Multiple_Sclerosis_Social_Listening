from abc import ABC, abstractmethod

from socialpipe_ports.models import Post


class PromptProvider(ABC):
    """Base rulebook for turning a batch of posts into an LLM prompt."""

    @abstractmethod
    def render(self, posts: list[Post]) -> str:
        """Return the complete prompt string for the given batch of posts."""


class LLMClient(ABC):
    """Base rulebook for calling any LLM (Gemini, fake test client, etc.)."""

    @abstractmethod
    def generate(self, prompt: str) -> str:
        """Send a prompt to the model and return the raw response string."""
