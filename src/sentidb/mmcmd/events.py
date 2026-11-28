# mm-events / mm-timeline：事件层（聚类 + 时间线）。spec: docs/superpowers/specs/migration/05-events.md
"""`mm-events` / `mm-timeline`：在**已存向量**上算"话题聚成几个事件"，再排时间线。

## 三条契约（spec §2 的 T2 / T3 / T4，已定案，不在实现里再讨论）

* **T2 默认只吃 `answer` / `article` / `pin`**。`--kind` 可覆盖（可多值）。默认排除
  `user`（人不是内容：它的行里没有正文）、`question`（它是 `answer` 的容器，重复计入会让
  同一个话题算两次）、`comment`（短、噪声大，且默认 schema 里常常没有）。排除理由写在
  `KIND_WHY` 里、错误消息里也带得出来——不是默契。
* **T3 多版本实体用最新活版本的向量**，输出里带 `version_seq`（`history_of` 里那一版的
  `seq`，与 `mm-history` / `mm-version` 的 `version_seq` 同一个口径），让"用的哪一版"可见。
  `store.get_vector(key)` 本身就是**活行**那一条 ⇒ 向量与 `version_seq` 来自同一版；
  显示成 `kind/src_id@vN`，取不到版本时写 `@v?`（**不编一个数**）。
* **T4 不落库**。纯派生，每次重放。落库就有第二份真相，与 "`commit.json` 是唯一提交点"
  冲突。可判定表述是 E-1：同一份库跑两次，事件数与每个事件的成员集合逐条相同。
  `--into NAME` 只把这一次的成员写成一个**制品文件**（`<store>/.results/`），
  不写库、不动提交点、不建段——它服务的是 D-01 的"结果即制品"，不是第二条提交点。

## 聚类：语义相似度图 + 连通分量（D-88；不是 CF-tree）

`--similarity`（默认 **0.72**）的含义是**两条内容的语义相似度 ≥ 它就算同一个事件**：
把候选两两算余弦、相似度达标就连一条边，最后取**连通分量**（Union-Find）。所以一个事件可以
装下"链式相关"的内容（A~B 像、B~C 像 ⇒ A 与 C 同组），这正是"话题"与"近似重复"的差别。

**为什么不用 `EventEngine`（BIRCH / CF-tree）**（实测的根因，不是口味）：既有实现在单位
长度的 bge 向量上把 `--threshold` 当 **CF 半径**用，而半径 r 等价于要求 `cos ≥ 1 - r²/2`。
真库 532 条实测：**默认 r=0.5** ⇒ 要 `cos ≥ 0.875`、切成 508 个事件、多成员只有 10 组（只有
近乎同文的句子能聚，用户看到的就是这个）；r=0.8~0.85 ⇒ 三组话题**确实**成形（r=0.85 时
灯具 24 条、虚拟卡 17 条、制氧机 13 条）；r=1.0 ⇒ 最大簇 55 条里只有 47% 是灯（糊了）；
r=1.2 ⇒ **1 个事件，532 条全并**。

⇒ 准确的说法是"**可用窗口很窄、又没写在任何地方**"，不是"引擎分不开话题"：默认值 0.5 落在
窗口外面；而半径是**簇直径**判据（不是两两语义阈值）⇒ 同一个 r 对大簇严、对小簇松，"我要
0.72 的语义相似度"没法用它表达；纯度还不单调（r=0.85→0.9 时灯具簇从 83% 掉到 68%）。
既有的两处缺陷也在这里：页面写"越大越严"而半径越大越**松**；CLI 把 `--threshold` 限在
`(0,1]`，而单位向量的半径能到 2。完整读数在 spec §4.1。

**规模闸**：候选 > `MAX_GRAPH_CANDIDATES`（5000）⇒ **3**，且**在算相似度之前**返回。
O(n²) 是这条实现的真实上限（532 条 = 141,246 对、实测 ~1.4 s；50,000 条 = 12.5 亿对）。
**不做**"只比前 N 条"或"随机抽样"这类静默降级——那样给出的划分看起来正常、实际是错的。

## 只读（README §3.3）

两个命令都**只读**：开库走 `cli._open_mm_store(args, recover="report")`——不取目录锁、
不探维、不建段。`recover="report"` 的 `_AbsentRowSegment` 让"读一个从来没有行段的 kind"
不写出 0 字节文件，因此"跑前跑后库目录文件集合不变"是**成立**的，而不是靠"代码里没写
`put`"。

代价如实登记：report 模式不取锁，所以**它不会报"库忙"（2）**——report 的契约是"一个
字节都不写"，取锁会写下 `LOCK` 的持有者记录；它要能读一个正被写进程占着的库来诊断。
`mm-stats` 用"正常句柄拿读数 + report 句柄采统计"两趟，是因为它要报忙；这两条命令
不是运维命令，不需要那一趟。

## 可重放：显式排序 + **与输入顺序无关**的分组

候选先按 `(created_at, kind, src_id 文本)` 排序再进聚类：行段的行号顺序在 `compact` /
`rebuild` 之后会变，所以候选顺序必须**由数据自身**决定。`src_id` 的文本形式只当**并列时
的定序键**（同一秒、同一 kind 的两条要有确定的先后），不参与任何语义判断。

分组本身比排序更强：连通分量是**图的属性**，与"先连哪条边"无关（Union-Find 的根永远取
组内最小下标 ⇒ 组号也稳定）。E-N3 用一条 1~2=0.8、2~3=0.8、1~3=0.28 的链钉住这一点：
打乱输入顺序、或者把同一批数据按**相反的插入顺序**装进另一个库，分组逐组相同。

**不驱动 `sweep()`**：归档与合并是**生命周期**动作（`cooldown` / `merge_distance` 决定的），
而本命令要回答的是"这批向量按 `--similarity` 切出来是什么样"。`sweep(now)` 的 `now` 是
**调用方给的时刻**——一旦引入它，"同一份库跑两次"要么得把 `now` 钉成数据里的某个值，
要么就变成"墙钟进了结果"，那时 T4 的可判定表述就不成立了。事件划分因此**只由
`--similarity` 与候选集合决定**，本次用的阈值原样回显（用户能看到自己跑的是哪一档）。

## `--threshold` 是隐藏别名（改名不改老脚本）

参数从 `--threshold` 改名为 `--similarity`，**语义也变了**（CF 半径 → 余弦相似度）：
旧名在 `(0,1]` 里越小越松、新名越小越松**也是**这样，但坐标系不同（旧的 r=0.5 等价于
`cos ≥ 0.875`），所以同一个数在两个名字下给出的划分**不一样**。旧名保留是为了老脚本不断，
命中时在 **stderr** 打一行「`--threshold` 已改名 `--similarity`，语义也变了」——不写进
stdout，否则 `--json` 之外的人读输出会多出一行噪音。

## 跳过必须计数（不许静默丢）

缺向量 / 缺 `created_at` / `created_at` 不是秒级时间戳 / 只有向量没有行（取不到
`created_at`）——四类都**逐类计数并打印**。静默丢会让"事件为什么不包含这条"永远查不出来，
而输出看起来一切正常。

## 退出码

跑通（**即使 0 个事件**）⇒ 0；`--since` 比 `--until` 晚 / `--similarity` 不在 (0,1] /
候选 > 5000（O(n²) 规模闸）/ `--kind` 不存在 / `--bucket` 不认识 / `--limit` < 1 /
日期写得不是 `YYYY-MM-DD` ⇒ 3（`cli.UsageError`，参数不合规属这一档，README §3.2）。
库打不开 / 忙 / 损坏 / 版本不认识由 `main()` 的既有映射给 1 / 2 / 4 / 5。
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from operator import mul
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - 只为类型检查/文档；运行期不 import
    import argparse

    from sentidb.identity import EntityKey

#: T2 的默认 kind 集合（**默认**，`--kind` 可覆盖）。
DEFAULT_KINDS: tuple[str, ...] = ("answer", "article", "pin")

#: 默认排除的 kind 及理由——写在这里是因为它要能**出现在输出/错误消息里**，
#: 而不是只活在一段注释里（"可覆盖，且排除理由是写下来的，不是默契"）。
KIND_WHY: dict[str, str] = {
    "user": "人不是内容（行里没有正文）",
    "question": "它是 answer 的容器，重复计入会让同一个话题算两次",
    "comment": "短、噪声大，且默认 schema 里常常没有",
}

#: 取摘要时按顺序尝试的文本列（`user` 没有正文，退到 name / headline）。
TEXT_COLUMNS: tuple[str, ...] = ("title", "body_text", "excerpt", "name", "headline",
                                 "body_html")

#: 时间线的分桶粒度。`--bucket` 的取值就是这两个（argparse 的 choices 给 3）。
BUCKETS: tuple[str, ...] = ("day", "week")

#: 计数条的最大方块数与方块字符（**不引外部库**：量级用一个字符重复就能表达）。
BAR_WIDTH = 12
BAR_CHAR = "▇"

#: 两条命令的默认 `--limit`（事件条数 / 明细条数）。`--json` **不受**它裁剪。
DEFAULT_LIMIT = 20

#: 默认的语义相似度阈值（D-88）。0.72 是真库 532 条上"话题事件"该有的样子：
#: 组 420 / 最大 22 条（灯具 22 条、虚拟卡 17 条、制氧机 13 条各成一组）。
#: 0.85 只聚近似重复（组 498 / 最大 12）；0.65 会把相关话题并进来（组 327 / 最大 32）。
DEFAULT_SIMILARITY = 0.72

#: 相似度阈值的**唯一一句解释**（输出与 `--help` 共用一份，方向写死在这里）。
SIMILARITY_NOTE = "越大越严：0.85 只聚近似重复，0.65 会把相关话题并进来"

#: 规模闸：候选超过这个数就退 3。O(n²) 的相似度图在 5000 条上是 1250 万对（~2 分钟），
#: 5 万条是 12.5 亿对（几小时）——**不降级**，直接拒绝并说清下一步（等 v2 的 ANN）。
MAX_GRAPH_CANDIDATES = 5000

#: 展示层唯一时区的名字（取值本身来自 `cli._SHANGHAI`，这里只用于文案）。
TZ_NAME = "Asia/Shanghai"

#: `--since` / `--until` 只认自然日：这两个命令问的是"哪几天"，不是一个时刻。
_DATE_FORMAT = "YYYY-MM-DD"

_DAY = 86400.0


# ---------------------------------------------------------------- 注册


def register(sub) -> None:
    """把两条命令各注册一次（`sentidb/mmcmd/__init__.py` 的约定：一条命令一个模块）。"""
    import argparse                     # `--threshold` 的 `help=argparse.SUPPRESS` 要用

    from sentidb import cli

    p = sub.add_parser(
        "mm-events",
        help="事件聚类：按语义相似度把已存向量并成话题事件（只读、不落库）",
        description=(
            "在**已存向量**上按 `--similarity` 做「余弦相似度图 + 连通分量」："
            "两条内容的语义相似度 ≥ 阈值就连一条边，最后取连通分量。\n"
            "输出事件数、每个事件的成员数 / 时间跨度 / 代表 id（组内时间最早的 3 条）。\n"
            f"默认只吃 {' / '.join(DEFAULT_KINDS)}（T2）；--kind 可覆盖（可多值）。\n"
            "代表 id 后的 @vN 是**入库版本**（version_seq，T3：用最新活版本的向量）。\n"
            "**只读**：事件是纯派生结果，不落库（T4），跑两次结果逐条相同（E-1）。"),
        epilog=(
            "例：mm-events --store ./mm --similarity 0.72 --limit 10\n"
            "     mm-events --store ./mm --kind answer --kind pin --json\n"
            "退出码：0 跑通（即使 0 个事件）；3 参数不合规（含候选 > 5000 的 O(n²) 规模闸）；"
            "1/2/4/5 库打不开/忙/损坏/版本不认识。"))
    p.add_argument("--store", required=True, metavar="DIR",
                   help="多模型库目录（只读：report 模式打开，不取锁、不写盘）")
    p.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    p.add_argument("--kind", action="append", nargs="+", default=None, metavar="KIND",
                   help=(f"吃哪些 kind 的行（可多值：`--kind answer pin` 与 "
                         f"`--kind answer --kind pin` 等价）。缺省 = "
                         f"{' / '.join(DEFAULT_KINDS)}；默认排除："
                         + "、".join(f"{kind}（{why}）" for kind, why in KIND_WHY.items())))
    p.add_argument("--similarity", type=float, default=None, metavar="S",
                   help=(f"两条内容的**语义相似度**（余弦）≥ 它就算同一个事件，"
                         f"范围 (0, 1]，缺省 {DEFAULT_SIMILARITY}。{SIMILARITY_NOTE}"))
    #: 旧名（D-88）：语义变了（CF 半径 → 余弦相似度），但老脚本不该断。隐藏起来不出现在
    #: `--help` 里——它不是一个可选的"另一套语义"，只是一条向后兼容的路。
    p.add_argument("--threshold", type=float, default=None, dest="threshold_alias",
                   help=argparse.SUPPRESS)
    # 时间窗与 `mm-timeline` **同一套语义**（上海自然日、含首含尾）：两处必须一致，
    # 否则"同一段时间"在两条命令里是两个区间，而用户会拿它们互相对数。
    p.add_argument("--since", default=None, metavar=_DATE_FORMAT,
                   help=f"起（含）：Asia/Shanghai 自然日，格式 {_DATE_FORMAT}；只聚这几天之内出现的内容")
    p.add_argument("--until", default=None, metavar=_DATE_FORMAT,
                   help=f"止（含）：Asia/Shanghai 自然日，格式 {_DATE_FORMAT}（那一整天都算）")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT, metavar="N",
                   help=f"显示前 N 个事件（按成员数降序；缺省 {DEFAULT_LIMIT}；--json 不受它裁剪）")
    p.add_argument("--json", action="store_true",
                   help="只输出一行 JSON（与默认形态同一份读数，含每个事件的全部成员）")
    p.add_argument("--workspace", default=None, metavar="WS_ID",
                   help="只在**区内的成员**上聚类（按区的锚 `corpus_seq` 取那一版；"
                        "向量仍是当前版的——D-02 记着这一条代价）")
    p.add_argument("--into", default=None, metavar="NAME",
                   help="把结果写成一个制品：每个成员一行（声明列 + 合成列 `event_id`），"
                        "`origin=rows`；随后能被 `--from` / `mm-export --from` 吃")
    p.add_argument("--force", action="store_true", help="制品已存在时覆盖它")
    p.set_defaults(handler=_cmd_mm_events)

    t = sub.add_parser(
        "mm-timeline",
        help="事件时间线：先按桶给计数，再给前 N 条明细（只读、不落库）",
        description=(
            "把默认 kind 的内容按 `created_at` 排成时间线：先按桶（day/week）给计数"
            "（方块数量表示量级），再给前 N 条明细（时间 + kind + 编号 + 摘要 + 版本）。\n"
            "--since / --until 按 **Asia/Shanghai 自然日**解释，**含首含尾**；输出里标明时区。\n"
            "**只读**：不落库，跑两次结果逐条相同。"),
        epilog=(
            "例：mm-timeline --store ./mm --since 2026-03-12 --until 2026-03-12\n"
            "     mm-timeline --store ./mm --bucket week --limit 50 --json\n"
            "退出码：0 跑通（即使 0 条）；3 参数不合规（含 --since 晚于 --until）；"
            "1/2/4/5 库打不开/忙/损坏/版本不认识。"))
    t.add_argument("--store", required=True, metavar="DIR",
                   help="多模型库目录（只读：report 模式打开，不取锁、不写盘）")
    t.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    t.add_argument("--kind", action="append", nargs="+", default=None, metavar="KIND",
                   help=(f"吃哪些 kind 的行（可多值：`--kind answer pin` 与 "
                         f"`--kind answer --kind pin` 等价）。缺省 = "
                         f"{' / '.join(DEFAULT_KINDS)}；默认排除："
                         + "、".join(f"{kind}（{why}）" for kind, why in KIND_WHY.items())))
    t.add_argument("--since", default=None, metavar=_DATE_FORMAT,
                   help=f"起（含）：Asia/Shanghai 自然日，格式 {_DATE_FORMAT}")
    t.add_argument("--until", default=None, metavar=_DATE_FORMAT,
                   help=f"止（含）：Asia/Shanghai 自然日，格式 {_DATE_FORMAT}（那一整天都算）")
    t.add_argument("--bucket", choices=BUCKETS, default="day", metavar="day|week",
                   help="分桶粒度（缺省 day；week = ISO 周，周一起）")
    t.add_argument("--limit", type=int, default=DEFAULT_LIMIT, metavar="N",
                   help=f"显示前 N 条明细（按时间升序；缺省 {DEFAULT_LIMIT}；--json 不受它裁剪）")
    t.add_argument("--json", action="store_true",
                   help="只输出一行 JSON（与默认形态同一份读数，含全部明细与桶）")
    t.add_argument("--workspace", default=None, metavar="WS_ID",
                   help="只在**区内的成员**上分桶（按区的锚 `corpus_seq` 取那一版）")
    t.set_defaults(handler=_cmd_mm_timeline)


# ---------------------------------------------------------------- 候选


@dataclass(frozen=True)
class _Candidate:
    """一条可喂事件引擎的内容：它有**向量**、有**秒级 created_at**、有身份。

    `row` 是它在库里的整行（`--into` 摊平成制品时要用：每个成员一行 = 声明列 + `event_id`）。
    `_collect` 手里本来就有这一行，带上是**零额外 IO**；不给时用空 dict（只有测试会这么造）。
    """

    kind: str
    src_id: int | str
    created_at: float
    vector: tuple[float, ...]
    row: dict = field(default_factory=dict, compare=False, repr=False)

    @property
    def label(self) -> str:
        """`answer/1001`——输出里认得出来的那一个标识（版本另加 `@vN`）。"""
        return f"{self.kind}/{self.src_id}"


@dataclass
class _Collected:
    """一次采集的全部读数：候选 + 逐 kind 计数 + 四类跳过计数 + 只有向量没有行。"""

    candidates: list[_Candidate]
    counts: dict[str, int]
    skipped: dict[str, int]
    rows_seen: int

    @property
    def skipped_total(self) -> int:
        return sum(self.skipped.values())

    def skip_text(self) -> str:
        """「跳过 N 条：没有向量 / 没有时间」——**单一类目时逐字给出**（判据钉这一句）。"""
        parts = [(label, self.skipped[key]) for key, label in _SKIP_LABELS
                 if self.skipped.get(key)]
        if not parts:
            return "跳过 0 条（没有丢任何实体）"
        if len(parts) == 1:
            # E-3 钉的是「跳过 1 条：没有时间」这一句：单一类目时不再重复数字。
            return f"跳过 {self.skipped_total} 条：{parts[0][0]}"
        return "跳过 " + f"{self.skipped_total} 条：" + "、".join(
            f"{label} {count} 条" for label, count in parts)


#: 跳过类目的**打印名**与顺序（顺序即输出顺序；`bad_time` 单列一类，
#: 因为"有 created_at 但它不是秒级时间戳"与"没有 created_at"是两件事）。
_SKIP_LABELS: tuple[tuple[str, str], ...] = (
    ("no_vector", "没有向量"),
    ("no_time", "没有时间"),
    ("bad_time", "时间不是秒级时间戳"),
    ("no_row", "只有向量没有行"),
)


def _cli():
    """延迟 import `cli`：本模块由 `cli._build_parser()` 反向导入，模块级 import 会成环。"""
    from sentidb import cli

    return cli


def _shanghai():
    """展示层**唯一**的时区对象（`cli._SHANGHAI`，含"没有 tzdata 就退固定 +08:00"那条路）。"""
    return _cli()._SHANGHAI


def _timestamp_of(value) -> tuple[float | None, bool]:
    """`created_at` → `(epoch 秒, 是否看得懂)`。

    `None`（缺这一列 / 值是 null）与"看不懂"必须分开：前者是**没有时间**，
    后者是"有 created_at 但它不是秒级时间戳"——把它算成"没有时间"是在替数据撒谎。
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


