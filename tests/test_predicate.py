"""谓词语言：解析、求值、错误信息。"""

from __future__ import annotations

import sys

import pytest

from sentidb.predicate import parse_timestamp


def test_parse_timestamp_accepts_date_and_datetime():
    """只给日期表示"那一天零点"；带 Z/偏移的按 UTC 解释。"""
    assert parse_timestamp("2026-06-15") == parse_timestamp("2026-06-15T00:00:00Z")
    assert parse_timestamp("2026-06-15T08:00:00Z") - parse_timestamp("2026-06-15") == 8 * 3600


def test_parse_timestamp_treats_naive_as_utc():
    """不带时区的按 UTC 处理：静默按本地时区解释会让同一个脚本在两台机器上切出不同窗口。"""
    assert parse_timestamp("2026-06-15T00:00:00") == parse_timestamp("2026-06-15T00:00:00Z")


def test_parse_timestamp_rejects_garbage_with_actionable_message():
    with pytest.raises(ValueError, match="无法解析时间"):
        parse_timestamp("六月十五号")
    with pytest.raises(ValueError, match="不能为空"):
        parse_timestamp("   ")


# ---- 下面几条钉住"挪过来但没测过"的行为 ----
#
# 这个函数马上要被嵌进词法分析器（Task 2 的 `_coerce_literal`）并服务 CLI 与 Web。
# 逐条把不变量写下来，是因为这些子句看起来"多余、可以顺手删掉"，而删掉不会让
# 任何别的测试变红——只会让某些输入静默地换个时刻。


def test_lowercase_z_is_normalized_like_uppercase():
    """小写 `z` 必须和 `Z` 等价。

    `datetime.fromisoformat` 在本项目的解释器（3.11）**不接受** `z`，所以那行
    `text.endswith(("Z", "z"))` 是承重的、不是冗余。有人"清理"掉它就会让
    `2026-06-15T08:00:00z` 直接报错——而没有任何别的测试会因此变红。
    """
    assert parse_timestamp("2026-06-15T08:00:00z") == parse_timestamp("2026-06-15T08:00:00Z")


def test_explicit_offset_shifts_to_the_same_utc_instant():
    """显式偏移量是**按那个时区解释**，不是被忽略。

    文档里"带 Z/偏移量的按那个时区解释"这句如果被读成"忽略偏移量"，
    下面就会变成 +08:00 等于 08:00Z —— 差 8 小时，而两者都"看起来正常"。
    """
    assert parse_timestamp("2026-06-15T08:00:00+08:00") == \
           parse_timestamp("2026-06-15T00:00:00Z")


def test_surrounding_whitespace_is_stripped():
    assert parse_timestamp("  2026-06-15  ") == parse_timestamp("2026-06-15")


def test_fractional_seconds_are_preserved():
    """小数秒要保住：库里存的时间戳是浮点秒，严格相等比较依赖它。"""
    assert parse_timestamp("2026-06-15T08:00:00.500Z") == \
           parse_timestamp("2026-06-15T08:00:00Z") + 0.5


def test_pre_epoch_dates_work():
    """1970 之前也要能算。

    这条同时守住 `replace(tzinfo=utc)` 的位置：先在裸 datetime 上补时区再取
    `.timestamp()`，全程是纯算术；若改成依赖本地时区，Windows 上会走出
    OSError 那条路（本地时区信息不总是能回溯到 1900 年）。
    """
    assert parse_timestamp("1900-01-01") == -2208988800.0


def test_module_stays_self_contained():
    """`predicate.py` 不许 import 本包里的任何东西。

    这是模块 docstring 里那条约定的机器化版本：`query.py` 要反过来 import 本模块
    （Task 7 起），一旦这里也 import 回去就是循环依赖。16 个任务的计划里，
    "顺手 import 一下 QueryFilters" 是最容易发生的一次性破坏，而它只在运行时才炸。
    """
    import ast
    import pathlib

    import sentidb.predicate as module

    tree = ast.parse(pathlib.Path(module.__file__).read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            offenders += [a.name for a in node.names if a.name.split(".")[0] == "sentidb"]
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] == "sentidb":
                offenders.append(node.module)
    assert not offenders, f"predicate.py 必须自包含，但它 import 了：{offenders}"


