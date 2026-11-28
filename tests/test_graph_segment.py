"""图段：边只存一份，两个方向的邻接是**封存时构建的派生索引**。

**三条判据，每条都对着一个具体的错法**：

1. 一条边**只出现一次** —— 错法是把边存两份（出、入各一份），于是"边数"翻倍，
   而**查询结果全对**，只有存储涨了一倍。
2. 两个方向**都能查，且互相反着** —— 错法是把 in 和 out 建成同一份（或者入邻接按
   `src` 而不是 `dst` 做键），结果表现为"某些节点少几条边"，一条错都不报。
3. CSR 是**派生的** —— 删掉能从边段重建，且逐条相同。

计划 Task 6 Step 1 的样例有五条，其中三条是好的，两处不够（已就地改正，见计划的 G109）：

- 判据 3 只断"删了再建、答案相同"：一个**从不建也不读 CSR、每次都扫边段**的实现
  每一句都过（`drop_csr_for_test` 可以是个空操作、`rebuild_csr` 也可以是）。
  这里补了 `edge_reads` / `csr_lookups` / `csr_fallbacks` 三个读数与"删掉之后盘上
  不许再多出文件"，并把"重建出来的字节 == 封存那份"也钉上。
- `test_the_csr_matches_the_edge_segment_row_by_row` 在计划里只查了 `edge_set`
  （内存里的端点对），于是"CSR 里到底存了什么"没被真正对拍。这里直接解盘上的
  `.out` / `.in`，与边段逐条对。

另外计划 Step 3-5 的变异表里那一行"CSR 的 offsets 用 `sorted(set(...))` 丢掉重复邻居"
**杀不掉**：计划夹具里的邻居没有重复，`set()` 前后逐字节相同（等价变异）。本文件里
CSR 存的是**边号**（spec §5.3），边号本来就不重复——那行变异因此连目标都不存在了，
这一点写在 G109 里。
"""
import struct

import pytest

from sentidb.storage.csr import CSR
from sentidb.storage.graph_segment import RECORD, RECORD_BYTES, GraphSegment

#: 计划样例的小图：0→1, 0→2, 1→2, 2→0（有环）
EDGES = [(0, 1), (0, 2), (1, 2), (2, 0)]

#: 真数据里最长的那类 id（赞同数最高的回答，19 位；比 i32 大得多）。
BIG_ID = 2077887321098265864


@pytest.fixture
def g(tmp_path):
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    for a, b in EDGES:
        s.add_edge(a, b, kind=0)
    s.seal()
    yield s
    s.close()


@pytest.fixture
def raw(tmp_path):
    """**没封存**的边段（还没有 CSR）：写路径与"没有派生结构时怎么办"的用例要它。"""
    s = GraphSegment(tmp_path / "raw.edges", create=True)
    for a, b in EDGES:
        s.add_edge(a, b, kind=0)
    yield s
    s.close()


# ================================================================ 判据 1：一条边只存一次

def test_each_edge_is_stored_exactly_once(g):
    """边数 == 去重后的边数。**存两份的实现会让这个数变成 8。**

    注意这条断的是 `edge_count`，不是查询结果：把边存两份的实现在**查询上完全正确**，
    只有这个数会翻倍。
    """
    assert g.edge_count == 4, f"边段里有 {g.edge_count} 条，应该是 4"


def test_the_edge_count_is_the_number_of_records_on_disk(tmp_path):
    """边数是**盘上的记录数**（文件大小 ÷ 17），不是内存集合的大小。

    "从内存里数出 4"的实现，即使盘上真的写了两份（8 条记录）也会报 4——
    所以这条判据必须同时看**文件大小**与**重新打开之后的读数**。
    """
    path = tmp_path / "graph.edges"
    s = GraphSegment(path, create=True)
    for a, b in EDGES:
        s.add_edge(a, b)
    s.add_edge(0, 1)                       # 同一条边写第二遍
    assert s.edge_count == 4, f"重复写一条边之后变成了 {s.edge_count} 条"
    assert path.stat().st_size == 4 * RECORD_BYTES, (
        f"边段 {path.stat().st_size} 字节，4 条记录应该是 {4 * RECORD_BYTES}")
    again = GraphSegment(path)             # 重新打开：读数只能来自文件
    assert again.edge_count == 4
    assert len(again) == 4, "`__len__` 与 `edge_count` 必须是同一个读数"
    assert len(again.edge_records()) == 4
    assert [edge.pair for edge in again.edge_records()] == EDGES
    again.close()
    s.close()


