"""`HISTORY OF <key>`：版本序列、内容摘要、墓碑状态、时间三件套。

判据来源：spec-1 §6.2 / §6.3 / §7；`DECISIONS` D-13（epilog 第一段）。

## 摘要**不许**吐正文

「不吐正文」不是"字段名别叫 title"：把整条 payload 塞进 `.payload` / `.row` /
`__repr__`、或把正文拼进摘要，按字段名查的断言照样绿。所以这里钉两件事——
**字段集相等** + **正文串不出现在序列化结果里**（charter §9-2）。

## 时间：展示层唯一时区 = `Asia/Shanghai`（spec-1 §6.3）

表格里的入库时间必须带 `+08:00`（`ZoneInfo("Asia/Shanghai")`），**不是** `Z`；
JSON 里的 `committed_at` 是 epoch 整数（读数，不动）。夹具把时钟钉死在一个 epoch，
好让"格式"本身成为判据（而不是只看"有个时间"）。
"""
import argparse
import dataclasses
import hashlib
import json
import re
from pathlib import Path

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm
from sentidb.storage.segment_kind import Corrupt

#: 固定时钟：`1700000000` = 2023-11-15T06:13:20+08:00（Asia/Shanghai）。
FIXED_EPOCH = 1700000000
FIXED_SHANGHAI = "2023-11-15T06:13:20+08:00"


def put_q(store, src_id, title, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec)


def _main_as_logged_in(tmp_path, argv: list[str]) -> int:
    """跑 `mm-history` 之前先**真的**登录一次（T-d 起 `mm-*` 一律要求登录）。

    走 `appdb` 的 API 而不是 `mm-login`：后者会往 stdout 打字，而这些用例正在断言
    `mm-history` 的输出。绑定的 store 取 argv 里那个 `--store`——命令层会校验
    "一个 app.db 只服务一个库"（`appdb.current_session(store=…)`），所以这里必须绑对
    那个库，不能随手拿一个存在的目录糊过去。
    """
    from sentidb import appdb
    from sentidb.cli import main

    store = Path(argv[argv.index("--store") + 1])
    # app.db **放在 store 目录之外**：这些用例里 `tmp_path` 往往就是 store 本身，而
    # `test_..._does_not_write_the_store` 那几条会把整个目录做字节快照——把凭据放进
    # 被测目录会让"读命令不写盘"的判据变红，而那不是被测行为。
    app_db = Path(tmp_path).parent / (Path(tmp_path).name + "-authz") / "app.db"
    if app_db.is_file():
        connection = appdb.connect(app_db)
        try:
            row = connection.execute(
                "SELECT id FROM principal WHERE name = ?", ("alice",)).fetchone()
            principal_id = int(row[0])
        finally:
            connection.close()
    else:
        principal_id = appdb.bootstrap_admin(app_db, "alice", "pw")
    appdb.write_session(app_db, principal_id, store=store)
    return main([*argv, "--app-db", str(app_db)])


def _versions_json(out: str) -> dict:
    """`mm-history --json` 的 stdout **整体**就是一个 JSON 对象。

    `--json` 是 opt-in：默认形态只有人读的表（**没有**裸 JSON），所以这里不再"取最后一行"
    ——那是旧行为（无条件在表后打一行 JSON）的读法，也正是要修掉的那个缺陷。
    """
    assert out.strip(), "CLI 一条都没打印"
    return json.loads(out)


def _snapshot(root) -> dict:
    """目录的**递归**字节快照（只记文件，键是相对路径）：用来断"读命令不写盘"。"""
    return {str(path.relative_to(root)): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()}


def _subparser(name: str):
    from sentidb import cli as cli_module

    parser = cli_module._build_parser()
    subs = next(action for action in parser._actions
                if isinstance(action, argparse._SubParsersAction))
    return subs.choices[name]


# ---------------------------------------------------------------- 引擎层


def test_history_lists_every_version_with_seq_and_digest(tmp_path):
    """三个 seq 三个值 ⇒ 三版；每版带 `seq` 与**摘要**（不吐正文）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    put_q(store, 9001, "v3", [0.9, 0.1, 0.2, 0.3])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        versions = again.history_of(EntityKey("question", 9001))
        assert [v.seq for v in versions] == [1, 2, 3], "按 seq 升序、一版一条"
        assert all(v.kind == "question" and v.src_id == 9001 for v in versions)
        assert {f.name for f in dataclasses.fields(versions[0])} == {
            "seq", "kind", "src_id", "digest", "n_bytes",
            "dead_seq", "created_at", "updated_at", "committed_at"}
        blob = json.dumps([dataclasses.asdict(v) for v in versions], ensure_ascii=False)
        assert "v1" not in blob and "v2" not in blob and "v3" not in blob, \
            "摘要**不许**吐正文（正文只能由 read_raw 另取）"
    finally:
        again.close()


def test_the_digest_is_the_payload_sha256(tmp_path):
    """spec-1 §13：摘要 = `payload` 的 sha256 ⇒ **可复算**，且**不含 4 B 前缀**。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        v = again.history_of(EntityKey("question", 9001))[0]
        raw = again.read_raw("question", 0)               # T-g：返回 payload、不含前缀
        assert v.digest == hashlib.sha256(raw).hexdigest()
        assert v.n_bytes == len(raw)
    finally:
        again.close()


