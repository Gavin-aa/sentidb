# tests/test_i_model.py
"""跨模型不变量（I-MODEL，spec §6）。

**它必须能指出"是哪一条实体、缺哪个投影"**——只回答"检查不通过"的校验在生产里
没有用：装载是批量跑的，一句"不一致"没法定位。

## 两头都要钉住（G111）

"永远 `ok`、`gaps` 恒为空"的实现在所有"干净库应当 ok"的用例上全绿，所以真判据是
**能报出缺口**的那几条。而"把所有实体都报成缺投影"同样能让那几条过。本文件的写法：

1. 每条"报缺口"的用例断的是**完整的缺口集合**（`report.gaps == (Gap(…),)`），
   不是 `any(...)`；
2. 每条用例同时断**正面读数**（`checked` / `projections` / `hits`）——一个什么都不
   看的校验在这些读数上是 0；
3. 干净库那几条不只断 `ok`，还断 `unverified == ("vector",)`：**没验的东西必须
   被说出来**（"我没发现问题"与"我没有全验"是两句话）。

## 计划原文的样例在这里跑不起来（G111）

计划 Task 8 的样例调的是 `s.put(key, row=…, vector=…)`、
`s.drop_vector_projection_for_test(key)`、`s._has_vector(k)`、`s.opened_verify`——
**前三个都是 Task 9 才落的接口**（统一提交），而 Task 8 排在它前面；`_has_vector` /
`_has_row` / `_row_keys` / `_vector_keys` / `_graph_keys` 这几个私有名计划里从没写过
定义，而且 `if not self._has_graph(k): missing.append("graph")` 会把**每一条实体**
都报成缺图投影（`verify()` 于是在任何库上都不 ok）。这里改成**可插拔的投影协议**：
行投影内置，向量投影由用例用一份**盘上真实的身份表**接上来（生产侧的读写布局归
Task 9），`node`（spec §5.3.1 的 `nodes` 映射段）显式进 `unverified`。
"""
import json
from pathlib import Path

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import (Gap, MultiModelStore, VerifyReport,
                                expected_projections, graph_gaps, _idx_key)
from sentidb.storage.csr import CSR
from sentidb.storage.graph_segment import GraphSegment

ANSWER_ONE = EntityKey("answer", 1)
ANSWER_TWO = EntityKey("answer", 2)
A_USER = EntityKey("user", "a" * 32)
B_USER = EntityKey("user", "b" * 32)

#: **七种**实体各该有哪些投影（identity 的两个注册表推出来的 ✓）。
#: ⚠️ "六种"那句原来是对的 ✗，2026-10-02 加了 `comment` 就过期了 ✓ ——
#: 而这一条**故意**把表列全：它要的就是"词汇表变了必须有人看见" ✓。
EXPECTED = {
    "user": ("row",),
    "question": ("row", "vector"),
    "answer": ("row", "vector"),
    "article": ("row", "vector"),
    "pin": ("row", "vector"),
    "follow": ("graph",),
    # 评论：行 + 向量 ✓（没有图投影 —— 它是"内容"，不是"关系" ✓）。
    # 与 `answer` 同形，这是**事实**不是巧合：两者都是"有正文的一行" ✓。
    "comment": ("row", "vector"),
}


class VectorTable:
    """**校验侧**的向量投影：一行一条 JSON 的实体身份表。

    生产侧的向量投影读写布局由 Task 9 的 `put()` 落；Task 8 定的是校验侧协议。
    这个提供者读的是**盘上真实的字节**（删掉一行就少一条键），不是 mock：
    它要能区分"这条实体没有向量投影"与"校验没看"。
    """

    name = "vector"

    def __init__(self, path, kinds=("question", "answer", "article", "pin")):
        self.path = Path(path)
        self._kinds = frozenset(kinds)

    def kinds(self):
        return self._kinds

    def _keys(self):
        found = set()
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                item = json.loads(line)
                found.add(EntityKey(item["kind"], item["src_id"]))
        return found

    def keys(self):
        return self._keys()

    def contains(self, key):
        return key in self._keys()


def write_vector_table(path, keys):
    """把一份向量投影的身份表写进盘里（= Task 9 的 `put()` 将来要写的那一侧）。"""
    Path(path).write_text(
        "".join(json.dumps({"kind": k.kind, "src_id": k.src_id}) + "\n" for k in keys),
        encoding="utf-8")
    return path