def test_the_same_edge_twice_is_one_record_and_one_kind(tmp_path):
    """同一个端点对写第二遍是**幂等**的（真数据里 `follows` 的主键就是这一对）。

    但 `kind` 不同就当场报错：一条边只能有一个 kind，静默覆盖会让
    "这条边是什么关系"悄悄变成另一个意思。
    """
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    first = s.add_edge(7, 9, kind=1)
    again = s.add_edge(7, 9, kind=1)
    assert first == again == 0, f"同一条边拿到了两个边号：{first} / {again}"
    assert s.edge_count == 1 and s.out_neighbors(7) == [9]
    with pytest.raises(ValueError, match="kind"):
        s.add_edge(7, 9, kind=2)
    assert s.edge_count == 1, "报错的那次不许留下记录"
    s.close()


def test_the_edge_record_format_is_fixed_size():
    """记录格式（spec §5.3）：`src: i64, dst: i64, kind: u8` = **17 字节**。

    定长是"边号 = 记录号、偏移直接乘"的前提。加字段是格式变更，这条要**主动改红**。
    """
    assert RECORD.size == RECORD_BYTES == 17
    assert RECORD.pack(1, 2, 3) == struct.pack("<qqB", 1, 2, 3)


def test_a_nineteen_digit_id_round_trips(tmp_path):
    """真数据里的 id 是 19 位整数（实测 `2077887321098265864`），比 i32 大得多。

    记录写成 `<ii` 时，这条会在写盘时炸——而它只是"极端但真实"的一条数据。
    """
    path = tmp_path / "graph.edges"
    s = GraphSegment(path, create=True)
    assert s.add_edge(BIG_ID, BIG_ID - 1, kind=255) == 0
    assert s.edge_at(0).src == BIG_ID and s.edge_at(0).dst == BIG_ID - 1
    s.close()
    again = GraphSegment(path)
    assert again.edge_at(0).kind == 255
    assert again.out_neighbors(BIG_ID) == [BIG_ID - 1]
    again.close()


