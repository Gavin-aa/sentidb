"""M7 / T-20（读命令切片）：治理面 `--json` 的信封与四条读命令。

## 信封（与既有 17 条 `--json` **同一套**，不新造）

```json
{"command": "mm-audit", "total": 2, "limit": 50, "rows": [...]}
```
* **扁平一层**：`command` + 命令自己的键。不套 `{"data": …}`（既有 17 条全扁平，
  多一层就是第 18 种形状）；
* 编码固定：`ensure_ascii=False` / `sort_keys=True` / `separators=(",", ":")`——
  `json.loads(stdout)` 必须整体成功；
* `--json` 时 stdout **只有** JSON（不混表格、不混 `#` 说明行）；
* **参数错（退 3）仍然打人类文本到 stderr**：那条消息是给敲命令的人看的，
  JSON 化之后反而没人读。
"""
from __future__ import annotations

import json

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
        # mm-config / mm-audit / mm-quota 只吃 --app-db；mm-info 还要 --store。
        argv = [command, "--app-db", str(self.app_db)]
        if command in ("mm-info", "mm-request", "mm-ws-add", "mm-ws-remove",
                        "mm-workspace"):
            argv += ["--store", str(self.store)]
        return self.cli(*argv, *extra)

    def conn(self):
        return appdb.connect(self.app_db)

    def pending(self, src_id: str, ws_id: str = "ws_00000001") -> int:
        connection = self.conn()
        try:
            cursor = connection.execute(
                "INSERT INTO request(requested_by, ws_id, kind, src_id, task_key, state, "
                "requested_at, store_id) VALUES (?, ?, 'answer', ?, ?, "
                "'pending', '2026-11-14T00:00:00+00:00', ?)",
                (self.bob, ws_id, src_id, f"task-{src_id}", appdb.store_id(self.store)))
            connection.commit()
            return int(cursor.lastrowid)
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


def _load(out: str) -> dict:
    """整份 stdout 必须**只有一个** JSON 文档（`--json` 的契约）。"""
    return json.loads(out)


# ---------------------------------------------------------------- 信封


def test_json_is_one_flat_document_with_the_command_name(env):
    env.login(env.alice)
    code, out, err = env.run("mm-config", "--list", "--json")
    assert code == 0, (out, err)
    document = _load(out)
    assert document["command"] == "mm-config", document
    assert "data" not in document, "不许套二层信封"
    assert out.count("\n") == 1, out            # 只有一份 JSON，没有别的东西


def test_json_encoding_matches_the_existing_seventeen(env):
    """紧凑分隔符 + 键排序 + 不转义中文：与既有那些 `--json` 逐字同一套编码。"""
    env.login(env.alice)
    code, out, err = env.run("mm-info", "--json")
    assert code == 0, (out, err)
    text = out.rstrip("\n")
    assert '", "' not in text and '": ' not in text, text    # 紧凑分隔符
    assert "库" not in text or "\\u" not in text, text
    assert text.startswith('{"command":"mm-info"'), text


# ---------------------------------------------------------------- 四条读命令


def test_mm_audit_json_carries_outcome(env):
    """T-21 的 `outcome` **进读口**：失败留在账上又看不见，等于白留。"""
    request_id = env.pending("1001")
    env.login(env.alice)
    env.run("mm-request", "--reject", str(request_id))
    code, out, err = env.run("mm-audit", "--json")
    assert code == 0, (out, err)
    document = _load(out)
    assert document["total"] >= 1, document
    row = [item for item in document["rows"] if item["cmd"] == "mm-request --reject"][0]
    assert row["outcome"] == "rejected", row
    assert set(row) >= {"id", "at", "who", "cmd", "target_kind", "target_src_id", "seq",
                        "affected_rows", "note", "outcome"}, row


def test_mm_audit_table_has_the_outcome_column(env):
    """默认（人类）表格也加一列：账上有失败，表格里就得看得见。"""
    request_id = env.pending("1001")
    env.login(env.alice)
    env.run("mm-request", "--reject", str(request_id))
    code, out, err = env.run("mm-audit")
    assert code == 0, (out, err)
    header = out.splitlines()[0]
    assert header.split()[-1] == "outcome", header
    assert "rejected" in out, out


def test_mm_quota_json_mirrors_the_ledger(env):
    env.login(env.bob)
    code, out, err = env.run("mm-quota", "--json")
    assert code == 0, (out, err)
    document = _load(out)
    assert document["mode"] == "self" and document["command"] == "mm-quota", document
    assert set(document["limits"]) >= {"quota.cmd.per_day", "quota.cmd.per_month",
                                       "quota.bytes.per_day"}, document["limits"]
    assert isinstance(document["rows"], list) and isinstance(document["targets"], list)


