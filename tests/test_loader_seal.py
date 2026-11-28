"""Task 20（spec §5.3.2）：**装载完成的库必须真的把派生邻接建出来**。

## 缺陷（真库实测，不是推的）

`build/mm_real/mm` 的图侧**只有 `follow.edges`（69,955 字节）**，没有 `follow.out` /
`follow.in`——而 CSR 是**封存时构建**的（spec §5.3），`seal_graph` 在生产路径上
**零调用方**（`git grep -n "seal_graph" -- src/ scripts/` 只有定义那一行 + 三处测试）。

**三处都不会报错**（读路径退回扫边段、`verify()` 不把"未封存"算成缺口、Task 14 的四条
验收判据里没有一条问派生邻接在不在）⇒ **一个全绿的空缺**。

## 这个文件钉的四件事

| # | 判据 | 什么样的错实现也能让它通过 | 这里怎么堵 |
|---|---|---|---|
| 1 | 装载完成的库盘上有**两张派生邻接**且与边段**逐条相符** | 只断"文件在"：写两个字节进去也过 | 直接解盘上的 `.out`/`.in`，逐节点比**边号列表**；再改**一条条目**（总数不变）看它红不红 |
| 2 | **默认不封**（`seal=False`） | 只断"seal=True 会封"：默认封了也过 | 同一个 raw 目录两次装载，一次不传、一次传 `seal=True`，比盘上的文件 |
| 3 | **未封存的库仍然能加边** | 只断"能加"：封存之后也能加的实现照样过（那说明"封存"这件事**没有约束力**，Issue 是"封了却还能改"） | 同一句 `put_edge` 打在两个库上：未封存的成功、封存过的**当场报错** |
| 4 | 取数动作真的**换了路**（**不靠计时**） | 只断"答案一样"：一个从来不读 CSR 的实现每句都过 | 用现成的三个计数器（`edge_reads` / `csr_lookups` / `csr_fallbacks`）读同一条查询前后 |

## 一处与计划文本不一样的读数（实测，见 G 条目）

计划 Step 5 写"封存后同一条查询 `edge_reads` **不涨**"——**实测不成立**：CSR 那条路
也要把**命中的那几条**读出来（`_neighbors` 的 CSR 分支对每个边号调一次 `edge_at`），
所以 `edge_reads` 涨的是**命中条数**（真库那次：+40），不是 0。
不涨的只有"读了**全部**边记录"那件事：退回扫边段读 E 条，走 CSR 读 k 条。
所以下面那条断言钉的是 **k < E**（并且逐个数钉住 k），而不是"== 0"。
"""
from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import EDGE_SUFFIX, MultiModelStore, graph_gaps
from sentidb.relational import loader
from sentidb.storage.csr import CSR
from sentidb.storage.graph_segment import GraphSegment

# ---------------------------------------------------------------- 夹具口径
#
# 三条关注边（u1→u2 / u1→u3 / u2→u3），刻意让三个节点的度数各不相同，
# 好让"取数动作"那个读数**有区别**：
#   节点 u1：出 2、入 0     节点 u2：出 1、入 1     节点 u3：出 0、入 2
# 于是同一条"查 u1 的出邻居"：退回扫边段读 **3** 条，走 CSR 读 **2** 条。
FOLLOWER, FIRST, SECOND = "u1", "u2", "u3"


def _write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _raw(tmp_path, name="raw", *, edges=True):
    """一份最小 `raw/`：三张行段表都非空（`user` / `question` / `answer`）+ 三条关注边。

    `edges=False` 时一条关注边都不写——那种装载**产出的是零个边段**（盘上没有
    `follow.edges`），它是"封存该封几个关系"这个口径唯一看得见的差别。
    """
    raw = tmp_path / name
    raw.mkdir()
    _write_json(raw / f"{FOLLOWER}__profile_p0.json",
                {"id": FOLLOWER, "url_token": FOLLOWER, "name": "我",
                 "follower_count": 2, "answer_count": 0})
    _write_json(raw / f"{FIRST}__profile_p0.json", {"id": FIRST, "name": "甲"})
    _write_json(raw / "a1__answer_detail_p0.json",
                {"id": 101, "content": "<p>地震来了先躲桌子下。</p>",
                 "voteup_count": 300, "created_time": 1, "updated_time": 2,
                 "question": {"id": 1, "title": "地震来了怎么办"},
                 "author": {"id": FIRST}})
    if not edges:
        return raw
    _write_json(raw / f"{FOLLOWER}__followees_p0.json",
                {"data": [{"id": FIRST, "name": "甲"}, {"id": SECOND, "name": "乙"}]})
    _write_json(raw / f"{FIRST}__followees_p0.json", {"data": [{"id": SECOND}]})
    return raw


