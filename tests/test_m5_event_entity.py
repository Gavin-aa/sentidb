"""M5 v1：事件实体化（D-05）——签字 / 列 / 加 / 移 / 撤回 / 取成员。

## 这一组钉的是四条形状

1. **事件 = 冻结的成员名单**（`.results/evt-E-001.jsonl`，`origin="keys"`）；签字后再往库里
   加内容、再换聚类参数，`mm-event --event E-001` 的成员**逐条不变**。
2. **号与摘要解耦**：`E-001` 给人（每库自增），`candidate_id`（成员键集 sha256 前 12 位）
   给机器；两次签同一批成员得到 `E-001`、`E-002`（**不**是同号不同名单）。
3. **修订 = 新版本**（`v2`），v1 制品永不改写；`--dry-run` 一个字节都不写。
4. **撤回 = 标记**，制品保留；撤回之后 `--event` 拒、`mm-event-list` 仍列出。
5. **未签字的候选**要能在 `mm-event-list` 里看出来（"巡"的另一半）。
6. **index 是派生物**：删掉它再跑，输出一样。
"""
from __future__ import annotations

import json

import pytest

from sentidb import appdb
from sentidb import eventstore
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 8
TEXTS = ("数据库系统概论 第一章", "数据库系统概论 第二章", "分布式一致性协议",
         "舆情感知与事件抽取", "向量检索入门", "反面教材：与本组无关的一句")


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

    def open_store(self):
        return MultiModelStore(str(self.store), embedding=HashingEmbedding(dim=DIM))

    def candidate(self, name: str = "cand") -> str:
        """用 `mm-events --into` 造一份候选制品，返回它的名字。"""
        code, out, err = self.run("mm-events", "--into", name)
        assert code == 0, (out, err)
        return name

    def digests(self, name: str = "cand") -> list[tuple[str, int]]:
        store = self.open_store()
        try:
            from sentidb import result as result_module

            result = result_module.read_result(store, name)
        finally:
            store.close()
        counts: dict[str, int] = {}
        for row in result.rows:
            digest = str(row["event_id"])
            counts[digest] = counts.get(digest, 0) + 1
        return sorted(counts.items(), key=lambda item: -item[1])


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


# ---------------------------------------------------------------- 签字 / 冻结


def test_signing_writes_a_frozen_member_list_and_an_audit_row(env):
    env.candidate()
    digest = env.digests()[0][0]
    code, out, err = env.run("mm-event-sign", "--from", "cand", "--cluster", digest,
                             "--name", "数据库")
    assert code == 0, (out, err)
    assert "E-001" in out and "制品：" in out, out

    code, out, err = env.run("mm-event", "--event", "E-001")
    assert code == 0, (out, err)
    rows = [line.split() for line in out.splitlines()
            if line and not line.startswith("#") and not line.startswith("kind")]
    assert rows and all(row[2] == "活" for row in rows), out

    connection = appdb.connect(env.app_db)
    try:
        cmds = [str(row["cmd"]) for row in connection.execute(
            "SELECT cmd FROM audit ORDER BY id")]
    finally:
        connection.close()
    assert "mm-event-sign" in cmds, cmds


def test_the_members_are_frozen_after_signing(env):
    """签字之后**再加内容、再换参数**，成员逐条不变（D-05 验收第 1 条）。"""
    env.candidate()
    digest = env.digests()[0][0]
    env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "冻结")
    before = env.run("mm-event", "--event", "E-001")[1]

    # 往库里再加一条内容
    model = HashingEmbedding(dim=DIM)
    store = env.open_store()
    try:
        text = "数据库系统概论 第三章"
        store.put(EntityKey("answer", 2000),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": 1, "comment_count": 0, "created_at": 20260601},
                  vector=[float(value) for value in model.embed([text])[0]])
    finally:
        store.close()
    after = env.run("mm-event", "--event", "E-001")[1]
    assert before == after, "签字之后的成员列表必须冻住"


def test_the_number_is_decoupled_from_the_digest(env):
    """同一批成员签两次 ⇒ `E-001` 与 `E-002`（号自增，不与摘要同体）。"""
    env.candidate()
    digest = env.digests()[0][0]
    first = env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "一")
    second = env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "二")
    assert first[0] == 0 and second[0] == 0, (first, second)
    assert "E-001" in first[1] and "E-002" in second[1], (first[1], second[1])
    store = env.open_store()
    try:
        record = eventstore.read_record(store, "E-002")
    finally:
        store.close()
    assert record["candidate_id"] == digest, record


