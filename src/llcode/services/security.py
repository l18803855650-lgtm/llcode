"""Optional local API auth and CSRF helpers."""
from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass, field
from typing import Any

from llcode.config import Config


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class SecurityService:
    """Request security policy.

    Default local mode remains frictionless: when no auth token is configured,
    requests are allowed.  Setting ``ui.auth_token`` or ``LLCODE_UI_TOKEN`` turns
    on bearer/header auth and CSRF checks for mutating requests.
    """

    config: Config
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))

    @property
    def auth_required(self) -> bool:
        return bool((self.config.ui.auth_token or "").strip())

    @property
    def csrf_enabled(self) -> bool:
        return bool(self.config.ui.csrf_enabled)

    def token_matches(self, supplied: str) -> bool:
        expected = (self.config.ui.auth_token or "").strip()
        if not expected:
            return True
        return hmac.compare_digest(supplied or "", expected)

    def token_from_request(self, request: Any) -> str:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            return auth.split(" ", 1)[1].strip()
        return request.headers.get("X-LLCode-Token", "") or request.args.get("token", "")

    def check_auth(self, request: Any) -> tuple[bool, str]:
        if not self.auth_required:
            return True, ""
        if self.token_matches(self.token_from_request(request)):
            return True, ""
        return False, "认证失败或缺少访问令牌"

    def check_csrf(self, request: Any) -> tuple[bool, str]:
        if request.method in SAFE_METHODS or not self.auth_required or not self.csrf_enabled:
            return True, ""
        supplied = request.headers.get("X-CSRF-Token", "")
        if hmac.compare_digest(supplied, self.csrf_token):
            return True, ""
        return False, "CSRF token 缺失或无效"

    def public_state(self) -> dict[str, Any]:
        return {
            "auth_required": self.auth_required,
            "csrf_enabled": self.csrf_enabled and self.auth_required,
            "csrf_token": self.csrf_token if self.auth_required else "",
        }
