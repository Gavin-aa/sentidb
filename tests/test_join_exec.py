"""连接真执行（Task 11）。

被测的是 `relational/join.execute_join`——**消费谓词 AST** 的那一版：
每张表的取数走 `relational/executor.execute`，连接自己做。

## 四条判据，每条先问一句"什么样的错误实现也能让它通过？"

1. **与 SQLite oracle 逐行相同**（三表 × 四种选择性 × 四种谓词）。真值是**另一个
   进程里的 SQLite** 自己算的（`_JoinOracle`：行从 `all_rows` 倒进去，SQL 手写），
   不复用被测代码一行——拿自己的另一条路当真值只能证明"两条路一样错"。
   每条都先断 `assert want`：**空对空是恒真**（G105 的教训）。
2. **不为估而数**：同一个连接跑两遍，两次的取数增量必须**相等**
   （比较的是**同一种操作**——同一份 `row_reads` 计数器、同一个 `execute_join` 调用），
   且 `assert calls` 防空转。**另加一条**：估计的**返回值**真的决定了连接顺序——
   少了这一条，一个"调了估计函数、然后把返回值扔掉"的实现照样过第 2 条。
3. **连接顺序改变取数**：把 `plan_join` 换成固定顺序，断**表→次数**这份读数真的换了人。
   只断"顺序字符串变了"是恒真的（顺序变了，报告当然跟着变）。
4. **谓词下推**：第一步的取数次数**小于该表全表行数**，并且恰好等于 oracle 数出来的
   命中行数——不是"估计行数小于全表行数"那种文字。

## 夹具的口径（读数连口径一起写，spec §11 第 6 条）

`user` 12 行、`question` 6 行、`answer` 30 行；`answer.voteup_count = i*10`、
`comment_count = i % 5`、`author_id = uid(i % 10)`（**最后两个用户没有回答**）、
`question_id = 3001 + i % 6`。i ∈ [0, 30)。
"""
from __future__ import annotations

import sqlite3

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import DEFAULT_SCHEMA, MultiModelStore
from sentidb.predicate import Compare, Or, parse
from sentidb.relational import join
from sentidb.relational.join import execute_join, plan_join

USERS = 12
QUESTIONS = 6
ANSWERS = 30
#: 最后这两个用户**一条回答都没有**：空左集不该去扫右表（`fetches` 上是 0）。
NO_ANSWER_USERS = 2

#: 三表连接。读作"把 `user` 接进来，靠 `user.src_id = answer.author_id`"。
JOINS = [("user", "author_id", "src_id"), ("question", "question_id", "src_id")]


def uid(i: int) -> str:
    return f"{i + 1:032x}"


def _fixed_plan(order):
    """把 `plan_join` 换成**固定顺序**（判据 3 用：换掉规划器，取数是不是跟着换）。

    只造顺序与 `on`，`est_rows` 填 0：这一条判据量的是**取数**，不是估计。
    """

    def fake(base, joins, *, n_rows, selectivity=1.0, pushed=None, columns=None):
        steps, resolved = [], []
        for table in order:
            on = None
            if resolved:
                on = join._edge_to(table, resolved, joins, columns)
                assert on is not None, f"{order} 不是一条连得通的顺序：{table} 接不上"
            steps.append(join.JoinStep(table, on, 0, ()))
            resolved.append(table)
        return join.JoinPlan(tuple(steps), "固定顺序（判据用）")

    return fake


class _JoinOracle:
    """三表连接的真值源：**SQLite 自己算**。

    行从 `store.all_rows` 倒进去（事实来源），**不调被测执行器**；建表时**不声明列类型**
    （BLOB 亲和，值原样参与比较）。WHERE 片段是**手写的 SQL 文本**——
    让被测的那份 AST 渲染器去生成它，对拍就退化成"两条路一样错"。
    """

    def __init__(self, store) -> None:
        self._con = sqlite3.connect(":memory:")
        for kind in ("answer", "user", "question"):
            rows = [row for _key, row in store.all_rows(kind)]
            columns = ["src_id"]
            for row in rows:
                for name in row:
                    if name not in columns:
                        columns.append(name)
            quoted = ", ".join(f'"{c}"' for c in columns)
            self._con.execute(f'DROP TABLE IF EXISTS "{kind}"')
            self._con.execute(f'CREATE TABLE "{kind}" ({quoted})')
            marks = ", ".join("?" for _ in columns)
            for row in rows:
                self._con.execute(
                    f'INSERT INTO "{kind}" ({quoted}) VALUES ({marks})',
                    [row.get(c) for c in columns])
        self._con.commit()

    def query(self, where_sql: str, params=()) -> list:
        sql = ('SELECT a."src_id" FROM "answer" a '
               'JOIN "user" u ON u."src_id" = a."author_id" '
               'JOIN "question" q ON q."src_id" = a."question_id" '
               f'WHERE {where_sql}')
        return sorted(row[0] for row in self._con.execute(sql, params))

    def close(self) -> None:
        self._con.close()