def _load(tmp_path, *, seal, name="mm"):
    """走**生产那条路**建库并装载（`create_multimodel_store` + `load_all_multimodel`）。"""
    raw = _raw(tmp_path, name=f"raw-{name}")
    store = loader.create_multimodel_store(tmp_path / name,
                                           embedding=HashingEmbedding(128))
    counts = loader.load_all_multimodel(store, raw, seal=seal)
    return store, raw, counts


def _csr_paths(store):
    return GraphSegment.csr_paths_of(store.path / f"follow{EDGE_SUFFIX}")


# ================================================================ Step 1：开关本身


def test_the_seal_switch_defaults_to_leaving_the_library_unsealed(tmp_path):
    """默认 `seal=False`：**不封存**，盘上没有派生邻接。

    这条钉的是"默认"这两个字，而不是"能不能封"——`load_all_multimodel` 可以被调用
    多次（分阶段装载），默认封存会让第二次装载撞上"封存之后不许再加边"。
    """
    store, _raw_dir, counts = _load(tmp_path, seal=False)
    try:
        out_path, in_path = _csr_paths(store)
        assert not out_path.is_file() and not in_path.is_file(), (
            "默认装载不许在盘上留下派生邻接（它就是'还没装完'的正常状态）")
        segment = store._graph_segs["follow"]
        assert not segment.sealed and not segment.has_csr
        assert store.verify().ok, "未封存不是缺口（spec §5.3.2 的裁定，代码里早就答了）"
        assert counts["seal_entries"] == 0, (
            "没封存 ⇒ 这一格必须是 0；不为 0 说明封存是默认发生的")
        assert store.edge_count("follow") == 3
    finally:
        store.close()


def test_seal_true_builds_both_derived_adjacencies(tmp_path):
    """`seal=True` 真的在盘上建出两份 `.out`/`.in`，而且返回了条目数（出 + 入）。

    条目数是**现成的读数**（`GraphSegment.seal()` 的返回值）：3 条边 × 2 个方向 = 6。
    """
    store, _raw_dir, counts = _load(tmp_path, seal=True)
    try:
        out_path, in_path = _csr_paths(store)
        assert out_path.is_file() and in_path.is_file(), (
            "装载完成的库盘上必须有两张派生邻接（spec §5.3.2 的验收判据）")
        assert out_path.stat().st_size > 0 and in_path.stat().st_size > 0
        segment = store._graph_segs["follow"]
        assert segment.sealed and segment.has_csr
        assert counts["seal_entries"] == 6, "3 条边 × 2 个方向"
        assert store.verify().ok
        # 幂等：再封一次读数一样（`seal()` 只是重建 CSR 再置标记）
        assert store.seal_graph("follow") == 6
    finally:
        store.close()


# ================================================================ 判据 1：逐条相符


