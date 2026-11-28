"""配额（线 6 / T-i）：`used_cmds` 会拒绝、`used_bytes` 永不拒绝；阈值只从 `config` 读。

## 这一组判据钉的是什么

* **P10：`subject = principal.id`，额度按人算**——bob 的日额度耗尽之后，carol **照样**
  能申请（两行 `quota.subject` 各是各的）。实现把额度记在一个自报串 / 全局桶 / 别人
  头上时，"换个人就绕过"或"换个人也被拖住"两种错法都会红；
* **唯一拒绝点在流程 B（转申请）**：日 500 / 月 10,000，消息模板
  `配额不足：剩余 0 次`（`appdb.QUOTA_EXHAUSTED_MESSAGE`，逐字断言）；被拒的那一次
  **不扣账**（`used_cmds` 仍是撞线前的数）；
* **判重先于扣配额**：`config` 注入 `{cmd:1}` + 同一 key 申请两次 ⇒ **同一 `request_id`**、
  **不报配额不足**、只扣一次。先判配额（或先扣账）的实现会让第二次被拒 ⇒ 红；
* **阈值只从 `config` 读、改完立刻生效**：`1 → 拒绝`、改成 `2 → 同一动作放行`。把阈值
  写死（500）或只在开库时读一次的实现过不了第二段；
* **`used_bytes` 回填后没有任何拒绝路径**：已用字节超过 1 GiB（且 `config` 的字节阈值被
  调到 1）之后**仍然**能转申请；审批抓取回填的字节超过阈值之后也**仍然**能申请。
  任何"按字节拒绝"的实现（spec §9 说它是永远红不了的条款）都会让这两条红；
* **原子性按流程两段**（D-46 / D-58 ③）：B 段 = 扣配额 + 写申请**同一个事务**；C 段的
  progress 那一笔 = `approved + seq + 字节账`**同一个事务**（join 是另一笔 `done + member`，
  D-58 ③）。注入点抛异常之后：B 段**配额与申请都不落**；C 段**seq / 字节 / 成员行都不落**
  （申请停在抓取之前那一笔 `approved`，那是可续跑中间态）。

## 前置状态（每条用例都假设它们）

夹具做**恰好 7 次提交**把语料库 `head` 钉成 **7**，并断言这个前提；`app.db` 里有
alice(admin) / bob(user) / carol(user)，`config` 的五个缺省值由 `ensure_schema` 播种
（本组用例只在需要时**改**它们，不改"缺省值存在"这个前提）。每条用例自己登录——
"恰好一个有效 session"是身份规则。抓取一律注入 `corpus._fetch_raw` 的 fake（spec §7：
真联网只允许手工验收）。
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta, timezone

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
#: 夹具**恰好**提交这么多次（与 test_member / test_request 同一份前置状态）。
COMMITS = 7
#: 主库里**没有**的实体：流程 B（唯一拒绝点）的被测对象。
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

    def request(self, *argv: str):
        return self._run("mm-request", *argv)

    def workspace(self, *argv: str):
        return self._run("mm-workspace", *argv)

    def conn(self):
        return appdb.connect(self.app_db)

    def config(self, key: str, value: int | str) -> None:
        conn = self.conn()
        try:
            appdb.config_set(conn, key, value)
        finally:
            conn.close()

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


def _requests(conn) -> list[dict]:
    return [dict(row) for row in conn.execute(
        "SELECT id, requested_by, kind, src_id, state, seq FROM request ORDER BY id")]


def _commands_used(conn, subject: int) -> int:
    """这个 principal 的命令次数**总账**（跨日求和：夹具里每个用例都只跑一天）。"""
    row = _row(conn, "SELECT COALESCE(SUM(used_cmds), 0) FROM quota "
                     "WHERE subject = ? AND book = ?",
               (subject, appdb.QUOTA_BOOK_CMD))
    return int(row[0])


def _bytes_used(conn, subject: int | None = None) -> int:
    if subject is None:
        row = _row(conn, "SELECT COALESCE(SUM(used_bytes), 0) FROM quota "
                         "WHERE book = ?", (appdb.QUOTA_BOOK_BYTES,))
    else:
        row = _row(conn, "SELECT COALESCE(SUM(used_bytes), 0) FROM quota "
                         "WHERE subject = ? AND book = ?",
                   (subject, appdb.QUOTA_BOOK_BYTES))
    return int(row[0])


def _member_rows(conn) -> list[tuple]:
    return [(str(row["kind"]), str(row["src_id"]), str(row["op"]), int(row["at_seq"]))
            for row in conn.execute(
                "SELECT kind, src_id, op, at_seq FROM member ORDER BY at_seq, m_id")]


def _request_id(out: str) -> int:
    found = re.search(r"request_id=(\d+)", out)
    assert found is not None, f"输出里没有 request_id：{out!r}"
    return int(found.group(1))


def _fake_raw(**values) -> bytes:
    """`_fetch_raw` 的 fake：**平台形状**的 answer 响应（骨架 = 真实录制）。

    与 `tests/test_request.py` 的同名 helper 一样：映射接上之后注册 kind 只吃平台形状，
    所以夹具的骨架钉在 `tests/fixtures/zhihu/`（"夹具形状与真实不符"是上一轮全绿而真实
    数据全失败的原因）。`answer_id` 与 key 一致（身份闸）。
    """
    values.setdefault("answer_id", MISSING)
    return answer_detail_payload(**values)


def _seed_book(conn, subject: int, book: str, day: str, *, cmds: int = 0,
               byte_count: int = 0) -> None:
    """直插一格配额账（**已有状态**：夹具造的是"上次已经用过"）。"""
    conn.execute(
        "INSERT INTO quota(subject, book, day, used_cmds, used_bytes) "
        "VALUES (?, ?, ?, ?, ?)", (subject, book, day, cmds, byte_count))
    conn.commit()


# ---------------------------------------------------------------- 唯一拒绝点：流程 B


def test_p10_the_daily_quota_is_per_principal_and_refuses_the_second_key(env):
    """**P10**：`config` 注入 `{cmd:1}`；同一 user 申请**第二个不同 key** ⇒ 3 + 模板文案。

    红的样子：额度记在别人的 id / 自报串 / 全局桶上 ⇒ ① bob 的第二次不被拒，或
    ② carol 的第一次也被 bob 的额度拖住。两种错法各有一条断言红。
    """
    env.login(env.bob)
    bob_ws = env.create("bob 的区")
    env.config(appdb.CONFIG_QUOTA_CMD_PER_DAY, 1)

    assert env.add("answer", str(MISSING), "--workspace", bob_ws)[0] == 0
    code, out, err = env.add("answer", str(MISSING + 1), "--workspace", bob_ws)
    assert code == 3, (code, out, err)
    assert appdb.QUOTA_EXHAUSTED_MESSAGE in err, (
        f"拒绝消息必须是 `{appdb.QUOTA_EXHAUSTED_MESSAGE}`：{err!r}")

    conn = env.conn()
    try:
        requests = _requests(conn)
        assert len(requests) == 1, "被拒的那一次不许写申请"
        assert requests[0]["src_id"] == str(MISSING)
        assert _commands_used(conn, env.bob) == 1, "被拒的那一次不扣账"
        subjects = {int(row[0]) for row in conn.execute(
            "SELECT DISTINCT subject FROM quota WHERE book = ?",
            (appdb.QUOTA_BOOK_CMD,))}
        assert subjects == {env.bob}, f"账要记在 principal.id 上：{subjects}"
    finally:
        conn.close()

    # **额度是每个人的**：换 carol 是另一套额度（subject = principal.id，不是全局桶）
    env.login(env.carol)
    carol_ws = env.create("carol 的区")
    code, out, err = env.add("answer", str(MISSING + 2), "--workspace", carol_ws)
    assert code == 0, (code, out, err)

    conn = env.conn()
    try:
        assert _commands_used(conn, env.carol) == 1
        assert _commands_used(conn, env.bob) == 1, "carol 的申请不许记到 bob 头上"
        assert _requests(conn)[1]["requested_by"] == env.carol
    finally:
        conn.close()


def test_p10_dedupe_comes_before_the_quota_check(env):
    """**判重先于扣配额**（spec §6.2）：`{cmd:1}` + 同一 key 两次 ⇒ 同一 id、不报配额不足。

    红的样子：配额判定排在查重之前（或扣账先于查重）⇒ 第二次报 `配额不足：剩余 0 次` ⇒
    与幂等直接打架；每次新建行 ⇒ 两个 id。
    """
    env.login(env.bob)
    ws_id = env.create("幂等")
    env.config(appdb.CONFIG_QUOTA_CMD_PER_DAY, 1)

    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (out, err)
    first_id = _request_id(out)

    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (code, out, err)
    assert appdb.QUOTA_EXHAUSTED_MESSAGE not in (out + err), (
        "同一 key 的第二次申请走幂等分支：**不报配额不足**")
    assert "pending" in out, "命中已有申请时必须打印它的 state（P8）"
    assert _request_id(out) == first_id, "幂等分支返回同一 request_id"

    conn = env.conn()
    try:
        assert len(_requests(conn)) == 1
        assert _commands_used(conn, env.bob) == 1, "幂等命中不重复扣"
    finally:
        conn.close()


def test_r1_two_concurrent_applications_cannot_overspend_the_daily_quota(env, monkeypatch):
    """**R1：并发双扣**——两个真线程、**不同 key**、日额度 1 ⇒ 1 成功 + 1 拒绝。

    前置状态：`_before_request_insert` 把两条都放进"外层查重之后、取写锁之前"那个窗口
    （**不同 key**，外层查重当然都查不到东西）。于是"配额判定在不在 `BEGIN IMMEDIATE`
    里"是这条判据唯一能分辨的东西：判定挪到事务外 ⇒ 两条都读到 `used=0`、都扣、都插
    ⇒ `quota` 总和 2 / `request` 2 行 ⇒ 红。

    ⚠️ 这条与 `test_request.py` 的并发用例**不是同一条**：那条是**同一 key** 的幂等
    （撞 `request_open` 唯一索引）；本条是**不同 key** 的额度超支（撞日额度）。
    红的样子（两个方向）：1 成功 + 0 拒绝 ⇒ 超支实现；0 成功 + 2 拒绝 ⇒ 判定在锁内但
    读到了别人的未提交账（不可见写）。两条都让本用例的计数断言红。
    """
    env.login(env.bob)
    ws_id = env.create("并发配额")
    store_id = appdb.store_id(env.store)
    env.config(appdb.CONFIG_QUOTA_CMD_PER_DAY, 1)
    barrier = threading.Barrier(2)

    def both_past_the_outer_check():
        barrier.wait(timeout=10)

    monkeypatch.setattr(appdb, "_before_request_insert", both_past_the_outer_check)
    successes: list[tuple[int, str]] = []
    refusals: list[appdb.UsageError] = []
    errors: list[BaseException] = []

    def worker(src_id: int) -> None:
        connection = appdb.connect(env.app_db)
        try:
            row, _created = appdb.create_request(
                connection, requested_by=env.bob, ws_id=ws_id, kind="answer",
                src_id=str(src_id), task_key=corpus.make_task_key("answer", src_id),
                store_id=store_id, day=appdb.business_day())
            connection.commit()
            successes.append((int(row["id"]), str(src_id)))
        except appdb.UsageError as exc:              # 应当恰好有一条落到这里
            refusals.append(exc)
        except BaseException as exc:                 # 别的异常一律让用例红
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(MISSING + 10 + index,))
               for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert not any(thread.is_alive() for thread in threads), "并发用例超时（可能是死锁）"
    assert errors == [], f"并发写抛了非配额异常：{errors!r}"
    assert len(successes) == 1, f"必须恰好一条成功：{successes}"
    assert len(refusals) == 1, f"必须恰好一条被配额拒绝：{[str(exc) for exc in refusals]}"
    assert appdb.QUOTA_EXHAUSTED_MESSAGE in str(refusals[0]), refusals[0]

    conn = env.conn()
    try:
        assert _commands_used(conn, env.bob) == 1, "两条不同 key 只许扣一次（额度 1）"
        assert len(_requests(conn)) == 1, "被拒的那条不许写申请"
        assert _requests(conn)[0]["src_id"] == successes[0][1]
    finally:
        conn.close()


def test_the_threshold_is_read_from_config_and_takes_effect_immediately(env):
    """阈值**只从 `config` 读**：日额度 1 ⇒ 拒；改成 2 ⇒ 同一动作立刻放行。

    红的样子：写死 500，或只在开库 / 第一次命令时读一次 ⇒ 改成 2 之后仍然拒。
    """
    env.login(env.bob)
    ws_id = env.create("阈值")
    env.config(appdb.CONFIG_QUOTA_CMD_PER_DAY, 1)

    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    code, out, err = env.add("answer", str(MISSING + 1), "--workspace", ws_id)
    assert code == 3, (code, out, err)

    env.config(appdb.CONFIG_QUOTA_CMD_PER_DAY, 2)
    code, out, err = env.add("answer", str(MISSING + 1), "--workspace", ws_id)
    assert code == 0, (f"改 config 之后必须立刻生效（还是额度 1 的缓存）：{code} {out} {err}")

    # 第二个额度也用掉之后，第三个 key 再次被拒（证明 2 真的被用上了，不是"不判了"）
    code, out, err = env.add("answer", str(MISSING + 2), "--workspace", ws_id)
    assert code == 3, (code, out, err)
    assert appdb.QUOTA_EXHAUSTED_MESSAGE in err, err

    conn = env.conn()
    try:
        assert len(_requests(conn)) == 2
        assert _commands_used(conn, env.bob) == 2
    finally:
        conn.close()


@pytest.mark.parametrize("bad_value", ["abc", "", "5.0"])
def test_a_bad_config_value_names_the_key_and_exits_1(env, bad_value):
    """`config` 被手工改成非整数 ⇒ **点名键名**的 `ValueError`（退出 1），不是裸 `int()`。

    T-i 起这个出口直接面向 `mm-ws-add` 用户（配额读不出来就拒绝），所以消息必须能
    指路。红的样子：`int(value)` 裸抛 `invalid literal for int()` ⇒ 消息里**没有键名**
    （用户不知道是哪一行阈值坏了）；或者 Traceback 穿出（破坏"绝不吐 Traceback"）。
    """
    env.login(env.bob)
    ws_id = env.create("坏阈值")
    env.config(appdb.CONFIG_QUOTA_CMD_PER_DAY, bad_value)
    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 1, (code, out, err)
    assert appdb.CONFIG_QUOTA_CMD_PER_DAY in err, (
        f"消息里必须点名坏掉的键：{err!r}")
    assert "整数" in err, err
    assert "Traceback" not in err


def test_the_monthly_quota_sums_the_month_and_ignores_other_months(env):
    """月额度（10,000/月）是**跨日求和**：同月另一天用掉的次数也算；别的月不算。

    红的样子：月额度按"今天这一行"读（`substr(day,1,7)` 被写成整串 `day`）⇒ 同月另一天
    的已用看不见 ⇒ 第三次不拒；或者不分月 ⇒ 下个月也被拖住。
    """
    env.login(env.bob)
    ws_id = env.create("月额度")
    conn = env.conn()
    try:
        appdb.config_set(conn, appdb.CONFIG_QUOTA_CMD_PER_MONTH, 2)
        store_id = appdb.store_id(env.store)

        def apply(src_id: int, day: str) -> bool:
            _row_, created = appdb.create_request(
                conn, requested_by=env.bob, ws_id=ws_id, kind="answer",
                src_id=str(src_id), task_key=corpus.make_task_key("answer", src_id),
                store_id=store_id, day=day)
            conn.commit()                     # create_request 自己不提交
            return created

        assert apply(9001, "2026-03-01")
        assert apply(9002, "2026-03-02")
        assert appdb.commands_used_this_month(conn, env.bob, "2026-03-03") == 2

        with pytest.raises(appdb.UsageError) as caught:
            apply(9003, "2026-03-03")
        assert appdb.QUOTA_EXHAUSTED_MESSAGE in str(caught.value), caught.value
        assert "本月已用 2/2 次" in str(caught.value), caught.value

        # 换一个月是另一本账（月额度按月重置）
        assert apply(9004, "2026-04-01")
        assert appdb.commands_used_this_month(conn, env.bob, "2026-03-31") == 2
        assert appdb.commands_used_this_month(conn, env.bob, "2026-04-01") == 1
        assert len(_requests(conn)) == 3
    finally:
        conn.close()


def test_the_daily_quota_resets_on_the_next_day(env):
    """日额度按**申请日**记：今天撞线，明天同一个 principal 又能申请。

    红的样子：`day` 只按"这一格"读成常量 / 用 UTC 日期且夹具跨了日界 ⇒ 重置不发生在
    上海时间的 00:00。这里直接给 `create_request` 注入两个相邻日期，避开真实时钟。
    """
    env.login(env.bob)
    ws_id = env.create("跨日")
    conn = env.conn()
    try:
        appdb.config_set(conn, appdb.CONFIG_QUOTA_CMD_PER_DAY, 1)
        store_id = appdb.store_id(env.store)

        def apply(src_id: int, day: str) -> bool:
            _row_, created = appdb.create_request(
                conn, requested_by=env.bob, ws_id=ws_id, kind="answer",
                src_id=str(src_id), task_key=corpus.make_task_key("answer", src_id),
                store_id=store_id, day=day)
            conn.commit()
            return created

        assert apply(9101, "2026-05-01")
        with pytest.raises(appdb.UsageError):
            apply(9102, "2026-05-01")
        assert apply(9102, "2026-05-02"), "第二天（申请日不同）额度重新开始"
        assert [int(row[0]) for row in conn.execute(
            "SELECT used_cmds FROM quota WHERE book = ? ORDER BY day",
            (appdb.QUOTA_BOOK_CMD,))] == [1, 1]
    finally:
        conn.close()


# ---------------------------------------------------------------- 字节账：只入账、永不拒绝


def test_used_bytes_never_refuse_an_application_even_beyond_one_gib(env):
    """**字节账不拒绝**（spec §9）：已用字节 > 1 GiB，且阈值被调到 1，**照样能转申请**。

    红的样子：在 `require_command_quota` 里顺手读 `used_bytes` / `quota.bytes.per_day`
    再拒一次 ⇒ 本用例红。拒绝点只有转申请那一刻，而那时字节数还不知道——"1 GiB 就拒绝"
    是一句永远红不了的条款，不许实现它。
    """
    env.login(env.bob)
    ws_id = env.create("字节账")
    # **不依赖"现在的钟"**：把前后各一天都种上超 1 GiB 的已用字节，CLI 无论落在哪一天
    # 都读得到；否则跨零点那一瞬间会种到"昨天"而判据读到 0（假红/假绿）。
    days = {appdb.business_day(datetime.now(timezone.utc) + timedelta(days=offset))
            for offset in (-1, 0, 1)}
    conn = env.conn()
    try:
        for day in days:
            _seed_book(conn, env.bob, appdb.QUOTA_BOOK_BYTES, day,
                       byte_count=appdb.GIB + 1024)          # 已经超过 1 GiB
        appdb.config_set(conn, appdb.CONFIG_QUOTA_BYTES_PER_DAY, 1)   # 阈值比已用还小
        assert _bytes_used(conn, env.bob) >= appdb.GIB + 1024
        before_bytes = _bytes_used(conn, env.bob)
    finally:
        conn.close()

    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (f"字节账不参与任何拒绝：{code} {out} {err}")
    conn = env.conn()
    try:
        assert len(_requests(conn)) == 1
        assert _commands_used(conn, env.bob) == 1, "命令账照常记一次"
        assert _bytes_used(conn, env.bob) == before_bytes, "申请不碰字节账"
    finally:
        conn.close()


def test_used_bytes_are_backfilled_after_the_fetch_and_the_next_application_is_allowed(
        env, monkeypatch):
    """抓取完成后**回填** `used_bytes`（记**申请日**）；回填之后**没有任何拒绝路径**。

    红的样子：拿字节数拒绝下一次申请 ⇒ 第二条 `mm-ws-add` 会 3；不记账 ⇒ 字节那格是 0；
    记到抓取日/别人头上 ⇒ subject / day 断言红。
    """
    env.login(env.bob)
    ws_id = env.create("回填")
    raw = _fake_raw(author_id=FOLLOWED, question_id=3001, body_text="抓回来的正文",
                    voteup_count=3, comment_count=0, created_at=MISSING)
    env.config(appdb.CONFIG_QUOTA_BYTES_PER_DAY, 16)      # raw 远大于 16 字节
    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (out, err)

    # **把"申请日"钉死成一个过去的日子**：这样"记申请日"与"记抓取日"是**两个不同的
    # 值**，判据不必依赖"现在几点"。`2026-01-01T20:00:00+00:00` 在上海是 2026-01-02。
    pinned_requested_at = "2026-01-01T20:00:00+00:00"
    pinned_day = "2026-01-02"
    assert appdb.business_day(
        datetime.fromisoformat(pinned_requested_at)) == pinned_day     # 前置：这个换算是确定的
    conn = env.conn()
    try:
        conn.execute("UPDATE request SET requested_at = ? WHERE id = ?",
                     (pinned_requested_at, _request_id(out)))
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)

    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (code, out, err)

    conn = env.conn()
    try:
        request = _requests(conn)[0]
        assert request["state"] == appdb.REQUEST_DONE
        assert len(raw) > 16
        assert _bytes_used(conn, env.bob) == len(raw), "回填到申请人名下"
        assert _bytes_used(conn, env.alice) == 0
        rows = [(row[0], row[1]) for row in conn.execute(
            "SELECT day, used_bytes FROM quota WHERE book = ?",
            (appdb.QUOTA_BOOK_BYTES,))]
        assert rows == [(pinned_day, len(raw))], (
            "字节账记**申请日**（不是抓取日/现在）：" + repr(rows))
        assert _commands_used(conn, env.bob) == 1, "审批不重复扣命令次数"
    finally:
        conn.close()

    # 字节数已经超过 `config` 的阈值：没有任何路径拿它拒绝下一次申请
    env.login(env.bob)
    code, out, err = env.add("answer", str(MISSING + 1), "--workspace", ws_id)
    assert code == 0, (f"回填之后不许按字节拒绝：{code} {out} {err}")


def test_r8_the_byte_book_is_booked_on_the_request_day_not_the_fetch_day(env, monkeypatch):
    """**R8：跨日夹具**——字节账的 `day` 是**申请日**，不是抓取日。

    构造的是"**昨天申请、今天审批**"：`create_request(day=<400 天前>)` 让 `used_cmds`
    落在申请日，再把 `request.requested_at` 对齐到那天；今天 `--approve` 才抓取。
    ⇒ 字节账必须落**申请日**。红的样子：把 `_request_day(requested_at)` 换成
    `business_day()`（抓取日）⇒ 字节账落今天 ⇒ 本用例红。

    ⚠️ **同日夹具区分不了这两种实现**——申请与抓取发生在同一天时，两个 `day` 是同一个
    值，那正是"恒真判据"的形态；所以这里**必须**跨日。
    """
    env.login(env.bob)
    ws_id = env.create("跨日字节账")
    store_id = appdb.store_id(env.store)
    raw = _fake_raw(answer_id=MISSING + 20, author_id=FOLLOWED, question_id=3001,
                    body_text="跨日的正文", voteup_count=3, comment_count=0,
                    created_at=MISSING + 20)
    pinned_at = datetime.now(timezone.utc) - timedelta(days=400)
    pinned_day = appdb.business_day(pinned_at)
    assert pinned_day != appdb.business_day(), "前置：申请日必须不是今天"

    conn = env.conn()
    try:
        row, created = appdb.create_request(
            conn, requested_by=env.bob, ws_id=ws_id, kind="answer",
            src_id=str(MISSING + 20),
            task_key=corpus.make_task_key("answer", MISSING + 20),
            store_id=store_id, day=pinned_day)
        assert created
        conn.execute("UPDATE request SET requested_at = ? WHERE id = ?",
                     (pinned_at.isoformat(), int(row["id"])))
        conn.commit()                         # create_request 自己不提交
    finally:
        conn.close()

    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 0, (code, out, err)

    conn = env.conn()
    try:
        cmd_rows = [(row[0], row[1]) for row in conn.execute(
            "SELECT day, used_cmds FROM quota WHERE subject = ? AND book = ?",
            (env.bob, appdb.QUOTA_BOOK_CMD))]
        byte_rows = [(row[0], row[1]) for row in conn.execute(
            "SELECT day, used_bytes FROM quota WHERE subject = ? AND book = ?",
            (env.bob, appdb.QUOTA_BOOK_BYTES))]
        assert cmd_rows == [(pinned_day, 1)], (
            f"前置：命令次数扣在**申请日**（不是今天）：{cmd_rows}")
        assert byte_rows == [(pinned_day, len(raw))], (
            f"字节账必须记**申请日** {pinned_day}（不是抓取日/今天）：{byte_rows}")
    finally:
        conn.close()


def test_r10_flow_b_books_the_command_on_the_business_day(env, monkeypatch):
    """**R10**：CLI 真申请一条 ⇒ `quota.day == business_day()`（不是注入值/常量）。

    把 `appdb.business_day` 注入成一个**固定的未来日**（"把系统日注入成明天"的等价
    做法）：生产代码若从它取 `day`，账就落在那个日子；把 `day` 写死成任何常量
    （变异 M11）都不会等于这个注入值 ⇒ 红。

    红的样子：`_request_flow_b` 里 `day=` 写死 / 用 UTC 日期 / 用抓取时间 ⇒ 本用例红。
    """
    fixed_day = "2031-07-09"
    monkeypatch.setattr(appdb, "business_day", lambda now=None: fixed_day)
    env.login(env.bob)
    ws_id = env.create("CLI 的 day")

    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 0, (code, out, err)

    conn = env.conn()
    try:
        rows = [(row[0], row[1]) for row in conn.execute(
            "SELECT day, used_cmds FROM quota WHERE subject = ? AND book = ?",
            (env.bob, appdb.QUOTA_BOOK_CMD))]
        assert rows == [(fixed_day, 1)], (
            f"流程 B 的 day 必须取自 business_day()（注入值 {fixed_day}）：{rows}")
    finally:
        conn.close()


# ---------------------------------------------------------------- 原子性（两段）


def test_the_b_segment_charge_and_request_roll_back_together(env, monkeypatch):
    """**B 段同一事务**：扣配额与写申请在一个 `BEGIN IMMEDIATE` 里。

    注入点 `appdb._after_charge` 在扣完账、写申请行**之前**（同一个写事务里）抛：
    实现把两者分开提交 ⇒ `quota` 留下那一笔而 `request` 没有 ⇒ 本用例红。
    """
    env.login(env.bob)
    ws_id = env.create("B 段原子性")

    def boom():
        raise RuntimeError("注入：扣完配额、写申请之前抛")

    monkeypatch.setattr(appdb, "_after_charge", boom)
    code, out, err = env.add("answer", str(MISSING), "--workspace", ws_id)
    assert code == 1, (code, out, err)

    conn = env.conn()
    try:
        assert _requests(conn) == [], "申请行没落（与配额同一笔回滚）"
        assert conn.execute("SELECT COUNT(*) FROM quota").fetchone()[0] == 0, (
            "配额那一笔也没落：扣配额与写申请是同一个事务")
        assert _member_rows(conn) == []
    finally:
        conn.close()


def test_the_c_segment_progress_rolls_back_seq_bytes_and_member_together(env, monkeypatch):
    """**C 段的 progress 那一笔**：`approved + seq + 字节账` 同一事务（D-58 ③ 的另一笔
    是 join 的 `done + member`）。

    注入点 `appdb._after_ingest_progress` 在那一笔**提交之前**抛：
    实现提前提交（或分三次提交）⇒ `seq` / 字节账留下 ⇒ 本用例红。
    """
    env.login(env.bob)
    ws_id = env.create("C 段原子性")
    assert env.add("answer", str(MISSING), "--workspace", ws_id)[0] == 0
    raw = _fake_raw(author_id=FOLLOWED, question_id=3001, body_text="抓回来的正文",
                    voteup_count=3, comment_count=0, created_at=MISSING)
    monkeypatch.setattr(corpus, "_fetch_raw", lambda task_key: raw)

    def boom():
        raise RuntimeError("注入：approved + seq + 字节账 写完、提交之前抛")

    monkeypatch.setattr(appdb, "_after_ingest_progress", boom)
    env.login(env.alice)
    code, out, err = env.request("--approve", "1")
    assert code == 1, (code, out, err)

    conn = env.conn()
    try:
        requests = _requests(conn)
        assert len(requests) == 1, "progress 失败不许新增/删除申请行"
        request = requests[0]
        # ⚠️ **不断 `state == approved`**：抓取之前那一笔 `approve_request` + commit 已经
        # 把 state 写成 approved 了，progress 那一笔也写 approved（**值相同**）⇒ 这个
        # 断言在"progress 有没有写"两种实现下都成立，**零区分力**。只有 progress 能改的
        # 是 `seq` 与字节账；成员行属于 join 那一笔（还没写）。
        assert request["seq"] is None, "progress 那一笔的 seq 回滚了"
        assert _bytes_used(conn, env.bob) == 0, "字节账与 seq 同一笔，一起回滚"
        assert _member_rows(conn) == [], "成员行属于 join 那一笔，还没写"
        assert _commands_used(conn, env.bob) == 1, "审批不扣命令次数"
    finally:
        conn.close()
