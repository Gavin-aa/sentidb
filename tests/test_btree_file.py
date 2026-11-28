"""持久化 B+ 树。

算法照搬 `btree.py`（已被 fuzz 过），**本模块只加一件事：结点住在页里**。
所以这里每一条用例都要盯**落盘特有**的错法——那些在内存版里根本不会发生。

**一条最容易写错、而且功能测试抓不到的**：分裂之后只写回叶子、忘了写回父结点。
只读当前进程的话一切正常（页缓存里那棵树是好的），**重开就断**。所以凡是要抓这类错的
用例，都必须在用例里**真的重开一次**。

计划原文（Task 3 Step 1）给的用例有两处不够，已就地改正并记在
`docs/superpowers/plans/2026-09-29-sentidb-multimodel-line5.md` 的 G105 条里，
两处都写在对应那条用例的 docstring 里：

1. `test_a_split_writes_the_parent_back` 原文只插 6 个键，而那是**根**叶子的分裂
   ——新根由 `put()` 自己显式写出，那句"写回父结点"根本没被执行到，**杀不掉那个变异体**；
2. 原文没有一条用例盯 `_rebalance` 的**叶子键数下界**，而"删除不做再平衡"这个变异体
   功能上完全正确，只能靠占用率来测（线 4 的 G7 就是在这里栽过的）。
"""
import hashlib
import json
import os
import random
import struct
import subprocess
import sys

import pytest

from sentidb.index import btree_file as fmt
from sentidb.index.btree_file import BTreeFile, PAGE_SIZE


def test_put_get_roundtrip(tmp_path):
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    t.put(("answer", "3"), 33)
    t.put(("answer", "1"), 11)
    assert t.get(("answer", "3")) == [33]
    assert t.get(("answer", "2")) == []
    assert t.get(("answer", "1")) == [11]
    t.close()


def test_an_empty_tree_answers_empty_and_starts_at_page_zero(tmp_path):
    """空树这一条路（`root_page_id == 0`）**每一条读入口都要走一遍**。

    页号从 1 开始、0 表示"没有"，所以空树是"根页号 = 0"，而不是"根页号指向一个空页"。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    assert t.root_page_id == 0
    assert t.get(("answer", "1")) == []
    assert t.range(("answer", "0"), ("answer", "9")) == []
    assert t.delete(("answer", "1"), 1) is False
    assert t.leaf_key_counts() == []
    assert t.stats() == {"order": 4, "height": 0, "nodes": 0, "entries": 0,
                         "leaves": 0, "leaf_keys_min": 0, "leaf_keys_max": 0,
                         "npages": 0}
    t.close()
    again = BTreeFile(p, order=4)                 # 空树也要能重开
    assert again.root_page_id == 0 and again.get(("answer", "1")) == []
    again.close()


def test_everything_survives_close_and_reopen(tmp_path):
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for i in range(200):
        t.put(("answer", str(i)), i * 7)
    t.fsync()
    before = t.range(("answer", "10"), ("answer", "20"))
    t.close()

    again = BTreeFile(p, order=4)
    assert again.range(("answer", "10"), ("answer", "20")) == before
    for i in range(200):
        assert again.get(("answer", str(i))) == [i * 7], f"键 {i} 重开后丢了"
    assert before, "范围查询本身是空的：这条用例就没在测东西"
    again.close()


def test_a_split_writes_the_parent_back(tmp_path):
    """**分裂后父结点必须落盘。**

    只写叶子的实现：本进程内 `get` 全对（页缓存里那棵树是好的），
    **重开就查不到**——而"重开"这件事必须在用例里真的做一次。

    **计划原文这里插 6 个键，不够**：order=4 时 6 个键确实触发了叶子分裂，
    但那是**根**叶子的分裂，新根是 `put()` 自己显式写出去的，`_put()` 里那句
    "把父结点写回"根本没被执行到——变异体照样绿。要让它被执行，得让**非根**叶子分裂，
    也就是树高 ≥ 3。所以这里插 60 个键，并**先断言树真的长到了 3 层**：
    这条断言是夹具的牙齿，它证明这个场景真的搭出来了（不然用例可能在空转）。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(60):
        t.put(("answer", str(k)), k)
    assert t.stats()["height"] >= 3, (
        f"夹具没搭出来：树高只有 {t.stats()['height']}，没有非根叶子分裂过，"
        f"这条用例就杀不掉'忘写父结点'")
    t.fsync()
    t.close()
    again = BTreeFile(p, order=4)
    for k in range(60):
        assert again.get(("answer", str(k))) == [k], f"分裂后键 {k} 没写回父结点"
    again.close()


def test_a_root_split_changes_the_root_page_id_in_the_header(tmp_path):
    """根分裂后**文件头里的根结点编号真的变了**——否则重开会从旧根开始走。"""
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    t.put(("answer", "0"), 0)
    root_before = t.root_page_id
    for k in range(1, 60):
        t.put(("answer", str(k)), k)
    assert t.root_page_id != root_before, "根分裂了但根编号没变"
    t.fsync()
    t.close()
    again = BTreeFile(p, order=4)
    assert again.root_page_id == t.root_page_id
    again.close()


