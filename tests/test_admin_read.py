"""管理视角的**只读能力**（子项目 0）：`mm-workspace --all` / `mm-account --list --status` /
`mm-audit` / `mm-quota` 的行为判据（spec `2026-11-04-sentidb-admin-read-surfaces.md` §5 的
A1–A13）。

## 这一组判据钉的是什么

* **A1 / A10：门是门**——`--all`（工作区与配额两个）**仅 admin**：user 跑 ⇒ **3** +
  消息含「权限」且**不含**「登录」。文案的两个方向都要断：只断"含权限"时，一个把门挂错
  位置（挂到 `--list` 上）的实现会让这条绿、A2 红，而排查时看到的是"看不到别人的区"，
  不是"门装反了"；
* **A2 / A3：两条命令的可见性差别是契约**——同一库、同一 admin，`--list` **看不到** bob 的
  `private` 区、`--all` **看得到**。A3 是 `P11a`（plan-2 的判据"别人的 private 区不出现在
  `--list`"）的守护者：把 `list_workspaces` 顺手放宽的实现让 `--list` 也列出来 ⇒ 红；
* **A4：`--status` 的五个读数各自可红**——`工作区数` / `今日次` / `本月次` / `今日字节` /
  `凭据`。每一列都由一次**只影响它**的操作推动，且**默认四列一个字不改**（今天没有别的
  用例挡这一格，见下面「为什么默认列要在这里钉」）；
* **A5：`工作区数` 只数当前库**——同一 owner 在两个 `store_id` 下各 1 个区 ⇒ 显示 **1**；
  漏 `store_id` 的实现显示 2，而"任务完成了一半"在别处看不出来；
* **A6：`mm-audit` 只读**（`D-59 ⑧`：读命令不写审计）——跑前后 `audit` 的行数 / `MAX(id)` /
  `sqlite_sequence` / 文件 mtime 四样全不变；
* **A7：`--limit` 三个边界**（`0` 只数不列 / `1` 恰好一行 / 大于总数 ⇒ 全部）——把
  `LIMIT 0` 当"不限"是这一格最容易犯的错，而夹具里 `--limit 50` 恰好也是"全部" ⇒
  **只有 `0` 这一格能抓它**；
* **A8：`who` 是快照**——删掉账号后它的历史行仍显示名字 + 「（已删）」；从 `principal` 表
  join 名字的实现会让那些行变空；
* **A9 / A11：`mm-quota` 按人过滤、阈值从 `config` 读**——未过滤 ⇒ 看到别人的用量；
  写死 500/10000 ⇒ 改 `config` 之后不反映。

## 为什么默认列要在这里钉

`tests/test_authz.py` 里两处 `mm-account --list` 只断"名字出现在输出里"，全仓**没有**用例
钉住 `id / name / role / created_at` 这个表头。于是"给 `--list` 无条件加上状态列"这种改动
不会让任何既有用例红——它只会让用户的脚本在某天默默错位。本文件把那个表头逐字钉住。

## 夹具

一个 `app.db`（alice=**admin**、bob=user、carol=user）+ 一个**真的**小多模型库（`head == 7`，
与 `tests/test_quota.py` / `tests/test_member.py` 同一份前置状态）。身份规则是"**恰好一个**
有效 session"，所以 `Env.login` 先把别人的凭据删掉再写自己的——那是生产行为
（`mm-login` 之后 `mm-logout --principal` 的清理），不是夹具在绕规则。

`mm-corpus-add` 这类**真出网**（`corpus._http_get`）的命令一条都不用：本文件测的是**读**，
不是抓取。字节账的读数直接往 `quota` 表种一行（spec §5 A4 明写这条口径）。
"""
from __future__ import annotations

import re

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

#: 32 位 hex 的 `user_id`（图那一侧的顶点身份）。
HOME = f"{1:032x}"
FOLLOWED = f"{2:032x}"
OTHER = f"{3:032x}"

DIM = 8
#: 夹具**恰好**提交这么多次（`mm-ws-add` 转申请那条判据要一个已知的 `head`）。
COMMITS = 7
#: 主库里**没有**的实体：`mm-ws-add` 走"转申请"（唯一会扣命令配额的分支）。
MISSING = 9999


# ---------------------------------------------------------------- 夹具


def _make_store(path):
    """一个真的小多模型库，`head` 钉成 `COMMITS`（7）。"""
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for src_id in (1001, 1002):
        text = f"正文 {src_id}"
        store.put(EntityKey("answer", src_id),
                  row={"author_id": FOLLOWED, "question_id": 3001, "body_text": text,
                       "voteup_count": 500, "comment_count": 0, "created_at": src_id},
                  vector=[float(value) for value in model.embed([text])[0]])
    for user_id, token in ((HOME, "home-alice"), (FOLLOWED, "followed"),
                           (OTHER, "other")):
        store.put_row(EntityKey("user", user_id),
                      {"url_token": token, "name": token, "headline": "",
                       "follower_count": 0, "answer_count": 1})
    store.put_edge("follow", HOME, FOLLOWED)
    store.put_edge("follow", HOME, OTHER)
    head = store.head
    store.close()
    assert head == COMMITS, f"夹具前提：head 必须是 {COMMITS} 次提交，实际 {head}"
    return path


