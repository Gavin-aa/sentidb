# SentiDB 核心引擎实现计划（P1 向量化 → P2 事件引擎 → P3 合体）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现 SentiDB 的两个技术内核——可插拔向量化模块与自研 CF-Tree 分层事件聚类引擎——并合体为可回放的舆情事件提取 pipeline（纯内存，不碰存储层）。

**Architecture:** `embedding/`（EmbeddingModel 协议 + Hashing/BGE 两实现）→ `events/`（CF/CFEntry 数值核 + CFTree 平衡树 + EventEngine 生命周期）→ `pipeline.py`（文本→向量→事件树 + 时间戳回放）。每个阶段独立可测试、可演示。

**Tech Stack:** Python 3.11+ / NumPy / pytest；可选：sentence-transformers（BGE）、matplotlib（2D 演示）。

**环境约定（Windows / PowerShell）：**
- 安装：`pip install -e ".[dev]"`（PowerShell 中引号不可省）；离线时 `pip install -e . --no-deps`（需已有 numpy/pytest）
- 测试命令一律 `python -m pytest tests/xxx.py -v`
- 提交命令中的路径用相对路径

**设计要点（来自 spec 第 10 节，实现时必须遵守）：**
1. 所有 Embedding 输出 L2 归一化（单位向量下欧氏 ≡ 余弦）
2. CFEntry 吸收**原地修改**（保证 event_id 稳定）；pyclustering 的 cftree.py:977 下钻取父节点距离是 bug，我们按下钻条目距离
3. 事件合并走引擎层别名映射，不做树内手术
4. 参考代码（nanoVectorDB-main / twitter-incremental-clustering-main / pyclustering-master）只读不抄，且不入库（见 Task 1 的 .gitignore）

---

## Task 1: 项目骨架

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `src/sentidb/__init__.py`
- Create: `src/sentidb/embedding/__init__.py`
- Create: `src/sentidb/events/__init__.py`
- Create: `tests/test_smoke.py`

- [ ] **Step 1: 写 pyproject.toml**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "sentidb"
version = "0.1.0"
description = "舆情事件分析向量数据库"
requires-python = ">=3.11"
dependencies = ["numpy>=1.26"]

[project.optional-dependencies]
dev = ["pytest>=8.0"]
# transformers 上界是刻意的：`.[embed]` 若不约束，pip 会把共享环境里的 transformers 升到 5.x，
# 破坏同环境中的 chromadb / marker-pdf / magic-pdf（它们都要求 transformers<5）
embed = ["sentence-transformers>=2.7", "transformers<5"]
demo = ["matplotlib>=3.8"]

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

- [ ] **Step 2: 写 .gitignore**

```gitignore
__pycache__/
*.pyc
*.egg-info/
.pytest_cache/
.venv/
build/
dist/
assets/*.png
data/
# 外部参考项目：只读，不入库
nanoVectorDB-main/
twitter-incremental-clustering-main/
pyclustering-master/
```

- [ ] **Step 3: 写包占位文件**

`src/sentidb/__init__.py`：

```python
"""SentiDB：舆情事件分析向量数据库。"""

__version__ = "0.1.0"
```

`src/sentidb/embedding/__init__.py` 与 `src/sentidb/events/__init__.py` 均为空文件。

- [ ] **Step 4: 写冒烟测试 tests/test_smoke.py**

```python
import sentidb


def test_package_importable():
    assert sentidb.__version__ == "0.1.0"
```

- [ ] **Step 5: 安装并跑通测试**

Run: `pip install -e ".[dev]"` 然后 `python -m pytest tests/test_smoke.py -v`
Expected: 1 passed

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml .gitignore src tests
git commit -m "chore: 项目骨架（src 布局 + pytest + 参考项目入库忽略）"
```

---

## Task 2: HashingEmbedding（离线开发用向量化）

**Files:**
- Create: `src/sentidb/embedding/base.py`
- Create: `src/sentidb/embedding/hashing.py`
- Test: `tests/test_hashing.py`

- [ ] **Step 1: 写失败测试 tests/test_hashing.py**

```python
import numpy as np
import pytest

from sentidb.embedding.hashing import HashingEmbedding


def test_output_shape_and_dtype():
    emb = HashingEmbedding(dim=128)
    out = emb.embed(["测试文本", "另一条"])
    assert out.shape == (2, 128)
    assert out.dtype == np.float32


def test_deterministic():
    emb = HashingEmbedding()
    assert np.array_equal(emb.embed(["北京"]), emb.embed(["北京"]))


def test_rows_are_unit_norm():
    emb = HashingEmbedding()
    out = emb.embed(["北京今天天气很好"])
    assert np.allclose(np.linalg.norm(out, axis=1), 1.0)


def test_empty_text_gives_zero_vector():
    emb = HashingEmbedding()
    out = emb.embed([""])
    assert np.allclose(out, 0.0)


def test_shared_bigram_gives_positive_similarity():
    emb = HashingEmbedding()
    a, b = emb.embed(["北京", "北京欢迎你"])
    assert float(a @ b) > 0.0


def test_invalid_dim_rejected():
    with pytest.raises(ValueError):
        HashingEmbedding(dim=0)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_hashing.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'sentidb.embedding.hashing'`

- [ ] **Step 3: 实现 base.py 与 hashing.py**

`src/sentidb/embedding/base.py`：

```python
from typing import Protocol

import numpy as np


class EmbeddingModel(Protocol):
    """文本向量化接口：输入文本列表，返回 (n, dim) 的 L2 归一化 float32 矩阵。"""

    dim: int

    def embed(self, texts: list[str]) -> np.ndarray:
        ...
```

`src/sentidb/embedding/hashing.py`：

```python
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

    @staticmethod
    def _bigrams(text: str) -> list[str]:
        chars = [c for c in text if not c.isspace()]
        if not chars:
            return []
        if len(chars) == 1:
            return chars
        return [c1 + c2 for c1, c2 in zip(chars, chars[1:])]
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_hashing.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add src/sentidb/embedding tests/test_hashing.py
git commit -m "feat(embedding): EmbeddingModel 协议 + HashingEmbedding 离线实现"
```

---

## Task 3: BgeEmbedding（主力向量化，离线可测部分）

**Files:**
- Create: `src/sentidb/embedding/bge.py`
- Test: `tests/test_bge.py`

说明：真实模型加载需要下载权重，不做自动化测试；这里只测试"缺依赖时的报错提示"这一可离线测的行为。真实效果在 Task 10 端到端冒烟时人工验证。

- [ ] **Step 1: 写失败测试 tests/test_bge.py**

```python
import importlib.util
import sys
import types

import numpy as np
import pytest

from sentidb.embedding.bge import BgeEmbedding


def test_missing_dependency_gives_actionable_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(ImportError, match="pip install"):
        BgeEmbedding()


@pytest.mark.skipif(
    importlib.util.find_spec("sentence_transformers") is None,
    reason="sentence-transformers 未安装（真实模型效果在 Task 10 人工验证）",
)
def test_bge_vectors_are_unit_norm():
    """契约校验：BGE 输出必须是 L2 归一化 float32。

    CF-Tree 的"欧氏距离 ≡ 余弦相似度"建立在单位向量之上，
    非归一化的 Embedding 会静默改变 threshold 的语义。
    """
    emb = BgeEmbedding()
    out = emb.embed(["测试文本", "另一段中文"])
    assert emb.dim == 512          # 固定维度：P4 存储层按定长向量页组织，维度漂移会破坏不变量
    assert out.dtype == np.float32
    assert out.shape == (2, emb.dim)
    assert np.allclose(np.linalg.norm(out, axis=1), 1.0, atol=1e-5)


def test_forwards_normalization_and_cast(monkeypatch):
    """离线契约校验：包装层确实转发归一化开关并把结果统一为 float32。

    用假的 sentence_transformers 模块驱动真实代码路径，
    使"归一化契约"在没有模型、没有网络的机器上也能被验证
    （上面那个真实模型测试在本机被 skip，不能作为唯一保障）。
    """
    calls: dict = {}
    fake = types.ModuleType("sentence_transformers")

    class _Stub:
        def __init__(self, name: str, device: str | None = None) -> None:
            calls.update(name=name, device=device)

        def get_sentence_embedding_dimension(self) -> int:
            return 512

        def encode(self, texts, **kwargs):
            calls.update(kwargs)
            return np.ones((len(texts), 512), dtype=np.float64)   # 故意返回 float64

    fake.SentenceTransformer = _Stub
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake)

    emb = BgeEmbedding()
    out = emb.embed(["测试", "另一条"])

    assert calls["device"] == "cpu"
    assert calls["normalize_embeddings"] is True
    assert out.dtype == np.float32
    assert out.shape == (2, 512)


def test_dim_lookup_supports_both_api_names(monkeypatch):
    """sentence-transformers 6.x 把 get_sentence_embedding_dimension 改名为 get_embedding_dimension。"""
    for name in ("get_sentence_embedding_dimension", "get_embedding_dimension"):
        fake = types.ModuleType("sentence_transformers")

        class _Stub:
            def __init__(self, model_name, device=None):
                pass

            def encode(self, texts, **kwargs):
                return np.ones((len(texts), 8), dtype=np.float64)

        setattr(_Stub, name, lambda self: 8)
        fake.SentenceTransformer = _Stub
        monkeypatch.setitem(sys.modules, "sentence_transformers", fake)
        assert BgeEmbedding().dim == 8
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_bge.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'sentidb.embedding.bge'`

- [ ] **Step 3: 实现 src/sentidb/embedding/bge.py**

```python
"""BGE-small-zh-v1.5 中文 Embedding，CPU 推理。

依赖可选安装：pip install sentence-transformers
模型权重下载受限时设置镜像环境变量：HF_ENDPOINT=https://hf-mirror.com
"""

from __future__ import annotations

import numpy as np


class BgeEmbedding:
    def __init__(self, model_name: str = "BAAI/bge-small-zh-v1.5") -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as e:
            raise ImportError(
                "BgeEmbedding 需要 sentence-transformers，"
                "请运行: pip install sentence-transformers"
            ) from e
        self._model = SentenceTransformer(model_name, device="cpu")
        # sentence-transformers 6.x 把 get_sentence_embedding_dimension 改名为
        # get_embedding_dimension；两者都支持，避免跟着上游改名而失效
        get_dim = getattr(self._model, "get_embedding_dimension", None) or \
            self._model.get_sentence_embedding_dimension
        self.dim = int(get_dim())

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.asarray(
            self._model.encode(texts, normalize_embeddings=True),
            dtype=np.float32,
        )
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_bge.py -v`
Expected: 2 passed, 1 skipped（跳过的是需真实模型权重的那个；包装层契约由假模块测试离线覆盖）

- [ ] **Step 5: Commit**

```bash
git add src/sentidb/embedding/bge.py tests/test_bge.py
git commit -m "feat(embedding): BgeEmbedding（CPU 推理，缺依赖时给出可操作的报错）"
```

---

## Task 4: CF / CFEntry（聚类特征数值核）

**Files:**
- Create: `src/sentidb/events/cf.py`
- Test: `tests/test_cf.py`

- [ ] **Step 1: 写失败测试 tests/test_cf.py**

```python
import numpy as np
import pytest

from sentidb.events.cf import CF, CFEntry


