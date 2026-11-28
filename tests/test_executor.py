"""谓词 → 自研执行器（Task 10）。

## 这个 Task 要解的评审发现（第 ⑨ 条）

`translate.py` 能渲染 `Or`/`Not`，而当时唯一的执行器 `join.execute_join` 拒绝它们——
于是那两个分支**在任何公开执行路径上都到不了**。所以本文件的第 2 条用例是
**枚举式**的：把谓词语言能构造的**每一种**节点类型列出来、逐个构造、逐个执行，
**任何一个抛"不支持"都算失败**，"返回空列表"也不行（每一条都与 SQLite oracle 逐行对拍）。
写成"挑几个能跑的试试"的话，被拒的那两个永远测不到——它们**看起来像"还没支持"**，
而真正的问题是"渲染了却执行不了"。

枚举的**覆盖面**本身也是一条判据：`NODE_SAMPLES` 的类型集合必须**恰好等于**
`predicate` 里全部节点类。哪天往语言里加了一种节点而忘了加执行，这条会红
（而不是等到某个用户查询在半夜炸掉）。

## 评审第 ① 条：规划器的选择**真的**决定取数动作

判据是"**改变规划器的输入，取数动作随之改变**"，不是"`--explain` 的文字变了"。
所以本文件断的是**存储层真的被调了哪个方法**（`scan_index` / `all_rows`）与
`row_reads` 的花费，两条路各断一次，而且有**不换任何东西**的版本
（只换谓词 / 只换表大小）。

## 真值来自 SQLite（spec §8）

`tests/test_oracle.py` 的 `SqliteOracle` 只读行段、只算真值。本文件的每一条对拍
都先从 oracle 拿一遍答案，再比执行器——**不复用被测代码一行**。
"""
from __future__ import annotations

import dataclasses
import inspect

import pytest

from sentidb import predicate as P
from sentidb.identity import EntityKey
from sentidb.multimodel import DEFAULT_INDEXES, DEFAULT_SCHEMA, MultiModelStore
from sentidb.predicate import And, Between, Compare, InSet, Not, Or, parse, Contains
from sentidb.relational import executor, planner, schema, translate
from sentidb.relational.loader import MM_INDEXES, MM_SCHEMA
from sentidb.relational.planner import AccessPath

# `tests/` 不是包（pytest 把本目录放进 sys.path），所以不能写 `from tests.test_oracle …`
# ——那会被 site-packages 里的同名包抢先命中（`tests/test_db.py` 为同一件事写过注释）。
from test_oracle import SqliteOracle

#: 夹具的行数。**口径**：`answer.voteup_count = i*10`、`comment_count = i%5`，i ∈ [0, 30)。
ROWS = 30


@pytest.fixture
def both(tmp_path):
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    for i in range(ROWS):
        s.put_row(EntityKey("answer", 1000 + i),
                  {"src_id": 1000 + i, "body_text": f"正文 {i}",
                   "voteup_count": i * 10, "comment_count": i % 5})
    oracle = SqliteOracle.from_store(s)
    yield s, oracle
    s.close()
    oracle.close()


# ---------------------------------------------------------------- 与 oracle 逐行对拍

ORACLE_CASES = [
    "answer.voteup_count > 100",
    "answer.voteup_count >= 100",
    "answer.voteup_count < 100",
    "answer.voteup_count <= 100",
    "answer.voteup_count = 100",
    "answer.voteup_count != 100",
    "answer.voteup_count > 100 and answer.comment_count = 0",
    "answer.voteup_count > 250 or answer.comment_count = 0",
    "not answer.comment_count = 0",
    "answer.voteup_count in [0, 100, 200]",
    "answer.voteup_count not in [0, 100]",
    "answer.voteup_count in []",
    "answer.voteup_count not in []",
    "answer.src_id >= 1025",
    "answer.body_text = '正文 7'",
    "answer.voteup_count > 100 and (answer.comment_count = 0 or answer.comment_count = 4)",
    # 顶层合取里**第一支不是比较**：`_pushdown_of` 必须跳过它、继续找能用的那一支
    # （跳过时不能把它当"没有区间"就收工，否则这条谓词会退回全表扫——结果一样但取数更多）
    "not answer.comment_count = 0 and answer.voteup_count > 100",
]


@pytest.mark.parametrize("expr", ORACLE_CASES)
def test_it_agrees_with_sqlite_row_by_row(both, expr):
    """逐行对拍：**具体到每一行是哪一条 id**，不是"条数对上"。

    条数对上是本项目吃过亏的那种判据（G6：行数一模一样，14 条正文被静默截断）。
    """
    s, oracle = both
    got = sorted(r["src_id"] for r in executor.execute(s, parse(expr)))
    want = sorted(oracle.query(expr))
    assert got == want, f"{expr}：自研执行器与 SQLite 不一致"


# ---------------------------------------------------------------- 枚举式判据

