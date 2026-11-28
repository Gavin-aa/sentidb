"""`snapshot` 与 `recover="report"`：只 link 已封存段、未封存段 copy、no-truncate 打开。

判据来源：spec-1 §8.1 / §12-4；D-11（`recover=` 形参要造）；计划 T-k。

这一组钉四件事（顺序就是"最容易漏"的顺序）：

1. **时序**（§12-4）：快照做完之后活库继续提交 N 次，快照的**字节与读数**都不变。
   快照唯一的护栏是 `commit.json.lengths`——若共享 inode 的那个文件被活库写长了，
   读侧必须按 `lengths` 截，读数才不会跟着变；
2. **真封存图**：`put_edge` + `seal_graph` 之后 `.edges` 共享 inode（`st_nlink == 2`、
   `st_ino` 不变），两份 CSR 是**两个不同的**新文件（`copy2`，不是 link）；
3. **report 模式绝对禁写**：开库前后逐文件字节相同、`_begin()` 抛、不为空表建空段；
   `SNAPSHOT.json` 要分两个方向说清：**`report` 模式不落**（它自己就是只读的），
   **`snapshot()` 落**——那是**机械约束**（标记"这个目录以后只许按 report 打开"），
   不是"report 模式往盘上写了东西"；
4. **report 的读数**：`recovered_tails` / `recovered_short` 带**文件名 + 字节数**、
   顺序确定（同一份坏库两次跑输出相同），`want == size` 那一格**没有条目**
   （不是"要截 0 字节"）。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm
from sentidb.storage.graph_segment import GraphSegment


def _put_question(store, src_id: int, title: str, vector=None) -> None:
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title},
              vector=[0.1, 0.2, 0.3, 0.4] if vector is None else vector)


def _uid(index: int) -> str:
    # `user.src_id` 在源数据里是 CHAR(32) 的 hex 串（`identity` 的 hex 空间）
    return f"{index + 1:032x}"


def _put_user(store, user_id: int, name: str) -> None:
    # 边段的两端是 `user`（`_as_user_key` 的契约），所以图夹具必须建 user 实体；
    # `user` 在 `identity.VECTORIZABLE` 里不可向量化 ⇒ 只给行投影。
    store.put(EntityKey("user", _uid(user_id)),
              row={"src_id": _uid(user_id), "name": name})


def _bytes_of(root) -> dict[str, str]:
    """递归字节快照：相对路径 → sha256（**含空文件与 LOCK**，只比内容不比 mtime）。"""
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()).hexdigest()
    return out


def _append(path, n_bytes: int) -> None:
    with open(path, "ab") as handle:
        handle.write(b"\x00" * n_bytes)


# ---------------------------------------------------------------- 时序（§12-4）


def test_the_snapshot_does_not_change_when_the_live_library_keeps_committing(tmp_path):
    """**§12-4 的时序判据**：活库再提交 4 次，快照的**字节数与读数不变**。

    只查状态抓不到这个 bug——它只在"活库继续写、快照同时被打开"这个**时序**上现形。
    ⚠️ 不能用 `st_size` 比：B+ 树一页装 31 个键，1 行 → 5 行仍在同一页 ⇒ 若实现把
    `idx-*.btree` 也 link 了，"长度不变"照样成立，而快照内容已经跟着活库变了。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.snapshot(snap)
    before = _bytes_of(snap)
    before_rows = json.loads((snap / "commit.json").read_text(encoding="utf-8"))

    for i in range(2, 6):                                # 活库再提交 4 次
        _put_question(store, 9000 + i, f"v{i}")
    assert len(store.all_rows("question")) == 5
    store.close()

    after = _bytes_of(snap)
    assert after == before, "活库写完之后，快照的内容必须一字不变"
    # 只有**封存**的 `.edges` 允许共享 inode；其余共享就是"快照会跟着活库变"的现场
    for path in snap.iterdir():
        live_twin = live / path.name
        if live_twin.exists() and not path.name.endswith(".edges"):
            assert path.stat().st_ino != live_twin.stat().st_ino, (
                f"{path.name} 与活库共享 inode，但它是可变文件")
    assert json.loads((snap / "commit.json").read_text(encoding="utf-8")) == before_rows

    opened = mm.MultiModelStore(snap, embedding=None, recover="report")
    try:
        # 注释口径：不许用 `opened.all_keys()`（`all_keys` 只活在 `read_at` 视图上）。
        rows = opened.all_rows("question")
        assert len(rows) == 1, "快照应当只有那 1 行"
        assert rows[0][1]["title"] == "v1"
        assert opened.get_row(EntityKey("question", 9001))["title"] == "v1"
        assert opened.get_row(EntityKey("question", 9003)) is None, (
            "活库后来写的行不许出现在快照里")
        # `history_of` 也要是**旧**状态：活库后来 4 笔不会进快照
        versions = opened.history_of(EntityKey("question", 9001))
        assert [view.seq for view in versions] == [1]
        assert versions[0].kind == "question" and versions[0].src_id == 9001
        assert versions[0].dead_seq is None
        # `read_at` 也要对：第一行生在 seq 1，seq 0 之前不存在
        assert opened.head == 1
        assert opened.read_at(1).get_row(EntityKey("question", 9001))["title"] == "v1"
        assert opened.read_at(0).get_row(EntityKey("question", 9001)) is None
        # 快照**显式不拷**索引 ⇒ 只有索引缺口是预期内的；行/向量不许有缺口
        report = opened.verify()
        assert report.gaps, "不拷索引 ⇒ 索引缺口必须被报出来（不是静默）"
        assert all(gap.missing == ("index:src_id",) for gap in report.gaps), report
        assert report.structural == (), report.structural
    finally:
        opened.close()