@pytest.fixture
def store(tmp_path):
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    s.put_row(ANSWER_ONE, {"body_text": "第一条", "voteup_count": 10})
    s.put_row(ANSWER_TWO, {"body_text": "第二条", "voteup_count": 20})
    s.put_row(A_USER, {"name": "阿甲", "follower_count": 7})
    yield s
    s.close()


@pytest.fixture
def graph(tmp_path):
    """一个已封存的小图：0→1、0→2、1→2。"""
    g = GraphSegment(tmp_path / "g.edges", create=True)
    for src, dst in ((0, 1), (0, 2), (1, 2)):
        g.add_edge(src, dst, kind=0)
    g.seal()
    yield g
    g.close()


def files_of(path) -> list:
    """目录里每个文件的 (名字, 大小) —— 用来断言"校验一个字节都没写"。"""
    return sorted((p.name, p.stat().st_size) for p in Path(path).iterdir() if p.is_file())


# ================================================================ "该有哪几个投影"

def test_expected_projections_agrees_with_the_identity_registries():
    """每一条元数据从这里读，**不重抄一遍**：重抄的那份迟早与 identity 漂移。"""
    assert {k.value for k in EntityKey.KIND} == set(EXPECTED), "有一种实体没被这张表覆盖"
    for kind, want in EXPECTED.items():
        assert expected_projections(kind) == want, kind
    with pytest.raises(ValueError, match="没有这种实体"):
        expected_projections("answerx")


# ================================================================ 干净库：不许乱报

def test_a_clean_store_is_ok_and_reports_what_it_checked(store):
    report = store.verify()
    assert report.ok and report.gaps == () and report.structural == ()
    assert report.checked == 3, "验了几条是个正面读数：一个什么都不看的校验会是 0"
    assert report.projections == (("row", 3),)
    assert report.hits("row") == 3 and report.hits("vector") == 0
    assert report.unverified == ("vector",), (
        "没接向量投影 ⇒ 必须显式说出来，不能静默当成『验过了、没问题』")
    assert not report.fully_verified and report.ok
    assert "未验：vector" in str(report)


def test_a_user_row_is_not_asked_for_a_vector_projection(store, tmp_path):
    """**"报得太多"那条也要钉住**：`user` 在源数据里不可向量化，
    一个"每条实体都要求三投影"的实现会在这里多报一条缺口。"""
    store.attach_projection(VectorTable(write_vector_table(
        tmp_path / "vector.ids", [ANSWER_ONE, ANSWER_TWO])))
    report = store.verify()
    assert report.gaps == (), f"不可向量化的实体不该被要求有向量：{report}"
    assert report.checked == 3 and report.hits("vector") == 2
    assert report.unverified == ()
    assert report.fully_verified


# ================================================================ 能报出缺口

def test_a_row_without_a_vector_projection_names_the_entity_and_the_projection(store, tmp_path):
    """**核心判据**：报告要指名道姓——哪一条实体、缺哪个投影。

    断的是**完整的缺口集合**：报得太多（把三类实体都报成缺向量）在这里同样红。
    """
    store.attach_projection(VectorTable(write_vector_table(
        tmp_path / "vector.ids", [ANSWER_ONE])))
    report = store.verify()
    assert not report.ok
    assert report.gaps == (Gap(ANSWER_TWO, ("vector",)),)
    assert report.checked == 3 and report.hits("vector") == 1
    assert report.unverified == (), "接上了就不该再说『未验』"
    assert "answer:2 缺 vector" in str(report)
    assert "answer:1 缺" not in str(report)


def test_a_vector_entry_without_a_row_is_reported_as_a_missing_row(store, tmp_path):
    """反向：只在向量投影里、行段里没有的那条实体。

    **键集合取并集（不是交集）**——交集会让这条实体整个消失，而"只在一侧存在的
    实体"恰恰是这条不变量要抓的东西。
    """
    ghost = EntityKey("answer", 99)
    store.attach_projection(VectorTable(write_vector_table(
        tmp_path / "vector.ids", [ANSWER_ONE, ANSWER_TWO, ghost])))
    report = store.verify()
    assert report.gaps == (Gap(ghost, ("row",)),)
    assert report.checked == 4, "并集 ⇒ 这条只活在向量侧的实体也要被数进来"