def test_single_point_cf():
    cf = CF(np.array([3.0, 4.0]))
    assert cf.n == 1
    assert np.allclose(cf.centroid, [3.0, 4.0])
    assert cf.radius == 0.0
    assert cf.diameter == 0.0


def test_absorb_updates_moments_and_centroid():
    cf = CF(np.array([0.0, 0.0]))
    cf.absorb(np.array([2.0, 0.0]))
    assert cf.n == 2
    assert np.allclose(cf.centroid, [1.0, 0.0])
    assert cf.radius == 1.0        # n=2 时 RMS 半径恰等于平均距离
    assert cf.diameter == 2.0      # n=2 时 RMS 直径恰等于两点距离


def test_merged_equals_absorb_both():
    a = CF(np.array([0.0, 0.0]))
    b = CF(np.array([2.0, 0.0]))
    m = CF.merged(a, b)
    ref = CF(np.array([0.0, 0.0]))
    ref.absorb(np.array([2.0, 0.0]))
    assert m.n == ref.n
    assert np.allclose(m.centroid, ref.centroid)
    assert m.radius == pytest.approx(ref.radius)


def test_diameter_if_absorbed_does_not_mutate():
    cf = CF(np.array([0.0, 0.0]))
    d = cf.diameter_if_absorbed(np.array([2.0, 0.0]))
    assert d == pytest.approx(2.0)
    assert cf.n == 1               # 未被修改


def test_sq_distances():
    a = CF(np.array([0.0, 0.0]))
    b = CF(np.array([3.0, 4.0]))
    assert a.sq_distance_to(b) == pytest.approx(25.0)
    assert a.sq_distance_to_point(np.array([3.0, 4.0])) == pytest.approx(25.0)


def test_cfentry_tracks_event_meta_and_time_span():
    e = CFEntry(np.array([0.0, 0.0]), timestamp=100.0, event_id=7)
    e.absorb_point(np.array([0.1, 0.0]), timestamp=50.0)
    e.absorb_point(np.array([0.2, 0.0]), timestamp=300.0)
    assert e.event_id == 7
    assert e.n == 3
    assert e.first_seen == 50.0    # min
    assert e.last_seen == 300.0    # max


def test_centroid_cache_invalidated_after_absorb():
    cf = CF(np.array([0.0, 0.0]))
    c1 = cf.centroid.copy()
    cf.absorb(np.array([2.0, 0.0]))
    assert not np.allclose(cf.centroid, c1)


def test_radius_and_diameter_are_rms_not_mean():
    """半径/直径是 BIRCH 的均方根量，不是平均距离/最大距离（n≥3 时二者不同）。"""
    pts = [np.array([0.0]), np.array([1.0]), np.array([3.0])]
    cf = CF(pts[0])
    for p in pts[1:]:
        cf.absorb(p)
    c = np.array([4.0 / 3.0])
    rms_radius = float(np.sqrt(sum(float(((p - c) ** 2).sum()) for p in pts) / 3))
    mean_radius = float(sum(float(np.abs(p - c).sum()) for p in pts) / 3)
    assert cf.radius == pytest.approx(rms_radius)
    assert cf.radius != pytest.approx(mean_radius)

    pairs = [(pts[i], pts[j]) for i in range(3) for j in range(i + 1, 3)]
    rms_diameter = float(
        np.sqrt(sum(float(((a - b) ** 2).sum()) for a, b in pairs) * 2 / (3 * 2))
    )
    assert cf.diameter == pytest.approx(rms_diameter)
    assert cf.diameter < 3.0       # 小于最大点对距离 → 确认不是"最大距离"


def test_diameter_if_absorbed_matches_merged():
    """Task 5 的吸收判定依赖这个试探公式，必须在 n>1 时与真实合并结果一致。"""
    cf = CF(np.array([0.0, 0.0]))
    for x in (1.0, 2.0, 3.0, 4.0):
        cf.absorb(np.array([x, 0.0]))
    q = np.array([5.0, 0.0])
    assert cf.diameter_if_absorbed(q) == pytest.approx(CF.merged(cf, CF(q)).diameter)


def test_dimension_mismatch_does_not_corrupt_state():
    """维度不匹配必须在修改任何状态之前抛出（否则 n 与实际内容永久不一致）。"""
    cf = CF(np.array([1.0, 0.0]))
    with pytest.raises(ValueError):
        cf.absorb(np.array([1.0, 2.0, 3.0]))
    assert cf.n == 1
    assert np.allclose(cf.ls, [1.0, 0.0])
    assert cf.radius == 0.0


def test_centroid_returned_by_copy():
    """质心返回副本：调用方改写不得污染内部缓存。"""
    cf = CF(np.array([1.0, 0.0]))
    cf.absorb(np.array([3.0, 0.0]))
    leaked = cf.centroid
    leaked[0] = 999.0
    assert cf.centroid[0] == pytest.approx(2.0)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_cf.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'sentidb.events.cf'`

- [ ] **Step 3: 实现 src/sentidb/events/cf.py**

```python
"""聚类特征（Clustering Feature）：CF = (N, LS, SS)。

可加性是核心性质：吸收一个点、合并两个簇都是 O(dim) 的加法。
计算统一用 float64 保证 SS 的数值稳定性。
"""

from __future__ import annotations

import numpy as np


class CF:
    """纯数值聚类特征。树节点的聚合特征与叶子条目共用此算术。"""

    __slots__ = ("n", "ls", "ss", "_centroid", "_radius", "_diameter")

    def __init__(self, vector: np.ndarray) -> None:
        v = np.asarray(vector, dtype=np.float64).ravel()
        self.n = 1
        self.ls = v.copy()
        self.ss = float(v @ v)
        self._invalidate_cache()

    @staticmethod
    def empty(dim: int) -> "CF":
        """构造空 CF。恒返回纯 CF——CFEntry 不走此路径，避免绕过其 __init__。"""
        obj = CF.__new__(CF)
        obj.n = 0
        obj.ls = np.zeros(dim, dtype=np.float64)
        obj.ss = 0.0
        obj._invalidate_cache()
        return obj

    def clone(self) -> "CF":
        obj = CF.empty(self.ls.size)
        obj.absorb_cf(self)
        return obj

    @staticmethod
    def merged(a: "CF", b: "CF") -> "CF":
        """合并两个 CF。恒返回纯 CF（树节点聚合特征不携带事件元数据）。"""
        obj = CF.empty(a.ls.size)
        obj.absorb_cf(a)
        obj.absorb_cf(b)
        return obj

    def absorb(self, vector: np.ndarray) -> None:
        v = np.asarray(vector, dtype=np.float64).ravel()
        if v.size != self.ls.size:
            raise ValueError(f"维度不匹配：{v.size} != {self.ls.size}")
        # 先校验后修改：失败时绝不能留下"n 已加、向量未加"的损坏状态
        self.ls += v
        self.ss += float(v @ v)
        self.n += 1
        self._invalidate_cache()

    def absorb_cf(self, other: "CF") -> None:
        if other.ls.size != self.ls.size:
            raise ValueError(f"维度不匹配：{other.ls.size} != {self.ls.size}")
        self.ls += other.ls
        self.ss += other.ss
        self.n += other.n
        self._invalidate_cache()

    @property
    def centroid(self) -> np.ndarray:
        if self._centroid is None:
            if self.n == 0:
                raise ValueError("空 CF 无质心")
            self._centroid = self.ls / self.n
        return self._centroid.copy()   # 返回副本：外部改写不得污染缓存

    @property
    def radius(self) -> float:
        if self._radius is None:
            if self.n == 0:
                self._radius = 0.0
            else:
                c = self.centroid
                var = (self.ss - 2.0 * float(self.ls @ c) + self.n * float(c @ c)) / self.n
                self._radius = float(np.sqrt(max(var, 0.0)))
        return self._radius

    @property
    def diameter(self) -> float:
        if self._diameter is None:
            if self.n < 2:
                self._diameter = 0.0
            else:
                part = 2.0 * self.n * self.ss - 2.0 * float(self.ls @ self.ls)
                self._diameter = float(np.sqrt(max(part, 0.0) / (self.n * (self.n - 1))))
        return self._diameter

    def sq_distance_to(self, other: "CF") -> float:
        diff = self.centroid - other.centroid
        return float(diff @ diff)

    def sq_distance_to_point(self, vector: np.ndarray) -> float:
        diff = self.centroid - np.asarray(vector, dtype=np.float64).ravel()
        return float(diff @ diff)

    def diameter_if_absorbed(self, vector: np.ndarray) -> float:
        """试探：吸收 vector 后的直径（不修改自身）。"""
        v = np.asarray(vector, dtype=np.float64).ravel()
        n2 = self.n + 1
        ls2 = self.ls + v
        ss2 = self.ss + float(v @ v)
        part = 2.0 * n2 * ss2 - 2.0 * float(ls2 @ ls2)
        return float(np.sqrt(max(part, 0.0) / (n2 * (n2 - 1))))

    def _invalidate_cache(self) -> None:
        self._centroid = None
        self._radius = None
        self._diameter = None


class CFEntry(CF):
    """叶节点条目 = 一个"子事件"。event_id 由 CFTree 分配，终身不变。"""

    __slots__ = ("event_id", "first_seen", "last_seen")

    def __init__(self, vector: np.ndarray, timestamp: float, event_id: int) -> None:
        super().__init__(vector)
        self.event_id = event_id
        self.first_seen = float(timestamp)
        self.last_seen = float(timestamp)

    def absorb_point(self, vector: np.ndarray, timestamp: float) -> None:
        self.absorb(vector)
        ts = float(timestamp)
        self.first_seen = min(self.first_seen, ts)
        self.last_seen = max(self.last_seen, ts)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_cf.py -v`
Expected: 11 passed

- [ ] **Step 5: Commit**

```bash
git add src/sentidb/events/cf.py tests/test_cf.py
git commit -m "feat(events): CF/CFEntry 聚类特征数值核（可加、带事件元数据）"
```

---

## Task 5: CFTree 插入与吸收（不含分裂）

**Files:**
- Create: `src/sentidb/events/cftree.py`
- Test: `tests/test_cftree_insert.py`

- [ ] **Step 1: 写失败测试 tests/test_cftree_insert.py**

```python
import numpy as np
import pytest

from sentidb.events.cftree import CFTree


def test_first_insert_creates_root_leaf():
    tree = CFTree(threshold=0.5)
    entry, created = tree.insert(np.array([1.0, 0.0]), timestamp=0.0)
    assert created is True
    assert entry.event_id == 0
    assert tree.height == 1
    assert tree.n_points == 1


def test_nearby_point_is_absorbed():
    tree = CFTree(threshold=0.5)
    e1, _ = tree.insert(np.array([1.0, 0.0]), timestamp=0.0)
    e2, created = tree.insert(np.array([1.0, 0.1]), timestamp=1.0)
    assert created is False
    assert e2 is e1                 # 原地吸收：同一个条目对象
    assert e1.n == 2
    assert e1.last_seen == 1.0
    assert tree.n_entries == 1


def test_far_point_creates_new_entry():
    tree = CFTree(threshold=0.5)
    tree.insert(np.array([1.0, 0.0]), timestamp=0.0)
    e2, created = tree.insert(np.array([-1.0, 0.0]), timestamp=1.0)
    assert created is True
    assert e2.event_id == 1
    assert tree.n_entries == 2


