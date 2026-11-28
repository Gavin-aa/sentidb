# tests/test_unified_commit.py
"""统一提交（spec §4.3）。**这是整个方案的验收核心。**

## 对照事实

旧路径（向量侧的 `import_jsonl`）中途失败会留下 **96/200**（评审实跑读数）——
半库，而且**没有任何东西会报错**。新路径上不允许出现这种状态：一次提交 =
一个实体及其全部投影（行 + 向量 + 节点），崩在任何一步 ⇒ 该实体三个投影
**全在或全不在**。

## 判据怎么写（这一份的写法本身就是结论）

1. **真进程 kill，不是 monkeypatch 异常**（线 3 的崩溃演练立的规矩）。
   而且**杀之前先证明子进程真的走到了"写完了、还没提交"那一刻**：父进程轮询
   磁盘上的字节数与 `commit.json` 的内容，两个条件都满足才动手。没有这一步，
   "第二条不在"可能只是因为**子进程什么都没写** —— 那样这条用例对错实现恒真。
2. **两个方向都要钉住**：崩在提交前 ⇒ 全不在；崩在提交后 ⇒ **全在**。
   只有前半条的话，一个"永远不提交、什么都不留"的实现全绿。
3. **正面读数**：`recovered_tails`（打开时丢掉了哪些字节）必须与父进程**杀之前
   亲眼看到的**那些尾巴字节**逐个相等**；`orphan_tail_bytes()` 在正常路径上恒 0。
   "写了又截掉"与"根本没写"因此分得开。
4. **投影这一侧也要有两头**：`vector` 接上之后 `unverified` 里不该再有它
   （报得太多/报得太少各有一条用例），而"同一个身份换一条向量"必须在盘上留下
   **恰好一行活行**（I-MODEL 的原话）。
"""
import json
import os
import re
import struct
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import (COMMIT_MANIFEST, EDGE_SUFFIX, GRAPH_PROJECTION,
                                NODE_FILE, ROW_PROJECTION, ROW_SUFFIX, VECTOR_FILE,
                                VECTOR_IDS, VECTOR_PROJECTION, Gap, MultiModelStore,
                                RowOp, UnsupportedFormat)
import sentidb.multimodel as mm
from sentidb.storage.graph_segment import GraphSegment
from sentidb.storage.segment_kind import SegmentKind, derived_suffixes, suffix_of

ANSWER_ONE = EntityKey("answer", 1)
ANSWER_TWO = EntityKey("answer", 2)
A_USER = EntityKey("user", "a" * 32)
B_USER = EntityKey("user", "b" * 32)
C_USER = EntityKey("user", "c" * 32)
D_USER = EntityKey("user", "d" * 32)

#: 子进程要自己把工作区的 `src` 塞进 `sys.path`（`pythonpath = ["src"]` 是 pytest 的配置，
#: 一个 `python -c` 子进程拿不到它）。父进程那份 `sentidb` 来自哪里由 `_canary` 之外的
#: 用例覆盖，这里只要"子进程用的是同一份代码"。
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


@pytest.fixture
def store(tmp_path):
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    yield s
    s.close()


# ================================================================ 向量投影接上了

def test_a_clean_store_without_any_vector_still_says_vector_is_unverified(store):
    """**没验的东西必须被说出来**（G111 裁定三）：`ok` 与 `fully_verified` 是两句话。

    这一条同时钉住"接得太多"那一头：一个"库里天生就有一份向量投影"的实现会在这里
    把 `unverified` 报成空，而它报的是**假的**——这个库一条向量都没有。
    """
    report = store.verify()
    assert report.gaps == () and report.structural == ()
    assert report.unverified == (VECTOR_PROJECTION,)
    assert report.ok and not report.fully_verified
    assert store.projections == (ROW_PROJECTION,)


def test_the_vector_projection_is_attached_once_a_vector_exists(store):
    """**Task 8 留给 Task 9 的那一件事**：`put()` 之后 `unverified` 里不许再有 `vector`。

    这一条是"能区分对错"的：`unverified` 恒为空的实现能过它，但过不了上一条；
    `unverified` 恒为全部的实现能过上一条，但过不了这一条。
    """
    store.put(ANSWER_ONE, row={"body_text": "好"}, vector=[0.1])
    report = store.verify()
    assert report.unverified == (), f"向量投影已经接上了，却还说『未验』：{report}"
    assert report.fully_verified and report.ok
    assert report.hits(VECTOR_PROJECTION) == 1 and report.checked == 1
    assert store.projections == (ROW_PROJECTION, VECTOR_PROJECTION)
    assert store.get_vector(ANSWER_ONE) == pytest.approx([0.1])


def test_a_second_put_keeps_exactly_one_live_vector_row_and_the_new_value(store):
    """I-MODEL 的"**恰好一行**"：换一条向量不许在盘上留下两行**活的**。

    只断 `verify().ok` 抓不到它——`contains()` 对"有两行"照样回答"有"。
    所以这里断的是**行数读数**（总行数 2、活行 1）加上**取回来的值**（是第二次那个）。
    """
    store.put(ANSWER_ONE, row={"body_text": "改之前"}, vector=[0.1])
    store.put(ANSWER_ONE, row={"body_text": "改过"}, vector=[0.9])
    assert (store.vector_rows, len(store.vector_live_rows())) == (2, 1), (
        "换一条向量应该『追加一行 + 把旧行记死』：总行数 2、活行 1")
    assert store.get_vector(ANSWER_ONE) == pytest.approx([0.9])
    report = store.verify()
    assert report.structural == () and report.fully_verified, report
    assert store.get_row(ANSWER_ONE)["body_text"] == "改过"


def test_the_vector_dimension_is_fixed_by_the_first_put(store):
    """两套维度的向量混在一个空间里，距离算出来是错的**而不报错**（spec §5.1）。"""
    store.put(ANSWER_ONE, row={"body_text": "一维"}, vector=[0.1])
    with pytest.raises(ValueError, match="而这个库的向量空间是 1 维"):
        store.put(ANSWER_TWO, row={"body_text": "二维"}, vector=[0.1, 0.2])
    assert store.get_row(ANSWER_TWO) is None, "维度的校验必须**先于任何写盘**"
    assert store.orphan_tail_bytes() == 0
    assert store.verify().ok


def test_get_vector_answers_none_for_an_entity_which_has_none(store):
    assert store.get_vector(ANSWER_ONE) is None
    assert store._has_vector(ANSWER_ONE) is False
    store.put(ANSWER_ONE, row={"body_text": "有"}, vector=[0.1, 0.2])
    assert store.get_vector(ANSWER_ONE) == pytest.approx([0.1, 0.2])
    assert store._has_vector(ANSWER_ONE) is True
    with pytest.raises(ValueError, match="不可向量化"):
        store.get_vector(A_USER)
    assert store._has_vector(A_USER) is False, (
        "user 在源数据里不可向量化：问它『向量投影里有没有这一行』，答案是**否**")


def test_get_vector_refuses_none_before_the_type_check(store):
    with pytest.raises(ValueError, match="key 不能是 None"):
        store.get_vector(None)
    with pytest.raises(ValueError, match="必须是 EntityKey"):
        store.get_vector("answer:1")
    with pytest.raises(ValueError, match="必须是 EntityKey"):
        store._has_vector(None)


# ================================================================ 进程内失败：当场截回去

def test_a_failed_put_leaves_no_trace(tmp_path):
    """中途失败（同一进程内）⇒ 该实体的三个投影**全不在**。"""
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(ANSWER_ONE, row={"body_text": "好"}, vector=[0.1])
    with pytest.raises(RuntimeError) as caught:
        s.put(ANSWER_TWO, row={"body_text": "坏"}, vector=[0.2],
              _fail_after="row")            # 写完行投影之后炸
    _assert_wrote_before_failing(s, caught, "row")
    assert s.get_row(ANSWER_TWO) is None
    assert not s._has_vector(ANSWER_TWO)
    assert s.orphan_tail_bytes() == 0, "回滚之后盘上还有没提交的字节"
    assert s.verify().ok, f"半成品留下了痕迹：{s.verify()}"
    assert s.get_row(ANSWER_ONE) is not None, "回滚把上一条提交过的一起截了"
    s.close()


def _assert_wrote_before_failing(store, caught, stage):
    """**夹具前提**：`_fail_after` 炸掉的那一刻，那一笔真的已经写下去过字节。

    没有这一步，一条"钩子落在写盘之前"的错实现（G113 现象一那类）会让
    "写了又回滚"与"什么都没写"在读侧**完全一样**——而回滚本来就不留痕迹，
    所以判据只能从失败信息里取这个读数。`_fail_now` 把它印在异常里就是为这件事。
    """
    written = dict(re.findall(r"([\w.]+)=(\d+)", str(caught.value)))
    assert written, f"失败信息里没有'这一笔已写多少字节'的读数：{caught.value}"
    assert all(int(count) > 0 for count in written.values()), (
        f"_fail_after='{stage}' 炸的时候盘上其实一个字节都没有——"
        f"那这条用例就没证明'写了又截掉'：{caught.value}")
    return written


@pytest.mark.parametrize("stage", ["row", "vector"])
def test_a_failed_put_rolls_back_the_bytes_it_already_wrote(tmp_path, stage):
    """**正面读数**：失败的那一刻，盘上不许留"超出提交点"的字节。

    只断 `get_row(...) is None` 的话，"什么都没写"与"写了又截掉"读数一样。
    这里同时断三件事：钩子炸之前**真的写了字节**（失败信息里的读数）、
    `orphan_tail_bytes() == 0`（回滚真的做了）、以及回滚之后新数据仍然读不出来
    （截对了地方）。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(ANSWER_ONE, row={"body_text": "好"}, vector=[0.1])
    before = sorted((p.name, p.stat().st_size) for p in root.iterdir() if p.is_file())
    with pytest.raises(RuntimeError, match=f"_fail_after='{stage}'") as caught:
        s.put(ANSWER_TWO, row={"body_text": "坏"}, vector=[0.2], _fail_after=stage)
    written = _assert_wrote_before_failing(s, caught, stage)
    assert f"answer{ROW_SUFFIX}" in written, (
        f"行投影那一段没写下去：{written}")
    assert s.orphan_tail_bytes() == 0, "回滚之后盘上还有没提交的字节"
    assert sorted((p.name, p.stat().st_size) for p in root.iterdir()
                  if p.is_file()) == before, "文件长度没有回到提交点"
    assert s.get_row(ANSWER_TWO) is None and not s._has_vector(ANSWER_TWO)
    assert s.get_row(ANSWER_ONE) is not None, "回滚把上一条提交过的一起截了"
    assert s.get_vector(ANSWER_ONE) == pytest.approx([0.1])
    assert s.verify().ok, f"回滚之后库不干净：{s.verify()}"
    s.close()


def test_a_commit_that_fails_leaves_no_trace_either(store, monkeypatch):
    """**提交点自己失败**（`os.replace` 抛）⇒ 与前两个时刻同一条裁定：不许留痕迹。

    三个时刻是同一件事的三次投递：进程内失败（`_fail_after`）、提交点失败
    （这一条）、进程被杀（kill 那条）。**缺少这一个时刻，"派生结构在提交之后才动"
    这句话就没有判据**——索引条目是**另一个文件**，提交点截不回它：一条指向
    "提交点里没有的行"的条目读起来是**越界**，不是少一行，比"读不到"难查得多。
    """
    store.put(ANSWER_ONE, row={"body_text": "一"}, vector=[0.1])
    real_replace = os.replace

    def boom(src, dst, *args, **kwargs):
        if str(dst).endswith(COMMIT_MANIFEST):
            raise OSError("注入：提交点换不过去")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="提交点换不过去"):
        store.put(ANSWER_TWO, row={"body_text": "二"}, vector=[0.2])
    monkeypatch.undo()
    assert store.get_row(ANSWER_TWO) is None, (
        "索引里留下了一条指向'提交点里没有的行'的条目（读它会越界，不是少一行）")
    assert not store._has_vector(ANSWER_TWO)
    assert store.orphan_tail_bytes() == 0
    assert not (store.path / "commit.json.tmp").exists(), "临时文件没清掉"
    assert store.verify().ok, f"提交失败之后留下了痕迹：{store.verify()}"
    assert store.get_row(ANSWER_ONE) is not None
    store.put(ANSWER_TWO, row={"body_text": "二"}, vector=[0.2])
    assert store.get_row(ANSWER_TWO)["body_text"] == "二" and store.verify().ok



def test_a_failed_put_does_not_resurrect_a_row_deleted_earlier(tmp_path):
    """回滚要丢掉内存里的段对象，但**不许丢掉进程内墓碑**。

    丢掉墓碑的后果不是报错，是"同一个身份写第二遍"里被下掉的旧行**活回来**，
    而 `verify()` 会把那件自己造出来的事报成缺口（主键索引 1 条、活行 2 条）。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(ANSWER_ONE, row={"body_text": "改之前"}, vector=[0.1])
    s.put(ANSWER_ONE, row={"body_text": "改过"}, vector=[0.2])
    with pytest.raises(RuntimeError):
        s.put(ANSWER_TWO, row={"body_text": "坏的"}, vector=[0.3], _fail_after="row")
    report = s.verify()
    assert report.ok and report.structural == (), f"失败的回滚把墓碑弄丢了：{report}"
    assert s.get_row(ANSWER_ONE)["body_text"] == "改过"
    s.close()


