"""可见性水位：默认读只看提交点；本批的行由 `uncommitted_rows` 报出来。

判据来源：spec-1 §10.1 —— **行是变长的，`lengths` 的字节数推不出行数** ⇒ 水位必须靠
`commit.json.committed_rows`；`read_committed()` 是**默认读**、**事务进行中可用**、且
**必须返回 `uncommitted_rows: n` 计数**（**不是布尔**，布尔到不了结果列表）；
`read_uncommitted()` 是**显式入口**（含本批；本 Task 之后 `src/` 里没有调用者，如实登记）；
**公开读不许因为"事务在飞"抛错**（抛错会打断每一条带向量的 `put`）。

## 变异清单（进仓库，供下一次复审复核）

T-h 的变异是**手工做的**（备份 → 改一行 → 跑该用例 → 还原 → 核对 sha256），
没有留下脚本；所以把"哪个变异该被哪条用例杀"**逐条**写在这里。标 `✅` 的是**实测**
杀掉了的；`（README）` 表示"红法写在用例 docstring 里、本行只做索引"。

| # | 变异（方向写死） | 该被这条用例杀 |
|---|---|---|
| 1 | `uncommitted_rows` 返回 `bool` | `…does_not_see_this_batch_and_reports_the_count` 的 `isinstance` 断言 ✅ |
| 2 | `read_committed()` 混进 `_pending_*`（看见本批） | 同一条 ✅ |
| 3 | `read_committed().keys()` 不按 `lengths` 截行段 | 同一条（看见本批的行）✅ |
| 4 | `read_uncommitted()` 与 `read_committed()` 返回同一份 | `…explicit_uncommitted_read_sees_this_batch` ✅ |
| 5 | 事务中途 `read_committed()` 抛错（"事务进行中不可读"） | `…default_read_never_raises_during_a_write` ✅ |
| 6 | 提交后不丢增量表/缓存（水位停在 1） | `…watermark_returns_to_zero_after_the_commit` |
| 7 | 把 `committed_rows` 当成 0（水位 = 行段总行数） | 同上 + `…uses_the_committed_rows_count…` |
| 8 | `uncommitted_rows` 用 `lengths` 的**字节差**算 | `…count_uses_committed_rows_not_byte_lengths`（长/短两批，实际报 [5033, 34]）✅ |
| 9 | `uncommitted_rows` 只算 `Σ _pending_versions[].n_rows`（不看 `committed_rows`） | `…uses_the_committed_rows_count_from_the_commit_point`（没有事务在飞时必须报 1）✅ |
| 10 | `get_row` 忘了传 `include_pending=False`（默认读看见本批） | `…get_row_is_the_default_read…` ✅ |
| 11 | 读动作用 `_rows_of()`/从 `self._columns` 逐个开段（建空段） | `…on_an_empty_store_opens_no_row_segment` ✅ |
| 12 | 读动作把"提交点说有、盘上没了"的段重建出来 | `…does_not_recreate_a_missing_row_segment`（与 11 同一个变异体）✅ |
| 13 | 枚举 kind 只取 `_committed.lengths`（漏"本笔第一次写的全新 kind"） | `…a_kind_first_written_in_this_batch…` ✅ |
| 14 | 已提交的墓碑**不生效**（dead 集恒空） | `…a_committed_delete_removes_the_row`（删过的行又出现在默认读） |
| 15 | 墓碑那半边不按 `lengths[del]` 截（用 `death_seq_of`） | `…a_delete_that_has_not_been_committed…`（删后未提交时那行必须仍在）✅ |
| 16 | `delete_many` 接受了 `_pause_before_commit` 却不传给 `_before_commit` | 同一条（`DID NOT RAISE`） |
| 17 | 墓碑前缀解析**只读第一条**（后面已提交的墓碑漏掉） | `…a_mixed_tombstone_file_counts_only_the_committed_prefix`（9002 被放回来）✅ |
| 18 | 把未提交的墓碑也当已提交（不按 `lengths` 截） | 同一条（9003 提前消失） |
| 19 | `_committed_dead_rows_of` 按 `want` 算残尾（文件短于提交长度时丢半条） | `…tombstone_file_shorter_than_its_commit_length_is_corrupt`（14 B 必须 Corrupt）✅ |
| 20 | `get_row` 不做墓碑形状门（只凭索引/内存集合） | 同一条的 `get_row` 断言（14 B ⇒ 也 Corrupt，R2）✅ |
| 21 | `.del` **整份缺**时当空集（R1） | `…missing_tombstone_file_does_not_resurrect…`（9001 复活 / 不抛）✅ |
| 22 | `read_uncommitted()` 不过形状门（显式入口乐观读数，M1） | 同一条 + `…tombstone_file_shorter…` 的 `read_uncommitted` 断言 |
| 23 | `1 <= want < 4` 当空集 | `…committed_tombstone_length_of_one_to_three_bytes_is_corrupt` |
| 24 | `verify()` 不报 `committed_rows > 行段记录数` | `…watermark_below_zero_is_reported_by_verify`（负水位要有解释） |
| 25 | 段整份缺时 `_row_count_readings` 也报（与 `recovered_short` 双报，R4） | `…does_not_recreate_a_missing_row_segment` 的 `verify()` 断言 ✅ |
| 26 | `get_row` 只走 `_row_at`、不按提交点截墓碑 | `…get_row_returns_the_old_value_when_a_same_key_overwrite_is_in_flight` |
| 27 | 无索引全表扫不按 `_committed_rows_of` 截 | `…get_row_without_the_index_reads_only_the_committed_rows` |
| 28 | 提交点口径的向量读借用 `vector_live_rows()`（含本批） | `…committed_vector_read…` ✅ |
| 29 | `keys()` 不排序 | `…lists_its_keys_in_a_stable_order` ✅ |
| 30 | `close()` 之后不拒绝服务（底层 `I/O operation on closed file`） | `…refuses_to_serve_after_close` |
| 31 | `delete_many` 不校验 `_pause_before_commit` 是 bool | `…delete_many_refuses_a_non_bool_pause_hook…`（`sleep` 已打桩；实测 0.36 s、`DID NOT RAISE`）✅ |
| 32 | `delete_many` 不校验 `_pause_*` 与 `_fail_after` 互斥 | `…delete_many_refuses_a_pause_hook_together_with_fail_after` ✅ |

## 两个口径各自有主

* **提交点口径**（`read_committed()`）：行按 `lengths` 截、墓碑按 `lengths[<kind>.rows.del]`
  截；向量走 `_committed_vector_live_rows()`（只读已提交段 + `vector_dead_records()`）。
* **含本批口径**（`read_uncommitted()`）：行取段里现有的全部记录、墓碑取段对象里现有的
  全部墓碑；向量走 `vector_live_rows()`（写路径 `_append_vector` 用的也是它）。
  **`vector_live_rows()` 保持现状**（Task 17：写路径必须看见本批），提交点口径不借它。
"""
from __future__ import annotations

