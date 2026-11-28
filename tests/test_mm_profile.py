"""`mm-profile` 的判据（研究面 05；spec `docs/superpowers/specs/research/05-explore.md`，
计划 `docs/superpowers/plans/research/05-explore.md` 的 A-01…A-34）。

**A-37 / A-38 是 05 的审查（`docs/reviews/research/05-explore.md` 的 P0-1 / M5）
之后补的**：那两条断 `note` / `why` 的**语义随读数变**（审查实测：把
`structured_missing` 的因果改成相反的话，原来 72 条全绿）。

## 这份用例的两个库

* **夹具**（`tmp_path` 里现造）：**六类俱全**，并刻意造了真库上**恒真**的三种状态——
  `commits.log` 有空洞（seq 2 没有入库时间）、一条**死向量**（同一身份换一次向量）、
  一条**墓碑行**（删掉一个用户，而它正好是全部回答的作者 ⇒ 那些外键跟着悬空）。
  没有它们，`commits = head`、`dead = 0`、`dangling` 用 `rows_in` 也不会红（计划 §3 的第 ③ 形态）。
  夹具正文按 D-84 带**换行**、带 `--`、并有**空串**（与 NULL 分开）。
* **真库** `_scratch/bge/mm`（工作库，不进仓）：计划 §6 的 19 条黄金读数**逐条对**。
  它不在本机就**跳过**，不是红。

## 每条判据的"红的样子"写在用例的 docstring 里

改坏哪一行会红——那是给人看的，不是给 pytest 看的。
"""

from __future__ import annotations

import hashlib
import json
import pathlib
from collections import Counter

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.mmcmd import profile
from sentidb.multimodel import (DeleteOp, EdgeOp, MultiModelStore, PutOp, RowOp)
from sentidb.relational import loader

ROOT = pathlib.Path(__file__).resolve().parents[1]
REAL_STORE = ROOT / "_scratch" / "bge" / "mm"
REAL_APP_DB = ROOT / "_scratch" / "bge" / "app.db"

DIM = 8

#: 夹具的固定入库时间（**不写墙钟**：判据要能算准 `span_seconds`，也要能两次逐字节相同）。
#: 起点取 2020-01-01T00:00Z —— 这样"内容时间"（下面那几条 2020 年的行）落在同一量级，
#: `newest_gap_days` 才是一个能算准的数。
#: **seq 2 刻意不给**：`head` 会走到 6，而 `commits.log` 里只有 5 条 ⇒ 观测窗有空洞。
STAMPS = {1: 1_577_836_800, 3: 1_577_836_900, 4: 1_577_837_000,
          5: 1_577_837_100, 6: 1_577_837_200}
#: 夹具观测窗的跨度（秒）：`last - first`。
FIXTURE_SPAN = STAMPS[6] - STAMPS[1]
#: 夹具 `head`（钻掉的 seq 2 不回填，下一个号照常前进 —— spec-1 §6.1 允许）。
FIXTURE_HEAD = 6

# 北京时间 2020-01-01 23:30 / 2020-01-02 00:30：**北京**是两天，**UTC** 是同一 1 天
# （15:30Z 与 16:30Z 都在 01-01）⇒ 按 UTC 切日会把 `covered_days` 少数一天。
BEIJING_LATE_DAY1 = 1577892600
BEIJING_EARLY_DAY2 = 1577896200
#: 比首次入库还新 10 天的时间戳 ⇒ `newest_gap_days == -10.0`（时钟错/未来时间）。
FUTURE_TS = STAMPS[1] + 10 * 86400


def _hex_id(value: int) -> str:
    """32 位 hex（与真库 `user.src_id` 同一形状：`identity_mismatch` 要它）。"""
    return f"{value:032x}"


AUTHOR = _hex_id(0xAA0000)
#: 夹具里 30 个正例 ⇔ `bot_detection` 变 `yes` 的那一档（A-22 用第二份夹具）。
BOT_POSITIVES = 30


def _snapshot(path: pathlib.Path) -> list[tuple[str, int, str]]:
    """目录的逐文件快照（名字 / 字节数 / sha256）——`A-34` 的"只读"读数。"""
    out = []
    for item in sorted(path.iterdir()):
        if item.is_file():
            out.append((item.name, item.stat().st_size,
                        hashlib.sha256(item.read_bytes()).hexdigest()))
    return out


# ---------------------------------------------------------------- 夹具


def _make_fixture_store(path: pathlib.Path, monkeypatch, *,
                        positives: int = 2, labels: int = 9) -> pathlib.Path:
    """六类俱全的夹具库；`head == 6`，`commits` 只有 5 条，一条死向量、一条墓碑行。

    逐条覆盖计划 T0 的难点（见模块 docstring）。**不封存图**（`put_many` 之后还要加边）。
    """
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)

    # ---- 第 2 笔提交**不写入库时间**：造 commits.log 的空洞 ----
    real_stamp = MultiModelStore._append_commit_stamp

    def fake_stamp(self, seq, at):
        if seq not in STAMPS:                 # 只有 seq 2 缺席
            return
        real_stamp(self, seq, STAMPS[seq])

    monkeypatch.setattr(MultiModelStore, "_append_commit_stamp", fake_stamp)
    try:
        # ---- 提交 1：1030 个普通用户 + 30 个"深挖"用户（同一批 = 一个提交点）----
        users: list[RowOp] = []
        for index in range(1030):
            row = {
                "url_token": f"tok-{index:05d}",
                "name": f"用户{index}",
                # 稀疏且**与分组无关**（`index % 70`）：不让 `headline` 在某个分层上
                # 碰巧凑出一个 ≥50pp 的缺失率差（那是夹具的巧合，不是数据的结构）。
                "headline": ("" if index < 10
                             else ("工程师" if index % 70 == 0 else None)),
                "gender": (index % 3) - 1,
                "is_org": 1 if index < 2 else 0,
                "is_vip": 1 if index < 40 else 0,
                "follower_count": 100 + (index % 3),
                "answer_count": index % 7,
                "articles_count": index % 5,
                "detail_state": "list",
                "depth": 1,
            }
            if index == 509:                  # 一个 86 万倍的重尾点（max/p50 = 1e7）
                row["follower_count"] = 10 ** 9
            users.append(RowOp(EntityKey("user", _hex_id(0xAA0000 + index)), row))
        for index in range(30):
            # **只有这 30 个人缺 follower_count / answer_count / articles_count** ⇒
            # `structured_missing`（detail_state=full 30/30 vs list 0/1029）。
            # 30 是 `MIN_STRATUM_ROWS`：两组都得有样本，缺失率差才叫"分层"。
            users.append(RowOp(EntityKey("user", _hex_id(0xBB0000 + index)), {
                "url_token": f"full-{index}", "name": f"深挖{index}",
                "gender": 0, "is_org": 0, "is_vip": 0,
                "detail_state": "full", "depth": 0}))
        store.put_many(users)

        # ---- 提交 2：question / article / pin / answer（行 + 向量一起）----
        def vector(text: str) -> list[float]:
            return [float(value) for value in model.embed([text])[0]]

        batch = []
        for question_id, title in ((900001, "问题一：含 -- 与换行\n第二行"),
                                   (900002, "问题二")):
            # question 的正文列在 `vector_text` 里 ⇒ 它必须有向量（否则被算成缺投影）
            stamp = STAMPS[1] + (question_id - 900001) * 60
            batch.append(PutOp(EntityKey("question", question_id),
                               {"title": title, "created_at": stamp,
                                "updated_at": stamp}, vector(title)))

        for index in range(2):
            article_id = 800001 + index
            excerpt = f"文章正文{'一' if index == 0 else '二'}"
            stamp = STAMPS[1] + (article_id - 800001 + 1) * 60
            batch.append(PutOp(EntityKey("article", article_id), {
                "author_id": _hex_id(0xAA0000 + index + 1),
                "title": f"文章{index}",
                "excerpt": excerpt,
                "created_at": stamp, "updated_at": stamp,
                "like_count": 1 + index,
                # voteup_count / comment_count 不给 ⇒ 全空（`all_null`）
                "is_paid": index,
            }, vector(excerpt)))

        pin_rows = (
            (600001, _hex_id(0xAA0000 + 2), "想法一", 2, 0, 0, None, "normal"),
            (600002, _hex_id(0xAA0000 + 3), "转发的想法", 0, 1, 1, 600001, "muted"),
            (600003, _hex_id(0xAA0000 + 4), "指向不存在的想法", 3, 0, 0, 600999,
             "normal"),
        )
        for (pin_id, author, body, like, comment, repin, source, state) in pin_rows:
            stamp = STAMPS[1] + (pin_id - 600001 + 3) * 60
            batch.append(PutOp(EntityKey("pin", pin_id), {
                "author_id": author, "body_text": body,
                "created_at": stamp, "updated_at": stamp,
                "like_count": like, "comment_count": comment,
                "reaction_count": like, "repin_count": repin,
                "source_pin_id": source, "state": state, "is_deleted": 0,
            }, vector(body)))

        # 回答：`positives` 个 `is_collapsed=1`；第 3 条正文是**空串**（不写向量 ⇒
        # 缺投影）；第 1/2 条是两个跨日时间；第 5 条比首次入库还新（时钟告警）。
        for index in range(labels):
            answer_id = 700001 + index
            body = f"回答正文 {index}\n第二行 -- 双横线"
            created = STAMPS[1] + 3600 + index
            if index == 0:
                created = BEIJING_LATE_DAY1
            elif index == 1:
                created = BEIJING_EARLY_DAY2
            elif index == 4:
                created = FUTURE_TS
            row = {
                "author_id": AUTHOR, "question_id": 900001,
                "body_text": body, "body_html": f"<p>第 {index} 段</p>",
                "created_at": created, "updated_at": created,
                "voteup_count": 10 * (index + 1), "comment_count": index % 3,
                "is_collapsed": 1 if index < positives else 0,
            }
            if index == 2:
                row["body_text"] = ""             # 空串 ≠ NULL（D-84 的"空值"）
                batch.append(RowOp(EntityKey("answer", answer_id), row))
            else:
                batch.append(PutOp(EntityKey("answer", answer_id), row,
                                   vector(body)))
        store.put_many(batch)

        # ---- 提交 3：同一身份换一条向量 ⇒ 旧向量变死行（`dead == 1`）----
        swap_id = 700001 + labels - 1             # 最后一条回答换向量
        store.put(EntityKey("answer", swap_id),
                  row={"author_id": AUTHOR, "question_id": 900001,
                       "body_text": "换过的正文", "body_html": "<p>换过</p>",
                       "created_at": STAMPS[1] + 3600 + swap_id - 700001,
                       "updated_at": STAMPS[1] + 3600 + swap_id - 700001,
                       "voteup_count": 1, "comment_count": 0,
                       "is_collapsed": 0},
                  vector=vector("换过的正文"))

        # ---- 提交 4：两条 follow 边（图不为空，`local_subgraph` 才有一条正例）----
        store.put_many([EdgeOp("follow", _hex_id(0xAA0000 + 1), _hex_id(0xAA0000 + 2)),
                        EdgeOp("follow", _hex_id(0xAA0000 + 3), _hex_id(0xAA0000 + 4))])

        # ---- 提交 5：再观测一条（让 `commits` 有第 4 条，且 span 有值）----
        store.put(EntityKey("answer", 700001 + labels),
                  row={"author_id": AUTHOR, "question_id": 900002,
                       "body_text": "后补的一条", "body_html": "<p>后补</p>",
                       "created_at": STAMPS[1] + 86400,
                       "updated_at": STAMPS[1] + 86400,
                       "voteup_count": 0, "comment_count": 0,
                       "is_collapsed": 0},
                  vector=vector("后补的一条"))

        # ---- 提交 6：删掉作者本人 ⇒ 墓碑行 + 全部回答的 author_id 悬空 ----
        store.delete_many([DeleteOp(EntityKey("user", AUTHOR))])
    finally:
        monkeypatch.setattr(MultiModelStore, "_append_commit_stamp", real_stamp)
    store.close()
    return path


