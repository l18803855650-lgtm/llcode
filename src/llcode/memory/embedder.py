"""轻量嵌入器 — 零依赖、纯 Python。

设计目标: 在没有 sentence-transformers/sklearn/numpy 时仍能工作。
- 把文本转成固定维度的稀疏/稠密向量 (hash-based)
- 纯 Python 计算余弦相似度
- 支持中英混合 (字符 n-gram + 词 n-gram)

性能: 对千条以内的记忆够用 (单次 < 1ms)。规模大了再换真向量库。
"""
from __future__ import annotations

import hashlib
import math
import re
from typing import Iterable


# 维度: 越大越精细, 越大越稀疏。256 在小规模场景下足够。
DEFAULT_DIM = 256

# 词 n-gram 范围
MIN_NGRAM = 1
MAX_NGRAM = 3

# 字符 n-gram 范围 (中文友好)
MIN_CHAR_NGRAM = 2
MAX_CHAR_NGRAM = 4

# 中文按字符切, 英文按词切
_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]+|[\u4e00-\u9fff]+")


def _tokenize(text: str) -> list[str]:
    """中英分词: 英文按词, 中文按字符。"""
    out: list[str] = []
    for m in _TOKEN_RE.findall(text.lower()):
        if re.match(r"[\u4e00-\u9fff]+", m):
            # 中文: 拆成字符
            out.extend(c for c in m if c.strip())
        else:
            out.append(m)
    return out


def _char_ngrams(text: str, n_min: int, n_max: int) -> Iterable[str]:
    """字符 n-gram, 含空格分隔的中文/英文 token。"""
    s = text.lower().strip()
    if not s:
        return
    for n in range(n_min, n_max + 1):
        for i in range(len(s) - n + 1):
            yield s[i:i + n]


def _hash_to_index(token: str, dim: int) -> int:
    """把 token 稳定映射到 0..dim-1。"""
    h = hashlib.md5(token.encode("utf-8")).digest()
    # 用前 4 字节当 uint32
    val = int.from_bytes(h[:4], "big")
    return val % dim


def _hash_to_weight(token: str) -> float:
    """token 权重: 1 / log(频率预估), 简化用 token 长度近似。"""
    # 短 token (标点/单字) 权低, 长 token (实体/长词) 权高
    n = len(token)
    if n <= 1:
        return 0.5
    if n >= 4:
        return 1.0
    return 0.7


def embed_text(text: str, dim: int = DEFAULT_DIM, normalize: bool = True) -> list[float]:
    """把文本转成 dim 维稠密向量。

    特征: 词 unigram/bigram/trigram + 字符 bigram/trigram。
    冲突靠 hash, 通过 tf-idf-like 权重缓解。
    """
    if not text:
        return [0.0] * dim

    vec = [0.0] * dim

    # 词 n-gram
    tokens = _tokenize(text)
    for n in range(MIN_NGRAM, MAX_NGRAM + 1):
        for i in range(len(tokens) - n + 1):
            gram = " ".join(tokens[i:i + n])
            idx = _hash_to_index(gram, dim)
            vec[idx] += _hash_to_weight(gram)

    # 字符 n-gram (补强中文)
    for gram in _char_ngrams(text, MIN_CHAR_NGRAM, MAX_CHAR_NGRAM):
        idx = _hash_to_index("c:" + gram, dim)
        vec[idx] += 0.3 * _hash_to_weight(gram)

    if normalize:
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]

    return vec


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """纯 Python 余弦相似度, 假设 a/b 已归一化则等价内积。"""
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def top_k_similar(
    query_vec: list[float],
    candidates: list[tuple[str, list[float]]],
    top_k: int = 5,
    min_score: float = 0.0,
) -> list[tuple[str, float]]:
    """找出最相似的 top_k。

    Args:
        query_vec: 查询向量
        candidates: [(id, vec), ...]
        top_k: 返回数量
        min_score: 最低相似度阈值, 低于此分的丢弃
    """
    scored = []
    for cid, vec in candidates:
        s = cosine_similarity(query_vec, vec)
        if s >= min_score:
            scored.append((cid, s))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_k]


# ── 关键词打分 (混合打分用) ─────────────────────────────

def keyword_score(query: str, text: str) -> float:
    """关键词重叠率, 0-1。"""
    q = set(_tokenize(query))
    t = set(_tokenize(text))
    if not q or not t:
        return 0.0
    return len(q & t) / len(q)


def hybrid_score(
    query: str,
    text: str,
    query_vec: list[float],
    text_vec: list[float],
    alpha: float = 0.7,
) -> float:
    """混合打分: 向量相似度 + 关键词重叠。

    alpha: 向量权重 (1-alpha 是关键词权重)。
    """
    vec_sim = cosine_similarity(query_vec, text_vec)
    kw = keyword_score(query, text)
    return alpha * vec_sim + (1 - alpha) * kw
