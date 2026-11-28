"""`mm-ui` 的**唯一写动作**：导出（`sentidb.ui.exporting`）。

## 这一组钉的是什么

研究台原来一条写接口都没有，所以「导出」只能做两种事之一：复制命令（诚实）或者
打一句「已导出 · 演示未落文件」（**假的**）。2026-11-19 改成真做，于是这里要钉四条：

1. **真的落文件**：三件套（数据 / 变量字典 / 出处）都在**约定的那个目录**里；
2. **只写那一个目录**：库目录、`app.db`、仓库里的文件一个都不许动；
3. **数据是真的**：导出的行数与本次查询匹配数一致；
4. **失败要说失败**：坏筛选要回非 0 的 rc 与人话，不许兜成成功。
"""
from __future__ import annotations

import json

import pytest

from sentidb import appdb
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader
from sentidb.ui import exporting, server

DIM = 8


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    store.put_row(EntityKey("user", f"{2:032x}"),
                  {"url_token": "作者", "name": "作者", "headline": "",
                   "follower_count": 0, "answer_count": 4})
    store.put_row(EntityKey("question", 3001),
                  {"title": "这是哪门子问题", "created_at": 20260301,
                   "updated_at": 20260301})
    for index in range(4):
        text = f"正文 {index}"
        store.put(EntityKey("answer", 1000 + index),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": index + 1, "comment_count": 0,
                       "created_at": 20260301 + index},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)
    store = tmp_path / "store"
    _make_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    return {"store": store, "app_db": app_db,
            "base": ["--store", str(store), "--app-db", str(app_db)]}


def test_export_writes_the_three_files_into_the_agreed_directory(env, tmp_path):
    """三件套真的落在 `<store 的父目录>/exports`，且**不**落在库目录里。"""
    out = tmp_path / "exports"
    result = exporting.export(server.run, env["base"], kinds=["answer"],
                              bundle="full", fmt="csv", out_dir=str(out))
    assert result["ok"] is True, result
    assert result["code"] == 0

    names = sorted(one["name"] for one in result["files"])
    assert any(name.endswith(".csv") for name in names), names     # 数据
    assert any(name.endswith(".codebook.csv") for name in names), names  # 变量字典
    assert any(name.endswith(".manifest.json") for name in names), names  # 出处
    # 每个文件的字节数与 sha256 都是**真读出来的**
    for one in result["files"]:
        assert one["bytes"] > 0
        assert len(one["sha256"]) == 64

    # 只写约定目录：库目录里除了制品（.results/ui-export.*）不该冒出导出产物
    assert not (env["store"] / "exports").exists()
    assert not (env["store"] / "交付").exists()

    # 出处里有库身份与提交点（这是"可复现"的凭据，不是装饰）
    manifest = result["manifest"]
    assert isinstance(manifest, dict) and manifest, result
    text = json.dumps(manifest, ensure_ascii=False)
    assert "store_id" in text or "store" in text
    assert "head" in text or "at" in text


def test_export_rows_match_the_query_they_came_from(env, tmp_path):
    """导出的行数 = 这次查询的匹配数（`--limit` 也要真的生效）。"""
    full = exporting.export(server.run, env["base"], kinds=["answer"],
                            bundle="data", fmt="jsonl", out_dir=str(tmp_path / "all"))
    assert full["ok"] is True, full
    data = (tmp_path / "all" / [one["name"] for one in full["files"]
                                if one["name"].endswith(".jsonl")][0])
    assert len([line for line in data.read_text(encoding="utf-8").splitlines() if line.strip()]) == 4

    limited = exporting.export(server.run, env["base"], kinds=["answer"], where="voteup_count > 1",
                               limit=2, bundle="data", fmt="jsonl", out_dir=str(tmp_path / "two"))
    assert limited["ok"] is True, limited
    data = (tmp_path / "two" / [one["name"] for one in limited["files"]
                                if one["name"].endswith(".jsonl")][0])
    assert len([line for line in data.read_text(encoding="utf-8").splitlines() if line.strip()]) == 2


