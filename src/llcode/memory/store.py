"""五层记忆系统 — 对照人脑设计。

L1 Core (工作记忆):   始终注入主 agent 上下文, 容量小, 当前项目+核心偏好
L2 Episodic (情景):   带时间戳的事件流, 每次重要交互存一条
L3 Semantic (语义):   从 L2 提炼的稳定事实/偏好 (三元组)
L4 Procedural (程序): 可复用流程 (Phase 3 实现)
Sleep-time (整理):    后台把 L2 提炼到 L3、去重、遗忘 (Phase 3 实现)

Phase 0 先实现 L1/L2/L3 + 召回 + 写入, 跑通闭环。
后续平滑升级: Letta / Graphiti 时序图谱。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import hashlib
import re


def _now_iso() -> str:
    import datetime

    return datetime.datetime.now().isoformat(timespec="seconds")


def _ts() -> float:
    return time.time()


@dataclass
class EpisodicEvent:
    """L2 情景记忆: 一次带时间的交互事件。"""

    id: str
    timestamp: str  # ISO
    project: str  # 项目名 (global 表示跨项目)
    user_message: str  # 你的原话
    agents: list[str]  # 参与的子 agent
    action: str  # 做了什么 (一句话)
    result: str  # 结果/结论
    success: bool = True
    # 检索辅助
    text: str = ""  # 用于匹配的文本 (拼接各字段)
    embedding: list[float] | None = None  # 向量 (Phase 3 接入)


@dataclass
class SemanticFact:
    """L3 语义记忆: 稳定事实/偏好 (三元组)。"""

    subject: str  # 主体 (user / 项目名 / 实体)
    relation: str  # 关系 (偏好 / 技术栈 / 环境 / ...)
    obj: str  # 客体
    confidence: float = 1.0
    source_event_id: str = ""
    created_at: str = ""
    valid_until: str | None = None  # None=永久; Graphiti 升级点


@dataclass
class CoreMemory:
    """L1 工作记忆: 始终在主 agent 上下文里。"""

    user_profile: str = ""  # 你是谁、核心偏好
    current_project: str = "global"
    project_brief: str = ""  # 当前项目一句话
    pinned_facts: list[str] = field(default_factory=list)  # 钉住的关键事实


class MemoryStore:
    """记忆存储。Phase 0 用 jsonl 文件落地, 简单可读可调试。

    目录布局 (对应 PLAN §5.7 档案袋模型):
        {root}/
        ├── core.json             # L1 工作记忆
        ├── episodic.jsonl        # L2 情景事件
        ├── semantic.jsonl        # L3 语义事实
        └── projects/
            └── {project}/        # 每个项目独立档案袋 (Phase 1+ 扩展)
    """

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "projects").mkdir(exist_ok=True)
        self._core_path = self.root / "core.json"
        self._episodic_path = self.root / "episodic.jsonl"
        self._semantic_path = self.root / "semantic.jsonl"
        self._core = self._load_core()
        self.ensure_project_archive(self._core.current_project, self._core.project_brief)

    # ---------- L1 Core ----------
    def _load_core(self) -> CoreMemory:
        if self._core_path.exists():
            try:
                d = json.loads(self._core_path.read_text(encoding="utf-8"))
                return CoreMemory(
                    user_profile=d.get("user_profile", ""),
                    current_project=d.get("current_project", "global"),
                    project_brief=d.get("project_brief", ""),
                    pinned_facts=d.get("pinned_facts", []),
                )
            except Exception:
                pass
        return CoreMemory()

    def save_core(self) -> None:
        self._core_path.write_text(
            json.dumps(asdict(self._core), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.ensure_project_archive(self._core.current_project, self._core.project_brief)

    @property
    def core(self) -> CoreMemory:
        return self._core

    def render_core_for_prompt(self) -> str:
        """把 L1 渲染成可注入主 agent 的背景文本。"""
        lines = []
        if self._core.user_profile:
            lines.append(f"用户画像: {self._core.user_profile}")
        lines.append(f"当前项目: {self._core.current_project}")
        if self._core.project_brief:
            lines.append(f"项目简介: {self._core.project_brief}")
        if self._core.pinned_facts:
            lines.append("关键事实:")
            for f in self._core.pinned_facts:
                lines.append(f"  - {f}")
        return "\n".join(lines)

    # ---------- L2 Episodic ----------
    def _gen_id(self, *parts: str) -> str:
        h = hashlib.md5(("|".join(parts) + str(_ts())).encode("utf-8")).hexdigest()[:10]
        return f"E{h}"

    def add_episodic(
        self,
        project: str,
        user_message: str,
        agents: list[str],
        action: str,
        result: str,
        success: bool = True,
    ) -> EpisodicEvent:
        ev = EpisodicEvent(
            id=self._gen_id(project, user_message),
            timestamp=_now_iso(),
            project=project,
            user_message=user_message,
            agents=agents,
            action=action,
            result=result,
            success=success,
            text=f"{user_message}\n{action}\n{result}",
        )
        with self._episodic_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(ev), ensure_ascii=False) + "\n")
        project_path = self.ensure_project_archive(project)
        with (project_path / "episodic.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(ev), ensure_ascii=False) + "\n")
        return ev

    def _load_all_episodic(self) -> list[EpisodicEvent]:
        if not self._episodic_path.exists():
            return []
        out = []
        for line in self._episodic_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                out.append(EpisodicEvent(**d))
            except Exception:
                continue
        return out

    # ---------- L3 Semantic ----------
    def add_fact(self, fact: SemanticFact) -> None:
        if not fact.created_at:
            fact.created_at = _now_iso()
        with self._semantic_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(fact), ensure_ascii=False) + "\n")
        if fact.subject not in ("user", "global"):
            project_path = self.ensure_project_archive(fact.subject)
            with (project_path / "semantic.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(asdict(fact), ensure_ascii=False) + "\n")

    def _load_all_facts(self) -> list[SemanticFact]:
        if not self._semantic_path.exists():
            return []
        out = []
        for line in self._semantic_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                out.append(SemanticFact(**d))
            except Exception:
                continue
        return out

    def facts_for(self, subject: str) -> list[SemanticFact]:
        return [f for f in self._load_all_facts() if f.subject == subject]

    # ---------- 召回 (Phase 0: 关键词匹配; Phase 3 升级向量+图谱) ----------
    def recall(self, query: str, project: str | None = None, top_k: int = 8) -> dict[str, Any]:
        """对话前的"回忆"。返回 {facts, events, core_text}。

        Phase 0 用关键词重叠做粗召回, 够用。Phase 3 接入向量检索 + Graphiti 时序查询。
        """
        facts = self._load_all_facts()
        events = self._load_all_episodic()

        # 事实: 永久性的核心事实全取 + 按主体命中
        relevant_facts = []
        for f in facts:
            if project and f.subject in (project, "user", "global"):
                relevant_facts.append(f)
        # 也保留其它 subject 但文本命中的
        qwords = set(_tokenize(query))

        def _score_text(text: str) -> int:
            tw = set(_tokenize(text))
            return len(qwords & tw)

        if relevant_facts or facts:
            # 补充: 按 query 相关性排序其它事实
            others = [f for f in facts if f not in relevant_facts]
            others.sort(key=lambda f: _score_text(f"{f.subject} {f.relation} {f.obj}"), reverse=True)
            relevant_facts.extend(others[:3])

        # 事件: 按 query 相关性 + 时间近因
        if project:
            scoped = [e for e in events if e.project == project]
        else:
            scoped = events
        scoped = list(scoped)
        scoped.sort(
            key=lambda e: (_score_text(e.text), e.timestamp),
            reverse=True,
        )
        recent_events = scoped[:top_k]

        return {
            "facts": relevant_facts[:12],
            "events": recent_events,
            "core_text": self.render_core_for_prompt(),
        }

    def render_recall_for_prompt(self, query: str, project: str | None = None, top_k: int = 8) -> str:
        r = self.recall(query, project, top_k)
        lines = ["【记忆召回】"]
        if r["core_text"]:
            lines.append(r["core_text"])
        if r["facts"]:
            lines.append("已知事实/偏好:")
            for f in r["facts"]:
                lines.append(f"  - {f.subject} {f.relation} {f.obj}")
        if r["events"]:
            lines.append("相关历史:")
            for e in r["events"][-5:]:
                lines.append(f"  - [{e.timestamp[:10]}] {e.action} -> {e.result}")
        return "\n".join(lines) if len(lines) > 1 else "【记忆召回】(暂无相关记忆)"

    # ---------- Project archive bag ----------
    def project_archive_path(self, project: str) -> Path:
        return self.root / "projects" / _safe_project_name(project)

    def ensure_project_archive(self, project: str, brief: str = "") -> Path:
        """Ensure PROFILE/decisions/event files exist for a project."""
        project = project or "global"
        p = self.project_archive_path(project)
        p.mkdir(parents=True, exist_ok=True)
        profile = p / "PROFILE.md"
        if not profile.exists():
            profile.write_text(
                f"# {project}\n\n"
                f"- Created: {_now_iso()}\n"
                f"- Brief: {brief or '(empty)'}\n"
                f"- Status: active\n",
                encoding="utf-8",
            )
        decisions = p / "decisions.md"
        if not decisions.exists():
            decisions.write_text(f"# {project} decisions\n\n", encoding="utf-8")
        for name in ("episodic.jsonl", "semantic.jsonl"):
            path = p / name
            if not path.exists():
                path.write_text("", encoding="utf-8")
        return p

    def add_decision(self, project: str, title: str, body: str) -> None:
        p = self.ensure_project_archive(project)
        with (p / "decisions.md").open("a", encoding="utf-8") as f:
            f.write(f"\n## {_now_iso()} - {title}\n\n{body.strip()}\n")


def _tokenize(text: str) -> list[str]:
    """极简分词: 中英混合, 去停用词/短词。Phase 3 替换为向量。"""
    import re

    toks = re.findall(r"[A-Za-z_][A-Za-z0-9_]+|[\u4e00-\u9fff]+", text.lower())
    return [t for t in toks if len(t) > 1]


def _safe_project_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+", "-", name.strip())
    return cleaned.strip("-") or "global"
