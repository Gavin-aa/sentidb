"""`read_raw` 与引擎层 `read_at(seq)`。

判据来源：spec-1 §5 / §6.1 / §12-1 / §12-2；`DECISIONS` D-08（**只做引擎层**：
`AS OF` 的语法与 CLI 归 spec-3 / spec-4 的 plan，本文件一行都不碰）。

## 为什么每条判据都写死"红的样子"

这一线反复付代价换来的一句话：**没有具体杀手的判据等于没有判据**。所以每条用例的
docstring 里都点名"这个实现错成什么样，它会红"，而不是写一句"应该有覆盖"。

## 变异清单（进仓库，供下一次复审复核）

T-g 的变异是**手工做的**（改一行 → 跑该用例 → `git checkout --` → 核对 sha256），
没有留下脚本；所以把"哪个变异该被哪条用例杀"写在这里。标 `✅` 的是**实测**杀掉了的。
**本表共 24 行**（2026-10-28 第四轮复审后补齐并重新数过：原 20 行，拆开
`read_raw`/`read()` 墓碑那一行（+1），再加 `get_row` 逐行 born、`AS OF` 缓存失效、
`close()` 守卫三行）。

| 变异（方向写死） | 该被这条用例杀 |
|---|---|
| `read_raw` 返回 `_LEN.pack(ln) + blob` | `…payload_without_the_length_prefix` ✅ |
| **给 `read_raw` 加**墓碑判定（死行返回 `None`） | `…same_bytes_before_and_after_the_tombstone` ✅（只指这一向） |
| **从 `read()` 去掉**墓碑判定（死行照读） | `…bool_even_when_that_row_is_tombstoned` ✅（本文件唯一的杀手；`test_row_segment.py` 那条也杀，不在本文件） |
| `read()` 的墓碑判定挪到行号校验之前 | `…bool_even_when_that_row_is_tombstoned` ✅ |
| store 的 `read_raw` 改走 `_rows_of()`（create=True） | `…does_not_create_a_missing_segment…` ✅ |
| `_visible_at` 丢掉 `born <= seq` | `…as_of_zero_on_a_new_library_is_empty` ✅ |
| `dead > seq` 写成 `dead >= seq` | `…deleted_at_seq_two…`（s=2 会读到） ✅ |
| `read_at` 对 `s > head` 不报错 | `…out_of_range_is_an_error…` ✅ |
| `get_vector` 去掉可见性过滤 | `…vectors_use_the_same_visibility_rule…` ✅ |
| `_committed_rows_of` 的 `<` 写成 `<=` | `…in_flight_batch`（看见本批） ✅ |
| 边墓碑范围 `0 <= id < count` 写成 `<= count` | `…edge_tombstone_row_out_of_range…` ✅ |
| `create=True` 不清 `.del` | `…rebuilding_a_graph_segment_starts_from_a_clean…` ✅ |
| `_load_edge_tombstones()` 挪到 `_scan()` 之后 | `…adding_a_deleted_edge_back_after_reopening…` ✅ |
| `all_keys` 去重去掉 | `…lists_a_key_once_when_two_of_its_rows_are_visible` ✅ |
| `all_keys` 排序去掉 | `…sorted_by_kind_then_src_id` ✅ |
| 视图不缓存段（每个 kind 每次重开） | `…opens_each_row_segment_once…` ✅ |
| **`get_row` 逐行调 `row_born_seq()`**（O(N×R) 回归） | `…never_calls_the_per_row_born_lookup[5]` / `[50]` ✅ |
| `_forget_read_caches()` 不丢 `AS OF` 两份缓存 | `…view_created_after_a_commit_sees_the_new_rows` ✅ |
| `_row_segment_for_as_of()` 去掉 `close()` 守卫 | `…refuses_to_serve_after_close` ✅ |
| `_expand_version_intervals` 的上界校验删掉 | `…refuses_a_range_past_the_committed_rows[2]` ✅（`[10**9]` 是 DoS 复现、**不作判据**，理由见该用例 docstring） |
| `_expand_version_intervals` 的查重删掉 | `…refuses_two_overlapping_ranges` ✅ |
| `_vector_at_row` 的 dim 缺失改回 `ValueError` | `…refuses_a_missing_vector_dim_as_corrupt` ✅ |
| `all_keys` 不查 `src_id` 缺失 | `…visible_row_without_its_primary_key` ✅ |
| `all_keys` 跳过"没有版本区间覆盖"的行 | `…committed_row_without_any_version_range` ✅ |
"""
from __future__ import annotations

import json
import struct
import time

import pytest

import sentidb.multimodel as mm
from sentidb.identity import EntityKey
from sentidb.storage.graph_segment import GraphSegment
from sentidb.storage.row_segment import RowSegment
from sentidb.storage.segment_kind import Corrupt


