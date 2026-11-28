"""连接执行（**自研引擎那一版**）：谓词 AST → 逐表取数 → 连接。

## 与线 4 那一版的差别：一次裁定，不是风格

线 4 的这一层**拼 SQL 交给 SQLite**（`where_sql` + `params`），实现搬到了
`relational/sqlite_join.py`。乙里这一层**自己执行**，入口是
`relational/executor.execute`——**同一份谓词 AST**。

⚠️ **生产调用方是 `mm-relational --join`** ✓（2026-11-19 核实）：`cli.py` 的
`_relational_fetch` 在有 `--join` 时直接调本模块的 `execute_join` ✓ —— **用户能跑到的
多表连接就是这一版在做** ✓。`sqlite_join.py` 只是借了本模块的 `_tables_of` /
`plan_join`（连接顺序与估算共用），它自己的执行路今天只有 `tests/test_join.py` 在调 ✓。

**为什么必须去掉 `where_sql`**：spec §1.2（"同一件事两份表示"）。留着它就留下第二份权威
（AST 一份、SQL 文本一份），而两份之间**没有机制决定谁说了算**。评审第 ⑨ 条正是这个病的
现场：`translate` 能渲染 `Or`/`Not`，而当时唯一的执行路径（`where_sql` 切分器）
**拒绝顶层 OR**——那两个分支于是在任何公开路径上都到不了，看起来像"还不支持"，
实际是"渲染得出来、执行不了"。现在谓词一律以 AST 进来，`Or`/`Not` 由 `executor`
逐行判定，**这一层不拒绝任何节点类型**（G115 推论 1 明说了这条）。

## 三个决定

1. **谓词下推**：只引用一张表的合取支在**那张表取数时**就应用（把它当
   `executor.execute` 的谓词），不是"连完再筛"。证据**不在结果里**（不下推结果也对，
   只是慢），而在 `JoinResult.fetches` 上：第一步的取数次数必须**小于该表全表行数**
   （`test_the_predicate_is_pushed_before_the_join`）。
2. **连接顺序**：`plan_join` 定（筛后估计最小的表起，再并入相连的最小者），而
   `execute_join` **真的按那个顺序执行**——`JoinResult.order` 是那一次的读数。
3. **连接本身自己做**：索引嵌套循环。每一步拿左行的连接键去右表**逐键探测**，
   每次探测都是一次 `executor.execute`（所以规划器照样决定走索引还是全表扫）。
   **一个键都没有就一行都不读**（空左集不扫右表）。

## 取数动作是判据的读数面

`JoinResult.fetches` 是 `{表: 取数次数}`（口径：`MultiModelStore.row_reads` 的一次
`_row_at` 算一次）。**它会随连接顺序改变而改变**，而且不是"顺序写进了报告"那种空洞的
改变：逐键探测读的是"这个键命中的行"，左集的键集换了人，右表读多少也就换了人。
判据见 `test_the_join_order_changes_what_is_actually_read`——它把 `plan_join` 换成固定
顺序，断的是**表→次数**这份读数真的换了人（只断"顺序字符串变了"是恒真的：
顺序变了，报告当然跟着变）。

## 选择性从哪来：**本 Task 不估**，Task 12 接上

`selectivity_of(table, column, op, value) -> float` 是**注入点**，默认是常数 `1.0`
（口径：**上界口径，假定全都命中**——与 `executor.execute(selectivity=None)` 同一句话，
不是"估出来等于 1"）。**Task 12 把按列的统计接到这里**：本节原文写着"选择性来自直方图
（Task 12 接上）"，而 Task 12 排在本 Task **之后**——顺序反了（G116 现象一）。

接上就是一句话（**注入点不动，默认值也不动**）：

```python
stats = store.column_statistics()                    # optimizer/stats.collect_relational
execute_join(store, base=..., joins=..., where=...,
             selectivity_of=stats.selectivity_of)    # ← 这个签名就是注入点的签名
```

`Statistics.selectivity_of` 与 `stats.estimate_selectivity` 共用**同一处算术**，
差别只有"公开入口那一次下界夹取"（见它的 docstring）。**没有统计的列**由它返回
"未知列"的顶替值（**不是** 1.0）——那是"我有估计器、但这一列没统计"，
与这里的 `None`（"我没有估计器"）是两件事。

它被问两处，两处都必须问：

* 每张表自己的合取比较 → 进 `plan_join` 的 `est_rows`（决定连接顺序）；
* 每一个探测键 `t.列 = k` → 交给 `executor.execute` 决定走索引还是全表扫。

**估计函数绝不允许自己去读行来"数"**：数出来的选择性在结构上误差恒为 0，
"模型准不准"这件事就根本无法验证（评审第 ② 条：旧实现为了估选择性先全表数两遍，
一次 3 表连接发 7 条 SQL、12.6 ms）。判据见 `test_it_never_counts_rows_to_estimate`。

## 明确不做的（说明限制，不猜）

* **不做 `select` 投影**：每一行按 **`表.列`** 限定返回（`{"answer.src_id": …}`）。
  连接结果里 `answer.created_at` 与 `question.created_at` 同名——糊进一个不带限定的
  dict 就是**静默丢列**（线 4 那版的原稿正是这么做的）。限定之后没有重名可言，
  也就不需要一份"投影清单"来防它。
* **不做**自连接、子查询、`ORDER BY`/聚合下推。`joins` 的每一项必须是三段
  `(要并入的表, 对端列, 本表列)`。
* **不做**跨亲和性的连接键（当场报中文错，理由见 `_check_affinity`）。

## 表名用哪一套：**存储层的 kind**

`base` / `joins` / 谓词里的 `表.列` 用的是 `MultiModelStore` 的 kind（单数：
`answer` / `user` / `question`），主键列就是行段里那个 `src_id`——因为取数发生在
`MultiModelStore` 上，而 `executor.execute` 的字段名与它一致。到规划器那一侧的
`answers` / `answer_id` 由 `executor.RELATIONAL_TABLES` / `PK_COLUMNS` 翻译
（**那座桥只有一处**，见 G115 裁定七）。

`plan_join` 两套名字**都认**（`sqlite_join.py` 仍按 schema 名调它），但**同一次调用里
不许混**——混用会在"哪张表拥有这一列"上给出一个看不出错的分歧。
"""
from __future__ import annotations

