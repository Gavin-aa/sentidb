"""M4a / `mm-graph-stats` 的判据（度數 / 连通分量 / 社群划分）。

## 钉住的是这五件事

1. **度数三个数**：`out` / `in` / `total = out + in`（**不按边去重**：`a→b` 与 `b→a`
   是两条边，方向是边的一部分）。
2. **连通分量是**无向**的**：`a→b` 一条边就让两人同组。
3. **空边不是空结果**：没有边时每个节点各自一组（`--mode components` 的 30 个孤立点
   是 30 组，不是 0 组）。
4. **`community` 确定性**：同一份数据两次跑**逐行相同**（初始标签取键的哈希、按排序
   迭代、收敛后按最小键重新编号；没有 `random`）。
5. **`--among` / `--workspace` 是诱导集**：只保留**两端都在**集合里的边。
"""
from __future__ import annotations

import csv
import io
import json

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8
U1 = f"{1:032x}"
U2 = f"{2:032x}"
U3 = f"{3:032x}"
U4 = f"{4:032x}"


def _user(store, uid: str, token: str) -> None:
    store.put_row(EntityKey("user", uid),
                  {"url_token": token, "name": token, "headline": "",
                   "follower_count": 0, "answer_count": 0})


def _make_store(path):
    """`u1 → u2`、`u1 → u3`、`u2 → u3`；`u4` 是孤立点。"""
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for uid, token in ((U1, "u1"), (U2, "u2"), (U3, "u3"), (U4, "u4")):
        _user(store, uid, token)
    store.put_edge("follow", EntityKey("user", U1), EntityKey("user", U2))
    store.put_edge("follow", EntityKey("user", U1), EntityKey("user", U3))
    store.put_edge("follow", EntityKey("user", U2), EntityKey("user", U3))
    store.close()


class Env:
    def __init__(self, root, app_db, store, alice, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.cli = cli

    def login(self) -> None:
        appdb.write_session(self.app_db, self.alice, store=self.store)

    def run(self, *extra: str):
        return self.cli("mm-graph-stats", "--store", str(self.store),
                        "--app-db", str(self.app_db), *extra)

    def conn(self):
        return appdb.connect(self.app_db)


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
    store = tmp_path / "store"
    _make_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    return Env(tmp_path, app_db, store, alice, cli)


def _rows(out: str) -> list[list[str]]:
    """数据行（跳过表头与 `#` 读数行）。"""
    return [line.split() for line in out.splitlines()
            if line and not line.startswith("#") and not line.startswith("kind")]


def _by_token(out: str) -> dict[str, list[str]]:
    return {row[1]: row[2:] for row in _rows(out)}


# ---------------------------------------------------------------- degree


def test_degree_reports_out_in_and_total(env):
    code, out, err = env.run("--mode", "degree")
    assert code == 0, (out, err)
    rows = _by_token(out)
    assert rows[U1] == ["2", "0", "2"], rows
    assert rows[U2] == ["1", "1", "2"], rows
    assert rows[U3] == ["0", "2", "2"], rows
    assert rows[U4] == ["0", "0", "0"], rows       # 孤立点照样一行
    assert "# 图：4 个节点 / 3 条边" in out, out


def test_degree_direction_out_and_in_are_single_sided(env):
    """S-06：**没算的列是「—」，不是 0**（"没人关注"与"只让我算入度"必须分得开）。"""
    code, out, err = env.run("--mode", "degree", "--direction", "out")
    assert code == 0, (out, err)
    rows = _by_token(out)
    assert rows[U3] == ["0", "—", "0"] and rows[U1] == ["2", "—", "2"], rows

    code, out, err = env.run("--mode", "degree", "--direction", "in")
    assert code == 0, (out, err)
    rows = _by_token(out)
    assert rows[U1] == ["—", "0", "0"] and rows[U3] == ["—", "2", "2"], rows


# ---------------------------------------------------------------- components


def test_components_treats_edges_as_undirected(env):
    code, out, err = env.run("--mode", "components")
    assert code == 0, (out, err)
    rows = _by_token(out)
    # u1/u2/u3 同组（3 个），u4 自成一组
    assert rows[U1][1] == "3" and rows[U2][1] == "3" and rows[U3][1] == "3", rows
    assert rows[U4][1] == "1", rows
    assert len({rows[uid][0] for uid in (U1, U2, U3)}) == 1, rows
    assert rows[U4][0] not in {rows[U1][0], rows[U2][0], rows[U3][0]}, rows
    assert "# 组件数：2" in out, out


def test_no_edges_means_every_node_is_its_own_component(monkeypatch, tmp_path, cli):
    """**空边边界**：4 个孤立点 = 4 组（不是 0 组）。"""
    store = tmp_path / "isolated"
    model = HashingEmbedding(dim=DIM)
    s = loader.create_multimodel_store(store, embedding=model)
    for uid, token in ((U1, "u1"), (U2, "u2"), (U3, "u3"), (U4, "u4")):
        _user(s, uid, token)
    s.close()
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)

    code, out, err = cli("mm-graph-stats", "--store", str(store),
                         "--app-db", str(app_db), "--mode", "components")
    assert code == 0, (out, err)
    assert "# 组件数：4" in out, out
    assert len(_rows(out)) == 4, out


