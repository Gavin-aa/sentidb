"""变长行存储。

与向量段的三处不同，也就是这个模块全部的难点：
1. **行长不定** ⇒ 必须靠长度前缀切行，而长度前缀本身可能被截断
2. **正文可以有 38,087 字**（实测 max）⇒ 载荷上限不是"一页"，是"多大都能装"
3. **墓碑之后行号不变** ⇒ 删中间一行不能挪动后面任何一行

第二条容易被忽略：向量段一页一行（定长），照抄那个写法会让长正文写不下。

## 计划样例的三处就地改正（见 `G105`）

计划 Step 1 的样例**五条里有两条跑不起来**，原因都是同一件没写进计划的事实：
**"被截断"是在打开时（`_scan`）发现的，不是 `read()` 时**——计划把
`seg2 = RowSegment(p)` 写在 `pytest.raises` **块外**，于是那两条用例拿到的是
"constructor 抛出的异常"，`pytest.raises` 根本没机会看到它（用例报 error）。
另外计划第 5 条用的是三个不存在的接口（`add_segment(kind=…, rows=…)`、
`commit(seal=True)`、`directory.segments`，段名 `rel-0001` 也不是合法段名），
与 G103 记的是同一批。
"读取时"的那次校验并没有被删掉——它是**另一条**判据（打开之后文件被外部截断），
见 `test_reading_after_an_external_truncation_refuses_the_short_payload`。
"""
import os
import struct

import pytest

from sentidb.storage.row_segment import MAX_PAYLOAD, RowSegment
from sentidb.storage.segment_kind import Corrupt


# ---------------------------------------------------------------- 极值

def test_zero_one_and_a_huge_row_all_round_trip(tmp_path):
    """0 字节、1 字节、64KB、16MB —— **极值都要真的写一遍**。

    只测"正常长度"的话，长度前缀的边界永远测不到：u16 前缀（`<H`）在 64KB 处
    就切坏了，而 64KB 的正文在真实数据里只是 p95 附近的一条。
    """
    seg = RowSegment(tmp_path / "rel-0001.rows", create=True)
    payloads = [b"", b"x", b"y" * 64 * 1024, b"z" * MAX_PAYLOAD]
    rows = [seg.append(p) for p in payloads]
    assert rows == [0, 1, 2, 3], f"append 返回的行号不对：{rows}"
    for i, p in enumerate(payloads):
        got = seg.read(i)
        assert got is not None and len(got) == len(p), f"第 {i} 行长度不对：{len(got or b'')}"
        assert got == p, f"第 {i} 行读回来不一样"
    assert len(seg) == 4 and seg.live == 4
    seg.close()


def test_a_long_row_is_one_row_and_does_not_swallow_the_next_one(tmp_path):
    """**照抄向量段"一页一行"会在这里死掉**：64KB 的行后面那一行还是第 1 行。"""
    seg = RowSegment(tmp_path / "rel-0001.rows", create=True)
    seg.append(b"L" * (64 * 1024))
    seg.append(b"tail")
    assert len(seg) == 2, f"一条 64KB 的行被切成了 {len(seg)} 行"
    assert seg.read(1) == b"tail"
    assert seg.offset_of(1) == 4 + 64 * 1024, "第 1 行的偏移不是『前缀 + 上一行载荷』"
    seg.close()


