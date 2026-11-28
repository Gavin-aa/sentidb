"""`MultiModelStore.delete_many`（P5 的引擎原语）的用例。

## 这个原语只有三件事要证，但它们都不是"跑通就行"

1. **两个投影一起下掉** ✓ —— 只下掉行 ✗，向量检索照样会把这条返回 ✓
   （检索走向量投影 ✓，它不知道行段那边已经没人了 ✗）⇒ 用户看到"查得到、读不出内容" ✗；
2. **一个提交点** ✓ —— 分两次提交 ⇒ 崩在中间会留下"行没了、向量还在" ✓，
   而那种不一致**在键级别看不出来** ✗（两个投影各自都在 ✓）；
3. **有边的实体要拒绝** ✓ —— 边现在删不掉（`graph_segment.py` 第 32 行自己写着 ✓），
   硬删会留下指向已删实体的边 ✓，而 `verify()` **不查这个** ✗ ⇒ 静默不一致 ✓。

第 3 条最容易被写成"顺手删掉、边留着" ✗ —— 所以它有一条**反向**用例 ✓：
**不许删成功** ✓。
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from sentidb.embedding.hashing import HashingEmbedding  # noqa: E402
from sentidb.identity import EntityKey  # noqa: E402
from sentidb.multimodel import DeleteOp, MultiModelStore  # noqa: E402
import sentidb.multimodel as mm  # noqa: E402
from sentidb.relational.loader import create_multimodel_store  # noqa: E402

DIM = 4


def uid(i: int) -> str:
    return f"{i + 1:032x}"


@pytest.fixture
def store(tmp_path):
    """一个小库：两条回答（各自带行与向量）+ 两个用户 + 一条关注边 ✓。

    ⚠️ 建库走**生产那条路**（`create_multimodel_store` ✓）而不是裸 `create()` ✗：
    后者的默认模式里 `user` 没有 `url_token` ✓ —— 那是本文件里第一版撞的墙 ✓
    （`user 没有这些列：url_token` ✓）。
    """
    s = create_multimodel_store(tmp_path / "mm", embedding=HashingEmbedding(DIM))
    s.put_row(EntityKey("user", uid(0)), {"url_token": "me", "name": "我", "headline": ""})
    s.put_row(EntityKey("user", uid(1)), {"url_token": "other", "name": "他", "headline": ""})
    for answer_id, voteup, seed in ((101, 200, 1.0), (102, 50, 0.5)):
        s.put(EntityKey("answer", answer_id),
              row={"author_id": uid(0), "voteup_count": voteup,
                   "body_text": f"正文 {answer_id}", "question_id": 1,
                   "created_at": answer_id, "comment_count": 0},
              vector=[seed] + [0.0] * (DIM - 1))
    yield s
    s.close()


def live_answers(store) -> set:
    return {key.src_id for key, _row in store.all_rows("answer")}


def test_deleting_an_entity_removes_it_from_the_row_projection(store):
    assert live_answers(store) == {101, 102}
    assert store.delete_many([EntityKey("answer", 101)]) == [1]
    assert live_answers(store) == {102}, "101 应当从行投影里消失 ✓"


def test_deleting_an_entity_removes_it_from_the_vector_projection(store):
    """**这一条是重点** ✓ —— 只下掉行 ✗，向量还在 ⇒ 检索还会返回它 ✗。"""
    before = set(store.vector_live_rows())
    assert EntityKey("answer", 101) in before
    store.delete_many([EntityKey("answer", 101)])
    after = set(store.vector_live_rows())
    assert EntityKey("answer", 101) not in after, "向量投影里也必须没有它 ✓"
    assert EntityKey("answer", 102) in after, "别人不受影响 ✓"


def test_deleting_is_idempotent(store):
    """删第二遍返回 0 且**不写提交点** ✓ —— 提交点是读数（`calls['commits']` 数它 ✓）✓。"""
    assert store.delete_many([EntityKey("answer", 101)]) == [1]
    assert store.delete_many([EntityKey("answer", 101)]) == [0]
    assert store.delete_many([EntityKey("answer", 999)]) == [0], "本来就不在的也是 0 ✓"


def test_a_batch_is_one_commit(store, monkeypatch):
    """一条批 = **一个提交点** ✓ —— 分开提交的话，崩在中间会留下半个删除 ✗。"""
    calls = []
    original = MultiModelStore._write_commit

    def counting(self, committed):
        calls.append(committed)
        return original(self, committed)

    monkeypatch.setattr(MultiModelStore, "_write_commit", counting)
    store.delete_many([DeleteOp(EntityKey("answer", 101)),
                       EntityKey("answer", 102)])
    assert len(calls) == 1, f"两个实体应当只提交一次，实际 {len(calls)} 次 ✗"
    assert live_answers(store) == set()


def test_verify_is_still_happy_after_a_delete(store):
    """删完之后 I-MODEL 不许报缺口 ✓ —— 这正是"删干净了没有"的可观测形式 ✓。"""
    store.delete_many([EntityKey("answer", 101)])
    report = store.verify()
    assert report.ok, f"删完之后 verify 应当仍然 ok：{report}"
    # ⚠️ `gaps` 是**元组** ✓ —— 我第一版写 `== []` 就红了 ✗（`() == []` 是假的 ✓）。
    assert not report.gaps, f"不该有缺口：{report.gaps}"


def test_deleting_an_entity_takes_its_edges_with_it(store):
    """**2026-10-10 改**：有边的实体**现在能删了** ✓ —— 关联边一起带走 ✓。

    这条用例原来叫 `…_that_has_edges_is_refused` ✓，断言的是"**拒绝**" ✗ ——
    因为那时边**删不掉**（`graph_segment.py` 的段级墓碑没接 ✓）。
    现在边有墓碑了 ✓ ⇒ 边界移动了 ✓ ⇒ 用例跟着改成**新行为** ✓
    （不是把它删掉 ✗ —— 它记着的那件事仍然重要：**不许留下悬空边** ✓）。
    """
    store.put_edge("follow", uid(0), uid(1))
    assert store.delete_many([EntityKey("user", uid(0))]) == [1]
    assert {key.src_id for key, _row in store.all_rows("user")} == {uid(1)}, "只剩他 ✓"
    assert store.edge_count("follow") == 0, "边必须跟着走 ✓（留着就是悬空边 ✗）"
    assert store.out_neighbors(uid(0)) == [], "出邻接空了 ✓"
    assert store.in_neighbors(uid(1)) == [], "入邻接也空了 ✓"
    assert store.verify().ok, "删完 verify 仍然要 ok ✓"


def test_an_entity_without_edges_is_not_blocked(store):
    """**没有边的实体不受影响** ✓ —— 回答/文章/想法/评论都没有边 ✓，
    而它们正是级联删除要带走的那一批 ✓ ⇒ 这条原语对它们完全可用 ✓。"""
    assert store.delete_many([EntityKey("answer", 101)]) == [1]
    assert store.delete_many([EntityKey("answer", 102)]) == [1]
    assert live_answers(store) == set()


def test_a_bad_batch_shape_is_refused_before_any_write(store):
    """**校验先于写盘** ✓：批里混了别的东西 ⇒ 一条都不许删 ✓。"""
    with pytest.raises(ValueError) as exc:
        store.delete_many([EntityKey("answer", 101), "不是 key"])
    assert "DeleteOp" in str(exc.value)
    assert live_answers(store) == {101, 102}, "校验失败时不许动数据 ✓"


# ---------------------------------------------------------------- §12-3 复活判据（D-17 / D-20）

def scan_live_rows(store, key):
    """**逐行扫段**数同身份活行。

    ⚠️ 不许用 `_row_ids_of`（它走主键索引；那个窗口里索引正指着旧行 ⇒ 恒等于 1，彻底假绿 —— D-20）。
    """
    segment = store._rows_of(key.kind)
    out = []
    for row_id in range(len(segment)):
        payload = store._row_at(key.kind, row_id)
        if payload and str(payload.get(mm.PK_COLUMN)) == str(key.src_id):
            out.append(row_id)
    return out


def test_overwriting_a_key_at_the_flip_leaves_exactly_one_live_row(tmp_path, monkeypatch):
    """**spec-1 §12-3（复活判据）**：`_pause_after_flip` × 覆盖已存在 key ⇒ 重开后活行 == 1。

    T-b 之前的行为是 **2**（实测：提交已换、`_apply_row_work` 没跑 ⇒ 旧行没有墓碑）；
    若把墓碑写点退回 `_apply_row_work`，重开也是 2。
    v1 用 `_pause_after_commit` 写这条判据**红不了**：它停在墓碑**之后**，重开恒为 1（D-17）。
    """
    class _Stop(Exception):
        pass

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])

    monkeypatch.setattr(mm.time, "sleep", lambda _s: (_ for _ in ()).throw(_Stop))
    with pytest.raises(_Stop):
        store.put(key, row={"src_id": 9001, "title": "v2"}, vector=[0.5, 0.6, 0.7, 0.8],
                  _pause_after_flip=True)
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert len(scan_live_rows(again, key)) == 1, "同身份不许两行活行（退回 v1 会是 2）"
    finally:
        again.close()


def test_a_deleted_row_tombstone_records_the_committing_seq(tmp_path):
    """**`death_seq` = 杀死它的那一次提交的 `seq`**（spec-1 §4.1）：删这一笔就是最后一笔
    ⇒ 记录里的号必须等于删完之后的 `head`。

    没有这条断言时，墓碑里那个 8 字节字段写成 0/任意数都无人发现（读侧今天还不消费它，
    T-f 才拿它做 `AS OF`）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    assert store.delete_many([key]) == [1]
    head = store.head
    store.close()

    raw = (tmp_path / "question.rows.del").read_bytes()
    count = (len(raw) - 4) // 12
    records = [struct.unpack("<IQ", raw[4 + 12 * i:16 + 12 * i]) for i in range(count)]
    assert records, "夹具前提：删完之后 `.del` 里该有一条墓碑"
    assert [row for row, _seq in records] == [0]
    assert {seq for _row, seq in records} == {head}, (
        f"墓碑的 death_seq 必须等于这一笔的 head {head}，实际 {[s for _r, s in records]}")


