"""区间节点 `Between` + 类型族守卫 —— T4②/T4③（01 §6.2 / §6.3 的引擎侧）。

## ② 为什么语言里需要一个区间节点

01 §2.6 的实测：时间窗只能写成两个 `Compare` 的 `And`，而执行器的下推只从顶层合取里
取**一支** ⇒ 同一个窗口因为**用户写谓词的顺序不同**得到 `row_reads = 58 / 29`，
而正确做法（一个完整区间）是 **3**。代价取决于用户怎么写谓词，在任何口径下都不能接受。

修法两层，缺一层就只做了一半：

* `predicate.Between(field, low, high)`：左闭右开，与 `scan_index(low, high)` 逐字同义；
* 执行器的**同一列多支取交集**（`executor._merged_pushdown`）：于是
  `And((>=lo), (<hi))` 这种既有写法也变成**一个**区间，与 `Between` 同价。

本文件的承重判据是：**三组排列（两条比较的正反顺序 + `Between`）在同一个窗口上
跑出同一个 `row_reads`**，而且那个数等于窗口内行数（不是"两支里较紧的那一支"）。
为了让判据真的咬得住，夹具的窗口特意选了**两支都在咬**的形状（见 `LO` / `HI`）。

## ③ 类型族：不许静默空集

`scan_index("answer", "voteup_count", "100")` 曾经返回 **0 行且不报错**（整数 `100`
是有行的）。CLI 的旗标值一律是字符串 ⇒ 任何"把参数直接交给 scan_index"的实现都会在
**不报错**的情况下给出空集，而空集看起来像"这一列没有这些值"。现在的口径：
**结果为空时**回头问一句"端点与这一列存的值在同一个类型族里吗"，不在 ⇒ 当场报错。

## 红的样子（每条都手工改坏验过，见提交信息）

* 去掉 `_merged_pushdown`（只按第一支取候选）⇒ 三排列那条红（`LO` 那支读 15、
  `HI` 那支读 25，而正确是 10；交换顺序还会在 15/25 之间跳）；
* `Between` 只按 `low` 取候选 ⇒ 边界那条红（多算/少算一行）；
* `Between` 两端都当闭区间 ⇒ 边界那条红（`HI` 那一行被算进来）；
* 去掉类型族守卫 ⇒ ③ 那条红（`[]` 而不是报错）。
"""
from __future__ import annotations

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore, RowOp
from sentidb.predicate import And, Between, Compare, Not, Or, parse
from sentidb.relational import executor
from sentidb.relational.translate import to_sql

#: `answer.created_at = BASE + i*STEP`（i ∈ [0, 30)）⇒ 1000, 1010, …, 1290。
BASE, STEP, ROWS = 1000, 10, 30
#: 窗口 `[1150, 1250)`：窗口内 **10** 行；`>= 1150` 单独是 **15** 行、
#: `< 1250` 单独是 **25** 行 —— 两支都在咬，所以"取一支"与"取交集"读数必然不同。
LO, HI = 1150, 1250


def _window(expr):
    """这一行在不在窗口里（**手写**，不复用被测代码）。"""
    return LO <= expr < HI


@pytest.fixture
def store(tmp_path):
    built = MultiModelStore(tmp_path / "mm")
    built.create()
    built.put_many([RowOp(EntityKey("answer", 1000 + i),
                          {"src_id": 1000 + i, "created_at": BASE + i * STEP,
                           "body_text": f"Q{i}", "voteup_count": i * 10,
                           "comment_count": i % 5})
                    for i in range(ROWS)])
    yield built
    built.close()


def _ids(result):
    return [row["src_id"] for row in result]


def _by_hand(store):
    """**另一份实现**：`all_rows` + 手写窗口判定（对拍用，不复用执行器）。"""
    return [row["src_id"] for _key, row in store.all_rows("answer")
            if _window(row["created_at"])]


# ---------------------------------------------------------------- ② 三排列同一个数

def test_three_arrangements_of_the_same_window_read_the_same_number(store):
    """**承重判据**：`Between` / `And((>=lo),(<hi))` / `And((<hi),(>=lo))` 三组排列
    跑出同一个 `row_reads`，且那个数**等于窗口内行数**（不是某一支的行数）。"""
    ge = Compare("answer.created_at", ">=", LO)
    lt = Compare("answer.created_at", "<", HI)
    arrangements = [
        ("Between", Between("answer.created_at", LO, HI)),
        ("And(>= , <)", And((ge, lt))),
        ("And(< , >=)", And((lt, ge))),
    ]
    readings = {}
    for label, node in arrangements:
        result = executor.execute(store, node)
        assert result.action == "index", f"{label} 没走索引：{result.action}（{result.reason}）"
        readings[label] = result.row_reads
        assert _ids(result) == _by_hand(store), f"{label} 的行集不对（同源对拍）"
    assert len(set(readings.values())) == 1, (
        f"三组排列的取数次数不一样：{readings}——代价取决于用户写谓词的顺序")
    assert readings["Between"] == sum(1 for i in range(ROWS) if _window(BASE + i * STEP)) == 10, (
        f"窗口内 10 行，而取数读了 {readings['Between']} 行：区间没有合并（只取了一支）")

    # 反面读数：只取一支会读多少（证明上面的 10 真的是**交集**，不是碰巧）
    upper_only = executor.execute(store, Compare("answer.created_at", ">=", LO))
    lower_only = executor.execute(store, Compare("answer.created_at", "<", HI))
    assert upper_only.row_reads == 15, upper_only.row_reads
    assert lower_only.row_reads == 25, lower_only.row_reads
    assert readings["Between"] < min(15, 25)


