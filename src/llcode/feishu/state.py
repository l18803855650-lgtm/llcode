"""Local Feishu connector state.

This file stores non-authoritative local state for the UI. Secrets still live
in config/local.yaml or environment variables.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class FeishuLocalState:
    connected: bool = False
    last_error: str = ""
    last_event_at: str = ""
    last_message: str = ""
    registration_status: str = ""
    registration_url: str = ""
    registration_qr_svg: str = ""
    registration_expires_in: int = 0
    registration_user_info: dict[str, Any] = field(default_factory=dict)
    paired_at: str = ""
    verification_uri: str = ""
    verification_uri_complete: str = ""
    verification_qr_svg: str = ""
    user_code: str = ""
    device_code: str = ""
    expires_in: int = 0
    oauth_code: str = ""
    oauth_state: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)


def load_feishu_state(path: Path) -> FeishuLocalState:
    if not path.exists():
        return FeishuLocalState()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return FeishuLocalState()
        return FeishuLocalState(
            connected=bool(data.get("connected", False)),
            last_error=data.get("last_error", ""),
            last_event_at=data.get("last_event_at", ""),
            last_message=data.get("last_message", ""),
            registration_status=data.get("registration_status", ""),
            registration_url=data.get("registration_url", ""),
            registration_qr_svg=data.get("registration_qr_svg", ""),
            registration_expires_in=int(data.get("registration_expires_in", 0) or 0),
            registration_user_info=(
                data.get("registration_user_info", {})
                if isinstance(data.get("registration_user_info", {}), dict)
                else {}
            ),
            paired_at=data.get("paired_at", ""),
            verification_uri=data.get("verification_uri", ""),
            verification_uri_complete=data.get("verification_uri_complete", ""),
            verification_qr_svg=data.get("verification_qr_svg", ""),
            user_code=data.get("user_code", ""),
            device_code=data.get("device_code", ""),
            expires_in=int(data.get("expires_in", 0) or 0),
            oauth_code=data.get("oauth_code", ""),
            oauth_state=data.get("oauth_state", ""),
            events=data.get("events", []) if isinstance(data.get("events", []), list) else [],
        )
    except Exception:
        return FeishuLocalState()


def save_feishu_state(path: Path, state: FeishuLocalState) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(state)
    if len(data["events"]) > 100:
        data["events"] = data["events"][-100:]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
