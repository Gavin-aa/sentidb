"""三模型的**独立出口**（子项目 0.5）：`mm-vector` / `mm-graph` 的行为判据。

spec：`docs/superpowers/specs/2026-11-04-sentidb-three-models-export.md` §5 的
V1–V7（向量）与 G1–G9（图）。

## 这一组判据钉的是什么

* **V1 / V2：来源与模型**——`--similar` 与 `--vector` **恰好一个**；没有模型却给
  `--similar` ⇒ **3**（**不许**静默降级成 hash：那会给出"看起来正常"的假读数）。
* **V3：拓扑**——向量是已知的，所以"谁第一、几分"可以逐字钉住；打分方向反了 / 未归一
  当场红。
* **V4：`-k` 的三个边界**——`2` 恰好两行、`0` 只数不列、负数 ⇒ 3。
* **V5：只返回活行**——删掉第一名（墓碑）⇒ 它不出现、第二名顶上来。
* **V6：`--kind`**——给了只在该 kind 内；不给 ⇒ **跨 kind**（表里带 `kind` 列）。
* **V7：`--workspace`**——区内 1 条 vs 全库 6 条；并且**必须**打出 `D-54` 的提示行。
  **V7b** 是机制读数：`-k 1` 且全库第一名在区外 ⇒ **0 行**（证明过滤发生在 top-k
  **之后**，而不是把"取景"改成"先过滤"）。

## 图那一侧（G1–G9）的真值

G4 的真值来自**临时 SQLite 的 `WITH RECURSIVE`**（spec §11 原则 4：独立实现）。
自己跟自己对拍只能证明"两条路一样错"。G3 专门区分两个量：

| 量 | 定义 |
|---|---|
| "恰好 k 步可达" | 长度**恰好** k 的路径的终点（起点可再现、同一节点可在多跳重复计数） |
| **"最短距离恰好 k"** | 每个节点只出现一次，落在它**第一次到达**的那一层（本命令的语义） |

## 夹具

一个 `app.db`（alice=**admin**、bob=user）+ 一个**真的**多模型库：
5 条 `answer`（向量已知、互不相同）、1 条 `question`（用来验跨 kind）、5 个 `user`
（`url_token` 是人能读的名字）+ 一组 `follow` 边（含环、自环、孤立点）。
库**不记模型**（`create_multimodel_store` 不传 `embedding`）⇒ `--vector` 那条路
不需要模型；V2 的"没有模型"现场就是它。
"""
from __future__ import annotations

import re
import sqlite3

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.identity import EntityKey
from sentidb.multimodel import DeleteOp, MultiModelStore
from sentidb.relational import loader

DIM = 6

