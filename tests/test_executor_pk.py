"""主码等值 ⇒ `store.get_row` 快路径 —— T4①（01 §6.1 的第 ② 条）。

## 这条判据量的是**回表次数**，不是"get_row 更快了"

01 §2.5 的实测：`answer ⋈ user` 的探测走 `executor.execute`（`user.src_id = k`），
而 `user.src_id` 上没有声明二级索引 ⇒ 每一次探测都退化成**全表扫 1139 行**
⇒ `fetches['user'] = 9112`（8 个作者 × 1139 行）、**201.10 ms**。
同一件事手工做是 8 次 `get_row`（1.45 ms）。缺的不是索引，是"主码等值"这条路径
**根本没有被走**。

所以本文件钉三样东西，缺一条就会变成恒真：

1. **取数动作真的换了**：`ExecResult.action == "pk"`，且 `row_reads == 1`
   （不是"结果对了"——全表扫也能给出对的结果）；
2. **答案逐行不变**（同源对拍）：快路径的行与 `all_rows` 过滤出来的行**逐列相等**；
3. **连接层的读数**：`answer⋈user` 的 `fetches["user"]` 从"探测次数 × 表行数"降到
   **探测次数**，同时**逐行结果相同**、墙钟降一个量级。

## 小表门槛（`executor.PRIMARY_LOOKUP_MIN_ROWS = 16`）

实测翻转点 ≈14 行（`get_row` 0.12 ms vs 顺序扫 0.0085 ms/行，两档行宽都量了）。
小表上一趟扫几行本来就比一次主键查找便宜，所以门槛以下**照旧走规划器**——
答案一样（下面有一条专门钉它），只是没走那条更省的路。

## 红的样子（每条都手工改坏验过，见提交信息）

* 去掉快路径 ⇒ 动作/取数那条红（`action == "scan"`、`row_reads == 40`）；
* 快路径只对**命中**生效、没命中时返回 0 行不判（不看谓词） ⇒ 同源对拍那条红；
* 门槛改成 0 ⇒ 小表那条红（6 行表也走了主键路）；
* 连接层：把 `PRIMARY_LOOKUP_MIN_ROWS` 抬到无穷大（等于没有快路径）⇒
  `fetches["user"]` 从 8 涨到 320、墙钟涨一个数量级。
"""
from __future__ import annotations

import statistics
import time

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore, RowOp
from sentidb.predicate import And, Compare, Not, Or, parse
from sentidb.relational import executor
from sentidb.relational.join import execute_join

ROWS = 40
USERS = 24
AUTHORS = 8
#: 连接那条判据用的规模：要让"探测 × 全表扫"在墙钟上真的拉开一个量级。
JOIN_USERS = 400
JOIN_AUTHORS = 20


def uid(i: int) -> str:
    return f"{i + 1:032x}"


def _store(path, *, rows=ROWS, users=USERS, authors=AUTHORS):
    """`answer.author_id` 只在 `authors` 个作者之间轮转，`user` 表比门槛大（好让快路径生效）。"""
    store = MultiModelStore(path)
    store.create()
    store.put_many([RowOp(EntityKey("user", uid(i)),
                          {"name": f"用户{i}", "follower_count": i})
                    for i in range(users)])
    store.put_many([RowOp(EntityKey("answer", 1000 + i),
                          {"src_id": 1000 + i, "author_id": uid(i % authors),
                           "voteup_count": i * 10, "comment_count": i % 5})
                    for i in range(rows)])
    return store


@pytest.fixture
def store(tmp_path):
    built = _store(tmp_path / "mm")
    yield built
    built.close()


def _by_pk(store, src_id):
    return [row for _key, row in store.all_rows("answer") if row["src_id"] == src_id]


# ---------------------------------------------------------------- 取数动作与同源对拍

