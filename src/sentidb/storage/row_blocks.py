"""行段的块级压缩：`SDBRB1`（`docs/20` §6 的替代方案）。

## 为什么是"按块压"而不是"换行内编码"

`docs/20` §6 的实测已经否掉了 `PACKED1`：`json.loads` 是 C，逐 tag 的 Python 解析
打不过它；`answer` 的体积问题也不是键名，而是正文——要体积只能压缩。压缩必须按
**块**做：zlib 的字典需要上下文，逐行压（4 字节前缀 + 几十~几千字节载荷）的复用率
极低。实测（`docs/20` §6 的读数）8 KB 一块的压缩比是 0.422（4 KB 0.480、
64 KB 0.291），而解一块只要 25 µs ⇒ **块大小定 8 KB、zlib level 6**，不再动它。

## 格式

```
文件 = b"SDBRB1\\n" + 若干块
块   = [u32 原始长度][u32 压缩长度][u32 行数][zlib 压缩字节]
块内（解压后）= 与旧格式**逐字节相同**的行流：[u32 行长][载荷]…
```

**块内与旧格式逐字节相同是刻意的**：解压之后直接复用旧格式那套"长度前缀 + 边界
检查"，不引入第二套行编码，也不给"两种切行方式"留下分叉的机会。行号仍然是全局
0 基序号：块头的行数累加得到 `行号 → 块号`，块内第几行由解压后的长度前缀顺序走
一遍得到（`split_rows`）。

## 开库只读块头，不解压

块表（`BlockTable`）是"块起始偏移 + 块头三字段 + 累计行号"，**开库时一块都不解压**：
真库 2400 个块只有约 29 KB 块头。所以 `open` 的成本与旧格式同量级；代价落在随机读
——读一行要解它所在的那一块（8 KB 块 25 µs），这正是 `docs/20` §6 给块级压缩定的
条件："只对顺序扫得多、随机读得少的 kind 开"。

## 完整性：开库能查的，与必须等解压才能查的

`BlockTable.scan` 按块头顺序走一遍，**能查的全查**：

1. 块头 12 字节是否完整（末块残尾 ⇒ "块 X 被截断"）；
2. 压缩字节是否够（块头说这一块到哪结束，文件就得有那么长）；
3. 块头字段本身讲不讲得通：压缩长度 > 0、行数 ≥ 1、原始长度不超过合理上界、
   `行数 ≤ 原始长度 / 4`（一行至少 4 字节长度前缀）——后两条挡住"被改大的行数"
   把偏移表撑爆。

**查不了的是"块头说 N 行、块里其实只有 M 行（或还剩几个字节）"**：这必须解压才
知道，而开库不许解压（那正是这个格式的立身之本）。它推迟到**第一次读这一块**时由
`split_rows` 报 `Corrupt`，消息同样指向"块 X"（`row_segment._scan_blocks` 把这条
边界写进了 docstring）。`RowSegment.truncate` 重压末块时也走同一个解码器。

## 一个块至少 1 行；超过 8 KB 的行独占一块，不拆行

`encode_block` 拒绝空行列表。拆行在这里是**绝对的禁**：行号即地址，拆了行就没有
"第 N 行"这回事了。单行超过 8 KB 时由 `row_segment._append_blocked` 直接给它开一块
（`encode_block` 本身对行大小没有意见，只受 `MAX_PAYLOAD` 那条写在行段里的上限管）。
"""
from __future__ import annotations

import bisect
import struct
import zlib
from collections.abc import Callable, Sequence

from sentidb.storage.segment_kind import Corrupt

#: 压缩段指纹（7 字节）。旧格式（没有文件头，第一行就是 `[u32 长度][载荷]`）不可能
#: 以它开头：把 `SDBR` 当 u32 小端是 0x52424453 ≈ 1.38e9，远大于 `MAX_PAYLOAD`
#: （16 MB）⇒ 两种格式靠**文件内容**就分得开，不需要外部开关。
MAGIC = b"SDBRB1\n"

#: 块大小（**未压缩**字节数）。`docs/20` §6 的实测：4 K 比 0.480、8 K 比 0.422、
#: 64 K 比 0.291，但解一块 8 K 只要 25 µs、64 K 要 128 µs。8 K 是体积与随机读
#: 代价的折中，**不要随手改**：改它等于改所有已写文件的"块内行数"分布。
BLOCK_SIZE = 8192

#: zlib 压缩级别。6 是实测口径（`docs/20` §6 的 0.422）。
ZLIB_LEVEL = 6

#: 块头：原始长度（解压后字节数）/ 压缩长度（块头之后紧跟的 zlib 字节数）/ 行数。
HEADER = struct.Struct("<III")

#: 块内行流的长度前缀，**与旧格式同一个字节宽**（4 字节小端）。刻意不复用
#: `row_segment._LEN`：那是行段的私有小名，这里是块格式自己的契约。
ROW_LEN = struct.Struct("<I")

