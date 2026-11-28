"""M7 / T-21 + T-27：**失败与驳回也要留痕**（`audit.outcome` 那条分界）。

## 这一组钉的是什么

`audit` 原来只记"做成了"。于是管理页上"失败 12 条"拿不到原因——原因只在 stderr 里，
而 stderr 不落地。三条改动：

1. **`audit.outcome` 三档**：`ok` / `failed` / `rejected`。它与 `seq` 是**两条独立读数**：
   `seq` 说"有没有造出语料"，`outcome` 说"这个动作成没成"——所以"提交级审计"与"抓取就
   失败"靠两列一起分得开，不用"那种情况不写行"。
2. **失败原因写到三处**：`request.note`（本来就是它的落点）、`audit.note`、stderr。
   前两处是**持久**的，stderr 只是当场让人看见。
3. **驳回 / 撤回也是治理动作**：各写一条 `outcome='rejected'`（业务结果是否定，但这次
   审批**做成了**）。

迁移：`audit` 加列靠"列在不在"判（`appdb.migrate_audit_columns`），老行一律 `'ok'`。
"""
from __future__ import annotations

import pytest

from sentidb import appdb
from sentidb import cli as cli_module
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

    @property
    def store_id(self) -> str:
        return appdb.store_id(self.store)

    def login(self, principal_id: int) -> None:
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, principal_id, store=self.store)

    def run(self, command: str, *extra: str):
        return self.cli(command, "--store", str(self.store),
                        "--app-db", str(self.app_db), *extra)

    def conn(self):
        return appdb.connect(self.app_db)

    def audits(self) -> list[dict]:
        connection = self.conn()
        try:
            return [dict(row) for row in connection.execute(
                "SELECT who, cmd, target_kind, target_src_id, seq, affected_rows, note, "
                "outcome FROM audit ORDER BY id")]
        finally:
            connection.close()

    def pending(self, *, requested_by: int, src_id: str) -> int:
        """直插一条 `pending` 申请（`create_request` 还要配额与工作区，与本组判据无关）。"""
        connection = self.conn()
        try:
            cursor = connection.execute(
                "INSERT INTO request(requested_by, ws_id, kind, src_id, task_key, state, "
                "requested_at, store_id) VALUES (?, ?, 'answer', ?, ?, 'pending', ?, ?)",
                (requested_by, "ws_00000001", src_id, f"task-{src_id}",
                 "2026-11-14T00:00:00+00:00", self.store_id))
            connection.commit()
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def request_state(self, request_id: int) -> tuple[str, str | None]:
        connection = self.conn()
        try:
            row = connection.execute(
                "SELECT state, note FROM request WHERE id = ?", (request_id,)).fetchone()
            return str(row["state"]), row["note"]
        finally:
            connection.close()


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


def test_the_outcome_column_is_added_to_an_old_audit_table(tmp_path):
    """老库（`audit` 没有 `outcome`）打开时自动补列；**幂等**；老行一律 `'ok'`。"""
    path = tmp_path / "old.db"
    connection = appdb.connect(path)
    try:
        connection.executescript(
            "CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, "
            "who TEXT, cmd TEXT NOT NULL, target_kind TEXT, target_src_id TEXT, "
            "seq INTEGER, affected_rows INTEGER, note TEXT, principal_id INTEGER, "
            "principal_deleted INTEGER NOT NULL DEFAULT 0);"
            "INSERT INTO audit(at, who, cmd) VALUES ('t', 'old', 'mm-old');")
        connection.commit()
        assert appdb.migrate_audit_columns(connection) == ["outcome"]
        connection.commit()
        assert appdb.migrate_audit_columns(connection) == []          # 幂等
        rows = [dict(row) for row in connection.execute("SELECT who, outcome FROM audit")]
    finally:
        connection.close()
    assert rows == [{"who": "old", "outcome": "ok"}]


def test_record_audit_defaults_to_ok_and_refuses_other_words(env):
    connection = env.conn()
    try:
        appdb.record_audit(connection, who="alice", principal_id=env.alice,
                           cmd="mm-x")
        connection.commit()
        with pytest.raises(ValueError) as exc:
            appdb.record_audit(connection, who="alice", principal_id=env.alice,
                               cmd="mm-x", outcome="成功")
        assert "outcome" in str(exc.value)
    finally:
        connection.close()
    assert [row["outcome"] for row in env.audits()] == ["ok"]


