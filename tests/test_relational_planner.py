"""关系查询的存取路径选择。

**这条线的核心命题就是它**：索引第一次有东西可索引。所以用例必须证明
"选择会跟着索引的有无而变"，而不是只证明"它选了一个计划"——
后者在写死一张表的情况下照样过（线 2 的 F15 就是这么栽的）。

## 计划 Step 1 的两条用例在本库上**必然红**，本文件按 Step 3b 改写

Task 5 用实测预言过这件事（`docs/reports/p10_relational_experiments.md` §7 推论 2），
本文件把它落成算术：

```
全表扫 = 1439 × 0.00345                 = 4.965 ms
索引   = 0.008 + 1439 × s × 0.00040     = 0.008 + 0.576·s
打平：  s* = (4.965 - 0.008) / 0.576     = 8.611     > 1
```

`s` 最大只能是 1，所以**这份库上索引永远更便宜**（s = 0.95 时 0.555 ms vs 4.965 ms）。
计划 Step 1 的 `test_a_non_selective_predicate_prefers_the_scan`（s = 0.95 断言全表扫）
与 `test_the_choice_flips_with_selectivity`（同一条 + "必须翻转"）断的正是相反的事。
**阈值一个字符都没改**：把 0.95 改成 0.999 去迁就那个命题，就是本项目叫
"测试分不出对错"的那一类（已出现 40+ 次）。

两条用例的处置（第 4 条 Step 3b 点了名，第 3 条它没提，但假的是同一个命题）：

* `test_the_choice_flips_with_selectivity` —— **名字保留，内容重写**：它证明的改成
  "**模型有翻转点**"（回表变成随机 I/O 时 s* = 0.436 落进 s ≤ 1，选择真的翻），
  而不是"这份数据上有翻转点"。代价断到具体数字。
* `test_a_non_selective_predicate_prefers_the_scan` —— 改成
  `test_on_this_library_the_index_wins_even_at_95_percent`（把**真**结论钉住）
  ＋ 一条在随机 I/O 口径下成立的同名命题（`test_the_choice_flips_...` 里的 `hi`）。

## "用更大的 `n_rows` 展示它落进 s ≤ 1"是反的（计划缺陷，记在 G17）

`s*(n) = (n·a - k)/(n·b)` 对 n **单调上升**，n → ∞ 时收敛到 `a/b = 8.625`：
n = 1439 时 8.611，n = 10⁶ 时 8.625。**加大 n 只会把它推得更远**。
`s* ≤ 1` 反而只在 n ≤ 2.62 行时成立（那时赢的是全表扫，因为一次树查找的固定开销
压过一切）。真正让翻转点回来的是**回表变贵**：`ROW_FETCH_MS ≥ 0.00344`
（比内存里的 0.00040 贵 8.6 倍）。两条方向都在用例里钉住。
"""
from __future__ import annotations

import math
import re
import sqlite3
from pathlib import Path

import pytest

from sentidb.relational import planner, schema, translate
from sentidb.relational.planner import plan_access

N_ROWS = 1439                      # 真库 answers 的行数（Task 2 的验收数字）

# 计划 Step 3 的三个实测常数**在这里再抄一遍**（不是引用 `planner` 的属性）：
# 抄一遍才能让"有人顺手调了常数"在本文件里红。出处：`p10` §7。
ROW_SCAN_MS = 0.00345              # sqlite_scan 在 >9000（0 命中、纯扫描）4.966 ms ÷ 1439
INDEX_SEEK_MS = 0.008              # sqlite_index 在 >9000（只剩查找）
ROW_FETCH_MS = 0.00040             # sqlite_index 六点最小二乘（只取 id）
# 同一份 §7/§6.1 里的宽投影一对（`SELECT answer_id, body_text`）：
# 它是本项目量到的唯一一处"回表比顺序扫一行更贵"的口径（2.29×）
ROW_SCAN_MS_WIDE = 9.057 / 1439    # 0.00629
ROW_FETCH_MS_WIDE = 0.00790

DB = Path(__file__).resolve().parents[1] / "data" / "relational.db"
needs_db = pytest.mark.skipif(
    not DB.is_file(),
    reason=f"真库不在本机（{DB}）；data/ 不入库，所以只在有数据的机器上跑")