def test_a_deleted_version_is_marked_dead(tmp_path):
    """墓碑状态：被后续版本换掉的那一版要标出来（`dead_seq` 非 `None`）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        vs = again.history_of(EntityKey("question", 9001))
        assert (vs[0].dead_seq, vs[1].dead_seq) == (2, None)
    finally:
        again.close()


def test_missing_time_axes_are_null_not_invented(tmp_path):
    """spec-1 §7：**缺的记 `null`**。`question` 没有 `updated_at` ⇒ 它必须是 `None`。

    红的样子：用入库时间（`commits.log`）去顶替 `updated_at`——那两件事问的不是一回事。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        v = again.history_of(EntityKey("question", 9001))[0]
        assert v.updated_at is None, "平台没给就是 null，不许用入库时间顶替"
        assert v.committed_at is not None, "入库时间（commits.log）是另一个读数，必须有"
    finally:
        again.close()


def test_the_payload_time_columns_are_reported_not_substituted(tmp_path, capsys):
    """`created_at` / `updated_at` 从 **payload** 取；入库时间是**另一个**读数。

    红的样子：把 `committed_at` 写成 `created_at`（或反向顶替）——两者的类型与来源都不同。
    应用时间在 CLI 表里**按 payload 原样显示**（用户数据不按库时区改写）。
    """
    import sentidb.cli as cli

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create(schema={"question": ("src_id", "title", "created_at", "updated_at")})
    store.put(EntityKey("question", 9001),
              row={"src_id": 9001, "title": "v1",
                   "created_at": "2023-01-01T00:00:00Z",
                   "updated_at": "2023-02-02T00:00:00Z"},
              vector=[0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        v = again.history_of(EntityKey("question", 9001))[0]
        assert v.created_at == "2023-01-01T00:00:00Z"
        assert v.updated_at == "2023-02-02T00:00:00Z"
        assert v.committed_at == again.committed_at(1)
        assert isinstance(v.committed_at, int), \
            "入库时间是 epoch 秒（commits.log），不是 payload 里的字符串"
    finally:
        again.close()

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json"])
    out = capsys.readouterr().out
    assert code == 0
    assert "2023-01-01T00:00:00Z" in out and "2023-02-02T00:00:00Z" in out, \
        "应用时间按 payload 原样显示（它自己的 Z 不改写）"


def test_two_entities_of_the_same_kind_in_one_batch_each_get_one_version(tmp_path):
    """**第二条审查的 B-3**：同一笔里两个**不同实体** ⇒ **各一版**，不许被合并成一条区间。

    `versions-by-key.tsv` 是**一行一个区间、只带一个 `src_id`**。若 T-c 的合并规则允许跨 key，
    这条 2 宽区间只能写其中一个 `src_id` ⇒ **另一个 key 凭空少一版**，而没有任何判据抓得到。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("question", 9002), row={"src_id": 9002, "title": "b"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        a = again.history_of(EntityKey("question", 9001))
        b = again.history_of(EntityKey("question", 9002))
        assert len(a) == 1 and len(b) == 1, f"两个实体各一版，实际 a={len(a)} b={len(b)}"
        assert (a[0].src_id, b[0].src_id) == (9001, 9002)
        assert a[0].digest != b[0].digest, "两版正文不同 ⇒ 摘要必须不同"
    finally:
        again.close()


def test_a_wide_range_is_expanded_into_one_version_per_row(tmp_path):
    """`n_rows > 1` 的区间**必须展开成 N 版**（同一个 key 在同一笔里写两次）。

    红的样子：一个区间算一版 ⇒ 静默丢掉一版；或把两行合成一条（摘要对不上）。
    这条**不许**只在 `n_rows == 1` 的夹具上测——那种夹具对"展开"这件事恒真。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "b"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        recs = [r for r in again.version_records() if r.kind == "question"]
        assert len(recs) == 1 and recs[0].n_rows == 2, f"夹具应当是 1 条 2 宽区间：{recs}"
        vs = again.history_of(EntityKey("question", 9001))
        assert len(vs) == 2, f"一条 2 宽区间 = 两版，实际 {len(vs)} 版"
        assert [v.seq for v in vs] == [1, 1], "两条同属那一笔提交"
        # 同 seq 内按**行号**升序：a 先写、b 后写
        assert vs[0].digest == hashlib.sha256(again.read_raw("question", 0)).hexdigest()
        assert vs[1].digest == hashlib.sha256(again.read_raw("question", 1)).hexdigest()
        assert vs[0].digest != vs[1].digest
        assert (vs[0].dead_seq, vs[1].dead_seq) == (1, None)
    finally:
        again.close()


def test_a_key_with_no_versions_is_an_empty_sequence(tmp_path):
    """查一个**从没写过**的 key ⇒ 空序列（不是 `Corrupt`、也不是"库不存在"）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.history_of(EntityKey("question", 123456)) == ()
    finally:
        again.close()


def test_versions_are_ordered_by_seq_not_by_row_number(tmp_path):
    """版本序按 **`seq`**，不是按行号（行号顺序与 seq 顺序相反时只有前者对）。

    ⚠️ 追加式行段里，同一个 key 的后一版行号**总是更大** ⇒ "行号序"与"seq 序"在正常库上
    同向、杀不掉"按 `start_row` 排"的变异。所以这里手工把派生索引两条线的 `seq`
    **对调**（`versions-by-key.tsv` 是派生索引，改它不违反行段的追加不变式）：
    行 0 记成 seq 2、行 1 记成 seq 1 ⇒ **行号序与 seq 序相反**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    index = tmp_path / "versions-by-key.tsv"
    lines = index.read_text(encoding="utf-8").splitlines(keepends=True)
    assert len(lines) == 2, lines
    swapped = []
    for line, seq in zip(lines, ("2", "1")):
        columns = line.rstrip("\n").split("\t")
        columns[-1] = seq
        swapped.append("\t".join(columns) + "\n")
    # 写**字节**，不用 `write_text`：Windows 上它会把 `\n` 翻成 `\r\n`，
    # 文件比提交点长 2 字节 ⇒ 先被 `_recover` 截到行中间，测的就不是排序了。
    index.write_bytes("".join(swapped).encode("utf-8"))

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        vs = again.history_of(EntityKey("question", 9001))
        expected = [hashlib.sha256(again.read_raw("question", 1)).hexdigest(),
                    hashlib.sha256(again.read_raw("question", 0)).hexdigest()]
        assert [v.digest for v in vs] == expected, \
            f"应按 seq 升序（行 1 的 seq=1 在前），实际 {[v.seq for v in vs]}"
        assert [v.seq for v in vs] == [1, 2]
    finally:
        again.close()


def test_history_of_opens_one_row_segment_for_any_number_of_versions(tmp_path,
                                                                   monkeypatch):
    """**性能判据**：段构造次数**不随版本数增长**（N=5 与 N=50 各给一个读数）。

    逐版 `read_raw()` + `row_dead_seq()` 会在"库刚打开、`_rows` 里没有这个段"时
    **每版重开一次 `RowSegment`**（每次 `_scan()` 整段）——纯 `history_of` 就是
    **2N 次打开**（20 版 → 40 次；早期实测的 41 次里多的一次是 `rows_in()` 的开段，
    不属于这条路径），正是本项目栽过两次的 O(N²) 形状。修法是一次性只读句柄。
    """
    counts = {}
    real = mm.RowSegment

    for n in (5, 50):
        root = tmp_path / f"n{n}"
        root.mkdir()
        store = mm.MultiModelStore(root, embedding=None)
        store.create()
        for i in range(n):
            put_q(store, 9001, f"v{i}", [0.1, 0.2, 0.3, 0.4])
        store.close()

        opened = []

        class _Spy:
            def __init__(self, *args, **kwargs):
                opened.append(args[0] if args else kwargs.get("path"))
                self._inner = real(*args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def __len__(self):
                return len(self._inner)

        again = mm.MultiModelStore(root, embedding=None)
        try:
            with monkeypatch.context() as mp:
                mp.setattr(mm, "RowSegment", _Spy)
                assert len(again.history_of(EntityKey("question", 9001))) == n
        finally:
            again.close()
        counts[n] = len(opened)

    assert counts[5] == counts[50], f"段构造次数随 N 增长了：{counts}"
    assert counts[50] <= 1, f"N=50 只该开 1 次段，实际 {counts[50]} 次"


def test_a_row_only_tombstone_is_reported_without_any_vector_record(tmp_path):
    """**墓碑状态只许来自行侧**：`user` 没有向量投影，死了也必须报出 `dead_seq`。

    红的样子：拿 `vector_dead_records()` 去填 `dead_seq`——在"行/向量同时有墓碑"的夹具上
    恒等价（两边的 `seq` 恰好相同），只有**行墓碑、零向量记录**的库能把它们分开。
    """
    user_id = "0123456789abcdef0123456789abcdef"        # user 的 id 空间是 hex
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_row(EntityKey("user", user_id), {"src_id": user_id, "name": "n"})
    store.delete_many([EntityKey("user", user_id)])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        vs = again.history_of(EntityKey("user", user_id))
        assert len(vs) == 1, vs
        assert (vs[0].seq, vs[0].dead_seq) == (1, 2), \
            f"行侧墓碑必须报出来，实际 {vs[0]!r}"
        assert again.vector_dead_records() == (), "这个夹具里**一条向量都没有**"
        assert again.read_committed().vectors() == {}
    finally:
        again.close()


def test_history_of_refuses_a_key_that_is_not_an_entity_key(tmp_path):
    """`None` / 非 `EntityKey` ⇒ `ValueError`（不是 `AttributeError`/`Corrupt`）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(ValueError, match="不能是 None"):
            again.history_of(None)
        with pytest.raises(ValueError, match="必须是 EntityKey"):
            again.history_of(("question", 9001))
    finally:
        again.close()


def test_history_of_refuses_a_kind_without_a_row_projection(tmp_path):
    """`follow` 没有行段/版本行 ⇒ 当场 `ValueError`，不是空序列、也不是 `Corrupt`。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        key = EntityKey("follow", ("0123456789abcdef0123456789abcdef",
                                   "fedcba9876543210fedcba9876543210"))
        with pytest.raises(ValueError, match="没有关系投影"):
            again.history_of(key)
    finally:
        again.close()


def test_a_hex_id_kind_is_looked_up_by_its_sort_key(tmp_path):
    """`user` 的 id 是 hex（文本）——索引键那一列要**正算去查**，不是按数字格式化。"""
    user_id = "0123456789abcdef0123456789abcdef"
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_row(EntityKey("user", user_id), {"src_id": user_id, "name": "n"})
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        vs = again.history_of(EntityKey("user", user_id))
        assert len(vs) == 1
        assert (vs[0].kind, vs[0].src_id) == ("user", user_id)
        assert vs[0].digest == hashlib.sha256(again.read_raw("user", 0)).hexdigest()
    finally:
        again.close()


def test_same_seq_non_contiguous_intervals_are_two_versions(tmp_path):
    """同一笔里"同 key 写两次、中间夹了别的实体" ⇒ 两条**同 seq、行号不连续**的区间。

    只处理 `n_rows > 1` 的宽区间是不够的：这里每条区间宽度都是 1、`seq` 相同，
    展开必须按**区间**而不是按 `seq` 归并（归并会静默丢一版）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("question", 9002), row={"src_id": 9002, "title": "b"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "c"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        recs = [r for r in again.version_records()
                if r.kind == "question" and r.start_row in (0, 2)]
        assert sorted((r.start_row, r.n_rows, r.seq) for r in recs) == \
            [(0, 1, 1), (2, 1, 1)], recs
        vs = again.history_of(EntityKey("question", 9001))
        assert [v.seq for v in vs] == [1, 1]
        assert [v.digest for v in vs] == [
            hashlib.sha256(again.read_raw("question", 0)).hexdigest(),
            hashlib.sha256(again.read_raw("question", 2)).hexdigest()]
    finally:
        again.close()


def test_a_new_commit_is_visible_to_the_same_open_store(tmp_path):
    """同一 store 里提交一笔、再读一次 ⇒ 新版本必须出现（读缓存跟着提交点失效）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
        assert [v.seq for v in store.history_of(EntityKey("question", 9001))] == [1]
        put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
        assert [v.seq for v in store.history_of(EntityKey("question", 9001))] == [1, 2]
    finally:
        store.close()


def test_history_and_the_public_ports_share_the_row_read_helpers(tmp_path, monkeypatch):
    """M2：`history_of` 与 `read_raw` / `row_dead_seq` 走**同一份**行读 helper。

    红的样子：`history_of` 直接 `segment.read_raw()` / `segment.death_seq_of()` ——
    当前字节语义一致（对拍会绿），但将来公开口加门（T-h 那种）时 HISTORY 不会继承。
    这里用 spy 数调用：两版 history 各 2 次 + 公开口各 1 次 = 3 / 3。
    """
    from sentidb.multimodel import MultiModelStore

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    calls = {"bytes": 0, "death": 0}
    real_bytes = MultiModelStore._row_bytes_of_segment
    real_death = MultiModelStore._row_death_of_segment

    def spy_bytes(self, *args, **kwargs):
        calls["bytes"] += 1
        return real_bytes(self, *args, **kwargs)

    def spy_death(self, *args, **kwargs):
        calls["death"] += 1
        return real_death(self, *args, **kwargs)

    monkeypatch.setattr(MultiModelStore, "_row_bytes_of_segment", spy_bytes)
    monkeypatch.setattr(MultiModelStore, "_row_death_of_segment", spy_death)

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert len(again.history_of(EntityKey("question", 9001))) == 2
        again.read_raw("question", 0)
        again.row_dead_seq("question", 0)
    finally:
        again.close()
    assert calls == {"bytes": 3, "death": 3}, calls


def test_a_truncated_row_segment_is_corrupt_not_indexerror(tmp_path, capsys):
    """行段被截成 0 字节（提交点仍记着行数）⇒ `Corrupt`；CLI 打「库损坏」、无 Traceback。

    红的样子：不加形状门 ⇒ `RowSegment.read_raw()` 抛 `IndexError`，`main()` 不接
    ⇒ 用户看到 Traceback；而且那句话把「库坏了」说成「行号越界」，诊断指错方向。
    用 `read_raw` / `row_dead_seq` 也断一遍：门在共用 helper 里，三个口一起继承。

    **F1 扩大了这条判据的范围**：`read_committed()` / `read_uncommitted()` /
    `get_row()` / `AS OF` 视图这**四个默认读口**也走同一份形状门（spec-1 §10.1
    「行段字节读不到 ⇒ `Corrupt`，三个读口一视同仁、只在共用入口判一次」）。
    截短（盘上字节比提交点短）是**字节门**能抓的那一格 ⇒ `get_row()` 的 O(1) 路径也在内。
    """
    import sentidb.cli as cli

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()
    with open(tmp_path / "question.rows", "wb"):
        pass                                    # 0 字节：提交过的行整份不见了

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt, match="committed_rows"):
            again.history_of(EntityKey("question", 9001))
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_raw("question", 0)
        with pytest.raises(Corrupt, match="committed_rows"):
            again.row_dead_seq("question", 0)
        # ── F1：三个默认读口 ──
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_committed()
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_uncommitted()
        with pytest.raises(Corrupt, match="committed_rows"):
            again.get_row(EntityKey("question", 9001))
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_at(again.head).all_keys()
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_at(again.head).get_row(EntityKey("question", 9001))
    finally:
        again.close()

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json"])
    err = capsys.readouterr().err
    assert code == 4, err          # EXIT_CORRUPT：handler 自己接住也走码表那一档
    assert "库损坏" in err, err
    assert "提交过的行不见了" in err, err
    assert "Traceback" not in err


def test_a_missing_row_segment_is_corrupt_not_silently_empty(tmp_path, capsys):
    """`<kind>.rows` 整份不见了（提交点说有过版本行）⇒ `Corrupt`，不是空序列/零版本。"""
    import sentidb.cli as cli

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()
    (tmp_path / "question.rows").unlink()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt, match="不存在"):
            again.history_of(EntityKey("question", 9001))
    finally:
        again.close()

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json"])
    err = capsys.readouterr().err
    assert code == 4, err
    assert "库损坏" in err, err
    assert "Traceback" not in err


def test_a_truncated_row_segment_gives_the_same_code_at_any_cut_point(tmp_path, capsys):
    """**同一个损坏症状 ⇒ 同一个码**：截在长度前缀中间 / 前缀末尾 / 记录边界都给 **4**。

    红的样子（审查实测的那一格）：截在**长度前缀中间**时走 `row_segment._scan` 的裸
    `ValueError` ⇒ 兜底那一档 ⇒ **1**；而截到**记录边界**时由多模型库的形状门抛
    `Corrupt` ⇒ **4**——同一份坏库，两个码判"该不该报修"。修法是把 `_scan`（与
    `read_raw`）的截断/形状错误也改成 `Corrupt`（D-29/D-33 的"截断只报 `Corrupt`"
    口径在行段这半边补做；`Corrupt` 是 `ValueError` 子类，既有 `pytest.raises(ValueError)`
    一条都不用改）。

    三个截点分别走**不同的报错处**，所以断言也分开：
    * 2 字节 ⇒ `_scan` 的"连长度前缀都不完整"；
    * 4 字节 ⇒ `_scan` 的"被截断了"（前缀完整、载荷不在）；
    * 一整行 ⇒ `_scan` 过得去，由**形状门**报"提交过的行不见了"。
    """
    import struct

    import sentidb.cli as cli

    def build(name: str, rows: int) -> "Path":
        root = tmp_path / name
        store = mm.MultiModelStore(root, embedding=None)
        store.create()
        for i in range(rows):
            put_q(store, 9001 + i, f"v{i}", [0.1, 0.2])
        store.close()
        return root

    def code_of(root) -> "tuple[int, str]":
        got = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(root)])
        return got, capsys.readouterr().err

    mid = build("mid", rows=1)
    (mid / "question.rows").write_bytes((mid / "question.rows").read_bytes()[:2])
    code, err = code_of(mid)
    assert code == 4, err
    assert "长度前缀都不完整" in err, err
    assert "Traceback" not in err

    head = build("head", rows=1)
    (head / "question.rows").write_bytes((head / "question.rows").read_bytes()[:4])
    code, err = code_of(head)
    assert code == 4, err
    assert "被截断" in err, err

    edge = build("edge", rows=2)
    data = (edge / "question.rows").read_bytes()
    (edge / "question.rows").write_bytes(data[:4 + struct.unpack("<I", data[:4])[0]])
    code, err = code_of(edge)
    assert code == 4, err
    assert "提交过的行不见了" in err, err


