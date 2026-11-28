"""工作区（线 6 / T-e）：`workspace` / `current_workspace` + `mm-workspace` 的 7 个模式。

## 这一组判据钉的是什么

* **建区不改当前区**：`--create` 只写 `workspace` 一行；"顺手切过去"会让用户以为他只是
  建了个区，实际下一次 `mm-ws-add` 落在了别的区；
* **`--list` 的可见性过滤（P11a）**：自己的区 + `shared` 给自己的 + **合成的**主工作区行；
  别人的 `private` 区一个都不出现。漏过滤的后果是**别人的区名与规模**被看见，而其它用例全绿；
* **`--select main` 写 `ws_id = NULL`**：主工作区不入表，"切回去"就是写 NULL（不是空串、
  不是删行）；同样，一行 `current_workspace` 都没有时**落在主工作区而不是报错**；
* **权限**：`--rename` / `--share` / `--unshare` 仅 owner；`--delete` 是 owner **或 admin**
  （admin 能删、不能替别人改名）——spec §3 那一格；
* **删区收口**：只删 `member` / `workspace` / 相关 `current_workspace` 行，并把指向它的
  **未决申请**置 `rejected`（否则 `request_open` 的部分唯一键被一条悬空行占住）；
* **规模阈值从 `config` 读**：每人 20 区；把阈值改成 21 之后第 21 个区必须建得出来——
  写死 20 的实现过不了这一关（"吃环境变量"同理）；
* **`--workspace` 是覆盖不是切换**：`mm-query` / `mm-hybrid` 按它过滤，但
  `current_workspace` 表**一个字节都不动**（P12 的载体就是这一条）。

## 为什么成员行由用例直接写、不走 `mm-ws-add`

`--list` 的规模与 `--workspace` 的过滤都要读 `member`，而这一组用例测的是区本身的 CRUD 与
可见性——夹具直插成员行，能精确控制 `at_seq` / `op` 的形状（命令那条路会把 `at_seq` 钉在
写入时读到的 head 上）。成员语义（按 `(at_seq, m_id)` 取最后一条 `op`）与两条成员命令的
判据在 `tests/test_member.py`。
"""
from __future__ import annotations

import argparse
import re
import shutil

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

#: 32 位 hex 的 `user_id`（图那一侧的顶点身份）；`url_token` 是**人读的**那一个。
HOME = f"{1:032x}"
FOLLOWED = f"{2:032x}"
OTHER = f"{3:032x}"
HOME_TOKEN = "home-alice"

DIM = 8


# ---------------------------------------------------------------- 夹具


def _make_store(path):
    """一个**真的**小多模型库：一个登录者关注两个人，那两个人各写了回答。

    回答 1001 / 1002 属于 FOLLOWED、1003 属于 OTHER——于是"工作区只含 1001"这类过滤
    在输出上可判（漏过滤会多出 1002 / 1003），而不是"反正只有一条"。

    ⚠️ 建库走**生产那条路**（`loader.create_multimodel_store`）：裸
    `MultiModelStore(...).create()` 的默认模式里 `user` **没有 `url_token`**，而
    `mm-query` 的 `FOLLOWING` 要按它解析到 `user_id`——拿一个没有那一列的模式去测，
    测到的就不是真模式（`tests/test_querylang.py` 的 docstring 记着同一个坑）。
    """
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)

    for user_id, token in ((HOME, HOME_TOKEN), (FOLLOWED, "followed"),
                           (OTHER, "other")):
        store.put_row(EntityKey("user", user_id),
                      {"url_token": token, "name": token, "headline": "",
                       "follower_count": 0, "answer_count": 1})
    for src_id, author in ((1001, FOLLOWED), (1002, FOLLOWED), (1003, OTHER)):
        text = f"正文 {src_id}"
        store.put(EntityKey("answer", src_id),
                  row={"author_id": author, "question_id": 3001, "body_text": text,
                       "voteup_count": 500, "comment_count": 0, "created_at": src_id},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.put_edge("follow", HOME, FOLLOWED)
    store.put_edge("follow", HOME, OTHER)
    store.close()
    return path


class Env:
    """一个 `app.db`（alice=admin、bob=user、carol=user）+ 一个建好的多模型库。"""

    def __init__(self, app_db, alice, bob, carol, store, cli) -> None:
        self.app_db = app_db
        self.alice = alice
        self.bob = bob
        self.carol = carol
        self.store = store
        self.cli = cli

    def login(self, principal_id: int, store=None) -> None:
        """**真的**建一份凭据：`current_session` 要求"恰好一个有效 session"。

        `store` 给了就绑那个库（"换库"那一格要真的换 session 的 `store_id`，不是改参数）。
        """
        target = self.store if store is None else store
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, principal_id, store=target)

    def run(self, *argv: str, store=None):
        return self.cli("mm-workspace", "--store", str(self.store if store is None else store),
                        "--app-db", str(self.app_db), *argv)

    def query(self, *argv: str, store=None):
        return self.cli("mm-query", "--store", str(self.store if store is None else store),
                        "--app-db", str(self.app_db), *argv)

    def hybrid(self, *argv: str):
        return self.cli("mm-hybrid", "--store", str(self.store),
                        "--app-db", str(self.app_db),
                        "--follower", HOME, "--query", "地震", *argv)

    def conn(self):
        return appdb.connect(self.app_db)

    def create(self, name: str, store=None) -> str:
        """建一个区并返回 `ws_id`（建不出来就直接让用例红，不在夹具里吞错）。"""
        code, out, err = self.run("--create", name, store=store)
        assert code == 0, (out, err)
        found = re.search(r"ws_[0-9a-f]{8}", out)
        assert found is not None, out
        return found.group(0)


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
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    connection = appdb.connect(app_db)
    try:
        bob = appdb.create_principal(connection, "bob", "pw-bob")
        carol = appdb.create_principal(connection, "carol", "pw-carol")
        connection.commit()
    finally:
        connection.close()
    store = _make_store(tmp_path / "store")
    return Env(app_db=app_db, alice=alice, bob=bob, carol=carol, store=store, cli=cli)


def _src_ids(out: str) -> list[str]:
    """从 `mm-query` / `mm-hybrid` 的输出里取结果行的 `src_id`（`分数\\tsrc_id\\t正文`）。"""
    return [match.group(1) for line in out.splitlines()
            if (match := re.match(r"^[-0-9.]+\t(\S+)\t", line)) is not None]


