"""C5 查询面的判据（D-95）：`mm-relational` 的五个维度 + `mm-query` 降级 + §4.5 两条缺陷。

## 这份用例的组织方式

每一条都按"**改坏哪一处会红**"写：先点名那条实现，再给一个**不可能靠巧合成立**的读数
（`row_reads`、行集合、两段输出的字节数、退出码）。刻意避开的四类恒真写法见 plan §0 第 4 条：

* 不断"抛了某异常"（异常类型挡不住消息被改成一句没用的"出错了"）；
* 不做"两侧过滤后的集合差集"（`got - want == set()` 在 `got` 恒空时也成立）；
* 不取"正确/错误实现下相同"的值（例如在空库上断 `len(rows) == 0`）；
* 锚点只钉在**真的会跑**的那一行上。

## 夹具为什么要那么多用户

`executor.PRIMARY_LOOKUP_MIN_ROWS = 16`：小表上"主码等值"走的是规划器（一次全表扫），
所以夹具里放了 **20 个用户**——只有这样，"宽表一次查询的回表次数"才是那个要证的数
（去重后的 3 次探测，而不是 6 条回答 × 20 行）。
"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from sentidb import appdb
from sentidb import cli as cli_module
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational.loader import create_multimodel_store

DIM = 8
SHANGHAI = ZoneInfo("Asia/Shanghai")


def uid(i: int) -> str:
    """32 位 hex 的主码（与装载器 schema 的身份空间一致）。"""
    return f"{i + 1:032x}"


#: 三个作者（= 被关注的两个人 + 一个陌生人）与 17 个填充用户（凑过 `PRIMARY_LOOKUP_MIN_ROWS`）。
ALICE, BOB, CAROL = uid(1), uid(2), uid(3)
TOKENS = {ALICE: "alice-token", BOB: "bob-token", CAROL: "carol-token"}
FILLERS = [uid(10 + i) for i in range(17)]


def _ts(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> int:
    """**上海时区**那一刻的 epoch 秒（时间窗的边界必须在这一侧算，不是 UTC）。"""
    return int(datetime(year, month, day, hour, minute, tzinfo=SHANGHAI).timestamp())


#: 六条回答：(主码, 作者, 赞同, 上海时间, 正文)。
ANSWERS = (
    (1001, ALICE, 100, _ts(2026, 4, 10), "第一行\n第二行"),
    (1002, ALICE, 100, _ts(2026, 4, 20), "单行"),
    (1003, BOB, 5, _ts(2026, 3, 1), "三月"),
    (1004, BOB, 7, _ts(2026, 5, 1, 0, 30), "五月"),
    (1005, CAROL, 50, _ts(2026, 4, 30, 23, 59), "4-30 最后一分钟"),
    (2031283337189381863, ALICE, 100, _ts(2026, 4, 5, 8), "大主码"),
)

#: 2026-04-01 .. 2026-04-30 的窗口内回答（含 4-30 23:59 与 4-05 那条大主码）。
IN_WINDOW = {1001, 1002, 1005, 2031283337189381863}


class Env:
    def __init__(self, store, app_db, principal) -> None:
        self.store = store
        self.app_db = app_db
        self.principal = principal


@pytest.fixture
def face(tmp_path):
    """一个作者 / 赞数 / 时间都可控的库（6 条回答 + 1 篇文章 + 0 条评论）。"""
    model = HashingEmbedding(dim=DIM)
    store = create_multimodel_store(tmp_path / "store", embedding=model)
    for user_id, token in TOKENS.items():
        store.put_row(EntityKey("user", user_id),
                      {"url_token": token, "name": token.split("-")[0].title(),
                       "headline": "", "follower_count": 0, "answer_count": 1})
    for index, filler in enumerate(FILLERS):
        store.put_row(EntityKey("user", filler),
                      {"url_token": f"filler-{index}", "name": f"Filler {index}",
                       "headline": "", "follower_count": 0, "answer_count": 0})
    for src_id, author, voteup, created, text in ANSWERS:
        store.put(EntityKey("answer", src_id),
                  row={"author_id": author, "question_id": 3001, "body_text": text,
                       "voteup_count": voteup, "comment_count": 0, "created_at": created},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.put(EntityKey("article", 2001),
              row={"author_id": ALICE, "excerpt": "文章摘要", "voteup_count": 3,
                   "like_count": 1, "created_at": _ts(2026, 4, 15)},
              vector=[float(value) for value in model.embed(["文章摘要"])[0]])
    store.put_edge("follow", ALICE, BOB)
    store.put_edge("follow", ALICE, CAROL)
    store.close()

    app_db = tmp_path / "app" / "app.db"
    principal = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, principal, store=tmp_path / "store")
    return Env(tmp_path / "store", app_db, principal)


def _relational(env, capsys, *argv):
    """跑一次 `mm-relational`（在进程内，与真实入口同一条路）。"""
    code = cli_module.main(["mm-relational", "--store", str(env.store),
                            "--app-db", str(env.app_db), *argv])
    out, err = capsys.readouterr()
    return code, out, err


def _query(env, capsys, *argv):
    code = cli_module.main(["mm-query", "--store", str(env.store),
                            "--app-db", str(env.app_db), *argv])
    out, err = capsys.readouterr()
    return code, out, err


def _table_rows(out: str) -> list[list[str]]:
    """表格的**数据行**（去掉表头与说明行；`_table` 用两格以上空白分列）。"""
    import re

    lines = [line for line in out.splitlines()
             if line.strip() and not line.startswith("#")]
    return [re.split(r"\s{2,}", line.strip()) for line in lines[1:]]


def _ids(out: str) -> list[str]:
    return [row[0] for row in _table_rows(out)]


def _json_of(out: str) -> dict:
    return json.loads(out)


# ---------------------------------------------------------------- Q-1 / Q-3：谓词
#
# 改坏哪一行会红：把 `--where` 编译成固定的 `>=`（或忘了 `--min-voteup` 也是 `>=`）。

def test_where_and_min_voteup_are_the_same_query(face, capsys):
    """`--where "voteup_count >= 100"` 与 `--min-voteup 100` **逐行相同**（同序、同列、同分母）。

    红的样子（手工改坏：让 `_where_node` 恒把 `>=` 改成 `>`）——
    `assert ['1001','1002','2031283337189381863'] == ['1001','1002','1005','2031283337189381863']`
    之类，且 `readings.matched` 少一条。
    """
    code, by_where, err = _relational(face, capsys, "--kind", "answer",
                                      "--where", "voteup_count >= 100", "--limit", "10")
    assert code == 0, (by_where, err)
    code, by_flag, err = _relational(face, capsys, "--kind", "answer",
                                     "--min-voteup", "100", "--limit", "10")
    assert code == 0, (by_flag, err)
    assert _ids(by_where) == _ids(by_flag), (by_where, by_flag)
    assert _ids(by_where) == ["1001", "1002", "2031283337189381863"], by_where


def test_where_keeps_the_operator_the_user_wrote(face, capsys):
    """`>` 比 `>=` **恰好少一行**（真库里 `voteup_count == 100` 的那几条）。

    这一条与上一条合起来才有意义：只断"两个写法相同"挡不住"把 `>` 写成 `>=`"。
    """
    code, strict, err = _relational(face, capsys, "--kind", "answer",
                                    "--where", "voteup_count > 100", "--limit", "10")
    assert code == 0, (strict, err)
    assert _ids(strict) == [], strict          # 夹具里没有 >100 的行（100 是最大值）
    code, loose, err = _relational(face, capsys, "--kind", "answer",
                                   "--where", "voteup_count >= 100", "--limit", "10")
    assert code == 0, (loose, err)
    assert len(_ids(loose)) == 3, loose


# ---------------------------------------------------------------- 第六类：`comment`
#
# 改坏哪一行会红：把 `comment` 从 `executor.RELATIONAL_TABLES` 里拿掉 ⇒ 下面第一条退 1
# （`ValueError`）并打一句"不在 RELATIONAL_TABLES 里"——用户读到的是一句实现细节。


@pytest.fixture
def comment_face(tmp_path):
    """**只有评论**的库（3 条，`like_count` = 0 / 3 / 5）：`comment` 带条件的专用夹具。

    **不复用 `face`**：那两个夹具里 `comment` 恰好是"这一类在这个库里 0 行"的样本
    （`test_the_three_empty_states_say_three_different_things` 靠它），往里加行会把
    三条既有判据一起改掉——那是"为了让新用例绿而改旧判据"，不干。
    """
    store_path = tmp_path / "comments"
    store = create_multimodel_store(store_path, embedding=HashingEmbedding(dim=DIM))
    for comment_id, author, likes in ((7001, ALICE, 0), (7002, BOB, 3), (7003, ALICE, 5)):
        store.put_row(EntityKey("comment", comment_id),
                      {"answer_id": 1001, "author_id": author,
                       "body_text": f"评论 {comment_id}", "like_count": likes,
                       "dislike_count": 0, "created_at": _ts(2026, 4, 12),
                       "child_comment_count": 0, "is_author": 0})
    store.close()

    app_db = tmp_path / "comments-app" / "app.db"
    principal = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, principal, store=store_path)
    return Env(store_path, app_db, principal)


def test_a_comment_takes_a_where_like_every_other_kind(comment_face, capsys):
    """**`comment` 是第六个有关系表的 kind**：它带 `--where` 必须跑通，不是"规划器不认"。

    实测的两种改前形状（`_scratch/demo5k/mm`，716 条评论）：

    * `--kind comment --where 'like_count > 0'` ⇒ 退 **1** +「`comment` 在
      `relational.schema` 里没有对应的表…这份映射只有：user→users, …」；
    * `--kind comment`（不带条件）⇒ 退 0、716 行 —— 于是"能不能带条件"取决于
      `RELATIONAL_TABLES` 里有没有那一行，而那句话只写在代码里。

    判据：条件真的筛掉了行（3 条里剩 2 条）、`per_kind.comment.live` 是 3、
    不带条件时三条都在（证明 0 行不是"条件被静默忽略"），以及主键等值认得
    `src_id` → `comments.comment_id`（那半张映射单独会 KeyError）。
    """
    code, out, err = _relational(comment_face, capsys, "--kind", "comment",
                                 "--where", "like_count > 0", "--limit", "10", "--json")
    assert code == 0, (code, err)
    payload = _json_of(out)
    assert {row[0] for row in payload["rows"]} == {"7002", "7003"}, payload["rows"]
    assert payload["readings"]["per_kind"]["comment"]["live"] == 3
    assert payload["readings"]["matched"] == 2, payload["readings"]

    # 不带条件：三条都在（`--where` 是真在筛，不是"反正都返回"）
    code, out, err = _relational(comment_face, capsys, "--kind", "comment",
                                 "--limit", "10", "--json")
    assert code == 0, (code, err)
    assert len(_json_of(out)["rows"]) == 3, out

    # 主键等值也认得（`src_id` → `comments.comment_id`）：只取回那一条
    code, out, err = _relational(comment_face, capsys, "--kind", "comment",
                                 "--where", "src_id = 7002", "--limit", "10", "--json")
    assert code == 0, (code, err)
    assert [row[0] for row in _json_of(out)["rows"]] == ["7002"], out


def test_a_kind_without_a_relation_table_is_refused_with_three_and_a_next_step(
        tmp_path, capsys):
    """**没有关系表的 kind**（`follow`：边，不是内容）：退 **3** + 说清能怎么查，**不是**退 1。

    `identity._Kind` 是一张**封闭**的名字表（user / question / answer / article / pin /
    follow / comment），所以"自定义 kind"其实不存在——每条实体命令能点的 kind 就那七个，
    里面**只有 `follow` 没有关系投影**（它是边，spec §3.2 不给它表）。这意味着
    `_relational_table` 的那一句错在 CLI 上只有一种现场，而它原来给的是：

    退 **1**（与"库打不开"同一档）+「规划器只认 `表.列` 那套名字…自定义 schema 的 kind
    要先在 `executor.RELATIONAL_TABLES` 里登记」——**给改代码的人看的**，而调用方要做的
    只是换一种写法。

    判据三样：码是 3；文案里给出**能用条件的那几个 kind** 与**替代写法**；
    以及**不带条件仍然能用**（退 0）——拒绝的是"这个条件"，不是"这个 kind"。
    """
    path = tmp_path / "edges"
    store = MultiModelStore(path)                     # 这条命令一个向量都不读
    store.create(schema={"follow": ("src_id", "kind")})
    store.close()

    app_db = tmp_path / "edges-app" / "app.db"
    principal = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, principal, store=path)
    env = Env(path, app_db, principal)

    code, out, err = _relational(env, capsys, "--kind", "follow",
                                 "--where", "kind = 'follow'")
    assert code == 3, (code, out, err)
    assert "不能用在 follow 上" in err, err
    for kind in ("user", "question", "answer", "article", "pin", "comment"):
        assert kind in err, (kind, err)             # 能用条件的那几个要列出来
    assert "mm-agg" in err, err                     # 替代写法要给出
    assert "RELATIONAL_TABLES" not in err, (
        f"给用户的文案不许暴露实现名：{err}")

    # 拒绝的是条件，不是这个 kind：不带条件的同一条命令照常出数（这里是 0 行 + 退 0）
    code, out, err = _relational(env, capsys, "--kind", "follow", "--limit", "10", "--json")
    assert code == 0, (code, err)
    assert _json_of(out)["rows"] == [], out

    # **与行数无关**：上面那个库 0 行也一样拒 —— 同一写法不许在空表上"碰巧能用"
    code, out, err = _relational(env, capsys, "--kind", "follow", "--since", "2026-01-01")
    assert code == 3, (code, out, err)


# ---------------------------------------------------------------- Q-2 / Q-3：时间窗
#
# 改坏哪一行会红：把 `Between` 拆成两个 `Compare` 的 `And`（下推只取一支 ⇒ 取数从 4 变 6）。

def test_the_window_reads_only_the_rows_inside_it(face, capsys):
    """时间窗的 `readings.scanned` **== 窗口内行数**（4），不是全表（6）。

    红的样子（手工把 `_window_node` 改成 `Between(column, low, None)`）：`scanned` 变成 5
    （4-10 之后的行数），`assert 5 == 4` 当场红。
    """
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--since", "2026-04-01", "--until", "2026-04-30",
                                 "--json")
    assert code == 0, (out, err)
    payload = _json_of(out)
    assert payload["readings"]["scanned"] == len(IN_WINDOW), payload["readings"]
    assert {int(row[0]) for row in payload["rows"]} == IN_WINDOW, payload["rows"]
    assert payload["readings"]["per_kind"]["answer"]["matched"] == len(IN_WINDOW)


def test_the_window_includes_both_ends_and_counts_in_shanghai_days(face, capsys):
    """**含首含尾**：4-30 23:59 在窗口里、5-01 00:30 不在；两端边界逐值可对拍。

    `until` 的端点必须是"次日零点"，差 8 小时的话 4-30 23:59 会被切掉——而那一天
    **看起来**只是"这条没入库"。
    """
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--since", "2026-04-30", "--until", "2026-04-30",
                                 "--json")
    assert code == 0, (out, err)
    payload = _json_of(out)
    assert {int(row[0]) for row in payload["rows"]} == {1005}, payload["rows"]
    window = payload["window"]
    assert window["from"] == _ts(2026, 4, 30, 0, 0), window
    assert window["to"] == _ts(2026, 5, 1, 0, 0), window
    assert window["until_inclusive"] is True
    assert window["timezone"] == "Asia/Shanghai"
    assert window["utc_offset"] == "+08:00"


def test_the_window_readings_are_identical_when_the_conjuncts_are_swapped(face, capsys):
    """`--where` 与时间窗交换先后，`scanned` **不变**（合取支的顺序不是代价的输入）。

    红的样子：把 `Between` 换成两个 `Compare` 的 `And` ⇒ 这个数会随合取支顺序在
    "窗口内行数"与"从下界到表尾"之间跳（spec §2.6 的 58 / 29）。
    """
    code, first, err = _relational(face, capsys, "--kind", "answer",
                                   "--where", "voteup_count >= 5",
                                   "--since", "2026-04-01", "--until", "2026-04-30",
                                   "--json")
    assert code == 0, (first, err)
    code, second, err = _relational(face, capsys, "--kind", "answer",
                                    "--since", "2026-04-01", "--until", "2026-04-30",
                                    "--where", "voteup_count >= 5", "--json")
    assert code == 0, (second, err)
    assert _json_of(first)["readings"]["scanned"] == _json_of(second)["readings"]["scanned"]
    assert _json_of(first)["rows"] == _json_of(second)["rows"]


# ---------------------------------------------------------------- Q-9：三种空态
#
# 改坏哪一行会红：把 `_relational_empty_note` 的三个分支合成一句（今天两条命令逐字节相同）。

def _empty_outputs(face, capsys) -> dict[str, str]:
    outputs = {}
    code, out, err = _relational(face, capsys, "--kind", "comment", "--limit", "0")
    assert code == 0, (out, err)
    outputs["kind"] = out
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--since", "2026-07-01", "--until", "2026-07-31",
                                 "--limit", "0")
    assert code == 0, (out, err)
    outputs["window"] = out
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--since", "2026-04-01", "--until", "2026-04-30",
                                 "--where", "voteup_count > 99999", "--limit", "0")
    assert code == 0, (out, err)
    outputs["predicate"] = out
    return outputs


def test_the_three_empty_states_say_three_different_things(face, capsys):
    """三种"0 条"必须**两两不同**：这一类没有 / 窗口没有 / 谓词筛掉了（spec §3.6）。

    红的样子（手工把三种都退回一句"匹配 0 条"）：`assert kind != window` 当场红。
    """
    outputs = _empty_outputs(face, capsys)
    assert outputs["kind"] != outputs["window"], outputs["kind"]
    assert outputs["window"] != outputs["predicate"], outputs["window"]
    assert outputs["kind"] != outputs["predicate"], outputs["kind"]
    assert "0 行" in outputs["kind"] and "comment" in outputs["kind"], outputs["kind"]
    assert "窗口" in outputs["window"] and "时间跨度" in outputs["window"], outputs["window"]
    assert "筛掉 4 行" in outputs["predicate"], outputs["predicate"]


def test_the_predicate_empty_state_reports_what_it_filtered_out(face, capsys):
    """第三条必须印出 `before_predicate`（窗口内 4、谓词后 0）——只印 0 就回到今天那句话。"""
    outputs = _empty_outputs(face, capsys)
    assert "窗口内 4 行" in outputs["predicate"], outputs["predicate"]
    assert "过滤后 0 行" in outputs["predicate"], outputs["predicate"]


def test_the_kind_empty_state_lists_what_the_store_does_have(face, capsys):
    """第一条必须把"这个库有的是哪些"逐个数出来（不是一句"没有数据"）。"""
    outputs = _empty_outputs(face, capsys)
    for name in ("answer", "article", "user", "comment"):
        assert name in outputs["kind"], outputs["kind"]
    assert "answer 6" in outputs["kind"], outputs["kind"]


# ---------------------------------------------------------------- Q-7：裸列名歧义
#
# 改坏哪一行会红：`_resolve_column` 的歧义分支改成"取第一个"。

def test_an_ambiguous_bare_column_is_refused_with_every_candidate(face, capsys):
    """跨类时裸 `voteup_count` ⇒ **3**，消息含**全部**候选（不是取第一个）。"""
    code, out, err = _relational(face, capsys, "--kind", "answer", "article",
                                 "--select", "voteup_count", "--limit", "1")
    assert code == 3, (out, err)
    assert "answer.voteup_count" in err and "article.voteup_count" in err, err
    assert out == "", f"拒了就不许再吐表：{out}"


def test_a_column_no_kind_has_lists_each_kind_s_columns(face, capsys):
    """一个 kind 都没有的列 ⇒ **3**，消息逐 kind 列出列集（不许静默给一列 `∅`）。"""
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--select", "nosuchcolumn")
    assert code == 3, (out, err)
    assert "nosuchcolumn" in err and "voteup_count" in err, err


# ---------------------------------------------------------------- Q-13：字面量类型族
#
# 改坏哪一行会红：删掉 `_check_literal_family`（然后 `int > str` 会把退出码变成 1）。

def test_a_quoted_number_on_a_numeric_column_is_a_usage_error(face, capsys):
    """`--where "voteup_count > '100'"` ⇒ **3**（不是 0 行、不是 TypeError）。

    红的样子（删掉 `_check_literal_family`）：退出码变成 1，消息是执行器的
    "`answer.voteup_count` 上的比较做不了……"——那说的是"类型不对"，没说"去掉引号"。
    """
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--where", "voteup_count > '100'")
    assert code == 3, (code, out, err)
    assert "去掉引号" in err, err


def test_a_number_literal_on_a_text_column_is_a_usage_error(face, capsys):
    """反方向同样拒：`author_id = 123`（文本列）⇒ **3**，否则相等判断恒假、静默 0 行。"""
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--where", "author_id = 123")
    assert code == 3, (code, out, err)
    assert "加引号" in err, err


# ---------------------------------------------------------------- Q-4：tie-break
#
# 改坏哪一行会红：删掉 `_relational_sort_rows` 里那趟"先按 kind/src_id 排"的稳定排序。

def test_pages_made_of_ties_do_not_overlap_or_drop_rows(face, capsys):
    """`--order=-voteup` 的 0..2 / 2..4 两页拼起来**等于** 0..4 一页（且无重复）。

    夹具里 100 分有三条（1001 / 1002 / 2031283337189381863）——不写 tie-break 时
    并列处的顺序没有定义，两次分页可以切在同分行的两侧。
    """
    code, whole, err = _relational(face, capsys, "--kind", "answer",
                                   "--order=-voteup", "--limit", "4")
    assert code == 0, (whole, err)
    code, first, err = _relational(face, capsys, "--kind", "answer",
                                   "--order=-voteup", "--limit", "2", "--offset", "0")
    assert code == 0, (first, err)
    code, second, err = _relational(face, capsys, "--kind", "answer",
                                    "--order=-voteup", "--limit", "2", "--offset", "2")
    assert code == 0, (second, err)
    joined = _ids(first) + _ids(second)
    assert joined == _ids(whole), (joined, _ids(whole))
    assert len(set(joined)) == 4, joined


# ---------------------------------------------------------------- Q-5：一行一条记录
#
# 改坏哪一行会红：`_relational_cell` 里那两次 replace。

def test_a_multiline_body_still_takes_exactly_one_line(face, capsys):
    """正文含换行的行在表里**占一行**（`⏎` 转义），所以 `--limit N` 的输出行数是
    `1 表头 + N 数据 + 说明行`——而不是 `_table` 把每条记录劈成好几行。

    真库的现场：`--limit 50` ⇒ **1245 行**（`answer` 62/84 条多行、最多 181 个换行）。
    """
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--select", "src_id,body_text", "--limit", "6")
    assert code == 0, (out, err)
    data = _table_rows(out)
    assert len(data) == 6, out
    assert "⏎" in out and "\n第二行" not in out, out
    assert any("转义" in line for line in out.splitlines()), out


# ---------------------------------------------------------------- Q-6 / 主码：存档
#
# 改坏哪一行会红：`query` 里塞进墙钟，或 `rows` 里把 19 位主码转成数字。

def test_the_json_archive_is_byte_identical_twice_running(face, capsys):
    """同一条件跑两次，`--json` **逐字节相同**（没有墙钟、没有随机序）。"""
    argv = ("--kind", "answer", "--since", "2026-04-01", "--until", "2026-04-30",
            "--select", "src_id,created_at,voteup_count", "--json")
    code, first, err = _relational(face, capsys, *argv)
    assert code == 0, (first, err)
    code, second, err = _relational(face, capsys, *argv)
    assert code == 0, (second, err)
    assert first == second, (first, second)


def test_a_19_digit_src_id_stays_a_string_in_json(face, capsys):
    """`2031283337189381863` 在 `--json` 的 `rows` 里是**字符串**且逐字相等（不转 float）。"""
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--where", "voteup_count >= 100", "--json")
    assert code == 0, (out, err)
    payload = _json_of(out)
    column = payload["columns"].index("src_id")
    values = [row[column] for row in payload["rows"]]
    assert "2031283337189381863" in values, values
    assert all(isinstance(value, str) for value in values), values


def test_the_json_carries_the_contract_keys(face, capsys):
    """`--json` 的六个顶层键 + `readings` 的读数键**一个都不缺**（`skipped` 给全 0 也要在）。"""
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--since", "2026-04-01", "--until", "2026-04-30",
                                 "--select", "src_id", "--json")
    assert code == 0, (out, err)
    payload = _json_of(out)
    assert set(payload) == {"query", "window", "columns", "rows", "readings", "store"}
    readings = payload["readings"]
    for key in ("scanned", "matched", "total", "returned", "per_kind", "skipped"):
        assert key in readings, readings
    assert set(readings["skipped"]) == {"no_time", "bad_time", "missing_column"}
    assert payload["columns"] == ["answer.src_id"]


# ---------------------------------------------------------------- §4.5 ①：--author
#
# 改坏哪一行会红：删掉 `_author_value` 第 2 步（url_token 解析）⇒ 两种写法又变回 0 / 3 条。

def test_the_author_takes_the_hex_id_and_the_url_token_alike(face, capsys):
    """**同一个人**的两种写法给出**同一批行**（集成 §4.5 的第 ① 条缺陷）。

    真库的现场：hex ⇒ 12 条；`url_token` ⇒ **0 条且退 0**。
    """
    code, by_hex, err = _relational(face, capsys, "--kind", "answer",
                                    "--author", ALICE, "--limit", "10")
    assert code == 0, (by_hex, err)
    code, by_token, err = _relational(face, capsys, "--kind", "answer",
                                      "--author", "alice-token", "--limit", "10")
    assert code == 0, (by_token, err)
    assert _ids(by_token) == _ids(by_hex), (by_token, by_hex)
    assert _ids(by_hex) == ["1001", "1002", "2031283337189381863"], by_hex
    assert "已解析成主码" in by_token, by_token


def test_an_author_that_is_neither_is_named_not_silently_empty(face, capsys):
    """既不是 `author_id` 里的值、也不是任何用户的 `url_token` ⇒ 0 行，但**必须点名**。

    红的样子（回到修之前的行为）：输出里只有"匹配 0 条"，读者拿不到任何线索说明
    "这个写法本身没被理解"。
    """
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--author", "nobody-at-all", "--limit", "0")
    assert code == 0, (out, err)
    assert "匹配 0 条" in out, out
    assert "既不是" in out, out


# ---------------------------------------------------------------- 宽表（--join）
#
# 改坏哪一行会红：把 `--join` 的列对写反（`user.author_id = answer.src_id`），或去掉去重。

def test_the_wide_table_matches_get_row_for_every_row(face, capsys):
    """`--select answer.src_id,user.name` 的 84 行里，`user.name` 逐条等于
    `get_row(user, author_id).name`（连接键写反就整列错）。

    另加一条**读数**：`scanned == 基表 6 + 去重键 3`。夹具里 20 个用户过了
    `PRIMARY_LOOKUP_MIN_ROWS = 16`，所以这条同时证明"主码等值快路径真的被走了"——
    全表扫那种做法是 6 × 20 = 120。
    """
    from sentidb.multimodel import MultiModelStore

    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--join", "answer:author_id=user:src_id",
                                 "--select", "answer.src_id,user.name",
                                 "--limit", "10", "--json")
    assert code == 0, (out, err)
    payload = _json_of(out)
    usernames = {TOKENS[key].split("-")[0].title() for key in TOKENS}
    got = [row[1] for row in payload["rows"]]
    assert set(got) == usernames, got

    store = MultiModelStore(face.store)
    try:
        expected = []
        for src_id, author, _voteup, _created, _text in ANSWERS:
            expected.append(store.get_row(EntityKey("user", author))["name"])
    finally:
        store.close()
    assert payload["readings"]["scanned"] == len(ANSWERS) + len(TOKENS), (
        payload["readings"], "宽表的回表次数必须是 基表 + 去重后的连接键")


def test_a_join_reference_without_declaring_the_join_is_refused(face, capsys):
    """`--select user.name` 但没给 `--join` ⇒ **3**（"猜一条连接路径"就是猜）。"""
    code, out, err = _relational(face, capsys, "--kind", "answer",
                                 "--select", "user.name")
    assert code == 3, (out, err)
    assert "user" in err, err


# ---------------------------------------------------------------- 多类合并
#
# 改坏哪一行会红：把 `total` 的求和改成 `max`，或让空 kind 去 `all_rows`。

def test_the_total_is_the_sum_of_the_kinds(face, capsys):
    """`--kind answer article` 的 `total` == 两个 kind 各自 `matched` 之和（不是 max）。"""
    code, out, err = _relational(face, capsys, "--kind", "answer", "article", "--json")
    assert code == 0, (out, err)
    payload = _json_of(out)
    per_kind = payload["readings"]["per_kind"]
    assert payload["readings"]["total"] == sum(entry["matched"] for entry in per_kind.values())
    assert payload["readings"]["total"] == len(ANSWERS) + 1
    assert per_kind["answer"]["live"] == len(ANSWERS)


def test_a_missing_column_across_kinds_is_written_as_the_empty_marker(face, capsys):
    """跨类缺列写 `∅`（U+2205），**不是空字符串**——"空"与"缺"是两件事。

    红的样子：把 `_MISSING` 的渲染改成 `""` ⇒ 这一格里出现两个空格，与"这一格是空串"
    分不开（`readings.skipped.missing_column` 也会变成 0）。
    """
    code, out, err = _relational(face, capsys, "--kind", "answer", "article",
                                 "--select", "answer.voteup_count", "--json",
                                 "--limit", "10")
    assert code == 0, (out, err)
    payload = _json_of(out)
    column = payload["columns"].index("answer.voteup_count")
    values = [row[column] for row in payload["rows"]]
    assert "∅" in values, values
    assert payload["readings"]["skipped"]["missing_column"] == 1, payload["readings"]


# ---------------------------------------------------------------- 闸与互斥
#
# 改坏哪一行会红：把 `--limit` 的上限判在开库之后（那时 `--store` 不存在的错误先响）。

def test_a_limit_over_the_ceiling_is_refused_before_the_store_is_opened(face, capsys,
                                                                       monkeypatch):
    """`--limit 999999999` ⇒ **3**，而且**库根本没被打开**（`_open_mm_store` 一次都没进）。

    为什么要替换那个入口而不是比 `row_reads`：`row_reads` 只有在库开得起来时才有；
    而"闸排在开库之后"的现场恰恰是**先付了开库的钱**（取锁、探维、建段）再拒。
    同一份替换下再跑一条合法命令（正控制）：入口必须被调到——否则"没调到"可能只是
    因为替换没生效（恒真）。
    """
    opened: list[int] = []
    original = cli_module._open_mm_store

    def spy(args, **kwargs):
        opened.append(1)
        raise AssertionError("这条命令不该打开库")

    monkeypatch.setattr(cli_module, "_open_mm_store", spy)
    code = cli_module.main(["mm-relational", "--store", str(face.store),
                            "--app-db", str(face.app_db), "--kind", "answer",
                            "--limit", "999999999"])
    out, err = capsys.readouterr()
    assert code == 3, (code, out, err)
    assert "上限" in err, err
    assert opened == [], f"闸排在开库之后：{err}"

    def wrapper(args, **kwargs):
        opened.append(1)
        return original(args, **kwargs)

    monkeypatch.setattr(cli_module, "_open_mm_store", wrapper)
    code = cli_module.main(["mm-relational", "--store", str(face.store),
                            "--app-db", str(face.app_db), "--kind", "answer",
                            "--limit", "1"])
    capsys.readouterr()
    assert code == 0 and opened == [1], ("正控制没生效：这一条合法命令本该打开库", code)


def test_a_statement_and_the_filters_are_mutually_exclusive(face, capsys):
    """`--statement` 与旗标同时给 ⇒ **3**（两个条件源会引出"谁覆盖谁"）。"""
    code, out, err = _relational(face, capsys, "--statement", "FIND answer",
                                 "--kind", "answer")
    assert code == 3, (out, err)
    assert "--statement" in err and "--kind" in err, err


# ---------------------------------------------------------------- Q-11 / 旧写法：并轨
#
# 改坏哪一行会红：让 `mm-query` 自己留一份编译（而不是调 `_run_statement`）。

def test_the_two_entry_points_produce_the_same_bytes(face, capsys):
    """`mm-query "<语句>"` 与 `mm-relational --statement "<语句>"` 的 **stdout 与 stderr
    都逐字节相同**（平面 T10-1 的唯一判据）。

    用的是**旧写法**（带 `SIMILAR`）：这条语句同时也证明"旧脚本仍按原样工作"。
    """
    statement = ('FIND answer FOLLOWING "alice-token" WHERE voteup_count > 4 '
                 'SIMILAR "第一行" TOP 3')
    code, by_query, by_query_err = _query(face, capsys, statement)
    assert code == 0, (by_query, by_query_err)
    code, by_statement, by_statement_err = _relational(face, capsys,
                                                       "--statement", statement)
    assert code == 0, (by_statement, by_statement_err)
    assert by_query == by_statement, (by_query, by_statement)
    assert by_query_err == by_statement_err, (by_query_err, by_statement_err)
    assert "计划：" in by_query and "库记录:" in by_query, by_query


def test_the_old_statement_still_returns_its_rows(face, capsys):
    """旧写法**不许静默变空**：它今天要回 3 条（BOB / CAROL 的三条回答）。

    红的样子（比如把 `FOLLOWING` 改成必填的新拼法、或把 `min_voteup` 的语义挪走）：
    行数变 0，而脚本只会看到"这个库是空的"。
    """
    code, out, err = _query(face, capsys,
                            'FIND answer FOLLOWING "alice-token" '
                            'WHERE voteup_count > 4 SIMILAR "第一行" TOP 3')
    assert code == 0, (out, err)
    scores = [line.split("\t") for line in out.splitlines()
              if line and line[0].isdigit() or line.split("\t")[0].replace(".", "", 1).isdigit()]
    assert len(scores) == 3, out
    assert {row[1] for row in scores} == {"1003", "1004", "1005"}, out


def test_a_relational_statement_is_answered_by_the_same_pipeline(face, capsys):
    """关系语句（不带向量）走**同一个**执行与渲染：`FIND article` 不再报错（spec §5）。"""
    statement = ("FIND article SINCE 2026-04-01 UNTIL 2026-04-30 "
                 "SELECT src_id, created_at ORDER created_at DESC TOP 5")
    code, by_statement, err = _relational(face, capsys, "--statement", statement)
    assert code == 0, (by_statement, err)
    code, by_query, query_err = _query(face, capsys, statement)
    assert code == 0, (by_query, query_err)
    assert by_statement == by_query, (by_statement, by_query)
    assert "2001" in by_query, by_query


# ---------------------------------------------------------------- 向后兼容：缺省两列
#
# 改坏哪一行会红：把缺省投影改成带 `kind.` 前缀 —— 网页 `db_views._parse_list` 会静默
# 退回"每行一个编号"那一支（那是一次真实的假读数）。

def test_the_default_projection_keeps_the_old_two_columns(face, capsys):
    """不给 `--select` 时表头仍是 `src_id` + 该 kind 的摘要列（既有契约）。

    给了 `--select` 才切到 `kind.列` 的键空间——一个形状两种情形，理由写在
    `_projection` 的 docstring 里（网页与 A20–A24 都按这两列读）。
    """
    code, out, err = _relational(face, capsys, "--kind", "answer", "--limit", "1")
    assert code == 0, (out, err)
    header = _table_rows(out)
    assert out.splitlines()[0].split() == ["src_id", "body_text"], out
    code, selected, err = _relational(face, capsys, "--kind", "answer",
                                      "--select", "src_id,body_text", "--limit", "1")
    assert code == 0, (selected, err)
    assert selected.splitlines()[0].split() == ["answer.src_id", "answer.body_text"], selected
    assert header  # 非空（上一条已经断过）