@pytest.fixture
def world(tmp_path):
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    for i in range(USERS):
        s.put_row(EntityKey("user", uid(i)),
                  {"name": f"用户{i}", "headline": f"签名{i}",
                   "follower_count": i * 3,
                   "answer_count": 1 if i < USERS - NO_ANSWER_USERS else 0})
    for i in range(QUESTIONS):
        s.put_row(EntityKey("question", 3001 + i),
                  {"title": f"问题{i}", "created_at": i})
    for i in range(ANSWERS):
        s.put_row(EntityKey("answer", 1000 + i),
                  {"author_id": uid(i % (USERS - NO_ANSWER_USERS)),
                   "question_id": 3001 + (i % QUESTIONS),
                   "body_text": f"正文 {i}",
                   "voteup_count": i * 10,
                   "comment_count": i % 5,
                   "created_at": i})
    oracle = _JoinOracle(s)
    yield s, oracle
    s.close()
    oracle.close()


def ids(result) -> list:
    return sorted(row["answer.src_id"] for row in result)


# ---------------------------------------------------------------- 判据 1：oracle 逐行对拍

#: `(手写的 SQL 片段, 谓词 AST 文本)`——**两套各写一遍**是有意的：
#: 让 oracle 用被测代码的渲染器生成 SQL，对拍就不再是独立真值。
CASES = [
    ('a."voteup_count" > 100', "answer.voteup_count > 100"),
    ('a."comment_count" = 0', "answer.comment_count = 0"),
    ('a."voteup_count" > 100 AND a."comment_count" = 0',
     "answer.voteup_count > 100 and answer.comment_count = 0"),
    ('a."voteup_count" > 250 OR a."comment_count" = 0',
     "answer.voteup_count > 250 or answer.comment_count = 0"),
]

SELECTIVITIES = [0.01, 0.1, 0.5, 1.0]


@pytest.mark.parametrize("sel", SELECTIVITIES)
@pytest.mark.parametrize("sql,expr", CASES)
def test_it_agrees_with_sqlite_oracle_row_by_row(world, sel, sql, expr):
    """三表连接 × 四种选择性 × 四种谓词，**逐行相同**，且**结果非空**。

    "结果非空"是判据的一部分：两个空列表相等是恒真，而本仓库为此栽过三次
    （G105 的区间端点、G109 的 CSR、G113 的 kill）。四种选择性**不许改变答案**：
    估计是给规划器用的，不是给结果用的。
    """
    s, oracle = world
    want = oracle.query(sql)
    assert want, f"{expr} 在夹具里一条都不命中——判据当场空转"
    got = ids(execute_join(s, base="answer", joins=JOINS, where=parse(expr),
                           selectivity_of=lambda *a: sel))
    assert got == want, f"{expr}（selectivity={sel}）：自研连接器与 SQLite 不一致"