def _row(conn, sql: str, params=()):
    return conn.execute(sql, params).fetchone()


def _watch_writes(conn, table: str) -> None:
    """给一张表装 INSERT/UPDATE/DELETE 触发器，命中就写一行 `_writes_log`。

    为什么用它而不是"看值变没变"：`--create` / `--workspace` 的错实现可能只在**已有行**
    时才写回，或者写回一个**相同的值**——值断言都看不见。触发器是**机制**：只要那条
    `INSERT` / `UPDATE` / `DELETE` 真的发出去过，这里就有一行（无论连接是谁开的）。
    用例第一次调用时装上并清空日志，之后每次 `_writes` 读到的就是"这期间动过几次"。
    """
    conn.execute("CREATE TABLE IF NOT EXISTS _writes_log("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, op TEXT)")
    for op in ("INSERT", "UPDATE", "DELETE"):
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS _watch_{table}_{op} AFTER {op} ON {table} "
            f"BEGIN INSERT INTO _writes_log(op) VALUES ('{op}'); END")
    conn.execute("DELETE FROM _writes_log")
    conn.commit()


def _writes(conn) -> list[str]:
    """自上次 `_watch_writes` / 清空以来，被监视的表上真的发生过的写（按发生顺序）。"""
    return [row[0] for row in conn.execute("SELECT op FROM _writes_log ORDER BY id")]


def _list_table(out: str) -> tuple[list[str], list[list[str]]]:
    """把 `--list` 的输出拆成 `(表头, 数据行)`；`#` 开头的是提示行，不算数据。

    **按表头取列**（`_cell` / `_named`），不按位置：`line.split()[4]` 那类写法依赖列序，
    而列序一变，`!= "*"` 这种**否定**断言会恒真（评审 R18）。

    拆列按 **2 个及以上空白**：`_table` 的列间固定两个空格、单元格自身的补位也是空格，
    所以 2+ 空白一定落在列边界上。单空格的**工作区名**（"带 空格 的区"）因此完整保留
    ——`str.split()` 会把它拆成两个 token、列静默错位。双空格以上的名字仍不支持
    （`--list` 用的是同一套排版，那种名字本身就会撑破表格）。
    """
    lines = [line for line in out.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    assert len(lines) >= 2, f"`--list` 至少要表头 + 一行（主工作区）：{out!r}"
    rows = [re.split(r"\s{2,}", line.strip()) for line in lines]
    return rows[0], rows[1:]


def _cell(header: list[str], row: list[str], column: str) -> str:
    return row[header.index(column)]


def _named(header: list[str], body: list[list[str]], ws_id: str,
           column: str = "ws_id") -> list[str]:
    index = header.index(column)
    return next(row for row in body if row[index] == ws_id)


def _member(conn, ws_id: str, kind: str, src_id: str, *, op: str = "add",
            at_seq: int = 1) -> None:
    conn.execute(
        "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, ?, ?, ?, ?)",
        (ws_id, kind, src_id, op, at_seq))
    conn.commit()


def _request(conn, principal_id: int, ws_id: str, *, store_id: str, state: str = "pending",
             kind: str = "answer", src_id: str = "999",
             decided_by: int | None = None, decided_at: str | None = None,
             note: str | None = None) -> None:
    conn.execute(
        "INSERT INTO request(requested_by, ws_id, kind, src_id, task_key, state, "
        "requested_at, decided_by, decided_at, note, store_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (principal_id, ws_id, kind, src_id, "user__answers_p1", state,
         "2026-11-01T00:00:00+08:00", decided_by, decided_at, note, store_id))
    conn.commit()


# ---------------------------------------------------------------- --create


def test_create_mints_ws_plus_eight_hex_and_does_not_switch_the_current_workspace(env):
    """`--create`：`ws_id = "ws_" + 8hex`、owner=当前 principal、`private`、**不切过去**。

    三处都断在**库里**（不是回显）：id 形状、`store_id` 落了盘、`current_workspace`
    **一行都没有**。红的样子：用名字/自增数当 id ⇒ 形状红；建完顺手 `--select` 过去
    ⇒ 最后那句红（而"已创建工作区"的输出照样说得通）。

    **第二格是评审 R10-3 补的**：**已经有** `current_workspace` 行时，`--create` 同样
    一个字节都不许写。只断"空表里没有行"的话，"只在已有行时才写回"的实现能活；这里用
    触发器盯 `current_workspace` 的 INSERT/UPDATE/DELETE（值相同也算写），并顺带断
    那一行的值没变——两句一起才既覆盖"有没有写"、又覆盖"写成了什么"。
    """
    env.login(env.bob)
    ws_id = env.create("我的区")

    assert re.fullmatch(r"ws_[0-9a-f]{8}", ws_id), ws_id
    conn = env.conn()
    try:
        row = _row(conn, "SELECT ws_id, name, visibility, owner, store_id FROM workspace")
        assert row is not None, "workspace 一行都没有——建区没落盘"
        assert row["ws_id"] == ws_id
        assert row["name"] == "我的区"
        assert row["visibility"] == "private"
        assert row["owner"] == env.bob
        assert row["store_id"] == appdb.store_id(env.store)
        assert _row(conn, "SELECT COUNT(*) FROM current_workspace")[0] == 0, (
            "建区顺手切过去了：`--create` 不许改当前工作区")
    finally:
        conn.close()

    # 第二格：已有 current_workspace 行（指向第一段那个区）时再建一个区。
    conn = env.conn()
    try:
        conn.execute("INSERT INTO current_workspace(principal, ws_id) VALUES (?, ?)",
                     (env.bob, ws_id))
        conn.commit()
        _watch_writes(conn, "current_workspace")
    finally:
        conn.close()

    env.create("第二个区")

    conn = env.conn()
    try:
        assert _writes(conn) == [], (
            "已有 current_workspace 行时 `--create` 写回了——它只许写 workspace 一行")
        row = _row(conn, "SELECT ws_id FROM current_workspace WHERE principal = ?",
                   (env.bob,))
        assert row is not None and row["ws_id"] == ws_id
    finally:
        conn.close()


