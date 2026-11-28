"""申请（线 6 / T-g）：`request` 的三条流程 + `mm-request` 的五个模式 + 幂等 + 配额。

## 这一组判据钉的是什么

* **流程 A（主库有）不写申请、不扣配额**：`member(op='add')` 是它唯一写的东西（D-46）。
  写成"顺手立一条申请"会让同一件事在两条路径上各有一份记录；
* **流程 B（主库无）扣一次配额 + 写 `request(pending)`、不写成员行**：`head` 不变，
  该 key **没有新的 `op='add'` 行**（P4 的原意；不是"该 key 不在 `member`"——已存在的
  成员行不该因为这次失败消失）；
* **流程 C（admin 审批）**：区没了 ⇒ `rejected` + note、不抓取；主库已有 ⇒ `done` +
  自动加入、`seq` 保持 NULL、**不抓取**（P9）；否则 `approved` → 抓取入库 → **提交之后**
  再读 head → **两次 app.db 提交**：`_persist_ingest_progress`（`approved + seq + 字节账`）
  然后 `_join_member_and_finish`（`done + member`）。成员行写失败时 `seq`/字节**保留**
  （前一笔已提交），重跑流程 A 可补成员。实体首次出现于**批准那一次的 seq**（P5），
  成员行 `at_seq >= request.seq`（P6）；
* **D-57 的复核**：`request.seq` 只由"本次提交后读到的 head"产生，写成员行用**再读一次**
  的 head（不是 `request.seq`）；手工造出 `seq > head` 时 **fail-closed**（`failed` +
  note、不写成员行、不吐 Traceback）；
* **幂等**：同一 key 重复 `mm-ws-add` ⇒ 只有一条未结申请、只扣一次配额、**命中时打印
  `state`**（P8）；重复 `--approve` 一条 `done` ⇒ 不重复抓取/入库/写成员行；
* **配额**：流程 B 扣一次；审批通过不再扣；`--reject` / `--cancel` **都不退**（配额记的
  是命令消耗，申请已经发生过）；
* **D-51 那一格**：非 admin 跑 `--approve` / `--reject` ⇒ **3**（命令层权限，不是"未登录"）。

## 前置状态（每条用例都假设它们）

夹具做**恰好 7 次提交**把语料库 `head` 钉成 **7**（2 个 `put` 回答 + 3 个 `put_row` 用户 +
2 条 `put_edge`），并断言这个前提；`app.db` 里有 alice(admin) / bob(user) / carol(user)。
审批路径的抓取**一律注入 fake**（spec §7：真联网只允许手工验收）：验"真实抓取路径"的那条
（R4）注入的是**传输层** `corpus._http_get`（URL 拼装、task_key 校验、字节返回都是生产
代码），其余用例注入 `corpus._fetch_raw` 的 fake（它们钉的是流程 C，不是抓取）。
"""
from __future__ import annotations

import json
import re
import threading

import pytest

from conftest import answer_detail_payload
from sentidb import appdb, corpus
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

#: 32 位 hex 的 `user_id`（图那一侧的顶点身份）。
HOME = f"{1:032x}"
FOLLOWED = f"{2:032x}"
OTHER = f"{3:032x}"

DIM = 8
#: 夹具**恰好**提交这么多次（每条 `at_seq` / `seq` 断言都以它为前提）。
COMMITS = 7
#: 主库里**没有**的实体：流程 B 的被测对象。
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

    def login(self, principal_id: int) -> None:
        """真的建一份凭据（"恰好一个有效 session"是身份规则）。"""
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, principal_id, store=self.store)

    def _run(self, command: str, *argv: str):
        return self.cli(command, "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def add(self, *argv: str):
        return self._run("mm-ws-add", *argv)

    def remove(self, *argv: str):
        return self._run("mm-ws-remove", *argv)

    def request(self, *argv: str):
        return self._run("mm-request", *argv)

    def workspace(self, *argv: str):
        return self._run("mm-workspace", *argv)

    def conn(self):
        return appdb.connect(self.app_db)

    def create(self, name: str) -> str:
        code, out, err = self.workspace("--create", name)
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


# ---------------------------------------------------------------- 小工具


def _row(conn, sql: str, params=()):
    return conn.execute(sql, params).fetchone()


def _member_rows(conn, ws_id: str | None = None) -> list[tuple]:
    """`member` 里真实的行：`(kind, src_id, op, at_seq)`。"""
    where, params = ("", ()) if ws_id is None else (" WHERE ws_id = ?", (ws_id,))
    return [(str(row["kind"]), str(row["src_id"]), str(row["op"]), int(row["at_seq"]))
            for row in conn.execute(
                "SELECT kind, src_id, op, at_seq FROM member"
                f"{where} ORDER BY at_seq, m_id", params)]


def _requests(conn, ws_id: str | None = None) -> list[dict]:
    where, params = ("", ()) if ws_id is None else (" WHERE ws_id = ?", (ws_id,))
    return [dict(row) for row in conn.execute(
        "SELECT id, requested_by, ws_id, kind, src_id, task_key, state, seq, "
        "decided_by, decided_at, note FROM request"
        f"{where} ORDER BY id", params)]


def _commands_used(conn) -> int:
    row = _row(conn, "SELECT used_cmds FROM quota WHERE book = ?", (appdb.QUOTA_BOOK_CMD,))
    return 0 if row is None else int(row[0])


def _bytes_used(conn) -> int:
    row = _row(conn, "SELECT used_bytes FROM quota WHERE book = ?",
               (appdb.QUOTA_BOOK_BYTES,))
    return 0 if row is None else int(row[0])


def _store_head(path) -> int:
    store = MultiModelStore(str(path))
    try:
        return store.head
    finally:
        store.close()


def _snapshot(path) -> dict[str, bytes]:
    """语料目录的逐文件字节快照（"零字节变动"就是它，不是 mtime）。"""
    return {str(item.relative_to(path)): item.read_bytes()
            for item in sorted(path.rglob("*")) if item.is_file()}


def _fake_raw(**values) -> bytes:
    """`_fetch_raw` 的 fake：**平台形状**的 answer 响应（骨架取自真实录制）。

    ⚠️ 这里原来造的是"键是列名"的 payload。映射接上之后注册 kind 只吃平台形状，而
    "夹具形状与真实不符"正是上一轮审批测试全绿、真实数据全失败的根因 ⇒ 骨架钉在
    `tests/fixtures/zhihu/` 的真实录制上，只覆写取值。`answer_id` 与 key 一致（身份闸）。
    """
    values.setdefault("answer_id", MISSING)
    return answer_detail_payload(**values)


def _pending_id(conn, src_id: str = str(MISSING)) -> int:
    row = _row(conn, "SELECT id FROM request WHERE src_id = ?", (src_id,))
    assert row is not None, f"没有 src_id={src_id} 的申请"
    return int(row[0])


# ---------------------------------------------------------------- 流程 A / B


def test_flow_a_writes_only_a_member_row_and_never_a_request_or_a_quota_charge(env):
    """**流程 A**（主库有）：只写 `member(op='add')`；**不写 `request`、不扣配额**（D-46）。

    红的样子：照 spec §9 的字面"三件套一次做完"实现 ⇒ 平白多一条申请 + 一次配额；
    本用例的 `request` / `quota` 两条断言会红（而 `member` 那条照样绿）。
    """
    env.login(env.bob)
    ws_id = env.create("流程 A")

    code, out, err = env.add("answer", "1001", "--workspace", ws_id)
    assert code == 0, (out, err)

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", COMMITS)]
        assert _requests(conn) == [], "流程 A 没有申请可写（D-46）"
        assert _commands_used(conn) == 0, "流程 A 不扣配额（D-46）"
    finally:
        conn.close()
    assert _store_head(env.store) == COMMITS, "流程 A 不提交语料"


def test_flow_b_charges_once_writes_a_pending_request_and_no_member_row(env):
    """**流程 B**（主库无）：扣一次配额 + `request(pending)`；**不写成员行**、head 不变（P4）。

    红的样子：先加成员再申请 ⇒ 成员行多一行；不扣配额 ⇒ 配额 0；把 `request` 写成
    `approved`/`done` ⇒ state 那一段红；顺手提交语料 ⇒ head 红。
    """
    env.login(env.bob)
    ws_id = env.create("流程 B")

    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (out, err)
    assert "pending" in out and "request_id=" in out, out

    conn = env.conn()
    try:
        requests = _requests(conn)
        assert len(requests) == 1
        request = requests[0]
        assert request["state"] == appdb.REQUEST_PENDING
        assert request["seq"] is None
        assert request["ws_id"] == ws_id
        assert request["kind"] == "answer" and request["src_id"] == str(MISSING)
        assert re.fullmatch(corpus.TASK_KEY_PATTERN, request["task_key"]), request["task_key"]
        assert _member_rows(conn, ws_id) == [], (
            "P4 的原意：主库无 ⇒ **没有新的 op='add' 行**（不是'该 key 不在 member'）")
        assert _commands_used(conn) == 1, "流程 B 扣一次命令配额"
    finally:
        conn.close()
    assert _store_head(env.store) == COMMITS, "流程 B 的 head 不变"


def test_flow_b_leaves_existing_member_rows_untouched(env):
    """P4 的原意：撞主库没有的 key 时，**已存在的 `op='add'` 行一行不动**。

    红的样子：把"主库无"实现成"先清成员/先加成员"⇒ 既有行没了或多了一行。
    """
    env.login(env.bob)
    ws_id = env.create("既有成员")
    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0

    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (out, err)

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", COMMITS)], (
            "失败的 key 不许追加成员行，也不许动已有的 1001 行")
        assert _requests(conn)[0]["state"] == appdb.REQUEST_PENDING
    finally:
        conn.close()


