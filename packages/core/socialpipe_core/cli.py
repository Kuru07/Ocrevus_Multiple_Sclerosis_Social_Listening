"""CLI entrypoint for SocialPipe Phase 1 ETL."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from socialpipe_core.bootstrap import run_phase1_etl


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
    return 1


if __name__ == "__main__":
    sys.exit(main())