def test_a_single_entity_can_be_verified_without_the_rest(store, tmp_path):
    """`verify(key)` 只查那一条（spec §6：`db.verify(entity)` 是它的用处）。

    全库有缺口时，另一条的校验必须仍然通过——"忽略参数、总查全库"的实现会在这里红。
    """
    store.attach_projection(VectorTable(write_vector_table(
        tmp_path / "vector.ids", [ANSWER_ONE])))
    one = store.verify(ANSWER_ONE)
    assert one.ok and one.gaps == () and one.checked == 1
    two = store.verify(ANSWER_TWO)
    assert not two.ok and two.checked == 1
    assert two.gaps == (Gap(ANSWER_TWO, ("vector",)),)
    assert store.verify().checked == 3

    with pytest.raises(ValueError, match="必须是 EntityKey"):
        store.verify("answer:1")
    # 这个库没有图形态的 kind，也没有接图投影 ⇒ 当场报"没有关系投影"（不是静默 ok）
    with pytest.raises(ValueError, match="没有关系投影"):
        store.verify(EntityKey("follow", (A_USER.src_id, B_USER.src_id)))


def test_a_big_report_says_how_many_more_it_is_not_showing(tmp_path):
    """报告要能在批量装载里用：前 20 条 + "另有几条"。"""
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    for i in range(25):
        s.put_row(EntityKey("answer", 5000 + i), {"body_text": "x"})
    s.drop_indexes_for_test()
    report = s.verify()
    assert len(report.gaps) == 25 and report.checked == 25
    text = str(report)
    assert "answer:5000 缺 index:src_id" in text
    assert "…另有 5 条" in text
    s.close()


# ================================================================ 派生结构与事实来源

def test_dropping_the_index_files_is_reported_per_entity_and_per_column(store):
    """**"封存段的派生结构与事实来源逐条相符"那一句的可观测形式**。

    删掉索引文件（行段一个字节不动）之后，每一条实体、**每一列**都要被点名：
    只说"索引有问题"的话，调用方还得自己去猜是哪个文件。
    """
    store.drop_indexes_for_test()
    before = files_of(store.path)
    report = store.verify()
    assert report.gaps == (
        Gap(ANSWER_ONE, ("index:src_id", "index:voteup_count")),
        Gap(ANSWER_TWO, ("index:src_id", "index:voteup_count")),
        Gap(A_USER, ("index:src_id", "index:follower_count")),
    )
    assert not report.ok and not report.structural
    assert files_of(store.path) == before, (
        "校验顺手把索引重建了——那会让『缺派生结构』这件事永远观测不到（G109 同一条裁定）")
    store.rebuild_indexes()
    assert store.verify().ok, "索引是派生的：重建之后必须重新 ok"