# ---------------------------------------------------------------- 修订与撤回


def test_add_and_remove_create_a_new_version_and_keep_v1(env):
    env.candidate()
    digest = env.digests()[0][0]
    env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "改")
    store = env.open_store()
    try:
        v1_before = eventstore.member_keys(store, "E-001")
    finally:
        store.close()

    from sentidb import result as result_module

    store = env.open_store()
    try:
        result_module.write_result(store, command="test", name="extra", origin="keys",
                                   rows=[{"kind": "answer", "src_id": "1999"}],
                                   columns=("kind", "src_id"), synthetic=())
    finally:
        store.close()

    code, out, err = env.run("mm-event-sign", "--event", "E-001", "--add", "extra")
    assert code == 0, (out, err)
    assert "v2" in out and "+1" in out, out
    store = env.open_store()
    try:
        v1_after = eventstore.member_keys(store, "E-001", version=1)
        v2 = eventstore.member_keys(store, "E-001")
    finally:
        store.close()
    assert v1_before == v1_after, "v1 的成员必须与改之前一模一样（冻结）"
    assert ("answer", "1999") in v2 and len(v2) == len(v1_before) + 1


def test_dry_run_writes_nothing(env):
    env.candidate()
    digest = env.digests()[0][0]
    code, out, err = env.run("mm-event-sign", "--from", "cand", "--cluster", digest,
                             "--name", "只看看", "--dry-run")
    assert code == 0, (out, err)
    assert "dry-run" in out, out
    store = env.open_store()
    try:
        assert eventstore.list_records(store) == [], "dry-run 不许写事件记录"
        files = list((store.path / ".events").glob("*.json")) if (
            store.path / ".events").is_dir() else []
        assert files == [], files
    finally:
        store.close()


def test_withdraw_marks_but_keeps_the_record_and_the_artifact(env):
    env.candidate()
    digest = env.digests()[0][0]
    env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "撤回我")

    code, out, err = env.run("mm-event-sign", "--event", "E-001", "--withdraw",
                             "--reason", "判据不通过")
    assert code == 0, (out, err)
    store = env.open_store()
    try:
        record = eventstore.read_record(store, "E-001")
        members = eventstore.member_keys(store, "E-001")     # 制品还在、成员还取得到
    finally:
        store.close()
    assert record["withdrawn"] and record["withdrawn"]["reason"] == "判据不通过"
    assert members, "撤回不删制品"

    code, out, err = env.run("mm-event", "--event", "E-001")
    assert code == 3, (out, err)
    assert "撤回" in err, err

    code, out, err = env.run("mm-event-list")
    assert code == 0, (out, err)
    assert "已撤回" in out, out


def test_a_candidate_digest_is_not_an_event(env):
    """T-12：候选不能冒充事件，消息给出两条出路。"""
    env.candidate()
    digest = env.digests()[0][0]
    code, out, err = env.run("mm-event", "--event", digest)
    assert code == 3, (out, err)
    assert "--from" in err and "mm-event-sign" in err, err


# ---------------------------------------------------------------- 列表与索引


def test_event_list_works_before_the_first_artifact_exists(env):
    """**全新库的第一次调用必须能列**：`.results/` 还不存在时也不许崩。

    这条钉的是一个真实缺陷（2026-11-18 实测发现，且 UI 从没调过这条命令所以一直没暴露）：
    `eventstore.unsigned_candidates()` 在 `.results/` 不存在时**早返回 `[]`**，
    而 `src/sentidb/mmcmd/event_entity.py` 按 `{"candidates": …, "skipped": …}` 取值 ⇒

        TypeError: list indices must be integers or slices, not str

    退出码 1，并往 stderr 吐一段 traceback。后果比"少个功能"重：**任何一个刚建好的库**，
    只要还没跑过 `mm-events --into`，`mm-event-list` 就必然崩 —— 而那正是新库的常态。

    判据只看两件事：**rc=0**（不吐 traceback），以及两份列表都是空的。
    `unsigned_skipped` 也要在：B-02 的规矩是"读不了的制品要**点名**"，
    早返回里少一个键，等于把一个会说话的位置变成 `KeyError`。
    """
    assert not (env.store / ".results").exists(), "夹具前提：这个库还没写过任何制品"
    code, out, err = env.run("mm-event-list", "--json")
    assert code == 0, (out, err)
    assert "Traceback" not in out + err, out + err
    payload = json.loads(out)
    assert payload["events"] == []
    assert payload["unsigned"] == []
    assert payload["unsigned_skipped"] == []


