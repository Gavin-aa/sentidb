"""平台单实体响应 → 行投影：**映射只有一份**的判据（子项目 1.6）。

## 这一组钉的是什么

映射的**唯一实现**在 `sentidb.relational.loader`（`project_*` + `PLATFORM_KINDS`），两个调用方
（装载器的批量循环、`corpus.parse_raw`）调同一批函数。所以这里的判据分两半：

* **loader 半边**（本文件上半）：逐 kind 的取值规则、必需字段的两种策略（跳过 / 拒绝）、
  单实体入口的四道闸（错误对象 / 身份 / 类型 / 未登记字段），以及"读取字段的声明是诚实的"；
* **接线半边**（`tests/test_corpus_cli.py` 与 `tests/test_request.py`）：`mm-corpus-add` /
  `mm-corpus-update` / `--approve` 对真实录制能入库（M1），以及 M2 的逐列对拍。

## 夹具为什么是真实录制

`tests/fixtures/zhihu/` 的 6 个文件**逐字节来自** `data/crawl/raw/`（出处与抓取时间见那里的
README）。**不许**用合成 payload 当唯一夹具：上一轮审批测试全绿而真实数据全失败，就是因为
夹具形状是"键是列名"、而平台给的是 `content` / `author` / `created_time` 那一套。
录制不在的机器上（干净 `git archive` 副本里 `data/` 不存在），"与源录制逐字节相同"那条 skip
并写明理由；committed 的 6 个文件照样把 M1/M2 跑起来。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentidb import corpus
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "zhihu"
RAW = ROOT / "data" / "crawl" / "raw"
SPEC = ROOT / "docs" / "superpowers" / "specs" / "2026-11-05-sentidb-single-entity-mapping.md"

#: 录制不在（干净 `git archive` 副本里 `data/` 被 `.gitignore` 排除）时，这两条只能 skip。
needs_recordings = pytest.mark.skipif(
    not RAW.is_dir(),
    reason="本机没有 data/crawl/raw/（.gitignore 排除的运行时数据）；"
           "需要它的判据只能在有录制的工作区里跑")

USER_FILE = "user_000694b0d4a28fb13c524b5e1ce3d1a0.json"
ANSWER_FILE = "answer_1000002183.json"
ARTICLE_FILE = "article_2082414616102098911.json"
PIN_FILE = "pin_1377028186048524288.json"
ANSWERS_PAGE_FILE = "answers_page_e797111a.json"
ERROR_FILE = "error_1956868547574734960.json"

#: 每条 fixture → (源录制文件名, 在源录制里的取法)。`data[0]` 的两个是从真实分页响应里
#: 摘出来的实体对象（不是手写的），见 `tests/fixtures/zhihu/README.md`。
PROVENANCE = {
    USER_FILE: ("000694b0d4a28fb13c524b5e1ce3d1a0__profile_p0.json", None),
    ANSWER_FILE: ("1000002183__answer_detail_p0.json", None),
    ANSWERS_PAGE_FILE: ("e797111a63f412f877312a1be449c0da__answers_p0.json", None),
    ERROR_FILE: ("1956868547574734960__answer_detail_p0.json", None),
    ARTICLE_FILE: ("d860be5f2341068337e4fd21cd74aae3__articles_p0.json", 0),
    PIN_FILE: ("855c2e5da452cdf7f79b5dc5e97150ee__pins_p0.json", 0),
}


def fixture_bytes(name: str) -> bytes:
    """一个真实录制夹具的**原始字节**（判据一律从字节起，与生产路径同形）。"""
    return (FIXTURES / name).read_bytes()


def fixture_payload(name: str) -> dict:
    return json.loads(fixture_bytes(name).decode("utf-8"))


# ---------------------------------------------------------------- 夹具本身是真的

@needs_recordings
def test_every_committed_fixture_is_byte_identical_to_its_recording():
    """**夹具的出处**：committed 的 6 个文件与 `data/crawl/raw/` 里的源录制**逐字节相同**。

    红的样子：有人手改过夹具（那就不是"真实录制"了，M1/M2 的证据链断掉）；源录制换了
    （换了抓取批次，README 里的抓取时间也就过期了）；摘取方式变了（`data[0]` 换成了别的项）。
    """
    assert FIXTURES.is_dir(), f"夹具目录不见了：{FIXTURES}"
    for name, (source, index) in PROVENANCE.items():
        recorded = RAW / source
        assert recorded.is_file(), f"源录制不存在：{recorded}"
        raw = recorded.read_bytes()
        if index is None:
            expected = raw
        else:
            expected = json.dumps(json.loads(raw.decode("utf-8"))["data"][index],
                                  ensure_ascii=False).encode("utf-8")
        assert fixture_bytes(name) == expected, (
            f"{name} 与源录制 {source}{'' if index is None else f' 的 data[{index}]'} 不逐字节相同"
            "——夹具必须是真实录制，不许手改（上一轮审批测试全绿的根因就是夹具形状不真实）")


def test_the_fixtures_are_not_synthetic():
    """六个夹具都带**平台形状**的字段（不是"键是列名"的行投影）。

    这条不是形式检查：`parse_raw` 之后注册 kind 只吃平台形状，所以夹具一旦退回列形状，
    M1 立刻会以"没登记的平台字段"失败——但那时看到的是"用例夹具坏了"还是"映射坏了"？
    这条先把话说在前面。
    """
    answer = fixture_payload(ANSWER_FILE)
    assert answer["type"] == "answer" and isinstance(answer["author"], dict)
    assert "content" in answer and "body_text" not in answer
    user = fixture_payload(USER_FILE)
    assert user["type"] == "people" and "url_token" in user
    article = fixture_payload(ARTICLE_FILE)
    assert article["type"] == "article" and "reaction" in article
    pin = fixture_payload(PIN_FILE)
    assert pin["type"] == "pin" and isinstance(pin["content"], list)
    page = fixture_payload(ANSWERS_PAGE_FILE)
    assert isinstance(page["data"], list) and "paging" in page
    error = fixture_payload(ERROR_FILE)
    assert "error" in error and "id" not in error


# ---------------------------------------------------------------- T1：取值规则

def test_project_answer_takes_the_longer_listing_body_when_one_is_in_hand():
    """规则 1 的**唯一**一处：`answer_body` 的第二格说"列表版更长"，第一格给正文。

    红的样子：`project_answer` 直接 `html_to_text(content)`（不看列表版）⇒ 列表版更长的
    那一条拿到详情版正文（实测真数据里有 1.0% 是列表版截断，方向弄反就是**悄悄丢正文**）；
    或者把 `pick_body` 的两个参数写反（打平时会取列表版，与"详情版是权威版"相反）。
    """
    payload = {"id": 1, "author": {"id": "a"}, "content": "<p>详情版</p>"}
    assert loader.answer_body(payload, "列表版更长的正文") == ("列表版更长的正文", True)
    assert loader.answer_body(payload, None) == ("详情版", False)
    assert loader.answer_body(payload, "短的") == ("详情版", False)
    assert loader.answer_body(payload, "详情版") == ("详情版", False), "打平取详情版"

    row = loader.project_answer(payload, list_text="列表版更长的正文")
    assert row["body_text"] == "列表版更长的正文"
    assert row["body_html"] == "<p>详情版</p>", "body_html 永远是详情版的原始 HTML"


def test_project_answer_uses_the_author_hex_id_not_the_url_token():
    """**M5 / 身份的一格**：`author_id` 取 `author.id`（32 位 hex 的 user_id）。

    真库的 `answers.author_id` 就是这个写法（`users.user_id` 才是目标列）。
    红的样子：改成 `author.url_token` ⇒ 这一条红，M2 的逐列对拍也红（误差在 `author_id`）。
    """
    payload = fixture_payload(ANSWER_FILE)
    author = payload["author"]
    assert author["id"] != author["url_token"], "夹具里这两个本来就不同（否则本用例看不出差别）"
    row = loader.project_answer(payload)
    assert row["author_id"] == author["id"]
    assert row["author_id"] != author["url_token"]


def test_statistics_come_from_reaction_statistics_and_favorites():
    """统计量：`like_count ← reaction.statistics.like_count`、
    `favorite_count ← reaction.statistics.favorites`（**不是** `likes`）。

    真数据里 `favorites` 与 `likes` 不是同一个键：取 `likes` 会让 `favorite_count` 恒 `None`
    ——"收藏数一直是 0"与"这条数据没有收藏数"因此分不开。
    """
    payload = fixture_payload(ANSWER_FILE)
    payload["reaction"] = {"statistics": {"like_count": 7, "favorites": 3, "likes": 99}}
    row = loader.project_answer(payload)
    assert row["like_count"] == 7
    assert row["favorite_count"] == 3, "取 likes 会得到 99（或 None）"

    # 列表版形状（带 `reaction`）与详情版形状（没有 `reaction`）都要能吃：
    listing = fixture_payload(ANSWERS_PAGE_FILE)["data"][0]
    assert "reaction" in listing
    assert loader.project_answer(listing)["favorite_count"] == \
        listing["reaction"]["statistics"]["favorites"]
    assert loader.project_answer(payload_fixture_without_reaction())["favorite_count"] is None


def payload_fixture_without_reaction() -> dict:
    payload = fixture_payload(ANSWER_FILE)
    payload.pop("reaction", None)
    return payload


def test_zero_or_none_defaults_are_per_column_not_one_rule():
    """`… or 0` 与"原样"是**按列**定的（装载器的既有口径，改错哪一列都能看出来）。

    * `created_at` / `updated_at` / `comment_count`：缺席 ⇒ `0`；
    * `voteup_count` / `like_count` / `favorite_count`：缺席 ⇒ `None`；
    * `is_collapsed`：假值 ⇒ `0`（整数，不是布尔）。
    """
    payload = {"id": 5, "author": {"id": "a"}}
    row = loader.project_answer(payload)
    assert row["created_at"] == 0 and row["updated_at"] == 0
    assert row["comment_count"] == 0
    assert row["voteup_count"] is None
    assert row["like_count"] is None and row["favorite_count"] is None
    assert row["is_collapsed"] == 0
    assert row["excerpt"] is None and row["body_html"] is None
    assert row["body_text"] == "", "没有 content ⇒ 空正文（不是 None）"
    assert row["question_id"] is None, "question 缺席 ⇒ question_id=None"

    collapsed = dict(payload, is_collapsed=True)
    assert loader.project_answer(collapsed)["is_collapsed"] == 1
    assert loader.project_answer(collapsed)["is_collapsed"] is not True, "存整数 1，不是布尔"


def test_project_article_and_pin_have_their_own_columns():
    """`article.voteup_count` **恒 `None`**；`pin.body_text` 走 `pin_to_text`（块数组）。

    红的样子：article 去读 `voteup_count`（平台不给）⇒ 恒 None 变成"有时有"；pin 直接
    `str(content)` ⇒ 正文里带上 `{'own_text': …}` 这种字典字面量。
    """
    article = fixture_payload(ARTICLE_FILE)
    row = loader.project_article(article)
    assert row["voteup_count"] is None, "文章列表响应没有 voteup_count：这一列恒 None"
    assert row["like_count"] == article["reaction"]["statistics"]["like_count"]
    assert row["favorite_count"] == article["reaction"]["statistics"]["favorites"]
    assert row["created_at"] == article["created"]
    assert row["updated_at"] == article["updated"]

    pin = fixture_payload(PIN_FILE)
    pin_row = loader.project_pin(pin)
    assert pin_row["body_text"] == "爱"
    assert pin_row["body_text"] == loader.pin_to_text(pin["content"])
    assert pin_row["source_pin_id"] is None
    assert pin_row["is_deleted"] == 0


def test_project_question_uses_created_not_created_time():
    """问题的两个时间字段名与回答**不同**：`created` / `updated_time`。

    红的样子：抄回答那一行的 `created_time` ⇒ 问题行 `created_at` 恒 `None`
    （装载器的嵌套对象里根本没有 `created_time`）。
    """
    question = fixture_payload(ANSWER_FILE)["question"]
    row = loader.project_question(question)
    assert row == {"title": question["title"], "created_at": question["created"],
                   "updated_at": question["updated_time"]}
    assert "created_time" not in question


def test_the_two_missing_policies_skip_and_raise():
    """必需字段清单**只有一份**，策略是参数：批量装载 `skip`（返回 `None`）、单实体 `raise`。

    红的样子：两档写成同一档（都拒 ⇒ 装载器遇到一条没有作者的行走不下去；都跳过 ⇒ 单实体
    入库静默吞掉一条错位的实体）；`missing` 拼错（`"skpi"`）静默退化成跳过 ⇒ 一条本该被
    拒绝的实体悄悄消失。
    """
    no_author = {"id": 7, "content": "x"}
    assert loader.project_answer(no_author, missing="skip") is None
    with pytest.raises(ValueError) as caught:
        loader.project_answer(no_author)
    assert "author.id" in str(caught.value)
    with pytest.raises(ValueError):
        loader.project_article({"id": 1}, missing="raise")
    with pytest.raises(ValueError):
        loader.project_pin({"id": 1}, missing="raise")
    assert loader.project_article({"id": 1}, owner="owner", missing="skip")["author_id"] == "owner"
    assert loader.project_pin({"id": 1}, owner="owner", missing="skip")["author_id"] == "owner"

    with pytest.raises(ValueError) as typo:
        loader.project_answer(no_author, missing="skpi")
    assert "missing" in str(typo.value)


# ---------------------------------------------------------------- T1：四道闸

def test_project_payload_refuses_an_error_object_with_the_platforms_own_words():
    """错误对象**最先**判：真实录制里有 614 + 11 + 35 个 `{"error": …}`。

    红的样子：让它走到"没登记的平台字段 `error`"或"缺 id"⇒ 消息里没有平台的 `code` /
    `name` / `message`，读的人会去查数据格式，而真正的原因在平台侧（账号注销 / 内容删除）。
    """
    payload = fixture_payload(ERROR_FILE)
    with pytest.raises(ValueError) as caught:
        loader.project_payload("answer", "1956868547574734960", payload)
    message = str(caught.value)
    assert "错误对象" in message
    assert "4041" in message and "ResourceNotFoundException" in message
    assert "已被作者删除" in message
    assert "没登记" not in message, "错误对象不该被报成'字段没登记'"


def test_project_payload_refuses_a_disagreeing_identity_and_a_wrong_type():
    """身份闸与类型闸：`id` 与 key 必须同一个身份（`EntityKey` 归一后比）；`type` 不符即拒。

    红的样子：身份闸去掉 ⇒ 一条响应能挂到别人的 key 上；类型闸去掉 ⇒ `articles/` 返回的
    回答对象被写成一行 article（字段全错位，而没有任何东西报错）。
    """
    payload = fixture_payload(ANSWER_FILE)
    answer_id = payload["id"]
    assert loader.project_payload("answer", answer_id, payload)["author_id"]

    # **归一后比**：payload 里是字符串、key 是整数，仍然是同一个身份。
    assert loader.project_payload("answer", int(answer_id), payload)["question_id"]
    with pytest.raises(ValueError) as caught:
        loader.project_payload("answer", "1003163311", payload)
    assert "同一个身份" in str(caught.value)

    with pytest.raises(ValueError) as wrong_type:
        loader.project_payload("article", answer_id, payload)
    assert "type" in str(wrong_type.value) and "另一种实体" in str(wrong_type.value)

    # `type` 缺席**不拒**：缺席不是矛盾（自定义平台的响应可能没有这个字段）。
    without_type = {key: value for key, value in payload.items() if key != "type"}
    assert loader.project_payload("answer", answer_id, without_type)["author_id"]

    with pytest.raises(ValueError) as no_id:
        loader.project_payload("answer", "1", {"content": "x"})
    assert "缺 `id`" in str(no_id.value)


def test_project_payload_refuses_fields_it_cannot_account_for():
    """M6（**严格档**）：未登记的平台字段**逐条报错**；列形状的 payload 另给一句专门的话。

    默认档已改成"忽略但点名"（A1 / A5），所以 M6 的**原意**——"未知字段不许被当成列
    静默吃下"——改由 `strict_fields=True` 跑。红的样子：把闸去掉（照收）⇒ 一条"键是
    平台字段、列全错位"的行被写进库，而"这条数据缺了什么"永远查不出来。列形状那句尤其
    重要：那是本轮以前唯一被接受过的形状，读到"没登记"的人第一反应会是"我的 payload
    明明有这些列"。
    """
    payload = fixture_payload(ANSWER_FILE)
    payload["brand_new_field"] = 1
    with pytest.raises(ValueError) as caught:
        loader.project_payload("answer", payload["id"], payload, strict_fields=True)
    message = str(caught.value)
    assert "brand_new_field" in message and "没登记" in message
    assert "PLATFORM_FIELDS" in message and "PLATFORM_IGNORED" in message
    assert "行投影" not in message, "这一条不是列形状，不该给行投影那句提示"

    row_shaped = {"author_id": "x", "question_id": 1, "body_text": "正文", "created_at": 1}
    with pytest.raises(ValueError) as caught:
        loader.project_payload("answer", "1", row_shaped)
    message = str(caught.value)
    assert "行投影" in message and "author_id" in message, message
    assert "平台原始响应" in message, message

    with pytest.raises(ValueError) as unknown_kind:
        loader.project_payload("story", "1", payload)
    assert "没有平台字段映射" in str(unknown_kind.value)


# ---------------------------------------------------------------- A：未知字段「忽略但点名」

def test_a1_an_unregistered_platform_field_is_ignored_but_named_in_the_return():
    """**A1（loader 半边）**：默认档**忽略**没登记的平台字段，但把名字**点名**在返回值上。

    红的样子：名单没跟着返回值走（静默丢弃）⇒ `ignored_fields` 是空元组；把被忽略的
    字段也塞进行 ⇒ 行里多出一个 `exposed_medal` 键（"忽略"被做成了"照收"）。

    这里的字段是**真实的那一个**：知乎新加的 `exposed_medal`，`data/crawl/raw/` 的 4.9 万
    份录制里 0 命中（所以录制全量扫查永远碰不到它，而实时响应一定碰得到）。
    """
    payload = fixture_payload(USER_FILE)
    payload["exposed_medal"] = {"medal_name": None, "medal_id": "None"}
    row = loader.project_payload("user", payload["id"], payload)
    assert isinstance(row, dict), "返回值必须仍是 dict（既有 16 处调用方不改形状）"
    assert isinstance(row, loader.ProjectedRow), row
    assert row.ignored_fields == ("exposed_medal",), row.ignored_fields
    assert "exposed_medal" not in row, "忽略 = 不携带，不是照收"
    assert row["url_token"] == payload["url_token"], "既有列一个都不许受影响"

    # 第二条通道：`ignored_out`（不想依赖 `ProjectedRow` 的调用方用它点名）
    sink: list[str] = []
    same = loader.project_payload("user", payload["id"], payload, ignored_out=sink)
    assert sink == ["exposed_medal"], sink
    assert same.ignored_fields == ("exposed_medal",)


def test_a5_the_ignored_names_are_sorted_and_default_empty():
    """**A5**：`ProjectedRow.ignored_fields` 升序、默认空；`dict` 子类照样能序列化。

    红的样子：清单不排序（两次同样的 payload 给出不同顺序 ⇒ 输出不稳定）；默认不是空
    （没忽略任何字段时也报一堆名字 ⇒ 点名失去意义）；把返回值换成"tuple 拆开"⇒ 既有
    调用方（`row["author_id"]` / `row == other` / `json.dumps(row)`）当场红。
    """
    payload = fixture_payload(ANSWER_FILE)
    assert loader.project_payload("answer", payload["id"], payload).ignored_fields == ()

    payload["zeta_field"] = 1
    payload["alpha_field"] = 2
    row = loader.project_payload("answer", payload["id"], payload)
    assert row.ignored_fields == ("alpha_field", "zeta_field"), row.ignored_fields
    assert "alpha_field" not in row and "zeta_field" not in row
    assert json.loads(json.dumps(row, ensure_ascii=False)) == dict(row), \
        "dict 子类必须照样能序列化（写路径与 M2 的 `==` 都不认这个属性）"



def test_the_field_tables_are_derived_from_one_place():
    """读取/忽略两张表**从 `PLATFORM_KINDS` 派生**，且两者不相交。

    红的样子：另存一份 `PLATFORM_FIELDS = {...}`（两处各写一份 ⇒ 改一处漏另一处不会有任何
    东西报错）；把同一个字段同时放进读取与忽略（"读了却说不携带"）。
    """
    for kind, contract in loader.PLATFORM_KINDS.items():
        assert loader.PLATFORM_FIELDS[kind] is contract.fields
        assert loader.PLATFORM_IGNORED[kind] is contract.ignored
        assert not (contract.fields & contract.ignored), kind
        assert "id" in contract.fields, f"{kind} 的身份字段必须是读取字段（身份闸要用它）"
        assert "type" in contract.fields, f"{kind} 的类型闸要读 type"


# ---------------------------------------------------------------- 与真实录制的对账

#: spec §5.8 里每个 kind 那一段的起始标记。段落里用反引号点名的**字段**必须与代码里的
#: 两张表逐字对应——文档与代码各写一份清单，不钉住就一定漂。
SPEC_MARKERS = {
    "user": "**`user`（资料响应）读取",
    "question": "**`question`（嵌套对象）读取",
    "answer": "**`answer` 读取",
    "article": "**`article` 读取",
    "pin": "**`pin` 读取",
}
#: 那几段散文里出现的、**不是字段**的反引号标识符（白名单要带理由）。
#: kind 名（`user` / `answer` …）也在这里被排除——它们是实体名，不是平台字段。
SPEC_NOT_A_FIELD = {
    "include": "爬虫的资料请求不带 `include` 参数——说的是请求，不是字段",
}


def _spec_section(kind: str) -> str:
    """spec §5.8 里这个 kind 的那一段（到下一个 kind 的标记或 §5.8 的收口引用为止）。"""
    text = SPEC.read_text(encoding="utf-8")
    marker = SPEC_MARKERS[kind]
    start = text.index(marker) + len(marker)
    following = [text.index(marker) for marker in SPEC_MARKERS.values()
                 if text.index(marker) > start]
    # §5.8 的块在 §5.9 之前结束（最后一个 kind 后面接着的是 §5.9 的三道闸）。
    end = min(following + [text.index("### 5.9")])
    return text[start:end]


def test_the_spec_lists_exactly_the_fields_the_code_reads_and_ignores():
    """spec §5.8 的字段名与 `PLATFORM_FIELDS` / `PLATFORM_IGNORED` **逐字相同**。

    红的样子：代码加了一个忽略字段却没写进 spec（读者看到的是过时的清单）；spec 里多写
    一个代码没有的字段（那是"文档比实现更会说话"）；删了某个字段的说明。
    """
    import re

    field = re.compile(r"^[a-z][a-z0-9_]*$")
    for kind in SPEC_MARKERS:
        section = _spec_section(kind)
        named = {token for token in re.findall(r"`([^`\n]+)`", section)
                 if field.match(token)} - set(SPEC_NOT_A_FIELD) - {kind}
        expected = set(loader.PLATFORM_FIELDS[kind]) | set(loader.PLATFORM_IGNORED[kind])
        assert named == expected, (
            f"spec §5.8 的 `{kind}` 段与代码里的字段清单不一致："
            f"只在 spec {sorted(named - expected)}；只在代码 {sorted(expected - named)}")


@needs_recordings
def test_every_real_field_is_either_read_or_listed_as_ignored():
    """**真实数据的字段并集**必须被"读取 + 忽略"覆盖（M6 的数据侧）。

    分母是实测的：`user` 27 / `question` 8 / `answer` 35（详情版与列表版并起来）/ `article` 22
    / `pin` 29。少登记一个 ⇒ 单实体闸在那一条录制上报"没登记"，也就是**那条真实响应进不了库**。
    红的样子：平台加了一个字段而清单没跟上；有人把某个字段从忽略清单里删掉。
    """
    seen = {kind: set() for kind in ("user", "question", "answer", "article", "pin")}
    for path in RAW.glob("*__profile_p0.json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if "error" not in payload:
            seen["user"].update(payload)
    for path in RAW.glob("*__answer_detail_p0.json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if "error" in payload:
            continue
        seen["answer"].update(payload)
        question = payload.get("question")
        if isinstance(question, dict):
            seen["question"].update(question)
    for path in RAW.glob("*__answers_p0.json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        for item in payload.get("data") or []:
            if isinstance(item, dict):
                seen["answer"].update(item)
    for family, kind in (("articles_p0", "article"), ("pins_p0", "pin")):
        for path in RAW.glob(f"*__{family}.json"):
            payload = json.loads(path.read_text(encoding="utf-8"))
            for item in payload.get("data") or []:
                if isinstance(item, dict):
                    seen[kind].update(item)

    expected_sizes = {"user": 27, "question": 8, "answer": 35, "article": 22, "pin": 29}
    for kind, floor in expected_sizes.items():
        assert len(seen[kind]) >= floor, (
            f"{kind} 的字段并集只有 {len(seen[kind])} 个（实测至少 {floor} 个）"
            f"——录制目录大概不完整，这条判据会变成恒真")
        uncovered = seen[kind] - loader.PLATFORM_FIELDS[kind] - loader.PLATFORM_IGNORED[kind]
        assert not uncovered, (
            f"{kind} 的这些真实字段既没登记成读取、也不在忽略清单里：{sorted(uncovered)}"
            "——它们会让对应的真实响应被单实体闸拒绝（= 那条数据进不了库）")


# ============================================================================
# 接线半边：`mm-corpus-add` / `-update` 对**真实录制**能入库（M1 / M3 / M4 / M6）
# ============================================================================

DIM = 8
USER_HEX = "000694b0d4a28fb13c524b5e1ce3d1a0"
ANSWER_ID = "1000002183"


class _Transport:
    """`corpus._http_get` 的 fake：记下每个 URL，返回预置字节。"""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        return self.body


class _CorpusEnv:
    """一个 `app.db`（admin 已登录）+ 一个真的多模型库（向量维度 `DIM`）。"""

    def __init__(self, store: Path, app_db: Path, run) -> None:
        self.store = store
        self.app_db = app_db
        self._run = run

    def add(self, kind: str, src_id: str, *extra: str):
        return self._run("mm-corpus-add", kind, src_id, *extra)

    def update(self, kind: str, src_id: str, *extra: str):
        return self._run("mm-corpus-update", kind, src_id, *extra)

    def row(self, kind: str, src_id):
        store = MultiModelStore(str(self.store))
        try:
            return store.get_row(EntityKey(kind, src_id))
        finally:
            store.close()

    def head(self) -> int:
        import json as _json

        return int(_json.loads((self.store / "commit.json").read_text(encoding="utf-8"))["head"])

    def vector_rows(self) -> set:
        store = MultiModelStore(str(self.store))
        try:
            return set(store.vector_live_rows())
        finally:
            store.close()


@pytest.fixture
def corpus_env(tmp_path, capsys, monkeypatch):
    """登录好的 admin + 空语料库；`capsys` 把 CLI 的 stdout/stderr 收进来。"""
    from sentidb import appdb
    from sentidb.cli import main
    from sentidb.embedding.hashing import HashingEmbedding

    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)
    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    store = tmp_path / "store"
    loader.create_multimodel_store(store, embedding=HashingEmbedding(dim=DIM)).close()
    appdb.write_session(app_db, admin, store=store)

    def run(command: str, kind: str, src_id: str, *extra: str):
        code = main([command, "--store", str(store), "--app-db", str(app_db),
                     kind, src_id, *extra])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return _CorpusEnv(store, app_db, run)


def test_m1_the_real_recorded_profile_lands_as_a_user_row(corpus_env, monkeypatch):
    """**M1（user）**：把 `members/{hex}` 的**真实录制**喂给 `mm-corpus-add` ⇒ 0，行读得出。

    红的样子：映射没接线（字段名被当列名 ⇒ False = 1）；`url_token`/`name` 取错字段；
    `detail_state` / `depth` 抄错（这两个是"这一份是完整资料"的标记）。
    """
    transport = _Transport(fixture_bytes(USER_FILE))
    monkeypatch.setattr(corpus, "_http_get", transport)

    code, out, err = corpus_env.add("user", USER_HEX)
    assert code == 0, (out, err)
    assert transport.urls == [f"https://www.zhihu.com/api/v4/members/{USER_HEX}"], transport.urls
    assert corpus_env.head() == 1

    row = corpus_env.row("user", USER_HEX)
    assert row is not None, "行没写进去"
    assert row["url_token"] == "83-78-75-92", row
    assert row["name"] == "球球", row
    assert row["detail_state"] == "full" and row["depth"] == 0, row
    assert row["is_vip"] == 0 and row["is_org"] == 0, "布尔列落 0/1 整数"
    assert corpus_env.vector_rows() == set(), "user 不可向量化 ⇒ 一行向量都不该有"


def test_m1_the_real_recorded_answer_lands_as_a_row_plus_a_vector(corpus_env, monkeypatch):
    """**M1（answer）**：`answers/{id}` 的真实录制 ⇒ 0，行 + 向量同一个提交点，关键列对得上。

    红的样子：`body_text` 没走 `html_to_text`（行里带 `<p data-pid=…>`）；`author_id` 取了
    `url_token`；`created_at` 读了 `created`（平台没有那个字段 ⇒ 0）；`question_id` 没取嵌套对象。
    """
    transport = _Transport(fixture_bytes(ANSWER_FILE))
    monkeypatch.setattr(corpus, "_http_get", transport)

    code, out, err = corpus_env.add("answer", ANSWER_ID)
    assert code == 0, (out, err)
    assert transport.urls == [f"https://www.zhihu.com/api/v4/answers/{ANSWER_ID}"], transport.urls
    assert "seq=1" in out, out

    row = corpus_env.row("answer", ANSWER_ID)
    assert row is not None
    assert row["author_id"] == "3616f8081722e3a9d6278392df1789a6", "hex 的 author.id"
    assert row["question_id"] == 367987556
    assert row["body_text"] == "解决了么 ，我昨天开始也这样，咋办都没用", row["body_text"]
    assert "<p" not in row["body_text"], "正文必须过 html_to_text"
    assert row["body_html"].startswith("<p data-pid="), "body_html 是原始 HTML"
    assert row["created_at"] == 1580897790 and row["updated_at"] == 1580897790
    assert row["voteup_count"] == 6 and row["comment_count"] == 6
    assert row["is_collapsed"] == 0 and row["excerpt"] is None
    assert EntityKey("answer", ANSWER_ID) in corpus_env.vector_rows(), "有正文 ⇒ 有向量行"


def test_m1_update_appends_a_new_version_of_the_same_entity(corpus_env, monkeypatch):
    """`mm-corpus-update` 是**新观测**：同一个身份写第二遍 = 换掉（head 前进、读出新正文）。

    红的样子：update 走成"不写"（head 不动）；或者写成了第二个身份（旧行还在）。
    """
    transport = _Transport(fixture_bytes(ANSWER_FILE))
    monkeypatch.setattr(corpus, "_http_get", transport)
    assert corpus_env.add("answer", ANSWER_ID)[0] == 0

    payload = json.loads(fixture_bytes(ANSWER_FILE).decode("utf-8"))
    payload["content"] = "<p>第二次观测的正文</p>"
    transport.body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    code, out, err = corpus_env.update("answer", ANSWER_ID)
    assert code == 0, (out, err)
    assert corpus_env.head() == 2, "新观测 = 新版本"
    assert corpus_env.row("answer", ANSWER_ID)["body_text"] == "第二次观测的正文"


def test_m3_a_real_page_is_still_refused_as_a_row_projection(corpus_env, monkeypatch):
    """**M3**：把一份**真实的分页响应**（`answers_p0` 的一页）投进来 ⇒ 仍然拒绝、零字节。

    红的样子：谁把分页族改成"能返回行投影"（或者把闸挪到映射之后）⇒ 这里会成功 ⇒ 红。
    """
    transport = _Transport(fixture_bytes(ANSWERS_PAGE_FILE))
    monkeypatch.setattr(corpus, "_http_get", transport)

    code, out, err = corpus_env.add("answer", ANSWER_ID)
    assert code == 1, (code, out, err)
    assert "分页对象" in err and "行投影" in err, err
    assert "`answers`" in err, "消息要点名这个 kind 实际走的端点族"
    assert "D-76" in err, err
    assert corpus_env.head() == 0, "拒绝发生在写之前（语料零字节）"
    assert corpus_env.row("answer", ANSWER_ID) is None


def test_m4_a_missing_author_is_refused_but_question_and_content_get_defaults(corpus_env, monkeypatch):
    """**M4**：缺关键列的三种处置（`author` 拒 / `question` 默认 / `content` 默认）。

    红的样子：缺 `author` 时写一行 `author_id=None`（静默错位）；缺 `content` 时**报错**
    （与装载器不一致：它写空正文，且按裁定①不欠向量）；缺 `question` 时 `question_id` 落 `0`
    而不是 `None`。
    """
    template = json.loads(fixture_bytes(ANSWER_FILE).decode("utf-8"))

    no_author = dict(template)
    no_author.pop("author")
    monkeypatch.setattr(corpus, "_http_get", _Transport(
        json.dumps(no_author, ensure_ascii=False).encode("utf-8")))
    code, out, err = corpus_env.add("answer", ANSWER_ID)
    assert code == 1, (code, out, err)
    assert "author.id" in err, err
    assert corpus_env.head() == 0 and corpus_env.row("answer", ANSWER_ID) is None

    no_question = dict(template)
    no_question.pop("question")
    monkeypatch.setattr(corpus, "_http_get", _Transport(
        json.dumps(no_question, ensure_ascii=False).encode("utf-8")))
    code, out, err = corpus_env.add("answer", ANSWER_ID)
    assert code == 0, (out, err)
    assert corpus_env.row("answer", ANSWER_ID)["question_id"] is None

    # 换一个**从没写过向量**的身份：`put_row` 不碰向量投影（装载器文档里登记的已知边界），
    # 同一个身份"先有文本、这次空了"会留着旧向量——那是另一条边界，不是本判据要测的东西。
    no_content = dict(template)
    no_content.pop("content")
    no_content["id"] = "1000002184"
    monkeypatch.setattr(corpus, "_http_get", _Transport(
        json.dumps(no_content, ensure_ascii=False).encode("utf-8")))
    code, out, err = corpus_env.add("answer", "1000002184")
    assert code == 0, (out, err)
    row = corpus_env.row("answer", "1000002184")
    assert row["body_text"] == "" and row["body_html"] is None, row
    assert EntityKey("answer", "1000002184") not in corpus_env.vector_rows(), (
        "没有文本的实体按裁定①不欠向量（走 put_row，不是写一条空向量）")


def test_m6_an_unregistered_platform_field_is_refused_by_name(corpus_env, monkeypatch):
    """**M6（严格档）**：多一个没登记的平台字段 + `--strict-fields` ⇒ 1，消息点名它；
    列形状的 payload 另有一句提示。

    默认档是"忽略但点名"（A1 / A2），所以这里的**原意**——"未知字段不许被当成列静默
    吃下"——改由 `--strict-fields` 跑，断言一条不改。红的样子：严格档被做成摆设（永远
    走默认）⇒ rc=0；静默丢弃（rc=0，库里有行但"缺了什么"查不出来）⇒ 同样红。
    """
    payload = json.loads(fixture_bytes(ANSWER_FILE).decode("utf-8"))
    payload["brand_new_field"] = 1
    monkeypatch.setattr(corpus, "_http_get", _Transport(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")))

    code, out, err = corpus_env.add("answer", ANSWER_ID, "--strict-fields")
    assert code == 1, (code, out, err)
    assert "brand_new_field" in err and "没登记" in err, err
    assert corpus_env.head() == 0, "拒绝在写之前"

    row_shaped = {"author_id": "x", "question_id": 1, "body_text": "正文", "created_at": 1}
    monkeypatch.setattr(corpus, "_http_get", _Transport(
        json.dumps(row_shaped, ensure_ascii=False).encode("utf-8")))
    code, out, err = corpus_env.add("answer", ANSWER_ID)
    assert code == 1, (code, out, err)
    assert "行投影" in err, err


def test_a1_a_new_platform_field_ingests_and_is_named_on_stdout(corpus_env, monkeypatch):
    """**A1（CLI 半边）**：带一个**没登记**的字段（`exposed_medal`）⇒ **rc=0** 且**点名**它。

    这条是演示阻断级的回归：改之前同一个 payload 会让整次入库失败（"没登记的平台字段"）。
    红的样子：默认档回到拒绝 ⇒ rc=1；忽略但不点名（把输出那句删掉）⇒ 后半条断言红——
    **静默是被明令禁止的那一档**。
    """
    payload = json.loads(fixture_bytes(USER_FILE).decode("utf-8"))
    payload["exposed_medal"] = {"medal_name": None, "medal_id": "None"}
    monkeypatch.setattr(corpus, "_http_get", _Transport(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")))

    code, out, err = corpus_env.add("user", USER_HEX)
    assert code == 0, (out, err)
    assert "忽略了这些没登记的平台字段" in out, out
    assert "exposed_medal" in out, out
    assert corpus_env.head() == 1, "忽略未登记字段 = 照常入库（一次提交）"
    row = corpus_env.row("user", USER_HEX)
    assert row is not None and "exposed_medal" not in row, row


def test_a2_strict_fields_restores_the_refusal_on_the_same_payload(corpus_env, monkeypatch):
    """**A2**：**同一个 payload** 加 `--strict-fields` ⇒ **rc=1**，消息仍指向两张字段表。

    红的样子：开关接了但不生效 ⇒ rc=0；严格档另写一句不含 `PLATFORM_FIELDS` /
    `PLATFORM_IGNORED` 的话 ⇒ 读的人不知道该把字段登记到哪。
    """
    payload = json.loads(fixture_bytes(USER_FILE).decode("utf-8"))
    payload["exposed_medal"] = {"medal_name": None, "medal_id": "None"}
    monkeypatch.setattr(corpus, "_http_get", _Transport(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")))

    code, out, err = corpus_env.add("user", USER_HEX, "--strict-fields")
    assert code == 1, (out, err)
    assert "exposed_medal" in err and "没登记" in err, err
    assert "PLATFORM_FIELDS" in err and "PLATFORM_IGNORED" in err, err
    assert corpus_env.head() == 0, "拒绝发生在写之前"


def _live_unknowns(payload: dict, kind: str = "user") -> list[str]:
    """这次**实时**响应里有哪些字段既没登记成读取、也不在忽略清单（升序）。"""
    return sorted(set(payload) - loader.PLATFORM_FIELDS[kind]
                  - loader.PLATFORM_IGNORED[kind])


@pytest.mark.network
def test_a4_the_live_profile_with_the_platforms_new_field_ingests(corpus_env):
    """**A4：真发 HTTP**（不 monkeypatch `_http_get`、不喂夹具）。

    实测事实：实时响应里会带平台最近才加的 `exposed_medal`（`data/crawl/raw/` 的 4.9 万份
    录制里 **0 命中**）——它正是"未知字段"这条策略要处理的那种响应，而**夹具永远造不出
    这个事实**（夹具来自录制）。所以这条只认真实抓取：rc=0、入库、行读得出；**这次**
    实时响应里若真有未登记字段（含 `exposed_medal`），输出必须点名它们。

    ⚠️ `exposed_medal` 出不出现**由平台决定**：实测同一个 id 在 23:25 的响应里有它
    （25 个键）、23:40 连着三次没有（24 个键），而同批其他真实 id 仍有——所以"这一格"
    按**当时**的实时响应判：有就必须点名，没有就不许报一句假点名。

    没有 `data/.zhihu_cookie`（干净 `git archive` 副本）⇒ skip；网络不通 ⇒ skip 并写明
    原因（**不许用夹具冒充"实时"**）。默认 `addopts = -m 'not network'` 不跑它。
    """
    if not (ROOT / "data" / ".zhihu_cookie").is_file():
        pytest.skip("没有 data/.zhihu_cookie：这一条要**真的出网**，夹具不能替代")

    code, out, err = corpus_env.add("user", USER_HEX)
    if code != 0 and "抓取失败" in err:
        pytest.skip(f"网络不通（这条判据要真的出网）：{err.strip()}")
    assert code == 0, (out, err)
    assert corpus_env.head() == 1
    row = corpus_env.row("user", USER_HEX)
    assert row is not None and row["url_token"], row
    assert row["detail_state"] == "full" and row["depth"] == 0, row

    # 这次实时响应里到底有没有未登记字段：用**生产抓取路径**再取一次原字节来看
    # （不是夹具——同一个 `_fetch_raw`，只是不经过命令的入库那半）。
    try:
        live = json.loads(corpus._fetch_raw(
            corpus.make_task_key("user", USER_HEX)).decode("utf-8"))
    except (RuntimeError, ValueError) as exc:
        pytest.skip(f"第二次抓取失败（判不了这一次有没有未登记字段）：{exc}")
    unknown = _live_unknowns(live)
    if unknown:
        assert "忽略了这些没登记的平台字段" in out, out
        for name in unknown:
            assert name in out, (name, out)
            assert name not in row, f"{name} 被登记成了列（忽略被做成了照收）"
    else:
        assert "忽略了这些没登记的平台字段" not in out, (
            "一个都没忽略却报了这句话——假点名与被静默同样坏")
    if "exposed_medal" in live:
        assert "exposed_medal" in out, "实时响应里有它，输出就必须点名（A1 的实时那半边）"
        assert "exposed_medal" not in row


@pytest.mark.network
def test_a4b_a_live_profile_carrying_a_new_field_ingests_and_is_named(corpus_env):
    """**A4b（补强 A4）**：从真实录制里挑几个 id，找**这次**实时响应带未登记字段的那个。

    为什么要它：A4 指定的那个 id 的实时响应**可能**恰好没有未登记字段（平台演化/账号
    状态；实测 `exposed_medal` 就是这样时有时无），那条就只剩"能入库"这一个读数。这条
    把"实时响应里**确实**有未登记字段 ⇒ 入库 + 点名"这条链条也钉住——仍然**真发 HTTP**，
    一个夹具都不喂。找不到（平台又变了 / 网络不通）⇒ skip 并写明。

    "未登记字段"是拿代码里的两张表**算出来**的，不是写死 `exposed_medal`——平台下次换
    一个字段名，这条照样成立。
    """
    if not (ROOT / "data" / ".zhihu_cookie").is_file():
        pytest.skip("没有 data/.zhihu_cookie：这一条要**真的出网**，夹具不能替代")
    candidates = [path.name.split("__")[0]
                  for path in sorted(RAW.glob("*__profile_p0.json"))[:3]] if RAW.is_dir() else []
    if not candidates:
        pytest.skip("本机没有 data/crawl/raw/（挑不出真实 id）")

    chosen = None
    for user_id in candidates:
        try:
            live = json.loads(corpus._fetch_raw(
                corpus.make_task_key("user", user_id)).decode("utf-8"))
        except (RuntimeError, ValueError):
            continue
        if _live_unknowns(live):
            chosen = (user_id, _live_unknowns(live))
            break
    if chosen is None:
        pytest.skip("这几个真实 id 的实时响应里都没有未登记字段（平台又变了）")

    user_id, unknown = chosen
    code, out, err = corpus_env.add("user", user_id)
    if code != 0 and "抓取失败" in err:
        pytest.skip(f"网络不通（这条判据要真的出网）：{err.strip()}")
    assert code == 0, (out, err)
    assert "忽略了这些没登记的平台字段" in out, out
    for name in unknown:
        assert name in out, (name, out)
    row = corpus_env.row("user", user_id)
    assert row is not None and not (set(unknown) & set(row)), row


def test_m1_an_error_recording_and_a_disagreeing_identity_say_what_happened(corpus_env, monkeypatch):
    """错误对象与身份不一致：**各说清自己的话**，都 rc=1 且语料零字节。

    红的样子：错误对象被报成"不是 UTF-8 JSON"（下一个动作指向数据格式，而原因在平台侧）；
    身份不一致被静默 `pop`（一条行挂到别人的 key 上）。
    """
    monkeypatch.setattr(corpus, "_http_get", _Transport(fixture_bytes(ERROR_FILE)))
    code, out, err = corpus_env.add("answer", "1956868547574734960")
    assert code == 1, (code, out, err)
    assert "错误对象" in err and "4041" in err, err
    assert "不是 UTF-8 JSON" not in err

    monkeypatch.setattr(corpus, "_http_get", _Transport(fixture_bytes(ANSWER_FILE)))
    code, out, err = corpus_env.add("answer", "1003163311")
    assert code == 1, (code, out, err)
    assert "同一个身份" in err, err
    assert corpus_env.head() == 0 and corpus_env.row("answer", "1003163311") is None


# ============================================================================
# M2：同一个实体，两条路**逐列相等**（"不许有第二份映射"的可判定表述）
# ============================================================================

def _loader_rows(tmp_path, raw_files: dict, kind: str, src_id):
    """把给定的 raw 文件写进临时目录，用**装载器**装进一个新库，读回那一行。

    `raw_files`：`文件名 → 字节`（文件名就是爬虫的 task_key 形状，装载器按后缀认端点族）。
    """
    from sentidb.embedding.hashing import HashingEmbedding

    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    for name, body in raw_files.items():
        (raw_dir / name).write_bytes(body)
    path = tmp_path / "loaded"
    store = loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))
    try:
        loader.load_all_multimodel(store, raw_dir)
        return store.get_row(EntityKey(kind, src_id))
    finally:
        store.close()


def test_m2_the_real_answer_row_is_column_for_column_the_same_as_the_loaders(
        corpus_env, tmp_path, monkeypatch):
    """**M2（answer）**：`mm-corpus-add` 的行 == `load_all_multimodel` 的行，**逐列相等**。

    这是"不许有第二份映射"的可判定表述：两侧吃**同一份字节**（夹具/源录制），一侧走
    `corpus.parse_raw`，另一侧走装载器的批量循环。红的样子：时间单位 / `or 0` / `1 if` /
    `favorites` vs `likes` / `pick_body` / `author_id` 任一处漂 ⇒ 该列不等（下面逐列断言能
    直接指出是哪一列）。
    """
    body = fixture_bytes(ANSWER_FILE)
    monkeypatch.setattr(corpus, "_http_get", _Transport(body))
    assert corpus_env.add("answer", ANSWER_ID)[0] == 0
    fetched = corpus_env.row("answer", ANSWER_ID)

    loaded = _loader_rows(tmp_path, {f"{ANSWER_ID}__answer_detail_p0.json": body},
                          "answer", ANSWER_ID)
    assert loaded is not None, "装载器那边没有这一行（夹具文件名后缀不对？）"
    assert set(fetched) == set(loader.MM_SCHEMA["answer"]), (
        f"入库的行必须覆盖这一 kind 的全部列：缺 {set(loader.MM_SCHEMA['answer']) - set(fetched)}"
        f"；多 {set(fetched) - set(loader.MM_SCHEMA['answer'])}")
    for column in loader.MM_SCHEMA["answer"]:
        assert fetched[column] == loaded[column], (
            f"列 `{column}` 两条路不一致：抓取入库 {fetched[column]!r} vs 装载器 {loaded[column]!r}")
    assert fetched == loaded, "整体也要相等（上面逐列断言是为了指出哪一列）"


def test_m2_the_real_user_row_is_column_for_column_the_same_as_the_loaders(
        corpus_env, tmp_path, monkeypatch):
    """**M2（user）**：资料响应一侧走 `mm-corpus-add`、另一侧走装载器的 `_mm_users`。

    红的样子：`depth` / `detail_state` 抄错（这一份是完整资料 ⇒ 0 / full）；
    把"这次观测没说"的计数列写成 `0` 而不是 `None`（装载器给的是 `None`）。
    """
    body = fixture_bytes(USER_FILE)
    monkeypatch.setattr(corpus, "_http_get", _Transport(body))
    assert corpus_env.add("user", USER_HEX)[0] == 0
    fetched = corpus_env.row("user", USER_HEX)

    loaded = _loader_rows(tmp_path, {f"{USER_HEX}__profile_p0.json": body},
                          "user", USER_HEX)
    assert loaded is not None
    assert set(fetched) == set(loader.MM_SCHEMA["user"])
    for column in loader.MM_SCHEMA["user"]:
        assert fetched[column] == loaded[column], (
            f"列 `{column}`：抓取入库 {fetched[column]!r} vs 装载器 {loaded[column]!r}")
    assert fetched == loaded


def test_m2_the_recorded_article_row_matches_the_loader_shape_unverified(
        corpus_env, tmp_path, monkeypatch):
    """**M2（article，形状 UNVERIFIED）**：列表项形状的两条路必须给出同一行。

    ⚠️ **UNVERIFIED**：`articles/{id}` 的**单实体**响应没有录制（爬虫只抓列表页），所以这条
    只说"列表项形状下两侧一致"，**不**声称单实体端点已被验证（spec §8.3）。
    包装页（`{"data": [item]}`）是测试造的外壳，**item 本身是真实录制**。
    """
    item = fixture_payload(ARTICLE_FILE)
    page = json.dumps({"data": [item]}, ensure_ascii=False).encode("utf-8")
    monkeypatch.setattr(corpus, "_http_get", _Transport(fixture_bytes(ARTICLE_FILE)))
    assert corpus_env.add("article", str(item["id"]))[0] == 0
    fetched = corpus_env.row("article", item["id"])

    owner = item["author"]["url_token"]
    loaded = _loader_rows(tmp_path, {f"{owner}__articles_p0.json": page},
                          "article", item["id"])
    assert loaded is not None
    for column in loader.MM_SCHEMA["article"]:
        assert fetched[column] == loaded[column], (
            f"列 `{column}`：抓取入库 {fetched[column]!r} vs 装载器 {loaded[column]!r}")
    assert fetched == loaded


def test_m2_the_recorded_pin_row_matches_the_loader_shape_unverified(
        corpus_env, tmp_path, monkeypatch):
    """**M2（pin，形状 UNVERIFIED）**：同 article 那条；`body_text` 走 `pin_to_text`。

    ⚠️ **UNVERIFIED**：`pins/{id}` 的单实体响应没有录制（spec §8.3）。
    """
    item = fixture_payload(PIN_FILE)
    page = json.dumps({"data": [item]}, ensure_ascii=False).encode("utf-8")
    monkeypatch.setattr(corpus, "_http_get", _Transport(fixture_bytes(PIN_FILE)))
    assert corpus_env.add("pin", str(item["id"]))[0] == 0
    fetched = corpus_env.row("pin", item["id"])

    owner = item["author"]["url_token"]
    loaded = _loader_rows(tmp_path, {f"{owner}__pins_p0.json": page}, "pin", item["id"])
    assert loaded is not None
    for column in loader.MM_SCHEMA["pin"]:
        assert fetched[column] == loaded[column], (
            f"列 `{column}`：抓取入库 {fetched[column]!r} vs 装载器 {loaded[column]!r}")
    assert fetched == loaded


def test_m2_the_question_row_matches_the_loader_even_though_its_endpoint_is_gone(tmp_path):
    """**M2（question）**：`parse_raw` 的问题行 == 装载器从**同一份**回答响应里造的问题行。

    为什么只能在函数层比：`questions/{id}` 实测 403、`question` 走的是分页族 ⇒
    `mm-corpus-add question` **仍然必然被拒**（spec §5.3/§8）。所以这里比 `parse_raw`
    与装载器的行，不比命令。
    """
    body = fixture_bytes(ANSWER_FILE)
    question = json.loads(body.decode("utf-8"))["question"]
    fetched = corpus.parse_raw("question", question["id"],
                               json.dumps(question, ensure_ascii=False).encode("utf-8"))
    loaded = _loader_rows(tmp_path, {f"{ANSWER_ID}__answer_detail_p0.json": body},
                          "question", question["id"])
    assert loaded is not None
    # `parse_raw` 的 values **不含 `src_id`**（身份由 key 给），装载器的行含它 ⇒ 去掉再比。
    assert loaded.pop("src_id") == int(question["id"]), "装载器的身份就是问题 id"
    assert fetched == loaded, f"parse_raw {fetched!r} vs 装载器 {loaded!r}"
    for column in set(loader.MM_SCHEMA["question"]) - {"src_id"}:
        assert fetched[column] == loaded[column], column


def test_a_single_entity_ingest_writes_exactly_one_entity(corpus_env, monkeypatch):
    """单实体入库**只写一条实体**：不补 author 的用户行、不造嵌套的 question 行（spec §8.4）。

    红的样子：顺手把嵌套对象也写进去 ⇒ head 前进不止 1、库里多出 user/question 行。
    （理由与 `mm-corpus-delete` 不发明级联同构：一条命令的语义是"把这一条实体观测入库"。）
    """
    monkeypatch.setattr(corpus, "_http_get", _Transport(fixture_bytes(ANSWER_FILE)))
    assert corpus_env.add("answer", ANSWER_ID)[0] == 0
    assert corpus_env.head() == 1, "一次 add = 一次提交（不是一个实体 + 它顺带发现的一切）"

    store = MultiModelStore(str(corpus_env.store))
    try:
        assert list(store.all_rows("user")) == [], "没有补 author 的用户行"
        assert list(store.all_rows("question")) == [], "没有造嵌套的问题行"
        assert len(list(store.all_rows("answer"))) == 1
    finally:
        store.close()


# ============================================================================
# 全量扫查：71812 条真实录制（录制不在时 skip）
# ============================================================================

def _declaration_is_honest(kind: str, payload: dict, where: str) -> None:
    """只留**声明的读取字段**再投影一次，结果必须与全 payload 相同。

    这条证明"声明 ⊇ 实际读"：谁偷偷读了没声明的字段，子集里的那一格就是 `None` 而全
    payload 里不是 ⇒ 两行不等。没有它，`PLATFORM_FIELDS` 只是注释。
    """
    subset = {key: value for key, value in payload.items()
              if key in loader.PLATFORM_FIELDS[kind] or key in loader.PLATFORM_IGNORED[kind]}
    subset.pop("type", None)                      # 类型闸也读它，但投影不碰
    full_row = loader.PLATFORM_KINDS[kind].project(payload)
    subset_row = loader.PLATFORM_KINDS[kind].project(subset)
    assert full_row == subset_row, (
        f"{where}：投影读了**没声明**的字段（只给声明字段时结果不同）——"
        f"全 {full_row!r} vs 子集 {subset_row!r}")


@needs_recordings
def test_every_real_recording_projects_or_is_refused_for_the_stated_reason():
    """**全量扫查**：`data/crawl/raw/` 里每一条真实录制都要有**可解释的下场**。

    三件事一起断：

    1. **有效的**实体对象必须**全部投影成功**（任何一条抛 ⇒ 红，消息带文件名）；
    2. `{"error": …}` 的必须被**错误对象闸**拒（消息里带平台的 `code`），不许被报成别的；
    3. **声明诚实**：每个**不同键集**抽样一次，"只给声明字段"的投影结果必须与全 payload 相同
       （证明 `PLATFORM_FIELDS` 不是一份过期注释）。

    外加"确实扫到了东西"的基数断言（否则 glob 为空时这条会在空集合上恒真）。
    """
    problems: list[str] = []
    checked = {"user": 0, "question": 0, "answer": 0, "article": 0, "pin": 0}
    errors = {"user": 0, "answer": 0}
    #: kind → 每个**出现过的键集**留一个样本（键集只有几十种，留得住；诚实性检查用它）。
    samples: dict[str, dict[tuple, dict]] = {kind: {} for kind in checked}

    def expect_ok(kind: str, payload: dict, where: str) -> None:
        try:
            row = loader.PLATFORM_KINDS[kind].project(payload)
        except Exception as exc:                      # noqa: BLE001 - 全量扫查要收集，不许中断
            problems.append(f"{where}: {kind} 投影失败：{exc}")
            return
        if row is None:
            problems.append(f"{where}: {kind} 的投影返回 None（有效 payload 不该被跳过）")
            return
        if not row:
            problems.append(f"{where}: {kind} 的投影给了一个空行")
            return
        samples[kind].setdefault(tuple(sorted(payload)), payload)

    for path in sorted(RAW.glob("*__profile_p0.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if "error" in payload:
            errors["user"] += 1
            try:
                loader.project_payload("user", "0" * 32, payload)
            except ValueError as exc:
                if "错误对象" not in str(exc):
                    problems.append(f"{path.name}: 错误对象被报成了别的：{exc}")
            else:
                problems.append(f"{path.name}: 错误对象竟然被投影成功了")
            continue
        checked["user"] += 1
        expect_ok("user", payload, path.name)

    for path in sorted(RAW.glob("*__answer_detail_p0.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if "error" in payload:
            errors["answer"] += 1
            try:
                loader.project_payload("answer", path.name.split("__")[0], payload)
            except ValueError as exc:
                if "错误对象" not in str(exc):
                    problems.append(f"{path.name}: 错误对象被报成了别的：{exc}")
            else:
                problems.append(f"{path.name}: 错误对象竟然被投影成功了")
            continue
        checked["answer"] += 1
        expect_ok("answer", payload, path.name)
        question = payload.get("question")
        if isinstance(question, dict):
            checked["question"] += 1
            expect_ok("question", question, path.name + "#question")

    for family, kind in (("answers_p0", "answer"), ("articles_p0", "article"),
                         ("pins_p0", "pin")):
        for path in sorted(RAW.glob(f"*__{family}.json")):
            payload = json.loads(path.read_text(encoding="utf-8"))
            for index, item in enumerate(payload.get("data") or []):
                if not isinstance(item, dict):
                    continue
                checked[kind] += 1
                expect_ok(kind, item, f"{path.name}#data[{index}]")

    # 1) "确实扫到了东西"（否则下面的空集合断言是恒真）
    assert checked["user"] > 30000, checked
    assert checked["answer"] > 50000, checked          # 详情版 + 列表版
    assert checked["question"] > 8000, checked
    assert checked["article"] > 10000, checked
    assert checked["pin"] > 19000, checked
    assert errors["user"] > 600 and errors["answer"] > 10, errors
    # 2) 有效的一个都不许失败；错误对象全部按"错误对象"拒
    assert problems == [], (
        f"全量扫查有 {len(problems)} 条问题（前 5 条）：\n" + "\n".join(problems[:5]))
    # 3) 声明诚实：每个出现过的键集抽样一次
    for kind, by_key_set in samples.items():
        assert by_key_set, f"{kind} 一个样本都没留下（扫查逻辑坏了）"
        for key_set, sample in by_key_set.items():
            _declaration_is_honest(kind, sample, f"{kind} 的键集 {key_set}")
