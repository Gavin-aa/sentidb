"""按列的统计 → 估计入口 → 连接规划器（线 5 Task 12）。

## 这个 Task 的范围是"建一套"，不是"接上"（计划顶部 🔴 块）

现有的 16 桶直方图**只覆盖 `timestamp`**（`Statistics` 的字段是
`n_docs / n_live / n_deleted / sources / time_edges / time_counts / analyzed_at`），
而 `_range_fraction` 对认不出的字段 `return 1.0`（= 全部命中）。实测（改前）在
30 行的关系库上：

| 谓词 | 改前 | 改后 |
|---|---|---|
| `answer.voteup_count > 100` | **1.0** | 0.6476（实测 19/30 = 0.6333） |
| `answer.comment_count = 0` | **1.0**（`_equality_fraction` 的 `1/n_live` 兜底 = 1/30 × …） | 0.2（精确：5 个不同取值，整列装得下） |
| `answer.no_such_column > 100` | 1.0 | 1/3，**而且会被念成"这一列没有统计"** |

所以判据从关系侧的**行**来（不是 `docs.jsonl` 那份），字段名是 `表.列`。

## 四条判据（每条先问：什么样的错误实现也能让它通过？）

1. **没有统计的列不许被估成 1.0**（`test_a_column_without_statistics_…`）。
   只断"值 < 1.0"是不够的：一个"对所有认不出的字段返回 0.5"的实现照样过。
   所以**同时**断"这件事被念出来了"（`unknown` / `note`）——
   `1.0` 作为"没有估计器"的默认是诚实的，作为"查不到这一列"的答案是撒谎；
   要分开这两者，光靠数字不够，得有那句话。
2. **换掉这一列的直方图 ⇒ 估计必须变**（`test_the_estimate_follows_…`）。
   数出来的实现不随直方图变——那正是它的特征。这条同时钉住方向：
   换上去的那张分布说"只有 17% 的行大于 100"，估出来就得是 17% 左右，
   不是 83%（运算符反了的实现在这条上红）。
3. **换别的列的直方图 ⇒ 这一列的估计不许变**（`test_the_estimate_does_not_follow_…`）。
   少了它，一个"估计恒为某个常数"的实现照样过第 2 条（两次换的直方图不同，
   `!=` 就成立）。这条自带夹具前提：**换别列的那一次真的换动了**（那列自己的估计变了）。
4. **估计 ≠ 实测，且误差有界**（`test_the_estimate_is_not_exactly_right_…`）。
   **口径**（spec §11 第 6 条，两个数各是哪一个量）：
   `est` = 命中这一列的**比例**（`estimate_selectivity` 的返回值）；
   `actual` = `scan_index` 数出来的**命中行数 ÷ 该表存活行数**。两个都是比例，所以能比。
   上界从数据里取（`max(那一列) + 1`），不写魔数——G115 第 7 条：索引键是字符串，
   `10**18` 在字典序下会静默少返回行。
   **这条单独看是弱的**：一个恒返回 0.5 的实现也能过（0.5 ≠ 0.633 且差 0.13 < 0.5）。
   第 2、3 条才是把"恒常数"关掉的那两条——写在这里，免得读的人以为这条够了。

## 另外几条判据（建了的东西必须有调用方；没被调用的代码要有直接用例）

* `test_the_default_estimator_never_reads_the_column_statistics`：**默认值 `1.0` 不许被动**
  （计划 ⚠️ 块的那条边界）。库里有列统计时，"不注入"必须与"全按 1.0 估"逐字相同。
* `test_the_column_statistics_really_decide_the_join_order`：注进去的估计**真的决定连接顺序**
  （调用方判据），而且**答案一模一样**。
* `test_the_injection_point_and_the_public_entry_agree`：注入点与公开入口**共用一处算术**
  （两份实现迟早分叉，而分叉时什么都不会报错）。
* `test_every_operator_…`（两条）：取值计数与分桶两条路上的运算符**各归各位**——
  它们在本 Task 之外没有别的调用点。
* `test_column_statistics_are_not_silently_dropped_when_writing`：列统计不落盘，
  而"不落盘"必须是**报错**，不是静默丢掉。
* `test_the_two_collectors_…`：两条采集路的**口径**（含墓碑、空列不给统计、NULL 不计入）。
* `test_the_field_split_agrees_with_the_executor`：两个命名空间之间的桥**逐字对拍**——
  这条一致性在公开面上**观测不到**（形状不对的字段在 executor 那一侧会先报错，
  根本到不了估计器），一个观测不到的不变量只能直接对拍。
"""
from __future__ import annotations

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.optimizer import stats as opt_stats
from sentidb.predicate import _COMPARE_OPS, parse
from sentidb.relational import executor, join
from sentidb.relational.join import execute_join

#: 三表连接：`answer` 30 行、`question` 6 行、`user` 12 行（口径与 Task 11 的夹具同档）。
JOINS = [("user", "author_id", "src_id"), ("question", "question_id", "src_id")]
ANSWERS = 30
QUESTIONS = 6
USERS = 12