def test_event_list_reports_the_unsigned_candidates(env):
    """**"巡"的另一半**：没签过字的候选必须能从输出里看出来。"""
    env.candidate()
    code, out, err = env.run("mm-event-list")
    assert code == 0, (out, err)
    assert "未签字的候选" in out and " 组" in out, out
    digest = env.digests()[0][0]
    assert digest in out, out

    env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "签了")
    code, out, err = env.run("mm-event-list")
    assert code == 0, (out, err)
    assert digest not in out, "签过字的候选不该再出现在「未签字」那一节"
    # 其余候选**仍然未签**——这正是"巡"要看见的东西（签了一个不等于签完）
    remaining = [item for item, _count in env.digests() if item != digest]
    if remaining:
        assert "未签字的候选" in out and remaining[0] in out, out
    else:
        assert "未签字的候选：0 组" in out, out


def test_the_index_is_derivable(env):
    """删掉 `index.json` 再跑 ⇒ 输出逐字节相同（**没有第二份真相**）。"""
    env.candidate()
    digest = env.digests()[0][0]
    env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "索引")
    before = env.run("mm-event-list")[1]

    events_dir = env.store / ".events"
    (events_dir / "index.json").unlink()
    code, out, err = env.run("mm-event-list")
    assert code == 0, (out, err)
    assert out == before, "索引是派生物：删掉它输出必须一样"

    code, out, err = env.run("mm-event-list", "--rebuild")
    assert code == 0, (out, err)
    assert (events_dir / "index.json").is_file(), "重建要真的写回索引"
    assert env.run("mm-event-list")[1] == before


# ---------------------------------------------------------------- 墓碑


def test_a_member_that_was_deleted_is_listed_and_marked(env):
    """冻结之后某条内容被删（墓碑）⇒ 仍然列出，但标 `库里已删`。"""
    env.candidate()
    digest = env.digests()[0][0]
    env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "有人走了")
    store = env.open_store()
    try:
        members = eventstore.member_keys(store, "E-001")
        victim = members[0]
        store.delete_many([EntityKey(*victim)])
    finally:
        store.close()

    code, out, err = env.run("mm-event", "--event", "E-001")
    assert code == 0, (out, err)
    assert "库里已删" in out, out
    assert victim[1] in out, out

# ================================================================ head 前进（审查 §3 的核心盲区）
#
# 之前整组夹具**全程 head 不变**，于是"库长过之后"这四件事（候选看不见、签字被闸挡、
# 导出被闸挡、重试捞不到未跑条目）一条都没被覆盖。下面先造一个 `_grow`：往库里真的
# 写一条新内容（head +1），再用它重跑那几条路。


def _grow(env, count: int = 1) -> None:
    """**让 head 前进**：往库里写新内容（提交点 +count），不动任何制品。"""
    model = HashingEmbedding(dim=DIM)
    store = env.open_store()
    try:
        for step in range(count):
            text = f"增长出来的新内容 {step}"
            store.put(EntityKey("answer", 5000 + step),
                      row={"author_id": f"{2:032x}", "question_id": 3001,
                           "body_text": text, "voteup_count": 1, "comment_count": 0,
                           "created_at": 20260901 + step},
                      vector=[float(value) for value in model.embed([text])[0]])
    finally:
        store.close()


def test_unsigned_candidates_survive_head_advance(env):
    """B-02：库长过一次之后，"未签字的候选"**不许**变成 0 组（静默）。"""
    env.candidate()
    digest = env.digests()[0][0]
    _grow(env)

    code, out, err = env.run("mm-event-list")
    assert code == 0, (out, err)
    assert "未签字的候选：0 组" not in out, out
    assert digest in out, out