from sentidb.predicate import parse

DOC = {"doc_id": 7, "text": "四川地震", "source": "weibo",
       "timestamp": 1700000000.0, "metadata": {}}


def test_parse_equality_on_source():
    pred = parse("source = 'weibo'")
    assert pred.evaluate(DOC, None) is True
    assert pred.evaluate(dict(DOC, source="zhihu"), None) is False


def test_parse_accepts_double_equal_and_double_quotes():
    assert parse('source == "weibo"').evaluate(DOC, None) is True


def test_parse_inequality_on_source():
    assert parse("source != 'zhihu'").evaluate(DOC, None) is True
    assert parse("source <> 'weibo'").evaluate(DOC, None) is False


def test_parse_numeric_comparisons_on_doc_id():
    assert parse("doc_id >= 7").evaluate(DOC, None) is True
    assert parse("doc_id > 7").evaluate(DOC, None) is False
    assert parse("doc_id <= 7").evaluate(DOC, None) is True
    assert parse("doc_id < 7").evaluate(DOC, None) is False


def test_parse_timestamp_accepts_iso_string_and_epoch_number():
    """时间字面量两种写法都收：ISO 字符串（人写的）与 epoch 秒（程序拼的）。"""
    iso = parse("timestamp >= '2023-11-14T22:13:20Z'")
    num = parse("timestamp >= 1700000000")
    assert iso.evaluate(DOC, None) is True
    assert num.evaluate(DOC, None) is True
    assert parse("timestamp > 1700000000").evaluate(DOC, None) is False


def test_ts_is_an_alias_of_timestamp():
    assert parse("ts >= 1700000000").evaluate(DOC, None) is True


def test_parse_in_and_not_in():
    pred = parse("source in ['weibo', 'zhihu']")
    assert pred.evaluate(DOC, None) is True
    assert pred.evaluate(dict(DOC, source="bilibili"), None) is False

    neg = parse("source not in ['weibo']")
    assert neg.evaluate(DOC, None) is False
    assert neg.evaluate(dict(DOC, source="zhihu"), None) is True


def test_in_accepts_numbers_for_doc_id():
    pred = parse("doc_id in [7, 8, 9]")
    assert pred.evaluate(DOC, None) is True
    assert parse("doc_id in [1, 2]").evaluate(DOC, None) is False


def test_in_with_empty_list_matches_nothing():
    """空列表是"谁也不匹配"，不是"不过滤"——与 QueryFilters 里空 sources 的语义一致。"""
    assert parse("doc_id in []").evaluate(DOC, None) is False


def test_in_requires_brackets_and_at_least_one_value():
    with pytest.raises(ValueError, match="\\["):
        parse("source in 'weibo'")


@pytest.mark.parametrize("text, match", [
    ("source =", "需要一个值"),
    ("source", "需要比较运算符"),
    ("= 'weibo'", "需要一个条件"),
    ("source = 123", "需要字符串"),
    ("doc_id = 'abc'", "需要数字"),
    ("nosuchfield = 1", "未知字段"),
    ("source = 'weibo' extra", "多了内容"),
    ("(source = 'weibo'", "缺少右括号"),
    ("source = 'weibo", "没有闭合的引号"),
    ("source ~ 'weibo'", "无法识别的字符"),
    ("source = 'a' and", "需要一个条件"),
])
def test_parse_errors_are_actionable(text, match):
    with pytest.raises(ValueError, match=match):
        parse(text)


def test_unknown_field_error_lists_available_fields():
    with pytest.raises(ValueError, match="doc_id"):
        parse("nosuchfield = 1")


def test_empty_predicate_is_rejected():
    """空表达式必须是明确的错误，而不是"不过滤"。

    一条空谓词会让 `--where ""` 静默匹配整个库——那正是最危险的默认值
    （用户以为筛了，实际全放行）。计划里 12 条参数化用例没有覆盖这一支，
    而它恰恰是唯一一条会把"写错"变成"全库操作"的分支。
    """
    with pytest.raises(ValueError, match="不能为空"):
        parse("")
    with pytest.raises(ValueError, match="不能为空"):
        parse("   ")


