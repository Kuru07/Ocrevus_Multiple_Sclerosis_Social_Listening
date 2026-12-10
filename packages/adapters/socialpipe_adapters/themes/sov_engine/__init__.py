"""Modular, domain-agnostic Share-of-Voice theme consolidation engine."""

from __future__ import annotations

from typing import Any

from .config import SovConfig, build_sov_config


def run(*args: Any, **kwargs: Any) -> Any:
    """Run the built-in SOV theme consolidation pipeline lazily."""
    from .pipeline import run as _run

    return _run(*args, **kwargs)


__all__ = ["SovConfig", "build_sov_config", "run"]
