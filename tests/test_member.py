"""成员（线 6 / T-f）：`member` 的**按 head 状态表**语义 + `mm-ws-add` / `mm-ws-remove`。

## 这一组判据钉的是什么

* **成员集 = 按 `(at_seq, m_id)` 取最后一条 `op`**（spec §3.1）：跨 `at_seq` 的
  add@7 + remove@8 必须算**空**、规模 0。按 `op='add'` 的**行**算的退化实现会多算 1，
  而 `--list` 的规模与查询过滤都跟着错（**D-53** 兑现的就是这一条）；
* **同一个 `at_seq` 只有一行**（`UNIQUE` 不含 `op`）：add→remove 是**就地改 `op`**；
  add→remove→add 之后成员**在集合里**（唯一键含 `op` + `INSERT OR IGNORE` 会报成功但
  不在集合里，且没有判据看得见）；
* **`at_seq` = 写入那一刻读到的 head**（spec §3.2 的取景路径）：夹具把 head 钉成 7，
  写出来就该是 7（写 6 或 8 = 多读/少读了一次 head，而命令照样退 0）；
* **P3 取景加入不碰主库**：语料目录**逐文件逐字节**不变（只改 `member`）；
* **P4 主库无 ⇒ 转申请**：`mm-ws-add` 走流程 B（T-g 落地，D-46）⇒ **0** + 一条
  `request(pending)` + 扣**一次**命令配额 + **没有新的 `op='add'` 行**、`head` 不变。
  ⚠️ 断言是"**没有新的 add 行**"，**不是**"该 key 不在 `member`"——已存在的成员行不该
  因为这次失败而消失；
* **P7 移出不删语料**：`mm-ws-remove` 之后主库实体**还在**；实体被合法删掉之后，
  已存在的成员行**保留**（写入守卫**不是**全称不变量），而且照样能移出；
* **D-51**：对**别人的区**（`private` / `shared` 都一样）加/移 ⇒ **3**——**user 与 admin
  都是**（取景只属于 `owner`）。"能读"不等于"能写"，所以先让 carol `--select` 那个
  共享区、证明读得到，再断写被拒；
* **规模上限**从 `config` 读：第 1001 个 key ⇒ 3；把阈值改成 1001 之后同一个动作成功
  （写死 1000 或吃环境变量的实现过不了第二段）。

## 前置状态（每条用例都假设它们）

夹具做**恰好 7 次提交**把语料库的 `head` 钉成 **7**（`put` 一次提交、`put_row` 一次、
`put_edge` 一次），并**断言**这个前提；`app.db` 里有 alice(admin) / bob(user) /
carol(user)。每条用例自己登录——"恰好一个有效 session"是身份规则，写死一个全局登录会
让用例之间互相影响。
"""
from __future__ import annotations

import re
import shutil
import threading

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

#: 32 位 hex 的 `user_id`（图那一侧的顶点身份）。
HOME = f"{1:032x}"
FOLLOWED = f"{2:032x}"
OTHER = f"{3:032x}"
EXTRA = f"{4:032x}"

DIM = 8
#: 夹具**恰好**提交这么多次（每条判据的 `at_seq` 断言都以它为前提）。
COMMITS = 7


# ---------------------------------------------------------------- 夹具


def _make_store(path):
    """一个真的小多模型库，`head` 钉成 `COMMITS`（7）。

    7 次提交的构成：2 个回答（`put` = 行 + 向量 + 一次提交）、3 个用户行（`put_row`
    各一次）、2 条 follow 边（`put_edge` 各一次）。
    """
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for src_id in (1001, 1002):
        text = f"正文 {src_id}"
        store.put(EntityKey("answer", src_id),
                  row={"author_id": FOLLOWED, "question_id": 3001, "body_text": text,
                       "voteup_count": 500, "comment_count": 0, "created_at": src_id},
                  vector=[float(value) for value in model.embed([text])[0]])
    for user_id, token in ((HOME, "home-alice"), (FOLLOWED, "followed"), (OTHER, "other")):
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

    def _run(self, command: str, *argv: str, store=None):
        return self.cli(command, "--store", str(self.store if store is None else store),
                        "--app-db", str(self.app_db), *argv)

    def add(self, *argv: str, store=None):
        return self._run("mm-ws-add", *argv, store=store)

    def remove(self, *argv: str, store=None):
        return self._run("mm-ws-remove", *argv, store=store)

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
    """`member` 里真实的行（`at_seq` / `m_id` 升序）：`(kind, src_id, op, at_seq)`。"""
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


