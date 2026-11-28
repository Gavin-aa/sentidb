"""跨模型查询语言：**一条语句同时说图、关系、向量**（本方案"统一入口"的那一层）。

## 它解决的是什么

`MultiModelStore.hybrid()` 已经是"图 + 关系 + 向量**一次计划**" ✓，但它的入口是
**Python 关键字参数** ✗：

```python
store.hybrid(text="…", follower="…", min_voteup=100, k=10, order="auto")
```

于是"这个库支持跨模型查询"这句话，读者只能从**函数签名**看出来 ✓ ——
而数据库这门课问的第一个问题是"**你的查询语言在哪**" ✓。这一层补的就是它 ✓。

## 语言

```
[EXPLAIN] FIND answer
    FOLLOWING <url_token>              -- 图：只看这个人的关注对象（必填）
    [WHERE voteup_count > <整数>]      -- 关系：只支持这一个条件（见下）
    SIMILAR "<文本>"                   -- 向量：按语义找
    或 VECTOR <0.1, 0.2, …>            -- 向量：直接给向量
    [TOP <整数>]                       -- TopK（默认 10）
    [PLAN auto|graph_first|relational_first|vector_first]
```

例（本方案的 showcase 那句话）：

    FIND answer FOLLOWING "cao-hao-peng-85"
         WHERE voteup_count > 100
         SIMILAR "向量索引优化" TOP 10 PLAN auto

## 一条**刻意的窄**：`WHERE` 只支持 `voteup_count > N`

因为它**真的只下推这一个条件** ✓ —— `hybrid()` 的关系侧参数就是 `min_voteup` ✓。
语言层**不假装支持更多** ✗：写了别的字段，解析器**当场拒绝**并说清"为什么不支持、
要支持得改哪儿" ✓。宁可窄而真，不要宽而假 ✓ —— 后者生成的是"语法过了、结果不对"，
那正是本项目最忌的一类 ✗（spec §1.2"同一件事两份表示"）。

## 谓词**不重新实现**

`WHERE` 里的字符串交给**现成的** `predicate.parse`（那条线自己的递归下降解析器 ✓），
本模块只**检查**解析出来的 AST 是不是"`voteup_count > 整数`"这一个形状 ✓。
**一种谓词语言，不是两套** ✓ —— 两套的话迟早对不上，而对不上时什么都不会报错 ✗。

## 标识符与字面量

* `FIND` 的目标目前只支持 `answer` ✓（`hybrid()` 返回的就是回答 ✓）—— 别的当场拒绝 ✓；
* `FOLLOWING` 收 `url_token` ✓（与 `hybrid(follower=…)` 同一个口径 ✓）；
* `PLAN` 的四个取值就是 `hybrid(order=…)` 的四个 ✓，写错会把可选的列出来 ✓。
"""
from __future__ import annotations

from dataclasses import dataclass

from sentidb import predicate as _predicate

#: `PLAN` 子句的合法取值（与 `hybrid(order=…)` 同一个集合 ✓）。
ORDERS = ("auto", "graph_first", "relational_first", "vector_first")

#: `FIND` 目前支持的目标（`hybrid()` 返回的就是回答 ✓）。
KINDS = ("answer",)

#: `WHERE` 里唯一会被下推的列 ✓（`hybrid()` 的关系侧参数就是 `min_voteup` ✓）。
PUSHED_COLUMN = "voteup_count"

_KEYWORDS = ("EXPLAIN", "FIND", "FOLLOWING", "WHERE", "SIMILAR", "VECTOR", "TOP", "PLAN")


class QuerySyntaxError(ValueError):
    """语句写错了。**消息里必须说清"错在哪、支持什么"** ✓（报错的人读的正是它 ✓）。"""