class Env:
    """一个 app.db（admin alice）+ 一个夹具库；`run()` 走真正的 CLI 分派。"""

    def __init__(self, store_path, app_db, principal, cli) -> None:
        self.store_path = store_path
        self.app_db = app_db
        self.principal = principal
        self._cli = cli

    def bind(self, store_path) -> None:
        """把唯一的 session 绑到这个库（一个 app.db 只服务一个 store）。"""
        for other in appdb.session_principals(self.app_db):
            if other != self.principal:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, self.principal, store=str(store_path))

    def run(self, *argv: str, store=None):
        target = self.store_path if store is None else store
        return self._cli("mm-profile", "--store", str(target),
                         "--app-db", str(self.app_db), *argv)


@pytest.fixture
def cli(capsys, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str):
        code = main([str(item) for item in argv])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture
def env(tmp_path, cli, monkeypatch) -> Env:
    app_db = tmp_path / "appdata" / "app.db"
    principal = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    store_path = _make_fixture_store(tmp_path / "store", monkeypatch)
    environment = Env(store_path, app_db, principal, cli)
    environment.bind(store_path)
    return environment


def _readings(store_path) -> dict:
    """直接用只读句柄取一份读数（`payload()` 不碰 app.db）。"""
    store = MultiModelStore(store_path, recover="report")
    try:
        return profile.payload(store)
    finally:
        store.close()


def _readings_with_private(store_path) -> dict:
    store = MultiModelStore(store_path, recover="report")
    try:
        return profile.readings(store)
    finally:
        store.close()


def _json_of(text: str) -> dict:
    return json.loads(text)


def _gaps(payload: dict) -> Counter:
    return Counter(gap["code"] for gap in payload["gaps"])


def _column(payload: dict, kind: str, column: str) -> dict:
    for item in payload["columns"]:
        if item["kind"] == kind and item["column"] == column:
            return item
    raise AssertionError(f"覆盖段里没有 {kind}.{column}")


def _verdict(payload: dict, ident: str) -> dict:
    for item in payload["answerability"]:
        if item["id"] == ident:
            return item
    raise AssertionError(f"可问性段里没有 {ident}")


# ---------------------------------------------------------------- 真库读数（计划 §6）


needs_real_library = pytest.mark.skipif(
    not (REAL_STORE / "commit.json").is_file() or not REAL_APP_DB.is_file(),
    reason="真库 _scratch/bge/mm 不在本机（那是工作库，不进仓）")


@pytest.fixture(scope="module")
def real_payload() -> dict:
    if not (REAL_STORE / "commit.json").is_file():
        pytest.skip("真库 _scratch/bge/mm 不在本机")
    store = MultiModelStore(REAL_STORE, recover="report")
    try:
        return profile.payload(store)
    finally:
        store.close()


@pytest.fixture
def real_json_text(cli) -> str:
    """真库上**一次** `--json`（下面所有读数都从这一份来，避免反复开库）。"""
    if not (REAL_STORE / "commit.json").is_file() or not REAL_APP_DB.is_file():
        pytest.skip("真库 _scratch/bge/mm 不在本机")
    code, out, err = cli("mm-profile", "--store", REAL_STORE,
                         "--app-db", REAL_APP_DB, "--json")
    assert code == 0, f"真库上 --json 没跑通：{code}\n{err}"
    return out


@pytest.fixture
def real_json(real_json_text) -> dict:
    return _json_of(real_json_text)


@pytest.fixture
def real_human(cli) -> str:
    if not (REAL_STORE / "commit.json").is_file() or not REAL_APP_DB.is_file():
        pytest.skip("真库 _scratch/bge/mm 不在本机")
    code, out, err = cli("mm-profile", "--store", REAL_STORE,
                         "--app-db", REAL_APP_DB)
    assert code == 0, f"真库上人读形态没跑通：{code}\n{err}"
    return out


# ---------------------------------------------------------------- T0：夹具自检


def test_t0_the_fixture_has_the_three_states_the_real_library_does_not(env):
    """**T0-1（语义杀）**：夹具必须同时满足三条，否则后面的判据全是恒真。

    `commits != head`（提交点有空洞）/ `vector_rows != vector_live`（有死向量）/
    `rows_in(kind) != live_rows(kind)`（有墓碑行）。

    红的样子：任何一条不成立 ⇒ 本文件其余的读数判据在这台机器上证明不了任何东西。
    """
    locked = MultiModelStore(env.store_path)
    try:
        head = locked.head
        stamps = [seq for seq in range(1, head + 1)
                  if locked.committed_at(seq) is not None]
        rows_in = locked.rows_in("user")
        live = locked.live_rows("user")
        vector_rows = locked.vector_rows
        vector_live = len(locked.vector_live_rows())
        dead = len(locked.vector_dead_records())
    finally:
        locked.close()
    assert head == FIXTURE_HEAD, f"夹具的 head 应当是 {FIXTURE_HEAD}，实际 {head}"
    assert len(stamps) == FIXTURE_HEAD - 1, (
        f"夹具的 commits.log 必须有空洞（{FIXTURE_HEAD - 1} 条 vs head {FIXTURE_HEAD}）："
        f"{stamps}")
    assert vector_rows != vector_live and dead == 1, (
        f"夹具必须有**一条**死向量：rows={vector_rows} live={vector_live} dead={dead}")
    assert rows_in != live, (
        f"夹具必须有一条墓碑行：rows_in={rows_in} live={live}")


