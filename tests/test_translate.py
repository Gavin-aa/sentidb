"""谓词 AST → 参数化 SQL。

**必须是参数化的**：`--where "name = 'a' OR 1=1 --"` 这种输入要是被拼进 SQL，
就是教科书级的注入。所以 `to_sql` 返回的 SQL 文本里**不许出现字面量**，值一律走参数
（`test_literals_never_appear_in_the_sql_text` 拿一条真的注入串撞它）。

**字段必须写成 `表.列`**：单表时代 `voteup_count` 归谁是显然的；进了多表就不是了。
猜一张表等于把"这条查询查的是谁"变成隐式的。所以裸列名在**两处**都被拒：
解析期的"未知字段"当场把 `表.列` 这个写法教给用户，翻译期的 `_split` 自己再拒一次
（`to_sql` 是公开面，Task 6/8 会直接喂它手搭的节点）。

三层，缺一层就漏一类错：

1. **合成夹具**：占位符、别名、括号嵌套、`IN` / `NOT IN`、六个运算符的映射。
2. **两条后端的边界**：多表字段在 `evaluate` 上必须报一句中文（不是 `KeyError`）；
   `register_fields` 不许覆盖内置四项；放开带点标识符之后 `1.2.3` 那句报错仍在。
3. **真实数据**（`data/relational.db`，不在仓库里 ⇒ 没有就 skip）：同一个谓词分别走
   SQL 与内存求值，**行集与列值逐条相同**——两条独立实现互相印证，
   这是本项目"不靠信一条路"的替代品。
"""
from __future__ import annotations

from pathlib import Path

import pytest

import sentidb.predicate as predicate
from sentidb.predicate import parse
from sentidb.relational.translate import to_sql

DB = Path(__file__).resolve().parents[1] / "data" / "relational.db"

needs_db = pytest.mark.skipif(
    not DB.is_file(),
    reason=f"真实关系库不在本机（{DB}）；data/ 不入库，所以只在有数据的机器上跑")


@pytest.fixture
def fresh_extra_fields(monkeypatch):
    """把注册表换成一张空的（用例结束自动还原）。

    `_EXTRA_FIELDS` 是模块级可变状态：一条用例注册了 `answers.voteup_count` 之后，
    "多表字段在内存里必须报中文"那条就会因为**字段已经被注册**而换个结果——
    用例之间靠执行顺序互相影响。夹具把这件事隔离掉，顺带证明注册表真的是它。
    """
    monkeypatch.setattr(predicate, "_EXTRA_FIELDS", {})
    return predicate._EXTRA_FIELDS


# ---------------------------------------------------------------- 合成夹具

def test_a_simple_comparison_becomes_a_placeholder():
    sql, params = to_sql(parse("answers.voteup_count > 100"), {"answers": "a"})
    assert sql == "a.voteup_count > ?"
    assert params == [100]


def test_literals_never_appear_in_the_sql_text():
    """注入串里的引号与 `OR 1=1 --` 一个都不许进 SQL 文本。

    计划原文写的是 `parse("users.name = 'x'' OR 1=1 --'")`——SQL 的 `''` 转义写法，
    而谓词语言的字符串**读到配对的引号就结束**、没有 `''` 转义：那样写拿到的是一个
    语法错误，不是一条 `Compare`（G8 有实测输出）。同一个注入串改用双引号包起来，
    断言的**一个字符都没改**，而且证据更硬：这个字面量里真的带一个单引号。
    """
    sql, params = to_sql(parse('users.name = "x\' OR 1=1 --"'), {"users": "u"})
    assert sql == "u.name = ?"
    assert "1=1" not in sql and "OR" not in sql
    assert params == ["x' OR 1=1 --"]


def test_in_list_becomes_one_placeholder_per_value():
    sql, params = to_sql(parse("answers.voteup_count in [1, 2, 3]"), {"answers": "a"})
    assert sql == "a.voteup_count IN (?, ?, ?)"
    assert params == [1, 2, 3]


def test_not_in_keeps_the_negation():
    """少渲染一个 NOT 就查到**补集**（数量差一个量级），而计划原文那五条用例
    一条都没碰过 `negated`——变异体 M3 就是冲这里来的。"""
    sql, params = to_sql(parse("answers.voteup_count not in [1, 2]"), {"answers": "a"})
    assert sql == "a.voteup_count NOT IN (?, ?)"
    assert params == [1, 2]


