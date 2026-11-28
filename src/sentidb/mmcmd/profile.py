"""`mm-profile`：数据画像 / **可问性体检**（研究面 05，D-93）。spec:
`docs/superpowers/specs/research/05-explore.md`，计划：
`docs/superpowers/plans/research/05-explore.md`。

## 它要解决的那件事：**缺席没有名字**

现状的九个读口（`mm-info` / `mm-stats`）已经能说"这个库有多大""结构对不对得上"，
但一个数**没有**的时候，界面上看起来和"这件事不存在"一样：64 个声明列里有 20 个从
`mm-stats` 的表里消失，而消失的原因有三种——**全 NULL**（8 列）/ **不同值过多**（3 列）/
**这一类 0 行**（9 列）——三种原因被渲染成同一句「还没有行」，其中对前 11 列是
**假话**。本命令给缺席**命名**，并把"这个库能回答什么、不能回答什么"算出来。
（`mm-stats` 的 `n_rows` 是有值行数：`user.follower_count` 打 1100 而活行 1139，
那 39 行的缺口它一个字都不说。）

## 四段输出，一段都不许空

| 段 | 回答 | 读数从哪来 |
|---|---|---|
| **覆盖** `columns` | 每一列有多少值、缺多少、几种取值、长什么样 | 每 kind 一份列存快照（`columnar_cache`）/ 一次 `all_rows()`（与 `collect_relational` 同一份取数） |
| **时间** `temporality` / `observation` | 内容时间到哪、观测窗到哪、二者差多少 | `committed_at` + 排序后的 `created_at` / `updated_at` |
| **可问性** `answerability` | 十二种典型问法，这条数据能答哪一种 | **纯函数**：入参就是上面那几段读数 |
| **缺口** `gaps` | 每一处"缺"点名、给读数、说清它会让哪个结论变假 | **纯函数**：十条码的判据只有 `gaps()` 一处 |

`--json` 与默认形态是**同一份读数**（`json.loads(stdout)` 必须整体成功）。

## 模块结构（与计划的对应）

计划把这件东西分成 `src/sentidb/profile.py`（采集器，纯函数）+ `mmcmd/profile.py`（门面）；
本轮的文件边界只允许后者，所以两半都在本文件里，名字与计划对齐：

* `readings(store)` = **采集器**（一次算齐五段；`_private` 里是判据用的派生量，
  **不进 JSON**——它只是 `answerability()` / `gaps()` 的入参）；
* `answerability(readings)` / `gaps(readings)` = 两个**纯函数**（`store` 已经不在场了）；
* `payload(store)` = 门面用的那一份（也是 `--json` 的形状）。

## 缺席三态的名字（这是本命令的正面回答）

```
all_null        这一列在这类实体上一行都没值（n_live > 0，n_present == 0）
no_rows         这一类实体一行都没有（n_live == 0；它的列全都无从统计）
too_many_values 不同取值超过 COLUMN_VALUE_LIMIT，**但 n_distinct 仍然精确给**
mixed           同一列里既有数字又有字符串：计数与 top_values 照给，**范围类字段不给**
                （不给 min/max 而不是给一个"字符串比大小"的值——这一格最容易被"顺手兜底"）
```

`too_many_values` 也**必须给精确 `n_distinct`**——这正是 `column_statistics` 做不到的
（那条路直接返回 `None`，因为它**允许丢掉**一列）。两种契约相反，所以本命令**不读也不扩**
`column_statistics`：它是查询热路径上的近似（每次查询触发、`COLUMN_VALUE_LIMIT` 主动丢列），
而画像必须是**一格都不许丢**的审计。

## 十二条可问性判据：**算出来的，不是意见**

`ANSWERABILITY` 里的每一行是 `lambda readings: (verdict, evidence)`；`why` **不是手写文案**，
是从 `evidence` 拼出来的（改一个数 `why` 就变）——否则文案与读数会漂，而漂了没人发现。
它是**判据不是承诺**：verdict 随读数变，读数变结论就变。

## 十条缺口码：逐条由读数触发，不是人工登记

`no_rows` / `all_null` / `single_value` / `rare_positive` / `structured_missing` /
`dangling_fk` / `missing_projection` / `heavy_tail` / `identity_mismatch` /
`no_observation_window`。粒度：一条缺口 = 一个 `(code, where)`（`where` 一般是
`kind.column`；`no_rows` 用 `kind`；`missing_projection` 用 `kind/src_id`；
`identity_mismatch` / `no_observation_window` 用库级标签）。本库产出 **24 条 / 10 种码**。

## 与既有六条命令的界线（一句话一条）

* `mm-info`：**身份与规模**（路径 / store_id / head / 每类活行 / 索引数 / 模型 / 维度）——
  画像引用它的数（同一批 API），不重算；
* `mm-stats`：**结构一致性 + 优化器口径的列直方图**——画像是**第二份契约**；
  全量取值仍然只在 `mm-stats --json` 里（画像的 `top_values` 最多 12 条 + `other`）；
* `mm-verify`：**派生结构与事实来源**对不对得上——**它答不了本命令的任何一条**。
  「0 处缺口」不等于数据干净：8 列 100% 空、1 条外键悬空、1 条实体没有向量、
  一个二值列只有 2 个正例——没有一件是 verify 的领域（本命令在输出里明写这句，
  且**从不冒充** verify 的结论）；
* `mm-relational` / `mm-query`：**取数**——画像不取数，只描述数；
* `mm-events` / `mm-timeline`：在向量上**现算**话题与时间线——画像只判断"这件事能不能做"；
* `mm-explain`：解释**一次查询**的真实计划——画像不碰查询路径。

## 只读，但**仍然要求独占锁**

两个句柄，与 `mm-stats` 同一档：先用正常句柄拿**目录锁**（怕读到撕裂的提交点），
再用 `recover="report"` 的只读句柄采集——report 模式的 `_AbsentRowSegment` 让
"读一个从来没有行段的 kind"**不建 0 字节文件**（`mm-info` R3 的老洞）。
跑完之后库目录逐字节不变（`LOCK` 的持有者记录在释放时抹掉）。

**唯一的例外是派生快照命中**：那条路只读 `commit.json`（`os.replace` 原子换，读到的
永远是一个完整提交点），并把里面记的每个投影长度与盘上现在的大小对一遍（对不上 ⇒ 当没有），
然后原样打印缓存的文本，**不打开库、不取锁**。未命中才回到上面那两个句柄；任何对不上的
情况一律重算，绝不拿旧数。

⚠️ 因此"命中时"这条命令**不再受目录锁约束**：它能在一个写者持有锁的时候给出**那个提交点**
的读数（键里有 `head`，所以不会把旧数说成新数）。这是一条**已登记的行为变化**——
`docs/19` §7 记着；不命中时那条"不能并发、退 2"的判定没有任何变化。

⚠️ 因此 `mm-verify` / `mm-stats` 与本命令**不能并发**（库是单进程独占锁，实测 EC-17）。
这条不解决，只如实说：一个进程在写 / 另一条 `mm-*` 开着 ⇒ 退 **2**。

## 列式旁路（第二期）：列聚合不再逐行解 JSON

`columnar_cache.column_file(store, kind)` 给一份**按列**的派生快照（键 = 提交点 + 投影长度 +
代码摘要 + 列清单；放系统临时目录，不在库目录里）。它与 `_scan_kind()` 的行段口径**逐条相同**
（都只看活行、都只看非 None 的值），所以拿到就顶替"解好的行 dict"：取值直接按列取，
`n_present` / `n_empty` / `n_zero` / `kinds` / `counts` / 分位 / 状态仍由原来那几段判定算，
下游一个字不改——**输出逐字节相同是支路的判据，不是它的愿望**。

* 启用条件：句柄非 `None`，且**列集合与 `store.columns_of(kind)` 一致**；另外本文件还退了
  两类列——`float64`（整数会被写成浮点，`--json` 里的 `1` 就变 `1.0`）与 `json`
  （重编码丢键序），见到任何一种就整 kind 走行段（宁慢不失真，见
  `_COLUMNAR_UNSAFE_TYPES` 的注释）。
* 退化：`SENTIDB_NO_COLUMNAR=1`、pytest、盘上文件坏、列集合对不上 ⇒ `column_file()` 返回
  `None` ⇒ 逐行走 `all_rows()` + `_scan_kind()`；那条路一个字节都没改（判据：退化后的
  stdout 与改动前的 HEAD 逐字节相同）。
* 列存文件被删 / 改过期 ⇒ `column_file()` 按键重建（键里的 `head`、投影长度、代码摘要
  任何一格对不上都重建），读数不变。
* 派生读数（`_strata` 的缺失计数、`_follower` 的作者映射）要按行对齐的列：走
  `_aligned_column()`（掩码 0 = `None`），判据仍是原来那几条，只是不再物化行 dict。

## 退出码

| 情况 | 码 |
|---|---|
| 正常（含空库） | 0 |
| `--store` 不存在 / 盘上字节坏 / 版本不认识 / 被占用 | 1 / 4 / 5 / 2（由 `_open_mm_store` 与 `main()` 的异常出口给出） |
| `--kind` 不是这个库的一类 | 3（并列出 `store.kinds()`） |

## 登记：七处**与 spec 的字面**有出入的地方（都是实现者裁定，判据里断的是真读数）

1. **`heavy_tail` 多两条护栏**：spec §3.6 的触发式只写 `max >= 100 × p50`。在真库上
   这个式子会命中 **4 列**（`user.follower_count` 862,998×、`user.answer_count` 237×、
   `article.like_count` 234×、`article.favorite_count` 266×）外加 `article.src_id`
   （主码长度不齐 ⇒ 1.9 亿×，而"主码的大小"不是度量）。spec 的期望是 **2 条**，
   所以补两条由数据算的护栏：**主码不算度量**、且 `max >= 10 × p90`（"极端值真的脱离了
   主体"，而不只是"中位数很小"）。改完之后本库恰好 2 条，且 `answer.voteup_count`（59×）
   两边都不命中——与 A-27 的三个数一致。
2. **`bot_detection` 的候选限定在内容 kind 的二值列**。spec §3.4 的式子"存在二值列，
   正例 ≥ 30"在 `user` 表上会被 `is_vip`（184 个正例）直接命中 ⇒ 结论变 `yes`，
   而 spec 的结论是 `no`（"最大正例 18（`is_paid`）"）。用户表的 `is_vip` / `is_org` /
   `detail_state` / `depth` 是**采集来的属性**，把它们当标注就是把"充了会员""抓得深"
   读成"是机器人"。所以候选限定在内容 kind（`answer.is_collapsed` 2 / `pin.repin_count` 4 /
   `pin.state` mute 2 / `article.is_paid` 18）——最大正例 18 < 30 ⇒ `no`，与 spec 一致。
   `rare_positive` **不**受这条限定（用户属性列一样会进缺口清单，`user.is_org` 24 就是）。
3. **数值列也进 `top_values`**（`n_distinct <= 12` 时）。spec §3.2 的字段表写"数值列 ⇒ 空"，
   而 §3.8 的人读形态又要打 `user.gender` 的 `{1:483, -1:383, 0:273}`——两句话只能选一句。
   选 §3.8：取值表由 `n_distinct` 决定（≤12 ⇒ 给；>12 或长文本 ⇒ 不给）。
   于是 `user.src_id`（1139）与 `answer.body_text`（长文本）仍然是 `null`，
   `user.gender` 有值表，人读形态与 spec §3.8 逐字对得上。
4. **`--app-db` 仍然要登录**：spec §4.1 写"只读它来算 `store_id`，不需要登录"，但
   `cli._require_mm_login` 对所有 `mm-*` 一律先要身份（那是分派层的门，不在本模块）。
   本命令因此和 `mm-info` / `mm-stats` 同一档：**未登录退 3**。要真做到"不需要登录"
   得改 `cli.py` 的豁免清单——不在本文件的改动边界内，已写进完成报告。
5. **`rare_positive` / `bot_detection` 多一道"总行数 ≥ 30"的门**：spec §3.6 的字面只写
   "二值列且 `min(两类计数) < 30`"。在一个只有 2–9 行的 kind 上，`created_at` 也是
   "二值列"（两个时间戳）、`author_id` 也是（一个作者的两种写法）——不加这道门，夹具上
   会报出一串"少数类只有 1 个"的假缺口，而它们与"这份数据做不了分类"毫无关系。
   **两个 30 是同一条底线的两侧**：少数类 ≥ 30 才够做分类，总行数 < 30 连一列标注都算不上。
   真库上所有候选列都远大于 30 行（84 / 178 / 271 / 1139），五个实例一个不动。
6. **`structured_missing` 要求两个分层各 ≥ 30 行**：spec §3.3 的比较式是"同一列在两个
   `detail_state`/`depth` 分组上 `missing_rate` 差 ≥ 50pp"。在一个 3 行的 kind 上，
   任何一列被切成 2/1 两组都能凑出 50pp——那是样本量，不是分层。真库的 39/1100 两侧
   都在 30 行以上，三条实例一个不动（A-24 的分布逐字对得上）。
7. **`structured_missing` 的 `note` 与 `follower_output` 的 `why` 按读数分支（D-97）**：
   同一个"缺失率差 ≥ 50pp"有两种成因——**我们的合并规则**（资料页没有 `follower_count`，
   而落盘是整行替换 ⇒ 列表页曾经给过的值被后一次观测抹成 NULL）与**数据本身的分组差异**。
   所以：缺得更多的是"采集更深"那一组时，`note` 点名 D-97 并请人**重建库对照**；
   别的形状才允许说"缺失与分组强相关"。`verdict` 一条都没动（这份快照上
   `follower_output` 仍然是 `no`，它确实画不成散点），变的只是"该怪谁"。
   常量文案在这里不成立——它在另一种读数下就是假话，而 **A-37 / A-38 是唯一咬得住这件事
   的判据**（05 审查 M5：把结论改反，72 条全绿）。
"""

from __future__ import annotations

import argparse
import bisect
import contextlib
import io
import json
import math
import re
import sys
from collections import Counter
from typing import NamedTuple

from sentidb import appdb, cli, derived_cache, numeric

#: `--json` 的契约版本（形状变了才加一；读数本身变了不加）。
FORMAT_VERSION = 1

