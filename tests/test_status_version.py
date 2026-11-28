"""子项目 2：两条只读命令 `mm-status` / `mm-version` 的行为判据（S1–S7 / V1–V7）。

## 这一组钉的是什么

前端 CRUD 设计要两件今天没有的能力：

* **按钮"点之前"就要说出状态**（`R2 状态先于动作`）⇒ `mm-status`：一批 key 的在库 /
  墓碑 / 在不在给定区 / 还在哪些区 / 版本数；**"库里没有"是 rc=0 的答案**（预检报错就等于
  按钮无法先说话）；
* **"看变化"**（"赞 98 → 赞 120"）⇒ `mm-version`：某一刻**可见**的那一版的列值 +
  与**上一版**的差异。它把引擎的 `read_at(seq)` 接出 CLI（改之前 `cli.py` 里 0 处调用）。

两条都是**只读**：跑前后 `head` 与 `audit` 行数不变（S5 / V6）。

## 夹具

一个真的多模型库（`loader.create_multimodel_store`，`HashingEmbedding(dim=4)`）+ 一个真的
`app.db`（alice=admin、bob=user）。库里有三种状态与两份版本：

| key | 状态 | 版本 |
|---|---|---|
| `question/9001` | 在库、在 alice 的区（bob 的区也有它） | 1 |
| `answer/1000002183` | 在库、**不在任何区** | 2（只改了 `voteup_count`） |
| `answer/2000000000` | **墓碑**（写过一版、后来 `delete_many`） | 1（死在最后一笔） |
| `answer/999` | **从没入过库** | 0 |
"""
from __future__ import annotations

import argparse
import json

import pytest

import sentidb.cli as cli_module
from sentidb import appdb
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 4
QUESTION_ID = "9001"
ANSWER_ID = "1000002183"
TOMBSTONE_ID = "2000000000"
MISSING_ID = "999"
AUTHOR = "a" * 32


# ---------------------------------------------------------------- 小工具


def _store_head(path) -> int:
    store = MultiModelStore(str(path))
    try:
        return int(store.head)
    finally:
        store.close()


def _audit_rows(app_db) -> int:
    conn = appdb.connect(app_db)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
    finally:
        conn.close()


def _put(path, kind: str, src_id: str, **values) -> None:
    store = MultiModelStore(str(path))
    try:
        store.put_row(EntityKey(kind, src_id), values)
    finally:
        store.close()


def _like_an_answer(voteup: int) -> dict:
    """两份版本只差 `voteup_count` 一列（V3 要断"差异只有那一列"）。"""
    return {"author_id": AUTHOR, "body_text": "正文", "voteup_count": voteup,
            "created_at": 1, "updated_at": 1}


class Env:
    """一个 `app.db`（alice=admin、bob=user）+ 一个真的多模型库 + 两个区。"""

    def __init__(self, tmp_path, capsys) -> None:
        self.capsys = capsys
        self.app_db = tmp_path / "appdata" / "app.db"
        self.alice = appdb.bootstrap_admin(self.app_db, "alice", "pw-alice")
        connection = appdb.connect(self.app_db)
        try:
            self.bob = appdb.create_principal(connection, "bob", "pw-bob")
            connection.commit()
        finally:
            connection.close()

        self.store = tmp_path / "store"
        loader.create_multimodel_store(self.store, embedding=HashingEmbedding(dim=DIM)).close()

        _put(self.store, "question", QUESTION_ID, title="v1", created_at=1, updated_at=1)
        _put(self.store, "answer", ANSWER_ID, **_like_an_answer(6))
        _put(self.store, "answer", ANSWER_ID, **_like_an_answer(120))
        _put(self.store, "answer", TOMBSTONE_ID, **_like_an_answer(1))
        tomb = MultiModelStore(str(self.store))
        try:
            tomb.delete_many([EntityKey("answer", TOMBSTONE_ID)])
        finally:
            tomb.close()

        head = _store_head(self.store)
        store_id = appdb.store_id(self.store)
        connection = appdb.connect(self.app_db)
        try:
            self.ws_alice = appdb.create_workspace(connection, self.alice, "alice 的区",
                                                   store_id=store_id)
            appdb.set_member(connection, self.ws_alice, "question", QUESTION_ID,
                             appdb.MEMBER_ADD, at_seq=head, store_head=head,
                             store_id=store_id)
            self.ws_bob = appdb.create_workspace(connection, self.bob, "bob 的区",
                                                 store_id=store_id)
            appdb.set_member(connection, self.ws_bob, "question", QUESTION_ID,
                             appdb.MEMBER_ADD, at_seq=head, store_head=head,
                             store_id=store_id)
            connection.commit()
        finally:
            connection.close()

    # -- 身份：命令层要求"恰好一个有效 session"（D-49）--

    def login(self, principal_id: int) -> None:
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, principal_id, store=self.store)

    def run(self, *argv: str):
        code = cli_module.main(list(argv))
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def status(self, *argv: str):
        return self.run("mm-status", "--store", str(self.store), "--app-db",
                        str(self.app_db), *argv)

    def version(self, *argv: str):
        return self.run("mm-version", "--store", str(self.store), "--app-db",
                        str(self.app_db), *argv)


