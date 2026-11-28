"""谓词 AST → 自研执行器：**取数路径由 `planner` 定，逐行判定在这里做**。

## 与 `translate.py` / `join.py` 的分工

* `predicate.py` 是**唯一**的谓词语言（线 1 的裁定），AST 的形状一行不改。
* `translate.py` 把 AST 渲染成**参数化 SQL**（线 4 的语义，`tests/test_translate.py` 钉着）
  ——它继续存在，但 SQLite 已经退出执行路径（spec §8），所以它渲染的是"给 oracle 看的方言"。
* 本模块把**同一个 AST 直接执行**在 `MultiModelStore` 上：谓词 → 取数计划 → 行。
* `join.py` 管多表连接（Task 11）。本模块**一次只扫一张表**，多表谓词当场报错。

**评审第 ⑨ 条要的就是这一条**：`translate` 能渲染 `Or` / `Not`，而当时唯一的执行器
（`join.execute_join`）拒绝顶层 OR——于是那两个分支**在任何公开执行路径上都到不了**。
本模块对**每一种**节点类型都能执行，由
`tests/test_executor.py::test_every_node_type_the_language_can_build_is_executable`
以**枚举**方式钉住（不是"挑几个能跑的试试"：那样被拒的那两个永远测不到，
它们看起来像"还没支持"，而真正的问题是"渲染了却执行不了"）。

## 取数动作与判定分开（这条是正确性的，不是性能的）

```
候选集 = planner 选的路径取回来的行                       ← 允许宽，绝不允许窄
答案   = [row for row in 候选集 if _matches(row, node)]   ← 判定只在这一处
```

两件事混在一起（拿索引扫的结果直接当答案）的后果是**静默少返回行**：
`answer.voteup_count > 250 or answer.comment_count = 0` 若按第一支的区间取候选，
会漏掉**所有只在第二支上成立**的行，而结果看起来只是一次普通的少。
所以 `_pushdown_of` 只接受**顶层合取里的一支比较**（合取里每一支对命中的行都必须为真，
所以按它取候选不会少行）；根是 `Or` / `Not` 时**没有可用的索引区间**，一律全表扫。
**同一列上的多支比较/区间取交集**（`_merged_pushdown`）：交集仍是"每一支都必真"的那一
部分，所以同样不会少行，而 `row_reads` 不再随用户写谓词的顺序变（01 §2.6 的 58/29/3）。
这条由 `tests/test_predicate_range.py` 钉着（三组排列同一个数）。
这条由 `test_an_or_predicate_is_never_narrowed_by_one_of_its_branches` 钉住
（它断的是"取数动作是全表扫"＋"结果含只在第二支上成立的行"）。

## 规划器的结论必须被执行（评审第 ① 条）

`planner.plan_access` 说走索引就 `store.scan_index(...)`、说全表扫就 `store.all_rows(...)`
——**两个不同的存储层调用**。所以"规划器真的决定了取数动作"是可读的（哪个方法被调、
`row_reads` 花掉多少），而不是 `--explain` 里的文字。判据两条：

* `test_the_planner_choice_changes_what_the_executor_does`：把 `plan_access` 换掉，
  取数动作**必须**跟着换（换掉规划器而动作不变 ⇒ 说明它没被执行）。
* `test_a_real_input_change_moves_the_fetch_action`：什么都不换，只改谓词与表大小
  （`comment_count` vs `voteup_count`；2 行 vs 3 行），取数动作随之改变。

### 规划器说"有索引"而库里没给这一列声明索引：**当场报错**

`plan_access` 判"这一列有没有索引"读的是 `relational/schema.INDEXES`（SQLite 侧的声明），
而取数发生在 `MultiModelStore` 上，它按自己的 `DEFAULT_INDEXES` 建索引——**两份声明**。
两者不一致时静默退回全表扫，会让上面第一条判据变成假的（"规划器的选择被照做了"这句话
就不成立）。所以这一处当场报错，把两份声明都念出来。已知的不一致面见
`test_the_two_index_declarations_differ_exactly_where_this_documents`
（实测：关系侧声明里没有一个列是新库没有的；反过来有 6 列在新库上有索引而规划器看不见）。

### 这里是**懒**要的：全表扫不需要规划器

"没有可用区间"（`Or` / `Not` / `!=` / 文本相等 / 非整数比较）时**根本不问规划器**：
没有列可以问，硬编一个列去问会得到一份与这次执行无关的计划（那就是"报告句"）。
`ExecResult.choice is None` + `reason` 里那句中文就是这件事的读数。

## 选择性：本 Task **不估**（口径写在读数里）

`execute(..., selectivity=None)` 默认按 `1.0` 问规划器，含义是"**上界口径**：假定全都命中"，
**不是**"估出来等于 1"。Task 11/12 才把直方图与连接估计接上来。这个默认值对判据不承重：
本库的翻转点是 `s* = 8.61`（见 `planner` 的模块文档），`s = 1` 是索引最不利的一端，
而 `n_rows ≥ 3` 时索引仍然赢——所以"选索引"这件事不依赖任何未验证的估计。
`n_rows ≤ 2` 时全表扫真的更便宜（`crossover_rows(1.0) = 2.62`），那正是
`test_a_real_input_change_moves_the_fetch_action` 里 2 行 / 3 行那一对。

## 缺列不当 NULL（与 SQL 的三值逻辑刻意不一致，且**不静默**）

行段里的行可以只有一部分列（`put_row` 收部分字典）。若谓词引用了这一行没有的列，
本执行器**当场报错**，而不是 `row.get(col)` 交给 Python：

| 写法 | 缺列时的 Python 结果 | SQL 的结果 |
|---|---|---|
| `col = 0` | `None == 0` → 假 | NULL = 0 → unknown（行被排除） |
| `col != 0` | `None != 0` → **真** | unknown（行被排除） |
| `not (col = 0)` | **真**（行被留下） | unknown（行被排除） |
| `col in [1, 2]` | 假 | unknown |

四行里有两行**答案相反**，而四行都不报错——所以这里宁可报错。判据见
`test_a_row_missing_the_column_is_reported_instead_of_treated_as_null`
（它同时拿 oracle 证明"SQLite 那一侧确实是静默排除"）。
"""
from __future__ import annotations

