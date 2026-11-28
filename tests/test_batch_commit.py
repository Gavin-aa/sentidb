# tests/test_batch_commit.py
"""批提交与缓存失效时机（spec §4.6 / §4.6.1 / §4.6.2）——**Task 17 的判据**。

## 这个文件治的是什么

`put` / `put_edge` 原来都是**每条一次提交**，而真库是 **7410 条实体 + 4115 条边**
⇒ **11525 笔 `commit.json`**（实测 337.4 秒）。比 fsync 更严重的是第二条：
`_append_bytes` 每追加一行就把对应的缓存置 `None`，于是**每条边**都要重读一遍整张
节点映射表、**每个实体**都要重读一遍向量身份表 ⇒ `put_edge` 是 `O(E×N)`。
实测（`scripts/measure_line5_task17_node_map.py`，改之前）：N 条边 ⇒ 节点表
**reads = 2N**、**lines ≈ 2N²**（N 每翻倍涨 4.01 倍——平方项被直接量出来了）。

## 判据为什么不靠计时

CI 上计时不稳，而且"快了一点"对一个仍然是 `O(E×N)` 的实现也可能成立——那是典型的
"错误实现也能满足的断言"。所以这里断的是**读了几次盘**（真的读盘建表才算，命中缓存
不算），以及**提交点被替换了几次**（`os.replace` 到 `commit.json` 的那些调用）。

## 一条判据必须能杀掉一个具体的错实现（否则它是空转的）

| 判据 | 它杀掉的错实现 |
|---|---|
| 一批之内 reads 不随 N 增长、lines 与 N 成线性 | "加个 LRU" / "把常数改小"（斜率不变） |
| N 个实体 + M 条边 ⇒ 提交点只换**一次** | "循环调 `put`"（每条一次提交，数据照样对） |
| 只批实体 ⇒ 计数是 `1 + M` | "只批了一半"（⚠️ spec §4.6.1 原话） |
| 同一身份一批里写两次 ⇒ 行段/向量各恰好一行活行、只分配一个节点号 | "缓存只看已提交状态"（**性能对了、不变量破了**） |
| 批中途失败 ⇒ 提交点没换、索引里一条都不留 | "写完就提交、失败只回滚后半段" |

**反向的一条也要有**：`test_the_commit_counter_would_see_a_one_by_one_writer` 用
同一个夹具逐条写一遍，证明这台计数器**看得见** `N + M` 次——不然"计数 == 1"可能
只是计数器坏了。
"""
import json
import os
import struct
from pathlib import Path

import pytest

from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import (COMMITS_LOG, COMMIT_MANIFEST, EDGE_SUFFIX, NODE_FILE,
                                ROW_PROJECTION,
                                ROW_SUFFIX, VECTOR_DEAD, VECTOR_IDS, VECTOR_PROJECTION,
                                VERSIONS_BY_KEY, VERSIONS_LOG, EdgeOp, MultiModelStore,
                                PutOp, RowOp)
from sentidb.relational import loader
from sentidb.storage.graph_segment import GraphSegment

#: `versions.log` 的字节契约（spec-1 §6.2 第 2 条）：17 B、`<BQII`、无头。
#: 判据这一侧照约定再写一遍是刻意的——它断的就是"盘上那几个字节怎么切"。
VERSION_REC = struct.Struct("<BQII")


def _versions_log_rows(blob):
    """`versions.log` 的字节 → `[(kind 码, seq, start_row, n_rows)]`（与文件同序）。"""
    assert len(blob) % VERSION_REC.size == 0, f"残尾 {len(blob) % VERSION_REC.size} 字节"
    return [VERSION_REC.unpack_from(blob, offset)
            for offset in range(0, len(blob), VERSION_REC.size)]


def _versions_by_key_rows(blob):
    """`versions-by-key.tsv` 的字节 → `[(kind, key, seq, start_row, n_rows)]`（与文件同序）。"""
    rows = []
    for line in blob.decode("utf-8").splitlines():
        kind, key, start_row, n_rows, seq = line.split("\t")
        rows.append((kind, key, int(seq), int(start_row), int(n_rows)))
    return rows


def user(index: int) -> EntityKey:
    """第 `index` 个用户（真数据的 `user_id` 是 32 位 hex，夹具照那个形状造）。"""
    return EntityKey("user", f"{index:032x}")


def answer(index: int) -> EntityKey:
    return EntityKey("answer", index)


def row_of(index: int) -> dict:
    return {"body_text": f"正文 {index}", "voteup_count": index}


@pytest.fixture
def store(tmp_path):
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    yield s
    s.close()


# ================================================================ 仪器

class _ReadCounter:
    """数"**真的读盘并解析整张表**"的次数与行数。

    口径与 `scripts/measure_line5_task17_node_map.py` **逐字相同**（两边读的是同一件事，
    数错一边就会得出相反的结论）：

    * `node_reads` / `node_lines`：`_node_map()` 在 `self._nodes is None` 那一支上
      真的读 `nodes.map` 并解析整张表的次数、以及那些读各自解析的行数之和；
    * `vec_reads` / `vec_lines`：`_committed_vector_records()` 同理（它是 `vectors.ids`
      的**唯一解析者**；`_committed_vector_ids()` 由它派生）⇒ 只挂这一个钩子，"写路径
      真的读并解析了整张 ids"就数得到。**不许挂 `_committed_vector_ids`**：T-d 之后
      `_append_vector` 的行号改读 records，挂 ids 的计数器会对写路径**致盲**（磁盘上真的
      每项重读一遍，读数却只剩 `vector_live_rows()` 那一次）。

    **命中缓存的调用不算**（它不花代价，算进去会让读数虚高），而 `lines` 数的是
    "每次读时文件行数"之和、不是"最后一次的行数"——后者才是平方项藏身的地方。
    """

    def __init__(self) -> None:
        self.node_reads = 0
        self.node_lines = 0
        self.vec_reads = 0
        self.vec_lines = 0

    def attach(self, monkeypatch) -> "_ReadCounter":
        original_node = MultiModelStore._node_map
        original_vector = MultiModelStore._committed_vector_records
        counter = self

        def counting_node_map(self_):
            if self_._nodes is None:
                counter.node_reads += 1
                path = self_.path / NODE_FILE
                if path.is_file():
                    counter.node_lines += sum(1 for _ in path.open(encoding="utf-8"))
            return original_node(self_)

        def counting_vector_records(self_):
            if self_._vector_ids is None:
                counter.vec_reads += 1
                path = self_.path / VECTOR_IDS
                if path.is_file():
                    counter.vec_lines += sum(1 for _ in path.open(encoding="utf-8"))
            return original_vector(self_)

        monkeypatch.setattr(MultiModelStore, "_node_map", counting_node_map)
        monkeypatch.setattr(MultiModelStore, "_committed_vector_records",
                            counting_vector_records)
        return self