def _snapshot(path) -> dict[str, bytes]:
    """语料目录的**逐文件字节快照**（P3 的"零字节变动"就是它，不是 mtime）。"""
    return {str(item.relative_to(path)): item.read_bytes()
            for item in sorted(path.rglob("*")) if item.is_file()}


def _watch_writes(conn, table: str) -> None:
    """给一张表装 INSERT/UPDATE/DELETE 触发器，命中就写一行 `_writes_log`。

    比"看值变没变"强：幂等的错实现可能**写回一个相同的值**，值断言看不见它；
    触发器只看那条语句发出去过没有。
    """
    conn.execute("CREATE TABLE IF NOT EXISTS _writes_log("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, op TEXT)")
    for op in ("INSERT", "UPDATE", "DELETE"):
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS _watch_{table}_{op} AFTER {op} ON {table} "
            f"BEGIN INSERT INTO _writes_log(op) VALUES ('{op}'); END")
    conn.execute("DELETE FROM _writes_log")
    conn.commit()


def _writes(conn) -> list[str]:
    return [row[0] for row in conn.execute("SELECT op FROM _writes_log ORDER BY id")]


def _listed_size(out: str, ws_id: str) -> str:
    """从 `--list` 的表里按**表头**取那个区的"规模"列（不按位置）。"""
    lines = [line for line in out.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    assert len(lines) >= 2, f"`--list` 至少要表头 + 主工作区一行：{out!r}"
    header = re.split(r"\s{2,}", lines[0].strip())
    index = header.index("规模")
    for line in lines[1:]:
        cells = re.split(r"\s{2,}", line.strip())
        if cells and cells[0] == ws_id:
            return cells[index]
    raise AssertionError(f"`--list` 里没有 {ws_id}：{out}")


def _seed_members(conn, ws_id: str, count: int) -> None:
    """直插 `count` 条 `op='add'` 成员行（**已有状态**；写入守卫只约束 `mm-ws-add`）。"""
    conn.executemany(
        "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, 'answer', ?, 'add', 1)",
        [(ws_id, str(index)) for index in range(1, count + 1)])
    conn.commit()


# ---------------------------------------------------------------- at_seq = 一次读到的 head


def test_add_writes_at_the_head_it_read_once(env):
    """`mm-ws-add` ⇒ `at_seq == 7`（那次读到的 head），且**前后 head 都是 7**。

    取景路径的形状（spec §3.2）：读一次 head → 同一次里做守卫判定 + 定 `at_seq` → 写成员行。
    红的样子：写 6 或 8（多读/少读一次 head）⇒ 第一段红；顺手提交语料 ⇒ 第二段红。

    另外断 `--workspace` 是**覆盖**：`current_workspace` 表一个字节都不写（与查询那条
    P12 判据同一件事，这里是写路径）。
    """
    env.login(env.bob)
    ws_id = env.create("bob 的区")

    code, out, err = env.add("answer", "1001", "--workspace", ws_id)
    assert code == 0, (out, err)

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", 7)]
        assert _row(conn, "SELECT COUNT(*) FROM current_workspace")[0] == 0, (
            "`--workspace` 是覆盖，不是切换：current_workspace 表不许被写")
        assert appdb.workspace_size(conn, ws_id) == 1
    finally:
        conn.close()
    assert _store_head(env.store) == 7, "取景加入不许推进语料的 head（P3 的另一面）"


def test_add_reads_the_store_head_exactly_once(env, monkeypatch):
    """`mm-ws-add` / `mm-ws-remove` 在一条命令里**只读一次** `store.head`（spec §3.2）。

    "同一次读"是判据而不是措辞：取景路径上读两次（`at_seq` 用第二次、守卫用第一次）在
    **没有并发提交**时给出同一个数 ⇒ 数值断言永远绿，而那条规则已经破了。所以数**读取
    次数**——把 `MultiModelStore.head` 的读属性包一层计数。

    红的样子：实现写成 `head = store.head` 之后再读一次（"写之前再读一次"是**审批**路径
    的形状，T-g 的）⇒ 计数 2 ⇒ 红。
    """
    env.login(env.bob)
    ws_id = env.create("读 head 的区")

    original = MultiModelStore.head
    reads: list[object] = []

    def counting(self):
        reads.append(self)
        return original.fget(self)

    monkeypatch.setattr(MultiModelStore, "head", property(counting))

    code, out, err = env.add("answer", "1001", "--workspace", ws_id)
    assert code == 0, (out, err)
    assert len(reads) == 1, f"一次取景只许读一次 head，实际 {len(reads)} 次"

    reads.clear()
    code, out, err = env.remove("answer", "1001", "--workspace", ws_id)
    assert code == 0, (out, err)
    assert len(reads) == 1, f"移出也走同一条规则（只读一次 head），实际 {len(reads)} 次"


def test_member_refuses_an_at_seq_beyond_the_current_head(env):
    """写入口自己拒 `at_seq > 当前 head`：D-57 的等价性靠这条**强制**，不靠调用点自觉。

    直接调 `set_member`（命令层两个调用方都传 `at_seq = store_head`，碰不到这一格；
    会碰到的是 T-g 拿一个过时的数当 `at_seq`——那时**必须报错**，不许写一条超前于 head
    的行，否则"全部行 = `at_seq ≤ head`"就不再成立）。

    红的样子：删掉 `if seq > head: raise` ⇒ 第一段会把超前行写进去 ⇒ 红。
    """
    env.login(env.bob)
    ws_id = env.create("head 校验的区")
    store_id = appdb.store_id(env.store)
    conn = env.conn()
    try:
        with pytest.raises(ValueError):
            appdb.set_member(conn, ws_id, "answer", "1001", appdb.MEMBER_ADD,
                             at_seq=8, store_head=7, store_id=store_id)
        conn.rollback()
        assert _member_rows(conn, ws_id) == [], "被拒的那次不许落任何行"
        # 边界：`at_seq == head` 是生产形态（两个调用方都是它），必须写得进去
        assert appdb.set_member(conn, ws_id, "answer", "1001", appdb.MEMBER_ADD,
                                at_seq=7, store_head=7, store_id=store_id) is True
        conn.commit()
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", 7)]
    finally:
        conn.close()


# ---------------------------------------------------------------- 同一个 at_seq：一行


def test_same_head_add_then_remove_is_one_row_and_can_be_added_back(env):
    """同一 head 内 add→remove⇒**就地改 op**（仍是一行）；再 add 回来 ⇒ 成员在集合里。

    `UNIQUE (ws_id, kind, src_id, at_seq)` **不含 `op`**，所以同一个 head 上这个
    `(ws, key)` 只有一行——"移出→移回"是改 `op`，不是追加第二行。红的样子：
    写路径用 `INSERT OR IGNORE`（或唯一键含 `op`）⇒ remove 那一句不生效、成员仍在
    集合里（或 add 回来时被 ignore 掉）⇒ 中间那两段红。
    """
    env.login(env.bob)
    ws_id = env.create("同 head 的区")

    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0
    assert env.remove("answer", "1001", "--workspace", ws_id)[0] == 0

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "remove", 7)], (
            "同一个 at_seq 只有一行：移出是就地改 op，不是追加")
        assert appdb.workspace_member_keys(conn, ws_id) == set()
        assert appdb.workspace_size(conn, ws_id) == 0
    finally:
        conn.close()

    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", 7)]
        assert appdb.workspace_member_keys(conn, ws_id) == {("answer", "1001")}
    finally:
        conn.close()