# ---------------------------------------------------------------- T1：覆盖段


@needs_real_library
def test_a01_missing_is_live_minus_present_not_count_of_none(real_payload):
    """**A-01（语义杀）**：`user.follower_count` 的 1100 / 39 / 1139。

    红的样子：把 `n_missing` 写成 `count(None)`（在已经跳过 `None` 的 `present` 上数）
    ⇒ 39 变 0；把 `n_present` 当 `n_live` ⇒ 分母写成 1100。
    """
    row = _column(real_payload, "user", "follower_count")
    assert (row["n_present"], row["n_missing"], row["n_live"]) == (1100, 39, 1139), row
    assert row["missing_rate"] == pytest.approx(39 / 1139, abs=1e-4)


def test_a01b_every_column_accounts_for_every_live_row(env):
    """**A-01 的第二半（夹具）**：`n_present + n_missing == n_live`，缺的是**墓碑行**。

    夹具删掉了作者用户（那条是墓碑）⇒ `n_live`（1028）比 `all_rows` 扫到的行少一行？
    不：`n_live` 是**活行**，`all_rows` 也跳过墓碑 ⇒ 两者相等；而用 `rows_in` 当分母会
    多出那一行墓碑。红的样子：把 `n_live` 换成 `rows_in` ⇒ `follower_count` 的
    `n_missing` 从 3 变 4。
    """
    payload = _readings(env.store_path)
    users = [item for item in payload["kinds"] if item["kind"] == "user"][0]
    assert users["rows_in"] == users["live"] + 1, (
        f"夹具的 user 应当有一条墓碑行：rows_in={users['rows_in']} live={users['live']}")
    for item in payload["columns"]:
        if item["state"] == "no_rows":
            continue
        assert item["n_present"] + item["n_missing"] == item["n_live"], item
    follower = _column(payload, "user", "follower_count")
    assert follower["n_live"] == users["live"]
    assert follower["n_missing"] == 30, (
        f"缺 follower_count 的只有那 30 个 full 用户；拿到 {follower['n_missing']} "
        f"说明分母用成了 rows_in（会多算那条墓碑）")


@needs_real_library
def test_a02_every_declared_column_is_a_cell_and_there_are_64(real_payload):
    """**A-02（语义杀）**：`len(columns) == sum(len(columns_of(kind)))`（本库 64）。

    红的样子：把 `state != "ok"` 的格过滤掉（"没数据就不给"）⇒ 44；只给"有值"的列 ⇒ 47。
    """
    assert len(real_payload["columns"]) == 64, len(real_payload["columns"])
    states = Counter(item["state"] for item in real_payload["columns"])
    assert states == {"ok": 44, "no_rows": 9, "all_null": 8,
                      "too_many_values": 3}, states


def test_a02b_cell_count_equals_the_declared_columns(env):
    """**A-02 的第二半（夹具/通用）**：一格都不许省。"""
    payload = _readings(env.store_path)
    store = MultiModelStore(env.store_path, recover="report")
    try:
        declared = sum(len(store.columns_of(kind)) for kind in store.kinds())
    finally:
        store.close()
    assert len(payload["columns"]) == declared == 64, (
        f"声明列 {declared} 个，覆盖段给了 {len(payload['columns'])} 个")
    # `state` 只许是契约里的那几个名字（页面按字面量对账）
    for item in payload["columns"]:
        assert item["state"] in profile.ABSENCE_STATES, item


@needs_real_library
def test_a03_all_null_and_no_rows_are_different_names(real_payload):
    """**A-03（语义杀）**：`user.voteup_count` 是 `all_null`（有 1139 行），`comment.*` 是 `no_rows`。

    红的样子：把 `all_null` 与 `no_rows` 判成同一支 ⇒ 前者变成 `"no_rows"`，而
    "1139 行一个值都没有"与"这一类一行都没有"是两句完全不同的话（后者才是"还没有行"）。
    """
    row = _column(real_payload, "user", "voteup_count")
    assert (row["state"], row["n_present"], row["n_live"]) == ("all_null", 0, 1139), row
    comment = [item for item in real_payload["columns"] if item["kind"] == "comment"]
    assert len(comment) == 9 and all(item["state"] == "no_rows" for item in comment)
    assert all(item["n_live"] == 0 for item in comment)


@needs_real_library
def test_a04_too_many_values_still_gives_exact_distinct(real_payload):
    """**A-04（语义杀）**：`user.src_id` 是 `too_many_values`，**并且** `n_distinct == 1139`。

    红的样子：照抄 `column_statistics` 那支（不同值过多 ⇒ `None`）⇒ 那一格消失、
    计数拿不到——而"1139 个不同值"正是这一列唯一有意义的读数。
    """
    row = _column(real_payload, "user", "src_id")
    assert row["state"] == "too_many_values", row["state"]
    assert row["n_distinct"] == 1139, row["n_distinct"]
    assert row["top_values"] is None and row["other"] is None
    # 三列超过上限：src_id / url_token / name（`name` 只有 1127 个不同值，但仍然超上限）
    over = {item["column"] for item in real_payload["columns"]
            if item["state"] == "too_many_values"}
    assert over == {"src_id", "url_token", "name"}, over
    assert _column(real_payload, "user", "name")["n_distinct"] == 1127


@needs_real_library
def test_a05_empty_string_is_not_null_and_null_is_not_zero(real_payload):
    """**A-05（语义杀）**：`user.headline` 的 418 个空串 / 0 个 NULL，`user.voteup_count`
    的 0 个空串 / 1139 个 NULL。

    红的样子：把 `""` 计进 `n_missing` ⇒ 第一条变 0/418（页面会说"418 个空值"而
    `voteup_count` 一个字不说——同一个词两个互斥含义，EC-03）。
    """
    headline = _column(real_payload, "user", "headline")
    assert (headline["n_empty"], headline["n_missing"]) == (418, 0), headline
    voteup = _column(real_payload, "user", "voteup_count")
    assert (voteup["n_empty"], voteup["n_missing"]) == (0, 1139), voteup


@needs_real_library
def test_a06_long_text_never_enters_top_values_and_is_detected_by_data(real_payload):
    """**A-06（语义杀）**：`answer.body_text` 的 `top_values is None` 且 `text_len.p50 == 931`。

    红的样子：把长文本判定写成"列名等于 body_text"（手写清单）⇒ 夹具里那列**改名**的
    正文（`test_a06b`）会漏；把正文全量打进 `top_values` ⇒ `data-pid` 进 stdout。

    ⚠️ 期望值从 **1035** 改成 **931**（2026-11-29 统一分位数口径时改的，判据本身没放宽：
    仍然是"这一列的长度中位数等于这个整数"，只是口径从 `.5` 进位换成 `floor`）。
    真库这一列 n=84 个有值行，`0.5 × (84-1) = 41.5`：旧的 `floor(x + 0.5)` 取下标 42
    （长度 1035），`floor` 取下标 41（长度 931）。两条命令现在都走
    `sentidb/numeric.py` 这一份实现，`mm-agg` 早就是这个数（`@len` 的 p50 一直是 931，
    `aggregate` 的模块 docstring 里那个 1035 是 spec §4.4 用旧口径算出来的读数）。
    """
    row = _column(real_payload, "answer", "body_text")
    assert row["top_values"] is None, row["top_values"]
    assert row["text_len"]["p50"] == 931, row["text_len"]
    assert row["long_text"] is True
    # `body_html` 也是这样被自动排除的（不需要第二份"哪些是长文本"的清单）
    assert _column(real_payload, "answer", "body_html")["top_values"] is None