def uid(i: int) -> str:
    return f"{i + 1:032x}"


def est(stats, expr: str) -> float:
    """**走真实入口**：谓词 AST + 一份统计。

    不测 `_range` / `_equality` 这类私有名——它们是实现细节，钉住私有名会让
    "换一种实现但行为对"变成红（本仓库为这条栽过）。
    """
    return opt_stats.estimate_selectivity(parse(expr), stats)


@pytest.fixture
def world(tmp_path):
    """30 / 12 / 6 行的关系库，三列各自落在**不同的统计形态**上（这是刻意的）：

    * `voteup_count = i*10`：30 个不同取值 > 16 ⇒ **分桶**（判据 4 要的就是这条近似）；
    * `comment_count = i % 5`：5 个不同取值 ⇒ **精确取值计数**（判据里的数字能手算）；
    * `author_id`：10 个不同取值的**文本** ⇒ 取值计数（非数值那条路的直接用例）。
    """
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    for i in range(USERS):
        store.put_row(EntityKey("user", uid(i)),
                      {"name": f"用户{i}", "follower_count": i * 3, "answer_count": i})
    for i in range(QUESTIONS):
        store.put_row(EntityKey("question", 3001 + i), {"title": f"问题{i}", "created_at": i})
    for i in range(ANSWERS):
        store.put_row(EntityKey("answer", 1000 + i),
                      {"author_id": uid(i % 10),
                       "question_id": 3001 + (i % QUESTIONS),
                       "body_text": f"正文 {i}",
                       "voteup_count": i * 10,
                       "comment_count": i % 5,
                       "created_at": i})
    yield store
    store.close()


def _vector_snapshot() -> opt_stats.Statistics:
    """线 3 那一路的一份手写快照：**没有列统计**、时间直方图照旧（8 条、4 桶）。"""
    return opt_stats.Statistics(
        n_docs=8, n_live=8, n_deleted=0, sources={"weibo": 4, "zhihu": 4},
        time_edges=(0.0, 1.0, 2.0, 3.0, 4.0), time_counts=(2, 2, 2, 2),
        analyzed_at="x", seconds=0.0)


# ---------------------------------------------------------------- 判据 1：未知列不许被估成 1.0


def test_a_column_without_statistics_is_not_reported_as_all_rows(world):
    """**先钉住那条兜底。** 改前它对认不出的字段 `return 1.0`——"未知"被当成"全部命中"。

    只断 `< 1.0` 挡不住"对所有认不出的字段返回 0.5"的实现，所以这里**同时**断三样：
    值不是 1.0、这一列被记为"没有统计"、理由被念出来（带字段名）。
    """
    stats = world.column_statistics()
    # 夹具前提：这一列**真的**没有统计，而它旁边那一列**真的**有（否则下面在测别的东西）
    assert not stats.has_column_statistic("answer", "no_such_statistic_column")
    assert stats.has_column_statistic("answer", "voteup_count")

    got = opt_stats.explain_selectivity(parse("answer.no_such_statistic_column > 100"), stats)
    assert got.fraction < 1.0, "没有统计的列被估成 1.0——「未知」被当成了「全部命中」"
    assert [item.field for item in got.unknown] == ["answer.no_such_statistic_column"]
    assert "没有列统计" in got.note
    assert "answer.no_such_statistic_column" in got.note

    # **等值那一支也一样**（它是另一条兜底：`_equality` 从前给 `1/n_live`）
    equal = opt_stats.explain_selectivity(parse("answer.no_such_statistic_column = 100"), stats)
    assert equal.fraction < 1.0
    assert [item.field for item in equal.unknown] == ["answer.no_such_statistic_column"]

    # 反过来：**有统计的列不许被念成"未知"**（否则那句话就成了套话）
    known = opt_stats.explain_selectivity(parse("answer.voteup_count > 100"), stats)
    assert known.unknown == () and known.note == ""
    assert known.fraction != 1.0, "有统计的列也不该落在 1.0 上（这条库上它不是全中）"


def test_the_unknown_column_is_reported_through_a_conjunction_and_deduplicated(world):
    """未知这件事要**穿过 `and` / `or` / `not` / `in` 往上传**，且同一列只念一遍。

    少了这条，一个"只在最外层 `Compare` 上记未知"的实现照样过判据 1
    （树的形状一换，那句话就没了）。去重则是"别把同一列念三遍"——
    念三遍的提示读起来像三列都没有统计。
    """
    stats = world.column_statistics()
    unknown = "answer.no_such_statistic_column"
    for expr in (f"{unknown} > 100 and answer.voteup_count > 100",
                 f"{unknown} > 100 or answer.voteup_count > 100",
                 f"not {unknown} > 100",
                 f"{unknown} in [1, 2, 3]",
                 f"{unknown} > 100 and {unknown} < 5"):
        got = opt_stats.explain_selectivity(parse(expr), stats)
        assert [item.field for item in got.unknown] == [unknown], (
            f"{expr}：未知没有被传上来，或者被念了不止一遍")
        assert "没有列统计" in got.note


