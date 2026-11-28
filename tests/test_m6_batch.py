"""M6 / R1：批次（T-22）+ 扩库（T-24）。

## 这一组钉的是"进度不丢"与"五种状态"

1. **单一真相 = `app.db`**：worker 跑完之后，**另一条命令**（新进程、没有内存里那份 job 字典）
   仍然能读到进度与**逐条结果**（含失败原因）。
2. **五个状态**：`done` / `partial`（有成功也有失败，**不是** failed）/ `failed` /
   `interrupted`（叫停或被杀，**不是** failed）；`interrupted_reason` 区分 `user` / `killed`。
3. **重试 = 新批次引用旧批**（`parent_batch` + `only_failed`），只带失败/未跑的那些。
4. **审计一条批次一行**（不是每条一行）。
5. **`--dry-run` 一个字节都不写**：批次表、逐条结果、pid 文件都不动。
"""
from __future__ import annotations

import json

import pytest

from sentidb import appdb
from sentidb import cli as cli_module
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for index in range(3):
        text = f"内容 {index}"
        store.put(EntityKey("answer", 1000 + index),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": 1, "comment_count": 0, "created_at": 20260301 + index},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()


class Env:
    def __init__(self, root, app_db, store, alice, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.cli = cli

    def run(self, command: str, *extra: str):
        return self.cli(command, *extra, "--store", str(self.store),
                        "--app-db", str(self.app_db))

    def connection(self):
        return appdb.connect(self.app_db)

    def batch_ids(self):
        conn = self.connection()
        try:
            return [int(row["id"]) for row in conn.execute("SELECT id FROM batch ORDER BY id")]
        finally:
            conn.close()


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
    store = tmp_path / "store"
    _make_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    return Env(tmp_path, app_db, store, alice, cli)


def _fake_fetch(fail_at: set[int], counter: dict):
    """假的抓取：第 N 次调用失败（`fail_at` 里的序号），其余成功返回 `seq`。"""

    def fetch(store, key, task_key, **kwargs):
        counter["n"] += 1
        if counter["n"] in fail_at:
            raise RuntimeError("cookie 过期（假）")
        return 900 + counter["n"], 128

    return fetch


# ---------------------------------------------------------------- 表与连接


def test_the_batch_tables_exist_and_ensure_schema_is_idempotent(env):
    conn = env.connection()
    try:
        tables = {str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        appdb.ensure_schema(conn)            # 第二遍：幂等
    finally:
        conn.close()
    assert {"batch", "batch_item"} <= tables, tables
    assert conn is not None


def test_busy_timeout_is_five_seconds(env):
    """并发写只有这一个缓冲：`busy_timeout` 缺省是 0（一撞就失败）。"""
    conn = env.connection()
    try:
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) == 5000
    finally:
        conn.close()


# ---------------------------------------------------------------- 五个状态


def test_a_batch_with_some_failures_is_partial_not_failed(env, monkeypatch):
    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch({2}, counter))
    code, out, err = env.run("mm-events", "--into", "cand")
    assert code == 0, (out, err)
    code, out, err = env.run("mm-crawl", "--start", "--from", "cand", "--foreground")
    assert code == 0, (out, err)

    conn = env.connection()
    try:
        row = conn.execute("SELECT * FROM batch").fetchone()
        items = [(int(item["ordinal"]), str(item["state"]), item["reason"])
                 for item in appdb.batch_items(conn, int(row["id"]), limit=10)]
    finally:
        conn.close()
    assert str(row["state"]) == "partial", dict(row)
    assert int(row["succeeded"]) == 2 and int(row["failed"]) == 1
    failed = [item for item in items if item[1] == "failed"]
    assert failed and "cookie" in str(failed[0][2]), items


def test_progress_and_reasons_survive_the_writer(env, monkeypatch):
    """**进度不丢**：worker 跑完之后，另一条命令读得到逐条结果与失败原因。"""
    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch({1}, counter))
    env.run("mm-events", "--into", "cand")
    env.run("mm-crawl", "--start", "--from", "cand", "--foreground")

    batch_id = env.batch_ids()[0]
    code, out, err = env.run("mm-batch", "--show", str(batch_id))
    assert code == 0, (out, err)
    assert "partial" in out, out
    assert "cookie" in out, out          # 失败原因**落盘**了，不是只进过 stderr

    code, out, err = env.run("mm-crawl", "--status", "--batch", str(batch_id))
    assert code == 0, (out, err)
    assert "cookie" in out, out


# ---------------------------------------------------------------- 停止