# ================================================================ 边：两个方向 + 节点映射

def test_an_edge_commit_makes_both_directions_visible_at_once(store):
    """边是一次提交：**出邻接与入邻接同时可见**，不会只看到一半。

    半可见的后果是"顺着关注找得到他，逆着找不到"——而那种不对称看起来
    像数据本身如此，不像 bug。
    """
    store.put(A_USER, row={"name": "A"})
    store.put(B_USER, row={"name": "B"})
    store.put_edge("follow", "a" * 32, "b" * 32)
    assert B_USER in store.out_neighbors(A_USER)
    assert A_USER in store.in_neighbors(B_USER)
    assert store.out_neighbors(B_USER) == [] and store.in_neighbors(A_USER) == []
    assert store.edge_count("follow") == 1


def test_a_node_is_assigned_once_and_survives_a_reopen(tmp_path):
    """spec §5.3.1：`node_id` 从 0 递增，**分配后跨重开都不变**。"""
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(A_USER, row={"name": "A"})
    s.put(B_USER, row={"name": "B"})
    s.put(C_USER, row={"name": "C"})
    s.put_edge("follow", "a" * 32, "b" * 32)
    s.put_edge("follow", "b" * 32, "c" * 32)
    assert (s.node_of(A_USER), s.node_of(B_USER), s.node_of(C_USER)) == (0, 1, 2)
    assert s.key_of(0) == A_USER and s.key_of(2) == C_USER
    assert s.nodes_next == 3 and s.node_count() == 3
    s.fsync()
    s.close()

    again = MultiModelStore(root)
    assert (again.node_of(A_USER), again.node_of(C_USER)) == (0, 2)
    assert again.nodes_next == 3, "节点号是分配后永不变的，不是每次打开重排"
    assert [again.key_of(again.node_of(key)) for key in (A_USER, B_USER, C_USER)] == [
        A_USER, B_USER, C_USER], "key_of(node_of(k)) 必须回到 k（spec §5.3.1 的反向）"
    assert again.out_neighbors(A_USER) == [B_USER]
    assert again.in_neighbors(B_USER) == [A_USER]
    again.close()


def test_putting_the_same_edge_twice_changes_nothing(store):
    """真数据里 `follows` 的主键就是 `(follower_id, followee_id)`：重复导入是常态。

    无条件追加会让**边数涨**，而查询结果看起来只是"多了一条边"。
    """
    store.put(A_USER, row={"name": "A"})
    store.put(B_USER, row={"name": "B"})
    first = store.put_edge("follow", "a" * 32, "b" * 32)
    second = store.put_edge("follow", A_USER, B_USER)
    assert first == second == 0
    assert store.edge_count("follow") == 1
    assert store.node_count() == 2, "重复的边不该分配新节点号"
    assert store.verify().ok


def test_verify_stops_reporting_node_once_the_mapping_lands(store):
    """`node` 从 `unverified` 里消失的**那一刻**就是映射段落地的时刻。

    接上来的图段（`attach_graph_segment`）**不能**让 `node` 消失：用的是别人的
    节点号空间（Task 8 那条用例钉着这一头）。本库自己的边段不一样（见下）。
    """
    store.put(A_USER, row={"name": "A"})
    store.put(B_USER, row={"name": "B"})
    store.put_edge("follow", A_USER, B_USER)
    report = store.verify()
    assert "node" not in report.unverified, (
        f"nodes 映射段已经在盘上了，却还说图投影『未验』：{report.unverified}")
    assert report.unverified == (VECTOR_PROJECTION,), (
        "这个库一条向量都没有 ⇒ vector 仍然要说出来（两句话必须分得开）")
    assert report.gaps == () and report.ok
    assert report.hits(GRAPH_PROJECTION) == 1, (
        "正面读数：图投影真的答过话（`follow:(a,b)` 那一条）")
    assert report.checked == 3
    assert store.projections == (ROW_PROJECTION, GRAPH_PROJECTION)
    assert "nodes 映射段" not in str(report)


def test_the_node_mapping_is_what_makes_an_edge_reachable(store):
    """**实体级的图投影判据**（spec §5.3.1 的"反向也要有"）。

    注入：把 `nodes.map` 里那个用户的行删掉（并同步提交点）——于是边段里那条边
    的端点**回不到身份**。查询拿到的会是一串整数，而那种错在查询上完全看不出来。
    """
    store.put(A_USER, row={"name": "A"})
    store.put(B_USER, row={"name": "B"})
    store.put_edge("follow", A_USER, B_USER)
    assert store.verify().ok
    store.close()

    # 绕过对象改盘：删掉第二行（B 的节点号），并把提交点改到新的字节数
    path = store.path / NODE_FILE
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    path.write_text("\n".join(lines[:1]) + "\n", encoding="utf-8")
    _retarget(store, NODE_FILE, path.stat().st_size)

    again = MultiModelStore(store.path)
    report = again.verify()
    assert not report.ok
    assert any("follow" in line and "节点 1" in line for line in report.structural), (
        f"边段用了映射里没有的节点号，必须被点名：{report.structural}")
    with pytest.raises(ValueError, match="不在 nodes.map 里"):
        again.out_neighbors(A_USER)          # 端点回不到身份 ⇒ 当场报，**不静默给个空表**
    again.close()


def test_a_duplicated_node_number_is_reported_instead_of_being_swallowed(store):
    """一个节点号只能属于一个身份（分配后永不变）。重复 ⇒ 报出来，**不抛**。

    抛出去的话，一个坏映射会让整个库打不开，而它本来只该让那一条实体被点名。
    """
    store.put(A_USER, row={"name": "A"})
    store.put(B_USER, row={"name": "B"})
    store.put_edge("follow", A_USER, B_USER)
    store.close()
    path = store.path / NODE_FILE
    path.write_text(path.read_text(encoding="utf-8")
                    + json.dumps({"node": 0, "kind": "user", "src_id": "c" * 32}) + "\n",
                    encoding="utf-8")
    _retarget(store, NODE_FILE, path.stat().st_size)

    again = MultiModelStore(store.path)
    report = again.verify()
    assert not report.ok
    assert any("节点号 0 出现了两次" in line for line in report.structural), report.structural
    assert len(report.structural) == 1, (
        "只该报这一条：`_edge_readings` 里那条边的两个端点都还在映射里（0 与 1）")
    again.close()


# ================================================================ 进程内失败：边与节点

@pytest.mark.parametrize("stage", ["node", "edge"])
def test_a_failed_edge_commit_leaves_neither_direction_nor_a_node(tmp_path, stage):
    """边的提交跨**两个文件**（`nodes.map` 与 `follow.edges`），失败时两边都要回去。"""
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(A_USER, row={"name": "A"})
    s.put(B_USER, row={"name": "B"})
    with pytest.raises(RuntimeError, match=f"_fail_after='{stage}'") as caught:
        s.put_edge("follow", A_USER, B_USER, _fail_after=stage)
    written = _assert_wrote_before_failing(s, caught, stage)
    assert NODE_FILE in written, f"节点映射那一段没写下去：{written}"
    assert s.orphan_tail_bytes() == 0
    assert s.edge_count("follow") == 0
    assert s.node_of(A_USER) is None and s.node_of(B_USER) is None
    assert s.nodes_next == 0, "失败的那一次不该把节点号推进"
    assert s.out_neighbors(A_USER) == [] and s.in_neighbors(B_USER) == []
    assert s.verify().ok, f"回滚之后库不干净：{s.verify()}"
    s.close()


# ================================================================ 真进程 kill

