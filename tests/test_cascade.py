"""级联删除（`sentidb.cascade`）的用例：R1–R6 逐条钉住。

## 夹具里为什么要有"别人"

级联最容易写错的地方是**边界** ✗：一句"删用户就删他的东西" ✓ 写下去很容易变成
"**把相关的都删了**" ✗ —— 而"相关"与"拥有"是两件事 ✓。所以夹具里放两个用户，
而且每一种关系都放一份**别人的** ✓：

| 谁 | 有什么 |
|---|---|
| u0（要删的） | 1 条回答 ✓ 1 篇文章 ✓ 1 个想法 ✓ 1 条**自己写的**评论（在别人的回答下）✓ 一条关注边 ✓ |
| u1（不动的） | 一条回答 ✓ 一条**写在 u0 回答下的**评论 ✓ |

⇒ 删 u0 之后：u1 的**回答**必须还在 ✓，而他那条评论**必须跟着走** ✓（R3 的现场 ✓）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from sentidb import cascade  # noqa: E402
from sentidb.embedding.hashing import HashingEmbedding  # noqa: E402
from sentidb.identity import EntityKey  # noqa: E402
from sentidb.multimodel import MultiModelStore  # noqa: E402
from sentidb.relational.loader import create_multimodel_store  # noqa: E402

DIM = 4


def uid(i: int) -> str:
    return f"{i + 1:032x}"


@pytest.fixture
def store(tmp_path):
    s = create_multimodel_store(tmp_path / "mm", embedding=HashingEmbedding(DIM))
    for i, name in ((0, "me"), (1, "other")):
        s.put_row(EntityKey("user", uid(i)),
                  {"url_token": f"u{i}", "name": name, "headline": ""})
    # u0 的内容（R1）+ u1 的一条回答（不动的 ✓）
    s.put(EntityKey("answer", 101),
          row={"author_id": uid(0), "voteup_count": 10, "body_text": "u0 的回答",
               "question_id": 1, "created_at": 101, "comment_count": 0},
          vector=[1.0, 0.0, 0.0, 0.0])
    s.put(EntityKey("answer", 201),
          row={"author_id": uid(1), "voteup_count": 20, "body_text": "u1 的回答",
               "question_id": 1, "created_at": 201, "comment_count": 0},
          vector=[0.0, 1.0, 0.0, 0.0])
    s.put(EntityKey("article", 301),
          row={"author_id": uid(0), "title": "u0 的文章", "excerpt": "正文",
               "created_at": 301}, vector=[0.0, 0.0, 1.0, 0.0])
    s.put(EntityKey("pin", 401),
          row={"author_id": uid(0), "body_text": "u0 的想法", "created_at": 401},
          vector=[0.0, 0.0, 0.0, 1.0])
    # 评论：501 是 u0 写的（挂在 **u1 的回答**下 ✓）、502 是 u1 写的（挂在 **u0 的回答**下 ✓）
    s.put(EntityKey("comment", 501),
          row={"answer_id": 201, "author_id": uid(0), "body_text": "u0 的评论",
               "created_at": 501, "like_count": 0},
          vector=[0.5, 0.5, 0.0, 0.0])
    s.put(EntityKey("comment", 502),
          row={"answer_id": 101, "author_id": uid(1), "body_text": "u1 在 u0 回答下",
               "created_at": 502, "like_count": 0},
          vector=[0.5, 0.0, 0.5, 0.0])
    s.put_edge("follow", uid(0), uid(1))
    yield s
    s.close()


def ids(store, kind) -> set:
    return {key.src_id for key, _row in store.all_rows(kind)}


def test_deleting_a_user_takes_his_content_and_his_edges(store):
    """R1 + R2 + R4 ✓ —— 他写的、以及他的关注边 ✓。"""
    report = cascade.delete_user(store, EntityKey("user", uid(0)))
    assert ids(store, "user") == {uid(1)}, "他自己没了、别人还在 ✓"
    assert ids(store, "answer") == {201}, "他的回答走了、别人的留着 ✓"
    assert ids(store, "article") == set(), "文章走了 ✓"
    assert ids(store, "pin") == set(), "想法走了 ✓"
    # ⚠️ 这条断言 2026-10-10 修过一次 ✓：R3 原先**静默不生效** ✗（`src_id` 的类型
    # 按 kind 不同 ✓ —— 一边 int 一边 str 就比不相等 ✓）⇒ 当时 502 还在 ✓，
    # 我照着"错的行为"写了期望 ✗。R3 修好之后 502 也走 ✓ ⇒ 期望改成空集 ✓。
    assert ids(store, "comment") == set(), (
        "他写的那条走 R2 ✓、别人写在他回答下的那条走 R3 ✓ —— 两条都该没 ✓")
    assert store.edge_count("follow") == 0, "关注边跟着走 ✓（R4 ✓）"
    assert report["answers"] == 1 and report["articles"] == 1 and report["pins"] == 1
    assert report["comments"] == 1


def test_a_comment_on_his_answer_goes_too(store):
    """**R3** ✓：别人写在他回答下的评论，随那条回答一起走 ✓。

    这是**新**规则 ✓ —— `comments.answer_id` 故意没有外键 ✓（评论按回答 id 独立抓来 ✓），
    所以没有任何外键会替你级联到评论 ✗。不做 R3 ⇒ 留下一批指向"已经不存在的回答"的
    评论 ✓，而那**什么都不会报错** ✗。
    """
    report = cascade.delete_user(store, EntityKey("user", uid(0)))
    assert ids(store, "comment") == set(), "502（挂在 u0 回答下的）必须也走 ✓"
    assert report["comments_on_answers"] == 1, "报告里要把它**单独**念出来 ✓"
    assert report["comments"] == 1, "R2 与 R3 是两件事，不许混成一个数 ✓"


def test_a_comment_he_wrote_on_someone_elses_answer_goes_but_the_answer_stays(store):
    """**R2 的边界** ✓：他写在**别人**回答下的评论跟着走 ✓，而**那条回答留下** ✓。

    写成"把他评论过的回答也删了" ✗ 就是越界 ✓ —— 拥有与相关是两件事 ✓。
    """
    cascade.delete_user(store, EntityKey("user", uid(0)))
    assert 201 in ids(store, "answer"), "u1 的回答不许被牵连 ✓"
    assert 501 not in ids(store, "comment"), "u0 写的那条评论走了 ✓"


def test_other_users_content_is_untouched(store):
    """**反向**：不动的人一条都不许少 ✓。"""
    cascade.delete_user(store, EntityKey("user", uid(0)))
    assert ids(store, "user") == {uid(1)}
    assert ids(store, "answer") == {201}


def test_it_is_one_commit(store, monkeypatch):
    """**R5** ✓：一条批 = 一个提交点 ✓ —— 分开提交的话，崩在中间会留下一半 ✓。"""
    calls = []
    original = MultiModelStore._write_commit

    def counting(self, committed):
        calls.append(committed)
        return original(self, committed)

    monkeypatch.setattr(MultiModelStore, "_write_commit", counting)
    cascade.delete_user(store, EntityKey("user", uid(0)))
    assert len(calls) == 1, f"整个级联应当只提交一次，实际 {len(calls)} 次 ✗"


def test_nothing_references_the_deleted_entities(store):
    """**R6** ✓：删完不许留下引用已删实体的行 ✓。"""
    report = cascade.delete_user(store, EntityKey("user", uid(0)))
    assert report["dangling_refs"] == [], f"留下了悬空引用：{report['dangling_refs']}"
    assert store.verify().ok, "I-MODEL 也要仍然 ok ✓"


def test_the_checker_actually_finds_dangling_refs(store):
    """**证明 R6 那条检查不是恒真的** ✓。

    故意只删用户**自己**、不走级联 ✗ ⇒ 他的回答/文章/想法/评论立刻变成悬空引用 ✓
    ⇒ 检查器必须**找得到**它们 ✓。不写这条的话，`references_to` 写成 `return []`
    也照样"通过" ✗ —— 那正是这个项目反复记的「判据恒真」✗。
    """
    store.delete_many([EntityKey("user", uid(0))])          # 故意只删他自己 ✗
    dangling = cascade.references_to(store, [EntityKey("user", uid(0))])
    columns = {item[2] for item in dangling}
    assert "author_id" in columns, f"他署名的那些内容应当被报出来：{dangling}"
    assert len(dangling) >= 4, f"回答 + 文章 + 想法 + 评论 ⇒ 至少 4 条：{dangling}"


def test_deleting_a_user_without_content_is_fine(store):
    """**边界**：一个什么都没有的用户 ✓ —— 只删他自己 ✓，不许报错 ✗、不许多删 ✓。"""
    store.put_row(EntityKey("user", uid(9)),
                  {"url_token": "empty", "name": "空的", "headline": ""})
    report = cascade.delete_user(store, EntityKey("user", uid(9)))
    assert report["entities"] == 1 and report["rows_deleted"] == 1
    assert report["dangling_refs"] == []
    assert ids(store, "answer") == {101, 201}, "别人的东西一条都不许动 ✓"


def test_the_plan_separates_owned_from_derived(store):
    """计划里"他自己写的评论"与"别人写在他回答下的"是**两格** ✓ —— 报告要分开念 ✓。"""
    plan = cascade.plan_user_deletion(store, EntityKey("user", uid(0)))
    assert [k.src_id for k in plan["comment"]] == [501], "R2 ✓"
    assert [k.src_id for k in plan["comment_on_answers"]] == [502], "R3 ✓"