def _flatten_kinds(requested) -> list[str] | None:
    """`--kind` 的两种写法**归一成一份平表**。

    spec 的语法块写的是 `[--kind K …]`，两种读法都成立：`--kind answer pin`（一次多个）
    与 `--kind answer --kind pin`（重复多次）。`action="append", nargs="+"` 让 argparse
    同时收下两种（前者给 `[["answer","pin"]]`、后者给 `[["answer"],["pin"]]`），这里把它
    压平。少支持一种读法的代价是用户按 spec 写命令会被拒——那是把"参数能不能写"变成
    运气问题。
    """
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
    缺省集合是 T2 的 `DEFAULT_KINDS`：库里没有的那几个**静默不出现**是对的——
    用户没有点名要它们，而"这个库没有 article"不是他写错了。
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


def _collect(store, kinds: tuple[str, ...], members=None, pin=None) -> _Collected:
    """采集候选：**活行** + 有向量 + 有 `created_at`；缺任一条的**逐类计数**，不静默丢。

    `members` 非 `None` = **只在区内**（`--workspace`）：行按区的锚那一版取（
    `cli._workspace_rows`，与 `mm-relational --workspace` 同一份取景口径）。向量仍取
    **当前版**（`store.get_vector`）——D-02 记着这一条代价：正文在锚之后被改过时，
    读到的正文与检索用的向量不对应。
    """
    cli = _cli()
    candidates: list[_Candidate] = []
    counts: dict[str, int] = {kind: 0 for kind in kinds}
    skipped = {key: 0 for key, _label in _SKIP_LABELS}
    seen: set[EntityKey] = set()
    rows_seen = 0
    for kind in kinds:
        # `all_rows` / `_workspace_rows` 都已跳过墓碑行（活行口径）
        for key, row in cli._workspace_rows(store, kind, members, pin):
            rows_seen += 1
            seen.add(key)
            if not key.has_vector:                 # `user` 这类不可向量化的 kind
                skipped["no_vector"] += 1
                continue
            vector = store.get_vector(key)          # 活行那一条 = 最新活版本（T3）
            if vector is None:
                skipped["no_vector"] += 1
                continue
            seconds, understood = _timestamp_of(row.get("created_at"))
            if seconds is None:
                skipped["bad_time" if not understood else "no_time"] += 1
                continue
            # `map(float, …)` + `tuple` 的元素循环走 C：现存实现里 `get_vector` 给的就是
            # `struct.unpack` 的 Python float，逐元素 `float()` 是纯开销（cProfile：430 万次 /
            # 0.439 s）。但不能退成 `tuple(vector)`——那会让 numpy 标量漏进聚类算术，D-88 的数值判据就变了。
            candidates.append(_Candidate(kind=kind, src_id=key.src_id,
                                         created_at=seconds,
                                         vector=tuple(map(float, vector)),
                                         row=row))
            counts[kind] += 1
    # 只有向量、没有行：`all_rows` 看不见它们（候选要 `created_at`，行里才有），
    # 所以单独数出来——那也是一条"事件为什么不包含它"的答案。
    for key in store.vector_live_rows():
        if key.kind in kinds and key not in seen:
            skipped["no_row"] += 1
    return _Collected(candidates=candidates, counts=counts, skipped=skipped,
                      rows_seen=rows_seen)


