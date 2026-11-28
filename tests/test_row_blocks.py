"""块级压缩行段（`SDBRB1`）的判据。

这些用例只钉**压缩段**：旧格式（无文件头）的 24 条判据在 `test_row_segment.py` 里
一条都没动，这边另外钉"分派只按魔数、旧段零影响"。

覆盖面（缺一条就等于没实现）：

* round-trip：1 行 / 恰好 8 KB 一行 / 单行超 8 KB / 几百行跨多块；
* `iter_payloads()` 与 `read_raw()` **逐行**相同；`preload()` 之后仍相同；
* `append` 之后**立刻**能读（不 fsync、不 close——缓冲由读口刷出）；
* `truncate`：块中间 / 块边界 / 0 / 连同墓碑；
* **五种残尾各报 `Corrupt`**：块头短、压缩字节短、行数与块内不符、魔数半截、
  压缩流坏了；
* 开库**不解压**（monkeypatch 掉 `zlib.decompress` 也能打开）。

## 为什么残尾里"行数与块内不符"的报错点不在开库

格式的设计前提就是"开库只读块头"（`docs/20` §6：真库 2400 块，解压一遍 60 ms，
`open` 会翻倍）。块头说 N 行、块里其实 M 行，**必须解压才知道** ⇒ 它推迟到第一次
读这一块时报，消息同样带块号。这一条边界写进了
`RowSegment._scan_blocks` 与 `row_blocks.split_rows` 的 docstring。
"""
import struct

import pytest

from sentidb.storage import row_blocks
from sentidb.storage.row_segment import MAX_PAYLOAD, RowSegment
from sentidb.storage.segment_kind import Corrupt


def _blocked(tmp_path, name="blk.rows"):
    """建一个空的压缩段，返回 `(路径, 段)`。"""
    path = tmp_path / name
    return path, RowSegment(path, create=True, blocked=True)


def _headers(data):
    """按块头走一遍：`[(块起始偏移, 原始长度, 压缩长度, 行数)]`。

    刻意**独立于实现**（直接用 struct 走字节），这样它同时是"文件里真的长这样"的
    旁证，而不是把 `row_blocks.BlockTable` 的读数再抄一遍。
    """
    out = []
    pos = len(row_blocks.MAGIC)
    while pos < len(data):
        raw_len, comp_len, count = struct.unpack_from("<III", data, pos)
        out.append((pos, raw_len, comp_len, count))
        pos += row_blocks.HEADER.size + comp_len
    return out


def _payloads(seg):
    return [payload for _row_id, payload in seg.iter_payloads()]


# ---------------------------------------------------------------- round-trip

def test_a_new_segment_is_only_the_magic_and_one_row_round_trips(tmp_path):
    """新段 = 7 字节魔数；一行写下去、读回来、重开还在。"""
    path, seg = _blocked(tmp_path)
    assert path.read_bytes() == row_blocks.MAGIC, "新建的压缩段应该只有魔数"
    assert seg.append(b"only") == 0
    assert seg.read(0) == b"only"
    assert seg.read_raw(0) == b"only"
    assert len(seg) == 1
    assert path.read_bytes().startswith(row_blocks.MAGIC)
    seg.close()
    again = RowSegment(path)                    # 不给 blocked：按魔数自动分派
    assert len(again) == 1 and again.read(0) == b"only"
    again.close()


def test_a_payload_of_exactly_one_block_round_trips(tmp_path):
    """一条载荷恰好 8 K：它独占一块（块内原始长度 = 4 字节前缀 + 8192）。"""
    path, seg = _blocked(tmp_path)
    payload = b"x" * row_blocks.BLOCK_SIZE
    assert seg.append(payload) == 0
    assert seg.read_raw(0) == payload
    assert len(seg) == 1
    headers = _headers(path.read_bytes())
    assert len(headers) == 1 and headers[0][3] == 1, f"块头不对：{headers}"
    assert headers[0][1] == 4 + row_blocks.BLOCK_SIZE
    seg.close()
    again = RowSegment(path)
    assert again.read(0) == payload
    again.close()


