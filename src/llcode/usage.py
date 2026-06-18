"""Token 用量记录与聚合。

每次 LLM / 子 agent 调用把 token 用量追加到 data/usage.jsonl, 然后按
天 / 近 7 日 / 近 30 日 / 按模型 聚合, 供控制台展示。零依赖、可读。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _usage_path() -> Path:
    from .config import PROJECT_ROOT
    p = PROJECT_ROOT / "data" / "usage.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def record_usage(*, source: str, model: str, provider: str = "",
                 input_tokens: int = 0, output_tokens: int = 0,
                 total_tokens: int = 0, cost_usd: float = 0.0) -> None:
    """记录一次 token 用量。source 例: 'main' 或子 agent 名。"""
    if not total_tokens:
        total_tokens = int(input_tokens) + int(output_tokens)
    rec = {
        "ts": dt.datetime.now().isoformat(timespec="seconds"),
        "date": dt.date.today().isoformat(),
        "source": source,
        "provider": provider,
        "model": model or "(unknown)",
        "input_tokens": int(input_tokens),
        "output_tokens": int(output_tokens),
        "total_tokens": int(total_tokens),
        "cost_usd": round(float(cost_usd or 0.0), 6),
    }
    try:
        with _usage_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as e:  # noqa: BLE001
        logger.debug(f"usage 写入失败: {e}")


def record_usage_obj(source: str, model: str, usage: Any, provider: str = "") -> None:
    """从 OpenAI usage 对象 (有 prompt_tokens/completion_tokens/total_tokens) 记录。"""
    if usage is None:
        return
    def g(*names):
        for n in names:
            v = getattr(usage, n, None)
            if v is None and isinstance(usage, dict):
                v = usage.get(n)
            if v is not None:
                return v
        return 0
    record_usage(
        source=source, model=model, provider=provider,
        input_tokens=g("prompt_tokens", "input_tokens"),
        output_tokens=g("completion_tokens", "output_tokens"),
        total_tokens=g("total_tokens"),
    )


def record_agent_output_usage(agent: str, output: str) -> None:
    """尽力从子 agent 的 JSON 输出里解析 token 用量 (claude/codex 风格) 并记录。"""
    if not output:
        return
    for line in reversed(output.splitlines()):
        line = line.strip()
        if not line.startswith("{") or '"usage"' not in line:
            continue
        try:
            d = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        usage = d.get("usage") or {}
        model = ""
        mu = d.get("modelUsage") or {}
        if isinstance(mu, dict) and mu:
            model = next(iter(mu.keys()), "")
        inp = usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0
        out = usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0
        cost = d.get("total_cost_usd", 0.0) or 0.0
        if inp or out:
            record_usage(source=agent, model=model or agent, input_tokens=int(inp),
                         output_tokens=int(out), cost_usd=float(cost))
            return


def _load() -> list[dict[str, Any]]:
    path = _usage_path()
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def aggregate() -> dict[str, Any]:
    """聚合: 今天 / 近 7 日 / 近 30 日 / 总计, 以及按模型、按天。"""
    rows = _load()
    today = dt.date.today()
    d7 = today - dt.timedelta(days=6)
    d30 = today - dt.timedelta(days=29)

    def _bucket():
        return {"input": 0, "output": 0, "total": 0, "cost": 0.0, "calls": 0}

    spans = {"today": _bucket(), "week": _bucket(), "month": _bucket(), "all": _bucket()}
    by_model: dict[str, dict[str, Any]] = {}
    by_day: dict[str, int] = {}

    for r in rows:
        try:
            d = dt.date.fromisoformat(r.get("date", ""))
        except Exception:  # noqa: BLE001
            d = today
        inp = int(r.get("input_tokens", 0))
        out = int(r.get("output_tokens", 0))
        tot = int(r.get("total_tokens", inp + out))
        cost = float(r.get("cost_usd", 0.0))
        model = r.get("model", "(unknown)")

        def add(b):
            b["input"] += inp; b["output"] += out; b["total"] += tot
            b["cost"] += cost; b["calls"] += 1

        add(spans["all"])
        if d >= d30:
            add(spans["month"])
        if d >= d7:
            add(spans["week"])
        if d == today:
            add(spans["today"])

        m = by_model.setdefault(model, _bucket())
        add(m)
        by_day[r.get("date", today.isoformat())] = by_day.get(r.get("date", today.isoformat()), 0) + tot

    for b in spans.values():
        b["cost"] = round(b["cost"], 4)
    for b in by_model.values():
        b["cost"] = round(b["cost"], 4)
    # 近 14 天趋势
    trend = []
    for i in range(13, -1, -1):
        day = (today - dt.timedelta(days=i)).isoformat()
        trend.append({"date": day, "total": by_day.get(day, 0)})

    return {"spans": spans, "by_model": by_model, "trend": trend}
