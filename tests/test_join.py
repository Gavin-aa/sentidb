"""连接执行。

**真值是 SQLite 自己算的**，不是我们另一条代码路径算的。这一条是刻意的：
线 3 的多段归并就是拿"裸字节 + numpy 重算"当独立真值，才发现了漏 top-k 的 bug；
拿自己当自己是发现不了的。

三件事要分开证：

1. **连接结果对** —— 与 SQLite 逐行相同（真库上三条不同选择性的查询也对拍）。
2. **谓词下推真的发生了** —— **不能拿"结果对"当证据**：不下推结果也对，只是慢。
   所以证据在计划里：第一步的 `est_rows` 必须是**筛选后**的，且那一步的 `pushed`
   必须扛着那条谓词（G7 那条纪律：读数要盯**不变量**，别盯"上一步没变的东西"）。
3. **连接顺序会跟着表大小变** —— 一条用例选 `users` 起（真库上 80 行的维度表），
   一条用例选 `answers` 起（筛后 243 行的主表）。顺序写死的实现过不了其中一条。

## 计划原文这里有几处对不上（详细记在 G19）

* 夹具里 `users.is_org` 是 **NULL**（INSERT 没给它值），而用例断言 `u.is_org = 0` 筛出
  `[101, 103, 105]`——`NULL = 0` 是 unknown，SQLite 会给**空集**，用例必红。
  下面把 `is_org` 显式插成 0（并另加一条用例把 1 那一侧真的用上）。
* `where_sql` 里写 `a.`/`u.` 这些**别名**，但 `execute_join` 的签名里没有任何地方声明过
  它们：靠"表名首字母"去猜，`answers` 与 `articles` 立刻撞车。下面用**表名**限定。
* `execute_join` 原稿返回"最后一张表"的行，而 3 张表的连接里最后一张是 `users`——
  它连 `answer_id` 都没有。下面按 `select` 显式投影，默认只取基表主键。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from sentidb.relational import sqlite_join as sqlite_join_mod
from sentidb.relational.join import plan_join
from sentidb.relational.sqlite_join import execute_join
from sentidb.relational.store import RelationalStore

DB = Path(__file__).resolve().parents[1] / "data" / "relational.db"
needs_db = pytest.mark.skipif(
    not DB.is_file(),
    reason=f"真库不在本机（{DB}）；data/ 不入库，所以只在有数据的机器上跑")


@pytest.fixture
def db(tmp_path):
    """3 个用户、2 个问题、5 条回答——小到能手算，又够触发连接顺序的选择。

    `is_org` **显式给值**：不给就是 NULL，`users.is_org = 0` 会筛掉全部行（见模块 docstring）。
    """
    store = RelationalStore(tmp_path / "t.db")
    store.create_schema()
    store.executemany("INSERT INTO users(user_id,url_token,name,is_org,detail_state,depth) "
                      "VALUES(?,?,?,0,'full',0)",
                      [(f"{i:032x}", f"u{i}", f"用户{i}") for i in range(3)])
    store.executemany("INSERT INTO questions VALUES(?,?,?,?)",
                      [(1, "问题一", 0, 0), (2, "问题二", 0, 0)])
    rows = [(101, 1, f"{0:032x}", "正文A", 500, 0, 0, 0, 0),
            (102, 1, f"{0:032x}", "正文B", 50, 0, 0, 0, 0),
            (103, 2, f"{1:032x}", "正文C", 900, 0, 0, 0, 0),
            (104, 2, f"{1:032x}", "正文D", 5, 0, 0, 0, 0),
            (105, 1, f"{2:032x}", "正文E", 500, 0, 0, 0, 0)]
    store.executemany("INSERT INTO answers(answer_id,question_id,author_id,body_text,"
                      "voteup_count,created_at,updated_at,comment_count,is_collapsed) "
                      "VALUES(?,?,?,?,?,?,?,?,?)", rows)
    store.commit()
    yield store
    store.close()


def _truth(db, sql, params=()):
    """SQLite 自己算的答案（**独立真值**）。"""
    return [tuple(r) for r in db.execute(sql, params)]


# ---------------------------------------------------------------- 结果对：与 SQLite 对拍

def test_the_join_matches_sqlite_exactly(db):
    """同一批条件，我们的连接执行器与 SQLite 给的 doc 集合必须**逐条相同**。"""
    sql = ("""SELECT a.answer_id FROM answers a
              JOIN users u ON u.user_id = a.author_id
              JOIN questions q ON q.question_id = a.question_id
              WHERE a.voteup_count > ? AND u.is_org = 0""")
    params = (100,)
    truth = sorted(r[0] for r in db.execute(sql, params))
    got = sorted(r["answer_id"] for r in execute_join(
        db, base="answers", joins=[("users", "author_id", "user_id"),
                                   ("questions", "question_id", "question_id")],
        where_sql="answers.voteup_count > ? AND users.is_org = 0", params=params))
    assert got == truth == [101, 103, 105]


def test_the_projection_can_span_several_tables(db):
    """投影取到**多张表**时，返回的必须是连接后的行——不是最后一张表的行。

    计划 Step 2 的原稿返回"最后一张表"的行（它自己在注释里承认"只支持投影答案 id"）。
    3 张表时最后一张是 `users`，那样连 `answer_id` 都拿不到。这条用例钉住的是**合并**
    这件事：三个字段分别来自三张表，且与 SQLite 逐行相同。
    """
    truth = _truth(db, """SELECT a.answer_id, u.name, q.title FROM answers a
                          JOIN users u ON u.user_id = a.author_id
                          JOIN questions q ON q.question_id = a.question_id
                          WHERE a.voteup_count > ? AND u.is_org = 0
                          ORDER BY a.answer_id""", (100,))
    got = sorted(tuple(r[k] for k in ("answer_id", "name", "title")) for r in execute_join(
        db, base="answers", joins=[("users", "author_id", "user_id"),
                                   ("questions", "question_id", "question_id")],
        where_sql="answers.voteup_count > ? AND users.is_org = 0", params=(100,),
        select=["answers.answer_id", "users.name", "questions.title"]))
    assert got == truth
    # 具体值也钉一遍：只断"与 SQLite 相同"的话，两边一起错就看不出来（G6）
    assert got == [(101, "用户0", "问题一"),
                   (103, "用户1", "问题二"),
                   (105, "用户2", "问题一")]


def test_a_predicate_on_the_second_table_is_applied_where_that_table_is_resolved(db):
    """**第二张表上的谓词**也要真的生效：把 user1 改成机构号，103 必须消失。

    `answers.voteup_count > 100` 只引用 `answers`（第一步），`users.is_org = 0` 引用
    `users`——它只能等 `users` 被并进来那一步才判。写死"谓词全在第一步"的实现
    （把整条 `where_sql` 塞给第一步的 SQL）在这里会直接报 `no such column`；
    把它整个丢掉则会**多返回** 103。
    """
    db.execute("UPDATE users SET is_org = 1 WHERE user_id = ?", (f"{1:032x}",))
    db.commit()
    truth = sorted(r[0] for r in db.execute(
        """SELECT a.answer_id FROM answers a JOIN users u ON u.user_id = a.author_id
           JOIN questions q ON q.question_id = a.question_id
           WHERE a.voteup_count > ? AND u.is_org = 0""", (100,)))
    result = execute_join(
        db, base="answers", joins=[("users", "author_id", "user_id"),
                                   ("questions", "question_id", "question_id")],
        where_sql="answers.voteup_count > ? AND users.is_org = 0", params=(100,))
    got = sorted(r["answer_id"] for r in result)
    assert got == truth == [101, 105]
    # 谓词落在了**它引用的最后一张表**那一步（不是第一步，也不是被丢掉）
    steps = {s.table: s for s in result.plan.steps}
    assert steps["answers"].pushed == ("answers.voteup_count > ?",)
    assert steps["users"].pushed == ("users.is_org = 0",)


def test_tables_are_joined_not_cross_joined(db):
    """3 张表的笛卡尔积是 3×2×5 = 30 行；连接必须按外键收窄（这里是 5 行）。

    没有 `ON` 条件的"连接"照样能跑、照样返回一堆行——这条用例钉住"连接键真的用上了"。
    """
    result = execute_join(db, base="answers",
                          joins=[("users", "author_id", "user_id"),
                                 ("questions", "question_id", "question_id")],
                          where_sql=None)
    assert len(result) == 5 == len(_truth(db, """SELECT a.answer_id FROM answers a
        JOIN users u ON u.user_id = a.author_id
        JOIN questions q ON q.question_id = a.question_id"""))


# ---------------------------------------------------------------- 下推的证据在计划里

def test_the_predicate_is_pushed_before_the_join(db):
    """**下推的证据不是"结果对"**——不下推结果也对，只是慢。所以要看计划：
    `answers` 那一步的估计行数必须是**筛选后**的，不是全表。"""
    plan = plan_join(base="answers",
                     joins=[("users", "author_id", "user_id")],
                     n_rows={"answers": 5, "users": 3},
                     selectivity=0.6)
    first = plan.steps[0]
    assert first.table == "answers"
    assert first.est_rows < 5, "第一步的估计行数等于全表 —— 谓词没有下推"


def test_the_pushdown_numbers_with_and_without(db):
    """把"下推 / 不下推"的两个数**都**报出来（5 → 3）。

    只断 `est_rows < 5` 的话，"把 5 改成 4.9 再取整"这种事看不出来；两个数一起断，
    第一步的估计行数就必须**正好**是筛选后的行数。

    这里把对端表放大到 300 行，是为了让**两次的第一步都是 `answers`**：
    否则不下推时起点会换成更小的 `users`，"第一步"就不是同一个东西了。
    """
    kwargs = dict(base="answers", joins=[("users", "author_id", "user_id")],
                  n_rows={"answers": 5, "users": 300})
    with_push = plan_join(selectivity=0.6, **kwargs).steps[0]
    without = plan_join(selectivity=1.0, **kwargs).steps[0]
    assert (without.table, with_push.table) == ("answers", "answers")
    assert (without.est_rows, with_push.est_rows) == (5, 3)
    assert "answers=3" in plan_join(selectivity=0.6, **kwargs).reason
    assert "answers=5" in plan_join(selectivity=1.0, **kwargs).reason


def test_the_executor_reports_the_plan_it_actually_used(db):
    """`execute_join(...).plan` 是**这一次执行**的计划，且第一步的估计行数是数出来的。

    `est_rows` 在 `execute_join` 里不是估的：它把每条本表谓词的命中数 `COUNT(*)` 数出来
    （3 / 5 = 0.6）。所以这一步的"估计"是**精确的上界**，
    `reason` 里也就必须看得见 `answers=3`。

    只连 `users`（2 张表）是有意的：`questions` 在夹具里只有 2 行，而它身上没有任何谓词，
    估计就是 2——按"从筛后估计最小的表起"它**该**起头。那是决定 2 在正常工作，
    不是下推失效。所以"第一步 = answers"这句话只能在 2 张表上说，见
    `test_the_predicate_is_pushed_before_the_join`。
    """
    result = execute_join(
        db, base="answers", joins=[("users", "author_id", "user_id")],
        where_sql="answers.voteup_count > ? AND users.is_org = 0", params=(100,))
    first = result.plan.steps[0]
    assert first.table == "answers"
    assert first.est_rows == 3 < 5, "第一步的估计行数没有反映下推后的 3 行"
    assert first.pushed == ("answers.voteup_count > ?",)
    assert "连接顺序：answers" in result.plan.reason
    assert "answers=3（下推 1 条谓词：answers.voteup_count > ?）" in result.plan.reason


def test_without_pushdown_the_numbers_are_bigger_but_the_rows_are_the_same(db):
    """**不下推结果也对** —— 这句话本身要有用例（否则"下推"与"结果对"分不开）。

    同一批数据，把谓词当成"连接之后再筛"（等价于 `where_sql=None` 再在 Python 里筛）
    应当得到同一批 `answer_id`；差别只在计划的第一步：5 行 vs 3 行。
    """
    kwargs = dict(base="answers", joins=[("users", "author_id", "user_id")])
    pushed = execute_join(db, where_sql="answers.voteup_count > ?", params=(100,), **kwargs)
    no_push = execute_join(db, where_sql=None, **kwargs)
    assert sorted(r["answer_id"] for r in pushed) == [101, 103, 105]
    assert sorted(r["answer_id"] for r in no_push
                  if r["answer_id"] in (101, 103, 105)) == [101, 103, 105]
    assert sorted(r["answer_id"] for r in no_push) == [101, 102, 103, 104, 105]
    # 两个数要**在同一条计划的同一张表上**比。不下推时 `users`（3 行）比 `answers`（5 行）
    # 还小，起点会换成 `users`——于是"第一步"根本不是同一个东西，跨计划比第一步就是 G7
    # 那一类读数（拿一个与判据无关的数字当证据）。
    by_table = {s.table: s for s in no_push.plan.steps}
    assert no_push.plan.steps[0].table == "users"
    assert by_table["answers"].pushed == () and by_table["answers"].est_rows == 5
    assert {s.table: s.est_rows for s in pushed.plan.steps} == {"answers": 3, "users": 3}


# ---------------------------------------------------------------- 连接顺序会变

def test_the_plan_starts_from_the_most_selective_table(db):
    plan = plan_join(base="answers",
                     joins=[("users", "author_id", "user_id")],
                     n_rows={"answers": 1000, "users": 5},
                     selectivity=0.5)
    # users 只有 5 行、answers 筛后还有 500 行 ⇒ 先从 users 起更省
    assert plan.steps[0].table == "users"


def test_the_join_order_changes_when_the_table_sizes_change():
    """**同一个查询，只换表大小，起点必须换人**（"写死一个顺序"过不了这条）。

    表格小的一侧是 `users` ⇒ 从 `users` 起；`answers` 被筛得很小 ⇒ 从 `answers` 起。
    两条都在，且都断到具体是谁——只断"它选了一个顺序"是线 2 的 F15 栽过的地方。
    """
    users_first = plan_join(base="answers", joins=[("users", "author_id", "user_id")],
                            n_rows={"answers": 2000, "users": 10}, selectivity=0.5)
    answers_first = plan_join(base="answers", joins=[("users", "author_id", "user_id")],
                              n_rows={"answers": 1000, "users": 5000}, selectivity=0.1)
    assert [s.table for s in users_first.steps] == ["users", "answers"]
    assert [s.table for s in answers_first.steps] == ["answers", "users"]
    assert "起点 users" in users_first.reason and "起点 answers" in answers_first.reason
    # 起点换了人，接进来的那条边就是**反的**（answers 不再是第一步）
    assert users_first.steps[1].on == ("author_id", "users", "user_id")
    assert answers_first.steps[1].on == ("user_id", "answers", "author_id")


def test_the_join_order_is_deterministic():
    """打平时必须确定：同样输入永远同样顺序。

    不确定的计划在"两条路对拍"里是致命的——不一致会被读成"实现错了"。
    """
    kwargs = dict(base="answers", joins=[("users", "author_id", "user_id")],
                  n_rows={"answers": 6, "users": 6}, selectivity=0.5)
    assert [s.table for s in plan_join(**kwargs).steps] == ["answers", "users"]
    assert [s.table for s in plan_join(**kwargs).steps] == ["answers", "users"]


# ---------------------------------------------------------------- 限制：明说做不到

def test_explain_names_the_join_order_and_each_steps_estimated_rows(db):
    plan = plan_join(base="answers", joins=[("users", "author_id", "user_id")],
                     n_rows={"answers": 100, "users": 10}, selectivity=0.1)
    assert "连接顺序" in plan.reason
    assert all(isinstance(s.est_rows, int) for s in plan.steps)
    assert plan.steps[0].est_rows == 10


def test_a_top_level_or_is_refused_not_silently_split(db):
    """顶层 `OR` **当场报错**：按 `AND` 拆开分别过滤会**少返回行**。

    `a AND b OR c` 拆成 `a` 与 `b OR c` 两段，第一段会把"c 为真而 a 为假"的行丢掉——
    不报错，只是少返回几行。宁可说"不支持"。
    """
    with pytest.raises(ValueError, match="顶层 OR"):
        execute_join(db, base="answers", joins=[("users", "author_id", "user_id")],
                     where_sql="answers.voteup_count > 100 OR users.is_org = 1")


def test_a_bare_column_in_the_predicate_is_refused(db):
    """裸列名不接受：`voteup_count` 在 `answers` 与 `users` 上**都有**，猜错是静默少行。"""
    with pytest.raises(ValueError, match="裸列名"):
        execute_join(db, base="answers", joins=[("users", "author_id", "user_id")],
                     where_sql="voteup_count > 100")


def test_an_ambiguous_or_unknown_projection_column_is_refused(db):
    with pytest.raises(ValueError, match="都有"):
        execute_join(db, base="answers", joins=[("users", "author_id", "user_id")],
                     select=["voteup_count"])
    with pytest.raises(ValueError, match="都没有这一列"):
        execute_join(db, base="answers", joins=[("users", "author_id", "user_id")],
                     select=["nosuch"])
    # 重名时**显式起输出名**就能取（不猜，但也不挡着用）
    got = execute_join(db, base="answers", joins=[("users", "author_id", "user_id")],
                       where_sql="answers.answer_id = ?", params=(101,),
                       select=[("a_voteup", "answers.voteup_count"),
                               ("u_voteup", "users.voteup_count")])
    assert got == [{"a_voteup": 500, "u_voteup": None}]


def test_a_wrong_parameter_count_is_refused_before_sqlite_sees_it(db):
    """`?` 与参数数量对不上时当场报错：片段被切开之后**错位是可以静默发生的**
    （两个值换着用，SQL 照样跑得通）。"""
    with pytest.raises(ValueError, match="数量对不上"):
        execute_join(db, base="answers", joins=[("users", "author_id", "user_id")],
                     where_sql="answers.voteup_count > ?", params=(100, 200))


def test_an_unknown_table_or_a_self_join_is_refused(db):
    with pytest.raises(ValueError, match="没有这张表"):
        execute_join(db, base="nosuch", joins=[])
    with pytest.raises(ValueError, match="自连接"):
        execute_join(db, base="answers", joins=[("answers", "question_id", "question_id")])
    with pytest.raises(ValueError, match="对端列"):
        execute_join(db, base="answers", joins=[("users", "nosuch", "user_id")])


def test_a_null_join_key_matches_nothing_like_sql_does(tmp_path):
    """**NULL 连接键不匹配任何行**——SQL 的 `=` 对 NULL 是 unknown，Python 的 `==` 不是。

    两侧都取 TEXT 亲和的可空列（`users.name` 与 `articles.excerpt`）：跨亲和性的连接键
    本执行器直接拒绝（见 `test_a_cross_affinity_join_key_is_refused`），
    而这条用例要量的是 NULL 语义，不是亲和性。

    真值里两侧都有 NULL，所以"把 NULL 当相等"的实现会**多返回**行。
    分成两层证据，因为 SQL 的 `IN` **本来就不认 NULL**：
    ① 结果与 SQLite 相同（NULL 不产生匹配）；
    ② 绑下去的键参数里**一个 NULL 都没有**——这是实现**主动**丢掉 NULL 的直接读数
       （去掉那一行，`IN` 的参数表里就会出现 `None`，本条立刻红）。
    """
    store = RelationalStore(tmp_path / "n.db")
    store.create_schema()
    uid = [f"{i:032x}" for i in range(3)]
    store.executemany("INSERT INTO users(user_id,url_token,name,is_org,detail_state,depth) "
                      "VALUES(?,?,?,0,'full',0)",
                      [(uid[0], "u0", None), (uid[1], "u1", "同名"), (uid[2], "u2", "同名")])
    store.executemany(
        "INSERT INTO articles(article_id,author_id,title,excerpt,created_at,updated_at) "
        "VALUES(?,?,?,?,0,0)",
        [(1, uid[0], "文一", None), (2, uid[1], "文二", "同名"), (3, uid[2], "文三", "别的")])
    store.commit()
    try:
        truth = sorted(r[0] for r in store.execute(
            "SELECT articles.article_id FROM users "
            "JOIN articles ON articles.excerpt = users.name"))
        counting = _CountingStore(store)
        result = execute_join(counting, base="users",
                              joins=[("articles", "name", "excerpt")],
                              select=["articles.article_id"])
        assert sorted(r["article_id"] for r in result) == truth
        # 真值里 article 2 出现两次（u1、u2 都叫"同名"）；u0 与 article 1 的 NULL **不匹配**
        assert truth == [2, 2]
        bound = [p for sql, params in counting.calls if "IN (" in sql for p in params]
        assert bound == ["同名"], f"NULL 被当成连接键绑下去了：{bound}"
    finally:
        store.close()


def test_a_cross_affinity_join_key_is_refused(tmp_path):
    """**跨亲和性的连接键拒绝执行**——这是实测撞出来的，不是设想。

    `pins.source_pin_id` 是 `BIGINT`（INTEGER 亲和）、`users.found_via` 是 `CHAR(32)`
    （TEXT 亲和）。插进去的 `'000…000'`（32 个 0）在整型列里**变成整数 0**，
    在文本列里仍是 32 个字符——SQLite 判这两行相等（NUMERIC 亲和施加到文本那一侧），
    Python 的 `==` 判不等。本执行器在 Python 里按值配对，于是会**静默少返回行**。
    与其给出一个少几行的答案，不如当场说"这条连接别交给我"。
    """
    store = RelationalStore(tmp_path / "a.db")
    store.create_schema()
    uid = [f"{i:032x}" for i in range(2)]
    store.executemany("INSERT INTO users(user_id,url_token,name,is_org,detail_state,depth) "
                      "VALUES(?,?,?,0,'full',0)",
                      [(uid[0], "u0", "用户0"), (uid[1], "u1", "用户1")])
    store.execute("UPDATE users SET found_via = ? WHERE user_id = ?", (uid[0], uid[1]))
    store.executemany(
        "INSERT INTO pins(pin_id,author_id,body_text,created_at,updated_at,source_pin_id) "
        "VALUES(?,?,?,0,0,?)",
        [(1, uid[0], "想法一", uid[0])])
    store.commit()
    try:
        # SQLite 自己判相等（真值是 1 行），而 Python 的 `'000…' == 0` 是 False
        assert [r[0] for r in store.execute(
            "SELECT pins.pin_id FROM users "
            "JOIN pins ON pins.source_pin_id = users.found_via")] == [1]
        with pytest.raises(ValueError, match="亲和性不同"):
            execute_join(store, base="users",
                         joins=[("pins", "found_via", "source_pin_id")])
    finally:
        store.close()


def test_an_empty_left_side_returns_no_rows(db):
    """左边筛空了 ⇒ 空结果，而且**不去查右边**（边界档：`>` 写成 `>=` 才会差这一档）。"""
    result = execute_join(db, base="answers", joins=[("users", "author_id", "user_id")],
                          where_sql="answers.voteup_count > ?", params=(45037,))
    assert result == []
    assert result.plan.steps[0].est_rows == 0


# ---------------------------------------------------------------- 分块取数

class _CountingStore:
    """只包一层 `execute`，用来数"到底发了几条 SQL、绑了哪些参数"。

    分块这件事**在结果里看不出来**（分不分块结果都一样，这正是它该有的样子）。
    要证明它真的发生了，只能数 SQL 条数——这就是"断言由实现引起"与"断言与实现相关"的区别。
    """

    def __init__(self, store):
        self._store = store
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, tuple(params)))
        return self._store.execute(sql, params)


@pytest.fixture
def wide_db(tmp_path):
    """900 个用户、1200 条回答：连接键有 900 个 > `_DEFAULT_CHUNK`（800）⇒ 必须分两块。"""
    store = RelationalStore(tmp_path / "w.db")
    store.create_schema()
    uids = [f"{i:032x}" for i in range(900)]
    store.executemany("INSERT INTO users(user_id,url_token,name,is_org,detail_state,depth) "
                      "VALUES(?,?,?,0,'full',0)",
                      [(u, f"u{i}", f"用户{i}") for i, u in enumerate(uids)])
    store.execute("INSERT INTO questions VALUES(1,'问题一',0,0)")
    store.executemany("INSERT INTO answers(answer_id,question_id,author_id,body_text,"
                      "voteup_count,created_at,updated_at,comment_count,is_collapsed) "
                      "VALUES(?,1,?,?,?,0,0,0,0)",
                      [(1000 + i, uids[i % 900], f"正文{i}", i % 7) for i in range(1200)])
    store.commit()
    yield store
    store.close()


def test_the_chunked_fetch_does_not_change_the_result(wide_db):
    """键数（900）超过一次能绑的上限（800）时分块取数，结果必须**一个字节都不变**。

    证据不是"结果一样"（一样是应该的），而是**SQL 条数**：同一个 `IN` 起码发两次。
    这里不带谓词，是为了让键数真的超过 800——带上 `voteup_count > 3` 之后
    不同的 `author_id` 只剩 642 个，一次就绑完了，那样这条用例什么都没证明（它自己也看不出来）。
    """
    counting = _CountingStore(wide_db)
    result = execute_join(counting, base="answers",
                          joins=[("users", "author_id", "user_id")], where_sql=None)
    in_calls = [c for c in counting.calls if " IN (" in c[0]]
    assert in_calls, "这一步根本没有用 IN 取数"
    assert all(len(p) <= sqlite_join_mod._DEFAULT_CHUNK for _sql, p in in_calls)
    assert len(in_calls) >= 2, f"键数超过 {sqlite_join_mod._DEFAULT_CHUNK} 却没有分块：{len(in_calls)} 次"
    assert sum(len(p) for _sql, p in in_calls) == 900      # 900 个不同的 author_id

    one_at_a_time = execute_join(wide_db, base="answers",
                                 joins=[("users", "author_id", "user_id")], where_sql=None,
                                 chunk_size=1)
    truth = sorted(r[0] for r in wide_db.execute(
        """SELECT answers.answer_id FROM answers
           JOIN users ON users.user_id = answers.author_id"""))
    assert sorted(r["answer_id"] for r in result) == truth
    assert sorted(r["answer_id"] for r in one_at_a_time) == truth
    assert len(truth) == 1200


# ---------------------------------------------------------------- 真库对拍

#: 五条**选择性不同**的真实谓词 ✓（只有谓词本身 ✓ —— **期望值一律现算** ✗）。
#:
#: ⚠️ **2026-10-11 改**：原来这张表还带着「期望行数 / 期望起点表 / 期望估计行数」✗
#: （`(…, 657, "answers", 657)` ✓）⇒ 爬虫一扩数据（`answers` 3,604 → 8,410 ✓）就全红 ✗，
#: 而**库和规划器都是对的** ✓。那是"把现场读数当成不变量" ✗（本仓库反复栽的那一类 ✓）。
#:
#: 现在断的是**两条不随数据长的性质** ✓（在下一条用例里 ✓）：
#:
#:   1. **逐行与 SQLite 相同** ✓（独立 oracle ✓ —— 它本来就有 ✓）；
#:   2. **第一步的估计行数 == 实际命中行数** ✓✓ —— 这才是下推那件事的意义 ✓
#:      （"估计得准不准" ✓），而且它**比原来那个写死的数更强** ✓：
#:      原来只证明"和当初记的一样" ✗，现在证明"**估计是对的**" ✓。
#:
#: 「起点该是哪张表」✗ **故意不断**：那是规划器按估计值做的决定 ✓，
#: 而且它**本来就已经变过一次** ✓（见下面那段的记录 ✓）⇒ 写死它就是等着下次再红 ✗。
WITNESSES = (
    "answers.voteup_count > 100 AND users.is_org = 0",
    "answers.voteup_count > 1000 AND users.detail_state = 'full'",
    "users.detail_state = 'full' AND answers.comment_count > 0",
    "answers.voteup_count > 0",
)

#: ⚠️ 一条**已经失效**的演示（记在这里，不假装它还在 ✓）：
#: 2026-10-02 之前，第三条谓词的起点在**另一张表**上 ✓（那时 `users`(686) < `answers`(1670) ✓）；
#: 扩数据之后两个估计值的大小关系反了 ✓ ⇒ 起点变成 `answers` ✓ ⇒ **那条性质没了** ✗。
#: 要补的话得另选一条谓词 ✓，不是把期望改回 `users` ✗。
JOINS = [("users", "author_id", "user_id"),
         ("questions", "question_id", "question_id")]
SQL = """SELECT answers.answer_id FROM answers
         JOIN users ON users.user_id = answers.author_id
         JOIN questions ON questions.question_id = answers.question_id
         WHERE {where}"""


@needs_db
@pytest.mark.parametrize("where", WITNESSES)
def test_on_the_real_database_every_witness_matches_sqlite_row_for_row(where):
    """真库上四类选择性**逐行**对拍 ✓，并断**下推的估计是准的** ✓。

    两条判据都不随数据长 ✓：

    * `got == truth` ✓ —— SQLite 是独立真值 ✓（不是拿自己的另一条路当真值 ✗）；
    * `result.plan.steps[0].est_rows == len(truth)` ✓ —— 第一步是**带着下推谓词**去取的 ✓
      ⇒ 它的估计行数就该等于实际命中数 ✓。这条比原来写死的期望**更强** ✓：
      估计偏了（谓词没真的下推 ✓、或者算错了 ✓）它当场红 ✓。
    """
    store = RelationalStore(DB)
    try:
        truth = sorted(r[0] for r in store.execute(SQL.format(where=where)))
        result = execute_join(store, base="answers", joins=JOINS, where_sql=where)
        got = sorted(r["answer_id"] for r in result)
        # 第一步**下推了哪些谓词**是计划自己报出来的 ✓ ⇒ 拿它去单表上数一遍 ✓
        # —— 那是**独立来源** ✓：估计值该等于它 ✓。
        first = result.plan.steps[0]
        pushed = list(first.pushed or ())
        exact = (store.execute(f"SELECT COUNT(*) FROM {first.table} WHERE "
                               + " AND ".join(pushed)).fetchone()[0] if pushed else None)
    finally:
        store.close()
    assert got == truth, (
        f"{where}：与 SQLite 不是逐行相同 ✓（自研 {len(got)} 条 / SQLite {len(truth)} 条）")
    assert pushed, f"{where}：第一步没带下推谓词 ⇒ 这条用例失去意义 ✓（{result.plan.reason}）"
    # ⚠️ 我第一版这里写的是 `est_rows == len(truth)` ✗ ⇒ 当场红了 ✓，
    # 而**错误信息自己给出了答案** ✓：估计 2,414 / 连接后 2,407 ✓ ——
    # 差的那 7 行是**连接丢掉的**（内连接只保留两端都有的 ✓）。
    # 所以估计该等于的是「**单表上下推谓词的命中数**」✓，不是连接后的结果 ✗。
    assert first.est_rows == exact, (
        f"{where}：第一步估计 {first.est_rows} 行，而单表上该谓词实际命中 {exact} 行 ✗ "
        f"—— 估计不准（下推没生效？）〔起点 {first.table}；pushed={pushed}〕")
    # 顺带一条不变量 ✓：内连接**只会让行数变少** ✓（多了就说明连接重复了 ✗）
    assert len(truth) <= first.est_rows, (
        f"{where}：连接之后 {len(truth)} 行，比第一步的 {first.est_rows} 行还多 ⇒ "
        f"连接把行数放大了（重复匹配？）✗")


@needs_db
def test_the_boundary_predicate_returns_nothing():
    """**边界档** ✓ —— 谓词压在 `MAX(voteup_count)` 之上 ⇒ 必须**恰好空** ✓。

    ⚠️ **2026-10-11 补的**：原来这一档在 `WITNESSES` 里，阈值写死 `8986` ✗
    （"当时的最大值"✓）。数据一长它**就不再是边界** ✗ ⇒ 这一档还在跑、还是绿的，
    而它**已经不测边界了** ✓ —— 这种悄悄失效比红更坏 ✗（我是在给它搬家时发现的 ✓）。

    ⇒ 值**从数据里算** ✓（`MAX(voteup_count) + 1` ✓）⇒ 永远真的压在边界上 ✓。
    断三件事 ✓：SQLite 那边**空** ✓、自研这边**空** ✓、而且计划自己报的估计**也是 0** ✓
    （空谓词被估成空 ✓ —— 估成几百行说明它根本没看索引 ✓）。
    """
    store = RelationalStore(DB)
    try:
        top = store.execute("SELECT MAX(voteup_count) FROM answers").fetchone()[0]
        assert top is not None, "answers 是空表 ⇒ 这一档没有意义 ✓"
        value = int(top) + 1
        truth = [r[0] for r in store.execute(SQL.format(where=f"answers.voteup_count > {value}"))]
        result = execute_join(store, base="answers", joins=JOINS,
                              where_sql=f"answers.voteup_count > {value}")
        got = [r["answer_id"] for r in result]
        first = result.plan.steps[0]
    finally:
        store.close()
    assert truth == [], f"SQLite 侧就不该有命中（{top} 是最大值 ✓）"
    assert got == [], f"自研这边也该空，实际 {len(got)} 条 ✗"
    assert first.est_rows == 0, (
        f"空谓词的估计应当是 0 ✓，实际 {first.est_rows} ⇒ "
        f"它没看索引、按别的办法估的 ✗〔{result.plan.reason}〕")


@needs_db
def test_on_the_real_database_the_pushdown_shrinks_the_first_step():
    """真库上的下推：**第一步要走的行数真的少了** ✓（这是这条用例的**全部内容** ✓）。

    ⚠️ **2026-10-11 改**：原来三个数全写死 ✗（`n_answers == 3604` ✓、
    `est_rows == 657` ✓、`n_answers - est_rows == 2947` ✓）⇒ 数据一长就红 ✗，
    而**下推本身完全正常** ✓。现在三个数**全部现算** ✓
    （`COUNT(*)` 与下推谓词的命中数 ✓ —— 都是独立来源 ✓）。

    ⚠️ 用例名 2026-10-02 去掉了"**by 6x**" ✗ —— 那个数**本来就不对** ✓：
    老数 3242/620 = 5.23×、新数 3604/657 = 5.49×，都不是 6 ✓
    （"6×"来自更早的 1439/243 = 5.92 ✓）。**名字里别放会变的数** ✓
    （本仓库已因此栽过三次：`seven_tables` / `1439_answers` / `six_kinds` ✓）。
    倍数本身在读数里看得见 ✓，不需要写进名字 ✗。

    下推省了什么 = 结果一样 ✓（上一条用例逐行对拍 ✓）、差别只在第一步过多少行 ✓ ——
    而这只有计划能告诉你 ✓。

    只连 `users`（2 张表）✓：3 张表时不带谓词的起点会是 `questions` ✓，
    那比较的就不是同一个"第一步"了 ✓。
    """
    store = RelationalStore(DB)
    try:
        n_answers = store.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
        hit = store.execute(
            "SELECT COUNT(*) FROM answers WHERE voteup_count > 100").fetchone()[0]
        plain = execute_join(store, base="answers", joins=[("users", "author_id", "user_id")],
                             where_sql=None)
        pushed = execute_join(store, base="answers", joins=[("users", "author_id", "user_id")],
                              where_sql="answers.voteup_count > 100")
        assert plain.plan.steps[0].table == pushed.plan.steps[0].table == "answers"
        assert plain.plan.steps[0].est_rows == n_answers, "不带谓词 ⇒ 第一步就是全表 ✓"
        assert pushed.plan.steps[0].est_rows == hit, (
            f"下推后第一步的估计应当等于实际命中数（{hit} ✓），"
            f"实际 {pushed.plan.steps[0].est_rows} ✗")
        assert "（下推 1 条谓词：answers.voteup_count > 100）" in pushed.plan.reason
        # **下推要真的省** ✓ —— 这条断言才是"下推有用"的可证伪形式 ✓
        assert pushed.plan.steps[0].est_rows < plain.plan.steps[0].est_rows, (
            f"下推之后第一步要走 {pushed.plan.steps[0].est_rows} 行，"
            f"不比不筛的 {plain.plan.steps[0].est_rows} 少 ⇒ 下推白做了 ✗")
        # 结果一样：命中的都在不筛的那一批里（下推只改变**走多少行** ✓）
        assert len(plain) == n_answers, "不筛 ⇒ 全部行 ✓"
        assert len(pushed) == hit, "筛过 ⇒ 命中数 ✓"
        assert {r["answer_id"] for r in pushed} <= {r["answer_id"] for r in plain}
    finally:
        store.close()


@needs_db
def test_on_the_real_database_a_three_column_projection_matches_sqlite():
    """真库上取**三张表各一列**，逐行与 SQLite 相同（投影跨表是第一处容易塌的地方）。"""
    store = RelationalStore(DB)
    try:
        truth = [tuple(r) for r in store.execute(
            """SELECT answers.answer_id, users.name, questions.title FROM answers
               JOIN users ON users.user_id = answers.author_id
               JOIN questions ON questions.question_id = answers.question_id
               WHERE answers.voteup_count > 100 AND users.is_org = 0
               ORDER BY answers.answer_id""")]
        got = sorted(tuple(r[k] for k in ("answer_id", "name", "title")) for r in execute_join(
            store, base="answers", joins=JOINS,
            where_sql="answers.voteup_count > 100 AND users.is_org = 0",
            select=["answers.answer_id", "users.name", "questions.title"]))
    finally:
        store.close()
    # ⚠️ 2026-10-11：`== 657` 那个写死的数去掉 ✗ ——
    # 本意是"**不是两边都空**"✓（注释里那句"具体值也钉一个"✓）⇒ 用**非空 + 下界** ✓。
    assert truth, "SQLite 那一侧不许空 ✓（否则下面的对拍是恒真的 ✗）"
    assert len(got) == len(truth) >= 100, (
        f"命中 {len(got)} 条 / SQLite {len(truth)} 条 —— 要么对不上 ✓，要么谓词失效了 ✗")
    assert got == truth
    assert got[0][0] == min(r[0] for r in truth)      # 具体值也钉一个