def test_the_two_derived_adjacencies_match_the_edge_segment_row_by_row(tmp_path):
    """装载完成的库：两份派生邻接**与边段逐条相符**（复用 Task 6 那套对拍读数）。

    "文件在"不是判据：写两个字节进去也"在"。这里直接解盘上那两份，
    **逐节点比边号列表**——把某一条条目从节点 A 挪到节点 B（总数一条不少）在这里红。

    最后那一半是**反证**（这条对拍不是恒真的）：改一条条目、总数不变，
    `graph_gaps` 与 `verify()` 都必须报出来。
    """
    store, _raw_dir, _counts = _load(tmp_path, seal=True)
    try:
        segment = store._graph_segs["follow"]
        records = segment.edge_records()
        out_path, in_path = _csr_paths(store)
        out = CSR.from_bytes(out_path.read_bytes(), where="follow.out")
        into = CSR.from_bytes(in_path.read_bytes(), where="follow.in")

        nodes = {user: store.node_of(EntityKey("user", user))
                 for user in (FOLLOWER, FIRST, SECOND)}
        for user, node in nodes.items():
            want_out = sorted(r.edge_id for r in records if r.src == node)
            want_in = sorted(r.edge_id for r in records if r.dst == node)
            assert sorted(out.of(node)) == want_out, f"出邻接与边段不符（{user}）"
            assert sorted(into.of(node)) == want_in, f"入邻接与边段不符（{user}）"
        # 逐个数钉住：u1 出 2 入 0；u2 出 1 入 1；u3 出 0 入 2
        assert [len(out.of(nodes[FOLLOWER])), len(into.of(nodes[FOLLOWER]))] == [2, 0]
        assert [len(out.of(nodes[FIRST])), len(into.of(nodes[FIRST]))] == [1, 1]
        assert [len(out.of(nodes[SECOND])), len(into.of(nodes[SECOND]))] == [0, 2]
        # 两个方向声明的节点集合一样，条目数 = 边数
        assert len(out) == len(into) == 3
        assert out.n_entries == into.n_entries == len(records) == segment.edge_count == 3

        assert graph_gaps(segment, label=f"follow{EDGE_SUFFIX}") == (), (
            "库自己的 Task 6 对拍读数（`verify()` 的 structural 就是它）")
        assert store.verify().structural == ()

        # 反证：总数不变地把边 0 从节点 u2 挪到节点 u2 之外的节点上
        entries = [(nodes[FIRST], 0), (nodes[FOLLOWER], 1), (nodes[FIRST], 2)]
        out_path.write_bytes(CSR(set(nodes.values()), entries).to_bytes())
        report = store.verify()
        assert not report.ok and any("逐条对不上" in line for line in report.structural), (
            f"改了一条条目却没报出来：{report.structural}")
        segment.rebuild_csr()
        assert store.verify().ok, "CSR 是派生的：重建之后必须重新 ok"
    finally:
        store.close()


# ================================================================ 判据 2：还能加边


def test_an_unsealed_library_still_takes_edges_and_a_sealed_one_refuses(tmp_path):
    """**未封存的库仍然能加边**——而封存过的那个**当场拒**。

    两半缺一不可：只断"未封存能加"，一个**根本没实现封存约束**的实现照样全绿，
    而那种实现的盘上会留下一份过期 CSR（查询少几条边、不报错）。
    两句 `put_edge` 打在两个库上，差别只来自"封没封"。
    """
    open_store, _raw_dir, _counts = _load(tmp_path, seal=False, name="open")
    sealed_store, _raw_dir2, _counts2 = _load(tmp_path, seal=True, name="sealed")
    try:
        # ① 未封存：照旧能加（这一条就是"默认不封"的用处）
        assert open_store.put_edge("follow", SECOND, FOLLOWER) >= 0
        assert open_store.edge_count("follow") == 4
        assert open_store.verify().ok, "加完边照样验得过（未封存时 CSR 不是事实来源）"
        out_path, in_path = _csr_paths(open_store)
        assert not out_path.is_file() and not in_path.is_file()

        # ② 封存过的：同一句话当场报错，而且**不许留下半个字节**
        with pytest.raises(ValueError, match="已经封存"):
            sealed_store.put_edge("follow", SECOND, FOLLOWER)
        assert sealed_store.edge_count("follow") == 3, "报错之后边段不许长"
        assert sealed_store.orphan_tail_bytes() == 0, "失败那一笔要整笔回滚"
        assert sealed_store.verify().ok
    finally:
        open_store.close()
        sealed_store.close()


# ================================================================ 判据 3：换了取数路