#: 语言能构造的每一种节点，各一条样例。`InSet` 出现两次是**刻意的**：
#: `negated` 是同一个类的另一种语义（`in` 与 `not in`），只按类枚举会漏掉它。
NODE_SAMPLES = [
    (Compare, "answer.voteup_count > 100"),
    (InSet, "answer.voteup_count in [0, 10]"),
    (InSet, "answer.voteup_count not in [0, 10]"),
    (And, "answer.voteup_count > 0 and answer.comment_count = 0"),
    (Or, "answer.voteup_count > 250 or answer.comment_count = 0"),
    (Not, "not answer.comment_count = 0"),
    # `Between` 是**解析器造不出来**的那一类（`--since/--until` 的编译期产物，
    # `predicate.parse` 刻意不新增语法，见它的 docstring）。样例的第二格因此填**等价
    # 的合取写法**：oracle 那一侧照样拿得到它认得的谓词，而执行器拿到的是区间节点。
    (Between, "answer.voteup_count >= 100 and answer.voteup_count < 200"),
    # `Contains` 是**手搭**的那一类（与 `Between` 同理：解析器能造，但 oracle 的
    # 等价写法不存在），所以样例走真语法、oracle 侧新增 LIKE 分支。
    # 夹具的正文是 `正文 {i}`，`正文 1` 会同时命中 `正文 1`/`正文 10..19` 等，非空 ✓
    (Contains, "answer.body_text contains '正文 1'"),
]

#: **解析器造不出来**的节点 → 它的实例。枚举循环先查这张表，查不到才 `parse(text)`。
#: 现在只有 `Between` 一项（理由见上面那条样例的注释）。
PRESET_NODES = {Between: Between("answer.voteup_count", 100, 200)}


def test_every_node_type_the_language_can_build_is_executable(both):
    """**枚举式判据**：语言能构造的每一种节点，执行器都必须能执行**且答案正确**。

    "不抛就算过"这一档单独是不够的：一个 `execute` 恒返回 `[]` 的实现照样不抛。
    所以每条样例都跟 SQLite oracle 逐行对拍，并且**要求样例集合非空**——
    否则"全空"会让这一圈变成空转。

    现在抛的是 `Or` 与 `Not`（评审第 ⑨ 条）。覆盖面的断言在最后：
    **`predicate` 里多出任何一种节点类而这里没加样例，这条就红**。
    """
    s, oracle = both
    classes = [c for _name, c in inspect.getmembers(P, inspect.isclass)
               if issubclass(c, P._Base) and c is not P._Base]
    assert classes, "一个节点类型都没找到——枚举判据本身失效了"
    covered = {cls for cls, _text in NODE_SAMPLES}
    assert covered == set(classes), (
        f"谓词语言的节点类与样例对不上：语言里有 {sorted(c.__name__ for c in classes)}，"
        f"样例覆盖了 {sorted(c.__name__ for c in covered)}——"
        f"往语言里加节点时必须**同时**加一条样例，并让执行器真的支持它")

    nonempty = 0
    for cls, text in NODE_SAMPLES:
        node = PRESET_NODES.get(cls) or parse(text)
        assert isinstance(node, cls), f"{text} 解析出来的是 {type(node).__name__}，不是 {cls.__name__}"
        result = executor.execute(s, node)
        assert result.action in ("scan", "index")
        assert result.reason, "取数动作没有理由——那就没法核对它选得对不对"
        got = sorted(r["src_id"] for r in result)
        want = sorted(oracle.query(text))
        assert got == want, f"{cls.__name__}（{text}）执行结果与 SQLite 不一致"
        nonempty += bool(want)
    assert nonempty == len(NODE_SAMPLES), (
        "有样例在 oracle 上就是空结果——它证明不了'执行器真的执行了'，换一条非空的样例")


def test_an_unknown_node_type_says_so_instead_of_guessing(both):
    """兜底那句中文（`_UNKNOWN`）的**直接用例**：手搭一种语言里没有的节点。

    这条兜底永远走不到（枚举用例会先红），但它必须存在且说人话——否则"加了新节点类型"
    的表现会是一个 `AttributeError` 或一个静默的错答案。
    """
    s, _ = both

    class Xor(P._Base):
        def __init__(self, parts):
            self.parts = tuple(parts)

    node = Xor([parse("answer.voteup_count > 100"), parse("answer.comment_count = 0")])
    with pytest.raises(ValueError, match="还不认识：Xor"):
        executor.execute(s, node)
    with pytest.raises(ValueError, match="还不认识：Xor"):
        executor._matches({"src_id": 1}, node)


# ---------------------------------------------------------------- 规划器真的决定取数

def _spy_calls(monkeypatch, store):
    """把两个取数动作记下来（**不断言文字**：断的是存储层真的被调了哪个方法）。"""
    calls = []
    real_scan_index, real_all_rows = store.scan_index, store.all_rows

    def scan_index(*args, **kwargs):
        calls.append(("index", args, kwargs))
        return real_scan_index(*args, **kwargs)

    def all_rows(*args, **kwargs):
        calls.append(("scan", args, kwargs))
        return real_all_rows(*args, **kwargs)

    monkeypatch.setattr(store, "scan_index", scan_index)
    monkeypatch.setattr(store, "all_rows", all_rows)
    return calls