def _ordering(item: _Candidate) -> tuple:
    """喂引擎的顺序：**时间 → kind → src_id 文本**。

    这是 E-1 的承重处：CFTree 的插入序决定吸收与分裂，而行号顺序在 `compact` /
    `rebuild` 之后会变。排序键全部来自**数据本身**，`str(src_id)` 只用于同秒同 kind
    的确定性先后（不参与任何语义判断）。
    """
    return (item.created_at, item.kind, str(item.src_id))


@dataclass
class _EventView:
    """一个事件在**输出层**的样子：成员（已排序）、代表、跨度。"""

    event_id: str
    members: list[_Candidate]

    @property
    def size(self) -> int:
        return len(self.members)

    @property
    def first_seen(self) -> float:
        return min(member.created_at for member in self.members)

    @property
    def last_seen(self) -> float:
        return max(member.created_at for member in self.members)


# ---------------------------------------------------------------- 聚类（D-88）


def _unit(vector: "tuple[float, ...]") -> "tuple[float, ...]":
    """归一到单位长度（于是点积就是余弦）；零向量原样返回（由 `_similarity_components` 兜底）。

    bge 的向量本来就是单位长度（`normalize_embeddings=True`），但 `--kind` 可以吃 `hash`
    建的库，那里的向量**不保证归一**。不归一把"长度"算进相似度，得到的就不是余弦，
    同一个阈值在两批数据上含义不同——那是假读数。归一化只有 n×d 次，代价可忽略。
    """
    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 0.0:
        return vector
    return tuple(value / norm for value in vector)