@dataclass
class Query:
    """一条解析好的跨模型查询（**只描述意图，不碰数据** ✓）。"""

    follower: str
    kind: str = "answer"
    min_voteup: int | None = None
    text: str | None = None
    vector: tuple[float, ...] | None = None
    k: int = 10
    order: str = "auto"
    explain: bool = False
    #: 这句话的原文（报错与 `EXPLAIN` 里回显用 ✓）。
    source: str = ""

    def wants_vectors(self) -> bool:
        """这条语句要不要向量 ✓ —— `parse_statement` 拿它分流（`RelationalStatement` 恒 False）。

        为什么这条判别放在**类型上**而不是"看 `text` 字段是不是 None" ✗：后者要读一个
        可选字段的语义，而"这条语句属于哪一类"是类型本身该回答的事 ✓。
        """
        return True

    def kwargs(self, follower_id: str | None = None) -> dict:
        """编译成 `hybrid()` / `explain()` 的关键字参数 ✓（**这一层可以单独测** ✓）。

        `follower_id`：`store` 侧要的是 **`user_id`** ✓（`_followee_keys` 的 docstring：
        入参交给 `out_neighbors` 归一为"`EntityKey` 或源数据里的 `user_id` 字符串" ✓），
        而用户写的是 `url_token` ✓ ⇒ 由 `_resolve_follower()` 解析好再传进来 ✓。
        不给就退回原文 ✓（单测这一层时不必开库 ✓）。

        只把**用户真的写了**的项放进去 ✓：`min_voteup` / `text` / `vector` / `order`
        都有默认值 ✓，替用户填一遍默认值会让"他没写"与"他写了默认值"分不出来 ✗。
        """
        out: dict = {"follower": follower_id or self.follower, "k": self.k}
        if self.order != "auto":
            out["order"] = self.order
        if self.min_voteup is not None:
            out["min_voteup"] = self.min_voteup
        if self.text is not None:
            out["text"] = self.text
        elif self.vector is not None:
            out["vector"] = list(self.vector)
        return out

    def _resolve_follower(self, store) -> str:
        """`url_token` → `user_id` ✓ —— **名字解析**，查询语言本来就该干这件事 ✓。

        为什么不让用户自己写 `user_id` ✗：那是让**人**去干数据库该干的活 ✓
        （`hybrid(follower=…)` 收的是 32 位 hex 的 `user_id` ✓，而人在页面上看到的是
        `url_token` ✓）。第一版本模块直接把人写的串当 `user_id` 传下去 ✗ ——
        结果是**必然查不到出边** ✓，而它**不报错** ✗（`graph_nodes` 只剩起点 ✓，
        看起来像"这个人没关注谁" ✗）。是我拿 SQL 数出来的"他有 214 条这样的回答"
        跟引擎的 `graph_nodes: 1` 对不上才逮到的 ✓。

        ⚠️ **代价如实说**：这是 `users` 投影上的**一次线性扫描** ✓（多模型库的
        `user` 只建了 `follower_count`/`answer_count` 两条索引 ✓，没有 `url_token` ✗）
        —— 12.6 万用户上约零点几秒 ✓。要它变快得给 `url_token` 建索引 ✓，那是单独一步 ✓。
        """
        for _key, row in store.all_rows("user"):
            if row.get("url_token") == self.follower:
                return row["src_id"]
        raise QuerySyntaxError(
            f"FOLLOWING 里的 {self.follower!r} 在库里的 `users` 投影中找不到 ✗ ——"
            "它要是**用户主页地址里那一段**（`url_token`，例如 `cao-hao-peng-85` ✓），"
            "不是 32 位 hex 的 `user_id` ✓。")

    def run(self, store):
        """执行 → `HybridResult`（或 `EXPLAIN` 时 → `HybridPlan` ✓）。"""
        if self.text is None and self.vector is None:
            raise QuerySyntaxError(
                "这条语句没有向量条件：`SIMILAR \"…\"`（按文本）或 `VECTOR 0.1, 0.2, …`"
                "（直接给向量）二选一——混合查询的'像不像'必须有个向量 ✓。")
        args = self.kwargs(self._resolve_follower(store))
        if self.explain:
            return store.explain(**args)
        return store.hybrid(**args)


# ---------------------------------------------------------------- 词法

@dataclass
class _Token:
    kind: str        # keyword / string / number / punct / eof
    text: str
    pos: int