def test_cooperative_stop_marks_interrupted_user_and_cancels_the_rest(env, monkeypatch):
    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    env.run("mm-events", "--into", "cand")
    conn = env.connection()
    try:
        batch_id = appdb.create_batch(
            conn, store_id=appdb.store_id(str(env.store)), kind="crawl",
            initiator=env.alice, initiator_name="alice",
            items=[("answer", "1000"), ("answer", "1001")])
        conn.commit()
        appdb.request_batch_stop(conn, batch_id)
        conn.commit()
    finally:
        conn.close()

    # worker 起来就先看见 stop_requested ⇒ 一条都不跑、全部 cancelled
    code, out, err = env.run("mm-crawl", "--status", "--batch", str(batch_id))
    assert code == 0, (out, err)
    from sentidb.mmcmd import crawl as crawl_module

    assert crawl_module._run_batch(str(env.store), str(env.app_db), batch_id) == 0

    conn = env.connection()
    try:
        row = conn.execute("SELECT * FROM batch WHERE id = ?", (batch_id,)).fetchone()
        items = [str(item["state"]) for item in
                 appdb.batch_items(conn, batch_id, limit=10)]
    finally:
        conn.close()
    assert str(row["state"]) == "interrupted", dict(row)
    assert str(row["interrupted_reason"]) == "user"
    assert items and all(state == "cancelled" for state in items), items


def test_force_stop_marks_killed_not_user(env):
    """硬杀与主动停**要分得开**：一个是被 SIGKILL，一个是收尾。"""
    conn = env.connection()
    try:
        batch_id = appdb.create_batch(
            conn, store_id=appdb.store_id(str(env.store)), kind="crawl",
            initiator=env.alice, initiator_name="alice",
            items=[("answer", "1000")])
        conn.commit()
    finally:
        conn.close()

    code, out, err = env.run("mm-crawl", "--stop", "--batch", str(batch_id), "--force")
    assert code == 0, (out, err)
    conn = env.connection()
    try:
        row = conn.execute("SELECT * FROM batch WHERE id = ?", (batch_id,)).fetchone()
    finally:
        conn.close()
    assert str(row["state"]) == "interrupted", dict(row)
    assert str(row["interrupted_reason"]) == "killed", dict(row)


# ---------------------------------------------------------------- 重试


def test_retry_creates_a_new_batch_with_only_the_failed_items(env, monkeypatch):
    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch({2}, counter))
    env.run("mm-events", "--into", "cand")
    env.run("mm-crawl", "--start", "--from", "cand", "--foreground")
    first = env.batch_ids()[0]

    code, out, err = env.run("mm-crawl", "--retry", str(first), "--dry-run")
    assert code == 0, (out, err)
    assert "重试 1 条" in out, out

    counter["n"] = 0
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    code, out, err = env.run("mm-crawl", "--retry", str(first), "--foreground")
    assert code == 0, (out, err)

    conn = env.connection()
    try:
        rows = list(conn.execute("SELECT * FROM batch ORDER BY id"))
        second = rows[-1]
        items = [str(item["state"]) for item in
                 appdb.batch_items(conn, int(second["id"]), limit=10)]
    finally:
        conn.close()
    assert int(second["id"]) != first
    assert int(second["parent_batch"]) == first and int(second["only_failed"]) == 1
    assert int(second["total"]) == 1, dict(second)
    assert str(second["state"]) == "done", dict(second)
    assert items == ["ok"], items


# ---------------------------------------------------------------- 门、审计、dry-run


def test_start_requires_admin(env):
    env.run("mm-events", "--into", "cand")
    code, out, err = env.cli("mm-logout", "--app-db", str(env.app_db))
    assert code == 0, (out, err)
    conn = env.connection()
    try:
        bob = appdb.create_principal(conn, "bob", "pw-bob", role="user")
        conn.commit()
    finally:
        conn.close()
    appdb.write_session(env.app_db, bob, store=env.store)

    code, out, err = env.run("mm-events", "--into", "cand2")
    assert code == 0, (out, err)
    code, out, err = env.run("mm-crawl", "--start", "--from", "cand2", "--foreground")
    assert code == 3, (out, err)
    assert "admin" in err.lower() or "仅 admin" in err, err


def test_audit_is_one_row_per_batch_not_per_item(env, monkeypatch):
    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    env.run("mm-events", "--into", "cand")
    env.run("mm-crawl", "--start", "--from", "cand", "--foreground")
    conn = env.connection()
    try:
        rows = list(conn.execute(
            "SELECT cmd FROM audit WHERE cmd LIKE 'mm-crawl%'"))
    finally:
        conn.close()
    assert len(rows) == 1, [dict(row) for row in rows]


def test_start_dry_run_writes_nothing(env):
    env.run("mm-events", "--into", "cand")
    code, out, err = env.run("mm-crawl", "--start", "--from", "cand", "--dry-run")
    assert code == 0, (out, err)
    assert "3 条" in out, out
    assert env.batch_ids() == [], "dry-run 不许写批次"
    pid_dir = env.app_db.parent / ".sentidb"
    pids = list(pid_dir.glob("crawl-*.pid")) if pid_dir.is_dir() else []
    assert pids == [], f"dry-run 不许写 pid 文件：{pids}"

