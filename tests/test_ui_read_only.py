"""关系视图（`GET /api/workspace` 的 `graph` 那一块）**只读**：一个字节都不许写进 `<store>/.results`。

## 这一组盯的是什么

`views._network_among_of` 原来是"**先落制品、再就地裁它**"：制品不存在就 `mm-agg … --into NAME
--force` 把它写进 `<store>/.results/`，然后把同一份文件用 `open(target, "w")` **截到前 30 行**。
两个后果都不是"性能"层面的：

1. **读路径写盘**：`server.py:18-21` 自己写着"读命令不写盘"，GET 一屏却凭空造出文件；
2. **毁掉交付物**：`--into` 造出来的制品带 manifest 指纹（`mm-repro --check` 认的那份），
   就地截断之后文件与档案对不上 ⇒ 那份制品从此判"不同"。

所以这里的判据不在"数对不对"，而在"**盘上一个字节都没动**"：

* `test_the_graph_screen_leaves_no_dot_results_behind`：库原本没有 `.results/` ⇒ 请求后**仍然没有**；
* `test_an_existing_artifact_survives_the_graph_screen_byte_identical`：盘上**已经**有一份同名的、
  比 `NETWORK_TOP` 行更多的制品 ⇒ 请求后**逐字节不变**，且 `mm-repro --check` 仍判"相同"。

两条都**不**牺牲输出：同一组用例里顺带断言 `nodes` / `edges` 与"这 30 位之间真有边"的样子，
免得"只读"被偷换成"只读但不给数据"。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader
from sentidb.ui import server, views

#: 作者数**必须比 `NETWORK_TOP` 多**：那份制品要"比视图要的前 30 行多"，截断才看得出来。
AUTHORS = views.NETWORK_TOP + 2
#: 每位作者几条回答：条数相同 ⇒ 名次只按 `src_id` 定，结果可复现。
ANSWERS_PER_AUTHOR = 3


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot(directory: Path) -> dict[str, tuple[int, str]]:
    """目录快照：`名字 → (字节数, sha256)`。目录不在 ⇒ `{}`（"没有"也是一种状态）。"""
    if not directory.is_dir():
        return {}
    return {item.name: (item.stat().st_size, _hash(item))
            for item in sorted(directory.iterdir()) if item.is_file()}


def _build_store(path: Path) -> None:
    """40 位作者 × 3 条回答 + 一张有环的关注图（`i → i+1`、`i → i+3`、一条自环）。

    关注图要**在这 30 位之内**才有边可画：环保证每个人至少有一条边落在前 30 位里。
    """
    model = HashingEmbedding(dim=8)
    store = loader.create_multimodel_store(path, embedding=model)
    answer_id = 1000
    for index in range(AUTHORS):
        author = f"{index + 1:032x}"
        store.put_row(EntityKey("user", author),
                      {"url_token": f"u{index + 1}", "name": f"作者{index + 1}",
                       "headline": "", "follower_count": index,
                       "answer_count": ANSWERS_PER_AUTHOR})
        for turn in range(ANSWERS_PER_AUTHOR):
            text = f"正文 {index}-{turn}"
            store.put(EntityKey("answer", answer_id),
                      row={"author_id": author, "question_id": 3001, "body_text": text,
                           "voteup_count": turn + 1, "comment_count": 0,
                           "created_at": 20260301 + turn},
                      vector=[float(value) for value in model.embed([text])[0]])
            answer_id += 1
    store.put_row(EntityKey("question", 3001),
                  {"title": "这一屏的问题", "created_at": 20260301, "updated_at": 20260301})
    for index in range(AUTHORS):
        here = f"{index + 1:032x}"
        store.put_edge("follow", here, f"{(index + 1) % AUTHORS + 1:032x}")
        store.put_edge("follow", here, f"{(index + 3) % AUTHORS + 1:032x}")
    store.put_edge("follow", f"{1:032x}", f"{1:032x}")        # 自环：边集里它也是一条边
    store.close()


@pytest.fixture
def zone(tmp_path, monkeypatch):
    """一个建好区、区内放满回答的库（沿用 `tests/test_ui.py::env` 的建法）。"""
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)
    store = tmp_path / "store"
    _build_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    base = ["--store", str(store), "--app-db", str(app_db)]

    code, out, err = server.run(["mm-workspace", "--create", "w", *base])
    assert code == 0, (out, err)
    code, out, _err = server.run(["mm-workspace", "--list", "--json", *base])
    ws_id = next(item["ws_id"] for item in json.loads(out)["items"] if not item["main"])
    ids = tmp_path / "ids.txt"
    ids.write_text("\n".join(f"answer {1000 + index}"
                             for index in range(AUTHORS * ANSWERS_PER_AUTHOR)) + "\n",
                   encoding="utf-8")
    code, out, err = server.run(["mm-ws-add", "--workspace", ws_id, "--ids", str(ids),
                                 *base])
    assert code == 0, (out, err)
    return {"store": store, "app_db": app_db, "base": base, "ws_id": ws_id,
            "results": store / ".results"}


def _graph_screen(zone, **kwargs) -> dict:
    """**请求关系视图那一屏**：`/api/workspace` 的 `only=graph`（与路由同一个入口）。"""
    payload = views.workspace(server.run, zone["base"], zone["ws_id"], kind="answer",
                              only="graph", **kwargs)
    return payload["network"]


def _assert_real_graph(network: dict) -> None:
    """只读**不许**变成"不给数据"：节点与边都得是真读数。"""
    assert network["code"] == 0, network.get("error")
    assert network["nodes"], network
    assert len(network["nodes"]) == views.NETWORK_TOP, len(network["nodes"])
    assert network["edges"], "这 40 位之间的关注环应该画出边来，不是空图"
    assert network["edges_total"] == len(network["edges"])
    assert network["nodes_total"] == len(network["nodes"])
    # 边的两端都在节点里（诱导子图的定义）
    seats = {node["src_id"] for node in network["nodes"]}
    for left, right in network["edges"]:
        assert left in seats and right in seats, (left, right)


# ---------------------------------------------------------------- ① 原本没有 .results


def test_the_graph_screen_leaves_no_dot_results_behind(zone):
    assert not zone["results"].exists(), "夹具本身就不该有制品目录"

    network = _graph_screen(zone)
    _assert_real_graph(network)

    assert not zone["results"].exists(), (
        "关系视图在 <store>/.results 里造了东西："
        f"{sorted(item.name for item in zone['results'].iterdir())}")
    # 那个"这次是不是新落了一份制品"的旗标必须诚实：这条路上从来没有新制品。
    assert network["rebuilt"] is False, network
    assert network["artifact"] is None and network["artifact_path"] is None, network


# ---------------------------------------------------------------- ② 制品已存在：逐字节不变


def _view_name(zone) -> str:
    """这一屏这份键集的制品名（同一条 `mm-agg --json` 推出来的那个名字）。"""
    code, out, err = server.run(["mm-agg", "--json", *zone["base"], "--workspace",
                                 zone["ws_id"], "--kind", "answer", "--by", "author_id",
                                 "--measure", "count"])
    assert code == 0, (out, err)
    document = json.loads(out)
    assert len(document["groups"]) == AUTHORS, len(document["groups"])
    return views._network_artifact_name(zone["ws_id"], "answer", document, None,
                                        views.NETWORK_TOP)


def _deliver(zone, name: str) -> Path:
    """**用户自己的显式动作**：`mm-agg … --into <name> --force` 落一份带 manifest 的交付物。"""
    code, out, err = server.run(["mm-agg", *zone["base"], "--workspace", zone["ws_id"],
                                 "--kind", "answer", "--by", "author_id", "--measure",
                                 "count", "--into", name, "--force"])
    assert code == 0, (out, err)
    target = zone["results"] / (name + ".jsonl")
    assert target.is_file(), sorted(item.name for item in zone["results"].iterdir())
    return target


def test_an_existing_artifact_survives_the_graph_screen_byte_identical(zone):
    """盘上已有一份**同名**制品（比视图要的前 30 行多）⇒ 请求后逐字节不变。"""
    target = _deliver(zone, _view_name(zone))
    before = _snapshot(zone["results"])
    before_bytes = target.read_bytes()
    assert len(before_bytes.splitlines()) == AUTHORS > views.NETWORK_TOP, (
        "这份制品必须比这一屏要的前 30 行多，否则'截断'根本看不出来")

    network = _graph_screen(zone)
    _assert_real_graph(network)

    assert target.read_bytes() == before_bytes, "制品被就地改写了（截断那个 bug）"
    assert _snapshot(zone["results"]) == before, (
        f"请求前后 .results 变了：{sorted(item.name for item in zone['results'].iterdir())}")
    # 制品在盘上 ⇒ 名字照实报出来（但本视图没读它、更没改它）
    assert network["artifact"] == target.name[: -len(".jsonl")]
    assert network["artifact_path"] == str(target)
    assert network["rebuilt"] is False

    # 那个 bug 的**用户可见**判据：档案与内容必须仍然判"相同"。
    code, out, err = server.run(["mm-repro", "--check", str(target), *zone["base"]])
    assert code == 0, f"`mm-repro --check` 判不同了（制品与 manifest 对不上）：{out}{err}"


def test_a_foreign_deliverable_in_dot_results_is_untouched(zone):
    """`.results/` 里已经有一份**别人的**交付物 ⇒ 请求前后"文件集合 + 每个文件的内容"都不变。"""
    deliverable = _deliver(zone, "deliverable_keep")
    before = _snapshot(zone["results"])

    network = _graph_screen(zone)
    _assert_real_graph(network)

    after = _snapshot(zone["results"])
    assert set(after) == set(before), (
        f"文件集合变了：多了 {sorted(set(after) - set(before))}，"
        f"少了 {sorted(set(before) - set(after))}")
    assert after == before, "有文件的内容变了"
    code, out, err = server.run(["mm-repro", "--check", str(deliverable), *zone["base"]])
    assert code == 0, f"交付物与它的 manifest 对不上了：{out}{err}"


# ---------------------------------------------------------------- ③ 不许留下"被裁过的"制品


def test_the_graph_screen_leaves_no_half_baked_artifact(zone):
    """这一屏**要么不落制品，要么落一份完整的**——"裁到前 30 行"的制品就是 bug 本体。

    旧实现就是在这里毁东西的：`mm-agg --into` 刚按 32 组写完（manifest 也按 32 行写好指纹），
    紧接着同一份文件被 `open(target, "w")` 截成 30 行 ⇒ 文件与随身档案对不上，`mm-repro --check`
    从此判"不同"。**这份制品是别人 `--into` 出来的交付物，不是这一屏的缓存。**
    """
    network = _graph_screen(zone)
    _assert_real_graph(network)

    results = zone["results"]
    if not results.is_dir():
        return                                    # 修好之后走这一条：这一屏根本不落盘
    for data in sorted(results.glob("*.jsonl")):
        rows = [line for line in data.read_text(encoding="utf-8").splitlines()
                if line.strip()]
        assert len(rows) == AUTHORS, (
            f"{data.name} 的行数 {len(rows)} != 这份键集的 {AUTHORS} 组：制品被截断了")
        code, out, err = server.run(["mm-repro", "--check", str(data), *zone["base"]])
        assert code == 0, (
            f"{data.name} 与它的 manifest 对不上（`mm-repro --check` 退 {code}）：{out}{err}")