def test_the_dead_boundary_is_one_predicate():
    """"死没死"只有一份实现：`dead == seq` 已经死了，`dead > seq` 还活着。"""
    assert mm._alive_at(None, 5) is True
    assert mm._alive_at(6, 5) is True
    assert mm._alive_at(5, 5) is False, "死在那一次的版本，在那一刻已经不在视图里"
    assert mm._visible_at(1, 5, 5) is False
    assert mm._visible_at(1, 5, 4) is True


# ---------------------------------------------------------------- CLI


def test_mm_history_runs_from_the_cli_and_does_not_print_the_body(tmp_path, capsys):
    """**CLI 交付物必须有判据**：六处清单只验"名字在不在"，**不验这条命令跑不跑、印什么**。

    红的样子：handler 直接 `return 0` ⇒ 六处全绿、这条红（打印里既没有 `seq` 也没有 digest）。

    **两种形态分开断**（`--json` 是 opt-in）：
    * 默认 ⇒ 人读的表（seq / digest 在）+ 正文不在 + **`"versions"` 不出现**；
    * `--json` ⇒ stdout **整体**可 `json.loads`，键与字段就是契约那一套。
    """
    import sentidb.cli as cli

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    argv = ["mm-history", "question", "9001", "--store", str(tmp_path)]
    code = _main_as_logged_in(tmp_path, argv)
    out = capsys.readouterr().out
    assert code == 0
    assert "1" in out and "2" in out, "两版的 seq 要出现在输出里"
    assert "v1" not in out and "v2" not in out, "**正文不许出现在 CLI 输出里**"
    assert '"versions"' not in out, "默认形态**不许**附带裸 JSON（JSON 归 --json）"

    code = _main_as_logged_in(tmp_path, [*argv, "--json"])
    out = capsys.readouterr().out
    assert code == 0
    payload = _versions_json(out)
    assert set(payload) == {"versions"}
    assert [item["seq"] for item in payload["versions"]] == [1, 2]
    assert set(payload["versions"][0]) == {
        "seq", "kind", "src_id", "digest", "n_bytes",
        "dead_seq", "created_at", "updated_at", "committed_at"}


