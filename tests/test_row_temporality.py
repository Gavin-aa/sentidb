"""行级的 born / dead 从哪来：`versions.log` 的区间反查 + `_DEL v2` 的 `death_seq`。

判据来源：spec-1 §4.1 / §4.2；charter H3 的翻案判据（向量与行逐条一致）。

⚠️ **夹具的 `seq` 依赖"一次 `put` = 一次提交"**：`put` 走 `_begin()` →
`_commit_atomically()`，提交点里的 `next_seq` 每笔前进一格 ⇒ 第 k 次 `put_q` 的
`seq` 就是 k。批（`put_many`）整批共用一个 `seq`（spec-1 §2.2 的 D-1）。
"""
import json
import struct

import pytest

import sentidb.multimodel as mm
from sentidb.identity import EntityKey
from sentidb.storage.segment_kind import Corrupt


def put_q(store, src_id, title, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec)


def test_a_tombstone_keeps_its_death_seq_across_a_segment_forget(tmp_path):
    """丢段（`_forget_segments`）之后，**内存墓碑表里的 `death_seq` 不许变成 0**。

    这条守的是三处形状升级（`RowSegment._tombstones` / `_load_tombstones` /
    `MultiModelStore._row_tombstones` + `_forget_segments`）里最容易被漏掉的那一半：
    `_forget_segments()` 把墓碑抄进 `_row_tombstones` 时若仍用 `set`（或 `{row_id: 0}`），
    `_rows_of()` 再重放就会把 `death_seq` **静默归零**，而 `row_dead_seq` 从此返回 0
    —— 不报错、无判据。

    ⚠️ 断言选在 **`_row_tombstones`（内存台账）** 上，**不是** `row_dead_seq`：
    `row_dead_seq` 在段关着时会去盘上读（三级取数的第二级），那一格本来就有正确值
    ⇒ 断在它上面看不出内存台账有没有丢 `seq`。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])      # 行 0 死在 seq 2
    store._forget_segments()                             # 丢掉段对象（走到重放那条路）
    assert store._row_tombstones["question"] == {0: 2}, \
        f"丢段后内存台账必须仍带 death_seq，实际 {store._row_tombstones.get('question')!r}"
    store.close()


def test_a_live_row_is_born_at_the_commit_that_wrote_it(tmp_path):
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.row_born_seq("question", 0) == 1
        assert again.row_dead_seq("question", 0) is None, "活行没有 death_seq"
        # 顺带把 `version_records()` 的 `kind` 域钉死（T-c 只钉了字段名，没钉类型）
        assert again.version_records()[0].kind == "question", "kind 必须是 str（KIND_NAME 解码）"
    finally:
        again.close()


def test_an_overwritten_row_carries_the_seq_that_killed_it(tmp_path):
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert (again.row_born_seq("question", 0), again.row_dead_seq("question", 0)) == (1, 2)
        assert again.row_born_seq("question", 1) == 2
        assert again.row_dead_seq("question", 1) is None
    finally:
        again.close()


def test_two_ranges_of_the_same_kind_are_looked_up_separately(tmp_path):
    """批里 kind 交错 ⇒ 同一 `seq` 下同 kind **两条区间**，反查要各归各的。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("answer", 7001), row={"src_id": 7001, "body_text": "x"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9002), row={"src_id": 9002, "title": "b"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.row_born_seq("question", 0) == 1
        assert again.row_born_seq("question", 1) == 1
        assert again.row_born_seq("answer", 0) == 1
    finally:
        again.close()


def test_a_wide_range_is_not_mistaken_for_the_row_number(tmp_path):
    """**宽度 ≥ 2 的区间**：把 `start_row` 当行号会在这里露馅（1 宽区间看不出差别）。

    做法：**同一个 key** 在同一笔里写两次（`put_many` 两个 `PutOp` 同 key）⇒ 两行、行号相邻、
    同 kind、同 key、同 seq ⇒ 按 T-c 的合并规则**合成一条 2 宽区间**。
    ⚠️ **不许**用"两个不同 key"造宽区间——T-c 的合并规则已收紧为"**同 kind + 同 key**"，
    不同 key 永远不合并（用了就恒红，而且那条区间在 `versions-by-key.tsv` 里也只能记一个 key）。

    顺带钉住对拍的**行展开**：一条 2 宽区间对两条向量记录，必须按行序逐条配，
    而不是"一条区间算一版"（那样条数不等 ⇒ 恒报差异）。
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
        assert len(recs) == 1 and recs[0].n_rows == 2, f"同 key 相邻两行应合并成一条 2 宽区间：{recs}"
        assert recs[0].start_row == 0
        assert again.row_born_seq("question", 1) == 1, "行 1 属于这条区间，`start_row` 是 0 不是 1"
        assert again.temporality_gaps() == (), again.temporality_gaps()
    finally:
        again.close()


def test_deleting_a_row_records_the_seq_that_killed_it(tmp_path):
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.delete_many([EntityKey("question", 9001)])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.row_dead_seq("question", 0) == 2
    finally:
        again.close()


def test_vector_and_row_temporality_agree_row_by_row(tmp_path):
    """**charter H3 的翻案判据**：向量与行的 `(born, dead)` **逐条一致**。

    ⚠️ 对齐口径**不是**三元组（`versions.log` 没有 `src_id`、`vectors.ids` 没有行号），
    而是**按版本的序数**：对每个 `(kind, src_id)`，`versions-by-key.tsv` 给出该 key 的
    全部区间（按 `seq` 排序），`vectors.ids` 给出该 key 的全部记录（按行序），**第 k 版对第 k 条**。
    对齐键里**不许出现 born / dead**——否则断言恒真（用 born 去找 born 所在的区间）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    put_q(store, 9002, "v3", [0.9, 0.1, 0.2, 0.3])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.temporality_gaps() == (), again.temporality_gaps()
    finally:
        again.close()


def test_a_key_with_version_rows_but_no_vector_record_is_not_a_temporality_gap(tmp_path):
    """**有版本行但完全没有向量记录不算时间性差异**（只比较**两侧都存在**的 key）。

    `put_row` 写的行没有向量投影，而 `verify()` 的**裁定①**明文说「**没有文本的实体
    不欠向量投影**」⇒ 这是合法状态，不是时间性差异。本函数只回答"同一个实体在行侧与
    向量侧的时间坐标是否一致"；只有一侧存在的 key 无从比较——把它报成差异就是把
    `verify()` 的领域在这里重报一遍，还会误伤合法库。

    ⚠️ 判别力：若枚举取**并集**（或在"没有向量记录"那一支报差异），这条当场红。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_row(EntityKey("question", 9001), {"src_id": 9001, "title": "无向量"})
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.temporality_gaps() == (), again.temporality_gaps()
    finally:
        again.close()


def test_a_key_whose_version_rows_outnumber_its_vector_records_is_reported(tmp_path):
    """两侧都存在、但**条数不等** ⇒ 一条差异（"版本账覆盖 k 行、vectors.ids 有 m 条记录"）。

    夹具：同一个 key 先 `put`（有向量）再 `put_row`（无向量）⇒ 两行、两条版本区间、
    只有一条向量记录。这是"交集口径"下仍然该报的那一类：该 key 明明有向量投影
    （至少一条记录），却与行侧的版本序数对不上。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.put_row(EntityKey("question", 9001), {"src_id": 9001, "title": "v2-无向量"})
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        gaps = again.temporality_gaps()
        assert any("覆盖 2 行" in gap and "1 条记录" in gap for gap in gaps), \
            f"两侧都存在但条数不等必须报一条 born 差异：{gaps}"
    finally:
        again.close()


def test_a_tampered_vector_born_seq_is_reported(tmp_path):
    """反向：手工改掉某条**向量**记录的 `born_seq` ⇒ 对拍必须报出来。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    path = tmp_path / "vectors.ids"
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    row["born_seq"] = 99
    blob = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(blob)
    cp = tmp_path / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    payload["lengths"]["vectors.ids"] = len(blob)
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        gaps = again.temporality_gaps()
        assert gaps and "born" in " ".join(gaps), f"必须报出出生序号不一致：{gaps}"
    finally:
        again.close()


def test_a_tampered_vector_dead_seq_is_reported(tmp_path):
    """反向（**dead 那一半**）：改掉 `vector_dead.log` 里那条的 `dead_seq` ⇒ 对拍必须报。

    没有这一条，H3 的 dead 一半就只能"两边同源"地算出来 ⇒ 恒真（charter §9 原则 1）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    path = tmp_path / "vector_dead.log"
    raw = bytearray(path.read_bytes())
    row, born, _dead = struct.Struct("<IQQ").unpack(raw)
    raw[:] = struct.Struct("<IQQ").pack(row, born, 99)
    path.write_bytes(bytes(raw))
    # 长度不变 ⇒ 不需要 retarget

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        gaps = again.temporality_gaps()
        assert gaps and "dead" in " ".join(gaps), f"必须报出死亡序号不一致：{gaps}"
    finally:
        again.close()


def test_a_row_no_version_range_covers_is_reported(tmp_path):
    """**没有任何区间覆盖**的行号 ⇒ `Corrupt`（不许"找不到就返回 0/None"）。

    夹具：把两份版本账清空、并把提交点里它们的长度改成 0（"版本账与行段不一致"的现场）。
    返回一个号出来会让"这一行生在哪一版"变成一个编出来的答案。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    (tmp_path / "versions.log").write_bytes(b"")
    (tmp_path / "versions-by-key.tsv").write_bytes(b"")
    cp = tmp_path / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    payload["lengths"]["versions.log"] = 0
    payload["lengths"]["versions-by-key.tsv"] = 0
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.row_born_seq("question", 0)
        # 断**这一支独有的半句**（"没有任何版本记录覆盖"）：两支文案都含「覆盖」，
        # 只断两个字会让"双区间覆盖"那支的实现也蒙混过关。
        assert "没有任何版本记录覆盖" in str(caught.value), caught.value
    finally:
        again.close()


def test_a_row_covered_by_two_version_ranges_is_reported(tmp_path):
    """**一个行号只该被一条区间覆盖**：被两条同时覆盖 ⇒ `Corrupt`（不是"取第一条"）。

    夹具：往 `versions.log` 追加一条与第一条重叠的区间（同 kind、同 seq、start_row=0），
    并把提交点里的长度一起改大。**首命中即 `return`** 的实现会安静地返回 1（绿着错）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    path = tmp_path / "versions.log"
    blob = path.read_bytes() + mm._VERSION_REC.pack(
        mm.KIND_CODE["question"], 1, 0, 1)          # 同 seq、同 start_row ⇒ 重叠
    path.write_bytes(blob)
    cp = tmp_path / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    payload["lengths"]["versions.log"] = len(blob)
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.row_born_seq("question", 0)
        # 独有半句（"…条区间同时覆盖"）：与"没有任何版本记录覆盖"那支分得开。
        assert "条区间同时覆盖" in str(caught.value), caught.value
    finally:
        again.close()


def test_the_gap_audit_refuses_a_row_covered_by_two_version_ranges(tmp_path):
    """审计的区间展开**必须查重**：同一行号被两条区间覆盖 ⇒ `Corrupt`。

    夹具：把 `versions-by-key.tsv` 的那一行**抄一遍**（同 key、同 seq、同 start_row），
    并把提交点里的长度一起改大。只建 `born_by_row` 不查重的实现会让**后一条静默覆盖
    前一条**——出生序号变成"最后一条区间的 seq"，不报错（正是本线在治的那类病）。
    这条与上面的公开入口用例是**两条路径**：那条改 `versions.log`（`row_born_seq` 的
    来源），这条改 `versions-by-key.tsv`（审计展开的来源）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    path = tmp_path / "versions-by-key.tsv"
    line = path.read_bytes()
    path.write_bytes(line + line)                 # 同一区间写两遍 ⇒ 覆盖同一行
    cp = tmp_path / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    payload["lengths"]["versions-by-key.tsv"] = len(line) * 2
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.temporality_gaps()
        # 断审计这一支独有的半句（"被两条版本区间同时覆盖"），与公开入口那支分得开。
        assert "被两条版本区间同时覆盖" in str(caught.value), caught.value
    finally:
        again.close()


@pytest.mark.parametrize("start_row, n_rows, at_open", [
    (0, -1, True), (0, 10 ** 9, False), (0, 2, False)])
def test_a_corrupt_version_index_range_is_refused(tmp_path, start_row, n_rows, at_open):
    """`versions-by-key.tsv` 的**区间不合法/越界** ⇒ `Corrupt`（**不是** hang、不是静默 0 行）。

    三个夹具（库里有 1 行 question；改 TSV 的数字列并同步提交点长度）：
    - `n_rows = -1` ⇒ 解析时拒（0/负宽会**静默展开 0 行**，那条区间里的行永不进对拍）。
      这一格在**开库**就炸：`_load_versions()` 在 `__init__` 里；
    - `n_rows = 10**9` ⇒ 审计展开**之前**按 `start_row + n_rows <= committed_rows` 拒
      （少了这一格就会先 `range(0, 10**9)` 长循环/炸内存）；
    - `n_rows = 2`（`committed_rows = 1`）⇒ 同上（区间越过该 kind 的已提交行数）。
      上界要提交点才知道，所以这两格在 `temporality_gaps()` 时才炸。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    tsv = tmp_path / "versions-by-key.tsv"
    columns = tsv.read_text(encoding="utf-8").rstrip("\n").split("\t")
    columns[2], columns[3] = str(start_row), str(n_rows)
    blob = ("\t".join(columns) + "\n").encode("utf-8")
    tsv.write_bytes(blob)
    cp = tmp_path / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    payload["lengths"]["versions-by-key.tsv"] = len(blob)
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    if at_open:
        with pytest.raises(Corrupt) as caught:
            mm.MultiModelStore(tmp_path, embedding=None)
        assert "区间不合法" in str(caught.value), caught.value
        return

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.temporality_gaps()
        assert "越过" in str(caught.value), caught.value
    finally:
        again.close()


def test_the_gap_audit_refuses_two_death_records_for_the_same_vector_row(tmp_path):
    """`vector_dead.log` 里同一行**两条死记录** ⇒ `Corrupt`（字典推导会让后者静默覆盖）。

    夹具：把那条 20 B 记录**抄一遍**并把提交点里的长度一起改大（长度不变的话多出来的
    记录会被当成未提交尾巴截掉、读不到）。同一条死行表里两行指同一向量行 ⇒ 表被写坏
    或改过；与 `born_by_row` 的查重对齐，不许"后者静默覆盖前者"。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    path = tmp_path / "vector_dead.log"
    raw = path.read_bytes()
    assert len(raw) == 20, "夹具前提：恰好一条死记录（行 0）"
    path.write_bytes(raw + raw)
    cp = tmp_path / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    payload["lengths"]["vector_dead.log"] = len(raw) * 2
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt) as caught:
            again.temporality_gaps()
        assert "死记录" in str(caught.value), caught.value
    finally:
        again.close()


def test_reading_a_dead_seq_never_creates_a_segment_or_erases_tombstones(tmp_path):
    """读口**不许走 `_rows_of()`**：它是 `create=not p.exists()`，会建空段并 **unlink `.del`**。

    夹具造出那个现场：`answer` 的行段文件不在、墓碑还在（部分还原）。正确实现返回 `None`
    且一个字节都不动；走 `_rows_of()` 的实现会建出空段（行号空间归零）并把墓碑文件删掉
    —— 那正好是"读一下就把删掉的行复活"。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put(EntityKey("answer", 7001), row={"src_id": 7001, "body_text": "x"},
              vector=[0.1, 0.2, 0.3, 0.4])
    store.delete_many([EntityKey("answer", 7001)])
    store.close()

    rows_path = tmp_path / "answer.rows"
    del_path = tmp_path / "answer.rows.del"
    tombstone_bytes = del_path.read_bytes()
    assert len(tombstone_bytes) == 4 + 12, "夹具前提：墓碑已经落盘"
    rows_path.unlink()                       # 段文件不在、墓碑还在

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.row_dead_seq("answer", 0) is None, "段不存在 ⇒ 没有死的行可读"
        assert del_path.read_bytes() == tombstone_bytes, \
            "读口把墓碑删了/改了（`create=True` 的 unlink）"
        assert not rows_path.exists(), "读口建出了一个空段（走的是 `_rows_of`）"
    finally:
        again.close()


def test_the_gap_audit_opens_each_row_segment_once_however_many_rows(
        tmp_path, monkeypatch):
    """审计 N 行时 `RowSegment` 的**构造次数不随 N 增长**（每个 kind 只开一次）。

    `temporality_gaps()` 要逐行读 `death_seq`；若逐行调 `row_dead_seq()`，它的第二级
    会**每行重开一次段**、每次打开都 `_scan()` 整段 ⇒ O(N²)（5 万行的真库不可用）。
    这里用 spy 数构造次数：6 行、1 个 kind ⇒ **恰好 1 次**（逐行实现会是 6 次）。

    计数口径与 `tests/test_batch_commit.py::_ReadCounter` 同一手法：只数**真的构造**，
    命中 `self._rows` 的那一路（借用已打开的段）不该再构造第二次。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9000 + i),
                 row={"src_id": 9000 + i, "title": f"v{i}"},
                 vector=[0.1, 0.2, 0.3, 0.4])
        for i in range(6)
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    built: list = []
    real = mm.RowSegment

    class CountingRowSegment(real):
        def __init__(self, *args, **kwargs):
            built.append(args[0] if args else kwargs.get("path"))
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(mm, "RowSegment", CountingRowSegment)
    try:
        assert again.temporality_gaps() == (), again.temporality_gaps()
        assert len(built) == 1, (
            f"6 行、1 个 kind 只该构造 1 次段，实际 {len(built)} 次"
            f"（逐行重开段让审计退化成 O(N²)）")
    finally:
        again.close()


def test_the_gap_audit_never_calls_the_per_row_born_lookup(tmp_path, monkeypatch):
    """审计**不许**逐行调 `row_born_seq()`：它没有 `src_id` 参数，只能扫该 kind 的**全部
    区间** ⇒ O(行数 × 区间数)（5 万行 × 5 万区间 = 2.5e9 次内存比较，真库不可用）。

    出生序号在**展开区间时一次算完**（`born_by_row`），所以审计期间 `row_born_seq()`
    的调用次数必须 **== 0**。这是与上一条"段构造次数不随 N 增长"同一类判据：
    **性能约束必须有判据**，否则以后有人"顺手改回逐行查"没有任何东西会红。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9000 + i),
                 row={"src_id": 9000 + i, "title": f"v{i}"},
                 vector=[0.1, 0.2, 0.3, 0.4])
        for i in range(6)
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    calls: list = []
    real = mm.MultiModelStore.row_born_seq

    def spy(self, kind, row_id):
        calls.append((kind, row_id))
        return real(self, kind, row_id)

    monkeypatch.setattr(mm.MultiModelStore, "row_born_seq", spy)
    try:
        assert again.temporality_gaps() == (), again.temporality_gaps()
        assert calls == [], (
            f"审计逐行调了 row_born_seq（O(行数 × 区间数)）：前几次 {calls[:3]}")
    finally:
        again.close()