# ---------------------------------------------------------------- community


def test_community_is_deterministic(env):
    """**硬判据**：同一份数据两次跑，逐行相同。"""
    first = env.run("--mode", "community")
    second = env.run("--mode", "community")
    assert first[0] == 0 and second[0] == 0, (first, second)
    assert first[1] == second[1], "社群划分两次跑不一样 ⇒ 等于没有结果"
    rows = _by_token(first[1])
    # 三个连通的人同组，孤立点自成一组
    assert len({rows[uid][0] for uid in (U1, U2, U3)}) == 1, rows
    assert rows[U4][0] not in {rows[U1][0]}, rows
    assert "# 社群数：2" in first[1], first[1]


# ---------------------------------------------------------------- 诱导集与形态


def test_among_keeps_only_induced_edges(env):
    """`--among` = 键集约束：只保留**两端都在**集合里的边。"""
    keys_path = env.root / "keys.csv"
    with keys_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["kind", "src_id"])
        writer.writerow(["user", U1])
        writer.writerow(["user", U2])
    result_module = __import__("sentidb.result", fromlist=["write_result"])
    from sentidb.multimodel import MultiModelStore

    model = HashingEmbedding(dim=DIM)
    store = MultiModelStore(str(env.store), embedding=model)
    try:
        result_module.write_result(store, command="test", name="pair", origin="keys",
                                   rows=[{"kind": "user", "src_id": U1},
                                         {"kind": "user", "src_id": U2}],
                                   columns=("kind", "src_id"), synthetic=())
    finally:
        store.close()
    code, out, err = env.run("--mode", "degree", "--among", "pair")
    assert code == 0, (out, err)
    rows = _by_token(out)
    assert set(rows) == {U1, U2}, rows
    # 只留下 u1→u2（u1→u3 / u2→u3 的另一端不在集合里）
    assert rows[U1] == ["1", "0", "1"], rows
    assert rows[U2] == ["0", "1", "1"], rows
    assert "# 图：2 个节点 / 1 条边" in out, out


def test_json_has_the_same_rows_as_the_table(env):
    code, out, err = env.run("--mode", "components", "--json")
    assert code == 0, (out, err)
    document = json.loads(out)
    assert document["mode"] == "components", document
    assert document["columns"] == ["kind", "src_id", "component_id", "component_size"]
    assert len(document["rows"]) == 4, document
    assert document["readings"]["groups"] == 2, document


def test_into_writes_an_artifact_that_graph_among_can_eat(env):
    code, out, err = env.run("--mode", "degree", "--into", "degrees")
    assert code == 0, (out, err)
    assert "制品：" in out, out
    # 这份制品就是一份 user 键集 ⇒ `mm-graph --among` 能直接吃
    code, out, err = env.cli("mm-graph", "--store", str(env.store),
                             "--app-db", str(env.app_db), "--among", "degrees")
    assert code == 0, (out, err)
    assert U1 in out or "u1" in out, out


def test_an_undirected_mode_with_a_direction_is_a_usage_error(env):
    for mode in ("components", "community"):
        for direction in ("out", "in"):
            code, out, err = env.run("--mode", mode, "--direction", direction)
            assert code == 3, (mode, direction, out, err)
            assert "无向" in err, err


def test_workspace_keeps_only_edges_whose_both_ends_are_in_the_district(env):
    from sentidb import appdb as _appdb

    code, out, err = env.cli("mm-workspace", "--create", "w", "--store", str(env.store),
                             "--app-db", str(env.app_db))
    assert code == 0, (out, err)
    connection = _appdb.connect(env.app_db)
    try:
        ws_id = str(connection.execute("SELECT ws_id FROM workspace LIMIT 1").fetchone()[0])
    finally:
        connection.close()
    for uid in (U1, U2):
        code, out, err = env.cli("mm-ws-add", "user", uid, "--workspace", ws_id,
                                 "--store", str(env.store), "--app-db", str(env.app_db))
        assert code == 0, (out, err)

    code, out, err = env.run("--mode", "degree", "--workspace", ws_id)
    assert code == 0, (out, err)
    rows = _by_token(out)
    # 区里只有 u1/u2 ⇒ u1→u2 保留、u1→u3 与 u2→u3 因另一端在区外被丢掉
    assert set(rows) == {U1, U2}, rows
    assert rows[U1] == ["1", "0", "1"] and rows[U2] == ["0", "1", "1"], rows
    assert "# 图：2 个节点 / 1 条边" in out, out
