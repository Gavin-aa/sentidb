import json
from pathlib import Path

import numpy as np
import pytest

from sentidb.optimizer import cost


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


@pytest.fixture
def ivf_worthy_small_segments(monkeypatch):
    """让**小库**在模型眼里"有一段会建 IVF"（评审 IVF 定价那一轮加的）。

    为什么需要它：`cost.estimate` 现在把 `n_index_segments == 0` 的 ivf 候选**塌到**
    brute 候选上——一段 IVF 都不建时执行器逐段做的就是暴力（`LocalIndex.search` 在没有
    IVF 时与 `brute_group` 同一个内核，I1），所以"按 P5 曲线报一个 0.226 的召回"是在
    报一个**不会发生**的近似（那条曲线只在真的建了 IVF 的段上量过）。于是那些
    **用 3 ~ 200 行的小库考 IVF 那一路报告**的用例（P5 网格上的中间召回档、`IVF：` 那行、
    召回目标翻选择、离网格 nprobe 的插值）必须显式声明"这个库里有一段会建 IVF"。

    做法是把这个**格子**直接给出来（`segments_worth_indexing` → 1），而不是去调门槛：
    这些库小到连一个 sealed 段都没有（默认封存阈值 256 大于库的行数
    ⇒ 唯一那段是 growing，而 growing 段按设计永不建索引），所以"把 `IVF_MIN_ROWS` 降到 2"
    在这几个现场**一点用都没有**——真要造出真 IVF 段得把库撑到 1024 行以上再封存，
    而那条路已经由 `tests/test_optimizer_segments.py` 的 10100 条真库钉着
    （`n_index_segments` 与执行器**真的**建出来的 IVF 段对拍）。

    **只动模型这一侧**：`explain` 根本不执行查询；那几条真的执行查询的用例断的是
    **计划与报告**，而两条后端在小库上给出的结果逐位相同（I1）。
    "没有段建 IVF 时 ivf 塌到 brute"这条**新**行为由
    `tests/test_db.py::test_a_library_without_any_ivf_segment_prices_ivf_as_brute` 直接钉住。
    """
    monkeypatch.setattr(cost, "segments_worth_indexing", lambda segments, nlist=256: 1)

# ---------------------------------------------------------------- 平台形状的响应体（夹具构造）
#
# **骨架取自真实录制**（`tests/fixtures/zhihu/`），只覆写取值。理由：上一轮审批测试全绿而真实
# 数据全失败，根因就是夹具是"键是列名"的合成 payload；把骨架钉在真实录制的字段集上，
# 用例改的只是值，形状永远是平台的形状。
#
# 断言里能看见的差别：`body_text=` 覆写的是平台字段 `content`（纯文本照样过 `html_to_text`），
# `created_at=` 覆写的是 `created_time`，`author_id=` 覆写的是嵌套 `author.id`。

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "zhihu"


def platform_object(name: str) -> dict:
    """一份真实录制对象的**深拷贝**（调用方随便改，不动磁盘上的夹具）。"""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _reject_unknown(builder: str, key: str) -> None:
    raise TypeError(f"{builder} 不支持 {key!r}：它只覆写平台字段，"
                    "要加字段先想清楚它落在哪一列（spec §5 的映射表）")


def answer_detail_object(**values) -> dict:
    """平台形状的回答响应（骨架 = `answer_1000002183.json`）。"""
    payload = platform_object("answer_1000002183.json")
    author = payload["author"]
    question = payload["question"]
    for key, value in values.items():
        if key in ("body_text", "content"):
            payload["content"] = value
        elif key == "body_html":
            payload["content"] = value
        elif key == "excerpt":
            payload["excerpt"] = value
        elif key == "answer_id":
            payload["id"] = str(value)
        elif key == "author_id":
            author["id"] = value
        elif key == "author_url_token":
            author["url_token"] = value
        elif key == "author_name":
            author["name"] = value
        elif key == "question_id":
            question["id"] = str(value)
        elif key == "question_title":
            question["title"] = value
        elif key == "voteup_count":
            payload["voteup_count"] = value
        elif key == "comment_count":
            payload["comment_count"] = value
        elif key == "created_at":
            payload["created_time"] = value
        elif key == "updated_at":
            payload["updated_time"] = value
        elif key == "is_collapsed":
            payload["is_collapsed"] = value
        elif key == "like_count":
            payload.setdefault("reaction", {"statistics": {}})["statistics"]["like_count"] = value
        elif key == "favorite_count":
            payload.setdefault("reaction", {"statistics": {}})["statistics"]["favorites"] = value
        else:
            _reject_unknown("answer_detail_object", key)
    return payload


def answer_detail_payload(**values) -> bytes:
    """`answer_detail_object` 的字节形态（投给 `corpus._http_get` / `_fetch_raw`）。"""
    return json.dumps(answer_detail_object(**values), ensure_ascii=False).encode("utf-8")


def user_profile_object(**values) -> dict:
    """平台形状的用户资料响应（骨架 = `user_000694b0d4a28fb13c524b5e1ce3d1a0.json`）。"""
    payload = platform_object("user_000694b0d4a28fb13c524b5e1ce3d1a0.json")
    for key, value in values.items():
        if key == "user_id":
            payload["id"] = value
        elif key in ("url_token", "name", "headline", "gender", "is_org", "follower_count"):
            payload[key] = value
        elif key == "is_vip":
            payload.setdefault("vip_info", {})["is_vip"] = value
        else:
            _reject_unknown("user_profile_object", key)
    return payload


def user_profile_payload(**values) -> bytes:
    return json.dumps(user_profile_object(**values), ensure_ascii=False).encode("utf-8")
