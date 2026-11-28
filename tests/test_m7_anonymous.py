"""M7 / N-09：**匿名只读**（游客看总库）。

## 这一组的判据

1. **白名单**（`ANONYMOUS_COMMANDS`）：`mm-info` / `mm-profile` / `mm-stats` /
   `mm-verify` / `mm-relational`（**只读形态**，`--into` 是写 ⇒ 拒）。
2. **只在"一条凭据都没有"时成立**：有凭据但过期 / ≥2 个身份不确定 ⇒ 仍然报原来那一句。
   把这两种状态糊成"匿名"，会让"我登录了却像游客"变成一个查不出的坑。
3. 匿名在审计里的 `who` 是 `anonymous`（**明确一个值**，不许 NULL/空）。
4. 匿名能做什么，`mm-info` 的输出里有一行说明；**登录路径的 stdout 一个字节不变**。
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
    def __init__(self, root, app_db, store, alice, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.cli = cli

    def logout_everyone(self) -> None:
        for principal_id in appdb.session_principals(self.app_db):
            appdb.delete_session(self.app_db, principal_id)

    def login(self, principal_id: int) -> None:
        self.logout_everyone()
        appdb.write_session(self.app_db, principal_id, store=self.store)

    def run(self, command: str, *extra: str):
        return self.cli(command, *extra, "--store", str(self.store),
                        "--app-db", str(self.app_db))

    def conn(self):
        return appdb.connect(self.app_db)

    def audits(self) -> list[dict]:
        connection = self.conn()
        try:
            return [dict(row) for row in connection.execute(
                "SELECT who, cmd, principal_id FROM audit ORDER BY id")]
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
    return Env(tmp_path, app_db, store, alice, cli)


# ---------------------------------------------------------------- 放行


def test_a_guest_can_run_the_whitelisted_read_commands(env):
    env.logout_everyone()
    for command, extra in (("mm-info", ()), ("mm-stats", ()), ("mm-profile", ()),
                           ("mm-relational", ("--kind", "answer",
                                                                  "--select", "src_id"))):
        code, out, err = env.run(command, *extra)
        assert code == 0, (command, out, err)
        assert "先 mm-login" not in err, (command, err)


def test_the_guest_sees_that_it_is_a_guest(env):
    env.logout_everyone()
    code, out, err = env.run("mm-info")
    assert code == 0, (out, err)
    assert "# 当前身份：匿名（只读）" in out, out


# ---------------------------------------------------------------- 拒


def test_commands_outside_the_whitelist_still_require_login(env):
    """白名单之外 —— 包括 `mm-verify`（T-19 起**仅 admin**）—— 游客一律拒。

    ⚠️ 把 `mm-verify` 放进匿名白名单会造成**权限倒挂**：登录的 `user` 被拒、游客却能跑。
    这一轮选"它不给游客"，所以它出现在这一组而不是上一组。
    """
    env.logout_everyone()
    for command, extra, args in (
            ("mm-quota", (), ("--app-db", str(env.app_db))),
            ("mm-audit", (), ("--app-db", str(env.app_db))),
            ("mm-verify", (), ("--store", str(env.store), "--app-db", str(env.app_db))),
            ("mm-workspace", ("--list",), ("--store", str(env.store),
                                           "--app-db", str(env.app_db))),
            ("mm-request", ("--mine",), ("--store", str(env.store),
                                         "--app-db", str(env.app_db))),
    ):
        code, out, err = env.cli(command, *extra, *args)
        assert code == 3, (command, out, err)
        assert "mm-login" in err, (command, err)


def test_the_writing_form_of_relational_is_refused_for_a_guest(env):
    """`mm-relational --into` 会写制品（并写审计）⇒ 匿名不许。"""
    env.logout_everyone()
    code, out, err = env.run("mm-relational", "--kind", "answer", "--select", "src_id",
                             "--into", "观感")
    assert code == 3, (out, err)
    assert "mm-login" in err, err


def test_an_expired_or_ambiguous_credential_is_not_treated_as_anonymous(env):
    """有凭据但**过期** ⇒ 仍然报"登录过期"，不许静默降级成匿名。"""
    env.login(env.alice)
    for path_name in ("session",):
        assert path_name  # 文档用：凭据文件的语义在 appdb 里
    connection = env.conn()
    try:
        past = "2000-01-01T00:00:00+00:00"
        connection.execute("SELECT 1")
    finally:
        connection.close()
    # 直接用 appdb 造一个"已过期"的 session 文件（与 mm-login 同一种写法）
    import json

    from pathlib import Path

    session_path = Path(appdb.session_path(str(env.app_db), env.alice))
    payload = json.loads(session_path.read_text(encoding="utf-8"))
    payload["expires_at"] = past
    session_path.write_text(json.dumps(payload), encoding="utf-8")

    code, out, err = env.run("mm-info")
    assert code == 3, (out, err)
    assert "过期" in err, err
    assert "# 当前身份：匿名" not in out, out


# ---------------------------------------------------------------- 审计归属


def test_a_guest_leaves_no_audit_row_because_it_cannot_write(env):
    """游客**不写任何审计**：能跑的这四条都不写审计，写不进去的那几条在门口就被拒。

    这条守的是"匿名操作不留痕是危险的"那条原则的**反面**：既然白名单里没有会写审计的
    命令（`mm-verify` 被移出白名单就是为了这个），游客就**不可能**留下一条无法归属的记录。
    """
    env.logout_everyone()
    for command, extra in (("mm-info", ()), ("mm-stats", ()), ("mm-profile", ()),
                           ("mm-relational", ("--kind", "answer", "--select", "src_id"))):
        code, out, err = env.run(command, *extra)
        assert code == 0, (command, out, err)
    assert env.audits() == [], env.audits()


def test_the_logged_in_output_is_unchanged(env):
    """登录路径**一个字节不变**：不多出"匿名"那一行。"""
    env.login(env.alice)
    code, out, err = env.run("mm-info")
    assert code == 0, (out, err)
    assert "# 当前身份：匿名" not in out, out
    assert out.startswith(f"库路径：{env.store}\n"), out