# ---------------------------------------------------------------- 常数与基本选择

def test_the_three_constants_are_the_ones_task_5_measured():
    """常数是**标定**，不是调参旋钮：改了它翻转点就换地方，而别处不会有任何反应。"""
    assert planner.ROW_SCAN_MS == ROW_SCAN_MS
    assert planner.INDEX_SEEK_MS == INDEX_SEEK_MS
    assert planner.ROW_FETCH_MS == ROW_FETCH_MS
    assert planner.ROW_FETCH_MS_RANDOM_IO == ROW_FETCH_MS_WIDE


def test_an_indexed_range_predicate_chooses_the_index():
    """计划 Step 1 第 1 条。加两条：`est_rows` 是**命中数**，且两个代价都印在 `reason` 里。"""
    path = plan_access("answers", "voteup_count", ">", selectivity=0.17, n_rows=1439)
    assert schema.indexes_on("answers", "voteup_count") == ("idx_answers_voteup",)
    assert path.kind == "index"
    assert path.index == "idx_answers_voteup"
    assert path.est_rows == 245          # round(1439 × 0.17)：回表的行数，不是表的大小
    assert path.est_rows < 1439
    # "为什么没选另一条"必须带**两个**数字，否则它是一句无法核对的判断。
    # 这里断言**字面量**（不是 `planner._ms(...)` 的返回值）：后者在"格式被改成两位小数"
    # 的实现下会跟着一起变，于是断言自己和自己一致——那正是"测试分不出对错"。
    assert "245 行" in path.reason
    assert "0.106 ms" in path.reason
    assert "4.965 ms" in path.reason
    assert "没选全表扫" in path.reason


def test_an_unindexed_column_falls_back_to_a_full_scan():
    """计划 Step 1 第 2 条：`comment_count` 上没有索引——**不能编一个索引出来**。"""
    path = plan_access("answers", "comment_count", ">", selectivity=0.17, n_rows=1439)
    assert schema.indexes_on("answers", "comment_count") == ()   # 它答"没有"的依据
    assert path.kind == "scan"
    assert path.index is None
    assert path.est_rows == 1439
    assert path.milliseconds == pytest.approx(N_ROWS * ROW_SCAN_MS)
    assert "1439 行 × 0.00345 ms/行 = 4.965 ms" in path.reason
    # 只有一条候选时不该出现"没选…"——那是一句没有对象的套话
    assert "没选" not in path.reason


def test_on_this_library_the_index_wins_even_at_95_percent():
    """**计划 Step 1 第 3 条在本库上是假的**，这条用例钉住真的那一条。

    （原名 `test_a_non_selective_predicate_prefers_the_scan`。它断 s = 0.95 走全表扫，
    而这里索引 0.555 ms vs 全表扫 4.965 ms——**9 倍**。Step 3b 只点了第 4 条。）

    为什么这不是"用例写错了"：`p10` §1 实测的六行里索引都快 11 ~ 800×，
    真库上 SQLite 自己在 s = 0.744（`voteup_count > 0`）与 s = 1.0（`>= 0`）也都选索引。
    """
    path = plan_access("answers", "voteup_count", ">", selectivity=0.95, n_rows=1439)
    assert path.kind == "index"
    assert path.est_rows == 1367
    assert path.milliseconds == pytest.approx(INDEX_SEEK_MS + 1367 * ROW_FETCH_MS)  # 0.555
    assert path.milliseconds < N_ROWS * ROW_SCAN_MS
    assert "回表 1367 行 × 0.0004 ms/行 = 0.5548 ms" in path.reason
    assert "4.965 ms" in path.reason
    assert "没选全表扫" in path.reason


# ---------------------------------------------------------------- 翻转点