def _tokenize(source: str) -> list[_Token]:
    """**递归下降的前半段**：把语句切成词 ✓（与 `predicate._tokenize` 同一种做法 ✓）。

    认四类：关键字（大小写不敏感 ✓）、`"…"`/`'…'` 字符串、数字（含负号与前导 `-` ✓）、
    标点（`,` `[` `]` ✓）。不认的字符**当场报错并给出位置** ✓ ——
    静默跳过会让"拼错的关键字"变成一个看不懂的语法错 ✗。
    """
    tokens: list[_Token] = []
    i, n = 0, len(source)
    while i < n:
        ch = source[i]
        if ch.isspace():
            i += 1
            continue
        if ch in '"\'':
            quote, start = ch, i
            i += 1
            buf: list[str] = []
            while i < n and source[i] != quote:
                buf.append(source[i])
                i += 1
            if i >= n:
                raise QuerySyntaxError(f"第 {start} 个字符起的字符串没有收尾的 {quote} ✓")
            i += 1
            tokens.append(_Token("string", "".join(buf), start))
            continue
        if ch in ",[]><=!":
            # ⚠️ 谓词运算符（`>` `<` `=` `!`）**必须也认** ✓ —— `WHERE` 后面是谓词 ✓，
            # 里面的 `voteup_count > 100` 就带 `>` ✓。第一版漏了它们，于是
            # `WHERE voteup_count > 100` 在**分词阶段**就报"字符 `>` 不认识" ✗
            # （我自己的探针逮住的 ✓）。这里只把它们切成标点 ✓；
            # `_where()` 仍然取**原文子串**交给 `predicate.parse` ✓，
            # 谓词语法一个字都不在本模块里重写 ✓。
            tokens.append(_Token("punct", ch, i))
            i += 1
            continue
        if ch.isdigit() or (ch == "-" and i + 1 < n and source[i + 1].isdigit()):
            start = i
            i += 1
            while i < n and (source[i].isdigit() or source[i] == "."):
                i += 1
            tokens.append(_Token("number", source[start:i], start))
            continue
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (source[i].isalnum() or source[i] in "_.-"):
                i += 1
            word = source[start:i]
            tokens.append(_Token("keyword" if word.upper() in _KEYWORDS else "word",
                                 word, start))
            continue
        raise QuerySyntaxError(
            f"第 {i} 个字符 {ch!r} 不认识——这条语言只认："
            f"{'、'.join(_KEYWORDS)}、字符串 \"…\"、数字、以及 , [ ] ✓")
    tokens.append(_Token("eof", "", n))
    return tokens


# ---------------------------------------------------------------- 语法

