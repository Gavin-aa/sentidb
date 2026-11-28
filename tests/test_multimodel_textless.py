"""Task 19（spec §6.2 的三条裁定）：**没有文本的实体**、**零向量**、与三条路的口径。

## 缺陷（真库实测，不是推的）

在 `build/mm_real/mm` 上跑三种顺序：

    graph_first      | 41 1131 214 243 | 10
    relational_first | 41  243 214   0 | 10
    vector_first     | ValueError: 零向量没有方向，余弦相似度无定义
                       （库里那 23 条向量**全是 0**）

那 23 条**恰好就是**三个文本列全空的那些实体（6 条 answer + 17 条 pin）——因为
`load_all_multimodel` 对**每一个**可向量化 kind 的实体都算向量（**不看文本是否为空**），
而 `HashingEmbedding` 对空串给的是全 0（没有方向）。链条的起点因此在**装载路径**上，
而不在查询路径上。

## 三条裁定与它们的落点

| 裁定 | 落点 | 一句话 |
|---|---|---|
| ① "可向量化"按**实体**判 | `loader.load_all_multimodel` + `verify()` | 没有文本 ⇒ 不该有向量行，`verify()` 也不该要求它有 |
| ② 零向量在**扫描路径**上跳过 | `_vector_first` / `_score` | "没有方向的向量"在相似度检索里**不可能是候选**——跳过是语义精确的 |
| ③ 但**点名**取一条零向量仍报错 | `_cosine`（一个字不动） | "扫描时跳过"与"点名时报错"是**两件事** |

## 每条判据先问一句"什么样的错实现也能让它通过？"

1. **"没有向量行"对一个"根本没写向量"的实现恒真**——所以每条都配**正面读数**：
   有文本的那些实体**必须**在向量投影里（`hits("vector") == 5`、逐个身份比对）。
2. **"`verify()` 不报缺口"对一个"什么都不验"的实现恒真**——所以钉 `checked`
   （验了几条）与 `hits("row")`（行投影答了几条），并要求**完整**的缺口集合为空。
3. **"没有文本就放行"对一个"缺向量一律放行"的实现恒真**——所以有**三条反例**：
   有文本却缺向量（照样报缺口）、老库没记口径（不敢放行）、没有行（不敢放行）。
   这一条是本 Task 最要紧的一格：笼统放行会让"行倒了、向量没落"这一整类缺口**消失**。
4. **"口径记在盘上"对一个"只改了内存属性"的实现恒真**——所以**关掉再开**读一次，
   并且断言它**等于装载器那一份**（`MM_VECTOR_TEXT`），不另立一套。
"""
from __future__ import annotations

import json

import pytest

from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import (ROW_PROJECTION, VECTOR_PROJECTION, MultiModelStore, _cosine,
                                expected_projections)
from sentidb.relational import loader
from sentidb.relational.loader import MM_VECTOR_TEXT

# ---------------------------------------------------------------- 夹具口径
#
# 四个可向量化的 kind **各有一条没有文本的实体**（这是本 Task 的要害：光有 answer
# 那一条的话，"按 kind 判"的实现只要给 answer 打个补丁就全绿）：

TEXTED_ANSWER, TEXTLESS_ANSWER, ANSWER_WITH_TEXTLESS_QUESTION = 100, 101, 102
TEXTED_QUESTION, TEXTLESS_QUESTION, BY_ANSWER_QUESTION = 500, 501, 502
TEXTED_ARTICLE, TEXTLESS_ARTICLE = 200, 201
TEXTED_PIN, TEXTLESS_PIN = 300, 301
FOLLOWER = "u0"
FOLLOWEES = ("u3", "u5")