import json

import pytest

import sentidb.multimodel as mm
from sentidb.identity import EntityKey
from sentidb.storage.segment_kind import Corrupt


class _Stop(Exception):
    """在中途把事务停住用的哨兵。"""


def put_q(store, src_id, title, vec, *, pause=False):
    """写一条 question。

    ⚠️ `pause=True` 是**这组用例的命门**：`_before_commit(pause)` 只在 `pause` 为真时
    才 `time.sleep(300)`（见 `MultiModelStore._before_commit`），而 `put` 的默认是
    `False`。不传它 ⇒ 我们换掉的 `sleep` **一次都不会被调用** ⇒ 哨兵永不抛 ⇒
    用例红成 `DID NOT RAISE`，而**不是**被测的那件事。
    **只有"在飞的那一笔"能传**：给夹具第一条"已提交"的 put 也传上，会真睡 300 秒。
    """
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec,
              _pause_before_commit=pause)


# ================================================================ 核心判据

def test_the_committed_read_does_not_see_this_batch_and_reports_the_count(
        tmp_path, monkeypatch):
    """**核心判据**：事务进行中，`read_committed()` **看不到本批的行**，且**报出计数**。

    红的样子：① 看得到（把 `_pending_*` 混进来）⇒ D3 复发；
              ② 报布尔（`True`/`False`）⇒ 到不了结果列表（spec §10.1 明写"不是布尔"）；
              ③ `read_committed` 不存在 ⇒ `AttributeError`（这一条同时证明夹具真的走到了
             "提交点还没翻"的那一格：哨兵是从 `_before_commit()` 里抛出来的）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])      # 已提交一行

    seen = {}

    def _observe(_seconds):
        # 此刻：新的一行已追加、提交点**还没翻**
        state = store.read_committed()
        seen["keys"] = state.keys()
        seen["uncommitted"] = state.uncommitted_rows
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            put_q(store, 9002, "in-flight", [0.5, 0.6, 0.7, 0.8], pause=True)
    finally:
        store.close()

    assert EntityKey("question", 9002) not in seen["keys"], "默认读不许看见本批的行"
    assert EntityKey("question", 9001) in seen["keys"], "已提交的行必须看得见"
    assert isinstance(seen["uncommitted"], int) and not isinstance(seen["uncommitted"], bool), (
        f"`uncommitted_rows` 必须是整数（不是布尔），实际 {seen['uncommitted']!r}")
    assert seen["uncommitted"] == 1, f"本批追加了 1 行，实际报 {seen['uncommitted']}"


def test_the_explicit_uncommitted_read_sees_this_batch(tmp_path, monkeypatch):
    """`read_uncommitted()` 是**显式**入口：它**要**看得到本批（内部写路径靠它）。

    红的样子：两个入口返回同一份东西 ⇒ "显式"没意义，而写路径会拿到一个看不见自己刚写
    的行的库；反过来（默认读也看得见）由前一条用例杀。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])

    seen = {}

    def _observe(_seconds):
        seen["committed"] = store.read_committed().keys()
        seen["uncommitted"] = store.read_uncommitted().keys()
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            put_q(store, 9002, "in-flight", [0.5, 0.6, 0.7, 0.8], pause=True)
    finally:
        store.close()

    assert EntityKey("question", 9001) in seen["committed"]
    assert EntityKey("question", 9002) not in seen["committed"]
    assert EntityKey("question", 9002) in seen["uncommitted"], "显式入口必须看得见本批"