def put_q(store, src_id, title, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec)


def set_committed_bytes(root, name: str, blob: bytes) -> None:
    """机关枪式夹具：把某个投影文件换成 `blob`，**并把提交点里的长度一起改大/改小**。

    与 `tests/test_row_temporality.py` 的手改夹具同一条纪律：不改 `lengths` 的话，
    `_recover` 会把多出来的字节当"未提交尾巴"截掉，夹具根本走不到要测的那条路。
    """
    (root / name).write_bytes(blob)
    cp = root / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    payload["lengths"][name] = len(blob)
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ================================================================ read_raw（spec-1 §5）

def test_read_raw_returns_the_payload_without_the_length_prefix(tmp_path):
    """**`read_raw` 的契约**：返回该行的 payload，**不含那 4 B `<I` 长度前缀**。

    红的样子（变异"返回 `_LEN.pack(len(blob)) + blob`"）：本条是**唯一**能杀它的判据
    ——spec-1 §5 的另一条判据（墓碑前后同一份字节）带不带前缀**都成立**，于是那条
    变异会全绿存活，而 T-i 的 `n_bytes == len(raw)` 会因此**静默多 4 字节**。
    """
    path = tmp_path / "rel-0001.rows"
    seg = RowSegment(path, create=True)
    try:
        assert seg.append(b"abc") == 0
        assert seg.read_raw(0) == b"abc", "返回值里多了或少了一个字节"
        assert seg.read_raw(0) != b"\x03\x00\x00\x00abc", "长度前缀不许出现在返回值里"
    finally:
        seg.close()


def test_read_raw_returns_the_same_bytes_before_and_after_the_tombstone(tmp_path):
    """**spec-1 §5 的唯一判据**：死行字节永在，`read_raw` 绕过墓碑直接读。

    红的样子：`read_raw` 走 `get_row` / `_row_at`（它们对墓碑行返回 `None` / `{}`）
    ⇒ 墓碑之后读到 `None` ⇒ `AS OF` 与 `HISTORY` 的机械前提不存在。

    第二条断言（`json` 里的 `title` 是 `v1`）钉的是"读到的是**那一行**"，不是
    "读到某一串非空字节"：把 `read_raw` 实现成"读这个 key 现在那一行"的实现
    第一条断言照样绿（字节非空、前后"相同"只在没有换版时成立），这条会红。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
        before = store.read_raw("question", 0)
        assert before, "活行必须读得到字节"
        assert b'"v1"' in before

        put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])       # 行 0 死
        assert store.get_row(EntityKey("question", 9001))["title"] == "v2"
        assert store.read_raw("question", 0) == before, "死行的字节必须一模一样"
        assert b'"v1"' in store.read_raw("question", 0), "读到的不是当初那一版"
    finally:
        store.close()


def test_read_raw_out_of_range_is_an_index_error(tmp_path):
    """越界 **`IndexError`**（不是 `None`、不是 `b""`、不是 `{}`）。

    红的样子：把越界做成"回绕"或"返回空"之后，`AS OF` 的调用方会把"行号算错"
    读成"那一版没有这一行"——一个静默的错答案。`read()` 的既有契约也是 `IndexError`，
    两个读口必须同一条。段级测 `1 / -1 / 99`；store 级三个都测（store 那一层多一次
    `_columns_of` 与转发，不能只靠段级那条）。
    """
    path = tmp_path / "rel-0001.rows"
    seg = RowSegment(path, create=True)
    try:
        seg.append(b"only-row")
        for bad in (1, -1, 99):
            with pytest.raises(IndexError, match="越界"):
                seg.read_raw(bad)
    finally:
        seg.close()

    store = mm.MultiModelStore(tmp_path / "mm", embedding=None)
    store.create()
    try:
        put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
        for bad in (1, -1, 99):
            with pytest.raises(IndexError, match="越界"):
                store.read_raw("question", bad)
    finally:
        store.close()


def test_read_rejects_a_bool_even_when_that_row_is_tombstoned(tmp_path):
    """行号校验**先于**墓碑判定：`True` 不许因为"第 1 行已墓碑"就静默返回 `None`。

    `hash(True) == hash(1)` ⇒ 先查墓碑的实现会把 `read(True)` 当成第 1 行；第 1 行
    活着时读得到数据（同样是错的），死了时返回 `None`——而 `None` 的语义是
    "这一行死了"，`True` 根本不是一个行号。本 Task 把 `read()` 改成委托
    `read_raw()` 时**特意**把 `_row_id_of()` 留在墓碑判定之前，这条钉住那个顺序
    （否则"把正文挪进 `read_raw`"这个改动会顺手把仓库规矩第 2 条丢掉）。
    """
    seg = RowSegment(tmp_path / "rel-0001.rows", create=True)
    try:
        seg.append(b"row-0")
        seg.append(b"row-1")
        seg.tombstone(1)
        with pytest.raises(ValueError, match="必须是整数"):
            seg.read(True)
        assert seg.read(1) is None, "第 1 行确实死了（夹具前提）"
    finally:
        seg.close()


def test_read_raw_does_not_create_a_missing_segment_or_unlink_its_tombstone(tmp_path):
    """**读口必须 `create=False`**：缺段 ⇒ `FileNotFoundError`，而且**一个文件都不许动**。

    红的样子：转发走 `_rows_of(kind)`（它是 `create=not p.exists()`）⇒
    ① 在缺段的库上**建出一个空段**（看起来像"这张表还没有数据"的正常段）；
    ② 更糟：`RowSegment(create=True)` 会 **unlink 同名 `.del`** ⇒ 被删掉的行复活。
    所以夹具里特意在"没有 `.rows`、只有 `.rows.del`"的库上读一次，两个后果都钉住。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    assert not (tmp_path / "answer.rows").exists(), "夹具前提：answer 没有行段"
    del_path = tmp_path / "answer.rows.del"
    del_path.write_bytes(b"SDB\x02")               # 合法头、零条记录：读口不许动它

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(FileNotFoundError):
            again.read_raw("answer", 0)
        assert not (tmp_path / "answer.rows").exists(), (
            "读口建出了空段——`create=not p.exists()` 穿帮了")
        assert del_path.is_file(), (
            "读口把同名 `.del` unlink 了——`create=True` 的第二个后果（删掉的行会复活）")
    finally:
        again.close()


