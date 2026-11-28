# mm-export：把一次取数交付成三件套（数据 / 变量字典 / 出处）。spec: docs/superpowers/specs/research/03-export.md
"""`mm-export`：**一次取数，交付三件套**——数据 + 变量字典（codebook）+ 出处（manifest）。

## 一句话

研究者交出去的"数据集"不是"一个 CSV"，是**三件能互相印证的东西**：数据（正文完整、
类型不丢、缺失分得清）、出处（哪份库、哪个提交点、命令原文、每个文件的 sha256）、
口径（每列是什么、三种空各几个、能不能用）。本命令一次把三件都写出来。

## 为什么它必须是一条**新**命令，而不是给控制台加个下载按钮

产品里原先只有两处"往外拿数据"：查询控制台的 `&format=csv` 与审计页的
`data:text/csv;base64`。两者的共同做法是**把已经渲染好的东西再渲染一遍**——于是
拿到的是屏幕的截图：正文在多行处被截断（真库实测 35 条命中只交付 **2.09%** 的字符）、
没有出处（明天再导一次，库变了而文件长得一模一样）、三种空压成一个空。这一条命令
改的是**取数**这一层：`ExportRequest → rows + columns + 漏斗 + 出处`，CLI 只调它一次。

## 三条"不许有二份实现"

| 要做的事 | 复用哪一处 |
|---|---|
| 按版本整表读 | `store.read_at(seq).all_rows(kind)`（D-90，引擎已交付；**不**逐行 `get_row` 拼 O(N²)） |
| 排序键 | `cli._order_value`（数字优先：`999 < 1001`） |
| 时间格式化 | `cli._fmt_time`（`Asia/Shanghai` + `+08:00`；本文件不出现第二个时区） |
| 库身份 | `appdb.store_id`（`sha256(绝对路径)[:12]`） |
| 查询执行 | `querylang.parse_query` + `Query.run(store)`（不为导出另写一条 hybrid） |
| 工作区过滤 | 查询侧 `cli._filter_to_workspace`（与 `mm-query` 同一句）；`--kind` / `--from-ids` 与 `mm-relational` 同一口径（只在给了 `--workspace` 时生效） |

**CSV 与 JSONL 各只有一个 writer**（`render_csv` / `render_jsonl`）：`csv.writer` 与
`json.dumps` 在本文件里各只出现一次（其余读写都转发到这两个口）。

## 三件套（文件名钉死，同一个 `<tag>-<stamp>`）

| 文件 | 内容 | 何时没有 |
|---|---|---|
| `<tag>-<stamp>.<jsonl,csv>` | 数据 | 永不（0 行也写） |
| `<tag>-<stamp>.codebook.csv` | 变量字典（每列一行；三种空分开计数） | 永不（0 行也写：表头 + 每列一行） |
| `<tag>-<stamp>.manifest.json` | 出处（库身份 / 版本 / 命令原文 / 漏斗 / 每个文件的 sha256） | 永不 |
| `<tag>-<stamp>.query.mmq` | 语句原文 | 只有 `--from-query` |

`<stamp>` = 上海时间 `YYYYMMDD-HHMM`（与查询控制台的文件名同一口径）。同一分钟里的
两次导出会撞名 ⇒ 没有 `--force` 就 **3**（可观测，不是静默覆盖）。

## 与 `mm-snapshot` **故意不同**的 `--out` / `--force`

`mm-snapshot` 的 `--out` 是"这里要出现一份完整副本"（非空 ⇒ 3，`--force` ⇒ `rmtree`）；
导出的 `--out` 是"往一个目录里放几个文件"：

* 不存在 ⇒ 新建；存在、是目录 ⇒ 允许；存在、**不是目录** ⇒ **3**；
* 目标里已有**本命令会写的同名文件**且没 `--force` ⇒ **3**，并列出是哪几个；
* `--force` **只** `os.replace` 这几个文件，目录里别的东西一个字节都不动。

**绝不 rm 整个目录**：导出的目标是用户自己的工作目录，可能已经有他上一版的手稿。

## 空 / 错 / 部分失败（退出码）

| 情形 | 码 | 行为 |
|---|---|---|
| 来源不是恰好一个（`--kind` / `--from-query` / `--from-ids`） | 3 | 三选一，给了两个或一个都没给 |
| `--kind` 不是这个库的一类 | 3 | 消息列出这个库有的是哪些 |
| `--columns` 里有这个库没有的列 | 3 | 列出该 kind 的列（**绝不静默忽略**） |
| `--at` 越过当前提交点 | 3 | 消息带真实的提交点版本号 |
| `--at 0`（库里已提交过） | 0 | 导 0 行 + 一行警告（第 0 版是回填快照） |
| `--kind comment`（这一类零行） | 0 | 三件套照写；数据 0 行；**盘上不多出 0 字节的 `comment.rows`** |
| `--from-ids` 名单里有不存在的 id | 3 | **一个文件都不写**，消息列出**全部**缺失 id |
| 同上 + `--allow-missing` | 0 | 导存在的；manifest 的 `missing.ids` / `missing.n` 各记一份 |
| 序列化后超过 `--max-bytes` | 3 | 消息给"要写 N 字节、上限 M"；**目标目录零文件、无 `.tmp` 残留** |
| 库被别的进程占着 | 2 | 开库时由引擎抛（`mm-*` 一律如此） |
| 语句语法错 | 3 | `QuerySyntaxError` 归一成用法错误；消息里是**用户写的那一句** |

**部分失败只有一种，而且是开关打开才有的**：`--from-ids --allow-missing`。默认
**宁停不混**——一份"少了 3 条但长得一模一样"的数据集是最难发现的错。

## 顺序与逐字节可复现

* `--kind` 多选：记录顺序 = **命令行给出的 kind 顺序** × `cli._order_value(src_id)`
  （不是 `store.kinds()` 的声明序，也不是字符串序）；
* `--from-query` **保序**（查询自己的名次），不重排——`source.stable_order` 如实写
  `false`：同分候选的次序取决于引擎内部迭代顺序，这是**登记过的边界**，不是缺陷；
* `--from-ids` 按名单给入顺序（与 `mm-status` 的"输出按给入顺序"同一格）。

判据形态：同一份库、同一个 `--at`、同一组参数在**两个子进程**里跑两次 ⇒ 数据文件与
codebook 的 sha256 相同；**提交一条新行之后 `--at 旧head` 仍与之前那份逐字节相同**。

## 三种空是三个数，不是一个

`null`（键在、值是 null）/ 缺键（行里没有这个键）/ 空串（`""` 或全空白）在 CSV 里
**都只能是空单元格**——所以 CSV **必须**配 codebook，它的 `n_null` / `n_absent` /
`n_blank` 各数各的。JSONL 里三者可分：`null` / 键不存在 / `""`。

## 时间列双写（X8）

每个 `*_at` 时间列**双写**：原值保持 epoch 秒 int；紧跟一列 `<列名>_sh`，形态由
`cli._fmt_time` 给（`Asia/Shanghai` + `+08:00`）。没有 `+08:00` 的话，同一个串会被
读成 UTC、整整差 8 小时，而且**不会有任何判据红**——所以要专门钉。

⚠️ 因此本命令写出的列**比"库里声明的列"多**：真库 `answer` 的 12 个声明列（不含
`body_html`）在导出里是 **14 列**（多出 `created_at_sh` / `updated_at_sh`）。设计稿
§1.3 的 `312,115 B / 12 列` 是**原始列**的 JSONL 读数（没有双写那两列）；本命令按 X8
把双写列写出去，字节数会多出这两列的部分（报告里两个数都记）。

## 漏斗是真的

`funnel` 的每一层都是**这一次真的发生了的读数**：`--kind` 的「活行」来自
`live_rows(kind)`（`--at` 小于当前提交点时取该版本可见行数）、「墓碑」来自提交点行数
减活行；`--from-query` 的「图遍历节点 / 关系侧候选 / 向量活行 / 真打分」直接取
`HybridResult` 自带的 `plan` / `work`，**不重算**。`区过滤` 是这一块以前**静默**的
那一层：`_filter_to_workspace` 丢 10 条里的 7 条时什么都不说，而导出的数据集里就只剩
3 条——漏斗是它的立命之处。

**历史版本不报「墓碑」那一层**：`--at` 小于当前提交点时，"那一刻死掉的行数"要逐行查
`born_seq` / `dead_seq`（O(N²)），而当前提交点的行数减活行**不是**那个数（差值里混着
"后来才出生的行"）。不报比报一个错的强；`--at` 等于当前提交点时这一层照常给。

## 审计：**本命令不写审计**（D-59 ⑧）

导出是**读**：它一个字节都不改库，也不改旁路库。审计表记的是"谁改了库里的什么"，
把"我导过一次"记进去会让一条只读命令在 `--app-db` 上产生副作用——与 `mm-audit`
不写审计、`mm-snapshot` 不写审计同一条理由。`--app-db` 在这里只用来解析登录身份
（`mm-*` 一律要求登录）。

## 不调 `mm-stats`

manifest 的每个数都从引擎属性直接读（`head` / `vector_space_dim` /
`embedding_recorded` / `live_rows` / 提交点）。`mm-stats --json` 在真库上是
**1,070,619 B / 209 ms**，是整份 manifest 的一千倍。
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from sentidb import __version__, appdb, cli
from sentidb.identity import EntityKey
from sentidb.result import SYNTHETIC as _RESULT_SYNTHETIC
from sentidb.storage.segment_kind import UsageError

#: manifest 的格式名（跨版本可读的契约标记）。
EXPORT_FORMAT = "sentidb-export/1"
#: 数据文件的两种形态。
FORMATS: tuple[str, ...] = ("jsonl", "csv")
#: 向量编码的三档（缺省 `none`：不导出向量）。
VECTOR_MODES: tuple[str, ...] = ("none", "text", "f32b64")
#: 缺省的字节上界（256 MiB）。先序列化到内存、过闸、再临时文件 + `os.replace` 落盘。
DEFAULT_MAX_BYTES = 256 * 1024 * 1024
#: 这一列**缺省不导出**（除非 `--with-html`）：它占全库列字符的 49.1%，而研究者要的是
#: 文本不是标记。判据只钉"默认没有、`--with-html` 有、差额等于实测字节"。
HTML_COLUMN = "body_html"
#: 恒在的**身份列**（不计入 `counts.columns`：它不是一个数据列，是这行属于哪一类）。
KIND_COLUMN = "kind"
#: 时间列的双写后缀（原值保持 epoch 秒 int；后缀列是 `cli._fmt_time` 的形态）。
TIME_SUFFIX = "_sh"
#: 行数超过它就不算去重值（`n_distinct` 写 `—`，并在 note 里说"太大不算"）。
N_DISTINCT_LIMIT = 10_000
#: codebook 的列（固定，顺序即语义）。
CODEBOOK_FIELDS: tuple[str, ...] = (
    "kind", "column", "declared", "json_type", "n_rows", "n_present", "n_null",
    "n_blank", "n_absent", "n_distinct", "unit", "note")
#: `--columns` / `--from-query` 能点名的**合成列**（不是 `schema.json` 声明的列）。
#: **名字的唯一出处是 `sentidb/result.py` 的 `SYNTHETIC`**（这里不再维护第二份）；
#: `kind` 是恒在的身份列（它也不是声明列，所以也算在这里）。
SYNTHETIC_COLUMNS: tuple[str, ...] = ("kind", *_RESULT_SYNTHETIC)

#: 哪个**来源**真的供得出某个合成列。不在表里的 ⇒ **谁也不供**（点名它 ⇒ 3）。
#: 为什么必须有这张表：`SYNTHETIC_COLUMNS` 只回答"这个名字合不合法"，而"这一次供不供得出"
#: 是另一件事——把它当合法就写出去，会得到**一整列空值**的 CSV（表头里有、每一行都没有），
#: 那正是本仓反复抓过的"表头说了、数据没有"的假读数。
SYNTHETIC_SUPPLIERS: dict[str, tuple[str, ...]] = {
    "kind": ("kinds", "ids", "query"),
    "score": ("query",),
}

#: codebook 里那几条**写死、可判**的人话（规则顺序即优先级）。
NOTE_ALL_NULL = "整列都是 null：这一列在库里从没被填过，不要拿它做统计"
NOTE_MIXED = "同一列出现多种类型：下游按文本读会静默转型"


# ================================================================ 请求

@dataclass(frozen=True)
class ExportRequest:
    """一次导出的**全部输入**（取数只看它，不看命令行）。

    `columns=None` 是"缺省列集"（该 kind 的全部声明列去掉 `body_html`，除非
    `with_html`）；给了就是**用户写的那一份**且顺序就是表头顺序。
    """

    kinds: tuple[str, ...] = ()
    query: str | None = None
    ids: tuple[str, ...] = ()
    result: str | None = None
    #: `--from` 时这份制品自己的列（handler 从 `read_rows` 的漏斗上取回来再填）。
    result_columns: tuple[str, ...] | None = None
    columns: tuple[str, ...] | None = None
    with_html: bool = False
    fmt: str = "jsonl"
    vectors: str = "none"
    at: int | None = None
    limit: int = 0
    offset: int = 0
    workspace: str | None = None
    allow_missing: bool = False
    bom: bool = True
    max_bytes: int = DEFAULT_MAX_BYTES

    @property
    def source(self) -> str:
        """`kinds` / `query` / `ids` / `result` 四选一（由字段本身决定，不另存状态）。"""
        if self.query is not None:
            return "query"
        if self.ids:
            return "ids"
        if self.result is not None:
            return "result"
        return "kinds"


class Funnel(list):
    """漏斗读数（`list[dict]`）＋ `--from-ids` 的缺失名单。

    缺失**不是行**，所以它不进 `rows`；挂在漏斗上让 `read_rows` 对三个来源保持
    `(rows, funnel)` 这一个形状。其余来源的 `missing` 是空列表。
    """

    def __init__(self, stages, *, missing=(), columns=()):
        super().__init__(stages)
        self.missing: list[str] = list(missing)
        #: `--from` 时这份制品自己的列（handler 拿它当"这一次的声明列"；
        #: 其余来源是空元组——它们从 `store.columns_of` 推）。
        self.columns: tuple[str, ...] = tuple(columns)


# ================================================================ 列

def resolve_columns(store, kinds, request: ExportRequest) -> tuple[str, ...]:
    """这一份导出会出现的**列**（顺序即表头顺序；不含恒在的 `kind`）。

    * **`--from NAME`（第四来源）**：列集 = **制品 manifest 里那份 `rows.columns`**
      （制品是自描述的快照；不重新从 `store.columns_of` 推——那样会把"制品没带"的列
      凭空补成一列 null）。`--columns` 点名制品里没有的列 ⇒ **3**。
    * 显式 `--columns`：**用户给的顺序就是表头顺序**，未知列 ⇒ `UsageError`（3）
      并列出这个库有的列——**绝不静默忽略**（表头少一列却没人报，是最难发现的一类错）；
    * 缺省：各 kind 的声明列按 kind 顺序取**并集**（多 kind 混排时一张表一个表头），
      去掉 `body_html`（除非 `with_html`）；
    * 时间列（`*_at`）**紧跟**一列 `<列名>_sh`（双写；见模块 docstring 的 X8 一节）。

    合成列（`kind` / `score`）只在用户显式点名时进入结果；`score` 只有
    `--from-query` 有（库里的行没有这一列）。
    """
    if request.source == "result":
        # `src_id` **恒定导出**：它是行的身份（制品文件里也一直有它），而
        # `rows.columns` 只装数据列（`result.IDENTITY_COLUMNS` 那一刀）。少导它
        # 就等于交付一份"每一行都认得出来、但不知道是谁"的数据集。
        declared = ["src_id"] + [column for column in (request.result_columns or ())
                                 if column != "src_id"]
        companions = tuple(column + TIME_SUFFIX for column in declared
                           if column.endswith("_at"))
        if request.columns is not None:
            unknown = [column for column in request.columns
                       if column not in declared and column not in SYNTHETIC_COLUMNS
                       and column not in companions]
            if unknown:
                raise UsageError(
                    f"--columns 里有这份制品没有的列：{'、'.join(unknown)}"
                    f"（制品 `{request.result}` 的列：{' / '.join(declared) or '（没有数据列）'}）"
                    "——**不会**静默忽略它：表头少一列而没人报，下游会把缺列当成没有这一项")
            return _with_time_companions(_unique(request.columns))
        return _with_time_companions(_unique(declared))
    declared: list[str] = []
    for kind in kinds:
        for column in store.columns_of(kind):
            if column not in declared:
                declared.append(column)
    companions = tuple(column + TIME_SUFFIX for column in declared if column.endswith("_at"))
    if request.columns is not None:
        unknown = [column for column in request.columns
                   if column not in declared and column not in SYNTHETIC_COLUMNS
                   and column not in companions]
        if unknown:
            raise UsageError(
                f"--columns 里有这个库没有的列：{'、'.join(unknown)}"
                f"（{(' / '.join(kinds)) or '这个库'} 的列：{' / '.join(declared)}）"
                "——**不会**静默忽略它：表头少一列而没人报，下游会把缺列当成没有这一项")
        if "score" in request.columns and request.source != "query":
            raise UsageError(
                "`score` 只有 --from-query 有：它是查询给的名次分，不是库里的列"
                "（整表导出的行里没有它）")
        unavailable = [column for column in dict.fromkeys(request.columns)
                       if column in SYNTHETIC_COLUMNS
                       and request.source not in SYNTHETIC_SUPPLIERS.get(column, ())]
        if unavailable:
            raise UsageError(
                f"这些合成列**这一类来源供不出来**：{'、'.join(unavailable)}"
                f"（来源是 `{request.source}`；供得出的来源："
                + "、".join(f"{column}←{'/'.join(SYNTHETIC_SUPPLIERS[column])}"
                           for column in unavailable if column in SYNTHETIC_SUPPLIERS)
                + "）——写出去会是一整列空值：表头说了、数据没有，那是最难发现的一类错")
        return _with_time_companions(_unique(request.columns))
    columns: list[str] = []
    for kind in kinds:
        for column in store.columns_of(kind):
            if column == HTML_COLUMN and not request.with_html:
                continue
            columns.append(column)
    return _with_time_companions(_unique(columns))


def _unique(columns) -> tuple[str, ...]:
    """按给入顺序去重（`--columns src_id,src_id` 不该出现两个同名列）。"""
    seen: list[str] = []
    for column in columns:
        if column not in seen:
            seen.append(column)
    return tuple(seen)


def _with_time_companions(columns: tuple[str, ...]) -> tuple[str, ...]:
    """在每个 `*_at` 列后面紧跟一列 `<列名>_sh`（用户已经显式给了就不重复加）。"""
    out: list[str] = []
    for column in columns:
        out.append(column)
        companion = column + TIME_SUFFIX
        if column.endswith("_at") and companion not in columns:
            out.append(companion)
    return tuple(out)


# ================================================================ 取数

def read_rows(store, request: ExportRequest, *, statement=None,
              members: set[tuple[str, str]] | None = None,
              ws_id: str | None = None,
              allow_stale: bool = False) -> tuple[list, Funnel]:
    """**唯一的取数口**：`(rows, funnel)`。

    `rows` 的每一项是 `(kind, EntityKey, 行字典)`；`funnel` 是这一次**真的发生了的**
    读数（列表顺序即漏斗顺序，每层带 `stage` 与 `n`）。三个来源三个分支，都落到
    "一行一行交出去"这一件事上：

    * `--kind`：`live_rows(kind) == 0` 时**不调** `all_rows`（后者会懒建 0 字节行段，
      `mm-info` 的 R3 是同一个洞）；否则整表读一次（`--at` 走视图的 `all_rows`，
      D-90 的批量口——逐行 `get_row` 是 O(N²)）；
    * `--from-query`：`statement.run(store)` 的 `HybridResult`；漏斗直接取它的
      `plan` / `work`，**不重算**；
    * `--from-ids`：逐个 `get_row`（名单本来就是一条条给的）；不存在 / 墓碑 ⇒ 缺失。

    `members` 非 `None` 时按工作区成员集过滤，丢了几条**记在漏斗的「区过滤」层**
    （这一层以前是静默的）。
    """
    at = int(store.head if request.at is None else request.at)
    if at > int(store.head):
        raise UsageError(
            f"--at {at} 越过了当前提交点（这个库现在是第 {int(store.head)} 版）——"
            "`AS OF` 只回答**已经提交过**的时刻；越界导空会把它伪装成「那一版什么都没有」")
    view = None if at == int(store.head) else store.read_at(at)
    if request.source == "query":
        return _read_query(store, request, statement, members=members, ws_id=ws_id)
    if request.source == "ids":
        return _read_ids(store, request, view, members=members)
    if request.source == "result":
        return _read_result(store, request, members=members,
                            allow_stale=allow_stale)
    return _read_kinds(store, request, view, at, members=members)


def _read_result(store, request: ExportRequest, *,
                 members: set[tuple[str, str]] | None = None,
                 allow_stale: bool = False) -> tuple[list, Funnel]:
    """`--from NAME`：**第四来源**——一份制品（快照，不是重查）。

    行的形状与另外三个来源一致：`(kind, key, 行字典)`。`key` 由 `result.to_pairs`
    给（`origin=rows`/`keys` 是 `EntityKey`，`groups` 是 `GroupKey`）——`groups` 那一档
    因此能**导出**（它是 D-01 明写的"分组表能被交付"），但它没有向量，`--vectors`
    在 `_request_of` 里就被拒了。

    **不查库里的活行**：制品是快照。一行在库里已经被删了，它仍然是这份研究里的一行
    （要"当前还在不在"请用 `mm-status`，那是另一件事）。
    """
    from sentidb import result as result_module

    result = result_module.read_result(store, str(request.result),
                                       allow_stale=bool(allow_stale))
    items = [(row["kind"], key, row)
             for key, row in result_module.to_pairs(result)]
    funnel = [{"stage": "结果", "n": len(items)}]
    kept, dropped = _filter_rows(items, members)
    funnel.append({"stage": "区过滤", "n": dropped})
    before = len(kept)
    kept = _slice(kept, 0, request.limit)
    funnel.append({"stage": "limit", "n": before - len(kept)})
    funnel.append({"stage": "导出", "n": len(kept)})
    return kept, Funnel(funnel, columns=result.columns)


def _read_kinds(store, request: ExportRequest, view, at: int, *,
                members: set[tuple[str, str]] | None = None) -> tuple[list, Funnel]:
    """整表 / 按版本整表：`--kind` 那条路。"""
    committed = dict(store.commit_point["committed_rows"])
    rows: list = []
    live_total = 0
    dead_total = 0
    for kind in request.kinds:
        committed_n = int(committed.get(kind, 0))
        if at == int(store.head):
            live = int(store.live_rows(kind))
        else:
            # 历史版本：可见行数只能由这一次读的结果说（`live_rows` 说的是当前提交点）。
            live = None
        at_rows = []
        if (live is None or live != 0) and committed_n > 0:
            at_rows = store.all_rows(kind) if view is None else view.all_rows(kind)
        if live is None:
            live = len(at_rows)
        live_total += live
        if at == int(store.head):
            # 墓碑 = 提交点里的行数 - 活行。**当前提交点**上这个差值只可能是墓碑。
            dead_total += max(0, committed_n - live)
        rows.extend((kind, key, row) for key, row in at_rows)
    order = {kind: index for index, kind in enumerate(request.kinds)}
    rows.sort(key=lambda item: (order[item[0]], cli._order_value(item[1].src_id)))
    funnel = [{"stage": "活行", "n": live_total}]
    if at == int(store.head):
        funnel.append({"stage": "墓碑", "n": dead_total})
    rows, dropped = _filter_rows(rows, members)
    funnel.append({"stage": "区过滤", "n": dropped})
    before = len(rows)
    rows = _slice(rows, request.offset, request.limit)
    funnel.append({"stage": "limit", "n": before - len(rows)})
    funnel.append({"stage": "导出", "n": len(rows)})
    return rows, Funnel(funnel)


def _read_query(store, request: ExportRequest, statement, *,
                members: set[tuple[str, str]] | None = None,
                ws_id: str | None = None) -> tuple[list, Funnel]:
    """`--from-query`：**复用** `querylang` 的编译产物与执行管道。"""
    if statement is None:                       # pragma: no cover - CLI 一定传
        raise UsageError("--from-query 缺一条解析好的语句")
    if getattr(statement, "explain", False):
        raise UsageError(
            "导出不接受 EXPLAIN 语句：EXPLAIN 给的是计划、不是结果集"
            "（去掉 EXPLAIN 再导，或用 mm-query 看计划）")
    result = statement.run(store)
    kind = str(statement.kind)
    returned = len(result)
    # 工作区过滤：**与 mm-query 同一句**（同一份成员集语义、同一句"全被丢掉"的告警）。
    rows = cli._filter_to_workspace(list(result), members, kind, ws_id)
    dropped = returned - len(rows)
    funnel = [
        {"stage": "图遍历节点", "n": int(result.work.get("graph_nodes", 0))},
        {"stage": "关系侧候选", "n": int(result.plan.m_rows)},
        {"stage": "向量活行", "n": int(result.plan.n_live)},
        {"stage": "真打分", "n": int(result.work.get("vector_scored", 0))},
        {"stage": "返回", "n": returned},
        {"stage": "区过滤", "n": dropped},
    ]
    items = [(kind, EntityKey(kind, row["src_id"]), row) for row in rows]
    before = len(items)
    items = _slice(items, 0, request.limit)
    funnel.append({"stage": "limit", "n": before - len(items)})
    funnel.append({"stage": "导出", "n": len(items)})
    return items, Funnel(funnel)


def _read_ids(store, request: ExportRequest, view, *,
              members: set[tuple[str, str]] | None = None) -> tuple[list, Funnel]:
    """`--from-ids`：名单里逐条取行；不存在 / 墓碑 ⇒ 缺失（默认 ⇒ 3，一个文件都不写）。"""
    items: list = []
    missing: list[str] = []
    for line in request.ids:
        found, raw = _lookup_id(store, view, line)
        if found is None:
            missing.append(raw)
        else:
            items.append(found)
    if missing and not request.allow_missing:
        raise UsageError(
            f"名单里有 {len(missing)} 个 id 在这个库里没有活行：{'、'.join(missing)} ——"
            "**一个文件都不写**（一份『少了 3 条但长得一模一样』的数据集是最难发现的错）；"
            "确认接受缺这几条，请加 --allow-missing（manifest 会把缺的 id 与条数各记一份）")
    funnel = [{"stage": "名单", "n": len(request.ids)},
              {"stage": "缺失", "n": len(missing)}]
    kept, dropped = _filter_rows(items, members)
    funnel.append({"stage": "区过滤", "n": dropped})
    before = len(kept)
    kept = _slice(kept, 0, request.limit)
    funnel.append({"stage": "limit", "n": before - len(kept)})
    funnel.append({"stage": "导出", "n": len(kept)})
    return kept, Funnel(funnel, missing=missing)


def _lookup_id(store, view, line: str):
    """名单里的一行 → `((kind, key, row) | None, 原始写法)`。

    允许两种写法：`编号` 与 `类型/编号`（也收 `类型,编号` / 类型 + 制表符）。**裸编号**
    只在**恰好一类**里找得到时才算数：同一个数字在 `answer` 与 `pin` 里都存在时**不猜**
    ——猜错会导出一条**看起来对**的行，而它属于另一个身份空间。
    """
    kind, raw = _split_id(line)
    if kind is not None:
        kinds = store.kinds()
        if kind not in kinds:
            raise UsageError(
                f"名单里的 `{kind}/…` 指的是这个库没有的一类（有的是：{' / '.join(kinds)}）")
        try:
            key = EntityKey(kind, raw)
        except ValueError as exc:
            raise UsageError(f"名单里的 {line!r} 不是 {kind} 的合法编号：{exc}") from None
        row = _get_row(store, view, key)
        return (None, line) if row is None else ((kind, key, row), line)
    hits = []
    for candidate in store.kinds():
        try:
            key = EntityKey(candidate, raw)
        except ValueError:                       # 这个 kind 的 id 空间不认这种写法
            continue
        row = _get_row(store, view, key)
        if row is not None:
            hits.append((candidate, key, row))
    if not hits:
        return None, line
    if len(hits) > 1:
        names = " / ".join(kind for kind, _key, _row in hits)
        raise UsageError(
            f"名单里的 {raw} 在 {names} 里都有：请写成 `类型/{raw}` 指明是哪一类"
            "——两类的编号是两套空间，猜一个会导出一条属于另一个身份的行")
    return hits[0], line


def _get_row(store, view, key: EntityKey):
    """按 `--at` 取一行：当前提交点走主键索引；历史版本走视图的 `get_row`。"""
    return store.get_row(key) if view is None else view.get_row(key)


def _split_id(line: str) -> tuple[str | None, str]:
    """`类型/编号` → `(类型, 编号)`；裸编号 → `(None, 编号)`。"""
    for separator in ("/", ",", "\t"):
        if separator in line:
            kind, _, raw = line.partition(separator)
            return kind.strip(), raw.strip()
    return None, line.strip()


def _filter_rows(items: list, members: set[tuple[str, str]] | None) -> tuple[list, int]:
    """按工作区成员集过滤 `(kind, key, row)`；返回 `(留下的, 丢掉几条)`。"""
    if members is None:
        return items, 0
    kept = [item for item in items
            if (item[0], str(item[1].src_id)) in members]
    return kept, len(items) - len(kept)


def _slice(items: list, offset: int, limit: int) -> list:
    """`offset` / `limit`（`limit=0` = 不限）。"""
    if offset:
        items = items[offset:]
    if limit:
        items = items[:limit]
    return items


# ================================================================ 记录与两个 writer

def build_records(store, request: ExportRequest, rows: list,
                  columns: tuple[str, ...], *, view=None) -> list[dict]:
    """`(kind, key, row)` → 一条**可序列化**的记录（字段名即列名）。

    * `kind` 恒在（多 kind 混排时它是身份的一半；单 kind 时它是一个常量）；
    * 给的列**缺键就不写它**（不是写 `null`）：键的缺失是有信息的；
    * 每个 `*_at` 时间列**双写**：原值保持 epoch 秒 int，另加一列 `*_sh`，形态由
      `cli._fmt_time` 给（`Asia/Shanghai` + `+08:00`）——**不在这里 `strftime`**；
    * `--vectors` 给向量列（`vector` 文本 / `vector_b64` f32-base64）；这一行没有
      可见向量就**不写**那一列。
    """
    records: list[dict] = []
    for kind, key, row in rows:
        record: dict = {KIND_COLUMN: kind}
        for column in columns:
            if column == KIND_COLUMN:
                continue
            if column in row:
                record[column] = row[column]
        for column in columns:
            if column.endswith(TIME_SUFFIX):
                # 用户**只**点名了 `created_at_sh`（没给基础列）：也照样按 `_fmt_time` 算。
                base = column[:-len(TIME_SUFFIX)]
                value = row.get(base)
                if base in row and isinstance(value, (int, float)) \
                        and not isinstance(value, bool):
                    record[column] = cli._fmt_time(value)
                continue
            if not column.endswith("_at"):
                continue
            value = row.get(column)
            if column in row and isinstance(value, (int, float)) \
                    and not isinstance(value, bool):
                record[column + TIME_SUFFIX] = cli._fmt_time(value)
        if request.vectors != "none" and key.has_vector:
            vector = (view.get_vector(key) if view is not None
                      else store.get_vector(key))
            if vector is not None:
                record[vector_column(request.vectors)] = _encode_vector(
                    vector, request.vectors)
        records.append(record)
    return records


def vector_column(mode: str) -> str:
    """`--vectors` 的列名：文本档 `vector`，f32-base64 档 `vector_b64`。"""
    return "vector_b64" if mode == "f32b64" else "vector"


def _encode_vector(vector, mode: str) -> str:
    """向量 → 一个单元格。`text`：`%.6f` 逗号分隔；`f32b64`：小端 4 字节浮点 + base64。

    维度**不写死**：取的就是传进来那条向量的长度（它来自库的向量空间）。
    """
    values = [float(value) for value in vector]
    if mode == "f32b64":
        return base64.b64encode(
            struct.pack(f"<{len(values)}f", *values)).decode("ascii")
    return ",".join(f"{value:.6f}" for value in values)


def render_csv(headers, rows, *, bom: bool = True) -> bytes:
    """**全仓唯一的 CSV writer**（RFC 4180：`\\r\\n` + 最小引用 + 可选 BOM）。

    方言只有一个，而且是 `csv.writer` 的**默认**引用策略：默认值不需要写参数，
    两处各写一次就会漂；要"全引用"就得在每处都显式写 `QUOTE_ALL`，那是迟早会漏的一行。
    最小引用下，含 `,` / `"` / `\\r` / `\\n` 的格子被引号包起来，**格子里的换行原样留下**
    ——多行正文因此仍是一个单元格（`csv.reader` 读回来的记录数 == 行数）。
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([_csv_cell(value) for value in headers])
    for row in rows:
        writer.writerow([_csv_cell(value) for value in row])
    data = buffer.getvalue().encode("utf-8")
    return (b"\xef\xbb\xbf" + data) if bom else data