def test_two_people_may_use_the_same_workspace_name(env):
    """`UNIQUE` 是 `(owner, name)`：**同一个名字换一个人**是允许的（寻址只认 ws_id）。"""
    env.login(env.bob)
    bob_ws = env.create("同名")
    env.login(env.carol)
    carol_ws = env.create("同名")

    assert bob_ws != carol_ws
    conn = env.conn()
    try:
        rows = conn.execute(
            "SELECT ws_id, owner FROM workspace ORDER BY owner").fetchall()
        assert [(row["ws_id"], row["owner"]) for row in rows] == [
            (bob_ws, env.bob), (carol_ws, env.carol)]
    finally:
        conn.close()


def test_the_main_sentinel_can_neither_be_created_nor_renamed_to(env):
    """`main` 是**主工作区的哨兵**，不能当工作区名：`--create main` / `--rename … main` ⇒ 3。

    为什么必须禁：`--select main` 永远指主工作区（它不入表），若允许一个区叫 `main`，
    用户 `--select main` 看到的是主工作区 ⇒ 他会以为自己选错了。两种东西抢同一个写法，
    只能禁掉一个。红的样子：`_workspace_name` 不判哨兵 ⇒ 两句都变成 0 且库里出现
    `name='main'` 的行。
    """
    env.login(env.bob)
    code, out, err = env.run("--create", "main")
    assert code == 3, (code, out, err)
    assert "哨兵" in err, err

    ws_id = env.create("正常区")
    code, out, err = env.run("--rename", ws_id, "main")
    assert code == 3, (code, out, err)
    assert "哨兵" in err, err

    conn = env.conn()
    try:
        assert _row(conn, "SELECT COUNT(*) FROM workspace WHERE name = 'main'")[0] == 0
        assert _row(conn, "SELECT name FROM workspace WHERE ws_id = ?", (ws_id,))[0] == "正常区"
    finally:
        conn.close()


def test_the_app_db_api_also_refuses_the_main_sentinel_name(env):
    """**没有别的路径**能造出叫 `main` 的区：`create_workspace` / `rename_workspace` 层也拦。

    CLI 那两句只是入口；真正的写名路径只有 `create_workspace`（INSERT）与
    `rename_workspace`（UPDATE name），两处都过 `_workspace_name`。这条用例走 API 层，
    证明绕过 CLI（或将来 T-f/T-g 直接调 API）同样建不出来、改名也不行。
    """
    conn = env.conn()
    try:
        with pytest.raises(appdb.UsageError, match="哨兵"):
            appdb.create_workspace(conn, env.bob, "main",
                                   store_id=appdb.store_id(env.store))
        ws_id = appdb.create_workspace(conn, env.bob, "正常",
                                       store_id=appdb.store_id(env.store))
        conn.commit()
        with pytest.raises(appdb.UsageError, match="哨兵"):
            appdb.rename_workspace(conn, ws_id, "main")
        conn.rollback()
        assert _row(conn, "SELECT COUNT(*) FROM workspace WHERE name = 'main'")[0] == 0
        assert _row(conn, "SELECT name FROM workspace WHERE ws_id = ?", (ws_id,))[0] == "正常"
    finally:
        conn.close()


# ---------------------------------------------------------------- --list


def test_list_shows_main_own_and_shared_but_never_another_private(env):
    """P11a：`--list` = 合成的主工作区行 + 自己的区 + `shared` 给自己的；**别人的 private 不出现**。

    三个区各管一件事：`bob-private` 证明"自己的"在；`carol-shared` 证明"共享给自己的"在
    （且 `--share` 真的把 `visibility` 写成了 `shared`）；`carol-private` 证明"别人的
    `private`"不在。红的样子：去掉 `visibility` 过滤 ⇒ `carol-private` 的 ws_id 出现在输出里。
    """
    env.login(env.carol)
    carol_private = env.create("carol-private")
    carol_shared = env.create("carol-shared")
    code, out, err = env.run("--share", carol_shared)
    assert code == 0, err
    conn = env.conn()
    try:
        assert _row(conn, "SELECT visibility FROM workspace WHERE ws_id = ?",
                    (carol_shared,))[0] == "shared"
    finally:
        conn.close()

    env.login(env.bob)
    bob_private = env.create("bob-private")
    code, out, err = env.run("--list")
    assert code == 0, err

    assert bob_private in out, out
    assert carol_shared in out, out
    assert carol_private not in out, (
        "别人的 private 区出现在了 --list 里（P11a）：\n" + out)
    assert "carol-private" not in out, out

    header, body = _list_table(out)
    main_row = _named(header, body, "main")
    assert _cell(header, main_row, "name") == "主工作区", main_row
    assert _cell(header, main_row, "当前") == "*", (
        "一行 current_workspace 都没有 ⇒ 当前区是主工作区")


def test_list_size_counts_the_member_set(env):
    """`--list` 的"规模"= 该区**成员集**里的 key 数（不是 `member` 的行数）。

    ⚠️ **这条只覆盖 `COUNT(*)` 那一档**：夹具是三个**不同**的 key（两个 `op='add'`、
    一个 `op='remove'`）——旧退化实现若按行数（不筛 `op`）会打 3，成员集是 2。但
    "只数 `op='add'` 的**行**"那种写法在**同一 head** 上给出同一个 2 ⇒ 这条对它**零区分力**；
    "跨 `at_seq` 的加了又移出"（真成员集空、按行算多 1）的正身判据在
    `tests/test_member.py::test_cross_head_add_then_remove_leaves_the_member_set_and_the_list_size_at_zero`
    （D-53 的欠账在那里兑现）。
    """
    env.login(env.bob)
    ws_id = env.create("有成员的区")
    conn = env.conn()
    try:
        _member(conn, ws_id, "answer", "1001")
        _member(conn, ws_id, "answer", "1002")
        _member(conn, ws_id, "answer", "1003", op="remove")
    finally:
        conn.close()

    code, out, err = env.run("--list")
    assert code == 0, err
    header, body = _list_table(out)
    assert _cell(header, _named(header, body, ws_id), "规模") == "2", (
        f"规模应当是**成员集**的大小（2，不是 member 的行数 3）：{out}")


# ---------------------------------------------------------------- --select


