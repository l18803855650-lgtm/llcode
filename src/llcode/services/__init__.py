"""Backend service facade for LLCode.

The service layer keeps UI routes, CLI commands, and integrations from reaching
directly into storage/runtime internals.  Most services are intentionally thin
for now; they define the stable backend boundary that the frontend can call.
"""
from __future__ import annotations

from .api import api_error, api_success
from .config_service import ConfigService
from .context import AppContext
from .execution import ExecutionEventSink, ExecutionRecord, ExecutionService
from .health import BackendHealthService
from .security import SecurityService

__all__ = [
    "AppContext",
    "BackendHealthService",
    "ConfigService",
    "ExecutionEventSink",
    "ExecutionRecord",
    "ExecutionService",
    "SecurityService",
    "api_error",
    "api_success",
]
