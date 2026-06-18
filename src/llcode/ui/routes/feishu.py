"""Feishu integration API routes."""
from __future__ import annotations

from flask import Flask, jsonify, request

from llcode.services.api import api_error, api_success
from llcode.services.feishu import FeishuService
from llcode.config import update_feishu_config
from llcode.feishu import bot_applink, load_feishu_state, make_qr_data_url, save_feishu_state
from llcode.ui.runtime import AppRuntime, FEISHU_STATE_PATH


def register_feishu_routes(app: Flask, runtime: AppRuntime) -> None:
    @app.get("/api/feishu/status")
    def api_feishu_status():
        return jsonify(api_success(FeishuService(runtime).status()))

    @app.post("/api/feishu/credentials")
    def api_feishu_credentials():
        data = request.json or {}
        configured = FeishuService(runtime).save_credentials(data)
        if not configured and not any(k in data and data[k] != "" for k in ("app_id", "app_secret", "encrypt_key", "verification_token", "domain", "auto_reply", "enabled", "project")):
            return jsonify(api_error("empty_feishu_credentials", "无可保存字段")), 400
        return jsonify(api_success({
            "status": "success",
            "configured": configured,
        }))

    @app.post("/api/feishu/qr")
    def api_feishu_qr():
        data = request.json or {}
        runtime.ensure_initialized()
        assert runtime.cfg is not None
        if not (data.get("url") or "").strip() and not bot_applink(runtime.cfg.feishu.app_id):
            return jsonify(api_error("missing_feishu_url", "请先保存 app_id 或提供一个 URL")), 400
        try:
            qr, text = FeishuService(runtime).make_qr(data.get("url") or "")
        except Exception as e:  # noqa: BLE001
            return jsonify(api_error("feishu_qr_failed", str(e))), 500
        return jsonify(api_success({"status": "success", "qr": qr, "url": text}))

    @app.post("/api/feishu/start")
    def api_feishu_start():
        bridge = runtime.get_bridge()
        if not bridge.configured:
            return jsonify(api_error("feishu_not_configured", "请先保存 app_id / app_secret")), 400
        update_feishu_config({"enabled": True}, runtime.config_path)
        status = bridge.start()
        return jsonify(api_success({
            "status": "success",
            "running": status.running,
            "connected": status.connected,
            "last_error": status.last_error,
        }))

    @app.post("/api/feishu/stop")
    def api_feishu_stop():
        bridge = runtime.get_bridge()
        update_feishu_config({"enabled": False}, runtime.config_path)
        status = bridge.stop()
        return jsonify(api_success({"status": "success", "running": status.running}))

    @app.post("/api/feishu/simulate")
    def api_feishu_simulate():
        data = request.json or {}
        text = (data.get("message") or "").strip()
        if not text:
            return jsonify(api_error("empty_message", "消息为空")), 400
        reply = runtime.get_bridge().simulate(text)
        return jsonify(api_success({"status": "success", "reply": reply}))