def test_retry_after_interrupt_picks_up_the_cancelled_items(env, monkeypatch):
    """B-04：`interrupted` 批次的未跑条目是 `cancelled`，`--retry` 必须认它。"""
    conn = env.connection()
    try:
        batch_id = appdb.create_batch(
            conn, store_id=appdb.store_id(str(env.store)), kind="crawl",
            initiator=env.alice, initiator_name="alice",
            items=[("answer", "1000"), ("answer", "1001")])
        conn.commit()
        appdb.request_batch_stop(conn, batch_id)
        conn.commit()
    finally:
        conn.close()

    from sentidb.mmcmd import crawl as crawl_module

    assert crawl_module._run_batch(str(env.store), str(env.app_db), batch_id) == 0
    conn = env.connection()
    try:
        states = [str(item["state"]) for item in
                  appdb.batch_items(conn, batch_id, limit=10)]
        row = conn.execute("SELECT state FROM batch WHERE id = ?",
                           (batch_id,)).fetchone()
    finally:
        conn.close()
    assert str(row["state"]) == "interrupted", states
    assert all(state == "cancelled" for state in states), states

    code, out, err = env.run("mm-crawl", "--retry", str(batch_id), "--dry-run")
    assert code == 0, (out, err)
    assert "重试 2 条" in out, out


def test_interrupted_reason_crash_has_a_producer(env):
    """S-03：心跳超时的 `running` 批次，`--status` 要把它落成 `interrupted/crash`。"""
    conn = env.connection()
    try:
        batch_id = appdb.create_batch(
            conn, store_id=appdb.store_id(str(env.store)), kind="crawl",
            initiator=env.alice, initiator_name="alice", items=[("answer", "1000")])
        # 心跳退到很久以前
        conn.execute("UPDATE batch SET updated_at = ? WHERE id = ?",
                     ("2020-01-01T00:00:00+00:00", batch_id))
        conn.commit()
    finally:
        conn.close()

    code, out, err = env.run("mm-crawl", "--status", "--batch", str(batch_id))
    assert code == 0, (out, err)
    conn = env.connection()
    try:
        row = conn.execute("SELECT * FROM batch WHERE id = ?", (batch_id,)).fetchone()
    finally:
        conn.close()
    assert str(row["state"]) == "interrupted", dict(row)
    assert str(row["interrupted_reason"]) == "crash", dict(row)

def test_only_one_worker_can_claim_a_batch(env, monkeypatch):
    """S-12：pid 文件**独占创建**——第二个 worker 认领不到就退出，不去重复抓。"""
    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    conn = env.connection()
    try:
        batch_id = appdb.create_batch(
            conn, store_id=appdb.store_id(str(env.store)), kind="crawl",
            initiator=env.alice, initiator_name="alice",
            items=[("answer", "1000")])
        conn.commit()
    finally:
        conn.close()

    pid_dir = env.app_db.parent / ".sentidb"
    pid_dir.mkdir(parents=True, exist_ok=True)
    (pid_dir / f"crawl-{batch_id}.pid").write_text("999999", encoding="utf-8")

    from sentidb.mmcmd import crawl as crawl_module

    assert crawl_module._run_batch(str(env.store), str(env.app_db), batch_id) == 0
    assert counter["n"] == 0, "认领失败还去抓了内容"


# ---------------------------------------------------------------- 抓取参数面（--seed 与四个开关）


def test_seed_expands_links_into_objects_and_tokens_into_users(env):
    """`--seed` 的三种形状：链接**展开成对象**（五种）、`url_token` ⇒ `user`。"""
    code, out, err = env.run(
        "mm-crawl", "--start", "--dry-run", "--json", "--seed",
        "dml9186, https://www.zhihu.com/question/123, "
        "https://www.zhihu.com/people/whoever, "
        "https://www.zhihu.com/answer/456, https://zhuanlan.zhihu.com/p/789")
    assert code == 0, (out, err)
    document = json.loads(out)
    assert [(item["kind"], item["src_id"]) for item in document["first"]] == [
        ("user", "dml9186"), ("question", "123"), ("user", "whoever"),
        ("answer", "456"), ("article", "789")], document

    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--json",
                             "--seed", "https://www.zhihu.com/pin/101112")
    assert code == 0, (out, err)
    assert [(item["kind"], item["src_id"]) for item in json.loads(out)["first"]] == [
        ("pin", "101112")]


def test_a_link_with_an_answer_segment_is_an_answer_not_a_question(env):
    """`/question/1/answer/2` 认**回答**（更具体的那一个），不是问题。"""
    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--json",
                             "--seed", "https://www.zhihu.com/question/1/answer/2")
    assert code == 0, (out, err)
    assert [(item["kind"], item["src_id"]) for item in json.loads(out)["first"]] == [
        ("answer", "2")]