def test_the_or_predicate_is_not_refused_like_the_sqlite_version_did(world):
    """顶层 `OR` **不再被拒**（G115 推论 1：别把 `Or`/`Not` 又拒回去）。

    线 4 那一版（`sqlite_join.py`）见到顶层 `OR` 当场报错；自研这一版收 AST，
    `Or`/`Not` 由 `executor` 逐行判定。这条断的是**它真的执行了**，
    而且**只靠第二支成立的那些行在结果里**——只断"不抛异常"的话，
    一个"把 OR 当第一支处理"的实现照样过（那是静默少返回行）。
    """
    s, oracle = world
    expr = "answer.voteup_count > 250 or answer.comment_count = 0"
    got = ids(execute_join(s, base="answer", joins=JOINS, where=parse(expr)))
    assert got == oracle.query(
        'a."voteup_count" > 250 OR a."comment_count" = 0')
    first_branch = set(oracle.query('a."voteup_count" > 250'))
    second_only = [i for i in got if i not in first_branch]
    assert second_only, "只靠第二支成立的行一条都没有——这条判据量不到'OR 真的被求值了'"
    # `Not` 同理（`not` 的补集不是任何单列区间）
    assert ids(execute_join(s, base="answer", joins=JOINS,
                            where=parse("not answer.comment_count = 0"))) == \
        oracle.query('NOT (a."comment_count" = 0)')


# ---------------------------------------------------------------- 判据 2：不为估而数

def test_it_never_counts_rows_to_estimate(world):
    """**判据是"两次同一种操作的增量相等"，不是"某个数小于某个数"。**

    做法：同一个连接跑两遍——第一遍让 `selectivity_of` 返回估计值，
    第二遍让 `selectivity_of` 用一个**必须先去数**的实现（它自己读行）。
    两者相减必须恰好是"连接自己"的开销，而**连接自身的取数不许变**
    （`row_reads` 是同一个计数器，两次是同一个调用，所以两边**同源**）。

    计划原文那条 `assert spent <= len(rows) + 3` 两边量的不是同一个量
    （一边"读了多少行"、一边"返回了多少行"），而且**可能恒真**
    （一个"外层表只读一遍、结果就是它"的实现 `spent == len(rows)` 照样过）。见 G116。
    """
    s, _ = world
    where = parse("answer.voteup_count > 100")
    a0 = s.row_reads
    execute_join(s, base="answer", joins=JOINS, where=where,
                 selectivity_of=lambda *a: 0.1)
    own = s.row_reads - a0                      # 连接**自己**的取数

    calls: list = []

    def counting(table, column, op, value):
        calls.append((table, column, op, value))   # "必须先去数"的那一步（真的实现会读行）
        return 0.1

    a1 = s.row_reads
    execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=counting)
    assert s.row_reads - a1 == own, "估计路径自己读了行——它是在数，不是在估"
    assert calls, "估计函数一次都没被调用——这条判据没量到东西"


def test_the_estimate_really_decides_the_order(world):
    """**估计的返回值真的被用了**——只断"两次增量相等"是不够的。

    一个"调了 `selectivity_of`、然后把返回值扔掉"的实现照样能让上面那条通过
    （`calls` 非空、两次取数也相等，因为它压根没用估计）。这里断的是**两个具体顺序**：
    把 `answer` 估成 5% 时它必须打头，全按 1.0 估时起点必须是那张 6 行的小表
    （不是"两者不相等"——那对一个恒返回常数的实现也是真的）。
    """
    s, _ = world
    where = parse("answer.voteup_count > 100")
    lo = execute_join(s, base="answer", joins=JOINS, where=where,
                      selectivity_of=lambda t, *a: 0.05 if t == "answer" else 1.0)
    hi = execute_join(s, base="answer", joins=JOINS, where=where,
                      selectivity_of=lambda *a: 1.0)
    assert lo.order[0] == "answer", "`answer` 被估成 5%，第一步却不是它——估计没被用上"
    assert hi.order[0] == "question", "全按 1.0 估时起点该是 6 行的小表（口径：行数最小）"
    assert lo.fetches != hi.fetches
    assert ids(lo) == ids(hi), "换了估计就换了答案——估计不该影响结果"


# ---------------------------------------------------------------- 判据 3：顺序真的决定取数

