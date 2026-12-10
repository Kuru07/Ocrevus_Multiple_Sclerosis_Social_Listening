"""Adapter registry resolving adapter classes dynamically by dotted path."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

from socialpipe_ports.classify import LLMClient
from socialpipe_ports.secrets import SecretsProvider
from socialpipe_ports.sink import ClassifiedSink, Sink
from socialpipe_ports.source import SourceConnector
from socialpipe_ports.state import StateStore
from socialpipe_ports.themes import ThemeConsolidator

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
    "classified_xlsx": "socialpipe_adapters.sinks.xlsx_workbook:ClassifiedXlsxSink",
    "classified_csv": "socialpipe_adapters.sinks.csv:CsvClassifiedSink",
}

_SECRET_ADAPTERS: dict[str, str] = {
    "env": "socialpipe_adapters.secrets.env:EnvSecretsProvider",
}

_LLM_ADAPTERS: dict[str, str] = {
    "gemini": "socialpipe_adapters.llm.gemini:GeminiLLMClient",
}

_THEME_ADAPTERS: dict[str, str] = {
    "sov_modelling": "socialpipe_adapters.themes.sov_modelling:SovModellingConsolidator",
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


def create_classified_sink(
    output_path: str | Path,
    *,
    main_sheet: str = "Unique Posts",
    qa_sheet: str = "QA Review",
    qa_output_path: str | Path | None = None,
    fail_on_cell_overflow: bool = True,
) -> ClassifiedSink:
    """Create a Phase 2 ClassifiedSink (.csv or .xlsx) based on extension."""
    path = Path(output_path)
    ext = path.suffix.lower()
    if ext == ".csv":
        cls = _load_symbol(_SINK_ADAPTERS["classified_csv"])
        return cls(output_path=path, qa_output_path=qa_output_path)
    if ext in (".xlsx", ".xlsm"):
        cls = _load_symbol(_SINK_ADAPTERS["classified_xlsx"])
        return cls(
            output_path=path,
            main_sheet=main_sheet,
            qa_sheet=qa_sheet,
            fail_on_cell_overflow=fail_on_cell_overflow,
        )
    raise ValueError(f"Unsupported classified export format {ext!r}. Use .csv or .xlsx.")


def create_secrets_provider(
    env_file: str | Path | None = None,
    backend: str = "env",
) -> SecretsProvider:
    """Create a SecretsProvider instance for the configured backend."""
    if backend not in _SECRET_ADAPTERS:
        raise ValueError(f"Unsupported secrets backend: {backend!r}")
    cls = _load_symbol(_SECRET_ADAPTERS[backend])
    return cls(env_file=env_file)


def create_llm_client(
    secrets: SecretsProvider,
    secret_ref: str,
    *,
    model: str = "gemini-3.5-flash-lite",
    thinking_level: str = "LOW",
    requests_per_minute: int = 15,
    backend: str = "gemini",
) -> LLMClient:
    """Create a configured LLMClient from SecretsProvider."""
    if backend not in _LLM_ADAPTERS:
        raise ValueError(f"Unsupported LLM backend: {backend!r}")
    cls = _load_symbol(_LLM_ADAPTERS[backend])
    return cls.from_secrets(
        secrets,
        secret_ref,
        model=model,
        thinking_level=thinking_level,
        requests_per_minute=requests_per_minute,
    )


def create_theme_consolidator(
    *,
    sov_dir: str | Path | None = None,
    python_executable: str | None = None,
    leiden: bool = False,
    backend: str = "sov_modelling",
    **kwargs: Any,
) -> ThemeConsolidator:
    """Create a Stage 2 ThemeConsolidator adapter."""
    if backend not in _THEME_ADAPTERS:
        raise ValueError(f"Unsupported theme consolidation backend: {backend!r}")
    cls = _load_symbol(_THEME_ADAPTERS[backend])
    return cls(
        sov_dir=sov_dir,
        python_executable=python_executable,
        leiden=leiden,
        **kwargs,
    )