@pytest.fixture
def env(tmp_path, capsys) -> Env:
    return Env(tmp_path, capsys)


def _subcommand_options(name: str) -> set[str]:
    builder = cli_module._build_parser()
    for action in builder._actions:
        if isinstance(action, argparse._SubParsersAction):
            sub = action.choices[name]
            return {option for item in sub._actions for option in item.option_strings}
    raise AssertionError(f"注册表里没有 {name}")


# ============================================================================
# S：`mm-status`
# ============================================================================


def test_s1_missing_from_the_store_is_an_answer_not_an_error(env):
    """**S1**：库里没有 ⇒ **rc=0** + 那一行写 `在库里：否`（预检不许报错）。

    红的样子：把"没有"写成一抛了之（helper 里 `raise ValueError`）⇒ rc=1；或者那一行
    把"没有"打成缺列/空行 ⇒ `在库里：否` 不在。
    """
    env.login(env.alice)
    code, out, err = env.status("--kind", "answer", "--src_id", MISSING_ID)
    assert code == 0, (out, err)
    assert "在库里：否" in out, out
    assert "墓碑：否" in out, "从没入过库 ⇒ 不是墓碑（两者必须分得开）"
    assert "版本数：0" in out, out


def test_s2_three_states_and_workspace_moves_only_its_own_cell(env):
    """**S2**：**在库未加** / **已在区** / **墓碑** 三种状态可分；`--workspace` 只影响
    "在不在这个区"那一格（版本数与"还在哪些区"不变）。

    红的样子：墓碑判成"没有"（只看 `get_row` 就结束）⇒ 两种状态都是 `墓碑：否`；
    `--workspace` 顺手也过滤"还在哪些区"/版本数 ⇒ 那两格跟着变。
    """
    env.login(env.alice)

    code, out, _ = env.status("--kind", "answer", "--src_id", ANSWER_ID)
    assert code == 0
    assert "在库里：是" in out and "墓碑：否" in out and "版本数：2" in out, out
    assert "在区" not in out, "没给 --workspace 时那一格不该出现（没问 ≠ 不在）"

    code, out, _ = env.status("--kind", "question", "--src_id", QUESTION_ID)
    assert code == 0
    assert "在库里：是" in out and "版本数：1" in out, out
    assert env.ws_alice in out, out
    assert env.ws_bob not in out, (
        "bob 的区是 private：admin 能**读**（给了 ws_id 时），但**枚举不到**——"
        f"「还在哪些区」与 `mm-workspace --list` 同一份（D-56 ⑥）：{out}")

    code, out, _ = env.status("--kind", "answer", "--src_id", TOMBSTONE_ID)
    assert code == 0
    assert "在库里：否" in out and "墓碑：是" in out and "版本数：1" in out, out

    # --workspace 只动那一格
    code, base, _ = env.status("--kind", "answer", "--src_id", ANSWER_ID)
    code, asked, _ = env.status("--kind", "answer", "--src_id", ANSWER_ID,
                                "--workspace", env.ws_alice)
    assert code == 0, asked
    assert f"在区 {env.ws_alice}：否" in asked, asked
    for label in ("在库里：是", "墓碑：否", "版本数：2"):
        assert label in base and label in asked, (label, base, asked)
    assert (base.split("还在这些区：")[1].strip()
            == asked.split("还在这些区：")[1].strip()), (base, asked)