def test_a_distribution_that_cannot_answer_is_not_a_conclusion(world):
    """"这一列没有统计"与"这份统计答不了这一问"要分得开——两句话，两个理由。

    `answer.author_id` 是文本列，拿它跟一个数比（`> 100`）在 Python 里是 `TypeError`。
    静默按"不匹配"算等于给出**结论 0**，而真相是"这个比较没有意义"。
    """
    stats = world.column_statistics()
    got = opt_stats.explain_selectivity(parse("answer.author_id > 100"), stats)
    assert got.fraction == pytest.approx(opt_stats.UNKNOWN_RANGE_SELECTIVITY)
    assert [item.field for item in got.unknown] == ["answer.author_id"]
    # 两条来路要**分得开**：这一条是"答不了"，不是"没有统计"
    assert "答不了" in got.unknown[0].reason
    assert "没有列统计" not in got.unknown[0].reason
    assert "估不了" in got.note
    # 分桶那条路的同一件事：`voteup_count > '正文'` 也答不了（字面量转不成数）
    buckets = opt_stats.explain_selectivity(parse("answer.voteup_count > '正文'"), stats)
    assert buckets.fraction == pytest.approx(opt_stats.UNKNOWN_RANGE_SELECTIVITY)
    assert [item.field for item in buckets.unknown] == ["answer.voteup_count"]
    assert "答不了" in buckets.unknown[0].reason


# ---------------------------------------------------------------- 判据 2 / 3：估计真的读那一列


def test_the_estimate_follows_the_histogram_of_that_column(world):
    """换掉这一列的直方图 ⇒ 估计**必须变**，而且方向要对。

    换上去的分布说"30 行里只有 5 行大于 100"（`edges=(0,100,200,300)`、
    `counts=(25,4,1)`：100 那里的桶边界恰好落在谓词的端点上），所以估计必须落在
    0.17 附近——一个"读了直方图但把 `>` 当成 `<`"的实现会给出 0.83，这条会红。
    """
    stats = world.column_statistics()
    before = est(stats, "answer.voteup_count > 100")
    swapped = opt_stats.with_column_histogram(stats, "answer", "voteup_count",
                                              edges=(0, 100, 200, 300),
                                              counts=(25, 4, 1))
    after = est(swapped, "answer.voteup_count > 100")
    assert before != after, "换了这一列的直方图估计却不变——它没读这一列"
    assert after == pytest.approx(5 / 30, abs=0.01), (
        f"换上去的分布说 5/30 大于 100，估出来却是 {after:.4f}——方向或者桶摊分错了")
    # 原样本上这一列是**分桶**的（判据 4 的前提，写在这里免得它被悄悄改成取值计数）
    assert stats.column_of("answer.voteup_count").counts
    assert not stats.column_of("answer.voteup_count").values


def test_the_estimate_does_not_follow_another_columns_histogram(world):
    """**反向**：换**别的列**的直方图，这一列的估计**不许变**。

    少了这一条，一个"估计恒为某个常数"的实现照样过判据 2。夹具前提自己带：
    换别列的那一次**真的换动了**（那一列自己的估计变了），否则"没变"是恒真的。
    """
    stats = world.column_statistics()
    before = est(stats, "answer.voteup_count > 100")
    other_before = est(stats, "answer.comment_count > 3")
    swapped = opt_stats.with_column_histogram(stats, "answer", "comment_count",
                                              edges=(0, 1, 2, 3, 4, 5),
                                              counts=(1, 1, 1, 1, 25))
    after = est(swapped, "answer.voteup_count > 100")
    other_after = est(swapped, "answer.comment_count > 3")

    assert other_before != other_after, "夹具前提：换的那一列自己都没变，这条判据当场空转"
    assert before == after, "换了**别的列**的直方图，这一列的估计跟着变了——它认错了列"


# ---------------------------------------------------------------- 判据 4：估计 ≠ 实测，误差有界


def test_the_estimate_is_not_exactly_right_and_the_error_is_bounded(world):
    """口径：`est` 是**比例**（估计的返回值），`actual` 是**命中行数 ÷ 该表存活行数**。

    上界从数据里取（`max(那一列) + 1`）：索引键是字符串，写魔数上界会**静默少返回行**
    （G115 第 7 条）。
    """
    stats = world.column_statistics()
    table, column, value = "answer", "voteup_count", 100
    est_ratio = est(stats, f"{table}.{column} > {value}")

    rows = [row for _key, row in world.all_rows(table)]
    assert rows, "夹具是空的——判据当场空转"
    hi = max(row[column] for row in rows) + 1
    actual_rows = len(world.scan_index(table, column, value + 1, hi))
    assert actual_rows > 0, "夹具里没人满足这个谓词——这条判据会退化成恒真"
    actual_ratio = actual_rows / len(rows)

    assert est_ratio != actual_ratio, "估计恰好等于实测比例——它很可能是数出来的"
    assert abs(est_ratio - actual_ratio) < 0.5, \
        f"误差太大：估 {est_ratio:.3f} 实 {actual_ratio:.3f}"
    # 口径写死：19/30（实测）——数字不写死的话，"两边都算错"也能对上
    assert (actual_rows, len(rows)) == (19, 30)