from dataclasses import dataclass

# `Contains` 也要 import：L534 与 L536 都在用它。漏了不会在 import 时报错，
# 只在 `--join` 真撞上 `contains` 谓词时抛 NameError —— 那是"跑了才炸"，
# 而库里的正文条件正是用 contains（区屏的「语义/正文包含」就走它）。
from sentidb.predicate import And, Compare, Contains, InSet, Not, Or, _Base as _Node
from sentidb.relational import executor, schema


@dataclass(frozen=True)
class JoinStep:
    """连接顺序里的一步。

    `on` 是 `(本表列, 对端表, 对端列)`；第一步为 `None`。
    **对端表名不能省**（计划原文是 2 元组）：`answers.created_at` 与
    `questions.created_at` 同名，只写列名的话"取哪一侧的值"是没法确定的。
    """

    table: str
    on: tuple[str, str, str] | None
    est_rows: int
    pushed: tuple[str, ...] = ()


@dataclass(frozen=True)
class JoinPlan:
    steps: tuple[JoinStep, ...]
    reason: str


class JoinResult(list):
    """连接结果：一个 `list`（可迭代出**按 `表.列` 限定**的行），另带这次的读数。

    为什么不是裸 `list`：`EXPLAIN` 要报的"连接顺序与每步估计行数"必须是这一次执行用的
    那一份。让调用方拿着同样的参数再算一遍，就有了两份真值——两份迟早不一致，
    而且不一致的时候**什么都不会报错**（G1 的形状）。

    三个读数都是**这一次真的发生了的**：

    * `.plan`：那一次的 `JoinPlan`（顺序、每步估计行数、每步下推了哪些谓词）；
    * `.order`：`plan.steps` 的表名序列（执行顺序）；
    * `.fetches`：`{表: 取数次数}`——**判据的读数面**（见模块 docstring）。
      `row_reads` 是它的和，**不另算一份**（两个同源读数比大小是 G111 那类空转）。
    """

    def __init__(self, rows, plan: JoinPlan, *, fetches: dict) -> None:
        super().__init__(rows)
        self.plan = plan
        self.order = tuple(step.table for step in plan.steps)
        self.fetches = dict(fetches)
        #: 这次连接一共花掉多少次取数（口径：一次 `MultiModelStore._row_at` 算一次）。
        #: **由 `fetches` 求和得到**，不是另一个计数器——两个计数器迟早对不上。
        self.row_reads = sum(self.fetches.values())


# ---------------------------------------------------------------- 表名：两套名字的桥

def _schema_table(table: str) -> str:
    """表标识（`relational.schema` 的表名**或**存储层的 kind）→ schema 的表名。

    两套名字在这一处收口：`users`/`answers`… 与 `user`/`answer`… 都存在，
    而"这一列归谁"必须只有一个答案。查不到就**当场报错**，不猜一张表。
    """
    if not isinstance(table, str) or not table:
        raise ValueError(f"表名必须是非空字符串，收到 {type(table).__name__}：{table!r}")
    if table in schema.TABLES:
        return table
    mapped = executor.RELATIONAL_TABLES.get(table)
    if mapped is not None:
        return mapped
    raise ValueError(
        f"没有这张表：{table}（可用：{', '.join(sorted(schema.TABLES))}；"
        f"存储层的 kind：{', '.join(sorted(executor.RELATIONAL_TABLES))}）")