def test_s3_a_batch_keeps_the_given_order(env):
    """**S3**：批量 3 个 id ⇒ **3 行**，顺序与给入一致（不是集合、不是排序）。

    红的样子：`for key in set(keys)` / `sorted(keys)` ⇒ 行数或顺序变。
    """
    env.login(env.alice)
    given = [ANSWER_ID, MISSING_ID, TOMBSTONE_ID]
    code, out, err = env.run(
        "mm-status", "--store", str(env.store), "--app-db", str(env.app_db),
        "--kind", "answer", *[item for src in given for item in ("--src_id", src)])
    assert code == 0, (out, err)
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 3, out
    assert [line.split()[0] for line in lines] == [f"answer/{src}" for src in given], out


def test_s4_another_private_workspace_is_a_permission_error(env):
    """**S4**：`--workspace` 指别人的 private 区 ⇒ **3** + 含「权限」；owner 自己 ⇒ 0。

    红的样子：直接透传 `require_workspace_readable` 的原文（没有「权限」二字）⇒ 前半条红；
    把它做成 rc=0 + "不在区" ⇒ 3 消失（拒绝与"不在"分不开）。
    """
    env.login(env.bob)
    code, out, err = env.status("--kind", "question", "--src_id", QUESTION_ID,
                                "--workspace", env.ws_alice)
    assert code == 3, (out, err)
    assert "权限" in err, err

    # 正控制：同一个区，owner 自己 ⇒ 0（证明 3 来自权限，不是这条命令恒拒）
    env.login(env.alice)
    code, out, err = env.status("--kind", "question", "--src_id", QUESTION_ID,
                                "--workspace", env.ws_alice)
    assert code == 0, (out, err)
    assert f"在区 {env.ws_alice}：是" in out, out


def test_s5_status_is_read_only(env):
    """**S5**：`mm-status` 跑前跑后 **`head` 不变、`audit` 行数不变**。

    红的样子：顺手写一行审计 / 顺手 `put` 一次 / 开写事务提交 ⇒ 两个读数之一变。
    """
    env.login(env.alice)
    before = (_store_head(env.store), _audit_rows(env.app_db))
    code, out, err = env.status("--kind", "answer", "--src_id", ANSWER_ID,
                                "--workspace", env.ws_alice)
    assert code == 0, (out, err)
    assert (_store_head(env.store), _audit_rows(env.app_db)) == before


def test_s6_json_is_whole_and_distinguishes_not_asked_from_not_member(env):
    """**S6**：`--json` 整份可 `json.loads`；没给 `--workspace` ⇒ `in_workspace` 是 `null`
    （不是 `false`）；`main` ⇒ 那一格 == `in_store`。

    红的样子：JSON 后面还打一行 `#` 说明 ⇒ `json.loads` 失败；缺省写成 `false` ⇒
    "没问"与"不在"不可分；`main` 被当成"一个区"去查成员集 ⇒ 恒 false。
    """
    env.login(env.alice)

    code, out, err = env.status("--kind", "answer", "--src_id", ANSWER_ID, "--json")
    assert code == 0, (out, err)
    item = json.loads(out)["items"][0]                  # 整份必须可解析
    assert item["in_store"] is True and item["tombstone"] is False
    assert item["versions"] == 2, item
    assert item["workspace"] is None and item["in_workspace"] is None, item

    code, out, _ = env.status("--kind", "answer", "--src_id", ANSWER_ID,
                              "--json", "--workspace", "main")
    item = json.loads(out)["items"][0]
    assert item["workspace"] is None and item["in_workspace"] is True, \
        "main = 主工作区 = 全库 ⇒ 在库里就等于在这个区"

    code, out, _ = env.status("--kind", "question", "--src_id", QUESTION_ID,
                              "--json", "--workspace", env.ws_alice)
    item = json.loads(out)["items"][0]
    assert item["workspace"] == env.ws_alice and item["in_workspace"] is True, item
    assert [zone["ws_id"] for zone in item["workspaces"]] == [env.ws_alice], item