def test_event_ids_are_unique_and_increasing():
    tree = CFTree(threshold=0.1)
    ids = [tree.insert(np.array([float(i) * 10, 0.0]), timestamp=0.0)[0].event_id
           for i in range(5)]
    assert ids == [0, 1, 2, 3, 4]


def test_entry_diameter_never_exceeds_threshold():
    rng = np.random.default_rng(0)
    tree = CFTree(threshold=0.3, max_leaf_entries=1000)
    center = np.array([0.0, 0.0])
    for _ in range(200):
        tree.insert(center + rng.normal(0, 0.05, size=2), timestamp=0.0)
    for entry in tree.iter_entries():
        assert entry.diameter <= 0.3 + 1e-9


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        CFTree(threshold=0)
    with pytest.raises(ValueError):
        CFTree(threshold=float("nan"))
    with pytest.raises(ValueError):
        CFTree(threshold=float("inf"))
    with pytest.raises(ValueError):
        CFTree(branching_factor=1)
    with pytest.raises(ValueError):
        CFTree(branching_factor=2.5)


def test_dimension_mismatch_rejected():
    """维度错配必须在入口报错：否则 diameter_if_absorbed 静默返回 0.0，
    会被误读为"完全紧凑"从而接受一切。"""
    tree = CFTree(threshold=0.5)
    tree.insert(np.array([1.0, 0.0]), timestamp=0.0)
    with pytest.raises(ValueError):
        tree.insert(np.array([1.0, 0.0, 0.0]), timestamp=1.0)
    assert tree.n_points == 1        # 失败的插入不得计数
    assert tree.n_entries == 1


def test_non_finite_vector_rejected():
    """NaN/Inf 会永久污染祖先聚合特征，必须在入口拒绝。"""
    tree = CFTree(threshold=0.5)
    tree.insert(np.array([1.0, 0.0]), timestamp=0.0)
    with pytest.raises(ValueError):
        tree.insert(np.array([np.nan, 0.0]), timestamp=1.0)
    with pytest.raises(ValueError):
        tree.insert(np.array([np.inf, 0.0]), timestamp=2.0)
    assert tree.n_points == 1
    assert np.isfinite(tree.root.feature.ss)


def test_batch_input_rejected():
    """误传 (N, dim) 批次会在 ravel 后变成一条超长向量，必须显式拒绝。"""
    tree = CFTree(threshold=0.5)
    tree.insert(np.array([1.0, 0.0]), timestamp=0.0)
    with pytest.raises(ValueError):
        tree.insert(np.array([[1.0, 0.0], [1.0, 0.0]]), timestamp=1.0)
    assert tree.n_points == 1


def test_numpy_integer_params_accepted():
    """配置可能来自 numpy 标量（如 np.int64），必须接受。"""
    tree = CFTree(threshold=0.5, branching_factor=np.int64(8),
                  max_leaf_entries=np.int32(16))
    tree.insert(np.array([1.0, 0.0]), timestamp=0.0)
    assert tree.n_entries == 1
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_cftree_insert.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'sentidb.events.cftree'`（注：本机先跑 Task 5 时是 7 项；加固轮加入上面 3 项后为 10 项）

- [ ] **Step 3: 实现 src/sentidb/events/cftree.py（本任务先实现插入/下钻/吸收；`_split` 先抛 NotImplementedError）**

```python
"""自研 CF-Tree：增量的、保持平衡的层次聚类树（BIRCH 核心结构）。

与经典 BIRCH 的关系：插入/分裂算法一致；
差异：固定阈值（不做超限重建）、不做最终凝聚聚类（树即产品）、
叶子条目携带事件元数据（CFEntry）。
下钻按"子节点与待插入向量的质心距离"选路（pyclustering cftree.py:977
误用父节点距离，此处不犯同样错误）。
"""

from __future__ import annotations

import numpy as np

from sentidb.events.cf import CF, CFEntry


class _Leaf:
    __slots__ = ("feature", "parent", "entries")
    is_leaf = True

    def __init__(self, feature: CF, parent, entries: list[CFEntry]) -> None:
        self.feature = feature
        self.parent = parent
        self.entries = entries


class _NonLeaf:
    __slots__ = ("feature", "parent", "children")
    is_leaf = False

    def __init__(self, feature: CF, parent, children: list) -> None:
        self.feature = feature
        self.parent = parent
        self.children = children


class CFTree:
    def __init__(self, threshold: float = 0.5, branching_factor: int = 8,
                 max_leaf_entries: int = 16) -> None:
        if threshold <= 0:
            raise ValueError("threshold 必须为正")
        if branching_factor < 2:
            raise ValueError("branching_factor 至少为 2")
        if max_leaf_entries < 2:
            raise ValueError("max_leaf_entries 至少为 2")
        self.threshold = float(threshold)
        self.branching_factor = branching_factor
        self.max_leaf_entries = max_leaf_entries
        self.root = None
        self.leaves: list[_Leaf] = []
        self.n_points = 0
        self._next_id = 0

    # ---- 对外接口 ----

    def insert(self, vector: np.ndarray, timestamp: float = 0.0) -> tuple[CFEntry, bool]:
        """插入一条向量，返回 (所属条目, 是否新建条目)。"""
        v = np.asarray(vector, dtype=np.float64).ravel()
        if self.root is not None and v.size != self.root.feature.ls.size:
            # 入口单点校验：热路径的距离函数（下钻 ~24 次/插入）不做逐次守卫，
            # 但维度错配必须在此拦下——否则 diameter_if_absorbed 会静默返回 0.0，
            # 被读作"完全紧凑"而接受一切。
            raise ValueError(
                f"向量维度不匹配：{v.size} != {self.root.feature.ls.size}"
            )
        self.n_points += 1

        if self.root is None:
            entry = self._new_entry(v, timestamp)
            self.root = _Leaf(CF(v), None, [entry])
            self.leaves.append(self.root)
            return entry, True

        leaf = self._descend(v)
        nearest = min(leaf.entries, key=lambda e: e.sq_distance_to_point(v))
        if nearest.diameter_if_absorbed(v) <= self.threshold:
            nearest.absorb_point(v, timestamp)
            self._absorb_upward(leaf, v)
            return nearest, False

        entry = self._new_entry(v, timestamp)
        leaf.entries.append(entry)
        self._absorb_upward(leaf, v)
        node = leaf
        while node is not None and self._overflow(node):
            node = self._split(node)
        return entry, True

    def iter_entries(self):
        for leaf in self.leaves:
            yield from leaf.entries

    @property
    def n_entries(self) -> int:
        return sum(len(leaf.entries) for leaf in self.leaves)

    @property
    def height(self) -> int:
        h = 0
        node = self.root
        while node is not None:
            h += 1
            node = None if node.is_leaf else node.children[0]
        return h

    def leaf_depths(self) -> list[int]:
        depths = []
        for leaf in self.leaves:
            d, node = 1, leaf.parent
            while node is not None:
                d += 1
                node = node.parent
            depths.append(d)
        return depths

    # ---- 内部 ----

    def _new_entry(self, v: np.ndarray, timestamp: float) -> CFEntry:
        entry = CFEntry(v, timestamp, self._next_id)
        self._next_id += 1
        return entry

    def _descend(self, v: np.ndarray) -> _Leaf:
        node = self.root
        while not node.is_leaf:
            node = min(node.children, key=lambda c: c.feature.sq_distance_to_point(v))
        return node

    def _absorb_upward(self, leaf: _Leaf, v: np.ndarray) -> None:
        node = leaf
        while node is not None:
            node.feature.absorb(v)
            node = node.parent

    def _overflow(self, node) -> bool:
        if node.is_leaf:
            return len(node.entries) > self.max_leaf_entries
        return len(node.children) > self.branching_factor

    def _split(self, node):
        raise NotImplementedError("Task 6 实现")
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_cftree_insert.py -v`
Expected: 10 passed

- [ ] **Step 5: Commit**

```bash
git add src/sentidb/events/cftree.py tests/test_cftree_insert.py
git commit -m "feat(events): CFTree 插入/下钻/原地吸收（分裂留待 Task 6）"
```

---

## Task 6: CFTree 分裂与平衡

**Files:**
- Modify: `src/sentidb/events/cftree.py`（替换 `_split`）
- Test: `tests/test_cftree_split.py`

- [ ] **Step 1: 写失败测试 tests/test_cftree_split.py**

```python
import math

import numpy as np

from sentidb.events.cf import CF
from sentidb.events.cftree import CFTree

SPREAD = [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0), (10.0, 10.0), (20.0, 20.0)]


def test_leaf_split_when_overflow():
    tree = CFTree(threshold=0.05, branching_factor=8, max_leaf_entries=4)
    for i, p in enumerate(SPREAD):
        tree.insert(np.array(p), timestamp=float(i))
    assert len(tree.leaves) == 2
    assert tree.height == 2
    assert len(set(tree.leaf_depths())) == 1      # 所有叶子同深度（平衡）
    assert tree.n_entries == 5
    assert sum(e.n for e in tree.iter_entries()) == tree.n_points


def test_root_split_grows_height():
    tree = CFTree(threshold=0.05, branching_factor=2, max_leaf_entries=2)
    rng = np.random.default_rng(1)
    for i in range(40):
        tree.insert(rng.uniform(0, 100, size=2), timestamp=float(i))
    assert tree.height >= 3
    assert len(set(tree.leaf_depths())) == 1
    assert sum(e.n for e in tree.iter_entries()) == tree.n_points


def test_invariants_under_random_mixed_load():
    rng = np.random.default_rng(2)
    tree = CFTree(threshold=0.3, branching_factor=4, max_leaf_entries=6)
    centers = [np.array([0.0, 0.0]), np.array([10.0, 10.0]), np.array([-10.0, 10.0])]
    for i in range(500):
        c = centers[i % 3]
        tree.insert(c + rng.normal(0, 0.05, size=2), timestamp=float(i))
    assert len(set(tree.leaf_depths())) == 1
    assert sum(e.n for e in tree.iter_entries()) == tree.n_points == 500
    for entry in tree.iter_entries():
        assert entry.diameter <= 0.3 + 1e-9


def test_no_unary_internal_nodes():
    """内部节点必须有 ≥2 个孩子。

    "固定种子 + 其余就近" 会让内部节点退化成 1-vs-其余（实测占比过半），
    使树高虚增、每次插入的下钻层数翻倍。k-means 式再分配就是为消除它。
    """
    rng = np.random.default_rng(3)
    tree = CFTree(threshold=0.05, branching_factor=4, max_leaf_entries=4)
    for i in range(200):
        tree.insert(rng.uniform(0, 100, size=2), timestamp=float(i))
    internals = []
    stack = [tree.root]
    while stack:
        node = stack.pop()
        if not node.is_leaf:
            internals.append(node)
            stack.extend(node.children)
    assert internals, "应当产生了内部节点"
    assert all(len(n.children) >= 2 for n in internals)
    # 高度上界：装下全部叶子所需的 bf 叉层数 + 松弛 2
    assert tree.height <= math.ceil(math.log(max(len(tree.leaves), 2), 4)) + 2