def test_the_default_read_never_raises_during_a_write(tmp_path, monkeypatch):
    """spec-1 §10.1：**公开读不许抛错**——抛错会打断每一条带向量的 `put`。

    红的样子：事务中途 `read_committed()` 抛 `RuntimeError`（"事务进行中不可读"）或
    `AttributeError`（入口还不存在）。

    ⚠️ 原计划这里写 `assert state.uncommitted_rows >= 0`，那是**恒真**（`int` 恒 ≥ 0）
    ⇒ 换成 `== 1`：这一笔恰好追加 1 行，水位必须报 1（与"没抛"是两条独立判据）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])

    seen = {}

    def _observe(_seconds):
        state = store.read_committed()          # 不许抛
        seen["uncommitted"] = state.uncommitted_rows
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            put_q(store, 9002, "in-flight", [0.5, 0.6, 0.7, 0.8], pause=True)
    finally:
        store.close()

    assert seen["uncommitted"] == 1, "本批追加了 1 行；读口既不许抛，也不许把水位报成 0"


def test_the_watermark_returns_to_zero_after_the_commit(tmp_path):
    """提交之后没有"本批"了 ⇒ 水位必须回 0（缓存/增量表漏清的实现会停在 1）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    try:
        state = store.read_committed()
        assert state.uncommitted_rows == 0
        assert EntityKey("question", 9001) in state.keys(), "已提交的行必须看得见"
    finally:
        store.close()


def test_the_count_uses_committed_rows_not_byte_lengths(tmp_path, monkeypatch):
    """spec-1 §10.1 的**理由本身**：行是变长的 ⇒ 字节数推不出行数。

    做法：写一行**很长**的行与一行**很短**的行（**两批**，各自停一次），两批的字节增量
    差很多，而 `uncommitted_rows` 必须**都**报 1。
    红的样子：用 `lengths` 的字节差（或任何按字节折算的算法）当行数 ⇒ 长的那批会报出
    一个比 1 大得多的数（或两批报出不同的数）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    seen = []

    def _observe(_seconds):
        seen.append((store.read_committed().uncommitted_rows,
                     (tmp_path / f"question{mm.ROW_SUFFIX}").stat().st_size))
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        for number, title in enumerate(("x" * 5000, "y"), start=1):
            with pytest.raises(_Stop):
                store.put(EntityKey("question", 9000 + number),
                          row={"src_id": 9000 + number, "title": title},
                          vector=[0.1, 0.2, 0.3, 0.4],
                          _pause_before_commit=True)
    finally:
        store.close()

    assert [count for count, _size in seen] == [1, 1], (
        f"两批各追加 1 行，水位必须都报 1（行数不能按字节推）：{[c for c, _s in seen]}")
    long_bytes, short_bytes = seen[0][1], seen[1][1]
    assert long_bytes - short_bytes > 1000, (
        f"夹具前提：两批的字节增量必须差很多（长 {long_bytes} B、短 {short_bytes} B）")


def test_the_watermark_uses_the_committed_rows_count_from_the_commit_point(tmp_path):
    """**水位锚到 `commit.json.committed_rows`**（spec-1 §10.1 那句话的唯一载体）。

    做法：写一行、提交，然后手改提交点把 `committed_rows["question"]` 从 1 改成 0
    （行段一个字节不动）。**没有事务在飞**，而 `uncommitted_rows` 必须变成 1
    （`rows_in = 1` 减 `committed_rows = 0`）。

    红的样子：把它的算法改成"本笔 `_pending_versions` 的 `Σ n_rows`"或"`lengths` 的字节差"
    ⇒ 没有事务时恒报 0（字节差也恒 0，因为盘上长度与提交点相同）⇒ 本条红。
    顺带钉住：`keys()` 的口径是**提交点的字节长度**，不是 `committed_rows`
    ⇒ 改小那一格不该让已提交的行消失（两件事各有各的读数）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])
    assert store.read_committed().uncommitted_rows == 0
    store.close()

    manifest = tmp_path / mm.COMMIT_MANIFEST
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["committed_rows"]["question"] = 0        # 水位读数被改小一格（行段不动）
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        state = again.read_committed()
        assert state.uncommitted_rows == 1, (
            "水位必须由 rows_in(kind) − committed_rows[kind] 算出来；"
            f"实际报 {state.uncommitted_rows}")
        assert EntityKey("question", 9001) in state.keys(), (
            "`keys()` 按提交点的字节长度切，不受 `committed_rows` 影响")
    finally:
        again.close()


