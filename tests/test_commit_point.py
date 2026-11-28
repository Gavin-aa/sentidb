"""`commit.json` 的 v2 收口：`committed_rows`（按 kind）、`source_commit_seq`、
`commits.log`，以及 `Σ n_rows` 对拍。

判据来源：spec-1 §3.2 ②/②b/②c、§6.2 末（`DECISIONS` **D-02** 的口径：**全部**版本行，
不是与尾行对拍）、§6.3（`commits.log` 的四条判据）、§13（`source_commit_seq` 的时机）、
§7（三条时间轴）。

## 与计划原文不同、且**必须**不同的几处（实测，不是口味）

1. **条数不写死**（Z7：绝对条数一律作废，计划写的 "7 failed" 也作废）：Step 1 的代码块
   本身有 **9** 个 `def test_`（计划数错了），Step 3b 补 3 条，之后又补了加载/读口/守卫
   那几条（`commits.log` 尾记录截断、残尾与 `head` 对不上 / `seq` 不递增、读口在事务在飞时
   的切片、`committed_rows` 缺键补 0、纯删除守卫、缺 `lengths` 的 v2 提交点）⇒ 数字以
   **`pytest --collect-only` 为准**，别在这句里写。**"7 + 3 = 10 为准"那句话作废**。
2. **`commits.log` 的"重开后仍可读"是判据的一部分**：只断"关库前读得到"的话，
   "加载点"与 `_recover` 对它的截断**零判据**（一个每次都把整份文件读进来、开库时
   把提交点之外的尾巴也收下的实现照样绿）。所以 `test_commits_log_…` 里
   `again = MultiModelStore(tmp_path)` 之后要断 `again.committed_at(1) == at`。
3. **两条恒真断言删掉了**：`assert isinstance(stamp, int) and stamp > 0`（epoch 秒恒 > 0）
   与 `assert store._columns["question"] == ("src_id", "title", "created_at")`
   （那是 `DEFAULT_SCHEMA` 的字面量复制，改实现不会红）。
   计划里"三个时间轴互不相同"那句**一条比较都没有** ⇒ 这里真的比两条轴：
   `commits.log` 的入库时间 vs 行里的 `created_at`
   （第三条轴 `updated_at` 在本 Task 没有载体 ⇒ 如实登记为未覆盖，不写成恒真断言）。
4. **`_recover` / `_tracked_names()` / 读口各有一条判据**（`test_an_uncommitted_stamp_tail…`、
   `test_a_commits_log_that_disagrees_with_head…`、
   `test_the_read_port_does_not_see_the_stamp_of_the_transaction_in_flight`）：
   spec-1 §6.3 的"三处动作齐"（进 `_tracked_names()` + 每次追加 `_note` +
   `_recover` 截到 `lengths`）如果一条用例都没有，"截到 `lengths`"就会退化成
   "截到 `n//16*16`"（D-29 的同一类错，会保留提交点之外的行）而全绿。

## 两条已知窗口（`_Committed.from_payload()` 的 docstring 与本文件同一口径）

* `Σ n_rows` 对拍是**用例级**判据，不是开库期检查——**理由不是 I/O**：`__init__` 本来就
  `_load_versions()` 把已提交段**整份读了**，所以开库时对拍几乎零额外 I/O。真原因是
  **缺第二见证**：`committed_rows` 与 `Σ n_rows` 是"同一件事的两个读数"，而**迁移库**
  （`seq = 0` 的版本行）那一半的契约按 **D-09** 归 spec-6 — 在它落地之前，开库期对拍会把
  "合法但本 Task 没定义"的库判成 `Corrupt`。所以它只能当**写入路径的回归判据**。
* 迁移库（`seq = 0` 的版本行）按 **D-09** 归 spec-6 的 plan ⇒ 本文件只钉真实提交累加出来的
  那部分。本 Task **不做迁移**。
"""
import json
import struct

import pytest

from sentidb.identity import EntityKey, HAS_ROW
import sentidb.multimodel as mm

