"""`mm-compact`（spec 04）：先出一份「库为什么这么大」的账，再回收派生结构。

## 判据 C-1..C-6（每条的红的样子写在各自的 docstring 里）

* **C-1 账与实测一致**：五行里**每个数字**与对应引擎读数逐项相等，且比的是
  **重建前**那一刻（`mm-compact` 真跑之后 `index_entries` 会变小——拿"跑完再读"
  去比会让这条在"账是重建后的"实现上照样绿）。
* **C-2（主判据）回收真的发生**：造 1 条墓碑 ⇒ `index_entries` 减少量 == 墓碑数；
  `live_rows` **逐项不变**。
* **C-3 明写"目录不会变小"**：可见输出含 spec §2 那一句（**逐字**，含 `**`——
  判据自带一份 spec 的抄本，不从被测模块 import）。
* **C-4 只读句柄拒写**：带 `SNAPSHOT.json` 的库 ⇒ **1**，消息是引擎
  `_refuse_write` 那句原话，且文件 `(name,size,mtime_ns)` 集合不变。
* **C-5 `--dry-run` 一个字节不改**：文件集合与 `head` 不变，但账在。
* **C-6 不重写死向量日志**：3 条死向量 ⇒ `vector_dead.log` 的 `(size, mtime_ns)`
  **不变**，而输出里有那 3 条的可回收计数。

## 夹具为什么这样造（D-84）

`real_store` 里有 **多行正文（含 `--`）**、**空值（`None` 落在被索引的列上）**、
**三处"换掉同一身份"**留下的墓碑与死向量记录。只造单行 + 全字段的夹具，"索引条目"
就等于"行数 × 列数"，C-1 在零个空值上恒真——而真库（`data/mm_demo` 的那份副本，
1,756 实体）实测**有 160 个被索引的格是空的**（1,756 行按声明算 5,436 条、实际
5,276 条），所以空值不是边角情形，它是这类账的常态。

## 为什么 C-2 单独一套最小的库

"1 条墓碑 ⇒ 少几条索引条目"取决于**被换掉的那一行有几列有值**（`real_store` 里一条
answer 有 6 列 ⇒ 少 6 条）。C-2 要的等式是"减少量 == 墓碑数"，所以它的库**每行恰好
1 条索引条目**（只写主键，声明要索引的列全是 `None`），并把这条前提**在用例里量出来**
再断言——否则"减少量恰好等于墓碑数"可能只是这个夹具的巧合。
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import PK_COLUMN, MultiModelStore
from sentidb.relational import loader

#: 向量维度（与 `test_admin_read.py` 的那套小库同一个数：夹具之间不另立一套）。
DIM = 8

#: spec 04 §2 明写"输出必须有一句"的那句话。**这里是 spec 的抄本**，不从
#: `sentidb.mmcmd.compact` import `SIZE_NOTE`——import 来的话，改了那句文案的
#: 实现与判据会一起漂（C-3 就变成恒真）。
SIZE_SENTENCE = "目录**不会变小**：这一版只回收派生结构；行段与死向量日志的重写在 v2。"

#: `vector_dead.log`（C-6 的主角）。名字写死在这里是刻意的：它就是盘上的文件名。
DEAD_LOG = "vector_dead.log"

#: v1 **允许**变的那两类文件：派生索引，以及目录锁（正常打开会写下持有者记录）。
_DERIVED_PREFIX = "idx-"
_ALLOWED = {"LOCK"}


# ---------------------------------------------------------------- 夹具：库


def _model() -> HashingEmbedding:
    return HashingEmbedding(dim=DIM)


def _vector(text: str) -> list[float]:
    return [float(value) for value in _model().embed([text])[0]]


def _answer_row(**over) -> dict:
    """一条 answer 的行（**多行正文 + `--`**：D-84 的难点）。"""
    row = {"author_id": "u-1", "question_id": 3001,
           "body_text": "第一行正文\n第二行 -- 破折号\n第三行",
           "voteup_count": 7, "comment_count": 1, "created_at": 1700000000}
    row.update(over)
    return row


def _make_real_store(path: Path, monkeypatch) -> Path:
    """真库难点的夹具：多行正文 / `--` / 空值 / **4 条墓碑 + 3 条死向量 + 2 条墓碑旧项**。"""
    store = loader.create_multimodel_store(path, embedding=_model())
    try:
        # ① 三条 answer：`1002` 的 `voteup_count` 是 None（**被索引的列上有空值**）
        for src_id, voteup in ((1001, 7), (1002, None), (1003, 3)):
            store.put(EntityKey("answer", src_id),
                      row=_answer_row(voteup_count=voteup),
                      vector=_vector(f"第一版 {src_id}"))
        # ② 三条 user：`headline` 是空串（空值 ≠ None）；`answer_count` / `follower_count`
        #    各缺一格（两条索引列各被"空"考一次）。
        store.put_row(EntityKey("user", "u-1"),
                      {"name": "alice", "headline": "",
                       "follower_count": 5, "answer_count": None})
        store.put_row(EntityKey("user", "u-2"),
                      {"name": "bob", "headline": "头衔\n第二行 -- 也在",
                       "follower_count": None, "answer_count": 2})
        store.put_row(EntityKey("user", "u-3"),
                      {"name": "carol", "headline": "第三条", "follower_count": 4})
        # ③ 一条 article：`like_count` 空值，标题里带 `--` 与换行
        store.put(EntityKey("article", 7001),
                  row={"author_id": "u-1", "title": "标题 -- 破折号\n第二行",
                       "excerpt": "摘要\n第二行 -- 也在", "like_count": None},
                  vector=_vector("article 的正文"))
        # ④ **三次"换掉同一身份"** ⇒ 3 条墓碑 + 3 条死向量记录（C-6 要的正是这 3 条；
        #    这条路径自己会把旧索引项下掉 ⇒ 它们**不**留旧条目）
        for src_id, voteup in ((1001, 8), (1002, None), (1003, 4)):
            store.put(EntityKey("answer", src_id),
                      row=_answer_row(voteup_count=voteup),
                      vector=_vector(f"第二版 {src_id}"))
        # ⑤ 一次**删**（user 没有向量投影 ⇒ 不添死向量记录）：提交之后的索引清理被掐掉
        #    ⇒ 2 条墓碑旧项（主键 + follower_count）。C-1 的"含墓碑旧项"那一格靠它才非零。
        with monkeypatch.context() as patched:
            patched.setattr(MultiModelStore, "_unindex_row",
                            lambda self, key, row_id, payload=None: None)
            store.delete_many([EntityKey("user", "u-3")])
    finally:
        store.close()
    return path


def _make_minimal_store(path: Path, monkeypatch) -> Path:
    """C-2 的库：**每行恰好 1 条索引条目**（只写主键；`created_at` 留空）+ **1 条墓碑旧项**。

    `question` 声明的索引只有 `created_at` 一列，这里不给它 ⇒ 每一行只进主键树。
    `title` 是**没声明索引**的列（写它是为了让"这不是一行空数据"看得出来）。
    墓碑来自一次**删**（不是"换掉"）：换掉会同时写下新行的那一条，条目总数不变，
    "1 条墓碑 ⇒ 少 1 条旧项"那种账就看不出来了。

    ⚠️ **正常删除会自己把索引项下掉**（`delete_many` 提交之后的 `_unindex_row`）——
    "墓碑旧项"只在崩溃/半写那一格才残留，所以这里把提交之后的那一步掐掉一次，
    让盘上落成"提交已翻、索引没跟"（`tests/test_delete_many.py` 用 `_pause_after_flip`
    复现的是同一格，那条路径没有这个钩子）。
    """
    store = loader.create_multimodel_store(path, embedding=_model())
    try:
        for src_id in (3001, 3002, 3003, 3004, 3005):
            store.put_row(EntityKey("question", src_id), {"title": f"问题 {src_id}"})
        with monkeypatch.context() as patched:
            patched.setattr(MultiModelStore, "_unindex_row",
                            lambda self, key, row_id, payload=None: None)
            store.delete_many([EntityKey("question", 3003)])
    finally:
        store.close()
    return path


# ---------------------------------------------------------------- 夹具：env / 读数


class Env:
    """一个 `app.db`（alice=admin）+ 一个绑着某个库的 session，加上跑 CLI 的口。"""

    def __init__(self, app_db: Path, principal: int, store: Path, cli) -> None:
        self.app_db = app_db
        self.principal = principal
        self.store = store
        self.bound = None
        self.cli = cli
        self.bind(store)

    def bind(self, store: Path) -> None:
        """把 session **绑到**这个库（一个 app.db 只服务一个 store；换库要换绑定）。"""
        appdb.write_session(self.app_db, self.principal, store=str(store))
        self.bound = store

    def compact(self, *argv: str, store: Path | None = None):
        target = self.store if store is None else store
        if target != self.bound:
            self.bind(target)
        return self.cli("mm-compact", "--store", str(target),
                        "--app-db", str(self.app_db), *argv)


@pytest.fixture
def cli(capsys, monkeypatch):
    """跑一次 `cli.main()`，回调里拿 `(code, stdout, stderr)`（与既有 CLI 用例同一套）。"""
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


def _env(tmp_path: Path, cli, store: Path) -> Env:
    app_db = tmp_path / "appdata" / "app.db"
    principal = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    return Env(app_db=app_db, principal=principal, store=store, cli=cli)


@pytest.fixture
def real(tmp_path, cli, monkeypatch) -> Env:
    return _env(tmp_path, cli, _make_real_store(tmp_path / "store", monkeypatch))


@pytest.fixture
def minimal(tmp_path, cli, monkeypatch) -> Env:
    return _env(tmp_path, cli, _make_minimal_store(tmp_path / "min", monkeypatch))


def _engine_readings(path: Path) -> dict:
    """引擎读数（**只读句柄**，一个字节都不写）——C-1 的对拍来源。

    实体那一行取 `column_statistics()` 的 `n_docs` / `n_live` / `n_deleted`
    （`mm-stats` 同源，与 `mm-compact` 自己的求和**两条路**）；
    索引那一行按 `(kind, 声明过的列)` 逐棵树读 `index_entries`，再用
    "活行里这一列有值"的行数算"重建后应当是多少"。
    """
    store = MultiModelStore(path, recover="report")
    try:
        kinds = store.kinds()
        statistics = store.column_statistics()
        entries = 0
        expected = 0
        for kind in kinds:
            rows = [row for _key, row in store.all_rows(kind)]
            for column in (PK_COLUMN,) + store.indexed_columns(kind):
                entries += int(store.index_entries(kind, column))
                expected += sum(1 for row in rows if row.get(column) is not None)
        vector_rows = int(store.vector_rows)
        vector_live = len(store.vector_live_rows())
        return {
            "head": int(store.head),
            "rows_total": int(statistics.n_docs),
            "rows_live": int(statistics.n_live),
            "rows_deleted": int(statistics.n_deleted),
            "index_entries": entries,
            "index_expected": expected,
            "index_stale": entries - expected,
            "vector_rows": vector_rows,
            "vector_live": vector_live,
            "vector_dead": vector_rows - vector_live,
            "dead_records": len(store.vector_dead_records()),
            "orphan_tail": int(store.orphan_tail_bytes()),
        }
    finally:
        store.close()


def _live_rows(path: Path) -> dict[str, int]:
    """逐 kind 的活行数（C-2 要的"逐项不变"就是这个字典）。"""
    store = MultiModelStore(path, recover="report")
    try:
        return {kind: int(store.live_rows(kind)) for kind in store.kinds()}
    finally:
        store.close()


def _indexed_columns(path: Path) -> dict[str, tuple[str, ...]]:
    """`kind → 声明过索引的列`（夹具里"行数 × 列数"那个上界要用它算）。"""
    store = MultiModelStore(path, recover="report")
    try:
        return {kind: tuple(store.indexed_columns(kind)) for kind in store.kinds()}
    finally:
        store.close()


def _files(path: Path) -> dict[str, tuple[int, int]]:
    """目录里每个文件的 `(size, mtime_ns)`。契约是"一个字节都不改"，钉的就是这两个数。"""
    return {item.name: (item.stat().st_size, item.stat().st_mtime_ns)
            for item in sorted(Path(path).iterdir()) if item.is_file()}


# ---------------------------------------------------------------- 输出解析


_COUNT = r"([\d,]+)"
_LIVE_DELETED = re.compile(rf"活 {_COUNT} · 已删 {_COUNT}")
_STALE = re.compile(rf"含墓碑旧项 {_COUNT} —— 可回收")
_LIVE_DEAD = re.compile(rf"活 {_COUNT} · 死 {_COUNT}")
_RECLAIMABLE = re.compile(rf"可回收 {_COUNT}")
_ACCOUNT_ROW = re.compile(r"^  (实体行|索引条目|向量行|死向量记录|孤儿尾巴)\s+([\d,]+)(.*)$")


def _num(text: str) -> int:
    return int(text.replace(",", ""))


def _one(pattern: re.Pattern, text: str, *, what: str, out: str) -> re.Match:
    found = pattern.search(text)
    assert found is not None, f"账里没有{what}：{text!r}\n{out}"
    return found


def _account(out: str) -> dict:
    """把可见输出里的账解析成 `{标签: {...}}`。

    **按标签定位**（不按行号）：多一行/少一行会让这里当场红，而不是静默读错一行。
    同名的行出现两次也算红——"哪个才是账"必须唯一。
    """
    rows: dict[str, str] = {}
    for line in out.splitlines():
        found = _ACCOUNT_ROW.match(line)
        if found is None:
            continue
        label = found.group(1)
        assert label not in rows, f"账里 {label} 出现了两次：\n{out}"
        rows[label] = line
    assert set(rows) == {"实体行", "索引条目", "向量行", "死向量记录", "孤儿尾巴"}, \
        f"账的五行不齐：{sorted(rows)}\n{out}"

    live_deleted = _one(_LIVE_DELETED, rows["实体行"], what="活/已删", out=out)
    stale = _one(_STALE, rows["索引条目"], what="含墓碑旧项", out=out)
    live_dead = _one(_LIVE_DEAD, rows["向量行"], what="活/死", out=out)
    reclaimable = _one(_RECLAIMABLE, rows["死向量记录"], what="可回收（死向量）", out=out)
    entity_total = _ACCOUNT_ROW.match(rows["实体行"]).group(2)
    index_total = _ACCOUNT_ROW.match(rows["索引条目"]).group(2)
    vector_total = _ACCOUNT_ROW.match(rows["向量行"]).group(2)
    dead_records = _ACCOUNT_ROW.match(rows["死向量记录"]).group(2)
    orphan = _ACCOUNT_ROW.match(rows["孤儿尾巴"]).group(2)
    return {
        "rows_total": _num(entity_total),
        "rows_live": _num(live_deleted.group(1)),
        "rows_deleted": _num(live_deleted.group(2)),
        "index_entries": _num(index_total),
        "index_stale": _num(stale.group(1)),
        "vector_rows": _num(vector_total),
        "vector_live": _num(live_dead.group(1)),
        "vector_dead": _num(live_dead.group(2)),
        "dead_records": _num(dead_records),
        "dead_reclaimable": _num(reclaimable.group(1)),
        "orphan_tail": _num(orphan),
    }


# ---------------------------------------------------------------- C-1：账与实测一致


def test_c1_every_number_in_the_account_equals_the_engine_reading(real):
    """**C-1**：账里每个数字与对应引擎读数**逐项相等**（比的是**重建前**那一刻）。

    红的样子（spec §6 点名的那一个）：把 `vector_rows` 写成 `live_rows` ⇒
    「向量行」那一格的"活"变成总量；把 `已删` 写成 0 ⇒ 这一条当场红。
    另一条红法：账在**重建之后**才读（拿跑完再读的读数去对，`index_entries` 少一截）。

    同时断"这个夹具不是平凡的"：空值真的让索引欠账、墓碑真的产生旧条目——
    否则 `index_stale == 0` 会让"含墓碑旧项"那一格恒真。
    """
    before = _engine_readings(real.store)
    assert before["rows_deleted"] > 0, f"夹具前提：要有墓碑（旧条目才有来源）：{before}"
    assert before["index_stale"] > 0, f"夹具前提：要有可回收的旧条目：{before}"
    # 「活行 × 声明的列数」是这个夹具的**上界**；低于它就说明有空值落在被索引的列上
    # （真库同形：1,756 行按声明该有 5,436 条，实测 5,276 条 ⇒ 160 个空格）。
    live = _live_rows(real.store)
    indexed = _indexed_columns(real.store)
    upper = sum(count * (1 + len(indexed[kind])) for kind, count in live.items())
    assert before["index_expected"] < upper, (before, live, indexed)
    assert before["index_expected"] < before["index_entries"], before

    code, out, err = real.compact()
    assert code == 0, (out, err)
    account = _account(out)

    assert (account["rows_total"], account["rows_live"], account["rows_deleted"]) == (
        before["rows_total"], before["rows_live"], before["rows_deleted"]), out
    assert account["index_entries"] == before["index_entries"], out
    assert account["index_stale"] == before["index_stale"], out
    assert (account["vector_rows"], account["vector_live"], account["vector_dead"]) == (
        before["vector_rows"], before["vector_live"], before["vector_dead"]), out
    assert (account["dead_records"], account["dead_reclaimable"]) == (
        before["dead_records"], before["dead_records"]), out
    assert account["orphan_tail"] == before["orphan_tail"], out


# ---------------------------------------------------------------- C-2：回收真的发生


def _verify(path: Path):
    """`verify()` 的读数（只读句柄）。`structural` 里那几条就是"派生结构与事实来源对不上"。"""
    store = MultiModelStore(path, recover="report")
    try:
        return store.verify()
    finally:
        store.close()


def test_c2_one_tombstone_removes_exactly_one_index_entry_and_no_live_row(minimal):
    """**C-2（主判据）**：1 条墓碑 ⇒ `index_entries` 减少量 == 墓碑数；`live_rows` 逐项不变。

    红的样子：`--dry-run` 那种"只算不做"的实现被接成了默认行为（减少量 0）；
    或者顺手 `put` 了什么东西（`live_rows` 变了）。

    这个夹具的前提**先量出来**：每行恰好 1 条索引条目（`entries == rows_in`）、
    墓碑恰好 1 条（`rows_in - live == 1`）⇒ 减少量必须**恰好** 1。

    第二条读数（README §5 的主判据）：`verify().structural` 在回收前**报着**那条
    "索引里有 5 条条目、行段里有 4 行"的缺口，回收后必须空——"账说清了多少"与
    "结构真的对上了"是两件事，这里两件都要。
    """
    before = _engine_readings(minimal.store)
    live_before = _live_rows(minimal.store)
    assert before["rows_total"] - before["rows_live"] == 1, before     # 墓碑数 = 1
    assert before["index_entries"] == before["rows_total"], before     # 每行 1 条条目
    assert before["index_stale"] == 1, before                          # 恰好 1 条旧项
    assert live_before["question"] == 4, live_before
    assert sum(live_before.values()) == 4, live_before
    gaps = _verify(minimal.store).structural
    assert any("派生结构与事实来源对不上" in gap for gap in gaps), gaps

    code, out, err = minimal.compact()
    assert code == 0, (out, err)

    after = _engine_readings(minimal.store)
    tombstones = before["rows_total"] - before["rows_live"]
    assert before["index_entries"] - after["index_entries"] == tombstones, (before, after, out)
    assert _live_rows(minimal.store) == live_before, (before, after, out)
    assert after["index_entries"] == after["index_expected"], (after, out)
    assert after["index_stale"] == 0, (after, out)
    assert _verify(minimal.store).structural == (), out
    assert f"清除旧项 {tombstones:,} 条" in out, out


# ---------------------------------------------------------------- C-3：那句必须出现


def test_c3_the_visible_output_says_the_directory_will_not_shrink(real):
    """**C-3**：可见输出含「目录**不会变小**」那句（spec §2 逐字，含 `**`）。

    红的样子：把那句删掉（或只留"目录尺寸不变"的同义改写）⇒ 这一条当场红。
    两种形态都要有：默认形态（人读）与真跑之后的形态——"回收完成了"才是用户
    最容易误以为"目录该小了"的那一刻。
    """
    code, out, err = real.compact("--dry-run")
    assert code == 0, (out, err)
    assert "目录**不会变小**" in out, out
    assert SIZE_SENTENCE in out, out

    code, out, err = real.compact()
    assert code == 0, (out, err)
    assert SIZE_SENTENCE in out, out
    assert "结论：" in out and "下一步：" in out, out


# ---------------------------------------------------------------- C-4：只读句柄拒写


def test_c4_a_snapshot_store_is_refused_with_1_and_not_a_byte_moves(real, tmp_path):
    """**C-4**：带 `SNAPSHOT.json` 的库 ⇒ **1**，且文件 (`name`,`size`,`mtime_ns`) 集合不变。

    红的样子：在 `rebuild_indexes()` 之前自己判 `recover` 并"悄悄跳过"（退出码 0）；
    或者用 `recover="truncate"` 硬开（`SNAPSHOT.json` 会强制 report，但把标记删了
    再跑就真会写）——消息必须仍是引擎 `_refuse_write` 的那一句原话。
    """
    snapshot = tmp_path / "snap"
    shutil.copytree(real.store, snapshot)
    (snapshot / "SNAPSHOT.json").write_text('{"opens_with": "report"}', encoding="utf-8")
    before = _files(snapshot)

    code, out, err = real.compact(store=snapshot)

    assert code == 1, (out, err)
    assert "recover=\"report\"" in err and "绝对禁写" in err, err   # 引擎那句原话
    assert "rebuild_indexes" in err, err                          # 点名拒绝的是哪个写入口
    assert "账（重建前）" not in out, f"拒写之前不该先打半份账：{out}"
    assert _files(snapshot) == before, "只读库上被改动了文件（含 mtime）"


# ---------------------------------------------------------------- C-5：dry-run 不动字节


def test_c5_dry_run_changes_not_a_byte_but_the_account_is_there(real):
    """**C-5**：`--dry-run` 一个字节不改（文件集合与 `head` 不变），但账在。

    红的样子：`--dry-run` 走正常句柄 ⇒ 开库就 `_recover()` 截孤儿尾巴 / 写 `LOCK`
    的持有者记录（文件集合与 mtime 当场变）；或者"只算不做"里漏了打印。
    """
    before = _files(real.store)
    head_before = _engine_readings(real.store)["head"]

    code, out, err = real.compact("--dry-run")
    assert code == 0, (out, err)

    assert _files(real.store) == before, "`--dry-run` 改了盘上的字节"
    assert _engine_readings(real.store)["head"] == head_before, out
    account = _account(out)
    assert account["index_entries"] > 0 and account["rows_total"] > 0, out
    # 账是**重建前**的：`--dry-run` 之后索引条目一个没少
    assert account["index_entries"] == _engine_readings(real.store)["index_entries"], out


# ---------------------------------------------------------------- C-6：死向量日志不重写


def test_c6_the_dead_vector_log_is_never_rewritten(real):
    """**C-6**：3 条死向量 ⇒ `vector_dead.log` 的 `(size, mtime_ns)` 不变，且输出里有那 3 条。

    红的样子：谁哪天"顺手"把 `vector_dead.log` 重写一遍（v2 才做的事）——那条日志是
    **权威记账**（`commit.json` 自 T-d 起不再写 `vector_dead` 键），重写它等于造第二个
    提交点。这条判据钉的就是这个边界；同一条里还钉着"行段 / 向量段也不重写"（v1 的
    另外两格"不回收"）：**既有文件**逐文件比 `(size, mtime_ns)`。

    ⚠️ 允许**新增**的只有 0 字节的空段占位：`rebuild_indexes()` 走 `_index_for_write()`
    → `_fill_index()` → `_rows_of()`，而后者是 `create=not p.exists()` ⇒ 一个**从来没有
    行段**的 kind 会多出一个 0 字节的 `<kind>.rows`（与 R3 里 `mm-info` 那个洞同源）。
    这里把这条边界量出来而不是假装它不存在：新增的文件**必须是 0 字节**（有字节就等于
    往行段里写东西了）。要让它彻底不出现得改 `multimodel.py`，不在本次改动的三个文件里
    ——`data/mm_demo` 的六个 kind 全都有段，所以真库上看不到这一格。
    """
    log = real.store / DEAD_LOG
    assert log.is_file(), f"夹具前提：这个库有死向量记录（{DEAD_LOG} 要在）"
    before_bytes = (log.stat().st_size, log.stat().st_mtime_ns)
    before_files = _files(real.store)
    # v1 承诺"字节一个不改"的那几族文件（派生索引与目录锁除外）
    immutable = {name: stat for name, stat in before_files.items()
                 if not name.startswith(_DERIVED_PREFIX) and name not in _ALLOWED}
    assert DEAD_LOG in immutable, sorted(immutable)
    assert "answer.rows" in immutable and immutable["answer.rows"][0] > 0, sorted(immutable)

    before = _engine_readings(real.store)
    assert before["dead_records"] == 3, before          # 夹具前提：**恰好** 3 条

    code, out, err = real.compact()
    assert code == 0, (out, err)

    after_bytes = (log.stat().st_size, log.stat().st_mtime_ns)
    assert after_bytes == before_bytes, (
        f"{DEAD_LOG} 被重写了：{(before_bytes, after_bytes)}")

    after_files = _files(real.store)
    changed = {name: (immutable[name], after_files.get(name))
               for name in immutable if after_files.get(name) != immutable[name]}
    assert changed == {}, f"行段 / 向量段 / 版本账里有**既有文件**被改动了：{changed}"
    grown = {name: after_files[name] for name in set(after_files) - set(before_files)
             if not name.startswith(_DERIVED_PREFIX)}
    assert all(size == 0 for size, _mtime in grown.values()), (
        f"新增了有内容的文件（那就不是「只回收派生结构」了）：{grown}")

    account = _account(out)
    assert account["dead_records"] == 3, out
    assert account["dead_reclaimable"] == 3, out
    assert "可回收 3" in out, out
    assert "日志不重写" in out, out


# ---------------------------------------------------------------- 其它契约


def test_the_json_form_carries_the_same_numbers_and_nulls_are_not_zeros(real):
    """`--json` 与默认形态**同一份读数**；`--dry-run` 没测到的量给 `null`，不给 0。

    红的样子：`--json` 自己再算一遍（两次读数会漂）；或者把"重建后条目数"在没有重建
    时写成 0——0 会被读成"重建完一棵索引都没有"，那是编出来的数。
    """
    code, out, err = real.compact("--json")
    assert code == 0, (out, err)
    payload = json.loads(out)                            # `--json` ⇒ 整份可解析
    assert payload["dry_run"] is False
    assert payload["index"]["stale"] > 0, payload        # 夹具前提：真有旧项
    # 清掉的条数 == 账上那条"含墓碑旧项"（同一个数，不是两处各算一遍）
    assert payload["reclaimed"]["index_entries"] == payload["index"]["stale"], payload
    assert payload["reclaimed"]["index_entries_after"] is not None
    assert payload["reclaimed"]["index_entries_after"] < payload["index"]["entries"], payload
    assert payload["size_note"] == SIZE_SENTENCE
    assert payload["dir_will_shrink"] is False
    assert payload["vector_dead_records"]["log_rewritten"] is False
    assert payload["vector_dead_records"]["records"] == 3
    assert payload["entities"]["total"] == payload["entities"]["live"] + payload["entities"]["deleted"]

    code, dry, err = real.compact("--dry-run", "--json")
    assert code == 0, (dry, err)
    dried = json.loads(dry)
    assert dried["dry_run"] is True
    assert dried["reclaimed"]["index_entries_after"] is None, "没做的事不许写 0"
    assert dried["reclaimed"]["index_entries"] is None, "没做的事不许写 0"
    # 两次是同一份库：真跑已经把旧项清掉了 ⇒ dry-run 那次看到的索引就是"真跑之后"那个数，
    # 而实体 / 向量 / 死向量记录 / 孤儿尾巴四项**逐项相同**（回收只动派生索引）。
    assert dried["index"]["entries"] == payload["reclaimed"]["index_entries_after"], (dried, payload)
    assert dried["index"]["stale"] == 0, dried
    for key in ("entities", "vectors", "vector_dead_records", "orphan_tail_bytes"):
        assert dried[key] == payload[key], (key, dried[key], payload[key])


def test_a_directory_that_is_not_a_store_is_refused_with_1(real, tmp_path):
    """库打不开 ⇒ **1**（不是 3：这是数据状态，与 doc 库 `--data-dir` 不存在同一档）。"""
    empty = tmp_path / "not-a-store"
    empty.mkdir()
    code, out, err = real.compact(store=empty)
    assert code == 1, (out, err)
    assert "schema.json" in err, err


def test_a_busy_store_stops_the_write_but_not_the_account(real):
    """别人占着这个库：真跑 ⇒ **2**（先拿锁），`--dry-run` 照旧出账（report 不取锁）。

    这一条钉的是"真跑在写之前先拿锁"这件事本身：把真跑也改成 `recover="report"`
    的话退出码会变成 0，而两个进程同时动手会各自删一遍索引。
    `--dry-run` 不报忙是**刻意的**：report 模式存在的理由就是诊断一个正被写进程
    占着的库（它一个字节都不写，读到的是盘上现有的字节）。
    """
    holder = MultiModelStore(real.store)
    try:
        code, out, err = real.compact()
        assert code == 2, (out, err)
        assert "占用" in err, err

        code, out, err = real.compact("--dry-run")
        assert code == 0, (out, err)
        assert _account(out)["index_entries"] > 0, out
    finally:
        holder.close()
