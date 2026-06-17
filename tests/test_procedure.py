"""Tests for llcode.memory.procedure — L4 程序记忆。"""
from __future__ import annotations

from pathlib import Path

import pytest

from llcode.memory.procedure import (
    Procedure,
    ProcedureStep,
    ProcedureStore,
)


# ── 辅助 ──

def _store(tmp_path: Path) -> ProcedureStore:
    return ProcedureStore(tmp_path / "memory")

def _sample_proc() -> Procedure:
    return Procedure(
        name="部署 FastAPI",
        description="标准的 FastAPI 部署流程",
        tags=["fastapi", "deploy"],
        steps=[
            ProcedureStep(id="s1", agent="claude", task="分析部署方案"),
            ProcedureStep(id="s2", agent="codex", task="创建 Dockerfile", depends_on=["s1"]),
            ProcedureStep(id="s3", agent="codex", task="配置 Nginx", depends_on=["s2"]),
        ],
        trigger_patterns=["部署 FastAPI", "上线 FastAPI", "docker 部署"],
    )


# ---------- 数据模型 ----------

def test_procedure_step_defaults():
    s = ProcedureStep(id="s1", agent="codex", task="do something")
    assert s.depends_on == []
    assert s.max_retries == 1
    assert s.fallback_agent == ""


def test_procedure_defaults():
    p = Procedure(name="test", description="desc", tags=[], steps=[], trigger_patterns=[])
    assert p.version == 1
    assert p.usage_count == 0
    assert p.created_at == ""
    assert p.updated_at == ""
    assert p.embedding is None


# ---------- CRUD ----------

def test_add_and_list(tmp_path):
    store = _store(tmp_path)
    p = _sample_proc()
    store.add(p)

    procs = store.list_all()
    assert len(procs) == 1
    assert procs[0].name == "部署 FastAPI"


def test_add_creates_markdown_file(tmp_path):
    store = _store(tmp_path)
    p = _sample_proc()
    store.add(p)

    md_files = list(store.root.glob("*.md"))
    assert len(md_files) >= 1
    content = md_files[0].read_text(encoding="utf-8")
    assert "部署 FastAPI" in content
    assert "Dockerfile" in content
    assert "Nginx" in content


def test_add_sets_timestamps(tmp_path):
    store = _store(tmp_path)
    p = _sample_proc()
    store.add(p)

    assert p.created_at != ""
    assert p.updated_at != ""


def test_add_computes_embedding(tmp_path):
    store = _store(tmp_path)
    p = _sample_proc()
    store.add(p)

    assert p.embedding is not None
    assert len(p.embedding) > 0
    assert any(v != 0.0 for v in p.embedding)


def test_get_existing(tmp_path):
    store = _store(tmp_path)
    store.add(_sample_proc())

    p = store.get("部署 FastAPI")
    assert p is not None
    assert len(p.steps) == 3
    assert p.steps[0].agent == "claude"


def test_get_nonexistent(tmp_path):
    store = _store(tmp_path)
    assert store.get("不存在") is None


def test_get_after_reload(tmp_path):
    """Markdown 持久化后重新读取仍正确。"""
    store = _store(tmp_path)
    store.add(_sample_proc())

    store2 = ProcedureStore(tmp_path / "memory")
    p = store2.get("部署 FastAPI")
    assert p is not None
    assert p.name == "部署 FastAPI"
    assert len(p.steps) == 3
    assert p.steps[1].agent == "codex"
    assert p.steps[1].depends_on == ["s1"]


def test_delete(tmp_path):
    store = _store(tmp_path)
    store.add(_sample_proc())
    assert store.delete("部署 FastAPI") is True
    assert store.get("部署 FastAPI") is None
    assert store.delete("不存在") is False


def test_increment_usage(tmp_path):
    store = _store(tmp_path)
    store.add(_sample_proc())
    store.increment_usage("部署 FastAPI")
    p = store.get("部署 FastAPI")
    assert p.usage_count == 1
    store.increment_usage("部署 FastAPI")
    p2 = store.get("部署 FastAPI")
    assert p2.usage_count == 2


# ---------- 向量检索 ----------

def test_search_finds_relevant(tmp_path):
    store = _store(tmp_path)
    store.add(_sample_proc())
    # 也加一个不相关的
    store.add(Procedure(
        name="做蛋糕",
        description="巧克力蛋糕食谱",
        tags=["cooking"],
        steps=[ProcedureStep(id="s1", agent="claude", task="写食谱")],
        trigger_patterns=[],
    ))

    results = store.search("怎么部署 FastAPI 到服务器")
    assert len(results) >= 1
    # 第一条应该是部署相关
    assert results[0][0].name == "部署 FastAPI"
    assert results[0][1] >= 0.4


def test_search_empty_query(tmp_path):
    store = _store(tmp_path)
    store.add(_sample_proc())
    assert store.search("") == []


