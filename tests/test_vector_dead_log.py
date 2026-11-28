"""`vector_dead.log`：向量的 (born, dead) 与"删掉 commit.json 那个数组"。

判据来源：spec-1 §4.2 的契约表 + 同节的裁定段（为什么必须有 born_seq）。

## 这份用例守的三件事（各自都不是同一个错法）

* **记录的三个字段**：`(row, born_seq, dead_seq)`。只记死亡方向（`born` 写 0）的实现
  挡不住"生在 `s` 之后"——`AS OF s` 的语义靠的是**两个方向**都在。
* **提交点里两件事同时成立**：新段进 `lengths`、旧键 `vector_dead` 消失（D-19：一笔）。
* **加载点**：`_recover` 按 `lengths` 截（D-29 / D-32 / D-33 的统一口径），
  残尾只在**加载**这一侧报 `Corrupt`。所以有一条用例**真走 `MultiModelStore(...)`
  开库路径**，否则"截到哪 / 在哪解析"没有任何东西守着。

## 与计划原文不同、且**必须**不同的两处

1. **计划的 "Expected: 4 failed / 1 passed" 作废**：首跑（当时 8 条）**全红**——"老数组当
   空集"那条今天就是红的（`vector_dead=[0]` 会被读进来 ⇒ 行 0 判死 ⇒ `assert 0 == 1`）。
   它是"把容忍写错成报错"的**回归守卫**，不是"今天已经绿着的夹具"。
   后续补的**孤儿尾巴**那条在旧代码上**同样红**——复审把本文件放进 `a2df901` 的独立副本
   实测 **9 failed**（当时 9 条 = 原 8 + 孤儿尾巴）。本文件现 **12 条**（再加：非数组的
   坏形状、同批重复 key、≥2 条死记录）。
2. **计划的"`vector_dead.log` 比 `(row, dead)` 集合"作废**：`dead_seq` 是**提交号**，
   跨提交粒度不可比（批提交里覆盖与创建旧行是**同一笔** ⇒ `born == dead == 批的 head`；
   逐条写是 `born=2、dead=7`）⇒ `tests/test_batch_commit.py` 改成"记录数 + 行号序列 +
   两侧 seq 形状各自对"。

## 过渡窗口（T-e 已经把它关上了）

`commit.json.vector_dead` 已不再写出（D-19 与新增段同一笔），而 T-d 那一刻
`COMMIT_FORMAT` 还是 1 ⇒ **pre-T-d 的代码**打开这种库时 `payload.get("vector_dead", [])`
得到空 ⇒ 死向量**静默复活**、不报错。**T-e 把 `COMMIT_FORMAT` 翻到 2**，旧代码于是在
`from_payload()` 的版本门拿到 `UnsupportedFormat` —— 窗口关闭。这一条**实测过**：
用 `git archive a2df901` 导出的 pre-T-d 代码打开当前代码写的库，得到的是
`UnsupportedFormat`（"提交点的格式版本不认识：2（只认 1）"），不是"静默打开"。
详见 `_Committed.from_payload()` 的 docstring 与 `tests/test_commit_point.py`。

## 一条已知的等价变异（裁定：预期存活，不为它加结构断言）

"`_load_vector_dead()` 挪到 `_recover()` **之前**"**单独**不红：真正承重的保护是
"**读侧按 `lengths` 切片**"（`test_an_uncommitted_tail_record_is_dropped_at_open` 钉着
它）。加载点先后是**防御性顺序**；为它加"记先后"的结构断言只是把无关实现细节钉死，
守不住任何真实后果。危险的是"**早加载 + 读整份文件**"这个组合——那条组合变异已被上面
那条用例杀死（实测）。照 T-c 的 N1 写法登记，**不假装它需要被杀死**。
"""
import json
import struct

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm

REC = struct.Struct("<IQQ")          # row:u32 + born_seq:u64 + dead_seq:u64 = 20 B
DEAD = "vector_dead.log"


def dead_bytes(root):
    path = root / DEAD
    return path.read_bytes() if path.exists() else b""


