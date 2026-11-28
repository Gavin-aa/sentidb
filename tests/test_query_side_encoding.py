"""查询文本必须走**查询侧**编码（`embed_query`），不是文档侧（`embed`）。

## 这条判据的由来（审查实测，不是设想）

`MultiModelStore._query_vector` 原来写的是 `model.embed([text])` —— 那是**文档侧**。
对 `BgeEmbedding` 这种非对称模型，两侧不是同一个函数：查询侧要加指令前缀
（`为这个句子生成表示以用于检索相关文章：`），文档侧加了反而掉分。
后果实测：同一库、同一 k，两侧向量余弦 **0.8819**、top-10 **有 3 条不同**、
第 1 名 **0.4728 vs 0.4230**。也就是说：**跑的不是文档说要在跑的那个东西**。

`embedding/base.py` 早就提供了 `embed_queries(model, texts)`（模型没实现
`embed_query` 时回退到 `embed`，对对称模型完全正确），只是多模型这条线一次都没调它
（全仓只有 doc 库那条线在用）。

## 为什么这两条判据必须成对

只断"调了 `embed_query`"会被一个恒真形态骗过：如果测试模型的两侧返回同一个向量，
换不换都是绿的。所以：
- 第一条用**两侧返回值不同**的桩，断"查询那一侧被调过"，并断**排序确实跟着查询侧走**；
- 第二条是**正控制**：只实现 `embed` 的模型必须仍然能用（回退路径不能被这次改动弄断）。
"""

from __future__ import annotations

import numpy as np
import pytest

from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 4
DOC_VECTOR = [1.0, 0.0, 0.0, 0.0]
QUERY_VECTOR = [0.0, 1.0, 0.0, 0.0]


class _Asymmetric:
    """两侧**故意不同**：文档侧 e1、查询侧 e2（两者正交 ⇒ 余弦 0）。

    这样"用了哪一侧"可以从分数直接读出来：用文档侧算，分数是 1.0；
    用查询侧算，分数是 0.0。不依赖"是否调过某个方法"这种间接证据。
    """

    name = "AsymmetricSpy"
    dim = DIM

    def __init__(self) -> None:
        self.calls: list[str] = []

    def embed(self, texts: list[str]) -> np.ndarray:
        self.calls.append("embed")
        return np.tile(np.array(DOC_VECTOR), (len(texts), 1))

    def embed_query(self, texts: list[str]) -> np.ndarray:
        self.calls.append("embed_query")
        return np.tile(np.array(QUERY_VECTOR), (len(texts), 1))


class _Symmetric:
    """只实现 `embed` 的模型（回退路径的正控制）。"""

    name = "SymmetricSpy"
    dim = DIM

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.tile(np.array(DOC_VECTOR), (len(texts), 1))


def _store(tmp_path, model):
    store = loader.create_multimodel_store(tmp_path / "mm", embedding=model)
    store.put(EntityKey("answer", 1),
              row={"author_id": "a" * 32, "question_id": 1, "body_text": "正文",
                   "voteup_count": 0, "comment_count": 0, "created_at": 1},
              vector=DOC_VECTOR)
    return store


def test_the_query_text_is_encoded_on_the_query_side(tmp_path) -> None:
    """`vector_top_k(text=...)` 必须用**查询侧**编码：分数要跟着查询侧走。

    红的样子：把 `embed_queries(model, [text])` 改回 `model.embed([text])` ⇒
    分数变成 1.0（文档侧与文档向量同向），这条断的是 0.0。
    """
    model = _Asymmetric()
    store = _store(tmp_path, model)
    try:
        hits, _k = store.vector_top_k(text="随便问一句", k=1)
        assert "embed_query" in model.calls, model.calls
        assert len(hits) == 1, hits
        score = float(hits[0][0])          # 命中是 (分数, 身份, 行)
        assert score is not None
        assert score == pytest.approx(0.0, abs=1e-9), (
            f"分数是 {score}：这说明用的还是**文档侧**编码（与文档向量同向 ⇒ 1.0）；"
            f"查询侧与文档侧正交，正确结果应为 0.0")
    finally:
        store.close()


def test_a_model_without_embed_query_still_works_through_the_fallback(tmp_path) -> None:
    """正控制：只实现 `embed` 的模型必须仍然可用（回退到 `embed`，不当成错误）。"""
    model = _Symmetric()
    store = _store(tmp_path, model)
    try:
        hits, _k = store.vector_top_k(text="随便问一句", k=1)
        assert len(hits) == 1, hits
        score = float(hits[0][0])          # 命中是 (分数, 身份, 行)
        assert score == pytest.approx(1.0, abs=1e-9), score
    finally:
        store.close()