def test_a06b_a_renamed_long_text_column_is_still_long_text(tmp_path):
    """**A-06 的第二半（语义杀）**：判定由**数据**算（p90 长度 > 64），不是列名清单。

    红的样子：写死 `("body_text", "body_html", "excerpt")` ⇒ 这一列（叫 `note`）
    会把 250 字的正文塞进 `top_values`。
    """
    path = tmp_path / "custom"
    store = MultiModelStore(path)
    store.create({"article": ("src_id", "author_id", "note", "rating")})
    long_text = "很长的正文" * 50               # 250 个字符
    store.put_row(EntityKey("article", 1), {"note": long_text, "rating": 1})
    store.put_row(EntityKey("article", 2), {"note": long_text, "rating": "abc"})
    store.close()
    payload = _readings(path)
    note = _column(payload, "article", "note")
    assert note["long_text"] is True and note["top_values"] is None, note
    assert note["text_len"]["p50"] == len(long_text)
    # 同一张表的 `rating` 混了数字与字符串 ⇒ `mixed`：计数照给、范围类字段不给
    rating = _column(payload, "article", "rating")
    assert rating["state"] == "mixed", rating["state"]
    assert rating["n_distinct"] == 2
    assert rating["min"] is None and rating["max"] is None, (
        "mixed 不许给范围字段（不许造一个'字符串比大小'的值）")
    # 它没有可比范围的读数，但计数与取值表照给
    assert rating["n_present"] == 2 and rating["top_values"] is not None


@needs_real_library
def test_a07_bucketed_columns_still_report_exact_distinct(real_payload):
    """**A-07（语义杀）**：`answer.created_at` 的 `n_distinct == 84`（**不是 0**）。

    红的样子：照抄 `column_statistics` 的分桶口径（`n_distinct = 0`）⇒ 这一格变成
    "没数"，而 84 个不同时间戳正是"每问恰好一答/每答一个时刻"的读数。
    """
    assert _column(real_payload, "answer", "created_at")["n_distinct"] == 84
    assert _column(real_payload, "answer", "voteup_count")["n_distinct"] == 67
    assert _column(real_payload, "user", "follower_count")["n_distinct"] == 750


def test_a08_two_runs_are_byte_identical(env):
    """**A-08（语义杀）**：同一份库跑两次 `--json` 逐字节相同（**不含墙钟**）。

    红的样子：加一个 `analyzed_at` / `seconds`；或用 `set` 迭代序拼 `top_values` /
    `missing_keys` / `gaps`（本夹具的列比真库少，但 `top_values` 的并列计数足够多）。
    """
    code_one, out_one, err_one = env.run("--json")
    code_two, out_two, err_two = env.run("--json")
    assert (code_one, code_two) == (0, 0), (err_one, err_two)
    assert out_one == out_two, "两次 --json 的输出不是逐字节相同"
    payload = _json_of(out_one)
    for banned in ("analyzed_at", "seconds", "generated_at", "elapsed"):
        assert banned not in payload, f"--json 里不许有墙钟字段：{banned}"


# ---------------------------------------------------------------- T2：时间段


@needs_real_library
def test_a09_min_max_come_from_real_sorting_not_row_order(real_payload):
    """**A-09（语义杀）**：`answer.created_at.min` 与现算的 min 逐字相等。

    真库的 `answer` 行序与时间序**不同**（第 1 行是 2025-12、末行是 2019-11，而 min 在
    2018-10）⇒ 用 `rows[0]` / `rows[-1]` 会当场错。
    """
    store = MultiModelStore(REAL_STORE, recover="report")
    try:
        values = [row["created_at"] for _key, row in store.all_rows("answer")]
    finally:
        store.close()
    row = [item for item in real_payload["temporality"]
           if item["kind"] == "answer" and item["column"] == "created_at"][0]
    assert row["min"] == min(values) and row["max"] == max(values), (
        row["min"], min(values), row["max"], max(values))
    assert row["min"] != values[0], "真库的行序与时间序本来不同：夹具/实现大概用错了"


def test_a10_commits_is_not_head(env):
    """**A-10（语义杀，只在本夹具上有效）**：`observation.commits == 5` 而 `head == 6`。

    红的样子：把 `commits` 写成 `head` ⇒ 5 变 6。真库上 1,2 连续 ⇒ 两种实现都等于 2
    （计划 §3 的形态 ③已注明本库是恒真），所以这条**只在有空洞的夹具上有效**。
    """
    payload = _readings(env.store_path)
    observation = payload["observation"]
    assert payload["head"] == FIXTURE_HEAD, payload["head"]
    assert observation["commits"] == FIXTURE_HEAD - 1, (
        f"commits 应当数到 {FIXTURE_HEAD - 1} 条（seq 2 没有入库时间），"
        f"实际 {observation['commits']}")
    assert observation["missing_seq"] == [2], observation["missing_seq"]
    assert observation["contiguous"] is False


@needs_real_library
def test_a10b_the_real_library_happens_to_be_contiguous(real_payload):
    """**A-10 的反面（基线，不是判据）**：真库 2 次提交连续 ⇒ 本库上这条判据恒真。"""
    assert real_payload["observation"]["commits"] == 2
    assert real_payload["observation"]["contiguous"] is True
    assert real_payload["observation"]["missing_seq"] == []


def test_a11_span_is_last_minus_first(env):
    """**A-11（语义杀）**：`contiguous is False` 且 `span_seconds == FIXTURE_SPAN`。

    红的样子：把 `contiguous` 恒写 `True`；或用 `head` 去推跨度（`FIXTURE_HEAD` 笔
    与 5 笔只差一笔，但夹具的固定时间戳让两个数不可能同时对上）。
    """
    payload = _readings(env.store_path)
    observation = payload["observation"]
    assert observation["span_seconds"] == FIXTURE_SPAN, (
        observation["span_seconds"], FIXTURE_SPAN)
    assert observation["first"] == STAMPS[1]
    assert observation["last"] == STAMPS[FIXTURE_HEAD]
    assert observation["contiguous"] is False


def test_a12_a_content_newer_than_the_first_commit_is_flagged(env):
    """**A-12（语义杀）**：夹具里有一条 `created_at` 晚于首次入库 ⇒ `newest_gap_days < 0`
    且 `clock_warning is True`。

    红的样子：把负值 `max(0, …)` 抹成 0（那样"时钟错了"就永远看不见）。
    """
    payload = _readings(env.store_path)
    row = [item for item in payload["temporality"]
           if item["kind"] == "answer" and item["column"] == "created_at"][0]
    assert row["max"] == FUTURE_TS, row["max"]
    assert row["newest_gap_days"] < 0, row["newest_gap_days"]
    assert row["newest_gap_days"] == pytest.approx(-10.0, abs=0.01)
    assert row["clock_warning"] is True


@needs_real_library
def test_a13_covered_days_slice_by_beijing_time(real_payload):
    """**A-13（语义杀）**：`answer.created_at.covered_days == 62`（北京时区切日）。

    红的样子：按 UTC 切日 ⇒ 跨日边界的两条会合并/拆开，62 变别的数（夹具里那对
    23:30 / 00:30 的行把这件事放大成 2 vs 1）。
    """
    row = [item for item in real_payload["temporality"]
           if item["kind"] == "answer" and item["column"] == "created_at"][0]
    assert row["covered_days"] == 62, row["covered_days"]


def test_a13b_utc_slicing_would_give_a_different_number(env):
    """**A-13 的第二半（语义杀，夹具）**：北京切日 2 天，UTC 切日 1 天。"""
    from datetime import datetime, timezone

    payload = _readings(env.store_path)
    row = [item for item in payload["temporality"]
           if item["kind"] == "answer" and item["column"] == "created_at"][0]
    beijing = {profile._day(BEIJING_LATE_DAY1), profile._day(BEIJING_EARLY_DAY2)}
    utc = {datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d")
           for value in (BEIJING_LATE_DAY1, BEIJING_EARLY_DAY2)}
    assert len(beijing) == 2 and len(utc) == 1, (beijing, utc)
    days = set()
    store = MultiModelStore(env.store_path, recover="report")
    try:
        for _key, answer in store.all_rows("answer"):
            value = answer.get("created_at")
            if isinstance(value, int) and value > 0:
                days.add(profile._day(value))
    finally:
        store.close()
    assert row["covered_days"] == len(days) >= 2


# ---------------------------------------------------------------- T3：向量 / 图 / 完整性