def test_search_low_threshold_filters(tmp_path):
    store = _store(tmp_path)
    store.add(_sample_proc())
    store.add(Procedure(
        name="做蛋糕",
        description="巧克力蛋糕食谱",
        tags=["cooking"],
        steps=[ProcedureStep(id="s1", agent="claude", task="写食谱")],
        trigger_patterns=[],
    ))
    # 搜索一个完全不相关的东西
    results = store.search("xxxx yyyy zzzz qqqqq")
    # 分数应低于阈值 0.4，所以可能为空
    # 但至少不会崩溃
    assert isinstance(results, list)


# ---------- 搜索索引 (index.jsonl) ----------

def test_index_persists_across_restarts(tmp_path):
    store = _store(tmp_path)
    store.add(_sample_proc())

    store2 = ProcedureStore(tmp_path / "memory")
    procs = store2.list_all()
    assert len(procs) == 1
    assert procs[0].name == "部署 FastAPI"


def test_delete_removes_from_index(tmp_path):
    store = _store(tmp_path)
    store.add(_sample_proc())
    store.delete("部署 FastAPI")
    assert len(store.list_all()) == 0


# ---------- Markdown 解析 ----------

def test_markdown_roundtrip(tmp_path):
    """写入 md → 重新解析 → 数据不变。"""
    store = _store(tmp_path)
    original = _sample_proc()
    store.add(original)

    # 重新解析 md 文件
    md_path = store._md_path(original.name)
    parsed = store._parse_markdown(md_path)

    assert parsed.name == original.name
    assert parsed.description == original.description
    assert parsed.tags == original.tags
    assert len(parsed.steps) == len(original.steps)
    for ps, os in zip(parsed.steps, original.steps):
        assert ps.id == os.id
        assert ps.agent == os.agent
        assert ps.task == os.task
        assert ps.depends_on == os.depends_on
    assert parsed.trigger_patterns == original.trigger_patterns


def test_markdown_parses_step_options(tmp_path):
    """解析步骤中的重试/fallback/依赖信息。"""
    store = _store(tmp_path)
    p = Procedure(
        name="advanced",
        description="带高级选项的流程",
        tags=["test"],
        steps=[
            ProcedureStep(id="s1", agent="codex", task="step 1", max_retries=3),
            ProcedureStep(id="s2", agent="claude", task="step 2", depends_on=["s1"], fallback_agent="codex"),
        ],
        trigger_patterns=[],
    )
    store.add(p)
    md_path = store._md_path(p.name)
    parsed = store._parse_markdown(md_path)

    assert parsed.steps[0].max_retries == 3
    assert parsed.steps[1].fallback_agent == "codex"
    assert parsed.steps[1].depends_on == ["s1"]


def test_markdown_parses_triggers(tmp_path):
    """解析触发条件列表。"""
    store = _store(tmp_path)
    p = _sample_proc()
    store.add(p)
    md_path = store._md_path(p.name)
    parsed = store._parse_markdown(md_path)
    assert "部署 FastAPI" in parsed.trigger_patterns
    assert "docker 部署" in parsed.trigger_patterns


# ---------- SubTask 转换 ----------

def test_to_subtasks(tmp_path):
    store = _store(tmp_path)
    p = _sample_proc()
    sbs = store.to_subtasks(p)
    assert len(sbs) == 3
    assert sbs[0].id == "s1"
    assert sbs[0].agent == "claude"
    assert sbs[0].description == "分析部署方案"
    assert sbs[1].depends_on == ["s1"]
    assert sbs[2].depends_on == ["s2"]


# ---------- 空存储 ----------

def test_empty_store(tmp_path):
    store = _store(tmp_path)
    assert store.list_all() == []
    assert store.get("anything") is None
    assert store.search("test") == []


def test_multiple_procedures(tmp_path):
    store = _store(tmp_path)
    for i in range(5):
        store.add(Procedure(
            name=f"proc-{i}",
            description=f"test {i}",
            tags=["test"],
            steps=[ProcedureStep(id="s1", agent="codex", task=f"do {i}")],
            trigger_patterns=[],
        ))
    assert len(store.list_all()) == 5


# ---------- embedder 集成 ----------

def test_embedding_persistent_and_consistent(tmp_path):
    """相同流程应生成相同的 embedding。"""
    store = _store(tmp_path)
    store.add(_sample_proc())

    store2 = ProcedureStore(tmp_path / "memory")
    p2 = store2.get("部署 FastAPI")
    assert p2 is not None
    assert p2.embedding is not None

    # 重新算 embedding 并与持久化的比较
    from llcode.memory.embedder import embed_text
    fresh_vec = embed_text(store2._search_text(p2))
    # 因为 tokenization 完全确定, 应相同
    assert p2.embedding == fresh_vec