def test_the_header_is_written_the_moment_the_root_splits(tmp_path):
    """根分裂那一下**必须当场**把新根页号写进文件头。

    为什么不能只靠上面那一条：`_alloc()` 每次分配页都会写一次文件头，而它用的
    `root_page_id` 是内存里那个**已经更新过**的值——所以只要根分裂之后还有任何一次
    页分配，那个漏掉的文件头就会**被顺手补上**，变异体于是活下来（实测 B02 逃过一次）。

    夹具：插到**恰好**发生根分裂为止（order=4 时第 5 个键），之后不再插入、不再分配页，
    立刻 fsync + close。变异体下重开时文件头里的根还是**旧的那个叶子**，右半边整片查不到。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(5):                     # order=4：第 5 个键撑爆根叶子 ⇒ 根分裂
        t.put(("answer", str(k)), k)
    assert t.stats()["height"] == 2, "夹具没搭出来：这一次插入没有让根分裂"
    root_after_split = t.root_page_id
    t.fsync()
    t.close()
    again = BTreeFile(p, order=4)
    assert again.root_page_id == root_after_split, "根分裂那一下没把根页号写进文件头"
    for k in range(5):
        assert again.get(("answer", str(k))) == [k]
    again.close()


def test_a_truncated_page_file_is_refused_not_half_read(tmp_path):
    """写了一半的页文件 ⇒ 打开时**报中文错**，不是读到半棵树。

    截断到"文件头 + 若干页 + 半页"：任何诚实的实现都应当发现最后那一页不完整。
    这里能查出来靠的是**文件头里的页数必须与文件长度自洽**。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(50):
        t.put(("answer", str(k)), k)
    t.fsync()
    t.close()
    raw = p.read_bytes()
    p.write_bytes(raw[: len(raw) - PAGE_SIZE // 2])
    with pytest.raises(ValueError, match="页"):
        BTreeFile(p, order=4)


def test_a_file_shorter_than_the_header_is_never_silently_rebuilt(tmp_path):
    """截到连文件头都不够 ⇒ 报错，**不是**"当作新文件建一棵空树"。

    计划原文的 `__init__` 判据是 `create or not exists`，而 `exists` 写的是
    "文件存在且长度 ≥ 文件头"——于是一个被截到 16 字节的索引文件走了"新建"那条路：
    **不报错，还把剩下的字节抹掉**。那正是这一条要挡的"半棵树"。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    t.put(("answer", "1"), 1)
    t.close()
    raw = p.read_bytes()[:16]
    p.write_bytes(raw)
    with pytest.raises(ValueError, match="文件头"):
        BTreeFile(p, order=4)
    assert p.read_bytes() == raw, "报错归报错，不许把原文件改掉"


def test_a_missing_file_is_not_silently_created(tmp_path):
    """打开一个**不存在**的索引文件要报错：静默建一棵空树会让"拼错的路径"
    表现成"索引里就是没有这条数据"。建库要显式 `create=True`。"""
    with pytest.raises(FileNotFoundError, match="不存在"):
        BTreeFile(tmp_path / "nope.btree", order=4)


def test_a_file_that_is_not_a_tree_is_refused(tmp_path):
    p = tmp_path / "x.btree"
    p.write_bytes(b"not-a-btree" + b"\x00" * 64)
    with pytest.raises(ValueError, match="魔数"):
        BTreeFile(p, order=4)


def test_opening_with_another_order_is_refused(tmp_path):
    """B+ 树的形状依赖 order：换一个 order 打开必须当场拒绝，不许"照旧读"。"""
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    t.put(("answer", "1"), 1)
    t.close()
    with pytest.raises(ValueError, match="order=4"):
        BTreeFile(p, order=8)


@pytest.mark.parametrize("bad_order", [0, 2, True, 1 << 33])
def test_the_order_is_validated(tmp_path, bad_order):
    with pytest.raises(ValueError, match="order"):
        BTreeFile(tmp_path / "i.btree", order=bad_order, create=True)


def test_a_key_must_be_a_non_empty_string_tuple(tmp_path):
    """键就是 `EntityKey.as_tuple()` 的产物：短字符串元组。

    **两个入口都要拦**：写入口（`put`/`delete`）与读入口（`get`/`range`）。
    `list` 收下（JSON 回来就是 list，那与元组是同一个键）。`None` 单独说
    （仓库规矩第 2 条：`is not None` 先于类型校验）。
    """
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    t.put(("answer", "1"), 11)
    assert t.get(("answer", "1")) == [11]
    assert t.get(["answer", "1"]) == [11], "JSON 回来的 list 与原元组必须是同一个键"
    assert t.range(["answer", "0"], ["answer", "9"]) == [(("answer", "1"), 11)]
    # `is not None` 先于类型校验（仓库规矩第 2 条）：None 有它自己那句话
    with pytest.raises(ValueError, match="不能是 None"):
        t.put(None, 1)
    with pytest.raises(ValueError, match="不能是 None"):
        t.get(None)
    for bad in ("answer", (), ("answer", 1), (1, 2), None, {("answer", "1")}):
        with pytest.raises(ValueError, match="键"):
            t.put(bad, 1)
        with pytest.raises(ValueError, match="键"):
            t.get(bad)
        with pytest.raises(ValueError, match="键"):
            t.range(bad, ("answer", "9"))
        with pytest.raises(ValueError, match="键"):
            t.delete(bad, 11)
    assert t.get(("answer", "1")) == [11], "上面那些拒绝都不许改动树"
    t.close()


@pytest.mark.parametrize("bad_value", ["11", 1.5, None, True, -1, 1 << 64])
def test_a_value_must_be_a_u64_integer(tmp_path, bad_value):
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    with pytest.raises(ValueError, match="整数|u64"):
        t.put(("answer", "1"), bad_value)
    t.close()


def test_get_hands_out_a_copy_not_the_page(tmp_path):
    """`get` 返回副本：调用方 `pop`/`append` 那个列表**不许改到树里的结构**。"""
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    t.put(("answer", "1"), 11)
    t.put(("answer", "1"), 12)
    hits = t.get(("answer", "1"))
    hits.append(999)
    hits.pop(0)
    assert t.get(("answer", "1")) == [11, 12]
    t.close()


def test_a_page_that_is_corrupt_is_refused_with_its_page_number(tmp_path):
    """页**里面**的坏法在读到那一页时报中文错，并指出页号。

    与截断那一条分工不同：文件头与页数自洽在**打开时**校验，页内容的坏法只能读到
    那一页时才发现。四种坏法各修一个字节——**它们是四种不同的成因**
    （写错类型、页头计数失控、逐键计数与值总数不符、键长越界），
    所以四条都要真的验一遍，不能只测一条就以为"坏页会报错"。

    页 1 的布局（`PAGE_SIZE=4096`，文件头 32 字节；见模块 docstring 的页面格式）：
    32 = kind，33 = n（u32），45 = n_vals（u32），49 = 第一个键条目的 u16
    （最高位是"整键"标志，其余是整键字节数），64 = 逐键计数（第一个键的 u16）。

    **32 / 33 / 45 / 49 这四个偏移在 v2（`SDBTREE2`）里一位没动**：页头还是 17 字节，
    键条目还是从 u16 开始。变的是 u16 **后面**的字节（v1 是 JSON 文本，v2 是"段数 + 段"）
    以及**同页第 2 个键起**的前缀压缩。所以键区长度用模块自己的编码器**现算**，
    不再假设"u16 后面就是 JSON"。
    """
    key = ("answer", "0")
    key_entry = fmt._encode_keys([key], compress=True)
    assert 64 == 32 + fmt._PAGE_HEAD.size + len(key_entry), \
        "测试自己记的偏移与页面格式对不上了"

    def corrupt(offset, blob):
        path = tmp_path / f"corrupt-{offset}-{blob.hex()}.btree"
        t = BTreeFile(path, order=4, create=True)
        t.put(key, 5)
        t.close()
        raw = bytearray(path.read_bytes())
        raw[offset:offset + len(blob)] = blob
        path.write_bytes(bytes(raw))
        again = BTreeFile(path, order=4)
        with pytest.raises(ValueError, match="页 1"):
            again.get(key)
        again.close()

    corrupt(32, b"\x07")                     # kind 字段不认识
    corrupt(33, (200).to_bytes(4, "little"))  # n 超过 order
    corrupt(45, (99).to_bytes(4, "little"))   # 值总数与逐键计数不符
    corrupt(49, (0xFFFF).to_bytes(2, "little"))   # 键长越过了页边界

    # 第五种：**内部结点**那一页不该有值（上面四条改的都是叶子）。页号从文件头里读，
    # 并先断言那一页真的是内部结点——否则这条用例可能在对着一片叶子空跑。
    path = tmp_path / "corrupt-internal.btree"
    t = BTreeFile(path, order=4, create=True)
    for k in range(60):
        t.put(("answer", str(k)), k)
    t.close()
    raw = bytearray(path.read_bytes())
    root = int.from_bytes(raw[12:20], "little")
    first = 32 + (root - 1) * PAGE_SIZE
    assert raw[first] == 1, "夹具没搭出来：根那一页不是内部结点"
    raw[first + 13:first + 17] = (5).to_bytes(4, "little")
    path.write_bytes(bytes(raw))
    again = BTreeFile(path, order=4)
    with pytest.raises(ValueError, match=f"页 {root}"):
        again.get(("answer", "0"))
    again.close()

    # 第六种：**页头说它有 5 个键，而 order=4**。这一页是**手工拼的**（用模块自己的
    # 编码函数），因为要让它"除了键数以外全都自洽"：5 个键、5 个逐键计数、5 个值都对得上。
    # 不这么拼的话，去掉"键数 ≤ order"那条校验之后，坏页仍然会撞上解码器的报错
    # （报错也带页号），这个变异体就成了观测不到的等价变异——实测它逃过一次。
    path = tmp_path / "corrupt-overorder.btree"
    t = BTreeFile(path, order=4, create=True)
    t.put(("answer", "0"), 0)
    t.close()
    keys = [("answer", str(i)) for i in range(5)]          # 5 > order=4
    body = (fmt._encode_keys(keys, compress=True)
            + b"".join(fmt._U16.pack(1) for _ in keys)
            + b"".join(fmt._U64.pack(i) for i in range(5)))
    page = fmt._PAGE_HEAD.pack(fmt.LEAF, len(keys), 0, len(keys)) + body
    raw = bytearray(path.read_bytes())
    raw[32:32 + PAGE_SIZE] = page + b"\x00" * (PAGE_SIZE - len(page))
    path.write_bytes(bytes(raw))
    again = BTreeFile(path, order=4)
    with pytest.raises(ValueError, match="页 1"):
        again.get(("answer", "0"))
    again.close()


def test_a_key_that_cannot_fit_in_any_page_is_refused(tmp_path):
    """**一条自己就装不下一页**的键 ⇒ 当场报错，不静默加大 order、也不静默多写几字节。

    静默"多写几字节"会让**后面每一页的偏移整体错位**——那种错在下次打开时才现形，
    而那时的症状是"页数与文件头不符"，完全指不到"键太长"。

    ⚠️ **本用例在 T-l2 换了断言对象，不是放宽门槛**：T-l2 把"页满"改成按**字节**判
    （`_page_bytes() > PAGE_SIZE`），于是 200 B 的键不再撞出溢出——一页装到 ~19 条就
    按字节分裂，80 条全部写得进去（前半段就断言这一点，它是**新判据**：分裂点远低于
    `order=64`）。仍然会溢出的是**单条超过一页**的键：没有任何分裂点能救它
    （左页 `[:0]`、右页 `[1:]` 都不是更小的页），只能报错。

    前半段（200 B × 80 全部写得进去）也不是白送的断言：它同时排除"把溢出判据删掉、
    改成静默截断"这种改动——那会让 `entries` 少、或者 `get` 读不回来。
    """
    t = BTreeFile(tmp_path / "i.btree", order=64, create=True)
    for i in range(80):
        t.put(("answer", f"{i:04d}" + "x" * 200), i)     # 按字节分裂：一条都不用报错
    assert t.stats()["entries"] == 80
    assert max(t.leaf_key_counts()) < 64, "还在按键数分裂：页里塞了 order 条 200 B 的键"
    assert t.get(("answer", "0042" + "x" * 200)) == [42]
    with pytest.raises(ValueError, match="溢出"):
        t.put(("answer", "y" * 4100), 1)                 # 单条 4,112 B 的整键，一页装不下
    t.close()


def test_an_open_ended_range_walks_the_leaf_chain_to_the_end(tmp_path):
    """`range(low, high=None)` = **一直到最后一个键**（Task 10 补的那条口径）。

    为什么要它：`voteup_count > 100` 这类**开区间**在谓词语言里是常态，而在 Task 10 之前
    `range` 只收"两端都有值"，调用方只能拿一个**魔数**顶上界。魔数选小了会**静默少返回行**
    ——`_sort_key` 的整数编码是"位数前缀 + 十进制"，`10**18` 挡不住 19 位的 `src_id`
    （`"0191000…" < "0192077…"`）。所以这里断的是"它等于把 low 到**数据里那个最大键**的
    条目全取回来"：上界是**从数据里读出来的**，不是另一个魔数。

    两条边界一起钉：`range(k, k)` 是**空区间**（半开），而 `high=None` 不是"没给参数"
    （空树上也答空，不报错）。
    """
    disk = BTreeFile(tmp_path / "o.btree", order=8, create=True)
    assert disk.range(("answer", "10"), None) == [], "空树上的无上界区间应当答空"
    for i in range(10, 200):
        disk.put(("answer", str(i)), i)
    # 口径：上界**从数据里读出来**（键是 `str(i)`，按字典序最大的是 "99"，不是 "199"）
    last = max(("answer", str(i)) for i in range(10, 200))
    tail = [k for k, _ in disk.range(("answer", "150"), None)]
    assert tail == [k for k, _ in disk.range(("answer", "150"), last)] + [last]
    assert len(tail) > 10, f"这条断言在空转：尾巴只有 {len(tail)} 条"
    assert len(disk.range(("answer", "10"), None)) == 190     # 从最小键起 = 全量
    assert disk.range(("answer", "150"), ("answer", "150")) == [], "空区间请传 high=low"
    disk.close()


def test_duplicate_values_and_delete_survive_a_reopen(tmp_path):
    """重复值 + 删除后重开——借位/合并的分支只在删除时走，重开才验得到。

    **重复值是常态**（实测 `voteup_count = 0` 有 368 条），所以"一个键挂 20 个值"
    这件事必须逐条读回来：页里只写了一个值数而没有逐键计数的话，
    这 20 个值会被读成 20 个"只有一个值的键"（计划原文的 `_regroup()` 就是这么写的）。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for v in range(20):
        t.put(("answer", "0"), v)          # 同一个键 20 个值
    for k in range(1, 100):
        t.put(("answer", str(k)), k)
    assert t.get(("answer", "0")) == list(range(20))
    for k in range(1, 90):
        assert t.delete(("answer", str(k)), k) is True
    t.fsync()
    t.close()

    again = BTreeFile(p, order=4)
    assert sorted(again.get(("answer", "0"))) == list(range(20))
    for k in range(90, 100):
        assert again.get(("answer", str(k))) == [k]
    again.close()


def test_deleting_does_not_degrade_the_tree(tmp_path):
    """**判据是叶子的键数下界，不是树高**（线 4 的 G7）。

    "删除不做再平衡"在功能上完全正确——路标只是下界，删掉一个键只会让下界变松，
    不会让搜索走错子树。所以它**杀不死任何"哪边对"的用例**：只能看占用率。
    线 4 栽过一次：当时断言的是**树高**，而结构一动不动时树高恰好不变，
    那条断言在变异体下照样绿。这一轮换成 `order=4 ⇒ 非根叶子至少 2 个键`
    （B+ 树的下界是 ⌈(order+1)/2⌉-1 = 2，**这个 2 是从 order 推的，不是抄实现的内部常量**）。

    删一半（隔一个删一个），叶子数还很多，所以下界断言不空转。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(200):
        t.put(("answer", str(k)), k)
    pages_full = t.stats()["npages"]
    for k in range(0, 200, 2):
        assert t.delete(("answer", str(k)), k) is True
    counts = t.leaf_key_counts()
    assert len(counts) >= 2, f"夹具没搭出来：只剩 {len(counts)} 片叶子，下界断言就空转了"
    assert min(counts) >= 2, f"有叶子欠载（不做再平衡的征兆）：{sorted(counts)}"
    assert t.stats()["leaf_keys_min"] >= 2
    # 页号只增不减（合并留下的孤儿页不回收，交给 compaction），
    # 但**页数照算**——否则文件长度的自洽校验会在重开时把一棵好树判成半截的
    assert t.stats()["npages"] == pages_full
    t.fsync()
    t.close()
    assert p.stat().st_size == 32 + pages_full * PAGE_SIZE
    again = BTreeFile(p, order=4)
    assert min(again.leaf_key_counts()) >= 2, "再平衡后的形状没落盘"
    for k in range(0, 200, 2):
        assert again.get(("answer", str(k))) == []
    for k in range(1, 200, 2):
        assert again.get(("answer", str(k))) == [k]
    again.close()


def test_deleting_a_value_that_is_not_there_returns_false(tmp_path):
    """**`delete` 声称返回 bool，就得真的能返回 False。**

    计划原文写的是 `page.values[i].remove(value)`：键在、值不在时它抛 `ValueError`
    （`list.remove` 的行为），于是"删一条不存在的数据"这条路在索引层是崩的——
    而它恰恰是索引重建、重复导入这类批量路径的常态。

    顺带钉住空树那条路：删掉最后一个键之后根页号回到 0（"空树"的表示）。
    """
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    t.put(("answer", "1"), 11)
    t.put(("answer", "3"), 33)
    assert t.delete(("answer", "1"), 99) is False        # 键在、值不在
    assert t.delete(("answer", "9"), 99) is False        # 键比所有键都大
    assert t.delete(("answer", "2"), 99) is False        # 键**落在两个键中间**：
    # 这一条专门盯"找到了吗"的判据——`bisect_left` 给出的是插入位置，
    # 那个位置上有元素**不等于那个元素就是它**（写漏一次相等判断就会去删隔壁的键）。
    assert t.delete(("answer", "2"), 33) is False        # 而"33"这个值恰好挂在**隔壁**
    # 那个键（"3"）下面：只看插入位置、不比键是否相等的实现会去把隔壁那条删掉，
    # 还返回 True（实测 B27 逃过一次——上一条只查 99，隔壁的值列表里没有它，删不动）。
    assert t.get(("answer", "1")) == [11] and t.get(("answer", "3")) == [33], \
        "返回 False 的那几次不许改动树"
    assert t.delete(("answer", "1"), 11) is True
    assert t.delete(("answer", "3"), 33) is True
    assert t.get(("answer", "1")) == [] and t.get(("answer", "3")) == []
    assert t.root_page_id == 0, "删空了之后根页号要回到 0（空树）"
    t.close()
    again = BTreeFile(tmp_path / "i.btree", order=4)
    assert again.root_page_id == 0 and again.get(("answer", "1")) == []
    again.close()


# ---------------------------------------------------------------- v2 页面格式（T-l1）

#: v1 的魔数。`MAGIC` 升 `SDBTREE2` 之前，盘上实测 163 个 `idx-*.btree`
#: （10 个 `build/` 库）用的就是它；`data/mm_demo` 的 19 个已重建为 v2。
OLD_MAGIC = b"SDBTREE1"

#: 真库 `user.src_id` 的键（`["user","<32hex>","<32hex>"]`）：同一个 `src_id` 写了两遍。
SRC_ID_KEY = ("user", "f" * 32, "f" * 32)


def _raw_pages(path):
    """`(页号, kind, n, 整页字节)` 逐页读出来。

    **只有格式用例能这么干**（读路径一律走 `BTreeFile`）：这里要证明"盘上的字节形状"
    本身对，而不只是"查得回来"。
    """
    raw = path.read_bytes()
    magic, _order, _root, npages, _reserved = struct.unpack("<8sIQQI", raw[:32])
    assert magic == b"SDBTREE2", f"夹具不是新格式：{magic!r}"
    pages = []
    for pid in range(1, npages + 1):
        blob = raw[32 + (pid - 1) * PAGE_SIZE: 32 + pid * PAGE_SIZE]
        kind, n, _next, _n_vals = fmt._PAGE_HEAD.unpack_from(blob, 0)
        pages.append((pid, kind, n, blob))
    return pages


def test_an_old_magic_file_is_refused_before_any_parsing_and_not_touched(tmp_path):
    """**雷 1**：旧魔数 ⇒ `UnsupportedFormat` + 下一步，**一个字节都不改**。

    为什么不能"读一读试试"：v1 的页内键是 JSON 文本、v2 是"段数 + 段"再叠页内前缀
    压缩 ⇒ 拿 v2 去解 v1 的页**不会越界报错**，只会解出一堆垃圾键。垃圾索引的症状是
    "查不到"（不是报错），所以版本门必须**先于任何解析**，而且失败路径不许写盘。

    判据两条：① 病态文件（旧魔数 + order 字段 999 + 页数 999）报的是
    `UnsupportedFormat` 而不是 order / 页数那两条错——这证明魔数校验排在最前面；
    ② 报错前后整个文件的 sha256 相同。
    """
    from sentidb.storage.segment_kind import UnsupportedFormat

    p = tmp_path / "old.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(5):
        t.put(("answer", str(k)), k)
    t.close()

    raw = bytearray(p.read_bytes())
    raw[0:8] = OLD_MAGIC                        # 旧格式的魔数
    raw[8:12] = (999).to_bytes(4, "little")     # 顺手把 order 也写坏
    raw[20:28] = (999).to_bytes(8, "little")    # 页数也写坏
    p.write_bytes(bytes(raw))
    before = hashlib.sha256(p.read_bytes()).hexdigest()

    with pytest.raises(UnsupportedFormat) as excinfo:
        BTreeFile(p, order=4)
    message = str(excinfo.value)
    assert "SDBTREE1" in message, f"报错要点名旧魔数：{message}"
    assert "rebuild_indexes" in message, f"报错必须给下一步（rebuild_indexes）：{message}"
    assert "order" not in message, f"魔数校验必须早于 order 解析：{message}"
    assert isinstance(excinfo.value, ValueError), "既有调用方断的是 ValueError"
    assert hashlib.sha256(p.read_bytes()).hexdigest() == before, "失败路径不许改动文件"


def test_a_store_with_old_format_indexes_asks_for_a_rebuild_instead_of_answering(tmp_path):
    """旧索引的库：**读口拒绝回答**（`UnsupportedFormat` + 重建），重建之后就对了。

    这一条盯的是"垃圾索引不报错、只表现为查不到"：`get_row` 若拿 v2 去读 v1 的文件，
    最坏结果是**返回 None**——看起来就像那一行不存在。所以这里断的不是"某种错"，
    而是"**拒绝回答**，并且给的是 `rebuild_indexes()` 这条能真的救回来的路"。
    """
    from sentidb.identity import EntityKey
    from sentidb.multimodel import MultiModelStore
    from sentidb.storage.segment_kind import UnsupportedFormat

    root = tmp_path / "mm"
    store = MultiModelStore(root, embedding=None)
    store.create()
    for i in range(20):
        store.put_row(EntityKey("answer", 1000 + i),
                      {"src_id": 1000 + i, "voteup_count": i})
    store.close()

    paths = sorted(root.glob("idx-*.btree"))
    assert paths, "夹具没搭出来：一行都没建出索引"
    for p in paths:
        raw = bytearray(p.read_bytes())
        raw[0:8] = OLD_MAGIC
        p.write_bytes(bytes(raw))
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}

    store = MultiModelStore(root, embedding=None)
    try:
        with pytest.raises(UnsupportedFormat, match="rebuild_indexes"):
            store.get_row(EntityKey("answer", 1005))
        assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in paths} == before, "拒绝回答这条路不许改动旧索引"
        # 重建是唯一正确的下一步，而且要真的把它救回来
        assert store.rebuild_indexes() == 40, "20 行 × (主键 + voteup_count)"
        assert store.get_row(EntityKey("answer", 1005))["voteup_count"] == 5
    finally:
        store.close()
    # `close()` 之后才刷盘：空索引树在缓冲区里是 0 字节
    for p in sorted(root.glob("idx-*.btree")):
        assert p.read_bytes()[:8] == b"SDBTREE2", f"{p.name} 重建之后还是旧格式"


def test_the_key_encoding_stores_a_repeated_segment_only_once():
    """**缩键**：`src_id` 在键里写了两遍 ⇒ 盘上只留一份。

    78 B 的出处：`json.dumps(["user", "f"*32, "f"*32])` 正是 78 B（真库 `user.src_id`
    的键，也是 U1 里那个 78）。v2 的键字节是"u16 段数 + 每段 [u16 长度][UTF-8]"，
    **与上一段完全相同的段**只留一个 u16 标记 ⇒ 2 + (2+4) + (2+32) + 2 = **44 B**。
    """
    json_len = len(json.dumps(list(SRC_ID_KEY), ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8"))
    assert json_len == 78, "U1 里的 78 B 就是这一个键（真库 user.src_id 的键）"
    blob = fmt._key_blob(SRC_ID_KEY)
    assert len(blob) == 44, "段数 2 + kind(2+4) + 值(2+32) + 重复段的标记 2"
    assert len(blob) <= 45, "U1 的目标是约 45 B"
    assert fmt._blob_to_key(blob, 1) == SRC_ID_KEY
    # 只有**紧挨着**的重复段才去重：`(kind, 值, src_id)` 恰好是那个形状
    assert len(fmt._key_blob(("user", "f" * 32, "f" * 32, "f" * 32))) == 44 + 2


@pytest.mark.parametrize("key", [
    ("answer", "0"),
    ("answer", "0011000000000000005", "1234567890"),
    ("user", "0" * 32, "0" * 32),
    ("a",),
    ("答案", "中文标题"),
    ("x", "y" * 300, "y" * 300),
    ("p", "a", "b", "b", "b"),
    ("q", "a", "b", "a"),
])
def test_every_key_shape_round_trips_through_the_key_encoding(key):
    """键的编码必须**逐段无损**：去重只吃"与上一段相同"的段，不相邻的重复不许吃
    （否则 `("q","a","b","a")` 会被解成 `("q","a","b","b")` —— 一个静默的错键）。"""
    assert fmt._blob_to_key(fmt._key_blob(key), 1) == key


def test_the_key_encoding_only_dedupes_adjacent_equal_segments():
    adjacent = fmt._key_blob(("p", "a", "b", "b"))
    apart = fmt._key_blob(("p", "a", "b", "a"))
    assert len(adjacent) == 2 + 3 * 3 + 2, "段数 2 + 三段各 (2+1) + 一个标记 2"
    assert len(apart) == 2 + 3 * 3 + 3, "不相邻的重复照常各存一份"
    assert fmt._blob_to_key(adjacent, 1) == ("p", "a", "b", "b")
    assert fmt._blob_to_key(apart, 1) == ("p", "a", "b", "a")


def test_the_key_length_limits_are_exactly_at_the_flag_boundaries():
    """两格**边界值**：整键字节数上限 `0x7FFF`（u16 最高位是"整键"标志）、段长上限
    `0xFFFE`（`0xFFFF` 留作"与上一段相同"的标记）。

    "恰好等于上限"这一格必须能编能读，**多 1 字节**必须当场报错：把标志位当成长度
    的一部分会**静默读短**（长度少 0x8000），那是坏索引而不是报错。
    """
    # 整键 = 2（段数）+ (2+1) + (2+len)；让它是 0x7FFF
    exact = ("k", "z" * (0x7FFF - 7))
    blob = fmt._key_blob(exact)
    assert len(blob) == 0x7FFF, f"夹具没搭出来：整键 {len(blob)} 字节"
    encoded = fmt._encode_keys([exact], compress=True)
    assert fmt._decode_keys(encoded, 0, 1, 1, compress=True)[0] == [exact]
    with pytest.raises(ValueError, match="太长"):
        fmt._encode_keys([("k", "z" * (0x7FFF - 6))], compress=True)

    # 段长恰好 0xFFFE 能编能读（虽然放不进一页）；0xFFFF 是标记，用它当长度要报错
    long_segment = ("k", "y" * 0xFFFE)
    assert fmt._blob_to_key(fmt._key_blob(long_segment), 1) == long_segment
    with pytest.raises(ValueError, match="段"):
        fmt._key_blob(("k", "y" * 0xFFFF))


def test_prefix_compression_is_per_page_and_never_makes_the_key_area_larger(tmp_path):
    """**前缀压缩**只在页内：`[u16 后缀长][u8 共享前缀长][后缀]`，第 1 个键是整键。

    三条一起钉：
    1. 单个键（没有上一个键可压）**逐字节等于**不压的那一版——压缩不会凭空变大；
    2. 共享前缀 300 B 时 u8 只能存 255 ⇒ 恰好压掉 255 B，余下的当后缀，仍能逐键读回；
    3. 两个**完全相同**的键（前缀 = 上一个整键、后缀为空）也读得回来。
    """
    single = [("k", "p" * 300)]
    assert fmt._encode_keys(single, compress=True) == fmt._encode_keys(
        single, compress=False)

    # 两段等长 ⇒ 整键共享前缀 = 前一个整键的长度 - 1（最后一个字节不同）
    keys = [("k", "p" * 300), ("k", "p" * 299 + "Q")]
    compressed = fmt._encode_keys(keys, compress=True)
    plain = fmt._encode_keys(keys, compress=False)
    first_len = len(fmt._key_blob(keys[0]))
    assert first_len - 1 > 255, f"夹具没搭出来：整键 {first_len} 字节，压不到 u8 上限"
    # 省下 255 字节前缀，多花 1 字节存前缀长 ⇒ 净省 254
    assert len(plain) - len(compressed) == 254
    assert fmt._decode_keys(compressed, 0, 2, 1, compress=True) == (keys, len(compressed))

    twice = [("k", "z"), ("k", "z")]
    assert fmt._decode_keys(fmt._encode_keys(twice, compress=True), 0, 2, 1,
                            compress=True)[0] == twice


def test_separators_in_internal_pages_are_stored_whole_not_prefix_compressed(tmp_path):
    """**雷 2 的落盘形态**：内部结点存的是**分隔键**（决定往哪个孩子走），
    它必须按**整键**存放——一层前缀压缩都不叠。

    **准确地说**：写读两侧**对称地**压时，边界查询并不会少查到（复审实测：400 个键
    逐边界一条没少）；真正的失效形态是**格式混写**——写侧压了、读侧按整键解（或反之），
    于是分隔键解错。所以护栏是"格式选择 + 读侧硬报错"（`_decode_keys` 见到内部页里的
    压缩条目当场 `Corrupt`），不是"压了就静默少查"。叶子层可以压：它的键只用来比较
    "在不在"，且前缀基永远在同一页。

    这条用例不是同义反复：夹具里所有键共享 ≥40 字节前缀 ⇒ 若内部页也压了，
    `compress=True` 的编码会**严格更短**，`section == compress=False` 就会红。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=8, create=True)
    for i in range(200):
        t.put(("answer", "p" * 40 + f"{i:04d}"), i)
    t.close()

    internal = leaf = 0
    leaf_pressed = False
    for pid, kind, n, blob in _raw_pages(p):
        if n == 0:
            continue
        keys, end = fmt._decode_keys(blob, fmt._PAGE_HEAD.size, n, pid,
                                     compress=(kind == fmt.LEAF))
        section = blob[fmt._PAGE_HEAD.size:end]
        if kind == fmt.INTERNAL:
            internal += 1
            assert section == fmt._encode_keys(keys, compress=False), (
                f"内部页 {pid} 的分隔键不是整键——它们被前缀压缩了")
            if n >= 2:
                assert len(fmt._encode_keys(keys, compress=True)) < len(section), \
                    f"夹具没搭出来：内部页 {pid} 的键没有共享前缀，这条断言在空转"
        else:
            leaf += 1
            assert section == fmt._encode_keys(keys, compress=True)
            if len(fmt._encode_keys(keys, compress=True)) < len(
                    fmt._encode_keys(keys, compress=False)):
                leaf_pressed = True
    assert internal >= 1, "夹具没搭出来：没有内部结点"
    assert leaf >= 2, "夹具没搭出来：没有多片叶子"
    assert leaf_pressed, "叶子页一个前缀都没压到：这条用例没在测前缀压缩"


def test_every_leaf_boundary_key_is_found_through_the_separators(tmp_path):
    """**雷 2 的判据**：分隔键 = 右叶子的第一个键（分裂时复制上去的那一个）。
    恰好等于它、比它小 1、比它大 1，三个都必须答得对；而且要**跨多片叶子**。

    先把"边界键真的就是内部结点里的分隔键"钉住（否则这条用例可能只是在测叶子），
    再在**重开之后**把三个边界重新查一遍——页缓存能掩盖一切"只对当前进程"的错。
    """
    p = tmp_path / "i.btree"
    order = 8
    keys = [("answer", f"{i:04d}") for i in range(400)]
    positions = list(range(400))
    random.Random(20261030).shuffle(positions)
    t = BTreeFile(p, order=order, create=True)
    for i in positions:                      # 乱序插 ⇒ 叶子边界不在整十上
        t.put(keys[i], i * 7)
    # **读盘上字节之前必须 fsync**：`BTreeFile` 的句柄是带缓冲的，另一路 `read_bytes()`
    # 看到的是"缓冲还没落盘"的那一版——T-l2 改了每页的字节数之后，最后几次写恰好留在
    # 缓冲区里，于是这条用例报了一个**假的**"分隔键缺失"（实测：页 72 的缓存里有 0300、
    # 盘上没有）。要断言的是"盘上的字节形状"，就得先让它真的落盘。
    t.fsync()

    counts = t.leaf_key_counts()
    assert len(counts) >= 3, f"夹具没搭出来：只有 {len(counts)} 片叶子"
    starts = []
    accrual = 0
    for count in counts:
        starts.append(accrual)
        accrual += count
    assert accrual == 400

    internal_keys = set()
    for pid, kind, n, blob in _raw_pages(p):
        if kind == fmt.INTERNAL and n:
            decoded, _end = fmt._decode_keys(blob, fmt._PAGE_HEAD.size, n, pid,
                                             compress=False)
            internal_keys.update(decoded)
    separators = [keys[s] for s in starts[1:]]
    assert separators, "没有叶子边界 ⇒ 这条用例测不到分隔键"
    missing = [k for k in separators if k not in internal_keys]
    assert not missing, f"这些叶子边界键没出现在内部结点里：{missing[:5]}"

    def check(tree):
        for b in starts[1:]:
            for i in (b - 1, b, b + 1):       # 比它小 1 / 恰好等于 / 比它大 1
                assert tree.get(keys[i]) == [i * 7], \
                    f"边界附近的 {i} 查不到（分隔键在 {b}）"
            assert tree.range(keys[b - 1], keys[b + 2]) == [
                (keys[i], i * 7) for i in range(b - 1, b + 2)]
            tail = tree.range(keys[b], None)
            assert tail and tail[0][0] == keys[b], f"从分隔键 {b} 起扫没有从它开始"
            # 不存在的键恰好夹在分隔键与它的后继之间 ⇒ 必须查不到
            probe = ("answer", f"{b:04d}0")
            assert tree.get(probe) == [], f"不存在的键 {probe} 却查到了"

    check(t)
    t.close()
    again = BTreeFile(p, order=order)
    check(again)
    again.close()


def test_keys_next_to_a_separator_that_are_absent_stay_absent(tmp_path):
    """有洞的键集：**缺席**的键在分隔键两侧都不许被"顺手"返回（静默多返回一行）。"""
    order = 8
    keys = [("answer", f"{i:04d}") for i in range(400)]
    holes = {i for i in range(400) if i % 9 == 4}
    present = [k for i, k in enumerate(keys) if i not in holes]
    t = BTreeFile(tmp_path / "holes.btree", order=order, create=True)
    order_of = list(range(len(present)))
    random.Random(7).shuffle(order_of)
    for j in order_of:
        t.put(present[j], j)

    counts = t.leaf_key_counts()
    starts = []
    accrual = 0
    for count in counts:
        starts.append(accrual)
        accrual += count
    assert accrual == len(present) and len(starts) >= 2

    for b in starts[1:]:
        for i in (b - 1, b, b + 1):
            assert t.get(present[i]) == [i]
    for h in sorted(holes):
        assert t.get(keys[h]) == [], f"缺席的键 {keys[h]} 被查到了"
    assert [k for k, _ in t.range(keys[0], None)] == present, \
        "全量扫描与「存在」的键集不一致（多返回或少返回）"
    t.close()


def _store_rows(store, count=200):
    from sentidb.identity import EntityKey

    for i in range(count):
        store.put_row(EntityKey("answer", 100000 + i),
                      {"src_id": 100000 + i, "author_id": f"{i:032x}",
                       "voteup_count": i % 7, "created_at": 1600000000 + i})

def test_every_read_entry_point_reads_back_the_new_format(tmp_path):
    """**写进去要读得出来**：新格式落盘之后，现有每一个读口都要能用。

    `get_row`（主键索引）/ `all_keys`（行段+提交点）/ `scan_index`（二级索引范围扫）/
    `verify`（I-MODEL 对拍）/ `rebuild_indexes`（重建）——**五个口**都过一遍，
    并且每棵索引文件都必须是 `SDBTREE2`（漏一棵 = 那棵永远按旧格式读）。
    """
    from sentidb.identity import EntityKey
    from sentidb.multimodel import MultiModelStore

    root = tmp_path / "mm"
    store = MultiModelStore(root, embedding=None)
    store.create()
    _store_rows(store)
    store.close()
    # 写路径（`put_row`）产出的索引也必须是新格式——`close()` 之后才刷到盘上
    written = sorted(root.glob("idx-*.btree"))
    assert len(written) >= 4, f"夹具的索引数不对：{[p.name for p in written]}"
    for p in written:
        assert p.read_bytes()[:8] == b"SDBTREE2", f"{p.name} 不是新格式"

    store = MultiModelStore(root, embedding=None)
    try:
        assert store.get_row(EntityKey("answer", 100123))["voteup_count"] == 123 % 7
        assert store.get_row(EntityKey("answer", 999999)) is None
        assert len(store.read_committed().keys()) == 200
        assert len(store.read_at(store.head).all_keys()) == 200
        hits = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 3, 4)]
        assert hits == [100000 + i for i in range(200) if i % 7 == 3]
        report = store.verify()
        assert report.ok, f"verify 报出了缺口：{report.gaps} / {report.structural}"
        assert store.index_entries("answer", "voteup_count") == 200

        # 200 行 ×（主键 + author_id + voteup_count + created_at）
        assert store.rebuild_indexes() == 800
    finally:
        store.close()

    rebuilt = sorted(root.glob("idx-*.btree"))
    assert len(rebuilt) >= len(written)
    for p in rebuilt:
        assert p.read_bytes()[:8] == b"SDBTREE2", f"{p.name} 重建后不是新格式"

    store = MultiModelStore(root, embedding=None)
    try:
        assert store.get_row(EntityKey("answer", 100123))["voteup_count"] == 123 % 7
        assert len(store.read_committed().keys()) == 200
    finally:
        store.close()