def test_the_snapshot_freezes_source_commit_seq(tmp_path):
    """**"冻结"要能区分"碰巧相同"**：快照后把活库推进（`mark_rebuilt()`），快照里仍是 0。

    ⚠️ 正确答案是 **0**（spec-1 §13：建库写 0、**不做逐提交更新**），不是 1。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.snapshot(snap)
    store.mark_rebuilt()                       # 活库的 source_commit_seq 变成 head=1
    store.close()

    live_cp = json.loads((live / "commit.json").read_text(encoding="utf-8"))
    snap_cp = json.loads((snap / "commit.json").read_text(encoding="utf-8"))
    assert live_cp["source_commit_seq"] == 1, "活库重建后应当写到 head"
    assert snap_cp["source_commit_seq"] == 0, "**快照必须冻结在拷走那一刻**"


# ---------------------------------------------------------------- 真封存图


def test_a_sealed_graph_shares_only_its_edges_inode(tmp_path):
    """真封存图夹具：`.edges` 共享 inode、两份 CSR 是**拷**的（inode 彼此不同）。

    先断夹具**真的封住了**（`sealed` + `graph_gaps` 为空 + 再加边被拒），再用它测 snapshot
    ——否则"link 了封存段"这句话测的是空气。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_user(store, 1, "a")
    _put_user(store, 2, "b")
    store.put_edge("follow", EntityKey("user", _uid(0)), EntityKey("user", _uid(1)))

    edges = live / "follow.edges"
    inode_before = edges.stat().st_ino
    store.seal_graph("follow")

    # ① 夹具真的封住了：inode 没换、封存标记为真、CSR 与边段逐条相符
    assert edges.stat().st_ino == inode_before, "封存不该换边段的 inode（换了就该 copy）"
    segment = GraphSegment(edges, create=False)
    try:
        assert segment.sealed, "夹具没封住：seal_graph() 之后 sealed 必须为真"
        assert mm.graph_gaps(segment) == (), "夹具没封住：封存后 CSR 与边段必须逐条相符"
    finally:
        segment.close()
    # ② 封存之后再加边必须被拒（否则"永久可追加"的段被当成封存段测）
    with pytest.raises(ValueError):
        store.put_edge("follow", EntityKey("user", _uid(1)), EntityKey("user", _uid(0)))

    store.snapshot(snap)

    # ③ `.edges`：同一 inode、两个名字（活库 + 快照）
    assert (snap / "follow.edges").stat().st_ino == inode_before
    assert (snap / "follow.edges").stat().st_nlink == 2
    # ④ `.out` / `.in`：两份都要在，而且是**两个不同**的 inode（copy2，不是 link）
    for name in ("follow.out", "follow.in"):
        assert (live / name).is_file(), f"夹具没建出 {name}"
        assert (snap / name).is_file(), f"快照漏了 {name}（封存段的一部分）"
        assert (snap / name).stat().st_ino != (live / name).stat().st_ino, (
            f"{name} 不许共享 inode——CSR 不在提交点里，共享就不是快照")
    assert (snap / "follow.out").stat().st_ino != (snap / "follow.in").stat().st_ino

    # ⑤ 活库继续提交，快照的封存段一个字节都不许变
    edges_before = hashlib.sha256(edges.read_bytes()).hexdigest()
    _put_question(store, 3, "c")
    store.close()
    assert hashlib.sha256(edges.read_bytes()).hexdigest() == edges_before
    assert hashlib.sha256((snap / "follow.edges").read_bytes()).hexdigest() == edges_before

    # ⑥ 快照打开之后图读得到（CSR 真的被拷过去了）
    opened = mm.MultiModelStore(snap, embedding=None, recover="report")
    try:
        first = EntityKey("user", _uid(0))
        second = EntityKey("user", _uid(1))
        assert opened.node_of(first) is not None and opened.node_of(second) is not None
        assert opened.edge_count("follow") == 1
        assert opened.out_neighbors(first) == [second]
        assert opened.in_neighbors(second) == [first]
    finally:
        opened.close()
    segment = GraphSegment(snap / "follow.edges", create=False)
    try:
        assert mm.graph_gaps(segment) == (), "快照里的 CSR 必须与边段逐条相符"
    finally:
        segment.close()