def test_a_committed_rows_count_above_the_segment_is_corrupt_not_a_negative_watermark(tmp_path):
    """**负水位结构上不可达**：`committed_rows > 行段记录数` ⇒ 读口当场 `Corrupt`。

    F1 之前：`read_committed()` 照算式给出 −3（"默认读不许抛"），靠 `verify()` 的
    structural 去解释那个负数。F1 之后（spec-1 §10.1「行段字节读不到 ⇒ `Corrupt`」）：
    **行段的形状门**装在三个读口的共用入口上，把"提交点说 4 行、盘上只有 1 行"直接报成
    `Corrupt`——读不到就不能编，于是 `uncommitted_rows` 恒 ≥ 0，负水位那一格变成
    **防御性代码**（`verify()` 里保留着，用于"读口为什么拒绝服务"的解释）。

    红的样子：把形状门从 `_read_state()` / `get_row()` / `AS OF` 视图任一处删掉 ⇒
    那条口退回"少返回几条/抛 IndexError"，本用例对应那句 `pytest.raises` 就红。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])
    store.close()

    manifest = tmp_path / mm.COMMIT_MANIFEST
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["committed_rows"]["question"] = 4      # 行段只有 1 行
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        # 两个可见性读口与 `AS OF` 视图（手上有段 ⇒ 行数门）**一视同仁**：
        # 都报 Corrupt，不是负数、不是少数、不是 None。
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_committed()
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_uncommitted()
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_at(again.head).all_keys()
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_at(again.head).get_row(EntityKey("question", 9001))
        # ⚠️ `get_row()` **这一格不报**，这是如实登记的**范围**，不是漏装：
        # 它的门是 O(1) 的**字节门**（一次 `stat`），只在"盘上字节比提交点短/整份没了"
        # 时开火；"提交点被改大 4 行、字节够"这一格要数记录才知道，而 `get_row` 是
        # 相似度查询的热路径（每候选一次），不许为它开段 `_scan()` 整份文件。
        # 那种不一致归 `verify()`（诊断口）与两个可见性读口。
        assert again.get_row(EntityKey("question", 9001))["title"] == "committed", (
            "get_row 只该读它读得到的那一行：不编、也不为一次点查扫整段")
        # `verify()` **不做形状门**（诊断口不许因为库坏了就打不出报告）：它仍然
        # 把这一格报出来，作为"读口为什么拒绝服务"的解释——这一条是**防御性**的。
        report = again.verify()
        assert not report.ok, "提交点说 4 行、行段只有 1 行 ⇒ 必须不 ok"
        assert any("committed_rows" in line and "question" in line
                   for line in report.structural), (
            f"读口拒绝服务的原因必须由 verify() 说清；实际 {report.structural}")
    finally:
        again.close()


def test_get_row_is_the_default_read_and_does_not_see_this_batch(tmp_path, monkeypatch):
    """`get_row` 是默认读：`_row_ids_of(..., include_pending=False)`（spec-1 §10.1）。

    红的样子：`get_row` 忘了传 `False`（或签名默认值被改成 `False` 之外的东西）
    ⇒ 事务中途它就把本批那一行答出来（走主键索引那一支）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])
    pending = EntityKey("question", 9002)

    seen = {}

    def _observe(_seconds):
        seen["row"] = store.get_row(pending)
        seen["uncommitted"] = store.read_uncommitted().keys()
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            put_q(store, 9002, "in-flight", [0.5, 0.6, 0.7, 0.8], pause=True)
    finally:
        store.close()

    assert pending in seen["uncommitted"], "夹具前提：本批那一行真的写进段里了"
    assert seen["row"] is None, (
        "`get_row` 是默认读，事务中途不许看见本批那一行（`include_pending=False`）")


def test_get_row_returns_the_old_value_when_a_same_key_overwrite_is_in_flight(
        tmp_path, monkeypatch):
    """X2-b（幽灵删除）：**同 key 覆盖、事务中 ⇒ `get_row` 返回旧值**。

    覆盖会把旧行写成墓碑，而墓碑的写点在提交之前（spec-1 §3.2 ③）⇒ 只走 `_row_at()` 的
    `get_row` 会把**已提交**的那一行答成 `None`（一笔还没提交的删除让已提交的数据消失），
    而同一时刻 `read_committed().keys()` 仍含该 key ⇒ 默认读的两个公开口自相矛盾。

    判据：旧值（**不是** `None`、**不是**新值）+ `read_committed().keys()` 仍含该 key。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])

    seen = {}

    def _observe(_seconds):
        seen["row"] = store.get_row(key)
        seen["committed"] = store.read_committed().keys()
        seen["uncommitted"] = store.read_uncommitted().keys()
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8], pause=True)
    finally:
        store.close()

    assert seen["row"] is not None, "未提交的墓碑不许让已提交的行从默认读里消失"
    assert seen["row"]["title"] == "v1", (
        f"默认读要返回**提交点那一版**（不是 None、不是新值）；实际 {seen['row']!r}")
    assert key in seen["committed"], "`read_committed().keys()` 与 `get_row` 必须是同一条口径"
    assert key in seen["uncommitted"], "显式入口也看得见这个身份（新行已经在段里）"


def test_get_row_without_the_index_reads_only_the_committed_rows(tmp_path, monkeypatch):
    """X2-a：**无索引**时的全表扫按提交点行数截断，并且**真的走了全扫分支**。

    为什么必须"append 之后才 drop"：`_index_for_write()` 在 append **之前**就把主键索引
    建好 ⇒ 事务前删索引的话，`_write_entity` 会把它重建出来，`get_row` 仍走索引（对未修
    实现也绿）。所以这里在 `_pause_before_commit` 的回调里（append 已发生）才
    `drop_indexes_for_test()`，并用 `row_reads` 读数确认落到了全表扫：
    提交点里 2 行 → 扫 2 次 `_row_at`，候选行再读 1 次 ⇒ **≥ 3 次**（走索引只有 1 次）。

    红的样子（不按 `_committed_rows_of` 截）：全扫会看见本批刚追加的第 3 行 ⇒ 返回**新值**、
    且读数变成 4。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9002, "other", [0.5, 0.6, 0.7, 0.8])

    seen = {}

    def _observe(_seconds):
        store.drop_indexes_for_test()       # **append 之后**才删索引（见 docstring）
        before = store.row_reads
        seen["row"] = store.get_row(key)
        seen["reads"] = store.row_reads - before
        seen["committed"] = store.read_committed().keys()
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            put_q(store, 9001, "v3", [0.9, 0.9, 0.9, 0.9], pause=True)
    finally:
        store.close()

    assert seen["row"] is not None and seen["row"]["title"] == "v1", (
        f"无索引的默认读也只能看提交点（旧值），实际 {seen['row']!r}")
    assert seen["reads"] >= 3, (
        f"必须真的走全表扫（2 行已提交 + 候选重读 ≥ 3 次 `_row_at`），实际 {seen['reads']}")
    assert key in seen["committed"], "两口径必须一致：默认读的键集里还有这一行"