import operator
from dataclasses import dataclass

from sentidb.identity import EntityKey
from sentidb.predicate import And, Between, Compare, Contains, InSet, Not, Or, _Base as _Node
from sentidb.predicate import _contains
from sentidb.relational import planner

#: 谓词语言的比较运算符 → Python 的判定。**键集必须与 `translate._OP` 逐字相同**
#: （那份表是运算符唯一的定义，`planner` 也是从它那里取 `_COMPARISON_OPS` 的）：
#: 抄一份不同步，就会出现"翻译器认的运算符执行器不认"（或反过来），而不报错。
#: 由 `test_the_operator_table_is_the_one_translate_defines` 钉住（两份对拍，不靠记性）。
_OPS = {"=": operator.eq, "==": operator.eq,
        "!=": operator.ne, "<>": operator.ne,
        "<": operator.lt, "<=": operator.le,
        ">": operator.gt, ">=": operator.ge}

#: `MultiModelStore` 的 kind（单数、主键列叫 `src_id`）→ `relational.schema` 的表名
#: （复数、主键各自命名）。**这是两个命名空间之间的桥，只有这一处**：
#: 规划器要按 `表.列` 去查索引声明（`schema.indexes_on`），而取数发生在 kind 那一侧。
#: 两边对不上的后果不是报错，是"规划器看不见库里真的有的索引"——实测 6 列，
#: 见 `test_the_two_index_declarations_differ_exactly_where_this_documents`。
RELATIONAL_TABLES: dict[str, str] = {
    "user": "users",
    "question": "questions",
    "answer": "answers",
    "article": "articles",
    "pin": "pins",
    # 评论（2026-11-17 补）：`schema.TABLES["comments"]` 从 2026-10-02 就有，
    # 装载器（`relational.loader.MM_SCHEMA` / `MM_ROW_TABLES`）也早就把 `comment`
    # 当成第六个 kind 在装 —— 只有这张桥漏了它，于是 `--where` 一进
    # `executor.execute` 就在 `_relational_table` 当场炸，而它给的是一句
    # "不在 RELATIONAL_TABLES 里"的实现细节。实测（`_scratch/demo5k/mm`）：
    # `mm-relational --kind comment --where 'like_count > 0'` ⇒ 退 1 + 那句话，
    # 而同一个库 `--kind comment`（不带条件）能正常出 716 行 —— 一个 kind
    # 能不能用条件取决于映射表里有没有它，这件事本身就不该是"用户猜"。
    # 列与索引是**逐一对应**的（`comments.comment_id` ↔ 段里的 `src_id`；
    # `idx_comments_answer` / `idx_comments_author` ↔ `MM_INDEXES["comment"]`），
    # 所以规划器问出来的索引声明与库里真建的索引一致。
    "comment": "comments",
}

#: `MultiModelStore` 的主键列名（`src_id`）→ `relational.schema` 里那张表的主键列名。
#: **身份在两个命名空间里有三个名字**（spec §3.3 的"一个实体一个身份"讲的是"同一个实体
#: 只有一套 id"，不是"只有一个列名"）：段里叫 `src_id`、SQLite 侧叫 `answer_id` 之类。
#: 不做这层映射的后果不是"少一个功能"：`answer.src_id > 1000` 会撞上
#: `schema.column_type("answers", "src_id")` 那句"表 answers 没有这一列：src_id"——
#: 一个**完全正当**的谓词换来一句让人以为列名写错了的报错。
#:
#: 注意它只影响"问规划器"这一侧：真的区间扫还是打在库里的 `src_id` 索引上。
#: 而规划器**看不见主键索引**（`relational/schema.INDEXES` 里没有主键——SQLite 的
#: 主键索引是隐式 rowid，而新库里主键索引是一棵真的 B+ 树），所以 `src_id` 的范围
#: 谓词会走全表扫：**结果一样、取数更多**，见
#: `test_the_two_index_declarations_differ_exactly_where_this_documents`。
PK_COLUMNS: dict[str, str] = {
    "user": "user_id",
    "question": "question_id",
    "answer": "answer_id",
    "article": "article_id",
    "pin": "pin_id",
    # 与 `RELATIONAL_TABLES` **同增同减**：只加一边的话，`comment.src_id = 3`
    # 会在 `_relational_column` 里撞 `KeyError`（那颗 KeyError 没有文案，
    # 出去就是一句 traceback）——`tests/test_executor.py` 的
    # `test_every_default_kind_maps_to_a_relational_table_with_the_same_columns`
    # 钉着"两张名单同集合"。
    "comment": "comment_id",
}