# ---------------------------------------------------------------- 边界：那个不许动的默认值


def test_the_default_estimator_never_reads_the_column_statistics(world):
    """`selectivity_of=None` 是"**我没有估计器**"（上界口径），不是"用库里的统计"。

    这是计划 ⚠️ 块划的那条线：`1.0` 作为"没有估计器"的默认是诚实的，**不许动**。
    这条判据正是它的守卫——库里**有**列统计时，"不注入"必须与"显式全按 1.0 估"
    逐字相同（顺序、每步估计行数）。

    计划 ⚠️ 块说"Task 11 的用例钉着它"，而那条用例传的是
    `selectivity_of=lambda *a: 1.0`（**显式注入**）——它钉的是注入点的语义，
    不是默认值。实测把 `_every_row` 改成 `0.333`，Task 11 那 27 条**一条都不红**
    （本 Task 的变异测量里 M21 是这么读出来的）。所以这条判据补在这里。
    """
    stats = world.column_statistics()
    where = parse("answer.comment_count = 0")
    default = execute_join(world, base="answer", joins=JOINS, where=where)
    explicit = execute_join(world, base="answer", joins=JOINS, where=where,
                            selectivity_of=lambda *a: 1.0)
    injected = execute_join(world, base="answer", joins=JOINS, where=where,
                            selectivity_of=stats.selectivity_of)

    assert default.order == explicit.order == ("question", "answer", "user")
    assert default.plan.reason == explicit.plan.reason
    # 口径写死：全按 1.0 估 ⇒ 每张表的估计行数就是它自己的行数
    assert {step.table: step.est_rows for step in default.plan.steps} == \
        {"question": 6, "answer": 30, "user": 12}
    assert injected.order[0] == "answer", "注入了列统计，起点却不是被估成 6 行的 answer"
    assert default.order != injected.order, "夹具前提：默认与注入的起点必须真的不同"


# ---------------------------------------------------------------- 调用方：估计真的决定了顺序


def test_the_column_statistics_really_decide_the_join_order(world):
    """判据 2 的"调用方判据"：注进去的估计**真的被用上**，而且**答案一模一样**。

    口径（写清两边各是哪一个量）：`answer.comment_count = 0` 的真实命中是 6 行
    （`i % 5` 在 i ∈ [0,30) 上有 6 个 0），取值计数给出的比例是 6/30 = 0.2，
    `plan_join` 的估计行数是 `round(30 × 0.2) = 6`；`question` 没有谓词 ⇒ 6 行。
    两个 6 打平，而打平时**优先基表** ⇒ 起点从 `question` 换成 `answer`。
    """
    stats = world.column_statistics()
    where = parse("answer.comment_count = 0")
    with_stats = execute_join(world, base="answer", joins=JOINS, where=where,
                              selectivity_of=stats.selectivity_of)
    all_ones = execute_join(world, base="answer", joins=JOINS, where=where,
                            selectivity_of=lambda *a: 1.0)

    assert with_stats.plan.steps[0].table == "answer"
    assert with_stats.plan.steps[0].est_rows == 6          # round(30 × 0.2)
    assert all_ones.plan.steps[0].table == "question"
    assert all_ones.plan.steps[0].est_rows == 6            # 6 行 × 1.0
    assert with_stats.order != all_ones.order
    assert sorted(row["answer.src_id"] for row in with_stats) == \
        sorted(row["answer.src_id"] for row in all_ones), "换了估计就换了答案"


def test_the_injection_point_and_the_public_entry_agree(world):
    """注入点与公开入口**共用一处算术**——两份实现迟早分叉，而分叉时不报错。

    口径：唯一的差别是公开入口那一次下界夹取（`1/n_live`）。所以这里挑的谓词
    都落在下界之上（`1/30`），两个数应当**逐位相同**。
    """
    stats = world.column_statistics()
    cases = [(("answer", "voteup_count", ">", 100), "answer.voteup_count > 100"),
             (("answer", "comment_count", "=", 0), "answer.comment_count = 0"),
             (("answer", "comment_count", "<=", 3), "answer.comment_count <= 3"),
             (("answer", "author_id", "=", uid(0)), f"answer.author_id = '{uid(0)}'"),
             (("answer", "no_such_statistic_column", ">", 100),
              "answer.no_such_statistic_column > 100")]
    for (table, column, op, value), expr in cases:
        injected = stats.selectivity_of(table, column, op, value)
        assert injected == pytest.approx(est(stats, expr)), (
            f"{expr}：注入点给 {injected}，公开入口给 {est(stats, expr)}——两处算术分家了")
        assert 0.0 <= injected <= 1.0
    # 下界那一次只属于公开入口：没出现过的取值在注入点上就是**精确的 0**
    # （口径：下界是 `1/n_live`，而这份快照的 `n_live` 是**三张表加起来**的 48 行）
    assert stats.selectivity_of("answer", "author_id", "=", "nosuch") == 0.0
    assert est(stats, "answer.author_id = 'nosuch'") == pytest.approx(1 / 48)