def _csv_cell(value) -> str:
    """一格的文本：`None` ⇒ 空串（CSV 的宿命，codebook 负责说清）；其余按值写。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return _json_text(value)


def render_jsonl(records) -> bytes:
    """**全仓唯一的 JSONL writer**（一行一条记录；`sort_keys=True` + `ensure_ascii=False`）。

    排序键固定、不写时间戳、不写文件名：同一批记录两次序列化**逐字节相同**（E3 的
    跨进程判据靠它）。0 条 ⇒ **空文件**（不是一行 `null`）。
    """
    if not records:
        return b""
    return ("\n".join(_json_text(record) for record in records) + "\n").encode("utf-8")


def _json_text(value, *, indent=None) -> str:
    """本文件**唯一**的 `json.dumps` 调用点（JSONL 与 manifest 共用同一套键序）。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=indent)


# ================================================================ 变量字典

def build_codebook(rows: list, columns: tuple[str, ...], *, kind: str,
                   declared: tuple[str, ...]) -> list[dict]:
    """变量字典：**每列一行**（三态分开计数 + 一句人话）。

    `rows` 是这一类的记录（已序列化形态的 dict）；`declared` 是 `schema.json` 给这个
    kind 声明的列（决定 `declared` 那一格 Y/N——合成列如 `kind` / `score` / `vector` /
    `*_sh` 在这里是 N）。

    三态口径（这是 codebook 的灵魂：它是"口径"而不是元数据）：

    * `n_present`：键在行里；
    * `n_null`：键在、值是 `null`；
    * `n_blank`：键在、值是空串（`""` 或全空白）；
    * `n_absent`：行里**没有**这个键（与 null 不同：键不存在）。

    `n_distinct` 是**本份导出内**的去重数（不是 `mm-stats --json` 按全表算的那个）；
    行数超过 `N_DISTINCT_LIMIT` 时写 `—` 并在 note 说"太大不算"；`null` 不参与去重
    （它已经由 `n_null` 记着，"整列都是 null" 的列去重数因此是 0）。

    ⚠️ 本文件**不**把上面这段话写进 codebook 的表头：表头是固定的 12 列，而"只有表头 +
    每列一行"是零行导出时的形状契约。口径写在 `--help`、manifest 与这份 docstring 里
    ——那三处都不会让一个 CSV 解析器把一句中文当成一列。
    """
    declared_set = set(declared)
    n_rows = len(rows)
    codebook: list[dict] = []
    for column in columns:
        present = null = blank = absent = 0
        values: set = set()
        types: set[str] = set()
        for row in rows:
            if column not in row:
                absent += 1
                continue
            present += 1
            value = row[column]
            if value is None:
                null += 1
                continue
            if isinstance(value, str) and not value.strip():
                blank += 1
            types.add(_json_type(value))
            values.add(_value_key(value))
        too_many = n_rows > N_DISTINCT_LIMIT
        json_type = _type_label(types)
        codebook.append({
            "kind": kind,
            "column": column,
            "declared": "Y" if column in declared_set else "N",
            "json_type": json_type,
            "n_rows": n_rows,
            "n_present": present,
            "n_null": null,
            "n_blank": blank,
            "n_absent": absent,
            "n_distinct": "—" if too_many else len(values),
            "unit": _column_unit(column),
            "note": _column_note(n_rows=n_rows, n_null=null, n_absent=absent,
                                 n_blank=blank, json_type=json_type, too_many=too_many),
        })
    return codebook