def test_an_index_entry_pointing_at_a_tombstoned_row_does_not_count_as_covering(tmp_path):
    """指向墓碑行的旧条目**不算覆盖**（Task 5：那种条目读路径只会跳过它）。

    这条只有"逐条看条目指向哪一行"才抓得到：条目数一个都不少（1 == 1）。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    first = s.put_row(ANSWER_ONE, {"body_text": "改之前", "voteup_count": 10})
    second = s.put_row(ANSWER_ONE, {"body_text": "改过", "voteup_count": 10})
    index = s._index_for_write("answer", "voteup_count")
    assert index.delete(_idx_key(10, ANSWER_ONE), second) is True
    index.put(_idx_key(10, ANSWER_ONE), first)        # 只留指向墓碑行的那一条
    report = s.verify()
    assert report.gaps == (Gap(ANSWER_ONE, ("index:voteup_count",)),)
    assert not report.structural, "条目数没变：这条只能靠逐条对拍抓"
    s.close()


def test_a_stale_index_entry_with_no_row_behind_it_is_reported_as_a_reading(store):
    """指向"根本没有这一行"的陈旧条目：条目数比行数多，全局读数报出来。"""
    index = store._index_for_write("answer", "voteup_count")
    index.put(_idx_key(999, ANSWER_ONE), 0)           # 值 999 与任何一行都不符
    report = store.verify()
    assert report.structural and any("answer.voteup_count" in line for line in report.structural)
    assert not report.ok


def test_an_index_entry_that_points_at_another_entity_does_not_count_as_covering(store):
    """条目指向**另一条实体**的行："这条查得到、那条查不到"的那类静默错。

    条目数一个都不少（2 == 2），所以只有"逐条看它指向谁"才抓得到。
    """
    index = store._index_for_write("answer", "voteup_count")
    mine = index.get(_idx_key(10, ANSWER_ONE))
    assert mine, "夹具前提：answer:1 的 voteup 索引里有一条"
    index.delete(_idx_key(10, ANSWER_ONE), mine[0])
    someone_else = index.get(_idx_key(20, ANSWER_TWO))[0]
    index.put(_idx_key(10, ANSWER_ONE), someone_else)  # 指向 answer:2 的那一行
    report = store.verify()
    assert Gap(ANSWER_ONE, ("index:voteup_count",)) in report.gaps
    assert not report.structural, "条目数没变：这条只能靠逐条对拍抓"


def test_an_index_entry_for_the_same_value_but_another_entity_does_not_count_as_covering(tmp_path):
    """低基数列上"同值的另一条实体"是**常态**（真数据里 `voteup_count = 0` 有 368 条）。

    条目必须同时对上**身份**与**值**：只比值不对身份的话，这条实体看起来"查得到"，
    而按另外两列查它又查不到——那正是这条不变量要抓的静默错。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    first = s.put_row(ANSWER_ONE, {"body_text": "一", "voteup_count": 10})
    second = s.put_row(ANSWER_TWO, {"body_text": "二", "voteup_count": 10})   # 同值
    index = s._index_for_write("answer", "voteup_count")
    assert index.get(_idx_key(10, ANSWER_ONE)) == [first]
    index.delete(_idx_key(10, ANSWER_ONE), first)
    index.put(_idx_key(10, ANSWER_ONE), second)       # 同值、另一条实体的行
    report = s.verify()
    assert Gap(ANSWER_ONE, ("index:voteup_count",)) in report.gaps
    assert not report.structural, "条目数没变：这条只能靠逐条对拍抓"
    s.close()


def test_the_del_boundary_is_gone_so_the_replaced_row_stays_gone(tmp_path):
    """**那条已知边界没有了**（2026-10-02：`<段名>.del` 接上了）。

    这条用例原来叫 `…_the_known_del_boundary_shows_up_instead_of_being_silent`，钉的是
    "同一个身份写第二遍、重开之后旧行**回来了**"这条**边界**（并写着"`.del` 接上来之后
    旧行不再回来，这条要**主动改红**" ✓）—— 现在它按设计红了 ✓，改成钉**保证**：

    **重开之后这一条实体是干净的**：`gaps` 空、`structural` 里也没有"2 行"那一条、
    `report.ok` 为真 ✓。而"进程内干净"与"重开之后干净"现在是**同一件事**了 ——
    这正是 A1 修掉的东西 ✓。
    """
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put_row(ANSWER_ONE, {"body_text": "改之前", "voteup_count": 10})
    s.put_row(ANSWER_ONE, {"body_text": "改过", "voteup_count": 10})
    assert s.verify().ok, "同一个进程里墓碑有效 ⇒ 这一刻是干净的"
    s.fsync()
    s.close()
    again = MultiModelStore(root)
    report = again.verify()
    assert report.gaps == (), f"重开之后不该有实体级缺口：{report.gaps}"
    assert not any("answer.src_id" in line and "2 行" in line for line in report.structural), (
        f"重开之后同一个身份还是两行活行——墓碑没跨重开活下来：{report.structural}")
    assert report.ok, report
    assert again.get_row(ANSWER_ONE)["body_text"] == "改过", "按主键读该拿到新的那一行"
    again.close()


def test_verify_creates_nothing_at_all(tmp_path):
    """一个**空库**上校验：不该顺手建出 `.rows` / `.btree` 文件。

    "读路径绝不顺手建一棵空树"（G107 裁定）在这里同样成立：校验建出来的空结构
    会让下一次读数看起来像"这一列就是没有值"。
    """
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    before = files_of(s.path)
    report = s.verify()
    assert report.gaps == () and report.checked == 0
    assert files_of(s.path) == before, "空库上校验建出了文件"
    s.close()


# ================================================================ 打开库时校验

def test_verify_runs_when_the_store_is_opened(tmp_path):
    """校验要能在**打开库时**跑——与线 3 的 I-IDS 同一时机（spec §6 第 2 条）。"""
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put_row(ANSWER_ONE, {"body_text": "x", "voteup_count": 10})
    s.fsync()
    s.close()

    plain = MultiModelStore(root)
    assert plain.opened_verify is None, "没要求就不该跑（也不该假装跑过）"
    plain.close()

    checked = MultiModelStore(root, verify_on_open=True)
    assert checked.opened_verify is not None
    assert checked.opened_verify.ok and checked.opened_verify.checked == 1
    checked.close()