class Env:
    """一个 `app.db`（alice=admin、bob=user、carol=user）+ 一个 `head == 7` 的语料库。"""

    def __init__(self, app_db, alice, bob, carol, store, cli) -> None:
        self.app_db = app_db
        self.alice = alice
        self.bob = bob
        self.carol = carol
        self.store = store
        self.cli = cli

    # ---- 身份 ----
    def login(self, principal_id: int, *, store=None, ttl: int | None = None):
        """**真的**建一份凭据：身份规则是"恰好一个有效 session"。"""
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        target = self.store if store is None else store
        return appdb.write_session(self.app_db, principal_id, store=target, ttl=ttl)

    def seed_session(self, principal_id: int, *, store=None, ttl: int | None = None):
        """写一份凭据、**不动别人的**（A4 的「过期」「登出」两格要"同时有别人的文件"）。"""
        target = self.store if store is None else store
        return appdb.write_session(self.app_db, principal_id, store=target, ttl=ttl)

    # ---- 四条只读表面 ----
    def workspace(self, *argv: str):
        return self.cli("mm-workspace", "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def account(self, *argv: str):
        return self.cli("mm-account", "--app-db", str(self.app_db), *argv)

    def audit(self, *argv: str):
        return self.cli("mm-audit", "--app-db", str(self.app_db), *argv)

    def quota(self, *argv: str):
        return self.cli("mm-quota", "--app-db", str(self.app_db), *argv)

    def ws_add(self, *argv: str):
        return self.cli("mm-ws-add", "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def query(self, *argv: str):
        return self.cli("mm-query", "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def relational(self, *argv: str, store=None):
        return self.cli("mm-relational", "--store",
                        str(self.store if store is None else store),
                        "--app-db", str(self.app_db), *argv)

    # ---- 库 ----
    def conn(self):
        return appdb.connect(self.app_db)

    def create(self, name: str) -> str:
        """建一个区并返回 `ws_id`（建不出来就直接让用例红，不在夹具里吞错）。"""
        code, out, err = self.workspace("--create", name)
        assert code == 0, (out, err)
        found = re.search(r"ws_[0-9a-f]{8}", out)
        assert found is not None, out
        return found.group(0)

    def seed_workspace(self, owner: int, name: str, store_id_value: str,
                       visibility: str = appdb.WORKSPACE_PRIVATE) -> str:
        """直插一行 `workspace`（A5 要"同一 owner、两个 store_id"那种库状态）。"""
        ws_id = appdb.new_workspace_id()
        connection = self.conn()
        try:
            connection.execute(
                "INSERT INTO workspace(ws_id, name, visibility, created_at, owner, store_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (ws_id, name, visibility, appdb._now_text(), owner, store_id_value))
            connection.commit()
        finally:
            connection.close()
        return ws_id

    def seed_quota(self, subject: int, book: str, day: str, *,
                   cmds: int = 0, byte_count: int = 0) -> None:
        """直插一行 `quota`（读判据不去真抓取：spec §5 A4 明写这条口径）。"""
        connection = self.conn()
        try:
            connection.execute(
                "INSERT OR REPLACE INTO quota(subject, book, day, used_cmds, used_bytes) "
                "VALUES (?, ?, ?, ?, ?)", (subject, book, day, cmds, byte_count))
            connection.commit()
        finally:
            connection.close()

    def seed_audit_kinds(self) -> None:
        """种三行不同 `target_kind` / 不同命令的审计（三个过滤各要被验一次）。"""
        connection = self.conn()
        try:
            for kind, command in (("user", "mm-workspace --create"),
                                  ("answer", "mm-corpus-add"),
                                  ("user", "mm-corpus-delete")):
                appdb.record_audit(connection, who="alice", principal_id=self.alice,
                                   cmd=command, target_kind=kind, target_src_id="1001",
                                   seq=None, affected_rows=1, note=None)
            connection.commit()
        finally:
            connection.close()

    def config(self, key: str, value: int | str) -> None:
        connection = self.conn()
        try:
            appdb.config_set(connection, key, value)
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


# ---------------------------------------------------------------- 小工具


def _cells(line: str) -> list[str]:
    """表格的一行 → 各格（`_table` 用**两格以上空白**分列）。

    不能用 `str.split()`：`凭据` 那一格的值是 `有效至 2026-…`，中间有一个空格。
    也不能按固定宽度切：宽度随最长的那一格漂。
    """
    return re.split(r"\s{2,}", line.strip())


def _header(out: str) -> list[str]:
    """输出表格的表头（第一行的列名）——按表头定位列，不按字面搜全文。"""
    return _cells(out.splitlines()[0])


def _row_with(out: str, needle: str) -> str:
    """取含 `needle` 的那**一行**数据（命中多行/零行都直接让用例红）。"""
    lines = [line for line in out.splitlines() if needle in line]
    assert len(lines) == 1, f"含 {needle!r} 的行应当只有一行：{lines!r}\n{out}"
    return lines[0]


# ---------------------------------------------------------------- T-1：`mm-workspace --all`


def test_a1_workspace_all_is_admin_only_and_the_refusal_names_the_permission(env):
    """**A1**：`--all` 仅 admin。bob（user）⇒ **3** + 「权限」+ **不是登录那一档**。

    两个方向都断（spec §5 A1 的原文要求）：只断"含权限"的话，一个**恒拒**的实现
    （把 `_require_admin` 挪到 `--list` 分支上）会让这条绿、A2 红——那时排查方向是
    "看不见别人的区"，而真实原因是"门装错了位置"。

    ⚠️ **spec 的「不含「登录」」不可字面满足**（见本文件顶上的口径说明与计划里的
    「实施中发现的问题」#1）：`_require_admin` 的既有文案是「这是**权限**，不是登录状态」，
    它**故意**把"权限"与"登录状态"这两个词并排说出来，所以字面上永远含「登录」。
    忠实形态是断**登录档的三个专有说法都不在**（`mm-login` / `还没有登录` /
    `session expired`）＋「不是登录状态」在（证明走的是权限那一档）。
    """
    env.login(env.bob)
    code, out, err = env.workspace("--all")
    assert code == 3, (out, err)
    assert "权限" in err, err
    assert "不是登录状态" in err, err
    for login_only in ("mm-login", "还没有登录", "session expired"):
        assert login_only not in err, f"这条拒绝落进了登录档（{login_only}）：{err}"
    # 消息点名的是**这条命令的这个模式**，不是 `mm-account`
    assert "mm-workspace" in err and "--all" in err, err


def test_a1_sister_a_workspace_all_refusal_is_not_the_login_error(env):
    """A1 的姊妹：**未登录**跑 `--all` ⇒ 3 但消息**不含**「权限」（那一步是"先登录"）。

    与上一条合起来才说得清"门在前面、角色在后面"：两条都退 3，用户要做的事不同。
    """
    code, out, err = env.workspace("--all")
    assert code == 3, (out, err)
    assert "mm-login" in err, err
    assert "权限" not in err, err


def test_a2_workspace_all_shows_another_owners_private_workspace_with_the_owner_name(env):
    """**A2**：admin 的 `--all` 能看到 bob 的 `private` 区，且**同一行**带着 owner 名字。

    红的样子：`--all` 复用 `list_workspaces`（漏 admin 分支）⇒ 那一行根本不出现。
    断言落在**同一行**：四样（`ws_id` / 名字 / `bob` / `private`）必须一起出现，
    否则"名字在别处出现过"会让一条错实现绿。
    """
    env.login(env.bob)
    bob_ws = env.create("bobs-secret")
    env.login(env.alice)
    code, out, err = env.workspace("--all")
    assert code == 0, (out, err)
    line = _row_with(out, bob_ws)
    assert "bobs-secret" in line and "bob" in line and "private" in line, line
    assert _header(out) == ["ws_id", "name", "owner", "visibility", "created_at", "规模"], out


def test_a3_workspace_all_widens_nothing_for_list(env):
    """**A3（P11a 的守护者）**：同一库、同一 admin，`--list` **看不到** bob 的 `private`，
    而 `--all` **看得到**。

    这是 spec §4 第 1 行的唯一机制守卫：把 `list_workspaces` 的 WHERE 放宽（或让 `--all`
    顺手改了 `--list`）⇒ `--list` 也列出 bob 的区 ⇒ 红。
    ⚠️ 断言取的是**两个不同命令的 stdout**：写成"两次都读 `--all` 的输出"就是恒真。
    """
    env.login(env.bob)
    bob_ws = env.create("bobs-secret")
    # 控制组：bob 把**另一个**区共享出来 ⇒ 它必须出现在 alice 的 `--list` 里
    # （否则"`--list` 什么都不列"也能让上面那条绿）
    bob_shared = env.create("bobs-shared")
    code, out, err = env.workspace("--share", bob_shared)
    assert code == 0, (out, err)

    env.login(env.alice)
    code, listed, err = env.workspace("--list")
    assert code == 0, (out, err)
    code, all_out, err = env.workspace("--all")
    assert code == 0, (out, err)

    assert bob_ws not in listed, f"P11a 被打破：--list 列出了别人的 private 区\n{listed}"
    assert bob_shared in listed, f"控制组失败：--list 应当列出 shared 给自己的区\n{listed}"
    assert bob_ws in all_out, f"--all 应当列出别人的 private 区\n{all_out}"
    assert bob_shared in all_out, all_out


def test_a3_sister_all_and_list_together_is_a_mode_error(env):
    """`--all` 与 `--list` 同给 ⇒ **3**（8 个模式互斥），且**不打印任何表**。

    让 `--list` 吞掉 `--all` 的实现退 0 —— 那时用户以为自己要的是"全部"，
    拿到的却是"能看到的"，而两次输出都长得像答案。
    """
    env.login(env.alice)
    code, out, err = env.workspace("--all", "--list")
    assert code == 3, (out, err)
    assert "只能选一个" in err, err
    assert "ws_id" not in out, out          # 没有表头 ⇒ 一张表都没打


def test_a12_workspace_all_takes_app_db_and_store_but_never_data_dir():
    """**A12**：`mm-workspace` 接受 `--store` 与 `--app-db`，**没有** `--data-dir`。

    注册表驱动（不写死名字）：`--all` 是 `mm-workspace` 的一个模式，参数表与命令共用一份，
    所以这条断的是"这条命令的库域没被搅乱"。
    """
    from sentidb import cli as cli_module

    subs = _subcommands(cli_module)
    options = _options(subs["mm-workspace"])
    assert {"--store", "--app-db", "--all"} <= options, options
    assert "--data-dir" not in options, options


def _subcommands(cli_module) -> dict:
    import argparse

    for action in cli_module._build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("parser 里没有子命令注册表")


def _options(parser) -> set[str]:
    out: set[str] = set()
    for action in parser._actions:
        out |= set(action.option_strings)
    return out


def test_a12b_all_workspaces_scale_matches_list_scale(env):
    """规模与 `--list` **同口径**：两边都读成员集，`COUNT(*)` 会在移出后分叉。

    夹具直插两行 `member`（`op='add'` 然后 `op='remove'`）：`COUNT(*)` 得 2、成员集得 0。
    """
    env.login(env.alice)
    ws_id = env.create("sized")
    connection = env.conn()
    try:
        connection.execute(
            "INSERT INTO member(ws_id, kind, src_id, at_seq, op, m_id) "
            "VALUES (?, 'answer', '1001', 1, 'add', 1)", (ws_id,))
        connection.execute(
            "INSERT INTO member(ws_id, kind, src_id, at_seq, op, m_id) "
            "VALUES (?, 'answer', '1001', 2, 'remove', 2)", (ws_id,))
        connection.commit()
    finally:
        connection.close()
    code, listed, err = env.workspace("--list")
    assert code == 0, (listed, err)
    code, all_out, err = env.workspace("--all")
    assert code == 0, (all_out, err)
    listed_row = _row_with(listed, ws_id)
    all_row = _row_with(all_out, ws_id)
    # 列序不同（--list: ws_id name owner visibility 当前 规模 / --all: … created_at 规模），
    # 所以取最后一段比较：两条命令的"规模"必须是同一个数
    assert listed_row.split()[-1] == all_row.split()[-1] == "0", (listed_row, all_row)


# ---------------------------------------------------------------- T-2：`mm-account --list --status`


def _other_day_in_month(day: str) -> str:
    """同月的**另一天**——`本月次 ≠ 今日次` 只能跨日造出来（同日夹具里两列永远同值）。"""
    first = day[:8] + "01"
    assert first != day, f"今天就是 1 号，换一天造：{day}"
    return first


def _status_row(env, principal_id: int) -> dict:
    """跑一次 `--list --status`，把 id == `principal_id` 那一行按表头读成 dict。"""
    code, out, err = env.account("--list", "--status")
    assert code == 0, (out, err)
    header = _header(out)
    for line in out.splitlines()[1:]:
        cells = _cells(line)
        if cells and cells[0] == str(principal_id):
            assert len(cells) == len(header), (header, cells, out)
            return dict(zip(header, cells))
    raise AssertionError(f"没有 id={principal_id} 那一行：\n{out}")


def test_a4_account_status_is_opt_in_and_the_default_columns_are_unchanged(env):
    """**A4-默认 / A4-追加**：`--list` 的表头**恰好四列**；`--list --status` 是四列 + **状态** + 五列。

    默认四列今天**没有别的用例钉住**（计划 T-2 的 `④`）：把状态列无条件加上的改动不会让
    任何既有用例红，只会让按列位置读这张表的人在某天默默错位。

    ⚠️ 2026-11-17 的 `3e356ea`（管理屏重做，修 N-10「账号状态看不见」）在**第 4 列**
    插了一个 `状态`（`active` / `disabled`），把这张表从 9 列变成 10 列——**当时没同步这里**，
    于是这条从那天起就红着。现在按新契约钉住：默认仍是四列（状态是 opt-in 的），
    `--status` 是 10 列且 `状态` 紧跟 `role`。**钉住列序是对的**（防悄悄改序），
    但不能钉在过去。
    """
    env.login(env.alice)
    code, out, err = env.account("--list")
    assert code == 0, (out, err)
    assert _header(out) == ["id", "name", "role", "created_at"], out
    for absent in ("工作区数", "今日次", "本月次", "今日字节", "凭据", "状态"):
        assert absent not in out, out

    code, out, err = env.account("--list", "--status")
    assert code == 0, (out, err)
    assert _header(out) == ["id", "name", "role", "状态", "created_at", "工作区数",
                            "今日次", "本月次", "今日字节", "凭据"], out
    assert "凭据" in out, out
    # 措辞是硬的：状态列叫「凭据」不叫「在线」。那个词只许出现**一次**，而且必须是否定句
    # （"不是「在线」"）——否则它就是被当成列名/状态用了。
    assert out.count("在线") == 1 and "不是「在线」" in out, out


def test_a4_status_alone_is_a_usage_error(env):
    """`--status` 是 `--list` 的附加开关：单独给 ⇒ **3**（不是"什么都没列"的 0）。"""
    env.login(env.alice)
    code, out, err = env.account("--status")
    assert code == 3, (out, err)
    assert "--list" in err and "--status" in err, err
    assert "id" not in out


def test_a4_status_is_admin_only(env):
    """状态列也**仅 admin**：bob 跑 `--list --status` ⇒ 3 + 「权限」，且不输出表。"""
    env.login(env.bob)
    code, out, err = env.account("--list", "--status")
    assert code == 3, (out, err)
    assert "权限" in err, err
    assert "工作区数" not in out, out


def test_a4_workspace_count_moves_alone(env):
    """**A4-① 工作区数**：建 1 个区 ⇒ 那一格 `0 → 1`，另外三列**不变**。"""
    env.login(env.alice)
    before = _status_row(env, env.alice)
    assert before["工作区数"] == "0", before
    env.create("only-one")
    after = _status_row(env, env.alice)
    assert after["工作区数"] == "1", after
    for column in ("今日次", "本月次", "今日字节"):
        assert after[column] == before[column] == "0", (before, after)


def test_a4_today_count_moves_alone(env):
    """**A4-② 今日次**：`mm-ws-add` 转申请（主库无）⇒ 扣一次命令配额 ⇒ `+1`，字节不变。

    这条同时钉住"命令账与字节账是两本账"：转申请**没有**抓取 ⇒ 字节账一个字节都不该动。
    """
    env.login(env.bob)
    # 转申请要有目标区：`--create` 不自动切过去，所以这里显式给 `--workspace`（覆盖，不改表）
    bob_ws = env.create("bobs-quota")
    code, out, err = env.ws_add("answer", str(MISSING), "--workspace", bob_ws)
    assert code == 0, (out, err)
    assert "已提交申请" in out, out
    env.login(env.alice)
    row = _status_row(env, env.bob)
    assert row["今日次"] == "1", row
    assert row["今日字节"] == "0", row


def test_a4_byte_count_is_its_own_book(env):
    """**A4-③ 今日字节**：直插一行 `quota(book='bytes')` ⇒ 变正数，`今日次` 不动。

    ⚠️ **不用 `mm-corpus-add` 造字节**（spec §5 A4）：那是真出网（`corpus._http_get`）的
    命令，读命令的判据不该依赖网络。本条测的是**读**，不是记账。
    """
    env.login(env.alice)
    env.seed_quota(env.bob, appdb.QUOTA_BOOK_BYTES, appdb.business_day(), byte_count=1234)
    row = _status_row(env, env.bob)
    assert row["今日字节"] == "1234", row
    assert row["今日次"] == "0" and row["本月次"] == "0", row


def test_a4_month_count_is_not_the_today_count(env):
    """**A4-④ 本月次 ≠ 今日次**：种一行**本月另一天**的命令账 ⇒ 今日 0、本月 5。

    ⚠️ **这条只能用跨日造**：同一天里"申请一次"会让两列**一起** +1 ⇒ 用同日读数写
    "本月次复述今日次"这条变异是**恒真**的（测不出来）。
    """
    day = appdb.business_day()
    env.login(env.alice)
    env.seed_quota(env.bob, appdb.QUOTA_BOOK_CMD, _other_day_in_month(day), cmds=5)
    row = _status_row(env, env.bob)
    assert row["今日次"] == "0", row
    assert row["本月次"] == "5", row


def test_a4_credential_column_reads_the_session_file_and_its_expiry(env):
    """**A4-⑤ 凭据（正 / 负 / 过期三个读数）**。

    * 执行者那一格是 `有效至 <ISO>`，那个 ISO **逐字等于** session 文件里的 `expires_at`；
    * 从没登录过的 principal ⇒ `—`；
    * 文件**在**但**过期** ⇒ `—`（只断 `is_file()` 的实现在这一格红）。

    ⚠️ 结构性限制（计划 `②`）：`current_session` 要求**恰好一个**有效 session ⇒ 账号列表里
    **最多只有执行者自己**那一行能是「有效至」。「同时有第二份有效凭据」时命令层连身份都
    确定不了（3），所以那一格**不可能**观测到。
    """
    session = env.login(env.alice)
    row = _status_row(env, env.alice)
    assert row["凭据"] == f"有效至 {session.expires_at.isoformat()}", row
    on_disk = appdb.read_session(env.app_db, env.alice, store=env.store)
    assert row["凭据"] == f"有效至 {on_disk.expires_at.isoformat()}", row

    for other in (env.bob, env.carol):
        assert _status_row(env, other)["凭据"] == "—"

    env.seed_session(env.carol, ttl=0)          # 文件在、但已过期
    assert appdb.session_path(env.app_db, env.carol).is_file()
    assert _status_row(env, env.carol)["凭据"] == "—"


def test_a4_logout_clears_the_credential_column(env):
    """**A4-⑤ 登出**：真的 `mm-logout --principal bob` 之后，bob 那一格是 `—`。

    「之前」由**凭据本身**给：`read_session` 读得通证明它当时是一份**有效**凭据（否则
    "变 —"可能只是它从来就不在）。执行者 alice 不受影响。
    """
    env.login(env.alice)
    env.seed_session(env.bob)
    assert appdb.read_session(env.app_db, env.bob, store=env.store).principal_id == env.bob

    code, out, err = env.cli("mm-logout", "--app-db", str(env.app_db), "--principal", "bob")
    assert code == 0, (out, err)
    assert not appdb.session_path(env.app_db, env.bob).is_file()

    assert _status_row(env, env.bob)["凭据"] == "—"
    assert _status_row(env, env.alice)["凭据"].startswith("有效至 ")


def test_a5_workspace_count_is_scoped_to_the_current_store(env, tmp_path):
    """**A5**：`工作区数` 只数**当前库**——同一人在两个 `store_id` 下各 1 个区 ⇒ 显示 **1**。

    红的样子：漏 `store_id` ⇒ `count_workspaces` 跨库混算 ⇒ 显示 2，而"这个账号到底有几个
    区"这个读数在别处看不出来。
    """
    env.login(env.alice)
    here = appdb.store_id(env.store)
    elsewhere = appdb.store_id(tmp_path / "another-store")
    assert here != elsewhere
    env.seed_workspace(env.bob, "bob-here", here)
    env.seed_workspace(env.bob, "bob-elsewhere", elsewhere)
    row = _status_row(env, env.bob)
    assert row["工作区数"] == "1", row


def test_a12_account_status_takes_app_db_and_no_data_dir():
    """**A12**：`mm-account` 接受 `--app-db` / `--status`，**没有** `--store` / `--data-dir`。

    没有 `--store` 是**有意的**（spec §2 表格）：`工作区数` 的"当前库"从**会话**里取。
    """
    from sentidb import cli as cli_module

    options = _options(_subcommands(cli_module)["mm-account"])
    assert {"--app-db", "--list", "--status"} <= options, options
    assert "--data-dir" not in options and "--store" not in options, options


# ---------------------------------------------------------------- T-3：`mm-audit`


def _audit_rows(out: str) -> list[str]:
    """`mm-audit` 输出里的**数据行**（去掉表头与 `#` 汇总行）。"""
    return [line for line in out.splitlines()[1:]
            if line.strip() and not line.startswith("#")]


def _audit_summary(out: str) -> str:
    summary = [line for line in out.splitlines() if line.startswith("#")]
    assert len(summary) == 1, out
    return summary[0]


def _seed_audit(env, rows: int = 3) -> None:
    """直插 `rows` 行审计（`mm-audit` 是被测对象；夹具不为它先跑别的命令）。"""
    connection = env.conn()
    try:
        for index in range(rows):
            appdb.record_audit(
                connection, who="alice", principal_id=env.alice,
                cmd=f"mm-seed --{index}", target_kind="answer",
                target_src_id=str(1001 + index), seq=None, affected_rows=1,
                note=None)
        connection.commit()
    finally:
        connection.close()


def _audit_fingerprint(env) -> dict:
    """`audit` 的**四样**读数：行数 / MAX(id) / `sqlite_sequence` / 文件 mtime。"""
    connection = env.conn()
    try:
        rows = int(connection.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
        top = connection.execute("SELECT MAX(id) FROM audit").fetchone()[0]
        sequence = connection.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'audit'").fetchone()
    finally:
        connection.close()
    return {"rows": rows, "max_id": top,
            "sequence": None if sequence is None else int(sequence[0]),
            "mtime_ns": env.app_db.stat().st_mtime_ns,
            "head": _store_head(env.store)}


def _store_head(path) -> int:
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(path)
    try:
        return int(store.head)
    finally:
        store.close()


def test_a6_mm_audit_is_read_only(env):
    """**A6**：`mm-audit` **不写审计**——跑前后 `audit` 的行数 / `MAX(id)` / `sqlite_sequence` /
    文件 mtime / 语料库 head **五样全不变**。

    红的样子：把"我查过审计"也记一笔（`D-59 ⑧`：读命令不写审计）⇒ 行数 +1 ⇒ 红。
    这条也是 `D-59 ⑧` 的守护者。
    """
    env.login(env.alice)
    _seed_audit(env, 3)
    before = _audit_fingerprint(env)
    code, out, err = env.audit()
    assert code == 0, (out, err)
    after = _audit_fingerprint(env)
    assert after == before, f"mm-audit 改了库：{before} → {after}"


def test_a7_mm_audit_limit_boundaries(env):
    """**A7**：`--limit` 的三个边界 + 负数。

    * `0` ⇒ **一行数据都没有**，汇总行说"共 3 行"（把 `LIMIT 0` 当"不限"⇒ 列全部 ⇒ 红）；
    * `1` ⇒ 恰好 1 行，且是 `id` 最大的那一行；
    * `999`（> 总行数）⇒ 3 行、退 0、不报错；
    * `-1` ⇒ **3**（负数不是"不限"）。

    ⚠️ 夹具只有 3 行 ⇒ 默认的 `--limit 50` 也是"全部" ⇒ **只有 `0` 这一格能抓"当不限"**。
    """
    env.login(env.alice)
    _seed_audit(env, 3)

    code, out, err = env.audit("--limit", "0")
    assert code == 0, (out, err)
    assert _audit_rows(out) == [], out
    assert "共 3 行" in _audit_summary(out) and "显示 0 行" in _audit_summary(out), out

    code, out, err = env.audit("--limit", "1")
    assert code == 0, (out, err)
    rows = _audit_rows(out)
    assert len(rows) == 1, rows
    assert _cells(rows[0])[0] == "3", rows          # id 最大的那一行（最新）

    code, out, err = env.audit("--limit", "999")
    assert code == 0, (out, err)
    assert len(_audit_rows(out)) == 3, out

    code, out, err = env.audit("--limit", "-1")
    assert code == 3, (out, err)
    assert "--limit" in err, err


def test_a7b_mm_audit_is_newest_first(env):
    """排序 `id DESC`：三个数据行的 id 从上到下**严格递减**。"""
    env.login(env.alice)
    _seed_audit(env, 3)
    code, out, err = env.audit()
    assert code == 0, (out, err)
    ids = [int(_cells(line)[0]) for line in _audit_rows(out)]
    assert ids == sorted(ids, reverse=True) and len(ids) == 3, ids


def test_a8_mm_audit_who_is_a_snapshot_that_survives_the_account(env):
    """**A8**：删掉 bob 之后，他的历史审计行**仍在**、`who` 是 `bob（已删）`。

    两件事两个断言：① 名字还在（后缀「（已删）」）；② 机制读数（`principal_id IS NULL` 且
    `principal_deleted = 1`）。只断 ① 的话，"名字从别处 join 出来"与"快照"分不开。
    """
    env.login(env.bob)
    env.create("bobs-audit")
    env.login(env.alice)
    code, out, err = env.account("--remove", "bob")
    assert code == 0, (out, err)

    code, out, err = env.audit("--who", "bob")
    assert code == 0, (out, err)
    rows = _audit_rows(out)
    assert len(rows) == 1, rows
    cells = _cells(rows[0])
    assert cells[2] == "bob（已删）", cells
    assert cells[3] == "mm-workspace --create", cells

    connection = env.conn()
    try:
        row = connection.execute(
            "SELECT who, principal_id, principal_deleted FROM audit "
            "WHERE cmd = 'mm-workspace --create'").fetchone()
    finally:
        connection.close()
    assert row is not None
    assert row["who"] == "bob" and row["principal_id"] is None, dict(row)
    assert int(row["principal_deleted"]) == 1, dict(row)


def test_a7c_mm_audit_filters_are_three(env):
    """三个过滤各自生效；且 `--cmd` 的前缀**不把 `%` 当通配符**。

    最后一格是 `LIKE ? || '%%'` 与 `substr(...) = ?` 的差别：`--cmd 'mm-%'` 在 LIKE 实现下
    会匹配全部行，而"前缀就是前缀"应当一行都不匹配。
    """
    env.login(env.alice)
    env.seed_audit_kinds()
    code, out, err = env.audit("--kind", "user")
    assert code == 0, (out, err)
    assert [line for line in _audit_rows(out)] and all(
        "user" in line for line in _audit_rows(out)), out

    code, out, err = env.audit("--cmd", "mm-workspace --cr")
    assert code == 0, (out, err)
    for line in _audit_rows(out):
        assert "mm-workspace --create" in line, out

    code, out, err = env.audit("--cmd", "mm-%")
    assert code == 0, (out, err)
    assert _audit_rows(out) == [], f"前缀被当成通配符了：{out}"

    code, out, err = env.audit("--who", "alice")
    assert code == 0, (out, err)
    for line in _audit_rows(out):
        assert "alice" in _cells(line)[2], out


def test_a1_sister_audit_is_admin_only(env):
    """审计的**权限门**：bob 跑 `mm-audit` ⇒ **3** + 「权限」+ 不含登录档的三个说法。

    红的样子：无门 ⇒ 普通用户读到**全库**的操作历史（越权读）。
    """
    env.login(env.bob)
    code, out, err = env.audit()
    assert code == 3, (out, err)
    assert "权限" in err, err
    for login_only in ("mm-login", "还没有登录", "session expired"):
        assert login_only not in err, err
    assert "id" not in out, out


def test_a12_mm_audit_takes_app_db_and_nothing_else():
    """**A12**：`mm-audit` 接受 `--app-db` + 三个过滤 + `--limit`；**没有** `--store` /
    `--data-dir` / `--embedding`（审计行不按库分，也不读向量）。"""
    from sentidb import cli as cli_module

    options = _options(_subcommands(cli_module)["mm-audit"])
    # T-20：--json 是统一的机器形态开关；--store / --data-dir 仍然不许有。
    expected = {"-h", "--help", "--app-db", "--limit", "--who", "--cmd", "--kind",
                "--json"}
    assert options == expected, options
    assert not options & {"--store", "--data-dir", "--embedding"}, options


# ---------------------------------------------------------------- T-4：`mm-quota`


def test_a9_mm_quota_shows_only_your_own_rows(env):
    """**A9**：bob 只看到 bob 的行——carol 那个**独特数字**与她的名字都不出现。

    ⚠️ 断言取的是"carol 那一行的**数**"（4321）：只断名字会被"表头恰好有 carol"这类巧合
    骗过，也挡不住"过滤掉了名字、没过滤行"的实现。
    """
    day = appdb.business_day()
    env.seed_quota(env.bob, appdb.QUOTA_BOOK_CMD, day, cmds=7)
    env.seed_quota(env.carol, appdb.QUOTA_BOOK_CMD, day, cmds=4321)
    env.login(env.bob)
    code, out, err = env.quota()
    assert code == 0, (out, err)
    assert "4321" not in out, out
    assert "carol" not in out, out
    assert "bob" in out, out
    assert "今日次 7/500" in out, out            # 自己的数、阈值从 config（缺省 500）


def test_a9_sister_admin_default_is_own_rows_too(env):
    """admin **默认**（不给 `--all`）也只看到自己的行：`--all` 是 opt-in，不是默认。"""
    day = appdb.business_day()
    env.seed_quota(env.bob, appdb.QUOTA_BOOK_CMD, day, cmds=4321)
    env.login(env.alice)
    code, out, err = env.quota()
    assert code == 0, (out, err)
    assert "4321" not in out, out
    assert "今日次 0/500" in out, out


def test_a10_mm_quota_all_and_principal_are_admin_only(env):
    """**A10**：非 admin 的 `--all` / `--principal` ⇒ **3** + 「权限」，且不输出表。

    红的样子：无门 ⇒ 普通用户看到全库用量（`quota` 里就是"谁用了多少"）——**越权读**。
    """
    env.login(env.bob)
    for argv in (("--all",), ("--principal", "carol")):
        code, out, err = env.quota(*argv)
        assert code == 3, (argv, out, err)
        assert "权限" in err, err
        assert "used_cmds" not in out and "who" not in out, out


def test_a10_sister_mm_quota_default_works_for_a_plain_user(env):
    """`mm-quota` 的默认模式**对普通用户开放**（spec §2 的最后一段：那是他最需要的数字）。"""
    env.login(env.bob)
    code, out, err = env.quota()
    assert code == 0, (out, err)
    assert "今日次 0/500" in out, out


def test_a11_mm_quota_thresholds_come_from_config(env):
    """**A11**：阈值**从 `config` 读**，改完立刻反映（两次独立调用）。

    ⚠️ 断言取 `config` 里的**新值**（`/7`、`/9`）并断言旧值 `500` **不再出现**：
    只断"含 500"的正向断言在"默认恰好也是 500"时是**恒真**的。
    """
    day = appdb.business_day()
    env.seed_quota(env.bob, appdb.QUOTA_BOOK_CMD, day, cmds=3)
    env.login(env.bob)
    code, out, err = env.quota()
    assert code == 0, (out, err)
    assert "今日次 3/500" in out and "本月 3/10000" in out, out

    env.config(appdb.CONFIG_QUOTA_CMD_PER_DAY, 7)
    env.config(appdb.CONFIG_QUOTA_CMD_PER_MONTH, 9)
    code, out, err = env.quota()
    assert code == 0, (out, err)
    assert "今日次 3/7" in out, out
    assert "本月 3/9" in out, out
    assert "500" not in out and "10000" not in out, out


def _quota_row(out: str, book: str) -> str:
    """按 `book` 那一格取 `mm-quota` 的数据行（不能按字面搜 `cmd`：表头里 `used_cmds` 也含它）。"""
    rows = [line for line in out.splitlines()[1:]
            if line.strip() and not line.startswith("#") and _cells(line)[1] == book]
    assert len(rows) == 1, f"book={book!r} 的行应当只有一行：{rows!r}\n{out}"
    return rows[0]


def test_a4s_rows_carry_both_books(env):
    """行内容来自 `quota` 那一行：`book` / `day` / 两个数都对（两本账不串）。"""
    day = appdb.business_day()
    env.seed_quota(env.bob, appdb.QUOTA_BOOK_CMD, day, cmds=2)
    env.seed_quota(env.bob, appdb.QUOTA_BOOK_BYTES, day, byte_count=1234)
    env.login(env.bob)
    code, out, err = env.quota()
    assert code == 0, (out, err)
    cmd_row = _quota_row(out, "cmd")
    bytes_row = _quota_row(out, "bytes")
    assert _cells(cmd_row)[1:5] == ["cmd", day, "2", "0"], cmd_row
    assert _cells(bytes_row)[1:5] == ["bytes", day, "0", "1234"], bytes_row


def test_mm_quota_all_prints_one_summary_per_principal(env):
    """`--all` 的汇总**每人一行**（阈值是每人的，不把 N 个人加到一个分母下）。"""
    day = appdb.business_day()
    env.seed_quota(env.bob, appdb.QUOTA_BOOK_CMD, day, cmds=4)
    env.seed_quota(env.carol, appdb.QUOTA_BOOK_CMD, day, cmds=6)
    env.login(env.alice)
    code, out, err = env.quota("--all")
    assert code == 0, (out, err)
    summaries = [line for line in out.splitlines() if line.startswith("#")]
    # alice / bob / carol 三人各一行（alice 没有明细行，但她的额度也要显示）
    assert len(summaries) == 3, summaries
    bob_line = [line for line in summaries if "bob" in line]
    assert len(bob_line) == 1 and "今日次 4/500" in bob_line[0], summaries
    carol_line = [line for line in summaries if "carol" in line]
    assert len(carol_line) == 1 and "今日次 6/500" in carol_line[0], summaries


def test_mm_quota_all_and_principal_together_is_a_usage_error(env):
    """`--all` 与 `--principal` 同给 ⇒ **3**（挑一个优先级静默执行 = 让用户以为做了两件事）。"""
    env.login(env.alice)
    code, out, err = env.quota("--all", "--principal", "bob")
    assert code == 3, (out, err)
    assert "只能选一个" in err, err
    assert "who" not in out, out


def test_a12_mm_quota_takes_app_db_and_no_store():
    """**A12**：`mm-quota` 只有 `--app-db` / `--all` / `--principal`；**没有** `--store`。

    `quota` 表没有 `store_id` 列（"这个人用了多少次"与库无关）⇒ 挂 `--store` 就是
    "一个没人读的参数"——spec §6.1 点名的那个洞。
    """
    from sentidb import cli as cli_module

    options = _options(_subcommands(cli_module)["mm-quota"])
    # T-20：--json 是治理面统一的机器形态开关（不是 --store，那个仍然不许有）。
    assert options == {"-h", "--help", "--app-db", "--all", "--principal",
                       "--json"}, options
    assert not options & {"--store", "--data-dir", "--embedding"}, options


# ---------------------------------------------------------------- T-5：`mm-workspace --members`


def _member_cells(out: str) -> list[list[str]]:
    """`--members` 输出的数据行（按格切开；表头与 `#` 汇总行不算）。"""
    return [_cells(line) for line in out.splitlines()[1:]
            if line.strip() and not line.startswith("#")]


def _result_ids(out: str) -> list[str]:
    """`mm-query` 结果行的 `src_id`（输出形如 `分数\\tsrc_id\\t正文`）。"""
    return [match.group(1) for line in out.splitlines()
            if (match := re.match(r"^[-0-9.]+\t(\S+)\t", line)) is not None]


def _seed_member(env, ws_id: str, kind: str, src_id: str, op: str, at_seq: int) -> None:
    """直插一行 `member`（**精确控制 `at_seq`**：折叠判据只能这样造）。"""
    connection = env.conn()
    try:
        connection.execute(
            "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, ?, ?, ?, ?)",
            (ws_id, kind, src_id, op, at_seq))
        connection.commit()
    finally:
        connection.close()


def test_a14_members_permission_owner_shared_admin_and_the_refusal(env):
    """**A14**：owner ⇒ 0；收到 `shared` 的人 ⇒ 0；admin ⇒ 0；两者都不是 ⇒ **3** +「没有共享给你」。

    红的样子：拿 `--list` 的过滤当权限门 ⇒ 别人的 `private` 区返回**空表 + 退 0**，
    与"这个区是空的"分不开（A17 的空区也是 0）。所以那条拒绝的断言里还要断
    **stdout 一张表都没有**。
    """
    env.login(env.bob)
    bob_ws = env.create("bobs-members")
    _seed_member(env, bob_ws, "answer", "1001", "add", 1)

    code, out, err = env.workspace("--members", bob_ws)
    assert code == 0, (out, err)
    assert [cells[:2] for cells in _member_cells(out)] == [["answer", "1001"]], out

    # 非 owner、也非 admin ⇒ 3 + 「没有共享给你」，且**没有表**
    env.login(env.carol)
    code, out, err = env.workspace("--members", bob_ws)
    assert code == 3, (out, err)
    assert "没有共享给你" in err, err
    assert "answer" not in out and "src_id" not in out, out

    # 共享出去之后 ⇒ carol 能看
    env.login(env.bob)
    assert env.workspace("--share", bob_ws)[0] == 0
    env.login(env.carol)
    code, out, err = env.workspace("--members", bob_ws)
    assert code == 0, (out, err)
    assert [cells[:2] for cells in _member_cells(out)] == [["answer", "1001"]], out

    # admin 全见（那一格只在 `require_workspace_readable` 里）
    env.login(env.alice)
    code, out, err = env.workspace("--members", bob_ws)
    assert code == 0, (out, err)
    assert [cells[:2] for cells in _member_cells(out)] == [["answer", "1001"]], out


def test_a15_members_fold_last_op_wins(env):
    """**A15**：`add → remove → add` ⇒ **只出现一次**（`加入于 at_seq` 是最后那次）；
    `add → remove` ⇒ **不出现**。

    红的样子：直接 `SELECT … FROM member` 不折叠 ⇒ 出现两次 / 残留 ⇒ 红。
    """
    env.login(env.alice)
    ws_id = env.create("folded")
    for at_seq, op in ((1, "add"), (2, "remove"), (3, "add")):
        _seed_member(env, ws_id, "answer", "1001", op, at_seq)
    _seed_member(env, ws_id, "answer", "1002", "add", 1)
    _seed_member(env, ws_id, "answer", "1002", "remove", 2)

    code, out, err = env.workspace("--members", ws_id)
    assert code == 0, (out, err)
    cells = _member_cells(out)
    assert [row[:2] for row in cells] == [["answer", "1001"]], out
    assert cells[0][2] == "3", cells          # 加入于 = 最后一条 add 的 at_seq
    assert "共 1 个成员" in out, out


def test_a16_members_mark_tombstones_instead_of_hiding_them(env):
    """**A16**：语料侧删掉成员实体 ⇒ 列表里**仍在**、状态「已删/墓碑」；查询里看不到它。

    红的样子：用"库里有活行"把它过滤掉 ⇒ 用户得到"加了它、查询看不见、列表里也没有"。
    正控制：同区的活成员显示「活」（状态列写死一个值就红）。
    """
    env.login(env.alice)
    ws_id = env.create("tombstoned")
    _seed_member(env, ws_id, "answer", "1001", "add", 1)
    _seed_member(env, ws_id, "answer", "1002", "add", 1)

    from sentidb.multimodel import MultiModelStore
    from sentidb.identity import EntityKey

    store = MultiModelStore(env.store)
    try:
        store.delete_many([EntityKey("answer", 1001)])
    finally:
        store.close()

    code, out, err = env.workspace("--members", ws_id)
    assert code == 0, (out, err)
    cells = {row[1]: row for row in _member_cells(out)}
    assert "1001" in cells, f"墓碑成员从列表里消失了（应当仍在、并标「已删/墓碑」）：{cells}"
    assert cells["1001"][3] == "已删/墓碑", cells
    assert "1002" in cells and cells["1002"][3] == "活", cells

    # 同一时刻查询里也看不到它（墓碑在查询路径上立即生效）；正控制：1002 还在
    code, out, err = env.query("--workspace", ws_id,
                               'FIND answer FOLLOWING "home-alice" SIMILAR "地震"')
    assert code == 0, (out, err)
    found = _result_ids(out)
    assert "1002" in found, (found, out)
    assert "1001" not in found, f"墓碑实体出现在查询结果里：{found}"


def test_a17_members_of_an_empty_workspace_is_zero_not_an_error(env):
    """**A17**：空区 ⇒ **0** + 表头 + 一行「这个区还没有成员」（不是 1、不是 3）。"""
    env.login(env.alice)
    ws_id = env.create("empty-one")
    code, out, err = env.workspace("--members", ws_id)
    assert code == 0, (out, err)
    assert _header(out) == ["kind", "src_id", "加入于 at_seq", "在库里的状态"], out
    assert "这个区还没有成员" in out, out
    assert _member_cells(out) == [], out


def test_a14b_members_main_and_a_missing_ws_id_are_refusals(env):
    """`--members main` ⇒ 3 且点名**主工作区**；`--members <不存在的 id>` ⇒ 3（**拒绝 ≠ 空集**）。"""
    env.login(env.alice)
    code, out, err = env.workspace("--members", "main")
    assert code == 3, (out, err)
    assert "主工作区" in err, err

    code, out, err = env.workspace("--members", "ws_00000000")
    assert code == 3, (out, err)
    assert "src_id" not in out, out


def test_a12b_members_takes_store_and_app_db():
    """**A12 的第五条**：`--members` 走 `--store`（读语料判墓碑）与 `--app-db`（成员行）。"""
    from sentidb import cli as cli_module

    options = _options(_subcommands(cli_module)["mm-workspace"])
    assert {"--members", "--store", "--app-db"} <= options, options


# ---------------------------------------------------------------- T-6：`mm-relational`


def _make_relational_store(path):
    """一个专供 `mm-relational` 的小库：作者 / 赞数 / 时间都可控（A20–A24 要精确读数）。

    答案：1001(followed,99) / 1002(followed,100) / 1003(other,101) / 1004(other,50) /
    1005(third,500)。`--min-voteup 100` 的边界正好落在 1002 上；`--author followed` 恰好 2 条。
    """
    import json

    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for user_id, token in ((HOME, "home-alice"), (FOLLOWED, "followed"),
                           (OTHER, "other")):
        store.put_row(EntityKey("user", user_id),
                      {"url_token": token, "name": token, "headline": "",
                       "follower_count": 0, "answer_count": 1})
    for src_id, author, voteup, created in ((1001, "followed", 99, 11),
                                            (1002, "followed", 100, 22),
                                            (1003, "other", 101, 33),
                                            (1004, "other", 50, 44),
                                            (1005, "third", 500, 55)):
        text = f"正文 {src_id}"
        store.put(EntityKey("answer", src_id),
                  row={"author_id": author, "question_id": 3001, "body_text": text,
                       "voteup_count": voteup, "comment_count": 0,
                       "created_at": created},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()
    return path


@pytest.fixture
def rel_env(tmp_path, cli) -> Env:
    """`mm-relational` 专用的夹具（5 条答案、作者与赞数可控）。"""
    app_db = tmp_path / "relapp" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    connection = appdb.connect(app_db)
    try:
        bob = appdb.create_principal(connection, "bob", "pw-bob")
        carol = appdb.create_principal(connection, "carol", "pw-carol")
        connection.commit()
    finally:
        connection.close()
    store = _make_relational_store(tmp_path / "relstore")
    return Env(app_db=app_db, alice=alice, bob=bob, carol=carol, store=store, cli=cli)


def _rel_rows(out: str) -> list[list[str]]:
    """`mm-relational` 的**数据行**（去掉表头与 `#` 计数行）。"""
    return [_cells(line) for line in out.splitlines()[1:]
            if line.strip() and not line.startswith("#")]


def _rel_ids(out: str) -> list[str]:
    return [row[0] for row in _rel_rows(out)]


def test_a18_single_row_prints_every_column(rel_env):
    """**A18-活行**：`--id 1001` ⇒ **0**，表头是这个 kind 的**全部列**，值也对。

    ⚠️ 期望的表头**从库自己读**（`columns_of`），不写死一份：装载器的 schema 比
    `DEFAULT_SCHEMA` 宽（`body_html` / `excerpt` / `updated_at` …），写死一份会让这条判据
    变成"钉住某个 schema 的副本"。
    """
    from sentidb.multimodel import MultiModelStore

    rel_env.login(rel_env.alice)
    code, out, err = rel_env.relational("--kind", "answer", "--id", "1001")
    assert code == 0, (out, err)
    store = MultiModelStore(rel_env.store)
    try:
        expected = list(store.columns_of("answer"))
    finally:
        store.close()
    assert _header(out) == expected, out
    cells = _cells(out.splitlines()[1])
    assert cells[0] == "1001" and cells[1] == "followed", cells
    assert cells[expected.index("body_text")] == "正文 1001", cells
    assert cells[expected.index("voteup_count")] == "99", cells


def test_a18b_missing_id_is_a_data_error_not_a_usage_error(rel_env):
    """**A18-没有**：库里没有 ⇒ **1** + 「总库里没有 `answer/8888`」。

    红的样子：用 3 报"没有"（把"数据没有它"读成"命令写错了"）⇒ 红；退 0 出空表 ⇒ 红。
    """
    rel_env.login(rel_env.alice)
    code, out, err = rel_env.relational("--kind", "answer", "--id", "8888")
    assert code == 1, (code, out, err)
    assert "总库里没有 answer/8888" in err, err


def test_a19_tombstones_are_absent_from_both_modes(rel_env):
    """**A19**：删掉 1001（墓碑）⇒ 列表里没有它，`--id 1001` 也报"没有"（**1**）。"""
    from sentidb.multimodel import MultiModelStore

    rel_env.login(rel_env.alice)
    store = MultiModelStore(rel_env.store)
    try:
        store.delete_many([EntityKey("answer", 1001)])
    finally:
        store.close()

    code, out, err = rel_env.relational("--kind", "answer", "--limit", "50")
    assert code == 0, (out, err)
    ids = _rel_ids(out)
    assert "1001" not in ids and len(ids) == 4, ids

    code, out, err = rel_env.relational("--kind", "answer", "--id", "1001")
    assert code == 1, (code, out, err)
    assert "总库里没有 answer/1001" in err, err


def test_a20_author_filters_on_the_stored_token(rel_env):
    """**A20**：`--author` 打的是 `author_id`，而它存的是 **`url_token`**。

    `followed` ⇒ 恰好 2 条；拿 32 位 hex（`user` 那一侧的身份）当 author ⇒ **0 条**
    （它不会被"理解"成某个 token，也不会被当成"没写"）。
    """
    rel_env.login(rel_env.alice)
    code, out, err = rel_env.relational("--kind", "answer", "--author", "followed")
    assert code == 0, (out, err)
    assert _rel_ids(out) == ["1001", "1002"], out

    code, out, err = rel_env.relational("--kind", "answer", "--author", FOLLOWED)
    assert code == 0, (out, err)
    assert _rel_ids(out) == [], f"hex id 被当成 token 了：{out}"
    assert "匹配 0 条" in out, out


def test_a21_min_voteup_is_inclusive(rel_env):
    """**A21**：`--min-voteup 100` ⇒ **100 / 101 / 500 三条**（含等号；99 与 50 不在）。"""
    rel_env.login(rel_env.alice)
    code, out, err = rel_env.relational("--kind", "answer", "--min-voteup", "100")
    assert code == 0, (out, err)
    assert _rel_ids(out) == ["1002", "1003", "1005"], out


def test_a22_an_unsupported_filter_is_refused_not_ignored(rel_env):
    """**A22**：`question` 没有 `author_id` ⇒ **3** + 「…（可用的过滤：`created_at`）」。

    **静默忽略 = 返回全表当"过滤结果" = 假读数**（本仓反复栽的坑）⇒ 断言里还要断
    **stdout 一张表都没有**。
    """
    rel_env.login(rel_env.alice)
    code, out, err = rel_env.relational("--kind", "question", "--author", "u1")
    assert code == 3, (code, out, err)
    assert "`question` 没有 `author_id` 这一列" in err, err
    assert "可用的过滤：`created_at`" in err, err
    assert "src_id" not in out, out

    # `question` 也没有 `voteup_count`（实测装载器 schema：question 只有 title / created_at …）
    code, out, err = rel_env.relational("--kind", "question", "--min-voteup", "1")
    assert code == 3, (out, err)
    assert "`question` 没有 `voteup_count` 这一列" in err, err


def test_a23_limit_and_offset_boundaries(rel_env):
    """**A23**：`--limit 0` ⇒ 只出计数行；`--offset` 越界 ⇒ 空表 + 0 + 退 0；
    两页（`--limit 2` / `--limit 2 --offset 2`）**不重叠**。"""
    rel_env.login(rel_env.alice)
    code, out, err = rel_env.relational("--kind", "answer", "--limit", "0")
    assert code == 0, (out, err)
    assert _rel_rows(out) == [], out
    assert "匹配 5 条，本页 0 条" in out, out

    code, out, err = rel_env.relational("--kind", "answer", "--offset", "999")
    assert code == 0, (out, err)
    assert _rel_rows(out) == [], out
    assert "本页 0 条" in out, out

    code, first, err = rel_env.relational("--kind", "answer", "--limit", "2")
    assert code == 0, (first, err)
    code, second, err = rel_env.relational("--kind", "answer", "--limit", "2",
                                           "--offset", "2")
    assert code == 0, (second, err)
    page_a, page_b = _rel_ids(first), _rel_ids(second)
    assert len(page_a) == len(page_b) == 2, (page_a, page_b)
    assert not set(page_a) & set(page_b), (page_a, page_b)
    assert set(page_a + page_b) == {"1001", "1002", "1003", "1004"}, (page_a, page_b)


def test_a23b_order_is_honoured(rel_env):
    """`--order=-voteup` 真的倒序（500 / 101 / 100 / 99 / 50）。

    ⚠️ 负值必须写 `--order=-voteup`：裸写 `--order -voteup` 会被 argparse 当成一个选项
    （"expected one argument" ⇒ 退 3）。这是 argparse 的既有形状，`--help` 里写明了。
    """
    rel_env.login(rel_env.alice)
    code, out, err = rel_env.relational("--kind", "answer", "--order=-voteup")
    assert code == 0, (out, err)
    assert _rel_ids(out) == ["1005", "1003", "1002", "1001", "1004"], out


def test_a24_workspace_scopes_the_list(rel_env, tmp_path):
    """**A24**：`--workspace`（区内 1 条）与不带它（全库 5 条）在同一夹具下**读数不同**。

    红的样子：漏工作区过滤 ⇒ 两个读数相同（都 5 条）⇒ 红。
    """
    rel_env.login(rel_env.alice)
    ws_id = rel_env.create("only-1002")
    _seed_member(rel_env, ws_id, "answer", "1002", "add", 1)

    code, out, err = rel_env.relational("--kind", "answer")
    assert code == 0, (out, err)
    assert len(_rel_ids(out)) == 5, out

    code, scoped, err = rel_env.relational("--kind", "answer", "--workspace", ws_id)
    assert code == 0, (scoped, err)
    assert _rel_ids(scoped) == ["1002"], scoped
    assert "匹配 1 条" in scoped, scoped


def test_a25_an_unknown_kind_is_refused(rel_env):
    """**A25**：`--kind nosuchkind` ⇒ **3** + 「这个库没有 `nosuchkind` 这一类（有的是：…）」。

    红的样子：空表 + 0 ⇒ 与"这一类一条都没有"分不开 ⇒ 红。
    """
    rel_env.login(rel_env.alice)
    code, out, err = rel_env.relational("--kind", "nosuchkind")
    assert code == 3, (code, out, err)
    assert "这个库没有 `nosuchkind` 这一类" in err, err
    assert "answer" in err, err            # 列出现在有的是哪些
    assert "src_id" not in out, out


def test_relational_is_read_only_and_does_not_materialise_empty_kinds(rel_env):
    """只读：跑前后 `head` 不变，且**空 kind 不懒建 0 字节段文件**。

    红的样子：为了列空表走 `all_rows`（它经 `_rows_of` 会懒建 `<kind>.rows`）⇒ 空库上多出
    文件 ⇒ 红（`mm-info` 的 R3 是同一个问题）。
    """
    rel_env.login(rel_env.alice)
    head_before = _store_head(rel_env.store)
    before = {item.name for item in rel_env.store.iterdir()}
    code, out, err = rel_env.relational("--kind", "question")
    assert code == 0, (out, err)
    assert _rel_ids(out) == [], out
    after = {item.name for item in rel_env.store.iterdir()}
    assert after - before <= {"LOCK"}, f"mm-relational 新建了文件：{sorted(after - before)}"
    assert not list(rel_env.store.glob("question.rows")), "懒建了空行段"
    assert _store_head(rel_env.store) == head_before


def test_a26_relational_takes_store_and_app_db():
    """**A26（R7）**：`mm-relational` 有 `--store`（必填）与 `--app-db`（可选）；
    **没有** `--data-dir` / `--embedding`。"""
    from sentidb import cli as cli_module

    parser = _subcommands(cli_module)["mm-relational"]
    options = _options(parser)
    assert {"--store", "--app-db", "--kind", "--id", "--author", "--min-voteup",
            "--limit", "--offset", "--order", "--workspace"} <= options, options
    assert "--data-dir" not in options and "--embedding" not in options, options
    store_action = [action for action in parser._actions
                    if "--store" in action.option_strings][0]
    assert store_action.required is True, "mm-relational 的 --store 必须必填"
