"""`mm-verify` 的判据（V-1..V-6）。spec: `docs/superpowers/specs/migration/02-verify.md`

## 这一组钉的是什么

体检的价值**全在读数怎么分块**：结构（整库对拍）/ 实体（逐条点名）/ 未验（该验而无
读数）。所以这里不只断退出码，还断三块**各自真的有自己的数**：

* 一个"总说 0 处缺口"的实现 ⇒ V-2 / V-6 红；
* 一个"把没验的说成验过了"的实现 ⇒ V-5 红（`ok` 与 `fully_verified` 必须分开说）；
* 一个"顺手把库改了"的实现 ⇒ V-3 红；
* 一个"单条模式其实验了全库"的实现 ⇒ V-4 红。

## 夹具覆盖真库的难点（`D-84`）

正文是**多行**的，而且带 `--`；第二条的正文是**空串**（`""` 是"没有值"，不是"有一个空
串"）。这两种形状在真库里都是常态，而单行 / 非空夹具会让"按行切正文""空值算有值"
这类错**静默绿**。

## 每条判据红的样子

| 判据 | 红的样子 |
|---|---|
| V-1 | 干净库也报缺口（把 `structural` 数错）⇒ 「没发现问题」不出现 |
| V-2 | 有缺口却退 0 ⇒ 4 变 0；只报"有缺口"不点名 ⇒ 输出里没有 `index:src_id` |
| V-3 | 开库不带 `recover="report"` ⇒ `LOCK` 的 mtime 变（文件集合也变） |
| V-4 | 单条模式调 `verify()` 不带 key ⇒ 「验了 1 条」变「验了 3 条」 |
| V-5 | 不印「没有全验」⇒ 两句话只剩一句；`--strict` 退 0 |
| V-6 | 快照缺的明明只有索引，却报成 `row` / `vector` 缺口 ⇒ "全是 `index:*`"不成立 |
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import sentidb.cli as cli_module
from sentidb import appdb
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore, _idx_key
from sentidb.relational import loader

DIM = 4
AUTHOR_A = "a" * 32
AUTHOR_B = "b" * 32
#: **多行**正文且含 `--`：真库的正文就是这种形状。
BODY_MULTILINE = "第一行\n第二行 -- 两个短横\n第三行"
#: 空正文：`""` 是"这一列没有值"，向量化那一路按假值判空（不是 strip 之后判）。
BODY_EMPTY = ""

ANSWER_ONE = EntityKey("answer", "101")
ANSWER_TWO = EntityKey("answer", "102")
A_USER = EntityKey("user", AUTHOR_A)


# ---------------------------------------------------------------- 小工具


def _readings_of(path) -> tuple[int, dict]:
    """`(head, 引擎自己的 VerifyReport 读数)`——判据断的是引擎的读数，不是本命令的文本。"""
    store = MultiModelStore(str(path))
    try:
        report = store.verify()
        return int(store.head), {
            "ok": bool(report.ok),
            "fully_verified": bool(report.fully_verified),
            "checked": int(report.checked),
            "gaps": {str(gap.key): tuple(gap.missing) for gap in report.gaps},
            "structural": tuple(report.structural),
            "unverified": tuple(report.unverified),
        }
    finally:
        store.close()


def _audit_rows(app_db) -> int:
    connection = appdb.connect(app_db)
    try:
        return int(connection.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
    finally:
        connection.close()


def _file_states(path) -> set:
    """`(名字, 大小, mtime_ns)` 的集合——"一个字节都没写"要比这个，不是比"代码里没写"。"""
    return {(item.name, item.stat().st_size, item.stat().st_mtime_ns)
            for item in Path(path).iterdir() if item.is_file()}


def _answers_and_a_user(path, *, with_vectors: bool) -> None:
    """两条 answer（多行正文 / 空正文）+ 一条 user（只有行投影）。

    `with_vectors=True` 走 `put`（行 + 向量同一次提交）⇒ 向量投影接得上，`unverified`
    为空；`False` 走 `put_row`（只写关系那一份）⇒ `unverified` 里会有 `vector`。
    两条路的差别正是 V-1 与 V-5 要分开的那两件事。
    """
    loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM)).close()
    store = MultiModelStore(str(path))
    try:
        first = {"author_id": AUTHOR_A, "body_text": BODY_MULTILINE,
                 "voteup_count": 5, "created_at": 1, "updated_at": 1}
        second = {"author_id": AUTHOR_B, "body_text": BODY_EMPTY,
                  "voteup_count": 0, "created_at": 2, "updated_at": 2}
        if with_vectors:
            store.put(ANSWER_ONE, row=first, vector=[1.0, 0.0, 0.0, 0.0])
            store.put(ANSWER_TWO, row=second, vector=[0.0, 1.0, 0.0, 0.0])
        else:
            store.put_row(ANSWER_ONE, first)
            store.put_row(ANSWER_TWO, second)
        store.put_row(A_USER, {"answer_count": 2, "follower_count": 1})
    finally:
        store.close()


class Env:
    """一个真的 `app.db`（一个 admin）+ 一个登录口 + 一个 `run()`。"""

    def __init__(self, tmp_path, capsys) -> None:
        self.capsys = capsys
        self.app_db = tmp_path / "appdata" / "app.db"
        self.principal = appdb.bootstrap_admin(self.app_db, "alice", "pw-alice")

    def login(self, store) -> None:
        """把 session 绑到**这条命令要用的那个库**上（`--store` 的绑定是硬校验）。"""
        for other in appdb.session_principals(self.app_db):
            appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, self.principal, store=store)

    def run(self, *argv: str):
        code = cli_module.main(list(argv))
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def verify(self, store, *argv: str):
        self.login(store)
        return self.run("mm-verify", "--store", str(store), "--app-db",
                        str(self.app_db), *argv)


@pytest.fixture
def env(tmp_path, capsys) -> Env:
    return Env(tmp_path, capsys)


def _checked_in(out: str) -> int:
    """输出里「验了 N 条」的 N（读不到就是判据自己失败：那个读数必须在）。"""
    matched = re.search(r"验了 (\d+) 条", out)
    assert matched, f"输出里没有「验了 N 条」这个读数：\n{out}"
    return int(matched.group(1))


# ============================================================================
# V-1 干净库 ⇒ 0，且「没发现问题」与「验了 N 条」都在
# ============================================================================


def test_v1_a_clean_library_exits_zero_and_says_what_it_checked(tmp_path, env):
    """**V-1**：干净库 ⇒ **0**，输出含「没发现问题」且「验了 N 条」N > 0。

    为什么两条都要断：只断退出码的话，"什么都不看、直接退 0"的实现全绿；只断「没发现
    问题」的话，`checked == 0`（一条都没验）也能印这句话——所以 N > 0 是判据的一半。

    红的样子：把 `structural` 的**非空**判成缺口（或反过来把 `ok` 写死成 False），
    干净库会退 4 或者不印「没发现问题」。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=True)
    _, engine = _readings_of(library)
    assert engine["ok"] and engine["fully_verified"], (      # 夹具前提
        f"夹具本该是一个干净库，引擎却说 {engine}")

    code, out, err = env.verify(library)
    assert code == 0, (out, err)
    assert "没发现问题" in out, out
    assert _checked_in(out) == engine["checked"] == 3, (out, engine)
    assert "没有全验" not in out, (
        f"这个库里该验的投影都有提供者，不该出现「没有全验」：\n{out}")

    code, out, err = env.verify(library, "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)                       # 整份可 json.loads
    assert payload["ok"] is True and payload["fully_verified"] is True, payload
    assert payload["checked"] == 3, payload
    assert payload["gaps"] == [] and payload["structural"] == [], payload
    assert payload["unverified"] == [], payload


# ============================================================================
# V-2 坏了 ⇒ 4，且逐条点名
# ============================================================================


def test_v2_a_missing_index_file_is_four_and_names_every_entity(tmp_path, env):
    """**V-2**：删掉一个 `idx-*.btree` ⇒ **4**，**逐条点名** key 与缺的投影。

    名字必须点到 `index:src_id` 这一级：只说"有缺口"的话，用户还得自己去猜是哪一列、
    哪些实体（体检报告的全部用处就是省掉这一步）。

    红的样子：`return EXIT_CORRUPT` 改成 `return EXIT_OK` ⇒ 4 变 0；缺口行只印 key
    不印投影名 ⇒ `index:src_id` 不在输出里。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=True)
    (library / "idx-answer-src_id.btree").unlink()

    code, out, err = env.verify(library)
    assert code == 4, (out, err)
    gap_lines = [line for line in out.splitlines() if line.startswith("  - answer/")]
    assert len(gap_lines) == 2, out
    assert all("index:src_id" in line for line in gap_lines), gap_lines
    assert all("row" not in line for line in gap_lines), gap_lines

    code, out, err = env.verify(library, "--json")
    assert code == 4, (out, err)
    payload = json.loads(out)
    assert payload["gaps"], f"缺口数组不该是空的：{payload}"
    named = {gap["kind"] + "/" + gap["src_id"]: gap["missing"] for gap in payload["gaps"]}
    assert set(named) == {"answer/101", "answer/102"}, named
    assert all("index:src_id" in missing for missing in named.values()), named
    assert all("row" not in missing for missing in named.values()), named


# ============================================================================
# V-3 只读：跑前后 head 与 audit 行数不变
# ============================================================================


def test_v3_the_check_writes_nothing(tmp_path, env):
    """**V-3**：跑前后 `head` 与 `audit` 行数**不变**（判据断这两个读数）。

    这里刻意在一份"索引里有陈旧旧项"的库上跑：那种库最容易被一个"体检顺手修"的实现
    改掉——而体检一旦会改东西，检查本身就不再能当证据。额外的第三条（库目录的
    `(名字, 大小, mtime_ns)` 集合）比 head 更早发现"其实写了盘"。

    红的样子：开库不带 `recover="report"`（正常句柄光开库就会写 `LOCK` 的持有者记录）
    ⇒ 文件集合变了。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=True)
    store = MultiModelStore(str(library))
    try:                                            # 造一处"体检本该报出来"的痕迹
        index = store._index_for_write("answer", "src_id")
        index.put(_idx_key(999, ANSWER_ONE), 99)    # 指向一个不存在的行号
    finally:
        store.close()

    head_before, engine = _readings_of(library)
    assert engine["structural"], f"夹具前提：这处陈旧旧项没造进去：{engine}"
    audit_before = _audit_rows(env.app_db)
    files_before = _file_states(library)

    code, out, err = env.verify(library)
    assert code == 4, (out, err)
    assert "answer.src_id" in out, out

    # 顺序是承重的：**先**比文件集合（那一刻它必须是命令跑完的样子），再去读 head——
    # 读 head 要开库，而正常开库本身就会写 `LOCK` 的持有者记录。
    assert _file_states(library) == files_before, (
        "体检改了库目录里的字节（拿正常句柄开库就会这样：LOCK 的持有者记录）")
    assert _readings_of(library)[0] == head_before, "体检把 head 改了"
    assert _audit_rows(env.app_db) == audit_before, "体检写了 audit（只读命令不写审计）"


