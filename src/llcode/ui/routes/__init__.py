"""Register all backend API Flask routes."""
from __future__ import annotations

from flask import Flask

from llcode.ui.execution import ExecutionTracker
from llcode.ui.runtime import AppRuntime
from llcode.ui.web_approval import WebApprovalManager

from .approval import register_approval_routes
from .chat import register_chat_routes
from .feishu import register_feishu_routes
from .providers import register_provider_routes
from .run import register_run_routes
from .session import register_session_routes
from .status import register_status_routes


def register_routes(
    app: Flask,
    runtime: AppRuntime,
    execution: ExecutionTracker,
    approval: WebApprovalManager,
) -> None:
    register_status_routes(app, runtime, execution)
    register_chat_routes(app, runtime, execution)
    register_session_routes(app, runtime, execution)
    register_run_routes(app, runtime, execution)
    register_approval_routes(app, approval)
    register_provider_routes(app, runtime, execution)
    register_feishu_routes(app, runtime)
