"""M2a：区级 `corpus_seq` 的存储层 + `mm-workspace --update`（D-02）。

## 这一组钉的是什么

D-02 的三条（本批只做**存储与命令**，读面归下一批）：

1. **区有一个 `corpus_seq`**：建区时 = 当时的 head（不是 0，也不是"永远最新"）；
2. **更新 = 把它推到当前 head**：全区一起走；已经是 head ⇒ **退 0** + 「已经是最新」，
   不是错误；读数用**观测时间**，界面上不出现 `#N`（D-02 的显示口径）；
3. **加成员时 `corpus_seq = max(corpus_seq, 新成员的入库 seq)`**：这是"申请批准 → 入库 →
   自动投影"那条链上"东西批下来了、区里却看不见"的解法；`op='remove'` **不动**锚。

另外两条同批的口径：

* **老库迁移**：本版之前的 `app.db` 没有这两列，打开时补上、老区钉到**当前 head**
  （0 会让它们永远"落后于全部"）；迁移幂等（第二次打开一个字节都不写）；
* **N-04「上次进入」**：`--select` 切区时写 `last_entered_at`。

## 为什么"迁移"用**真的老形状**的库来测

用今天的 `ensure_schema` 建库再断列，测到的是"新库"，而老库的 `workspace` 表是
**没有这两列**的那一张。所以这里 `DROP TABLE` 之后按**本版之前的 DDL 逐字**重建，
再插一行区——迁移要走的就是这一条路。
"""
from __future__ import annotations

import re

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8


def _make_store(path) -> None:
    """一个真的小库：`put_row` 一次 = 一笔提交，于是 head 会往上走（不靠猜）。"""
    store = loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))
    store.put_row(EntityKey("user", f"{1:032x}"),
                  {"url_token": "alice", "name": "alice", "headline": "",
                   "follower_count": 0, "answer_count": 0})
    store.close()


def _head(path) -> int:
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(str(path))
    try:
        return int(store.head)
    finally:
        store.close()


def _more_content(path, tag: str) -> int:
    """再落一笔（head 前进一格），返回**落完之后**的 head。"""
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(str(path), embedding=HashingEmbedding(dim=DIM))
    try:
        store.put_row(EntityKey("user", f"{tag:032x}"),
                      {"url_token": f"u{tag}", "name": f"u{tag}", "headline": "",
                       "follower_count": 0, "answer_count": 0})
        return int(store.head)
    finally:
        store.close()