def test_structure_invariants_after_many_splits():
    rng = np.random.default_rng(4)
    tree = CFTree(threshold=0.05, branching_factor=3, max_leaf_entries=4)
    for i in range(300):
        tree.insert(rng.uniform(0, 100, size=2), timestamp=float(i))

    # 1) 平衡：全部叶子同深度，且 height == 最大叶深
    assert len(set(tree.leaf_depths())) == 1
    assert tree.height == max(tree.leaf_depths())

    # 2) leaves 注册表 == 从根可达的叶子集合（分裂后不得残留或重复）
    reachable = []
    stack = [tree.root]
    while stack:
        node = stack.pop()
        if node.is_leaf:
            reachable.append(node)
        else:
            stack.extend(node.children)
    assert {id(x) for x in reachable} == {id(x) for x in tree.leaves}

    # 3) 每级聚合特征 == 其子树条目的合并（分裂会改变求和顺序，用容差）
    def subtree_cf(node):
        acc = CF.empty(2)
        if node.is_leaf:
            for e in node.entries:
                acc.absorb_cf(e)
        else:
            for c in node.children:
                acc.absorb_cf(subtree_cf(c))
        return acc

    ref = subtree_cf(tree.root)
    assert tree.root.feature.n == ref.n == tree.n_points
    assert np.allclose(tree.root.feature.ls, ref.ls, rtol=1e-9, atol=1e-9)
    assert np.allclose([tree.root.feature.ss], [ref.ss], rtol=1e-9, atol=1e-9)

    # 4) 总数守恒
    assert sum(e.n for e in tree.iter_entries()) == tree.n_points == 300


def test_descend_follows_nearest_child_each_level():
    """下钻必须在每层选"质心最近的子节点"。

    手工按同一规则从根走一遍，结果必须与 _descend 一致
    （若误用父节点距离或总取第一个孩子，会走到另一个叶子而失败）。
    """
    rng = np.random.default_rng(6)
    tree = CFTree(threshold=0.02, branching_factor=3, max_leaf_entries=4)
    for i in range(200):
        tree.insert(rng.uniform(0, 100, size=2), timestamp=float(i))
    assert tree.height >= 3, "需要多层级才能真正检验下钻"

    q = np.array([50.0, 50.0])
    node = tree.root
    while not node.is_leaf:
        node = min(node.children, key=lambda c: c.feature.sq_distance_to_point(q))
    assert tree._descend(q) is node