# ---------------------------------------------------------------- report 模式


def test_report_mode_reports_but_does_not_truncate(tmp_path):
    """D-11：`recover="report"` ⇒ `_recover` **只写读数、跳过 `os.truncate`**。"""
    target = tmp_path / "question.rows"
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.close()

    original = target.stat().st_size
    _append(target, 7)                        # 崩在提交之前的孤儿尾巴

    opened = mm.MultiModelStore(tmp_path, embedding=None, recover="report")
    try:
        assert opened.recovered_tails == [("question.rows", 7)], "必须报出来"
        assert opened.recovered_short == []
        assert target.stat().st_size == original + 7, "**不许**截断"
    finally:
        opened.close()
    assert target.stat().st_size == original + 7, "关库也不许截"


def test_default_mode_still_truncates(tmp_path):
    """缺省仍是 `recover="truncate"`（**不许**把缺省也改成 report）。"""
    target = tmp_path / "question.rows"
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.close()

    original = target.stat().st_size
    _append(target, 7)
    opened = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert opened.recovered_tails == [("question.rows", 7)]
        assert target.stat().st_size == original
    finally:
        opened.close()


def test_report_mode_writes_no_bytes_at_all(tmp_path):
    """**Z1**：report 模式开库前后**逐文件字节**相同（递归，含空文件与 LOCK）。

    "返回了报告对象"不足以证明禁写——必须看盘上的字节。
    """
    target = tmp_path / "question.rows"
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.close()

    _append(target, 7)
    before = _bytes_of(tmp_path)

    opened = mm.MultiModelStore(tmp_path, embedding=None, recover="report")
    try:
        assert opened.recovered_tails == [("question.rows", 7)]
        with pytest.raises(ValueError, match="report"):
            opened._begin()
    finally:
        opened.close()

    assert _bytes_of(tmp_path) == before, "report 模式开库/关库一个字节都不许改"
    assert not (tmp_path / "SNAPSHOT.json").exists(), (
        "report 模式不许顺手落下 SNAPSHOT.json 标记（那是 snapshot() 的事）")


