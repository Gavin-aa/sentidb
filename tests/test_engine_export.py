"""子项目 1.5：`mm-snapshot` / `mm-stats` / `mm-config` 的行为判据。

## 为什么这三条要有独立的一份用例

它们补的是**入口**，不是能力：`snapshot()` / `edge_count()` 那一族读数 / `config_get`
与 `config_set` 早就实现好了，`cli.py` 里一条门面都没有 ⇒ 用户今天碰不到它们。
所以判据的重点**不是**"命令能跑"，而是三件在门面上才看得见的事：

* `mm-snapshot`：**顺序**（`--out` 的检查排在开库之前）、**四道关系闸**（防的是
  `--force` 把源库删掉）、**`--force` 的语义**（替换那个目录里的一切）、以及
  "在快照上再快照 ⇒ 1 而不是 traceback"；
* `mm-stats`：**两个数都要动**（删一条 ⇒ `n_deleted` 与 `vector_dead` 各 +1）、
  `--commits` 与 `mm-history` **逐行一致**、`--json` 与默认形态的**互斥纪律**、
  以及"空库上不多出一个文件"（采集器会懒建空段——`mm-info` 的 R3 同一个洞）；
* `mm-config`：**阈值真的生效**（第 3 次转申请 ⇒ 3 + 「配额不足」）、**仅 admin**、
  未知键/坏值/二选一的三个 3、以及"`--list` 只读、`--set` 写一行审计"。

## 快照的 `verify()` 为什么不要求 `ok`

引擎的 `snapshot()` **显式不拷** `idx-*.btree`（读路径允许没有索引、答案不变），
而 `verify()` 会把缺的索引逐条报成 `index:<列>` ⇒ 任何带索引的库，快照的
`verify().ok` **必然为假**。这不是缺陷，是 `snapshot()` docstring 写死的设计。
所以判据断的是两件更硬的事：① 缺口**只有** `index:*`（实体级缺口 0）；
② 缺口数 == 源库的索引数（少拷一个数据文件会变成实体级缺口，那条会红）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import PK_COLUMN, MultiModelStore
from sentidb.relational import loader

DIM = 8
ANSWERS = (1001, 1002, 1003, 1004)
HOME = "aa" * 16
FOLLOWED = "bb" * 16


# ---------------------------------------------------------------- 夹具


def _make_store(path: Path) -> Path:
    """一个**真的**多模型库（装载器 schema：`user` 有 `url_token`），`head` 已知。"""
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for src_id in ANSWERS:
        text = f"正文 {src_id}"
        store.put(EntityKey("answer", src_id),
                  row={"author_id": FOLLOWED, "question_id": 3001, "body_text": text,
                       "voteup_count": 500, "comment_count": 0, "created_at": src_id},
                  vector=[float(value) for value in model.embed([text])[0]])
    for user_id, token in ((HOME, "home-alice"), (FOLLOWED, "followed")):
        store.put_row(EntityKey("user", user_id),
                      {"url_token": token, "name": token, "headline": "",
                       "follower_count": 0, "answer_count": 1})
    store.put_edge("follow", HOME, FOLLOWED)
    store.close()
    return path


def _make_empty_store(path: Path) -> Path:
    """`head=0` 的**空库**：建好 schema / 提交点，一行都没有。"""
    store = loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))
    store.close()
    return path


def _make_one_commit_store(path: Path) -> Path:
    """`head=1` 的库：只有一笔提交（钉 `--commits` 的 `range(1, head + 1)`）。"""
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    text = "正文 1"
    store.put(EntityKey("answer", 1),
              row={"author_id": FOLLOWED, "question_id": 3001, "body_text": text,
                   "voteup_count": 1, "comment_count": 0, "created_at": 1},
              vector=[float(value) for value in model.embed([text])[0]])
    store.close()
    return path


def _files(path: Path) -> dict[str, tuple[int, int]]:
    """目录里每个**文件**的 `(size, mtime_ns)`：比"内容有没有被碰"更严的读数。"""
    return {entry.name: (entry.stat().st_size, entry.stat().st_mtime_ns)
            for entry in Path(path).iterdir() if entry.is_file()}


def _audit_rows(env: "Env") -> int:
    conn = appdb.connect(env.app_db)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
    finally:
        conn.close()


def _relational_rows(text: str) -> list[str]:
    """`mm-relational` 的**数据行**（表头之后、`#` 汇总之前）。"""
    rows: list[str] = []
    seen_header = False
    for line in text.splitlines():
        if line.startswith("#"):
            break
        if not seen_header:
            seen_header = True
            continue
        if line.strip():
            rows.append(line)
    return rows


class Env:
    """一个 `app.db`（alice=admin、bob=user）+ 一个 `head` 已知的语料库。"""

    def __init__(self, root: Path, app_db: Path, alice: int, bob: int,
                 store: Path, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.alice = alice
        self.bob = bob
        self.store = store
        self.cli = cli

    def login(self, principal_id: int, *, store: Path | None = None) -> None:
        """**真的**建一份凭据（身份规则是"恰好一个有效 session"）。"""
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        target = self.store if store is None else store
        appdb.write_session(self.app_db, principal_id, store=target)

    def snapshot(self, out: Path, *extra: str, store: Path | None = None):
        return self.cli("mm-snapshot", "--store",
                        str(self.store if store is None else store),
                        "--app-db", str(self.app_db), "--out", str(out), *extra)

    def stats(self, *extra: str):
        return self.cli("mm-stats", "--store", str(self.store),
                        "--app-db", str(self.app_db), *extra)

    def config(self, *extra: str):
        return self.cli("mm-config", "--app-db", str(self.app_db), *extra)

    def conn(self):
        return appdb.connect(self.app_db)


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
        connection.commit()
    finally:
        connection.close()
    store = _make_store(tmp_path / "store")
    return Env(root=tmp_path, app_db=app_db, alice=alice, bob=bob, store=store, cli=cli)


@pytest.fixture
def logged_in(env) -> Env:
    env.login(env.alice)
    return env


# ---------------------------------------------------------------- S：`mm-snapshot`


def test_s1_snapshot_reopens_with_the_same_structure(logged_in):
    """**S1**：快照是一份**完整可用**的数据副本（`verify().ok` 不可能为真，见下）。

    判据（可判定的形态，spec §6.7）：
    ① `head` / `next_seq` / 各 kind 活行 / 行内容 / 向量行数 与源库逐项相同；
    ② `verify().structural == ()`，且**所有** `gaps[].missing ⊆ {"index:*"}`
       —— 只许缺**派生索引**，不许缺行 / 向量 / 图（缺 `vector:*` 就是"只拷了行"）；
    ③ 每条实体的缺口**恰好**是 `verify()` 会查的那批索引（主键 + 声明的二级索引）；
    ④ **一个真实读操作**在快照上出结果：`mm-relational --kind answer --limit 3`
       rc=0、数据行与源库**逐行相同**（没索引 ⇒ 退化成扫描，答案不变）。

    ⚠️ **`verify().ok` 不能断**：引擎显式不拷 `idx-*.btree`，而 `SNAPSHOT.json` 强制
    `report` 禁写 ⇒ 在快照里 `rebuild_indexes()` 当场被拒，缺口**不可能**补上。
    红的样子：`snapshot()` 只拷 rows 不拷 vectors ⇒ `missing` 里出现 `vector:*` ⇒ ②红；
    拷漏一个数据文件 ⇒ 出现行级缺口 ⇒ ②红；`mm-relational` 读不出那 3 行 ⇒ ④红。
    """
    out = logged_in.root / "snap"
    code, stdout, stderr = logged_in.snapshot(out)
    assert code == 0, (stdout, stderr)
    assert f"# 快照完成：{out}" in stdout

    source = MultiModelStore(logged_in.store)
    snapshot = MultiModelStore(out)
    try:
        assert snapshot.head == source.head
        assert snapshot.next_seq == source.next_seq
        assert ({kind: snapshot.live_rows(kind) for kind in snapshot.kinds()}
                == {kind: source.live_rows(kind) for kind in source.kinds()})
        # 读路径的答案不变（索引是派生的：缺了它，答案照样对）
        for src_id in ANSWERS:
            key = EntityKey("answer", src_id)
            assert snapshot.get_row(key) == source.get_row(key)
        assert snapshot.vector_rows == source.vector_rows
        assert len(snapshot.vector_dead_records()) == len(source.vector_dead_records())

        report = snapshot.verify()
        indexes = sum(len(source.indexed_columns(kind)) for kind in source.kinds())
        assert indexes > 0, "夹具前提：这个库必须有索引，否则这条判据在空集合上恒真"
        # ② `structural` 为空（派生结构与事实来源对得上）——这一条**独立**于索引缺口：
        #    `structural` 里出现的东西不是"索引没拷"能解释的。
        assert report.structural == (), report.structural
        # ② 允许的缺口**只有** `index:<列>`：缺 `vector:*` / `row:*` 一律不许
        missing = {item for gap in report.gaps for item in gap.missing
                   if not item.startswith("index:")}
        assert missing == set(), f"快照缺的不是索引，而是实体级投影：{missing}"
        # ③ 每条实体的缺口**恰好**是 `verify()` 会查的那批索引（主键 + 声明的二级索引）：
        #    `indexed_columns()` **不含主键索引**（它无条件维护，不算"声明的二级索引"），
        #    而 `verify()` 查的是 `(PK_COLUMN,) + 声明的二级索引`——两处口径的差就是它。
        assert report.gaps, "夹具前提：索引没拷 ⇒ 必须报出 index:* 缺口"
        for gap in report.gaps:
            declared = {f"index:{column}" for column in
                        (PK_COLUMN,) + source.indexed_columns(gap.key.kind)}
            assert set(gap.missing) == declared, (gap.key, gap.missing, declared)
        # 源库自己是 ok 的（证明"不 ok"来自快照少索引，不是源库本来就坏）
        assert source.verify().ok
    finally:
        snapshot.close()
        source.close()

    # ④ 真实读：快照上跑 mm-relational，数据行与源库逐行相同。
    logged_in.login(logged_in.alice, store=out)
    snap_code, snap_out, snap_err = logged_in.cli(
        "mm-relational", "--store", str(out), "--app-db", str(logged_in.app_db),
        "--kind", "answer", "--limit", "3")
    logged_in.login(logged_in.alice)
    src_code, src_out, src_err = logged_in.cli(
        "mm-relational", "--store", str(logged_in.store),
        "--app-db", str(logged_in.app_db), "--kind", "answer", "--limit", "3")
    assert snap_code == 0, (snap_out, snap_err)
    assert src_code == 0, (src_out, src_err)
    assert len(_relational_rows(snap_out)) == 3, snap_out
    assert _relational_rows(snap_out) == _relational_rows(src_out)


def test_s2_the_snapshot_is_write_protected_by_its_marker(logged_in):
    """**S2**：`SNAPSHOT.json` 存在且含 `"opens_with": "report"`；缺省打开也禁写。

    红的样子：标记不落 ⇒ 按缺省 `recover="truncate"` 打开会 `_recover` 截到与活库
    **共享 inode** 的字节（`D-43` 的全部理由）。
    """
    out = logged_in.root / "snap"
    code, stdout, stderr = logged_in.snapshot(out)
    assert code == 0, (stdout, stderr)
    marker = json.loads((out / "SNAPSHOT.json").read_text(encoding="utf-8"))
    assert marker.get("opens_with") == "report"

    opened = MultiModelStore(out)                 # **不传** recover=
    try:
        assert opened.recover == "report"
        with pytest.raises(ValueError) as caught:
            opened.put_row(EntityKey("answer", 9999), {"body_text": "x"})
        assert "禁写" in str(caught.value)
    finally:
        opened.close()


def test_s3_a_non_empty_out_is_refused_and_touches_nothing(logged_in):
    """**S3**：`--out` 非空且没 `--force` ⇒ **3**；源库与目标**都零字节变动**。

    红的样子：不判空（让引擎抛）⇒ 退 1；先开库再判 ⇒ 源库 mtime 变；
    `--force` 被当成缺省 ⇒ 目标被清空。
    """
    out = logged_in.root / "snap"
    out.mkdir()
    (out / "junk.txt").write_text("junk", encoding="utf-8")
    source_before = _files(logged_in.store)
    target_before = _files(out)

    code, stdout, stderr = logged_in.snapshot(out)
    assert code == 3, (stdout, stderr)
    assert "--force" in stderr
    assert _files(logged_in.store) == source_before, "源库被碰了"
    assert _files(out) == target_before, "目标目录被改了"


def test_s4_the_target_guards(logged_in):
    """**S4/S5**：同一目录 / 源库祖先 / 源库内部 / 已存在的文件 ⇒ 各 **3**，源库完好。

    三个**路径闸**都带 `--force`：不带它时"非空"那道闸会**替**它们报 3（源库当然非空）
    ⇒ 判据在"闸没了"的实现下照样绿（恒真，第③种形态）。带 `--force` 时少一道闸就是
    **真的删源库**（同一目录 / 祖先）或**往源库里写快照**（内部）⇒ 才咬得住。

    红的样子：漏掉"祖先"那道闸 ⇒ `--force` 把源库整个删掉（数据全灭）；
    漏掉"文件"那道闸 ⇒ `mkdir` 的 `FileExistsError` 穿出 `main()`。
    """
    source_before = _files(logged_in.store)
    blocker = logged_in.root / "a-file"
    blocker.write_text("not a dir", encoding="utf-8")
    cases = [
        ("同一个目录", logged_in.store, ("--force",), "同一个目录"),
        ("源库的祖先", logged_in.root, ("--force",), "祖先"),
        ("源库内部", logged_in.store / "inner", ("--force",), "内部"),
        ("已存在的文件", blocker, (), "不是一个目录"),
    ]
    for label, target, extra, needle in cases:
        code, stdout, stderr = logged_in.snapshot(target, *extra)
        assert code == 3, (label, stdout, stderr)
        # 每一道闸都要说**自己**那句话：同一目录与"祖先/内部"在几何上是重叠的
        # （`a.is_relative_to(a)` 为真），只断退出码的话，同一目录那道闸删掉之后
        # 会被祖先闸接住 ⇒ 判据在错误实现下照样绿（第③种恒真形态）。
        assert needle in stderr, (label, needle, stderr)
        assert _files(logged_in.store) == source_before, label
    assert not (logged_in.store / "inner").exists(), "源库内部被建了目录"


def test_s6_force_replaces_everything_in_the_target(logged_in):
    """**S6**：`--force` + 非空目标 ⇒ **0**，目标是一份**新**快照（垃圾文件不残留）。

    红的样子：`--force` 不清空 ⇒ 引擎抛 1；清了但没重拷 ⇒ 重开读数与源库不同。
    """
    out = logged_in.root / "snap"
    out.mkdir()
    (out / "junk.txt").write_text("junk", encoding="utf-8")
    code, stdout, stderr = logged_in.snapshot(out, "--force")
    assert code == 0, (stdout, stderr)
    assert "# --force：已清空目标目录" in stdout
    assert not (out / "junk.txt").exists(), "旧文件残留在快照里"
    source = MultiModelStore(logged_in.store)
    snapshot = MultiModelStore(out)
    try:
        assert snapshot.head == source.head
        assert ({kind: snapshot.live_rows(kind) for kind in snapshot.kinds()}
                == {kind: source.live_rows(kind) for kind in source.kinds()})
    finally:
        snapshot.close()
        source.close()


def test_s7_snapshot_of_a_snapshot_is_a_data_state_error(logged_in):
    """**S7**：在快照上再快照 ⇒ **1**（不是 traceback、不是 3），快照零字节变动。

    红的样子：不接 `RuntimeError` ⇒ traceback（`main()` 只接 `ValueError` 族）；
    吞成 0 ⇒ 假成功。
    """
    first = logged_in.root / "snap"
    code, stdout, stderr = logged_in.snapshot(first)
    assert code == 0, (stdout, stderr)
    before = _files(first)
    # 登录要绑到**这个**快照上：`mm-*` 的 session 校验"一个 app.db 只服务一个库"。
    logged_in.login(logged_in.alice, store=first)
    code, stdout, stderr = logged_in.snapshot(
        logged_in.root / "snap2", store=first)
    assert code == 1, (stdout, stderr)
    assert "目录锁" in stderr
    # **handler 自己的贡献**是那句"下一步"：`main()` 的兜底元组里本来就有
    # `RuntimeError`（映射成 1），所以只断"1 + 目录锁"的话，删掉 handler 里那个
    # `except RuntimeError` 照样绿（第③种恒真形态）——必须断它补的那一句。
    assert "下一步" in stderr, f"快照上再快照的消息要给出下一步：{stderr}"
    assert "文件系统复制" in stderr, stderr
    assert "Traceback" not in stderr
    assert _files(first) == before


def test_s8_out_is_checked_before_the_store_is_opened(logged_in):
    """**S8**：顺序判据——`--out` 非空 ⇒ 3 必须排在"store 不存在"的 1 之前。

    夹具：登录时把 session 绑到一个**不存在**的路径（`write_session` 只哈希路径，
    不要求它存在）。若 `--out` 的判空排在开库之后，报的会是 `_require_store_dir`
    那条 1，而用户真正要做的是"换个空目录或加 `--force`"。

    红的样子：顺序反了 ⇒ 退 1 且消息是"store 不存在"。**这条判据取的值（3 + 「--force」）
    在两种实现下不同**，所以不是恒真。
    """
    missing = logged_in.root / "no-such-store"
    logged_in.login(logged_in.alice, store=missing)
    out = logged_in.root / "snap"
    out.mkdir()
    (out / "junk.txt").write_text("junk", encoding="utf-8")
    code, stdout, stderr = logged_in.snapshot(out, store=missing)
    assert code == 3, (stdout, stderr)
    assert "--force" in stderr
    assert "store 不存在" not in stderr

    # 两条**分开**的证据（原来把两件事混成了一个信号）：
    #   ① **库目录零字节改动** —— 备份对源库是只读的（`_files`：每个文件的 size + mtime_ns）；
    #   ② **治理侧留一行审计**（T-19）—— 谁在什么时候把库备份到哪，查得到。
    # `app.db` **不在库目录里**：它是治理记录，不是库内容，所以两件事可以同时成立。
    # 顺序承重：先比文件状态、再开库读 head —— `MultiModelStore(...)` 自己会写 LOCK。
    # `LOCK` **不比 mtime**：它是锁持有者记录，**任何**开库（含这次备份）都会重写它；
    # 它是协议状态，不是库内容。库内容的每一个文件（行段 / 提交点 / 版本账 / 索引 /
    # 向量）都逐个比 `(size, mtime_ns)`。
    def _content_files(path):
        return {name: state for name, state in _files(path).items() if name != "LOCK"}

    logged_in.login(logged_in.alice)
    # head **跑之前**读一次，显式关掉句柄（`MultiModelStore` 的锁在 close 时才还；
    # 留着一个未关的对象再开一次会撞上自己的 LOCK）。
    probe = MultiModelStore(logged_in.store)
    try:
        head_before = probe.head
    finally:
        probe.close()
    files_before = _content_files(logged_in.store)
    audit_before = _audit_rows(logged_in)
    code, stdout, stderr = logged_in.snapshot(logged_in.root / "snap3")
    assert code == 0, (stdout, stderr)
    assert _content_files(logged_in.store) == files_before, \
        "库内容的每一个文件都必须零字节改动（备份是只读的；只有 LOCK 的持有者记录会重写）"
    probe = MultiModelStore(logged_in.store)
    try:
        head_after = probe.head
    finally:
        probe.close()
    assert head_after == head_before
    assert _audit_rows(logged_in) == audit_before + 1, "治理侧要留一行审计（T-19）"
    connection = appdb.connect(logged_in.app_db)
    try:
        row = connection.execute(
            "SELECT who, cmd FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        connection.close()
    assert (str(row["who"]), str(row["cmd"])) == ("alice", "mm-snapshot"), dict(row)


def test_s9_the_snapshot_says_it_is_another_library_identity(logged_in):
    """**S9**：输出说清"快照是**另一个库身份**"（`store_id` 按绝对路径算）。

    `app.db` 的 session 绑的是 `store_id`，而快照换了路径就换了身份 ⇒ 拿同一个
    `app.db` 去开快照，用户看到的是一段讲 session 绑定的长错误。所以输出必须给出
    **快照自己的** `store_id` 与两条出路（放回原路径 / 配一个新 `app.db`）。

    红的样子：把**源库的** `store_id` 说成快照的（拿 `source_key` 顶 `target_key`）
    ⇒ 第一段红；不打印"用它"那句提示 ⇒ 第二段红。
    """
    out = logged_in.root / "snap"
    code, stdout, stderr = logged_in.snapshot(out)
    assert code == 0, (stdout, stderr)
    snapshot_id = appdb.store_id(out)
    source_id = appdb.store_id(logged_in.store)
    assert snapshot_id != source_id, "夹具前提：store_id 按路径算 ⇒ 两个目录必然不同"
    lines = [line for line in stdout.splitlines() if line.startswith("# 快照 store_id：")]
    assert len(lines) == 1, stdout
    # 「快照 store_id：」那一段的**值**必须是快照自己的；后半句会带源库的 id 作对照，
    # 所以只断括号之前那一段（拿源库 id 顶上去 ⇒ 这里红）。
    value_part = lines[0].split("（与源库的", 1)[0]
    assert snapshot_id in value_part, lines[0]
    assert source_id not in value_part, f"把源库的 store_id 说成了快照的：{lines[0]}"
    # 两条出路：放回原路径 / 配一个新 app.db
    assert "放回 --store 的原路径" in stdout, stdout
    assert "app.db" in stdout and "mm-login" in stdout, stdout
    # 派生索引那条已知限制也要说出来（否则"快照慢"会被读成"快照坏了"）
    assert "派生索引" in stdout and "退化成扫描" in stdout, stdout


# ---------------------------------------------------------------- T：`mm-stats`


def _cells(line: str) -> list[str]:
    """表格的一行 → 各格（`_table` 用**两格以上**空白分列）。"""
    return re.split(r"\s{2,}", line.strip())


def _histogram_section(out: str) -> str:
    """默认形态里「列直方图」那一段。

    `--kind` 的判据**只能**在这一段上成立：上面的"活行 user：2"本来就该含 `user`
    （那是全库读数，不随 `--kind` 裁）。
    """
    assert "列直方图" in out, out
    return out.split("列直方图", 1)[1]


def test_t1_deleting_one_entity_moves_both_numbers(logged_in):
    """**T1**：删 1 条 ⇒ `n_deleted` **+1** 且 `vector_dead` **+1**（两个数都要动）。

    红的样子：死行数写死 0（或拿 `vector_rows` 冒充）⇒ 只有 `n_deleted` 动；
    `n_deleted` 用 `n_live` 反推错了 ⇒ 只有 `vector_dead` 动。两个都断才咬得住。
    """
    code, out, err = logged_in.stats("--json")
    assert code == 0, (out, err)
    before = json.loads(out)
    store = MultiModelStore(logged_in.store)
    try:
        store.delete_many([EntityKey("answer", 1001)])
    finally:
        store.close()
    code, out, err = logged_in.stats("--json")
    assert code == 0, (out, err)
    after = json.loads(out)
    assert after["statistics"]["n_deleted"] == before["statistics"]["n_deleted"] + 1
    assert after["vector_dead"] == before["vector_dead"] + 1
    assert after["statistics"]["n_live"] == before["statistics"]["n_live"] - 1
    assert after["vector_rows"] == before["vector_rows"], "死行不该让向量总行数变少"


def test_t2_kind_filters_only_the_histograms(logged_in):
    """**T2**：`--kind answer` ⇒ 列直方图只有 `answer`；未知 kind ⇒ 3 + 列出 kind。

    红的样子：过滤失效 ⇒ `user` 的行混进来；未知 kind 当"全部" ⇒ 0 而不是 3。
    """
    code, out, err = logged_in.stats()
    assert code == 0, (out, err)
    section = _histogram_section(out)
    assert "answer" in section and "user" in section, "夹具前提：两类都要有列直方图"

    code, out, err = logged_in.stats("--kind", "answer")
    assert code == 0, (out, err)
    section = _histogram_section(out)
    assert "answer" in section
    assert "user" not in section, f"--kind answer 里混进了别的 kind：{section}"

    code, out, err = logged_in.stats("--kind", "nosuchkind")
    assert code == 3, (out, err)
    assert "answer" in err, f"未知 kind 的消息要列出这个库有的是哪些：{err}"


def test_t3_commits_agree_with_mm_history_row_by_row(logged_in):
    """**T3**：`--commits` 的 `seq → 入库时间` 与 `mm-history` 的「入库时间」列逐行一致。

    红的样子：用裸 epoch 或另一个时区 ⇒ 与 `mm-history` 逐字不同。
    """
    code, history, err = logged_in.cli(
        "mm-history", "answer", "1001", "--store", str(logged_in.store),
        "--app-db", str(logged_in.app_db))
    assert code == 0, (history, err)
    code, out, err = logged_in.stats("--commits")
    assert code == 0, (out, err)

    lines = out.splitlines()
    header = "# 提交时间（seq → 入库时间；与 `mm-history` 的「入库时间」列同一格式）"
    start = lines.index(header)
    table = lines[start + 1:]
    assert _cells(table[0]) == ["seq", "入库时间"], table[:2]
    mapping: dict[int, str] = {}
    for line in table[1:]:
        if line.startswith("#"):
            break
        cells = _cells(line)
        mapping[int(cells[0])] = cells[1]
    assert mapping, f"--commits 一行都没打：{out}"

    history_lines = [line for line in history.splitlines() if line.strip()]
    index = next(i for i, line in enumerate(history_lines) if "入库时间" in line)
    columns = _cells(history_lines[index])
    time_column = columns.index("入库时间")
    seq_column = columns.index("seq")
    compared = 0
    for line in history_lines[index + 1:]:
        if line.startswith("#"):
            break
        cells = _cells(line)
        seq = int(cells[seq_column])
        assert mapping[seq] == cells[time_column], (seq, mapping[seq], cells[time_column])
        compared += 1
    assert compared >= 1, "夹具前提：mm-history 至少要有一版"


def test_t4_json_and_default_forms_are_mutually_exclusive(logged_in):
    """**T4**：`--json` 整份可 `json.loads` 且键齐全；默认形态**没有** JSON 行。

    红的样子：默认形态附一行 JSON（`mm-history` 栽过，`D-67`）；`--json` 混表格。
    """
    code, out, err = logged_in.stats("--json")
    assert code == 0, (out, err)
    payload = json.loads(out)                    # 整份 stdout，不是最后一行
    assert set(payload) == {
        "store", "store_id", "head", "next_seq", "kinds", "indexes", "edges",
        "relation", "nodes", "vector_rows", "vector_live", "vector_dead",
        "version_index_size", "orphan_tail_bytes", "temporality_gaps", "commits",
        "statistics",
    }, sorted(payload)
    assert set(payload["statistics"]) == {
        "n_docs", "n_live", "n_deleted", "sources", "columns"}

    code, out, err = logged_in.stats()
    assert code == 0, (out, err)
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)
    assert not [line for line in out.splitlines() if line.strip().startswith("{")], \
        "默认形态里混进了 JSON 行"


def test_t5_an_empty_library_is_all_zeros_and_creates_no_file(logged_in):
    """**T5**：空库 ⇒ 0 + 各数 0、不报错，**且盘上不多出任何文件**。

    红的样子：统计采集走**可写**句柄 ⇒ 采集器懒建 6 个 0 字节 `<kind>.rows`
    （`mm-info` 的 R3 同一个洞）。比的是**文件名集合**，不是 `(size, mtime_ns)`：
    正常开库会重写 `LOCK` 的持有者记录（那是既有行为，不是本命令的副作用）。
    """
    empty = _make_empty_store(logged_in.root / "empty")
    logged_in.login(logged_in.alice, store=empty)
    before = sorted(entry.name for entry in empty.iterdir())
    code, out, err = logged_in.cli("mm-stats", "--store", str(empty),
                                   "--app-db", str(logged_in.app_db))
    assert code == 0, (out, err)
    assert "head：0" in out
    assert "向量行：0（活 0 · 死 0）" in out
    assert "列直方图（0 列）" in out
    assert "时态差异：无" in out
    assert sorted(entry.name for entry in empty.iterdir()) == before, \
        "只读命令在空库上建了文件（采集器会懒建空段）"


def test_t6_the_readings_agree_with_the_engine(logged_in):
    """**T6**：九个读数与**同一进程直接调引擎**逐项相同（抄错方法会在这里红）。"""
    code, out, err = logged_in.stats("--json")
    assert code == 0, (out, err)
    payload = json.loads(out)
    store = MultiModelStore(logged_in.store)
    try:
        assert payload["head"] == store.head
        assert payload["next_seq"] == store.next_seq
        assert payload["kinds"] == {kind: store.live_rows(kind)
                                    for kind in store.kinds()}
        assert payload["edges"] == store.edge_count()
        assert payload["nodes"] == store.node_count()
        assert payload["vector_rows"] == store.vector_rows
        assert payload["vector_dead"] == len(store.vector_dead_records())
        assert payload["version_index_size"] == store.version_index_size()
        assert payload["orphan_tail_bytes"] == store.orphan_tail_bytes()
        assert payload["temporality_gaps"] == list(store.temporality_gaps())
        assert payload["indexes"] == sum(len(store.indexed_columns(kind))
                                         for kind in store.kinds())
    finally:
        store.close()


def test_t7_the_commit_table_has_one_row_per_commit(logged_in):
    """**T7**：`head=1` ⇒ 恰好 1 行；`head=0` ⇒ 「暂无提交」（钉 `range(1, head + 1)`）。

    红的样子：`range(1, head)` 的 off-by-one ⇒ `head=1` 打出空表。
    """
    one = _make_one_commit_store(logged_in.root / "one")
    logged_in.login(logged_in.alice, store=one)
    code, out, err = logged_in.cli("mm-stats", "--store", str(one), "--commits",
                                   "--app-db", str(logged_in.app_db))
    assert code == 0, (out, err)
    rows = [line for line in out.splitlines()
            if re.match(r"^\d+\s{2,}\d{4}-\d{2}-\d{2}T", line)]
    assert len(rows) == 1, f"head=1 应当恰好一行提交时间：{out}"
    assert rows[0].startswith("1  "), rows[0]

    empty = _make_empty_store(logged_in.root / "empty")
    logged_in.login(logged_in.alice, store=empty)
    code, out, err = logged_in.cli("mm-stats", "--store", str(empty), "--commits",
                                   "--app-db", str(logged_in.app_db))
    assert code == 0, (out, err)
    assert "# 暂无提交（head=0）" in out


def test_t8_json_is_byte_identical_across_runs(logged_in):
    """**T8**：`--json` 两次逐字节相同（把墙钟 `analyzed_at` 打进去就会红）。"""
    code, first, err = logged_in.stats("--json")
    assert code == 0, (first, err)
    code, second, err = logged_in.stats("--json")
    assert code == 0, (second, err)
    assert first == second


# ---------------------------------------------------------------- C：`mm-config`


def _workspace(logged_in, name: str = "配额区") -> str:
    """建一个区并返回 `ws_id`（`mm-ws-add` 的转申请要一个 owner 自己的区）。"""
    code, out, err = logged_in.cli("mm-workspace", "--store", str(logged_in.store),
                                   "--app-db", str(logged_in.app_db), "--create", name)
    assert code == 0, (out, err)
    found = re.search(r"ws_[0-9a-f]{8}", out)
    assert found is not None, out
    return found.group(0)


def _ws_add(logged_in, src_id: int, ws_id: str):
    return logged_in.cli("mm-ws-add", "answer", str(src_id), "--workspace", ws_id,
                         "--store", str(logged_in.store),
                         "--app-db", str(logged_in.app_db))


def test_c1_a_changed_threshold_takes_effect_immediately(logged_in):
    """**C1**：`--set quota.cmd.per_day 2` ⇒ 第 3 次转申请 **3 + 「配额不足」**；改回 500 ⇒ 恢复。

    红的样子：阈值写死 / 不真写进 `config` / 读了缓存 ⇒ 第 3 次仍然 0。
    （三个**不同**的 key：同一个 key 第二次申请走幂等分支、不扣配额——那是既有契约。）
    """
    ws_id = _workspace(logged_in)
    code, out, err = logged_in.config("--set", "quota.cmd.per_day", "2")
    assert code == 0, (out, err)
    assert _ws_add(logged_in, 9001, ws_id)[0] == 0
    assert _ws_add(logged_in, 9002, ws_id)[0] == 0
    code, out, err = _ws_add(logged_in, 9003, ws_id)
    assert code == 3, (out, err)
    assert "配额不足" in err, err

    code, out, err = logged_in.config("--set", "quota.cmd.per_day", "500")
    assert code == 0, (out, err)
    code, out, err = _ws_add(logged_in, 9004, ws_id)
    assert code == 0, (out, err)


def test_c2_both_modes_are_admin_only(logged_in):
    """**C2**：非 admin 跑 `--list` / `--set` ⇒ 各 **3** + 消息含「权限」。

    红的样子：漏 admin 门 ⇒ 普通用户能改自己的配额（0）。
    """
    logged_in.login(logged_in.bob)
    code, out, err = logged_in.config("--list")
    assert code == 3, (out, err)
    assert "权限" in err, err
    code, out, err = logged_in.config("--set", "quota.cmd.per_day", "1")
    assert code == 3, (out, err)
    assert "权限" in err, err
    # 值一个字都没被改（拒绝发生在写之前）
    conn = logged_in.conn()
    try:
        assert appdb.config_get(conn, "quota.cmd.per_day") == "500"
    finally:
        conn.close()


def test_c3_an_unknown_key_lists_the_five_available_ones(logged_in):
    """**C3**：未知键 ⇒ **3** + 消息里逐个点名 5 个可用键。"""
    code, out, err = logged_in.config("--set", "quota.cmd.total", "1")
    assert code == 3, (out, err)
    for key in appdb.CONFIG_DEFAULTS:
        assert key in err, f"拒绝消息没点名可用键 {key}：{err}"


def test_c4_a_non_integer_or_out_of_range_value_is_refused(logged_in):
    """**C4**：`abc` / `1.5` / 空串 / 负数 / `2**63` ⇒ 各 **3**，且 `config` 一个字没改。"""
    for raw in ("abc", "1.5", "", "-1", str(2 ** 63)):
        code, out, err = logged_in.config("--set", "quota.cmd.per_day", raw)
        assert code == 3, (raw, out, err)
    conn = logged_in.conn()
    try:
        assert appdb.config_get(conn, "quota.cmd.per_day") == "500"
    finally:
        conn.close()


def test_c5_list_shows_exactly_the_five_keys_in_declaration_order(logged_in):
    """**C5**：`--list` 的键与 `CONFIG_DEFAULTS` **完全一致**（不多不少、按声明序）。"""
    code, out, err = logged_in.config("--list")
    assert code == 0, (out, err)
    listed = [line.split("  ")[0].strip()
              for line in out.splitlines() if line.strip() and not line.startswith("#")]
    assert listed == list(appdb.CONFIG_DEFAULTS), (listed, list(appdb.CONFIG_DEFAULTS))


def test_c6_exactly_one_mode(logged_in):
    """**C6**：`--list` 与 `--set` 都不给 / 都给 ⇒ 各 **3**。

    顺序承重：**先断"都给"**。先断"都不给"的话，少了那道闸的实现会掉进
    `key, raw = args.set` ⇒ `TypeError` 穿出 `main()`（崩杀：用例还没走到
    `code == 3` 就红了），而崩杀分不清"判据咬住了"还是"变异体自己坏了"。
    先断"都给" ⇒ 少了那道闸就是**退 0**（真的做了 --list）⇒ 语义杀。
    """
    code, out, err = logged_in.config("--list", "--set", "quota.cmd.per_day", "3")
    assert code == 3, (out, err)
    code, out, err = logged_in.config()
    assert code == 3, (out, err)


def test_c7_set_writes_one_audit_row_and_list_writes_none(logged_in):
    """**C7**：`--set` 写**恰好一行**审计（cmd + note 记旧→新）；`--list` 不写。

    红的样子：不写 ⇒ 阈值被谁改过永远查不到；`--list` 也写 ⇒ 读命令写审计（`D-59 ⑧`）。
    """
    before = _audit_rows(logged_in)
    code, out, err = logged_in.config("--list")
    assert code == 0, (out, err)
    assert _audit_rows(logged_in) == before, "--list 是读命令，不该写审计"

    code, out, err = logged_in.config("--set", "quota.cmd.per_day", "7")
    assert code == 0, (out, err)
    assert _audit_rows(logged_in) == before + 1
    conn = logged_in.conn()
    try:
        row = conn.execute("SELECT cmd, note FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    assert row["cmd"] == "mm-config --set"
    assert "quota.cmd.per_day" in row["note"]
    assert "500" in row["note"] and "7" in row["note"], row["note"]