def test_an_id_outside_i64_is_refused_by_name(tmp_path):
    """超出 i64 当场报中文错（不是 `struct.error`）——报错的人读的就是那一句。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    with pytest.raises(ValueError, match="i64"):
        s.add_edge(2**63, 0)
    assert s.edge_count == 0, "报错之前不许写盘"
    s.close()


def test_a_truncated_tail_names_the_record_it_died_on(tmp_path):
    """少半个记录 ⇒ 报中文错**并指出第几条**，不是把尾巴当成"就到这儿了"。

    指出记录号很关键：装载是批量跑的，一句"文件坏了"没法定位到哪条边。
    定长记录有这个廉价判据（大小必须是 17 的整数倍）——行段没有，所以那边只能逐行验前缀。
    """
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    for i in range(5):
        s.add_edge(i, i + 1)
    s.close()
    p.write_bytes(p.read_bytes()[:-3])                 # 砍掉最后一条记录的尾巴
    with pytest.raises(ValueError, match="第 5 条记录") as caught:
        GraphSegment(p)
    assert "截断" in str(caught.value), f"没说是截断：{caught.value}"


def test_a_duplicated_endpoint_pair_in_the_file_is_refused(tmp_path):
    """盘上出现两条端点相同的记录 ⇒ 拒绝打开并指出是第几条。

    I-MODEL 说每条边恰好一条记录；两条记录会让邻接里出现两条同样的边，
    而查询**一条错都不报**。"边只存一份"这条判据的极端形式就是这个。
    """
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.close()
    with open(p, "ab") as handle:                      # 绕过对象，直接再写一条同样的边
        handle.write(RECORD.pack(0, 1, 0))
    with pytest.raises(ValueError, match="第 2 条记录") as caught:
        GraphSegment(p)
    assert "(0, 1)" in str(caught.value) and "一条边只能有一条记录" in str(caught.value), (
        f"没指出来是哪一对端点：{caught.value}")


def test_create_does_not_clear_an_existing_segment(tmp_path):
    """`create=True` 遇到非空的段文件**报错**——静默清空会把提交过的边删掉。"""
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.close()
    with pytest.raises(ValueError, match="非空"):
        GraphSegment(p, create=True)
    assert p.stat().st_size == RECORD_BYTES, "报错之后原文件一个字节都不该动"


def test_a_missing_file_without_create_is_not_silently_created(tmp_path):
    """拼错路径时**不静默建一个空段**：空段读出来是 0 条边，像一个"还没有数据的正常段"。"""
    p = tmp_path / "nope.edges"
    with pytest.raises(FileNotFoundError, match="显式 create=True"):
        GraphSegment(p)
    assert not p.exists()


def test_a_path_that_is_not_named_edges_is_refused(tmp_path):
    """主文件必须叫 `<名字>.edges`——否则派生结构的路径会各拼一次、迟早分叉。"""
    with pytest.raises(ValueError, match=r"\.edges"):
        GraphSegment(tmp_path / "graph.dat", create=True)
    with pytest.raises(ValueError, match="不能是空的"):
        GraphSegment(tmp_path / ".edges", create=True)


# ================================================================ 判据 2：两个方向互为反向

def test_both_directions_work_and_are_reverses_of_each_other(g):
    assert sorted(g.out_neighbors(0)) == [1, 2]
    assert sorted(g.in_neighbors(2)) == [0, 1]
    assert sorted(g.out_neighbors(2)) == [0]
    assert sorted(g.in_neighbors(0)) == [2]


def test_the_two_directions_are_reverses_on_a_reversed_graph(g, tmp_path):
    """**独立的"互为反向"判据**：把同一个边集反着写一遍，两个方向必须互换。

    这条不依赖任何实现细节：`rev` 的出邻接就是对原图的入邻接。
    入邻接按 `src` 建的实现（写成跟出邻接对称的那一套）会在这里红。
    """
    rev = GraphSegment(tmp_path / "rev.edges", create=True)
    for a, b in EDGES:
        rev.add_edge(b, a, kind=0)
    rev.seal()
    for node in (0, 1, 2):
        assert sorted(rev.out_neighbors(node)) == sorted(g.in_neighbors(node)), (
            f"反图的出邻接与原图的入邻接不一致（节点 {node}）")
        assert sorted(rev.in_neighbors(node)) == sorted(g.out_neighbors(node)), (
            f"反图的入邻接与原图的出邻接不一致（节点 {node}）")
    rev.close()


def test_a_self_loop_is_in_both_directions(tmp_path):
    """自环 `0→0` 在两个方向里都要在——"两个方向共用一份"的实现会让其中一个空掉。"""
    s = GraphSegment(tmp_path / "loop.edges", create=True)
    s.add_edge(0, 0)
    s.add_edge(0, 1)
    s.seal()
    assert s.out_neighbors(0) == [0, 1], "出邻接里少了自环"
    assert s.in_neighbors(0) == [0], "入邻接里少了自环"
    assert s.in_neighbors(1) == [0]
    s.close()


def test_a_node_that_only_appears_as_a_target_has_no_out_neighbors(tmp_path):
    """只当过终点的节点（1 只被 0→1 指着）：出邻接是**空**，不是"没这个节点"。

    它与"节点根本不在图里"走的是两条不同的路（空切片 vs 二分查不到），
    两条都要有直接用例——只测其中一条的话，另一条写错也没人知道。
    **封存前（扫边段）与封存后（走 CSR）两条路都要断一遍**：它们有不同的实现。
    """
    s = GraphSegment(tmp_path / "star.edges", create=True)
    s.add_edge(0, 1)
    s.add_edge(0, 2)
    for stage in ("扫边段", "走 CSR"):
        assert s.out_neighbors(1) == [], f"{stage}：只被指着的节点不该有出边"
        assert s.in_neighbors(0) == [], f"{stage}：只指别人的节点不该有入边"
        assert sorted(s.out_neighbors(0)) == [1, 2], f"{stage}：出邻接不对"
        assert sorted(s.in_neighbors(1)) == [0], f"{stage}：入邻接不对"
        s.seal()
    s.close()


def test_a_node_with_no_edges_is_not_invented(g, raw):
    """没有边的节点返回空，**不是报错、也不是造出一个空邻接**。

    两种实现里的两条路都断：走 CSR 的（`g`）走二分查不到，扫边段的（`raw`）走过滤。
    """
    assert g.out_neighbors(999) == []
    assert g.in_neighbors(999) == []
    assert raw.out_neighbors(999) == []
    assert raw.in_neighbors(999) == []


# ================================================================ 判据 3：CSR 是派生的

def test_seal_writes_both_csr_files_and_the_queries_use_them(g):
    """封存真的建了两份派生结构，而且查询**真的读了它们**。

    "读了它们"这一半不能省：只断"文件在"的话，一个把 CSR 写完就再不碰、
    每次查询都扫边段的实现照样全绿——而"CSR 有没有调用方"正是这个 Task 要证明的事
    （spec §11 原则 2）。
    """
    assert g.has_csr, "封存之后两份派生结构都该在盘上"
    assert g.sealed
    assert g.out_path.stat().st_size > 0 and g.in_path.stat().st_size > 0
    snapshot = (g.csr_lookups, g.csr_fallbacks, g.edge_reads)
    assert sorted(g.in_neighbors(2)) == [0, 1]
    assert g.csr_lookups - snapshot[0] == 1, "这次查询没有走 CSR"
    assert g.csr_fallbacks == snapshot[1], "CSR 在，不该退回扫边段"
    assert g.edge_reads - snapshot[2] == 2, (
        "入邻接命中 2 条边，走 CSR 的查询只该读那 2 条记录（而不是全部 4 条）")


def test_sealing_reports_how_many_entries_it_wrote(tmp_path):
    """`seal()` / `rebuild_csr()` 返回写进去的条目数（出 + 入），封存两次是幂等的。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    for a, b in EDGES:
        s.add_edge(a, b)
    assert s.seal() == 8, "4 条边 × 2 个方向 = 8 条条目"
    assert s.seal() == 8, "封存两次应该幂等"
    s.close()


