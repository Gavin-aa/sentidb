"""`scripts/plan_advisory.py`：**给 optimizer 的选计划逻辑一个真实的调用方**。

## 这份用例钉的是什么

`optimizer/plan.py` 的 `choose()` 曾经没有生产调用方（它的原消费方是老"文档库"引擎，
那条线已整批删除）。2026-11-29 的裁定是**保留它、把它的用途说清**：它回答的不是
"这次查询怎么执行"，而是**"值不值得给这个库建 IVF 索引"**——一件离线、可复算的事。
于是它今天的唯一调用方是 `scripts/plan_advisory.py`。

三条判据：

1. 那个脚本**能跑起来**（`main()` 返回 0）——它曾经因为把 `vector_space_dim` 当方法调用
   而当场 `TypeError`（属性/方法的区别，只有真跑一次才发现）；
2. 它给的建议是**有信息量的**：在 1.2 万行的规模上，"假如建了 IVF"确实比暴力扫更快，
   且估计召回仍达到 0.90 的目标——否则这张表就是"索引没有收益"的同义反复；
3. 它**不撒谎**：载荷里必须带那句"本库没有 ANN 索引、生产恒为暴力扫"的注脚，
   因为这是全项目最容易被误读的一张表。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "plan_advisory.py"


def _load():
    """按路径加载脚本模块（`scripts/` 不是包，所以不走 import）。"""
    spec = importlib.util.spec_from_file_location("plan_advisory", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def advisory():
    return _load()


def test_the_recommendation_is_not_a_tautology(advisory) -> None:
    """1.2 万行上：IVF 确实更快，且仍达标——这张表才有"值不值得"的信息量。"""
    payload = advisory.advise(n_live=12_000, k=10)
    chosen = payload["plan"]
    brute = next(item for item in payload["candidates"]
                 if item["backend"] == "brute" and item["filter_mode"] == "post")
    assert chosen["backend"] == "ivf", payload["reason"]
    assert chosen["estimated_recall"] >= advisory.cost.DEFAULT_RECALL_TARGET, chosen
    assert chosen["estimated_ms"] < brute["estimated_ms"], (
        "假如建了索引还比暴力扫慢，那这条建议就没有意义："
        f"ivf {chosen['estimated_ms']} vs brute {brute['estimated_ms']}")


def test_small_libraries_are_told_not_to_bother(advisory) -> None:
    """小库上建议应当落回暴力扫：建索引的固定开销不值得。"""
    payload = advisory.advise(n_live=9, k=3)
    assert payload["plan"]["text"].endswith("+brute"), payload["plan"]


def test_the_payload_always_carries_the_caveat(advisory) -> None:
    """最容易被误读的那句话必须在载荷里（`--json` 的消费者也要能读到）。"""
    payload = advisory.advise(n_live=12_000)
    assert "没有 ANN 索引" in payload["caveat"]
    assert "暴力扫" in payload["caveat"]
    # 12 个候选：2 种过滤模式 × {brute + 5 个 nprobe}
    assert len(payload["candidates"]) == 12
    assert sum(1 for item in payload["candidates"] if item["verdict"].startswith("选中")) == 1


def test_main_runs_against_a_real_store(advisory, tmp_path, capsys) -> None:
    """真跑一次：这条能抓住"把属性当方法调"那类只有运行时才露的错。"""
    from sentidb.identity import EntityKey
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(tmp_path / "s")
    store.create()
    try:
        store.put(
            EntityKey("answer", 1001),
            row={"author_id": "u1", "question_id": 1, "body_text": "一句话",
                 "voteup_count": 3, "comment_count": 0, "created_at": 1700000000},
            vector=[0.01] * 512,
        )
    finally:
        store.close()

    code = advisory.main(["--store", str(tmp_path / "s"), "--json"])
    assert code == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["n_live"] == 1
    assert "没有 ANN 索引" in payload["caveat"]
    assert payload["plan"]["text"]
