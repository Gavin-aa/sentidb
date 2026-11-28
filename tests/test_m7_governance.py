"""M7 / T-19：运维面五条（`mm-verify` / `mm-rebuild` / `mm-compact` / `mm-snapshot` /
`mm-import`）的**权限门**与**审计**。

## 这一组钉的是什么

这五条原来**任何登录用户都能跑**：`mm-rebuild` 重写索引、`mm-compact` 回收段、
`mm-snapshot` 写盘、`mm-import` 灌数据、`mm-verify` 是特权诊断。它们改的是**库本身**，
不是"谁的工作区"⇒ 判定是"你在库里是不是 admin"（`_require_admin` 那一句），
且门排在 handler **之前**（不通过就一个字节都不动库）。

留痕：成功之后**由分派层补一条审计**（一处代码覆盖五条）——`affected_rows` 给
`None`（规模由各命令自己的输出报），`note` 记参数与 `exit=0`。失败**不写**审计。
"""
from __future__ import annotations

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8
GOVERNED = ("mm-rebuild", "mm-compact", "mm-snapshot", "mm-import")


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

    def bind(self, principal_id: int, store) -> None:
        """把身份绑到**另一个库路径**上（`mm-import` 建新库要用：

        session 绑的是库身份（绝对路径的哈希），不绑到目标上就会被
        `require_same_store` 挡住——那是既有判据，不是 T-19 加的）。
        """
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, principal_id, store=store)

    def run(self, command: str, *extra: str):
        return self.cli(command, "--store", str(self.store),
                        "--app-db", str(self.app_db), *extra)

    def audits(self) -> list[dict]:
        connection = appdb.connect(self.app_db)
        try:
            return [dict(row) for row in connection.execute(
                "SELECT who, cmd, affected_rows, note FROM audit ORDER BY id")]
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


#: 五条各自的"能跑起来的最小调用"：门要在**动作之前**，所以用真实的参数试。
ARGV = {
    "mm-verify": (),  # N-09 裁决：**只读体检**，所有登录用户都能跑，不在门里
    "mm-rebuild": ("--dry-run",),
    "mm-compact": ("--dry-run",),
    "mm-snapshot": ("--out", "SNAP"),
    "mm-import": ("--from-jsonl", "IMPORT"),
}


def _argv(env: Env, command: str) -> list[str]:
    items = []
    for token in ARGV[command]:
        if token == "SNAP":
            items.append(str(env.root / "snap"))
        elif token == "IMPORT":
            items.append(str(env.root / "empty.jsonl"))
        else:
            items.append(token)
    return items


def test_every_governance_command_refuses_a_non_admin(env):
    """五个都是 3，且消息说"这是权限，不是登录状态"；**动作一件都没发生**。"""
    env.login(env.bob)
    (env.root / "empty.jsonl").write_text("", encoding="utf-8")
    for command in GOVERNED:
        code, out, err = env.run(command, *_argv(env, command))
        assert code == 3, (command, out, err)
        assert "只有 admin" in err, (command, err)
        assert "权限" in err, (command, err)
    # 快照目录没被建、审计一行都没有（门排在 handler 之前）
    assert not (env.root / "snap").exists()
    assert env.audits() == []


def test_an_admin_success_writes_one_audit_row_per_command(env):
    env.login(env.alice)
    # `mm-verify` 跑一次，但它**不写审计**（N-09 裁决：读命令不写审计）
    code, out, err = env.run("mm-verify")
    assert code == 0, (out, err)
    env.run("mm-compact", "--dry-run")
    env.run("mm-snapshot", "--out", str(env.root / "snap"))

    rows = env.audits()
    assert [row["cmd"] for row in rows] == ["mm-compact", "mm-snapshot"], rows
    assert {row["who"] for row in rows} == {"alice"}
    # 规模那一格**不编**：由各命令自己的输出报
    assert all(row["affected_rows"] is None for row in rows), rows
    # `note` 记参数：`--dry-run` 与 `--out` 都能从审计里看出来
    assert any("dry_run=True" in row["note"] for row in rows), rows
    assert any("out=" in row["note"] for row in rows), rows