REC = struct.Struct("<BQII")       # `versions.log` 的记录：17 B
STAMP = struct.Struct("<Qq")       # `commits.log` 的记录：16 B
#: 6 个**有行段**的 kind（spec-1 §3.2 ②b）。刻意写成字面量：文件末尾那句
#: `SIX == {k.value for k in HAS_ROW}` 守的是**这份夹具**（`HAS_ROW` 变了而这里没跟 ⇒ 红）。
#: ⚠️ 它**不是实现的守卫**——常量比常量，实现把这六个名字硬编码也照样绿（已在
#: `test_committed_rows_has_exactly_the_six_row_kinds` 的 docstring 里登记为已知缺口）。
SIX = {"user", "question", "answer", "article", "pin", "comment"}


def payload(root):
    return json.loads((root / "commit.json").read_text(encoding="utf-8"))


def stamps(root):
    """盘上 `commits.log` 的每一条 `(seq, committed_at)`（**不经读口**：判据要独立一份）。"""
    path = root / mm.COMMITS_LOG
    raw = path.read_bytes() if path.exists() else b""
    assert len(raw) % STAMP.size == 0, f"{mm.COMMITS_LOG} 的残尾不是一条整记录：{len(raw)} B"
    return [STAMP.unpack_from(raw, offset) for offset in range(0, len(raw), STAMP.size)]


def versions(root):
    path = root / "versions.log"
    raw = path.read_bytes() if path.exists() else b""
    return [REC.unpack_from(raw, offset) for offset in range(0, len(raw), REC.size)]


def sums_by_kind(root):
    """`Σ n_rows` 按 kind 求和（**全部**版本行——D-02 的口径，不是尾行）。"""
    out: dict[str, int] = {}
    for code, _seq, _start, n_rows in versions(root):
        name = mm.KIND_NAME[code]
        out[name] = out.get(name, 0) + n_rows
    return out


def put_q(store, src_id, title="t"):
    store.put(EntityKey("question", src_id), row={"src_id": src_id, "title": title},
              vector=[0.1, 0.2, 0.3, 0.4])


def retarget(root, name, size):
    """绕过对象改盘：把提交点里 `name` 的长度改成 `size`（与既有用例同一个夹具写法）。"""
    path = root / "commit.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["lengths"][name] = size
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def disk(root):
    """库里每个文件的**原始字节**——用于断言"失败的开库一个字节都没动"。"""
    return {path.name: path.read_bytes() for path in sorted(root.iterdir()) if path.is_file()}


# ================================================================ `committed_rows`

def test_committed_rows_has_exactly_the_six_row_kinds(tmp_path):
    """spec-1 §3.2 **②b**：键集 = **6 个有行段的 kind**，**不含 `follow`**。

    把 `follow` 放进去 ⇒ `Σ n_rows` 的求和域、`budget // n_kinds` 的分母、`unverified`
    三处全错（而且都不报错）。键集必须与 `identity.HAS_ROW` **同源**
    （`DEFAULT_SCHEMA` 只有 5 个——它没有 `comment`）。

    ## ⚠️ 已知缺口：最后那句 `SIX == {k.value for k in HAS_ROW}` 不是实现的守卫

    它是**常量比常量**（测试文件里的字面量 `SIX` vs `identity.HAS_ROW`）：一个把六个名字
    **硬编码**在 `create()` 里的实现照样绿。它唯一能抓的是"`identity.HAS_ROW` 变了而
    测试里的 `SIX` 没跟"——那是**夹具**的守卫，不是实现的守卫。

    实现的同源由**另一处**承担：`multimodel` 模块在导入时 `raise`（`KIND_CODE` 与
    `HAS_ROW` 不等就炸），而 `create()` 的键集直接来自 `_ROW_KIND_NAMES`（= `HAS_ROW`）
    ——那条等价的硬编码变异**留在报告里**（预期存活），不假装这条断言守住了它。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
    finally:
        store.close()

    rows = payload(tmp_path)["committed_rows"]
    assert set(rows) == SIX, f"键集必须是 6 个有行段的 kind，实际 {sorted(rows)}"
    assert "follow" not in rows
    # ⚠️ 常量比常量：见 docstring 的"已知缺口"——它守的是夹具，不是实现。
    assert SIX == {k.value for k in HAS_ROW}, "夹具的 SIX 与 identity.HAS_ROW 不同源"


def test_committed_rows_equals_the_sum_of_version_rows(tmp_path):
    """**D-02 的对拍**：`committed_rows[kind] == Σ n_rows`（该 kind 的**全部**版本行）。

    错实现会拿"尾行"对拍 ⇒ 一批之后的第二次提交就对不上；把 `follow` 也放进求和域则
    两边一起错（这条用例的右边是 `SIX` 的键集，`follow` 不在里面）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
        put_q(store, 9002)
    finally:
        store.close()

    sums = sums_by_kind(tmp_path)
    assert sums.get("question") == 2, f"夹具前提：两笔提交写出两行版本，实际 {sums}"
    assert payload(tmp_path)["committed_rows"] == {k: sums.get(k, 0) for k in SIX}