def test_the_crossover_selectivity_lies_outside_the_unit_interval_on_this_library():
    """**翻转点算出来是 8.611，而 s 最大只能是 1** —— 这就是"索引永远更便宜"的全部理由。

        全表扫 = 1439 × 0.00345 = 4.965 ms
        索引   = 0.008 + 1439 × s × 0.00040 = 0.008 + 0.5756·s
        打平：  s* = (4.965 - 0.008) / 0.5756 = 8.611

    ⚠️ 这三行原来**互相矛盾** ✗：扫描用 3242、索引式用 1439（两个不同的行数 ✓），
    于是算出 19.4152 —— 而下面断言的 `N_ROWS` 是 **1439**、s* 是 **8.6111** ✗。
    2026-10-02 统一成 `N_ROWS = 1439`（那个常量是 Task 2 的验收数字 ✓，**不跟着数据变** ✗
    —— 这一条验的是**算术**，不是这份库 ✓）。

    数字（8.6111）与解析式**都**断言：解析式让"换了个等价写法"也过关，
    数字才是那个挡得住"把减号写成加号"的东西。
    """
    s_star = planner.crossover_selectivity(N_ROWS)
    assert s_star == pytest.approx(8.6111, rel=1e-4)
    closed_form = ((N_ROWS * ROW_SCAN_MS - INDEX_SEEK_MS)
                   / (N_ROWS * ROW_FETCH_MS))
    assert s_star == pytest.approx(closed_form, rel=1e-12)
    assert s_star > 1, "s* > 1 ⇒ 在 s 的整个定义域里索引都更便宜"
    # 把选择性顶到 1 也一样：这是"本库上不存在翻转点"的直接后果
    top = plan_access("answers", "voteup_count", ">", selectivity=1.0, n_rows=N_ROWS)
    assert top.kind == "index"
    assert top.milliseconds == pytest.approx(INDEX_SEEK_MS + N_ROWS * ROW_FETCH_MS)


def test_a_bigger_table_pushes_the_crossover_further_out_not_in():
    """**计划 Step 3b 第 1 条的方向是反的**（G17）——这条用例把方向钉住。

    `s*(n)` 对 n 单调上升，n → ∞ 收敛到 `ROW_SCAN_MS / ROW_FETCH_MS = 8.625`：

         n = 1439   →  s* = 8.6111
         n = 10⁶    →  s* = 8.6250

    加大 `n_rows` **永远不会**让 s* 落进 s ≤ 1；`s* ≤ 1` 只在
    `n ≤ INDEX_SEEK_MS / (ROW_SCAN_MS - ROW_FETCH_MS) = 2.623` 行时成立——**更小的 n**，
    而且那一侧赢的是全表扫（一次树查找的固定开销压过一切）。
    """
    small = planner.crossover_selectivity(N_ROWS)
    big = planner.crossover_selectivity(10 ** 6)
    assert small < big, "s* 随 n 单调上升 —— 更大的 n 只会把翻转点推得更远"
    assert small > 1 and big > 1
    assert big == pytest.approx(ROW_SCAN_MS / ROW_FETCH_MS, rel=1e-4)   # 8.625，与 n 无关
    # 门槛那一侧：n = 2 时 s* 是负数（任何 s 都全表扫赢），n = 3 就已经翻过去
    assert planner.crossover_selectivity(2) == pytest.approx(-1.375, rel=1e-3)
    assert planner.crossover_selectivity(3) > 1                          # 1.9583
    assert planner.plan_access("answers", "voteup_count", ">", selectivity=1.0,
                               n_rows=2).kind == "scan"
    assert planner.plan_access("answers", "voteup_count", ">", selectivity=1.0,
                               n_rows=3).kind == "index"


def test_the_row_crossover_is_about_three_rows_which_is_why_the_index_wins_here():
    """换一个问法（`crossover_rows`）：**要多少行，索引才开始赢**？

        n*(s) = INDEX_SEEK_MS / (ROW_SCAN_MS - s·ROW_FETCH_MS)
        n*(0.95) = 0.008 / (0.00345 - 0.00038) = 2.606 行

    1439 ≫ 2.6。所以索引赢**不是因为"选择性低"**，而是因为回表比顺序扫**每行更便宜**
    ——这一句是"本库上不存在翻转点"的另一种说法，也是报告里必须写清楚的因果。
    """
    n_star = planner.crossover_rows(0.95)
    assert n_star == pytest.approx(2.606, rel=1e-3)
    assert n_star < N_ROWS
    assert planner.crossover_rows(0.0) == pytest.approx(INDEX_SEEK_MS / ROW_SCAN_MS,
                                                        rel=1e-9)
    # 分母 ≤ 0 ⇒ 索引按行就更便宜 ⇒ 全表扫**永远**翻不了身，返回 inf 而不是某个大数
    assert math.isinf(planner.crossover_rows(0.95, row_fetch_ms=ROW_FETCH_MS_WIDE))
    assert planner.crossover_rows(0.20, row_fetch_ms=ROW_FETCH_MS_WIDE) == \
        pytest.approx(4.278, rel=1e-3)


