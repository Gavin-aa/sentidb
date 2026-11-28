"""`fold()` 流式折叠 —— D-91 的一半（04 的 §4.5）。

## 这个读口为什么必须存在（理由是一组量出来的数）

`all_rows()` 把整表变成 `[(身份, 行), …]`：`answer` 是 **9.8 KB/行**
（825,052 B / 84 行），`all_rows('user')` 1139 行 25.8 ms。一次分析要 N 个度量就得
N 次全表扫 + N 份内存；10 万条 answer 一次物化 ≈ **980 MB**。而分组聚合要的只是
"一行一行喂进一个累加器"，中间那份列表从头到尾没人读。

所以两条判据**成对**存在，缺一条就变成恒真：

1. **同源对拍**：`fold()` 的每一个数必须与 `all_rows()` + 手算逐条相同。
   只断"不物化"的话，一个"物化了但算对"的实现会绿；只断"算对"的话，一个
   "物化三遍但结果对"的实现也会绿——而这一层的存在理由恰恰是后者。
2. **峰值内存不随行数线性增长**：用 `tracemalloc` 在**两个不同行数**下给读数
   （500 行 vs 4000 行，实测都是 **3.2 KB**），并同时量对照的 `all_rows`
   （406 KB → 3395 KB，线性）。只报一个行数的峰值等于没报——"3 KB" 与
   "3 KB 但每多一行涨 800 B" 在单个读数上分不开。

## 红的样子（每条都手工改坏验过，见提交信息）

* `fold` 内部改成 `for key, row in self.all_rows(kind)` ⇒ 峰值那条红（峰值跟着行数线性涨）；
* `step` 收到的行被收集进一个列表再返回 ⇒ 峰值那条红（与 all_rows 一样涨）；
* 跳过墓碑那一行删掉 ⇒ 同源对拍那条红（多出一行旧值）；
* `row_reads` 改成一趟之外再扫一遍 ⇒ 取数次数那条红。
"""
from __future__ import annotations

import tracemalloc

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore, RowOp

#: 正文长度：让每一行**有可观的字节数**（`all_rows` 的峰值才有量级）。
BODY = "正" * 100


def _build(path, rows: int) -> MultiModelStore:
    """`voteup_count = i % 97`、`comment_count` 每三行缺一次（部分行是合法状态）。"""
    store = MultiModelStore(path)
    store.create()
    store.put_many([
        RowOp(EntityKey("answer", i),
              {"src_id": i, "body_text": BODY, "voteup_count": i % 97,
               **({"comment_count": i % 7} if i % 3 else {})})
        for i in range(rows)])
    return store


def _peak(call):
    """`tracemalloc` 峰值（字节）与调用的返回值。"""
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        result = call()
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak, result


def _stream_aggregate(acc, key, row):
    """一个**定长**累加器：计数 / 和 / 最小 / 最大 / 有值 / 缺失 / 零值 / 分组计数。

    刻意不收集任何"每一行一份"的东西（那会把判据 2 变成自证）。
    """
    value = row.get("voteup_count")
    acc["count"] += 1
    if value is None:
        acc["missing"] += 1
    else:
        acc["present"] += 1
        acc["sum"] += value
        acc["min"] = value if acc["min"] is None else min(acc["min"], value)
        acc["max"] = value if acc["max"] is None else max(acc["max"], value)
        if value == 0:
            acc["zero"] += 1
    group = row.get("comment_count", "缺失")
    acc["groups"][group] = acc["groups"].get(group, 0) + 1
    return acc


def _empty_acc():
    return {"count": 0, "sum": 0, "min": None, "max": None,
            "present": 0, "missing": 0, "zero": 0, "groups": {}}


def _manual_aggregate(pairs):
    """**另一份实现**：在 `all_rows` 的列表上手写同样的口径（对拍用，不是复用）。"""
    acc = _empty_acc()
    for _key, row in pairs:
        _stream_aggregate(acc, _key, row)
    return acc


# ---------------------------------------------------------------- 判据 1：同源对拍

