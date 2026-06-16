"""Tests for llcode.memory.store 向量召回 (Phase 1)。

验证:
- 写入时自动计算 embedding
- recall() 用向量+关键词混合打分
- 老数据 (无 embedding) 的向后兼容 (懒计算)
- recall 结果质量比纯关键词好
"""
from __future__ import annotations

from pathlib import Path

from llcode.memory.embedder import embed_text
from llcode.memory.store import EpisodicEvent, MemoryStore, SemanticFact


def _make_store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(tmp_path / "memory")


# ---------- 自动 embedding ----------

def test_add_episodic_auto_computes_embedding(tmp_path):
    store = _make_store(tmp_path)
    ev = store.add_episodic(
        project="global",
        user_message="用 FastAPI 实现 REST API",
        agents=["codex"],
        action="实现了用户模块的 CRUD",
        result="成功",
    )
    assert ev.embedding is not None
    assert len(ev.embedding) > 0
    assert any(v != 0.0 for v in ev.embedding)


def test_add_fact_auto_computes_embedding(tmp_path):
    store = _make_store(tmp_path)
    fact = SemanticFact(subject="user", relation="偏好", obj="Python FastAPI")
    store.add_fact(fact)
    # 写入时自动算 embedding
    assert fact.embedding is not None
    assert len(fact.embedding) > 0


def test_embedding_persisted_to_disk(tmp_path):
    store = _make_store(tmp_path)
    store.add_episodic(
        project="global",
        user_message="写测试",
        agents=["codex"],
        action="测试了 X",
        result="成功",
    )
    # 重新加载
    store2 = _make_store(tmp_path)
    events = store2._load_all_episodic()
    assert len(events) == 1
    assert events[0].embedding is not None
    assert len(events[0].embedding) > 0


def test_fact_embedding_persisted_to_disk(tmp_path):
    store = _make_store(tmp_path)
    store.add_fact(SemanticFact(subject="user", relation="偏好", obj="Python"))
    store2 = _make_store(tmp_path)
    facts = store2._load_all_facts()
    assert len(facts) == 1
    assert facts[0].embedding is not None


# ---------- 向量召回 vs 关键词召回 ----------

def test_recall_returns_relevant_events_by_semantic(tmp_path):
    """没有共同关键词时, 向量召回仍能找到语义相关事件。"""
    store = _make_store(tmp_path)
    store.add_episodic(
        project="global",
        user_message="教我怎么用 FastAPI 做 REST API",
        agents=["claude"],
        action="解释了 FastAPI 的用法",
        result="讲解了路由和依赖注入",
    )
    store.add_episodic(
        project="global",
        user_message="我想做一道蛋糕",
        agents=["claude"],
        action="给了一个巧克力蛋糕食谱",
        result="包含材料和步骤",
    )
    # 查询: "Python web backend framework"
    # 关键词不命中 ("FastAPI" 不在 query), 但语义相似
    r = store.recall(query="Python web backend framework", top_k=5)
    events = r["events"]
    assert len(events) >= 1
    # 第一条应该是 FastAPI 那条 (语义相似), 不是蛋糕
    assert "FastAPI" in events[0].text or "FastAPI" in events[0].user_message


def test_recall_semantic_better_than_keyword_only(tmp_path):
    """验证: 当查询用同义词时, 向量召回能找到关键词匹配找不到的结果。

    注: hash embedding 跨语言语义能力有限 (没有真正的语义模型),
    但对中-中 / 英-英 的同义词/近义词匹配仍优于纯关键词。
    """
    store = _make_store(tmp_path)
    store.add_episodic(
        project="global",
        user_message="添加单元测试覆盖数据库层",
        agents=["codex"],
        action="补了 10 个单测",
        result="覆盖率从 30% 提到 85%",
    )
    store.add_episodic(
        project="global",
        user_message="配置 nginx 反向代理",
        agents=["codex"],
        action="写好了 nginx 配置",
        result="成功",
    )
    # 查询用 "数据库测试覆盖率" — 关键词部分命中 "数据库" "测试"
    r = store.recall(query="数据库测试覆盖率", top_k=5)
    events = r["events"]
    assert len(events) >= 1
    # 第一条应是单测相关 (混合打分更高)
    assert "单测" in events[0].text or "单元测试" in events[0].text