def test_select_main_writes_null_and_list_marks_the_current_workspace(env):
    """`--select main` ⇒ `current_workspace.ws_id IS NULL`；`--list` 用 `*` 标当前区。

    两段都要断：`--select <ws>` 之后那个区的行有 `*`、主工作区行驶没有；`--select main`
    之后反过来。红的样子：把 `main` 写成空串 `""` 或删掉那一行 ⇒ 第一段是 `NULL` 断言红，
    第二段是"主工作区那一行不在/没标 `*`"红。
    """
    env.login(env.bob)
    ws_id = env.create("要切过去的区")

    code, out, err = env.run("--select", ws_id)
    assert code == 0, err
    conn = env.conn()
    try:
        assert _row(conn, "SELECT ws_id FROM current_workspace WHERE principal = ?",
                    (env.bob,))[0] == ws_id
    finally:
        conn.close()

    code, out, err = env.run("--list")
    assert code == 0, err
    header, body = _list_table(out)
    assert _cell(header, _named(header, body, ws_id), "当前") == "*"
    assert _cell(header, _named(header, body, "main"), "当前") != "*"

    code, out, err = env.run("--select", "main")
    assert code == 0, err
    conn = env.conn()
    try:
        row = _row(conn, "SELECT ws_id FROM current_workspace WHERE principal = ?",
                   (env.bob,))
        assert row is not None, "`--select main` 把行删了——它应当写一行 ws_id = NULL"
        assert row[0] is None, f"`--select main` 写的是 {row[0]!r}，应当是 NULL"
    finally:
        conn.close()

    code, out, err = env.run("--list")
    assert code == 0, err
    header, body = _list_table(out)
    assert _cell(header, _named(header, body, "main"), "当前") == "*"


def test_a_missing_current_workspace_row_falls_back_to_main_without_error(env):
    """一行 `current_workspace` 都没有 ⇒ 主工作区，**不是** `UsageError`（spec §3.4 末条）。

    红的样子：把"没有行"当成"没有区"报 3 ⇒ 第一段红；把它当成"要用户先 `--select`"
    也会红（`--list` 必须能直接跑）。
    """
    env.login(env.bob)
    code, out, err = env.run("--list")
    assert code == 0, (code, err)
    header, body = _list_table(out)
    assert _cell(header, _named(header, body, "main"), "当前") == "*"


# ---------------------------------------------------------------- 权限


def test_rename_and_share_are_owner_only_and_admin_may_delete_but_not_rename(env):
    """`--rename` / `--share` / `--unshare` **仅 owner**；`--delete` **owner 或 admin**。

    逐格断言（不是"至少拦一条"）：漏掉哪一格，那一格就变成"用户能改别人的区/顺手删掉"。
    ⚠️ admin 的 `--rename` / `--share` 同样 3——spec §3 的"admin 只能删，不能替别人改内容"
    是**两条**（能删 ≠ 能改），只测一边会把另一边放过去。
    """
    env.login(env.bob)
    ws_id = env.create("bob 的区")

    env.login(env.carol)                      # 同级的 user，不是 owner
    for argv in (("--rename", ws_id, "carol 改的"), ("--delete", ws_id),
                 ("--share", ws_id), ("--unshare", ws_id)):
        code, out, err = env.run(*argv)
        assert code == 3, (argv, code, out, err)
        assert "owner" in err, (argv, err)

    conn = env.conn()
    try:
        row = _row(conn, "SELECT name, visibility FROM workspace WHERE ws_id = ?", (ws_id,))
        assert row is not None and row["name"] == "bob 的区" and row["visibility"] == "private"
    finally:
        conn.close()

    env.login(env.alice)                      # admin
    code, out, err = env.run("--rename", ws_id, "admin 改的")
    assert code == 3, (code, out, err)
    assert "owner" in err
    code, out, err = env.run("--share", ws_id)
    assert code == 3, (code, out, err)

    code, out, err = env.run("--delete", ws_id)     # admin 能删
    assert code == 0, (code, out, err)
    conn = env.conn()
    try:
        assert _row(conn, "SELECT 1 FROM workspace WHERE ws_id = ?", (ws_id,)) is None
    finally:
        conn.close()


def test_rename_refuses_a_duplicate_and_share_toggles_visibility_idempotently(env):
    """同一 owner 重名 ⇒ 3（先查再改，不交给 `UNIQUE` 崩）；`--share` / `--unshare` 切来切去。

    幂等那两段不是凑数：`--share` 第二次必须**成功且一个字节都不写**（连敲两次不是错误）。
    只断"值没变"的话，"每次都 UPDATE 一遍"的实现照绿（评审 R10-2）⇒ 这里用两种读数：
    ① 触发器盯 `workspace` 的 UPDATE——第二次 `--share` 的日志必须为空；
    ② API 层 `conn.total_changes`——第二次 `appdb.set_workspace_visibility(...)` 必须是 **0**。
    """
    env.login(env.bob)
    first = env.create("A")
    env.create("B")

    code, out, err = env.run("--rename", first, "B")
    assert code == 3, (code, out, err)
    assert "重名" in err, err

    code, out, err = env.run("--rename", first, "C")
    assert code == 0, (code, out, err)
    conn = env.conn()
    try:
        assert _row(conn, "SELECT name FROM workspace WHERE ws_id = ?", (first,))[0] == "C"
    finally:
        conn.close()

    assert env.run("--share", first)[0] == 0
    conn = env.conn()
    try:
        _watch_writes(conn, "workspace")            # 下面这次是**真**改：日志里会有 UPDATE
    finally:
        conn.close()
    assert env.run("--share", first)[0] == 0        # 幂等：已经是 shared
    conn = env.conn()
    try:
        assert _writes(conn) == [], (
            "`--share` 第二次仍然写了 workspace——幂等应当是**一句 SQL 都不发**")
        assert _row(conn, "SELECT visibility FROM workspace WHERE ws_id = ?",
                    (first,))[0] == "shared"
        before = conn.total_changes
        assert appdb.set_workspace_visibility(conn, first, "shared") == "shared"
        assert conn.total_changes == before, (
            "已经是 shared 时 set_workspace_visibility 仍然改了行（total_changes 增加）")
    finally:
        conn.close()

    assert env.run("--unshare", first)[0] == 0
    conn = env.conn()
    try:
        assert _row(conn, "SELECT visibility FROM workspace WHERE ws_id = ?",
                    (first,))[0] == "private"
    finally:
        conn.close()