#: 块头"原始长度"的合理性上界。**不是格式承诺**，只是不让一个坏块头（或一个
#: 远大于真实数据的数）把偏移表撑爆：合法块最多是"8 KB + 一条 MAX_PAYLOAD 的行"。
MAX_BLOCK_RAW = 64 * 1024 * 1024


def encode_block(rows: Sequence[bytes]) -> bytes:
    """把若干行载荷编成一个块（块头 + zlib 字节）。**至少 1 行**。

    块内格式与旧行段逐字节相同：`[u32 行长][载荷]` 重复。调用方负责"块攒到
    ≥ 8 KB"或"这一行自己就超过 8 KB ⇒ 独占一块"，本函数只管编码。
    """
    if not rows:
        raise ValueError(
            "一个块至少要 1 行（空块没有行数可记，读回来也分不出它存在过）")
    parts: list[bytes] = []
    raw_len = 0
    for payload in rows:
        parts.append(ROW_LEN.pack(len(payload)))
        parts.append(bytes(payload))
        raw_len += ROW_LEN.size + len(payload)
    raw = b"".join(parts)
    comp = zlib.compress(raw, ZLIB_LEVEL)
    return HEADER.pack(raw_len, len(comp), len(rows)) + comp


def decode_block(blob: bytes, block: int, path) -> bytes:
    """解出第 `block` 块的**行流原始字节**（块头 + 压缩字节都在这段 `blob` 里）。

    三道校验在解压前后各有一份：块头/压缩字节长度（防"打开之后文件被外部截断"）、
    zlib 能否解开（防"压缩流坏了"）、解压结果长度与块头是否相符（防"块头与内容
    不符"）。调用方另外用 `split_rows` 校验行数——那时才知道"块头说的行数"对不对。
    """
    if len(blob) < HEADER.size:
        raise Corrupt(
            f"压缩行段的块 {block} 被截断了：块头要 {HEADER.size} 字节，只读到 "
            f"{len(blob)} 字节（{path}）")
    raw_len, comp_len, _count = HEADER.unpack_from(blob, 0)
    comp = blob[HEADER.size:HEADER.size + comp_len]
    if len(comp) != comp_len:
        raise Corrupt(
            f"压缩行段的块 {block} 被截断了：块头说压缩后 {comp_len} 字节，只读到 "
            f"{len(comp)} 字节（{path}）")
    try:
        raw = zlib.decompress(comp)
    except zlib.error as exc:
        raise Corrupt(
            f"压缩行段的块 {block} 的压缩流坏了，解不开：{exc}（{path}）") from exc
    if len(raw) != raw_len:
        raise Corrupt(
            f"压缩行段的块 {block} 解压出 {len(raw)} 字节，块头说的原始长度是 "
            f"{raw_len} 字节——块头与内容不符（{path}）")
    return raw


def split_rows(raw: bytes, count: int, block: int, path) -> list[bytes]:
    """把解压后的行流按长度前缀切成 `count` 行；**行数或残尾不符 ⇒ `Corrupt`**。

    这是"块头说 N 行"的**唯一**校验点：开库不解压，所以只有真正读这一块时才知道
    块里到底有几行。两种错法都指向同一个块号：
    * 行数不够（长度前缀取到块外 / 行越界）；
    * 行数够了但还有剩余字节（块头把行数写小了，或块内混进了别的字节）。
    """
    rows: list[bytes] = []
    pos = 0
    total = len(raw)
    for i in range(count):
        if pos + ROW_LEN.size > total:
            raise Corrupt(
                f"压缩行段的块 {block} 的行数与块内容不符：块头说有 {count} 行，"
                f"块内只切出 {i} 行——偏移 {pos} 处凑不满 {ROW_LEN.size} 字节长度前缀"
                f"（块内共 {total} 字节，{path}）")
        (ln,) = ROW_LEN.unpack_from(raw, pos)
        pos += ROW_LEN.size
        if pos + ln > total:
            raise Corrupt(
                f"压缩行段的块 {block} 的第 {i + 1} 行被截断了：长度前缀说要 {ln} 字节"
                f"载荷，这一行要到块内偏移 {pos + ln} 才结束，而块内只有 {total} 字节"
                f"（块头说有 {count} 行，{path}）")
        rows.append(bytes(raw[pos:pos + ln]))
        pos += ln
    if pos != total:
        raise Corrupt(
            f"压缩行段的块 {block} 的行数与块内容不符：块头说 {count} 行，按长度前缀"
            f"只走了 {pos} 字节，块内还剩 {total - pos} 字节——块头行数写小了，或者"
            f"块内混进了不属于行的字节（{path}）")
    return rows


