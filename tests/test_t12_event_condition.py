"""T-12：`--event` 进条件（`mm-relational` / `mm-agg`）。

## 这一组钉的三条

1. **只认已签字**：未知号 / 候选摘要 / 已撤回 ⇒ **3**，消息指向 `--from`。
2. **`--event` × `--workspace` = 取交**（"这个事件在区里的那部分"），两个都是键集，取交没有歧义。
3. **`--event` × `--from` 互斥**（都是行源）。

## 一条对拍（这一组的核心）

**同一个事件，三条命令数出来的条数必须相等**：

```
mm-event --event E-001                       → 成员 N 条
mm-relational --kind answer --event E-001    → 匹配 N 条
mm-agg --kind answer --event E-001 --by …    → 分母 N
```

不等 ⇒ "事件成员"和"关系查询认的成员"是两套口径，与"3 和 4"是同一个错。
"""
from __future__ import annotations

import json

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8
TEXTS = ("数据库系统概论 第一章", "数据库系统概论 第二章", "分布式一致性协议",
         "舆情感知与事件抽取", "向量检索入门", "无关的一句")


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for index, text in enumerate(TEXTS):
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

    def run(self, command: str, *extra: str):
        return self.cli(command, *extra, "--store", str(self.store),
                        "--app-db", str(self.app_db))

    def signed_event(self, name: str = "evt") -> tuple[str, list[str]]:
        code, out, err = self.run("mm-events", "--into", "cand")
        assert code == 0, (out, err)
        from sentidb import result as result_module
        from sentidb.multimodel import MultiModelStore

        store = MultiModelStore(str(self.store), embedding=HashingEmbedding(dim=DIM))
        try:
            result = result_module.read_result(store, "cand")
        finally:
            store.close()
        counts: dict[str, list[str]] = {}
        for row in result.rows:
            counts.setdefault(str(row["event_id"]), []).append(str(row["src_id"]))
        digest = max(counts, key=lambda key: len(counts[key]))
        code, out, err = self.run("mm-event-sign", "--from", "cand", "--cluster", digest,
                                  "--name", name)
        assert code == 0, (out, err)
        return "E-001", sorted(counts[digest])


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


def _matched(out: str) -> int:
    """从 # 全库：匹配 N 条… / # 工作区 …：匹配 N 条… 里取 N。"""
    import re

    for line in out.splitlines():
        if line.startswith("# 全库") or line.startswith("# 工作区"):
            found = re.search(r"匹配 (\d+) 条", line)
            if found:
                return int(found.group(1))
    raise AssertionError(f"没有找到匹配数：{out}")


def _member_count(out: str) -> int:
    """mm-event 的数据行数（表头与 # 说明行不算）——比解析文案可靠。"""
    return len([line for line in out.splitlines()
                if line and not line.startswith("#") and not line.startswith("kind")])


def test_the_three_counts_agree(env):
    """**对拍**：事件成员数 == 关系查询匹配数 == `mm-agg` 的分母。"""
    event_id, src_ids = env.signed_event()

    code, out, err = env.run("mm-event", "--event", event_id)
    assert code == 0, (out, err)
    event_count = _member_count(out)
    assert event_count == len(src_ids), (event_count, src_ids)

    code, out, err = env.run("mm-relational", "--kind", "answer", "--event", event_id,
                             "--limit", "0")
    assert code == 0, (out, err)
    relational_count = _matched(out)

    code, out, err = env.run("mm-agg", "--kind", "answer", "--event", event_id,
                             "--by", "author_id", "--json")
    assert code == 0, (out, err)
    aggregate = json.loads(out)
    # `mm-agg --json` 的分母在 `denominator`（不是 `readings`；M2c 那条纪律就在这里）
    denominator = int(aggregate["denominator"]["rows"])

    assert event_count == relational_count == denominator, (
        event_count, relational_count, denominator, out)


def test_a_candidate_digest_is_refused_by_both_commands(env):
    code, out, err = env.run("mm-events", "--into", "cand")
    assert code == 0, (out, err)
    from sentidb import result as result_module
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(str(env.store), embedding=HashingEmbedding(dim=DIM))
    try:
        result = result_module.read_result(store, "cand")
    finally:
        store.close()
    digest = str(result.rows[0]["event_id"])

    for command, extra in (("mm-relational", ("--kind", "answer")),
                           ("mm-agg", ("--kind", "answer", "--by", "author_id"))):
        code, out, err = env.run(command, *extra, "--event", digest)
        assert code == 3, (command, out, err)
        assert "--from" in err and "签字" in err, (command, err)


def test_a_withdrawn_event_is_refused(env):
    event_id, _ids = env.signed_event("撤回")
    env.run("mm-event-sign", "--event", event_id, "--withdraw")
    code, out, err = env.run("mm-relational", "--kind", "answer", "--event", event_id)
    assert code == 3, (out, err)
    assert "撤回" in err, err


def test_event_and_workspace_are_intersected(env):
    """`--event` × `--workspace` = 取交，且交出来的条数由两条命令一致地给出。"""
    event_id, src_ids = env.signed_event("区里")
    # 建一个区，只放事件成员里的一条
    code, out, err = env.run("mm-workspace", "--create", "w")
    assert code == 0, (out, err)
    connection = appdb.connect(env.app_db)
    try:
        ws_id = str(connection.execute("SELECT ws_id FROM workspace LIMIT 1").fetchone()[0])
    finally:
        connection.close()
    code, out, err = env.run("mm-ws-add", "answer", src_ids[0], "--workspace", ws_id)
    assert code == 0, (out, err)

    code, out, err = env.run("mm-relational", "--kind", "answer", "--event", event_id,
                             "--workspace", ws_id, "--limit", "0")
    assert code == 0, (out, err)
    assert _matched(out) == 1, out


def test_event_and_from_are_mutually_exclusive(env):
    event_id, _ids = env.signed_event("互斥")
    code, out, err = env.run("mm-events", "--into", "cand2")
    assert code == 0, (out, err)
    code, out, err = env.run("mm-relational", "--kind", "answer", "--event", event_id,
                             "--from", "cand2")
    assert code == 3, (out, err)
    assert "--from" in err and "行源" in err, err

    code, out, err = env.run("mm-agg", "--kind", "answer", "--by", "author_id",
                             "--event", event_id, "--from", "cand2")
    assert code == 3, (out, err)
    assert "行源" in err, err