def test_signing_after_head_advance_needs_the_documented_flag(env):
    """B-03：库长过之后签字会被陈旧闸挡，**而消息推荐的 `--allow-stale` 现在真的存在**。"""
    env.candidate()
    digest = env.digests()[0][0]
    _grow(env)

    code, out, err = env.run("mm-event-sign", "--from", "cand", "--cluster", digest,
                             "--name", "长过之后")
    assert code == 3, (out, err)
    assert "--allow-stale" in err, err

    code, out, err = env.run("mm-event-sign", "--from", "cand", "--cluster", digest,
                             "--name", "长过之后", "--allow-stale")
    assert code == 0, (out, err)
    assert "E-001" in out, out


def test_export_from_a_candidate_after_head_advance(env):
    """B-03：`mm-export --from`（交付面）在库长过之后也要能跑。"""
    env.candidate()
    _grow(env)
    target = env.root / "交付"
    code, out, err = env.run("mm-export", "--from", "cand", "--out", str(target))
    assert code == 3, (out, err)
    assert "--allow-stale" in err, err
    code, out, err = env.run("mm-export", "--from", "cand", "--out", str(target),
                             "--allow-stale")
    assert code == 0, (out, err)


def test_withdraw_is_not_silently_dropped_on_the_from_form(env):
    """B-05：`--from … --withdraw` 以前**静默丢掉撤回、签了一个新事件**（rc 0）。"""
    env.candidate()
    digest = env.digests()[0][0]
    code, out, err = env.run("mm-event-sign", "--from", "cand", "--cluster", digest,
                             "--name", "A", "--withdraw")
    assert code == 3, (out, err)
    assert "--event" in err, err
    store = env.open_store()
    try:
        assert eventstore.list_records(store) == [], "被拒的调用不该写出任何事件"
    finally:
        store.close()


def test_a_no_change_revise_on_v2_writes_no_audit(env):
    """B-06：v2 及以后的无变化 revise **不许**写出假审计行 + 假回执。"""
    env.candidate()
    digest = env.digests()[0][0]
    env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "改")
    store = env.open_store()
    try:
        member = eventstore.member_keys(store, "E-001")[0]
        from sentidb import result as result_module

        result_module.write_result(store, command="test", name="extra2", origin="keys",
                                   # 一个**不在名单里**的新键（否则第一步 revise 本身就是"没变化"）
        rows=[{"kind": member[0], "src_id": "7777"}],
                                   columns=(), synthetic=())
    finally:
        store.close()

    def audit_count() -> int:
        connection = appdb.connect(env.app_db)
        try:
            return len(list(connection.execute(
                "SELECT id FROM audit WHERE cmd = 'mm-event-sign'")))
        finally:
            connection.close()

    code, out, err = env.run("mm-event-sign", "--event", "E-001", "--add", "extra2")
    assert code == 0, (out, err)
    before = audit_count()
    assert "v2" in out, out

    code, out, err = env.run("mm-event-sign", "--event", "E-001", "--add", "extra2")
    assert code == 0, (out, err)
    assert "没有变化" in out, out
    assert audit_count() == before, "无变化的修订写了一条不存在的审计"
    store = env.open_store()
    try:
        versions = len(eventstore.read_record(store, "E-001")["versions"])
    finally:
        store.close()
    assert versions == 2, versions


def test_version_one_receipt_matches_its_members(env):
    """B-08：`--version 1` 的回执 / JSON / 尾行都必须说 **v1**（不是最新版）。"""
    env.candidate()
    digest = env.digests()[0][0]
    env.run("mm-event-sign", "--from", "cand", "--cluster", digest, "--name", "版本")
    store = env.open_store()
    try:
        from sentidb import result as result_module

        result_module.write_result(store, command="test", name="extra3", origin="keys",
                                   rows=[{"kind": "answer", "src_id": "1999"}],
                                   columns=(), synthetic=())
    finally:
        store.close()
    env.run("mm-event-sign", "--event", "E-001", "--add", "extra3")

    code, out, err = env.run("mm-event", "--event", "E-001", "--version", "1", "--json")
    assert code == 0, (out, err)
    document = json.loads(out)
    assert document["version"] == 1, document
    assert len(document["members"]) == 5, document

    code, out, err = env.run("mm-event", "--event", "E-001", "--version", "1")
    assert code == 0, (out, err)
    assert "v1" in out and "v2" not in out.split("#")[-1], out
