"""SourceConnector port for streaming raw records in batches."""

from __future__ import annotations

from typing import Iterator, Protocol

from socialpipe_ports.models import RawRecord


class SourceValidationError(ValueError):
    """Raised when required mapped columns are missing from the source header."""


class SourceConnector(Protocol):
    """Interface for streaming raw social posts in batches."""

    def get_headers(self) -> list[str]:
        """Return the exact ordered column headers from the source."""
        ...

    def iter_batches(
        self, batch_size: int, skip_batches: int = 0
    ) -> Iterator[tuple[int, list[RawRecord]]]:
        """Yield (batch_index, records) tuples, 1-indexed, skipping committed batches."""
        ...