def test_deep_nesting_is_a_syntax_error_not_a_recursion_error():
    """极深嵌套必须报语法错误，不能把 `RecursionError` 漏给用户。

    解析器是递归下降的，约 200 层括号就能打爆 Python 的递归上限。漏出去的表现是
    CLI 吐一整页 traceback——而"错误一律一句中文、绝不吐 traceback"是这个项目
    对用户的核心契约（`cli.py` 的模块 docstring 里写着）。

    实现方式后来从"接住 `RecursionError`"换成了"显式数层数"（见下面那条 `not` 链的
    测试）：接住只保住 **parse 那一层栈深度**，保不住求值/打印那一层。
    """
    deep = "(" * 400 + "doc_id = 1" + ")" * 400
    with pytest.raises(ValueError, match="嵌套太深"):
        parse(deep)


def test_a_deep_not_chain_is_rejected_at_parse_time():
    """`not` 链必须在**解析时**就被拒，不能留到求值时才炸栈——评审复现的缺口。

    `not` 是唯一还会把节点树建成**线性深度**的运算符：`and`/`or` 拍平成 n 元节点、
    括号不产生节点，所以只有它会绕过"深度恒为 1"那条保证。于是
    `parse("not " * 991 + "doc_id = 0")` 曾经**成功**，而随后的
    `db.delete_where(node)` / `node.to_text()` 在**另一个**调用点的栈深度上抛
    `RecursionError`——用户看到的是 traceback，而 CLI/Web 的契约是"一句中文"。

    光靠 `except RecursionError` 兜不住：它只在 parse 自己那一层栈深度上生效，
    而"解析成功、求值溢出"的那段带宽里，节点已经离开 parse 了。所以解析器现在
    显式数 `not`/`!`/`(` 的层数，超限当场报带列号的语法错误——**树根本造不出来**，
    也就不存在"在别处炸栈"这回事。
    """
    with pytest.raises(ValueError, match="嵌套太深"):
        parse("not " * 500 + "doc_id = 0")
    with pytest.raises(ValueError, match="嵌套太深"):
        parse("!" * 500 + "doc_id = 0")


def test_a_too_deep_parenthesised_expression_is_rejected_at_parse_time():
    """括号也计入层数：它不产生节点，却让解析与求值各多一层栈。

    `not` 那条规则只管节点深度，括号只管**解析器自己的递归深度**——两者都得数，
    否则 `"(" * 500 + ")" * 500` 仍然要在 parse 里靠 `RecursionError` 兜底，
    而"兜住 parse"正是评审指出不够的那件事。
    """
    with pytest.raises(ValueError, match="嵌套太深"):
        parse("(" * 500 + "doc_id = 0" + ")" * 500)
    with pytest.raises(ValueError, match="嵌套太深"):
        parse("not " * 400 + "(" * 400 + "doc_id = 0" + ")" * 400)   # 两种层数累加


def test_the_cap_holds_even_when_the_recursion_guard_cannot_fire():
    """层数上限必须**独立于** `except RecursionError` 那条兜底。

    这条是 `not` 链那条测试的关键补刀：把递归上限临时调高之后，"parse 自己栈不够"这个偶然
    就不存在了（实测：那时 `parse("not " * 991 + ...)` 会**成功**返回一棵 991 层深的
    节点树）。如果保证来自"接住 RecursionError"，这条测试就会看到 parse 成功、
    于是红；只有真正数层数的实现才会在这里照样报"嵌套太深"。
    """
    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(20_000)
    try:
        with pytest.raises(ValueError, match="嵌套太深"):
            parse("not " * 991 + "doc_id = 0")
    finally:
        sys.setrecursionlimit(old_limit)