def test_the_committed_read_on_an_empty_store_opens_no_row_segment(tmp_path):
    """空库上读动作**不许建空段**（T-f 踩过：`create=True` 还会 unlink 同名 `.del`）。

    做法：建库、一个字节都不写，然后读两次默认读。**这条只管"空库"**——"提交点里有、
    盘上文件没了"是另一条夹具（下一条用例），名字不再越界。
    红的样子：枚举 kind 时从 `self._columns` 出发并用 `_rows_of()`（`create=not exists`）
    打开 ⇒ 每张表都被建出一个空 `.rows` 文件（"这个库有表"与"这个库一个字节都没写过"
    从此分不开）。本题按 `set(_committed.lengths) | set(_pending)` 的 `.rows` 键枚举 ⇒
    空库一个段都不该开。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        assert store.read_committed().keys() == ()
        assert store.read_committed().uncommitted_rows == 0
        assert store.read_uncommitted().keys() == ()
    finally:
        store.close()

    created = sorted(path.name for path in tmp_path.glob(f"*{mm.ROW_SUFFIX}"))
    assert created == [], f"读动作建出了空段：{created}"


def test_the_committed_read_does_not_recreate_a_missing_row_segment(tmp_path):
    """提交点里有 `<kind>.rows`、盘上文件整个没了 ⇒ 读口报 `Corrupt`、且**不许重建**它。

    夹具：写一行、关库，然后删掉 `question.rows` 与全部索引（索引是派生结构，留着会让
    "文件缺失"被 `_index_if_present` 绕过去）。重开库时 `_recover` 把它记进
    `recovered_short`；读动作若走 `_rows_of()`（`create=not exists`），就会建出一个
    0 行的段——那会把"提交过的字节丢了"伪装成"这张表还没数据"。

    **F1 订正**：整份缺也是"读不到"（spec-1 §10.1）⇒ `read_committed()` 报 `Corrupt`
    （原断言是"返回空 keys"）。两条判据一起断：① 报 `Corrupt`；② 读动作一个字节都
    没写（段文件仍然不存在）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    rows_path = tmp_path / f"question{mm.ROW_SUFFIX}"
    rows_path.unlink()
    for index in sorted(tmp_path.glob("idx-*.btree")):
        index.unlink()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt, match="question.rows"):
            again.read_committed()
        with pytest.raises(Corrupt, match="question.rows"):
            again.read_uncommitted()
        report = again.verify()
        assert any("比提交点少" in line and "question.rows" in line
                   for line in report.structural), (
            f"整份缺必须由 `recovered_short` 报；实际 {report.structural}")
        assert not any("提交点说" in line for line in report.structural), (
            "同一个缺口不许双报（R4）：段整份缺只归 `recovered_short`")
    finally:
        again.close()

    assert not rows_path.exists(), "读动作把「提交点说有过的段」重建成了空段"