def test_a_rebuild_from_the_same_row_segment_is_byte_identical(tmp_path):
    """**重建可复现**（spec-1 §9）：同一份行段两次 `rebuild_indexes()`，逐字节相同。

    断的是**字节相等**，不是"查得到就行"——后者对"键序/页序依赖 `dict` 迭代序"完全
    无感。夹具 **1,200 行**（不是 200）：T-l2 之后一页能装 ~90 条，200 行时
    `idx-answer-voteup_count` 恰好**装进一页**（实测 1 片叶子），那就测不到页序了——
    "每棵树多于一片叶子"这条前提必须真的成立，而不是靠"以前刚好成立"。

    两次重建**各开一次库**：`close()` 才会把页刷到盘上，同一次开库里读 `read_bytes()`
    读到的是缓冲区之前的状态（空索引树甚至是 0 字节）。
    """
    from sentidb.multimodel import MultiModelStore

    root = tmp_path / "mm"
    store = MultiModelStore(root, embedding=None)
    store.create()
    _store_rows(store, count=1200)
    assert store.rebuild_indexes() == 4800, "1,200 行 ×（主键 + 三个有值的索引列）"
    store.close()
    first = {p.name: p.read_bytes() for p in root.glob("idx-*.btree")}

    store = MultiModelStore(root, embedding=None)
    try:
        assert store.rebuild_indexes() == 4800
    finally:
        store.close()
    second = {p.name: p.read_bytes() for p in root.glob("idx-*.btree")}

    assert set(first) == set(second) and first, "两次重建的索引文件集合不一样"
    assert first == second, "同一份行段两次重建必须逐字节相同"
    for name, blob in second.items():
        order = struct.unpack("<I", blob[8:12])[0]
        path = root / name
        tree = BTreeFile(path, order=order)
        try:
            stats = tree.stats()
            if stats["entries"] == 0:
                continue            # 没有值的列也会建出（空的）索引树：0 片叶子没有页序可测
            assert stats["leaves"] > 1, f"{name} 只有一片叶子，测不到页序"
        finally:
            tree.close()


