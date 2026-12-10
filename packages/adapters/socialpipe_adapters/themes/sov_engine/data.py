"""Loading the spreadsheet and normalizing topic names using an explicit SovConfig."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
from pathlib import Path

import pandas as pd

from .config import SovConfig

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedColumns:
    """Actual spreadsheet column names resolved from the input file."""

    id_col: str
    text_col: str
    topic_col: str


def clean_topic(name: object, topic_aliases: dict[str, str] | None = None) -> str | None:
    """Normalize whitespace and apply configured pack topic aliases."""
    if not isinstance(name, str) or not name.strip():
        return None
    normalized = re.sub(r"\s+", " ", name.strip())
    if topic_aliases:
        return topic_aliases.get(normalized, normalized)
    return normalized


def topic_number(name: str | None) -> int | None:
    """Extract leading topic ID number from labels like '2. Safety & Tolerability'."""
    match = re.match(r"\s*(\d+)\.", name or "")
    return int(match.group(1)) if match else None


def _squash(name: object) -> str:
    """Column name with case, spaces and punctuation ignored."""
    return re.sub(r"[\W_]+", "", str(name).lower())


def _find_column(df: pd.DataFrame, *names: str) -> str | None:
    """Return the file's spelling for the first matching column name, or None."""
    by_key = {_squash(c): c for c in df.columns}
    for name in names:
        key = _squash(name)
        if key in by_key:
            return str(by_key[key])
    return None


def standard_topic_names(df: pd.DataFrame) -> None:
    """Standardize minor spelling variants per topic number to the most common spelling."""
    named = df.dropna(subset=["topic_num"])
    if named.empty:
        return
    best = named.groupby("topic_num")["topic_clean"].agg(lambda s: s.value_counts().index[0])
    for num, name in best.items():
        variants = sorted(set(named.loc[named["topic_num"] == num, "topic_clean"]) - {name})
        if variants:
            log.info("Topic %d is also spelled %s; using '%s' for all", num, variants, name)
    df["topic_clean"] = [
        best.get(n, t) if n == n else t for n, t in zip(df["topic_num"], df["topic_clean"])
    ]


def load(
    path: str | Path,
    cfg: SovConfig,
    sheet: str | None = None,
    text_column: str | None = None,
) -> tuple[pd.DataFrame, ResolvedColumns]:
    """Read posts from XLSX/CSV and normalize topics according to `cfg`."""
    in_path = Path(path)
    if not in_path.exists():
        raise FileNotFoundError(f"Input file not found: {in_path}")

    if str(in_path).lower().endswith(".csv"):
        df = pd.read_csv(in_path)
    else:
        df = pd.read_excel(in_path, sheet_name=sheet or cfg.sheet)

    id_col = _find_column(df, cfg.id_col, "Post ID", "Post_ID")
    topic_col = _find_column(df, cfg.topic_col)
    if text_column:
        text_col = _find_column(df, text_column)
    else:
        text_col = _find_column(df, cfg.text_col, *cfg.text_col_fallbacks)

    missing = [
        want
        for want, got in [
            (cfg.id_col, id_col),
            (cfg.topic_col, topic_col),
            (text_column or cfg.text_col, text_col),
        ]
        if got is None
    ]
    if missing:
        raise ValueError(
            f"{in_path} has no column for {missing}. Columns in file: {list(df.columns)}."
        )

    assert id_col is not None and text_col is not None and topic_col is not None
    log.info("Using '%s' as text, '%s' as id, '%s' as topic", text_col, id_col, topic_col)

    df["topic_clean"] = df[topic_col].map(lambda val: clean_topic(val, cfg.topic_aliases))
    df["topic_num"] = df["topic_clean"].map(topic_number)
    standard_topic_names(df)
    return df, ResolvedColumns(id_col=id_col, text_col=text_col, topic_col=topic_col)


def list_topics(df: pd.DataFrame, cfg: SovConfig) -> dict[int, str]:
    """Return sorted `{topic_number: topic_name}` skipping configured non-relevant/noise labels."""
    topics: dict[int, str] = {}
    skip_words = tuple(w.lower() for w in cfg.skip_topic_words if w)
    for name in df["topic_clean"].dropna().unique():
        if any(w in str(name).lower() for w in skip_words):
            continue
        num = topic_number(str(name))
        if num is None:
            continue
        topics[num] = str(name)
    return dict(sorted(topics.items()))