def test_mm_history_defaults_to_head_and_as_of_bounds_the_sequence(tmp_path, capsys):
    """`--as-of` **缺省 = head**（查询层的口径；引擎层 `read_at` 仍要求显式 `seq`）。

    不带 `--as-of` ⇒ 全部已提交版本；`--as-of 1` ⇒ 只报那一刻已经发生的版本，
    且"死在 2"的那一版在 1 那一刻还是活的（`dead_seq` 记 `null`）；**`--as-of 2`**
    （恰好等于死的那一笔）⇒ 它**已经死了**（`dead_seq` 记 2）——这一格是 `>` 与 `>=`
    的分界，必须钉住。
    """
    import sentidb.cli as cli

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json"])
    assert code == 0
    default = _versions_json(capsys.readouterr().out)["versions"]
    assert [item["dead_seq"] for item in default] == [2, None]

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json",
                     "--as-of", "1"])
    out = capsys.readouterr().out
    assert code == 0
    shown = _versions_json(out)["versions"]
    assert [item["seq"] for item in shown] == [1]
    assert shown[0]["dead_seq"] is None, \
        "死在 seq 2 的那一版，在 seq 1 那一刻还是活的"

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json",
                     "--as-of", "2"])
    assert code == 0
    shown = _versions_json(capsys.readouterr().out)["versions"]
    assert [item["dead_seq"] for item in shown] == [2, None], \
        "`dead_seq == as_of` 的那一版**已经死了**（不是'那一刻还活着'）"

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json",
                     "--as-of", "3"])
    err = capsys.readouterr().err
    # **恰好是用法错误（3）**，不是"非 0 就行"：越界是"你问了一个还没发生的时刻"，
    # 属于参数不合法。`mm-version --at` 对同一语义给**同一个码**（`D-78`）；
    # 两处只要有一个漂成 1，这条与 `test_status_version` 的 V5 就会有一个红。
    assert code == 3, f"越界应当是用法错误 3，实际 {code}"
    assert "head" in err, err

    # `s = 0`：新库上"版本化之前"是**空的**（与 T-g 的 `read_at(0)` 同一口径，
    # 不是"读整份"）。退出码仍是 0：空序列是一个答案。迁移库上的完整判据归 spec-6。
    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json",
                     "--as-of", "0"])
    assert code == 0
    assert _versions_json(capsys.readouterr().out)["versions"] == []

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json",
                     "--as-of", "-1"])
    err = capsys.readouterr().err
    assert code != 0
    assert "--as-of" in err, err
    assert "Traceback" not in err


