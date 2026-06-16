"""子 agent runner — 主 agent 通过它调用本机 codex/claude/zcode/antigravity。

设计原则 (PLAN §0):
- 子 agent 零二次开发。runner 只做"启动 CLI → 传 prompt → 收 stdout/产出文件 → 返回结构化摘要"。
- 子 agent 自带的 MCP/skill/plugin 由它自己加载, runner 不碰。

返回 AgentRunResult, 包含: 成功标志 / 主 agent 能看懂的摘要 / 产出文件 / 原始输出。
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rich.console import Console

console = Console()


@dataclass
class AgentRunResult:
    agent: str
    success: bool
    summary: str  # 给主 agent 看的一句话结论
    output: str = ""  # 原始 stdout (截断)
    artifacts: list[str] = field(default_factory=list)  # 产出文件路径
    elapsed: float = 0.0
    error: str = ""

    def to_llm_text(self) -> str:
        """渲染成主 agent/LLM 能直接读懂的文本块。"""
        head = f"[{self.agent}] {'✓ 成功' if self.success else '✗ 失败'} ({self.elapsed:.1f}s)"
        body = self.summary or self.output[:1500]
        parts = [head, body]
        if self.artifacts:
            parts.append("产出文件: " + ", ".join(self.artifacts))
        if self.error:
            parts.append(f"错误: {self.error[:500]}")
        return "\n".join(parts)


# 每种 agent 的默认非交互命令模板。{prompt} {outfile} 由 runner 填充。
DEFAULT_TEMPLATES: dict[str, str] = {
    # codex exec: --json 给事件流, --output-last-message 把最终消息写到文件(最可靠)
    "codex": "codex exec -c service_tier=\"fast\" --skip-git-repo-check --sandbox workspace-write --json --output-last-message {outfile} {prompt}",
    "claude": "claude -p --output-format json {prompt}",
    "zcode": "zcode --print {prompt}",
    "antigravity": "agy -p {prompt}",
}


def _quote_prompt(prompt: str) -> str:
    """Windows 下用双引号包住 prompt, 并转义内部双引号。"""
    return '"' + prompt.replace('"', '\\"') + '"'


def run_agent(
    agent: str,
    prompt: str,
    *,
    timeout: int = 300,
    command_template: str | None = None,
    cwd: str | Path | None = None,
    on_chunk: Any = None,
) -> AgentRunResult:
    """调用一个子 agent。

    on_chunk(str): 可选回调, 收到 stdout 增量时调用 (用于实时面板 §8)。
    """
    template = command_template or DEFAULT_TEMPLATES.get(agent, "")
    if not template:
        return AgentRunResult(agent=agent, success=False, error=f"未知 agent: {agent}")

    # 给产出文件准备临时路径 (codex --output-last-message 用)
    tmpdir = Path(tempfile.gettempdir()) / "llcode"
    tmpdir.mkdir(parents=True, exist_ok=True)
    outfile = tmpdir / f"{agent}_{int(time.time()*1000)}.out"

    filled = template.format(
        prompt=_quote_prompt(prompt),
        outfile=str(outfile),
    )

    console.print(f"[dim]→ 调用 {agent}...[/dim]")
    start = time.time()
    output_parts: list[str] = []
    error_parts: list[str] = []

    try:
        # 逐行读 stdout, 既收集也回调 (实时面板)
        proc = subprocess.Popen(
            filled,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=True,
            cwd=str(cwd) if cwd else None,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert proc.stdout is not None
        try:
            while proc.poll() is None:
                line = proc.stdout.readline()
                if not line:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.01)
                    continue
                output_parts.append(line)
                if on_chunk:
                    try:
                        on_chunk(line.rstrip("\n"))
                    except Exception:
                        pass
            # 收尾
            rest, err = proc.communicate(timeout=max(1, timeout - (time.time() - start)))
            if rest:
                output_parts.append(rest)
            if err:
                error_parts.append(err)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return AgentRunResult(
                agent=agent, success=False,
                summary="", output="".join(output_parts),
                elapsed=time.time() - start,
                error=f"超时 ({timeout}s) 已终止",
            )
    except FileNotFoundError:
        return AgentRunResult(agent=agent, success=False, error=f"{agent} 未安装或不在 PATH")
    except Exception as e:
        return AgentRunResult(agent=agent, success=False, error=f"调用异常: {e}")

    elapsed = time.time() - start
    raw = "".join(output_parts)
    err = "".join(error_parts)

    # ---- 解析产出 ----
    summary, artifacts, success = _parse_output(agent, raw, outfile, err)

    return AgentRunResult(
        agent=agent,
        success=success,
        summary=summary,
        output=raw,
        artifacts=artifacts,
        elapsed=elapsed,
        error="" if success else (err[:500] if err else "未返回有效内容"),
    )


def _parse_output(agent: str, raw: str, outfile: Path, err: str) -> tuple[str, list[str], bool]:
    """从原始输出里提取: (摘要, 产出文件, 是否成功)。

    各 agent 输出格式不同, 分别处理。
    """
    artifacts: list[str] = []

    # codex: 优先读 --output-last-message 文件 (最干净)
    if agent == "codex":
        if outfile.exists():
            last = outfile.read_text(encoding="utf-8", errors="replace").strip()
            if last:
                return _summarize_text(last), artifacts, True
        # 兜底: 从 JSONL 事件流里找 final_message
        last_msg = _extract_codex_final(raw)
        if last_msg:
            return _summarize_text(last_msg), artifacts, True
        if raw.strip():
            return _summarize_text(raw), artifacts, True
        return "", artifacts, False

    # claude: --output-format json, 有 result 字段
    if agent == "claude":
        msg = _extract_claude_result(raw)
        if msg:
            return _summarize_text(msg), artifacts, True
        if raw.strip():
            return _summarize_text(raw), artifacts, True
        return "", artifacts, False

    # 其它 (zcode/antigravity): 直接用 stdout 文本
    text = raw.strip()
    if text:
        return _summarize_text(text), artifacts, True
    if err.strip():
        return "", artifacts, False
    return "", artifacts, False


def _extract_codex_final(jsonl: str) -> str:
    """从 codex --json 的事件流里抽最终消息文本。"""
    last_text = ""
    for line in jsonl.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        t = ev.get("type", "")
        msg = ev.get("message") or ev.get("content") or ""
        if isinstance(msg, list):
            msg = " ".join(
                m.get("text", "") if isinstance(m, dict) else str(m)
                for m in msg
            )
        if t in ("agent_message", "task_completed", "final_message") and msg:
            last_text = str(msg)
        elif t == "message" and msg:
            last_text = str(msg)
    return last_text


def _extract_claude_result(raw: str) -> str:
    """claude --output-format json: 找 {result: ...}。"""
    text = raw.strip()
    # 可能有多行, 取最后一个完整 JSON
    for cand in reversed(text.splitlines()):
        cand = cand.strip()
        if not cand.startswith("{"):
            continue
        try:
            d = json.loads(cand)
        except Exception:
            continue
        if "result" in d:
            return str(d["result"])
    # 整体尝试
    try:
        d = json.loads(text)
        if "result" in d:
            return str(d["result"])
    except Exception:
        pass
    return ""


def _summarize_text(text: str, max_len: int = 800) -> str:
    """把可能很长的输出压成主 agent 能用的摘要。

    Phase 0: 简单截断 + 取首尾。Phase 1: 让主 agent 自己二次摘要。
    """
    text = text.strip()
    if len(text) <= max_len:
        return text
    half = max_len // 2
    return text[:half] + f"\n…[省略 {len(text) - max_len} 字]…\n" + text[-half:]