# ---------------------------------------------------------------- 跨 at_seq：最后一条 op


def test_cross_head_add_then_remove_leaves_the_member_set_and_the_list_size_at_zero(env):
    """跨 head 的 add@7 + remove@8 ⇒ 成员集**空**、规模 **0**（`--list` 也是 0）。

    这是 D-53 那条欠账的正身：按 `op='add'` 的**行**算的退化实现会数到 1（旧的 add 行
    还在），于是 `--list` 的规模与 `--query` 的过滤都说"这个 key 还在"——而它已经被移出了。
    红的样子：`workspace_size` 退回 `COUNT(*)` / 成员集退回"add 行集合" ⇒ 规模 1 ⇒ 红。

    **行形状也要断**：两行并存，最后一行是 `op='remove'`（删掉旧行、或把它改成
    `remove@7`，都让"在 7 时刻它还是成员"这件事消失——那是事件流被压成一行）。
    """
    env.login(env.bob)
    ws_id = env.create("跨 head 的区")
    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0

    # 再来一笔提交（head: 7 → 8）。走 store 的公开 API，一个实体一次提交。
    store = MultiModelStore(str(env.store))
    try:
        store.put_row(EntityKey("user", EXTRA),
                      {"url_token": "extra", "name": "extra", "headline": "",
                       "follower_count": 0, "answer_count": 0})
    finally:
        store.close()
    assert _store_head(env.store) == 8, "夹具前提：这一笔之后 head 是 8"

    assert env.remove("answer", "1001", "--workspace", ws_id)[0] == 0

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", 7),
                                             ("answer", "1001", "remove", 8)], (
            "跨 head 是两个状态：旧行留着、新 head 上追加一条 remove")
        assert appdb.workspace_member_keys(conn, ws_id) == set(), (
            "最后一条 op 是 remove ⇒ 成员集里没有它（旧 add 行不算）")
        assert appdb.workspace_size(conn, ws_id) == 0
    finally:
        conn.close()

    code, out, err = env.workspace("--list")
    assert code == 0, (out, err)
    assert _listed_size(out, ws_id) == "0", (
        f"`--list` 的规模必须按成员集算（移出后不计）：\n{out}")