def _child_body() -> str:
    """子进程脚本。**根目录、`src` 路径、阶段都从 argv 拿**——不用 f-string 拼代码。

    `STAGE` 三选一：

    - `before`：写完第二条的三个投影、**在提交之前**停住
    - `after`：`put` **完全返回**（提交点已换、post-commit 索引已写、再 fsync）之后
      写一个 `COMMITTED` **就绪文件**，然后停住
    - `edge`：写完第二条边与它的节点号、在提交之前停住

    停住之前先把**当时的字节数**写进 `sizes`：父进程要靠它算出"被丢掉的是
    哪些字节、各有几个"，那才是"回滚真的发生了"的读数。⚠️ `sizes` **不是** kill
    信号：它在第二笔 `put` **之前**写，而 `commit.json` 的长度在 post-commit 的
    `_apply_row_work()` **之前**就已经更新——拿它们当信号会 kill 在"提交完了、
    索引还没写"的窗口里（K12）。`after` 阶段因此多写一个 `COMMITTED`。
    """
    return textwrap.dedent(
        '''
        import json, sys, time
        from pathlib import Path

        sys.path.insert(0, sys.argv[1])
        from sentidb.identity import EntityKey
        from sentidb.multimodel import MultiModelStore

        ROOT = Path(sys.argv[2])
        STAGE = sys.argv[3]
        # ⚠️ **两份版本账也算"这一笔写下的投影"**（spec-1 §6.2）：它们在提交之前落盘、
        # 在不进提交点时属于孤儿尾巴 ⇒ 必须一起被 `_recover` 报出来。只列三个投影的话，
        # `recovered_tails` 会多出 ("versions.log", 17) 而期望集里没有它（T-c 打红过）。
        # `commits.log` 同理（T-e，spec-1 §6.3）：它在 `_before_commit()` 里、提交之前
        # 写那 16 B ⇒ 被 kill 时同样是一条孤儿尾巴，必须一起算进来。
        VERSIONS = ["versions.log", "versions-by-key.tsv"]
        COMMITS = ["commits.log"]
        NAMES = {"before": ["answer.rows", "vectors.seg", "vectors.ids"] + VERSIONS + COMMITS,
                 "after": ["answer.rows", "vectors.seg", "vectors.ids"],
                 "first": ["answer.rows", "vectors.seg", "vectors.ids"] + VERSIONS + COMMITS,
                 "edge": ["nodes.map", "follow.edges"] + COMMITS}[STAGE]

        def sizes():
            return {name: (ROOT / name).stat().st_size
                    for name in NAMES if (ROOT / name).is_file()}

        s = MultiModelStore(ROOT)
        s.create()
        if STAGE == "edge":
            s.put(EntityKey("user", "a" * 32), row={"name": "A"})
            s.put(EntityKey("user", "b" * 32), row={"name": "B"})
            s.put_edge("follow", "a" * 32, "b" * 32)          # 这一条是**提交过的**
            s.fsync()
            (ROOT / "sizes").write_text(json.dumps(sizes()))
            s.put_edge("follow", "c" * 32, "d" * 32,
                       _pause_before_commit=True)             # 这一条停在提交之前
        elif STAGE == "first":
            # **建库之后的第一笔**：这一刻提交点里还是空的
            (ROOT / "sizes").write_text(json.dumps(sizes()))
            s.put(EntityKey("answer", 1), row={"body_text": "第一笔"}, vector=[0.1],
                  _pause_before_commit=True)
        else:
            first_row = s.put(EntityKey("answer", 1), row={"body_text": "先提交的"},
                              vector=[0.1])
            s.fsync()
            (ROOT / "sizes").write_text(json.dumps(sizes()))
            if STAGE == "before":
                s.put(EntityKey("answer", 2), row={"body_text": "第二条"}, vector=[0.2],
                      _pause_before_commit=True)
            else:
                second_row = s.put(EntityKey("answer", 2), row={"body_text": "第二条"},
                                   vector=[0.2])
                # `put` 返回 ⇒ 提交点已换（`_commit_atomically()` 里落了盘）**且**
                # post-commit 的索引也写完了（`_apply_row_work()` 在 `_after_commit()`
                # 之前）。再 fsync 一次，然后才写 **kill 就绪信号**——父进程只在
                # 它内容完整时才动手，这样 `get_row`（走主键索引）不会撞上半写的索引。
                s.fsync()
                ready = {"head": s.head, "next_seq": s.next_seq,
                         "row_ids": [first_row, second_row],
                         "answer_rows": s.rows_in("answer"),
                         "sizes": sizes()}
                (ROOT / "COMMITTED").write_text(json.dumps(ready))
        time.sleep(300)
        ''')


def _spawn(root, stage):
    return subprocess.Popen([sys.executable, "-c", _child_body(), SRC, str(root), stage])