class _Parser:
    """递归下降：一条语句 = 若干个子句，每个子句是"关键字 + 它的参数" ✓。"""

    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = _tokenize(source)
        self.i = 0

    # ---- 小工具
    @property
    def cur(self) -> _Token:
        return self.tokens[self.i]

    def take(self) -> _Token:
        token = self.tokens[self.i]
        self.i += 1
        return token

    def at_keyword(self, word: str) -> bool:
        return self.cur.kind == "keyword" and self.cur.text.upper() == word

    def expect_keyword(self, word: str) -> None:
        if not self.at_keyword(word):
            raise QuerySyntaxError(
                f"这里要 {word} ✓，读到的是 {self.cur.text!r}"
                f"（第 {self.cur.pos} 个字符）")

    def expect_int(self, what: str) -> int:
        if self.cur.kind != "number":
            raise QuerySyntaxError(f"{what} 后面要一个整数 ✓，读到 {self.cur.text!r}")
        text = self.take().text
        if "." in text:
            raise QuerySyntaxError(f"{what} 要整数 ✓，{text!r} 是小数")
        return int(text)

    def expect_string(self, what: str) -> str:
        if self.cur.kind != "string":
            raise QuerySyntaxError(f"{what} 后面要一个字符串（用 \"…\" 括起来）✓，"
                                   f"读到 {self.cur.text!r}")
        return self.take().text

    # ---- 子句
    def parse(self) -> Query:
        q = Query(follower="", source=self.source)
        if self.at_keyword("EXPLAIN"):
            self.take()
            q.explain = True
        self.expect_keyword("FIND")
        self.take()
        if self.cur.kind not in ("word", "keyword"):
            raise QuerySyntaxError(f"FIND 后面要一个实体名 ✓，读到 {self.cur.text!r}")
        kind = self.take().text.lower()
        if kind not in KINDS:
            raise QuerySyntaxError(
                f"FIND 目前只支持 {', '.join(KINDS)} ✓，收到 {kind!r}——"
                "因为混合查询那条计划返回的就是回答 ✓（multimodel.hybrid 的语义）")
        q.kind = kind

        seen: set[str] = set()
        while self.cur.kind != "eof":
            token = self.take()
            if token.kind != "keyword":
                raise QuerySyntaxError(
                    f"子句必须以关键字开头 ✓，读到 {token.text!r}"
                    f"（第 {token.pos} 个字符）")
            word = token.text.upper()
            if word in seen:
                raise QuerySyntaxError(f"{word} 写了两次 ✗ —— 一个子句只说一件事 ✓")
            seen.add(word)
            self._clause(word, q)

        if not q.follower:
            raise QuerySyntaxError(
                "少了 FOLLOWING ✓ —— 这条计划的图条件是**必填**的："
                "`hybrid()` 的 `follower` 没有默认值 ✓"
                "（默认一个关注对象就是替用户猜'看谁的数据' ✗）。")
        if q.text is None and q.vector is None:
            # ⚠️ 这一条原来只写在 `run()` 里 ✗ ⇒ `parse_query('… FOLLOWING "u"')`
            # **不报错** ✓ —— 是我自己的用例（`DID NOT RAISE`）逮到的 ✓。
            # "语句里缺一个必需成分"是**语法**问题 ✓，该在解析期就报 ✓；
            # `run()` 里那条留着，当**手工构造 Query 时的守卫** ✓（两道都要 ✓）。
            raise QuerySyntaxError(
                "这条语句没有向量条件：`SIMILAR \"…\"`（按文本）或 "
                "`VECTOR 0.1, 0.2, …`（直接给向量）二选一"
                "——混合查询的'像不像'必须有个向量 ✓。")
        return q

    def _clause(self, word: str, q: Query) -> None:
        if word == "FOLLOWING":
            q.follower = self.expect_string("FOLLOWING")
        elif word == "WHERE":
            q.min_voteup = self._where(q.kind)
        elif word == "SIMILAR":
            if q.text is not None or q.vector is not None:
                raise QuerySyntaxError("向量条件给一次就够了 ✓（SIMILAR 或 VECTOR 二选一）")
            q.text = self.expect_string("SIMILAR")
        elif word == "VECTOR":
            if q.text is not None or q.vector is not None:
                raise QuerySyntaxError("向量条件给一次就够了 ✓（SIMILAR 或 VECTOR 二选一）")
            q.vector = self._vector()
        elif word == "TOP":
            k = self.expect_int("TOP")
            if k <= 0:
                raise QuerySyntaxError(f"TOP 要正整数 ✓，收到 {k}")
            q.k = k
        elif word == "PLAN":
            if self.cur.kind not in ("word", "keyword"):
                raise QuerySyntaxError(f"PLAN 后面要一个取值 ✓，读到 {self.cur.text!r}")
            order = self.take().text.lower()
            if order not in ORDERS:
                raise QuerySyntaxError(
                    f"PLAN 只能是 {'、'.join(ORDERS)} ✓，收到 {order!r}——"
                    "它就是 `hybrid(order=…)` 的四个取值 ✓")
            q.order = order
        elif word == "FIND":
            raise QuerySyntaxError("FIND 只能有一个 ✓（而且它得在子句之前）")
        elif word == "EXPLAIN":
            raise QuerySyntaxError("EXPLAIN 要写在最前面 ✓")
        else:                                   # pragma: no cover - 关键字集合已封闭
            raise QuerySyntaxError(f"子句 {word} 还没实现 ✗")

    # ---- WHERE：**交给现成的谓词解析器**，这里只检查形状
    def _where(self, kind: str) -> int:
        """把 `WHERE` 后面到**下一个子句关键字之前**的原文交给 `predicate.parse` ✓。

        为什么要自己扫到下一个关键字：`predicate.parse` 认的是谓词，不认
        `SIMILAR`/`TOP` 这些子句关键字 ✗ —— 但**谓词本身的解析一个字都不重写** ✓。

        ## 裸列名：**补前缀，不是猜** ✓

        `predicate.parse` **刻意拒绝裸列名** ✓（"裸列名归哪张表是不确定的，猜一个就是
        埋雷" ✓）—— 我第一次跑就撞上了 ✗：`voteup_count > 100` 会被它拒 ✓。
        但在这条语句里，**表是 `FIND` 自己说的** ✓（`FIND answer` ✓），
        而唯一会被下推的列也只有一个 ✓ ⇒ 补前缀**不是猜** ✓，是用语句自己的上下文 ✓。
        补完之后**整个谓词照样交给 `predicate.parse`** ✓ —— 本模块不解析谓词语法 ✓。
        """
        start = self.cur.pos
        while self.cur.kind != "eof" and not (
                self.cur.kind == "keyword" and self.cur.text.upper() in _KEYWORDS):
            self.take()
        end = self.cur.pos
        text = self.source[start:end].strip()
        if not text:
            raise QuerySyntaxError("WHERE 后面是空的 ✓ —— 它要一个谓词，"
                                   f"比如 `{PUSHED_COLUMN} > 100`")
        return _min_voteup_from(_parse_predicate(text, kind), text)

    def _vector(self) -> tuple[float, ...]:
        """`VECTOR 0.1, 0.2, …` 或 `VECTOR [0.1, 0.2, …]` ✓（两种写法都收 ✓）。"""
        bracketed = self.cur.kind == "punct" and self.cur.text == "["
        if bracketed:
            self.take()
        values: list[float] = []
        while True:
            if self.cur.kind != "number":
                raise QuerySyntaxError(f"VECTOR 里要数字 ✓，读到 {self.cur.text!r}")
            values.append(float(self.take().text))
            if self.cur.kind == "punct" and self.cur.text == ",":
                self.take()
                continue
            break
        if bracketed:
            if not (self.cur.kind == "punct" and self.cur.text == "]"):
                raise QuerySyntaxError("VECTOR 的方括号没有收尾 ✓")
            self.take()
        if not values:
            raise QuerySyntaxError("VECTOR 里一个数都没有 ✓")
        return tuple(values)


