"""谓词语言：把用户写的条件表达式编译成 `(文档, 事件 id) -> bool` 的判定函数。

这个模块存在的理由见设计文档 §5.1：`SELECT` / `DELETE` / `UPDATE` 必须共用**同一套**
谓词与**同一处**判定实现。此前只有读路径有谓词（`QueryFilters`），写路径只有一个
`--doc-id`——"删改落到实处"的技术含义就是把这个缺口补上。

**本模块刻意自包含**：不许出现任何 `import sentidb.*`（`tests/test_predicate.py` 里
有一条守卫测试钉住这一点）。原因是 `query.py` 要反过来 import 本模块（Task 7 起），
一旦这里也 import 回去就是循环依赖。需要 `QueryFilters`、`Doc` 这类类型时，
**不要 import**——把它们留在调用方。

**两条刻意的设计边界**（不是遗漏，违反它们会破坏"谓词"这个词的单一含义）：

* **`event` 不进谓词语言。** 事件归属是"文档 → 事件"的**派生映射**，要经
  `canonical_event` 解析合并别名——那是引擎层职责。它留在 `--event-id` 参数里。
* **`min_score` 不进谓词语言。** 它是**分数谓词**，要打完分才有（见 `query.py`
  的模块文档）；删除/更新根本不打分。它留在 `--min-score` 参数里。

所以字段只覆盖真正的**文档字段**：`doc_id` / `source` / `timestamp`（别名 `ts`）。

**两条后端、两个字段子集**（线 4 的 Task 3 加上来的，不是把上面那句推翻）：

* `evaluate(doc, event_id)` 是**内存路径**，认内置四项，外加 `register_fields()`
  注册进来的字段（关系层用它把"对一行取值"的求值器接进来）。
* `表.列`（如 `answers.voteup_count`）是**关系层**的字段：词法与语法收下它，
  但内存路径手里只有一行文档、没有"另一个表"可读，所以它只能在
  `relational/translate.py` 里被渲染成参数化 SQL；在 `evaluate` 上会报一句
  明确的中文（见 `_field_getter`），而**不是** `KeyError`。
"""

from __future__ import annotations

from datetime import datetime, timezone