#: 5 条回答的向量：与查询 `e0 = [1,0,0,0,0,0]` 的余弦是 1.0 / 0.8 / 0.6 / 0 / 0。
ANSWER_VECTORS = {
    1001: [1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    1002: [0.8, 0.6, 0.0, 0.0, 0.0, 0.0],
    1003: [0.6, 0.8, 0.0, 0.0, 0.0, 0.0],
    1004: [0.0, 0.0, 1.0, 0.0, 0.0, 0.0],
    1005: [0.0, 0.0, 0.0, 1.0, 0.0, 0.0],
}
QUESTION = 3001
QUESTION_VECTOR = [0.0, 0.0, 0.0, 0.0, 1.0, 0.0]

#: 人能读的 `url_token` → 32 位 hex 的 `user_id`（装载器 schema 的主码）。
TOKENS = {
    "alpha": f"{0x11:032x}",
    "bravo": f"{0x22:032x}",
    "charlie": f"{0x33:032x}",
    "delta": f"{0x44:032x}",
    "echo": f"{0x55:032x}",
}
BY_TOKEN = {token: src_id for token, src_id in TOKENS.items()}

#: G2 的单链 / G3 的"B 两跳可达但最短 1 跳" / 环 / 自环 / 孤立点，全在这一组边上。
#: `alpha→bravo`、`alpha→charlie`、`charlie→bravo` 就是 G3 的形状。
EDGES = (
    ("alpha", "bravo"),
    ("alpha", "charlie"),
    ("charlie", "bravo"),
    ("bravo", "delta"),
    ("delta", "alpha"),
    ("alpha", "alpha"),
    ("delta", "echo"),
)

D54_HINT = "⚠️ 区外成员可能占用 k 的名额（D-54）"


# ---------------------------------------------------------------- 夹具


def _make_store(path):
    """真的小多模型库：5 条 answer + 1 条 question + 5 个 user + 一组 follow 边。"""
    store = loader.create_multimodel_store(path)          # **不记模型**
    for src_id, vector in ANSWER_VECTORS.items():
        store.put(EntityKey("answer", src_id),
                  row={"author_id": TOKENS["alpha"], "question_id": QUESTION,
                       "body_text": f"正文 {src_id}", "voteup_count": 0,
                       "comment_count": 0, "created_at": src_id},
                  vector=list(vector))
    store.put(EntityKey("question", QUESTION),
              row={"title": "问题 3001", "created_at": 1},
              vector=list(QUESTION_VECTOR))
    for token, src_id in TOKENS.items():
        store.put_row(EntityKey("user", src_id),
                      {"url_token": token, "name": token, "headline": "",
                       "follower_count": 0, "answer_count": 1})
    for left, right in EDGES:
        store.put_edge("follow", BY_TOKEN[left], BY_TOKEN[right])
    store.close()
    return path


class Env:
    """一个 `app.db`（alice=admin、bob=user）+ 一个真的多模型库。"""

    def __init__(self, app_db, alice, bob, store, cli) -> None:
        self.app_db = app_db
        self.alice = alice
        self.bob = bob
        self.store = store
        self.cli = cli

    # ---- 身份 ----
    def login(self, principal_id: int, *, store=None):
        """**真的**建一份凭据（身份规则是"恰好一个有效 session"）。"""
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        target = self.store if store is None else store
        return appdb.write_session(self.app_db, principal_id, store=target)

    # ---- 两条新命令 ----
    def vector(self, *argv: str):
        return self.cli("mm-vector", "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def graph(self, *argv: str, store=None):
        return self.cli("mm-graph", "--store", str(self.store if store is None else store),
                        "--app-db", str(self.app_db), *argv)

    # ---- 语料 / 旁路库 ----
    def store_handle(self):
        return MultiModelStore(self.store)

    def conn(self):
        return appdb.connect(self.app_db)

    def create_workspace(self, name: str) -> str:
        code, out, err = self.cli("mm-workspace", "--store", str(self.store),
                                  "--app-db", str(self.app_db), "--create", name)
        assert code == 0, (out, err)
        found = re.search(r"ws_[0-9a-f]{8}", out)
        assert found is not None, out
        return found.group(0)

    def ws_add(self, kind: str, src_id: str, ws_id: str) -> None:
        code, out, err = self.cli("mm-ws-add", kind, src_id, "--workspace", ws_id,
                                  "--store", str(self.store),
                                  "--app-db", str(self.app_db))
        assert code == 0, (out, err)

    def audit_count(self) -> int:
        connection = self.conn()
        try:
            return int(connection.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
        finally:
            connection.close()

    def head(self) -> int:
        handle = self.store_handle()
        try:
            return int(handle.head)
        finally:
            handle.close()


@pytest.fixture
def cli(capsys, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture
def env(tmp_path, cli) -> Env:
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    connection = appdb.connect(app_db)
    try:
        bob = appdb.create_principal(connection, "bob", "pw-bob")
        connection.commit()
    finally:
        connection.close()
    store = _make_store(tmp_path / "store")
    env = Env(app_db=app_db, alice=alice, bob=bob, store=store, cli=cli)
    env.login(alice)                       # `mm-*` 一律要求登录（X3）；默认以 admin 跑
    return env


# ---------------------------------------------------------------- 小工具


def _cells(line: str) -> list[str]:
    """表格的一行 → 各格（`_table` 用**两格以上空白**分列）。"""
    return re.split(r"\s{2,}", line.strip())


def _vector_rows(out: str) -> list[list[str]]:
    """`mm-vector` 的数据行（跳过提示行 / 表头 / `#` 汇总）。"""
    rows = []
    for line in out.splitlines():
        if not line.strip() or line.startswith("#") or line.startswith("⚠️"):
            continue
        cells = _cells(line)
        if cells[0] == "score":
            continue
        rows.append(cells)
    return rows


def _vector_ids(out: str) -> list[str]:
    return [row[2] for row in _vector_rows(out)]


def _fmt_vector(vector) -> str:
    return ",".join(f"{component:g}" for component in vector)


def _graph_rows(out: str) -> list[tuple[int, str]]:
    """`mm-graph` 分层模式的数据行：`(层号, token)`（跳过表头与 `#` 汇总）。

    2026-11-14（D-01 的形状降级）：表从 `层 token` 两列变**四列**
    `层 kind src_id url_token`——`kind` / `src_id` 是身份，`url_token` 降为显示名。
    这里要的是显示名，所以取第 4 格。
    """
    rows = []
    for line in out.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        cells = _cells(line)
        if cells[0] == "层":
            continue
        rows.append((int(cells[0]), cells[3]))
    return rows


def _layers(out: str) -> dict[int, set[str]]:
    layers: dict[int, set[str]] = {}
    for layer, token in _graph_rows(out):
        layers.setdefault(layer, set()).add(token)
    return layers


def _path_tokens(out: str) -> list[str]:
    """最短路那一行 `路径（N 跳）：A → B → C` 的节点序列。"""
    for line in out.splitlines():
        if line.startswith("路径（"):
            return [part.strip() for part in line.split("：", 1)[1].split("→")]
    raise AssertionError(f"输出里没有路径行：\n{out}")


def _options(name: str) -> set[str]:
    """注册表里某条子命令的参数名（与 `tests/test_authz.py` 的 `_options` 同一口径）。"""
    from sentidb import cli as cli_module

    parser = cli_module._build_parser()
    for action in parser._actions:
        if hasattr(action, "choices") and isinstance(action.choices, dict):
            sub = action.choices[name]
            return {option for item in sub._actions for option in item.option_strings}
    raise AssertionError("parser 里没有子命令注册表")


# ---------------------------------------------------------------- T-1：V1–V7


def test_v1_exactly_one_vector_source(env):
    """**V1**：`--similar` 与 `--vector` **恰好给一个**；都不给 / 都给 ⇒ **3**。

    红的样子：缺省成某个来源 ⇒ 退 0 并返回一堆结果 ⇒ 红。
    """
    both = ("--similar", "正文 1001", "--vector", _fmt_vector(ANSWER_VECTORS[1001]))
    for argv in ((), both):
        code, out, err = env.vector(*argv)
        assert code == 3, (argv, out, err)
        assert "--similar" in err and "--vector" in err, (argv, err)
        assert _vector_rows(out) == [], (argv, out)


def test_v2_similar_without_a_model_is_refused_not_silently_hashed(env):
    """**V2**：没有模型却给 `--similar` ⇒ **3** + 提到 `--embedding` / `--vector`。

    两个**正控制**：同一个库上 `--vector`（不要模型）能跑；`--similar --embedding hash`
    也能跑——证明这条命令不是"一律拒"，拒的只是"没有模型却要算文本向量"那一格。
    红的样子：静默用 hash 算 ⇒ 返回一堆"看起来正常"的结果 ⇒ 红（**假读数**）。
    """
    code, out, err = env.vector("--similar", "正文 1001")
    assert code == 3, (out, err)
    assert "--embedding" in err and "--vector" in err, err
    assert _vector_rows(out) == [], out

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]))
    assert code == 0, (out, err)
    assert _vector_ids(out)[0] == "1001", out

    code, out, err = env.vector("--similar", "正文 1001", "--embedding", "hash")
    assert code == 0, (out, err)
    assert _vector_rows(out), out


def test_v3_topology_the_query_vector_ranks_itself_first(env):
    """**V3**：给 1003 自己的向量 ⇒ 1003 第一、`score == 1.0000`；名次按已知余弦排。

    红的样子：打分方向反了 ⇒ 最不像的排第一；未归一 ⇒ 自己那格不是 1.0000。
    """
    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1003]))
    assert code == 0, (out, err)
    rows = _vector_rows(out)
    assert [row[2] for row in rows[:3]] == ["1003", "1002", "1001"], out
    assert rows[0][0] == "1.0000", out
    assert rows[1][0] == "0.9600", out
    assert rows[2][0] == "0.6000", out

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]))
    assert code == 0, (out, err)
    assert _vector_ids(out)[0] == "1001", out
    assert _vector_rows(out)[0][0] == "1.0000", out