def test_the_planner_choice_changes_what_the_executor_does(both, monkeypatch):
    """**评审第 ① 条的判据**：把规划器的结论换掉，取数动作必须跟着换。

    两个方向各断一次：
    * 换成一味返回 `index` ⇒ 只准调 `scan_index`（连取的是哪一列都要对）
    * 换成一味返回 `scan` ⇒ 只准调 `all_rows`

    一个"把 `plan_access` 的结果记下来、然后永远全表扫"的实现，在**两个方向上都活不过**：
    这正是"数字变了而动作没变"那件事的可观测形式。
    """
    s, _ = both
    node = parse("answer.voteup_count > 100")
    real_plan = planner.plan_access
    # 这一条谓词在真规划器下**本来就是索引路**（否则"换成 scan"就不算一次改变）
    assert real_plan("answers", "voteup_count", ">", selectivity=1.0,
                     n_rows=ROWS).kind == "index"
    calls = _spy_calls(monkeypatch, s)

    def force(kind):
        def patched(*args, **kwargs):
            path = real_plan(*args, **kwargs)
            return dataclasses.replace(path, kind=kind,
                                       index=("伪造的索引" if kind == "index" else None),
                                       reason=f"变异：永远返回 {kind}")
        return patched

    monkeypatch.setattr(planner, "plan_access", force("index"))
    got = executor.execute(s, node)
    assert got.action == "index"
    assert [kind for kind, _a, _k in calls] == ["index"], (
        "规划器说走索引，而执行器没去扫索引——它的结论没有被执行")
    assert calls[0][1][:2] == ("answer", "voteup_count"), "扫的不是谓词说的那一列"
    assert [r["src_id"] for r in got] == list(range(1011, 1030))
    # **候选集也不是"越宽越好"**：口径 = `voteup_count ≥ 101` 的行数 = 19（i ∈ [11, 30)）。
    # 把 `>` 的 `value + 1` 写成 `value` 这种"加宽一点的差一"只改取数次数、不改答案，
    # 只有这一句读数咬得住它。
    assert got.row_reads == 19, f"候选集读了 {got.row_reads} 行，口径是 19"

    calls.clear()
    monkeypatch.setattr(planner, "plan_access", force("scan"))
    got = executor.execute(s, node)
    assert got.action == "scan"
    assert [kind for kind, _a, _k in calls] == ["scan"], (
        "规划器说走全表扫，而执行器没去全表扫——它的结论没有被执行")
    assert [r["src_id"] for r in got] == list(range(1011, 1030)), (
        "换了取数路径就换了答案——两条路必须给出同一批行")


def test_a_real_input_change_moves_the_fetch_action(both, monkeypatch):
    """**什么都不换**，只换谓词：规划器的结论跟着换，取数动作跟着换。

    `voteup_count` 两份索引声明里都有；`comment_count` 只有 `MultiModelStore` 这一份有
    （`relational/schema.INDEXES` 里没有），所以规划器对前者说"索引"、对后者说"全表扫"。
    这条**不用 mock**，因此它证明的是"动作是算出来的"，而不是"动作听 mock 的"。
    """
    s, oracle = both
    calls = _spy_calls(monkeypatch, s)

    indexed = executor.execute(s, parse("answer.voteup_count > 100"))
    assert (indexed.action, indexed.choice.kind) == ("index", "index")
    assert [kind for kind, _a, _k in calls] == ["index"]

    calls.clear()
    scanned = executor.execute(s, parse("answer.comment_count = 0"))
    assert (scanned.action, scanned.choice.kind) == ("scan", "scan"), (
        "规划器看不见库里的 comment_count 索引（两份声明不一致，见下一条用例），"
        "于是它选全表扫——而**执行器必须照做**")
    assert [kind for kind, _a, _k in calls] == ["scan"]

    # 两条路的答案都是对的（差别只在取数动作上）
    for result, expr in ((indexed, "answer.voteup_count > 100"),
                         (scanned, "answer.comment_count = 0")):
        assert sorted(r["src_id"] for r in result) == sorted(oracle.query(expr))
    assert scanned.row_reads == ROWS > indexed.row_reads, (
        f"全表扫读了 {scanned.row_reads} 行、索引扫读了 {indexed.row_reads} 行——"
        f"口径：一次 `_row_at` 算一次取数")