def test_mm_history_shows_the_time_in_asia_shanghai(tmp_path, capsys, monkeypatch):
    """展示层唯一时区 = `Asia/Shanghai`（spec-1 §6.3）：带 `+08:00`，**不是** `Z`。

    两半分开断：**表的「入库时间」那格**是 `+08:00`（默认形态），**JSON 里**是 epoch 整数
    （`--json` 形态）——两处是同一个读数的两种呈现，不是两次独立的时间取值。
    """
    import sentidb.cli as cli

    monkeypatch.setattr(mm.time, "time", lambda: FIXED_EPOCH)
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()
    monkeypatch.undo()

    argv = ["mm-history", "question", "9001", "--store", str(tmp_path)]
    code = _main_as_logged_in(tmp_path, argv)
    out = capsys.readouterr().out
    assert code == 0
    lines = [line for line in out.splitlines() if FIXED_SHANGHAI in line]
    assert len(lines) == 1, out
    assert "Z" not in lines[0], f"不许用 UTC 的 Z：{lines[0]!r}"
    assert "+08:00" in lines[0]

    code = _main_as_logged_in(tmp_path, [*argv, "--json"])
    out = capsys.readouterr().out
    assert code == 0
    assert _versions_json(out)["versions"][0]["committed_at"] == FIXED_EPOCH