def test_the_task_key_shape_is_the_crawler_contract():
    """`make_task_key` 的形状 `<prefix>__<endpoint>_p<n>`（与 `state.db.tasks` 同形）。

    强度在**精确值**那一行（`777__answers_p1`）；正则那行查的是格式，不是第二个证据。
    红的样子：落 NULL / 乱拼（`answer:777`）⇒ 抓取侧没有输入。
    """
    key = corpus.make_task_key("answer", "777")
    assert key == "777__answers_p1"
    assert re.fullmatch(corpus.TASK_KEY_PATTERN, key), key
    with pytest.raises(ValueError):
        corpus.make_task_key("answer", "777", page=0)


def test_make_task_key_refuses_inputs_that_would_break_the_contract():
    """**R8**：`task_key` 的唯一构造点自己校验，不靠"调用方保证 EntityKey 字母表"。

    这些输入拼出来的串要么正则匹配不上、要么有 `__` 歧义：
    `_x`（首字符下划线）、空 kind / 空 src_id、含 `__` 的 src_id、超长 endpoint。
    红的样子：只 `str()` 拼接 ⇒ 抓取侧拿到一个"看起来有任务、其实解不开"的 key。
    """
    for kind, src_id in (("answer", "_x"), ("", "777"), ("answer", ""),
                         ("answer", "a__b"),
                         # 只可能被 `_check_token` 挡住的两格：空格能过末正则，
                         # 去掉 `_check_token` 之后它们会被静默接受（R15）。
                         ("answer", "a b"), ("an swer", "777")):
        with pytest.raises(ValueError):
            corpus.make_task_key(kind, src_id)
    with pytest.raises(ValueError):
        corpus.make_task_key("x" * 65, "777")
    with pytest.raises(ValueError):
        corpus.make_task_key("answer", True)


def test_parse_raw_refuses_a_src_id_that_disagrees_with_the_key():
    """**R5**：抓取结果里的 `src_id` 与 key 不一致 ⇒ `ValueError`（不是静默 pop）。

    代码原先只 pop 不比对，注释却说"要和 key 一致"——注释与实现不符。现在比对：
    一致才丢（身份由 key 给），不一致当场拒（否则一条行会挂着别人的身份落盘）。
    """
    mismatched = answer_detail_payload(answer_id=1000)
    with pytest.raises(ValueError) as caught:
        corpus.parse_raw("answer", 9999, mismatched)
    assert "同一个身份" in str(caught.value)

    matched = answer_detail_payload(answer_id=9999)
    row = corpus.parse_raw("answer", 9999, matched)
    assert "src_id" not in row, "身份由 key 给，行里不带 src_id"
    assert row["author_id"] and row["body_text"], row


# ---------------------------------------------------------------- P8 幂等


def test_p8_the_same_key_requested_twice_is_one_row_and_prints_its_state(env):
    """**P8**：同一 key 连申请两次 ⇒ `request` **只有一行**，且第二次**打印了 `state`**。

    红的样子：每次新建 ⇒ 两行（而且第二条会撞 `request_open` 唯一索引）；不打印 `state`
    ⇒ 用户不知道"已经在队列里"，会一直重复申请。
    """
    env.login(env.bob)
    ws_id = env.create("P8")

    code, out, _ = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, out
    conn = env.conn()
    try:
        first_id = _pending_id(conn)
    finally:
        conn.close()

    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (out, err)
    assert f"request_id={first_id}" in out, out
    assert "state=pending" in out, f"命中时必须打印 state（P8）：{out!r}"

    conn = env.conn()
    try:
        requests = _requests(conn)
        assert len(requests) == 1, "同一 key 只能有一条未结申请"
        assert _commands_used(conn) == 1, "判重先于扣配额：命中时不再扣"
    finally:
        conn.close()