def test_v4_k_boundaries(env):
    """**V4**：`-k 2` ⇒ 恰好 2 行且是前 2 名；`-k 0` ⇒ 0 行 + 候选数；`-k -1` ⇒ 3。

    红的样子：把 `-k 0` 当"不限"⇒ 列出全部 ⇒ 红。
    """
    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]), "-k", "2")
    assert code == 0, (out, err)
    assert _vector_ids(out) == ["1001", "1002"], out

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]), "-k", "0")
    assert code == 0, (out, err)
    assert _vector_rows(out) == [], out
    assert "候选 6 条" in out, out

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]), "-k", "-1")
    assert code == 3, (out, err)
    assert "-k" in err, err


def test_v5_a_deleted_entity_never_comes_back(env):
    """**V5**：删掉第一名（墓碑）⇒ 它**不出现**、第二名顶上来。

    红的样子：从 `vectors.ids` 全量枚举（死行复活）⇒ 它还在 ⇒ 红。
    """
    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]))
    assert code == 0 and _vector_ids(out)[0] == "1001", (out, err)

    handle = env.store_handle()
    try:
        handle.delete_many([DeleteOp(EntityKey("answer", 1001))])
    finally:
        handle.close()

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]))
    assert code == 0, (out, err)
    ids = _vector_ids(out)
    assert "1001" not in ids, out
    assert ids[0] == "1002", out


