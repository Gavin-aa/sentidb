# tests/test_relational_engine.py
"""关系模型的自研读写。

**这一条要证明的不是"能读能写"，是"索引真的被用上了"** —— 评审第 ①③ 条
（规划器 290 行只打印、B+ 树在 `src/` 下零调用方）就是"建了没有调用方"。
所以第一条判据就是**删掉索引文件，结果不变但取数动作变多**。

## 那条判据为什么必须是**两句**（G107：计划原文的后半句其实挡不住）

计划原文的第二句是 `assert rows_after > 7`。**一个 `scan_index` 从来不查索引、
永远全表扫的实现照样通过**：它第一次扫也是 20 次取数，`rows_before` 因此是 20，
删掉（根本没用过的）索引文件之后再扫 20 行，`20 > 7` 成立——前后两次结果也确实相同。
所以判据必须**拿两次读数比**：`rows_after > rows_before`，并且有索引时**恰好**只取
命中的那几行（`test_the_index_scan_reads_only_the_rows_in_range`）。
"""
import json

import pytest

from sentidb.identity import EntityKey
from sentidb.index import btree_file
from sentidb.multimodel import (DEFAULT_INDEXES, INDEX_ORDER, MAX_INDEX_KEY,
                                PK_COLUMN, MultiModelStore, _idx_key, _PAGE_HEADER_BYTES,
                                max_key_bytes)


@pytest.fixture
def store(tmp_path):
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    # 20 条回答，voteup 各不相同，好按范围断言
    for i in range(20):
        s.put_row(EntityKey("answer", 1000 + i),
                  {"body_text": f"正文 {i}", "voteup_count": i * 10})
    yield s
    s.close()


def test_get_finds_the_row_by_primary_key(store):
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"


def test_a_secondary_index_answers_a_range(store):
    got = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120)]
    assert sorted(got) == [1005, 1006, 1007, 1008, 1009, 1010, 1011]


def test_deleting_the_index_file_changes_how_much_work_is_done_but_not_the_answer(store, tmp_path):
    """**这是"索引有调用方"的判据**（spec §11 原则 2）。

    删掉索引文件之后：
      - 结果必须**逐条相同**（索引是派生的，不是事实来源）
      - **取数动作必须变多**（说明它原来真的走了索引，而不是一直全表扫）

    两条缺一不可。只断言"结果相同"的话，一个从不建索引的实现照样通过——
    而那正是评审第 ③ 条的现状（B+ 树零调用方）。
    第二句**必须拿两次读数比**（两次都是**同一种操作**的增量），不能拿一个常数当界：
    计划原文的 `rows_after > 7` 对一个"永远全表扫"的实现是**恒真**的（见本文件开头）；
    也不能拿"第二次的增量"和"累计总数"比——那只是**数值巧合**（实测：有索引时
    `row_reads` 到这一刻是 7，于是 `20 > 7` 既像"变多了"又像"比 7 大"，而它与
    "有没有走索引"无关）。
    """
    at = store.row_reads
    before = sorted(k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120))
    reads_indexed = store.row_reads - at
    store.drop_indexes_for_test()            # 只删索引，不动行段
    at = store.row_reads
    after = sorted(k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120))
    reads_full = store.row_reads - at
    assert after == before, "索引是派生的：删了它结果不能变"
    assert reads_full > reads_indexed, (
        f"删了索引之后取了 {reads_full} 行、有索引时取了 {reads_indexed} 行——"
        f"两次一样多，说明它**本来就没走索引**")
    assert reads_full > 7, f"删了索引之后只读了 {reads_full} 行——说明它本来就没走索引"


def test_a_put_updates_every_index_on_that_table(store):
    """插一行，**它身上每一个索引都要被更新**。

    漏更新一个的实现：刚插的数据查得到（主键索引写了），
    但按二级索引查不到——而那看起来像"这条数据没有那个属性"。
    """
    store.put_row(EntityKey("answer", 2000),
                  {"body_text": "新来的", "voteup_count": 75})
    assert store.get_row(EntityKey("answer", 2000))["body_text"] == "新来的"
    hits = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 70, 80)]
    assert 2000 in hits, "主键索引写了但二级索引没写"