def test_a_keyword_seed_is_a_refusal_with_the_missing_piece(env):
    """**一句话关键词 ⇒ 3**，并说清缺的是"按关键词搜知乎"的端点族（不静默跳过）。"""
    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--seed", "如何评价内卷")
    assert code == 3, (code, out, err)
    assert "搜索 API" in err and "FETCH_PATHS" in err, err


def test_seed_and_ids_are_mutually_exclusive(env):
    ids = env.root / "ids.txt"
    ids.write_text("answer 1000\n", encoding="utf-8")
    code, out, err = env.run("mm-crawl", "--start", "--dry-run",
                             "--seed", "dml9186", "--ids", str(ids))
    assert code == 3, (code, out, err)
    assert "互斥" in err, err


def test_hops_out_of_range_and_without_follow_expansion_are_refusals(env):
    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--seed", "dml9186",
                             "--hops", "9")
    assert code == 3, (code, out, err)
    assert "1..6" in err, err

    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--seed", "dml9186",
                             "--hops", "2")
    assert code == 3, (code, out, err)
    assert "--expand-follow" in err, err


def test_follow_expansion_and_comments_are_real_capabilities_not_refusals(env):
    """`--expand-follow` / `--with-comments` 不再是"底层没有 ⇒ 退 3"。

    这条钉的是**口径本身**：两个开关在 `--dry-run` 下都要 0 退出，并且输出里要说清
    真跑时会做什么（扩散按跳、评论每条 1 页）。谁把能力退回"参数收下、什么也不做"，
    这里就红。
    """
    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--seed", "dml9186",
                             "--expand-follow", "--hops", "1")
    assert code == 0, (code, out, err)
    assert "没有展开" in out and "--expand-follow --hops 1" in out, out
    assert "followees" in out, out

    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--seed", "dml9186",
                             "--with-comments")
    assert code == 0, (code, out, err)
    assert "没有" in out, out