def test_v6_kind_filter_and_cross_kind(env):
    """**V6**：`--kind answer` ⇒ 只有 answer；不给 ⇒ **跨 kind** 且表头有 `kind` 列。

    红的样子：不给 kind 时只查一个 kind（写死 answer）⇒ question 不出现 ⇒ 红；
    未知 kind 返回空表 + 0 ⇒ 红（**拒绝必须与空集分得开**）。
    """
    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]))
    assert code == 0, (out, err)
    assert _cells(out.splitlines()[0]) == ["score", "kind", "src_id", "摘要"], out
    assert {row[1] for row in _vector_rows(out)} == {"answer", "question"}, out

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]),
                                "--kind", "answer")
    assert code == 0, (out, err)
    assert len(_vector_rows(out)) == 5, out
    assert {row[1] for row in _vector_rows(out)} == {"answer"}, out

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]),
                                "--kind", "nosuchkind")
    assert code == 3, (out, err)
    assert "nosuchkind" in err and "answer" in err, err
    assert _vector_rows(out) == [], out


def test_v7_workspace_scope_and_the_d54_hint(env):
    """**V7**：区内 1 条 vs 全库 6 条；`--workspace` 生效时**必须**有 `D-54` 提示行。

    红的样子：漏过滤 ⇒ 两次都是 6 条 ⇒ 红；漏提示行 ⇒ 红。
    """
    env.login(env.alice)
    ws_id = env.create_workspace("v7")
    env.ws_add("answer", "1001", ws_id)

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]), "-k", "10")
    assert code == 0, (out, err)
    assert len(_vector_rows(out)) == 6, out
    assert D54_HINT not in out, out

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]),
                                "-k", "10", "--workspace", ws_id)
    assert code == 0, (out, err)
    assert _vector_ids(out) == ["1001"], out
    assert D54_HINT in out, out


def test_v7b_the_workspace_filter_runs_after_top_k(env):
    """**V7b（`D-54` 的机制读数）**：`-k 1` 且全库第一名在区外 ⇒ **0 个数据行**。

    红的样子：把过滤挪到 top-k 之前 ⇒ 区里那条被选中 ⇒ 1 个数据行 ⇒ 红。
    """
    env.login(env.alice)
    ws_id = env.create_workspace("v7b")
    env.ws_add("answer", "1001", ws_id)

    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1003]),
                                "-k", "1", "--workspace", ws_id)
    assert code == 0, (out, err)
    assert _vector_rows(out) == [], out
    assert D54_HINT in out, out