#: **主码等值快路径的行数门槛**（实测的翻转点，不是拍脑袋）。
#:
#: 一次 `get_row` 的固定成本（B+ 树一次下降 + 两道 O(1) 形状门 + 一次回表）与
#: "顺序扫一遍这张表"的成本比较，实测（本机 CPython 3.11、200 次取中位数）：
#:
#: | 行数 | `get_row` | `all_rows` | 扫/查 |
#: |---|---|---|---|
#: | 1 | 0.114 ms | 0.009 ms | 0.08× |
#: | 8 | 0.121 ms | 0.068 ms | 0.56× |
#: | 16 | 0.120 ms | 0.137 ms | 1.14× |
#: | 32 | 0.121 ms | 0.265 ms | 2.20× |
#: | 128 | 0.121 ms | 1.107 ms | 9.12× |
#:
#: ⇒ 翻转点 **≈14 行**（宽行 ≈600 B 与窄行两档都量了，14.0 ~ 16.1 行）。
#: 门槛取 **16**（略高于实测翻转点的上端）：**小表上不绕开规划器**，因为一趟扫几行
#: 本来就比一次主键查找便宜——这是性能取舍，不是语义取舍（两条路答案必须逐行相同，
#: 由 `tests/test_executor_pk.py` 的同源对拍钉着）。
#:
#: ⚠️ 这个门槛同时是**既有读数不变的来源**：`tests/test_join_exec.py` 的夹具是
#: 6 / 12 / 30 行，其中"第一步全表扫 6 行"与"12 行 user 逐键探测"两条断言在这一层
#: 钉着取数次数。16 让它们照旧走老路（答案不变，只是没走那条更省的路）。
#: 表一旦上量（真库 `user` 1139 行、`answer`/`question` 各 84 行），快路径就生效。
PRIMARY_LOOKUP_MIN_ROWS = 16

#: 认不出的节点类型：**两处兜底共用同一句**（`_children` 与 `_matches`）。
#: 它永远走不到——枚举用例会在往语言里加节点的那一天先红。兜底存在的理由是
#: "加了新节点类型时报错清晰"，枚举用例存在的理由是"报错之前就红"。
_UNKNOWN = ("这类谓词执行器还不认识：{name}"
            "（能执行的：and / or / not / 比较 / in）。"
            "`predicate` 里能构造的节点类型由 tests/test_executor.py 的枚举用例逐类钉着，"
            "它红了就说明这里缺了一条")

#: "没有可用索引区间"时那句共用的说明（`Or`/`Not`/`!=`/文本/非整数都用它起头）。
_NO_RANGE = ("没有可用的索引区间（根不是合取里的一条**非负整数**比较："
             "Or / Not 底下没有'对命中行必然为真'的一支，按某一支取候选会**静默少返回行**）")


class ExecResult(list):
    """执行结果：一个 `list`（可迭代出满足谓词的行），另带**这一次真的用了的**取数动作。

    为什么不是裸 `list`：与 `join.JoinResult` 同一条纪律——"用了哪条存取路径"必须是
    **这一次执行真的用了的**那一份。让调用方拿同样的参数再问一遍规划器，就有了两份真值，
    两份迟早不一致，而不一致的时候**什么都不会报错**。
    """

    def __init__(self, rows, *, action: str, choice, reason: str, row_reads: int,
                 table: str) -> None:
        super().__init__(rows)
        #: **真的发出去的取数动作**：`"index"`（`store.scan_index`）/
        #: `"scan"`（`store.all_rows`）/ `"pk"`（`store.get_row` —— 主码等值，
        #: 见 `_primary_key_equality`）。三个值都是"这一次真的做了的事"，不是推断出来的。
        self.action = action
        #: 规划器给的 `AccessPath`；**没问过规划器就是 `None`**（见模块文档"懒要的"）。
        #: 注意 `choice.index` 是**关系侧的索引名**（`idx_answers_voteup`），不是库里那棵
        #: B+ 树文件的名字（`idx-answer-voteup_count.btree`）——两份声明各有各的命名，
        #: 而取数走的是 kind 那一侧（`scan_index(kind, column, …)`）。
        self.choice = choice
        #: 为什么是这个动作（中文）。规划器给过的理由在 `choice.reason` 里，这里写的是
        #: **本模块**的判断（没问规划器／库没有那一列上的索引…）。
        self.reason = reason
        #: 这次执行花掉的取数次数（口径：`MultiModelStore` 的一次 `_row_at` 算一次）。
        #: 它是"索引真的比全表扫取数少"唯一的可观测形式。
        self.row_reads = row_reads
        #: 扫的是哪张表（`MultiModelStore` 的 kind）。
        self.table = table


@dataclass(frozen=True)
class _Pushdown:
    """一条**必要的**比较谓词：`列 op 值`，以及它能给出的索引区间。

    只有顶层合取里的一支比较能变成它（理由见模块文档）。`high is None` 是**无上界**。

    同一列的多支合取会先取**交集**（`_merged_pushdown`）：那时 `op` / `value` 不再对应
    某一个原始比较，而是合并区间的**下界**（`op=">="`、`value=low`）。规划器只用 `op`
    进 reason、**不拿它算代价**（`planner.plan_access` 的 docstring 原话），所以这里
    保留一个"下界运算符"是准确的描述，不是凑数。
    """

    column: str
    op: str
    value: object
    low: int
    high: int | None