def test_there_is_no_file_header_so_the_first_row_starts_at_zero(tmp_path):
    """**没有文件头**是格式的一部分：加了它,"行号 → 偏移"就多一层间接。

    这条判据是可逐字节算出来的：一行 `b"abc"` 的文件必须恰好 7 字节。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    seg.append(b"abc")
    seg.close()
    assert p.read_bytes() == b"\x03\x00\x00\x00abc"
    assert p.stat().st_size == 4 + 3


# ---------------------------------------------------------------- 截断

def test_a_truncated_tail_names_the_row_it_died_on(tmp_path):
    """少半个载荷 ⇒ 报中文错**并指出第几行**，不是读到半个 JSON。

    指出行号很关键：装载是批量跑的，一句"文件坏了"没法定位到哪条数据。
    这条**在打开时**就该挡住：一个被截断的文件被当成"合法的前 4 行"读进去，
    后面每一行的边界都是错的，而错位的行看起来像合法数据。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    for i in range(5):
        seg.append(f"row-{i}".encode())
    seg.close()
    raw = p.read_bytes()
    p.write_bytes(raw[:-3])                      # 把最后一行砍掉 3 字节
    with pytest.raises(ValueError, match="第 5 行（行号 4）") as caught:
        RowSegment(p)
    assert "截断" in str(caught.value), f"没说是截断：{caught.value}"


def test_a_prefix_that_points_past_the_end_is_refused_by_name(tmp_path):
    """**前缀说 100、载荷只有 6** ⇒ 拒绝打开，且指的是这一行的行号。

    这是"少半个载荷"的另一面，由另一种写法产生（截断 vs 写错前缀）。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    seg.append(b"abcdef")
    seg.close()
    raw = bytearray(p.read_bytes())
    raw[0:4] = (100).to_bytes(4, "little")       # 前缀改成 100，载荷还是 6
    p.write_bytes(bytes(raw))
    # **`Corrupt` 而不是裸 `ValueError`**：前缀与实际载荷不符是"盘上的字节坏了"，
    # 不是"调用方参数写错了"。CLI 靠这个类型分 4（报修）与 1（改参数）。
    with pytest.raises(Corrupt, match="长度前缀") as caught:
        RowSegment(p)
    assert "第 1 行（行号 0）" in str(caught.value), f"没指出行号：{caught.value}"


def test_a_prefix_wider_than_the_limit_is_refused_as_damage(tmp_path):
    """前缀超过上限 ⇒ 说的是"文件损坏"，不是"文件只有 8 字节"。

    上限存在的意义就是这句人话（以及 `append` 那条拒绝）：`u32` 的合法值能到
    40 亿，把它照字面当长度去读，错误信息会指向**错误的方向**（让人去查磁盘）。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    seg.append(b"abcdef")
    seg.close()
    raw = bytearray(p.read_bytes())
    raw[0:4] = (MAX_PAYLOAD + 1).to_bytes(4, "little")
    p.write_bytes(bytes(raw))
    with pytest.raises(Corrupt, match=f"超过上限 {MAX_PAYLOAD}"):
        RowSegment(p)


def test_a_file_too_short_to_hold_a_prefix_is_refused(tmp_path):
    """只剩 2 个字节连前缀都不完整 ⇒ 拒绝（不是把 0 当成 0 长度、静默返回空行）。"""
    p = tmp_path / "rel-0001.rows"
    p.write_bytes(b"\x01\x00")
    with pytest.raises(Corrupt, match="连长度前缀都不完整"):
        RowSegment(p)