def test_a_row_larger_than_a_block_is_one_row_in_its_own_block(tmp_path):
    """单行超过 8 K ⇒ **不拆行**，这一块只放它（真库 `answer` 有 9 KB 的行）。"""
    path, seg = _blocked(tmp_path)
    small = [b"s0", b"s1", b"s2"]
    big = b"Z" * 9000
    for i, payload in enumerate(small):
        assert seg.append(payload) == i
    assert seg.append(big) == 3
    assert seg.append(b"after") == 4
    assert len(seg) == 5
    assert seg.read_raw(3) == big, "9 KB 的行被拆开了（长度或内容不对）"
    assert seg.read_raw(4) == b"after"
    headers = _headers(path.read_bytes())
    assert [h[3] for h in headers] == [3, 1, 1], f"块内行数不对：{[h[3] for h in headers]}"
    assert seg.offset_of(3) != seg.offset_of(2), "超 8 K 的行应该另起一块"
    assert seg.offset_of(4) != seg.offset_of(3)
    seg.close()
    again = RowSegment(path)
    assert again.read_raw(3) == big and again.read_raw(4) == b"after"
    again.close()


def test_the_decompressed_block_is_exactly_the_old_row_stream(tmp_path):
    """块内解压出来必须**与旧格式逐字节相同**：`[u32 行长][载荷]` 重复。

    这是格式的核心约定（`row_blocks` 模块 docstring）：不引入第二套行编码，
    切行永远只有"长度前缀"这一种解释。
    """
    path, seg = _blocked(tmp_path)
    payloads = [b"", b"one", b"x" * 100]
    for payload in payloads:
        seg.append(payload)
    seg.fsync()
    raw = path.read_bytes()
    header = _headers(raw)[0]
    block = row_blocks.decode_block(
        raw[header[0]:header[0] + row_blocks.HEADER.size + header[2]], 0, path)
    old_stream = b"".join(struct.pack("<I", len(p)) + p for p in payloads)
    assert block == old_stream
    seg.close()


def test_iter_payloads_and_read_raw_agree_row_by_row(tmp_path):
    """`iter_payloads()` 与 `read_raw()` **逐行相同**，重开之后也一样。"""
    path, seg = _blocked(tmp_path)
    payloads = []
    for i in range(500):
        payload = f"row-{i}|".encode() + bytes([i % 256]) * (i % 37)
        payloads.append(payload)
        assert seg.append(payload) == i
    got = list(seg.iter_payloads())
    assert [row_id for row_id, _ in got] == list(range(500))
    assert [p for _, p in got] == payloads, "iter_payloads 与写入的载荷不一致"
    assert [seg.read_raw(i) for i in range(500)] == payloads
    assert [seg.read(i) for i in range(500)] == payloads
    assert len(seg) == 500
    # 块数 > 1（8 KB 一块，500 条还不到 8 KB 时也无所谓，这里只是核对表与文件一致）
    headers = _headers(path.read_bytes())
    assert sum(h[3] for h in headers) == 500
    assert len(headers) == len(seg._blocks)
    seg.close()
    again = RowSegment(path)
    assert [p for _, p in again.iter_payloads()] == payloads
    again.preload()
    assert [again.read_raw(i) for i in range(500)] == payloads
    again.close()


@pytest.mark.parametrize("port", ["read", "read_raw", "iter_payloads",
                                  "preload", "len", "offset_of"])