def _columns_of(table: str, columns: dict | None = None) -> tuple[str, ...]:
    """这张表的列（schema 名与 kind 都认）。

    kind 那一套的**真值必须来自库**（`MultiModelStore.columns_of`），不能拿
    `DEFAULT_SCHEMA` 顶替：自定义 schema 的库上，列名对不上会让连接键判给错的那张表，
    而那是**静默接错**（见 `multimodel.columns_of` 的 docstring）。所以 `execute_join`
    把 `{表: 库声明的列}` 作为 `columns` 传下来；`columns` 里没有的（或没传时，
    例如 `sqlite_join` 按 schema 名走的那一路）才落到默认。
    """
    if columns is not None and table in columns:
        return tuple(columns[table])
    return tuple(schema.TABLES[_schema_table(table)])


def _declared_type(table: str, column: str, columns: dict | None = None) -> str | None:
    """这一列在 `relational.schema` 里声明的类型；**关系侧没有对应时返回 `None`**。

    kind 空间的列有两类：与关系侧同名的（`author_id`），以及身份那一个别名
    （`src_id` ↔ `answer_id`，见 `executor.PK_COLUMNS`）。`user.headline` 这种关系侧
    根本没有的列返回 `None`——**不猜一个类型**（猜错会让亲和性检查变成一次没根据的拒绝）。
    """
    if table in schema.TABLES:
        return schema.column_type(table, column)      # 拼错就炸（关系侧调用方要这个）
    mapped_table = executor.RELATIONAL_TABLES.get(table)
    if mapped_table is None:
        return None
    if columns is not None and table in columns and column not in columns[table]:
        return None
    mapped_column = executor.PK_COLUMNS[table] if column == "src_id" else column
    if mapped_column not in schema.TABLES[mapped_table]:
        return None
    return schema.TABLES[mapped_table][mapped_column]



# ---------------------------------------------------------------- 计划

def plan_join(base: str, joins: list[tuple[str, str, str]], *, n_rows: dict,
              selectivity=1.0, pushed: dict | None = None,
              columns: dict | None = None) -> JoinPlan:
    """贪心定顺序：从筛后估计最小的表起，再并入**与已解析集合相连**的最小者。

    `joins` 是 `[(要并入的表, 对端列, 本表列)]`——读作
    "把 `表` 接进来，靠 `表.本表列 = 对端表.对端列`"
    （例：`("users", "author_id", "user_id")` 就是 `users.user_id = answers.author_id`；
    存储层那套名字下是 `("user", "author_id", "src_id")`）。
    对端表**不用写**：它是"已解析集合里拥有那一列的那张表"，由 `_columns_of` 判定。

    `selectivity` 可以是**一个数**（只作用在 `base` 上）或**表 → 选择性**的 dict
    （`execute_join` 用这一种：每张表自己那些合取支的估计）。

    `pushed` 是 `{表: (谓词文本, …)}`，只进 `reason`：`EXPLAIN` 里要看得见**哪一步**扛了
    哪些谓词，否则"下推生效了吗"只能靠猜。

    `columns` 是 `{表: 库声明的列}`（kind 空间要传：真值来自 `MultiModelStore`，
    见 `_columns_of`）。不传就按 `relational.schema` 那一份判。
    """
    tables = _tables_of(base, joins, columns)
    missing = [t for t in tables if t not in n_rows]
    if missing:
        raise ValueError(
            f"n_rows 里没有这些表的行数：{', '.join(missing)}"
            f"（给了：{', '.join(sorted(n_rows))}）——"
            "缺行数时用默认值顶替，会让连接顺序**看起来**是算出来的")

    sel = _selectivities(base, tables, selectivity)
    est = {t: int(round(n_rows[t] * sel[t])) for t in tables}

    # 打平时优先基表：计划必须是**确定性的**（同样输入永远同样顺序）。
    # 不确定的计划在"两条路对拍"里是致命的——不一致会被读成"实现错了"。
    start = min(tables, key=lambda t: (est[t], t != base, t))
    resolved = [start]
    remaining = [t for t in tables if t != start]
    steps = [JoinStep(start, None, est[start], _pushed_of(pushed, start))]

    while remaining:
        best = None
        for t in remaining:
            on = _edge_to(t, resolved, joins, columns)
            if on is None:
                continue
            key = (est[t], t)
            if best is None or key < best[0]:
                best = (key, t, on)
        if best is None:
            raise ValueError(
                f"连接图不连通：{', '.join(remaining)} 里没有一张表能通过 joins 接到已解析的 "
                f"{'、'.join(resolved)} 上——计划不替你猜一条连法")
        _key, table, on = best
        remaining.remove(table)
        resolved.append(table)
        steps.append(JoinStep(table, on, est[table], _pushed_of(pushed, table)))

    order = " → ".join(s.table for s in steps)
    detail = "；".join(_step_text(s) for s in steps)
    return JoinPlan(tuple(steps),
                    f"连接顺序：{order}（起点 {start}：筛后估计最小 {est[start]} 行，"
                    f"表大小 {n_rows[start]} 行）；每步估计行数 {detail}")