@needs_real_library
def test_a14_expected_counts_only_vectorizable_kinds(real_payload):
    """**A-14（语义杀）**：`expected == 617` / `live == 616` / `answer.missing == 1` 且
    `missing_keys == ["2087594052220932233"]`。

    红的样子：把 `expected` 算成全部 kind 的活行之和 ⇒ 617 变 1756（1139 个用户
    被当成"缺向量"）；把 `live` 换成 `vector_rows`（含死行）⇒ 只在有死向量的夹具上红。
    """
    vectors = real_payload["vectors"]
    assert (vectors["rows"], vectors["live"], vectors["dead"]) == (616, 616, 0)
    assert vectors["dim"] == 512 and vectors["model"] == "BgeEmbedding"
    assert vectors["expected"] == 617, vectors["expected"]
    by_kind = {item["kind"]: item for item in vectors["by_kind"]}
    assert by_kind["answer"]["missing"] == 1
    assert by_kind["answer"]["missing_keys"] == ["2087594052220932233"]
    # `user` 没有登记正文列 ⇒ 它不出现在 by_kind 里（否则会被读成 1139 条缺向量）
    assert "user" not in by_kind


def test_a15_dead_vectors_are_counted_separately(env):
    """**A-15（语义杀，只在本夹具上有效）**：`dead == 1` 且 `live == rows - dead`。

    红的样子：把 `dead` 恒写 0（真库 dead = 0 ⇒ **恒真**）；或把 `live` 写成 `rows`。
    """
    payload = _readings(env.store_path)
    vectors = payload["vectors"]
    assert vectors["dead"] == 1, vectors["dead"]
    assert vectors["live"] == vectors["rows"] - vectors["dead"], vectors


@needs_real_library
def test_a16_out_and_in_degrees_are_not_swapped(real_payload):
    """**A-16（语义杀）**：`out.max == 21` / `in.max == 21` / `out.zero == 530` / `in.zero == 547`。

    红的样子：把出度/入度弄反 ⇒ 530 与 547 互换（本库这两个数**恰好不同**，差 17 ——
    挑它就是为了这一条能红）。
    """
    graph = real_payload["graph"]
    assert (graph["edges"], graph["nodes"]) == (1151, 1139)
    assert graph["out"]["max"] == 21 and graph["in"]["max"] == 21
    assert graph["out"]["zero"] == 530, graph["out"]
    assert graph["in"]["zero"] == 547, graph["in"]


def test_a17_the_target_set_is_live_rows_not_rows_in(env):
    """**A-17（语义杀）**：夹具删掉了全部回答的作者 ⇒ `answer.author_id` 全悬空。

    红的样子：目标集合改用 `rows_in`（行号空间）⇒ 悬空数变 **0**（墓碑被当成"存在"）。
    真库上同一格是 `pin.source_pin_id`（2 条里 1 条悬空，`1917192586822660245`）。
    """
    payload = _readings(env.store_path)
    answers = [item for item in payload["kinds"] if item["kind"] == "answer"][0]
    integrity = {(item["kind"], item["column"]): item for item in payload["integrity"]}
    author = integrity[("answer", "author_id")]
    assert author["present"] == answers["live"] > 0, author
    assert author["dangling"] == answers["live"], (
        f"全部回答的作者都被删了 ⇒ 每条都该悬空：{author}")
    pin = integrity[("pin", "source_pin_id")]
    assert pin["present"] == 2 and pin["dangling"] == 1, pin
    assert pin["examples"] == ["600999"], pin
    # 目标是活行的集合：那条被删的用户不在里面
    store = MultiModelStore(env.store_path, recover="report")
    try:
        alive = {str(row.get("src_id")) for _key, row in store.all_rows("user")}
    finally:
        store.close()
    assert AUTHOR not in alive


@needs_real_library
def test_a18_clean_foreign_keys_still_have_a_cell(real_payload):
    """**A-18（语义杀）**：`dangling == 0` 的格**照样在** `integrity` 里（"没问题"≠"没查"）。

    红的样子：过滤掉 `dangling == 0` 的格 ⇒ 只剩 `pin.source_pin_id` 一条，读者无法
    区分"查过且干净"与"根本没查"。
    """
    integrity = {(item["kind"], item["column"]): item for item in real_payload["integrity"]}
    assert len(integrity) == 7, sorted(integrity)
    for key in (("answer", "author_id"), ("answer", "question_id"),
                ("article", "author_id"), ("pin", "author_id")):
        assert integrity[key]["dangling"] == 0, integrity[key]
    pin_source = integrity[("pin", "source_pin_id")]
    assert (pin_source["present"], pin_source["dangling"]) == (2, 1)
    assert pin_source["examples"] == ["1917192586822660245"]


# ---------------------------------------------------------------- T4：可问性


def test_a19_exactly_the_twelve_ids(env):
    """**A-19（语义杀）**：12 条，id 集合逐字相等（固定集合，不许多也不许少）。

    红的样子：删一条 / 加一条 / 改名（页面的 C1 与 spec §3.4 的 12 行要对账）。
    """
    payload = _readings(env.store_path)
    ids = [item["id"] for item in payload["answerability"]]
    assert len(ids) == 12, ids
    assert ids == [ident for ident, _title, _rule in profile.ANSWERABILITY]
    expected_ids = {"semantic_search", "topic_cluster", "temporal_rhythm",
                    "observation_series", "diffusion_graph", "influence",
                    "local_subgraph", "bot_detection", "cross_type_heat",
                    "same_question_compare", "follower_output", "full_text"}
    assert set(ids) == expected_ids, set(ids) ^ expected_ids
    assert len(set(ids)) == 12


@needs_real_library
def test_a20_observation_series_is_no_with_the_two_readings(real_payload):
    """**A-20（语义杀）**：`observation_series == "no"` 且 `evidence == {"commits": 2,
    "span_seconds": 3}`。

    红的样子：把判据写成 `commits >= 2` ⇒ 变 `yes`（本库只有 2 次提交、相隔 3 秒）。
    """
    item = _verdict(real_payload, "observation_series")
    assert item["verdict"] == "no", item
    assert item["evidence"] == {"commits": 2, "span_seconds": 3}, item["evidence"]


def test_a21_why_is_rebuilt_from_evidence(env):
    """**A-21（语义杀）**：改 `evidence` 里的一个数 ⇒ `why` 跟着变。

    红的样子：`why` 写成静态字符串（那样"文案与读数漂了"永远没人发现）。

    ⚠️ 判据的**形状**也要断：`commits=5` 单独不够（观测序列要求"≥3 次**且**跨一天"），
    两个数都到位才是 `yes`——所以这里两段都断。
    """
    store = MultiModelStore(env.store_path, recover="report")
    try:
        readings = profile.readings(store)
    finally:
        store.close()
    original = profile.answerability(readings)
    changed = json.loads(json.dumps(readings))
    changed["observation"]["commits"] = 5
    partial = profile.answerability(changed)
    assert _verdict({"answerability": partial}, "observation_series")["verdict"] == "partial", (
        "只改 commits 就变 yes：说明 span_seconds 没有进判据（观测序列要求两者同时成立）")
    assert "5" in _verdict({"answerability": partial}, "observation_series")["why"]

    changed["observation"]["span_seconds"] = 90000
    yes = profile.answerability(changed)
    item = _verdict({"answerability": yes}, "observation_series")
    assert item["verdict"] == "yes", item
    assert "5" in item["why"] and "90000" in item["why"], item["why"]
    assert item["why"] != _verdict({"answerability": original},
                                   "observation_series")["why"]


def test_a22_bot_detection_needs_thirty_positives(tmp_path, monkeypatch):
    """**A-22（语义杀）**：夹具里 2 个正例 ⇒ `no`；改成 30 个 ⇒ `yes`。

    红的样子：判据写成"存在二值列就算能"（那样 2 个正例也是 `yes`）。

    ⚠️ 正例是**少数类**：要 `yes` 得两类都 ≥ 30（40/40），所以这里建第二份夹具。
    """
    few = _make_fixture_store(tmp_path / "few", monkeypatch, positives=2, labels=9)
    assert _verdict(_readings(few), "bot_detection")["verdict"] == "no"
    many = _make_fixture_store(tmp_path / "many", monkeypatch,
                              positives=40, labels=80)
    item = _verdict(_readings(many), "bot_detection")
    assert item["verdict"] == "yes", item
    assert item["evidence"]["content_candidates"], item["evidence"]


