"""索引树 `order` 的归属与"旧 order 的库"的出路（缺陷 B：前端反馈「`data/mm_demo` 写不了」）。

## 实测的因果链（三步，都不是推测）

1. **`make_mm_demo.py` 不传 `order`** ⇒ 用 `loader.create_multimodel_store` 的缺省
   （= `MultiModelStore` 的 `INDEX_ORDER`）；今天那条缺省是 **255**，而它**曾经是 32**
   （T-l2 把它从 32 提到 255）。
2. **库不记 order**：`commit.json` 的键只有 `committed_rows / format_version / head /
   lengths / next_seq / nodes_next / source_commit_seq / vector_dim`；`schema.json` 是
   `columns / embedding / indexed / vector_text`；**没有** `meta.json`。唯一记着它的是每棵
   `idx-*.btree` 的**文件头**（第 8..12 字节，`<8sIIII` 的第二个字段）。
3. ⇒ 旧工作树里那批 **order=32 的派生索引**（`data/` 整棵**不入库**，`git ls-files data/` = 0）
   配上新代码之后：**任何写路径都拒开**（`UnsupportedFormat`，退 **5**），而 `mm-info` /
   `mm-history` 照常能跑（它们不碰索引）——于是症状看起来像"库是好的、就是写不了"。

## 本轮的裁定：**不改「旧 order 必须拒开」这条契约**（DECISIONS D-68）

那条契约是**既有判据**（`tests/test_relational_engine.py::test_an_index_from_the_old_order_is_refused_with_the_next_step_and_untouched`
与 `tests/test_btree_file.py::test_opening_with_another_order_is_refused`），改它属于改行为
契约 ⇒ 只登记、报告，不在缺陷修复里顺手改。**修的是"新库别再埋这个坑"与"拒开时给的路真的
能走通"**：

* **新库**：`make_mm_demo.py` / 装载器用**当前**缺省 ⇒ 新建的库可写（本文件第 1 条）；
* **旧库**：仍拒开（**不改**），但消息里那两条出路必须**真的可执行**——`rebuild_indexes()`
  与"删掉派生的 `idx-*.btree` 让写路径按当前 order 重建"（本文件第 3 条把两条都跑了）；
* **只读不受影响**：旧 order 的库 `mm-info` / `mm-history` 仍绿（本文件第 2 条）；
* **仓库里那份 demo**（若本地存在）可写（第 4 条；`data/` 不入库 ⇒ 干净副本里 skip）。

## 为什么不是"把 CLI 默认 order 改成 32"

那是用魔法数掩盖问题：默认值一改，**今天用 255 建的那批库**就变成写不了的那一批。
"""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import INDEX_ORDER, MultiModelStore
from sentidb.relational import loader

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "data" / "mm_demo"
OLD_ORDER = 32


def _index_order_of(path) -> int:
    """读一棵树的文件头里记的 order（`<8sIIII` 的第二个字段）。"""
    with open(path, "rb") as handle:
        blob = handle.read(24)
    magic, order, _root, _npages, _flag = struct.unpack("<8sIIII", blob)
    assert magic == b"SDBTREE2", magic
    return order


def _make_old_order_store(path):
    """一个**用旧 order 建的**小多模型库（装载器 schema ⇒ 含 `comment`，绕开 D-66）。"""
    model = HashingEmbedding(dim=8)
    store = loader.create_multimodel_store(path, order=OLD_ORDER, embedding=model)
    for src_id in (1001, 1002):
        text = f"正文 {src_id}"
        store.put(EntityKey("answer", src_id),
                  row={"author_id": "u1", "question_id": 3001, "body_text": text,
                       "voteup_count": 100, "comment_count": 0, "created_at": src_id},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()
    assert _index_order_of(path / "idx-answer-src_id.btree") == OLD_ORDER
    return path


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
def session(tmp_path):
    """一个 `app.db` + 第一个 admin 的 id（绑哪个 store 由用例自己 `_login`）。"""
    app_db = tmp_path / "appdata" / "app.db"
    principal_id = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    return app_db, principal_id


def _login(app_db, principal_id, store) -> None:
    appdb.write_session(app_db, principal_id, store=store)


def test_a_freshly_built_demo_is_writable(tmp_path, cli, session):
    """**新库别再埋这个坑**：`make_mm_demo.py` 新建的库，索引是**当前** order，写路径通。

    这条钉的是**因**：脚本（或它的缺省）哪天再传一个旧 order，这里当场红。
    """
    app_db, principal_id = session
    fresh = tmp_path / "fresh-demo"
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "make_mm_demo.py"),
                           str(fresh)], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert _index_order_of(fresh / "idx-answer-src_id.btree") == INDEX_ORDER, \
        "新建的库必须用当前 INDEX_ORDER 建索引"
    _login(app_db, principal_id, fresh)

    code, out, err = cli("mm-info", "--store", str(fresh), "--app-db", str(app_db))
    assert code == 0, (out, err)
    code, out, err = cli("mm-corpus-delete", "answer", "101", "--yes",
                         "--store", str(fresh), "--app-db", str(app_db))
    assert code == 0, f"新建的库应当可写：{out}{err}"
    assert "已删除语料实体" in out, out