def test_without_a_csr_the_answers_come_from_scanning_the_edge_segment(raw):
    """没封存（没有 CSR）时照样答得对，只是**取数动作变成"读全部"**。

    这条同时是"退回扫边段"这条路的存在性用例：CSR 是派生结构，
    它不在的时候数据也要读得出来。
    """
    snapshot = (raw.csr_lookups, raw.csr_fallbacks, raw.edge_reads)
    assert sorted(raw.out_neighbors(0)) == [1, 2]
    assert raw.csr_lookups == snapshot[0], "没有 CSR 却记了一次 CSR 查询"
    assert raw.csr_fallbacks - snapshot[1] == 1
    assert raw.edge_reads - snapshot[2] == 4, "退回扫边段要读全部 4 条记录"
    assert not raw.has_csr, "读路径绝不顺手把 CSR 建回来"


def test_the_csr_matches_the_edge_segment_row_by_row(g):
    """封存后 CSR 与边段逐条相符——这是 I-MODEL 在图那一侧的样子。

    **直接解盘上的 `.out`/`.in`**，再与边段逐条对：计划原文这条只查了 `edge_set`
    （内存里的端点对），"CSR 里到底存了什么"其实没被对拍。
    """
    records = g.edge_records()
    out = CSR.from_bytes(g.out_path.read_bytes(), where="graph.out")
    into = CSR.from_bytes(g.in_path.read_bytes(), where="graph.in")
    for node in range(3):
        want_out = sorted(edge.edge_id for edge in records if edge.src == node)
        want_in = sorted(edge.edge_id for edge in records if edge.dst == node)
        assert sorted(out.of(node)) == want_out, f"出邻接的条目与边段不符（节点 {node}）"
        assert sorted(into.of(node)) == want_in, f"入邻接的条目与边段不符（节点 {node}）"
        assert g.out_neighbors(node) == [records[i].dst for i in want_out]
        assert g.in_neighbors(node) == [records[i].src for i in want_in]
        for dst in g.out_neighbors(node):
            assert (node, dst) in g.edge_set
        for src in g.in_neighbors(node):
            assert (src, node) in g.edge_set
    assert len(out) == len(into) == 3, "两个方向声明的节点集合必须一样"
    assert out.n_entries == into.n_entries == len(records) == 4


def test_the_csr_is_derived_and_can_be_rebuilt(g):
    """删掉 CSR 文件，从边段重建，**逐条相同**。

    这条同时证明"边段是事实来源、CSR 是索引"——反过来写（CSR 里存边）
    会让重建结果与原来不同，或者干脆重建不出来。

    **但它单独一条挡不住"从不碰 CSR"的实现**（实测：把查询改成恒扫边段、重建与 drop
    都改成空操作，本条照样绿）。所以下面补了"重建确实把两份写回盘上"，判据 3 的三句
    在 `test_dropping_the_csr_keeps_the_answers_and_costs_more_reads` 与
    `test_seal_writes_both_csr_files_and_the_queries_use_them` 里。
    """
    before_out = {n: sorted(g.out_neighbors(n)) for n in range(3)}
    before_in = {n: sorted(g.in_neighbors(n)) for n in range(3)}
    g.drop_csr_for_test()
    assert not g.has_csr
    g.rebuild_csr()
    assert g.has_csr, "重建必须把两份派生结构写回盘上（空操作的重建也算'答案相同'）"
    assert {n: sorted(g.out_neighbors(n)) for n in range(3)} == before_out
    assert {n: sorted(g.in_neighbors(n)) for n in range(3)} == before_in


def test_dropping_the_csr_keeps_the_answers_and_costs_more_reads(g):
    """**派生结构的最强形式**：删了它，答案不变、取数动作变多、而且不许顺手建回来。

    只断"答案不变"的话，`drop_csr_for_test()` 可以是个空操作（或者只删文件、
    内存里的那份照用），`rebuild_csr()` 也可以是——判据会变成恒真。
    """
    before = {n: (sorted(g.out_neighbors(n)), sorted(g.in_neighbors(n))) for n in range(3)}
    g.drop_csr_for_test()
    assert not g.has_csr, "drop 之后盘上不该还有 CSR"
    snapshot = (g.csr_lookups, g.csr_fallbacks, g.edge_reads)
    after = {n: (sorted(g.out_neighbors(n)), sorted(g.in_neighbors(n))) for n in range(3)}
    assert after == before, "CSR 是派生的：删了它答案不能变"
    assert g.csr_lookups == snapshot[0], "CSR 不在，不该记一次 CSR 查询"
    assert g.csr_fallbacks - snapshot[1] == 6, "6 次查询每次都要退回扫边段"
    assert g.edge_reads - snapshot[2] == 6 * 4, "每次退回都要读全部 4 条边记录"
    assert not g.has_csr, "读路径绝不顺手把 CSR 建回来（那会让这条判据恒真）"


