"""Backend module health and capability reporting."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llcode.config import PROJECT_ROOT


def _module(name: str, ok: bool, *, status: str = "", detail: str = "", **extra: Any) -> dict[str, Any]:
    state = status or ("ready" if ok else "error")
    out: dict[str, Any] = {
        "name": name,
        "ok": ok,
        "status": state,
        "detail": detail,
    }
    out.update(extra)
    return out


@dataclass
class BackendHealthService:
    """Lightweight readiness checks for frontend module gating.

    The checks are intentionally local and cheap: no provider network test, no
    agent process launch, and no Feishu connection start.
    """

    runtime: Any
    execution: Any
    approval: Any
    security: Any | None = None

    def snapshot(self) -> dict[str, Any]:
        self.runtime.ensure_initialized()
        modules = [
            self._config(),
            self._providers(),
            self._agents(),
            self._memory(),
            self._conversations(),
            self._executions(),
            self._approvals(),
            self._feishu(),
            self._usage(),
            self._security(),
        ]
        return {
            "project_root": str(PROJECT_ROOT),
            "ready": all(item["ok"] for item in modules),
            "modules": modules,
        }

    def _config(self) -> dict[str, Any]:
        cfg = self.runtime.cfg
        return _module(
            "config",
            cfg is not None,
            detail="配置已加载" if cfg is not None else "配置未加载",
            config_path=self.runtime.config_path or "",
        )

    def _providers(self) -> dict[str, Any]:
        cfg = self.runtime.cfg
        if cfg is None:
            return _module("providers", False, detail="配置未加载", count=0, active="")
        active = cfg.active_provider()
        count = len(cfg.providers)
        return _module(
            "providers",
            True,
            status="ready" if active else "not_configured",
            detail="已有可用模型接入" if active else "未配置真实模型密钥，将使用本地兜底能力",
            count=count,
            active=active.name if active else "",
        )

    def _agents(self) -> dict[str, Any]:
        detected = self.runtime.detected or {}
        runnable = [
            name for name, info in detected.items()
            if getattr(info, "found", False)
            and getattr(info, "non_interactive_ok", False)
            and getattr(info, "status", "") in {"ready", "warning"}
        ]
        return _module(
            "agents",
            True,
            status="ready" if runnable else ("detected" if detected else "not_detected"),
            detail=f"可运行本地智能体 {len(runnable)} 个" if runnable else "未发现可非交互运行的本地智能体",
            count=len(detected),
            runnable=runnable,
        )

    def _memory(self) -> dict[str, Any]:
        memory = self.runtime.memory
        root = getattr(memory, "root", None)
        ok = bool(memory and root)
        return _module(
            "memory",
            ok,
            detail="记忆存储可用" if ok else "记忆存储未初始化",
            root=str(root or ""),
            exists=Path(root).exists() if root else False,
        )

    def _conversations(self) -> dict[str, Any]:
        try:
            store = self.runtime.session_store()
            rows = store.list_conversations(limit=1)
            return _module(
                "conversations",
                True,
                detail="会话存储可用",
                sample_count=len(rows),
            )
        except Exception as exc:  # noqa: BLE001
            return _module("conversations", False, detail=str(exc))

    def _executions(self) -> dict[str, Any]:
        try:
            rows = self.execution.service.list(limit=1)
            return _module(
                "executions",
                True,
                detail="执行中心可用",
                active_id=self.execution.service.active().execution_id,
                sample_count=len(rows),
            )
        except Exception as exc:  # noqa: BLE001
            return _module("executions", False, detail=str(exc))

    def _approvals(self) -> dict[str, Any]:
        try:
            active = self.approval.active_request()
            return _module(
                "approvals",
                True,
                detail="审批队列可用",
                active=bool(active),
            )
        except Exception as exc:  # noqa: BLE001
            return _module("approvals", False, detail=str(exc))

    def _feishu(self) -> dict[str, Any]:
        cfg = self.runtime.cfg
        if cfg is None:
            return _module("feishu", False, detail="配置未加载")
        configured = bool(cfg.feishu.app_id and cfg.feishu.app_secret)
        return _module(
            "feishu",
            True,
            status="ready" if configured else "not_configured",
            detail="飞书凭证已配置" if configured else "飞书未配置，可按需启用",
            enabled=cfg.feishu.enabled,
        )

    def _usage(self) -> dict[str, Any]:
        return _module("usage", True, detail="用量聚合可用")

    def _security(self) -> dict[str, Any]:
        if self.security is None:
            return _module("security", True, detail="未注入安全服务")
        return _module(
            "security",
            True,
            detail="安全策略可用",
            auth_required=self.security.auth_required,
            csrf_enabled=self.security.csrf_enabled and self.security.auth_required,
        )