# ---------------------------------------------------------------- P3


def test_p3_adding_a_member_never_writes_a_byte_to_the_corpus(env):
    """**P3**：加入只改 `member`（`app.db`）——语料目录**逐文件逐字节**不变、head 不变。

    前置状态：语料库 head=7、`answer/1001` 是活行。红的样子：顺手提交一次 / 动索引 /
    把成员行写到语料库里 ⇒ 快照不等。
    """
    env.login(env.bob)
    ws_id = env.create("P3 的区")
    before = _snapshot(env.store)

    code, out, err = env.add("answer", "1001", "--workspace", ws_id)
    assert code == 0, (out, err)

    assert _snapshot(env.store) == before, "取景加入不许动语料的任何一个字节"
    assert _store_head(env.store) == 7


# ---------------------------------------------------------------- P4


def test_p4_a_missing_entity_writes_a_request_but_no_member_row(env):
    """**P4**：主库无 ⇒ **转申请**（流程 B，T-g 落地，D-46）。

    四条一起断：① 退出 **0**；② **有** `request(pending)`；③ 配额扣了**一次**；
    ④ **没有新的 `op='add'` 成员行**（不是"该 key 不在 `member`"——已存在的成员行不该
    因为这次申请消失；所以先加一个**别的** key，再撞那个主库没有的）。

    红的样子：先加成员再申请 ⇒ ④ 红（成员行多一行）；只给一句"未落地"的 3 ⇒ ① 红；
    不扣配额 ⇒ ③ 红；每次新建申请 ⇒ ② 的"只有一条"红。
    """
    env.login(env.bob)
    ws_id = env.create("P4 的区")
    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0   # 已有的成员行

    code, out, err = env.add("answer", "9999", "--workspace", ws_id)
    assert code == 0, (code, out, err)

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", 7)], (
            "流程 B 不许追加 9999 的成员行，也不许动已有的 1001 行")
        request = _row(conn, "SELECT state, kind, src_id, seq FROM request")
        assert request is not None, "主库无 ⇒ 流程 B 必须写一条申请"
        assert (str(request["state"]), str(request["kind"]), str(request["src_id"])) == (
            "pending", "answer", "9999"), tuple(request)
        assert request["seq"] is None
        assert _row(conn, "SELECT COUNT(*) FROM request")[0] == 1, "同一 key 只有一条申请"
        assert _row(conn, "SELECT used_cmds FROM quota WHERE book = 'cmd'")[0] == 1, (
            "流程 B 扣一次命令配额")
    finally:
        conn.close()
    assert _store_head(env.store) == 7, "流程 B 的 head 不变"


# ---------------------------------------------------------------- P7


def test_p7_removing_a_member_keeps_the_corpus_entity(env):
    """**P7**：移出只改取景——语料零字节变动、head 仍是 7、实体**还在**（查得到活行）。

    红的样子：移出时顺手删语料实体 / 提交一次 ⇒ 快照或 head 或 `get_row` 红。
    """
    env.login(env.bob)
    ws_id = env.create("P7 的区")
    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0
    before = _snapshot(env.store)

    code, out, err = env.remove("answer", "1001", "--workspace", ws_id)
    assert code == 0, (out, err)

    assert _snapshot(env.store) == before, "移出不许动语料的任何一个字节"
    assert _store_head(env.store) == 7
    store = MultiModelStore(str(env.store))
    try:
        assert store.get_row(EntityKey("answer", 1001)) is not None, (
            "移出取景不是删实体：主库那一行还在")
    finally:
        store.close()