# ============================================================================
# V-4 单条模式只验一条
# ============================================================================


def test_v4_single_mode_verifies_exactly_one_entity(tmp_path, env):
    """**V-4**：`--kind answer --src_id 101` 只验一条（「验了 1 条」），且不点名别人。

    红的样子：handler 里调 `store.verify()`（不带 key）⇒ 「验了 1 条」变「验了 3 条」，
    并且另一条实体的 key 会出现在输出里。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=True)

    code, out, err = env.verify(library, "--kind", "answer", "--src_id", "101")
    assert code == 0, (out, err)
    assert _checked_in(out) == 1, out
    assert "answer/102" not in out, f"单条模式不该点名别的实体：\n{out}"
    assert "单条模式不验" in out, (
        f"单条模式不产出结构读数，这件事必须说出来（不能拿空元组冒充「一致」）：\n{out}")

    code, out, err = env.verify(library, "--kind", "answer", "--src_id", "101", "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)
    assert payload["mode"] == "single", payload
    assert payload["kind"] == "answer" and payload["src_id"] == "101", payload
    assert payload["checked"] == 1 and payload["gaps"] == [], payload

    # 两个参数只给一个 ⇒ 用法错误（3），不是"猜一个默认值"
    code, out, err = env.verify(library, "--kind", "answer")
    assert code == 3, (out, err)
    assert "一起" in err, err
    # 不认识的 kind 同样是用法错误，并且把"这个库有的是哪些"列出来
    code, out, err = env.verify(library, "--kind", "nope", "--src_id", "1")
    assert code == 3, (out, err)
    assert "answer" in err and "user" in err, err


# ============================================================================
# V-5 ok 与 fully_verified 分开说
# ============================================================================


def test_v5_no_problem_found_is_not_the_same_as_fully_verified(tmp_path, env):
    """**V-5**：一个有「该验而未验」的库 ⇒ 输出**同时**有「没发现问题」与「没有全验」；
    加 `--strict` ⇒ **4**。

    这正是 `VerifyReport` 把两个属性分开的那件事：用户看到"一致"却没看到"没全验"，
    会以为已经签过字了。

    红的样子：只印「没发现问题」不印未验 ⇒ 第二句消失；`--strict` 不参与退出码 ⇒
    strict 那次退 0。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=False)   # 只写行、不写向量
    _, engine = _readings_of(library)
    assert engine["ok"] and not engine["fully_verified"], f"夹具前提不成立：{engine}"
    assert engine["unverified"] == ("vector",), engine

    code, out, err = env.verify(library)
    assert code == 0, (out, err)                       # 默认模式：答案不是失败
    assert "没发现问题" in out, out
    assert "没有全验" in out, out
    assert "vector" in out, out

    code, out, err = env.verify(library, "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)
    assert payload["ok"] is True and payload["fully_verified"] is False, payload
    assert payload["unverified"] == ["vector"], payload

    code, out, err = env.verify(library, "--strict")
    assert code == 4, (out, err)
    assert "没发现问题" in out and "没有全验" in out, out


# ============================================================================
# 空库：一条都没验过时，结论不许冒充「没问题」
# ============================================================================


def test_an_empty_library_says_what_it_could_not_check(tmp_path, env):
    """空库 ⇒ 0，但**不许**印「结论：没发现问题」：一条都没验过，0 处缺口证明不了任何事。

    这条钉的是"报告不许撒谎"里最难的一种：`ok` 为真、`gaps` 为空、退出码 0——三个读数
    都"正常"，而实际上什么都没看。

    红的样子：删掉 `checked == 0` 那条分支 ⇒ 结论退化成「没发现问题，但没有全验」。
    """
    library = tmp_path / "store"
    loader.create_multimodel_store(library, embedding=HashingEmbedding(dim=DIM)).close()

    code, out, err = env.verify(library)
    assert code == 0, (out, err)
    assert "验了 0 条" in out, out
    assert "没有可验的东西" in out, out
    assert "结论：没发现问题" not in out, out

    code, out, err = env.verify(library, "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)
    assert payload["checked"] == 0 and payload["gaps"] == [], payload
    assert payload["structural"] == [], payload


# ============================================================================
# V-6 快照那场景：缺的是派生索引、不是数据
# ============================================================================


def test_v6_a_snapshot_library_reports_only_index_gaps(tmp_path, env):
    """**V-6**：对 `mm-snapshot` 造出来的库跑 ⇒ **4**，且缺口**全部**是 `index:*`。

    这条把"快照缺的是派生索引、不是数据"变成一个可复核的读数：快照拷的是**已提交的
    事实来源**（行段 / 向量段 / 提交点），索引不在提交点里 ⇒ 快照里没有 `idx-*.btree`。
    所以缺口必须**只**出现在索引那一层；`structural` 必须是空的（数据那一侧没问题）。

    红的样子：把"缺"报成 `row` / `vector`（比如拿提交点数糊弄逐实体对拍）⇒ "全是
    `index:*`"这条不成立。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=True)
    snapshot = tmp_path / "snap"
    store = MultiModelStore(str(library))
    try:
        store.snapshot(snapshot)
    finally:
        store.close()

    _, engine = _readings_of(snapshot)
    assert not engine["ok"] and engine["structural"] == (), f"夹具前提：{engine}"
    assert engine["checked"] == 3, engine

    code, out, err = env.verify(snapshot)
    assert code == 4, (out, err)
    assert _checked_in(out) == 3, out

    code, out, err = env.verify(snapshot, "--json")
    assert code == 4, (out, err)
    payload = json.loads(out)
    assert payload["gaps"], f"快照里本该报出索引缺口：{payload}"
    missing = {name for gap in payload["gaps"] for name in gap["missing"]}
    assert missing, payload
    assert all(name.startswith("index:") for name in missing), (
        f"缺口里混进了不是索引的东西：{sorted(missing)}")
    assert "index:src_id" in missing, sorted(missing)
    assert payload["structural"] == [], (
        f"快照的数据那一侧不该有结构缺口（缺的只是派生索引）：{payload['structural']}")