def test_export_accepts_an_explicit_id_list(env, tmp_path):
    """`--from-ids` 那条路：屏幕上"这一页的行"就是靠它导的。"""
    result = exporting.export(server.run, env["base"], ids=["answer/1000", "answer/1002"],
                              bundle="full", fmt="csv", out_dir=str(tmp_path / "ids"))
    assert result["ok"] is True, result
    data = [one["name"] for one in result["files"] if one["name"].endswith(".csv")
            and not one["name"].endswith(".codebook.csv")]
    assert data, result["files"]
    text = (tmp_path / "ids" / data[0]).read_text(encoding="utf-8-sig")
    assert "正文 0" in text and "正文 2" in text
    assert "正文 1" not in text


def test_a_broken_filter_fails_loudly_and_writes_nothing(env, tmp_path):
    """坏筛选必须回非 0 + 人话，且**目录里没有半个文件**（不许留半成品）。"""
    out = tmp_path / "broken"
    result = exporting.export(server.run, env["base"], kinds=["answer"],
                              where="no_such_column > 1", out_dir=str(out))
    assert result["ok"] is False, result
    assert result["code"] != 0
    assert result["error"].strip()
    assert "no_such_column" in result["error"]
    assert not (out.is_dir() and any(out.rglob("*")))


def test_export_refuses_when_the_payload_has_no_store(tmp_path):
    """拿不到库路径 ⇒ 直接拒绝，**不编一条猜的命令**。"""
    result = exporting.export(server.run, [], kinds=["answer"])
    assert result["ok"] is False
    assert result["code"] == 3
    assert "库路径" in result["error"]


def test_export_refuses_an_empty_source(env):
    """什么都没说要导 ⇒ 拒绝（而不是默认导整库）。"""
    result = exporting.export(server.run, env["base"])
    assert result["ok"] is False
    assert result["code"] == 3


def test_the_default_directory_is_a_sibling_of_the_store(env):
    """默认目录是**库的兄弟目录** `exports/`：不写进库里（库是事实来源，不是垃圾桶）。"""
    target = exporting.default_dir(str(env["store"]))
    assert target is not None
    assert target.name == "exports"
    assert target.parent == env["store"].resolve().parent


def test_the_post_endpoint_forwards_the_payload_to_the_exporter(env, tmp_path, monkeypatch):
    """`POST /api/export` 那一层只做三件事：读字段、转类型、交给 `exporting.export`。

    钉它是因为**这一层最容易偷偷加逻辑**：一旦它在服务端自己算"该导哪些行"，
    就出现了第二处真值（页面一套、命令面一套）。所以这里用桩替掉 `exporting.export`，
    断言"转过去的参数与 POST body 一一对应"。
    """
    seen = {}

    def fake(run, base, **kwargs):
        seen["base"] = base
        seen.update(kwargs)
        return {"ok": True, "code": 0}

    monkeypatch.setattr(exporting, "export", fake)
    config = server.Config(str(env["store"]), str(env["app_db"]))
    result = server._export(config, {
        "kinds": ["answer", "article"],
        "where": "voteup_count > 1",
        "limit": "3",
        "bundle": "data",
        "format": "jsonl",
    })
    assert result == {"ok": True, "code": 0}
    assert seen["kinds"] == ["answer", "article"]
    assert seen["where"] == "voteup_count > 1"
    assert seen["limit"] == 3                    # 字符串被转成了 int
    assert seen["bundle"] == "data"
    assert seen["fmt"] == "jsonl"
    assert seen["ids"] is None
    assert seen["base"] == config.base


def test_the_post_endpoint_accepts_an_id_list_too(env, monkeypatch):
    """抽屉走的是 ids 那条：它没有 kinds/where，只有"这一条"。"""
    seen = {}

    def fake(run, base, **kwargs):
        seen.update(kwargs)
        return {"ok": True, "code": 0}

    monkeypatch.setattr(exporting, "export", fake)
    config = server.Config(str(env["store"]), str(env["app_db"]))
    # 前端把「三件套」这一项翻译成 `bundle=full` 再 POST（见 `xio.js` 的 `finishExport`），
    # 所以这里用一个**前端真的会发**的值。
    server._export(config, {"ids": ["answer/1000"], "bundle": "full"})
    assert seen["ids"] == ["answer/1000"]
    assert seen["kinds"] is None
    assert seen["bundle"] == "full"