def test_split_groups_respect_min_size():
    """分裂必须遵守规模下限：k≥4 时两组各 ≥2（否则产生单子内部节点）。

    数据必须让下限**真正生效**：一个离群点 + 一条极紧密的线。
    若用均匀共线点（如 [i, 0.0]），k-means 再分配天然均衡，下限永不触发，
    测试就变成恒真（实测 k∈3..20 触发 0 次）。
    """
    from sentidb.events.cf import CFEntry
    from sentidb.events.cftree import _Leaf

    tree = CFTree(threshold=0.05, branching_factor=8, max_leaf_entries=4)
    for k in range(3, 21):
        pts = [np.array([0.0, 0.0])] + [np.array([100.0 + 1e-3 * i, 0.0])
                                        for i in range(1, k)]
        entries = [CFEntry(p, float(i), i) for i, p in enumerate(pts)]
        node = _Leaf(CF.empty(2), None, entries)
        for e in entries:
            node.feature.absorb_cf(e)
        a, b = tree._split_items(node)
        floor = min(k // 2, 2)
        assert len(a.entries) >= floor
        assert len(b.entries) >= floor
        assert len(a.entries) + len(b.entries) == k
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_cftree_split.py -v`
Expected: FAIL，`NotImplementedError: Task 6 实现`

- [ ] **Step 3: 实现 `_split` 及辅助方法（替换 cftree.py 中的 `_split` 占位）**

```python
    def _register_leaf(self, leaf: "_Leaf") -> None:
        """登记叶子并记录其在 leaves 中的下标（配合 swap-remove 实现 O(1) 删除）。"""
        leaf.idx = len(self.leaves)
        self.leaves.append(leaf)

    def _unregister_leaf(self, leaf: "_Leaf") -> None:
        """O(1) 交换删除。

        leaves 的顺序自 Task 6 起无意义（iter_entries 的 docstring 已声明），
        因此可以把末位移到被删位置。每次删除只触碰 1 个元素；
        若用 list.remove，需扫描约 #leaves/2 个元素，扫描量随规模平方增长
        （实测：2.5k→30k 规模下扫描量按 4.0×/倍增 增长）。
        """
        i = leaf.idx
        assert i >= 0 and self.leaves[i] is leaf, "叶子未注册或 idx 已失效"
        last = self.leaves.pop()
        if i < len(self.leaves):
            self.leaves[i] = last
            last.idx = i
        leaf.idx = -1

    def _split(self, node) -> "_NonLeaf":
        """分裂溢出节点，返回父节点以继续向上传播。根溢出时树长高一层。

        顺序很关键：**先把两个子节点完整构造好，再一次性换挂**
        （父指针 + leaves 注册表）。若边构造边改父指针，第二次构造若抛异常
        （MemoryError/中断），会留下"子节点父指针指向已丢弃节点"的静默损坏——
        _absorb_upward 会绕过原节点，使其聚合特征永久陈旧。
        """
        a, b = self._split_items(node)

        parent = node.parent
        if parent is None:
            parent = _NonLeaf(node.feature.clone(), None, [a, b])
            self.root = parent
        else:
            parent.children.remove(node)
            parent.children.extend((a, b))
        a.parent = parent
        b.parent = parent
        if not node.is_leaf:
            # 内部节点分裂：孙子节点的父指针必须改挂到新子节点，
            # 否则它们仍指向被丢弃的旧节点，_absorb_upward 会绕过新节点导致聚合永久陈旧。
            # 放在此处（两个子节点都已构造好之后）才不破坏换挂的原子性。
            for child in a.children:
                child.parent = a
            for child in b.children:
                child.parent = b

        if node.is_leaf:
            self._unregister_leaf(node)
            self._register_leaf(a)
            self._register_leaf(b)
        return parent

    def _split_items(self, node) -> tuple:
        """把节点一分为二。

        1) 取质心最远的一对做初始种子（第二个种子有意弃用：初始只分
           "种子 1 / 其余"，第二组由再分配确定）
        2) **k-means 式再分配**：用两组的组质心重新就近归类，迭代至稳定
        3) 再分配带**最小规模下限**：把"迁移代价最小"的条目从大组补进小组
        4) 若再分配出现空组，保留上一轮分组

        第 2 步是必需的：只做"固定种子 + 其余就近"会让内部节点退化成
        1-vs-其余，树高虚增、下钻层数翻倍。

        第 3 步同样必需：纯就近归类的 k-means 有不退化的**不动点**——
        种子 1 单独成组、其余全归另一组，实测大量内部节点分裂仍落在该点上。

        注意 items 与 cf 的区别：叶节点的 item 本身就是 CFEntry，非叶节点的 item
        是**节点**，距离必须算在 item.feature 上（cfs 预取只服务于 k-means 循环；
        种子搜索仍走 key 提取器）。
        """
        leaf = node.is_leaf
        items = list(node.entries) if leaf else list(node.children)
        cfs = [it if leaf else it.feature for it in items]
        cls = _Leaf if leaf else _NonLeaf

        k = len(items)
        min_size = min(k // 2, 2)     # 两组各 ≥min_size（仅 bf≥3 时成立；bf=2 是已知局限）
        seed1, _seed2 = self._farthest_pair(items, key=lambda it: it if leaf else it.feature)
        seed_idx = next(i for i, it in enumerate(items) if it is seed1)
        groups: list[list[int]] = [[seed_idx], [i for i in range(k) if i != seed_idx]]

        for _ in range(5):
            centers = [self._group_cf([cfs[i] for i in g]) for g in groups]
            # 两个距离都留下：补足小组时要挑"迁移代价最小"的条目
            dist = [[cfs[i].sq_distance_to(c) for c in centers] for i in range(k)]
            idx: list[list[int]] = [[], []]
            for i in range(k):
                idx[0 if dist[i][0] <= dist[i][1] else 1].append(i)
            while len(idx[0]) < min_size or len(idx[1]) < min_size:
                src = 0 if len(idx[0]) > len(idx[1]) else 1
                dst = 1 - src
                if not idx[src]:
                    break             # 理论不可达：2*min_size ≤ k
                move = min(idx[src], key=lambda i: dist[i][dst] - dist[i][src])
                idx[src].remove(move)
                idx[dst].append(move)
            if {*idx[0]} == {*groups[0]}:
                groups = idx
                break
            groups = idx

        a = self._make_child(cls, node.parent, [items[i] for i in groups[0]],
                             [cfs[i] for i in groups[0]])
        b = self._make_child(cls, node.parent, [items[i] for i in groups[1]],
                             [cfs[i] for i in groups[1]])
        return a, b

    @staticmethod
    def _make_child(cls, parent, items: list, cfs: list):
        """构造子节点：聚合特征 = 组内 CF 之和。父指针由 _split 统一设置。"""
        feature = CF.empty(cfs[0].ls.size)
        for cf in cfs:
            feature.absorb_cf(cf)
        return cls(feature, parent, list(items))

    @staticmethod
    def _group_cf(cfs: list) -> CF:
        """组内 CF 的合并（用于再分配时取组质心）。"""
        acc = CF.empty(cfs[0].ls.size)
        for cf in cfs:
            acc.absorb_cf(cf)
        return acc

    @staticmethod
    def _farthest_pair(items: list, key=lambda x: x) -> tuple:
        """找质心距离最远的一对 item，返回 **item 本身**（不是 CF）。

        key 是 CF **提取器**（叶条目恒等，非叶节点取 .feature），二者不可混用——
        把提取出的 CF 当节点用会在首次内部节点分裂时崩溃。
        """
        best: tuple = (None, None)
        best_d = -1.0
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                d = key(items[i]).sq_distance_to(key(items[j]))
                if d > best_d:
                    best_d = d
                    best = (items[i], items[j])
        return best
```

**同批附带的三处小修（前两处由 Task 5 审查发现，第三处由 Task 6 spec 审查发现）：**

1. `insert` 入口注释里的"下钻 14~42 次/插入"不准确（实测是**距离调用**次数：叶内扫描为主，未分裂时可达 O(叶容量)）。把该两行注释改为：
   ```
           # 入口单点校验：每次插入会做数十次距离调用（叶内扫描为主），热路径不做逐次守卫，
           # 但以下两类错误输入必须在任何状态修改之前拦下：
   ```
2. 参数校验放宽到 numpy 整数：`isinstance(branching_factor, int)` → `isinstance(branching_factor, (int, np.integer))`；`max_leaf_entries` 同理（否则 `np.int64(8)` 这类来自配置/数组的整数会被误拒）。
3. `_Leaf` 增加 `idx` 槽位以支持 O(1) 叶子注销：
   ```python
   class _Leaf:
       __slots__ = ("feature", "parent", "entries", "idx")
       is_leaf = True

       def __init__(self, feature: CF, parent, entries: list[CFEntry]) -> None:
           self.feature = feature
           self.parent = parent
           self.entries = entries
           self.idx = -1          # 在 CFTree.leaves 中的下标，供 O(1) 交换删除使用
   ```
   同时把 `insert` 里创建根叶子的 `self.leaves.append(self.root)` 改为 `self._register_leaf(self.root)`。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_cftree_split.py -v` 和 `python -m pytest tests/test_cftree_insert.py -v`
Expected: 7 passed + 10 passed（插入测试不回归）

- [ ] **Step 5: Commit**

```bash
git add src/sentidb/events/cftree.py tests/test_cftree_split.py
git commit -m "feat(events): CFTree 分裂（k-means 式再分配避免退化）+ 结构不变量测试"
```

---

## Task 7: EventEngine（事件生命周期）

**Files:**
- Create: `src/sentidb/events/engine.py`
- Test: `tests/test_engine.py`

- [ ] **Step 1: 写失败测试 tests/test_engine.py**

```python
import numpy as np
import pytest

from sentidb.events.engine import EventEngine, EventStatus

V1 = np.array([1.0, 0.0, 0.0, 0.0])
V1_NEAR = np.array([0.995, 0.1, 0.0, 0.0])   # 距 V1 约 0.1
V2 = np.array([0.0, 1.0, 0.0, 0.0])          # 与 V1 正交


def test_new_event_starts_emerging_then_activates():
    engine = EventEngine(burst_min_size=3)
    e1 = engine.add_document(0, V1, timestamp=0.0)
    engine.add_document(1, V1, timestamp=1.0)
    assert engine.get_event(e1).status is EventStatus.EMERGING
    engine.add_document(2, V1, timestamp=2.0)
    ev = engine.get_event(e1)
    assert ev.status is EventStatus.ACTIVE
    assert ev.size == 3
    assert ev.first_seen == 0.0 and ev.last_seen == 2.0


def test_distinct_topics_get_distinct_events():
    engine = EventEngine()
    e1 = engine.add_document(0, V1, timestamp=0.0)
    e2 = engine.add_document(1, V2, timestamp=1.0)
    assert e1 != e2


def test_exemplars_keep_nearest_k():
    engine = EventEngine(threshold=2.0, n_exemplars=2)
    engine.add_document(0, V1, timestamp=0.0)
    engine.add_document(1, V1, timestamp=1.0)
    engine.add_document(2, np.array([1.0, 0.4, 0.0, 0.0]), timestamp=2.0)
    engine.add_document(3, np.array([1.0, -0.4, 0.0, 0.0]), timestamp=3.0)
    ev = engine.get_event(engine.add_document(4, V1, timestamp=4.0))
    assert ev.exemplar_ids == [0, 1]


def test_sweep_archives_cooled_events():
    engine = EventEngine(cooldown_seconds=100.0)
    eid = engine.add_document(0, V1, timestamp=0.0)
    engine.sweep(now=50.0)
    assert engine.get_event(eid).status is EventStatus.EMERGING
    engine.sweep(now=200.0)
    assert engine.get_event(eid).status is EventStatus.ARCHIVED


def test_close_events_merge_with_alias_routing():
    # threshold 小 → V1 与 V1_NEAR 分属不同条目；merge_distance 大 → 被合并
    engine = EventEngine(threshold=0.08, merge_distance=0.2)
    a = engine.add_document(0, V1, timestamp=0.0)
    b = engine.add_document(1, V1_NEAR, timestamp=1.0)
    assert a != b
    engine.sweep(now=2.0)
    ev_a, ev_b = engine.get_event(a), engine.get_event(b)
    survivor, merged = (a, b) if ev_b.status is EventStatus.MERGED else (b, a)
    assert engine.get_event(merged).merged_into == survivor
    # 合并后新文档路由到存续事件
    routed = engine.add_document(2, V1_NEAR, timestamp=3.0)
    assert routed == survivor
    assert engine.get_event(survivor).size == 3


def test_list_events_sorted_by_first_seen():
    engine = EventEngine()
    engine.add_document(0, V1, timestamp=10.0)
    engine.add_document(1, V2, timestamp=5.0)
    first_seens = [ev.first_seen for ev in engine.list_events()]
    assert first_seens == sorted(first_seens)


def test_merge_does_not_double_count():
    """同一次 sweep 内已合并的事件不得再次参与合并。

    危害不是"存续事件少记一条"（该数据下存续事件计数恰好仍正确），
    而是**别名被改写**（alias[2] 从 0 变成已合并的 1）与存根规模虚增；
    在其它数据上实测还会出现真实的计数丢失。因此直接钉住"别名深度恒为 1"。
    """
    engine = EventEngine(threshold=0.005, merge_distance=0.5)
    for i in range(3):
        engine.add_document(i, np.array([1.0, 0.02 * i, 0.0, 0.0]), timestamp=float(i))
    # 阈值极小 → 三条各自成条目；merge_distance 大 → 三者质心两两可合并
    assert len(engine.list_events()) == 3
    engine.sweep(now=10.0)
    alive = [ev for ev in engine.list_events()
             if ev.status is not EventStatus.MERGED]
    assert len(alive) == 1
    assert alive[0].size == 3
    # 关键断言：本轮内不得出现"合并到已合并事件"的链
    for target in engine._alias.values():
        assert engine.get_event(target).status is not EventStatus.MERGED


def test_archived_event_revives_on_new_document():
    """归档事件再次收到文档时必须回燃。

    归档事件仍持有自己的树条目，后续文档会命中它；若不复活，
    这些文档就被静默计入一个在 ACTIVE 列表里看不见的事件。
    """
    engine = EventEngine(cooldown_seconds=100.0, burst_min_size=2)
    eid = engine.add_document(0, V1, timestamp=0.0)
    engine.add_document(1, V1, timestamp=1.0)          # size 2 → ACTIVE
    engine.sweep(now=1000.0)                           # 冷却归档
    assert engine.get_event(eid).status is EventStatus.ARCHIVED
    engine.add_document(2, V1, timestamp=1001.0)
    assert engine.get_event(eid).status is EventStatus.ACTIVE
    assert engine.get_event(eid).last_seen == 1001.0


def test_alias_stays_flat_across_sweeps():
    """跨轮合并也不得形成别名链：merged_into 必须直接指向存续者本体。

    关键几何：第 2 轮造出一个**比上一轮存续者更大**的事件，
    于是上一轮的存续者反过来被吞并——只改 alias[b] 的实现会留下
    "旧别名指向已合并存根"的 2 跳链，此用例专门钉住它。
    """
    engine = EventEngine(threshold=0.005, merge_distance=0.06)
    engine.add_document(0, np.array([1.0, 0.0, 0.0, 0.0]), timestamp=0.0)
    engine.add_document(1, np.array([1.0, 0.02, 0.0, 0.0]), timestamp=1.0)
    engine.sweep(now=1.0)                       # e1 并入 e0（e0 存续）
    assert engine._alias == {1: 0}
    for i, y in enumerate((0.06, 0.062, 0.064)):
        engine.add_document(2 + i, np.array([1.0, y, 0.0, 0.0]), timestamp=2.0 + i)
    engine.sweep(now=5.0)                       # 规模更大的新事件吞并 e0
    assert engine._alias[0] != 0                # e0 确实被吞并了
    for eid, target in engine._alias.items():
        assert engine.get_event(target).status is not EventStatus.MERGED
        assert engine.get_event(eid).merged_into == target


def test_non_finite_timestamp_rejected():
    """NaN 时间戳会让事件永远无法归档（now - nan > cooldown 恒为 False）。"""
    engine = EventEngine()
    with pytest.raises(ValueError):
        engine.add_document(0, V1, timestamp=float("nan"))
    with pytest.raises(ValueError):
        engine.add_document(0, V1, timestamp=float("inf"))


def test_list_events_excludes_merged_by_default():
    """默认不返回已合并存根：其 size 是历史值，一并统计会让总数虚高。"""
    engine = EventEngine(threshold=0.08, merge_distance=0.2)
    engine.add_document(0, V1, timestamp=0.0)
    engine.add_document(1, V1_NEAR, timestamp=1.0)
    engine.sweep(now=2.0)
    assert len(engine.list_events()) == 1
    assert len(engine.list_events(include_merged=True)) == 2
    assert len(engine.list_events(status=EventStatus.MERGED)) == 1


def test_event_centroid_is_weighted_over_entries():
    """质心 = 条目质心按条目规模加权，命中后重算（不退回"最新条目质心"）。"""
    engine = EventEngine(threshold=0.02)
    engine.add_document(0, np.array([1.0, 0.0, 0.0, 0.0]), timestamp=0.0)
    engine.add_document(1, np.array([1.0, 0.01, 0.0, 0.0]), timestamp=1.0)
    eid = engine.add_document(2, np.array([0.0, 1.0, 0.0, 0.0]), timestamp=2.0)
    assert len(engine.list_events()) == 2
    ev = engine.get_event(eid)
    entries = list(ev._entries)
    assert len(entries) == 1                      # 第二个事件只有自己的条目
    expected = entries[0].centroid
    assert np.allclose(ev.centroid, expected)


def test_revival_below_burst_size_stays_emerging():
    """回燃时若累计规模仍未达 burst_min_size，应停在 EMERGING。"""
    engine = EventEngine(cooldown_seconds=100.0, burst_min_size=5)
    eid = engine.add_document(0, V1, timestamp=0.0)
    engine.sweep(now=1000.0)
    assert engine.get_event(eid).status is EventStatus.ARCHIVED
    engine.add_document(1, V1, timestamp=1001.0)
    assert engine.get_event(eid).status is EventStatus.EMERGING


def test_centroid_recomputed_over_multiple_entries():
    """多条目事件的质心必须是按条目规模加权的平均，而不是"最新命中条目的质心"。

    构造：先合并出双条目事件，再命中其中**较小**的那个条目。
    若退回"最新命中条目质心"，结果会是 0.0005；加权平均是 0.017。
    """
    engine = EventEngine(threshold=0.02, merge_distance=0.5)
    engine.add_document(0, np.array([1.0, 0.0, 0.0, 0.0]), timestamp=0.0)
    engine.add_document(1, np.array([1.0, 0.05, 0.0, 0.0]), timestamp=1.0)
    engine.sweep(now=1.0)
    eid = engine.list_events()[0].event_id
    ev = engine.get_event(eid)
    assert len(ev._entries) == 2
    engine.add_document(2, np.array([1.0, 0.001, 0.0, 0.0]), timestamp=2.0)
    assert np.allclose(ev.centroid, [1.0, 0.017, 0.0, 0.0])


def test_merge_cap_skips_and_counts():
    """超过候选上限时本轮跳过合并并计数（宁可退化，不可阻塞）。"""
    engine = EventEngine(threshold=0.005, merge_distance=0.5,
                         merge_max_candidates=3)
    for i in range(4):
        engine.add_document(i, np.array([1.0, 0.02 * i, 0.0, 0.0]), timestamp=float(i))
    assert len(engine.list_events()) == 4
    engine.sweep(now=10.0)                 # 窗口内 4 个 > 上限 3 → 跳过
    assert engine.skipped_merges == 1
    assert engine._alias == {}
    assert len(engine.list_events()) == 4


def test_sweep_rejects_non_finite_now():
    """now 为 NaN 时既不归档也不合并，属于静默失效，必须报错。"""
    engine = EventEngine()
    engine.add_document(0, V1, timestamp=0.0)
    with pytest.raises(ValueError):
        engine.sweep(now=float("nan"))


def test_invalid_engine_params_rejected():
    with pytest.raises(ValueError):
        EventEngine(merge_distance=-0.1)
    with pytest.raises(ValueError):
        EventEngine(merge_max_candidates=0)
    with pytest.raises(ValueError):
        EventEngine(n_exemplars=0)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_engine.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'sentidb.events.engine'`

- [ ] **Step 3: 实现 src/sentidb/events/engine.py**

```python
"""EventEngine：在 CFTree 之上维护事件语义。

生命周期：EMERGING(新生) → ACTIVE(持续) → ARCHIVED(消亡)；MERGED(并入他事件)。
合并是引擎层逻辑合并（别名映射），不做树内条目外科手术：
被合并条目的后续命中会路由到存续事件。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from sentidb.events.cftree import CFTree


class EventStatus(str, Enum):
    EMERGING = "emerging"
    ACTIVE = "active"
    MERGED = "merged"
    ARCHIVED = "archived"


@dataclass(eq=False)
class Event:
    event_id: int
    status: EventStatus
    first_seen: float
    last_seen: float
    size: int
    centroid: np.ndarray
    merged_into: int | None = None
    _exemplars: list[tuple[float, int]] = field(default_factory=list, repr=False)
    _entries: list = field(default_factory=list, repr=False)   # 归属本事件的树条目

    @property
    def exemplar_ids(self) -> list[int]:
        """代表文档 id，按**入库时**到质心的距离升序。

        合并后质心会平移，旧距离不再精确（近似）——仅用于取代表文本，不参与判定。
        """
        return [doc_id for _, doc_id in sorted(self._exemplars, key=lambda t: t[0])]


class EventEngine:
    """事件语义层：注册表 + 别名映射 + 生命周期。

    质心契约：事件质心 = 其全部树条目质心的**按条目规模加权平均**（精确，非近似），
    随每次命中与合并重算；条目状态由 CFTree 持有，引擎只保存条目引用。

    回燃语义：ARCHIVED 事件再次被命中即复活；因 size 是累计值，
    已达 burst_min_size 的事件复活后直接回到 ACTIVE（这是刻意的语义：
    话题既然重新被讨论，就已经不是"新生"）。
    """

    def __init__(self, threshold: float = 0.5, branching_factor: int = 8,
                 max_leaf_entries: int = 16, burst_min_size: int = 5,
                 cooldown_seconds: float = 86400.0, merge_distance: float = 0.25,
                 merge_window_seconds: float | None = None,
                 merge_max_candidates: int = 500,
                 n_exemplars: int = 5) -> None:
        self.tree = CFTree(threshold, branching_factor, max_leaf_entries)
        if not np.isfinite(merge_distance) or merge_distance < 0:
            raise ValueError("merge_distance 必须为非负的有限值")
        if merge_window_seconds is not None and (
                not np.isfinite(merge_window_seconds) or merge_window_seconds < 0):
            raise ValueError("merge_window_seconds 必须为非负的有限值")
        if not isinstance(merge_max_candidates, int) or merge_max_candidates < 1:
            raise ValueError("merge_max_candidates 必须为 ≥1 的整数")
        if not np.isfinite(cooldown_seconds) or cooldown_seconds < 0:
            raise ValueError("cooldown_seconds 必须为非负的有限值")
        if burst_min_size < 1 or n_exemplars < 1:
            raise ValueError("burst_min_size 与 n_exemplars 至少为 1")
        self.burst_min_size = burst_min_size
        self.cooldown_seconds = float(cooldown_seconds)
        self.merge_distance = float(merge_distance)
        # 合并候选只取"近期仍活跃"的事件（舆情事件天然时间局部），
        # 否则两两扫描是 O(E²)：实测 1 万事件约 200 秒、5 万事件约 83 分钟。
        self.merge_window_seconds = float(
            cooldown_seconds if merge_window_seconds is None else merge_window_seconds
        )
        # 窗口内候选仍超过上限时，本轮跳过合并并计数：宁可退化，不可阻塞。
        # 500 对应约 12.5 万次配对（实测 ~0.3 秒）；调到 2000 则单次可达 5.2 秒。
        self.merge_max_candidates = merge_max_candidates
        self.skipped_merges = 0
        self.n_exemplars = n_exemplars
        self._events: dict[int, Event] = {}
        self._alias: dict[int, int] = {}
        # 反向索引：event_id → 已并入它的那些事件 id。用于在"存续者又被吞并"时
        # 一次性改写全部旧别名，避免出现多跳链（否则实测 2.9% 的别名需 2 跳）
        self._dependents: dict[int, list[int]] = {}

    def add_document(self, doc_id: int, vector: np.ndarray, timestamp: float) -> int:
        """写入一条文档向量，返回其归属的（存续）事件 id。"""
        ts = float(timestamp)
        if not np.isfinite(ts):
            raise ValueError("timestamp 必须是有限值")
        entry, _created = self.tree.insert(vector, ts)
        event_id = self._canonical(entry.event_id)
        ev = self._events.get(event_id)
        if ev is None:
            ev = Event(event_id=event_id, status=EventStatus.EMERGING,
                       first_seen=ts, last_seen=ts,
                       size=0, centroid=entry.centroid)
            self._events[event_id] = ev
        if not any(e is entry for e in ev._entries):
            ev._entries.append(entry)
        ev.size += 1
        ev.first_seen = min(ev.first_seen, ts)
        ev.last_seen = max(ev.last_seen, ts)
        ev.centroid = _weighted_centroid(ev._entries)
        self._update_exemplars(ev, doc_id, vector)
        if ev.status is EventStatus.ARCHIVED:
            # 事件回燃：冷却归档后又有文档命中，说明话题重新活跃。
            # 若不复活，新文档会被静默计入一个"看不见"的归档事件。
            ev.status = EventStatus.EMERGING
        if ev.status is EventStatus.EMERGING and ev.size >= self.burst_min_size:
            ev.status = EventStatus.ACTIVE
        return event_id

    def sweep(self, now: float) -> None:
        """周期任务：归档冷却事件 + 合并质心过近的事件对。

        必须由调用方驱动（Task 9 的 replay 每隔 sweep_every 条、Task 10 的脚本收尾各调一次）。
        """
        now = float(now)
        if not np.isfinite(now):
            raise ValueError("now 必须是有限值")
        for ev in self._events.values():
            if ev.status in (EventStatus.EMERGING, EventStatus.ACTIVE):
                if now - ev.last_seen > self.cooldown_seconds:
                    ev.status = EventStatus.ARCHIVED
        self._merge_close_events(now)

    def get_event(self, event_id: int) -> Event:
        """按键取事件本体，**不做别名解析**。

        这样才看得到"已并入他者"的事件及其 merged_into（测试与报告都需要）；
        要拿存续事件请用 add_document 的返回值，或沿 merged_into 走到头
        （_merge 已保证 merged_into 直接指向存续者，链深恒为 1）。
        """
        return self._events[event_id]

    def list_events(self, status: EventStatus | None = None,
                    include_merged: bool = False) -> list[Event]:
        """列出事件，按 first_seen 升序。

        默认**不含**已并入他者的事件：其 size 是并入前的历史值，
        一并统计会让总数虚高（3 条文档可求和成 5）。需要合并历史时传
        include_merged=True，或显式 status=EventStatus.MERGED。
        """
        if status is not None:
            status = EventStatus(status)      # 允许传等值字符串
        if status is EventStatus.MERGED:
            include_merged = True
        events = [ev for ev in self._events.values()
                  if (status is None or ev.status is status)
                  and (include_merged or ev.status is not EventStatus.MERGED)]
        return sorted(events, key=lambda ev: ev.first_seen)

    # ---- 内部 ----

    def _canonical(self, event_id: int) -> int:
        while event_id in self._alias:
            event_id = self._alias[event_id]
        return event_id

    def canonical_event(self, event_id: int) -> int:
        """公开接口：把可能已被合并的事件 id 解析到当前存续事件 id。

        报表/前端按事件聚合文档时必须先过这一层，否则会与 list_events 的数量对不上：
        event_of 记录的是入库时的 id，合并后它可能指向已并入他者的存根。
        """
        return self._canonical(event_id)

    def _update_exemplars(self, ev: Event, doc_id: int, vector: np.ndarray) -> None:
        v = np.asarray(vector, dtype=np.float64).ravel()
        d = float(((ev.centroid - v) ** 2).sum())
        ev._exemplars.append((d, doc_id))
        ev._exemplars.sort(key=lambda t: t[0])
        del ev._exemplars[self.n_exemplars:]

    def _merge_close_events(self, now: float) -> None:
        """合并质心过近的**同时活跃**事件对。

        真正决定候选规模的是数据的时间局部性：默认时间窗等于冷却窗口，而归档已保证
        存活事件都在窗内，所以在交付的样例配置下即使 10 万条数据窗口内也只有约 14 个事件，
        上限（500）从不触发。上限只在时间窗被显式放宽时生效，此时每轮最坏约 12.5 万次配对（≈0.3 秒）。
        超过上限时本轮跳过合并并计数（归档照常）——宁可退化，不可阻塞。

        已归档事件不参与合并（归档即历史，不再改写）。
        """
        window = [ev for ev in self._events.values()
                  if ev.status in (EventStatus.EMERGING, EventStatus.ACTIVE)
                  and now - ev.last_seen <= self.merge_window_seconds]
        if len(window) > self.merge_max_candidates:
            self.skipped_merges += 1
            return
        limit = self.merge_distance ** 2
        for i in range(len(window)):
            for j in range(i + 1, len(window)):
                a, b = window[i], window[j]
                # 本轮内已被并入他者的事件不得再次参与合并：
                # 否则会重复累计规模，并改写别名使存续事件丢失文档计数
                if a.status is EventStatus.MERGED or b.status is EventStatus.MERGED:
                    continue
                diff = a.centroid - b.centroid
                if float(diff @ diff) < limit:
                    self._merge(a, b)

    def _merge(self, a: Event, b: Event) -> None:
        """把 b 并入 a（若 b 更大则交换操作数；最终规模大者存续，并列则早生者存续）。"""
        if (b.size, -b.first_seen) > (a.size, -a.first_seen):
            a, b = b, a
        survivor_id = self._canonical(a.event_id)
        assert survivor_id == a.event_id, "存续者本身不得是已合并事件"
        b.status = EventStatus.MERGED
        # 别名直接指向存续者本体：跨轮合并也不会形成别名链。
        # 必须同时改写"原本指向 b 的旧别名"——否则上一轮的存续者被吞并后，
        # 那些旧别名会指向已合并的 b，形成 2 跳链（实测占 2.9%）。
        for old_id in self._dependents.pop(b.event_id, []):
            self._alias[old_id] = survivor_id
            self._events[old_id].merged_into = survivor_id
            self._dependents.setdefault(survivor_id, []).append(old_id)
        self._dependents.setdefault(survivor_id, []).append(b.event_id)
        b.merged_into = survivor_id
        self._alias[b.event_id] = survivor_id
        for entry in b._entries:
            if not any(e is entry for e in a._entries):
                a._entries.append(entry)
        a.size += b.size
        a.first_seen = min(a.first_seen, b.first_seen)
        a.last_seen = max(a.last_seen, b.last_seen)
        a.centroid = _weighted_centroid(a._entries)
        a._exemplars = sorted(a._exemplars + b._exemplars,
                              key=lambda t: t[0])[: self.n_exemplars]


def _weighted_centroid(entries: list) -> np.ndarray:
    """事件质心 = 其全部条目质心按条目规模 n 的加权平均（精确，非近似）。"""
    total = sum(e.n for e in entries)
    acc = np.zeros(entries[0].centroid.shape, dtype=np.float64)
    for e in entries:
        acc += e.centroid * e.n
    return acc / total
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_engine.py -v`
Expected: 17 passed（全量此时为 54 passed, 1 skipped）

- [ ] **Step 5: Commit**

```bash
git add src/sentidb/events/engine.py tests/test_engine.py
git commit -m "feat(events): EventEngine 事件生命周期（新生/持续/合并别名/消亡归档）"
```

---

## Task 8: 合成二维演示（用眼睛验证 CF-Tree）

**Files:**
- Create: `scripts/demo_2d_events.py`

- [ ] **Step 1: 写脚本 scripts/demo_2d_events.py**

```python
"""合成二维事件演示：三个高斯团在不同时间"爆发"，观察事件树检出结果。

运行：python scripts/demo_2d_events.py
产出：控制台事件列表 + assets/demo_2d_events.png
需要：pip install matplotlib
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from sentidb.events.engine import EventEngine


def main() -> None:
    rng = np.random.default_rng(42)
    blobs = [
        {"center": np.array([1.0, 0.0]), "start": 0.0, "n": 120},
        {"center": np.array([0.0, 1.0]), "start": 50.0, "n": 100},
        {"center": np.array([-1.0, -1.0]), "start": 100.0, "n": 80},
    ]
    stream = []
    for blob in blobs:
        for _ in range(blob["n"]):
            ts = blob["start"] + rng.uniform(0, 40)
            point = blob["center"] + rng.normal(0, 0.08, size=2)
            stream.append((ts, point))
    stream.sort(key=lambda t: t[0])

    engine = EventEngine(threshold=0.35, burst_min_size=5,
                         cooldown_seconds=1e12, n_exemplars=3)
    event_of_point = [engine.add_document(i, point, ts)
                      for i, (ts, point) in enumerate(stream)]

    events = engine.list_events()
    print(f"检出事件数: {len(events)}（期望 3 个主事件）")
    for ev in events:
        print(f"  事件{ev.event_id}: 状态={ev.status.value} 规模={ev.size} "
              f"时间跨度=[{ev.first_seen:.0f}, {ev.last_seen:.0f}]")

    points = np.array([p for _, p in stream])
    Path("assets").mkdir(exist_ok=True)
    plt.figure(figsize=(8, 8))
    plt.scatter(points[:, 0], points[:, 1], c=event_of_point, cmap="tab10", s=8)
    plt.title("SentiDB CF-Tree 2D demo")
    plt.savefig("assets/demo_2d_events.png", dpi=120)
    print("图已保存到 assets/demo_2d_events.png")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: 运行并人工验收**

Run: `python scripts/demo_2d_events.py`
Expected（实测值）: 控制台打印 **3 个 active 事件，规模 123 / 97 / 80**，时间跨度分别约 [1,51] / [51,90] / [101,139]；
`assets/demo_2d_events.png`（960×960）中三个颜色各异的团。
**验收标准**：三个团可分辨、颜色各自一致（纯度：簇 1、3 为 100%，簇 2 像素级 97.9% / 点级 97/100——
有 **3 个点**被相邻大簇按 RMS 稀释效应吸收，见 spec §10 第 17 条，这是已知局限而非脚本缺陷）。
若整体碎裂或仅检出 1~2 个事件才需要调 `threshold`；**不要**为了消除这 3 个点去改引擎代码。

- [ ] **Step 3: Commit**

```bash
git add scripts/demo_2d_events.py
git commit -m "feat(demo): 合成二维事件可视化验证脚本"
```

---

## Task 9: OpinionPipeline（向量化 × 事件引擎合体）

**Files:**
- Create: `src/sentidb/pipeline.py`
- Create: `tests/conftest.py`（测试用桩 Embedding）
- Test: `tests/test_pipeline.py`

- [ ] **Step 1: 写测试桩 tests/conftest.py**

```python
import numpy as np
import pytest


class KeywordEmbedding:
    """测试用桩 Embedding：按关键词映射到正交方向，dim=8。确定性、可预测。"""

    KEYWORDS = ("地震", "演唱会", "油价", "球赛", "台风", "股市", "考试", "招聘")

    def __init__(self) -> None:
        self.dim = len(self.KEYWORDS)

    def embed(self, texts: list[str]) -> np.ndarray:
        vecs = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            hits = [k for k, kw in enumerate(self.KEYWORDS) if kw in text]
            if hits:
                for k in hits:
                    vecs[i, k] = 1.0 / len(hits)
            else:
                vecs[i, :] = 1.0 / self.dim
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        return vecs / norms


@pytest.fixture
def keyword_embedding() -> KeywordEmbedding:
    return KeywordEmbedding()
```

- [ ] **Step 2: 写失败测试 tests/test_pipeline.py**

```python
import time

import numpy as np
import pytest

from sentidb.events.engine import EventEngine, EventStatus
from sentidb.pipeline import OpinionPipeline


def test_same_topic_shares_event(keyword_embedding):
    pipe = OpinionPipeline(keyword_embedding)
    e1 = pipe.add("某地发生5级地震", "微博", 100.0)
    e2 = pipe.add("地震造成轻微损失", "新闻", 200.0)
    assert e1 == e2
    assert pipe.event_of(0) == e1


def test_distinct_topics_split_events(keyword_embedding):
    pipe = OpinionPipeline(keyword_embedding)
    e1 = pipe.add("某地发生5级地震", "微博", 100.0)
    e2 = pipe.add("明星演唱会门票开售", "微博", 200.0)
    assert e1 != e2


def test_replay_sorts_by_timestamp(keyword_embedding):
    pipe = OpinionPipeline(keyword_embedding)
    docs = [
        {"text": "地震后续报道", "source": "新闻", "timestamp": 300.0},
        {"text": "演唱会门票开售", "source": "微博", "timestamp": 100.0},
        {"text": "油价上调", "source": "新闻", "timestamp": 200.0},
    ]
    pipe.replay(docs)
    first_seens = [ev.first_seen for ev in pipe.events()]
    assert first_seens == sorted(first_seens)
    assert first_seens[0] == 100.0


def test_replay_respects_rate(keyword_embedding):
    pipe = OpinionPipeline(keyword_embedding)
    docs = [{"text": f"地震快讯{i}", "source": "微博", "timestamp": float(i)}
            for i in range(20)]
    start = time.perf_counter()
    pipe.replay(docs, rate=50.0)     # 50 条/秒 → 20 条至少约 0.4 秒
    elapsed = time.perf_counter() - start
    assert elapsed >= 0.32           # 0.8 倍下限，留调度裕量


def test_event_detail_resolves_exemplar_texts(keyword_embedding):
    pipe = OpinionPipeline(keyword_embedding)
    pipe.add("某地发生5级地震", "微博", 100.0)
    pipe.add("地震造成轻微损失", "新闻", 200.0)
    detail = pipe.event_detail(0)
    assert detail["event_id"] == 0
    assert detail["size"] == 2
    assert detail["status"] == EventStatus.EMERGING.value
    assert "某地发生5级地震" in detail["exemplar_texts"]


def test_empty_text_rejected(keyword_embedding):
    pipe = OpinionPipeline(keyword_embedding)
    with pytest.raises(ValueError):
        pipe.add("   ", "微博", 1.0)


def test_add_rejects_blank_before_embedding(keyword_embedding):
    """空文本必须在调用模型之前拒绝（两个 Embedding 对退化输入行为不一致）。"""
    calls: list[list[str]] = []

    class Counting:
        dim = keyword_embedding.dim

        def embed(self, texts):
            calls.append(list(texts))
            return keyword_embedding.embed(texts)

    pipe = OpinionPipeline(Counting())
    with pytest.raises(ValueError):
        pipe.add("   ", "微博", 1.0)
    assert calls == []          # 模型一次都没被调用


def test_canonical_event_resolves_merged_ids():
    """合并后 event_of 的旧 id 必须能解析到存续事件（否则统计数量会对不上）。"""

    class PairEmbedding:
        dim = 4

        def embed(self, texts):
            out = np.zeros((len(texts), 4), dtype=np.float32)
            for i, t in enumerate(texts):
                out[i, 0] = 1.0
                out[i, 1] = 0.05 if "乙" in t else 0.0
            norms = np.linalg.norm(out, axis=1, keepdims=True)
            return out / norms

    engine = EventEngine(threshold=0.005, merge_distance=0.2)
    pipe = OpinionPipeline(PairEmbedding(), engine)
    a = pipe.add("甲事件报道", "微博", 0.0)
    b = pipe.add("乙事件报道", "微博", 1.0)
    assert a != b
    pipe.sweep(now=2.0)
    assert pipe.canonical_event(b) == pipe.canonical_event(a)
    assert pipe.canonical_event(a) == a          # 存续者解析到自身
```

- [ ] **Step 3: 跑测试确认失败**

Run: `python -m pytest tests/test_pipeline.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'sentidb.pipeline'`

- [ ] **Step 4: 实现 src/sentidb/pipeline.py**

```python
"""OpinionPipeline：舆情文本 → Embedding → 事件树的端到端流水线。

写入接口与数据来源无关（spec 9.2）：add 逐条写入；replay 按时间戳排序回放，
支持可调速的"模拟实时模式"。文档记录为 dict：{"text", "source", "timestamp", "metadata"}。
"""

from __future__ import annotations

import time
from typing import Any, Iterable

import numpy as np

from sentidb.embedding.base import EmbeddingModel
from sentidb.events.engine import EventEngine

DocRecord = dict[str, Any]


class OpinionPipeline:
    BATCH_SIZE = 32   # 批量向量化的批大小：摊薄模型调用的固定开销

    def __init__(self, embedding: EmbeddingModel,
                 engine: EventEngine | None = None) -> None:
        self.embedding = embedding
        self.engine = engine or EventEngine()
        self._docs: list[DocRecord] = []
        self._doc_event: list[int] = []

    def add(self, text: str, source: str, timestamp: float,
            metadata: dict | None = None) -> int:
        """写入一条舆情文本，返回其归属事件 id。"""
        if not text.strip():
            raise ValueError("text 不能为空或纯空白")   # 先拒绝，绝不把空文本喂给模型
        return self._insert(text, self.embedding.embed([text])[0],
                            source, timestamp, metadata)

    def replay(self, docs: Iterable[DocRecord], rate: float | None = None,
               sweep_every: int | None = None) -> list[int]:
        """按时间戳升序回放；rate=每秒条数，None 表示全速。

        逐批向量化（BATCH_SIZE 条/批）：对 Transformer Embedding 而言，
        批量推理能摊薄 tokenizer/前向传播的固定开销，是 5万~50万条规模下的关键优化。

        **必须驱动 sweep**：否则事件永远不会合并/归档（生命周期形同虚设）。
        每 sweep_every 条（None 取 BATCH_SIZE * 8）以当前批的最大时间戳为 now 调一次，
        时间戳单调递增故 now 也单调；收尾再补一次（sweep_every <= 0 表示完全关闭，
        此时中途与收尾都不调 sweep）。
        """
        items = sorted(docs, key=lambda d: d["timestamp"])
        if sweep_every is None:
            sweep_every = self.BATCH_SIZE * 8
        ids: list[int] = []
        processed = 0
        next_sweep = sweep_every
        start = time.perf_counter()
        for batch_start in range(0, len(items), self.BATCH_SIZE):
            batch = items[batch_start:batch_start + self.BATCH_SIZE]
            blank = [i for i, d in enumerate(batch) if not str(d["text"]).strip()]
            if blank:
                raise ValueError(
                    f"第 {batch_start + blank[0]} 条文档 text 为空或纯空白"
                )
            vectors = self.embedding.embed([d["text"] for d in batch])
            for offset, d in enumerate(batch):
                i = batch_start + offset
                ids.append(self._insert(d["text"], vectors[offset], d["source"],
                                        d["timestamp"], d.get("metadata")))
                if rate is not None and rate > 0:
                    target = (i + 1) / rate
                    elapsed = time.perf_counter() - start
                    if target > elapsed:
                        time.sleep(target - elapsed)
            processed += len(batch)
            if sweep_every > 0 and processed >= next_sweep:
                self.sweep(now=max(float(d["timestamp"]) for d in batch))
                next_sweep += sweep_every
        if items and sweep_every > 0:
            self.sweep(now=max(float(d["timestamp"]) for d in items))   # 收尾补一次
        return ids

    def sweep(self, now: float) -> None:
        """驱动事件引擎的周期任务（归档 + 合并）。"""
        self.engine.sweep(now)

    def _insert(self, text: str, vector: np.ndarray, source: str,
                timestamp: float, metadata: dict | None) -> int:
        """底层写入：空文本显式拒绝，避免零向量在原点生成假事件。"""
        if not text.strip():
            raise ValueError("text 不能为空或纯空白")
        doc: DocRecord = {"text": text, "source": source,
                          "timestamp": float(timestamp),
                          "metadata": metadata or {}}
        event_id = self.engine.add_document(len(self._docs), vector, doc["timestamp"])
        self._docs.append(doc)
        self._doc_event.append(event_id)
        return event_id

    def event_of(self, doc_id: int) -> int:
        """该文档**入库时**归属的事件 id。

        注意：事件被合并后这个 id 可能已失效（指向已并入他者的存根）。
        要做"按事件聚合文档"的统计或展示，必须先经 canonical_event 解析。
        """
        return self._doc_event[doc_id]

    def canonical_event(self, event_id: int) -> int:
        """把可能已被合并的事件 id 解析到当前存续事件 id。"""
        return self.engine.canonical_event(event_id)

    def events(self, status=None):
        return self.engine.list_events(status)

    def event_detail(self, event_id: int) -> DocRecord:
        ev = self.engine.get_event(event_id)
        return {
            "event_id": ev.event_id,
            "status": ev.status.value,
            "size": ev.size,
            "first_seen": ev.first_seen,
            "last_seen": ev.last_seen,
            "exemplar_texts": [self._docs[i]["text"] for i in ev.exemplar_ids],
        }
```

- [ ] **Step 5: 跑测试确认通过**

Run: `python -m pytest tests/test_pipeline.py -v`
Expected: 8 passed（全量此时为 63 passed, 1 skipped）

- [ ] **Step 6: Commit**

```bash
git add src/sentidb/pipeline.py tests/conftest.py tests/test_pipeline.py
git commit -m "feat(pipeline): 文本→向量→事件树合体 + 时间戳回放（可调速模拟实时）"
```

---

## Task 10: 合成舆情数据 + 端到端冒烟

**Files:**
- Create: `scripts/prepare_sample_data.py`
- Create: `scripts/run_sample.py`

- [ ] **Step 1: 写数据生成脚本 scripts/prepare_sample_data.py**

```python
"""生成合成的中文舆情样例数据（离线、确定性），用于端到端冒烟。

运行：python scripts/prepare_sample_data.py
产出：data/sample.jsonl，每行 {"text", "source", "timestamp", "metadata"}
"""

import json
import random
from pathlib import Path

CITIES = ["临江市", "云州市", "北山县", "望海区", "峡口镇"]

TOPICS = [
    {
        "templates": ["{city}发生{m}级地震", "{city}地震致{n}人受伤，救援已展开",
                      "{city}震后余震{n}次，群众安置中"],
        "start_day": 0, "count": 800,
    },
    {
        "templates": ["{city}演唱会门票开售秒罄", "歌手在{city}开唱，现场观众{n}人",
                      "{city}演唱会周边酒店涨价{n}成"],
        "start_day": 2, "count": 500,
    },
    {
        "templates": ["油价今日上调，每升涨{n}毛", "{city}车主排队加油应对油价上调",
                      "油价年内第{n}次调整落地"],
        "start_day": 4, "count": 700,
    },
]

SOURCES = ["微博", "新闻", "论坛"]


def main() -> None:
    random.seed(42)
    docs = []
    for topic in TOPICS:
        for _ in range(topic["count"]):
            text = random.choice(topic["templates"]).format(
                city=random.choice(CITIES), m=round(random.uniform(3, 6), 1),
                n=random.randint(2, 900))
            ts = (topic["start_day"] + random.random()) * 86400.0
            docs.append({"text": text, "source": random.choice(SOURCES),
                         "timestamp": ts, "metadata": {}})
    Path("data").mkdir(exist_ok=True)
    out = Path("data/sample.jsonl")
    with out.open("w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    print(f"已生成 {len(docs)} 条 → {out}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: 写冒烟脚本 scripts/run_sample.py**

```python
"""端到端冒烟：sample.jsonl → HashingEmbedding → 事件树，打印事件时间线。

运行：python scripts/prepare_sample_data.py && python scripts/run_sample.py
注：HashingEmbedding 语义较弱且存在哈希碰撞噪声底（dim 越大噪声越低），
此处取 dim=512 + threshold=0.95。若主题粘连或碎裂，优先调 dim，其次调 threshold。
"""

import json
from pathlib import Path

from sentidb.embedding.hashing import HashingEmbedding
from sentidb.events.engine import EventEngine
from sentidb.pipeline import OpinionPipeline


def main() -> None:
    docs = [json.loads(line)
            for line in Path("data/sample.jsonl").open(encoding="utf-8")]
    pipe = OpinionPipeline(
        HashingEmbedding(dim=512),
        EventEngine(threshold=0.95, burst_min_size=20, cooldown_seconds=86400.0),
    )
    pipe.replay(docs)
    if pipe.engine.skipped_merges:
        print(f"提示：有 {pipe.engine.skipped_merges} 轮合并因候选超上限被跳过"
              f"（可调小 merge_window_seconds 或提高 merge_max_candidates）")
    for ev in pipe.events():
        if ev.size < 50:
            continue
        print(f"事件{ev.event_id} [{ev.status.value}] 规模={ev.size} "
              f"跨度=第{ev.first_seen // 86400:.0f}天~第{ev.last_seen // 86400:.0f}天")
        for text in pipe.event_detail(ev.event_id)["exemplar_texts"][:2]:
            print(f"    样例: {text}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 3: 运行并人工验收**

Run: `python scripts/prepare_sample_data.py` 然后 `python scripts/run_sample.py`
Expected: 数据文件 2000 条；冒烟输出**至少 3 个规模 ≥50 的事件**，且样例文本分别覆盖地震/演唱会/油价三个主题。**人工确认**；若主题粘连或碎裂，只调 `run_sample.py` 的 `dim`（首选）或 `threshold`，不改引擎代码。

- [ ] **Step 4: Commit**

```bash
git add scripts/prepare_sample_data.py scripts/run_sample.py
git commit -m "feat(demo): 合成舆情数据生成 + 端到端事件提取冒烟"
```

---

## Task 11: README 与 P1–P3 里程碑回顾

**Files:**
- Create: `README.md`

- [ ] **Step 1: 写 README.md**

````markdown
# SentiDB · 舆情事件分析向量数据库

数据库系统课程大作业。把流式舆情文本向量化后，用自研 CF-Tree 维护"分层事件空间"，
支持事件的新生 / 持续 / 合并 / 消亡全生命周期。

## 架构（P1–P3 核心引擎，纯内存）

```
文本 → embedding/（HashingEmbedding 离线开发 | BgeEmbedding 主力）
     → events/（CF/CFEntry 数值核 → CFTree 平衡聚类树 → EventEngine 生命周期）
     → pipeline.py（OpinionPipeline：时间戳回放、事件查询）
```

后续阶段（见 `docs/superpowers/specs/2026-09-22-sentidb-design.md`）：
P4 存储层与暴力检索、P5 IVF 索引与对比实验、P6 混合查询与 Web UI。

## 快速开始

```powershell
pip install -e ".[dev]"                      # 离线环境可用：pip install -e . --no-deps
python -m pytest -v                          # 全部单元测试（1 项需真实 BGE 权重，默认跳过）
python scripts/demo_2d_events.py             # 合成二维事件可视化（需 matplotlib）
python scripts/prepare_sample_data.py        # 生成 data/sample.jsonl（2000 条，确定性）
python scripts/run_sample.py                 # 端到端事件提取冒烟
```

想要更好的语义效果可安装真实模型：`pip install -e ".[embed]"`，
并把 `run_sample.py` 里的 `HashingEmbedding(dim=512)` 换成 `BgeEmbedding()`。

## 关键契约

- 所有 Embedding 输出 **L2 归一化**：单位向量下欧氏距离 ≡ 余弦相似度，CF-Tree 因而可用欧氏几何。
- `pipeline.event_of(doc_id)` 返回**入库时**的事件 id；事件合并后该 id 可能失效，
  按事件聚合统计前必须经 `pipeline.canonical_event(...)` 解析，否则数量会与 `events()` 对不上。
- 合并/归档由 `OpinionPipeline.replay` 每隔 `sweep_every` 条驱动 `engine.sweep`；不驱动则生命周期不会运行。

## 已知局限（详见 spec §10 第 10–17 条）

- 吸收阈值是 **RMS 直径**，会被簇规模稀释：大簇可能吞掉少量异簇点（二维演示中 100 点簇被吞 3 点）。
- 贪心下钻是近似最近邻，不保证全局最优（P4 检索侧需在报告中说明）。
- 离线 `HashingEmbedding` 语义弱且有哈希碰撞：2000 条三主题样例会被切成 14 个事件并偶有串味；
  换成 BGE 后同一流程会干净得多。

## 参考与致谢

设计参考了 pyclustering（BSD-3-Clause，CF-Tree 结构参照）、nanoVectorDB（从零向量库思路）、
twitter-incremental-clustering（GPL-3.0，仅借鉴流程与 AMI/ARI 评测指标）。
三者仅作思路参考，其代码位于工作区根目录对应文件夹，已被 .gitignore 排除，不属于本项目。
````

- [ ] **Step 2: 全量测试回归**

Run: `python -m pytest -v`
Expected: 全部通过，仅 1 项 skipped（需真实 BGE 权重的契约校验）。核对时以 `python -m pytest -v` 的实际输出为准，不要与计划里的数字硬比——加固轮会增减测试数。

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: README（架构、快速开始、P1-P6 路线）"
```

---

## 完成定义（P1–P3 出口标准）

1. `python -m pytest -v` 全部通过，仅 1 项 skipped（跳过项为需下载 BGE 权重的真实模型校验）
2. `python scripts/demo_2d_events.py` 肉眼验收三个事件团
3. `python scripts/run_sample.py` 输出 ≥3 个主题事件时间线
4. git 历史按任务逐个提交，可回溯

## 后续（不在本计划内，另行立项）

- P4 数据库主体：存储层 + 暴力检索 + 真实数据导入（含数据 API 核实）
- P5 索引：IVF-Flat + recall/延迟对比实验
- P6 收尾：混合查询 + Web UI + 报告
