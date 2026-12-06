"""SocialPipe ports package: vendor-agnostic interfaces and domain models."""

from socialpipe_ports.cleaning import CleanStep, DedupStrategy
from socialpipe_ports.config import ConfigProvider
from socialpipe_ports.models import (
    FilterAuditRecord,
    Phase1RunSummary,
    Post,
    RawRecord,
    RunContext,
)
from socialpipe_ports.routing import Router
from socialpipe_ports.sink import CellLengthExceededError, Sink
from socialpipe_ports.source import SourceConnector, SourceValidationError
from socialpipe_ports.state import IncompatibleResumeError, StateStore
from socialpipe_ports.tagging import RuleTagger, TagResult
from socialpipe_ports.telemetry import Reporter

__all__ = [
    "CellLengthExceededError",
    "CleanStep",
    "ConfigProvider",
    "DedupStrategy",
    "FilterAuditRecord",
    "IncompatibleResumeError",
    "Phase1RunSummary",
    "Post",
    "RawRecord",
    "Reporter",
    "Router",
    "RuleTagger",
    "RunContext",
    "Sink",
    "SourceConnector",
    "SourceValidationError",
    "StateStore",
    "TagResult",
]
