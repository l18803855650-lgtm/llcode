from __future__ import annotations

from llcode.agents.detector import detect_all


def test_detect_all_marks_core_agents_and_desktop_zcode(monkeypatch):
    paths = {
        "codex": r"D:\npm-global\codex.CMD",
        "claude": r"D:\npm-global\claude.CMD",
        "agy": r"C:\Users\llx\.local\bin\agy.CMD",
        "opencode": r"D:\npm-global\opencode.CMD",
    }

    def fake_which(name: str) -> str | None:
        return paths.get(name)

    monkeypatch.setattr("llcode.agents.detector.shutil.which", fake_which)
    monkeypatch.setattr("llcode.agents.detector._try_version", lambda cmd, timeout=8.0: f"{cmd[0]} 1.0")
    monkeypatch.setattr("llcode.agents.detector._has_process", lambda name: name == "ZCode.exe")
    monkeypatch.setenv("USERNAME", "llx")

    result = detect_all()

    assert result["codex"].status == "ready"
    assert result["claude"].non_interactive_ok is True
    assert result["antigravity"].status == "warning"
    assert result["opencode"].found is True
    assert result["zcode"].status == "warning"
    assert result["zcode"].non_interactive_ok is False
