"""R3 / T-26：陈旧读数（`last_write_at`）。

## 这一组钉的四条

1. **它是派生读数，不加列**：`PRAGMA table_info` 前后一致——数据在版本账里，
   加一列就是第二份真值。
2. **分桶边界写进输出**（`# 分桶：30 / 90 / 365 天`），且**各桶之和 == 能算出时间的活行数**。
3. **`--stale N` 只能取桶边界**（取中间值 ⇒ 3），取边界时**数必须等于对应桶之和**。
4. **`last_write_at` 取的是最后一次写入的 `seq`**（再 `put` 一次就变新）。
"""
from __future__ import annotations

import json
import time

import pytest

from sentidb import appdb
from sentidb import staleness
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 8


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for index in range(5):
        text = f"内容 {index}"
        store.put(EntityKey("answer", 1000 + index),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": 1, "comment_count": 0, "created_at": 20260301 + index},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()


class Env:
    def __init__(self, root, app_db, store, alice, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.cli = cli

    def run(self, *extra: str):
        return self.cli("mm-stats", "--store", str(self.store),
                        "--app-db", str(self.app_db), *extra)

    def open_store(self):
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
    return Env(tmp_path, app_db, store, alice, cli)


# ---------------------------------------------------------------- 读数本身


def test_the_buckets_sum_to_the_live_rows_and_the_edges_are_printed(env):
    code, out, err = env.run("--stale")
    assert code == 0, (out, err)
    assert "# 分桶：30 / 90 / 365 天" in out, out
    assert "一年以上" in out and "30 天内" in out, out

    code, out, err = env.run("--stale", "--json")
    assert code == 0, (out, err)
    stale = json.loads(out)["stale"]
    assert sum(item["count"] for item in stale["buckets"]) == stale["total"] == 5, stale


def test_threshold_must_be_a_bucket_edge(env):
    code, out, err = env.run("--stale", "60")
    assert code == 3, (out, err)
    assert "桶边界" in err, err


def test_threshold_count_equals_the_matching_buckets(env):
    code, out, err = env.run("--stale", "365")
    assert code == 0, (out, err)
    code, out, err = env.run("--stale", "365", "--json")
    stale = json.loads(out)["stale"]
    expected = sum(item["count"] for item in stale["buckets"]
                   if item["low_days"] >= 365)
    assert stale["threshold_count"] == expected == 0, stale


def test_last_write_at_moves_forward_when_the_row_is_written_again(env):
    store = env.open_store()
    try:
        before = staleness.last_write_seqs(store)[("answer", "1000")]
        model = HashingEmbedding(dim=DIM)
        store.put(EntityKey("answer", 1000),
                  row={"author_id": f"{2:032x}", "question_id": 3001,
                       "body_text": "改过", "voteup_count": 1, "comment_count": 0,
                       "created_at": 20260901},
                  vector=[float(value) for value in model.embed(["改过"])[0]])
        after = staleness.last_write_seqs(store)[("answer", "1000")]
        others = [seq for (kind, src), seq in staleness.last_write_seqs(store).items()
                  if src != "1000"]
    finally:
        store.close()
    assert after > before, (before, after)
    assert after > max(others), (after, others)


def test_the_reading_adds_no_column(env):
    """**派生读数**：schema 里**没有** last_write_at 这一列（数据一直在版本账里）。

    这条是 T-26 的核心表态：它是读数，不是一列。将来真要"最后抓取时间"，那是**采集侧
    写入**的另一个东西（见 staleness 的模块 docstring）。
    """
    store = env.open_store()
    try:
        declared = {column for kind in store.kinds()
                    for column in store.columns_of(kind)}
    finally:
        store.close()
    assert "last_write_at" not in declared, declared


def test_aged_data_falls_into_the_right_buckets():
    """用注入的 `now` 把年龄推进 400 天：桶边界要真的按天数切。"""
    import tempfile
    import os

    root = tempfile.mkdtemp()
    store_dir = os.path.join(root, "store")
    _make_store(store_dir)
    store = MultiModelStore(store_dir, embedding=HashingEmbedding(dim=DIM))
    try:
        fresh = staleness.live_last_write(store)
        old = staleness.live_last_write(store, now=time.time() + 400 * 86400)
    finally:
        store.close()
    assert fresh["buckets"][0]["count"] == fresh["total"] == 5, fresh
    assert old["buckets"][0]["count"] == 0, old
    assert old["buckets"][-1]["count"] == 5, old          # 一年以上
    assert staleness.threshold_count(old, 365) == 5
    assert staleness.threshold_count(old, 30) == 5

def test_stale_reading_writes_no_files_into_the_library(env):
    """B-01：只读读数跑完之后，**库目录的文件清单逐字不变**。

    `all_rows(kind)` 会对空段的 kind 懒建 0 字节 `<kind>.rows`；`defects` 绕开了这个洞，
    `staleness` 曾经原样踩了一遍。这条断言的是**文件清单**，不是"没报错"。
    """
    def listing():
        return sorted((path.relative_to(env.store).as_posix(), path.stat().st_size)
                      for path in env.store.rglob("*") if path.is_file())

    before = listing()
    code, out, err = env.run("--stale")
    assert code == 0, (out, err)
    after = listing()
    assert after == before, [
        item for item in after if item not in before]