def _json_type(value) -> str:
    """观测到的 JSON 类型（逐值 `type()`；bool 在 Python 里是 int 的子类，先判）。"""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, (list, tuple)):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return type(value).__name__


def _type_label(types: set[str]) -> str:
    """一列的类型集合标签：没有非空值 ⇒ `all_null`；一种 ⇒ 它；多种 ⇒ `mixed`。"""
    if not types:
        return "all_null"
    if len(types) == 1:
        return next(iter(types))
    return "mixed"


def _value_key(value):
    """去重用的键（不可哈希的值退回它的 JSON 文本）。"""
    try:
        hash(value)
    except TypeError:
        return _json_text(value)
    return value


def _column_unit(column: str) -> str:
    """单位/角色的**规则**（不写死列名表：`schema.json` 加了列也不会漏一行）。"""
    if column == KIND_COLUMN:
        return "text"
    if column.endswith("_at"):
        return "epoch_s"
    if column.endswith("_count"):
        return "count"
    if column.startswith("is_"):
        return "flag"
    if column.endswith("_id"):
        return "id"
    return "text"


def _column_note(*, n_rows: int, n_null: int, n_absent: int, n_blank: int,
                 json_type: str, too_many: bool) -> str:
    """那**六条**写死的人话（顺序即优先级；第一条与第五条同一句话）。"""
    if n_rows > 0 and n_null == n_rows:
        return NOTE_ALL_NULL
    if n_absent > 0:
        return f"这 {n_absent} 行没有这个键（与 null 不同：键不存在）"
    if n_rows > 0 and n_blank >= 0.3 * n_rows:
        return (f"空串占 {100.0 * n_blank / n_rows:.1f}%："
                "空串是「抓到了但内容是空」，不是缺失")
    if json_type == "mixed":
        return NOTE_MIXED
    if n_rows > 0 and json_type == "all_null":
        return NOTE_ALL_NULL
    if too_many:
        return f"本份导出超过 {N_DISTINCT_LIMIT} 行，去重值个数太大不算（不是没有值）"
    return ""


