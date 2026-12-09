"""SQLite StateStore adapter for global deduplication, staging, audit, and resume."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from socialpipe_ports.models import (
    CachedClassification,
    FilterAuditRecord,
    Phase1RunSummary,
    Post,
    RunContext,
)
from socialpipe_ports.state import IncompatibleResumeError


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _unique_payload(
    post: Post, unique_columns: tuple[str, ...] = ()
_DEFAULT_UNIQUE_COLUMNS: tuple[str, ...] = (
    "Post ID",
    "SenderUserId",
    "SenderScreenName",
    "SenderProfileLink",
    "Sender Followers Count",
    "SenderInfluencerScore",
    "SenderAge",
    "SenderGender",
    "Message",
    "CreatedTime",
    "CountryCode",
    "Sentiment",
    "Entity Bucket",
    "Drug Mentions",
    "Year-Month",
    "Speaker_Voice",
    "Brand_Sentiment",
    "Competitor_Sentiment",
    "Domain_Sentiment",
    "topics",
    "theme",
    "justification",
)

_DEFAULT_NOISE_COLUMNS: tuple[str, ...] = (
    "Group_ID",
    "source_row",
    "Post ID",
    "UniversalMessageId",
    "SenderUserId",
    "SenderScreenName",
    "Message",
    "CreatedTime",
    "CountryCode",
    "Year-Month",
    "noise_reason",
)

_DEFAULT_DUPLICATE_COLUMNS: tuple[str, ...] = (
    "Group_ID",
    "Post ID",
    "UniversalMessageId",
    "SenderUserId",
    "SenderScreenName",
    "Message",
    "CreatedTime",
    "CountryCode",
    "Year-Month",
)


def _lookup_dynamic_value(post: Post, col: str, base: dict[str, Any]) -> Any:
    """Resolve `col` dynamically from Post metadata, entity sentiments, LLM outputs, or raw_row."""
    if col in base:
        return base[col]
    col_lower = col.strip().lower()
    if col_lower.endswith("_sentiment") and post.entity_sentiments:
        return post.entity_sentiments.get(col_lower)
    if post.llm_outputs:
        if col in post.llm_outputs:
            val = post.llm_outputs[col]
            return ", ".join(str(x) for x in val) if isinstance(val, list) else val
        col_snake = col_lower.replace(" ", "_").replace("-", "_")
        for k, val in post.llm_outputs.items():
            k_norm = str(k).strip().lower()
            if k_norm == col_lower or k_norm == col_snake:
                return ", ".join(str(x) for x in val) if isinstance(val, list) else val
    return post.raw_row.get(col)


def _project_post_payload(
    post: Post,
    columns: tuple[str, ...],
    default_columns: tuple[str, ...],
    *,
    group_id: int | None = None,
    exclude: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build Phase 1 metadata payload for Unique Posts (Phase 2 fields remain None)."""
    """Project `post` metadata, LLM outputs, and raw_row into a dynamic stage payload."""
    drugs = post.drugs_mentioned if post.drugs_mentioned else post.pre_drugs
    base: dict[str, Any] = {
        "Group_ID": group_id if group_id is not None else post.group_id,
        "Repeated_Count": post.repeated_count,
        "source_row": post.source_row,
        "Post ID": post.post_id,
        "UniversalMessageId": post.universal_message_id,
        "SenderUserId": post.sender_user_id,
        "SenderScreenName": post.sender_screen_name,
        "SenderProfileLink": post.sender_profile_link,
        "Sender Followers Count": post.sender_followers_count,
        "SenderInfluencerScore": post.sender_influencer_score,
        "SenderAge": post.sender_age,
        "SenderGender": post.sender_gender,
        "Message": post.clean_text,
        "Message": post.clean_text or post.raw_text,
        "CreatedTime": post.created_time,
        "CountryCode": post.country_code,
        "Year-Month": post.year_month,
        "Sentiment": post.sentiment or None,
        "Entity Bucket": post.entity_bucket or None,
        "Drug Mentions": ", ".join(post.pre_drugs) if post.pre_drugs else None,
        "Year-Month": post.year_month,
        "Speaker_Voice": None,
        "topics": None,
        "theme": None,
        "justification": None,
        "Drug Mentions": ", ".join(drugs) if drugs else None,
        "Speaker_Voice": post.speaker_voice or None,
        "topics": post.primary_topic or None,
        "theme": post.theme or None,
        "justification": post.reason or post.noise_reason or None,
        "noise_reason": post.noise_reason,
    }
    if not unique_columns:
        base.update(
            {
                "Ocrevus_Sentiment": None,
                "Competitor_Sentiment": None,
                "MS_Sentiment": None,
            }
        )
        return base

    target_cols = columns if columns else default_columns
    return {
        col: base.get(col, post.raw_row.get(col))
        for col in unique_columns
        if col not in ("Group_ID", "Repeated_Count")
        col: _lookup_dynamic_value(post, col, base)
        for col in target_cols
        if col not in exclude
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
def _unique_payload(
    post: Post, unique_columns: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Build dynamic metadata payload for Unique Posts."""
    return _project_post_payload(
        post,
        unique_columns,
        _DEFAULT_UNIQUE_COLUMNS,
        exclude=("Group_ID", "Repeated_Count"),
    )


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
def _noise_payload(
    post: Post, group_id: int, noise_columns: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Build dynamic metadata payload for Noise Posts."""
    return _project_post_payload(
        post, noise_columns, _DEFAULT_NOISE_COLUMNS, group_id=group_id
    )


def _duplicate_payload(
    post: Post, group_id: int, duplicate_columns: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Build dynamic metadata payload for Duplicate Posts."""
    return _project_post_payload(
        post, duplicate_columns, _DEFAULT_DUPLICATE_COLUMNS, group_id=group_id
    )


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

            CREATE TABLE IF NOT EXISTS classification_cache (
                cache_key TEXT PRIMARY KEY,
                dedup_key TEXT NOT NULL,
                model TEXT NOT NULL,
                prompt_hash TEXT NOT NULL,
                is_relevant INTEGER NOT NULL,
                speaker_voice TEXT NOT NULL DEFAULT '',
                primary_topic TEXT NOT NULL DEFAULT '',
                sentiment TEXT NOT NULL DEFAULT '',
                entity_sentiments_json TEXT NOT NULL DEFAULT '{}',
                drugs_mentioned_json TEXT NOT NULL DEFAULT '[]',
                confidence REAL,
                reason TEXT NOT NULL DEFAULT '',
                theme TEXT NOT NULL DEFAULT '',
                llm_outputs_json TEXT NOT NULL DEFAULT '{}',
                validation_issues_json TEXT NOT NULL DEFAULT '[]',
                qa_status TEXT NOT NULL DEFAULT '',
                needs_review INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_cls_cache_dedup
                ON classification_cache (dedup_key);
            """
        )
        cols = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(classification_cache)").fetchall()
        }
        if "is_ms_related" in cols and "is_relevant" not in cols:
            self.conn.execute(
                "ALTER TABLE classification_cache RENAME COLUMN is_ms_related TO is_relevant"
            )
        if "llm_outputs_json" not in cols:
            self.conn.execute(
                "ALTER TABLE classification_cache ADD COLUMN llm_outputs_json TEXT NOT NULL DEFAULT '{}'"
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
                            json.dumps(
                                _unique_payload(post, ctx.unique_columns),
                                ensure_ascii=False,
                                default=str,
                            ),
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
                                _duplicate_payload(post, gid, ctx.duplicate_columns),
                                ensure_ascii=False,
                                default=str,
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
                                _noise_payload(post, gid, ctx.noise_columns),
                                ensure_ascii=False,
                                default=str,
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

    def get_classifications(
        self, cache_keys: list[str]
    ) -> dict[str, CachedClassification]:
        """Fetch cached Phase 2 classifications in bounded SQLite IN-chunks."""
        unique_keys = list(dict.fromkeys(k for k in cache_keys if k))
        if not unique_keys:
            return {}

        found: dict[str, CachedClassification] = {}
        chunk_size = 500
        for i in range(0, len(unique_keys), chunk_size):
            chunk = unique_keys[i : i + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT * FROM classification_cache WHERE cache_key IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                found[row["cache_key"]] = CachedClassification(
                    cache_key=str(row["cache_key"]),
                    dedup_key=str(row["dedup_key"]),
                    model=str(row["model"]),
                    prompt_hash=str(row["prompt_hash"]),
                    is_relevant=bool(row["is_relevant"]),
                    speaker_voice=str(row["speaker_voice"] or ""),
                    primary_topic=str(row["primary_topic"] or ""),
                    sentiment=str(row["sentiment"] or ""),
                    entity_sentiments=json.loads(
                        row["entity_sentiments_json"] or "{}"
                    ),
                    drugs_mentioned=json.loads(
                        row["drugs_mentioned_json"] or "[]"
                    ),
                    confidence=(
                        float(row["confidence"])
                        if row["confidence"] is not None
                        else None
                    ),
                    reason=str(row["reason"] or ""),
                    theme=str(row["theme"] or ""),
                    llm_outputs=json.loads(
                        row["llm_outputs_json"] or "{}"
                    ),
                    validation_issues=json.loads(
                        row["validation_issues_json"] or "[]"
                    ),
                    qa_status=str(row["qa_status"] or ""),
                    needs_review=bool(row["needs_review"]),
                )
        return found

    def save_classifications(self, records: list[CachedClassification]) -> int:
        """Atomically upsert cached Phase 2 classifications."""
        if not records:
            return 0
        now = _utc_now()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.executemany(
                """
                INSERT INTO classification_cache (
                    cache_key, dedup_key, model, prompt_hash,
                    is_relevant, speaker_voice, primary_topic, sentiment,
                    entity_sentiments_json, drugs_mentioned_json, confidence,
                    reason, theme, validation_issues_json, qa_status,
                    reason, theme, llm_outputs_json, validation_issues_json, qa_status,
                    needs_review, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    is_relevant = excluded.is_relevant,
                    speaker_voice = excluded.speaker_voice,
                    primary_topic = excluded.primary_topic,
                    sentiment = excluded.sentiment,
                    entity_sentiments_json = excluded.entity_sentiments_json,
                    drugs_mentioned_json = excluded.drugs_mentioned_json,
                    confidence = excluded.confidence,
                    reason = excluded.reason,
                    theme = excluded.theme,
                    llm_outputs_json = excluded.llm_outputs_json,
                    validation_issues_json = excluded.validation_issues_json,
                    qa_status = excluded.qa_status,
                    needs_review = excluded.needs_review,
                    updated_at = excluded.updated_at
                """,
                [
                    (
                        rec.cache_key,
                        rec.dedup_key,
                        rec.model,
                        rec.prompt_hash,
                        1 if rec.is_relevant else 0,
                        rec.speaker_voice,
                        rec.primary_topic,
                        rec.sentiment,
                        json.dumps(rec.entity_sentiments, ensure_ascii=False),
                        json.dumps(rec.drugs_mentioned, ensure_ascii=False),
                        rec.confidence,
                        rec.reason,
                        rec.theme,
                        json.dumps(rec.llm_outputs, ensure_ascii=False),
                        json.dumps(rec.validation_issues, ensure_ascii=False),
                        rec.qa_status,
                        1 if rec.needs_review else 0,
                        now,
                    )
                    for rec in records
                ],
            )
            self.conn.execute("COMMIT")
            return len(records)
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        self.conn.close()