#: 不同取值超过它 ⇒ `too_many_values`。**与 `optimizer.stats` 的那个数同值但不共用**：
#: 那条路的契约是"估计用的近似、允许丢列"，本命令的契约是"一格都不许丢"。
#: 共用一个常量会让某一天优化器为了性能把它调小，而画像跟着静默丢列。
COLUMN_VALUE_LIMIT = 1024
#: 取值表最多几条（截断常数进契约，**不做 `--max-values`**：加一个页面必须假装设一下的
#: 旋钮是给 C2 制造假动作）。
TOP_VALUES_LIMIT = 12
#: 字符串列 p90 长度超过它 ⇒ 长文本（判据由数据算，**没有**"哪些是长文本"的手写清单）。
LONG_TEXT_P90 = 64
#: 可问性判据的阈值（全部写死在这一处；页面与命令行不许各带一个）。
MIN_CONTENT_ROWS = 200          # 话题聚类：内容活行下限
MIN_COVERED_DAYS = 60           # 节律：至少这么多天有内容
MIN_AUTHORS = 30                # 节律：至少这么多作者
MIN_OBSERVATION_COMMITS = 3     # 观测序列：至少这么多次提交
MIN_OBSERVATION_SPAN_SECONDS = 86400   # 观测序列：至少跨一天
MIN_BINARY_POSITIVES = 30       # 机器人检测：二值标注的正例下限
MIN_VECTOR_COVERAGE = 0.95      # 语义检索：活向量覆盖率下限
LOCAL_DEGREE_MAX = 100          # 局部邻域：最大出入度上限
INFLUENCE_IN_MAX = 1000         # 影响力：入度上限
MIN_FULLTEXT_P50 = 200          # 全文分析：正文长度 p50 下限
#: 缺口判据的阈值。
RARE_POSITIVE_MIN = 30          # 二值列少数类下限
#: 一张"标签表"至少要这么多行：一列只有 9 行的时候它不是标注，是夹具太小。
#: 两个 30 是**同一条底线**的两侧：少数类 ≥ 30 才够做分类，总行数 < 30 连一行都不是。
MIN_LABEL_ROWS = 30
#: 一次"结构化缺失"的两个分组各自至少这么多行——缺失率差要能叫分层，先得有样本
#: （39/1100 与 3/1026 是两件事；不加这条，任何 3 行的 kind 都会报出一堆"缺失率差"）。
MIN_STRATUM_ROWS = 30
STRUCTURED_MISSING_DELTA = 0.5  # 两个分层上缺失率差（≥ 50 个百分点）
#: 采集深度列（D-97：`detail_state` 与 `depth` 是同一条信息的两份副本，真库上
#: `detail_state="full"` ⇔ `depth=0`）。**"更深"的那一档 = 人更少的那一档**：
#: 一页一页扫列表页会把所有人看见，抓资料页只抓过那几个——所以不写死 `full` / `0`
#: 这两个字面量（另一个库的取值可能不是这两个词，而"谁更少"永远可算）。
DEPTH_COLUMNS: tuple[str, ...] = ("detail_state", "depth")
HEAVY_TAIL_RATIO = 100          # max / p50
HEAVY_TAIL_OVER_P90 = 10        # max / p90（见模块 docstring 第 1 条登记）
#: 明细最多列几条（`missing_keys` 与缺口实例；**总数每次都给**，截断只影响"看到几条明细"）。
MISSING_KEY_LIMIT = 20

#: 主码列名（与 `multimodel.PK_COLUMN` 同一个名字；这里只用来判"是不是度量"）。
PK_COLUMN = "src_id"
#: 时间轴看这两列（**不写死 kind 清单**：哪个 kind 有它们就看哪个）。
TIME_COLUMNS = ("created_at", "updated_at")

#: **声明的外键**（一张固定表，与 `multimodel` / `relational` 的 schema 同源）。
#: 只查这张表里的：`answer.question_id` 之类"看起来像外键"的列不许被顺手当成外键。
FK_DECLARATIONS: tuple[tuple[str, str, str], ...] = (
    ("answer", "author_id", "user"),
    ("answer", "question_id", "question"),
    ("article", "author_id", "user"),
    ("pin", "author_id", "user"),
    ("pin", "source_pin_id", "pin"),
    ("comment", "answer_id", "answer"),
    ("comment", "author_id", "user"),
)

#: 缺口码（**十种**，一条都不许少；`gaps()` 的判据只有一处）。
GAP_CODES: tuple[str, ...] = (
    "no_rows", "all_null", "single_value", "rare_positive", "structured_missing",
    "dangling_fk", "missing_projection", "heavy_tail", "identity_mismatch",
    "no_observation_window",
)

#: 缺席三态 + `mixed` + 正常。页面/判据都按这几个字面量对账。
ABSENCE_STATES: tuple[str, ...] = (
    "ok", "all_null", "no_rows", "too_many_values", "mixed")

#: 32 位 hex（真库里 `user.src_id` / `author_id` 的键形）。
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
#: 短标识符（`url_token` 这一类"人能读的句柄"的形状）。值是**唯一**且全是这种形状，
#: 才算"这个 kind 的另一套键形"——`question.title` 那种自然语言列不算（它带空格/中文）。
_HANDLE = re.compile(r"[0-9A-Za-z._:-]{1,64}\Z")


class Gap(NamedTuple):
    """一条缺口 = 一个 `(code, where)`。`kind` 只用于 `--kind` 过滤，**不进 JSON**。"""

    code: str
    where: str
    reading: object
    note: str
    kind: str | None


# ---------------------------------------------------------------- 小工具


def _nearest_rank(sorted_values: list, q: float):
    """**floor 最近秩**分位数——**委托** `numeric.nearest_rank()`，公式不在这里。

    口径与两条判据（`floor` 下标 ⌊q × (n-1)⌋、不插值、不取平均；空 ⇒ `None`；
    `q ∈ (0, 1]`）只写在 `sentidb/numeric.py` 的 docstring 里。本模块以前自己算
    `q × (n-1) + 0.5` 再取整（`.5` 进位），与 `mm-agg` 的 `floor` 差一个观测值——
    `[1,2,3,4]` 的 p50 在 `mm-profile` 里是 **3**、在 `mm-agg` 里是 **2**。同一个百分位
    在两条命令上是两个数，写报告的人无从判断哪个对，所以改成共用一份实现。

    参数名仍然叫 `sorted_values`：这里的调用点传的都是已排好的列表（`sorted()` 对已排序
    列表是 O(n) 的 Timsort，不会重排一遍）。
    """
    return numeric.nearest_rank(sorted_values, q)


