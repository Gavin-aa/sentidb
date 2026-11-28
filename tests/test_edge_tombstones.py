"""边墓碑（`GraphSegment.tombstone_edge` 与 `<关系名>.del`）的用例。

## 五条判据（对应 spec §10 末尾那一节）

1. 死边**不在** `edge_set` 里 ✓；
2. 死边**不在任一端的邻接**里 ✓（CSR 与"扫边段"两条路都要对 ✓）；
3. **关库再开，死边不复活** ✓ —— 这一条是"墓碑落盘了没有"的**唯一**可观测形式 ✓；
4. `edge_count` 与 `edge_records()` 那条**恒等式仍然成立** ✓（引擎里有一条判据钉着它 ✓）；
5. `incident_edges` 报的是"这个节点相连的活边" ✓（`delete_many` 靠它 ✓）。

## 为什么第 3 条最值钱

行段那边就是这么发现问题的 ✓：墓碑原来是**纯内存**的 ⇒ 关库再开被"换掉"的旧行
**复活** ✗，同一个身份留下两行活行 ✓。边这边同一个坑 ⇒ 不测它，
"删掉的边会回来"这件事要到很久以后才被人发现 ✓，而那时已经很难查 ✓。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from sentidb.storage.graph_segment import GraphSegment  # noqa: E402
from sentidb.multimodel import graph_gaps  # noqa: E402


def make(tmp_path, edges=((1, 2), (1, 3), (2, 3))):
    path = tmp_path / "follow.edges"
    seg = GraphSegment(path, create=True)
    for src, dst in edges:
        seg.add_edge(src, dst)
    return path, seg


def test_a_dead_edge_leaves_edge_set(tmp_path):
    path, seg = make(tmp_path)
    assert seg.edge_set == {(1, 2), (1, 3), (2, 3)}
    assert seg.tombstone_edge(0) is True
    assert seg.edge_set == {(1, 3), (2, 3)}, "边号 0 那条（1,2）应当没了 ✓"
    seg.close()


def test_a_dead_edge_leaves_the_adjacency(tmp_path):
    """两条读路径都要对 ✓：没 CSR 时走"扫边段" ✓，封存之后走 CSR ✓。"""
    path, seg = make(tmp_path)
    assert seg.out_neighbors(1) == [2, 3]
    seg.tombstone_edge(0)                       # 删掉 (1,2)
    assert seg.out_neighbors(1) == [3], "扫边段那条路 ✓"
    assert seg.in_neighbors(2) == [], "入邻接也要跟着 ✓"
    seg.seal()                                  # 封存 ⇒ 重建 CSR
    assert seg.out_neighbors(1) == [3], "CSR 那条路也要对 ✓（重建时跳过死边 ✓）"
    seg.close()


def test_a_dead_edge_does_not_revive_after_reopen(tmp_path):
    """**最值钱的一条** ✓：墓碑必须落盘 ✓（`<名字>.del` ✓）。"""
    path, seg = make(tmp_path)
    seg.tombstone_edge(0)
    seg.close()
    again = GraphSegment(path)
    try:
        assert again.is_tombstoned(0), "墓碑没读回来 ✗"
        assert again.edge_set == {(1, 3), (2, 3)}, "死边复活了 ✗"
        assert (path.parent / "follow.del").is_file(), "`.del` 文件应当在 ✓"
    finally:
        again.close()


def test_the_record_count_and_the_records_stay_equal(tmp_path):
    """**不许打破引擎里那条恒等式** ✓：`edge_count` 与 `edge_records()` 恒等 ✓。

    这就是为什么**不能**把 `edge_records()` 改成跳过死边 ✗ —— 只能新增
    `live_edge_records()` ✓（一个名字一个含义 ✓）。
    """
    path, seg = make(tmp_path)
    seg.tombstone_edge(1)
    assert seg.edge_count == 3, "记录数不变 ✓（边段一个字节都没动 ✓）"
    assert len(seg.edge_records()) == seg.edge_count, "那条恒等式仍然成立 ✓"
    assert len(seg.live_edge_records()) == seg.live_edge_count == 2, "活边是 2 条 ✓"
    assert [e.edge_id for e in seg.live_edge_records()] == [0, 2]
    seg.close()


def test_incident_edges_reports_the_live_ones(tmp_path):
    path, seg = make(tmp_path)
    assert sorted(seg.incident_edges(1)) == [0, 1], "节点 1 连着 0 与 1 ✓"
    seg.tombstone_edge(0)
    assert seg.incident_edges(1) == [1], "死的那条不算 ✓"
    assert seg.incident_edges(3) == [1, 2]
    seg.close()


def test_a_dead_edge_after_sealing_does_not_come_back(tmp_path):
    """**封存之后**再删边 ✓ —— 这一条才是 `_csr_stale` 那个标志**唯一**存在的理由 ✓。

    封存时 CSR 是从"还没有死边"的那一份边段建的 ✓ ⇒ 之后记墓碑，
    盘上那份 CSR 里**还带着死边** ✗ ⇒ `_csr_for_read` 必须返回 `None` ✓，
    让读路径退回扫边段 ✓（那条路只看活边 ✓）。

    ⚠️ 不写这条用例的话，`_csr_stale` 删掉也**没人发现** ✗ ——
    上面那条用例的顺序是"先删边、后封存" ✓，而那种顺序下 CSR 是**重建**出来的 ✓，
    标志有没有都无所谓 ✓。**顺序不同，测的是不同的事** ✓。
    """
    path, seg = make(tmp_path)
    seg.seal()                                  # 先封存：CSR 里带着全部三条边 ✓
    assert seg.out_neighbors(1) == [2, 3]
    seg.tombstone_edge(0)                       # 封存之后才删 ✗
    assert seg.out_neighbors(1) == [3], (
        "封存之后删的那条边必须立刻不可见 ✓ —— 用旧 CSR 回答会让它**复活** ✗")
    assert seg.in_neighbors(2) == []
    assert seg.edge_set == {(1, 3), (2, 3)}
    seg.close()


def test_a_dead_edge_after_sealing_does_not_come_back_after_reopen(tmp_path):
    """**重开**才现形的那一格（D-37）：墓碑在盘上、CSR 还是封存那一刻的。

    同一会话里 `tombstone_edge()` 会把 `_csr_stale` 置脏，所以上面那条同会话用例
    **杀不了**这个 bug；新对象只从 `.del` 把墓碑读回来——不置脏 ⇒ `_csr_for_read()`
    继续用含死边的 CSR ⇒ 邻接把已删的边当活边（`edge_count` 却是对的）。
    """
    path, seg = make(tmp_path)
    seg.seal()                       # CSR 里带着 (1, 2)
    seg.tombstone_edge(0)            # 封存之后删
    seg.close()

    again = GraphSegment(path)
    try:
        assert again.edge_count == 3
        assert again.live_edge_count == 2
        assert again.out_neighbors(1) == [3], (
            "重开之后邻接必须跳过封存时那份 CSR 里的死边")
        assert again.in_neighbors(2) == []
        # 派生结构过期 ⇒ 校验必须报出来（修法就是 `rebuild_csr`）
        assert graph_gaps(again, label="follow.edges"), "CSR 含死边不许静默"
        again.rebuild_csr()
        assert graph_gaps(again, label="follow.edges") == ()
        assert again.out_neighbors(1) == [3]
    finally:
        again.close()


_SDB_EDGES = b"SDB\x01"


def test_tombstoning_is_idempotent(tmp_path):
    """重复记同一条是幂等的 ✓ —— 而且**不许重复写盘** ✓（`.del` 会长出重复条目 ✗）。"""
    path, seg = make(tmp_path)
    assert seg.tombstone_edge(0) is True
    assert seg.tombstone_edge(0) is False, "第二次要报'不是新记的' ✓"
    seg.close()
    raw = (path.parent / "follow.del").read_bytes()
    assert raw[:4] == _SDB_EDGES, "边墓碑必须有 4 B 头 b'SDB\\x01'"
    assert len(raw) == 4 + 4                      # 边墓碑**只有** edge_id，**没有** death_seq


def test_a_deleted_edge_can_be_added_back(tmp_path):
    """死边退出幂等表 ✓ ⇒ 同一条边可以**再加回来** ✓（重新关注是真实场景 ✓）。"""
    path, seg = make(tmp_path)
    seg.tombstone_edge(0)
    assert seg.add_edge(1, 2) != 0, "应当追加一条**新**记录（不是复用死的那条 ✓）"
    assert seg.edge_set == {(1, 2), (1, 3), (2, 3)}
    assert seg.live_edge_count == 3
    seg.close()


def test_a_truncated_edge_tombstone_tail_is_an_error(tmp_path):
    """崩在写一半（`.del` 尾部 1~3 字节）⇒ 加载方必须**报错**（spec-1 §3.3）。

    v1 在这里"截掉尾巴继续"——那条 lenient 会吞掉"最后一条墓碑写着谁"这件事，
    而少一条墓碑就是那条边**复活**；所以加载方只能拒绝，不能猜。

    截断仍归 `_recover`（回滚那一侧）：它按**提交点里记的长度**截，
    与这里的"加载一个已存的文件"是两件不同的事（spec-1 §3.2 的两件事）。
    """
    path, seg = make(tmp_path)
    seg.tombstone_edge(0)
    seg.close()
    del_path = path.parent / "follow.del"
    with open(del_path, "ab") as handle:
        handle.write(b"\x01\x02")                 # 半条
    with pytest.raises(ValueError) as caught:
        GraphSegment(path)
    text = str(caught.value)
    assert "CORRUPT" in text and "2" in text and del_path.name in text


def test_an_edge_tombstone_file_with_a_foreign_header_is_refused_by_name(tmp_path):
    """spec-1 §3.2：边族前 4 B ≠ `b"SDB\\x01"` ⇒ `UNSUPPORTED_FORMAT` + 重建约束。

    行族那条（在 `test_row_segment.py`）验的是 `b"SDB\\x02"`；**两族各要一条**，
    否则"两族用同一个头字节"这种错法在边族这一侧没有判据。
    """
    path, seg = make(tmp_path)
    seg.tombstone_edge(0)
    seg.close()
    del_path = path.parent / "follow.del"
    raw = del_path.read_bytes()
    del_path.write_bytes(b"\x00\x01\x02\x03" + raw[4:])     # 同长度、头不对

    with pytest.raises(ValueError) as caught:
        GraphSegment(path)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text
    assert del_path.name in text, "报错必须点名文件"
    assert "重建" in text
    assert "<新的空目录>" in text, text
    assert "<库目录>" not in text, text
