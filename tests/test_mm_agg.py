"""`mm-agg` 的判据：**一个数必须带的三样东西**（分母 / 缺失与零值 / 分位数口径）。

## 这一组在钉什么

`mm-agg` 的价值不在"能算聚合"（`pandas` 也能），而在**每个数字都说得清它是什么**：

* **分母**：`计数` 的分母是组内行数，度量的分母是组内该列**有值**的行数；`533/1139`
  不是"人均产出"（那是滚雪球样本的户数）；
* **缺失 / 零值 / 真的没有**：`pin.like_count` 的 140 个 0 要进分母（把 0 当缺失会让
  均值从 73.7 变成 152.5，而且看不出错）；这一列在 article 上"列在但全空"、
  在 pin 上"根本没有这一列"——**都不是 0**；
* **分位数**：`floor` 最近秩、不插值（`[1,2,3,4]` 上 p50 = 2，插值是 2.5、`round` 是 3）。

## 夹具（不是真库）

真库上的读数会被下一次导入改掉，所以判据**只读夹具**；真库那一组数在报告里人工核。
夹具覆盖 D-84 的难点：正文**多行**、含 `--`、含空值，每类 kind ≥ 5 行；作者 3 个 /
用户 5 个（口径三行的 60.0% 靠这两个数，换夹具就会变——这正是 A8 要的）。

## 每条判据红的样子

| 编号 | 改坏哪一行会让它红 |
|---|---|
| A1 | `floor` → `round`（p50 得 3）或插值（得 2.5） |
| A2 | `zeros` 用 `value is None or value == 0` ⇒ 有值 3、均值 20.3 |
| A3 | 折叠里 `row.get(col, 0)` ⇒ article/pin 两行打出 `0` |
| A4 | 把 `None` 计入分母、或漏掉墓碑/窗口判定 ⇒ 某个组的某个数与手算不同 |
| A5 | 删掉基数闸 ⇒ rc 0 且打出 5 行"每行一个值"的表 |
| A6 | `_day_bounds` 改成开区间或按 UTC 落端点 ⇒ 少收/多收一条 |
| A7 | 删掉长尾行 ⇒ 前 N 组 + 其余 ≠ 合计 |
| A8 | 口径三行的作者数写死 ⇒ 换夹具仍是 28 |
| A9 | 空库抛异常 ⇒ rc 1；删文案 ⇒ 断言不中 |
| A10 | 把标签写进 `--json` 或把人读的 id 换回来 |
| A11 | 静默只取前两个维度 / 前三个度量 |
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb import cli as cli_module
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.mmcmd import aggregate as agg
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 4
SHANGHAI = cli_module._SHANGHAI

#: 夹具里的用户：**5 个**（口径三行的分母之一），内容只由前 **3** 个产出 ⇒ 3/5 = 60.0%。
USERS = {f"{0xC0 + index:032x}": name
         for index, name in enumerate(("作者一", "作者二", "作者三", "路人甲", "路人乙"))}
AUTHOR_IDS = list(USERS)
A1, A2, A3 = AUTHOR_IDS[0], AUTHOR_IDS[1], AUTHOR_IDS[2]

#: 多行正文 + `--` + 空值（D-84 的三件难点，全部出现在夹具里）。
MULTILINE = "第一段\n第二段 -- 这里有个双横线\n第三段"


def _stamp(year: int, month: int, day: int, hour: int = 12, minute: int = 0,
           second: int = 0) -> int:
    """上海时区的某个时刻 → 秒级时间戳（按上海算；按 UTC 算会整体差 8 小时）。"""
    return int(datetime(year, month, day, hour, minute, second,
                        tzinfo=SHANGHAI).timestamp())


def _new_store(path: Path) -> MultiModelStore:
    """真的多模型库（模式取自装载器：`answer`/`article` 有 `voteup_count`，`pin` 没有）。"""
    return loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))


def _put(store, kind, src_id, *, vector, **columns) -> None:
    store.put(EntityKey(kind, src_id), row=dict(columns),
              vector=[float(value) for value in vector])


def build_fixture(store_path: Path) -> None:
    """16 条内容（5 answer + 5 article + 6 pin）+ 5 个用户。

    * `answer.voteup_count` = `[1, 2, 3, 4, None]` ⇒ n=4 / 缺失 1 / p50 **2**（A1、A4）；
    * `article.voteup_count` 列在、**5 行全空**（A3 的第二种理由）；
    * `pin` **没有** `voteup_count` 这一列（A3 的第三种理由）；
    * `pin.like_count` = `[0, 0, 0, 10, 20, 31]` ⇒ n=6 / 零值 3 / 均值 **10.1666…**（A2）；
    * `pin.body_text` 6 行 **5 个不同值**（A5 的基数闸）；
    * 时间：两条落在 2026-03-12（00:00:00 与 23:59:59）、一条落在 13 日 00:00:00（A6）。
    """
    store = _new_store(store_path)
    try:
        for user_id, name in USERS.items():
            store.put_row(EntityKey("user", user_id),
                          {"url_token": name, "name": name, "headline": "",
                           "follower_count": 0, "answer_count": 0})

        # -- answer（5 条）：created_at 覆盖 00:00:00 / 23:59:59 / 次日 00:00:00
        _put(store, "answer", 101, vector=[1, 0, 0, 0], author_id=A1,
             created_at=_stamp(2026, 3, 12, 0, 0, 0), body_text=MULTILINE,
             voteup_count=1, like_count=None, comment_count=1)
        _put(store, "answer", 102, vector=[0, 1, 0, 0], author_id=A1,
             created_at=_stamp(2026, 3, 12, 23, 59, 59), body_text="答案二",
             voteup_count=2, like_count=None, comment_count=0)
        _put(store, "answer", 103, vector=[0, 0, 1, 0], author_id=A2,
             created_at=_stamp(2026, 3, 13, 0, 0, 0), body_text="答案三",
             voteup_count=3, like_count=None, comment_count=0)
        _put(store, "answer", 104, vector=[0, 0, 0, 1], author_id=A2,
             created_at=_stamp(2025, 6, 1), body_text="答案四 -- 又一个",
             voteup_count=4, like_count=None, comment_count=0)
        _put(store, "answer", 105, vector=[1, 1, 0, 0], author_id=A3,
             created_at=_stamp(2024, 6, 1), body_text=None,
             voteup_count=None, like_count=None, comment_count=5)

        # -- article（5 条）：`voteup_count` 列在、5 行全空
        for index in range(5):
            _put(store, "article", 201 + index, vector=[1, 0, 0, 0],
                 author_id=(A1, A2, A3, A1, A2)[index],
                 created_at=_stamp(2026, 1 + index, 5),
                 title=f"文章 {index} -- 标题", excerpt=f"摘要 {index}",
                 voteup_count=None, like_count=None, comment_count=None)

        # -- pin（6 条）：没有 voteup_count 这一列；like_count 有一半的 0
        bodies = ("灯 -- 一", "灯 -- 一", "制氧机", "虚拟卡", "灯具", "另一条")
        likes = (0, 0, 0, 10, 20, 31)
        comments = (0, 1, 0, 3, 0, 7)
        states = ("normal", "normal", "normal", "normal", "muted", "normal")
        for index in range(6):
            _put(store, "pin", 301 + index, vector=[0, 0, 1, 0],
                 author_id=(A1, A2, A3, A1, A2, A3)[index],
                 created_at=_stamp(2026, 2, 1 + index),
                 body_text=bodies[index], like_count=likes[index],
                 comment_count=comments[index], state=states[index])
    finally:
        store.close()


@pytest.fixture
def cli(capsys, monkeypatch):
    """`main(argv) -> (code, stdout, stderr)`；把凭据环境变量清干净。"""
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture
def env(tmp_path, cli):
    """一个 app.db（alice=admin，已登录到这个库）+ 一份夹具库。返回 `(run, 库路径)`。"""
    store_path = tmp_path / "mm"
    store_path.mkdir()
    build_fixture(store_path)
    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    for other in appdb.session_principals(app_db):
        if other != admin:
            appdb.delete_session(app_db, other)
    appdb.write_session(app_db, admin, store=store_path)

    def run(*extra: str):
        return cli("mm-agg", "--store", str(store_path), "--app-db", str(app_db), *extra)

    return run, store_path


def _json(run, *extra: str) -> dict:
    code, out, err = run("--json", *extra)
    assert code == 0, (code, out, err)
    return json.loads(out)          # 整份可解析（`--json` 只输出 JSON）


def _measure(payload: dict, name: str, *, group: dict) -> dict:
    return group["per_measure"][name]


# ---------------------------------------------------------------- A1：floor 最近秩


def test_a1_the_median_is_nearest_rank_floor_not_interpolated() -> None:
    """**A1**：`[1,2,3,4]` 上 p50 = **2**（floor 最近秩）。

    红的样子：`int(q*(n-1))` → `round(...)` ⇒ 3；改成插值 ⇒ 2.5。
    真库 `user.follower_count`（n=1100）同理是 448（`statistics.median` 给 449.5）。
    """
    assert agg.nearest_rank([1, 2, 3, 4], 0.5) == 2
    assert agg.nearest_rank([1, 2, 3, 4], 0.9) == 3          # floor(2.7) = 2 ⇒ 第 3 个
    assert agg.nearest_rank([1, 2, 3, 4], 0.99) == 3        # floor(2.97) = 2 ⇒ 第 3 个
    assert agg.nearest_rank([4, 3, 2, 1], 0.5) == 2          # 顺序无关
    # 空观测 ⇒ None（**不是 0**：没有观测值时的中位数不存在）
    assert agg.nearest_rank([], 0.5) is None


def test_a1_the_command_reports_the_floor_value(env) -> None:
    """**A1（端到端）**：夹具的 `answer.voteup_count = [1,2,3,4,None]` ⇒ p50 = 2。"""
    run, _store = env
    payload = _json(run, "--kind", "answer", "--measure", "p50:voteup_count,p90:voteup_count")
    group = payload["groups"][0]
    assert _measure(payload, "p50:voteup_count", group=group)["value"] == 2
    assert _measure(payload, "p90:voteup_count", group=group)["value"] == 3
    assert group["columns"]["voteup_count"] == {"n": 4, "missing": 1, "zeros": 0}


# ---------------------------------------------------------------- A2：零值进分母


def test_a2_zeros_are_in_the_denominator_not_treated_as_missing(env) -> None:
    """**A2**：`pin.like_count = [0,0,0,10,20,31]` ⇒ 有值 **6** / 零值 **3** / 均值 **10.1666…**。

    红的样子：`value is None or value == 0` 把零值当缺失 ⇒ 有值 3、均值 20.3
    （真库对应的数是 271 / 140 / 73.7 vs 131 / 152.5）。
    """
    run, _store = env
    payload = _json(run, "--kind", "pin", "--measure", "mean:like_count")
    group = payload["groups"][0]
    assert group["columns"]["like_count"] == {"n": 6, "missing": 0, "zeros": 3}
    assert math.isclose(_measure(payload, "mean:like_count", group=group)["value"],
                        61 / 6, rel_tol=1e-9)

    code, out, _err = run("--kind", "pin", "--measure", "mean:like_count")
    assert code == 0, (code, out)
    assert "10.2" in out, out                 # 61/6 = 10.1666… ⇒ 展示留 1 位
    assert "20.3" not in out, out             # 把零值当缺失会得到 61/3 = 20.3


# ---------------------------------------------------------------- A3：跨 kind 三态


def test_a3_a_missing_column_is_never_printed_as_zero(env) -> None:
    """**A3**：`--by kind --measure p50:voteup_count` 的 article / pin 两行必须不可用。

    红的样子：折叠里 `row.get('voteup_count', 0)` ⇒ 两行出现 `0`（真库上就是"p50 全是 0"
    那个反例：178 条 article + 271 条 pin 被读成"没人赞同"）。
    """
    run, _store = env
    payload = _json(run, "--by", "kind", "--measure", "count,p50:voteup_count")
    by_kind = {group["key"]["kind"]: group for group in payload["groups"]}
    assert set(by_kind) == {"answer", "article", "pin"}

    answer = _measure(payload, "p50:voteup_count", group=by_kind["answer"])
    assert answer["available"] is True and answer["value"] == 2

    assert _measure(payload, "p50:voteup_count", group=by_kind["article"])["available"] is False
    assert _measure(payload, "p50:voteup_count", group=by_kind["pin"])["available"] is False

    code, out, _err = run("--by", "kind", "--measure", "count,p50:voteup_count")
    assert code == 0, (code, out)
    assert "—（不可用：这一列在这类行上全空）" in out, out     # article：列在、5 行全 None
    assert "—（不可用：这一类行没有这一列）" in out, out       # pin：schema 里没有这一列
    # 两行都**不许**在度量那一列上是 0；answer 那一行必须是实数 2（不是 0）
    for line in out.splitlines():
        if line.startswith(("article", "pin")):
            assert "—（不可用：" in line, line
        if line.startswith("answer"):
            assert line.split()[-1] == "2", line


def test_a3b_a_column_with_no_values_anywhere_is_a_usage_error(env) -> None:
    """`--measure` 的列在**所有**所选 kind 上都没有值 ⇒ 3（三种理由分列，不打空表）。"""
    run, _store = env
    code, out, err = run("--kind", "article", "--measure", "p50:voteup_count")
    assert code == 3, (code, out, err)
    assert "article" in err and "列在但全空" in err, err


# ---------------------------------------------------------------- A4：与手算逐条相同


def _manual(store: MultiModelStore, kinds: tuple[str, ...], column: str) -> dict:
    """从 `all_rows()` **手算**每一组的 n / 缺失 / 零值 / sum / min / max / p50。"""
    out: dict = {}
    for kind in kinds:
        for _key, row in store.all_rows(kind):
            seconds, _understood = agg._timestamp_of(row.get("created_at"))
            if seconds is None:
                continue
            bucket = agg._calendar_key(seconds, "year")
            slot = out.setdefault(bucket, {"count": 0, "n": 0, "missing": 0, "zeros": 0,
                                           "sum": 0, "values": []})
            slot["count"] += 1
            value = row.get(column)
            if value is None:
                slot["missing"] += 1
                continue
            slot["n"] += 1
            if value == 0:
                slot["zeros"] += 1
            slot["sum"] += value
            slot["values"].append(value)
    for slot in out.values():
        values = sorted(slot.pop("values"))
        # 有值行数为 0 的组：每个度量都**不可用**（不是 0——"没有观测"和"和为 0"是两件事）
        slot["min"] = values[0] if values else None
        slot["max"] = values[-1] if values else None
        slot["p50"] = agg.nearest_rank(values, 0.5)
        slot["uniq"] = len(set(values)) if values else None
        slot["sum"] = slot["sum"] if values else None
    return out


def test_a4_every_number_equals_the_manual_group_by(env) -> None:
    """**A4（差分对拍）**：折叠的每个数与 `all_rows()` + 手算**逐条相同**。

    红的样子：折叠里任何一处把 `None` 计入分母、漏掉窗口/墓碑判定 ⇒ 某一组的某个数不同。
    三趟覆盖 `count/p50/sum`、`min/max`、`uniq/mean` 全部算子（`--measure` 上限 3 个）。
    """
    run, store_path = env
    store = MultiModelStore(store_path, recover="report")
    try:
        manual = _manual(store, ("answer", "article", "pin"), "like_count")
    finally:
        store.close()

    passes = (
        ("count,p50:like_count,sum:like_count", ("count", "p50:like_count", "sum:like_count")),
        ("count,min:like_count,max:like_count", ("min:like_count", "max:like_count")),
        ("count,uniq:like_count,mean:like_count", ("uniq:like_count", "mean:like_count")),
    )
    for measures, names in passes:
        payload = _json(run, "--by", "@year", "--measure", measures)
        seen = set()
        for group in payload["groups"]:
            year = group["key"]["@year"]
            seen.add(year)
            expected = manual[year]
            assert group["count"] == expected["count"], (year, group["count"])
            assert group["columns"]["like_count"]["n"] == expected["n"], (year, "n")
            assert group["columns"]["like_count"]["missing"] == expected["missing"], year
            assert group["columns"]["like_count"]["zeros"] == expected["zeros"], year
            for name in names:
                cell = group["per_measure"][name]
                want = {"count": expected["count"], "p50:like_count": expected["p50"],
                        "sum:like_count": expected["sum"], "min:like_count": expected["min"],
                        "max:like_count": expected["max"],
                        "uniq:like_count": expected["uniq"],
                        "mean:like_count": (expected["sum"] / expected["n"]
                                            if expected["n"] else None)}[name]
                if want is None:
                    assert cell["available"] is False, (year, name, cell)
                elif isinstance(want, float):
                    assert math.isclose(cell["value"], want, rel_tol=1e-9), (year, name)
                else:
                    assert cell["value"] == want, (year, name, cell["value"], want)
        assert seen == set(manual), (seen, set(manual))


def test_a4b_one_pass_over_the_live_rows(env) -> None:
    """**A4b（一趟）**：`_fold` 的取数动作 == 该 kind 的活行数（不是 组数 × 行数）。

    红的样子：按组重扫（或先 `all_rows()` 再折叠）⇒ 增量变成好几倍。
    """
    _run, store_path = env
    store = MultiModelStore(store_path, recover="report")
    try:
        kinds = ("answer", "article", "pin")
        measures = [agg._Measure(name="p50:like_count", op="p50", column="like_count")]
        before = store.row_reads
        agg._fold(store, kinds, (agg._Dim(spec="kind", form="kind"),), measures,
                  lo=float("-inf"), hi=float("inf"), windowed=False)
        assert store.row_reads - before == sum(store.live_rows(kind) for kind in kinds)
    finally:
        store.close()


# ---------------------------------------------------------------- A5：基数闸


def test_a5_a_column_with_one_value_per_row_is_refused(env) -> None:
    """**A5**：`--kind pin --by body_text` ⇒ **3**，消息含 `5`（不同值）与 `6`（行数）。

    红的样子：去掉基数闸 ⇒ rc 0 且打出 5 行、每行计数 1（真库是 267 组 / 271 行）。
    """
    run, _store = env
    code, out, err = run("--kind", "pin", "--by", "body_text")
    assert code == 3, (code, out, err)
    assert "6 行" in err and "5 个不同值" in err, err
    assert "分组没有意义" in err, err


def test_a5b_a_second_dimension_can_still_group_the_same_column(env) -> None:
    """同一列配上 `kind` 维度就没有那么散——基数闸只看**该维度的比值**，不是一刀切。"""
    run, _store = env
    code, out, err = run("--by", "kind,state", "--measure", "count")
    assert code == 0, (code, out, err)
    assert "state" in out, out


# ---------------------------------------------------------------- A6：上海自然日窗口


def test_a6_the_window_is_an_inclusive_shanghai_calendar_day(env) -> None:
    """**A6**：`--since/--until` 同一天 ⇒ 收当天 00:00:00 与 23:59:59，不收次日 00:00:00。

    红的样子：`_day_bounds` 改成开区间或按 UTC 落端点 ⇒ 少收一条。
    """
    run, _store = env
    payload = _json(run, "--since", "2026-03-12", "--until", "2026-03-12", "--by", "@day")
    assert payload["rows"] == 2, payload["rows"]
    assert payload["window"]["from"] == _stamp(2026, 3, 12, 0, 0, 0)
    assert payload["window"]["to"] == _stamp(2026, 3, 13, 0, 0, 0)   # 13 号零点（不含）
    assert payload["window"]["until_inclusive"] is True
    assert [group["key"]["@day"] for group in payload["groups"]] == ["2026-03-12"]

    code, out, _err = run("--since", "2026-03-13", "--until", "2026-03-12")
    assert code == 3, (code, out)
    assert "晚于" in out or "晚于" in _err, (out, _err)


def test_a6b_a_window_that_catches_nothing_still_says_inside_and_outside(env) -> None:
    """窗口里 0 条**不是错误**：必须打「窗口内 0 条 / 窗口外 N 条」（而不是只打 0）。"""
    run, _store = env
    code, out, err = run("--since", "2019-01-01", "--until", "2019-12-31")
    assert code == 0, (code, out, err)
    assert "窗口内 0 条 / 窗口外 16 条" in out, out
    assert "下一步" in out, out


# ---------------------------------------------------------------- A7：长尾守恒


def test_a7_the_tail_row_conserves_the_total(env) -> None:
    """**A7**：`--top 2` ⇒ 出现「其余 N 组 X 条」且 `X = 总条数 - 前 2 组`。

    红的样子：只打前 2 组、删掉长尾行 ⇒ 前 2 组 + 其余 ≠ 合计。
    """
    run, _store = env
    payload = _json(run, "--by", "author_id", "--measure", "count", "--top", "2")
    assert payload["shown"] == 2 and payload["omitted_groups"] == 1
    shown = sum(group["count"] for group in payload["groups"][:2])
    assert payload["omitted_rows"] == payload["rows"] - shown
    assert shown + payload["omitted_rows"] == payload["total"]["count"] == 16

    code, out, _err = run("--by", "author_id", "--measure", "count", "--top", "2")
    assert code == 0, (code, out)
    assert re.search(r"其余 1 组 \d+ 条", out), out
    numbers = [int(chunk) for chunk in re.findall(r"其余 1 组 (\d+) 条", out)]
    assert numbers[0] == 16 - shown, (numbers, shown)


def test_a7b_all_groups_add_up_to_the_total_row(env) -> None:
    """合计 == 各组相加 == `rows`（这一条与 `--top` 无关，是恒等式）。"""
    run, _store = env
    payload = _json(run, "--by", "kind,state", "--measure", "count")
    assert sum(group["count"] for group in payload["groups"]) == payload["total"]["count"]
    assert payload["total"]["count"] == payload["rows"] == 16


# ---------------------------------------------------------------- A8：口径三行现算


def test_a8_the_sampling_line_is_computed_not_hard_coded(env) -> None:
    """**A8**：3 个作者 / 5 个用户 ⇒ `60.0%`；换夹具就变。

    红的样子：把 `28 个作者（占 1139 个用户 2.5%）` 抄成常量 ⇒ 夹具上仍是 28/1139。
    """
    run, _store = env
    code, out, err = run("--measure", "count")
    assert code == 0, (code, out, err)
    assert "3 个作者（占 5 个用户 60.0%）" in out, out
    assert "2 次提交" not in out, out          # 夹具是一笔一笔写进去的，不是 2 笔
    assert "行里没有「采集时间」这一列" in out, out


def test_a8b_the_denominator_line_names_what_it_is_not(env) -> None:
    """`# 分母` 三行必须写清包含关系：16 = 5 + 5 + 6，且**不是**实体行 / 向量行。"""
    run, _store = env
    code, out, err = run("--measure", "count")
    assert code == 0, (code, out, err)
    assert "# 分母：16 = answer 5 + article 5 + pin 6 的活行" in out, out
    assert "# 总体：实体行 " in out and "向量行 " in out and "事件候选 " in out, out
    assert "缺失不进分母、零值进分母" in out, out


# ---------------------------------------------------------------- A9：空库


def test_a9_an_empty_store_is_not_an_error(tmp_path, cli) -> None:
    """**A9**：空库 ⇒ rc 0 + 三行文案（含 `下一步：`），`--json` 也照常可解析。"""
    store_path = tmp_path / "empty"
    store_path.mkdir()
    store = _new_store(store_path)
    store.close()
    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, admin, store=store_path)

    code, out, err = cli("mm-agg", "--store", str(store_path), "--app-db", str(app_db))
    assert code == 0, (code, out, err)
    assert "这个库里还没有可分组的内容" in out, out
    assert "下一步：" in out and "mm-import" in out, out
    assert "--kind" in out, out

    code, out, err = cli("mm-agg", "--store", str(store_path), "--app-db", str(app_db),
                         "--json")
    assert code == 0, (code, out, err)
    payload = json.loads(out)
    assert payload["rows"] == 0 and payload["groups"] == []
    # 只读：空库上不许多出任何 `.rows` 段文件
    assert not list(store_path.glob("*.rows")), list(store_path.iterdir())


# ---------------------------------------------------------------- A10：标签只在人读


def test_a10_json_has_ids_and_text_has_labels(env) -> None:
    """**A10**：同一份夹具里人读首列是名字，`--json` 的组键是 hex id。

    红的样子：JSON 里混进标签 ⇒ 脚本拿到会漂的键（改名之后同一个组变成另一个键）。
    """
    run, _store = env
    payload = _json(run, "--by", "author_id", "--measure", "count")
    keys = {group["key"]["author_id"] for group in payload["groups"]}
    assert keys == set(AUTHOR_IDS[:3]), keys            # 只有 3 个作者有内容
    assert all(len(key) == 32 and key.isascii() for key in keys), keys
    code, out, _err = run("--by", "author_id", "--measure", "count")
    assert code == 0
    assert "作者一" in out, out
    assert AUTHOR_IDS[0] not in out, out                # 人读不打印 hex id
    assert "标签取不到时打 id" in out, out


# ---------------------------------------------------------------- A11：上限与校验


@pytest.mark.parametrize("extra, phrase", [
    (("--by", "kind,state,is_deleted"), "3 个"),
    (("--measure", "count,p50:like_count,p90:like_count,p99:like_count"), "4 个"),
    (("--top", "0"), "0"),
])
def test_a11_limits_are_refused_with_the_received_count(env, extra, phrase) -> None:
    """**A11**：`--by` > 2 / `--measure` > 3 / `--top` < 1 ⇒ **3**，消息里带实际收到的个数。

    红的样子：静默只取前两个维度 / 前三个度量 ⇒ rc 0。
    """
    run, _store = env
    code, out, err = run(*extra)
    assert code == 3, (code, out, err)
    assert phrase in err, err


def test_a11b_two_dimensions_are_a_real_cross_table_not_the_first_one_only(env) -> None:
    """**两维 = 交叉表**：`--by kind,@month` 的组键里两个值都在，第二维不许被静默丢掉。

    这条钉的是"少给你一维数据"那一类缺陷（它比报错危险：调用方会把少了的那一部分
    当成"本来就没有"）。红的样子：只按第一维分组 —— `by` 只有一个名字、
    `dimensions` 只有一条、每个 group 的 `key` 只有一个键，而 **rc 仍是 0**。

    ⚠️ 命令行里裸写 `@month` 在 **PowerShell** 下会被 shell 当 splatting 吃掉
    （变量不存在 ⇒ 这个参数直接消失，命令**收不到**它、也就不会报错）：
    跑这条用例用逗号写法 `--by kind,@month`，它与 `--by kind @month` 等价
    （`_flatten_tokens` 两种都认）。
    """
    run, _store = env
    payload = _json(run, "--by", "kind,@month", "--measure", "count")

    assert payload["by"] == ["kind", "@month"], payload["by"]
    assert [dim["header"] for dim in payload["dimensions"]] == ["kind", "@month"]
    keys = [group["key"] for group in payload["groups"]]
    assert keys and all(set(key) == {"kind", "@month"} for key in keys), keys
    # 夹具：answer 落在 3 个月、article 落在 5 个、pin 全在 2026-02 ⇒ 9 个交叉组。
    assert len(keys) == 9, keys
    assert sum(group["count"] for group in payload["groups"]) == 16

    code, out, err = run("--by", "kind,@month", "--measure", "count")
    assert code == 0, (code, out, err)
    header = next(line for line in out.splitlines() if "计数" in line and "@month" in line)
    assert "kind" in header, header                    # 两列表头，不是一列


def test_a11c_the_by_help_names_the_shell_trap_that_looks_like_a_dropped_dimension(env) -> None:
    """`--by` 的 help 必须写出**唯一一个看起来像"命令丢了一维"的真实现场**：shell 吃参数。

    实测（PowerShell 7.7）：`mm-agg … --by kind @month --json` ⇒ 进程收到的 argv 是
    `… --by kind --json`（`@month` 被当 splatting 展开成空），于是命令**正确地**按一维
    分组、rc=0 —— 用户看到的是"第二维被静默丢了"。命令这边无从分辨（它没收到），
    所以唯一的防线是 help 里那句话；这条用例钉着它别被删。
    """
    parser = cli_module._build_parser()
    sub = next(action for action in parser._actions
               if hasattr(action, "_name_parser_map"))._name_parser_map["mm-agg"]
    text = sub.format_help()
    assert "splatting" in text, "`--by` 的 help 里没有那句 shell 陷阱说明"
    assert "'@month'" in text, "没给出躲开它的写法（加引号）"


# ---------------------------------------------------------------- 其余口径


def test_the_table_header_carries_the_three_denominators(env) -> None:
    """表头必须同时给出「有值/缺失/零值」三列（三个数相加 == 计数），不许只留一个 `n`。"""
    run, _store = env
    code, out, _err = run("--kind", "pin", "--measure", "count,mean:like_count")
    assert code == 0, (code, out)
    header = next(line for line in out.splitlines()
                  if "计数" in line and "占比" in line)
    for column in ("计数", "占比", "有值", "缺失", "零值", "mean:like_count"):
        assert column in header, header


def test_the_totals_row_refuses_to_merge_quantiles(env) -> None:
    """合计行：加法能合并的给数，`p50`/`uniq` **合并不了** ⇒ 明写"不合并"，不拿平均冒充。"""
    run, _store = env
    payload = _json(run, "--by", "kind", "--measure", "count,p50:like_count")
    total = payload["total"]
    assert total["count"] == 16
    assert total["per_measure"]["p50:like_count"]["available"] is False
    assert "合计不合并" in total["per_measure"]["p50:like_count"]["reason"]

    code, out, _err = run("--by", "kind", "--measure", "count,p50:like_count")
    assert code == 0
    assert "合计：" in out and "不能由各组相加得到" in out, out


def test_uniq_counts_distinct_values_and_missing_separately(env) -> None:
    """`uniq:C`：组内该列**有值的不同值个数**；缺失单独计（不打进 uniq）。"""
    run, _store = env
    payload = _json(run, "--kind", "pin", "--measure", "count,uniq:like_count")
    group = payload["groups"][0]
    # [0,0,0,10,20,31] ⇒ 4 个不同值（3 个 0 只算一个）
    assert _measure(payload, "uniq:like_count", group=group)["value"] == 4
    assert group["columns"]["like_count"]["missing"] == 0


def test_missing_dimension_rows_are_kept_in_a_group_and_counted(env) -> None:
    """维度取不到值的行**不许被丢掉**：进「缺值组」，另给一个行数。

    夹具里只有 pin 有 `is_deleted` 的兄弟列 `state`；answer/article 没有 `state`
    ⇒ 10 行进缺值组，6 行按 state 分组，两者相加 == 16。
    """
    run, _store = env
    payload = _json(run, "--by", "state", "--measure", "count")
    assert payload["missing_dimension"] == 10, payload["missing_dimension"]
    groups = {json.dumps(group["key"], ensure_ascii=False): group["count"]
              for group in payload["groups"]}
    assert groups == {"{\"state\": \"normal\"}": 5, "{\"state\": \"muted\"}": 1,
                      "{\"state\": null}": 10}, groups
    assert sum(groups.values()) == payload["rows"] == 16

    code, out, _err = run("--by", "state", "--measure", "count")
    assert code == 0
    assert "维度取不到值的行：10 条" in out, out
    assert "（该列没有值）" in out, out


def test_len_dimension_echoes_its_bands(env) -> None:
    """`@len` 的边界**回显在表头**，且分段标签按 `[lo,hi)` 给。"""
    run, _store = env
    code, out, err = run("--by", "@len", "--measure", "count")
    assert code == 0, (code, out, err)
    assert "@len(50,200,1000)" in out, out
    assert "[0,50)" in out, out
    payload = _json(run, "--by", "@len", "--measure", "count")
    assert payload["dimensions"][0]["bands"] == [50, 200, 1000]

    payload = _json(run, "--by", "@len:10,100", "--measure", "count")
    assert payload["dimensions"][0]["bands"] == [10, 100]
    # 组键用的是**用户原样写的维度名**（`by` 里那个），分段标签在 value 上
    labels = {group["key"]["@len:10,100"] for group in payload["groups"]}
    assert labels <= {"[0,10)", "[10,100)", "[100,∞)", None}, labels


def test_day_month_and_quarter_labels(env) -> None:
    """时间维度的标签：`@day` = `2026-03-12`、`@month` = `2026-03`、`@quarter` = `2026-Q1`。"""
    run, _store = env
    payload = _json(run, "--by", "@quarter", "--measure", "count")
    quarters = {group["key"]["@quarter"] for group in payload["groups"]}
    assert quarters == {"2024-Q2", "2025-Q2", "2026-Q1", "2026-Q2"}, quarters
    payload = _json(run, "--by", "@month", "--measure", "count")
    assert set(payload["by"]) == {"@month"}
    payload = _json(run, "--by", "@hour", "--measure", "count")
    assert all(isinstance(group["key"]["@hour"], int) for group in payload["groups"])


def test_a_non_numeric_column_cannot_be_a_quantile(env) -> None:
    """`p50:body_text` ⇒ **3**（正文长度请用 `@len`）——红的样子：真的对字符串排序求分位。"""
    run, _store = env
    code, out, err = run("--measure", "p50:body_text")
    assert code == 3, (code, out, err)
    assert "不是数值列" in err and "@len" in err, err


def test_an_unknown_dimension_lists_the_columns(env) -> None:
    """维度不认识 ⇒ 3，消息列出各 kind 的列与可用的特殊维度。"""
    run, _store = env
    code, out, err = run("--by", "nope")
    assert code == 3, (code, out, err)
    assert "不认识" in err and "answer：" in err and "@len" in err, err


def test_the_same_store_and_arguments_twice_give_the_same_bytes(env) -> None:
    """只读 + 可复现：同一份库同一套参数跑两次，输出**逐字节相同**。"""
    run, _store = env
    _code, first, _err = run("--by", "kind", "--measure", "count,p50:like_count")
    _code, second, _err = run("--by", "kind", "--measure", "count,p50:like_count")
    assert first == second


def test_json_is_already_published_as_one_parseable_document(env) -> None:
    """`--json` 只输出 JSON（D-67）：整份 `json.loads` 可解析，且组里没有标签。"""
    run, _store = env
    for extra in ((), ("--by", "kind"), ("--by", "@day,state"),
                  ("--kind", "user", "--measure", "count")):
        payload = _json(run, *extra)
        assert isinstance(payload["rows"], int)
        assert "denominator" in payload and "sampling" in payload
        assert set(payload["denominator"]) >= {"rows", "entity_rows", "content_rows",
                                               "vector_rows", "user_rows", "candidate_rows"}


def test_the_approximation_gate_is_announced_not_silent(env, monkeypatch) -> None:
    """**内存闸**：单组观测值超过上限 ⇒ 退化到 64 桶，且输出里**必须**写出来。"""
    monkeypatch.setattr(agg, "QUANTILE_LIMIT", 2)
    run, _store = env
    code, out, err = run("--kind", "pin", "--measure", "p50:like_count")
    assert code == 0, (code, out, err)
    assert "由 64 桶近似" in out, out
    payload = _json(run, "--kind", "pin", "--measure", "p50:like_count")
    assert payload["approximated"] == {"p50:like_count": 1}


def test_the_group_gate_refuses_rather_than_truncating(env, monkeypatch) -> None:
    """**组数闸**：超过上限 ⇒ **3**，不截断后当全量（截断的"合计"是错的）。"""
    monkeypatch.setattr(agg, "MAX_GROUPS", 2)
    run, _store = env
    code, out, err = run("--by", "author_id")
    assert code == 3, (code, out, err)
    assert "上限 2" in err and "不截断" in err, err