#: 有文本的那些实体（= 该有向量行的**恰好**这一批，逐条写出来而不是数个数：
#: 数个数的话，"少一条、多一条"会互相抵消）。
TEXTED = frozenset({
    EntityKey("answer", TEXTED_ANSWER),
    EntityKey("answer", ANSWER_WITH_TEXTLESS_QUESTION),
    EntityKey("question", TEXTED_QUESTION),
    EntityKey("article", TEXTED_ARTICLE),
    EntityKey("pin", TEXTED_PIN),
})
#: 没有文本的那些实体（= **不欠**向量投影的那一批）。
TEXTLESS = frozenset({
    EntityKey("answer", TEXTLESS_ANSWER),
    EntityKey("question", TEXTLESS_QUESTION),
    EntityKey("question", BY_ANSWER_QUESTION),   # 问题 502：搭它那条回答有正文、标题空
    EntityKey("article", TEXTLESS_ARTICLE),
    EntityKey("pin", TEXTLESS_PIN),
})
#: 行投影里的全部实体：4 个用户 + 3 问题 + 3 回答 + 2 文章 + 2 想法。
ROW_ENTITIES = 4 + 3 + 3 + 2 + 2
#: 图投影里还有 2 条边（`follow` 实体）——`verify()` 的键集合是**并集**。
FOLLOW_ENTITIES = len(FOLLOWEES)


def _write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _textless_raw(tmp_path):
    """一个最小的 `raw/`：四个可向量化 kind 各有一条**没有文本**的实体。"""
    raw = tmp_path / "raw"
    raw.mkdir()
    _write_json(raw / f"{FOLLOWER}__followees_p0.json",
                {"data": [{"id": who} for who in FOLLOWEES]})
    # 有正文的回答 + 有标题的问题
    _write_json(raw / "a1__answer_detail_p0.json",
                {"id": TEXTED_ANSWER, "content": "<p>有正文的回答</p>",
                 "voteup_count": 900, "created_time": 1, "updated_time": 2,
                 "question": {"id": TEXTED_QUESTION, "title": "有标题的问题"},
                 "author": {"id": "u3"}})
    # **正文是空串**的回答（`html_to_text("") == ""`）+ **标题是空串**的问题
    _write_json(raw / "a2__answer_detail_p0.json",
                {"id": TEXTLESS_ANSWER, "content": "",
                 "voteup_count": 800, "created_time": 3, "updated_time": 4,
                 "question": {"id": TEXTLESS_QUESTION, "title": ""},
                 "author": {"id": "u3"}})
    # 正文有、**标题空**：这一条让"没有文本的**问题**"与"没有文本的回答"分开，
    # 一个"只给 answer 打补丁"的实现在这里当场露出（问题 502 会被报成缺口）。
    _write_json(raw / "a3__answer_detail_p0.json",
                {"id": ANSWER_WITH_TEXTLESS_QUESTION, "content": "<p>另一条有正文的</p>",
                 "voteup_count": 700, "created_time": 5, "updated_time": 6,
                 "question": {"id": BY_ANSWER_QUESTION, "title": ""},
                 "author": {"id": "u4"}})
    _write_json(raw / "u1__articles_p0.json",
                {"data": [{"id": TEXTED_ARTICLE, "title": "文章", "excerpt": "摘要",
                           "author": {"id": "u4"}, "created": 7, "updated": 8},
                          {"id": TEXTLESS_ARTICLE, "title": "", "excerpt": "",
                           "author": {"id": "u4"}, "created": 9, "updated": 10}]})
    _write_json(raw / "u1__pins_p0.json",
                {"data": [{"id": TEXTED_PIN, "author": {"id": "u5"},
                           "content": [{"own_text": "块一"}]},
                          {"id": TEXTLESS_PIN, "author": {"id": "u5"},
                           "content": [{"own_text": ""}]}]})
    return raw


@pytest.fixture
def loaded(tmp_path):
    """走**生产那条路**建库并装载：`create_multimodel_store` + `load_all_multimodel`。"""
    raw = _textless_raw(tmp_path)
    store = loader.create_multimodel_store(tmp_path / "mm",
                                           embedding=HashingEmbedding(128))
    loader.load_all_multimodel(store, raw)
    yield store, raw
    store.close()