# ================================================================ 出处

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stamp(now: float | None = None) -> str:
    """文件名里的时间戳：上海时间 `YYYYMMDD-HHMM`（与查询控制台同一口径）。

    **不自己挑时区**：从 `cli._fmt_time` 的 ISO 串里切年/月/日/时/分——那里已经定死了
    全仓唯一时区（`Asia/Shanghai`），这里再写一个 `+08:00` 就是第二个来源。
    """
    text = cli._fmt_time(time.time() if now is None else now)   # 2026-11-08T12:47:00+08:00
    return text[0:10].replace("-", "") + "-" + text[11:13] + text[14:16]


def _utc_stamp(now: float) -> str:
    """`generated_at_utc`：同一刻的 UTC 形状（`2026-11-08T03:20:00Z`）。"""
    return (datetime.fromtimestamp(float(now), timezone.utc)
            .isoformat(timespec="seconds").replace("+00:00", "Z"))


def bundle_names(tag: str, stamp: str, request: ExportRequest) -> dict[str, str]:
    """三件套（+ 语句）的文件名：**同一个 `<tag>-<stamp>`**，扩展名按格式。"""
    stem = f"{tag}-{stamp}"
    names = {
        "data": f"{stem}.{request.fmt}",
        "codebook": f"{stem}.codebook.csv",
        "manifest": f"{stem}.manifest.json",
    }
    if request.source == "query":
        names["query"] = f"{stem}.query.mmq"
    return names