def _edge_to(table: str, resolved: list[str], joins,
             columns: dict | None = None) -> tuple[str, str, str] | None:
    """把 `table` 接到已解析集合上的那条边（没有则 `None`）。

    **边是无向的**：`joins` 里写的是"要并入的表 + 对端列 + 本表列"，
    但连接顺序可能反过来从对端起——那时要并的是**拥有对端列的那张表**，
    而 `on` 正好是反的。计划原文的贪心只能从 `base` 起，正是因为没做这一步换算。
    """
    for joined, other_col, own_col in joins:
        if joined == table:
            src = next((r for r in resolved if other_col in _columns_of(r, columns)), None)
            if src is not None:
                return (own_col, src, other_col)
        elif joined in resolved and other_col in _columns_of(table, columns):
            return (other_col, joined, own_col)
    return None


def _step_text(step: JoinStep) -> str:
    text = f"{step.table}={step.est_rows}"
    if step.pushed:
        text += f"（下推 {len(step.pushed)} 条谓词：" + " AND ".join(step.pushed) + "）"
    return text


def _pushed_of(pushed: dict | None, table: str) -> tuple[str, ...]:
    return tuple((pushed or {}).get(table, ()))


def _selectivities(base: str, tables: list[str], selectivity) -> dict:
    """`selectivity` 允许是数（只作用在基表）或 dict（表 → 选择性）。"""
    if isinstance(selectivity, dict):
        unknown = [t for t in selectivity if t not in tables]
        if unknown:
            raise ValueError(
                f"selectivity 里给了不参与连接的表：{', '.join(unknown)}"
                f"（参与的是：{', '.join(tables)}）")
        sel = {t: float(selectivity.get(t, 1.0)) for t in tables}
    else:
        sel = {t: (float(selectivity) if t == base else 1.0) for t in tables}
    for t, value in sel.items():
        if not 0.0 <= value <= 1.0:
            raise ValueError(
                f"{t} 的 selectivity 必须落在 [0, 1]，收到 {value!r}")
    return sel


def _tables_of(base: str, joins, columns: dict | None = None) -> list[str]:
    """`[base] + joins 里的表`（保序去重），顺带把拼错的名字、跨亲和性的连接键当场挡掉。"""
    _schema_table(base)          # 拼错的名字在这里当场报（"没有这张表：…"）
    tables = [base]
    for entry in joins:
        if len(entry) != 3:
            raise ValueError(
                f"joins 的每一项必须是 (表, 对端列, 本表列)，收到 {entry!r}")
        table, other_col, own_col = entry
        _schema_table(table)
        if table == base:
            raise ValueError(
                f"joins 里的 {table!r} 与基表同名：自连接没有实现（说明限制，不猜一条连法）")
        if own_col not in _columns_of(table, columns):
            raise ValueError(
                f"表 {table} 没有这一列：{own_col}"
                f"（可用：{', '.join(sorted(_columns_of(table, columns)))}）")
        if table in tables:
            raise ValueError(f"joins 里 {table!r} 出现了两次——一张表只能并一次")
        tables.append(table)
    for table, other_col, own_col in joins:
        # 对端列属于**别的那张表**：`J.C_own = X.C_other` 里的 `X` 不是 `J` 自己。
        # 把 `J` 自己算进去的话，`("answer", "src_id", "author_id")` 会拿
        # `answer.author_id` 去和 `answer.src_id`（两个都归 answer）比亲和性——一次
        # 平白的拒绝，而真正的对端是 `user.src_id`。
        holders = [t for t in tables if t != table and other_col in _columns_of(t, columns)]
        if not holders:
            raise ValueError(
                f"joins 里 {table} 的对端列 {other_col!r} 在**别的**参与表里都不存在："
                f"{', '.join(t for t in tables if t != table) or '（没有别的表）'}——"
                f"连接键拼错了就永远连不上，不能等到执行时才发现")
        _check_affinity(table, own_col, other_col, holders, columns)
    return tables


#: SQLite 的**类型亲和性**规则（`determination of column affinity`）：
#: 声明类型里含 `INT` ⇒ INTEGER，含 `CHAR`/`CLOB`/`TEXT` ⇒ TEXT，含 `BLOB` 或没有类型 ⇒ BLOB，
#: 含 `REAL`/`FLOA`/`DOUB` ⇒ REAL，其余 ⇒ NUMERIC。**顺序**就是规则顺序。
_AFFINITY = (("INT", "INTEGER"), ("CHAR", "TEXT"), ("CLOB", "TEXT"), ("TEXT", "TEXT"),
             ("BLOB", "BLOB"), ("REAL", "REAL"), ("FLOA", "REAL"), ("DOUB", "REAL"))