def test_every_read_port_flushes_the_pending_buffer(tmp_path, port):
    """**每一个读口**都要先把内存缓冲刷出去（缺一个，"刚写就能读"就破一个口子）。"""
    path, seg = _blocked(tmp_path, f"{port}.rows")
    payloads = [b"a" * 10, b"b" * 20]
    seg.append(payloads[0])
    seg.append(payloads[1])
    assert path.stat().st_size == len(row_blocks.MAGIC), "小行应该还在缓冲里"
    if port == "read":
        assert seg.read(1) == payloads[1]
    elif port == "read_raw":
        assert seg.read_raw(1) == payloads[1]
    elif port == "iter_payloads":
        assert [p for _, p in seg.iter_payloads()] == payloads
    elif port == "preload":
        seg.preload()
        assert seg.read_raw(1) == payloads[1]
    elif port == "len":
        assert len(seg) == 2
    elif port == "offset_of":
        assert seg.offset_of(0) == len(row_blocks.MAGIC)
    assert path.stat().st_size > len(row_blocks.MAGIC), f"{port} 没把缓冲刷出去"
    seg.close()


def test_append_is_readable_immediately_without_fsync_or_close(tmp_path):
    """刚 `append` 就能读：小行还在内存缓冲里，读口必须先把它刷出去。

    同时钉住"缓冲真的存在"：三条小行之后盘上还只有魔数（没有每行一次 I/O）。
    """
    path, seg = _blocked(tmp_path)
    payloads = [b"a" * 10, b"b" * 20, b"c" * 30]
    for i, payload in enumerate(payloads):
        assert seg.append(payload) == i
    assert path.stat().st_size == len(row_blocks.MAGIC), \
        "小行应该还在缓冲里（不然每行一次 I/O）"
    assert len(seg) == 3, "len() 必须先把缓冲刷出去"
    assert seg.read(0) == payloads[0]
    assert seg.read_raw(2) == payloads[2]
    assert seg.offset_of(1) == len(row_blocks.MAGIC)  # 这一行在文件的块起点之后
    assert _payloads(seg) == payloads, "iter_payloads 没看到缓冲里的行"
    seg.close()


def test_offset_of_returns_the_start_of_the_block_holding_the_row(tmp_path):
    """压缩段的 `offset_of` 是**近似**：同一块里的每一行返回同一个块起始偏移。"""
    path, seg = _blocked(tmp_path)
    payloads = [bytes([i]) * 5000 for i in range(6)]   # 2 行一块（4 + 5000）× 2 > 8 K
    for i, payload in enumerate(payloads):
        seg.append(payload)
    headers = _headers(path.read_bytes())
    expected = []
    for start, _raw_len, _comp_len, count in headers:
        expected.extend([start] * count)
    assert [seg.offset_of(i) for i in range(6)] == expected
    assert len({seg.offset_of(i) for i in range(6)}) == len(headers), \
        "应该每块一个偏移（近似），不是每行一个"
    assert seg.offset_of(0) == len(row_blocks.MAGIC)
    seg.close()


# ---------------------------------------------------------------- 墓碑

def test_tombstones_still_hide_rows_and_read_raw_bypasses_them(tmp_path):
    """压缩段的墓碑语义与旧段一致：`read` 看墓碑、`read_raw` 不看。"""
    path, seg = _blocked(tmp_path)
    payloads = [f"r{i}".encode() for i in range(20)]
    for payload in payloads:
        seg.append(payload)
    seg.tombstone(3, death_seq=7)
    assert seg.read(3) is None
    assert seg.read_raw(3) == payloads[3], "read_raw 必须绕过墓碑"
    assert seg.death_seq_of(3) == 7 and seg.death_seq_of(4) is None
    assert seg.live == 19
    seg.close()
    again = RowSegment(path)
    assert again.read(3) is None
    assert again.read_raw(3) == payloads[3]
    again.close()


# ---------------------------------------------------------------- truncate