@pytest.mark.parametrize("bad_row_id", [None, True, -1])
def test_a_row_number_that_is_not_a_plain_non_negative_int_is_refused(
        tmp_path, bad_row_id):
    """`row_born_seq` / `row_dead_seq` 的 `row_id` 也校验形态（与 `_check_count` 同口径）。

    不校验的两种误判：`True` 被当成第 1 行（`isinstance(True, int)` 为真 ⇒ 把第 1 行的
    答案给了 `True`）；`-1` 落到"没有任何区间覆盖 ⇒ `Corrupt`"（把"不是行号"报成
    "版本账坏了"，诊断指错方向）。`None` 按仓库规矩先于类型校验单独报。

    ⚠️ 夹具**写两行**、断言**报错文案**（不是只断 `ValueError`）：`Corrupt` 也是
    `ValueError` 的子类，只断类型的话，"`-1` 落到 Corrupt"与"`True` 落到 IndexError"
    都算通过 ⇒ 这条对"没加校验"没有判别力。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9002, "v2", [0.5, 0.6, 0.7, 0.8])      # 行 1 存在
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(ValueError) as caught:
            again.row_born_seq("question", bad_row_id)
        assert "≥0 的整数" in str(caught.value), caught.value
        with pytest.raises(ValueError) as caught:
            again.row_dead_seq("question", bad_row_id)
        assert "≥0 的整数" in str(caught.value), caught.value
    finally:
        again.close()