def test_cancelling_releases_the_key_and_another_application_charges_again(env):
    """`--cancel` 放行 `request_open`：同一 key 可重新申请，`used_cmds` **不退**（spec §7）。

    红的样子：撤回时删行而不是改状态 ⇒ 历史没了；不退的语义改成退还 ⇒ 第二次后额度仍是 1；
    索引没放行 ⇒ 第二次撞唯一键（1 而不是 0）。
    """
    env.login(env.bob)
    ws_id = env.create("撤回")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        first_id = _pending_id(conn)
    finally:
        conn.close()

    code, out, err = env.request("--cancel", str(first_id))
    assert code == 0, (out, err)
    assert "cancelled" in out and "不退" in out, out

    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (out, err)
    conn = env.conn()
    try:
        requests = _requests(conn)
        assert [item["state"] for item in requests] == ["cancelled", "pending"]
        assert requests[0]["id"] == first_id and requests[1]["id"] != first_id
        assert _commands_used(conn) == 2, "第二次申请要再扣一次（撤回不退）"
    finally:
        conn.close()


# ---------------------------------------------------------------- 流程 C：抓取路径


def test_p5_p6_the_fetch_path_records_the_post_commit_seq_and_joins_at_the_head(env, monkeypatch):
    """**P5 + P6 + 配额 + 字节账**：批准 → 抓取入库 → 提交之后读 head → 写成员行。

    四条一起断：
    * **P5**：实体首次出现于**批准那一次的 seq** ⇒ `read_at(seq-1)` 查不到、`read_at(seq)`
      查得到（把 seq 记成申请时 = 7 ⇒ `read_at(7)` 查得到 ⇒ 红）；
    * **P6**：成员行 `at_seq >= request.seq`（用申请时 head 7 写 ⇒ 7 < 8 ⇒ 红）；
    * **配额**：审批通过**不再扣**（`used_cmds` 仍是流程 B 的 1）；
    * **字节账**：抓取完成后回填 `used_bytes`（只入账、不拒绝）。
    """
    env.login(env.bob)
    ws_id = env.create("抓取路径")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(author_id=FOLLOWED, question_id=3001, body_text="抓回来的正文",
                    voteup_count=3, comment_count=0, created_at=9999)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)

    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (out, err)

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_DONE
        assert request["seq"] == COMMITS + 1, "seq = 提交后的 head（不是申请时的 head）"
        assert request["decided_by"] == env.alice
        assert request["decided_at"] is not None
        members = _member_rows(conn, ws_id)
        assert members == [("answer", str(MISSING), "add", request["seq"])], (
            f"P6：at_seq 必须 >= request.seq；收到 {members}")
        assert _commands_used(conn) == 1, "审批通过不重复扣配额"
        assert _bytes_used(conn) == len(raw), "抓取完成后回填字节账"
    finally:
        conn.close()

    store = MultiModelStore(str(env.store))
    try:
        key = EntityKey("answer", MISSING)
        assert store.read_at(COMMITS).get_row(key) is None, "P5：seq-1 时它还不在"
        assert store.read_at(COMMITS + 1).get_row(key) is not None, "P5：seq 时它出现"
        assert store.get_row(key) is not None
    finally:
        store.close()


def test_ingest_writes_the_vector_projection_too(env, monkeypatch):
    """**R9 的限制已兑现**：`ingest_raw` 现在把**行与向量写在同一个提交点**上。

    T-g 时这条用例钉的是"入库只有行、`get_vector` 为 None"（向量投影归 T-h 的交接）。
    T-h 把交接做完了：`corpus.ingest_raw` 走 `store.put(key, row=…, vector=…)`，于是
    `get_vector` 非 None、维度是库的维度、而且**能按向量检索到**（`store.hybrid` 的
    `vector_first` 那条路）。红的样子：把向量那一支删掉 / 退回 `put_row` ⇒ `get_vector`
    变回 None、向量检索也找不到它 ⇒ 本用例两条都红。

    ⚠️ 与 R4 是**两条不同的限制**：R4 钉"抓取真的走网络"（传输层注入），本条钉"入库
    同时写行与向量"。
    """
    env.login(env.bob)
    ws_id = env.create("行与向量")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(body_text="行与向量都写进来的正文", author_id=FOLLOWED, question_id=3001,
                    voteup_count=500, comment_count=0, created_at=9999)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)
    env.login(env.alice)
    assert env.request("--approve", "1")[0] == 0

    store = MultiModelStore(str(env.store), embedding=HashingEmbedding(dim=DIM))
    try:
        key = EntityKey("answer", MISSING)
        assert store.get_row(key) is not None, "行投影必须在（P5/P6 的载体）"
        vector = store.get_vector(key)
        assert vector is not None, (
            "向量投影**不在**：ingest_raw 只写了行（R9 的交接没有兑现）")
        assert len(vector) == DIM, f"向量的维度必须是库的维度 {DIM}：收到 {len(vector)}"
        # **正面读数**：不只看 get_vector，还真的按向量检索一次（向量先那条路）
        # `HOME` 关注了 `FOLLOWED`（夹具的两条 follow 边之一）：候选的作者必须是关注对象
        found = store.hybrid(text="行与向量都写进来的正文", follower=HOME,
                             min_voteup=0, k=5, order="vector_first")
        bodies = [row.get("body_text") for row in found]
        assert "行与向量都写进来的正文" in bodies, (
            f"按向量检索不到刚入库的实体（vector_first）：{bodies}")
    finally:
        store.close()