def test_truncate_in_the_middle_of_a_block_repacks_that_block(tmp_path):
    """截在块中间：解压那一块、留前 k 行、重压、截尾；重开逐行相同。"""
    path, seg = _blocked(tmp_path)
    payloads = [b"p%03d" % i + b"-" * 100 for i in range(200)]
    for payload in payloads:
        seg.append(payload)
    seg.fsync()                               # 把最后不满一块的缓冲也写下去
    headers = _headers(path.read_bytes())
    assert len(headers) >= 3, f"样本应该跨 3 块以上：{headers}"
    keep = headers[1][3] + 3              # 第 2 块里留 3 行
    before = path.stat().st_size
    seg.truncate(keep)
    assert len(seg) == keep
    assert _payloads(seg) == payloads[:keep]
    after = _headers(path.read_bytes())
    assert len(after) == 2 and after[1][3] == 3, f"重压之后块头不对：{after}"
    assert path.stat().st_size < before, "重压末块之后文件应该变短（旧块尾必须截掉）"
    seg.close()
    again = RowSegment(path)
    assert len(again) == keep
    assert [p for _, p in again.iter_payloads()] == payloads[:keep]
    again.close()


def test_truncate_on_a_block_boundary_drops_whole_blocks(tmp_path):
    """截在块边界：文件直接截到那一块的起始偏移，一块都不用解压。"""
    path, seg = _blocked(tmp_path)
    payloads = [b"q" * 1000 for _ in range(40)]
    for payload in payloads:
        seg.append(payload)
    headers = _headers(path.read_bytes())
    keep = headers[0][3]
    seg.truncate(keep)
    assert len(seg) == keep
    assert path.stat().st_size == headers[1][0], "应该正好截到第 2 块的起点"
    assert _headers(path.read_bytes()) == [headers[0]]
    seg.close()
    again = RowSegment(path)
    assert [p for _, p in again.iter_payloads()] == payloads[:keep]
    again.close()


def test_truncate_to_zero_leaves_only_the_magic(tmp_path):
    """`truncate(0)` ⇒ 文件只剩 7 字节魔数（0 字节会被当成旧格式的空段）。"""
    path, seg = _blocked(tmp_path)
    for i in range(100):
        seg.append(b"z" * 200)
    seg.truncate(0)
    assert path.read_bytes() == row_blocks.MAGIC
    assert len(seg) == 0 and list(seg.iter_payloads()) == []
    assert seg.append(b"again") == 0
    assert seg.read(0) == b"again"
    seg.close()
    again = RowSegment(path)
    assert len(again) == 1 and again.read(0) == b"again"
    again.close()


def test_truncate_removes_tombstones_of_rows_it_cut(tmp_path):
    """被截掉的行号上的墓碑必须一起消失，否则重开时 `_scan` 会拒绝打开。"""
    path, seg = _blocked(tmp_path)
    for i in range(100):
        seg.append(b"t" * 100)
    seg.tombstone(99, death_seq=3)
    seg.truncate(10)
    assert len(seg) == 10 and seg.live == 10
    assert seg.death_seq_of(9) is None
    seg.close()
    again = RowSegment(path)                  # 墓碑没清的话这里会 Corrupt
    assert len(again) == 10 and again.live == 10
    again.close()


def test_truncate_rejects_bad_counts(tmp_path):
    """`truncate` 的入参与行号同一套口径（`bool` 不是行数，越界报 `IndexError`）。"""
    _path, seg = _blocked(tmp_path)
    seg.append(b"x")
    with pytest.raises(ValueError):
        seg.truncate(True)
    with pytest.raises(IndexError):
        seg.truncate(2)
    with pytest.raises(IndexError):
        seg.truncate(-1)
    seg.close()


def test_truncate_on_an_old_format_segment_cuts_at_the_exact_offset(tmp_path):
    """旧格式的截断是精确偏移（没有块可重压）；截到 0 ⇒ 0 字节（旧格式没有文件头）。"""
    path = tmp_path / "old-cut.rows"
    seg = RowSegment(path, create=True)
    seg.append(b"aaa")
    seg.append(b"bb")
    seg.append(b"c")
    seg.truncate(2)
    assert len(seg) == 2 and seg.read(1) == b"bb"
    assert path.read_bytes() == (struct.pack("<I", 3) + b"aaa"
                                 + struct.pack("<I", 2) + b"bb")
    seg.close()
    again = RowSegment(path)
    assert len(again) == 2 and again.offset_of(1) == 7
    again.truncate(0)
    assert path.read_bytes() == b""
    assert len(again) == 0
    again.close()