def _strip_vector_text(path):
    """把一个库的 `vector_text` 段删掉——**老库的形状**（Task 14 迁出来的真库就这样）。

    这是夹具，不是"改被测代码"：`schema.json` 是那个库自己的元信息，而"老库没有
    这一段"是**合法的常态**（`create` 的 docstring 写着它一个字都不写）。
    """
    meta = path / "schema.json"
    payload = json.loads(meta.read_text(encoding="utf-8"))
    payload.pop("vector_text", None)
    meta.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


# ================================================================ 裁定①：装载路径


def test_the_loader_does_not_give_a_vector_to_an_entity_without_text(loaded):
    """**没有文本的实体不该有向量行**；有文本的一个都不许少（裁定①，装载侧）。

    断的是**完整的身份集合**（`== TEXTED`），不是条数：条数相等而"少一条、多一条"
    的实现照样过，而它恰好是最可能的那一种（把某一列当成了文本列）。
    """
    store, _raw = loaded
    assert set(store.vector_live_rows()) == set(TEXTED), (
        "向量行该**恰好**落在有文本的那些实体上：多一条 = 又给空文本算了零向量，"
        "少一条 = 把有文本的实体误判成'没有东西可向量化'")
    for key in sorted(TEXTLESS, key=lambda k: (k.kind, str(k.src_id))):
        assert store._has_vector(key) is False, (
            f"{key} 没有文本 ⇒ 它不欠向量投影（`put` 都没调过它那一份向量）")
    # 正面读数：有文本的那些**真的**在向量投影里（不是"投影是空的"）。
    for key in sorted(TEXTED, key=lambda k: (k.kind, str(k.src_id))):
        assert store._has_vector(key) is True, f"{key} 有文本，却少了向量"


def test_the_loader_still_writes_the_row_and_the_commit_is_one_per_entity(loaded, tmp_path):
    """走 `put_row` 不等于"少写了什么"：行、索引、提交计数都照旧（裁定①，另一面）。

    * **行在**：没有文本的实体照样有行投影（它只是不欠**向量**那一个投影）；
    * **索引在**：`voteup_count` 那一列照样查得到（`put_row` 会更新每一个索引）；
    * **一次提交**：`counts["puts"]` 数的是**实体**（14 条实体 = 一个实体一次提交）。

    只断"没有向量行"的话，一个"干脆不写这条实体"的实现也能过——而那会让
    `relational_first` 少一个候选（**静默**少返回），比零向量那件事更坏。
    """
    store, raw = loaded
    textless = store.get_row(EntityKey("answer", TEXTLESS_ANSWER))
    assert textless is not None, "没有文本 ≠ 没有这一行"
    assert textless["body_text"] == "" and textless["voteup_count"] == 800
    hits = store.scan_index("answer", "voteup_count", 800, 801)
    assert {row["src_id"] for _key, row in store.scan_index(
        "answer", "voteup_count", 700, 1000)} == {
            TEXTED_ANSWER, TEXTLESS_ANSWER, ANSWER_WITH_TEXTLESS_QUESTION}, hits

    fresh = loader.create_multimodel_store(tmp_path / "again",
                                           embedding=HashingEmbedding(128))
    try:
        counts = loader.load_all_multimodel(fresh, raw)
    finally:
        fresh.close()
    assert counts["puts"] == ROW_ENTITIES, (
        "`puts` 数的是实体（一个实体一次提交），与走哪个提交入口无关")


# ================================================================ 裁定①：verify()


def test_verify_does_not_ask_a_textless_entity_for_a_vector(loaded):
    """`verify()` 的 `gaps` 里**没有**它们，而且它**真的验过**（裁定①，校验侧）。

    两半缺一不可：

    * **完整**的缺口集合为空（不是 `any(...)`）＋ `structural` 为空 ⇒ 那一批实体
      没有被报成缺 `vector`；
    * **正面读数**：`checked` = 全部实体（行 14 + 图 2）、`hits("row")` = 14、
      `hits("vector")` = **5**（有文本的那些）⇒ 这个校验不是"什么都没看"。
      `hits("vector")` 恰好 5 这一条同时钉住"没有文本的实体**不进 hits**"：
      它们不是"验过了有向量"，是"本来就不欠"。
    """
    store, _raw = loaded
    report = store.verify()
    assert report.gaps == (), str(report)
    assert report.structural == (), str(report)
    assert report.unverified == (), str(report)
    assert report.ok and report.fully_verified, str(report)
    assert report.checked == ROW_ENTITIES + FOLLOW_ENTITIES, str(report)
    assert report.hits("row") == ROW_ENTITIES, str(report)
    assert report.hits("vector") == len(TEXTED), str(report)

    for key in sorted(TEXTLESS, key=lambda k: (k.kind, str(k.src_id))):
        one = store.verify(key)
        assert list(one.gaps) == [], f"{key} 没有文本 ⇒ 它不欠 vector：{one}"
        assert one.ok, str(one)
        assert one.hits("row") == 1, "它照样要在行投影里答过话"