def affinity_of(table: str, column: str) -> str:
    """这一列的 SQLite 亲和性。连接键的**可比性**由它决定，不由"看起来都是 id"决定。

    关系侧没有声明这一列的类型时（kind 空间里的 `user.headline` 那类）**当场报错**：
    返回一个默认值等于猜，而猜出来的亲和性会决定"这条连接能不能执行"。
    """
    declared = _declared_type(table, column)
    if declared is None:
        raise ValueError(
            f"{table}.{column} 在 `relational.schema` 里没有声明类型（kind 空间的列不一定"
            f"在关系侧有对应），所以亲和性判不了——不猜一个（猜错会让'这条连接能不能执行'"
            f"变成一个没有根据的结论）")
    return _affinity_name(declared)


def _affinity_name(declared: str) -> str:
    up = declared.upper()
    for token, name in _AFFINITY:
        if token in up:
            return name
    return "NUMERIC"


def _check_affinity(table: str, own_col: str, other_col: str, holders: list[str],
                    columns: dict | None = None) -> None:
    """跨亲和性的连接键**拒绝执行**，因为两条路的相等判断可以不一致。

    本执行器在 Python 里按值配对，SQLite 会先按亲和性转换再比。实测过的现场：
    `pins.source_pin_id` 是 `BIGINT`（INTEGER 亲和）而 `users.found_via` 是 `CHAR(32)`
    （TEXT 亲和），插进去的 `'000…000'` 在**前者的列里变成整数 0**、在后者的列里仍是文本；
    SQLite 判这两行**相等**（NUMERIC 亲和被施加到文本那一侧），Python 的 `==` 判**不等**。
    于是"连接结果少了几行"而且是静默的——正是本项目最忌讳的形状。

    **一侧在关系侧没有声明类型时跳过这一对**（`_declared_type` 返回 `None`）：
    拿默认值顶替就是猜，而这条检查的功能是"拒绝执行"，猜错方向等于平白拒掉一条好连接。
    这份"查不到类型"的通道本身是可观测的：把 `src_id` 接到关系侧那座桥
    （`executor.PK_COLUMNS`）拆掉，`answer.src_id` 就查不到类型、整条检查被**静默跳过**
    ——`test_a_cross_affinity_join_key_is_refused_in_kind_space` 当场红
    （变异 M08 实测 DEAD）。
    """
    mine = _declared_type(table, own_col, columns)
    if mine is None:
        return
    mine_affinity = affinity_of(table, own_col)
    for other in holders:
        theirs = _declared_type(other, other_col, columns)
        if theirs is None:
            continue
        if mine_affinity != affinity_of(other, other_col):
            raise ValueError(
                f"连接键的亲和性不同：{table}.{own_col} 是 {mine}"
                f"（{mine_affinity} 亲和），而 {other}.{other_col} 是 {theirs}"
                f"（{affinity_of(other, other_col)} 亲和）。SQLite 会按亲和性转换后再比，"
                "本执行器在 Python 里按值比——两条路的相等判断可以不一致"
                "（纯数字的文本插进 INTEGER 亲和的列会变成整数）。"
                "这种连接请直接交给 SQLite 执行；本执行器拒绝，而不是给出少几行的结果")


# ---------------------------------------------------------------- 选择性：注入点

def _every_row(table, column, op, value) -> float:
    """默认估计：**上界口径**（假定全都命中），**不是**"估出来等于 1"。

    这个默认值**不许动**（Task 12 的 🔴 块专门写了这一条）：它是"**没有估计器**"
    ——没人告诉我怎么估，那我假定全都需要，这是**安全**的一端，而且文档化了
    （Task 11 有一条用例钉着"全按 1.0 估时起点该是那张 6 行的小表"）。

    要接直方图就往 `selectivity_of=` 里注入（`Statistics.selectivity_of`），
    不要改这里的返回值：`1.0` 作为"没有估计器"的默认是诚实的，
    而 `1.0` 作为"查不到这一列"的答案是撒谎——后者在 `optimizer/stats.py` 那一侧
    （它自己会说"这一列没有统计"）。
    """
    return 1.0


def _check_estimator(selectivity_of):
    if selectivity_of is None:
        return _every_row
    if not callable(selectivity_of):
        raise ValueError(
            f"selectivity_of 必须是可调用的（`(表, 列, 运算符, 值) -> [0, 1] 的比例`），"
            f"收到 {type(selectivity_of).__name__}：{selectivity_of!r}")
    return selectivity_of


def _asked(selectivity_of, table: str, column: str, op: str, value) -> float:
    """问一次估计，并**在入口校验**它的返回值。

    不校验的话，一个返回 `3` 或 `"0.1"` 的估计函数会让 `plan_join` 静默按 `est = 3×n`
    定顺序（`_selectivities` 会拦，但报错说的是"某个表的选择性"，指不到"是估计函数给错了"）。
    """
    got = selectivity_of(table, column, op, value)
    if isinstance(got, bool) or not isinstance(got, (int, float)):
        raise ValueError(
            f"selectivity_of 必须返回 [0, 1] 的比例，收到 {type(got).__name__}：{got!r}"
            f"（问的是 {table}.{column} {op} {value!r}）——它是一个比例，不是'要几条'")
    if not 0.0 <= float(got) <= 1.0:
        raise ValueError(
            f"selectivity_of 必须返回落在 [0, 1] 的比例，收到 {got!r}"
            f"（问的是 {table}.{column} {op} {value!r}）")
    return float(got)