def test_the_join_order_changes_what_is_actually_read(world, monkeypatch):
    """**把 `plan_join` 换成固定顺序，取数次数随之改变。**

    断的是**表→次数**这份读数真的换了人（不是"顺序字符串变了"——那是恒真的）。
    具体的数不写死：逐键探测读多少取决于探测策略，而"顺序决定了读什么"才是判据。
    两个方向都断，免得"次数只是被换了个位置"（`fetches` 是按表索引的字典，
    单纯换顺序不会让它不相等）。
    """
    s, _ = world
    where = parse("answer.voteup_count > 100")
    est = lambda t, *a: 0.05 if t == "answer" else 1.0

    greedy = execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=est)
    monkeypatch.setattr(join, "plan_join", _fixed_plan(["user", "answer", "question"]))
    forced = execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=est)

    assert greedy.order == ("answer", "question", "user")
    assert forced.order == ("user", "answer", "question"), "换掉的规划器没被执行"
    assert greedy.order != forced.order, "夹具前提：两条顺序必须真的不同"
    assert greedy.fetches != forced.fetches, "换了连接顺序，取数次数一个都没变"
    assert forced.fetches["user"] < greedy.fetches["user"], (
        "把 12 行的 user 放到第一步之后，读它反而没变少——顺序没有决定取数")
    assert forced.fetches["answer"] > greedy.fetches["answer"], (
        "answer 不再是第一步、要按 user 的键逐键探测，读它反而没变多——同上")
    assert ids(greedy) == ids(forced), "换了顺序就换了答案——那是实现错了，不是顺序问题"


def test_the_result_reports_the_plan_it_actually_used(world):
    """`order` / `fetches` / `plan` 三个读数**互相对得上**（不是各报一份）。

    ⚠️ **2026-10-02：这条用例原来有三条恒真断言** ✗ —— 评审点名的正是它，读完
    `join.py` 核实下来**确实是三条** ✓：

        JoinResult.__init__:  self.order = tuple(step.table for step in plan.steps)
        execute_join:         fetches = {t: 0 for t in order}
        JoinResult.__init__:  self.row_reads = sum(self.fetches.values())

    原来那三条（`order == tuple(...)` / `set(fetches) == set(order)` /
    `row_reads == sum(...)`）**逐字就是把构造函数里的表达式重写一遍** ✗ ⇒
    把实现改坏也不会红 ✗。**恒真断言最坏的地方不是"没用"，是"看起来像测过了"** ✗。

    `row_reads` 由 `fetches` 求和得到是**有意的**（G111：两个计数器迟早对不上 ✓）
    —— 所以这里**不该**去"再算一遍那个和" ✗，而该拿**另一个来源**跟它闭合 ✓：
    存储层自己的计数器 `store.row_reads` 的增量 ✓（这个写法本文件 212-225 行就在用 ✓）。

    ## 顺带记一个**真实的洞** ✗（原来那三条让它看不出来）

    `fetches` 的**键**是从 `order` 初始化的 ✓ ⇒ "执行器读了一张计划里没有的表"
    **根本不会出现在读数里** ✗ —— 下面这两条也**测不到那个方向** ✗。
    要测得多加一个独立的表级计数器 ✓；这里如实记下，不假装覆盖到了 ✗。
    """
    s, _ = world
    before = s.row_reads
    result = execute_join(s, base="answer", joins=JOINS,
                          where=parse("answer.voteup_count > 100"))
    after = s.row_reads
    # ① 计划覆盖的正是参与连接的那几张表（少一张/多一张都会红 ✓）
    assert set(result.order) == {table for table, _, _ in JOINS} | {"answer"}
    assert len(result.order) == 3, "三表连接 ⇒ 三步；步数对不上说明有表被漏了或重了"
    # ② 报告的取数次数与**存储层自己的计数器**闭合（两个独立来源 ✓）
    assert result.row_reads == after - before, (
        f"报告取了 {result.row_reads} 行，而存储层计数器说这期间读了 "
        f"{after - before} 行——两个来源必须闭合")
    assert result.row_reads > 0, "一次三表连接不可能一行都没读"
    assert "连接顺序：" in result.plan.reason


# ---------------------------------------------------------------- 判据 4：下推

