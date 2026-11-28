# tests/test_vector_ids.py
"""`vectors.ids` 的记录契约：`born_seq` 是**必有**键；不兼容的库必须被拒绝。

判据来源：
* spec-1 §4.2 —— 每行 `{kind, src_id, n?, born_seq, vector_text_sha256?, truncated?}`；
  `born_seq` **必有**，另两个可选键由 spec-5 写；
* spec-1 §4.2 判据 2 —— `born_seq <= head`，且**非降**；
* spec-1 §4.2 判据 4 —— **一段字节里不许出现两个版本的键名**；
* spec-1 §3.4 + D-10 —— 旧库拒绝静默打开，报错时给出**重建命令**。

**这一组用例的价值在"老库"那三条**：新库上写 `born_seq` 是最容易的一半；
难的是"读到没有 `born_seq` 的行时**不许猜**"——猜成 0 会让 `AS OF 0 == 默认读` 假绿。

"老库"有两种形状，**拒绝它的那一处不是同一处**：

* **没有 `commit.json`** ⇒ `MultiModelStore._load_commit()` 拒绝
  （`UnsupportedFormat`；判据只能到"没有提交点 ⇒ 无法判断版本"，见那条用例的 docstring）；
* **有 `commit.json`（`format_version: 1`）、但 `vectors.ids` 某行没有 `born_seq`** ⇒
  `MultiModelStore._check_vector_ids()` 拒绝（同样 `UnsupportedFormat` + 同一段重建命令）。
  真实库 `build/mm_real_v3/mm` 是**这一种**（82,719 行 ids、首行没有 `born_seq`），
  所以重建命令必须挂在这一条上——只给"没有提交点"那条等于真实路径上没有命令。
"""
import json

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import VECTOR_IDS, MultiModelStore, UnsupportedFormat


def rows_of(root):
    """盘上 `vectors.ids` 的每一行（原文）。"""
    text = (root / VECTOR_IDS).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line]


def put_one(store, src_id=9001):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": "t"}, vector=[0.1, 0.2, 0.3, 0.4])


def break_commit_point(root, **changes):
    """把 `commit.json` 里指定的键改成坏值（其余键不动）。"""
    path = root / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.update(changes)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def test_a_new_vector_row_carries_born_seq(tmp_path):
    """**核心判据**：新写的一行向量带 `born_seq`，且等于写它的那一次提交的 `seq`。"""
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
        head = store.head
    finally:
        store.close()

    rows = rows_of(tmp_path)
    assert len(rows) == 1
    assert {"kind", "src_id", "born_seq"} <= set(rows[0])
    assert rows[0]["born_seq"] == head == 1     # 第一笔提交 ⇒ seq = 1（spec-1 §2.2 D-2）


def test_born_seq_is_non_decreasing_and_within_head(tmp_path):
    """spec-1 §4.2 判据 2：**非降** + `born_seq <= head`。

    拆成两次断言不够：`assert seqs == sorted(seqs)` 对"**每笔都写同一个号**"
    （`[1, 1, 1]`）是**绿的**，而那正是要抓的错实现之一——所以逐个钉死
    `[1, 2, 3]`（每次 `put` 一笔提交，号必须逐次 +1）。另一处露馅是
    "从 0 起算"（`seq = 0` 只留给迁移基线）。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        for src in (9001, 9002, 9003):
            put_one(store, src)
        head = store.head
    finally:
        store.close()

    seqs = [row["born_seq"] for row in rows_of(tmp_path)]
    assert seqs == [1, 2, 3], f"每次 put 一笔提交 ⇒ born_seq 必须逐次 +1，实际 {seqs}"
    assert all(seq <= head for seq in seqs), f"born_seq 越界：{seqs} vs head={head}"


def test_next_seq_and_head_survive_reopen(tmp_path):
    """两个 `seq` 读数必须**随指针翻**，否则重开之后号会重发（同一 `seq` 写两批行）。

    ⚠️ 本文件里只有这条**断言**提交点里的那两个键；其余用例只在注入坏状态时改盘上的
    字节（`retarget` / `break_commit_point` / `unlink`），不靠读它的形状做判断。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
    finally:
        store.close()

    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert payload["next_seq"] == 2, f"提交点里该记下一个号，实际 {payload.get('next_seq')!r}"
    assert payload["head"] == 1

    again = MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.next_seq == 2 and again.head == 1
        put_one(again, 9002)
        assert again.head == 2
    finally:
        again.close()
    assert [row["born_seq"] for row in rows_of(tmp_path)] == [1, 2]


