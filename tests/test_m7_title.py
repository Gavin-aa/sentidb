"""M7 / N-08：申请行的**标题**（申请人写的说法，不是权威标题）。

## 语义（写死在这一组的前提）

* `request.title` 由**申请人**在提交时给（`mm-ws-add --title …`），可选；
* 它是**申请人的说法**：申请的对象往往**不在库里**——那正是申请的原因，所以库这边根本
  没有权威标题可抄。入库之后以库里的为准，审批时它只作参考；
* 申请人没给 ⇒ 显示 `（申请人未提供标题）`，**不许**拿 `kind/src_id` 冒充：编号回答的是
  "哪一条"，标题回答的是"它是什么"。
"""
from __future__ import annotations

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    text = "正文 1001"
    store.put(EntityKey("answer", 1001),
              row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                   "voteup_count": 1, "comment_count": 0, "created_at": 20260301},
              vector=[float(value) for value in model.embed([text])[0]])
    store.close()


class Env:
    def __init__(self, root, app_db, store, alice, bob, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.bob = bob
        self.cli = cli

    def login(self, principal_id: int) -> None:
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, principal_id, store=self.store)

    def run(self, command: str, *extra: str):
        return self.cli(command, *extra, "--store", str(self.store),
                        "--app-db", str(self.app_db))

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
    connection = appdb.connect(app_db)
    try:
        bob = appdb.create_principal(connection, "bob", "pw-bob")
        connection.commit()
    finally:
        connection.close()
    return Env(tmp_path, app_db, store, alice, bob, cli)


def _request_row(env: Env, request_id: int) -> dict:
    connection = env.conn()
    try:
        return dict(connection.execute(
            "SELECT * FROM request WHERE id = ?", (request_id,)).fetchone())
    finally:
        connection.close()


def _make_workspace(env: Env) -> str:
    code, out, err = env.run("mm-workspace", "--create", "j", "--json")
    assert code == 0, (out, err)
    return out.split('"ws_id":"')[1].split('"')[0]


# ---------------------------------------------------------------- 迁移


def test_the_title_column_is_added_to_an_old_request_table(tmp_path):
    path = tmp_path / "old.db"
    connection = appdb.connect(path)
    try:
        connection.executescript(
            "CREATE TABLE request(id INTEGER PRIMARY KEY, requested_by INTEGER NOT NULL, "
            "ws_id TEXT NOT NULL, kind TEXT NOT NULL, src_id TEXT NOT NULL, "
            "task_key TEXT NOT NULL, state TEXT NOT NULL, requested_at TEXT NOT NULL, "
            "decided_by INTEGER, decided_at TEXT, seq INTEGER, note TEXT, "
            "store_id TEXT NOT NULL);"
            "INSERT INTO request(requested_by, ws_id, kind, src_id, task_key, state, "
            "requested_at, store_id) VALUES (1, 'w', 'answer', '1', 't', 'pending', "
            "'x', 's');")
        connection.commit()
        assert appdb.migrate_request_columns(connection) == ["title"]
        connection.commit()
        assert appdb.migrate_request_columns(connection) == []
        rows = [dict(row) for row in connection.execute("SELECT id, title FROM request")]
    finally:
        connection.close()
    # 老申请一律 NULL：**当时就没有人提供过标题**，所以"没提供"才是真话
    assert rows == [{"id": 1, "title": None}]


# ---------------------------------------------------------------- 写入与展示


def test_the_applicant_title_lands_on_the_request_row(env):
    env.login(env.bob)
    ws_id = _make_workspace(env)
    # 主库没有 `answer/2002` ⇒ 流程 B（转申请）
    code, out, err = env.run("mm-ws-add", "answer", "2002", "--workspace", ws_id,
                             "--title", "怎么理解「取景」？")
    assert code == 0, (out, err)
    connection = env.conn()
    try:
        row = dict(connection.execute("SELECT id, title FROM request").fetchone())
    finally:
        connection.close()
    assert row["title"] == "怎么理解「取景」？", row


def test_a_missing_title_says_so_instead_of_showing_the_id(env):
    """**没有标题时显示那句话，不许拿 `kind/src_id` 冒充。**"""
    env.login(env.bob)
    ws_id = _make_workspace(env)
    code, out, err = env.run("mm-ws-add", "answer", "2003", "--workspace", ws_id)
    assert code == 0, (out, err)
    assert _request_row(env, 1)["title"] is None

    code, out, err = env.run("mm-request", "--mine")
    assert code == 0, (out, err)
    assert "（申请人未提供标题）" in out, out
    title_column = out.splitlines()[0].split().index("title")
    data_line = [line for line in out.splitlines() if line and not line.startswith("#")][1]
    assert "answer/2003" not in data_line.split()[title_column:title_column + 1], out


def test_the_title_shows_up_in_the_json_records_and_the_table(env):
    env.login(env.bob)
    ws_id = _make_workspace(env)
    env.run("mm-ws-add", "answer", "2004", "--workspace", ws_id, "--title", "带标题的一条")

    env.login(env.alice)
    code, out, err = env.run("mm-request", "--list", "--json")
    assert code == 0, (out, err)
    record = __import__("json").loads(out)["items"][0]
    assert record["title"] == "带标题的一条", record

    code, out, err = env.run("mm-request", "--list")
    assert code == 0, (out, err)
    assert "带标题的一条" in out, out
    assert "title" in out.splitlines()[0], out.splitlines()[0]


def test_the_title_never_leaks_into_the_audit_note(env):
    """标题只是申请行上的一个字段；审计记的是"发生过什么"，不抄内容。"""
    env.login(env.bob)
    ws_id = _make_workspace(env)
    env.run("mm-ws-add", "answer", "2005", "--workspace", ws_id,
            "--title", "这段标题不该出现在审计里")
    connection = env.conn()
    try:
        notes = [str(row["note"] or "") for row in connection.execute("SELECT note FROM audit")]
    finally:
        connection.close()
    assert not any("这段标题不该出现在审计里" in note for note in notes), notes