def test_a_batch_counts_every_row_of_every_kind(tmp_path):
    """批提交里 kind 交错 ⇒ 每 kind 都要加够，且对拍仍然成立。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        store.put_many([
            mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                     vector=[0.1, 0.2, 0.3, 0.4]),
            mm.PutOp(EntityKey("answer", 7001), row={"src_id": 7001, "body_text": "x"},
                     vector=[0.2, 0.3, 0.4, 0.5]),
            mm.PutOp(EntityKey("question", 9002), row={"src_id": 9002, "title": "b"},
                     vector=[0.3, 0.4, 0.5, 0.6]),
        ])
    finally:
        store.close()

    rows = payload(tmp_path)["committed_rows"]
    assert rows["question"] == 2 and rows["answer"] == 1, rows
    assert rows == {k: sums_by_kind(tmp_path).get(k, 0) for k in SIX}


def test_create_writes_six_zeros(tmp_path):
    """`create()` 落的第一个提交点就带**六个 0**（不是空字典、也不是五张表）。

    空字典会让"键集 = 6 个 kind"这条在**新库**上不成立（第一次读的人先看到 `{}`，
    而 `budget // n_kinds` 会除以 0 或者漏掉 `comment`）；五张表 = 从 `DEFAULT_SCHEMA`
    生成键集，`comment` 当场缺席。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        data = payload(tmp_path)
    finally:
        store.close()

    assert data["committed_rows"] == {k: 0 for k in SIX}, data["committed_rows"]
    assert data["source_commit_seq"] == 0


def test_a_rolled_back_transaction_does_not_leak_into_committed_rows(tmp_path):
    """`_rollback()` 也要清本笔的版本登记——不清就是**静默**的错。

    字节被截回了、内存登记还在 ⇒ 下一笔把**回滚掉的行**也记进 `committed_rows`，
    于是 `committed_rows > Σ n_rows` 从此**不报错**（成功路径的用例一条都抓不到）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        with pytest.raises(RuntimeError, match="_fail_after='vector'"):
            store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "坏"},
                      vector=[0.1, 0.2, 0.3, 0.4], _fail_after="vector")
        assert store.orphan_tail_bytes() == 0, "回滚之后盘上还有没提交的字节"
        put_q(store, 9002)                       # 回滚后的**下一笔**才是唯一算数的
        rows = payload(tmp_path)["committed_rows"]
    finally:
        store.close()

    assert rows["question"] == 1, (
        f"回滚掉那一笔被记进了 committed_rows（只该算后一笔）：{rows}")
    assert rows == {k: sums_by_kind(tmp_path).get(k, 0) for k in SIX}


# ================================================================ 翻版本身

def test_the_commit_point_says_format_two(tmp_path):
    """**翻版本身**：新库写 `"format_version": 2`（旧代码于是拿到 `UnsupportedFormat`）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
    finally:
        store.close()
    assert payload(tmp_path)["format_version"] == 2


def test_a_version_one_library_is_refused_by_name(tmp_path):
    """翻版之后：**v1 的提交点必须被拒绝**（不是"容忍着读"）。

    ⚠️ 这与 T-d 的"容忍 `vector_dead` 数组"**不矛盾**：那条守的是"**v2 提交点里**出现
    老键"（例如手写夹具）；这里守的是"`format_version` 本身不是 2"。两者差着一个整库的
    处理代价（改一条 vs 重建），所以报的也是两种话术。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
    finally:
        store.close()

    path = tmp_path / "commit.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["format_version"] = 1
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    with pytest.raises(mm.UnsupportedFormat) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text, text
    assert "格式版本不认识" in text, text
    assert "重建" in text, text


# ================================================================ `source_commit_seq`

def test_source_commit_seq_starts_at_zero_and_is_not_bumped_per_commit(tmp_path):
    """spec-1 §13：建库写 `0`；**不做逐提交更新**（它不是"当前 head"）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        assert payload(tmp_path)["source_commit_seq"] == 0
        put_q(store, 9001)
        assert store.head == 1
        put_q(store, 9002)
        assert store.head == 2
        data = payload(tmp_path)
    finally:
        store.close()
    assert data["source_commit_seq"] == 0, "逐提交更新是错的（它是'由哪一版重建而来'）"


