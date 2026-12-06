"""Unit tests for Stages 4 & 5: Global SQLite dedup, Group_ID, Repeated_Count, and resume."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for pkg in ("packages/ports", "packages/core", "packages/adapters"):
    sys.path.insert(0, str(ROOT / pkg))

from socialpipe_adapters.state.sqlite import SqliteStateStore
from socialpipe_core.stages.dedup import LowercaseSha256DedupStrategy, assign_dedup_keys
from socialpipe_ports.models import FilterAuditRecord, Post, RunContext
from socialpipe_ports.state import IncompatibleResumeError


def _post(pid: str, clean_text: str, row: int) -> Post:
    return Post(
        source_row=row,
        post_id=pid,
        raw_text=clean_text,
        clean_text=clean_text,
        raw_row={"Post ID": pid, "Message": clean_text},
        created_time="2026-04-01 10:00:00",
        year_month="2026-04",
    )


class TestStage4And5DedupAndCheckpoint(unittest.TestCase):
    def test_cross_batch_dedup_group_id_and_repeated_count(self) -> None:
        strategy = LowercaseSha256DedupStrategy()
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteStateStore(Path(tmp) / "state.db")
            ctx = RunContext(
                run_id="run-1",
                pack_id="ms-ocrevus",
                pack_version="v1",
                config_hash="cfg-hash-1",
                input_file="input.csv",
                input_file_hash="file-hash-1",
                output_file="out.xlsx",
            )
            self.assertEqual(store.init_or_validate_run(ctx), 0)

            # Batch 1: 101, 102, 103 (dup of 101)
            b1 = assign_dedup_keys(
                [
                    _post("101", "Ocrevus is working well for me", 2),
                    _post("102", "Multiple sclerosis awareness matters", 3),
                    _post("103", "ocrevus is working well for me", 4),
                ],
                strategy,
            )
            u1, d1 = store.commit_batch(ctx, 1, 3, b1, [])
            self.assertEqual((u1, d1), (2, 1))

            # Batch 2: 104 (dup of 102), 105 (dup of 101), 106 (new)
            b2 = assign_dedup_keys(
                [
                    _post("104", "Multiple sclerosis awareness matters", 5),
                    _post("105", "Ocrevus is working well for me", 6),
                    _post("106", "Started my Ocrevus treatment", 7),
                ],
                strategy,
            )
            u2, d2 = store.commit_batch(
                ctx,
                2,
                3,
                b2,
                [FilterAuditRecord(source_row=8, post_id="107", filter_stage="empty_message", reason="empty")],
            )
            self.assertEqual((u2, d2), (1, 2))

            summary = store.mark_completed("run-1")
            self.assertEqual(summary.unique_count, 3)
            self.assertEqual(summary.duplicate_count, 3)
            self.assertEqual(summary.filtered_empty_count, 1)

            uniques = list(store.iter_unique_posts("run-1"))
            self.assertEqual([(u["Group_ID"], u["Post ID"], u["Repeated_Count"]) for u in uniques], [
                (1, "101", 3),
                (2, "102", 2),
                (3, "106", 1),
            ])
            dups = list(store.iter_duplicate_posts("run-1"))
            self.assertEqual([(d["Group_ID"], d["Post ID"]) for d in dups], [
                (1, "103"),
                (2, "104"),
                (1, "105"),
            ])
            store.close()

    def test_resume_validation_and_recovery(self) -> None:
        strategy = LowercaseSha256DedupStrategy()
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "state.db"
            store = SqliteStateStore(db_path)
            ctx = RunContext(
                run_id="run-resume",
                pack_id="ms-ocrevus",
                pack_version="v1",
                config_hash="cfg-1",
                input_file="input.csv",
                input_file_hash="file-1",
                output_file="out.xlsx",
            )
            store.init_or_validate_run(ctx)
            b1 = assign_dedup_keys([_post("101", "Ocrevus update", 2)], strategy)
            store.commit_batch(ctx, 1, 1, b1, [])
            store.close()

            # Incompatible file hash must be rejected
            store2 = SqliteStateStore(db_path)
            bad_file_ctx = RunContext(
                run_id="run-resume",
                pack_id="ms-ocrevus",
                pack_version="v1",
                config_hash="cfg-1",
                input_file="input2.csv",
                input_file_hash="file-DIFFERENT",
                output_file="out.xlsx",
                resume=True,
            )
            with self.assertRaises(IncompatibleResumeError):
                store2.init_or_validate_run(bad_file_ctx)

            # Incompatible config hash must be rejected
            bad_cfg_ctx = RunContext(
                run_id="run-resume",
                pack_id="ms-ocrevus",
                pack_version="v2",
                config_hash="cfg-DIFFERENT",
                input_file="input.csv",
                input_file_hash="file-1",
                output_file="out.xlsx",
                resume=True,
            )
            with self.assertRaises(IncompatibleResumeError):
                store2.init_or_validate_run(bad_cfg_ctx)

            # Matching resume succeeds and returns last_completed_batch == 1
            good_ctx = RunContext(
                run_id="run-resume",
                pack_id="ms-ocrevus",
                pack_version="v1",
                config_hash="cfg-1",
                input_file="input.csv",
                input_file_hash="file-1",
                output_file="out.xlsx",
                resume=True,
            )
            last_batch = store2.init_or_validate_run(good_ctx)
            self.assertEqual(last_batch, 1)
            b2 = assign_dedup_keys([_post("102", "ocrevus update", 3)], strategy)
            store2.commit_batch(good_ctx, 2, 1, b2, [])
            uniques = list(store2.iter_unique_posts("run-resume"))
            self.assertEqual(uniques[0]["Repeated_Count"], 2)
            store2.close()


if __name__ == "__main__":
    unittest.main()
