"""变长行段：关系模型的行存储（`[u32 长度][载荷]` 重复，无文件头）。

## 与向量段（定长 `dim × 4`，读写实现在引擎里）的三处不同

| | 向量段 | 行段 |
|---|---|---|
| 行长 | 定长 `dim×4` | **变长**（实测 0 ~ 38,087 字） |
| 定位 | `行号 × 行长` 直接算偏移 | 必须**顺序切行**才能找到第 N 行 |
| 页 | 一页一行 | 一"页"多行，靠长度前缀切 |

**第二条是最容易照抄错的地方**：向量段 `read(i)` 是 `seek(i * row_bytes)`，行段不能
这么写——必须从头扫。所以本模块维护一个**行偏移索引**（内存里，`_offsets`），它只
用于加速定位，**不是事实来源**（事实来源是那串字节本身）：每次打开都从字节重新
扫出来，扫不过去就拒绝打开。

**第三条同样致命**：向量段的"文件大小必须是 `dim*4` 的整数倍"是一个廉价的完整性
判据；行段没有等价的一行话（任何字节数都可以是若干行的长度），所以完整性只能靠
**逐行校验长度前缀**拿到——见下。

## 一条必须守住的约定：行号即 `row_id`

**行号即 `row_id`，而 `row_id` 是索引指向的位置。**
所以墓碑**绝不挪动任何行**：删第 2 行只记一条墓碑，第 3 行还是第 3 行。
挪动它 = 所有索引全部失效，而且是静默失效（索引还在，只是指错了）。

## 长度前缀的校验：三条，缺一不可

1. **前缀本身完整**（4 字节没读满 ⇒ "连长度前缀都不完整"，不是把 0 当成 0 长度）
2. **前缀在文件边界内**（`start + 4 + ln > 文件大小` ⇒ 这一行被截断，报出**行号**）
3. **按前缀真的读回了那么多载荷**（`read` 时逐字节对齐；前缀说 100、盘上只剩 50
   ⇒ 报错，不返回半截 JSON）

第 2 条在**打开时**就要挡住（否则一个被截断的文件会被读成一串错位的"行"，而错位的
行**看起来像合法数据**）；第 3 条在**读取时**也要再挡一次——两次校验是不同的时刻
看到的两件事：第 2 条挡"打开时文件就短了"，第 3 条挡"打开之后文件被外部截断"，
以及"前缀与实际载荷不符"。**两条都要有，删掉任何一条都会漏掉一类错法。**

## 两个读口：`read()`（看墓碑）与 `read_raw()`（不看）

`read_raw()` 是 spec-1 §5 的那个口：**死行的字节永在**，`AS OF` / `HISTORY` 靠它
拿到"这一版当初写的是什么"。它返回**载荷本身**（**不含**那 4 B 长度前缀）——
spec §13 的摘要是对 payload 做的 sha256，带上前缀会多 4 字节。
`read()` 是它上面加一层墓碑判定（墓碑行 ⇒ `None`，与空行 `b""` 分得开）。

**读取正文（长度前缀 + 短读两条校验）只有 `read_raw()` 一份**：`read()` 只做墓碑
判定然后委托过去。两边各写一份的话，`scripts/mutation_line5_task4_row_segment.py`
的 MUTR02 锚点会变成两处，`--check` 退 1，而那是**静态锚点**——用例抓不到它。

## 已知的、本格式**挡不住**的一类损坏（如实写下）

`u32` 长度前缀之外没有校验和（`segment_kind` 定的格式就是 `[u32 长度][载荷]`），
所以"**把前缀改小**"这种损坏只有在错位之后恰好落到一条大得越界的前缀上才会被
上面第 2 条抓住；若被切断的载荷恰好让错位处读出一个很小的数，就会切出一串**长度
对得上、内容却是错位的**行，本模块无法察觉。要挡住它必须给每行加校验和（改格式），
本条留给"关系段要不要校验和"的后续裁定。

## 墓碑的作用域（2026-10-02 改；2026-10-26 升到 `_DEL v2`）

**墓碑会落盘**：`_tombstones` 是内存台账（**`row_id → death_seq` 的映射**，不是集合：
集合会把 `death_seq` 丢掉，而 `row_dead_seq` 要读它）✓，同时每条墓碑**追加**到段
目录里配对的 `<段名>.del`（`_DEL v2`：**4 字节头 `b"SDB\x02"`** + 每条 **12 字节**
`<IQ`：`row_id: u32` + `death_seq: u64`），打开时读回来 ✓。

**为什么必须有文件头**（spec-1 §3.3）：3 条旧格式（4 B 一条 = 12 B）按 `<IQ` 解**恰好是
一条"合法"记录**（前 4 B 当行号、后 4 B 当 seq），既不越界也不报错 ⇒ 不给旧文件一个
可识别的指纹，"旧文件必须报错"就不可满足。头里的 version 字节也是**两族的分界**
（行 `0x02` / 边 `0x01`，D-04：不靠文件名区分）。

**`death_seq` 是"杀死它的那一次提交的 `seq`"**（spec-1 §4.1）。写路径由 store 传本笔
提交的号；`tombstone()` 的缺省值 `0` 只服务"没有时态信息"的既有调用方。

**读它必须走 `death_seq_of()`**：`is_tombstoned()` 只回答"死没死"，没有读序号的口；
`_tombstones` 是私有字段，跨模块摸它会让"哪一份墓碑是权威"在第二个地方重新回答一遍。
`_restore_tombstones()`（重放）同样只收 `row_id → death_seq` 的映射——**缺 `seq` 不许
默认 `0`**：默认值会把"死在某一笔"静默改写成"死在 0"。

**为什么第二种状态是 0 字节而不是"文件不存在"**：`_rollback` / `_drop_orphan_tails` /
`_recover` 都会把提交点之外的长度截回 **0**，而 0 字节的 `.del` 是**正常中间态** ⇒
写头那一步的判据必须是"文件大小 == 0"，不是"文件不存在"（后者会在 0 字节文件上写一条
**裸 12 B**，下次打开 `(12−4)%12=8≠0` ⇒ `CORRUPT`，**库打不开**）。

**为什么要落盘**（原来的边界）：墓碑原来只在**本进程内**有效 ⇒ 关库再开，被"换掉"的
旧行**复活** ✗，同一个身份留下**两行活行**（实测：写两遍 ⇒ 进程内 1 行、重开 2 行、
`verify()` 从 `gaps=0` 变 `gaps=1`）。而"行号即 `row_id`"这条约定不允许靠挪行来删 ⇒
只能把墓碑本身落盘 ✓。

**耐久性**：墓碑与行数据在**同一个持久化窗口**里落地 —— `fsync=True` 时每条墓碑当场
`fsync`，否则靠 `fsync()`（store 在提交之前会调它 ✓）。

**这条改动把一条边界变成了保证**，所以 `test_a_tombstone_does_not_survive_reopening_yet`
那条"钉住边界"的用例**已经跟着改了**（它原来就写着"等 `.del` 接上来时要主动改红" ✓）：
现在叫 `test_a_tombstone_survives_reopening`，钉的是**保证** —— 重开之后墓碑还在、旧行不复活。
"""
from __future__ import annotations

