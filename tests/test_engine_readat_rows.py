"""D-90：`_ReadAtView.all_rows(kind)` —— 「按版本整表读」这个操作本身。

判据的方向是**同源对拍**（不是另写一份期望值）：

1. **没有后续提交**时，`read_at(head).all_rows(kind)` 与 `store.all_rows(kind)`
   **逐行逐列相等**（含顺序、含跳墓碑），并且与"逐行 `read_at(head).get_row(key)`"
   相等；
2. **有后续提交**时，`read_at(seq).all_rows(kind)` 与"逐行 `read_at(seq).get_row(key)`
   按 `all_keys()` 过滤活行"相等：`seq` 之后出生的行不出现，`seq` 之后死掉的行
   **仍然出现**（`AS OF` 不是时间旅行，而是"按现在的字节 + 版本账过滤"）；
3. 零行 kind / 从没写过的 kind ⇒ `[]`，**盘上不多出一个 0 字节段文件**；
4. 形状门与其他三个口**同一份实现**：提交点说有的行读不到 ⇒ `Corrupt`。

## 红的样子（逐条）

* 把 `all_rows` 实现成"`all_keys()` 循环 + `get_row()`"⇒ 判据 1/2 **仍然绿**
  （它确实逐列相等——这正是"同源"的意思），但它是 O(N²)：真库 1756 行实测
  **12,518 ms** vs 一趟扫 **74 ms**（175×）。所以本文件另有一条**规模判据**
  `test_it_does_not_do_one_reverse_scan_per_row`：spy 住 `RowSegment.read_raw`，
  要求"读一行的次数 = 该类行数 × 常数（≤ 2）"，而逐行 `get_row` 的读次数是 O(N²)。
* 漏墓碑过滤（用 `read_raw` 却不乘 `_visible_at`）⇒ 判据 1 红（`all_rows` 多出死行）。
* 顺序写成 `src_id` 序（抄 `all_keys()` 的排序）⇒ 判据 1 红（与 `store.all_rows`
  逐行比对是**含顺序**的）。
* `all_rows` 顺手调 `_rows_of()`（`create=True`）⇒ 判据 3 红（零行 kind 多出段文件）。
* 少写形状门 ⇒ 判据 4 红（`IndexError` / 少返回，而不是 `Corrupt`）。
"""
from __future__ import annotations

import json

import pytest

import sentidb.multimodel as mm
from sentidb.identity import EntityKey
from sentidb.storage.segment_kind import Corrupt


def _put_q(store, src_id, title):
    """写一条 question 的**行投影**（`put_row`：一次调用 = 一次提交）。

    不用 `put`：它是"一个实体及其**全部**投影"的入口，`question` 欠向量投影，少了
    向量会当场拒收（那是 I-MODEL 的口径，与本文件无关）。
    """
    store.put_row(EntityKey("question", src_id),
                  {"src_id": src_id, "title": title})


# ================================================================ 判据 1：同源对拍

def test_at_head_it_is_row_for_row_the_same_as_all_rows(tmp_path):
    """**同源对拍（核心判据）**：`read_at(head).all_rows(k)` ≡ `store.all_rows(k)`。

    含墓碑（9001 写过两遍 ⇒ 旧行已死）⇒ 顺带钉住"跳过墓碑行"。

    红的样子：漏墓碑过滤 ⇒ 9001 出现两次；顺序抄成 `all_keys()` 的 `src_id` 排序 ⇒
    `store.all_rows` 是**行号序**（先写的先出现），两份列表直接不等。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        _put_q(store, 9001, "v1")
        _put_q(store, 9002, "b")
        _put_q(store, 9001, "v2")            # 换掉：旧行 0 的墓碑生效
        _put_q(store, 9003, "c")
        direct = store.all_rows("question")
        view = store.read_at(store.head)
        at = view.all_rows("question")
        assert at == direct, (
            "`read_at(head).all_rows` 必须与 `store.all_rows` 逐行逐列相等（含顺序、"
            f"含跳墓碑）：store 给 {[k.src_id for k, _ in direct]}，"
            f"视图给 {[k.src_id for k, _ in at]}")
        # 逐行 `get_row` 也必须是同一批（行号 0 是死行 ⇒ 不在两份里；顺序是**行号序**，
        # 所以最后写的 9001 v2 排在 9002 之后、9003 之前）
        assert [key.src_id for key, _row in direct] == [9002, 9001, 9003]
        assert [row["title"] for _key, row in direct] == ["b", "v2", "c"]
    finally:
        store.close()


def test_every_kind_agrees_including_the_empty_one(tmp_path):
    """全部 kind 全覆盖：`question` 有行、其余一行没有 ⇒ 两边都给 `[]`。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        _put_q(store, 9001, "a")
        _put_q(store, 9002, "b")
        view = store.read_at(store.head)
        for kind in store.kinds():
            assert view.all_rows(kind) == store.all_rows(kind), (
                f"{kind}：视图与 store 的全表读不一致")
    finally:
        store.close()


# ================================================================ 判据 2：seq < head