def test_the_crossover_row_count_moves_the_fetch_action(tmp_path, monkeypatch):
    """**同一个谓词、同一列**，只换表大小：2 行走全表扫、3 行走索引。

    这是"选择是**算出来的**"最干净的形式：谓词一个字没改，两份索引声明也都没改，
    变的是 `n_rows` —— `planner.crossover_rows(1.0) = 2.62`，所以 2 行时全表扫真的更便宜
    （一次树查找的固定开销压过一切）。一个"有索引就用索引"的实现会在这里红。
    """
    def tiny(n):
        s = MultiModelStore(tmp_path / f"mm{n}")
        s.create()
        for i in range(n):
            s.put_row(EntityKey("answer", 1000 + i),
                      {"src_id": 1000 + i, "voteup_count": i * 10, "comment_count": 0})
        return s

    assert planner.crossover_rows(1.0) == pytest.approx(2.62, abs=0.01)
    two, three = tiny(2), tiny(3)
    calls = _spy_calls(monkeypatch, three)
    small = executor.execute(two, parse("answer.voteup_count > 0"))
    assert small.action == "scan"
    assert small.choice.kind == "scan"
    big = executor.execute(three, parse("answer.voteup_count > 0"))
    assert big.action == "index"
    assert [kind for kind, _a, _k in calls] == ["index"], (
        "3 行时规划器选索引，而执行器没去扫索引")
    # 两条路的答案都对：2 行里 voteup_count>0 的是 1010（i=1，10>0）……两张表各按自己的数据
    assert sorted(r["src_id"] for r in small) == [1001]
    assert sorted(r["src_id"] for r in big) == [1001, 1002]
    two.close()
    three.close()


def test_an_or_predicate_is_never_narrowed_by_one_of_its_branches(both, monkeypatch):
    """**OR 底下没有"必然为真"的一支**，所以只能全表扫。

    按第一支的区间取候选是**静默少返回行**：`voteup_count > 250 or comment_count = 0`
    里 `1000/1005/1010…` 只靠第二支成立。这条断的是**正面读数**（那些 id 必须在结果里），
    不是"没报错"。
    """
    s, oracle = both
    calls = _spy_calls(monkeypatch, s)
    node = parse("answer.voteup_count > 250 or answer.comment_count = 0")
    result = executor.execute(s, node)
    assert result.action == "scan" and result.choice is None
    assert [kind for kind, _a, _k in calls] == ["scan"]
    assert result.row_reads == ROWS, "口径：30 行表全表扫 = 30 次取数（一次 `_row_at` 一次）"

    first = {r["src_id"] for r in executor.execute(s, parse("answer.voteup_count > 250"))}
    second = {r["src_id"] for r in executor.execute(s, parse("answer.comment_count = 0"))}
    only_second = second - first
    assert only_second, "夹具失效：第二支没有'只靠它成立'的行，这条用例证明不了任何事"
    assert only_second <= {r["src_id"] for r in result}
    assert sorted(r["src_id"] for r in result) == sorted(oracle.query(
        "answer.voteup_count > 250 or answer.comment_count = 0"))