def _is_number(value) -> bool:
    """数值（`bool` 不算：`False` 不是 0，`True` 不是 1）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_positive_time(value) -> bool:
    """能上时间轴的值：正数（0 / 负数 / 字符串都不是时间）。"""
    return _is_number(value) and float(value) > 0


def _num(value) -> str:
    """人读的数字：整数带千分位，小数按量级选位数（**不四舍五入成 0**）。"""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if value.is_integer():
            return f"{int(value):,}"
        if abs(value) >= 1:
            return f"{value:,.1f}"
        return f"{value:.4f}"
    return str(value)


def _span_text(seconds: float) -> str:
    """观测窗跨度的人读形态（秒 → 分 / 小时 / 天）。"""
    if seconds < 60:
        return f"{seconds:.0f} 秒"
    if seconds < 3600:
        return f"{seconds / 60:.1f} 分"
    if seconds < 86400:
        return f"{seconds / 3600:.1f} 小时"
    return f"{seconds / 86400:.1f} 天"


def _date(ts: float) -> str:
    """epoch → `2026-10-03`（**走 `cli._fmt_time` 这唯一一个时间口**，只截掉时刻）。"""
    return cli._fmt_time(float(ts))[:10]


def _day(ts: float) -> str:
    """epoch → 北京时区的自然日（`covered_days` 按这个切；UTC 切会合并/拆开跨日行）。"""
    from datetime import datetime

    return datetime.fromtimestamp(float(ts), cli._SHANGHAI).strftime("%Y-%m-%d")


def _month(ts: float) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(float(ts), cli._SHANGHAI).strftime("%Y-%m")


def _round(value: float | None, digits: int):
    return None if value is None else round(float(value), digits)


def _value_kind(present: list) -> str:
    """这一列的值类型：`number` / `string` / `bool` / `mixed` / `none`。

    契约里只有这五个名字；其他类型（dict / list）归进 `mixed`（范围类字段同样不给），
    不让"不认识的值"造出第六个名字。
    """
    if not present:
        return "none"
    kinds = set()
    for value in present:
        if isinstance(value, bool):
            kinds.add("bool")
        elif isinstance(value, (int, float)):
            kinds.add("number")
        elif isinstance(value, str):
            kinds.add("string")
        else:
            kinds.add("mixed")
    if len(kinds) == 1:
        return kinds.pop()
    return "mixed"


def _value_counts(present: list) -> tuple[dict, int]:
    """精确取值计数（`len(set(present))` 的口径）；不可哈希的值退回它的 JSON 文本。"""
    try:
        counter = Counter(present)
    except TypeError:                       # dict / list 之类的值
        counter = Counter(json.dumps(value, ensure_ascii=False, sort_keys=True)
                          for value in present)
    return counter, len(counter)


def _text_lengths(present: list) -> dict | None:
    """字符串列的长度分布 `{min, p10, p50, p90, max}`（非字符串 ⇒ `None`）。"""
    lengths = sorted(len(value) for value in present if isinstance(value, str))
    if not lengths:
        return None
    return {"min": lengths[0], "p10": _nearest_rank(lengths, 0.1),
            "p50": _nearest_rank(lengths, 0.5), "p90": _nearest_rank(lengths, 0.9),
            "max": lengths[-1]}


def _share(values: list[str], pattern: re.Pattern) -> float:
    """这一批字符串里匹配 `pattern` 的比例（空列表 ⇒ 0.0）。"""
    if not values:
        return 0.0
    return sum(1 for value in values if pattern.match(value)) / len(values)


# ---------------------------------------------------------------- 覆盖段
#
# ## 一趟扫完一个 kind（这一段的取数纪律）
#
# `payload()` 要的读数是**同一批行**的八个侧面：每列的取值表 / 缺失 / 空串 / 零 /
# 类型、时间轴的排序与自然日、分层的缺失率差、外键的取值集合、作者集合、主键集合。
# 逐段各扫一遍是"同一批行被解析八遍"（真库 210k 行 × 64 列 = 1500 万次 `row.get`），
# 而 `--kind answer` 只是**过滤展示**，采集仍是全库口径（见 `payload()`）。
# 所以取数只在这里做一次：`_scan_kind()` 攒 `_ColumnAgg`，下游每一段都读它，
# **读数一个不删**、口径一格不动。


class _ColumnAgg:
    """一列在一次全 kind 扫描里攒下的**全部原料**（下游只读它，不再碰 `rows`）。

    `counts` 是精确取值计数（`Counter(present)`）；`None` 不进来（缺席由
    `n_missing = n_live - n_present` 表达，与 `live_rows()` 同一口径）。`first` 是
    行序里第一个有值的取值——`_strata()` 判"这一列的分层取值是不是字符串"要用的是
    **先遇到的那个**（原来是从 `Counter` 的插入序里取，同一个东西）。
    `fallback` 记着这一列有没有不可哈希的值（`Counter` 退回 JSON 文本那条路）：
    凡是要"把取值当键"的判据都得避开它，否则会读到一份被 JSON 化过的取值。
    """

    __slots__ = ("values", "counts", "n_present", "n_empty", "n_zero", "kinds",
                 "first", "fallback", "_keys", "_cumulative", "_lengths")

    def __init__(self) -> None:
        self.values: list = []
        self.counts: dict = {}
        self.n_present = 0
        self.n_empty = 0
        self.n_zero = 0
        self.kinds: set[str] = set()
        self.first = None
        self.fallback = False
        self._keys: list | None = None
        self._cumulative: list | None = None
        self._lengths: list | None = None

    @property
    def value_kind(self) -> str:
        """`_value_kind()` 的同一套判据，只是用扫描时顺手记下的类型标签算。"""
        if not self.kinds:
            return "none"
        if len(self.kinds) == 1:
            return next(iter(self.kinds))
        return "mixed"

    def keys_ordered(self) -> list:
        """不同取值按值升序（**算一次**：分位数与时间轴共用这一份排序）。

        排的是**键**（真库 21 万个 int，C 层排序 ~20 ms），不是 `items()` 的元组
        （那要动 21 万个元组，慢一个量级）——重复值的信息在 `counts` 里。
        """
        if self._keys is None:
            self._keys = sorted(self.counts)
        return self._keys

    def cumulative(self) -> list:
        """与 `keys_ordered()` 对齐的累计条数（`bisect` 把分位数降到 O(log n)）。"""
        if self._cumulative is None:
            total = 0
            cumulative = []
            for key in self.keys_ordered():
                total += self.counts[key]
                cumulative.append(total)
            self._cumulative = cumulative
        return self._cumulative

    def nearest_rank(self, q: float):
        """`_nearest_rank(展开成列表的同一批值, q)`：下标照旧，只是用累计条数定位。

        下标来自 `numeric.rank_index()`——**唯一那一份公式**；这里的 `bisect` 只回答
        "第 index 个观测值落在哪个键上"，不参与口径。
        """
        keys = self.keys_ordered()
        if not keys:
            return None
        cumulative = self.cumulative()
        index = numeric.rank_index(q, self.n_present)
        return keys[bisect.bisect_right(cumulative, index)]

    def lengths_ordered(self) -> list:
        """`(字串长度, 条数)` 按长度升序——字符串列的 `text_len` 用它。

        长度只有几千种，按长度聚一次比排 21 万个 `(len, count)` 元组便宜得多。
        """
        if self._lengths is None:
            by_length: Counter = Counter()
            for value, count in self.counts.items():
                by_length[len(value)] += count
            self._lengths = sorted(by_length.items())
        return self._lengths


# ---------------------------------------------------------------- 列式旁路
#
# `columnar_cache.column_file()` 给的是一份**按列**的派生快照（键里含提交点、列清单与
# 代码摘要，对不上就重建）。它与 `_scan_kind` 的行段口径有三条逐条相同，所以能直接当输入：
#
#   1. **哪些行**：两边都只看活行——列存建自 `iter_row_payloads()`，与 `all_rows()` 同一条
#      墓碑判定（`columnar_cache` 的模块 docstring 写着这一条）；
#   2. **什么算有值**：列存的掩码 1 = "这一行有这一列且值不是 None"，正好是行段那趟
#      "只看非 None 的值"的判定（"这一行没有这一列"本来就不与"值是 None"分开）；
#   3. **值本身**：int64 / bool / text 原样；json 列逐值 `json.loads`。
#
# 所以支路只做一件事：把 `handle` 变成**同一份 `{列名: _ColumnAgg}`**。怎么算
# `n_present` / `n_empty` / `n_zero` / `kinds` / `counts` / 分位 / 状态，一个字都不重写：
# `_reading_from_agg()` 及其下游原样复用——逐字节相同就来自这里。

#: 列存里会**丢掉原值 Python 类型**的列类型：
#: * `float64`：整数被写成浮点，读回来 `1` 变成 `1.0`——`--json` 会原样印 `min` / `p50` /
#:   `top_values`，`1` 与 `1.0` 就不是同一份字节了；
#: * `json`：重编码会丢键序、也可能把整数读成别的形状。
#: 所以只要一个 kind 里有这两种列，就**整 kind** 退回行段（宁慢不失真；与 `columnar._choose_type`
#: 的"装不下就退 json"同一条纪律）。本机大库 6 个 kind / 64 列**没有**这两种列，退化一次不发生。
_COLUMNAR_UNSAFE_TYPES = ("float64", "json")


class _ColumnarView:
    """`ColumnFile` 的**一次性**包装：同一列在一次采集里只解一遍。

    为什么需要它：`_scan_kind()`、`_strata_missing_columnar()`、`_follower_columnar()`
    都要读同一列，而 `ColumnFile.texts()` 每次调用都会把整列 UTF-8 **逐行解码**一遍
    （真库 `user` 表 126,308 行一次 ~0.1 s；`detail_state` 会被读两处）。这是纯粹的
    重复劳动，不是判据——包一层按列缓存，读数一个字节都不变。

    缓存只在一次 `readings()` 里活（句柄的 mmap 由 `close()` 关）；`texts()` 返回的
    列表不复制、下游也**从不改写** `agg.values`，所以共用同一个 list 是安全的。
    """

    __slots__ = ("_handle", "n_rows", "columns", "_types", "_masks", "_arrays", "_texts")

    def __init__(self, handle) -> None:
        self._handle = handle
        self.n_rows = int(handle.n_rows)
        self.columns = tuple(handle.columns)
        self._types = {str(name): handle.type_of(name) for name in handle.columns}
        self._masks: dict = {}
        self._arrays: dict = {}
        self._texts: dict = {}

    def type_of(self, name: str) -> str:
        return self._types[str(name)]

    def mask(self, name: str):
        key = str(name)
        if key not in self._masks:
            self._masks[key] = self._handle.mask(key)
        return self._masks[key]

    def array(self, name: str):
        key = str(name)
        if key not in self._arrays:
            self._arrays[key] = self._handle.array(key)
        return self._arrays[key]

    def texts(self, name: str) -> list:
        key = str(name)
        if key not in self._texts:
            self._texts[key] = self._handle.texts(key)
        return self._texts[key]

    def close(self) -> None:
        self._texts.clear()
        self._masks.clear()
        self._arrays.clear()
        self._handle.close()


def _columnar_handle(store, kind: str, columns):
    """拿这个 kind 的列存句柄；拿不到 / 列集合对不上 / 有会丢类型的列 ⇒ `None`（走行段）。

    这里只做**选路**，一个读数都不产生：`column_file()` 内部任何异常都已经换成 `None`
    （见 `columnar_cache` 的红线 1），这里再补三条退化条件，任何一条成立就交回行段。
    """
    try:
        from sentidb import columnar_cache

        handle = columnar_cache.column_file(store, kind)
    except Exception:                      # 列存不可用（缺 numpy / 盘上坏 / 键不符）⇒ 行段
        return None
    if handle is None:
        return None
    try:
        if set(handle.columns) != {str(column) for column in columns}:
            handle.close()                 # 列集合不一致：支路的前提不成立（spec 的第二条）
            return None
        if any(handle.type_of(column) in _COLUMNAR_UNSAFE_TYPES
               for column in handle.columns):
            handle.close()
            return None
        return _ColumnarView(handle)
    except Exception:                      # 句柄读到半截就坏 ⇒ 当没有
        handle.close()
        return None


def _aligned_column(handle, column: str) -> list:
    """一列按**行号**对齐的取值（掩码 0 ⇒ `None`）。给"按行取值"的那几个派生读数用。

    与 `_columnar_agg_values()` 的区别只有一个：这里**保留**缺席的槽位（长度 = 行数），
    因为 `_strata()` / `_follower()` 原来就是按行去问 `row.get()` 的。
    """
    if handle.type_of(column) in ("text", "json"):
        return handle.texts(column)        # texts() 已经是按行对齐的 list（掩码 0 = None）
    mask = handle.mask(column).tolist()
    values = handle.array(column).tolist()
    return [value if ok else None for value, ok in zip(values, mask)]


def _columnar_agg_values(handle, column: str) -> list:
    """列存 → 这一列**全部有值的取值**（行序），与行段那趟的 `agg.values` 逐条相同。"""
    if handle.type_of(column) in ("text", "json"):
        return [value for value in handle.texts(column) if value is not None]
    return handle.array(column)[handle.mask(column)].tolist()


def _finish_columnar(agg: _ColumnAgg, handle, column: str) -> None:
    """列存支路的收尾：类型标签 / 空串 / 零 / 取值计数。

    判据与 `_scan_kind()` 行段那趟**逐条相同**，只是类型标签**从列存的类型直接得出**
    （不是逐值 `type()` 猜）：int64 ⇒ `number`、bool ⇒ `bool`、text ⇒ `string`。
    三种映射与行段那套 `type(value) is int / bool / str` 的结果逐条对得上；float64 / json
    列已经被退化条件挡在支路外面，所以这里没有"猜不出来"的分支（也不必 `try/except`
    接住不可哈希的值——json 列是它们唯一的来路）。

    第二步优化（只在"行段 / 列存逐字节相同"量到之后做）：定长列（int64 / bool）的取值
    计数改 `np.unique(..., return_counts=True)`，省掉逐值建 `Counter` 的那一趟
    （真库所有定长列加起来 ~170 万个值）。键的顺序与 `Counter` 不同（numpy 给的是
    升序），但下游**没有一处**读 `counts` 的插入序：`_reading_from_agg()` 排序后取
    top_values、`keys_ordered()` 自己 `sorted()`、`_strata()` 的输出按 `str(level)` 排——
    所以这是一次纯实现替换，读数逐格不变（判据：四条命令 on/off 的 sha256 相同）。
    """
    import numpy as np

    values = agg.values
    agg.n_present = len(values)
    agg.first = values[0] if values else None
    if not values:
        # 全空的列没有取值，`value_kind` 必须是 `none`（行段那趟也走这条：kinds 空）。
        # ⚠️ 列存把全空列存成占位类型 `bool`（`_choose_type([])` 的选择），
        # 所以"类型标签"必须看**有没有值**，不能直接信 `type_of()`。
        agg.counts = {}
        return
    which = handle.type_of(column)
    if which == "int64":
        agg.kinds.add("number")
        # `== 0` 只在**有值的槽位**上数：掩码 0 的槽位在 array 里是 0，不能算进 n_zero。
        present = handle.array(column)[handle.mask(column)]
        agg.n_zero = int(np.count_nonzero(present == 0))
        unique, counts = np.unique(present, return_counts=True)
        agg.counts = dict(zip(unique.tolist(), counts.tolist()))
    elif which == "bool":
        agg.kinds.add("bool")              # bool 不算零（`False` 不是 0，行段同一条）
        present = handle.array(column)[handle.mask(column)]
        unique, counts = np.unique(present, return_counts=True)
        agg.counts = dict(zip(unique.tolist(), counts.tolist()))
    else:                                  # text
        agg.kinds.add("string")
        agg.n_empty = sum(1 for value in values if not value)
        agg.counts = Counter(values)


def _scan_kind(rows, columns, handle=None) -> dict:
    """**一趟**攒出这个 kind 每一列的 `_ColumnAgg`（返回 `{列名: agg}`，声明序）。

    逐行只走一遍 `row.items()`：行段允许部分行，所以"这一行没有这一列"由缺席本身
    表达，不去问 `row.get()`。`n_empty` / `n_zero` / 类型标签 / 取值计数都在这一趟里
    顺手记下——原来是每次各扫一遍 `present`（空串、零、类型、计数、排序、长度）。

    `handle` 给了且列集合对得上 ⇒ 走**列式支路**：每列的取值从列存按列取（不再逐行解 dict），
    其余判定仍由 `_finish_columnar()` 与下游的 `_reading_from_agg()` 复用。`rows` 在支路上
    可以是 `None`——它根本不读。
    """
    aggs = {str(column): _ColumnAgg() for column in columns}
    if handle is not None and set(handle.columns) == set(aggs):
        for column, agg in aggs.items():
            agg.values = _columnar_agg_values(handle, column)
            _finish_columnar(agg, handle, column)
        return aggs
    # 内两层循环要过 710 万个值（真库 210,106 行 × 34 列），所以把每次都要查一遍的
    # **属性/方法**提到循环外：`aggs.get` 与 `agg.values.append` 各少一次属性查找，
    # 实测这一趟 `dict.get` 原本 1.58 s（7,106,719 次）。语义一个字没动。
    get_agg = aggs.get
    for row in rows:
        for column, value in row.items():
            agg = get_agg(column)
            if agg is None or value is None:
                continue
            values = agg.values
            if not values:
                agg.first = value
            values.append(value)
            # `type(...) is` 先走一遍热路径（真库这一趟要过 300 万个值），
            # 认不出来的类型再退回 `isinstance`：两条路给的类型标签**逐条相同**。
            kind = type(value)
            if kind is int or kind is float:
                agg.kinds.add("number")
                if value == 0:
                    agg.n_zero += 1
            elif kind is str:
                agg.kinds.add("string")
                if not value:
                    agg.n_empty += 1
            elif isinstance(value, bool):
                agg.kinds.add("bool")
            elif isinstance(value, (int, float)):
                agg.kinds.add("number")
                if value == 0:
                    agg.n_zero += 1
            elif isinstance(value, str):
                agg.kinds.add("string")
                if not value:
                    agg.n_empty += 1
            else:
                agg.kinds.add("mixed")
    for agg in aggs.values():
        present = agg.values
        agg.n_present = len(present)
        try:
            agg.counts = Counter(present)
        except TypeError:                    # dict / list 之类的值（与 `_value_counts` 同一条退路）
            agg.fallback = True
            agg.counts = Counter(json.dumps(value, ensure_ascii=False, sort_keys=True)
                                 for value in present)
    return aggs


def _ranked_quantile(sorted_values: list, cumulative: list, q: float):
    """`_nearest_rank()` 的**加权**形态：`cumulative` 是每个取值的累计条数。

    与 `_nearest_rank(展开成列表的同一批值, q)` **逐位相同**：下标来自
    `numeric.rank_index(q, N)`（`floor`、不插值，公式只有那一处），只是"第几个"用
    `bisect` 在累计条数上找——21 万个不同取值不必逐个数过去。
    """
    if not sorted_values:
        return None
    total = cumulative[-1]
    index = numeric.rank_index(q, total)
    return sorted_values[bisect.bisect_right(cumulative, index)]


def _weighted_nearest_rank(sorted_pairs: list, q: float):
    """`(值, 条数)` 且按值升序的加权 nearest-rank（分位数口径见 `_ranked_quantile`）。"""
    if not sorted_pairs:
        return None
    values = []
    cumulative = []
    total = 0
    for value, count in sorted_pairs:
        total += count
        values.append(value)
        cumulative.append(total)
    return _ranked_quantile(values, cumulative, q)


def _column_reading(kind: str, column: str, rows: list, n_live: int,
                    long_text_targets: set[tuple[str, str]]) -> dict:
    """一列的读数（spec-05 §3.2 的十四个字段，**一格都不许省**）。

    `n_missing = n_live - n_present`，**不是** `count(None)`：两者在"墓碑行"与
    "部分行"上会分叉，而墓碑行不在 `rows` 里（`all_rows` 已经跳过它们）——口径与
    `live_rows()` 一致。

    `n_empty` 单独数（`value == ""` 且 `isinstance(value, str)`）：**空串不是 NULL**，
    两个数分开给，否则"418 个空值"在这一页上有两个互斥的含义。

    单列入口（一趟扫这一列）；`readings()` 走的是 `_reading_from_agg()`——同一个
    `_ColumnAgg` 形状，同一段判据，所以两条路给的是同一份读数。
    """
    return _reading_from_agg(kind, column, _scan_kind(rows, (column,))[column],
                             n_live, long_text_targets)


def _reading_from_agg(kind: str, column: str, agg: _ColumnAgg, n_live: int,
                      long_text_targets: set[tuple[str, str]]) -> dict:
    """`_ColumnAgg` → 一列的读数（十四个字段；判据只有这一处）。

    取值表 / 缺失 / 空串 / 零 / 类型标签都是 `_scan_kind()` 那一趟记下的；这里只做
    "从取值计数算分位数与长度分布"——重复值用加权 nearest-rank，不展开成列表
    （真库上 `answer.created_at` 21 万个值会走 `_day()` 21 万次，这里按自然日折）。
    """
    present = agg.values
    n_present = agg.n_present
    n_missing = n_live - n_present
    n_empty = agg.n_empty
    n_zero = agg.n_zero
    counts = agg.counts
    n_distinct = len(counts)
    value_kind = agg.value_kind

    stats = {name: None for name in ("min", "p25", "p50", "p75", "p90", "p99", "max")}
    if value_kind == "number":
        # 分位数走同一份"键 + 累计条数"（`keys_ordered()` 与时间轴共用）。
        # `min` **不**拿 `q=0` 去凑：位置只在 `(0, 1]` 上有定义（`p0` 不是一个位置，
        # 见 `numeric.rank_index()`），而"升序第一个观测值"就是最小值本身。
        for name, quantile in (("p25", 0.25), ("p50", 0.5), ("p75", 0.75),
                               ("p90", 0.9), ("p99", 0.99)):
            stats[name] = agg.nearest_rank(quantile)
        keys = agg.keys_ordered()
        stats["min"] = keys[0] if keys else None
        stats["max"] = agg.nearest_rank(1.0)
    if value_kind == "string" and not agg.fallback:
        # 长度分布：按长度聚一次再取分位数 —— 与 `_text_lengths(sorted(长度列表))` 逐位相同。
        by_length = agg.lengths_ordered()
        text_len = {"min": by_length[0][0],
                    "p10": _weighted_nearest_rank(by_length, 0.1),
                    "p50": _weighted_nearest_rank(by_length, 0.5),
                    "p90": _weighted_nearest_rank(by_length, 0.9),
                    "max": by_length[-1][0]}
    elif value_kind == "string":
        text_len = _text_lengths(present)
    else:
        text_len = None
    long_text = bool(text_len is not None and text_len["p90"] > LONG_TEXT_P90) \
        or (kind, column) in long_text_targets

    if n_live == 0:
        state = "no_rows"
    elif n_present == 0:
        state = "all_null"
    elif value_kind == "mixed":
        state = "mixed"
    elif n_distinct > COLUMN_VALUE_LIMIT:
        state = "too_many_values"
    else:
        state = "ok"

    if state in ("no_rows", "all_null") or long_text \
            or n_distinct == 0 or n_distinct > COLUMN_VALUE_LIMIT:
        top_values, other = None, None
    else:
        ordered = sorted(counts.items(), key=lambda item: (-item[1], str(item[0])))
        ordered = ordered[:TOP_VALUES_LIMIT]
        top_values = [[value, count] for value, count in ordered]
        other = n_present - sum(count for _value, count in ordered)

    return {
        "kind": kind,
        "column": column,
        "state": state,
        "n_live": n_live,
        "n_present": n_present,
        "n_missing": n_missing,
        "missing_rate": None if n_live == 0 else round(n_missing / n_live, 4),
        "n_empty": n_empty,
        "n_zero": n_zero,
        "n_distinct": n_distinct,
        "value_kind": value_kind,
        "min": stats["min"], "p25": stats["p25"], "p50": stats["p50"],
        "p75": stats["p75"], "p90": stats["p90"], "p99": stats["p99"],
        "max": stats["max"],
        "zero_share": None if n_present == 0 else round(n_zero / n_present, 4),
        "long_text": long_text,
        "top_values": top_values,
        "other": other,
        "text_len": text_len,
    }


def _column_readings(store, kinds: tuple, live: dict, aggs: dict) -> list[dict]:
    """逐 kind × 列（顺序 = `schema.json` 的声明序，**不是**"有值的那些列"）。"""
    targets = {(str(kind), str(column))
               for kind, column in store.vector_text.items()}
    out: list[dict] = []
    for kind in kinds:
        for column in store.columns_of(kind):
            out.append(_reading_from_agg(kind, str(column), aggs[(kind, str(column))],
                                         live[kind], targets))
    return out


# ---------------------------------------------------------------- 时间段


def _observation(store, head: int) -> dict:
    """观测窗：`commits.log` 里**有入库时间**的那几笔（空洞要看得见）。

    `commits` 是逐号问出来的（`committed_at(seq)`，`None` 就是这一号没写进来），
    **不是 `head`**：`head` 只说"最大提交号"，它数不出空洞（真库上两者恰好相等，
    所以这条判据只在有空洞的夹具上有效——计划里已注明）。
    """
    stamps: list[tuple[int, int]] = []
    for seq in range(1, head + 1):
        at = store.committed_at(seq)
        if at is not None:
            stamps.append((seq, int(at)))
    seen = {seq for seq, _at in stamps}
    missing = [seq for seq in range(1, head + 1) if seq not in seen]
    first = stamps[0][1] if stamps else None
    last = stamps[-1][1] if stamps else None
    return {
        "commits": len(stamps),
        "first": first,
        "last": last,
        "span_seconds": int(last - first) if stamps else 0,
        # 空库（一次都没提交）不叫"连续"：`contiguous` 说的是"1..head 没有空洞"。
        "contiguous": bool(stamps) and not missing,
        "missing_seq": missing,
    }


def _day_counts_numpy(values, weights, offset: float) -> dict[str, int]:
    """`(时刻, 条数)` 升序 → `{自然日: 条数}`（列存支路；与逐值那条**逐日相同**）。

    日界与行段那条同一个式子：`(ts + offset) // 86400`（`offset` 取库自己的时区口，
    不写死 28800）。只有**日界换挡**时才调 `_day()`——真库 21 万个时间戳折成 2,800 多个
    自然日，`strftime` 只算那么多次。
    """
    import numpy as np

    if not len(values):
        return {}
    buckets = np.floor_divide(values + int(offset), 86400)
    unique_buckets, inverse = np.unique(buckets, return_inverse=True)
    counts = np.bincount(inverse, weights=weights).astype(np.int64)
    first = np.searchsorted(buckets, unique_buckets)
    day_counts: dict[str, int] = {}
    for position, index in enumerate(first):
        label = _day(int(values[index]))       # 桶里最小的那个时刻（与行段同一条）
        day_counts[label] = day_counts.get(label, 0) + int(counts[position])
    return day_counts


def _temporality(store, kinds: tuple, observation: dict, aggs: dict,
                 handles: dict) -> list[dict]:
    """每条内容时间轴（只对列名叫 `created_at` / `updated_at` 的列做）。

    `min` / `max` 走**真排序**，不用"扫到的第一行/最后一行"——真库里四个 kind 的行序
    与时间序**都不同**（`answer` 第 1 行是 2025-12、末行是 2019-11，而 min 在 2018-10）。

    非正数（0 / 负数）不上时间轴，单独计进 `invalid`：装载器对"平台没给时间"写的是
    `0`，把 0 当 1970-01-01 印出来是编出来的读数。

    取值不再重扫一遍：`_scan_kind()` 已经把那一列的全部取值按 `{值: 条数}` 攒好了。
    时间戳几乎条条不同，逐个 `_day()` 是 21 万次 `strftime`；排序之后**同一个自然日的
    相邻取值共用一个桶**（日界就是 `(ts + offset) // 86400`），于是只在日界换挡时才算
    一次日期——`covered_days` / `n_months` / `months` 逐格不变。

    列存支路（第二步优化：排序/分位换 numpy）：时间列在列存里是 `int64`，`np.unique`
    一次给出有序键与条数，省掉"Python 里排 21 万个键 + 逐值算日界"的那一趟；
    分位数仍走同一份"键 + 累计条数"（`_ranked_quantile`），判据与行段那条逐位相同。
    """
    from datetime import datetime
    out: list[dict] = []
    # 日界的那个常数偏移：**从库自己的时区口取**（`cli._SHANGHAI`），不写死 28800。
    # 它只用来"猜相邻两个时间戳是不是同一天"；猜错最多让 `_day()` 多算一次，
    # 不会把两天并成一天（那要错满 24 小时）。
    offset = float(datetime.fromtimestamp(0, cli._SHANGHAI).utcoffset().total_seconds())
    for kind in kinds:
        columns = tuple(store.columns_of(kind))
        handle = handles.get(kind)
        for column in TIME_COLUMNS:
            if column not in columns:
                continue
            agg = aggs[(kind, column)]
            present = agg.values
            # 只有"整列都是 int64"才走 numpy：float64 / json 列已经被选路挡在支路外。
            numpy_time = (handle is not None and agg.value_kind == "number"
                          and not agg.fallback
                          and handle.type_of(str(column)) == "int64")
            if numpy_time:
                import numpy as np

                stamps = handle.array(str(column))[handle.mask(str(column))]
                positive = stamps[stamps > 0]
                invalid = int(stamps.size - positive.size)
                unique, counts = np.unique(positive, return_counts=True)
                values = unique.tolist()
                weights = counts.tolist()
                day_counts = _day_counts_numpy(unique, counts, offset)
            else:
                if agg.value_kind == "number" and not agg.fallback:
                    # 全是数：正数按 `int` 归并列（同一秒的浮点尾巴合成一个键），
                    # 分位数与日/月分布都从这份 `{值: 条数}` 算——每条时间戳只碰一次。
                    merged: dict[int, int] = {}
                    invalid = 0
                    for value in agg.keys_ordered():
                        count = agg.counts[value]
                        if _is_positive_time(value):
                            merged[int(value)] = merged.get(int(value), 0) + count
                        else:
                            invalid += count
                    values = sorted(merged)
                    weights = [merged[value] for value in values]
                else:
                    # 混类型（时间列里混进字符串）：退回逐个取值的那条路，判据一个字不改。
                    numeric = [value for value in present if _is_number(value)]
                    values = sorted(int(value) for value in numeric
                                    if _is_positive_time(value))
                    merged = Counter(values)
                    values = sorted(merged)
                    weights = [merged[value] for value in values]
                    invalid = sum(1 for value in present if not _is_positive_time(value))
                day_counts = {}
                bucket = None
                day = None
                for value, count in zip(values, weights):
                    here = int(math.floor((value + offset) / 86400.0))
                    if here != bucket:               # 换日界才算一次日期（同一日共用）
                        bucket = here
                        day = _day(value)
                    day_counts[day] = day_counts.get(day, 0) + count
            cumulative: list = []
            total = 0
            for weight in weights:
                total += weight
                cumulative.append(total)
            span_days = (_round((values[-1] - values[0]) / 86400, 1)
                         if values else None)
            days = sorted(day_counts)
            months: Counter = Counter()
            for day_text, count in day_counts.items():
                months[day_text[:7]] += count     # `_month()` 就是同一个日期的 "%Y-%m"
            top_months = sorted(months.items(), key=lambda item: (-item[1], item[0]))[:6]
            newest_gap = None
            if values and observation["first"] is not None:
                newest_gap = _round(
                    (observation["first"] - values[-1]) / 86400, 1)
            out.append({
                "kind": kind,
                "column": column,
                "min": values[0] if values else None,
                "p25": _ranked_quantile(values, cumulative, 0.25),
                "p50": _ranked_quantile(values, cumulative, 0.5),
                "p75": _ranked_quantile(values, cumulative, 0.75),
                "p90": _ranked_quantile(values, cumulative, 0.9),
                "max": values[-1] if values else None,
                "span_days": span_days,
                "covered_days": len(days),
                "n_months": len(months),
                "months": [[month, count] for month, count in top_months],
                "newest_gap_days": newest_gap,
                # 负值是**时钟错或未来时间**：必须点名，不许 `max(0, …)` 抹成 0。
                "clock_warning": bool(newest_gap is not None and newest_gap < 0),
                "invalid": invalid,
            })
    return out


# ---------------------------------------------------------------- 向量 / 图 / 完整性


def _vectors(store, kinds: tuple, live: dict, aggs: dict) -> dict:
    """向量覆盖率：**按 kind** 算"哪条实体没有活向量"。

    `expected`（可向量化实体）= **盘上 `vector_text` 登记过的 kind** 的活行之和；
    没登记文本列的 kind（真库的 `user`）**不计**——把它算进来会让 1139 个用户
    全都变成"缺向量"，而它们本来就不欠向量。

    `missing_keys` 读的是 `_scan_kind()` 已经攒下的主码取值（**不重扫行**）：
    `all_rows()` 的每一行都带主码（`all_rows` 就是拿它建身份的），所以两份取值
    逐条相同。
    """
    registered = {str(kind): str(column)
                  for kind, column in store.vector_text.items() if kind in kinds}
    live_map = store.vector_live_rows()
    covered_by_kind = Counter(key.kind for key in live_map)
    live_by_kind: dict[str, set[str]] = {}
    for key in live_map:
        live_by_kind.setdefault(key.kind, set()).add(str(key.src_id))
    by_kind: list[dict] = []
    for kind in kinds:
        if kind not in registered:
            continue
        covered = covered_by_kind.get(kind, 0)
        missing = live[kind] - covered
        missing_keys: list[str] = []
        if missing > 0:
            have = live_by_kind.get(kind, set())
            missing_keys = sorted(key for key in (str(value) for value
                                                  in aggs[(kind, PK_COLUMN)].values)
                                  if key not in have)
        by_kind.append({
            "kind": kind,
            "live": live[kind],
            "covered": covered,
            "missing": missing,
            "missing_keys": missing_keys[:MISSING_KEY_LIMIT],
        })
    return {
        "rows": int(store.vector_rows),
        "live": len(live_map),
        "dead": len(store.vector_dead_records()),
        "dim": store.vector_space_dim,
        "model": store.embedding_recorded,
        "expected": sum(live[kind] for kind in registered),
        "by_kind": by_kind,
    }


def _degree_readings(counter: Counter, users: int | None) -> dict:
    """出/入度读数：`max` / `p50` / `p90` / `zero`。

    `p50` / `p90` 在**非零度**上算（真库上它们都是 1）；`zero` 用"用户活行数 − 有边的
    用户数"，**不是** `nodes - len(deg)`：两者的差是"有节点但没边的人"，本库是 0，
    所以本库上用后一种写法**恒真**。
    """
    degrees = sorted(counter.values())
    return {
        "max": degrees[-1] if degrees else 0,
        "p50": _nearest_rank(degrees, 0.5),
        "p90": _nearest_rank(degrees, 0.9),
        "zero": None if users is None else users - len(counter),
    }


def _graph(store, live: dict) -> dict:
    """图读数：主关系（`follow` 优先）+ 出/入度。**一次读完边段**，不查任何内存表。

    出/入度要的是每一条活边的两端，而边段是定长记录（`RECORD` 17 字节）：逐条
    `edge_at()` 是 15 万次 `seek + read` 系统调用（真库实测 2.1 s，其中 1.1 s 花在
    内核里）。这里把整段**一次**读进内存再按记录拆——读到的仍然是同一批字节、
    墓碑仍然逐条跳过，度数与 `live_edge_records()` 逐格相同。读短了（打开之后段被
    外部截短）就退回逐条那条路：它那句"只读到 N 字节"的错误文案一个字都不改。
    """
    from sentidb.storage.graph_segment import RECORD, RECORD_BYTES

    relations = tuple(str(relation) for relation in store.edge_relations())
    counts = {relation: int(store.edge_count(relation)) for relation in relations}
    primary = ("follow" if "follow" in relations
               else (relations[0] if relations else None))
    out_degree: Counter = Counter()
    in_degree: Counter = Counter()
    if primary is not None:
        segment = store._edge_segment(primary, create=False)
        if segment is not None:
            total = int(segment.edge_count)
            raw = segment._read_at(0, total * RECORD_BYTES) if total else b""
            if len(raw) == total * RECORD_BYTES:
                for edge_id in range(total):
                    if segment.is_tombstoned(edge_id):
                        continue                     # 死边不进度数（与 live 那条同一个口径）
                    src, dst, _kind = RECORD.unpack_from(raw, edge_id * RECORD_BYTES)
                    out_degree[src] += 1
                    in_degree[dst] += 1
            else:
                for edge in segment.live_edge_records():
                    out_degree[edge.src] += 1
                    in_degree[edge.dst] += 1
    users = live.get("user")
    return {
        "relation": primary,
        "relations": list(relations),
        "relation_edges": counts,
        "edges": counts.get(primary, 0) if primary is not None else 0,
        "nodes": int(store.node_count()),
        "out": _degree_readings(out_degree, users),
        "in": _degree_readings(in_degree, users),
    }


def _integrity(store, kinds: tuple, aggs: dict) -> list[dict]:
    """引用完整性：只查**声明的外键**，目标集合用**活行**的 `src_id`。

    目标集合**不用** `rows_in` 的行号空间：墓碑必须让目标"不存在"，否则一条指向已删
    实体的外键会被当成合法（"看得见的才能连"与"删掉了就断"是同一件事的两面）。

    每一格**恒在**（`dangling == 0` 的那一格也印）：只报"有问题的"会让"这一格查过且
    干净"与"这一格没查"在输出上完全一样。

    取值不重扫行：主码与外键列都已经在 `_scan_kind()` 的 `_ColumnAgg` 里。
    """
    targets = {kind: {str(value) for value in aggs[(kind, PK_COLUMN)].values}
               for kind in kinds}
    out: list[dict] = []
    for kind, column, target in FK_DECLARATIONS:
        if kind not in kinds or target not in kinds:
            continue
        if column not in store.columns_of(kind):
            continue
        values = [str(value) for value in aggs[(kind, str(column))].values]
        dangling = [value for value in values if value not in targets[target]]
        out.append({
            "kind": kind,
            "column": column,
            "target": target,
            "present": len(values),
            "dangling": len(dangling),
            "examples": sorted(set(dangling))[:MISSING_KEY_LIMIT],
        })
    return out


# ---------------------------------------------------------------- 判据用的派生读数


def _strata_missing_columnar(handle, by: str, levels: dict, holed: list) -> dict:
    """列存版的"每一层里每一列有几个 NULL"（`_strata()` 逐行那一段的等价式）。

    行段那版的判据是 `row.get(column) is None`：列存的掩码 0 就是同一件事（缺席与 None
    合并，见模块顶部"列式旁路"的说明）。分层列的每一行都有值（调用方先用
    `n_present == n_rows` 判过），所以它的按行取值可以直接当层号——两层的计数与逐行
    累加的结果逐格相同。
    """
    import numpy as np

    order = {level: index for index, level in enumerate(levels)}
    n_rows = handle.n_rows
    if handle.type_of(by) == "text":
        # 有一行没有这一列的话 `order[None]` 会当场 KeyError——但调用方已经用
        # `n_present == n_rows` 把那种列挡掉了，这条支路只收"一行不缺"的分层列。
        codes = np.fromiter((order[value] for value in handle.texts(by)),
                            dtype=np.int32, count=n_rows)
    else:                                      # int64 / bool（float64 / json 已被选路挡掉）
        values = handle.array(by)
        codes = np.empty(n_rows, dtype=np.int32)
        for level, index in order.items():
            codes[values == level] = index
    missing_by_level: dict = {level: dict.fromkeys(holed, 0) for level in levels}
    for column in holed:
        missing = ~handle.mask(column)          # 掩码 0 = 这一行没有这一列 / 值是 None
        counts = np.bincount(codes[missing], minlength=len(order))
        for level, index in order.items():
            missing_by_level[level][column] = int(counts[index])
    return missing_by_level


def _strata(store, kinds: tuple, tables: dict, aggs: dict, handles: dict) -> list[dict]:
    """`structured_missing` 的输入：**每一列**在最好的那个二值分层上的缺失率差。

    分层列由数据算：任何一列恰好两个取值、且每一行都有值，就当成一个分层
    （真库里是 `detail_state` / `depth`，两列同一条信息的两份副本 ⇒ 结论相同、
    按 `(code, where)` 去重后只剩三条）。**没有手写"哪些列是分层"的清单**。

    每个 `(kind, column)` 只留**最差**（差值最大）的那一对；同差值时优先**字符串取值**
    的分层（`detail_state=full` 比 `depth=0` 好读，而两条读数都真）。

    "哪一列能当分层"直接问 `_scan_kind()` 的读数（一行不缺 + 恰好两个取值）；算出
    缺失率的那一趟只**按行**走一遍并把"这一行有值的列"累加进所在层，不再对每一列
    把整表重扫一遍（原来是 `行 × 列 × 候选分层数`，现在是 `行 × 有值的列`）。

    列存支路（`tables[kind] is None`）把"按行走一遍"换成按**掩码**数：层号来自分层列的
    按行取值，缺席来自每一列的掩码 0——两条判据与逐行那条逐条相同，只是不再物化行。
    """
    best: dict[tuple[str, str], dict] = {}
    for kind in kinds:
        rows = tables[kind]
        handle = handles.get(kind)
        # 这一 kind 的行数：行段那条是 `len(rows)`，列存支路是 `handle.n_rows`。
        n_rows = len(rows) if rows is not None else (handle.n_rows if handle is not None
                                                      else 0)
        if n_rows == 0:
            continue
        columns = tuple(store.columns_of(kind))
        for by in columns:
            agg_by = aggs[(kind, str(by))]
            if agg_by.fallback or agg_by.n_present != n_rows:
                continue                      # 有人没有这一列 ⇒ 它分不了层
            levels = agg_by.counts
            if len(levels) != 2:
                continue
            if min(levels.values()) < MIN_STRATUM_ROWS:
                continue                      # 分层的两组都要有样本（见常量注释）
            sizes = {level: int(count) for level, count in levels.items()}
            # 只有**有缺失的那些列**才需要在每一层上数缺席：一行不缺的列在两层上都是
            # 0 个缺失（缺失率 0），不必逐行去问它。真库上 `answer` 的大多列一行不缺，
            # 这一句把 `行 × 列` 的内层缩到几列。
            holed = [column for column in columns
                     if column != by and aggs[(kind, str(column))].n_present != n_rows]
            if rows is None:
                missing_by_level = _strata_missing_columnar(handle, str(by), levels, holed)
            else:
                missing_by_level = {level: dict.fromkeys(holed, 0) for level in levels}
                for row in rows:
                    slot = missing_by_level[row.get(by)]
                    for column in holed:
                        if row.get(column) is None:
                            slot[column] += 1
            for column in columns:
                if column == by:
                    continue
                rates, missing_counts = {}, {}
                for level in levels:
                    missing = missing_by_level[level].get(column, 0)
                    rates[level] = missing / sizes[level]
                    missing_counts[level] = missing
                delta = max(rates.values()) - min(rates.values())
                readable = 0 if isinstance(agg_by.first, str) else 1
                key = (kind, column)
                previous = best.get(key)
                if previous is not None:
                    old = (-previous["delta"], previous["_readable"], previous["by"])
                    if (-delta, readable, str(by)) >= old:
                        continue
                best[key] = {
                    "kind": kind,
                    "column": column,
                    "by": str(by),
                    "delta": delta,
                    "_readable": readable,
                    "levels": [{"value": str(level), "n": sizes[level],
                                "missing": missing_counts[level],
                                "rate": round(rates[level], 4)}
                               for level in sorted(levels, key=str)],
                }
    return sorted(best.values(), key=lambda item: (item["kind"], item["column"]))


def _binary_readings(index: dict) -> list[dict]:
    """二值列（`n_distinct == 2`）的少数类计数——`rare_positive` / `bot_detection` 的输入。

    只算**够当一列的**那些（`n_present >= MIN_LABEL_ROWS`）：一个有 9 行的 kind 上，
    `created_at` 也是"二值列"（两个时间戳），而它不是标注——不加这道门，夹具上会报出
    一串"少数类只有 1 个"的假缺口。真库上所有候选列都远大于 30 行，这条门不动读数。
    """
    fk_columns = {(kind, column) for kind, column, _target in FK_DECLARATIONS}
    out: list[dict] = []
    for (kind, column), row in index.items():
        if row["n_distinct"] != 2 or row["n_present"] < MIN_LABEL_ROWS:
            continue
        top = row["top_values"] or []
        if len(top) != 2:                          # 长文本/被截断的列不会走到这里
            continue
        counts = [int(count) for _value, count in top]
        out.append({
            "kind": kind,
            "column": column,
            "total": row["n_present"],
            "minority": min(counts),
            "majority": max(counts),
            "is_primary_key": column == PK_COLUMN,
            "is_foreign_key": (kind, column) in fk_columns,
            "missing": row["n_missing"],
        })
    return out


def _heat(index: dict, content_kinds: list[str], store) -> dict:
    """`cross_type_heat` 的输入：跨内容类型的同名列覆盖矩阵。

    候选列 = **数值列**、不是主码、不是时间列、不是声明外键，且出现在 ≥2 个内容类型上。
    `like_count` 是本库最好的那个（article 178 + pin 271 有值，answer 84 全空）——
    按"覆盖的类型数、再按覆盖的行数"排序，**不按名字**挑。
    """
    fk_columns = {column for _kind, column, _target in FK_DECLARATIONS}
    names: list[str] = []
    for kind in content_kinds:
        for column in store.columns_of(kind):
            if column not in names:
                names.append(str(column))
    candidates: list[dict] = []
    for name in names:
        if name == PK_COLUMN or name in TIME_COLUMNS or name in fk_columns:
            continue
        kinds_with = [kind for kind in content_kinds if (kind, name) in index]
        if len(kinds_with) < 2:
            continue
        if not any(index[(kind, name)]["value_kind"] == "number"
                   for kind in kinds_with):
            continue
        details = [{"kind": kind, "live": index[(kind, name)]["n_live"],
                    "missing": index[(kind, name)]["n_missing"],
                    "n_present": index[(kind, name)]["n_present"]}
                   for kind in kinds_with]
        kinds_ok = [item["kind"] for item in details if item["missing"] == 0]
        present_rows = sum(item["n_present"] for item in details)
        candidates.append({"column": name, "kinds_with": kinds_with,
                           "kinds_ok": kinds_ok, "present_rows": present_rows,
                           "details": details})
    candidates.sort(key=lambda item: (-len(item["kinds_ok"]),
                                      -item["present_rows"], item["column"]))
    return {"content_kinds": list(content_kinds),
            "candidates": candidates,
            "best": candidates[0] if candidates else None}


def _text(index: dict, store, kinds: tuple, live: dict) -> list[dict]:
    """`full_text` 的输入：`vector_text` 指的那一列够不够长、有没有空值。"""
    out: list[dict] = []
    for kind, column in store.vector_text.items():
        kind, column = str(kind), str(column)
        if kind not in kinds:
            continue
        row = index.get((kind, column))
        if row is None:
            continue
        lengths = row["text_len"] or {}
        out.append({"kind": kind, "column": column, "live": live[kind],
                    "missing": row["n_missing"], "empty": row["n_empty"],
                    "p50": lengths.get("p50")})
    return out


def _same_question(store, kinds: tuple, aggs: dict) -> dict | None:
    """`same_question_compare` 的输入：指向 `question` 的声明外键的分组大小。

    分组只读 `_scan_kind()` 攒下的取值（`agg.values` 就是"这一列的非 None 取值"，
    行序与行段那条 `for row in rows if row.get(column) is not None` 逐条相同）——
    列存支路上没有行可读，这条读数也不该因此改口径。
    """
    for kind, column, target in FK_DECLARATIONS:
        if target != "question" or kind not in kinds:
            continue
        if column not in store.columns_of(kind):
            continue
        counter = Counter(str(value) for value
                          in aggs[(kind, str(column))].values)
        return {"kind": kind, "column": column, "groups": len(counter),
                "max_group": max(counter.values()) if counter else 0,
                "rows": sum(counter.values())}
    return None


def _identity(store, kinds: tuple, live: dict, aggs: dict) -> list[dict]:
    """`identity_mismatch` 的输入：同一概念在**两处**用了不同的键形。

    判据（全由数据算）：某个 kind 的主码 **100%** 是 32 位 hex；它还有**另一列**
    满足"值唯一 + 全是短标识符形状 + 没有一个是 32 位 hex"（真库的 `user.url_token`）；
    而有声明外键指向它、外键的值是 32 位 hex。三种形状同时成立 ⇒ 拿句柄过滤会静默
    得到 0 条（"这个作者没写过东西"是假答案）。

    "100% 是 hex"与"全是短标识符"都是 `all()`：判据本来就是**全部**满足，
    第一个不合形的值就能把这一列判掉——真库上 `answer.body_text` 第 1 个值就带空格。

    行数从 `live[kind]` 取（`all_rows()` 交的就是活行，两者同数）；列存支路上
    `tables[kind]` 是 `None`，这条读数照样算得出来。
    """
    out: list[dict] = []
    for kind in kinds:
        n_rows = int(live[kind])
        if n_rows == 0:
            continue
        pk_agg = aggs[(kind, PK_COLUMN)]
        if pk_agg.n_present != n_rows:
            continue                          # 有行没有主码 ⇒ `str(None)` 不合形，判据不成立
        if not all(_HEX32.match(str(value)) for value in pk_agg.values):
            continue
        columns: list[str] = []
        for column in store.columns_of(kind):
            column = str(column)
            if column == PK_COLUMN:
                continue
            agg = aggs[(kind, column)]
            if agg.n_present != n_rows:
                continue                      # 有人没有这一列 ⇒ 它不是"另一套键形"
            if agg.fallback:                  # 不可哈希的值：`set()` 那条路本来会当场报错
                continue
            # `value_kind == "string"` ⇒ 每个值本来就是 str，`str(value)` 是恒等变换；
            # 直接复用 `agg.values` 省掉一次 12 万元素的列表复制（判定逐条相同）。
            strings = (agg.values if agg.value_kind == "string"
                       else [str(value) for value in agg.values])
            if len(set(strings)) != len(strings):
                continue
            if not all(_HANDLE.match(value) for value in strings):
                continue
            if any(_HEX32.match(value) for value in strings):
                continue
            columns.append(column)
        if not columns:
            continue
        fk_columns = [f"{source}.{column}" for source, column, target
                      in FK_DECLARATIONS
                      if target == kind and source in kinds
                      and column in store.columns_of(source)
                      and live.get(source, 0) > 0]
        if not fk_columns:
            continue
        out.append({"kind": kind, "handles": columns, "fk_columns": fk_columns,
                    "handle_rows": n_rows})
    return out


def _deep_group(store, kind: str, n_rows: int, aggs: dict) -> tuple[str, str] | None:
    """采集深度里**更深**的那一档：`(列名, 取值)`；看不出哪一档更深 ⇒ `None`。

    "更深 = 人更少"（`DEPTH_COLUMNS` 的注释）：列表页把所有人都看见，资料页只给抓过的
    那几个。两档一样多时**不下结论**——那要么是库太小，要么这两列不是采集深度。

    只在这一处判"谁更深"：`_follower()` 与 `structured_missing` 的 `note` 都问它，
    免得两处各写一套方向（两句话的方向一旦相反，读者只能任选一句信）。

    逐行那版的 `raw = [row.get(by) for row in rows]` 与 `Counter(raw)` 换成读
    `_ColumnAgg`：`n_present != n_rows` 就是"有人没有这一列"，`agg.counts` 就是同一份
    `Counter`（列与行两条路攒的是同一批非 None 取值）——判据一个字没动。
    """
    if n_rows == 0:
        return None
    columns = tuple(store.columns_of(kind))
    for by in DEPTH_COLUMNS:
        if by not in columns:
            continue
        agg = aggs[(kind, str(by))]
        if agg.fallback or agg.n_present != n_rows:
            continue                      # 有人没有这一列 ⇒ 它分不了层
        levels = agg.counts
        if len(levels) != 2:
            continue
        ordered = sorted(levels.items(), key=lambda pair: (pair[1], str(pair[0])))
        if ordered[0][1] == ordered[1][1]:
            continue                      # 一样多：看不出哪一档是"更深"
        return str(by), str(ordered[0][0])
    return None


def _follower_columnar(store, kinds: tuple, authors: set[str], handle,
                       deep: tuple[str, str] | None) -> dict:
    """`_follower()` 的列存支路：作者 → user 行，全部按**行号对齐的列**查。

    `positions` 的推导与行段那条 `{str(row.get(PK_COLUMN)): row}` 同序：同一个 src_id
    出现多次时后一行覆盖前一行（dict 推导的语义）；`str(None)` 也原样保留。
    `follower_count` 有没有值就是它那一列的掩码，`deep[0]` 的取值同理。
    """
    positions: dict = {}
    for index, value in enumerate(_aligned_column(handle, PK_COLUMN)):
        positions[str(value)] = index
    deep_column = str(deep[0]) if deep is not None else None
    deep_values = _aligned_column(handle, deep_column) if deep_column else []
    follower = (_aligned_column(handle, "follower_count")
                if "follower_count" in store.columns_of("user") else None)
    authors_in_deep = 0
    authors_with = 0
    for author in authors:
        position = positions.get(author)
        if position is None:
            continue                      # 作者不在 user 表：行段那条 `(users.get(...) or {})`
        if deep is not None:
            value = deep_values[position]
            if value is not None and str(value) == deep[1]:
                authors_in_deep += 1
        if follower is not None and follower[position] is not None:
            authors_with += 1
    empty = {"kind": None, "column": None, "authors": len(authors), "with": 0,
             "missing": len(authors), "users": None, "deep": deep,
             "authors_in_deep": authors_in_deep}
    if "user" not in kinds or follower is None:
        return empty
    return {"kind": "user", "column": "follower_count", "authors": len(authors),
            "with": authors_with, "missing": len(authors) - authors_with,
            "users": len(positions), "deep": deep,
            "authors_in_deep": authors_in_deep}


def _follower(store, kinds: tuple, tables: dict, authors: set[str],
              aggs: dict, handles: dict) -> dict:
    """`follower_output` 的输入：有内容的那批作者，`follower_count` 有多少个。

    多记一格"这批作者里有多少个落在采集更深的那一档"：`why` 要据此分开
    "被我们的合并规则（D-97）抹掉的"与"这份数据本来就没有"——两者对研究者的结论相反
    （一个是**去重建库**，一个是**换个问题**）。
    """
    user_handle = handles.get("user") if "user" in kinds else None
    n_users = (user_handle.n_rows if user_handle is not None
               else len(tables.get("user") or []))
    deep = _deep_group(store, "user", n_users, aggs) if "user" in kinds else None
    if user_handle is not None:
        return _follower_columnar(store, kinds, authors, user_handle, deep)
    users = {str(row.get(PK_COLUMN)): row for row in tables.get("user") or []}
    in_deep = 0
    if deep is not None:
        in_deep = sum(1 for author in authors
                      if (users.get(author) or {}).get(deep[0]) is not None
                      and str((users.get(author) or {}).get(deep[0])) == deep[1])
    empty = {"kind": None, "column": None, "authors": len(authors), "with": 0,
             "missing": len(authors), "users": None, "deep": deep,
             "authors_in_deep": in_deep}
    if "user" not in kinds or "follower_count" not in store.columns_of("user"):
        return empty
    present = sum(1 for author in authors
                  if (users.get(author) or {}).get("follower_count") is not None)
    return {"kind": "user", "column": "follower_count", "authors": len(authors),
            "with": present, "missing": len(authors) - present,
            "users": len(users), "deep": deep, "authors_in_deep": in_deep}


def _derived(store, kinds: tuple, live: dict, tables: dict,
             index: dict, aggs: dict, handles: dict) -> dict:
    """判据要用的派生读数（**不进 JSON**：它们只是 `answerability()` / `gaps()` 的入参）。

    `tables[kind]` 在列存支路上是 `None`：这几个派生读数改成读 `_ColumnAgg`（以及
    `handles` 里那几个按行对齐的列），判据一格不动——它们要的从来不是"行 dict"，
    而是"这一格有几个值 / 缺几个"。
    """
    content_kinds = [kind for kind in kinds
                     if live[kind] > 0 and "author_id" in store.columns_of(kind)]
    authors_by_kind = {kind: {str(value) for value
                              in aggs[(kind, "author_id")].values}
                       for kind in content_kinds}
    merged: set[str] = set()
    for values in authors_by_kind.values():
        merged |= values
    return {
        "content_kinds": content_kinds,
        "content_live": sum(live[kind] for kind in content_kinds),
        "authors": {"merged": len(merged),
                    "by_kind": {kind: len(values)
                                for kind, values in authors_by_kind.items()}},
        "strata": _strata(store, kinds, tables, aggs, handles),
        "binary": _binary_readings(index),
        "heat": _heat(index, content_kinds, store),
        "text": _text(index, store, kinds, live),
        "same_question": _same_question(store, kinds, aggs),
        "identity": _identity(store, kinds, live, aggs),
        "follower": _follower(store, kinds, tables, merged, aggs, handles),
    }


# ---------------------------------------------------------------- 收集器


def readings(store) -> dict:
    """一份完整画像读数（**纯读**，不写盘、不建段）。

    `store` 必须是 `recover="report"` 的只读句柄：`all_rows()` 在"从来没有行段"的
    kind 上会懒建 0 字节文件，而 report 模式的 `_AbsentRowSegment` 不会（`mm-info` R3
    的老洞）。每个 kind 问一次列存句柄（`_columnar_handle`）：拿到的那个就是"这个 kind
    的行"，拿不到才 `all_rows()`。

    取数只有两处：列存 / `all_rows()` 把这一 kind 的值交出来，`_scan_kind()` 把每一列的
    取值/缺失/空串/零/类型/取值表**一趟**攒齐；下面五段（覆盖 / 时间 / 向量缺失清单 /
    完整性 / 分层与身份）都从这一份 `_ColumnAgg` 里读，不重扫行——读数的字段与顺序一个没动。

    列存支路只换"值从哪来"，不换"怎么算"：`handle.n_rows` 与 `live_rows()` 都是**活行**
    （列存建自 `iter_row_payloads()`，同一条墓碑判定），`agg.values` 与行段那趟逐条相同，
    于是下游一个字都不用改。句柄在 `finally` 里关——派生读数还要从它的按行对齐列上读数。
    """
    from sentidb import columnar_cache

    kinds = tuple(str(kind) for kind in store.kinds())
    # 缺的列存先**并行**建好（六个 kind 串行 2.6 s、并行约 1 s）：这一笔决定"写完之后的
    # 第一次"是赚还是亏。拿不到并行就返回 {}，下面各自串行建（慢，但结果一样）。
    columnar_cache.prepare(store, kinds)
    rows_in = {kind: int(store.rows_in(kind)) for kind in kinds}
    # 列存句柄：每个 kind 问一次。拿不到就 `None`（支路在 `_scan_kind()` 里自己退行段）。
    handles = {kind: _columnar_handle(store, kind, store.columns_of(kind))
               for kind in kinds}
    live: dict[str, int] = {}
    tables: dict[str, list | None] = {}
    try:
        for kind in kinds:
            if handles[kind] is not None:
                live[kind] = int(handles[kind].n_rows)
                tables[kind] = None       # 支路不需要行 dict（下游改用 aggs / handles）
            else:
                live[kind] = int(store.live_rows(kind))
                tables[kind] = [row for _key, row in store.all_rows(kind)]
        aggs = {(kind, str(column)): agg
                for kind in kinds
                for column, agg in _scan_kind(tables[kind], store.columns_of(kind),
                                              handles[kind]).items()}
        head = int(store.head)
        observation = _observation(store, head)
        columns = _column_readings(store, kinds, live, aggs)
        index = {(row["kind"], row["column"]): row for row in columns}
        return {
            "store": str(store.path),
            "head": head,
            "next_seq": int(store.next_seq),
            "kinds": [{"kind": kind, "live": live[kind], "rows_in": rows_in[kind],
                       "columns": len(store.columns_of(kind)),
                       "indexed": len(store.indexed_columns(kind))}
                      for kind in kinds],
            "observation": observation,
            "columns": columns,
            "temporality": _temporality(store, kinds, observation, aggs, handles),
            "vectors": _vectors(store, kinds, live, aggs),
            "graph": _graph(store, live),
            "integrity": _integrity(store, kinds, aggs),
            "_private": _derived(store, kinds, live, tables, index, aggs, handles),
        }
    finally:
        for handle in handles.values():
            if handle is not None:
                handle.close()


# ---------------------------------------------------------------- 可问性（12 条）


def _column_of(r: dict, kind: str, column: str) -> dict | None:
    for row in r["columns"]:
        if row["kind"] == kind and row["column"] == column:
            return row
    return None


def _temporal_of(r: dict, kind: str, column: str) -> dict | None:
    for row in r["temporality"]:
        if row["kind"] == kind and row["column"] == column:
            return row
    return None


def _rule_semantic_search(r: dict, previous: dict):
    vectors = r["vectors"]
    dim, live, expected = vectors["dim"], vectors["live"], vectors["expected"]
    need = MIN_VECTOR_COVERAGE * expected
    evidence = {"dim": dim, "live": live, "expected": expected}
    if dim is None or expected == 0:
        return ("no",
                f"没有向量维度（dim={dim}）或没有可向量化实体（expected={expected}）："
                f"语义检索不可做", evidence)
    if live >= need:
        return ("yes", f"{live} 条活向量 / {dim} 维 / 覆盖 {live} of {expected}",
                evidence)
    if live > 0:
        return ("partial",
                f"{live} 条活向量 / {dim} 维，只覆盖 {live} of {expected}（要 ≥{need:.2f}）",
                evidence)
    return ("no", f"0 条活向量（可向量化 {expected} 条）：语义检索不可做", evidence)


def _rule_topic_cluster(r: dict, previous: dict):
    content = r["_private"]["content_live"]
    semantic = previous["semantic_search"]
    evidence = {"semantic_search": semantic, "content_live": content}
    if semantic == "no":
        return ("no", f"语义检索={semantic}（没有向量就没有聚类）：内容活行 {content}",
                evidence)
    if semantic == "yes" and content >= MIN_CONTENT_ROWS:
        return ("yes",
                f"语义检索可做（{semantic}），内容活行 {content} ≥ {MIN_CONTENT_ROWS}",
                evidence)
    return ("partial",
            f"语义检索={semantic}、内容活行 {content}（要 ≥{MIN_CONTENT_ROWS}）", evidence)


def _rule_temporal_rhythm(r: dict, previous: dict):
    content_kinds = r["_private"]["content_kinds"]
    if not content_kinds:
        return ("no", "没有带作者列的内容实体：用户/内容节律无从谈起",
                {"content_kinds": []})
    covered: dict[str, int | None] = {}
    missing: dict[str, int | None] = {}
    for kind in content_kinds:
        temporal = _temporal_of(r, kind, "created_at")
        column = _column_of(r, kind, "created_at")
        covered[kind] = temporal["covered_days"] if temporal else None
        missing[kind] = column["n_missing"] if column else None
    days = [value for value in covered.values() if value is not None]
    missing_ok = bool(missing) and all(value == 0 for value in missing.values())
    covered_ok = bool(days) and min(days) >= MIN_COVERED_DAYS
    authors = r["_private"]["authors"]["merged"]
    authors_ok = authors >= MIN_AUTHORS
    evidence = {"authors": authors, "covered_days": covered, "missing": missing}
    met = [missing_ok, covered_ok, authors_ok]
    shortest = min(days) if days else None
    if all(met):
        return ("yes",
                f"{authors} 个作者 ≥{MIN_AUTHORS}，created_at 无缺失，"
                f"最少 {shortest} 天有内容 ≥{MIN_COVERED_DAYS}", evidence)
    if any(met):
        return ("partial",
                f"{authors} 个作者（要 ≥{MIN_AUTHORS}），"
                f"最少 {shortest if shortest is not None else '—'} 天有内容"
                f"（要 ≥{MIN_COVERED_DAYS}），created_at 缺 "
                f"{sum(value or 0 for value in missing.values())} 行", evidence)
    return ("no",
            f"{authors} 个作者（要 ≥{MIN_AUTHORS}）、最少 "
            f"{shortest if shortest is not None else '—'} 天有内容"
            f"（要 ≥{MIN_COVERED_DAYS}），created_at 缺 "
            f"{sum(value or 0 for value in missing.values())} 行", evidence)


def _rule_observation_series(r: dict, previous: dict):
    observation = r["observation"]
    commits, span = observation["commits"], observation["span_seconds"]
    evidence = {"commits": commits, "span_seconds": span}
    commits_ok = commits >= MIN_OBSERVATION_COMMITS
    span_ok = span >= MIN_OBSERVATION_SPAN_SECONDS
    if commits_ok and span_ok:
        return ("yes",
                f"观测窗 {commits} 次提交、相隔 {span} 秒"
                f"（要 ≥{MIN_OBSERVATION_COMMITS} 次且 ≥{MIN_OBSERVATION_SPAN_SECONDS} 秒）",
                evidence)
    if commits_ok or span_ok:
        return ("partial",
                f"观测窗 {commits} 次提交、相隔 {span} 秒"
                f"（要 ≥{MIN_OBSERVATION_COMMITS} 次且 ≥{MIN_OBSERVATION_SPAN_SECONDS} 秒）",
                evidence)
    return ("no", f"观测窗只有 {commits} 次提交（相隔 {span} 秒）：事件扩散不可观察",
            evidence)


def _rule_diffusion_graph(r: dict, previous: dict):
    graph = r["graph"]
    relations = graph["relations"]
    others = [relation for relation in relations if relation != "follow"]
    with_edges = [relation for relation in others
                  if graph["relation_edges"].get(relation, 0) > 0]
    evidence = {"relations": relations, "relation_edges": graph["relation_edges"]}
    if with_edges:
        return ("yes", f"除 follow 之外还有 {'、'.join(with_edges)} 关系边：传播路径可做",
                evidence)
    return ("no",
            f"只有 {'、'.join(relations) if relations else '（没有）'} 关系："
            f"没有转发/引用边，传播路径不可做", evidence)


def _rule_influence(r: dict, previous: dict):
    graph = r["graph"]
    in_max = graph["in"]["max"]
    diffusion = previous["diffusion_graph"]
    evidence = {"in_max": in_max, "diffusion_graph": diffusion,
                "need_in_max": INFLUENCE_IN_MAX}
    if in_max is not None and in_max >= INFLUENCE_IN_MAX:
        return ("yes", f"最大入度 {in_max} ≥ {INFLUENCE_IN_MAX}", evidence)
    if diffusion == "yes":
        return ("yes", f"有传播边（diffusion_graph={diffusion}）：影响力可按传播算",
                evidence)
    return ("no",
            f"最大入度只有 {in_max}（要 ≥{INFLUENCE_IN_MAX}），"
            f"且没有传播边（diffusion_graph={diffusion}）", evidence)


def _rule_local_subgraph(r: dict, previous: dict):
    graph = r["graph"]
    edges = graph["edges"]
    out_max, in_max = graph["out"]["max"], graph["in"]["max"]
    top = max(out_max or 0, in_max or 0)
    evidence = {"edges": edges, "out_max": out_max, "in_max": in_max}
    if edges >= 1 and top <= LOCAL_DEGREE_MAX:
        return ("yes", f"{edges} 条边 / 最大出入度 {top} ≤ {LOCAL_DEGREE_MAX}", evidence)
    if edges >= 1:
        return ("partial",
                f"{edges} 条边，但最大出入度 {top} > {LOCAL_DEGREE_MAX}（邻域会很大）",
                evidence)
    return ("no", f"没有边（edges={edges}）：没有邻域可看", evidence)


def _rule_bot_detection(r: dict, previous: dict):
    private = r["_private"]
    binary = private["binary"]
    content_kinds = set(private["content_kinds"])
    candidates = [item for item in binary
                  if item["kind"] in content_kinds
                  and not item["is_primary_key"] and not item["is_foreign_key"]]
    best = max(candidates, key=lambda item: item["minority"]) if candidates else None
    attributes = [{"kind": item["kind"], "column": item["column"],
                   "positives": item["minority"]}
                  for item in binary
                  if item["kind"] not in content_kinds
                  and not item["is_primary_key"] and not item["is_foreign_key"]]
    evidence = {"content_candidates": [
        {"column": f"{item['kind']}.{item['column']}", "positives": item["minority"]}
        for item in candidates],
        "need": MIN_BINARY_POSITIVES,
        "user_attributes": attributes}
    if best is not None and best["minority"] >= MIN_BINARY_POSITIVES:
        return ("yes",
                f"{best['kind']}.{best['column']} 有 {best['minority']} 个正例"
                f" ≥ {MIN_BINARY_POSITIVES}，可当二值标注", evidence)
    if best is None:
        return ("no", "内容侧没有二值列：没有可当标注的列，机器人检测无从谈起", evidence)
    attributes_text = ("；" + "、".join(
        f"{item['kind']}.{item['column']} {item['positives']} 个正例"
        for item in attributes)) if attributes else ""
    return ("no",
            f"内容侧最近似标注的二值列 {best['kind']}.{best['column']} 只有 "
            f"{best['minority']} 个正例（要 ≥{MIN_BINARY_POSITIVES}）{attributes_text} "
            f"——用户表那几列是**采集来的属性**，当标注用是假答案", evidence)


def _rule_cross_type_heat(r: dict, previous: dict):
    heat = r["_private"]["heat"]
    content_kinds = heat["content_kinds"]
    best = heat["best"]
    if best is None or len(content_kinds) < 2:
        return ("no",
                f"没有在 ≥2 个内容类型上出现的数值列（内容类型："
                f"{'、'.join(content_kinds) if content_kinds else '（没有）'}）："
                f"跨类型热度没有共同口径",
                {"content_kinds": content_kinds, "candidates": []})
    evidence = {"column": best["column"], "kinds_ok": best["kinds_ok"],
                "content_kinds": content_kinds,
                "details": best["details"]}
    if len(best["kinds_ok"]) == len(content_kinds):
        return ("yes",
                f"{best['column']} 在全部 {len(content_kinds)} 个内容类型上都有值",
                evidence)
    if len(best["kinds_ok"]) >= 2:
        failed = [item for item in best["details"]
                  if item["missing"] > 0]
        failed_text = "、".join(
            f"{item['kind']} {item['missing']}/{item['live']} 全空"
            for item in failed)
        return ("partial",
                f"{best['column']} 在 {'、'.join(best['kinds_ok'])} 有值，"
                f"而 {failed_text}；其余列没有共同口径", evidence)
    return ("no",
            f"{best['column']} 只在 {len(best['kinds_ok'])} 个内容类型上有值（要 ≥2）",
            evidence)


def _rule_same_question_compare(r: dict, previous: dict):
    same = r["_private"]["same_question"]
    if same is None:
        return ("no", "没有指向 question 的声明外键：同题多答无从分组", {})
    evidence = {"groups": same["groups"], "max_group": same["max_group"],
                "rows": same["rows"]}
    if same["max_group"] >= 2:
        return ("yes",
                f"{same['groups']} 个 {same['kind']}.{same['column']} 分组里"
                f"最大一组 {same['max_group']} 条", evidence)
    return ("no",
            f"{same['rows']} 条回答分在 {same['groups']} 组里，"
            f"每组最多 {same['max_group']} 条（每问恰好一答，无法对比）", evidence)


def _rule_follower_output(r: dict, previous: dict):
    """粉丝 × 产出。`verdict` 只看读数（这份快照 0/28 ⇒ `no`）；`why` **按形状分支**。

    `verdict` 不许被"这可能是我们的 bug"改写：在这份库上它确实画不成散点。
    但理由必须说清是谁造成的——作者**全在**采集更深的那一组时，那是 D-97 的合并规则
    （整行替换把列表页给过的粉丝数抹成 NULL），重建库可能改判；别的时候才是数据的性质。
    """
    follower = r["_private"]["follower"]
    evidence = {"authors": follower["authors"],
                "with_follower_count": follower["with"],
                "missing": follower["missing"]}
    deep = follower.get("deep")
    all_deep = (deep is not None and follower["authors"] > 0
                and follower["authors_in_deep"] == follower["authors"])
    if follower["kind"] is None:
        return ("no", "库里没有 user 的 follower_count 列：粉丝 × 产出无从谈起",
                evidence)
    if follower["authors"] == 0:
        return ("no", f"内容作者 0 人（user 表 {follower['users']} 行）：没有可比的产出",
                evidence)
    if follower["with"] == follower["authors"]:
        return ("yes", f"{follower['authors']} 个内容作者全部有 follower_count",
                evidence)
    if all_deep:
        tail = (f"而他们全在采集更深的 {deep[0]}={deep[1]} 组：与 D-97 同源——"
                f"列表页曾经给过的粉丝数，被后一次观测（资料页没有这一列）整行覆盖掉了，"
                f"不是「他们没有粉丝」。重建库后可能改判（重装后这批值可能回来一部分）")
        if follower["with"] == 0:
            return ("no",
                    f"{follower['authors']} 个内容作者 follower_count 全空"
                    f"（0/{follower['authors']}），{tail}；这份快照上仍然画不成散点",
                    evidence)
        lost = follower["authors"] - follower["with"]
        return ("partial",
                f"{follower['authors']} 个内容作者里有 {lost} 个 follower_count 是空的"
                f"（{follower['with']}/{follower['authors']} 有值），{tail}", evidence)
    if follower["with"] == 0:
        return ("no",
                f"{follower['authors']} 个内容作者 follower_count 全空"
                f"（0/{follower['authors']}）：画不成散点", evidence)
    return ("partial",
            f"{follower['authors']} 个作者里只有 {follower['with']} 个有 follower_count",
            evidence)


def _rule_full_text(r: dict, previous: dict):
    texts = [item for item in r["_private"]["text"] if item["live"] > 0]
    if not texts:
        return ("no", "没有登记过正文列（vector_text）的内容类型：全文分析无从谈起",
                {"kinds": []})
    full = [item for item in texts if (item["p50"] or 0) >= MIN_FULLTEXT_P50]
    ok = all((item["empty"] + item["missing"] == 0)
             and (item["p50"] or 0) >= MIN_FULLTEXT_P50 for item in texts)
    evidence = {"kinds": [{"kind": item["kind"], "column": item["column"],
                           "p50": item["p50"], "empty": item["empty"],
                           "missing": item["missing"]} for item in texts]}
    if ok:
        return ("yes",
                f"全部 {len(texts)} 个内容类型都有完整正文"
                f"（空串+缺失 0，p50 ≥ {MIN_FULLTEXT_P50}）", evidence)
    if full:
        short = [item for item in texts if (item["p50"] or 0) < MIN_FULLTEXT_P50]
        full_text = "、".join(f"{item['kind']}.{item['column']} p50={item['p50']}"
                              for item in full)
        short_text = "、".join(f"{item['kind']}.{item['column']} p50={item['p50']}"
                               for item in short)
        dirty = [item for item in full if item["empty"] + item["missing"] > 0]
        dirty_text = ("；" + "、".join(
            f"{item['kind']}.{item['column']} 空串 {item['empty']} / 缺失 {item['missing']}"
            for item in dirty)) if dirty else ""
        return ("partial",
                f"{full_text} 够做全文{dirty_text}；"
                f"{short_text} 只够做摘要", evidence)
    return ("no",
            "没有一个内容类型的正文 p50 ≥ "
            f"{MIN_FULLTEXT_P50}（最长的是 "
            f"{max(texts, key=lambda item: item['p50'] or 0)['kind']}），只能做摘要分析",
            evidence)


#: 十二条判据（**顺序即输出顺序**；`title` 只用于人读形态）。
ANSWERABILITY: tuple[tuple[str, str, object], ...] = (
    ("semantic_search", "语义检索 / 相似内容", _rule_semantic_search),
    ("topic_cluster", "话题聚类", _rule_topic_cluster),
    ("temporal_rhythm", "用户/内容节律", _rule_temporal_rhythm),
    ("observation_series", "事件扩散 / 观测序列", _rule_observation_series),
    ("diffusion_graph", "传播路径（转发/引用）", _rule_diffusion_graph),
    ("influence", "影响力 / 大 V", _rule_influence),
    ("local_subgraph", "局部邻域 / 社区", _rule_local_subgraph),
    ("bot_detection", "机器人 / 协同操纵", _rule_bot_detection),
    ("cross_type_heat", "跨类型热度比较", _rule_cross_type_heat),
    ("same_question_compare", "同一问题下的回答对比", _rule_same_question_compare),
    ("follower_output", "粉丝 × 产出", _rule_follower_output),
    ("full_text", "全文分析（非摘要）", _rule_full_text),
)


def answerability(readings: dict) -> list[dict]:
    """十二条可问性判据（**纯函数**：入参就是 `readings()` 的那份读数）。

    每条输出 `verdict` / `why` / `evidence` 三个字段；`why` 是从 `evidence` 拼出来的
    （改 `evidence` 里的一个数，`why` 必须跟着变——判据钉这一条）。
    """
    out: list[dict] = []
    previous: dict[str, str] = {}
    for ident, _title, rule in ANSWERABILITY:
        verdict, why, evidence = rule(readings, previous)
        previous[ident] = verdict
        out.append({"id": ident, "verdict": verdict, "why": why,
                    "evidence": evidence})
    return out


# ---------------------------------------------------------------- 十条缺口码


def _deep_level_of(item: dict) -> dict | None:
    """这一格分层里**采集更深**的那一层（= 人少的那一层）；`by` 不是采集深度 ⇒ `None`。

    返回 `_strata()` 造的那个 level 字典本身（`value` / `n` / `missing` / `rate`）。
    两档一样多时返回 `None`：看不出方向就不许对"是谁造成的"下结论。
    """
    if item["by"] not in DEPTH_COLUMNS:
        return None
    levels = sorted(item["levels"], key=lambda level: level["n"])
    if len(levels) != 2 or levels[0]["n"] == levels[1]["n"]:
        return None
    return levels[0]


def _structured_missing_note(item: dict, parts: str) -> str:
    """`structured_missing` 的一句：**按读数分支**，不写常量（05 审查 P0-1 / M5）。

    同一格读数有两种可能，补救方式正好相反：

    * 缺得更多的是**采集更深**的那一组 ⇒ **可能是我们自己的合并规则（D-97）抹掉的**：
      平台的不同响应带的字段不同（资料页没有 `follower_count`），落盘又是整行替换 ⇒
      列表页曾经给过的值被后一次观测写成 NULL。**重建库可对照**
      （`da84a0a` 只保住了以后的装载）——在那之前，按它做的比较仍然混了分组；
    * 别的形状（缺失落在不是采集深度的分组上，或方向相反）⇒ 只能说"缺失与分组强相关"，
      不许把它读成"这群人本来就没有这个数"，也不许把我们的合并规则扯进来。

    为什么必须分支：这同一句话在另一种读数下就是假话，而**常量文案没有任何判据咬得住**
    （A-37 现在咬的就是这件事：换一份形状不同的夹具，这句话必须跟着换）。
    """
    delta = f"（缺失率差 {item['delta'] * 100:.1f} 个百分点）"
    worst = max(item["levels"], key=lambda level: level["rate"])
    deep = _deep_level_of(item)
    if deep is not None and (deep["value"], deep["missing"]) == (worst["value"],
                                                                worst["missing"]):
        return (f"{parts}{delta}：缺得更多的是采集更深的 {item['by']}={deep['value']} "
                f"那一组——这可能是我们自己的合并规则（D-97）抹掉的：列表页曾经给过的值，"
                f"被后一次观测的 NULL 整行覆盖（不是「这 {deep['missing']} 个人本来就没有这个数」）。"
                f"重建库可对照；在那之前，按它做的任何比较都混了分组，结论是假答案")
    if deep is not None:
        shallow = [level for level in item["levels"] if level is not deep][0]
        return (f"{parts}{delta}：缺得更多的是采集更浅的 {item['by']}={shallow['value']} "
                f"那一组——方向与「深挖会丢值」的已知形状相反；缺失仍与分组强相关，"
                f"按它做的比较都混了分组，结论是假答案")
    return (f"{parts}{delta}：缺失与分组（{item['by']}）强相关，而 {item['by']} 不是"
            f"采集深度——不是「深挖丢值」那个形状；按它做的比较都混了分组，结论是假答案")


def gaps(readings: dict) -> list[Gap]:
    """十条缺口码（**判据只有这一处**：页面与命令行只渲染）。

    粒度：一条缺口 = 一个 `(code, where)`。返回按 `(code, where)` 排序，保证两次运行
    逐字节相同。
    """
    out: list[Gap] = []

    # 1. no_rows：这一类一行都没有（它的每个声明列都无从统计）。
    for item in readings["kinds"]:
        if item["live"] == 0:
            kind = item["kind"]
            out.append(Gap(
                "no_rows", kind, 0,
                f"{kind} 这一类一行都没有（{item['columns']} 个声明列全都无从统计）："
                f"任何按 {kind} 做的分析都只能得到空集，而空集会被读成"
                f"「没有这类事」——那是假答案",
                kind))

    for item in readings["columns"]:
        where = f"{item['kind']}.{item['column']}"
        kind = item["kind"]
        # 2. all_null：有活行，但这一列一个值都没有。
        if item["state"] == "all_null":
            n_live = item["n_live"]
            out.append(Gap(
                "all_null", where, n_live,
                f"{n_live} 行全是 NULL（有值 0）：按它分组的答案是空集、"
                f"求均值的答案是 0，两种都是假答案",
                kind))
        # 3. single_value：只有一个取值的列（**全空不算**：那是上一条）。
        if item["n_distinct"] == 1 and item["n_present"] > 0:
            shown = (f"（{item['top_values'][0][0]!r}）"
                     if item["top_values"] else "（零方差）")
            out.append(Gap(
                "single_value", where, item["n_present"],
                f"{item['n_present']} 行只有 1 个取值{shown}："
                f"当特征用恒 0 权重、当筛选条件用永远全中（或永远全空）——"
                f"两种都是假答案",
                kind))

    # 4. rare_positive：二值列，少数类太少（分类指标全部无意义）。
    for item in readings["_private"]["binary"]:
        if item["is_primary_key"] or item["is_foreign_key"]:
            continue
        if item["minority"] >= RARE_POSITIVE_MIN:
            continue
        where = f"{item['kind']}.{item['column']}"
        out.append(Gap(
            "rare_positive", where, item["minority"],
            f"二值列，少数类只有 {item['minority']} / {item['total']}："
            f"任何分类指标（AUC / F1 / 召回）都无意义",
            item["kind"]))

    # 5. structured_missing：同一列在两个分层上的缺失率差 ≥ 50 个百分点。
    #    这一格的 `note` **按形状分支**（D-97）：缺在"深挖"那一组，可能是我们的合并规则
    #    抹掉的；别的形状才说"缺失与分组强相关"。写一句常量等于把一半读数说错。
    for item in readings["_private"]["strata"]:
        if item["delta"] < STRUCTURED_MISSING_DELTA:
            continue
        parts = "，".join(
            f"{item['by']}={level['value']} 的 {level['n']} 行缺 "
            f"{level['missing']}/{level['n']}" for level in item["levels"])
        out.append(Gap(
            "structured_missing", f"{item['kind']}.{item['column']}",
            round(item["delta"] * 100, 1),
            _structured_missing_note(item, parts),
            item["kind"]))

    # 6. dangling_fk：有值的外键指向不存在的目标。
    for item in readings["integrity"]:
        if item["dangling"] == 0:
            continue
        examples = "、".join(str(value) for value in item["examples"][:3])
        out.append(Gap(
            "dangling_fk", f"{item['kind']}.{item['column']}", item["dangling"],
            f"有值 {item['present']} 条里 {item['dangling']} 条指向不存在的 "
            f"{item['target']}（例：{examples}）：图遍历 / 连接会静默"
            f"少一条边，基于它的路径结论是假答案",
            item["kind"]))

    # 7. missing_projection：可向量化实体没有活向量（**逐条点名**）。
    for item in readings["vectors"]["by_kind"]:
        if item["missing"] <= 0:
            continue
        listed = item["missing_keys"][:MISSING_KEY_LIMIT]
        for key in listed:
            out.append(Gap(
                "missing_projection", f"{item['kind']}/{key}", 1,
                f"可向量化实体没有活向量（{item['covered']}/{item['live']} 有）："
                f"「覆盖了全部内容」是假话，top-k / 聚类少一个候选",
                item["kind"]))
        if item["missing"] > len(listed):
            rest = item["missing"] - len(listed)
            out.append(Gap(
                "missing_projection", f"{item['kind']}/*", rest,
                f"另有 {rest} 条同形缺口（逐个点名会淹没输出；总数见 reading）："
                f"top-k / 聚类同样会少 {rest} 个候选",
                item["kind"]))

    # 8. heavy_tail：极端值脱离主体，均值/方差/相关系数被单点支配。
    for item in readings["columns"]:
        if item["value_kind"] != "number" or item["column"] == PK_COLUMN:
            continue
        p50, p90, maximum = item["p50"], item["p90"], item["max"]
        if p50 is None or p90 is None or maximum is None:
            continue
        if p50 <= 0 or p90 <= 0:
            continue
        ratio = maximum / p50
        if ratio < HEAVY_TAIL_RATIO or maximum < HEAVY_TAIL_OVER_P90 * p90:
            continue
        out.append(Gap(
            "heavy_tail", f"{item['kind']}.{item['column']}", round(ratio, 1),
            f"max/p50 = {ratio:,.0f}（max 也是 p90 的 {maximum / p90:,.1f} 倍）："
            f"均值 / 方差 / 相关系数被单点支配——把均值当「典型值」是假答案",
            item["kind"]))

    # 9. identity_mismatch：同一概念在两处键形不同（句柄过滤会静默给空集）。
    for item in readings["_private"]["identity"]:
        kind = item["kind"]
        handles = "、".join(item["handles"])
        fks = "、".join(item["fk_columns"])
        out.append(Gap(
            "identity_mismatch", kind, len(item["fk_columns"]),
            f"{fks} 存的是 32 位 hex（= {kind}.src_id），而 {kind} 的唯一句柄是 "
            f"{handles}（{item['handle_rows']} 个里 0 个是 32 位 hex）——"
            f"拿句柄过滤会得到「0 条」而不是「键形错了」，"
            f"「这个作者没写过东西」是假答案",
            None))

    # 10. no_observation_window：没有观测序列（事件怎么起来不可观察）。
    observation = readings["observation"]
    if (observation["commits"] < MIN_OBSERVATION_COMMITS
            or observation["span_seconds"] < MIN_OBSERVATION_SPAN_SECONDS):
        out.append(Gap(
            "no_observation_window", "观测窗", observation["commits"],
            f"只有 {observation['commits']} 次提交、相隔 "
            f"{observation['span_seconds']} 秒：同一批数据只有一个时间点，"
            f"「一件事怎么起来、怎么扩散」不可观察——把那几条提交当成观测序列"
            f"会得到假答案",
            None))

    out.sort(key=lambda gap: (gap.code, gap.where))
    return out


# ---------------------------------------------------------------- 门面


def _filter_by_kind(items: list[dict], kind: str | None) -> list[dict]:
    if kind is None:
        return list(items)
    return [item for item in items if item["kind"] == kind]


def payload(store, *, kind: str | None = None) -> dict:
    """`--json` 的那一份读数（与默认形态**同一份**）。

    `--kind` 只过滤 `columns` / `temporality` / `gaps` 的展示：`observation` /
    `vectors` / `graph` / `integrity` / `answerability` 是**全库口径**，不随它裁
    （与 D-74 ② 同一条纪律）。库级缺口（`identity_mismatch` / `no_observation_window`）
    也**不**被过滤掉：它们不是"某一类的缺口"，藏起来会让"只类"的输出骗人。
    """
    readings_data = readings(store)
    library = readings_data["store"]
    computed = gaps(readings_data)
    return {
        "format_version": FORMAT_VERSION,
        "store": library,
        "store_id": appdb.store_id(library),
        "head": readings_data["head"],
        "next_seq": readings_data["next_seq"],
        "kinds": readings_data["kinds"],
        "observation": readings_data["observation"],
        "columns": _filter_by_kind(readings_data["columns"], kind),
        "temporality": _filter_by_kind(readings_data["temporality"], kind),
        "vectors": readings_data["vectors"],
        "graph": readings_data["graph"],
        "integrity": readings_data["integrity"],
        "answerability": answerability(readings_data),
        "gaps": [{"code": gap.code, "where": gap.where, "reading": gap.reading,
                  "note": gap.note}
                 for gap in computed
                 if kind is None or gap.kind is None or gap.kind == kind],
    }


def register(sub) -> None:
    """把 `mm-profile` 注册进 `sub`（注册点见 `sentidb/mmcmd/__init__.py`）。"""
    parser = sub.add_parser(
        "mm-profile",
        help="数据画像 / 可问性体检：逐列覆盖 + 缺席三态 + 观测窗 + 12 条可问性 + 10 种缺口码（只读）",
        description=(
            "**数据画像**（只读）：建模之前先知道这份库能回答什么、不能回答什么。\n\n"
            "四段输出，一段都不空：\n"
            "  * `覆盖`：每一列有多少值、缺多少、几种取值（**缺席有三种名字**——\n"
            "    `all_null` 全空 / `too_many_values` 不同值过多 / `no_rows` 这一类没有行；\n"
            "    `mixed` 是同一列里既有数字又有字符串，此时**不给**范围字段）；\n"
            "  * `时间`：观测窗（提交次数与跨度）+ 每条内容时间轴 + 二者差多少\n"
            "    （内容比提交还新时点名报警）；\n"
            "  * `可问性`：12 条判据（3 能答 / 3 部分 / 6 不能答），每条的 `why`\n"
            "    由读数拼出来，不是手写文案；\n"
            "  * `缺口`：10 种码，每条都带「会让哪个结论变假」。\n\n"
            "`--kind K` **只过滤** `columns` / `temporality` / `gaps` 的展示；观测窗、\n"
            "向量、图、完整性、可问性是**全库口径**（不随它裁，也不省时间）。\n\n"
            "⚠️ `mm-verify` 的结论**不能**代替本命令：它问的是派生结构与事实来源对不对得上，\n"
            "「0 处缺口」不等于数据干净（本库就是绿的同时 8 列全空）。\n\n"
            "退出码：0 正常（含空库）；`--kind` 不认识 ⇒ 3（并列出这个库的 kind）；\n"
            "库打不开 1 / 字节坏 4 / 版本不认识 5 / 被占用 2。\n\n"
            "`--json` 只输出 JSON（单行、键序定死），整份可 `json.loads`；与默认形态\n"
            "同一份读数。**只读**：不建空段、不写盘、不写审计；但仍要求独占锁\n"
            "（所以不能与另一条 `mm-*` 并发）。"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="多模型库目录（必须已经建好；没有默认值——默认一个目录就是"
                             "替用户猜看哪个库）")
    parser.add_argument("--kind", default=None, metavar="KIND",
                        help="只过滤 `columns` / `temporality` / `gaps` 的展示"
                             "（结构读数仍是全库的；取值取决于库的 schema，见 `mm-info`）")
    parser.add_argument("--json", action="store_true",
                        help="**只**输出机器可读的 JSON（单行、键序定死）："
                             "`columns` / `temporality` / `vectors` / `graph` / "
                             "`integrity` / `answerability` / `gaps`；整份可 `json.loads`")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    parser.set_defaults(handler=_cmd_mm_profile)


def _shape_text(item: dict) -> str:
    """覆盖表最后一格：这一列"长什么样"（**只渲染读数，不重新判断**）。"""
    state = item["state"]
    if state == "all_null":
        return f"**全空**（{item['n_live']} 行一个值都没有）"
    if state == "too_many_values":
        return f"取值过多（{item['n_distinct']} 个，只给计数）"
    if state == "mixed":
        return f"类型混杂（{item['n_distinct']} 个不同值，不给范围）"
    if item["long_text"]:
        lengths = item["text_len"] or {}
        return f"长文本 p50={_num(lengths.get('p50'))} 字，不给取值"
    if item["column"] == PK_COLUMN:
        return f"主码，{item['n_distinct']} 个不同值"
    # 取值表只在**少数几个取值**时给（12 条的契约在 `top_values` 里；人读形态只要
    # 前三个，而"715 个不同的 headline"会把表格挤散）。
    if item["top_values"] and item["n_distinct"] <= 3:
        shown = "、".join(f"{_num(value)}:{count}"
                          for value, count in item["top_values"])
        return "{" + shown + "}"
    if item["column"] in TIME_COLUMNS and item["value_kind"] == "number":
        # 时间列按**同一个时间口**印（`cli._fmt_time` 的时区），不印裸 epoch：
        # 一个 10 位数字在这一格里既不像时间也不像计数，而"p50 是哪个时刻"本身是读数。
        return (f"p50 {_date(item['p50'])} · p90 {_date(item['p90'])} · "
                f"max {_date(item['max'])}")
    if item["value_kind"] == "number" and item["n_distinct"] > 3:
        return (f"p50={_num(item['p50'])} p90={_num(item['p90'])} "
                f"max={_num(item['max'])}")
    if item["n_distinct"]:
        return f"{item['n_distinct']} 个不同值"
    return "—"


def _print_human(data: dict, *, kind: str | None) -> None:
    """人读形态（逐行；行数只随"列数 × 类数"增长，**不随行数增长**）。"""
    print(f"库路径：{data['store']}")
    print(f"store_id：{data['store_id']}")
    print(f"head：{data['head']}  next_seq：{data['next_seq']}")
    total_live = sum(item["live"] for item in data["kinds"])
    total_rows = sum(item["rows_in"] for item in data["kinds"])
    print(f"实体行：{total_rows}（活 {total_live} · 删 {total_rows - total_live}）")
    if kind is not None:
        print(f"# 只显示 kind={kind} 的列 / 时间 / 缺口；观测窗、向量、图、完整性、"
              f"可问性仍是全库口径。")

    observation = data["observation"]
    if observation["commits"] == 0:
        print(f"观测窗：没有提交（head={data['head']}，这个库还没有入过库）")
    else:
        line = (f"观测窗：{observation['commits']} 次提交 · "
                f"{cli._fmt_time(observation['first'])} → "
                f"{cli._fmt_time(observation['last'])}"
                f"（{_span_text(observation['span_seconds'])}）")
        if not observation["contiguous"]:
            missing = "、".join(str(seq) for seq in observation["missing_seq"])
            line += f" · 有空洞，缺 seq {missing}"
        print(line)

    created = [row for row in data["temporality"]
               if row["column"] == "created_at" and row["min"] is not None]
    if created:
        lowest = min(row["min"] for row in created)
        highest = max(row["max"] for row in created)
        line = f"内容时间：{_date(lowest)} → {_date(highest)}"
        newest = [row["newest_gap_days"] for row in created
                  if row["newest_gap_days"] is not None]
        if newest:
            gap_days = min(newest)
            if gap_days < 0:
                line += (f" · ⚠️ 有内容比首次入库还新 {abs(gap_days):.1f} 天"
                         f"（时钟错或未来时间）")
            else:
                line += f" · 最新内容比首次入库早 {gap_days:.1f} 天"
        print(line)
    else:
        scope = (f"kind={kind} 没有带 created_at 的正数时间"
                 if kind is not None
                 else "这个库里没有带 created_at 的正数时间")
        print(f"内容时间：暂不显示（{scope}）")

    temporal_index = {(row["kind"], row["column"]): row for row in data["temporality"]}
    for item in data["kinds"]:
        kind_name = item["kind"]
        if kind is not None and kind_name != kind:
            continue                          # `--kind` 裁展示，这一段跟着一起裁
        row = temporal_index.get((kind_name, "created_at"))
        if item["live"] == 0:
            print(f"  {kind_name:<10s}{item['live']:>5d} 行 · 这一类没有行")
            continue
        if row is None or row["min"] is None:
            reason = ("这一类没有时间列 created_at / updated_at"
                      if row is None else "没有正数时间（值可能是 0 / 负数）")
            print(f"  {kind_name:<10s}{item['live']:>5d} 行 · 暂不显示 —— {reason}")
            continue
        print(f"  {kind_name:<10s}{item['live']:>5d} 行 · {_date(row['min'])} → "
              f"{_date(row['max'])} · p50 {_date(row['p50'])} · "
              f"{row['covered_days']} 天有内容 · {row['n_months']} 个月")

    states = Counter(item["state"] for item in data["columns"])
    with_values = states["ok"] + states["too_many_values"] + states["mixed"]
    print(f"覆盖（{len(data['columns'])} 列：有值 {with_values} · "
          f"全空 {states['all_null']} · 无行 {states['no_rows']}）：")
    table: list[list[str]] = []
    for item in data["columns"]:
        if item["state"] == "no_rows":
            table.append([item["kind"], item["column"], "—/—", "—", "—", "—",
                          "**这一类没有行**"])
        else:
            table.append([item["kind"], item["column"],
                          f"{item['n_present']}/{item['n_live']}",
                          str(item["n_missing"]), str(item["n_empty"]),
                          str(item["n_distinct"]), _shape_text(item)])
    for line in cli._table(["kind", "column", "有值/活行", "缺", "空串", "不同值",
                            "这一列长什么样"], table):
        print(line)

    gaps_data = data["gaps"]
    codes = Counter(gap["code"] for gap in gaps_data)
    print(f"缺口（{len(gaps_data)} 条 · {len(codes)} 种码）：")
    if not gaps_data:
        print("  （无：这个库一处缺口都没有——这不等于数据可用，见下面那一行边界）")
    else:
        for gap in gaps_data:
            print(f"  - [{gap['code']}] {gap['where']}：{gap['note']}")

    # **verify 的结论不许被冒充**（spec-05 反例 2 / D-98）：它的「没发现问题」只覆盖
    # 派生结构与事实来源对不对得上，而上面这些缺口没有一条落在它的判据里。
    print("# 边界：`mm-verify` 只回答「派生结构（B 树索引 / 向量投影 / 边段）与事实来源"
          "对不对得上」。")
    print(f"#   它即使给出「没发现问题」，也不说明这份数据能用：上面 {len(gaps_data)} 条缺口里的")
    print(f"#   全空 {codes['all_null']} 列、悬空外键 {codes['dangling_fk']} 处、"
          f"缺向量 {codes['missing_projection']} 条、重尾 {codes['heavy_tail']} 列"
          f"没有一条是它的判据；")
    print("#   唯一沾边的那格（缺向量）按它自己的口径（没有文本的实体不欠向量）也算通过。")

    verdicts = Counter(item["verdict"] for item in data["answerability"])
    print(f"可问性（{len(data['answerability'])} 条判据："
          f"{verdicts['yes']} 能答 · {verdicts['partial']} 部分 · "
          f"{verdicts['no']} 不能答）：")
    titles = {ident: title for ident, title, _rule in ANSWERABILITY}
    marks = {"yes": "✔", "partial": "~", "no": "✘"}
    for item in data["answerability"]:
        mark = marks.get(item["verdict"], "?")
        print(f"  {mark} {titles.get(item['id'], item['id'])}：{item['why']}")
    print("# 这 12 条是**判据**不是承诺：verdict 由上面那批读数算出来，读数变结论就变"
          "（`why` 里带数字）。")


def _row_segments_present(store, kinds: tuple) -> bool:
    """这个库的每个 kind 都**已经有行段文件**吗（只用来选句柄，不改任何读数）。

    report 模式的唯一理由是"读一个从来没有行段的 kind 会懒建 0 字节文件"
    （`_rows_of()` 的 `create=not p.exists()`）。段都在 ⇒ 正常句柄与 report 句柄读到
    的是**同一批字节**、两边都不写盘，于是可以直接在已经拿了锁的那个句柄上采集
    （省掉第二次开库：真库实测 ~0.9 s）。缺任何一个段就照旧开 report 句柄。
    """
    from sentidb.multimodel import ROW_SUFFIX

    return all((store.path / f"{kind}{ROW_SUFFIX}").exists() for kind in kinds)


def _cmd_mm_profile(args: argparse.Namespace) -> int:
    """`mm-profile` 的 handler：拿锁 → 校验 `--kind` → 只读句柄采集 → 渲染。

    输出是库状态的函数，所以先问一次派生快照（`derived_cache`）：命中就直接原样
    打印那份文本并返回；未命中才照旧采集，**算完且 rc==0** 时才落盘。缓存只在
    "库状态 + 参数 + 代码"逐格对得上时命中，任何读不出来的情况都退回重算。
    """
    # 正常句柄**只为拿目录锁**：report 模式的契约是"一个字节都不写"，取锁会写 LOCK
    # 的持有者记录（释放时抹掉）⇒ 锁必须由正常句柄拿。两个句柄同在 = 读的时候
    # 别人进不来（不会读到撕裂的提交点）。
    cache_argv = vars(args)
    # 命中只需要「哪个库 + 提交点六格」：用 `commit.json` 的轻量代理先问一次，命中就
    # **不开库**（开库 ~0.27 s，而这份输出只是一个状态的函数）；未命中照旧开库。
    light = cli._cache_store(args.store)
    if light is not None:
        cached = derived_cache.load(light, "mm-profile", cache_argv)
        if cached is not None:
            sys.stdout.write(cached)
            return cli.EXIT_OK
    locked = cli._open_mm_store(args)
    try:
        kinds = tuple(str(kind) for kind in locked.kinds())
        if args.kind is not None and args.kind not in kinds:
            raise cli.UsageError(
                f"--kind {args.kind} 不是这个库的一类：{locked.path} 有的是 "
                f"{' / '.join(kinds)}（缺省 = 跨全部 kind）")
        if _row_segments_present(locked, kinds):
            # 段都在 ⇒ 采集不会写盘，锁句柄与 report 句柄读到同一批字节（见函数注释）。
            data = payload(locked, kind=args.kind)
        else:
            readonly = cli._open_mm_store(args, recover="report")
            try:
                data = payload(readonly, kind=args.kind)
            finally:
                readonly.close()
    finally:
        locked.close()

    if args.json:
        text = json.dumps(data, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")) + "\n"
    else:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            _print_human(data, kind=args.kind)
        text = buffer.getvalue()
    sys.stdout.write(text)
    derived_cache.save(locked, "mm-profile", cache_argv, text, cli.EXIT_OK)
    return cli.EXIT_OK