def _require_graph_scale(count: int) -> None:
    """规模闸：候选 > `MAX_GRAPH_CANDIDATES` ⇒ **3**，**在算相似度之前**返回。

    **不许静默降级**（"只比前 N 条" / "随机抽样 5000 条"）：那样给出的划分看起来正常、
    实际是错的，而用户没有任何线索。O(n²) 的真实读数：532 条 = 141,246 对（~1.4 s）、
    5000 条 = 1250 万对（~2 分钟）、5 万条 = 12.5 亿对（几小时）。
    """
    if count <= MAX_GRAPH_CANDIDATES:
        return
    pairs = count * (count - 1) // 2
    raise _cli().UsageError(
        f"候选 {count} 条 > {MAX_GRAPH_CANDIDATES} 条：这条命令的聚类要建 O(n²) 的相似度图"
        f"（两两算余弦 + 连通分量），这一次是 {pairs:,} 对。"
        f"532 条没事、5 万条不行——要大规模请等 v2 的 ANN 索引；"
        f"现在先用 --kind 缩小范围（--limit 只影响显示多少，不缩小这张图）。")


#: 余弦矩阵一次算多少行。分块是为了**内存**：n=5 万时整张 n×n 的 float64
#: 要 20 GB（`n² × 8`），分块后峰值只有 `BLOCK × n × 8` 字节（5 万 × 512 行 ≈ 200 MB）。
#: **是 float64 不是 float32**：矩阵乘的累加精度直接影响"这两条算不算相似"，
#: 而那个判断又直接决定事件怎么分 —— 省一半内存不值得在这里冒险。
#: 分母选 512 是因为它同时也是向量维度，块内一次 `@` 就是方阵乘，BLAS 最顺手。
_SIMILARITY_BLOCK = 512


def _similarity_components(candidates: "list[_Candidate]",
                           similarity: float) -> dict[int, list[_Candidate]]:
    """余弦相似度图 + 连通分量（Union-Find），返回 `{并查集根: 成员}`。

    **分组本身仍然与输入顺序无关**：并的时候根永远取小的下标，所以最后每个连通分量的根
    都是它自己的最小下标，跟"先连哪条边"无关（E-N3）。

    但**事件号不再是这个下标**（D-05「事件有身份」）：下标只在这一次运行里成立，换一批
    候选（多吃了 10 条）所有下标都会平移。事件号改由 `_event_id` 从**成员键集**算摘要，
    所以"同一集两次跑相同、改一个成员就变"——那才是这个派生物的名字。

    **仍然 O(n²)**（每对候选都要比一次，这是连通分量的定义），但常数从 Python 的
    `sum(map(mul, …))` 换成一次 BLAS 矩阵乘。改之前 2,742 条实测 **40.5 s**
    （`cProfile` 显示 370 万次 `sum` 占 36.7 s）；改之后同一批 **0.6 s**，
    整条 `mm-events` 命令 **1.5–1.7 s**（含读写、排序、序列化）。
    规模闸仍在 `_require_graph_scale`，5 万条那种量级等 v2 的 ANN。

    零向量（算不出方向的那一条）跟谁的余弦都是 0 ⇒ 它自成一组。这是**对的**：它没有
    "语义"，把它并进任何事件都是编出来的关系。
    """
    vectors = [_unit(candidate.vector) for candidate in candidates]
    count = len(vectors)
    parent = list(range(count))

    def find(index: int) -> int:
        root = index
        while parent[root] != root:
            root = parent[root]
        while parent[index] != root:                  # 路径压缩
            parent[index], index = root, parent[index]
        return root

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            return
        if left_root > right_root:                    # 根永远取小的下标 ⇒ 与并的顺序无关
            left_root, right_root = right_root, left_root
        parent[right_root] = left_root

    _connect_by_similarity(vectors, similarity, union)

    groups: dict[int, list[_Candidate]] = {}
    for index, candidate in enumerate(candidates):
        groups.setdefault(find(index), []).append(candidate)
    return {root: groups[root] for root in sorted(groups)}