def test_reopening_the_store_keeps_everything(store, tmp_path):
    store.fsync()
    path = store.path
    store.close()
    again = MultiModelStore(path)
    assert again.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"
    again.close()


# ---------------------------------------------------------------- 索引真的被用上了

def test_the_index_scan_reads_only_the_rows_in_range(store):
    """有索引时，取数动作**恰好等于命中的行数**（不是"比全表少一点"）。

    这条是上一条判据的**前半句**：没有它，`rows_after > rows_before` 也可能是
    "两边都在全表扫、只是第二次多读了几行"。
    """
    at = store.row_reads
    hits = store.scan_index("answer", "voteup_count", 50, 120)
    assert len(hits) == 7
    assert store.row_reads - at == 7, (
        f"扫出 7 条却取了 {store.row_reads - at} 行——索引没有把范围收窄")


def test_get_row_reads_exactly_one_row_through_the_primary_key_index(store):
    """主键那条索引也得有调用方：按主键取一行只能是一次取数动作。

    没有它的话，"主键索引根本不维护、`get_row` 全表扫"的实现**查得照样对**，
    只是每次取一行读一整张表——而那正是"建了没有调用方"。
    """
    at = store.row_reads
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"
    assert store.row_reads - at == 1


def test_the_two_paths_return_the_same_rows_in_the_same_order(store):
    """两条路的返回**逐条相同，含顺序**（不只是集合相同）。"""
    before = store.scan_index("answer", "voteup_count", 50, 120)
    store.drop_indexes_for_test()
    after = store.scan_index("answer", "voteup_count", 50, 120)
    assert after == before
    assert [k.src_id for k, _ in before] == [1005, 1006, 1007, 1008, 1009, 1010, 1011]


def test_the_index_key_carries_the_entity_id_not_the_column_value(store):
    """取回来的 `EntityKey` 必须是**实体**，行也必须是**那一条**。

    计划原文用 `k[1]`（被扫的那一列的值）反推实体：扫数值列时它静默地把赞同数
    当回答 id 返回（`EntityKey("answer", 50)` 是合法的）。这一条把"键与行对得上"
    也一起钉住：错位的话下面这个整行比较会对不上。
    """
    assert store.scan_index("answer", "voteup_count", 50, 51) == [
        (EntityKey("answer", 1005),
         {"body_text": "正文 5", "voteup_count": 50, "src_id": 1005})]


def test_a_zero_count_is_indexed_too(store):
    """`0` 是值，不是"没有这个属性"（仓库规矩第 2 条：`is not None` 先于真假）。"""
    got = [(k.src_id, row["voteup_count"])
           for k, row in store.scan_index("answer", "voteup_count", 0, 1)]
    assert got == [(1000, 0)]
    # **后插的 0**：这时 voteup 的索引文件已经在了（前 19 条建好的），走的是 `put_row`
    # 那条路，**不会**再被"建索引时补老行"的 `_fill_index` 顺手补上。
    # 少了这一笔，"值为 0 时不进索引"的实现在本用例下**照样绿**（逃逸变异体 M20 实测）。
    store.put_row(EntityKey("answer", 2000), {"body_text": "零赞", "voteup_count": 0})
    got = [(k.src_id, row["voteup_count"])
           for k, row in store.scan_index("answer", "voteup_count", 0, 1)]
    assert got == [(1000, 0), (2000, 0)]


