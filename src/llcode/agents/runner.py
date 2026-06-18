"""Sub-agent runner and adapter layer.

The runner stays deliberately thin: it starts an existing local agent process,
passes a prompt, streams stdout events, and returns a structured summary.  The
adapter model keeps subprocess details out of the orchestrator so ACP/MCP/SDK
transports can be added later without changing the DAG layer.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from rich.console import Console

from .transport import AgentTransport, TransportRequest, TransportResult

console = Console()


@dataclass
class AgentRunResult:
    agent: str
    success: bool
    summary: str = ""
    output: str = ""
    artifacts: list[str] = field(default_factory=list)
    elapsed: float = 0.0
    error: str = ""

    def to_llm_text(self) -> str:
        """Render a compact block the main agent can summarize."""
        head = f"[{self.agent}] {'[OK] 成功' if self.success else '[FAIL] 失败'} ({self.elapsed:.1f}s)"
        body = self.summary or self.output[:1500]
        parts = [head, body]
        if self.artifacts:
            parts.append("产出文件: " + ", ".join(self.artifacts))
        if self.error:
            parts.append(f"错误: {self.error[:500]}")
        return "\n".join(parts)


@dataclass
class AgentAdapter:
    """Runnable adapter config for one local agent.

    status/command/env/cwd/capabilities/timeout are intentionally explicit:
    v0.2 uses subprocess, while future ACP/MCP/SDK transports can keep the same
    scheduling interface.
    """

    name: str
    status: str = "ready"
    command: str = ""
    env: dict[str, str] = field(default_factory=dict)
    cwd: str = ""
    capabilities: list[str] = field(default_factory=list)
    timeout: int = 300

    @property
    def runnable(self) -> bool:
        return self.status == "ready" and bool(self.command)


# Default non-interactive command templates. {prompt} and {outfile} are filled
# by run_adapter. zcode is intentionally absent: it is currently desktop-only on
# this machine unless the detector finds a real non-interactive CLI.
DEFAULT_TEMPLATES: dict[str, str] = {
    "codex": "codex exec -c service_tier=\"fast\" --skip-git-repo-check --sandbox workspace-write --json --output-last-message {outfile} {prompt}",
    "claude": "claude -p --output-format json {prompt}",
    "antigravity": "agy -p {prompt}",
    # Optional third-party adapter. Users can override this in local.yaml if
    # their installed OpenCode version exposes a different non-interactive CLI.
    "opencode": "opencode run {prompt}",
}

DEFAULT_CAPABILITIES: dict[str, list[str]] = {
    "codex": ["code", "edit", "test", "json-events"],
    "claude": ["plan", "review", "docs", "json-output"],
    "antigravity": ["frontend", "visual", "prototype"],
    "opencode": ["code", "plan", "third-party"],
}


class SubprocessTransport:
    """Default local shell subprocess transport."""

    def run(
        self,
        request: TransportRequest,
        *,
        stdin_handle=None,
        on_chunk: Callable[[str], None] | None = None,
    ) -> TransportResult:
        start = time.time()
        output_parts: list[str] = []
        error_parts: list[str] = []
        try:
            proc = subprocess.Popen(
                request.command,
                stdin=stdin_handle if stdin_handle is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=True,
                cwd=request.cwd or None,
                env=request.env or os.environ.copy(),
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )

            def drain(stream, sink: list[str], emit: bool = False) -> None:
                if stream is None:
                    return
                try:
                    for line in iter(stream.readline, ""):
                        if not line:
                            break
                        sink.append(line)
                        if emit and on_chunk:
                            on_chunk(line.rstrip("\n"))
                except Exception as e:  # noqa: BLE001
                    sink.append(f"\n[stream read failed: {e}]\n")

            stdout_thread = threading.Thread(
                target=drain,
                args=(getattr(proc, "stdout", None), output_parts, True),
                daemon=True,
            )
            stderr_thread = threading.Thread(
                target=drain,
                args=(getattr(proc, "stderr", None), error_parts, False),
                daemon=True,
            )
            stdout_thread.start()
            stderr_thread.start()
            try:
                proc.wait(timeout=request.timeout)
                stdout_thread.join(timeout=1)
                stderr_thread.join(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                stdout_thread.join(timeout=1)
                stderr_thread.join(timeout=1)
                return TransportResult(
                    returncode=-1,
                    stdout="".join(output_parts),
                    stderr="".join(error_parts),
                    elapsed=time.time() - start,
                    timed_out=True,
                    error=f"超时 ({request.timeout}s) 已终止",
                )
            return TransportResult(
                returncode=getattr(proc, "returncode", 0) or 0,
                stdout="".join(output_parts),
                stderr="".join(error_parts),
                elapsed=time.time() - start,
            )
        except FileNotFoundError as e:
            return TransportResult(returncode=127, elapsed=time.time() - start, error=str(e))
        except Exception as e:  # noqa: BLE001
            return TransportResult(returncode=1, elapsed=time.time() - start, error=str(e))


def adapter_for(
    agent: str,
    *,
    command_template: str | None = None,
    cwd: str | Path | None = None,
    timeout: int = 300,
    status: str = "ready",
    env: dict[str, str] | None = None,
) -> AgentAdapter:
    """Build a default subprocess adapter."""
    return AgentAdapter(
        name=agent,
        status=status,
        command=command_template or DEFAULT_TEMPLATES.get(agent, ""),
        env=env or {},
        cwd=str(cwd) if cwd else "",
        capabilities=DEFAULT_CAPABILITIES.get(agent, []),
        timeout=timeout,
    )


def _needs_prompt_file(prompt: str) -> bool:
    """Multi-line prompts or prompts with shell metacharacters cannot be safely
    placed on a Windows cmd line; route them through a temp file instead."""
    if "\n" in prompt or "\r" in prompt:
        return True
    # cmd.exe metacharacters that break shell=True command lines
    if any(ch in prompt for ch in ('&', '|', '<', '>', '^', '%', '`')):
        return True
    return len(prompt) > 6000


def _quote_prompt(prompt: str) -> str:
    """Quote a prompt for Windows shell command templates.

    Escapes embedded double-quotes; metacharacters/newlines are handled by the
    temp-file fallback in run_adapter, so plain quoting is enough here.
    """
    return '"' + prompt.replace('"', '\\"') + '"'


def run_agent(
    agent: str,
    prompt: str,
    *,
    timeout: int = 300,
    command_template: str | None = None,
    cwd: str | Path | None = None,
    on_chunk: Callable[[str], None] | None = None,
) -> AgentRunResult:
    """Call a sub-agent using its default adapter."""
    adapter = adapter_for(
        agent,
        command_template=command_template,
        cwd=cwd,
        timeout=timeout,
    )
    return run_adapter(adapter, prompt, on_chunk=on_chunk)


def run_adapter(
    adapter: AgentAdapter,
    prompt: str,
    *,
    on_chunk: Callable[[str], None] | None = None,
    transport: AgentTransport | None = None,
) -> AgentRunResult:
    """Call a configured subprocess adapter."""
    if not adapter.command:
        return AgentRunResult(agent=adapter.name, success=False, error=f"未知 agent: {adapter.name}")
    if not adapter.runnable:
        return AgentRunResult(
            agent=adapter.name,
            success=False,
            error=f"{adapter.name} 当前状态不可运行: {adapter.status}",
        )

    tmpdir = Path(tempfile.gettempdir()) / "llcode"
    tmpdir.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time() * 1000)
    outfile = tmpdir / f"{adapter.name}_{stamp}.out"

    # 多行 / 含 shell 元字符 / 超长的 prompt 无法安全地放进 Windows cmd 命令行,
    # 改为写入临时文件并通过 stdin 喂给子 agent (codex/claude/opencode 均支持读 stdin)。
    use_stdin = _needs_prompt_file(prompt)
    prompt_file: Path | None = None
    stdin_handle: Any = subprocess.DEVNULL
    if use_stdin:
        prompt_file = tmpdir / f"{adapter.name}_{stamp}.prompt.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        filled = adapter.command.format(prompt="", outfile=str(outfile)).rstrip()
        stdin_handle = open(prompt_file, "r", encoding="utf-8")  # noqa: SIM115
    else:
        filled = adapter.command.format(prompt=_quote_prompt(prompt), outfile=str(outfile))

    console.print(f"[dim]-> 调用 {adapter.name}...[/dim]")
    start = time.time()
    env = os.environ.copy()
    env.update(adapter.env)

    try:
        tr = (transport or SubprocessTransport()).run(
            TransportRequest(
                command=filled,
                cwd=adapter.cwd or "",
                env=env,
                timeout=adapter.timeout,
            ),
            stdin_handle=stdin_handle,
            on_chunk=on_chunk,
        )
        if tr.timed_out:
            return AgentRunResult(
                agent=adapter.name,
                success=False,
                output=tr.stdout,
                elapsed=tr.elapsed,
                error=tr.error,
            )
        if tr.error:
            return AgentRunResult(agent=adapter.name, success=False, elapsed=tr.elapsed, error=f"调用异常: {tr.error}")
    except FileNotFoundError:
        return AgentRunResult(agent=adapter.name, success=False, error=f"{adapter.name} 未安装或不在 PATH")
    except Exception as e:  # noqa: BLE001
        return AgentRunResult(agent=adapter.name, success=False, error=f"调用异常: {e}")
    finally:
        if use_stdin and hasattr(stdin_handle, "close"):
            try:
                stdin_handle.close()
            except Exception:  # noqa: BLE001
                pass

    elapsed = tr.elapsed
    raw = tr.stdout
    err = tr.stderr
    summary, artifacts, success = _parse_output(adapter.name, raw, outfile, err)

    return AgentRunResult(
        agent=adapter.name,
        success=success,
        summary=summary,
        output=raw,
        artifacts=artifacts,
        elapsed=elapsed,
        error="" if success else (err[:500] if err else "未返回有效内容"),
    )


def _parse_output(agent: str, raw: str, outfile: Path, err: str) -> tuple[str, list[str], bool]:
    """Extract a summary, artifact list, and success flag from raw output."""
    artifacts: list[str] = []

    if agent == "codex":
        if outfile.exists():
            last = outfile.read_text(encoding="utf-8", errors="replace").strip()
            if last:
                return _summarize_text(last), artifacts, True
        last_msg = _extract_codex_final(raw)
        if last_msg:
            return _summarize_text(last_msg), artifacts, True
        if raw.strip():
            return _summarize_text(raw), artifacts, True
        return "", artifacts, False

    if agent == "claude":
        msg = _extract_claude_result(raw)
        if msg:
            return _summarize_text(msg), artifacts, True
        if raw.strip():
            return _summarize_text(raw), artifacts, True
        return "", artifacts, False

    text = raw.strip()
    if text:
        return _summarize_text(text), artifacts, True
    if err.strip():
        return "", artifacts, False
    return "", artifacts, False


def _extract_codex_final(jsonl: str) -> str:
    """Extract the final text from codex --json event output."""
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
    """Extract Claude's result field from JSON output."""
    text = raw.strip()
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
    try:
        d = json.loads(text)
        if "result" in d:
            return str(d["result"])
    except Exception:
        pass
    return ""


def _summarize_text(text: str, max_len: int = 800) -> str:
    """Trim long output into a summary suitable for the main agent."""
    text = text.strip()
    if len(text) <= max_len:
        return text
    half = max_len // 2
    return text[:half] + f"\n...[omit {len(text) - max_len} chars]...\n" + text[-half:]