def test_delete_cleans_members_current_pointers_and_rejects_open_requests(env):
    """删区只删三处 + 把指向它的**未决申请**置 `rejected`（并清审批人、写明是系统置的）。

    spec §3 字面只写 `pending`，而"未决"在 T-b 的 `_purge_principal` 里是
    `pending` + `approved`（`approved` 也是"可续跑"的中间态、同样占着 `request_open`）
    ⇒ 这里**两档都要断**，否则"实现拒绝了 approved、判据只测 pending"就是一条测不出的口径：

    * 区没了、成员行没了、**任何人**指向它的 `current_workspace` 行没了；
    * 指向它的 `pending` 变 rejected（`decided_by` / `decided_at` 清空、note 说明）；
    * 指向它的 `approved` 同样变 rejected（审批人清空、note 同样说明）；
    * **别处的 `pending` 与 `approved` 一行不动**（删区不是删别人的申请历史）。

    红的样子：不清 pending / approved ⇒ 中间两段红；顺手删掉别处的申请 ⇒ 最后一段红。
    """
    env.login(env.bob)
    ws_id = env.create("要删的区")
    other_ws = env.create("别动我")
    store_id = appdb.store_id(env.store)
    conn = env.conn()
    try:
        _member(conn, ws_id, "answer", "1001")
        _member(conn, ws_id, "answer", "1002")
        conn.execute("INSERT INTO current_workspace(principal, ws_id) VALUES (?, ?)",
                     (env.bob, ws_id))
        conn.execute("INSERT INTO current_workspace(principal, ws_id) VALUES (?, ?)",
                     (env.carol, ws_id))
        conn.commit()
        _request(conn, env.bob, ws_id, store_id=store_id, src_id="1001")
        _request(conn, env.carol, ws_id, store_id=store_id, src_id="1002")
        _request(conn, env.bob, other_ws, store_id=store_id, src_id="1003")
        # 指向被删区的 approved（有审批人、有审批时间）——必须一起收掉
        _request(conn, env.carol, ws_id, store_id=store_id, state="approved", src_id="1004",
                 decided_by=env.alice, decided_at="2026-11-01T01:00:00+08:00")
        # 别处的 approved——一行都不许动
        _request(conn, env.bob, other_ws, store_id=store_id, state="approved", src_id="1005",
                 decided_by=env.alice, decided_at="2026-11-01T01:00:00+08:00")
    finally:
        conn.close()

    code, out, err = env.run("--delete", ws_id)
    assert code == 0, (code, out, err)

    conn = env.conn()
    try:
        assert _row(conn, "SELECT 1 FROM workspace WHERE ws_id = ?", (ws_id,)) is None
        assert _row(conn, "SELECT COUNT(*) FROM member WHERE ws_id = ?", (ws_id,))[0] == 0
        assert _row(conn, "SELECT COUNT(*) FROM current_workspace WHERE ws_id = ?",
                    (ws_id,))[0] == 0
        states = {row["src_id"]: row["state"] for row in
                  conn.execute("SELECT src_id, state FROM request")}
        assert states == {"1001": "rejected", "1002": "rejected", "1003": "pending",
                          "1004": "rejected", "1005": "approved"}
        for src_id in ("1001", "1002", "1004"):
            closed = _row(conn, "SELECT decided_by, decided_at, note FROM request "
                                "WHERE src_id = ?", (src_id,))
            assert closed["decided_by"] is None and closed["decided_at"] is None, src_id
            assert closed["note"] == appdb.WORKSPACE_DELETED_NOTE, src_id
        untouched = _row(conn, "SELECT decided_by, decided_at, note FROM request "
                               "WHERE src_id = '1005'")
        assert int(untouched["decided_by"]) == env.alice
        assert untouched["decided_at"] == "2026-11-01T01:00:00+08:00"
        assert untouched["note"] is None
    finally:
        conn.close()


# ---------------------------------------------------------------- 规模


def test_the_21st_workspace_is_refused_and_the_threshold_comes_from_config(env):
    """"每人 ≤ N 区"：第 21 个 ⇒ 3；把 `config` 的阈值改成 21 ⇒ 第 21 个建得出来。

    第二段是这条判据的要害：只断"第 21 个被拒"对一个**写死 20** 的实现恒真。阈值必须
    从 `config` 读，所以改完 config 之后同一个动作必须成功（"吃环境变量"同理过不了）。
    另外断言被拒那次**没有写进第 21 行**（拒绝不等于"先写后拒"）。
    """
    env.login(env.bob)
    for index in range(20):
        code, out, err = env.run("--create", f"区{index}")
        assert code == 0, (index, out, err)

    code, out, err = env.run("--create", "第21个")
    assert code == 3, (code, out, err)
    assert "上限" in err, err
    conn = env.conn()
    try:
        assert _row(conn, "SELECT COUNT(*) FROM workspace")[0] == 20
    finally:
        conn.close()

    conn = env.conn()
    try:
        appdb.config_set(conn, appdb.CONFIG_WORKSPACE_MAX_PER_PRINCIPAL, 21)
    finally:
        conn.close()
    code, out, err = env.run("--create", "第21个")
    assert code == 0, (code, out, err)


# ---------------------------------------------------------------- 寻址只认 ws_id


def test_workspace_targets_are_ws_ids_and_names_do_not_address(env):
    """`--select` / `--delete` 只按 `ws_id` 查；把**名字**当目标 ⇒ 3，且说清该给 ws_id。

    名字允许跨 owner 重名，"按名字找"会有两种解析结果——所以命令里没有那条路。
    红的样子：实现成"查不到 ws_id 就按名字找" ⇒ 这两句都变成 0。
    """
    env.login(env.bob)
    env.create("按名字找不到")

    for argv in (("--select", "按名字找不到"), ("--delete", "按名字找不到")):
        code, out, err = env.run(*argv)
        assert code == 3, (argv, code, out, err)
        assert "ws_id" in err, (argv, err)


# ---------------------------------------------------------------- 登录门

def test_unlogged_mm_workspace_is_refused_with_the_next_step(env):
    """未登录 ⇒ **3**，文案指向 `mm-login`（前置状态：`app.db` 存在、已引导过账号）。"""
    code, out, err = env.run("--list")
    assert code == 3, (code, out)
    assert "登录" in err or "mm-login" in err, err


# ---------------------------------------------------------------- --workspace（P12 的载体）