def test_reading_after_an_external_truncation_refuses_the_short_payload(tmp_path):
    """**打开之后**文件被外部截断 ⇒ `read` 也必须挡住（第二条校验）。

    两条校验看的是两个时刻的两件事：`_scan` 挡"打开时文件就短了"，`read` 挡
    "打开之后短了"以及"前缀与实际载荷不符"。只留前一条的话，这里会返回一段
    短载荷，调用方 `json.loads` 解出一半的字段——**语法正确、数值全错**。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    seg.append(b"aaaa")
    seg.append(b"bbbb")
    reader = RowSegment(p)                        # 打开时是完整的（4 行边界都过）
    assert reader.read(1) == b"bbbb"
    os.truncate(p, 12)                            # 砍掉第 1 行的载荷（前缀还在）
    # 同一条口径：打开之后被截断也是 `Corrupt`（读口与 `_scan` 必须同码）。
    with pytest.raises(Corrupt, match="第 2 行（行号 1）") as caught:
        reader.read(1)
    assert "只读到 0 字节" in str(caught.value), f"没说清读到了多少：{caught.value}"
    seg.close()
    reader.close()


# ---------------------------------------------------------------- 墓碑

def test_a_tombstone_does_not_move_any_other_row(tmp_path):
    """删掉中间一行，**其余行的行号与偏移一个都不动**。

    行号即 `row_id`，而 `row_id` 是索引指向的位置。挪动它 = 所有索引全部失效，
    而且是静默失效（索引还在，只是指错了）。
    """
    seg = RowSegment(tmp_path / "rel-0001.rows", create=True)
    for i in range(6):
        seg.append(f"row-{i}".encode())
    before = [seg.offset_of(i) for i in range(6)]
    seg.tombstone(2)
    assert seg.read(2) is None, "删掉的行必须读成 None（不是 b''，也不是后一行的内容）"
    assert seg.is_tombstoned(2) and not seg.is_tombstoned(1)
    for i in (0, 1, 3, 4, 5):
        assert seg.read(i) == f"row-{i}".encode(), f"删了第 2 行之后第 {i} 行变了"
    assert [seg.offset_of(i) for i in range(6)] == before, "有行的偏移被挪动了"
    assert len(seg) == 6, "墓碑改变了行号空间——后面的行号全错位了"
    assert seg.live == 5
    seg.tombstone(2)                              # 幂等：同一次删除执行两遍不算两次
    assert seg.live == 5
    assert seg.append(b"row-6") == 6, "墓碑之后新行必须接在末尾，不能填进空位"
    seg.close()


def test_a_tombstone_survives_reopening(tmp_path):
    """**墓碑跨重开活着**（2026-10-02：`<段名>.del` 接上了）。

    这条用例原来是 `…_does_not_survive_reopening_yet`，钉的是"墓碑只在进程内有效"这条
    **边界**，并写着"等 `.del` 接上时这条要**主动改红**" ✓ —— `.del` 接上之后它按设计红了 ✓，
    于是改成钉**保证**：重开之后那一行**不回来**。

    为什么这件事要紧：墓碑不落盘 ⇒ "同一个身份写第二遍"下掉的旧行在重开之后**复活** ✗，
    同一身份留下两行活行（而"行号即 row_id"这条约定不允许靠挪行来删 ⇒ 只能把墓碑落盘）。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    seg.append(b"row-0")
    seg.append(b"row-1")
    seg.tombstone(0)
    assert seg.read(0) is None
    seg.close()

    assert (tmp_path / "rel-0001.rows.del").is_file(), "墓碑该落盘到 `<段名>.del`"

    again = RowSegment(p)
    assert again.read(0) is None, "墓碑没跨重开活下来——旧行会复活，那正是 A1"
    assert again.is_tombstoned(0)
    assert again.read(1) == b"row-1", "只删了第 0 行，第 1 行不该受影响"
    assert again.live == 1
    again.close()


# ---------------------------------------------------------------- 行号校验

def test_a_row_id_that_is_not_a_plain_integer_is_told_apart(tmp_path):
    """行号的类型与范围校验（仓库规矩第 2 条：`None` 先于类型校验）。

    `True` 单独挡：`isinstance(True, int)` 为真，`tombstone(True)` 会静默删掉第 1 行
    ——一条**谁也没指定**的删除。`None` 也不能落进类型分支：真正该说的是"没有行号
    这回事"，而不是"必须是整数"。
    """
    seg = RowSegment(tmp_path / "rel-0001.rows", create=True)
    for i in range(3):
        seg.append(f"row-{i}".encode())
    with pytest.raises(ValueError, match="不能是 None"):
        seg.read(None)
    with pytest.raises(ValueError, match="不能是 None"):
        seg.tombstone(None)
    for bad in (True, False, 1.0, "1", b"1", [1]):
        with pytest.raises(ValueError, match="必须是整数"):
            seg.read(bad)
        with pytest.raises(ValueError, match="必须是整数"):
            seg.tombstone(bad)
    for bad in (-1, 3):
        with pytest.raises(IndexError, match="越界"):
            seg.read(bad)
        with pytest.raises(IndexError, match="越界"):
            seg.tombstone(bad)
    assert seg.live == 3, "被拒的墓碑调用动了状态"
    seg.close()