def test_mm_config_json_lists_all_keys_and_echoes_a_set(env):
    env.login(env.alice)
    code, out, err = env.run("mm-config", "--list", "--json")
    assert code == 0, (out, err)
    listed = _load(out)
    assert set(listed["values"]) == set(appdb.CONFIG_DEFAULTS), listed

    code, out, err = env.run("mm-config", "--set", "quota.cmd.per_day", "7", "--json")
    assert code == 0, (out, err)
    update = _load(out)
    assert (update["key"], update["value"]) == ("quota.cmd.per_day", 7), update
    assert update["before"] == int(appdb.CONFIG_DEFAULTS["quota.cmd.per_day"]), update


def test_mm_info_json_reports_the_same_readings_as_the_table(env):
    env.login(env.alice)
    code, plain, err = env.run("mm-info")
    assert code == 0, (plain, err)
    code, out, err = env.run("mm-info", "--json")
    assert code == 0, (out, err)
    document = _load(out)
    assert document["head"] == 1 and document["next_seq"] == 2, document
    assert document["live"]["answer"] == 1, document
    assert document["defects"]["no_vector"] == 0, document
    # 与人类输出同一份读数：那张表里出现的库路径 / store_id 都在
    assert str(env.store) in plain and str(env.store) == document["store"], document


# ---------------------------------------------------------------- 规矩


def test_a_usage_error_still_prints_human_text_on_stderr(env):
    """`--json` 遇参数错：**stderr 保持人类文本**，stdout 一个字节都不出。"""
    # **argparse 那一档**才算"用法错误"：stdout 一个字节不出，stderr 说人话。
    # （handler 里抛的 UsageError 是**业务失败**，出 JSON —— 见
    #  	est_a_business_failure_is_json_not_silence。）
    env.login(env.alice)
    code, out, err = env.run("mm-audit", "--limit", "abc", "--json")
    assert code == 3, (out, err)
    assert out == "", out
    assert "invalid int value" in err and not err.lstrip().startswith("{"), err


def test_without_json_the_table_path_is_unchanged(env):
    """不带 `--json` ⇒ 还是那张表（`mm-config --list` 每行"键  值"）。"""
    env.login(env.alice)
    code, out, err = env.run("mm-config", "--list")
    assert code == 0, (out, err)
    assert out.splitlines()[0].startswith("quota.cmd.per_day "), out
    assert not out.lstrip().startswith("{"), out


# ---------------------------------------------------------------- 写命令的回执（第二批：2/5）

def test_ws_add_returns_a_receipt_not_just_ok(env):
    """回执要能回答"做了什么 / 改没改到"：mode + changed + t_seq。"""
    env.login(env.alice)
    workspace = env.cli("mm-workspace", "--create", "j", "--store", str(env.store),
                        "--app-db", str(env.app_db))
    assert workspace[0] == 0, workspace
    ws_id = workspace[1].split("（")[0].split("：")[-1].strip()

    code, out, err = env.run("mm-ws-add", "answer", "1001", "--workspace", ws_id, "--json")
    assert code == 0, (out, err)
    receipt = _load(out)
    assert receipt["command"] == "mm-ws-add" and receipt["mode"] == "join", receipt
    assert receipt["outcome"] == "ok" and receipt["changed"] is True, receipt
    assert receipt["ws_id"] == ws_id and receipt["src_id"] == "1001", receipt

    # 第二次是幂等未命中：**仍然是成功**，但 changed 必须是 False
    code, out, err = env.run("mm-ws-add", "answer", "1001", "--workspace", ws_id, "--json")
    assert code == 0, (out, err)
    again = _load(out)
    assert again["changed"] is False and again["outcome"] == "ok", again


def test_ws_remove_returns_the_same_receipt_shape(env):
    env.login(env.alice)
    workspace = env.cli("mm-workspace", "--create", "j", "--store", str(env.store),
                        "--app-db", str(env.app_db))
    ws_id = workspace[1].split("（")[0].split("：")[-1].strip()
    env.run("mm-ws-add", "answer", "1001", "--workspace", ws_id)

    code, out, err = env.run("mm-ws-remove", "answer", "1001", "--workspace", ws_id, "--json")
    assert code == 0, (out, err)
    receipt = _load(out)
    assert receipt["mode"] == "leave" and receipt["changed"] is True, receipt


def test_a_business_failure_is_json_not_silence(env):
    """业务失败（这里是"工作区不存在"）**出 JSON**：outcome=failed + 
eason。
    退出码不变；stderr 仍然有那句人话（同一份文案）。"""
    env.login(env.alice)
    code, out, err = env.run("mm-ws-add", "answer", "1001", "--workspace", "ws_ffffffff",
                             "--json")
    assert code == 3, (out, err)
    document = _load(out)
    assert document["outcome"] == "failed" and document["reason"], document
    assert "工作区" in document["reason"], document
    assert err.strip(), "stderr 也要有那句话（人要看）"