def put_q(store, src_id, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": f"q{src_id}"}, vector=vec)


def retarget(root, name, size):
    path = root / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["lengths"][name] = size
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def test_overwriting_a_vector_records_born_and_dead_seq(tmp_path):
    """一条死行 = `(row, born_seq, dead_seq)`；`born_seq` 是**它生下来的那一笔**。

    错实现会写成 `(row, 0, seq)`（只记死亡方向）⇒ spec-1 §4.2 的裁定段说的那件事：
    `AS OF s` 挡得住"死在 s 之后"，**挡不住"生在 s 之后"**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])        # 行 0，seq 1
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])        # 行 1，seq 2；行 0 死
    head = store.head
    assert store.orphan_tail_bytes() == 0, "提交之后不许留下孤儿字节"
    store.close()

    raw = dead_bytes(tmp_path)
    assert len(raw) == 20, f"一条死行记录必须正好 20 B，实际 {len(raw)}"
    row, born, dead = REC.unpack(raw)
    assert (row, born, dead) == (0, 1, head)


def test_the_segment_is_tracked_and_the_array_is_gone_from_the_commit_point(tmp_path):
    """两件事必须同时成立：**新段进 `lengths`**、**旧键在提交点里消失**。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])
    store.close()

    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert "vector_dead" not in payload, f"v2 必须删掉这个键，实际还有：{sorted(payload)}"
    assert payload["lengths"][DEAD] == (tmp_path / DEAD).stat().st_size == 20


def test_deleting_an_entity_also_records_its_vector_as_dead(tmp_path):
    """`delete_many` 那条路也要写这条记录（今天它只往内存集合里塞）。

    红的样子：删完之后 `vector_dead.log` 里没有这条 —— 那么重建（或 v1 库升级）时
    这个向量会**复活**，而 `verify()` 的"同身份两行活向量"要等重开才看得见。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    store.delete_many([EntityKey("question", 9001)])
    head = store.head
    assert store.orphan_tail_bytes() == 0, "删除提交之后不许留下孤儿字节"
    store.close()

    raw = dead_bytes(tmp_path)
    assert len(raw) == 20
    row, born, dead = REC.unpack(raw)
    assert (row, born, dead) == (0, 1, head)


def test_deleting_the_same_entity_twice_writes_one_record(tmp_path):
    """幂等：第二次 `delete_many` 什么也没删 ⇒ **不许**再落一条死行记录。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    key = EntityKey("question", 9001)
    assert store.delete_many([key]) == [1]
    assert store.delete_many([key]) == [0], "第二次删同一个实体应当什么都没删（幂等）"
    store.close()

    raw = dead_bytes(tmp_path)
    assert len(raw) == 20, f"同一条死行只该有一条 20 B 记录，实际 {len(raw)}"


def test_killing_the_same_row_twice_in_one_transaction_writes_one_record(tmp_path):
    """`_kill_vector_row` 自己也要幂等（调用点不止 `_append_vector` 一处）。

   `delete_many` 的 `plans` 在 `_begin()` **之前**快照：同一个 key 在一批里出现两次时，
    两个 plan 带着**同一个行号**进同一笔事务 ⇒ 不挡会落下两条一模一样的记录。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    store._begin()
    try:
        store._kill_vector_row(0, 1)
        store._kill_vector_row(0, 1)         # 同一行、同一笔 ⇒ 只该落一条
        store._commit_atomically()
    except BaseException:
        store._rollback()
        raise
    assert store.orphan_tail_bytes() == 0, "提交之后不许留下孤儿字节（与全仓惯例同一条）"
    store.close()

    raw = dead_bytes(tmp_path)
    assert len(raw) == 20, f"同一行同一笔杀两次只该有一条记录，实际 {len(raw)}"


def test_an_uncommitted_tail_record_is_dropped_at_open(tmp_path):
    """**真的走 `MultiModelStore(...)` 开库路径**：`_recover` 截到 `lengths`，不是 `n//20*20`。

    要点：尾巴是一条**整整 20 B 的完整记录**（`n % 20 == 0`）——按"记录边界对齐"截
    看不出任何异常，于是提交点之外的那条记录会被当成真的：**一条活向量静默变死**。
    这条用例是唯一守"截到哪"的东西：让 `_recover` 按 `n//20*20`（"记录边界对齐"）截，
    它会红。**单独**把 `_load_vector_dead()` 挪到 `_recover()` **之前**则**不会红**——
    那是**等价变异**（承重的是读侧按 `lengths` 切片，见模块 docstring 那条裁定）；
    真正会红的是"**早加载 + 读整份文件**"这个组合，本用例正是它的杀手（实测）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])        # 行 0
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])        # 行 1；行 0 死
    head = store.head
    store.close()

    path = tmp_path / DEAD
    assert path.stat().st_size == 20
    path.write_bytes(dead_bytes(tmp_path) + REC.pack(1, head, head))   # 行 1 还没死
    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert payload["lengths"][DEAD] == 20, "夹具前提：提交点没记这条尾巴"

    opened = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert opened.recovered_tails == [(DEAD, 20)], (
            "提交点之外的 20 B 孤儿尾巴必须被**如实报出来**")
        assert path.stat().st_size == 20, (
            "必须截到提交点里记的长度；按 `n // 20 * 20` 截会留下这条完整记录")
        assert opened.vector_live_rows() == {EntityKey("question", 9001): 1}, (
            "那条尾巴被当真了 ⇒ 行 1 也进死行表 ⇒ 活向量静默消失")
        assert opened.get_vector(EntityKey("question", 9001)) is not None
        assert opened.orphan_tail_bytes() == 0
    finally:
        opened.close()