def test_report_mode_refuses_every_write_and_reads_create_no_file(tmp_path):
    """report 模式的**全部写入口**都拒绝；读空表也不许为它建一个空段。

    为什么连"读一个从来没有行段的 kind"也要管：`_rows_of()` 原来是
    `create=not p.exists()`，只读一次就把空段建出来了——那是**写盘**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.close()

    before = _bytes_of(tmp_path)
    opened = mm.MultiModelStore(tmp_path, embedding=None, recover="report")
    try:
        assert opened.recover == "report"
        # `want == size` 那一格：没有尾巴（不是"要截 0 字节"）
        assert opened.recovered_tails == []
        assert opened.recovered_short == []
        # 读侧：没有行段的 kind 返回空，且**不许**建出 `user.rows`
        assert opened.all_rows("user") == []
        assert opened.rows_in("user") == 0
        assert len(opened.all_rows("question")) == 1
        assert opened.verify().checked == 1
        assert not (tmp_path / "user.rows").exists()
        # 写侧：每一个入口都当场拒绝（不是静默降级成"读一读"）
        attempts = {
            "_begin": lambda: opened._begin(),
            "create": lambda: opened.create(),
            "put": lambda: opened.put(
                EntityKey("question", 9002),
                row={"src_id": 9002, "title": "x"},
                vector=[0.1, 0.2, 0.3, 0.4]),
            "seal_graph": lambda: opened.seal_graph("follow"),
            "mark_rebuilt": lambda: opened.mark_rebuilt(),
            "rebuild_indexes": lambda: opened.rebuild_indexes(),
            "drop_indexes_for_test": lambda: opened.drop_indexes_for_test(),
            # 空批在 `_begin` **之前**就 return 了 ⇒ 禁写守卫也必须在入口
            "put_many([])": lambda: opened.put_many([]),
            "delete_many([])": lambda: opened.delete_many([]),
        }
        for name, attempt in attempts.items():
            with pytest.raises(ValueError, match="report"):
                attempt()
    finally:
        opened.close()

    assert _bytes_of(tmp_path) == before


def test_snapshot_opens_no_truncate_even_with_the_default_recover(tmp_path):
    """`snapshot()` 落的 `SNAPSHOT.json` 是**机械约束**：缺省打开也强制 report。"""
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.snapshot(snap)
    store.close()

    marker = json.loads((snap / "SNAPSHOT.json").read_text(encoding="utf-8"))
    assert marker == {"opens_with": "report"}

    target = snap / "question.rows"
    original = target.stat().st_size
    _append(target, 7)
    before = _bytes_of(snap)

    opened = mm.MultiModelStore(snap, embedding=None)     # 缺省 truncate
    try:
        assert opened.recover == "report", "SNAPSHOT.json 必须把模式钉成 report"
        assert opened.recovered_tails == [("question.rows", 7)]
        with pytest.raises(ValueError, match="report"):
            opened._begin()
        with pytest.raises(RuntimeError, match="目录锁"):
            # report 模式不持目录锁 ⇒ 不许在它上面做快照（复用不到锁）
            opened.snapshot(tmp_path / "nested")
    finally:
        opened.close()

    assert target.stat().st_size == original + 7
    assert _bytes_of(snap) == before


def test_report_tails_are_deterministic_and_an_exact_size_is_not_a_tail(tmp_path):
    """`recovered_tails`：文件名 + 字节数、**顺序确定**；`want == size` 不出条目。

    "顺序确定"要跨**进程**测：同一进程里 `list(set(...))` 的迭代序也一样，
    只有换 `PYTHONHASHSEED` 才把"其实没排序"暴露出来（4 个 seed 里总有一个不同）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.close()

    tails_spec = {
        "commits.log": 2,
        "question.rows": 7,
        "vectors.ids": 3,
        "vectors.seg": 4,
        "versions.log": 1,
    }
    for name, n_bytes in tails_spec.items():
        _append(tmp_path / name, n_bytes)
    expected = sorted(tails_spec.items())

    opened = mm.MultiModelStore(tmp_path, embedding=None, recover="report")
    try:
        tails = list(opened.recovered_tails)
    finally:
        opened.close()

    assert tails == expected, "必须逐个文件报出来，且按文件名排序"
    assert tails == sorted(tails), "顺序必须显式有序（不是集合的迭代序）"
    assert all(size > 0 for _name, size in tails), (
        "`want == size` 时不许报『要截 0 字节』——那一格根本没有条目")

    # 跨进程：换 PYTHONHASHSEED，同一份坏库的输出必须逐字相同
    src = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
    library = os.path.abspath(str(tmp_path))
    code = (
        "import sys\n"
        f"sys.path.insert(0, {src!r})\n"
        "import sentidb.multimodel as mm\n"
        f"opened = mm.MultiModelStore({library!r}, embedding=None, recover='report')\n"
        "print(list(opened.recovered_tails))\n"
        "opened.close()\n"
    )
    outputs = []
    for seed in ("0", "1", "2", "3"):
        proc = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True,
            env={**os.environ, "PYTHONHASHSEED": seed}, cwd=library)
        assert proc.returncode == 0, proc.stderr
        outputs.append(proc.stdout.strip())
    assert len(set(outputs)) == 1, f"换 hash seed 之后顺序变了：{outputs}"
    assert outputs[0] == repr(expected), outputs[0]