def _table_estimate(selectivity_of, table: str, node) -> float:
    """这张表在它自己那些合取支上的估计选择性。

    **只有"顶层合取里的一条比较"会去问**（与 `executor._pushdown_of` 同一条边界）：
    `Or` / `Not` / `in` 底下没有"对命中行必然为真"的一支，按其中一支估出来的数
    会**低估**（那正是 G115 裁定四说的静默少返回行的估计版）。它们按 `1.0` 记，
    代价是顺序可能不是最优——**结果一样**，而且这条缺口写在读数里（`sel` 进 `reason`）。
    """
    if not isinstance(node, Compare):
        return 1.0
    _t, column = executor._split_field(node.field)
    return _asked(selectivity_of, table, column, node.op, node.value)


# ---------------------------------------------------------------- 谓词的分派

def _conjuncts(where) -> list:
    """顶层合取拆成若干支；根不是 `And` 时就是它自己一支。

    **不拒绝 `Or` / `Not`**：它们照样是一支，只是不能被推给某一张表
    （见 `_tables_of_part` 与 G115 推论 1）。
    """
    if where is None:
        return []
    if not isinstance(where, _Node):
        raise ValueError(
            f"execute_join 的谓词必须是谓词节点（`predicate.parse` 的产物）或 None，"
            f"收到 {type(where).__name__}：{where!r}")
    if isinstance(where, And):
        return list(where.parts)
    return [where]


def _tables_of_part(part, tables: list[str]) -> list[str]:
    """这一支引用了哪些**参与连接**的表（出现序）。

    引用到参与集合之外的表时**当场报错**：不报的话这一支会被**静默丢掉**，
    结果看起来只是"少了几行"。
    """
    out: list[str] = []
    for field in executor._fields_of(part):
        table, _column = executor._split_field(field)
        if table not in tables:
            raise ValueError(
                f"谓词里的 {field!r} 引用的是 {table}，它不参与这次连接"
                f"（参与的是：{', '.join(tables)}）——不报错的话这一支会被**静默丢掉**")
        if table not in out:
            out.append(table)
    if not out:
        raise ValueError(
            f"这一支谓词一个字段都没有：{part.to_text()!r}——"
            f"没有字段就谈不上「对命中行必然为真」，无从决定它该在哪一步判定")
    return out


def _rename(node, aliases: dict):
    """把谓词里的**别名**换成它指向的表（换的是 AST 的一份新副本，不改调用方的树）。

    不换的后果：`executor` 会把 `a.voteup_count` 里的 `a` 当成表名去 `store.all_rows("a")`
    ——一句"这个库没有 a 这种实体"的报错，而调用方以为自己写了别名。
    """
    if not aliases:
        return node
    if isinstance(node, And):
        return And(tuple(_rename(part, aliases) for part in node.parts))
    if isinstance(node, Or):
        return Or(tuple(_rename(part, aliases) for part in node.parts))
    if isinstance(node, Not):
        return Not(_rename(node.child, aliases))
    if isinstance(node, Compare):
        return Compare(_rename_field(node.field, aliases), node.op, node.value)
    if isinstance(node, InSet):
        return InSet(_rename_field(node.field, aliases), node.values, node.negated)
    if isinstance(node, Contains):
        # 字面检索（T-03）：叶子节点，换的只是字段的命名空间。
        return Contains(_rename_field(node.field, aliases), node.text)
    raise ValueError(
        f"这类谓词连接执行器还不认识：{type(node).__name__}"
        f"（能执行的是 `predicate` 里那五种节点）")


def _rename_field(field, aliases: dict) -> str:
    table, column = executor._split_field(field)
    return f"{aliases.get(table, table)}.{column}"


def _check_aliases(aliases, tables: list[str]) -> dict:
    if aliases is None:
        return {}
    if not isinstance(aliases, dict):
        raise ValueError(
            f"aliases 必须是 {{别名: 表名}} 的 dict，收到 {type(aliases).__name__}：{aliases!r}")
    out = {}
    for alias, table in aliases.items():
        if not isinstance(alias, str) or not alias:
            raise ValueError(f"别名必须是非空字符串，收到 {alias!r}")
        if table not in tables:
            raise ValueError(
                f"别名 {alias!r} 指向的 {table!r} 不参与这次连接"
                f"（参与的是：{', '.join(tables)}）")
        if alias in tables:
            raise ValueError(
                f"别名 {alias!r} 与参与连接的表同名——谓词里的 {alias}.列 会指到两张"
                f"不同的东西上，而那是猜的（请换一个别名）")
        out[alias] = table
    return out


def _conjunction(parts: list):
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return And(tuple(parts))