def test_the_worker_writes_through_a_writable_store_handle(env, monkeypatch):
    """**worker 的语料库句柄必须是可写的**（不是 `recover="report"` 那个只读句柄）。

    这是一条**机制**判据（不是现象记录）：`_run_batch` 原来写
    `_cli._open_mm_store(args, recover="report")`，而 report 模式的契约是"一个字节都不写"
    （`MultiModelStore._refuse_write`）⇒ **每一条**都以
    `ValueError: … report 模式绝对禁写 …` 失败：抓取成功、语料一条也写不进去，而批次
    看起来只是"全失败"。扩库是**写**操作，谁把这句改回 `recover="report"`，这里就红。

    红的样子：item 变成 `failed`（原因里带"report 模式"）、`store.get_row` 是 `None`、
    `head` 不动。
    """
    from sentidb import corpus as corpus_module

    payload = {
        "id": "1000", "type": "answer", "content": "<p>正文</p>", "excerpt": "正文",
        "created_time": 1700000000, "updated_time": 1700000001,
        "voteup_count": 3, "comment_count": 0,
        "author": {"id": f"{0x33:032x}", "url_token": "author-token", "name": "作者"},
        "question": {"id": "3001", "title": "一个问题", "created": 1},
        "reaction": {"statistics": {"like_count": 1, "favorites": 0}},
    }
    monkeypatch.setattr(corpus_module, "_http_get",
                        lambda url: json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    ids = _answer_ids_file(env, "1000")
    head_before = _head_of(env.store)

    code, out, err = env.run("mm-crawl", "--start", "--foreground", "--ids", str(ids))
    assert code == 0, (out, err)

    conn = env.connection()
    try:
        item = conn.execute("SELECT * FROM batch_item").fetchone()
    finally:
        conn.close()
    reason = str(item["reason"])
    assert "report 模式" not in reason, f"worker 又拿只读句柄去写了：{reason}"
    assert str(item["state"]) == "ok", dict(item)

    from sentidb import multimodel

    store = multimodel.MultiModelStore(str(env.store))
    try:
        row = store.get_row(EntityKey("answer", 1000))
        assert row is not None, "抓到了却没有写进行段"
        assert str(row["author_id"]) == f"{0x33:032x}", dict(row)
        assert store.head > head_before, (store.head, head_before)
    finally:
        store.close()


def _head_of(store_path) -> int:
    from sentidb import multimodel

    store = multimodel.MultiModelStore(str(store_path))
    try:
        return int(store.head)
    finally:
        store.close()


# ---------------------------------------------------------------- 关注网扩散（真实现）


SEED_TOKEN = "cao-mu-hui-13"
SEED_ID = f"{0xaa:032x}"
USER_B_ID = f"{0xbb:032x}"
USER_C_ID = f"{0xcc:032x}"
USER_D_ID = f"{0xdd:032x}"


def _follow_transport(urls: list[str], *, members: dict[str, tuple[str, str]],
                      followees: dict[str, list[list[dict]]]):
    """假的传输层：按 URL 的形状回"资料页"或"关注列表的第 N 页"。

    `members` 是 `token 或 hex → (user_id, url_token)`；`followees` 是
    `url_token → [第 1 页的 data, 第 2 页的 data]`。最后一页的 `paging.is_end` 为真，
    其余为假——到底判据与生产代码同一套。
    """

    def transport(url: str) -> bytes:
        urls.append(url)
        for key, (user_id, token) in members.items():
            if url.endswith(f"/members/{key}"):
                return json.dumps({"id": user_id, "url_token": token,
                                   "type": "people", "name": key}).encode("utf-8")
        for token, pages in followees.items():
            if f"/members/{token}/followees" in url:
                offset = 0 if "offset=0" in url else 20
                index = 0 if offset == 0 else 1
                data = pages[index] if index < len(pages) else []
                return json.dumps({"data": data,
                                   "paging": {"is_end": index == len(pages) - 1,
                                              "offset": offset}}).encode("utf-8")
        raise AssertionError(f"没人准备的 URL：{url}")

    return transport


def test_expand_follow_one_hop_fetches_two_pages_and_archives_them(tmp_path, monkeypatch):
    """**第 1 跳**：种子先反查（1 次）→ `followees` 两页（2 次）⇒ 3 次请求、3 个文件。

    文件名的形状是**装载器的**（`<user_id>__followees_p0.json`，页号 0 基），因为
    `loader._follow_edges` 就是靠这个文件名把边认出来的。种子在池里换成 **hex
    `user_id`**（`members/{hex}` 是 200，而且 `project_payload` 的身份闸要它）。
    """
    from sentidb import corpus as corpus_module
    from sentidb.mmcmd import crawl as crawl_module

    urls: list[str] = []
    transport = _follow_transport(
        urls, members={SEED_TOKEN: (SEED_ID, SEED_TOKEN)},
        followees={SEED_TOKEN: [
            [{"id": USER_B_ID, "url_token": "b-token"},
             {"id": USER_C_ID, "url_token": "c-token"}],
            [{"id": USER_D_ID, "url_token": "d-token"}]]})
    monkeypatch.setattr(corpus_module, "_http_get", transport)
    raw_dir = tmp_path / "raw"

    pool, spent, hops_done, notes = crawl_module._expand_follows(
        [("user", SEED_TOKEN)], hops=1, capacity=None, raw_dir=raw_dir)

    assert spent == 3, spent
    assert hops_done == 1, hops_done
    assert pool == [("user", SEED_ID), ("user", USER_B_ID),
                    ("user", USER_C_ID), ("user", USER_D_ID)], pool
    assert urls[0] == f"https://www.zhihu.com/api/v4/members/{SEED_TOKEN}", urls
    assert "offset=0" in urls[1] and "offset=20" in urls[2], urls
    assert all(f"/members/{SEED_TOKEN}/followees" in url for url in urls[1:]), urls
    assert sorted(path.name for path in raw_dir.iterdir()) == [
        f"{SEED_ID}__followees_p0.json", f"{SEED_ID}__followees_p1.json",
        f"{SEED_ID}__profile_p0.json"], sorted(p.name for p in raw_dir.iterdir())
    # 装载器的口径能吃：文件名前缀就是边的源点
    saved = json.loads((raw_dir / f"{SEED_ID}__followees_p0.json").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in saved["data"]] == [USER_B_ID, USER_C_ID], saved
    assert any("只扩出边" in line for line in notes), notes


def test_expand_follow_two_hops_spends_per_person_and_reports_the_hop(tmp_path, monkeypatch):
    """`--hops 2`：第 2 跳对第 1 跳得到的人再各抓一页 ⇒ 请求数按人增长（3 → 5）。"""
    from sentidb import corpus as corpus_module
    from sentidb.mmcmd import crawl as crawl_module

    urls: list[str] = []
    transport = _follow_transport(
        urls, members={SEED_TOKEN: (SEED_ID, SEED_TOKEN)},
        followees={SEED_TOKEN: [[{"id": USER_B_ID, "url_token": "b-token"}]],
                   "b-token": [[{"id": USER_C_ID, "url_token": "c-token"}]]})
    monkeypatch.setattr(corpus_module, "_http_get", transport)
    raw_dir = tmp_path / "raw"

    pool, spent, hops_done, notes = crawl_module._expand_follows(
        [("user", SEED_TOKEN)], hops=2, capacity=None, raw_dir=raw_dir)

    # 种子 1 次反查 + 1 页 followees（第 1 页就 is_end）+ 第 2 跳 1 页 = 3 次
    assert spent == 3, (spent, urls)
    assert hops_done == 2, hops_done
    assert pool == [("user", SEED_ID), ("user", USER_B_ID), ("user", USER_C_ID)], pool
    assert sorted(path.name for path in raw_dir.iterdir()) == [
        f"{SEED_ID}__followees_p0.json", f"{SEED_ID}__profile_p0.json",
        f"{USER_B_ID}__followees_p0.json"], sorted(p.name for p in raw_dir.iterdir())
    assert any("第 2 跳" in line for line in notes), notes


def test_expand_follow_stops_at_the_request_budget_and_says_which_hop(tmp_path, monkeypatch):
    """**预算读得住**：`--max-requests 2` ⇒ 反查 + 第 1 页就停，并说清停在第 1 跳。"""
    from sentidb import corpus as corpus_module
    from sentidb.mmcmd import crawl as crawl_module

    urls: list[str] = []
    transport = _follow_transport(
        urls, members={SEED_TOKEN: (SEED_ID, SEED_TOKEN)},
        followees={SEED_TOKEN: [
            [{"id": USER_B_ID, "url_token": "b-token"}],
            [{"id": USER_C_ID, "url_token": "c-token"}]]})
    monkeypatch.setattr(corpus_module, "_http_get", transport)
    raw_dir = tmp_path / "raw"

    pool, spent, hops_done, notes = crawl_module._expand_follows(
        [("user", SEED_TOKEN)], hops=2, capacity=2, raw_dir=raw_dir)

    assert spent == 2, spent
    assert hops_done == 1, hops_done
    assert [pair[1] for pair in pool] == [SEED_ID, USER_B_ID], pool
    joined = "\n".join(notes)
    assert "停在第 1 跳" in joined, joined
    assert "只扩了 1/1 个人" in joined, joined
    assert len(urls) == 2, urls


def test_a_hex_seed_is_resolved_before_the_followees_request(tmp_path, monkeypatch):
    """⚠️ 真坑：`members/{hex}/followees` 是 404 ⇒ 反查一次 token，关注页只用 token。"""
    from sentidb import corpus as corpus_module
    from sentidb.mmcmd import crawl as crawl_module

    urls: list[str] = []
    transport = _follow_transport(
        urls, members={SEED_ID: (SEED_ID, SEED_TOKEN)},
        followees={SEED_TOKEN: [[{"id": USER_B_ID, "url_token": "b-token"}]]})
    monkeypatch.setattr(corpus_module, "_http_get", transport)

    pool, spent, _hops, _notes = crawl_module._expand_follows(
        [("user", SEED_ID)], hops=1, capacity=None, raw_dir=tmp_path / "raw")

    assert spent == 2, spent
    assert pool == [("user", SEED_ID), ("user", USER_B_ID)], pool
    followed = [url for url in urls if "followees" in url]
    assert followed and all(f"/members/{SEED_TOKEN}/followees" in url for url in followed), urls
    assert not any(f"/members/{SEED_ID}/followees" in url for url in urls), urls


def test_expand_follow_without_a_user_item_is_a_refusal(tmp_path):
    """池里一个 `user` 都没有 ⇒ 退 3，并说清关注网是从人开始扩的（不假装扩过）。"""
    from sentidb.cli import UsageError
    from sentidb.mmcmd import crawl as crawl_module

    with pytest.raises(UsageError) as caught:
        crawl_module._expand_follows([("answer", "1000")], hops=1, capacity=None,
                                     raw_dir=tmp_path / "raw")
    assert "user" in str(caught.value), str(caught.value)


def test_expand_follow_does_not_fetch_under_dry_run(env, monkeypatch):
    """`--dry-run` 时扩散**一次请求都不发**（要凭据、要配额的事不能偷偷做）。"""
    from sentidb import corpus as corpus_module

    def boom(url: str) -> bytes:                          # pragma: no cover - 不该被调用
        raise AssertionError(f"dry-run 发了请求：{url}")

    monkeypatch.setattr(corpus_module, "_http_get", boom)
    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--seed", "dml9186",
                            "--expand-follow", "--hops", "2", "--with-comments")
    assert code == 0, (out, err)
    assert "没有展开" in out, out