def test_p7_a_deleted_entity_keeps_its_member_row_and_can_still_be_removed(env):
    """**P7 的后半**：实体被**合法**删掉之后，成员行**保留**；而且照样能移出。

    写入守卫**不是**全称不变量（spec §3.3）：admin 删实体（`mm-corpus-delete` 归 T-h，
    这里走 store 的公开 API）之后，`member` 里那一行不许被顺带清掉——否则"成员行保留、
    该 key 按墓碑不可见"这句话没有载体。移出**不看主库**（否则那个区里会留下一条永远
    去不掉的成员行）。

    红的样子：删实体时清成员行 ⇒ 第一段红；`mm-ws-remove` 也加"主库有活行"守卫 ⇒
    最后一段变成 3。
    """
    env.login(env.bob)
    ws_id = env.create("墓碑的区")
    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0

    store = MultiModelStore(str(env.store))
    try:
        store.delete_many([EntityKey("answer", 1001)])
    finally:
        store.close()

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", 7)], (
            "实体被合法删掉之后，成员行保留")
        assert appdb.workspace_size(conn, ws_id) == 1
    finally:
        conn.close()

    # 主库现在没有活行了 ⇒ 再 `mm-ws-add` 它必须走**流程 B**（T-g 落地，D-46）：
    # 0 + `request(pending)`，成员行**一行都不加**（墓碑不算活行）
    code, out, err = env.add("answer", "1001", "--workspace", ws_id)
    assert code == 0, (code, out, err)
    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", 7)], (
            "流程 B 不写成员行：墓碑之后的成员行保留原样")
        assert _row(conn, "SELECT state FROM request")[0] == "pending"
    finally:
        conn.close()

    code, out, err = env.remove("answer", "1001", "--workspace", ws_id)
    assert code == 0, (code, out, err)
    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id)[-1] == ("answer", "1001", "remove", 8)
        assert appdb.workspace_size(conn, ws_id) == 0
    finally:
        conn.close()


# ---------------------------------------------------------------- follow：边不进工作区


def test_follow_is_refused_with_a_usage_error_and_no_quota(env):
    """`follow` 是边 ⇒ **3**（不是转申请），且 `member` / `quota` 都零行。

    红的样子：把 follow 放进分支 ⇒ 恒转申请、每次扣配额（spec §3.3 的裁定）。
    加与移**都**拒（两条共用 `_member_entity`）：边在工作区里没有对应状态。
    """
    env.login(env.bob)
    ws_id = env.create("边的区")
    for argv in (("follow", "alice"), ("follow", HOME)):
        code, out, err = env.add(*argv, "--workspace", ws_id)
        assert code == 3, (argv, code, out, err)
        assert "边" in err and "工作区" in err, (argv, err)
        code, out, err = env.remove(*argv, "--workspace", ws_id)
        assert code == 3, (argv, code, out, err)

    conn = env.conn()
    try:
        assert _member_rows(conn) == []
        assert _row(conn, "SELECT COUNT(*) FROM quota")[0] == 0, (
            "follow 被拒时不许扣配额")
    finally:
        conn.close()


# ---------------------------------------------------------------- D-51：别人的区