def build_manifest(*, store, request: ExportRequest, store_label: str,
                   kinds: tuple[str, ...], columns: tuple[str, ...],
                   funnel: list, rows: int, missing: list[str],
                   files: dict[str, bytes], data_bytes: int, command: str, now: float,
                   workspace: str | None) -> dict:
    """出处（manifest）：**每个数都来自引擎属性或这一次真的发生了的读数**。

    三条硬要求：

    1. `as_of` 是**数字**（不是 `"head"`）：写 `"head"` 的 manifest 明天仍然"对"，
       而数据已经变了——那是最坏的一种对；
    2. `files[].sha256` 覆盖数据文件与 codebook（manifest 自己不算：它含
       `generated_at`，两次必然不同）——这是"逐字节可复现"的可判形态；
    3. `tool.command` 是**原文**（从 `sys.argv` 抄一份），不重新拼参数表：重拼的那一份
       迟早与实际执行的不同。
    """
    head = int(store.head)
    return {
        "format": EXPORT_FORMAT,
        "tool": {"name": "sentidb", "version": __version__, "command": command},
        "store": {
            "path": store_label,
            "store_id": appdb.store_id(store.path),
            "head": head,
            "as_of": int(head if request.at is None else request.at),
            "embedding": store.embedding_recorded,
            "vector_dim": store.vector_space_dim,
        },
        "source": {
            "kinds": list(kinds),
            # **真正写出去的那份列**：`kind` 是渲染时加进第一格的，所以它必须算进来。
            # 实测审查抓到的差一列（CSV 表头 15 而这里 14）就是因为它被漏掉了——
            # "manifest 说的列"与"文件里的列"必须逐项对得上，否则合作者数列数就发现不对。
            "columns": ["kind", *_with_time_companions(tuple(columns))],
            "query": request.query,
            "workspace": workspace,
            "format": request.fmt,
            "vectors": request.vectors,
            # 查询的结果集**不承诺**两次给同一个名次（同分候选的次序取决于引擎内部
            # 迭代顺序）：这是登记过的边界，不是缺陷——要严格复现就先落成 id 清单。
            "stable_order": request.source != "query",
        },
        "funnel": [{"stage": stage["stage"], "n": int(stage["n"])} for stage in funnel],
        "counts": {"rows": int(rows),
                   "columns": 1 + len(_with_time_companions(tuple(columns))),
                   "bytes": int(data_bytes)},
        "missing": {"n": len(missing), "ids": list(missing)},
        "files": [{"name": name, "bytes": len(data), "sha256": _sha256(data)}
                  for name, data in files.items() if name != "manifest"],
        "generated_at": cli._fmt_time(now),
        "generated_at_utc": _utc_stamp(now),
    }