def test_sealing_moves_the_query_off_the_scan_path_without_any_timing(tmp_path):
    """同一条查询：封存**前**走退回分支，封存**后**走 CSR（**不靠计时**）。

    读数用现成的三个计数器（`graph_segment.py` 里写着它们"就是为这条判据存在的"）：

    * 封存前：`csr_fallbacks +1`、`csr_lookups` 不动（本来就是 0）、
      `edge_reads +3`（退回扫边段要读**全部**边记录）；
    * 封存后：`csr_lookups +1`、`csr_fallbacks` 不动、`edge_reads +2`——
      **命中的两条**，而不是 0：CSR 那条路也要把命中的边读出来
      （计划 Step 5 写"不涨"，**实测不成立**，见模块 docstring）。

    "答案一样"这一半也要断：换了路不许换结果。
    """
    store, _raw_dir, _counts = _load(tmp_path, seal=False)
    try:
        segment = store._graph_segs["follow"]
        edges = segment.edge_count
        assert edges == 3

        before = (segment.edge_reads, segment.csr_lookups, segment.csr_fallbacks)
        answer = store.out_neighbors(FOLLOWER)
        after = (segment.edge_reads, segment.csr_lookups, segment.csr_fallbacks)
        assert [key.src_id for key in answer] == [FIRST, SECOND]
        assert segment.csr_fallbacks - before[2] == 1, "没有 CSR 就该退回扫边段"
        assert segment.csr_lookups == before[1] == 0, "没有 CSR 却记了一次 CSR 查询"
        assert segment.edge_reads - before[0] == edges, (
            f"退回扫边段要读**全部** {edges} 条边记录")

        store.seal_graph("follow")
        mark = (segment.edge_reads, segment.csr_lookups, segment.csr_fallbacks)
        again = store.out_neighbors(FOLLOWER)
        now = (segment.edge_reads, segment.csr_lookups, segment.csr_fallbacks)
        assert [key.src_id for key in again] == [key.src_id for key in answer], (
            "CSR 是派生的：换了取数路，答案必须一样")
        assert segment.csr_lookups - mark[1] == 1, "封存之后这次查询没走 CSR"
        assert segment.csr_fallbacks == mark[2], "CSR 在，不许再退回扫边段"
        assert segment.edge_reads - mark[0] == 2, (
            "走 CSR 只读**命中的那 2 条**（不是 0，也不是全部 3 条）")
        assert segment.edge_reads - mark[0] < edges, "走 CSR 必须比扫边段便宜"
    finally:
        store.close()


# ================================================================ 边界：空关系


def test_sealing_only_touches_relations_which_already_have_an_edge_segment(tmp_path):
    """封存**不发明文件**：库里只有 `follow` 有边 ⇒ 只建 `follow` 那两份。

    `seal_graph` 内部用的是 `_edge_segment(…, create=True)`——照着 `EDGE_KINDS` 全体
    封一圈，会给还没有边的关系也建出一段空边段 + 两份空 CSR。那是装载器**发明**了
    库里没有的东西，而"盘上多出来的文件"正是本线其它判据要抓的状态。
    """
    store, _raw_dir, _counts = _load(tmp_path, seal=True)
    try:
        assert store.edge_relations() == ("follow",)
        others = sorted(name for name in ("likes",)
                        if (store.path / f"{name}{EDGE_SUFFIX}").is_file())
        assert others == [] and store.unregistered_edges == []
        assert sorted(p.suffix for p in store.path.glob("follow.*")) == [".edges", ".in", ".out"]
    finally:
        store.close()


def test_sealing_an_edgeless_load_invents_no_edge_segment(tmp_path):
    """一条关注边都没有的装载：`seal=True` **什么文件都不建**（连边段都不建）。

    这是 `edge_relations()` 的口径（"**盘上有边段**的关系"而不是"注册过哪些关系"）
    **唯一看得见的差别**：库里注册的关系是 `follow`，而这次装载没有产出边段 ⇒
    该封的是"零个关系"。照注册表封一圈的实现会在这里建出 `follow.edges` + 两份空 CSR
    ——**装载器发明了库里没有的东西**，而"盘上多出来的文件"正是本线其它判据要抓的状态。

    **为什么它不能并进上一条**（实测，不是推的）：上一条那个库**有**边段，于是
    "照注册表封"与"照盘上封"在它上面**读数一模一样**——把 `edge_relations()` 改成
    `tuple(sorted(EDGE_KINDS))` 的变异体在那条用例上**活了下来**（今天 `EDGE_KINDS`
    只有 `follow` 一个关系），补上这一条才杀掉它。
    """
    raw = _raw(tmp_path, edges=False)
    store = loader.create_multimodel_store(tmp_path / "mm", embedding=HashingEmbedding(128))
    try:
        counts = loader.load_all_multimodel(store, raw, seal=True)
        assert store.edge_relations() == (), (
            "这次装载没有产出边段 ⇒ 一个关系都不该封")
        assert counts["seal_entries"] == 0
        assert store.edge_count("follow") == 0
        assert sorted(p.name for p in store.path.glob("follow*")) == [], (
            "封存不许把没有边的边段建出来")
        assert sorted(p.name for p in store.path.glob("*.out")) == []
        assert sorted(p.name for p in store.path.glob("*.in")) == []
        assert store.verify().structural == ()
    finally:
        store.close()