def test_the_predicate_is_pushed_before_the_join(world):
    """**第一步的取数次数 < 该表全表行数**，且恰好等于 oracle 数出来的命中行数。

    计划原文要求断"第一步的**估计行数** < 全表行数"——那是文字（`est_rows` 是可以
    随手写小的数）。这里断的是**真的读了多少行**，并且拿 oracle 的命中数当那个数：
    下推的意义就是"只把满足谓词的行取出来"，所以这三个数必须闭合。

    同一张表**同一种操作**的两个读数一起报（`row_reads` 的增量）：下推 19 / 不下推 30。
    """
    s, oracle = world
    est = lambda t, *a: 0.05 if t == "answer" else 1.0
    expr = "answer.voteup_count > 100"
    want = oracle.query('a."voteup_count" > 100')
    assert want, "夹具前提：这条谓词必须真的筛掉一些行"

    pushed = execute_join(s, base="answer", joins=JOINS, where=parse(expr),
                          selectivity_of=est)
    plain = execute_join(s, base="answer", joins=JOINS, where=None, selectivity_of=est)
    assert pushed.order[0] == "answer"
    assert pushed.fetches["answer"] < s.rows_in("answer") == 30, "第一步读了整张表——谓词没下推"
    assert pushed.fetches["answer"] == len(want) == 19, (
        f"下推后的取数应当恰好是命中行数（oracle 数出来 {len(want)} 行）")
    assert plain.fetches["answer"] == 30, (
        "不加谓词时 `answer` 那一步读满 30 行（口径：6 个问题键 × 每个键命中 5 条）——"
        "同一个计数器的另一种读数，两个数才可比")
    assert ids(pushed) == want != ids(plain), "不下推与下推的结果不同——这条谓词真的在筛"
    first = pushed.plan.steps[0]
    assert first.table == "answer" and first.pushed == (expr,), (
        "计划里看不见那条谓词被压在哪一步——'下推生效了吗'就只能靠猜")


# ---------------------------------------------------------------- 取数动作的两条正面读数

def test_an_indexed_join_key_probes_instead_of_rescanning(world):
    """打在有索引的连接键上的探测**只读命中的行**（这是"索引嵌套循环"的全部内容）。

    口径：`question.src_id = 3001` 先筛出 1 个问题（`questions` 上没有声明索引 ⇒
    那一步是全表扫 6 行），再按它的 `src_id` 去 `answer.question_id` 上探测——
    **答案是 5 行，就只读 5 行**，而不是把 30 行读一遍再筛。
    那 5 个 id 是手算的：`question_id = 3001 + i % 6` ⇒ i ∈ {0, 6, 12, 18, 24}。
    """
    s, _ = world
    got = execute_join(s, base="question", joins=[("answer", "src_id", "question_id")],
                       where=parse("question.src_id = 3001"))
    assert got.order == ("question", "answer")
    assert got.fetches["question"] == 6, "第一步是全表扫（questions 上没有声明二级索引）"
    assert got.fetches["answer"] == 5 < s.rows_in("answer") == 30
    assert sorted(row["answer.src_id"] for row in got) == [1000, 1006, 1012, 1018, 1024]


def test_an_empty_left_side_reads_nothing_from_the_right(world):
    """左集为空时**一行都不读右表**（`fetches` 上是 0）——不是"读了再发现连不上"。"""
    s, _ = world
    # `question.src_id = 99999` 一条都不命中 ⇒ 右表不该被碰
    got = execute_join(s, base="question", joins=[("answer", "src_id", "question_id")],
                       where=parse("question.src_id = 99999"))
    assert list(got) == []
    assert got.fetches["question"] == 6 and got.fetches["answer"] == 0


# ---------------------------------------------------------------- 谓词：别名、跨表、坏输入

def test_an_alias_is_translated_before_the_executor_sees_it(world):
    """`aliases` 在**推进执行器之前**就翻译掉：两条路给出同一批 id 与同一份读数。"""
    s, _ = world
    expr = "answer.voteup_count > 100"
    direct = execute_join(s, base="answer", joins=JOINS, where=parse(expr))
    aliased = execute_join(s, base="answer", joins=JOINS, where=parse("a.voteup_count > 100"),
                           aliases={"a": "answer"})
    assert ids(aliased) == ids(direct)
    assert aliased.fetches == direct.fetches and aliased.order == direct.order
    with pytest.raises(ValueError, match="不参与这次连接"):
        execute_join(s, base="answer", joins=JOINS, where=parse("a.voteup_count > 100"),
                     aliases={"a": "article"})
    with pytest.raises(ValueError, match="别名"):
        execute_join(s, base="answer", joins=JOINS, where=parse(expr),
                     aliases={"answer": "answer"})


