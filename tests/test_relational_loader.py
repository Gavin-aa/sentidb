"""载入器：三条实测提取规则 + 外键补行 + 幂等。

本文件分三层，缺一层就漏一类错：

1. **提取规则**（`html_to_text` / `pin_to_text` / `pick_body`）——纯函数，不需要数据。
2. **外键与悬空读数**（`foreign_key_violations`，以及"外键真的会炸"）——Task 1 发现计划
   把 7 条外键全丢了（G2），所以这里必须**在载入器这一侧**再证明一次它咬人。
3. **真实数据**（`data/crawl/raw/`，不在仓库里 ⇒ 没有就 skip）——设计文档 §1 的
   3,690 / 1,398 / 1,439 / 331 / 552 / 4,115 / 2,299 与"悬空边 0"是对着真数据量的，
   合成夹具只能证明代码路径通，证不了那张表。
"""
import json
import sqlite3
from pathlib import Path

import pytest

from sentidb.relational import loader
from sentidb.relational.store import RelationalStore

RAW_DIR = (Path(__file__).resolve().parents[1] / "data" / "crawl" / "raw")

needs_data = pytest.mark.skipif(
    not RAW_DIR.is_dir(),
    reason=f"真实抓取数据不在本机（{RAW_DIR}）；data/ 不入库，所以只在有数据的机器上跑")


# ---------------------------------------------------------------- 规则 2：块级换行

def test_block_tags_become_newlines_so_paragraphs_do_not_glue_together():
    """实测的现场：`…台式不会？` 与 `真实的情况是这样的：` 粘上就**改变语义**。

    断言的是一条**具体文本**，不是"含有换行"——后者在"随便哪里加个换行"下也绿。
    """
    html = "<p>那台式不会？</p><p>真实的情况是这样的：</p>"
    assert loader.html_to_text(html) == "那台式不会？\n真实的情况是这样的："
    # 反面：朴素剥标签的结果是把两段粘成一句——这正是这条规则要挡的东西
    assert "台式不会？真实的情况" not in loader.html_to_text(html)


def test_inline_tags_are_deleted_and_images_are_dropped():
    assert loader.html_to_text('<b>粗</b><span>体</span><a href="x">链接</a>') == "粗体链接"
    # `img`/`noscript` 是**换成空格再归一化**（不是直接删）：直接删会把 `前` 与 `后`
    # 粘成一个词。断言的正是这个"留一格"的行为——它是实测脚本里的原样，别"顺手改好看"。
    assert loader.html_to_text('前<img src="a.png">后') == "前 后"
    assert loader.html_to_text('前<noscript>没用</noscript>后') == "前 后"
    assert loader.html_to_text("<li>一</li><li>二</li>") == "一\n二"
    assert loader.html_to_text("<h2>标题</h2>正文<br>下一行") == "标题\n正文\n下一行"


def test_whitespace_is_normalized_and_none_is_empty():
    """规则 3：实测有 2 条"差异"纯粹是列表版 URL 前的缩进空格，不是内容差异。"""
    assert loader.html_to_text("<p>  一段\u3000话  </p>") == "一段 话"
    assert loader.html_to_text("<p>甲</p>\n\n\n<p>乙</p>") == "甲\n乙"
    assert loader.html_to_text("") == ""
    assert loader.html_to_text(None) == ""


def test_pin_blocks_use_own_text_not_the_emoji_markers():
    """想法的 `content` 是块数组；`content` 字段带 `[捂脸]` 这类标记，不能喂给向量模型。"""
    assert loader.pin_to_text([{"own_text": "块一"}, {"content": "块二"}]) == "块一\n块二"
    # 块里同时有 `own_text` 和 `content` 时取前者：后者带 `[捂脸]` 这类标记
    assert loader.pin_to_text([{"own_text": "纯文本", "content": "纯文本[捂脸]"}]) == "纯文本"
    assert loader.pin_to_text("不是数组") == ""
    assert loader.pin_to_text(None) == ""


# ---------------------------------------------------------------- 规则 1 / 3：取更完整的

def test_pick_body_keeps_the_longer_version_and_says_which_side_won():
    """规则 1：14 条回答的列表版**真的被截断**（中位差 8 字），所以必须逐条比、取更长的。

    这条用例是"只 glob 详情版文件"实现不了的：列表版与详情版**同样有 1,439 条回答**，
    行数一样，差别只在正文——拿行数当验收的话，正文被截断也看不出来。
    """
    assert loader.pick_body("短的", "更长的详情正文") == ("更长的详情正文", False)
    assert loader.pick_body("列表版更长的一段", "短") == ("列表版更长的一段", True)