def test_mm_history_probes_the_store_before_opening_it(tmp_path, capsys):
    """`--store` 打错 ⇒ **一句人话 + 数据错误（1）**，而且**不许顺手建一个空目录**。

    `code == 1` 是 D-52 的裁定：路径不存在是**数据状态**（库可能还没建、或被移走），
    与 doc 库 `--data-dir` 不存在同一档；3 留给"未登录"那种**写法**问题（门在更前面）。
    红的样子：把 `_open_mm_store` 开头那次 `is_dir()` 删掉 ⇒ `mkdir` 建出目录、命令跑出
    零版本退 0 ⇒ 后三句全红；把它改成 `UsageError` ⇒ 第一句红。
    """
    import sentidb.cli as cli

    missing = tmp_path / "no-such-store"
    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(missing)])
    err = capsys.readouterr().err
    assert code == 1, err
    assert "store 不存在" in err, err
    assert "Traceback" not in err
    assert not missing.exists(), "校验必须在开库之前：不许替用户建一个空目录"

    # 目录**在**、但不是库：交给 store 自己诊断（`_require_schema`），
    # 但同样**一个字节都不许写**——递归快照前后相同。
    bare = tmp_path / "bare-dir"
    bare.mkdir()
    before = _snapshot(bare)
    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(bare)])
    err = capsys.readouterr().err
    assert code != 0
    assert "不是多模型库" in err, err
    assert "Traceback" not in err
    assert _snapshot(bare) == before == {}, "读命令不许写盘（连 schema.json 也不许建）"


def test_mm_history_lets_the_store_explain_a_half_built_library(tmp_path, capsys):
    """半成品库（schema 在、提交点不在）⇒ **store 的两条出路**必须原样见到。

    红的样子：在 `_check_mm_history_store` 里预检 `commit.json` 并抢着报一句"缺
    commit.json"——那会把 `_load_commit` 的"删掉重建 / 从原始数据重建"整段指引盖掉。
    """
    import sentidb.cli as cli

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()
    (tmp_path / "commit.json").unlink()
    before = _snapshot(tmp_path)

    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json"])
    err = capsys.readouterr().err
    assert code != 0
    assert "没有提交点" in err, err
    assert "删掉" in err and "重建" in err, f"必须保留 _load_commit 的两条出路：{err}"
    assert "缺 commit.json" not in err, "不要用一句浅诊断盖掉 store 自己的指引"
    assert "Traceback" not in err
    assert _snapshot(tmp_path) == before, "打开一个已存在目录不许写盘"