# ---------------------------------------------------------------- 两条路上的运算符各归各位


@pytest.mark.parametrize("op", _COMPARE_OPS)
def test_every_operator_is_answered_exactly_on_a_low_cardinality_column(op, world):
    """取值计数那条路：**整列的分布都在手里**，所以每个运算符的答案都能手算。

    `comment_count = i % 5`、30 行 ⇒ 每个取值恰好 6 行（比例 0.2）。
    两两互补（`< 3` + `>= 3` = 1）与"`<` 与 `<=` 差一个取值"这两条，
    合起来才说明运算符**各归各位**——只断"返回了一个数"的话，
    一个把所有运算符都当 `=` 的实现照样过。
    """
    column = world.column_statistics().column_of("answer.comment_count")
    assert column.values and not column.counts, "夹具前提：这条列该走取值计数那条路"
    want = {"=": 0.2, "==": 0.2, "!=": 0.8, "<>": 0.8,
            "<": 0.6, "<=": 0.8, ">": 0.2, ">=": 0.4}[op]
    assert column.fraction(op, 3) == pytest.approx(want)
    assert column.fraction("<", 3) + column.fraction(">=", 3) == pytest.approx(1.0)
    assert column.fraction("<", 3) < column.fraction("<=", 3)
    assert column.fraction(">", 3) < column.fraction(">=", 3)


@pytest.mark.parametrize("op", _COMPARE_OPS)
def test_every_operator_is_answered_on_a_bucketed_column(op, world):
    """分桶那条路（`voteup_count`：30 个不同取值 ⇒ 桶）：每个运算符都要有答复。

    这里不断具体数字（桶内摊分是近似），断的是**形状**：答得出、落在 [0,1]、
    而且两两互补。它同时是"运算符表不许漏项"的判据——漏一个就会返回 `None`
    （"答不了"），而那会把一次普通的比较说成"未知"。
    """
    column = world.column_statistics().column_of("answer.voteup_count")
    assert column.counts and not column.values, "夹具前提：这条列该走分桶那条路"
    got = column.fraction(op, 100)
    assert got is not None and 0.0 <= got <= 1.0
    assert column.fraction("<", 100) + column.fraction(">=", 100) == pytest.approx(1.0)
    # 整数列的 `<= v` 恰好是 `< v+1`（与 `>= v` 互补），所以 `<` 与 `<=` **必须**不同；
    # 浮点列上它们相同——那是刻意的（直方图给不出单点的质量）
    assert column.fraction("<", 100) < column.fraction("<=", 100)
    fine = opt_stats.ColumnHistogram(kind="demo", column="score", n_rows=4,
                                     edges=(0.0, 1.0, 2.0), counts=(2, 2), integral=False)
    assert fine.fraction("<", 1.0) == fine.fraction("<=", 1.0)
    assert fine.fraction(">", 1.0) == fine.fraction(">=", 1.0)


def test_a_point_estimate_stays_a_proportion():
    """`列 = v` 的桶内均匀估计**必须夹在 [0,1]**。

    桶宽小于 1 时 `条数 / (n_rows × 桶宽)` 会大于 1（4 行全落在一个宽 0.5 的桶里 ⇒ 2.0）。
    公开入口的最后一次夹取会盖住它，所以这一条**只能直接测 `fraction`**
    （那正是"没被调用的代码要有直接用例"）。
    """
    fine = opt_stats.ColumnHistogram(kind="demo", column="score", n_rows=4,
                                     edges=(0.0, 0.5, 1.0), counts=(4, 0), integral=False)
    assert fine.fraction("=", 0.2) == pytest.approx(1.0)
    assert fine.fraction("!=", 0.2) == pytest.approx(0.0)
    # 覆盖范围之外的取值是**结论 0**（直方图的端点是从数据里取的）
    assert fine.fraction("=", 9.0) == 0.0


# ---------------------------------------------------------------- 采集的口径