def test_only_the_owner_may_write_membership_even_for_admins(env):
    """**D-51**：对**别人的区**加/移 ⇒ **3**；`private` 与 `shared` 一样，admin 也一样。

    矩阵那一格是"取景只属于 `owner`"（spec §3）：admin 能**删**区、能**查**任何区，
    但**不能**替别人改内容——成员行就是内容。四条各杀一种错实现：

    * 普通 user 对别人的 **`private` 区** ⇒ 3（`--workspace` 先过 `readable`，private 过
      不了 ⇒ 拒在**可见性**那一层；这一段杀"完全不判地址"）；
    * 普通 user 对别人**共享给她的** `shared` 区 ⇒ 3（共享区能过 `readable`——这一段才杀
      "把 `readable` 当可写"）；
    * **admin** 对别人的 `shared` 区 ⇒ 3（admin 全见那一格只在**读**侧）；
    * **admin 对自己建的区**照常 0（"仅 owner"不等于"仅 user"）。
    """
    env.login(env.bob)
    shared_ws = env.create("bob 的共享区")
    private_ws = env.create("bob 的私有区")
    assert env.workspace("--share", shared_ws)[0] == 0

    env.login(env.carol)
    # 先证明"读得到"：carol `--select` 这个共享区是允许的（否则下面测的是可见性，不是写权限）
    code, out, err = env.workspace("--select", shared_ws)
    assert code == 0, (out, err)
    for call in (env.add, env.remove):
        code, out, err = call("answer", "1001", "--workspace", shared_ws)
        assert code == 3, (call.__name__, out, err)
        assert "只有 owner" in err, (call.__name__, err)
        # 别人的 private 区：连 readable 都过不了（拒绝与空集分得开）
        code, out, err = call("answer", "1001", "--workspace", private_ws)
        assert code == 3, (call.__name__, out, err)
        assert "private" in err, (call.__name__, err)

    env.login(env.alice)                                   # admin
    for call in (env.add, env.remove):
        code, out, err = call("answer", "1001", "--workspace", shared_ws)
        assert code == 3, (call.__name__, out, err)
        assert "只有 owner" in err, (call.__name__, err)

    conn = env.conn()
    try:
        assert _member_rows(conn) == [], "被拒绝的写不许留下成员行"
    finally:
        conn.close()

    # admin 对自己建的区照样能加（"仅 owner"不等于"仅 user"）
    alice_ws = env.create("alice 的区")
    assert env.add("answer", "1001", "--workspace", alice_ws)[0] == 0
    assert env.remove("answer", "1001", "--workspace", alice_ws)[0] == 0


# ---------------------------------------------------------------- 主工作区没有成员集


def test_the_main_workspace_has_no_member_set(env):
    """没有当前区（= 主工作区）或 `--workspace main` ⇒ **3**，文案说清"没有成员集"。

    主工作区**不是一条区记录**（就是全库）：加/移它没有对应语义。红的样子：把 `NULL`
    的 `ws_id` 直接写进 `member`（悬空成员行）或静默退化成 0。
    """
    env.login(env.bob)
    for call in (env.add, env.remove):
        code, out, err = call("answer", "1001")
        assert code == 3, (call.__name__, code, out, err)
        assert "主工作区" in err and "成员集" in err, (call.__name__, err)
        code, out, err = call("answer", "1001", "--workspace", "main")
        assert code == 3, (call.__name__, code, out, err)

    conn = env.conn()
    try:
        assert _member_rows(conn) == []
    finally:
        conn.close()


# ---------------------------------------------------------------- EntityKey 归一


def test_the_key_is_stored_in_its_normalized_form(env):
    """`answer 01001` ⇒ 落库 `src_id == "1001"`（`EntityKey` 归一，**不是**原始 argv）。

    红的样子：把 argv 原样写进 `member.src_id` ⇒ 落成 `"01001"`，而 `get_row` 用的是
    归一后的 `1001`（同一个实体两种写法，按字符串查只命中一种）。
    """
    env.login(env.bob)
    ws_id = env.create("归一的区")

    code, out, err = env.add("answer", "01001", "--workspace", ws_id)
    assert code == 0, (code, out, err)

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "add", 7)]
        assert appdb.workspace_member_keys(conn, ws_id) == {("answer", "1001")}
    finally:
        conn.close()


# ---------------------------------------------------------------- 规模上限（D-53）