# ================================================================ Step 3：附带读数
#
# spec §5.3.2 那条裁定的**附带读数**："封存**不改变** `verify()` 的输出"——
# 未封存返回 `()`、封存且 CSR 逐条相符也返回 `()`。**这条正是那个空缺能一直全绿的原因**：
# 校验器只问"封存过的那些对不对"，而没有任何人问"该封存的封存了没有"。
# 它同时是一条**必须钉住**的性质：封存若改变了校验结论，"装载完成后封存"就会变成
# 一次有副作用的动作，而调用方会开始怀疑该不该封。


def test_sealing_does_not_change_what_verify_reports(tmp_path):
    """同一个 raw 建两个库（封 / 不封）：`verify()` 的输出**逐字相同**。

    "输出一样"这一半单独拿出来是**恒真**的——一个**从不看 CSR** 的校验器也满足它。
    所以后半段是**正面读数**：把封存那个库的 `.out` 改坏（条目总数一条不变、
    只把边挪到别的节点上），`verify()` 必须报出来，而未封存那个库照样不报
    （"未封存"不是缺口，spec §5.3.2 的裁定第 1 句）。
    """
    unsealed, _raw1, _c1 = _load(tmp_path, seal=False, name="open")
    sealed, _raw2, _c2 = _load(tmp_path, seal=True, name="sealed")
    try:
        before, after = unsealed.verify(), sealed.verify()
        assert str(before) == str(after), (
            "封存改变了 verify() 打印出来的东西——那会让'装载完成后封存'变成有副作用的动作")
        fields = ("ok", "fully_verified", "checked", "gaps", "structural",
                  "unverified", "projections")
        assert [getattr(before, name) for name in fields] == \
               [getattr(after, name) for name in fields]
        assert before.ok and before.structural == ()

        # 正面读数：封存那个库的 verify **真的在逐条对拍**（不是"两句话都不看 CSR"）
        nodes = [sealed.node_of(EntityKey("user", user))
                 for user in (FOLLOWER, FIRST, SECOND)]
        out_path, _in_path = _csr_paths(sealed)
        out_path.write_bytes(CSR(set(nodes), [(nodes[0], 0), (nodes[0], 1),
                                              (nodes[0], 2)]).to_bytes())
        broken = sealed.verify()
        assert not broken.ok and broken.structural, (
            "改坏了 CSR 而 verify() 什么都没说 ⇒ 上面那句'输出相同'是恒真的")
        assert unsealed.verify().structural == (), (
            "未封存不是缺口：读路径退回扫边段，答案照样对")
    finally:
        unsealed.close()
        sealed.close()


# ================================================================ Step 2：生产那条路
#
# 上面那些判据钉的是**装载器**（`load_all_multimodel` 的开关）。而 Task 20 的缺陷
# 长在**调用方**上——所以生产路径自己也得有一条能跑的判据，否则"装载完成的库有派生
# 邻接"这句话只对测试夹具成立（那正是这次要治的那个形状）。

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _script_module(name):
    """把 `scripts/<name>.py` 当模块导入。

    两个脚本在 import 时只做 `sys.path.insert(…/src)` 与常量定义（`main()` 有
    `if __name__ == "__main__"` 那道闸），所以导入它们既不建库也不打印。
    """
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_script_seals_the_library_it_fills(tmp_path):
    """**真库那条迁移路**真的封存：`migrate_line5_task14.migrate_into`。

    `main()` 需要真数据（实测 381 秒），跑不进用例；所以判据钉在它**装载那一步**的
    落点上，而 `main()` 调的就是这个函数（下一半钉住这件事）。
    """
    migrate = _script_module("migrate_line5_task14")
    store = loader.create_multimodel_store(tmp_path / "mm", embedding=migrate.MM_MODEL)
    try:
        counts = migrate.migrate_into(store, _raw(tmp_path))
    finally:
        store.close()
    out_path, in_path = GraphSegment.csr_paths_of(tmp_path / "mm" / f"follow{EDGE_SUFFIX}")
    assert out_path.is_file() and in_path.is_file(), (
        "生产迁移脚本装完的库盘上必须有两张派生邻接")
    assert counts["seal_entries"] == 6, "3 条边 × 2 个方向（出 + 入）"