def test_the_two_collectors_read_two_different_files(world):
    """关系侧那份：**没有库级时间维度**、来源是 kind、列统计按 `(kind, 列)` 挂。

    线 3 那份一个列统计都不产出（它认裸名），关系侧这份一个时间直方图都不产出
    （它认 `表.列`）。两边的字段名空间没有桥，所以这必须是两条路。
    """
    relational = world.column_statistics()
    assert (relational.n_docs, relational.n_live, relational.n_deleted) == \
        (ANSWERS + USERS + QUESTIONS, ANSWERS + USERS + QUESTIONS, 0)
    assert relational.sources == {"user": USERS, "question": QUESTIONS, "answer": ANSWERS,
                                  "article": 0, "pin": 0}
    assert relational.time_edges == () and relational.time_counts == ()
    assert relational.bins == 0
    assert ("answer", "voteup_count") in relational.columns

    vector = _vector_snapshot()
    assert vector.columns == {} and vector.bins == 4
    # 裸名在关系侧那份上**没有列统计**，`表.列` 在线 3 那份上也没有：
    # 于是"两份快照各自认自己那套字段"这件事是可读的
    assert relational.column_of("timestamp") is None
    assert vector.column_of("answer.voteup_count") is None


def test_a_table_with_no_rows_contributes_no_column_statistics(tmp_path):
    """空表 / 整列全空的列**不给统计**——零个样本不是分布。

    给了的话，`那一列 = 0` 会估成"一条都不命中"，而从"没看到"推不出这个结论。
    """
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    store.put_row(EntityKey("answer", 1), {"voteup_count": 5})
    stats = store.column_statistics()
    assert stats.has_column_statistic("answer", "voteup_count")
    assert not stats.has_column_statistic("answer", "body_text")     # 这一行里没有它
    assert not stats.has_column_statistic("article", "like_count")   # 整张表一行都没有
    assert stats.sources["article"] == 0 and stats.sources["answer"] == 1
    store.close()


def test_the_relational_snapshot_counts_tombstones_the_way_the_class_says(tmp_path):
    """口径：`n_docs` **含墓碑**、`n_live` 是扫到的存活行、分布的分母是**存活**行。

    同一个身份写第二遍会下掉旧行（记墓碑）——`rows_in` 数的是行号空间（2），
    `all_rows` 只给存活的那一行（1）。三个数各自是哪一个量，这条用例写死。
    """
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    store.put_row(EntityKey("answer", 1), {"voteup_count": 5})
    store.put_row(EntityKey("answer", 1), {"voteup_count": 7})
    stats = store.column_statistics()
    assert (stats.n_docs, stats.n_live, stats.n_deleted) == (2, 1, 1)
    column = stats.column_of("answer.voteup_count")
    assert column.n_rows == 1, "分布的分母把墓碑行也算进去了"
    assert column.values == {7: 1}
    store.close()


def test_null_values_are_not_rows_of_that_column(tmp_path):
    """`None` 不计入这一列的行数，也不进分布——它与"这一列等于 None"不是一件事。"""
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    store.put_row(EntityKey("answer", 1), {"voteup_count": None, "comment_count": 0})
    store.put_row(EntityKey("answer", 2), {"voteup_count": 5, "comment_count": 1})
    stats = store.column_statistics()
    assert stats.column_of("answer.voteup_count").n_rows == 1
    assert stats.column_of("answer.voteup_count").values == {5: 1}
    assert stats.column_of("answer.comment_count").n_rows == 2
    store.close()


def test_a_column_with_too_many_distinct_values_is_left_without_statistics(world, monkeypatch):
    """取值多到不值得整列记下来的**非数值**列：**不给统计**（说"没有"，不是猜一个）。

    截断过的取值计数会让"没记下来的那个值"估成"一条都不命中"——那是**错的结论**。
    （`body_text` 有 30 个不同取值，把上限压到 10 就能走到这条路。）
    """
    monkeypatch.setattr(opt_stats, "COLUMN_VALUE_LIMIT", 10)
    stats = world.column_statistics()
    assert not stats.has_column_statistic("answer", "body_text")
    assert stats.has_column_statistic("answer", "author_id")     # 10 个取值 ≤ 上限
    got = opt_stats.explain_selectivity(parse("answer.body_text = '正文 7'"), stats)
    assert got.unknown and got.fraction != 1.0


# ---------------------------------------------------------------- 落盘：不许静默丢


def test_column_statistics_are_not_silently_dropped_when_writing(world, tmp_path):
    """列统计**不落盘**，而"不落盘"必须是**当场报错**，不是静默丢掉。

    静默丢掉的后果很具体：`write()` 之后再 `read()`，估计器退回"这一列没有统计"
    ——一个看不出的降级，而它与"这一列真的没采到"长得一模一样。
    线 3 那份照旧能落盘、能读回来（v1 格式一个字没改）。
    """
    relational = world.column_statistics()
    assert relational.columns
    with pytest.raises(ValueError, match="列统计"):
        opt_stats.to_json(relational)

    vector = _vector_snapshot()
    payload = opt_stats.to_json(vector)
    assert "columns" not in payload
    path = opt_stats.write(tmp_path, vector)
    assert path.is_file()
    back = opt_stats.read(tmp_path)
    assert back.columns == {} and back.time_counts == vector.time_counts


