"""Provider, agent, settings, and usage API routes."""
from __future__ import annotations

import json

from flask import Flask, jsonify, request

from llcode.services.api import api_error, api_success
from llcode.services.provider import ProviderService
from llcode.config import (
    add_agent_to_config,
    remove_agent_from_config,
    set_orchestrator_setting,
)
from llcode.ui.execution import ExecutionTracker
from llcode.ui.runtime import AppRuntime, DATA_DIR


def register_provider_routes(
    app: Flask,
    runtime: AppRuntime,
    execution: ExecutionTracker,
) -> None:
    @app.get("/api/providers")
    def api_providers():
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        providers = ProviderService(runtime.cfg, config_path=runtime.config_path)
        return jsonify(api_success({
            "providers": providers.list(),
            "main_provider": runtime.cfg.orchestrator.main_provider,
        }))

    @app.post("/api/providers")
    def api_providers_add():
        data = request.json or {}
        name = (data.get("name") or "").strip()
        if not name:
            return jsonify(api_error("empty_provider_name", "提供商名称为空")), 400
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        ok, msg = ProviderService(runtime.cfg, config_path=runtime.config_path).save(data)
        runtime.reload()
        return jsonify(api_success({"status": "success", "tested": ok, "test_message": msg}))

    @app.delete("/api/providers/<name>")
    def api_providers_delete(name):
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        ProviderService(runtime.cfg, config_path=runtime.config_path).remove(name)
        runtime.reload()
        return jsonify(api_success({"status": "success"}))

    @app.post("/api/providers/test")
    def api_providers_test():
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        data = request.json or {}
        ok, msg = ProviderService(runtime.cfg, config_path=runtime.config_path).test(data)
        status = "success" if ok else "error"
        return jsonify(api_success({"status": status, "message": msg, "tested": ok}))

    @app.post("/api/providers/activate")
    def api_providers_activate():
        data = request.json or {}
        name = (data.get("name") or "").strip()
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        ProviderService(runtime.cfg, config_path=runtime.config_path).activate(name)
        runtime.reload()
        return jsonify(api_success({"status": "success"}))

    @app.post("/api/agents")
    def api_agents_add():
        data = request.json or {}
        name = (data.get("name") or "").strip()
        command = (data.get("command") or "").strip()
        if not name or not command:
            return jsonify(api_error(
                "invalid_agent",
                "需要 name 和 command（命令里用 {prompt} 占位）",
            )), 400
        if "{prompt}" not in command:
            command = command + " {prompt}"
        add_agent_to_config(
            name,
            command,
            int(data.get("timeout") or 300),
            config_path=runtime.config_path,
        )
        runtime.reload()
        return jsonify(api_success({"status": "success"}))

    @app.delete("/api/agents/<name>")
    def api_agents_delete(name):
        remove_agent_from_config(name, runtime.config_path)
        runtime.reload()
        return jsonify(api_success({"status": "success"}))

    @app.get("/api/runs/agent-calls")
    def api_agent_calls():
        path = DATA_DIR / "runs" / "agent_calls.jsonl"
        items = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines()[-50:]:
                line = line.strip()
                if not line:
                    continue
                try:
                    items.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    continue
        return jsonify(api_success({"calls": list(reversed(items))}))

    @app.get("/api/usage")
    def api_usage():
        from llcode.usage import aggregate

        data = aggregate()
        data["context_tokens"] = runtime.agent.context_tokens() if runtime.agent else 0
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        active = runtime.cfg.active_provider()
        data["context_window"] = 0
        if active:
            data["context_window"] = next(
                (p.max_tokens for n, p in runtime.cfg.providers.items() if n == active.name),
                0,
            )
        return jsonify(api_success(data))

    @app.get("/api/settings")
    def api_settings_get():
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        orchestrator = runtime.cfg.orchestrator
        return jsonify(api_success({
            "main_backend": orchestrator.main_backend,
            "main_local_agent": orchestrator.main_local_agent,
            "default_mode": orchestrator.default_mode,
            "planning_mode": orchestrator.planning_mode,
            "approval_mode": orchestrator.approval_mode,
            "max_concurrency": orchestrator.max_concurrency,
            "main_provider": orchestrator.main_provider,
            "reasoning_effort": orchestrator.reasoning_effort,
        }))

    @app.post("/api/settings")
    def api_settings_set():
        data = request.json or {}
        for key in (
            "main_backend",
            "main_local_agent",
            "default_mode",
            "planning_mode",
            "approval_mode",
            "max_concurrency",
            "main_provider",
            "reasoning_effort",
        ):
            if key in data:
                val = data[key]
                if key == "max_concurrency":
                    val = int(val)
                set_orchestrator_setting(key, val, runtime.config_path)
        runtime.reload()
        return jsonify(api_success({"status": "success"}))