def test_the_workspace_override_filters_the_query_but_never_writes_the_table(env):
    """`mm-query --workspace <ws>`：只返回该区成员；**`current_workspace` 表未被改**。

    两段各杀一种错实现：不过滤 ⇒ 1002 / 1003 也出现在结果里；"覆盖顺手写回表" ⇒
    表里多一行——而用户只是这次想换个区看看，并没有要求永久切过去。

    **第二段是评审 R10-1 补的**：第一段只在"**从未有过** `current_workspace` 行"的夹具上
    数 `COUNT(*) == 0`，而"只在已有行时才写回"的实现能活 ⇒ 现在先 `--select A`、再用
    `--workspace B`，表必须仍是 `[(bob, ws_a)]`，并且用触发器盯 `current_workspace`——
    写回一个**相同的值**也算写，值断言看不见它。
    """
    env.login(env.bob)
    ws_id = env.create("查询用的区")
    conn = env.conn()
    try:
        _member(conn, ws_id, "answer", "1001")
    finally:
        conn.close()

    code, out, err = env.query(
        "--workspace", ws_id,
        'FIND answer FOLLOWING "home-alice" SIMILAR "地震"')
    assert code == 0, (code, out, err)
    assert _src_ids(out) == ["1001"], out

    conn = env.conn()
    try:
        assert _row(conn, "SELECT COUNT(*) FROM current_workspace")[0] == 0, (
            "`--workspace` 是覆盖，不是切换：current_workspace 表一个字节都不许动")
    finally:
        conn.close()

    # 第二段：已经有当前区时，覆盖仍然只读。
    override_ws = env.create("覆盖区")
    conn = env.conn()
    try:
        _member(conn, override_ws, "answer", "1002")
        assert env.run("--select", ws_id)[0] == 0
        _watch_writes(conn, "current_workspace")
    finally:
        conn.close()

    code, out, err = env.query(
        "--workspace", override_ws,
        'FIND answer FOLLOWING "home-alice" SIMILAR "地震"')
    assert code == 0, (code, out, err)
    assert _src_ids(out) == ["1002"], out

    conn = env.conn()
    try:
        assert _writes(conn) == [], (
            "`--workspace` 覆盖写回了 current_workspace——它是覆盖，不是切换")
        row = _row(conn, "SELECT ws_id FROM current_workspace WHERE principal = ?",
                   (env.bob,))
        assert row is not None and row["ws_id"] == ws_id
    finally:
        conn.close()


def test_mm_hybrid_accepts_the_same_workspace_override(env):
    """`mm-hybrid` 与 `mm-query` 用**同一份**工作区解析（`_mm_workspace_view`）：同样过滤。"""
    env.login(env.bob)
    ws_id = env.create("hybrid 用的区")
    conn = env.conn()
    try:
        _member(conn, ws_id, "answer", "1002")
    finally:
        conn.close()

    code, out, err = env.hybrid("--workspace", ws_id)
    assert code == 0, (code, out, err)
    assert _src_ids(out) == ["1002"], out


def test_the_selected_workspace_scopes_the_query_without_an_override(env):
    """优先级第二档：没有 `--workspace` 时用 `current_workspace` 表里那一行。

    `--select` 之后不传 `--workspace`，查询就必须落在那一个区里——否则"当前工作区"
    这个指针在查询上没有可观察的效果，`--select` 就只剩 `--list` 的一个星号。
    """
    env.login(env.bob)
    ws_id = env.create("当前区")
    conn = env.conn()
    try:
        _member(conn, ws_id, "answer", "1003")
    finally:
        conn.close()
    assert env.run("--select", ws_id)[0] == 0

    code, out, err = env.query('FIND answer FOLLOWING "home-alice" SIMILAR "地震"')
    assert code == 0, (code, out, err)
    assert _src_ids(out) == ["1003"], out


def test_a_workspace_that_does_not_exist_is_refused_not_an_empty_result(env):
    """`--workspace <不存在的 ws_id>` ⇒ **3**（拒绝），不是"0 条结果"。

    拒绝与空集必须分得开（spec §11 原则 1）：空结果会被读成"这个区是空的"。
    """
    env.login(env.bob)
    code, out, err = env.query(
        "--workspace", "ws_deadbeef",
        'FIND answer FOLLOWING "home-alice" SIMILAR "地震"')
    assert code == 3, (code, out, err)
    assert "没有这个工作区" in err, err


def test_another_owners_private_workspace_is_refused_instead_of_returning_nothing(env):
    """别人的 `private` 区**读不到** ⇒ 3；共享出来的那个**能** `--select`。

    ⚠️ 这**不是** P11b：P11b 说的是查询语言 `IN workspace` 语法上的"拒绝 vs 空集"，
    那条依赖 spec-3 的语法、本轮仍 BLOCKED。这里钉的是**命令行的 `--workspace` 地址**。
    """
    env.login(env.bob)
    bob_private = env.create("bob 的私有区")

    env.login(env.carol)
    code, out, err = env.query(
        "--workspace", bob_private,
        'FIND answer FOLLOWING "home-alice" SIMILAR "地震"')
    assert code == 3, (code, out, err)
    assert "private" in err, err

    carol_shared = env.create("carol 共享区")
    assert env.run("--share", carol_shared)[0] == 0
    env.login(env.bob)
    code, out, err = env.run("--select", carol_shared)
    assert code == 0, (code, out, err)


# ---------------------------------------------------------------- help 得说自己的旋钮


def test_each_query_command_help_names_its_own_ranking_knob():
    """R6：`--workspace` 的 help 必须说**这条命令自己**的旋钮。

    `mm-query` **没有** `-k`（它的名次预算是语句里的 `TOP n`），`mm-hybrid` 没有 `TOP`。
    共用一份 help 时 `mm-query --help` 会印一句对 `mm-query` **不成立**的话——用户照着
    它敲 `-k` 会得到 `unrecognized arguments`。红的样子：把两份常量合并回一份 ⇒
    下面某一句红（`mm-query` 那份里出现 `` `-k` ``，或 `mm-hybrid` 那份里出现 `` `TOP n` ``）。
    """
    from sentidb import cli as cli_module

    def workspace_help(parser) -> str:
        for action in parser._actions:
            if "--workspace" in action.option_strings:
                return action.help or ""
        raise AssertionError("这个子命令没有 --workspace")

    subs: dict = {}
    for action in cli_module._build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            subs = dict(action.choices)
            break
    assert {"mm-query", "mm-hybrid"} <= set(subs), subs.keys()

    query_help = workspace_help(subs["mm-query"])
    hybrid_help = workspace_help(subs["mm-hybrid"])
    assert "`TOP n`" in query_help, query_help
    assert "`-k`" not in query_help, f"mm-query 没有 -k，help 里却写着它：{query_help}"
    assert "`-k`" in hybrid_help, hybrid_help
    assert "`TOP n`" not in hybrid_help, f"mm-hybrid 没有 TOP，help 里却写着它：{hybrid_help}"