def test_a_kind_first_written_in_this_batch_is_counted_and_only_the_explicit_read_sees_it(
        tmp_path, monkeypatch):
    """**本笔第一次写的全新 kind** 也算进水位数（不在 `_committed.lengths` 里）。

    红的样子：枚举 kind 只看 `_committed.lengths` ⇒ `article` 根本不在遍历范围里
    ⇒ 水位少 1、`read_uncommitted().keys()` 也看不见它（而它其实已经写进段里了）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])

    seen = {}

    def _observe(_seconds):
        seen["uncommitted_rows"] = store.read_committed().uncommitted_rows
        seen["committed"] = store.read_committed().keys()
        seen["uncommitted"] = store.read_uncommitted().keys()
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            store.put(EntityKey("article", 7001), row={"src_id": 7001},
                      vector=[0.5, 0.6, 0.7, 0.8], _pause_before_commit=True)
    finally:
        store.close()

    assert seen["uncommitted_rows"] == 1, (
        f"本笔第一次写的 kind 也要计入水位；实际报 {seen['uncommitted_rows']}")
    assert EntityKey("article", 7001) in seen["uncommitted"], (
        "显式入口必须看得见本批新写的 kind")
    assert EntityKey("article", 7001) not in seen["committed"]


# ================================================================ 墓碑那半边

def test_a_committed_delete_removes_the_row(tmp_path):
    """对照组：**提交之后**的删除必须让那一行离开默认读（`get_row` 返回 `None`，不抛）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    try:
        assert key in store.read_committed().keys()
        assert store.delete_many([key]) == [1]
        state = store.read_committed()
        assert key not in state.keys(), "提交过的墓碑必须让那一行离开默认读"
        assert state.uncommitted_rows == 0, "删除不追加行（墓碑不算行）"
        assert store.get_row(key) is None, (
            "正常已删行（`.del` 可读、行确实在提交的墓碑集里）⇒ None，**不许**抛")
    finally:
        store.close()


def test_a_mixed_tombstone_file_counts_only_the_committed_prefix(tmp_path, monkeypatch):
    """`.del` 里**已提交两条 + 本批一条**（4 + 3×12 = 40 B）⇒ 只认前 28 B。

    这是"按 `lengths` 截断再数"的最小现场：文件里有三条墓碑，提交点只认前两条。
    **夹具必须是"两条已提交"**（R3）：只提交一条的话，"只读第一条就停"与正确实现
    读数相同，那条变异会存活而变异表会说谎。
    红的样子：
    * **只读第一条** ⇒ 9002 的墓碑被漏掉 ⇒ 已删的 9002 回到默认读；
    * **把整份都当已提交** ⇒ 删后未提交的 9003 提前消失。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    first = EntityKey("question", 9001)
    second = EntityKey("question", 9002)
    third = EntityKey("question", 9003)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9002, "v2", [0.5, 0.6, 0.7, 0.8])
    put_q(store, 9003, "v3", [0.9, 0.9, 0.9, 0.9])
    assert store.delete_many([first, second]) == [1, 1]   # 已提交的**两条**墓碑（28 B）

    seen = {}

    def _observe(_seconds):
        del_path = tmp_path / f"question{mm.ROW_SUFFIX}{mm.TOMBSTONE_SUFFIX}"
        seen["del_bytes"] = del_path.stat().st_size
        seen["committed"] = store.read_committed().keys()
        seen["uncommitted"] = store.read_uncommitted().keys()
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            store.delete_many([third], _pause_before_commit=True)
    finally:
        store.close()

    assert seen["del_bytes"] == 4 + 3 * 12, (
        f"夹具前提：文件里该有已提交两条 + 未提交一条墓碑，实际 {seen['del_bytes']} B")
    assert first not in seen["committed"], "已提交的墓碑要生效（第一条）"
    assert second not in seen["committed"], "已提交的墓碑要生效（第二条）"
    assert third in seen["committed"], "未提交的墓碑不许提前生效"
    assert third not in seen["uncommitted"], "显式入口要看见本批的墓碑"


def test_a_tombstone_file_shorter_than_its_commit_length_is_corrupt(tmp_path):
    """**文件短于提交长度 ⇒ `Corrupt`**，不许把半条墓碑静默丢掉（否则已删的行复活）。

    夹具：提交一条墓碑（16 B）→ 先读一次让段句柄驻留（复现"段已缓存"那一格）→
    外部把 `.del` 截到 **14 B**。**两个默认读口都要抛**（R2）：
    `read_committed()` 与 `get_row()` 同一条口径——"读不到已提交的墓碑字节就不能编"。
    红的样子（残尾按 `want` 算）：`(16−4) % 12 == 0` ⇒ 被当成"整好一条"，
    14 B 里的半条被丢掉 ⇒ `read_committed().keys()` 把已删的 9001 **放回来**且不抛；
    `get_row` 则靠索引/内存里的旧集合给出 `None`（"陈旧状态编造答案"）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    assert store.delete_many([key]) == [1]
    del_path = tmp_path / f"question{mm.ROW_SUFFIX}{mm.TOMBSTONE_SUFFIX}"
    assert del_path.stat().st_size == 4 + 12, "夹具前提：一条已提交墓碑"
    store.read_committed()                     # 段句柄驻留之后再截（现场是"已缓存"那一格）
    del_path.write_bytes(del_path.read_bytes()[:-2])      # 16 B → 14 B

    try:
        with pytest.raises(Corrupt, match="墓碑"):
            store.read_committed()
        with pytest.raises(Corrupt, match="墓碑"):
            store.get_row(key)
        with pytest.raises(Corrupt, match="墓碑"):
            store.read_uncommitted()      # M1：显式入口同口径，不许乐观读数
    finally:
        store.close()