# ---------------------------------------------------------------- 残尾

def _valid_two_block_bytes(tmp_path):
    """造一个**两块的合法压缩段**，返回字节（残尾用例都在它上面改一处）。"""
    path, seg = _blocked(tmp_path, "ok.rows")
    for i in range(120):
        seg.append(b"v%03d" % i + b"-" * 100)
    seg.close()
    data = path.read_bytes()
    headers = _headers(data)
    assert len(headers) == 2, f"样本应该正好两块：{headers}"
    return data, headers


def test_a_short_block_header_is_refused_at_open(tmp_path):
    """残尾 ①：末块块头不完整 ⇒ 开库就报"块 X 被截断"。"""
    data, _headers_ = _valid_two_block_bytes(tmp_path)
    path = tmp_path / "cut-header.rows"
    path.write_bytes(data + b"\x01\x02\x03\x04\x05\x06")
    with pytest.raises(Corrupt) as excinfo:
        RowSegment(path)
    assert "块 2" in str(excinfo.value) and "被截断" in str(excinfo.value), \
        str(excinfo.value)


def test_short_compressed_bytes_are_refused_at_open(tmp_path):
    """残尾 ②：块头说压缩到这里，文件却短几个字节 ⇒ 开库报"块 X 被截断"。"""
    data, headers = _valid_two_block_bytes(tmp_path)
    start, _raw_len, comp_len, _count = headers[1]
    path = tmp_path / "cut-comp.rows"
    path.write_bytes(data[:start + row_blocks.HEADER.size + comp_len - 3])
    with pytest.raises(Corrupt) as excinfo:
        RowSegment(path)
    assert "块 1" in str(excinfo.value) and "被截断" in str(excinfo.value), \
        str(excinfo.value)


def test_a_block_header_that_disagrees_with_its_content_is_refused_on_read(tmp_path):
    """残尾 ③：块头行数比块内实际行数多 1 ⇒ 开库（只读块头）能过，**读这一块**报错。

    这是唯一必须等到解压才能发现的残尾（见测试文件 docstring）。
    """
    data, headers = _valid_two_block_bytes(tmp_path)
    start, _raw_len, _comp_len, count = headers[0]
    patched = bytearray(data)
    struct.pack_into("<I", patched, start + 8, count + 1)   # 行数字段
    path = tmp_path / "count.rows"
    path.write_bytes(bytes(patched))
    seg = RowSegment(path)                    # 开库只读块头 ⇒ 这里不该报错
    assert len(seg) == headers[0][3] + headers[1][3] + 1
    with pytest.raises(Corrupt) as excinfo:
        seg.read_raw(0)
    assert "块 0" in str(excinfo.value) and "行数" in str(excinfo.value), \
        str(excinfo.value)
    with pytest.raises(Corrupt):
        list(seg.iter_payloads())
    seg.close()


def test_a_half_written_magic_is_refused(tmp_path):
    """残尾 ④：魔数只写了一半（崩溃在写文件头时）⇒ `Corrupt`。

    半截魔数不以完整魔数开头，所以走的是旧格式扫描：`SDBR` 当 u32 是 1.38e9，
    超过 `MAX_PAYLOAD` ⇒ 旧路照样报 `Corrupt`（不会静默读成一串错位的行）。
    """
    path = tmp_path / "half-magic.rows"
    path.write_bytes(row_blocks.MAGIC[:4])
    with pytest.raises(Corrupt):
        RowSegment(path)
    path.write_bytes(row_blocks.MAGIC[:6])
    with pytest.raises(Corrupt):
        RowSegment(path)