def test_a_rebuild_is_byte_identical_under_different_hash_seeds(tmp_path):
    """换 `PYTHONHASHSEED` 跑两次，产出的索引**逐字节相同**。

    进程内重建两次用的是同一个哈希种子 ⇒ 抓不到"依赖 `dict`/`set` 迭代序"的实现。
    这条起两个子进程（种子 0 与 99999），各建一个同数据的库，逐文件比 sha256。
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = tmp_path / "build_store.py"
    script.write_text(
        "import sys\n"
        "from sentidb.identity import EntityKey\n"
        "from sentidb.multimodel import MultiModelStore\n"
        "store = MultiModelStore(sys.argv[1], embedding=None)\n"
        "store.create()\n"
        "for i in range(200):\n"
        "    store.put_row(EntityKey('answer', 100000 + i),\n"
        "                  {'src_id': 100000 + i, 'author_id': f'{i:032x}',\n"
        "                   'voteup_count': i % 7, 'created_at': 1600000000 + i})\n"
        "store.rebuild_indexes()\n"
        "store.close()\n",
        encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [os.path.join(root, "src")] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    digests = []
    for index, seed in enumerate(("0", "99999")):
        target = tmp_path / f"mm{index}"
        proc = subprocess.run([sys.executable, str(script), str(target)],
                              cwd=root, env={**env, "PYTHONHASHSEED": seed},
                              capture_output=True, text=True)
        assert proc.returncode == 0, f"子进程失败（seed={seed}）：{proc.stderr[-2000:]}"
        digests.append({p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in sorted(target.glob("idx-*.btree"))})
    assert digests[0] == digests[1], (
        "换哈希种子后重建结果不同 ⇒ 重建路径依赖了 dict/set 的迭代序："
        f"{ {k: (digests[0][k], digests[1][k]) for k in digests[0] if digests[0].get(k) != digests[1].get(k)} }")
    assert digests[0], "夹具没搭出来：一个索引都没生成"


# ---------------------------------------------------------------- 坏数据：人话 + 不挂死（v2 复审）

def _tree_layout(path):
    """`(根页号, 页数)`——从文件头读，**不打开树**（坏树打开会报错）。"""
    magic, _order, root, npages, _reserved = struct.unpack(
        "<8sIQQI", path.read_bytes()[:32])
    assert magic == b"SDBTREE2"
    return root, npages


def _page_of(path, pid):
    raw = path.read_bytes()
    start = 32 + (pid - 1) * PAGE_SIZE
    page = bytearray(raw[start:start + PAGE_SIZE])
    assert len(page) == PAGE_SIZE
    return page


def _put_page(path, pid, page):
    raw = bytearray(path.read_bytes())
    start = 32 + (pid - 1) * PAGE_SIZE
    assert len(page) == PAGE_SIZE, "整页写回，否则后面每一页都错位"
    raw[start:start + PAGE_SIZE] = page
    path.write_bytes(bytes(raw))


def _decoded_page(page, pid):
    """`(kind, n, keys, 键区结束偏移)`——格式用例专用（读路径不走这里）。"""
    kind, n, _next, _n_vals = fmt._PAGE_HEAD.unpack_from(page, 0)
    keys, end = fmt._decode_keys(page, fmt._PAGE_HEAD.size, n, pid,
                                 compress=(kind == fmt.LEAF))
    return kind, n, keys, end


def _tree_of(tmp_path, name, count=60):
    """`order=4`、插了 `count` 个键的树（`count >= 60` ⇒ 根是内部结点）。"""
    path = tmp_path / name
    t = BTreeFile(path, order=4, create=True)
    for i in range(count):
        t.put(("answer", f"{i:04d}"), i)
    t.close()
    return path


def test_a_page_pointer_cycle_is_refused_instead_of_hanging(tmp_path):
    """**Q1（挂死）**：页指针成环 ⇒ 必须**快速报 `Corrupt`**，不是死循环。

    两条路各一例：① 内部页的孩子页号指回根（`get` 的行下）；② 叶子的 `next_page`
    指回自己（`range` / `leaf_key_counts` 的叶子链）。不修的话 `get()` 会一直转
    ——复审实测：子进程 8 秒不返回、被强杀。这是本项目第三次"坏数据导致挂死"。
    """
    from sentidb.storage.segment_kind import Corrupt

    path = _tree_of(tmp_path, "cycle.btree")
    root, _npages = _tree_layout(path)
    page = _page_of(path, root)
    kind, n, _keys, end = _decoded_page(page, root)
    assert kind == fmt.INTERNAL and n >= 1, "夹具没搭出来：根不是内部结点"
    page[end:end + 8] = fmt._U64.pack(root)          # 第一个孩子指回根自己
    _put_page(path, root, page)
    t = BTreeFile(path, order=4)
    with pytest.raises(Corrupt, match="成环"):
        t.get(("answer", "0000"))
    with pytest.raises(Corrupt, match="成环"):
        t.range(("answer", "0000"), None)
    t.close()

    # ② 叶子的 next_page 指回自己
    path = _tree_of(tmp_path, "leaf-cycle.btree")
    t = BTreeFile(path, order=4)
    leftmost = t._leftmost_leaf()
    t.close()
    page = _page_of(path, leftmost)
    assert page[0] == fmt.LEAF
    page[5:13] = fmt._U64.pack(leftmost)             # next_page = 自己
    _put_page(path, leftmost, page)
    t = BTreeFile(path, order=4)
    with pytest.raises(Corrupt, match="成环"):
        t.leaf_key_counts()
    with pytest.raises(Corrupt, match="成环"):
        t.range(("answer", "0000"), None)
    t.close()


def test_corrupt_pages_are_reported_in_words_not_as_a_struct_error(tmp_path):
    """**Q2**：页内读取（逐键计数 + 值、孩子页号）与页号本身都要有边界门。

    以前：页头 `n_vals` 一大就漏 `struct.error`；子页号 0 会让 seek 落到负偏移，漏
    `OSError`——调用方按既定口径只 catch `ValueError`/`Corrupt`，于是用户看到的是
    **内部异常**而不是"库坏了"。三条各一例，全部必须报 `Corrupt`。
    """
    from sentidb.storage.segment_kind import Corrupt

    # ① 叶子：页头说 1000 个值、逐键计数也写 1000（**自洽**，所以过得了"值数 == 计数和"
    #    那道校验），但页里只有一个值 ⇒ 值区从页中间一直读到页尾之外。
    path = tmp_path / "values.btree"
    t = BTreeFile(path, order=4, create=True)
    key = ("answer", "0000")
    t.put(key, 7)
    t.close()
    raw = bytearray(path.read_bytes())
    counts_at = 32 + fmt._PAGE_HEAD.size + len(fmt._encode_keys([key], compress=True))
    raw[counts_at:counts_at + 2] = (1000).to_bytes(2, "little")     # 逐键值数
    raw[32 + 13:32 + 17] = (1000).to_bytes(4, "little")             # 页头 n_vals
    path.write_bytes(bytes(raw))
    t = BTreeFile(path, order=4)
    with pytest.raises(Corrupt, match="页 1"):
        t.get(key)
    t.close()

    # ② 内部页：第一个孩子页号 = 0（以前是负偏移 OSError）
    path = _tree_of(tmp_path, "child-zero.btree")
    root, _npages = _tree_layout(path)
    page = _page_of(path, root)
    _kind, _n, _keys, end = _decoded_page(page, root)
    page[end:end + 8] = fmt._U64.pack(0)
    _put_page(path, root, page)
    t = BTreeFile(path, order=4)
    with pytest.raises(Corrupt, match="页号"):
        t.get(("answer", "0000"))
    t.close()

    # ③ 内部页：孩子页号 = npages + 1（指向文件外）
    path = _tree_of(tmp_path, "child-over.btree")
    root, npages = _tree_layout(path)
    page = _page_of(path, root)
    _kind, _n, _keys, end = _decoded_page(page, root)
    page[end:end + 8] = fmt._U64.pack(npages + 1)
    _put_page(path, root, page)
    t = BTreeFile(path, order=4)
    with pytest.raises(Corrupt, match="页号"):
        t.get(("answer", "0000"))
    t.close()


def test_an_internal_page_with_a_compressed_entry_is_refused(tmp_path):
    """**Q3（雷 2 的读侧守卫必须有判据）**：内部页的第 2 个键手写成压缩条目 ⇒
    读的时候**当场报 `Corrupt`**，消息点名"内部结点"。

    没有这条，把 `_decode_keys` 里那句"内部结点不许压缩条目"的检查改成 `if False`
    之后 51 条用例**全绿**（复审实测）——守卫就成了装饰。夹具同时断言"这些分隔键
    确实共享前缀"（否则第 2 条不会真被写成压缩条目，用例就是在空转）。
    """
    from sentidb.storage.segment_kind import Corrupt

    path = _tree_of(tmp_path, "internal-compressed.btree")
    root, _npages = _tree_layout(path)
    page = _page_of(path, root)
    kind, n, keys, end = _decoded_page(page, root)
    assert kind == fmt.INTERNAL and n >= 2, "夹具没搭出来：根内部页没有两个键"
    children = page[end:end + (n + 1) * fmt._U64.size]
    first_two = fmt._encode_keys(keys[:2], compress=True)
    assert len(first_two) < len(fmt._encode_keys(keys[:2], compress=False)), \
        "夹具没搭出来：这两个分隔键没有共享前缀，第 2 条不是压缩条目"
    body = first_two + fmt._encode_keys(keys[2:], compress=False) + bytes(children)
    page = fmt._PAGE_HEAD.pack(fmt.INTERNAL, n, 0, 0) + body
    _put_page(path, root, page + b"\x00" * (PAGE_SIZE - len(page)))
    t = BTreeFile(path, order=4)
    with pytest.raises(Corrupt, match="内部结点"):
        t.get(("answer", "0000"))
    t.close()


def test_a_leaf_first_entry_must_be_a_whole_key(tmp_path):
    """**Q5**：叶子首键写成"前缀 0 + 全长后缀"的压缩条目 ⇒ 报 `Corrupt`。

    解码结果**碰巧也还是对的**（前缀 0 等于不压），但那是混格式：第 1 条没有"上一个
    键"可压，照收就等于又猜了一格。D-39 的口径是"不猜混格式"。
    """
    from sentidb.storage.segment_kind import Corrupt

    path = tmp_path / "leaf-first.btree"
    t = BTreeFile(path, order=4, create=True)
    t.put(("answer", "0000"), 7)
    t.close()
    key_blob = fmt._key_blob(("answer", "0000"))
    compressed_entry = fmt._U16.pack(len(key_blob)) + bytes((0,)) + key_blob
    page = (fmt._PAGE_HEAD.pack(fmt.LEAF, 1, 0, 1) + compressed_entry
            + fmt._U16.pack(1) + fmt._U64.pack(7))
    _put_page(path, 1, page + b"\x00" * (PAGE_SIZE - len(page)))
    t = BTreeFile(path, order=4)
    with pytest.raises(Corrupt, match="叶子第 1 个键"):
        t.get(("answer", "0000"))
    t.close()


def _whole_key_entry(key) -> bytes:
    blob = fmt._key_blob(key)
    return fmt._U16.pack(fmt._FULL_KEY | len(blob)) + blob


@pytest.mark.parametrize("label, region, n, compress, pattern", [
    ("段数与字节数不符",
     fmt._U16.pack(fmt._FULL_KEY | 6) + fmt._U16.pack(1) + fmt._U16.pack(1) + b"ab",
     1, False, "多出"),
    ("首段是『与上一段相同』",
     fmt._U16.pack(fmt._FULL_KEY | 4) + fmt._U16.pack(1) + fmt._U16.pack(0xFFFF),
     1, False, "没有上一段"),
    ("共享前缀超过上一个键",
     _whole_key_entry(("answer", "0000")) + fmt._U16.pack(0) + bytes((200,)),
     2, True, "共享 200 字节前缀"),
    ("段不是合法的 UTF-8",
     fmt._U16.pack(fmt._FULL_KEY | 6) + fmt._U16.pack(1) + fmt._U16.pack(2) + b"\xff\xfe",
     1, False, "UTF-8"),
    ("整键是空的（连段数都没有）",
     fmt._U16.pack(fmt._FULL_KEY | 0),
     1, False, "连段数"),
])
def test_malformed_key_entries_are_refused(label, region, n, compress, pattern):
    """**Q6（表驱动）**：键条目的 5 条坏法各一例，全部报 `Corrupt` 且指明哪一页。

    这 5 个分支原来只在临时探针里验过、**没进仓库**——等于没有判据。
    """
    from sentidb.storage.segment_kind import Corrupt

    with pytest.raises(Corrupt, match=pattern):
        fmt._decode_keys(region, 0, n, 7, compress=compress)


def test_the_compression_mode_has_no_optimistic_default():
    """**Q4**："这一页压没压"不许有默认值。

    默认 `True`（或 `False`）都是替调用方猜——D-39 刚立"不猜混格式"。生产两处调用点
    都显式传；谁把默认值加回去，这条就红。
    """
    with pytest.raises(TypeError):
        fmt._encode_keys([])                       # type: ignore[call-arg]
    with pytest.raises(TypeError):
        fmt._decode_keys(b"", 0, 0, 1)             # type: ignore[call-arg]


# ---------------------------------------------------------------- T-l2：填充率
#
# 这一节钉的是"一页装多少由**字节**决定"与"顺序装载要右倾分裂"。
# 三条判据各自对应一把杠杆，改错哪一条都会有一条红：
#   * 回到"只按键数分裂" ⇒ `_page_bytes` 不再是判据 ⇒ `Max_leaf_entries` 那条红
#     （order=128 时会把 200 B 的键塞到 128 条、页溢出）；
#   * 把右倾分裂删掉'⇒ 顺序装载的填充率掉回 0.5 ⇒ `..._ninety_percent_full` 红；
#   * 把均衡分裂的分裂点改成"取大 k" ⇒ 均匀键的分裂点从 `len//2` 变成 `len//2 + 1`
#     ⇒ `..._still_splits_uniform_keys_in_the_middle` 红。

#: 真实库 `idx-user-src_id` 那种键的形状：`('user', <32 位 hex>, 同一个 hex)`。
#: 整键 44 B（第三段被"与上一段相同"吃掉）。
#: ⚠️ hex 必须是**散列**形状，不是 `f"{i:032x}"`：后者前 30 位全是 0，相邻键共享
#: 42 字节前缀，页内前缀压缩会把条目压到 ~17 B —— 那是夹具的假象，不是真实数据的形状
#: （实测：拿补零 hex 做夹具时，一页按字节能装 200+ 条，order 上限反而先到）。
def _user_key(i: int):
    hexid = hashlib.md5(f"user-{i}".encode()).hexdigest()
    return ("user", hexid, hexid)


def _fill(tree) -> float:
    """实测填充率：每片叶子按页格式占的字节 / 一页的字节。"""
    usage = tree.leaf_usage()
    return sum(usage) / (len(usage) * PAGE_SIZE)


def test_a_byte_full_leaf_splits_well_below_the_order_cap(tmp_path):
    """**装满判据是字节，不是条数**：order=128 的页在 ~19 条 200 B 的键时就分裂。

    这条盯的是第一把杠杆。`order=128` 只是"最多 128 条"的上限；一页真正装多少由
    `_page_bytes()` 与 `PAGE_SIZE` 比出来。若把它改回"只按键数分裂"，128 条 × 213 B
    会写出 27 KB 的页——`_write_page` 会报溢出，而这棵树今天一条都不报。
    """
    t = BTreeFile(tmp_path / "i.btree", order=128, create=True)
    for i in range(200):
        t.put(("answer", f"{i:04d}" + "x" * 200), i)
    counts = t.leaf_key_counts()
    assert t.stats()["entries"] == 200
    assert max(counts) <= 20, f"一页装了 {max(counts)} 条：按字节分裂没生效"
    assert t.stats()["height"] >= 2, "夹具没搭出来：树只有一层，没经过分裂"
    t.close()
    again = BTreeFile(tmp_path / "i.btree", order=128)
    assert again.get(("answer", "0123" + "x" * 200)) == [123]
    again.close()


def test_sequential_loading_leaves_the_pages_ninety_five_percent_full(tmp_path):
    """**顺序装载 ⇒ 右倾分裂 ⇒ 填充率 ≈ 0.95**（重建路径的形状，见 D-41）。

    判据按**字节**算，不按"条数 / order"：`order` 是上限，真实页在 ~90 条时就按字节
    满了，那个比值永远只有 0.7 左右、而且和"装满了没有"无关。
    实测这条夹具（4,000 个 44 B 的键）落在 **0.95 / 46 B/条**——这正是 `≤60 B/条`
    能达成的原因（随机插入只有 0.69，见下一条）。
    """
    t = BTreeFile(tmp_path / "i.btree", order=128, create=True)
    # **按 key 升序插入**才是"顺序装载"：`_fill_index` 就是这么装的（先 `pairs.sort()`
    # 再 put）。按 `i` 插是随机序（hex 是 md5），那测的是下一条用例的均衡态。
    for key, value in sorted((_user_key(i), i) for i in range(4000)):
        t.put(key, value)
    entries = t.stats()["entries"]
    pages = len(t.leaf_key_counts())
    per_entry = os.path.getsize(tmp_path / "i.btree") / entries
    fill = _fill(t)
    assert entries == 4000
    assert fill >= 0.90, f"顺序装载的填充率只有 {fill:.3f}：右倾分裂没生效"
    # 每条 44 B 内容 / 0.95 ≈ 46 B，再加上内部结点（~2.5%）⇒ 实测 49.2 B。
    # spec §9 的口径是 ≤60，所以这里留了 10 B 余量；门槛写 50 是为了让"填充率掉一点"
    # 真的会红（掉到 0.80 就是 55 B → 这条红，而 60 那条还绿）。
    assert per_entry <= 50, f"每条 {per_entry:.1f} B（spec §9 的口径是 ≤60）"
    assert pages * 0.90 <= entries, "页数对不上填充率"
    t.close()


def test_random_insertion_averages_above_two_thirds(tmp_path):
    """**随机插入 ⇒ 均衡分裂 ⇒ 填充率 ≈ 0.69**：这条是"另一条路径"的实测基线。

    它存在的意义不是"达标"，而是**把没达标的那条路径钉成数**：`≤60 B/条` 在随机插入
    下是 44.7 / 0.69 = **64.5 B/条**（差 4.5 B = 7.5%）。谁把 `_fill_index` 的有序
    装载删掉、只留分裂策略，就会掉回这条基线——D-41 要求两条路径都报出来，所以两条
    路径都要有判据，不能只留好的那条。
    """
    pairs = [(_user_key(i), i) for i in range(4000)]
    random.Random(20261031).shuffle(pairs)
    t = BTreeFile(tmp_path / "i.btree", order=128, create=True)
    for key, value in pairs:
        t.put(key, value)
    fill = _fill(t)
    assert t.stats()["entries"] == 4000
    assert fill >= 0.66, f"随机插入的填充率只有 {fill:.3f}（均衡分裂的均衡值 ~0.69）"
    assert fill < 0.90, f"随机插入不该到 {fill:.3f}：那是顺序装载的形状，说明夹具没打乱"
    t.close()


def test_a_balanced_split_still_splits_uniform_keys_in_the_middle(tmp_path):
    """均衡分裂的**并列规则**：均匀键的分裂点仍是 `len // 2`（小 order 的既有形状不变）。

    改造前 `mid = len(keys) // 2`。改造后按字节均衡，会算出 `k` 与 `k+1` 两个一样好的
    候选——并列时**取小 k**，于是 order=4、5 个键 ⇒ 左 2 右 3，与从前逐字节相同。
    改成"取大 k"不会让任何查询答错，只会让既有形状（以及那些按形状写的用例）变。
    """
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    for i in range(5):
        t.put(("answer", f"{i:04d}"), i)
    assert t.leaf_key_counts() == [2, 3]
    t.close()


def test_the_fullness_measure_and_the_split_measure_use_the_same_arithmetic(tmp_path):
    """`_page_bytes()`（判"满了没有"）与 `_leaf_bytes()`（算分裂点）必须**同一套算术**。

    两处都从 `_encode_keys` 推，但公式是分开写的（一处忘了"每键一个 u16 值数"就漂）：
    "判满"比"写盘"松 ⇒ 页溢出；比"写盘"紧 ⇒ 白分裂（页早早被拆开，填充率掉）。
    这条在**真页**上逐页比，叶子与内部结点两种页都覆盖。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=128, create=True)
    for i in range(400):
        t.put(("answer", f"{i:04d}" + "y" * 90), i)
    leaves = internals = 0
    for pid in range(1, t.stats()["npages"] + 1):
        page = t._read_page(pid)
        if isinstance(page, fmt._LeafPage):
            assert fmt._page_bytes(page) == fmt._leaf_bytes(page.keys, page.values)
            assert fmt._page_bytes(page) == len(fmt._page_blob(page))
            leaves += 1
        else:
            assert fmt._page_bytes(page) == fmt._internal_bytes(page.keys)
            assert fmt._page_bytes(page) == len(fmt._page_blob(page))
            internals += 1
    assert leaves >= 2 and internals >= 1, "夹具没搭出来：两种页都要覆盖"
    t.close()