def test_an_entity_with_text_and_no_vector_is_still_a_gap(loaded):
    """**反例一**：有文本、却没有向量行 ⇒ **照样报缺口**（裁定①不是"缺向量就放行"）。

    这是本文件最要紧的一格。笼统放行（"缺向量一律不算缺口"）会让"行倒了、向量没落"
    这一整类缺口**消失**，而那正是 I-MODEL 唯一要抓的东西（`test_oracle.py` 的判据 2
    钉的就是它）。

    构造方式用的是公开接口：`put_row` 写一条**有正文**的回答，就是不写向量。
    """
    store, _raw = loaded
    key = EntityKey("answer", 999)
    store.put_row(key, {"body_text": "有正文却没算向量", "author_id": "u3",
                        "voteup_count": 950})
    one = store.verify(key)
    assert [gap.missing for gap in one.gaps] == [("vector",)], str(one)
    assert not one.ok
    assert store.verify().gaps != (), "整库那一次也要报出来"


def test_an_old_library_does_not_excuse_a_missing_vector(loaded, tmp_path):
    """**反例二**：库上**没记**向量文本列（老库）⇒ **不敢放行**，缺口照报。

    这是"按实体判"必须配上"口径记在盘上"的现场：校验器不知道哪一列是文本时，
    唯一安全的答案是退回"可向量化的实体都要有向量行"。把它读成"没有文本"会让
    **每一个**缺向量的实体都被放行——一个**静默全绿**的校验。
    """
    store, _raw = loaded
    path = store.path
    store.close()
    _strip_vector_text(path)

    again = MultiModelStore(path, embedding=HashingEmbedding(128))
    try:
        assert again.vector_text == {}, "老库读作『一条口径都不知道』，不是『没有文本』"
        again.put_row(EntityKey("answer", 999),
                      {"body_text": "", "author_id": "u3", "voteup_count": 950})
        one = again.verify(EntityKey("answer", 999))
        assert [gap.missing for gap in one.gaps] == [("vector",)], (
            f"老库不知道哪一列是文本 ⇒ 不敢放行：{one}")
        # 连那些**真的**没有文本的实体也一样（它们在这里已经是老数据了）。
        assert [gap.missing for gap in again.verify(
            EntityKey("answer", TEXTLESS_ANSWER)).gaps] == [("vector",)]
    finally:
        again.close()


def test_without_a_row_the_question_is_not_even_asked(loaded):
    """**反例三**：行投影里没有这一条 ⇒ **不敢放行**（"有没有文本"无从得知）。

    这一格用私有判定直接问（公开接口走不到：行段里没有行、向量段里也不会有——
    `put` 两条一起写、`put_row` 只写行）。留着它是因为它挡的是"把
    `_nothing_to_vectorize` 写成 `column is None → True` 或 `rows 为空 → True`"，
    而那两种写法都会让**缺行**的实体顺带把 `vector` 那一格也豁免掉。
    """
    store, _raw = loaded
    key = EntityKey("answer", TEXTLESS_ANSWER)
    live = store._live_rows(["answer"])
    assert store._nothing_to_vectorize(key, live) is True, "前提：它真的没有文本"
    assert store._nothing_to_vectorize(key, {}) is False, "行都没有 ⇒ 不敢说它没有文本"
    assert store._nothing_to_vectorize(EntityKey("user", "u0"), live) is False, (
        "`user` 不可向量化、也不在口径里 ⇒ 不是这里管的事")


