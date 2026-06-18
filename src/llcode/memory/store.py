"""五层记忆系统 — 对照人脑设计。

L1 Core (工作记忆):   始终注入主 agent 上下文, 容量小, 当前项目+核心偏好
L2 Episodic (情景):   带时间戳的事件流, 每次重要交互存一条
L3 Semantic (语义):   从 L2 提炼的稳定事实/偏好 (三元组)
L4 Procedural (程序): 可复用流程 (procedure.py)
Sleep-time (整理):    后台把 L2 提炼到 L3、去重、遗忘 (未实现)

Phase 0: L1/L2/L3 + 关键词召回。
Phase 1: 向量召回 (hash embedding, 零依赖)。
Phase 2 (后续): Letta / Graphiti 时序图谱。
"""
from __future__ import annotations

import json
import time
import logging
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

import hashlib
import re

from .embedder import embed_text, cosine_similarity, keyword_score, DEFAULT_DIM

logger = logging.getLogger(__name__)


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
    session: str = ""  # 会话标识 (用于按会话归档 L2)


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
    # Phase 1: 向量字段 (hash embedding, 零依赖)
    embedding: list[float] | None = None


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
        session: str = "",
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
            # Phase 1: 写入时自动算向量
            embedding=embed_text(f"{user_message} {action} {result}"),
            session=session,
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

    def list_events(self, limit: int | None = None) -> list[EpisodicEvent]:
        """Return persisted episodic events in chronological order."""
        events = self._load_all_episodic()
        return events[-limit:] if limit is not None else events

    # ---------- L3 Semantic ----------
    def add_fact(self, fact: SemanticFact) -> None:
        if not fact.created_at:
            fact.created_at = _now_iso()
        # Phase 1: 自动算嵌入向量
        if fact.embedding is None:
            fact.embedding = embed_text(f"{fact.subject} {fact.relation} {fact.obj}")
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

    def list_facts(self, limit: int | None = None) -> list[SemanticFact]:
        """Return persisted semantic facts in chronological order."""
        facts = self._load_all_facts()
        return facts[-limit:] if limit is not None else facts

    def facts_for(self, subject: str) -> list[SemanticFact]:
        return [f for f in self.list_facts() if f.subject == subject]

    # ---------- 召回 (Phase 1: 混合向量 + 关键词) ----------
    def recall(self, query: str, project: str | None = None, top_k: int = 8) -> dict[str, Any]:
        """对话前的"回忆"。返回 {facts, events, core_text}。

        Phase 1: hash embedding + 关键词混合打分。
        - 向量权重 0.7, 关键词权重 0.3
        - 老数据无 embedding 的自动补算并持久化回写 (一次性, 后续 O(1))
        - 完全无 embedding 字段时降级到纯关键词 (向后兼容)
        """
        facts = self.list_facts()
        events = self.list_events()

        # 查询向量 (混合打分用)
        query_vec = embed_text(query) if query else None

        def _hybrid(text: str, text_vec: list[float] | None) -> float:
            """混合: 向量 0.7 + 关键词 0.3。"""
            if text_vec is None or query_vec is None:
                # 降级到纯关键词
                return keyword_score(query, text)
            vec_sim = cosine_similarity(query_vec, text_vec)
            kw = keyword_score(query, text) if query else 0.0
            return 0.7 * vec_sim + 0.3 * kw

        # 事实: 永久性的核心事实全取 + 向量/关键词匹配排序补充
        relevant_facts = []
        # 1) subject 命中 project / user / global 的优先
        if project:
            for f in facts:
                if f.subject in (project, "user", "global"):
                    relevant_facts.append(f)
        # 2) 按 query 相关性补充排序其它事实
        others = [f for f in facts if f not in relevant_facts]
        # 给没向量的事实补算向量并持久化回写
        facts_to_flush = [
            f for f in others if f.embedding is None
        ] + [
            f for f in relevant_facts if f.embedding is None
        ]
        if facts_to_flush:
            for f in facts_to_flush:
                f.embedding = embed_text(f"{f.subject} {f.relation} {f.obj}")
            self._flush_facts(facts)
        others.sort(
            key=lambda f: _hybrid(f"{f.subject} {f.relation} {f.obj}", f.embedding),
            reverse=True,
        )
        relevant_facts.extend(others[:5])

        # 事件: 向量/关键词相关 + 时间近因
        if project:
            scoped = [e for e in events if e.project == project]
        else:
            scoped = events
        # 给没向量的事件补算并持久化回写
        events_to_flush = [e for e in scoped if e.embedding is None]
        if events_to_flush:
            for e in events_to_flush:
                e.embedding = embed_text(e.text)
            self._flush_events(events)
        scoped = list(scoped)
        scoped.sort(
            key=lambda e: (_hybrid(e.text, e.embedding), e.timestamp),
            reverse=True,
        )
        recent_events = scoped[:top_k]

        return {
            "facts": relevant_facts[:12],
            "events": recent_events,
            "core_text": self.render_core_for_prompt(),
        }

    def _flush_events(self, all_events: list[EpisodicEvent]) -> None:
        """把事件列表整体回写到 episodic.jsonl (保留已补算的 embedding)。"""
        try:
            with self._episodic_path.open("w", encoding="utf-8") as f:
                for e in all_events:
                    f.write(json.dumps(asdict(e), ensure_ascii=False) + "\n")
        except OSError as e:
            logger.debug(f"episodic 回写失败: {e}")

    def _flush_facts(self, all_facts: list[SemanticFact]) -> None:
        """把事实列表整体回写到 semantic.jsonl (保留已补算的 embedding)。"""
        try:
            with self._semantic_path.open("w", encoding="utf-8") as f:
                for fac in all_facts:
                    f.write(json.dumps(asdict(fac), ensure_ascii=False) + "\n")
        except OSError as e:
            logger.debug(f"semantic 回写失败: {e}")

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