# ---------------------------------------------------------------- 评论（真实现）


def _answer_ids_file(env, *answer_ids: str):
    path = env.root / "answers.txt"
    path.write_text("".join(f"answer {answer_id}\n" for answer_id in answer_ids),
                    encoding="utf-8")
    return path


def _comment_transport(calls: list[str], *, data: list[dict], is_end: bool = True):
    def transport(url: str) -> bytes:
        calls.append(url)
        return json.dumps({"data": data, "paging": {"is_end": is_end}}).encode("utf-8")

    return transport


def test_with_comments_archives_page_zero_and_records_the_page_count(env, monkeypatch):
    """`--with-comments`：每条 answer 抓第 0 页评论，落 `<id>__answer_comments_p0.json`，
    `batch_item.reason` 记 `pages=1;comments=N`（分页族按**页**记账，不按行）。"""
    from sentidb import corpus as corpus_module

    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    calls: list[str] = []
    monkeypatch.setattr(corpus_module, "_http_get",
                        _comment_transport(calls, data=[{"id": 1}, {"id": 2}]))
    raw_dir = env.root / "raw"
    ids = _answer_ids_file(env, "1000")

    code, out, err = env.run("mm-crawl", "--start", "--foreground", "--ids", str(ids),
                             "--with-comments", "--raw-dir", str(raw_dir))
    assert code == 0, (out, err)
    assert len(calls) == 1 and "comment_v5/answers/1000/root_comment" in calls[0], calls
    assert "limit=20" in calls[0] and "offset=0" in calls[0], calls
    assert sorted(path.name for path in raw_dir.iterdir()) == ["1000__answer_comments_p0.json"]

    conn = env.connection()
    try:
        item = conn.execute("SELECT * FROM batch_item").fetchone()
        batch = conn.execute("SELECT * FROM batch").fetchone()
    finally:
        conn.close()
    assert str(item["state"]) == "ok", dict(item)
    assert str(item["src_id"]) == "1000", dict(item)
    assert str(item["reason"]) == "pages=1;comments=2", dict(item)
    assert json.loads(str(batch["params"]))["with_comments"] is True, dict(batch)
    assert json.loads(str(batch["params"]))["raw_dir"] == str(raw_dir), dict(batch)


