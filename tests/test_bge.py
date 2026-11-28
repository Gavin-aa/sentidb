import importlib.util
import os
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from sentidb.embedding.base import embed_queries
from sentidb.embedding.bge import QUERY_INSTRUCTION, BgeEmbedding


def test_missing_dependency_gives_actionable_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(ImportError, match="pip install"):
        BgeEmbedding()


def _weights_are_cached(model_name: str = "BAAI/bge-small-zh-v1.5") -> bool:
    """真实权重是否已经在本机（决定"要不要跑真实模型测试"）。

    原先的判据是"装没装 sentence-transformers"，但**装了不等于有权重**：
    `pip install -e ".[embed]"` 之后包在、权重不在，测试就会去 huggingface.co
    下载，在没有外网/证书受限的机器上表现为 5 次重试后失败——README 里
    `python -m pytest` 那条命令因此在干净环境里是红的（实测 `1 failed, 500 passed`）。
    改成看缓存目录之后，这个测试只在"立刻跑得起来"的时候才跑。
    """
    if importlib.util.find_spec("sentence_transformers") is None:
        return False
    if os.environ.get("SENTIDB_TEST_BGE") == "1":
        return True                       # 显式要求：没有就去下（CI 联网时用）
    if os.environ.get("HF_HUB_OFFLINE") == "1":
        return False
    cache = Path(os.environ.get("HF_HOME") or (Path.home() / ".cache" / "huggingface"))
    return (cache / "hub" / f"models--{model_name.replace('/', '--')}").is_dir()


@pytest.mark.network
@pytest.mark.skipif(
    not _weights_are_cached(),
    reason="BGE 权重不在本机缓存里（设 SENTIDB_TEST_BGE=1 可强制下载后运行）",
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
            calls["texts"] = list(texts)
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


# ---- 非对称检索：查询侧加指令前缀，文档侧不加（spec §10 第 5 条）----
#
# 这条测试是"决策有没有落地"的唯一机器保证：前缀漏掉的表现是**检索照样返回结果、
# 只是名次变差**，不报错、不变形状，只有把"送进模型的字符串"抓下来才看得出来。


def _recording_bge(monkeypatch) -> dict:
    """装一个假的 sentence_transformers，记录每一次 encode 收到的原始文本。"""
    seen: dict = {"calls": []}
    fake = types.ModuleType("sentence_transformers")

    class _Stub:
        def __init__(self, model_name, device=None):
            pass

        def get_sentence_embedding_dimension(self):
            return 4

        def encode(self, texts, **kwargs):
            seen["calls"].append(list(texts))
            return np.ones((len(texts), 4), dtype=np.float32)

    fake.SentenceTransformer = _Stub
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake)
    return seen


def test_query_side_gets_the_instruction_prefix_and_documents_do_not(monkeypatch):
    seen = _recording_bge(monkeypatch)
    emb = BgeEmbedding()
    emb.embed(["一条文档"])
    emb.embed_query(["彩礼怎么谈"])
    assert seen["calls"][0] == ["一条文档"]                       # 文档侧：原样
    assert seen["calls"][1] == [QUERY_INSTRUCTION + "彩礼怎么谈"]  # 查询侧：带前缀


def test_query_instruction_can_be_disabled(monkeypatch):
    """换非 BGE 系模型时可关掉前缀；关掉之后查询侧与文档侧编码完全一致。"""
    seen = _recording_bge(monkeypatch)
    emb = BgeEmbedding(query_instruction=None)
    emb.embed_query(["彩礼"])
    assert seen["calls"][0] == ["彩礼"]


def test_embed_queries_falls_back_for_symmetric_models(monkeypatch):
    """只实现 `embed` 的模型（本项目所有测试桩都是）走回退路径，且回退到 embed 本身。

    回退是必要的：`EmbeddingModel` 只是 Protocol，运行时不做检查，
    而对称模型的查询侧本来就等于文档侧——回退不改变任何行为。
    """

    class Symmetric:
        dim = 3

        def __init__(self):
            self.calls = []

        def embed(self, texts):
            self.calls.append(list(texts))
            out = np.ones((len(texts), 3), dtype=np.float32)
            return out / np.linalg.norm(out, axis=1, keepdims=True)

    model = Symmetric()
    out = embed_queries(model, ["查一下"])
    assert model.calls == [["查一下"]]
    assert out.shape == (1, 3)
