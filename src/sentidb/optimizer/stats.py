"""库级统计信息（`stats.json`）：收集什么、存在哪、什么时候算过期。

**为什么单独一个文件、不塞进 `meta.json`**：两者的变化频率与写入语义都不同。`meta.json`
是"这个库是什么"（维度、模型、事件参数），创建时写一次、极少变化，人也能读、`git diff`
看得出变化；统计信息是"这个库现在长什么样"，整份重写，而且主要是一张直方图
加一张来源表（几十个数字）。meta 的定位是"库级、**极少变化**的信息"——统计信息两条
都不满足。更硬的一条理由：meta 的规则是"创建时写入、打开时不覆盖"，而统计信息恰恰要
反复覆盖，两者的写入语义相反。

**为什么统计信息不参与崩溃恢复**：它可以从 `<kind>.rows` 重算（`collect_relational`
只读行，**一个向量都不读**）。丢了、旧了、读不懂了，最坏的后果都只是"规划器的输入变差"，
不会让查询给出错的答案——与事件树、向量索引同性质（spec 13.4 的派生结构原则）。

## 采集路径：只读关系侧的行

| 采集器 | 读什么 | 字段名长什么样 | 谁在用 |
|---|---|---|---|
| `collect_relational(store)` | `MultiModelStore` 的 `<kind>.rows` | **`表.列`**：`answer.voteup_count`（`executor._split_field` 那套） | 关系侧（`execute_join` 的选择性注入点） |

关系侧的列名与 kind 空间的名字是两套写法（`answers.voteup_count` 与
`answer.voteup_count`），而"这一列归谁"必须只有一个答案。所以"读哪一份数据"
这件事在**采集**时就定下来，估计器不许猜：`_split_column` 认形状，形状决定走哪一支。

## 冷跑的列式旁路（可选，不改变任何读数）

`columnar_cache` 会维护一份**按列**的派生快照（`<kind>.cols`：每列一份掩码加一份 numpy
数组 / 文本表）。有它对得上当前提交点的时候，`_kind_histograms` 不再把行段解成 21 万个
dict、再在纯 Python 里过一遍每个值，而是按列用 `np.unique` / `Counter` 数出**同一份**
`{值: 条数}`——形态规则仍然只有 `_histogram_from_counts` 那一处实现，所以分出几档、
哪个值落哪个桶，两条路逐格相同。

红线与 `columnar_cache` 同一条：**拿不到列存（开关 / pytest / 有写事务在飞）、列集合对
不上、读侧任何异常 ⇒ 悄悄退回行段**。行段永远是事实，列存只是它的派生。

**列统计（`Statistics.columns`）不落盘**（`to_json` 遇到它会当场报错，见那里的说明）。
"""

from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from sentidb import parallel
from sentidb.predicate import And, Compare, InSet, Not, Or

STATS_NAME = "stats.json"
STATS_FORMAT_VERSION = 1

# 直方图的桶数：16 桶在"千条级、跨几天"的数据上既能看出分布的峰，又不会多到每个桶里
# 只剩一两条（那样的直方图对选择率估计毫无帮助）。这是一个**建模选择**，不是测出来的数字。
# 两个地方用它：库级的时间直方图（`collect`），以及**按列的**数值直方图
# （`collect_relational` 里"不同取值多到没法整列装下"的那些列）。
HISTOGRAM_BINS = 16

#: 一列的**取值计数**最多记多少个不同取值。超过它，这一列**干脆不给统计**。
#:
#: 为什么不"只记前 N 个"：截断过的取值计数会让 `列 = <没记下来的那个值>` 估成
#: "一条都不命中"——那是一个**错的结论**，不是"未知"。而"这一列没有统计"至少是诚实的
#: （估计时会念出来，见 `UNKNOWN_*_SELECTIVITY`）。
#:
#: 1024 是按量级挑的：这份快照是每次 `column_statistics()` 重建一次的内存对象，
#: 而上千个不同取值的列（正文、id）本来就该走分桶、或者不值得整列记下来。
COLUMN_VALUE_LIMIT = 1024

#: 一张表的一列**没有统计可用**时用的比例。
#:
#: **不是 1.0。** 1.0 的含义是"全部命中"，那是"未知"能被写成的最坏的一种：
#: 它让每个候选看起来一样贵（都不过滤），而且与"估过了、确实全中"**长得一模一样**
#: ——一个错的估计至少还是一次估计，而一个假装知道的未知会让人不去查它。
#:
#: 两个数分开，是因为等值与范围的默认量级本来就不同（PostgreSQL 的
#: `DEFAULT_EQ_SEL = 0.005`、`DEFAULT_RANGE_INEQ_SEL = 1/3`：等值通常筛掉绝大多数行，
#: 范围命中三分之一是个不置可否的中间值）。**照抄的是"统计缺失时的默认选择率"这个
#: 通行做法，不是本项目测出来的数字**——所以它们必须**在说明里被念出来**
#: （`explain_selectivity(...).note` 就是那句话）。
#:
#: 与 `relational/join._every_row` / `executor.execute(selectivity=None)` 那个 `1.0`
#: 是**两件事**：那一个是"我没有估计器"（上界口径，安全的一端，文档化了，不许动），
#: 这一个是"我有估计器，但这一列没统计"（那是要改的一端）。
UNKNOWN_EQUALITY_SELECTIVITY = 0.005
UNKNOWN_RANGE_SELECTIVITY = 1.0 / 3.0

#: "这一列没有列统计"这句话（`explain_selectivity` 会把它念出来）。
#: 写成一处，免得采集端与估计端各说各的。
_NO_COLUMN_STATS = "这一列没有列统计（这一列全为空，或者不同取值多到不值得整列记下来）"

#: "这份统计答不了这一问"（类型比不了、运算符不认识）——与"没有统计"要分得开：
#: 前者是"我有这一列的分布，但它回答不了这个比较"，后者是"我压根没有这一列的数据"。
_CANNOT_ANSWER = "这一列的分布答不了这一问"


