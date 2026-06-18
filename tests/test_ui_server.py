"""Tests for modular UI server wiring."""
from __future__ import annotations

from pathlib import Path

from llcode.ui.server import create_flask_app, runtime


def test_create_flask_app_registers_routes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runtime.config_path = None
    runtime._inited = False  # noqa: SLF001
    app = create_flask_app()
    client = app.test_client()
    root = client.get("/")
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/chat/status").status_code == 200
    assert root.status_code == 200
    assert root.get_json()["data"]["service"] == "llcode-backend"
    assert client.get("/static/js/app.js").status_code == 404