def test_the_choice_flips_with_selectivity(monkeypatch):
    """**同一个查询、同一张表，只改选择性，存取路径必须翻转。**（计划 Step 1 第 4 条）

    它证明的是**模型有翻转点**，不是"这份数据上有翻转点"：本库的标定下
    `s* = 8.611 > 1`（上一条用例），**在这份数据上永远翻不了**——
    所以原来那句 `assert lo.kind == "index" and hi.kind == "scan"` 必红。
    这里换的是**回表的口径**：回表是一次**随机 I/O** 时它比顺序扫一行更贵
    （`p10` §7 实测的宽投影斜率 0.00790 = 顺序扫的 2.29×），于是

        s* = (1439×0.00345 - 0.008) / (1439×0.00790) = 4.9566/11.368 = 0.4360

    **落进 s ≤ 1**：s = 0.20 走索引、s = 0.95 走全表扫。数据一个字没改，
    改的只是"回表在这里有多贵"——这正是模型该有的样子。

    注意：`crossover_selectivity` 的默认参数是 **def 时**绑定的，
    所以下面必须显式传 `row_fetch_ms`；monkeypatch 只影响 `plan_access` 里那次全局查找。
    """
    s_star = planner.crossover_selectivity(N_ROWS, row_fetch_ms=ROW_FETCH_MS_WIDE)
    assert s_star == pytest.approx(0.4360, rel=1e-3)
    assert 0.0 < s_star < 1.0, "翻转点必须落在 s 的定义域里，否则这条用例什么都没证明"

    monkeypatch.setattr(planner, "ROW_FETCH_MS", ROW_FETCH_MS_WIDE)
    lo = plan_access("answers", "voteup_count", ">", selectivity=0.20, n_rows=N_ROWS)
    hi = plan_access("answers", "voteup_count", ">", selectivity=0.95, n_rows=N_ROWS)
    assert lo.kind == "index" and lo.index == "idx_answers_voteup"
    assert hi.kind == "scan" and hi.index is None, "回表变贵之后选择必须翻转"
    # 两个代价都是**算出来的具体数**，不是"它选了一个计划"
    assert lo.milliseconds == pytest.approx(INDEX_SEEK_MS + 288 * ROW_FETCH_MS_WIDE)
    assert hi.milliseconds == pytest.approx(N_ROWS * ROW_SCAN_MS)         # 4.965
    assert "全表扫 answers.voteup_count >：1439 行 × 0.00345 ms/行 = 4.965 ms" in hi.reason
    assert "没选idx_answers_voteup（10.81 ms）" in hi.reason


def test_the_wide_projection_calibration_puts_the_crossover_inside_the_measured_bracket():
    """**误差方向要有数字**：宽投影那一对常数给出的 s* = 0.796 落在实测区间里。

    `p10` §6.1（同一条 WHERE，投影多取一列 `body_text`）：
        s = 0.744 时 索引 8.430 ms vs 全表扫 9.057 ms ⇒ 索引**仍然略便宜**
    ⇒ 真实的翻转点在 **0.744 之上**（那一档没给更高的点，所以可见上界只有 1.0）。
    模型给 **0.796**，落在 (0.744, 1.0] 里。

    这条用例守的是"模型的量程"：喂对常数它还在量程内；拿只取 id 的 0.00040 去算宽投影
    会得到差一个数量级的结论——所以**翻转点必须连同口径一起报**。
    """
    s_star = planner.crossover_selectivity(
        N_ROWS, row_fetch_ms=ROW_FETCH_MS_WIDE, row_scan_ms=ROW_SCAN_MS_WIDE)
    assert s_star == pytest.approx(0.796, rel=1e-3)
    assert 0.744 < s_star <= 1.0, "模型给的翻转点落在实测区间之外 ⇒ 这个外推不成立"