def test_source_commit_seq_is_written_after_a_full_rebuild(tmp_path):
    """重建完成后写当时的 `head`——用 `create()` + 显式 `mark_rebuilt()` 模拟一次全库重建。

    ⚠️ 真正的"从 raw 重建"按 D-09 归 **spec-6 的 plan**；本 Task 只提供写入口。

    **重建不是一次提交**：`mark_rebuilt()` 推进 `next_seq`/`head` 的话，会出现一个
    **从来没有数据的 `seq`**，而 `source_commit_seq` 会记成"重建之前"那一版。
    ⚠️ 这**不是**一条开库期判据：把重建实现成提交的话，`commits.log` 的行数与 `head`
    会**一起**前进 ⇒ `max(seq) == head` 仍然成立（判据③绿，实测）。所以判据只能钉在
    **两个读数没动**上（本用例）；"行数 == 提交次数"那条也只有用例级（§6.1 允许空洞 ⇒
    它**不是**格式不变量）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
        head = store.head
        store.mark_rebuilt()
        next_seq = store.next_seq
        after = store.head
        data = payload(tmp_path)
    finally:
        store.close()

    assert head == 1, "夹具前提：一次 put = 一笔提交"
    assert data["source_commit_seq"] == head == 1, data["source_commit_seq"]
    assert after == head, f"`mark_rebuilt()` 不许推进 `head`：{after} vs {head}"
    assert next_seq == head + 1, f"`mark_rebuilt()` 不许推进 `next_seq`：{next_seq}"


# ================================================================ `commits.log`（spec-1 §6.3）

def test_commits_log_has_one_row_per_commit_and_matches_head(tmp_path):
    """**`commits.log` 是"事实来源"级的新段，必须有判据**（审查 B8：原来一条用例都没有）。

    钉 spec-1 §6.3 能判的四条：
    ① `seq` **严格递增**；② **行数 == 提交次数**（`mark_rebuilt()` **不算提交**，
    `delete_many()` **算**）；③ `max(seq) == head`；④ 读口 `committed_at()` 原样取自
    本文件，且**重开后仍然读得到**（那是"加载点 + `_recover` 截断"唯一的判据）。
    第 ⑤ 条（`updated_at` 缺则 `null`）归 T-i。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)                                  # 提交 1
        put_q(store, 9002)                                  # 提交 2
        store.mark_rebuilt()                                # **不是提交**
        store.delete_many([EntityKey("question", 9002)])    # 提交 3（删也是一笔）
        head = store.head
        at = store.committed_at(1)
        assert store.committed_at(999) is None
        # `seq` **不猜**：`bool` 是 `int` 的子类（`committed_at(True)` 静默读成 seq 1
        # 会让"查第几版"变成一个布尔问题）。
        with pytest.raises(ValueError):
            store.committed_at(True)
    finally:
        store.close()

    assert head == 3, f"两次 put + 一次删 = 三笔提交，head 该是 3，实际 {head}"
    records = stamps(tmp_path)
    seqs = [seq for seq, _at in records]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs), f"seq 必须严格递增：{seqs}"
    assert len(seqs) == 3, (
        f"三笔提交 = 三行（`mark_rebuilt()` 不算提交），实际 {seqs}")
    assert max(seqs) == head == 3, f"max(seq) == head，实际 max={max(seqs)} head={head}"
    assert at == records[0][1], f"读口必须原样取自 commits.log，实际 {at} vs {records[0][1]}"

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.committed_at(1) == at, (
            "重开之后读不到那一行——加载点（`lengths` 切片）或 `_recover` 的截断错了")
        assert again.committed_at(0) is None
        assert again.committed_at(999) is None
        assert again.head == head
    finally:
        again.close()