# ---------------------------------------------------------------- 第二批 3/3：account / workspace / request

def _create_workspace(env) -> str:
    code, out, err = env.run("mm-workspace", "--create", "j", "--json")
    assert code == 0, (out, err)
    return _load(out)["ws_id"]


def test_account_json_lists_accounts_and_status(env):
    env.login(env.alice)
    code, out, err = env.run("mm-account", "--list", "--json")
    assert code == 0, (out, err)
    document = _load(out)
    assert document["mode"] == "list" and document["total"] == 2, document
    assert {item["name"] for item in document["items"]} == {"alice", "bob"}, document

    code, out, err = env.run("mm-account", "--list", "--status", "--json")
    assert code == 0, (out, err)
    status = _load(out)
    assert status["mode"] == "status", status
    alice = [item for item in status["items"] if item["name"] == "alice"][0]
    assert alice["role"] == "admin" and alice["workspaces"] == 0, alice
    assert "credential_expires_at" in alice, alice


def test_workspace_create_and_update_receipts(env):
    env.login(env.alice)
    ws_id = _create_workspace(env)

    # 刚建好：corpus_seq 就是当前 head，所以 changed=false，但两个观测时间照样给
    code, out, err = env.run("mm-workspace", "--update", ws_id, "--json")
    assert code == 0, (out, err)
    receipt = _load(out)
    assert receipt["mode"] == "update" and receipt["changed"] is False, receipt
    for key in ("from_time", "to_time"):
        value = receipt[key]
        # D-02 的显示口径：观测时间 YYYY-MM-DD HH:MM，不是 #N
        assert len(value) == 16 and value[10] == " " and value[4] == "-", (key, value)
        assert "#" not in value, (key, value)

    # 有成员且 head 前进：changed=true，updatable 数到"锚之后又被观测过"的成员
    env.run("mm-ws-add", "answer", "1001", "--workspace", ws_id)
    from sentidb.embedding.hashing import HashingEmbedding
    from sentidb.identity import EntityKey
    from sentidb.multimodel import MultiModelStore

    model = HashingEmbedding(dim=DIM)
    store = MultiModelStore(str(env.store), embedding=model)
    try:
        text = "正文 1001 改过"
        store.put(EntityKey("answer", 1001),
                  row={"author_id": f"{2:032x}", "question_id": 3001,
                       "body_text": text, "voteup_count": 2, "comment_count": 0,
                       "created_at": 20260302},
                  vector=[float(value) for value in model.embed([text])[0]])
    finally:
        store.close()
    code, out, err = env.run("mm-workspace", "--update", ws_id, "--json")
    assert code == 0, (out, err)
    moved = _load(out)
    assert moved["changed"] is True and moved["size"] == 1, moved
    assert moved["updatable"] == 1, moved


def test_request_list_and_cancel_json(env):
    request_id = env.pending("1001")
    env.login(env.alice)
    code, out, err = env.run("mm-request", "--list", "--json")
    assert code == 0, (out, err)
    listing = _load(out)
    assert listing["mode"] == "list" and listing["total"] == 1, listing
    assert listing["items"][0]["state"] == "pending", listing

    env.login(env.bob)
    code, out, err = env.run("mm-request", "--cancel", str(request_id), "--json")
    assert code == 0, (out, err)
    cancelled = _load(out)
    assert (cancelled["mode"], cancelled["outcome"], cancelled["state"]) == (
        "cancel", "rejected", "cancelled"), cancelled


def test_approve_receipt_matches_the_request_state(env, monkeypatch):
    """最要紧的一条：审批回执的 outcome 与申请行最终状态一一对应。

    这里走失败路径（抓取就失败）：state=failed 则 outcome=failed。
    """
    env.login(env.alice)
    created = env.run("mm-workspace", "--create", "j", "--json")
    assert created[0] == 0, created
    request_id = env.pending("4242", ws_id=_load(created[1])["ws_id"])

    from sentidb import cli as cli_module

    def explode(*_args, **_kwargs):
        raise RuntimeError("cookie 过期")

    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", explode)
    code, out, err = env.run("mm-request", "--approve", str(request_id), "--json")
    assert code == 1, (out, err)
    receipt = _load(out)
    assert receipt["mode"] == "approve" and receipt["outcome"] == "failed", receipt
    assert receipt["state"] == "failed" and receipt["request_id"] == request_id, receipt
    connection = env.conn()
    try:
        row = connection.execute("SELECT state FROM request WHERE id = ?",
                                 (request_id,)).fetchone()
        assert str(row["state"]) == receipt["state"], dict(row)
    finally:
        connection.close()