def test_an_orphan_tail_is_counted_and_dropped_before_the_next_write(tmp_path):
    """`vector_dead.log` 必须进 `_tracked_names()`：尾巴要**数得出来**、写之前截掉。

    这一格与"重开时 `_recover` 截断"**不是同一件事**：`_recover` 的名单是
    `set(_tracked_names()) | set(lengths)`，所以段名在 `lengths` 里时它照样能截；
    真正只靠 `_tracked_names()` 的是 `orphan_tail_bytes()` 与 `_begin() →
    `_drop_orphan_tails()`。漏登记的表现不是开库报错，而是：有人绕过对象在文件末尾
    留了一条 20 B 假记录时，**数不出来、也不截**，下一次写把它算进提交点的长度 ⇒
    一条活向量静默变死。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])        # 行 0
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])        # 行 1；行 0 死
    key = EntityKey("question", 9001)
    store.close()

    opened = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        # **契约断言**：死行段必须在 `_tracked_names()` 里。真正只认这份名单的是
        # `orphan_tail_bytes()` 与 `_begin() → _drop_orphan_tails()`（`_recover()` 的名单
        # 还并了 `lengths`，所以它不能替这条断言说话）。漏登记 ⇒ 下面那条尾巴数不出来、
        # 也不截 ⇒ 下一次写把假记录算进提交点的长度 ⇒ 一条活向量静默变死。
        assert DEAD in opened._tracked_names(), (
            "死行段必须进 `_tracked_names()`：`orphan_tail_bytes()` 与 "
            "`_drop_orphan_tails()` 只认这份名单")
        # 模拟"绕过对象在盘上留下的未提交字节"（上一次回滚自己失败了）。
        with open(opened.path / DEAD, "ab") as handle:
            handle.write(REC.pack(1, 0, 0))
        assert opened.orphan_tail_bytes() == 20, (
            "死行段的孤儿尾巴必须被 `orphan_tail_bytes()` 数出来（它只认 `_tracked_names()`）")

        put_q(opened, 9001, [0.9, 0.8, 0.7, 0.6])   # 覆盖行 1 ⇒ `_begin()` 先截尾巴
        assert opened.orphan_tail_bytes() == 0
        assert (tmp_path / DEAD).stat().st_size == 40, (
            "应当是 20 B 已提交（行 0）+ 20 B 本笔（行 1），假记录那条已被截掉")
        assert opened.vector_live_rows() == {key: 2}
    finally:
        opened.close()


def test_an_old_array_is_tolerated_as_an_empty_set(tmp_path):
    """spec-1 §4.2（Z12 裁定）：`commit.json.vector_dead` 这个**老键**读到就**当空集**。

    ⚠️ **T-e 起，`format_version: 1` 的库在版本门就被 `UnsupportedFormat` 整体拒开**
    （`COMMIT_FORMAT = 2`）⇒ 这条用例的夹具**不是**一个真实 v1 库，而是"**手写的 v2
    夹具仍带老键**"：`format_version` 保持新代码写下的 **2**，只往提交点里注入
    `vector_dead`。真实 v1 库到不了 `from_payload()` 的这一行（见该函数 docstring /
    `DECISIONS` D-34 / D-35）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    store.close()

    path = tmp_path / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["format_version"] == 2, "夹具前提：这是 v2 提交点 + 老键，不是 v1 库"
    payload["vector_dead"] = [0]                     # 老键的形状（v2 夹具里注入）
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    opened = mm.MultiModelStore(tmp_path, embedding=None)   # 不许抛
    try:
        # ⚠️ **不许用 `vector_rows`**：它是"总行数（含死行）"，把老数组**当真**
        #    （row 0 记成死的）也还是 1 ⇒ 对"当空集 vs 当真"零分辨力（charter §9）。
        #    要用 liveness 口径。
        assert len(opened.vector_live_rows()) == 1, "老数组当空集 ⇒ 那一行仍算活"
        assert opened.get_vector(EntityKey("question", 9001)) is not None
    finally:
        opened.close()