def test_s7_the_two_commands_declare_their_arguments_and_require_login(env):
    """**S7**：两条都有 `--store` / `--app-db`、都没有 `--data-dir`；未登录 ⇒ 3。

    红的样子：漏挂 `--app-db` / `--store` ⇒ 鉴权门或"打开哪个库"没有答案（`tests/
    test_authz.py` 的逐行命令表同一条）；未登录能跑 ⇒ 匿名可用。
    """
    for name in ("mm-status", "mm-version"):
        options = _subcommand_options(name)
        assert "--store" in options and "--app-db" in options, (name, options)
        assert "--data-dir" not in options, (name, options)
    assert "--src_id" in _subcommand_options("mm-status")
    assert "--src_id" in _subcommand_options("mm-version")
    assert "--json" in _subcommand_options("mm-status")
    assert "--json" in _subcommand_options("mm-version")

    for other in appdb.session_principals(env.app_db):
        appdb.delete_session(env.app_db, other)
    for argv in (("mm-status", "--kind", "answer", "--src_id", ANSWER_ID),
                 ("mm-version", "--kind", "answer", "--src_id", ANSWER_ID)):
        code, out, err = env.run(*argv, "--store", str(env.store),
                                 "--app-db", str(env.app_db))
        assert code == 3, (argv, out, err)
        assert "登录" in err or "mm-login" in err, (argv, err)


# ============================================================================
# V：`mm-version`
# ============================================================================