def test_opening_a_broken_store_reports_it_instead_of_looking_clean(tmp_path):
    """打开时校验要真的读了盘：坏库重开之后 `opened_verify` 必须是不 ok 的。"""
    root = tmp_path / "mm"
    s = MultiModelStore(root)
    s.create()
    s.put_row(ANSWER_ONE, {"body_text": "x", "voteup_count": 10})
    s.drop_indexes_for_test()
    s.fsync()
    s.close()
    again = MultiModelStore(root, verify_on_open=True)
    assert again.opened_verify is not None and not again.opened_verify.ok
    assert again.opened_verify.gaps == (
        Gap(ANSWER_ONE, ("index:src_id", "index:voteup_count")),)
    again.close()


def test_verify_on_open_on_an_uncreated_directory_does_not_pretend(tmp_path):
    """没建库的空目录：`opened_verify` 是 `None`，需要 schema 的动作照旧当场报错。"""
    empty = MultiModelStore(tmp_path / "empty", verify_on_open=True)
    assert empty.opened_verify is None
    with pytest.raises(FileNotFoundError, match="缺 schema.json"):
        empty.verify()
    empty.close()


def test_verify_on_open_refuses_a_non_boolean(tmp_path):
    with pytest.raises(ValueError, match="verify_on_open 必须是 True/False"):
        MultiModelStore(tmp_path / "mm", verify_on_open=1)


# ================================================================ 接投影时的线要接对

def test_attach_projection_refuses_things_that_are_not_projections(store):
    with pytest.raises(ValueError, match="不能是 None"):
        store.attach_projection(None)

    class NoName:
        def kinds(self):
            return frozenset()

        def keys(self):
            return set()

        def contains(self, key):
            return False

    with pytest.raises(ValueError, match="name 必须是非空字符串"):
        store.attach_projection(NoName())

    class NoContains:
        name = "vector"

        def kinds(self):
            return frozenset({"answer"})

        def keys(self):
            return set()

    with pytest.raises(ValueError, match="没有 contains"):
        store.attach_projection(NoContains())
    assert store.projections == ("row",), "被拒的投影一个都不许留在库里"


def test_attach_projection_refuses_a_wire_that_identity_does_not_support(store, tmp_path):
    """`user` 在源数据里不可向量化：一个"向量投影"说它有 `user`，是接错线。"""
    wrong = VectorTable(write_vector_table(tmp_path / "v.ids", []), kinds=("user",))
    with pytest.raises(ValueError, match="user 不该有 'vector' 投影"):
        store.attach_projection(wrong)
    unknown = VectorTable(write_vector_table(tmp_path / "v.ids", []), kinds=("answerx",))
    with pytest.raises(ValueError, match="没有这种实体"):
        store.attach_projection(unknown)


def test_attach_projection_refuses_a_duplicate_name(store, tmp_path):
    store.attach_projection(VectorTable(write_vector_table(tmp_path / "v.ids", [])))
    with pytest.raises(ValueError, match="已经接过了"):
        store.attach_projection(VectorTable(write_vector_table(tmp_path / "v.ids", [])))
    assert store.projections == ("row", "vector")
    assert store.verify().unverified == ()


def test_a_provider_that_covers_only_some_kinds_leaves_the_rest_unverified(store, tmp_path):
    """"接了一个向量投影"不等于"每个可向量化的 kind 都有向量投影"。

    `question`/`article`/`pin` 在这个库里一条行都没有，但它们**也有**向量投影，
    而现在没有提供者覆盖它们 ⇒ 仍然要进 `unverified`（不能因为提供者认得 `answer`
    就当成全都认了）。
    """
    store.attach_projection(VectorTable(
        write_vector_table(tmp_path / "v.ids", [ANSWER_ONE, ANSWER_TWO]), kinds=("answer",)))
    report = store.verify()
    assert report.gaps == ()
    assert report.unverified == ("vector",)
    assert not report.fully_verified


# ================================================================ 图侧：边与 CSR

def test_a_clean_sealed_graph_has_no_reading(graph):
    assert graph_gaps(graph) == ()
    assert graph_gaps(graph, label="g.edges") == ()