def test_replacing_a_row_does_not_grow_the_index(store):
    """换掉一行之后，索引**条目数不变**——旧项的索引项必须被下掉。

    没下掉的旧条目指向墓碑行：`scan_index` 只会跳过它（结果不变、取数次数也不变），
    但它永远不会被回收——**每换一行，索引就永久长一条**。这条读数
    （`index_entries`）是那件事唯一的可观测形式（逃逸变异体 M07 实测）。
    """
    before = store.index_entries("answer", PK_COLUMN) + store.index_entries("answer", "voteup_count")
    assert before == 40
    store.put_row(EntityKey("answer", 1005), {"body_text": "改过了", "voteup_count": 195})
    after = store.index_entries("answer", PK_COLUMN) + store.index_entries("answer", "voteup_count")
    assert after == before, f"换掉一行之后索引条目从 {before} 变成 {after}——旧项没下掉"
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "改过了"


# ---------------------------------------------------------------- 更新与重建

def test_putting_the_same_key_again_replaces_the_row(store):
    """同一个身份写第二遍是**换掉**，不是再插一条。

    再插一条的后果是静默的：按主键查拿到**旧的那条**（旧行在索引里排在前），
    而旧值那一列的索引项还留着——"改过了"看起来没生效。
    """
    store.put_row(EntityKey("answer", 1005), {"body_text": "改过了", "voteup_count": 195})
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "改过了"
    assert [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 60)] == [], (
        "旧值 50 的索引项还在——更新只写了新行，没下掉旧行的索引项")
    assert [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 195, 196)] == [1005]
    store.drop_indexes_for_test()
    full = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 0, 200)]
    assert full.count(1005) == 1, "全表扫看到两个 1005：旧行没有墓碑（也没下索引）"


def test_a_replaced_row_does_not_come_back_after_reopening(store):
    """**下掉的旧行重开之后不回来**（2026-10-02：`<段名>.del` 接上了）。

    这条用例原来是 `…_can_come_back_after_reopening_until_the_del_file_lands`，钉的是
    "墓碑只在进程内有效（G106 推论 2）"这条**边界**，并写着"`.del` 接上来时这条要
    **主动改红**——它同时是墓碑持久化的验收位" ✓ —— 现在它按设计红了 ✓，改成钉**保证**。

    判据仍然是"**删掉索引文件后的全表扫**"：走索引看不出问题（索引里旧项早删了），
    只有全表扫才会把复活的那一行露出来 ✓。
    """
    store.put_row(EntityKey("answer", 1005), {"body_text": "改过了", "voteup_count": 190})
    store.fsync()
    path = store.path
    store.close()
    again = MultiModelStore(path)
    try:
        assert again.get_row(EntityKey("answer", 1005))["body_text"] == "改过了"
        # ⚠️ `verify()` 要在**删索引之前**看：这条用例下面故意把索引文件删掉去走全表扫，
        # 删完之后 `verify()` 当然会报"缺 index:src_id / index:voteup_count" —— 那是
        # **删索引这件事**的症状，不是墓碑的症状 ✗（我第一版就把它写在删之后了）。
        assert again.verify().ok, "同一身份两行活行会让 verify 报缺口"
        again.drop_indexes_for_test()
        seen = sorted(k.src_id for k, _ in again.scan_index("answer", "voteup_count", 0, 200))
        assert seen.count(1005) == 1, (
            f"重开之后同一个身份出现了 {seen.count(1005)} 行——墓碑没跨重开活下来")
    finally:
        again.close()


def test_an_index_missing_on_disk_is_rebuilt_on_the_next_write(store):
    """索引文件**不在**时，写路径必须先把已有的行补进去，不能现建一棵空树。

    现建空树再放新条目的后果不是报错，是这棵索引**只有新行**——查出来少行。
    """
    store.close()
    (store.path / "idx-answer-voteup_count.btree").unlink()
    again = MultiModelStore(store.path)
    try:
        again.put_row(EntityKey("answer", 2000), {"body_text": "后来的", "voteup_count": 55})
        got = sorted(k.src_id for k, _ in again.scan_index("answer", "voteup_count", 50, 60))
        assert got == [1005, 2000], "索引里只有新写的那一行——老行没被补进去"
    finally:
        again.close()