def test_a_replaced_row_tombstone_records_that_writes_committing_seq(tmp_path):
    """`_write_row_only`（`put_row` 的写路径）也必须把这一笔的 `seq` 写进墓碑。

    `test_a_deleted_row_tombstone_records_the_committing_seq` 守的是 `delete_many` 那条
    路（那里显式传 `self._pending_seq`）。`put_row` 的"同一个身份写第二遍是换掉"走
    `_write_row_only`，**也写墓碑**——没有这条用例，把那里的 `self._pending_seq` 换成
    缺省 `0` 无人发现（`put` 那条由 `put` 的用例覆盖，`put_row` 不会）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put_row(key, {"src_id": 9001, "title": "v1"})
    store.put_row(key, {"src_id": 9001, "title": "v2"})
    head = store.head
    store.close()

    raw = (tmp_path / "question.rows.del").read_bytes()
    count = (len(raw) - 4) // 12
    records = [struct.unpack("<IQ", raw[4 + 12 * i:16 + 12 * i]) for i in range(count)]
    assert records, "夹具前提：第二次 put_row 换掉了第一行，该留下一条墓碑"
    assert [row for row, _seq in records] == [0]
    assert {seq for _row, seq in records} == {head}, (
        f"put_row 的墓碑 death_seq 必须等于这一笔的 head {head}，"
        f"实际 {[s for _r, s in records]}")