def test_mm_history_reports_a_corrupt_store_as_a_sentence_not_a_traceback(tmp_path,
                                                                         capsys):
    """坏库 ⇒「库损坏：<原因>」+ 非零；失败的读**只许截掉孤儿尾巴**，不许写新字节。

    夹具带一条**真的孤儿尾巴**（提交点之外那半条记录），`before` 在 **CLI 首次开库
    之前**拍，快照**递归**。红的样子：CLI 顺手建/写任何文件 ⇒ 快照违反"只截尾"；
    或者孤儿尾巴没被截回提交点 ⇒ `question.rows` 那一格对不上。
    """
    import sentidb.cli as cli

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    commit = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    row_len = commit["lengths"]["question.rows"]
    # 真的孤儿尾巴：半条记录，写在提交点之外（重启时由 `_recover` 截掉）。
    with open(tmp_path / "question.rows", "ab") as handle:
        handle.write(b"\x00\x00\x00\x09orphan")

    index = tmp_path / "versions-by-key.tsv"
    blob = index.read_bytes()
    assert blob.startswith(b"question\t")
    # 同长度改坏**内容**（kind 不认识）：提交点里长度不变，坏的是解析。
    index.write_bytes(b"questio9" + blob[len(b"question"):])

    before = _snapshot(tmp_path)               # CLI **首次**开库之前
    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "9001", "--store", str(tmp_path), "--json"])
    err = capsys.readouterr().err
    assert code == 4, err
    assert "库损坏" in err, err
    assert "Traceback" not in err

    after = _snapshot(tmp_path)
    assert set(after) == set(before), "不许新建/删掉任何文件"
    for name in before:
        if name == "question.rows":
            # 唯一允许变的文件：孤儿尾巴被截回提交点（且只是截短，不是改写）。
            assert after[name] == before[name][:row_len], \
                "孤儿尾巴必须在失败的开库里被截回提交点（失败留 0 尾巴）"
        else:
            # 其余都是**已提交**文件：读命令一个字节都不许动（前缀截短也不许）。
            assert after[name] == before[name], \
                f"{name} 是已提交文件，读命令不许改它（哪怕只是截短）"

    # 修回派生索引后重开：那一次失败已经清掉尾巴（`orphan_tail_bytes() == 0`），
    # 版本账仍然可读——失败的读没有把库进一步弄坏。
    index.write_bytes(blob)
    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.orphan_tail_bytes() == 0
        assert len(again.history_of(EntityKey("question", 9001))) == 1
    finally:
        again.close()


def test_main_maps_corrupt_to_a_library_damage_sentence(tmp_path, capsys, monkeypatch):
    """**分派层**：任何 `mm-*` 命令撞上 `Corrupt` ⇒「库损坏：…」+ 退出码 **4**，不是 Traceback。

    为什么单独一条：上面那两条走的是 `mm-history` 的 handler，而它**自己**接了一次
    `Corrupt` ⇒ `main()` 里那个 `except Corrupt` 在那些路径上**根本没被执行**。
    真正靠全局那一条的是 `mm-query` / `mm-hybrid`：它们不接，撞上截短的行段时
    `read_committed()` / `get_row()` 抛的 `Corrupt` 一路冒到 `main()`。

    退出码是 **4**（`EXIT_CORRUPT`，spec-3 §13）而不是 1：1 的意思是"你给的参数/数据
    不对，去改"，4 的意思是"盘上的字节坏了，重试无用"——上层据此决定报修还是重跑。

    红的样子（两处）：`Corrupt` 是 `ValueError` 的子类，若 `except (ValueError, …)`
    写在前面，这里会打成「错误：CORRUPT：…」并退 1；若把它映射成用法错误，退 3。
    """
    import sentidb.cli as cli

    def boom(_args):
        raise Corrupt("CORRUPT：question.rows 只有 0 字节，而提交点里记着 42 字节")

    store = tmp_path / "mm"
    store.mkdir()
    monkeypatch.setattr(cli, "_cmd_mm_history", boom)
    code = _main_as_logged_in(tmp_path, ["mm-history", "question", "1", "--store", str(store)])
    err = capsys.readouterr().err
    assert code == 4, "结构性损坏的退出码必须是 4（EXIT_CORRUPT，与参数错误不同码）"
    assert err.startswith("库损坏："), err
    assert "错误：" not in err, f"不许落进参数错误那一档：{err}"
    assert "Traceback" not in err