def test_a_modest_nesting_depth_still_parses_and_evaluates():
    """上限必须比人手写的表达式宽得多：~50 层 `not` / 括号照常解析、求值、打印。

    这条与上面两条是一对：只钉"深的被拒"会放行一个把上限设成 3 的实现。
    真要用谓词写出来的东西（几个括号 + 一两个 not）远在 50 层以下。
    """
    doc = {"doc_id": 0, "source": "weibo", "timestamp": 0.0}

    node = parse("not " * 50 + "doc_id = 0")
    assert node.evaluate(doc, None) is True            # 50 个 not 是偶数层：原值
    assert node.evaluate({**doc, "doc_id": 1}, None) is False
    assert "doc_id" in node.to_text()                  # 能打印，不抛 RecursionError

    deep_parens = parse("(" * 50 + "doc_id = 0" + ")" * 50)
    assert deep_parens.evaluate(doc, None) is True
    assert deep_parens.evaluate({**doc, "doc_id": 1}, None) is False


# ---- 规格评审发现的三个真实缺陷（都出自计划原文，不是实现方的偏差）----


@pytest.mark.parametrize("text, match", [
    ("doc_id = 1.2.3", "无法解析数字"),
    ("doc_id = 7.9", "需要整数"),
    ("doc_id in [1.5]", "需要整数"),
    ("doc_id = 1.", "小数点"),                    # 评审发现：`1.` 曾被静默当成 1
    ("timestamp >= 1700000000.", "小数点"),        # 词法层就拒，与字段类型无关
])
def test_bad_numbers_are_rejected_in_chinese_with_a_column(text, match):
    """数字写坏了必须给一句带列号的中文，而且**整数字段不许被静默截断**。

    三个独立的毛病挤在这里：

    * `doc_id = 1.2.3` 曾经漏出 Python 的英文原文 `could not convert string to
      float: '1.2.3'`，还没有列号——与"错误一律一句中文、指向真正原因"的风格不符。
    * `doc_id = 7.9` 更糟：`int(7.9)` 静默截断成 7，于是**这条条件真的匹配到了
      doc_id 7**。用户写错一个小数点，系统返回一条看起来完全正常的文档。
    * `doc_id = 1.` 曾经**合法**（`float("1.")` = 1.0，再被整数字段收下）：与上一条同源
      ——小数点后面什么都没有却照样通过，用户看不出自己写的到底是不是整数。
      小数点的两侧都必须是数字，所以词法层就拒（带列号），而不是留给字段类型去判死。
    """
    with pytest.raises(ValueError, match=match):
        parse(text)


def test_integral_floats_are_still_accepted_for_integer_fields():
    """`7.0` 是整数，不该被上面那条规则误伤。"""
    assert parse("doc_id = 7.0").evaluate({"doc_id": 7, "source": "x", "timestamp": 0.0},
                                          None) is True


def test_long_boolean_chains_do_not_blow_the_stack():
    """长 `and`/`or` 链在**求值**与**打印**时也不能炸栈。

    解析是循环建的，所以 `parse` 本身没问题；但左嵌套的节点树会让
    `evaluate()` / `to_text()` 递归到 Python 的栈上限。而 `--where` 的内容来自用户，
    漏出 `RecursionError` 就是又一次"用户输入导致 traceback"。
    修法是把同类型的链拍平成一个 n 元节点（深度恒为 1）。
    """
    doc = {"doc_id": 1, "source": "weibo", "timestamp": 0.0}
    long_or = parse(" or ".join(["doc_id = 1"] * 600))
    assert long_or.evaluate(doc, None) is True
    assert long_or.evaluate({**doc, "doc_id": 999}, None) is False
    assert long_or.to_text()                      # 能打印，不抛 RecursionError

    long_and = parse(" and ".join(["doc_id = 1"] * 600))
    assert long_and.evaluate(doc, None) is True
    assert long_and.evaluate({**doc, "doc_id": 999}, None) is False


def test_operator_precedence_survives_flattening():
    """拍平只作用于**同类型**的链：`a or b and c` 仍必须是 `a or (b and c)`。"""
    node = parse("doc_id = 1 or doc_id = 2 and doc_id = 3")
    assert node.evaluate({"doc_id": 1, "source": "x", "timestamp": 0.0}, None) is True
    assert node.evaluate({"doc_id": 2, "source": "x", "timestamp": 0.0}, None) is False
    assert node.evaluate({"doc_id": 3, "source": "x", "timestamp": 0.0}, None) is False