def _as_int(value, name: str) -> int:
    """JSON 里的整数：bool 也拦下（它是 int 的子类，`True` 会悄悄变成 1）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{STATS_NAME} 的 {name} 必须是整数，收到 {value!r}")
    return int(value)


def _apportion(edges, counts, total: float, lo: float, hi: float) -> float:
    """等宽直方图在**半开窗口 `[lo, hi)`** 上摊分出来的比例 ∈ [0, 1]。

    **本模块唯一一处摊分算术**：库级的时间直方图（`Statistics.time_fraction`）与
    按列的数值直方图（`ColumnHistogram._window`）都走这里。两份实现迟早会分叉，
    而分叉的表现是"两个估计器对同一件事给两个数"，谁也说不清哪个对。

    整桶落在窗口内就整桶计入；被窗口切开的桶按"该桶跨度里被覆盖的比例"摊分。
    桶宽为 0（退化：这一列/这一段时间只有一个点）时按"点在不在窗口里"计。
    """
    if total <= 0 or not counts:
        return 0.0
    got = 0.0
    for index, count in enumerate(counts):
        if count == 0:
            continue
        bin_lo, bin_hi = edges[index], edges[index + 1]
        width = bin_hi - bin_lo
        if width <= 0.0:
            overlap = 1.0 if bin_lo >= lo and bin_lo < hi else 0.0
        else:
            covered = min(bin_hi, hi) - max(bin_lo, lo)
            overlap = 0.0 if covered <= 0.0 else min(1.0, covered / width)
        got += count * overlap
    return min(1.0, max(0.0, got / total))


def _weighted_histogram(pairs, *, bins: int) -> tuple:
    """**加权**等宽直方图：`pairs` 是 `(值, 条数)`，返回 `(edges, counts)`。

    与 `_histogram` 的差别只在权重：那一边数的是"元素个数"（时间戳那条路每个文档
    恰好一个点），这一边每个**取值**带条数——重复的取值不能展开成重复元素
    （那会造一个 O(行数) 的中间列表，而这里只需要 O(不同取值)）。

    范围退化（所有值相同、或者只有一个取值）时上下界各撑开 1：桶宽为 0 会让摊分除零，
    那种错会在很远的地方以"除零"的面目出现。恰好等于上界的那个值归**最后一个桶**。
    """
    pairs = list(pairs)
    if not pairs:
        return tuple([0.0] * (bins + 1)), tuple([0] * bins)
    lo = min(value for value, _count in pairs)
    hi = max(value for value, _count in pairs)
    if hi <= lo:
        lo, hi = lo - 1.0, hi + 1.0
    width = (hi - lo) / bins
    edges = [lo + width * index for index in range(bins + 1)]
    counts = [0] * bins
    for value, count in pairs:
        index = int((value - lo) / width)
        counts[bins - 1 if index >= bins else index] += count
    return tuple(edges), tuple(counts)


@dataclass(frozen=True)
class ColumnHistogram:
    """**一列**的分布：数值列按等宽直方图分桶、取值少的列按取值计数。

    两种形态**互斥**（构造期校验，`values` 与 `edges`/`counts` 必须恰好给一种）：

    * `edges` / `counts`：`bins` 个桶、`edges` 比 `counts` 多一个端点；
    * `values`：`{值: 条数}`——不同取值少到能整列装下的那些列（计数列、来源列、id 列）。
      **这时用精确分布，不用桶**：多出来的信息是白拿的，而分桶只会把它变成近似。

    口径（读下面的数字时必须连它一起读）：

    * `n_rows`：这一列**有值**的行数（缺列与 `None` 都不计）。**比例的分母是它**，
      不是全表行数——一个只有部分行带这一列的库，分母是带这一列的那些行。
    * `n_distinct`：观测到的不同取值个数；走分桶那条路时是 `0`（分桶不记它，
      而不是"0 个不同取值"）。
    * `integral`：取值全是 `int`。它决定 `<=` / `>` 能不能用**后继** `v+1`：
      整数列上 `<= 100` 恰好是 `< 101`，浮点列上它不是（这是算出来的差别，
      不是为了好看——库级时间直方图那条路就不区分，因为时间戳本身几乎不重复）。
    """

    kind: str
    column: str
    n_rows: int
    n_distinct: int = 0
    integral: bool = True
    edges: tuple = ()
    counts: tuple = ()
    values: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not self.kind:
            raise ValueError(f"列统计的表名必须是非空字符串，收到 {self.kind!r}")
        if not isinstance(self.column, str) or not self.column:
            raise ValueError(f"列统计的列名必须是非空字符串，收到 {self.column!r}")
        if isinstance(self.n_rows, bool) or not isinstance(self.n_rows, int) or self.n_rows < 0:
            raise ValueError(
                f"{self.kind}.{self.column} 的 n_rows 必须是非负整数，收到 {self.n_rows!r}")
        if not isinstance(self.values, dict):
            raise ValueError(
                f"{self.kind}.{self.column} 的 values 必须是 {{值: 条数}} 的 dict，"
                f"收到 {type(self.values).__name__}：{self.values!r}")
        bucketed = bool(self.counts) or bool(self.edges)
        if bucketed == bool(self.values):
            raise ValueError(
                f"{self.kind}.{self.column} 的列统计形状不合法：分桶（edges/counts）与"
                f"取值计数（values）**必须恰好给一种**——两种都给（或都不给）时"
                f"「按哪一份估」是猜的。收到 edges={len(self.edges)} 个、"
                f"counts={len(self.counts)} 个、values={len(self.values)} 个")
        if bucketed:
            if len(self.edges) != len(self.counts) + 1:
                raise ValueError(
                    f"{self.kind}.{self.column} 的列直方图自相矛盾：edges 有 "
                    f"{len(self.edges)} 个、counts 有 {len(self.counts)} 个"
                    f"（edges 必须比 counts 多一个）")
            object.__setattr__(self, "edges", tuple(float(edge) for edge in self.edges))
            object.__setattr__(self, "counts", tuple(int(count) for count in self.counts))
        else:
            values = {key: int(count) for key, count in self.values.items()}
            if self.n_distinct != len(values):
                raise ValueError(
                    f"{self.kind}.{self.column} 自相矛盾：n_distinct={self.n_distinct}，"
                    f"而取值计数里有 {len(values)} 个不同取值")
            for count in values.values():
                if count < 0:
                    raise ValueError(
                        f"{self.kind}.{self.column} 的取值计数不能是负数：{count}")
            object.__setattr__(self, "values", values)
        if any(count < 0 for count in self.counts):
            raise ValueError(f"{self.kind}.{self.column} 的桶计数不能是负数")
        if sum(self.counts) + sum(self.values.values()) != self.n_rows:
            raise ValueError(
                f"{self.kind}.{self.column} 的分布与 n_rows 对不上：合计 "
                f"{sum(self.counts) + sum(self.values.values())}，n_rows {self.n_rows}")

    def fraction(self, op: str, value):
        """`这一列 op 值` 命中这一列的**比例** ∈ [0, 1]；**这一问答不了时返回 `None`**。

        返回 `None` 与返回 `0.0` 是两件事：`0.0` 是"统计说没有行命中"（一个**结论**），
        `None` 是"这份分布答不了这一问"（一个**缺口**）。后者会被念成"未知"，
        而前者会被当成一条依据——把缺口说成结论，正是本模块要消灭的那种错。
        """
        if self.n_rows <= 0:
            return 0.0
        if self.values:
            return self._from_values(op, value)
        return self._from_bins(op, value)

    def _from_values(self, op: str, value):
        """取值计数那条路：**整列都在手里**，所以等值与范围都是精确的。

        与字面量比不了（类型不一致，例如这一列是文本而字面量是数）时返回 `None`：
        静默按"不匹配"算是**错的**——`voteup_count > '正文'` 在 SQL 里是类型错，
        在这里也一样比不了。
        """
        hits = 0
        try:
            for observed, count in self.values.items():
                if op in ("=", "=="):
                    matched = observed == value
                elif op in ("!=", "<>"):
                    matched = observed != value
                elif op == "<":
                    matched = observed < value
                elif op == "<=":
                    matched = observed <= value
                elif op == ">":
                    matched = observed > value
                elif op == ">=":
                    matched = observed >= value
                else:
                    return None               # 运算符不认识：这一问不猜
                if matched:
                    hits += count
        except TypeError:
            # 这一列的值与字面量比不了（文本 vs 数）。**返回 None 而不是 0**：
            # "比不了"是一个缺口，"不匹配"是一个结论。
            return None
        return hits / self.n_rows

    def _from_bins(self, op: str, value):
        """分桶那条路：范围按桶摊分、等值按"桶内均匀"（标准做法，因此**是近似**）。"""
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if op in ("=", "=="):
            return self._point(number)
        if op in ("!=", "<>"):
            point = self._point(number)
            return None if point is None else 1.0 - point
        successor = number + 1.0 if self.integral else number
        if op == "<":
            return self._window(-math.inf, number)
        if op == "<=":
            return self._window(-math.inf, successor)
        if op == ">":
            return 1.0 - self._window(-math.inf, successor)
        if op == ">=":
            return 1.0 - self._window(-math.inf, number)
        return None

    def _window(self, lo: float, hi: float):
        return _apportion(self.edges, self.counts, float(self.n_rows), lo, hi)

    def _point(self, number: float):
        """`这一列 = number` 的比例：`桶里的条数 / (n_rows × 桶宽)`。

        落在直方图覆盖范围之外的一律 **0.0**——那是**结论**而不是窟窿：直方图的端点是
        从数据里取的（这一列的最小/最大值），那个值真的不在这段里。
        """
        if number < self.edges[0] or number > self.edges[-1]:
            return 0.0
        for index, count in enumerate(self.counts):
            if count == 0:
                continue
            bin_lo, bin_hi = self.edges[index], self.edges[index + 1]
            if not bin_lo <= number <= bin_hi:
                continue
            width = bin_hi - bin_lo
            if width <= 0.0:
                return min(1.0, count / self.n_rows)
            return min(1.0, count / (self.n_rows * width))
        return 0.0


@dataclass(frozen=True)
class Statistics:
    """一次 `ANALYZE` 的结果：库级计数 + 来源分布 + 时间直方图。

    `n_docs` / `n_live` / `n_deleted` 三个计数同时是这份统计的**快照指纹**：重新打开库时
    拿它们与当前盘上的计数一比，就知道它是不是过期了（见 `StatsView.of`）。三者必须一起存
    ——只存 `n_live` 的话，"删了 10 条又加了 10 条"会被误判成没过期。

    构造期就校验四条不变量（见 `__post_init__`）：这份对象要么自洽，要么根本不该存在。
    一张自相矛盾的直方图不会让任何查询失败，只会让规划器选出一个理由说不通的计划。

    `columns` 是**关系侧**那份采集（`collect_relational`）产出的按列分布：
    `(kind, 列名) → ColumnHistogram`。线 3 那份 `collect` 一个都不产出（它认的是裸名，
    两边没有桥，见模块文档）。**时间维度允许缺席**：`time_edges` 与 `time_counts`
    都是空 = "这份统计没有库级时间维度"（关系侧的时间是 `answer.created_at` 这样的一列，
    它照列统计走，不冒充库级直方图）——两者只给一个仍然当场报错。
    """

    n_docs: int
    n_live: int
    n_deleted: int
    sources: dict = field(default_factory=dict)     # 来源 → 存活条数
    time_edges: tuple = ()                          # 长度 = bins + 1
    time_counts: tuple = ()                         # 长度 = bins
    analyzed_at: str = ""                           # 带时区的 ISO 8601
    seconds: float = 0.0                            # 收集耗时（如实记录，不参与判断）
    columns: dict = field(default_factory=dict)     # (kind, 列) → ColumnHistogram

    def __post_init__(self) -> None:
        if self.n_docs != self.n_live + self.n_deleted:
            raise ValueError(
                f"统计信息自相矛盾：n_docs({self.n_docs}) != n_live({self.n_live}) "
                f"+ n_deleted({self.n_deleted})")
        if self.time_edges or self.time_counts:
            if len(self.time_edges) != len(self.time_counts) + 1:
                raise ValueError(
                    f"时间直方图自相矛盾：edges 有 {len(self.time_edges)} 个、"
                    f"counts 有 {len(self.time_counts)} 个（edges 必须比 counts 多一个）")
            if sum(self.time_counts) != self.n_live:
                raise ValueError(
                    f"时间直方图与存活数对不上：直方图合计 {sum(self.time_counts)}，"
                    f"n_live {self.n_live}")
        if sum(self.sources.values()) != self.n_live:
            raise ValueError(
                f"来源计数与存活数对不上：来源合计 {sum(self.sources.values())}，"
                f"n_live {self.n_live}")
        for key, histogram in self.columns.items():
            if (not isinstance(key, tuple) or len(key) != 2
                    or not all(isinstance(part, str) and part for part in key)):
                raise ValueError(
                    f"列统计的键必须是 (表, 列) 两个非空字符串，收到 {key!r}")
            if not isinstance(histogram, ColumnHistogram):
                raise ValueError(
                    f"{key} 的列统计必须是 ColumnHistogram，收到 "
                    f"{type(histogram).__name__}：{histogram!r}")
            if (histogram.kind, histogram.column) != key:
                raise ValueError(
                    f"列统计挂错了地方：键是 {key}，而这张分布说的是 "
                    f"({histogram.kind}, {histogram.column})——两处不一致时"
                    f"「这份分布是谁的」是猜的")
        # 只读约定：把传进来的 dict / 序列复制一份，调用方之后改它不会影响这份统计
        object.__setattr__(self, "sources", {str(k): int(v) for k, v in self.sources.items()})
        object.__setattr__(self, "time_edges", tuple(float(e) for e in self.time_edges))
        object.__setattr__(self, "time_counts", tuple(int(c) for c in self.time_counts))
        object.__setattr__(self, "columns", dict(self.columns))

    @property
    def bins(self) -> int:
        return len(self.time_counts)

    def source_count(self, source: str) -> int:
        """该来源的存活条数（没见过的来源返回 0——它的语义就是"零条"，不是"未知"）。"""
        return int(self.sources.get(str(source), 0))

    def has_column_statistic(self, kind, column) -> bool:
        """这个 `(表, 列)` 有没有一份分布。

        **与"分布里没有这个值"是两件事**：前者是"没有数据可查"，后者是"查过了，
        这个值不在里面"（一个结论）。要让"没有统计的列不许被估成 1.0"这条判据有意义，
        前提就是这两件事分得开。
        """
        if not isinstance(kind, str) or not kind:
            raise ValueError(f"表名必须是非空字符串，收到 {kind!r}")
        if not isinstance(column, str) or not column:
            raise ValueError(f"列名必须是非空字符串，收到 {column!r}")
        return (kind, column) in self.columns

    def column_of(self, field):
        """`表.列` 那张分布；**裸名、或者这一列没采到 → `None`**。

        这是"两个命名空间"的桥在估计这一侧的入口：`None` 的含义是"这一列没有统计"，
        调用方据此走"未知"那一支，**不许当成"全部命中"**。
        """
        split = _split_column(field)
        return None if split is None else self.columns.get(split)

    def selectivity_of(self, table, column, op, value) -> float:
        """注入给 `relational.join.execute_join(selectivity_of=…)` 的那个估计函数。

        它的签名**就是**那个注入点的签名（`(表, 列, 运算符, 值) -> [0,1] 的比例`），
        所以"把按列统计接上连接规划器"这件事就是一句
        `execute_join(..., selectivity_of=stats.selectivity_of)`
        ——不需要另发明一个 `estimate_rows`（计划自查块第四条）。

        口径与 `estimate_selectivity` 的**唯一差别**：这里不设下界。下界 `1/n_live`
        是"这一次估计的分辨率到此为止"的说法，属于公开入口；连接规划器要的是
        "筛后比例"本身。两者的**算术是同一处**（`_selectivity` 对同一个 `Compare`
        节点求值），所以不会各算各的。
        """
        if not isinstance(table, str) or not table:
            raise ValueError(f"表名必须是非空字符串，收到 {table!r}")
        if not isinstance(column, str) or not column:
            raise ValueError(f"列名必须是非空字符串，收到 {column!r}")
        if "." in table or "." in column:
            raise ValueError(
                f"表名与列名里都不许有点（拿它们拼出来的是 `表.列`）：收到 "
                f"{table!r}.{column!r}")
        leaf = _selectivity(Compare(f"{table}.{column}", op, value), self)
        return min(1.0, max(0.0, leaf.fraction))

    def time_fraction(self, lo: float, hi: float) -> float:
        """存活文档里时间戳落在 `[lo, hi)` 的比例（按桶**线性摊分**）。

        摊分的算术在 `_apportion`（与按列的数值直方图**共用那一处**）。
        精度受桶宽限制：**边界那两条最多差一个桶宽**。
        窗口完全落在直方图范围之外时返回 0 或 1，不报错——"这个谓词筛不到东西"是一个
        合法的估计结果。
        """
        return _apportion(self.time_edges, self.time_counts, float(self.n_live), lo, hi)


def collect_relational(store, *, now: str | None = None,
                       bins: int = HISTOGRAM_BINS) -> Statistics:
    """读一遍 `MultiModelStore` 的**行**，产出"库级计数 + **每列一张分布**"。

    关系侧的数据在 `<kind>.rows` 里、字段是 `表.列`；读哪一份在采集时就定下来。

    `store` 只需要 `kinds()` / `rows_in(kind)` / `all_rows(kind)` / `columns_of(kind)`
    （测试里可以拿一个桩顶替，不必真的建库）。

    ## 逐 kind 可切：冷跑走多进程（`docs/19` 第 16 项）

    `_kind_histograms` **只看一个 kind 的行**，产出的又是小对象（每列一张
    `ColumnHistogram` 的 bins）⇒ 一个 kind 一片，天然可切。子进程**不把行 dict 或
    700 万个取值 pickle 回来**：它们在子进程里就被折成直方图了（跨进程搬 158 MB 行段
    一定比串行还慢）。切不动 / 任何一步出岔子 ⇒ 悄悄退回串行，**结果逐格相同**
    （两条路共用 `_kind_histograms` / `_histogram_from_counts`）。

    ⚠️ 子进程开库走 `recover="report"`（只读、不取锁）：所以它**不懒建**空段——缺段的
    kind 照旧回 0 行，只是不再顺手建一个 0 字节的 `<kind>.rows`。落盘格式与读数都没变。

    口径（读数字时必须连它一起读）：

    * 比例的分母是**这一列有值的行数**（`ColumnHistogram.n_rows`），不是全表行数；
    * `n_docs` **含墓碑**（`rows_in` 数的是行号空间），`n_live` 是扫到的存活行数，
      `n_deleted = n_docs - n_live`；
    * `sources` 用 **kind**（关系侧没有"来源"，它有的是表）——于是
      `sum(sources) == n_live` 这条既有不变量照旧成立；
    * **库级时间维度是空的**（`time_edges`/`time_counts` 都不给）：关系侧的时间是
      `answer.created_at` 这样的一列，它照列统计走，**不冒充**库级时间直方图。
    """
    start = time.perf_counter()
    kinds = tuple(store.kinds())
    columns, sources, n_docs = _collect_kinds(store, kinds, bins=bins)
    return _statistics_from(columns, sources, n_docs, now=now, started=start)


def _statistics_from(columns: dict, sources: dict, n_docs: int, *,
                     now: str | None, started: float) -> Statistics:
    """三样散件 → `Statistics`（**串行、并行、提前派工三条路共用这一处**）。

    `n_live` / `n_deleted` / `analyzed_at` / `seconds` 在这里算，三条路因此不可能在
    "哪个数进哪一格"上分叉。
    """
    n_live = sum(sources.values())
    return Statistics(
        n_docs=n_docs, n_live=n_live, n_deleted=n_docs - n_live,
        sources=sources, columns=columns,
        analyzed_at=now or datetime.now(timezone.utc).isoformat(),
        seconds=time.perf_counter() - started,
    )


def _collect_kinds(store, kinds, *, bins: int) -> tuple:
    """逐 kind 取行 → 每列一张分布，返回 `(columns, sources, n_docs)`。

    能并行就并行（**一个 kind 一片**，见 `collect_relational` 的 docstring），
    任何一步不顺 —— 开关说串行、池建不起来、子进程崩、IPC 失败 —— 都悄悄退回串行。
    两条路的结果逐格相同：并行那一侧的子进程调的是**同一个** `_kind_histograms`。
    """
    # 缺的列存先**并行**建好：不建的话，冷跑的 _kind_histograms 会各自串行建一份
    # （六个 kind 2.6 s），把这一条旁路的收益整个吃掉。
    from sentidb import columnar_cache

    columnar_cache.prepare(store, kinds)
    if len(kinds) > 1:
        args = parallel.reader_args(store)
        if args is not None:
            tasks = [dict(args, kind=kind, bins=bins) for kind in kinds]
            try:
                return _assemble_kinds(parallel.map_tasks(_kind_histogram_task, tasks), kinds)
            except parallel.ParallelUnavailable:
                pass
            except Exception:
                pass        # 红线：并行是加速，不是判据（不打印、不改输出）
    return _assemble_kinds(_serial_kind_results(store, kinds, bins=bins), kinds)


def _assemble_kinds(results, kinds) -> tuple:
    """`[{kind, n_rows, rows_in, histograms}]` → `(columns, sources, n_docs)`。

    串行与并行**共用这一处拼装**：`sources` 与 `columns` 的插入次序因此与 kind 的次序
    一致（`mm-stats` 的 `--json` 会按 `(kind, 列)` 排序再输出，所以次序不是判据，但
    同一份代码给出同一份次序总是更好）。
    """
    by_kind = {result["kind"]: result for result in results}
    columns: dict = {}
    sources: dict = {}
    n_docs = 0
    for kind in kinds:
        result = by_kind[str(kind)]
        n_docs += int(result["rows_in"])
        sources[str(kind)] = int(result["n_rows"])
        for column, histogram in result["histograms"]:
            if histogram is not None:
                columns[(str(kind), column)] = histogram
    return columns, sources, n_docs


def _serial_kind_results(store, kinds, *, bins: int) -> list:
    """串行那一半：逐 kind 一张分布。

    `rows=None` 是**故意**的：行段要不要解，由 `_kind_histogram_result` 按"列存能不能顶替"
    决定。列存顶得上时，那 158 MB 的行 dict 根本不会被造出来（见 `_columnar_histograms`）。
    """
    return [_kind_histogram_result(kind, store.columns_of(kind), None, bins=bins,
                                   rows_in=int(store.rows_in(kind)), store=store)
            for kind in kinds]


def _kind_histogram_result(kind, columns, rows, *, bins: int, rows_in: int,
                           store=None) -> dict:
    """一个 kind 的行 → 它全部列的分布（**串行与子进程共用这一处**，所以逐格相同）。

    `rows=None` = "行段还没解"：先试列式旁路（`_kind_histograms` 自己那一条支路），
    拿不到（见 `_usable_column_file` 的三条路）再读一遍 `all_rows` 走原来的行段。
    **两条路的 `histograms` 逐格相同**，`n_rows` 也相同（列存的 `n_rows` 是**活行数**，
    与 `all_rows` 跳过墓碑之后的行数同一个口径）。
    """
    handle = _usable_column_file(store, kind, columns)
    if handle is not None:
        try:
            histograms = list(_kind_histograms(str(kind), columns, None, bins=bins,
                                               handle=handle))
            n_rows = int(handle.n_rows)
        except Exception:
            histograms = None          # 红线：旁路出错 ⇒ 退回行段，读数一格不改
        finally:
            handle.close()
        if histograms is not None:
            return {"kind": str(kind), "n_rows": n_rows, "rows_in": int(rows_in),
                    "histograms": histograms}
    if rows is None:
        if store is None:
            raise ValueError("没有 store 就必须把行段传进来：否则这个 kind 一列都采不到")
        rows = [row for _key, row in store.all_rows(kind)]
    histograms = list(_kind_histograms(str(kind), columns, rows, bins=bins))
    return {"kind": str(kind), "n_rows": len(rows), "rows_in": int(rows_in),
            "histograms": histograms}


#: `mm-stats` 提前派工 / 正常并行时，子进程缓存各自那份只读句柄用（见
#: `MultiModelStore.column_statistics_deferred`）。**只读**：`recover="report"`。
_STATS_CHILD_STORES: dict = {}


def _stats_child_store(path: str, order: int):
    """子进程里那个只读句柄（同一进程内复用；进程退出时自然释放）。"""
    from sentidb.multimodel import MultiModelStore   # 局部 import：依赖方向（见模块文档）

    cache_key = (path, order)
    store = _STATS_CHILD_STORES.get(cache_key)
    if store is None:
        store = MultiModelStore(path, order=order, recover="report")
        _STATS_CHILD_STORES[cache_key] = store
    return store


def _kind_histogram_task(task: dict) -> dict:
    """**一个 kind 一片**（列统计的子进程入口）。

    子进程只带走**直方图 bins**（`ColumnHistogram` 是冻结 dataclass、几 KB），
    **不带行 dict、不带取值表** —— 那两样正是 158 MB / 700 万个值的来源。
    列存能顶替时，子进程连"解行段"这一步都不做（`rows=None`，见 `_kind_histogram_result`）。
    """
    store = _stats_child_store(task["path"], task["order"])
    kind = task["kind"]
    return _kind_histogram_result(kind, store.columns_of(kind), None,
                                  bins=task["bins"], rows_in=int(store.rows_in(kind)),
                                  store=store)


class _StatsJob:
    """`start_collect_relational` 的句柄：**派工**与**收结果**分开。

    为什么要分开：`mm-stats` 冷跑里 `column_statistics()` 之前还有约 1.8 s 的结构读数，
    而子进程那笔 ~0.9 s 的启动税（重新 import numpy + 只读开库）可以叠在那段时间里。
    句柄只有两个方法：`result()`（取统计，子进程的异常原样上抛）与 `abandon()`
    （不要结果了、直接关池，幂等）。
    """

    def __init__(self, job, kinds, now, started: float) -> None:
        self._job = job
        self._kinds = kinds
        self._now = now
        self._started = started

    def result(self) -> Statistics:
        results = self._job.result()
        columns, sources, n_docs = _assemble_kinds(results, self._kinds)
        return _statistics_from(columns, sources, n_docs, now=self._now,
                                started=self._started)

    def abandon(self) -> None:
        self._job.abandon()


def start_collect_relational(store, *, now: str | None = None,
                             bins: int = HISTOGRAM_BINS):
    """把逐 kind 的列统计**先派出去**，返回一个 `.result()` / `.abandon()` 的句柄。

    **不可并行 ⇒ `None`**（调用方照旧走 `collect_relational`，输出一个字不差）：
    只有一个 kind、开关说串行、或者 store 手上有在飞的写事务（子进程看不见本批）。

    能并行时子进程**此刻已经在跑了**——调用方拿到句柄可以先去干别的。这就是
    `mm-stats` 冷跑把墙钟压下来的那 1 s 的来源（见 `MultiModelStore.column_statistics_deferred`）。
    """
    kinds = tuple(store.kinds())
    if len(kinds) < 2:
        return None
    args = parallel.reader_args(store)
    if args is None:
        return None
    tasks = [dict(args, kind=kind, bins=bins) for kind in kinds]
    try:
        job = parallel.submit(_kind_histogram_task, tasks)
    except Exception:
        return None
    return _StatsJob(job, kinds, now, time.perf_counter())


def _usable_column_file(store, kind, columns):
    """这个 kind 的列式快照**能不能顶替行段**：拿得到、而且列集合盖得住 schema 那一份。

    返回 `ColumnFile`（**调用方负责 `close()`**）或者 `None`（= 走原来的行段）。

    三条"返回 None"的路，都是"这一份列存不该被信"：

    * `columnar_cache` 说现在不给（`SENTIDB_NO_COLUMNAR` / pytest / 有写事务在飞 /
      没有行段的 kind）——它自己会把任何异常收成 `None`；
    * 列清单对不上（`set(handle.columns) >= set(columns)` 不成立）：schema 在列存建好之后
      变过，快照里根本没有这一列 ⇒ 拿它算出来的"这一列没有值"是**假的**；
    * 浮点列里有整数值（`3` 还是 `3.0`，列存分不出来，见下面那段）：读回来的键类型会与
      行段不同，而键类型会进 `mm-stats` 的形态那一格与 `--json` 的键。

    形状不认识 / 读侧抛异常同样 `None`：红线是"任何岔子都退回行段"，行段永远是事实。
    """
    if store is None:
        return None
    # 局部 import：`columnar_cache` 会拉进 `storage.columnar`（模块级 import numpy），
    # 而这份统计在 pytest 里、在 `SENTIDB_NO_COLUMNAR=1` 时**一次都用不到它**——
    # 不该让"只想读一份行分布"的调用方替 numpy 付导入税（与 `_stats_child_store`
    # 那个局部 import 同一条理由）。
    from sentidb import columnar_cache

    try:
        handle = columnar_cache.column_file(store, kind)
    except Exception:
        return None
    if handle is None:
        return None
    try:
        if not set(handle.columns) >= {str(column) for column in columns}:
            handle.close()
            return None
        # 列存的类型判定（`storage/columnar._choose_type`）把 int 与 float 混着的列**整列**
        # 存成 float64，于是原来那个 int 读回来是 3.0：`values` 的键会从 `3` 变成 `3.0`
        # （`mm-stats` 的形态格、`--json` 的键都跟着变），而 `np.unique` 还会把 nan 收成
        # 一个键（行段那条路里每行的 nan 都是**另一个对象**，是另一个键）。
        # 判据只能取"**一个整数值都没有**"：非整数值一定是真正的 float（int 不可能是 1.5），
        # 这时两条路的键都是 float；只要有任意一个整数值，它就可能来自 int、也可能来自 3.0，
        # 而列存把这条区别丢了。这类列在真库里没有，但"没有"不是判据 ⇒ 见到就把这个 kind
        # 让给行段，读数一格不改，代价只是不再走旁路。
        float_columns = [str(name) for name in handle.columns
                         if handle.type_of(name) == "float64"]
        if float_columns:
            import numpy as np            # 局部 import：只有真有浮点列时才付这笔税

            for name in float_columns:
                values = handle.array(name)[handle.mask(name)]
                if values.size == 0:
                    continue                # 全空列：两条路都给出 {v: n} 的空表
                if not np.all(np.isfinite(values)):
                    handle.close()
                    return None             # nan / inf：见上面那段
                if np.any(values == np.floor(values)):
                    handle.close()
                    return None             # 有整数值：分不出原来的 int / float
    except Exception:
        handle.close()
        return None
    return handle


def _columnar_histograms(kind: str, columns, handle, *, bins: int) -> list:
    """**列存支路**：一个 kind 的每一列，直接用 numpy / 内置数出那份 `{值: 条数}`。

    与行段那条路产出**同一份 `seen`**（`_histogram_from_counts` 的中间量），成型仍然只
    调用 `_histogram_from_counts`：三条形态规则只有那一份实现，两条路不可能在"哪种列给
    桶、哪种列给取值表"上分叉。

    键的类型必须与行段**逐字相同**：`np.unique` 交出来的是 `np.int64` / `np.float64` /
    `np.bool_`，而 `_histogram_from_counts` 的判据看的是 **Python 标量**——
    `np.int64` / `np.bool_` 都不是 `int` / `bool` 的子类，于是"这一列算不算数值列"
    与 `integral`（整数列才能用**后继** `v+1`，见 `ColumnHistogram.integral`）会一起翻转，
    分档结果就与行段不同了。所以一律 `.tolist()` 转回 Python 的 `int` / `float` / `bool`。

    文本 / JSON 列走 `collections.Counter`（C 实现的计数，与逐行 `target[value] += 1` 同一
    件事）：`handle.texts()` 已经解好了值（JSON 列已 `loads`），掩码 0 的槽位是 `None`，
    正好对上"缺失与 `None` 都算没有值"的口径。
    """
    import numpy as np               # 局部 import：列式旁路关闭时（pytest / 行段）不加载

    histograms: list = []
    for column in columns:
        name = str(column)
        column_type = handle.type_of(name)
        if column_type in ("int64", "float64", "bool"):
            values = handle.array(name)[handle.mask(name)]
            unique, counts = np.unique(values, return_counts=True)
            seen = dict(zip(unique.tolist(), counts.tolist()))
            histograms.append(
                (name, _histogram_from_counts(kind, name, seen, bins=bins)))
            continue
        texts = handle.texts(name)
        if column_type == "text":
            # 文本列的值**一定是 str** ⇒ 一定非数值 ⇒ 不同取值一旦超过 `COLUMN_VALUE_LIMIT`，
            # 这一列的结论就已经是 `None`（行段那条路是边插边判，这里是分块判）。分块是为了
            # **不把 12 万个长字符串全数完**：`user.src_id` 这类列在第一个分块就收手。
            # 结论与行段逐字相同，省掉的只是"把结论已经定下来的东西继续塞进表里"。
            seen = Counter()
            for start in range(0, len(texts), 4096):
                seen.update(item for item in texts[start:start + 4096]
                            if item is not None)
                if len(seen) > COLUMN_VALUE_LIMIT:
                    seen = None
                    break
            if seen is None:
                histograms.append((name, None))
                continue
            histograms.append(
                (name, _histogram_from_counts(kind, name, seen, bins=bins)))
            continue
        # JSON 列：值可能是数（大整数、浮点），也可能是文本——"数值 / 非数值"要看**值**，
        # 所以这里不提前收手，整张表交给 `_histogram_from_counts`（它第二条就是那条上限）。
        seen = Counter(item for item in texts if item is not None)
        histograms.append((name, _histogram_from_counts(kind, name, seen, bins=bins)))
    return histograms


def _kind_histograms(kind: str, columns, rows, *, bins: int, handle=None):
    """**一个 kind 的所有列，一趟扫完**：逐列交出 `(列名, 分布|None)`。

    逐列各扫一遍是 `O(行 × 列)` 次取值（真库 210k 行 × 64 列 = 1500 万次 `row.get`），
    而每一行手上本来就有它自己的那些键。这里对每一行只走一遍 `row.items()`，攒出
    **同一批** `seen` 表（`_column_histogram` 的中间量），再各自按同一套规则成型：
    产出与逐列扫**逐格相同**，少掉的是把同一批行重复解析/重复取值。

    `seen.get(column)` 为 `None` ⇒ 这一行没有这列（行段允许部分行）；`None` 值照旧不计。

    一个提前收手：非数值列的不同取值一旦超过 `COLUMN_VALUE_LIMIT`，这一列的结论就已经
    是 `None` 了（见 `_histogram_from_counts` 的第二条"返回 None"），再往表里塞几十万个
    长字符串只花时间不改结论——判定的那一刻就把这张表置 `None`（后面每一行都会跳过它）。

    ## 列存支路（`handle` 给了就走它）

    `handle` 是一份对得上当前提交点的列式快照（`_usable_column_file` 已经核对过列集合）。
    这时**根本不需要 `rows`**：每一列的 `{值: 条数}` 直接由 `_columnar_histograms` 用
    `np.unique` / `Counter` 数出来，成型仍走 `_histogram_from_counts`——两条路的分档、
    桶边界、`n_distinct`、`integral` 因此逐格相同，省掉的是"把 158 MB 行段解成 21 万个
    dict"与"在 Python 里过 710 万个值"这两笔。`rows is None` 也一样能跑：**这个 kind 的
    行段一个字节都不读**。
    """
    if handle is not None:
        yield from _columnar_histograms(kind, columns, handle, bins=bins)
        return
    if rows is None:
        # 只在"调用方以为列存能用、结果它半路不可用"时才走到这里（见
        # `_kind_histogram_result`）：那时没有行段可扫，只能把这件事说清楚，
        # 别悄悄交出 0 个值（那会变成"这一列没有统计"，一个假的结论）。
        raise ValueError("没有 handle 就必须把行段给进来：否则这个 kind 一列都采不到")
    seen: dict = {str(column): {} for column in columns}
    # 这一趟要过 700 万个值（真库 210k 行 × 34 列），`seen.get` 每值一次就是 700 万次
    # 属性查找；提到循环外绑定。语义一个字没动（命中/未命中/`None` 的判定顺序不变）。
    get_seen = seen.get
    for row in rows:
        for column, value in row.items():
            target = get_seen(column)
            if target is None or value is None:
                continue
            target[value] = target.get(value, 0) + 1
            if len(target) == COLUMN_VALUE_LIMIT + 1 and not all(
                    isinstance(item, (int, float)) and not isinstance(item, bool)
                    for item in target):
                seen[column] = None        # 结论已定：这一列没有分布（非数值 + 取值过多）
    for column in seen:
        target = seen[column]
        if target is None:
            yield column, None
        else:
            yield column, _histogram_from_counts(kind, column, target, bins=bins)


def _column_histogram(kind: str, column: str, rows, *,
                      bins: int) -> ColumnHistogram | None:
    """扫一遍这些行，给这一列建一张分布；**采不出来就返回 `None`**。

    两条"返回 `None`"的路，两条都是**明说**、不是静默降级（调用方看到的是
    "这一列没有统计"，估计时会念出来）：

    * 这一列在这些行里一个值都没有（全缺列、或者全是 `None`）——**零个样本不是分布**，
      拿它去估 `= 0` 会得到"一条都不命中"，而那是从"没看到"推出来的结论；
    * 非数值列的不同取值超过 `COLUMN_VALUE_LIMIT`：整列记下来会撑爆这份每次重建的
      内存快照，而**截断过的**取值计数会让没记下来的那个值估成"一条都不命中"。

    三条形态规则：

    * 取值全是数（`bool` 不算数）且不同取值 ≤ `bins` → **精确取值计数**
      （桶能装下就没必要近似）；
    * 取值全是数且不同取值 > `bins` → **等宽直方图**（`integral` 记下"能不能用后继"）；
    * 其余（文本、混类型）→ **精确取值计数**（类型混杂时范围比较比不了，
      由 `ColumnHistogram.fraction` 返回 `None`，也就是"未知"）。
    """
    seen: dict = {}
    for row in rows:
        value = row.get(column)
        if value is None:
            continue
        seen[value] = seen.get(value, 0) + 1
    return _histogram_from_counts(kind, column, seen, bins=bins)


def _histogram_from_counts(kind: str, column: str, seen: dict, *,
                           bins: int) -> ColumnHistogram | None:
    """`{值: 条数}` → 一张分布（上面那三条形态规则**只在这里**判一次）。

    取数那一半（怎么攒出 `seen`）与成型那一半分开：`collect_relational` 一次扫完
    所有列，攒的是同一个 `seen` 形状，于是两条路共用这一处判据——形态规则分成两份
    实现，迟早在"哪种列给桶、哪种列给取值表"上分叉。
    """
    n_rows = sum(seen.values())
    if n_rows == 0:
        return None
    numeric = all(isinstance(value, (int, float)) and not isinstance(value, bool)
                  for value in seen)
    if not numeric and len(seen) > COLUMN_VALUE_LIMIT:
        return None
    if not numeric or len(seen) <= bins:
        return ColumnHistogram(kind=kind, column=column, n_rows=n_rows,
                               n_distinct=len(seen), values=dict(seen))
    edges, counts = _weighted_histogram(seen.items(), bins=bins)
    return ColumnHistogram(kind=kind, column=column, n_rows=n_rows, n_distinct=0,
                           integral=all(isinstance(value, int) and not isinstance(value, bool)
                                        for value in seen),
                           edges=edges, counts=counts)


def to_json(stats: Statistics) -> dict:
    """序列化成 `stats.json` 的内容（键名是**盘上格式**，改名等于升 format_version）。

    **列统计不落盘**：`stats.columns` 非空时这里**当场报错**，而不是静默丢掉它。
    理由有两条，第二条更要紧：

    * `stats.json` 的 v1 格式里没有列统计这一段，往格式里加字段就是改格式
      （要升 `STATS_FORMAT_VERSION`，并给 `from_json` 添一条解析与校验）；
    * 静默丢掉的后果很具体：`write()` 之后再 `read()`，估计器会退回"这一列没有统计"
      ——一个**看不出**的降级，而它长得与"这一列真的没采到"一模一样。

    关系侧的列统计由 `collect_relational` / `MultiModelStore.column_statistics()`
    **现场采**：它随数据变，本来就该跟查询一起算，不该是一份要判"新鲜不新鲜"的落盘文件。
    """
    if stats.columns:
        raise ValueError(
            f"这份统计带着 {len(stats.columns)} 列列统计，而 {STATS_NAME} 的 v1 格式"
            f"（format_version={STATS_FORMAT_VERSION}）装不下它——列统计不落盘，"
            f"由 `collect_relational` 现场采。要落盘就得升格式版本，"
            f"绝不能让它在写盘这一层被静默丢掉")
    return {
        "format_version": STATS_FORMAT_VERSION,
        "analyzed_at": stats.analyzed_at,
        "seconds": stats.seconds,
        "n_docs": stats.n_docs,
        "n_live": stats.n_live,
        "n_deleted": stats.n_deleted,
        "sources": dict(stats.sources),
        "time": {"edges": list(stats.time_edges), "counts": list(stats.time_counts)},
    }


def from_json(payload) -> Statistics:
    """把 `stats.json` 的内容还原成 `Statistics`；结构不对**当场报错**。

    为什么不"尽力而为"地缺省补 0：一份读不懂的统计信息会让规划器拿着一张假直方图去估
    选择率，而它的表现是"计划选得莫名其妙"——错误离原因太远。宁可报错，让调用方把它当
    "没有统计信息"处理（`SentiDB.statistics()` 正是这么做的，并把原因带在提示里）。
    """
    if not isinstance(payload, dict):
        raise ValueError(f"{STATS_NAME} 的内容必须是一个对象，收到 {type(payload).__name__}")
    version = payload.get("format_version")
    if version != STATS_FORMAT_VERSION:
        raise ValueError(
            f"{STATS_NAME} 的 format_version 是 {version!r}，本版本只认 {STATS_FORMAT_VERSION}")
    block = payload.get("time")
    if not isinstance(block, dict):
        raise ValueError(f"{STATS_NAME} 缺少 time 段（或它不是对象），收到 {block!r}")
    sources = payload.get("sources")
    if not isinstance(sources, dict):
        raise ValueError(f"{STATS_NAME} 缺少 sources 段（或它不是对象），收到 {sources!r}")
    return Statistics(
        n_docs=_as_int(payload.get("n_docs"), "n_docs"),
        n_live=_as_int(payload.get("n_live"), "n_live"),
        n_deleted=_as_int(payload.get("n_deleted"), "n_deleted"),
        sources={str(key): _as_int(value, f"sources[{key}]") for key, value in sources.items()},
        time_edges=tuple(float(edge) for edge in (block.get("edges") or ())),
        time_counts=tuple(_as_int(count, "time.counts") for count in (block.get("counts") or ())),
        analyzed_at=str(payload.get("analyzed_at") or ""),
        seconds=float(payload.get("seconds") or 0.0),
    )


def write(data_dir, stats: Statistics) -> Path:
    """把统计信息写进库目录，返回写入的路径（**原子替换**：临时文件 + `os.replace`）。

    为什么不是直接覆盖：`ANALYZE` 可能被 Ctrl-C 打断，而半截 JSON 会让**下一次**打开库
    拿到一份读不懂的统计。临时文件与目标文件同目录，`os.replace` 在同一个卷上是原子的。
    """
    path = Path(data_dir) / STATS_NAME
    tmp = path.with_name(STATS_NAME + ".tmp")
    tmp.write_text(json.dumps(to_json(stats), ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)
    return path


def read(data_dir) -> Statistics:
    """读 `stats.json`；缺失 → FileNotFoundError，内容不对 → ValueError（两者要分得开）。"""
    path = Path(data_dir) / STATS_NAME
    if not path.is_file():
        raise FileNotFoundError(f"这个库还没有统计信息（缺少 {STATS_NAME}）：{path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{STATS_NAME} 不是合法的 JSON：{exc}") from exc
    return from_json(payload)


# ---- 谓词选择率估计 ----
#
# 只有一处是**精确**的：来源等值（来源计数的定义就是它）与"取值计数那条路"上的比较
# （整列的分布都在手里）。其余都是标准近似：时间靠直方图摊分、doc_id 靠均匀假设、
# and/or 靠独立性假设。它们都可能错（例如"来源与时间高度相关"时，
# `source = 'weibo' and timestamp < X` 的真实选择率会明显偏离乘积），代价模型只拿它做
# **量级比较**，不拿它当结论——`EXPLAIN` 会把估计值连同"它是怎么来的"一起打印出来，
# 让"选错计划"至少是可解释、可核对的。
#
# ## 三档的诚实边界不同，**不许混**（这是本 Task 的全部要害）
#
# | 情形 | 估成什么 | 谁在说这句话 |
# |---|---|---|
# | **有这一列的统计** | 按分布估（近似，但读的是这一列的数据） | "我查过了" |
# | **这一列没有统计 / 这一问答不了** | `UNKNOWN_*_SELECTIVITY`，**并把这件事念出来** | "我不知道" |
# | **节点类型认不出来**（不是谓词语言那五种） | `1.0`（上界口径） | "我没法分析这个对象" |
#
# 第二档与第三档看着都是"给个常数"，语义却是反的：第三档是**安全**的一端
# （"不知道就别过滤"，与 `join._every_row` / `selectivity=None` 同一句话，文档化了、
# Task 11 有用例钉着——**不许动**）；第二档原本写的也是 1.0，那才是要改的：
# 它**假装知道**。1.0 作为"没有估计器"的默认是诚实的，作为"查不到这一列"的答案是撒谎。
#
# 第二档与第一档的分界由"查得到查不到一份分布"决定，而**理由要跟着数一起走**：
# 只把 1.0 换成 0.333 而不说是顶替值，等于用一个看不出处的数字骗过判据。


@dataclass(frozen=True)
class UnknownField:
    """一个"没有统计可用"的字段，以及**为什么**。两样一起记，免得各说各的。"""

    field: str
    reason: str

    def __str__(self) -> str:
        return f"{self.field}（{self.reason}）"


@dataclass(frozen=True)
class SelectivityEstimate:
    """`estimate_selectivity` 的**带说明**版本：比例 + 哪些字段没有统计可用。

    `estimate_selectivity` 就是它的 `fraction`——两个入口共用一处算术，所以
    "报出来的数"与"进代价模型的数"不可能各算各的（两份真值迟早不一致，
    而不一致的时候什么都不会报错）。
    """

    fraction: float
    unknown: tuple = ()

    @property
    def note(self) -> str:
        """这些字段该怎么念给人听（**没有未知时是空串**，不是一句套话）。

        措辞刻意**不**统说成"没有统计"：未知有两条来路（这一列没有统计 / 这一列的分布
        答不了这一问），两条的理由各自记在 `unknown` 里——把它们说成一句话，
        就把"我没数据"与"我答不了"混成了一件（那正是这一档要修的病的另一种形态）。
        """
        if not self.unknown:
            return ""
        return ("这些字段这次估不了，按「未知列」的默认比例顶替（**不是**「全部命中」）："
                + "；".join(str(item) for item in self.unknown))


@dataclass(frozen=True)
class _Leaf:
    """一次比较（或一个节点）的估计：比例 + 这一路上"没有统计"的字段。"""

    fraction: float
    unknown: tuple = ()


def _unknown(field, reason: str, *, equality: bool = False) -> _Leaf:
    """"我不知道"那一支：**给一个文档化过的顶替值，并把理由带上**。

    顶替值与理由是**同时**产生的——分开写的话，"报了个数"与"说了它不知道"就会
    各自漂移，而那正是这一档要修的病。
    """
    fraction = UNKNOWN_EQUALITY_SELECTIVITY if equality else UNKNOWN_RANGE_SELECTIVITY
    return _Leaf(fraction, (UnknownField(str(field), reason),))


def _merge(leaves) -> tuple:
    """把若干支的未知字段**按字段名去重**（同一列在三支里各念一遍没有意义）。"""
    out: list = []
    seen: set = set()
    for leaf in leaves:
        for item in leaf.unknown:
            if item.field not in seen:
                seen.add(item.field)
                out.append(item)
    return tuple(out)


def explain_selectivity(predicate, stats: Statistics) -> SelectivityEstimate:
    """估计 + **这次估计用了什么**（哪些字段没有统计可用）。

    `estimate_selectivity` 就是它的 `fraction`。
    """
    if stats.n_live <= 0:
        return SelectivityEstimate(0.0)
    raw = _selectivity(predicate, stats)
    return SelectivityEstimate(_clamp01_floor(raw.fraction, stats), raw.unknown)


def estimate_selectivity(predicate, stats: Statistics) -> float:
    """估计谓词命中存活文档的比例 ∈ [0, 1]（空库为 0）。

    返回值有下界 `1/n_live`（除空库）：0 会让"谓词一条都不命中"与"统计说它不命中"
    混成一件事，还会在代价模型里引出 0/0。**下界不是"至少一条"的承诺**，而是
    "这个估计的分辨率到此为止"——多一条少一条本来就在噪声里。

    **契约与从前逐字相同**（一个 `[0,1]` 的数），变的是"认不出的字段"那一档：
    从前它对任何认不出的字段 `return 1.0`（= 全部命中，**假装知道**），现在它给
    `UNKNOWN_*_SELECTIVITY` 的顶替值，并把"这一列没有统计"这件事放在
    `explain_selectivity(...).note` 里。要看那句话就调 `explain_selectivity`。
    """
    return explain_selectivity(predicate, stats).fraction


def _clamp01_floor(raw: float, stats: Statistics) -> float:
    return min(1.0, max(1.0 / stats.n_live, raw))


def _selectivity(node, stats: Statistics) -> _Leaf:
    """按节点类型分派。

    **认不出来的节点类型返回 1.0**（上界口径，与 `join._every_row` 同一句话）——
    它与"这一列没有统计"是两件事，见本节开头那张表。
    """
    if isinstance(node, And):
        leaves = [_selectivity(part, stats) for part in node.parts]
        value = 1.0
        for leaf in leaves:
            value *= leaf.fraction
        return _Leaf(value, _merge(leaves))
    if isinstance(node, Or):
        leaves = [_selectivity(part, stats) for part in node.parts]
        missing = 1.0
        for leaf in leaves:
            missing *= (1.0 - leaf.fraction)
        return _Leaf(1.0 - missing, _merge(leaves))
    if isinstance(node, Not):
        leaf = _selectivity(node.child, stats)
        return _Leaf(1.0 - leaf.fraction, leaf.unknown)
    if isinstance(node, InSet):
        leaves = [_equality(node.field, value, stats) for value in node.values]
        hits = min(1.0, sum(leaf.fraction for leaf in leaves))
        return _Leaf(1.0 - hits if node.negated else hits, _merge(leaves))
    if isinstance(node, Compare):
        if node.op in ("=", "=="):
            return _equality(node.field, node.value, stats)
        if node.op in ("!=", "<>"):
            leaf = _equality(node.field, node.value, stats)
            return _Leaf(1.0 - leaf.fraction, leaf.unknown)
        return _range(node.field, node.op, node.value, stats)
    return _Leaf(1.0)


def _equality(field: str, value, stats: Statistics) -> _Leaf:
    """等值比较的命中比例：**列统计精确**（取值计数那条路）或按桶内均匀估；
    内置裸名里来源精确、doc_id 按均匀分布、时间戳按"每个时刻一条"估。"""
    column = stats.column_of(field)
    if column is not None:
        got = column.fraction("=", value)
        if got is None:
            return _unknown(field, _CANNOT_ANSWER, equality=True)
        return _Leaf(got)
    if field == "source":
        return _Leaf(stats.source_count(str(value)) / stats.n_live)
    if field == "doc_id":
        return _Leaf(1.0 / stats.n_docs if stats.n_docs else 0.0)
    if field in ("timestamp", "ts"):
        # 库里的时间戳几乎不会重复，等值比较的期望命中数就是一条左右
        return _Leaf(1.0 / stats.n_live)
    return _unknown(field, _NO_COLUMN_STATS, equality=True)


def _range(field: str, op: str, value, stats: Statistics) -> _Leaf:
    """区间比较的命中比例。

    **列统计优先**：有这一列的分布就按它估（数值列分桶摊分、取值少的列精确计数）。
    没有才落到内置裸名那两条老分支：

    * 时间走库级直方图，且 `<` 与 `<=` **不做区分**（直方图给不出单点的质量，而真实
      数据里时间戳重复的情况几乎不存在——这是直方图统计的固有精度，不是漏实现）；
    * doc_id 走"行号在 `[0, n_docs)` 上近似均匀"（段是定长紧密数组，这是格式的直接结论），
      四条比较运算各归各位。

    两个口径不同是**算出来的差别**：时间戳是浮点、`doc_id` 是整数，而整数列上
    `<= 100` 恰好是 `< 101`（按列统计那条路照这个来）。

    最后那一行**不再是 `return 1.0`**：认不出的字段给顶替值并说明，见本节开头那张表。
    """
    column = stats.column_of(field)
    if column is not None:
        got = column.fraction(op, value)
        if got is None:
            return _unknown(field, _CANNOT_ANSWER)
        return _Leaf(got)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _unknown(field, _CANNOT_ANSWER)
    if field in ("timestamp", "ts"):
        if op in ("<", "<="):
            return _Leaf(stats.time_fraction(-math.inf, number))
        if op in (">", ">="):
            return _Leaf(1.0 - stats.time_fraction(-math.inf, number))
        return _unknown(field, _CANNOT_ANSWER)
    if field == "doc_id":
        total = float(stats.n_docs)
        if total <= 0.0:
            return _Leaf(0.0)
        if op == "<":
            return _Leaf(_clamp01(number / total))
        if op == "<=":
            return _Leaf(_clamp01((number + 1.0) / total))
        if op == ">":
            return _Leaf(_clamp01((total - number - 1.0) / total))
        if op == ">=":
            return _Leaf(_clamp01((total - number) / total))
        return _unknown(field, _CANNOT_ANSWER)
    return _unknown(field, _NO_COLUMN_STATS)


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


def _split_column(field) -> tuple[str, str] | None:
    """`answer.voteup_count` → `("answer", "voteup_count")`；**裸名或形状不对返回 `None`**。

    这是"`表.列`"与"裸名"两个命名空间之间的桥，**本模块里只有这一处**。

    为什么在这里再写一遍（`relational/executor._split_field` 与 `translate._split`
    已经各有一份）：`optimizer` 这一包刻意不认识 `relational`（见 `optimizer/__init__`
    的依赖方向），而估计就发生在这一层。形状规则与它们**逐字相同**，
    而且由用例对拍钉着（`tests/test_stats_to_planner.py` 里那条对拍）——
    不是靠"我记得它们一样"。
    """
    if not isinstance(field, str):
        return None
    if field.count(".") != 1 or field.startswith(".") or field.endswith("."):
        return None
    table, column = field.split(".", 1)
    return table, column


def with_column_histogram(stats: Statistics, kind: str, column: str, *,
                          edges, counts, integral: bool | None = None) -> Statistics:
    """这份统计的**副本**，但把 `(kind, 列)` 那张分布换成给的那张直方图。

    为什么是函数、而不是"把 store 的缓存换掉"：采集在这一层（`collect` /
    `collect_relational`），而 `MultiModelStore` 是存储对象、不持有统计快照
    （`column_statistics()` 每次重采）。一个"换缓存"的 API 会引出"缓存什么时候失效"
    这第二条规则，而它对"估得对不对"这件事没有任何贡献。计划原文样例里的
    `store.replace_column_histogram_for_test(...)` 是同一件事的另一种写法（见计划 G117）。

    `integral` 不传就按"桶端点全是整数"推——那正是整数列采出来的样子，
    对一张手写的分布这是可以读出来的，不是猜的。`n_rows` 就是 `sum(counts)`
    （手写的分布里"分母"只能是它自己说的那个数）。
    """
    edges = tuple(float(edge) for edge in edges)
    counts = tuple(int(count) for count in counts)
    if integral is None:
        integral = all(edge.is_integer() for edge in edges)
    histogram = ColumnHistogram(kind=str(kind), column=str(column), n_rows=sum(counts),
                                n_distinct=0, integral=bool(integral),
                                edges=edges, counts=counts)
    columns = dict(stats.columns)
    columns[(str(kind), str(column))] = histogram
    return replace(stats, columns=columns)


@dataclass(frozen=True)
class StatsView:
    """"现在能用哪份统计、为什么"——三种状态，语义互不重叠：

    * `fresh`：盘上那份统计的三个计数与**当前**存储完全一致，可以用；
    * `stale`：盘上有，但数据变过了（计数对不上）。**不拿它估选择率**——过期的直方图会让
      估计错，而错的表现是"计划选得莫名其妙"，没有任何东西会报错，查起来最贵；
    * `missing`：盘上没有（从没 ANALYZE 过），或者文件读不懂（`from_json` 报错时按 missing
      处理，但**把原因带上**：静默把它当成"没收集过"，用户就不知道该修文件还是该跑 ANALYZE）。

    `note` 是一句可以直接打印给人看的中文，`cli info` / `cli explain` / `EXPLAIN` 共用它。
    """

    stats: Statistics | None
    state: str
    note: str

    @classmethod
    def of(cls, stats: Statistics | None, *, n_docs: int, n_live: int, n_deleted: int,
           unreadable: str | None = None) -> "StatsView":
        if stats is None:
            reason = "从没跑过 ANALYZE" if unreadable is None else f"{STATS_NAME} 读不懂（{unreadable}）"
            return cls(None, "missing",
                       f"未收集（{reason}）：谓词选择率按 1.0（不过滤）估计，"
                       f"计划等价于默认值；跑一次 `analyze` 就好了")
        if (stats.n_docs, stats.n_live, stats.n_deleted) != (n_docs, n_live, n_deleted):
            return cls(None, "stale",
                       f"已过期（收集于 文档 {stats.n_docs} 存活 {stats.n_live} "
                       f"墓碑 {stats.n_deleted}；现在是 文档 {n_docs} 存活 {n_live} "
                       f"墓碑 {n_deleted}）：按 1.0（不过滤）估计；"
                       f"重跑一次 `analyze` 就好了")
        return cls(stats, "fresh",
                   f"已收集（{stats.analyzed_at}，存活 {stats.n_live} 条，"
                   f"{stats.bins} 桶时间直方图）")