def test_vector_is_read_only(env):
    """`mm-vector` **只读**：`head` 不变、`audit` 行数不变。

    红的样子：顺手写审计 / 建段 ⇒ 红。
    """
    env.login(env.alice)
    head_before = env.head()
    audit_before = env.audit_count()
    code, out, err = env.vector("--vector", _fmt_vector(ANSWER_VECTORS[1001]))
    assert code == 0, (out, err)
    assert env.head() == head_before
    assert env.audit_count() == audit_before


def test_mm_vector_takes_store_and_app_db_but_no_data_dir():
    """**X2 的一半**：`mm-vector` 的参数表（`--store` / `--app-db` / `--embedding`）。"""
    options = _options("mm-vector")
    assert "--store" in options and "--app-db" in options and "--embedding" in options
    assert "--data-dir" not in options

# ---------------------------------------------------------------- T-2：G1–G9


def _stored_edges(env) -> list[tuple[str, str]]:
    """把库里的 `follow` 边**从库里读出来**（token → token），不抄夹具常量。"""
    handle = env.store_handle()
    try:
        edges = []
        for token, src_id in TOKENS.items():
            for neighbour in handle.out_neighbors(EntityKey("user", src_id)):
                edges.append((token, _token_of(neighbour.src_id)))
        return edges
    finally:
        handle.close()


def _token_of(src_id: str) -> str:
    for token, value in TOKENS.items():
        if value == str(src_id):
            return token
    return str(src_id)


def _sqlite_edges(edges) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE e(src TEXT, dst TEXT)")
    con.executemany("INSERT INTO e VALUES(?, ?)", list(edges))
    return con


def _sqlite_layers(con, start: str, depth: int) -> dict[int, set[str]]:
    """**独立真值**：SQLite 的递归 CTE 算每个节点的最短距离（spec §11 原则 4）。

    `UNION`（不是 `UNION ALL`）按 `(uid, hop)` 去重；同一节点若在多个 hop 出现，
    `MIN(hop)` 取最短。起点显式排掉（它在第 0 层，而 CTE 的锚点只装"一步能到的"）。
    """
    rows = con.execute(
        """
        WITH RECURSIVE reach(uid, hop) AS (
            SELECT dst, 1 FROM e WHERE src = ?
            UNION
            SELECT edge.dst, r.hop + 1 FROM e AS edge JOIN reach r ON edge.src = r.uid
            WHERE r.hop < ?
        )
        SELECT uid, MIN(hop) FROM reach WHERE uid <> ? GROUP BY uid
        """, (start, depth, start)).fetchall()
    layers: dict[int, set[str]] = {0: {start}}
    for uid, hop in rows:
        layers.setdefault(int(hop), set()).add(uid)
    return layers


def test_g1_exactly_one_mode(env):
    """**G1**：`--seed` / `--path` **恰好给一个**；都不给 / 都给 ⇒ **3**。

    红的样子：缺省成分层模式 ⇒ 退 0 ⇒ 红。
    """
    for argv in ((), ("--seed", "alpha", "--hops", "1", "--path", "alpha", "bravo")):
        code, out, err = env.graph(*argv)
        assert code == 3, (argv, out, err)
        assert "--seed" in err and "--path" in err, (argv, err)
        assert _graph_rows(out) == [], (argv, out)


def test_g2_layers_basic_shape(env, tmp_path):
    """**G2**：单链 bravo→delta→echo、`--hops 2` ⇒ 第 0/1/2 层各一个；`--hops 0` 只有第 0 层。

    用**独立的单链库**（共享夹具里有环，从 bravo 走两跳还会到 alpha）——判据要的是
    "层号对得上"，所以现场必须真的只有一条链。
    红的样子：层号错位 / 漏第 0 层 ⇒ 红。
    """
    chain_path = tmp_path / "chain"
    chain = loader.create_multimodel_store(chain_path)
    try:
        for token in ("bravo", "delta", "echo"):
            chain.put_row(EntityKey("user", TOKENS[token]),
                          {"url_token": token, "name": token, "headline": "",
                           "follower_count": 0, "answer_count": 0})
        chain.put_edge("follow", TOKENS["bravo"], TOKENS["delta"])
        chain.put_edge("follow", TOKENS["delta"], TOKENS["echo"])
    finally:
        chain.close()
    env.login(env.alice, store=chain_path)

    code, out, err = env.graph("--seed", "bravo", "--hops", "2", store=chain_path)
    assert code == 0, (out, err)
    assert _layers(out) == {0: {"bravo"}, 1: {"delta"}, 2: {"echo"}}, out

    code, out, err = env.graph("--seed", "bravo", "--hops", "0", store=chain_path)
    assert code == 0, (out, err)
    assert _layers(out) == {0: {"bravo"}}, out
    assert _graph_rows(out) == [(0, "bravo")], out