# ================================================================ 裁定①：口径的来源


def test_the_recorded_vector_text_is_the_loader_own_mapping(loaded, tmp_path):
    """库上记的那份口径**来自装载器那一份**，而且**落了盘**（关掉再开读一次）。

    不这样钉的话，"只改了内存属性"的实现照样全绿——而校验发生在**另一个进程**里
    （CLI 那次 `mm-hybrid --verify`），它只能从 `schema.json` 读。
    """
    store, _raw = loaded
    path = store.path
    store.close()
    again = MultiModelStore(path)
    try:
        assert again.vector_text == MM_VECTOR_TEXT, (
            "库上记的必须是装载器算向量用的那一份（两处各写一份，早晚会不一样）")
    finally:
        again.close()


def test_the_loader_refuses_to_skip_in_a_library_that_cannot_excuse_it(loaded, tmp_path):
    """老库 + 有"没有文本的实体"的一次装载 ⇒ **当场报错**，不写一个自己都验不过的库。

    这是"写侧按 A 判、校验侧按 B 放行"那一格的守门人：装载器要跳过一条没有文本的
    实体，而库上没记下"哪一列是文本"——继续写下去的后果不是报错，是 `verify()`
    把那一批实体报成缺口，而**两边都不说为什么**。
    """
    store, raw = loaded
    path = store.path
    store.close()
    _strip_vector_text(path)

    again = MultiModelStore(path, embedding=HashingEmbedding(128))
    try:
        with pytest.raises(ValueError, match="向量文本列\\*\\*没有记下\\*\\*"):
            loader.load_all_multimodel(again, raw)
    finally:
        again.close()


def test_expected_projections_is_still_per_kind(loaded):
    """`expected_projections` **仍是按 kind 的**（本 Task 刻意**没**改它）。

    计划里有一句"必须同时改两处：逐实体的'该有哪些投影'，与缺口汇总"。**那一句是错的**：

    * `expected_projections(kind)` 回答的是"**这个 kind** 的实体该有哪些投影"，它同时也是
      `put()` 的入口校验与 `unverified`（"这个 kind 有没有接上向量投影的提供者"）的依据。
      把它改成按实体判，`unverified` 会少报一整类（"库还没有一条向量"这件事再也说不出），
      而 `tests/test_i_model.py::test_expected_projections_agrees_with_the_identity_registries`
      钉着它按 kind 的那张表。
    * "这一条实体欠不欠"是**另一件事**，落点在 `verify()` 的逐实体循环里
      （`_nothing_to_vectorize`）。

    所以这一条同时钉两头：表没变（按 kind），而**同一张表**下的两条实体给出不同答案。
    """
    store, _raw = loaded
    assert expected_projections("answer") == (ROW_PROJECTION, VECTOR_PROJECTION)
    assert expected_projections("follow") == ("graph",)
    report = store.verify()
    assert report.unverified == (), (
        "库里有向量、有边、有 nodes 映射 ⇒ 一个名字都不该留在『该验而未验』里")
    assert store.verify(EntityKey("answer", TEXTED_ANSWER)).hits("vector") == 1
    assert store.verify(EntityKey("answer", TEXTLESS_ANSWER)).hits("vector") == 0
    assert store.verify(EntityKey("answer", TEXTLESS_ANSWER)).gaps == ()


# ================================================================ 裁定②：三条路同一个口径
#
# 这一段是**规格里那句"① 不是可选的"的唯一现场**：真库里那 23 条零向量的赞同数是
# 3 / 1 / 17，**全都 ≤ 100**，于是它们被另外两条路的 `voteup_count > min_voteup`
# 筛掉了——"两种跑得通的顺序结果逐条相同"因此**看不出问题**。夹具里那条**没有文本、
# 赞同数又达标**（800 > 100）的回答正是真库缺的那一格。