@needs_real_library
def test_a23_verdicts_are_not_all_the_same(real_payload):
    """**A-23（语义杀）**：至少一个 `yes` / 一个 `partial` / 一个 `no`。

    红的样子：判据恒返回同一个值（一个全 `no` 的实现在本库上也能过前三条 —— 这条是
    防"恒真"的）。
    """
    verdicts = Counter(item["verdict"] for item in real_payload["answerability"])
    assert verdicts == {"yes": 3, "partial": 3, "no": 6}, verdicts
    yes = {item["id"] for item in real_payload["answerability"]
           if item["verdict"] == "yes"}
    partial = {item["id"] for item in real_payload["answerability"]
               if item["verdict"] == "partial"}
    no = {item["id"] for item in real_payload["answerability"]
          if item["verdict"] == "no"}
    assert yes == {"semantic_search", "topic_cluster", "local_subgraph"}, yes
    assert partial == {"temporal_rhythm", "full_text", "cross_type_heat"}, partial
    assert no == {"observation_series", "diffusion_graph", "influence",
                  "bot_detection", "same_question_compare",
                  "follower_output"}, no


# ---------------------------------------------------------------- T5：缺口码


@needs_real_library
def test_a24_the_gap_distribution_is_exact(real_payload):
    """**A-24（语义杀）**：本库 `Counter(code)` **逐字**等于这份分布（24 条 / 10 种码）。

    断的是**分布**，不是"根数 ≥ N"——后者在少报 10 条时照样绿。

    红的样子：任何一条判据写错 / 粒度漂（把 8 条 `all_null` 归并成 1 条也会红）。
    """
    expected = Counter({
        "no_rows": 1, "all_null": 8, "single_value": 1, "rare_positive": 5,
        "structured_missing": 3, "dangling_fk": 1, "missing_projection": 1,
        "heavy_tail": 2, "identity_mismatch": 1, "no_observation_window": 1,
    })
    actual = _gaps(real_payload)
    assert actual == expected, (actual, expected)
    assert sum(actual.values()) == 24
    assert set(actual) == set(profile.GAP_CODES) == set(expected)
    wheres = Counter((gap["code"], gap["where"]) for gap in real_payload["gaps"])
    assert wheres[("no_rows", "comment")] == 1
    assert wheres[("single_value", "pin.is_deleted")] == 1
    assert wheres[("dangling_fk", "pin.source_pin_id")] == 1
    assert wheres[("missing_projection", "answer/2087594052220932233")] == 1
    assert wheres[("all_null", "user.voteup_count")] == 1
    assert wheres[("all_null", "article.comment_count")] == 1
    assert wheres[("structured_missing", "user.follower_count")] == 1
    assert wheres[("heavy_tail", "user.follower_count")] == 1
    assert wheres[("heavy_tail", "user.answer_count")] == 1


@needs_real_library
def test_a25_every_gap_says_what_it_makes_false(real_payload):
    """**A-25（语义杀）**：每条 `note` 都有"会让……变假/无意义/少一条"那一句。

    红的样子：只给 code 不给后果（那样读者知道"缺了"却不知道"缺了会怎样"）。
    """
    banned = ("{", "}", "None", "TODO")
    for gap in real_payload["gaps"]:
        note = gap["note"]
        assert note and len(note) >= 12, gap
        assert any(word in note for word in ("假答案", "假话", "无意义", "少一条")), gap
        assert not any(token in note for token in banned), gap
        assert isinstance(gap["reading"], (int, float)), gap


@needs_real_library
def test_a26_single_value_is_not_all_null(real_payload):
    """**A-26（语义杀）**：`single_value` 的触发列恰好是 `pin.is_deleted`。

    红的样子：判据写成 `n_distinct <= 1`（空列也算）⇒ `user.voteup_count` 那条全空列
    会同时被报成单值（"一个值都没有"与"只有一个值"是两件事）。
    """
    single = [gap["where"] for gap in real_payload["gaps"]
              if gap["code"] == "single_value"]
    assert single == ["pin.is_deleted"], single
    all_null = {_column(real_payload, "user", "voteup_count")["n_distinct"],
                _column(real_payload, "answer", "excerpt")["n_distinct"]}
    assert all_null == {0}


@needs_real_library
def test_a27_heavy_tail_three_numbers_decide(real_payload):
    """**A-27（语义杀）**：命中 `user.follower_count`（862,998×）与 `user.answer_count`（237×），
    **不**命中 `answer.voteup_count`（59×）。

    红的样子：阈值写成 10 ⇒ voteup（59）也命中；阈值写成 1e6 ⇒ follower 漏掉；
    去掉"主码不算度量"的护栏 ⇒ `article.src_id`（1.9 亿×）也命中（主码的大小不是度量）。
    """
    wheres = {gap["where"] for gap in real_payload["gaps"]
              if gap["code"] == "heavy_tail"}
    assert wheres == {"user.follower_count", "user.answer_count"}, wheres
    assert "answer.voteup_count" not in wheres
    assert "article.src_id" not in wheres


def test_a27b_heavy_tail_needs_both_ratios_on_the_fixture(env):
    """**A-27 的第二半（夹具）**：只有 `user.follower_count` 命中（max/p50 = 1e7）。

    同一条判据在夹具上也要"一上两下"：`answer.voteup_count`（max/p50 ≈ 2）
    与 `article.like_count`（max/p50 = 2）都不许命中。
    """
    payload = _readings(env.store_path)
    wheres = {gap["where"] for gap in payload["gaps"] if gap["code"] == "heavy_tail"}
    assert wheres == {"user.follower_count"}, wheres


def test_a24b_the_fixture_produces_all_ten_codes(env):
    """**A-24 的第二半（夹具）**：十条码在夹具上**各至少一条**（真库缺席时也不瞎）。

    本夹具造齐了三种缺席、一条单值列、一条二值小正例、一处结构化缺失、一条悬空外键、
    一条缺投影、一条重尾、一处键形错、一个没有观测窗的提交史。
    """
    codes = _gaps(_readings(env.store_path))
    assert set(codes) == set(profile.GAP_CODES), (
        f"夹具少了这些码：{set(profile.GAP_CODES) - set(codes)}")
    assert codes["no_rows"] == 1                 # comment 一行都没有
    assert codes["structured_missing"] == 3      # follower / answer / articles
    assert codes["no_observation_window"] == 1   # span 只有 300 秒（head 6 / commits 5）
    assert codes["identity_mismatch"] == 1       # 32-hex vs url_token
    assert codes["rare_positive"] == 1           # user.is_org（2 / 1059）
    wheres = Counter((gap["code"], gap["where"]) for gap in
                     _readings(env.store_path)["gaps"])
    assert wheres[("single_value", "pin.is_deleted")] == 1
    # 全空**不是**单值（A-26 的分界，夹具两侧各有一个实例）
    assert wheres[("single_value", "user.voteup_count")] == 0
    assert wheres[("all_null", "user.voteup_count")] == 1
    assert wheres[("heavy_tail", "user.follower_count")] == 1
    assert wheres[("dangling_fk", "answer.author_id")] == 1


# ---------------------------------------------------------------- T6：命令门面


@needs_real_library
def test_a28_json_is_the_only_output(real_json_text):
    """**A-28（崩杀）**：退 0，且 `json.loads(stdout)` **整体**成功、`format_version == 1`。

    红的样子：`--json` 前多打一行标题（`JSONDecodeError`）。
    """
    payload = _json_of(real_json_text)
    assert payload["format_version"] == 1
    assert payload["head"] == 2 and payload["next_seq"] == 3
    assert payload["store_id"] == appdb.store_id(REAL_STORE)
    assert real_json_text.count("\n") == 1, "`--json` 必须是**单行**"


@needs_real_library
def test_a29_two_cli_runs_are_byte_identical(cli, real_json_text):
    """**A-29（语义杀）**：同一条命令跑两次，stdout 逐字节相同。

    红的样子：加墙钟 / 用 `set` 迭代序（`top_values` / `missing_keys` / `gaps` 都可能）。
    """
    code, out, err = cli("mm-profile", "--store", REAL_STORE,
                         "--app-db", REAL_APP_DB, "--json")
    assert code == 0, err
    assert out == real_json_text, "两次 --json 的输出不是逐字节相同"