def _qualify(text: str, kind: str) -> str:
    """把谓词里**每一处裸的 `voteup_count`** 补成 `表.列` ✓。

    `FIND answer` ⇒ 表是 `answers` ✓（关系模式的表名是复数 ✓，与 `schema.TABLES` 一致 ✓）。
    **这不是解析谓词** ✗：只替换那**一个**被下推的列名 ✓（`(?<![\\w.])` 保证
    「已经带前缀的不重复补」✓、「别的标识符一个都不碰」✓），
    补完原样交给 `predicate.parse` ✓ —— 谓词的语法与语义仍然是那一份 ✓。

    为什么只补这一个列：**"哪些列会被下推"这件事在本模块里本来就只有一个答案** ✓
    （`PUSHED_COLUMN` ✓）。替别的标识符补前缀就成了"猜表" ✗ ——
    而 `predicate` 拒绝裸列名的理由正是"猜一个就是埋雷" ✓，那条规矩不该被我这边绕过去 ✗。
    """
    import re

    table = kind if kind.endswith("s") else kind + "s"
    return re.sub(rf"(?<![\w.]){PUSHED_COLUMN}\b", f"{table}.{PUSHED_COLUMN}", text)


def _parse_predicate(text: str, kind: str):
    """交给现成的谓词解析器 ✓；**失败时换成我们自己的错误类型** ✓。

    第一版没包这一层 ✗，于是 `WHERE is_org = 0` 会把 `predicate` 的 `ValueError`
    **原样漏给调用方** ✓ —— 同一个模块里两种错误类型，调用方得两处接 ✓，
    而这座语言的契约是"**写错了就 `QuerySyntaxError`，消息里说清支持什么**" ✓。

    先按原文解析 ✓、失败了再补前缀解析 ✓：这样"用户已经写了 `answers.voteup_count`"
    那条路不会被我们多补一层前缀 ✗（补了会变成 `answers.answers.voteup_count` ✗）。
    """
    try:
        return _predicate.parse(text)
    except ValueError:
        pass
    qualified = _qualify(text, kind)
    if qualified != text:
        try:
            return _predicate.parse(qualified)
        except ValueError as exc:
            raise QuerySyntaxError(
                f"WHERE 里的谓词看不懂：{exc}——本语言只接受"
                f"`{PUSHED_COLUMN} > <非负整数>`（可以写裸列名 ✓，因为表由 FIND 定了 ✓）"
            ) from None
    # ⚠️ 这条兜底原来写的是"收到的 `is_org = 0` 里**没有这个列**" ✗ ——
    # 读起来像"没有 is_org 这一列" ✓（它当然是 `users` 的一列 ✓）。
    # 而且**上一版我改错了地方** ✗：改的是 `_min_voteup_from` 那条 ✓，
    # 而这条用例走的是**这里** ✓ —— 是照 README 的命令真跑一遍才看出来的 ✓
    # （"看着像改了"和"真改了"差的正是这一步 ✓）。
    raise QuerySyntaxError(
        f"WHERE 里今天只支持**单个** `{PUSHED_COLUMN} > <非负整数>` ✓，"
        f"而 `{text}` 里**没有 `{PUSHED_COLUMN}`** ⇒ 它不属于这条计划的关系侧条件 ✗ ——"
        "执行器只下推这一个下限（`multimodel.hybrid(min_voteup=…)` ✓）；"
        "在语言层把别的条件'理解'成近似条件，会变成'语法过了、结果不对' ✗。"
    )


