"""HTTP response helpers used by Flask routes.

Routes expose a stable ``{ok, data, error}`` envelope and may still merge
legacy top-level fields for compatibility with older API clients.
"""
from __future__ import annotations

from typing import Any


def api_success(data: dict[str, Any] | None = None, **legacy: Any) -> dict[str, Any]:
    """Return a success envelope plus optional backward-compatible fields."""
    payload = data or {}
    out: dict[str, Any] = {"ok": True, "data": payload, "error": None}
    out.update(payload)
    out.update(legacy)
    return out


def api_error(
    code: str,
    message: str,
    *,
    detail: Any = None,
    status: str = "error",
    **legacy: Any,
) -> dict[str, Any]:
    """Return an error envelope plus legacy ``status/message`` fields."""
    err = {"code": code, "message": message, "detail": detail}
    out: dict[str, Any] = {"ok": False, "data": None, "error": err}
    out.update({"status": status, "message": message})
    out.update(legacy)
    return out
