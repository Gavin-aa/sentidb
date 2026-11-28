"""`mm-rebuild` 的判据（R-1..R-6）。spec: `docs/superpowers/specs/migration/03-rebuild.md`

## 这一组钉的是什么

重建的唯一意义是**把索引里的墓碑旧项回收掉**——所以主判据（R-1）断的是"条目数从
含旧项变成只等于活行数"，而不是"命令退 0、输出里有字"。另外三条各钉一头：

* R-2：只动派生结构（活行**逐项**不变——不是"条数没变"）；
* R-3：重建之后 `verify().structural == ()`（结构真的对上了）；
* R-4：只读句柄**拒写**（消息来自引擎，一个字节都不许动）；
* R-5：`--dry-run` 不改字节（**先**比文件集合，**再**读 head——读 head 要开库，
  而正常开库本身就会写 `LOCK` 的持有者记录）；
* R-6：重建后每个索引的条目数 == 该 kind 该列有值的活行数（"索引完整"的可判定表述）。

## 夹具为什么要"把旧项写回去"

本仓的删除路径今天就**会把旧项的索引项下掉**（`_drop_index_entries` 在写墓碑之前把
那一行读下来）。所以"写 3 条 → 删 1 条"在干净实现上**不会**留下墓碑旧项——直接这么跑，
R-1 会退化成"条目数本来就等于活行数"的**恒真**判据（闸门②）。这里按
`tests/test_i_model.py` 的同一手法，把那条被删行的索引项塞回去：它指向的正是已删的那
一行，形状与"崩在提交与索引更新之间"留下的旧项一致。

夹具覆盖真库的难点（`D-84`）：正文**多行**且含 `--`，另有一条正文是**空串**。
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
from sentidb.multimodel import PK_COLUMN, SNAPSHOT_MARKER, MultiModelStore, _idx_key
from sentidb.relational import loader

DIM = 4
AUTHOR_A = "a" * 32
AUTHOR_B = "b" * 32
BODY_MULTILINE = "第一行\n第二行 -- 两个短横\n第三行"
BODY_EMPTY = ""

ANSWER_ONE = EntityKey("answer", "101")
ANSWER_TWO = EntityKey("answer", "102")
ANSWER_THREE = EntityKey("answer", "103")
A_QUESTION = EntityKey("question", "9001")
A_USER = EntityKey("user", AUTHOR_A)


# ---------------------------------------------------------------- 小工具


def _rows_of_an_answer(body: str, votes: int, author: str, at: int) -> dict:
    return {"author_id": author, "body_text": body, "voteup_count": votes,
            "created_at": at, "updated_at": at}


def _head(path) -> int:
    store = MultiModelStore(str(path))
    try:
        return int(store.head)
    finally:
        store.close()


def _file_states(path) -> set:
    """`(名字, 大小, mtime_ns)` 的集合——`--dry-run` 的"不改字节"要比这个。"""
    return {(item.name, item.stat().st_size, item.stat().st_mtime_ns)
            for item in Path(path).iterdir() if item.is_file()}


def _index_entries(path, kind: str, column: str) -> int:
    store = MultiModelStore(str(path))
    try:
        return int(store.index_entries(kind, column))
    finally:
        store.close()


def _live_rows(path) -> dict:
    store = MultiModelStore(str(path))
    try:
        return {kind: int(store.live_rows(kind)) for kind in store.kinds()}
    finally:
        store.close()


def _all_rows(path) -> dict:
    """`{(kind, src_id): 行}`——活行**逐项**比，不是比条数。"""
    store = MultiModelStore(str(path))
    try:
        return {(key.kind, str(key.src_id)): row
                for kind in store.kinds() for key, row in store.all_rows(kind)}
    finally:
        store.close()


def _structural(path) -> tuple:
    store = MultiModelStore(str(path))
    try:
        return tuple(store.verify().structural)
    finally:
        store.close()


def _audit_rows(app_db) -> int:
    connection = appdb.connect(app_db)
    try:
        return int(connection.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
    finally:
        connection.close()


def _library_with_a_stale_entry(path) -> int:
    """3 条 answer（+ 一条 question、一条 user）→ 删 `answer/103` → 把它的索引项写回去。

    返回那座墓碑行的行号（写回去的那条旧项指向它）。
    """
    loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM)).close()
    row_id = 0
    store = MultiModelStore(str(path))
    try:
        store.put_row(ANSWER_ONE, _rows_of_an_answer(BODY_MULTILINE, 5, AUTHOR_A, 1))
        store.put_row(ANSWER_TWO, _rows_of_an_answer(BODY_EMPTY, 0, AUTHOR_B, 2))
        row_id = store.put_row(ANSWER_THREE, _rows_of_an_answer("第三行", 3, AUTHOR_A, 3))
        store.put_row(A_QUESTION, {"title": "标题", "created_at": 1, "updated_at": 1})
        store.put_row(A_USER, {"answer_count": 3, "follower_count": 7})
    finally:
        store.close()
    store = MultiModelStore(str(path))
    try:
        store.delete_many([ANSWER_THREE])           # 删除路径会把旧项的索引项下掉
    finally:
        store.close()
    store = MultiModelStore(str(path))
    try:                                            # ……于是这里把它写回去（见模块 docstring）
        index = store._index_for_write("answer", "src_id")
        index.put(_idx_key(103, ANSWER_THREE), row_id)
    finally:
        store.close()
    return row_id


class Env:
    """一个真的 `app.db`（一个 admin）+ 一个登录口 + 一个 `run()`。"""

    def __init__(self, tmp_path, capsys) -> None:
        self.capsys = capsys
        self.app_db = tmp_path / "appdata" / "app.db"
        self.principal = appdb.bootstrap_admin(self.app_db, "alice", "pw-alice")

    def login(self, store) -> None:
        for other in appdb.session_principals(self.app_db):
            appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, self.principal, store=store)

    def run(self, *argv: str):
        code = cli_module.main(list(argv))
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def rebuild(self, store, *argv: str):
        self.login(store)
        return self.run("mm-rebuild", "--store", str(store), "--app-db",
                        str(self.app_db), *argv)


@pytest.fixture
def env(tmp_path, capsys) -> Env:
    return Env(tmp_path, capsys)


# ============================================================================
# R-1（主判据）重建前含墓碑旧项、重建后不含
# ============================================================================


def test_r1_rebuild_reclaims_the_entries_pointing_at_deleted_rows(tmp_path, env):
    """**R-1**：重建前 `index_entries` 含墓碑旧项 ⇒ 重建后条目数**减少**且 == 活行数。

    红的样子：不调 `rebuild_indexes()`（只打印）⇒ 条目数不变（3 → 3），
    这条断言当场红；命令自己报的「少了 1 条」也与引擎读数对拍（两个数同源）。
    """
    library = tmp_path / "store"
    _library_with_a_stale_entry(library)
    entries_before = _index_entries(library, "answer", "src_id")
    live_before = _live_rows(library)["answer"]
    assert (entries_before, live_before) == (3, 2), (
        f"夹具前提不成立：answer/src_id 应该是「3 条条目 / 2 条活行」，实测 "
        f"{entries_before} / {live_before}")

    code, out, err = env.rebuild(library)
    assert code == 0, (out, err)
    entries_after = _index_entries(library, "answer", "src_id")
    live_after = _live_rows(library)["answer"]
    assert entries_after < entries_before, (
        f"重建之后条目数没减：{entries_before} → {entries_after}（重建没跑？）")
    assert entries_after == live_after == 2, (entries_after, live_after)
    assert "少了 1 条" in out, out
    assert "都是指向已删行的旧项" in out, out


# ============================================================================
# R-2 活行逐项不变
# ============================================================================


def test_r2_rebuild_does_not_touch_a_single_live_row(tmp_path, env):
    """**R-2**：重建前后每个 kind 的活行数逐项相等，且每一条活行的**内容**一字不差。

    为什么要比内容不只比条数：一次"重写了行段"的实现能让条数照样相等。

    红的样子：把行段一起重写（或顺手 `put` 一遍）⇒ 行内容或行号变了。
    """
    library = tmp_path / "store"
    _library_with_a_stale_entry(library)
    rows_before = _all_rows(library)
    live_before = _live_rows(library)
    assert live_before["answer"] == 2, f"夹具前提：{live_before}"

    code, out, err = env.rebuild(library)
    assert code == 0, (out, err)

    assert _all_rows(library) == rows_before, "重建动了活行的内容（它只该动派生结构）"
    assert _live_rows(library) == live_before, live_before


# ============================================================================
# R-3 重建后结构对上了
# ============================================================================


def test_r3_structural_readings_are_empty_after_the_rebuild(tmp_path, env):
    """**R-3**：重建后 `verify().structural == ()`（重建这件事的可判定表述）。

    红的样子：重建只删不建（或建错一棵）⇒ 结构读数仍然非空。
    """
    library = tmp_path / "store"
    _library_with_a_stale_entry(library)
    assert _structural(library), "夹具前提：重建前结构读数本该非空"

    code, out, err = env.rebuild(library)
    assert code == 0, (out, err)
    assert _structural(library) == (), "重建之后派生结构仍与事实来源对不上"


# ============================================================================
# R-4 只读句柄拒写
# ============================================================================


def test_r4_a_read_only_handle_is_refused_and_nothing_changes(tmp_path, env):
    """**R-4**：对带 `SNAPSHOT.json` 的库跑 ⇒ **1**，消息含「禁写」/「只读」，
    且库目录的 `(名字, 大小, mtime_ns)` 集合**一个都不变**。

    消息必须来自引擎的 `_refuse_write`（本命令不另写一份"只读"判断）——所以这里断的是
    引擎那句话里的词，而不是本模块自己的话术。

    红的样子：接住那个 `ValueError` 后当成功返回 ⇒ 退 0；开库时把 `recover` 硬写成
    `"truncate"`（绕过 `SNAPSHOT.json` 的机械约束）⇒ 目录里有文件被动过。
    """
    source = tmp_path / "store"
    loader.create_multimodel_store(source, embedding=HashingEmbedding(dim=DIM)).close()
    store = MultiModelStore(str(source))
    try:
        store.put_row(ANSWER_ONE, _rows_of_an_answer(BODY_MULTILINE, 5, AUTHOR_A, 1))
    finally:
        store.close()
    snapshot = tmp_path / "snap"
    store = MultiModelStore(str(source))
    try:
        store.snapshot(snapshot)
    finally:
        store.close()
    assert (snapshot / SNAPSHOT_MARKER).is_file(), "夹具前提：快照里该有那个标记"
    head_before = _head(snapshot)
    files_before = _file_states(snapshot)
    audit_before = _audit_rows(env.app_db)

    code, out, err = env.rebuild(snapshot)
    assert code == 1, (out, err)
    assert "禁写" in err or "只读" in err, (out, err)

    assert _file_states(snapshot) == files_before, "只读库被写了"
    assert _head(snapshot) == head_before, "只读库的 head 变了"
    assert _audit_rows(env.app_db) == audit_before, "被拒的那次也写了 audit"


# ============================================================================
# R-5 --dry-run 不改字节
# ============================================================================


def test_r5_dry_run_reports_the_plan_and_changes_no_byte(tmp_path, env):
    """**R-5**：`--dry-run` 跑前后文件集合与 `head` 完全不变，但输出里有条目数。

    顺序是承重的：**先**比文件集合（那一刻它必须是命令跑完的样子），**再**读 head——
    读 head 要开库，而正常开库本身就会写 `LOCK` 的持有者记录。

    红的样子：dry-run 也拿正常句柄开库（`LOCK` 的 mtime 当场变），或者干脆把重建跑了
    （条目数 3 → 2）。
    """
    library = tmp_path / "store"
    _library_with_a_stale_entry(library)
    head_before = _head(library)                    # 这一步会写 LOCK，所以排在快照之前
    files_before = _file_states(library)

    code, out, err = env.rebuild(library, "--dry-run")
    assert code == 0, (out, err)

    assert _file_states(library) == files_before, (
        "--dry-run 动了字节（正常句柄光开库就会写 LOCK 的持有者记录）")
    assert _head(library) == head_before, "--dry-run 改了 head"
    assert _index_entries(library, "answer", "src_id") == 3, "--dry-run 真的把索引重建了"

    assert "含墓碑旧项 1 条" in out, out
    # 每个索引一行：条目数 / 活行数 / 差 都要在那一行里
    assert re.search(r"^answer\s+src_id\s+3\s+2\s+\+1$", out, re.MULTILINE), out
    assert "--dry-run" in out and "mm-verify" in out, out


# ============================================================================
# R-6 重建后每个索引的条目数 == 该 kind 该列有值的活行数
# ============================================================================


def test_r6_every_index_matches_its_live_rows_after_the_rebuild(tmp_path, env):
    """**R-6**：重建后**每个**索引的条目数 == 该 kind 该列有值的活行数。

    这是"索引完整"的可判定表述：只断 `answer.src_id` 一棵的话，另一个 kind 的索引
    少建 / 多建都看不见。

    红的样子：重建只建一部分索引（漏一个 kind）⇒ 那一棵的条目数 0、活行数 > 0。
    """
    library = tmp_path / "store"
    _library_with_a_stale_entry(library)
    # 前提：重建前这一条**不**成立（否则"重建后相等"是恒真）
    assert _index_entries(library, "answer", "src_id") == 3

    code, out, err = env.rebuild(library)
    assert code == 0, (out, err)

    store = MultiModelStore(str(library))
    try:
        seen: list[tuple[str, str, int, int]] = []
        for kind in store.kinds():
            rows = [row for _key, row in store.all_rows(kind)]
            for column in (PK_COLUMN,) + store.indexed_columns(kind):
                entries = int(store.index_entries(kind, column))
                wanted = sum(1 for row in rows if row.get(column) is not None)
                seen.append((kind, column, entries, wanted))
    finally:
        store.close()
    wrong = [item for item in seen if item[2] != item[3]]
    assert not wrong, f"这些索引的条目数与活行数对不上（kind, column, 条目, 活行）：{wrong}"
    assert any(item[2] for item in seen), f"一个条目都没有：{seen}"


# ============================================================================
# `--json` 与「下一步」：两个形态的读数必须同一份
# ============================================================================


def test_the_json_form_carries_the_same_numbers_as_the_table(tmp_path, env):
    """`--json` 整份可 `json.loads`，且"少了多少"与文本形态是**同一个数**。

    两种形态各算一遍的话，迟早一个改一个没改——那时脚本读到的是另一个真相。
    """
    library = tmp_path / "store"
    _library_with_a_stale_entry(library)

    code, out, err = env.rebuild(library, "--dry-run", "--json")
    assert code == 0, (out, err)
    planned = json.loads(out)
    assert planned["dry_run"] is True, planned
    assert planned["stale"] == 1 and planned["short"] == 0, planned
    assert planned["entries_before"] == planned["live_before"] + planned["stale"], planned
    assert planned["entries_after"] is None and planned["removed"] is None, planned
    by_pillar = {(item["kind"], item["column"]): item for item in planned["per_index"]}
    assert by_pillar[("answer", "src_id")]["diff"] == 1, by_pillar[("answer", "src_id")]

    code, out, err = env.rebuild(library, "--json")
    assert code == 0, (out, err)
    done = json.loads(out)
    assert done["dry_run"] is False, done
    assert done["entries_after"] == planned["entries_before"] - 1, (planned, done)
    assert done["removed"] == 1, done
    assert done["head_after"] == done["head_before"], done
    assert done["entries_before"] - done["removed"] == done["entries_after"], done