def test_a_torn_dead_record_is_refused_at_load(tmp_path):
    """`n % 20 != 0` ⇒ `CORRUPT`（**加载**这一侧）；`_recover` 的截断保留不动。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])
    store.close()

    path = tmp_path / DEAD
    raw = dead_bytes(tmp_path)
    path.write_bytes(raw + b"\x01\x02\x03")          # 3 B 残尾
    retarget(tmp_path, DEAD, len(raw) + 3)           # size == want ⇒ `_recover` 不截

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "CORRUPT" in text and DEAD in text and "残尾 3 字节" in text, (
        f"报错要给出**读到**的字节数与残尾数（`{text}`）——只断 `\"3\" in text` 会被 "
        f"`23`、`20 B` 或 tmp 路径里的数字蒙混过关")


def test_a_non_array_vector_dead_key_is_refused(tmp_path):
    """形状校验 ≠ 把老数组当真：`{"vector_dead": "garbage"}` 是**坏提交点**，当场报错。

    Z12 容忍的是 **v1 的合法形状**（数组）。不校验的话它会静默开库，而
    `from_payload()` 的首句是"形状不对当场报错，不猜"——两句话不能同时为真。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    store.close()

    path = tmp_path / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["vector_dead"] = "garbage"               # 不是数组：坏形状
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="vector_dead 必须是一个数组"):
        mm.MultiModelStore(tmp_path, embedding=None)


def test_deleting_the_same_entity_twice_in_one_batch(tmp_path, monkeypatch):
    """同一个 key 在一批里出现两次：**不抛**、只落**一条**死行、**本笔立刻看不见**它。

    `delete_many` 的 `plans` 在 `_begin()` **之前**快照 ⇒ 两个 plan 带着同一个行号和
    同一份 `_vector_live` 缓存进同一笔事务。三件事必须一起成立（各自杀一种错实现）：

    * **不抛**：`del self._vector_live[key]` 之前要有存在性守卫（没有 ⇒ 第二个 plan
      `KeyError`）；
    * **只落一条 20 B**：`_kill_vector_row` 幂等（没有 ⇒ 40 B 两条一模一样的记录）；
    * **本笔立刻看不见**：提交那一刻的 `vector_live_rows()` 不许含这个 key（缓存若不删，
      它仍指着**已经死了的**行 0，而重建会把它排除——两读法各说各话）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    key = EntityKey("question", 9001)

    snapshots = []
    original_commit = mm.MultiModelStore._commit_atomically

    def spy_commit(self_):
        snapshots.append(dict(self_.vector_live_rows()))
        return original_commit(self_)

    monkeypatch.setattr(mm.MultiModelStore, "_commit_atomically", spy_commit)
    try:
        assert store.delete_many([key, key]) == [1, 1], "两个 plan 各带走 1 行"
    finally:
        store.close()
    assert snapshots == [{}], (
        "提交那一刻 `vector_live_rows()` 必须已经不含这个 key（含 `_pending_dead`）")
    assert len(dead_bytes(tmp_path)) == 20, "同一行同一批杀两次只该有一条记录"

    opened = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert opened.vector_live_rows() == {}, "死行在重开之后仍然不活"
        assert opened.orphan_tail_bytes() == 0
    finally:
        opened.close()


def test_two_dead_rows_are_both_read_back(tmp_path):
    """**一条以上**死记录：`_read_vector_dead` 必须把每一条都读出来，不是只读第一条。

    一条记录的实现（`unpack_from(blob, 0)` 之后收工）在这条用例上有两个可观察后果：
    文件长度还是 40 B（截断/字节校验看不出），但 `_read_vector_dead()` 只剩 `{0}` ⇒
    重开之后行 1 的旧向量**仍然算活**，`verify()` 的"恰好一行"按重复身份报缺口。
    这条用例**在本文件里**就杀掉"只读第一条"，不靠别的文件的间接守护。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])        # 行 0
    put_q(store, 9002, [0.2, 0.3, 0.4, 0.5])        # 行 1
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])        # 行 2；行 0 死
    put_q(store, 9002, [0.6, 0.7, 0.8, 0.9])        # 行 3；行 1 死
    assert store.orphan_tail_bytes() == 0
    store.close()

    raw = dead_bytes(tmp_path)
    assert len(raw) == 40, f"两笔各死一行 ⇒ 40 B，实际 {len(raw)}"
    assert [REC.unpack_from(raw, offset)[0]
            for offset in range(0, len(raw), REC.size)] == [0, 1]

    opened = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert opened._read_vector_dead() == {0, 1}, (
            "每一条死记录都要读出来——只读第一条会让行 1 的旧向量在重开后仍然算活")
        assert opened.vector_live_rows() == {
            EntityKey("question", 9001): 2, EntityKey("question", 9002): 3}, (
            "两行活的：9001 在行 2、9002 在行 3")
        assert opened.verify().structural == (), (
            "漏读一条死行 ⇒ 同一个身份两行活向量，`verify()` 的 I-MODEL 读数必须报出来")
    finally:
        opened.close()
