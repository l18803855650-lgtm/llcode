"""Agent transport abstractions.

Subprocess remains the default transport today, but the orchestrator can later
add MCP/SDK/HTTP transports behind this interface without changing DAG logic.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol


@dataclass
class TransportRequest:
    command: str
    stdin_text: str = ""
    cwd: str = ""
    env: dict[str, str] | None = None
    timeout: int = 300


@dataclass
class TransportResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    elapsed: float = 0.0
    timed_out: bool = False
    error: str = ""


class AgentTransport(Protocol):
    def run(
        self,
        request: TransportRequest,
        *,
        on_chunk: Callable[[str], None] | None = None,
    ) -> TransportResult:
        ...
