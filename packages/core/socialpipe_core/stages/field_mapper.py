"""Configurable source-column validation and mapping stage."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from socialpipe_core.config.schema import FieldMapConfig
from socialpipe_ports.models import Post, RawRecord
from socialpipe_ports.source import SourceValidationError

_YEAR_MONTH_RE = re.compile(r"^(\d{4}-\d{2})")


def _to_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def derive_year_month(created_time: Any) -> str:
    """Extract YYYY-MM from a datetime object or timestamp string."""
    if created_time is None:
        return ""
    if isinstance(created_time, datetime):
        return created_time.strftime("%Y-%m")
    text = str(created_time).strip()
    if not text:
        return ""
    match = _YEAR_MONTH_RE.match(text)
    if match:
        return match.group(1)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m")
        except ValueError:
            continue
    return ""


class FieldMapper:
    """Validates source headers and maps RawRecord dicts to canonical Post objects."""

    def __init__(self, fieldmap: FieldMapConfig) -> None:
        self.fieldmap = fieldmap

    def validate_headers(self, headers: list[str]) -> None:
        """Verify required and configured source columns exist with exact case."""
        header_set = set(headers)
        missing_required = [
            col for col in self.fieldmap.required_source_columns if col not in header_set
        ]
        if missing_required:
            raise SourceValidationError(
                f"Missing required source columns (case-sensitive): {missing_required}"
            )

        # Ensure at least one text resolution column exists in the source
        available_text_cols = [
            col
            for col in self.fieldmap.text_resolution.fallback_columns
            if col in header_set
        ]
        if not available_text_cols:
            raise SourceValidationError(
                "None of the configured text_resolution.fallback_columns "
                f"{self.fieldmap.text_resolution.fallback_columns} exist in source headers."
            )

    def resolve_text(self, row: dict[str, Any]) -> str:
        """Resolve post text according to configured fallback or composite policy."""
        cols = self.fieldmap.text_resolution.fallback_columns
        mode = self.fieldmap.text_resolution.mode

        if mode == "title_plus_message":
            parts: list[str] = []
            for col in cols:
                val = _to_str(row.get(col)).strip()
                if val and val not in parts:
                    parts.append(val)
            return "\n".join(parts)

        for col in cols:
            raw_val = row.get(col)
            if raw_val is not None:
                text = str(raw_val)
                if text.strip():
                    return text
        return ""

    def map_record(self, record: RawRecord) -> Post:
        """Map a RawRecord into a canonical Post."""
        row = record.data
        sc = self.fieldmap.source_columns
        created_val = row.get(sc.get("created_time", "CreatedTime"))

        return Post(
            source_row=record.row_number,
            post_id=_to_str(row.get(sc.get("post_id", "Post ID"))).strip(),
            raw_text=self.resolve_text(row),
            raw_row=row,
            universal_message_id=_to_str(
                row.get(sc.get("universal_message_id", "UniversalMessageId"))
            ).strip(),
            social_network=_to_str(row.get(sc.get("social_network", "SocialNetwork"))).strip(),
            sender_user_id=_to_str(row.get(sc.get("sender_user_id", "SenderUserId"))).strip(),
            sender_screen_name=_to_str(
                row.get(sc.get("sender_screen_name", "SenderScreenName"))
            ).strip(),
            sender_profile_link=_to_str(
                row.get(sc.get("sender_profile_link", "SenderProfileLink"))
            ).strip(),
            sender_followers_count=row.get(
                sc.get("sender_followers_count", "Sender Followers Count"), ""
            ),
            sender_influencer_score=row.get(
                sc.get("sender_influencer_score", "SenderInfluencerScore"), ""
            ),
            sender_age=row.get(sc.get("sender_age", "SenderAge"), ""),
            sender_gender=_to_str(row.get(sc.get("sender_gender", "SenderGender"))).strip(),
            created_time=_to_str(created_val).strip(),
            country_code=_to_str(row.get(sc.get("country_code", "CountryCode"))).strip(),
            language_code=_to_str(row.get(sc.get("language_code", "LanguageCode"))).strip(),
            permalink=_to_str(row.get(sc.get("permalink", "Permalink"))).strip(),
            year_month=derive_year_month(created_val),
        )