def test_a_pure_delete_commit_writes_exactly_one_stamp(tmp_path):
    """**提交路径清单的守卫**：`delete_many()` 也是一笔提交 ⇒ 它必须留下恰好一行时间戳。

    与 `test_commits_log_has_one_row_per_commit_and_matches_head` 分工不同：那条把删除
    混在三次提交里、看的是"总数对得上"；这条把删除**单独隔离**出来，看的是**增量**——
    删之前/之后各读一次本文件的字节数与行数，删除那一笔必须**恰好贡献 16 B / 一行**，
    且那一行的 `seq == head`、`committed_at(head)` 就是它的时间、`Σ n_rows` 与版本账一致。

    ⚠️ **"整份文件恰好 16 B"做不到，这不是夹具偷懒**：空库没有东西可删，而
    `delete_many()` 对"本来就不在"的实体**不提交**（一个字节都不写、不换提交点）——
    要删的先得有数据，而有数据的那一笔本身必然也是一笔提交。所以"删除是**唯一**的提交"
    只能钉在**增量**上（`head` 与文件长度同时 +1 行 = 它真的吃掉了一个号）。

    前置的 `put_row` **故意只用行投影**：它不碰向量，于是这条用例同时说明"删除提交与
    向量那一侧无关"——时间戳的唯一来源是 `_before_commit()`。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        store.put_row(EntityKey("question", 9001), {"src_id": 9001, "title": "t"})
        before_size = (tmp_path / mm.COMMITS_LOG).stat().st_size
        before = stamps(tmp_path)
        assert before_size == STAMP.size and len(before) == 1, "夹具前提：一条数据 = 一笔提交"
        head_before = store.head
        assert head_before == 1

        store.delete_many([EntityKey("question", 9001)])        # **唯一的一次删除提交**
        head = store.head
        at = store.committed_at(head)
        written = payload(tmp_path)["committed_rows"]
    finally:
        store.close()

    raw = (tmp_path / mm.COMMITS_LOG).read_bytes()
    assert len(raw) == before_size + STAMP.size, (
        f"删除那一笔该恰好贡献 16 B，实际 {len(raw) - before_size} B"
        "（漏了就是没有时间戳；多写就是一笔记两行）")
    records = stamps(tmp_path)
    assert len(records) == len(before) + 1, (
        f"删除是一笔提交 ⇒ 多一行，实际 {len(records)} 行")
    assert head == head_before + 1 == 2, (
        f"删除吃掉了一个 `seq`（head 该 {head_before + 1}），实际 {head}")
    assert records[-1][0] == head, (
        f"新增的那一行必须是这一笔的号 {head}，实际 {records[-1][0]}")
    assert at == records[-1][1], (
        f"`committed_at(head)` 必须原样取自那一行，实际 {at} vs {records[-1][1]}")
    # 删除不写版本行（`versions.log` 只记"哪一版在哪个 seq"）⇒ D-02 的对拍照旧成立：
    # `committed_rows` 数的是**全部版本行**，不是"还活着的行"。
    assert sums_by_kind(tmp_path)["question"] == 1
    assert written == {k: sums_by_kind(tmp_path).get(k, 0) for k in SIX}


def test_the_three_time_axes_are_distinct_fields_not_one_borrowed_value(tmp_path):
    """spec-1 §6.3 判据 2 / §7：**入库时间不许顶替 `created_at`**（两个轴，两个值）。

    ⚠️ 这条**不能用 `history_of`**（那是 T-i 的东西，T-e 不许反向依赖）⇒ 只比 T-e
    自己能看见的两条轴：`committed_at(seq)`（`commits.log` 的入库时间）与**行里的
    `created_at`**（创作时间）。

    **第三条轴（`updated_at`）在本 Task 里没有载体**：`question` 那张表根本没有这一列，
    而"缺就报 null"是 T-i 的读接口
    ——这里如实登记为**未覆盖**，不写成一条看起来在测它的恒真断言
    （计划原文那两条 `isinstance(stamp, int)` / `_columns == (…)` 正是那种恒真）。
    """
    created_at = 1_000_000_000          # 创作轴：夹具给的固定值（与"现在"差着二十多年）
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        store.put(EntityKey("question", 9001),
                  row={"src_id": 9001, "title": "t", "created_at": created_at},
                  vector=[0.1, 0.2, 0.3, 0.4])
        stamp = store.committed_at(1)
        row = store.get_row(EntityKey("question", 9001))
    finally:
        store.close()

    records = stamps(tmp_path)
    assert len(records) == 1
    assert records[0][0] == 1
    assert stamp == records[0][1], f"读口必须原样取自 commits.log，实际 {stamp} vs {records}"
    assert row["created_at"] == created_at, "夹具前提：创作轴真的写进去了"
    assert stamp != created_at, (
        "入库时间与创作时间是**两条轴**：一个实现把 `committed_at` 读成行里的 "
        "`created_at` 时这条红（spec-1 §7 的三条时间轴）")


def test_an_uncommitted_stamp_tail_is_dropped_at_open(tmp_path):
    """`commits.log` 的**加载点**：`_recover` 截到 `lengths`，`lengths` 里没有它时会丢。

    注入的是"时间戳已写、提交点还没翻就被 kill"那一格（绕过对象往尾巴塞一条整记录）。
    三处动作各有一条判据：
    ① 进 `_tracked_names()` ⇒ `orphan_tail_bytes()` 看得见这 16 B；
    ② `_recover` 截到 `lengths` ⇒ 重开之后那 16 B 不在盘上。
       ⚠️ 这一格**专门挑"总长度是 16 的整数倍"**（16 B 已提交 + 16 B 尾巴 = 32 B）：
       照 `n // 16 * 16` 截的实现在 32 B 上一个字节都不截 ⇒ 这条断言红（实测，见报告）。
    ③ 读口**看不见**那条未提交的 `seq`（`committed_at(99) is None`）——在**这里**它是
       ② 的推论；"读口真的按 `lengths` 切片"的判据在
       `test_the_read_port_does_not_see_the_stamp_of_the_transaction_in_flight`
       （那里盘上同时有"已提交的那条"与"本笔刚写的那条"，只有切片能把它们分开）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
        committed = (tmp_path / mm.COMMITS_LOG).stat().st_size
        assert committed == STAMP.size, f"一笔提交 = 一行 16 B，实际 {committed} B"
        with open(tmp_path / mm.COMMITS_LOG, "ab") as handle:
            handle.write(STAMP.pack(99, 1_234_567_890))
        assert store.orphan_tail_bytes() == STAMP.size, (
            "`commits.log` 没进 `_tracked_names()` ⇒ `orphan_tail_bytes()` 看不见这条尾巴")
    finally:
        store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert (tmp_path / mm.COMMITS_LOG).stat().st_size == committed, (
            "`_recover` 没把提交点之外的 16 B 截掉 ⇒ 未提交的时间戳被当成事实")
        assert again.committed_at(99) is None, (
            "读口读到了提交点之外的记录（它必须按 `lengths` 切片）")
        assert again.committed_at(1) is not None, "截断把提交过的记录也带走了"
    finally:
        again.close()