def test_a_one_row_table_still_prefers_the_scan_because_the_seek_is_not_free():
    """**一次树查找的固定开销是可观测的** —— 计划 Step 4 问"漏掉它会不会红"，答案是会。

    n = 1、s = 1：全表扫 0.00345 ms；索引 0.008（查找）+ 0.0004（回表）= 0.0084 ms。
    索引输在**查找**上；把 `INDEX_SEEK_MS` 从代价里去掉，这条用例立刻翻成 index。
    （顺带：`reason` 用 4 位有效数字也正是为了这一档——两位小数会把两个数都印成 0.00。）
    """
    path = plan_access("answers", "voteup_count", ">", selectivity=1.0, n_rows=1)
    assert path.kind == "scan"
    assert path.milliseconds == pytest.approx(ROW_SCAN_MS)
    # 字面量断言：两位小数的写法会把两个数**都印成 0.00**，那这条用例就该红
    assert "1 行 × 0.00345 ms/行 = 0.00345 ms" in path.reason
    assert "没选idx_answers_voteup（0.0084 ms）" in path.reason


# ---------------------------------------------------------------- 输入校验

def test_an_unknown_table_or_column_raises_a_chinese_error():
    """计划 Step 1 第 5 条（逐字）+ 三处**同样不能静默**的输入。"""
    with pytest.raises(ValueError, match="没有这张表"):
        plan_access("nosuch", "x", ">", selectivity=0.1, n_rows=10)
    with pytest.raises(ValueError, match="没有这一列"):
        plan_access("answers", "nosuch", ">", selectivity=0.1, n_rows=10)
    # 运算符是这里唯一**不影响代价**的输入。不校验它，它就等于被丢掉了，
    # 而"丢掉一个参数、照常返回一个像样的计划"正是本项目最忌讳的形状。
    with pytest.raises(ValueError, match="不认这个运算符"):
        plan_access("answers", "voteup_count", "LIKE", selectivity=0.1, n_rows=10)
    with pytest.raises(ValueError, match="selectivity 必须落在"):
        plan_access("answers", "voteup_count", ">", selectivity=1.5, n_rows=10)
    with pytest.raises(ValueError, match="n_rows 必须是正整数"):
        plan_access("answers", "voteup_count", ">", selectivity=0.1, n_rows=0)


def test_the_comparison_operator_table_is_the_translators():
    """运算符表**只允许有一处定义**（与 G10 那条"括号规则只允许有一处实现"同理）。

    计划器接受的就是翻译器认得的那一套：加一个运算符只加在一边，这条用例立刻红——
    否则规划器会认一个翻译器翻不出来的运算符（或反过来），**不报错**。
    """
    assert planner._COMPARISON_OPS is translate._OP
    for op in translate._OP:
        path = plan_access("answers", "voteup_count", op, selectivity=0.1, n_rows=10)
        assert path.kind == "index"


# ---------------------------------------------------------------- 真库上对拍

# 三条真实谓词：**(列, 运算符, 值, 说明, 命中数下界)**。
#
# ⚠️ **2026-10-11 改**：原来这里还钉着「**期望的路 / 期望的索引 / 期望命中数**」✗
# （`("voteup_count", ">", 500, "index", "idx_answers_voteup", 213)` ✓）——
# 那是**把现场读数当成不变量** ✗（本仓库反复栽的那一类 ✓）：
# 爬虫一扩数据（`answers` 3,604 → 8,410 ✓），`hits` 就从 213 变成 755 ✓
# ⇒ **用例红了，而库是对的** ✗。20 条真数据用例里有 5 条这么红的 ✓。
#
# 现在分成两件事，各自用**独立来源**当真值 ✓：
#
#   * 「**选哪条路才对**」不在这一段断 ✓ —— 那是下一条用例的事 ✓，
#     而它拿 **SQLite 自己的 `EXPLAIN QUERY PLAN`** 当真值 ✓
#     （独立来源 ✓、不随数据长 ✓、而且比以前写死的期望**更强** ✓）；
#   * 这一条只断「**把选中的那条路真的执行出来，行集与裸 SQL 逐条相同**」✓
#     —— 那才是它独有的价值 ✓；
#   * 命中数只留**下界** ✓：它的本意是防"两边都空"式的恒真 ✓
#     （`len(truth) == hits` 那句在原地比两遍同样的数 ✗，拦不住这个 ✓）。
#
# ⚠️ **边界档搬出去了** ✓（见 `test_the_boundary_predicate_is_empty` ✓）：
# 它的值必须**从数据里算**（`MAX(voteup_count) + 1` ✓）才永远真的在边界上 ✓ ——
# 而写死的 `45037` 会随数据长而**不再是最大值** ✗ ⇒ 那一档就悄悄失效了 ✓。
WITNESSES = (
    ("voteup_count", ">", 500, "低选择性", 100),
    ("voteup_count", ">", 0, "高选择性", 1_000),
    ("comment_count", ">", 0, "没有索引的列", 1_000),
)


