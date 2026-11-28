"""基于字符 bigram 特征哈希的离线确定性 Embedding（开发/测试用）。

不依赖任何外部模型；语义能力弱，但保证：共享 bigram 越多的文本，余弦相似度越高。
"""

from __future__ import annotations

import hashlib

import numpy as np


class HashingEmbedding:
    def __init__(self, dim: int = 128) -> None:
        if dim <= 0:
            raise ValueError("dim 必须为正整数")
        self.dim = dim

    def embed(self, texts: list[str]) -> np.ndarray:
        vecs = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            for bigram in self._bigrams(text):
                bucket = int.from_bytes(
                    hashlib.md5(bigram.encode("utf-8")).digest()[:4], "little"
                ) % self.dim
                vecs[i, bucket] += 1.0
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return vecs / norms

    def embed_query(self, texts: list[str]) -> np.ndarray:
        """查询侧编码：哈希空间是对称的（没有指令前缀的概念），直接复用 `embed`。

        显式写出来而不是靠 `getattr` 兜底：接口上有一个方法，"
        "查询该怎么编码"就必须由每个实现自己回答一遍，漏掉是编译期能发现的。
        """
        return self.embed(texts)

    @staticmethod
    def _bigrams(text: str) -> list[str]:
        chars = [c for c in text if not c.isspace()]
        if not chars:
            return []
        if len(chars) == 1:
            return chars
        return [c1 + c2 for c1, c2 in zip(chars, chars[1:])]