def test_p9_an_existing_entity_is_joined_without_fetching_and_seq_stays_null(env, monkeypatch):
    """**P9**：批准时主库**已有** ⇒ **不抓取**，直接 `done` + 自动加入，`seq` 保持 NULL。

    红的样子：不看主库就直接抓 ⇒ 注入的"一调就抛"的 `_fetch_raw` 被调用 ⇒ 本用例红；
    `seq` 记成 head ⇒ NULL 那条断言红。
    """
    env.login(env.bob)
    ws_id = env.create("P9")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0

    store = MultiModelStore(str(env.store))
    try:
        store.put_row(EntityKey("answer", MISSING),
                      {"author_id": FOLLOWED, "question_id": 3001,
                       "body_text": "别人先入库了", "voteup_count": 1,
                       "comment_count": 0, "created_at": 9999})
        head = store.head
    finally:
        store.close()
    assert head == COMMITS + 1

    def must_not_fetch(task_key):        # 被调用就是 P9 红
        raise AssertionError(f"P9：主库已有，不该抓取（task_key={task_key}）")

    monkeypatch.setattr(corpus, "_fetch_raw", must_not_fetch)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (out, err)
    assert "未抓取" in out, out

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_DONE
        assert request["seq"] is None, "没有为它提交过语料 ⇒ request.seq 保持 NULL"
        assert _member_rows(conn, ws_id) == [("answer", str(MISSING), "add", head)]
        assert _commands_used(conn) == 1
        assert _bytes_used(conn) == 0, "没抓取 ⇒ 没有字节可回填"
    finally:
        conn.close()


def test_fetch_failure_marks_failed_and_writes_no_corpus_bytes(env, monkeypatch):
    """抓取失败 ⇒ `failed` + `note`，**语料零字节变动**、没有成员行（spec §7 第 5 步）。

    红的样子：先写半条语料再报失败 ⇒ 快照红；不置 failed ⇒ state 红；顺手写成员行 ⇒ 红。
    """
    env.login(env.bob)
    ws_id = env.create("抓取失败")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    before = _snapshot(env.store)

    def boom(task_key):
        raise RuntimeError("网络炸了")

    monkeypatch.setattr(corpus, "_fetch_raw", boom)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 1, (code, out, err)
    assert "failed" in err and "网络炸了" in err, err

    assert _snapshot(env.store) == before, "抓取失败不许写语料"
    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_FAILED
        assert "网络炸了" in request["note"]
        assert request["seq"] is None
        assert _member_rows(conn, ws_id) == []
    finally:
        conn.close()


def test_the_real_fetch_path_fetches_through_the_injected_transport(env, monkeypatch):
    """**R4 的限制已兑现**：`_fetch_raw` 现在真的抓取——用例只换**传输层**。

    T-g 时这条用例钉的是"接缝还没接网络 ⇒ `--approve` 新实体必然 failed"。T-h 之后
    `_fetch_raw` 解析 `task_key` → 拼 URL → 交给 `corpus._http_get`。所以本用例注入的是
    **`_http_get`**（不是 `_fetch_raw`）：URL 拼装、`task_key` 校验、字节返回都还是生产
    代码——这就是"不联网也能验真实抓取路径"的形状。

    ⚠️ **换 `_http_get` 会把 `_urllib_get` 那一层一起绕过**（状态码判定、三个请求头、超时、
    压缩与大小都在那里）：那一层由 `tests/test_corpus_cli.py` 的 `test_urllib_get_*`
    （注入**假 `urlopen`**）覆盖，不在这里假装覆盖了（`DECISIONS` 的 D-59 ① 写的是同一分工）。

    断四样：请求真的发出去了（记下的 URL 逐字是那个端点）、URL 是从 `task_key` 拼的
    （`answer/9999` + `answers` 端点族）、`--approve` 成功且 `seq` 非 NULL、成员行按
    `request.seq` 落进区里；字节账记的是**传输层返回的那段字节**的长度。

    红的样子：把默认实现改回"抛 RuntimeError" / 返回空字节 ⇒ 传输层根本不会被调用 ⇒
    第一条断言红；URL 拼错（用 `members/` 打一个 answer）⇒ 第二条红；写不出向量 ⇒
    入库失败 ⇒ 三、四两条红。
    """
    env.login(env.bob)
    ws_id = env.create("真抓取")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0

    body = _fake_raw(body_text="真实抓取路径抓回来的正文", author_id=FOLLOWED,
                     question_id=3001, voteup_count=3, comment_count=0, created_at=9999)
    seen: list[str] = []

    def transport(url: str) -> bytes:            # 换的是**传输层**，不是 `_fetch_raw`
        seen.append(url)
        return body

    monkeypatch.setattr(corpus, "_http_get", transport)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (out, err)
    assert "Traceback" not in err and "Traceback" not in out, (out, err)

    assert seen == ["https://www.zhihu.com/api/v4/answers/9999"], (
        f"真实抓取路径应当为 answer/9999 拼出 answers 那个端点：{seen}")

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_DONE
        assert request["seq"] is not None, "抓取路径必须落下 seq（不是 NULL）"
        assert request["seq"] == COMMITS + 1, "seq = 提交后的 head"
        assert _member_rows(conn, ws_id) == [
            ("answer", str(MISSING), "add", request["seq"])], "成员行按 request.seq 落进区里"
        assert _bytes_used(conn) == len(body), "字节账记的是传输层返回的那段字节"
    finally:
        conn.close()
    assert _store_head(env.store) == COMMITS + 1


def test_a_locked_app_db_during_approval_is_busy_not_a_traceback(env, monkeypatch):
    """**R10**：`app.db` 被另一个连接握着写锁 ⇒ **2**（`Busy`），不是 Traceback。

    锁是在 `ingest_raw` 提交之后、`_persist_ingest_progress` 之前拿到的（这正是复审
    实测的那一格：`BEGIN IMMEDIATE` 抛 `database is locked`，原先不在 `main()` 的
    except 元组里）。断三样：码 **2**、stderr 无 Traceback、消息含"忙"/"重试"；
    并且 progress **回滚干净**（`seq` 仍 NULL、`used_bytes` 0、无成员行）——语料那一次
    提交已经发生，所以停回 `approved` 是预期状态，不是半写。
    """
    env.login(env.bob)
    ws_id = env.create("app.db 被占")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(body_text="锁竞争前的正文", author_id=FOLLOWED, question_id=3001,
                    voteup_count=0, comment_count=0, created_at=9999)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)

    real_ingest = corpus.ingest_raw
    lock_connections = []

    def ingest_then_hold_the_write_lock(store, kind, src_id, raw_bytes, **kwargs):
        seq = real_ingest(store, kind, src_id, raw_bytes, **kwargs)
        lock = appdb.connect(env.app_db)
        lock.execute("PRAGMA busy_timeout = 0")
        lock.execute("BEGIN IMMEDIATE")
        lock_connections.append(lock)
        return seq

    monkeypatch.setattr(corpus, "ingest_raw", ingest_then_hold_the_write_lock)
    real_connect = appdb.connect

    def short_busy_timeout(path, **kwargs):
        conn = real_connect(path, **kwargs)
        conn.execute("PRAGMA busy_timeout = 100")
        return conn

    monkeypatch.setattr(appdb, "connect", short_busy_timeout)
    env.login(env.alice)
    try:
        code, out, err = env.request("--approve", "1")
    finally:
        for lock in lock_connections:
            lock.rollback()
            lock.close()
    assert code == 2, (code, out, err)
    assert "Traceback" not in err and "Traceback" not in out, (out, err)
    assert "忙" in err and "重试" in err, err

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_APPROVED
        assert request["seq"] is None, "progress 整笔回滚：seq 与字节都不许半落"
        assert _bytes_used(conn) == 0
        assert _member_rows(conn, ws_id) == []
    finally:
        conn.close()
    assert _store_head(env.store) == COMMITS + 1, "语料那一次提交确实发生了（残留窗口）"