def _real_con():
    """每次开**新连接**（G15：计划/模式是连接级的；真库全程只读）。"""
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def _path_sql(path, column: str, op: str) -> str:
    """把规划器选的那条路**真的执行出来**：索引路 `INDEXED BY`，全表扫路 `NOT INDEXED`。

    `plan_access` 只选路、不执行，所以"选中的路对不对"必须靠**强制走那条路**再对拍来证明。
    `NOT INDEXED` 那一半是 Task 5 的老办法（G13）。
    """
    hint = f" INDEXED BY {path.index}" if path.kind == "index" else " NOT INDEXED"
    return f"SELECT answer_id FROM answers{hint} WHERE {column} {op} ?"


def _sqlite_choice(con, column: str, op: str, value) -> tuple[str, str | None]:
    """**SQLite 自己**选的路 ✓：返回 `(kind, index)` —— 拿它当**期望** ✓。

    这是"期望从哪来"的分水岭 ✓：写死的期望会随数据长而变成**错的期望** ✗，
    而 SQLite 的计划**永远是对的当下** ✓ ⇒ 用它当真值，判据既不老化 ✓
    也比原来更强 ✓（原来只证明"我们选的和当初记的那条一样" ✗）。

    `EXPLAIN QUERY PLAN` 的输出形如：

        SEARCH answers USING INDEX idx_answers_voteup (voteup_count>?)
        SCAN answers

    ⚠️ **只认这两种形态** ✓；出现别的（`USING COVERING INDEX` 之类 ✓）就当场红 ✓ ——
    那时"我们与 SQLite 一致"这句话要重新想 ✓，而不是把新形态悄悄塞进旧判据 ✓。
    """
    rows = [r[-1] for r in con.execute(
        f"EXPLAIN QUERY PLAN SELECT answer_id FROM answers WHERE {column} {op} ?",
        (value,))]
    assert len(rows) == 1, f"预期一条计划行，收到 {rows}"
    text = rows[0]
    if text.startswith("SCAN answers"):
        return "scan", None
    assert text.startswith("SEARCH answers USING INDEX "), f"没见过的计划形态：{text}"
    return "index", text.split("USING INDEX ", 1)[1].split(" ", 1)[0]


@needs_db
@pytest.mark.parametrize("column,op,value,label,hits_floor", WITNESSES)
def test_the_chosen_path_executes_exactly_the_rows_plain_sql_returns(
        column, op, value, label, hits_floor):
    """**把选中的那条路真的执行出来，行集与裸 SQL 逐条相同** ✓。

    这是这条用例**独有**的价值 ✓ ——「选哪条路才对」是下一条用例的事 ✓
    （它拿 SQLite 自己的计划当真值 ✓）。这里**故意不写死期望的路** ✗：
    写死的话，数据一长（`answers` 3,604 → 8,410 ✓）翻转点就挪了 ✓，
    用例会红，而**库是对的** ✗ —— 那是"现场读数当成不变量" ✗。
    """
    con = _real_con()
    try:
        n_rows = con.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
        hits = con.execute(f"SELECT COUNT(*) FROM answers WHERE {column} {op} ?",
                           (value,)).fetchone()[0]
        path = plan_access("answers", column, op, selectivity=hits / n_rows,
                           n_rows=n_rows)
        truth = sorted(r[0] for r in con.execute(
            f"SELECT answer_id FROM answers WHERE {column} {op} ?", (value,)))
        got = sorted(r[0] for r in con.execute(_path_sql(path, column, op), (value,)))
    finally:
        con.close()

    assert got == truth, (
        f"{label}：强制走 {path.kind}/{path.index}，结果与裸 SQL 不一致 ✓"
        f"（这条如果红，说明**选中的那条路执行错了** ✓，与本用例的期望无关 ✓）")
    assert len(truth) == hits, "两个独立查询（COUNT 与取 id）必须数出同一批 ✓"
    # 非恒真 ✓：它的本意就是"别拿两个空集互相对拍" ✓。
    assert hits >= hits_floor, (
        f"{label}：命中 {hits} 条，连下界 {hits_floor} 都不到 ⇒ "
        f"这条谓词在这个库上已经没意义了 ✓（要换一条谓词，不是放宽这条 ✓）")