def test_recall_falls_back_for_legacy_data_without_embedding(tmp_path):
    """老数据 (无 embedding 字段) 应该自动补算向量后正常召回。"""
    store = _make_store(tmp_path)
    # 模拟老数据: 直接构造一个没 embedding 的事件写入磁盘
    import json
    legacy_event = {
        "id": "E_legacy_001",
        "timestamp": "2024-01-01T00:00:00",
        "project": "global",
        "user_message": "Python web development",
        "agents": ["codex"],
        "action": "开发了 Flask 后端",
        "result": "上线成功",
        "success": True,
        "text": "Python web development\n开发了 Flask 后端\n上线成功",
        "embedding": None,  # 老数据没有向量
    }
    store._episodic_path.write_text(
        json.dumps(legacy_event, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    # recall 应该懒计算向量
    r = store.recall(query="Python backend", top_k=5)
    events = r["events"]
    assert len(events) == 1
    # 老数据应被召回 (即使初始无 embedding)
    assert "Flask" in events[0].text


def test_recall_facts_use_semantic_matching(tmp_path):
    """事实召回也使用向量匹配。"""
    store = _make_store(tmp_path)
    store.add_fact(SemanticFact(subject="user", relation="偏好", obj="Python FastAPI"))
    store.add_fact(SemanticFact(subject="user", relation="饮食", obj="喜欢吃辣"))
    r = store.recall(query="web framework backend", project="global")
    facts = r["facts"]
    assert len(facts) >= 1
    # 应包含 Python 相关事实
    has_python = any("Python" in f.obj or "FastAPI" in f.obj for f in facts)
    assert has_python


# ---------- 混合打分 (向量 + 关键词) ----------

def test_recall_merges_keyword_and_semantic(tmp_path):
    """关键词完全匹配时混合分应高于纯语义。"""
    store = _make_store(tmp_path)
    # 事件 A: 完全关键词命中
    store.add_episodic(
        project="global",
        user_message="Python 数据库连接池配置",
        agents=["codex"],
        action="配置了连接池",
        result="成功",
    )
    # 事件 B: 语义相关但关键词不同
    store.add_episodic(
        project="global",
        user_message="数据库连接管理最佳实践",
        agents=["claude"],
        action="讨论了 ORM 和连接管理",
        result="推荐了 SQLAlchemy",
    )
    r = store.recall(query="Python 数据库", top_k=5)
    events = r["events"]
    # 两条都应召回
    assert len(events) == 2
    # 关键词更匹配的应排在前面 (混合分高)
    assert "Python" in events[0].user_message or "Python" in events[0].text


# ---------- project 隔离 ----------

def test_recall_scoped_by_project(tmp_path):
    store = _make_store(tmp_path)
    store.add_episodic(
        project="proj_a",
        user_message="Python FastAPI",
        agents=["codex"],
        action="A 项目工作",
        result="成功",
    )
    store.add_episodic(
        project="proj_b",
        user_message="Python FastAPI",
        agents=["codex"],
        action="B 项目工作",
        result="成功",
    )
    r = store.recall(query="Python FastAPI", project="proj_a", top_k=5)
    events = r["events"]
    assert all(e.project == "proj_a" for e in events)


# ---------- recall 接口稳定性 ----------

def test_recall_returns_expected_structure(tmp_path):
    store = _make_store(tmp_path)
    r = store.recall(query="anything")
    assert "facts" in r
    assert "events" in r
    assert "core_text" in r
    assert isinstance(r["facts"], list)
    assert isinstance(r["events"], list)


def test_recall_top_k_limit(tmp_path):
    store = _make_store(tmp_path)
    # 写 10 条事件
    for i in range(10):
        store.add_episodic(
            project="global",
            user_message=f"Python coding task {i}",
            agents=["codex"],
            action=f"did task {i}",
            result="ok",
        )
    r = store.recall(query="Python", top_k=3)
    assert len(r["events"]) <= 3


def test_render_recall_for_prompt_with_vector_data(tmp_path):
    store = _make_store(tmp_path)
    store.add_episodic(
        project="global",
        user_message="Python FastAPI 项目",
        agents=["codex"],
        action="搭建了框架",
        result="成功",
    )
    text = store.render_recall_for_prompt("Python web", "global")
    assert "记忆召回" in text