# ================================================================ read_at(seq)（spec-1 §6.1）

def test_as_of_zero_on_a_new_library_is_empty(tmp_path):
    """`s = 0` ⇒ **回填快照**。**新库没有回填行** ⇒ 它必须是**空的**。

    ⚠️ `AS OF 0 == 默认读` 这条**完整**判据在新库上**不该成立**（本 Task 之前的所有
    提交都是 `seq >= 1`）⇒ 它标 `BLOCKED` 归 spec-6 的迁移（D-09）。**不许**为了让
    它绿而把 `born_seq > 0` 的新行也算进 `s = 0`——本条就是那条禁令的判据。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])       # seq 1
    put_q(store, 9002, "v2", [0.5, 0.6, 0.7, 0.8])       # seq 2
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.read_at(0).all_keys() == (), "新库没有回填行 ⇒ s=0 是空的"
        # ⚠️ 默认读那一半**不许**用 `again.all_keys()`（store 上没这个口，D-08）
        assert len(again.read_at(0).all_keys()) < len(again.all_rows("question")), \
            "s=0 必须严格少于默认读"
    finally:
        again.close()


def test_a_row_deleted_at_seq_two_is_visible_at_one_and_gone_at_two_and_three(tmp_path):
    """**spec-1 §12-2**：`seq 2` 删的行 —— `AS OF 1` 读到、`AS OF 2`/`3` 读不到。

    红的样子（`dead > s` 写成 `dead >= s`）：`AS OF 2` 会**读得到**那条行。

    ⚠️ 必须再写一笔（`9002`，seq 3），否则 `head == 2` 而 `read_at(3)` 就是 `s > head`
    ⇒ 按同一 Task 的实现条应当**抛 `ValueError`** ⇒ 这条用例在**正确实现**上会红。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])       # seq 1
    store.delete_many([EntityKey("question", 9001)])     # seq 2：墓碑
    put_q(store, 9002, "v3", [0.5, 0.6, 0.7, 0.8])       # seq 3 ⇒ head = 3
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        key = EntityKey("question", 9001)
        old = again.read_at(1).get_row(key)
        assert old is not None, "死之前读得到"
        assert old["title"] == "v1", "读到的不是死之前那一版"
        assert again.read_at(2).get_row(key) is None, "死那一刻起读不到"
        assert again.read_at(3).get_row(key) is None, "head=3 ⇒ 这一格是合法读数，不是越界"
        assert again.get_row(key) is None, "默认读里它也不在"
    finally:
        again.close()


