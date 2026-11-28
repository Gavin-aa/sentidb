"""谓词 AST → 参数化 SQL。

**为什么参数化是硬要求**：`predicate.py` 的字符串字面量来自用户输入
（`--where` / Web 表单）。把它拼进 SQL 文本就是注入。所以本模块产出的 SQL 里
**不许出现任何字面量**——值一律进 `params`，SQL 文本里只有 `?` 占位符。
测试里有一条专门拿注入串去撞它（`tests/test_translate.py`）。

**为什么字段要写 `表.列`**：单表时代 `voteup_count` 归谁是显然的；进了多表就不是了。
猜一个表等于把"这条查询查的是谁"变成隐式的，所以裸列名在翻译这一层直接拒绝——
这不是"少支持一种写法"，而是不给"猜"留入口。

**字段的合法性查 `sentidb.relational.schema`**（`column_type`）：拼错的列名当场炸，
不拖到执行期。拖过去的表现是 SQLite 的英文 `no such column`，而那时查询已经跑起来了。

**别名由调用方给**：`aliases` 是 表名 → 别名（`{"answers": "a"}`）。本模块不生成别名，
因为"哪张表用什么别名"要与 FROM/JOIN 那一侧同一处决定，否则两边各起一个名字，
拼出来的 SQL 会因为"别名不存在"在执行期才炸。
"""
from __future__ import annotations

from sentidb.predicate import And, Between, Compare, Contains, InSet, Not, Or
from sentidb.relational import schema

# 谓词语言的运算符 → SQL 的。（`==` 与 `=`、`!=` 与 `<>` 各自映到同一个 SQL 运算符：
# 两种写法在 SQL 文本上不同的话，Task 6 按 SQL 文本做的计划缓存会凭空少一半命中。）
_OP = {"=": "=", "==": "=", "!=": "<>", "<>": "<>",
       "<": "<", "<=": "<=", ">": ">", ">=": ">="}


def _split(field: str) -> tuple[str, str]:
    """`表.列` → `(表, 列)`，并**当场**核对这一列真的存在。

    裸列名在这里被拒（`to_sql` 是公开面：Task 6/8 会直接喂它手搭的节点，
    那条路绕开了解析器，所以这一层得自己拒一次）。
    """
    if "." not in field:
        raise ValueError(
            f"多表查询里字段要写 表.列，收到 {field!r}——"
            f"裸列名归哪张表是不确定的，猜一个就是埋雷")
    table, column = field.split(".", 1)
    schema.column_type(table, column)          # 不存在就当场报错，别拖到执行期
    return table, column


def to_sql(node, aliases: dict[str, str]) -> tuple[str, list]:
    """返回 `(SQL 片段, 参数列表)`。`aliases` 是 表名 → 别名，见模块 docstring。

    返回的是 **WHERE 子句片段**，不是整条 SELECT：FROM/JOIN 由调用方拼
    （Task 7 的连接顺序与 Task 6 的存取路径都要在那一边决定）。片段内部的每个
    子表达式都自带括号，但**根那一层没有多余括号**——要把它与别的条件再拼的话，
    调用方自己包一层（括号规则见 `_render`）。
    """
    return _render(node, aliases, [])


def _render(node, aliases: dict[str, str], params: list) -> tuple[str, list]:
    """递归渲染。`params` 是**同一个列表**沿路追加，所以参数顺序 = 渲染顺序
    （SQLite 的位置参数按出现顺序绑定，顺序错了就是"值张冠李戴"）。

    **括号规则：每个子表达式都由它的父结点包一层括号**（`and`/`or` 的每一段、
    `not` 的子树），根那一层不额外包。这样读出来的文本不依赖 SQL 的运算符优先级：
    `a or b and c` 与 `(a or b) and c` 在文本上就是两回事，而"少一层括号换一个意思"
    这种错误在"结果条数差不多"的用例里完全看不见。
    括号在哪一层不是随手定的——计划 Step 1 的第 4 条用例把期望的 SQL 逐字写死了，
    而"整段再包一层"与"包在 `NOT` 外面"两种写法都与那句断言差一层括号（实测见
    计划 `## 实施中发现的问题` 的 G10）。

    代价说清楚：返回的是**根那一层不带括号**的完整布尔表达式，
    调用方要把它与别的条件再拼时得自己包一层（`WHERE ({sql}) AND ...`）。
    """
    if isinstance(node, And):
        parts = [_render(part, aliases, params) for part in node.parts]
        return " AND ".join(f"({sql})" for sql, _ in parts), params
    if isinstance(node, Or):
        parts = [_render(part, aliases, params) for part in node.parts]
        return " OR ".join(f"({sql})" for sql, _ in parts), params
    if isinstance(node, Not):
        inner, _ = _render(node.child, aliases, params)
        return f"NOT ({inner})", params
    if isinstance(node, Compare):
        table, column = _split(node.field)
        qual = f"{aliases.get(table, table)}.{column}"
        params.append(node.value)
        return f"{qual} {_OP[node.op]} ?", params
    if isinstance(node, InSet):
        table, column = _split(node.field)
        qual = f"{aliases.get(table, table)}.{column}"
        params.extend(node.values)
        marks = ", ".join("?" for _ in node.values)
        kw = "NOT IN" if node.negated else "IN"
        return f"{qual} {kw} ({marks})", params
    if isinstance(node, Between):
        # `low <= 字段 < high`（左闭右开，与 `scan_index(low, high)` 逐字同义）。
        # **两端都参数化**：端点来自 `--since/--until`，是用户输入。
        # `high is None` 是显式的"无上界"（不是"没给参数"）：只渲染下界那一支，
        # 拿魔数顶替会静默少行——与 `scan_index(…, None)` 是同一条裁定。
        table, column = _split(node.field)
        qual = f"{aliases.get(table, table)}.{column}"
        params.append(node.low)
        if node.high is None:
            return f"{qual} >= ?", params
        params.append(node.high)
        return f"{qual} >= ? AND {qual} < ?", params
    if isinstance(node, Contains):
        # 字面检索（T-03）：**`instr(lower(CAST(...)))` 而不是 `LIKE`**。
        # `LIKE` 会把用户文本里的 `%` / `_` 当通配符 ⇒ "筛出来一行、它其实不包含那几个字"，
        # 而且不报错。值仍然只走参数（`?`），所以注入面与其它节点完全一样。
        # 大小写口径与 `predicate._contains`（`casefold`）同一条：两边不一致的话，
        # 同一条 `--where` 在扫描路与 SQL 路上会筛出不同的行。
        table, column = _split(node.field)
        qual = f"{aliases.get(table, table)}.{column}"
        params.append(node.text.casefold())
        return f"instr(lower(CAST({qual} AS TEXT)), ?) > 0", params
    raise ValueError(
        f"这类谓词还翻译不了：{type(node).__name__}"
        f"（能翻译的是 and / or / not / 比较 / in / 区间 / contains，"
        f"别的节点还没有 SQL 语义）")