class BlockTable:
    """块表：每块的**文件起始偏移** + 块头三字段 + 累计行号。

    开库只建它、不解压：`row_starts` 是"第 i 块的第 0 行在全局行号里的位置"，
    `row_id → (块号, 块内第几行)` 用一次二分（`locate`）拿到。

    **`starts` 是文件偏移，不是解压后偏移**：块的压缩长度与原始长度不同，解压后的
    位置没有意义（它只在一块之内存在）。
    """

    __slots__ = ("starts", "raw_lens", "comp_lens", "counts", "row_starts")

    def __init__(self) -> None:
        self.starts: list[int] = []
        self.raw_lens: list[int] = []
        self.comp_lens: list[int] = []
        self.counts: list[int] = []
        #: `row_starts[i]` = 第 i 块的起始全局行号；`row_starts[-1]` = 总行数。
        self.row_starts: list[int] = [0]

    def __len__(self) -> int:
        """块数。"""
        return len(self.starts)

    @property
    def row_count(self) -> int:
        """总行数（块头行数之和）。"""
        return self.row_starts[-1]

    def add(self, start: int, raw_len: int, comp_len: int, count: int) -> None:
        """登记一块（写入路径与扫描路径共用）。"""
        self.starts.append(start)
        self.raw_lens.append(raw_len)
        self.comp_lens.append(comp_len)
        self.counts.append(count)
        self.row_starts.append(self.row_starts[-1] + count)

    def add_block(self, start: int, blob: bytes) -> None:
        """登记一段刚编好的块（`encode_block` 的输出），块头字段从字节里读。"""
        raw_len, comp_len, count = HEADER.unpack_from(blob, 0)
        self.add(start, raw_len, comp_len, count)

    def take(self, n_blocks: int) -> "BlockTable":
        """前 `n_blocks` 块的**副本**（`truncate` 重写末块后重建块表用）。"""
        prefix = BlockTable()
        for i in range(n_blocks):
            prefix.add(self.starts[i], self.raw_lens[i], self.comp_lens[i],
                       self.counts[i])
        return prefix

    def locate(self, row_id: int) -> tuple[int, int]:
        """`(块号, 块内第几行)`；行号越界由调用方的 `_row_id_of` 先挡住。"""
        block = bisect.bisect_right(self.row_starts, row_id) - 1
        return block, row_id - self.row_starts[block]

    def offsets(self) -> list[int]:
        """行号 → 它所在块的**起始文件偏移**（旧格式的"精确偏移"在这里不存在）。

        同一块里的所有行返回同一个数——这是 `RowSegment.offset_of` 在压缩段上的
        **近似**语义（docstring 里写明了，不许拿它当精确偏移去读行）。
        """
        out: list[int] = []
        for start, count in zip(self.starts, self.counts):
            out.extend([start] * count)
        return out

    @classmethod
    def scan(cls, read_at: Callable[[int, int], bytes], size: int, path) -> "BlockTable":
        """**只读块头**建表：开库路径（不解压任何块）。

        `read_at(start, n)` 与 `RowSegment._read_at` 同一个契约：尽力读、可能短，
        本函数负责判短。`size` 是打开那一刻的文件大小。
        """
        table = cls()
        pos = len(MAGIC)
        block = 0
        while pos < size:
            head = read_at(pos, HEADER.size)
            if len(head) != HEADER.size:
                raise Corrupt(
                    f"压缩行段的块 {block} 被截断了：块头要从偏移 {pos} 起读 "
                    f"{HEADER.size} 字节，只读到 {len(head)} 字节——文件在块中间就"
                    f"结束了（文件 {size} 字节，{path}）")
            raw_len, comp_len, count = HEADER.unpack(head)
            if comp_len == 0:
                raise Corrupt(
                    f"压缩行段的块 {block} 的块头讲不通：压缩长度是 0（块头在偏移 "
                    f"{pos}，{path}）——零字节的块不可能是任何合法写入的产物")
            if count == 0:
                raise Corrupt(
                    f"压缩行段的块 {block} 的块头讲不通：行数是 0（块头在偏移 "
                    f"{pos}，{path}）——一个块至少 1 行，零行的块读回来分不出"
                    f"它存在过")
            if raw_len == 0:
                raise Corrupt(
                    f"压缩行段的块 {block} 的块头讲不通：原始长度是 0（块头在偏移 "
                    f"{pos}，{path}）——行数是 {count}、原始字节却是 0，切不出一行")
            if raw_len > MAX_BLOCK_RAW:
                raise Corrupt(
                    f"压缩行段的块 {block} 的块头讲不通：原始长度 {raw_len} 字节超过"
                    f"合理上界 {MAX_BLOCK_RAW}（块头在偏移 {pos}，{path}）")
            if count * ROW_LEN.size > raw_len:
                raise Corrupt(
                    f"压缩行段的块 {block} 的块头讲不通：说 {count} 行，而原始长度只有 "
                    f"{raw_len} 字节——一行至少要 {ROW_LEN.size} 字节长度前缀，行数"
                    f"对不上（块头在偏移 {pos}，{path}）")
            end = pos + HEADER.size + comp_len
            if end > size:
                raise Corrupt(
                    f"压缩行段的块 {block} 被截断了：块头说压缩后 {comp_len} 字节，"
                    f"从偏移 {pos + HEADER.size} 起要到 {end} 才结束，而文件只有 "
                    f"{size} 字节（行数累计到这一块是 {table.row_count + count} 行，"
                    f"文件尾在 {size}；{path}）")
            table.add(pos, raw_len, comp_len, count)
            pos = end
            block += 1
        return table
