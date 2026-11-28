"""`app.db`（线 6 / T-b）：本计划负责的八张表（+ 索引 + 审计触发器）的唯一出处
+ 路径 + `config` 播种 + 口令 + 删账号 + 记账。

⚠️ **"DDL 只有一处"只在上面这八张表上成立**：spec §5 自己写着真值分布是 **6 + 5**
（`quota` / `audit` / `annotation` / 导入批次 / `dangling_exception` 归各自 spec），
本计划接管了 `quota` 与 `audit`（D-45）⇒ 现在 **8 + 3**，另三张仍归各自 spec、本轮不建。

**为什么这些用例几乎都直接读 `PRAGMA` / `sqlite_master`，而不是调函数看返回值**：
表形状是**契约**，不是实现细节——"`owner` 是 INTEGER 的外键"这件事，用一次成功的
`INSERT` 是**测不出来**的（SQLite 会按父键亲和性把整数转成 `'1'`，再把 `'1'` 转回整数，
两种列类型下同一条插入都成功）。所以列类型按 `PRAGMA table_info` 断，部分索引按
`PRAGMA index_list` 的 partial 位与 `sqlite_master.sql` 断。

**为什么有一条用例去扫 `src/`**：DDL 的唯一性是"同一契约不许有多份实现"的结构判据
（范围 = 上面那八张表 + `request_open` 索引 + 审计触发器）。它按**名字**来断，而不是数
`CREATE TABLE` 的条数——`relational/store.py` 建的是另一个库 `data/relational.db`
（还是按表名动态拼的），后者今天就在 `src/` 里，数条数会得到一条永远绿不了的判据。

**为什么 `commit.json` 四键回归放在这里**：plan-1 落的那四键（`head` / `next_seq` /
`committed_rows` / `source_commit_seq`）是 P1 / P4 那类"按 `seq` 说话"的判据的锚；
它们被误删时**没有任何一条既有用例会红**（读不到就是 `KeyError`，或者更糟：某个
`.get()` 兜底成 0 让判据恒绿）。这条用例在临时目录里真建一个小库再读盘。
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import inspect
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.multimodel import MultiModelStore
from sentidb.storage.segment_kind import Busy, UsageError

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "sentidb"
INT_TYPES = {"INT", "INTEGER"}          # SQLite 里 `INT` 与 `INTEGER` 是同一档亲和性

_CREATE = re.compile(
    r"CREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX|TRIGGER)\s+"
    r"(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------- 夹具


@pytest.fixture
def app_db(tmp_path) -> Path:
    """一个**建好表、播过种**的 `app.db`（每个用例一个临时目录：别撞"非空表"）。"""
    path = tmp_path / "app.db"
    conn = appdb.connect(path, create_parents=True)
    try:
        appdb.ensure_schema(conn)
    finally:
        conn.close()
    return path


@pytest.fixture
def conn(app_db):
    connection = appdb.connect(app_db)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def cli(capsys, monkeypatch):
    """`main(argv) -> (code, stdout, stderr)`；顺带把口令环境变量清干净。"""
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)

    def run(*argv: str) -> tuple[int, str, str]:
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


# ---------------------------------------------------------------- 小工具


def _created_names() -> dict[str, set[str]]:
    """`src/` 里每个显式表名 / 索引名出现在**哪个文件**（动态拼的名字不会命中）。"""
    hits: dict[str, set[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        for match in _CREATE.finditer(path.read_text("utf-8")):
            hits.setdefault(match.group(1).lower(), set()).add(path.name)
    return hits


def _columns(conn: sqlite3.Connection, table: str) -> list[dict]:
    return [
        {"name": row[1], "type": (row[2] or "").upper(), "notnull": row[3],
         "default": row[4], "pk": row[5]}
        for row in conn.execute(f"PRAGMA table_info({table})")
    ]


def _by_name(conn: sqlite3.Connection, table: str) -> dict[str, dict]:
    return {column["name"]: column for column in _columns(conn, table)}


def _foreign_keys(conn: sqlite3.Connection, table: str) -> list[tuple[str, str, str]]:
    return [(row[2], row[3], row[4]) for row in conn.execute(f"PRAGMA foreign_key_list({table})")]


def _subcommand(name: str) -> argparse.ArgumentParser:
    from sentidb import cli as cli_module

    parser = cli_module._build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices[name]
    raise AssertionError("parser 里没有子命令注册表")


def _principal(conn: sqlite3.Connection, name: str = "alice", *,
               password: str = "pw", role: str = "admin") -> int:
    principal_id = appdb.create_principal(conn, name, password, role=role)
    conn.commit()
    return principal_id


def _workspace(conn: sqlite3.Connection, owner: int, ws_id: str = "ws_00000001",
               name: str = "我的区", *, visibility: str = "private",
               store_id: str = "store1") -> None:
    conn.execute(
        "INSERT INTO workspace(ws_id, name, visibility, created_at, owner, store_id) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (ws_id, name, visibility, "2026-10-31T00:00:00+00:00", owner, store_id))
    conn.commit()


def _request(conn: sqlite3.Connection, requested_by: int, *,
             state: str = "pending", src_id: str = "answer:1",
             ws_id: str = "ws_00000001", store_id: str = "store1") -> None:
    conn.execute(
        "INSERT INTO request(requested_by, ws_id, kind, src_id, task_key, state, "
        "requested_at, store_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (requested_by, ws_id, "answer", src_id, "user__answers_p1", state,
         "2026-10-31T00:00:00+00:00", store_id))
    conn.commit()


def _audit(conn: sqlite3.Connection, who: str | None, principal_id: int | None) -> None:
    conn.execute(
        "INSERT INTO audit(at, who, cmd, principal_id) VALUES (?, ?, ?, ?)",
        ("2026-10-31T00:00:00+00:00", who, "mm-ws-add", principal_id))
    conn.commit()


def _quota_row(conn: sqlite3.Connection, subject: int, *, book: str = "cmd",
               day: str = "2026-10-31", cmds: int = 2, byte_count: int = 0) -> None:
    conn.execute(
        "INSERT INTO quota(subject, book, day, used_cmds, used_bytes) VALUES (?, ?, ?, ?, ?)",
        (subject, book, day, cmds, byte_count))
    conn.commit()


# ---------------------------------------------------------------- 这八张表的 DDL 只有一处


def test_the_eight_app_tables_are_only_created_in_appdb():
    """本计划负责的八张表（+ `request_open` 索引 + 审计触发器）在 `src/` 里**只**出现在
    `appdb.py`。

    ⚠️ 这条的**范围**只到那八张表：spec §5 的真值分布是 6 + 5，本计划接管 `quota` /
    `audit` 后是 8 + 3，`annotation` / 导入批次 / `dangling_exception` 仍归各自 spec
    （不在本用例的断言范围内，也不该被这条拦下）。
    在别处再写一段 `CREATE TABLE quota(...)` ⇒ 这里立刻红：`hits["quota"]` 会多一个文件。
    """
    hits = _created_names()
    for table in appdb.APP_TABLES:
        assert hits.get(table) == {"appdb.py"}, (
            f"{table} 的 DDL 出现在 {sorted(hits.get(table) or [])}；"
            "app.db 的表只许由 appdb.SCHEMA 建")
    assert hits.get("request_open") == {"appdb.py"}
    assert hits.get("audit_principal_deleted") == {"appdb.py"}


def test_schema_declares_each_table_once_the_index_and_the_audit_trigger():
    """`SCHEMA` 里八张表各一次、索引带 `WHERE state IN ('pending','approved')`、
    审计触发器在。

    这条与上一条方向相反：上一条防"别处又写一份"，这一条防"`SCHEMA` 自己少一张 /
    少一个索引 / 少那个触发器"——少一张表时 `ensure_schema` 不报错，只有用到它的
    那条命令才炸；少了触发器，删账号的"主体已删"标记就没人维护了。
    """
    assert len(re.findall(r"CREATE TABLE", appdb.SCHEMA)) == len(appdb.APP_TABLES)
    for table in appdb.APP_TABLES:
        pattern = rf"CREATE TABLE IF NOT EXISTS {table}\("
        assert len(re.findall(pattern, appdb.SCHEMA)) == 1, table
    assert "CREATE UNIQUE INDEX IF NOT EXISTS request_open" in appdb.SCHEMA
    assert "WHERE state IN ('pending','approved')" in appdb.SCHEMA
    # 触发器的**精确名**（子串断言在名字被改成 `audit_principal_deleted_v2` 时仍绿）
    assert re.findall(r"CREATE TRIGGER IF NOT EXISTS ([A-Za-z_][A-Za-z0-9_]*)",
                      appdb.SCHEMA) == ["audit_principal_deleted"]
    # 触发器必须是 **BEFORE** DELETE：AFTER 时外键的 ON DELETE SET NULL 已经把
    # principal_id 抹成 NULL，认不出这些行是谁的了
    assert re.search(r"BEFORE DELETE ON principal", appdb.SCHEMA)


def test_appdb_reads_only_the_session_ttl_from_the_environment():
    """阈值**只从 `config` 读**；环境变量**只有一个例外**：session TTL（spec §2 / §9）。

    ⚠️ **这条是 T-b 那条"appdb 里零 `os.environ`"的改写**（T-c）：T-b 写它时 session 层
    还不存在，而 T-c 把 session 放进 `appdb.py`（`session_path` 本来就是它的）⇒ 唯一一处
    合法读取出现了。断言从"零命中"改成**三条精确判据**（口径见下），**并修过一次逃逸**：

    ① **整棵树**（含模块级的 `Import` / `ImportFrom` / `Assign` / lambda）里
       `os.environ` 只出现**一次**，而且是 `Attribute`（`os.environ`）；
    ② 那一次在 `session_ttl_seconds` 里；**模块级别名一律算命中**——
       `from os import getenv as _g` 这种形态**自己就是一次命中**（复审实测：只遍历
       `FunctionDef` 时模块级 `ImportFrom` 逃逸，函数里再用 `_g(...)` 就整个看不见了）；
    ③ 那个函数里**没有** `SENTIDB_*` 字面量：键必须来自常量 `SESSION_TTL_ENV`，
       写死一个字符串就当场红。

    ⚠️ **上一次改写的"不是放宽"在模块级别名那一维上不成立**（这是复审实测出来的）：
    旧版只走函数体，`from os import getenv as _g` 在模块级 ⇒ 绿。现在扫整棵树，四种形态
    逐一验过：未变异绿、TTL 读取挪进 helper 红、别的函数里读红、模块级别名红。
    """
    tree = ast.parse((SRC / "appdb.py").read_text("utf-8"))
    allowed_function = "session_ttl_seconds"
    env_names = {"environ", "environb", "getenv"}

    hits: list[tuple[str, str, str]] = []           # (owner, 形态, 名字)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in env_names:
            hits.append((_owner_of(tree, node) or "<module>", "Attribute", node.attr))
        elif isinstance(node, ast.Name) and node.id in env_names:
            hits.append((_owner_of(tree, node) or "<module>", "Name", node.id))
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            for alias in node.names:
                if alias.name in env_names:
                    # 模块级别名**本身就是**一次命中：它让 `_g(...)` 在别处完全隐形
                    hits.append(("<module>", "ImportFrom", alias.asname or alias.name))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in {"os.environ", "os.getenv"}:
                    hits.append(("<module>", "Import", alias.name))

    attributes = [hit for hit in hits if hit[1] == "Attribute"]
    assert len(attributes) == 1, f"appdb.py 只允许一处 os.environ 读取：{hits}"
    assert hits == [(allowed_function, "Attribute", "environ")], (
        f"appdb.py 的环境变量读取只允许一处、在 {allowed_function} 里：{hits}")

    function = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name == allowed_function)
    literals = [node.value for node in ast.walk(function)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
                and node.value.startswith("SENTIDB_")]
    assert literals == [], f"TTL 的键必须用常量 SESSION_TTL_ENV，不能写字面量：{literals}"


def _owner_of(tree: ast.AST, target: ast.AST) -> str | None:
    """`target` 所属的**最近一层函数名**（模块级返回 `None`）。

    不遍历函数体而是反过来：对每个函数看 `target` 在不在它的子树里，取**最深**那一层。
    这样模块级的 `ImportFrom` / `Assign` / lambda 都不会被漏掉（上一版的逃逸就在这里）。
    """
    best: tuple[int, str] | None = None
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if any(inner is target for inner in ast.walk(node)):
            depth = len(list(ast.walk(node)))
            if best is None or depth < best[0]:
                best = (depth, node.name)
    return None if best is None else best[1]


def test_a_locked_app_db_is_reported_as_busy_without_a_traceback(app_db, cli, monkeypatch):
    """别的写者握着锁 ⇒ 退出码 **2**（可重试）、无 Traceback、消息含"忙"/"重试"。

    审查实测：`ensure_schema` 的 try 原来只包 `executescript`，`seed_config` 的
    `executemany` 抛裸 `OperationalError: database is locked` ⇒ `--init` 打完整栈。
    `--init` 是唯一免登录的写入口、不在 T-d 的库打开入口里 ⇒ 这条归一必须现在做。
    """
    holder = appdb.connect(app_db)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("UPDATE config SET value = value WHERE key = ?",
                   (appdb.CONFIG_QUOTA_CMD_PER_DAY,))

    real_connect = appdb.connect

    def quick_connect(path, **kwargs):
        conn = real_connect(path, **kwargs)
        conn.execute("PRAGMA busy_timeout = 50")       # 别让用例真等 5 秒
        return conn

    monkeypatch.setattr(appdb, "connect", quick_connect)
    try:
        code, out, err = cli("mm-account", "--init", "alice", "--password", "pw",
                             "--app-db", str(app_db))
    finally:
        holder.rollback()
        holder.close()

    assert code == 2, err
    assert "Traceback" not in err
    assert "忙" in err and "重试" in err


def test_a_non_sqlite_file_is_reported_as_a_value_error(tmp_path):
    """`--app-db` 指到一个非 SQLite 文件 ⇒ `ValueError`（退出码 1），**不是** traceback。

    `main()` 的兜底只收 `ValueError` / `RuntimeError` / `OSError`；`sqlite3.DatabaseError`
    不在其中，原样抛出去会打一整段栈——而"绝不吐 traceback"是这个 CLI 的契约。
    """
    path = tmp_path / "app.db"
    path.write_text("这不是数据库", encoding="utf-8")
    with pytest.raises(ValueError, match="不是 SQLite"):
        appdb.bootstrap_admin(path, "alice", "pw")
    assert path.read_text("utf-8") == "这不是数据库"


# ---------------------------------------------------------------- 连接


def test_every_connection_turns_foreign_keys_on(app_db):
    """外键开关是**每连接**的：默认关，不开就等于前面那些 `REFERENCES` 全是注释。"""
    conn = appdb.connect(app_db)
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()

    fresh = appdb.connect(app_db)
    try:
        assert fresh.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        fresh.close()


# ---------------------------------------------------------------- 表形状


def test_principal_shape(conn):
    columns = _by_name(conn, "principal")
    # N-10：`status` 加在最后（`active` / `disabled` / `readonly`）——它是**状态**，
    # 不是第四个角色：`role` 的 CHECK 没动，`admin` 停用之后仍然是 admin，只是进不来。
    assert list(columns) == ["id", "name", "role", "pwd_hash", "salt", "created_at",
                             "status"]
    assert columns["id"]["type"] == "INTEGER" and columns["id"]["pk"] == 1
    assert columns["name"]["notnull"] == 1 and columns["name"]["type"] == "TEXT"
    assert columns["role"]["notnull"] == 1
    assert columns["pwd_hash"]["notnull"] == 1 and columns["salt"]["notnull"] == 1
    assert columns["created_at"]["notnull"] == 1

    # 角色只有两档（`CHECK`）：写第三档要在插入时就拒
    conn.execute(
        "INSERT INTO principal(name, role, pwd_hash, salt, created_at) "
        "VALUES ('x', 'user', 'h', 's', 't')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO principal(name, role, pwd_hash, salt, created_at) "
            "VALUES ('y', 'root', 'h', 's', 't')")


def test_workspace_owner_is_an_integer_foreign_key(conn):
    """`owner` 是 **INTEGER** 且**真的**引用 `principal.id`。

    只断"插入成功"不够：把 `owner` 改成 `TEXT` 之后，插一个整数 id 照样成功
    （SQLite 按父键亲和性转换）——所以这里先按 `PRAGMA table_info` 断声明类型，
    再用一个悬空 id 断外键**真的**在生效。
    """
    alice = _principal(conn)
    columns = _by_name(conn, "workspace")
    # M2a：`workspace` 多了 `corpus_seq`（区级锚，D-02）与 `last_entered_at`（N-04）——
    # 前六列仍是 spec §5 的原样，新列只加在末尾。
    assert list(columns) == ["ws_id", "name", "visibility", "created_at", "owner",
                             "store_id", "corpus_seq", "last_entered_at"]
    assert columns["owner"]["type"] == "INTEGER"
    assert columns["owner"]["notnull"] == 1
    assert ("principal", "owner", "id") in _foreign_keys(conn, "workspace")
    assert columns["visibility"]["default"] == "'private'"

    _workspace(conn, alice)
    assert conn.execute("SELECT owner FROM workspace").fetchone()[0] == alice
    with pytest.raises(sqlite3.IntegrityError):
        _workspace(conn, 999, ws_id="ws_bad", name="悬空所有者")


def test_member_src_id_stays_text_and_never_becomes_a_principal_id(conn):
    """`member.src_id` 是**语料的 `src_id`（TEXT）**，不是 `principal.id`。

    `'answer:777'` 与 `'777'` 是两个方向：前者断"内容没被改写"，后者是**亲和性的
    试金石**——列若写成 INTEGER，`'777'` 会被静默存成整数 `777`，于是"按字符串
    查成员"永远查不到，而插入与读取都不会报错。
    """
    alice = _principal(conn)
    columns = _by_name(conn, "member")
    assert list(columns) == ["ws_id", "kind", "src_id", "op", "at_seq", "m_id"]
    assert columns["src_id"]["type"] == "TEXT"
    assert columns["src_id"]["notnull"] == 1

    for src_id in ("answer:777", "777"):
        conn.execute(
            "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, ?, ?, ?, ?)",
            ("ws_00000001", "answer", src_id, "add", 7))
    conn.commit()

    rows = conn.execute("SELECT src_id FROM member ORDER BY m_id").fetchall()
    assert [row[0] for row in rows] == ["answer:777", "777"]
    assert all(isinstance(row[0], str) for row in rows)
    assert rows[1][0] != alice                  # 字符串 '777' 不是 principal.id


def test_request_shape_and_the_open_index_is_partial(conn):
    """`request` 的列 + `request_open` **部分**唯一索引的语义。

    部分性的语义判据是**两半**：两条 `pending` 撞键 ⇒ 拒；第一条变 `done` 之后
    同键可以再 `pending`。只断索引存在的话，把 `WHERE` 去掉照样过（那就永远
    最多一条申请，"取消后重新申请"这条路被静默堵死）。
    """
    columns = _by_name(conn, "request")
    # N-08：`title` 加在最后（申请人写的说法，可选；`NULL` = 没提供）。
    assert list(columns) == [
        "id", "requested_by", "ws_id", "kind", "src_id", "task_key", "state",
        "requested_at", "decided_by", "decided_at", "seq", "note", "store_id", "title"]
    assert columns["requested_by"]["type"] == "INTEGER"
    assert ("principal", "requested_by", "id") in _foreign_keys(conn, "request")

    alice = _principal(conn)
    indexes = {row[1]: row for row in conn.execute("PRAGMA index_list(request)")}
    assert "request_open" in indexes
    assert indexes["request_open"][2] == 1                  # unique
    assert indexes["request_open"][4] == 1                  # partial
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'request_open'").fetchone()[0]
    assert "WHERE state IN ('pending','approved')" in sql

    _request(conn, alice)
    with pytest.raises(sqlite3.IntegrityError):              # 两条未结申请 ⇒ 撞
        _request(conn, alice)
    conn.execute("UPDATE request SET state = 'done'")
    conn.commit()
    _request(conn, alice)                                    # 结掉之后放行
    assert conn.execute("SELECT COUNT(*) FROM request").fetchone()[0] == 2

    # `requested_by` 的声明类型之外，外键**真的**在：悬空 id 必须被拦
    with pytest.raises(sqlite3.IntegrityError):
        _request(conn, 999, src_id="answer:404")


def test_a_deleted_approver_leaves_the_request_decided_by_dangling(conn):
    """**已知悬空引用**（登记在 DECISIONS D-48）：`request.decided_by` 无外键、无快照列。

    审批人账号被删之后这一列仍指向那个不存在的 id；要"谁批的"看 `audit.who` 快照。
    这条钉住的是**已知行为**（不是"期望的行为"）：将来若给它加外键或快照列，
    这里会红，提醒同时去改 D-48。
    """
    admin = _principal(conn, "admin")
    bob = _principal(conn, "bob")
    conn.execute(
        "INSERT INTO request(requested_by, ws_id, kind, src_id, task_key, state, "
        "requested_at, decided_by, decided_at, seq, store_id) "
        "VALUES (?, 'ws_b', 'answer', 'answer:1', 'u__answers_p1', 'done', "
        "'2026-10-31T00:00:00+00:00', ?, '2026-10-31T00:00:00+00:00', 7, 's1')",
        (bob, admin))
    conn.commit()

    conn.execute("DELETE FROM principal WHERE id = ?", (admin,))
    conn.commit()
    assert conn.execute("SELECT decided_by FROM request").fetchone()[0] == admin
    assert ("principal", "decided_by", "id") not in _foreign_keys(conn, "request")


def test_current_workspace_shape_and_its_foreign_key(conn):
    columns = _by_name(conn, "current_workspace")
    assert list(columns) == ["principal", "ws_id"]
    assert columns["principal"]["type"] == "INTEGER" and columns["principal"]["pk"] == 1
    assert columns["ws_id"]["type"] == "TEXT" and columns["ws_id"]["notnull"] == 0
    assert ("principal", "principal", "id") in _foreign_keys(conn, "current_workspace")

    alice = _principal(conn)
    conn.execute("INSERT INTO current_workspace(principal, ws_id) VALUES (?, NULL)", (alice,))
    conn.commit()
    assert conn.execute("SELECT ws_id FROM current_workspace").fetchone()[0] is None
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO current_workspace(principal, ws_id) VALUES (999, NULL)")


def test_principal_ids_are_never_reused(conn):
    """`principal.id` 是 `AUTOINCREMENT`：删掉账号之后新账号**不拿回旧 id**。

    （DECISIONS D-48）`quota` 历史账按 `subject = principal.id` 保留、`audit` 的悬空
    引用也按 id 说话 ⇒ id 一旦复用，新账号会**继承旧账号的用量**、悬空引用会
    **指向另一个人**。spec §5 只写了 `id INTEGER PRIMARY KEY`（SQLite 会复用行号），
    这里的 `AUTOINCREMENT` 是有意收紧。
    """
    first = _principal(conn, "alice")
    second = _principal(conn, "bob")
    assert (first, second) == (1, 2)

    conn.execute("DELETE FROM principal WHERE id = ?", (second,))
    conn.commit()
    third = _principal(conn, "carol")
    assert third == 3, f"principal.id 复用了旧 id：{third}"


def test_the_unique_and_check_constraints_later_tasks_depend_on(conn):
    """约束的**语义**（不是"列在不在"）：这些唯一键与检查是 T-e / T-f 的前提。

    * `workspace` 的 `UNIQUE (owner, name)`：同一个人不能有两个同名区（`--create`
      撞名要报错，而不是静默建出两个），但**换一个人可以同名**；
    * `member` 的唯一键是 `(ws_id, kind, src_id, at_seq)` —— **不含 `op`**：T-f 的
      "同一 head 窗口内 移出→移回"要靠它表达成两行。含 `op` 的话第二行不撞键、
      反过来去掉 `at_seq` 就会把不同 head 的成员吞掉；
    * `request.state` / `member.op` / `workspace.visibility` 各只有几档。
    """
    alice = _principal(conn)
    _workspace(conn, alice, ws_id="ws_a", name="同名")
    with pytest.raises(sqlite3.IntegrityError):         # 同一个人两个同名区 ⇒ 拒
        _workspace(conn, alice, ws_id="ws_b", name="同名")

    bob = _principal(conn, "bob")
    _workspace(conn, bob, ws_id="ws_b", name="同名")     # 换一个人 ⇒ 同名是允许的
    with pytest.raises(sqlite3.IntegrityError):
        _workspace(conn, alice, ws_id="ws_c", name="第三档", visibility="public")

    insert = ("INSERT INTO member(ws_id, kind, src_id, op, at_seq) "
              "VALUES ('ws_a', 'answer', 'answer:1', ?, ?)")
    conn.execute(insert, ("add", 7))
    with pytest.raises(sqlite3.IntegrityError):          # 同一 head 内 op 不同也必须撞键
        conn.execute(insert, ("remove", 7))
    conn.execute(insert, ("add", 8))                     # at_seq 在键里 ⇒ 新 head 可以再加
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("add", 7))
    with pytest.raises(sqlite3.IntegrityError):          # op 只有 add / remove
        conn.execute(insert, ("move", 9))

    with pytest.raises(sqlite3.IntegrityError):          # state 只有那六档
        _request(conn, alice, state="weird")

    with pytest.raises(sqlite3.IntegrityError):          # name 全局唯一
        conn.execute(
            "INSERT INTO principal(name, role, pwd_hash, salt, created_at) "
            "VALUES ('alice', 'user', 'h', 's', 't')")

    conn.execute("INSERT INTO audit(at, who, cmd) VALUES ('t', 'alice', 'mm-query')")
    with pytest.raises(sqlite3.IntegrityError):          # "主体已删"只有 0 / 1
        conn.execute("UPDATE audit SET principal_deleted = 2")


def test_member_ids_never_go_back_after_the_table_is_cleared(conn):
    """`member.m_id` 是 `AUTOINCREMENT`：整表清空之后新行的 id **不回退**。

    这条是"当前用例不可判"补上的判据（复审实测：没有 AUTOINCREMENT 时清空后
    新行拿到 `m_id=1`，而 plan 明写 `m_id INTEGER PRIMARY KEY AUTOINCREMENT`）。
    `m_id` 只用于"同一 head 内多个 key 的稳定输出序"——复用 id 会让排序在不同时刻
    给出不同顺序，而那种错只在输出比对时才现形。
    """
    insert = ("INSERT INTO member(ws_id, kind, src_id, op, at_seq) "
              "VALUES ('ws', 'answer', 'answer:1', 'add', ?)")
    conn.execute(insert, (7,))
    conn.execute(insert, (8,))
    conn.commit()
    first = [row[0] for row in conn.execute("SELECT m_id FROM member ORDER BY m_id")]
    assert first == [1, 2]

    conn.execute("DELETE FROM member")
    conn.commit()
    conn.execute(insert, (9,))
    conn.commit()
    new_id = conn.execute("SELECT m_id FROM member").fetchone()[0]
    assert new_id > max(first), f"AUTOINCREMENT 没了：清空后新 id 退回到 {new_id}"


def test_config_shape(conn):
    columns = _by_name(conn, "config")
    assert list(columns) == ["key", "value"]
    assert columns["key"]["type"] == "TEXT" and columns["key"]["pk"] == 1
    assert columns["value"]["type"] == "TEXT" and columns["value"]["notnull"] == 1


def test_quota_has_the_book_column_and_no_foreign_key_to_principal(conn):
    """`quota` 两本账靠 `book` 分开；`subject` 是 INTEGER 但**不挂外键**。

    不挂外键是"删账号保历史账"的机制一半：挂了 `NO ACTION` 就删不掉账号、
    挂了 `SET NULL` 就把历史账的 subject 抹掉（见 `_purge_principal` 的用例）。
    """
    columns = _by_name(conn, "quota")
    assert list(columns) == ["subject", "book", "day", "used_cmds", "used_bytes"]
    assert columns["subject"]["type"] in INT_TYPES
    assert columns["book"]["type"] == "TEXT"
    assert columns["day"]["type"] == "TEXT"
    assert columns["used_cmds"]["type"] in INT_TYPES
    assert columns["used_bytes"]["type"] in INT_TYPES
    # 两本账的空账是 0（T-i 只写一本时另一本不能是 NULL——那会让"求和比对"变静默）
    for name in ("used_cmds", "used_bytes"):
        assert columns[name]["notnull"] == 1 and columns[name]["default"] == "0"
    assert [columns[name]["notnull"] for name in ("subject", "book", "day")] == [1, 1, 1]
    assert [columns[name]["pk"] for name in ("subject", "book", "day")] == [1, 2, 3]
    assert _foreign_keys(conn, "quota") == []


def test_audit_has_the_nine_spec_columns_plus_principal_id_and_the_deleted_flag(conn):
    """spec-3 §7.2 的 9 列 + `principal_id` + "主体已删"标记。

    `principal_id` 是**可信的那一半**（`who` 只是快照）；标记是"这条审计的主体现在
    没了"的唯一落点——删账号后 `who` 还在、`principal_id` 置 NULL，若没有标记，
    读的人分不清"快照名"与"当前账号同名"。
    """
    columns = _by_name(conn, "audit")
    names = list(columns)
    assert names[:9] == ["id", "at", "who", "cmd", "target_kind", "target_src_id",
                         "seq", "affected_rows", "note"]
    # T-21：`outcome`（`ok` / `failed` / `rejected`）加在最后——它是"这次动作成没成"，
    # 与 `seq`（有没有造出语料）是两条独立读数。
    assert names[9:] == ["principal_id", "principal_deleted", "outcome"]
    assert columns["id"]["type"] == "INTEGER" and columns["id"]["pk"] == 1
    assert columns["at"]["notnull"] == 1 and columns["cmd"]["notnull"] == 1
    assert columns["who"]["notnull"] == 0                   # spec: `who TEXT`（可空）
    assert columns["principal_id"]["type"] == "INTEGER"
    assert columns["principal_deleted"]["type"] in INT_TYPES
    assert columns["principal_deleted"]["notnull"] == 1
    assert columns["principal_deleted"]["default"] == "0"

    foreign_key = [row for row in conn.execute("PRAGMA foreign_key_list(audit)")
                   if row[3] == "principal_id"][0]
    assert (foreign_key[2], foreign_key[4]) == ("principal", "id")
    assert foreign_key[6].upper() == "SET NULL"

    conn.execute("INSERT INTO audit(at, who, cmd) VALUES ('t', 'alice', 'mm-query')")
    conn.commit()
    assert conn.execute("SELECT principal_deleted FROM audit").fetchone()[0] == 0

    # 声明类型 + 悬空 id 两条一起断：只断类型的话，"REFERENCES 被删掉"这种改动照样过
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO audit(at, who, cmd, principal_id) "
            "VALUES ('t', 'x', 'mm-query', 999)")


def test_user_version_is_not_used_for_migrations(conn):
    """**没有迁移**：`app.db` 今天不存在，DDL 直接定死（不许写 `ALTER` / 版本迁移）。

    这一条钉两件事：`SCHEMA` 里没有 `ALTER TABLE`；`PRAGMA user_version` 也没有被
    拿来当迁移版本号（一旦有人开始写版本号，就会有人开始写"v1→v2"的补丁，
    而这条路本轮明确不做）。
    """
    assert "ALTER TABLE" not in appdb.SCHEMA.upper()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0


# ---------------------------------------------------------------- 路径


def test_the_default_app_db_is_relative_to_the_repo_root_not_the_cwd(monkeypatch, tmp_path):
    """缺省路径 = `<仓库根>/data/app.db`；**换一个当前目录，还是同一个库**。

    用一个临时目录当"仓库根"（`root=` 注入）是必须的：真去建缺省那个库会让第二次
    运行撞上"表非空"——那是测试互相污染，不是被测对象的行为。
    """
    root = appdb.repo_root()
    assert (root / "pyproject.toml").is_file()
    expected = root / "data" / "app.db"
    assert appdb.default_app_db() == expected
    assert appdb.resolve_app_db(None) == expected

    monkeypatch.chdir(tmp_path)                     # cwd 换了，库不换
    assert appdb.default_app_db() == expected
    assert appdb.resolve_app_db(None) == expected

    assert appdb.default_app_db(root=tmp_path) == tmp_path / "data" / "app.db"


def test_repo_root_reports_a_missing_anchor(tmp_path):
    anchor = tmp_path / "no-repo-root" / "deeper"
    anchor.mkdir(parents=True)
    if any((candidate / "pyproject.toml").is_file()
           for candidate in (anchor, *anchor.parents)):
        pytest.skip("临时目录的祖先里有 pyproject.toml，这条分支在这里测不了")
    with pytest.raises(RuntimeError, match="pyproject.toml"):
        appdb.repo_root(anchor)


def test_app_db_override_wins_and_an_empty_path_is_a_usage_error(tmp_path):
    assert appdb.resolve_app_db(str(tmp_path / "x.db")) == tmp_path / "x.db"
    assert appdb.resolve_app_db(tmp_path / "x.db", root=tmp_path) == tmp_path / "x.db"
    with pytest.raises(UsageError, match="不能是空串"):
        appdb.resolve_app_db("")


# ---------------------------------------------------------------- config 播种


def test_config_seeds_the_five_defaults(conn):
    """**五个**默认值：配额两条（日 500 / 月 10,000）+ 规模两条 + 字节 1 GiB。

    逐条读出来而不是"表里有五行"：键写错/值写错都只在 T-e / T-i 用到它时才暴露，
    而那时报的是"配额不足"这种离真实原因很远的症状。
    """
    assert appdb.config_int(conn, appdb.CONFIG_QUOTA_CMD_PER_DAY) == 500
    assert appdb.config_int(conn, appdb.CONFIG_QUOTA_CMD_PER_MONTH) == 10_000
    assert appdb.config_int(conn, appdb.CONFIG_QUOTA_BYTES_PER_DAY) == 1024 ** 3
    assert appdb.config_int(conn, appdb.CONFIG_WORKSPACE_MAX_KEYS) == 1_000
    assert appdb.config_int(conn, appdb.CONFIG_WORKSPACE_MAX_PER_PRINCIPAL) == 20
    assert {row[0] for row in conn.execute("SELECT key FROM config")} == set(
        appdb.CONFIG_DEFAULTS)


def test_a_retuned_threshold_survives_reopening(app_db):
    """调过的阈值不许被下一次开库的播种覆盖回去（`INSERT OR IGNORE`）。

    覆盖的后果：运维把日额度调成 3，下一条命令开库又变回 500——用户看到的是
    "配额明明超了却还能继续"，而没有任何东西报错。
    """
    first = appdb.connect(app_db)
    try:
        appdb.config_set(first, appdb.CONFIG_QUOTA_CMD_PER_DAY, 3)
    finally:
        first.close()

    second = appdb.connect(app_db)
    try:
        appdb.ensure_schema(second)                 # 每次开库都 ensure 一遍
        assert appdb.config_int(second, appdb.CONFIG_QUOTA_CMD_PER_DAY) == 3
    finally:
        second.close()


def test_config_int_refuses_an_unseeded_key(conn):
    """读不到的阈值不许兜底成某个数：那会让"配额没生效"变成静默。"""
    with pytest.raises(KeyError, match="没有这个键"):
        appdb.config_int(conn, "quota.no_such_key")


def test_config_int_refuses_values_sqlite_cannot_hold(conn):
    """阈值必须落在 `0 .. 2**63-1`：负数会让"剩余额度"比额度还大，超大值存不进 INTEGER。

    审查实测：原来 `-1` 与 `10**100` 都是 `int()` 一转就收。字节账不拒绝、次数账靠
    减法算剩余 ⇒ 一个负数阈值会让 P10 恒不触发。
    """
    for bad in ("-1", str(10 ** 100), "abc"):
        appdb.config_set(conn, appdb.CONFIG_QUOTA_CMD_PER_DAY, bad)
        with pytest.raises(ValueError):
            appdb.config_int(conn, appdb.CONFIG_QUOTA_CMD_PER_DAY)


def test_ensure_schema_is_idempotent_on_the_same_connection(conn):
    """同一条连接上再跑两遍 `ensure_schema`：不炸、不重复、不改已调过的值。

    它每次开库都会跑（`executescript(SCHEMA)` + 播种），"第二次就把 config 覆盖回去"
    或"第二张表建不出来"都必须在这里红。
    """
    appdb.config_set(conn, appdb.CONFIG_QUOTA_CMD_PER_DAY, 7)
    before = dict(conn.execute("SELECT key, value FROM config").fetchall())
    appdb.ensure_schema(conn)
    appdb.ensure_schema(conn)
    assert dict(conn.execute("SELECT key, value FROM config").fetchall()) == before
    assert appdb.principal_count(conn) == 0


# ---------------------------------------------------------------- 口令


def test_the_password_digest_is_sha256_of_salt_then_password():
    digest, salt = appdb.hash_password("pw-secret", salt="fixed-salt")
    assert salt == "fixed-salt"
    assert digest == hashlib.sha256(("fixed-salt" + "pw-secret").encode("utf-8")).hexdigest()
    assert digest != hashlib.sha256(b"pw-secret").hexdigest()        # 不加盐就是这里红
    assert appdb.verify_password(digest, salt, "pw-secret") is True
    assert appdb.verify_password(digest, salt, "pw-wrong") is False
    assert appdb.verify_password(digest, salt, "") is False          # 空口令不是"对上了"
    with pytest.raises(UsageError, match="没有默认口令"):
        appdb.hash_password("")


def test_two_accounts_with_the_same_password_get_different_salts_and_digests(conn):
    alice = appdb.create_principal(conn, "alice", "same-pw")
    bob = appdb.create_principal(conn, "bob", "same-pw")
    conn.commit()
    assert alice != bob
    rows = {row["name"]: row for row in
            conn.execute("SELECT name, pwd_hash, salt FROM principal")}
    assert rows["alice"]["salt"] != rows["bob"]["salt"]              # 盐是随机的
    assert rows["alice"]["pwd_hash"] != rows["bob"]["pwd_hash"]
    for row in rows.values():
        assert row["pwd_hash"] != "same-pw"                          # 不存明文


def test_create_principal_validates_before_writing(conn):
    with pytest.raises(UsageError, match="账号名不能为空"):
        appdb.create_principal(conn, "   ", "pw")
    with pytest.raises(ValueError, match="没有这种角色"):
        appdb.create_principal(conn, "alice", "pw", role="root")
    with pytest.raises(UsageError, match="没有默认口令"):
        appdb.create_principal(conn, "alice", "")

    appdb.create_principal(conn, "alice", "pw")
    appdb.create_principal(conn, "carol", "pw", role="user")
    conn.commit()
    # role 的缺省是 **user**：缺省值是最容易忘的那条路，最高权限必须显式要
    assert conn.execute(
        "SELECT role FROM principal WHERE name = 'alice'").fetchone()[0] == "user"
    assert conn.execute(
        "SELECT role FROM principal WHERE name = 'carol'").fetchone()[0] == "user"
    with pytest.raises(UsageError, match="账号已存在"):
        appdb.create_principal(conn, "alice", "another-pw")
    assert appdb.principal_count(conn) == 2


def test_principal_ids_are_validated_not_coerced(app_db):
    """`principal.id` 只收**正整数 int**：`True` / `1.9` / `"1"` / `0` / `-1` 一律拒。

    `int()` 会把 `True` 变成 1、把 `1.9` 截成 1——那不是"容忍别的类型"，而是把
    **一个错的 id** 静默算成另一个**真实存在的账号**（session 路径与删账号都从
    身份出发，截断一次就足以越权）。
    """
    for bad in (True, False, 1.9, "1", 0, -1):
        with pytest.raises(ValueError):
            appdb.session_path(app_db, bad)

    conn = appdb.connect(":memory:")
    try:
        appdb.ensure_schema(conn)
        for bad in (True, 1.9, "1", 0, -1):
            with pytest.raises(ValueError):
                appdb._purge_principal(conn, bad)
    finally:
        conn.close()


def test_account_names_have_bounds_and_are_never_pure_digits(conn):
    """账号名的三条边界：长度 ≤ `ACCOUNT_NAME_MAX`、无控制字符、**不是纯数字**（R11）。

    三条都是**插入前**的拒绝（`create_principal` 与 `bootstrap_admin` 共用
    `_account_name`）：收下之后的后果分别是"`--list` 表格被撑破 / 被撕开 / 那个名字
    永远无法按名字寻址（`--principal` 把数字先当 id）"。

    红的样子：去掉任一分支 ⇒ 对应的 `raises` 不再抛 ⇒ 红；把上限放宽一格 ⇒ 边界值那条红。
    """
    too_long = "a" * (appdb.ACCOUNT_NAME_MAX + 1)
    with pytest.raises(UsageError, match="账号名太长"):
        appdb.create_principal(conn, too_long, "pw")
    for bad in ("bad\nname", "tab\there", "nul\x00"):
        with pytest.raises(UsageError, match="控制字符"):
            appdb.create_principal(conn, bad, "pw")
    for digits in ("123", "0007"):
        with pytest.raises(UsageError, match="纯数字"):
            appdb.create_principal(conn, digits, "pw")
    # 边界值本身合法（不是"一律拒长名"）
    assert appdb.create_principal(conn, "a" * appdb.ACCOUNT_NAME_MAX, "pw") > 0
    conn.commit()


def test_resolve_principal_refuses_a_numeric_id_that_does_not_exist(conn):
    """`--principal` 的**数字**路径也要查存在性（R9）：不存在 ⇒ `UsageError`（3）。

    名字那条一直查表；数字那条原来只校验类型就返回 id，调用方拿到一个不存在的 id 后
    在 `row["name"]` 上炸 `TypeError`（rc=1 + 栈）。两条路径必须同一种失败方式。

    红的样子：`resolve_principal` 的数字分支改回 `_checked_principal_id` ⇒ 下面两条
    `raises` 不再抛 ⇒ 红。
    """
    alice = appdb.create_principal(conn, "alice", "pw")
    conn.commit()
    assert appdb.resolve_principal(conn, alice) == alice
    assert appdb.resolve_principal(conn, str(alice)) == alice
    for missing in (alice + 1, str(alice + 1)):
        with pytest.raises(UsageError, match="没有这个账号"):
            appdb.resolve_principal(conn, missing)
    # 名字那条的失败文案不变（两条路径**同一个码**，文案各自点名寻址方式）
    with pytest.raises(UsageError, match="没有这个账号"):
        appdb.resolve_principal(conn, "nobody")


# ---------------------------------------------------------------- --init


def test_bootstrap_admin_only_works_on_an_empty_principal_table(tmp_path):
    """空表 ⇒ 建成 admin；**表非空 ⇒ 拒**（且不会顺手重置）。

    表非空时再 `--init` 若放行，任何人敲一条命令就能拿回管理员。
    """
    path = tmp_path / "app.db"
    principal_id = appdb.bootstrap_admin(path, "alice", "pw")
    assert principal_id == 1

    conn = appdb.connect(path)
    try:
        row = conn.execute(
            "SELECT name, role, pwd_hash, salt, created_at FROM principal").fetchone()
        assert row["name"] == "alice" and row["role"] == "admin"
        assert row["pwd_hash"] == appdb.hash_password("pw", row["salt"])[0]
        assert row["salt"] and row["created_at"]
        assert appdb.principal_count(conn) == 1
    finally:
        conn.close()

    with pytest.raises(UsageError, match="空表"):
        appdb.bootstrap_admin(path, "bob", "pw")

    conn = appdb.connect(path)
    try:
        assert [row[0] for row in conn.execute("SELECT name FROM principal")] == ["alice"]
    finally:
        conn.close()


def test_bootstrap_admin_without_a_password_creates_no_file(tmp_path):
    """没口令 ⇒ 拒，**连目录都不留**（"先 mkdir 再校验"会留下一个空目录）。"""
    path = tmp_path / "fresh" / "app.db"
    with pytest.raises(UsageError, match="没有默认口令"):
        appdb.bootstrap_admin(path, "alice", "")
    assert not path.exists()
    assert not path.parent.exists()


def test_mm_account_init_bootstraps_the_first_admin(cli, tmp_path):
    """`mm-account --init alice` ⇒ 0；第二次 ⇒ 3（空表判定）。

    回显必须是**落库后的名字**：`--init "  alice  "` 落库会 strip，若回显 raw 输入，
    用户会看到"输出说 '  alice  '、库里是 alice"这种对不上的两句话。
    """
    path = tmp_path / "data" / "app.db"
    code, out, err = cli("mm-account", "--init", "  alice  ", "--password", "pw",
                         "--app-db", str(path))
    assert code == 0, err
    assert "已引导管理员：alice（" in out
    assert "  alice" not in out
    assert path.is_file()

    conn = appdb.connect(path)
    try:
        assert [row[0] for row in conn.execute("SELECT name FROM principal")] == ["alice"]
        assert conn.execute("SELECT role FROM principal").fetchone()[0] == "admin"
    finally:
        conn.close()

    code, out, err = cli("mm-account", "--init", "bob", "--password", "pw2",
                         "--app-db", str(path))
    assert code == 3, err
    assert "空表" in err

    conn = appdb.connect(path)
    try:
        assert [row[0] for row in conn.execute("SELECT name FROM principal")] == ["alice"]
    finally:
        conn.close()


def test_mm_account_init_without_a_password_writes_nothing(cli, tmp_path):
    """既没 `--password` 也没 `SENTIDB_PASSWORD` ⇒ 3，且**不建库文件**。

    空串同样不算口令：把它当"给了"就等于给了一个所有人都知道的默认口令。
    """
    path = tmp_path / "fresh" / "app.db"
    code, out, err = cli("mm-account", "--init", "alice", "--app-db", str(path))
    assert code == 3, err
    assert appdb.SENTIDB_PASSWORD_ENV in err
    assert not path.exists()
    assert not path.parent.exists()

    code, out, err = cli("mm-account", "--init", "alice", "--password", "",
                         "--app-db", str(path))
    assert code == 3, err
    assert not path.exists()


def test_mm_account_init_refuses_a_blank_name_without_leaving_a_file(cli, tmp_path):
    """非法名字 ⇒ 3，且**盘上什么都没有**（连目录都不留）。

    审查实测的边界：名字校验原来发生在建库之后 ⇒ `--init "   "` 会在盘上留下一个
    只有 schema 的空 `app.db`，下次"到底引导过没有"就说不清。现在名字校验在
    `bootstrap_admin` 的第一行（`_account_name`），早于 `connect(create_parents=True)`。
    """
    path = tmp_path / "fresh" / "app.db"
    code, out, err = cli("mm-account", "--init", "   ", "--password", "pw",
                         "--app-db", str(path))
    assert code == 3, err
    assert "账号名不能为空" in err
    assert not path.exists() and not path.parent.exists()

    # 模块层同一个入口也要在**建文件之前**拒（CLI 只是第一道）
    api_path = tmp_path / "api" / "app.db"
    with pytest.raises(UsageError, match="账号名不能为空"):
        appdb.bootstrap_admin(api_path, "\t ", "pw")
    assert not api_path.exists() and not api_path.parent.exists()


def test_a_directory_as_app_db_is_reported_without_a_traceback(cli, tmp_path):
    """`--app-db` 指到一个**目录** ⇒ 退出码 1 + 一句人话，**不许有 Traceback**。

    审查实测：`sqlite3.connect(<目录>)` 抛 `OperationalError`，它不在 `main()` 的
    兜底元组里 ⇒ 原样穿出就是一段栈。修法是在 `appdb.connect` 里把 `sqlite3.Error`
    归一成 `ValueError`（与"不是 SQLite 数据库"同一个出口）。
    """
    directory = tmp_path / "not-a-db"
    directory.mkdir()
    code, out, err = cli("mm-account", "--init", "alice", "--password", "pw",
                         "--app-db", str(directory))
    assert code == 1, err
    assert "Traceback" not in err
    assert "错误：" in err
    assert directory.is_dir()


def test_an_explicit_relative_app_db_is_resolved_against_the_cwd(cli, tmp_path, monkeypatch):
    """**显式**给的相对 `--app-db` 按当前目录解析；只有**缺省值**锚在仓库根。

    反过来做（把显式相对路径也锚到仓库根）会让 `--app-db ./tmp/x.db` 落到仓库根去，
    与 shell 语义矛盾——"不许从 cwd 猜"说的是别把 cwd 当成**缺省库**的位置。
    """
    monkeypatch.chdir(tmp_path)
    code, out, err = cli("mm-account", "--init", "alice", "--password", "pw",
                         "--app-db", "rel/app.db")
    assert code == 0, err
    assert (tmp_path / "rel" / "app.db").is_file()
    assert appdb.resolve_app_db("rel/app.db") == Path("rel/app.db")      # 原样，不改锚


def test_two_concurrent_inits_leave_exactly_one_admin(tmp_path, monkeypatch):
    """两条并发的 `--init` ⇒ **只有一个成功**，另一个 3，`principal` 只有 1 行。

    这是"未登录不许跑 `mm-*`"的唯一豁免 ⇒ "判空表 + 插入"必须原子（`BEGIN IMMEDIATE`）。
    判据不能靠自然竞速：真实线程往往被 `ensure_schema` 的写锁串行掉。所以用
    `_before_bootstrap_insert` 注入点把"读完空表、还没插入"的窗口撑到 0.2 s。

    ⚠️ **注入点自己也要被判据钉住**：只断"一个成功"的话，**同时删掉 hook 调用与
    `BEGIN IMMEDIATE`** 也能绿（自然竞速被串行了 ⇒ 复审 3/3 GREEN 的实测）。
    所以这里同时断言 **hook 恰好被调用 1 次**：两条线程都进得去 ⇒ 2 次（没有写事务）；
    调用被删 ⇒ 0 次。两个变异各自都红。
    """
    path = tmp_path / "app.db"
    conn = appdb.connect(path, create_parents=True)
    appdb.ensure_schema(conn)
    conn.close()

    calls: list[int] = []

    def hook() -> None:
        calls.append(1)
        time.sleep(0.2)

    monkeypatch.setattr(appdb, "_before_bootstrap_insert", hook)
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, object]] = []

    def worker(name: str) -> None:
        barrier.wait()
        try:
            outcomes.append(("ok", appdb.bootstrap_admin(path, name, "pw")))
        except UsageError as exc:
            outcomes.append(("usage", str(exc)))
        except Exception as exc:                      # 别的异常也要看得见，别挂死
            outcomes.append(("other", repr(exc)))

    threads = [threading.Thread(target=worker, args=(name,))
               for name in ("alice", "bob")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert [kind for kind, _ in outcomes].count("ok") == 1, outcomes
    assert [kind for kind, _ in outcomes].count("usage") == 1, outcomes
    assert len(calls) == 1, f"hook 被调用 {len(calls)} 次（1 = 写事务挡住了第二条线程）"

    check = appdb.connect(path)
    try:
        assert appdb.principal_count(check) == 1
        assert check.execute("SELECT name FROM principal").fetchone()[0] in {"alice", "bob"}
    finally:
        check.close()


def test_mm_account_init_reads_the_password_from_the_environment(cli, tmp_path, monkeypatch):
    monkeypatch.setenv(appdb.SENTIDB_PASSWORD_ENV, "env-pw")
    path = tmp_path / "app.db"
    code, out, err = cli("mm-account", "--init", "alice", "--app-db", str(path))
    assert code == 0, err

    conn = appdb.connect(path)
    try:
        row = conn.execute("SELECT pwd_hash, salt FROM principal").fetchone()
        assert appdb.verify_password(row["pwd_hash"], row["salt"], "env-pw")
        assert not appdb.verify_password(row["pwd_hash"], row["salt"], "pw")
    finally:
        conn.close()

    # 两个都给了 ⇒ `--password` 赢（`--init` 是一次性引导，显式给的更接近用户意图；
    # 反过来则"环境变量里一个旧口令"会静默顶掉用户刚敲的那个）
    second = tmp_path / "explicit.db"
    code, out, err = cli("mm-account", "--init", "bob", "--password", "cli-pw",
                         "--app-db", str(second))
    assert code == 0, err
    conn = appdb.connect(second)
    try:
        row = conn.execute("SELECT pwd_hash, salt FROM principal").fetchone()
        assert appdb.verify_password(row["pwd_hash"], row["salt"], "cli-pw")
        assert not appdb.verify_password(row["pwd_hash"], row["salt"], "env-pw")
    finally:
        conn.close()


def test_mm_account_offers_the_four_modes_and_keeps_init_login_free(cli, tmp_path):
    """四个模式都在参数表里；**未登录**只允许 `--init`（T-d 起 `--add`/`--list`/`--remove` 仅 admin）。

    本 Task 之前这里断言的是"只有 `--init`"——那时"仅 admin"的门还不存在，多建一个开关
    等于先写一个没人守的门。T-d 把鉴权骨架落地之后，另外三个模式**守住的门**才是它们的
    前提，所以这条改成：① 参数表里有那四个模式；② 未登录跑三个 admin 模式一律 **3**；
    ③ 未登录跑 `--init` 仍然成功（唯一豁免）。

    ⚠️ **两种前置状态分开断**（计划 T-d 判据那一行的脚注）：
    * `app.db` **不存在** ⇒ 3 的文案是「先用 `mm-account --init`」（没有账号库时让用户
      "先登录"是错的下一步），且**不建库文件**；
    * `app.db` **存在**（先 `--init`）而没人登录 ⇒ 3 的文案才是**门**那句（含"登录"/
      `mm-login`）。只在"不存在"上断 3 的话，那个 3 来自"库不存在"、**不是门**——
      门整块拆掉这条也照样绿（R4 实测过）。
    """
    sub = _subcommand("mm-account")
    options = {option for action in sub._actions for option in action.option_strings}
    # `--status` 是 2026-11-04 加的第 5 个开关（`--list` 的附加开关，不是第 5 个模式）：
    # 它**不参与**模式互斥，所以参数表里多它一个、而 `modes` 那四个判定一个字没动。
    # T-20：`--json` 是统一的机器形态开关（列表 `items`、写动作回执）。
    # T-23 / N-10：`--disable` / `--enable` / `--passwd` 是三个新的**管理动作**（仅 admin）。
    assert options == {"-h", "--help", "--app-db", "--init", "--add", "--list",
                       "--remove", "--role", "--password", "--status", "--json",
                       "--disable", "--enable", "--passwd"}
    app_db = tmp_path / "app.db"

    for argv in (["--add", "bob"], ["--list"], ["--remove", "alice"]):
        code, out, err = cli("mm-account", *argv, "--app-db", str(app_db))
        assert code == 3, err
        assert "mm-account --init" in err, f"{argv}: 没有账号库时该说先 --init：{err}"
        assert not app_db.exists(), "被拒的账号命令不许建库文件"

    code, out, err = cli("mm-account", "--init", "alice", "--password", "pw",
                         "--app-db", str(app_db))
    assert code == 0, err
    assert app_db.is_file()

    # 库存在、但**没有人登录** ⇒ 3 来自门，文案要能指向 mm-login（不是"库不存在"）
    for argv in (["--add", "bob"], ["--list"], ["--remove", "alice"]):
        code, out, err = cli("mm-account", *argv, "--app-db", str(app_db))
        assert code == 3, err
        assert "登录" in err or "mm-login" in err, f"{argv}: 3 必须来自门：{err}"
        assert "app.db 不存在" not in err, f"{argv}: 库在，别把话说成库不在：{err}"


# ---------------------------------------------------------------- 删账号


def test_purge_deletes_the_account_state_and_keeps_its_audit_and_quota(app_db, conn):
    """删账号：**状态全删，历史全留**。

    删：`workspace` / `member` / `current_workspace` / `request` / `principal` /
    他的 session 文件（且**不碰**同一个目录里别人的文件与无关文件）。
    留：`audit`（`who` 快照成名字、`principal_id` 置 NULL、"主体已删"置位）与
    `quota` 历史账——"这个人干过什么、用了多少"不能因为他被删就消失。
    ⚠️ 审计那三列不是本函数写的：由 `audit_principal_deleted` 触发器维护
    （见 `test_deleting_a_principal_directly_is_still_marked_as_deleted`）。
    """
    alice = _principal(conn, "alice")
    bob = _principal(conn, "bob")
    _workspace(conn, alice, ws_id="ws_alice", name="alice 的区")
    _workspace(conn, bob, ws_id="ws_bob", name="bob 的区")
    conn.execute(
        "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, ?, ?, ?, ?)",
        ("ws_alice", "answer", "answer:1", "add", 7))
    conn.execute("INSERT INTO current_workspace(principal, ws_id) VALUES (?, ?)",
                 (alice, "ws_alice"))
    conn.commit()
    _request(conn, alice)
    _audit(conn, "alice", alice)
    _audit(conn, None, alice)               # who 是 NULL 的那条也要补成快照名
    _audit(conn, "bob", bob)
    _quota_row(conn, alice)
    _quota_row(conn, alice, book="bytes", cmds=0, byte_count=4096)

    alice_session = appdb.session_path(app_db, alice)
    bob_session = appdb.session_path(app_db, bob)
    alice_session.parent.mkdir(parents=True)
    alice_session.write_text("{}", encoding="utf-8")
    bob_session.write_text("{}", encoding="utf-8")
    stray = alice_session.parent / "notes.txt"
    stray.write_text("别删我", encoding="utf-8")

    appdb._purge_principal(conn, alice)

    assert [row[0] for row in conn.execute("SELECT id FROM principal")] == [bob]
    assert [row[0] for row in conn.execute("SELECT ws_id FROM workspace")] == ["ws_bob"]
    assert conn.execute("SELECT COUNT(*) FROM member").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM current_workspace").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM request").fetchone()[0] == 0

    audits = [dict(row) for row in conn.execute(
        "SELECT who, principal_id, principal_deleted FROM audit ORDER BY id")]
    assert audits[0] == {"who": "alice", "principal_id": None, "principal_deleted": 1}
    assert audits[1] == {"who": "alice", "principal_id": None, "principal_deleted": 1}
    assert audits[2] == {"who": "bob", "principal_id": bob, "principal_deleted": 0}

    quotas = [dict(row) for row in conn.execute(
        "SELECT subject, book, used_cmds, used_bytes FROM quota ORDER BY book")]
    assert [(row["subject"], row["book"], row["used_cmds"], row["used_bytes"])
            for row in quotas] == [(alice, "bytes", 0, 4096), (alice, "cmd", 2, 0)]

    assert not alice_session.exists()
    assert bob_session.exists()
    assert stray.exists()

    with pytest.raises(ValueError, match="没有这个账号"):
        appdb._purge_principal(conn, alice)


def test_purge_rejects_the_open_requests_that_pointed_at_the_deleted_workspaces(conn):
    """删账号连带收掉**别人**指向那些区的未决申请（否则悬空 + 占住 `request_open`）。

    审查抓到的边界：`request.ws_id` 没有外键，区随账号消失后别人那条 `pending` 还在
    ⇒ 既悬空，又占着 `(store_id, requested_by, kind, src_id)` 的部分唯一键，让申请人
    **再也申请不了同一个 key**。

    三段都要断（少一段就有实现能溜过）：
    ① bob 指向 alice 区的那条变 `rejected`，且 `decided_by` / `decided_at` 被清空、
       `note` 写明是系统置的（不许留一条指向已删账号的悬空审批人）；
    ② bob **能重新申请同一个 key**（唯一键放行）——只断 ① 的话，"删掉那行"也能过，
       而删掉会把"谁申请过"的历史一并抹掉；
    ③ bob 自己的账号 / 区 / 他自己那条申请**一行不少**（删账号不是删别人的）。
    """
    alice = _principal(conn, "alice")
    bob = _principal(conn, "bob")
    _workspace(conn, alice, ws_id="ws_alice", name="alice 的区")
    _workspace(conn, bob, ws_id="ws_bob", name="bob 的区")
    # 一条 approved 且**已经有审批人**的：purge 必须把审批人清掉（否则就是悬空）
    conn.execute(
        "INSERT INTO request(requested_by, ws_id, kind, src_id, task_key, state, "
        "requested_at, decided_by, decided_at, seq, note, store_id) "
        "VALUES (?, 'ws_alice', 'answer', 'answer:8', 'u__answers_p1', 'approved', "
        "'2026-10-31T00:00:00+00:00', ?, '2026-10-31T01:00:00+00:00', 7, '', 's1')",
        (bob, alice))
    conn.commit()
    _request(conn, bob, ws_id="ws_alice", src_id="answer:9")   # 指向 alice 的区
    _request(conn, bob, ws_id="ws_bob", src_id="answer:1")     # 指向自己的区

    appdb._purge_principal(conn, alice)

    states = {row["src_id"]: row["state"] for row in
              conn.execute("SELECT src_id, state FROM request")}
    assert states == {"answer:8": "rejected", "answer:9": "rejected",
                      "answer:1": "pending"}

    closed = dict(conn.execute(
        "SELECT decided_by, decided_at, note FROM request WHERE src_id = 'answer:8'").fetchone())
    assert closed["decided_by"] is None and closed["decided_at"] is None
    assert closed["note"] == "系统置为 rejected（工作区已删除）"      # 空串不加前导「；」
    assert conn.execute(
        "SELECT note FROM request WHERE src_id = 'answer:9'").fetchone()[0] == (
            "系统置为 rejected（工作区已删除）")

    assert [row[0] for row in conn.execute("SELECT id FROM principal")] == [bob]
    assert [row[0] for row in conn.execute("SELECT ws_id FROM workspace")] == ["ws_bob"]
    assert conn.execute(
        "SELECT COUNT(*) FROM request WHERE requested_by = ?", (bob,)).fetchone()[0] == 3

    # ② 唯一键不再被占：同一个 key 可以重新申请
    _request(conn, bob, ws_id="ws_bob", src_id="answer:9")
    assert conn.execute("SELECT COUNT(*) FROM request").fetchone()[0] == 4


def test_deleting_a_principal_directly_is_still_marked_as_deleted(conn):
    """"主体已删"是**机制**，不是 `_purge_principal` 的约定。

    审查实测的边界：绕过 purge 直接 `DELETE FROM principal` 时，`principal_id` 会被
    外键的 `ON DELETE SET NULL` 清掉，但 `principal_deleted` 还是 0 ⇒ 审计行看起来像
    "从来没删过"。现在由 `BEFORE DELETE ON principal` 的触发器维护：
    必须 BEFORE——AFTER 时外键动作已经先把 `principal_id` 抹成 NULL，触发器就认不出
    这些行是谁的了；触发器自己也把 `principal_id` 置 NULL，所以行为不依赖
    `PRAGMA foreign_keys` 开没开。
    """
    alice = _principal(conn, "alice")
    _audit(conn, "alice", alice)
    _audit(conn, None, alice)                   # who 为 NULL 的那条也要补成快照名

    conn.execute("DELETE FROM principal WHERE id = ?", (alice,))
    conn.commit()

    assert [dict(row) for row in conn.execute(
        "SELECT who, principal_id, principal_deleted FROM audit ORDER BY id")] == [
        {"who": "alice", "principal_id": None, "principal_deleted": 1},
        {"who": "alice", "principal_id": None, "principal_deleted": 1},
    ]


def test_insert_or_replace_does_not_mark_the_audit_row(conn):
    """**已知边界**（登记在 D-45 / SCHEMA 注释）：`INSERT OR REPLACE` 撞唯一键不置位。

    默认 `recursive_triggers=0` 下，REPLACE 的"删旧行"**不触发** `BEFORE DELETE` ⇒
    外键会把 `audit.principal_id` 置 NULL，而 `principal_deleted` 仍是 0（审计行看起来
    像"没删过"）。这条钉住**已知行为**：将来改成开 `recursive_triggers` 或改触发器，
    这里会红——那时要同步改 D-45 与 SCHEMA 注释，而不是让它变成"某天的意外"。
    """
    alice = _principal(conn, "alice")
    _audit(conn, "alice", alice)

    conn.execute(
        "INSERT OR REPLACE INTO principal(id, name, role, pwd_hash, salt, created_at) "
        "VALUES (?, 'alice', 'admin', 'h2', 's2', 't')", (alice,))
    conn.commit()

    row = dict(conn.execute(
        "SELECT who, principal_id, principal_deleted FROM audit").fetchone())
    assert row["principal_id"] is None          # 外键的 ON DELETE SET NULL 照样触发
    assert row["principal_deleted"] == 0        # 但 BEFORE DELETE 触发器没跑（已知边界）


def test_purge_is_atomic_even_on_an_autocommit_connection(app_db):
    """autocommit 连接上 purge 中途失败 ⇒ **全回滚**（不是半删）。

    审查实测：原来的 `with conn:` 在 `isolation_level=None` 上等于没有事务，每条
    语句各自提交 ⇒ 中途失败会留下"审计已置位、区已删、principal 还在"。现在 purge
    自己 `BEGIN IMMEDIATE`，判据就是"失败之后一行都没动"。
    """
    conn = appdb.connect(app_db)
    conn.isolation_level = None                     # autocommit：隐式事务等于没有
    try:
        alice = _principal(conn, "alice")
        _workspace(conn, alice, ws_id="ws_a", name="区")
        conn.execute(
            "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES "
            "('ws_a', 'answer', 'answer:1', 'add', 7)")
        conn.execute("INSERT INTO current_workspace(principal, ws_id) VALUES (?, 'ws_a')",
                     (alice,))
        conn.commit()
        _audit(conn, "alice", alice)
        _quota_row(conn, alice)
        conn.execute(
            "CREATE TRIGGER boom BEFORE DELETE ON workspace WHEN OLD.ws_id = 'ws_a' "
            "BEGIN SELECT RAISE(ABORT, 'boom'); END")
        conn.commit()

        with pytest.raises(ValueError, match="已回滚"):
            appdb._purge_principal(conn, alice)

        assert appdb.principal_count(conn) == 1
        assert [row[0] for row in conn.execute("SELECT ws_id FROM workspace")] == ["ws_a"]
        assert conn.execute("SELECT COUNT(*) FROM member").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM current_workspace").fetchone()[0] == 1
        assert conn.execute("SELECT principal_deleted FROM audit").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM quota").fetchone()[0] == 1
    finally:
        conn.close()


def test_purge_does_not_leave_a_deleted_account_with_a_live_session(app_db):
    """`unlink` 失败 ⇒ **整体不生效**：不许出现"账号已删、凭据文件还在"。

    审查实测的顺序问题：session 文件原先在 commit **之后**删，`unlink` 抛 `OSError`
    时 DB 已经提交。现在删文件在 commit **之前**，失败就回滚——最坏方向变成
    "凭据没了、账号还在"（重新登录即可），而不是"账号没了、凭据还能用"。
    """
    conn = appdb.connect(app_db)
    try:
        alice = _principal(conn, "alice")
        _workspace(conn, alice, ws_id="ws_a", name="区")
        _audit(conn, "alice", alice)
        session = appdb.session_path(app_db, alice)
        session.mkdir(parents=True)                 # 一个目录顶住路径 ⇒ unlink 必失败

        with pytest.raises(OSError):
            appdb._purge_principal(conn, alice)

        assert appdb.principal_count(conn) == 1
        assert [row[0] for row in conn.execute("SELECT ws_id FROM workspace")] == ["ws_a"]
        assert conn.execute("SELECT principal_deleted FROM audit").fetchone()[0] == 0
        assert session.is_dir()                     # 凭据文件（这里是个目录）还在
    finally:
        conn.close()


def test_purge_works_on_an_in_memory_connection():
    """`:memory:` 连接上删账号也不炸（没有 session 文件可删，但状态一样要删掉）。

    `_purge_principal` 从连接上读"这个库的文件路径"来定位 session；内存库没有路径，
    那一步必须**跳过**而不是断言失败——否则所有用内存库的用例都会被一条无关的
    `Path=None` 打红。
    """
    conn = appdb.connect(":memory:")
    try:
        appdb.ensure_schema(conn)
        principal_id = appdb.create_principal(conn, "alice", "pw")
        conn.commit()
        appdb._purge_principal(conn, principal_id)
        assert appdb.principal_count(conn) == 0
    finally:
        conn.close()


def test_a_concurrent_member_write_is_not_lost_by_purge(app_db):
    """purge 与另一条连接**同时写** `member` ⇒ 串行、不丢更新（R23）。

    purge 先 `BEGIN IMMEDIATE` 拿写锁：另一条写者要么在它之前提交、要么在它之后，
    两条效果都不会被对方的快照吞掉。用例让 bob 的写者先拿锁并睡 0.2 s——purge
    必须等它提交再动手，之后 bob 那行在、alice 的区已删。
    """
    conn_a = appdb.connect(app_db)
    try:
        alice = _principal(conn_a, "alice")
        bob = _principal(conn_a, "bob")
        _workspace(conn_a, alice, ws_id="ws_alice", name="alice 的区")
        _workspace(conn_a, bob, ws_id="ws_bob", name="bob 的区")

        started = threading.Event()

        def writer() -> None:
            conn_b = appdb.connect(app_db)          # 连接必须在**本线程**里建
            try:
                conn_b.execute("BEGIN IMMEDIATE")
                conn_b.execute(
                    "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES "
                    "('ws_bob', 'answer', 'answer:7', 'add', 3)")
                started.set()
                time.sleep(0.2)
                conn_b.commit()
            finally:
                conn_b.close()

        thread = threading.Thread(target=writer)
        thread.start()
        assert started.wait(timeout=10)
        appdb._purge_principal(conn_a, alice)       # 必须等 conn_b 提交
        thread.join(timeout=10)

        assert [row[0] for row in conn_a.execute(
            "SELECT src_id FROM member ORDER BY src_id")] == ["answer:7"]
        assert [row[0] for row in conn_a.execute("SELECT id FROM principal")] == [bob]
    finally:
        conn_a.close()

    # `BEGIN` 与 `BEGIN IMMEDIATE` 在上面的竞速里**观察不到差别**（回滚日志模式下
    # 第一条写语句同样要等写锁，两边都不会丢更新）⇒ 把它当"行为判据"会是一条
    # 测不出变异的假绿。所以事务模式单独按**源码契约**钉：purge 必须在**读任何
    # 判定性行之前**就拿到写锁（fail-fast），那正是 `IMMEDIATE` 与裸 `BEGIN` 的唯一
    # 可观察差别。改回 `BEGIN` ⇒ 这里红。
    assert 'conn.execute("BEGIN IMMEDIATE")' in inspect.getsource(appdb._purge_principal)


# ---------------------------------------------------------------- 记账


def test_charge_command_counts_only_the_command_book(conn):
    """`used_cmds += 1`，按 `(principal, day)` 分开；**不碰字节那本账**。"""
    alice = _principal(conn)
    day = "2026-10-31"
    assert appdb._charge_command(conn, alice, day) == 1
    assert appdb._charge_command(conn, alice, day) == 2
    row = conn.execute(
        "SELECT used_cmds, used_bytes FROM quota "
        "WHERE subject = ? AND book = 'cmd' AND day = ?", (alice, day)).fetchone()
    assert tuple(row) == (2, 0)

    assert appdb._charge_command(conn, alice, "2026-11-01") == 1        # 跨日各自算
    bob = _principal(conn, "bob")
    assert appdb._charge_command(conn, bob, day) == 1                   # 跨人各自算
    assert {row[0] for row in conn.execute("SELECT book FROM quota")} == {"cmd"}
    with pytest.raises(ValueError, match="没有这本账"):                 # 只有两本账
        appdb._accumulate(conn, alice, "other", day)


def test_the_accounting_helpers_leave_the_transaction_to_the_caller(app_db, conn):
    """记账**不提交**：'扣配额 + 写申请'必须落在同一个事务里。

    判据形态是"另一个连接看不见 + 本连接回滚后什么都没有"——先提交再测试的话，
    写成"每次记账自己 commit"的实现照样过，而那正好会毁掉流程 B 的原子性。
    """
    alice = _principal(conn)
    appdb._charge_command(conn, alice, "2026-10-31")

    other = appdb.connect(app_db)
    try:
        assert other.execute("SELECT COUNT(*) FROM quota").fetchone()[0] == 0
    finally:
        other.close()

    conn.rollback()
    assert conn.execute("SELECT COUNT(*) FROM quota").fetchone()[0] == 0


def test_charging_never_enforces_the_threshold(conn):
    """**只记账、不判阈值**：阈值与拒绝在配额那个 Task（唯一拒绝点是转申请）。

    这里把日额度调成 1 再记两次：要是本函数顺手判了阈值，第二次会抛——
    而 T-i 的"判重先于扣配额"就再也写不对了。
    """
    alice = _principal(conn)
    appdb.config_set(conn, appdb.CONFIG_QUOTA_CMD_PER_DAY, 1)
    appdb._charge_command(conn, alice, "2026-10-31")
    appdb._charge_command(conn, alice, "2026-10-31")
    assert conn.execute("SELECT used_cmds FROM quota").fetchone()[0] == 2


def test_record_bytes_accumulates_without_enforcing_the_cap(conn):
    """字节账只累加、**永不拒绝**（spec-3 §7.1 的 2026-10-25 改）。"""
    alice = _principal(conn)
    appdb.config_set(conn, appdb.CONFIG_QUOTA_BYTES_PER_DAY, 10)
    assert appdb._record_bytes(conn, alice, "2026-10-31", 100) == 100
    assert appdb._record_bytes(conn, alice, "2026-10-31", 50) == 150
    assert appdb._record_bytes(conn, alice, "2026-10-31", 5000) == 5150     # 超了也不拒

    row = conn.execute(
        "SELECT used_cmds, used_bytes FROM quota WHERE book = 'bytes'").fetchone()
    assert tuple(row) == (0, 150 + 5000)
    with pytest.raises(ValueError, match="不能为负"):
        appdb._record_bytes(conn, alice, "2026-10-31", -1)


def test_the_accounting_helpers_refuse_a_bad_day_and_a_bad_subject(conn):
    """`day` 必须是 `YYYY-MM-DD` 字符串（至少拒 `None`）；`subject` 必须过校验。

    审查实测：`day=None` 会被 `str()` 落成字符串 `"None"`——那是一条**永远查不到**
    的配额行（跨日重置、月求和全失效），而没有任何东西报错。
    """
    alice = _principal(conn)
    for bad in (None, "", 20261101, b"2026-10-31"):
        with pytest.raises(ValueError, match="day"):
            appdb._charge_command(conn, alice, bad)
    for bad in (True, 1.9, "1", 0, -1):
        with pytest.raises(ValueError):
            appdb._charge_command(conn, bad, "2026-10-31")


def test_the_quota_day_is_asia_shanghai_not_utc():
    """`day` 是 **Asia/Shanghai** 的日期：UTC 16:00 之后上海已是第二天。

    直接用 UTC 日期会让"按日重置"在用户眼里提前/推迟 8 小时发生。
    """
    assert appdb.business_day(datetime(2023, 11, 14, 16, 0, tzinfo=timezone.utc)) == "2023-11-15"
    assert appdb.business_day(datetime(2023, 11, 14, 15, 59, tzinfo=timezone.utc)) == "2023-11-14"
    assert appdb.business_day(datetime(2023, 11, 14, 16, 0)) == "2023-11-15"   # naive 按 UTC
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", appdb.business_day())     # 不给 now 也要能跑


def test_one_session_file_per_principal_and_no_path_traversal(app_db):
    """每 principal 一个文件；文件名由身份拼出来 ⇒ 身份必须先过**校验**再拼。

    不是"转成整数"：`int("1")` / `int(1.9)` / `int(True)` 都会成功，而那等于把
    "传错了"静默算成另一个真实账号；`../2` 则等于把写路径交给调用方（session 文件
    是"我是谁"的凭据，能写到别处就能被别处读到）。
    """
    alice = appdb.session_path(app_db, 1)
    bob = appdb.session_path(app_db, 2)
    assert alice == app_db.parent / ".sentidb" / "1.session"
    assert bob == app_db.parent / ".sentidb" / "2.session"
    for bad in ("../2", "1", 1.9, True, 0, -1):
        with pytest.raises(ValueError):
            appdb.session_path(app_db, bad)


# ---------------------------------------------------------------- plan-1 的回归


def test_commit_json_keeps_the_four_keys_the_temporality_plan_added(tmp_path):
    """`head` / `next_seq` / `committed_rows` / `source_commit_seq` 一个都不许少。

    这四个键是前面那些"按 `seq` 说话"的判据（P1 / P4）的锚：删掉任何一个，
    既有用例要么 `KeyError`、要么被某个 `.get()` 兜底成 0 从此**恒绿**——
    后者才是真正的危险（没有东西会红）。
    """
    store = MultiModelStore(tmp_path / "mm", embedding=HashingEmbedding(dim=2))
    store.create(embedding_name="HashingEmbedding")
    store.close()

    data = json.loads((tmp_path / "mm" / "commit.json").read_text("utf-8"))
    assert {"head", "next_seq", "committed_rows", "source_commit_seq"} <= set(data)