# ---------------------------------------------------------------- 谓词树的形状

def _children(node):
    """这个节点的子树与它引用的字段——**全模块只有这一处**认识谓词语言的形状。

    返回 `(子树元组, 字段元组)`。认不出的类型当场报同一句中文（见 `_UNKNOWN`）。
    单独抽出来是为了：往语言里加一种节点时，"遍历"这件事不会在三个地方各自漏一处
    （漏一处的表现是**静默**少算一个字段 ⇒ 猜错表或不用索引）。
    """
    if isinstance(node, (And, Or)):
        return tuple(node.parts), ()
    if isinstance(node, Not):
        return (node.child,), ()
    if isinstance(node, Compare):
        return (), (node.field,)
    if isinstance(node, Between):
        # 区间节点是叶子，与 `Compare` 一样只引用一个字段——**必须**也登记在这里：
        # `_fields_of` 是全模块唯一的字段发现处，漏了它的表现是"猜错表"（`_table_of`
        # 认为谓词一个字段都没有 ⇒ 当场报错），而不是一个好看的空结果。
        return (), (node.field,)
    if isinstance(node, InSet):
        return (), (node.field,)
    if isinstance(node, Contains):
        # 字面检索（T-03）也是叶子、只引用一个字段：**必须**登记在这里，否则
        # `_fields_of` 看不见它 ⇒ `_table_of` 认为"谓词一个字段都没有"⇒ 猜错表。
        return (), (node.field,)
    raise ValueError(_UNKNOWN.format(name=type(node).__name__))


def _fields_of(node) -> list[str]:
    """谓词里引用到的字段（**出现序**，允许重复）。"""
    out: list[str] = []
    stack = [node]
    while stack:
        children, fields = _children(stack.pop())
        out.extend(fields)
        stack.extend(reversed(children))
    return out


def _split_field(field) -> tuple[str, str]:
    """`answer.voteup_count` → `("answer", "voteup_count")`。

    **裸列名在这里被拒**（与 `translate._split` 同一裁定）：单表时代 `voteup_count`
    归谁是显然的，进了多表就不是了——猜一个表等于把"这条查询查的是谁"变成隐式的。
    `execute(table=…)` 也**不救**裸列名：它只核对"扫的是不是谓词说的那张表"，
    而"哪张表的哪一列"必须是写出来的（补出来的前缀会在两处各补一次，迟早不一致）。
    """
    if not isinstance(field, str):
        raise ValueError(f"谓词里的字段名必须是字符串，收到 {type(field).__name__}：{field!r}")
    if field.count(".") != 1 or field.startswith(".") or field.endswith("."):
        raise ValueError(
            f"字段要写成 表.列（**一个点**，两侧都要有名字），收到 {field!r}——"
            f"多一个点会让'查的是哪张表的哪一列'变成猜的")
    table, column = field.split(".", 1)
    return table, column


def _table_of(node, table) -> str:
    """这次扫哪张表。`table=` 显式给的优先，但要与谓词里引用的表**一致**。

    全部字段都不带点（手搭的节点）时同样报错——理由见 `_split_field`。
    """
    referenced = []
    for field in _fields_of(node):
        name, _column = _split_field(field)
        if name not in referenced:
            referenced.append(name)
    if table is not None:
        if not isinstance(table, str) or not table:
            raise ValueError(
                f"table 必须是表名字符串（如 'answer'），收到 {type(table).__name__}：{table!r}")
        others = [name for name in referenced if name != table]
        if others:
            raise ValueError(
                f"谓词引用的是 {'、'.join(others)}，而这里指定扫 {table}——"
                f"两张表混在一处时'取数动作'就是猜的（多表查询在 Task 11 的连接执行器里）")
        return table
    if not referenced:
        raise ValueError(
            "谓词里一个字段都没有：本执行器靠字段里的 `表.列` 决定扫哪张表，"
            "猜一张表去扫会给出一个看起来像答案的东西")
    if len(referenced) > 1:
        raise ValueError(
            f"谓词引用了 {'、'.join(referenced)} ——本执行器一次只扫一张表"
            f"（多表连接在 Task 11 的 `join.execute_join` 里）。"
            f"把两张表混在一个谓词里，'候选集包含全部答案'这句话就没人能保证了")
    return referenced[0]


def _check_ops(node) -> None:
    """每个比较的运算符都必须是谓词语言认得的那几个（**当场**报错，中文）。

    不校验的后果不是"报错了"，是"这一支被当成永远为真/为假"——一个看起来合理的错答案。
    """
    for child in _walk(node):
        if isinstance(child, Compare) and child.op not in _OPS:
            raise ValueError(
                f"比较运算符不认识：{child.op!r}（可用：{', '.join(sorted(_OPS))}）——"
                f"`{child.field}` 上这一支没法判定")


def _walk(node):
    """深度优先遍历（**不递归**：谓词树深度上限 100，但这里没必要吃那个栈）。"""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        children, _fields = _children(current)
        stack.extend(reversed(children))


# ---------------------------------------------------------------- 下推与区间