def test_a_missing_tombstone_file_does_not_resurrect_the_deleted_row(tmp_path):
    """R1：提交点**记了** `lengths['<kind>.rows.del']`，而文件**整份没了** ⇒ 不许复活。

    口径（选 `Corrupt`，不是"保持已死"）：文件不在时**根本不知道**哪几行死了；当空集
    处理等于把已删的 9001 静默放回默认读，按内存里的旧墓碑集合回答则是"用陈旧状态编
    造答案"。`_recover` 的 `recovered_short` 是另一个见证（开库时记过缺字节），但它不在
    `read_committed` / `get_row` 的口子上——所以两个默认读口都必须拒绝。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    assert store.delete_many([key]) == [1]
    store.close()

    del_path = tmp_path / f"question{mm.ROW_SUFFIX}{mm.TOMBSTONE_SUFFIX}"
    assert del_path.stat().st_size == 4 + 12, "夹具前提：一条已提交墓碑"
    del_path.unlink()                           # 提交点里的键保留，盘上整份没了

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt, match="墓碑"):
            again.read_committed()
        with pytest.raises(Corrupt, match="墓碑"):
            again.get_row(key)
        with pytest.raises(Corrupt, match="墓碑"):
            again.read_uncommitted()      # M1：整份缺时显式入口也不许复活
    finally:
        again.close()


def test_a_committed_tombstone_length_of_one_to_three_bytes_is_corrupt(tmp_path):
    """`1 <= lengths['<kind>.rows.del'] < 4` ⇒ 同一句 `Corrupt`（不再当空集）。

    提交点说这里有过墓碑，而这段字节连 4 B 文件头都装不下：当空集处理等于让被删的行
    **静默复活**。夹具：手改提交点里的长度（同时把文件截到 2 B），再重开库读。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    assert store.delete_many([key]) == [1]
    store.close()

    del_name = f"question{mm.ROW_SUFFIX}{mm.TOMBSTONE_SUFFIX}"
    del_path = tmp_path / del_name
    del_path.write_bytes(del_path.read_bytes()[:2])       # 2 B：连头都不完整
    manifest = tmp_path / mm.COMMIT_MANIFEST
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["lengths"][del_name] = 2                      # 提交点说"这一小段也该读"
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt, match="文件头"):
            again.read_committed()
    finally:
        again.close()


def test_a_delete_that_has_not_been_committed_keeps_the_row_in_the_committed_read(
        tmp_path, monkeypatch):
    """**墓碑也写在提交之前**（spec-1 §3.2 ③）⇒ 默认读的墓碑那半边必须按提交点截。

    做法：先提交**两行**（删一行、留一行当夹具前提的见证），`delete_many` 用
    `_pause_before_commit` 停在"墓碑已落盘、提交点还没翻"那一格（本 Task 给
    `delete_many` 补的钩子；没有它这条用例只能靠加锁猜时机）。

    红的样子：数墓碑时不按 `lengths['<kind>.rows.del']` 截（直接用段对象里的墓碑集合）
    ⇒ 删后未提交时那一行**提前消失**（"已删但未提交"被当成已删）。
    另一个方向由 `…explicit_uncommitted_read_sees_this_batch` 的邻居守着：
    `read_uncommitted()` 对未提交的墓碑**要**生效。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    kept = EntityKey("question", 9002)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9002, "v2", [0.5, 0.6, 0.7, 0.8])

    seen = {}

    def _observe(_seconds):
        seen["committed"] = store.read_committed().keys()
        seen["uncommitted"] = store.read_uncommitted().keys()
        seen["uncommitted_rows"] = store.read_committed().uncommitted_rows
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            store.delete_many([key], _pause_before_commit=True)
        monkeypatch.undo()
        assert store.orphan_tail_bytes() == 0, (
            "回滚必须把本笔写下的墓碑字节截回提交点（否则下一次 `_begin` 会把它截走）")
        assert store.get_row(key)["title"] == "v1", (
            "回滚之后默认读仍读得到那一行（未提交的墓碑必须作废）")
    finally:
        store.close()

    assert kept in seen["committed"], "停住时必须真的读到过默认读的键集（夹具前提）"
    assert key in seen["committed"], (
        "墓碑写在提交之前，但默认读只能看提交点 ⇒ 那一行在提交前必须仍在")
    assert key not in seen["uncommitted"], "显式入口要看见本批的墓碑（那一行已删但未提交）"
    assert seen["uncommitted_rows"] == 0, "删除不追加行（墓碑不算行）"


def test_delete_many_refuses_a_non_bool_pause_hook_before_any_write(tmp_path, monkeypatch):
    """R6：`delete_many` 的 pause 钩子形状校验与 `put`/`put_many`/`put_edge` 同口径。

    红的样子：缺 `_check_write_hooks` 的 bool 校验 ⇒ `_pause_before_commit=1` 被当成真值
    ⇒ 真去 `time.sleep(300)`（非交互环境里永久挂住），而且数据可能已经被写下去。

    ⚠️ **`sleep` 必须打桩**（M2）：不然这条用例在"不校验 pause"的变异下会**真睡 300 秒**
    ——判据还在，但跑变异的人会被挂死。打桩之后该变异在 1 秒内红成 `DID NOT RAISE`
    （与 `test_unified_commit.py` 的钩子类型用例同一手法）。
    """
    monkeypatch.setattr(mm.time, "sleep", lambda _seconds: None)
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    try:
        with pytest.raises(ValueError, match="_pause_before_commit 必须是 True/False"):
            store.delete_many([key], _pause_before_commit=1)
        assert store.get_row(key) is not None, "校验失败时一行都不许删"
        assert store.orphan_tail_bytes() == 0, "校验失败时一个字节都不许写"
    finally:
        store.close()


def test_delete_many_refuses_a_pause_hook_together_with_fail_after(tmp_path):
    """R6：`_fail_after` 与 `_pause_*` 互斥（同 `_check_write_hooks` 的一条）。

    红的样子：只验 bool 不验互斥 ⇒ 两个"确定的语义"同时给，行为变成一个说不清的东西
    （当场炸还是停住等人杀？）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    try:
        with pytest.raises(ValueError, match="不能同时给"):
            store.delete_many([key], _fail_after="vector", _pause_before_commit=True)
        assert store.get_row(key) is not None, "校验失败时一行都不许删"
        assert store.orphan_tail_bytes() == 0, "校验失败时一个字节都不许写"
    finally:
        store.close()


