"""`mm-import` 的判据（spec `docs/superpowers/specs/migration/01-import.md` §6 的 I-1..I-8）。

## 夹具三份，各钉一件事

1. **`tests/fixtures/zhihu/` 的 6 份真实录制**（逐字节，出处见那份 README）——
   本文件按录制名把它们摆成装载器认得的文件名（`<id>__<任务>_p<页>.json`）。
   `data/` 在 `.gitignore` 里 ⇒ 干净副本里只有这 6 份，主判据就在它们上面跑。
2. **三份手写录制**（`990001..990003` + 两页列表/评论）：钉真库的三种难点（`D-84`）——
   **正文多行**、**含 `--`**、**含空值**（空正文 ⇒ 无向量行；空标题 ⇒ 无向量行），
   外加**规则 1**（同一条回答的列表版更长时胜出）。形状照真实录制写，内容是为难点写的。
3. **`tests/fixtures/jsonl/` 的两份行契约现场**：`mixed.jsonl`（四种 kind，覆盖多行 /
   `--` / 空值 / 不必填的列填 null）与 `extra_key.jsonl`（多一个 schema 里没有的键）。

## 每条判据都成对

"绿"必须能指出"哪一行改坏了它会红"（spec §6 每条的「红的样子」），所以每条都带一个
**可观察的对照**：I-2 与直调装载器对拍、I-3 对拍文件哈希、I-4 带正控制（同一 argv 不注入
时 rc=0）、I-8 带"换成另一个模型名打开必须被拒"。只断"rc=0"的写法一律不算数。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from sentidb import appdb
from sentidb import cli as cli_module
from sentidb import mmcmd
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.mmcmd import imports as mm_import
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader
from sentidb.storage.segment_kind import Busy

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ZHIHU = HERE / "fixtures" / "zhihu"
JSONL_FIXTURES = HERE / "fixtures" / "jsonl"
#: 本机那份 7 万份真录制（`data/` 被 gitignore ⇒ 干净副本里没有 ⇒ 这条用例跳过）。
REAL_RAW = ROOT / "data" / "crawl" / "raw"

#: 真实录制 → 装载器认得的文件名（`loader._glob` 的后缀契约）。
#: 前四份是**逐字节复制**；后两份是"从真分页响应里摘出的 `data[0]`"（见那份 README），
#: 所以这里按 README 的摘取方式重新包一层 `{"data": [...]}`。
COPIED_RECORDINGS = {
    "user_000694b0d4a28fb13c524b5e1ce3d1a0.json":
        "000694b0d4a28fb13c524b5e1ce3d1a0__profile_p0.json",
    "answer_1000002183.json": "1000002183__answer_detail_p0.json",
    "answers_page_e797111a.json":
        "e797111a63f412f877312a1be449c0da__answers_p0.json",
    "error_1956868547574734960.json": "1956868547574734960__answer_detail_p0.json",
}
PAGE_RECORDINGS = {
    "article_2082414616102098911.json":
        "d860be5f2341068337e4fd21cd74aae3__articles_p0.json",
    "pin_1377028186048524288.json":
        "855c2e5da452cdf7f79b5dc5e97150ee__pins_p0.json",
}
#: 真实录制里出现过的两个作者 id（用作手写录制的作者：不凭空编一个 hex）。
REAL_AUTHOR = "3616f8081722e3a9d6278392df1789a6"
REAL_OWNER = "000694b0d4a28fb13c524b5e1ce3d1a0"
JSONL_MIXED = JSONL_FIXTURES / "mixed.jsonl"
JSONL_EXTRA_KEY = JSONL_FIXTURES / "extra_key.jsonl"


# ---------------------------------------------------------------- 夹具与小工具


def _raw(path: Path) -> Path:
    """一份小 `raw/`：6 份真实录制 + 5 份手写录制（难点 + 规则 1 + 一条边 + 一条评论）。"""
    path.mkdir(parents=True, exist_ok=True)
    for source, name in COPIED_RECORDINGS.items():
        shutil.copyfile(ZHIHU / source, path / name)
    for source, name in PAGE_RECORDINGS.items():
        item = json.loads((ZHIHU / source).read_text(encoding="utf-8"))
        (path / name).write_text(json.dumps({"data": [item]}, ensure_ascii=False),
                                 encoding="utf-8")
    # ① 正文**多行** + 含 `--`：`html_to_text` 按块级标签转换行，第二行以 `--` 开头。
    (path / "990001__answer_detail_p0.json").write_text(json.dumps({
        "id": 990001,
        "content": "<p>第一行</p><p>-- 分隔符后面还有第二行</p><p></p>",
        "created_time": 1, "updated_time": 2, "voteup_count": 0, "comment_count": 0,
        "question": {"id": 42, "title": "带 -- 和多行的题", "created": 10,
                     "updated_time": 20},
        "author": {"id": REAL_OWNER, "name": "球球"},
    }, ensure_ascii=False), encoding="utf-8")
    # ② **空值**：正文空 ⇒ 这条实体不欠向量行（裁定① 的装载路径），标题空同理。
    (path / "990002__answer_detail_p0.json").write_text(json.dumps({
        "id": 990002, "content": "", "created_time": 3, "updated_time": 4,
        "question": {"id": 43, "title": ""}, "author": {"id": REAL_OWNER},
    }, ensure_ascii=False), encoding="utf-8")
    # ③ 规则 1 的现场：同一条回答，列表版（990003 在 owner 的 answers 页里）更长 ⇒ 它胜出。
    (path / "990003__answer_detail_p0.json").write_text(json.dumps({
        "id": 990003, "content": "<p>短</p>", "created_time": 5, "updated_time": 6,
        "question": {"id": 44, "title": "规则 1 的题"}, "author": {"id": REAL_AUTHOR},
    }, ensure_ascii=False), encoding="utf-8")
    (path / f"{REAL_AUTHOR}__answers_p0.json").write_text(json.dumps({
        "data": [{"id": 990003, "content": "<p>列表版更长</p><p>-- 第二行</p>"}],
    }, ensure_ascii=False), encoding="utf-8")
    # ④ 一条关注边（`边数`/`--seal` 才有东西读数）。
    (path / f"{REAL_OWNER}__followees_p0.json").write_text(json.dumps({
        "data": [{"id": REAL_AUTHOR, "url_token": "1348675749", "name": "白笑痴",
                  "headline": ""}],
    }, ensure_ascii=False), encoding="utf-8")
    # ⑤ 一条评论（正文多行 + 含 `--`）：评论也是"六种实体"之一，夹具里不能恒 0。
    (path / "1000002183__answer_comments_p0.json").write_text(json.dumps({
        "data": [{"id": "7770001", "content": "<p>评论第一行</p><p>-- 第二行</p>",
                  "like_count": 0, "dislike_count": 0, "created_time": 1580897800,
                  "child_comment_count": 0, "is_author": False,
                  "author": {"id": REAL_AUTHOR, "name": "白笑痴",
                             "url_token": "1348675749"}}],
    }, ensure_ascii=False), encoding="utf-8")
    return path


def _login(root: Path, store: Path) -> Path:
    """引导一个 admin 并把 session 绑到 `store`（**真走 appdb**，不打字、不污染输出）。

    `mm-*` 一律要求登录（`_require_mm_login`），`mm-import` 也不例外。这里**不用**
    `mm-login`：它要求 `--store` 是一个**已存在的目录**，而 `mm-import` 的库目录
    正是"要建的那个"——建库前它还不存在。
    """
    app_db = root / "auth" / "app.db"
    app_db.parent.mkdir(parents=True, exist_ok=True)
    if app_db.is_file():
        connection = appdb.connect(app_db)
        try:
            row = connection.execute(
                "SELECT id FROM principal WHERE name = ?", ("alice",)).fetchone()
            principal_id = int(row[0])
        finally:
            connection.close()
    else:
        principal_id = appdb.bootstrap_admin(app_db, "alice", "pw")
    appdb.write_session(app_db, principal_id, store=store)
    return app_db


@pytest.fixture
def run(capsys):
    """`run(*argv) -> (rc, stdout, stderr)`（走 `cli.main`，与用户敲的那条路相同）。"""
    def _run(*argv: object) -> tuple[int, str, str]:
        code = cli_module.main([str(item) for item in argv])
        captured = capsys.readouterr()
        return code, captured.out, captured.err
    return _run


def _snapshot(path: Path) -> SimpleNamespace:
    """一个库的**全部可比读数**（判据 I-2 的对照物；两边用同一个读法，比才诚实）。

    `rows` 的键是 `str(src_id)`：`EntityKey` 把 bigint 类的身份归一成 `int`、`user` 的
    十六进制归一成 `str`（两种都是引擎的口径）。这里统一成字符串，好让比对与取值
    不因为"1 与 '1'"而假红——归一化对**两边**做，所以它不会掩盖任何差异。
    """
    store = MultiModelStore(path)
    try:
        kinds = store.kinds()
        rows: dict[str, dict[str, dict]] = {}
        vectors: dict[tuple[str, str], list | None] = {}
        for kind in kinds:
            rows[kind] = {}
            for key, row in store.all_rows(kind):
                src_id = str(key.src_id)
                rows[kind][src_id] = row
                # `user` 不可向量化：问它要向量是引擎自己拒绝的（`has_vector` 是那份声明）
                if key.has_vector:
                    vectors[(kind, src_id)] = store.get_vector(key)
        return SimpleNamespace(
            kinds=kinds,
            columns={kind: store.columns_of(kind) for kind in kinds},
            vector_text=dict(store.vector_text),
            rows=rows,
            vectors=vectors,
            contents=loader.contents_rows(store),
            edges=store.edge_count("follow"),
            edge_relations=store.edge_relations(),
            head=int(store.head),
            next_seq=int(store.next_seq),
            vector_rows=int(store.vector_rows),
            embedding_recorded=store.embedding_recorded,
        )
    finally:
        store.close()


def _direct(path: Path, raw: Path, *, seal: bool = False) -> SimpleNamespace:
    """**直接用 Python 调装载器**建一个库（判据 I-2 的"同源"那一半）。"""
    model = HashingEmbedding(dim=cli_module.HASH_DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    try:
        counts = loader.load_all_multimodel(store, raw, embedding=model, seal=seal)
    finally:
        store.close()
    return SimpleNamespace(counts=counts, path=path)


def _tree(path: Path) -> list[tuple[str, int, str]]:
    """目录下每个文件的 `(相对路径, 字节数, sha256)`——"一个字节都没动"的读数。"""
    return sorted(
        (child.relative_to(path).as_posix(), child.stat().st_size,
         hashlib.sha256(child.read_bytes()).hexdigest())
        for child in path.rglob("*") if child.is_file())


def _json(out: str) -> dict:
    """`--json` 的输出必须**整份**可解析（不许混表格、不许混说明行）。"""
    return json.loads(out)


# ---------------------------------------------------------------- 注册（静默失败那条路）


def test_the_module_registers_mm_import_without_being_swallowed():
    """`register_all()` 会**静默跳过**坏掉的模块（只记进 `FAILED`）⇒ 这里必须显式断。

    红的样子：`register()` 里抛异常（例如 `cli._APP_DB_HELP` 改名）⇒ 命令消失而
    "CLI 起不来"这件事一条都不报。
    """
    parser = cli_module._build_parser()
    subs = next(action for action in parser._actions
                if isinstance(action, argparse._SubParsersAction))
    assert "imports" not in mmcmd.FAILED, mmcmd.FAILED
    assert "mm-import" in subs.choices


# ---------------------------------------------------------------- I-1 建库成功


def test_i1_raw_import_matches_the_loader_counts_item_by_item(tmp_path, run):
    """**I-1**：raw 夹具 ⇒ rc=0，六种实体行数与 `load_all_multimodel` 的返回值逐项相等。

    红的样子：CLI 里另数一遍（例如用 `rows_in()` 代替 `all_rows()`）⇒ 某项不等。
    """
    raw = _raw(tmp_path / "raw")
    baseline = _direct(tmp_path / "direct", raw)
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)

    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db, "--json")
    assert code == 0, err
    payload = _json(out)

    for table in mm_import.ROW_TABLES:
        assert payload["rows"][table] == baseline.counts[table], table
        assert payload["rows"][table] > 0, f"{table} 是 0：这份夹具没有覆盖到它"
    assert payload["follows"] == baseline.counts["follows"] == 1
    assert payload["contents"] == baseline.counts["contents"]
    snapshot = _snapshot(store)
    assert payload["head"] == snapshot.head
    assert payload["vector_rows"] == snapshot.vector_rows
    # `--from-raw` 的返回值里那两个"装载过程"读数：这里是它的现场（规则 1 被走到过）
    assert baseline.counts["answers_from_list"] == 1


def test_i1b_a_real_crawl_subdirectory_imports_cleanly(tmp_path, run):
    """真库尺度的一个小目录：本机 `data/crawl/raw/` 里**同一个作者**的那几份录制。

    `data/` 是 gitignore 的 ⇒ 干净副本里没有它 ⇒ 这条跳过（判据本身在夹具上仍然跑）。
    红的样子：真录制里那些"奇怪字段"把装载器或 CLI 弄崩（夹具覆盖不到的形态）。
    """
    if not REAL_RAW.is_dir():
        pytest.skip(f"本机没有真录制目录：{REAL_RAW}（data/ 是 gitignore 的）")
    owners: dict[str, list[Path]] = {}
    for index, child in enumerate(sorted(REAL_RAW.iterdir())):
        if index >= 400:
            break
        if "__" in child.name:
            owners.setdefault(child.name.split("__")[0], []).append(child)
    owner, files = max(owners.items(), key=lambda item: len(item[1]))
    assert len(files) >= 4, f"{owner} 只有 {len(files)} 份录制"
    raw = tmp_path / "raw"
    raw.mkdir()
    for source in files:
        shutil.copyfile(source, raw / source.name)

    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db, "--json")
    assert code == 0, err
    payload = _json(out)
    assert payload["rows"]["users"] > 0
    assert sum(payload["rows"][table] for table in mm_import.ROW_TABLES) > 0
    assert payload["head"] >= 1


# ---------------------------------------------------------------- I-2 同源对拍（主判据）


def test_i2_the_cli_store_equals_a_directly_loaded_store_column_by_column(tmp_path, run):
    """**I-2 主判据**：同一个 `raw_dir`，CLI 建出来的库与直调装载器建出来的库**逐列相等**。

    比对的是**六种实体的全部行**（含 `src_id` 那一列）、每一条向量、`contents`、
    边的读数与边段关系，外加 `schema.json` 那三样（列集合 / 向量文本口径 / 模型名）。

    红的样子：CLI 里另写一份装载逻辑（例如自己过滤一遍 `--` 开头的正文行）⇒
    某几列不等；把 `--seal` 的默认值写反 ⇒ 边段关系那一项不等。
    """
    raw = _raw(tmp_path / "raw")
    direct = _direct(tmp_path / "direct", raw)
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db)
    assert code == 0, err
    assert "实体行：" in out

    ours = _snapshot(store)
    theirs = _snapshot(direct.path)

    assert ours.kinds == theirs.kinds
    assert ours.columns == theirs.columns
    assert ours.vector_text == theirs.vector_text
    assert ours.embedding_recorded == theirs.embedding_recorded == "HashingEmbedding"
    for kind in theirs.kinds:
        assert ours.rows[kind] == theirs.rows[kind], f"{kind} 的行不逐列相等"
        assert set(ours.rows[kind]) == set(theirs.rows[kind])
    assert ours.vectors == theirs.vectors, "向量不逐条相等"
    assert ours.contents == theirs.contents
    assert ours.edges == theirs.edges == 1
    assert ours.edge_relations == theirs.edge_relations == ("follow",)
    for one in (store, direct.path):        # 默认**不封**：两份 CSR 都不在盘上
        assert not (one / "follow.out").exists() and not (one / "follow.in").exists()
    assert (ours.head, ours.next_seq) == (theirs.head, theirs.next_seq)


def test_i2b_multiline_and_dash_bodies_survive_verbatim(tmp_path, run):
    """D-84 的三个难点**逐字**过一遍：多行、含 `--`、空值。

    它们不是"好看"：`pick_body` / `html_to_text` 是拿真数据量出来的规则，而 CLI 与
    装载器的对拍只有在**难点数据上**才有意义（同一条短正文两边当然相等）。
    """
    raw = _raw(tmp_path / "raw")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db, "--json")
    assert code == 0, err
    snapshot = _snapshot(store)
    detail = snapshot.rows["answer"]["990001"]["body_text"]
    assert detail.splitlines() == ["第一行", "-- 分隔符后面还有第二行"], repr(detail)
    assert snapshot.rows["answer"]["990002"]["body_text"] == ""            # 空值
    assert snapshot.rows["question"]["43"]["title"] == ""
    # 规则 1：列表版更长 ⇒ 正文换成两行那一版（`answers_from_list` 的现场）
    assert snapshot.rows["answer"]["990003"]["body_text"].splitlines() == [
        "列表版更长", "-- 第二行"]
    assert snapshot.rows["comment"]["7770001"]["body_text"].splitlines() == [
        "评论第一行", "-- 第二行"]
    # 空正文 / 空标题的实体**不欠向量行**（裁定①）：向量行数 = 可向量化且非空的那几条
    textless = [(kind, src_id) for kind in ("answer", "question")
                for src_id, row in snapshot.rows[kind].items()
                if not (row.get("body_text") if kind == "answer" else row.get("title"))]
    assert textless, "夹具里应当有「没有文本」的实体（否则这一格是恒真）"
    for kind, src_id in textless:
        assert snapshot.vectors[(kind, src_id)] is None
    assert out.count("向量行：") == 0                   # --json：不许混人读行


# ---------------------------------------------------------------- I-3 非空目录拒收


def test_i3_a_non_empty_store_is_refused_and_not_touched(tmp_path, run):
    """**I-3**：`--store` 指向已有库 ⇒ **3**，且那个库的 `head` 与**每一个字节**都不变。

    红的样子：先建库再判空（`create()` 已经写坏了 schema.json）、或"顺手"打开它取 metadata。
    """
    raw = _raw(tmp_path / "raw")
    direct = _direct(tmp_path / "direct", raw)
    before_tree = _tree(direct.path)
    before = _snapshot(direct.path)
    app_db = _login(tmp_path, direct.path)

    code, out, err = run("mm-import", "--store", direct.path, "--from-raw", raw,
                         "--app-db", app_db)
    assert code == 3, (out, err)
    assert "已经有东西" in err and "一个字节都没动" in err
    assert _snapshot(direct.path).head == before.head
    assert _tree(direct.path) == before_tree, "被拒的命令改了那个库的字节"


# ---------------------------------------------------------------- I-4 半成品清掉


def test_i4_a_failure_mid_load_leaves_no_directory(tmp_path, run, monkeypatch):
    """**I-4**：装载中途抛错 ⇒ rc=1，且 `--store` 目录**不存在**（不是"存在但空"）。

    注入点选在 `loader.load_all_multimodel`：那一刻库目录**已经建好**
    （`schema.json` / `commit.json` 在盘上），所以这条判据钉的正是"半成品"。
    正控制：同一 argv 不注入时 rc=0（否则"1"可能来自任何一个别的错）。
    """
    raw = _raw(tmp_path / "raw")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    real = loader.load_all_multimodel

    def injected(target, raw_dir, **kwargs):
        (Path(target.path) / "half.bin").write_bytes(b"half")
        raise RuntimeError("注入的装载中途失败")

    monkeypatch.setattr(loader, "load_all_multimodel", injected)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db)
    assert code == 1, (out, err)
    assert "注入的装载中途失败" in err            # 是**那个**错，不是随便一个
    assert "用法错误" not in err
    assert not store.exists(), f"半成品留下来了：{sorted(store.rglob('*'))}"

    monkeypatch.setattr(loader, "load_all_multimodel", real)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db)
    assert code == 0, err                        # 正控制


def test_i4b_a_failure_keeps_a_directory_the_user_created(tmp_path, run, monkeypatch):
    """同一个清理动作的**另一半**：目录是用户自己建的空目录 ⇒ 只清内容，目录留着。

    红的样子：`rmtree` 无条件删到用户自己建的目录（那是"删了别人的东西"）。
    """
    raw = _raw(tmp_path / "raw")
    store = tmp_path / "mine"
    store.mkdir()
    app_db = _login(tmp_path, store)

    def injected(target, raw_dir, **kwargs):
        raise RuntimeError("注入的装载中途失败")

    monkeypatch.setattr(loader, "load_all_multimodel", injected)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db)
    assert code == 1, (out, err)
    assert store.is_dir(), "用户自己建的目录不该被删掉"
    assert list(store.iterdir()) == [], f"半成品没清干净：{sorted(store.iterdir())}"


def test_i4c_busy_never_deletes_the_directory(tmp_path, run, monkeypatch):
    """`Busy`（目录锁被别人攥着）是唯一的例外：那时这份目录可能不是我们建的。

    红的样子：把 `Busy` 也当"半成品"删掉 ⇒ 删掉另一个进程正在建的库。
    """
    raw = _raw(tmp_path / "raw")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    real = loader.create_multimodel_store

    def busy(path, **kwargs):
        created = real(path, **kwargs)
        created.close()
        raise Busy("注入的目录锁竞争")

    monkeypatch.setattr(loader, "create_multimodel_store", busy)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db)
    assert code == 2, (out, err)
    assert (store / "schema.json").is_file(), "Busy 时把别人/自己的库目录删了"


# ---------------------------------------------------------------- I-5 互斥


def test_i5_both_sources_given_is_a_usage_error(tmp_path, run):
    """**I-5 ①**：`--from-raw` 与 `--from-jsonl` 都给 ⇒ **3**（且一个字节都不建）。"""
    raw = _raw(tmp_path / "raw")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--from-jsonl", JSONL_MIXED, "--app-db", app_db)
    assert code == 3, (out, err)
    assert "互斥" in err and "--from-raw" in err and "--from-jsonl" in err
    assert not store.exists()


def test_i5b_no_source_at_all_is_a_usage_error(tmp_path, run):
    """**I-5 ②**：都不给 ⇒ **3**（消息说清两条路各要什么）。"""
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--app-db", app_db)
    assert code == 3, (out, err)
    assert "没有输入" in err and "--from-raw" in err and "--from-jsonl" in err
    assert not store.exists()


# ---------------------------------------------------------------- I-6 JSONL 多键报错


def test_i6_an_undeclared_key_is_refused_and_named(tmp_path, run):
    """**I-6**：JSONL 里多一个 schema 里没有的键 ⇒ **3** 且**点名那个键**。

    同时断两件事：**不许静默丢**（丢了就退 0，而那条数据看起来"没有那个属性"）、
    **不许隐式扩 schema**（`schema.json` 只能在 `create()` 那一刻定）。
    红的样子：实现里写成"过滤掉未知键" ⇒ rc=0。
    """
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-jsonl", JSONL_EXTRA_KEY,
                         "--app-db", app_db)
    assert code == 3, (out, err)
    assert "nickname" in err, err
    assert ":1" in err                      # 点名行号
    assert "不许静默丢" in err
    assert "缺" not in err.split("nickname")[0], "这句话不该报成缺列"   # 隔离得干净
    assert not store.exists()


def test_i6b_a_missing_required_column_is_refused_and_named(tmp_path, run):
    """逆方向：**缺不可空的列** ⇒ 3 并点名那一列（可空的列则填空，见下一条）。"""
    path = tmp_path / "rows.jsonl"
    path.write_text(json.dumps({
        "kind": "answer", "src_id": "1000002183", "author_id": REAL_AUTHOR,
        "question_id": 367987556, "created_at": 1, "updated_at": 2,
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-jsonl", path,
                         "--app-db", app_db)
    assert code == 3, (out, err)
    assert "body_text" in err and "必填列" in err
    assert not store.exists()


# ---------------------------------------------------------------- I-7 `--json`


def test_i7_json_is_parseable_and_its_key_set_is_fixed(tmp_path, run):
    """**I-7**：整份 `json.loads` 通过，键集合固定（两种来源逐键相同）。

    红的样子：给某一种来源多打一个键（`--from-jsonl` 时没有 `seal_entries`）⇒
    脚本按字段取值时 `KeyError`，而人读路径照样好看。
    """
    raw = _raw(tmp_path / "raw")
    store_raw = tmp_path / "store_raw"
    app_db = _login(tmp_path, store_raw)
    code, out, err = run("mm-import", "--store", store_raw, "--from-raw", raw,
                         "--app-db", app_db, "--json")
    assert code == 0, err
    from_raw = _json(out)                       # 整份可解析（混一行人读文本就炸）
    assert set(from_raw) == set(mm_import.JSON_KEYS), set(from_raw) ^ set(mm_import.JSON_KEYS)
    assert set(from_raw["rows"]) == set(mm_import.ROW_TABLES)
    assert isinstance(from_raw["elapsed_s"], float) and from_raw["elapsed_s"] >= 0

    store_jsonl = tmp_path / "store_jsonl"
    app_db2 = _login(tmp_path, store_jsonl)
    code, out, err = run("mm-import", "--store", store_jsonl, "--from-jsonl", JSONL_MIXED,
                         "--app-db", app_db2, "--json")
    assert code == 0, err
    from_jsonl = _json(out)
    assert set(from_jsonl) == set(from_raw), "两种来源的键集合必须一模一样"
    assert from_jsonl["source"] == "jsonl" and from_raw["source"] == "raw"


# ---------------------------------------------------------------- I-8 模型名写在盘上


def test_i8_the_model_is_written_to_disk_and_mm_info_reads_the_store(tmp_path, run):
    """**I-8**：`--embedding hash` 之后盘上记的模型是 `HashingEmbedding`（不是空）。

    三处读数缺一不可：
    ① `schema.json` 的 `embedding.name`（**盘上的字节**，不是内存里的）；
    ② 打开库时 `embedding_recorded` 读到的就是它（`mm-info` 走的正是这条路）；
    ③ `mm-info` 真的能打开这个库并把 `head` 报成同一个数。
    再加一条**反向控制**：换一个模型名去开同一个库必须被拒——否则"记下了"这件事
    可能只是一段谁也不读的 JSON。
    """
    raw = _raw(tmp_path / "raw")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-raw", raw,
                         "--app-db", app_db, "--embedding", "hash", "--json")
    assert code == 0, err
    payload = _json(out)
    assert payload["embedding"] == "HashingEmbedding"
    assert payload["dim"] == cli_module.HASH_DIM

    schema = json.loads((store / "schema.json").read_text(encoding="utf-8"))
    assert schema["embedding"]["name"] == "HashingEmbedding"

    code, out, err = run("mm-info", "--store", store, "--app-db", app_db)
    assert code == 0, err
    assert f"head：{payload['head']}" in out
    assert f"活行 answer：{payload['rows']['answers']}" in out

    class AnotherModel:
        dim = cli_module.HASH_DIM

        def embed(self, texts):                     # pragma: no cover - 不该被调用
            raise AssertionError("这条用例不该编码任何文本")

    with pytest.raises(ValueError) as caught:
        MultiModelStore(store, embedding=AnotherModel()).close()
    message = str(caught.value)
    assert "HashingEmbedding" in message and "AnotherModel" in message


def test_i8b_semantic_records_bge_through_the_existing_slow_path(tmp_path, run, monkeypatch):
    """`--embedding semantic` 接的是**既有那条慢路径**（`BgeEmbedding`），不是新模型。

    真 `BgeEmbedding` 要几百 MB 权重（`@pytest.mark.network` 那一档的事），这里把它换成
    同名桩：断的是"CLI 把 semantic 交给谁、盘上记的名字是什么"，不是名次准不准。
    """
    import sentidb.embedding.bge as bge_module

    class BgeEmbedding:                       # 类名必须一样：`schema.json` 记的是类名
        dim = 8

        def embed(self, texts):
            return [[0.1] * self.dim for _ in texts]

    monkeypatch.setattr(bge_module, "BgeEmbedding", BgeEmbedding)
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-jsonl", JSONL_MIXED,
                         "--app-db", app_db, "--embedding", "semantic", "--json")
    assert code == 0, err
    payload = _json(out)
    assert payload["embedding"] == "BgeEmbedding"
    assert payload["dim"] == 8
    assert _snapshot(store).vector_rows == 2     # answer / comment 有正文 ⇒ 各一条向量


# ---------------------------------------------------------------- 行契约的其余几格


def test_jsonl_import_writes_the_rows_verbatim(tmp_path, run):
    """JSONL 的四种 kind 各装一条：值逐字落盘，**可空的列填空**（null），保留键不进列。"""
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-jsonl", JSONL_MIXED,
                         "--app-db", app_db)
    assert code == 0, err
    snapshot = _snapshot(store)
    assert {kind: len(table) for kind, table in snapshot.rows.items()} == {
        "user": 1, "question": 1, "answer": 1, "article": 0, "pin": 0, "comment": 1}
    answer = snapshot.rows["answer"]["1000002183"]
    assert answer["body_text"] == "解决了么 ，我昨天开始也这样，咋办都没用"
    assert "kind" not in answer and "src_id" in answer
    assert answer["excerpt"] == ""                     # 给了空串 ⇒ 就落空串
    assert answer["is_collapsed"] is False
    user = snapshot.rows["user"][_jsonl_user_id()]
    assert user["headline"] is None                    # 没给的**可空**列 ⇒ 填空
    assert user["url_token"] == "83-78-75-92"
    comment = snapshot.rows["comment"]["7770001"]
    assert comment["body_text"].splitlines() == ["评论第一行", "-- 第二行（一条多行正文，第二行以 -- 开头）"]
    assert snapshot.rows["question"]["367987556"]["title"] == ""
    assert snapshot.edges == 0 and len(snapshot.contents) == 1


def _jsonl_user_id() -> str:
    """夹具里那个用户行的 `src_id`（`mixed.jsonl` 第 4 行的保留键）。"""
    for line in JSONL_MIXED.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["kind"] == "user":
            return row["src_id"]
    raise AssertionError("mixed.jsonl 里没有 user 行")


@pytest.mark.parametrize("payload, expected", [
    ('{"kind": "answer", "src_id": "1",', "不是合法 JSON"),
    ('["not", "an", "object"]', "不是 JSON 对象"),
    ('{"src_id": "1"}', "缺保留键 `kind`"),
    ('{"kind": "follow", "src_id": "a"}', "不是这个库声明过的实体"),
    ('{"kind": "answer"}', "缺保留键 `src_id`"),
])
def test_jsonl_broken_lines_abort_the_whole_batch(tmp_path, run, payload, expected):
    """一行坏 ⇒ **整批中止**、报行号、且**一个字节都没写**（库目录都不建）。

    红的样子：改成"跳过坏行继续" ⇒ 退 0 且库里少一条——那是最难查的一种半批数据。
    """
    path = tmp_path / "rows.jsonl"
    path.write_text('{"kind": "question", "src_id": "9", "title": "好行"}\n'
                    + payload + "\n", encoding="utf-8")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-jsonl", path,
                         "--app-db", app_db)
    assert code == 3, (out, err)
    assert expected in err, err
    assert not store.exists(), "整批中止时不许留下半批库"


def test_jsonl_duplicate_identity_is_refused_and_both_lines_named(tmp_path, run):
    """同一个 `(kind, src_id)` 出现两次 ⇒ 3 并点名两行（引擎的"换掉"在这里是静默丢一条）。"""
    row = {"kind": "question", "src_id": "9", "title": "题"}
    path = tmp_path / "rows.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n"
                    + json.dumps(dict(row, title="另一版"), ensure_ascii=False) + "\n",
                    encoding="utf-8")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-jsonl", path,
                         "--app-db", app_db)
    assert code == 3, (out, err)
    assert "同一个实体" in err and ":2" in err and "第 1 行" in err
    assert not store.exists()


def test_an_input_path_that_is_not_there_is_a_usage_error(tmp_path, run):
    """`--from-raw` 不是目录 / `--from-jsonl` 不是文件 ⇒ 3（spec §4；消息说清哪条路）。"""
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    missing = tmp_path / "nope"
    code, out, err = run("mm-import", "--store", store, "--from-raw", missing,
                         "--app-db", app_db)
    assert code == 3, (out, err)
    assert "不是一个存在的目录" in err and str(missing) in err
    code, out, err = run("mm-import", "--store", store, "--from-jsonl", missing,
                         "--app-db", app_db)
    assert code == 3, (out, err)
    assert "不是一个存在的文件" in err


def test_a_raw_directory_with_nothing_loadable_is_a_usage_error(tmp_path, run):
    """指错了目录（一份都装不进去）⇒ 3 并说清"装载器认什么文件名"，且**不留空库**。

    红的样子：退 0 且盘上多一个 0 行的库——它看起来像建成了。
    """
    empty = tmp_path / "raw"
    empty.mkdir()
    (empty / "notes.txt").write_text("不是录制", encoding="utf-8")
    store = tmp_path / "store"
    app_db = _login(tmp_path, store)
    code, out, err = run("mm-import", "--store", store, "--from-raw", empty,
                         "--app-db", app_db)
    assert code == 3, (out, err)
    assert "一条实体都没装进去" in err and "__" in err
    assert not store.exists()


def test_seal_is_off_by_default_and_writes_csr_with_the_flag(tmp_path, run):
    """`--seal`：默认**不封**（没有 `.out`/`.in`），给了才封（两份 CSR 出现）。

    红的样子：默认 `seal=True`（装完就封 ⇒ 之后不能再 `put_edge`）、或收了 `--seal`
    却什么都没做（读数说"封了"，盘上没有 CSR）。
    """
    raw = _raw(tmp_path / "raw")
    loose = tmp_path / "loose"
    app_db = _login(tmp_path, loose)
    code, out, err = run("mm-import", "--store", loose, "--from-raw", raw,
                         "--app-db", app_db, "--json")
    assert code == 0, err
    loose_payload = _json(out)
    assert loose_payload["sealed"] is False and loose_payload["seal_entries"] == 0
    assert not (loose / "follow.out").exists() and not (loose / "follow.in").exists()

    sealed = tmp_path / "sealed"
    app_db2 = _login(tmp_path, sealed)
    code, out, err = run("mm-import", "--store", sealed, "--from-raw", raw,
                         "--app-db", app_db2, "--seal", "--json")
    assert code == 0, err
    sealed_payload = _json(out)
    assert sealed_payload["sealed"] is True and sealed_payload["seal_entries"] == 2
    assert (sealed / "follow.out").is_file() and (sealed / "follow.in").is_file()
    # 封与不封**一条实体都不变**（封存只换读路径，spec §5.3.2）
    assert _snapshot(sealed).rows == _snapshot(loose).rows


def test_the_delete_guard_refuses_the_repository_root(tmp_path):
    """清理动作的保险：仓库根 / 家目录 / 当前目录**一律不删**（宁可少删一次）。"""
    assert mm_import._too_dear_to_delete(ROOT) is True
    assert mm_import._too_dear_to_delete(tmp_path / "store") is False
