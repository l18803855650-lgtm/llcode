"""Status and memory API routes."""
from __future__ import annotations

from flask import Flask, jsonify

from llcode.agents.detection_cache import get_cached_detection
from llcode.services.api import api_success
from llcode.services.agent_registry import AgentRegistryService
from llcode.services.memory import MemoryService
from llcode.ui.execution import ExecutionTracker
from llcode.ui.runtime import AppRuntime


def register_status_routes(
    app: Flask,
    runtime: AppRuntime,
    execution: ExecutionTracker,
) -> None:
    @app.get("/api/status")
    def api_status():
        runtime.ensure_initialized()
        runtime.detected = get_cached_detection(ttl=15.0)
        assert runtime.cfg is not None and runtime.detected is not None and runtime.memory is not None
        agents = AgentRegistryService(runtime.cfg)
        agents.detected = runtime.detected
        active = runtime.cfg.active_provider()
        data = {
            "detected_agents": {k: v.to_dict() for k, v in agents.detected.items()},
            "active_project": {
                "name": runtime.memory.core.current_project,
                "brief": runtime.memory.core.project_brief,
                "user_profile": runtime.memory.core.user_profile,
            },
            "active_provider": {
                "name": active.name if active else "(无)",
                "model": active.model if active else "-",
                "base_url": active.base_url if active else "-",
                "is_real_key": bool(active and active.is_real_key),
            },
            "backend": runtime.agent.backend if runtime.agent else "",
            "settings": {
                "main_backend": runtime.cfg.orchestrator.main_backend,
                "approval_mode": runtime.cfg.orchestrator.approval_mode,
                "planning_mode": runtime.cfg.orchestrator.planning_mode,
                "default_mode": runtime.cfg.orchestrator.default_mode,
                "main_provider": runtime.cfg.orchestrator.main_provider,
                "reasoning_effort": runtime.cfg.orchestrator.reasoning_effort,
            },
            "execution_status": execution.state["status"],
        }
        return jsonify(api_success(data))

    @app.get("/api/memory")
    def api_memory():
        runtime.ensure_initialized()
        assert runtime.memory is not None and runtime.cfg is not None
        data = MemoryService(runtime.memory).snapshot()
        return jsonify(api_success(data))