def test_v1_the_columns_come_from_read_at_at_the_same_seq(env):
    """**V1**：`--at SEQ` 的列值与 `MultiModelStore.read_at(SEQ)` **逐列相等**（同源）。

    红的样子：用 `get_row`（默认读 = 最新版）⇒ `--at 2` 拿到 v2 的值；自己再写一份可见性
    判断 ⇒ 边角格（`--at == 死亡的 seq`）不等。
    """
    env.login(env.alice)
    code, out, err = env.version("--kind", "answer", "--src_id", ANSWER_ID,
                                 "--at", "2", "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)

    store = MultiModelStore(str(env.store))
    try:
        expected = store.read_at(2).get_row(EntityKey("answer", ANSWER_ID))
    finally:
        store.close()
    assert expected is not None, "夹具没有那一版"
    assert payload["columns"] == expected, (payload["columns"], expected)
    assert payload["version_seq"] == 2


def test_v2_default_at_is_the_head(env):
    """**V2**：缺省 `--at` 与显式 `--at head` **结果逐字节相同**。

    红的样子：缺省写成 `0` / `head - 1` / 第一版 ⇒ 选到另一版。
    """
    env.login(env.alice)
    head = _store_head(env.store)
    code, default_out, err = env.version("--kind", "answer", "--src_id", ANSWER_ID, "--json")
    assert code == 0, (default_out, err)
    code, explicit_out, _ = env.version("--kind", "answer", "--src_id", ANSWER_ID,
                                        "--json", "--at", str(head))
    assert default_out == explicit_out, (default_out, explicit_out)


def test_v3_the_diff_lists_only_changed_columns_and_old_comes_from_the_previous(env):
    """**V3**：两版只差 `voteup_count` ⇒ `changed` **只有**那一列，`old` == **上一版**的值。

    红的样子：旧值取 `head` 那一行（= 新值）⇒ `changed` 空；把"上一版"取成第一版 ⇒
    三版时旧值错；把没变的列也列进来 ⇒ 条数不对。
    """
    env.login(env.alice)
    code, out, err = env.version("--kind", "answer", "--src_id", ANSWER_ID, "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)
    assert payload["changed"] == [{"column": "voteup_count", "old": 6, "new": 120}], payload
    assert payload["previous_seq"] == 2, payload


def test_v4_the_version_count_is_the_same_set_as_mm_history(env):
    """**V4**：`n_versions` == `mm-history --json` 的版本数（同一个 key、同一份版本账）。

    红的样子：自己数 `versions.log` 里的区间、跳过墓碑、或在 `--at` 之后截断 ⇒ 不等。
    """
    env.login(env.alice)
    code, out, err = env.version("--kind", "answer", "--src_id", ANSWER_ID, "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)
    code, hist_out, hist_err = env.run("mm-history", "answer", ANSWER_ID,
                                       "--store", str(env.store),
                                       "--app-db", str(env.app_db), "--json")
    assert code == 0, (hist_out, hist_err)
    assert payload["n_versions"] == len(json.loads(hist_out)["versions"]) == 2


def test_v5_at_beyond_the_head_is_a_usage_error(env):
    """**V5**：`--at > head` ⇒ **3**，消息点名 head。

    红的样子：让引擎 `read_at` 抛的 `ValueError` 直接穿出 ⇒ `main()` 归一到 **1**（"改改
    参数重跑"那一档），而这是"这个时刻还没发生"——重试无用，是用法错误。
    """
    env.login(env.alice)
    head = _store_head(env.store)
    code, out, err = env.version("--kind", "answer", "--src_id", ANSWER_ID,
                                 "--at", str(head + 1))
    assert code == 3, (out, err)
    assert "head" in err, err


def test_v6_version_is_read_only(env):
    """**V6**：`mm-version` 跑前跑后 **`head` 不变、`audit` 行数不变**。"""
    env.login(env.alice)
    before = (_store_head(env.store), _audit_rows(env.app_db))
    code, out, err = env.version("--kind", "answer", "--src_id", ANSWER_ID, "--json")
    assert code == 0, (out, err)
    assert (_store_head(env.store), _audit_rows(env.app_db)) == before


def test_v7_never_existed_is_1_and_earlier_than_the_first_version_is_0(env):
    """**V7**：从没入过库 ⇒ **1**；`--at 0`（早于第一版）⇒ **0** + 说清"那一刻还没有"；
    墓碑在 head ⇒ **0** + 说清死在哪个 seq。

    红的样子：三种"看不到"合并成一种（全 1 或全 0）⇒ 至少一条红。
    """
    env.login(env.alice)

    code, out, err = env.version("--kind", "answer", "--src_id", MISSING_ID)
    assert code == 1, (out, err)
    assert "从没入过库" in err, err

    code, out, err = env.version("--kind", "answer", "--src_id", ANSWER_ID, "--at", "0")
    assert code == 0, (out, err)
    assert "还没有" in out, out

    code, out, err = env.version("--kind", "answer", "--src_id", TOMBSTONE_ID)
    assert code == 0, (out, err)
    assert "墓碑" in out, out
    assert "被删" in out, out

    # JSON 形态也分得开：墓碑那一条 `columns` 是 null（不是空 dict）、带死在哪个 seq
    code, out, err = env.version("--kind", "answer", "--src_id", TOMBSTONE_ID, "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)
    assert payload["columns"] is None and payload["changed"] == []
    assert payload["dead_seq"] is not None, payload

    # 第一版：差异段写「这是第一版」，**不许**把当前这一版说成"上一版（seq=当前版）"
    code, out, err = env.version("--kind", "answer", "--src_id", ANSWER_ID, "--at", "2")
    assert code == 0, (out, err)
    assert "这是第一版" in out, out
    assert "上一版（seq=2）" not in out, (
        "第一版没有上一版：把当前 seq 写成「上一版（seq=2）」是在说一句假话", out)