def test_the_rebuilt_csr_is_byte_identical_to_the_sealed_one(g):
    """重建出来的两份 CSR 与封存那份**逐字节相同**——而且等于从边段独立拼出来的那份。

    前一半是"重建可复现"，后一半才是"重建对了"：字节相同只证明两次走的是同一条路。
    """
    sealed = (g.out_path.read_bytes(), g.in_path.read_bytes())
    assert sealed[0] and sealed[1], "封存那份是空的——这条判据就成了比较两个空文件"
    g.drop_csr_for_test()
    assert g.rebuild_csr() == 8
    assert (g.out_path.read_bytes(), g.in_path.read_bytes()) == sealed
    records = g.edge_records()
    nodes = {0, 1, 2}
    expected_out = CSR(nodes, [(edge.src, edge.edge_id) for edge in records])
    expected_in = CSR(nodes, [(edge.dst, edge.edge_id) for edge in records])
    assert g.out_path.read_bytes() == expected_out.to_bytes()
    assert g.in_path.read_bytes() == expected_in.to_bytes()


def test_a_read_after_the_file_shrank_under_it_is_refused(raw, monkeypatch):
    """`fstat` 与真读之间文件被截断（竞态）⇒ 报"外部截断"，**不拿零字节补齐一条假边**。

    定长记录里"大小必须是 17 的整数倍"是**打开时**量的，而字节是**读的时候**拿的：
    两次看的是两个时刻。这条竞态没法靠改文件稳定复现（改了文件，边数也跟着变了），
    所以直接构造一次短读——把 `_read_at` 包一层。
    """
    real = raw._read_at

    def short(start, n_bytes):
        blob = real(start, n_bytes)
        return blob[:-5] if n_bytes == RECORD_BYTES else blob

    monkeypatch.setattr(raw, "_read_at", short)
    with pytest.raises(ValueError, match="外部截断"):
        raw.edge_at(0)
    assert raw.edge_reads == 1, "取数动作计数要在读到坏数据之前就记上（它是一次取数）"


def test_a_half_written_derived_structure_is_not_a_healthy_seal(tmp_path):
    """崩在两次 `os.replace` 之间（只落了一份 CSR）：**两份都算才叫齐**，但不许再加边。

    半份状态是"封存"这一步唯一的中间态。查询要照样对（有哪份用哪份、缺的那份退回
    扫边段）——派生结构从来不是事实来源；但"这一段封存过"的判据要宽（有就按封存算），
    否则追加会让盘上那份 CSR 悄悄过期。
    """
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    for a, b in EDGES:
        s.add_edge(a, b)
    s.seal()
    s.close()
    half = GraphSegment(p)
    half.in_path.unlink()                      # 模拟只落了 .out（崩在第二次 replace 之前）
    half.close()
    again = GraphSegment(p)
    assert not again.has_csr, "只有一份派生结构不算齐全"
    assert again.sealed, "盘上有派生结构就按封存算"
    assert sorted(again.out_neighbors(0)) == [1, 2], "有的那份要照用"
    assert sorted(again.in_neighbors(2)) == [0, 1], "缺的那份退回扫边段"
    with pytest.raises(ValueError, match="封存"):
        again.add_edge(1, 0)
    again.close()


def test_the_csr_is_rebuilt_from_the_edge_segment_file_not_from_memory(g):
    """重建的事实来源是**边段文件**：绕过对象往文件尾加一条记录，重建必须看得见它。

    从内存里那张"端点对 → 边号"表拼一份的实现，重建出来会**少这一条边**——
    而"CSR 能从边段重建"这句话就不成立了（内存表是写路径的便利，不是事实来源）。
    """
    assert g.edge_count == 4
    with open(g.path, "ab") as handle:
        handle.write(RECORD.pack(1, 0, 7))             # 一条新边：1→0，kind=7
    assert g.edge_count == 5, "边数必须来自文件大小"
    assert g.rebuild_csr() == 10
    assert sorted(g.out_neighbors(1)) == [0, 2], "重建出来的出邻接少了刚加进去的那条边"
    assert sorted(g.in_neighbors(0)) == [1, 2]
    assert g.edge_at(4).kind == 7, "边号 4 就是文件里第 5 条记录"
    assert [edge.pair for edge in g.edge_records()][-1] == (1, 0), (
        "记录表也必须来自文件：从内存那张表答会少这一条")
    assert len(g.edge_set) == 5