def _min_voteup_from(node, text: str) -> int:
    """把谓词 AST 检查成"`voteup_count > 整数`"，取出那个整数 ✓ —— 否则**精确拒绝** ✓。

    **不重新解析、也不宽松地"尽量理解"** ✗：这条计划的执行器只下推这一个条件 ✓，
    把别的形状"理解"成一个近似条件，生成的就是"语法过了、结果不对" ✗
    —— 那正是本项目最忌的一类（spec §1.2）。
    """
    if isinstance(node, _predicate.Compare):
        field_name = node.field.split(".")[-1]
        if field_name == PUSHED_COLUMN and node.op == ">" and isinstance(node.value, int):
            if node.value < 0:
                raise QuerySyntaxError(f"{PUSHED_COLUMN} 的门槛要非负 ✓，收到 {node.value}")
            return int(node.value)
        raise QuerySyntaxError(
            f"WHERE 里今天只支持 `{PUSHED_COLUMN} > <非负整数>` ✓，收到的是 `{text}` ✗。"
            f"理由：混合查询那条计划的**关系侧只下推 `{PUSHED_COLUMN}` 一个条件**"
            "（`multimodel.hybrid(min_voteup=…)`）✓。要支持别的，得先改执行器"
            "—— 在语言层把它「理解」成近似条件，生成的是'语法过了、结果不对' ✗。")
    if isinstance(node, (_predicate.And, _predicate.Or, _predicate.Not)):
        # ⚠️ 这一支原来会落到下面那句"里没有这个列" ✗ —— **理由说错了** ✓：
        # 列在 ✓，问题是它被 `and`/`or`/`not` 包起来了 ✓（我自己探针里
        # `voteup_count > 1 and voteup_count < 9` 那条就是这么被误导的 ✓）。
        raise QuerySyntaxError(
            f"WHERE 里今天只支持**单个** `{PUSHED_COLUMN} > <非负整数>` ✓，"
            f"收到的是 `{text}` ✗ —— `and`/`or`/`not` 组合还没有下推 ✓"
            "（执行器只认一个下限 `min_voteup` ✓）。")
    # ⚠️ 这句话原来写的是"收到的 `is_org = 0` 里**没有这个列**" ✗ ——
    # 用户读起来像是"没有 is_org 这一列" ✓（而它当然是 `users` 的一列 ✓）。
    # 真正要说的是：**WHERE 里没有那个会被下推的列** ✓。改准 ✓。
    raise QuerySyntaxError(
        f"WHERE 里今天只支持**单个** `{PUSHED_COLUMN} > <非负整数>` ✓，"
        f"而 `{text}` 里**没有 `{PUSHED_COLUMN}`** ⇒ 它不属于这条计划的关系侧条件 ✗ ——"
        "执行器只下推这一个下限（`multimodel.hybrid(min_voteup=…)` ✓）；"
        "在语言层把别的条件'理解'成近似条件，会变成'语法过了、结果不对' ✗。")


@dataclass
class RelationalStatement:
    """**不带向量条件**的语句（D-95 的语句形态）：它只是旗标的另一种写法 ✓。

    ```
    [EXPLAIN] FIND <kind>[, <kind>…]
        [WHERE <谓词>] [SELECT <列>[, <列>…]] [ORDER <列> [DESC][, …]]
        [SINCE YYYY-MM-DD] [UNTIL YYYY-MM-DD] [TOP <整数>]
    ```

    ## 为什么它是**另一个** dataclass，而不是给 `Query` 加几个字段

    `Query` 的语义是"图 + 关系 + 向量**一次计划**"（`hybrid()` 的三个条件），而这条语句
    **一个向量都不读**。把两者塞进同一个类型，等于让"有没有向量条件"变成一个可选字段，
    于是"这条语句是什么意思"要靠读代码才知道 ✗。两个类型、两个编译产物，各自只说自己
    那件事 ✓ —— 而它们的**渲染层是同一个**（`cli._relational_execute`），所以"同一条查询
    两种写法"不会各算一次。

    ## 字段与旗标一一对应

    | 字段 | 旗标 |
    |---|---|
    | `kinds` | `--kind`（多值） |
    | `where` | `--where` |
    | `select` | `--select` |
    | `order_by` | `--order`（`DESC`/`ASC` 后缀） |
    | `since` / `until` | `--since` / `--until` |
    | `limit` | `--limit`（`TOP`） |
    """

    kinds: tuple[str, ...]
    where: str | None = None
    select: tuple[str, ...] = ()
    order_by: tuple[str, ...] = ()
    since: str | None = None
    until: str | None = None
    limit: int = 50
    offset: int = 0
    explain: bool = False
    source: str = ""
    #: `[SIMILAR "…"]`（M3 / T-04）：**可选**的向量打分。给了就在关系管道里插一次打分。
    similar: str | None = None

    def wants_vectors(self) -> bool:
        """这条语句要不要走**混合**管道（`hybrid()` 那条，`FOLLOWING` 必填）。

        ⚠️ `SIMILAR` 在这里**不算**：它只给关系管道加一次打分，不是混合查询——混合查询
        的定义是"图 + 关系 + 向量一次计划"，而这条语句没有图条件。判别键因此仍是
        "这条语句是不是 `Query`"，不是"它读不读向量"。
        """
        return False


