"""段类型：一次 `commit()` 覆盖多种数据模型。

## 为什么需要它

spec §4.2 说得很直接：**提交机制已经有了**（线 3 的临时文件 + `os.replace` +
孤儿不可达，而且是真进程 kill 演练出来的），缺的只有一样——**段表知道这一段是什么**。
原文那句是："不需要新的提交机制，只需要给段表加『这一段是什么类型』。"

## 为什么用注册表而不是字符串字面量

段类型的**后缀**会被 `orphan_files()` 用来判断"这个孤儿文件是什么"，所以后缀必须
**唯一**：两种类型撞了后缀，孤儿检测就会把一种段误认成另一种，而那种错误只在崩溃
恢复时才现形（正常跑完全看不出来）。用注册表 + 一条"后缀不重复"的用例把它挡住。

注册表同时回答了第二个问题：**这个类型有哪些派生结构**。派生结构是封存时构建、
与事实来源逐条相符的东西（spec §6 的 I-MODEL），它们和主文件一样必须进孤儿报告
——漏掉一个后缀，崩溃残留的那半个派生结构就永远不会被清扫。

## 缺 kind 的段表 = 线 3 的向量段

`data/` 里存着线 3 建的库，它们的段表**没有 `kind` 字段**。兼容裁定只有一条：
**字段缺失 ⇒ 向量段**（那时的段表只可能是向量段）。反过来，字段**在**、值却是一个
没注册的名字 ⇒ **当场报错，不许兜底**：兜底会把"拼错了类型"变成"静默查错实体"，
而那种错误一路走到查询结果里才会露面。
"""
from __future__ import annotations

import struct
from enum import Enum

from sentidb.storage.lockfile import DataDirBusy


class Busy(DataDirBusy, ValueError):
    """**这个数据目录已经被另一个活着的写者占着**（spec-1 §10.2 ① / ④）。

    住在这一层而不是 `lockfile.py`：`lockfile` 的 `acquire()` 只抛内部的
    `DataDirBusy`，由**多模型库**转抛 `Busy`（Z10 的裁定）。反过来让 `lockfile`
    直接抛 `Busy` 会造 `segment_kind ↔ lockfile` 的 import 环（`Busy` 要继承
    `lockfile.DataDirBusy`）。所以方向只有一条：本模块 import `lockfile`。

    **双继承是承重的，不是顺手**：
    * `DataDirBusy`：锁模块的基类型，`pytest.raises(DataDirBusy)` 与
      `except DataDirBusy` 都还接得住本类（`tests/test_mm_lock.py` 钉着
      `issubclass(Busy, DataDirBusy)`）；
    * `ValueError`：与 `UnsupportedFormat` / `Corrupt` 同一层，CLI 的统一错误出口
      本来就把 `ValueError` 打成"错误：…"。

    退出码 `2`（`BUSY`）由 `cli.py` 的码表兑现（`EXIT_BUSY`）：`main()` 用
    `except (Busy, DataDirBusy)` **一次收两族**——锁模块抛 `DataDirBusy`，多模型库
    把它转抛成本类。两个名字今天**没有可观察差异**（同一句话、同一个码），所以合成一条；
    本类写进那个元组只是把"多模型库对外承诺的类型"点出来，**不是**"少了它就退错"
    （`DataDirBusy` 本来也接得住本类）。它俩仍必须排在兜底出口之前：两者都是
    `(ValueError, …, RuntimeError, …)` 的子类，晚一步就会落进 1，而 1 对上层脚本
    意味着"别重试"，正好把"等会儿再来"说成了"这事没戏"。
    """