class _CommitCounter:
    """数**提交点被替换了几次**：`os.replace` 指向 `commit.json` 的那些调用。

    口径是 `os.replace` 而不是"`_write_commit` 被调了几次"：前者是**盘上真的换了**。
    `commit.json.tmp` 那一步不算——临时文件写多少遍都不改变"哪些字节算数"。
    """

    def __init__(self) -> None:
        self.count = 0

    def attach(self, monkeypatch) -> "_CommitCounter":
        original = os.replace
        counter = self

        def counting_replace(src, dst, *args, **kwargs):
            if str(dst).endswith(COMMIT_MANIFEST):
                counter.count += 1
            return original(src, dst, *args, **kwargs)

        monkeypatch.setattr(os, "replace", counting_replace)
        return self


def _commit_bytes(store) -> bytes:
    """提交点的字节。**它是"哪一批算数"的唯一真值**：回滚之后必须逐字节相同。"""
    return (store.path / COMMIT_MANIFEST).read_bytes()


def _ids_without_born_seq(blob: bytes) -> bytes:
    """`vectors.ids` **去掉 `born_seq` 之后**的字节。

    批提交 N 个实体共用**一个** `seq`（spec-1 §2.2 的 D-1），逐条写是 N 个 `seq`
    ⇒ 身份表不再逐字节相同，而那**不是**"批是另一条写路径"的证据。去掉这个键之后
    必须逐字节相同；号的形状（全库一个 vs 每笔一个）在调用处单独断。
    """
    out = bytearray()
    for line in blob.decode("utf-8").splitlines():
        if not line:
            continue
        row = json.loads(line)
        row.pop("born_seq")
        out += (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    return bytes(out)


def _node_lines(store) -> list[str]:
    return [line for line in (store.path / NODE_FILE).read_text(
        encoding="utf-8").splitlines() if line.strip()]


def _edges(count: int, offset: int = 0) -> list:
    """`count` 条边，**端点每次都用新的**（反复用同一对端点会命中缓存，读数假性变小）。"""
    return [EdgeOp("follow", user(offset + 2 * i), user(offset + 2 * i + 1))
            for i in range(count)]


# ================================================================ Step 1：读盘次数（不靠计时）

def test_the_node_map_is_read_a_constant_number_of_times_per_batch(tmp_path, monkeypatch):
    """**一批之内** E 条边 ⇒ 节点表 reads 不随 E 增长、lines 与 E 成线性。

    改之前（同一台机器、同一份夹具形状）：E=25/100 ⇒ reads **50/200**、
    lines **1225/19900**——reads 是 2E、lines 是 2E²，**平方项**。
    改之后：reads 是一个小常数（这里是 2：批里第一次读 + 提交之后读一次），
    lines ≤ 4E。

    **两条一起断**：只断 reads 的话，一个"什么都不写"的实现（reads=0）也全绿；
    只断 lines 的话，"把常数改小"的实现（比如每条边只读一次）也过得去。
    """
    readings = {}
    for count in (25, 100):
        # **每一次都用一个新的 `MonkeyPatch` 上下文**：包在类上的计数器会**叠起来**
        # （第二次 attach 时 `original` 已经是第一个计数器了），于是第一个计数器会把
        # 第二个库的读也数进去——那正好会把"reads 不随 E 增长"这条判据读反。
        with pytest.MonkeyPatch.context() as patch:
            s = MultiModelStore(tmp_path / f"mm{count}")
            s.create()
            counter = _ReadCounter().attach(patch)
            s.put_many(_edges(count))
            assert s.node_count() == 2 * count, "夹具前提：这 2E 个端点真的进了映射表"
            assert s.edge_count("follow") == count
            assert s.verify().ok, f"批提交之后库不干净：{s.verify()}"
            readings[count] = counter
            s.close()

    assert readings[25].node_reads == readings[100].node_reads, (
        f"一批之内 reads 随 E 增长了：E=25 ⇒ {readings[25].node_reads}、"
        f"E=100 ⇒ {readings[100].node_reads}（改之前是 50 与 200）")
    assert readings[100].node_reads <= 2, (
        f"一批 100 条边读了 {readings[100].node_reads} 次节点表——常数该是 2 以内")
    for count, counter in readings.items():
        assert counter.node_lines <= 4 * count, (
            f"E={count} 时解析了 {counter.node_lines} 行——改之前是 ≈2E²="
            f"{2 * count * count}，改之后该与 E 成线性")


def test_the_vector_id_table_is_read_a_constant_number_of_times_per_batch(tmp_path, monkeypatch):
    """**一批之内** N 个实体 ⇒ 向量身份表 reads 不随 N 增长（spec §4.6.2 的"实测一"）。

    改之前：N 次 `put` ⇒ **N 次调用、N 次读盘**（20→20、50→50）——`_append_vector`
    在追加**之前**要读 `vector_live_rows()` 才知道"原来那一行"是谁，而上一次追加
    已经把缓存清掉了。
    """
    readings = {}
    for count in (20, 50):
        with pytest.MonkeyPatch.context() as patch:
            s = MultiModelStore(tmp_path / f"mm{count}")
            s.create()
            counter = _ReadCounter().attach(patch)
            s.put_many([PutOp(answer(i), row_of(i), [float(i), 1.0]) for i in range(count)])
            assert s.vector_rows == count, "夹具前提：这 N 条向量真的写进去了"
            assert len(s.vector_live_rows()) == count
            assert s.verify().fully_verified, f"批提交之后库不完整：{s.verify()}"
            readings[count] = counter
            s.close()

    assert readings[20].vec_reads == readings[50].vec_reads, (
        f"一批之内 reads 随 N 增长了：N=20 ⇒ {readings[20].vec_reads}、"
        f"N=50 ⇒ {readings[50].vec_reads}（改之前是 20 与 50）")
    assert readings[50].vec_reads <= 2, (
        f"一批 50 个实体读了 {readings[50].vec_reads} 次向量身份表")
    for count, counter in readings.items():
        assert counter.vec_lines <= 4 * count, (
            f"N={count} 时解析了 {counter.vec_lines} 行向量身份表")


def test_the_node_delta_serves_allocation_only(store):
    """spec §4.6.2 的裁定里那一处**不同**：`_nodes` 的增量只服务**分配**。

    两半必须在同一个现场里都看得见（这也是唯一能观察"事务中途"的位置）：

    * `_node_for` **先查增量** ⇒ 同一身份在一批里出现两次只分配**一个**号；
    * `node_of` / `node_count` 的口径仍然是"**已提交**"（docstring 那句
      "没出现过（或还没提交）⇒ `None`"）——增量**不进**读侧。

    另一半（`_vector_ids` 的增量**必须**对读侧可见）在
    `test_a_second_write_of_one_identity_in_a_batch_keeps_exactly_one_live_row_and_vector`
    里：那一半破了是 I-MODEL 的缺口，这一半破了是**两个节点号**。
    """
    store._begin()
    try:
        first = store._node_for(user(0))
        second = store._node_for(user(0))
        assert (first, second) == (0, 0), "同一身份在一批里出现两次 ⇒ 只分配一个节点号"
        assert store._pending_node_keys == {user(0): 0}
        assert store.node_of(user(0)) is None, (
            "未提交的号对读侧不可见——`node_of` 的口径是『还没提交 ⇒ None』")
        assert store.node_count() == 0, "映射表读的是提交点那一段，本批的行还没提交"
        assert _node_lines(store) == [json.dumps({"node": 0, "kind": "user",
                                                  "src_id": user(0).src_id},
                                                 ensure_ascii=False)], (
            "字节真的写下去了（否则这条用例证明不了『写了但读侧看不见』）")
    finally:
        store._rollback()
    assert store.node_of(user(0)) is None and store.nodes_next == 0, "回滚要把增量一起清掉"


# ================================================================ Step 2：缓存失效时机

def test_a_batch_allocates_one_node_number_per_identity(store):
    """三条边、三个身份 ⇒ **三个**节点号（不是六个）。

    去掉"追加就失效"之后，只看缓存会给同一个身份分配第二个号，而**节点号是身份、
    重复即损坏**（`_node_map` 自己就会把"节点号出现了两次"报成 problems）——
    所以"先查增量"这一步不是优化，是正确性的必要条件。
    """
    a, b, c = user(0), user(1), user(2)
    store.put_many([EdgeOp("follow", a, b), EdgeOp("follow", a, c), EdgeOp("follow", b, c)])
    nodes = [store.node_of(a), store.node_of(b), store.node_of(c)]
    assert sorted(nodes) == [0, 1, 2], f"三个身份该拿到三个号：{nodes}"
    assert len(_node_lines(store)) == 3, (
        f"映射表里该只有 3 行（一条身份一行）：{_node_lines(store)}")
    report = store.verify()
    assert report.ok and report.structural == (), f"映射表自己报出了问题：{report}"
    assert store.key_of(store.node_of(a)) == a, "反查也要对得上"


def test_a_committed_batch_is_visible_to_the_next_one(store):
    """**不能变脏**：提交点换了之后，下一批取同一个身份必须拿到**同一个号**。

    只断"一批之内只分配一个号"是**恒真**的：一个"永不失效、永远用旧缓存"的实现
    照样让那一批绿——而它在第二批会给同一个身份发第二个号。
    """
    a, b, c = user(0), user(1), user(2)
    store.put_many([EdgeOp("follow", a, b)])
    before = store.node_of(a)
    store.put_many([EdgeOp("follow", b, c)])
    assert store.node_of(a) == before, "提交之后再取同一个身份，号必须不变"
    assert store.nodes_next == 3 and store.node_count() == 3
    assert store.verify().ok, store.verify()


def test_a_rolled_back_batch_leaves_no_node_numbers_visible(store):
    """**rollback 之后，未提交的那些节点号必须不可见**（增量表跟着回滚清掉）。

    只看"提交之后号不变"那一半是恒真的：一个"永不失效、永远用旧缓存"的实现
    会让一批**失败**的边留下的号继续可见——而那个号在盘上根本不存在
    （`nodes.map` 被截回提交点了），`key_of` 当场报"不在 nodes.map 里"。
    """
    a, b = user(0), user(1)
    with pytest.raises(RuntimeError, match="_fail_after='node'"):
        store.put_many([EdgeOp("follow", a, b, fail_after="node")])
    assert store.node_of(a) is None and store.node_of(b) is None
    assert store.nodes_next == 0 and store.node_count() == 0
    assert _node_lines(store) == [], "回滚之后映射表里不该有这一批的行"
    assert store.orphan_tail_bytes() == 0
    assert store.verify().ok, store.verify()
    # 下一批**从 0 重新开始分配**（"回滚之后那个号不可见"的正面读数）。
    # ⚠️ 第二批判意用**不同的身份**（b、c，不是 a、b）：用同一对身份的话，
    # 一个"回滚没清增量表"的实现会从残留的增量里拿到**同样的两个号**（a=0、b=1），
    # 于是这条判据对它**恒真**——而残留的号属于一次从没提交过的分配。
    store.put_many([EdgeOp("follow", b, user(2))])
    assert (store.node_of(b), store.node_of(user(2))) == (0, 1), (
        "回滚之后号必须重新从 0 分配：残留增量会让 b 拿到 1（那是一次没提交过的分配的号）")
    assert store.node_of(a) is None, "a 只出现在那一批失败的边里，它不该有任何号"
    assert store.node_count() == 2


def test_the_reader_only_sees_the_commit_point(store):
    """**读取入口只有提交点**（模块 docstring 那句话）：超出提交点的字节不算数。

    注入：事务在飞、缓存还是空的，绕过 `_append_vector` **直接**往 `vectors.ids` /
    `nodes.map` 追加一行——读侧必须**看不见**它。

    看得见的话，缓存里就含了"本批的未提交行"，而**行号会与"已提交行数"错位一格**：
    错位的行读出来是**别人的向量**。这正是 `_committed_lines` 存在的理由，
    也是"增量表不是优化、是正确性的必要条件"那句话的另一面。
    """
    store._begin()
    try:
        store._append_bytes(
            VECTOR_IDS, json.dumps({"kind": "answer", "src_id": 1}).encode("utf-8") + b"\n")
        store._append_bytes(
            NODE_FILE, json.dumps({"node": 0, "kind": "user", "src_id": user(0).src_id},
                                  ensure_ascii=False).encode("utf-8") + b"\n")
        assert store._committed_vector_ids() == [], "读侧看见了没提交的向量身份行"
        assert store._node_map().forward == {}, "读侧看见了没提交的节点行"
        assert store.vector_rows == 0 and store.node_count() == 0
    finally:
        store._rollback()
    assert store.orphan_tail_bytes() == 0
    assert store.vector_rows == 0 and store.node_count() == 0


def test_a_second_write_of_one_identity_in_a_batch_keeps_exactly_one_live_row_and_vector(store):
    """**同一身份在一批里写两次** ⇒ 提交后行段一行活行、向量一行活行、索引一条。

    这是 spec §4.6.2 合成的那一条（比三条分开更强，也更难被绕过）——三个投影上
    其实是同一件事：**这一批自己写过的东西，这一批自己要看得见**。

    * 向量那一侧：`vector_live_rows()` 看不见本批刚追加的行 ⇒ `old` 为 `None`
      ⇒ 不记死 ⇒ **两行活行**（违反 I-MODEL 的"恰好一行"）；
    * 行那一侧：主键索引在**提交之后**才写（G114 的裁定）⇒ `_row_ids_of` 走索引时
      看不见本批刚追加的行 ⇒ 不记死 ⇒ **两行活行**，而按主键查会拿到**旧的那条**。

    这个文件的 `test_a_second_put_keeps_exactly_one_live_vector_row_and_the_new_value`
    断的是同一个形状（两次 `put`）——**同一个断言、不同的粒度**。
    """
    key = answer(1)
    store.put_many([PutOp(key, {"body_text": "改之前", "voteup_count": 1}, [0.1, 0.2]),
                    PutOp(key, {"body_text": "改过", "voteup_count": 2}, [0.9, 0.8])])

    assert (store.vector_rows, len(store.vector_live_rows())) == (2, 1), (
        "换一条向量应该『追加一行 + 把旧行记死』：总行数 2、活行 1")
    assert store.get_vector(key) == pytest.approx([0.9, 0.8])
    assert [row for _k, row in store.all_rows("answer")] == [
        {"src_id": 1, "body_text": "改过", "voteup_count": 2}], (
        "行段里该恰好一行活行，而且拿到的是**第二次**那条")
    assert store.rows_in("answer") == 2, "行号空间里有 2 行（第一行记了墓碑）"
    assert store.index_entries("answer", "src_id") == 1, (
        "索引里该只有一条：两条的话按主键查会拿到旧的那条（一个静默的错答案）")
    assert [row for _key, row in store.scan_index("answer", "voteup_count", 0, None)] == [
        {"src_id": 1, "body_text": "改过", "voteup_count": 2}]
    report = store.verify()
    assert report.ok and report.structural == () and report.fully_verified, report


def test_one_identity_written_twice_with_an_edge_in_the_same_batch(store):
    """三个投影在**同一个批**里一起验：重复身份 + 一条边（节点号也只有一个）。

    分开写三条用例的话，一个"只修了向量那一侧"的实现会在行那一侧悄悄过掉。
    """
    a, b = user(0), user(1)
    store.put_many([PutOp(a, {"name": "A"}, None),
                    EdgeOp("follow", a, b),
                    PutOp(a, {"name": "A 改过"}, None)])
    assert store.get_row(a)["name"] == "A 改过"
    assert len(store.all_rows("user")) == 1, "同一个身份只该有一行活行"
    assert store.index_entries("user", "src_id") == 1
    assert store.node_count() == 2 and store.edge_count("follow") == 1
    report = store.verify()
    # 这个库一条向量都没有（user 不可向量化）⇒ `unverified` 里有 `vector` 是**实话**：
    # "我没发现问题，但我没有全验"（G111 裁定三：`ok` 与 `fully_verified` 是两句话）。
    assert report.ok and report.unverified == (VECTOR_PROJECTION,), report


# ================================================================ Step 3：put_many

def test_a_batch_of_entities_and_edges_replaces_the_commit_point_exactly_once(store, monkeypatch):
    """**一批之内 N 个实体 + M 条边 ⇒ 提交点只换一次**（spec §4.6.1 的判据原话）。

    ⚠️ **这个批里必须同时有边**：只放实体的批会让"半批"的实现照样全绿
    （真库的提交点成本有**两半**，而 `O(E×N)` 的现场恰在边那条路上）。

    I-MODEL 的读数（Task 9 那套）也要一起给：N 个实体每个的投影都在。
    """
    counter = _CommitCounter().attach(monkeypatch)
    entities, edges = 12, 5
    ops = [PutOp(answer(i), row_of(i), [float(i), 1.0]) for i in range(entities)]
    ops += [RowOp(user(100 + i), {"name": f"U{i}"}) for i in range(2)]   # 裁定① 的入口
    ops += _edges(edges, offset=200)
    ids = store.put_many(ops)

    assert counter.count == 1, (
        f"一批 {len(ops)} 项换了 {counter.count} 次提交点——这个数该是 1")
    assert len(ids) == len(ops), "返回的号要按操作的顺序、一项一个"

    report = store.verify()
    assert report.ok and report.fully_verified and report.gaps == (), report
    assert report.hits(ROW_PROJECTION) == entities + 2
    assert report.hits(VECTOR_PROJECTION) == entities
    for i in range(entities):
        one = store.verify(answer(i))
        assert one.ok and one.fully_verified, f"answer:{i} 的投影不全：{one}"
        assert store.get_vector(answer(i)) == pytest.approx([float(i), 1.0])
    assert store.edge_count("follow") == edges
    assert store.node_count() == 2 * edges, (
        "只有边上的端点进映射表：两个只有行的用户不在图里，不该有节点号")


def test_the_commit_counter_would_see_a_one_by_one_writer(store, monkeypatch):
    """**反向的一条**：同一台计数器对"逐条写"必须看得见 `N + M` 次。

    没有这一条，"计数 == 1"可能只是计数器坏了（G105 那类空转断言）。
    顺带把 spec §4.6.1 的 ⚠️ 量出来：**只批实体**时计数是 `1 + M`——
    这就是"半批"的可观测形式。
    """
    entities, edges = 6, 4
    one_by_one = _CommitCounter().attach(monkeypatch)
    for i in range(entities):
        store.put(answer(i), row=row_of(i), vector=[float(i), 1.0])
    for op in _edges(edges, offset=300):
        store.put_edge(op.relation, op.src, op.dst)
    assert one_by_one.count == entities + edges, (
        f"逐条写该换 {entities + edges} 次提交点，数到 {one_by_one.count}")

    half = MultiModelStore(store.path.parent / "half")
    half.create()
    half_counter = _CommitCounter().attach(monkeypatch)
    half.put_many([PutOp(answer(i), row_of(i), [float(i), 1.0]) for i in range(entities)])
    for op in _edges(edges, offset=300):
        half.put_edge(op.relation, op.src, op.dst)
    assert half_counter.count == 1 + edges, (
        f"只批实体该是 1 + {edges} 次（边那一半照旧每条一次），数到 {half_counter.count}")
    half.close()


def test_an_empty_batch_replaces_no_commit_point(store, monkeypatch):
    """空批 ⇒ 一次提交都不换（返回 `[]`）。

    换一次"什么都不换"的提交点会白白写一次 `commit.json`，还会让"提交次数"这个
    读数虚高一条——而那个读数正是本 Task 的判据之一。
    """
    counter = _CommitCounter().attach(monkeypatch)
    assert store.put_many([]) == []
    assert counter.count == 0
    assert store.verify().ok


def test_a_bad_operation_in_the_middle_of_a_batch_leaves_none_of_them(store, monkeypatch):
    """**中途失败 ⇒ N 个实体全不在**（不是"前 k 个进了"）。

    夹具前提要真的成立：坏输入炸在第 k 项时，**前 k-1 项已经写下去的字节是真的**——
    所以这里在 `_rollback` 上包一层，把"回滚那一刻这一笔写了哪些文件"记下来。
    没有这一步，"全不在"对一个"根本还没开始写就报错"的实现也恒真。

    索引那一侧同样要断（G114 的边界）：**批中途失败 ⇒ 提交点没换、且索引里
    查不到那一批的任何一条**。
    """
    counter = _CommitCounter().attach(monkeypatch)
    before = _commit_bytes(store)
    ops = [PutOp(answer(i), row_of(i), [float(i), 1.0]) for i in range(3)]
    ops.append(PutOp(answer(3), "这不是 dict", [3.0, 1.0]))          # 第 4 项必被拒
    ops += [PutOp(answer(4), row_of(4), [4.0, 1.0])]

    written_at_rollback: dict = {}
    real_rollback = store._rollback

    def spy():
        written_at_rollback.update(store._pending)
        return real_rollback()

    monkeypatch.setattr(store, "_rollback", spy)
    with pytest.raises(ValueError, match="put 的 row 必须是 dict"):
        store.put_many(ops)
    monkeypatch.undo()

    assert f"answer{ROW_SUFFIX}" in written_at_rollback, (
        f"夹具前提不成立：坏输入炸掉时前面几项**什么都没写**（{written_at_rollback}）"
        f"——那这条用例就没有证明『写了又截掉』")
    assert counter.count == 0, "失败的那一批一次提交点都不该换"
    assert _commit_bytes(store) == before, "提交点的字节被动了"
    assert store.orphan_tail_bytes() == 0
    assert store.index_entries("answer", "src_id") == 0, (
        "索引里留下了指向『提交点里没有的行』的条目（读它是越界，不是少一行）")
    for i in range(5):
        assert store.get_row(answer(i)) is None, f"answer:{i} 该全不在"
        assert not store._has_vector(answer(i))
    assert store.vector_rows == 0 and store.rows_in("answer") == 0
    assert store.verify().ok, f"失败之后库不干净：{store.verify()}"


def test_a_batch_failing_after_a_row_is_written_leaves_none_of_them(store):
    """同一个判据的另一半：失败发生在**字节写下去之后**（`_fail_after="row"`）。

    两条注入各钉一头：坏输入钉"校验会不会漏"，`_fail_after` 钉"回滚真的截回去了"。
    失败信息里带着"这一笔已写多少字节"，所以夹具前提有正面读数。
    """
    store.put_many([PutOp(answer(0), row_of(0), [0.0, 1.0])])
    before = _commit_bytes(store)
    ops = [PutOp(answer(i), row_of(i), [float(i), 1.0]) for i in range(1, 4)]
    ops.append(PutOp(answer(4), row_of(4), [4.0, 1.0], fail_after="row"))
    with pytest.raises(RuntimeError, match="_fail_after='row'") as caught:
        store.put_many(ops)
    written = dict(__import__("re").findall(r"([\w.]+)=(\d+)", str(caught.value)))
    assert written and all(int(size) > 0 for size in written.values()), (
        f"炸掉时盘上其实一个字节都没有——那这条用例没证明『写了又截掉』：{caught.value}")
    assert _commit_bytes(store) == before
    assert store.orphan_tail_bytes() == 0
    for i in range(1, 5):
        assert store.get_row(answer(i)) is None
    assert store.get_row(answer(0)) is not None, "回滚把上一批提交过的一起截了"
    assert store.index_entries("answer", "src_id") == 1
    assert store.verify().ok, store.verify()


def test_two_dimensions_in_one_batch_are_refused_and_nothing_is_committed(store, monkeypatch):
    """**同一个批里两套维度必须当场红**（值是按序、按"当下"那个维度验的）。

    不红的话第二条向量的字节数按第一套维度算，读出来是**别人的向量**——
    而那种错在键级别完全看不出来（两个投影都在）。第一条也必须不在：批是全不进。
    """
    counter = _CommitCounter().attach(monkeypatch)
    with pytest.raises(ValueError, match="而这个库的向量空间是 2 维"):
        store.put_many([PutOp(answer(0), row_of(0), [0.0, 1.0]),
                        PutOp(answer(1), row_of(1), [0.0, 1.0, 2.0])])
    assert counter.count == 0
    assert store.get_row(answer(0)) is None and store.vector_rows == 0
    assert store.orphan_tail_bytes() == 0
    assert store.verify().ok, store.verify()


def test_a_batch_whose_shape_is_wrong_writes_nothing(store, monkeypatch):
    """**形状**先于任何写盘：不是三种操作之一、钩子拼错、`operations` 不是序列。

    拼错的钩子会**静默地什么都不炸**（本线反复付代价的一类），所以它在
    `_check_batch_shape` 里当场报——而那是"一个字节都还没写"的时刻。
    """
    counter = _CommitCounter().attach(monkeypatch)
    for bad, message in (
            (None, "必须是一个操作序列"),
            ("put", "必须是一个操作序列"),
            ([("put", answer(0), row_of(0), [0.0, 1.0])], "不是批里能装的东西"),
            ([PutOp(answer(0), row_of(0), [0.0, 1.0], fail_after="rows")], "_fail_after 只能是"),
            ([EdgeOp("follow", user(0), user(1), fail_after="nodes")], "_fail_after 只能是"),
            ([RowOp(answer(0), row_of(0), fail_after="vector")], "_fail_after 只能是")):
        with pytest.raises(ValueError, match=message):
            store.put_many(bad)
    assert counter.count == 0
    assert store.orphan_tail_bytes() == 0
    assert store.get_row(answer(0)) is None and store.node_count() == 0
    assert store.verify().ok, store.verify()


def test_the_sentinel_still_refuses_a_second_transaction_from_put_many(store):
    """**哨兵语义一个字不变**：一次只能有一笔写事务在飞，`put_many` 也开不出第二笔。

    `put_many` 的关键路径自己 `_begin()` 一次、`_commit_atomically()` 一次，
    内部共用的是**不提交**的写函数——所以它不会"先 `_begin()` 再调 `put()`"
    （那样第一次就撞哨兵）。
    """
    store._pending["answer.rows"] = 0
    try:
        with pytest.raises(RuntimeError, match="上一笔写事务还没结束"):
            store.put_many([PutOp(answer(0), row_of(0), [0.0, 1.0])])
    finally:
        store._pending.clear()
    assert store.orphan_tail_bytes() == 0
    store.put_many([PutOp(answer(0), row_of(0), [0.0, 1.0])])
    assert store.verify().fully_verified, store.verify()


def test_a_batch_mixing_all_three_operation_kinds_returns_ids_in_order(store):
    """三种操作混在一个批里，返回的号**按操作的顺序**一项一个。

    这是接口的形状判据：装载路径要靠它把"7410 条实体 + 4115 条边"一次装完。
    """
    ops = [PutOp(answer(0), row_of(0), [0.0, 1.0]),
           RowOp(user(0), {"name": "A"}),
           EdgeOp("follow", user(0), user(1)),
           PutOp(answer(1), row_of(1), [1.0, 1.0])]
    ids = store.put_many(ops)
    assert len(ids) == 4
    assert ids[0] == 0 and ids[3] == 1, f"行号该是 0 与 1（同一个 kind 的行段）：{ids}"
    assert ids[2] == 0, "边号从 0 起（另一个空间）"
    assert store.edge_count("follow") == 1 and store.node_count() == 2
    assert store.verify().ok and store.verify().fully_verified


def test_the_production_loader_replaces_the_commit_point_twice(tmp_path, monkeypatch):
    """**生产装载路径**真的批了：夹具尺度上一次装载 ⇒ 提交点只换 **2** 次。

    真库那一次（11525 笔 → 2 笔、337.4 秒 → 21.2 秒）**不进默认套件**（计划 Step 4
    的原话），所以这条判据必须落在夹具尺度上——不然"装载路径退回逐条 `put`"这件事
    **只有真库那条路看得见，而那条路不进 CI**：一个全绿的空缺（Task 20 治过的同一种病）。

    口径：`_write_commit` 被调用几次 = `commit.json` 被 `os.replace` 几次。
    实体一批、边一批 ⇒ 2；逐条写的话这个数是"实体数 + 边数"（下面那条反向用例量过）。

    顺带钉住 Task 20 的那一步**没有在这条路上丢**：`seal=True` 之后盘上真有两份
    派生邻接（`migrate_into` 走的就是这个函数）。
    """
    raw = _tiny_raw(tmp_path)
    store = loader.create_multimodel_store(tmp_path / "mm",
                                           embedding=HashingEmbedding(128))
    counter = _CommitCounter().attach(monkeypatch)
    try:
        counts = loader.load_all_multimodel(store, raw, seal=True)
        assert counter.count == 2, (
            f"装载该换 2 次提交点（实体一批、边一批），数到 {counter.count}")
        assert counts["puts"] == 5, "一个实体一次提交：3 个 user + 1 个 question + 1 条 answer"
        assert counts["seal_entries"] == 4, "2 条边 × 2 个方向"
        assert store.edge_count("follow") == 2
        assert store.verify().ok and store.verify().fully_verified, store.verify()
        out_path, in_path = GraphSegment.csr_paths_of(
            store.path / f"follow{EDGE_SUFFIX}")
        assert out_path.is_file() and in_path.is_file(), (
            "生产装载路径的封存（Task 20）不许在批化里丢掉")
    finally:
        store.close()


def _tiny_raw(tmp_path):
    """一份最小 `raw/`：3 个用户 + 1 条回答 + 2 条关注边（形状照 `test_loader_seal.py`）。

    **没有文本的那条实体刻意不放**：这条用例问的是"提交点换了几次"，
    而裁定① 的那条路（`RowOp`）由 `test_multimodel_textless.py` 与真库那一次钉着。
    """
    raw = tmp_path / "raw"
    raw.mkdir()
    payloads = {
        "u1__profile_p0.json": {"id": "u1", "url_token": "u1", "name": "我"},
        "u2__profile_p0.json": {"id": "u2", "name": "甲"},
        "a1__answer_detail_p0.json": {"id": 101, "content": "<p>先躲桌子下。</p>",
                                      "voteup_count": 300, "created_time": 1,
                                      "updated_time": 2,
                                      "question": {"id": 1, "title": "地震来了怎么办"},
                                      "author": {"id": "u2"}},
        "u1__followees_p0.json": {"data": [{"id": "u2"}, {"id": "u3"}]},
    }
    for name, payload in payloads.items():
        (raw / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return raw


def test_the_batch_reads_and_writes_are_the_same_as_one_by_one(tmp_path, monkeypatch):
    """**一批写出来的库与逐条写出来的库同形**（六处例外各自钉住：提交点自己的字节、
    `vectors.ids` 里的 `born_seq`、`vector_dead.log` 里的 `(born_seq, dead_seq)`、
    `.del` 里的 `death_seq`、两份版本账里的 `seq`、`commits.log` 里的 `seq`）。

    批量提交不是"另一条写路径"：它共用 `_write_entity` / `_write_row_only` /
    `_write_edge`，所以盘上该长得一模一样。不这样断的话，"批"里悄悄少写一个投影
    只会被 `verify()` 抓到一部分（而"少写的是索引"那一种它抓不到）。

    **`seq` 是唯一必然不同的一列**：一次提交分配恰好一个 `seq`（spec-1 §2.2 的
    D-1）⇒ 批提交的 N 个实体共用一个号，逐条写是 N 个号。口径因此是"去掉 `seq`
    之后相同 + 号的形状各自对"，而不是把这条判据放宽成"数据对不对"。
    `versions.log` / `versions-by-key.tsv` / `commits.log` 也带着 `seq`
    （spec-1 §6.2 / §6.3），所以各自有一格；
    **`lengths` 的比较对前面几个键仍然保留**——这个夹具两边都是 5 条 85 B（"批提交少几行"
    是计划原文的误算，不是事实）；`commits.log` 是唯一的例外（长度天然不同，见下）。

    **计划的 `(row, dead)` 集合比较作废**（`vector_dead.log` 那一格）：`dead_seq` 是
    **提交号**，跨提交粒度不可比——批提交里"覆盖"与"创建旧行"是**同一笔** ⇒
    `born == dead == 批的 head`；逐条写是两笔 ⇒ `born=2、dead=最后一笔的 head`。
    所以比的是"记录数 + 行号序列相同 + 两侧 seq 形状各自对"。

    **`commits.log` 那一格（T-e）是"五处例外"之后的第六处**：批提交一行（16 B）、
    逐条写七行。它记的是"什么时候提交的"，所以它**天然**随提交粒度变——口径是
    "每行 16 B + `seq` 严格递增 + `max(seq) == 各自的 head` + 行数 == 提交次数"。
    不给它单独一格的话，这条用例末尾的逐字节比较会红（一行 vs 七行），而那**不是**
    "批提交是另一条写路径"的证据。
    """
    ops = ([PutOp(answer(i), row_of(i), [float(i), 1.0]) for i in range(3)]
           + [RowOp(user(0), {"name": "A"}), EdgeOp("follow", user(0), user(1)),
              EdgeOp("follow", user(1), user(0)), PutOp(answer(1), row_of(9), [9.0, 1.0])])
    batched = MultiModelStore(tmp_path / "batched")
    batched.create()
    batched.put_many(ops)
    batched.close()

    one_by_one = MultiModelStore(tmp_path / "one_by_one")
    one_by_one.create()
    for op in ops:
        if isinstance(op, EdgeOp):
            one_by_one.put_edge(op.relation, op.src, op.dst)
        elif isinstance(op, RowOp):
            one_by_one.put_row(op.key, op.row)
        else:
            one_by_one.put(op.key, row=op.row, vector=op.vector)
    one_by_one.close()

    names = sorted(p.name for p in (tmp_path / "batched").iterdir() if p.is_file())
    assert names == sorted(p.name for p in (tmp_path / "one_by_one").iterdir()
                           if p.is_file()), "两个库的文件集合不一样"
    for name in names:
        left = (tmp_path / "batched" / name).read_bytes()
        right = (tmp_path / "one_by_one" / name).read_bytes()
        if name == COMMIT_MANIFEST:
            # `vector_dead` 那个数组已经搬去 `vector_dead.log`（T-d）⇒ 提交点里
            # **不能逐字节比**的只剩跟提交粒度走的字段。逐字段断（不写"其余逐字节相同"
            # ——那句话在 T-d 之前就不成立：`head`/`next_seq` 本来就不同）：
            left_payload, right_payload = json.loads(left), json.loads(right)
            # **`commits.log` 是唯一一个"长度天然不同"的键**（T-e）：批提交写了一行
            # 16 B、逐条写写了七行 —— 它记的是"什么时候提交的"，与提交粒度同生共死。
            # 所以两条 `lengths` 的比较把它摘出来单独钉（各自必须等于自己盘上的字节数，
            # 那才是"提交点说的长度就是事实"这句话）。
            for side, side_payload, side_root in (
                    ("batched", left_payload, tmp_path / "batched"),
                    ("one_by_one", right_payload, tmp_path / "one_by_one")):
                assert side_payload["lengths"][COMMITS_LOG] == \
                    (side_root / COMMITS_LOG).stat().st_size, (
                        f"{name}: {side} 的 {COMMITS_LOG} 长度与盘上字节数对不上")
            assert ({key: value for key, value in left_payload["lengths"].items()
                     if key != COMMITS_LOG}
                    == {key: value for key, value in right_payload["lengths"].items()
                        if key != COMMITS_LOG}), name
            assert "vector_dead" not in left_payload, (
                "提交点不该再有这个键（死行在 vector_dead.log 里）")
            # 与提交粒度无关的两格：两边必须相同。
            assert left_payload["vector_dim"] == right_payload["vector_dim"], name
            assert left_payload["nodes_next"] == right_payload["nodes_next"], name
            # 两格 `seq` 读数各自对形状：批只用 1 个号、逐条用 7 个（这个夹具的写次数）。
            assert left_payload["head"] == batched.head, name
            assert right_payload["head"] == one_by_one.head, name
            assert left_payload["next_seq"] == left_payload["head"] + 1, (
                f"{name}: `next_seq` 是**下一个**要发的号，必须比 head 大 1（本模块写出的状态）")
            assert right_payload["next_seq"] == right_payload["head"] + 1, (
                f"{name}: 同上（逐条写只是号更多，形状一样）")
            continue
        if name == VECTOR_IDS:
            # **`born_seq` 天然不同**（spec-1 §2.2 的 D-1：一次提交分配恰好一个 `seq`）：
            # 批提交里 N 个实体共用一个号，逐条写是 N 个号。所以口径改成
            # "**去掉 `born_seq` 之后逐字节相同** + 号的形状各自对"；
            # `lengths` 的比较在上面那段里保留（长度应当相同——这里的号都是个位数）。
            left_rows = [json.loads(x) for x in left.decode("utf-8").splitlines() if x]
            right_rows = [json.loads(x) for x in right.decode("utf-8").splitlines() if x]
            assert len(left_rows) == len(right_rows), f"{VECTOR_IDS} 的行数不一样"
            assert _ids_without_born_seq(left) == _ids_without_born_seq(right), (
                f"去掉 born_seq 之后 {VECTOR_IDS} 的字节不一样（批提交不该是另一条写路径）")
            left_seqs = [row["born_seq"] for row in left_rows]
            right_seqs = [row["born_seq"] for row in right_rows]
            assert set(left_seqs) == {batched.head}, (
                f"批提交该**只用一个** seq（= 它的 head {batched.head}），实际 {left_seqs}")
            assert right_seqs == sorted(right_seqs), f"逐条写的 seq 必须非降，实际 {right_seqs}"
            assert len(set(right_seqs)) == len(right_seqs), (
                f"逐条写 ⇒ 每笔提交一个号、互不相同，实际 {right_seqs}")
            assert max(right_seqs) == one_by_one.head, (
                f"最后一条向量行属于最后一笔提交（head={one_by_one.head}），实际 {right_seqs}")
            continue
        if name == VERSIONS_LOG:
            # **版本账天然随提交粒度变**：批提交的 N 个实体共用一个 `seq`，逐条写是 N 个号
            # ⇒ 同样的**区间**、不同的 `seq` 字节。所以口径是"区间序列相等 + 号的形状各自对"，
            # 而不是把判据放宽成"数据对不对"。
            # ⚠️ 计划的原文说这里"批提交 3 条 51 B、逐条 5 条 85 B"——**实测两边都是 5 条
            # 85 B**（合并只发生在"同 kind + 同 key + 行号接上"时，这个夹具一个都不满足）；
            # 所以 `lengths` 的比较在上面那段里**保留**，这里只把 `seq` 那一列摘掉比。
            left_rows = _versions_log_rows(left)
            right_rows = _versions_log_rows(right)
            assert [(kind, start_row, n_rows) for kind, _seq, start_row, n_rows
                    in left_rows] == [(kind, start_row, n_rows) for kind, _seq, start_row, n_rows
                                      in right_rows], (
                f"{name} 的版本区间序列不一样（批提交不该是另一条写路径）："
                f"{left_rows} vs {right_rows}")
            assert {seq for _kind, seq, _start, _n in left_rows} == {batched.head}, (
                f"批提交该**只用一个** seq（= 它的 head {batched.head}），实际 {left_rows}")
            right_seqs = [seq for _kind, seq, _start, _n in right_rows]
            assert right_seqs == sorted(right_seqs) and len(set(right_seqs)) == len(right_seqs), (
                f"逐条写 ⇒ 每笔一个号、互不相同，实际 {right_seqs}")
            assert max(right_seqs) == one_by_one.head, (
                f"最后一条版本行属于最后一笔提交（head={one_by_one.head}），实际 {right_seqs}")
            continue
        if name == COMMITS_LOG:
            # **提交时间戳天然随提交粒度变**（spec-1 §6.3：16 B `<Qq>` = `seq` + 入库
            # 时间）。批提交换一次提交点 ⇒ 一行；逐条写七次 ⇒ 七行。所以不能逐字节比，
            # 也不能比时间（同一秒里可能相同、跨秒必不同）——比**形状**：
            # 每行 16 B、`seq` 严格递增、`max(seq) == 各自的 head`、行数 == 提交次数。
            assert len(left) % 16 == 0 and len(right) % 16 == 0, (
                f"{name} 的残尾不是一条整记录（左边 {len(left)} B、右边 {len(right)} B）")
            left_seqs = [struct.unpack_from("<Q", left, 16 * i)[0]
                         for i in range(len(left) // 16)]
            right_seqs = [struct.unpack_from("<Q", right, 16 * i)[0]
                          for i in range(len(right) // 16)]
            assert left_seqs == [batched.head], (
                f"批提交只换一次提交点 ⇒ {name} 该只有一行（= 批的 head "
                f"{batched.head}），实际 {left_seqs}")
            assert right_seqs == sorted(right_seqs), f"逐条写的 seq 必须非降，实际 {right_seqs}"
            assert len(set(right_seqs)) == len(right_seqs), (
                f"逐条写 ⇒ 每笔提交一个号、互不相同，实际 {right_seqs}")
            assert right_seqs == list(range(1, one_by_one.head + 1)), (
                f"逐条写的行数必须 == 提交次数（= head {one_by_one.head}），实际 {right_seqs}")
            continue
        if name == VERSIONS_BY_KEY:
            # 按 key 的派生索引：批提交写出**一个有序 run**，逐条写是 N 个单行 run
            # ⇒ 行的**顺序**天然不同（整体排序与否不承诺，H19）。比的是：
            # 区间集合（含 `start_row`，所以"哪一段"也在里面）+ 每 kind 的 `Σ n_rows`
            # （D-02 的对拍口径）+ 号各自的形状。
            left_rows = _versions_by_key_rows(left)
            right_rows = _versions_by_key_rows(right)
            assert sorted((kind, key, start_row, n_rows) for kind, key, _seq, start_row, n_rows
                          in left_rows) == sorted(
                (kind, key, start_row, n_rows) for kind, key, _seq, start_row, n_rows
                in right_rows), (
                f"{name} 的 (kind, key, 区间) 集合不一样（批提交不该是另一条写路径）："
                f"{left_rows} vs {right_rows}")
            for kind in {row[0] for row in left_rows}:
                assert (sum(n_rows for row_kind, _key, _seq, _start, n_rows in left_rows
                            if row_kind == kind)
                        == sum(n_rows for row_kind, _key, _seq, _start, n_rows in right_rows
                               if row_kind == kind)), (
                    f"{name} 里 {kind} 的 Σ n_rows 不一样（D-02 的口径）")
            assert {seq for _kind, _key, seq, _start, _n in left_rows} == {batched.head}, (
                f"批提交的版本行该**只用一个** seq（= 它的 head {batched.head}）")
            right_seqs = [seq for _kind, _key, seq, _start, _n in right_rows]
            assert right_seqs == sorted(right_seqs), f"逐条写的 seq 必须非降，实际 {right_seqs}"
            continue
        if name == VECTOR_DEAD:
            # **死行表天然随提交粒度变**（20 B `<IQQ>`：`row + born_seq + dead_seq`）：
            # 批里"N 个实体 + 一次覆盖"共用一个 `seq`（这一条覆盖与它创建旧行的那一笔
            # **是同一笔** ⇒ born == dead == 批的 head）；逐条写是各自的号（born=2、dead=7）。
            # 所以口径是"**记录数 + 行号序列相同**，号的两侧各自对形状"——不是把判据放宽成
            # "数据对不对"。
            assert len(left) % 20 == 0 and len(right) % 20 == 0, (
                f"{name} 的残尾不是一条整记录")
            left_records = [struct.unpack("<IQQ", left[20 * i:20 * (i + 1)])
                            for i in range(len(left) // 20)]
            right_records = [struct.unpack("<IQQ", right[20 * i:20 * (i + 1)])
                             for i in range(len(right) // 20)]
            assert len(left_records) == len(right_records), f"{name} 的记录数不一样"
            assert ([row for row, _born, _dead in left_records]
                    == [row for row, _born, _dead in right_records]), (
                f"{name} 的死行号序列不一样（批提交不该是另一条写路径）")
            assert {born for _row, born, _dead in left_records} == {batched.head}, (
                f"批提交里这条覆盖与创建旧行是**同一笔** ⇒ born 该是批的 head "
                f"{batched.head}，实际 {left_records}")
            assert {dead for _row, _born, dead in left_records} == {batched.head}, (
                f"批提交的死号该是批的 head {batched.head}，实际 {left_records}")
            assert {dead for _row, _born, dead in right_records} == {one_by_one.head}, (
                f"最后一次覆盖属于最后一笔提交（head={one_by_one.head}），实际 {right_records}")
            assert all(born < dead for _row, born, dead in right_records), (
                f"逐条写的 born 必须早于 dead（两笔不同的提交），实际 {right_records}")
            continue
        if name.endswith(".del") and left[:4] == b"SDB\x02":
            # **`death_seq` 与 `born_seq` 是同一件事**（spec-1 §2.2 的 D-1 / §4.1：一次提交
            # 分配恰好一个 `seq`，墓碑记的是"杀死它的那一次提交"）⇒ 批提交里整批共用一个号
            # （= 批的 head），逐条写是各自的号。口径因此与 `vectors.ids` 的 `born_seq` 同形：
            # **删掉的行号序列相同** + 号的形状各自对。
            # 边墓碑（头是 `b"SDB\x01"`）**没有** `death_seq` ⇒ 仍走下面的逐字节比较。
            assert (len(left) - 4) % 12 == 0, f"{name} 的残尾不是一条整记录"
            count = (len(left) - 4) // 12
            left_records = [struct.unpack("<IQ", left[4 + 12 * i:16 + 12 * i])
                            for i in range(count)]
            right_records = [struct.unpack("<IQ", right[4 + 12 * i:16 + 12 * i])
                             for i in range(count)]
            assert [row for row, _seq in left_records] == [row for row, _seq in right_records], (
                f"{name} 的墓碑行号序列不一样（批提交不该是另一条写路径）")
            left_seqs = [seq for _row, seq in left_records]
            right_seqs = [seq for _row, seq in right_records]
            assert set(left_seqs) == {batched.head}, (
                f"批提交的墓碑该**只用一个** seq（= 它的 head {batched.head}），实际 {left_seqs}")
            assert right_seqs == sorted(right_seqs), (
                f"逐条写的墓碑 seq 必须非降，实际 {right_seqs}")
            assert max(right_seqs) == one_by_one.head, (
                f"最后一次覆盖属于最后一笔提交（head={one_by_one.head}），实际 {right_seqs}")
            continue
        assert left == right, f"{name} 的字节不一样（批提交不该是另一条写路径）"
