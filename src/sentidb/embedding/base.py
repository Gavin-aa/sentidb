from typing import Protocol

import numpy as np


class EmbeddingModel(Protocol):
    """文本向量化接口：输入文本列表，返回 (n, dim) 的 L2 归一化 float32 矩阵。

    `embed` 用于**文档侧**（入库、聚类）；`embed_query` 用于**检索侧的查询文本**。
    两者分开是因为有些模型是非对称的：BGE 系列要求只在 query 上加一条指令前缀
    （`为这个句子生成表示以用于检索相关文章：`）才能发挥检索能力，文档侧加前缀反而会
    掉分。对称模型（哈希桩、多数句向量模型）让 `embed_query` 直接复用 `embed` 即可。

    为什么把它写进协议：检索路径只认这个接口，接口上没有它，"查询该怎么编码"就
    没人需要回答，而漏掉的表现是**检索照样返回结果、只是名次变差**——最难发现的一类错
    （spec §10 第 5 条定的决策，就在一个版本里漏掉过）。写进接口后，实现者会被明确问到
    这个问题；运行时侧则由 `embed_queries()` 统一处理（见下）。
    """

    dim: int

    def embed(self, texts: list[str]) -> np.ndarray:
        ...

    def embed_query(self, texts: list[str]) -> np.ndarray:
        """把**查询文本**编码成向量（可与 `embed` 不同：如加检索指令前缀）。"""
        ...


def embed_queries(model: EmbeddingModel, texts: list[str]) -> np.ndarray:
    """按**查询侧**约定编码文本，模型没实现 `embed_query` 时回退到 `embed`。

    为什么要有这个回退：`Protocol` 只在类型检查时存在，运行时 `isinstance` 都不检查，
    所以"实现了 embed 但没实现 embed_query"的模型一定会出现（本项目自己的测试桩就是）。
    对**对称**模型回退是完全正确的——它们的查询侧本来就等于文档侧，回退不改变任何行为。

    回退只对"看起来对称"的模型安全。非对称模型必须自己实现 `embed_query`：
    `BgeEmbedding` 实现了，且 `tests/test_bge.py` 直接钉住"前缀确实加在了查询上、
    没有加在文档上"——把这条保证放在实现方的测试里，比放在运行时更结实。
    """
    method = getattr(model, "embed_query", None)
    return np.asarray(model.embed(texts) if method is None else method(texts))