class UsageError(ValueError):
    """**命令行用法错误**：命令本身写错了（参数与子命令的契约不符，或 argparse 自己拒收）。

    为什么必须是一个独立类型，而不是继续用 `ValueError`：退出码 `2` 在码表里是 `BUSY`
    ——"别人占着这个库，**等会儿再试**"。而 argparse 的用法错误原本**原样返回 2**
    ⇒ 上层脚本会把一个**语法错误**当成"忙，等会儿重试"，重试到天亮也不会成功。
    用法错误是另一档：`EXIT_USAGE = 3`，语义是"重试无用，去改命令"。

    **单继承 `ValueError`，刻意不进 `Busy` 那棵树**（`DataDirBusy`）：那条树回答的是
    "这个目录现在能不能写"，与"你这条命令写得对不对"是两件互不相干的事。两者必须
    **互不相交**：一旦有继承关系，`except` 的先后就成了唯一的区分手段——而"靠顺序
    区分两档退出码"正是本 Task 要消灭的那类脆弱（`Busy` 那条分支仍然要排在通用
    `ValueError` 之前，那是另一件事：它自己不构成一档与 3 的竞争）。反过来也一样：
    `Busy` 不许继承本类。

    住在 `storage.segment_kind` 而不是 `cli.py`：`Busy` 与"退出码这一档"的裁定已经
    住在这里（`cli` 从本模块 import 它们），而 `cli` 是**唯一**的消费者——把类型放在
    消费者里会让 `web.py` 那一层与测试为了 `pytest.raises(UsageError)` 反过来 import
    `cli`，那是倒着的依赖方向。
    """


class UnsupportedFormat(ValueError):
    """**格式版本不认识**——旧版本写的文件，不能按新契约读，也不许猜。

    为什么住在 `storage` 层（而不是 `multimodel.py`）：`row_segment` / `graph_segment`
    在依赖链的**下面**（`multimodel` import 它们）⇒ 定义在上面再反向 import 就是循环。

    **继承 `ValueError`**：既有用例断的就是 `ValueError`，且仓库惯例是
    `class QuerySyntaxError(ValueError)`（`querylang.py`）。

    `_DEL v2` 的用途（spec-1 §3.2 / §3.3）是：墓碑文件前 4 字节 ≠ 本族的魔法头
    （行 `b"SDB\\x02"` / 边 `b"SDB\\x01"`）⇒ 它是**旧格式**（v1 的裸 `u32` 记录）
    ⇒ 当场报错并点名文件。不报错的后果：3 条旧墓碑（12 B）按 `<IQ` 解**恰好是
    一条"合法"记录**，既不越界也不报错——那是 spec-1 §3.3 整节的由来。
    """


class Corrupt(ValueError):
    """**文件的字节形状坏了**：残尾不是整条记录、或墓碑指向越界行号。

    与 `UnsupportedFormat` 是两件事：那个是"版本不认识"，这个是"版本对、字节坏了"。

    **加载方拒绝，`_recover` 才截断**（spec-1 §3.2 的"两件不同的事"）：
    加载一个已存的文件时只能拒绝（截掉残尾等于吞掉"最后一条墓碑写着谁"，
    少一条墓碑 = 那一行/边**复活**）；而崩溃恢复那一侧按**提交点里记的长度**截，
    那是设计，归 `MultiModelStore._recover`。
    """


class SegmentKind(str, Enum):
    """段表里 `kind` 字段的全部合法取值。**字符串混入是为了让段表里的值就是它本身。**"""

    VECTOR = "vector"     # 定长 dim×4 行 + `.ids` + `.del`
    ROW = "row"           # 变长行记录 `[u32 长度][payload]` + `.del`
    GRAPH = "graph"       # 定长边记录 + 双向 CSR + `.del`
    INDEX = "index"       # 持久化 B+ 树结点页


# 主文件后缀。**四个必须互不相同**（判据见上面的说明）。
_SUFFIX: dict[SegmentKind, str] = {
    SegmentKind.VECTOR: ".seg",
    SegmentKind.ROW: ".rows",
    SegmentKind.GRAPH: ".edges",
    SegmentKind.INDEX: ".btree",
}

# 派生结构（封存时构建、与事实来源逐条相符，见 spec §6 的 I-MODEL）
_DERIVED: dict[SegmentKind, tuple[str, ...]] = {
    SegmentKind.VECTOR: (".ids",),
    SegmentKind.ROW: (),
    SegmentKind.GRAPH: (".out", ".in"),
    SegmentKind.INDEX: (),
}

# 段级墓碑。**四种类型共用同一个后缀**，因为它和主文件是配对的（`X.seg` ↔ `X.del`），
# 类型由配对的主文件决定，不需要在墓碑名字里再编一次。
TOMBSTONE_SUFFIX = ".del"

#: 写盘用的临时文件后缀（先写 `<名>.tmp`、再 `os.replace` 换上去）。
#: 与墓碑后缀同住在这里：它是"段文件命名"的一部分，C 批把老段表删掉后从
#: `segments.py` 搬来，`graph_segment` 是它今天的调用方。
TEMP_SUFFIX = ".tmp"