def test_a_store_built_with_an_older_order_stays_readable(tmp_path, cli, session):
    """**不许因为本条修复让任何既有库变得不可读**：旧 order 的库 `mm-info`/`mm-history` 仍绿。"""
    app_db, principal_id = session
    store = _make_old_order_store(tmp_path / "old-store")
    _login(app_db, principal_id, store)

    code, out, err = cli("mm-info", "--store", str(store), "--app-db", str(app_db))
    assert code == 0, (out, err)
    assert "活行 answer：2" in out, out

    code, out, err = cli("mm-history", "answer", "1001", "--json",
                         "--store", str(store), "--app-db", str(app_db))
    assert code == 0, (out, err)
    assert len(json.loads(out)["versions"]) == 1, out


def test_the_refusal_names_executable_ways_out_and_those_ways_work(tmp_path, cli, session):
    """旧 order 的库**仍拒开写**（既有契约），但消息里那两条路**真的能走通**。

    * 写路径 ⇒ **5**，消息含 `rebuild_indexes` 与迁移脚本；
    * 出路 A：`MultiModelStore(path).rebuild_indexes()` ⇒ 写路径 ⇒ **0**；
    * 出路 B：删掉派生的 `idx-*.btree`（索引是派生结构）⇒ 写路径 ⇒ **0**。
    """
    app_db, principal_id = session
    store = _make_old_order_store(tmp_path / "old-store")
    _login(app_db, principal_id, store)

    code, out, err = cli("mm-corpus-delete", "answer", "1001", "--yes",
                         "--store", str(store), "--app-db", str(app_db))
    assert code == 5, f"旧 order 的写路径应当拒开（既有契约）：{out}{err}"
    assert "rebuild_indexes" in err, err
    assert "迁移脚本" in err, err

    # 出路 A：rebuild_indexes() 按**当前** order 重建
    reopened = MultiModelStore(store)
    try:
        assert reopened.rebuild_indexes() > 0, "重建应当有活干"
    finally:
        reopened.close()
    assert _index_order_of(store / "idx-answer-src_id.btree") == INDEX_ORDER
    code, out, err = cli("mm-corpus-delete", "answer", "1001", "--yes",
                         "--store", str(store), "--app-db", str(app_db))
    assert code == 0, f"rebuild_indexes() 之后应当可写：{out}{err}"

    # 出路 B：另一份副本上删掉派生的索引文件（读会退回全表扫，写会按当前 order 重建）
    second = _make_old_order_store(tmp_path / "old-store-2")
    for path in second.glob("idx-*.btree"):
        path.unlink()
    _login(app_db, principal_id, second)
    code, out, err = cli("mm-corpus-delete", "answer", "1002", "--yes",
                         "--store", str(second), "--app-db", str(app_db))
    assert code == 0, f"删掉 idx-*.btree 之后应当可写：{out}{err}"


def test_the_shipped_demo_opens_for_writes(tmp_path, cli, session):
    """**仓库里那份 `data/mm_demo`**（本地存在时）同样可写——它是前端报的那个库。

    `data/` 整棵**不入库**（`git ls-files data/` = 0）⇒ 它只在本地派生出来；干净副本里
    skip。验收含义：把一份**旧的** demo（order=32 的派生索引）留在工作树里就会红——
    那正是缺陷 B 的现场。
    """
    if not (DEMO / "commit.json").is_file():
        pytest.skip(f"本地没有 {DEMO}（它不入库，`python scripts/make_mm_demo.py` 才建）")
    copy = tmp_path / "demo-copy"
    shutil.copytree(DEMO, copy)
    app_db, principal_id = session
    _login(app_db, principal_id, copy)

    code, out, err = cli("mm-info", "--store", str(copy), "--app-db", str(app_db))
    assert code == 0, (out, err)
    # 一次**真的**写路径（不是"删一个不存在的 id"：那种会在开索引之前就短路）
    code, out, err = cli("mm-corpus-delete", "answer", "101", "--yes",
                         "--store", str(copy), "--app-db", str(app_db))
    assert code == 0, f"仓库里那份 demo 应当可写（缺陷 B 的现场）：{out}{err}"
