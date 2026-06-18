"""Track long-running chat/build executions for the API server.

This module is a compatibility wrapper around ``ExecutionService``.  Legacy
callers can still read ``execution.state``; new clients should address runs by
``execution_id``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from llcode.services.execution import ExecutionEventSink, ExecutionService


@dataclass
class ExecutionTracker:
    """Polled execution state plus optional DAG event mirroring."""

    service: ExecutionService = field(default_factory=ExecutionService)
    _patched: bool = False

    @property
    def state(self) -> dict[str, Any]:
        return self.service.active().to_dict()

    def log(self, text: str) -> None:
        self.service.log(self.service.active().execution_id, text)

    def reset(self, task: str, mode: str):
        return self.service.start(task, mode)

    def event_sink(self, execution_id: str | None = None) -> ExecutionEventSink:
        return ExecutionEventSink(
            self.service,
            execution_id or self.service.active().execution_id,
        )

    def patch_dag_executor(self) -> None:
        """Legacy no-op.

        DAG mirroring now uses explicit ``ExecutionEventSink`` injection.  Keep
        this method so older tests/import paths do not break.
        """
        self._patched = True