# ================================================================ 落盘

def write_bundle(out_dir, files: dict[str, bytes], *, force: bool = False) -> list[Path]:
    """把 `{文件名: 字节}` 写进一个目录：**先拼内存、过闸、再临时文件 + `os.replace`**。

    * `--out` 不存在 ⇒ 新建；存在、是目录 ⇒ 允许；存在、**不是目录** ⇒ `UsageError`（3）；
    * 同名文件已存在且没 `force` ⇒ `UsageError` 并列出是哪几个（不覆盖，可观测）；
    * `force` **只**替换本命令会写的那几个文件名，目录里别的东西一个字节都不动；
    * 失败（`OSError` / 中途异常）⇒ 本次留下的临时文件全部清掉——**不留半成品**。
    """
    out = Path(out_dir).expanduser()
    if out.exists() and not out.is_dir():
        raise UsageError(
            f"--out 已存在且不是一个目录：{out} —— 导出要往一个目录里放几个文件；"
            "给一个目录（不存在就新建），或换一个位置")
    names = list(files)
    clashes = [name for name in names if (out / name).exists()]
    if clashes and not force:
        raise UsageError(
            f"{out} 里已经有这次要写的同名文件：{'、'.join(clashes)} ——"
            "换一个 --out、错开一分钟再导，或者加 --force（**只**替换这几个文件，"
            "目录里别的东西一个字节都不动）")
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    pending: list[str] = []
    try:
        for name in names:
            target = out / name
            handle_fd, temporary = tempfile.mkstemp(
                dir=str(out), prefix=f".{name}.", suffix=".tmp")
            pending.append(temporary)
            with os.fdopen(handle_fd, "wb") as handle:
                handle.write(files[name])
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
            pending.remove(temporary)
            written.append(target)
    finally:
        for temporary in pending:
            try:
                os.unlink(temporary)
            except OSError:                       # pragma: no cover - 清理的尽力而为
                pass
    return written


# ================================================================ 命令行

def _read_text_file(path: str, *, what: str) -> str:
    """读一个用户给的文本文件；读不到 ⇒ **3**（参数/路径错，不是数据状态错）。"""
    try:
        return Path(path).expanduser().read_text(encoding="utf-8")
    except OSError as exc:
        raise UsageError(f"{what} 读不到：{path}（{exc.strerror or exc}）") from None


def _parse_statement(path: str):
    """读并解析一条语句：语法错归一成**用法错误（3）**，消息里是用户写的那一句。"""
    from sentidb.querylang import QuerySyntaxError, parse_query

    source = _read_text_file(path, what="语句文件")
    try:
        return parse_query(source)
    except QuerySyntaxError as exc:
        raise UsageError(str(exc)) from None


def _read_id_list(path: str) -> tuple[str, ...]:
    """名单：一行一个 id（空行与 `#` 开头的注释行跳过；空名单 ⇒ 3）。"""
    lines: list[str] = []
    for raw in _read_text_file(path, what="名单文件").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    if not lines:
        raise UsageError(
            f"名单是空的：{path} —— 一行一个 id；也可以写 `类型/编号`"
            "（例如 pin/2731881552）指明是哪一类")
    return tuple(lines)


def _source_count(args: argparse.Namespace) -> int:
    return sum([bool(args.kind), args.from_query is not None, args.from_ids is not None,
                args.from_result is not None])


def _request_of(args: argparse.Namespace) -> ExportRequest:
    """把命令行归一成 `ExportRequest`（**来源恰好一个**；参数错 ⇒ 3）。"""
    if _source_count(args) != 1:
        raise UsageError(
            "来源**恰好给一个**：--kind（整表）/ --from-query（一条语句）/ "
            "--from-ids（一列编号）/ --from（一份制品）——两个都给时『用哪个』是猜的，"
            "一个都不给就没有数据集")
    if args.limit < 0:
        raise UsageError(f"--limit 不能是负数：收到 {args.limit}（`0` = 不限）")
    if args.offset < 0:
        raise UsageError(f"--offset 不能是负数：收到 {args.offset}")
    if args.max_bytes <= 0:
        raise UsageError(f"--max-bytes 必须为正整数，收到 {args.max_bytes}")
    if args.at is not None and args.at < 0:
        raise UsageError(f"--at 必须为 ≥0 的整数，收到 {args.at}")
    if args.offset and args.kind is None:
        raise UsageError("--offset 只服务 --kind（整表）：名单与语句的顺序是它们自己的")
    if args.at is not None and args.from_query is not None:
        raise UsageError(
            "--from-query 不接受 --at：查询跑的是**当前提交点**，把结果盖上旧版本号 "
            "会让 manifest 说的和数据不是一回事（要固定时刻请先落成 id 清单，再用 "
            "--from-ids --at）")
    if args.from_result is not None:
        if args.at is not None:
            raise UsageError(
                "--from 不接受 --at：制品自带它自己的提交点（manifest 的 store.head），"
                "再盖一个版本号会让 manifest 说的和数据不是一回事")
        if str(args.vectors) != "none":
            raise UsageError(
                "--from 不接受 --vectors：制品里没有向量列（它是行快照），"
                "取向量请从库里取（`--kind … --vectors`）")
        if args.from_ids is not None or args.from_query is not None:
            raise UsageError(
                "--from 与 --from-ids / --from-query 是三套来源，只能给一个")
    columns = None
    if args.columns is not None:
        columns = tuple(part.strip() for part in args.columns.split(","))
        if not columns or any(not part for part in columns):
            raise UsageError(
                f"--columns 要写成逗号分隔的列名（例如 src_id,body_text），收到 {args.columns!r}")
    kinds = tuple(kind for group in (args.kind or []) for kind in group)
    return ExportRequest(
        kinds=kinds, query=args.from_query, result=args.from_result, columns=columns,
        with_html=bool(args.with_html), fmt=str(args.fmt), vectors=str(args.vectors),
        at=args.at, limit=int(args.limit), offset=int(args.offset),
        workspace=args.workspace, allow_missing=bool(args.allow_missing),
        bom=bool(args.bom), max_bytes=int(args.max_bytes))


def _command_line() -> str:
    """`tool.command` 的原文：从 `sys.argv` 抄一份（不重新拼参数表）。"""
    argv = list(sys.argv)
    if "mm-export" in argv:
        argv = argv[argv.index("mm-export"):]
    return " ".join(argv)


def _display(path) -> str:
    """输出里的路径：用户怎么给就怎么显示（缺省不额外解析成绝对路径）。"""
    return str(path)