# ---------------------------------------------------------------- 契约：形状错了当场报错


def test_a_statement_that_contradicts_itself_is_rejected_at_construction():
    """列统计的四种自相矛盾形状：**构造期就拒绝**，别等估计时才以别的面目出现。

    一张自相矛盾的分布不会让查询失败，只会让规划器选出一个理由说不通的计划。
    """
    kwargs = dict(kind="answer", column="n", n_rows=4)
    with pytest.raises(ValueError, match="恰好给一种"):
        opt_stats.ColumnHistogram(**kwargs, edges=(0.0, 1.0), counts=(4,),
                                  values={0: 4})
    with pytest.raises(ValueError, match="恰好给一种"):
        opt_stats.ColumnHistogram(**kwargs)                       # 一种都不给
    with pytest.raises(ValueError, match="edges 必须比 counts 多一个"):
        opt_stats.ColumnHistogram(**kwargs, edges=(0.0, 1.0), counts=(2, 2))
    with pytest.raises(ValueError, match="对不上"):
        opt_stats.ColumnHistogram(**kwargs, edges=(0.0, 1.0, 2.0), counts=(1, 1))
    with pytest.raises(ValueError, match="n_distinct"):
        opt_stats.ColumnHistogram(**kwargs, n_distinct=3, values={0: 2, 1: 2})

    good = opt_stats.ColumnHistogram(**kwargs, edges=(0.0, 1.0, 2.0), counts=(2, 2))
    with pytest.raises(ValueError, match="挂错了地方"):
        opt_stats.Statistics(n_docs=4, n_live=4, n_deleted=0, sources={"answer": 4},
                             columns={("answer", "other"): good}, analyzed_at="x")
    with pytest.raises(ValueError, match="两个非空字符串"):
        opt_stats.Statistics(n_docs=4, n_live=4, n_deleted=0, sources={"answer": 4},
                             columns={"answer.n": good}, analyzed_at="x")
    with pytest.raises(ValueError, match="列统计必须是 ColumnHistogram"):
        opt_stats.Statistics(n_docs=4, n_live=4, n_deleted=0, sources={"answer": 4},
                             columns={("answer", "n"): 4}, analyzed_at="x")
    # 时间维度**允许缺席**（关系侧那份就是缺席的），但"只给一半"仍然报错
    ok = opt_stats.Statistics(n_docs=4, n_live=4, n_deleted=0, sources={"answer": 4},
                              analyzed_at="x")
    assert ok.time_counts == () and ok.bins == 0
    with pytest.raises(ValueError, match="时间直方图"):
        opt_stats.Statistics(n_docs=4, n_live=4, n_deleted=0, sources={"answer": 4},
                             time_edges=(0.0, 1.0), time_counts=(1, 2), analyzed_at="x")


def test_the_column_statistics_are_read_only_after_construction():
    """构造时把传进来的 dict 复制一份：调用方之后改它**不该**影响这份统计。"""
    values = {0: 2, 1: 2}
    column = opt_stats.ColumnHistogram(kind="answer", column="n", n_rows=4,
                                       n_distinct=2, values=values)
    values[2] = 99
    assert column.values == {0: 2, 1: 2}

    columns = {("answer", "n"): column}
    stats = opt_stats.Statistics(n_docs=4, n_live=4, n_deleted=0, sources={"answer": 4},
                                 columns=columns, analyzed_at="x")
    columns.clear()
    assert stats.has_column_statistic("answer", "n")


def test_the_injection_point_validates_what_it_is_asked(world):
    """注入点是公开方法：参数形状不对**当场报错**，不猜一张表。

    它被当成可调用对象注入（`join._asked` 只校验**返回值**），所以参数这一侧
    得自己守：表名/列名不是字符串、或者里面带点（拼出来就不是 `表.列` 了）。
    """
    stats = world.column_statistics()
    for table, column in ((None, "n"), ("answer", None), ("", "n"), ("answer", ""),
                          ("answer.x", "n"), ("answer", "x.y")):
        with pytest.raises(ValueError):
            stats.selectivity_of(table, column, ">", 1)
    with pytest.raises(ValueError):
        stats.has_column_statistic("answer", None)
    with pytest.raises(ValueError):
        stats.has_column_statistic(None, "n")


def test_a_dotted_field_that_is_not_a_column_is_unknown_not_all_rows(world):
    """形状不对的 `表.列`（两个点）落到"未知"那一支，**不许**被当成裸名走内置分支。

    它在执行器那一侧会先报错（`_split_field` 要求恰好一个点），所以这条路的**行为**
    在公开面上观测不到——但"认不出就按未知"这句话必须对**所有**认不出的形状成立。
    """
    stats = world.column_statistics()
    got = opt_stats.explain_selectivity(parse("answer.voteup_count.more > 100"), stats)
    assert got.fraction == pytest.approx(opt_stats.UNKNOWN_RANGE_SELECTIVITY)
    assert [item.field for item in got.unknown] == ["answer.voteup_count.more"]