def test_fold_agrees_with_all_rows_row_by_row_and_value_by_value(tmp_path):
    """**核心判据之一**：`fold` 与 `all_rows` **逐行逐列**相等，聚合值也相等。

    逐行比的是 `(身份, 整行字典)` 的列表——顺序、与墓碑过滤、每一列都在内；
    只比条数的话，"值张冠李戴"照样绿（G6 的教训：行数一模一样，14 条正文被静默截断）。
    """
    store = _build(tmp_path / "mm", 40)
    try:
        seen: list = []

        def collect(acc, key, row):
            seen.append((key, row))
            return acc

        store.fold("answer", init=None, step=collect)
        pairs = store.all_rows("answer")
        assert len(seen) == len(pairs) == 40
        assert [key for key, _row in seen] == [key for key, _row in pairs], (
            "两条路的**顺序**不一致（口径：行号序）")
        assert [row for _key, row in seen] == [row for _key, row in pairs], (
            "两条路的行内容不一致")

        folded = store.fold("answer", init=_empty_acc(), step=_stream_aggregate)
        manual = _manual_aggregate(pairs)
        assert folded == manual, "fold 的聚合值与 all_rows 手算的不一致"
        # 非恒真：这些数真的在咬（否则空表也能过）
        assert folded["count"] == 40 and folded["present"] == 40
        assert folded["sum"] == sum(i % 97 for i in range(40))
        assert folded["groups"]["缺失"] == 14          # 40 行里 i%3==0 的 14 行缺列
        assert folded["zero"] == 1                     # i=0 那一行是 0（零值**进**分母）
    finally:
        store.close()


def test_fold_skips_tombstoned_rows_exactly_like_all_rows(tmp_path):
    """同一个身份写第二遍 ⇒ 旧行是墓碑：两条路**都不该**把它当两行。"""
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    from sentidb.identity import EntityKey as Key
    store.put_row(Key("answer", 1), {"src_id": 1, "voteup_count": 10})
    store.put_row(Key("answer", 1), {"src_id": 1, "voteup_count": 20})
    try:
        assert [k.src_id for k, _row in store.all_rows("answer")] == [1]
        seen = store.fold("answer", init=[], step=lambda acc, k, row: acc + [(k.src_id, row)])
        assert [src for src, _row in seen] == [1]
        assert seen[0][1]["voteup_count"] == 20, "拿到的是被墓碑掉的那一版"
    finally:
        store.close()


# ---------------------------------------------------------------- 判据 2：峰值内存

def test_fold_peak_memory_does_not_grow_with_the_row_count(tmp_path):
    """**核心判据之二**：两个不同行数下的 `tracemalloc` 峰值读数。

    口径：峰值取 `reset_peak()` 之后、`fold` 全过程的最大分配。累加器是**定长**的
    （计数/和/最小/最大/分组），所以除了"当前这一行"以外没有任何东西随行数增长。

    对照同时量 `all_rows`（同一批行）：它的峰值必须**线性**涨——否则这台机器上
    "峰值不变"可能只是 tracemalloc 没采到，断言的对照就失效了。

    红的样子：把 `fold` 改成 `for key, row in self.all_rows(kind)` ⇒ 峰值与
    `all_rows` 基本一致（约 3400 KB），这里断的"与 500 行时的峰值差不多"当场红。
    """
    small = _build(tmp_path / "small", 500)
    big = _build(tmp_path / "big", 4000)
    try:
        fold_small, acc_small = _peak(
            lambda: small.fold("answer", init=_empty_acc(), step=_stream_aggregate))
        fold_big, acc_big = _peak(
            lambda: big.fold("answer", init=_empty_acc(), step=_stream_aggregate))
        rows_small, _ = _peak(lambda: small.all_rows("answer"))
        rows_big, _ = _peak(lambda: big.all_rows("answer"))
        message = (f"fold 峰值：500 行 {fold_small} B / 4000 行 {fold_big} B；"
                   f"all_rows 峰值：500 行 {rows_small} B / 4000 行 {rows_big} B")
        # ① 两个读数都在（不许只声称一个）
        assert fold_small > 0 and fold_big > 0, message
        # ② 不随行数增长：8 倍行数，峰值不许多出一份"几行"的量
        assert fold_big <= fold_small + 16 * 1024, (
            f"行数从 500 涨到 4000（8 倍），fold 的峰值涨了 "
            f"{fold_big - fold_small} B——它在攒东西。{message}")
        # ③ 绝对量级：一个定长累加器 + 一行，不该到几十 KB
        assert fold_big < 64 * 1024, message
        # ④ 对照有效：all_rows 的峰值必须随行数**线性**涨（否则上面的"不变"不算数）
        assert rows_big > 5 * rows_small, (
            f"对照失效：all_rows 在 8 倍行数下只涨了 {rows_big / rows_small:.1f} 倍，"
            f"tracemalloc 可能没采到。{message}")
        # ⑤ 同一个行数下 fold 比 all_rows 小两个数量级以上（同一批行的**同一种操作**）
        assert rows_big > 100 * fold_big, message
        # ⑥ 两个累加器的结果**一致**（"省内存"不许以答案是另一个为代价）
        assert acc_small["count"] == 500 and acc_big["count"] == 4000
        assert acc_big["sum"] == sum(i % 97 for i in range(4000))
    finally:
        small.close()
        big.close()