@pytest.mark.parametrize("text, expected", [
    ("answers.voteup_count = 1", "a.voteup_count = ?"),
    ("answers.voteup_count == 1", "a.voteup_count = ?"),
    ("answers.voteup_count != 1", "a.voteup_count <> ?"),
    ("answers.voteup_count <> 1", "a.voteup_count <> ?"),
    ("answers.voteup_count < 1", "a.voteup_count < ?"),
    ("answers.voteup_count <= 1", "a.voteup_count <= ?"),
    ("answers.voteup_count >= 1", "a.voteup_count >= ?"),
])
def test_every_comparison_operator_maps_to_sql(text, expected):
    """七个写法 → 六个 SQL 运算符。`!=` 与 `<>` 都映到 `<>`（SQLite 也认 `!=`，
    但只写一种出来的话，"同一个谓词两种写法在 SQL 文本上不同"会让 Task 6 的
    SQL 文本缓存凭空多一倍命中不了）。"""
    assert to_sql(parse(text), {"answers": "a"}) == (expected, [1])


def test_and_or_not_nest_with_parentheses():
    """括号不是装饰：少一层括号就换个意思，而"结果条数差不多"看不出来。

    计划原文这里是 `users.is_org = true` 与 `not users.is_vip`（裸布尔字段）——
    谓词语言两者都不支持（G8 有实测输出：`true` 是个 ident、`not 字段` 后面缺比较运算符）。
    同一个结构改用 `= 1` 表达：**SQL 一字不差**，参数从 `True` 变成 `1`
    （Python 里 `1 == True`，所以这不是语义松动）。
    """
    sql, params = to_sql(
        parse("answers.voteup_count > 10 or (users.is_org = 1 and not users.is_vip = 1)"),
        {"answers": "a", "users": "u"})
    assert sql == "(a.voteup_count > ?) OR ((u.is_org = ?) AND (NOT (u.is_vip = ?)))"
    assert params == [10, 1, 1]


def test_an_unaliased_table_falls_back_to_its_own_name():
    sql, params = to_sql(parse("answers.voteup_count > 1"), {})
    assert sql == "answers.voteup_count > ?"
    assert params == [1]


# ---------------------------------------------------------------- 裸列名：两处都要拒

def test_a_bare_column_is_rejected_because_multi_table_queries_need_qualification():
    """多表里 `voteup_count` 归谁是不确定的——**必须写 `表.列`**，猜测就是埋雷。

    计划原文把 `parse` 与 `to_sql` 一起包在 `pytest.raises` 里：裸列名在**解析期**
    就被拒（它不是内置四项，也没有点），报的正是"未知字段 … 多表字段要写 表.列"。
    这条用例钉住那句提示；翻译期自己那一处由下一条手搭节点的用例钉（G11：
    `_split` 的裸列名分支从 `parse` 的输出**永远走不到**，只有手搭节点才碰得到）。
    """
    with pytest.raises(ValueError, match="要写 表.列"):
        to_sql(parse("voteup_count > 1"), {"answers": "a"})


def test_the_translator_itself_rejects_a_bare_column():
    """手搭的节点绕开了解析器，所以 `_split` 必须自己拒一次。

    `Compare("voteup_count", ">", 1)` 是调用方合法构造出来的对象；渲染成
    `voteup_count > ?` 的话，SQLite 会因为"七张表里都没有这一列"在执行期报一句英文。
    """
    with pytest.raises(ValueError, match="要写 表.列"):
        to_sql(predicate.Compare("voteup_count", ">", 1), {"answers": "a"})


@pytest.mark.parametrize("text, match", [
    ("answers.nosuchcol > 1", "没有这一列"),
    ("nosuchtable.col > 1", "没有这张表"),
])
def test_a_field_is_checked_against_the_schema_at_translate_time(text, match):
    """`表.列` 的合法性当场判（`schema.column_type`），不拖到执行期：
    拖过去的表现是 SQLite 的英文 `no such column`，而那时查询已经跑起来了。"""
    with pytest.raises(ValueError, match=match):
        to_sql(parse(text), {})


def test_the_built_in_document_fields_have_no_relational_column():
    """`doc_id` / `source` / `timestamp` 是**文档**字段（线 1 的路径），
    七张表里没有这几列。

    Step 3b 的表把 `to_sql` 的支持面写成"内置四项 + 多表字段"，但那是做不到的（G9）：
    关系库里没有一个叫 `doc_id` 的关系列。实际行为是那句"要写 表.列"——它把用户
    从"文档谓词"引到"关系谓词"上，而不是渲染一条到执行期才炸的 SQL。
    """
    with pytest.raises(ValueError, match="要写 表.列"):
        to_sql(parse("source = 'weibo'"), {"users": "u"})