def test_an_index_failure_after_the_corpus_commit_is_not_called_zero_bytes(env, monkeypatch):
    """**R3**：`put_row` 先提交、再动派生索引 ⇒ 索引阶段抛时**语料已提交**。

    红的样子：catch 里一律写"语料零字节变动" ⇒ 与 `head` 已前进的事实相反（本用例断言
    note **不含**"零字节"，且点名"已提交"与 `head` 的前后值）。这不是"抓取失败"那一格
    （那一格 head 不变、文案仍说零字节，见上一条用例）。
    """
    env.login(env.bob)
    ws_id = env.create("索引失败")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(body_text="提交了但索引炸了", author_id=FOLLOWED, question_id=3001,
                    voteup_count=0, comment_count=0, created_at=9999)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)

    def index_boom(self, *args, **kwargs):
        raise RuntimeError("索引阶段炸了")

    monkeypatch.setattr(MultiModelStore, "_apply_row_work", index_boom)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 1, (code, out, err)
    assert "failed" in err and "索引阶段炸了" in err, err
    assert "零字节" not in err, f"语料已提交，不许说零字节：{err!r}"

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_FAILED
        assert "索引阶段炸了" in request["note"]
        assert "零字节" not in request["note"]
        assert "已提交" in request["note"] and "head" in request["note"], request["note"]
        assert request["seq"] is None
        assert _member_rows(conn, ws_id) == []
    finally:
        conn.close()
    assert _store_head(env.store) == COMMITS + 1, "语料确实提交了（head 前进了）"


def test_approving_after_the_workspace_vanished_rejects_without_fetching(env, monkeypatch):
    """区被删后 `--approve` ⇒ `rejected` + `note`，**不抓取**（spec §7 第 1 步）。

    夹具要手工删 `workspace` 行：命令层的 `--delete` 会先把未决申请收成 `rejected`
    （T-e 的收口），根本走不到审批这一步。红的样子：照抓 ⇒ 注入的 fake 被调用 ⇒ 红。
    """
    env.login(env.bob)
    ws_id = env.create("区没了")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        conn.execute("DELETE FROM workspace WHERE ws_id = ?", (ws_id,))
        conn.commit()
    finally:
        conn.close()

    def must_not_fetch(task_key):
        raise AssertionError("区没了不该抓取")

    monkeypatch.setattr(corpus, "_fetch_raw", must_not_fetch)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (out, err)
    assert "rejected" in out and "未抓取" in out, out

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_REJECTED
        assert appdb.WORKSPACE_DELETED_NOTE in request["note"]
        assert request["decided_by"] == env.alice
        assert _member_rows(conn, ws_id) == []
    finally:
        conn.close()


def test_p6_the_member_row_uses_the_head_read_after_the_commit(env, monkeypatch):
    """**P6 的"用 `>=` 不用等号"现场**：审批期间插进别人的提交 ⇒ 成员行用**再读一次**的 head。

    注入点 `corpus._after_request_ingest` 在"我们的提交已经落、读 head 之前"再提交一条
    别的实体（这就是 spec §3.2 说的"审批路径没有锁，交错是允许的"）。于是
    `request.seq` = 8、当前 head = 9。正确实现写 `at_seq = 9`（>= seq）；把
    `at_seq` 写成 `request.seq` 的实现写 8——本用例断的是 **`at_seq == head`**，
    所以它红（而"只用 >= 断言"的写法会放过后者，G75 那类"判据宽了一格"）。

    红的样子：`at_seq = seq` ⇒ 成员行 8、head 9 ⇒ 最后一段红；顺手把 `seq` 记成 head
    ⇒ P5 那条用例红（两条分工不同）。
    """
    env.login(env.bob)
    ws_id = env.create("交错")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(body_text="交错里的正文", author_id=FOLLOWED, question_id=3001,
                    voteup_count=0, comment_count=0, created_at=9999)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)

    def another_writer(open_store):
        # 用**同一个已打开的 store** 落一条别人的提交：另开一个句柄会被库锁挡住
        # （那也不是"同一个库上的另一个写者"）。put_row 自己提交一次 ⇒ head 再前进一格。
        open_store.put_row(EntityKey("answer", 8888),
                           {"body_text": "别人的提交", "author_id": OTHER,
                            "question_id": 3001, "voteup_count": 0,
                            "comment_count": 0, "created_at": 8888})

    monkeypatch.setattr(corpus, "_after_request_ingest", another_writer)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (out, err)

    head = _store_head(env.store)
    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["seq"] == COMMITS + 1, "seq 是我们那次提交的号"
        assert head == COMMITS + 2, "别人的提交让 head 又前进了一次"
        members = _member_rows(conn, ws_id)
        assert members == [("answer", str(MISSING), "add", head)], (
            f"P6：成员行必须用再读一次的 head（{head}），不是 request.seq；收到 {members}")
    finally:
        conn.close()


# ---------------------------------------------------------------- 重复审批 / 可续跑


def test_approving_a_done_request_does_nothing_again(env, monkeypatch):
    """重复 `--approve` 同一条 ⇒ **不重复抓取、不重复入库、不重复写成员行**。

    红的样子：不判 `done` ⇒ 再抓一次（fake 抛）/ 再写一行成员行 / head 前进。
    """
    env.login(env.bob)
    ws_id = env.create("重复审批")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(body_text="一次就够", author_id=FOLLOWED, question_id=3001,
                    voteup_count=0, comment_count=0, created_at=9999)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)
    env.login(env.alice)
    assert env.request("--approve", "1")[0] == 0
    head_after_first = _store_head(env.store)

    def must_not_fetch(task_key):
        raise AssertionError("done 之后不该再抓")

    monkeypatch.setattr(corpus, "_fetch_raw", must_not_fetch)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (out, err)
    assert "已是 done" in out, out
    assert _store_head(env.store) == head_after_first, "不许再提交一次语料"

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", str(MISSING), "add", head_after_first)]
        assert _commands_used(conn) == 1
        assert len(_requests(conn)) == 1
    finally:
        conn.close()