# ---------------------------------------------------------------- 写入校验

def test_a_payload_it_cannot_write_leaves_no_partial_row(tmp_path):
    """**先校验再写盘**：写了一半前缀才发现载荷不是字节，盘上就多出一条半截行。

    半截行是最难查的一类损坏：它让**后面每一行**的边界都错位，而错位的行看起来
    像合法数据。所以这条判据不是"报错了"，是"**文件一个字节都没变**"。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    assert seg.append(b"row-0") == 0
    size = p.stat().st_size
    for bad in (None, "文本", 5, [1, 2]):
        with pytest.raises(ValueError):
            seg.append(bad)
    assert p.stat().st_size == size, f"被拒的 append 在盘上留下了 {p.stat().st_size - size} 字节"
    assert len(seg) == 1
    assert seg.append(b"row-1") == 1, "一次失败的追加之后，行号必须还接着走"
    assert seg.read(1) == b"row-1"
    assert p.read_bytes() == b"\x05\x00\x00\x00row-0\x05\x00\x00\x00row-1"
    seg.close()


def test_a_payload_over_the_limit_is_refused_not_truncated(tmp_path):
    """超限的载荷**拒绝**，绝不截断——被悄悄砍短的正文比写入失败难查得多。"""
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    with pytest.raises(ValueError, match="超过上限"):
        seg.append(b"x" * (MAX_PAYLOAD + 1))
    assert p.stat().st_size == 0 and len(seg) == 0
    assert seg.append(b"ok") == 0
    seg.close()


def test_create_refuses_to_wipe_a_non_empty_segment(tmp_path):
    """`create=True` 撞上一个非空的段文件 ⇒ 拒绝，**不静默清空**。

    "重新建库"与"把已经提交过的行删掉"是两件事，后者必须由调用方明说（先删文件）。
    """
    p = tmp_path / "rel-0001.rows"
    with RowSegment(p, create=True) as seg:
        seg.append(b"row-0")
    with pytest.raises(ValueError, match="非空"):
        RowSegment(p, create=True)
    assert RowSegment(p).read(0) == b"row-0", "被拒的 create 还是把数据弄没了"


def test_a_missing_file_is_not_silently_a_new_empty_segment(tmp_path):
    """不给 `create` 就不给建：拼错路径时静默建一个空段，比报错危险得多。

    空段读出来是 0 行——它看起来像一个"还没有数据的正常段"，于是"数据不见了"
    会被解释成"还没写"，而盘上其实躺在另一个名字下（或者从来没写成）。
    """
    with pytest.raises(FileNotFoundError, match="行段文件不存在"):
        RowSegment(tmp_path / "rel-0009.rows")
    assert not (tmp_path / "rel-0009.rows").exists()


# ---------------------------------------------------------------- 重开与生命周期

def test_reopening_rebuilds_the_offset_table_from_the_bytes(tmp_path):
    """**内存索引不是事实来源**：关掉再打开，行号、偏移、载荷逐条一致。"""
    p = tmp_path / "rel-0001.rows"
    with RowSegment(p, create=True) as seg:
        payloads = [b"short", b"", b"m" * 5000]
        for payload in payloads:
            seg.append(payload)
    again = RowSegment(p)
    assert len(again) == 3
    assert [again.read(i) for i in range(3)] == payloads
    assert again.offset_of(2) == (4 + 5) + 4, "偏移不是顺序切出来的"
    again.close()


def test_the_segment_is_a_context_manager_and_close_is_idempotent(tmp_path):
    p = tmp_path / "rel-0001.rows"
    with RowSegment(p, create=True) as seg:
        seg.append(b"row-0")
        seg.fsync()
        seg.close()
        seg.close()                               # 幂等
        with pytest.raises(ValueError, match="已关闭"):
            seg.fsync()
    assert RowSegment(p).read(0) == b"row-0"

# ---------------------------------------------------------------- `_DEL v2`（4 B 头 + 12 B 记录）

_SDB_ROWS = b"SDB\x02"


def make_segment(tmp_path, name="rel-0001"):
    """本文件既有写法：路径自己拼、`create=True` 建段。"""
    path = tmp_path / f"{name}.rows"
    return path, RowSegment(path, create=True)


def test_the_row_tombstone_file_starts_with_a_four_byte_header(tmp_path):
    """spec-1 §3.2 契约表：行墓碑 = **4 字节头 `b"SDB\\x02"`** + 每条 12 字节 `<IQ`。

    没有头的话，3 条旧格式（4 B 一条 = 12 B）按 `<IQ` 解**恰好是一条"合法"记录**
    （前 4 B 当行号、后 4 B 当 seq），既不越界也不报错 —— spec-1 §3.3 的全部理由。

    `death_seq` 的**值**不在这里断言：`<IQ` 解出来恒是 u64，"是 int 且 ≥0"是**恒真**
    断言（零判别力）。那一格的值由
    `test_a_deleted_row_tombstone_records_the_committing_seq`（`tests/test_delete_many.py`）
    守——它断的是"等于杀死这一行的那笔 `head`"。
    """
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.tombstone(0)
    seg.close()

    del_path = path.parent / (path.name + ".del")
    raw = del_path.read_bytes()
    assert raw[:4] == _SDB_ROWS
    assert len(raw) == 4 + 12
    row, _death_seq = struct.unpack("<IQ", raw[4:])
    assert row == 0


def test_a_tombstone_file_with_a_foreign_header_is_refused_by_name(tmp_path):
    """spec-1 §3.2：前 4 B ≠ `b"SDB\\x02"` ⇒ `UNSUPPORTED_FORMAT` **+ 重建命令**。"""
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.tombstone(0)
    seg.close()

    del_path = path.parent / (path.name + ".del")
    raw = del_path.read_bytes()
    del_path.write_bytes(b"\x00\x01\x02\x03" + raw[4:])     # 同长度、头不对

    with pytest.raises(ValueError) as caught:
        RowSegment(path)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text
    assert del_path.name in text, "报错必须点名文件"
    assert "重建" in text
    # **重建命令的占位符只允许"新的空目录"**（T-a 的 `_rebuild_hint` 口径）：
    # `--keep` 指向已存在的目录会先整棵删除 ⇒ 出现"把库目录填进去"的形状就是整库被删。
    assert "<新的空目录>" in text, text
    assert "<库目录>" not in text, text


def test_a_tombstone_tail_that_is_not_a_whole_record_is_refused_not_truncated(tmp_path):
    """spec-1 §3.2 的"两件不同的事"：**加载**遇到非整条 ⇒ `CORRUPT`（**不**截尾）。

    截尾是 `_recover` 在"回滚"那一侧的职责，不是加载方的。
    v1 的 lenient（截掉尾巴继续）在这一条上必须红。
    """
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.tombstone(0)
    seg.close()

    del_path = path.parent / (path.name + ".del")
    raw = del_path.read_bytes()
    del_path.write_bytes(raw + b"\x07\x08\x09")             # 3 B 残尾

    with pytest.raises(ValueError) as caught:
        RowSegment(path)
    text = str(caught.value)
    assert "CORRUPT" in text
    assert del_path.name in text and "3" in text, "必须报文件名 + 残尾字节数"


def test_a_tombstone_row_beyond_the_segment_is_refused_not_ignored(tmp_path):
    """越界行号**不许忽略**（v1 的 lenient 是"直接忽略"）。"""
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.tombstone(0)
    seg.close()

    del_path = path.parent / (path.name + ".del")
    raw = del_path.read_bytes()
    del_path.write_bytes(raw + struct.pack("<IQ", 99, 0))   # 这个段里没有第 99 行
    with pytest.raises(ValueError) as caught:
        RowSegment(path)
    assert "CORRUPT" in str(caught.value)


def test_restoring_tombstones_only_touches_memory_and_never_the_disk(tmp_path):
    """`RowSegment._restore_tombstones` 是**私有**的：只补内存台账，一个字节都不写盘。

    重放的源头是**盘上已提交的** `.del`（段打开时已读回来）。这条路径若改成计划原设想
    的"调 `tombstone()` 把墓碑写回盘上"，就会用默认 `death_seq=0` 追加一条记录 ⇒
    **静默改坐标**。判据是"盘上连 `.del` 都没被创建"——写路径会当场建这个文件，
    读路径不会。
    """
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.append(b"row-1")
    del_path = path.parent / (path.name + ".del")

    seg._restore_tombstones({0: 1})
    assert seg.read(0) is None, "重放之后内存里那一行是死的"
    assert seg.read(1) == b"row-1", "只重放了第 0 行"
    assert seg.death_seq_of(0) == 1, "重放不许把 death_seq 丢掉（丢成 0 就是静默改坐标）"
    assert seg.death_seq_of(1) is None, "活行没有 death_seq（`None`，不是 `0`）"
    assert not del_path.exists(), "重放写了盘：`.del` 被创建了"

    seg.close()
    assert not del_path.exists(), "close() 也不许把内存里的墓碑写下去"


def test_restoring_tombstones_refuses_bare_row_ids(tmp_path):
    """重放收的是 `{行号: death_seq}` 映射；给一串行号 ⇒ 当场报错（**缺 seq 不许默认 0**）。

    这条守的是 `_restore_tombstones` 的**参数形状**：若它照 `set[int]` 的旧形状写，
    重放出来的每一行都成了"死在 0"⇒ `row_dead_seq()` 从此返回 0，静默归零、无判据。
    """
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")

    with pytest.raises(ValueError) as caught:
        seg._restore_tombstones({0})
    assert "映射" in str(caught.value), caught.value
    assert seg.read(0) == b"row-0", "形状不对时一个字节都不许动（校验先于改内存）"

    with pytest.raises(ValueError) as caught:
        seg._restore_tombstones({0: None})
    assert "death_seq" in str(caught.value), caught.value
    assert seg.read(0) == b"row-0", "序号不对时同样不许改内存"

    seg._restore_tombstones({0: 7})
    assert seg.death_seq_of(0) == 7
    seg.close()


def test_restoring_tombstones_validates_the_whole_batch_before_touching_memory(tmp_path):
    """**整批校验先于改内存**：第一项合法、第二项非法 ⇒ `ValueError` 且第一项**没被半写**。

    只喂单项坏输入（`{0}` / `{0: None}`）看不出"先全量校验"与"边校验边改"的差别——
    两种实现在单项上逐字相同。两个元素的坏批次才测得出来：逐条写内存的实现会先把行 0
    写成 `death_seq=7`、再在第 1 项炸掉，留下一个**半改**的台账（`death_seq_of(0) == 7`）。
    "要么全不动、要么全动"。
    """
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.append(b"row-1")

    with pytest.raises(ValueError) as caught:
        seg._restore_tombstones({0: 7, 1: None})
    assert "death_seq" in str(caught.value), caught.value
    assert seg.death_seq_of(0) is None, "整批校验必须先于改内存：行 0 不许被半写进去"
    assert seg.death_seq_of(1) is None
    seg.close()
