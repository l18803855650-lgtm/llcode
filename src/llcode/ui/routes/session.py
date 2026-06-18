"""Session persistence API routes."""
from __future__ import annotations

from flask import Flask, jsonify, request

from llcode.services.api import api_error, api_success
from llcode.services.conversation import ConversationService
from llcode.session.restore import restore_conversation
from llcode.ui.execution import ExecutionTracker
from llcode.ui.runtime import AppRuntime


def register_session_routes(
    app: Flask,
    runtime: AppRuntime,
    execution: ExecutionTracker,
) -> None:
    @app.post("/api/session/new")
    def api_session_new():
        if runtime.agent is not None:
            runtime.agent.reset_session()
        else:
            runtime.agent = runtime.build_agent()
        rec = execution.service.active()
        rec.status = "idle"
        rec.tasks = []
        rec.logs = []
        rec.reply = ""
        rec.error = ""
        execution.service.touch(rec.execution_id)
        return jsonify(api_success({"status": "success"}))

    @app.post("/api/session/interrupt")
    def api_session_interrupt():
        if runtime.agent is not None:
            runtime.agent.request_cancel()
        rec = execution.service.active()
        rec.status = "failed"
        rec.error = "已被用户打断"
        execution.service.touch(rec.execution_id)
        execution.service.log(rec.execution_id, "⏹ 用户打断了当前任务")
        return jsonify(api_success({"status": "success", "execution_id": rec.execution_id}))

    @app.get("/api/v1/conversations")
    def api_conversations():
        store = runtime.session_store()
        service = ConversationService(store)
        return jsonify(api_success({
            "conversations": service.list(limit=50),
            "current_session_id": runtime.agent.session_id if runtime.agent else "",
        }))

    @app.post("/api/v1/conversations")
    def api_conversations_create():
        runtime.ensure_initialized()
        store = runtime.session_store()
        assert runtime.memory is not None
        conv = ConversationService(store).create(project=runtime.memory.core.current_project)
        return jsonify(api_success({"status": "success", "conversation": conv}))

    @app.delete("/api/v1/conversations/<conv_id>")
    def api_conversations_delete(conv_id):
        store = runtime.session_store()
        ok = ConversationService(store).delete(conv_id)
        return jsonify(api_success({"status": "success" if ok else "not_found"}))

    @app.get("/api/v1/conversations/<conv_id>/messages")
    def api_conversations_messages(conv_id):
        store = runtime.session_store()
        return jsonify(api_success({"messages": ConversationService(store).messages(conv_id, limit=200)}))

    @app.post("/api/v1/session/switch")
    def api_session_switch():
        data = request.json or {}
        conv_id = data.get("conversation_id")
        if not conv_id:
            return jsonify(api_error("missing_conversation_id", "缺少 conversation_id")), 400

        store = runtime.session_store()
        if runtime.agent is None:
            runtime.agent = runtime.build_agent()
        if runtime.agent is None:
            return jsonify(api_error("agent_unavailable", "主 Agent 未就绪")), 500

        if not restore_conversation(runtime.agent, store, conv_id):
            return jsonify(api_error("not_found", "会话不存在")), 404

        return jsonify(api_success({
            "status": "success",
            "session_id": runtime.agent.session_id,
        }))