def test_an_empty_directory_can_still_be_created(tmp_path):
    """**拒绝旧库的闸门不许把建库堵死**：空目录必须照旧可构造、可 `create()`。

    `MultiModelStore.__init__` **无条件**调 `MultiModelStore._load_commit()`，而
    `MultiModelStore.create()` 是**实例方法** ⇒ 如果"没有 `commit.json` 就拒绝"是
    无条件的，**没有任何人能建出第一个库**。所以分界是"**空目录 vs 有库痕迹却没有
    提交点**"。
    """
    store = MultiModelStore(tmp_path, embedding=None)     # 不许抛
    try:
        store.create()
        put_one(store)
    finally:
        store.close()
    assert (tmp_path / "commit.json").is_file()


def test_a_library_with_traces_but_no_commit_point_is_refused(tmp_path):
    """**有 `schema.json`（库痕迹）、没有 `commit.json`** ⇒ `UnsupportedFormat` + 重建命令。

    没有提交点只能说明"**无法判断它是什么版本**"（校验读不出盘上那些字节是哪一版写的）：
    它可能是迁移基线之前的真 v0，也可能是 `create()` 崩在"写 schema.json"与"落提交点"
    之间的半成品。所以报错里两条出路都要有，而且命令的占位符必须是**新的空目录**——
    `--keep` 指向已存在的目录会把整棵删掉。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
    finally:
        store.close()
    (tmp_path / "commit.json").unlink()

    with pytest.raises(UnsupportedFormat) as caught:
        MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text, text
    assert "无法判断它是什么版本" in text, text
    assert "半成品" in text and "真 v0" in text, text
    assert "重建" in text, text
    assert "<新的空目录>" in text, text
    assert "<库目录>" not in text, text


def test_an_ids_line_without_born_seq_is_refused_not_defaulted(tmp_path):
    """**半新半旧**：提交点是新的，但某一行 ids 没有 `born_seq` ⇒ 拒绝，**不许当 0**。

    这条断的是**真实老库的形状**：`build/mm_real_v3/mm` 有 `format_version: 1` 的提交点、
    82,719 行 ids、**首行没有 `born_seq`** ⇒ 它走的是 `MultiModelStore._check_vector_ids()`，
    **不是**"没有提交点"那条。所以重建命令必须挂在这一条上（D-10 / spec-1 §3.4）：
    只挂在那条遇不到的路径上，等于真实路径上没有命令。

    防的错法是"为了兼容老库把缺的键读成 0"——那会让所有老向量都成了"版本化之前就
    有的"，于是 `AS OF 0 == 默认读` 恒真。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
    finally:
        store.close()

    path = tmp_path / VECTOR_IDS
    line = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    line.pop("born_seq")
    blob = (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(blob)
    # ⚠️ **必须同步提交点里的长度**，否则 `MultiModelStore._recover()` 会把它截成半条
    # JSON，红在"不是合法 JSON"而不是"缺 born_seq"（红错地方 = 判据无效）。
    retarget(tmp_path, VECTOR_IDS, len(blob))

    with pytest.raises(UnsupportedFormat) as caught:
        MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "born_seq" in text, text
    assert "UNSUPPORTED_FORMAT" in text, text
    assert "<新的空目录>" in text, text       # ← M2 的判据：命令在**真实**路径上
    assert "<库目录>" not in text, text


@pytest.mark.parametrize("line", [{}, {"kind": "question"}])
def test_an_ids_line_missing_kind_or_src_id_is_a_plain_value_error(tmp_path, line):
    """缺 `kind` / `src_id` ⇒ **普通 `ValueError`**，不许诊成"迁移基线之前的老库"。

    这两行**不是**基线前的形状：基线前的身份行是 `{kind, src_id}` **只缺** `born_seq`。
    把 `{}` / `{"kind": "question"}` 也当老库，等于把一个"记录本身坏了"的人推去重建
    整库——那是误诊，而照做的命令会删掉他的目录。所以判据多一条：**报错里不许出现
    重建命令的占位符**。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
    finally:
        store.close()

    path = tmp_path / VECTOR_IDS
    blob = (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(blob)
    retarget(tmp_path, VECTOR_IDS, len(blob))

    with pytest.raises(ValueError) as caught:
        MultiModelStore(tmp_path, embedding=None)
    assert not isinstance(caught.value, UnsupportedFormat), (
        f"缺 kind/src_id 是记录本身坏了，不是不支持的版本：{caught.value}")
    assert "新的空目录" not in str(caught.value), (
        "这条不该给重建提示（给了就会把一个坏记录的人推去删库重建）")


def test_mixing_two_key_sets_in_one_segment_is_refused(tmp_path):
    """spec-1 §4.2 判据 4：**一段字节里不许出现两个版本的键名**。

    混着写会让"读侧按 `n is None` 判 1:1"静默走错分支。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store, 9001)
        put_one(store, 9002)
    finally:
        store.close()

    path = tmp_path / VECTOR_IDS
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
    rows[1]["n"] = 0                      # 只给第二行加 `n`
    blob = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    path.write_bytes(blob)
    retarget(tmp_path, VECTOR_IDS, len(blob))

    with pytest.raises(ValueError) as caught:
        MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    # 判据是"**差的那个键**被点名"：`"n" in text` 恒真（`born_seq` / `kind` / `src_id`
    # 都含 n），零判别力。
    assert "差的是 n" in text, text