@needs_db
@pytest.mark.parametrize("column,op,value,label,hits_floor", WITNESSES)
def test_the_planner_agrees_with_sqlite_itself_about_the_access_path(
        column, op, value, label, hits_floor):
    """**拿 SQLite 自己的计划当真值** ✓（Task 5 的纪律 ✓）：`SEARCH … USING INDEX` 还是 `SCAN`。

    ⚠️ **2026-10-11 改**：期望原来是写死的三元组 ✗（`index/idx_answers_voteup` ✓）⇒
    数据一长就红 ✓，红的还是"库是对的"那种 ✗。现在期望**从 `EXPLAIN QUERY PLAN` 现取** ✓
    ⇒ 判据不老化 ✓，而且**比以前更强** ✓：以前只证明"我们选的和当初记的那条一样" ✗，
    现在证明"我们和 SQLite **此刻**选的一样" ✓。
    """
    con = _real_con()
    try:
        hits = con.execute(f"SELECT COUNT(*) FROM answers WHERE {column} {op} ?",
                           (value,)).fetchone()[0]
        n_rows = con.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
        expect_kind, expect_index = _sqlite_choice(con, column, op, value)
    finally:
        con.close()

    path = plan_access("answers", column, op, selectivity=hits / n_rows,
                       n_rows=n_rows)
    assert hits >= hits_floor, f"{label}：命中 {hits} 条，谓词在这个库上已经不成立 ✓"
    assert (path.kind, path.index) == (expect_kind, expect_index), (
        f"{label}：SQLite 自己选了 {expect_kind}/{expect_index} ✓，"
        f"我们的规划器选了 {path.kind}/{path.index} ✗"
        f"（s = {hits / n_rows:.4f}）—— **这条红才是真问题** ✓")


@needs_db
def test_the_boundary_predicate_is_empty():
    """**边界档** ✓（G16：把 `>` 写成 `>=`、或漏掉 `IS NOT NULL`，只有边界档会现形 ✓）。

    ⚠️ **2026-10-11 改**：谓词的值原来写死 `45037`（"当时 `MAX(voteup_count)`"✗）——
    数据一长，那个值就**不再是最大值** ✗ ⇒ 这一档**悄悄失效** ✓（还在跑 ✓ 但不再是边界 ✓），
    这种失效最坏 ✗：判据看起来还在 ✓。
    ⇒ 现在**从数据里取** `MAX(voteup_count) + 1` ✓ ⇒ 永远真的压在边界上 ✓。

    边界档要断三件事 ✓：命中恰好 **0** ✓、强制走选中的路返回**空** ✓、
    而且 SQLite 自己的计划与我们的选择一致 ✓。
    """
    con = _real_con()
    try:
        top = con.execute("SELECT MAX(voteup_count) FROM answers").fetchone()[0]
        assert top is not None, "answers 是空表 ⇒ 这条用例没有意义 ✓（该跳过 ✓）"
        value = int(top) + 1
        n_rows = con.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
        hits = con.execute("SELECT COUNT(*) FROM answers WHERE voteup_count > ?",
                           (value,)).fetchone()[0]
        expect_kind, expect_index = _sqlite_choice(con, "voteup_count", ">", value)
        path = plan_access("answers", "voteup_count", ">",
                           selectivity=hits / n_rows, n_rows=n_rows)
        got = list(con.execute(_path_sql(path, "voteup_count", ">"), (value,)))
    finally:
        con.close()

    assert hits == 0, f"`voteup_count > {value}` 应当**空**（{top} 是最大值 ✓）"
    assert got == [], f"强制走选中的路也必须空，实际 {len(got)} 条 ✗"
    assert (path.kind, path.index) == (expect_kind, expect_index), (
        f"边界档上我们的选择 {path.kind}/{path.index} 与 SQLite 的 "
        f"{expect_kind}/{expect_index} 不一致 ✗")