def test_a_primary_key_equality_is_fetched_by_one_primary_lookup(store):
    """**核心判据**：动作是 `pk`、`row_reads == 1`，答案与 `all_rows` 过滤**逐行相等**。"""
    node = parse(f"answer.src_id = {1000 + 7}")
    result = executor.execute(store, node)
    assert result.action == "pk", f"主码等值没走主键路：{result.action}（{result.reason}）"
    assert result.choice is None, "主键定位不经过规划器，`choice` 必须是 None"
    assert result.row_reads == 1, (
        f"取数 {result.row_reads} 次；口径：一次 `_row_at` 算一次，主键定位只解析命中那一行")
    assert "主码等值" in result.reason
    assert [row for row in result] == _by_pk(store, 1007), (
        "快路径的行与 `all_rows` 过滤出来的行不一致（同源对拍）")


def test_every_key_agrees_with_the_full_scan_row_by_row(store):
    """把**每一行**都按主码取一遍：40 次快路径，逐行逐列等于全表扫过滤（同源对拍）。"""
    by_scan = {row["src_id"]: row for _key, row in store.all_rows("answer")}
    assert len(by_scan) == ROWS
    for src_id in sorted(by_scan):
        got = executor.execute(store, Compare("answer.src_id", "=", src_id))
        assert got.action == "pk"
        assert list(got) == [by_scan[src_id]], f"src_id={src_id} 的行不一致"


def test_a_missing_key_is_an_empty_answer_and_reads_nothing(store):
    """没有这一行 ⇒ `[]` 且**一次取数都不花**（主键索引说没有就是没有）。"""
    result = executor.execute(store, Compare("answer.src_id", "=", 999999))
    assert result == [] and result.action == "pk"
    assert result.row_reads == 0


def test_a_primary_key_equality_inside_a_conjunction_still_filters(store):
    """合取里的主码等值走快路径，但**其余各支照样判定**（候选窄不窄不许改变答案）。"""
    node = parse("answer.src_id = 1007 and answer.comment_count = 2")
    result = executor.execute(store, node)
    assert result.action == "pk" and result.row_reads == 1
    assert [row["src_id"] for row in result] == [1007]
    # 反方向：同一行但合取支不成立 ⇒ 空（快路径不许把 `_keep` 省掉）
    denied = executor.execute(store, parse("answer.src_id = 1007 and answer.comment_count = 3"))
    assert denied == [] and denied.action == "pk"


def test_an_or_over_the_primary_key_is_not_a_direct_lookup(store):
    """`Or` 底下按一支取候选会**静默少行**——所以它必须还是全表扫。"""
    node = Or((Compare("answer.src_id", "=", 1000), Compare("answer.src_id", "=", 1001)))
    result = executor.execute(store, node)
    assert result.action == "scan", "Or 被当成了一次主键定位"
    assert sorted(row["src_id"] for row in result) == [1000, 1001]
    negated = executor.execute(store, Not(Compare("answer.src_id", "=", 1000)))
    assert negated.action == "scan"
    assert len(negated) == ROWS - 1


def test_a_literal_which_is_not_an_identity_falls_back(tmp_path):
    """`src_id = True` / 字符串空串 不构成身份 ⇒ 退回原路径（该报的错由判定那一层报）。"""
    built = _store(tmp_path / "mm", rows=20)
    try:
        for literal, node in (
                (True, Compare("answer.src_id", "=", True)),
                ("", Compare("answer.src_id", "=", "")),
        ):
            result = executor.execute(built, node)
            assert result.action != "pk", f"{literal!r} 被当成了一次主键定位"
    finally:
        built.close()


# ---------------------------------------------------------------- 小表门槛（既有读数）

def test_a_small_table_keeps_the_old_reading(tmp_path):
    """表小于实测翻转点（`PRIMARY_LOOKUP_MIN_ROWS`）⇒ 照旧走规划器，答案一样。

    这不是"少优化一点"，是**让既有夹具的取数读数不变**：`tests/test_join_exec.py`
    的 6 / 12 / 30 行表钉着"第一步全表扫 6 行"这类读数（那是别的 Task 的契约）。
    """
    built = _store(tmp_path / "mm", rows=6, users=6)
    try:
        assert built.rows_in("answer") < executor.PRIMARY_LOOKUP_MIN_ROWS
        result = executor.execute(built, Compare("answer.src_id", "=", 1003))
        assert result.action != "pk", "小表也走了主键路——门槛没生效"
        assert [row["src_id"] for row in result] == [1003], "门槛以下答案变了"
        # 对照：同一张表上的**非主键**等值也是走规划器，读数口径一致
        assert executor.execute(built, Compare("answer.voteup_count", "=", 30)).action in (
            "index", "scan")
    finally:
        built.close()


