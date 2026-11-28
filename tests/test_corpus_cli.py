"""语料命令（线 6 / T-h）：`mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete`。

## 这一组判据钉的是什么

* **P1（权限）**：user 跑三条 `mm-corpus-*` ⇒ **3**，消息含"权限"、**不含**
  `session expired` / `mm-login`；而且**拒绝发生在开语料库之前**——语料目录逐文件字节、
  `head`、`commit.json` 的 mtime 都不变（读数不是恒真的：`LOCK` 在夹具里被删掉，
  只要命令真的开过库，它就会以新 pid 的字节重新出现）；
* **抓取只有一处**：`mm-corpus-add` / `mm-corpus-update` 都经 `corpus._fetch_raw`
  （用例注入的是**传输层** `corpus._http_get`，于是 URL 拼装与 task_key 校验仍是生产
  代码）；URL 逐字是 `answers/9999` 那个端点；`delete` 不抓取（传输层一次都不被调）；
* **入库 = 行 + 向量同一个提交点**：`get_row` 与 `get_vector` 同时非 None、维度是库的
  维度、`AS OF (seq-1)` 查不到而 `AS OF seq` 查得到；抓取失败时**语料零字节变动**；
* **`--update` 的"改"**：只追加新版本（`seq` 前进），`member` 一行不动，旧读在
  `AS OF` 里仍在、新读拿到新内容；
* **`--delete` 的 K1–K6**：`user` 走 `cascade.delete_user`（K1 他的回答/文章/想法、
  K2 他的评论、K3 挂在他回答下的别人的评论、K4 follow 出边与入边、K5 **一个提交点**、
  K6 删完没有行引用已删的键）；`answer` **不带走评论**但把"留下了几条"说出来
  （spec-2 §4.2：不许给非 user 的 kind 发明级联）；
* **幂等与不可逆**：重复删除不写第二遍墓碑（`head` 不变）；缺 `--yes` 且 stdin 不是终端
  ⇒ **3** 且一个字节都不写（spec-4 §1.2 的"二次确认"）；
* **配额口径**：三条都**不扣命令次数**（`used_cmds` 的 +1 在"转申请那一刻"）；两条抓取的
  把 raw 字节记到**执行者**名下（只入账、不拒绝）；`delete` 不产生字节；
* **D-58 R12 的那种行**（`--reject` 留下的、不被任何工作区引用的语料行）照样能删——
  本命令不读 `member`；反过来，删掉被工作区引用的实体时 `member` 行**保留**（spec §3.3）。

## 前置状态（每条用例都假设它们）

夹具建一个**真的**多模型库，`head` 钉成 **10**（2 个 user 行 + 2 条回答 + 1 篇文章 +
1 条想法 + 2 条评论 + 2 条 follow 边）：U1 拥有 A1 / AR1 / P1 / C2，U2 拥有 A2 / C1，
其中 **C1 是 U2 写在 U1 的回答 A1 下的评论**（K3 的被测对象）、**C2 是 U1 写在 U2 的
回答 A2 下的评论**。`app.db` 里有 alice(admin) / bob(user) / carol(user)。抓取一律注入
传输层 fake（spec §7：真联网只允许手工验收）。
"""
from __future__ import annotations

import io
import json
import os
import sys
import urllib.error

import pytest

from conftest import answer_detail_payload, user_profile_payload
from sentidb import appdb, cascade, corpus
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 8
#: 夹具**恰好**提交这么多次（`head` 断言与"一个提交点"的读数都以它为前提）。
COMMITS = 10

U1 = f"{0x11:032x}"
U2 = f"{0x22:032x}"
A1, A2 = 7001, 7002
AR1, P1 = 8001, 9001
C1, C2 = 6001, 6002                      # C1 挂在 A1 下（U2 写的）、C2 挂在 A2 下（U1 写的）
MISSING = 9999                           # 主库里没有的实体：`mm-corpus-add` 的被测对象


# ---------------------------------------------------------------- 夹具


