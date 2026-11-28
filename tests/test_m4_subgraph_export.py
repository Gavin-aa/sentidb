"""M4b / T-06：**子图导出**——边集落成制品，再由 `mm-export --from` 交付。

## 形状（这里定死）

* 一条边 = **出端那一行** + 合成列 `dst`（入端的 `src_id`）。
  `(kind, src_id)` 是出端，所以同一个出端的多条出边就是多行——`write_result` **不要求键唯一**。
* 代价写清：**入端不是独立行** ⇒ "按入端排序 / 按入端取列"在制品里做不到。这是"一条边
  两个身份"的必然结果，不是实现缺陷。
* 于是链路是：`mm-graph --among <键集> --into edges` → `mm-export --from edges`。
  第一段这次打通（之前 `--among` 拒绝 `--into`），第二段本来就通（`--from` 是制品行源）。

## 为什么不是"一行新代码"

链路上确实只差 `--among` 那道拒绝，但**表示**必须有主：边没有自己的 `(kind, src_id)`，
所以"哪一端当行身份"是一次**选择**（选出端），而不是一处恢复。这一组用例就是在钉这个选择。
"""
from __future__ import annotations

import pytest

from sentidb import appdb
from sentidb import result as result_module
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 8
U1 = f"{1:032x}"
U2 = f"{2:032x}"
U3 = f"{3:032x}"


def _user(store, uid: str, token: str) -> None:
    store.put_row(EntityKey("user", uid),
                  {"url_token": token, "name": token, "headline": "",
                   "follower_count": 0, "answer_count": 0})


def _make_store(path):
    """`u1 → u2`、`u2 → u3`（u3 不在区里时，只剩 u1→u2）。"""
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for uid, token in ((U1, "u1"), (U2, "u2"), (U3, "u3")):
        _user(store, uid, token)
    store.put_edge("follow", EntityKey("user", U1), EntityKey("user", U2))
    store.put_edge("follow", EntityKey("user", U2), EntityKey("user", U3))
    store.close()


class Env:
    def __init__(self, root, app_db, store, alice, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.cli = cli

    def run(self, command: str, *extra: str):
        return self.cli(command, *extra, "--store", str(self.store),
                        "--app-db", str(self.app_db))

    def open_store(self):
        return MultiModelStore(str(self.store), embedding=HashingEmbedding(dim=DIM))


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


def _keyset(env: Env, name: str, ids: tuple[str, ...]) -> None:
    store = env.open_store()
    try:
        result_module.write_result(store, command="test", name=name, origin="keys",
                                   rows=[{"kind": "user", "src_id": uid} for uid in ids],
                                   columns=("kind", "src_id"), synthetic=())
    finally:
        store.close()


def test_among_writes_an_edge_artifact(env):
    """`--among` 现在能 `--into`：每条边一行，身份是**出端**，入端在 `dst` 列。"""
    _keyset(env, "all3", (U1, U2, U3))
    code, out, err = env.run("mm-graph", "--among", "all3", "--into", "edges")
    assert code == 0, (out, err)
    assert "制品：" in out, out

    store = env.open_store()
    try:
        result = result_module.read_result(store, "edges")
    finally:
        store.close()
    assert result.synthetic == ("dst",), result.synthetic
    pairs = [(row["src_id"], row["dst"]) for row in result.rows]
    assert pairs == [(U1, U2), (U2, U3)], pairs
    # 行身份是出端 ⇒ `(kind, src_id)` 重复是合法的（一个出端两条出边就有两行）
    assert [row["kind"] for row in result.rows] == ["user", "user"]


def test_the_edge_artifact_is_induced(env):
    """`--among` 只留下**两端都在**集合里的边：只给 u1/u2 时 u2→u3 被丢掉。"""
    _keyset(env, "pair", (U1, U2))
    code, out, err = env.run("mm-graph", "--among", "pair", "--into", "edges2")
    assert code == 0, (out, err)
    store = env.open_store()
    try:
        result = result_module.read_result(store, "edges2")
    finally:
        store.close()
    assert [(row["src_id"], row["dst"]) for row in result.rows] == [(U1, U2)]


def test_mm_export_can_deliver_the_edge_artifact(env):
    """**整条链**：`--into` 落盘 → `mm-export --from` 交付（这一步本来就通，现在证明它通）。"""
    _keyset(env, "all3b", (U1, U2, U3))
    code, out, err = env.run("mm-graph", "--among", "all3b", "--into", "edges3")
    assert code == 0, (out, err)

    target = env.root / "交付"
    code, out, err = env.run("mm-export", "--from", "edges3", "--out", str(target))
    assert code == 0, (out, err)
    assert "2 条" in out, out
    files = sorted(path.name for path in target.iterdir())
    assert any(name.endswith(".jsonl") for name in files), files


def test_an_empty_subgraph_is_a_zero_row_artifact_not_an_error(env):
    """0 行是**合法结果**（这批人之间没有边），制品照样落出来。"""
    _keyset(env, "single", (U1,))
    code, out, err = env.run("mm-graph", "--among", "single", "--into", "noedges")
    assert code == 0, (out, err)
    assert "0 条边" in out, out
    store = env.open_store()
    try:
        result = result_module.read_result(store, "noedges")
    finally:
        store.close()
    assert result.rows == ()