@needs_real_library
def test_a30_human_form_never_dumps_the_corpus(real_human):
    """**A-30（语义杀）**：人读形态不含 `body_html` 的任何子串（`data-pid`）且 < 64 KB。

    红的样子：把 values 全量打到 stdout（现状 `mm-stats` 是 1.05 MB，99.1% 是正文）。
    """
    assert "data-pid" not in real_human, "正文进了人读形态（长文本列必须只给长度）"
    size = len(real_human.encode("utf-8"))
    assert size < 64 * 1024, f"人读形态 {size} 字节，超过 64 KB"
    lines = real_human.splitlines()
    assert len(lines) <= 130, f"人读形态 {len(lines)} 行，超过 130 行"
    assert lines[0].startswith("库路径：")
    assert any("覆盖（64 列：有值 47 · 全空 8 · 无行 9）" in line for line in lines)
    assert any("缺口（24 条 · 10 种码）" in line for line in lines)
    assert any("可问性（12 条判据：3 能答 · 3 部分 · 6 不能答）" in line
               for line in lines)


@needs_real_library
def test_a31_kind_filters_display_only(cli, real_json):
    """**A-31（语义杀）**：`--kind comment` ⇒ 只剩 9 格且全 `no_rows`；而
    `observation` / `vectors` / `graph` 与不带 `--kind` 时**逐字相同**。

    红的样子：让 `--kind` 也裁结构读数（D-74 ② 的反面）。
    """
    code, out, err = cli("mm-profile", "--store", REAL_STORE,
                         "--app-db", REAL_APP_DB, "--kind", "comment", "--json")
    assert code == 0, err
    payload = _json_of(out)
    assert {item["kind"] for item in payload["columns"]} == {"comment"}
    assert len(payload["columns"]) == 9
    assert all(item["state"] == "no_rows" for item in payload["columns"])
    assert all(item["kind"] == "comment" for item in payload["temporality"])
    for section in ("observation", "vectors", "graph", "integrity",
                    "answerability", "kinds"):
        assert payload[section] == real_json[section], (
            f"`--kind` 裁到了 {section}（那是全库口径）")
    # 缺口：只剩这一类的那一条（外加库级的两条，它们不属于任何一类）
    codes = Counter(gap["code"] for gap in payload["gaps"])
    assert codes["no_rows"] == 1
    assert set(codes) <= {"no_rows", "identity_mismatch", "no_observation_window"}
    assert all(gap["where"] == "comment" for gap in payload["gaps"]
               if gap["code"] == "no_rows")


@needs_real_library
def test_a32_unknown_kind_is_a_usage_error_with_the_list(cli):
    """**A-32（语义杀 + 退码）**：`--kind 不存在` ⇒ 3，且消息里列出六类。"""
    code, out, err = cli("mm-profile", "--store", REAL_STORE,
                         "--app-db", REAL_APP_DB, "--kind", "nope", "--json")
    assert code == 3, (code, out, err)
    for kind in ("user", "question", "answer", "article", "pin", "comment"):
        assert kind in err, err


def test_a33_an_empty_library_is_an_answer_not_a_crash(tmp_path, cli):
    """**A-33（崩杀）**：空库（`head=0`）退 0、`commits == 0`、`no_rows` 恰好 1 条、
    `answerability` 全 `no`。

    红的样子：空库上抛异常 / 打空白。

    ⚠️ 粒度口径（如实登记）：`no_rows` 是**按 kind** 一条，所以"恰好 1 条"对应
    **只声明了一类**的空库；六类全空的库会给 6 条（同一个规则数到 6 个 kind，不是新分支）。
    """
    app_db = tmp_path / "appdata" / "app.db"
    principal = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    empty = tmp_path / "empty"
    store = MultiModelStore(empty)
    store.create({"answer": ("src_id", "body_text")})
    store.close()
    appdb.write_session(app_db, principal, store=str(empty))

    code, out, err = cli("mm-profile", "--store", empty,
                         "--app-db", app_db, "--json")
    assert code == 0, (code, out, err)
    payload = _json_of(out)
    assert payload["head"] == 0 and payload["next_seq"] == 1
    assert payload["observation"]["commits"] == 0
    assert payload["observation"]["span_seconds"] == 0
    codes = _gaps(payload)
    assert codes["no_rows"] == 1, payload["gaps"]
    assert {item["verdict"] for item in payload["answerability"]} == {"no"}
    assert all(item["state"] == "no_rows" for item in payload["columns"])
    assert all(item["missing_rate"] is None for item in payload["columns"])

    # 人读形态也要能打（不许空白）
    code, human, err = cli("mm-profile", "--store", empty, "--app-db", app_db)
    assert code == 0, err
    assert "这一类没有行" in human
    assert "观测窗：没有提交" in human

    # 六类全空 ⇒ 六条 no_rows（每类一条，不是"一条都不报"）
    six = tmp_path / "six"
    store = loader.create_multimodel_store(six, embedding=HashingEmbedding(dim=DIM))
    store.close()
    payload = _readings(six)
    assert _gaps(payload)["no_rows"] == 6, _gaps(payload)


@needs_real_library
def test_a34_the_library_directory_is_byte_identical_after_a_run(cli):
    """**A-34（语义杀）**：跑完前后库目录**逐字节相同**（含文件数不变、不多出空段）。

    红的样子：走 `create=True` 的段 / 建空段（`mm-info` R3 的老洞：空库上跑一次会多出
    0 字节的 `<kind>.rows`）。
    """
    before = _snapshot(REAL_STORE)
    code, out, err = cli("mm-profile", "--store", REAL_STORE,
                         "--app-db", REAL_APP_DB, "--json")
    assert code == 0, err
    after = _snapshot(REAL_STORE)
    assert before == after, (
        "跑完库目录变了："
        f"{[item for item in before if item not in after]} / "
        f"{[item for item in after if item not in before]}")


def test_a34b_no_empty_segment_is_created_for_an_unwritten_kind(env, cli):
    """**A-34 的第二半（夹具）**：`comment` 从来没有行段 ⇒ 跑完**仍不存在** `comment.rows`。

    红的样子：采集走正常句柄（`all_rows` 会懒建 0 字节文件）。
    """
    segment = pathlib.Path(env.store_path) / "comment.rows"
    assert not segment.exists(), "夹具前提：comment 不该有行段"
    before = _snapshot(pathlib.Path(env.store_path))
    code, out, err = env.run("--json")
    assert code == 0, err
    assert not segment.exists(), (
        "读一个从来没有行段的 kind 时建出了 0 字节的 comment.rows（mm-info R3 的老洞）")
    assert _snapshot(pathlib.Path(env.store_path)) == before


# ---------------------------------------------------------------- T6：note / why 的语义
#
# 05 的审查（`docs/reviews/research/05-explore.md` 的 P0-1 / M5）实测：
# **把 `structured_missing` 的结论改成相反的话，72 条判据全绿**。原因是这一格的
# `note` 是纯自然语言，而当时唯一管文案的 A-25 只扫词汇（`假答案` 这四个字怎么写都在）。
# 下面两条断的不是"有没有那句话"，是"**换一份读数，这句话会不会跟着换**"——
# 需要自然语言理解，只需要比较两次输出。

#: 一句 `note` 里出现就意味着"这可能是我们弄丢的"的那几个词（D-97）。
_ARTIFACT_WORDS = ("合并规则", "D-97", "重建")