def test_the_read_port_does_not_see_the_stamp_of_the_transaction_in_flight(tmp_path, monkeypatch):
    """读口只认**提交点那一段**：本笔那 16 B 在提交之前**不算**（与"未提交的行"同一条）。

    这条钉的是 `_load_commits()` 的 `committed_size` 切片：它的**默认值是 `0`、不是
    `None`**（`None` 在本仓的读法里常表示"读整份文件"），而这个函数恰好是"提交之后
    `_forget_read_caches()` 把缓存置空、下一笔事务里第一次读"的那条路径 ⇒ 不给切片就会
    在**事务在飞**时读到本笔的时间戳（一个还没提交的事实）。

    ⚠️ 只在"缓存恰好为空"的那一刻可达，所以夹具必须让 `_commits is None`：上一笔提交
    刚把它置空，而这一笔还没有提交。用 `_pause_before_commit` 停在"时间戳已写、提交点
    还没翻"的那一格，把两个读数都取一次。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)                              # 提交 1（之后 `_commits` 被置空）
        assert store._commits is None, "夹具前提：上一笔提交把读数缓存置空了"
        pending = store.next_seq                        # 这一笔会用的号
        seen: dict = {}

        def during(_seconds):
            seen["size"] = (tmp_path / mm.COMMITS_LOG).stat().st_size
            seen["in_flight"] = store.committed_at(pending)
            seen["committed"] = store.committed_at(1)

        monkeypatch.setattr(mm.time, "sleep", during)
        store.put(EntityKey("question", 9002), row={"src_id": 9002, "title": "t"},
                  vector=[0.1, 0.2, 0.3, 0.4], _pause_before_commit=True)
        head = store.head
        monkeypatch.undo()
    finally:
        store.close()

    assert seen, "`_pause_before_commit` 没停住——钩子没生效"
    assert seen["size"] == 2 * STAMP.size, (
        f"停住时盘上该有两条记录（已提交 1 条 + 本笔 1 条），实际 {seen['size']} B")
    assert seen["in_flight"] is None, (
        f"读到了**本笔还没提交**的时间戳（seq {pending}）：读口没有按 `lengths` 切片")
    assert seen["committed"] is not None, "已提交的那一条读不到（切片切过头了）"
    assert head == 2


def test_a_commits_log_that_disagrees_with_head_is_corrupt(tmp_path):
    """spec-1 §6.3 判据 5 / 判据 1：`max(seq)` 与提交点里的 `head` 是**同一数值的两个见证**。

    不等 ⇒ `CORRUPT`（不是"以文件为准"——那样 `head` 会静默变旧，下一次写重发一个
    已经用过的号）。四个探针各钉一条加载期的 `Corrupt`（`_read_commit_log` 的 5 个
    `raise` 里，第 1 条"提交长度不是 16 的整数倍"与第 2 条"盘上比提交点短"各一格）：
    ① `max(seq) != head`；② 提交长度不是 16 的整数倍（残尾）；③ `seq` 不严格递增
    （重复的号 = 有一笔回滚没把它写下的 16 B 截掉）；④ 提交长度**比盘上长**
    （`lengths` 被改大 ⇒ "提交过的字节丢了"，不是残尾）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
        put_q(store, 9002)
        assert store.head == 2
    finally:
        store.close()

    path = tmp_path / mm.COMMITS_LOG
    whole = path.read_bytes()
    assert len(whole) == 2 * STAMP.size

    path.write_bytes(whole[:-STAMP.size])              # 少一条 ⇒ max(seq) = 1 != head = 2
    retarget(tmp_path, mm.COMMITS_LOG, len(whole) - STAMP.size)
    with pytest.raises(mm.Corrupt) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "commits.log" in text and "head" in text, text

    path.write_bytes(whole[:-4])                       # 残尾 12 B ⇒ 不是一条整记录
    retarget(tmp_path, mm.COMMITS_LOG, len(whole) - 4)
    with pytest.raises(mm.Corrupt, match="16"):
        mm.MultiModelStore(tmp_path, embedding=None)

    # 重复的号：`max(seq)` 仍然是 head（= 2）⇒ 只有"严格递增"这条能抓住它。
    path.write_bytes(STAMP.pack(2, 0) + whole[STAMP.size:])
    retarget(tmp_path, mm.COMMITS_LOG, len(whole))
    with pytest.raises(mm.Corrupt) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    assert "严格递增" in str(caught.value), str(caught.value)

    # `lengths` 比盘上大 1 B：这一格**不是**残尾（盘上 32 是 16 的整数倍），
    # 而是"提交过的字节丢了"——两条分支的报错话术不同，所以各要一个探针。
    path.write_bytes(whole)
    retarget(tmp_path, mm.COMMITS_LOG, len(whole) + 1)
    with pytest.raises(mm.Corrupt) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    assert "丢了" in str(caught.value), str(caught.value)