def test_rebuild_indexes_restores_the_read_count_and_the_same_answers(store):
    """索引是派生的 ⇒ 它必须**能从行段重建出来**（spec §6 的 I-MODEL）。"""
    before = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120)]
    store.drop_indexes_for_test()
    assert [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120)] == before
    entries = store.rebuild_indexes()
    at = store.row_reads
    after = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120)]
    assert after == before
    assert store.row_reads - at == 7, "重建之后没走回索引（还是在全表扫）"
    # 20 条主键项 + 20 条 voteup_count 项；别的声明列这一批数据里没有值
    assert entries == 40, f"重建只写回 {entries} 条索引项"
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"


def test_a_column_without_an_index_still_answers_correctly(store):
    """没建索引的列照样能查——**退回全表扫**，结果一样，取数动作多。

    长文本列刻意不建索引：实测正文最长 38,087 字（≈114KB utf-8），拿它当索引键
    不是"慢"，是**页面溢出**（一页 4096 字节）。
    """
    assert not (store.path / "idx-answer-body_text.btree").is_file(), (
        "正文被建了索引——长文本当索引键会撑爆结点页，见 MAX_INDEX_KEY")
    at = store.row_reads
    got = [(k.src_id, row["body_text"])
           for k, row in store.scan_index("answer", "body_text", "正文 5", "正文 6")]
    assert got == [(1005, "正文 5")]
    assert store.row_reads - at == 20, (
        f"没索引的列应该全表扫：取了 {store.row_reads - at} 行（一共 20 行）")


# ---------------------------------------------------------------- 数据校验

def test_a_kind_without_a_row_projection_is_refused(store):
    """`follow` 只有图的投影（spec §3.2）——它不该被顺手建出一个空关系段。"""
    edge = EntityKey("follow", ("0" * 32, "1" * 32))
    with pytest.raises(ValueError, match="没有关系投影"):
        store.put_row(edge, {})
    with pytest.raises(ValueError, match="没有关系投影"):
        store.scan_index("follow", "src_id", 0, 1)
    with pytest.raises(ValueError, match="没有关系投影"):
        store.rows_in("follow")
    assert not (store.path / "follow.rows").exists(), "拒绝之前就把段文件建出来了"


def test_an_unknown_kind_or_column_is_refused_by_name(store):
    with pytest.raises(ValueError, match="没有这种实体"):
        store.scan_index("nosuchkind", "voteup_count", 0, 1)
    with pytest.raises(ValueError, match="没有 'nosuchcolumn' 这一列"):
        store.scan_index("answer", "nosuchcolumn", 0, 1)


def test_a_value_out_of_the_schema_is_refused(store):
    with pytest.raises(ValueError, match="没有这些列：typo_count"):
        store.put_row(EntityKey("answer", 3000), {"body_text": "x", "typo_count": 1})
    assert store.rows_in("answer") == 20, "校验没有先于写盘：行段落下了半条"


def test_a_negative_bool_or_float_value_is_refused_by_the_index(store):
    """进了索引的值只有两族：文本与非负整数。别的类型**当场报错**。

    负数不做的理由：保序编码要定宽补码，而"静默按字典序排"是计划原文那条错的重演
    （`"-5" > "-10"`）。
    """
    for bad, word in ((-5, "负数"), (True, "True/False"), (1.5, "float")):
        with pytest.raises(ValueError, match=word):
            store.put_row(EntityKey("answer", 3000), {"voteup_count": bad})
    assert store.rows_in("answer") == 20, "校验没有先于写盘：行段落下了半条"
    assert store.get_row(EntityKey("answer", 3000)) is None


def test_a_reversed_range_is_refused_instead_of_silently_returning_nothing(store):
    """端点反了**不报错**、只静默少行——那是 G105 推论 1 记下的那类错，这里挡在门口。"""
    with pytest.raises(ValueError, match="反了"):
        store.scan_index("answer", "voteup_count", 120, 50)


def test_range_endpoints_of_different_types_are_refused(store):
    with pytest.raises(ValueError, match="类型不一样"):
        store.scan_index("answer", "voteup_count", 50, "120")


