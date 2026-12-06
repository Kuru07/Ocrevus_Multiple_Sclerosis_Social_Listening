"""Phase 1 ETL orchestrator: streaming batches, filtering, dedup, checkpointing, and export."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterator

from socialpipe_core.builtin.clean_steps import build_clean_steps
from socialpipe_core.builtin.dictionary_tagger import (
    DictionaryRuleTagger,
    RuleSentimentScorer,
)
from socialpipe_core.builtin.yaml_router import YamlRouter
from socialpipe_core.config.schema import PackConfig
from socialpipe_core.stages.clean import filter_and_clean_posts
from socialpipe_core.stages.dedup import LowercaseSha256DedupStrategy, assign_dedup_keys
from socialpipe_core.stages.field_mapper import FieldMapper
from socialpipe_core.stages.pretag import tag_and_route_posts
from socialpipe_ports.models import Phase1RunSummary, RunContext
from socialpipe_ports.sink import Sink
from socialpipe_ports.source import SourceConnector
from socialpipe_ports.state import StateStore
from socialpipe_ports.telemetry import Reporter


def compute_file_sha256(file_path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 of an input file in streaming chunks."""
    h = hashlib.sha256()
    with Path(file_path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class _NullReporter:
    def emit(self, event: str, payload: dict[str, Any] | None = None) -> None:
        return None


def _stream_raw_rows(source: SourceConnector, batch_size: int) -> Iterator[dict[str, Any]]:
    for _, records in source.iter_batches(batch_size=batch_size, skip_batches=0):
        for rec in records:
            yield rec.data


class Phase1Orchestrator:
    """Coordinates Phase 1 ETL stages without invoking any LLM."""

    def __init__(
        self,
        pack: PackConfig,
        source: SourceConnector,
        state_store: StateStore,
        sink: Sink,
        reporter: Reporter | None = None,
    ) -> None:
        self.pack = pack
        self.source = source
        self.state_store = state_store
        self.sink = sink
        self.reporter = reporter or _NullReporter()
        self.mapper = FieldMapper(pack.fieldmap)
        self.clean_steps = build_clean_steps(pack.pipeline.phase1.cleaning_steps)
        self.tagger = DictionaryRuleTagger(pack.dictionary)
        self.router = YamlRouter(pack.routing)
        self.sentiment_scorer = RuleSentimentScorer(pack.dictionary.sentiment_lexicon)
        self.dedup_strategy = LowercaseSha256DedupStrategy()

    def run(
        self,
        ctx: RunContext,
        audit_output_path: str | Path | None = None,
        stop_after_batch: int | None = None,
    ) -> Phase1RunSummary:
        """Execute Phase 1 ETL. `stop_after_batch` is used by tests to simulate interruption."""
        headers = self.source.get_headers()
        self.mapper.validate_headers(headers)

        last_completed = self.state_store.init_or_validate_run(ctx)
        self.reporter.emit(
            "phase1_started",
            {"run_id": ctx.run_id, "resume_from_batch": last_completed},
        )

        try:
            for batch_idx, raw_records in self.source.iter_batches(
                batch_size=ctx.batch_size, skip_batches=last_completed
            ):
                mapped = [self.mapper.map_record(rec) for rec in raw_records]
                cleaned, empty_audit = filter_and_clean_posts(mapped, self.clean_steps)
                tagged, noise_audit = tag_and_route_posts(
                    cleaned, self.tagger, self.router, self.sentiment_scorer
                )
                assign_dedup_keys(tagged, self.dedup_strategy)

                all_audit = empty_audit + noise_audit
                new_unique, dup_cnt = self.state_store.commit_batch(
                    ctx=ctx,
                    batch_index=batch_idx,
                    total_rows_in_batch=len(raw_records),
                    surviving_posts=tagged,
                    audit_records=all_audit,
                )
                self.reporter.emit(
                    "batch_committed",
                    {
                        "batch": batch_idx,
                        "rows": len(raw_records),
                        "new_unique": new_unique,
                        "duplicates": dup_cnt,
                        "filtered_empty": len(empty_audit),
                        "filtered_noise": len(noise_audit),
                    },
                )
                if stop_after_batch is not None and batch_idx >= stop_after_batch:
                    raise InterruptedError(
                        f"Simulated interruption after batch {batch_idx}"
                    )

            self.sink.write_workbook(
                raw_headers=headers,
                raw_rows=_stream_raw_rows(self.source, ctx.batch_size),
                duplicate_rows=self.state_store.iter_duplicate_posts(ctx.run_id),
                unique_rows=self.state_store.iter_unique_posts(ctx.run_id),
                noise_rows=self.state_store.iter_noise_posts(ctx.run_id),
            )

            if audit_output_path is not None:
                audit_path = Path(audit_output_path)
                audit_path.parent.mkdir(parents=True, exist_ok=True)
                with audit_path.open("w", encoding="utf-8") as fh:
                    for rec in self.state_store.iter_audit_records(ctx.run_id):
                        fh.write(
                            json.dumps(
                                {
                                    "source_row": rec.source_row,
                                    "post_id": rec.post_id,
                                    "filter_stage": rec.filter_stage,
                                    "reason": rec.reason,
                                },
                                ensure_ascii=False,
                            )
                            + "\n"
                        )

            summary = self.state_store.mark_completed(ctx.run_id)
            self.reporter.emit("phase1_completed", {"run_id": ctx.run_id, "unique": summary.unique_count})
            return summary
        except Exception as exc:
            self.state_store.mark_failed(ctx.run_id, str(exc))
            raise
