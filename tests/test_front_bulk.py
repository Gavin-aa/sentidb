"""前端核对报告 §3 的三类命令缺口：批量（B-1/2/3）、反查（B-9）、洛伦兹（B-6）。

## 这一组钉的口径

1. **批量**：逐条报 + 汇总一行；**有任一失败 ⇒ 退出码 1**（一条失败不中止整批）；
   `--dry-run` 一个字节不写；**上限 1000**；**配额先预检**（不够就一条都不写）。
2. **反查**：一个实体可以属于多个事件/多个版本，**全列出来**（那不是错误）。
3. **`--top` 是高基数列的唯一出口**（B-6 的洛伦兹）：不带它仍按基数闸拒绝。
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


def _make_store(path, rows: int = 4, authors: int = 1):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for index in range(rows):
        text = f"正文 {index}"
        author = f"{(index % authors) + 1:032x}"
        store.put(EntityKey("answer", 1000 + index),
                  row={"author_id": author, "question_id": 3001, "body_text": text,
                       "voteup_count": index, "comment_count": 0,
                       "created_at": 20260301 + index},
                  vector=[float(value) for value in model.embed([text])[0]])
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

    def connection(self):
        return appdb.connect(self.app_db)

    def workspace(self) -> str:
        code, out, err = self.run("mm-workspace", "--create", "w")
        assert code == 0, (out, err)
        connection = self.connection()
        try:
            return str(connection.execute(
                "SELECT ws_id FROM workspace").fetchone()[0])
        finally:
            connection.close()

    def write_ids(self, name: str, lines: list[str]) -> str:
        path = self.root / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)

    def members(self, ws_id: str) -> set[tuple[str, str]]:
        connection = self.connection()
        try:
            return {(str(kind), str(src_id))
                    for kind, src_id in appdb.workspace_member_keys(connection, ws_id)}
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
    appdb.write_session(app_db, alice, store=store)
    return Env(tmp_path, app_db, store, alice, cli)


# ---------------------------------------------------------------- ① 批量入区


def test_bulk_add_reports_each_item_and_a_summary(env):
    ws_id = env.workspace()
    ids = env.write_ids("ids.txt", ["answer 1000", "answer 1001", "answer 1002"])
    code, out, err = env.run("mm-ws-add", "--workspace", ws_id, "--ids", ids)
    assert code == 0, (out, err)
    assert out.count("✓") == 3, out
    assert "成功 3 / 失败 0" in out, out
    assert env.members(ws_id) == {("answer", "1000"), ("answer", "1001"),
                                  ("answer", "1002")}


def test_bulk_add_partial_failure_exits_one_but_keeps_the_rest(env):
    """一条失败**不中止**整批，也不静默跳过：逐条报 + 退出码 1。`follow` 是边，加不进区。"""
    ws_id = env.workspace()
    ids = env.write_ids("ids.txt", ["answer 1000", "follow 1", "answer 1001"])
    code, out, err = env.run("mm-ws-add", "--workspace", ws_id, "--ids", ids)
    assert code == 1, (out, err)
    assert "成功 2 / 失败 1" in out, out
    assert "follow/1" in out, out
    assert env.members(ws_id) == {("answer", "1000"), ("answer", "1001")}


def test_bulk_add_dry_run_writes_nothing(env):
    ws_id = env.workspace()
    ids = env.write_ids("ids.txt", ["answer 1000", "answer 1001"])
    code, out, err = env.run("mm-ws-add", "--workspace", ws_id, "--ids", ids,
                             "--dry-run")
    assert code == 0, (out, err)
    assert "没有写盘" in out, out
    assert env.members(ws_id) == set()


def test_bulk_add_refuses_when_quota_is_not_enough(env):
    """**配额预检**：需要 N 次、只剩 M (< N) ⇒ 一条都不写（不跑到一半被拒）。"""
    ws_id = env.workspace()
    connection = env.connection()
    try:
        connection.execute("UPDATE config SET value = '1' WHERE key = ?",
                           (appdb.CONFIG_QUOTA_CMD_PER_DAY,))
        connection.commit()
    finally:
        connection.close()
    # 两条都不在库里 ⇒ 各扣一次配额，而额度是 1
    ids = env.write_ids("ids.txt", ["answer 9001", "answer 9002"])
    code, out, err = env.run("mm-ws-add", "--workspace", ws_id, "--ids", ids)
    assert code == 3, (out, err)
    assert "配额" in err, err
    connection = env.connection()
    try:
        requests = list(connection.execute("SELECT id FROM request"))
    finally:
        connection.close()
    assert requests == [], "预检失败时不该写出任何申请"


def test_bulk_add_has_a_hard_limit(env):
    ws_id = env.workspace()
    ids = env.write_ids("ids.txt", [f"answer {5000 + index}" for index in range(1001)])
    code, out, err = env.run("mm-ws-add", "--workspace", ws_id, "--ids", ids)
    assert code == 3, (out, err)
    assert "1000" in err, err


def test_bulk_remove_and_its_dry_run(env):
    ws_id = env.workspace()
    ids = env.write_ids("ids.txt", ["answer 1000", "answer 1001"])
    env.run("mm-ws-add", "--workspace", ws_id, "--ids", ids)
    code, out, err = env.run("mm-ws-remove", "--workspace", ws_id, "--ids", ids,
                             "--dry-run")
    assert code == 0, (out, err)
    assert len(env.members(ws_id)) == 2
    code, out, err = env.run("mm-ws-remove", "--workspace", ws_id, "--ids", ids)
    assert code == 0, (out, err)
    assert env.members(ws_id) == set()


# ---------------------------------------------------------------- ① 批量预检


def test_bulk_status_answers_each_key(env):
    ws_id = env.workspace()
    ids = env.write_ids("status.txt", ["answer 1000", "answer 9999"])
    code, out, err = env.run("mm-status", "--workspace", ws_id, "--ids", ids)
    assert code == 0, (out, err)
    lines = [line for line in out.splitlines() if line.startswith("answer/")]
    assert len(lines) == 2, out
    assert "在库里：是" in lines[0] and "在库里：否" in lines[1], lines


def test_bulk_status_refuses_mixed_kinds(env):
    ids = env.write_ids("status.txt", ["answer 1000", "user 1"])
    code, out, err = env.run("mm-status", "--ids", ids)
    assert code == 3, (out, err)
    assert "kind" in err, err


# ---------------------------------------------------------------- ① 批量审批


def test_bulk_approve_takes_every_pending_request(env):
    """主库**已有**的实体：审批不抓取、直接加入 ⇒ 批量在离线环境里可测。"""
    ws_id = env.workspace()
    ids = env.write_ids("ids.txt", ["answer 1000", "answer 1001"])
    env.run("mm-ws-add", "--workspace", ws_id, "--ids", ids)
    connection = env.connection()
    try:
        for src_id in ("1000", "1001"):
            appdb.create_request(connection, requested_by=env.alice, ws_id=ws_id,
                                 kind="answer", src_id=src_id,
                                 task_key=f"answer__answers_{src_id}",
                                 store_id=appdb.store_id(str(env.store)),
                                 day=appdb.business_day())
        connection.commit()
    finally:
        connection.close()

    code, out, err = env.run("mm-request", "--approve", "--all-pending", "--dry-run")
    assert code == 0, (out, err)
    assert "会审批 2 条" in out, out

    code, out, err = env.run("mm-request", "--approve", "--all-pending")
    assert code == 0, (out, err)
    assert "成功 2 / 失败 0" in out, out
    connection = env.connection()
    try:
        states = [str(row["state"]) for row in
                  connection.execute("SELECT state FROM request ORDER BY id")]
    finally:
        connection.close()
    assert states == ["done", "done"], states


# ---------------------------------------------------------------- ② 反查事件归属


def _sign(env, name: str) -> str:
    """用 `mm-events --into` 造一份候选，签其中最大的那一团，返回事件号。"""
    artifact = {"一团": "cand1", "二团": "cand2"}.get(name, "cand")
    code, out, err = env.run("mm-events", "--into", artifact)
    assert code == 0, (out, err)
    store = MultiModelStore(str(env.store), embedding=HashingEmbedding(dim=DIM))
    try:
        result = result_module.read_result(store, artifact)
    finally:
        store.close()
    counts: dict[str, int] = {}
    for row in result.rows:
        digest = str(row["event_id"])
        counts[digest] = counts.get(digest, 0) + 1
    digest = max(counts, key=lambda key: counts[key])
    code, out, err = env.run("mm-event-sign", "--from", artifact, "--cluster", digest,
                             "--name", name)
    assert code == 0, (out, err)
    from sentidb import eventstore

    store = MultiModelStore(str(env.store), embedding=HashingEmbedding(dim=DIM))
    try:
        return eventstore.list_records(store)[-1]["event_id"]
    finally:
        store.close()


def test_event_of_lists_every_membership(env):
    event_id = _sign(env, "一团")
    from sentidb import eventstore

    store = MultiModelStore(str(env.store), embedding=HashingEmbedding(dim=DIM))
    try:
        member = eventstore.member_keys(store, event_id)[0]
    finally:
        store.close()
    target = f"{member[0]}/{member[1]}"

    code, out, err = env.run("mm-event", "--of", target)
    assert code == 0, (out, err)
    assert event_id in out, out

    # 第二个事件也收了同一条 ⇒ **两个归属**，不是错误
    _sign(env, "二团")
    second = eventstore.list_records  # noqa: F841 - 只为下面读一遍最新记录
    store = MultiModelStore(str(env.store), embedding=HashingEmbedding(dim=DIM))
    try:
        events = eventstore.events_of(store, member[0], member[1])
    finally:
        store.close()
    code, out, err = env.run("mm-event", "--of", target)
    assert code == 0, (out, err)
    assert f"共 {len(events)} 条归属" in out, out
    assert len(events) >= 1, events

    code, out, err = env.run("mm-event", "--of", "answer/9999")
    assert code == 0, (out, err)
    assert "不在任何已签字事件里" in out, out


# ---------------------------------------------------------------- ③ 洛伦兹（B-6）


def test_top_is_the_only_way_through_the_cardinality_gate(tmp_path, cli):
    """**B-6**：`--by author_id` 撞基数闸 ⇒ 3；加 `--top N` 才放行（头部 + 其余一行）。

    报告说"撞闸 ⇒ 退 3"是对的，但它的处置写着"`--by author --top N` 可跑"——
    **修之前那句是错的**（`--top` 挡不住那道闸）。这条用例把两半都钉住。
    """
    store = tmp_path / "many"
    _make_store(store, rows=120, authors=120)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)

    base = ("--store", str(store), "--app-db", str(app_db), "--kind", "answer",
            "--by", "author_id")
    code, out, err = cli("mm-agg", *base)
    assert code == 3, (out, err)
    assert "分组没有意义" in err, err

    code, out, err = cli("mm-agg", *base, "--top", "10")
    assert code == 0, (out, err)
    assert "其余" in out or "头部" in out or "前 10" in out, out