def test_a_row_carries_its_own_identity(store):
    """行段是事实来源 ⇒ 每一行自带身份；载荷里的 `src_id` 与 key 不一致要当场报错。

    "静默以 key 为准"会把一次调用错误变成一个看不出来的数据错误。
    """
    assert store.get_row(EntityKey("answer", 1005))[PK_COLUMN] == 1005
    for wrong in (1006, "3001"):
        with pytest.raises(ValueError, match="不是同一个身份"):
            store.put_row(EntityKey("answer", 3000), {"src_id": wrong, "voteup_count": 1})
    # 归一之后**一致**的身份是允许的（`"3000"` 与 `3000` 是同一个 id）
    store.put_row(EntityKey("answer", 3000), {"src_id": "3000", "voteup_count": 1})
    assert store.get_row(EntityKey("answer", 3000))["voteup_count"] == 1


# ---------------------------------------------------------------- 索引键与页格式

def test_the_index_key_limit_is_a_contract_not_a_side_effect_of_the_order():
    """`MAX_INDEX_KEY` 现在是**业务契约**，不再等于"order 条塞进一页"反推出来的数。

    T-l2 之前它是 `max_key_bytes(INDEX_ORDER)` 的产物——**页容量派生**。那条耦合的
    后果是"提 order 就必须降键长上限"，而 `order=75` 反推出来是 42 B：真实最长键 66 B
    会被当场拒掉（实测真库 580,385 条里有 482,696 条 = 83.2% 键长 > 42 B）。
    现在页满由**字节**判（`_page_bytes() > PAGE_SIZE` 就分裂），一条键能不能写进来
    只取决于它自己装不装得下一页。

    三层断言：
    ① 页头字节数与推导用的常量一致（页格式没变，`MAX_INDEX_KEY` 的"装得下"证明还有效）；
    ② `MAX_INDEX_KEY` **大于** `max_key_bytes(INDEX_ORDER)`——这条是**反向**的：它钉住
       "不再拿那个式子卡键长"，把 `MAX_INDEX_KEY` 改回 `max_key_bytes(INDEX_ORDER)` 会红；
    ③ 一条 `MAX_INDEX_KEY` 那么长的键，页头+键+值数+值仍在 `PAGE_SIZE` 以内。
    """
    assert _PAGE_HEADER_BYTES == btree_file._PAGE_HEAD.size, (
        f"页头字节数变了（{btree_file._PAGE_HEAD.size}）：索引键上限的推导跟着失效")
    assert MAX_INDEX_KEY > max_key_bytes(INDEX_ORDER), (
        f"MAX_INDEX_KEY={MAX_INDEX_KEY} 又跟着 order 走了（order={INDEX_ORDER} 时那个"
        f"式子只给 {max_key_bytes(INDEX_ORDER)}）——真实库最长键 66 B 会被拒")
    assert _PAGE_HEADER_BYTES + (2 + MAX_INDEX_KEY) + 2 + 8 <= btree_file.PAGE_SIZE
    # schema 自己造出来的最长键必须装得下（数据形状的上界，不是猜的）
    worst = 0
    for kind, columns in DEFAULT_INDEXES.items():
        for column in columns:
            value = "f" * 32 if column == "author_id" else 10 ** 18
            # `user` 的 id 空间是 hex（`CHAR(32)`），数字型 id 会被 identity 当场拒掉
            src = "f" * 32 if kind == "user" else 10 ** 18
            blob = json.dumps(list(_idx_key(value, EntityKey(kind, src))),
                              ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            worst = max(worst, len(blob))
    assert worst <= MAX_INDEX_KEY, f"schema 自己就能造出 {worst} 字节的键，装不下"


def test_an_index_key_as_long_as_the_schema_allows_still_round_trips(tmp_path):
    """用真数据那么长的键（32 位 hex 的作者 + 19 位回答 id）跑 200 行。"""
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    try:
        for i in range(200):
            store.put_row(EntityKey("answer", 10 ** 18 + i),
                          {"author_id": f"{i:032x}", "voteup_count": i})
        lo, hi = f"{100:032x}", f"{200:032x}"
        got = sorted(k.src_id for k, _ in store.scan_index("answer", "author_id", lo, hi))
        assert got == [10 ** 18 + i for i in range(100, 200)]
        store.close()
        again = MultiModelStore(store.path)
        try:
            assert again.get_row(EntityKey("answer", 10 ** 18 + 100))["author_id"] == lo
            assert sorted(k.src_id for k, _ in
                          again.scan_index("answer", "author_id", lo, hi)) == got
        finally:
            again.close()
    finally:
        store.close()


def test_a_key_too_long_for_a_page_is_refused_before_anything_is_written(tmp_path):
    """声明了一个长文本列做索引时：**拒绝**，而不是写到一半撞上"页面溢出"。"""
    store = MultiModelStore(tmp_path / "mm")
    store.create(indexes={"answer": ("body_text",)})
    try:
        with pytest.raises(ValueError, match="索引键"):
            store.put_row(EntityKey("answer", 1),
                          {"body_text": "长" * 3000, "voteup_count": 1})
        assert store.rows_in("answer") == 0, "校验没有先于写盘：行段落下了半条"
        assert store.get_row(EntityKey("answer", 1)) is None
        assert store.scan_index("answer", "body_text", "", "\uffff") == []
    finally:
        store.close()


# ---------------------------------------------------------------- T-l2：填充率与旧文件

def test_the_rebuilt_indexes_reach_the_spec_nine_targets_on_the_rebuild_path(tmp_path):
    """spec-1 §9 的两条：`user.src_id` 单条 **≤60 B**、按 19 棵口径 **≤40 MiB**。

    这里是**重建路径**（`rebuild_indexes()` → `_fill_index` 按 key 有序装载 ⇒ 右倾分裂
    ⇒ 填充率 ~0.95），实测 1,200 个用户时 `idx-user-src_id.btree` **~47 B/条**、
    全库 **~49 B/条**（门槛 72.3 = 40 MiB / 580,385，是真实库的换算口径）。
    ⚠️ 行数取 1,200 而不是更多：`put_row` 每行一次提交，4,000 行要 50 秒，
    而"多页树"这个前提 1,200 行就够了（~24 片叶子）。

    ⚠️ **这条只钉"重建达成"这一半**：增量 `put_row` 是随机插入，同一批数据落在
    ~64.5 B/条（**未达成**，差 7.5%）。两条路径的数都在 D-41 的账上——只报好的那条
    就是把最好的情况当成常态。
    """
    import hashlib

    root = tmp_path / "mm"
    store = MultiModelStore(root, embedding=None)
    store.create()
    for i in range(1200):
        hexid = hashlib.md5(f"u{i}".encode()).hexdigest()
        store.put_row(EntityKey("user", hexid),
                      {"src_id": hexid, "follower_count": i, "answer_count": i})
    store.close()

    store = MultiModelStore(root, embedding=None)
    try:
        entries = store.rebuild_indexes()
    finally:
        store.close()
    assert entries == 3600, "1,200 行 ×（主键 + follower_count + answer_count）"

    main = root / "idx-user-src_id.btree"
    tree = btree_file.BTreeFile(main, order=INDEX_ORDER)
    try:
        stats = tree.stats()
        usage = tree.leaf_usage()
    finally:
        tree.close()
    assert stats["entries"] == 1200
    # **末页不算**：右倾分裂封存的是"非最后一页"，最后一页按"数据到此为止"自然半满——
    # 把它算进平均值，衡量的是"数据量够不够凑满一页"，不是分裂策略。
    sealed = usage[:-1]
    fill = sum(sealed) / (len(sealed) * btree_file.PAGE_SIZE)
    per_entry_main = main.stat().st_size / stats["entries"]
    total = sum(p.stat().st_size for p in root.glob("idx-*.btree"))
    assert fill >= 0.90, (
        f"重建后（末页除外）填充率只有 {fill:.3f}：有序装载没生效"
        f"（全部页平均 {sum(usage) / (len(usage) * btree_file.PAGE_SIZE):.3f}）")
    assert per_entry_main <= 60, (
        f"idx-user-src_id 每条 {per_entry_main:.1f} B（spec §9 要求 ≤60）")
    assert total / entries <= 72.3, (
        f"按 19 棵的口径每条 {total / entries:.1f} B（40 MiB / 580,385 = 72.3）")


def test_an_index_from_the_old_order_is_refused_with_the_next_step_and_untouched(tmp_path):
    """旧 `order=32` 的索引文件：新 store **报错 + 说出 `rebuild_indexes()`**，零字节改动。

    T-l2 把 `INDEX_ORDER` 从 32 提到 255。**页编码一个字节都没变**（所以 `MAGIC` 不升），
    变的是"哪一页装多少条"。于是两个方向都要有判据：

    ① 新 store 打开旧文件 ⇒ `UnsupportedFormat`（`ValueError` 一族）且消息里有
       `rebuild_indexes()`，失败路径**一个字节都不写**（sha256 不变）；
    ② `BTreeFile(path, order=32)` **仍然读得对**——这是"格式没变"的证据，不是巧合。
       它挡的是"顺手把旧格式读成垃圾"的改法：那种改法不会报错，只会查不到。
    """
    import hashlib

    root = tmp_path / "mm"
    store = MultiModelStore(root, embedding=None)
    store.create()
    for i in range(40):
        store.put_row(EntityKey("answer", 4000 + i), {"voteup_count": i})
    store.close()

    path = root / "idx-answer-voteup_count.btree"
    live = btree_file.BTreeFile(path, order=INDEX_ORDER)
    try:
        pairs = live.range(("answer",), None)
    finally:
        live.close()
    assert len(pairs) == 40
    old_path = tmp_path / "old.btree"
    old = btree_file.BTreeFile(old_path, order=32, create=True)
    try:
        for key, value in pairs:
            old.put(key, value)
    finally:
        old.close()
    path.write_bytes(old_path.read_bytes())
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    store = MultiModelStore(root, embedding=None)
    try:
        with pytest.raises(ValueError, match="rebuild_indexes"):
            store.scan_index("answer", "voteup_count", 0, 40)
    finally:
        store.close()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before, (
        "拒绝打开旧 order 的文件时改了字节：失败路径必须一个字节都不写")

    again = btree_file.BTreeFile(path, order=32)
    try:
        assert again.stats()["entries"] == 40, "页编码没变，order=32 应当仍然读得对"
        assert len(again.range(("answer",), None)) == 40
    finally:
        again.close()

    # 下一步就是重建：重建之后新 store 能正常读
    store = MultiModelStore(root, embedding=None)
    try:
        store.rebuild_indexes()
        assert [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 3, 4)] \
            == [4003]
    finally:
        store.close()


# ---------------------------------------------------------------- 建库

def test_create_refuses_to_redefine_an_existing_store(store):
    """静默重写 schema.json = 换掉整张表的列定义，而行段里还是旧列的行。"""
    with pytest.raises(ValueError, match="已经建过"):
        store.create({"answer": ("src_id", "body_text")})
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"


def test_a_directory_without_a_schema_is_not_silently_an_empty_store(tmp_path):
    store = MultiModelStore(tmp_path / "mm")
    try:
        with pytest.raises(FileNotFoundError, match="schema.json"):
            store.get_row(EntityKey("answer", 1005))
        with pytest.raises(FileNotFoundError, match="create"):
            store.scan_index("answer", "voteup_count", 0, 10)
        store.create()
        store.put_row(EntityKey("answer", 1005), {"voteup_count": 50})
        assert store.get_row(EntityKey("answer", 1005))["voteup_count"] == 50
    finally:
        store.close()