def _connect_by_similarity(vectors: "list[tuple[float, ...]]", similarity: float,
                           union) -> None:
    """把余弦 ≥ `similarity` 的每一对 (i, j)（i<j）交给 `union`。

    **与 `_similarity_components_pure` 必须给出同一集合的边**——两版一对一错都会被
    `tests/test_mm_events.py` 的 `test_en3b` 抓到（那条钉住了期望分组数，不只比两版相等）。

    分块算 `matrix[lo:hi] @ matrixᵀ`，每块只留 `col > left`（对称，只连一次；
    这份过滤是**性能**而非正确性——并查集幂等，重复 union 同一条边不改变结果）。

    用 float64 累加：float32 的 512 维点积在**恰好等于阈值**时可能判反，
    而阈值相等是真实会遇到的（bge 向量的余弦常落在 0.8 附近）。
    """
    if len(vectors) < 2:
        return                                          # 0 或 1 条 ⇒ 没有一对要比

    import numpy as np

    matrix = np.asarray(vectors, dtype=np.float64)
    count = len(vectors)
    for lo in range(0, count, _SIMILARITY_BLOCK):
        hi = min(lo + _SIMILARITY_BLOCK, count)
        block = matrix[lo:hi] @ matrix.T                  # (hi-lo, count)
        # 只要 ≥ 阈值的那些；`col > left` 去掉下三角与自身（对称，只连一次）。
        rows, cols = np.nonzero(block >= similarity)
        for row, col in zip(rows.tolist(), cols.tolist()):
            left = lo + row
            if col > left:
                union(left, col)


def _similarity_components_pure(candidates: "list[_Candidate]",
                                similarity: float) -> dict[int, list[_Candidate]]:
    """**对照实现**：与 `_similarity_components` 同语义的纯 Python 版本。

    它只被测试使用，用途是钉住"换成 numpy 之后分组一个都没变"——两版拿同一批候选、
    同一个阈值跑，`{根: frozenset(成员键)}` 必须逐一相等。没有这条，
    "40 秒变 0.4 秒"就没有任何东西证明它算的是同一件事。

    生产路径**不走这里**（`_similarity_components` 直接分块乘），所以它慢也没关系。
    """
    vectors = [_unit(candidate.vector) for candidate in candidates]
    count = len(vectors)
    parent = list(range(count))

    def find(index: int) -> int:
        root = index
        while parent[root] != root:
            root = parent[root]
        while parent[index] != root:
            parent[index], index = root, parent[index]
        return root

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            return
        if left_root > right_root:
            left_root, right_root = right_root, left_root
        parent[right_root] = left_root

    for left in range(count):
        head = vectors[left]
        for right in range(left + 1, count):
            if sum(map(mul, head, vectors[right])) >= similarity:
                union(left, right)

    groups: dict[int, list[_Candidate]] = {}
    for index, candidate in enumerate(candidates):
        groups.setdefault(find(index), []).append(candidate)
    return {root: groups[root] for root in sorted(groups)}


def _event_id(members: "list[_Candidate]") -> str:
    """事件的身份：**成员键集的摘要**（`sha256("kind\\tsrc_id" 排序后)[:12]`）。

    三条性质（D-05 的第一步，判据是 `test_event_id_is_a_digest_of_the_member_keys`）：

    * 同一成员集 ⇒ 同一个 id（跨机器、跨运行、跨"这次多吃了 10 条候选"）；
    * 改一个成员 ⇒ id 变（它不是一个稳定的"事件编号"，而是"这一组内容"的名字）；
    * 与输入顺序无关（先排序再摘要）。

    排序键是**每个成员的 `kind\\tsrc_id` 字符串**：`sorted(生成器)`，不是
    `sorted(单个拼接字符串)`——后者会把文本拆成字符排序，出来的仍然"稳定"，
    但两个不同的成员集可以撞同一个 id。
    """
    text = "\n".join(sorted(f"{member.kind}\t{member.src_id}" for member in members))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _event_views(members: dict[int, list[_Candidate]]) -> list[_EventView]:
    """事件视图，按 **(成员数降序, 首见时间, 事件号)** 排——先看大的，并列时再看先后。

    事件号是成员键集的摘要（`_event_id`），不再是并查集的根下标：根下标换一批候选就会
    平移，而摘要只在成员集变的时候变。排序键因此从 int 变成 str，仍然确定。
    """
    views: list[_EventView] = []
    for group in members.values():
        ordered = sorted(group, key=_ordering)
        views.append(_EventView(event_id=_event_id(ordered), members=ordered))
    views.sort(key=lambda view: (-view.size, view.first_seen, view.event_id))
    return views


def _exemplars(view: _EventView) -> list[_Candidate]:
    """代表 id：**组内时间最早的 3 条**（与页面上那句说明同一口径）。

    D-88 之前这一格取的是引擎的 `exemplar_ids`（按到质心的距离）；连通分量没有质心，
    也没有"最像的那条"这个概念——而"最早出现的 3 条"是**可解释**的（谁先说的），
    页面早就这么写了，现在实现跟上文案，而不是让文案去追实现。
    """
    return view.members[:3]


def _version_of(store, candidate: _Candidate, cache: dict[str, int | None]) -> int | None:
    """这条实体的**最新活版本**的 `version_seq`（= `history_of` 里那一版的 `seq`）。

    与 `mm-history` / `mm-version` 同一个口径：`version_seq` 就是那一版的 `seq`。
    "活版本"由 `dead_seq is None` 判（墓碑后的版本不算），取其中 `seq` 最大的那条——
    即 `store.get_vector(key)` 读到的那条向量所属的版本（T3 的"用的哪一版"）。
    取不到（版本账里没有它 / 没有版本索引）⇒ `None`，输出写 `@v?`，**不编一个数**。
    """
    from sentidb.identity import EntityKey

    if candidate.label in cache:
        return cache[candidate.label]
    try:
        versions = store.history_of(EntityKey(candidate.kind, candidate.src_id))
    except (ValueError, KeyError):          # 没有行形态 / 查无此实体
        versions = ()
    live = [version for version in versions if version.dead_seq is None]
    value = None if not live else max(version.seq for version in live)
    cache[candidate.label] = value
    return value