@needs_db
def test_on_the_real_database_the_flip_appears_only_under_the_random_io_calibration(
        monkeypatch):
    """真库上的翻转演示：**同一批真实的选择性**，只换回表口径。

    内存口径下索引划算 ✓ ⇒ 选索引；把回表代价换成随机 I/O 的口径 ⇒ 翻成全表扫 ✓。
    两个口径下的**代价数由 s 与常数决定** ✓ ⇒ 数据一长就变 ✗（原来钉死
    `1.1532` / `12.4338` ✓ ⇒ 那一版也是"现场读数当成不变量" ✗）。

    稳定的是**关系** ✓，所以这里断关系 ✓：
      * 两个口径都印出**两条路**的代价 ✓（报告要引的就是它们 ✓）；
      * 而且**选中的那条是更便宜的那条** ✓（决策的依据 ✓）。

    ⚠️ **但这份库上哪一种才是真的** ✓：SQLite 自己在高选择性下也选索引 ✓，
    §1 实测六行索引都快 11 ~ 800× ✓ ⇒ 随机 I/O 那一列是**对磁盘库的预测** ✓，
    不是对这份库的观测 ✓ —— 报告里必须这么写 ✓，不能只说"翻转了" ✓。
    """
    con = _real_con()
    try:
        n_rows = con.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
        hits = con.execute("SELECT COUNT(*) FROM answers "
                           "WHERE voteup_count > 0").fetchone()[0]
    finally:
        con.close()
    s = hits / n_rows
    assert hits > 0 and 0 < s <= 1, f"这条谓词在这份库上应当有命中：{hits}/{n_rows}"

    in_memory = plan_access("answers", "voteup_count", ">", selectivity=s, n_rows=n_rows)
    monkeypatch.setattr(planner, "ROW_FETCH_MS", ROW_FETCH_MS_WIDE)
    random_io = plan_access("answers", "voteup_count", ">", selectivity=s, n_rows=n_rows)

    assert in_memory.kind == "index", (
        f"内存口径下索引应当更划算 ⇒ 选索引 ✓（s = {s:.4f}）")
    assert random_io.kind == "scan", (
        f"随机 I/O 口径下应当**翻**成 全表扫 ✓（s = {s:.4f}）—— "
        f"没翻说明代价模型变了 ✓（那是真的要看的东西 ✓）")

    for path in (in_memory, random_io):
        # reason 的形态（实测）：
        #   用 idx_answers_voteup（answers.voteup_count >）：查找 0.008 ms +
        #   回表 7572 行 × 0.0004 ms/行 = 3.037 ms；没选全表扫（29.01 ms）
        # ⇒ 里面有**四个** ms 数 ✓ —— `0.008`（查找）、`0.0004`（每行）、
        #   `3.037`（**选中那条路的总代价** ✓，在 `=` 后面）、`29.01`（**没选那条** ✓）。
        # ⚠️ 我第一版写的是"恰好两个数"✗ ⇒ 当场红了 ✓ —— 那是**我**没看清形态 ✗，
        # 不是库的问题 ✓。所以这里按**语义**取 ✓：`=` 后面那个是总代价 ✓，
        # 括号里那个是另一条路的代价 ✓。
        chosen = re.search(r"= ([0-9]+(?:\.[0-9]+)?) ms", path.reason)
        assert chosen, f"reason 里应当印出选中那条路的**总代价** ✓：{path.reason}"
        assert float(chosen.group(1)) == pytest.approx(path.milliseconds, rel=0.02), (
            f"reason 里印的总代价应当就是 `milliseconds` ✓：{path.reason}")
        assert re.search(r"（[0-9]+(?:\.[0-9]+)? ms）", path.reason), (
            f"reason 里应当印出**没选那条路**的代价 ✓（报告要引 ✓）：{path.reason}")
    assert "idx_answers_voteup" in in_memory.reason, in_memory.reason
    assert "idx_answers_voteup" in random_io.reason, random_io.reason