def test_a_corrupt_csr_is_refused_by_name_and_rebuild_fixes_it(g):
    """坏掉的派生结构**当面报错**（不是当成"这个节点没有邻居"），而且能重建修好。

    "当成没有邻居"是最危险的静默错：空邻接与"真的没有邻居"长得一模一样。
    重建不需要先读那份坏文件，所以这条修得回来。
    """
    g.close()
    again = GraphSegment(g.path)
    again.out_path.write_bytes(b"not a csr at all")
    with pytest.raises(ValueError, match=r"graph\.out") as caught:
        again.out_neighbors(0)
    assert "魔数" in str(caught.value), f"没说是这份文件坏了：{caught.value}"
    assert again.rebuild_csr() == 8
    assert sorted(again.out_neighbors(0)) == [1, 2]
    again.close()
    third = GraphSegment(g.path)                        # 重建结果真的落盘了
    assert sorted(third.out_neighbors(0)) == [1, 2]
    assert sorted(third.in_neighbors(2)) == [0, 1]
    third.close()


def test_the_csr_survives_a_reopen_and_is_still_used(tmp_path):
    """封存之后重开：派生结构还在盘上，查询**还是走它**（不是退回扫边段）。"""
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    for a, b in EDGES:
        s.add_edge(a, b)
    s.seal()
    s.close()
    again = GraphSegment(p)
    assert again.has_csr and again.sealed
    snapshot = (again.csr_lookups, again.csr_fallbacks, again.edge_reads)
    assert sorted(again.out_neighbors(0)) == [1, 2]
    assert again.csr_lookups - snapshot[0] == 1
    assert again.csr_fallbacks == snapshot[1] == 0
    assert again.edge_reads - snapshot[2] == 2
    again.close()


def test_an_empty_segment_seals_into_a_valid_empty_csr(tmp_path):
    """一条边都没有的段也能封存：两份 CSR 是**合法的空索引**（不是"文件不存在"）。

    "空"与"没有"必须分得开：把空 CSR 当成"缺少派生结构"的实现会退回扫边段
    （答案仍然对，但派生结构白建了），而"空文件 = 坏文件"的实现在这里直接报错。
    """
    s = GraphSegment(tmp_path / "empty.edges", create=True)
    assert s.seal() == 0
    assert s.has_csr
    assert s.edge_count == 0
    snapshot = (s.csr_lookups, s.csr_fallbacks)
    assert s.out_neighbors(0) == [] and s.in_neighbors(0) == []
    assert s.csr_lookups - snapshot[0] == 2, "空图也该走 CSR"
    assert s.csr_fallbacks == snapshot[1]
    s.close()


def test_adding_an_edge_after_sealing_is_refused(g):
    """封存之后不许再加边：盘上的 CSR 会与边段不再相符，而那种不一致**不报错**。"""
    with pytest.raises(ValueError, match="封存"):
        g.add_edge(1, 0)
    assert g.edge_count == 4


def test_a_reopened_sealed_segment_also_refuses_new_edges(tmp_path):
    """重开之后"这一段封存过"同样要认出来（判据：盘上有派生结构）。"""
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.seal()
    s.close()
    again = GraphSegment(p)
    assert again.sealed
    with pytest.raises(ValueError, match="封存"):
        again.add_edge(1, 0)
    again.close()


def test_an_unsealed_segment_still_takes_edges_after_a_reopen(tmp_path):
    """没封存的段重开之后**照样能加边**（别把"封存过"认成"打开过"）。"""
    p = tmp_path / "grow.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.close()
    again = GraphSegment(p)
    assert not again.sealed and not again.has_csr
    assert again.add_edge(1, 2) == 1
    assert again.out_neighbors(1) == [2]
    again.close()


# ================================================================ 类型校验与生命周期

@pytest.mark.parametrize("bad", [None, True, False, 1.0, "0", (0,)])
def test_a_node_that_is_not_an_int_is_refused(tmp_path, bad):
    """节点号必须是整数：`None` 先判、`bool` 单独挡、字符串/浮点一律拒。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    with pytest.raises(ValueError, match="必须是整数|不能是 None"):
        s.add_edge(bad, 1)
    with pytest.raises(ValueError, match="必须是整数|不能是 None"):
        s.add_edge(0, bad)
    with pytest.raises(ValueError, match="必须是整数|不能是 None"):
        s.out_neighbors(bad)
    assert s.edge_count == 0
    s.close()


@pytest.mark.parametrize("bad", [-1, 256, 1000])
def test_a_kind_outside_the_u8_range_is_refused(tmp_path, bad):
    """`kind` 是 u8（0…255）：越界当场报，不静默截成低 8 位。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    with pytest.raises(ValueError, match="kind"):
        s.add_edge(0, 1, kind=bad)
    assert s.edge_count == 0
    s.close()