def test_zero_comments_is_a_success_not_a_failure(env, monkeypatch):
    """零评论 = 合法结果（`pages=1;comments=0`）：报成失败会让重试无限循环。"""
    from sentidb import corpus as corpus_module

    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    calls: list[str] = []
    monkeypatch.setattr(corpus_module, "_http_get", _comment_transport(calls, data=[]))
    ids = _answer_ids_file(env, "1000")

    code, out, err = env.run("mm-crawl", "--start", "--foreground", "--ids", str(ids),
                             "--with-comments", "--raw-dir", str(env.root / "raw"))
    assert code == 0, (out, err)
    conn = env.connection()
    try:
        item = conn.execute("SELECT * FROM batch_item").fetchone()
        batch = conn.execute("SELECT * FROM batch").fetchone()
    finally:
        conn.close()
    assert str(item["state"]) == "ok", dict(item)
    assert str(item["reason"]) == "pages=1;comments=0", dict(item)
    assert str(batch["state"]) == "done", dict(batch)


def test_a_failed_comment_page_is_reported_not_hidden(env, monkeypatch):
    """评论那一页失败 ⇒ 这条 `failed` 且原因落盘（正文已入库这件事也要写进去）。"""
    from sentidb import corpus as corpus_module

    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))

    def boom(url: str) -> bytes:
        raise RuntimeError(f"抓取失败：HTTP 401（{url}）")

    monkeypatch.setattr(corpus_module, "_http_get", boom)
    ids = _answer_ids_file(env, "1000")

    code, out, err = env.run("mm-crawl", "--start", "--foreground", "--ids", str(ids),
                             "--with-comments", "--raw-dir", str(env.root / "raw"))
    assert code == 0, (out, err)
    conn = env.connection()
    try:
        item = conn.execute("SELECT * FROM batch_item").fetchone()
    finally:
        conn.close()
    assert str(item["state"]) == "failed", dict(item)
    reason = str(item["reason"])
    assert "评论页失败" in reason and "HTTP 401" in reason, reason
    assert int(item["seq"]) == 900 + 1, dict(item)


def test_comments_are_only_fetched_for_answers(env, monkeypatch):
    """`--with-comments` 只给 `answer` 花那一次请求（`user` 不去抓评论）。"""
    from sentidb import corpus as corpus_module

    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    calls: list[str] = []
    monkeypatch.setattr(corpus_module, "_http_get", _comment_transport(calls, data=[{"id": 1}]))
    ids = env.root / "mixed.txt"
    ids.write_text("user dml9186\n", encoding="utf-8")

    code, out, err = env.run("mm-crawl", "--start", "--foreground", "--ids", str(ids),
                             "--with-comments", "--raw-dir", str(env.root / "raw"))
    assert code == 0, (out, err)
    assert calls == [], calls
    assert "没有" in out and "answer" in out, out


def test_expand_question_enumerates_answer_ids_from_the_paged_endpoint(env, monkeypatch):
    """`--expand-question`：翻 `questions/<id>/answers`，把页里的回答 id 逐条加进来。"""
    from sentidb import corpus as corpus_module
    from sentidb.mmcmd import crawl as crawl_module

    urls: list[str] = []

    def fake_get(url: str) -> bytes:
        urls.append(url)
        if "offset=0" in url:
            return json.dumps({"data": [{"id": 9001}, {"id": 9002}],
                               "paging": {"is_end": False}}).encode("utf-8")
        return json.dumps({"data": [{"id": 9003}],
                           "paging": {"is_end": True}}).encode("utf-8")

    monkeypatch.setattr(corpus_module, "_http_get", fake_get)
    items, spent, _detail = crawl_module._expand_questions([("question", "123")])
    assert items == [("answer", "9001"), ("answer", "9002"), ("answer", "9003")], items
    assert spent == 2, spent
    assert urls and "questions/123/answers" in urls[0], urls