def test_the_1000_key_limit_comes_from_config(env):
    """每区 ≤ 1000 key：第 **1001** 个 ⇒ 3；把 `config` 改成 1001 ⇒ 同一个动作成功。

    前置状态：区里已有 **1000** 条成员行（夹具直插——它们是"已有状态"；写入守卫只约束
    `mm-ws-add` 的写入）。要加的 `answer/1001` 在语料里是活行 ⇒ 撞上的只能是**上限**。

    第二段是要害：只断"第 1001 个被拒"对一个**写死 1000** 的实现恒真，所以改完 `config`
    之后同一个动作必须成功（"吃环境变量"同理过不了）。红的样子：不判上限 ⇒ 第一段 0；
    写死 1000 ⇒ 第二段仍 3。
    """
    env.login(env.bob)
    ws_id = env.create("满员的区")
    conn = env.conn()
    try:
        _seed_members(conn, ws_id, 1000)
        assert appdb.workspace_size(conn, ws_id) == 1000
    finally:
        conn.close()

    code, out, err = env.add("answer", "1001", "--workspace", ws_id)
    assert code == 3, (code, out, err)
    assert "上限" in err and "1000" in err and appdb.CONFIG_WORKSPACE_MAX_KEYS in err, err

    conn = env.conn()
    try:
        assert _row(conn, "SELECT COUNT(*) FROM member WHERE ws_id = ?", (ws_id,))[0] == 1000, (
            "被上限拒绝的那一次不许先写后拒")
        appdb.config_set(conn, appdb.CONFIG_WORKSPACE_MAX_KEYS, 1001)
    finally:
        conn.close()

    code, out, err = env.add("answer", "1001", "--workspace", ws_id)
    assert code == 0, (code, out, err)
    conn = env.conn()
    try:
        assert appdb.workspace_size(conn, ws_id) == 1001
    finally:
        conn.close()


# ---------------------------------------------------------------- 上限与并发（R4）


def test_the_limit_is_enforced_inside_one_write_transaction(env, monkeypatch):
    """上限判定与写成员行在**同一个写事务**里：两条并发调用不会双双越过上限。

    用 `_before_member_write` 把窗口撑开（停在"判完上限"与"写行"之间）：

    * **不加锁**（各自 check-then-act）⇒ 两条线程都读到 `used == limit - 1`、双双写进去
      ⇒ 规模 3 > 上限 2 ⇒ 红；
    * **`BEGIN IMMEDIATE`** ⇒ 第二条线程在 `BEGIN` 处等锁，拿到锁时已经看得见第一条的写
      ⇒ 它读到 `used == limit` ⇒ 拒。

    屏障带 1 秒超时：锁生效时第二条根本到不了注入点，屏障超时后第一条继续——**不会死锁**。
    """
    env.login(env.bob)
    ws_id = env.create("并发的区")
    conn = env.conn()
    try:
        appdb.config_set(conn, appdb.CONFIG_WORKSPACE_MAX_KEYS, 2)
        _seed_members(conn, ws_id, 1)                      # answer/1
        assert appdb.workspace_size(conn, ws_id) == 1
    finally:
        conn.close()
    store_id = appdb.store_id(env.store)
    barrier = threading.Barrier(2, timeout=1.0)

    def hook():
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass                                           # 另一条被锁挡住了：正常

    monkeypatch.setattr(appdb, "_before_member_write", hook)
    outcomes = []

    def worker(src_id: str) -> None:
        connection = env.conn()
        try:
            try:
                written = appdb.set_member(connection, ws_id, "answer", src_id,
                                           appdb.MEMBER_ADD, at_seq=7, store_head=7,
                                           store_id=store_id)
                connection.commit()
                outcomes.append(("added", written))
            except appdb.UsageError as exc:
                outcomes.append(("refused", "上限" in str(exc)))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(str(src),)) for src in (2, 3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads), "并发用例超时（锁/事务可能死锁）"

    assert sorted(outcomes) == [("added", True), ("refused", True)], outcomes
    conn = env.conn()
    try:
        assert appdb.workspace_size(conn, ws_id) == 2, "上限在并发下被越过"
    finally:
        conn.close()


# ---------------------------------------------------------------- 目标区的优先级


def test_the_current_workspace_is_the_default_target_and_unknown_ids_are_refused(env):
    """不给 `--workspace` ⇒ 用 `--select` 存下的当前区（spec §3.4 的第二档）。

    优先级与 `mm-query` / `mm-hybrid` 共用 `_effective_workspace`：覆盖 → 表里当前 principal
    那行 → 主工作区。红的样子：忽略当前区（写到主工作区或报"没有区"）⇒ 第一段红；
    把不存在的 `ws_id` 当成"反正会过滤成空" ⇒ 第二段 0 ⇒ 红（**拒绝与空集必须分得开**）。
    """
    env.login(env.bob)
    ws_id = env.create("当前区")
    assert env.workspace("--select", ws_id)[0] == 0

    code, out, err = env.add("answer", "1001")
    assert code == 0, (out, err)
    code, out, err = env.remove("answer", "1001")
    assert code == 0, (out, err)

    conn = env.conn()
    try:
        assert _member_rows(conn, ws_id) == [("answer", "1001", "remove", 7)]
    finally:
        conn.close()

    code, out, err = env.add("answer", "1002", "--workspace", "ws_deadbeef")
    assert code == 3, (code, out, err)
    assert "没有这个工作区" in err, err