def test_an_unknown_node_type_is_rejected_in_chinese():
    """没被调用的分支要有直接用例（G3 的裁定）：翻译器只认五个节点类型，
    别的（比如以后新加的谓词节点）必须是一句中文，而不是 `AttributeError`
    ——`AttributeError` 是 traceback，而 CLI/Web 的契约是"一句中文"。"""
    class _Mystery(predicate._Base):
        pass

    with pytest.raises(ValueError, match="翻译不了"):
        to_sql(_Mystery(), {})


# ---------------------------------------------------------------- 两条后端的边界

def test_a_multi_table_field_cannot_be_evaluated_in_memory_and_says_so_in_chinese(
        fresh_extra_fields):
    """Step 3b：多表字段在 `evaluate` 上**必然**失败（它没有"另一个表"可读）。

    这**不是缺陷、是设计**，但必须是一句能看懂的话，而不是 `KeyError`：
    "错误一律一句中文、绝不吐 traceback"这条契约在多表场景下的延续。

    类型显式钉成 `ValueError`：`KeyError` 不是 `ValueError` 的子类，所以
    `pytest.raises(ValueError)` 本来就抓不到裸 `KeyError`——但那句话得有一个
    可执行的判据，而不是靠"我记得 `KeyError` 不继承 `ValueError`"。
    """
    node = parse("answers.voteup_count > 1")
    with pytest.raises(ValueError, match="只能在 SQL 路径上求值") as caught:
        node.evaluate({}, None)
    assert type(caught.value) is ValueError
    assert "answers.voteup_count" in str(caught.value)      # 报错要说清是哪个字段


def test_register_fields_plugs_a_field_into_the_memory_path(fresh_extra_fields):
    """`register_fields` 的用途：把"对一行取值"的求值器接进来，好让**同一条**谓词
    在内存里也能逐行判断——真实数据那条对拍用例就是这么把两条路摆到一起的。

    注册进来的字段与 `表.列` 走同一套字面量类型检查（`_coerce_literal` 查的是同一张表）。
    """
    predicate.register_fields({"demo.score": (lambda row: int(row["score"]), "number")})
    assert parse("demo.score > 3").evaluate({"score": 5}, None) is True
    assert parse("demo.score > 3").evaluate({"score": 1}, None) is False
    with pytest.raises(ValueError, match="需要数字"):
        parse("demo.score = 'x'")


def test_register_fields_refuses_to_overwrite_a_built_in(fresh_extra_fields):
    """内置四项是线 1 的契约（`tests/test_predicate.py` 33 条用例钉着）。

    被关系层悄悄改掉的话，那些用例会以一种很难懂的方式红掉（错误信息与字段类型对不上），
    所以覆盖必须当场炸。断言按**行为**钉：字段表原地不动 + 内置那一项仍然能求值。
    """
    with pytest.raises(ValueError, match="内置字段"):
        predicate.register_fields({"doc_id": (lambda doc: 0, "number")})
    assert sorted(predicate._FIELDS) == ["doc_id", "source", "timestamp", "ts"]
    assert not predicate._EXTRA_FIELDS
    assert parse("doc_id = 7").evaluate({"doc_id": 7}, None) is True


def test_a_dotted_ident_does_not_swallow_a_malformed_number():
    """放开标识符里的 `.` 之后，`doc_id = 1.2.3` **必须仍然**报"无法解析数字"。

    数字分支排在标识分支之前，理论上不受影响——但这条路径本轮已经被两个不同的缺陷
    碰过，所以用例钉住它。顺带钉住紧邻的两条：`1.` 与 `7.9`（整数不许被静默截断）。
    """
    with pytest.raises(ValueError, match="无法解析数字") as caught:
        parse("doc_id = 1.2.3")
    assert "小数点只能有一个" in str(caught.value)
    with pytest.raises(ValueError, match="无法解析数字"):
        parse("doc_id = 1.")
    with pytest.raises(ValueError, match="需要整数"):
        parse("doc_id = 7.9")
    # 正对照：带点的**字段**照常解析（放开 `.` 是为了它，别把它一起钉死）
    assert parse("answers.voteup_count = 1.5").to_text() == "answers.voteup_count = 1.5"


# ---------------------------------------------------------------- 真实数据：两条后端对拍

