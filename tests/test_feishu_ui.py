from __future__ import annotations

from pathlib import Path

import yaml

from llcode.config import load_config
from llcode.ui.app import UiRuntime, build_oauth_url, create_app


def test_feishu_config_loads_from_yaml(tmp_path):
    cfg_path = tmp_path / "local.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "feishu": {
                    "app_id": "cli_test",
                    "app_secret": "secret",
                    "project": "llcode",
                    "mode": "chat",
                    "scopes": ["im:message"],
                },
                "ui": {"host": "127.0.0.1", "port": 8765, "open_browser": False},
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )

    cfg = load_config(str(cfg_path))

    assert cfg.feishu.app_id == "cli_test"
    assert cfg.feishu.scopes == ["im:message"]
    assert cfg.ui.port == 8765


def test_oauth_url_uses_local_callback(tmp_path):
    cfg = load_config()
    cfg.feishu.app_id = "cli_test"
    cfg.ui.host = "127.0.0.1"
    cfg.ui.port = 8765

    url = build_oauth_url(cfg)

    assert "app_id=cli_test" in url
    assert "redirect_uri=http%3A%2F%2F127.0.0.1%3A8765%2Foauth%2Fcallback" in url


def test_ui_home_renders(tmp_path, monkeypatch):
    cfg = load_config()
    cfg.memory.root = str(tmp_path / "memory")
    cfg.ui.open_browser = False
    runtime = UiRuntime(cfg, tmp_path)
    app = create_app(runtime)

    resp = app.test_client().get("/")

    assert resp.status_code == 200
    assert "LLCode 控制台".encode("utf-8") in resp.data
    assert "生成扫码接入二维码".encode("utf-8") in resp.data


def test_scan_pairing_writes_credentials(tmp_path, monkeypatch):
    cfg_path = tmp_path / "local.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "feishu": {"project": "llcode", "mode": "chat", "scopes": []},
                "ui": {"host": "127.0.0.1", "port": 8765, "open_browser": False},
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    cfg = load_config(str(cfg_path))
    cfg.memory.root = str(tmp_path / "memory")
    runtime = UiRuntime(cfg, tmp_path, config_path=str(cfg_path))
    started = []
    def fake_start(self):
        started.append(True)
        return self.status()

    monkeypatch.setattr("llcode.feishu.bridge.FeishuBridge.start", fake_start)

    def fake_register_app(on_qr_code, on_status_change=None, **kwargs):
        on_qr_code({"url": "https://accounts.feishu.cn/page/launcher?ticket=abc", "expire_in": 600})
        assert kwargs["source"] == "llcode"
        if on_status_change:
            on_status_change({"status": "polling"})
        return {"client_id": "cli_test", "client_secret": "secret_test", "user_info": {"open_id": "ou_test"}}

    ok, message = runtime.run_app_registration(register_app_func=fake_register_app)
    saved = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    state = runtime.feishu_state

    assert ok is True
    assert message == "飞书扫码接入完成"
    assert saved["feishu"]["app_id"] == "cli_test"
    assert saved["feishu"]["app_secret"] == "secret_test"
    assert saved["feishu"]["enabled"] is True
    assert state.registration_status == "paired"
    assert state.registration_url == ""
    assert started


def test_bridge_status_without_config(tmp_path):
    cfg = load_config()
    cfg.memory.root = str(tmp_path / "memory")
    cfg.feishu.app_id = ""
    cfg.feishu.app_secret = ""
    runtime = UiRuntime(cfg, tmp_path)

    status = runtime.bridge.start()

    assert status.configured is False
    assert status.running is False