def _summary_lines(*, request: ExportRequest, out: Path, out_existed: bool,
                   store_label: str, store, as_of: int, kinds: tuple[str, ...],
                   columns: tuple[str, ...], funnel: list, names: dict[str, str],
                   sizes: dict[str, int], digests: dict[str, str],
                   bundle: str = "full") -> list[str]:
    """默认形态（人读）：目标 / 库 / 取数 / 列 / 写，然后两行脚注。"""
    stages = {stage["stage"]: stage["n"] for stage in funnel}
    lines = [f"目标：{_display(out)}（{'已存在' if out_existed else '新建'}）"]
    lines.append(
        f"库：{store_label}（库身份 {appdb.store_id(store.path)}；当前第 {int(store.head)} 版，"
        f"导出第 {as_of} 版）")
    if request.source == "query":
        lines.append(
            f"取数：语句返回 {stages.get('返回', 0)} 条 · 区过滤 {stages.get('区过滤', 0)} 条 · "
            f"超出限额 {stages.get('limit', 0)} 条 → {stages.get('导出', 0)} 条；按查询名次保序")
    elif request.source == "ids":
        lines.append(
            f"取数：名单 {stages.get('名单', 0)} 条 · 缺失 {stages.get('缺失', 0)} 条 · "
            f"区过滤 {stages.get('区过滤', 0)} 条 → {stages.get('导出', 0)} 条；按名单顺序")
    elif request.source == "result":
        lines.append(
            f"取数：结果 `{request.result}` {stages.get('结果', 0)} 条 · "
            f"区过滤 {stages.get('区过滤', 0)} 条 · 超出限额 {stages.get('limit', 0)} 条 → "
            f"{stages.get('导出', 0)} 条；按制品行序（**快照**，不是重查）")
    else:
        dead = stages.get("墓碑")
        dead_text = "" if dead is None else f" · 墓碑 {dead} 条"
        lines.append(
            f"取数：{'、'.join(kinds)} 活行 {stages.get('活行', 0)} 条{dead_text} · "
            f"区过滤 {stages.get('区过滤', 0)} 条 · 超出限额 {stages.get('limit', 0)} 条 → "
            f"{stages.get('导出', 0)} 条；按编号升序")
    omitted = ""
    if not request.with_html and any(HTML_COLUMN in store.columns_of(kind) for kind in kinds):
        omitted = "（不含 body_html；要带它加 --with-html）"
    lines.append(f"列：{len(columns)} 列{omitted}")
    for index, key in enumerate(("data", "codebook", "manifest", "query")):
        if key not in names:
            continue
        prefix = "写：" if index == 0 else "  "
        lines.append(f"{prefix}{names[key]}  {sizes.get(key, 0):,} 字节"
                     f"  sha256 {digests.get(key, '')}")
    if bundle == "data":
        lines.append("⚠️ **这不是交付物**：只写了数据文件——没有变量字典、没有出处，"
                     "别人拿到不能核对（也不能 `mm-repro --check`）。")
        lines.append("要可交付的三件套：去掉 `--bundle data` 重跑。")
        return lines
    lines.append("三件套：数据 + 变量字典 + 出处。出处钉着库身份、版本、命令原文与"
                 "每个文件的 sha256——少一件就引不了。")
    lines.append(f"复现：同一条命令 + 同一个 --at {as_of} ⇒ 数据文件的 sha256 应当相同。")
    return lines


def _cmd_mm_export(args: argparse.Namespace) -> int:
    """`mm-export` 的 handler：参数 → 取数 → 三件套 → 人读摘要。

    **顺序是承重的**：来源与输出目录的检查排在开库之前（"参数根本不合理"与库里的
    数据无关）；取数、序列化、字节闸全部排在 `write_bundle` 之前——失败时**目标目录
    零文件、零 `.tmp`**，"失败不留半成品"因此是结构性的。
    """
    request = _request_of(args)
    # 语句先解析（不碰库）：语法错要在开库之前报，且 `--embedding` 缺失要能提前说清。
    statement = None
    if request.source == "query":
        statement = _parse_statement(str(request.query))
        if statement.text is not None and args.embedding is None:
            raise UsageError(
                "这条语句要用文本算向量（SIMILAR），需要 `--embedding`；或者把语句改成 "
                "`VECTOR 0.1, 0.2, …` 直接给向量"
                "——引擎不猜嵌入模型：换一个模型就换一个向量空间，分数会全变而不报错")
    if args.from_ids is not None:
        # 名单要**先读出来**才知道来源是 ids（`ExportRequest.source` 由字段本身决定）；
        # 这里用 args 判来源，不能用 request.source（那一刻 ids 还是空的）。
        request = replace(request, ids=_read_id_list(str(args.from_ids)))
    out = Path(args.out).expanduser()
    if out.exists() and not out.is_dir():
        raise UsageError(
            f"--out 已存在且不是一个目录：{out} —— 导出要往一个目录里放几个文件；"
            "给一个目录（不存在就新建），或换一个位置")
    store = cli._open_mm_store(args)                 # 唯一库打开入口（含 --store 存在性检查）
    try:
        all_kinds = store.kinds()
        for kind in request.kinds:
            if kind not in all_kinds:
                raise UsageError(
                    f"这个库没有 `{kind}` 这一类（有的是：{' / '.join(all_kinds)}）")
        head = int(store.head)
        at = head if request.at is None else int(request.at)
        if at > head:
            raise UsageError(
                f"--at {at} 越过了当前提交点（这个库现在是第 {head} 版）——"
                "`AS OF` 只回答**已经提交过**的时刻；越界导空会把它伪装成"
                "「那一版什么都没有」")
        if request.at == 0 and head > 0:
            print("⚠️ 导出的是第 0 版（回填快照）：这个库上它没有任何行，"
                  "这一份是空数据集（不是这个库空了）", file=sys.stderr)
        # 工作区：`--from-query` 与 mm-query 同一套（当前区）；整表 / 名单只在
        # **给了** `--workspace` 时生效（与 mm-relational 同一口径）。
        if request.source == "query" or request.workspace is not None:
            # `_mm_workspace_view()` 回**三个**值：`(ws_id, 成员集, 取景锚)`。这里只要前两个
            # ——成员集已经按那个锚截断过了，取景（正文按锚那一版读）本命令不做。
            ws_id, members, _pin = cli._mm_workspace_view(args)
        else:
            ws_id, members = None, None
        request = replace(request, at=at)
        rows, funnel = read_rows(store, request, statement=statement,
                                 members=members, ws_id=ws_id,
                                 allow_stale=bool(args.allow_stale))
        if request.source == "result":
            # 制品的列**只从制品来**（`resolve_columns` 那一条分支用它当"声明列"）。
            request = replace(request, result_columns=tuple(funnel.columns))
        missing = list(getattr(funnel, "missing", []))
        if request.source == "kinds":
            kinds_present = request.kinds
        elif request.source == "query":
            kinds_present = (str(statement.kind),)
        else:
            kinds_present = _unique(kind for kind, _key, _row in rows)
        columns = resolve_columns(store, kinds_present, request)
        if request.vectors != "none":
            columns = _with_vector(columns, vector_column(request.vectors))
        view = None if at == head else store.read_at(at)
        records = build_records(store, request, rows, columns, view=view)
        headers = _headers(request, columns)
        data = (render_jsonl(records) if request.fmt == "jsonl"
                else render_csv(headers, _csv_rows(records, headers), bom=request.bom))
        if len(data) > request.max_bytes:
            raise UsageError(
                f"要写 {len(data):,} 字节、上限 {request.max_bytes:,} 字节"
                "（--max-bytes）——**目标目录里一个文件都没写**、也没有临时文件残留；"
                "要就要加 --max-bytes、或减小导出范围（--kind / --limit / 去掉 --with-html）")
        now = time.time()
        stamp = _stamp(now)
        tag = (request.kinds[0] if request.source == "kinds"
               else {"query": "query", "ids": "ids",
                     "result": f"result-{request.result}"}[request.source])
        names = bundle_names(tag, stamp, request)
        if getattr(args, "bundle", "full") == "data":
            # N-06：**只写数据文件**。不写 manifest 是刻意的——一份 manifest 的
            # `files[]` 里如果有 codebook 的 sha256 却没有那个文件，是**自相矛盾**的
            # 出处，比没有出处更坏（见规划 §4.2）。
            out_existed = out.is_dir()
            write_bundle(out, {names["data"]: data}, force=bool(args.force))
            digest = _sha256(data)
            for line in _summary_lines(
                    request=request, out=out, out_existed=out_existed,
                    store_label=_display(args.store), store=store, as_of=at,
                    kinds=kinds_present, columns=columns, funnel=funnel,
                    names={"data": names["data"]}, sizes={"data": len(data)},
                    digests={"data": digest}, bundle="data"):
                print(line)
            return cli.EXIT_OK
        by_kind: dict[str, list[dict]] = {}
        for (kind, _key, _row), record in zip(rows, records):
            by_kind.setdefault(kind, []).append(record)
        codebook: list[dict] = []
        for kind in kinds_present:
            # **字典要描述真正写出去的每一列**：`kind` 是渲染时加进第一格的合成列，
            # 它也在文件里，所以必须在字典里有一行（否则 15 列的文件配 14 行的字典，
            # 合作者按字典对数会发现少一列）。
            codebook.extend(build_codebook(
                by_kind.get(kind, []),
                ("kind", *_with_time_companions(tuple(columns))), kind=kind,
                declared=tuple(store.columns_of(kind))))
        codebook_bytes = render_csv(
            CODEBOOK_FIELDS,
            [[row[field] for field in CODEBOOK_FIELDS] for row in codebook],
            bom=request.bom)
        files: dict[str, bytes] = {"data": data, "codebook": codebook_bytes}
        if "query" in names:
            files["query"] = _read_text_file(str(request.query), what="语句文件").encode("utf-8")
        named = {names[key]: value for key, value in files.items()}
        manifest = build_manifest(
            store=store, request=request, store_label=_display(args.store),
            kinds=kinds_present, columns=columns, funnel=funnel,
            rows=len(records), missing=missing,
            files={**named, "manifest": b""}, data_bytes=len(data),
            command=_command_line(), now=now, workspace=ws_id)
        manifest_bytes = (_json_text(manifest, indent=2) + "\n").encode("utf-8")
        named[names["manifest"]] = manifest_bytes
        sizes = {key: len(value) for key, value in files.items()}
        sizes["manifest"] = len(manifest_bytes)
        digests = {key: _sha256(value) for key, value in files.items()}
        digests["manifest"] = _sha256(manifest_bytes)
        out_existed = out.is_dir()
        write_bundle(out, named, force=bool(args.force))
        for line in _summary_lines(
                request=request, out=out, out_existed=out_existed,
                store_label=_display(args.store), store=store, as_of=at,
                kinds=kinds_present, columns=columns, funnel=funnel,
                names=names, sizes=sizes, digests=digests):
            print(line)
        return cli.EXIT_OK
    finally:
        store.close()