def test_the_planner_choice_the_store_cannot_honour_is_reported(tmp_path):
    """规划器说"有索引"而**库里没有这一列上的索引** ⇒ 当场报错，不静默退回全表扫。

    静默退回的后果：`ExecResult.action` 会与"规划器的选择被执行了"这句话脱钩——
    而那句话正是评审第 ① 条的全部内容。这条用自定义 schema 造出那个不一致
    （默认的五种 kind 上，两份声明没有这个方向的不一致，见下一条用例）。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create(indexes={"answer": ()})                 # 库里一列二级索引都不声明
    for i in range(5):
        s.put_row(EntityKey("answer", 1000 + i),
                  {"src_id": 1000 + i, "voteup_count": i * 10, "comment_count": 0})
    assert s.indexed_columns("answer") == ()
    with pytest.raises(ValueError, match="两份索引声明不一致"):
        executor.execute(s, parse("answer.voteup_count > 0"))
    # 同一条谓词在谓词语言里是能判定的：换成 `not`（不需要索引区间）照样给出正确答案
    got = executor.execute(s, parse("not answer.voteup_count > 0"))
    assert sorted(r["src_id"] for r in got) == [1000]
    s.close()


# ---------------------------------------------------------------- 两份索引声明的对拍

#: 实测的那 6 列（口径：`MultiModelStore.DEFAULT_INDEXES` 有、而
#: `relational/schema.INDEXES` 在对应的那张表上没有的 (kind, 列)）。
STORE_ONLY_INDEXES = {
    ("user", "follower_count"), ("user", "answer_count"),
    ("question", "created_at"),
    ("answer", "comment_count"),
    ("article", "like_count"), ("pin", "like_count"),
}


def test_the_two_index_declarations_differ_exactly_where_this_documents():
    """**两份索引声明的对拍**（差集逐对写下来，不是"看起来差不多"）。

    规划器读 `relational/schema.INDEXES`（SQLite 侧），取数发生在 `MultiModelStore`
    （**两种建库方**：`create()` 的默认值走 `DEFAULT_INDEXES`，装载器
    `create_multimodel_store()` 走 `MM_INDEXES`）。两者不一致时：规划器看不见库里真的
    有的索引（结果对、取数多），或者说了库里没有的索引（`execute` 当场报错）。
    这条把**已知的差集**钉住——哪天有人补上某一列，这条会红，逼着他把差集一起改对。

    ⚠️ 基准取**两种建库方的并集**：只取 `DEFAULT_INDEXES` 会让 `comment`（只有
    `MM_INDEXES` 里有）在这个差集里凭空多出两列；只取 `MM_INDEXES` 又会漏掉
    `answer.comment_count`（只有默认值有）。
    """
    store_only, relational_only = set(), set()
    for kind, table in executor.RELATIONAL_TABLES.items():
        store_cols = set(DEFAULT_INDEXES.get(kind, ())) | set(MM_INDEXES.get(kind, ()))
        rel_cols = {column for _name, (t, columns, _why) in schema.INDEXES.items()
                    if t == table for column in columns}
        store_only |= {(kind, c) for c in store_cols - rel_cols}
        relational_only |= {(kind, c) for c in rel_cols - store_cols}
    assert store_only == STORE_ONLY_INDEXES, (
        f"新库有索引而规划器看不见的列变了：{sorted(store_only)}"
        f"（文档里写的是 {sorted(STORE_ONLY_INDEXES)}）")
    assert relational_only == set(), (
        f"关系侧声明了而新库没有的索引：{sorted(relational_only)}——"
        f"这一档会让 `execute` 在取数前当场报错（那是刻意的，见对应的用例）")
    # `comment` 的两条索引**两边都有**（`idx_comments_answer` / `idx_comments_author`
    # ↔ `MM_INDEXES["comment"]`）：这是"它能带条件查"的前提，不是巧合。
    assert set(MM_INDEXES["comment"]) == {"answer_id", "author_id"}
    # 主键：关系侧没有声明（SQLite 的主键索引是隐式 rowid），而新库里它是一棵真的 B+ 树。
    # 所以 `answer.src_id > N` 走全表扫：结果一样、取数更多。
    assert schema.indexes_on("answers", "answer_id") == ()
    assert "src_id" not in DEFAULT_INDEXES["answer"], (
        "主键索引是**无条件维护**的，不该出现在声明里（`create` 会当场拒）")


def test_every_default_kind_maps_to_a_relational_table_with_the_same_columns():
    """映射表与两份模式的**正面**对拍：**装载器装得进去的每个 kind** 都要在关系侧有表。

    判据的基准是 `relational.loader.MM_SCHEMA`（**六个** kind，生产上真的建得出来的
    那套），不是 `multimodel.DEFAULT_SCHEMA`（**五个**：`comment` 不在里面，它是
    2026-10-02 加 `comments` 表时由装载器补上的第六类）。

    拿 `DEFAULT_SCHEMA` 当基准的后果实测过：`RELATIONAL_TABLES` 因此少了 `comment`，
    而 `comment` 在真正装出来的库里是有行、有索引的 —— `mm-relational --kind comment
    --where …` 每次都退 1 并打一句"不在 RELATIONAL_TABLES 里"（用户读到的是一句
    实现细节）。缺一列/缺一类都不是"少个功能"，是**一条正当的命令被拒**。
    """
    assert set(executor.RELATIONAL_TABLES) == set(MM_SCHEMA)
    assert set(executor.PK_COLUMNS) == set(MM_SCHEMA)
    assert set(DEFAULT_SCHEMA) < set(MM_SCHEMA), (
        "装载器那套必须是默认那套的**超集**：它多出来的正是 `comment`")
    for kind, columns in MM_SCHEMA.items():
        table = executor.RELATIONAL_TABLES[kind]
        assert executor.PK_COLUMNS[kind] in schema.TABLES[table]
        for column in columns:
            if column == "src_id":
                continue
            schema.column_type(table, column)          # 不存在就当场报错
    # `follow` 有身份、有图投影，但**没有关系投影**（spec §3.2），所以它没有对应表
    assert "follow" not in executor.RELATIONAL_TABLES
    with pytest.raises(ValueError, match="没有登记关系表"):
        executor._relational_table("follow")


# ---------------------------------------------------------------- 两条路 + 存储层读数

def test_the_scan_and_the_index_agree_row_by_row(both):
    """**删掉索引文件，结果一个字节都不变，只是取数变多**（"索引是派生的"）。

    这条同时钉住两件事：`all_rows` 与 `scan_index` 的兜底是同一批行；以及
    `row_reads` 是"索引真的少取了数"的可观测形式（不是"看起来更快"）。
    """
    s, oracle = both
    expr = "answer.voteup_count >= 100"          # 下界有、上界是 None（开区间）
    with_index = executor.execute(s, parse(expr))
    assert with_index.action == "index"
    s.drop_indexes_for_test()                    # 行段一个字节都不动
    without = executor.execute(s, parse(expr))
    assert without.action == "index"             # 规划器读的是**声明**，删文件不改声明
    assert [r["src_id"] for r in without] == [r["src_id"] for r in with_index]
    assert sorted(r["src_id"] for r in without) == sorted(oracle.query(expr))
    assert without.row_reads == ROWS > with_index.row_reads


def test_an_open_ended_range_means_no_upper_bound_and_both_paths_agree(both):
    """`scan_index(..., high=None)` 的**直接用例**（两条路各一次）。

    开区间在谓词语言里是常态（`> v` / `>= v`）。曾经只能拿魔数顶替，而魔数会
    **静默少返回行**：`_sort_key` 先比位数，`10**18` 挡不住 19 位的 `src_id`。
    """
    s, _ = both
    want = [1000 + i for i in range(ROWS) if i * 10 >= 100]
    assert [k.src_id for k, _row in s.scan_index("answer", "voteup_count", 100, None)] == want
    s.drop_indexes_for_test()
    assert [k.src_id for k, _row in s.scan_index("answer", "voteup_count", 100, None)] == want
    assert s.scan_index("answer", "voteup_count", 100, 100) == [], (
        "空区间请传 high=low")
    assert s.scan_index("answer", "voteup_count", 0, None) != []


def test_a_literal_which_cannot_be_compared_is_reported_in_chinese(both):
    """**用户输入换来的 traceback** 也算缺陷（`predicate` 里那条 `RecursionError` 的裁定）。

    `answer.voteup_count > '正文'` 是**解析得出来**的：谓词语言对 `表.列` 不做字面量类型
    校验（类型契约在 `relational/schema` 那一侧，`_coerce_literal` 查不到就原样放行）。
    不接住的话用户看到的是一句 Python 英文 `'>' not supported between instances of …`。

    而 `=` / `!=` 两边本来就答"不相等"（Python 与 SQL 在这两条上一致），所以**不**报错
    ——这一半由 oracle 一起量出来：报错的范围恰好是"真的比不了"的那一半。
    """
    s, oracle = both
    node = parse("answer.voteup_count > '正文'")
    assert isinstance(node, Compare) and node.value == "正文"
    with pytest.raises(ValueError, match="比较做不了"):
        executor.execute(s, node)
    for expr, want in (("answer.voteup_count = '正文'", []),
                       ("answer.voteup_count != '正文'", None)):
        result = executor.execute(s, parse(expr))
        got = sorted(r["src_id"] for r in result)
        expected = sorted(oracle.query(expr)) if want is None else want
        assert got == expected, expr


def test_all_rows_is_the_full_scan_reading(both):
    """`all_rows` / `kinds` / `indexed_columns` 的直接用例（执行器的取数动作靠它们）。"""
    s, _ = both
    assert s.kinds() == ("user", "question", "answer", "article", "pin")
    assert "voteup_count" in s.indexed_columns("answer")
    before = s.row_reads
    pairs = s.all_rows("answer")
    assert [k.src_id for k, _row in pairs] == list(range(1000, 1030)), (
        "全表扫的顺序是**行号序**（口径：行段里的物理顺序），不是索引序")
    assert s.row_reads - before == ROWS, "口径：一次 `_row_at` 算一次取数"


def test_columns_of_is_the_declaration_and_the_join_validates_against_it(tmp_path):
    """`columns_of` 的直接用例（Task 11 的连接器拿它校验连接键与"这一列归谁"）。

    **口径是"声明"，不是"扫一遍行段看看有什么列"**：一个还没写任何行的库照样报得出
    列来（`test_..._before_any_row`），而"扫出来"的实现在这里会给出空元组——
    那正是"连接键拼错了"会被静默放行的形状（它先按错的列名取候选，再悄悄少几行）。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    assert s.columns_of("answer") == DEFAULT_SCHEMA["answer"]
    assert s.columns_of("user")[:2] == ("src_id", "name")
    with pytest.raises(ValueError, match="没有关系投影"):
        s.columns_of("follow")           # 复合键那一类没有行形态
    with pytest.raises(FileNotFoundError, match="不是多模型库"):
        MultiModelStore(tmp_path / "empty").columns_of("answer")
    s.close()