def _user_only_store(path: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    """只声明 `user` 一类的极简夹具：A-37 要的是**分组形状**，不是六类俱全。"""
    store = MultiModelStore(path)
    store.create({"user": ("src_id", "url_token", "name", "follower_count",
                           "is_org", "detail_state", "depth")})
    store.put_many([RowOp(EntityKey("user", _hex_id(0xAA0000 + index)), row)
                    for index, row in enumerate(rows)])
    store.close()
    return path


def _depth_shaped_users() -> list[dict]:
    """**D-97 的形状**：采集更深的那 30 个人全缺，只看过列表页的 60 个人全有。"""
    rows = [{"url_token": f"full-{index}", "name": f"深挖{index}",
             "follower_count": None, "is_org": 0,
             "detail_state": "full", "depth": 0}
            for index in range(30)]
    rows += [{"url_token": f"list-{index}", "name": f"用户{index}",
              "follower_count": 100 + index, "is_org": 0,
              "detail_state": "list", "depth": 1}
             for index in range(60)]
    return rows


def _group_shaped_users() -> list[dict]:
    """**不是** D-97 的形状：两个采集深度**各缺一半**，缺失落在另一个分组（`is_org`）上。"""
    rows = [{"url_token": f"full-{index}", "name": f"深挖{index}",
             "follower_count": None if index < 15 else 100 + index,
             "is_org": 1 if index < 15 else 0,
             "detail_state": "full", "depth": 0}
            for index in range(30)]
    rows += [{"url_token": f"list-{index}", "name": f"用户{index}",
              "follower_count": None if index < 30 else 100 + index,
              "is_org": 1 if index < 30 else 0,
              "detail_state": "list", "depth": 1}
             for index in range(60)]
    return rows


def _reversed_depth_users() -> list[dict]:
    """**方向相反**：只看过列表页的 60 个人全缺，深挖的 30 个人全有（不是 D-97 那个形状）。"""
    rows = [{"url_token": f"full-{index}", "name": f"深挖{index}",
             "follower_count": 100 + index, "is_org": 0,
             "detail_state": "full", "depth": 0}
            for index in range(30)]
    rows += [{"url_token": f"list-{index}", "name": f"用户{index}",
              "follower_count": None, "is_org": 0,
              "detail_state": "list", "depth": 1}
             for index in range(60)]
    return rows


def _author_store(path: pathlib.Path, *, detail_states: list[str],
                  followers: list) -> pathlib.Path:
    """三个作者的极简夹具 + **两档采集深度的对照行**。

    `_deep_group()` 判"谁更深"靠的是"谁人少"（不写死 `full` 这个字面量），所以两档都得在：
    30 行 `full` 对照 + 40 行 `list` 对照，与真库同形（深挖的人少）。
    """
    store = MultiModelStore(path)
    store.create({
        "user": ("src_id", "url_token", "name", "follower_count",
                 "detail_state", "depth"),
        "answer": ("src_id", "author_id", "body_text"),
    })
    rows = []
    for index in range(30):
        rows.append(RowOp(EntityKey("user", _hex_id(0xEE0000 + index)), {
            "url_token": f"filler-full-{index}", "name": f"深挖对照{index}",
            "follower_count": 100 + index, "detail_state": "full", "depth": 0}))
    for index in range(40):
        rows.append(RowOp(EntityKey("user", _hex_id(0xDD0000 + index)), {
            "url_token": f"filler-list-{index}", "name": f"列表对照{index}",
            "follower_count": 200 + index, "detail_state": "list", "depth": 1}))
    for index in range(3):
        key = _hex_id(0xCC0000 + index)
        rows.append(RowOp(EntityKey("user", key), {
            "url_token": f"author-{index}", "name": f"作者{index}",
            "follower_count": followers[index],
            "detail_state": detail_states[index],
            "depth": 0 if detail_states[index] == "full" else 1}))
        rows.append(RowOp(EntityKey("answer", 900000 + index), {
            "author_id": key, "body_text": f"回答 {index}"}))
    store.put_many(rows)
    store.close()
    return path


def _structured_gaps(payload: dict) -> list[dict]:
    return [gap for gap in payload["gaps"] if gap["code"] == "structured_missing"]


def test_a37_structured_missing_note_depends_on_the_shape(tmp_path):
    """**A-37（语义杀）**：`structured_missing` 的 `note` **按读数分支**，不是一句常量。

    三份夹具只差"缺失落在哪一组"：

    * `full` 组全缺、`list` 组全有 ⇒ 缺得更多的是**采集更深**的那一组 ⇒ 这是 D-97 的形状：
      列表页曾经给过的值，可能是被我们自己的合并规则（整行替换）抹掉的——**重建库可对照**；
    * 两个采集深度**各缺一半**、缺失落在另一个分组（`is_org`，不是采集深度）上 ⇒
      只能说"缺失与分组强相关"，**不许**把它说成我们的合并规则；
    * 方向相反（`list` 全缺、`full` 全有）⇒ 同样只能说"强相关"，不许套 D-97。

    红的样子：把 `note` 写成一句常量（05 审查的 M5 正是这样绕过 72 条的）⇒ 三份相等；
    或者不管形状都带上"合并规则 / D-97 / 重建"⇒ 后两份的断言红。
    """
    deep = _structured_gaps(_readings(
        _user_only_store(tmp_path / "deep", _depth_shaped_users())))
    flat = _structured_gaps(_readings(
        _user_only_store(tmp_path / "flat", _group_shaped_users())))
    reversed_ = _structured_gaps(_readings(
        _user_only_store(tmp_path / "reversed", _reversed_depth_users())))
    for gaps in (deep, flat, reversed_):
        assert [gap["where"] for gap in gaps] == ["user.follower_count"], gaps
    assert len({deep[0]["note"], flat[0]["note"], reversed_[0]["note"]}) == 3, (
        "三份读数没给出三句不同的话：文案是常量，不是按读数算的")

    assert any(word in deep[0]["note"] for word in _ARTIFACT_WORDS), deep[0]["note"]
    for other in (flat, reversed_):
        assert not any(word in other[0]["note"] for word in _ARTIFACT_WORDS), \
            other[0]["note"]
        assert "强相关" in other[0]["note"], other[0]["note"]

    # note 是**拼**出来的：两组的读数与差值都得在里面
    assert "30/30" in deep[0]["note"] and "0/60" in deep[0]["note"], deep[0]["note"]
    assert "100.0" in deep[0]["note"], deep[0]["note"]
    assert "is_org" in flat[0]["note"], flat[0]["note"]


def test_a38_follower_output_why_follows_the_reading(tmp_path):
    """**A-38（语义杀）**：作者全在采集更深的那一组 ⇒ `why` 必须说"与 D-97 同源、
    重建后可能改判"；改一个读数（一个作者有值 / 作者换到 `list` 组）⇒ `why` 必须变。

    四份夹具只差作者那几行：① 3 个作者全 `full`、全空；② 同上但 1 个有值；
    ③ 3 个作者全 `list`、都有值；④ 3 个作者全 `list`、全空（**同一个"全空"读数，
    成因不是 D-97**）。

    红的样子：`why` 写成常量 ⇒ 四份相同；把 D-97 那句写死进"全空"分支 ⇒
    ④ 也会说"与 D-97 同源"（那是把数据的性质说成我们的 bug，方向正好反过来）。
    """
    def why_of(name: str, **kwargs) -> dict:
        return _verdict(_readings(_author_store(tmp_path / name, **kwargs)),
                        "follower_output")

    full_null = why_of("full-null", detail_states=["full"] * 3,
                       followers=[None, None, None])
    full_one = why_of("full-one", detail_states=["full"] * 3,
                      followers=[7, None, None])
    list_all = why_of("list-all", detail_states=["list"] * 3,
                      followers=[100, 200, 300])
    list_null = why_of("list-null", detail_states=["list"] * 3,
                       followers=[None, None, None])

    # ① 这份快照上结论不变：全空就是画不成散点（verdict 不被文案改动带着走）
    assert full_null["verdict"] == "no", full_null
    assert full_one["verdict"] == "partial", full_one
    assert list_all["verdict"] == "yes", list_all
    assert list_null["verdict"] == "no", list_null

    assert full_null["why"] != full_one["why"], (
        "改了一个读数 why 没变：文案是常量")
    assert full_null["why"] != list_all["why"], (
        "作者换到 list 组 why 没变：文案是常量")
    assert full_null["why"] != list_null["why"], (
        "同样是全空，作者在 full 组与在 list 组给了一样的 why：成因没分支")

    assert any(word in full_null["why"] for word in ("D-97", "同源", "重建")), \
        full_null["why"]
    assert "重建" in full_one["why"], full_one["why"]
    assert not any(word in list_all["why"] for word in ("D-97", "同源", "重建")), \
        list_all["why"]
    assert not any(word in list_null["why"] for word in ("D-97", "同源", "重建")), \
        list_null["why"]


# ---------------------------------------------------------------- 边界（不是判据，是账）


def test_the_boundary_with_mm_verify_is_stated_in_the_output(real_human):
    """**D-98 / spec-05 反例 2**：输出里必须说清"verify 绿 ≠ 数据可用"。

    这不是一条读数判据，而是本命令**不许冒充**别条命令的结论：它的「没发现问题」只覆盖
    派生结构。红的样子：删掉那几行边界说明（读者会把 24 条缺口读成"没问题"）。
    """
    assert "mm-verify" in real_human
    assert "不说明这份数据能用" in real_human
    assert "没有一条是它的判据" in real_human


def test_the_docstring_registers_the_boundaries():
    """契约边界写在 docstring 里（`--kind` 只裁展示、只读、要锁、三条实现者裁定）。"""
    text = profile.__doc__ or ""
    for needle in ("缺席没有名字", "all_null", "too_many_values", "no_rows",
                   "column_statistics", "mm-verify", "独占锁", "heavy_tail",
                   "bot_detection", "top_values"):
        assert needle in text, f"模块 docstring 缺这一段：{needle}"