# ---------------------------------------------------------------- --store 的前置状态（R12）


def test_mm_workspace_probes_the_store_before_touching_anything(env):
    """已登录 + `--store` 目录被移走 ⇒ `--list` / `--create` 都 **1**「store 不存在」，且不写行。

    与 `mm-query` / `mm-hybrid` / `mm-history` 同一个前置状态（D-52 ②）：`mm-workspace`
    也吃 `--store`（区的 `store_id`、session 绑定），不探的话：
    `--create` 会把区绑到一个**不存在的库**上、`--list` 在库目录没了之后照样退 0。
    红的样子：把 `_cmd_mm_workspace` 开头那句 `_require_store_dir(args.store)` 删掉 ⇒
    两条命令都退 0（`--create` 还会多写一行）。
    """
    env.login(env.bob)
    env.create("留下来的区")
    conn = env.conn()
    tables = ("workspace", "member", "current_workspace", "request", "principal")
    try:
        before = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in tables}
    finally:
        conn.close()
    shutil.rmtree(env.store)

    for argv in (("--list",), ("--create", "建不出来的区")):
        code, out, err = env.run(*argv)
        assert code == 1, (argv, code, out, err)
        assert "store 不存在" in err, (argv, err)

    conn = env.conn()
    try:
        after = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                 for table in tables}
        assert after == before, (
            "探 store 之前就写了行：`--create` 在被拒的那次不许落盘任何一处"
            f"（前 {before} / 后 {after}）")
    finally:
        conn.close()


# ---------------------------------------------------------------- 换库（R14）


def test_workspaces_are_scoped_to_the_current_store(env, tmp_path):
    """换库之后**旧库的区不可寻址**：`--list` 不列，`--select` / `--delete` / `--share` /
    `--workspace` 也拒绝（「属于另一个 store」）。

    为什么必须这样：`workspace.store_id` 存在的意义就是"这个区属于哪个库"；不认它的话，
    A 库的 `member` 行会拿去过滤 B 库的**序号空间**（`require_same_store` 的 docstring
    写的就是这件事）。t-e 选了**方案 1：只认当前 store_id**（不是"登记归 T-k"）。
    红的样子：把 `workspace_row` 的 `AND store_id = ?` 去掉 ⇒ `--list` 列出 A 的区、
    `--select` 也成功 ⇒ 全红。
    """
    env.login(env.bob)
    ws_a = env.create("A 库的区")
    conn = env.conn()
    try:
        _member(conn, ws_a, "answer", "1001")
    finally:
        conn.close()

    store_b = _make_store(tmp_path / "store-b")
    env.login(env.bob, store=store_b)

    code, out, err = env.run("--list", store=store_b)
    assert code == 0, (code, err)
    assert ws_a not in out, f"换库之后 `--list` 还列着 A 库的区：\n{out}"

    for argv in (("--select", ws_a), ("--delete", ws_a), ("--share", ws_a),
                 ("--rename", ws_a, "改不了")):
        code, out, err = env.run(*argv, store=store_b)
        assert code == 3, (argv, code, out, err)
        assert "另一个 store" in err, (argv, err)

    code, out, err = env.query("--workspace", ws_a,
                               'FIND answer FOLLOWING "home-alice" SIMILAR "地震"',
                               store=store_b)
    assert code == 3, (code, out, err)
    assert "另一个 store" in err, err


# ---------------------------------------------------------------- admin 全见（R15）


def test_admin_can_read_anyones_private_workspace(env):
    """admin 的"查 ✓"覆盖**别人 private 区**：`--workspace` 能查、`--select` 能切。

    这一格此前没有判据（`T_PERM` 测的是"不能改名 / 能删"）⇒ 改错不会红。
    红的样子：把 `require_workspace_readable` 里的 `admin or` 去掉 ⇒ 两句都变成 3。
    """
    env.login(env.carol)
    carol_ws = env.create("carol 的私有区")
    conn = env.conn()
    try:
        _member(conn, carol_ws, "answer", "1001")
    finally:
        conn.close()

    env.login(env.alice)                       # admin
    code, out, err = env.query(
        "--workspace", carol_ws,
        'FIND answer FOLLOWING "home-alice" SIMILAR "地震"')
    assert code == 0, (code, out, err)
    assert _src_ids(out) == ["1001"], out

    code, out, err = env.run("--select", carol_ws)
    assert code == 0, (code, out, err)


# ---------------------------------------------------------------- 当前指针不可读（R17）


def test_list_and_query_point_at_the_recovery_path_when_the_pointer_is_unreadable(env):
    """当前指针指向一个**现在读不到**的区：`--list` 提示进 **stderr**、查询文案给出口。

    场景：bob `--select` 了 carol 的共享区，carol 随后 `--unshare`。此后：
    * `--list` 仍退 **0**、**stdout 只有表**，提示走 **stderr**（`2>/dev/null` 或只读 stdout
      的脚本不能漏掉"你的取景坏了"这句；R22）；
    * `mm-query` / `mm-hybrid` 仍是 **3**（不能静默回全库），文案里补「要回主工作区请
      `--select main`」——**两条命令各断一次**（R23-1：共用一个函数，重构风险）。
    红的样子：提示回到 stdout / 没有提示 / 查询文案没出口 ⇒ 红。
    """
    env.login(env.carol)
    shared = env.create("carol 共享区")
    assert env.run("--share", shared)[0] == 0
    env.login(env.bob)
    assert env.run("--select", shared)[0] == 0
    env.login(env.carol)
    assert env.run("--unshare", shared)[0] == 0

    env.login(env.bob)
    code, out, err = env.run("--list")
    assert code == 0, (code, out, err)
    assert "ws_id" in out and "main" in out, f"stdout 仍要给出表格：{out}"
    assert "当前工作区指针" not in out, (
        f"取景告警不该混进 stdout（脚本会漏掉）：{out}")
    assert "当前工作区指针" in err and shared in err, err
    assert "--select main" in err, err
    header, body = _list_table(out)
    assert _cell(header, _named(header, body, "main"), "当前") != "*", (
        "指针指向的不是主工作区，`--list` 不许把主区标成当前")

    code, out, err = env.query('FIND answer FOLLOWING "home-alice" SIMILAR "地震"')
    assert code == 3, (code, out, err)
    assert "--select main" in err, err

    code, out, err = env.hybrid()
    assert code == 3, (code, out, err)
    assert "--select main" in err, err