def test_all_rows_skips_a_row_which_was_replaced(tmp_path):
    """同一个身份写第二遍 ⇒ 旧行是墓碑，全表扫**不该**把它当两行。"""
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    s.put_row(EntityKey("answer", 1), {"src_id": 1, "voteup_count": 10, "comment_count": 0})
    s.put_row(EntityKey("answer", 1), {"src_id": 1, "voteup_count": 20, "comment_count": 0})
    assert [k.src_id for k, _row in s.all_rows("answer")] == [1]
    assert execute_rows(s, "answer.voteup_count > 0") == [1]
    s.close()


def execute_rows(store, expr):
    return sorted(r["src_id"] for r in executor.execute(store, parse(expr)))


# ---------------------------------------------------------------- 边界与拒绝

def test_a_row_missing_the_column_is_reported_instead_of_treated_as_null(tmp_path):
    """**缺列不当 NULL**（SQL 的三值逻辑与 Python 的两值逻辑**答案相反**，且都不报错）。

    现场：`not answer.comment_count = 0`。SQLite 那一侧缺列是 NULL，
    `NOT (NULL = 0)` 是 unknown ⇒ **行被排除**；而 `row.get(col)` 的 Python 版本
    `not (None == 0)` 是 True ⇒ **行被留下**。两个答案都不报错，所以这里宁可报错。
    （`put_row` 收部分字典，所以"有的行缺这一列"是可达状态，不是理论情形。）
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    s.put_row(EntityKey("answer", 1), {"src_id": 1, "voteup_count": 10, "comment_count": 1})
    s.put_row(EntityKey("answer", 2), {"src_id": 2, "voteup_count": 20})   # 没有 comment_count
    oracle = SqliteOracle.from_store(s)
    expr = "not answer.comment_count = 0"
    assert sorted(oracle.query(expr)) == [1], (
        "oracle 自己也要把第 2 行排除掉，否则这条用例证明不了'两边答案相反'")
    with pytest.raises(ValueError, match="不把缺列当 NULL"):
        executor.execute(s, parse(expr))
    with pytest.raises(ValueError, match="不把缺列当 NULL"):
        executor.execute(s, parse("answer.comment_count = 0"))
    s.close()
    oracle.close()


def test_an_empty_table_is_an_empty_answer_not_a_crash(tmp_path):
    """空表是一个正常状态：**别把 `n_rows` 顶成 1 去骗规划器**（它的契约要求 ≥ 1）。"""
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    result = executor.execute(s, parse("answer.voteup_count > 100"))
    assert result == [] and result.action == "scan" and result.choice is None
    assert "空表" in result.reason
    assert result.row_reads == 0
    s.close()


def test_a_multi_table_predicate_is_rejected(both):
    """多表在 Task 11 的连接执行器里。混在一个谓词里，"候选集包含全部答案"没人保证。"""
    s, _ = both
    with pytest.raises(ValueError, match="一次只扫一张表"):
        executor.execute(s, parse("answer.voteup_count > 1 and question.created_at > 1"))
    with pytest.raises(ValueError, match="这里指定扫"):
        executor.execute(s, parse("answer.voteup_count > 1"), table="question")
    assert executor.execute(s, parse("answer.voteup_count > 1"), table="answer").table == "answer"
    with pytest.raises(ValueError, match="必须是表名字符串"):
        executor.execute(s, parse("answer.voteup_count > 1"), table=7)


def test_a_field_must_be_written_as_table_dot_column(both):
    """裸列名与"两个点"都当场拒——与 `translate._split` 同一裁定（不猜是哪张表）。"""
    s, _ = both
    with pytest.raises(ValueError, match="一个点"):
        executor.execute(s, Compare("voteup_count", ">", 100))       # 手搭的裸列名
    with pytest.raises(ValueError, match="一个点"):
        executor.execute(s, Compare("voteup_count", ">", 100), table="answer")
    with pytest.raises(ValueError, match="一个点"):
        executor.execute(s, parse("answer.voteup_count.x = 1"))
    with pytest.raises(ValueError, match="字段名必须是字符串"):
        executor.execute(s, Compare(7, ">", 1))


def test_execute_refuses_the_shapes_that_would_make_the_action_a_guess(both):
    """`is not None` 先于类型校验（仓库规矩第 2 条），且每个拒绝都要说清是什么。"""
    s, _ = both
    node = parse("answer.voteup_count > 1")
    with pytest.raises(ValueError, match="store 不能是 None"):
        executor.execute(None, node)
    with pytest.raises(ValueError, match="谓词不能是 None"):
        executor.execute(s, None)
    with pytest.raises(ValueError, match="必须是谓词节点"):
        executor.execute(s, "answer.voteup_count > 1")
    with pytest.raises(ValueError, match="一个字段都没有"):
        executor.execute(s, And(()))          # 空合取：`all(())` 恒真，但它没说是哪张表
    with pytest.raises(ValueError, match="selectivity"):
        executor.execute(s, node, selectivity=1.5)
    with pytest.raises(ValueError, match="selectivity"):
        executor.execute(s, node, selectivity=True)      # bool 是 int 的子类，单独挡


def test_the_operator_table_is_the_one_translate_defines():
    """执行器的运算符表与 `translate._OP`（**运算符唯一的定义**）逐字相同。

    抄一份不同步的表现：翻译器认的运算符执行器不认（或反过来），而在解析期看不出来。
    """
    assert set(executor._OPS) == set(translate._OP)


@pytest.mark.parametrize("op,value,want", [
    ("=", 100, (100, 101)),
    ("==", 100, (100, 101)),
    (">", 100, (101, None)),
    (">=", 100, (100, None)),
    ("<", 100, (0, 100)),
    ("<=", 100, (0, 101)),
    ("!=", 100, None),
    ("<>", 100, None),
    ("=", "正文", None),
    (">", True, None),
    ("<", -1, None),
    (">=", 1.5, None),
])
def test_the_bounds_of_every_operator(op, value, want):
    """每条运算符 → 半开区间的**逐条**读数（顺带把四种"变不出区间"也钉住）。"""
    assert executor._bounds_of(op, value) == want


def test_an_operator_which_is_not_in_the_language_is_refused(both):
    """手搭一个语言里没有的运算符：**当场报错**，不许被当成"这一支为真"。"""
    s, _ = both
    with pytest.raises(ValueError, match="比较运算符不认识"):
        executor.execute(s, Compare("answer.voteup_count", "LIKE", 100))


def test_the_leaf_semantics_are_the_ones_the_predicate_language_defines():
    """执行器的叶子判定与 `predicate.Compare/InSet.evaluate` **逐条相同**。

    两处实现（`_OPS` 与 `Compare.evaluate` 里那串 `if`）是"两份真值"，不一致的表现是
    "同一条谓词在两个后端上答案不同"——正是线 1"谓词语言是唯一入口"要防的事，
    所以这里拿注册表把两边接上**逐条对拍**。

    注册表是全局的（`predicate._EXTRA_FIELDS`），用完必须还原：不还原则会污染
    同进程里别的用例（`tests/test_translate.py` 有一条守卫盯着'不许覆盖内置四项'）。
    """
    saved = dict(P._EXTRA_FIELDS)
    try:
        P.register_fields({"demo.n": (lambda row: row["n"], "number")})
        rows = [{"n": 0}, {"n": 5}, {"n": 100}]
        for op in sorted(executor._OPS):
            for value in (0, 5, 100):
                node = Compare("demo.n", op, value)
                assert [executor._matches(r, node) for r in rows] == \
                    [node.evaluate(r, None) for r in rows], f"{op} {value} 两边不一致"
        for values in ([], [0], [0, 100]):
            for negated in (False, True):
                node = InSet("demo.n", tuple(values), negated)
                assert [executor._matches(r, node) for r in rows] == \
                    [node.evaluate(r, None) for r in rows], f"{values} negated={negated}"
    finally:
        P._EXTRA_FIELDS.clear()
        P._EXTRA_FIELDS.update(saved)


def test_a_predicate_without_a_range_never_touches_the_planner(both, monkeypatch):
    """四种"变不出区间"的形状：`!=` / 文本相等 / 非整数 / 负数 —— 全表扫，**且不问规划器**。

    `!=` 是两个开区间之并，本执行器不做并集；文本没有"后继"（`[v, v+1)` 里那个 `+1`
    对字符串不存在）；浮点与负数在索引里没有保序编码（`_sort_key` 当场拒收负数）。
    四档都退回全表扫：**答案一样，取数更多**——所以断的是取数动作与 `row_reads`，
    不是答案（答案由上面那些对拍用例钉着）。
    """
    s, oracle = both
    calls = _spy_calls(monkeypatch, s)
    for expr in ["answer.voteup_count != 100",
                 "answer.body_text = '正文 7'",
                 "answer.voteup_count > 1.5",
                 "answer.voteup_count > -1"]:
        calls.clear()
        result = executor.execute(s, parse(expr))
        assert result.action == "scan", f"{expr} 没走全表扫"
        assert result.choice is None, f"{expr} 问了规划器——没有列可以问"
        assert [kind for kind, _a, _k in calls] == ["scan"], f"{expr} 的取数动作不是全表扫"
        assert result.row_reads == ROWS, f"{expr} 的取数次数不是 {ROWS}"
        assert sorted(r["src_id"] for r in result) == sorted(oracle.query(expr))


def test_the_result_reports_the_choice_it_actually_used(both, monkeypatch):
    """`ExecResult` 的读数：`action` 是**真的做了的**，`choice` 是规划器给的，两者可核对。

    与 `join.JoinResult.plan` 同一条纪律：让调用方拿同样的参数再算一遍就有两份真值，
    两份迟早不一致，而不一致时**什么都不会报错**。
    """
    s, _ = both
    result = executor.execute(s, parse("answer.voteup_count > 100"))
    assert isinstance(result, list) and result.action == "index"
    assert isinstance(result.choice, AccessPath)
    assert result.choice.kind == result.action == "index"
    assert result.table == "answer"
    assert result.choice.est_rows == ROWS, (
        "口径：`selectivity` 默认 1.0（上界口径，本 Task 不估），所以 est_rows = n_rows")
    # 没问过规划器的那些（Or / Not / 无可用区间）读数是 `choice is None` + 一句理由：
    # 硬编一列去问规划器会得到一份与这次执行无关的计划，那就是"报告句"。
    lazy = executor.execute(s, parse("not answer.comment_count = 0"))
    assert lazy.choice is None and lazy.action == "scan" and "没有可用的索引区间" in lazy.reason