def test_as_of_out_of_range_is_an_error_not_an_empty_result(tmp_path):
    """`s > head` ⇒ **报错**（不是返回空集）；`s < 0` ⇒ 报错（不是回绕）。

    红的样子：返回空集的实现会把"你要的时刻还没发生"伪装成"那一版什么都没有"——
    一个静默的错答案。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
        head = store.head
        with pytest.raises(ValueError, match="head"):
            store.read_at(head + 1)
        with pytest.raises(ValueError, match="≥0"):
            store.read_at(-1)
        # `bool` / 非整数也不是时刻：`True` 会被当成 1（与 `_check_count` 同一条裁定）
        with pytest.raises(ValueError, match="整数"):
            store.read_at(True)
        with pytest.raises(ValueError, match="整数"):
            store.read_at(1.0)
    finally:
        store.close()


def test_vectors_use_the_same_visibility_rule_as_rows(tmp_path):
    """spec-1 §6.1 末：**两个投影用同一判据**（行侧与向量侧都要断）。

    红的样子：行按 `born/dead` 过滤了、向量没过滤 ⇒ `AS OF 1` 里会出现 seq 2 才追加
    的向量，于是"那条回答在 s=1 的长什么样"算出来是**未来的向量**打的分——
    而且没有任何别的判据会红。反过来同理：只断向量侧的话，"向量对了、行错了"
    的实现照样绿，所以两个投影各断一份。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])       # 行 0 / 向量行 0，seq 1
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])       # 行 1 / 向量行 1，seq 2
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        key = EntityKey("question", 9001)
        old = again.read_at(1).get_vector(key)
        new = again.get_vector(key)
        # 向量落盘是 float32 ⇒ 精确相等永远 False，必须用 approx。
        assert old == pytest.approx([0.1, 0.2, 0.3, 0.4]), "s=1 时该看到旧向量"
        assert new == pytest.approx([0.5, 0.6, 0.7, 0.8]), "默认读看到新向量"
        assert old != new
        # 行侧同一条纪律：s=1 是 v1、s=2 是 v2（只断向量侧会漏掉"行没过滤"）。
        assert again.read_at(1).get_row(key)["title"] == "v1", "s=1 的行不是旧版"
        assert again.read_at(2).get_row(key)["title"] == "v2", "s=2 的行不是新版"
    finally:
        again.close()


def test_all_keys_lists_only_the_versions_visible_at_that_seq(tmp_path):
    """`all_keys()` 与 `get_row()` 用**同一个**可见性谓词（两个口不许各答一套）。

    红的样子：`all_keys` 直接列出段里全部行（不看 born/dead）⇒ `AS OF 1` 会返回
    seq 2 才写的那条、`AS OF 3` 会返回 seq 2 已删的那条。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])       # seq 1
    put_q(store, 9002, "v2", [0.5, 0.6, 0.7, 0.8])       # seq 2
    store.delete_many([EntityKey("question", 9001)])     # seq 3
    head = store.head
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        first = EntityKey("question", 9001)
        second = EntityKey("question", 9002)
        assert again.read_at(1).all_keys() == (first,)
        assert again.read_at(2).all_keys() == (first, second)
        assert again.read_at(head).all_keys() == (second,), "s=3 时第 9001 条已经死了"
    finally:
        again.close()


def test_all_keys_is_sorted_by_kind_then_src_id(tmp_path):
    """`all_keys()` 返回**有序**元组：按 `(kind, str(src_id))`（`EntityKey.as_tuple()`）。

    红的样子：按**段里的行号顺序**返回（实现上最容易走的那条——遍历就是行号序）。
    夹具刻意让行号序与排序相反：先写 9009、再写 9001、最后写 9003。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9009, "a", [0.1, 0.2, 0.3, 0.4])        # 行 0，seq 1
    put_q(store, 9001, "b", [0.5, 0.6, 0.7, 0.8])        # 行 1，seq 2
    put_q(store, 9003, "c", [0.9, 0.1, 0.2, 0.3])        # 行 2，seq 3
    head = store.head
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        keys = again.read_at(head).all_keys()
        assert [key.src_id for key in keys] == [9001, 9003, 9009], (
            f"不是按 (kind, str(src_id)) 排的，而是按行号序：{keys}")
        assert keys == tuple(sorted(keys, key=EntityKey.as_tuple))
    finally:
        again.close()