#: 关系语句的子句关键字（与混合语句的 `_KEYWORDS` **分开**：两种形状各有自己的词汇，
#: 混成一张表会让"这条语句属于哪一种"取决于哪个词先出现）。
_RELATIONAL_KEYWORDS = ("EXPLAIN", "FIND", "WHERE", "SELECT", "ORDER",
                        "SINCE", "UNTIL", "TOP", "SIMILAR")


class _RelationalParser:
    """关系语句的递归下降（复用 `_tokenize`：**词法只有一份**）。

    子句的取值一律取**原文子串**（`WHERE` / `SELECT` / `ORDER` / `SINCE` / `UNTIL`）：
    谓词归 `predicate.parse`、日期归 `cli` 那边的 `_day_bounds`，本层**一个字都不解析**
    它们 ✓ —— 与混合语句里 `WHERE` 的做法同一条（那里也只取原文子串）。
    """

    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = _tokenize(source)
        self.i = 0

    @property
    def cur(self) -> _Token:
        return self.tokens[self.i]

    def _clause_at(self, index: int) -> str | None:
        """第 index 个 token 如果是**关系子句关键字**，返回它的名字。

        两种词法单元都收：`FIND` / `WHERE` 这类在混合语句的 `_KEYWORDS` 里（token 是
        `keyword`），而 `SELECT` / `ORDER` / `SINCE` / `UNTIL` 只在关系语句里出现
        （token 是 `word`）。判别因此**按词面**而不是按 token 类别——否则两类关键字里
        总有一类会被当成"子句要以关键字开头"而拒掉。
        """
        token = self.tokens[index]
        if token.kind not in ("word", "keyword"):
            return None
        word = token.text.upper()
        return word if word in _RELATIONAL_KEYWORDS else None

    def parse(self) -> RelationalStatement:
        statement = RelationalStatement(kinds=(), source=self.source)
        if self._clause_at(self.i) == "EXPLAIN":
            self.i += 1
            statement.explain = True
        if self._clause_at(self.i) != "FIND":
            raise QuerySyntaxError(
                f"这条语句要以 FIND 开头（可加 EXPLAIN 前缀）✓，读到 {self.cur.text!r}")
        self.i += 1
        names: list[str] = []
        while True:
            if self._clause_at(self.i) is not None:
                break
            token = self.cur
            if token.kind == "punct" and token.text == ",":
                self.i += 1
                continue
            if token.kind != "word":
                break
            names.append(token.text.lower())
            self.i += 1
        if not names:
            raise QuerySyntaxError(
                "FIND 后面要至少一个实体类 ✓（例如 `FIND answer` 或 `FIND answer, article`）")
        statement.kinds = tuple(dict.fromkeys(names))

        seen = {"FIND"}
        while self.cur.kind != "eof":
            word = self._clause_at(self.i)
            if word is None:
                if self.cur.kind == "keyword" and self.cur.text.upper() == "FOLLOWING":
                    raise QuerySyntaxError(
                        "`FOLLOWING` 是**混合检索**的图条件 ✓ —— 它要和一条向量条件一起用"
                        "（`SIMILAR \"…\"` 或 `VECTOR …`）。这条语句里没有任何向量条件，"
                        "所以它不是混合语句；要按关注对象取行请用 "
                        "`mm-relational --kind … --where \"author_id in […]\"`，"
                        "要纯向量检索请用 `mm-vector`")
                raise QuerySyntaxError(
                    f"子句要以关键字开头 ✓，读到 {self.cur.text!r}（第 {self.cur.pos} 个字符）"
                    f"——这条形状只认 {' / '.join(_RELATIONAL_KEYWORDS)}")
            if word in seen:
                raise QuerySyntaxError(f"{word} 写了两次 ✗ —— 一个子句只说一件事 ✓")
            seen.add(word)
            self.i += 1
            if word == "TOP":
                if self.cur.kind != "number":
                    raise QuerySyntaxError(f"TOP 后面要一个整数 ✓，读到 {self.cur.text!r}")
                text = self.cur.text
                self.i += 1
                if "." in text:
                    raise QuerySyntaxError(f"TOP 要整数 ✓，{text!r} 是小数")
                statement.limit = int(text)
                if statement.limit <= 0:
                    raise QuerySyntaxError(f"TOP 要正整数 ✓，收到 {statement.limit}")
                continue
            raw = self._raw()
            if not raw:
                raise QuerySyntaxError(f"{word} 后面是空的 ✓ —— 它要一个取值")
            if word == "WHERE":
                statement.where = raw
            elif word == "SELECT":
                statement.select = _split_items(raw, what="SELECT")
            elif word == "ORDER":
                statement.order_by = _split_items(raw, what="ORDER")
            elif word == "SINCE":
                statement.since = raw
            elif word == "UNTIL":
                statement.until = raw
            elif word == "SIMILAR":
                # `SIMILAR "文本"`（T-04）：**关系管道里的可选打分**，不是混合查询。
                # 取值只收**带引号的字符串**——这段原文是 `_raw()` 切出来的，所以自己去
                # 引号；不认的写法当场拒，别把一个没引号的词当查询文本（那会静默算错）。
                text = raw.strip()
                if len(text) < 2 or text[0] != '"' or not text.endswith('"'):
                    raise QuerySyntaxError(
                        f"SIMILAR 后面要一个**双引号字符串** ✓，读到 {raw!r}"
                        "（例如 `SIMILAR \"内卷\"`）")
                statement.similar = text[1:-1]
            elif word == "EXPLAIN":                 # pragma: no cover - 已由 seen 挡住
                raise QuerySyntaxError("EXPLAIN 要写在最前面 ✓")
        return statement

    def _raw(self) -> str:
        """当前词到**下一个关系子句关键字之前**的原文子串（谓词/列名/日期原样交出去）。"""
        if self.cur.kind == "eof":
            return ""
        start = self.cur.pos
        while self.cur.kind != "eof" and self._clause_at(self.i) is None:
            self.i += 1
        return self.source[start:self.cur.pos].strip()