def _wait(predicate, *, timeout=60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _committed_state(root):
    """子进程的 **kill 就绪信号**：`COMMITTED` 存在且**内容完整**才算数。

    为什么不能拿 `sizes` 或 `commit.json` 当信号（K12 实测复现）：`sizes` 写在第二笔
    `put` **之前**；而 `commit.json` 的长度在 `_commit_atomically()` 之后、post-commit
    的 `_apply_row_work()`（索引）**之前**就已经更新 ⇒ 在"提交完了、索引还没写"的窗口
    里 kill 会留下**数据全在、主键索引少一条**的库：`all_rows` 看到 2 条、
    `recovered_tails == []`、`orphan_tail_bytes() == 0`，但 `get_row`（走主键索引）
    返回 `None`，`verify().gaps` 报 `index:src_id`。这种"有时红"会把真回归藏起来，
    所以信号必须是子进程在 `put` 完全返回并再 fsync 之后写的 `COMMITTED`。
    """
    path = root / "COMMITTED"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None                      # 还在写：下一次轮询再读（**不许**读半份就 kill）
    keys = ("head", "next_seq", "row_ids", "answer_rows", "sizes")
    if not isinstance(payload, dict) or any(key not in payload for key in keys):
        return None
    return payload


def _kill(popen):
    """**真进程 kill**（`TerminateProcess`／`SIGKILL`）：没有 `finally`、没有 atexit。

    动手之前先确认它**还活着**：一个自己退出的子进程与一个被杀的进程，在盘上留下的
    东西可能一样，而"被杀"才是这条用例要模拟的那件事。
    """
    assert popen.poll() is None, f"子进程自己退出了（退出码 {popen.returncode}）——没等到 kill"
    popen.kill()
    popen.wait(timeout=20)


def _grown(root, before):
    """父进程**杀之前**亲眼看到的那些"超出提交点"的字节。"""
    found = {}
    for name, size in before.items():
        now = (root / name).stat().st_size
        if now > size:
            found[name] = now - size
    return found


def _torn_files(root, before):
    return {name: (root / name).stat().st_size for name in before
            if (root / name).stat().st_size > before[name]}


def test_a_real_process_kill_leaves_either_all_or_nothing(tmp_path):
    """**真进程 kill**（不是 monkeypatch 异常）⇒ 三投影全在或全不在。

    这一条比计划原文那一条多了三件事（原文那一条**四个错实现都能过**，见 G112）：

    1. 杀之前轮询两类条件（字节长出来了 **且** `commit.json` 还说旧的提交点）——
       子进程真的走到"写完了、还没提交"那一刻才动手；
    2. 断 `_has_vector(第二条)`：只断 `get_row(...) is None` 的话，一个"写了行但
       没写向量"的实现照样绿（行在盘上，只是索引没它）；
    3. 断 `recovered_tails` 与**杀之前看到的字节数逐个相等**：证实这些字节真的
       写到过盘上、又真的被丢掉了。
    """
    root = tmp_path / "mm"
    popen = _spawn(root, "before")
    try:
        assert _wait(lambda: (root / "sizes").is_file()), "子进程没写出 sizes"
        before = json.loads((root / "sizes").read_text())
        assert _wait(lambda: all(
            (root / name).stat().st_size > size for name, size in before.items())), (
            "子进程没把第二条的三个投影写到盘上——那条 kill 判据就没意义了")
        assert _wait(lambda: all(
            json.loads((root / COMMIT_MANIFEST).read_text())["lengths"].get(name) == size
            for name, size in before.items())), (
            "提交点已经变了：子进程在写完三条投影**之前**就提交了（或者根本没停在提交前）")
        torn = _grown(root, before)
        _kill(popen)
    finally:
        if popen.poll() is None:
            popen.kill()
            popen.wait(timeout=20)

    assert set(torn) == set(before), f"有一条投影没长大：{torn}"
    assert all(count > 0 for count in torn.values())

    again = MultiModelStore(root)
    try:
        assert again.get_row(ANSWER_ONE) is not None, "已提交的那条不见了"
        assert again.get_vector(ANSWER_ONE) == pytest.approx([0.1])
        assert again.get_row(ANSWER_TWO) is None, "没提交的那条却在了"
        assert again._has_vector(ANSWER_TWO) is False, "行没了，向量却还在"
        assert again.verify().ok, f"kill 之后留下了半条：{again.verify()}"
        assert again.verify().fully_verified, (
            "这个库有向量投影（第一条提交过），不该再说『未验』")
        assert dict(again.recovered_tails) == torn, (
            f"丢掉的字节与杀之前看到的对不上：{again.recovered_tails} vs {torn}")
        assert again.orphan_tail_bytes() == 0
    finally:
        again.close()


def test_a_real_process_kill_after_the_commit_leaves_all_three_projections(tmp_path):
    """**另一个方向**：崩在提交**之后** ⇒ 该实体三个投影**全在**。

    只有前半条（崩在提交前 ⇒ 全不在）的话，一个"永远不提交、什么都不留"的实现
    会把那条用例全绿地过掉。

    ## kill 信号必须晚于 `_apply_row_work()`（K12）

    这条用例原来等 `commit.json` 的长度等于当前文件大小就 kill。那个条件在
    `_commit_atomically()` 之后、post-commit 的 `_apply_row_work()`（索引）**之前**
    就已经成立 ⇒ 有时 kill 在"提交完了、索引还没写"的窗口里：数据全在
    （`all_rows` 2 条、`recovered_tails == []`），但 `get_row` 走主键索引 ⇒ 返回
    `None`（实测：`verify().gaps` 报 `index:src_id`）。持久性路径上"有时红"是
    净负债——将来真回归会被当成"又抖了一下"。现在子进程在 `put` 完全返回并再
    fsync 之后写 `COMMITTED` 就绪文件，父进程只在**它内容完整**时才 kill；
    `sizes` 仍写，但只作诊断、不作信号。
    """
    root = tmp_path / "mm"
    popen = _spawn(root, "after")
    try:
        assert _wait(lambda: (root / "sizes").is_file()), "子进程没写出 sizes"
        before = json.loads((root / "sizes").read_text())
        assert _wait(lambda: _committed_state(root) is not None), (
            "子进程没写出完整的 COMMITTED 就绪文件（内容不完整 = 还在写，不许 kill）")
        committed = _committed_state(root)
        assert all((root / name).stat().st_size > size
                   for name, size in before.items()), (
            "COMMITTED 出现时，第二笔的三个投影必须已经比 sizes 长")
        assert set(committed["row_ids"]) == {0, 1}, committed["row_ids"]
        _kill(popen)
    finally:
        if popen.poll() is None:
            popen.kill()
            popen.wait(timeout=20)

    # **信号之后盘上不许再变**：这一条把"信号早了"与"数据丢了"分开
    for name, size in committed["sizes"].items():
        assert (root / name).stat().st_size == size, (
            f"kill 之后 {name} 的大小与 COMMITTED 记的不一致——就绪信号不成立")

    again = MultiModelStore(root)
    try:
        # **信号一致性**：重开后的状态必须就是 COMMITTED 记下的那一刻；不一致 ⇒
        # 失败信息直接指向"kill 早了"，而不是"数据丢了"
        assert again.head == committed["head"], (
            f"重开后的 head={again.head}，COMMITTED 记的是 {committed['head']}"
            f"——kill 信号早于提交")
        assert again.next_seq == committed["next_seq"], (
            f"重开后的 next_seq={again.next_seq}，COMMITTED 记的是 "
            f"{committed['next_seq']}")
        assert again.rows_in("answer") == committed["answer_rows"], (
            f"重开后的 answer 行数 {again.rows_in('answer')} ≠ COMMITTED 记的 "
            f"{committed['answer_rows']}")
        for row_id in committed["row_ids"]:
            assert again.read_raw("answer", row_id), (
                f"COMMITTED 里记的行 {row_id} 在重开后的库读不到——kill 信号早了")
        assert again.get_row(ANSWER_TWO) is not None, "提交过的第二条不见了"
        assert again.get_row(ANSWER_TWO)["body_text"] == "第二条"
        assert again.get_vector(ANSWER_TWO) == pytest.approx([0.2])
        assert again.verify().ok and again.verify().fully_verified, again.verify()
        assert again.recovered_tails == [], (
            "提交过的字节不该被当成孤儿尾巴丢掉")
        assert again.orphan_tail_bytes() == 0
    finally:
        again.close()


def test_a_real_process_kill_during_the_first_ever_put_commits_nothing(tmp_path):
    """**建库之后的第一笔**被杀：库里一条实体都不该有。

    这一条钉的是 `create()` 那一刻落下的**空提交点**：没有它，这个目录在下次打开时
    会被当成"没有提交点的老库"，而老库的读法是**盘上的字节一律认账**——于是那半条
    从没提交过的实体就变成了"提交过的"。判据是 `verify().checked == 0`：
    **没提交的东西不算一条实体**（不是"读不出来"，是"不在这里"）。
    """
    root = tmp_path / "mm"
    popen = _spawn(root, "first")
    try:
        assert _wait(lambda: (root / "sizes").is_file()), "子进程没写出 sizes"
        before = json.loads((root / "sizes").read_text())
        assert before == {}, "第一笔之前不该有任何提交过的字节"
        names = ["answer.rows", "vectors.seg", "vectors.ids",
                 "versions.log", "versions-by-key.tsv", "commits.log"]
        assert _wait(lambda: all((root / name).is_file() and (root / name).stat().st_size > 0
                                 for name in names)), "子进程没把第一笔写到盘上"
        assert _wait(lambda: json.loads((root / COMMIT_MANIFEST).read_text())["lengths"] == {}), (
            "提交点里已经有东西了：子进程没停在提交之前")
        torn = {name: (root / name).stat().st_size for name in names}
        _kill(popen)
    finally:
        if popen.poll() is None:
            popen.kill()
            popen.wait(timeout=20)

    again = MultiModelStore(root)
    try:
        assert again.verify().checked == 0, (
            f"没提交过的实体被当成了实体：{again.verify()}")
        assert again.get_row(ANSWER_ONE) is None and not again._has_vector(ANSWER_ONE)
        assert again.verify().ok and again.recovered_tails
        assert dict(again.recovered_tails) == torn, again.recovered_tails
        assert again.orphan_tail_bytes() == 0
    finally:
        again.close()


def test_a_real_process_kill_keeps_the_committed_edge_and_drops_the_half_one(tmp_path):
    """边也一样：**已提交的那条边两个方向都在**，没提交的那条连节点号都不该留。

    这一条同时钉住"节点映射与边记录在同一个提交点里"：只提交边记录（或只提交
    节点号）的实现，会让 `nodes_next` 与边段对不上，`verify()` 当场报出来。
    """
    root = tmp_path / "mm"
    popen = _spawn(root, "edge")
    try:
        assert _wait(lambda: (root / "sizes").is_file()), "子进程没写出 sizes"
        before = json.loads((root / "sizes").read_text())
        assert _wait(lambda: all(
            (root / name).stat().st_size > size for name, size in before.items())), (
            "子进程没把第二条边与它的节点号写到盘上")
        assert _wait(lambda: all(
            json.loads((root / COMMIT_MANIFEST).read_text())["lengths"].get(name) == size
            for name, size in before.items())), "提交点已经变了：子进程没停在提交之前"
        torn = _grown(root, before)
        _kill(popen)
    finally:
        if popen.poll() is None:
            popen.kill()
            popen.wait(timeout=20)

    assert set(torn) == set(before), f"有一条投影没长大：{torn}"

    again = MultiModelStore(root)
    try:
        assert again.edge_count("follow") == 1, "已提交的那条边不见了"
        assert again.out_neighbors(A_USER) == [B_USER]
        assert again.in_neighbors(B_USER) == [A_USER]
        assert again.node_of(C_USER) is None and again.node_of(D_USER) is None, (
            "没提交的那条边的端点不该有节点号")
        assert again.nodes_next == 2, "节点号只该推进到已提交的那两个"
        assert again.out_neighbors(C_USER) == []
        assert again.verify().ok, f"kill 之后留下了半条边：{again.verify()}"
        assert again.projections == (ROW_PROJECTION, GRAPH_PROJECTION), (
            "重开之后图投影必须**接回来**：不接的话 `verify()` 一条边都不看，"
            "而报告上看起来是『验过了、没问题』（静默的那一类）")
        assert again.verify().hits(GRAPH_PROJECTION) == 1, (
            "正面读数：那条已提交的边真的被图投影答过话")
        assert dict(again.recovered_tails) == torn, again.recovered_tails
    finally:
        again.close()


# ================================================================ 提交点本身

def test_orphan_tail_bytes_counts_what_is_not_committed_yet(store):
    """`orphan_tail_bytes()` 是"提交点说了算"的直接读数。

    绕过对象往文件尾加字节（模拟外部干预/硬崩残留）之后：那些字节**不算提交过的**，
    读数要涨；而下一次写事务开头会把它们**截掉**——所以它们永远进不了任何一次提交。

    "截掉了"必须断成**那些字节不在文件里**：只断 `orphan_tail_bytes() == 0` 是不够的，
    一次成功的提交会把尾巴连同新行一起算进提交点，那个读数**照样是 0**
    ——一个从不截尾巴的实现也能过（这条判据第一版就是这么写的，见 G112）。
    """
    store.put(ANSWER_ONE, row={"body_text": "一"}, vector=[0.1])
    assert store.orphan_tail_bytes() == 0
    junk = b"this-is-not-a-row"
    with open(store.path / f"answer{ROW_SUFFIX}", "ab") as handle:
        handle.write(junk)
    assert store.orphan_tail_bytes() == len(junk)
    store.put(ANSWER_TWO, row={"body_text": "二"}, vector=[0.2])
    assert store.orphan_tail_bytes() == 0
    assert junk not in (store.path / f"answer{ROW_SUFFIX}").read_bytes(), (
        "孤儿尾巴还留在文件里——下一次写会把它当成提交过的一部分")
    assert store.get_row(ANSWER_TWO) is not None and store.verify().ok
    assert store.get_row(ANSWER_ONE) is not None, "截尾巴不该带走提交过的行"


def test_the_commit_manifest_is_the_only_place_lengths_come_from(store):
    """提交点的形状：一次写之后的 `lengths` 与盘上的字节数逐条相等。

    它同时钉住"哪些文件在提交点里"：B+ 树索引**不在**（派生结构，能从行段重建），
    加进去的话每一次写都会变成一次"索引与数据一起换"的整库提交。
    """
    store.put(ANSWER_ONE, row={"body_text": "一"}, vector=[0.1, 0.2, 0.3])
    payload = json.loads((store.path / COMMIT_MANIFEST).read_text())
    # **v2**（T-e 翻版）：`format_version` 是"旧代码据此拒绝打开"的唯一开关
    # ——`committed_rows` 少一格不报错，死行表搬到新段之后旧代码只会**静默复活**。
    assert payload["format_version"] == 2
    assert payload["vector_dim"] == 3
    assert "vector_dead" not in payload, (
        "提交点不再记死行表（死行去 `vector_dead.log`，spec-1 §4.2）")
    assert "vector_dead.log" not in payload["lengths"], (
        "这条夹具只写了一条向量、没有死行 ⇒ 死行段可以不建")
    for name, size in payload["lengths"].items():
        assert (store.path / name).stat().st_size == size, name
    assert f"answer{ROW_SUFFIX}" in payload["lengths"]
    assert VECTOR_FILE in payload["lengths"] and VECTOR_IDS in payload["lengths"]
    assert not any(str(name).endswith(".btree") for name in payload["lengths"]), (
        "索引是派生结构，不该进提交点")
    assert not (store.path / "commit.json.tmp").exists(), "临时文件没有清掉"


def test_a_vector_identity_line_without_a_live_row_is_reported(tmp_path):
    """I-IDS 同形的那条读数：`vectors.ids` 的行数 × `dim×4` 必须等于 `vectors.seg` 的字节数。

    注入：把最后一行身份删掉（并同步提交点），**然后重开**——注入是"盘上的状态"，
    一个还开着、内存里揣着旧提交点的对象当然看不到它（这正是提交点的意思）。
    两个字段会同时说话，而它们回答的是**两个不同的问题**：`gaps` 说"哪一条实体缺哪个
    投影"（answer:2 的向量行没人认领），`structural` 说的是**文件级**的事实（`.seg` 里
    有一行谁都不认领的向量）。后一条在"`.seg` 比 `.ids` 长"这个方向上**是唯一的
    探测器**——那个孤儿行不属于任何一条实体，实体级的缺口说不到它。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(ANSWER_ONE, row={"body_text": "一"}, vector=[0.1, 0.2])
    s.put(ANSWER_TWO, row={"body_text": "二"}, vector=[0.3, 0.4])
    assert s.verify().ok
    s.close()
    path = root / VECTOR_IDS
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    _retarget(root, VECTOR_IDS, path.stat().st_size)
    again = MultiModelStore(root)
    report = again.verify()
    assert not report.ok
    assert report.gaps == (Gap(ANSWER_TWO, ("vector",)),), report.gaps
    assert any("对不上时，第 N 行取到的是别人的向量" in line for line in report.structural), (
        report.structural)
    again.close()


def test_a_file_shorter_than_the_commit_point_is_reported_not_silently_accepted(tmp_path):
    """**短于提交点**与"孤儿尾巴"是两件事：一个是丢数据，一个是崩在提交前。

    孤儿尾巴截掉之后库照样 ok（那是**正确的恢复**）；少了字节不能装作没少。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(ANSWER_ONE, row={"body_text": "一"}, vector=[0.1, 0.2])
    s.fsync()
    s.close()
    path = root / VECTOR_FILE
    os.truncate(path, path.stat().st_size - 4)
    again = MultiModelStore(root)
    assert again.recovered_tails == []
    assert dict(again.recovered_short) == {VECTOR_FILE: 4}
    report = again.verify()
    assert not report.ok
    assert any(VECTOR_FILE in line and "提交过的字节不见了" in line
               for line in report.structural), report.structural
    again.close()


def test_a_store_with_traces_but_no_commit_point_is_refused(tmp_path):
    """**有库痕迹、没有提交点** ⇒ `UnsupportedFormat` + 重建命令（D-10 把"认账"反过来了）。

    改之前这里是"盘上的字节一律认账"。那条读法在时间性上加不起来：真 v0 的向量身份行
    没有 `born_seq`，而"缺的键当 0"会让 `AS OF 0 == 默认读` 恒真——**所有老向量都成了
    版本化之前就有的**，那条判据再也红不了。所以旧库**拒绝静默打开**（spec-1 §3.4）：
    不是"永久拒绝"，是"不许猜"，报错里给出重建命令。

    **报错不能说"它就是 v0"**：判据只有"有痕迹、没有提交点"，而 `create()` 先写
    `schema.json` 再落提交点 ⇒ 崩在两步之间就是一个"有 schema、无提交、零向量"的
    **半成品**。能说的只有"没有提交点 ⇒ 无法判断它是什么版本"，并把两条出路都列出来。
    重建命令的占位符只能是**新的空目录**：`--keep` 指向已存在的目录会先整棵删掉。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(ANSWER_ONE, row={"body_text": "一"}, vector=[0.1])
    s.close()
    (root / COMMIT_MANIFEST).unlink()                 # 手工退回"没有提交点"的时代
    with pytest.raises(UnsupportedFormat) as caught:
        MultiModelStore(root)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text, text
    assert "格式版本不认识" in text, text
    assert "无法判断它是什么版本" in text, text
    assert "半成品" in text and "真 v0" in text, text
    assert "重建" in text, text
    assert "<新的空目录>" in text, text
    assert "<库目录>" not in text, text


def test_an_empty_directory_is_not_mistaken_for_a_v0_library(tmp_path):
    """**v0 的分界是"空目录 vs 有痕迹却没有提交点"**：空目录必须照旧可构造、可 `create()`。

    与 `tests/test_vector_ids.py` 里那条同名判据互补：那条测"新建得出来"，这条钉住
    "这条闸门没有把唯一合法的建库路径一起关掉"——`__init__` 无条件调 `_load_commit()`，
    而 `create()` 是实例方法 ⇒ 无条件拒绝会让**没有任何人能建出第一个库**。
    """
    root = tmp_path / "empty"
    store = MultiModelStore(root)                     # 不许抛
    try:
        store.create()
        assert (root / COMMIT_MANIFEST).is_file(), "create() 该落一个空提交点"
    finally:
        store.close()


def test_a_broken_commit_point_is_refused_instead_of_guessed(tmp_path):
    """提交点读不懂时**当场报错**：猜错的代价是"提交点指向错误的字节"。

    ⚠️ 第二半的夹具**必须是 v2 的形状**（T-e 翻版之后）：`format_version: 1` 会在
    版本门就先炸（"格式版本不认识"），那句 `必须是 ≥0 的整数` 永远到不了——红在错的
    地方比不红更难查。`next_seq` / `head` 也必须补上：v2 缺这两个键会先报"缺 next_seq"。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.close()
    (root / COMMIT_MANIFEST).write_text('{"format_version": 99}', encoding="utf-8")
    with pytest.raises(ValueError, match="格式版本不认识"):
        MultiModelStore(root)
    (root / COMMIT_MANIFEST).write_text(
        '{"format_version": 2, "next_seq": 1, "head": 0, "lengths": {"x.rows": -1}}',
        encoding="utf-8")
    with pytest.raises(ValueError, match="必须是 ≥0 的整数"):
        MultiModelStore(root)


# ================================================================ 接口的形状

def test_put_refuses_a_partial_entity(store):
    """**一次提交 = 一个实体及其全部投影**：少写一份就不叫一次提交。"""
    with pytest.raises(ValueError, match="行投影不能缺"):
        store.put(ANSWER_ONE, vector=[0.1])
    with pytest.raises(ValueError, match="该有向量投影"):
        store.put(ANSWER_ONE, row={"body_text": "x"})
    with pytest.raises(ValueError, match="不可向量化"):
        store.put(A_USER, row={"name": "A"}, vector=[0.1])
    with pytest.raises(ValueError, match="请用 put_edge"):
        store.put(EntityKey("follow", (A_USER.src_id, B_USER.src_id)), row={})
    with pytest.raises(ValueError, match="不能是 None"):
        store.put(None, row={})
    with pytest.raises(ValueError, match="必须是 EntityKey"):
        store.put("answer:1", row={})
    with pytest.raises(ValueError, match="必须是 dict"):
        store.put(ANSWER_ONE, row=[1, 2], vector=[0.1])
    with pytest.raises(ValueError, match="分量只能是 int/float"):
        store.put(ANSWER_ONE, row={"body_text": "x"}, vector=[0.1, "0.2"])
    with pytest.raises(ValueError, match="分量只能是 int/float"):
        store.put(ANSWER_ONE, row={"body_text": "x"}, vector=[0.1, True])
    with pytest.raises(ValueError, match="必须是 list/tuple"):
        store.put(ANSWER_ONE, row={"body_text": "x"}, vector="0.1")
    with pytest.raises(ValueError, match="零维向量不是一个向量"):
        store.put(ANSWER_ONE, row={"body_text": "x"}, vector=[])
    assert store.orphan_tail_bytes() == 0 and store.verify().ok


def test_the_test_hooks_refuse_a_typo_instead_of_being_inert(store, monkeypatch):
    """钩子拼错会**静默地什么都不炸**——那样"这条用例杀掉了这个变异"就成了空话。

    把 `time.sleep` 换成不睡（`monkeypatch`）：这一条断的是**校验**，不是"真的停住
    300 秒"。一个把校验去掉的实现会一路睡下去（`_pause_before_commit=1` 是个真值），
    那会让"变异被杀"花掉五分钟——**判据不该靠挂五分钟才咬人**。
    """
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    with pytest.raises(ValueError, match="_fail_after 只能是 None 或 'row', 'vector'"):
        store.put(ANSWER_ONE, row={}, vector=[0.1], _fail_after="rows")
    with pytest.raises(ValueError, match="_pause_before_commit 必须是 True/False"):
        store.put(ANSWER_ONE, row={}, vector=[0.1], _pause_before_commit=1)
    # 第 5 个钩子（`_pause_after_flip`）也要当场校验：`1` 是个真值，漏掉这条校验
    # 的实现会照常停 300 秒（这里把 `sleep` 换掉正是为了不让判据靠挂起才咬人）。
    with pytest.raises(ValueError, match="_pause_after_flip 必须是 True/False"):
        store.put(ANSWER_ONE, row={}, vector=[0.1], _pause_after_flip=1)
    # 批路径的钩子由 `_check_batch_shape` 另验一次（同样是"先于任何写盘"）。
    with pytest.raises(ValueError, match="_pause_after_flip 必须是 True/False"):
        store.put_many([RowOp(ANSWER_ONE, {})], _pause_after_flip=1)
    with pytest.raises(ValueError, match="不能同时给"):
        store.put(ANSWER_ONE, row={}, vector=[0.1], _fail_after="row",
                  _pause_before_commit=True)
    with pytest.raises(ValueError, match="_fail_after 只能是 None 或 'node', 'edge'"):
        store.put_edge("follow", A_USER, B_USER, _fail_after="nodes")
    assert store.orphan_tail_bytes() == 0


def test_put_edge_refuses_an_endpoint_which_is_none_or_a_wrong_kind(store):
    with pytest.raises(ValueError, match="边的起点不能是 None"):
        store.put_edge("follow", None, B_USER)
    with pytest.raises(ValueError, match="边的终点必须是 EntityKey 或 user_id 字符串"):
        store.put_edge("follow", A_USER, 17)
    with pytest.raises(ValueError, match="必须是 user"):
        store.put_edge("follow", ANSWER_ONE, B_USER)
    with pytest.raises(ValueError, match="关系名不能是 None"):
        store.put_edge(None, A_USER, B_USER)
    with pytest.raises(ValueError, match="没注册的关系"):
        store.put_edge("likes", A_USER, B_USER)
    with pytest.raises(ValueError, match="node_of 的 key 不能是 None"):
        store.node_of(None)
    with pytest.raises(ValueError, match="key_of 的节点号不能是 None"):
        store.key_of(None)
    with pytest.raises(ValueError, match="必须是非空字符串"):
        store._edge_kind("")
    with pytest.raises(ValueError, match="没注册的关系"):
        store.out_neighbors(A_USER, relation="likes")
    with pytest.raises(ValueError, match="没注册的关系"):
        store.seal_graph("likes")
    assert store.orphan_tail_bytes() == 0


def test_a_duplicated_live_vector_row_is_reported(tmp_path):
    """I-MODEL 的"恰好一行"在**盘上**也要成立（不只是写路径自己保证）。

    注入：给同一个身份再追加一行身份表 + 一条向量（并把两个长度都算进提交点），
    于是行数与字节数**对得上**（那条 I-IDS 读数不说话），只有"同一个身份两行"能抓它。
    `contains()` 对这种库照样回答"有"——所以只断 `gaps` 是抓不到的。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(ANSWER_ONE, row={"body_text": "一"}, vector=[0.1, 0.2])
    s.close()
    with open(root / VECTOR_FILE, "ab") as handle:
        handle.write(struct.pack("<2f", 0.3, 0.4))
    with open(root / VECTOR_IDS, "a", encoding="utf-8") as handle:
        # `born_seq` 是**必有**键（spec-1 §4.2）：这条用例要测的是"同一个身份两行活行"，
        # 不是字段集，所以按合法形状注入（`1` = 这个库已提交的唯一那个 `seq`）。
        handle.write(json.dumps({"kind": "answer", "src_id": 1, "born_seq": 1}) + "\n")
    _retarget(root, VECTOR_FILE, (root / VECTOR_FILE).stat().st_size)
    _retarget(root, VECTOR_IDS, (root / VECTOR_IDS).stat().st_size)

    again = MultiModelStore(root)
    report = again.verify()
    assert not report.ok and report.gaps == (), (
        "两行都在 ⇒ 没有实体级的缺口，只有文件级的那条读数")
    assert len(report.structural) == 1 and "有不止一行" in report.structural[0], (
        report.structural)
    again.close()


def test_a_zero_byte_index_file_left_by_a_crash_is_not_a_broken_tree(tmp_path):
    """崩在提交之前会在盘上留下一个 **0 字节的 `.btree`**（文件头还没落）。

    写路径在提交**之前**就要创建索引文件（自愈填充必须在新行落进段之前读行段），
    而 `BTreeFile` 的文件头是第一条条目写下去的时候才写的。所以恢复之后盘上可能
    有一个 0 字节的索引文件——它**不是半棵树**，它是"还没有这棵索引"：
    读路径退回全表扫（答案一模一样），写路径把它重建出来。

    不这样处理的话，一个刚恢复好的库会**打不开**（文件头读不出来）——
    而那正是"崩一下就坏"，正是本 Task 要消灭的那类状态。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put(ANSWER_ONE, row={"body_text": "一", "voteup_count": 7}, vector=[0.1])
    s.close()
    for name in ("idx-answer-src_id.btree", "idx-answer-voteup_count.btree"):
        (root / name).write_bytes(b"")            # 造出"创建了、内容还没写"的那一刻
    again = MultiModelStore(root)
    assert again.get_row(ANSWER_ONE)["body_text"] == "一", "主键索引没了 ⇒ 退回全表扫"
    assert [key for key, _row in again.scan_index("answer", "voteup_count", 0, 100)] == [
        ANSWER_ONE]
    assert again.verify().gaps == (
        Gap(ANSWER_ONE, ("index:src_id", "index:voteup_count")),), (
        "空索引 = 缺派生结构，要点名（不是静默当成有索引）")
    again.put(ANSWER_TWO, row={"body_text": "二", "voteup_count": 8}, vector=[0.2])
    assert again.verify().ok, "写路径必须把空索引重建出来"
    assert again.scan_index("answer", "voteup_count", 0, 100)[0][0] == ANSWER_ONE
    again.close()


def test_an_edge_segment_for_an_unregistered_relation_is_reported(store):
    """盘上有一个**没注册的关系段** ⇒ 报出来，既不静默、也不当成图接进校验。

    "盘上有东西我没认出来"与"盘上没有东西"不能长得一样：前者是一个要人来看的状态
    （谁写的？哪来的？），后者什么都不是。而**接进来**更糟——拿本库的 `nodes` 映射
    去量别人的节点号空间，只会得到一堆假缺口（G109 现象三那类）。
    """
    store.put(A_USER, row={"name": "A"})
    store.put(B_USER, row={"name": "B"})
    store.put_edge("follow", A_USER, B_USER)
    store.close()
    (store.path / f"likes{EDGE_SUFFIX}").write_bytes(struct.pack("<qqB", 0, 1, 0))
    _retarget(store, f"likes{EDGE_SUFFIX}", 17)

    again = MultiModelStore(store.path)
    assert again.unregistered_edges == [f"likes{EDGE_SUFFIX}"]
    assert "likes" not in again._graph_segs, "没注册的关系不许被当成图接进来"
    report = again.verify()
    assert not report.ok and report.gaps == ()
    assert any("likes" in line and "没在" in line for line in report.structural), (
        report.structural)
    assert again.edge_count("follow") == 1, "已注册的那个关系照旧"
    assert again.out_neighbors(A_USER) == [B_USER]
    again.close()


def test_sealing_an_empty_relation_does_not_invent_edges(store):
    """`seal_graph` 在**还没有边**的关系上：两份 CSR 正常落盘、条目数是 0。

    封存是"这一段不再变"的标记（线 3 的纪律），与"这一段有没有边"无关。
    """
    assert store.seal_graph("follow") == 0
    assert (store.path / f"follow{EDGE_SUFFIX}").is_file()
    assert (store.path / "follow.out").is_file() and (store.path / "follow.in").is_file()
    assert store.edge_count("follow") == 0
    assert store.verify().ok
    assert store.out_neighbors(A_USER) == []


def test_a_nested_write_transaction_is_refused(store):
    """一次只能有一笔写事务在飞：两笔交叉提交说不清"哪些字节算数"。

    直接造出那种状态（一笔没结束就开第二笔）：**没被调用的代码要有直接用例**，
    而这个哨兵只有从这一条路才走得到。
    """
    store._pending["answer.rows"] = 0
    try:
        with pytest.raises(RuntimeError, match="上一笔写事务还没结束"):
            store.put(ANSWER_ONE, row={"body_text": "x"}, vector=[0.1])
    finally:
        store._pending.clear()
    assert store.orphan_tail_bytes() == 0
    store.put(ANSWER_ONE, row={"body_text": "x"}, vector=[0.1])
    assert store.verify().ok


def test_the_suffixes_come_from_segment_kind_in_one_place(store):
    """G109 推论 3：**别在装载路径再拼一次后缀**。

    `follow.edges` 这个名字必须正是 `GraphSegment` 认得的那一个——不同的话同一段
    在两处会派生出不同的 CSR 路径（`with_suffix` 拿最后一个点当后缀），表现成
    "另一处建的 CSR 我没看见"。
    """
    assert ROW_SUFFIX == suffix_of(SegmentKind.ROW)
    assert EDGE_SUFFIX == suffix_of(SegmentKind.GRAPH)
    assert VECTOR_FILE == f"vectors{suffix_of(SegmentKind.VECTOR)}"
    assert VECTOR_IDS == f"vectors{derived_suffixes(SegmentKind.VECTOR)[0]}"
    store.put(A_USER, row={"name": "A"})
    store.put(B_USER, row={"name": "B"})
    store.put_edge("follow", A_USER, B_USER)
    assert (store.path / f"follow{EDGE_SUFFIX}").is_file()
    out_path, in_path = GraphSegment.csr_paths_of(store.path / f"follow{EDGE_SUFFIX}")
    assert out_path.parent == store.path and in_path.parent == store.path, (
        "派生结构必须落在同一个目录里（否则孤儿检测与校验都会看漏）")


def test_sealing_the_store_graph_makes_the_csr_checkable_row_by_row(store):
    """封存之后 `verify()` 真的逐条对拍 CSR（Task 6 那套读数接到本库自己的边段上）。

    只比条目数是不够的：把一条条目从节点 A 挪到节点 B（总数一个不少）会让任意查询
    少一条边而**不报错**。
    """
    from sentidb.storage.csr import CSR
    store.put(A_USER, row={"name": "A"})
    store.put(B_USER, row={"name": "B"})
    store.put(C_USER, row={"name": "C"})
    store.put_edge("follow", A_USER, B_USER)
    store.put_edge("follow", B_USER, C_USER)
    written = store.seal_graph("follow")
    assert written == 4 and store.verify().ok
    segment = store._graph_segs["follow"]
    assert segment.has_csr and (store.path / f"follow{EDGE_SUFFIX}").is_file()
    entries = [(0, 0), (0, 1)]        # 总数不变，把边 1 从节点 1 挪到了节点 0
    (store.path / "follow.out").write_bytes(CSR({0, 1, 2}, entries).to_bytes())
    report = store.verify()
    assert not report.ok and any("逐条对不上" in line for line in report.structural), (
        report.structural)
    segment.rebuild_csr()
    assert store.verify().ok, "CSR 是派生的：重建之后必须重新 ok"


def _retarget(target, name, size):
    """绕过对象改盘：把提交点里 `name` 的长度改成 `size`。

    用来注入"只有绕过对象才造得出来"的状态（Task 8 的四种注入也是这么做的）。
    `target` 可以是库目录，也可以是一个（已经关掉的）库对象。
    """
    root = Path(getattr(target, "path", target))
    payload = json.loads((root / COMMIT_MANIFEST).read_text(encoding="utf-8"))
    payload["lengths"][name] = size
    (root / COMMIT_MANIFEST).write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ================================================================ `_DEL v2` 与写点前移

def test_pause_after_flip_stops_between_commit_and_derived_work(tmp_path, monkeypatch):
    """钩子真的停在那一格：**提交点已翻**、`_apply_row_work()`（索引）还没跑，
    并且异常**不被 `_rollback` 接住**（钩子在 `try` 之外）。

    为什么必须自证：判据建在一个"没被证明存在的钩子"上，等于没建
    （`_fail_now` 的 docstring 为同一件事写过一遍）。

    ⚠️ 只断 `head == before + 1` **不够**：把 `_after_flip` 挪到 `_apply_row_work`
    **之后**、或挪进 `put` 的 `try` 里（D-17 明确禁止），那条断言照样成立 ⇒
    钩子位置**没有守护**。所以这里同时钉四件事：
    ① 派生结构没动（`_row_ids_of` 仍指着旧行）；
    ② `_rollback` **没被调用**（挪进 `try` 会被它接住）；
    ③ `_apply_row_work` **没被调用**（挪到它之后会是反的）；
    ④ T-b 的写点前移：停住时那条墓碑**已经**随提交点落盘（v1 的"墓碑还没写"已不成立）。
    """
    import sentidb.multimodel as mm

    class _Stop(Exception):
        pass

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    before = store.head
    before_ids = store._row_ids_of(key)          # 派生结构指向的旧行（新行还没进索引）
    rolls: list[int] = []
    applies: list[tuple] = []
    monkeypatch.setattr(store, "_rollback", lambda: rolls.append(1))
    monkeypatch.setattr(store, "_apply_row_work", lambda *args: applies.append(args))

    monkeypatch.setattr(mm.time, "sleep", lambda _s: (_ for _ in ()).throw(_Stop))
    with pytest.raises(_Stop):
        store.put(key, row={"src_id": 9001, "title": "v2"},
                  vector=[0.5, 0.6, 0.7, 0.8], _pause_after_flip=True)

    assert store.head == before + 1, "停在钩子时提交点应当**已经**翻过去了"
    assert store._row_ids_of(key) == before_ids, (
        "派生结构动了——钩子不在『提交之后、`_apply_row_work` 之前』那一格")
    assert rolls == [], "钩子在 `try` 里面：异常被 `_rollback` 接住了（D-17 要求它在 except 之外）"
    assert applies == [], "`_apply_row_work` 已经跑过——钩子晚了一格"
    assert (tmp_path / "question.rows.del").stat().st_size == 4 + 12, (
        "停在这里时墓碑应当**已经**随提交点落盘（T-b §3.2 ③ 的写点前移）")
    store.close()


def test_put_many_pauses_after_the_flip_before_any_derived_work(tmp_path, monkeypatch):
    """`put_many` 的 `_pause_after_flip` 落在**同一格**：唯一的提交点已翻、
    `_apply_row_work(*work)` 循环还没跑。

    `put` 那条只守单笔路径；批路径的钩子在 `_check_batch_shape` 里另外校验一次，
    落点却在 `_write_*` 全部结束之后、派生循环之前（D-18）。没有这条用例，
    把 `_after_flip` 挪进 `try`、或挪到派生循环之后，**批路径上没有任何断言会红**。

    与 `put` 那条同构：① 提交点已翻（`head + 1`）；② `_rollback` 没被调用
    （钩子在 `except` 之外）；③ `_apply_row_work` 没被调用（钩子在它之前）；
    ④ T-b 的写点前移：停住时墓碑已经随提交点落盘。
    """
    import sentidb.multimodel as mm

    class _Stop(Exception):
        pass

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    before = store.head
    before_ids = store._row_ids_of(key)          # 派生结构指向的旧行（新行还没进索引）
    rolls: list[int] = []
    applies: list[tuple] = []
    monkeypatch.setattr(store, "_rollback", lambda: rolls.append(1))
    monkeypatch.setattr(store, "_apply_row_work", lambda *args: applies.append(args))

    monkeypatch.setattr(mm.time, "sleep", lambda _s: (_ for _ in ()).throw(_Stop))
    with pytest.raises(_Stop):
        store.put_many([RowOp(key, {"src_id": 9001, "title": "v2"})],
                       _pause_after_flip=True)

    assert store.head == before + 1, "停在钩子时提交点应当**已经**翻过去了"
    assert store._row_ids_of(key) == before_ids, (
        "派生结构动了——钩子不在『提交之后、`_apply_row_work` 之前』那一格")
    assert rolls == [], "钩子在 `try` 里面：异常被 `_rollback` 接住了（D-17 要求它在 except 之外）"
    assert applies == [], "`_apply_row_work` 已经跑过——钩子晚了一格"
    assert (tmp_path / "question.rows.del").stat().st_size == 4 + 12, (
        "停在这里时墓碑应当**已经**随提交点落盘（T-b §3.2 ③ 的写点前移）")
    store.close()


def test_put_edge_pauses_after_the_flip_before_the_post_commit_stage(tmp_path, monkeypatch):
    """`put_edge` 的落点同格：提交点已翻、提交之后的阶段还没跑。

    `put_edge` **没有** `_apply_row_work`（边的两个投影都是**事实**：边记录与节点号，
    没有索引那种派生结构），所以"派生阶段"这一格由 `_after_commit` 代表——它必须
    排在 `_after_flip` **之后**。没有这条用例，把 `_after_flip` 挪进 `try`、
    或挪到 `_after_commit` 之后，边路径上**没有任何断言会红**。
    """
    import sentidb.multimodel as mm

    class _Stop(Exception):
        pass

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    a, b = EntityKey("user", "a" * 32), EntityKey("user", "b" * 32)
    store.put(a, row={"name": "A"})
    store.put(b, row={"name": "B"})
    before = store.head
    rolls: list[int] = []
    post_commit: list[bool] = []
    monkeypatch.setattr(store, "_rollback", lambda: rolls.append(1))
    monkeypatch.setattr(store, "_after_commit", lambda pause: post_commit.append(pause))

    monkeypatch.setattr(mm.time, "sleep", lambda _s: (_ for _ in ()).throw(_Stop))
    with pytest.raises(_Stop):
        store.put_edge("follow", a, b, _pause_after_flip=True)

    assert store.head == before + 1, "停在钩子时提交点应当**已经**翻过去了"
    assert rolls == [], "钩子在 `try` 里面：异常被 `_rollback` 接住了（D-17 要求它在 except 之外）"
    assert post_commit == [], "提交之后的阶段跑了——钩子晚了一格"
    assert store.edge_count("follow") == 1, "停在钩子时那条边应当**已经**提交"
    store.close()


def test_an_edge_tombstone_is_a_header_plus_four_bytes(tmp_path):
    """**边族与行族共用同一套"4 B 头 + 记录"的形状**（`_DEL v2` 是两族一起改的，不能只验一族）。

    ⚠️ 这个用例名曾被计划的两处判据表引用，但**当时并没有写出来** ⇒
    "判据表引用了不存在的用例"。这里把它补上：不补，那两处引用就是死引用。

    ⚠️ 与计划 Step 1b 的草稿有一处**实质差异**（以 spec-1 §3.2 / D-04 为准）：
    草稿写 `tombstone_edge(0, 2)` 且断言头是 `b"\\x02\\x00\\x00\\x00"`——边墓碑
    **没有** `death_seq`（记录只有 4 B `<I`），头是 `b"SDB\\x01"`；两个版的区别只在
    "SDB" 之后那**一个 version 字节**（0x02 行 / 0x01 边），不是小端 u32。
    现行代码若照草稿走，`tombstone_edge(0, 2)` 会 `TypeError`（段里也没有边号 2）。

    红的样子（T-b 之前）：`assert len(raw) == 8` 失败（那时是 4）。
    """
    from sentidb.storage.graph_segment import GraphSegment

    path = tmp_path / "follow.edges"
    seg = GraphSegment(path, create=True)
    seg.add_edge(0, 1)
    seg.tombstone_edge(0)
    seg.close()

    raw = (path.parent / "follow.del").read_bytes()
    assert len(raw) == 8, f"一条边墓碑 = 4 B 头 + 4 B 记录，实际 {len(raw)}"
    assert raw[:4] == b"SDB\x01", "边族的头是 b'SDB\\x01'（spec-1 §3.2 / D-04）"


def test_the_row_tombstone_is_tracked_by_the_commit_point(tmp_path):
    """spec-1 §3.2 ①②：两族 `.del` 进 `lengths`，**值 = 含 4 B 头的总字节数**。

    红的样子：`lengths` 里没有 `.del` 的键（v1），或值少了那 4 字节。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "v1"},
              vector=[0.1, 0.2, 0.3, 0.4])
    store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "v2"},
              vector=[0.5, 0.6, 0.7, 0.8])
    store.close()

    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    del_name = "question.rows.del"
    assert del_name in payload["lengths"], f"墓碑必须在提交点里，实际键：{sorted(payload['lengths'])}"
    assert payload["lengths"][del_name] == (tmp_path / del_name).stat().st_size == 4 + 12


def test_a_rollback_does_not_leave_a_row_tombstone_on_disk(tmp_path):
    """spec-1 §3.2 ⑥：`_rollback` 丢弃本笔的内存墓碑、磁盘按提交点截回。

    ⚠️ **失败点必须在"墓碑已经写下去"之后**（`_fail_after="vector"`）。
    v1 那一版用 `_fail_after="row"`：它炸在 `_write_entity` 里，**一个墓碑字节都没写**
    ⇒ `before == after == 0`、`get_row` 读到 `"v1"` ⇒ **退回到 v1 的写法才是绿的**，
    既不是 FAIL-first，也杀不了它声称的那个变异。

    ⚠️ **断言必须在 `close()` 之前做**：`_rollback` 不清内存墓碑的后果**只在进程内**
    （`_forget_segments` 抄进 `_row_tombstones` → `_rows_of` 用 `_restore_tombstones`
    把墓碑**只放回内存、不写盘**）；
    `close()` 之后 `_row_tombstones` 本来就空了 ⇒ 在重开的新对象上断言，同样是恒绿。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    del_path = tmp_path / "question.rows.del"
    before = del_path.stat().st_size if del_path.exists() else 0

    with pytest.raises(RuntimeError) as caught:
        store.put(key, row={"src_id": 9001, "title": "v2"},
                  vector=[0.5, 0.6, 0.7, 0.8], _fail_after="vector")

    # 夹具前提：这一笔**真的**写过墓碑（否则下面的断言什么都没测）。
    # ⚠️ 与计划 Step 1b 的草稿有一处**必要差异**：草稿在 `pytest.raises` **之后**读
    # `del_path.stat().st_size` 并断言 `wrote > before` —— 而回滚**已经把 `.del` 截回
    # 提交点**（`after == before` 是主判据）⇒ 那两个断言在任何正确实现上互相矛盾。
    # 读数只能取 `_fail_now` 印在异常里的"这一笔已写"（仓库里 `_assert_wrote_before_failing`
    # 就是这个做法），主判据仍按草稿断"磁盘回到提交点"。
    written = dict(re.findall(r"([\w.]+)=(\d+)", str(caught.value)))
    assert int(written.get("question.rows.del", 0)) > 0, (
        f"夹具前提：`_fail_after='vector'` 之前墓碑必须已经写下去（{caught.value}）")

    # 主判据：回滚之后（**同一进程内**）磁盘回到提交点，且旧行还活着
    after = del_path.stat().st_size if del_path.exists() else 0
    assert after == before, "回滚后墓碑文件必须回到提交点的长度"
    assert store.get_row(key)["title"] == "v1", "内存墓碑不许把旧行留成死的"
    assert store.orphan_tail_bytes() == 0
    store.close()


def test_the_tombstone_replay_restores_memory_without_touching_the_disk(tmp_path, monkeypatch):
    """`_rows_of` 重放进程内墓碑：**真的调用了重放**，且**只补内存、绝不再写盘**。

    重放走 `RowSegment._restore_tombstones`（私有：计划与 spec 都没有这个公开入口）。
    那些墓碑本来就在**盘上已提交的** `.del` 里（段打开时已读回来，**连 `death_seq`
    一起**）；若改成计划原设想的 `tombstone(row_id, death_seq)` 写路径，要么无意义
    （幂等）、要么用默认 `death_seq=0` **静默改坐标**。

    判据：① 重放**被调用过**，收到的正是要重放的那一行（spy）；
    ② 重放之后内存里那一行是死的；③ `.del` 的字节**一字节不变**。

    ⚠️ 只断 `is_tombstoned(0)` / 字节不变是**没有判别力**的：新段从盘上已经把那条
    墓碑读回来了 ⇒ 把 `_rows_of` 里重放那一句整句删掉、或换回 `tombstone(row_id)`，
    这两条断言照样绿。所以这里用 spy 把"被调用"钉住；"不写盘"那条要杀的是
    `_restore_tombstones` 内部的写路径，真正的杀手是段级用例
    `test_row_segment.py::test_restoring_tombstones_only_touches_memory_and_never_the_disk`。

    ⚠️ 参数形状：内存台账是 `{行号: death_seq}`（`{0: 2}` = 行 0 死在 seq 2），
    不是行号集合——重放必须**连 seq 一起**恢复，否则丢段之后 `row_dead_seq` 会静默返回 0。
    """
    from sentidb.storage.row_segment import RowSegment

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    store.put(key, row={"src_id": 9001, "title": "v2"}, vector=[0.5, 0.6, 0.7, 0.8])
    del_path = tmp_path / "question.rows.del"
    before = del_path.read_bytes()
    assert before[:4] == b"SDB\x02" and len(before) == 4 + 12

    store._forget_segments()                      # 段对象被丢掉（与回滚/丢弃孤儿尾同形）
    replay = dict(store._row_tombstones)          # 夹具前提：要重放的那批不是空的
    assert replay.get("question") == {0: 2}, replay

    calls: list = []
    real = RowSegment._restore_tombstones

    def spy(self, tombstones):
        calls.append(tombstones)
        return real(self, tombstones)

    monkeypatch.setattr(RowSegment, "_restore_tombstones", spy)
    segment = store._rows_of("question")          # ← 重放发生在这一步
    try:
        assert calls == [{0: 2}], (
            "重放没有被调用（新段从盘上读回了墓碑，只看 `is_tombstoned` 是恒真的），"
            f"或没带 death_seq：{calls}")
        assert segment.is_tombstoned(0), "重放之后内存里那一行是死的"
        assert segment.death_seq_of(0) == 2, "重放不许把 death_seq 丢掉"
        assert del_path.read_bytes() == before, "重放写了盘：`.del` 的字节变了"
    finally:
        store.close()


def test_a_tombstone_is_appended_behind_a_header_after_a_rollback_left_zero_bytes(tmp_path):
    """**0 字节的 `.del` 是正常中间态**：再删一行时必须先补 4 B 头，再接 12 B 记录。

    这一幕由回滚造出来：某笔写墓碑之后崩（提交点里还没有 `.del` 的键）⇒ `_rollback`
    把它截成 **0 字节**（文件在、头没了）。`_append_tombstone` 若按"文件不存在才写头"
    判断，就会在这 0 字节文件上只写一条裸 12 B ⇒ 下次打开 `(12−4)%12=8≠0` ⇒
    `CORRUPT`，**库打不开**。这条用例是那个 `st_size == 0` 分支在"文件不存在"之外的
    第二半。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    del_path = tmp_path / "question.rows.del"
    with pytest.raises(RuntimeError):
        store.put(key, row={"src_id": 9001, "title": "v2"},
                  vector=[0.5, 0.6, 0.7, 0.8], _fail_after="vector")

    # 夹具前提：回滚真的把 `.del` 留成了 0 字节（不是"根本没有这个文件"）
    assert del_path.is_file() and del_path.stat().st_size == 0, (
        "夹具前提：回滚该把 `.del` 截成 0 字节")

    assert store.delete_many([key]) == [1]
    assert del_path.stat().st_size == 4 + 12, "0 字节文件上应当先补头再接记录"
    assert del_path.read_bytes()[:4] == b"SDB\x02", "补的头必须是行族头"
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)   # 头若不对，这里会 CORRUPT
    try:
        assert again.get_row(key) is None, "补头之后那条墓碑必须仍然有效"
        assert again.recovered_short == [] and again.recovered_tails == []
    finally:
        again.close()


def test_a_deleted_row_stays_deleted_after_reopen(tmp_path):
    """**删路径的墓碑必须活在提交点里** —— `.del` 进 `lengths` 之后，这一格最容易静默坏。

    T-b 之前全树**没有一条**"删完 `close()` 再 `open()`"的用例（12 处 `delete_many`
    调用逐条核过；本用例就是补上的那一条）⇒ 下面这条链当时**没有任何守护**：
    `delete_many` 把墓碑写在 `_commit_atomically()` **之后**、又从不 `_note`
    ⇒ `_begin()→_drop_orphan_tails()` 与重开时的 `_recover` 取到
    `want = lengths.get(del_name, 0) = 0` ⇒ **整个 `.del` 被截成 0** ⇒ **行复活**。

    判据来源：spec-1 §3.1（"墓碑写在翻指针之后，而 `_begin()` 每次都把超出提交点的字节截掉"）
    + §3.2 ①（"只 glob 不 `_note`，`_recover` 会按 `want=0` 把它截成 0 字节"）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    assert store.delete_many([key]) == [1]
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.get_row(key) is None, "删掉的行不许重开后复活"
        # 逐行扫段（D-20：**不许**只信主键索引；这里索引恰好是对的，但判据不该依赖它）
        segment = again._rows_of(key.kind)
        live = [r for r in range(len(segment))
                if (p := again._row_at(key.kind, r)) and str(p.get(mm.PK_COLUMN)) == str(key.src_id)]
        assert live == [], f"扫段还看到活行：{live}"
        assert again.recovered_short == [], "墓碑文件不许比提交点短"
    finally:
        again.close()


def test_delete_many_rolls_back_instead_of_half_deleting(tmp_path):
    """spec-3 §1.3：`delete_many` 补 `_begin` + `try/except → _rollback`。

    红的样子（T-b 之前）：中途抛异常之后**向量已死、行还活**（反向半删）——那时就是
    这个形状，而且**没有修复路径**（`_pending_dead` 已经提交、行墓碑还没写）。

    ⚠️ 判据必须同时看**同一进程内**的两个读数，不能只看重开之后的结果：
    一个"忘了 `_rollback`"的实现会把 `.del` 的尾巴留在盘上，而重开的 `_recover`
    会替它截掉 ⇒ 只看重开同样是绿的。`orphan_tail_bytes()` 是"回滚真的发生了"
    的正面读数；而进程内的 `get_row` 在没回滚时读到 `None`（内存墓碑没被丢弃）
    —— 那正是"半删"的另一个方向。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    with pytest.raises(RuntimeError):
        store.delete_many([EntityKey("question", 9001)], _fail_after="vector")

    # 进程内：回滚真的发生了（这一笔写下的墓碑字节全被截回提交点）
    assert store.orphan_tail_bytes() == 0, "失败之后盘上还有没提交的字节——没回滚"
    assert store.get_row(key) is not None, "进程内也不许半删（内存墓碑没被丢弃）"
    assert store.get_vector(key) is not None, "向量也不许死"
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.get_row(EntityKey("question", 9001)) is not None, "行不许被删掉一半"
        assert again.get_vector(EntityKey("question", 9001)) is not None, "向量也不许死"
    finally:
        again.close()


# ================================================================ `_recover` 对旧格式墓碑的守卫

def _strip_tombstone_lengths(root, del_name):
    """把提交点里 `.del` 的长度键删掉（复现 v1：墓碑从不 `_note`）。"""
    path = Path(root) / COMMIT_MANIFEST
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert del_name in payload["lengths"], f"夹具前提：提交点里本来有 {del_name}"
    payload["lengths"].pop(del_name)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8")


def test_a_v1_row_tombstone_is_refused_on_store_open_without_truncating(tmp_path):
    """**旧格式行墓碑必须在 store 打开时就报错，不许先截成 0**。

    这是 `_recover` 的守卫：`.del` 已进 `_tracked_names()`，而 v1 的墓碑（裸 `u32`、
    写在提交之后、从不 `_note`）在 `lengths` 里**没有键** ⇒ 若照"比提交点长就截"
    先截，整个文件会在 `RowSegment` 看到它**之前**变成 0 字节（0 字节又是"正常中间态"）
    ⇒ 被删的行**复活**，而段级那条 `UNSUPPORTED_FORMAT` 在唯一真实入口上永远到不了。

    **"不许先截后报"也是判据**：报错之后文件必须原样留在盘上。
    """
    root = tmp_path / "mm"
    store = mm.MultiModelStore(root, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    store.put(key, row={"src_id": 9001, "title": "v2"}, vector=[0.5, 0.6, 0.7, 0.8])
    store.close()

    del_path = root / "question.rows.del"
    del_path.write_bytes(struct.pack("<I", 0))     # v1 的形状：裸 u32 行号、没有头
    _strip_tombstone_lengths(root, del_path.name)
    before = del_path.read_bytes()

    with pytest.raises(UnsupportedFormat) as caught:
        mm.MultiModelStore(root, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text, text
    assert del_path.name in text, text
    assert "旧格式" in text, (
        "这份 `.del` 在 `lengths` 里**没有键** ⇒ 该报『旧格式』（v1 的裸 u32），"
        "而不是『头损坏』")
    assert "<新的空目录>" in text, text
    assert "<库目录>" not in text, text
    assert del_path.read_bytes() == before, (
        "先截后报：旧墓碑文件被改写了（整份墓碑消失 ⇒ 被删的行复活）")


def test_a_v2_row_tombstone_with_a_broken_header_is_diagnosed_as_corruption(tmp_path):
    """头坏了但 `lengths` **有**这个键 ⇒ 报**头损坏**，不许说成"旧格式、`lengths` 里没有它"。

    审查者实测的假诊断：`lengths["question.rows.del"] == 16`、把头改成
    `\\x00\\x01\\x02\\x03` 之后，报错仍说"`lengths` 里没有 question.rows.del"——
    那句话在这个状态下是**假的**，而且把所有坏头都叫"旧格式"。两种情形都要给重建提示、
    都**不截**。
    """
    root = tmp_path / "mm"
    store = mm.MultiModelStore(root, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    store.put(key, row={"src_id": 9001, "title": "v2"}, vector=[0.5, 0.6, 0.7, 0.8])
    store.close()

    del_path = root / "question.rows.del"
    raw = bytearray(del_path.read_bytes())
    assert raw[:4] == b"SDB\x02"
    raw[0:4] = b"\x00\x01\x02\x03"          # 头坏了，长度键与字节数都不动
    del_path.write_bytes(bytes(raw))
    before = del_path.read_bytes()

    with pytest.raises(UnsupportedFormat) as caught:
        mm.MultiModelStore(root, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text, text
    assert del_path.name in text, text
    assert "头损坏" in text, text
    assert "`lengths` 里有它的长度" in text, text
    assert "旧格式" not in text, text
    assert "重建" in text and "<新的空目录>" in text, text
    assert "<库目录>" not in text, text
    assert del_path.read_bytes() == before, "头损坏也必须原样留在盘上（不许先截后报）"


def test_a_v1_edge_tombstone_is_refused_on_store_open_without_truncating(tmp_path):
    """边族同一条守卫：`follow.del` 不是 `b"SDB\\x01"` ⇒ 打开库时 `UnsupportedFormat`。"""
    root = tmp_path / "mm"
    store = mm.MultiModelStore(root, embedding=None)
    store.create()
    a, b = EntityKey("user", "a" * 32), EntityKey("user", "b" * 32)
    store.put(a, row={"name": "A"})
    store.put(b, row={"name": "B"})
    store.put_edge("follow", a, b)
    assert store.delete_many([a]) == [1]
    store.close()

    del_path = root / "follow.del"
    del_path.write_bytes(struct.pack("<I", 0))     # v1 的形状：裸 u32 边号、没有头
    _strip_tombstone_lengths(root, del_path.name)
    before = del_path.read_bytes()

    with pytest.raises(UnsupportedFormat) as caught:
        mm.MultiModelStore(root, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text, text
    assert del_path.name in text, text
    assert del_path.read_bytes() == before, "先截后报：旧边墓碑被改写了 ⇒ 那条边复活"


def test_a_tombstone_file_missing_from_disk_is_reported_short(tmp_path):
    """`recovered_short` 的"**`lengths` 里有、盘上文件整个没了**"那一格。

    与"文件比提交点短"是同一件事的两个极端（少一段 vs 整份消失）。不报的话，
    "提交过的墓碑整份消失"就**完全没有读数**：被删的行/边静默复活，而 `verify()` 从
    键级别看不出来（同一个身份只剩一行活行）。这一格只有绕过对象删文件才造得出来
    （正常路径上 `.del` 一旦进提交点就不会自己消失）。
    """
    root = tmp_path / "mm"
    store = mm.MultiModelStore(root, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    store.put(key, row={"src_id": 9001, "title": "v2"}, vector=[0.5, 0.6, 0.7, 0.8])
    store.close()

    del_path = root / "question.rows.del"
    want = del_path.stat().st_size
    assert want == 4 + 12, "夹具前提：提交过一条行墓碑"
    del_path.unlink()                        # 提交点里那个键**保留**（盘上文件整个没了）

    again = mm.MultiModelStore(root, embedding=None)
    try:
        assert (del_path.name, want) in again.recovered_short, again.recovered_short
        # 丢的是什么：那条墓碑没了 ⇒ 它指向的旧行在盘上**复活**了（这才是"短"的分量）。
        assert again._rows_of("question").live == 2, "墓碑整份消失 ⇒ 旧行复活（缺的正这份数据）"
    finally:
        again.close()


def test_an_uncommitted_row_tombstone_tail_is_truncated_on_reopen(tmp_path):
    """v2 的**未提交墓碑尾巴**要被 `_recover` 按提交点截掉。

    这是 `.del` 进 `_tracked_names()` 的**唯一目的**：崩在提交前的那条墓碑在提交点
    之外，读侧不许看见它。没有这条守卫时，它会被当成已提交 ⇒ 被它指向的**活行**在
    重开后**静默消失**。

    ⚠️ **不要把"删掉 `_tracked_names()` 里 `.del` 那两行"当成这条用例的必红声明**：
    删掉之后本条**仍然绿**——`lengths` 里本来就有 `question.rows.del`（16），而
    `_recover` 的名字集合是 `tracked ∪ lengths`，照样把它截回 16。真正守护
    `_tracked_names()` 的是
    `test_a_v1_row_tombstone_is_refused_on_store_open_without_truncating`
    （删掉那两行，它会因为 `v1 .del` 不再被 `_recover` 看到而 `DID NOT RAISE`；
    实测过）。边族那条 `test_a_v1_edge_tombstone_is_refused_on_store_open_without_truncating`
    在删掉那两行之后**仍然绿**：`follow.edges` 由 `_load_edge_segments()` 在开库时
    打开，`GraphSegment` 自己那层头校验兜住了它（两道守卫是两层，别把功劳记给
    `_recover`）。本条只守"**合法头**才截 / 未提交尾巴截回"。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    store.put(key, row={"src_id": 9001, "title": "v2"}, vector=[0.5, 0.6, 0.7, 0.8])
    store.close()

    del_path = tmp_path / "question.rows.del"
    committed = del_path.stat().st_size            # 4 + 12：那一条**已提交**的墓碑
    with open(del_path, "ab") as handle:
        handle.write(struct.pack("<IQ", 1, 99))     # 崩在提交前的一条（头已在，直接接记录）
    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.recovered_tails == [("question.rows.del", 12)], again.recovered_tails
        assert del_path.stat().st_size == committed, "未提交的墓碑尾巴没被截掉"
        assert again.get_row(key)["title"] == "v2", "未提交的墓碑把活行标死了"
    finally:
        again.close()


def test_the_edge_tombstone_is_tracked_by_the_commit_point(tmp_path):
    """spec-1 §3.2 ⑤ + D-04：边族 **`<关系名>.del`**（不是 `*.edges.del`）也进 `lengths`。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    a, b = EntityKey("user", "a" * 32), EntityKey("user", "b" * 32)
    store.put(a, row={"name": "A"})
    store.put(b, row={"name": "B"})
    store.put_edge("follow", a, b)
    assert store.delete_many([a]) == [1]
    store.close()

    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert "follow.del" in payload["lengths"], (
        f"边墓碑必须在提交点里（D-04 的真名），实际键：{sorted(payload['lengths'])}")
    assert payload["lengths"]["follow.del"] == (
        tmp_path / "follow.del").stat().st_size == 4 + 4
    assert not (tmp_path / "follow.edges.del").exists(), (
        "边墓碑的名字是 <关系名>.del（D-04），不是 *.edges.del")


def test_a_deleted_edge_stays_dead_after_reopening_the_store(tmp_path):
    """边族的 **store 级** 重开判据：删掉边 ⇒ `close()` ⇒ 重开 ⇒ 端点邻居里没有它。

    段级那条（`test_edge_tombstones.py` 的 `test_a_dead_edge_does_not_revive_after_reopen`）
    直接开关 `GraphSegment`；而边段由 store 的 `_load_edge_segments` 接回来、墓碑由
    `_recover` 按提交点守着。这条补的是"**从 store 开库这条路**上那条边仍然死"——
    没有它，`_load_edge_segments` 漏读 `.del`（或者 `_recover` 把它截掉）在 store 级
    没有任何判据。
    """
    root = tmp_path / "mm"
    store = mm.MultiModelStore(root, embedding=None)
    store.create()
    a, b = EntityKey("user", "a" * 32), EntityKey("user", "b" * 32)
    store.put(a, row={"name": "A"})
    store.put(b, row={"name": "B"})
    store.put_edge("follow", a, b)
    assert store.out_neighbors(a) == [b]
    assert store.delete_many([a]) == [1]          # 关联边一起带走（边墓碑写在这里）
    store.close()

    again = mm.MultiModelStore(root, embedding=None)
    try:
        assert again.edge_count("follow") == 0, "重开之后死边不许复活"
        assert again.out_neighbors(a) == [], "出邻接里还有那条死边"
        assert again.in_neighbors(b) == [], "入邻接里还有那条死边"
        assert (root / "follow.del").is_file(), "边墓碑必须落盘"
        assert again.recovered_short == [] and again.recovered_tails == []
    finally:
        again.close()