def test_the_boundary_is_left_closed_and_right_open(store):
    """`[lo, hi)` 的开闭：`created_at == LO` 在窗口里、`== HI` 不在（与 `scan_index` 同义）。

    红的样子：`Between` 两端都当闭区间 ⇒ 多一行（1290 那种"整点"行是这类错唯一的现场）。
    """
    node = Between("answer.created_at", LO, HI)
    result = executor.execute(store, node)
    ids = _ids(result)
    # 取数次数也要对：闭区间的下推会多读 `HI` 那一行（答案由 `_keep` 兜住，
    # 所以只看行集的话这条判据抓不住"端点开闭搞错"——01 §4.1 的 T9-b3 就栽在这里）。
    assert result.row_reads == 10, (
        f"窗口里 10 行，取数读了 {result.row_reads} 行——有一端开闭搞错了")
    assert min(ids) == 1015, "下界那一行（created_at == LO）被漏掉了"
    assert 1025 not in ids, "上界那一行（created_at == HI）被算进来了"
    assert ids == [row["src_id"] for _key, row in
                   store.scan_index("answer", "created_at", LO, HI)], (
        "`Between` 与 `scan_index(low, high)` 给的不是同一批行（语义必须逐字相同）")


def test_an_open_ended_between_equals_the_comparison(store):
    """`Between(field, low, None)` 是**无上界**，与 `>= low` 同义（含取数次数）。"""
    bounded = executor.execute(store, Between("answer.created_at", LO, None))
    compared = executor.execute(store, Compare("answer.created_at", ">=", LO))
    assert _ids(bounded) == _ids(compared) == _by_hand(store) + [
        row["src_id"] for _key, row in store.all_rows("answer")
        if row["created_at"] >= HI]
    assert bounded.row_reads == compared.row_reads == 15


def test_a_contradictory_between_is_an_empty_answer_not_an_error(store):
    """端点互相矛盾是一个**合法输入**（答案为空），不是用法错误——不许变成异常。"""
    result = executor.execute(store, Between("answer.created_at", HI, LO))
    assert result == [], "矛盾区间给了非空结果"
    # 与"两条比较的合取"同答案（那条路现在也是空交集 ⇒ 退回全表扫）
    conjunction = executor.execute(store, And((
        Compare("answer.created_at", ">=", HI),
        Compare("answer.created_at", "<", LO))))
    assert conjunction == []


def test_between_under_or_or_not_never_narrows_the_candidates(store):
    """`Or` / `Not` 底下没有"对命中行必然为真"的一支 ⇒ 一律全表扫，答案照旧要对。"""
    between = Between("answer.created_at", LO, HI)
    outside = Compare("answer.created_at", ">=", 1280)
    either = executor.execute(store, Or((between, outside)))
    assert either.action == "scan"
    assert sorted(_ids(either)) == sorted(
        _by_hand(store) + [row["src_id"] for _key, row in store.all_rows("answer")
                           if row["created_at"] >= 1280])
    negated = executor.execute(store, Not(between))
    assert negated.action == "scan"
    assert len(negated) == ROWS - 10


def test_between_agrees_with_sqlite_row_by_row(store):
    """**同源对拍**（与 oracle）：`Between` 的行 == SQLite 对等价合取的答案。

    真值来自 `tests/test_oracle.py` 的 `SqliteOracle`（另一个进程里的 SQLite 自己算），
    不复用执行器一行。
    """
    from test_oracle import SqliteOracle

    oracle = SqliteOracle.from_store(store)
    try:
        node = Between("answer.created_at", LO, HI)
        got = sorted(_ids(executor.execute(store, node)))
        want = sorted(oracle.query(node.to_text()))       # `to_text` 就是等价的合取写法
        assert want, "oracle 自己就是空结果——这条判据会变成空对空"
        assert got == want
    finally:
        oracle.close()


