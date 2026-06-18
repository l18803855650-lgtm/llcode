"""Feishu bridge facade."""
from __future__ import annotations

from llcode.config import PROJECT_ROOT
from llcode.config import update_feishu_config
from llcode.feishu import bot_applink, load_feishu_state, make_qr_data_url, save_feishu_state

FEISHU_STATE_PATH = PROJECT_ROOT / "data" / "feishu_state.json"


class FeishuService:
    def __init__(self, runtime):
        self.runtime = runtime

    def status(self) -> dict:
        self.runtime.ensure_initialized()
        assert self.runtime.cfg is not None
        st = load_feishu_state(FEISHU_STATE_PATH)
        bridge = self.runtime.get_bridge()
        status = bridge.status()
        return {
            "configured": status.configured,
            "available": status.available,
            "running": status.running,
            "connected": status.connected,
            "reply_ready": status.reply_ready,
            "reply_backend": status.reply_backend,
            "reply_detail": status.reply_detail,
            "auto_reply": self.runtime.cfg.feishu.auto_reply,
            "enabled": self.runtime.cfg.feishu.enabled,
            "app_id": self.runtime.cfg.feishu.app_id,
            "app_id_masked": self.runtime.mask_key(self.runtime.cfg.feishu.app_id),
            "last_error": status.last_error,
            "last_event_at": status.last_event_at,
            "events": st.events[-20:],
            "qr": st.registration_qr_svg,
        }

    def save_credentials(self, data: dict) -> bool:
        updates = {}
        for key in (
            "app_id",
            "app_secret",
            "encrypt_key",
            "verification_token",
            "domain",
            "auto_reply",
            "enabled",
            "project",
        ):
            if key in data and data[key] != "":
                updates[key] = data[key]
        if not updates:
            return False
        update_feishu_config(updates, self.runtime.config_path)
        self.runtime.reload()
        self.runtime.bridge = self.runtime.build_bridge()
        return self.runtime.get_bridge().configured

    def make_qr(self, url: str = "") -> tuple[str, str]:
        assert self.runtime.cfg is not None
        text = (url or "").strip() or bot_applink(self.runtime.cfg.feishu.app_id)
        qr = make_qr_data_url(text)
        st = load_feishu_state(FEISHU_STATE_PATH)
        st.registration_qr_svg = qr
        st.registration_url = text
        save_feishu_state(FEISHU_STATE_PATH, st)
        return qr, text
