"""Tests for llcode.memory.embedder — 零依赖哈希向量嵌入器。"""
from __future__ import annotations

import math

from llcode.memory.embedder import (
    DEFAULT_DIM,
    _char_ngrams,
    _hash_to_index,
    _hash_to_weight,
    _tokenize,
    cosine_similarity,
    embed_text,
    hybrid_score,
    keyword_score,
    top_k_similar,
)


# ---------- 基础功能 ----------

def test_embed_text_returns_zero_vector_for_empty():
    vec = embed_text("")
    assert len(vec) == DEFAULT_DIM
    assert all(v == 0.0 for v in vec)


def test_embed_text_correct_dimension():
    vec = embed_text("hello world")
    assert len(vec) == DEFAULT_DIM


def test_embed_text_custom_dimension():
    vec = embed_text("hello", dim=128)
    assert len(vec) == 128


def test_embed_text_normalized_unit_length():
    vec = embed_text("Python is a great programming language")
    norm = math.sqrt(sum(v * v for v in vec))
    assert abs(norm - 1.0) < 1e-6  # 归一化


def test_embed_text_deterministic():
    """相同输入应产生相同向量。"""
    v1 = embed_text("hello world")
    v2 = embed_text("hello world")
    assert v1 == v2


def test_embed_text_different_inputs_different_vectors():
    v1 = embed_text("Python programming")
    v2 = embed_text("cooking recipe")
    # 不完全相同
    assert v1 != v2


# ---------- 相似度 ----------

def test_cosine_similarity_identical_text():
    """相同文本相似度为 1.0。"""
    vec = embed_text("FastAPI web framework")
    sim = cosine_similarity(vec, vec)
    assert abs(sim - 1.0) < 1e-6


def test_cosine_similarity_similar_text():
    """相似文本应有较高相似度。"""
    v1 = embed_text("Python FastAPI web development")
    v2 = embed_text("FastAPI Python backend framework")
    sim = cosine_similarity(v1, v2)
    assert sim > 0.3


def test_cosine_similarity_unrelated_text():
    """无关文本应有低相似度。"""
    v1 = embed_text("Python FastAPI web development")
    v2 = embed_text("chocolate cake baking recipe")
    sim = cosine_similarity(v1, v2)
    assert sim < 0.1


def test_cosine_similarity_chinese_works():
    """中文文本应能正确处理。"""
    v1 = embed_text("今天天气很好适合出去散步")
    v2 = embed_text("天气晴朗适合户外运动")
    v3 = embed_text("数据库索引优化策略")
    sim_12 = cosine_similarity(v1, v2)
    sim_13 = cosine_similarity(v1, v3)
    # 相关中文 > 无关中文
    assert sim_12 > sim_13


def test_cosine_similarity_empty_input():
    """空向量应返回 0。"""
    assert cosine_similarity([], []) == 0.0
    assert cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0
    assert cosine_similarity([1.0, 0.0], []) == 0.0


# ---------- 关键词打分 ----------

def test_keyword_score_no_overlap():
    assert keyword_score("python", "java") == 0.0


def test_keyword_score_partial_overlap():
    s = keyword_score("python fastapi database", "python and fastapi")
    # 3 个 query tokens, 命中 2 个
    assert 0.5 < s < 1.0


def test_keyword_score_full_overlap():
    s = keyword_score("python fastapi", "python fastapi framework")
    # 2 个 query tokens, 命中 2 个
    assert s == 1.0


def test_keyword_score_chinese():
    s = keyword_score("天气好", "今天天气好适合")
    assert s > 0.5


def test_keyword_score_empty():
    assert keyword_score("", "anything") == 0.0
    assert keyword_score("anything", "") == 0.0


# ---------- 混合打分 ----------

def test_hybrid_score_prefers_better_match():
    q = "FastAPI Python backend"
    qv = embed_text(q)
    v_good = embed_text("Python FastAPI backend framework")
    v_bad = embed_text("chocolate cake recipe")
    s_good = hybrid_score(q, "Python FastAPI backend framework", qv, v_good)
    s_bad = hybrid_score(q, "chocolate cake recipe", qv, v_bad)
    assert s_good > s_bad


# ---------- top_k_similar ----------

def test_top_k_similar_returns_top():
    candidates = [
        ("a", embed_text("Python programming language")),
        ("b", embed_text("chocolate cake recipe")),
        ("c", embed_text("Python web development")),
        ("d", embed_text("random unrelated text")),
    ]
    qv = embed_text("Python coding")
    results = top_k_similar(qv, candidates, top_k=2)
    assert len(results) == 2
    # 前 2 应该是最相似的
    assert results[0][1] >= results[1][1]  # 降序


def test_top_k_similar_min_score_filters():
    candidates = [
        ("a", embed_text("Python")),
        ("b", embed_text("completely different thing")),
    ]
    qv = embed_text("Python")
    # 设高 min_score, 只保留非常相似的
    results = top_k_similar(qv, candidates, top_k=5, min_score=0.99)
    # "a" 自身相似度 = 1.0 必入选
    # "b" 应该被过滤
    assert "a" in [r[0] for r in results]
    assert "b" not in [r[0] for r in results]


# ---------- 内部工具函数 ----------

def test_hash_to_index_deterministic():
    """相同 token 应映射到相同索引。"""
    a = _hash_to_index("python", 256)
    b = _hash_to_index("python", 256)
    assert a == b


def test_hash_to_index_in_range():
    for token in ["a", "python", "你好", "FastAPI", "长字符串测试" * 10]:
        idx = _hash_to_index(token, 256)
        assert 0 <= idx < 256


def test_hash_to_weight_long_token_heavier():
    w_short = _hash_to_weight("a")
    w_long = _hash_to_weight("python")
    assert w_long > w_short


def test_tokenize_chinese_chars():
    toks = _tokenize("你好世界")
    # 中文按字符拆
    assert "你" in toks
    assert "好" in toks


def test_tokenize_english_words():
    toks = _tokenize("Hello World python_code")
    assert "hello" in toks
    assert "world" in toks
    assert "python_code" in toks


def test_tokenize_mixed():
    toks = _tokenize("Python 中文 mixed")
    # 英文保留 + 中文按字
    assert "python" in toks
    assert "中" in toks
    assert "文" in toks


def test_char_ngrams_produces_expected_n():
    ngrams = list(_char_ngrams("hello", 2, 3))
    # bigrams: he, el, ll, lo; trigrams: hel, ell, llo
    assert "he" in ngrams
    assert "lo" in ngrams
    assert "hel" in ngrams
    assert "llo" in ngrams


def test_char_ngrams_empty():
    assert list(_char_ngrams("", 2, 3)) == []


# ---------- 向量存储一致性 ----------

def test_embed_text_consistent_across_calls():
    """确保两次调用相同文本产生完全相同的向量 (持久化兼容)。"""
    text = "FastAPI web framework for Python backend"
    vec1 = embed_text(text)
    vec2 = embed_text(text)
    assert vec1 == vec2
    # 且向量的 L2 范数为 1
    norm = math.sqrt(sum(v * v for v in vec1))
    assert abs(norm - 1.0) < 1e-6
