"""Lightweight OpenAPI contract for LLCode UI backend."""
from __future__ import annotations

from typing import Any


def build_openapi_spec() -> dict[str, Any]:
    envelope = {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "data": {"type": ["object", "null"]},
            "error": {"type": ["object", "null"]},
        },
    }
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "LLCode Backend API",
            "version": "0.6.0",
            "description": "Local modular backend for chat, executions, providers, memory, sessions, approvals, usage, and Feishu.",
        },
        "components": {
            "schemas": {
                "Envelope": envelope,
            },
            "securitySchemes": {
                "LLCodeToken": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "Enabled when ui.auth_token or LLCODE_UI_TOKEN is configured.",
                },
                "LLCodeCsrf": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-CSRF-Token",
                },
            },
        },
        "paths": {
            "/api/status": {"get": _op("Read runtime status")},
            "/api/modules": {"get": _op("Read backend module health")},
            "/api/security": {"get": _op("Read auth/CSRF policy")},
            "/api/openapi.json": {"get": _op("Read OpenAPI document")},
            "/api/chat": {"post": _op("Start a chat execution")},
            "/api/chat/status": {"get": _op("Read active execution status")},
            "/api/executions": {"get": _op("List persisted execution records")},
            "/api/executions/{execution_id}": {"get": _op("Read one execution record")},
            "/api/executions/{execution_id}/cancel": {"post": _op("Cancel one execution")},
            "/api/run": {"post": _op("Start a plan/build run")},
            "/api/providers": {"get": _op("List providers"), "post": _op("Add or update a provider")},
            "/api/providers/test": {"post": _op("Test provider connectivity")},
            "/api/providers/activate": {"post": _op("Activate a provider")},
            "/api/agents": {"post": _op("Add or update a custom local agent")},
            "/api/agents/{name}": {"delete": _op("Remove a custom local agent")},
            "/api/runs/agent-calls": {"get": _op("List recent agent adapter calls")},
            "/api/settings": {"get": _op("Read settings"), "post": _op("Update settings")},
            "/api/memory": {"get": _op("Read memory snapshot")},
            "/api/usage": {"get": _op("Read usage aggregation")},
            "/api/approval/pending": {"get": _op("Read pending approval")},
            "/api/approval/action": {"post": _op("Resolve pending approval")},
            "/api/v1/conversations": {"get": _op("List conversations"), "post": _op("Create conversation")},
            "/api/v1/conversations/{conversation_id}/messages": {"get": _op("List conversation messages")},
            "/api/v1/session/switch": {"post": _op("Restore/switch conversation")},
            "/api/feishu/status": {"get": _op("Read Feishu status")},
            "/api/feishu/credentials": {"post": _op("Save Feishu credentials")},
            "/api/feishu/qr": {"post": _op("Generate Feishu QR")},
            "/api/feishu/start": {"post": _op("Start Feishu bridge")},
            "/api/feishu/stop": {"post": _op("Stop Feishu bridge")},
            "/api/feishu/simulate": {"post": _op("Simulate Feishu message")},
        },
    }


def _op(summary: str) -> dict[str, Any]:
    return {
        "summary": summary,
        "responses": {
            "200": {
                "description": "Envelope response",
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/Envelope"},
                    },
                },
            },
        },
    }