def _version_tag(seq: int | None) -> str:
    return "@v?" if seq is None else f"@v{seq}"


# ---------------------------------------------------------------- 参数校验


def _validated_similarity(value: float) -> float:
    """`--similarity` 必须在 (0,1] 之间：0 / 负数 / >1 / NaN 都是**用法错误**（3）。

    旧名 `--threshold` 也走**这一条**（见 `_requested_similarity`）：别名只是名字，
    校验只有一份——否则"老脚本别断"会变成"老脚本能跑但参数没人管"。
    """
    number = float(value)
    if not math.isfinite(number) or not 0.0 < number <= 1.0:
        raise _cli().UsageError(
            f"--similarity 必须在 (0, 1] 之间：收到 {value}（0 会让每条都自成事件、"
            f"负数没有意义、>1 连「一模一样」的两条都并不到一起——那是 1.0；"
            f"缺省 {DEFAULT_SIMILARITY}）")
    return number


def _requested_similarity(args: "argparse.Namespace") -> float:
    """本次用哪个相似度：`--similarity`，或**旧名** `--threshold`（映射过来 + 打一行提示）。

    旧名的提示走 **stderr**：它不改变读数，写进 stdout 会污染"人读形态"的逐字节比较
    （脚本按行取事件表时也会多撞一行）。两个名字**同时给**是用法错误——那说明调用方自
    己也不知道该信哪个数，猜一个就会把"我以为是 0.65"变成"其实是 0.85"。
    """
    legacy = args.threshold_alias
    if legacy is not None and args.similarity is not None:
        raise _cli().UsageError(
            f"同时给了 --similarity {args.similarity} 与 --threshold {legacy}："
            "--threshold 是旧名（已改名 --similarity，语义也从 CF 半径变成余弦相似度），"
            "请只给 --similarity")
    if legacy is not None:
        print("提示：--threshold 已改名 --similarity，语义也变了"
              "（旧名是 CF 半径、越大越松；新名是语义相似度、越大越严）", file=sys.stderr)
        return _validated_similarity(legacy)
    if args.similarity is None:
        return DEFAULT_SIMILARITY
    return _validated_similarity(args.similarity)


def _similarity_text(similarity: float) -> str:
    """阈值的显示形态（`0.72` / `0.65` / `1`）：`%g` 不会把 0.7200000001 印成科学计数。"""
    return f"{similarity:g}"


def _validated_limit(value: int | None) -> int | None:
    """`--limit` 要么是 ≥1 的整数，要么不给（`None` = 不限）。`0` 不是"不限"，是写错了。"""
    if value is None:
        return None
    if value < 1:
        raise _cli().UsageError(
            f"--limit 必须为 ≥1 的整数：收到 {value}（要「不限」就别给这个参数）")
    return value


def _day_bounds(since: str | None, until: str | None) -> tuple[float, float]:
    """`--since/--until` → `[lo, hi)` 两个 epoch 端点，按 **Asia/Shanghai 自然日**解释。

    **含首含尾**：`--until 2026-03-12` 指"12 号那一整天" ⇒ 上界是 13 号零点（不含）。
    这与 doc 侧 `_window_bounds(until_exclusive=True)` 的**用户语义**一致，但**不能直接
    复用它**：`parse_timestamp` 把不带时区的日期按 **UTC** 解释（那是谓词语言的裁定，
    为了让同一份脚本在两台机器上一致），而本命令的契约是 **Asia/Shanghai 自然日**。
    混用会让"2026-03-12 这一天的数据"整体错开 8 小时，而且不会有任何判据红——所以这里
    自己按上海时区落端点，**只用** `cli._SHANGHAI` 这一个时区对象。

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


def _parse_day(text: str, *, option: str) -> date:
    """`YYYY-MM-DD` → `date`；读不出来 ⇒ `UsageError`（3）。

    只认自然日：本命令问的是"哪几天"，写一个时刻会被读成"那一天"还是"那个瞬间"没有
    唯一答案，所以宁可拒收并说清格式。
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


