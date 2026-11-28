"""C2 的判据：`--from`（行源）/ `--among`（键集约束）/ `mm-export --from`（第四来源）。

## 这一轮要证的四件事（父单点名）

1. **产物能吃回去**：C1 写出的制品 `--from` 之后条数对得上；
2. **head 闸真的会拦**：改掉制品 manifest 的 `head` ⇒ 3；`--allow-stale` 才放；
3. **制品是快照**：库里把某一格改了、制品没改 ⇒ `--from` 读到的仍是**制品那一份**
   （这条是"结果即制品"这句话的**唯一**硬证据：它排除了"其实又去库里读了一遍"）；
4. **`--among` 取的是诱导边**：两端都在集合里才算，不是"从一个点出发"。

## 为什么第 3 条这么证

先把 `voteup_count` 从 1 改成 777 并**提交**（于是 head 前进），再用 `--allow-stale`
读同一份制品：如果实现是"回库重读"，读到的会是 777；只有"快照"才会给 1。
两个数差得足够远，任何"顺手 refresh 一下"的实现都藏不住。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 4
U1, U2, U3 = "u1", "u2", "u3"
AUTHORS = {101: U1, 102: U1, 103: U2}


def _new_store(path: Path) -> MultiModelStore:
    return loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))


def build_fixture(store_path: Path) -> None:
    """3 个用户（u1→u2、u1→u3 两条关注）+ 3 条 answer（u1 两条、u2 一条）。"""
    store = _new_store(store_path)
    try:
        for token in (U1, U2, U3):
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
        store.put_edge("follow", EntityKey("user", U1), EntityKey("user", U3))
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


def _results(store_path: Path) -> Path:
    return store_path / ".results"


def _manifest_path(store_path: Path, name: str) -> Path:
    return _results(store_path) / f"{name}.jsonl.manifest.json"


# ---------------------------------------------------------------- 1. 产物能吃回去


def test_a_result_is_a_row_source_and_the_count_matches(env) -> None:
    run, store_path = env
    assert run("mm-relational", "--kind", "answer", "--select", "src_id,voteup_count",
               "--order", "src_id", "--into", "top")[0] == 0

    code, out, err = run("mm-relational", "--kind", "answer", "--from", "top",
                         "--select", "src_id,voteup_count", "--order", "src_id")
    assert code == 0, (code, out, err)
    rows = [line.split() for line in out.splitlines()
            if line[:1].isdigit() and len(line.split()) >= 2]
    assert rows == [["101", "1"], ["102", "2"], ["103", "3"]]
    head = json.loads(_manifest_path(store_path, "top").read_text(encoding="utf-8"))["store"]["head"]
    assert f"from=制品 top（3 行；第 {head} 版）" in out, out
    assert "匹配 3" in out and "合计 3" in out, out
    # 这一趟**一行都没从库里扫**：取数那一行的 row_reads 必须是 0
    assert "row_reads=0" in out and "result:top" in out, out


# ---------------------------------------------------------------- 2. head 闸


def test_the_head_gate_refuses_and_allow_stale_lets_it_through(env) -> None:
    run, store_path = env
    assert run("mm-relational", "--kind", "answer", "--into", "top")[0] == 0
    manifest_file = _manifest_path(store_path, "top")
    payload = json.loads(manifest_file.read_text(encoding="utf-8"))
    real_head = int(payload["store"]["head"])
    payload["store"]["head"] = real_head + 5            # 伪造一个"将来的版本"
    manifest_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    code, _out, err = run("mm-relational", "--kind", "answer", "--from", "top")
    assert code == 3, (code, err)
    assert str(real_head + 5) in err and str(real_head) in err, err
    assert "allow-stale" in err, err

    code, out, err = run("mm-relational", "--kind", "answer", "--from", "top",
                         "--allow-stale")
    assert code == 0, (code, out, err)


# ---------------------------------------------------------------- 3. 快照（最要紧）


def test_the_values_come_from_the_artifact_not_from_the_library(env) -> None:
    """库改了值、制品没改 ⇒ `--from` 读到的必须是**制品那一份**（1），不是 777。"""
    run, store_path = env
    assert run("mm-relational", "--kind", "answer", "--order", "src_id",
               "--select", "src_id,voteup_count", "--into", "snap")[0] == 0

    store = MultiModelStore(store_path)
    try:
        store.put_row(EntityKey("answer", 101),
                      {"author_id": U1, "created_at": 1_770_000_101,
                       "body_text": "回答 101", "voteup_count": 777,
                       "like_count": None, "comment_count": 0})
    finally:
        store.close()

    code, out, err = run("mm-relational", "--kind", "answer", "--from", "snap",
                         "--allow-stale", "--order", "src_id",
                         "--select", "src_id,voteup_count")
    assert code == 0, (code, out, err)
    first = [line.split() for line in out.splitlines() if line.startswith("101")][0]
    assert first == ["101", "1"], (
        "制品读回来的不是它自己那一份 —— 这就是『回库重读』，"
        f"「结果即制品」那句话没落地。实际拿到：{first}（库里的值是 777）")


def test_a_column_the_artifact_does_not_have_is_not_silently_empty(env) -> None:
    """`--where` 点到制品没有的列 ⇒ 3（不是"全不匹配 0 行"）。"""
    run, store_path = env
    assert run("mm-relational", "--kind", "answer", "--select", "src_id",
               "--into", "narrow")[0] == 0
    code, _out, err = run("mm-relational", "--kind", "answer", "--from", "narrow",
                          "--where", "voteup_count > 0")
    assert code == 3, (code, err)
    assert "voteup_count" in err and "不在这份制品里" in err, err


# ---------------------------------------------------------------- 4. --among


def test_among_keeps_only_rows_whose_column_hits_the_keyset(env) -> None:
    run, store_path = env
    assert run("mm-relational", "--kind", "user", "--select", "src_id,url_token",
               "--into", "people")[0] == 0
    # 只留 u1 一个键
    lines = (_results(store_path) / "people.jsonl").read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if json.loads(line)["src_id"] == U1]
    (_results(store_path) / "people.jsonl").write_text("\n".join(kept) + "\n",
                                                      encoding="utf-8")

    code, out, err = run("mm-relational", "--kind", "answer", "--among", "people",
                         "--among-via", "author_id", "--select", "src_id,author_id",
                         "--order", "src_id")
    assert code == 0, (code, out, err)
    assert "u1" in out and "u2" not in out.split("#")[0], out
    assert "留下 2 / 3" in out, out


def test_among_on_an_empty_keyset_returns_zero_rows_not_everything(env) -> None:
    run, store_path = env
    assert run("mm-relational", "--kind", "user", "--into", "nobody")[0] == 0
    (_results(store_path) / "nobody.jsonl").write_text("", encoding="utf-8")

    code, out, err = run("mm-relational", "--kind", "answer", "--among", "nobody",
                         "--among-via", "author_id")
    assert code == 0, (code, out, err)
    assert "匹配 0" in out, out


def test_graph_among_returns_only_edges_with_both_ends_inside(env) -> None:
    run, store_path = env
    assert run("mm-relational", "--kind", "user", "--select", "src_id,url_token",
               "--into", "people")[0] == 0

    code, out, err = run("mm-graph", "--among", "people")
    assert code == 0, (code, out, err)
    edges = [line.split() for line in out.splitlines()
             if line.startswith("u") and len(line.split()) == 2]
    assert edges == [["u1", "u2"], ["u1", "u3"]], out
    assert "共 2 条边" in out and "两端都在" in out, out

    # 把 u2 从集合里删掉 ⇒ 那条边必须消失（这就是"诱导"）
    lines = (_results(store_path) / "people.jsonl").read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if json.loads(line)["src_id"] != U2]
    (_results(store_path) / "people.jsonl").write_text("\n".join(kept) + "\n",
                                                      encoding="utf-8")
    code, out, err = run("mm-graph", "--among", "people")
    assert code == 0, (code, out, err)
    edges = [line.split() for line in out.splitlines()
             if line.startswith("u") and len(line.split()) == 2]
    assert edges == [["u1", "u3"]], ("只有一端在集合里的边不许出现", out)


# ---------------------------------------------------------------- export 第四来源


def test_export_from_a_result_is_the_fourth_source(env, tmp_path) -> None:
    run, store_path = env
    assert run("mm-relational", "--kind", "answer", "--order", "src_id",
               "--select", "src_id,voteup_count", "--into", "top")[0] == 0

    out_dir = tmp_path / "交付"
    code, out, err = run("mm-export", "--from", "top", "--out", str(out_dir))
    assert code == 0, (code, out, err)
    assert "结果 `top` 3 条" in out, out
    data = sorted(out_dir.glob("result-top-*.jsonl"))
    assert len(data) == 1, list(out_dir.iterdir())
    rows = [json.loads(line) for line in data[0].read_text(encoding="utf-8").splitlines()]
    assert [row["src_id"] for row in rows] == ["101", "102", "103"]
    assert [row["voteup_count"] for row in rows] == [1, 2, 3]
    manifest = json.loads(sorted(out_dir.glob("result-top-*.manifest.json"))[0]
                          .read_text(encoding="utf-8"))
    assert manifest["source"]["columns"] == ["kind", "src_id", "voteup_count"]


def test_from_and_at_together_is_refused(env, tmp_path) -> None:
    run, store_path = env
    assert run("mm-relational", "--kind", "answer", "--into", "top")[0] == 0
    code, _out, err = run("mm-export", "--from", "top", "--at", "1",
                          "--out", str(tmp_path / "x"))
    assert code == 3, (code, err)
    assert "不接受 --at" in err, err


def test_from_and_workspace_together_is_refused(env) -> None:
    run, store_path = env
    assert run("mm-relational", "--kind", "answer", "--into", "top")[0] == 0
    code, _out, err = run("mm-relational", "--kind", "answer", "--from", "top",
                          "--workspace", "main")
    assert code == 3, (code, err)
    assert "不能同时给" in err, err