def test_expand_question_stops_at_the_request_budget(env, monkeypatch):
    """`--max-requests` 对展开**也是硬上限**：不够就退 3，不悄悄少抓几张页。"""
    from sentidb import corpus as corpus_module
    from sentidb.cli import UsageError
    from sentidb.mmcmd import crawl as crawl_module

    def fake_get(url: str) -> bytes:
        return json.dumps({"data": [{"id": 9001}],
                           "paging": {"is_end": False}}).encode("utf-8")

    monkeypatch.setattr(corpus_module, "_http_get", fake_get)
    with pytest.raises(UsageError) as caught:
        crawl_module._expand_questions([("question", "123")], capacity=1)
    assert "max-requests" in str(caught.value), str(caught.value)


def test_expand_question_does_not_fetch_under_dry_run(env, monkeypatch):
    """`--dry-run` 一个请求都不发（展开要真发请求、要凭据）。"""
    from sentidb import corpus as corpus_module

    def boom(url: str) -> bytes:                       # pragma: no cover - 不该被调用
        raise AssertionError(f"dry-run 发了请求：{url}")

    monkeypatch.setattr(corpus_module, "_http_get", boom)
    code, out, err = env.run("mm-crawl", "--start", "--dry-run", "--seed",
                             "https://www.zhihu.com/question/123", "--expand-question")
    assert code == 0, (out, err)
    assert "没有展开" in out, out
    assert env.batch_ids() == [], "dry-run 不许写批次"


def test_max_requests_is_recorded_in_the_batch_and_read_by_status(env, monkeypatch):
    """上限落进批次记录（`params.max_requests` / `requests_used`），`--status` 念它。"""
    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    code, out, err = env.run("mm-crawl", "--start", "--seed",
                             "dml9186,https://www.zhihu.com/answer/456",
                             "--max-requests", "5", "--foreground")
    assert code == 0, (out, err)
    assert counter["n"] == 2, counter
    batch_id = env.batch_ids()[0]
    conn = env.connection()
    try:
        row = conn.execute("SELECT params FROM batch WHERE id = ?",
                           (batch_id,)).fetchone()
    finally:
        conn.close()
    params = json.loads(str(row["params"]))
    assert params["max_requests"] == 5, params
    assert params["requests_used"] == 0, params
    assert params["seed"] == ["dml9186,https://www.zhihu.com/answer/456"], params

    code, out, err = env.run("mm-crawl", "--status", "--batch", str(batch_id))
    assert code == 0, (out, err)
    assert "`--max-requests 5`" in out, out


def test_max_requests_caps_the_candidate_pool_and_says_so(env):
    """预算不够时**截到剩余预算**，并且说清截了几条（不静默少扩）。"""
    code, out, err = env.run(
        "mm-crawl", "--start", "--dry-run", "--seed",
        "https://www.zhihu.com/answer/1,https://www.zhihu.com/answer/2,"
        "https://www.zhihu.com/answer/3", "--max-requests", "2")
    assert code == 0, (out, err)
    assert "共 2 条" in out, out
    assert "截到 2 条" in out, out


def test_the_status_json_envelope_exists_even_before_the_first_batch(env):
    """`--status --json` **真的有**（`batch` 为 null 时也是同一个信封）。"""
    code, out, err = env.run("mm-crawl", "--status", "--json")
    assert code == 0, (out, err)
    document = json.loads(out)                     # 不是人话 ⇒ 这里就该炸
    assert document["batch"] is None and document["failures"] == [], document


def test_seed_path_is_regression_safe_for_the_from_pool(env, monkeypatch):
    """`--from` 老路径的批次记录**不多出任何新字段**（一个字都不许变）。"""
    counter = {"n": 0}
    monkeypatch.setattr(cli_module, "_corpus_fetch_and_ingest", _fake_fetch(set(), counter))
    env.run("mm-events", "--into", "cand")
    code, out, err = env.run("mm-crawl", "--start", "--from", "cand", "--foreground")
    assert code == 0, (out, err)
    conn = env.connection()
    try:
        row = conn.execute("SELECT params FROM batch").fetchone()
    finally:
        conn.close()
    assert str(row["params"]) == json.dumps(
        {"task": "crawl", "from": "cand", "ids": None, "kind": None, "limit": 0},
        ensure_ascii=False, sort_keys=True), str(row["params"])
