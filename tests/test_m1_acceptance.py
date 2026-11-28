"""D-01 / M1 的**最终判据**（规划 §5.3）：三条链，全部走真 CLI 与真库。

| 用例 | 判据说的是 |
|---|---|
| `test_a1_events_to_participants_to_what_they_wrote` | 事件 → 参与者 → 他们写的东西 → 导出（四步链） |
| `test_a2_a_group_table_can_be_fed_back` | 按作者分组 → 取前 5 → 取这 5 个人写的回答 |
| `test_a3_every_producer_can_be_exported` | 六个生产者各自 `--into`，`mm-export --from` + `mm-repro --check` 都能过 |

三条都**必须能红**：断的是链上的性质，不是"命令跑完没报错"。另外几条是 C5 自己
必须钉住的东西（事件号是成员集摘要、分组表喂回 `_reason_of` 不许 KeyError、
`--bundle data` 只有一个文件）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.mmcmd import aggregate as agg
from sentidb.mmcmd import events as events_module
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 4
USERS = ("u1", "u2", "u3", "u4", "u5", "u6")
#: 每个作者两条回答：12 行 / 6 个作者 ⇒ 基数 0.5（恰好过 --by 的 0.5 闸，不触发）。
ANSWERS = {101 + index: USERS[index // 2] for index in range(12)}


def _new_store(path: Path) -> MultiModelStore:
    return loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))


def build_fixture(store_path: Path) -> None:
    """6 个用户（u1→u2 一条关注）+ 12 条 answer（每人两条、向量两两正交）。

    正交向量 ⇒ `--similarity 0.9` 下每条各自成一个事件（事件号只由成员集决定，
    这一份夹具因此可以把"同一集 → 同一个号"与"改成员 → 号变"分开考）。
    """
    store = _new_store(store_path)
    try:
        for token in USERS:
            store.put_row(EntityKey("user", token),
                          {"url_token": token, "name": token, "headline": "",
                           "follower_count": 0, "answer_count": 0})
        for index, (src_id, author) in enumerate(ANSWERS.items()):
            axis = index % DIM
            vector = [1.0 if position == axis else 0.0 for position in range(DIM)]
            store.put(EntityKey("answer", src_id),
                      row={"author_id": author, "created_at": 1_770_000_000 + src_id,
                           "body_text": f"回答 {src_id}", "voteup_count": 10 * index,
                           "like_count": None, "comment_count": 0},
                      vector=vector)
        store.put_edge("follow", EntityKey("user", "u1"), EntityKey("user", "u2"))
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
    """`(run, 库路径, 输出根目录)`；`run` 自动补 `--store` / `--app-db`。"""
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

    return run, store_path, tmp_path


def _manifest(store_path: Path, name: str) -> dict:
    path = store_path / ".results" / f"{name}.jsonl.manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _result_rows(store_path: Path, name: str) -> list[dict]:
    path = store_path / ".results" / f"{name}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _export_manifest(out: Path) -> dict:
    return json.loads(next(out.glob("*.manifest.json")).read_text(encoding="utf-8"))


# ================================================================ A-1


def test_a1_events_to_participants_to_what_they_wrote(env, tmp_path) -> None:
    """**A-1**：事件 → 参与者 → 他们写的东西 → 导出。

    五条断言对应规划 §5.3 的五点：
    ① 四步全 0；② 事件制品每行一个成员、各有 `event_id` 且键不重复；
    ③ `people` 的键集 == 事件的 `author_id` 集（双向）；④ `theirs` 与手算对拍；
    ⑤ 链上每一份 manifest 的 `store.head` 是同一个数。
    """
    run, store_path, _root = env
    assert run("mm-events", "--similarity", "0.9", "--into", "ev")[0] == 0
    assert run("mm-rekey", "--from", "ev", "--via", "author_id",
               "--kind", "user", "--into", "people")[0] == 0
    assert run("mm-relational", "--kind", "answer", "--among", "people",
               "--among-via", "author_id", "--select", "src_id,author_id",
               "--into", "theirs")[0] == 0
    out = tmp_path / "交付-a1"
    assert run("mm-export", "--from", "theirs", "--out", str(out))[0] == 0

    ev_rows = _result_rows(store_path, "ev")
    # ① 事件是**成员行**：每条内容恰好一行，每行都有事件号。
    assert len(ev_rows) == len(ANSWERS), ev_rows
    assert all(row.get("event_id") for row in ev_rows), ev_rows
    keys = [(row["kind"], row["src_id"]) for row in ev_rows]
    assert len(keys) == len(set(keys)), "同一个成员出现在两行里"

    # ② people = 事件的作者集（两个方向都断：不许多、不许少）
    author_ids = {str(row["author_id"]) for row in ev_rows}
    people_keys = {str(row["src_id"]) for row in _result_rows(store_path, "people")}
    assert people_keys == author_ids, (people_keys, author_ids)

    # ③ theirs == "全库 answer 里 author_id ∈ people"（手算对拍）
    theirs = _result_rows(store_path, "theirs")
    assert {str(row["src_id"]) for row in theirs} == set(map(str, ANSWERS)), theirs
    assert {str(row["author_id"]) for row in theirs} <= people_keys

    # ③-b **判别力**（审查 A-1）：上面那条在 `people` == 全部作者时，
    # `--among` **完全失效也会通过**（12 条作者集恰好就是 people）。
    # 所以再取一个**真子集**：只有 u1 一个人 ⇒ 期望恰好 2 条（u1 的两条回答）。
    # `--among` 若被忽略，这里会得到 12 条。
    assert run("mm-relational", "--kind", "user", "--where", "url_token = 'u1'",
               "--into", "only_u1")[0] == 0
    assert run("mm-relational", "--kind", "answer", "--among", "only_u1",
               "--among-via", "author_id", "--select", "src_id,author_id",
               "--into", "narrow")[0] == 0
    narrow = _result_rows(store_path, "narrow")
    assert len(narrow) == 2, f"`--among` 只给了 u1，却取出 {len(narrow)} 条"
    assert {str(row["author_id"]) for row in narrow} == {"u1"}, narrow

    # ④ 链上每一份 manifest 的 head 都是同一个数（第 4 份来自 mm-export）
    heads = {_manifest(store_path, name)["store"]["head"]
             for name in ("ev", "people", "theirs")}
    heads.add(_export_manifest(out)["store"]["head"])
    assert heads == {_manifest(store_path, "ev")["store"]["head"]}, heads


# ================================================================ A-2


def test_a2_a_group_table_can_be_fed_back(env) -> None:
    """**A-2**：按作者分组 → 取前 5 → 取这 5 个人写的回答。

    `top` 是**实体维度**分组 ⇒ `origin="rows"` / `kind="user"`，天然可回灌；
    `five` 是 `mm-relational --from top --order=-count` 的结果，必须带 `author_id`；
    第三步的 0 行不是错，但这一份夹具里那 5 个人**都有**回答，所以必须是 10 行。
    """
    run, store_path, _root = env
    assert run("mm-agg", "--by", "author_id", "--measure", "count",
               "--into", "top")[0] == 0
    assert run("mm-relational", "--kind", "user", "--from", "top",
               "--order=-count", "--limit", "5", "--into", "five")[0] == 0
    assert run("mm-relational", "--kind", "answer", "--among", "five",
               "--among-via", "author_id", "--into", "theirs2")[0] == 0

    top = _result_rows(store_path, "top")
    assert len(top) == len(USERS), top
    for row in top:
        assert row["kind"] == "user", row
        assert row["src_id"] == row["subject_id"] and row["subject_kind"] == "user", row
        assert isinstance(row["count"], int) and row["count"] == 2, row
    top_manifest = _manifest(store_path, "top")
    assert top_manifest["rows"]["origin"] == "rows", top_manifest["rows"]

    five = _result_rows(store_path, "five")
    assert len(five) == 5, five
    assert [row["count"] for row in five] == [2, 2, 2, 2, 2], five
    # 并列时 tie-break = src_id 升序 ⇒ 恰好是 u1..u5
    assert [str(row["src_id"]) for row in five] == list(USERS[:5]), five

    theirs = _result_rows(store_path, "theirs2")
    expected = {str(src_id) for src_id, author in ANSWERS.items() if author in USERS[:5]}
    assert {str(row["src_id"]) for row in theirs} == expected, theirs

    # 反例守卫：`--among` 给一份**空**制品 ⇒ 0 行，不是全表。
    (store_path / ".results" / "nobody.jsonl").write_text("", encoding="utf-8")
    nobody_manifest = _manifest(store_path, "five")
    nobody_manifest["rows"]["columns"] = []
    nobody_manifest["rows"]["synthetic"] = []
    nobody_manifest["result"]["n_rows"] = 0
    (store_path / ".results" / "nobody.jsonl.manifest.json").write_text(
        json.dumps(nobody_manifest, ensure_ascii=False), encoding="utf-8")
    code, out, _err = run("mm-relational", "--kind", "answer", "--among", "nobody",
                          "--among-via", "author_id")
    assert code == 0 and "匹配 0" in out, (code, out)


# ================================================================ A-3


def test_a3_every_producer_can_be_exported(env, tmp_path) -> None:
    """**A-3**：六个生产者各自 `--into` + `mm-export --from`。

    断三件事：导出条数 == 制品的 `result.n_rows`；导出的 `store.head` == 制品的
    `store.head`；`mm-repro --check` 对每一份制品判「相同」（文件名修正为的就是这条）。
    """
    run, store_path, _root = env
    producers = {
        "agg": ("mm-agg", "--by", "author_id", "--measure", "count"),
        "events": ("mm-events", "--similarity", "0.9"),
        "graph": ("mm-graph", "--seed", "u1", "--hops", "1"),
        "vector": ("mm-vector", "--vector", "1,0,0,0", "-k", "3"),
        "relational": ("mm-relational", "--kind", "answer", "--select",
                       "src_id,voteup_count"),
        # 换身份那份要一份**有 author_id**的源：用事件制品（它就是成员行）。
        "rekey": ("mm-rekey", "--from", "probe_events", "--via", "author_id",
                  "--kind", "user"),
    }
    for name, argv in producers.items():
        code, out, err = run(*argv, "--into", f"probe_{name}")
        assert code == 0, (name, code, out, err)

    for name, _argv in producers.items():
        out_dir = tmp_path / f"交付-a3-{name}"
        code, out, err = run("mm-export", "--from", f"probe_{name}", "--out",
                             str(out_dir))
        assert code == 0, (name, code, out, err)
        artifact = _manifest(store_path, f"probe_{name}")
        exported = _export_manifest(out_dir)
        assert exported["store"]["head"] == artifact["store"]["head"], (name, exported, artifact)
        data = next(out_dir.glob("*.jsonl"))
        rows = [line for line in data.read_text(encoding="utf-8").splitlines() if line]
        assert len(rows) == artifact["result"]["n_rows"], (name, len(rows), artifact)

        path = store_path / ".results" / f"probe_{name}.jsonl"
        code, out, err = run("mm-repro", "--check", str(path))
        assert code == 0 and "相同" in out, (name, code, out, err)

    # 反例守卫：制品里出现一列 manifest 没声明的名字 ⇒ 5，且不写任何文件。
    victim = store_path / ".results" / "probe_relational.jsonl"
    lines = victim.read_text(encoding="utf-8").splitlines()
    payload = json.loads(lines[0])
    payload["bogus_column"] = 1
    lines[0] = json.dumps(payload, ensure_ascii=False)
    victim.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_dir = tmp_path / "交付-a3-bad"
    code, _out, err = run("mm-export", "--from", "probe_relational", "--out", str(out_dir))
    assert code == 5 and "bogus_column" in err, (code, err)
    assert not out_dir.exists() or not any(out_dir.iterdir()), list(out_dir.iterdir())


# ================================================================ C5 自己的锚点


def test_event_id_is_a_digest_of_the_member_keys(env) -> None:
    """同一成员集 ⇒ 同一个号（两次跑相同）；改一个成员 ⇒ 号变。"""
    run, store_path, _root = env
    assert run("mm-events", "--similarity", "0.9", "--json")[0] == 0
    first = json.loads(run("mm-events", "--similarity", "0.9", "--json")[1])
    second = json.loads(run("mm-events", "--similarity", "0.9", "--json")[1])
    ids_first = [event["event_id"] for event in first["events"]]
    ids_second = [event["event_id"] for event in second["events"]]
    assert ids_first == ids_second
    assert all(isinstance(value, str) and len(value) == 12 for value in ids_first)

    def candidate(kind: str, src_id) -> events_module._Candidate:
        return events_module._Candidate(kind=kind, src_id=src_id,
                                        created_at=0.0, vector=(1.0, 0.0, 0.0, 0.0))

    base = [candidate("answer", 101), candidate("answer", 102)]
    assert events_module._event_id(base) == events_module._event_id(list(reversed(base)))
    assert events_module._event_id(base) != events_module._event_id(base[:1])
    # 两个不同的成员集不许撞号（"把拼接串当 sort 键"会撞，这里钉住）
    assert events_module._event_id([candidate("answer", 101), candidate("answer", 102)]) \
        != events_module._event_id([candidate("answer", 1), candidate("answer", 102)])


def test_into_writes_one_row_per_member(env) -> None:
    run, store_path, _root = env
    code, out, err = run("mm-events", "--similarity", "0.9", "--into", "evw")
    assert code == 0, (code, err)
    rows = _result_rows(store_path, "evw")
    assert len(rows) == len(ANSWERS), rows
    assert {row["src_id"] for row in rows} == set(map(str, ANSWERS)), rows
    assert "# 制品：" in out, out


def test_group_rows_do_not_crash_the_reason_of_missing_columns(env) -> None:
    """**§3.4 的 KeyError 守卫**：分组表喂回来时 `kind_columns["group"]` 不存在。

    直接把一份 `kind="group"` 的组交给 `_reason_of`（模拟旧实现里那个裸下标），
    它必须给一句话而不是 traceback；端到端再跑一次 `--from` 一份组表。
    """
    group = agg._Group(key=("answer",), count=3)
    group.kinds["group"] = 3
    text = agg._reason_of(group, "count", ("group",), {}, {})
    assert isinstance(text, str) and text in (
        "这一类行没有这一列", "这一列在这类行上全空", "这一组里这一列全空"), text

    run, store_path, _root = env
    assert run("mm-agg", "--by", "kind", "--measure", "count",
               "--into", "probe_groups")[0] == 0
    assert _manifest(store_path, "probe_groups")["rows"]["origin"] == "groups"
    code, out, err = run("mm-agg", "--from", "probe_groups", "--measure", "p50:count")
    assert code == 0, (code, out, err)
    assert "KeyError" not in err, err


def test_folding_a_result_equals_folding_the_store(env) -> None:
    """`--from` 的**正确性锚**：同一批行，两条路的每组计数相等。"""
    run, store_path, _root = env
    assert run("mm-relational", "--kind", "answer", "--select",
               "src_id,author_id,voteup_count,created_at", "--into", "rowsrc")[0] == 0
    store_code, store_out, store_err = run("mm-agg", "--kind", "answer",
                                          "--by", "author_id", "--measure", "count",
                                          "--json")
    from_code, from_out, from_err = run("mm-agg", "--from", "rowsrc", "--by",
                                       "author_id", "--measure", "count", "--json")
    assert (store_code, from_code) == (0, 0), (store_err, from_err)
    store_payload = json.loads(store_out)
    from_payload = json.loads(from_out)
    store_counts = {tuple(group["key"].items()): group["count"]
                    for group in store_payload["groups"]}
    from_counts = {tuple(group["key"].items()): group["count"]
                   for group in from_payload["groups"]}
    assert from_counts == store_counts, (from_counts, store_counts)


def test_where_filters_before_grouping_and_the_denominator_says_so(env) -> None:
    run, _store_path, _root = env
    code, out, err = run("mm-agg", "--kind", "answer", "--where", "voteup_count >= 60",
                         "--by", "kind", "--measure", "count")
    assert code == 0, (code, out, err)
    assert "过滤：" in out and "scanned = " in out, out
    # 101..112 的 voteup = 0,10,…,110 ⇒ >=60 的是 107..112 六条
    assert "answer  6" in out, out


def test_bundle_data_writes_one_file_and_says_it_is_not_a_deliverable(env, tmp_path) -> None:
    run, _store_path, _root = env
    out = tmp_path / "只数据"
    code, text, err = run("mm-export", "--kind", "answer", "--out", str(out),
                          "--bundle", "data")
    assert code == 0, (code, err)
    files = sorted(path.name for path in out.iterdir())
    assert len(files) == 1 and files[0].endswith(".jsonl"), files
    assert "这不是交付物" in text and "没有变量字典" in text, text
    assert "三件套：数据 + 变量字典 + 出处" not in text, text