def test_translate_renders_a_between_as_parameterised_sql():
    """`translate.to_sql` 必须也认它（否则又回到"渲染得出来、执行不了"的 ⑨ 号病）。"""
    sql, params = to_sql(Between("answers.created_at", LO, HI), {"answers": "a"})
    assert sql == "a.created_at >= ? AND a.created_at < ?"
    assert params == [LO, HI]
    assert str(LO) not in sql and str(HI) not in sql, "端点被拼进 SQL 文本了（注入面）"
    opened, opened_params = to_sql(Between("answers.created_at", LO, None), {})
    assert opened == "answers.created_at >= ?" and opened_params == [LO]
    # 作为子表达式时由父节点包一层括号（与其它节点同一条括号规则）
    nested, nested_params = to_sql(
        And((Between("answers.created_at", LO, HI),
             Compare("answers.voteup_count", ">", 3))), {"answers": "a"})
    assert nested == ("(a.created_at >= ? AND a.created_at < ?) "
                      "AND (a.voteup_count > ?)")
    assert nested_params == [LO, HI, 3]


def test_the_memory_path_evaluates_a_between_like_the_conjunction():
    """`Between.evaluate` 与等价合取在内存路径上逐行相同（两条后端不许分家）。"""
    from sentidb import predicate as P

    saved = dict(P._EXTRA_FIELDS)
    try:
        P.register_fields({"demo.n": (lambda row: row["n"], "number")})
        node = Between("demo.n", LO, HI)
        conjunction = And((Compare("demo.n", ">=", LO), Compare("demo.n", "<", HI)))
        for value in (LO - STEP, LO, 1200, HI - 1, HI, HI + STEP):
            row = {"n": value}
            assert node.evaluate(row, None) == conjunction.evaluate(row, None), value
        assert node.evaluate({"n": LO}, None) is True
        assert node.evaluate({"n": HI}, None) is False
    finally:
        P._EXTRA_FIELDS.clear()
        P._EXTRA_FIELDS.update(saved)


# ---------------------------------------------------------------- ③ 类型族：不许静默空集

def test_a_string_endpoint_on_an_integer_column_is_refused(store):
    """**T4③ 的现场**：`scan_index('answer','voteup_count','100')` 曾经 0 行且不报错。"""
    with pytest.raises(ValueError, match="类型族") as caught:
        store.scan_index("answer", "voteup_count", "100")
    message = str(caught.value)
    assert "voteup_count" in message and "int" in message and "text" in message, message
    # 上界写错也一样（两端都不许静默给空集）；这一档由**既有的**"两端之间比族"
    # 那道闸先接住，报错同样是明说的（不是空集）。
    with pytest.raises(ValueError, match="类型不一样|类型族"):
        store.scan_index("answer", "voteup_count", 100, "200")
    # 同一个错误从执行器那一侧也撞得到：字符串端点给不出索引区间 ⇒ 全表扫 ⇒
    # `_matches` 的区间比较当场报中文（不是静默空集，也不是 traceback）。
    with pytest.raises(ValueError, match="区间比较做不了|类型族"):
        executor.execute(store, Between("answer.voteup_count", "100", "200"))


def test_the_integer_endpoint_still_returns_the_expected_rows(store):
    """正对照：整数端点的读数一个字没变（本次改动只加"空结果时的类型族检查"）。"""
    got = [key.src_id for key, _row in store.scan_index("answer", "voteup_count", 100)]
    want = [row["src_id"] for _key, row in store.all_rows("answer")
            if row["voteup_count"] >= 100]
    assert got == want and got, "整数端点这条路被改坏了（它本来是好的）"


def test_a_text_column_with_text_endpoints_is_not_refused(store):
    """文本列 + 文本端点：**真的没有这些值**，返回空集，不许乱报错。"""
    assert store.scan_index("answer", "body_text", "ZZZ") == []
    assert store.scan_index("answer", "body_text", "0000", "0001") == []


def test_an_integer_endpoint_on_a_text_column_is_refused(store):
    """反方向：文本列上给整数端点 ⇒ 同样是两个族，空结果要说清是类型问题。"""
    with pytest.raises(ValueError, match="类型族"):
        store.scan_index("answer", "body_text", 5, 6)


def test_an_empty_table_and_an_all_null_column_are_not_refused(tmp_path):
    """没有值 = "真的没有可比的列族"：空表与全空列都该返回空集，而不是猜一个报错。"""
    empty = MultiModelStore(tmp_path / "empty")
    empty.create()
    try:
        assert empty.scan_index("answer", "voteup_count", "100") == []
    finally:
        empty.close()

    custom = MultiModelStore(tmp_path / "custom")
    custom.create(schema={"answer": ("src_id", "alpha")}, indexes={"answer": ("alpha",)})
    try:
        custom.put_many([RowOp(EntityKey("answer", i), {"src_id": i}) for i in range(5)])
        assert custom.scan_index("answer", "alpha", "100") == [], "全空列被当成类型错误"
    finally:
        custom.close()


def test_an_empty_interval_is_not_refused(store):
    """`low == high` 是**显式的空区间**（`scan_index` 的既有契约），不许被类型检查搅黄。"""
    assert store.scan_index("answer", "voteup_count", 100, 100) == []