def test_recover_only_accepts_truncate_or_report(tmp_path):
    """拼错的模式**不许**静默退回缺省：那会让"我要禁写"变成"我悄悄截断"。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()
    for value in ("lenient", "REPORT", None, 0, True):
        with pytest.raises(ValueError, match="recover"):
            mm.MultiModelStore(tmp_path, embedding=None, recover=value)


def test_report_mode_does_not_create_the_directory(tmp_path):
    """report 模式**不替你造目录**：开一个不存在的路径本身也是写盘。"""
    missing = tmp_path / "nope"
    with pytest.raises(FileNotFoundError):
        mm.MultiModelStore(missing, embedding=None, recover="report")
    assert not missing.exists()


def test_report_mode_cannot_read_rows_whose_segment_has_a_tail(tmp_path):
    """no-truncate 的直接后果：脏段**读不了行**，只能看 tails 报告。

    这不是"再修一下就能读"：report 模式不截断，而 `RowSegment._scan()` 扫**整份**
    文件、在尾巴上解析失败。所以那个 kind 上的 `all_rows` / `rows_in` / `get_row` /
    `verify` 都会抛 `ValueError`——想要可读的副本请用 `recover="truncate"` 打开
    （活库不要这么做：截的是活库的字节）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    store.close()
    _append(tmp_path / "question.rows", 7)

    opened = mm.MultiModelStore(tmp_path, embedding=None, recover="report")
    try:
        assert opened.recovered_tails == [("question.rows", 7)]
        attempts = {
            "all_rows": lambda: opened.all_rows("question"),
            "rows_in": lambda: opened.rows_in("question"),
            "get_row": lambda: opened.get_row(EntityKey("question", 9001)),
            "verify": lambda: opened.verify(),
        }
        for name, attempt in attempts.items():
            with pytest.raises(ValueError):
                attempt()
    finally:
        opened.close()


def test_an_unsealed_graph_is_copied_not_linked(tmp_path):
    """**未封存**的 `.edges` 必须 copy：它还能追加，link 会让快照跟着活库变。

    计划里的变异"全部 `os.link`（含未封存段）"由这一条杀——上面那条封存图用例
    杀不了它（那条段本来就已经封住了）。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_user(store, 0, "a")
    _put_user(store, 1, "b")
    _put_user(store, 2, "c")
    store.put_edge("follow", EntityKey("user", _uid(0)), EntityKey("user", _uid(1)))
    store.snapshot(snap)

    assert (snap / "follow.edges").stat().st_ino != (live / "follow.edges").stat().st_ino, (
        "未封存的边段永远可追加，与活库共享 inode 就是『快照跟着活库变』")
    before = hashlib.sha256((snap / "follow.edges").read_bytes()).hexdigest()

    # 活库在这条**未封存**段上再加一条边并提交
    store.put_edge("follow", EntityKey("user", _uid(0)), EntityKey("user", _uid(2)))
    assert store.edge_count("follow") == 2
    store.close()

    assert hashlib.sha256((snap / "follow.edges").read_bytes()).hexdigest() == before
    opened = mm.MultiModelStore(snap, embedding=None, recover="report")
    try:
        assert opened.edge_count("follow") == 1, "快照必须停在拷走那一刻（1 条边）"
        assert opened.out_neighbors(EntityKey("user", _uid(0))) == [
            EntityKey("user", _uid(1))]
    finally:
        opened.close()


def test_the_snapshot_copies_only_the_committed_prefix(tmp_path):
    """快照 = **已提交状态**：源库里未提交的孤儿尾巴不许被带进快照。

    带进来的后果不是"多几字节"：report 模式**不截断**，`RowSegment._scan()` 会在
    那个尾巴上解析失败 ⇒ 快照**打不开**（而它是我们的备份）。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")
    committed = json.loads((live / "commit.json").read_text(
        encoding="utf-8"))["lengths"]["question.rows"]
    _append(live / "question.rows", 7)          # 绕过对象写一段未提交的尾巴

    store.snapshot(snap)
    store.close()

    assert (snap / "question.rows").stat().st_size == committed, (
        "快照只该拷提交点里那一段（`commit.json.lengths`）")
    opened = mm.MultiModelStore(snap, embedding=None, recover="report")
    try:
        assert len(opened.all_rows("question")) == 1
        assert opened.recovered_tails == []
    finally:
        opened.close()