def parse_timestamp(value: str) -> float:
    """ISO 时间 → epoch 秒；只给日期时表示**那一天**。

    谓词里的时间字面量与 CLI 的时间参数都走这里，而不是让用户填 epoch：
    人是按日期想的（"6 月 15 日之后"），要他自己换算成秒，得到的只会是一串用错的魔数。

    时区规则（**两条都是刻意的，改动前先看测试**）：

    * 带 `Z`（含小写 `z`）或显式偏移量（`+08:00`）的，按**那个时区**解释，
      落到同一个 UTC 瞬间——不是"忽略偏移量"。
    * 不带时区的**按 UTC 处理**，而不是本地时区：静默按本地时区解释会让同一份
      脚本在两台机器上切出不同的窗口，而那种差异没人查得出来。
    """
    text = value.strip()
    if not text:
        raise ValueError("时间不能为空（要清空过滤就别写这个条件）")
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(
            f"无法解析时间：{value!r}（用 ISO 格式，如 2023-11-14 或 2023-11-14T22:13:20Z）"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


# ---- 字段表 ----
#
# 只列**文档字段**。表里同时给出取值器与"字面量该是什么类型"，
# 因为把 `source = 123` 或 `doc_id = 'abc'` 当成"永远不命中"是**静默的错误**：
# 用户看到的是空结果，而真正的原因是类型写错了。
_FIELDS: dict[str, tuple] = {
    "doc_id": (lambda doc: int(doc["doc_id"]), "number"),
    "source": (lambda doc: str(doc["source"]), "string"),
    "timestamp": (lambda doc: float(doc["timestamp"]), "time"),
    "ts": (lambda doc: float(doc["timestamp"]), "time"),
}

# 关系层注册进来的字段（表名 → (取值器, 字面量类型)）。**不是**内置那四项的替代品：
# 内置四项是线 1 的契约（33 条用例钉着），注册表只做加法。
#
# 为什么需要它：语言里写得出 `answers.voteup_count`（带点的标识符），但本模块**刻意自包含**
# ——不许 `import sentidb.relational.schema`（见模块 docstring 与那条守卫测试）。所以
# `表.列` 的类型与取值器只能由**关系层**从外面接进来：
#
# * **SQL 路径**（`relational/translate.py`）不需要注册：它按 `表.列` 查 `schema`，
#   也不需要"对一行取值"。
# * **内存路径**（`evaluate`）需要注册：它拿到的是一行（或一个文档字典），
#   得有人告诉它 `answers.voteup_count` 该从哪一列取。
#
# 没注册的 `表.列` 在内存路径上会报一句中文（见 `_field_getter`），而不是 `KeyError`。
_EXTRA_FIELDS: dict[str, tuple] = {}

_COMPARE_OPS = ("==", "!=", "<>", "<=", ">=", "=", "<", ">")

# 表达式嵌套上限（`not`/`!` 与 `(` 各自贡献的层数之和）。这不是"防手滑"的软限制，
# 而是一条**正确性保证**，所以它必须是显式的：
#
# `parse` 里那条 `except RecursionError` 只在 **parse 自己那一层栈深度**上生效；
# 而节点树是**离开 parse 之后**才被递归消费的（`evaluate()` / `to_text()` 都是递归
# 下降），那时的栈深度由调用方决定——`db.delete_where(node)` 比 `parse(...)` 深十几帧，
# CLI / Web 又比它们更深。于是存在一段带宽：浅栈上 parse 成功，拿到深栈上求值就抛
# `RecursionError`，也就是**用户输入换来的 traceback**（评审实测：
# `parse("not " * 991 + "doc_id = 0")` 成功，紧接着 `db.delete_where(node)` 炸栈）。
# CLI/Web 当时"看起来没事"，只是因为它们会**重新 parse 一遍**、在更深的栈上先撞上那条
# 兜底——那是约 6 帧栈的布局巧合，不是保证。深链之所以能存在，是因为 `not` 是唯一还会
# 把节点树建成**线性深度**的运算符（`and`/`or` 拍平成 n 元节点，括号不产生节点）。
#
# 所以判据换成正面的：**让过深的树根本造不出来**。`not`/`!` 贡献节点深度，`(` 贡献
# 解析器自身的递归深度（括号不产生节点，却让解析与求值各多一层栈）——两者都数。
# 100 是刻意宽的上限：人写的谓词（几个括号、一两个 not）离它差一个数量级，
# 而 100 层节点在求值与打印时只用掉几百帧，任何正常调用点都留得住余量。
#
# 覆盖面说清楚，免得读的人以为它管得比实际宽：这条保证针对**本模块解析出来的**树，
# 也就是"用户输入"这条路径（CLI/Web/`where=` 字符串）。手工 `Not(Not(...))` 搭出来的
# 991 层对象是调用方自己的 Python 代码，`where` 的鸭子类型契约（见 `db._as_predicate`）
# 验不了它的深度，实测仍会 `RecursionError`——那是调用方越过了契约面，不是漏网的用户输入。
_MAX_NESTING_DEPTH = 100


class _Token:
    """一个词法单元：`kind` ∈ {ident, number, string, op, punct, eof}。"""

    __slots__ = ("kind", "value", "pos")

    def __init__(self, kind: str, value, pos: int) -> None:
        self.kind = kind
        self.value = value
        self.pos = pos

    def __repr__(self) -> str:                      # pragma: no cover - 仅调试用
        return f"_Token({self.kind!r}, {self.value!r}, {self.pos})"


def _tokenize(text: str) -> list[_Token]:
    """把表达式切成词法单元。位置信息保留下来，错误信息才能指到出错的那一列。"""
    tokens: list[_Token] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "'\"":
            quote, start = ch, i
            i += 1
            buf: list[str] = []
            while i < n and text[i] != quote:
                buf.append(text[i])
                i += 1
            if i >= n:
                raise ValueError(f"字符串没有闭合的引号（第 {start + 1} 列）")
            i += 1
            tokens.append(_Token("string", "".join(buf), start))
            continue
        if ch.isdigit() or (ch == "-" and i + 1 < n and text[i + 1].isdigit()):
            start = i
            i += 1
            while i < n and (text[i].isdigit() or text[i] == "."):
                i += 1
            raw = text[start:i]
            if raw.endswith("."):
                # `doc_id = 1.` 曾经**合法**：`float("1.")` 就是 1.0，整数字段再把它收下，
                # 于是"小数点后面什么都没有"照样通过——与 `7.9` 被静默截断同源的毛病
                # （用户看不出自己写的是整数还是小数）。小数点的两侧都必须是数字，
                # 所以在这里就拒：报错要说清"该怎么写"，而不是让字段类型去猜用户的意思。
                raise ValueError(
                    f"无法解析数字 {raw!r}（第 {start + 1} 列）：小数点后面要有数字"
                    f"（整数就写 {raw[:-1]}，小数就写 {raw}0）")
            try:
                number = float(raw) if "." in raw else int(raw)
            except ValueError as exc:
                # 例如 `doc_id = 1.2.3`：上面的循环会把 `1.2.3` 整段吃进来。
                # 不接住的话用户看到的是 Python 的英文原文
                # `could not convert string to float: '1.2.3'`，且没有列号——
                # 与这个项目"错误一律一句中文、指向真正的原因"的风格不一致。
                raise ValueError(
                    f"无法解析数字 {raw!r}（第 {start + 1} 列）："
                    f"小数点只能有一个，且两侧都要有数字") from exc
            tokens.append(_Token("number", number, start))
            continue
        if ch.isalpha() or ch == "_":
            # 标识符内部允许 `.`：`answers.voteup_count` 要成为**一个** ident token，
            # 否则多表字段根本写不出来（`.` 不在别的任何分支里，会报"无法识别的字符"）。
            # **数字分支排在这一支之前**，所以 `doc_id = 1.2.3` 仍然走数字那条路、
            # 仍然报「无法解析数字」。这条边界有用例专门钉着：本轮它被两个缺陷碰过。
            start = i
            while i < n and (text[i].isalnum() or text[i] in "_."):
                i += 1
            tokens.append(_Token("ident", text[start:i], start))
            continue
        for op in ("<=", ">=", "!=", "<>", "==", "&&", "||"):
            if text.startswith(op, i):
                tokens.append(_Token("op", op, i))
                i += len(op)
                break
        else:
            if ch in "=<>()[],!":
                tokens.append(_Token("op" if ch == "=" else "punct", ch, i))
                i += 1
            else:
                raise ValueError(f"无法识别的字符 {ch!r}（第 {i + 1} 列）")
    tokens.append(_Token("eof", None, n))
    return tokens


def register_fields(fields: dict[str, tuple]) -> None:
    """注册额外的字段求值器（关系层用它把多表字段接进内存求值）。

    **不覆盖内置四项**：内置的是单表时代的契约，线 1 有 33 条测试钉着，
    被关系层悄悄改掉的话，那些测试会以一种很难懂的方式红掉（报错信息与类型对不上）。
    所以覆盖是当场报错，不是"以后写的赢"。

    `fields` 是 字段名 → `(取值器, 字面量类型)`，与 `_FIELDS` 同一套口径；
    字面量类型走 `_coerce_literal` 的同一套检查。名字可以带点（`answers.voteup_count`），
    也可以不带（关系层想把某个关系列当成单表字段用时）。
    """
    for name in fields:
        if name in _FIELDS:
            raise ValueError(f"{name} 是内置字段，不能被 register_fields 覆盖")
    _EXTRA_FIELDS.update(fields)


def _field_spec(field: str):
    """字段 → `(取值器, 字面量类型)`。**先查内置四项，再查注册表**；都没有返回 `None`。

    返回 `None` 是有意义的一档（不是"出错"）：`表.列` 形式的多表字段在**解析期**是合法的
    （SQL 路径要靠它），但本模块没有它的类型契约——那要由 `relational.schema` 说话，
    而本模块不许 import 它。所以调用点各自决定怎么办：
    `_coerce_literal` 原样放行、`_field_getter` 报一句中文、`_parse_predicate` 只对
    **不带点**的名字报"未知字段"。
    """
    spec = _FIELDS.get(field)
    return _EXTRA_FIELDS.get(field) if spec is None else spec


def _field_getter(field: str):
    """取字段的取值器；取不到就是"这条谓词在内存里求不了值"。

    多表字段**必然**落到这里：`evaluate(doc, event_id)` 手里只有一行文档，没有"另一个表"
    可读。这不是缺陷、是设计（两条后端各管一个子集，见计划的 Step 3b），
    但必须是一句能看懂的话——`KeyError` 会带着一个裸字段名吐给用户。
    """
    spec = _field_spec(field)
    if spec is None:
        raise ValueError(
            f"{field} 是多表字段，只能在 SQL 路径上求值——"
            f"内存求值只有 doc_id / source / timestamp / ts 四项。"
            f"要按 {field} 过滤，请走关系层的查询入口")
    return spec[0]


def _coerce_literal(field: str, token: _Token):
    """把字面量按字段类型转换；类型不符当场报错（见 `_FIELDS` 的说明）。

    查不到字段契约的（也就是 `表.列`）**原样交出去**：类型对不对要问 `schema`，
    而本模块不许 import 它；而且这一刻还只是解析，用户输入的 `表.列` 会在翻译期
    被 `translate._split` 拿去查 `schema.column_type`。在这里抛的话，
    SQL 路径上**根本走不到翻译期**（上一轮 Task 3 就是死在这一类"少接一处"上）。
    """
    spec = _field_spec(field)
    if spec is None:
        return token.value
    kind = spec[1]
    if kind == "number":
        if token.kind != "number":
            raise ValueError(f"{field} 需要数字，收到 {token.value!r}（第 {token.pos + 1} 列）")
        if isinstance(token.value, float) and not token.value.is_integer():
            # `doc_id = 7.9` 若直接 `int()` 会**静默截断成 7 并匹配到 doc_id 7**：
            # 用户写错一个小数点，系统返回一条看起来完全正常的文档，而没有任何
            # 迹象表明条件被改写了。宁可报错。
            raise ValueError(
                f"{field} 需要整数，收到 {token.value!r}（第 {token.pos + 1} 列）："
                f"小数会被截断成另一个 id，静默匹配到错的文档")
        return int(token.value)
    if kind == "string":
        if token.kind != "string":
            raise ValueError(f"{field} 需要字符串（用引号），收到 {token.value!r}（第 {token.pos + 1} 列）")
        return token.value
    # time：字符串按 ISO 解析，数字按 epoch 秒
    if token.kind == "string":
        # 必须**包一层**再抛：`parse_timestamp` 的报错不带字段名与列号，
        # 而同一个函数里其他分支的报错都带（见上面两条）。不包的话
        # `timestamp >= '六月十五号'` 会吐出一句与语法风格不一致的信息，
        # 而 Task 4 专门就是统一错误信息的——两条路会打架。
        try:
            return parse_timestamp(token.value)
        except ValueError as exc:
            raise ValueError(
                f"{field} 需要时间（ISO 字符串或 epoch 秒），"
                f"收到 {token.value!r}（第 {token.pos + 1} 列）：{exc}"
            ) from exc
    if token.kind == "number":
        return float(token.value)
    raise ValueError(f"{field} 需要时间（ISO 字符串或 epoch 秒），收到 {token.value!r}（第 {token.pos + 1} 列）")


class _Base:
    """所有谓词节点的公共行为。"""

    def evaluate(self, doc, event_id) -> bool:               # pragma: no cover - 由子类实现
        raise NotImplementedError

    def needs_document_fields(self) -> bool:
        """这个谓词需不需要读文档字段。

        当前语言只覆盖文档字段，所以恒为 `True`；保留它是为了与 `query.py` 的
        `needs_document_fields` 对齐——那边存在"只涉及事件"的谓词，可以不读盘。
        哪天给语言加上非文档字段（如事件 id），这里就要开始返回 False。
        """
        return True

    def to_text(self) -> str:                                # pragma: no cover - 由子类实现
        raise NotImplementedError


def _loose_eq(left, right) -> bool:
    """相等判断带**一次 `str()` 后备**：制品（`--from`）的行是不带类型的 JSON。

    ## 为什么需要它

    制品里的行是 JSON：`src_id` 存成 `"1000"`（字符串），而用户自然会写
    `src_id in [1000, 1002]`。以前这一格**静默返回 0 行**（rc=0）——比"列不存在退 3"
    危险得多：前者让人以为没有数据，后者至少会喊。

    弱类型是 JSON 制品的**本质**，不是缺陷，所以这里做后备而不是报错。

    ## 三条边界

    * **真值优先**：`1 == 1.0` 仍然命中（数字之间的相等按数值）；
    * **`1` 与 `1.0` 不会因为后备被混起来**：`str(1) == "1"` 而 `str(1.0) == "1.0"`；
    * **`None` / 布尔不参与后备**：`str(None) == "None"` 会造出假命中，
      `True == 1` 也已经由真值那一支管住。
    """
    if left is None or right is None:
        return left is right
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if left == right:
        return True
    return str(left) == str(right)


class Compare(_Base):
    """`字段 op 字面量`。"""

    __slots__ = ("field", "op", "value")

    def __init__(self, field: str, op: str, value) -> None:
        self.field = field
        self.op = op
        self.value = value

    def evaluate(self, doc, event_id) -> bool:
        left = _field_getter(self.field)(doc)
        right = self.value
        op = self.op
        if op in ("=", "=="):
            return _loose_eq(left, right)
        if op in ("!=", "<>"):
            return not _loose_eq(left, right)
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        if op == ">":
            return left > right
        return left >= right

    def to_text(self) -> str:
        shown = repr(self.value) if isinstance(self.value, str) else self.value
        return f"{self.field} {self.op} {shown}"


class Between(_Base):
    """`low <= 字段 < high` —— **区间**这个节点（D-95 的引擎侧）。

    ## 为什么语言里需要一个区间节点，而不是让用户写两个比较

    "时间窗"是一个区间。写成两个 `Compare` 的 `And` 时，执行器的下推只能从顶层合取里
    取**一支**当索引区间 ⇒ 同一个窗口因为**用户写谓词的顺序不同**得到
    `row_reads = 58 / 29`（01 §2.6 的实测），而正确做法（一个完整区间）是 **3**。
    所以区间必须是**一个**节点：这样"这段窗口"在 AST 上是一件事，下推不必猜哪一支更紧。

    ## 语义：左闭右开，与 `MultiModelStore.scan_index(low, high)` **逐字相同**

    ```
    low <= 值 < high          # high is None ⇒ 只有下界（与 scan_index(…, None) 同义）
    ```

    左闭右开不是随手定的：SQL 的 `BETWEEN` 是闭区间，而本仓索引扫的是半开区间
    （`scan_index` 的 `[low, high)`），两者混用会在**边界那一天**多算或少算一行，
    而那正是时间窗唯一会出错的时刻。`--since/--until` 的编译侧负责把"自然日含首含尾"
    翻成这个半开区间（与 `mmcmd/events._day_bounds` 同一个口径）。

    ## 解析器**不产生**它（表面语法一个字都不加）

    `parse()` 不认识 `BETWEEN`：这个节点只由查询层的编译期产生
    （`--since/--until` → `Between`）。理由：多一种用户可写的语法就多一套边界规则要
    维护，而"窗口"这件事在命令层已经有一个唯一入口。要从文本得到它请直接构造
    （`Between("answer.created_at", lo, hi)`）——`to_text()` 会把它渲染回等价的
    合取写法，所以打印与解析的往返仍然是同一件事。
    """

    __slots__ = ("field", "low", "high")

    def __init__(self, field: str, low, high=None) -> None:
        self.field = field
        self.low = low
        self.high = high

    def evaluate(self, doc, event_id) -> bool:
        # 变量名刻意不叫 `left`：`Compare.evaluate` 里那句
        # `left = _field_getter(self.field)(doc)` 是变异脚本的**逐字锚点**
        # （`mutation_task3_translate.py` 的 A_EVAL_COMPARE），两处同形会让它匹配 2 次。
        value = _field_getter(self.field)(doc)
        if self.high is None:
            return value >= self.low
        return self.low <= value < self.high

    def to_text(self) -> str:
        low = repr(self.low) if isinstance(self.low, str) else self.low
        if self.high is None:
            return f"{self.field} >= {low}"
        high = repr(self.high) if isinstance(self.high, str) else self.high
        # **打印成等价的合取**：读的人不需要知道 AST 里多了一种节点，而"这段窗口"
        # 写成两个比较本来就是它的意思。执行/翻译那一侧看着这个节点走区间快路径。
        return f"({self.field} >= {low} and {self.field} < {high})"


class InSet(_Base):
    """`字段 in [值, ...]` / `字段 not in [值, ...]`。

    空列表是"**谁也不匹配**"，不是"不过滤"——与 `QueryFilters` 里 `sources=()` 的
    语义一致（设计上"显式拒绝"与"不设条件"必须是两件事，否则一个解析结果为空的条件
    会静默放行整个库）。
    """

    __slots__ = ("field", "values", "negated")

    def __init__(self, field: str, values: tuple, negated: bool) -> None:
        self.field = field
        self.values = tuple(values)
        self.negated = negated

    def evaluate(self, doc, event_id) -> bool:
        value = _field_getter(self.field)(doc)
        # **逐值 `_loose_eq`**（不是 `in`）：集合里的字面量与行的类型可能对不上
        # （制品是弱类型 JSON），而"静默 0 行"是这里最坏的失败方式。
        hit = any(_loose_eq(value, candidate) for candidate in self.values)
        return (not hit) if self.negated else hit

    def to_text(self) -> str:
        head = f"{self.field} {'not in' if self.negated else 'in'} ["
        return head + ", ".join(
            repr(v) if isinstance(v, str) else str(v) for v in self.values) + "]"


def parse(text: str) -> _Base:
    """把表达式文本解析成谓词节点树。语法错误抛 `ValueError`（中文、带列号）。

    **绝不让 `RecursionError` 逃出去**——这句话现在有两重含义，缺一不可：

    1. **解析这一层**：解析器是递归下降的，`(` 与前缀 `not` 各递归一层，而 Python 默认
       递归上限是 1000 帧。所以 `_parse_or` 外面接着一条 `except RecursionError`，
       把它转成普通语法错误（这是兜底，正常路径不该走到）。
    2. **求值/打印那一层**（更关键，因为 parse 管不到那里）：返回的节点树会被
       `evaluate()` / `to_text()` **递归**消费，而那些调用点的栈深度与 parse 无关。
       所以解析器**显式**数 `not`/`!`/`(` 的层数，超过 `_MAX_NESTING_DEPTH` 当场拒绝
       ——**过深的树根本造不出来**，"在别处炸栈"也就无从发生。光靠第 1 条不够：
       它只在 parse 这一层栈深度上生效，浅栈上解析成功、深栈上求值溢出那段带宽
       正是评审复现出来的缺口（详细理由见 `_MAX_NESTING_DEPTH` 的注释）。
    """
    if not isinstance(text, str):
        raise ValueError(f"谓词必须是字符串，收到 {type(text).__name__}")
    if not text.strip():
        raise ValueError("谓词不能为空（要清空条件就别传 --where）")
    tokens = _tokenize(text)
    try:
        node, pos = _parse_or(tokens, 0)
    except RecursionError as exc:       # pragma: no cover - 深度上限已经拦在前面了
        raise ValueError(
            "表达式嵌套太深（括号或 not 层数过多）：谓词是给人手写的，"
            "没有一条正经查询需要这么深") from exc
    if tokens[pos].kind != "eof":
        raise ValueError(
            f"表达式在 {tokens[pos].value!r} 之后多了内容（第 {tokens[pos].pos + 1} 列）")
    return node


def _deeper(token: _Token, depth: int) -> int:
    """`not`/`!` 或 `(`：嵌套加一层，超过上限当场报错（列号指向那一层）。

    单独抽出来是为了**只有一处**在上限上做判断：四个解析函数各自 `depth + 1` 的话，
    迟早在某一个分支上漏加或漏判，而那种漏洞的表现是"某一种深层写法照样炸栈"。
    """
    depth += 1
    if depth > _MAX_NESTING_DEPTH:
        raise ValueError(
            f"表达式嵌套太深（第 {token.pos + 1} 列：`{token.value}` 已经是第 {depth} 层，"
            f"上限 {_MAX_NESTING_DEPTH}）：谓词是给人手写的，没有一条正经查询需要这么深")
    return depth


def _at(tokens: list[_Token], pos: int, kind: str, value) -> bool:
    """当前位置是不是某个确定的记号。

    单独抽出来是为了**避免优先级把戏**：`a.kind == "ident" and a.value == "or" or (b)`
    这种写法正确但难读，而解析器里读错一个括号就是一个隐蔽的语法 bug。
    """
    token = tokens[pos]
    return token.kind == kind and token.value == value


def _parse_or(tokens: list[_Token], pos: int, depth: int = 0):
    """`or` 链解析成**扁平**的 `Or`（不是左嵌套的二叉树）。

    扁平化不是为了好看，是为了不炸栈：左嵌套的写法会让
    `" or ".join(["doc_id = 1"] * 600)` 造出一棵 600 层深的树，`parse` 本身没问题
    （循环建的），但随后的 `evaluate()` / `to_text()` 是**递归**的，会抛
    `RecursionError`——又是一个用户输入导致的 traceback。扁平节点把这两个方法
    变成对 `parts` 的循环，深度恒为 1。

    `depth` 是**已经用掉的**嵌套层数（`(` 与前缀 `not` 各一层，见
    `_MAX_NESTING_DEPTH`）：它沿四个解析函数一路传下去，只在 `_deeper` 里 +1 与判限，
    所以"哪里算一层"全模块只有那一处定义。
    """
    left, pos = _parse_and(tokens, pos, depth)
    while _at(tokens, pos, "ident", "or") or _at(tokens, pos, "op", "||"):
        right, pos = _parse_and(tokens, pos + 1, depth)
        left = Or(left.parts + (right,)) if isinstance(left, Or) else Or((left, right))
    return left, pos


def _parse_and(tokens: list[_Token], pos: int, depth: int = 0):
    """同 `_parse_or`：`and` 链也扁平化（理由见那里）。"""
    left, pos = _parse_not(tokens, pos, depth)
    while _at(tokens, pos, "ident", "and") or _at(tokens, pos, "op", "&&"):
        right, pos = _parse_not(tokens, pos + 1, depth)
        left = And(left.parts + (right,)) if isinstance(left, And) else And((left, right))
    return left, pos


def _parse_not(tokens: list[_Token], pos: int, depth: int = 0):
    """前缀 `not`/`!`：每多一个就多一层**节点深度**（这是唯一还会造成线性深度的地方）。

    所以它必须记进 `depth`：不记的话 `"not " * 1000` 照样能造出一棵千层树，
    然后在 `evaluate()` 那一层炸栈——正是评审复现的那条路径。
    """
    if _at(tokens, pos, "ident", "not") or _at(tokens, pos, "punct", "!"):
        child, pos = _parse_not(tokens, pos + 1, _deeper(tokens[pos], depth))
        return Not(child), pos
    return _parse_primary(tokens, pos, depth)


def _parse_primary(tokens: list[_Token], pos: int, depth: int = 0):
    token = tokens[pos]
    if token.kind == "eof":
        raise ValueError(f"表达式在这里就结束了，后面需要一个条件（第 {token.pos + 1} 列）")
    if _at(tokens, pos, "punct", "("):
        # 括号不产生节点，却让解析（和随后的求值）各多一层栈，所以它同样计入 depth
        node, pos = _parse_or(tokens, pos + 1, _deeper(token, depth))
        if not _at(tokens, pos, "punct", ")"):
            raise ValueError(f"缺少右括号（第 {tokens[pos].pos + 1} 列）")
        return node, pos + 1
    if token.kind != "ident":
        raise ValueError(
            f"这里需要一个条件，收到 {token.value!r}（第 {token.pos + 1} 列）")
    return _parse_predicate(tokens, pos)


def _parse_predicate(tokens: list[_Token], pos: int):
    field_token = tokens[pos]
    field = field_token.value
    # 三档：内置四项 / 注册表里的名字 / **任何 `表.列`**。
    #
    # 第三档在解析期**不查存在性**（那要问 `relational.schema`，而本模块刻意自包含，
    # 不许 import 它）：`answers.voteup_count` 先解析出来，交给关系层在翻译期当场查
    # （`translate._split` → `schema.column_type`）。上一轮 Task 3 就是少了这一档，
    # 于是带点的字段根本走不到翻译期。
    #
    # 不带点的未知名字仍在这里拒：多表里裸列名归谁是不确定的，而错误信息要把
    # `表.列` 这个写法直接教给用户——`to_sql(parse("voteup_count > 1"))` 那条用例
    # 断的就是这句话（它在解析期就炸，压根到不了翻译期）。
    if _field_spec(field) is None and "." not in field:
        raise ValueError(
            f"未知字段 {field!r}（第 {field_token.pos + 1} 列）；"
            f"可用字段：{', '.join(sorted(set(_FIELDS) | set(_EXTRA_FIELDS)))}。"
            f"多表字段要写 表.列（如 answers.voteup_count）——"
            f"裸列名归哪张表是不确定的，猜一个就是埋雷"
        )
    pos += 1
    token = tokens[pos]
    negated = False
    if token.kind == "ident" and token.value == "not" and \
            tokens[pos + 1].kind == "ident" and tokens[pos + 1].value == "in":
        negated, pos = True, pos + 1
        token = tokens[pos]
    if token.kind == "ident" and token.value == "in":
        pos += 1
        if not (tokens[pos].kind == "punct" and tokens[pos].value == "["):
            raise ValueError(
                f"in 后面需要 [ ... ]（第 {tokens[pos].pos + 1} 列）")
        pos += 1
        values = []
        if not (tokens[pos].kind == "punct" and tokens[pos].value == "]"):
            while True:
                values.append(_coerce_literal(field, tokens[pos]))
                pos += 1
                if tokens[pos].kind == "punct" and tokens[pos].value == ",":
                    pos += 1
                    continue
                break
        if not (tokens[pos].kind == "punct" and tokens[pos].value == "]"):
            raise ValueError(f"缺少右方括号（第 {tokens[pos].pos + 1} 列）")
        return InSet(field, tuple(values), negated), pos + 1
    if token.kind == "ident" and token.value == "contains":
        # 字面检索（T-03）：`contains "文本"`。值**只收字符串**——`contains 3` 会被读成
        # "正文里有字符 3"，那是猜；要那件事请写 `contains "3"`。
        pos += 1
        literal_token = tokens[pos]
        if literal_token.kind != "string":
            raise ValueError(
                f"{field} contains 后面需要一个**字符串**字面量，收到 "
                f"{literal_token.value!r}（第 {literal_token.pos + 1} 列）——"
                "contains 是子串匹配，把数字/布尔当文本比会在引号里外产生两种含义")
        return Contains(field, str(literal_token.value)), pos + 1
    if token.kind in ("op", "punct") and token.value in _COMPARE_OPS:
        pos += 1
        literal_token = tokens[pos]
        if literal_token.kind not in ("string", "number"):
            raise ValueError(
                f"{field} 后面需要一个值，收到 {literal_token.value!r}"
                f"（第 {literal_token.pos + 1} 列）")
        return Compare(field, token.value, _coerce_literal(field, literal_token)), pos + 1
    raise ValueError(
        f"{field} 后面需要比较运算符（{' '.join(_COMPARE_OPS)}），"
        f"收到 {token.value!r}（第 {token.pos + 1} 列）")


class Contains(_Base):
    """`字段 contains "文本"` —— **字面匹配**（子串、大小写不敏感）。

    ## 为什么是一个**节点**，而不是让用户写 `字段 = "文本"`

    T-03：界面上"语义 / 字面"那个切换，字面那一半要的是"正文里有这几个字"，
    而 `=` 是**整列相等**、`in [...]` 是**枚举全等**——两者都表达不了"包含"。
    "谓词语法只有一处定义"（本模块的纪律），所以它必须是一个 AST 节点：
    在关系层偷偷把某个标记译成 SQL `LIKE` 会造出第二份语法。

    ## 语义三条

    1. **子串**：`_contains(value, text)`，不是通配符/正则——用户输入里的 `%` `_`
       就是普通字符（译成 `LIKE` 的话它们会变成通配符，那是"看不出错的错答案"）；
    2. **大小写不敏感**（`casefold`）：中文没有大小写，而英文标题检索里
       "内卷 vs Neijuan" 不该因为键盘大写就漏掉；
    3. **非字符串**按 `str(value)` 比；`None`/缺列 ⇒ **不匹配**（不是报错：一行没有这
       一列时"它不包含这几个字"是真话）。
    """

    __slots__ = ("field", "text")

    def __init__(self, field: str, text: str) -> None:
        self.field = field
        self.text = str(text)

    def evaluate(self, doc, event_id) -> bool:
        return _contains(_field_getter(self.field)(doc), self.text)

    def to_text(self) -> str:
        escaped = self.text.replace('"', '\\"')
        return f'{self.field} contains "{escaped}"'


def _contains(value, text: str) -> bool:
    """`value` 里有没有 `text`（子串、大小写不敏感）；`value is None` ⇒ `False`。

    **与 `relational/translate` 的 SQL 版本同一条口径**（那边是
    `instr(lower(CAST(列 AS TEXT)), lower(?)) > 0`）：两处要是各写一套，
    "同一条 --where 在两条路上筛出不同的行"就是必然。
    """
    if value is None:
        return False
    return str(text).casefold() in str(value).casefold()


class And(_Base):
    __slots__ = ("parts",)

    def __init__(self, parts: tuple) -> None:
        self.parts = tuple(parts)

    def evaluate(self, doc, event_id) -> bool:
        return all(part.evaluate(doc, event_id) for part in self.parts)

    def to_text(self) -> str:
        return " and ".join(f"({p.to_text()})" for p in self.parts)


class Or(_Base):
    __slots__ = ("parts",)

    def __init__(self, parts: tuple) -> None:
        self.parts = tuple(parts)

    def evaluate(self, doc, event_id) -> bool:
        return any(part.evaluate(doc, event_id) for part in self.parts)

    def to_text(self) -> str:
        return " or ".join(f"({p.to_text()})" for p in self.parts)


class Not(_Base):
    __slots__ = ("child",)

    def __init__(self, child) -> None:
        self.child = child

    def evaluate(self, doc, event_id) -> bool:
        return not self.child.evaluate(doc, event_id)

    def to_text(self) -> str:
        return f"not ({self.child.to_text()})"
