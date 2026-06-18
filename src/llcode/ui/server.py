"""LLCode backend API server.

Route handlers live under ``llcode.ui.routes``.  This module only wires the
shared runtime, security checks, service discovery, and OpenAPI endpoint.
"""
from __future__ import annotations

import logging
import threading
import webbrowser
from pathlib import Path

from flask import Flask, jsonify, request

from llcode.version import __version__
from llcode.services.api import api_error, api_success
from llcode.services.health import BackendHealthService
from llcode.services.openapi import build_openapi_spec
from llcode.services.security import SecurityService
from llcode.ui.execution import ExecutionTracker
from llcode.ui.routes import register_routes
from llcode.ui.runtime import AppRuntime
from llcode.ui.web_approval import WebApprovalManager

logger = logging.getLogger("llcode.ui_server")

runtime = AppRuntime()
execution = ExecutionTracker()
approval = WebApprovalManager()

# Backward-compatible alias for integrations that still import the legacy
# singleton state dict.
execution_state = execution.state


def ensure_runtime() -> None:
    runtime.ensure_initialized()


def reload_runtime() -> None:
    runtime.reload()


def create_flask_app() -> Flask:
    runtime.ensure_initialized()
    execution.patch_dag_executor()
    approval.log = execution.log
    approval.install()
    assert runtime.cfg is not None
    security = SecurityService(runtime.cfg)

    app = Flask(__name__, static_folder=None)
    app.config["JSON_AS_ASCII"] = False

    @app.before_request
    def enforce_security():
        if request.method == "OPTIONS":
            response = jsonify({"ok": True})
            response.headers["Access-Control-Allow-Origin"] = "*"
            response.headers["Access-Control-Allow-Headers"] = "*"
            response.headers["Access-Control-Allow-Methods"] = "*"
            return response
        if not request.path.startswith("/api/"):
            return None
        ok, msg = security.check_auth(request)
        if not ok:
            return jsonify(api_error("unauthorized", msg)), 401
        ok, msg = security.check_csrf(request)
        if not ok:
            return jsonify(api_error("csrf_failed", msg)), 403
        return None

    @app.after_request
    def add_cors_headers(response):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "*"
        return response

    @app.get("/")
    def index():
        assert runtime.cfg is not None
        return jsonify(
            api_success(
                {
                    "service": "llcode-backend",
                    "version": __version__,
                    "status": "ok",
                    "docs": "/api/openapi.json",
                    "security": "/api/security",
                }
            )
        )

    @app.get("/api/security")
    def api_security():
        return jsonify(api_success(security.public_state()))

    @app.get("/api/openapi.json")
    def api_openapi():
        return jsonify(api_success(build_openapi_spec()))

    @app.get("/api/modules")
    def api_modules():
        return jsonify(api_success(
            BackendHealthService(runtime, execution, approval, security).snapshot()
        ))

    register_routes(app, runtime, execution, approval)
    return app


def run_ui(config, project_root: Path, *, config_path: str | None = None) -> None:
    """Start the local backend API server and optional Feishu bridge."""
    runtime.config_path = config_path
    runtime.cfg = config
    runtime._inited = True  # noqa: SLF001
    runtime.reload()

    app = create_flask_app()

    if config.feishu.enabled and config.feishu.app_id and config.feishu.app_secret:
        try:
            bridge = runtime.get_bridge()
            if bridge._sdk_available():  # noqa: SLF001
                bridge.start()
                logger.info("Feishu bridge started")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Feishu bridge auto-start failed: %s", exc)

    url = f"http://{config.ui.host}:{config.ui.port}"
    if config.ui.open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    logger.info("LLCode API server listening on %s", url)
    app.run(host=config.ui.host, port=config.ui.port, debug=False, use_reloader=False)