def _make_store(path):
    """一个真的小多模型库，`head` 钉成 `COMMITS`（10）。"""
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for user_id, token in ((U1, "u1"), (U2, "u2")):
        store.put_row(EntityKey("user", user_id),
                      {"url_token": token, "name": token, "headline": "",
                       "follower_count": 0, "answer_count": 1})
    for answer_id, author in ((A1, U1), (A2, U2)):
        text = f"回答正文 {answer_id}"
        store.put(EntityKey("answer", answer_id),
                  row={"author_id": author, "question_id": 3001, "body_text": text,
                       "voteup_count": 10, "comment_count": 1, "created_at": answer_id},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.put_row(EntityKey("article", AR1),
                  {"author_id": U1, "title": "文章", "excerpt": "摘要", "created_at": AR1})
    store.put_row(EntityKey("pin", P1),
                  {"author_id": U1, "body_text": "想法", "created_at": P1})
    for comment_id, answer_id, author in ((C1, A1, U2), (C2, A2, U1)):
        text = f"评论正文 {comment_id}"
        store.put(EntityKey("comment", comment_id),
                  row={"answer_id": answer_id, "author_id": author, "body_text": text,
                       "like_count": 0, "dislike_count": 0, "created_at": comment_id,
                       "child_comment_count": 0, "is_author": 0},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.put_edge("follow", U2, U1)
    store.put_edge("follow", U1, U2)
    head = store.head
    store.close()
    assert head == COMMITS, f"夹具前提：head 必须是 {COMMITS} 次提交，实际 {head}"
    return path


class Env:
    """一个 `app.db`（alice=admin、bob=user、carol=user）+ 一个 `head == 10` 的语料库。"""

    def __init__(self, app_db, alice, bob, carol, store, cli) -> None:
        self.app_db = app_db
        self.alice = alice
        self.bob = bob
        self.carol = carol
        self.store = store
        self.cli = cli

    def login(self, principal_id: int) -> None:
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, principal_id, store=self.store)

    def _run(self, command: str, *argv: str):
        return self.cli(command, "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def add(self, *argv: str):
        return self._run("mm-corpus-add", *argv)

    def update(self, *argv: str):
        return self._run("mm-corpus-update", *argv)

    def delete(self, *argv: str):
        return self._run("mm-corpus-delete", *argv)

    def member(self, *argv: str):
        return self._run("mm-ws-add", *argv)

    def workspace(self, *argv: str):
        return self._run("mm-workspace", *argv)

    def conn(self):
        return appdb.connect(self.app_db)

    def create(self, name: str) -> str:
        import re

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


def _commands_used(conn) -> int:
    row = _row(conn, "SELECT used_cmds FROM quota WHERE book = ?", (appdb.QUOTA_BOOK_CMD,))
    return 0 if row is None else int(row[0])


def _bytes_used(conn) -> int:
    row = _row(conn, "SELECT used_bytes FROM quota WHERE book = ?",
               (appdb.QUOTA_BOOK_BYTES,))
    return 0 if row is None else int(row[0])


def _member_rows(conn, ws_id: str | None = None) -> list[tuple]:
    where, params = ("", ()) if ws_id is None else (" WHERE ws_id = ?", (ws_id,))
    return [(str(row["kind"]), str(row["src_id"]), str(row["op"]), int(row["at_seq"]))
            for row in conn.execute(
                "SELECT kind, src_id, op, at_seq FROM member"
                f"{where} ORDER BY at_seq, m_id", params)]


def _store_head(path) -> int:
    store = MultiModelStore(str(path))
    try:
        return store.head
    finally:
        store.close()


def _head_from_commit(path) -> int:
    """直接读 `commit.json` 的 `head`：**不开库**（开库会建 `LOCK`，把"什么都没写"的
    字节快照读数污染成"多了一个文件"——那是夹具在写盘，不是被测命令）。"""
    return int(json.loads((path / "commit.json").read_text(encoding="utf-8"))["head"])


def _snapshot(path, *, skip_lock: bool = False) -> dict[str, bytes]:
    """语料目录逐文件字节快照（"零字节变动"就是它，不是 mtime）。

    `skip_lock=True` 用于"命令**开了**库、但一笔都没提交"的那一格：开库本身会建 `LOCK`
    （那是锁文件的产生，不是语料变了），而剩下的每一个文件都必须逐字节不变。
    """
    return {str(item.relative_to(path)): item.read_bytes()
            for item in sorted(path.rglob("*"))
            if item.is_file() and not (skip_lock and item.name == "LOCK")}


def _fake_raw(**values) -> bytes:
    """任意 JSON 对象（分页页体 / 自定义 kind 的行投影）：`json.dumps` 的直通。"""
    return json.dumps(values, ensure_ascii=False).encode("utf-8")


def _answer_body(**overrides) -> bytes:
    """**平台形状**的 answer 响应：骨架取自真实录制（`tests/fixtures/zhihu/`），只覆写取值。

    ⚠️ 这里原来造的是"键是列名"的 payload（`body_text=` / `author_id=` 直接当列）。
    平台单实体映射接上之后，注册 kind **只吃平台形状**——而"夹具形状与真实不符"正是上一轮
    审批测试全绿、真实数据全失败的根因，所以这里钉在真实录制的字段集上。
    `answer_id` 要与 key 一致（身份闸）。
    """
    values = {"answer_id": MISSING, "author_id": U2, "question_id": 3001,
              "body_text": "抓回来的正文", "voteup_count": 3, "comment_count": 0,
              "created_at": MISSING}
    values.update(overrides)
    return answer_detail_payload(**values)


class Transport:
    """`corpus._http_get` 的 fake：记下每个 URL，返回预置的响应体。"""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        return self.body


def _drop_lock(store) -> None:
    """删掉 `LOCK`：这样"命令有没有真的开过库"在字节快照上看得见（同一个进程 pid 相同，
    留着旧 `LOCK` 时"重新打开"与"没打开"的字节一模一样 ⇒ 那是一条恒真读数）。"""
    (store / "LOCK").unlink(missing_ok=True)


class FakeResponse:
    """`urllib.request.urlopen(...)` 的返回值（判据注入的是**假 `urlopen`**，不是
    `_http_get`）：于是 `_urllib_get` 那一层**真的跑**——状态码、请求头、超时、压缩、大小
    全在生产代码里。"""

    def __init__(self, *, status: int = 200, body: bytes = b"{}", headers=None) -> None:
        self.status = status
        self.headers = headers or {}
        self._body = body
        self.read_sizes: list[int] = []

    def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        if size is None or size < 0:
            return self._body
        return self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def _patch_urlopen(monkeypatch, *, response=None, raises=None):
    """把 `urllib.request.urlopen` 换成假的，返回它记下的 `(request, timeout)`。"""
    seen: dict = {}

    def urlopen(request, timeout=None, **kwargs):
        seen["request"] = request
        seen["timeout"] = timeout
        if raises is not None:
            raise raises
        return response

    monkeypatch.setattr(corpus.urllib.request, "urlopen", urlopen)
    return seen


def _request_headers(request) -> dict[str, str]:
    return {name.lower(): value for name, value in request.headers.items()}


class NotATty:
    """**确定的非 TTY stdin**（不依赖 pytest 对 stdin 的替换：`pytest -s` 在真终端下会把
    stdin 换成真的终端，那时命令会去 `input()` 而挂住——判据不能靠"恰好没在 -s 下跑"）。"""

    def isatty(self) -> bool:
        return False

    def readline(self):                             # 非 TTY 根本不该读
        raise AssertionError("非 TTY 不该去读输入")


class TtyThatHitsEof:
    """`isatty()` 为真、但读一行就 EOF（屏幕上的 Ctrl-D / Ctrl-Z 就是这个形状）。"""

    def isatty(self) -> bool:
        return True

    def readline(self):
        raise EOFError("ctrl-d")

    def fileno(self):
        raise io.UnsupportedOperation("no fileno")   # 让 `input()` 走 readline 那一支



# ---------------------------------------------------------------- P1：权限


def test_p1_a_user_cannot_touch_the_corpus_and_nothing_is_written(env, monkeypatch):
    """**P1**：user 跑三条 `mm-corpus-*` ⇒ **3**、消息含"权限"、**不含**未登录的两句话；
    且**拒绝发生在开语料库之前**：语料字节、`head`、`commit.json` 的 mtime 都不变。

    红的样子：① 忘了登录 ⇒ 得到"未登录"（靠文案区分）；② 先开库（或先抓取）再判角色
    ⇒ `LOCK` 重新出现 / 传输层被调用 ⇒ 快照或 `seen` 红。
    """
    env.login(env.bob)
    transport = Transport(_answer_body())
    monkeypatch.setattr(corpus, "_http_get", transport)
    head_before = _head_from_commit(env.store)
    mtime_before = os.stat(env.store / "commit.json").st_mtime_ns
    _drop_lock(env.store)
    before = _snapshot(env.store)

    for argv in (("answer", str(MISSING)),):
        code, out, err = env.add(*argv)
        assert code == 3, (argv, code, out, err)
        assert "权限" in err, (argv, err)
        assert "session expired" not in err and "mm-login" not in err, (
            "这是权限，不是未登录（P1 的文案区分）", err)
        code, out, err = env.update(*argv)
        assert code == 3, (argv, code, out, err)
        assert "权限" in err, (argv, err)
    code, out, err = env.delete("answer", str(A1), "--yes")
    assert code == 3, (out, err)
    assert "权限" in err, err
    assert "session expired" not in err and "mm-login" not in err, err

    assert transport.urls == [], "被拒的调用不该走到抓取（连 URL 都不该拼）"
    assert _snapshot(env.store) == before, "被拒的语料命令不许写一个字节"
    assert os.stat(env.store / "commit.json").st_mtime_ns == mtime_before
    assert _head_from_commit(env.store) == head_before
    conn = env.conn()
    try:
        assert _commands_used(conn) == 0 and _bytes_used(conn) == 0
    finally:
        conn.close()


# ---------------------------------------------------------------- add：抓取 + 行与向量


def test_admin_add_lands_the_row_and_the_vector_at_one_commit(env, monkeypatch):
    """admin `mm-corpus-add` ⇒ 抓取一次、**一次提交**里落行 + 向量，`AS OF` 两端可查。

    红的样子：只建 parser 没接线（0 但什么都不写）⇒ head 不变 ⇒ 红；只写行（`put_row`）
    ⇒ `get_vector` 为 None ⇒ 红；`seq` 记成提交前 ⇒ `AS OF (seq-1)` 查得到 ⇒ 红。
    """
    env.login(env.alice)
    body = _answer_body(body_text="真抓取回来的正文")
    transport = Transport(body)
    monkeypatch.setattr(corpus, "_http_get", transport)

    code, out, err = env.add("answer", str(MISSING))
    assert code == 0, (out, err)
    assert f"seq={COMMITS + 1}" in out, out
    assert transport.urls == [f"https://www.zhihu.com/api/v4/answers/{MISSING}"], transport.urls

    key = EntityKey("answer", MISSING)
    store = MultiModelStore(str(env.store), embedding=HashingEmbedding(dim=DIM))
    try:
        assert store.head == COMMITS + 1, "一次提交（行 + 向量）"
        assert store.read_at(COMMITS).get_row(key) is None, "AS OF (seq-1)：它还不在"
        row = store.read_at(COMMITS + 1).get_row(key)
        assert row is not None, "AS OF seq：它出现了"
        assert row["body_text"] == "真抓取回来的正文", row
        vector = store.get_vector(key)
        assert vector is not None and len(vector) == DIM, vector
    finally:
        store.close()

    conn = env.conn()
    try:
        assert _commands_used(conn) == 0, "语料命令不扣命令次数（那本账记的是转申请）"
        assert _bytes_used(conn) == len(body), "抓取完成后把 raw 字节记到执行者名下"
    finally:
        conn.close()


def test_admin_update_appends_a_new_version_and_leaves_member_alone(env, monkeypatch):
    """`mm-corpus-update`：**新版本**（`seq` 前进）、`member` 一行不动、查询自动取新版。

    红的样子：update 写成"覆盖旧行"⇒ `AS OF` 旧版本查不到新内容那一格红；顺手改
    `member` ⇒ 成员行断言红；不提交新版本 ⇒ head 不变 ⇒ 红。
    """
    env.login(env.alice)
    transport = Transport(_answer_body(body_text="第一版正文"))
    monkeypatch.setattr(corpus, "_http_get", transport)
    assert env.add("answer", str(MISSING))[0] == 0

    ws_id = env.create("再观测")
    assert env.member("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        members_before = _member_rows(conn, ws_id)
    finally:
        conn.close()
    assert members_before == [("answer", str(MISSING), "add", COMMITS + 1)], members_before

    transport.body = _answer_body(body_text="第二版正文")
    code, out, err = env.update("answer", str(MISSING))
    assert code == 0, (out, err)
    assert f"seq={COMMITS + 2}" in out, out
    assert "member 一行未动" in out, out

    key = EntityKey("answer", MISSING)
    store = MultiModelStore(str(env.store))
    try:
        assert store.head == COMMITS + 2
        old = store.read_at(COMMITS + 1).get_row(key)
        new = store.read_at(COMMITS + 2).get_row(key)
        assert old is not None and old["body_text"] == "第一版正文", old
        assert new is not None and new["body_text"] == "第二版正文", new
        assert store.get_row(key)["body_text"] == "第二版正文", "查询自动取新版"
    finally:
        store.close()
    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == members_before, "「改」没有流程：member 一行不动"
        assert _bytes_used(conn) == len(transport.body) * 2, "两次抓取各记一次字节"
        assert _commands_used(conn) == 0
    finally:
        conn.close()


def test_adding_a_user_writes_only_the_row_projection(env, monkeypatch):
    """`user` **不可向量化**（`identity.VECTORIZABLE` 里没有它）⇒ 只有行投影。

    红的样子：不分 kind 一律 `store.put(…, vector=…)` ⇒ 这条**不是**靠 `get_vector` 判的
    （它对任何 `user` 都抛 `ValueError("不可向量化")`，与"有没有写过向量"无关——那会是一条
    **恒真**判据，也会同样拦住"实现是对的"与"实现给 user 写了向量"两种世界）；真判据是
    **`vector_live_rows()` 里没有它**：那张表是"库里有活向量行的身份"，写没写过它都答得出。
    URL 用错端点族（`answers/` 打一个用户）⇒ 第一条红。
    """
    env.login(env.alice)
    new_user = f"{0x33:032x}"
    body = user_profile_payload(user_id=new_user, url_token="u3", name="u3",
                                headline="", follower_count=0)
    transport = Transport(body)
    monkeypatch.setattr(corpus, "_http_get", transport)

    code, out, err = env.add("user", new_user)
    assert code == 0, (out, err)
    assert transport.urls == [f"https://www.zhihu.com/api/v4/members/{new_user}"], (
        "user 走 `members/{prefix}` 那个端点族", transport.urls)

    store = MultiModelStore(str(env.store))
    try:
        assert store.head == COMMITS + 1
        row = store.get_row(EntityKey("user", new_user))
        assert row is not None and row["url_token"] == "u3", row
        assert EntityKey("user", new_user) not in store.vector_live_rows(), (
            "user 不欠向量投影：**有活向量行**才是「给 user 写了向量」的证据"
            "（`get_vector` 对不可向量化的 kind 恒抛，拿它当判据是恒真的）")
        # 同一个库里的可向量化实体**有**活向量行——这条正向读数说明上面那句不是空集合上恒真
        assert EntityKey("answer", A1) in store.vector_live_rows()
    finally:
        store.close()


def test_a_fetch_failure_writes_no_corpus_bytes(env, monkeypatch):
    """抓取失败 ⇒ **1**、一句中文原因、**语料零字节变动**（解析在写之前跑完）。

    **也断配额**：`used_bytes` / `used_cmds` 恒 0。"先记账再抓取"这种错法只会让 quota 变，
    语料快照与 head 一个字都不会变——不在这条里断配额，那种错法没有任何用例会红。

    磁盘上**唯一**允许的变化是 `LOCK`（命令确实开了库，它要读 head 与"有没有这个实体"），
    而且它必须**是空的**。这两句**各有一条真断言**（不是靠 `skip_lock` 顺带说）：

    * `before` 之前先把 `LOCK` 删掉（夹具开过库、可能留下一个）⇒ 命令**必须把它建回来**
      （`lock.is_file()`：命令真的开了库；"不建 LOCK"会红）；
    * `lock.stat().st_size == 0` ⇒ 它里面**一个字节都没有**（"写了个非空 LOCK"会红）。

    ⚠️ 这两句原来是一条**恒真**断言（`set(after) - set(before) <= {"LOCK"}` 而两侧都快照
    都把 `LOCK` 过滤掉了 ⇒ 差集永远不可能含 `LOCK`；上一行 `after == before` 严格更强）。
    现在改成"从两侧都看得见 LOCK 的那份读数上断它"。
    """
    env.login(env.alice)
    head_before = _head_from_commit(env.store)
    _drop_lock(env.store)                       # 让"命令有没有建 LOCK"成为可观察的
    before = _snapshot(env.store, skip_lock=True)

    def boom(url):
        raise RuntimeError("网络炸了")

    monkeypatch.setattr(corpus, "_http_get", boom)
    code, out, err = env.add("answer", str(MISSING))
    assert code == 1, (code, out, err)
    assert "网络炸了" in err, err
    assert "Traceback" not in err and "Traceback" not in out, (out, err)
    after = _snapshot(env.store, skip_lock=True)
    assert after == before, "抓取失败不许写语料"
    lock = env.store / "LOCK"
    assert lock.is_file(), (
        "命令必须开库（要读 head 与'有没有这个实体'）⇒ 抓取失败时 LOCK 应当被建出来；"
        "没有它说明命令根本没开库")
    assert lock.stat().st_size == 0, (
        f"LOCK 必须是空文件（那是锁，不是数据）：实际 {lock.stat().st_size} 字节")
    assert _head_from_commit(env.store) == head_before
    conn = env.conn()
    try:
        assert _bytes_used(conn) == 0, "抓取失败 ⇒ 字节账一个字都不该记（先记账再抓取会红）"
        assert _commands_used(conn) == 0, "语料命令不扣命令次数"
    finally:
        conn.close()
    store = MultiModelStore(str(env.store))
    try:
        assert store.get_row(EntityKey("answer", MISSING)) is None
    finally:
        store.close()


# ---------------------------------------------------------------- delete：K1–K6 与幂等


def test_delete_of_a_user_runs_the_existing_cascade_k1_to_k6(env):
    """`mm-corpus-delete user` 走**既有级联**：K1–K6 逐条可查，且**一个提交点**。

    红的样子（正是"自己写一套删除逻辑"的样子）：只 `delete_many([user])` ⇒ 他的回答 /
    文章 / 想法 / 评论**全留着**（K1/K2 红）、挂在回答下的别人的评论留着（K3 红）、
    follow 边留着（K4 红）。
    """
    env.login(env.alice)
    code, out, err = env.delete("user", U1, "--yes")
    assert code == 0, (out, err)

    store = MultiModelStore(str(env.store))
    try:
        assert store.head == COMMITS + 1, "K5：整个删除只让 head 前进 1"
        # K1：他的回答 / 文章 / 想法
        assert store.get_row(EntityKey("answer", A1)) is None, "K1"
        assert store.get_row(EntityKey("article", AR1)) is None, "K1"
        assert store.get_row(EntityKey("pin", P1)) is None, "K1"
        # K2：他自己写的评论（C2 挂在 U2 的回答下）
        assert store.get_row(EntityKey("comment", C2)) is None, "K2"
        # K3：**别人**写在他回答下的评论（C1 是 U2 写的、挂在 A1 下）
        assert store.get_row(EntityKey("comment", C1)) is None, "K3"
        # 别人的东西一条都不动
        assert store.get_row(EntityKey("answer", A2)) is not None
        assert store.get_row(EntityKey("user", U2)) is not None
        # K4：follow 出边与入边（夹具里恰好两条：U1→U2 与 U2→U1）
        assert store.edge_count("follow") == 0, "K4：出边与入边都带走"
        # K6：删完没有行引用"这次删掉的这些键"
        deleted = [EntityKey("user", U1), EntityKey("answer", A1),
                   EntityKey("article", AR1), EntityKey("pin", P1),
                   EntityKey("comment", C1), EntityKey("comment", C2)]
        assert cascade.references_to(store, deleted) == [], "K6：dangling_refs == []"
    finally:
        store.close()

    # 幂等：重复删 = 不写第二遍墓碑（head 不变）
    code, out, err = env.delete("user", U1, "--yes")
    assert code == 0, (out, err)
    assert _store_head(env.store) == COMMITS + 1, "重复删除不写提交点"


def test_delete_of_an_answer_keeps_the_comments_and_says_how_many(env):
    """spec-2 §4.2：`answer` **不带走评论**（没有外键，73.4% 悬空是平台常态），
    但必须把"留下了 N 条评论"说出来——**不许给非 user 的 kind 发明级联**。

    红的样子：顺手把 C1 也删了（发明级联）⇒ 第一条红；不说 N ⇒ 第二条红。
    """
    env.login(env.alice)
    code, out, err = env.delete("answer", str(A1), "--yes")
    assert code == 0, (out, err)
    assert "留下了 1 条评论" in out, out

    store = MultiModelStore(str(env.store))
    try:
        assert store.get_row(EntityKey("answer", A1)) is None
        assert store.get_row(EntityKey("comment", C1)) is not None, (
            "answer 不带走评论（spec-2 §4.2）；带走它就是发明了未授权的级联")
        assert store.head == COMMITS + 1
    finally:
        store.close()


def test_the_paginated_endpoint_families_refuse_a_page_as_a_row_projection(env, monkeypatch):
    """**R1（交接标记）**：`question` / `comment` 的抓取**必然失败**，而且失败要说清原因。

    `question` 走 `question_answers`（`questions/{id}/answers?...`）、`comment` 走
    `answer_comments`（`comment_v5/answers/{id}/root_comment?...`）——**两个端点族的响应
    是一页实体**（`{data: [...], paging: {...}}`），而 `parse_raw` 的契约是"一个 JSON
    对象、键是列名"。平台**单实体**响应的字段映射**有 owner**（D-76），但它只对一条实体的
    响应成立，所以这一族今天仍然**不能**用 `mm-corpus-add` / `-update` 入库。

    这条用例钉的是**限制本身**（不是"跳过"）：两条命令 × 两个 kind ⇒ 非 0、消息点名
    「分页对象 / 不是行投影 / D-76」，且**语料零字节**（head 不变、没有那条实体）。

    **它为什么在"限制被兑现"时会红**：传输层 fake 按 URL 决定返回什么——分页族回一页、
    单实体族回一条行投影。谁把 `FETCH_PATHS` 里 `question_answers` / `answer_comments`
    改成返回行投影（例如指向单实体端点），命令就会**成功**，`code != 0` 与"零字节"两条
    当场红 ⇒ 语义变了必须回来改用例，不许静默变成"能用"。
    """
    env.login(env.alice)
    page = _fake_raw(data=[{"id": 1, "content": "<p>一页里的一条</p>"}],
                     paging={"is_end": True, "totals": 1})
    row = _fake_raw(title="单实体行投影", created_at=1, updated_at=1)
    seen: list[str] = []

    def transport(url: str) -> bytes:
        seen.append(url)
        if "/answers?" in url or "/root_comment?" in url:
            return page                     # 分页端点的真实形状：一页实体
        return row                          # 单实体端点：一条实体的行投影

    monkeypatch.setattr(corpus, "_http_get", transport)
    head_before = _head_from_commit(env.store)
    before = _snapshot(env.store, skip_lock=True)

    cases = (("question", 4242), ("comment", 5151))
    for call in (env.add, env.update):
        for kind, src_id in cases:
            code, out, err = call(kind, str(src_id))
            assert code != 0, (call.__name__, kind, code, out, err)
            assert "分页对象" in err and "行投影" in err, (call.__name__, kind, err)
            assert "D-76" in err, (call.__name__, kind, err)

    assert len(seen) == 4, f"四条调用各抓一次（add/update × question/comment）：{seen}"
    assert all(url.startswith("https://www.zhihu.com/api/v4/") for url in seen), seen
    assert any("/questions/4242" in url for url in seen), seen
    assert any("/comment_v5/answers/5151" in url for url in seen), seen

    # **语料零字节**：失败发生在写之前（parse_raw 先于 put），head 与**已有文件**都不变。
    # 新增的只能是**空文件**：`store.get_row(key)` 会为这个库还没有行段的 kind 懒建一个
    # 0 字节的 `<kind>.rows`（实测：`get_row(EntityKey("question", …))` 就建出
    # `question.rows`）——那是开段，不是写语料；有内容的文件一个字节都不许变。
    assert _head_from_commit(env.store) == head_before
    after = _snapshot(env.store, skip_lock=True)
    assert {name: after[name] for name in before if name in after} == before, (
        "已有文件被改了")
    new_files = {name: content for name, content in after.items() if name not in before}
    assert all(content == b"" for content in new_files.values()), (
        f"失败时新增的文件必须都是空的（段懒创建），实际：{new_files}")
    store = MultiModelStore(str(env.store))
    try:
        assert store.get_row(EntityKey("question", 4242)) is None
        assert store.get_row(EntityKey("comment", 5151)) is None
    finally:
        store.close()
    conn = env.conn()
    try:
        assert _bytes_used(conn) == 0, "抓回来的字节没有被记进账（什么都没入库）"
        assert _commands_used(conn) == 0
    finally:
        conn.close()


def test_the_relation_families_are_registered_with_the_crawlers_url_shape():
    """**关注 / 粉丝列表两族**：URL 逐字照 `scripts/crawl_zhihu.py`（含 `include` 与两页 offset）。

    这两族是分页的（一页 20 个用户对象），消费者是 `mm-crawl --expand-follow` 与装载器
    （`loader._follow_edges`）。判据三件事：

    1. 两族都在 `FETCH_PATHS` 里，且第 1 页 `offset=0`、第 2 页 `offset=20`（页号 1 基）；
    2. `include` 那一串与爬虫里的 `RELATION_INCLUDE` **逐字相同**——两处各存一份是历史
       （`src/` 不许 import `scripts/`），漂了就是"列表项少了四列而没人知道"；
    3. 命名与路径里用的是 `{prefix}`（**`url_token`**）：`members/{hex}/followees` 实测
       404（爬虫里记着同一个坑），所以这一族只能用 token 请求。
    """
    import importlib.util
    from pathlib import Path

    assert {"followees", "followers"} <= set(corpus.FETCH_PATHS), sorted(corpus.FETCH_PATHS)
    include = corpus.RELATION_INCLUDE
    for family in ("followees", "followers"):
        first = corpus.build_fetch_url(f"cao-mu-hui-13__{family}_p1")
        second = corpus.build_fetch_url(f"cao-mu-hui-13__{family}_p2")
        assert first == (f"https://www.zhihu.com/api/v4/members/cao-mu-hui-13/{family}"
                         f"?limit=20&offset=0&include={include}"), first
        assert second == (f"https://www.zhihu.com/api/v4/members/cao-mu-hui-13/{family}"
                          f"?limit=20&offset=20&include={include}"), second

    script = Path(__file__).resolve().parent.parent / "scripts" / "crawl_zhihu.py"
    spec = importlib.util.spec_from_file_location("_crawl_zhihu_for_reference", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.RELATION_INCLUDE == include, (
        "两处 `RELATION_INCLUDE` 漂了：爬虫那份与 `src/sentidb/corpus.py` 那份必须逐字相同")


def test_a_relation_page_is_still_not_a_row_projection():
    """**抓得到 ≠ 能当行投影**：`followees` 一页仍是分页对象，单实体入库照样拒。

    `mm-crawl` 的扩散与评论走的是"落盘给装载器"那条路，不是这条路；这条判据钉的是
    两条路**没有被混起来**（谁把 `parse_raw` 放开，`mm-corpus-add user` 就会写进一条
    id 与字段都拆错的实体）。
    """
    page = json.dumps({"data": [{"id": "u1", "url_token": "tok"}],
                       "paging": {"is_end": False, "totals": 1}}).encode("utf-8")
    with pytest.raises(ValueError) as caught:
        corpus.parse_raw("user", "tok", page)
    message = str(caught.value)
    assert "分页对象" in message and "行投影" in message, message


def test_delete_without_yes_is_a_usage_error_and_writes_nothing(env, monkeypatch):
    """spec-4 §1.2 的**二次确认**：缺 `--yes` 且 stdin 不是终端 ⇒ **3**、一个字节都不写。

    **stdin 是显式注入的**（`NotATty`），不依赖 pytest 对 stdin 的替换：那条替换在
    `pytest -s`（真终端）下不存在，届时命令会去 `input()` 把整套用例**挂住**——判据不能
    靠"恰好没在 -s 下跑"。（"是 TTY 但读不到一行"的三种形态见下面 R3 那三条。）

    红的样子：照删（0 且写墓碑）⇒ 快照与 head 红；挂住等 stdin ⇒ 在 CI 里卡死。
    """
    env.login(env.alice)
    head_before = _head_from_commit(env.store)
    _drop_lock(env.store)
    before = _snapshot(env.store)
    monkeypatch.setattr(sys, "stdin", NotATty())

    code, out, err = env.delete("user", U1)
    assert code == 3, (code, out, err)
    assert "--yes" in err, err
    assert _snapshot(env.store) == before, "没有确认就不许动语料"
    assert _head_from_commit(env.store) == head_before


def test_a_corpus_row_that_no_workspace_references_can_be_deleted(env, monkeypatch):
    """**D-58 R12 的那种行**：`--reject` 之后语料里留下的一行，不被任何工作区引用——

    `mm-corpus-delete` 不读 `member`，所以它照样能删；反过来，删一条**被**工作区引用的
    实体时 `member` 行**保留**（spec §3.3 的写入守卫不是全称不变量）。
    """
    env.login(env.alice)
    transport = Transport(_answer_body(body_text="没人引用的那一行"))
    monkeypatch.setattr(corpus, "_http_get", transport)
    assert env.add("answer", str(MISSING))[0] == 0

    conn = env.conn()
    try:
        assert _member_rows(conn) == [], "这一行不被任何工作区引用"
    finally:
        conn.close()
    code, out, err = env.delete("answer", str(MISSING), "--yes")
    assert code == 0, (out, err)
    assert _store_head(env.store) == COMMITS + 2

    # 反过来：被工作区引用的实体照样能删，`member` 行保留
    ws_id = env.create("引用了它")
    assert env.member("answer", str(A2), "--workspace", ws_id)[0] == 0
    code, out, err = env.delete("answer", str(A2), "--yes")
    assert code == 0, (out, err)
    assert "只多了这一条 audit 行" in out, out
    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", str(A2), "add", COMMITS + 2)], (
            "P7 的后半格：实体被删后成员行保留、按墓碑不可见")
        assert _row(conn, "SELECT COUNT(*) FROM audit WHERE cmd = 'mm-corpus-delete'")[0] == 2
    finally:
        conn.close()


def test_the_three_corpus_commands_share_one_fetch_seam(env, monkeypatch):
    """三条命令里**抓取只经 `corpus._fetch_raw` 这一处**：注入的是传输层。

    `add` / `update` 各拼一次 URL（同一个 `task_key` ⇒ 同一个 URL）；`delete` **不抓取**
    （spec §6.1 的语义是"删语料"，不是"再观测一次"）。

    红的样子：某条命令自己 `urllib` / 自己拼地址 ⇒ 传输层的 `urls` 少一条 ⇒ 红；
    `delete` 也去抓 ⇒ 第三条红。
    """
    env.login(env.alice)
    transport = Transport(_answer_body())
    monkeypatch.setattr(corpus, "_http_get", transport)
    assert env.add("answer", str(MISSING))[0] == 0
    assert env.update("answer", str(MISSING))[0] == 0
    seen = list(transport.urls)
    assert seen == [f"https://www.zhihu.com/api/v4/answers/{MISSING}"] * 2, seen
    assert env.delete("answer", str(MISSING), "--yes")[0] == 0
    assert transport.urls == seen, "delete 不抓取：传输层一次都不该被调用"


def test_follow_is_refused_by_the_corpus_commands(env):
    """`follow` 是边（复合键）⇒ 三条语料命令都 **3**，且不抓取、不写盘。"""
    env.login(env.alice)
    _drop_lock(env.store)
    before = _snapshot(env.store)
    for call in (env.add, env.update):
        code, out, err = call("follow", U2)
        assert code == 3, (call.__name__, code, out, err)
        assert "边" in err, (call.__name__, err)
    code, out, err = env.delete("follow", U2, "--yes")
    assert code == 3, (code, out, err)
    assert "边" in err, err
    assert _snapshot(env.store) == before


# ---------------------------------------------------------------- R4：task_key 的解析口径


def test_task_key_parsing_refuses_pages_the_builder_cannot_produce():
    """**R4**：生成侧（`make_task_key`）拒 `page < 1`、不拼前导零 ⇒ 解析侧必须同一口径。

    红的样子（实测过的原状）：`split_task_key("a__answers_p0")` 收下 0，`build_fetch_url`
    给分页端点拼出 **`offset=-20`**——一个"唯一形状权威"生成侧拒、解析侧收的形状，
    迟早有人按错的那一侧写判据。`_p007` 同理（`_p7` 与 `_p007` 被当成两个任务）。
    """
    for bad in ("answer__answers_p0", "question__question_answers_p0",
                "answer__answers_p007", "answer__answers_p-1", "answer__answers_p"):
        with pytest.raises(ValueError):
            corpus.split_task_key(bad)
        with pytest.raises(ValueError):
            corpus.build_fetch_url(bad)

    # 合法页号照常：第 1 页 offset=0、第 2 页 offset=PAGE_SIZE（**永远不为负**）
    first = corpus.build_fetch_url("q1__question_answers_p1")
    second = corpus.build_fetch_url("q1__question_answers_p2")
    assert "offset=0" in first, first
    assert f"offset={corpus.PAGE_SIZE}" in second, second
    for page in range(1, 5):
        url = corpus.build_fetch_url(f"q1__question_answers_p{page}")
        offset = int(url.rsplit("offset=", 1)[1])
        assert offset >= 0, (page, url)


# ---------------------------------------------------------------- R5：分页闸的判据口径


def test_parse_raw_refuses_a_page_only_when_paging_is_present_and_names_the_kind():
    """**R5**：闸的判据是「`data` 是**数组** **且** 有 `paging`」，消息按**实际 kind** 说族。

    三个口径一条用例钉住：

    ① 只有 `data` 数组、没有 `paging` ⇒ **按行投影处理**（自定义 schema 里真有一列叫
       `data` 且是数组的实体不能被误杀）。⚠️ 这一档只对**没有平台映射的 kind** 成立：
       注册的五个 kind 一律走映射（`answer` 的 `{"data": [...]}` 会被"没登记的平台字段"
       拒掉——那是另一条判据，见 tests/test_row_projection.py）；
    ② `data` 是标量 ⇒ 也按行投影处理（与①同一口径，不许一边拒一边放）；
    ③ 真正的一页（带 `paging`）⇒ 拒绝，且消息里点名的是**这个 kind 实际走的端点族**
       （`answer` 说 `answers`，不许出现 `question_answers`）。

    红的样子：闸只判 `data` 是数组（原状）⇒ ①② 红；消息用固定的两个族名 ⇒ ③ 的
    "`answer` 不许出现 `question_answers`"红。
    """
    # ① / ②：没有 paging 的 data 数组、以及标量 data —— 都是行投影（**没有映射的 kind**）
    assert corpus.parse_raw("story", "1", b'{"data":[1,2]}') == {"data": [1, 2]}
    assert corpus.parse_raw("story", "1", b'{"src_id":"1","data":[1,2]}') == {"data": [1, 2]}
    assert corpus.parse_raw("story", "1", b'{"data":5}') == {"data": 5}

    # ③：真正的一页 ⇒ 拒绝，消息点名实际 kind 的端点族
    expected_family = {"answer": "answers", "question": "question_answers",
                       "comment": "answer_comments", "user": "members"}
    page = b'{"data":[{"id":1}],"paging":{"is_end":true,"totals":1}}'
    for kind, family in expected_family.items():
        with pytest.raises(ValueError) as caught:
            corpus.parse_raw(kind, "1", page)
        message = str(caught.value)
        assert f"`{family}`" in message, (kind, message)
        assert "分页对象" in message and "行投影" in message and "D-76" in message, message
        others = {name for name in expected_family.values() if name != family}
        for other in others:
            assert f"`{other}`" not in message, (
                f"{kind} 的消息里不该出现别的族名 `{other}`：{message}")


# ---------------------------------------------------------------- R10 / R6：传输层本体的判据
#
# 这些用例注入的是**假 `urlopen`**（不是 `_http_get`）：换 `_http_get` 会把 `_urllib_get`
# 整层绕过，而状态码判定、三个请求头、超时、压缩与大小都在那一层——不在这里断，那一层
# 就是**零判据**的"生产代码"。


def test_urllib_get_refuses_non_200_and_never_reads_the_body(monkeypatch):
    """**R10**：状态码先判、body 一次都不读；`HTTPError` / `URLError` 各是一句中文。

    红的样子：把状态码判定删掉 ⇒ 200 以外的响应被当数据读（`read_sizes` 非空、返回 body）；
    把 `HTTPError` 收成泛泛一句 ⇒ 断言文案对不上。
    """
    url = "https://www.zhihu.com/api/v4/answers/1"

    for status in (403, 503):
        response = FakeResponse(status=status, body=b'{"code":10003}')
        _patch_urlopen(monkeypatch, response=response)
        with pytest.raises(RuntimeError) as caught:
            corpus._urllib_get(url)
        assert f"HTTP {status}" in str(caught.value), (status, caught.value)
        assert url in str(caught.value)
        assert response.read_sizes == [], f"非 {status} 不许读 body：{response.read_sizes}"

    _patch_urlopen(monkeypatch, raises=urllib.error.HTTPError(
        url, 403, "Forbidden", {}, None))
    with pytest.raises(RuntimeError) as caught:
        corpus._urllib_get(url)
    assert "HTTP 403" in str(caught.value), caught.value

    _patch_urlopen(monkeypatch, raises=urllib.error.URLError("getaddrinfo failed"))
    with pytest.raises(RuntimeError) as caught:
        corpus._urllib_get(url)
    assert "抓取失败" in str(caught.value) and "getaddrinfo" in str(caught.value), caught.value

    # 正路：200 ⇒ 返回 body，且读的时候带了上限（`MAX_RESPONSE_BYTES + 1`）
    response = FakeResponse(status=200, body=b'{"title":"ok"}')
    _patch_urlopen(monkeypatch, response=response)
    assert corpus._urllib_get(url) == b'{"title":"ok"}'
    assert response.read_sizes == [corpus.MAX_RESPONSE_BYTES + 1], response.read_sizes


def test_urllib_get_sends_identity_ua_referer_cookie_and_the_timeout(env, monkeypatch, tmp_path):
    """**R10**：三个头真的发出去了、压缩被拒绝（`identity`）、超时真的传给了 `urlopen`。

    红的样子：`_fetch_headers` 少一个头 / 拼错 UA / cookie 漏了或没配也照带 /
    `timeout` 忘了传 ⇒ 对应断言红。
    """
    url = "https://www.zhihu.com/api/v4/answers/1"
    monkeypatch.setenv(corpus.FETCH_COOKIE_ENV, " z_c0=abc; d_c0=def ")
    seen = _patch_urlopen(monkeypatch, response=FakeResponse(body=b"{}"))
    corpus._urllib_get(url)

    headers = _request_headers(seen["request"])
    assert headers["user-agent"] == corpus.FETCH_USER_AGENT
    assert headers["referer"] == "https://www.zhihu.com/"
    assert headers["accept-encoding"] == "identity", headers
    assert headers["cookie"] == "z_c0=abc; d_c0=def", headers
    assert seen["timeout"] == corpus.FETCH_TIMEOUT_SECONDS, seen["timeout"]

    monkeypatch.delenv(corpus.FETCH_COOKIE_ENV)
    # 凭据还有**另外两个来源**（`ZHIHU_COOKIE` 与 `data/.zhihu_cookie`，见
    # `corpus.read_cookie`）。只清环境变量不够：仓库根上真有一份凭据文件，
    # 而约定位置是相对 cwd 算的 ⇒ 换到一个空目录，"三个来源都没有"才成立。
    monkeypatch.chdir(tmp_path)
    seen = _patch_urlopen(monkeypatch, response=FakeResponse(body=b"{}"))
    corpus._urllib_get(url)
    assert "cookie" not in _request_headers(seen["request"]), (
        "没配 cookie 就不许带 Cookie 头（带一个空值等于替服务端猜）")


def test_urllib_get_refuses_an_oversized_response(monkeypatch):
    """**R6a**：响应有上限（`MAX_RESPONSE_BYTES`），超限说"响应过大"、不冒充格式错误。

    红的样子：`response.read()` 全读（原状）⇒ 一条 8 MiB+ 的响应进内存，且下游报的是
    "不是 UTF-8 JSON"——错误的下一步指向错的地方。
    """
    url = "https://www.zhihu.com/api/v4/answers/1"
    huge = b"x" * (corpus.MAX_RESPONSE_BYTES + 1)
    _patch_urlopen(monkeypatch, response=FakeResponse(body=huge))
    with pytest.raises(RuntimeError) as caught:
        corpus._urllib_get(url)
    assert "响应过大" in str(caught.value), caught.value
    assert "不是 UTF-8 JSON" not in str(caught.value)


def test_urllib_get_refuses_a_compressed_response(monkeypatch):
    """**R6b**：要了 `identity` 却拿到压缩响应 ⇒ 说清是压缩，不许说"不是 UTF-8 JSON"。"""
    url = "https://www.zhihu.com/api/v4/answers/1"
    _patch_urlopen(monkeypatch, response=FakeResponse(
        headers={"Content-Encoding": "gzip"}, body=b"\x1f\x8b\x08\x00junk"))
    with pytest.raises(RuntimeError) as caught:
        corpus._urllib_get(url)
    message = str(caught.value)
    assert "压缩" in message and "gzip" in message, message
    assert "抓取结果不是 UTF-8 JSON" not in message, (
        "压缩是传输层的原因，不是解析器的格式错误（`parse_raw` 那句才是格式错误）")


def test_a_non_200_on_the_real_transport_writes_nothing(env, monkeypatch):
    """**R10 的整条路**：真 `_urllib_get` + 假 `urlopen` 回 403 ⇒ 命令 1、语料零字节、配额 0。

    这条把"状态码判定真的在生产代码里"与"失败不写语料"接在一起：换 `_http_get` 的用例
    走不到状态码那一层，只有这一条会红。
    """
    env.login(env.alice)
    head_before = _head_from_commit(env.store)
    before = _snapshot(env.store, skip_lock=True)
    _patch_urlopen(monkeypatch, response=FakeResponse(status=403, body=b"forbidden"))

    code, out, err = env.add("answer", str(MISSING))
    assert code == 1, (code, out, err)
    assert "HTTP 403" in err, err
    assert "Traceback" not in err and "Traceback" not in out, (out, err)
    assert _snapshot(env.store, skip_lock=True) == before
    assert _head_from_commit(env.store) == head_before
    conn = env.conn()
    try:
        assert _bytes_used(conn) == 0 and _commands_used(conn) == 0
    finally:
        conn.close()


# ---------------------------------------------------------------- R18：端点族 / 状态码的暗格


def test_an_unregistered_endpoint_family_is_refused_before_any_fetch(monkeypatch):
    """**R18①**：`FETCH_PATHS` 认不出的端点族 ⇒ **ValueError**，而且**一次网络都不发**。

    可达性照实说：**API 层可达**——`make_task_key` 对未知 kind 原样当端点（"自定义 schema
    的 kind 不该因为这里没有表项就拼不出 key"），于是 `1__novel_p1` 是一个合法的 `task_key`，
    而 `FETCH_PATHS` 里没有 `novel`。CLI 那一侧到不了（下一条：`_member_entity` 的 kind 门
    先拦），所以这条直接断 `build_fetch_url` / `_fetch_raw` 两支。

    红的样子：把 `if template is None: raise` 删掉 ⇒ 拼出一个 `https://…/novel/1` 去撞 404，
    而 404 的文案里没有"这个端点族不存在" ⇒ 第一条红；`_fetch_raw` 会真的调用传输层 ⇒
    第二条红（变异体 `M12`）。
    """
    with pytest.raises(ValueError) as caught:
        corpus.build_fetch_url("1__novel_p1")
    message = str(caught.value)
    assert "端点族" in message and "novel" in message, message
    assert "answers" in message, f"消息要把认得的那几族列出来：{message}"

    transport = Transport(b"{}")
    monkeypatch.setattr(corpus, "_http_get", transport)
    with pytest.raises(ValueError):
        corpus._fetch_raw("1__novel_p1")
    assert transport.urls == [], "端点族不认识 ⇒ 连 URL 都不该去拼，更不该发请求"


def test_an_unknown_kind_is_refused_before_the_endpoint_gate(env, monkeypatch):
    """**R18① 的另一半（登记）**：CLI 上**到不了**端点族的闸——kind 门先拦。

    `mm-corpus-add novel 1` 在 `_member_entity`（`EntityKey` 归一）就拒了：**1 号退出码**、
    消息列出可用的实体类型、**传输层 0 次**、语料一个字节都不动、连 `LOCK` 都不建
    （kind 门排在 `_open_app_db` / `_open_mm_store` 之前）。这就是"端点族的暗格在 CLI 上
    不可达"的**机制**，不是一句注释。
    """
    env.login(env.alice)
    head_before = _head_from_commit(env.store)
    _drop_lock(env.store)
    before = _snapshot(env.store)
    transport = Transport(_answer_body())
    monkeypatch.setattr(corpus, "_http_get", transport)

    code, out, err = env.add("novel", "1")
    assert code == 1, (code, out, err)
    assert "novel" in err and "可用" in err, err
    assert transport.urls == [], "kind 都不认识，不许走到抓取"
    assert _snapshot(env.store) == before, "连 LOCK 都不该建（kind 门排在开库之前）"
    assert _head_from_commit(env.store) == head_before


def test_urllib_get_handles_a_plain_oserror_and_a_missing_status(monkeypatch):
    """**R18②③**：`OSError`（非 `URLError`）→ 一句中文；**没有 `.status`** 的响应单独说。

    ② `URLError` 是 `OSError` 的子类，但反过来不成立：socket 超时 / 管道断可能以
    `OSError` 冒出来（不是 `URLError`），那一支必须自己兜——不兜就是 Traceback。
    ③ 响应没有 `.status` 时旧写法 `getattr(..., 0)` 会报 "HTTP 0"：那是**假读数**。
    两支各一条断言。
    """
    url = "https://www.zhihu.com/api/v4/answers/1"

    _patch_urlopen(monkeypatch, raises=OSError("socket 超时 / 管道断"))
    with pytest.raises(RuntimeError) as caught:
        corpus._urllib_get(url)
    assert "抓取失败" in str(caught.value) and "socket 超时" in str(caught.value), caught.value

    response = FakeResponse(body=b"{}")
    del response.status                       # 模拟"没有 status 属性"的响应对象
    _patch_urlopen(monkeypatch, response=response)
    with pytest.raises(RuntimeError) as caught:
        corpus._urllib_get(url)
    message = str(caught.value)
    assert "没有状态码" in message, message
    assert "HTTP 0" not in message, f"没有状态码不许冒充 HTTP 0：{message}"
    assert response.read_sizes == [], "没有状态码的响应不该被读"


# ---------------------------------------------------------------- 二次确认的三种"没有终端"


def _corpus_delete_without_yes(env):
    return env.delete("user", U1)


def test_the_confirmation_survives_a_missing_stdin(env, monkeypatch):
    """**R3**：`sys.stdin is None`（fd 0 在启动时就无效）⇒ **3**，不许 AttributeError 穿出。

    红的样子（实测原状）：`sys.stdin.isatty()` 直接 AttributeError ⇒ Traceback、退出 1。
    """
    env.login(env.alice)
    head_before = _head_from_commit(env.store)
    _drop_lock(env.store)
    before = _snapshot(env.store)
    monkeypatch.setattr(sys, "stdin", None)

    code, out, err = _corpus_delete_without_yes(env)
    assert code == 3, (code, out, err)
    assert "Traceback" not in err and "Traceback" not in out, (out, err)
    assert "--yes" in err, err
    assert _snapshot(env.store) == before, "没有确认就不许动语料（连 LOCK 都不建）"
    assert _head_from_commit(env.store) == head_before


def test_the_confirmation_treats_eof_as_cancel(env, monkeypatch):
    """**R3**：假 TTY 但读一行就 EOF（Ctrl-D / Ctrl-Z）⇒ **3**，不是 `EOFError` 穿出。

    红的样子（实测原状）：`input()` 抛 `EOFError` ⇒ 退出 1 + Traceback。
    """
    env.login(env.alice)
    head_before = _head_from_commit(env.store)
    _drop_lock(env.store)
    before = _snapshot(env.store)
    monkeypatch.setattr(sys, "stdin", TtyThatHitsEof())

    code, out, err = _corpus_delete_without_yes(env)
    assert code == 3, (code, out, err)
    assert "EOF" in err and "已取消" in err, err
    assert "Traceback" not in err and "Traceback" not in out, (out, err)
    assert _snapshot(env.store) == before
    assert _head_from_commit(env.store) == head_before


def test_the_confirmation_survives_the_windows_null_device(env, monkeypatch):
    """**R3**：Windows 的 `NUL` **`isatty()` 返回 True**（实测）⇒ 会走到 `input()` ⇒ EOF。

    所以这条既可能落"非 TTY"那一档、也可能落"读到 EOF"那一档（取决于平台），但两种都必须
    是 **3**、无 Traceback、零写入。红的样子：只判 `isatty` ⇒ `EOFError` 穿出 ⇒ 1 + Traceback。
    """
    env.login(env.alice)
    head_before = _head_from_commit(env.store)
    _drop_lock(env.store)
    before = _snapshot(env.store)
    devnull = open(os.devnull, "r")
    try:
        monkeypatch.setattr(sys, "stdin", devnull)
        code, out, err = _corpus_delete_without_yes(env)
    finally:
        devnull.close()
    assert code == 3, (code, out, err)
    assert "Traceback" not in err and "Traceback" not in out, (out, err)
    # **按平台断**（不是"两者之一"的析取）：Windows 的 NUL `isatty()` 为真 ⇒ 走 `input()`
    # 读到 EOF ⇒ 「EOF」那一句；POSIX 的 `/dev/null` `isatty()` 为假 ⇒ 走"非终端"那一句。
    if sys.platform == "win32":
        assert "EOF" in err, f"Windows 的 NUL 会走到 input()，应当报读到 EOF：{err!r}"
    else:
        assert "--yes" in err, f"/dev/null 不是终端，应当报必须给 --yes：{err!r}"
    assert _snapshot(env.store) == before
    assert _head_from_commit(env.store) == head_before


# ---------------------------------------------------------------- R9 / R12：幂等与"不建目录"


def test_deleting_a_user_that_never_entered_the_corpus_says_so(env):
    """**R9**：删一个**从没入库**的 user ⇒ 文案说「语料里没有它的活行」、**不写提交点**。

    红的样子（实测原状）：`cascade.delete_user` 的批里总有"用户自己"，实现据此一律打
    「已删除…head N → N」——看起来删掉了一条，其实盘上什么都没变。
    """
    env.login(env.alice)
    head_before = _head_from_commit(env.store)
    ghost = f"{0x55:032x}"
    code, out, err = env.delete("user", ghost, "--yes")
    assert code == 0, (code, out, err)
    assert "语料里没有" in out and "活行" in out, out
    assert "已删除" not in out, f"什么都没删就不许说「已删除」：{out!r}"
    assert _head_from_commit(env.store) == head_before, "没有写提交点"


def test_a_missing_store_path_is_refused_and_not_created(env, tmp_path):
    """**R12b**：`--store` 指向不存在的目录 ⇒ **1**「store 不存在」，且**不建目录**。

    这条替代"失败路径也不开库"那种读不通的要求：命令**必须**开库（要读 head 与"有没有
    这个实体"），真正该钉的是"指向空目录时不许顺手建一个空库"——`MultiModelStore.__init__`
    会 `mkdir`，`_require_store_dir` 就是那道门。红的样子：去掉 `_require_store_dir` ⇒
    目录被建出来、命令在空库上继续跑 ⇒ 两条红。

    夹具：先**真的**把 session 绑到一个库上（否则先撞的是"不是同一个 store"，测到的就不是
    这道门），再把那个目录删掉——剩下的失败原因只有"路径不存在"。
    """
    gone = _make_store(tmp_path / "gone-store")
    env.login(env.alice)
    appdb.write_session(env.app_db, env.alice, store=gone)
    import shutil

    shutil.rmtree(gone)
    assert not gone.exists()

    code, out, err = env.cli("mm-corpus-add", "answer", str(MISSING),
                             "--store", str(gone), "--app-db", str(env.app_db))
    assert code == 1, (code, out, err)
    assert "store 不存在" in err, err
    assert "用法错误" not in err, err
    assert not gone.exists(), "打错的路径不许被顺手建出来"

    code, out, err = env.cli("mm-corpus-delete", "answer", str(A1), "--yes",
                             "--store", str(gone), "--app-db", str(env.app_db))
    assert code == 1 and "store 不存在" in err, (code, out, err)
    assert not gone.exists()


# ---------------------------------------------------------------- 索引阶段失败：同一句文案


def test_an_index_failure_after_the_corpus_commit_says_the_corpus_was_committed(env, monkeypatch):
    """语料命令撞上"提交之后、索引阶段抛" ⇒ **1**、文案说「语料已提交（head N → M）」。

    审批路径早有这句（`tests/test_request.py` 的 R3 那条），语料命令原来只有 `main()` 那句
    「错误：…」——`head` 前进了这个事实在语料这一侧看不见。两条路共用
    `_corpus_ingest_failure_note`，所以这里断的就是**同一句**：含「已提交」「head」，
    **不含**「零字节」。

    红的样子：语料命令自己拼一句「零字节」⇒ 与事实相反 ⇒ 红；各写一份文案 ⇒ 两份迟早分叉。
    """
    env.login(env.alice)
    transport = Transport(_answer_body(body_text="提交了但索引炸了"))
    monkeypatch.setattr(corpus, "_http_get", transport)

    def index_boom(self, *args, **kwargs):
        raise RuntimeError("索引阶段炸了")

    monkeypatch.setattr(MultiModelStore, "_apply_row_work", index_boom)
    head_before = _head_from_commit(env.store)
    code, out, err = env.add("answer", str(MISSING))
    assert code == 1, (code, out, err)
    assert "索引阶段炸了" in err, err
    assert "已提交" in err and "head" in err, err
    assert "零字节" not in err, f"语料已提交，不许说零字节：{err!r}"
    assert "Traceback" not in err and "Traceback" not in out, (out, err)
    assert _head_from_commit(env.store) == head_before + 1, "语料那一笔确实提交了"
    conn = env.conn()
    try:
        assert _bytes_used(conn) == 0, "失败在第 1 段之后、第 2 段之前 ⇒ 字节账没记（跨库窗口）"
    finally:
        conn.close()


# ---------------------------------------------------------------- 文本口径：与装载器同一条


def test_a_textless_entity_gets_no_vector_row(env, monkeypatch):
    """**文本口径与装载器同一句**（`row.get(col) or ""`）：`body_text` 是假值 ⇒ 不欠向量。

    红的样子：这里写成 `str(value)` ⇒ 数字 `0` 被当成"有文本"、写出一条向量行 ⇒
    `vector_live_rows()` 里出现它 ⇒ 红（装载器那边 `or ""` 会判成"没有文本"——两条口径
    各写各的，谁也发现不了）。
    """
    env.login(env.alice)
    transport = Transport(_answer_body(body_text=0))
    monkeypatch.setattr(corpus, "_http_get", transport)
    assert env.add("answer", str(MISSING))[0] == 0

    key = EntityKey("answer", MISSING)
    store = MultiModelStore(str(env.store))
    try:
        assert store.get_row(key) is not None, "行投影照样要写（没有文本不等于没有实体）"
        assert key not in store.vector_live_rows(), "假值即空：不该为它写向量行"
        # **正向读数**：同一库里那条**有文本**的回答有向量行 ⇒ 上面那句不是空集合上恒真
        assert EntityKey("answer", A1) in store.vector_live_rows()
    finally:
        store.close()


# ---------------------------------------------------------------- P12：改不动 member + 区内读到新版

def test_p12_the_update_moves_no_member_row_and_the_owner_reads_the_new_body(env, monkeypatch):
    """**P12**：`mm-corpus-update` 之后 `member` 一行不动，**且** owner 在区内**读到新内容**。

    载体是 `mm-query --workspace <ws_id>`（`IN workspace` 语法不存在 ⇒ P11b 仍 BLOCKED）。
    只断"`member` 不变"会被"什么都不做"的实现直接过掉，所以**必须有正断言**：
    新正文出现在结果里、旧正文**不出现**（旧版本已被墓碑遮住）。

    红的样子：update 不落新版本（只断 member 的实现会活）⇒ 新正文查不到 ⇒ 红；
    update 把成员行顺手改掉 ⇒ member 行断言红；旧版本没被墓碑遮住 ⇒ 旧正文出现 ⇒ 红。

    ⚠️ **D-54**：`--workspace` 的过滤在打分之后，成员不在全库 top-k 里就看不到 ⇒
    这里用"库小（3 条回答）+ 成员只有 1 个 + `TOP 100`"把名次预算抬到远大于库的行数。

    ⚠️ **D-02（2026-11-14 修订，晚于本用例）**：区按区级 `corpus_seq` 取景——语料更新
    之后区仍停在旧版，直到 `mm-workspace --update` 把锚推到当前 head。所以"读到新正文"
    之前先刷新一次区（`test_workspace_pin.py::test_vector_workspace_reads_the_body_of_the_
    pinned_version` 钉着"不刷新就读旧版"这条）。刷新只动 `workspace.corpus_seq`，`member`
    一行不动——本用例后半段那条断言因此仍然成立。
    """
    env.login(env.alice)
    # 关系侧默认带 `voteup_count > 100`（语句没写 WHERE 时同默认）⇒ 被测回答的赞同数要过
    # 那道闸，否则 m = 0、结果为空，测到的就不是"工作区里的新版"。
    transport = Transport(_answer_body(author_id=U1, body_text="第一版正文",
                                      voteup_count=500))
    monkeypatch.setattr(corpus, "_http_get", transport)
    assert env.add("answer", str(MISSING))[0] == 0

    env.login(env.bob)                                   # 区的 owner 是 user
    ws_id = env.create("P12 的区")
    assert env.member("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        members_before = _member_rows(conn, ws_id)
    finally:
        conn.close()

    env.login(env.alice)
    transport.body = _answer_body(author_id=U1, body_text="第二版正文", voteup_count=500)
    code, out, err = env.update("answer", str(MISSING))
    assert code == 0, (out, err)
    assert "member 一行未动" in out, out

    env.login(env.bob)                                   # owner 回到自己区里读
    # D-02：区钉在旧 `corpus_seq` ⇒ 先刷新取景，才读得到刚提交的新版正文。
    code, out, err = env.workspace("--update", ws_id)
    assert code == 0, (out, err)
    code, out, err = env.cli(
        "mm-query", "--store", str(env.store), "--app-db", str(env.app_db),
        "--workspace", ws_id,
        f'FIND answer FOLLOWING "u2" SIMILAR "第二版正文" TOP 100')
    assert code == 0, (out, err)
    assert str(MISSING) in out, ("正断言：区内要读到这一条", out)
    assert "第二版正文" in out, ("正断言：读到的是新版本正文", out)
    assert "第一版正文" not in out, ("旧版本已被墓碑遮住，不该再出现", out)

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == members_before, "「改」没有流程：member 一行不动"
    finally:
        conn.close()


# ---------------------------------------------------------------- 复审 R2：K6 失败也要审计

def test_r2_a_k6_failure_still_writes_the_audit_row(env, monkeypatch):
    """**R2**：删除已提交、但 K6 自检失败 ⇒ **非 0 退出**，而 `audit` 仍有一行。

    红的样子（修之前）：`if dangling_refs: return EXIT_ERROR` 排在 `_audit` **之前** ⇒
    "删了但没审计"。修法：先算 `affected_rows`、写审计并提交，**再**按 K6 返回失败；
    `note` 里写明"K6 自检失败 / 删除已提交，审计照记"。

    用 fake `cascade.delete_user` 造 dangling（真级联很难在默认夹具上留下悬空引用；
    这条判据钉的是**返回顺序**，不是级联本身——后者有 K1–K6 的既有用例）。
    """
    env.login(env.alice)

    def fake_delete_user(store, key):
        return {"answers": 1, "articles": 0, "pins": 0, "comments": 0,
                "comments_on_answers": 0, "entities": 2, "rows_deleted": 3,
                "dangling_refs": [("answer", "7001", "author_id")]}

    monkeypatch.setattr(cascade, "delete_user", fake_delete_user)
    code, out, err = env.delete("user", U1, "--yes")
    assert code == 1, (out, err)
    assert "K6 自检失败" in err, err
    conn = env.conn()
    try:
        row = conn.execute(
            "SELECT affected_rows, note, target_kind FROM audit "
            "WHERE cmd = 'mm-corpus-delete'").fetchone()
        assert row is not None, "K6 失败路径漏了审计（删除已提交）"
        assert row["affected_rows"] == 3, dict(row)
        assert row["target_kind"] == "user", dict(row)
        assert "K6 自检失败" in row["note"], dict(row)
    finally:
        conn.close()