# ---------------------------------------------------------------- 命名空间之间的桥


def test_the_field_split_agrees_with_the_executor():
    """两个命名空间之间的桥：`optimizer` 这一层自己拆 `表.列`（它不认识 `relational`），
    规则必须与 `executor._split_field` **逐字相同**。

    **为什么这里破例钉了一个私有名**：这条一致性在公开面上**观测不到**——
    形状不对的字段在 `executor` 那一侧会先报错，根本到不了估计器。一个观测不到的
    不变量只能直接对拍，否则它只能靠"我记得它们一样"。
    """
    for field in ("answer.voteup_count", "a.b", "timestamp", "doc_id", "source",
                  "a.b.c", ".x", "x.", "", "answer.src_id"):
        try:
            theirs = executor._split_field(field)
        except ValueError:
            theirs = None
        assert opt_stats._split_column(field) == theirs, f"{field!r} 两处拆得不一样"
    assert opt_stats._split_column(7) is None        # 不是字符串：**不是**去 `.count`


def test_the_bare_names_keep_their_old_branches():
    """内置那四项（裸名）走**老分支**：它们的规则一个字没改。

    这条同时也是"新加的列统计路不许把裸名吃掉"的守卫——`source` 等值精确、
    `timestamp` 走库级直方图、`doc_id` 走均匀假设（四条比较运算）。
    """
    vector = _vector_snapshot()
    assert est(vector, "source = 'weibo'") == pytest.approx(0.5)
    assert est(vector, "source = 'nosuch'") == pytest.approx(0.125)     # 下界 1/8
    assert est(vector, "timestamp < 1") == pytest.approx(2 / 8)
    assert est(vector, "timestamp >= 3") == pytest.approx(2 / 8)
    assert est(vector, "doc_id < 4") == pytest.approx(0.5)
    assert est(vector, "doc_id >= 4") == pytest.approx(0.5)
    for expr in ("source = 'weibo'", "timestamp < 1", "doc_id = 3"):
        assert opt_stats.explain_selectivity(parse(expr), vector).unknown == ()


def test_an_unknown_node_type_is_still_the_upper_bound():
    """**认不出来的节点类型仍然是 1.0**（上界口径）——它与"这一列没有统计"是两件事。

    这是计划 ⚠️ 块反复强调的那条界线：改的只是"我有估计器但没数据"那一档；
    "我没法分析这个对象"那一档（还有 `join._every_row`、`selectivity=None`）
    **一个字都不许动**。这条用例专门钉住它，免得下一轮有人顺手把它们一起改了。
    """
    from sentidb.predicate import _Base

    class Alien(_Base):
        def evaluate(self, doc, event_id) -> bool:      # pragma: no cover - 不被调用
            return True

        def to_text(self) -> str:                       # pragma: no cover - 不被调用
            return "alien"

    stats = _vector_snapshot()
    got = opt_stats.explain_selectivity(Alien(), stats)
    assert got.fraction == 1.0
    assert got.unknown == ()
    assert join._every_row("answer", "voteup_count", ">", 100) == 1.0
    assert executor._check_selectivity(None) == 1.0


# ---------------------------------------------------------------- 另一个调用点：门面层的提示


@pytest.mark.skip(reason=(
    "被测的门面 `sentidb.db.SentiDB` 已在删线（docs/13 §2.3）里移除，这条用例 import 不到它；"
    "它守的「认不出的列必须在提示里被念出来」由同一文件的 "
    "`test_…unknown_column…`（:138 / :145，直接对 `explain_selectivity` 断言）承担。"
    "要恢复这一格，得按 `MultiModelStore` + `mm-explain` 重写，不是改个 import 的事"))
def test_a_query_on_a_column_without_statistics_says_so(tmp_path, keyword_embedding):
    """`db._selectivity_of` 那个调用点：认不出的字段必须在**提示里被念出来**。

    改前：`answer.voteup_count > 100` 在**线 3 的**快照上按 1.0 估（不过滤），
    而提示写着"来源计数 + 时间直方图"——两个都没用上（那句话当时是假的）。
    改后：估计落在"未知列"的顶替值上，而且**哪一列**没统计接在提示里。
    """
    from sentidb.db import SentiDB

    with SentiDB(tmp_path / "db", keyword_embedding, create=True) as db:
        for index in range(12):
            db.add("地震 预警", "weibo", 1000.0 + index, sweep_every=0)
        db.analyze()
        payload = db.explain("地震", k=3, where="answer.voteup_count > 100")

    note = payload["selectivity"]["note"]
    assert payload["selectivity"]["value"] != 1.0, "认不出的列还在按「不过滤」估"
    assert "answer.voteup_count" in note and "没有列统计" in note
    assert payload["statistics"]["state"] == "fresh"      # 前提：这一份统计本身是好的
