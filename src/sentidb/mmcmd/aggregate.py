"""`mm-agg`：**分组聚合 + 描述统计**（研究面 04 的分析读口）。

## 为什么是一条命令，而不是三条

`mm-stats` 打的是**存储结构**（段 / 字节 / 版本索引 / 给优化器估选择率的列直方图），
`mm-timeline` 打的是**时间线 + 明细**，`mm-events` 打的是**话题簇**——三者各有独立契约。
本模块只加**一个动作**：`按 DIM 分组，算 MEASURE`。描述统计是"不分组"的那一情形
（`--by` 不给 ⇒ 只有一组 `全部`），所以它是同一条命令的**退化情形**，不是第二条命令。

## 输出的唯一契约：任何一行数字都要能回答三件事

1. **分母是什么**：`计数` 的分母 = 组内行数；`有值/缺失/零值` 的分母 = 组内该列的行数
   （三个数相加 == 组内行数，恒等式印在表头，不合并成一个 `n`）；
2. **缺失多少**：缺失（`None` / 这一列在这类行上不存在）**不进**分母，零值
   （`value == 0`）**进**分母——把 0 当缺失会把 `pin.like_count` 的均值 `73.7`
   变成 `152.5`（真库 271 行里 140 个 0），而且**看不出错**；
3. **列不可用要说理由，不打 0**：`count` 之外的度量在"组内该列有值行数为 0"时打
   `—（不可用：…）`，理由三态（这一类行没有这一列 / 这一列在这类行上全空 /
   这一组里这一列全空）。真库 `--by kind --measure p50:voteup_count` 的 article 与 pin
   两行就是这个形状——把缺失读成 0 会打出 `p50 = 0`，而正确的读数是"answer 的
   p50 = 90（n=84），另外两类**不可用**"。

## 分位数：`floor` 最近秩，**不插值**

`p_q = 升序第 ⌊q × (n - 1)⌋ 个观测值`（0 基，`⌊·⌋` = 向下取整），`n` = 有值行数。钉死一条是因为三种
常见实现给出三个不同的数：`[1,2,3,4]` 上 p50 ⇒ floor **2**、插值 **2.5**、`round` **3**；
真库 `user.follower_count`（n=1100）⇒ floor **448**、`statistics.median` **449.5**。
不钉死，报告里的中位数就没有可复现性。

**这条口径的实现只有一份**：`sentidb/numeric.py`（`rank_index()` / `nearest_rank()`）。
`mm-profile` 读同一批观测值，两个模块各写一遍公式就会给出同一个百分位的两个数
（`[1,2,3,4]` 的 p50 曾经在这里是 2、在 profile 里是 3——两边都"看起来对"）。
本模块只留薄包装，理由与选取 `floor` 的三条理由都写在 `numeric` 的 docstring 里。

## 一趟折叠，不物化整表

取数走 `store.fold(kind, init=…, step=…)`（引擎的流式折叠读口），**不** `all_rows()` 再在
内存里 group by：`answer` 是 9.8 KB/行，一次分析 N 个度量就是 N 次全表扫 + N 份内存。
这里恰好**一趟**：一次扫完同时累计计数 / 缺失 / 零值 / 和 / 极值 / 分位数观测值 /
`uniq` 用到的不同值。**不做索引下推**（窗口仍是全表扫 + 逐行判定）：`scan_index` 返回的
是物化列表，复用它等于把"流式"这件事丢掉。

## 时间维度按 **Asia/Shanghai 自然日**

`@day/@week/@month/@quarter/@year/@hour/@weekday` 全部按上海时区落桶，与 `mm-timeline` /
`mm-events` 的 `--since/--until` **同一套语义**（自然日、含首含尾）。`events._day_bounds`
是**私有函数**，跨模块 import 私有名会让"同一套口径"变成一处改坏、两处不知情；本模块
按同一套规则自己落端点（`_day_bounds` / `_parse_day` / `_day_start`），并把它当成
**应当提到公共位置**的一条账（正确的收口是 `sentidb/analysis.py` + 三处薄委托，
不在本轮改动的范围里）。

⚠️ 本模块还有一处**顺序上的偏离**：`@len` 取正文长度用的列序是
`LENGTH_COLUMNS = ("body_text", "excerpt", "title", …)`，**不是** `events.TEXT_COLUMNS`
（那是**摘要**用的顺序，`title` 在前）。依据是 spec §4.4 自己给的三个数：三类正文的
p50 = pin **67** / article **126** / answer **1035**——只有"正文列优先"才复现得出来
（实测 article 的 `title` p50 = 23、`excerpt` p50 = 126）。摘要和正文长度不是同一件事，
两处共用一个顺序会让"长度"量到标题上。

## 合计行为什么只合并加法能合并的东西

`合计` 行的 `计数 / 占比 / 有值 / 缺失 / 零值 / sum / mean / min / max` 都是**精确**的
（这些量对分组可加，或能由可加的量导出）；`p50/p90/p99` 与 `uniq` **不能**由各组的
读数合并出来，所以合计行打 `—（不可用：合计不合并…）` 并给出口（去掉 `--by` 就是同一份
数据的精确合并读数）。**不拿各组分位数的平均冒充合并分位数**——那是一个看起来像、
其实不存在的数。

## 不做

置信区间 / 显著性检验（没有抽样框，给 CI 等于给一个假的精确度）、`--where` 谓词、
`--pairs`（O(n²) 在 `mm-events` 的 footer 里）、把标签写进 `--json`（标签会变，id 不会）、
在非数值列上硬算分位数（`p50:body_text` ⇒ 3，长度请用 `@len`）。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from sentidb import numeric

if TYPE_CHECKING:  # pragma: no cover - 只为类型检查/文档；运行期不 import
    import argparse

# ---------------------------------------------------------------- 常量


#: 默认 kind 集合（与 `mm-events` 同一份口径：人不是内容、问题会重复计入）。
DEFAULT_KINDS: tuple[str, ...] = ("answer", "article", "pin")

#: 默认排除的 kind 及理由（写在这里是为了它能出现在**消息**里，而不是只活在注释里）。
KIND_WHY: dict[str, str] = {
    "user": "人不是内容（行里没有正文）",
    "question": "它是 answer 的容器，重复计入会让同一个话题算两次",
    "comment": "短、噪声大，且默认 schema 里常常没有",
}

#: `@len` 取正文长度的列序：**正文优先、标题在后**（理由见模块 docstring 倒数第二段）。
LENGTH_COLUMNS: tuple[str, ...] = ("body_text", "excerpt", "title", "name", "headline",
                                   "body_html")

#: 时间维度的两族：按自然日/周/月/季/年落桶的那一族，与"一天里的节律"那一族。
CALENDAR_DIMS: tuple[str, ...] = ("@day", "@week", "@month", "@quarter", "@year")
RHYTHM_DIMS: tuple[str, ...] = ("@hour", "@weekday")
TIME_DIMS: tuple[str, ...] = CALENDAR_DIMS + RHYTHM_DIMS

#: 需要"有序"渲染（按桶升序）而不是"按计数降序"的维度形态：时间与长度分段都是一条
#: 有方向的序列，按计数排队会把 2016 和 2026 并排。
ORDERED_FORMS: tuple[str, ...] = tuple(dim[1:] for dim in TIME_DIMS) + ("len",)

#: `@len` 的缺省分段边界。依据（真库现算）：pin / article / answer 的正文长度 p50 是
#: 67 / 126 / 1035，三条边界正好把它们分开（spec §4.4）。
BAND_EDGES: tuple[int, ...] = (50, 200, 1000)

#: 维度上限（spec §4.2）：两个维度已经足够表达「谁 × 什么时候」，三个维度的组数会爆。
MAX_DIMS = 2

#: 度量上限（spec §4.2）：表宽是有代价的，三个度量已经是这张表的上限。
MAX_MEASURES = 3

#: 人读形态显示前 N 组（其余合成一行「其余 N 组 X 条」）。`--json` **不受**它裁剪。
DEFAULT_TOP = 20

#: 分组数上限：超过它就不许再出一张表——**不截断后当全量**（截断的"合计"是错的）。
MAX_GROUPS = 10_000

#: 标签解析上限：组数超过它就不解析 `*_id` 的名字（否则要开 N 次 `get_row`），并打说明。
LABEL_LIMIT = 100

#: 单组保留的观测值上限。超过 ⇒ 该组该列退化为等宽 64 桶，**输出里必须写出来**。
#: 不静默近似：与 `mm-events` 的 O(n²) 规模闸（> 5000 ⇒ 3）是同一条纪律。
QUANTILE_LIMIT = 200_000

#: 近似时用的等宽桶数。
APPROX_BUCKETS = 64

#: 带列的度量算子：前四个给点值，中间三个给分位数，最后一个给不同值个数。
SCALAR_OPS: tuple[str, ...] = ("sum", "mean", "min", "max")
QUANTILE_OPS: tuple[str, ...] = ("p50", "p90", "p99")
COLUMN_OPS: tuple[str, ...] = SCALAR_OPS + QUANTILE_OPS + ("uniq",)

#: 合计行**不能合并**的算子（经典结论：分位数与不同值个数对分组不可加）。
UNMERGEABLE_OPS: tuple[str, ...] = QUANTILE_OPS + ("uniq",)

#: 分位数算子的 q。**这三个数是口径，不是可调参数**。
QUANTILE_Q: dict[str, float] = {"p50": 0.5, "p90": 0.9, "p99": 0.99}

#: 展示层唯一时区的名字（取值本身来自 `cli._SHANGHAI`，这里只用于文案）。
TZ_NAME = "Asia/Shanghai"

#: `--since` / `--until` 只认自然日：这条命令问的是"哪几天"，不是一个时刻。
_DATE_FORMAT = "YYYY-MM-DD"

_DAY = 86400.0

#: 一列"入库/采集时间"的常见名字。库里**没有**这一类列时，「内容发布于 X」与「X 在哪一天
#: 被抓进来」就分不开（真库 `found_via` 全空、两次提交相隔 0.1 分钟 ⇒ 一次性装载）。
INGEST_COLUMN_NAMES: tuple[str, ...] = ("fetched_at", "crawled_at", "collected_at",
                                       "ingest_time", "loaded_at", "captured_at")

#: `*_id` 这类维度解析标签时，去哪个 kind 里找这一行的名字/标题。
LABEL_TARGETS: dict[str, str] = {
    "author_id": "user",
    "question_id": "question",
    "source_pin_id": "pin",
    "answer_id": "answer",
}

#: 标签取值时按顺序尝试的列（名字 → 标题 → 正文）。
LABEL_COLUMNS: tuple[str, ...] = ("name", "title", "body_text")


# ---------------------------------------------------------------- 注册


def register(sub) -> None:
    """把 `mm-agg` 注册进 `sub`（`sentidb/mmcmd/__init__.py` 的约定：一条命令一个模块）。"""
    from sentidb import cli

    p = sub.add_parser(
        "mm-agg",
        help=("分组聚合 + 描述统计：按维度分组，给计数 / 占比 / 有值 / 缺失 / 零值 /"
              " 分位数（只读）"),
        description=(
            "**按 DIM 分组，算 MEASURE**——每个数都带「分母是什么、缺失多少、零值算不算」。\n"
            "不给 `--by` 就是描述统计（只有一组「全部」），所以它是同一条命令的退化情形。\n"
            "分位数用 **floor 最近秩、不插值**：p_q = 升序第 floor(q*(n-1)) 个观测值。\n"
            "`--by` 的 `@day/@week/@month/@quarter/@year/@hour/@weekday` 按 **Asia/Shanghai"
            " 自然日**落桶；`@len` 是正文长度分段（缺省边界 "
            + " / ".join(str(edge) for edge in BAND_EDGES) + "）。\n"
            "**只读**：report 模式打开库（不取锁、不写盘、不建空段）；跑两次结果逐条相同。"),
        epilog=(
            "例：mm-agg --store ./mm --by kind --measure count,p50:comment_count\n"
            "     mm-agg --store ./mm --kind user --measure p50:follower_count\n"
            "     mm-agg --store ./mm --by @year --measure count\n"
            "     mm-agg --store ./mm --since 2026-06-01 --until 2026-09-30 --by @month\n"
            "退出码：0 跑通（含 0 组）；3 参数不合规（列/维度不认识、基数闸、组数 > "
            f"{MAX_GROUPS}、非数值列做分位数）；1/2/4/5 库打不开/忙/损坏/版本不认识。"))
    p.add_argument("--store", required=True, metavar="DIR",
                   help="多模型库目录（只读：report 模式打开，不取锁、不写盘）")
    p.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    p.add_argument("--kind", action="append", nargs="+", default=None, metavar="KIND",
                   help=(f"吃哪些 kind 的行（可多值：`--kind answer pin` 与 "
                         f"`--kind answer --kind pin` 等价）。缺省 = "
                         f"{' / '.join(DEFAULT_KINDS)}；默认排除："
                         + "、".join(f"{kind}（{why}）" for kind, why in KIND_WHY.items())))
    p.add_argument("--since", default=None, metavar=_DATE_FORMAT,
                   help=f"起（含）：Asia/Shanghai 自然日，格式 {_DATE_FORMAT}")
    p.add_argument("--until", default=None, metavar=_DATE_FORMAT,
                   help=f"止（含）：Asia/Shanghai 自然日，格式 {_DATE_FORMAT}（那一整天都算）")
    p.add_argument("--by", action="append", nargs="+", default=None, metavar="DIM",
                   help=("分组维度，0..2 个（`--by kind,is_deleted` 与 `--by kind is_deleted` "
                         "等价）：列名，或 `kind`，或 "
                         + " / ".join(TIME_DIMS)
                         + "，或 `@len[:E1,E2,…]`。`*_id` 这类列在人读形态里换成名字。\n"
                         "**两个维度是一张交叉表**（组键 = 两个值，如「kind × 月份」），"
                         "不是'只取第一个'；`--top` 数的是**交叉后的组**。\n"
                         "⚠️ **PowerShell 里裸写 `@month` 会被 shell 吃掉**（它按 splatting "
                         "处理，变量不存在 ⇒ 这个参数直接消失，命令只收到前一维、**不报错**）："
                         "加引号写成 `'@month'`，或用逗号写法 `--by kind,@month`"))
    p.add_argument("--measure", action="append", default=None, metavar="M[,M…]",
                   help=("度量，至多 %d 个（缺省 `count`）：`count` / `sum:C` / `mean:C` / "
                         "`p50:C` / `p90:C` / `p99:C` / `min:C` / `max:C` / `uniq:C`。"
                         "除 count 外都只在**有值**的行上算" % MAX_MEASURES))
    # 缺省用 None（不是 DEFAULT_TOP）：**"给了 --top" 本身是一个判据**——
    # 它是高基数列唯一被允许的出口（B-6 的洛伦兹）。缺省值由 _validated_top 补。
    p.add_argument("--top", type=int, default=None, metavar="N",
                   help=(f"人读形态显示前 N 组（按计数降序；缺省 {DEFAULT_TOP}）；其余合成一行"
                         f"「其余 N 组 X 条」。`--json` 不受它裁剪"))
    p.add_argument("--json", action="store_true",
                   help="只输出一行 JSON（与默认形态同一份读数；**组里只给 id，不给标签**）")
    #: D-01 的制品口。`--from` 是**换成行源**（不是再加一个过滤），`--where` 先筛再分组。
    p.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                   help="`--from` 的制品是在更早一版上算的也认下"
                        "（与 `mm-relational --from` 同一语义）")
    p.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                   help="把一份制品换成**行源**：分组与度量都作用在它上面"
                        "（与 --since / --until 不能同时给；与 --workspace 一起给时"
                        "在行源上**再按区筛一次**）")
    p.add_argument("--workspace", default=None, metavar="WS_ID",
                   help="只在**区内的成员**上分组（按区的锚 `corpus_seq` 取那一版；"
                        "分母 = 区内成员在锚那一版的条数）。与 `mm-relational --workspace`"
                        "同一份取景口径")
    p.add_argument("--event", default=None, metavar="E-001",
                   help="只在**已签字事件**的成员上分组（T-12）：与 --workspace 取交；"
                        "与 --from 互斥（都是行源）。未知 / 候选 / 已撤回的号 ⇒ 3")
    p.add_argument("--where", default=None, metavar="谓词",
                   help="先过滤再分组（列名写 kind.列 或唯一的裸列名；`--from` 时按制品列判）")
    p.add_argument("--into", default=None, metavar="NAME",
                   help="把分组结果写成一个制品（组键成列；实体维度分组可回灌）")
    p.add_argument("--force", action="store_true", help="制品已存在时覆盖它")
    p.set_defaults(handler=_cmd_mm_agg)


# ---------------------------------------------------------------- 小工具


def _cli():
    """延迟 import `cli`：本模块由 `cli._build_parser()` 反向导入，模块级 import 会成环。"""
    from sentidb import cli

    return cli


def _shanghai():
    """展示层**唯一**的时区对象（`cli._SHANGHAI`，含"没有 tzdata 就退固定 +08:00"那条路）。"""
    return _cli()._SHANGHAI


def _fmt_time(seconds: float) -> str:
    """epoch 秒 → 带 +08:00 的本地时间（`cli._fmt_time`：全仓唯一的时间格式化口）。"""
    return _cli()._fmt_time(seconds)


# ---------------------------------------------------------------- 日期与时区


def _parse_day(text: str, *, option: str) -> date:
    """`YYYY-MM-DD` → `date`；读不出来 ⇒ `UsageError`（3）。

    只认自然日：这条命令问的是"哪几天"，写一个时刻会被读成"那一天"还是"那个瞬间"
    没有唯一答案，所以宁可拒收并说清格式。
    """
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise _cli().UsageError(
            f"{option} 只认自然日：{text!r} 读不出来（按 {TZ_NAME} 解释，"
            f"格式 {_DATE_FORMAT}，如 2026-03-12）") from None


def _day_start(day: date) -> float:
    """那一天的**上海时区零点**（epoch 秒）。时区对象只有一个来源：`cli._SHANGHAI`。"""
    return datetime(day.year, day.month, day.day, tzinfo=_shanghai()).timestamp()


def _day_bounds(since: str | None, until: str | None) -> tuple[float, float]:
    """`--since/--until` → `[lo, hi)` 两个 epoch 端点，按 **Asia/Shanghai 自然日**解释。

    **含首含尾**：`--until 2026-03-12` 指"12 号那一整天" ⇒ 上界是 13 号零点（不含）。

    ⚠️ 与 `mmcmd/events.py` 的 `_day_bounds` **同一套规则**，但是**另一份实现**：跨模块
    import 一个私有函数会让"同一套口径"变成"一处改坏、两处不知情"。正确的收口是把这份
    规则提到公共位置（例如 `sentidb/analysis.py`）再让所有命令委托——那一步不在本轮
    （本轮只许改本文件与它的测试）。所以这里把规则逐条写清，判据也按同一套断言：
    ① 只认 `YYYY-MM-DD`；② 按上海时区落端点；③ 含首含尾；④ 倒置**按天判**。

    `--since` 晚于 `--until` ⇒ `UsageError`（3）。只给一端时另一端是"不限"。

    ⚠️ **倒置要按"天"判，不能按算出来的端点判**：`--since 2026-03-13 --until 2026-03-12`
    的两个端点都是 `2026-03-13T00:00+08:00`（上界 = 12 号 + 一天），按端点判就等于
    "空窗口"——用户看到的是"这段时间没有数据"，而真正的原因是他把窗口写反了。
    """
    since_day = None if since is None else _parse_day(since, option="--since")
    until_day = None if until is None else _parse_day(until, option="--until")
    if since_day is not None and until_day is not None and since_day > until_day:
        raise _cli().UsageError(
            f"--since（{since}）晚于 --until（{until}）：按 {TZ_NAME} 自然日算，"
            f"窗口里没有任何一天（含首含尾时两端同一天是合法的）")
    lo = float("-inf") if since_day is None else _day_start(since_day)
    hi = float("inf") if until_day is None else _day_start(until_day) + _DAY
    return lo, hi


def _window_text(since: str | None, until: str | None, lo: float, hi: float) -> str:
    """时间窗的人话：两端都标明**哪个时区的哪一天**，并给出算出来的端点。"""
    if since is None and until is None:
        return "不限（全部时间）"
    head = f"{since or '最早'} ~ {until or '最新'}（{TZ_NAME} 自然日，含首含尾）"
    left = "不限" if since is None else _fmt_time(lo)
    right = "不限" if until is None else _fmt_time(hi)
    return f"{head} = [{left}, {right})"


def _timestamp_of(value) -> tuple[float | None, bool]:
    """`created_at` → `(epoch 秒, 是否看得懂)`。

    `None`（缺这一列 / 值是 null）与「看不懂」必须分开：前者是**没有时间**，后者是
    「有 created_at 但它不是秒级时间戳」——把它算成"没有时间"是在替数据撒谎。
    （与 `mm-events` 的 `_timestamp_of` 同一条规则，同样**不复用私有名**。）
    """
    if value is None:
        return None, True
    if isinstance(value, bool):              # bool 是 int 的子类，静默当 0/1 会造出 1970 年
        return None, False
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        try:
            seconds = float(value.strip())
        except ValueError:
            return None, False
    else:
        return None, False
    if not math.isfinite(seconds):
        return None, False
    return seconds, True


# ---------------------------------------------------------------- kind / 参数归一


def _flatten_kinds(requested) -> list[str] | None:
    """`--kind` 的两种写法归一成一份平表（与 `mm-events` 同一口径，**不**按逗号切）。"""
    if requested is None:
        return None
    flat: list[str] = []
    for item in requested:
        if isinstance(item, str):
            flat.append(item)
        else:
            flat.extend(item)
    return flat


def _selected_kinds(store, requested) -> tuple[str, ...]:
    """本次要吃哪些 kind，按**库的声明序**返回（不按用户敲的先后）。

    显式 `--kind` 里有库里没有的名字 ⇒ `UsageError`（3），消息里列出这个库有的是哪些。
    缺省集合是 `DEFAULT_KINDS`：库里没有的那几个静默不出现是对的——用户没有点名要它们，
    而"这个库没有 article"不是他写错了。
    """
    available = store.kinds()
    wanted_list = _flatten_kinds(requested)
    if wanted_list is None:
        return tuple(kind for kind in available if kind in DEFAULT_KINDS)
    unknown = [kind for kind in wanted_list if kind not in available]
    if unknown:
        raise _cli().UsageError(
            f"--kind {' / '.join(unknown)} 不是这个库的一类：{store.path} 里有 "
            f"{' / '.join(available)}（缺省只吃 {' / '.join(DEFAULT_KINDS)}；"
            f"默认排除：{'、'.join(KIND_WHY)}）")
    wanted = set(wanted_list)
    return tuple(kind for kind in available if kind in wanted)


def _flatten_tokens(requested) -> list[str]:
    """`--by` / `--measure` 的**逗号 + 多值**写法归一成一份平表。

    `--by kind,is_deleted`、`--by kind is_deleted`、`--by kind --by is_deleted` 三种写法
    都成立：只支持一种的代价是用户按 spec 写命令会被拒——那是把"参数能不能写"变成运气问题。

    ⚠️ **`@len:E1,E2,…` 里的逗号不是维度分隔符**：`--by @len:10,100` 是一个维度
    （边界 10/100），不是三个。所以 `@len:` 之后的**纯数字**片段会被接回去
    （`--by kind,@len:10,100` 也一样）。这条只对"紧跟在 `@len:` 后面的数字"生效，
    `--by @len,5` 里的 `5` 仍然是一个独立的维度（然后报"不认识"）。
    """
    if requested is None:
        return []
    flat: list[str] = []
    joining = False
    for item in requested:
        parts = [item] if isinstance(item, str) else list(item)
        for part in parts:
            for piece in str(part).split(","):
                piece = piece.strip()
                if not piece:
                    continue
                if joining and piece.isdigit():
                    flat[-1] = f"{flat[-1]},{piece}"
                    continue
                flat.append(piece)
                joining = piece.startswith("@len:")
    return flat


# ---------------------------------------------------------------- 分位数（floor 最近秩）
#
# 口径只有一份：`sentidb.numeric.py`（`rank_index()` 的 docstring 写着为什么是 `floor`
# 而不是 `.5` 进位）。本模块**不再自带公式**——`mm-profile` 读的是同一批观测值，两处各写
# 一遍就会给出同一个百分位的两个数（`[1,2,3,4]` 的 p50 曾经在这里是 2、在 profile 里是 3）。
# 下面的名字保留成薄包装：本模块的其他地方（`_Observations.quantile()`、`mm-agg` 的判据）
# 按这两个名字调用，少一层改名就少一次"改了一处、另一处不知情"。


def _rank_index(q: float, n: int) -> int:
    """`floor` 最近秩的下标（0 基）——**委托** `numeric.rank_index()`，公式不在这里。"""
    return numeric.rank_index(q, n)


def nearest_rank(values, q: float):
    """**floor 最近秩**：升序第 ⌊q × (n - 1)⌋ 个观测值（0 基）。**不插值、不取平均。**

    委托 `numeric.nearest_rank()`（空 ⇒ `None`；`q` 不在 `(0, 1]` ⇒ `ValueError`），
    公式只有那一处。`[1,2,3,4]` 上 p50 = **2**（插值 2.5 / `round` 3 都不采用）。
    """
    return numeric.nearest_rank(values, q)


class _Observations:
    """一组观测值的分位数读数，带**内存闸**（超过 `limit` ⇒ 退化为 64 个等宽桶）。

    为什么留取值列表而不是只留直方图：`floor` 最近秩要的是**真的第 k 个观测值**，从等宽桶
    反推出来的分位数是**近似**。近似可以做，但**不许静默**：退化之后 `approximated` 为真，
    输出层必须把那句「由 64 桶近似」打出来。
    """

    __slots__ = ("limit", "mode", "values", "order", "total", "low", "width", "counts",
                 "flat")

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.mode = "exact"            # exact / approx / flat
        self.values: list = []
        self.order: list | None = None  # 排序缓存（p50/p90/p99 只排一次）
        self.total = 0
        self.low = 0.0
        self.width = 0.0
        self.counts: list[int] | None = None
        self.flat = None

    def add(self, value) -> None:
        self.total += 1
        if self.mode == "exact":
            self.values.append(value)
            if len(self.values) > self.limit:
                self._bucketize()
        elif self.mode == "approx":
            self._bucket(value)
        elif value != self.flat:
            # flat 模式下所有**已收**的观测值都等于 `flat`（那是它被判定为 flat 的理由），
            # 所以"前面的 total-1 个都是 flat、这一个不同"是**完整**的多重集——可以据此
            # 重建直方图。不处理这一步的话，后面的不同值会被静默吞掉。
            self._unflatten(value)

    def _bucketize(self) -> None:
        """把已有的观测值搬进 64 个等宽桶；**全部相同**时是精确的（不标近似）。"""
        carried = self.values
        low, high = min(carried), max(carried)
        self.values = []
        self.order = None
        if high == low:
            self.mode = "flat"
            self.flat = low
            return
        self._start(low, high)
        for value in carried:
            self._bucket(value)

    def _unflatten(self, value) -> None:
        """flat 之后来了一个**不同**的值：按"前面全是 flat"重建直方图。"""
        carried = self.flat
        low, high = (carried, value) if carried <= value else (value, carried)
        count = self.total - 1
        self._start(low, high)
        self.counts[self._index(carried)] += count
        self._bucket(value)

    def _start(self, low, high) -> None:
        self.mode = "approx"
        self.low = low
        self.width = (high - low) / APPROX_BUCKETS
        self.counts = [0] * APPROX_BUCKETS

    def _index(self, value) -> int:
        if not self.width:
            return 0
        return min(max(int((value - self.low) / self.width), 0), APPROX_BUCKETS - 1)

    def _bucket(self, value) -> None:
        self.counts[self._index(value)] += 1

    @property
    def approximated(self) -> bool:
        return self.mode == "approx"

    def quantile(self, q: float):
        """`floor` 最近秩；近似模式下取**桶中点**（下界会系统性偏低，中点是对称的猜）。"""
        if self.mode == "flat":
            return self.flat
        if self.mode == "exact":
            if self.order is None:
                self.order = sorted(self.values)
            if not self.order:
                return None
            # 精确模式与 `nearest_rank()` 是**同一份实现**（对已排序表再 `sorted` 只是 O(n)）
            return nearest_rank(self.order, q)
        rank = _rank_index(q, self.total)
        seen = 0
        for index, count in enumerate(self.counts):
            if seen + count > rank:
                return self.low + (index + 0.5) * self.width
            seen += count
        return self.low + (APPROX_BUCKETS - 0.5) * self.width


# ---------------------------------------------------------------- 维度


class _NotNumeric(Exception):
    """把非数值喂进了数值度量（`sum/mean/min/max/p50/p90/p99`）。

    在折叠里当场抛、由 `_cmd_mm_agg` 换成 `UsageError`（3）：错误必须落在**参数**上
    （"这一列不是数值列"），而不是跑完一张全是 `—` 的表再让人猜。
    """

    def __init__(self, column: str, kind: str, value) -> None:
        super().__init__(column)
        self.column = column
        self.kind = kind
        self.value = value


@dataclass(frozen=True)
class _Dim:
    """一个分组维度：`spec`（用户原样写的）/ `form`（怎么算）/ `column` / `bands`。"""

    spec: str
    form: str                  # kind / column / day / week / month / quarter / year / hour / weekday / len
    column: str | None = None
    bands: tuple[int, ...] = ()

    @property
    def header(self) -> str:
        """表格的列名。`@len` 的**边界回显在表头**（否则读数不可复现）。"""
        if self.form == "len":
            return "@len(" + ",".join(str(edge) for edge in self.bands) + ")"
        return self.spec

    @property
    def ordered(self) -> bool:
        """这一维是不是**有方向的序列**（时间 / 长度分段 ⇒ 按桶升序，不按计数排队）。"""
        return self.form in ORDERED_FORMS

    @property
    def missing_text(self) -> str:
        if self.form in ("day", "week", "month", "quarter", "year", "hour", "weekday"):
            return "（无 created_at）"
        return "（该列没有值）"

    def key_of(self, kind: str, row: dict, seconds: float | None) -> tuple[bool, object]:
        """`(有值, 组键)`。组键必须可哈希、可比较、可进 JSON（时间维度用**标签串**）。"""
        if self.form == "kind":
            return True, kind
        if self.form == "len":
            length = _text_length(row)
            if length is None:
                return False, None
            return True, _band_index(length, self.bands)
        if self.form in ("day", "week", "month", "quarter", "year", "hour", "weekday"):
            if seconds is None:
                return False, None
            return True, _calendar_key(seconds, self.form)
        value = row.get(self.column) if self.column is not None else None
        return (value is not None), value

    def text(self, key, *, missing: bool = False) -> str:
        """人读的组名。缺值组要**说清缺的是什么**（「（无 created_at）」），不要一个空串。"""
        if missing or key is None:
            return self.missing_text
        if self.form == "len":
            return _band_label(self.bands, key)
        return str(key)

    def json_value(self, key, *, missing: bool = False):
        """`--json` 的组键：合成维度给**标签**，列维度给**原值**（`*_id` 就是 id）。"""
        if missing or key is None:
            return None
        if self.form == "len":
            return _band_label(self.bands, key)
        return key


def _calendar_key(seconds: float, form: str):
    """一个时刻落在哪个桶（键 = **标签**，字符串序恰好就是时间序：`2026-W09 < 2026-W10`）。"""
    moment = datetime.fromtimestamp(seconds, _shanghai())
    day = moment.date()
    if form == "day":
        return day.isoformat()
    if form == "week":
        iso = (day - timedelta(days=day.weekday())).isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if form == "month":
        return f"{day.year}-{day.month:02d}"
    if form == "quarter":
        return f"{day.year}-Q{(day.month - 1) // 3 + 1}"
    if form == "year":
        return f"{day.year}"
    if form == "hour":
        return moment.hour
    return day.isoweekday()                     # weekday：周一 = 1


def _text_length(row: dict) -> int | None:
    """正文长度：按 `LENGTH_COLUMNS` 找第一个非空文本（正文优先，标题在后）。"""
    for column in LENGTH_COLUMNS:
        value = row.get(column)
        if isinstance(value, str) and value.strip():
            return len(value.strip())
    return None


def _parse_bands(text: str) -> tuple[int, ...]:
    """`@len` / `@len:50,20,1000` → 分段边界（缺省 `BAND_EDGES`）。"""
    if text == "@len":
        return BAND_EDGES
    if not text.startswith("@len:"):
        raise _cli().UsageError(
            f"`@len` 的写法是 `@len` 或 `@len:E1,E2,…`（如 `@len:50,200,1000`）：收到 {text!r}")
    pieces = [piece.strip() for piece in text[len("@len:"):].split(",")]
    edges: list[int] = []
    for piece in pieces:
        if not piece:
            continue
        try:
            edge = int(piece)
        except ValueError:
            raise _cli().UsageError(
                f"`@len` 的边界必须是整数：{piece!r} 读不出来（如 `@len:50,200,1000`）") from None
        if edge < 1:
            raise _cli().UsageError(
                f"`@len` 的边界必须是 ≥1 的整数：收到 {edge}（0 会让第一段 [0,0) 永远是空段）")
        if edges and edge <= edges[-1]:
            raise _cli().UsageError(
                f"`@len` 的边界必须**严格递增**：{edges[-1]} 后面跟着 {edge}"
                f"（会把中间那一段变成空段）")
        edges.append(edge)
    if not edges:
        raise _cli().UsageError("`@len:` 后面没有边界：缺省是 "
                                + ",".join(str(edge) for edge in BAND_EDGES))
    return tuple(edges)


def _band_index(length: int, edges: tuple[int, ...]) -> int:
    """长度落在第几段（0 = `[0, E1)`，…，最后一段 = `[En, ∞)`）。"""
    index = 0
    for edge in edges:
        if length < edge:
            return index
        index += 1
    return index


def _band_label(edges: tuple[int, ...], index: int) -> str:
    low = 0 if index == 0 else edges[index - 1]
    if index >= len(edges):
        return f"[{low},∞)"
    return f"[{low},{edges[index]})"


def _bands_text(edges: tuple[int, ...]) -> str:
    return " / ".join(_band_label(edges, index) for index in range(len(edges) + 1))


def _columns_text(kinds: tuple[str, ...],
                  kind_columns: dict[str, tuple[str, ...]]) -> str:
    return "；".join(f"{kind}：{', '.join(kind_columns[kind])}" for kind in kinds)


def _special_dims_text() -> str:
    return " / ".join(TIME_DIMS + ("@len", "@len:E1,E2,…", "kind"))


def _parse_dim(text: str, *, kinds: tuple[str, ...],
               kind_columns: dict[str, tuple[str, ...]]) -> _Dim:
    """`--by` 的一个维度 → `_Dim`；不认识 ⇒ `UsageError`（3，消息给这个库的列）。"""
    if text == "kind":
        return _Dim(spec="kind", form="kind", column=None)
    if text == "@len" or text.startswith("@len:"):
        return _Dim(spec=text, form="len", column=None, bands=_parse_bands(text))
    if text in TIME_DIMS:
        lacking = [kind for kind in kinds if "created_at" not in kind_columns[kind]]
        if len(lacking) == len(kinds):
            raise _cli().UsageError(
                f"--by {text} 需要 created_at 这一列，而本次的 {' / '.join(kinds)} 里一列"
                f"都没有——时间维度只能用在有 created_at 的 kind 上"
                f"（这个库里各 kind 的列：{_columns_text(kinds, kind_columns)}）")
        if lacking:
            # 只选了一部分有 created_at 的 kind：让它们落进「（无 created_at）」组是**静默**
            # 地给出一个不含这些行的"时间序列"，读的人不会知道少了谁 ⇒ 当场拒收。
            raise _cli().UsageError(
                f"--by {text} 需要 created_at，而 {' / '.join(lacking)} 没有这一列："
                f"这些行会全部落进「（无 created_at）」组、时间序列里就不是全量了——"
                f"要用时间维度请只选有 created_at 的 kind（"
                f"{' / '.join(kind for kind in kinds if kind not in lacking)}）")
        return _Dim(spec=text, form=text[1:], column="created_at")
    if text.startswith("@"):
        raise _cli().UsageError(
            f"--by {text} 不是可用的特殊维度：只有 {_special_dims_text()}")
    if "." in text:                            # `answer.voteup_count` 这种带 kind 的写法
        kind_name, column = text.split(".", 1)
        if kind_name in kind_columns and column in kind_columns[kind_name]:
            raise _cli().UsageError(
                f"--by {text} 不接受「kind.列」的写法：维度是**跨 kind 的列名**，"
                f"要按 kind 分组请用 `--by kind,{column}`")
    owners = [kind for kind in kinds if text in kind_columns[kind]]
    if not owners:
        raise _cli().UsageError(
            f"--by {text} 不认识：本次 {' / '.join(kinds) or '（没有可用的 kind）'} 里没有"
            f"这一列。可用的特殊维度：{_special_dims_text()}；"
            f"各 kind 的列：{_columns_text(kinds, kind_columns)}")
    return _Dim(spec=text, form="column", column=text)


# ---------------------------------------------------------------- 度量


@dataclass(frozen=True)
class _Measure:
    """一个度量：`count`（不要列）或 `op:column`。"""

    name: str
    op: str
    column: str | None = None


def _parse_measures(tokens: list[str]) -> list[_Measure]:
    """`--measure` 的平表 → 度量列表；语法错 ⇒ `UsageError`（3）。"""
    if len(tokens) > MAX_MEASURES:
        raise _cli().UsageError(
            f"--measure 至多 {MAX_MEASURES} 个：收到 {len(tokens)} 个"
            f"（{'、'.join(tokens)}）——表宽是有代价的，{MAX_MEASURES} 个度量已经是上限")
    out: list[_Measure] = []
    seen: set[str] = set()
    for token in tokens:
        if token == "count":
            measure = _Measure(name="count", op="count", column=None)
        else:
            if ":" not in token:
                raise _cli().UsageError(
                    f"--measure {token} 不认识：写法是 `count` 或 `算子:列名`，"
                    f"算子是 {' / '.join(COLUMN_OPS)}（如 `p50:comment_count`；"
                    f"正文长度请用 `--by @len`）")
            op, column = token.split(":", 1)
            op, column = op.strip(), column.strip()
            if op not in COLUMN_OPS:
                raise _cli().UsageError(
                    f"--measure {token} 的算子 {op!r} 不认识：可用的是 "
                    f"{' / '.join(COLUMN_OPS)}（正文长度请用 `--by @len`）")
            if not column:
                raise _cli().UsageError(
                    f"--measure {token} 少了列名：写法是 `{op}:列名`（如 `{op}:voteup_count`）")
            measure = _Measure(name=f"{op}:{column}", op=op, column=column)
        if measure.name in seen:
            continue                             # 同一个度量写两遍：一次就够
        seen.add(measure.name)
        out.append(measure)
    return out or [_Measure(name="count", op="count", column=None)]


def _measure_columns(measures: list[_Measure]) -> list[str]:
    """本次要用到的**列**（去重、保持出现序）。`count` 不在里面——它不看任何列。"""
    columns: list[str] = []
    for measure in measures:
        if measure.column is not None and measure.column not in columns:
            columns.append(measure.column)
    return columns


def _validate_measure_schema(measures: list[_Measure], kinds: tuple[str, ...],
                             kind_columns: dict[str, tuple[str, ...]]) -> None:
    """度量用到的列必须在**至少一个**所选 kind 上存在；一个都没有 ⇒ `UsageError`（3）。

    「这一列在这类行上是空的」与「这一类行根本没有这一列」是两件事：前者是**数据**
    （行里全 `None`），后者是**形状**（schema 里没有）。两者都可以在表里如实打成
    `—（不可用：…）`；但**一个所选 kind 都没有这一列**就是参数写错了——那时候打一张全是
    `—` 的表等于让人以为"这个库没数据"。
    """
    for measure in measures:
        if measure.column is None:
            continue
        if any(measure.column in kind_columns[kind] for kind in kinds):
            continue
        detail = "；".join(f"{kind} 没有这一列" for kind in kinds)
        raise _cli().UsageError(
            f"--measure {measure.name} 的列 {measure.column!r} 在本次的 "
            f"{' / '.join(kinds)} 上都不存在（{detail}）——"
            f"各 kind 的列：{_columns_text(kinds, kind_columns)}")


# ---------------------------------------------------------------- 折叠累加器


@dataclass
class _ColumnAcc:
    """**一列在一个组里的账**：有值 / 缺失 / 零值 / 和 / 极值 / 分位数观测值 / 不同值。

    三个分母写死在这里：`n + missing` == 组内行数；`zeros ⊆ n`；`total/low/high` 只在
    数值列上累加。`zeros` 用 `value == 0`（`0.0` 与 `False` 都算），**不与缺失混**。
    """

    n: int = 0
    missing: int = 0
    zeros: int = 0
    total: float = 0.0
    low: object = None
    high: object = None
    observations: _Observations | None = None
    distinct: set | None = None

    def add(self, value, *, numeric: bool, quantile: bool, unique: bool,
            limit: int, column: str, kind: str) -> None:
        if value is None:
            self.missing += 1
            return
        if isinstance(value, bool):              # True/False 是 1/0，不是一个"种类"
            value = int(value)
        if numeric and not isinstance(value, (int, float)):
            raise _NotNumeric(column=column, kind=kind, value=value)
        self.n += 1
        if value == 0:
            self.zeros += 1
        if numeric:
            self.total += value
            if self.low is None or value < self.low:
                self.low = value
            if self.high is None or value > self.high:
                self.high = value
        if quantile:
            if self.observations is None:
                self.observations = _Observations(limit)
            self.observations.add(value)
        if unique:
            if self.distinct is None:
                self.distinct = set()
            self.distinct.add(value)

    @property
    def available(self) -> bool:
        return self.n > 0


@dataclass
class _Group:
    """一个分组：`key` 是各维度的组键元组；`columns` 是每一列的账。"""

    key: tuple
    count: int = 0
    kinds: dict[str, int] = field(default_factory=dict)
    columns: dict[str, _ColumnAcc] = field(default_factory=dict)

    @property
    def missing_dimension(self) -> bool:
        return any(value is None for value in self.key)


def _order_key(value):
    """把任意组键变成**可比较**的三元组（`None` 排最后，数值与字符串各占一档）。"""
    if value is None:
        return (3, 0.0, "")
    if isinstance(value, bool):
        return (0, float(value), "")
    if isinstance(value, (int, float)):
        return (0, float(value), "")
    return (2, 0.0, str(value))


def _sorted_groups(groups: list[_Group], dims: tuple[_Dim, ...]) -> list[_Group]:
    """组的顺序：**有序维度按桶升序、其余按计数降序**（同数按键升序，缺值组永远最后）。

    时间与长度分段是"有方向的序列"（按计数排队会把 2016 与 2026 并排），其余维度是
    "排名"（`--top` 的语义就是看头部）。这条规则印在输出里，不靠猜。
    """
    ordered = bool(dims) and all(dim.ordered for dim in dims)
    if ordered:
        return sorted(groups, key=lambda group: (group.missing_dimension,
                                                 tuple(_order_key(v) for v in group.key)))
    return sorted(groups, key=lambda group: (-group.count, group.missing_dimension,
                                             tuple(_order_key(v) for v in group.key)))


# ---------------------------------------------------------------- 折叠


@dataclass
class _Fold:
    """一趟折叠的累加器：**所有读数都在这一个对象里**（表和 `--json` 用同一份）。"""

    kinds: tuple[str, ...]
    dims: tuple[_Dim, ...]
    columns: tuple[str, ...]
    numeric: dict[str, bool]
    quantile: dict[str, bool]
    unique: dict[str, bool]
    limit: int
    lo: float
    hi: float
    windowed: bool

    rows: int = 0
    per_kind_rows: dict = field(default_factory=dict)
    outside: int = 0
    no_time_outside: int = 0
    candidates: int = 0
    authors: set = field(default_factory=set)
    per_kind_column_n: dict = field(default_factory=dict)
    dim_distinct: dict = field(default_factory=dict)
    vector_keys: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    totals: _Group = field(default_factory=lambda: _Group(key=()))
    dim_missing: int = 0

    def step(self, key, row: dict) -> "_Fold":
        kind = key.kind
        seconds, understood = _timestamp_of(row.get("created_at"))
        if self.windowed:
            if seconds is None:
                # 窗口里判不了"在不在"：**单独计数**，不静默并进"窗口外"
                self.outside += 1
                if not understood or row.get("created_at") is None:
                    self.no_time_outside += 1
                return self
            if not (self.lo <= seconds < self.hi):
                self.outside += 1
                return self
        self.rows += 1
        self.per_kind_rows[kind] = self.per_kind_rows.get(kind, 0) + 1
        # 事件候选：有向量 + 有看得懂的时间（`mm-events` 的候选口径，本次范围内现算）
        if key.has_vector and seconds is not None and key in self.vector_keys:
            self.candidates += 1
        author = row.get("author_id")
        if author is not None:
            self.authors.add(author)
        values = []
        missing = False
        for dim in self.dims:
            ok, value = dim.key_of(kind, row, seconds)
            if not ok:
                missing = True
            values.append(value)
            if dim.form == "column" and value is not None:
                bucket = self.dim_distinct.setdefault(dim.spec, set())
                if len(bucket) <= MAX_GROUPS:      # 数到 MAX_GROUPS+1 就够了（再多必然是闸）
                    bucket.add(value)
        group_key = tuple(values)
        group = self.groups.get(group_key)
        if group is None:
            group = _Group(key=group_key,
                           columns={column: _ColumnAcc() for column in self.columns})
            self.groups[group_key] = group
        group.count += 1
        group.kinds[kind] = group.kinds.get(kind, 0) + 1
        if missing:
            self.dim_missing += 1
        for column in self.columns:
            value = row.get(column)
            group.columns[column].add(
                value, numeric=self.numeric[column], quantile=self.quantile[column],
                unique=self.unique[column], limit=self.limit, column=column, kind=kind)
            if value is not None:
                slot = (kind, column)
                self.per_kind_column_n[slot] = self.per_kind_column_n.get(slot, 0) + 1
        return self


def _fold_state(kinds: tuple[str, ...], dims: tuple[_Dim, ...],
                measures: list[_Measure], *, lo: float, hi: float,
                windowed: bool) -> _Fold:
    """造一个空累加器（`_fold` 与 `_fold_result` 共用：两条路只差**行从哪来**）。"""
    columns = _measure_columns(measures)
    numeric = {column: any(measure.column == column
                           and measure.op in SCALAR_OPS + QUANTILE_OPS
                           for measure in measures) for column in columns}
    quantile = {column: any(measure.column == column and measure.op in QUANTILE_OPS
                            for measure in measures) for column in columns}
    unique = {column: any(measure.column == column and measure.op == "uniq"
                          for measure in measures) for column in columns}
    state = _Fold(kinds=kinds, dims=dims, columns=tuple(columns), numeric=numeric,
                  quantile=quantile, unique=unique, limit=QUANTILE_LIMIT,
                  lo=lo, hi=hi, windowed=windowed)
    state.totals = _Group(key=tuple(None for _ in dims),
                          columns={column: _ColumnAcc() for column in columns})
    return state


def _row_matches(row: dict, node, kind: str) -> bool:
    """在**一行**上求值（`relational.executor._matches` 的唯一调用点）。

    谓词里的字段先按这一类改写（`cli._rewrite_fields`：裸列名 → `kind.列`），再交给
    执行器那一个求值器——**不在这里写第二份比较逻辑**（与 `mm-relational --from`
    的 `_relational_matches` 同一口径）。
    """
    from sentidb.relational import executor as relational_executor

    return relational_executor._matches(row, _cli()._rewrite_fields(node, kind))


def _fold(store, kinds: tuple[str, ...], dims: tuple[_Dim, ...],
          measures: list[_Measure], *, lo: float, hi: float,
          windowed: bool, where_node=None, members=None, pin=None) -> _Fold:
    """**一趟**折叠：每个 kind 走一次 `store.fold()`，逐行喂同一个累加器。

    不 `all_rows()` 再 group by：那会把整表物化（`answer` 9.8 KB/行）。`fold()` 内部与
    `all_rows()` 用**同一处**读口与同一条墓碑判定（`_row_at` 返回 `{}` ⇒ 跳过），所以
    "折叠的数 == 手算的数"是可判定形态，不是口头约定。

    `where_node` 非 `None` 时**内存过滤**：`store.fold` 是推式回调，没有"跳过这一行"的
    口，所以这一条路退回 `all_rows()`（谓词过滤本来就要把行过一遍）。读数里必须写清
    `scanned = 活行数`——谓词拿不到索引区间。
    """
    state = _fold_state(kinds, dims, measures, lo=lo, hi=hi, windowed=windowed)
    # 候选判定要"这一行有没有向量"：`vector_live_rows()` 一次取全，之后每行一次字典查找
    # ——**不**在循环里逐行 `get_vector`（那会逐条解码，又把整表的向量读一遍）。
    state.vector_keys = store.vector_live_rows()
    for kind in kinds:
        if members is not None:
            # `--workspace`（T-02 / M2c）：行源换成"**区内的成员在锚那一版的行**"
            # （`cli._workspace_rows`，与 `mm-relational --workspace` 同一份取景口径）。
            # 这一条**不走** `store.fold()` 的推式回调：区最多 1000 键、逐个点查，
            # 而回调式折叠拿不到"只走这些键"的口子。代价写在 `_workspace_rows` 里。
            for key, row in _cli()._workspace_rows(store, kind, members, pin):
                if where_node is not None and not _row_matches(row, where_node, kind):
                    continue
                state.step(key, row)
            continue
        if where_node is None:
            store.fold(kind, init=state, step=lambda acc, key, row: acc.step(key, row))
            continue
        for key, row in store.all_rows(kind):
            if _row_matches(row, where_node, kind):
                state.step(key, row)
    return state


def _fold_result(store, result, kinds: tuple[str, ...], dims: tuple[_Dim, ...],
                 measures: list[_Measure], *, lo: float, hi: float,
                 windowed: bool, where_node=None, members=None) -> _Fold:
    """**行源是一份制品**（`--from`）：`result.to_pairs` 的每一行喂同一个累加器。

    与 `_fold` 的**唯一**差别是行从哪来；`_Fold.step` 一个字符都没改（它是纯回调）。
    两处必须一致的地方在这里兜住（`_reason_of` 的缺列、`vector_keys` 的候选口径），
    判据是 `test_folding_a_result_equals_folding_the_store`。
    """
    from sentidb import result as result_module

    state = _fold_state(kinds, dims, measures, lo=lo, hi=hi, windowed=windowed)
    # 候选口径仍用库的活向量表（它只服务"事件候选"那一行读数）。`GroupKey.has_vector`
    # 是 False ⇒ 分组表喂回来时候选数恒 0，**不报错**——那是对的，组不是内容。
    state.vector_keys = store.vector_live_rows()
    wanted = set(kinds)
    for key, row in result_module.to_pairs(result, kinds=wanted):
        if members is not None and (str(key.kind), str(key.src_id)) not in members:
            # `--from` + `--workspace`（T-02 交叉点①）：**行源是制品，区在它上面再筛一次**。
            # 制品的行身份是 `(kind, src_id)`（`Result.keys` 就是这两个），所以这一步只是
            # 一次集合判断，不读库、不解析行——与 `mm-relational --from` + `--where` 同理。
            continue
        if where_node is not None and not _row_matches(row, where_node, key.kind):
            continue
        state.step(key, row)
    return state


# ---------------------------------------------------------------- 合计组


def _merge_totals(groups: list[_Group], measures: list[_Measure],
                  dims: tuple[_Dim, ...]) -> _Group:
    """合计组：计数与列的**加法**部分由各组相加（精确），分位数/不同值不合并。

    加法可合并的量：`count`、`n`、`missing`、`zeros`、`sum`、`min`、`max`。
    `mean` 由（合并后的 sum / n）导出，仍然精确。**p50/p90/p99 与 uniq 不可合并**——
    输出层打「合计不合并」（`UNMERGEABLE_OPS`）。
    """
    totals = _Group(key=tuple(None for _ in dims),
                    columns={column: _ColumnAcc()
                             for measure in measures if measure.column is not None
                             for column in [measure.column]})
    for group in groups:
        totals.count += group.count
        for kind, count in group.kinds.items():
            totals.kinds[kind] = totals.kinds.get(kind, 0) + count
        for column, acc in group.columns.items():
            target = totals.columns.setdefault(column, _ColumnAcc())
            target.n += acc.n
            target.missing += acc.missing
            target.zeros += acc.zeros
            target.total += acc.total
            if acc.low is not None and (target.low is None or acc.low < target.low):
                target.low = acc.low
            if acc.high is not None and (target.high is None or acc.high > target.high):
                target.high = acc.high
    return totals


# ---------------------------------------------------------------- 读数结构


@dataclass
class _Reading:
    """一份完整的读数：**表和 `--json` 都从这一个对象出发**（同一个数不在两处各算一遍）。"""

    store_path: str
    kinds: tuple[str, ...]
    dims: tuple[_Dim, ...]
    measures: tuple[_Measure, ...]
    since: str | None
    until: str | None
    lo: float
    hi: float
    windowed: bool

    groups: list[_Group]                    # 已排序的**全部**组（人读按 top 截、JSON 全给）
    totals: _Group
    rows: int
    per_kind_rows: dict
    outside: int
    no_time_outside: int
    missing_dimension: int

    kind_columns: dict
    per_kind_column_n: dict
    library_rows: dict
    vector_rows: int
    candidates: int
    authors: set
    commits: tuple
    ingest_column: bool
    top: int
    where_text: str | None = None

    @property
    def shown(self) -> int:
        return min(self.top, len(self.groups))

    @property
    def omitted_groups(self) -> int:
        return max(0, len(self.groups) - self.top)

    @property
    def omitted_rows(self) -> int:
        return sum(group.count for group in self.groups[self.top:])


def _reading_of(store, kinds, dims, measures, state: _Fold, kind_columns, *,
                since, until, lo, hi, windowed, top: int,
                where_text: str | None = None) -> _Reading:
    groups = _sorted_groups(list(state.groups.values()), dims)
    totals = _merge_totals(groups, list(measures), dims)
    library_rows = {kind: store.live_rows(kind) for kind in store.kinds()}
    all_columns = {column for columns in kind_columns.values() for column in columns}
    return _Reading(
        store_path=str(store.path), kinds=kinds, dims=dims, measures=tuple(measures),
        since=since, until=until, lo=lo, hi=hi, windowed=windowed,
        groups=groups, totals=totals, rows=state.rows,
        per_kind_rows=dict(state.per_kind_rows), outside=state.outside,
        no_time_outside=state.no_time_outside, missing_dimension=state.dim_missing,
        kind_columns=kind_columns, per_kind_column_n=state.per_kind_column_n,
        library_rows=library_rows, vector_rows=len(store.vector_live_rows()),
        candidates=state.candidates, authors=set(state.authors),
        commits=_commit_reading(store),
        ingest_column=any(name in all_columns for name in INGEST_COLUMN_NAMES),
        top=top, where_text=where_text)


def _commit_reading(store) -> tuple[int, float]:
    """`(提交次数, 首尾相隔秒数)`——「一次性装载」这句话要能被算出来，不是写死的。

    只读 `commits.log` 的入库时间（与 `mm-stats --commits` 同一处 `committed_at`）。
    提交点是允许空洞的，所以跳过 `None`。
    """
    head = int(store.head)
    times: list[int] = []
    for seq in range(1, head + 1):
        at = store.committed_at(seq)
        if at is not None:
            times.append(int(at))
    if not times:
        return 0, 0.0
    return len(times), float(max(times) - min(times))


# ---------------------------------------------------------------- 单元格（表与 JSON 共用）


@dataclass(frozen=True)
class _Cell:
    """一个（组, 度量）的读数：值 + 可用性 + 不可用的理由 + 是否近似。"""

    value: object
    available: bool
    reason: str | None = None
    approximated: bool = False


def _reason_of(group: _Group, column: str, kinds: tuple[str, ...],
               kind_columns: dict, per_kind_column_n: dict) -> str:
    """**列不可用的三种理由**（三种完全不同的事，不许打成一个 0）：

    1. `这一类行没有这一列`：schema 里就没有（`pin.voteup_count`）；
    2. `这一列在这类行上全空`：列在，但这几类行里每一行都是 `None`（`article.voteup_count`）；
    3. `这一组里这一列全空`：列在、这一类也有值，只是**这一组**的每一行都缺。
    """
    contributing = [kind for kind, count in group.kinds.items() if count]
    if not contributing:
        contributing = list(kinds)
    # `--from` 一份 `origin="groups"` 的制品时，`group.kinds` 里是 `group`，它**不在**
    # `kind_columns` 里（那些是 schema 的声明 kind）⇒ 裸下标会 KeyError（traceback，
    # 不是 3）。缺列在这里就是一个空元组：语义是"这一类没有声明列"。
    lacking = [kind for kind in contributing
               if column not in kind_columns.get(kind, ())]
    if lacking and len(lacking) == len(contributing):
        return "这一类行没有这一列"
    if not any(per_kind_column_n.get((kind, column), 0) for kind in contributing):
        return "这一列在这类行上全空"
    return "这一组里这一列全空"


def _cell_of(reading: _Reading, group: _Group, measure: _Measure,
             *, total: bool = False) -> _Cell:
    """一个（组, 度量）的数字。**合计行只给可合并的算子**。"""
    if measure.op == "count":
        return _Cell(value=group.count, available=True)
    column = measure.column
    if total and measure.op in UNMERGEABLE_OPS:
        return _Cell(value=None, available=False, reason=f"合计不合并（{measure.op}）")
    acc = group.columns.get(column) if column else None
    if acc is None or not acc.available:
        return _Cell(value=None, available=False,
                     reason=(_reason_of(group, column, reading.kinds,
                                        reading.kind_columns,
                                        reading.per_kind_column_n)
                             if column else "这一行没有列"))
    if measure.op == "uniq":
        return _Cell(value=len(acc.distinct or ()), available=True)
    if measure.op == "sum":
        return _Cell(value=acc.total, available=True)
    if measure.op == "mean":
        return _Cell(value=acc.total / acc.n, available=True)
    if measure.op == "min":
        return _Cell(value=acc.low, available=True)
    if measure.op == "max":
        return _Cell(value=acc.high, available=True)
    approximated = bool(acc.observations is not None and acc.observations.approximated)
    return _Cell(value=acc.observations.quantile(QUANTILE_Q[measure.op]),
                 available=True, approximated=approximated)


def _approximations(reading: _Reading) -> dict[str, int]:
    """哪些度量在哪些组上被迫用了 64 桶近似（输出必须写出来，不静默）。"""
    counts: dict[str, int] = {}
    for group in reading.groups:
        for measure in reading.measures:
            cell = _cell_of(reading, group, measure)
            if cell.approximated:
                counts[measure.name] = counts.get(measure.name, 0) + 1
    return counts


# ---------------------------------------------------------------- 数值格式化


def _fmt_value(value) -> str:
    """一格数字：整数原样；小数留 1 位（`mean:like_count` = **73.7**）。

    `--json` 给原值，人读给 1 位小数：表格里 17 位有效数字既读不出来也挡别的列。
    四舍五入只发生在**展示**这一层。
    """
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.1f}"
    return str(value)


def _pct(share: float) -> str:
    return f"{share * 100:.1f}%"


# ---------------------------------------------------------------- 校验


def _validated_top(value: int | None) -> int:
    """`--top` 必须是 ≥1 的整数（`0` 不是"只显示表头"，是写错了）。"""
    if value is None:
        return DEFAULT_TOP
    if value < 1:
        raise _cli().UsageError(
            f"--top 必须为 ≥1 的整数：收到 {value}（要只看头部，也得有一个头的宽度）")
    return value


def _validated_dim_tokens(tokens: list[str]) -> list[str]:
    if len(tokens) > MAX_DIMS:
        raise _cli().UsageError(
            f"--by 至多 {MAX_DIMS} 个维度：收到 {len(tokens)} 个（{'、'.join(tokens)}）"
            f"——维度越多组数越碎，两级已经足够表达「谁 × 什么时候」")
    return tokens


def _raise_not_numeric(exc: _NotNumeric, measures: list[_Measure]):
    """非数值列喂进了数值度量 ⇒ `UsageError`（3），消息指出**哪些算子**要数字。"""
    ops = " / ".join(sorted({measure.op for measure in measures
                             if measure.column == exc.column
                             and measure.op in SCALAR_OPS + QUANTILE_OPS}))
    return _cli().UsageError(
        f"--measure {ops}:{exc.column}：{exc.column!r} 不是数值列"
        f"（{exc.kind} 的这一行是 {type(exc.value).__name__}：{str(exc.value)[:20]!r}）——"
        f"分位数 / 均值 / 求和 / 极值只对数值列有意义；正文长度请用 `--by @len`")


def _refuse_if_measure_unavailable(measures: list[_Measure], kinds: tuple[str, ...],
                                   kind_columns: dict, per_kind_column_n: dict,
                                   rows: int) -> None:
    """度量在**所有**所选 kind 上都没有一个非空值 ⇒ `UsageError`（3），三种理由分列。

    这不是"数据为空"的那种空：库里有行，只是这一列在所选 kind 上一个值都没有。把它做成
    一张全是 `—` 的表，读者看到的是"这些数不可用"，而真正的问题是"你选的 kind 里没有
    这一列的值"——消息里要说清是哪一种，并给出口。
    """
    if rows == 0:
        return                       # 0 行是"空库 / 空窗口"，另有契约（rc=0）
    for measure in measures:
        if measure.column is None:
            continue
        if any(per_kind_column_n.get((kind, measure.column), 0) for kind in kinds):
            continue
        detail = "；".join(
            f"{kind} " + ("没有这一列" if measure.column not in kind_columns[kind]
                          else "列在但全空")
            for kind in kinds)
        owners = [kind for kind in kinds if measure.column in kind_columns[kind]]
        hint = (f"这一列在 {' / '.join(owners)} 上**有定义**，但这一类行的值全是空的"
                f"（这是**数据**，不是写法）"
                if owners else "本次的 kind 里都没有这一列（换一个 kind 再试）")
        raise _cli().UsageError(
            f"--measure {measure.name}：列 {measure.column!r} 在本次的 "
            f"{' / '.join(kinds)} 上**没有任何一个值**（{detail}）——{hint}。"
            f"换一个有值的 kind 再试，或用 `count` 看行数")


def _refuse_if_too_many_groups(state: _Fold) -> None:
    """组数 > `MAX_GROUPS` ⇒ 3。**不截断后当全量**：截断的"合计"是错的。"""
    if len(state.groups) <= MAX_GROUPS:
        return
    raise _cli().UsageError(
        f"分组后 {len(state.groups)} 组（上限 {MAX_GROUPS}）：这一类行里几乎每一行都是"
        f"一个新的组值——下一步：`--top N` 只看头部（其余合成一行「其余 N 组 X 条」，"
        f"**数据不截断**）、换一个更粗的维度（如 `@year`）、或把这一列当**度量**用"
        f"（`--measure p50:列名` / `--by @len`）")


def _refuse_if_dim_has_no_shape(dims: tuple[_Dim, ...], state: _Fold,
                                 top: int | None = None) -> None:
    """**基数闸**：某个列维度 `n_distinct / 行数 > 0.5` ⇒ 3。

    这一列几乎每行一个值 ⇒ 分组没有意义（真库 `pin.body_text` 是 267/271），而"分组的结果"
    会是一张 267 行的表、每一行的计数都是 1——那不是分布，是**原值列表**。要分布请用
    `--measure`（分位数）或 `--by @len`（长度分段）。
    """
    if not state.rows:
        return
    if top is not None:
        # **--top N 明确要的是"头部 + 其余一行"**，不是把原值列表当分布。
        # 所以这一档放行：洛伦兹曲线（前 N 位作者占多少）就是靠它跑起来的（B-6）。
        return
    for dim in dims:
        if dim.form != "column":
            continue
        distinct = len(state.dim_distinct.get(dim.spec, ()))
        if not distinct:
            continue
        ratio = distinct / state.rows
        if ratio <= 0.5:
            continue
        more = f"（超过 {MAX_GROUPS} 个不同值时只数到那里）" if distinct > MAX_GROUPS else ""
        raise _cli().UsageError(
            f"--by {dim.spec}：这一列在 {state.rows} 行里有 {distinct}{more} 个不同值"
            f"（比率 {ratio:.2f} > 0.5）——**这一列几乎每行一个值，分组没有意义**。"
            f"要分布请用 `--measure p50:{dim.spec},p90:{dim.spec}`；"
            f"要按长度分组请用 `--by @len`")


# ---------------------------------------------------------------- 命令


def _entity_dim(dims: tuple[_Dim, ...]) -> _Dim | None:
    """**可按实体回灌**的分组：恰好一个列维度、且它是 `LABEL_TARGETS` 里的外键列。

    两个维度时组键是"谁 × 什么时候"的复合键，那不是任何一个实体的键 ⇒ 只能当
    `origin="groups"` 的派生表（D-01 主键契约的两档分法）。
    """
    if len(dims) != 1:
        return None
    dim = dims[0]
    if dim.form != "column" or dim.column not in LABEL_TARGETS:
        return None
    return dim


def _group_src_id(dims: tuple[_Dim, ...], group: _Group) -> tuple[str, str]:
    """非实体组的键：`("g:" + sha256(组键 JSON)[:12], 组键 JSON 文本)`。

    组键文本按**维度顺序**拼、`None` 写成 JSON `null`（不特殊处理——特殊处理就是
    第二套口径）。摘要只取前 12 位：它要能当一行身份用，不需要抗碰撞到密码学强度。
    """
    raw = [dim.json_value(value, missing=value is None)
           for dim, value in zip(dims, group.key)]
    text = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return f"g:{digest}", text


def _write_agg_artifact(args, store, reading: _Reading) -> tuple[object, int, int]:
    """`--into`：把**全部组**写成制品，返回 `(路径, 行数, 缺值组跳过数)`。

    ## 两档主键（D-01「主键契约」）

    * **实体维度分组**（`--by author_id` ⇒ `kind="user"`）：`src_id` 就是那个实体键，
      另带合成列 `subject_kind / subject_id`，`origin="rows"`——它**天然可回灌**
      （拿它当键集再查内容，或直接 `mm-relational --from`）。
    * **其余分组**（`kind` / `@day` / `@len` / 两维复合）：`kind="group"`、
      `src_id="g:<摘要>"`、合成列 `group_key`（组键的 JSON 文本），`origin="groups"`。

    列名就是维度名与度量名（`_Measure.name`）。它们不在 `schema.json` 里，所以按
    **这一份制品自己声明的合成列**写进 manifest——`result` 的列契约允许这样。
    缺值组：实体维度下"这一组没有那个实体"，**不写进制品**（写一个假 id 更坏），
    数字回给人读形态。
    """
    if getattr(args, "into", None) is None:
        return None, 0, 0
    from sentidb import result as result_module

    entity = _entity_dim(reading.dims)
    library_kinds = set(store.kinds())
    # `--from` 一份组表时 `reading.kinds` 里是 `"group"`——它不在库里，`columns_of` 会抛
    # `ValueError`。那一类的"声明列"就是空：组表的列全是这一份制品自己声明的。
    declared = {column for kind in reading.kinds if kind in library_kinds
                for column in store.columns_of(kind)}
    rows: list[dict] = []
    skipped = 0
    for group in reading.groups:
        row: dict = {}
        if entity is not None:
            if group.key[0] is None:
                skipped += 1
                continue
            kind = LABEL_TARGETS[entity.column]
            src_id = str(group.key[0])
            row["subject_kind"] = kind
            row["subject_id"] = src_id
            row["kind"] = kind
            row["src_id"] = src_id
        else:
            src_id, text = _group_src_id(reading.dims, group)
            row["kind"] = "group"
            row["src_id"] = src_id
            row["group_key"] = text
        for dim, value in zip(reading.dims, group.key):
            # 维度名撞身份列（`--by kind`）时不能覆盖 `kind`：那一格是**行身份**，
            # 一覆盖，这一组就从 `kind="group"` 变成 `kind="answer"`（`to_pairs` 会把它
            # 当成一条真实实体行）。维度值仍然留在行里，改叫 `group_kind`。
            name = f"group_{dim.spec}" if dim.spec in ("kind", "src_id") else dim.spec
            row[name] = dim.json_value(value, missing=value is None)
        for measure in reading.measures:
            row[measure.name] = _cell_of(reading, group, measure).value
        rows.append(row)
    # 一个制品只能有一个 origin：实体维度那条路全是实体行，非实体那条路全是组行。
    origin = "rows" if entity is not None else "groups"
    names: list[str] = []
    for row in rows:
        for name in row:
            if name not in ("kind", "src_id") and name not in names:
                names.append(name)
    columns = tuple(name for name in names if name in declared)
    synthetic = tuple(name for name in names if name not in declared)
    path = result_module.write_result(
        store, command="mm-agg", name=str(args.into), origin=origin, rows=rows,
        columns=columns, synthetic=synthetic,
        argv={"by": [dim.spec for dim in reading.dims],
              "measures": [measure.name for measure in reading.measures],
              "where": reading.where_text, "since": reading.since,
              "until": reading.until, "top": int(reading.top)},
        force=bool(getattr(args, "force", False)))
    _cli()._note_artifact(
        path, len(rows), json_mode=bool(getattr(args, "json", False)))
    return path, len(rows), skipped


def _cmd_mm_agg(args: "argparse.Namespace") -> int:
    """`mm-agg`：按维度分组、按度量算数，末尾打口径三行。"""
    cli = _cli()
    top = _validated_top(args.top)
    dim_tokens = _validated_dim_tokens(_flatten_tokens(args.by))
    measures = _parse_measures(_flatten_tokens(args.measure))
    windowed = args.since is not None or args.until is not None
    lo, hi = _day_bounds(args.since, args.until)
    from_name = getattr(args, "from_result", None)
    if from_name is not None and windowed:
        raise cli.UsageError(
            "`--from` 与 --since / --until 不能同时给：`--from` 是**换成行源**"
            "（这批行就是这一次的全部行），窗口是另一种取景，两个叠在一起说不清谁在筛谁")

    store = cli._open_mm_store(args, recover="report")
    try:
        # `--workspace`（T-02 / M2c）：只在**区内的成员**上分组；行按区的锚取那一版。
        # 交叉点①：`--from` 与 `--workspace` **允许同时给**——`--from` 给行源，区在行源上
        # 再筛一次（制品的行身份就是 `(kind, src_id)`，一步集合判断，不读库）。
        members, pin = cli._workspace_every(args)
        # --event（T-12）：**键集约束**，与 --workspace 同一个形状 ⇒ 一起给就是取交。
        # 与 --from 互斥（两个都是行源：一个给"这些行"，一个给"这些键"）。
        if getattr(args, "event", None) is not None:
            if from_name is not None:
                raise cli.UsageError(
                    "--event 与 --from 不能同时给：--from 是换成行源（这批行就是这次"
                    "的全部行），--event 是键集约束——两个叠在一起说不清谁在筛谁。"
                    "要在事件上分组，就用 --event；要在一份制品上分组，就用 --from")
            _scope = cli._event_scope(store, args.event)
            _event_members = _scope["members"]
            members = (_event_members if members is None
                       else members & _event_members)
        source_result = None
        if from_name is not None:
            from sentidb import result as result_module

            source_result = result_module.read_result(
                store, from_name, allow_stale=bool(args.allow_stale))
            # `--from` 时 kind 与列都**从制品来**（--kind 只做交集）：`kind="group"` 在
            # 库里根本不存在，拿 `store.kinds()` 校验它会退 3——而它正是合法的行源。
            available = source_result.kinds
            requested = _flatten_kinds(args.kind)
            if requested is not None:
                unknown = [kind for kind in requested if kind not in available]
                if unknown:
                    raise cli.UsageError(
                        f"--kind {' / '.join(unknown)} 不在这份制品里："
                        f"{source_result.name} 的 kind 是 {' / '.join(available) or '（空）'}")
                wanted = set(requested)
                kinds = tuple(kind for kind in available if kind in wanted)
            else:
                kinds = available
            artifact_columns = tuple(dict.fromkeys(
                (*source_result.columns, *source_result.synthetic)))
            kind_columns = {kind: artifact_columns for kind in kinds}
        else:
            kinds = _selected_kinds(store, args.kind)
            kind_columns = {kind: tuple(store.columns_of(kind)) for kind in kinds}
        # `group` 不是库里的 kind：`_reason_of` 的缺列守卫要能拿到一个空元组而不是 KeyError。
        kind_columns.setdefault("group", ())
        dims = tuple(_parse_dim(token, kinds=kinds, kind_columns=kind_columns)
                     for token in dim_tokens)
        _validate_measure_schema(measures, kinds, kind_columns)
        where_node = None
        if getattr(args, "where", None) is not None:
            where_node = cli._where_node(args.where, kinds, kind_columns)

        try:
            if source_result is not None:
                state = _fold_result(store, source_result, kinds, dims, measures,
                                     lo=lo, hi=hi, windowed=windowed,
                                     where_node=where_node, members=members)
            else:
                state = _fold(store, kinds, dims, measures, lo=lo, hi=hi,
                              windowed=windowed, where_node=where_node,
                              members=members, pin=pin)
        except _NotNumeric as exc:
            raise _raise_not_numeric(exc, measures) from None

        _refuse_if_measure_unavailable(measures, kinds, kind_columns,
                                       state.per_kind_column_n, state.rows)
        _refuse_if_too_many_groups(state)
        # 传 **raw** 值：--top 有缺省（人读只显示前 N 组），所以"给了它"才是放行的判据。
        _refuse_if_dim_has_no_shape(dims, state, args.top)
        reading = _reading_of(store, kinds, dims, measures, state, kind_columns,
                              since=args.since, until=args.until, lo=lo, hi=hi,
                              windowed=windowed, top=top,
                              where_text=getattr(args, "where", None))
        # `--into`：排在渲染与 `--json` 之前（写盘不该被 `--json` 短路）。
        _artifact, written, skipped = _write_agg_artifact(args, store, reading)
        if args.json:
            payload = _payload(reading)
            payload["source"] = (None if source_result is None
                                 else {"result": source_result.name,
                                       "rows": len(source_result.rows)})
            payload["artifact"] = (None if _artifact is None
                                   else {"path": str(_artifact), "rows": written,
                                         "skipped_missing_dimension": skipped})
            # `--json` ⇒ **只有** JSON（D-67）：`json.loads(stdout)` 必须整体可解析。
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
            return cli.EXIT_OK
        _render(reading, store)
        if members is not None:
            where = (f"观测 {cli._fmt_pinned_at(store, pin)}" if pin else "当前版")
            source = ("制品的行源再按区筛了一次" if source_result is not None
                      else "区内成员在那一版的条数就是分母")
            print(f"# 取景：工作区 {args.workspace}（{where}）；{source}")
        if skipped:
            print(f"# 制品：{skipped} 个缺值组（组键没有实体）**没有写进去**——"
                  "写一个假 id 比不写更坏；它们仍在上面的人读表里")
        return cli.EXIT_OK
    finally:
        store.close()


# ---------------------------------------------------------------- JSON


def _payload(reading: _Reading) -> dict:
    """`--json` 的整份读数（**组里只给 id，不给标签**：标签会变，id 不会）。"""
    users = reading.library_rows.get("user", 0)
    authors = len(reading.authors)

    def columns_of(group: _Group) -> dict:
        return {column: {"n": acc.n, "missing": acc.missing, "zeros": acc.zeros}
                for column, acc in group.columns.items()}

    def per_measure(group: _Group, *, total: bool = False) -> dict:
        out = {}
        for measure in reading.measures:
            cell = _cell_of(reading, group, measure, total=total)
            acc = group.columns.get(measure.column) if measure.column else None
            out[measure.name] = {
                "column": measure.column,
                "op": measure.op,
                "n": group.count if measure.op == "count" else (acc.n if acc else 0),
                "missing": 0 if measure.op == "count" else (
                    acc.missing if acc else group.count),
                "zeros": None if measure.op == "count" else (acc.zeros if acc else 0),
                "value": cell.value,
                "available": cell.available,
                "reason": cell.reason,
                "approximated": cell.approximated,
            }
        return out

    return {
        "store": reading.store_path,
        "kinds": list(reading.kinds),
        "since": reading.since,
        "until": reading.until,
        "timezone": TZ_NAME,
        "window": {
            "from": None if reading.since is None else reading.lo,
            "to": None if reading.until is None else reading.hi,
            "until_inclusive": True,
        },
        "by": [dim.spec for dim in reading.dims],
        "where": reading.where_text,
        "dimensions": [
            {"spec": dim.spec, "form": dim.form, "column": dim.column,
             "bands": list(dim.bands), "header": dim.header}
            for dim in reading.dims],
        "measures": [{"name": measure.name, "op": measure.op, "column": measure.column}
                     for measure in reading.measures],
        "rows": reading.rows,
        "outside_window": reading.outside,
        "no_time_outside_window": reading.no_time_outside,
        "missing_dimension": reading.missing_dimension,
        "counts_by_kind": dict(reading.per_kind_rows),
        "groups": [
            {
                "key": {dim.spec: dim.json_value(value, missing=value is None)
                        for dim, value in zip(reading.dims, group.key)},
                "count": group.count,
                "share": (group.count / reading.rows) if reading.rows else 0.0,
                "counts_by_kind": dict(group.kinds),
                "columns": columns_of(group),
                "per_measure": per_measure(group),
            }
            for group in reading.groups
        ],
        "total": {
            "count": reading.totals.count,
            "share": 1.0 if reading.rows else 0.0,
            "columns": columns_of(reading.totals),
            "per_measure": per_measure(reading.totals, total=True),
        },
        "top": reading.top,
        "shown": reading.shown,
        "omitted_groups": reading.omitted_groups,
        "omitted_rows": reading.omitted_rows,
        "denominator": {
            "rows": reading.rows,
            "kinds": dict(reading.per_kind_rows),
            "entity_rows": sum(reading.library_rows.values()),
            "content_rows": sum(reading.library_rows.get(kind, 0)
                                for kind in DEFAULT_KINDS),
            "vector_rows": reading.vector_rows,
            "user_rows": users,
            "candidate_rows": reading.candidates,
        },
        "sampling": {
            "authors": authors,
            "users": users,
            "authors_share_of_users": (authors / users) if users else None,
            "commits": reading.commits[0],
            "commit_span_seconds": reading.commits[1],
            "single_load": bool(reading.commits[1] <= 3600),
            "ingest_column": reading.ingest_column,
        },
        "approximated": _approximations(reading),
    }


# ---------------------------------------------------------------- 人读形态


def _labels_for(dim: _Dim, values: list, store, *, limit: int) -> dict:
    """把 `*_id` 这类维度的组键解析成名字（**人读形态专属**，JSON 里没有标签）。

    取不到就原样给 id（"标签取不到"不是失败）；组数超过 `limit` 时整列不解析，并由调用方
    打一行说明——**不静默**。
    """
    target = LABEL_TARGETS.get(dim.column or "")
    if target is None or len(values) > limit:
        return {}
    from sentidb.identity import EntityKey

    out: dict = {}
    for value in values:
        if value is None or value in out:
            continue
        try:
            row = store.get_row(EntityKey(target, value))
        except (ValueError, KeyError, TypeError):
            row = None
        if not row:
            continue
        for column in LABEL_COLUMNS:
            text = row.get(column)
            if isinstance(text, str) and text.strip():
                out[value] = " ".join(text.split())[:40]
                break
    return out


def _render(reading: _Reading, store) -> None:
    """人读形态：抬头 + 表 + 长尾行 + 口径三行。所有数字与 `--json` 同源。"""
    cli = _cli()
    print(f"库路径：{reading.store_path}")
    print(f"口径：窗口 {_window_text(reading.since, reading.until, reading.lo, reading.hi)}"
          f"｜时区 {TZ_NAME}｜kind = {' / '.join(reading.kinds) or '（空）'}"
          f"｜样本 = {'窗口内的活行' if reading.windowed else '活行'}")
    print("读数：count 的分母 = 组内行数；其余度量只在**有值**的行上算"
          "（缺失不进、零值进）；分位数是 floor 最近秩（不插值）")
    ordered = bool(reading.dims) and all(dim.ordered for dim in reading.dims)
    print("排序：" + ("按桶升序（时间/长度分段是一条有方向的序列）"
                     if ordered else "计数降序（同数按键升序；缺值组最后）"))
    if reading.where_text is not None:
        print(f"过滤：`{reading.where_text}`（**先全表过一遍谓词再分组**；"
              f"scanned = {reading.rows} 行——谓词拿不到索引区间）")
    if reading.windowed:
        print(f"窗口内 {reading.rows} 条 / 窗口外 {reading.outside} 条"
              + ("" if not reading.no_time_outside
                 else f"（其中没有 created_at 的 {reading.no_time_outside} 条）"))
    if reading.missing_dimension:
        print(f"维度取不到值的行：{reading.missing_dimension} 条（进了「缺值组」，没有被丢掉）")
    if not reading.rows:
        _render_empty(reading)
        return

    labels = {}
    for index, dim in enumerate(reading.dims):
        if dim.form == "column":
            values = [group.key[index] for group in reading.groups]
            resolved = _labels_for(dim, values, store, limit=LABEL_LIMIT)
            if resolved:
                labels[index] = resolved
    _render_table(reading, labels)
    print()
    tail = f"其余 {reading.omitted_groups} 组"
    if reading.omitted_groups:
        tail += f" {reading.omitted_rows} 条"
    print(tail + "。")
    _render_footer(reading, labels)


def _render_empty(reading: _Reading) -> None:
    """0 行：**不是错误**。要说清"为什么没有"与"下一步做什么"。"""
    print()
    if reading.windowed:
        print(f"窗口内 0 条 / 窗口外 {reading.outside} 条：这个时间窗里没有可分组的内容。")
        print("下一步：放宽 `--since` / `--until`，或换 `--kind`。")
        return
    print(f"这个库里还没有可分组的内容（默认只看 {' / '.join(DEFAULT_KINDS)}）；"
          f"本次选的是 {' / '.join(reading.kinds) or '（空）'}")
    print("下一步：`mm-import` 装库，或 `mm-corpus-add` 入一条内容")
    print("要换实体类型用 `--kind`（如 `--kind user --measure p50:follower_count`）")


def _render_table(reading: _Reading, labels: dict) -> None:
    """固定 8 列表头：组 / 计数 / 占比 / 有值 / 缺失 / 零值 / 度量…。"""
    cli = _cli()
    columns = _measure_columns(list(reading.measures))
    labeled = len(columns) > 1
    headers: list[str] = [dim.header for dim in reading.dims] or ["组"]
    headers += ["计数", "占比"]
    for column in columns:
        if labeled:
            headers += [f"有值:{column}", f"缺失:{column}", f"零值:{column}"]
        else:
            headers += ["有值", "缺失", "零值"]
    value_measures = [measure for measure in reading.measures if measure.op != "count"]
    headers += [measure.name for measure in value_measures]

    rows = [_row_cells(reading, group, columns, labels)
            for group in reading.groups[:reading.top]]
    if len(reading.groups) >= 2:                # 只有一组时「合计」只是同一行抄两遍
        rows.append(_row_cells(reading, reading.totals, columns, labels, total=True))
    for line in cli._table(headers, rows):
        print(line)


def _row_cells(reading: _Reading, group: _Group, columns: list[str], labels: dict,
               *, total: bool = False) -> list[str]:
    """一行：组名 / 计数 / 占比 / 每列的三态 / 每个度量的值（不可用 ⇒ `—（不可用：理由）`）。"""
    cells: list[str] = []
    if reading.dims:
        for index, dim in enumerate(reading.dims):
            value = group.key[index]
            if total:
                cells.append("合计" if index == 0 else "")
                continue
            resolved = labels.get(index, {}).get(value)
            cells.append(resolved if resolved else dim.text(value, missing=value is None))
    else:
        cells.append("合计" if total else "全部")
    cells.append(str(group.count))
    cells.append(_pct(group.count / reading.rows if reading.rows else 0.0))
    for column in columns:
        acc = group.columns.get(column)
        if acc is None:                          # 合计组在没有观测的列上：全部算缺失
            cells += ["0", str(group.count), "0"]
        else:
            cells += [str(acc.n), str(acc.missing), str(acc.zeros)]
    for measure in reading.measures:
        if measure.op == "count":
            continue
        cell = _cell_of(reading, group, measure, total=total)
        if cell.available and cell.value is not None:
            cells.append(_fmt_value(cell.value))
        else:
            cells.append(f"—（不可用：{cell.reason}）")
    return cells


def _render_footer(reading: _Reading, labels: dict) -> None:
    """**口径三行**（+ 一行总体）：三个数全部现算，不是写死的字符串。"""
    entity_rows = sum(reading.library_rows.values())
    content_rows = sum(reading.library_rows.get(kind, 0) for kind in DEFAULT_KINDS)
    users = reading.library_rows.get("user", 0)
    parts = " + ".join(f"{kind} {reading.per_kind_rows.get(kind, 0)}"
                       for kind in reading.kinds) or "（没有 kind）"
    selected_live = sum(reading.library_rows.get(kind, 0) for kind in reading.kinds)
    if reading.windowed:
        print(f"# 分母：{reading.rows} = 窗口内 {(' / '.join(reading.kinds))} 的活行"
              f"（{parts}）；这些 kind 全库共 {selected_live} 条活行"
              f"（不是 {entity_rows} 实体行、不是 {reading.vector_rows} 向量行）")
    else:
        print(f"# 分母：{reading.rows} = {parts} 的活行"
              f"（不是 {entity_rows} 实体行、不是 {reading.vector_rows} 向量行）")
    others = " + ".join(f"{kind} {count}" for kind, count in reading.library_rows.items()
                        if kind not in DEFAULT_KINDS and kind != "user")
    print(f"# 总体：实体行 {entity_rows} = 内容行 {content_rows}"
          f"（{' / '.join(DEFAULT_KINDS)}） + 用户 {users}"
          + (f" + {others}" if others else "") + "；"
          f"向量行 {reading.vector_rows}（另一条轴：内容行可以没有向量）；"
          f"事件候选 {reading.candidates} 条 = 本次这些行里同时有向量与 created_at 的")
    print("# 抽样：" + _sampling_text(reading))
    print("# 缺失：" + _missing_text(reading))
    for dim in reading.dims:
        if dim.form == "len":
            print(f"# 分段：@len 的边界 = {' / '.join(str(edge) for edge in dim.bands)}"
                  f"（{_bands_text(dim.bands)}）；长度取 LENGTH_COLUMNS 里第一个非空文本")
    if len(reading.groups) >= 2 and any(measure.op in UNMERGEABLE_OPS
                                        for measure in reading.measures):
        ops = " / ".join(sorted({measure.op for measure in reading.measures
                                 if measure.op in UNMERGEABLE_OPS}))
        print(f"# 合计：{ops} 不能由各组相加得到，所以合计行不给它们"
              f"（去掉 --by 就是同一份数据的精确合并读数）")
    approximations = _approximations(reading)
    if approximations:
        notes = "、".join(f"{name}（{count} 组）"
                         for name, count in sorted(approximations.items()))
        print(f"# 近似：{notes} 由 {APPROX_BUCKETS} 桶近似（组内 n > {QUANTILE_LIMIT}）"
              f"——那不是精确分位数")
    if reading.dims:
        labelable = [dim for dim in reading.dims
                     if dim.form == "column" and dim.column in LABEL_TARGETS]
        if labelable and labels:
            print(f"# 标签：人读形态把 {' / '.join(dim.spec for dim in labelable)} 换成了"
                  f"名字/标题（`--json` 里只有 id；标签取不到时打 id）")
        elif labelable and len(reading.groups) > LABEL_LIMIT:
            print(f"# 标签：这一份有 {len(reading.groups)} 组（> {LABEL_LIMIT}），"
                  f"不做标签解析，直接给 id")
    print("# 机器可读形态加 --json（同一份读数；组里只给 id，不给标签）")


def _sampling_text(reading: _Reading) -> str:
    """「28 个作者（占 1139 个用户 2.5%）；2 次提交相隔 0.1 分钟 ⇒ 一次性装载」——全部现算。"""
    users = reading.library_rows.get("user", 0)
    authors = len(reading.authors)
    if reading.kinds and all("author_id" not in reading.kind_columns[kind]
                             for kind in reading.kinds):
        head = (f"作者数不可用（本次 {' / '.join(reading.kinds)} 没有 author_id 列）；"
                f"用户 {users} 个")
    else:
        share = f"{authors / users * 100:.1f}%" if users else "—（库里没有 user）"
        head = f"{authors} 个作者（占 {users} 个用户 {share}）"
    count, span = reading.commits
    if count <= 1:
        commit_part = f"{count} 次提交（库里只有一笔，没有「采集批次」可分）"
    else:
        commit_part = f"{count} 次提交首尾相隔 {span / 60:.1f} 分钟"
        commit_part += " ⇒ 一次性装载" if span <= 3600 else " ⇒ 分多批写入"
    ingest = ("行里**有**「采集时间」这一类列（能区分「发布于 X」与「哪一天入库」）"
              if reading.ingest_column else
              "行里没有「采集时间」这一列（created_at 是内容自己的时间，不是入库时间）")
    return f"{head}；{commit_part}，{ingest}"


def _missing_text(reading: _Reading) -> str:
    """「缺失不进分母、零值进分母」+ 本次的实测账（有列度量时给每列的三态合计）。"""
    rule = "缺失不进分母、零值进分母；每行的「有值/缺失/零值」三列就是它的账"
    columns = _measure_columns(list(reading.measures))
    if not columns:
        return rule + "（本次只有 count，没有列度量，所以不打这三列）"
    parts = []
    for column in columns:
        acc = reading.totals.columns.get(column)
        if acc is None:
            continue
        parts.append(f"{column} 有值 {acc.n} / 缺失 {acc.missing} / 零值 {acc.zeros}")
    return rule + "；本次 " + "；".join(parts)