def test_an_unsealed_graph_is_not_a_reading(tmp_path):
    """还没封存：CSR 本来就该没有——把它报成缺口就是误报。"""
    g = GraphSegment(tmp_path / "u.edges", create=True)
    g.add_edge(0, 1)
    assert not g.sealed
    assert graph_gaps(g, label="u.edges") == ()
    g.close()


def test_a_missing_direction_is_named(graph):
    """半份派生结构（崩在两次 `os.replace` 之间）要报出缺的是哪一份。"""
    graph.in_path.unlink()
    readings = graph_gaps(graph, label="g.edges")
    assert len(readings) == 1 and "缺 in" in readings[0]


def test_a_csr_with_the_right_count_but_the_wrong_entries_is_caught_row_by_row(graph):
    """**只比条目数挡不住它**：把一条边从节点 1 挪到节点 0，总数一个都不少，
    而"顺着节点 1 找得到那条出边"这件事已经不成立了。"""
    edges = graph.edge_records()
    nodes = {e.src for e in edges} | {e.dst for e in edges}
    entries = [(e.src, e.edge_id) for e in edges if e.edge_id != 2] + [(0, 2)]
    Path(graph.out_path).write_bytes(CSR(nodes, entries).to_bytes())
    readings = graph_gaps(graph, label="g.edges")
    assert len(readings) == 1 and "逐条对不上" in readings[0]
    assert "只有边段提到的节点 [1]" in readings[0], readings[0]
    assert "节点 0：边段说 [0, 1]、CSR 说 [0, 1, 2]" in readings[0], readings[0]


def test_a_corrupt_csr_file_is_reported_not_raised(graph):
    Path(graph.out_path).write_bytes(b"this is not a csr")
    readings = graph_gaps(graph, label="g.edges")
    assert len(readings) == 1 and "解不开" in readings[0]


def test_graph_gaps_refuses_none():
    with pytest.raises(ValueError, match="不能是 None"):
        graph_gaps(None)


def test_a_broken_csr_is_visible_through_the_store_report(store, graph):
    """图那一侧接到 `verify()` 上：实体级一条缺口都没有，报告仍然不 ok。"""
    Path(graph.out_path).write_bytes(CSR({0, 1, 2}, [(0, 0), (1, 1)]).to_bytes())
    store.attach_graph_segment(graph, name="follows")
    report = store.verify()
    assert report.gaps == ()
    assert not report.ok, "边与 CSR 对不上是 I-MODEL 的缺口"
    assert any("follows" in line for line in report.structural), report.structural


def test_a_healthy_graph_segment_adds_only_the_missing_node_mapping(store, graph):
    """健康的图段不该多出一条读数；而 `node` 映射段还没落 ⇒ 显式进 `unverified`。"""
    store.attach_graph_segment(graph)
    report = store.verify()
    assert report.structural == ()
    assert report.ok
    assert report.unverified == ("node", "vector")
    assert not report.fully_verified
    assert "nodes 映射段" in str(report)


def test_attach_graph_segment_refuses_things_that_are_not_graph_segments(store):
    with pytest.raises(ValueError, match="不能是 None"):
        store.attach_graph_segment(None)
    with pytest.raises(ValueError, match="没有 'out_path'"):
        store.attach_graph_segment(object())
    with pytest.raises(ValueError, match="没有 'edge_count'"):
        store.attach_graph_segment(type("Half", (), {
            "path": "x.edges", "out_path": "x.out", "in_path": "x.in",
            "sealed": False, "has_csr": False, "edge_records": list})())


def test_a_follow_only_store_says_the_graph_side_is_unverified(tmp_path):
    """一个只有 `follow` 的 schema：`follow` 该有的是图投影，而没有提供者 ⇒
    `unverified` 里必须出现 `graph`（不是静默的"验过了"）。"""
    s = MultiModelStore(tmp_path / "mm")
    s.create(schema={"follow": ("src_id", "kind")})
    report = s.verify()
    assert report.gaps == () and report.checked == 0
    assert report.unverified == ("graph",)
    assert not report.fully_verified
    s.close()


def test_the_report_shape_is_stable_and_printable(store):
    """`VerifyReport` 是拿给人读的：空报告也要印出读了什么。"""
    report = store.verify()
    assert isinstance(report, VerifyReport)
    assert "验了 3 条实体" in str(report)
    assert "投影命中 row=3" in str(report)