def test_g3_shortest_distance_not_exactly_k_hops(env):
    """**G3（G110 的守护者）**：alpha→bravo、alpha→charlie→bravo ⇒ bravo **只在第 1 层**。

    红的样子：写成"每层重算 k 步可达"⇒ bravo 在第 2 层也出现 ⇒ 红（**这正是 G110 的那个错**）。
    """
    code, out, err = env.graph("--seed", "alpha", "--hops", "2")
    assert code == 0, (out, err)
    layers = _layers(out)
    assert layers[1] == {"bravo", "charlie"}, out
    assert "bravo" not in layers.get(2, set()), out
    assert "alpha" not in layers.get(2, set()), out       # 自环不许把它带回第 2 层


def test_g4_layers_agree_with_the_sqlite_cte_oracle(env):
    """**G4**：与**独立实现**（临时 SQLite 的 `WITH RECURSIVE`）逐层逐条对拍。

    图里必须有环（delta→alpha）、自环（alpha→alpha）、孤立点（echo 出度 0、入度 1）；
    对**每个起点**都跑一遍。自己跟自己对拍只能证明"两条路一样错"。
    """
    edges = _stored_edges(env)
    assert ("alpha", "bravo") in edges and ("charlie", "bravo") in edges, edges
    con = _sqlite_edges(edges)
    compared = 0
    try:
        for token in TOKENS:
            code, out, err = env.graph("--seed", token, "--hops", "6")
            assert code == 0, (token, out, err)
            mine = _layers(out)
            want = _sqlite_layers(con, token, 6)
            assert mine == want, f"起点 {token} 的分层与 CTE 真值不一致：我 {mine}、真值 {want}"
            compared += sum(len(nodes) for nodes in want.values())   # 含每个起点的第 0 层
    finally:
        con.close()
    assert compared >= 20, f"对拍的节点太少（{compared}）——夹具没有真的覆盖到环/自环/孤立点"


def test_g5_shortest_path_is_shortest_and_a_to_a_is_itself(env):
    """**G5**：`--path alpha echo` 给一条路径，长度 == CTE 真值里的最短距离；`A == B` ⇒ `[A]`。

    红的样子：给出非最短路径 ⇒ 长度对不上 ⇒ 红。
    """
    edges = set(_stored_edges(env))
    con = _sqlite_edges(edges)
    try:
        want = _sqlite_layers(con, "alpha", 6)
    finally:
        con.close()
    distance = next(hop for hop, nodes in want.items() if "echo" in nodes)
    assert distance == 3, want

    code, out, err = env.graph("--path", "alpha", "echo", "--max-depth", "6")
    assert code == 0, (out, err)
    path = _path_tokens(out)
    assert path[0] == "alpha" and path[-1] == "echo", path
    assert len(path) - 1 == distance, path
    for left, right in zip(path, path[1:]):
        assert (left, right) in edges, f"路径上这一步不是真的边：{left} → {right}"

    code, out, err = env.graph("--path", "alpha", "alpha", "--max-depth", "0")
    assert code == 0, (out, err)
    assert _path_tokens(out) == ["alpha"], out