# 274 是**从库里数出来的**（`voteup_count not in (0,1,2)` 788 条、`comment_count >= 10`
# 277 条、两者相与再去掉 `is_collapsed = 1` 的 2 条 ⇒ 274）：三个条件**各自都在咬**，
# 少渲染任何一个（AND 拆掉、NOT IN 反了、NOT 丢掉）行集都会变。
# 这是刻意的：只挑"一个条件就够"的谓词，对拍用例会放过那三类变异体（G7 的教训）。
E2E_PREDICATE = ("answers.voteup_count not in [0, 1, 2] and answers.comment_count >= 10 "
                 "and not answers.is_collapsed = 1")
TOP_ANSWER_ID = 3136586869


@needs_db
def test_the_sql_path_and_the_in_memory_path_agree_on_the_real_database(
        monkeypatch):
    """同一个谓词：SQL 路径的 WHERE vs 内存里的逐行 `evaluate`，必须给出同一批行。

    两条路是**各自独立**的实现（一条把 AST 渲染成占位符交给 SQLite，一条在 Python 里
    逐行比较），所以它们一致才有意义——这正是"不靠信一条路"的做法。内存那一路靠
    `register_fields` 把多表字段接上（没有注册的话它按设计就要求走 SQL 路径）。

    钉的是**整行**：`answer_id → (voteup_count, comment_count, is_collapsed)` 逐条相等，
    不只比条数（G6：行数不是验收，列内容才是；只比条数的话"值张冠李戴"照样绿）。
    """
    from sentidb.relational.store import RelationalStore

    with RelationalStore(DB) as store:
        node = parse(E2E_PREDICATE)
        sql, params = to_sql(node, {"answers": "a"})
        assert sql == ("(a.voteup_count NOT IN (?, ?, ?)) AND (a.comment_count >= ?) "
                       "AND (NOT (a.is_collapsed = ?))")
        assert params == [0, 1, 2, 10, 1]
        by_sql = {row["answer_id"]: (row["voteup_count"], row["comment_count"],
                                     row["is_collapsed"])
                  for row in store.execute(f"SELECT * FROM answers a WHERE {sql}", params)}
        rows = [dict(row) for row in store.execute("SELECT * FROM answers")]

    with monkeypatch.context() as patch:
        patch.setattr(predicate, "_EXTRA_FIELDS", {})
        predicate.register_fields({
            "answers.voteup_count": (lambda row: int(row["voteup_count"]), "number"),
            "answers.comment_count": (lambda row: int(row["comment_count"]), "number"),
            "answers.is_collapsed": (lambda row: int(row["is_collapsed"]), "number"),
        })
        memory_node = parse(E2E_PREDICATE)
        by_memory = {row["answer_id"]: (row["voteup_count"], row["comment_count"],
                                        row["is_collapsed"])
                     for row in rows if memory_node.evaluate(row, None)}

    assert set(by_sql) == set(by_memory)        # 行集一致
    assert by_sql == by_memory                  # 连列值也一致
    # ⚠️ **2026-10-11 改**：原来这里是 `len(by_sql) == 790` ✗（写死的命中数 ✓）——
    # 它的**本意**就在注释里写着 ✓：「真值：不是"两边都空"式的恒真」✓
    # ⇒ 那要的就是**非空** + 一条下界 ✓，而不是一个会随数据长的等式 ✗
    #（实测：爬虫把 answers 从 3,604 扩到 8,410 ✓ ⇒ 命中数 790 → 3,042 ✓
    #  而**两条路依然逐行相同** ✓ ⇒ 红的不是 bug ✗，是那个写死的数 ✓）。
    assert rows and len(by_sql) >= 790          # 非恒真：至少这么多命中
    assert by_sql[TOP_ANSWER_ID][0] == 45037    # 钉一行一列：那一行的赞数（金值 ✓）
    # ⚠️ 这一条 2026-10-11 也改了 ✓：原来是 `max(...) == 45037` ✗ ——
    # 它断的是「45037 是**整个库**里最大的赞数」✓，而那是个**库级聚合** ✓：
    # 当天下午就被现实推翻了 ✓ —— P1 抓进来的父回答里有一条 **141,131 赞** ✓
    #（比 45,037 大 3 倍 ✓）⇒ 那句话从那天起**不再成立** ✓，而库**完全是对的** ✓。
    # ⇒ 改成**下界** ✓：「结果集里最大的一条，至少不比那个金值行小」✓ ——
    # 不随数据长 ✓，而且拦得住同一件事 ✓（金值行被改坏 ⇒ 下界立刻破 ✓）。
    assert max(row["voteup_count"] for row in rows) >= by_sql[TOP_ANSWER_ID][0]