def test_a_v2_commit_point_without_lengths_is_refused_before_anything_is_truncated(tmp_path):
    """缺**整份** `lengths` ⇒ 报错，**且盘上一个字节都不许动**（M1：静默毁库那条路）。

    `payload.get("lengths", {})` 会把"没有 `lengths`"读成"一个字节都没提交" ⇒ `_recover`
    按 `want = 0` 把盘上每个 tracked 文件**截成 0**。两档都实测过：
    `head > 0` 时**先把数据截光**、再报一句误诊的"`commits.log` 里一条记录都没有"；
    **`head = 0` 时连报错都没有（开库成功）⇒ 完全静默地毁库**。
    后果不可逆，所以判据必须**两半**：
    ① 开库报错、消息点名 `lengths`（且不是"一条记录都没有"那句误诊）；
    ② 失败之后盘上每个文件的字节与之前**逐个相同**（"拒绝"必须发生在任何截断之前）。
    ⚠️ 夹具前提**写死那 6 个 tracked 文件**（而不是"有一个非空就行"）：这条用例是"静默
    毁库"的**唯一守卫**，将来某个文件不再被写出时，它不许**静默退化成"少比几个文件"**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)                       # 让库里有数据、`head > 0`
        assert store.head == 1
    finally:
        store.close()

    path = tmp_path / "commit.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("lengths")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    before = disk(tmp_path)
    truncated = {"commits.log", "question.rows", "vectors.ids", "vectors.seg",
                 "versions.log", "versions-by-key.tsv"}
    assert truncated <= set(before), (
        f"夹具前提：这 6 个 tracked 文件都该在盘上，实际 {sorted(before)}")
    for name in sorted(truncated):
        assert before[name], (
            f"夹具前提：{name} 非空（截断才看得见），实际 {len(before[name])} B")

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "lengths" in text, text
    assert "一条记录都没有" not in text, (
        f"报的是别处的误诊——数据已经被截光了才轮到它：{text}")
    assert disk(tmp_path) == before, (
        "开库失败时盘上被改了字节：`_recover` 在拒绝之前跑了，那条路会静默把整库截成 0")


def test_create_does_not_advance_memory_when_the_commit_point_write_fails(tmp_path, monkeypatch):
    """`create()` 也**不许内存领先于盘**：`_write_commit()` 抛 ⇒ `self._committed` 没被换掉。

    对照的是 `mark_rebuilt()` / `_commit_atomically()` 同一条纪律。写成"先赋给
    `self._committed`、再写盘"的话，写失败之后内存里那份已经是"六个 0 +
    `source_commit_seq = 0`"，而盘上根本没有 `commit.json`——下一次提交会把一个
    **从没落过盘**的东西当已提交状态往上叠（N1 复审的故障注入实测）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    before = store._committed

    def boom(_committed):
        raise OSError("注入：提交点写不下去")

    monkeypatch.setattr(store, "_write_commit", boom)
    with pytest.raises(OSError, match="提交点写不下去"):
        store.create()
    monkeypatch.undo()

    assert store._committed is before, (
        "`create()` 在写盘失败之后把内存那份换掉了——内存领先于盘")
    assert store._committed.committed_rows == {}, (
        "内存里已经种上六个 0 了，而盘上没有提交点")
    assert not (tmp_path / "commit.json").is_file()
    store.close()


