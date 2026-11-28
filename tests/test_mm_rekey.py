"""C3 的判据：`mm-rekey`（T-01 换身份）。

## 五条（父单点名）

1. **正向**：内容键集 → 用户键集，再 `--from` 查出这些人的行；
2. **完整链**：回答 → 作者 → `mm-graph --among` 他们之间的边（**D-01 验收第 1 条**）；
3. **悬空必须报**：有回答的作者在库里没有 user 行 ⇒ 3 + 条数 + 两个例子；`--drop-missing` 才丢；
4. **去重**：5 条回答来自 1 个人 ⇒ 1 个键；
5. **方向**：只做正向；反向已有别的路（`--among --among-via`），不在本命令里。

## 为什么第 3 条要"一条都不写"

真库上一定有"作者没采到"的洞。若默认悄悄丢掉，出来的键集**看起来完全正常**，
而下游 `mm-graph --among` 会少几个人、少几条边——没有任何东西会说少过。所以默认 3。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 4
U1, U2, GHOST = "u1", "u2", "u9"          # u9 故意**不给** user 行（悬空对端）

#: `src_id → 作者`：u1 三条、u2 一条、u9 一条（u9 在库里没有 user 行）。
AUTHORS = {101: U1, 102: U1, 103: U2, 104: U1, 105: GHOST}


def build_fixture(store_path: Path) -> None:
    store = loader.create_multimodel_store(store_path, embedding=HashingEmbedding(dim=DIM))
    try:
        for token in (U1, U2):
            store.put_row(EntityKey("user", token),
                          {"url_token": token, "name": token, "headline": "",
                           "follower_count": 0, "answer_count": 0})
        for src_id, author in AUTHORS.items():
            store.put(EntityKey("answer", src_id),
                      row={"author_id": author, "created_at": 1_770_000_000 + src_id,
                           "body_text": f"回答 {src_id}", "voteup_count": src_id - 100,
                           "like_count": None, "comment_count": 0},
                      vector=[1.0, 0.0, 0.0, 0.0])
        store.put_edge("follow", EntityKey("user", U1), EntityKey("user", U2))
    finally:
        store.close()


@pytest.fixture
def cli(capsys, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture
def env(tmp_path, cli):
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
        return cli(*extra[:1], "--store", str(store_path), "--app-db", str(app_db),
                   *extra[1:])

    return run, store_path


def _write_answers(run, *, name: str, only_safe: bool) -> None:
    extra = ["--where", "src_id < 105"] if only_safe else []
    code, _out, err = run("mm-relational", "--kind", "answer", "--select",
                          "src_id,author_id", "--order", "src_id",
                          "--into", name, "--force", *extra)
    assert code == 0, err


def _keys(store_path: Path, name: str) -> list[str]:
    text = (store_path / ".results" / f"{name}.jsonl").read_text(encoding="utf-8")
    return [json.loads(line)["src_id"] for line in text.splitlines() if line.strip()]


# ---------------------------------------------------------------- 1. 正向


def test_forward_turns_content_keys_into_user_keys(env) -> None:
    run, store_path = env
    _write_answers(run, name="answers", only_safe=True)
    code, out, err = run("mm-rekey", "--from", "answers", "--via", "author_id",
                         "--kind", "user", "--into", "people")
    assert code == 0, (code, out, err)
    assert _keys(store_path, "people") == [U1, U2]
    assert "源 4 行 → 去重 2 个 user 键" in out, out

    # 这批用户键**能喂回去**（`--from` 是行源）
    code, out, err = run("mm-relational", "--kind", "user", "--from", "people",
                         "--select", "src_id,url_token", "--order", "src_id")
    assert code == 0, (code, out, err)
    assert [line.split()[0] for line in out.splitlines()
            if line.split() and line.split()[0] in (U1, U2)] == [U1, U2], out


# ---------------------------------------------------------------- 2. 完整链（D-01 第一条）


def test_the_full_chain_answers_authors_and_the_edges_between_them(env) -> None:
    """回答 → 作者 → 他们之间的关注边。这条跑通 = D-01 验收第 1 条兑现。"""
    run, store_path = env
    _write_answers(run, name="answers", only_safe=True)
    assert run("mm-rekey", "--from", "answers", "--via", "author_id", "--kind", "user",
               "--into", "people")[0] == 0

    code, out, err = run("mm-graph", "--among", "people")
    assert code == 0, (code, out, err)
    edges = [line.split() for line in out.splitlines()
             if line.startswith("u") and len(line.split()) == 2]
    assert edges == [[U1, U2]], out
    assert "共 1 条边" in out, out


# ---------------------------------------------------------------- 3. 悬空


def test_a_missing_author_is_reported_with_examples_and_writes_nothing(env) -> None:
    run, store_path = env
    _write_answers(run, name="all_answers", only_safe=False)

    code, out, err = run("mm-rekey", "--from", "all_answers", "--via", "author_id",
                         "--kind", "user", "--into", "people")
    assert code == 3, (code, out, err)
    assert "没有" in err and "的活行" in err, err
    assert "3 个键" in err and "1 个在库里没有" in err, err   # 去重 3 个键、1 个没有对端
    assert f"user/{GHOST}" in err and "drop-missing" in err, err

    assert not (store_path / ".results" / "people.jsonl").is_file(), \
        "悬空时**一条都不许写**：出去的那份会是一份少了人的键集"

    code, out, err = run("mm-rekey", "--from", "all_answers", "--via", "author_id",
                         "--kind", "user", "--into", "people", "--drop-missing")
    assert code == 0, (code, out, err)
    assert _keys(store_path, "people") == [U1, U2]
    assert f"丢掉 1 个没有对端的键" in out and GHOST in out, out


# ---------------------------------------------------------------- 4. 去重


def test_five_rows_from_one_author_yield_one_key(env) -> None:
    run, store_path = env
    code, _out, err = run("mm-relational", "--kind", "answer", "--select",
                          "src_id,author_id", "--where", "src_id < 105", "--into", "a1")
    assert code == 0, err
    code, out, err = run("mm-rekey", "--from", "a1", "--via", "author_id",
                         "--kind", "user", "--into", "one")
    assert code == 0, (code, out, err)
    assert _keys(store_path, "one") == [U1, U2]
    # 4 条回答里 u1 占 3 条 ⇒ 去重后是 2 个键，不是 4 个
    assert len(_keys(store_path, "one")) == 2


# ---------------------------------------------------------------- 5. 方向 / 列名


def test_an_abbreviated_column_name_is_refused_with_the_real_columns(env) -> None:
    """`--via author`（缩写）⇒ 3，消息列出制品里真的有哪几列——不猜。"""
    run, store_path = env
    _write_answers(run, name="answers", only_safe=True)
    code, _out, err = run("mm-rekey", "--from", "answers", "--via", "author",
                          "--kind", "user")
    assert code == 3, (code, err)
    assert "author_id" in err and "没有这一列" in err, err


def test_a_target_kind_that_is_not_in_the_library_is_refused(env) -> None:
    run, store_path = env
    _write_answers(run, name="answers", only_safe=True)
    code, _out, err = run("mm-rekey", "--from", "answers", "--via", "author_id",
                          "--kind", "nosuch")
    assert code == 3, (code, err)
    assert "nosuch" in err and "有的是" in err, err


def test_a_group_table_cannot_be_rekeyed(env) -> None:
    """分组表的行不是实体，没有可换的身份 ⇒ 3（而不是"换出一批 group 键"）。

    `mm-agg --into` 要到 C5 才有，所以这里**直接**用制品层写一份 `origin=groups` 的
    最小制品——判的是 rekey 这一侧的拒绝，不是 agg 那一侧。
    """
    run, store_path = env
    from sentidb import result as result_module
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(store_path, recover="report")
    try:
        result_module.write_result(
            store, command="mm-test", name="g", origin="groups",
            rows=[{"kind": "group", "src_id": "g:abc", "kind_label": "answer",
                   "count": 3}],
            columns=("kind_label", "count"))
    finally:
        store.close()
    code, _out, err = run("mm-rekey", "--from", "g", "--via", "kind_label",
                          "--kind", "user")
    assert code == 3, (code, err)
    assert "分组表" in err, err
