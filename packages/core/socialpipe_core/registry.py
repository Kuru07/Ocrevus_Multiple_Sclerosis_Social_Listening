"""Adapter registry resolving adapter classes dynamically by dotted path."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

from socialpipe_ports.sink import Sink
from socialpipe_ports.source import SourceConnector
from socialpipe_ports.state import StateStore

_SOURCE_ADAPTERS: dict[str, str] = {
    ".csv": "socialpipe_adapters.sources.csv:CsvSourceConnector",
    ".xlsx": "socialpipe_adapters.sources.xlsx:XlsxSourceConnector",
    ".xlsm": "socialpipe_adapters.sources.xlsx:XlsxSourceConnector",
}

_STATE_ADAPTERS: dict[str, str] = {
    "sqlite": "socialpipe_adapters.state.sqlite:SqliteStateStore",
}

_SINK_ADAPTERS: dict[str, str] = {
    "xlsx_workbook": "socialpipe_adapters.sinks.xlsx_workbook:XlsxWorkbookSink",
}


def _load_symbol(dotted_path: str) -> Any:
    module_name, symbol_name = dotted_path.split(":", 1)
    module = importlib.import_module(module_name)
    return getattr(module, symbol_name)


def create_source(input_path: str | Path, sheet_name: str | None = None) -> SourceConnector:
    """Create a streaming SourceConnector based on file extension (.csv or .xlsx)."""
    path = Path(input_path)
    ext = path.suffix.lower()
    if ext not in _SOURCE_ADAPTERS:
        raise ValueError(f"Unsupported input format {ext!r}. Phase 1 supports .csv and .xlsx.")
    cls = _load_symbol(_SOURCE_ADAPTERS[ext])
    if ext in (".xlsx", ".xlsm"):
        return cls(path, sheet_name=sheet_name)
    return cls(path)


def create_state_store(db_path: str | Path, backend: str = "sqlite") -> StateStore:
    """Create a StateStore instance for the configured backend."""
    if backend not in _STATE_ADAPTERS:
        raise ValueError(f"Unsupported state backend: {backend!r}")
    cls = _load_symbol(_STATE_ADAPTERS[backend])
    return cls(db_path)


def create_xlsx_sink(
    output_path: str | Path,
    duplicate_columns: list[str],
    unique_columns: list[str],
    sheet_names: list[str] | tuple[str, ...],
    noise_columns: list[str] | None = None,
    fail_on_cell_overflow: bool = True,
) -> Sink:
    """Create a multi-sheet XLSXWorkbookSink instance."""
    cls = _load_symbol(_SINK_ADAPTERS["xlsx_workbook"])
    return cls(
        output_path=output_path,
        duplicate_columns=duplicate_columns,
        unique_columns=unique_columns,
        noise_columns=noise_columns,
        sheet_names=tuple(sheet_names),
        fail_on_cell_overflow=fail_on_cell_overflow,
    )
