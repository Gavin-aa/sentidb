"""BGE-small-zh-v1.5 中文 Embedding，CPU 推理。

依赖可选安装：pip install sentence-transformers
模型权重下载受限时设置镜像环境变量：HF_ENDPOINT=https://hf-mirror.com

**非对称检索**：BGE 系列的检索能力建立在"只在 query 一侧加指令前缀"上。
文档侧加了前缀反而会让检索变差（前缀是所有文档共有的噪声），查询侧不加则
检索质量明显下降——两个方向都是错的，所以文档与查询必须走**两个不同的方法**
（spec §10 第 5 条的决策，`embed` / `embed_query`）。
"""

from __future__ import annotations

import numpy as np

# BGE 官方给中文检索建议的查询指令前缀（文档侧**不加**）
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


class BgeEmbedding:
    def __init__(self, model_name: str = "BAAI/bge-small-zh-v1.5",
                 query_instruction: str | None = QUERY_INSTRUCTION) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as e:
            raise ImportError(
                "BgeEmbedding 需要 sentence-transformers，"
                "请运行: pip install sentence-transformers"
            ) from e
        self._model = SentenceTransformer(model_name, device="cpu")
        self.model_name = model_name
        # 允许显式关掉前缀（query_instruction=None）：换非 BGE 系模型、或想让
        # "文档与查询用同一种编码"时可关。**默认开着**——漏掉前缀是更难发现的错
        # （检索照样返回结果，只是名次变差），而多一个前缀最多是轻微损失。
        self.query_instruction = query_instruction
        # sentence-transformers 6.x 把 get_sentence_embedding_dimension 改名为
        # get_embedding_dimension；两者都支持，避免跟着上游改名而失效
        get_dim = getattr(self._model, "get_embedding_dimension", None) or \
            self._model.get_sentence_embedding_dimension
        self.dim = int(get_dim())

    def embed(self, texts: list[str]) -> np.ndarray:
        """文档侧编码：**不加**指令前缀（聚类是对称任务，前缀会污染文档表示）。"""
        return self._encode(texts)

    def embed_query(self, texts: list[str]) -> np.ndarray:
        """查询侧编码：按 BGE 约定加检索指令前缀。"""
        if not self.query_instruction:
            return self._encode(texts)
        return self._encode([self.query_instruction + t for t in texts])

    def _encode(self, texts: list[str]) -> np.ndarray:
        return np.asarray(
            self._model.encode(texts, normalize_embeddings=True),
            dtype=np.float32,
        )