def test_a_commit_point_missing_some_kinds_is_filled_with_zero(tmp_path):
    """`committed_rows` **缺键补 0**（它是纯派生，`versions.log` 推得出来）。

    不补的话，一个少了某个 kind 的 v2 提交点在被读过一次之后，**下一笔提交**写出的
    `committed_rows` 仍然少那一格——而 `Σ n_rows` 的求和域、`budget // n_kinds` 的分母
    从此少一个 kind，**不报错**。所以判据要跨过"读 → 再提交 → 再读"这条链。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
    finally:
        store.close()

    path = tmp_path / "commit.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["committed_rows"].pop("comment")              # 手写掉一个 kind（其余键不动）
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again._committed.committed_rows["comment"] == 0, (
            "缺的 kind 必须补 0，不是从键集里消失")
        put_q(again, 9002)                             # 再提交一笔 ⇒ 落盘的键集仍须是 6 个
        written = payload(tmp_path)["committed_rows"]
    finally:
        again.close()

    assert set(written) == SIX, f"提交之后键集又少了一格：{sorted(written)}"
    assert written == {k: sums_by_kind(tmp_path).get(k, 0) for k in SIX}

    # **整键都没有是另一条口径**：v2 的提交点必须记这两格 ⇒ 报错（不猜、不补）。
    # 与"缺一个 kind 补 0"不矛盾：`committed_rows` 是**纯派生**，缺一格推得出来；
    # 而"整个键没有"意味着这份提交点不是本版本写的（或被人删了），补 0 会让
    # `source_commit_seq` 静默变回 0（"由哪一版重建而来"这一格就假了）。
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.pop("committed_rows")
    raw.pop("source_commit_seq")
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "committed_rows" in text and "source_commit_seq" in text, text


# ================================================================ 读侧的形状

def test_a_foreign_kind_in_committed_rows_is_refused(tmp_path):
    """多出来的 kind（`follow` 是最容易混进来的一个）⇒ 开库**当场报错并点名它**。

    容忍它的话，`Σ n_rows` 的求和域、`budget // n_kinds` 的分母都会把它算进去
    ——而它**没有行段、没有版本行**，于是那两个数从此没有意义。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_q(store, 9001)
    finally:
        store.close()

    path = tmp_path / "commit.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["committed_rows"]["follow"] = 0
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "committed_rows" in text, text
    assert "follow" in text, text