def test_a_multi_table_conjunct_is_judged_after_both_tables_are_in(world):
    """跨表的合取支**不是被丢掉的**：它落在"引用的最后一张表"那一步之后判定。

    `Or` 横跨两张表是可以从文本里解析出来的形状（`answer.x = … or question.y = …`），
    而它**不能被推给任何单张表**：按其中一支取候选会静默少返回行（G115 裁定四）。
    不判它的话结果只是"多几行"（静默），所以真值同样来自 oracle。
    """
    s, oracle = world
    expr = "answer.voteup_count = 0 or question.created_at = 5"
    want = oracle.query('a."voteup_count" = 0 OR q."created_at" = 5')
    assert want, "夹具前提：这一支必须真的筛掉一些行"
    got = ids(execute_join(s, base="answer", joins=JOINS, where=parse(expr)))
    assert got == want
    assert len(got) < ANSWERS, "这一支一条都没筛掉——它多半没被判"


def test_a_crossing_conjunct_over_a_shared_column_name_is_refused(world):
    """两个同名列（`answer.created_at` 与 `question.created_at`）在连接行里**分不开**。

    `executor` 按**列名**从行里取值，所以这种支只能当场报错——静默取一个就是接错一列。
    这一支是**手搭**的（谓词语言的比较右侧只收字面量，写不出"列 > 列"）。
    """
    s, _ = world
    crossing = Or((Compare("answer.created_at", ">", 0),
                   Compare("question.created_at", ">", 0)))
    with pytest.raises(ValueError, match="列名"):
        execute_join(s, base="answer", joins=JOINS, where=crossing)


def test_a_missing_join_column_is_reported_instead_of_treated_as_null(tmp_path):
    """**连接键缺列**当场报错——它不等同于 NULL（NULL 不匹配，缺列是数据不完整）。

    两个方向都钉：① 缺列在**左**（连接键要从左边取）；② 缺列在**右**（要拿去判定）。
    两条都曾经是"静默少返回行"的藏身处：`row.get(...)` 会把缺列读成 `None`，
    而 `None` 在连接语义里正大光明地"不匹配任何行"。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    s.put_row(EntityKey("user", uid(0)), {"name": "甲", "headline": "h",
                                          "follower_count": 1, "answer_count": 1})
    s.put_row(EntityKey("answer", 1), {"body_text": "只有正文"})      # 没有 author_id
    with pytest.raises(ValueError, match="没有"):
        execute_join(s, base="answer", joins=[("user", "author_id", "src_id")], where=None)
    with pytest.raises(ValueError, match="没有"):
        execute_join(s, base="user", joins=[("answer", "src_id", "author_id")], where=None)
    s.close()


def test_an_explicit_null_join_key_matches_nothing_like_sql_does(tmp_path):
    """**NULL 连接键不匹配任何行**（SQL 的 `=` 对 NULL 是 unknown，Python 的 `==` 不是）。

    与上一条区分开：这里的行**有**这一列，值是 `None`。当成"相等"的实现会**多返回**行。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    s.put_row(EntityKey("user", uid(0)), {"name": None, "headline": "h",
                                          "follower_count": 1, "answer_count": 1})
    s.put_row(EntityKey("user", uid(1)), {"name": "同名", "headline": "h",
                                          "follower_count": 2, "answer_count": 1})
    s.put_row(EntityKey("article", 1), {"title": "文一", "excerpt": None, "like_count": 0})
    s.put_row(EntityKey("article", 2), {"title": "文二", "excerpt": "同名", "like_count": 0})
    got = execute_join(s, base="user", joins=[("article", "name", "excerpt")], where=None)
    assert sorted(row["article.src_id"] for row in got) == [2], (
        "NULL 被当成连接键匹配上了——SQL 会给 [2]（只有'同名'那一对）")
    s.close()


