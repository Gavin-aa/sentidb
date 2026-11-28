"""图段：定长边记录 + **封存时构建的双向 CSR**。

## 边是一等实体，只存一份（spec §4.4）

    边段     X.edges    定长记录 `(src: i64, dst: i64, kind: u8)` = 17 字节，**没有文件头**
    出邻接   X.out      CSR：按 src 排序的**边号** + 偏移数组（封存时构建）
    入邻接   X.in       CSR：按 dst 排序的**边号** + 偏移数组（封存时构建）

**三条判据，每条都对着一个具体的错法**（计划 Task 6 的开头就是这么写的）：

1. **一条边只出现一次** —— 错法是把边存两份（出边一份、入边一份），于是**边数翻倍，
   而查询结果全对**。所以这条判据断的是 `edge_count`，而它**从文件大小算**
   （`st_size // 17`）：从内存集合数的实现在盘上真写了两份时**照样对**。
2. **两个方向都能查，且互为反向** —— 错法是 `in_neighbors` 直接返回 `out_neighbors`，
   或者入邻接按 src（而不是 dst）建。两份 CSR 的**唯一差别**是"按哪一端做键"。
3. **CSR 是派生的** —— 删掉 `.out`/`.in` 能从边段重建且逐条相同。这条必须**同时**
   断两件事：答案不变（退回扫边段），以及**取数动作变多**——只断答案的话，
   一个"从来不建也不读 CSR、每次都扫边段"的实现每一句都过（见计划的 G109）。
   计数器 `csr_lookups` / `csr_fallbacks` / `edge_reads` 就是为这条判据存在的。

## 与计划 Task 6 Step 2 样例的四处实质差别（见计划的 G109）

| 计划样例写的 | 为什么不行 | 这里的做法 |
|---|---|---|
| CSR 存**邻居 id** | spec §5.3 写的是"按 src/dst 排序的**边号** + 偏移数组"。邻居 id 丢掉 `kind`，两条只有 `kind` 不同的平行边在邻居值里一模一样（`sorted(set(...))` 会**静默**吃掉一条），而计划给这条变异配的用例**杀不掉它**（那个夹具里没有重复邻居，`set()` 前后完全一样） | CSR 存**边号**，于是"这一条目指向哪条边、什么 kind"可以逐条对拍 |
| 条目引用的节点不在 `node_ids` 里时，留在数组里、offsets 数不到 | 那条边**静默**从邻接里消失（边段里还在，谁都查不到） | 构造 CSR 时**当场报错** |
| 没有"读了多少条边记录"的读数 | 判据 3 变成恒真：一个从不碰 CSR 的实现照样全绿 | `edge_reads` / `csr_lookups` / `csr_fallbacks` 三个计数器 |
| 只有"删了再重建、答案相同"这一条 | 同上：`drop_csr_for_test()` 可以是个空操作、`rebuild_csr()` 也可以是 | 删掉之后**盘上不许再多出文件**、退回扫边段的读数要**恰好等于边数**、重建出来的字节要与封存那份**逐字节相同** |

## 两条本模块**不做**的事（如实写下，都留给后面的 Task）

1. **段级墓碑没接**（`X.del`）：边删不掉。与行段同一条边界（G106 推论 2）——
   接上来的时候要有一条"删掉的边不再出现在邻接里"的用例主动改红。
2. **节点号是整数，不是 `EntityKey`**：真数据里边的两个端点是 `CHAR(32)` 的
   `user_id`（实测 `follows` 4115 条、主键 `(follower_id, followee_id)`、0 条重复、
   0 条自环），而 spec §5.3 的边记录是 i64。**"`EntityKey` → 节点号"的那张表
   目前没有归属**（谱系上它属于统一提交那一层）。本模块只管"整数端点"这一段，
   不自己发明一套哈希（哈希撞了就是两条边合成一条，而那种错查不出来）。
3. **绕过对象往文件里写之后，写路径的幂等表不会自己刷新**：`add_edge` 的"这条边在不在"
   来自打开时扫出来的那张表（写路径要 O(1)，4,115 条边逐个全表扫是 O(n²)）。外部改
   文件是越界操作——**读路径全部以文件为准**（`edge_count` / `edge_records` / 邻接 /
   重建），所以读到的都是事实；但接着 `add_edge` 有可能再写一条重复记录，
   而那条重复会被**下一次打开**当场拒掉（`_scan` 的重复端点对检查）。
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path

from sentidb.storage.csr import CSR, checked_i64, checked_int
from sentidb.storage.segment_kind import (EDGE_TOMBSTONE_HEADER, TEMP_SUFFIX,
                                          Corrupt, SegmentKind,
                                          UnsupportedFormat,
                                          derived_suffixes,
                                          rebuild_placeholder_note, suffix_of)

#: 边记录的格式（spec §5.3：`src: i64, dst: i64, kind: u8`）。
#: **定长**是关键：边号 = 记录号，第 N 条的偏移就是 `N × 17`，不需要偏移表。
#: 加字段时这条常量与"边段大小必须是它的整数倍"要一起改——那是格式变更，
#: 不是"顺手多存一个字段"。
RECORD = struct.Struct("<qqB")
RECORD_BYTES = RECORD.size              # 17

#: `kind` 的取值上限（记录里它是一个 u8）。
KIND_MAX = 255

#: 图段主文件的后缀（`.edges`）。派生结构 `.out` / `.in` 就贴在同一个名字上——
#: 名字只从 `segment_kind` 取，读写两侧才不会各拼一次、迟早分叉。
MAIN_SUFFIX = suffix_of(SegmentKind.GRAPH)
OUT_SUFFIX, IN_SUFFIX = derived_suffixes(SegmentKind.GRAPH)

#: 死边清单（`<名字>.del`，`_DEL v2`：**4 字节头 `b"SDB\x01"`** + 每条 **4 字节** `<I`
#: 边号）—— 与行段同一套设计 ✓（`row_segment.py` 的 `<段名>.del` ✓），但**只有边号、
#: 没有 `death_seq`**：边没有版本（spec-1 §3.2 / §4.2）✓。
#: 边号就是记录号 ✓，邻接与 CSR 都按它索引 ✓
#: ⇒ 删除只能"**就地标记**" ✓：挪动任何一条都会让还记着旧边号的 CSR 静默指错 ✗。
#: 两族的区别**只靠头里的 version 字节**（行 `0x02` / 边 `0x01`）——**不靠文件名**，
#: 真名就是 `<关系名>.del`（如 `follow.del`，D-04）。
#: 头字节本身在 `segment_kind` 一处定义：`multimodel._recover` 也要验同一个指纹。
DEL_SUFFIX = ".del"
_DEL_HEADER = EDGE_TOMBSTONE_HEADER
_DEL = struct.Struct("<I")

#: 每次读盘最多几条记录（只是别把整个大文件一次读进内存，与判据无关）。
_CHUNK_RECORDS = max(1, (1 << 20) // RECORD_BYTES)


@dataclass(frozen=True)
class Edge:
    """一条边记录。`edge_id` 就是它在边段里的记录号。"""

    edge_id: int
    src: int
    dst: int
    kind: int

    @property
    def pair(self) -> tuple[int, int]:
        """端点对 `(src, dst)`——边段里**唯一**，也是这条边的身份。"""
        return (self.src, self.dst)


class GraphSegment:
    """追加式定长边段 + 两套 CSR。

    `edge_count` 数的是**边段里的记录数**——它必须等于去重后的边数。
    存两份的实现（出边一份、入边一份）会让它翻倍，而**查询结果全对**：
    这就是为什么这条判据断的是这个数，而不是"查询对不对"。
    """

    def __init__(self, path, *, create: bool = False) -> None:
        self.path = Path(path)
        self.out_path, self.in_path = self.csr_paths_of(self.path)
        self._closed = False
        #: **解码出的边记录条数**（一次 `edge_at` 加一；块读按"这一块解码出几条"一次加够）。
        #: 口径**没有**因为块读而变：它数的始终是"取走了几条记录"，不是"发了几次读"——
        #: 逐条实现是"每条一次 `edge_at`"，块读实现是"一块里解码出几条就加几条"，
        #: 两边在同一个查询上给出同一个数（`tests/` 里断的是这个数，不是耗时）。
        #: **给判据用的，不是优化**：一次"走了 CSR"的查询只读它命中的那几条，一次"退回
        #: 扫边段"的查询读全部；有进程内邻接缓存时，**建缓存那一次**读全部，之后每命中
        #: 一次只多一次 `fstat`（不读记录）—— 而 `csr_fallbacks` 仍然按每条查询记一次。
        #: 死边：逐条实现**根本不调用** `edge_at`（先按 `i in self._tombstones` 过滤），
        #: 块读则**只能**把死边的字节一起读进来（块是整块读的）——所以块读里的死边
        #: **不解码、不计数**，两边的读数才逐条相同。
        self.edge_reads = 0
        #: 查询走了 CSR 的次数 / **没走 CSR** 的次数（扫边段，或者命中 `_adjacency_for_read`
        #: 那张内存表：两者都是"这一段没有可用的派生结构"）。一条"从不读 CSR"的实现
        #: 在这两项上现形。
        self.csr_lookups = 0
        self.csr_fallbacks = 0
        #: 端点对 → (边号, kind)。**只服务写路径的幂等**（真数据的主键就是这对端点），
        #: 读路径一律走 CSR 或边段：查询若从这里答，CSR 就又一次变成没人用的摆设。
        self._identity: dict[tuple[int, int], tuple[int, int]] = {}
        self._out: CSR | None = None
        self._in: CSR | None = None
        #: **死边号**（落盘在 `<名字>.del` ✓，见 `DEL_SUFFIX` 的注释 ✓）。
        self._del_path = self.path.with_name(
            self.path.name[: -len(MAIN_SUFFIX)] + DEL_SUFFIX)
        self._tombstones: set[int] = set()
        self._del_fh = None
        #: 记过墓碑之后 CSR 就**过期**了 ✓ —— 它是从"还没有死边"的那一份边段建的 ✓
        #: ⇒ `_csr_for_read` 必须返回 `None`，让读路径退回扫边段 ✓（那条路只看活边 ✓）。
        self._csr_stale = False
        #: **只读的进程内邻接缓存** ✓：`(出, 入)` 两份「节点 → 邻居列表」✓。
        #: 只服务**没有派生结构、也没封存过**的段 ✓（口径见 `_adjacency_for_read` ✓）；
        #: 封存过的段一律走 CSR ✓。失效只有三处：追加 / 记墓碑 / 重建 CSR ✓。
        self._adjacency: tuple[dict[int, list[int]], dict[int, list[int]]] | None = None
        #: 建缓存那一刻的**记录数**（`edge_count`，从文件大小算）。每次命中先比一次：
        #: 文件被外部追加/截断过就重建 —— 「读路径全部以文件为准」在缓存上也成立 ✓。
        self._adjacency_edges = 0
        # 盘上有派生结构 ⇒ 这一段封存过（崩在两次 os.replace 之间时只有一份，
        # 也按封存算：宁可不许追加，也不要让盘上的 CSR 悄悄过期）。
        self._sealed = self.out_path.is_file() or self.in_path.is_file()

        if create:
            if self.path.is_file() and self.path.stat().st_size > 0:
                raise ValueError(
                    f"create=True 却给了一个非空的边段：{self.path}"
                    f"（{self.path.stat().st_size} 字节）。create 是『从空开始』，"
                    f"静默清空会把已经提交过的边删掉——要重建请先自己删掉文件")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # `create=True` 是"**从空开始**"⇒ 旧墓碑一起清掉（与 `RowSegment` 对齐）。
            # 不清的后果不是报错，而是**旧边号套到新段的边上**：主文件被重建之后旧
            # `.del` 里的边号必然越界 ⇒ 新段的第一条边（边号 0）在同一瞬间就是死的。
            # 清掉之后"越界"才是一个**只可能来自损坏**的状态，可以放心报 `Corrupt`。
            # ⚠️ 已知边界（复审实测）：若提交点的 `lengths` 里**记过**这个 `.del` 的长度，
            # 删掉它之后**下一次开库**会把它的消失报进 `recovered_short`
            # （`('follow.del', N)`）——行族 `RowSegment(create=True)` 本来就是这个行为，
            # 本 Task 与它对齐、不额外处理（那一格只有"绕过对象删/重建段"的库会遇到）。
            self._del_path.unlink(missing_ok=True)
            # buffering=0（raw I/O）：Python 自己的读缓冲是看不见的一层缓存，
            # 外部截断之后它还会拿旧字节服务后续读（行段/向量段都踩过这条路）。
            self._fh = open(self.path, "w+b", buffering=0)
        elif self.path.is_file():
            self._fh = open(self.path, "r+b", buffering=0)
        else:
            # **不给 create 就是不给建**：拼错路径时静默建一个空段，
            # 比报错危险得多（空段读出来是 0 条边，看起来像一个"还没有数据的正常段"）。
            raise FileNotFoundError(
                f"边段文件不存在：{self.path}（要新建请显式 create=True）")

        try:
            # **墓碑必须先于 `_scan()` 读** ✓：`_scan` 建的是端点对幂等表，而
            # `add_edge()` 的"同一条边"判定**只查那张表**（写路径要 O(1)，不逐条扫段）。
            # 墓碑晚读 ⇒ 死边留在表里 ⇒ **重开库之后补回同一条边**会拿到**死边号**、
            # `edge_count` 不增（一次静默丢弃：调用方以为加上了）。
            # ⚠️ 同会话那条既有用例（`test_a_deleted_edge_can_be_added_back`）**杀不了
            # 这个顺序**（它不重开，墓碑本来就在内存里，实测过了）；真正的杀手是
            # `tests/test_as_of.py` 里"删边 → 重开 → 再补同一条边"那条。**顺序本身
            # 仍然必要**，只是"哪条用例会红"要说实测口径。
            # **越界校验放在 `_scan()` 之后**（`_check_edge_tombstones`）：记录数由
            # **文件大小**（`fstat`）算、`_scan()` 之前就有，所以这**不是**"扫完才知道
            # 有多少条边"；拆成两步是因为**解析必须先于 `_scan()`**（死边不进幂等表），
            # 范围校验是对解析结果的一次整体检查，跟着放在构造的最后（先让结构扫完、
            # 再报墓碑越界）。行段那边是另一回事：它的行号空间来自 `_offsets`（扫出来的）。
            self._load_edge_tombstones()
            self._scan()
            self._check_edge_tombstones()
        except BaseException:
            self._fh.close()                # 打开失败不许留下一个半开的句柄
            self._closed = True
            raise

    # ------------------------------------------------------------ 路径

    @staticmethod
    def csr_paths_of(path) -> tuple[Path, Path]:
        """ `(出邻接, 入邻接)` 两份派生结构的路径：`<名字>.out` / `<名字>.in`。

        主文件必须叫 `<名字>.edges`——不检查的话，同一个边段在两处会派生出**不同**的
        CSR 路径（`with_suffix` 会拿最后一个点当后缀），而"另一处建的 CSR 我没看见"
        表现成"邻接少了几条边"，不报错。
        """
        name = Path(path).name
        if not name.endswith(MAIN_SUFFIX):
            raise ValueError(
                f"图段的主文件必须叫 <名字>{MAIN_SUFFIX}，收到 {name!r}——"
                f"它的派生结构 {OUT_SUFFIX}/{IN_SUFFIX} 要贴在同一个名字上")
        stem = name[: -len(MAIN_SUFFIX)]
        if not stem:
            raise ValueError(f"图段的名字不能是空的（{name!r} 只剩一个后缀）")
        return (Path(path).with_name(stem + OUT_SUFFIX),
                Path(path).with_name(stem + IN_SUFFIX))

    # ------------------------------------------------------------ 扫描

    def _scan(self) -> None:
        """打开时把边段读一遍，建"端点对 → (边号, kind)"表；**顺便校验格式**。

        定长记录有一个廉价的完整性判据（与向量段"文件大小必须是 `dim×4` 的整数倍"
        同一条）：大小必须是 17 的整数倍，否则最后那条记录被截断了。
        行段没有等价的一行话，所以那边只能逐行验长度前缀。

        重复的端点对**当场报错**：I-MODEL 说每条边恰好一条记录，而两条记录会让邻接里
        出现两条同样的边（查询结果看起来"多了一条边"，但不报错）。真数据里
        `follows` 的主键就是 `(follower_id, followee_id)`——重复边不该存在。
        """
        self._identity.clear()
        size = os.fstat(self._fh.fileno()).st_size
        if size % RECORD_BYTES:
            raise ValueError(
                f"边段的大小 {size} 字节不是记录长度 {RECORD_BYTES} 的整数倍——"
                f"第 {size // RECORD_BYTES + 1} 条记录被截断了（{self.path}）")
        count = size // RECORD_BYTES
        done = 0
        while done < count:
            take = min(_CHUNK_RECORDS, count - done)
            raw = self._read_at(done * RECORD_BYTES, take * RECORD_BYTES)
            if len(raw) != take * RECORD_BYTES:
                raise ValueError(
                    f"边段读到 {len(raw)} 字节，按大小算这一段有 {count} 条记录、"
                    f"应该读到 {take * RECORD_BYTES} 字节（{self.path}）")
            for i in range(take):
                src, dst, kind = RECORD.unpack_from(raw, i * RECORD_BYTES)
                edge_id = done + i
                if edge_id in self._tombstones:
                    continue            # 死边不进幂等表 ✓（否则它加不回来 ✗）
                seen = self._identity.get((src, dst))
                if seen is not None:
                    raise ValueError(
                        f"边段的第 {edge_id + 1} 条记录（边号 {edge_id}）与边号 {seen[0]} "
                        f"的端点相同：({src}, {dst})——一条边只能有一条记录（I-MODEL）。"
                        f"两条记录会让邻接里出现两条同样的边，而查询不报错"
                        f"（{self.path}）")
                self._identity[(src, dst)] = (edge_id, kind)
            done += take

    def _read_at(self, start: int, n_bytes: int) -> bytes:
        """从 `start` 起**尽力**读 n_bytes，返回真读到的（**可能短，本函数不判断**）。

        判短的三处刻意留在调用方：`_scan`（打开时）与 `edge_at` / `_iter_edge_chunks`
        （读取时）看到的是两件不同的事——"打开时文件就短了"与"打开之后文件被外部截断"，
        错误信息也不同。后两处是**同一件事**（都在打开之后读），所以措辞一致。
        """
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

    def _iter_edge_chunks(self):
        """**块读**边段：逐块产出 `(这一块的起始边号, 这一块的字节)`。

        ## 为什么要有它（一次读一块，而不是每条一次 seek + read）

        边记录是定长 17 字节（`RECORD_BYTES`），逐条 `edge_at()` 读全段是 N 次
        `seek + read(17)`（真库 152,601 条）。块读把同样的字节按 `_CHUNK_RECORDS`
        （1 MB）一块取回来，解包交给 `RECORD.unpack_from(raw, 偏移)`——
        **读盘是块读，只有解包留在 Python 循环里**，与 `_scan()` 完全同一个写法。
        读到的字节与逐条读**完全一样**（同一段文件、同一个起点计算），所以答案、
        顺序、报错都不变，变的只是"发了几次读"。

        ## 为什么不做成 `_scan()` 的一部分

        `_scan()` 在**打开**时跑、建的是写路径要用的端点对幂等表；块读服务的是**读完
        整段返回记录列表**的读路径（`edge_records()` / `live_edge_records()`）。
        两者的量纲不同（一个数 `size % 17`、一个解 Edge），硬塞进一个循环只会让
        "打开时文件就短了"那条错误和"打开之后被外部截断"混成一句。

        ## 短读

        一块没读满 ⇒ 与 `edge_at()` 同样的判定、同样指向"打开之后文件被外部截断了"：
        两处都是"打开**之后**才发生的事"，而 `_scan()` 那句指的是"打开时文件就短了"。
        """
        count = self.edge_count              # 从文件大小算（fstat），块边界只能按它切
        done = 0
        while done < count:
            take = min(_CHUNK_RECORDS, count - done)
            raw = self._read_at(done * RECORD_BYTES, take * RECORD_BYTES)
            if len(raw) != take * RECORD_BYTES:
                raise ValueError(
                    f"边段的第 {done + 1} 条记录（边号 {done}）起的那一块只读到 "
                    f"{len(raw)} 字节，按记录长度算该读到 {take * RECORD_BYTES} 字节——"
                    f"打开之后文件被外部截断了（{self.path}）")
            yield done, raw                  # 边号基准 + 整块字节：解包由调用方 unpack_from
            done += take

    def _bulk_edge_records(self, *, live_only: bool) -> list[Edge]:
        """整段边记录的**块读**实现：`edge_records()` / `live_edge_records()` 共用一份。

        `live_only=True` 就是"跳过墓碑"那一版：**块读不受墓碑影响**（死边的字节照样
        被读进来，`_CHUNK_RECORDS` 的块边界不能因为墓碑而移动，否则块大小、读次数、
        错误文案都随墓碑分布变化），死边只在**解包之后**被丢掉。

        ## `edge_reads` 为什么加的是"解码出的条数"

        这个计数器的旧语义是"调了几次 `edge_at`"：旧实现先按墓碑过滤、**只对活边**
        调 `edge_at` ⇒ 旧读数 = 活边数（`edge_records()` 那一支 = 全部记录数）。
        块读把死边的字节也读了，但读数必须**逐条等价**（`tests/test_graph_segment.py`
        断的是差值），所以这里按"这一块解码出几条"加、死边不计。加在块尾而不是
        每条加一次：一块一次 `+=`，读数相同、开销可忽略。
        """
        records: list[Edge] = []
        append = records.append
        tombstones = self._tombstones
        unpack_from = RECORD.unpack_from     # 局部化：这个循环每段要跑几十万次
        step = RECORD_BYTES
        make = Edge
        for base, raw in self._iter_edge_chunks():
            before = len(records)
            for offset in range(0, len(raw), step):
                edge_id = base + offset // step
                if live_only and edge_id in tombstones:
                    continue                 # 死边不解码、不计数（见 docstring 末段）
                src, dst, kind = unpack_from(raw, offset)
                append(make(edge_id=edge_id, src=src, dst=dst, kind=kind))
            self.edge_reads += len(records) - before
        return records

    # ------------------------------------------------------------ 写

    def add_edge(self, src: int, dst: int, *, kind: int = 0) -> int:
        """加一条边，返回它的边号（= 记录号）。**同一条边写第二遍是幂等的**。

        边段里的一行就是一条边（spec §4.4），而一条边的身份是它的端点对
        `(src, dst)`——真数据里 `follows` 的主键就是这一对。所以：

        - 同一个端点对 + 同一个 `kind` ⇒ **什么都不写**，返回原来的边号
          （写第二遍是"重复导入"这类批量路径的常态，多存一条会让邻接里多一条边）
        - 同一个端点对 + 不同的 `kind` ⇒ **当场报错**：一条边只有一个 kind，
          静默覆盖会让"这条边是什么关系"悄悄变成另一个意思
        """
        self._require_open()
        if self._sealed:
            raise ValueError(
                f"这一段已经封存（派生结构在盘上：{self.out_path.name} / "
                f"{self.in_path.name}）——再追加会让封存时建好的 CSR 与边段不再相符，"
                f"而那种不一致不报错，只让邻接少几条边。要接着加边请开一个新段")
        s = checked_i64(checked_int(src, where="边的起点"), where="边的起点")
        d = checked_i64(checked_int(dst, where="边的终点"), where="边的终点")
        k = self._kind_of(kind)
        existing = self._identity.get((s, d))
        if existing is not None:
            edge_id, old_kind = existing
            if old_kind != k:
                raise ValueError(
                    f"边 ({s}, {d}) 已经存在（边号 {edge_id}），它的 kind 是 {old_kind}，"
                    f"现在要给同一对端点写 kind={k}——一条边只能有一个 kind，"
                    f"静默覆盖会让『这条边是什么关系』悄悄变成另一个意思")
            return edge_id

        blob = RECORD.pack(s, d, k)         # 先打包：范围/类型的问题在这里就报
        self._fh.seek(0, os.SEEK_END)
        self._fh.write(blob)
        self._fh.flush()
        edge_id = self.edge_count - 1       # 边号来自盘上的事实（写完之后文件长了一条）
        self._identity[(s, d)] = (edge_id, k)
        self._adjacency = None          # 段长了 ⇒ 缓存过期 ✓（下次查询重建 ✓）
        return edge_id

    @staticmethod
    def _kind_of(kind) -> int:
        """`kind` 是 u8：`None`、`bool`、非整数、越界**都当场报错**。"""
        value = checked_int(kind, where="边的 kind")
        if not 0 <= value <= KIND_MAX:
            raise ValueError(
                f"边的 kind 必须落在 0…{KIND_MAX}（记录里它是一个 u8），收到 {value}")
        return value

    # ------------------------------------------------------------ 封存与派生结构

    def seal(self) -> int:
        """封存：从边段重建两套 CSR 并落盘，之后不许再加边。返回条目数（出 + 入）。

        封存两次是**幂等**的：重建本身幂等，而"封存"的语义是"这一段不再变"，
        重复一次不改变任何事。
        """
        written = self.rebuild_csr()
        self._sealed = True
        return written

    def rebuild_csr(self) -> int:
        """从**边段文件**重建两套 CSR 并落盘，返回条目数（出 + 入）。

        事实来源是边段（spec §5.3），所以这里是**从边段的字节**读回来（块读，与
        `live_edge_records()` 同一条路），不是从内存里的端点表拼一份：内存表只服务
        写路径的幂等，而"CSR 能从边段重建"这句话要真的成立
        （`test_the_csr_is_rebuilt_from_the_edge_segment_file_not_from_memory`）。
        死边不进 CSR ✓（块读把它们的字节也读进来，解包之后丢掉）。
        """
        self._require_open()
        out_entries: list[tuple[int, int]] = []
        in_entries: list[tuple[int, int]] = []
        nodes: set[int] = set()
        for edge in self.live_edge_records():
            edge_id = edge.edge_id
            nodes.add(edge.src)
            nodes.add(edge.dst)
            out_entries.append((edge.src, edge_id))
            in_entries.append((edge.dst, edge_id))
        out = CSR(nodes, out_entries)
        into = CSR(nodes, in_entries)
        self._write_csr(self.out_path, out)
        self._write_csr(self.in_path, into)
        self._out, self._in = out, into
        self._csr_stale = False          # 刚重建过 ⇒ 盘上这份是新的 ✓
        self._adjacency = None          # 从边段重来一遍 ⇒ 缓存跟着作废 ✓
        return out.n_entries + into.n_entries

    @staticmethod
    def _write_csr(path: Path, csr: CSR) -> None:
        """派生结构一律"先写 `.tmp` 再 `os.replace`"（与向量段的 `.ids` 同一个写法）。

        崩在 `replace` 之前 ⇒ 盘上只多一个没人读的 `.tmp`；`replace` 之后 ⇒ 这一份
        一整份可见。**绝不出现"半个 CSR 被当成完整的读"**（半份的 offsets 会让
        二分查找返回错误区间，而那是静默的）。
        """
        temporary = Path(path).with_name(Path(path).name + TEMP_SUFFIX)
        try:
            with open(temporary, "wb") as handle:
                handle.write(csr.to_bytes())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    @property
    def has_csr(self) -> bool:
        """两份 CSR **都在盘上**。

        只在一份时（崩在两次 `os.replace` 之间）为假，但查询仍然对——按方向各自
        退回扫边段；而"这一段封存过"的判据是**或**，所以那种半份状态也不许再追加。
        """
        return self.out_path.is_file() and self.in_path.is_file()

    @property
    def sealed(self) -> bool:
        """这一段是不是已封存（盘上有派生结构，或者本进程里 `seal()` 过）。"""
        return self._sealed

    def _csr_for_read(self, direction: str) -> CSR | None:
        """**读路径**：有就解出来用，没有就返回 `None`（读路径绝不顺手构建）。

        顺手构建的后果不是报错，是"删掉派生结构"这件事**观测不到**——CSR 一查就在，
        于是"CSR 是派生的"这条判据变成恒真。
        """
        if self._csr_stale:
            # 记过墓碑 ⇒ 盘上那份 CSR 里**还带着死边** ✓ ⇒ 不许用它 ✗。
            # 返回 None 会让读路径退回"扫边段" ✓ —— 那条路走 `live_edge_records()` ✓，
            # 所以它是**自动**正确的 ✓（不用在 CSR 那一支再补一遍过滤 ✗）。
            return None
        cached = self._out if direction == "out" else self._in
        if cached is not None:
            return cached
        path = self.out_path if direction == "out" else self.in_path
        if not path.is_file():
            return None
        csr = CSR.from_bytes(path.read_bytes(), where=path.name)
        if direction == "out":
            self._out = csr
        else:
            self._in = csr
        return csr

    def drop_csr_for_test(self) -> None:
        """**只为判据存在**：删掉两份 CSR 文件，并清掉内存里那一份（边段一个字节不动）。

        名字里带 `for_test` 是刻意的——它是一个测试钩子，不是一个 API。
        **清内存那一半是关键**：只删文件的话，内存里的 CSR 还在，
        于是"删掉派生结构之后取数动作变多"会被内存挡掉，判据恒真。
        删完之后读仍然正确（退回扫边段），`rebuild_csr()` 会把它重建出来。
        """
        self._out = None
        self._in = None
        for path in (self.out_path, self.in_path):
            path.unlink(missing_ok=True)

    # ------------------------------------------------------------ 读

    def out_neighbors(self, node: int) -> list[int]:
        """`node` 的出邻居。**CSR 在就用 CSR，不在就扫边段**——两条路逐条相同。

        退回扫边段不是"兜底逻辑"：CSR 是派生结构，删掉它（重建之前）数据照样要读得
        出来。差别只在取数动作的多少，那个差别在 `edge_reads` 上看得见。
        """
        return self._neighbors(node, "out")

    def in_neighbors(self, node: int) -> list[int]:
        """`node` 的入邻居。**与出邻接是两份各自按一端排序的索引**，不是同一份。"""
        return self._neighbors(node, "in")

    def _neighbors(self, node: int, direction: str) -> list[int]:
        """两个方向的**唯一**实现——差别只有"按哪一端做键"与"取哪一端"。

        写成两条各写一遍的代码，就是"两边迟早分叉"的现场（出邻接按 dst 排、
        入邻接抄漏了一个字按 src 排，而结果看起来只是"某些节点少几条"）。
        """
        side = "出" if direction == "out" else "入"
        value = checked_i64(checked_int(node, where=f"{side}邻居查询的节点"),
                            where=f"{side}邻居查询的节点")
        csr = self._csr_for_read(direction)
        if csr is None:
            self.csr_fallbacks += 1
            adjacency = self._adjacency_for_read()
            if adjacency is not None:
                return list(adjacency[0 if direction == "out" else 1].get(value, ()))
            if direction == "out":
                return [edge.dst for edge in self.live_edge_records() if edge.src == value]
            return [edge.src for edge in self.live_edge_records() if edge.dst == value]
        self.csr_lookups += 1
        if direction == "out":
            return [self.edge_at(edge_id).dst for edge_id in csr.of(value)]
        return [self.edge_at(edge_id).src for edge_id in csr.of(value)]

    def _adjacency_for_read(self) -> tuple[dict[int, list[int]], dict[int, list[int]]] | None:
        """**只读的进程内邻接缓存**：`(出边表, 入边表)`；这一次不许缓存时返回 `None`。

        ## 为什么要有它

        CSR 不在时 `_neighbors` 原来**每条查询**都扫一遍全段：`mm-graph --among` 对 30 个
        键各查一次 ⇒ 30 × 12,452 次 `edge_at`（实测 3.3 s）。事实没变，只是被重复取了
        30 遍；这里把那一次扫描的结果留在进程里，后续查询查表。

        ## 它为什么**不是**偷偷建 CSR

        CSR 是**盘上的派生结构**（`has_csr` 看得见、`seal()` 建、`drop_csr_for_test()`
        删得掉），这是**内存里的一张表**：不落盘 ✓、不改 `_sealed` ✓、不碰 `has_csr` ✓、
        不碰 `.edges` 一个字节 ✓。写路径一条都没变 ✓（追加/墓碑各自把缓存置空 ✓）。

        ## 为什么**封存过的段一律不缓存**（返回 `None`）

        封存过的段本来就走 CSR ✓；它退回扫边段只有两种情况：墓碑把 CSR 标脏了、或者
        测试钩子 `drop_csr_for_test()` 把两份文件删了 ✓。后一种的**全部意义**就是观测
        "退回扫边段要读多少条记录"（`test_dropping_the_csr_keeps_the_answers_and_costs_more_reads`
        要求 6 次查询各读全部 4 条）——在这里插一层缓存会让那条判据变成恒真 ✗。
        所以缓存只服务"**可追加、还没封存**"的段：那正是真库上 `--among` 踩到的形态
        （`follow.edges: has_csr=False sealed=False`）。

        ## 顺序与去重语义：与扫边段**逐条相同**

        `live_edge_records()` 按边号升序、只含活边 ✓，所以按它的顺序 append 出来的邻居
        列表就是"扫边段 + 过滤"得到的那一份 ✓（同一个节点、同一个顺序、同样的重复）。
        返回时再 `list(...)` 拷一份 ✓：调用方改返回值改不到缓存 ✓（原来每次也都是新列表 ✓）。

        ## 每次命中先量一次文件（`fstat`）

        缓存不认自己的记忆、认**文件当前的记录数**：`_adjacency_edges` 与 `edge_count`
        不等就重建 ✓。于是「读路径全部以文件为准」这条判据在缓存上也成立 ✓（外部追加
        一条、或文件被截断，下一条查询就看得见 ✓），而「段已关闭 ⇒ 查询报错」也还在 ✓。
        代价是每条命中多一次 `fstat`（微秒级；省掉的是整段重扫）。

        ## 失效（三处，全在写路径）

        追加（`add_edge`）/ 记墓碑（`tombstone_edge`）/ 重建 CSR（`rebuild_csr`）各把
        `self._adjacency` 置 `None` ✓；重开库时新对象本来就没有缓存 ✓。建表只走
        `live_edge_records()` ✓ ⇒ **死边进不了缓存** ✓。
        """
        if self._adjacency is not None:
            # 一次 `fstat` 换掉整段重扫 ✓：文件被外部追加/截断过就重建 ✓，没变就直接答 ✓。
            # 它同时保住「段已关闭 ⇒ 查询当场报错」这条 ✓（关掉之后不许拿缓存答 ✗）。
            if self._adjacency_edges == self.edge_count:
                return self._adjacency
            self._adjacency = None
        if self._sealed or self.has_csr:
            return None                     # 有派生结构 / 封存过 ⇒ 走 CSR 那条原路 ✓
        edges_at_build = self.edge_count   # **先量后读**：读的途中文件又长了 ⇒ 下次命中就发现 ✓
        out_map: dict[int, list[int]] = {}
        in_map: dict[int, list[int]] = {}
        for edge in self.live_edge_records():
            out_map.setdefault(edge.src, []).append(edge.dst)
            in_map.setdefault(edge.dst, []).append(edge.src)
        built = (out_map, in_map)
        self._adjacency_edges = edges_at_build
        self._adjacency = built
        return built

    def edge_at(self, edge_id: int) -> Edge:
        """读**一条**边记录。**一次调用算一次取数动作**（`edge_reads` 的判据就在这里）。

        越界当场报（不回绕、不返回一条别的边）：回绕会让"边号算错"看起来像
        "那是一条真实的边"。

        **保留它是刻意的**：走 CSR 的查询只命中几条边号，那正是"随机读一条"的形态
        （`[self.edge_at(edge_id).dst for edge_id in csr.of(value)]`），块读在这里没有
        好处（会为了 2 条边读 1 MB）。整段扫描才是它不合适的场合——`edge_records()` /
        `live_edge_records()` 走 `_bulk_edge_records()`（块读），两者在 `edge_reads`
        上**逐条等价**：那边按"解码出的条数"加，这边一次加一。
        """
        self._require_open()
        value = checked_int(edge_id, where="边号")
        count = self.edge_count
        if not 0 <= value < count:
            raise IndexError(f"边号越界：{value}（这一段共 {count} 条边记录）")
        self.edge_reads += 1
        raw = self._read_at(value * RECORD_BYTES, RECORD_BYTES)
        if len(raw) != RECORD_BYTES:
            raise ValueError(
                f"边段的第 {value + 1} 条记录（边号 {value}）只读到 {len(raw)} 字节——"
                f"打开之后文件被外部截断了（{self.path}）")
        src, dst, kind = RECORD.unpack(raw)
        return Edge(edge_id=value, src=src, dst=dst, kind=kind)

    def edge_records(self) -> list[Edge]:
        """全部边记录（按边号升序）。**块读边段**，不查任何内存表。

        "块读"指的是**读盘方式**：一次 `_read_at` 取 1 MB、用 `RECORD.unpack_from`
        逐条解，而不是每条记录一次 `seek + read(17)`。事实来源仍然是**文件**
        （不是内存里的端点对表）——`multimodel.py` 里"`edge_count` 与 `edge_records()`
        恒等"那条判据要的正是这一点。
        """
        return self._bulk_edge_records(live_only=False)

    @property
    def edge_set(self) -> set[tuple[int, int]]:
        """全部端点对 `(src, dst)`。边段是事实来源，所以它也是**从边段的字节**算出来的
        （块读一遍 `live_edge_records()`，不查内存里那张只服务写路径的幂等表）。"""
        return {edge.pair for edge in self.live_edge_records()}

    # ------------------------------------------------------------ 死边（墓碑）

    def is_tombstoned(self, edge_id: int) -> bool:
        """这条边已经被删了吗 ✓（只读内存里那份集合 —— 它打开时就**从盘上读回来**了 ✓）。"""
        return edge_id in self._tombstones

    @property
    def del_name(self) -> str:
        """墓碑文件的**名字**（`<关系名>.del`，如 `follow.del`），供 store 侧 `_note()` 用。

        store **不许**去摸 `_del_path`（私有字段）：`_tracked_names()` 也要拼出**同一个**
        名字。⚠️ 边族**不能**用 `*.del` 去 glob（会与行墓碑撞）⇒ 只能从 `*.edges`
        枚举、剥掉 `.edges` 再拼 `.del`（D-04）。
        """
        return self._del_path.name

    @property
    def live_edge_count(self) -> int:
        """**活着的**边数 = 记录数 − 死边数 ✓。

        为什么与 `edge_count` **分成两个名字** ✗：`edge_count` 是"边段里的记录数" ✓，
        而 `multimodel.py` 有一条判据说它与 `edge_records()` **恒等** ✓ ——
        把 `edge_records()` 改成跳过死边会当场打破那条判据 ✗。**一个名字一个含义** ✓。
        """
        return self.edge_count - len(self._tombstones)

    def live_edge_records(self) -> list[Edge]:
        """**活着的**边记录（按边号升序）✓ —— 读路径用这个 ✓。

        ## 为什么是块读（而不是逐条 `edge_at()`）

        旧实现是 `[self.edge_at(i) for i in range(self.edge_count)
        if i not in self._tombstones]`：**每条记录一次 `seek + read(17)`**，而且
        `edge_at()` 里还要为"边号越界"再量一次文件（`edge_count` ⇒ `fstat`）。
        真库 `follow.edges` 有 152,601 条 ⇒ 15 万次 seek + 15 万次 fstat；
        `mm-graph --seed … --hops 1` 走"没有 CSR ⇒ 建进程内邻接"这条路时整段扫一遍，
        实测这一步就是那条命令里最大的一块。

        现在改成**块读**（`_bulk_edge_records`，块大小 `_CHUNK_RECORDS`）：读盘是一块
        一次 `_read_at`，解包用 `RECORD.unpack_from`。答案、**边号升序**、返回类型
        `list[Edge]` 都不变，变的只是"发了几次读"。

        ## 墓碑与 `edge_reads`

        **块读不受墓碑影响**：死边的字节照读（块边界不许随墓碑移动），只是解包之后
        丢掉 ⇒ 返回值里没有死边。`edge_reads` 按**解码出的活边条数**加，与"旧实现对
        活边各调一次 `edge_at`"逐条相同（这是 `tests/test_graph_segment.py` 断的东西）。

        `edge_records()` 保持"全部记录"的含义不动 ✓（那条恒等式要用它 ✓）。
        """
        return self._bulk_edge_records(live_only=True)

    def incident_edges(self, node: int) -> list[int]:
        """与 `node` 相连的**活边**的边号（出 + 入 ✓，按边号升序 ✓）。

        删一个节点之前要带走的就是这一批 ✓（`MultiModelStore.delete_many` 用它 ✓）。
        """
        value = checked_i64(checked_int(node, where="关联边查询的节点"),
                            where="关联边查询的节点")
        return [edge.edge_id for edge in self.live_edge_records()
                if edge.src == value or edge.dst == value]

    def tombstone_edge(self, edge_id: int) -> bool:
        """给第 `edge_id` 条边记一条墓碑 ✓。返回"这次是不是**新**记的"（重复记是幂等的 ✓）。

        边段本身**一个字节都不动** ✓（与行段同一条理由：边号即记录号 ✓）。
        墓碑**会落盘**（`<名字>.del` ✓）：不落盘的话，关库再开死边会**复活** ✗
        —— 实测同一条判据在行段那边就是这么发现问题的 ✓。
        """
        self._require_open()
        edge = self.edge_at(edge_id)          # 顺带校验范围与"这一条真的在盘上" ✓
        if edge_id in self._tombstones:
            return False                      # 幂等：不重复写盘 ✓
        self._tombstones.add(edge_id)
        self._append_edge_tombstone(edge_id)
        self._identity.pop(edge.pair, None)   # 死边退出幂等表 ⇒ 同一条边可以再加回来 ✓
        self._csr_stale = True                # CSR 是从"还没有死边"那份边段建的 ✓
        self._adjacency = None                # 死边不许留在缓存里 ✓（下次按活边重建 ✓）
        return True

    def _load_edge_tombstones(self) -> None:
        """把落盘的墓碑读回来（`<名字>.del`，`_DEL v2`：4 B 头 + 每条 4 B `<I` 边号）。

        ## 加载方**报错**，不截尾（spec-1 §3.2 / §3.3）

        v1 在这里"截掉尾巴继续"——那条 lenient 会吞掉"最后一条墓碑写着谁"，
        而少一条墓碑 = 那条边**复活**。0 字节是正常中间态（提交点截到 0）⇒ 当空文件。

        截断仍归 `_recover`（回滚那一侧按**提交点里记的长度**截），与"加载一个已存的
        文件"是两件不同的事。

        ## 越界边号：本函数**只解析**，范围由 `_check_edge_tombstones()` 单独判

        这个方法在 `_scan()` **之前**跑（注释见 `__init__`：死边必须先读回来，
        `_scan()` 建幂等表时要跳过它们）。**记录数不在这里算、也不必等 `_scan()`**：
        `edge_count` 由文件大小（`fstat`）得出，解析之前就有——拆成两步的真实原因是
        **解析必须先于 `_scan()`**、而范围校验是对解析结果的一次整体检查（放在构造
        最后、结构扫完之后）。两步都在 `__init__` 里、都抛 `Corrupt`（不是"加载即忽略"）。

        ⚠️ **越界现在是 `Corrupt`，不再被忽略**（spec-1 §3.2 ③：少一条墓碑 = 那条边
        复活；而多一条指向段外的墓碑同样是坏文件——猜它指谁比报错更贵）。

        `GraphSegment(create=True)` **清 `.del`**（与 `RowSegment` 对齐，见 `__init__`
        的那个 `unlink`）：所以"段被重建"之后不会留下必然越界的旧墓碑，
        "越界只能来自损坏"这句话才成立。不清的话，重建过的库**永久加不进边**
        （每次打开都被旧 `.del` 里的边号判成 `Corrupt`），而忽略则会把新段的边
        按旧边号静默标死。

        ## 读到任何墓碑 ⇒ 把 CSR 标脏（`_csr_stale`）

        封存（`seal()`）构建的 CSR 是"封存那一刻的全部边"。之后 `delete_many` 写下的
        边墓碑只改 `.del`（CSR 文件不动）；**重开**时本函数是墓碑唯一被读回来的地方，
        不在这里置脏的话 `_csr_for_read()` 会接着用那份含死边的 CSR ⇒ 邻接把已删的边
        当活边返回。`edge_count` 仍然对（它扣掉墓碑数），所以这个 bug 在计数上看不出来。
        """
        if not self._del_path.is_file():
            return
        size = self._del_path.stat().st_size
        if size == 0:
            return                          # 0 字节是正常态（提交点截到 0 时）
        raw = self._del_path.read_bytes()
        if raw[:4] != _DEL_HEADER:
            raise UnsupportedFormat(
                f"UNSUPPORTED_FORMAT：边墓碑文件的格式版本不认识：{self._del_path.name} 的"
                f"前 4 字节不是 {_DEL_HEADER!r}（收到 {raw[:4]!r}）——它是**旧格式**"
                f"（v1 的裸 u32 边号，没有文件头）。本版本只认 `_DEL v2`（4 B 头 + 每条 "
                f"4 B <I>）；要接着用必须**从 raw 重建**。"
                + rebuild_placeholder_note())
        tail = (size - len(_DEL_HEADER)) % _DEL.size
        if tail:
            raise Corrupt(
                f"CORRUPT：边墓碑文件 {self._del_path.name} 的残尾 {tail} 字节凑不满一条 "
                f"{_DEL.size} 字节的记录（文件 {size} 字节 = 4 字节头 + 若干整条 + "
                f"{tail} 字节残尾）——加载方**不截尾**（截掉会吞掉最后一条墓碑 ⇒ 那条边复活）")
        for start in range(len(_DEL_HEADER), size, _DEL.size):
            (edge_id,) = _DEL.unpack(raw[start:start + _DEL.size])
            self._tombstones.add(edge_id)
        if self._tombstones:
            # **盘上那份 CSR 里带着死边**（封存时还没删；墓碑是之后 `delete_many` 写的）
            # ⇒ 必须把它标脏，否则 `_csr_for_read()` 会继续回答"这条边还活着"：
            # `edge_count` 是对的（它从 `.del` 数死边）、`verify()` 也不报（`graph_gaps`
            # 比的是"边段全部记录 vs CSR"，死边两边都有）⇒ 邻接静默把已删的边当活边。
            # `tombstone_edge()` 在同一会话里已经置过这个标志；这一句补的是**重开**
            # （新对象不会走 `tombstone_edge()`，墓碑只从盘上读回来）。
            self._csr_stale = True

    def _check_edge_tombstones(self) -> None:
        """越界边号 ⇒ `Corrupt`。**在 `_scan()` 之后调用**（顺序，不是前提）。

        `edge_count` 从**文件大小**算（`fstat // 17`），**不依赖 `_scan()`**——它在这个
        函数里随时可得。之所以仍放在 `_scan()` 之后：解析墓碑必须先于 `_scan()`
        （死边不进幂等表），范围校验是对解析结果的整体检查，跟着放在构造最后，
        让"段的结构先被扫过、再报墓碑越界"这个顺序固定下来。
        行段那边不同：它的行号空间来自 `len(self._offsets)`（扫出来的偏移表）——
        两族都是"加载方拒绝越界墓碑"，只是行号空间的知识点来源不同。

        **忽略越界的后果是静默的**：一条指向段外的墓碑要么无声无息（= 少一条墓碑，
        那条边复活），要么在段被重建后**按边号套到一条新边上**（那条新边从没被删过,
        却在写入的同一瞬间就是死的）。所以加载方只能拒绝（spec-1 §3.2 / §3.3 的
        "加载方报错、截断归 `_recover`"同一条纪律）。
        """
        count = self.edge_count
        for edge_id in sorted(self._tombstones):
            if not 0 <= edge_id < count:
                raise Corrupt(
                    f"CORRUPT：边墓碑文件 {self._del_path.name} 里的边号 {edge_id} 越过了"
                    f"段尾——这个段只有 {count} 条边记录（{self.path.name}）。"
                    f"越界边号不许忽略（忽略 = 那条墓碑静默失效，或者被套到另一条边上）")

    def _append_edge_tombstone(self, edge_id: int) -> None:
        """把一条墓碑**追加**到 `<名字>.del` 并 flush ✓。

        **头的判据是"文件大小 == 0"，不是"文件不存在"**：0 字节的 `.del` 是正常中间态
        （`_recover` 把长度截回 0 时），照"不存在才写头"写会在 0 字节文件上留下一条
        裸 4 B ⇒ 下次打开 `(4−4)%4=0`（长度**碰巧合法**）但头不对 ⇒ `UNSUPPORTED_FORMAT`。

        落盘时机与行段一致 ✓：装载路径不逐条 fsync ✓，由 `fsync()` 在**提交之前**兜底 ✓
        ⇒ 墓碑与数据在同一个持久化窗口里落地 ✓。
        """
        if self._del_fh is None:
            self._del_path.parent.mkdir(parents=True, exist_ok=True)
            self._del_fh = open(self._del_path, "ab", buffering=0)
        if os.fstat(self._del_fh.fileno()).st_size == 0:
            self._del_fh.write(_DEL_HEADER)
        self._del_fh.write(_DEL.pack(edge_id))

    # ------------------------------------------------------------ 元信息与生命周期

    @property
    def edge_count(self) -> int:
        """边段里的**记录数**（= 去重后的边数）。**从文件大小算**，不是内存里的计数。

        一个把边存两份的实现，查询结果**全对**、只有这个数会翻倍；而一个"从内存集合
        数出来"的实现在盘上真写了两份时**照样报对**。所以这个数只能来自文件。
        """
        self._require_open()
        return os.fstat(self._fh.fileno()).st_size // RECORD_BYTES

    def fsync(self) -> None:
        """把已写的边记录压到盘上（CSR 在写它们的时候各自 fsync 过）。"""
        self._require_open()
        self._fh.flush()
        os.fsync(self._fh.fileno())
        if self._del_fh is not None:
            self._del_fh.flush()
            os.fsync(self._del_fh.fileno())

    def close(self) -> None:
        """落盘后关闭句柄（幂等）。"""
        if self._closed:
            return
        try:
            self.fsync()
        finally:
            self._fh.close()
            if self._del_fh is not None:
                self._del_fh.close()
                self._del_fh = None
            self._closed = True

    def _require_open(self) -> None:
        if self._closed:
            raise ValueError("图段已关闭（要接着读写请重新打开）")

    def __len__(self) -> int:
        """边段里的记录数（与 `edge_count` 同一个读数）。"""
        return self.edge_count

    def __enter__(self) -> "GraphSegment":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