def test_all_keys_lists_a_key_once_when_two_of_its_rows_are_visible(tmp_path):
    """同一身份两行同时可见（**只可能来自损坏**）⇒ `all_keys` 只出现一次、`get_row` 取最新。

    夹具：把 row0 的墓碑 `death_seq` 从 2 手改成 5（记录长度不变，提交点不用改）⇒
    `AS OF 2` 时 row0（born 1、dead 5）与 row1（born 2、活）**同时可见**。

    红的样子：`all_keys` 按行扫到两行就 append 两次 ⇒ 同一个实体出现两遍——
    它的语义是"那个时刻**存在过哪些实体**"，重复没有意义。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])       # seq 1 ⇒ 行 0
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])       # seq 2 ⇒ 行 1，行 0 死
    store.close()

    del_path = tmp_path / "question.rows.del"
    raw = bytearray(del_path.read_bytes())
    assert len(raw) == 4 + 12, "夹具前提：恰好一条行墓碑（row 0, death_seq 2）"
    struct.pack_into("<IQ", raw, 4, 0, 5)                  # death_seq 2 → 5
    del_path.write_bytes(bytes(raw))

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        keys = again.read_at(2).all_keys()
        assert keys == (EntityKey("question", 9001),), (
            f"同一个实体出现了 {len(keys)} 次：{keys}")
        assert again.read_at(2).get_row(EntityKey("question", 9001))["title"] == "v2", (
            "两条同时可见时 `get_row` 要取**最新**那一行")
    finally:
        again.close()


def test_read_at_uses_the_commit_point_not_the_segment_bytes_of_the_in_flight_batch(tmp_path):
    """`seq == head` **不许**复用"默认读"：事务进行中 `head` 还没前进，
    复用"段里现在有什么"就会**看见本批**——与 T-h 的"默认读只看提交点"冲突。

    夹具：手工开一笔事务、写一行（`_write_row_only`，**不提交**），然后 `read_at(head)`。
    红的样子：`read_at` 里有一条 `if seq == head: 直接走默认读` 的捷径——
    那条捷径在本条上会看见那一行还没提交的行。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9002, "v2", [0.5, 0.6, 0.7, 0.8])
    committed = (EntityKey("question", 9001), EntityKey("question", 9002))
    head = store.head

    try:
        assert store.read_at(head).all_keys() == committed
        pending = EntityKey("question", 9003)
        store._begin()
        try:
            store._write_row_only(pending, {"src_id": 9003, "title": "pending"}, None)
            assert store.head == head, "夹具前提：这一笔还没提交，head 没动"
            assert len(store._rows_of("question")) == 3, (
                "夹具前提：段里**已经**多了一行（还没提交）——否则本条证明不了什么")
            assert store.read_at(head).all_keys() == committed, (
                f"AS OF head 看见了本批：{store.read_at(head).all_keys()}")
            assert store.read_at(head).get_row(pending) is None, (
                "AS OF head 读到了还没提交的那一行")
        finally:
            store._rollback()
    finally:
        store.close()