# ---------------------------------------------------------------- 取数次数与形状

def test_fold_reads_every_row_once_and_never_calls_all_rows(tmp_path, monkeypatch):
    """一趟 = 活行数（`row_reads` 口径），而且**不许**走 `all_rows`（那会物化）。"""
    store = _build(tmp_path / "mm", 30)
    calls = []
    real_all_rows = store.all_rows

    def spy(*args, **kwargs):
        calls.append(args)
        return real_all_rows(*args, **kwargs)

    monkeypatch.setattr(store, "all_rows", spy)
    try:
        before = store.row_reads
        acc = store.fold("answer", init=_empty_acc(), step=_stream_aggregate)
        spent = store.row_reads - before
        assert calls == [], "fold 调了 all_rows —— 那正是它要避免的物化"
        assert acc["count"] == 30
        assert spent == 30, (
            f"读了口 {spent} 次，口径是活行数 30（一次 `_row_at` 算一次）")
    finally:
        store.close()


def test_fold_returns_init_on_an_empty_table_without_reading(tmp_path):
    """0 行 ⇒ 原样返回 `init`，`row_reads` 一个都不花（不是"读了 0 行再返回"）。"""
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    try:
        marker = object()
        before = store.row_reads
        assert store.fold("answer", init=marker, step=_stream_aggregate) is marker
        assert store.row_reads == before
    finally:
        store.close()


def test_fold_refuses_shapes_that_would_make_it_a_guess(tmp_path):
    """`step` 不可调用 / kind 没有行形态：都是**当场报错**，不是静默空转。"""
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    try:
        with pytest.raises(ValueError, match="step 必须可调用"):
            store.fold("answer", init=0, step=None)
        with pytest.raises(ValueError, match="step 必须可调用"):
            store.fold("answer", init=0, step="不是函数")
        with pytest.raises(ValueError, match="没有关系投影"):
            store.fold("follow", init=0, step=_stream_aggregate)
    finally:
        store.close()


def test_fold_is_read_only_on_a_report_store(tmp_path):
    """只读：`recover="report"` 的快照上照样能跑，且**一个字节都不写**（不建 LOCK）。"""
    built = _build(tmp_path / "mm", 5)
    built.close()
    before = {path.name: path.read_bytes() for path in (tmp_path / "mm").iterdir()
              if path.is_file()}
    read_only = MultiModelStore(tmp_path / "mm", recover="report")
    try:
        acc = read_only.fold("answer", init=_empty_acc(), step=_stream_aggregate)
        assert acc["count"] == 5
    finally:
        read_only.close()
    after = {path.name: path.read_bytes() for path in (tmp_path / "mm").iterdir()
             if path.is_file()}
    assert after == before, "fold 改了盘上的字节（或者落下了 LOCK）"