def _utc_offset_text() -> str:
    """当前时区在这一刻的偏移（`+08:00`）。**现算**，不是写死的字符串。"""
    offset = datetime.now(_shanghai()).utcoffset() or timedelta(0)
    total = int(offset.total_seconds())
    sign = "-" if total < 0 else "+"
    hours, minutes = divmod(abs(total) // 60, 60)
    return f"{sign}{hours:02d}:{minutes:02d}"


# ---------------------------------------------------------------- 共同输出片段


def _counts_text(counts: dict[str, int]) -> str:
    """「answer 84 / article 178 / pin 271」——逐 kind 的候选数（顺序 = 库的声明序）。"""
    if not counts:
        return "（没有可吃的 kind）"
    return " / ".join(f"{kind} {count}" for kind, count in counts.items())


def _kinds_text(kinds: tuple[str, ...]) -> str:
    return " / ".join(kinds) if kinds else "（空）"


def _summary_of(row: dict) -> str:
    """从一行里取一句摘要：按 `TEXT_COLUMNS` 找第一个非空文本，抹平换行后截断。

    多行正文必须抹平（`_snippet` 做的就是这个）：换行会把表格的一行拆成多行，
    而"按行定位列"的读数会因此静默错位。空值 / 非文本值一律跳过——空串不是摘要。
    """
    cli = _cli()
    for column in TEXT_COLUMNS:
        value = row.get(column)
        if isinstance(value, str) and value.strip():
            return cli._snippet(value)
    return "（无摘要）"


def _version_label(store, candidate: _Candidate, cache: dict[str, int | None]) -> str:
    return f"{candidate.label}{_version_tag(_version_of(store, candidate, cache))}"


# ---------------------------------------------------------------- mm-events


def _write_events_artifact(store, views: list[_EventView], kinds: tuple[str, ...], args,
                           similarity: float):
    """`--into`：每个成员一行 = 它的声明列 + 合成列 `event_id`（`origin="rows"`）。

    **不受 `--limit` 裁剪**（`--limit` 只影响人读形态显示几个事件）：制品是"这一次的
    全部结果"，否则下游拿到的是一份被显示宽度截断的数据。写盘排在渲染/`--json` 之前。
    """
    if getattr(args, "into", None) is None:
        return None
    from sentidb import result as result_module

    present = [kind for kind in kinds if any(member.kind == kind
                                             for view in views for member in view.members)]
    columns: list[str] = []
    for kind in present:
        for column in store.columns_of(kind):
            if column not in ("kind", "src_id") and column not in columns:
                columns.append(column)
    rows: list[dict] = []
    for view in views:
        for member in view.members:
            row = dict(member.row)
            row["kind"] = member.kind
            row["src_id"] = str(member.src_id)
            row["event_id"] = view.event_id
            rows.append(row)
    path = result_module.write_result(
        store, command="mm-events", name=str(args.into), origin="rows", rows=rows,
        columns=tuple(columns), synthetic=("event_id",),
        argv={"similarity": similarity, "kinds": list(kinds), "since": args.since,
              "until": args.until, "limit": int(args.limit)},
        force=bool(getattr(args, "force", False)))
    _cli()._note_artifact(path, len(rows), json_mode=bool(args.json))
    return path


def _cmd_mm_events(args: "argparse.Namespace") -> int:
    """`mm-events`：按语义相似度把候选并成连通分量，按成员数降序打印事件。"""
    cli = _cli()
    similarity = _requested_similarity(args)
    limit = _validated_limit(args.limit)
    store = cli._open_mm_store(args, recover="report")
    try:
        # 时间窗：`mm-events` 的"事件"必须能被限定在一段时间里，否则
        # 一份跨十年的语料会把同一话题的十年前的帖子并成"一个事件"
        # （实测：默认阈值下最大那组 22 条、跨度 1176 天）。
        kinds = _selected_kinds(store, args.kind)
        # `--workspace`（T-02 / M2c）：只在**区内的成员**上聚类/分桶；行按区的锚取那一版
        # （与 `mm-relational --workspace` 同一份取景口径）。向量仍是当前版的。
        # ⚠️ 变量名带 `ws_`：本函数下面还有一个 `members = _similarity_components(...)`
        # （事件的成员组），两者不是一回事——同名会让"取景"那行用组数当条件。
        ws_members, ws_pin = cli._workspace_every(args)
        # 不给 `--workspace` 时**原样两参调用**：判据里有把 `_collect` 换成二参 spy 的
        # 用例（E-N5 钉"规模闸排在算相似度之前"），多传一个 `None` 会让它变成 TypeError。
        collected = (_collect(store, kinds) if ws_members is None
                     else _collect(store, kinds, ws_members, ws_pin))
        ordered = sorted(collected.candidates, key=_ordering)
        # 时间窗：`mm-events` 的"事件"必须能被限定在一段时间里，否则一份跨十年的语料
        # 会把同一话题的十年前的帖子并成"一个事件"（实测：默认阈值下最大那组 22 条、
        # 跨度 1176 天）。窗口与 `mm-timeline` **同一套语义**（上海自然日、含首含尾）。
        lo, hi = _day_bounds(args.since, args.until)
        if args.since is None and args.until is None:
            inside = ordered
        else:
            inside = [item for item in ordered if lo <= item.created_at < hi]
        outside = len(ordered) - len(inside)
        # 规模闸排在**算相似度之前**，且看的是**真的进聚类的条数**：O(n²) 在 5 万条上
        # 跑不完，而"悄悄只比前 5000 条"会给出一个看起来正常、实际错的划分
        # （E-N5 用一个"一被调用就炸"的 spy 钉这次序）。
        _require_graph_scale(len(inside))
        members = _similarity_components(inside, similarity)
        views = _event_views(members)
        library = str(store.path)
        versions: dict[str, int | None] = {}
        # `--into`：排在渲染与 `--json` 之前（写盘不该被 `--json` 短路）。不给就是 None，
        # 下面每一行输出都不受影响。
        _write_events_artifact(store, views, kinds, args, similarity)
        if ws_members is not None and not args.json:
            where = (f"观测 {cli._fmt_pinned_at(store, ws_pin)}" if ws_pin else "当前版")
            print(f"# 取景：工作区 {args.workspace}（{where}）；只在区内的成员上聚类")

        if args.json:
            payload = {
                "store": library,
                "kinds": list(kinds),
                # 键名跟着改名（D-88）：旧名 `threshold` 记的是 CF 半径，同名的另一个数
                # 会让读 JSON 的脚本以为自己拿到的是同一件事。
                "similarity": similarity,
                "method": "cosine-graph/connected-components",
                "candidate_count": len(ordered),
                "timezone": TZ_NAME,
                "since": args.since,
                "until": args.until,
                "window": {
                    "from": None if args.since is None else lo,
                    "to": None if args.until is None else hi,
                    "until_inclusive": True,
                },
                "in_window": len(inside),
                "outside_window": outside,
                "counts": dict(collected.counts),
                "skipped": {key: collected.skipped[key] for key, _ in _SKIP_LABELS}
                           | {"total": collected.skipped_total},
                "event_count": len(views),
                "shown": len(views) if limit is None else min(limit, len(views)),
                "events": [
                    {
                        "event_id": view.event_id,
                        "size": view.size,
                        "first_seen": view.first_seen,
                        "last_seen": view.last_seen,
                        "members": [
                            {
                                "kind": member.kind,
                                "src_id": member.src_id,
                                "created_at": member.created_at,
                                "version_seq": _version_of(store, member, versions),
                            }
                            for member in view.members
                        ],
                    }
                    for view in views
                ],
            }
            # `--json` ⇒ **只有** JSON（D-67）：`json.loads(stdout)` 必须整体可解析。
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
            return cli.EXIT_OK

        print(f"库路径：{library}")
        print(f"候选：{len(ordered)} 条（{_counts_text(collected.counts)}；"
              f"kind = {_kinds_text(kinds)}；这些 kind 的活行 {collected.rows_seen} 条）")
        print(collected.skip_text())
        if args.since is not None or args.until is not None:
            print(f"时间窗：{_window_text(args.since, args.until, lo, hi)}")
            print(f"窗口内 {len(inside)} 条"
                  + ("" if not outside else f"，窗口外 {outside} 条（不在时间窗里，不参与聚类）"))
        print(f"相似度阈值 {_similarity_text(similarity)}（{SIMILARITY_NOTE}）")
        print(f"事件数：{len(views)} 个"
              + ("" if limit is None or len(views) <= limit
                 else f"（按成员数降序，显示前 {limit} 个；--limit 可调，--json 给全部）"))
        if not views:
            # **0 个事件不是错误**（E-7 / E-N6）：说清"为什么没有"与"下一步做什么"。
            if not kinds:
                print(f"这个库没有 {' / '.join(DEFAULT_KINDS)} 这几类（有的是："
                      f"{_kinds_text(store.kinds())}）——用 --kind 指定要吃哪些。")
            else:
                print("这个库里还没有可聚成事件的内容"
                      f"（默认只看 {' / '.join(DEFAULT_KINDS)}）。")
                print("下一步：`mm-import` 装库，或 `mm-corpus-add` 入一条内容；"
                      "要换实体类型用 `--kind`。")
            return cli.EXIT_OK

        for view in views[:limit]:
            reps = _exemplars(view)
            labels = "、".join(_version_label(store, rep, versions) for rep in reps)
            print(f"事件 {view.event_id}：成员 {view.size} 条 | "
                  f"{cli._fmt_time(view.first_seen)} ~ {cli._fmt_time(view.last_seen)} | "
                  f"代表 {labels}")
        print("# 事件 = 语义相似度 ≥ 阈值的**连通分量**（两两比 → 连边 → 并组），"
              "不是「只收近似重复」")
        print("# 代表 = 组内时间最早的 3 条（谁先说的）；成员数降序，先看大的")
        print("# 代表 id 后的 @vN = 入库版本（version_seq；T3：用**最新活版本**的向量）")
        print("# 事件是派生结果：不落库、每次重放（T4）——同一份库同一套参数跑两次逐条相同")
        print("# 机器可读形态加 --json（同一份读数，含每个事件的全部成员）")
        return cli.EXIT_OK
    finally:
        store.close()


# ---------------------------------------------------------------- mm-timeline


def _bucket_of(seconds: float, bucket: str) -> date:
    """某个时刻落在哪个桶的**起点**（day = 那一天；week = 那一周的周一，ISO 周）。"""
    day = datetime.fromtimestamp(seconds, _shanghai()).date()
    if bucket == "week":
        return day - timedelta(days=day.weekday())
    return day


def _bucket_label(start: date, bucket: str) -> str:
    if bucket == "week":
        iso = start.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    return start.isoformat()


def _bar(count: int, peak: int) -> str:
    """方块**数量**表示量级：按最大桶等比缩放到 `BAR_WIDTH`，最少 1 个（有数据就不该空着）。"""
    if peak <= 0 or count <= 0:
        return ""
    return BAR_CHAR * max(1, round(count / peak * BAR_WIDTH))


def _cmd_mm_timeline(args: "argparse.Namespace") -> int:
    """`mm-timeline`：先给桶计数（形状），再给前 N 条明细。"""
    cli = _cli()
    limit = _validated_limit(args.limit)
    if args.bucket not in BUCKETS:                  # argparse 的 choices 之外的第二道（防御）
        raise cli.UsageError(f"--bucket 只能是 {' / '.join(BUCKETS)}：收到 {args.bucket!r}")
    lo, hi = _day_bounds(args.since, args.until)
    store = cli._open_mm_store(args, recover="report")
    try:
        kinds = _selected_kinds(store, args.kind)
        # `--workspace`（T-02 / M2c）：只在**区内的成员**上聚类/分桶；行按区的锚取那一版
        # （与 `mm-relational --workspace` 同一份取景口径）。向量仍是当前版的。
        # ⚠️ 变量名带 `ws_`：本函数下面还有一个 `members = _similarity_components(...)`
        # （事件的成员组），两者不是一回事——同名会让"取景"那行用组数当条件。
        ws_members, ws_pin = cli._workspace_every(args)
        # 不给 `--workspace` 时**原样两参调用**：判据里有把 `_collect` 换成二参 spy 的
        # 用例（E-N5 钉"规模闸排在算相似度之前"），多传一个 `None` 会让它变成 TypeError。
        collected = (_collect(store, kinds) if ws_members is None
                     else _collect(store, kinds, ws_members, ws_pin))
        ordered = sorted(collected.candidates, key=_ordering)
        inside = [item for item in ordered if lo <= item.created_at < hi]
        outside = len(ordered) - len(inside)
        library = str(store.path)
        versions: dict[str, int | None] = {}

        buckets: dict[date, int] = {}
        for item in inside:
            start = _bucket_of(item.created_at, args.bucket)
            buckets[start] = buckets.get(start, 0) + 1
        bucket_rows = [(start, buckets[start]) for start in sorted(buckets)]
        peak = max((count for _start, count in bucket_rows), default=0)
        shown = inside if limit is None else inside[:limit]
        if ws_members is not None and not args.json:
            where = (f"观测 {cli._fmt_pinned_at(store, ws_pin)}" if ws_pin else "当前版")
            print(f"# 取景：工作区 {args.workspace}（{where}）；只在区内的成员上分桶")

        if args.json:
            payload = {
                "store": library,
                "kinds": list(kinds),
                "timezone": TZ_NAME,
                "utc_offset": _utc_offset_text(),
                "since": args.since,
                "until": args.until,
                "window": {
                    "from": None if args.since is None else lo,
                    "to": None if args.until is None else hi,
                    "until_inclusive": True,
                },
                "bucket": args.bucket,
                "counts": dict(collected.counts),
                "skipped": {key: collected.skipped[key] for key, _ in _SKIP_LABELS}
                           | {"total": collected.skipped_total},
                "candidate_count": len(ordered),
                "in_window": len(inside),
                "outside_window": outside,
                "buckets": [
                    {"bucket": _bucket_label(start, args.bucket), "count": count}
                    for start, count in bucket_rows
                ],
                "shown": len(shown),
                "items": [
                    {
                        "kind": item.kind,
                        "src_id": item.src_id,
                        "created_at": item.created_at,
                        "version_seq": _version_of(store, item, versions),
                        "summary": _summary_of(_row_of(store, item)),
                    }
                    for item in shown
                ],
            }
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
            return cli.EXIT_OK

        print(f"库路径：{library}")
        print(f"时区：{TZ_NAME}（UTC{_utc_offset_text()}）——自然日，含首含尾")
        print(f"时间窗：{_window_text(args.since, args.until, lo, hi)}")
        print(f"候选：{len(ordered)} 条（{_counts_text(collected.counts)}；"
              f"kind = {_kinds_text(kinds)}；这些 kind 的活行 {collected.rows_seen} 条）")
        print(collected.skip_text())
        if outside:
            print(f"窗口外 {outside} 条（不在时间窗里，不计入桶与明细）")
        unit = "天" if args.bucket == "day" else "周"
        print(f"按{unit}计数（{len(bucket_rows)} 个桶；方块数量表示量级）：")
        if not bucket_rows:
            print("  （空：时间窗里没有内容）")
        for start, count in bucket_rows:
            print(f"{_bucket_label(start, args.bucket)}  {_bar(count, peak)} {count} 条")
        if not shown:
            print("前 0 条明细（时间 + kind + 编号 + 摘要）：这个时间窗里没有内容。")
            print("下一步：放宽 --since / --until，或换 --kind；"
                  "库还是空的就先 `mm-import`。")
            return cli.EXIT_OK
        print(f"前 {len(shown)} 条明细（时间 + kind + 编号 + 摘要；按时间升序）：")
        rows = []
        for item in shown:
            tag = _version_of(store, item, versions)
            rows.append([cli._fmt_time(item.created_at), item.kind, str(item.src_id),
                         "v?" if tag is None else f"v{tag}",
                         _summary_of(_row_of(store, item))])
        for line in cli._table(["时间", "kind", "编号", "版本", "摘要"], rows):
            print(line)
        print("# 时间是 Asia/Shanghai（带 +08:00）；「版本」= version_seq（T3：最新活版本）")
        print("# 时间线是派生结果：不落库（T4）；机器可读形态加 --json")
        return cli.EXIT_OK
    finally:
        store.close()


def _window_text(since: str | None, until: str | None, lo: float, hi: float) -> str:
    """时间窗的人话：两端都标明**哪个时区的哪一天**，并给出算出来的端点。"""
    cli = _cli()
    if since is None and until is None:
        return "不限（全部时间）"
    head = f"{since or '最早'} ~ {until or '最新'}（{TZ_NAME} 自然日，含首含尾）"
    left = "不限" if since is None else cli._fmt_time(lo)
    right = "不限" if until is None else cli._fmt_time(hi)
    return f"{head} = [{left}, {right})"


def _row_of(store, candidate: _Candidate) -> dict:
    """取这一条候选的行（摘要用）。`get_row` 走主键索引，且只认**已提交**那一版。"""
    from sentidb.identity import EntityKey

    return store.get_row(EntityKey(candidate.kind, candidate.src_id)) or {}
