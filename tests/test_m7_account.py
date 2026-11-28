"""M7 / N-10 + T-23：账号的**状态**（停用 / 只读）与**改口令**（换盐 + 凭据失效）。

## 三个判断（写进这一组的前提）

1. **"停用 / 只读"是 `status` 一列，不是新的 role 值**。`role` 的 CHECK 是**表级**约束，
   SQLite 改它要重建整张 `principal`（`workspace.owner` 外键指着它）；而"能不能登录 /
   能不能写"本来就是**状态**——`admin` 停用之后仍然是 admin，只是进不来。
2. **改口令必换盐**（`change_password` 走 `hash_password`，盐只有那一处生成），并
   **强制删掉该账号的 session 文件**：改口令通常意味着"我认为它泄露了"。
3. **配额只有"账"没有"个人上限"**：`quota` 表是 `(subject, book, day)` 的流水，
   上限只有 `config` 里的全局阈值（`mm-config --set`，早已存在）。所以 T-23 的"调配额"
   在本库里**不存在**——能调的只有阈值，本轮没加第二套上限。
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

    def account(self, *extra: str):
        return self.cli("mm-account", *extra, "--app-db", str(self.app_db))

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


# ---------------------------------------------------------------- 迁移


def test_the_status_column_is_added_to_an_old_principal_table(tmp_path):
    """老库（没有 `status`）打开时补列；**幂等**；老账号一律 `active`。"""
    path = tmp_path / "old.db"
    connection = appdb.connect(path)
    try:
        connection.executescript(
            "CREATE TABLE principal(id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "name TEXT UNIQUE NOT NULL, role TEXT NOT NULL CHECK (role IN ('admin','user')), "
            "pwd_hash TEXT NOT NULL, salt TEXT NOT NULL, created_at TEXT NOT NULL);"
            "INSERT INTO principal(name, role, pwd_hash, salt, created_at) "
            "VALUES ('old', 'user', 'x', 'y', 't');")
        connection.commit()
        assert appdb.migrate_principal_columns(connection) == ["status"]
        connection.commit()
        assert appdb.migrate_principal_columns(connection) == []
        rows = [dict(row) for row in connection.execute("SELECT name, status FROM principal")]
    finally:
        connection.close()
    assert rows == [{"name": "old", "status": "active"}]


# ---------------------------------------------------------------- 停用


def test_a_disabled_account_cannot_log_in_even_with_the_right_password(env):
    env.login(env.alice)
    code, out, err = env.account("--disable", "bob")
    assert code == 0, (out, err)
    code, out, err = env.cli("mm-login", "bob", "--password", "pw-bob",
                             "--store", str(env.store), "--app-db", str(env.app_db))
    assert code == 3, (out, err)
    assert "停用" in err, err


def test_an_already_issued_credential_stops_working_when_the_account_is_disabled(env):
    """停用**之前**发出的凭据也要立刻失效（状态每次现查，不等 TTL）。"""
    env.login(env.bob)
    connection = env.conn()
    try:
        appdb.set_principal_status(connection, env.bob, appdb.PRINCIPAL_DISABLED)
        connection.commit()
    finally:
        connection.close()
    code, out, err = env.run("mm-info")
    assert code == 3, (out, err)
    assert "停用" in err, err


def test_enable_brings_the_account_back(env):
    env.login(env.alice)
    code, out, err = env.account("--disable", "bob")
    assert code == 0, (out, err)
    code, out, err = env.account("--enable", "bob")
    assert code == 0, (out, err)
    env.login(env.bob)
    code, out, err = env.run("mm-info")
    assert code == 0, (out, err)


def test_the_last_active_admin_cannot_be_disabled(env):
    env.login(env.alice)
    code, out, err = env.account("--disable", "alice")
    assert code == 3, (out, err)
    assert "最后一个" in err, err
    connection = env.conn()
    try:
        assert appdb.principal_status(connection, env.alice) == "active"
    finally:
        connection.close()


# ---------------------------------------------------------------- 只读


def test_a_readonly_account_can_read_but_not_write(env):
    connection = env.conn()
    try:
        appdb.set_principal_status(connection, env.bob, appdb.PRINCIPAL_READONLY)
        connection.commit()
    finally:
        connection.close()
    env.login(env.bob)

    # 读：放行（两条：一条带 --store、一条只看 app.db）
    code, out, err = env.run("mm-info")
    assert code == 0, (out, err)
    code, out, err = env.run("mm-workspace", "--list")
    assert code == 0, (out, err)
    code, out, err = env.cli("mm-quota", "--app-db", str(env.app_db))
    assert code == 0, (out, err)

    # 写：拒（同一族的两条）
    code, out, err = env.run("mm-workspace", "--create", "x")
    assert code == 3, (out, err)
    assert "只读" in err, err
    code, out, err = env.run("mm-ws-add", "answer", "1001")
    assert code == 3, (out, err)
    assert "只读" in err, err


# ---------------------------------------------------------------- 改口令


def test_passwd_rotates_the_salt_and_kills_the_old_credential(env):
    connection = env.conn()
    try:
        before = dict(connection.execute(
            "SELECT salt, pwd_hash FROM principal WHERE id = ?", (env.bob,)).fetchone())
    finally:
        connection.close()
    env.login(env.bob)
    assert appdb.session_status(env.app_db, env.bob) is not None

    env.login(env.alice)
    code, out, err = env.account("--passwd", "bob", "--password", "pw-bob-2")
    assert code == 0, (out, err)

    connection = env.conn()
    try:
        after = dict(connection.execute(
            "SELECT salt, pwd_hash FROM principal WHERE id = ?", (env.bob,)).fetchone())
    finally:
        connection.close()
    assert after["salt"] != before["salt"], "改口令必须换盐"
    assert after["pwd_hash"] != before["pwd_hash"]
    # 旧凭据**立刻**失效
    assert appdb.session_status(env.app_db, env.bob) is None

    # 旧口令登不进、新口令能登
    code, out, err = env.cli("mm-login", "bob", "--password", "pw-bob",
                             "--store", str(env.store), "--app-db", str(env.app_db))
    assert code == 3, (out, err)
    code, out, err = env.cli("mm-login", "bob", "--password", "pw-bob-2",
                             "--store", str(env.store), "--app-db", str(env.app_db))
    assert code == 0, (out, err)


def test_the_password_never_lands_in_the_audit_note(env):
    env.login(env.alice)
    code, out, err = env.account("--passwd", "bob", "--password", "secret-should-not-leak")
    assert code == 0, (out, err)
    connection = env.conn()
    try:
        notes = [str(row["note"] or "") + str(row["cmd"] or "") for row in connection.execute(
            "SELECT note, cmd FROM audit")]
    finally:
        connection.close()
    assert not any("secret-should-not-leak" in note for note in notes), notes
    assert any("--passwd" in note for note in notes), notes


def test_only_admin_can_disable_or_change_a_password(env):
    env.login(env.bob)
    for argv in (("--disable", "alice"), ("--enable", "alice"),
                 ("--passwd", "alice", "--password", "x")):
        code, out, err = env.account(*argv)
        assert code == 3, (argv, out, err)
        assert "admin" in err, err