def test_the_three_orders_agree_when_a_candidate_has_no_text(loaded):
    """**没有文本、赞同数达标**的候选 ⇒ 三条路**都跳过它、结果逐条相同**（裁定①②）。

    这是本 Task 真正要的读数。逐条断四样，缺一条就有一个错实现能过：

    * **它确实是候选**：`relational_part(...)` 里 2 条（100 与 101）——"不在结果里"与
      "不在候选里"必须分得开，否则"跳过"与"根本没把它收进来"分不开；
    * **三条路的结果逐条相同**（`[100]`，且**都没有** 101）：只断"vector_first 跑通"的话，
      另外两条路照旧抛（那是"①+②、没做 `_score`"的实际读数），"三种顺序结果相同"
      这条核心判据**并没有修好**，只是把分歧从一条路搬到了另外两条路；
    * **打分的条数是真读数**：关系侧两条路各打了 1 条分（2 个候选里跳过 1 个），
      `vector_first` 给全库 5 条活向量打分——`vector_scored` 报的是**真的打了几条**，
      不是 `m` / `n_live`（否则"跳过"发生时读数就是假的）；
    * **它没有向量行**（裁定①，另一条路已经钉过，这里再钉一次"跳过"的**原因**）。
    """
    store, _raw = loaded
    assert len(store.relational_part(follower=FOLLOWER, min_voteup=100)) == 2, (
        "夹具前提：没有文本的那条回答**赞同数达标**、作者也被关注（否则这一格是空前提）")
    assert store.get_row(EntityKey("answer", TEXTLESS_ANSWER))["voteup_count"] == 800

    got = {}
    for order in ("graph_first", "relational_first", "vector_first"):
        result = store.hybrid("有正文", follower=FOLLOWER, min_voteup=100, k=2, order=order)
        got[order] = [row["src_id"] for row in result]
        assert got[order] == [TEXTED_ANSWER], f"{order} 拿到了 {got[order]}"
        assert result.work["vector_scored"] == (
            1 if order != "vector_first" else len(TEXTED)), (order, result.work)
    assert len(set(map(tuple, got.values()))) == 1, f"三种顺序结果不同：{got}"
    assert store._has_vector(EntityKey("answer", TEXTLESS_ANSWER)) is False


def test_a_stored_zero_vector_is_skipped_and_never_scored_as_zero(loaded):
    """**库里已经躺着零向量** ⇒ 扫描跳过（裁定②），而 `_cosine` 照样对零向量报错（③）。

    这一格是**老库的出路**：真库那 23 条零向量是旧装载器留下的，不重迁的话它们**永远
    留在库里**。只要有一条留着，"扫描时抛"就等于"这个库查不动"（实测 `--order
    vector_first` 退出码 1）。

    两件事在这里同时钉住，而它们是**两件事**（裁定③）：

    * **扫描时跳过**：三条路都跑得通，那条零向量**不在结果里**，而 `vector_scored`
      只数真打了分的（活向量里 1 条是这个夹具本来能打分的那些）;
    * **点名时报错**：`_cosine(查询, 零向量)` 与 `hybrid(vector=[0,0], …)` 照旧当场抛——
      "没有方向"不许被静默按 0 分处理（那会给出"与所有东西都不像"这个**结论**，
      而事实是这个数算不出来）。
    """
    store, _raw = loaded
    zero = EntityKey("answer", 999)
    store.put(zero, row={"body_text": "这一条的向量是零（历史遗留）", "author_id": "u3",
                         "voteup_count": 950}, vector=[0.0] * 128)
    for order in ("graph_first", "relational_first", "vector_first", "auto"):
        result = store.hybrid("有正文", follower=FOLLOWER, min_voteup=100, k=3, order=order)
        assert zero.src_id not in [row["src_id"] for row in result], order
        assert result.work["vector_scored"] == (
            len(TEXTED) if order in ("vector_first", "auto") else 1), (order, result.work)
    with pytest.raises(ValueError, match="零向量"):
        _cosine([1.0] * 128, store.get_vector(zero))
    with pytest.raises(ValueError, match="查询向量是"):
        store.hybrid(vector=[0.0] * 128, follower=FOLLOWER, min_voteup=100, k=3)