def _with_vector(columns: tuple[str, ...], extra: str) -> tuple[str, ...]:
    """把向量列追加到列尾（已经在里面就不重复）。"""
    return columns if extra in columns else columns + (extra,)


def _headers(request: ExportRequest, columns: tuple[str, ...]) -> list[str]:
    """CSV 表头：**显式 `--columns` 时就是用户给的那几列**（顺序如给出）；缺省时
    `kind` 恒在第一位（多 kind 混排时它是身份的一半）。"""
    if request.columns is not None:
        return list(columns)
    return [KIND_COLUMN] + [column for column in columns if column != KIND_COLUMN]


def _csv_rows(records: list[dict], headers: list[str]) -> list[list]:
    """记录 → CSV 行（按表头取值；缺键与 `null` 都落到空单元格——CSV 的宿命）。"""
    return [[record.get(header) for header in headers] for record in records]


# ================================================================ 注册

def register(sub) -> None:
    """把 `mm-export` 挂进 `_build_parser()` 的 subparsers（见 `sentidb/mmcmd/__init__.py`）。"""
    parser = sub.add_parser(
        "mm-export",
        help="导出一份可交付的数据集：数据 + 变量字典 + 出处（三件套，钉住提交点）",
        description=(
            "把一次取数交付成**三件能互相印证的东西**：\n"
            "  ① 数据文件（JSONL 或 CSV）：正文原文完整、类型不丢（JSONL 里 null / 缺键 /\n"
            "     空串分得开；CSV 配 ②）；\n"
            "  ② 变量字典（codebook）：每列一行，三种空各一个计数 + 一句人话；\n"
            "  ③ 出处（manifest）：库身份、第几版、命令原文、每层漏斗、每个文件的 sha256。\n"
            "来源三选一：--kind（整表）/ --from-query（一条语句）/ --from-ids（一列编号）。\n"
            "顺序：--kind 按「命令行的类别顺序 × 编号升序」（数字优先）；--from-query 保序；\n"
            "--from-ids 按名单顺序。同一份库 + 同一个 --at 跑两次，数据文件逐字节相同。"),
        epilog=(
            "例：mm-export --store ./mm --out ./交付 --kind answer\n"
            "     mm-export --store ./mm --out ./交付 --kind answer --kind pin --format csv\n"
            "     mm-export --store ./mm --out ./交付 --from-query 语句.mmq --embedding bge\n"
            "     mm-export --store ./mm --out ./交付 --from-ids ids.txt --allow-missing\n"
            "退出码：0 导出成功（含 0 行）；3 用法/参数错（含未知列、--at 越界、字节上限、\n"
            "同名文件已存在）；1/2/4/5 库打不开/忙/损坏/版本不认识。"),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="多模型库目录（必须是已存在的库；不会替你在空路径上建一个）")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    parser.add_argument("--out", required=True, metavar="DIR",
                        help="产物目录：不存在就新建；已有同名文件且没 --force ⇒ 3")
    parser.add_argument("--kind", action="append", nargs="+", default=None, metavar="KIND",
                        help="整表来源（可多值：`--kind answer pin`；顺序就是记录顺序）")
    parser.add_argument("--from-query", default=None, metavar="FILE",
                        help="语句来源：从文件读一条 FIND … 语句（与 mm-query 同一条管道）")
    parser.add_argument("--from-ids", default=None, metavar="FILE",
                        help="名单来源：一行一个 id；可写 `类型/编号` 指明是哪一类")
    parser.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                        help="--from 的制品是在更早一版上算的也认下")
    parser.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                        help="**第四来源**：一份制品（`<store>/.results/<NAME>.jsonl`）。"
                             "列集就是制品的 `rows.columns`；与 --at / --vectors 不能同时给")
    parser.add_argument("--format", dest="fmt", choices=FORMATS, default="jsonl",
                        metavar="jsonl|csv", help="数据文件形态（缺省 jsonl；csv 带 BOM）")
    parser.add_argument("--bundle", choices=("full", "data"), default="full",
                        metavar="full|data",
                        help="full = 三件套（缺省，逐字节同今天）；"
                             "data = **只写数据文件**（N-06）——刻意不给变量字典与出处，"
                             "所以它不是一件可交付物，也不能 `mm-repro --check`")
    parser.add_argument("--columns", default=None, metavar="A,B,C",
                        help="导出哪些列（逗号分隔；顺序即表头顺序）。缺省 = 该类的全部声明列"
                             "去掉 body_html。未知列 ⇒ 3（**绝不静默忽略**）")
    parser.add_argument("--with-html", action="store_true",
                        help="把 body_html 也导出去（全库量级 +514,197 字节；缺省不带）")
    parser.add_argument("--vectors", choices=VECTOR_MODES, default="none",
                        metavar="none|text|f32b64",
                        help="向量：none（缺省）/ text（每个值 6 位小数、逗号分隔）/ "
                             "f32b64（小端 f32 + base64）")
    parser.add_argument("--at", type=int, default=None, metavar="SEQ",
                        help="导哪一版（缺省 = 当前提交点）。越界 ⇒ 3；`0` = 回填快照（新库上是空的）")
    parser.add_argument("--limit", type=int, default=0, metavar="N",
                        help="最多导 N 行（缺省 0 = 不限）")
    parser.add_argument("--offset", type=int, default=0, metavar="N",
                        help="跳过前 N 行（只服务 --kind）")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES, metavar="N",
                        help=f"数据文件的字节上限（缺省 {DEFAULT_MAX_BYTES:,}；超了 ⇒ 3，"
                             "目标目录零文件、无临时文件）")
    parser.add_argument("--workspace", default=None, metavar="WS",
                        help="只导这个工作区里的行（整表 / 名单）；语句来源走当前工作区")
    parser.add_argument("--allow-missing", action="store_true",
                        help="名单里有不存在的 id 时继续导（缺的记进 manifest）；缺省宁停不混")
    parser.add_argument("--no-bom", dest="bom", action="store_false", default=True,
                        help="CSV 不带 BOM（缺省带：Excel 打开中文表头不乱码）")
    parser.add_argument("--force", action="store_true",
                        help="覆盖同名的那几个文件（**只**覆盖它们，目录里别的东西不动）")
    parser.add_argument("--embedding", choices=["hash", "bge"], default=None,
                        help="只有 --from-query 需要它（把 SIMILAR 的文本编成向量）；"
                             "整表 / 名单不需要模型")
    parser.set_defaults(handler=_cmd_mm_export)
