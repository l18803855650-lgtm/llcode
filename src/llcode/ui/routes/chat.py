"""Chat and SSE API routes."""
from __future__ import annotations

import threading

from flask import Flask, Response, jsonify, request

from llcode.services.api import api_error, api_success
from llcode.ui.execution import ExecutionTracker
from llcode.ui.runtime import AppRuntime
from llcode.ui.sse import get_broker, sse_event


def register_chat_routes(
    app: Flask,
    runtime: AppRuntime,
    execution: ExecutionTracker,
) -> None:
    @app.post("/api/chat")
    def api_chat():
        if execution.state["status"] == "running":
            return jsonify(api_error("execution_running", "已有任务在运行")), 400
        data = request.json or {}
        msg = (data.get("message") or "").strip()
        if not msg:
            return jsonify(api_error("empty_message", "消息为空")), 400

        plan_mode = bool(data.get("plan_mode", False))
        reasoning = data.get("reasoning_effort", None)
        client_id = data.get("client_id", "")
        if runtime.agent is None:
            runtime.agent = runtime.build_agent()
        rec = execution.reset(msg, "plan" if plan_mode else "chat")
        execution.service.log(rec.execution_id, f"💬 你: {msg}")
        rec.backend = runtime.agent.backend if runtime.agent else ""
        rec.phase = "主 Agent 思考中..."

        def run():
            broker = get_broker() if client_id else None
            try:
                if runtime.agent is None:
                    rec.reply = (
                        "LLCode 主 Agent 未就绪：请到「模型」页配置一个真实的 "
                        "LLM 提供商，或安装可非交互调用的本地 codex。"
                    )
                    rec.status = "completed"
                    execution.service.touch(rec.execution_id)
                    execution.service.log(rec.execution_id, "⚠ 无可用主 Agent 后端")
                    return

                def on_think(text):
                    rec.reasoning = (rec.reasoning or "") + text
                    if not rec.phase.startswith(
                        ("执行", "读取", "写入", "列目录", "正在调用")
                    ):
                        rec.phase = "主 Agent 思考中..."
                    if broker:
                        broker.publish(client_id, "reasoning", {"text": text})

                def on_phase(phase):
                    rec.phase = phase
                    execution.service.log(rec.execution_id, f"⚙ {phase}")
                    if broker:
                        broker.publish(client_id, "phase", {"text": phase})

                def on_chunk(chunk):
                    execution.service.log(rec.execution_id, f"  {chunk}")
                    if broker:
                        broker.publish(client_id, "token", {"text": chunk})

                res = runtime.agent.chat(
                    msg,
                    on_chunk=on_chunk,
                    plan_mode=plan_mode,
                    reasoning_effort=reasoning,
                    on_reasoning=on_think,
                    on_phase=on_phase,
                    event_sink=execution.event_sink(rec.execution_id),
                )
                rec.reply = res.reply_text
                rec.reasoning = res.reasoning or rec.reasoning
                rec.context_tokens = runtime.agent.context_tokens()
                rec.phase = "完成"
                rec.status = "completed"
                execution.service.touch(rec.execution_id)
                if broker:
                    broker.publish(
                        client_id,
                        "done",
                        {
                            "reply": res.reply_text,
                            "reasoning": res.reasoning or "",
                            "context_tokens": runtime.agent.context_tokens(),
                            "execution_id": rec.execution_id,
                        },
                    )
            except Exception as e:  # noqa: BLE001
                rec.status = "failed"
                rec.error = str(e)
                execution.service.touch(rec.execution_id)
                execution.service.log(rec.execution_id, f"✗ 错误: {e}")
                if broker:
                    broker.publish(client_id, "error", {"message": str(e)})

        threading.Thread(target=run, daemon=True).start()
        return jsonify(api_success({
            "status": "processing",
            "client_id": client_id or "",
            "execution_id": rec.execution_id,
        }))

    @app.get("/api/v1/chat/stream/<client_id>")
    def api_chat_stream(client_id):
        broker = get_broker()

        def generate():
            for event in broker.subscribe(client_id, timeout=300):
                yield sse_event(event["type"], event["data"])

        return Response(
            generate(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/chat/status")
    def api_chat_status():
        return jsonify(api_success(execution.state))

    @app.get("/api/executions/<execution_id>")
    def api_execution_get(execution_id):
        rec = execution.service.get(execution_id)
        if rec is None:
            return jsonify(api_error("not_found", "执行记录不存在")), 404
        return jsonify(api_success(rec.to_dict()))

    @app.get("/api/executions")
    def api_executions_list():
        try:
            limit = int(request.args.get("limit", "50"))
        except ValueError:
            limit = 50
        return jsonify(api_success({"executions": execution.service.list(limit=limit)}))

    @app.post("/api/executions/<execution_id>/cancel")
    def api_execution_cancel(execution_id):
        ok = execution.service.cancel(execution_id)
        if runtime.agent is not None:
            runtime.agent.request_cancel()
        if not ok:
            return jsonify(api_error("not_found", "执行记录不存在")), 404
        return jsonify(api_success({"status": "success", "execution_id": execution_id}))