def test_a_plain_user_can_run_verify_and_it_leaves_no_audit(env):
    """**N-09 的裁决**：`mm-verify` 是**只读体检**，普通用户也该能自查数据质量。

    它同时守 `D-59 ⑧`（读命令不写审计）：体检**不许**留一行"谁查过"——
    那是读，不是运维动作。
    """
    env.login(env.bob)
    code, out, err = env.run("mm-verify")
    assert code == 0, (out, err)
    assert "结论：" in out, out
    assert [row for row in env.audits() if row["cmd"] == "mm-verify"] == []
    assert env.audits() == []


def test_a_failed_action_does_not_write_an_audit_row(env):
    """审计是"做成了"的读数：失败不写（失败的原因归 T-21 那一批）。"""
    env.login(env.alice)
    before = len(env.audits())
    code, out, err = env.run("mm-snapshot", "--out", str(env.root))   # 目标非空 ⇒ 3
    assert code == 3, (out, err)
    assert len(env.audits()) == before


def test_the_gate_comes_before_any_store_work(env):
    """非 admin 连 store 都不该被开：`mm-compact` 不被挡住的话会回收段。

    判据：被挡住之后，库里**没有任何新文件**（`mm-rebuild` / `mm-compact` 都会写盘）。
    """
    env.login(env.bob)
    before = {path.name for path in env.store.iterdir()}
    for command in ("mm-rebuild", "mm-compact"):
        code, _out, err = env.run(command)
        assert code == 3, (command, err)
    assert {path.name for path in env.store.iterdir()} == before


def test_the_admin_output_is_unchanged(env):
    """门与审计都**不碰 stdout**：admin 看到的输出与加门之前同一份。"""
    env.login(env.alice)
    code, out, err = env.run("mm-verify")
    assert code == 0, (out, err)
    assert out.startswith(f"库路径：{env.store}\nhead："), out
    assert "结论：" in out, out


# ---------------------------------------------------------------- `mm-import`（五条里唯一建新库的）

#: 一行**最小合法** JSONL：扁平的 JSON 对象 + `kind` / `src_id` + 该 kind 的必填列。
JSONL_LINE = ('{"kind": "answer", "src_id": "1", "author_id": "' + f"{2:032x}" + '"'
              ', "question_id": "3001", "body_text": "正文 1", "voteup_count": 0'
              ', "comment_count": 0, "created_at": 20260301, "updated_at": 20260301}')


def test_import_success_creates_the_store_and_writes_one_audit_row(env):
    """成功路径：建出新库 + **一条**审计（`cmd=mm-import`，`note` 里能看到输入是哪份 JSONL）。

    `mm-import` 是五条里唯一**建新库**的，而 session 绑的是**库身份** ⇒ 夹具先把身份绑到
    目标路径上（`write_session` 只算绝对路径的哈希，不要求目录已经存在）。
    """
    source = env.root / "one.jsonl"
    source.write_text(JSONL_LINE + "\n", encoding="utf-8")
    target = env.root / "imported"
    env.bind(env.alice, target)
    before = len(env.audits())

    code, out, err = env.cli("mm-import", "--store", str(target),
                             "--app-db", str(env.app_db), "--from-jsonl", str(source))
    assert code == 0, (out, err)
    assert target.is_dir(), out

    rows = env.audits()
    assert len(rows) == before + 1, rows
    assert rows[-1]["cmd"] == "mm-import" and rows[-1]["who"] == "alice", rows[-1]
    assert "from_jsonl=" in rows[-1]["note"], rows[-1]


def test_a_failed_import_leaves_no_audit_row(env):
    """**失败**的整库导入**不留痕**：审计是"做成了"的读数。

    这条是**定死的**（不是"还没做"）：一次导入在门之后、写库途中失败时，"谁试图导入"
    属于 T-21 那批"失败也要留痕"的口径；在那之前审计只回答"谁做成了什么"，
    否则 `audit` 里会出现查不到对应结果的半条记录。
    """
    empty = env.root / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    target = env.root / "nothing"
    env.bind(env.alice, target)
    before = len(env.audits())

    code, out, err = env.cli("mm-import", "--store", str(target),
                             "--app-db", str(env.app_db), "--from-jsonl", str(empty))
    assert code == 3, (out, err)
    assert "一条实体都没装进去" in err, err
    assert len(env.audits()) == before