def _load_calls(source):
    """源码里所有 `*.load_all_multimodel(…)` 调用节点（**按 AST 数，不按字形数**）。

    文本计数会把 docstring / 注释里提到的那一句也算进去——于是**别人写一句文档就能把
    这条用例改红**，而那不是缺陷。这里问的是"**代码里**有几处装载调用"，那是语法结构。
    """
    return [node for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "load_all_multimodel"]


def _calls_in_main(source, name):
    """`main()` 函数体里对 `name` 的调用节点（同样按 AST）。"""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == "main":
            return [call for call in ast.walk(node)
                    if isinstance(call, ast.Call) and getattr(call.func, "id", None) == name]
    raise AssertionError("这个脚本里没有 main()")


def test_the_migration_script_has_exactly_one_load_call_and_main_uses_it():
    """`main()` 真的走 `migrate_into`——否则上面那条判据与生产路径无关。

    **口径**：数的是 **AST 里的调用节点**，不是文本——"按字形数"会让一次写文档把用例
    改红，而那不是缺陷。它保证三件事：脚本里**只有一处装载调用**、`main()` **真的调了**
    `migrate_into`、那一处调用**带着 `seal=True`**。

    为什么要它：上面那条是行为读数，但它测的是 `migrate_into` 这个函数；有人把
    `main()` 改成"另写一处 `load_all_multimodel(store, RAW)`（不带 seal）"时，
    只有这一条会红。两条合起来封住两种退化：**把 `seal=True` 去掉**（两条都红）、
    **绕开 `migrate_into` 另写一处装载**（这一条红）。
    """
    source = (SCRIPTS / "migrate_line5_task14.py").read_text(encoding="utf-8")
    calls = _load_calls(source)
    assert len(calls) == 1, (
        f"装载调用只许有一处（`migrate_into` 里那一处），实测 {len(calls)} 处")
    assert any(keyword.arg == "seal" and getattr(keyword.value, "value", None) is True
               for keyword in calls[0].keywords), "那一处装载调用必须写 `seal=True`"
    assert len(_calls_in_main(source, "migrate_into")) == 1, "main() 必须走 migrate_into"


def test_the_demo_script_builds_a_sealed_library_end_to_end(tmp_path, monkeypatch, capsys):
    """README 那个秒级小库：**走脚本自己那条路**建出来的就是封存过的库。

    这一条什么都不 mock（`prepare` / `write_demo_raw` / 建库 / 装载 / 封存全真跑，
    几百毫秒）——它就是 README 第一条命令底下那个库。
    """
    demo = _script_module("make_mm_demo")
    target = tmp_path / "demo"
    monkeypatch.setattr(sys, "argv", ["make_mm_demo.py", str(target)])
    assert demo.main() == 0
    capsys.readouterr()                    # 脚本自己会打印，这条用例不看它的输出

    out_path, in_path = GraphSegment.csr_paths_of(target / f"follow{EDGE_SUFFIX}")
    assert out_path.is_file() and in_path.is_file(), (
        "演示库也是'装载完成的库'——它与真库同形的价值就在这里")
    assert out_path.stat().st_size > 0 and in_path.stat().st_size > 0

    store = MultiModelStore(target)
    try:
        assert store.verify().ok
        assert store.edge_relations() == ("follow",), "封存不许给没有边的关系造出文件"
        assert store.edge_count("follow") == 2
    finally:
        store.close()
