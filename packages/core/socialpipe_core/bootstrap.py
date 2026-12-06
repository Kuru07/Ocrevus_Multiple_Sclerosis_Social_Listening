"""Bootstrap helper to wire a Phase1Orchestrator from a pack and file paths."""

from __future__ import annotations

import uuid
from pathlib import Path

from socialpipe_core.config.loader import load_pack_from_dir
from socialpipe_core.orchestrator import Phase1Orchestrator, compute_file_sha256
from socialpipe_core.registry import create_source, create_state_store, create_xlsx_sink
from socialpipe_ports.models import Phase1RunSummary, RunContext


def run_phase1_etl(
    pack_dir: str | Path,
    input_path: str | Path,
    output_path: str | Path,
    state_db_path: str | Path | None = None,
    audit_output_path: str | Path | None = None,
    run_id: str | None = None,
    resume: bool = False,
    batch_size: int | None = None,
    stop_after_batch: int | None = None,
) -> Phase1RunSummary:
    """Build and run the Phase 1 ETL pipeline."""
    pack = load_pack_from_dir(pack_dir)
    out_path = Path(output_path)
    db_path = Path(state_db_path) if state_db_path else out_path.with_suffix(".state.db")
    audit_path = Path(audit_output_path) if audit_output_path else out_path.with_suffix(".audit.jsonl")

    effective_batch_size = batch_size or pack.pipeline.phase1.batch_size
    effective_run_id = run_id or f"{pack.pack_id}-{uuid.uuid4().hex[:8]}"

    source = create_source(input_path, sheet_name=pack.pipeline.phase1.source_sheet)
    state_store = create_state_store(db_path)
    sink = create_xlsx_sink(
        output_path=out_path,
        duplicate_columns=pack.fieldmap.duplicate_posts_columns,
        unique_columns=pack.fieldmap.unique_posts_columns,
        noise_columns=pack.fieldmap.noise_posts_columns,
        sheet_names=pack.pipeline.phase1.output_sheets,
        fail_on_cell_overflow=pack.pipeline.phase1.fail_on_cell_overflow,
    )

    ctx = RunContext(
        run_id=effective_run_id,
        pack_id=pack.pack_id,
        pack_version=pack.pack_version,
        config_hash=pack.config_hash,
        input_file=str(input_path),
        input_file_hash=compute_file_sha256(input_path),
        output_file=str(out_path),
        batch_size=effective_batch_size,
        resume=resume,
    )

    try:
        orchestrator = Phase1Orchestrator(
            pack=pack,
            source=source,
            state_store=state_store,
            sink=sink,
        )
        return orchestrator.run(
            ctx=ctx,
            audit_output_path=audit_path,
            stop_after_batch=stop_after_batch,
        )
    finally:
        state_store.close()
