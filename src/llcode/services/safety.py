"""Safety policy for built-in filesystem and command tools."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from llcode.config import PROJECT_ROOT, Config


_DANGEROUS_COMMAND_PATTERNS = [
    r"\brm\s+-rf\s+/",
    r"\bdel\s+/s\b",
    r"\brmdir\s+/s\b",
    r"\bformat\s+[a-z]:",
    r"\bdiskpart\b",
    r"\bshutdown\b",
    r"\breg\s+delete\b",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+checkout\s+--\b",
]


@dataclass
class ToolSafetyPolicy:
    config: Config
    extra_roots: list[Path] = field(default_factory=list)

    def allowed_roots(self) -> list[Path]:
        roots = [
            PROJECT_ROOT,
            self._resolve(self.config.memory.root),
            self._resolve(self.config.runtime.runs_root),
            Path.cwd(),
        ]
        roots.extend(self.extra_roots)
        out = []
        for root in roots:
            try:
                out.append(root.resolve())
            except OSError:
                continue
        return out

    def check_path(self, path: Path) -> tuple[bool, str]:
        try:
            resolved = path.resolve()
        except OSError as e:
            return False, f"路径无效: {e}"
        for root in self.allowed_roots():
            try:
                resolved.relative_to(root)
                return True, ""
            except ValueError:
                continue
        return False, f"路径不在允许的工作目录内: {resolved}"

    def check_command(self, command: str) -> tuple[bool, str]:
        lowered = command.lower()
        for pattern in _DANGEROUS_COMMAND_PATTERNS:
            if re.search(pattern, lowered):
                return False, f"命令被安全策略拦截: {pattern}"
        return True, ""

    @staticmethod
    def _resolve(value: str) -> Path:
        p = Path(value)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p
