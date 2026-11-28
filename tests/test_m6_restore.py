"""M6 / R2：`mm-restore`（T-25）——从快照目录恢复一个**能用的**库。

## 这一组钉的四条

1. **恢复出来就能跑**：`mm-info` / `mm-relational` / `mm-verify` 三条都过，
   **活行数与快照一致**——"文件拷过去了"不算恢复。
2. **`store_id` 会变**，并且那句话出现在**成功输出**里（不是只在文档里）。
3. **`--force` 的边界**：只覆盖快照自己的文件；目标里的**陌生文件一个都不删**。
4. **重建索引的代价要说出来**：条目数 + 耗时；`--no-rebuild` 要警告读会退化成扫描。
"""
from __future__ import annotations

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8
COLUMNS = {"author_id": f"{2:032x}", "question_id": 3001, "voteup_count": 1,
           "comment_count": 0}


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for index in range(4):
        text = f"内容 {index}"
        store.put(EntityKey("answer", 1000 + index),
                  row={**COLUMNS, "body_text": text, "created_at": 20260301 + index},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()


class Env:
    def __init__(self, root, app_db, store, alice, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.cli = cli

    def run(self, command: str, *extra: str, store=None):
        return self.cli(command, *extra, "--store", str(store or self.store),
                        "--app-db", str(self.app_db))

    def snapshot(self, name: str = "snap"):
        target = self.root / name
        code, out, err = self.run("mm-snapshot", "--out", str(target))
        assert code == 0, (out, err)
        return target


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


def _bind(app_db, store, name: str = "alice") -> None:
    """给一份新库配一个 app.db 的 session（session 绑的是**库身份**）。"""
    connection = appdb.connect(app_db)
    try:
        row = connection.execute("SELECT id FROM principal WHERE name = ?",
                                 (name,)).fetchone()
    finally:
        connection.close()
    appdb.write_session(app_db, int(row["id"]), store=store)


# ---------------------------------------------------------------- 恢复出来就能跑


def test_restore_produces_a_usable_library(env):
    snapshot = env.snapshot()
    restored = env.root / "restored"
    code, out, err = env.run("mm-restore", "--from", str(snapshot),
                             "--to", str(restored))
    assert code == 0, (out, err)
    assert "恢复完成" in out, out

    # 目标被当成**可写库**：SNAPSHOT.json 必须已经删掉
    assert not (restored / "SNAPSHOT.json").exists()

    restored_db = env.root / "restored-app" / "app.db"
    restored_db.parent.mkdir(parents=True, exist_ok=True)
    appdb.bootstrap_admin(restored_db, "alice", "pw-alice")
    _bind(restored_db, restored)

    for command, extra in (("mm-info", ()),
                           ("mm-relational", ("--kind", "answer", "--limit", "0")),
                           ("mm-verify", ())):
        code, out, err = env.cli(command, *extra, "--store", str(restored),
                                 "--app-db", str(restored_db))
        assert code == 0, (command, out, err)
    code, out, err = env.cli("mm-info", "--store", str(restored),
                             "--app-db", str(restored_db), "--json")
    assert code == 0, (out, err)
    import json

    info = json.loads(out)
    # mm-info --json 的活行在 live（按 kind 数）；head 也要与快照一致
    assert int(info["live"]["answer"]) == 4, info
    assert int(info["head"]) == 4, info


def test_the_store_id_sentence_is_in_the_success_output(env):
    snapshot = env.snapshot()
    restored = env.root / "restored"
    code, out, err = env.run("mm-restore", "--from", str(snapshot),
                             "--to", str(restored))
    assert code == 0, (out, err)
    assert "另一个库身份" in out, out
    assert appdb.store_id(str(restored)) != appdb.store_id(str(snapshot))
    assert appdb.store_id(str(restored)) in out, out


def test_dry_run_writes_nothing(env):
    snapshot = env.snapshot()
    restored = env.root / "restored"
    code, out, err = env.run("mm-restore", "--from", str(snapshot),
                             "--to", str(restored), "--dry-run")
    assert code == 0, (out, err)
    assert "会拷" in out and "会重建派生索引" in out, out
    assert not restored.exists(), "dry-run 不许建目标目录"


# ---------------------------------------------------------------- --force 的边界


def test_force_keeps_stranger_files_and_overwrites_the_snapshots_own(env):
    snapshot = env.snapshot()
    restored = env.root / "restored"
    restored.mkdir()
    stranger = restored / "我的笔记.txt"
    stranger.write_text("别删我", encoding="utf-8")

    code, out, err = env.run("mm-restore", "--from", str(snapshot),
                             "--to", str(restored))
    assert code == 3, (out, err)
    assert "--force" in err, err

    code, out, err = env.run("mm-restore", "--from", str(snapshot),
                             "--to", str(restored), "--force")
    assert code == 0, (out, err)
    assert stranger.read_text(encoding="utf-8") == "别删我", "陌生文件被删了"
    assert (restored / "commit.json").is_file()
    assert "陌生文件" in out, out


# ---------------------------------------------------------------- 索引重建


def test_rebuild_reports_entries_and_seconds(env):
    snapshot = env.snapshot()
    assert not list(snapshot.glob("idx-*.btree")), "快照本来就不带索引"
    restored = env.root / "restored"
    code, out, err = env.run("mm-restore", "--from", str(snapshot),
                             "--to", str(restored))
    assert code == 0, (out, err)
    assert "索引已重建" in out and "秒" in out, out
    assert list(restored.glob("idx-*.btree")), "索引没有真的重建"


def test_no_rebuild_warns_about_the_cost(env):
    snapshot = env.snapshot()
    restored = env.root / "restored"
    code, out, err = env.run("mm-restore", "--from", str(snapshot),
                             "--to", str(restored), "--no-rebuild")
    assert code == 0, (out, err)
    assert "没有" in out and "退化" in out, out
    assert not list(restored.glob("idx-*.btree"))


# ---------------------------------------------------------------- 门与审计


def test_restore_is_audited(env):
    snapshot = env.snapshot()
    restored = env.root / "restored"
    env.run("mm-restore", "--from", str(snapshot), "--to", str(restored))
    connection = appdb.connect(env.app_db)
    try:
        rows = list(connection.execute(
            "SELECT cmd, note FROM audit WHERE cmd = 'mm-restore'"))
    finally:
        connection.close()
    assert len(rows) == 1, [dict(row) for row in rows]
    assert "store_id" in str(rows[0]["note"]), dict(rows[0])


def test_a_plain_directory_is_not_a_snapshot(env):
    plain = env.root / "普通目录"
    plain.mkdir()
    code, out, err = env.run("mm-restore", "--from", str(plain),
                             "--to", str(env.root / "out"))
    assert code == 3, (out, err)
    assert "SNAPSHOT.json" in err, err

def test_dry_run_also_goes_through_the_gate(env):
    """S-13（2026-11-15 裁决）：`--dry-run` **不许绕门**——它会告诉你"会发生什么"，
    而"会拷哪些文件、哪个目录"本身就是信息。权限表是**命令 × 角色**，不许退化。
    """
    snapshot = env.snapshot()
    # session 是**文件**（<app-db 目录>/.sentidb/<id>.session），不是表：先登出。
    assert env.cli("mm-logout", "--app-db", str(env.app_db))[0] == 0
    connection = appdb.connect(env.app_db)
    try:
        bob = appdb.create_principal(connection, "bob", "pw-bob", role="user")
        connection.commit()
    finally:
        connection.close()
    appdb.write_session(env.app_db, bob, store=env.store)

    restored = env.root / "restored"
    code, out, err = env.run("mm-restore", "--from", str(snapshot),
                             "--to", str(restored), "--dry-run")
    assert code == 3, (out, err)
    assert "admin" in err.lower() or "仅 admin" in err, err
    assert not restored.exists()
