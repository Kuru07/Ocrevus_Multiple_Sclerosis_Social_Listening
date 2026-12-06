"""SQLite StateStore adapter for global deduplication, staging, audit, and resume."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from socialpipe_ports.models import FilterAuditRecord, Phase1RunSummary, Post, RunContext
from socialpipe_ports.state import IncompatibleResumeError


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _unique_payload(post: Post) -> dict[str, Any]:
    """Build Phase 1 metadata payload for Unique Posts (Phase 2 fields remain None)."""
    return {
        "Post ID": post.post_id,
        "SenderUserId": post.sender_user_id,
        "SenderScreenName": post.sender_screen_name,
        "SenderProfileLink": post.sender_profile_link,
        "Sender Followers Count": post.sender_followers_count,
        "SenderInfluencerScore": post.sender_influencer_score,
        "SenderAge": post.sender_age,
        "SenderGender": post.sender_gender,
        "Message": post.clean_text,
        "CreatedTime": post.created_time,
        "CountryCode": post.country_code,
        "Sentiment": post.sentiment or None,
        "Entity Bucket": post.entity_bucket or None,
        "Drug Mentions": ", ".join(post.pre_drugs) if post.pre_drugs else None,
        "Year-Month": post.year_month,
        "Speaker_Voice": None,
        "Ocrevus_Sentiment": None,
        "Competitor_Sentiment": None,
        "MS_Sentiment": None,
        "topics": None,
        "theme": None,
        "justification": None,
    }


def _noise_payload(post: Post, group_id: int) -> dict[str, Any]:
    """Build metadata payload for Noise Posts."""
    return {
        "Group_ID": group_id,
        "source_row": post.source_row,
        "Post ID": post.post_id,
        "UniversalMessageId": post.universal_message_id,
        "SenderUserId": post.sender_user_id,
        "SenderScreenName": post.sender_screen_name,
        "Message": post.clean_text,
        "CreatedTime": post.created_time,
        "CountryCode": post.country_code,
        "Year-Month": post.year_month,
        "noise_reason": post.noise_reason,
    }


def _duplicate_payload(post: Post, group_id: int) -> dict[str, Any]:
    """Build metadata payload for Duplicate Posts."""
    return {
        "Group_ID": group_id,
        "Post ID": post.post_id,
        "UniversalMessageId": post.universal_message_id,
        "SenderUserId": post.sender_user_id,
        "SenderScreenName": post.sender_screen_name,
        "Message": post.clean_text,
        "CreatedTime": post.created_time,
        "CountryCode": post.country_code,
        "Year-Month": post.year_month,
    }


class SqliteStateStore:
    """Persistent SQLite StateStore supporting cross-batch dedup and safe resume."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=NORMAL;")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS etl_runs (
                run_id TEXT PRIMARY KEY,
                pack_id TEXT NOT NULL,
                pack_version TEXT NOT NULL,
                input_file_hash TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                status TEXT NOT NULL,
                last_completed_batch INTEGER NOT NULL DEFAULT 0,
                next_group_id INTEGER NOT NULL DEFAULT 1,
                total_rows_read INTEGER NOT NULL DEFAULT 0,
                filtered_empty_count INTEGER NOT NULL DEFAULT 0,
                filtered_noise_count INTEGER NOT NULL DEFAULT 0,
                unique_count INTEGER NOT NULL DEFAULT 0,
                duplicate_count INTEGER NOT NULL DEFAULT 0,
                error_message TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS dedup_groups (
                run_id TEXT NOT NULL,
                dedup_key TEXT NOT NULL,
                group_id INTEGER NOT NULL,
                representative_post_id TEXT NOT NULL,
                repeated_count INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (run_id, dedup_key)
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_dedup_run_group
                ON dedup_groups (run_id, group_id);

            CREATE TABLE IF NOT EXISTS unique_posts_stage (
                run_id TEXT NOT NULL,
                group_id INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (run_id, group_id)
            );

            CREATE TABLE IF NOT EXISTS duplicate_posts_stage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                group_id INTEGER NOT NULL,
                payload_json TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_dup_stage_run
                ON duplicate_posts_stage (run_id, id);

            CREATE TABLE IF NOT EXISTS noise_posts_stage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                group_id INTEGER NOT NULL,
                payload_json TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_noise_stage_run
                ON noise_posts_stage (run_id, id);

            CREATE TABLE IF NOT EXISTS filter_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                source_row INTEGER NOT NULL,
                post_id TEXT NOT NULL,
                filter_stage TEXT NOT NULL,
                reason TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_audit_run
                ON filter_audit (run_id, id);
            """
        )

    def init_or_validate_run(self, ctx: RunContext) -> int:
        """Initialize a new run or validate an existing run for safe resume."""
        row = self.conn.execute(
            "SELECT * FROM etl_runs WHERE run_id = ?", (ctx.run_id,)
        ).fetchone()

        if ctx.resume:
            if row is None:
                raise IncompatibleResumeError(
                    f"Cannot resume: run_id {ctx.run_id!r} not found in state store."
                )
            if row["input_file_hash"] != ctx.input_file_hash:
                raise IncompatibleResumeError(
                    f"Cannot resume run {ctx.run_id!r}: input file hash mismatch "
                    f"(expected {row['input_file_hash']}, got {ctx.input_file_hash})."
                )
            if row["config_hash"] != ctx.config_hash:
                raise IncompatibleResumeError(
                    f"Cannot resume run {ctx.run_id!r}: configuration hash mismatch "
                    f"(expected {row['config_hash']}, got {ctx.config_hash})."
                )
            self.conn.execute(
                "UPDATE etl_runs SET status = 'RUNNING', updated_at = ? WHERE run_id = ?",
                (_utc_now(), ctx.run_id),
            )
            return int(row["last_completed_batch"])

        if row is not None:
            raise IncompatibleResumeError(
                f"Run {ctx.run_id!r} already exists. Pass resume=True to resume or use a new run_id."
            )

        self.conn.execute(
            """
            INSERT INTO etl_runs (
                run_id, pack_id, pack_version, input_file_hash, config_hash,
                status, last_completed_batch, next_group_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'RUNNING', 0, 1, ?)
            """,
            (
                ctx.run_id,
                ctx.pack_id,
                ctx.pack_version,
                ctx.input_file_hash,
                ctx.config_hash,
                _utc_now(),
            ),
        )
        return 0

    def commit_batch(
        self,
        ctx: RunContext,
        batch_index: int,
        total_rows_in_batch: int,
        surviving_posts: list[Post],
        audit_records: list[FilterAuditRecord],
    ) -> tuple[int, int]:
        """Atomically assign/reuse Group_IDs, stage records, and checkpoint batch."""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            run_row = self.conn.execute(
                "SELECT next_group_id FROM etl_runs WHERE run_id = ?", (ctx.run_id,)
            ).fetchone()
            if run_row is None:
                raise RuntimeError(f"Run {ctx.run_id!r} not initialized")
            next_group_id = int(run_row["next_group_id"])

            new_unique = 0
            dup_count = 0

            for post in surviving_posts:
                existing = self.conn.execute(
                    "SELECT group_id FROM dedup_groups WHERE run_id = ? AND dedup_key = ?",
                    (ctx.run_id, post.dedup_key),
                ).fetchone()

                if existing is None:
                    gid = next_group_id
                    next_group_id += 1
                    new_unique += 1
                    post.group_id = gid

                    self.conn.execute(
                        """
                        INSERT INTO dedup_groups (
                            run_id, dedup_key, group_id, representative_post_id, repeated_count
                        ) VALUES (?, ?, ?, ?, 1)
                        """,
                        (ctx.run_id, post.dedup_key, gid, post.post_id),
                    )
                    self.conn.execute(
                        """
                        INSERT INTO unique_posts_stage (run_id, group_id, payload_json)
                        VALUES (?, ?, ?)
                        """,
                        (
                            ctx.run_id,
                            gid,
                            json.dumps(_unique_payload(post), ensure_ascii=False, default=str),
                        ),
                    )
                else:
                    gid = int(existing["group_id"])
                    dup_count += 1
                    post.group_id = gid

                    self.conn.execute(
                        """
                        UPDATE dedup_groups
                        SET repeated_count = repeated_count + 1
                        WHERE run_id = ? AND dedup_key = ?
                        """,
                        (ctx.run_id, post.dedup_key),
                    )
                    self.conn.execute(
                        """
                        INSERT INTO duplicate_posts_stage (run_id, group_id, payload_json)
                        VALUES (?, ?, ?)
                        """,
                        (
                            ctx.run_id,
                            gid,
                            json.dumps(
                                _duplicate_payload(post, gid), ensure_ascii=False, default=str
                            ),
                        ),
                    )

                if post.noise_reason:
                    self.conn.execute(
                        """
                        INSERT INTO noise_posts_stage (run_id, group_id, payload_json)
                        VALUES (?, ?, ?)
                        """,
                        (
                            ctx.run_id,
                            gid,
                            json.dumps(
                                _noise_payload(post, gid), ensure_ascii=False, default=str
                            ),
                        ),
                    )

            if audit_records:
                self.conn.executemany(
                    """
                    INSERT INTO filter_audit (run_id, source_row, post_id, filter_stage, reason)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (ctx.run_id, a.source_row, a.post_id, a.filter_stage, a.reason)
                        for a in audit_records
                    ],
                )

            empty_cnt = sum(1 for a in audit_records if a.filter_stage == "empty_message")
            noise_cnt = sum(1 for a in audit_records if a.filter_stage == "irrelevant_noise")

            self.conn.execute(
                """
                UPDATE etl_runs
                SET last_completed_batch = ?,
                    next_group_id = ?,
                    total_rows_read = total_rows_read + ?,
                    filtered_empty_count = filtered_empty_count + ?,
                    filtered_noise_count = filtered_noise_count + ?,
                    unique_count = unique_count + ?,
                    duplicate_count = duplicate_count + ?,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (
                    batch_index,
                    next_group_id,
                    total_rows_in_batch,
                    empty_cnt,
                    noise_cnt,
                    new_unique,
                    dup_count,
                    _utc_now(),
                    ctx.run_id,
                ),
            )
            self.conn.execute("COMMIT")
            return new_unique, dup_count
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def iter_unique_posts(self, run_id: str) -> Iterator[dict[str, Any]]:
        """Stream unique posts joined with global Repeated_Count ordered by Group_ID."""
        cursor = self.conn.execute(
            """
            SELECT u.group_id, d.repeated_count, u.payload_json
            FROM unique_posts_stage u
            JOIN dedup_groups d
              ON u.run_id = d.run_id AND u.group_id = d.group_id
            WHERE u.run_id = ?
            ORDER BY u.group_id ASC
            """,
            (run_id,),
        )
        for row in cursor:
            payload = json.loads(row["payload_json"])
            payload["Group_ID"] = int(row["group_id"])
            payload["Repeated_Count"] = int(row["repeated_count"])
            yield payload

    def iter_duplicate_posts(self, run_id: str) -> Iterator[dict[str, Any]]:
        """Stream duplicate posts ordered by insertion."""
        cursor = self.conn.execute(
            """
            SELECT payload_json
            FROM duplicate_posts_stage
            WHERE run_id = ?
            ORDER BY id ASC
            """,
            (run_id,),
        )
        for row in cursor:
            yield json.loads(row["payload_json"])

    def iter_noise_posts(self, run_id: str) -> Iterator[dict[str, Any]]:
        """Stream programmatic noise posts ordered by insertion."""
        cursor = self.conn.execute(
            """
            SELECT payload_json
            FROM noise_posts_stage
            WHERE run_id = ?
            ORDER BY id ASC
            """,
            (run_id,),
        )
        for row in cursor:
            yield json.loads(row["payload_json"])

    def iter_audit_records(self, run_id: str) -> Iterator[FilterAuditRecord]:
        """Stream audit records for empty/irrelevant filtered rows."""
        cursor = self.conn.execute(
            """
            SELECT source_row, post_id, filter_stage, reason
            FROM filter_audit
            WHERE run_id = ?
            ORDER BY id ASC
            """,
            (run_id,),
        )
        for row in cursor:
            yield FilterAuditRecord(
                source_row=int(row["source_row"]),
                post_id=str(row["post_id"]),
                filter_stage=str(row["filter_stage"]),
                reason=str(row["reason"]),
            )

    def mark_completed(self, run_id: str) -> Phase1RunSummary:
        self.conn.execute(
            "UPDATE etl_runs SET status = 'COMPLETED', updated_at = ? WHERE run_id = ?",
            (_utc_now(), run_id),
        )
        row = self.conn.execute(
            "SELECT * FROM etl_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return Phase1RunSummary(
            run_id=row["run_id"],
            status=row["status"],
            total_rows_read=int(row["total_rows_read"]),
            filtered_empty_count=int(row["filtered_empty_count"]),
            filtered_noise_count=int(row["filtered_noise_count"]),
            unique_count=int(row["unique_count"]),
            duplicate_count=int(row["duplicate_count"]),
            last_completed_batch=int(row["last_completed_batch"]),
        )

    def mark_failed(self, run_id: str, error: str) -> None:
        self.conn.execute(
            "UPDATE etl_runs SET status = 'FAILED', error_message = ?, updated_at = ? WHERE run_id = ?",
            (error[:1000], _utc_now(), run_id),
        )

    def close(self) -> None:
        self.conn.close()
