"""L4 程序记忆 — 可复用流程 (Procedure)。

对应 PLAN §5.7/§6: 把"怎么做一件事"的流程存下来,
下次自动匹配和执行——就像开源项目的"菜谱"。

存储: markdown (人类可读可编辑) + index.jsonl (快速检索)。
触发: 向量匹配用户请求 (复用 embedder, MATCH_THRESHOLD=0.4)。
执行: ProcedureSteps → SubTask → DAG。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable

from .embedder import embed_text, cosine_similarity, DEFAULT_DIM

logger = logging.getLogger(__name__)

# 向量匹配阈值 (低于此分的不视为匹配)
MATCH_THRESHOLD = 0.4


def _now_iso() -> str:
    import datetime

    return datetime.datetime.now().isoformat(timespec="seconds")


# ── 数据模型 ──────────────────────────────────────────────


@dataclass
class ProcedureStep:
    """流程中的一个步骤。"""
    id: str  # 如 s1, s2
    agent: str  # 哪个子 agent 执行
    task: str  # 给 agent 的指令
    depends_on: list[str] = field(default_factory=list)  # 依赖的上游步骤
    max_retries: int = 1
    fallback_agent: str = ""


@dataclass
class Procedure:
    """一个可复用流程。"""
    name: str  # 唯一标识
    description: str
    tags: list[str]
    steps: list[ProcedureStep]
    trigger_patterns: list[str]  # 触发关键词/句式
    created_at: str = ""
    updated_at: str = ""
    version: int = 1
    usage_count: int = 0
    # 向量检索
    embedding: list[float] | None = None


# ── 存储 ──────────────────────────────────────────────────


class ProcedureStore:
    """L4 程序记忆存储。

    目录布局:
        {memory_root}/procedures/
        ├── index.jsonl     # 快速索引 (JSONL)
        └── *.md            # 人类可读的流程文件
    """

    def __init__(self, root: Path):
        self.root = root / "procedures"
        self.root.mkdir(parents=True, exist_ok=True)
        self._index_path = self.root / "index.jsonl"
        if not self._index_path.exists():
            self._index_path.write_text("", encoding="utf-8")

    # ── CRUD ──

    def add(self, procedure: Procedure) -> Procedure:
        """添加一个流程。如果 name 已存在则覆盖。"""
        if not procedure.created_at:
            procedure.created_at = _now_iso()
        procedure.updated_at = _now_iso()
        # 算向量
        if procedure.embedding is None:
            procedure.embedding = embed_text(self._search_text(procedure))
        # 写 markdown
        self._write_markdown(procedure)
        # 写 index.jsonl (覆盖已有)
        self._upsert_index(procedure)
        return procedure

    def get(self, name: str) -> Procedure | None:
        """按 name 读取流程。"""
        md_path = self._md_path(name)
        if not md_path.exists():
            return None
        try:
            return self._parse_markdown(md_path)
        except Exception as e:
            logger.warning(f"读取流程 {name} 失败: {e}")
            return None

    def list_all(self) -> list[Procedure]:
        """列出所有流程。"""
        out = []
        if not self._index_path.exists():
            return out
        for line in self._index_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                out.append(self._dict_to_procedure(d))
            except Exception:
                continue
        return out

    def delete(self, name: str) -> bool:
        """删除一个流程。返回是否成功删除。"""
        md_path = self._md_path(name)
        existed = md_path.exists()
        if existed:
            md_path.unlink()
        # 从 index 中移除
        self._rebuild_index()
        return existed

    def search(self, query: str, top_k: int = 5) -> list[tuple[Procedure, float]]:
        """向量检索匹配的流程。返回 [(procedure, score), ...]。"""
        if not query:
            return []
        query_vec = embed_text(query)
        candidates: list[tuple[str, list[float]]] = []
        proc_map: dict[str, Procedure] = {}

        for p in self.list_all():
            if p.embedding:
                candidates.append((p.name, p.embedding))
                proc_map[p.name] = p

        if not candidates:
            return []

        scored = []
        for name, vec in candidates:
            sim = cosine_similarity(query_vec, vec)
            if sim >= MATCH_THRESHOLD:
                scored.append((proc_map[name], sim))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]

    def increment_usage(self, name: str) -> None:
        """增加使用计数。"""
        p = self.get(name)
        if p:
            p.usage_count += 1
            p.updated_at = _now_iso()
            self._write_markdown(p)
            self._upsert_index(p)

    # ── 执行 ──

    def to_subtasks(self, procedure: Procedure) -> list:
        """把 Procedure 转成 DAG 引擎的 SubTask 列表 (延迟导入避免循环)。"""
        from ..orchestrator.dag import SubTask

        return [
            SubTask(
                id=s.id,
                name=s.id,
                description=s.task,
                agent=s.agent,
                depends_on=list(s.depends_on),
                max_retries=s.max_retries,
                fallback_agent=s.fallback_agent,
            )
            for s in procedure.steps
        ]

    # ── 内部方法 ──

    def _md_path(self, name: str) -> Path:
        safe = name.replace(" ", "_").replace("/", "-").replace("\\", "-")
        return self.root / f"{safe}.md"

    def _search_text(self, p: Procedure) -> str:
        """流程的搜索文本 (用于向量化)。"""
        parts = [p.name, p.description] + p.tags + p.trigger_patterns
        for s in p.steps:
            parts.append(f"{s.agent}: {s.task}")
        return " ".join(parts)

    def _write_markdown(self, p: Procedure) -> None:
        """把流程写为人类可读的 markdown。"""
        lines = [
            f"# {p.name}",
            "",
            f"> {p.description}",
            "",
            f"- **版本**: {p.version}",
            f"- **创建**: {p.created_at}",
            f"- **更新**: {p.updated_at}",
            f"- **使用**: {p.usage_count} 次",
            "",
            "## 标签",
            ", ".join(p.tags) if p.tags else "(无)",
            "",
            "## 触发条件",
        ]
        if p.trigger_patterns:
            for pat in p.trigger_patterns:
                lines.append(f"- `{pat}`")
        else:
            lines.append("(手动触发)")
        lines.extend([
            "",
            "## 步骤",
            "",
        ])
        for s in p.steps:
            deps = f" ← {', '.join(s.depends_on)}" if s.depends_on else ""
            retry = f" (重试 {s.max_retries} 次)" if s.max_retries > 1 else ""
            fallback = f" → {s.fallback_agent}" if s.fallback_agent else ""
            lines.append(f"### {s.id}: [{s.agent}]{retry}{fallback}{deps}")
            lines.append("")
            lines.append(s.task)
            lines.append("")

        self._md_path(p.name).write_text("\n".join(lines), encoding="utf-8")

    def _parse_markdown(self, path: Path) -> Procedure:
        """从 markdown 文件解析出 Procedure。"""
        text = path.read_text(encoding="utf-8")
        lines = text.split("\n")
        name = ""
        description = ""
        tags: list[str] = []
        trigger_patterns: list[str] = []
        steps: list[ProcedureStep] = []
        created_at = ""
        updated_at = ""
        version = 1
        usage_count = 0

        # 解析头部
        in_front = True
        in_tags = False
        in_triggers = False
        in_steps = False
        current_step: dict = None  # type: ignore
        step_body: list[str] = []

        for line in lines:
            # 标题 = name
            if line.startswith("# ") and not line.startswith("## "):
                name = line[2:].strip()
                continue

            # blockquote = description
            if line.startswith("> "):
                description = line[2:].strip()
                continue

            if line.startswith("- **版本**"):
                version = int(line.split(":")[1].strip().split()[0])
                continue
            if line.startswith("- **创建**"):
                created_at = line.split(":", 1)[1].strip()
                continue
            if line.startswith("- **更新**"):
                updated_at = line.split(":", 1)[1].strip()
                continue
            if line.startswith("- **使用**"):
                usage_str = line.split(":")[1].strip().split()[0]
                usage_count = int(usage_str) if usage_str.isdigit() else 0
                continue

            if line.strip() == "## 标签":
                in_tags = True
                in_triggers = False
                in_steps = False
                continue
            if line.strip() == "## 触发条件":
                in_tags = False
                in_triggers = True
                in_steps = False
                continue
            if line.strip() == "## 步骤":
                in_tags = False
                in_triggers = False
                in_steps = True
                continue

            if in_tags and line.strip() and not line.startswith("#"):
                tags = [t.strip() for t in line.strip().split(",") if t.strip()]
                in_tags = False
                continue

            if in_triggers and line.strip():
                if line.strip().startswith("(手动触发)") or line.strip().startswith("(无)"):
                    trigger_patterns = []
                    in_triggers = False
                    continue
                if line.strip().startswith("- `"):
                    # 提取 - `pattern` 中的 pattern
                    content = line.strip()
                    s = content.find("`") + 1
                    e = content.rfind("`")
                    if 0 < s < e:
                        pat = content[s:e].strip()
                        if pat:
                            trigger_patterns.append(pat)
                continue

            if in_steps:
                # 解析步骤标题: ### s1: [codex] → claude
                if line.startswith("### "):
                    # 保存前一步
                    if current_step is not None:
                        current_step["task"] = "\n".join(step_body).strip()
                        steps.append(ProcedureStep(**current_step))
                        step_body = []

                    header = line[4:].strip()
                    # "s1: [codex] → claude ← s0" 或 "s1: [codex]"
                    step_id = header.split(":")[0].strip()
                    rest = ":".join(header.split(":")[1:]).strip() if ":" in header else ""

                    agent = "codex"
                    fallback = ""
                    deps: list[str] = []

                    # 解析 [agent]
                    if "[" in rest and "]" in rest:
                        agent = rest.split("[")[1].split("]")[0].strip()

                    # 解析 → fallback
                    if "→" in rest:
                        fallback = rest.split("→")[1].strip().split()[0] if rest.split("→")[1:] else ""

                    # 解析 ← depends
                    if "←" in rest:
                        raw = rest.split("←")[1].strip()
                        deps = [d.strip() for d in raw.split(",") if d.strip()]

                    # 解析 (重试 N 次)
                    max_retries = 1
                    if "(重试" in rest:
                        try:
                            max_retries = int(rest.split("重试")[1].split("次")[0].strip())
                        except (ValueError, IndexError):
                            pass

                    current_step = {
                        "id": step_id,
                        "agent": agent,
                        "task": "",
                        "depends_on": deps,
                        "max_retries": max_retries,
                        "fallback_agent": fallback,
                    }
                    continue

                # 步骤正文
                if current_step is not None:
                    if line.strip():
                        step_body.append(line.strip())

        # 保存最后一个步骤
        if current_step is not None:
            current_step["task"] = "\n".join(step_body).strip()
            steps.append(ProcedureStep(**current_step))

        proc = Procedure(
            name=name or path.stem,
            description=description,
            tags=tags,
            steps=steps,
            trigger_patterns=trigger_patterns,
            created_at=created_at,
            updated_at=updated_at,
            version=version,
            usage_count=usage_count,
            embedding=embed_text(self._search_text(Procedure(
                name=name or path.stem,
                description=description,
                tags=tags,
                steps=steps,
                trigger_patterns=trigger_patterns,
            ))),
        )
        return proc

    def _upsert_index(self, p: Procedure) -> None:
        """在 index.jsonl 中写入/更新一条。"""
        existing = []
        found = False
        if self._index_path.exists():
            for line in self._index_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    if d.get("name") == p.name:
                        existing.append(json.dumps(
                            self._procedure_to_dict(p), ensure_ascii=False,
                        ))
                        found = True
                    else:
                        existing.append(line)
                except Exception:
                    existing.append(line)
        if not found:
            existing.append(json.dumps(
                self._procedure_to_dict(p), ensure_ascii=False,
            ))
        self._index_path.write_text("\n".join(existing) + "\n", encoding="utf-8")

    def _rebuild_index(self) -> None:
        """从 .md 文件重建 index.jsonl。"""
        procs = []
        for f in self.root.glob("*.md"):
            try:
                p = self._parse_markdown(f)
                procs.append(p)
            except Exception as e:
                logger.warning(f"重建索引跳过 {f.name}: {e}")
        lines = [
            json.dumps(self._procedure_to_dict(p), ensure_ascii=False)
            for p in procs
        ]
        self._index_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _procedure_to_dict(self, p: Procedure) -> dict:
        d = asdict(p)
        return d

    def _dict_to_procedure(self, d: dict) -> Procedure:
        steps = [ProcedureStep(**s) for s in d.get("steps", [])]
        d["steps"] = steps
        return Procedure(**d)