import mmap
import os
import struct
from collections.abc import Mapping
from pathlib import Path

from sentidb.storage import row_blocks
from sentidb.storage.segment_kind import (ROW_TOMBSTONE_HEADER,
                                          ROW_TOMBSTONE_RECORD, Corrupt,
                                          UnsupportedFormat,
                                          rebuild_placeholder_note)

#: 单行载荷上限。远超实测 max（38,087 字），但挡住失控写：
#: `append` 在没有上限时会真去写那几个 GB。
#: **它不是"检测"手段**：去掉它之后截断/错位照样被 `_scan` 的边界检查抓住，
#: 只是错误信息变成"文件被截断"而不是"长度前缀超过上限"。见报告里的等价变异。
MAX_PAYLOAD = 16 * 1024 * 1024

#: 行长前缀，u32 小端。**必须是 4 字节**：`<H`（u16）会在 64KB 处静默切坏行，
#: 而实测正文 p95 已经 4,765 字（一条 64KB 的正文完全正常）。
_LEN = struct.Struct("<I")

#: `append` 接受的载荷类型。`str` 会被 `len()` 笑纳，然后 `write()` 才报错——
#: 那时前缀已经写下去了，盘上就多出一条**半截行**（这正是"被截断的文件"的造法）。
_BYTES_LIKE = (bytes, bytearray, memoryview)

#: 墓碑文件的**两段后缀**：段是 `question.rows` ⇒ 墓碑是 `question.rows.del`。
#: 用两段（而不是把 `.rows` 换成 `.del`）是为了**不跟任何段名撞车**。
_DEL_SUFFIX = ".del"

#: `_DEL v2` 的**文件头**（4 字节 = `b"SDB"` + version 字节 `0x02`）。
#: 行族是 `0x02`、边族是 `0x01`——**两族的区别只靠这一个字节，不靠文件名**（D-04）。
#: 字节本身在 `segment_kind` 一处定义（`_recover` 也要验同一个指纹）。
#: 没有它：旧格式（v1 的裸 `u32`）会被解成"一条合法记录"，见模块 docstring。
_DEL_HEADER = ROW_TOMBSTONE_HEADER

#: 墓碑记录：`row_id: u32` + `death_seq: u64` = **12 字节**（spec-1 §3.2 的契约表）。
#: `death_seq` 是**杀死这一行的那一次提交的 `seq`**（spec-1 §4.1）。
#: **字节契约住在 `segment_kind.ROW_TOMBSTONE_RECORD`**（`multimodel` 按提交点截断后
#: 解析也用同一份）：这里只留一个本模块沿用的小名，**不在这里拼第二份**。
_DEL = ROW_TOMBSTONE_RECORD


def _row_id_of(row_id, where: str, count: int) -> int:
    """行号的类型与范围校验。**读、写、墓碑三条路共用这一处**。

    顺序是刻意的（仓库规矩第 2 条）：**`None` 先于类型校验**——`None` 是最容易溜进来
    的一个，落进 `isinstance` 分支会得到一句"必须是整数"，而真正该说的是"没有行号这
    回事"。`True` 单独挡：`isinstance(True, int)` 为真，`True` 会被当成第 1 行，
    于是 `tombstone(True)` 静默删掉一条**谁也没指定**的行（与 `identity` 里
    "`True` 也拦"是同一条裁定）。
    """
    if row_id is None:
        raise ValueError(f"{where}的行号不能是 None（None 不是行号，也不会被当成第 0 行）")
    if isinstance(row_id, bool) or not isinstance(row_id, int):
        raise ValueError(
            f"{where}的行号必须是整数，收到 {type(row_id).__name__}：{row_id!r}")
    if not 0 <= row_id < count:
        raise IndexError(f"{where}的行号越界：{row_id}（当前共 {count} 行）")
    return row_id


