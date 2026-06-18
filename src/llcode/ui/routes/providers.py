"""Provider, agent, settings, and usage API routes."""
from __future__ import annotations

import json

from flask import Flask, jsonify, request

from llcode.services.api import api_error, api_success
from llcode.services.agent_registry import AgentRegistryService
from llcode.services.config_service import ConfigService
from llcode.services.provider import ProviderService
from llcode.services.usage import UsageService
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
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        ok, msg = AgentRegistryService(runtime.cfg, refresh=False).save_custom(data, config_path=runtime.config_path)
        if not ok:
            return jsonify(api_error("invalid_agent", msg)), 400
        runtime.reload()
        return jsonify(api_success({"status": "success"}))

    @app.delete("/api/agents/<name>")
    def api_agents_delete(name):
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        AgentRegistryService(runtime.cfg, refresh=False).remove_custom(name, config_path=runtime.config_path)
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
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        active = runtime.cfg.active_provider()
        context_window = 0
        if active:
            context_window = next(
                (p.max_tokens for n, p in runtime.cfg.providers.items() if n == active.name),
                0,
            )
        data = UsageService().aggregate(
            context_tokens=runtime.agent.context_tokens() if runtime.agent else 0,
            context_window=context_window,
        )
        return jsonify(api_success(data))

    @app.get("/api/settings")
    def api_settings_get():
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        return jsonify(api_success(ConfigService(config_path=runtime.config_path, config=runtime.cfg).settings()))

    @app.post("/api/settings")
    def api_settings_set():
        data = request.json or {}
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        try:
            changed = ConfigService(config_path=runtime.config_path, config=runtime.cfg).set_settings(data)
        except (TypeError, ValueError) as exc:
            return jsonify(api_error("invalid_settings", str(exc))), 400
        runtime.reload()
        return jsonify(api_success({"status": "success", "changed": changed}))