#: `_DEL v2` 两族的**魔法头**（4 B = `b"SDB"` + version 字节）。**两族的区别只靠这一个
#: version 字节，不靠文件名**（D-04：真名分别是 `<段名>.rows.del` 与 `<关系名>.del`）。
#: 字节写在这里、由 `row_segment` / `graph_segment` / `multimodel._recover` 三处引用
#: 同一份：三处各写一次，迟早在某一条路径上分叉，而分叉的表现是"旧文件被当成新文件"。
ROW_TOMBSTONE_HEADER = b"SDB\x02"
EDGE_TOMBSTONE_HEADER = b"SDB\x01"

#: 行墓碑记录：`row_id:u32 + death_seq:u64` = **12 字节**（`<IQ`）——「4 B 头 + 每条 12 B」
#: 里的后半句，与 `ROW_TOMBSTONE_HEADER` 是**同一个字节契约**。
#:
#: **唯一实现在这里**（`row_segment` 写入/读回、`multimodel` 按提交点截断后解析，都从这里
#: 取）：三处各拼一个 `struct.Struct`，迟早在某一条路径上分叉，而分叉的表现是"切错一格
#: ⇒ 多算/少算一条墓碑"（T-g 删掉 `_ROW_LEN` 时立下的规矩：格式常量只有一份）。
ROW_TOMBSTONE_RECORD = struct.Struct("<IQ")

# 线 3 的段表没有 kind 字段，那些段一律是向量段。
LEGACY_KIND = SegmentKind.VECTOR


def rebuild_placeholder_note() -> str:
    """「这个库得重建」时**必须**出现的约束话术（一处写死、三处引用）。

    ⚠️ 这里**不能**出现把现有库目录填进占位符的形状：仓库唯一可落实的重建脚本
    `scripts/migrate_line5_task14.py --keep DIR` 在 `DIR` **已存在**时会先
    `shutil.rmtree(DIR)` 再重建 ⇒ 操作者把库目录填进去就是**整库被删**。
    所以话术只允许 `<新的空目录>` 这一个占位符，并明确写"不要把现有库目录填进来"。

    住在这里而不是 `multimodel.py`：`row_segment` / `graph_segment` 在依赖链的下面
    （它们要用这条话术报 `UNSUPPORTED_FORMAT`），反向 import `multimodel` 就是循环。
    """
    return ("重建时 `--keep` 只能指向**一个新的空目录**（占位符：`<新的空目录>`）——"
            "`--keep` 指向**已存在的目录**会先整棵删除，所以**不要**把现有库目录填进来。")


def coerce(kind) -> SegmentKind:
    """把字符串或枚举统一成 `SegmentKind`，不认识的**当场报错**。

    `str` 混入让 `SegmentKind.VECTOR == "vector"` 成立，是为了让段表里的 JSON
    （只能是字符串）读回来时不必到处 `SegmentKind(...)`；但**写入口必须过这里**，
    因为兜底会让"拼错类型"变成"静默查错实体"。

    `None` 单独判（它是最容易溜进来的一个）：`SegmentKind(None)` 会报
    "None is not a valid SegmentKind"，那句话里没有"段表"也没有"可用"，
    而这里给的是中文的、列出全部合法取值的错——报错的人读的正是这一句。
    """
    if isinstance(kind, SegmentKind):
        return kind
    if kind is None:
        raise ValueError(
            f"段类型不能是 None；可用：{', '.join(k.value for k in SegmentKind)}")
    try:
        return SegmentKind(kind)
    except ValueError:
        raise ValueError(
            f"没注册的段类型：{kind!r}；可用：{', '.join(k.value for k in SegmentKind)}"
        ) from None


def suffix_of(kind) -> str:
    """这一类型段文件的**主**后缀（向量 `.seg` / 关系 `.rows` / 图 `.edges` / 索引 `.btree`）。"""
    return _SUFFIX[coerce(kind)]


def derived_suffixes(kind) -> tuple[str, ...]:
    """这一类型段的派生结构后缀（向量 `.ids`、图 `.out`/`.in`、关系与索引为空）。"""
    return _DERIVED[coerce(kind)]


def data_suffixes() -> tuple[str, ...]:
    """全部**主**后缀（每种类型一个）——"后缀不重复"这条判据就是对着它。"""
    return tuple(_SUFFIX[kind] for kind in SegmentKind)