def test_pick_body_prefers_the_detail_version_on_a_tie_and_tolerates_missing_sides():
    """长度打平取详情版（它是权威版）；只有一边在也照样出正文，不炸。"""
    assert loader.pick_body("一样长", "一样长") == ("一样长", False)
    assert loader.pick_body(None, "只有详情版") == ("只有详情版", False)
    assert loader.pick_body("只有列表版", None) == ("只有列表版", True)
    assert loader.pick_body(None, None) == ("", False)


def test_read_json_survives_a_broken_file(tmp_path):
    """半截写坏的文件不该掀掉整次载入——真实数据目录里就有不可解析的响应。"""
    good = tmp_path / "good.json"
    good.write_text('{"a": 1}', encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text('{"a": ', encoding="utf-8")
    assert loader.read_json(good) == {"a": 1}
    assert loader.read_json(bad) is None
    assert loader.read_json(tmp_path / "nosuch.json") is None


# ---------------------------------------------------------------- 夹具：一个最小 raw 目录

def _write(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _fixture_raw(tmp_path: Path) -> Path:
    """一个最小的 `raw/`：覆盖七张表、三条提取规则与外键补行的三种端点。"""
    raw = tmp_path / "raw"
    raw.mkdir()
    _write(raw / "u1__followees_p0.json", {"data": [{"id": "u2", "name": "被关注的人"}]})
    _write(raw / "u1__profile_p0.json", {"id": "u1", "url_token": "u1", "name": "我",
                                         "follower_count": 7, "vip_info": {"is_vip": True}})
    # 回答 7：详情版更长 ⇒ 详情版赢（规则 1 的正常情形）
    _write(raw / "a1__answer_detail_p0.json",
           {"id": 7, "content": "<p>详情版正文更长一些</p>", "created_time": 100,
            "updated_time": 200, "voteup_count": 5, "comment_count": 3,
            "reaction": {"statistics": {"like_count": 1, "favorites": 2}},
            "question": {"id": 5, "title": "题", "created": 1, "updated_time": 2},
            "author": {"id": "u3", "name": "作者"}})
    # 回答 8：列表版更长 ⇒ 列表版赢（14 条之外的少数情形，值必须是列表版）
    _write(raw / "a2__answer_detail_p0.json",
           {"id": 8, "content": "<p>短</p>", "created_time": 1, "updated_time": 2,
            "question": {"id": 5, "title": "题"}, "author": {"id": "u3"}})
    _write(raw / "u1__answers_p0.json",
           {"data": [{"id": 7, "content": "<p>列表版被截断的正文</p>"},
                     {"id": 8, "content": "<p>列表版更长的一段正文</p>"}]})
    _write(raw / "u1__articles_p0.json",
           {"data": [{"id": 9, "title": "文章", "excerpt": "摘要",
                      "author": {"id": "u4"}, "created": 3, "updated": 4}]})
    _write(raw / "u1__pins_p0.json",
           {"data": [{"id": 11, "author": {"id": "u5"},
                      "content": [{"own_text": "块一"}, {"content": "块二"}]}]})
    # 评论（2026-10-02 加）：回答 7 的评论分在**两页**里 —— 一次覆盖三件事：
    #   ① 回答 id 要从**文件名**取（名字形如「回答id + 双下划线 + answer_comments + 页号」✓，
    #      与 articles/pins 同一招 ✓）—— ⚠️ 这里**不写完整的文件名**：那个名字是**构造出来的**
    #      ✗，写全了会被 `check_doc_references` 当成指向一个真实文件的引用 ✗；
    #   ② **多页都要读**（`_load_comments` 逐页 glob ✓ ——
    #      只读第 0 页的话第二页会**静默丢掉** ✗）；
    #   ③ 作者 `u6` **只在评论里出现过** ⇒ 必须靠 `_insert_placeholder_user` 补行 ✓，
    #      否则 `comments.author_id` 的外键直接 `IntegrityError` ✗。
    _write(raw / "7__answer_comments_p0.json",
           {"data": [{"id": 101, "content": "<p>评论一</p>", "like_count": 4,
                      "created_time": 300, "child_comment_count": 1,
                      "author": {"id": "u3", "name": "作者"}, "is_author": True}]})
    _write(raw / "7__answer_comments_p1.json",
           {"data": [{"id": 102, "content": "<p>评论二</p>", "dislike_count": 1,
                      "created_time": 301, "author": {"id": "u6", "name": "路人"}},
                     # **没有作者的评论必须跳过**（`author_id NOT NULL` + 外键）
                     {"id": 103, "content": "<p>匿名</p>", "created_time": 302}]})
    return raw


def test_the_two_table_lists_agree():
    """**两份平行的清单必须同集合**（2026-10-02 加，因为漏改一份真的炸过 ✓）。

    `schema.TABLES`（关系侧真值）与 `MM_ROW_TABLES`（多模型侧"哪些表有实体 kind"）
    是**两份表示** ✗。加 `comments` 时我只改了前者 ✓、漏了后者 ✗ ⇒
    迁移脚本的判据 1 跑到 `comments` 时 `KeyError` ✓ —— 而评论其实**装进去了** ✓
    （6 条向量行是证据 ✓），只是**没被数出来** ✗。

    `follows` / `contents` 在 `MM_ROW_TABLES` 里**故意没有** ✓（它们是派生的：
    边 / 多态正文 ✓，由 `multimodel_counts` 另算 ✓），所以这里把它们补进左边再比 ✓。
    """
    from sentidb.relational import schema as schema_mod

    multimodel_side = set(loader.MM_ROW_TABLES) | {"follows", "contents"}
    assert multimodel_side == set(schema_mod.TABLES), (
        "两份表清单漂了：多模型侧多的 "
        f"{sorted(multimodel_side - set(schema_mod.TABLES))}、"
        f"关系侧多的 {sorted(set(schema_mod.TABLES) - multimodel_side)}"
        "——加一张表要**同时**改 `schema.py` 与 `loader.MM_ROW_TABLES` ✗")


def test_load_all_fills_every_table_and_the_edge_endpoints(tmp_path):
    raw = _fixture_raw(tmp_path)
    with RelationalStore(tmp_path / "db.sqlite") as store:
        store.create_schema()
        counts = loader.load_all(store, raw)
        # 关注边的两端、回答/文章/想法的作者都可能**只有 id**，补行是硬要求：
        # u1（我）来自 profile、u2 来自列表、u3/u4/u5 只有 id、**u6 只在评论里出现** ⇒ 6 行
        assert counts == {"users": 6, "questions": 1, "answers": 2, "articles": 1,
                          "pins": 1, "follows": 1, "contents": 4, "comments": 2,
                          "answers_from_list": 1}
        assert loader.foreign_key_violations(store) == []
        # 评论：**两页都读到了** ✓、回答 id 从文件名取 ✓、没有作者的那条被跳过 ✓
        assert [tuple(r) for r in store.execute(
            "SELECT comment_id, answer_id, author_id FROM comments ORDER BY comment_id"
        )] == [(101, 7, "u3"), (102, 7, "u6")]
        assert tuple(store.execute("SELECT depth, detail_state FROM users WHERE user_id='u1'"
                                   ).fetchone()) == (0, "full")
        assert store.execute("SELECT detail_state FROM users WHERE user_id='u2'"
                             ).fetchone()[0] == "list"
        # 规则 1 的落地：一条取详情版（更长），一条取列表版（更长）
        bodies = {row[0]: row[1] for row in
                  store.execute("SELECT answer_id, body_text FROM answers")}
        assert bodies == {7: "详情版正文更长一些", 8: "列表版更长的一段正文"}
        assert store.execute("SELECT body_text FROM pins").fetchone()[0] == "块一\n块二"
        assert store.execute("SELECT body_text FROM contents WHERE owner_type='article'"
                             ).fetchone()[0] == "摘要"


def test_load_all_is_idempotent(tmp_path):
    """跑两遍行数必须一样——用的是 `OR IGNORE/REPLACE` + 主键，不是"先删库再建"。"""
    raw = _fixture_raw(tmp_path)
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
        first = loader.load_all(store, raw)
        second = loader.load_all(store, raw)
        states = [tuple(row) for row in
                  store.execute("SELECT user_id, detail_state, depth FROM users "
                                "ORDER BY user_id")]
    assert first == second
    # `u6` 是**只在评论里出现过**的作者（2026-10-02 加）⇒ 靠补行进来，深度与别的
    # "只有 id"的用户一样是 2（`DEPTH_BODY`）✓。
    assert states == [("u1", "full", 0), ("u2", "list", 1), ("u3", "list", 2),
                      ("u4", "list", 2), ("u5", "list", 2), ("u6", "list", 2)]


def test_load_all_is_atomic_when_a_later_phase_explodes(tmp_path, monkeypatch):
    """载入是一个事务：中途炸掉不许留下半张表（否则"载入成功但少一半"没法分辨）。"""
    raw = _fixture_raw(tmp_path)
    with RelationalStore(tmp_path / "db.sqlite") as store:
        store.create_schema()

        def boom(store_, raw_dir):
            raise RuntimeError("第 37 个文件炸了")

        monkeypatch.setattr(loader, "_load_pins", boom)
        with pytest.raises(RuntimeError, match="第 37 个文件炸了"):
            loader.load_all(store, raw)
        assert loader.table_counts(store)["users"] == 0
        assert loader.table_counts(store)["follows"] == 0


# ---------------------------------------------------------------- 外键真的会炸（G2）

def test_a_follow_edge_whose_endpoint_has_no_row_is_rejected_by_the_loader_path(tmp_path):
    """G2 之后这条才是承重的：Task 1 之前表上**一条外键都没有**，悬空边会静默入库。

    `match="FOREIGN KEY"` 是关键：不写的话，"因为 NOT NULL 失败"也会让这条绿。
    直接插边 = "载入器省掉补行那一步"的现场；走完整流程则必须先补行、于是插得进去。
    """
    raw = _fixture_raw(tmp_path)
    with RelationalStore(tmp_path / "db.sqlite") as store:
        store.create_schema()
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            store.execute("INSERT INTO follows VALUES(?,?)", ("u1", "u2"))  # 两个端点都还没有行
        store.rollback()
        counts = loader.load_all(store, raw)          # 载入器自己补行，所以同一条边能进
        assert counts["follows"] == 1
        assert loader.foreign_key_violations(store) == []


def test_foreign_key_violations_sees_an_orphan_that_got_in_through_a_half_open_connection(
        tmp_path):
    """`PRAGMA foreign_key_check` 的读数必须**真的会动**。

    悬空行只能从"没开外键的连接"塞进去（这正是 G2 描述的那台时光机）：
    先用一个裸连接写一条孤儿边，再用本模块的读数抓它。少了这条，
    `foreign_key_violations()` 恒返回 `[]` 也会绿。
    """
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
        loader.load_all(store, _fixture_raw(tmp_path))
        assert loader.foreign_key_violations(store) == []
    half_open = sqlite3.connect(path)
    try:
        assert half_open.execute("PRAGMA foreign_keys").fetchone()[0] == 0  # 默认是关的
        half_open.execute("INSERT INTO follows VALUES(?,?)", ("f" * 32, "e" * 32))
        half_open.commit()
    finally:
        half_open.close()
    with RelationalStore(path) as store:
        # `follows` 这条边**两个**端点都没有 users 行，所以两条外键各报一行
        # （`(表, 行号, 被引用表, 第几条外键)`）；行号 2 是那条孤儿边自己的 rowid。
        assert loader.foreign_key_violations(store) == [
            ("follows", 2, "users", 0), ("follows", 2, "users", 1)]


# ---------------------------------------------------------------- 真实数据：设计文档 §1

@needs_data
def test_the_real_data_reproduces_the_design_doc_table(tmp_path):
    """载入器**把原始数据装全了** ✓ —— 逐表下界 + 三条不变量 ✓。

    ⚠️ **2026-10-11 改**：原来这九个数是**等式** ✗（`counts == {…126308, 3440, 3604…}` ✓）。
    它们是"设计文档 §1 那张表" ✓ —— 而那张表本身就是**一份 2026-10-02 的现场读数** ✗
    ⇒ 爬虫一扩数据就红 ✓（`questions` 3,440 → 7,574 ✓、`answers` 3,604 → 8,410 ✓、
    `contents` 33,113 → 37,909 ✓），而**载入器完全是对的** ✓。那是
    "把现场读数当成不变量" ✗（本仓库反复栽的那一类 ✓）。

    现在断**逐表下界** ✓ —— 这条用例真正要防的那件事**原样保住** ✓：
    「载入器少装一批回答 ✓」或「外键补行少补一个端点（⇒ `follows` 少一批边 ✓）」
    会让对应那一格掉到下界以下 ✓ ⇒ 当场红 ✓。**下界要用 2026-10-02 的读数** ✓
    （那天之后只多不少 ✓），所以它**不会**再随数据长而红 ✓。
    """
    with RelationalStore(tmp_path / "db.sqlite") as store:
        store.create_schema()
        counts = loader.load_all(store, RAW_DIR)
        # 逐表下界 ✓：**多了是正常的**（爬虫在长 ✓），**少了才是漏装** ✗。
        floor = {"users": 126308, "questions": 3440, "answers": 3604,
                 "articles": 10791, "pins": 19755, "follows": 152601,
                 "contents": 33113, "comments": 37236, "answers_from_list": 4}
        for table, want in floor.items():
            assert counts[table] >= want, (
                f"{table}: 装进来 {counts[table]} 条，比 2026-10-02 的读数 "
                f"{want} 还**少** ✗ ⇒ 不是「数据长了」✓，是**漏装了** ✗")
        assert loader.foreign_key_violations(store) == []
        full = store.execute("SELECT COUNT(*) FROM users WHERE detail_state='full'"
                             ).fetchone()[0]
        orphans = store.execute(
            "SELECT COUNT(*) FROM follows f WHERE "
            "f.follower_id NOT IN (SELECT user_id FROM users) OR "
            "f.followee_id NOT IN (SELECT user_id FROM users)").fetchone()[0]
        # ⚠️ 这条查询**必须在 with 里面** ✓ —— 我第一版把它写在了 `with` 之外 ✗，
        # 于是 `sqlite3.ProgrammingError: Cannot operate on a closed database` ✓
        # （那不是断言失败，是**用例自己写错了** ✗ —— 而它看起来也"红了" ✓）。
        #
        # 口径只用 `url_token` ✓：`name` **本来就允许为空** ✓（真库今天有 **3** 行
        # `full` 且 `name` 为空 ✓）⇒ 把 `name` 也钉上就是一条**错的**不变量 ✗。
        shell = store.execute(
            "SELECT COUNT(*) FROM users WHERE detail_state='full' "
            "AND COALESCE(url_token, '') = ''").fetchone()[0]
    # ⚠️ 2026-10-10 改：`detail_state='full'` 会**随着爬取长** ✗ ——
    # 2026-10-02 的快照是 2475 ✓，而 10-10 早上爬到了 **3602** ✓
    # （爬虫正在跑 ⇒ 它还会长 ✓）。钉死它就等于"每爬一轮红一次" ✗ ——
    # 那正是本仓库反复记的「把现场读数当成不变量」✗。
    #
    # 改成断**不变量** ✓：「`full` 的每一行都真的有 `url_token`」✓
    # （详情页一定带它 ✓）。一句 `UPDATE … SET detail_state='full'` 假造不出这个 ✓，
    # 而"载入器把占位行标成 full"会当场红 ✓（当时的注入探针 ✓，未入库）。
    #
    # 顺带一条现场读数：`counts` 那 9 个数字**照旧全部通过** ✓ ——
    # 爬虫涨的是"抓全了的用户数" ✓，**不是用户总数** ✓
    # （那些行早就以占位行的身份在库里 ✓，与爬虫三态口径对得上 ✓）。
    assert full >= 2475, f"full={full} 比 2026-10-02 的快照还少 ✗"
    # ✅ 2026-10-10 **这条不变量证成了** ✓（当时的注入探针 ✓，未入库）：
    # 注入"**抓完资料却把 `url_token` 写空**"（映射写错一类 ✓）⇒ 本条**变红** ✓，还原后绿 ✓。
    #
    # ⚠️ 而证明过程本身留下一条**结论** ✓：前三处注入都**打不出**这个状态 ✗ ——
    # ① `_placeholder` 的参数默认值（调用点显式传参 ⇒ 空操作 ✓）
    # ② `_mm_user_row`（那是**多模型**那条路 ✓，本条走 `RelationalStore` ✓）
    # ③ 补行那条 INSERT 的 `'list'`（真库里 `url_token` 为空的是 **0** ✓ ——
    #    补行**也带 token** ✓ ⇒ 那条路造不出空壳 ✓）
    # ⇒ **"`full` 却没有 token"这件事，在今天的代码里没有任何一条路径能产生** ✓。
    # 它不是恒真断言 ✓（注入证明了它会红 ✓），而是一条**守着未来改动**的闸 ✓ ——
    # 这正是它该有的样子 ✓。
    assert shell == 0, f"{shell} 行的 detail_state='full' 却没有 url_token ⇒ 'full' 是假的 ✗"
    assert orphans == 0


@needs_data
def test_the_real_truncated_list_bodies_lose_to_the_detail_bodies(tmp_path):
    """规则 1 的实测现场：两版纯文本**真的不同**的那些回答，载入器取的是**更完整的**那个 ✓。

    这一条不量行数（两个版本行数一样），只量正文 ✓：把两版不同的挑出来，
    证明载入器取的符合规则 1 ✓。少了它，"只 glob 列表版文件"会**静默**截断一批回答 ✓。

    ⚠️ **2026-10-11 改**：那两个数原来是等式 ✗（`== 68` ✓、`== 63` ✓）——
    本轮 P1 又抓进 4,817 条父回答 ✓ ⇒ 实测变成 **77 / 71** ✓，而**载入器完全是对的** ✓。
    ⇒ 改成**下界** ✓：它保住的是"**这个现象还在**"✓（两版真的不同 ✓、详情版多半更长 ✓）；
    而"每一条到底取哪个"由下面那个循环**逐条**判 ✓ —— 那才是本条的真判据 ✓
    （它**独立复述**规则 1 ✓，不去调 `pick_body` ✓ ⇒ 不是自证 ✓）。
    """
    from sentidb.relational import loader as mod
    detail, listing = {}, {}
    for path in sorted(RAW_DIR.glob("*__answer_detail_p0.json")):
        answer = mod.read_json(path)
        if isinstance(answer, dict) and answer.get("id"):
            detail[str(answer["id"])] = mod.html_to_text(answer.get("content"))
    for path in sorted(RAW_DIR.glob("*__answers_p0.json")):
        for answer in (mod.read_json(path) or {}).get("data") or []:
            if isinstance(answer, dict) and answer.get("id"):
                listing.setdefault(str(answer["id"]), mod.html_to_text(answer.get("content")))
    differing = [(i, listing[i], detail[i]) for i in set(detail) & set(listing)
                 if listing[i] != detail[i]]
    # 下界（2026-10-02 的读数是 68 / 63 ✓；本轮实测 77 / 71 ✓）
    assert len(differing) >= 68, (
        f"两版不同的只有 {len(differing)} 条，比 2026-10-02 的 68 条还少 ✗ ⇒ "
        f"这个现象不该消失 ✓（查看是不是详情版没抓回来 ✓）")
    longer = sum(1 for _, listing_text, detail_text in differing
                 if len(detail_text) > len(listing_text))
    assert longer >= 63, (
        f"详情版更长的只有 {longer} 条（2026-10-02 是 63 ✓）⇒ "
        f"截断现象不该变少 ✓")
    with RelationalStore(tmp_path / "db.sqlite") as store:
        store.create_schema()
        loader.load_all(store, RAW_DIR)
        for answer_id, listing_text, detail_text in differing:
            stored = store.execute("SELECT body_text FROM answers WHERE answer_id=?",
                                   (int(answer_id),)).fetchone()[0]
            # 规则 1：取**更长**的那一版；**长度打平时取详情版**（详情版是权威版，列表版只是它的投影）。
            #
            # ⚠️ **这里不能用 `max(listing_text, detail_text, key=len)`** ✗ —— 它在**并列**时
            # 取的是**第一个**（列表版），而规则 1 在并列时取**详情版**。两者在"没有并列"时
            # 逐条相同，所以这个模型错了很久都没露出来 ✗；2026-10-02 扩数据之后真出现了
            # **1 条等长并列**（回答 `2089029131757425936`，两版都 386 字符、内容不同 ✓），
            # 这条断言当场红 ✓ —— **红的是模型，不是实现** ✓（`pick_body` 的 docstring 里
            # 就写着"长度打平时取详情版"）。
            #
            # 口径：**这条用例要独立复述规则，不能去调 `pick_body`** ✓ —— 调了就成了自证 ✓。
            expected = listing_text if len(listing_text) > len(detail_text) else detail_text
            assert stored == expected, answer_id