# ---------------------------------------------------------------- main 不是区（R18）


def test_rename_delete_share_refuse_the_main_sentinel(env):
    """`main` 是主工作区（不入表）：改名 / 删除 / 共享它 ⇒ 3，文案说清它是什么。

    现在这三条报的是「没有这个工作区：main」，用户会以为打错了一个 ws_id——真相是
    主工作区没有可改名/删除/共享的内容。红的样子：去掉 `_reject_main_target` ⇒ 三句都变成
    「没有这个工作区」或更糟（`--delete main` 走到删区路径）。
    """
    env.login(env.bob)
    for argv in (("--delete", "main"), ("--rename", "main", "x"), ("--share", "main"),
                 ("--unshare", "main")):
        code, out, err = env.run(*argv)
        assert code == 3, (argv, code, out, err)
        assert "主工作区" in err, (argv, err)
        assert "没有可" in err, (argv, err)
        assert "没有这个工作区" not in err, (
            f"`main` 不是一条区记录，别把它报成「没有这个工作区」：{err}")


def test_the_main_sentinel_is_lowercase_only(env):
    """`MAIN` / `Main` 不是哨兵：`--select MAIN` ⇒ 3，并提示"只认小写 main"。"""
    env.login(env.bob)
    code, out, err = env.run("--select", "MAIN")
    assert code == 3, (code, out, err)
    assert "小写" in err, err


def test_workspace_id_width_does_not_depend_on_an_even_hex_constant(monkeypatch):
    """`WS_ID_HEX_CHARS` 改成奇数也**不少一位**（`(n+1)//2` + 截断，不是 `n//2`）。

    红的样子：改回 `secrets.token_hex(WS_ID_HEX_CHARS // 2)` ⇒ 7 字符常量产出 6 位。
    """
    monkeypatch.setattr(appdb, "WS_ID_HEX_CHARS", 7)
    assert re.fullmatch(r"ws_[0-9a-f]{7}", appdb.new_workspace_id())


# ---------------------------------------------------------------- 跨库重名（R20）


def test_a_name_used_in_another_store_is_refused_with_that_explanation(env, tmp_path):
    """换库后用旧库用过的名字 ⇒ 3，**文案点名"另一个 store"**（不是普通重名）。

    `UNIQUE (owner, name)` 是**全局**的（spec §5 的 DDL），而 `--list` 只列当前库的区
    ⇒ 只说"你已经有一个叫 X 的工作区了"会让用户以为那个区就在手边、反复换名字。
    红的样子：预检不查 `store_id` ⇒ 两条都出普通重名文案 ⇒ 红。
    """
    env.login(env.bob)
    name = "跨库重名"
    env.create(name)

    store_b = _make_store(tmp_path / "store-b")
    env.login(env.bob, store=store_b)
    code, out, err = env.run("--create", name, store=store_b)
    assert code == 3, (code, out, err)
    assert "另一个 store" in err, err
    assert "你已经有一个叫" not in err, (
        f"跨库那一格必须点名是另一个 store，不能退化成普通重名：{err}")

    ws_b = env.create("B 的区", store=store_b)
    code, out, err = env.run("--rename", ws_b, name, store=store_b)
    assert code == 3, (code, out, err)
    assert "另一个 store" in err, err
    assert "你已经有一个叫" not in err and "这个 owner 已经有一个叫" not in err, err


# ---------------------------------------------------------------- 真实 CLI 换库（R23-2）


def test_switching_stores_through_the_real_login_commands_scopes_the_workspaces(env, tmp_path):
    """走**真实** `mm-login` / `mm-logout` 换库（不是直接写 session）：旧区不可寻址。

    与 R14 的 API 版用例互补：那条验证的是过滤逻辑，这条验证的是"用户真的这么做"时的
    整条路（登录 → 建区 → 登出 → 换库登录 → 列表/寻址），顺带撞一次 `require_same_store`。
    """
    store_b = _make_store(tmp_path / "store-b")
    code, out, err = env.cli("mm-login", "bob", "--password", "pw-bob",
                             "--store", str(env.store), "--app-db", str(env.app_db))
    assert code == 0, (out, err)
    ws_a = env.create("A 库的区")

    code, out, err = env.cli("mm-logout", "--app-db", str(env.app_db))
    assert code == 0, (out, err)
    code, out, err = env.cli("mm-login", "bob", "--password", "pw-bob",
                             "--store", str(store_b), "--app-db", str(env.app_db))
    assert code == 0, (out, err)

    code, out, err = env.run("--list", store=store_b)
    assert code == 0, (code, err)
    assert ws_a not in out, out
    code, out, err = env.run("--select", ws_a, store=store_b)
    assert code == 3, (code, out, err)
    assert "另一个 store" in err, err


# ---------------------------------------------------------------- 含空格的名字（R23-4）


def test_a_workspace_name_with_a_single_space_still_parses_in_the_list(env):
    """名字里带**单个空格**时，`--list` 的列不会被 `split()` 拆错（测试辅助函数的口径）。

    红的样子：`_list_table` 用 `str.split()` ⇒ 名字被拆成两个 token ⇒ 按表头取到的
    `name` / `规模` 列静默错位。这条同时验证 `re.split(r"\\s{2,}")` 的口径。
    """
    env.login(env.bob)
    ws_id = env.create("带 空格 的区")
    code, out, err = env.run("--list")
    assert code == 0, err
    header, body = _list_table(out)
    row = _named(header, body, ws_id)
    assert _cell(header, row, "name") == "带 空格 的区", row
    assert _cell(header, row, "规模") == "0", row