def test_an_approved_request_with_seq_resumes_without_fetching_again(env, monkeypatch):
    """`approved` 是**可续跑中间态**：`seq` 已落、成员行还没写 ⇒ 重入只补成员行。

    红的样子：不看 `seq` 就再抓一次（fake 抛）⇒ 红；把 `done` 写死成 `seq=None` ⇒ 红。
    """
    env.login(env.bob)
    ws_id = env.create("续跑")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0

    # 模拟"上一次审批的抓取入库已经成功、但成员行没写成"：实体在 seq=8，request 停在 approved。
    store = MultiModelStore(str(env.store))
    try:
        store.put_row(EntityKey("answer", MISSING),
                      {"body_text": "续跑的正文", "author_id": FOLLOWED,
                       "question_id": 3001, "voteup_count": 0,
                       "comment_count": 0, "created_at": 9999})
        seq = store.head
    finally:
        store.close()
    conn = env.conn()
    try:
        conn.execute("UPDATE request SET state = 'approved', seq = ? WHERE id = 1", (seq,))
        conn.commit()
    finally:
        conn.close()

    def must_not_fetch(task_key):
        raise AssertionError("可续跑中间态不该再抓")

    monkeypatch.setattr(corpus, "_fetch_raw", must_not_fetch)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (out, err)

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_DONE
        assert request["seq"] == seq
        assert _member_rows(conn, ws_id) == [("answer", str(MISSING), "add", seq)]
    finally:
        conn.close()


def test_a_crash_between_ingest_and_join_resumes_without_refetching(env, monkeypatch):
    """**R1**：`ingest` 提交后立刻单独提交 `approved + seq` ⇒ 崩在 join 前能真正续跑。

    第一段把 `_after_request_ingest` 设成"抛"（模拟语料已提交、join 还没跑的崩溃），
    断言库里留下 **`approved + seq`** 且字节账已经落（不是 NULL）。第二段重入
    `--approve`：**不许再抓**（fake 一调就抛）、`seq` 是第一次那个值、`done`、成员行补上、
    `used_bytes` 仍是第一次的读数（不重复记）。

    红的样子：`seq` 只在 `done` 里落盘 ⇒ 第一段 `seq` 是 NULL（红），第二段会走
    "主库已有"分支 ⇒ 输出"未抓取"、`seq` 仍 NULL（红）；字节账不落 ⇒ 第二段
    `used_bytes` 是 0（红）。
    """
    env.login(env.bob)
    ws_id = env.create("崩溃重入")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(body_text="崩溃前的正文", author_id=FOLLOWED, question_id=3001,
                    voteup_count=0, comment_count=0, created_at=9999)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)

    def crash_after_ingest(store):
        raise RuntimeError("模拟：语料已提交、join 之前崩了")

    monkeypatch.setattr(corpus, "_after_request_ingest", crash_after_ingest)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 1, (code, out, err)
    assert "模拟" in err, err

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_APPROVED, (
            "崩溃后必须停在可续跑的 approved，不是 done / failed")
        assert request["seq"] == COMMITS + 1, "seq 必须在 ingest 之后立刻落盘（R1）"
        assert _bytes_used(conn) == len(raw), "字节账必须与 seq 同一次落盘"
        assert _member_rows(conn, ws_id) == [], "join 还没跑：成员行不在"
    finally:
        conn.close()

    def must_not_fetch(task_key):
        raise AssertionError("R1：approve + seq 已落，重入不许再抓")

    monkeypatch.setattr(corpus, "_fetch_raw", must_not_fetch)
    monkeypatch.setattr(corpus, "_after_request_ingest", None)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (out, err)

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_DONE
        assert request["seq"] == COMMITS + 1, "重入不许改写 seq"
        assert _bytes_used(conn) == len(raw), "重入不许重复记字节账"
        assert _member_rows(conn, ws_id) == [("answer", str(MISSING), "add", COMMITS + 1)]
    finally:
        conn.close()


# ---------------------------------------------------------------- D-57 的复核：fail-closed