def test_a_sealed_edge_with_an_orphan_tail_is_copied_as_the_committed_prefix(tmp_path):
    """封存段也**有**孤儿尾巴时不能 link：link 会把尾巴带进快照 ⇒ 快照打不开。

    `lengths` 说 17 字节（= 1 条边），盘上 22 字节（绕过对象多写了 5 B）。
    `.edges` 是定长记录 ⇒ 尾巴不是一条记录、也不在提交点里；CSR 是按 17 字节
    （封存那一刻）建的 ⇒ 前缀 copy 与它自洽。link 的话，打开快照时 `GraphSegment`
    会报"边段大小不是记录长度的整数倍"（**快照打不开**，比"只拷已提交前缀"更坏）。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_user(store, 0, "a")
    _put_user(store, 1, "b")
    store.put_edge("follow", EntityKey("user", _uid(0)), EntityKey("user", _uid(1)))
    store.seal_graph("follow")

    committed = json.loads((live / "commit.json").read_text(
        encoding="utf-8"))["lengths"]["follow.edges"]
    _append(live / "follow.edges", 5)
    assert (live / "follow.edges").stat().st_size == committed + 5

    store.snapshot(snap)
    store.close()

    assert (snap / "follow.edges").stat().st_size == committed, (
        "有孤儿尾巴的封存段必须退回『前缀 copy』，link 会把尾巴带进快照")
    assert (snap / "follow.edges").stat().st_ino != (live / "follow.edges").stat().st_ino

    opened = mm.MultiModelStore(snap, embedding=None, recover="report")
    try:
        assert opened.edge_count("follow") == 1, "快照必须打得开、边数是提交点里那一条"
    finally:
        opened.close()
    segment = GraphSegment(snap / "follow.edges", create=False)
    try:
        assert mm.graph_gaps(segment) == ()
    finally:
        segment.close()


def test_a_cross_device_link_falls_back_to_copy(tmp_path, monkeypatch):
    """`os.link` 跨卷抛 `OSError`（Windows `WinError 17` / POSIX `EXDEV`）⇒ 退回 copy。

    真实库有封存的 `follow` ⇒ 备份到另一块盘必踩这一格；不兜住的话**整份快照失败**。
    封存段在 link 那一刻不可变 ⇒ copy 与 link 的字节完全一样。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_user(store, 0, "a")
    _put_user(store, 1, "b")
    store.put_edge("follow", EntityKey("user", _uid(0)), EntityKey("user", _uid(1)))
    store.seal_graph("follow")

    def boom(*_args, **_kwargs):
        raise OSError(17, "不允许跨卷硬链接")

    monkeypatch.setattr(mm.os, "link", boom)

    store.snapshot(snap)
    store.close()

    assert (snap / "follow.edges").is_file()
    assert (snap / "follow.edges").stat().st_ino != (live / "follow.edges").stat().st_ino
    assert (snap / "follow.edges").stat().st_size == (live / "follow.edges").stat().st_size
    opened = mm.MultiModelStore(snap, embedding=None, recover="report")
    try:
        assert opened.edge_count("follow") == 1
        assert opened.out_neighbors(EntityKey("user", _uid(0))) == [
            EntityKey("user", _uid(1))]
    finally:
        opened.close()