def test_the_shapes_that_would_make_the_join_a_guess_are_refused(world):
    """入口校验：每一档都当场报错，而不是给出一个"看起来像答案"的东西。"""
    s, _ = world
    with pytest.raises(ValueError, match="store 不能是 None"):
        execute_join(None, base="answer", joins=JOINS, where=None)
    with pytest.raises(ValueError, match="谓词必须是谓词节点"):
        execute_join(s, base="answer", joins=JOINS, where="answer.voteup_count > 100")
    with pytest.raises(ValueError, match="表.列"):
        execute_join(s, base="answer", joins=JOINS,
                     where=Compare("voteup_count", ">", 100))
    with pytest.raises(ValueError, match="不参与这次连接"):
        execute_join(s, base="answer", joins=[("user", "author_id", "src_id")],
                     where=parse("question.src_id > 0"))
    with pytest.raises(ValueError, match="没有这张表"):
        execute_join(s, base="nosuch", joins=[], where=None)
    with pytest.raises(ValueError, match="自连接"):
        execute_join(s, base="answer", joins=[("answer", "author_id", "src_id")], where=None)
    with pytest.raises(ValueError, match="对端列"):
        execute_join(s, base="answer", joins=[("user", "nosuch", "src_id")], where=None)
    with pytest.raises(ValueError, match="没有这一列"):
        execute_join(s, base="answer", joins=[("user", "author_id", "nosuch")], where=None)


def test_each_conjunct_of_a_cross_table_and_is_pushed_to_its_own_table(world):
    """**顶层合取要拆**：每一支推给它自己那张表，而不是整棵树当成一支。

    整棵树当一支的后果是**这一支谁都不能推**（它引用两张表）——结果一样，但
    `answer` 那一步会退回读满 30 行。这条与 OR 那条互补：OR 是"不能被推"，
    AND 是"两支各自可以被推"。
    """
    s, oracle = world
    expr = "answer.voteup_count > 100 and question.created_at < 6"
    want = oracle.query('a."voteup_count" > 100 AND q."created_at" < 6')
    assert want
    got = execute_join(s, base="answer", joins=JOINS, where=parse(expr),
                       selectivity_of=lambda t, *a: 0.05 if t == "answer" else 1.0)
    assert ids(got) == want
    assert got.order[0] == "answer"
    assert got.fetches["answer"] == len(want) == 19, (
        "跨表的顶层合取被当成了一支 ⇒ `answer` 那一支没被下推（读满 30 行）")
    pushed = {step.table: step.pushed for step in got.plan.steps}
    assert pushed["answer"] == ("answer.voteup_count > 100",)
    assert pushed["question"] == ("question.created_at < 6",)