def _always_true(table: str):
    """这张表**没有谓词**时，用哪个节点表达"全都要"。

    `executor.execute` 刻意不收 `None`（"要'无条件'就别调这个入口"），而这里要的正是
    "走同一个入口、只是不筛"。谓词语言里唯一**恒真且与列值无关**的写法是
    `列 not in []`（`InSet` 的语义：空列表 = 谁也不匹配，取反 = 全都匹配），
    所以拿主键当那个列：主键在每一行里都在（行段自己写进去的），**不会引出"缺列"报错**。
    """
    return InSet(f"{table}.src_id", (), True)


def _project(part, row: dict) -> dict:
    """连接行（按 `表.列` 存）→ 执行器认的行（按**列名**存）。

    `executor._value_of` 把 `表.列` 拆开之后**只按列名取**，所以跨表的那几支要在
    连接之后判定时，必须先把这一支引用的列投影出来。同一个列名来自两张表时
    **当场报错**：那个行字典里分不开两者，静默取一个就是"接错了一列"。
    """
    out: dict = {}
    owner: dict = {}
    for field in executor._fields_of(part):
        table, column = executor._split_field(field)
        seen = owner.setdefault(column, table)
        if seen != table:
            raise ValueError(
                f"连接之后要判的这一支同时引用了 {seen}.{column} 与 {table}.{column}——"
                f"执行器按**列名**从行里取值，两个同名列落在同一个字典里分不开。"
                f"请把这一支拆成两半分别下推，或给其中一个表起别名让列名不同")
        key = f"{table}.{column}"
        if key in row:
            out[column] = row[key]
    return out


# ---------------------------------------------------------------- 执行