def test_the_snapshot_copies_both_tombstone_families_and_vector_dead_records(tmp_path):
    """快照必须带上**事实性**的墓碑/死行文件，且语义正确。

    这三种文件最容易"看起来拷了、其实跳过"（它们是 `.del` / `.log`，不是段主文件）：
    `<kind>.rows.del`（行墓碑）、`<关系名>.del`（边墓碑）、`vector_dead.log`（向量死行）。
    少任何一份，快照里被删的行/边/向量都会**复活**，而 `edge_count`/`row count`
    的读数看起来仍然对。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_question(store, 1, "keep")
    _put_question(store, 2, "gone")
    _put_user(store, 0, "a")
    _put_user(store, 1, "b")
    _put_user(store, 2, "c")
    store.put_edge("follow", EntityKey("user", _uid(0)), EntityKey("user", _uid(1)))
    store.put_edge("follow", EntityKey("user", _uid(0)), EntityKey("user", _uid(2)))
    store.seal_graph("follow")
    store.delete_many([EntityKey("question", 2)])          # 行墓碑 + 向量死记录
    store.delete_many([EntityKey("user", _uid(1))])        # user 行墓碑 + 边墓碑

    lengths = json.loads((live / "commit.json").read_text(
        encoding="utf-8"))["lengths"]
    for name in ("question.rows.del", "vector_dead.log", "follow.del",
                 "user.rows.del"):
        assert name in lengths and lengths[name] > 0, f"夹具没造出 {name}（长度表里没有）"

    store.snapshot(snap)
    store.close()

    for name in ("question.rows.del", "vector_dead.log", "follow.del",
                 "user.rows.del"):
        copied = snap / name
        assert copied.is_file(), f"快照漏了 {name}"
        assert copied.stat().st_size == lengths[name], (
            f"{name} 的长度必须等于提交点里那一段（多/少都说明拷错了）")
        assert copied.read_bytes() == (live / name).read_bytes()[:lengths[name]]

    opened = mm.MultiModelStore(snap, embedding=None, recover="report")
    try:
        # 行：删掉的那一行在快照里仍然不可见；另一行还在
        assert [row.get("src_id") for _key, row in opened.all_rows("question")] == [1]
        assert opened.get_row(EntityKey("question", 2)) is None
        # 向量：被删实体的向量行是死的（I-MODEL 仍然恰好一行活向量/身份）
        assert set(opened.vector_live_rows()) == {EntityKey("question", 1)}
        # 边：只有 (u0, u2) 还活着；(u0, u1) 的墓碑必须生效
        assert opened.edge_count("follow") == 1
        assert opened.out_neighbors(EntityKey("user", _uid(0))) == [
            EntityKey("user", _uid(2))]
        assert opened.in_neighbors(EntityKey("user", _uid(1))) == []
        # 封存之后删过边 ⇒ 快照里那份 CSR 已经过期（D-37）：读得到，但校验必须报出来
        assert opened.verify().structural, "CSR 与墓碑不一致不许静默"
    finally:
        opened.close()


def test_a_failed_snapshot_leaves_no_half_copy(tmp_path, monkeypatch):
    """失败路径：**要么快照目录完整、要么不存在**（不留半成品给下一次误开）。"""
    live = tmp_path / "live"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")

    real = mm.MultiModelStore._copy_prefix
    calls = {"n": 0}

    def boom(source, destination, n_bytes):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("模拟拷到一半失败")
        return real(source, destination, n_bytes)

    monkeypatch.setattr(mm.MultiModelStore, "_copy_prefix", staticmethod(boom))

    fresh = tmp_path / "fresh"
    with pytest.raises(OSError, match="拷到一半"):
        store.snapshot(fresh)
    assert not fresh.exists(), "新建的目标目录失败后必须整个删掉"

    empty = tmp_path / "empty"
    empty.mkdir()
    calls["n"] = 0
    with pytest.raises(OSError, match="拷到一半"):
        store.snapshot(empty)
    assert empty.is_dir() and list(empty.iterdir()) == [], "原本为空的目录要清回空"
    store.close()


# ---------------------------------------------------------------- 目标目录


def test_snapshot_refuses_a_target_that_is_not_empty(tmp_path):
    """快照目标：不存在或为空；**非空 ⇒ 报错**（不许静默覆盖/新旧文件混成一个库）。"""
    live = tmp_path / "live"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    _put_question(store, 9001, "v1")

    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "stale.txt").write_text("old", encoding="utf-8")
    with pytest.raises(ValueError, match="空"):
        store.snapshot(occupied)
    assert (occupied / "stale.txt").read_text(encoding="utf-8") == "old"
    assert not (occupied / "commit.json").exists(), "失败路径不许留半个快照"

    empty = tmp_path / "empty"
    empty.mkdir()                              # 已存在但为空：允许
    store.snapshot(empty)
    assert (empty / "commit.json").is_file()
    assert (empty / "schema.json").is_file()
    store.close()


def test_snapshot_says_it_is_not_a_library_before_it_says_there_is_no_lock(tmp_path):
    """诊断顺序：**先判"是不是库"**，再判"有没有锁"。

    一个还没 `create()` 的空目录没有锁也没有 schema——先报"没有目录锁"会把用户
    引到锁上去查，而真正的原因是"这里根本还不是一个库"。
    """
    store = mm.MultiModelStore(tmp_path / "empty", embedding=None)   # 建目录，未 create
    try:
        with pytest.raises(ValueError, match="多模型库|schema.json"):
            store.snapshot(tmp_path / "snap")
    finally:
        store.close()
    assert not (tmp_path / "snap").exists()