def _put_answer(path, text: str, *, voteup: int = 1, src: int = 1001) -> int:
    """写/改 answer 的正文与赞数（同一实体再写一次 = 一个新版本），返回落完后的 head。"""
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(str(path), embedding=HashingEmbedding(dim=DIM))
    try:
        store.put(EntityKey("answer", src),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": voteup, "comment_count": 0, "created_at": src},
                  vector=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        return int(store.head)
    finally:
        store.close()


class Env:
    def __init__(self, app_db, store, alice, bob, cli) -> None:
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

    def run(self, *argv: str):
        return self.cli("mm-workspace", "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def create(self, name: str) -> str:
        code, out, err = self.run("--create", name)
        assert code == 0, (out, err)
        found = re.search(r"ws_[0-9a-f]{8}", out)
        assert found is not None, out
        return found.group(0)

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
    app_db = tmp_path / "appdata" / "app.db"
    store = tmp_path / "store"
    _make_store(store)
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    connection = appdb.connect(app_db)
    try:
        bob = appdb.create_principal(connection, "bob", "pw-bob")
        connection.commit()
    finally:
        connection.close()
    out = Env(app_db, store, alice, bob, cli)
    out.login(alice)
    return out


def _pin(env: Env, ws_id: str) -> int:
    connection = env.conn()
    try:
        return appdb.workspace_corpus_seq(connection, ws_id)
    finally:
        connection.close()


# ---------------------------------------------------------------- 1. 建区 = 当前 head


def test_a_new_workspace_is_pinned_at_the_head_it_was_created_on(env):
    """建区的锚 = **那一刻**的 head：看得见之前入库的一切、看不见之后的。"""
    head_before = _head(env.store)
    ws_id = env.create("内卷研究")
    assert _pin(env, ws_id) == head_before

    # 库往前走一格：区的锚**不动**（"平时冻结"——D-02 的前提）
    _more_content(env.store, 7)
    assert _pin(env, ws_id) == head_before


# ---------------------------------------------------------------- 2. --update


def test_update_pushes_the_region_to_the_head_and_reports_times_not_version_numbers(env):
    """`--update` 把锚推到当前 head；读数用**观测时间**，界面不出现 `#N`。"""
    ws_id = env.create("内卷研究")
    connection = env.conn()
    try:
        appdb.set_member(connection, ws_id, "answer", "1001", "add",
                         at_seq=_head(env.store), store_head=_head(env.store),
                         store_id=env.store_id)
        connection.commit()
    finally:
        connection.close()
    pinned = _pin(env, ws_id)

    head = _more_content(env.store, 8)
    assert head > pinned

    code, out, err = env.run("--update", ws_id)
    assert code == 0, (out, err)
    assert _pin(env, ws_id) == head
    # 两段观测时间（旧 → 新），形如 `2026-11-14 16:40`
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} → \d{4}-\d{2}-\d{2} \d{2}:\d{2}", out), out
    assert "1 条成员现在按" in out, out
    # D-02 的显示口径：**界面上不出现版本号**
    assert not re.search(r"#\d", out), out
    assert "内卷研究" in out, out


def test_update_on_the_current_head_exits_zero_and_says_it_is_up_to_date(env):
    """已经是 head ⇒ 退 0 + 「已经是最新」，**不是错误**；审计仍留一行（`affected_rows=0`）。"""
    ws_id = env.create("内卷研究")
    head = _head(env.store)

    code, out, err = env.run("--update", ws_id)
    assert code == 0, (out, err)
    assert "已经是最新（" in out, out
    assert _pin(env, ws_id) == head

    connection = env.conn()
    try:
        row = connection.execute(
            "SELECT affected_rows FROM audit WHERE cmd = 'mm-workspace --update' "
            "ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        connection.close()
    assert row is not None and int(row["affected_rows"]) == 0, (row and dict(row))


def test_update_is_owner_only_so_admin_cannot_reframe_someone_elses_region(env):
    """与改名/共享同一格：admin 能读、能删，**不能替别人改内容**（更新改的是取景）。"""
    env.login(env.bob)
    ws_id = env.create("bob 的区")
    env.login(env.alice)
    _more_content(env.store, 9)

    code, out, err = env.run("--update", ws_id)
    assert code == 3, (out, err)
    assert "owner" in err, err
    assert _pin(env, ws_id) < _head(env.store)


def test_update_refuses_the_main_sentinel_and_unknown_ws_id(env):
    """`main` 不是一条区记录；不存在的 ws_id ⇒ 3（拒绝与空集分得开）。"""
    code, out, err = env.run("--update", "main")
    assert code == 3, (out, err)
    assert "主工作区" in err, err
    code, out, err = env.run("--update", "ws_00000000")
    assert code == 3, (out, err)
    assert "没有这个工作区" in err, err


# ---------------------------------------------------------------- 3. 加成员抬锚


def test_adding_a_member_lifts_the_pin_to_that_members_seq(env):
    """D-02 第 3 条：`corpus_seq = max(corpus_seq, 成员的 seq)`——批下来了就看得见。"""
    ws_id = env.create("待审批")
    pinned = _pin(env, ws_id)
    head = _more_content(env.store, 10)
    assert head > pinned

    connection = env.conn()
    try:
        appdb.set_member(connection, ws_id, "answer", "1001", "add",
                         at_seq=head, store_head=head, store_id=env.store_id)
        connection.commit()
    finally:
        connection.close()
    assert _pin(env, ws_id) == head


def test_removing_a_member_does_not_move_the_pin(env):
    """`op='remove'` **不动** `corpus_seq`：移出一个 key 不改"这个区看见哪一版"。"""
    ws_id = env.create("移出测试")
    connection = env.conn()
    try:
        head = _head(env.store)
        appdb.set_member(connection, ws_id, "answer", "1001", "add",
                         at_seq=head, store_head=head, store_id=env.store_id)
        connection.commit()
    finally:
        connection.close()
    before = _pin(env, ws_id)

    connection = env.conn()
    try:
        head = _head(env.store)
        appdb.set_member(connection, ws_id, "answer", "1001", "remove",
                         at_seq=head, store_head=head, store_id=env.store_id)
        connection.commit()
    finally:
        connection.close()
    assert _pin(env, ws_id) == before


# ---------------------------------------------------------------- 4. N-04「上次进入」


def test_select_records_the_last_entered_at(env):
    """`--select` 是"进入"这个区：写 `last_entered_at`；`--select main` 没有区可记。"""
    ws_id = env.create("要进去的区")
    connection = env.conn()
    try:
        row = connection.execute(
            "SELECT last_entered_at FROM workspace WHERE ws_id = ?", (ws_id,)).fetchone()
    finally:
        connection.close()
    assert row["last_entered_at"] is None            # 建区不等于"进去过"

    code, out, err = env.run("--select", ws_id)
    assert code == 0, (out, err)
    connection = env.conn()
    try:
        row = connection.execute(
            "SELECT last_entered_at FROM workspace WHERE ws_id = ?", (ws_id,)).fetchone()
    finally:
        connection.close()
    assert row["last_entered_at"] is not None, dict(row)


# ---------------------------------------------------------------- 5. 老库迁移


#: **本版之前**的 `workspace` DDL（逐字），去掉 M2a 的两列——它才是老库的形状。
OLD_WORKSPACE_DDL = """
CREATE TABLE workspace_old(
  ws_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  visibility TEXT NOT NULL DEFAULT 'private'
    CHECK (visibility IN ('private','shared')),
  created_at TEXT NOT NULL,
  owner INTEGER NOT NULL REFERENCES principal(id),
  store_id TEXT NOT NULL,
  UNIQUE (owner, name)
);
"""


@pytest.fixture
def legacy_env(env) -> Env:
    """把这个库的 `workspace` 表换成**老形状**（没有 `corpus_seq` / `last_entered_at`）。"""
    connection = env.conn()
    try:
        connection.executescript(OLD_WORKSPACE_DDL)
        connection.execute("INSERT INTO workspace_old(ws_id, name, visibility, created_at, "
                           "owner, store_id) SELECT ws_id, name, visibility, created_at, owner, "
                           "store_id FROM workspace")
        connection.execute("DROP TABLE workspace")
        connection.execute("ALTER TABLE workspace_old RENAME TO workspace")
        connection.commit()
        columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(workspace)")}
    finally:
        connection.close()
    assert "corpus_seq" not in columns            # 夹具自检：真的是老形状
    return env


def test_an_old_app_db_is_migrated_when_it_is_opened(legacy_env):
    """老库打开：补两列 + 老区钉到当前 head；`name` / `created_at` / `owner` 不变。幂等。"""
    env = legacy_env
    head = _head(env.store)
    # 老库里的区是**手工**插进去的（那时候没有 corpus_seq 这一列）
    ws_id = "ws_legacy001"
    connection = env.conn()
    try:
        connection.execute(
            "INSERT INTO workspace(ws_id, name, visibility, created_at, owner, store_id) "
            "VALUES (?, ?, 'private', ?, ?, ?)",
            (ws_id, "老区", "2026-01-01T00:00:00+00:00", env.alice, env.store_id))
        connection.commit()
        before = dict(connection.execute(
            "SELECT ws_id, name, visibility, created_at, owner, store_id FROM workspace "
            "WHERE ws_id = ?", (ws_id,)).fetchone())
    finally:
        connection.close()

    code, out, err = env.run("--list")
    assert code == 0, (out, err)

    connection = env.conn()
    try:
        columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(workspace)")}
        row = dict(connection.execute(
            "SELECT ws_id, name, visibility, created_at, owner, store_id, corpus_seq, "
            "last_entered_at FROM workspace WHERE ws_id = ?", (ws_id,)).fetchone())
    finally:
        connection.close()
    assert {"corpus_seq", "last_entered_at"} <= columns
    assert row["corpus_seq"] == head, row          # 老区取**当前 head**，不是 0
    assert row["last_entered_at"] is None          # 从来没进去过
    assert {key: row[key] for key in before} == before   # 原有数据一个字段都没变

    # 幂等：再开一次，值不动（列已在 ⇒ 迁移一句 SQL 都不写）
    code, out, err = env.run("--list")
    assert code == 0, (out, err)
    connection = env.conn()
    try:
        again = connection.execute(
            "SELECT corpus_seq FROM workspace WHERE ws_id = ?", (ws_id,)).fetchone()[0]
    finally:
        connection.close()
    assert again == head


# ---------------------------------------------------------------- M2b：读路径吃锚


def test_member_folding_truncates_by_the_cutoff_before_it_folds(env):
    """`as_of` 是**先按 `at_seq` 截、再折叠**（与 `_member_last_op(as_of=)` 同一条）。

    反过来的实现（折完全部再扔掉新的）在"某键在锚之后被**移出**"那一格会把它留下：
    `as_of=9` 时 1001 已经移出，锚在 6 时它还在——两者必须分得开。
    """
    ws_id = env.create("折叠测试")
    connection = env.conn()
    try:
        # 直插成员行（精确控制 at_seq；`set_member` 会把它钉在命令开头读到的 head）
        for kind, src_id, op, seq in (("answer", "1001", "add", 5),
                                      ("answer", "1002", "add", 7),
                                      ("answer", "1001", "remove", 9)):
            connection.execute(
                "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, ?, ?, ?, ?)",
                (ws_id, kind, src_id, op, seq))
        connection.commit()
        assert appdb.workspace_member_keys(connection, ws_id, as_of=4) == set()
        assert appdb.workspace_member_keys(connection, ws_id, as_of=6) == {("answer", "1001")}
        assert appdb.workspace_member_keys(connection, ws_id, as_of=8) == {
            ("answer", "1001"), ("answer", "1002")}
        assert appdb.workspace_member_keys(connection, ws_id, as_of=9) == {("answer", "1002")}
        # `as_of=None` = 折叠全部行（"已写入状态"，与 `--members` 的历史口径一致）
        assert appdb.workspace_member_keys(connection, ws_id) == {("answer", "1002")}
        assert appdb.workspace_size(connection, ws_id, as_of=8) == 2
        assert [item[:2] for item in appdb.workspace_members(connection, ws_id, as_of=6)] == [
            ("answer", "1001")]
    finally:
        connection.close()


def _audit_rows(env: Env, cmd: str) -> int:
    connection = env.conn()
    try:
        return int(connection.execute(
            "SELECT COUNT(*) FROM audit WHERE cmd = ?", (cmd,)).fetchone()[0])
    finally:
        connection.close()


def test_update_dry_run_reports_the_observation_time_and_the_updatable_count(env):
    """**N-03**：`--update --dry-run` 报「观测于 … · N 条可更新 → 更新到 …」，**不写**。

    `N` 是"区内有多少条成员在 `corpus_seq` 之后又被观测过"——按版本账逐键算。
    显示口径：只用观测时间，不出现 `#N`。
    """
    ws_id = env.create("报道更新")
    head = _put_answer(env.store, "正文 1001")
    connection = env.conn()
    try:
        appdb.set_member(connection, ws_id, "answer", "1001", "add",
                         at_seq=head, store_head=head, store_id=env.store_id)
        connection.commit()
    finally:
        connection.close()
    pinned = _pin(env, ws_id)
    assert pinned == head                       # 加成员把锚抬到它的 seq

    _put_answer(env.store, "正文 1001 改过")     # 同一实体再写一次 ⇒ 新版本
    audits = _audit_rows(env, "mm-workspace --update")

    code, out, err = env.run("--update", ws_id, "--dry-run")
    assert code == 0, (out, err)
    assert "观测于" in out and "1 条可更新" in out, out
    assert "--dry-run" in out and "没有改动" in out, out
    assert not re.search(r"#\d", out), out
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", out), out
    assert _pin(env, ws_id) == pinned            # **一个字节都没写**
    assert _audit_rows(env, "mm-workspace --update") == audits

    # 真更新：把锚推到 head，之后 dry-run 说"已经是最新"
    code, out, err = env.run("--update", ws_id)
    assert code == 0, (out, err)
    assert "其中 1 条在" in out and "之后又更新过" in out, out
    assert _pin(env, ws_id) == _head(env.store)

    code, out, err = env.run("--update", ws_id, "--dry-run")
    assert code == 0, (out, err)
    assert "已经是最新（" in out, out


def test_dry_run_without_update_is_a_usage_error(env):
    code, out, err = env.run("--list", "--dry-run")
    assert code == 3, (out, err)
    assert "--dry-run" in err and "--update" in err, err


def test_vector_workspace_reads_the_body_of_the_pinned_version(env):
    """D-02 的"内容不变、update 才变"：`mm-vector --workspace` 读到的是**锚那一版**的正文。

    正文改过之后：区的锚还停在旧版 ⇒ 打旧正文（并说明"名次与向量仍是当前版的"）；
    `--update` 之后 ⇒ 打新正文，且不再有取景说明。
    """
    ws_id = env.create("取景测试")
    head = _put_answer(env.store, "正文 1001")
    connection = env.conn()
    try:
        appdb.set_member(connection, ws_id, "answer", "1001", "add",
                         at_seq=head, store_head=head, store_id=env.store_id)
        connection.commit()
    finally:
        connection.close()
    _put_answer(env.store, "正文 1001 改过")

    def vector(*extra: str):
        return env.cli("mm-vector", "--store", str(env.store),
                       "--app-db", str(env.app_db),
                       "--vector", "1,0,0,0,0,0,0,0", "--workspace", ws_id, *extra)

    code, out, err = vector()
    assert code == 0, (out, err)
    assert "取景：按" in out, out
    assert "正文 1001" in out and "改过" not in out, out
    assert not re.search(r"#\d", out), out

    assert env.run("--update", ws_id)[0] == 0
    code, out, err = vector()
    assert code == 0, (out, err)
    assert "改过" in out, out
    assert "取景：" not in out, out


# ---------------------------------------------------------------- M2b2：关系侧取景


def _rel_rows(out: str) -> list[list[str]]:
    """`mm-relational` 的数据行（跳过表头与 `#` 说明行）。"""
    return [line.split() for line in out.splitlines()
            if line and not line.startswith("#") and not line.startswith("answer.")]


def _relational(env: Env, *extra: str):
    return env.cli("mm-relational", "--store", str(env.store),
                   "--app-db", str(env.app_db), "--kind", "answer",
                   "--select", "src_id,voteup_count", "--order=-voteup_count", *extra)


def test_relational_filters_sorts_and_limits_on_the_pinned_version(env):
    """**M2b2**：`mm-relational --workspace` 筛的、排的、截的，都是**锚那一版**的值。

    夹具：锚在 `head`（1001 赞 1、1002 赞 10）；之后 1001 被改成 777。
    ⇒ 区里排序应是 `1002(10) → 1001(1)`（当前版会是 `1001(777) → 1002(10)`：**顺序相反**），
    `--limit 1` 取到的也必须是 1002，`--where voteup_count>100` 在锚版上**一条都不该有**
    （否则"筛出 100 条、显示的值却不满足条件"）。
    """
    head = _put_answer(env.store, "正文 1001", voteup=1, src=1001)
    head = _put_answer(env.store, "正文 1002", voteup=10, src=1002)
    ws_id = env.create("取景区")
    connection = env.conn()
    try:
        for src in ("1001", "1002"):
            appdb.set_member(connection, ws_id, "answer", src, "add",
                             at_seq=head, store_head=head, store_id=env.store_id)
        connection.commit()
    finally:
        connection.close()
    _put_answer(env.store, "正文 1001 改过", voteup=777, src=1001)

    # 不带 `--workspace`：读当前版，排序与值都不变（这条输出本批一个字不动）
    code, out, err = _relational(env)
    assert code == 0, (out, err)
    assert _rel_rows(out) == [["1001", "777"], ["1002", "10"]], out
    assert "观测" not in out.splitlines()[-1], out

    # 带 `--workspace`：锚版的值 + 按锚版排序
    code, out, err = _relational(env, "--workspace", ws_id)
    assert code == 0, (out, err)
    assert _rel_rows(out) == [["1002", "10"], ["1001", "1"]], out
    assert "777" not in out, out
    assert re.search(r"观测 \d{4}-\d{2}-\d{2} \d{2}:\d{2}", out), out
    assert not re.search(r"#\d", out), out

    # `--limit` 截在**取景 + 排序之后**
    code, out, err = _relational(env, "--workspace", ws_id, "--limit", "1")
    assert code == 0, (out, err)
    assert _rel_rows(out) == [["1002", "10"]], out

    # `--where` 筛的是锚版的值：777 那一条**不在**锚版里，一条都不该命中
    code, out, err = _relational(env, "--workspace", ws_id, "--where", "voteup_count>100")
    assert code == 0, (out, err)
    assert _rel_rows(out) == [], out

    # 更新之后：同一个查询读到新版本，`--where` 也命中它
    assert env.run("--update", ws_id)[0] == 0
    code, out, err = _relational(env, "--workspace", ws_id, "--where", "voteup_count>100")
    assert code == 0, (out, err)
    assert _rel_rows(out) == [["1001", "777"]], out


def test_relational_without_workspace_ignores_the_pin(env):
    """没有 `--workspace` 就**没有区**可钉：锚不参与，输出与"全库"一模一样。"""
    _put_answer(env.store, "正文 1001", voteup=5, src=1001)
    env.create("跟这条查询无关的区")
    _put_answer(env.store, "正文 1001 改过", voteup=6, src=1001)
    code, out, err = _relational(env)
    assert code == 0, (out, err)
    assert _rel_rows(out) == [["1001", "6"]], out
    assert "观测" not in out.splitlines()[-1], out


# ---------------------------------------------------------------- M2c：四条命令的 --workspace


def _agg(env: Env, *extra: str):
    return env.cli("mm-agg", "--store", str(env.store), "--app-db", str(env.app_db),
                   "--kind", "answer", *extra)


def _events(env: Env, *extra: str):
    return env.cli("mm-events", "--store", str(env.store), "--app-db", str(env.app_db),
                   "--kind", "answer", "--limit", "5", *extra)


def _timeline(env: Env, *extra: str):
    return env.cli("mm-timeline", "--store", str(env.store), "--app-db", str(env.app_db),
                   "--kind", "answer", "--limit", "5", *extra)


def _graph(env: Env, *extra: str):
    return env.cli("mm-graph", "--store", str(env.store), "--app-db", str(env.app_db), *extra)


def _put_edge(path, left: int, right: int) -> None:
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(str(path), embedding=HashingEmbedding(dim=DIM))
    try:
        store.put_edge("follow", f"{left:032x}", f"{right:032x}")
    finally:
        store.close()


def _region(env: Env, name: str, members: list[tuple[str, str]], *, at: int) -> str:
    """建一个区并把 `members` 加进去（`at_seq` 显式给，夹具要能钉在指定那一版）。"""
    ws_id = env.create(name)
    connection = env.conn()
    try:
        for kind, src_id in members:
            appdb.set_member(connection, ws_id, kind, src_id, "add",
                             at_seq=at, store_head=at, store_id=env.store_id)
        connection.commit()
    finally:
        connection.close()
    return ws_id


def test_agg_counts_only_region_members_and_agrees_with_relational(env):
    """**交叉点③**：同一个区，`mm-relational` 数出 2 条，`mm-agg` 的分母也必须是 2。

    组里的度量同样按**锚那一版**算（1001 的赞数在锚上是 1，当前是 777）。
    """
    head = _put_answer(env.store, "正文 1001", voteup=1, src=1001)
    head = _put_answer(env.store, "正文 1002", voteup=10, src=1002)
    ws_id = _region(env, "聚合区", [("answer", "1001"), ("answer", "1002")], at=head)
    _put_answer(env.store, "正文 1001 改过", voteup=777, src=1001)

    code, out, err = _relational(env, "--workspace", ws_id)
    assert code == 0, (out, err)
    assert len(_rel_rows(out)) == 2, out

    code, out, err = _agg(env, "--measure", "count,max:voteup_count", "--workspace", ws_id)
    assert code == 0, (out, err)
    assert re.search(r"^全部\s+2\s", out, re.M), out        # 分母 = 区内 2 条
    assert "777" not in out, out                            # 锚版：1001 是 1，不是 777
    assert "取景：工作区" in out and "观测" in out, out
    assert not re.search(r"#\d", out), out


def test_events_and_timeline_only_see_region_members(env):
    """`mm-events` / `mm-timeline` 只在**区内**的内容上聚类 / 分桶（候选条数可判）。"""
    head = _put_answer(env.store, "正文 1001", src=1001)
    head = _put_answer(env.store, "正文 1002", src=1002)
    ws_id = _region(env, "时间区", [("answer", "1001")], at=head)

    code, out, err = _events(env)
    assert code == 0, (out, err)
    assert "候选：2 条" in out, out
    code, out, err = _events(env, "--workspace", ws_id)
    assert code == 0, (out, err)
    assert "候选：1 条" in out, out
    assert "取景：工作区" in out, out

    code, out, err = _timeline(env)
    assert code == 0, (out, err)
    assert "候选：2 条" in out, out
    code, out, err = _timeline(env, "--workspace", ws_id)
    assert code == 0, (out, err)
    assert "候选：1 条" in out, out
    assert "取景：工作区" in out, out


def test_graph_only_walks_edges_with_both_ends_in_the_region(env):
    """`mm-graph --workspace` 的语义是「**两端都在区里**」（`follow` 不进工作区）。"""
    _more_content(env.store, 2)
    _more_content(env.store, 3)
    _put_edge(env.store, 1, 2)
    _put_edge(env.store, 1, 3)
    head = _head(env.store)
    ws_id = _region(env, "图区", [("user", f"{1:032x}"), ("user", f"{2:032x}")], at=head)

    code, out, err = _graph(env, "--seed", "alice", "--hops", "1")
    assert code == 0, (out, err)
    assert "u2" in out and "u3" in out, out              # 全库：两条边都在
    code, out, err = _graph(env, "--seed", "alice", "--hops", "1", "--workspace", ws_id)
    assert code == 0, (out, err)
    assert "u2" in out and "u3" not in out, out          # 区内：只有两端都在区里的那条
    assert "两端都在区里" in out, out


def test_agg_from_an_artifact_filters_by_the_region(env):
    """**交叉点①**：`--from` 给行源，`--workspace` 在行源上**再筛一次**（制品身份齐全 ⇒ 便宜）。"""
    head = _put_answer(env.store, "正文 1001", src=1001)
    head = _put_answer(env.store, "正文 1002", src=1002)
    ws_id = _region(env, "制品区", [("answer", "1001")], at=head)
    code, out, err = env.cli("mm-relational", "--store", str(env.store),
                             "--app-db", str(env.app_db), "--kind", "answer",
                             "--select", "src_id,body_text", "--into", "all_answers", "--force")
    assert code == 0, (out, err)

    code, out, err = _agg(env, "--measure", "count", "--from", "all_answers")
    assert code == 0, (out, err)
    assert re.search(r"^全部\s+2\s", out, re.M), out      # 行源 = 2 行
    code, out, err = _agg(env, "--measure", "count", "--from", "all_answers",
                          "--workspace", ws_id)
    assert code == 0, (out, err)
    assert re.search(r"^全部\s+1\s", out, re.M), out      # 再按区筛 ⇒ 1 行
    assert "制品的行源再按区筛了一次" in out, out