def test_mm_history_output_is_byte_identical_on_two_runs(tmp_path, capsys, monkeypatch):
    """同一份库跑两次，**逐字节相同**（两种形态各断一次）；`--json` 那份是**黄金行**。

    只比"两次输出相同"对任何确定性打印器都成立，空输出也能过 ⇒ 这里还断：
    输出非空、默认形态的表里有 `+08:00` 与 `# key:` 开头、`--json` 的整份 stdout 与手写的
    黄金 JSON **逐字相等**（键序/分隔符定死）。
    """
    import sentidb.cli as cli

    monkeypatch.setattr(mm.time, "time", lambda: FIXED_EPOCH)
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9003, "x", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9003, "y", [0.5, 0.6, 0.7, 0.8])
    store.close()
    monkeypatch.undo()

    argv = ["mm-history", "question", "9003", "--store", str(tmp_path)]
    first_code = _main_as_logged_in(tmp_path, argv)
    first = capsys.readouterr()
    second_code = _main_as_logged_in(tmp_path, argv)
    second = capsys.readouterr()
    assert (first_code, second_code) == (0, 0)
    assert first.out and first.out == second.out
    assert first.err == second.err == ""

    lines = [line for line in first.out.splitlines() if line.strip()]
    assert lines[0] == "# key: question/9003"
    assert FIXED_SHANGHAI in first.out, "表里的入库时间必须是 Asia/Shanghai"

    raw0 = json.dumps({"src_id": 9003, "title": "x"}, ensure_ascii=False).encode("utf-8")
    raw1 = json.dumps({"src_id": 9003, "title": "y"}, ensure_ascii=False).encode("utf-8")
    expected = (
        '{"versions":['
        '{"committed_at":1700000000,"created_at":null,"dead_seq":2,'
        f'"digest":"{hashlib.sha256(raw0).hexdigest()}","kind":"question",'
        f'"n_bytes":{len(raw0)},"seq":1,"src_id":9003,"updated_at":null}},'
        '{"committed_at":1700000000,"created_at":null,"dead_seq":null,'
        f'"digest":"{hashlib.sha256(raw1).hexdigest()}","kind":"question",'
        f'"n_bytes":{len(raw1)},"seq":2,"src_id":9003,"updated_at":null}}]}}'
    )
    json_argv = [*argv, "--json"]
    assert _main_as_logged_in(tmp_path, json_argv) == 0
    json_first = capsys.readouterr()
    assert _main_as_logged_in(tmp_path, json_argv) == 0
    json_second = capsys.readouterr()
    assert json_first.out and json_first.out == json_second.out
    assert json_first.out.strip() == expected, \
        f"黄金 JSON 对不上：\n{json_first.out.strip()}\n{expected}"


def test_mm_history_kind_help_follows_the_default_schema():
    """help 里列出的 kind 必须是 **`DEFAULT_SCHEMA` 算出来的那一份**。

    默认 schema 只有 5 类（没有 `comment`）⇒ 写死一张表就会在默认库上广告一条必然
    `ValueError` 的 kind。个数与名字都从 `DEFAULT_SCHEMA` 比对：默认集变了，这条跟着红。
    """
    action = next(a for a in _subparser("mm-history")._actions if a.dest == "kind")
    text = action.help or ""
    matched = re.search(r"默认 (\d+) 类：(.+?)；", text)
    assert matched is not None, text
    assert int(matched.group(1)) == len(mm.DEFAULT_SCHEMA), text
    assert set(matched.group(2).split(" / ")) == set(mm.DEFAULT_SCHEMA), text
    assert "取决于库的 schema" in text


def test_mm_history_kind_help_is_recomputed_from_the_live_schema(monkeypatch):
    """同内容硬编码的 5 名单能过上面那条（名字恰好一样）⇒ 这里改 **活 schema** 再查一次。

    红的样子：help 写死一张 5 名单 ⇒ 给 `DEFAULT_SCHEMA` 加一个 kind 后 help 不会变。
    """
    monkeypatch.setitem(mm.DEFAULT_SCHEMA, "comment", ("src_id", "body_text"))
    action = next(a for a in _subparser("mm-history")._actions if a.dest == "kind")
    text = action.help or ""
    assert "默认 6 类" in text, text
    assert "comment" in text, text


def test_mm_history_json_is_opt_in_and_the_default_carries_no_json(tmp_path, capsys):
    """**缺陷 A 的判据**：默认形态**不再**在表后吐那行裸 JSON；`--json` 是唯一的机器可读形态。

    那一行 JSON 曾经**无条件**打在人读的表后面（对脚本有用、对人是噪音，而且像遗留的调试
    输出）。现在它是 opt-in，两个方向都要红得起来：

    * **默认路径改回"无条件吐"** ⇒ 第一句红（默认输出里出现 `"versions"`）；
    * **把 `--json` 的判定去掉（永远不吐）** ⇒ 第二句红（`json.loads(整体)` 抛）；
    * **两种形态的版本行数不一致** ⇒ 第三句红（同一个库同一个 key 却给出两个集合）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    argv = ["mm-history", "question", "9001", "--store", str(tmp_path)]
    code = _main_as_logged_in(tmp_path, argv)
    default = capsys.readouterr().out
    assert code == 0
    assert '"versions"' not in default, f"默认输出里还有裸 JSON（应当是 opt-in）：\n{default}"
    assert "seq" in default and "digest" in default, "人读的表不见了"
    # 默认形态**整体不是** JSON —— 否则 `--json` 这个开关就没有意义
    with pytest.raises(json.JSONDecodeError):
        json.loads(default)

    code = _main_as_logged_in(tmp_path, [*argv, "--json"])
    machine = capsys.readouterr().out
    assert code == 0
    # **整体**可解析 ⇒ 只有 JSON、没混表格/`#` 行。断言包一层：退出码 0 却没吐 JSON 时，
    # 失败消息要指出"这不是 JSON"，而不是甩一个 `JSONDecodeError`（后者分不清"崩"与"判据红"）。
    try:
        payload = json.loads(machine)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"--json 的输出整体不是 JSON（应当只有 JSON）：\n{machine}") from exc
    assert "versions" in payload, payload
    assert set(payload) == {"versions"}, payload

    # 两种形态的版本行数一致（同一个库、同一个 key）
    table_rows = [line for line in default.splitlines() if re.match(r"^\d+\s", line)]
    assert len(table_rows) == len(payload["versions"]) == 2, (default, payload)
