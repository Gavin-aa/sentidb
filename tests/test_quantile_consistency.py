"""分位数口径的唯一性判据：`mm-profile` 与 `mm-agg` 必须给**同一个数**。

## 这一组在钉什么

`p50` 是报告里被引用最多的数，而"第 50 个百分位"有三种都算"对"的实现：

| 实现 | `[1,2,3,4]` 上的 p50 | 特征 |
|---|---|---|
| `floor(q × (n-1))` | **2** | 不插值、不取平均；与"第几个观测值"字面一致 |
| 插值 | 2.5 | 造出一个数据里不存在的值 |
| `round` / `.5` 进位 | 3 | 偶数个观测时**偏向较大的那个** |

2026-11-29 之前 `mmcmd/aggregate.py` 用第一种、`mmcmd/profile.py` 用第三种，于是
**同一个库、同一列、同一个百分位**在两条命令上是两个数（`[1,2,3,4]`：2 vs 3；
真库 `answer.body_text` 的长度 p50：931 vs 1035）。现在两边都调用
`sentidb/numeric.py`，公式只有那一处。

## 两条判据（各自咬住一半）

1. **同一个输入 ⇒ 同一串输出**：两个模块的入口（含 profile 的加权/桶化路径、
   aggregate 的观测缓冲）在一组固定样本上**逐步相等**，并且等于写死的期望值——
   只断言"两者相等"会漏掉"两边一起漂到插值"这种同向错误，所以期望值逐个写死；
2. **跨命令**：造一个小库，对**同一列**分别跑 `mm-profile --json` 与 `mm-agg --json`，
   断两者的 p50 相同且都等于写死的数。第 1 条只证明"函数相等"，第 2 条才证明
   "命令相等"——两条命令的取数路径完全不同（profile 走 `_scan_kind` 的
   `_ColumnAgg` + 累计条数，agg 走 `fold` 的 `_Observations`），中间任何一处再塞一个
   自己的公式，只有这一条会红。

## 每条判据红的样子

| 编号 | 改坏哪一行会让它红 |
|---|---|
| Q1 | 任何一侧回到 `floor(x + 0.5)` 或插值 ⇒ 样本里偶数个观测的那几档期望值不中 |
| Q2 | profile 的加权路径（`_ranked_quantile`）自己算下标 ⇒ 与平铺实现差一个观测值 |
| Q3 | aggregate 的 `_Observations` 精确模式不复用同一份实现 ⇒ 与期望值不中 |
| Q4 | 空输入打 0、或 `q=0` 被当成"第 0 个" ⇒ 期望的 `None` / `ValueError` 不中 |
| Q5 | 两条命令里任一处的 p50 换了口径 ⇒ 跨命令那一对数字不相等 |
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb import cli as cli_module
from sentidb import numeric
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.mmcmd import aggregate as agg
from sentidb.mmcmd import profile
from sentidb.relational import loader

DIM = 4

#: 判据用的分位数档位（`q=1.0` 是最大值那一档，`q=0` **不在**里面：位置只定义在 `(0, 1]`）。
QUANTILES = (0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99, 1.0)

#: 固定样本：`{名字: (观测值, 每个 q 的期望读数字典之外的 p50 期望)}`。
#: `None` 在**调用方**就被剔除（这一层不猜"None 算不算观测"），所以 `with_none` 是
#: "过滤后与 `even_four` 同一批值"的样本。
SAMPLES: dict[str, list] = {
    "even_four": [1, 2, 3, 4],            # 偶数个观测：`.5` 进位会偏到大的一侧
    "odd_three": [1, 2, 3],
    "single": [7],
    "all_same": [5, 5, 5, 5, 5],
    "with_none_dropped": [1, 2, 3, 4],    # 同一批值，但来源里带一个 None（已被剔除）
    "unsorted_floats": [3.5, -1.0, 2.25, 0.0],
    "with_duplicates": [2, 2, 2, 9, 9],
}

#: 写死的期望 p50（**不**由任何实现算出来：两边一起漂到插值时 Q1 才会红）。
EXPECTED_P50 = {
    "even_four": 2,          # floor(0.5 × 3) = 1 ⇒ 第 2 个观测值（`.5` 进位会给 3）
    "odd_three": 2,          # floor(0.5 × 2) = 1 ⇒ 第 2 个
    "single": 7,
    "all_same": 5,
    "with_none_dropped": 2,
    "unsorted_floats": 0.0,  # 升序 -1.0 / 0.0 / 2.25 / 3.5 ⇒ 下标 1
    "with_duplicates": 2,    # 升序 2,2,2,9,9 ⇒ 下标 2
}


# ---------------------------------------------------------------- Q1：平铺入口逐步相等


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_q1_both_modules_rank_a_fixed_sample_identically(name: str) -> None:
    """**Q1**：`numeric` / `profile._nearest_rank` / `agg.nearest_rank` 在每一档上逐步相等。

    红的样子：任何一侧回到 `.5` 进位或插值 ⇒ `even_four` 的 p50 变成 3 / 2.5。
    """
    values = SAMPLES[name]
    ordered = sorted(values)
    for q in QUANTILES:
        want = ordered[numeric.rank_index(q, len(ordered))]
        assert numeric.nearest_rank(values, q) == want, (name, q)
        assert profile._nearest_rank(ordered, q) == want, (name, q, "profile")
        assert agg.nearest_rank(values, q) == want, (name, q, "agg")
    assert numeric.nearest_rank(values, 0.5) == EXPECTED_P50[name], name


def test_q1b_the_median_of_the_documented_example_is_two_not_three() -> None:
    """`[1,2,3,4]` 的 p50 = **2**：这是两条命令口径分叉的那个反例，写死在这里。"""
    for value in (numeric.nearest_rank([1, 2, 3, 4], 0.5),
                  profile._nearest_rank([1, 2, 3, 4], 0.5),
                  agg.nearest_rank([1, 2, 3, 4], 0.5)):
        assert value == 2, value
    # 顺序无关（`profile` 的入口要吃排好的列表，另外两个内部自己排）
    assert agg.nearest_rank([4, 3, 2, 1], 0.5) == 2
    assert numeric.nearest_rank([4, 3, 2, 1], 0.5) == 2


# ---------------------------------------------------------------- Q2：profile 的加权路径


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_q2_profiles_weighted_paths_agree_with_the_flat_one(name: str) -> None:
    """**Q2**：`_ranked_quantile` / `_ColumnAgg.nearest_rank`（累计条数 + `bisect`）与平铺实现相等。

    这两条是 `mm-profile` **真正在跑**的路径（真库 21 万个不同取值不展开成列表），
    所以它们必须与 `numeric.nearest_rank(展开成列表的同一批值, q)` 逐位相同。

    红的样子：加权路径自己算下标 ⇒ 重复值/偶数个观测那几档差一个观测值。
    """
    values = sorted(SAMPLES[name])
    pairs: list[tuple[int, int]] = []
    for value in values:
        if pairs and pairs[-1][0] == value:
            pairs[-1] = (value, pairs[-1][1] + 1)
        else:
            pairs.append((value, 1))
    keys = [value for value, _ in pairs]
    cumulative: list[int] = []
    total = 0
    for _value, count in pairs:
        total += count
        cumulative.append(total)

    # `_ColumnAgg` 的形状：`counts` + `n_present`（直接用真实的那条路走一遍）
    column = profile._ColumnAgg()
    column.counts = dict(pairs)
    column.n_present = total

    for q in QUANTILES:
        want = numeric.nearest_rank(values, q)
        assert profile._ranked_quantile(keys, cumulative, q) == want, (name, q, "ranked")
        assert profile._weighted_nearest_rank(pairs, q) == want, (name, q, "weighted")
        assert column.nearest_rank(q) == want, (name, q, "_ColumnAgg")
    assert column.nearest_rank(0.5) == EXPECTED_P50[name], name


# ---------------------------------------------------------------- Q3：aggregate 的观测缓冲


def test_q3_aggregates_observation_buffer_uses_the_same_formula() -> None:
    """**Q3**：`_Observations.quantile()`（`mm-agg` 的精确模式）与 `numeric` 同一口径。

    缓冲超过 `limit` 会退化成 64 桶近似（`approximated` 为真、读数允许有偏差），
    所以这里只断**精确模式**；`limit` 给大值让 6 个观测都留在列表里。

    红的样子：精确模式另写一份公式 ⇒ `[1,2,3,4]` 的 p50 变 3。
    """
    observations = agg._Observations(limit=1 << 20)
    for value in (1, 2, 3, 4):
        observations.add(value)
    assert observations.approximated is False
    for q in QUANTILES:
        assert observations.quantile(q) == numeric.nearest_rank([1, 2, 3, 4], q), q
    assert observations.quantile(0.5) == 2


# ---------------------------------------------------------------- Q4：两条判据没被放松


def test_q4_empty_input_is_none_and_q_outside_the_unit_interval_is_a_value_error() -> None:
    """**Q4**：空输入 ⇒ `None`（**不是 0**）；`q` 不在 `(0, 1]` ⇒ `ValueError`。

    红的样子：空输入打 0（"没有观测值的中位数"变成 0）；或 `q=0` 被当成"第 0 个"
    （`p0` 不是一个位置——最小值请直接取升序第一个）。
    """
    assert numeric.nearest_rank([], 0.5) is None
    assert profile._nearest_rank([], 0.5) is None
    assert agg.nearest_rank([], 0.5) is None

    for bad in (0.0, -0.1, 1.0000001, 2.0):
        with pytest.raises(ValueError):
            numeric.nearest_rank([1, 2, 3], bad)
        with pytest.raises(ValueError):
            profile._nearest_rank([1, 2, 3], bad)
        with pytest.raises(ValueError):
            agg.nearest_rank([1, 2, 3], bad)
    with pytest.raises(ValueError):
        numeric.rank_index(0.5, 0)


def test_q4b_bool_is_not_special_cased_by_the_ranking_layer() -> None:
    """`bool` 参与排序时按 `int` 走（`False < True`），这一层**不**替调用方裁决它算不算数。

    红的样子：在 `numeric` 里"顺手把 bool 过滤掉" ⇒ `[False, True]` 的 p50 变成 `None`
    或 `True`，而"哪些值算数值"该由调用方决定（`profile._is_number()` 明确排除 bool，
    `aggregate` 在折叠里用 `_NotNumeric` 当场拒绝非数值）。
    """
    assert numeric.nearest_rank([True, False], 0.5) is False      # 升序 False / True ⇒ 下标 0
    assert numeric.nearest_rank([False, 1, 2], 0.5) == 1          # 混排按 int 走
    assert profile._is_number(True) is False                       # 调用方那一侧的裁定
    assert profile._is_number(0) is True


# ---------------------------------------------------------------- Q5：跨命令（端到端）


def _stamp(year: int, month: int, day: int) -> int:
    return int(datetime(year, month, day, 12, tzinfo=cli_module._SHANGHAI).timestamp())


def _build_store(store_path: Path) -> None:
    """一个只有 `answer` 的小库：`voteup_count = [1, 2, 3, 4, None]`（偶数个观测 + 一个缺失）。

    这一列就是两条命令口径分叉的那个形状：旧 profile 的 `.5` 进位给 **3**、agg 的
    `floor` 给 **2**。`like_count` 再放一列（全 None）保证"缺失不进分母"那条路也被走到。
    """
    store = loader.create_multimodel_store(store_path, embedding=HashingEmbedding(dim=DIM))
    try:
        for index, voteup in enumerate((1, 2, 3, 4, None)):
            store.put(EntityKey("answer", 100 + index),
                      row={"author_id": "a" * 32,
                           "created_at": _stamp(2026, 3, 12 + index),
                           "body_text": f"答案 {index}",
                           "voteup_count": voteup,
                           "like_count": None,
                           "comment_count": 0},
                      vector=[1.0, 0.0, 0.0, 0.0])
    finally:
        store.close()


@pytest.fixture
def cross_command(tmp_path, capsys, monkeypatch):
    """`(run, store_path)`：一个已登录的 app.db + 一个小库；`run` 走真正的 CLI 分派。

    夹具写法与 `tests/test_mm_agg.py` 的 `env` 同一套（`bootstrap_admin` + 一条 session），
    只是库更小：这里要的不是覆盖面，而是"两条命令读同一列"。
    """
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)
    store_path = tmp_path / "mm"
    store_path.mkdir()
    _build_store(store_path)

    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    for other in appdb.session_principals(app_db):
        if other != admin:
            appdb.delete_session(app_db, other)
    appdb.write_session(app_db, admin, store=store_path)

    def run(*argv: str):
        code = main([str(item) for item in argv])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run, store_path, app_db


def test_q5_both_commands_report_the_same_p50_for_the_same_column(cross_command) -> None:
    """**Q5（跨命令）**：同一列 `answer.voteup_count`，`mm-profile --json` 与 `mm-agg --json`
    的 p50 **相同**（且都是 2）。

    为什么这条不可省：Q1–Q3 只证明"函数相等"。两条命令的取数路径完全不同——profile 走
    `_scan_kind()` 攒 `_ColumnAgg`（加权 + `bisect`），agg 走 `store.fold()` 攒
    `_Observations`（精确模式）——任何一条路径里再塞一个自己的公式，只有这一条会红。

    红的样子：profile 回到 `.5` 进位 ⇒ 两次读数变成 3 vs 2（就是 2026-11-29 之前的形态）。
    """
    run, store_path, app_db = cross_command

    code, out, err = run("mm-profile", "--store", str(store_path),
                         "--app-db", str(app_db), "--json")
    assert code == 0, (code, out, err)
    profile_payload = json.loads(out)
    readings = {(item["kind"], item["column"]): item
                for item in profile_payload["columns"]}
    profile_p50 = readings[("answer", "voteup_count")]["p50"]

    code, out, err = run("mm-agg", "--store", str(store_path),
                         "--app-db", str(app_db), "--json",
                         "--kind", "answer", "--measure", "p50:voteup_count")
    assert code == 0, (code, out, err)
    agg_payload = json.loads(out)
    group = agg_payload["groups"][0]
    agg_p50 = group["per_measure"]["p50:voteup_count"]["value"]

    assert profile_p50 == agg_p50, (profile_p50, agg_p50)
    assert profile_p50 == 2, profile_p50
    # 两条命令对"分母"也必须是同一个数（分位数相等但 n 不同就是另一条缺口）
    agg_n = group["columns"]["voteup_count"]["n"]
    assert readings[("answer", "voteup_count")]["n_present"] == agg_n
