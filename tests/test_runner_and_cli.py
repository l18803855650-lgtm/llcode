from __future__ import annotations

from llcode.agents.runner import AgentAdapter, run_adapter
from llcode.cli import build_parser, _build_simple_plan


def test_run_adapter_uses_subprocess_template(monkeypatch, tmp_path):
    seen = {}

    class FakeProc:
        def __init__(self):
            self._lines = ["hello\n"]
            self.stdout = self
            self._done = False

        def readline(self):
            return self._lines.pop(0) if self._lines else ""

        def poll(self):
            if not self._lines:
                self._done = True
            if self._done:
                return 0
            return None

        def communicate(self, timeout=None):
            return ("", "")

        def kill(self):
            self._done = True

        def wait(self, timeout=None):
            return 0

    def fake_popen(*args, **kwargs):
        seen["cmd"] = args[0]
        seen["cwd"] = kwargs.get("cwd")
        return FakeProc()

    monkeypatch.setattr("llcode.agents.runner.subprocess.Popen", fake_popen)
    adapter = AgentAdapter(name="claude", command='claude -p "{prompt}"', cwd=str(tmp_path), timeout=5)
    result = run_adapter(adapter, "hi")

    assert result.success is True
    assert "claude -p" in seen["cmd"]
    assert seen["cwd"] == str(tmp_path)


def test_cli_parser_exposes_subcommands():
    parser = build_parser()
    args = parser.parse_args(["run", "hello", "--mode", "plan"])
    assert args.command == "run"
    assert args.mode == "plan"


def test_simple_plan_prefers_plan_mode_when_claude_missing():
    detected = {}
    tasks = _build_simple_plan("analyze repo", "plan", detected)
    assert len(tasks) == 1
    assert tasks[0].agent == "codex"
