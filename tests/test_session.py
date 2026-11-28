"""session（线 6 / T-c）：`mm-login` / `mm-logout`、**每 principal 一个文件**、TTL、`store_id`。

**为什么这一组判据几乎都直接读那个文件、而不是只看退出码**：session 的全部契约就在
那个文件上——"谁的文件里写着谁"（防顶替）、"里面没有口令"（凭据不是口令仓库）、
"过期/绑定不符时一个字节都不写"。只看退出码的话，**单文件实现**（后登录者顶替前一个）
与"每 principal 一个文件"在"登录成功"这条路上给出的码完全一样（都是 0）。

**为什么"过期"必须在一个真的 CLI 入口上判**：`expires_at <= now` 与 `<` 差一格，
而"过期还认"是这个模块最危险的一格（凭据过期了还能干活）。所以既有 API 层的**等号
边界**判据（`ttl=0` + 注入同一个 `now`），也有 CLI 层的两条真文案（过期含
`session expired`、"从未登录"不含）。

**为什么有 `--principal`**：spec §2 给了"每 principal 一个文件"，但没说"命令怎么知道
我是谁"（那是 D-49 补的规则）。规则是"**恰好一个有效 session** 才是当前身份；
两个及以上 ⇒ 拒（3）并列出名字"，**绝不猜最近登录者**——猜就是让 alice 的命令按
bob 的身份执行。定点退出因此需要一个显式选择器。
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.storage.segment_kind import UsageError

UTC = timezone.utc

SECRET_KEYS = ("pwd", "hash", "salt")


# ---------------------------------------------------------------- 夹具


@pytest.fixture
def cli(capsys, monkeypatch):
    """`main(argv) -> (code, stdout, stderr)`；顺带把两个会改变行为的环境变量清干净。"""
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str) -> tuple[int, str, str]:
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@dataclass(frozen=True)
class Env:
    """一个建好两个账号的 `app.db` + 两个 store 目录 + 那个 `cli` 夹具。"""

    app_db: Path
    alice: int
    bob: int
    store_a: Path
    store_b: Path
    cli: object

    @property
    def password(self) -> dict[str, str]:
        return {"alice": "pw-alice", "bob": "pw-bob"}

    def login(self, name: str, store: Path, *, password: str | None = None):
        return self.cli("mm-login", name, "--store", str(store),
                        "--app-db", str(self.app_db),
                        "--password", self.password[name] if password is None else password)

    def logout(self, *extra: str):
        return self.cli("mm-logout", "--app-db", str(self.app_db), *extra)

    def session_file(self, principal_id: int) -> Path:
        return appdb.session_path(self.app_db, principal_id)


@pytest.fixture
def env(tmp_path, cli) -> Env:
    """`alice`（id=1，admin）+ `bob`（id=2，user）；两个 store 目录。

    `alice` 走**真的** `mm-account --init`（那是唯一不需要登录的写入路径），
    `bob` 直接调 `appdb.create_principal`——`mm-account --add` 要 admin 身份，
    它属于 T-d，本 Task 还没有。
    """
    app_db = tmp_path / "appdata" / "app.db"
    code, out, err = cli("mm-account", "--init", "alice", "--password", "pw-alice",
                         "--app-db", str(app_db))
    assert code == 0, (out, err)
    conn = appdb.connect(app_db)
    try:
        bob = appdb.create_principal(conn, "bob", "pw-bob")
        conn.commit()
    finally:
        conn.close()
    store_a = tmp_path / "store-a"
    store_b = tmp_path / "store-b"
    store_a.mkdir()
    store_b.mkdir()
    return Env(app_db=app_db, alice=1, bob=bob, store_a=store_a, store_b=store_b, cli=cli)


# ---------------------------------------------------------------- 每 principal 一个文件


def test_two_principals_each_get_their_own_session_file(env):
    """两个 principal 各自登录 ⇒ **两个文件都在**，各自读到的就是自己的身份。

    改错哪一行会红：把 `session_path` 改成"一个固定的 session 文件"（或让 `mm-login`
    写文件时不带 `principal_id`）⇒ bob 登录后那个文件里写着 2，alice 那份不见了 ⇒ 红。
    这是**越权**：单文件下 alice 的下一条命令会以 bob 的身份执行。
    """
    assert env.login("alice", env.store_a)[0] == 0
    assert env.login("bob", env.store_a)[0] == 0

    assert appdb.session_principals(env.app_db) == [env.alice, env.bob]
    alice_file = env.session_file(env.alice)
    bob_file = env.session_file(env.bob)
    assert alice_file.is_file() and bob_file.is_file()

    # 逐文件读内容：不是"API 说对了"，而是"盘上各自写着自己的 id"
    alice_data = json.loads(alice_file.read_text("utf-8"))
    bob_data = json.loads(bob_file.read_text("utf-8"))
    assert alice_data["principal_id"] == env.alice
    assert bob_data["principal_id"] == env.bob

    alice_session = appdb.read_session(env.app_db, env.alice)
    bob_session = appdb.read_session(env.app_db, env.bob)
    assert alice_session.principal_id == env.alice
    assert bob_session.principal_id == env.bob
    assert alice_session.store_id == appdb.store_id(env.store_a)
    assert bob_session.store_id == appdb.store_id(env.store_a)


def test_the_session_file_holds_only_three_keys_and_no_password(env):
    """**读文件内容**断言：只有三个键，别处没有 `pwd` / `hash` / `salt`、也没有口令本身。

    改错哪一行会红：往 payload 里加 `"pwd_hash": ...`（或加 `"password"`）⇒ 键集合不等 ⇒ 红；
    只加一个 `"salt"` ⇒ 键集合不等、且 `"salt"` 出现在原文 ⇒ 两处都红。
    """
    assert env.login("alice", env.store_a)[0] == 0
    raw = env.session_file(env.alice).read_text("utf-8")
    data = json.loads(raw)

    assert set(data) == {"principal_id", "store_id", "expires_at"}
    assert env.password["alice"] not in raw
    assert hashlib.sha256(env.password["alice"].encode("utf-8")).hexdigest() not in raw
    for token in SECRET_KEYS:
        assert token not in raw


# ---------------------------------------------------------------- store_id


def test_store_id_is_the_sha256_prefix_of_the_absolute_path(env, monkeypatch):
    """`store_id = sha256(store **绝对路径**)[:12]`，登录把它写进 session。

    改错哪一行会红：`store_id` 直接哈希用户敲的字符串（不 `resolve()`）⇒ 最后那条
    "相对写法必须算出同一个 id" ⇒ 红（`"store-a"` 的 sha256 与绝对路径的不同）。
    """
    expected = hashlib.sha256(str(env.store_a.resolve()).encode("utf-8")).hexdigest()[:12]
    assert appdb.store_id(env.store_a) == expected

    assert env.login("alice", env.store_a)[0] == 0
    assert appdb.read_session(env.app_db, env.alice).store_id == expected

    monkeypatch.chdir(env.store_a.parent)
    assert appdb.store_id("store-a") == expected


def test_a_second_store_is_refused_and_nothing_at_all_is_written(env):
    """同一个 `app.db` 先后服务两个库 ⇒ **第二个 `--store` 的登录被拒（3）**。

    判据分三截（**不能只断退出码**）：
    ① 退出码 3，消息点名**是谁的凭据**、两个 store_id、**当前 store 的路径**、以及
      "当初那个路径取不出来 + 怎么清掉"（可操作）；
    ② 目录里**没有新增** `.session` 文件（bob 一个都没有）；
    ③ alice 已有那份 session **一个字节都没变**（被拒的登录不许留下半份状态）。

    改错哪一行会红：`mm-login` 去掉 `require_same_store(...)` ⇒ 返回 0 且建出 bob 的文件
    ⇒ ①②③ 全红；只在报错前先写了文件（顺序反了）⇒ ③ 红。
    """
    assert env.login("alice", env.store_a)[0] == 0
    alice_file = env.session_file(env.alice)
    before_names = sorted(path.name for path in appdb.session_dir(env.app_db).iterdir())
    before_bytes = alice_file.read_bytes()

    code, out, err = env.login("bob", env.store_b)
    assert code == 3, (code, out, err)
    # R12：文案要**指名到人**与**当前 store 的路径**（两个 12-hex 用户没法核对）
    assert "alice" in err
    assert appdb.store_id(env.store_a) in err and appdb.store_id(env.store_b) in err
    assert str(env.store_b.resolve()) in err
    assert "取不出来" in err                       # 如实说：绑的那个路径反查不到
    assert "mm-logout --principal" in err          # 可操作：怎么清掉

    assert not env.session_file(env.bob).exists()
    assert sorted(path.name for path in appdb.session_dir(env.app_db).iterdir()) == before_names
    assert alice_file.read_bytes() == before_bytes


def test_a_session_bound_to_one_store_is_rejected_against_another(env):
    """同一份 session 拿另一个 `--store` 去用 ⇒ 3（spec §5-1 的"一个 app.db 只服务一个 store"）。

    改错哪一行会红：`read_session` 里去掉 `if session.store_id != current` 那一段
    ⇒ 两个 `raises` 都不再抛 ⇒ 红。
    """
    assert env.login("alice", env.store_a)[0] == 0
    before = env.session_file(env.alice).read_bytes()

    with pytest.raises(UsageError) as info:
        appdb.read_session(env.app_db, env.alice, store=env.store_b)
    message = str(info.value)
    assert appdb.store_id(env.store_a) in message
    assert appdb.store_id(env.store_b) in message
    assert "alice" in message                       # R12：指名是哪一份 session
    assert str(env.store_b.resolve()).lower() in message.lower()   # R12：当前 store 的路径

    # 命令层那条路（`current_session` 带 --store）也一样拒
    with pytest.raises(UsageError):
        appdb.current_session(env.app_db, store=env.store_b)

    assert env.session_file(env.alice).read_bytes() == before


# ---------------------------------------------------------------- TTL / 过期


def test_expiry_is_inclusive_at_the_boundary_and_ttl_defaults_to_32_days(env):
    """`expires_at <= now` 是**含等号**的；缺省 TTL = **32 天**。

    改错哪一行会红：把 `<=` 改成 `<` ⇒ `ttl=0` 那份在同一时刻读**不再过期**
    （`raises(UsageError)` 不触发）⇒ 红。"差一秒"那条把边界钉在两边：
    `+0.5 s` 还活着、`+1 s` 已过期。
    """
    assert appdb.session_ttl_seconds() == 32 * 86400
    start = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

    appdb.write_session(env.app_db, env.alice, store=env.store_a, now=start, ttl=0)
    with pytest.raises(UsageError) as info:
        appdb.read_session(env.app_db, env.alice, now=start)
    assert "session expired" in str(info.value)

    appdb.write_session(env.app_db, env.alice, store=env.store_a, now=start, ttl=1)
    assert appdb.read_session(
        env.app_db, env.alice, now=start + timedelta(seconds=0.5)).principal_id == env.alice
    with pytest.raises(UsageError):
        appdb.read_session(env.app_db, env.alice, now=start + timedelta(seconds=1))

    # 缺省 32 天：第 31 天还活着，第 32 天（含等号）过期
    appdb.write_session(env.app_db, env.alice, store=env.store_a, now=start)
    assert appdb.read_session(
        env.app_db, env.alice, now=start + timedelta(days=31)).principal_id == env.alice
    with pytest.raises(UsageError):
        appdb.read_session(env.app_db, env.alice, now=start + timedelta(days=32))


def test_a_one_second_ttl_expires_a_real_session_at_the_cli(env, monkeypatch):
    """`SENTIDB_SESSION_TTL=1` 注入 ⇒ 真等一秒多，再登出 ⇒ **3 + `session expired`**。

    改错哪一行会红：`session_ttl_seconds()` 不读环境变量（写死 32 天）⇒ 一秒后仍然有效
    ⇒ 退出码 0 ⇒ 红。
    """
    monkeypatch.setenv(appdb.SESSION_TTL_ENV, "1")
    assert env.login("alice", env.store_a)[0] == 0

    time.sleep(1.2)

    code, out, err = env.logout()
    assert code == 3, (code, out, err)
    assert "session expired" in err


def test_not_logged_in_and_expired_share_the_code_but_not_the_words(env, monkeypatch):
    """**同码（3）不同文案**：过期含 `session expired`，"从未登录"**不含**它。

    两条消息**分别断言**（不是只断码）：合起来看要能回答"我该重新登录，还是我压根没登录"。

    改错哪一行会红：两条路共用一句文案 ⇒ 要么 `"session expired" not in never` 红，
    要么 `"session expired" in expired` 红；把"全过期"错报成"没有 session" ⇒ 后者红。
    """
    code, out, err = env.logout()
    assert code == 3, (code, out, err)
    never_logged_in = err
    assert "session expired" not in never_logged_in
    assert "mm-login" in never_logged_in            # 可操作：先登录

    monkeypatch.setenv(appdb.SESSION_TTL_ENV, "0")
    assert env.login("alice", env.store_a)[0] == 0
    expired_code, out, err = env.logout()
    assert expired_code == code == 3                 # 与"未登录"**同一档**
    assert "session expired" in err
    assert "mm-login" in err                         # 可操作：再登录一次


def test_a_bad_session_ttl_value_is_a_usage_error(env, monkeypatch):
    """`SENTIDB_SESSION_TTL` 不是整数秒 ⇒ 3，且不写凭据文件（不猜一个值）。

    改错哪一行会红：`session_ttl_seconds()` 用 `int(...)` 裸调用 ⇒ 抛 `ValueError`
    ⇒ 退出码 1 ⇒ 红。
    """
    monkeypatch.setenv(appdb.SESSION_TTL_ENV, "1.5")
    code, out, err = env.login("alice", env.store_a)
    assert code == 3, (code, out, err)
    assert appdb.SESSION_TTL_ENV in err
    assert appdb.session_principals(env.app_db) == []


# ---------------------------------------------------------------- 身份解析（D-49）


def test_two_valid_sessions_refuse_and_name_both_principals(env):
    """两个有效 session ⇒ 3，文案**列出两人名字**并给出 `mm-logout --principal`。

    改错哪一行会红：`current_session` 在"多个有效"时改成"取最近登录的那个"（或取第一个）
    ⇒ 退出码 0、其中一个人的文件被删 ⇒ 红。这正是"绝不猜"那一格：猜等于让 alice 的命令
    按 bob 的身份执行。

    两个文件在**被拒后都还在**：拒绝不许顺手删东西。
    """
    assert env.login("alice", env.store_a)[0] == 0
    assert env.login("bob", env.store_a)[0] == 0

    code, out, err = env.logout()
    assert code == 3, (code, out, err)
    assert "alice" in err and "bob" in err           # 两人名字都要在（可操作）
    assert "可填" in err and "alice" in err.split("可填")[1]   # R12：直接列出可用取值
    assert "mm-logout" in err

    assert env.session_file(env.alice).is_file()
    assert env.session_file(env.bob).is_file()


def test_logout_principal_removes_only_that_principals_file(env):
    """`--principal bob` 只删 bob 的；alice 的**一个字节都没变**；再删 ⇒ 3。

    改错哪一行会红：`delete_session` 删整个 `.sentidb` 目录（或删"唯一的那个"）⇒
    alice 的文件不见了 ⇒ 红；`--principal` 被忽略（一律按当前身份解析）⇒ 多个有效时
    那条会走"无法确定身份"退 3，而这里断言的是 0 + bob 的文件消失 ⇒ 红。
    """
    assert env.login("alice", env.store_a)[0] == 0
    assert env.login("bob", env.store_a)[0] == 0
    alice_file = env.session_file(env.alice)
    bob_file = env.session_file(env.bob)
    alice_bytes = alice_file.read_bytes()

    code, out, err = env.logout("--principal", "bob")
    assert code == 0, (code, out, err)
    assert "bob" in out
    assert not bob_file.exists()
    assert alice_file.is_file()
    assert alice_file.read_bytes() == alice_bytes

    code, out, err = env.logout("--principal", "bob")
    assert code == 3, (code, out, err)
    assert "bob" in err

    # "另一个不受影响"的反面：bob 登出之后，alice 仍是那个**唯一有效**的身份 ⇒ 无参登出它
    code, out, err = env.logout()
    assert code == 0, (code, out, err)
    assert "alice" in out
    assert not alice_file.exists()


def test_principal_resolution_is_strict(env):
    """`--principal` 只收名字或**正整数 id**：`bool` / `float` / 负数 / 0 一律拒，不 `int()` 强转。

    **非法值一律 `UsageError`**（⇒ CLI 退 3，不是 1）：它们都是"命令写错了"。

    改错哪一行会红：`resolve_principal` 用 `int(value)` 强转 ⇒ `True` → 1、`1.9` → 1
    ⇒ 前两个 `raises(UsageError)` 不再抛 ⇒ 红（而 `1.9` 会静默删掉一个真实账号的凭据）；
    `_checked_principal_id` 退回裸 `_principal_id` ⇒ `--principal 0` 抛 `ValueError`
    ⇒ 命令层退 1 ⇒ 最后那条 `code == 3` 红。
    """
    conn = appdb.connect(env.app_db)
    try:
        for bad in (True, 1.9, -3, 0):
            with pytest.raises(UsageError):
                appdb.resolve_principal(conn, bad)
        assert appdb.resolve_principal(conn, "alice") == env.alice
        assert appdb.resolve_principal(conn, env.bob) == env.bob
        assert appdb.resolve_principal(conn, str(env.bob)) == env.bob
        with pytest.raises(UsageError):
            appdb.resolve_principal(conn, "nobody")
    finally:
        conn.close()

    # 五种非法 `--principal` **全部 ⇒ 3**（不许有的落 1）
    for bad in ("0", "-3", "1.9", "True", "abc"):
        code, out, err = env.logout("--principal", bad)
        assert code == 3, (bad, code, out, err)
    # 不存在的名字 / 不存在的 id ⇒ 命令层都是 3
    assert env.logout("--principal", "nobody")[0] == 3
    assert env.logout("--principal", "999")[0] == 3


# ---------------------------------------------------------------- 登录的前提


def test_login_needs_the_right_password_and_writes_nothing_on_failure(env):
    """错口令 / 没这个账号 / 没给口令 ⇒ 都 3，且**一个凭据文件都不写**。

    改错哪一行会红：`authenticate` 跳过 `verify_password` ⇒ 错口令返回 0 并写出文件 ⇒ 红；
    把"没有这个账号"改成 `KeyError` / 返回 None ⇒ 退出码 1 或写入 `None` ⇒ 红。
    """
    code, out, err = env.login("alice", env.store_a, password="wrong")
    assert code == 3, (code, out, err)
    assert "口令" in err
    assert appdb.session_principals(env.app_db) == []

    code, out, err = env.login("nobody", env.store_a, password="pw")
    assert code == 3, (code, out, err)
    assert "nobody" in err
    assert appdb.session_principals(env.app_db) == []

    code, out, err = env.cli("mm-login", "alice", "--store", str(env.store_a),
                             "--app-db", str(env.app_db))
    assert code == 3, (code, out, err)
    assert appdb.SENTIDB_PASSWORD_ENV in err
    assert appdb.session_principals(env.app_db) == []


def test_login_refuses_a_missing_app_db_instead_of_creating_one(tmp_path, cli):
    """`--app-db` 指向一个不存在的库 ⇒ 3 并点名 `mm-account --init`，**不建文件**。

    改错哪一行会红：`_open_app_db` 用 `create_parents=True` 打开 ⇒ 盘上多出一个空库
    （看起来和刚引导过的一模一样）⇒ 两条 `not exists()` 红。
    """
    app_db = tmp_path / "nowhere" / "app.db"
    code, out, err = cli("mm-login", "alice", "--store", str(tmp_path),
                         "--app-db", str(app_db), "--password", "pw")
    assert code == 3, (code, out, err)
    assert "app.db 不存在" in err
    assert "mm-account --init" in err
    assert not app_db.exists()
    assert not app_db.parent.exists()


# ---------------------------------------------------------------- 库域 / 参数表


def test_mm_login_takes_store_and_mm_logout_does_not():
    """按 spec §6.1 的命令表：`mm-login` 要 `--store`（算 store_id）、`mm-logout` 不要；
    两条都接受 `--app-db`、都**没有** `--data-dir`。

    改错哪一行会红：给 `mm-logout` 挂上 `--store`（或给任一条挂 `--data-dir`）⇒ 红。
    """
    from test_authz import _subcommands             # 与命令表那组用例共用同一处枚举

    subs = _subcommands()
    assert {"mm-login", "mm-logout"} <= set(subs)

    def dests(parser):
        return {action.dest for action in parser._actions}

    assert "store" in dests(subs["mm-login"])
    assert "store" not in dests(subs["mm-logout"])
    store_action = next(action for action in subs["mm-login"]._actions
                        if action.dest == "store")
    assert store_action.required is True             # 不给 --store 就没法算 store_id
    for name in ("mm-login", "mm-logout"):
        assert "app_db" in dests(subs[name])
        assert "data_dir" not in dests(subs[name])


# ---------------------------------------------------------------- 损坏的凭据文件


def test_a_damaged_session_file_is_a_usage_error_not_a_crash(env):
    """坏 JSON / 空文件 / 少键 / `expires_at` 类型错 / 内容与文件名不符 ⇒ **3**、无 Traceback。

    改错哪一行会红：`_load_session` 让 `json.JSONDecodeError`、`KeyError`、
    `TypeError` 或 `ValueError` 漏出去 ⇒ 退出码 1（`main()` 的兜底）⇒ 红；
    不校验"内容里的 id 与文件名一致"⇒ 第三份红。
    """
    assert env.login("alice", env.store_a)[0] == 0
    path = env.session_file(env.alice)
    store = appdb.store_id(env.store_a)
    broken_payloads = [
        "not json at all",
        "",                                          # 空文件（写到一半崩掉的极端形态）
        "[]",                                        # JSON 但不是对象
        json.dumps({"principal_id": 1}),
        json.dumps({"principal_id": env.alice, "store_id": store, "expires_at": 123}),
        json.dumps({"principal_id": env.bob, "store_id": store,
                    "expires_at": "2999-01-01T00:00:00+00:00"}),
    ]
    for payload in broken_payloads:
        path.write_text(payload, encoding="utf-8")
        code, out, err = env.logout()
        assert code == 3, (payload, code, out, err)
        assert "Traceback" not in err


# ---------------------------------------------------------------- 复审补齐的边界


def test_an_oversized_ttl_is_a_usage_error_and_writes_nothing(env, monkeypatch):
    """TTL 大到 `datetime` 装不下 ⇒ **3**（不是 `OverflowError` 打栈）、不写文件。

    改错哪一行会红：`write_session` 不接 `OverflowError` ⇒ 它不在 `main()` 的兜底元组里
    ⇒ 用户看到一段 Traceback（退出码 1）⇒ 红。
    """
    monkeypatch.setenv(appdb.SESSION_TTL_ENV, "99999999999999")
    code, out, err = env.login("alice", env.store_a)
    assert code == 3, (code, out, err)
    assert "Traceback" not in err
    assert appdb.SESSION_TTL_ENV in err
    assert appdb.session_principals(env.app_db) == []

    with pytest.raises(UsageError):
        appdb.write_session(env.app_db, env.alice, store=env.store_a, ttl=10 ** 14)
    assert appdb.session_principals(env.app_db) == []


def test_a_failed_replace_keeps_the_old_complete_session(env, monkeypatch):
    """写新凭据时 `os.replace` 失败 ⇒ 盘上仍是**旧的完整文件**，不是半截。

    改错哪一行会红：`_replace_atomically` 退回直接 `path.write_text` ⇒ 新内容已经落在
    真文件上（`os.replace` 根本没被调用）⇒ 旧字节比较红。这也是"坏一个文件会横跨
    principal 阻断所有人"那条因果的入口。
    """
    assert env.login("alice", env.store_a)[0] == 0
    path = env.session_file(env.alice)
    before = path.read_bytes()

    def boom(*_args, **_kwargs):
        raise OSError("注入：替换失败")

    monkeypatch.setattr(appdb.os, "replace", boom)
    with pytest.raises(OSError):
        appdb.write_session(env.app_db, env.alice, store=env.store_b)
    monkeypatch.undo()

    assert path.read_bytes() == before                     # 一个字节都没动
    assert appdb.read_session(env.app_db, env.alice).principal_id == env.alice


def test_a_partial_write_never_reaches_the_session_file(env, monkeypatch):
    """写到一半就崩（磁盘满）⇒ 真文件不受影响，临时文件被收掉。

    改错哪一行会红：直接写目标文件 ⇒ 目标文件被截成半截 JSON ⇒ `read_session` 报
    "不是合法 JSON"（那条 `assert ... principal_id` 红）；不清理临时文件 ⇒
    `glob("*.tmp") == []` 红。
    """
    assert env.login("alice", env.store_a)[0] == 0
    path = env.session_file(env.alice)
    before = path.read_bytes()
    real_write_text = Path.write_text

    def half_write(self, data, *args, **kwargs):
        real_write_text(self, data[: len(data) // 2], *args, **kwargs)
        raise OSError("注入：磁盘满")

    monkeypatch.setattr(Path, "write_text", half_write)
    with pytest.raises(OSError):
        appdb.write_session(env.app_db, env.alice, store=env.store_b)
    monkeypatch.setattr(Path, "write_text", real_write_text)

    assert path.read_bytes() == before                     # 真文件仍是旧的完整版
    assert appdb.read_session(env.app_db, env.alice).principal_id == env.alice
    assert list(appdb.session_dir(env.app_db).glob("*.tmp")) == []


def test_a_non_canonical_session_filename_is_reported_not_mistaken_for_absent(env):
    """`007.session` ⇒ **明确报"文件名不规范"**，不许报成"还没有登录"（错误诊断）。

    改错哪一行会红：`session_principals` 认 `007` 却 `session_path` 算 `7` ⇒
    `current_session` 报"还没有登录：…/7.session 不存在"⇒ 两条断言红；
    把非规范名**跳过**（不报错）⇒ 同样落到"还没有登录"⇒ 红。
    """
    assert env.login("alice", env.store_a)[0] == 0
    canonical = env.session_file(env.alice)
    odd = canonical.with_name("007.session")
    canonical.rename(odd)

    code, out, err = env.logout()
    assert code == 3, (code, out, err)
    assert "文件名不规范" in err
    assert "还没有登录" not in err
    assert odd.is_file()                                   # 拒绝不许顺手删掉它


def test_a_divergent_binding_is_fail_closed(env):
    """并发登录可能落出两份绑不同 store 的凭据（D-49 的已知边界）⇒ 之后**失败关闭**。

    这条用例直接造出那个窗口的产物（两份绑不同 store 的凭据），钉住**后果**：
    ① 之后再登录（任一 store）⇒ 3；② 带 `--store` 的身份解析 ⇒ 3；③ 逐个退出后能重绑。

    改错哪一行会红：`require_same_store` 只看"同一个 store 的那份"或提前 return ⇒ ① 红；
    `current_session` 不在逐个读取时抛绑定不符 ⇒ ② 红。
    """
    appdb.write_session(env.app_db, env.alice, store=env.store_a)
    appdb.write_session(env.app_db, env.bob, store=env.store_b)

    assert env.login("alice", env.store_a)[0] == 3
    with pytest.raises(UsageError):
        appdb.current_session(env.app_db, store=env.store_a)
    with pytest.raises(UsageError):
        appdb.current_session(env.app_db, store=env.store_b)

    # 清理：无参登出会因"身份不确定"被拒，所以用 --principal 逐个退出
    assert env.logout("--principal", "alice")[0] == 0
    assert env.logout("--principal", "bob")[0] == 0
    assert env.login("alice", env.store_b)[0] == 0


def test_a_naive_expires_at_in_the_file_is_refused(env):
    """文件里的 `expires_at` 少了时区偏移 ⇒ **3**（不猜 UTC / 本地时间）。

    改错哪一行会红：`_load_session` 去掉 naive 判定、交给 `_utc` 按 UTC 补 ⇒
    退出码 0 ⇒ 红。

    另一半：**注入的 `now` 是 naive 时**按 UTC 解释（判据要能拿 naive 时间戳注入），
    两种写法读出的 session 必须完全相同。
    """
    assert env.login("alice", env.store_a)[0] == 0
    path = env.session_file(env.alice)
    payload = json.loads(path.read_text("utf-8"))
    payload["expires_at"] = "2999-01-01T00:00:00"          # 没有偏移量
    path.write_text(json.dumps(payload), encoding="utf-8")

    code, out, err = env.logout()
    assert code == 3, (code, out, err)
    assert "时区" in err

    aware = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    appdb.write_session(env.app_db, env.alice, store=env.store_a, now=aware, ttl=60)
    from_naive_now = appdb.read_session(
        env.app_db, env.alice, now=aware.replace(tzinfo=None))
    from_aware_now = appdb.read_session(env.app_db, env.alice, now=aware)
    assert from_naive_now == from_aware_now


def test_login_requires_an_existing_store_directory(env, tmp_path):
    """`--store` 必须是**存在的目录**：打错一个路径 ⇒ 3，且不写凭据文件。

    改错哪一行会红：`_cmd_mm_login` 不查 `is_dir()` ⇒ 登录成功（0）并把整个 app.db
    绑到一个不存在的库上 ⇒ 红。
    """
    missing = tmp_path / "no-such-store"
    code, out, err = env.login("alice", missing)
    assert code == 3, (code, out, err)
    assert "存在的目录" in err
    assert appdb.session_principals(env.app_db) == []

    a_file = tmp_path / "a-file"
    a_file.write_text("x", encoding="utf-8")
    assert env.login("alice", a_file)[0] == 3
    assert appdb.session_principals(env.app_db) == []


def test_write_session_round_trips_and_refuses_bad_ids(env):
    """写→读**往返一致**（含盘上 `expires_at` 与返回值的精度）；坏 id 一律拒。

    改错哪一行会红：`write_session` 返回带微秒的 `expires_at` 而盘上截到秒 ⇒
    `written == loaded` 红、`file == written.isoformat()` 红；
    把 `_principal_id` 换成 `int()` 强转 ⇒ `"../2"` / `True` / `0` / `-1` 不再抛 ⇒ 红
    （`True` 会写成 `1.session`——那是另一个真实账号的凭据文件）。
    """
    start = datetime(2026, 5, 1, 8, 0, 0, tzinfo=UTC)
    written = appdb.write_session(env.app_db, env.alice, store=env.store_a, now=start, ttl=1234)
    loaded = appdb.read_session(env.app_db, env.alice, now=start)
    assert loaded == written
    data = json.loads(env.session_file(env.alice).read_text("utf-8"))
    assert data["expires_at"] == written.expires_at.isoformat()

    for bad in ("../2", "2", True, 0, -1):
        with pytest.raises(ValueError):
            appdb.write_session(env.app_db, bad, store=env.store_a)


def test_session_ids_are_sorted_by_value_not_by_filename(env):
    """12 个 session ⇒ `[1, 2, …, 12]`（**数值序**，不是 `1, 10, 11, 12, 2, …` 的字典序）。

    这个列表会进"≥2 有效"那条文案：字典序会让用户以为漏了谁。

    改错哪一行会红：`session_principals` 去掉末尾的 `sorted(found)`（退回 glob 的字符串序）
    ⇒ 列表变成 `[1, 10, 11, 12, 2, 3, …, 9]` ⇒ 红。
    """
    for principal_id in range(1, 13):
        appdb.write_session(env.app_db, principal_id, store=env.store_a)
    ids = appdb.session_principals(env.app_db)
    assert ids == list(range(1, 13))


def test_an_expired_session_does_not_report_a_store_mismatch(env):
    """两条口径**分开**钉住：命令层跳过过期项，登录绑定**含过期**。

    * `current_session(store=…)`：过期项 `continue` **先于** store 校验 ⇒ 唯一那份过期凭据
      报的是 `session expired`（不是"绑的是别的库"）；
    * `require_same_store(…)`：过期**也算绑定** ⇒ 换库登录照样被拒（`workspace.store_id`
      的行还在盘上）。

    改错哪一行会红：把 `current_session` 的 store 校验挪到 `if expired: continue` 之前
    ⇒ 第一条红；让 `require_same_store` 跳过过期项 ⇒ 第二条红。
    """
    start = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    appdb.write_session(env.app_db, env.alice, store=env.store_a, now=start, ttl=0)

    with pytest.raises(UsageError) as expired:
        appdb.current_session(env.app_db, store=env.store_b, now=start)
    assert "session expired" in str(expired.value)
    assert "不是同一个" not in str(expired.value)

    with pytest.raises(UsageError) as bound:
        appdb.require_same_store(env.app_db, env.store_b)
    assert "store" in str(bound.value)
    assert "alice" in str(bound.value)
