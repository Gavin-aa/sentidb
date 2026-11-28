"""M3c / N-05：缺陷可筛（`--defect`）＋ `mm-info` 的缺陷读数。

## 这一组钉的是什么

**"仪表盘那个数"与"点进去筛出来的行数"必须相等。** 它们相等的**唯一可靠保证**是判据
只有一份：`sentidb.defects.defect_sets()`。这一组用例只做一件事——把两边的数**对拍**。

三条判据（与既有读数同源）：

| code | 判据 | 同源读数 |
|---|---|---|
| `no_vector` | 可向量化（`store.vector_text` 注册过）的活行没有活向量 | `mm-profile` 的 `missing_projection` |
| `dangling` | 该行**任一**声明外键指向不存在的目标 | `mm-profile` 的 `dangling_fk`（逐列）——行级是它的并集 |
| `multi_version` | 版本账里出现超过一次的**键** | `mm-info` 的「缺陷：」那一行 |
"""
from __future__ import annotations

import re

import pytest

from sentidb import appdb
from sentidb import defects
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8
U1 = f"{1:032x}"


def _make_store(path):
    """`answer/1001` 正常但会被改一次（多版本）；`answer/1002` 外键悬空且没有向量。"""
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    store.put_row(EntityKey("user", U1),
                  {"url_token": "u1", "name": "u1", "headline": "",
                   "follower_count": 0, "answer_count": 2})
    text = "正文 1001"
    store.put(EntityKey("answer", 1001),
              row={"author_id": U1, "question_id": 3001, "body_text": text,
                   "voteup_count": 1, "comment_count": 0, "created_at": 20260301},
              vector=[float(value) for value in model.embed([text])[0]])
    store.put_row(EntityKey("answer", 1002),
                  {"author_id": f"{9:032x}", "question_id": 3001, "body_text": "正文 1002",
                   "voteup_count": 2, "comment_count": 0, "created_at": 20260302})
    store.put(EntityKey("answer", 1001),
              row={"author_id": U1, "question_id": 3001, "body_text": "正文 1001 改过",
                   "voteup_count": 3, "comment_count": 0, "created_at": 20260301},
              vector=[float(value) for value in model.embed(["正文 1001 改过"])[0]])
    store.close()


class Env:
    def __init__(self, app_db, store, cli) -> None:
        self.app_db = app_db
        self.store = store
        self.cli = cli

    def run(self, *argv: str):
        return self.cli(*argv, "--store", str(self.store), "--app-db", str(self.app_db))

    def defect(self, *specs: str):
        return self.run("mm-relational", "--kind", "answer", "--select", "src_id",
                        *[item for spec in specs for item in ("--defect", spec)])

    def info(self):
        return self.run("mm-info")

    def open_store(self):
        from sentidb.multimodel import MultiModelStore

        return MultiModelStore(str(self.store), embedding=HashingEmbedding(dim=DIM))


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
    store = tmp_path / "store"
    _make_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    return Env(app_db, store, cli)


def _ids(out: str) -> list[str]:
    return [line.split()[0] for line in out.splitlines()
            if line and not line.startswith("#") and not line.startswith("answer.")
            and not line.startswith("src_id")]


def _info_defects(out: str) -> str:
    for line in out.splitlines():
        if line.startswith("缺陷："):
            return line
    raise AssertionError(f"mm-info 没有「缺陷：」那一行：{out}")


def test_mm_info_reports_the_three_counts_and_the_column_detail(env):
    code, out, err = env.info()
    assert code == 0, (out, err)
    line = _info_defects(out)
    assert "无向量 1" in line and "悬空 2（按行" in line and "多版本 1" in line, line
    assert "answer.author_id 1" in line and "answer.question_id 2" in line, line


def test_counts_come_from_the_single_judgement_function(env):
    """`mm-info` 的数与 `defects.counts()` 相等（同一个函数，不是各算一遍）。"""
    store = env.open_store()
    try:
        counts = defects.counts(store)
    finally:
        store.close()
    assert counts == {"no_vector": 1, "dangling": 2, "multi_version": 1}, counts
    line = _info_defects(env.info()[1])
    assert f"无向量 {counts['no_vector']}" in line
    assert f"悬空 {counts['dangling']}（按行" in line
    assert f"多版本 {counts['multi_version']}" in line


def test_defect_no_vector_filters_exactly_that_many_rows(env):
    code, out, err = env.defect("no_vector")
    assert code == 0, (out, err)
    assert _ids(out) == ["1002"], out
    assert "本次筛的是 no_vector" in out, out


def test_defect_dangling_is_row_level_and_reports_the_column_detail(env):
    """行级 = 任一外键悬空（1001 的 `question_id` 也悬空 ⇒ 两条都是）；明细仍按列给。"""
    code, out, err = env.defect("dangling")
    assert code == 0, (out, err)
    assert _ids(out) == ["1001", "1002"], out
    assert "悬空 2（按行）" in out and "answer.question_id 2" in out, out


def test_defect_dangling_with_a_column_is_the_narrower_filter(env):
    code, out, err = env.defect("dangling:answer.author_id")
    assert code == 0, (out, err)
    assert _ids(out) == ["1002"], out


def test_defect_multi_version_decodes_the_version_index_key(env):
    """版本索引里的键是**保序编码**（`"0031001"`）：解不回原文就"读数 1、筛出 0 行"。"""
    code, out, err = env.defect("multi_version")
    assert code == 0, (out, err)
    assert _ids(out) == ["1001"], out


def test_defect_is_repeatable_and_means_and(env):
    """`--defect no_vector --defect dangling` = 两条都满足（交集）。"""
    code, out, err = env.defect("no_vector", "dangling")
    assert code == 0, (out, err)
    assert _ids(out) == ["1002"], out
    assert "no_vector + dangling" in out, out


def test_bad_defect_specs_are_usage_errors(env):
    code, out, err = env.defect("nope")
    assert code == 3, (out, err)
    assert "no_vector" in err and "dangling" in err, err
    code, out, err = env.defect("dangling:answer.nope")
    assert code == 3, (out, err)
    assert "answer.nope" in err, err
    code, out, err = env.defect("no_vector:answer.author_id")
    assert code == 3, (out, err)
    assert "逐列" in err, err


def test_without_defect_the_output_has_no_defect_note(env):
    """不给 `--defect` ⇒ 一个字节不变：没有缺陷说明行、分母是活行数。"""
    code, out, err = env.run("mm-relational", "--kind", "answer", "--select", "src_id")
    assert code == 0, (out, err)
    assert "缺陷" not in out, out
    assert _ids(out) == ["1001", "1002"], out
    assert not re.search(r"缺陷：", out), out
