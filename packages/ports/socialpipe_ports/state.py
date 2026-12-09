"""Persistent StateStore port for deduplication, staging, audit, and checkpoints."""

from __future__ import annotations

from typing import Any, Iterator, Protocol

from socialpipe_ports.models import (
    CachedClassification,
    FilterAuditRecord,
    Phase1RunSummary,
    Post,
    RunContext,
)


class IncompatibleResumeError(ValueError):
    """Raised when resume is attempted with a mismatched input file or config hash."""


class StateStore(Protocol):
    """Disk-backed state store for cross-batch deduplication and safe resume."""

    def init_or_validate_run(self, ctx: RunContext) -> int:
        """Create a new run or validate resume state; returns last_completed_batch."""
        ...

    def commit_batch(
        self,
        ctx: RunContext,
        batch_index: int,
        total_rows_in_batch: int,
        surviving_posts: list[Post],
        audit_records: list[FilterAuditRecord],
    ) -> tuple[int, int]:
        """Atomically assign/reuse Group_IDs, stage unique/duplicate/noise posts, and checkpoint."""
        ...

    def iter_unique_posts(self, run_id: str) -> Iterator[dict[str, Any]]:
        """Yield staged unique post dicts joined with global Repeated_Count, ordered by Group_ID."""
        ...

    def iter_duplicate_posts(self, run_id: str) -> Iterator[dict[str, Any]]:
        """Yield staged duplicate post dicts ordered by insertion."""
        ...

    def iter_noise_posts(self, run_id: str) -> Iterator[dict[str, Any]]:
        """Yield staged noise post dicts ordered by insertion."""
        ...

    def iter_audit_records(self, run_id: str) -> Iterator[FilterAuditRecord]:
        """Yield audit records for empty/irrelevant filtered rows."""
        ...

    def mark_completed(self, run_id: str) -> Phase1RunSummary:
        """Mark run as COMPLETED and return aggregate summary."""
        ...

    def mark_failed(self, run_id: str, error: str) -> None:
        """Mark run as FAILED."""
        ...

    def close(self) -> None:
        """Release underlying connections."""
        ...


class ClassificationCache(Protocol):
    """Persistent cache for Phase 2 LLM classifications keyed by dedup/model/prompt."""

    def get_classifications(
        self, cache_keys: list[str]
    ) -> dict[str, CachedClassification]:
        """Fetch previously persisted classifications matching any key in `cache_keys`."""
        ...

    def save_classifications(self, records: list[CachedClassification]) -> int:
        """Persist or update a batch of valid classification records atomically."""
        ...

    def close(self) -> None:
        """Release underlying connections."""
        ...
