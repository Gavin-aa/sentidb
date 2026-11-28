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
