"""关系查询的存取路径选择。

## 与 `optimizer/` 的关系

`optimizer/` 规划的是**向量检索**（`Plan(backend, filter_mode, nlist, nprobe, …)`）——
"怎么取 top-k"。本模块规划的是**关系查询**——"怎么找行"。两者的计划空间不同
（那边是"用哪个向量索引结构 + 探几个桶"，这边是"存取路径 × 连接顺序"），
所以是两个类，不是一个大类：硬塞会让 `Plan` 变成两种东西的并集，而它的每一条
注释都在讲向量。

**共用的是纪律**：每个常数都要有实测出处、标注误差方向；选择必须是**算出来的**，
不是写死的（线 2 的 §8 风险 3 为这一条付过代价：那条用例断的是"选择"，
而写死一条路径的实现照样能过"它选了一个计划"这种断言）。

## 成本模型

两条存取路径，各自估一个**代价**，取小的：

```
全表扫    ms = n_rows × ROW_SCAN_MS
索引扫    ms = INDEX_SEEK_MS + n_rows × selectivity × ROW_FETCH_MS
```

**回表成本是关键**：索引只告诉你"哪些行满足"，把那一行取出来还要再读一次。
所以选择性高的时候索引**可能**反而更慢——那正是"有索引就用"这种写法会错的地方，
也是本模块必须有翻转点的原因。

## 翻转点：在本库上**不存在**，而且加大 `n_rows` 也不会让它出现

把下面那三个标定值代进去（n = 1439，s = 选择性）：

```
全表扫 = 1439 × 0.00345                     = 4.965 ms   （与 s 无关）
索引   = 0.008 + 1439 × s × 0.00040         = 0.008 + 0.576·s
两条路打平：0.008 + 0.576·s = 4.965  ⇒  s* = (4.965 - 0.008) / 0.576 = 8.611
```

`s` 最大只能是 1。**所以在这份数据上索引永远更便宜**，`s = 0.95` 时也是
（索引 0.555 ms vs 全表扫 4.965 ms）。这不是模型的错，是这份库的真实情形，
实测的真库上 SQLite 自己也是这么选的：`voteup_count > 0` 的 s = 0.744，
`EXPLAIN QUERY PLAN` 印的是 `SEARCH answers USING INDEX idx_answers_voteup`。
计划 Step 1 里那两条断"s = 0.95 该走全表扫"的用例**必然红**——Task 5 已经用实测
预言过它（`docs/reports/p10_relational_experiments.md` §7 推论 2），本模块按 Step 3b
如实报告，**不改阈值**（把 0.95 改成 0.999 去迁就一个命题，就是本项目叫"测试分不出
对错"的那一类，已出现 40+ 次）。

### 为什么翻转点是 8.6 而不是 0.几，以及"更大的 n_rows"为什么没用

因为这份库**全在内存里**：一次回表是内存里的一次数组索引（0.00040 ms/行），
比顺序扫一行（0.00345 ms/行）**便宜 8.6 倍**。索引按行更便宜、又只多一次常数级的
树查找，于是**行数越多索引越赢**。翻转点的解析式是

```
s*(n) = (n·ROW_SCAN_MS - INDEX_SEEK_MS) / (n·ROW_FETCH_MS)
```

它对 n **单调上升**（`s*' = INDEX_SEEK_MS / (n²·ROW_FETCH_MS) > 0`），
n → ∞ 时收敛到 `ROW_SCAN_MS / ROW_FETCH_MS = 8.625`——**与 n 无关**。
所以计划 Step 3b 说的"用更大的 `n_rows` 展示它落进 s ≤ 1"**方向是反的**：
n = 1439 时 s* = 8.611，n = 10⁶ 时 s* = 8.625，越加越大。
`s* ≤ 1` 反而只在 `n ≤ INDEX_SEEK_MS / (ROW_SCAN_MS - ROW_FETCH_MS) = 2.62 行`
时成立——那时候赢的是**全表扫**，因为一次树查找的固定开销压过一切。
计划这一条记在 `## 实施中发现的问题` 的 G17，`tests/test_relational_planner.py`
用两条用例把它钉住（一条断言翻转点在 s ≤ 1 之外，一条断言加大 n 只会把它推得更远）。

### 真正让翻转点回到 s ≤ 1 的：回表变贵

```
s*(1439) ≤ 1  ⟺  ROW_FETCH_MS ≥ ROW_SCAN_MS - INDEX_SEEK_MS/1439 = 0.00344 ms/行
```

也就是回表要比**内存里的** 0.00040 ms/行 贵 **8.6 倍**以上。这不是虚构的外推：
同一个 `p10` §7 里，**多取一列 `body_text`** 时回表的斜率实测 **0.00790 ms/行**
（2.29× 顺序扫一行），代进去 `s* = 0.436`——翻转点真的落进了 `s ≤ 1`，
`s = 0.95` 时全表扫赢。磁盘库上的一次回表是随机 I/O，还要再大一两个数量级，
翻转点只会更早出现。**所以 `ROW_FETCH_MS` 必须与"取几列、在不在内存里"一起读**：
本模块默认的 0.00040 是**内存 + 只取 id** 的口径，
`ROW_FETCH_MS_RANDOM_IO` 是同一台机器上量到的宽投影口径。

## 这个标定准不准：拿 `p10` §1 的六行当对拍

只取 id 时，模型给索引路的估计与实测（`>9000` → `>0` 的六行）：

| 命中 | 模型 `索引` ms | 实测 `sqlite_index` ms | 偏差 | 实测 `scan` ms | 模型 `全表扫` ms |
|---|---|---|---|---|---|
| 0 | 0.008 | 0.008 | 0% | 5.996 | 4.965 |
| 4 | 0.0096 | 0.007 | +37% | 5.908 | 4.965 |
| 32 | 0.0208 | 0.022 | −5% | 4.979 | 4.965 |
| 61 | 0.0324 | 0.028 | +16% | 5.100 | 4.965 |
| 243 | 0.1052 | 0.097 | +8% | 4.845 | 4.965 |
| 1071 | 0.4364 | 0.430 | +1% | 4.923 | 4.965 |

索引路每一行都在 ±37% 以内（四行在 ±16% 以内），**六行的选择（走索引）与实测一致**，
也与 SQLite 自己在这六条上的计划一致。全表扫那一侧被当成常数 4.965 ms，实测在
4.845 ~ 5.996 之间（单调扫描不含投影，但命中行要构造成 Python 对象）——这是模型的
**简化**，不是它的结论来源。

## 已知的误差方向（模型在哪里会说错）

* **模型没有"投影宽度"这一维，而实测里投影越宽两边都越贵**（`p10` §6.1：同一条 WHERE
  改成 `SELECT answer_id, body_text`，全表扫从 4.966 ms 涨到 9.057 ms、索引从
  0.008 涨到 8.430）。把那一对宽投影常数代进来（`row_scan_ms=9.057/1439=0.00629`、
  `row_fetch_ms=0.00790`）得到 `s* = 0.796`，落在实测的翻转点区间
  **（0.744, 1.0] 之内**（s = 0.744 时索引 8.430 仍略便宜于 9.057，所以真实翻转点在它之上）
  ——也就是说**喂对常数它就还在量程内**，而喂错常数（拿只取 id 的 0.00040 去算宽投影）
  会给出一个差一个数量级的结论。这是本模型**最大的误差来源**，也是 `crossover_selectivity`
  把 `row_fetch_ms` 做成参数的原因。
* **模型不区分运算符**：等值与范围在这个粒度上都是一次树查找 + 回表。
  `op` 只进 `reason`（`EXPLAIN` 里要看得见）并**校验**（拼错的运算符当场报中文错），
  **不改变代价**。等值谓词的 `selectivity` 由调用方按 1/NDV 给。
* **模型不知道统计信息有多陈旧，也不估多列相关性**：`selectivity` 是调用方给的
  （Task 8 的混合查询从 `stats` 里拿）。模型对"输入是错的"没有任何防御——
  这也正是它只该做"两害相权"、不该自称"预测延迟"的原因。

三者都指向同一条使用纪律：**`reason` 里的两个数要一起看**。只报选中的那条路，
用户无法核对选得对不对——这正是 `cost.estimate` 的 `reason` 也带落选者的原因。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from sentidb.relational import schema

# 运算符表**只允许有一处定义**（与 `cost.py` 直接引用 `query._POST_ROUNDS` 同一条纪律）：
# 本模块接受的就是谓词语言的那一套比较运算符，`translate.py` 里那张 `_OP` 是它唯一的定义。
# 抄一份到这里，就会在"谓词语言加了 `LIKE`"的那天与翻译器分家，而分家的表现是
# 规划器认了一个翻译器不认的运算符（或反过来），不报错。
from sentidb.relational.translate import _OP as _COMPARISON_OPS

# ---- 标定常数（出处：`docs/reports/p10_relational_experiments.md` §7）----
#
# `ROW_SCAN_MS`：顺序扫一行（**含从 SQLite 取数**）。§7：`sqlite_scan` 在 `>9000`
#   （命中 0 行、纯扫描）4.966 ms ÷ 1439 行 = 0.00345 ms/行。
#   它对应的是 `sqlite_scan`，不是 `scan_mem`（纯 Python 循环过滤，快 170 ~ 190×，
#   G13）——**计时区里装了什么比臂叫什么名字重要**，选错臂这个常数会小两个数量级。
#   误差方向：同机跨轮漂移约 ±10%（与 P5 / 线 2 那几个常数同量级），
#   而它主要进"两条路的比值"，所以漂移影响的是**翻转点的位置**，不是"选哪条"。
ROW_SCAN_MS = 0.00345

# `INDEX_SEEK_MS`：一次索引查找（B+ 树从根到叶）的固定开销。
#   §7：`sqlite_index` 在 `>9000`（命中 0 行 ⇒ 只剩查找）实测 0.008 ms。
#   Task 4 的 `btree.stats()["height"]` 给出它要走几层（本项目实测树高 2）。
#   误差方向：**小但可观测**——它只在"表很小 + 命中很多"时改变选择
#   （n = 1、s = 1：算上查找 ⇒ 全表扫赢，去掉查找 ⇒ 索引赢）。
#   Step 4 问的"漏掉它会不会红"，答案是**会**，用例
#   `test_a_one_row_table_still_prefers_the_scan_because_the_seek_is_not_free` 钉的就是这一处。
INDEX_SEEK_MS = 0.008

# `ROW_FETCH_MS`：按索引命中的行**回表取一行**的成本。
#   §7：`sqlite_index` 六点最小二乘的斜率（`SELECT answer_id`，只取 id）：
#   0.00040 ms/行，R² = 0.9997。
#   **口径必须一起读**：这是**内存里**的回表，而且是**只取 id** 的投影。它比顺序扫一行
#   （0.00345）便宜 8.6 倍——这就是本库上索引永远划算的全部原因（见模块 docstring）。
#   真实磁盘库上回表是随机 I/O，比这大一到两个数量级，翻转点会提前（Step 3b 第 3 条）。
ROW_FETCH_MS = 0.00040

# 第二个口径：**同一台机器、同一个 §7** 量出来的宽投影回表斜率
#   （`SELECT answer_id, body_text` 六点最小二乘；截距 -0.1052 ms 是负的、不是物理量，
#   §7 已注明）。它是本项目量到的唯一一处"回表比顺序扫一行更贵"的口径（2.29×），
#   用途有两个：把翻转点演示进 s ≤ 1（s* = 0.436，s = 0.95 时全表扫赢），
#   以及给报告一个外推方向（用宽投影那一对常数 s* = 0.796，比实测偏晚）。
#   **不要**把它当默认值：默认口径是这份库真实的运行方式（SQLite 页缓存 + 只取 id）。
ROW_FETCH_MS_RANDOM_IO = 0.00790


@dataclass(frozen=True)
class AccessPath:
    """一条存取路径的估计：走哪条、估计多少毫秒、估计读多少行、为什么。"""

    kind: str                # "scan" | "index"
    table: str
    index: str | None
    milliseconds: float
    est_rows: int
    reason: str


def _ms(value: float) -> str:
    """4 位有效数字的毫秒。

    为什么不用 `:.2f`（计划原文的写法）：一张 1 行的表上两条路的代价都在 0.00x ms，
    两位小数会把它们**都印成 `0.00`**——"为什么没选另一条"这句话于是变成不可核对的。
    4 位有效数字同时够印 4.965 与 0.00345。
    """
    return f"{value:.4g}"


def _check(table: str, column: str, op: str) -> None:
    """三个输入都**当场**核对，全中文报错。

    为什么不静默放过：拼错的列名会让"这一列没有索引"变成"走全表扫"——一个看起来
    合理的错误答案（`schema.column_type` 的 docstring 为这一条写过理由）。
    运算符同理：它是这里唯一一个**不影响代价**的输入，不校验的话它就是个被丢掉的参数，
    而"丢掉一个参数、照常返回一个像样的计划"正是本项目最忌讳的形状。
    """
    schema.column_type(table, column)          # 不存在就当场报错（中文）
    if op not in _COMPARISON_OPS:
        raise ValueError(
            f"存取路径规划不认这个运算符：{op!r}"
            f"（可用：{', '.join(sorted(_COMPARISON_OPS))}）")


def crossover_selectivity(n_rows: int, *, row_fetch_ms: float = ROW_FETCH_MS,
                          row_scan_ms: float = ROW_SCAN_MS,
                          index_seek_ms: float = INDEX_SEEK_MS) -> float:
    """两条路打平的那个**选择性** `s*(n)`。可以大于 1 —— 那就是"本库上没有翻转点"。

    解 `index_seek_ms + n·s·row_fetch_ms = n·row_scan_ms`：

        s*(n) = (n·row_scan_ms - index_seek_ms) / (n·row_fetch_ms)

    `s*(n) > 1` ⟺ 在 s 的整个定义域 [0, 1] 里索引都更便宜。
    **它对 n 单调上升**（见模块 docstring），所以"加大 n_rows 让它落进 s ≤ 1"是反的；
    让它落进来的变量是 `row_fetch_ms`（回表贵不贵）。

    三个常数都可传入，因为模型只有"喂哪个标定"这一个自由度：只取 id、宽投影、
    磁盘随机 I/O 是**三对不同的常数**，而它们的 `s*` 差一个数量级（8.61 / 0.796 / 0.436）。
    """
    if n_rows <= 0:
        raise ValueError(f"n_rows 必须是正整数，收到 {n_rows!r}")
    if row_fetch_ms <= 0 or row_scan_ms <= 0:
        raise ValueError(
            f"每行成本必须是正数，收到 row_scan_ms={row_scan_ms!r}、"
            f"row_fetch_ms={row_fetch_ms!r}")
    return (n_rows * row_scan_ms - index_seek_ms) / (n_rows * row_fetch_ms)


def crossover_rows(selectivity: float, *, row_fetch_ms: float = ROW_FETCH_MS,
                   row_scan_ms: float = ROW_SCAN_MS,
                   index_seek_ms: float = INDEX_SEEK_MS) -> float:
    """两条路打平的那个**行数** `n*(s)`；`n < n*` 时全表扫更便宜。

    解同一个方程，这次把 n 解出来：

        n*(s) = index_seek_ms / (row_scan_ms - s·row_fetch_ms)

    分母 ≤ 0（也就是**索引按行就比顺序扫便宜**）时返回 `math.inf`——
    那种标定下全表扫**永远**翻不了身，返回一个"很大的有限数"会被调用方当成真的门槛。
    """
    if not 0.0 <= selectivity <= 1.0:
        raise ValueError(f"selectivity 必须落在 [0, 1]，收到 {selectivity!r}")
    denom = row_scan_ms - selectivity * row_fetch_ms
    if denom <= 0:
        return math.inf
    return index_seek_ms / denom


def plan_access(table: str, column: str, op: str, *, selectivity: float,
                n_rows: int) -> AccessPath:
    """在"全表扫"与"用列上的索引"之间按代价选一个。

    `op` 不改变代价（模型不区分等值与范围），只进 `reason`：`EXPLAIN` 里要看得见
    选的是哪条谓词，否则两条只在运算符上不同的查询会印出一模一样的计划。
    """
    _check(table, column, op)
    if not 0.0 <= selectivity <= 1.0:
        raise ValueError(f"selectivity 必须落在 [0, 1]，收到 {selectivity!r}")
    if n_rows <= 0:
        raise ValueError(f"n_rows 必须是正整数，收到 {n_rows!r}")

    scan_ms = n_rows * ROW_SCAN_MS
    est_rows = int(round(n_rows * selectivity))
    candidates = [AccessPath(
        kind="scan", table=table, index=None, milliseconds=scan_ms,
        est_rows=n_rows,
        reason=(f"全表扫 {table}.{column} {op}：{n_rows} 行 × {_ms(ROW_SCAN_MS)} ms/行"
                f" = {_ms(scan_ms)} ms"))]

    names = schema.indexes_on(table, column)
    if names:
        hit_ms = INDEX_SEEK_MS + est_rows * ROW_FETCH_MS
        candidates.append(AccessPath(
            kind="index", table=table, index=names[0], milliseconds=hit_ms,
            est_rows=est_rows,
            reason=(f"用 {names[0]}（{table}.{column} {op}）：查找 {_ms(INDEX_SEEK_MS)} ms + "
                    f"回表 {est_rows} 行 × {_ms(ROW_FETCH_MS)} ms/行"
                    f" = {_ms(hit_ms)} ms")))

    best = min(candidates, key=lambda p: p.milliseconds)
    others = [c for c in candidates if c is not best]
    if others:
        # **必须给出"为什么没选另一个"**——只报选中的那个，用户无法核对选得对不对。
        # 两个代价都要在句子里，否则"没选它"也只是个没有数字的判断。
        loser = others[0]
        loser_name = "全表扫" if loser.kind == "scan" else str(loser.index)
        best = AccessPath(
            best.kind, best.table, best.index, best.milliseconds, best.est_rows,
            f"{best.reason}；没选{loser_name}（{_ms(loser.milliseconds)} ms）")
    return best