def test_a_request_seq_beyond_the_current_head_fails_closed(env, monkeypatch):
    """**D-57 复核的 fail-closed 一格**：`seq > head` ⇒ `failed` + note、**不写成员行**。

    这种状态命令产生不了（`seq` 只由本次提交产生）；重建 / 还原 / 手工 SQL 才造得出。
    红的样子：拿 `seq` 当 `at_seq` 硬写 ⇒ 被 `set_member` 拒成 `ValueError`（Traceback / 1
    但没有 note）；或者静默写一行 `at_seq < seq` ⇒ 成员行断言红。本用例同时断"不吐
    Traceback"：`main()` 返回整数，不是异常。
    """
    env.login(env.bob)
    ws_id = env.create("head 变小")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        conn.execute("UPDATE request SET state = 'approved', seq = 99 WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    def must_not_fetch(task_key):
        raise AssertionError("seq 已落，不该再抓")

    monkeypatch.setattr(corpus, "_fetch_raw", must_not_fetch)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 1, (code, out, err)
    assert "failed" in err and "seq=99" in err and "head=7" in err, err

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_FAILED
        assert "不是合法提交号" in request["note"] and "head=7" in request["note"]
        assert _member_rows(conn, ws_id) == [], "fail-closed 不写成员行"
    finally:
        conn.close()


@pytest.mark.parametrize("bad_seq", [0, -1])
def test_a_non_positive_request_seq_fails_closed(env, monkeypatch, bad_seq):
    """**R2**：`seq=0` / `seq=-1` 也 fail-closed（不能把 0/-1 写成成员行的 `at_seq`）。

    命令只会产生 `seq ≥ 1`；0 / 负数是手工 SQL / 还原造出来的。红的样子：只判
    `seq > head` ⇒ 0 / -1 照写成员行、`state=done`、`seq` 原样存进库 ⇒ 本用例红。
    """
    env.login(env.bob)
    ws_id = env.create(f"seq={bad_seq}")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        conn.execute("UPDATE request SET state = 'approved', seq = ? WHERE id = 1",
                     (bad_seq,))
        conn.commit()
    finally:
        conn.close()

    def must_not_fetch(task_key):
        raise AssertionError("seq 已落，不该再抓")

    monkeypatch.setattr(corpus, "_fetch_raw", must_not_fetch)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 1, (code, out, err)
    assert "failed" in err and f"seq={bad_seq}" in err and "不是合法提交号" in err, err

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_FAILED
        assert request["seq"] == bad_seq, "失败不改写那条非法 seq（note 里已点名）"
        assert _member_rows(conn, ws_id) == [], "fail-closed 不写成员行"
    finally:
        conn.close()


def test_create_request_is_idempotent_under_two_concurrent_writers(env, monkeypatch):
    """**R7 / R6 的判据**：两条真线程同时 `create_request` ⇒ 一行 + 配额 1。

    `_before_request_insert` 把两条都放进"外层查重之后、取写锁之前"那个窗口；没有
    内层复查（拿到 `BEGIN IMMEDIATE` 之后再查一次）的实现会让第二条**扣配额并插入**，
    撞 `request_open` 唯一索引 ⇒ 本用例红（M01 就是把这个内层复查改坏的变异体）。
    只在顺序调用下测，内层复查永远不可达——这就是 M01 之前 SURVIVED 的原因。
    """
    env.login(env.bob)
    ws_id = env.create("并发申请")
    store_id = appdb.store_id(env.store)
    barrier = threading.Barrier(2)

    def both_past_the_outer_check():
        barrier.wait(timeout=10)

    monkeypatch.setattr(appdb, "_before_request_insert", both_past_the_outer_check)
    results: list[tuple[int, bool]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        conn = appdb.connect(env.app_db)
        try:
            row, created = appdb.create_request(
                conn, requested_by=env.bob, ws_id=ws_id, kind="answer",
                src_id=str(MISSING), task_key="9999__answers_p1",
                store_id=store_id, day=appdb.business_day())
            conn.commit()
            results.append((int(row["id"]), created))
        except BaseException as exc:            # 唯一索引撞出来也走这里 ⇒ 用例红
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert not any(thread.is_alive() for thread in threads), "并发用例超时（可能是死锁）"
    assert errors == [], f"并发写抛了：{errors!r}"

    assert sorted(created for _row_id, created in results) == [False, True]
    assert len({row_id for row_id, _created in results}) == 1, "两条线程必须拿到同一 id"
    conn = env.conn()
    try:
        assert len(_requests(conn)) == 1, "同一 key 只能有一行"
        assert _commands_used(conn) == 1, "只能扣一次配额"
    finally:
        conn.close()


def test_a_failed_request_frees_the_key_for_a_new_application(env, monkeypatch):
    """**R7**：`failed` 放行 `request_open` ⇒ 同一 key 可以重新申请（并再扣一次配额）。

    红的样子：把 failed 也算"未结" ⇒ 第二次申请被唯一索引挡住 / 静默返回旧 id（而且
    状态是 failed，用户永远等不到审批）。
    """
    env.login(env.bob)
    ws_id = env.create("失败后可重来")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0

    def boom(task_key):
        raise RuntimeError("第一次失败")

    monkeypatch.setattr(corpus, "_fetch_raw", boom)
    env.login(env.alice)
    assert env.request("--approve", "1")[0] == 1
    conn = env.conn()
    try:
        assert _requests(conn)[0]["state"] == appdb.REQUEST_FAILED
    finally:
        conn.close()

    env.login(env.bob)
    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (out, err)
    assert "request_id=" in out, out

    conn = env.conn()
    try:
        assert [item["state"] for item in _requests(conn)] == ["failed", "pending"]
        assert _commands_used(conn) == 2, "重新申请要再扣一次（失败不退）"
    finally:
        conn.close()


def test_the_request_test_hooks_are_none_in_production():
    """**R7 / R11**：注入点在生产路径上必须是 `None`（误设会把正常路径拖慢/拖死）。

    清单**只有一份**：`appdb.TEST_HOOKS`（模块名 → 属性名）。遍历它而不是手写断言，
    是为了让"新增钩子忘了加进清单"由下一条用例（`test_every_hook_is_registered`）抓，
    而不是靠下一个人记得回来改这里。默认不是 None 的实现会让每一次审批/转申请都去等
    一个没人设的 barrier。
    """
    import importlib

    for module_name, names in appdb.TEST_HOOKS.items():
        module = importlib.import_module(module_name)
        for name in names:
            assert getattr(module, name) is None, (
                f"{module_name}.{name} 在生产路径上必须是 None（只给判据用）")


def test_every_hook_is_registered():
    """**R11 的"判据的判据"**：`src/sentidb` 里每个模块级 `_before_*` / `_after_*`
    变量都**恰好**在 `appdb.TEST_HOOKS` 里出现一次。

    只用清单断言 `None` 会漏掉"第 7 个钩子加进来但没人登记"——那份清单自己没人数。
    这里用 `ast` 扫源码（不靠 import 的副作用）：多出来的钩子 ⇒ `未登记` 那半边红；
    清单里写了一个不存在的名字 ⇒ `找不到` 那半边红。
    """
    import ast
    from pathlib import Path

    root = Path(appdb.__file__).resolve().parent
    found: set[tuple[str, str]] = set()
    for path in sorted(root.rglob("*.py")):
        parts = [part for part in path.relative_to(root).with_suffix("").parts
                 if part != "__init__"]
        module_name = ".".join(("sentidb", *parts))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                name = node.target.id
            elif (isinstance(node, ast.Assign) and len(node.targets) == 1
                  and isinstance(node.targets[0], ast.Name)):
                name = node.targets[0].id
            else:
                continue
            if re.match(r"^_(before|after)_", name):
                found.add((module_name, name))

    registered = {(module_name, name)
                  for module_name, names in appdb.TEST_HOOKS.items()
                  for name in names}
    unregistered = sorted(found - registered)
    missing = sorted(registered - found)
    assert not unregistered, (
        "这些注入点没登记进 `appdb.TEST_HOOKS`（新增钩子必须登记，否则没人断言它"
        f"在生产路径是 None）：{unregistered}")
    assert not missing, (
        f"`appdb.TEST_HOOKS` 里有在 `src/sentidb` 找不到的名字（清单漂了）：{missing}")
    assert found, "一个钩子都没扫到——扫描路径或命名前缀大概不对"


# ---------------------------------------------------------------- 配额 / 拒绝


def test_reject_keeps_the_command_quota_charged(env):
    """`--reject` 不**退还**配额：`used_cmds` 仍是流程 B 扣的那一次（spec §9 的"命令消耗"）。

    红的样子：拒绝时减 `used_cmds` ⇒ 本用例红。理由写进 `_reject_request` 的 docstring：
    `--cancel` 明写不退，两条终结态必须同一套账；否则"撤回后重申请"与"被拒后重申请"
    会有两种额度。
    """
    env.login(env.bob)
    ws_id = env.create("拒绝")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        assert _commands_used(conn) == 1
    finally:
        conn.close()

    env.login(env.alice)
    code, out, err = env.request("--reject", "1", "--note", "这个 key 不收")
    assert code == 0, (out, err)
    assert "rejected" in out and "不退" in out, out

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_REJECTED
        assert request["note"] == "这个 key 不收"
        assert request["decided_by"] == env.alice
        assert _commands_used(conn) == 1, "拒绝不退配额"
    finally:
        conn.close()

    # 已结案的申请不能再拒（3）——否则状态会被反复改写
    code, out, err = env.request("--reject", "1")
    assert code == 3, (code, out, err)


def test_rejecting_an_approved_request_keeps_the_committed_corpus_row(env, monkeypatch):
    """**R12**：`--reject` 一条 `approved + seq` ⇒ 语料行**保留**、申请 `rejected`、无成员行。

    这是 R1 的两阶段提交造出来的一条**真实状态**：progress 已经提交了语料对应的
    `approved + seq + 字节`，随后 admin 拒绝 ⇒ 语料里多了一行不被任何工作区引用。
    本用例把它钉成**可观察行为**（D-58 已登记），而不是暗格：

    * 语料 `get_row` 有行（不会被拒绝操作删掉——删语料是 K1–K6 的职责）；
    * `seq` 保留 8、`used_bytes` 保留（都发生在拒绝之前）；
    * 成员集为空（join 没跑过）；
    * 配额仍是一次（拒绝不退）。

    红的样子：把拒绝实现成"顺手删语料/清 seq"⇒ 前两条红；顺手写成员行 ⇒ 第三条红。
    """
    env.login(env.bob)
    ws_id = env.create("拒绝已入库")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(body_text="拒绝前已入库", author_id=FOLLOWED, question_id=3001,
                    voteup_count=0, comment_count=0, created_at=9999)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)
    env.login(env.alice)
    assert env.request("--approve", "1")[0] == 0

    # 把"join 还没跑"的状态造出来：approve 已经 done，手工撤回成员行与 done。
    conn = env.conn()
    try:
        conn.execute("DELETE FROM member WHERE ws_id = ?", (ws_id,))
        conn.execute("UPDATE request SET state = 'approved' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    code, out, err = env.request("--reject", "1", "--note", "批完又不要了")
    assert code == 0, (out, err)

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_REJECTED
        assert request["seq"] == COMMITS + 1, "seq 是拒绝之前落的，不因拒绝清空"
        assert _bytes_used(conn) == len(raw)
        assert _commands_used(conn) == 1
        assert _member_rows(conn, ws_id) == []
    finally:
        conn.close()
    store = MultiModelStore(str(env.store))
    try:
        assert store.get_row(EntityKey("answer", MISSING)) is not None, (
            "拒绝不清语料：多出来的那一行由 D-58 登记，处置归 T-k / 人工核对")
    finally:
        store.close()


# ---------------------------------------------------------------- D-51：非 admin


def test_d51_a_user_cannot_approve_or_reject(env, monkeypatch):
    """**D-51 那一格**：非 admin 跑 `--approve` / `--reject` ⇒ **3**（而**不是**"未登录"）。

    红的样子：审批那道门退化成"登录了就行"⇒ 0（并且真的动申请/触发抓取）；
    文案不含 `admin` ⇒ 用户分不清"权限不够"与"没登录"（spec P1 的文案区分）。
    """
    env.login(env.bob)
    ws_id = env.create("D-51")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0

    def must_not_fetch(task_key):
        raise AssertionError("非 admin 不该走到抓取")

    monkeypatch.setattr(corpus, "_fetch_raw", must_not_fetch)
    for argv in (("--approve", "1"), ("--reject", "1")):
        code, out, err = env.request(*argv)
        assert code == 3, (argv, code, out, err)
        assert "admin" in err, (argv, err)
        assert "session expired" not in err and "mm-login" not in err, (
            "这是权限，不是未登录（P1 的文案区分）", err)

    conn = env.conn()
    try:
        assert _requests(conn)[0]["state"] == appdb.REQUEST_PENDING, "被拒的审批不许动申请"
    finally:
        conn.close()


def test_a_user_can_list_own_requests_but_not_the_whole_queue(env):
    """`--mine` 任何登录者；`--list` **仅 admin**（spec §6.1 的 `mm-request` 那一行）。

    红的样子：把 `--list` 也放给 user ⇒ 第二条红；`--mine` 漏掉别人的过滤 ⇒ 第三条红。
    """
    env.login(env.bob)
    ws_id = env.create("列表")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0

    code, out, err = env.request("--mine")
    assert code == 0, (out, err)
    assert "pending" in out and str(MISSING) in out, out

    code, out, err = env.request("--list")
    assert code == 3, (code, out, err)
    assert "admin" in err, err

    env.login(env.carol)
    code, out, err = env.request("--mine")
    assert code == 0, (out, err)
    assert str(MISSING) not in out, "`--mine` 不列别人的申请"

    env.login(env.alice)
    code, out, err = env.request("--list")
    assert code == 0, (out, err)
    assert "pending" in out and str(MISSING) in out, out


def test_cancelling_someone_elses_request_is_refused(env):
    """`--cancel` 只认**申请人自己**的 `pending`：别人的 / 已 `approved` 的都 ⇒ 3。

    红的样子：只校验"登录了"⇒ 0，并且真的把别人的申请撤掉。
    """
    env.login(env.bob)
    ws_id = env.create("别人的申请")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0

    env.login(env.carol)
    code, out, err = env.request("--cancel", "1")
    assert code == 3, (code, out, err)
    conn = env.conn()
    try:
        assert _requests(conn)[0]["state"] == appdb.REQUEST_PENDING
    finally:
        conn.close()

    env.login(env.alice)
    code, out, err = env.request("--cancel", "1")
    assert code == 3, (code, out, err)

    env.login(env.bob)
    conn = env.conn()
    try:
        conn.execute("UPDATE request SET state = 'approved' WHERE id = 1")
        conn.commit()
    finally:
        conn.close()
    code, out, err = env.request("--cancel", "1")
    assert code == 3, (code, out, err)


def test_approving_an_unknown_request_id_is_a_usage_error(env):
    """不存在的 `req_id` ⇒ 3（申请按 id 寻址；不猜、不静默成功）。"""
    env.login(env.alice)
    code, out, err = env.request("--approve", "424242")
    assert code == 3, (code, out, err)
    assert "没有这条申请" in err, err