def test_append_vector_outside_a_transaction_is_refused(tmp_path):
    """没有在飞的事务时写向量行 ⇒ `RuntimeError`（**不是**写出一个 `born_seq: null`）。

    `born_seq` 是**必有**键（spec-1 §4.2），而号只由 `MultiModelStore._begin()` 分配。
    写 `null` 的后果不是当场报错，是**这个库下次打开时被拒绝**——错误发生在离现场
    很远的地方。所以写路径自己当场拦住（这是写路径的 bug，不是调用方的输入问题）。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        with pytest.raises(RuntimeError, match="没有在飞的事务"):
            store._append_vector(EntityKey("question", 9001), [0.1, 0.2, 0.3, 0.4])
        assert store.vector_rows == 0, "报错之前不该落下任何字节"
    finally:
        store.close()


def test_a_commit_point_with_next_seq_below_one_is_refused(tmp_path):
    """`next_seq < 1` ⇒ `ValueError`：`seq = 0` 只留给迁移基线（spec-1 §2.2 的 D-2）。

    按默认值补成 1 会把已提交的号发回 1，静默撞号。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
    finally:
        store.close()
    break_commit_point(tmp_path, next_seq=0)
    with pytest.raises(ValueError, match="next_seq 至少为 1"):
        MultiModelStore(tmp_path, embedding=None)


def test_a_commit_point_with_head_not_below_next_seq_is_refused(tmp_path):
    """`head >= next_seq` ⇒ `ValueError`：`head` 是**已提交的**最大号，它不可能还没发出去。

    这一条是"两个读数各自被改坏"里的另一半：只查 `next_seq >= 1` 的话，
    `{"next_seq": 1, "head": 99}` 会读成一个"提交了 99 次、下一个号是 1"的库。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
    finally:
        store.close()
    break_commit_point(tmp_path, head=1)          # next_seq 仍是 1 ⇒ head >= next_seq
    with pytest.raises(ValueError, match="必须小于 next_seq"):
        MultiModelStore(tmp_path, embedding=None)


def test_a_commit_point_with_an_unknown_format_version_is_an_unsupported_format(tmp_path):
    """不认识的 `format_version` ⇒ `UnsupportedFormat` + 重建提示（Z9 / C4）。

    改之前这里抛的是普通 `ValueError`，于是"**版本不认识**"（只能重建）与"**一条记录
    坏了**"（改那一行就行）被混成同一类，调用方拿到的处置办法差着整库。消息里保留
    `格式版本不认识`（既有用例的判据）与 `UNSUPPORTED_FORMAT`；`UnsupportedFormat`
    继承 `ValueError`，所以既有 `pytest.raises(ValueError)` 的用例照样绿。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
    finally:
        store.close()
    break_commit_point(tmp_path, format_version=3)

    with pytest.raises(UnsupportedFormat) as caught:
        MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "格式版本不认识" in text, text
    assert "UNSUPPORTED_FORMAT" in text, text
    assert "<新的空目录>" in text, text
    assert "<库目录>" not in text, text


def retarget(root, name, size):
    """把 `commit.json` 里 `name` 的长度改成 `size`（照 `tests/test_unified_commit.py` 的 `_retarget` 写法）。

    为什么必须有它：`MultiModelStore._recover()` 按**提交点里的长度**截断，只改盘上
    文件不同步长度 ⇒ 新写的字节会被截掉，用例红在一个无关原因上。
    """
    path = root / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["lengths"][name] = size
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