def execute_join(store, *, base: str, joins: list[tuple[str, str, str]],
                 where, aliases: dict | None = None,
                 selectivity_of=None) -> JoinResult:
    """按 `plan_join` 的顺序做索引嵌套循环连接，返回**按 `表.列` 限定**的行。

    参数：

    * `store`：`MultiModelStore`。**每张表的取数都走 `executor.execute`**
      （所以"走索引还是全表扫"由规划器定，本模块不另开一条取数路）。
    * `base` / `joins`：存储层的 kind（单数）。`joins` 的每一项是
      `(要并入的表, 对端列, 本表列)`。
    * `where`：`predicate.parse(...)` 的产物（或手搭的同形状节点），可为 `None`
      （那就是无条件连接）。**只收 AST**：一份 SQL 文本会带来第二份权威（模块 docstring）。
    * `aliases`：`{别名: 表名}`，让谓词里能写短名；别名在**推进执行器之前**就翻译掉。
    * `selectivity_of`：`(表, 列, 运算符, 值) -> [0, 1] 的比例`，默认常数 `1.0`
      （上界口径）。**接上按列统计就是 `selectivity_of=stats.selectivity_of`**
      （`optimizer.stats.Statistics.selectivity_of`，见模块 docstring）。

    取数与判定的分工与 `executor` 一致：**候选集允许宽，绝不允许窄**。
    多表的那几支在"它引用的最后一张表进来之后"判定（在那之前引用的表还没齐）；
    引用参与集合之外的表、或裸列名，一律当场报错。
    """
    if store is None:
        raise ValueError("execute_join 的 store 不能是 None（没有库就没有取数动作）")
    columns = _columns_from_store(store, base, joins)
    tables = _tables_of(base, joins, columns)
    estimate = _check_estimator(selectivity_of)
    named = _check_aliases(aliases, tables)
    node = _rename(where, named)

    n_rows = {t: store.rows_in(t) for t in tables}
    local: dict[str, list] = {t: [] for t in tables}
    crossing: list[tuple[object, list[str]]] = []
    for part in _conjuncts(node):
        refs = _tables_of_part(part, tables)
        if len(refs) == 1:
            local[refs[0]].append(part)
        else:
            crossing.append((part, refs))

    sel = {}
    for table in tables:
        value = 1.0
        for part in local[table]:
            value *= _table_estimate(estimate, table, part)
        sel[table] = value

    pushed = {t: tuple(part.to_text() for part in parts)
              for t, parts in local.items() if parts}
    plan = plan_join(base, joins, n_rows=n_rows, selectivity=sel, pushed=pushed,
                     columns=columns)

    # 跨表的那几支落到"它引用的最后一张表"那一步**之后**（在那之前引用的表还没齐）。
    #
    # **第一步不可能扛跨表支**：跨表支引用了 ≥2 张表，所以它的"最后一张"位置
    # ≥ 1 > 第一步的位置 0。这条推理有断言兜着（下面那条 `assert`），
    # 不靠注释——推理错的那一天应当是**当场报错**，不是静默丢掉那一支。
    order = [step.table for step in plan.steps]
    position = {t: i for i, t in enumerate(order)}
    later: dict[str, list] = {t: [] for t in order}
    for part, refs in crossing:
        later[max(refs, key=lambda t: position[t])].append(part)

    fetches = {t: 0 for t in order}

    # ---- 第一步：带自己的全部谓词取基表 ----
    first = plan.steps[0].table
    assert not later[first], "跨表支落到了第一步——上面那句推理不成立"
    node_first = _conjunction(local[first])
    if node_first is None:
        node_first = _always_true(first)
    before = store.row_reads
    rows = _qualify(first, executor.execute(store, node_first, table=first,
                                            selectivity=sel[first]))
    fetches[first] = store.row_reads - before

    # ---- 其余各步：逐键探测，每次探测都是一次 `executor.execute` ----
    for step in plan.steps[1:]:
        if not rows:
            break
        own_col, src_table, other_col = step.on
        table = step.table
        keys: list = []
        seen: set = set()
        for row in rows:
            key = f"{src_table}.{other_col}"
            if key not in row:
                raise ValueError(
                    f"这一步要拿左边的 {key} 当连接键，而这一行里没有它"
                    f"（这一行有：{', '.join(sorted(row)) or '（空行）'}）。"
                    f"**连接键缺列不等同于 NULL**：执行器对缺列的裁定是'当场报错'"
                    f"（见 `relational/executor.py`），因为 `row.get()` 会把缺列读成 None，"
                    f"而 None 在连接语义里正大光明地'不匹配任何行'——那是一次静默少返回行")
            value = row[key]
            if value is None:            # SQL 的 `=` 对 NULL 是 unknown，不匹配任何行
                continue
            if value not in seen:
                seen.add(value)
                keys.append(value)
        before = store.row_reads
        index: dict = {}
        for key in keys:
            probe = Compare(f"{table}.{own_col}", "=", key)
            node_probe = probe if not local[table] else And((probe, *local[table]))
            chosen = _asked(estimate, table, own_col, "=", key)
            for raw in executor.execute(store, node_probe, table=table, selectivity=chosen):
                index.setdefault(raw[own_col], []).append(raw)
        fetches[table] = store.row_reads - before
        joined = []
        for left in rows:
            # **这里刻意不再判一次 `None`**：`keys` 里已经把 NULL 丢掉了（见上），
            # 所以 `index` 里不会出现 `None` 这个键，`index.get(None, ())` 自然是空——
            # "NULL 不匹配任何行"这句话因此只由**一处**守着。
            #
            # ⚠️ 这一段原来写着"变异 M16（把上面那处去掉）实测 SURVIVED，因为这一处替它挡了"。
            # **2026-10-01 实测推翻了它**（`mutation_task7_join.py` 重写后逐条验过）：
            # 去掉**上面**那处 NULL 判定（现在的 **M10**）**当场被杀** ——
            # `None` 会进 `keys`，于是探测器拿 `None` 去比，而右边真有 `own_col` 为 NULL 的行时
            # 它会**匹配上**（`index` 里就有 `None` 这个键），答案里多出本不该有的行。
            # 那句"M16 SURVIVED"是**旧编号下的旧结论**，编号在重写后变了意思，所以留它只会误导。
            # **口径：源码里引变异体编号时，要连着"它在哪个脚本、当时是什么语义"一起引**——
            # 编号会随重写换意思（这一线为"引用的东西漂了"付过多次代价）。
            value = left[f"{src_table}.{other_col}"]
            for raw in index.get(value, ()):
                joined.append({**left, **{f"{table}.{name}": v for name, v in raw.items()}})
        rows = _apply(later[table], joined)

    return JoinResult(rows, plan, fetches=fetches)


def _columns_from_store(store, base: str, joins) -> dict:
    """`{表: 库声明的列}`——**真值从库里取**，不从 `DEFAULT_SCHEMA` 取。

    库不认识的名字**不在这里炸**（留给 `_tables_of` 说那句"没有这张表：…"）：
    两处都炸的话，报错会取决于哪一处先跑，而"哪一处先跑"是实现细节。
    """
    names = [base]
    for entry in joins:
        if isinstance(entry, (tuple, list)) and len(entry) == 3 and entry[0] not in names:
            names.append(entry[0])
    out = {}
    for name in names:
        if not isinstance(name, str) or not name:
            continue
        try:
            out[name] = tuple(store.columns_of(name))
        except (ValueError, FileNotFoundError):
            continue
    return out


def _qualify(table: str, rows) -> list[dict]:
    """`executor.execute` 给的行（按列名）→ 按 `表.列` 限定的行。

    **必须限定**：连接结果里 `answer.created_at` 与 `question.created_at` 同名，
    不限定就是后一张表把前一张表的列**静默盖掉**。
    """
    return [{f"{table}.{name}": value for name, value in row.items()} for row in rows]


def _apply(parts: list, rows: list[dict]) -> list[dict]:
    """把"跨表/不能下推"的那几支在**连接之后**判掉。"""
    for part in parts:
        rows = [row for row in rows if executor._matches(_project(part, row), part)]
    return rows