def _bounds_of(op: str, value) -> tuple[int, int | None] | None:
    """`列 op 值` 能变成哪个**半开区间** `[low, high)`；变不出来返回 `None`。

    只有非负整数能变成区间，理由不是懒：

    * **文本**没有"后继"（`[v, v+1)` 里那个 `+1` 对字符串不存在），而 `<=` 的
      `high = v+1` 正是靠它——文本比较一律退回全表扫（答案一样，只是取数多）。
    * **负数**在索引里根本不合法（`_sort_key` 当场报错：保序编码只做了非负），
      所以负数字面量也退回全表扫，而不是把一个负数端点喂给存储层去炸。
    * **`!=` / `<>`** 不是区间（两个开区间之并，本执行器不做并集）——退回全表扫。

    `<` / `<=` 的下界取 `0`：`_sort_key` 拒收负数，所以索引里整数值的自然下界就是 0。
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    if op in ("=", "=="):
        return (value, value + 1)
    if op == ">":
        return (value + 1, None)
    if op == ">=":
        return (value, None)
    if op == "<":
        return (0, value)
    if op == "<=":
        return (0, value + 1)
    return None


def _pushdown_of_part(part) -> _Pushdown | None:
    """**一支**谓词能给出的索引区间（`Compare` 或 `Between`）；给不出返回 `None`。

    只有非负整数能变成区间（理由在 `_bounds_of`）。`Between` 的两端都要是**非负整数**
    才走索引：负数的保序编码没做（`_sort_key` 当场拒收），文本没有"后继"——
    两种情形一律退回全表扫（答案一样，只是取数多）。
    """
    if isinstance(part, Compare):
        bounds = _bounds_of(part.op, part.value)
        if bounds is None:
            return None
        _table, column = _split_field(part.field)
        return _Pushdown(column, part.op, part.value, bounds[0], bounds[1])
    if isinstance(part, Between):
        low, high = part.low, part.high
        if isinstance(low, bool) or not isinstance(low, int) or low < 0:
            return None
        if high is not None and (isinstance(high, bool) or not isinstance(high, int)
                                 or high < 0):
            return None
        _table, column = _split_field(part.field)
        return _Pushdown(column, ">=", low, low, high)
    return None


def _merged_pushdown(parts) -> _Pushdown | None:
    """顶层合取里**同一列**的多支区间取**交集**（`Between` 一支就是一个完整区间）。

    ## 为什么必须合并，而不是"挑一支"

    01 §2.6 的实测：同一个时间窗写成两个 `Compare` 的 `And`，按第一支取候选时
    `row_reads` 是 **58**，只换合取支顺序变成 **29**，而"一个完整区间"是 **3**。
    代价取决于**用户写谓词的顺序**在任何口径下都不能接受。合并之后：

    * 交集**与顺序无关**（`max(low)` / `min(high)` 都是可交换的）⇒ 三组排列同一个数；
    * 候选集是"合取里每一支都必须为真"的**精确**形式，不会少行（交集里每个值都满足每一支）；
    * 合并后的区间**不比任何单支更宽**，所以取数只会更少。

    ## 两处保守处理（都是"宁可多读，不许错"）

    1. **多个列都能给区间**（例如 `voteup > 100 and created_at > 5`）⇒ 返回 `None`，
       退回旧策略"取保序的第一支可用比较"。挑哪一列要估选择性，而本 Task 不估
       （见模块文档）；两条路答案一样，只是取数不同。
    2. **交集为空**（端点互相矛盾，例如 `col > 10 and col < 5`）⇒ 返回 `None`，退回单支。
       `scan_index` 会为反端点**当场报错**，而"互相矛盾的条件"是一个合法输入
       （答案为空），不是用法错误——不许把一个正常查询变成异常。

    `op` 那两格的口径：单支时保留**原来那个运算符**（规划器的 reason 逐字不变）；
    合并出来的是新区间，用 `>=` 当它的下界运算符（规划器只用 op 进 reason，不拿它算代价）。
    """
    found: dict[str, list[tuple[object, _Pushdown]]] = {}
    for part in parts:
        push = _pushdown_of_part(part)
        if push is None:
            continue
        found.setdefault(push.column, []).append((part, push))
    if len(found) != 1:
        return None
    _column, entries = next(iter(found.items()))
    if len(entries) == 1:
        part, push = entries[0]
        if isinstance(part, Between) and push.high is not None and push.low >= push.high:
            return None                       # 空区间：退回全表扫（见上一段第 2 条）
        return push
    low = max(push.low for _part, push in entries)
    bounds = [push.high for _part, push in entries if push.high is not None]
    high = min(bounds) if bounds else None
    if high is not None and low >= high:
        return None                           # 交集为空（见上一段第 2 条）
    return _Pushdown(_column, ">=", low, low, high)


def _pushdown_of(node) -> _Pushdown | None:
    """从谓词里挑一条**必要的**比较当地推条件（顶层合取的一支）。

    为什么是"顶层合取的一支"：合取里每一支对**任何命中的行**都必须为真，所以按它取候选
    不会少行（`_matches` 再逐行判定）。`Or`/`Not` 底下没有这种保证——按其中一支取候选
    是**静默少返回行**，那是本模块最不能出的错。

    多条都能用区间时挑**保序的第一条**，而不是"最好的那条"：挑最好要估选择性，
    而本 Task 不估（见模块文档）。挑哪一条是多路径选择的活，在 Task 12 的范围里。

    ⚠️ 同一列上的多支先取**交集**（`_merged_pushdown`）：这是"改坏了哪一行会红"的
    现场——把这一句去掉、只按第一条取候选，答案**照样对**（`_keep` 会过滤），
    但 `row_reads` 随合取支顺序在 58/29 之间跳（01 §2.6）。判据断的正是那个数。
    """
    parts = node.parts if isinstance(node, And) else (node,)
    merged = _merged_pushdown(parts)
    if merged is not None:
        return merged
    for part in parts:
        if not isinstance(part, Compare):
            continue
        bounds = _bounds_of(part.op, part.value)
        if bounds is None:
            continue
        _table, column = _split_field(part.field)
        return _Pushdown(column, part.op, part.value, bounds[0], bounds[1])
    return None


# ---------------------------------------------------------------- 判定

def _value_of(row: dict, field: str):
    """从一行里取这一列的值。**缺列当场报错**（不静默当 NULL，理由见模块文档）。"""
    _table, column = _split_field(field)
    if column not in row:
        raise ValueError(
            f"这一行里没有 {field} 这一列（这一行有：{', '.join(sorted(row)) or '（空行）'}）。"
            f"本执行器**不把缺列当 NULL**：SQL 的三值逻辑下 `NOT (NULL = 0)` 是 unknown"
            f"（行被排除），而 Python 的 `not (None == 0)` 是 True（行被留下）——"
            f"两边都不报错，答案却相反，所以这里当场报错")
    return row[column]


def _matches(row: dict, node) -> bool:
    """在一行上求值。**取数路径与这里必须分开**（模块文档第一节）。

    递归下降：谓词树的深度上限是 `predicate._MAX_NESTING_DEPTH`（100），
    `parse` 保证用户输入造不出更深的树。
    """
    if isinstance(node, And):
        return all(_matches(row, part) for part in node.parts)
    if isinstance(node, Or):
        return any(_matches(row, part) for part in node.parts)
    if isinstance(node, Not):
        return not _matches(row, node.child)
    if isinstance(node, Compare):
        left = _value_of(row, node.field)
        if node.op in ("=", "==", "!=", "<>"):
            # 相等判断走**带 `str()` 后备**的那一份（`predicate._loose_eq`）：
            # 制品的行是不带类型的 JSON（`src_id` 存成 `"1000"`），用户写
            # `src_id in [1000, 1002]` 会**静默 0 行**——那是最坏的失败方式。
            # 库上那条路不受影响：数字列配引号字面量在编译期就退 3 了
            # （`cli._check_literal_family`），走不到这里。
            from sentidb import predicate as predicate_module

            hit = predicate_module._loose_eq(left, node.value)
            return hit if node.op in ("=", "==") else not hit
        try:
            return _OPS[node.op](left, node.value)
        except TypeError as exc:
            # 谓词语言对 `表.列` 的**字面量类型不做校验**（类型契约在 `relational/schema`
            # 那一侧，而 `predicate._coerce_literal` 查不到就原样放行），所以
            # `answer.voteup_count > '正文'` 是**解析得出来**的。不接住的话用户看到的是
            # Python 的英文 `'>' not supported between instances of 'int' and 'str'`——
            # 那正是本项目当缺陷处理的那一类"用户输入换来的 traceback"。
            raise ValueError(
                f"{node.field} 上的比较做不了：这一行里是 {type(left).__name__}（{left!r}），"
                f"而谓词里的字面量是 {type(node.value).__name__}（{node.value!r}）。"
                f"`表.列` 的字面量类型契约在 `relational/schema` 那一侧，"
                f"本执行器不做隐式转换（静默转换会给出一个看不出错的错答案）") from exc
    if isinstance(node, Between):
        # 判定口径与 `scan_index(low, high)` **逐字相同**：左闭右开、`high is None` 无上界。
        left = _value_of(row, node.field)
        try:
            if node.high is None:
                return left >= node.low
            return node.low <= left < node.high
        except TypeError as exc:
            bounds = repr(node.low) if node.high is None else \
                f"{node.low!r} 与 {node.high!r}"
            raise ValueError(
                f"{node.field} 上的区间比较做不了：这一行里是 {type(left).__name__}"
                f"（{left!r}），而区间端点是 {type(node.low).__name__}（{bounds}）。"
                f"本执行器不做隐式转换（静默转换会给出一个看不出错的错答案）") from exc
    if isinstance(node, InSet):
        # 逐值宽松相等（同一个 `_loose_eq`）：集合的字面量与行的类型可能对不上，
        # 而"静默 0 行"比"退 3"危险——制品的行是 JSON，弱类型是它的本质。
        from sentidb import predicate as predicate_module

        value = _value_of(row, node.field)
        hit = any(predicate_module._loose_eq(value, candidate)
                  for candidate in node.values)
        return (not hit) if node.negated else hit
    if isinstance(node, Contains):
        # 与 `predicate._contains` 同一份语义（子串、大小写不敏感）：两处各写一套的话，
        # "同一条 --where 在扫描路与 SQL 路上筛出不同的行"是必然。
        return _contains(_value_of(row, node.field), node.text)
    raise ValueError(_UNKNOWN.format(name=type(node).__name__))


# ---------------------------------------------------------------- 执行

def _check_selectivity(selectivity) -> float:
    """选择性：`None` 是"上界口径"的 1.0（**不是**"估出来等于 1"，见模块文档）。"""
    if selectivity is None:
        return 1.0
    if isinstance(selectivity, bool) or not isinstance(selectivity, (int, float)):
        raise ValueError(
            f"selectivity 必须落在 [0, 1] 的数，收到 {type(selectivity).__name__}："
            f"{selectivity!r}——它是一个比例，不是'要几条'")
    if not 0.0 <= float(selectivity) <= 1.0:
        raise ValueError(f"selectivity 必须落在 [0, 1]，收到 {selectivity!r}")
    return float(selectivity)


def _relational_table(kind: str) -> str:
    """kind → `relational.schema` 的表名。**没有映射就当场报错**（不猜一张表）。

    ⚠️ 这句文案是**给人看的**，不是给读代码的人看的：它原来写的是"规划器因此没法
    查它身上有没有索引…自定义 schema 的 kind 要先在 `executor.RELATIONAL_TABLES`
    里登记"，那是实现细节——用户拿到的信息只有"我这条命令不行"，而他能做的两件事
    （去掉条件 / 换 `mm-agg`）一个字都没提。
    """
    try:
        return RELATIONAL_TABLES[kind]
    except KeyError:
        raise ValueError(
            f"`{kind}` 没有登记关系表，所以它身上的 `--where` / `--since` 用不了"
            f"（条件要按 `表.列` 下推，而没有表就没有列可查）。**能用条件的是：**"
            f"{' / '.join(RELATIONAL_TABLES)}——`identity._Kind` 那七个名字里，"
            f"只有 `follow` 是边、没有关系投影（spec §3.2）。\n"
            f"下一步三选一：① 不带条件查（`mm-relational --kind {kind} --limit N`，"
            f"全表扫）；② 用 `mm-agg --kind {kind} --where …`（它的条件在内存里逐行判，"
            f"不需要关系表）；③ 如果这个 kind 本来就该有表（`relational/schema.py` 里有、"
            f"只是这里漏登记），那要改的是 `executor.RELATIONAL_TABLES` / `PK_COLUMNS`"
            f"——`tests/test_executor.py` 有一条用例钉着两张名单同集合"
        ) from None


def _relational_column(kind: str, column: str) -> str:
    """库里那一列 → `relational.schema` 里那一列的名字（只有主键是两个名字）。"""
    return column if column != "src_id" else PK_COLUMNS[kind]


def _primary_key_equality(node, kind: str):
    """顶层合取里 `kind.src_id = 常量` 的那一支的常量；没有返回 `None`。

    ## 为什么主码等值值得一条专用快路径

    01 §2.5 的实测：`answer ⋈ user` 走 `executor.execute`（`user.src_id = k`）时，
    规划器**看不见主键索引**（那是隐式 rowid 的语义；本仓的 `PK_COLUMNS` 映射只喂给
    规划器查二级索引声明），于是每次探测都退化成**全表扫** ⇒ `fetches['user'] = 9112`
    （8 个作者 × 1139 行）、**201.10 ms**。而同一件事手工做是 8 次 `get_row`（1.45 ms）。

    缺的不是一个索引，是"主码等值"这条路径**根本没有被走**。所以这里给它一条专门的
    取数动作：`store.get_row(EntityKey(kind, 常量))` —— 只读行号、只解析命中那一行。

    ## 边界（写清，因为它是"候选集允许宽、绝不允许窄"的一个例外）

    * **只看顶层合取**：`Or`/`Not` 底下按一支取候选会静默少行，这里同样不碰；
    * **常量只收非空 `str` 与非负 `int`**（身份就这两种空间；`bool` 单独挡——
      它是 `int` 的子类）：别的类型退回原路径，该报的错由 `_matches` 照常报；
    * **同一身份有多行同时可见**（只可能来自损坏）时 `get_row` 取最新那一行，
      而全表扫会返回每一行——这与 `read_at(…).all_rows` 的 docstring 里那条边界同源，
      是**损坏状态下**的已知差异，不是正常路径上的语义变化。
    """
    # 局部变量不叫 `parts`：`_pushdown_of` 里那句
    # `parts = node.parts if isinstance(node, And) else (node,)` 是变异脚本的逐字锚点
    # （`mutation_line5_task10_executor.py` 的 A_PUSHDOWN），两处同形会让它匹配 2 次。
    branches = node.parts if isinstance(node, And) else (node,)
    for part in branches:
        if not isinstance(part, Compare) or part.op not in ("=", "=="):
            continue
        table, column = _split_field(part.field)
        if table != kind or column != "src_id":
            continue
        value = part.value
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value >= 0:
            return value
        if isinstance(value, str) and value:
            return value
    return None


def execute(store, node, *, table: str | None = None, selectivity=None) -> ExecResult:
    """执行一个谓词，返回满足的行（`ExecResult`，`list` 的子类）。

    参数：

    * `store`：`MultiModelStore`（本执行器的取数动作有三个：`scan_index` / `all_rows` /
      `get_row`——最后那个只服务"主码等值"，见 `_primary_key_equality`）。
    * `node`：`predicate.parse(...)` 的产物（或手搭的同形状节点）。
    * `table`：显式声明扫的是哪个 kind。**它只起核对作用**：谓词里的字段永远要写
      `表.列`（与 `translate._split` 同一裁定），裸列名给不给 `table` 都不收——
      "哪张表的哪一列"必须是写出来的，不是补出来的。给了 `table` 就要与谓词一致。
    * `selectivity`：给规划器的选择性，默认 `1.0`（**上界口径**，见模块文档）。

    **取数动作的决定**（每一档都有一句中文理由，落在 `ExecResult.reason` 里）：

    1. 表是空的（0 行）⇒ 全表扫，**不惊动规划器**（`plan_access` 的契约要求 `n_rows ≥ 1`）
    2. 谓词里没有可用的索引区间 ⇒ 全表扫，不问规划器（没有列可以问，见模块文档）
    3. 顶层合取里有 `kind.src_id = 常量` ⇒ **主码直接定位**（`get_row`）
    4. 否则问 `planner.plan_access`，并按它的结论取数
       （`index` ⇒ `scan_index`；`scan` ⇒ `all_rows`）
    """
    if store is None:
        raise ValueError("execute 的 store 不能是 None（没有库就没有取数动作）")
    if node is None:
        raise ValueError("execute 的谓词不能是 None（要'无条件'就别调这个入口）")
    if not isinstance(node, _Node):
        raise ValueError(
            f"execute 的谓词必须是谓词节点（`predicate.parse` 的产物），"
            f"收到 {type(node).__name__}：{node!r}")
    wanted = _check_selectivity(selectivity)
    kind = _table_of(node, table)
    _check_ops(node)
    relational = _relational_table(kind)
    n_rows = store.rows_in(kind)
    before = store.row_reads

    if n_rows == 0:
        # `plan_access` 的契约要求 n_rows ≥ 1（0 行时两条路的代价没有意义），
        # 而"空表"是一个正常状态：直接全表扫出空结果，别把 `n_rows` 顶成 1 去骗规划器。
        return ExecResult([], action="scan", choice=None, table=kind,
                          row_reads=store.row_reads - before,
                          reason=f"全表扫：{kind} 是空表（0 行）——规划器的契约要求 n_rows ≥ 1，"
                                 f"而两条路在 0 行上的代价没有意义")

    # **主码等值快路径**（01 §6.1 的第 ② 条）：`kind.src_id = 常量` ⇒ 直接 `get_row`。
    #
    # 位置很关键，三件事都靠它：
    # * 放在**空表判定之后**：空表仍走上面那条（它的读数与文案是一条既有判据）；
    # * 放在 `_pushdown_of` **之前**：hex 身份（`user.src_id` 是 32 位 hex）的字面量
    #   给不出整数区间 ⇒ `_pushdown_of` 返回 None ⇒ 旧代码会直接进"没有可用区间"的
    #   全表扫分支。而 hex 主码恰恰是 `answer⋈user` 那个 9112 行现场的**唯一**形态
    #   （把快路径放在那之后，它对真实数据一行都不生效——实测过）。
    # * 表小于实测翻转点（`PRIMARY_LOOKUP_MIN_ROWS`）时**照旧走规划器**：小表上一趟扫
    #   比一次主键查找便宜。
    primary = _primary_key_equality(node, kind)
    if primary is not None and n_rows >= PRIMARY_LOOKUP_MIN_ROWS:
        row = store.get_row(EntityKey(kind, primary))
        candidates = [] if row is None else [row]
        return ExecResult(_keep(candidates, node), action="pk", choice=None,
                          table=kind, row_reads=store.row_reads - before,
                          reason=f"主码等值：{kind}.src_id = {primary!r} ⇒ 直接按主键取行"
                                 f"（只解析命中那一行，不扫表；表 {n_rows} 行 ≥ 门槛 "
                                 f"{PRIMARY_LOOKUP_MIN_ROWS}）")

    push = _pushdown_of(node)
    if push is None:
        rows = [row for _key, row in store.all_rows(kind)]
        return ExecResult(_keep(rows, node), action="scan", choice=None,
                          table=kind, row_reads=store.row_reads - before,
                          reason=f"全表扫：{_NO_RANGE}")

    choice = planner.plan_access(relational, _relational_column(kind, push.column),
                                 push.op, selectivity=wanted, n_rows=n_rows)
    declared = store.indexed_columns(kind)
    if choice.kind == "index" and push.column not in declared:
        raise ValueError(
            f"规划器说 `{relational}.{_relational_column(kind, push.column)}` 上有索引"
            f"（{choice.index}），而 `MultiModelStore` 没给 {kind}.{push.column} 声明索引"
            f"（声明了的：{', '.join(declared) or '一个都没有'}）——"
            f"**两份索引声明不一致**：规划器读的是 `relational/schema.INDEXES`，"
            f"取数发生在 `MultiModelStore`（它按 `DEFAULT_INDEXES` 建索引）。"
            f"这里当场报错而不是静默退回全表扫：静默退回会让'规划器的选择被照做了'"
            f"这句话变成假的")
    if choice.kind == "index":
        rows = [row for _key, row in
                store.scan_index(kind, push.column, push.low, push.high)]
        reason = (f"索引扫 {kind}.{push.column} ∈ ["
                  f"{push.low}, {'∞' if push.high is None else push.high})："
                  f"候选集来自索引，判定仍逐行做")
    else:
        rows = [row for _key, row in store.all_rows(kind)]
        reason = ("全表扫：规划器按代价选了全表扫"
                  "（本库上翻转点 s* = 8.61 > 1，只有 n_rows ≤ 2 时它才会翻过来）")
    return ExecResult(_keep(rows, node), action=choice.kind, choice=choice,
                      reason=reason, table=kind, row_reads=store.row_reads - before)


def _keep(rows, node) -> list[dict]:
    """候选集 → 答案：**逐行判定只在这里**。"""
    return [row for row in rows if _matches(row, node)]