def test_before_a_later_commit_it_answers_the_old_commit_point(tmp_path):
    """`AS OF seq`（跨后续提交）：**看不见 seq 之后出生的行、看得见 seq 之后死掉的行**。

    场景：提交 1 写 9001、提交 2 写 9002 ⇒ 视图 `read_at(2)`；之后提交 3 写 9003、
    提交 4 覆盖 9001、提交 5 删掉 9002。最后在**旧视图**上读：
    9003 不许出现（出生在 3），9002 必须出现（死在 5），9001 必须是 `v1`。

    红的样子：拿当前 `store.all_rows` 充数 ⇒ 9003 出现、9002 消失；把
    `dead > seq` 写成 `dead >= seq` ⇒ 9002 提前消失（`seq 5` 那一版删的，`AS OF 5`
    就看不见它——这正是 `_visible_at` 的口径）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        _put_q(store, 9001, "v1")            # seq 1
        _put_q(store, 9002, "b")             # seq 2
        old = store.read_at(2)
        _put_q(store, 9003, "late")          # seq 3：出生在 3
        _put_q(store, 9001, "v2")            # seq 4：覆盖
        assert store.delete_many([EntityKey("question", 9002)]) == [1]   # seq 5：死

        rows = old.all_rows("question")
        assert [key.src_id for key, _row in rows] == [9001, 9002], (
            f"`AS OF 2` 只该有 9001 / 9002（9003 出生在 3、9002 死在 5），实际 "
            f"{[key.src_id for key, _row in rows]}")
        assert [row["title"] for _key, row in rows] == ["v1", "b"], (
            "`AS OF 2` 上 9001 必须是提交 1 的那一版；9002 死在提交 5 ⇒ 在 2 上还活着")

        # **同源对拍**：与逐行 `get_row`（按 `all_keys()` 过滤）逐条相等
        walked = [(key, old.get_row(key)) for key in old.all_keys()
                  if key.kind == "question"]
        assert [(key, row) for key, row in walked if row is not None] == rows, (
            "`all_rows` 与逐行 `get_row` 必须是同一批同一内容")
    finally:
        store.close()


def test_as_of_zero_is_empty_and_does_not_touch_the_disk(tmp_path):
    """`AS OF 0` 是回填快照（新库上为空）；且**不建段文件**（`create=False` 口径）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        _put_q(store, 9001, "a")
        view = store.read_at(0)
        assert view.all_rows("question") == []
        assert view.all_rows("pin") == []
        assert not (tmp_path / "pin.rows").exists(), (
            "零行 kind 的整表读不许顺手建一个 0 字节段文件")
    finally:
        store.close()


# ================================================================ 判据 3：零行 kind

def test_a_kind_with_no_segment_is_empty_and_creates_no_file(tmp_path):
    """真正的"从没写过"的 kind（`head=0` 上所有 kind）⇒ `[]`，盘上一个字节都不多。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    before = sorted(p.name for p in tmp_path.iterdir())
    try:
        view = store.read_at(store.head)          # head = 0
        for kind in store.kinds():
            assert view.all_rows(kind) == []
        after = sorted(p.name for p in tmp_path.iterdir())
        assert after == before, f"整表读改盘了：{set(after) - set(before)}"
    finally:
        store.close()


def test_an_unknown_kind_is_rejected_like_the_store_does(tmp_path):
    """不认识的 kind ⇒ `ValueError`（与 `store.all_rows` 同一句口径），不是空集。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        view = store.read_at(store.head)
        with pytest.raises(ValueError):
            view.all_rows("nosuchkind")
        with pytest.raises(ValueError):
            store.all_rows("nosuchkind")
    finally:
        store.close()


# ================================================================ 判据 4：形状门

def test_it_shares_the_shape_gate_with_the_other_read_ports(tmp_path):
    """提交点说 4 行、盘上只有 1 行 ⇒ `Corrupt`（与其他三个口同一份门）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    _put_q(store, 9001, "a")
    store.close()

    manifest = tmp_path / mm.COMMIT_MANIFEST
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["committed_rows"]["question"] = 4      # 行段只有 1 行
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        with pytest.raises(Corrupt, match="committed_rows"):
            again.read_at(again.head).all_rows("question")
    finally:
        again.close()


# ================================================================ 规模判据（防"第二份实现"）

def test_it_does_not_do_one_reverse_scan_per_row(tmp_path, monkeypatch):
    """**规模判据**：整表读一行的次数必须是 O(该 kind 行数)，不是 O(N²)。

    逐行 `get_row` 的实现是"从新往旧扫到命中"：第 i 行要读 N−i 次 ⇒ 总读次数
    ≈ N²/2。真库 1756 行实测 **12,518 ms**（同一批 `all_rows` 74 ms）。

    这里 spy 住 `RowSegment.read_raw`：300 行时一趟扫 ≤ 600 次；逐行 `get_row`
    的实现会给 ≈ 45,150 次（两者差两个数量级，判据不靠计时）。

    红的样子：把 `all_rows` 换成 `[ (EntityKey(...), self.get_row(k)) for k in ... ]`
    ⇒ 本用例当场红（读次数差 75 倍），且它是**语义实现退化**而不是崩。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    n = 300
    try:
        for i in range(n):
            _put_q(store, 10_000 + i, f"t{i}")
        view = store.read_at(store.head)

        calls = {"n": 0}
        original = mm.RowSegment.read_raw

        def _counting(self, row_id):
            calls["n"] += 1
            return original(self, row_id)

        monkeypatch.setattr(mm.RowSegment, "read_raw", _counting)
        rows = view.all_rows("question")
        monkeypatch.setattr(mm.RowSegment, "read_raw", original)

        assert len(rows) == n
        assert calls["n"] <= 2 * n, (
            f"整表读 {n} 行读了 {calls['n']} 次行字节（上限 {2 * n}）——这是 O(N²) "
            f"的反向线性扫，不是一趟扫")
    finally:
        store.close()
