"""CLI entrypoint for SocialPipe Phase 1 ETL."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from socialpipe_core.bootstrap import run_phase1_etl, run_phase2_classify
from socialpipe_core.config.contract_export import export_pack_contract


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="socialpipe",
        description="SocialPipe Phase 1 ETL CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p1 = sub.add_parser("phase1", help="Run Phase 1 ETL (no LLM calls)")
    p1.add_argument("--pack", default="packs/ms-ocrevus", help="Path to pipeline pack directory")
    p1.add_argument("--input", required=True, help="Path to input .csv or .xlsx file")
    p1.add_argument("--output", required=True, help="Path to output 3-sheet .xlsx file")
    p1.add_argument("--state-db", default=None, help="Path to SQLite state database")
    p1.add_argument("--audit-log", default=None, help="Path to JSONL audit log")
    p1.add_argument("--run-id", default=None, help="Explicit run ID (required with --resume)")
    p1.add_argument("--resume", action="store_true", help="Resume an interrupted run")
    p1.add_argument("--batch-size", type=int, default=None, help="Override batch size")

    p2 = sub.add_parser("phase2", help="Run Phase 2 LLM classification, caching, QA, and export")
    p2.add_argument("--pack", default="packs/ms-ocrevus", help="Path to pipeline pack directory")
    p2.add_argument("--input", required=True, help="Path to Phase 1 .xlsx (`Unique Posts`) or raw .csv/.xlsx")
    p2.add_argument("--output", required=True, help="Path to output classified .xlsx or .csv file")
    p2.add_argument("--sheet", default=None, help="Input worksheet name (defaults to 'Unique Posts' when present)")
    p2.add_argument("--state-db", default=None, help="Path to SQLite state/cache database")
    p2.add_argument("--env-file", default=".env", help="Path to .env secrets file (default: .env)")
    p2.add_argument("--run-id", default=None, help="Explicit run ID")
    p2.add_argument("--batch-size", type=int, default=None, help="Override posts per LLM batch")
    p2.add_argument("--wave-batches", type=int, default=None, help="Batches per SQLite cache checkpoint wave")
    p2.add_argument("--model", default=None, help="Override Gemini model ID")
    p2.add_argument("--max-posts", type=int, default=None, help="Cap total input posts read")
    p2.add_argument(
        "--skip-rule-noise",
        action="store_true",
        help="Skip deterministic Phase 1 noise instead of sending all posts to the LLM",
    )
    p2.add_argument(
        "--consolidate-themes",
        action="store_true",
        help="Run Stage 2 built-in sov_engine theme consolidation after classification export",
    )
    p2.add_argument(
        "--sov-dir",
        default=None,
        help="Optional override path to external sov-modelling directory (default uses built-in sov_engine)",
    )
    p2.add_argument(
        "--topics",
        type=int,
        nargs="+",
        default=None,
        help="Optional topic IDs to pass to sov-modelling",
    )

    ec = sub.add_parser("export-contract", help="Export pack config contract JSON for frontend")
    ec.add_argument("--pack", default="packs/ms-ocrevus", help="Path to pipeline pack directory")
    ec.add_argument("--output", required=True, help="Path to output contract.json")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "phase1":
        if args.resume and not args.run_id:
            parser.error("--resume requires --run-id")
        summary = run_phase1_etl(
            pack_dir=Path(args.pack),
            input_path=Path(args.input),
            output_path=Path(args.output),
            state_db_path=args.state_db,
            audit_output_path=args.audit_log,
            run_id=args.run_id,
            resume=args.resume,
            batch_size=args.batch_size,
        )
        print(json.dumps(dataclasses.asdict(summary), indent=2))
        return 0

    if args.command == "phase2":
        env_path = Path(args.env_file) if args.env_file else None
        if env_path is not None and not env_path.is_file():
            env_path = None
        summary = run_phase2_classify(
            pack_dir=Path(args.pack),
            input_path=Path(args.input),
            output_path=Path(args.output),
            sheet_name=args.sheet,
            state_db_path=args.state_db,
            env_file=env_path,
            run_id=args.run_id,
            batch_size=args.batch_size,
            wave_batches=args.wave_batches,
            model=args.model,
            classify_all=False if args.skip_rule_noise else None,
            max_posts=args.max_posts,
            consolidate_themes=True if args.consolidate_themes else None,
            sov_dir=args.sov_dir,
            topic_numbers=args.topics,
        )
        print(json.dumps(dataclasses.asdict(summary), indent=2))
        return 0

    if args.command == "export-contract":
        written = export_pack_contract(Path(args.pack), Path(args.output))
        print(json.dumps({"contract_file": written}, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