class RowSegment:
    """追加式变长行段。文件布局：`[u32 长度][载荷]` 重复，**没有文件头**。

    没有文件头是刻意的：第一行就是第一行，偏移从 0 开始。加文件头会让"行号 → 偏移"
    多一层间接，而这一层没有收益——`_scan` 反正要顺序走一遍才能切行。

    ## 第二种格式：块级压缩（`SDBRB1`，2026-11-21 起）

    以 `b"SDBRB1\\n"` 开头的文件是**块级压缩段**（编解码与块表在 `row_blocks.py`）。
    分派**只看文件魔数**，而且只在 `_scan` 的入口：

    * 不以它开头 ⇒ **旧格式，行为与以前逐字节相同**（`_scan` / `read` /
      `read_raw` / `iter_payloads` / `offset_of` / 错误文案全部不动）；
    * 以它开头 ⇒ 开库只读块头（不解压），随机读解一块，追加先缓冲到 ≥ 8 KB。

    `create=True` 时传 `blocked=True` 才建压缩段；打开**已存在**的文件时 `blocked`
    不起作用（格式以魔数为准，见 `__init__`）。
    """

    def __init__(self, path, *, create: bool = False, fsync: bool = False,
                 blocked: bool | None = None) -> None:
        """打开（或 `create=True` 新建）一个行段。

        `blocked` 只是**新建时的格式选择**：`create=True, blocked=True` ⇒ 写 `SDBRB1`
        魔数、之后追加走块级压缩；缺省 `None`/`False` ⇒ 与以前一样建一个 0 字节的
        旧格式段。打开已存在的文件时一律**按魔数分派**（`blocked` 忽略）：否则一个
        "schema 说压缩、盘上是旧段"的库会按错的格式去写，而错的格式**读得出来**、
        只是永远不压缩——静默分叉。
        """
        self.path = Path(path)
        self._fsync = bool(fsync)
        self._closed = False
        self._offsets: list[int] = []       # 行号 → 字节偏移（压缩段是**块起始偏移**）
        #: 压缩段专用：还没压块落盘的载荷。攒到 ≥ 8 KB 就压一块写下去；任何读口 /
        #: `fsync` / `close` / `truncate` 都先把它刷出去（"刚写就能读"靠这条）。
        self._wbuf: list[bytes] = []
        self._wbuf_bytes = 0
        #: 压缩段的块表（`row_blocks.BlockTable`）；旧格式永远是 `None`。
        self._blocks: row_blocks.BlockTable | None = None
        #: 这个文件是不是 `SDBRB1` 压缩段。**只由魔数决定**，由 `_scan` 设置。
        self._blocked = False
        #: 只读映射：**纯读优化**。行段只追加，映射长度取了打开那一刻的文件大小；
        #: 之后追加的字节落在映射之外，`_read_at` 自动回退到句柄读（见那里）。
        self._mm: mmap.mmap | None = None
        #: 只在 `_scan` 期间为 True：开库扫偏移时走映射切片，扫描结束就关掉映射。
        self._scanning = False
        #: `preload()` 的整段缓存（全表扫/折叠用）；追加后失效。
        self._payloads: list[bytes] | None = None
        #: 行号 → **杀死它的那一次提交的 `seq`**（spec-1 §4.1）。**映射，不是集合**：
        #: 集合只知道"死没死"，而 `row_dead_seq()` 要的是序号（`death_seq_of()` 读它）。
        self._tombstones: dict[int, int] = {}
        #: 墓碑的落盘文件（`<段名>.del`）。**惰性打开**：没有删除发生就不建这个文件 ✓。
        self._del_path = self.path.with_name(self.path.name + _DEL_SUFFIX)
        self._del_fh = None

        if create:
            if self.path.is_file() and self.path.stat().st_size > 0:
                raise ValueError(
                    f"create=True 却给了一个非空的段文件：{self.path}"
                    f"（{self.path.stat().st_size} 字节）。行段的 create 是『从空开始』，"
                    f"静默清空会把已经提交过的行删掉——要重建请先自己删掉文件")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # `create=True` 是"**从空开始**"⇒ 旧墓碑一起清掉（留着会把新行误判成已删 ✗）
            self._del_path.unlink(missing_ok=True)
            # buffering=0（raw I/O）：Python 自己的读缓冲是**看不见的一层缓存**，
            # 外部截断之后它还会拿旧字节服务后续读，连短读检测都会被骗过去
            # （这条路向量段已经踩过，见 vector_segment.py 里的实测）。
            self._fh = open(self.path, "w+b", buffering=0)
            if blocked:
                # 新压缩段的起点就是魔数（0 行）。写在这里而不是 `_scan` 之后：
                # `_scan` 的分派只看魔数，不先写它就永远建不出压缩段。
                self._fh.write(row_blocks.MAGIC)
        elif self.path.is_file():
            self._fh = open(self.path, "r+b", buffering=0)
        else:
            # **不给 create 就是不给建**：拼错路径时静默建一个空段，比报错危险得多
            # （空段读出来是 0 行，看起来像一个"还没有数据的正常段"）。
            raise FileNotFoundError(
                f"行段文件不存在：{self.path}（要新建请显式 create=True）")

        try:
            self._scan()
            self._load_tombstones()
        except BaseException:
            if self._mm is not None:
                self._mm.close()
                self._mm = None
            self._fh.close()                # 打开失败不许留下一个半开的句柄
            if self._del_fh is not None:
                self._del_fh.close()
                self._del_fh = None
            self._closed = True
            raise

    # ------------------------------------------------------------ 扫描

    def _scan(self) -> None:
        """从头扫一遍，建行偏移表。**扫不过去就拒绝打开**（不留半个可用的段）。

        扫描必须严格校验每一行的长度前缀——不校验的话，一个被截断的文件会被读成
        一串错位的"行"，而错位的行**看起来像合法数据**：`read` 会返回一段对得上的
        字节，调用方会把它当 JSON 解出一张"语法正确、数值全错"的表。
        """
        self._offsets.clear()
        size = os.fstat(self._fh.fileno()).st_size
        self._payloads = None
        # **分派只在这里**：以 `SDBRB1\n` 开头的文件走块级压缩（只读块头，不解压）；
        # 其余文件**原样**走下面的旧格式扫描，一个字节都不改。
        if (size >= len(row_blocks.MAGIC)
                and self._read_at(0, len(row_blocks.MAGIC)) == row_blocks.MAGIC):
            self._scan_blocks(size)
            return
        if size:
            # 只读映射：省掉逐行 `seek + read(4)`（210k 行时是 21 万次系统调用）。
            # 映射失败就退回句柄读——**读路径不能因为一个优化而打不开库**。
            try:
                self._mm = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
            except (OSError, ValueError):
                self._mm = None
        pos = 0
        self._scanning = True
        while pos < size:
            row = len(self._offsets)         # 0 基行号（= row_id）
            self._offsets.append(pos)
            prefix = self._read_at(pos, _LEN.size)
            if len(prefix) != _LEN.size:
                # **`Corrupt`，不是裸 `ValueError`**（D-29/D-33 的口径在行段这半边）：
                # 这是"盘上的字节被截短了"，不是"调用方参数写错了"。裸 `ValueError`
                # 会让 CLI 把它归到 1（"改改参数重跑"），而同一个症状截在**记录边界**
                # 时由多模型库的形状门抛 `Corrupt` ⇒ 4——**同一个损坏两个码**。
                # `Corrupt` 是 `ValueError` 的子类，既有 `pytest.raises(ValueError)` 不受影响。
                raise Corrupt(
                    f"行段的第 {row + 1} 行（行号 {row}）连长度前缀都不完整："
                    f"偏移 {pos} 处只剩 {len(prefix)} 字节，凑不满 {_LEN.size} 字节"
                    f"（{self.path}）")
            (ln,) = _LEN.unpack(prefix)
            if ln > MAX_PAYLOAD:
                raise Corrupt(
                    f"行段第 {row + 1} 行（行号 {row}）的长度前缀说是 {ln} 字节，"
                    f"超过上限 {MAX_PAYLOAD}——文件很可能损坏了（{self.path}）")
            end = pos + _LEN.size + ln
            if end > size:
                raise Corrupt(
                    f"行段的第 {row + 1} 行（行号 {row}）被截断了：长度前缀说要 "
                    f"{ln} 字节载荷，这一行从偏移 {pos} 起、要到 {end} 才结束，"
                    f"而文件只有 {size} 字节（{self.path}）")
            pos = end
        self._scanning = False
        if self._mm is not None:
            # 扫描结束就**关掉映射**：Windows 上打开着的映射会挡住 `os.truncate`
            # （测试 `test_reading_after_an_external_truncation...` 正是靠外部截断
            # 验证读取侧的第二道校验）。后续整表读用 `iter_payloads()` 的一次读。
            self._mm.close()
            self._mm = None

    def _scan_blocks(self, size: int) -> None:
        """压缩段（`SDBRB1`）的开库扫描：**只读块头，一块都不解压**。

        块表（`row_blocks.BlockTable`）记下每块的起始文件偏移、原始长度、压缩长度、
        行数；`_offsets` 按"同一块里的每一行都指向块的起始偏移"展开——这是压缩段
        唯一能给出的偏移，`offset_of()` 的 docstring 里写明了它是**近似**。

        ## 这份扫描能报什么、不能报什么

        能报的：块头不完整（末块残尾）、压缩字节不够（块头说这一块到哪、文件却短）、
        块头字段讲不通（压缩长度 0、行数 0、原始长度超界、`行数 > 原始长度/4`）。
        报错文案都指向"块 X 被截断"或"块 X 的块头讲不通"。

        **不能报的**是"块头说 N 行、块内其实 M 行"：那必须解压才知道，而开库不许
        解压（真库 2400 块、解压一遍 60 ms，`open` 会因此翻倍）。它推迟到第一次读
        这一块时由 `row_blocks.split_rows` 报 `Corrupt`——消息同样带块号。
        """
        self._blocked = True
        self._blocks = row_blocks.BlockTable.scan(
            self._read_at, size, self.path)
        self._offsets = self._blocks.offsets()

    def _read_at(self, start: int, n_bytes: int) -> bytes:
        """从 `start` 起**尽力**读 n_bytes，返回真读到的（**可能短，本函数不判断**）。

        判短的两处刻意留在调用方：`_scan`（打开时）与 `read`（读取时）看到的是两件
        不同的事，各自的错误信息也不一样（前者报"被截断"、后者报"前缀与实际载荷
        不符"）。写成一个"读不满就抛"的公共 helper 会把这两种错合并成一句，
        调用方也就没法分别钉住它们。
        """
        if (self._scanning and self._mm is not None
                and start >= 0 and start + n_bytes <= len(self._mm)):
            return self._mm[start:start + n_bytes]
        self._fh.seek(start)
        chunks: list[bytes] = []
        remaining = n_bytes
        while remaining > 0:
            chunk = self._fh.read(remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    # ------------------------------------------------------------ 写

    def append(self, payload) -> int:
        """追加一行，返回它的行号（= `row_id`）。载荷可以是任意长度（含 0）。

        校验**全部先于写盘**：先写前缀再发现载荷不是字节，盘上就留下一条"前缀在、
        载荷不在"的半截行——而半截行正是最难查的一类损坏（它让整个文件的后续切行
        全部错位）。所以这里宁可在内存里多看一眼。

        压缩段（`SDBRB1`）里这一行**先进内存缓冲**，攒到 ≥ 8 KB 才压一块落盘；
        超过 8 KB 的单行立刻独占一块写下去（**不拆行**）。所以 `append` 之后
        盘上可能还看不到它——"刚写就能读"由读口的 `_flush_pending()` 保证，
        不是由 `append` 保证。
        """
        if self._blocked:
            return self._append_blocked(payload)
        if payload is None:
            raise ValueError(
                "append 的载荷不能是 None（None 不是零长度行：要写空行请写 b\"\"）")
        if not isinstance(payload, _BYTES_LIKE):
            raise ValueError(
                f"append 的载荷必须是 bytes/bytearray/memoryview，"
                f"收到 {type(payload).__name__}：{payload!r}")
        blob = bytes(payload)
        if len(blob) > MAX_PAYLOAD:
            raise ValueError(
                f"一行 {len(blob)} 字节，超过上限 {MAX_PAYLOAD}（拒绝写入，"
                f"不截断——被悄悄砍短的正文比写入失败难查得多）")

        self._fh.seek(0, os.SEEK_END)
        offset = self._fh.tell()
        self._fh.write(_LEN.pack(len(blob)))
        self._fh.write(blob)
        self._fh.flush()
        if self._fsync:
            os.fsync(self._fh.fileno())
        self._offsets.append(offset)
        self._payloads = None
        return len(self._offsets) - 1        # row_id

    def _append_blocked(self, payload) -> int:
        """压缩段的 `append`：缓冲到 ≥ 8 KB 压一块；单行超 8 KB 独占一块。

        **校验与旧路径同一套口径**（`None` / 类型 / `MAX_PAYLOAD`），只是这里不能
        复用旧路径那段代码——旧路径的字节必须一个不改（见模块 docstring 与
        `scripts/mutation_line5_task4_row_segment.py` 的锚点），所以校验在两边各写
        一次、错误文案逐字相同。

        **不拆行**：超 8 KB 的行先刷掉前面的缓冲，再自己独占一块。拆行会毁掉
        "行号即地址"（一块内第几行由长度前缀顺序数出来，拆了就多出一行）。
        """
        if payload is None:
            raise ValueError(
                "append 的载荷不能是 None（None 不是零长度行：要写空行请写 b\"\"）")
        if not isinstance(payload, _BYTES_LIKE):
            # 第一行不是 f-string（与旧路径同一句文案）：旧路径那段代码是**变异
            # 锚点**（`_APPEND_TYPE_CHECK`），两边逐字相同会让锚点命中两次。
            raise ValueError(
                "append 的载荷必须是 bytes/bytearray/memoryview，"
                f"收到 {type(payload).__name__}：{payload!r}")
        blob = bytes(payload)
        if len(blob) > MAX_PAYLOAD:
            raise ValueError(
                f"一行 {len(blob)} 字节，超过上限 {MAX_PAYLOAD}（拒绝写入，"
                f"不截断——被悄悄砍短的正文比写入失败难查得多）")
        row_id = len(self._offsets) + len(self._wbuf)
        if _LEN.size + len(blob) >= row_blocks.BLOCK_SIZE:
            # 这一行自己就够一块：先把前面的缓冲落盘，再让它独占一块（不拆行）。
            self._flush_pending()
            self._write_block([blob])
        else:
            self._wbuf.append(blob)
            self._wbuf_bytes += _LEN.size + len(blob)
            if self._wbuf_bytes >= row_blocks.BLOCK_SIZE:
                self._flush_pending()
        self._payloads = None
        return row_id

    def _flush_pending(self) -> None:
        """把内存里还没压块的载荷刷成一块写下去（没有缓冲就是 no-op）。

        所有读口与 `fsync` / `close` / `truncate` 开头都调它：这是"刚 `append`
        就能 `read`"的唯一保证。**刷出去的行立刻进 `_offsets` 与块表**，所以
        `len()` / `offset_of()` 看到的行号空间与盘上一致。
        """
        if not self._wbuf:
            return
        rows = self._wbuf
        self._wbuf = []
        self._wbuf_bytes = 0
        self._write_block(rows)

    def _write_block(self, rows) -> None:
        """编一块、追加到文件尾、登记进块表与偏移表（**至少 1 行**）。"""
        blob = row_blocks.encode_block(rows)
        self._fh.seek(0, os.SEEK_END)
        start = self._fh.tell()
        self._fh.write(blob)
        self._fh.flush()
        if self._fsync:
            os.fsync(self._fh.fileno())
        assert self._blocks is not None, "压缩段没有块表：_scan 的分派漏了"
        self._blocks.add_block(start, blob)
        self._offsets.extend([start] * len(rows))

    def _load_tombstones(self) -> None:
        """把落盘的墓碑读回来（`<段名>.del`，`_DEL v2`：4 B 头 + 每条 12 B `<IQ`）。

        ## 为什么加载方必须**报错**（spec-1 §3.2 / §3.3）

        v1 在这里做了两件"静默"的事：尾部非整条**直接截掉**、越界行号**直接忽略**。
        两件都必须删掉——少一条墓碑 = 那一行**复活**，而复活在键级别看不出来
        （`get_row` 返回旧行；`verify()` 只在同一身份两行活行时才说话）。

        **0 字节是正常中间态**：`_rollback` / `_drop_orphan_tails` / `_recover` 都会把
        提交点之外的长度截回 0 ⇒ "大小 == 0"当空文件，**不**报"头不对"。

        截断是 `_recover`（回滚那一侧）的职责，**不是加载方的**（spec-1 §3.2 的两件事）。

        **`death_seq` 一起收进内存台账**（`row_id → death_seq`）：只收行号的话，
        重开之后 `death_seq_of()` 就只剩 `None`，而"这一行死在 0"与"这一行还活着"
        在墓碑集合上长得一模一样（静默归零）。
        """
        if not self._del_path.is_file():
            return
        size = self._del_path.stat().st_size
        if size == 0:
            return                          # 0 字节是正常态（提交点截到 0 时）
        raw = self._del_path.read_bytes()
        if raw[:4] != _DEL_HEADER:
            raise UnsupportedFormat(
                f"UNSUPPORTED_FORMAT：墓碑文件的格式版本不认识：{self._del_path.name} 的"
                f"前 4 字节不是 {_DEL_HEADER!r}（收到 {raw[:4]!r}）——它是**旧格式**"
                f"（v1 的裸 u32 记录，没有文件头）。本版本只认 `_DEL v2`（4 B 头 + 每条 "
                f"12 B <IQ>）；旧墓碑没有 `death_seq`，要接着用必须**从 raw 重建**。"
                + rebuild_placeholder_note())
        tail = (size - len(_DEL_HEADER)) % _DEL.size
        if tail:
            raise Corrupt(
                f"CORRUPT：墓碑文件 {self._del_path.name} 的残尾 {tail} 字节凑不满一条 "
                f"{_DEL.size} 字节的记录（文件 {size} 字节 = 4 字节头 + 若干整条 + "
                f"{tail} 字节残尾）——加载方**不截尾**（截掉会吞掉最后一条墓碑 ⇒ 那一行复活）")
        for start in range(len(_DEL_HEADER), size, _DEL.size):
            row, death_seq = _DEL.unpack(raw[start:start + _DEL.size])
            if not 0 <= row < len(self._offsets):
                raise Corrupt(
                    f"CORRUPT：墓碑指向的行号 {row} 越过了段尾——{self._del_path.name} 说"
                    f"这个段删过第 {row} 行，而段里只有 {len(self._offsets)} 行"
                    f"（{self.path.name}）。越界行号不许忽略（忽略 = 那条墓碑静默失效）")
            self._tombstones[row] = death_seq

    def _append_tombstone(self, row: int, death_seq: int) -> None:
        """把一条墓碑**追加**到 `<段名>.del` 并 flush（`fsync=True` 时连 fsync）。

        **头的判据是"文件大小 == 0"，不是"文件不存在"**：0 字节的 `.del` 是正常中间态
        （见 `_load_tombstones`）。写成"不存在才写头"会在 0 字节文件上写一条裸 12 B
        ⇒ 下次打开 `(12−4)%12=8≠0` ⇒ `CORRUPT`，**库打不开**。
        """
        if self._del_fh is None:
            self._del_path.parent.mkdir(parents=True, exist_ok=True)
            self._del_fh = open(self._del_path, "ab", buffering=0)
        if os.fstat(self._del_fh.fileno()).st_size == 0:
            self._del_fh.write(_DEL_HEADER)
        self._del_fh.write(_DEL.pack(row, death_seq))
        if self._fsync:
            os.fsync(self._del_fh.fileno())

    def tombstone(self, row_id: int, death_seq: int = 0) -> None:
        """给第 `row_id` 行记一条墓碑。**行段本身一个字节都不动**（不挪行）。

        行号即 `row_id`（索引指向的位置），所以删除只能"就地标记"：挪动任何一行都会
        让还记着旧行号的索引静默指错。重复标记同一行是**幂等**的（同一次删除执行两遍，
        或者回滚恢复时再标一次）—— 而且幂等检查在**落盘之前** ✓，所以不会写重复条目 ✓。

        `death_seq` 是**杀死这一行的那一次提交的 `seq`**（spec-1 §4.1）；缺省 `0`
        只服务"没有时态信息"的调用方，写路径由 store 传本笔提交的号。

        **墓碑会落盘**（`<段名>.del`）：不落盘的话，关库再开被删的行会复活 ✗。
        """
        self._flush_pending()
        row = _row_id_of(row_id, "墓碑", len(self._offsets))
        if isinstance(death_seq, bool) or not isinstance(death_seq, int) or death_seq < 0:
            raise ValueError(
                f"墓碑的 death_seq 必须是 ≥0 的整数（记录里它是 u64），"
                f"收到 {type(death_seq).__name__}：{death_seq!r}")
        if row in self._tombstones:
            return                          # 幂等：不重复写盘
        self._tombstones[row] = death_seq
        self._append_tombstone(row, death_seq)

    def _restore_tombstones(self, tombstones: Mapping[int, int]) -> None:
        """把一批墓碑只放回**内存台账**，**绝不写盘**（盘是权威）。

        **私有**：这不是新的对外 API（计划与 spec 都没提这个入口）。重放只恢复内存、
        绝不写盘——这比计划原设想的做法（`_rows_of` 重放时调
        `tombstone(row_id, death_seq)` 把墓碑写回盘上）**更安全**，所以不改回那种做法：
        盘上的 `.del` 已经是权威，重放再写一遍没有意义；更糟的是 `death_seq` 在这条
        路径上没有权威来源——默认 `0` 一旦真的写下去，就是**静默改坐标**。所以这里只补
        内存那一半。

        ## 参数是**映射**（`row_id → death_seq`），不是行号序列

        **缺 `seq` 不许默认 `0`**：传一个只有行号的序列（旧形状）会让每一行都变成
        "死在 0"，而 `row_dead_seq()` 此后返回 0——不报错、没有判据。所以形状不对当场
        报错，不猜。

        校验**先于**改内存：中途才发现某一条坏了的话，前半批已经进了台账，而这个段对象
        还挂在 `_rows` 里（调用方拿到的异常并不保证它会被丢掉）。

        `MultiModelStore._rows_of()` 重放进程内墓碑时用它。那些墓碑来自**盘上已提交的**
        `.del`（段打开时已读回来），序号也一起读回来了。

        越界行号照旧报错（与 `tombstone()` 同一套行号校验）：恢复出来的行号必须落在
        这个段的行号空间里，否则"恢复"本身就成了损坏。
        """
        self._flush_pending()
        if not isinstance(tombstones, Mapping):
            raise ValueError(
                f"重放墓碑要的是 `{{行号: death_seq}}` 映射，收到 "
                f"{type(tombstones).__name__}：{tombstones!r}——只给行号会把 death_seq "
                f"静默丢成 0（`row_dead_seq()` 从此返回 0，不报错）")
        restored: dict[int, int] = {}
        for row_id, death_seq in tombstones.items():
            if isinstance(death_seq, bool) or not isinstance(death_seq, int) or death_seq < 0:
                raise ValueError(
                    f"重放墓碑的 death_seq 必须是 ≥0 的整数（记录里它是 u64），"
                    f"第 {row_id!r} 行收到 {type(death_seq).__name__}：{death_seq!r}")
            restored[_row_id_of(row_id, "恢复墓碑", len(self._offsets))] = death_seq
        self._tombstones.update(restored)

    # ------------------------------------------------------------ 读

    def iter_payloads(self):
        """按行号顺序产出 `(row_id, payload)`，**整段只读一次**。

        与逐行 `read_raw()` 的区别只在 I/O：`all_rows()` / `fold()` 要读整表时，
        逐行 `seek + read` 在 21 万行上是 42 万次系统调用。这里一次读入（或复用
        `_scan` 的只读映射），再按偏移切片。**行号与墓碑语义不变**；短读仍抛 `Corrupt`。

        压缩段（`SDBRB1`）：先把未落盘的缓冲刷出去，然后整段读一次、**逐块解压**
        （不是逐行 seek）。块内行数由 `row_blocks.split_rows` 校验，块头与内容不符
        同样抛 `Corrupt`。
        """
        self._flush_pending()
        if self._blocked:
            yield from self._iter_blocked_payloads()
            return
        size = os.fstat(self._fh.fileno()).st_size
        if size == 0:
            return
        self._fh.seek(0)
        source = self._fh.read(size)
        for row_id, start in enumerate(self._offsets):
            if start + _LEN.size > size:
                raise Corrupt(
                    f"行段的第 {row_id + 1} 行（行号 {row_id}）连长度前缀都不完整："
                    f"偏移 {start} 处凑不满 {_LEN.size} 字节（{self.path}）")
            (ln,) = _LEN.unpack_from(source, start)
            if ln > MAX_PAYLOAD:
                raise Corrupt(
                    f"行段第 {row_id + 1} 行（行号 {row_id}）的长度前缀说是 {ln} 字节，"
                    f"超过上限 {MAX_PAYLOAD}——文件很可能损坏了（{self.path}）")
            end = start + _LEN.size + ln
            if end > size:
                raise Corrupt(
                    f"行段的第 {row_id + 1} 行（行号 {row_id}）被截断了：长度前缀说要 "
                    f"{ln} 字节载荷，这一行从偏移 {start} 起、要到 {end} 才结束，"
                    f"而文件只有 {size} 字节（{self.path}）")
            yield row_id, bytes(source[start + _LEN.size:end])

    def _iter_blocked_payloads(self):
        """压缩段的整段顺序读：**文件读一次**，然后逐块解压、逐行产出。

        不能按 `_offsets` 逐行 seek：那一列存的是块起始偏移，同一块的每一行都指向
        同一个数（压缩段没有逐行偏移）。块内行数取块头，`split_rows` 校验"块头说的
        行数"与块内容一致——**这是 `_scan` 查不了、只有解压才能查的那一类损坏**
        唯一会被报出来的时刻。
        """
        size = os.fstat(self._fh.fileno()).st_size
        self._fh.seek(0)
        source = self._fh.read(size)
        row_id = 0
        assert self._blocks is not None, "压缩段没有块表：_scan 的分派漏了"
        for block in range(len(self._blocks)):
            start = self._blocks.starts[block]
            comp_len = self._blocks.comp_lens[block]
            blob = source[start:start + row_blocks.HEADER.size + comp_len]
            raw = row_blocks.decode_block(blob, block, self.path)
            for payload in row_blocks.split_rows(
                    raw, self._blocks.counts[block], block, self.path):
                yield row_id, payload
                row_id += 1
        if row_id != self._blocks.row_count:
            # 正常走不到（块表就是按块头行数建的）；写出来是防"块表被外部改了"。
            raise Corrupt(
                f"压缩行段的行数与块表对不上：块表说 {self._blocks.row_count} 行，"
                f"逐块解压只产出 {row_id} 行（{self.path}）")

    def preload(self) -> None:
        """把整段载荷读进内存（一次 I/O），供 `all_rows` / `fold` 顺序使用。"""
        self._flush_pending()
        if self._payloads is not None:
            return
        payloads = [b""] * len(self._offsets)
        for row_id, blob in self.iter_payloads():
            payloads[row_id] = blob
        self._payloads = payloads

    def read(self, row_id: int) -> bytes | None:
        """读第 `row_id` 行；这一行已墓碑 ⇒ `None`（不是 `b""`，两者必须分得开）。

        **墓碑判定之外的一切都在 `read_raw()` 里**（读取正文只有一份）：复制一份
        "长度前缀校验 + 短读校验"会造出第二个解析器，而且
        `scripts/mutation_line5_task4_row_segment.py` 的 MUTR02 锚的就是那两行
        ——复制之后锚点出现两次，`--check` 退 1（`tests/test_mutation_anchors.py` 红）。

        行号校验**放在墓碑判定之前**：`True` / `False` 与 `0` / `1` 在下标上分不开
        （`hash(True) == hash(1)`），先查墓碑的话 `read(True)` 会在第 1 行已墓碑时
        静默返回 `None` 而不是报"必须是整数"。
        """
        self._flush_pending()
        row = _row_id_of(row_id, "读", len(self._offsets))
        if row in self._tombstones:
            return None
        return self.read_raw(row)

    def read_raw(self, row_id: int) -> bytes:
        """读第 `row_id` 行的**载荷**（spec-1 §5）：**绕过墓碑**，返回 `bytes`。

        ## 契约

        * 返回**这一行的 payload，不含那 4 B `<I` 长度前缀**：spec §13 说摘要是
          "该版行的 **payload** 的 sha256"，而下游要断 `n_bytes == len(raw)`——
          把前缀算进去会**静默多 4 字节**；
        * **墓碑不影响它**（死行的字节永在）——这正是 `AS OF` / `HISTORY` 的前提；
        * **没有 `None` 分支**：越界抛 `IndexError`（与 `read()` 同一条行号契约）。
          把越界做成"读不到"会让"行号算错"看起来像"那一版没有这一行"。

        读取正文（长度前缀校验 + 短读校验）**只在这里**，见模块 docstring 的
        "两个读口"那一节。

        压缩段（`SDBRB1`）：先刷缓冲，再解**这一行所在的那一块**；块内第几行由解压
        后的长度前缀顺序走一遍（`row_blocks.split_rows`），块头行数不符同样 `Corrupt`。
        """
        self._flush_pending()
        row = _row_id_of(row_id, "读", len(self._offsets))
        if self._payloads is not None:
            return self._payloads[row]
        if self._blocked:
            return self._read_blocked_row(row)
        start = self._offsets[row]
        prefix = self._read_at(start, _LEN.size)
        if len(prefix) != _LEN.size:
            # 同一条口径（见 `_scan`）：**字节被截短 ⇒ `Corrupt`**，不是参数错误。
            raise Corrupt(
                f"行段的第 {row + 1} 行（行号 {row}）连长度前缀都不完整：偏移 {start} 处"
                f"只剩 {len(prefix)} 字节——打开之后文件被外部截断了（{self.path}）")
        (ln,) = _LEN.unpack(prefix)
        if ln > MAX_PAYLOAD:
            raise Corrupt(
                f"行段第 {row + 1} 行（行号 {row}）的长度前缀说是 {ln} 字节，"
                f"超过上限 {MAX_PAYLOAD}（{self.path}）")
        blob = self._read_at(start + _LEN.size, ln)
        if len(blob) != ln:
            raise Corrupt(
                f"行段第 {row + 1} 行（行号 {row}）的长度前缀说是 {ln} 字节载荷，"
                f"只读到 {len(blob)} 字节——前缀与实际载荷不符（{self.path}）")
        return blob

    def _read_block(self, block: int) -> bytes:
        """读并解压第 `block` 块，返回**块内行流原始字节**（还没按前缀切行）。"""
        assert self._blocks is not None, "压缩段没有块表：_scan 的分派漏了"
        start = self._blocks.starts[block]
        head = self._read_at(start, row_blocks.HEADER.size)
        if len(head) != row_blocks.HEADER.size:
            raise Corrupt(
                f"压缩行段的块 {block} 被截断了：块头要从偏移 {start} 起读 "
                f"{row_blocks.HEADER.size} 字节，只读到 {len(head)} 字节"
                f"——打开之后文件被外部截断了（{self.path}）")
        comp_len = row_blocks.HEADER.unpack(head)[1]
        comp = self._read_at(start + row_blocks.HEADER.size, comp_len)
        if len(comp) != comp_len:
            raise Corrupt(
                f"压缩行段的块 {block} 被截断了：块头说压缩后 {comp_len} 字节，只读到 "
                f"{len(comp)} 字节——打开之后文件被外部截断了（{self.path}）")
        return row_blocks.decode_block(head + comp, block, self.path)

    def _read_blocked_row(self, row: int) -> bytes:
        """压缩段的单行读：定位块 → 解压 → 按长度前缀走到块内第 `row` 行。"""
        assert self._blocks is not None, "压缩段没有块表：_scan 的分派漏了"
        block, within = self._blocks.locate(row)
        raw = self._read_block(block)
        rows = row_blocks.split_rows(raw, self._blocks.counts[block], block,
                                     self.path)
        return rows[within]

    def offset_of(self, row_id: int) -> int:
        """第 `row_id` 行的字节偏移（**事实来源是文件**，这里只是内存索引的读数）。

        ## 压缩段里这是**近似**：返回该行所在块的起始文件偏移

        旧格式（无文件头）里每一行在文件里有精确位置，这个数就是它的偏移。块级
        压缩段（`SDBRB1`）**没有逐行偏移**：一行的载荷只有解压它所在的那一块之后
        才存在，文件里根本没有"这一行从哪开始"这回事。所以这里返回**该行所在块的
        起始文件偏移**（同一块里的所有行返回同一个数），并在 docstring 里把它写成
        近似——这是一个**行为变化**，不许悄悄改。

        调用方可以拿它做"大致盘上位置 / 块缓存键"，**不许**拿它加 4 去读一行：
        那一行在解压后的块里，不在文件的这个位置。读行请走 `read` / `read_raw`。
        """
        self._flush_pending()
        row = _row_id_of(row_id, "取偏移", len(self._offsets))
        return self._offsets[row]

    # ------------------------------------------------------------ 截断

    def truncate(self, count: int) -> None:
        """把段截到前 `count` 行（`0 ≤ count ≤ 总行数`；等于总行数就是 no-op）。

        ## 压缩段（`SDBRB1`）的跨块处理

        * `count == 0` ⇒ 文件**只剩 7 字节魔数**（不是 0 字节）：0 字节会被当成
          旧格式的空段（分派只看魔数），重开之后"压缩段"这个身份就丢了。
        * `count` 正好落在块边界 ⇒ 直接把文件截到**那一块的起始偏移**，一块都不用
          解压。
        * `count` 落在块中间 ⇒ **解压那一块、只留前 k 行、重新压、写回块起点，再
          把文件尾截掉**。重压出来的块可能比原来短（多出来的字节必须截掉，否则
          下一次开库会把旧块尾当成新块头）；也可能更长（后面本来就没有块了，
          写长一点不会覆盖任何东西）。

        旧格式的截断是同一件事的简单版：截到第 `count` 行的精确偏移（`count == 0`
        ⇒ 0 字节，与旧格式"没有文件头"一致）。

        ## 墓碑一起截

        被截掉的行号上如果还挂着墓碑，`_load_tombstones` 重开时会报"墓碑指向的行号
        越过段尾"⇒ **库打不开**。所以截断把墓碑的坐标空间一起截断（内存 + `.del`
        文件），这是"截断"这个动作的一部分，不是顺手清理。
        """
        self._flush_pending()
        if isinstance(count, bool) or not isinstance(count, int):
            raise ValueError(
                f"truncate 的行数必须是整数，收到 {type(count).__name__}：{count!r}")
        total = len(self._offsets)
        if not 0 <= count <= total:
            raise IndexError(
                f"truncate 的行数越界：{count}（当前共 {total} 行）")
        if count == total:
            return
        if self._blocked:
            self._truncate_blocked(count)
        else:
            cut = self._offsets[count] if count else 0
            self._fh.truncate(cut)
            del self._offsets[count:]
            self._payloads = None
        self._drop_tombstones_from(count)
        if self._fsync:
            os.fsync(self._fh.fileno())

    def _truncate_blocked(self, count: int) -> None:
        """压缩段的截断：块边界直接截文件，块中间解压→留前 k 行→重压→截尾。"""
        assert self._blocks is not None, "压缩段没有块表：_scan 的分派漏了"
        table = self._blocks
        if count == 0:
            self._fh.truncate(len(row_blocks.MAGIC))
            self._blocks = row_blocks.BlockTable()
            self._offsets = []
            self._payloads = None
            return
        block = table.locate(count)[0]
        within = count - table.row_starts[block]
        start = table.starts[block]
        if within == 0:
            # 正好在块边界：第 block 块及其后全部消失，不用解压任何东西。
            self._fh.truncate(start)
            new = table.take(block)
        else:
            raw = self._read_block(block)
            rows = row_blocks.split_rows(
                raw, table.counts[block], block, self.path)
            blob = row_blocks.encode_block(rows[:within])
            self._fh.seek(start)
            self._fh.write(blob)
            self._fh.flush()
            self._fh.truncate(start + len(blob))
            new = table.take(block)
            new.add_block(start, blob)
        self._blocks = new
        self._offsets = new.offsets()
        self._payloads = None

    def _drop_tombstones_from(self, count: int) -> None:
        """丢掉行号 `≥ count` 的墓碑（内存台账 + `.del` 文件）。

        不丢的话，重开时 `_load_tombstones` 看到"墓碑指向的行号越过段尾"会抛
        `Corrupt`——**库打不开**。墓碑的坐标空间必须跟行号空间一起被截断。
        """
        stale = [row for row in self._tombstones if row >= count]
        if not stale:
            return
        for row in stale:
            del self._tombstones[row]
        self._rewrite_tombstones()

    def _rewrite_tombstones(self) -> None:
        """按内存台账重写 `<段名>.del`（只在截断之后用）。

        盘是权威，所以这里**真的重写**而不是只改内存：留一条越界墓碑，下次打开就
        是 `Corrupt`。没有墓碑可写时留 0 字节（`_recover` 截到 0 的正常中间态，
        `_append_tombstone` 看到 0 字节会自己补 4 字节头）。
        """
        if self._del_fh is not None:
            self._del_fh.close()
            self._del_fh = None
        if not self._tombstones:
            # 0 字节是正常中间态（与 `_recover` 截到 0 的形态一致），不删文件：
            # `_append_tombstone` 看到 0 字节会自己补头。文件本来不存在就不去建它
            # （内存台账可能来自 `_restore_tombstones()`，盘上并没有墓碑）。
            if self._del_path.exists():
                self._del_path.write_bytes(b"")
            return
        buf = bytearray(_DEL_HEADER)
        for row in sorted(self._tombstones):
            buf += _DEL.pack(row, self._tombstones[row])
        self._del_path.write_bytes(bytes(buf))
        if self._fsync:
            with open(self._del_path, "rb") as fh:
                os.fsync(fh.fileno())

    # ------------------------------------------------------------ 元信息

    def __len__(self) -> int:
        """总行数（含已墓碑的行）——**墓碑不改变行号空间**，这是本模块的要害。

        压缩段里先刷未落盘的缓冲：`append` 交出去的行号是**当场**就有效的，
        `len()` 必须立刻把它数进去（否则下一行 `append` 会拿到重复的行号）。
        """
        self._flush_pending()
        return len(self._offsets)

    @property
    def live(self) -> int:
        """未墓碑的行数。"""
        self._flush_pending()
        return len(self._offsets) - len(self._tombstones)

    def is_tombstoned(self, row_id: int) -> bool:
        self._flush_pending()
        row = _row_id_of(row_id, "查墓碑", len(self._offsets))
        return row in self._tombstones

    def death_seq_of(self, row_id: int) -> int | None:
        """第 `row_id` 行**死在那一笔提交**（spec-1 §4.1）；**活行 ⇒ `None`**。

        为什么要有这个读口：`is_tombstoned()` 只回答"死没死"，而 `row_dead_seq()` /
        对拍要的是**序号**。让它们去摸 `_tombstones` 这个私有字段，等于把"哪一份墓碑
        是权威"在第二个地方重新回答一遍（迟早分叉）。

        **`None` 必须与 `0` 分得开**：`0` 是合法的 `seq`（迁移基线），拿它当"活行"
        会让基线上回填的行看起来全都死了；反过来把活行返回成 `0` 会让"没死"和
        "死在 0"长得一样。
        """
        row = _row_id_of(row_id, "查死亡序号", len(self._offsets))
        return self._tombstones.get(row)

    @property
    def del_name(self) -> str:
        """墓碑文件的**名字**（`<段名>.del`），供 store 侧 `_note()` 用。

        store **不许**去摸 `_del_path`（私有字段）：提交点的 `_tracked_names()` 也要
        拼出**同一个**名字，两处各拼一次迟早分叉，而分叉的表现是"提交点里记着另一个
        文件"——那个文件永不被截断，墓碑因此静默失效。
        """
        return self._del_path.name

    def flush(self) -> None:
        """把**压缩段**内存里的行压成块写下去（旧段是 no-op）。

        为什么单独给一个口：_commit_atomically() 换提交点之前要按**盘上的字节长度**记账，
        而压缩段的行可能还在缓冲里（攒到 8 KB 才落盘）。如果不先刷，lengths['<kind>.rows']
        会记成"只有魔数那 7 字节" ⇒ 下次 _recover() 按这个长度把整块截掉、**行全没了**。
        收口放在提交那一步（而不是每次 ppend）是为了让块攒得大、压缩比不塌。
        """
        if self._closed:
            raise ValueError("段文件已关闭")
        self._flush_pending()
        self._fh.flush()

    def fsync(self) -> None:
        """把已写的字节压到盘上（`fsync=True` 时 `append` 每条都做一次）。

        **墓碑一起压** ✓ —— store 在提交之前调这里，所以"数据 + 墓碑"在同一个持久化
        窗口里落地；漏了它就会出现"数据换了、墓碑没落盘"⇒ 重开之后旧行复活 ✗。
        """
        if self._closed:
            raise ValueError("段文件已关闭")
        # 压缩段：没压块的行先落盘，否则"提交了"只是提交了一个内存里的列表。
        self._flush_pending()
        self._fh.flush()
        os.fsync(self._fh.fileno())
        if self._del_fh is not None:
            os.fsync(self._del_fh.fileno())

    def close(self) -> None:
        """落盘后关闭句柄（幂等）。"""
        if self._closed:
            return
        try:
            self.fsync()
        finally:
            if self._mm is not None:
                self._mm.close()
                self._mm = None
            self._payloads = None
            self._fh.close()
            if self._del_fh is not None:
                self._del_fh.close()
                self._del_fh = None
            self._closed = True

    def __enter__(self) -> "RowSegment":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