def test_a_broken_compressed_stream_is_refused_on_read(tmp_path):
    """残尾 ⑤：块头与长度都对，但 zlib 字节被改坏 ⇒ 解压时报 `Corrupt`。"""
    data, headers = _valid_two_block_bytes(tmp_path)
    start, _raw_len, comp_len, _count = headers[0]
    patched = bytearray(data)
    comp_at = start + row_blocks.HEADER.size
    patched[comp_at:comp_at + comp_len] = b"\x00" * comp_len
    path = tmp_path / "bad-zlib.rows"
    path.write_bytes(bytes(patched))
    seg = RowSegment(path)                    # 开库不解压 ⇒ 能打开
    with pytest.raises(Corrupt) as excinfo:
        seg.read_raw(0)
    assert "块 0" in str(excinfo.value) and "压缩流坏了" in str(excinfo.value), \
        str(excinfo.value)
    with pytest.raises(Corrupt):
        list(seg.iter_payloads())
    with pytest.raises(Corrupt):
        seg.preload()
    seg.close()


# ---------------------------------------------------------------- 开库成本 / 旧段

def test_opening_a_blocked_segment_does_not_decompress_any_block(tmp_path, monkeypatch):
    """**开库只读块头**：把 `zlib.decompress` 换成炸弹，开库照样成功。

    真库 2400 块、解压一遍约 60 ms，开库若解压，`open` 会直接翻倍——这条用例把
    "不许解压"从注释变成判据。
    """
    path, seg = _blocked(tmp_path)
    for i in range(300):
        seg.append(b"k" * 100)
    seg.close()

    def _boom(*args, **kwargs):
        raise AssertionError("开库时解压了块（只许读块头）")

    monkeypatch.setattr(row_blocks.zlib, "decompress", _boom)
    again = RowSegment(path)
    assert len(again) == 300
    with pytest.raises(AssertionError):       # 真正要读行时才解压
        again.read_raw(0)
    again.close()


def test_old_format_files_are_not_dispatched_to_blocks(tmp_path):
    """不以魔数开头的文件**一个字节都不变**：还是旧布局、`offset_of` 还是精确偏移。"""
    path = tmp_path / "old.rows"
    seg = RowSegment(path, create=True)
    seg.append(b"a")
    seg.append(b"bb")
    assert not path.read_bytes().startswith(row_blocks.MAGIC)
    assert path.read_bytes() == struct.pack("<I", 1) + b"a" + struct.pack("<I", 2) + b"bb"
    assert seg.offset_of(1) == 4 + 1, "旧格式的 offset_of 必须是精确偏移"
    assert seg.read(1) == b"bb"
    seg.close()
    again = RowSegment(path)
    assert again.offset_of(1) == 5 and again.read(0) == b"a"
    again.close()
    # 打开已存在的文件时 `blocked=True` 不起作用：格式只认魔数（见 `__init__`）。
    still_old = RowSegment(path, blocked=True)
    assert still_old.offset_of(1) == 5 and still_old.read(1) == b"bb"
    still_old.close()


def test_a_payload_over_the_limit_is_refused_in_both_formats(tmp_path):
    """`MAX_PAYLOAD` 的口径对压缩段同样成立，且**拒绝时不留半块**。"""
    path, seg = _blocked(tmp_path)
    seg.append(b"ok")
    before = path.stat().st_size
    with pytest.raises(ValueError):
        seg.append(b"x" * (MAX_PAYLOAD + 1))
    assert path.stat().st_size == before, "被拒的超限载荷不许在盘上留下任何字节"
    with pytest.raises(ValueError):
        seg.append("not bytes")
    assert len(seg) == 1 and seg.read(0) == b"ok"
    seg.close()
    again = RowSegment(path)
    assert len(again) == 1, "被拒的写入不许影响行号空间"
    again.close()