def test_g6_no_path_is_a_legal_result_but_a_missing_endpoint_is_not(env):
    """**G6**：没有路径 ⇒ **0** + 「在 N 跳内没有路径」；端点不存在 ⇒ **1**。

    红的样子：把"没路径"当错误（退 1）⇒ 红；把"端点不存在"当空结果（退 0）⇒ 红。
    """
    code, out, err = env.graph("--path", "echo", "alpha", "--max-depth", "2")
    assert code == 0, (out, err)
    assert "在 2 跳内没有路径" in out, out

    code, out, err = env.graph("--seed", "nosuchtoken", "--hops", "1")
    assert code == 1, (out, err)
    assert "总库里没有 user/nosuchtoken" in err, err

    code, out, err = env.graph("--path", "alpha", "nosuchtoken", "--max-depth", "2")
    assert code == 1, (out, err)
    assert "总库里没有 user/nosuchtoken" in err, err


def test_g7_direction_in_and_out_are_reverse(env):
    """**G7**：A→B 在 `out` 里 A 能到 B；同一图 `--direction in` 从 B 出发能到 A。

    红的样子：忽略 `--direction`（永远 out）⇒ in 那条一个节点都没有 ⇒ 红。
    """
    code, out, err = env.graph("--seed", "alpha", "--hops", "1", "--direction", "out")
    assert code == 0, (out, err)
    assert "bravo" in _layers(out)[1], out

    code, out, err = env.graph("--seed", "bravo", "--hops", "1", "--direction", "in")
    assert code == 0, (out, err)
    assert _layers(out)[1] == {"alpha", "charlie"}, out

    code, out, err = env.graph("--seed", "bravo", "--hops", "1", "--direction", "both")
    assert code == 0, (out, err)
    assert _layers(out)[1] == {"alpha", "charlie", "delta"}, out


def test_g8_hop_limits(env):
    """**G8**：`--hops 0` ⇒ 只起点；`7` ⇒ 3；负数 ⇒ 3；`--max-depth` 同。

    红的样子：无上限（可被 10 万条边打爆）⇒ 7 退 0 ⇒ 红。
    """
    for argv in (("--seed", "alpha", "--hops", "7"),
                 ("--path", "alpha", "echo", "--max-depth", "7")):
        code, out, err = env.graph(*argv)
        assert code == 3, (argv, out, err)
        assert "6" in err, (argv, err)

    for argv in (("--seed", "alpha", "--hops", "-1"),
                 ("--path", "alpha", "echo", "--max-depth", "-1")):
        code, out, err = env.graph(*argv)
        assert code == 3, (argv, out, err)
        assert "负数" in err, (argv, err)


def test_g9_mm_graph_is_read_only_and_creates_no_segment(env, tmp_path):
    """**G9（`D-59 ⑧` 的守护者）**：`head` / `audit` 行数 / 文件集合 / 数据文件都不变。

    另一格：一个**没有边**的库上跑 `mm-graph` ⇒ 不许在盘上建出 `follow.edges`。
    红的样子：建了段 / 写了审计 ⇒ 红。
    """
    def snapshot():
        files = {}
        for path in sorted(env.store.rglob("*")):
            if path.is_file() and path.name != "LOCK":
                stat = path.stat()
                files[path.relative_to(env.store).as_posix()] = (stat.st_size,
                                                                 stat.st_mtime_ns)
        return env.head(), env.audit_count(), set(files), files

    before = snapshot()
    assert env.graph("--seed", "alpha", "--hops", "3")[0] == 0
    assert env.graph("--path", "alpha", "echo", "--max-depth", "6")[0] == 0
    assert snapshot() == before

    bare_path = tmp_path / "bare"
    bare = loader.create_multimodel_store(bare_path)
    try:
        bare.put_row(EntityKey("user", TOKENS["alpha"]),
                     {"url_token": "alpha", "name": "alpha", "headline": "",
                      "follower_count": 0, "answer_count": 0})
    finally:
        bare.close()
    env.login(env.alice, store=bare_path)
    code, out, err = env.graph("--seed", "alpha", "--hops", "1", store=bare_path)
    assert code == 0, (out, err)
    assert not (bare_path / "follow.edges").exists(), "只读命令在无边的库上建了段文件"


def test_mm_graph_takes_store_but_no_embedding_or_data_dir():
    """**X2 的一半**：`mm-graph` 的参数表（`--store` / `--app-db`；**没有** `--embedding`）。"""
    options = _options("mm-graph")
    assert "--store" in options and "--app-db" in options
    assert "--embedding" not in options and "--data-dir" not in options
