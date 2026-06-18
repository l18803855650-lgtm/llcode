"""Approval API routes."""
from __future__ import annotations

from flask import Flask, jsonify, request

from llcode.services.api import api_error, api_success
from llcode.services.approval import ApprovalService
from llcode.ui.web_approval import WebApprovalManager


def register_approval_routes(app: Flask, approval: WebApprovalManager) -> None:
    @app.get("/api/approval/pending")
    def api_approval_pending():
        return jsonify(api_success(ApprovalService(approval).pending()))

    @app.post("/api/approval/action")
    def api_approval_action():
        data = request.json or {}
        req_id = data.get("id")
        entry = ApprovalService(approval).resolve(
            action=(data.get("action") or "deny").strip(),
            reason=(data.get("reason") or "API").strip(),
            request_id=req_id,
        )
        if entry:
            return jsonify(api_success({"status": "success", "id": entry["id"]}))

        approval.prune_done()
        return jsonify(api_error("approval_not_found", "无待审批请求或请求已处理")), 400