def test_the_edge_kind_survives_a_round_trip_and_a_reopen(tmp_path):
    """`kind` 真的存进了记录里：换个 kind 重开之后还读得回来。"""
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1, kind=3)
    s.add_edge(0, 2, kind=0)
    assert [edge.kind for edge in s.edge_records()] == [3, 0]
    s.seal()
    s.close()
    again = GraphSegment(p)
    assert [edge.kind for edge in again.edge_records()] == [3, 0]
    assert again.edge_at(0).kind == 3
    again.close()


def test_an_edge_id_out_of_range_is_refused(tmp_path):
    """边号越界**当场报**（不回绕到别的一条边上去）。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    s.add_edge(0, 1)
    with pytest.raises(IndexError, match="边号越界"):
        s.edge_at(1)
    with pytest.raises(IndexError, match="边号越界"):
        s.edge_at(-1)
    with pytest.raises(ValueError, match="必须是整数"):
        s.edge_at(True)
    s.close()


def test_the_files_layout_matches_the_segment_kind_registry(tmp_path):
    """三份文件的路径只用 `segment_kind` 拼一次：`<名字>.edges` / `.out` / `.in`。"""
    s = GraphSegment(tmp_path / "seg-0001.edges", create=True)
    assert s.path.name == "seg-0001.edges"
    assert s.out_path.name == "seg-0001.out"
    assert s.in_path.name == "seg-0001.in"
    assert s.out_path.parent == s.in_path.parent == s.path.parent
    s.close()


def test_close_is_idempotent_and_use_after_close_is_refused(tmp_path):
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.close()
    s.close()                                          # 幂等
    with pytest.raises(ValueError, match="已关闭"):
        s.add_edge(1, 2)
    with pytest.raises(ValueError, match="已关闭"):
        s.edge_count
    again = GraphSegment(p)
    assert again.edge_count == 1
    again.close()


def test_the_context_manager_closes_the_segment(tmp_path):
    """`with` 出来的段在退出时已经落盘并关闭（与行段同一个协议）。"""
    with GraphSegment(tmp_path / "graph.edges", create=True) as s:
        s.add_edge(0, 1)
    with pytest.raises(ValueError, match="已关闭"):
        s.add_edge(1, 2)
    again = GraphSegment(tmp_path / "graph.edges")
    assert again.edge_count == 1, "退出 with 时没落盘"
    again.close()


# ================================================================ CSR 本体的直接用例
# `CSR` 是被 `GraphSegment` 调用的，但下面这些路（坏文件、越界节点、拷贝语义）
# 走不到图段那一层，只能直接测——"没被调用的代码要有直接用例"。

def test_csr_looks_up_only_the_entries_of_that_node():
    """条目按 (节点, 边号) 排好；查一个节点只拿它自己的条目。"""
    csr = CSR([0, 1, 2], [(1, 7), (0, 9), (1, 3), (2, 5)])   # 入参乱序
    assert csr.of(0) == [9]
    assert csr.of(1) == [3, 7], "同一个节点的条目要按边号升序"
    assert csr.of(2) == [5]
    assert csr.of(3) == [] and csr.of(-1) == []
    assert len(csr) == 3 and csr.n_entries == 4
    assert csr.node_ids == [0, 1, 2] and csr.offsets == [0, 1, 3, 4]


def test_csr_refuses_an_entry_whose_node_is_not_declared():
    """条目引用了没声明的节点 ⇒ **当场报错**。

    计划样例把这种条目留在数组里、而 offsets 又数不到它，于是那条边**静默**
    从邻接里消失（边段里还在，谁都查不到）。
    """
    with pytest.raises(ValueError, match="没声明"):
        CSR([0], [(1, 5)])
    with pytest.raises(ValueError, match="没声明"):
        CSR([], [(0, 0)])


def test_csr_refuses_the_same_edge_twice_under_one_node():
    """同一条边在一个节点下出现两次 ⇒ 报错（邻接里它会被数成两条边）。"""
    with pytest.raises(ValueError, match="出现了两次"):
        CSR([0], [(0, 1), (0, 1)])


def test_csr_refuses_a_malformed_entry():
    """条目必须是恰好两个元素的元组：字符串会被逐字符拆开，那不叫一条条目。"""
    with pytest.raises(ValueError, match="两个元素"):
        CSR([0], [(0, 1, 2)])
    with pytest.raises(ValueError, match="逐字符"):
        CSR([0], ["ab"])
    with pytest.raises(ValueError, match="必须是整数"):
        CSR([0], [("ab", 1)])


def test_the_returned_entries_are_a_copy():
    """`of()` 返回副本：调用方改它不能改到索引本身。"""
    csr = CSR([0], [(0, 1), (0, 2)])
    got = csr.of(0)
    got.clear()
    got.append(99)
    assert csr.of(0) == [1, 2]


def test_csr_round_trips_through_bytes():
    """编解码往返：逐节点条目相同，且**同一份边集编出同一串字节**。"""
    csr = CSR([0, 1, 2], [(1, 7), (0, 9), (1, 3), (2, 5)])
    again = CSR.from_bytes(csr.to_bytes())
    assert again.node_ids == csr.node_ids
    assert again.offsets == csr.offsets
    for node in (0, 1, 2, 3):
        assert again.of(node) == csr.of(node)
    shuffled = CSR([2, 0, 1], [(2, 5), (1, 3), (0, 9), (1, 7)])
    assert shuffled.to_bytes() == csr.to_bytes(), "入参顺序不同的同一份边集要编出同样的字节"


def test_csr_refuses_a_truncated_or_foreign_file():
    """截断的、魔数不对的字节都**当场报错**。

    "解不出来就当空索引"是最坏的兜底：空索引与"这个节点没有邻居"长得一样。
    """
    csr = CSR([0, 1], [(0, 1), (1, 2)])
    blob = csr.to_bytes()
    with pytest.raises(ValueError, match="截断"):
        CSR.from_bytes(blob[:-1])
    with pytest.raises(ValueError, match="魔数"):
        CSR.from_bytes(b"XXXX" + blob[4:])
    with pytest.raises(ValueError, match="不完整"):
        CSR.from_bytes(blob[:6])
    with pytest.raises(ValueError, match="字节"):
        CSR.from_bytes("不是字节")


def _csr_blob(nodes, entries, offsets) -> bytes:
    """按 `csr.py` 的文件格式手工拼一份字节——伪造坏文件用（**不经过 `CSR`**）。"""
    return (struct.pack("<4sII", b"CSR1", len(nodes), len(entries))
            + b"".join(struct.pack("<q", n) for n in nodes)
            + b"".join(struct.pack("<q", e) for e in entries)
            + b"".join(struct.pack("<q", o) for o in offsets))


@pytest.mark.parametrize("nodes, entries, offsets, message", [
    ([0, 1, 2], [1, 2], [0, 2, 1, 2], "不单调"),     # 偏移倒退：二分查找会取到错的一段
    ([0], [1], [0, 0], "末项"),                     # 偏移没数到全部条目
    ([0, 1], [1], [0, 1, 2], "末项"),               # 偏移数多了（条目只有 1 条）
    ([1, 1], [1, 2], [0, 1, 2], "严格升序"),         # 节点号重复：二分查找取错段
    ([0], [3, 1], [0, 2], "升序"),                  # 同一节点下边号乱序：重建不可复现
])
def test_csr_refuses_a_file_whose_offsets_do_not_add_up(nodes, entries, offsets, message):
    """一份结构不自洽的 CSR 文件 ⇒ 拒绝（不返回一个"能用一半"的索引）。

    五种坏法各有一条：偏移倒退、偏移少算、偏移多算、节点号不升序、同一节点下边号乱序。
    报的都是"这份派生结构坏了"，而不是**静默**给出一个少几条边的邻接。
    """
    with pytest.raises(ValueError, match=message) as caught:
        CSR.from_bytes(_csr_blob(nodes, entries, offsets))
    assert "CSR" in str(caught.value), f"报错里没说是 CSR：{caught.value}"


def test_csr_refuses_a_negative_edge_id():
    """负的边号不是"边号"：边号从 0 起，负数是算错了——当场报，别让它去索引数组尾部。"""
    with pytest.raises(ValueError, match="负数"):
        CSR([0], [(0, -1)])
    with pytest.raises(ValueError, match="负数"):
        CSR.from_bytes(_csr_blob([0], [-1], [0, 1]))


def test_a_good_hand_built_blob_loads():
    """上面那份手工拼的字节在**结构自洽**时要能正常解出来。

    没有这一条，`_csr_blob` 写错了（比如字段顺序拼反）会让上面五条"拒绝"的用例
    全部因为另一个原因红——那种红看起来一样，却不是这条判据在起作用。
    """
    csr = CSR.from_bytes(_csr_blob([0, 1], [7, 8], [0, 1, 2]))
    assert csr.of(0) == [7] and csr.of(1) == [8]
    assert csr.to_bytes() == _csr_blob([0, 1], [7, 8], [0, 1, 2])