# ---------------------------------------------------------------- 幂等


def test_repeating_the_same_add_writes_nothing(env):
    """同一 head 下最后一条 op 已是 `add` ⇒ **不写**（触发器看得见"写没写"）。

    红的样子：每次都 UPSERT ⇒ 行数虽然还是 1，但 `_writes_log` 里有一次 INSERT/UPDATE
    ⇒ 红。"只多一行"不够：它挡不住"每次命令都写一遍"的实现。
    """
    env.login(env.bob)
    ws_id = env.create("幂等的区")
    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0

    conn = env.conn()
    try:
        _watch_writes(conn, "member")
    finally:
        conn.close()

    code, out, err = env.add("answer", "1001", "--workspace", ws_id)
    assert code == 0, (code, out, err)
    assert "未写" in out, out

    conn = env.conn()
    try:
        assert _writes(conn) == [], "幂等的那一次不许写 member"
        assert len(_member_rows(conn, ws_id)) == 1
    finally:
        conn.close()


# ---------------------------------------------------------------- 幂等以外：「不写」的另外两档


def test_remove_of_a_non_member_writes_nothing(env):
    """`mm-ws-remove` 的两档「没有状态可改」：重复移出、移出一个从没加过的 key。

    两档都**不写**（`set_member` 返回 `False`）且退 0——它们不是错误，只是没有状态可改。
    红的样子：每次都 INSERT 一行 remove ⇒ `_writes_log` 非空；或者把「不是成员」写成
    错误（3）⇒ 第二段红（移出一个不在区里的 key 是幂等的，不是用法错误）。
    """
    env.login(env.bob)
    ws_id = env.create("没有状态可改的区")
    assert env.add("answer", "1001", "--workspace", ws_id)[0] == 0
    assert env.remove("answer", "1001", "--workspace", ws_id)[0] == 0

    conn = env.conn()
    try:
        _watch_writes(conn, "member")
    finally:
        conn.close()

    # ① 同一个 head 下再移出一次：最后一条 op 已是 remove
    code, out, err = env.remove("answer", "1001", "--workspace", ws_id)
    assert code == 0, (code, out, err)
    assert "未写" in out, out
    # ② 一个从没有过成员行的 key
    code, out, err = env.remove("answer", "1002", "--workspace", ws_id)
    assert code == 0, (code, out, err)
    assert "未写" in out, out

    conn = env.conn()
    try:
        assert _writes(conn) == [], "两档都不许写 member"
        assert _member_rows(conn, ws_id) == [("answer", "1001", "remove", 7)]
    finally:
        conn.close()


# ---------------------------------------------------------------- 门与前置状态


def test_unlogged_membership_commands_are_refused(env):
    """未登录 ⇒ **3**，文案指向 `mm-login`（前置状态：`app.db` 存在、已引导过账号）。"""
    for call in (env.add, env.remove):
        code, out, err = call("answer", "1001")
        assert code == 3, (call.__name__, code, out, err)
        assert "登录" in err or "mm-login" in err, (call.__name__, err)


def test_the_store_must_exist_before_anything_is_written(env):
    """已登录 + `--store` 目录**被移走** ⇒ **1**（D-52 ②），且**不建目录**、不写成员行。

    做法与 `test_workspace.py` 那条同一个前置状态：**删掉**那个目录而不是指向另一个
    路径——后者会先撞上"session 绑的 store 与当前不是同一个"（3），测的就不是这一格了。

    红的样子：不探 `--store` ⇒ `MultiModelStore.__init__` 先 `mkdir`，于是命令退 0
    并在盘上留一个空库（"库路径打错了"变成"新库"）。
    """
    env.login(env.bob)
    ws_id = env.create("前置状态的区")
    shutil.rmtree(env.store)

    for call in (env.add, env.remove):
        code, out, err = call("answer", "1001", "--workspace", ws_id)
        assert code == 1, (call.__name__, code, out, err)
        assert "store 不存在" in err, (call.__name__, err)
        assert not env.store.exists(), "路径不存在时不许顺手建一个空库"

    conn = env.conn()
    try:
        assert _member_rows(conn) == []
    finally:
        conn.close()