def test_a_tie_starts_from_the_base_table_not_from_the_alphabetically_first(tmp_path):
    """打平时优先**基表**——不是"名字排在前面的那张"。

    为什么这条要单独钉：连接顺序必须**确定**且与调用方声明的基表一致，
    否则"我把 `user` 当基表"这句话在两张表一样大时会被悄悄否掉。
    夹具故意让被并入的表名排在基表**前面**（`answer` < `user`）且两张表一样大——
    没有"打平优先基表"那一档时，起点会变成 `answer`。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    s.put_row(EntityKey("user", uid(0)), {"name": "同名", "headline": "h",
                                          "follower_count": 1, "answer_count": 1})
    s.put_row(EntityKey("answer", 1), {"body_text": "同名"})
    got = execute_join(s, base="user", joins=[("answer", "name", "body_text")], where=None)
    assert got.order == ("user", "answer")
    assert [row["answer.src_id"] for row in got] == [1]
    s.close()


def test_a_cross_affinity_join_key_is_refused_in_kind_space(world):
    """跨亲和性的连接键**当场报错**——在 kind 空间里同样要挡住。

    `user.name` 是 TEXT、`answer.src_id` 在关系侧是 `answer_id`（BIGINT ⇒ INTEGER）。
    Python 按值比而 SQLite 先按亲和性转换，"纯数字的文本"这一侧会给出不一样的相等判断。
    （这一条同时钉住"`src_id` 要经 `PK_COLUMNS` 才查得到类型"那座桥——
    少了它，`answer.src_id` 在关系侧查不到类型，整条检查会被静默跳过。）
    """
    s, _ = world
    with pytest.raises(ValueError, match="亲和性不同"):
        execute_join(s, base="answer", joins=[("user", "src_id", "name")], where=None)


def test_selectivity_of_must_answer_with_a_proportion(world):
    """估计函数的返回值**在入口校验**：它是个比例，不是"要几条"。"""
    s, _ = world
    where = parse("answer.voteup_count > 100")
    with pytest.raises(ValueError, match="可调用"):
        execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=0.1)
    with pytest.raises(ValueError, match="比例"):
        execute_join(s, base="answer", joins=JOINS, where=where,
                     selectivity_of=lambda *a: 3)
    with pytest.raises(ValueError, match="比例"):
        execute_join(s, base="answer", joins=JOINS, where=where,
                     selectivity_of=lambda *a: "0.1")
    with pytest.raises(ValueError, match="比例"):
        execute_join(s, base="answer", joins=JOINS, where=where,
                     selectivity_of=lambda *a: True)


def test_a_predicate_node_the_join_does_not_know_is_reported(world):
    """认不出的节点类型当场报错（**先过别名这一层**，所以在 `_rename` 里就要拦住）。"""
    s, _ = world

    class Alien:
        field = "answer.src_id"

        def to_text(self):
            return "alien"

    with pytest.raises(ValueError, match="还不认识"):
        execute_join(s, base="answer", joins=JOINS, where=Alien(), aliases={"a": "answer"})
    with pytest.raises(ValueError, match="谓词必须是谓词节点"):
        execute_join(s, base="answer", joins=JOINS, where=Alien())


def test_a_disconnected_join_graph_is_refused(monkeypatch):
    """连不通的 joins **当场报错**，不替你猜一条连法。

    直连用例要走 `_edge_to` 返回 `None` 那条路（正常输入下 `_tables_of` 会先把
    "对端列谁都没有"挡掉），所以这里把 `_edge_to` 换掉——量的正是那一条分支。
    """
    monkeypatch.setattr(join, "_edge_to", lambda *a, **k: None)
    with pytest.raises(ValueError, match="不连通"):
        plan_join("answers", [("users", "author_id", "user_id")],
                  n_rows={"answers": 1, "users": 1}, columns={})


def test_an_empty_table_gives_an_empty_join_and_zero_reads(tmp_path):
    """空表是**空答案**，不是崩溃；而且那张空表一行都不读。"""
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    s.put_row(EntityKey("user", uid(0)), {"name": "甲", "headline": "h",
                                          "follower_count": 1, "answer_count": 0})
    got = execute_join(s, base="answer", joins=[("user", "author_id", "src_id")], where=None)
    assert list(got) == []
    assert got.fetches == {"answer": 0, "user": 0}
    s.close()


def test_the_columns_the_join_validates_against_come_from_the_library(tmp_path):
    """连接器校验"这一列在不在""这一列归谁"用的是**库声明的列**，不是模块常量。

    `DEFAULT_SCHEMA` 顶替的后果：自定义 schema 的库上，连接键会被判给错的那张表
    （**静默接错**）。这里用一个自定义 schema 把两者分开——`note` 这一列只在库里，
    `body_text` 只在默认 schema 里。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create(schema={"answer": ("src_id", "author_id", "note"),
                     "user": ("src_id", "name")})
    s.put_row(EntityKey("user", uid(0)), {"name": "甲"})
    s.put_row(EntityKey("answer", 1), {"author_id": uid(0), "note": "自定义列"})
    assert s.columns_of("answer") == ("src_id", "author_id", "note")
    assert "note" not in DEFAULT_SCHEMA["answer"], "夹具前提：这一列是自定义的"
    got = execute_join(s, base="answer", joins=[("user", "author_id", "src_id")],
                       where=parse("answer.note = '自定义列'"))
    assert [row["answer.src_id"] for row in got] == [1]
    # `headline` 在**默认** schema 的 user 里有、在这个库的 user 里没有：
    # 拿 `DEFAULT_SCHEMA` 顶替的实现会放过这一句（然后到执行期才以另一种面目炸）
    with pytest.raises(ValueError, match="没有这一列"):
        execute_join(s, base="answer", joins=[("user", "name", "headline")], where=None)
    # `body_text` 在默认 schema 的 answer 里有、在这个库里没有：
    # 拿 `DEFAULT_SCHEMA` 顶替的实现会把它当成"answer 拥有 body_text"而放行
    with pytest.raises(ValueError, match="对端列"):
        execute_join(s, base="answer", joins=[("user", "body_text", "src_id")], where=None)
    s.close()
