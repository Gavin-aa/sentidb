"""C1 的判据：制品层（`sentidb/result.py`）+ `mm-relational --into`。

## 这一轮只钉一件事：`--into` 是**加性**的

D-01 的 C1 验收只有一条——**`--into` 加进去之后，所有既有输出一个字节都不许变**。
所以本文件里最承重的两条是：

* `test_into_is_additive_...`：不带 `--into` 的输出跑两次逐字节相同，带 `--into` 的那次
  **只多一行**（制品路径），其余前缀逐字节相同；
* `test_the_manifest_is_a_study_1_and_repro_check_says_identical`：制品能被**项目已有的**
  核对命令（`mm-repro --check`）判"相同"——这条成立的方式不是本模块又算了一遍，
  而是 manifest 就是 `sentidb.study/1`（`mmcmd/repro.py:104`）。

## 为什么闸门要一条一条钉

五道闸（名字 / schema / head / 列 / origin）里，**"head 不等"是唯一会悄悄给出错答案的那道**
（拿第 7 版的结果去算第 9 版的库）。所以它单独一条，且要求消息里出现**两个数**。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb import result as result_module
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader
from sentidb.storage.segment_kind import UnsupportedFormat, UsageError

DIM = 4
AUTHOR = "a" * 32


def _new_store(path: Path) -> MultiModelStore:
    """真的多模型库（模式取自装载器：`answer` 有 `voteup_count` 与 `body_text`）。"""
    return loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))


def build_fixture(store_path: Path) -> None:
    """3 条 answer + 1 个 user：够验"列 / 行 / 空结果"，也不拖慢。**

    `voteup_count` = `[1, 2, 3]` ⇒ `--where voteup_count > 999` 必然 0 行（空制品那一条）。
    """
    store = _new_store(store_path)
    try:
        store.put_row(EntityKey("user", AUTHOR),
                      {"url_token": "作者", "name": "作者", "headline": "",
                       "follower_count": 0, "answer_count": 3})
        for index, (src_id, voteup) in enumerate(((101, 1), (102, 2), (103, 3))):
            store.put(EntityKey("answer", src_id),
                      row={"author_id": AUTHOR, "created_at": 1_770_000_000 + index,
                           "body_text": f"回答 {src_id}", "voteup_count": voteup,
                           "like_count": None, "comment_count": 0},
                      vector=[1.0, 0.0, 0.0, 0.0])
    finally:
        store.close()


@pytest.fixture
def cli(capsys, monkeypatch):
    """`main(argv) -> (code, stdout, stderr)`；把凭据环境变量清干净。"""
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture
def env(tmp_path, cli):
    """一个 app.db（alice=admin，已登录到这个库）+ 一份夹具库。返回 `(run, 库路径)`。"""
    store_path = tmp_path / "mm"
    store_path.mkdir()
    build_fixture(store_path)
    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    for other in appdb.session_principals(app_db):
        if other != admin:
            appdb.delete_session(app_db, other)
    appdb.write_session(app_db, admin, store=store_path)

    def run(*extra: str):
        return cli("mm-relational", "--store", str(store_path),
                   "--app-db", str(app_db), *extra)

    return run, store_path


def _data(store_path: Path, name: str) -> Path:
    return store_path / ".results" / f"{name}.jsonl"


def _manifest(store_path: Path, name: str) -> dict:
    path = store_path / ".results" / f"{name}.jsonl.manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _rows(store_path: Path, name: str) -> list[dict]:
    text = _data(store_path, name).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# ---------------------------------------------------------------- 加性（本轮的硬判据）


def test_into_is_additive_the_stdout_without_it_is_unchanged(env) -> None:
    """不带 `--into` 跑两次**逐字节相同**；带 `--into` 只多一行，其余前缀一字不差。

    红的样子：`--into` 顺手改了一句说明 / 换了一种空库提示 / 把 `# 制品：` 插在中间。
    """
    run, store_path = env
    base = ("--kind", "answer", "--order", "src_id", "--select", "src_id,voteup_count")
    first = run(*base)
    second = run(*base)
    assert first == second, "同一个查询两次输出不同：本命令不是确定性的"
    assert first[0] == 0, first

    written = run(*base, "--into", "snap")
    assert written[0] == 0, written
    before = first[1].splitlines()
    after = written[1].splitlines()
    assert len(after) == len(before) + 1, (before, after)
    assert after[:-1] == before, "`--into` 改动了既有输出（它必须只多最后那一行）"
    assert str(_data(store_path, "snap")) in after[-1]


def test_json_plus_into_keeps_stdout_parseable(env) -> None:
    """`--json` 与 `--into` 同时给：stdout 仍然**整体**可 `json.loads`（提示走 stderr）。"""
    run, store_path = env
    code, out, err = run("--kind", "answer", "--json", "--into", "snap")
    assert code == 0, (code, out, err)
    payload = json.loads(out)
    assert payload["columns"] == ["src_id", "body_text"]
    assert len(payload["rows"]) == 3
    assert "制品" in err, err


# ---------------------------------------------------------------- 制品写成了什么


def test_the_written_columns_are_the_ones_the_table_shows(env) -> None:
    """制品的列 = 表头那几列（去掉 `kind.` 前缀、`src_id` 不重复），行数 = 本页行数。"""
    run, store_path = env
    code, out, _err = run("--kind", "answer", "--order", "src_id",
                          "--select", "src_id,voteup_count", "--into", "top")
    assert code == 0, (code, out)
    manifest = _manifest(store_path, "top")
    assert manifest["rows"]["columns"] == ["voteup_count"]
    assert manifest["rows"]["origin"] == "rows"
    rows = _rows(store_path, "top")
    assert [(row["kind"], row["src_id"], row["voteup_count"]) for row in rows] == [
        ("answer", "101", 1), ("answer", "102", 2), ("answer", "103", 3)]
    assert set(rows[0]) == {"kind", "src_id", "voteup_count"}


def test_an_empty_result_writes_an_empty_file_and_is_not_an_error(env) -> None:
    """0 行不是错：数据文件 0 字节，档案照样有（`n_rows: 0`）。"""
    run, store_path = env
    code, out, err = run("--kind", "answer", "--where", "voteup_count > 999",
                         "--into", "empty")
    assert code == 0, (code, out, err)
    assert _data(store_path, "empty").read_bytes() == b""
    manifest = _manifest(store_path, "empty")
    assert manifest["result"]["n_rows"] == 0
    assert manifest["rows"]["origin"] == "rows"


def test_the_manifest_is_a_study_1_and_repro_check_says_identical(env) -> None:
    """制品 manifest 就是 `sentidb.study/1`，且**项目已有的核对命令**判它"相同"（rc 0）。"""
    run, store_path = env
    code, _out, _err = run("--kind", "answer", "--order", "src_id", "--into", "snap")
    assert code == 0
    manifest = _manifest(store_path, "snap")
    assert manifest["schema"] == "sentidb.study/1"
    assert manifest["store"]["head"] == manifest["chain"]["head"]
    assert manifest["method"]["command"] == "mm-relational"

    app_db = store_path.parent / "appdata" / "app.db"
    repro_code, repro_out, repro_err = main_and_capture(
        "mm-repro", "--store", str(store_path), "--app-db", str(app_db),
        "--check", str(_data(store_path, "snap")))
    assert repro_code == 0, (repro_out, repro_err)
    assert "相同" in repro_out


def test_the_same_query_twice_gives_the_same_bytes(env) -> None:
    """同一份库、同一套参数、两个名字 ⇒ 数据文件**逐字节相同**（档案里只有时间不同）。"""
    run, store_path = env
    base = ("--kind", "answer", "--order", "src_id", "--into")
    assert run(*base, "one")[0] == 0
    assert run(*base, "two")[0] == 0
    assert _data(store_path, "one").read_bytes() == _data(store_path, "two").read_bytes()


# ---------------------------------------------------------------- 名字闸 / 覆盖闸


def test_a_bad_name_is_a_usage_error(env) -> None:
    run, _store_path = env
    for bad in ("../evil", "a/b", "", ".hidden", "名字"):
        code, _out, err = run("--kind", "answer", "--into", bad)
        assert code == 3, (bad, code, err)
        assert "不合法" in err, (bad, err)


def test_an_existing_name_is_refused_without_force_and_nothing_moves(env) -> None:
    """已存在 ⇒ 3，且**两个文件一个字节都没动**（`--force` 才重写）。"""
    run, store_path = env
    assert run("--kind", "answer", "--into", "top")[0] == 0
    data = _data(store_path, "top")
    manifest = store_path / ".results" / "top.jsonl.manifest.json"
    before = data.read_bytes(), manifest.read_text(encoding="utf-8")
    code, _out, err = run("--kind", "answer", "--order", "src_id", "--into", "top")
    assert code == 3, (code, err)
    assert "不静默覆盖" in err, err
    assert data.read_bytes() == before[0]
    assert manifest.read_text(encoding="utf-8") == before[1]

    code, _out, err = run("--kind", "answer", "--order", "src_id", "--into", "top",
                          "--force")
    assert code == 0, (code, err)


def test_a_failed_manifest_leaves_neither_file(env, monkeypatch) -> None:
    """档案写不成 ⇒ 数据文件也删掉（"要么完整、要么不存在"），且不留 `.tmp`。"""
    run, store_path = env

    def boom():
        raise RuntimeError("模拟：档案那一段炸了")

    monkeypatch.setattr(result_module, "_repro", boom)
    code, _out, _err = run("--kind", "answer", "--into", "boom")
    assert code != 0, code
    directory = store_path / ".results"
    leftovers = sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []
    assert leftovers == [], leftovers


# ---------------------------------------------------------------- 读的五道闸


def test_a_missing_result_lists_what_exists(env) -> None:
    run, store_path = env
    assert run("--kind", "answer", "--into", "top")[0] == 0
    store = MultiModelStore(store_path, recover="report")
    try:
        with pytest.raises(UsageError) as caught:
            result_module.read_result(store, "nope")
        assert "top" in str(caught.value), str(caught.value)
    finally:
        store.close()


def test_a_result_from_another_head_is_refused_with_both_numbers(env) -> None:
    """head 不等 ⇒ 3，消息里**两个数都在**；`allow_stale=True` 才放。"""
    run, store_path = env
    assert run("--kind", "answer", "--into", "old")[0] == 0
    store = MultiModelStore(store_path)
    try:
        stale_head = int(store.head)
        store.put_row(EntityKey("user", "b" * 32),
                      {"url_token": "另一个人", "name": "另一个人", "headline": "",
                       "follower_count": 0, "answer_count": 0})
        assert int(store.head) > stale_head
    finally:
        store.close()

    store = MultiModelStore(store_path, recover="report")
    try:
        with pytest.raises(UsageError) as caught:
            result_module.read_result(store, "old")
        message = str(caught.value)
        assert str(stale_head) in message and str(stale_head + 1) in message, message
        assert "allow-stale" in message, message
        result = result_module.read_result(store, "old", allow_stale=True)
        assert len(result.rows) == 3
        assert result.keys[0] == ("answer", "101")
    finally:
        store.close()


def test_a_column_that_is_neither_declared_nor_synthetic_is_unsupported(env) -> None:
    """写一个 schema 里没有的列 ⇒ **5**（不是静默写出去）。"""
    run, store_path = env
    assert run("--kind", "answer", "--into", "seed")[0] == 0
    store = MultiModelStore(store_path, recover="report")
    try:
        with pytest.raises(UnsupportedFormat) as caught:
            result_module.write_result(
                store, command="mm-test", name="bad", origin="rows",
                rows=[{"kind": "answer", "src_id": "101", "nosuch": 1}],
                columns=("nosuch",))
        assert "nosuch" in str(caught.value), str(caught.value)
    finally:
        store.close()


def test_an_unknown_origin_is_refused(env) -> None:
    run, store_path = env
    store = MultiModelStore(store_path, recover="report")
    try:
        with pytest.raises(UsageError) as caught:
            result_module.write_result(
                store, command="mm-test", name="bad", origin="chunks",
                rows=[], columns=())
        assert "origin" in str(caught.value), str(caught.value)
    finally:
        store.close()


def test_to_records_round_trips_the_rows(env) -> None:
    """`to_records` → `from_records` 回到同一批行（列序按 manifest，不按文件键序）。"""
    run, store_path = env
    assert run("--kind", "answer", "--order", "src_id",
               "--select", "src_id,voteup_count", "--into", "top")[0] == 0
    store = MultiModelStore(store_path, recover="report")
    try:
        result = result_module.read_result(store, "top")
        records = result_module.to_records(result)
        assert [record["src_id"] for record in records] == ["101", "102", "103"]
        # `src_id` 也进 `values`（C2 起）：`_relational_fetch` 的行字典本来带着主码列，
        # 少它的话 `--from` 渲染 `src_id` 会变成 `∅`。
        assert records[0]["values"] == {"answer.src_id": "101", "answer.voteup_count": 1}
        back = result_module.from_records(records, columns=result.columns)
        assert [row["src_id"] for row in back] == ["101", "102", "103"]
        assert back[2]["voteup_count"] == 3
        assert result_module.cell(records[1], "voteup_count") == 2
        assert result_module.cell(records[1], "src_id") == "102"
        assert result_module.cell(records[1], "nosuch") is None
    finally:
        store.close()


def main_and_capture(*argv: str) -> tuple[int, str, str]:
    """在 `capsys` 之外跑一次 CLI（给 `mm-repro --check` 那种"另一条命令"用）。"""
    import io
    from contextlib import redirect_stderr, redirect_stdout

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()

# ---------------------------------------------------------------- B-07：pin（按锚读出来的制品）


def test_a_pinned_artifact_records_the_pin_and_the_gate_compares_it(tmp_path):
    """**B-07**：`store.head` 有两个意思——"写盘时库到了第几版"与"这批行是在第几版上算的"。

    按区取景之后两者分家：区钉在第 2 版、库到第 3 版 ⇒ 行来自第 2 版，而 `store.head`
    写 3。旧行为下读闸比 `store.head`（3 == 3）⇒ **对"内容来自旧版"完全失明**。

    这里直接钉 `write_result(..., pin=2)`：

    * manifest 的 `rows.pin` == 2；
    * `store.head`（3）仍旧写 3（那是另一件事，不改）；
    * `read_result` **拒**（比 pin）；
    * `allow_stale=True` 才放行。
    """
    store_dir = tmp_path / "store"
    build_fixture(store_dir)
    store = MultiModelStore(str(store_dir), embedding=HashingEmbedding(dim=DIM))
    try:
        # 让 head 往前走一版（pin 与 head 分家）
        store.put(EntityKey("answer", 104),
                  row={"author_id": AUTHOR, "created_at": 1_770_000_009,
                       "body_text": "后来的一条", "voteup_count": 4,
                       "like_count": None, "comment_count": 0},
                  vector=[0.0, 1.0, 0.0, 0.0])
        head = int(store.head)
        assert head >= 2, head
        pin = head - 1
        result_module.write_result(
            store, command="test", name="pinned", origin="rows",
            rows=[{"kind": "answer", "src_id": "101", "body_text": "回答 101"}],
            columns=("body_text",), synthetic=(), pin=pin)
        manifest = json.loads(
            result_module.manifest_path(store, "pinned").read_text(encoding="utf-8"))
        assert manifest["rows"]["pin"] == pin, manifest["rows"]
        assert int(manifest["store"]["head"]) == head, manifest["store"]

        with pytest.raises(UsageError) as failure:
            result_module.read_result(store, "pinned")
        message = str(failure.value)
        assert str(pin) in message and str(head) in message, message
        assert "按区取景" in message, message

        allowed = result_module.read_result(store, "pinned", allow_stale=True)
        assert len(allowed.rows) == 1, allowed.rows
    finally:
        store.close()