def test_the_primary_lookup_still_works_without_the_primary_index(tmp_path):
    """T9-a4（崩溃杀的反面）：快照不拷 `idx-*.btree`，主键定位**仍然工作**（只是慢）。"""
    built = _store(tmp_path / "mm")
    try:
        want = [row for _key, row in built.all_rows("answer") if row["src_id"] == 1009]
        built.drop_indexes_for_test()
        result = executor.execute(built, Compare("answer.src_id", "=", 1009))
        assert result.action == "pk"
        assert [row for row in result] == want, "没有主键索引时主键定位坏了（它是派生结构）"
        assert result.row_reads == built.rows_in("answer") + 1, (
            "口径：无索引时 `get_row` 退化成扫行号表（N 次）+ 解析命中那一行（1 次）")
    finally:
        built.close()


# ---------------------------------------------------------------- 连接层：fetches 与墙钟

def _join_once(store):
    """`answer` 先做基表（估计 5% ⇒ 2 行），`user` 再按作者键逐键探测。

    为什么要给估计：`plan_join` 从**筛后估计最小**的表起（打平优先基表）。
    answer 40 行、user 24 行 ⇒ 不给估计时 user 会先跑，探测就落在 answer 上，
    `fetches['user']` 只剩一次基表扫——那样量不到"逐键探测"这件事。
    """
    started = time.perf_counter()
    result = execute_join(
        store, base="answer", joins=[("user", "author_id", "src_id")],
        where=parse("answer.voteup_count >= 0"),
        selectivity_of=lambda t, *a: 0.05 if t == "answer" else 1.0)
    return (time.perf_counter() - started) * 1000, result


def test_the_join_probe_stops_scanning_the_whole_table(tmp_path, monkeypatch):
    """**T9-a1 / a2 / a5**：`fetches["user"]` 从 `探测数 × 表行数` 降到 `探测数`，
    逐行结果不变，墙钟降一个数量级（两个对照在同一进程里量）。"""
    # 表要大到"探测 × 全表扫"确实把墙钟拉开一个量级：20 个作者 × 400 个用户 =
    # 关掉快路径时 8000 次回表（真库那个 9112 的同形状缩样）。
    built = _store(tmp_path / "mm", rows=200, users=JOIN_USERS, authors=JOIN_AUTHORS)
    try:
        fast_ms, fast = _join_once(built)
        fast_rows = [{key: row[key] for key in row} for row in fast]
        # 对照：把门槛抬到无穷大 = 关掉快路径（等价于这次改动之前的取数动作）
        monkeypatch.setattr(executor, "PRIMARY_LOOKUP_MIN_ROWS", 10 ** 9)
        slow_ms, slow = _join_once(built)
        slow_rows = [{key: row[key] for key in row} for row in slow]
        monkeypatch.undo()

        assert fast.fetches["user"] == JOIN_AUTHORS, (
            f"探测了 {JOIN_AUTHORS} 个作者，`fetches['user']` 应是 {JOIN_AUTHORS}；"
            f"实测 {fast.fetches['user']}")
        assert slow.fetches["user"] == JOIN_AUTHORS * JOIN_USERS, (
            f"对照失效：关掉快路径后应回到 {JOIN_AUTHORS * JOIN_USERS}，"
            f"实测 {slow.fetches['user']}")
        assert fast.fetches["user"] * 10 <= slow.fetches["user"], "回表次数没降一个量级"
        assert fast_rows == slow_rows, "换了取数路径就换了答案（行序或内容）"
        assert len(fast) == 200
        # T9-a5：墙钟（同一进程内两次，快的那次必须小一个量级以上）
        assert fast_ms * 5 <= slow_ms, (
            f"墙钟没降一个量级：快路径 {fast_ms:.2f} ms、关掉之后 {slow_ms:.2f} ms")
    finally:
        built.close()