def _split_items(text: str, *, what: str) -> tuple[str, ...]:
    """`a, b` → `("a", "b")`；空项 ⇒ 拒绝（不是静默跳过）。"""
    items = []
    for part in text.split(","):
        item = part.strip()
        if not item:
            raise QuerySyntaxError(f"{what} 里有空的项 ✓（收到 {text!r}）：去掉多余的逗号")
        items.append(item)
    return tuple(items)


def parse_relational(source: str) -> RelationalStatement:
    """把一条**不带向量条件**的语句解析成 `RelationalStatement`（不碰数据 ✓）。"""
    return _RelationalParser(source).parse()


def parse_statement(source: str):
    """一条语句 → `Query`（带向量）或 `RelationalStatement`（不带）✓ —— 唯一的入口 ✓。

    **判别只看词法，不看语义**：语句里出现 `SIMILAR` / `VECTOR` 这两个关键字 ⇒ 它是混合
    语句（走 `parse_query`，它的 `FOLLOWING` 必填、`WHERE` 只能是一个 `voteup_count > N`）；
    否则它是关系语句（走 `parse_relational`）。

    这条判别是**为什么 `mm-query` 降级不破坏旧写法**的全部：旧语句全都带 `SIMILAR`，
    所以它们仍然走原来那条解析器与原来那条执行管道。
    """
    if not isinstance(source, str) or not source.strip():
        raise QuerySyntaxError("语句不能是空的 ✓")
    # **判别只看词法，不看语义**（D-95）：`FOLLOWING` / `VECTOR` 这两个词出现 ⇒ 混合语句
    # （走 `parse_query`：它的 `FOLLOWING` 必填、`WHERE` 只能是一个 `voteup_count > N`）。
    # `SIMILAR` **不再**是判别键（T-04）：关系语句也能带它（`FIND … WHERE … SIMILAR "…"`），
    # 那是"关系管道里插一次向量打分"，不是混合查询——它没有图条件。
    for token in _tokenize(source):
        if token.kind == "keyword" and token.text.upper() in ("FOLLOWING", "VECTOR"):
            return parse_query(source)
    return parse_relational(source)


def parse_query(source: str) -> Query:
    """把一条语句解析成 `Query` ✓ —— 这是这个模块的公开入口 ✓。

    解析**不碰数据** ✓（不连库、不做 IO ✓），所以它可以随便单测 ✓，
    而"跑起来对不对"由执行那一步自己的用例管 ✓。
    """
    if not isinstance(source, str) or not source.strip():
        raise QuerySyntaxError("语句不能是空的 ✓")
    return _Parser(source).parse()