# ================================================================ 向量半边（Z6）

def test_the_committed_vector_read_does_not_see_the_batch_while_the_write_path_does(
        tmp_path, monkeypatch):
    """Z6：**提交点口径**的向量读与 `vector_live_rows()` 是两套口径，各有各的主人。

    * `read_committed().vectors()`：只读提交过的 `vectors.ids` + 已提交的 `vector_dead.log`；
    * `read_uncommitted().vectors()` / `vector_live_rows()`：**含本批**（写路径用它——
      `_append_vector` 追加之前必须看得见同一批里刚写的那一行，Task 17）。

    红的样子：提交点口径借用 `vector_live_rows()` ⇒ 事务中途就看见本批那一行
    （`committed_vectors` 里出现 9002）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    old = EntityKey("question", 9001)
    new = EntityKey("question", 9002)

    seen = {}

    def _observe(_seconds):
        seen["committed"] = dict(store.read_committed().vectors())
        seen["uncommitted"] = dict(store.read_uncommitted().vectors())
        seen["write_path"] = dict(store.vector_live_rows())
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    try:
        with pytest.raises(_Stop):
            put_q(store, 9002, "in-flight", [0.5, 0.6, 0.7, 0.8], pause=True)
        monkeypatch.undo()
        # 停住的那一笔已经回滚；再**换掉同一个身份**的向量让它提交
        # （提交点口径此后该看见新行、旧行记死）。
        put_q(store, 9001, "committed again", [0.5, 0.6, 0.7, 0.8])
        after = dict(store.read_committed().vectors())
    finally:
        store.close()

    assert seen["committed"] == {old: 0}, (
        f"事务中途默认读只该看见已提交的那一行；实际 {seen['committed']}")
    assert new in seen["uncommitted"], "显式入口必须看得见本批那一行"
    assert new in seen["write_path"], "`vector_live_rows()` 必须保持现状（写路径靠它）"
    assert after == {old: 1}, (
        f"提交之后旧行记死、新行可见（行号 1）；实际 {after}")


# ================================================================ 顺序

def test_the_committed_read_lists_its_keys_in_a_stable_order(tmp_path):
    """`keys()` 按 `(kind, str(src_id))` 稳定排序、返回 `tuple`。

    写入序是 `question 2` → `question 10` → `answer 3`（`put_row`，只写行投影）；
    按 `(kind, str(src_id))` 排序时 `"10" < "2"` ⇒ 期望
    `(answer 3, question 10, question 2)`。
    红的样子：不排序（按段内行号序返回）⇒ question 2 会排在 10 前面，本条红。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 2, "two", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 10, "ten", [0.5, 0.6, 0.7, 0.8])
    store.put_row(EntityKey("answer", 3), {"src_id": 3})
    try:
        keys = store.read_committed().keys()
    finally:
        store.close()

    assert isinstance(keys, tuple), f"`keys()` 必须返回 tuple，实际 {type(keys).__name__}"
    assert keys == (EntityKey("answer", 3), EntityKey("question", 10),
                    EntityKey("question", 2)), f"排序不稳定：{keys}"


# ================================================================ 生命周期

def test_the_committed_read_refuses_to_serve_after_close(tmp_path):
    """`close()` 之后两个可见性入口都抛同一句"库已关闭"（与 `_row_segment_for_as_of` 同一条）。

    红的样子（不加守卫）：段已驻留那一格踩到已关闭句柄 ⇒ 底层
    `ValueError: I/O operation on closed file`（不是"库已关闭"）；段未驻留那一格则会
    新开一个只读段、而且再没人关（Windows 上挡住删目录）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    with pytest.raises(ValueError, match="库已关闭"):
        store.read_committed()
    with pytest.raises(ValueError, match="库已关闭"):
        store.read_uncommitted()