def test_one_view_opens_each_row_segment_once_however_many_rows(tmp_path, monkeypatch):
    """**视图的段句柄每个 kind 只开一次**（AS OF 查询不许 O(N) 重复扫）。

    红的样子：`get_row` 每次现开段 + `_scan()` ⇒ 同一视图查 5 行就构造 5 次段。
    这里是**唯一**能观测它的地方：答案本来就对，只有构造次数不同（计数器判据）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    for src_id in range(9001, 9006):
        put_q(store, src_id, f"v{src_id}", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        view = again.read_at(again.head)
        calls = {"n": 0}
        real = mm.RowSegment

        class Counting(real):
            def __init__(self, *args, **kwargs):
                calls["n"] += 1
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(mm, "RowSegment", Counting)
        for src_id in range(9001, 9006):
            assert view.get_row(EntityKey("question", src_id)) is not None
        assert calls["n"] == 1, (
            f"同一视图查 5 行构造了 {calls['n']} 次段（每次 get_row 都在重开 + _scan）")
        for src_id in range(9001, 9006):
            assert view.get_row(EntityKey("question", src_id)) is not None
        assert calls["n"] == 1, f"第二轮又重开了段（共 {calls['n']} 次）"
    finally:
        again.close()


@pytest.mark.parametrize("rows", [5, 50])
def test_one_view_never_calls_the_per_row_born_lookup(tmp_path, monkeypatch, rows):
    """`get_row` 共用 **store 级 born 表**：同一视图连查 N 行 ⇒ 逐行反查 **0 次**、段构造 **1 次**。

    红的样子（把可见性判定改回 `store.row_born_seq(kind, row_id)`）：每行一次
    O(版本记录数) ⇒ N=5 时 5 次、N=50 时 50 次，随 N 线性涨（乘上区间数就是 O(N×R)；
    5 万行 × 5 万区间 = 2.5e9 次比较，真库点查分钟级——第四轮复审实测 500 行 500 次）。
    **两档参数（5 与 50）断言的是"调用次数不随 N 增长"**，不是两个固定值：
    `[5]` 与 `[50]` 的读数必须**一样**（都是 0），否则就是又回到逐行反查。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    for src_id in range(9001, 9001 + rows):
        put_q(store, src_id, f"v{src_id}", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        view = again.read_at(again.head)
        calls = {"born": 0, "seg": 0}
        real_born = again.row_born_seq

        def counting_born(kind, row_id):
            calls["born"] += 1
            return real_born(kind, row_id)

        real_seg = mm.RowSegment

        class Counting(real_seg):
            def __init__(self, *args, **kwargs):
                calls["seg"] += 1
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(again, "row_born_seq", counting_born)
        monkeypatch.setattr(mm, "RowSegment", Counting)
        for src_id in range(9001, 9001 + rows):
            assert view.get_row(EntityKey("question", src_id)) is not None
        assert calls["born"] == 0, (
            f"连查 {rows} 行调了 {calls['born']} 次 `row_born_seq`"
            f"（每行 O(版本记录数) ⇒ O(N×R)，第四轮复审的那个回归）")
        assert calls["seg"] == 1, (
            f"连查 {rows} 行构造了 {calls['seg']} 次段（born 表与段句柄该一起缓存）")
    finally:
        again.close()


def test_a_view_created_after_a_commit_sees_the_new_rows(tmp_path):
    """视图**不是快照**：每次取数按**当时**的提交点走 ⇒ 两份缓存必须随提交点失效。

    红的样子（`_forget_read_caches()` 不丢 `AS OF` 的两份缓存）：同一 store 里
    `old = read_at(1)` 先把段句柄与 born 表缓存住，随后提交 9002（seq 2），
    再建 `new = read_at(2)`：

    * `_as_of_rows` 停在旧偏移表 ⇒ `new` 按新长度数行时数不到 9002 ⇒ **静默漏一行**；
    * `_as_of_born` 停在旧表 ⇒ 9002 没有 born 条目 ⇒ 报**假的** `Corrupt`。

    ⚠️ 拿**同一个旧视图**（`seq=1`）对照是看不出差异的：seq 钉住，之后提交的行
    `born=2 > 1` 本就不可见（第四轮复核实测过）——所以判据必须建**新视图**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    try:
        old = store.read_at(store.head)
        assert old.all_keys() == (EntityKey("question", 9001),)
        put_q(store, 9002, "v2", [0.5, 0.6, 0.7, 0.8])       # seq 2
        assert old.all_keys() == (EntityKey("question", 9001),), (
            "旧视图钉在 seq=1 上：之后提交的行 born=2 本就不可见")
        new = store.read_at(store.head)
        assert new.all_keys() == (EntityKey("question", 9001),
                                  EntityKey("question", 9002)), (
            f"新视图漏掉了提交之后的行：{new.all_keys()}")
    finally:
        store.close()


def test_a_view_refuses_to_serve_after_the_store_is_closed(tmp_path):
    """`store.close()` 之后 `AS OF` 视图**拒绝服务**（句柄归 store，不能再开没人关的）。

    红的样子（去掉 `_row_segment_for_as_of()` 的 `_closed` 守卫）：关库之后视图会
    **重新打开**段句柄、照常返回数据——那个句柄再没人关（Windows 上会挡住删目录），
    而且它描述的是一份已经没人负责的文件。要接着读请重新打开库再建视图。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    view = store.read_at(store.head)
    assert view.all_keys() == (EntityKey("question", 9001),)
    store.close()
    with pytest.raises(ValueError, match="已关闭"):
        view.all_keys()
    with pytest.raises(ValueError, match="已关闭"):
        view.get_row(EntityKey("question", 9001))


# ------------------------------------------------ 版本区间展开（与 temporality_gaps 共用）

def test_the_as_of_expansion_refuses_two_overlapping_ranges(tmp_path):
    """`all_keys()` 的区间展开**必须查重**：同一行号被两条区间覆盖 ⇒ `Corrupt`。

    夹具（照 `tests/test_row_temporality.py` 的手改写法）：往 `versions.log` 追加一条
    与第一条**完全重叠**的区间（同 kind、同 seq、同 start_row），并把提交点长度一起改大。
    只建 map 不查重的实现会让**后一条静默覆盖前一条**（出生序号变成编造的答案）。
    这条与 T-f 的审计那条是**两个调用点、同一份契约**（`_expand_version_intervals`）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    blob = (tmp_path / "versions.log").read_bytes() + mm._VERSION_REC.pack(
        mm.KIND_CODE["question"], 1, 0, 1)              # 同 seq、同 start_row ⇒ 重叠
    set_committed_bytes(tmp_path, "versions.log", blob)

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.read_at(again.head).all_keys()
        assert "被两条版本区间同时覆盖" in str(caught.value), caught.value
    finally:
        again.close()


@pytest.mark.parametrize("n_rows", [2, 10 ** 9])
def test_the_as_of_expansion_refuses_a_range_past_the_committed_rows(tmp_path, n_rows):
    """区间上界 ⇒ `Corrupt`。**判据是 `[2]` 这一格；`[10**9]` 是 DoS 复现、不作判据。**

    `[2]`：把 `versions.log` 里那条记录的 `n_rows` 手改成 `2`（已提交行数 = 1，长度
    不变、提交点不用改）⇒ 展开前按 `start_row + n_rows > committed_rows` 拒。
    删掉上界校验 ⇒ `DID NOT RAISE`，这一格**干净地红**。

    `[10**9]`：u32 量级的坏值，用来**复现**"先 `range(...)` 再报错就是 OOM/hang"这条
    危险；正确实现毫秒级 `Corrupt`。但下面的 `elapsed < 10.0` **只在函数返回之后才
    生效**（没有外部超时）：实现若回退成"先展开"，这一格是 **hang/OOM，不是干净地
    红**——本仓不引超时夹具，所以**判据分量全在 `[2]`**，这一格只登记风险。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    record = mm._VERSION_REC.pack(mm.KIND_CODE["question"], 1, 0, n_rows)
    set_committed_bytes(tmp_path, "versions.log", record)

    started = time.perf_counter()
    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.read_at(again.head).all_keys()
        elapsed = time.perf_counter() - started
        assert "越过" in str(caught.value), caught.value
        assert elapsed < 10.0, (
            f"展开 n_rows={n_rows} 用了 {elapsed:.1f} 秒——上界校验没有在 range(...) 之前"
            f"（注意：这一格是 DoS 复现，判据在 [2]）")
    finally:
        again.close()


def test_all_keys_refuses_a_committed_row_without_any_version_range(tmp_path):
    """已提交的行**没有任何版本区间覆盖** ⇒ `Corrupt`（不是"它从未出生"）。

    夹具：把 `versions.log` 清空、并把提交点里的长度改成 0（"版本账与行段不一致"的
    现场，照 `tests/test_row_temporality.py` 的同一条写法）。红的样子：`born` 表里没有
    `row_id` 就 `continue` ⇒ 一条**已提交**的行在**任何**时刻都看不见，而且不报错。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    head = store.head
    store.close()

    set_committed_bytes(tmp_path, "versions.log", b"")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.read_at(head).all_keys()
        assert "没有任何版本区间覆盖" in str(caught.value), caught.value
    finally:
        again.close()


def test_all_keys_refuses_a_visible_row_without_its_primary_key(tmp_path):
    """行的载荷里没有 `PK_COLUMN` ⇒ `Corrupt`（不是跳过它、也不是 `KeyError`）。

    夹具：拿一行的字节，把 `src_id` 从载荷里删掉、**用空格补齐到原长度**（JSON 允许
    尾随空白），提交点长度不变 ⇒ 打开时 `_scan` 过得去，读侧才看得见这个坏载荷。
    红的样子：`payload[PK_COLUMN]` 直接 `KeyError`，或 `.get()` 后静默跳过——前者
    报错指错方向，后者让一条已提交的行在 `all_keys()` 里**消失**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_row(EntityKey("question", 9001), {"src_id": 9001, "title": "v1"})
    store.close()

    rows = tmp_path / "question.rows"
    raw = rows.read_bytes()
    (length,) = struct.unpack("<I", raw[:4])
    payload = json.loads(raw[4:4 + length])
    payload.pop("src_id")
    blob = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    assert len(blob) <= length, "夹具前提：删掉 src_id 之后载荷不会变长"
    blob = blob + b" " * (length - len(blob))          # 补齐到原长度（尾随空白合法）
    rows.write_bytes(struct.pack("<I", length) + blob)

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.read_at(again.head).all_keys()
        assert "没有 src_id" in str(caught.value), caught.value
    finally:
        again.close()


def test_as_of_get_vector_refuses_a_missing_vector_dim_as_corrupt(tmp_path):
    """提交点缺 `vector_dim`（却有向量身份记录）⇒ 视图 `Corrupt`、**默认读仍 `None`**。

    红的样子：视图那条路报 `ValueError`（参数错误的语义，会让"该重建的库"看起来像
    "调用方式不对"）。**这个不对称是裁定要保留的**：视图读历史、元数据坏了不能编造；
    `store.get_vector()` 是热点路径，`None` 的语义是"没有向量"，改成 `Corrupt` 会把
    "库还没写过向量"这种正常状态变成异常（二级）。两者都在本条里钉住。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    cp = tmp_path / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    del payload["vector_dim"]
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.read_at(again.head).get_vector(EntityKey("question", 9001))
        assert "vector_dim" in str(caught.value), caught.value
        assert again.get_vector(EntityKey("question", 9001)) is None, (
            "默认读那半边的行为是裁定保留的（None = 没有向量），不许改成 Corrupt")
    finally:
        again.close()


# ================================================================ 边墓碑越界（T-b 接过来的那笔活）

def test_an_edge_tombstone_row_out_of_range_is_refused(tmp_path):
    """**边墓碑的越界校验**（T-b 只对行段做了）。

    `GraphSegment(create=False)` **不清** `.del`，而段被重建后旧 `.del` 里的边号必然
    越界 ⇒ 加载方**不许忽略**（忽略 = 那条墓碑静默失效/静默套到新段上）。
    """
    path = tmp_path / "follow.edges"
    seg = GraphSegment(path, create=True)
    try:
        seg.add_edge(0, 1)
        seg.tombstone_edge(0)
    finally:
        seg.close()

    del_path = path.parent / "follow.del"
    raw = del_path.read_bytes()
    # 两种越界都要挡：**恰好等于段尾**（`0 <= id < count` 最容易写成 `<= count`
    # 放过的那一格——段里只有边号 0，边号 1 就是"一过尾"）与远在段外。
    for out_of_range in (1, 99):
        del_path.write_bytes(raw + out_of_range.to_bytes(4, "little"))
        with pytest.raises(ValueError) as caught:
            GraphSegment(path)
        text = str(caught.value)
        assert "CORRUPT" in text and del_path.name in text, f"诊断指错方向：{text}"
        # 断**独有片段**：消息里另有一句"只有 1 条边记录"，只断 `"1" in text` 是
        # 恒真的（那一句自带 1），挡不住"没点名越界边号"的实现。
        assert f"边号 {out_of_range} 越过" in text, f"没点名越界的边号：{text}"


def test_adding_a_deleted_edge_back_after_reopening_gets_a_new_edge_id(tmp_path):
    """**墓碑必须在 `_scan()` 之前读回来**：重开之后补回同一条边要拿到**新边号**。

    红的样子（把 `_load_edge_tombstones()` 挪到 `_scan()` 之后）：`_scan` 建端点对
    幂等表时死边还在里面 ⇒ `add_edge(1, 2)` 返回**死边号 0**、`edge_count` 不变
    ——一次**静默丢弃**（调用方以为加上了）。

    ⚠️ 同会话那条既有用例（`test_a_deleted_edge_can_be_added_back`）**杀不了这个顺序**
    （它不重开，墓碑本来就在内存里；spec 复审实测过：挪到 scan 之后那 70 条仍全绿）。
    真正的杀手是这一条。
    """
    path = tmp_path / "follow.edges"
    seg = GraphSegment(path, create=True)
    try:
        seg.add_edge(1, 2)
        assert seg.tombstone_edge(0) is True
    finally:
        seg.close()

    again = GraphSegment(path)
    try:
        assert again.edge_count == 1, "夹具前提：死边还在段里（墓碑不挪动记录）"
        edge_id = again.add_edge(1, 2)
        assert edge_id != 0, "补回来的边拿到了**死边号**（幂等表里死边没被跳过）"
        assert edge_id == 1
        assert again.edge_count == 2, "补回来的边被静默丢弃了（边段没有长）"
        assert again.live_edge_count == 1
    finally:
        again.close()


def test_rebuilding_a_graph_segment_starts_from_a_clean_tombstone_file(tmp_path):
    """**边墓碑那条真冲突的解法（方案①）**：`create=True` = "从空开始" ⇒ 旧 `.del` 一起清。

    ## 冲突是什么

    `GraphSegment(create=True)` **不清** `.del`（与 `RowSegment` 相反）⇒ 主文件被
    删掉再重建之后，旧 `.del` 里的边号**必然越界** ⇒ 若加载方一律报错，那个库
    就**永久加不进边**；若照旧忽略，旧墓碑会按边号**静默套到新段的边上**
    （新段的第一条边被标死，而它从没被删过）。

    ## 判据

    `create=True` 之后旧墓碑必须**不在**：新段的第一条边（边号 0）是活的。
    红的样子（保留旧 `.del`）：`add_edge` 返回 0，而 `is_tombstoned(0)` 为 `True`
    ——一条刚写下去的边在**同一瞬间**就是死的。
    """
    path = tmp_path / "follow.edges"
    del_path = tmp_path / "follow.del"
    seg = GraphSegment(path, create=True)
    try:
        seg.add_edge(0, 1)
        seg.add_edge(1, 2)
        seg.tombstone_edge(0)
    finally:
        seg.close()
    assert del_path.is_file(), "夹具前提：旧墓碑真的落盘了"

    path.unlink()                                   # 重建：主文件没了，`.del` 还在
    rebuilt = GraphSegment(path, create=True)
    try:
        assert rebuilt.edge_count == 0
        assert rebuilt.is_tombstoned(0) is False, "旧墓碑套到了新段上（`create=True` 没清 `.del`）"
        assert rebuilt.add_edge(1, 2) == 0
        assert rebuilt.live_edge_count == 1, "刚写下去的那条边必须是活的"
    finally:
        rebuilt.close()