# ---------------------------------------------------------------- 驳回 / 撤回


def test_reject_writes_a_rejected_audit_row(env):
    request_id = env.pending(requested_by=env.bob, src_id="1001")
    env.login(env.alice)

    code, out, err = env.run("mm-request", "--reject", str(request_id), "--note", "重复申请")
    assert code == 0, (out, err)
    assert env.request_state(request_id)[0] == "rejected"

    rows = [row for row in env.audits() if row["cmd"] == "mm-request --reject"]
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["outcome"] == "rejected" and row["who"] == "alice", row
    assert f"request_id={request_id}" in row["note"] and "重复申请" in row["note"], row
    assert row["seq"] is None and row["affected_rows"] == 0, row


def test_cancel_writes_a_rejected_audit_row(env):
    request_id = env.pending(requested_by=env.bob, src_id="1001")
    env.login(env.bob)

    code, out, err = env.run("mm-request", "--cancel", str(request_id))
    assert code == 0, (out, err)
    assert env.request_state(request_id)[0] == "cancelled"

    rows = [row for row in env.audits() if row["cmd"] == "mm-request --cancel"]
    assert len(rows) == 1, rows
    assert rows[0]["outcome"] == "rejected" and rows[0]["who"] == "bob", rows[0]


def test_the_reject_output_itself_is_unchanged(env):
    """留痕**不碰 stdout**：驳回那一行还是原来那一句。"""
    request_id = env.pending(requested_by=env.bob, src_id="1001")
    env.login(env.alice)
    code, out, err = env.run("mm-request", "--reject", str(request_id))
    assert code == 0, (out, err)
    assert out.startswith(f"已拒绝申请：request_id={request_id}（state=rejected"), out


# ---------------------------------------------------------------- 语料失败留痕


def test_a_failed_corpus_write_leaves_a_failed_audit_row_with_the_reason(env):
    """**T-21 的主判据**：抓取/入库失败 ⇒ `outcome='failed'`、`seq IS NULL`、
    原因在 `note` 里（不再只活在 stderr）。"""
    env.login(env.alice)

    def explode(*_args, **_kwargs):
        raise RuntimeError("cookie 过期：请重新导出")

    original = cli_module._corpus_fetch_and_ingest
    cli_module._corpus_fetch_and_ingest = explode
    try:
        code, out, err = env.run("mm-corpus-add", "answer", "1001")
    finally:
        cli_module._corpus_fetch_and_ingest = original
    assert code == 1, (out, err)
    assert "cookie 过期" in err, err

    rows = [row for row in env.audits() if row["cmd"] == "mm-corpus-add"]
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["outcome"] == "failed", row
    assert row["seq"] is None, row          # 一粒语料都没造出来
    assert "cookie 过期" in row["note"], row
    # 身份在**列**里（`target_kind` / `target_src_id`），原因在 `note` 里——两者不混
    assert (row["target_kind"], row["target_src_id"]) == ("answer", "1001"), row


def test_reading_the_audit_is_unchanged_by_the_new_column(env):
    """`mm-audit` 的**原有九列**一个都没变：`outcome` 只能**追加在末尾**。

    T-21 的读口契约（`tests/test_m7_json.py::test_mm_audit_table_has_the_outcome_column`
    与 `::test_mm_audit_json_carries_outcome`）要求 `outcome` 进读口；本用例因此断"加列
    不许重排原有列"，而不是"不许有这一列"——原判据（`outcome` 还没进读口）描述的是
    T-21 只写不读的中间态，已退役。
    """
    request_id = env.pending(requested_by=env.bob, src_id="1001")
    env.login(env.alice)
    env.run("mm-request", "--reject", str(request_id))
    code, out, err = env.cli("mm-audit", "--app-db", str(env.app_db), "--limit", "5")
    assert code == 0, (out, err)
    header = out.splitlines()[0].split()
    assert header == ["id", "at", "who", "cmd", "target_kind", "target_src_id",
                      "seq", "affected_rows", "note", "outcome"], header
    assert "mm-request --reject" in out, out
    assert "rejected" in out, out          # 新列的值真的写出来了（不是空表头）

