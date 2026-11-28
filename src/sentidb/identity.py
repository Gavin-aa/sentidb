"""一套身份：一个实体一个名字，名字来自源数据。

## 这条裁定改掉的根本是什么

现在向量侧的身份是**段内行号**（`doc_id` 由 `count()` 分配）——它必须先于内容存在，
因为定长行要按行号落盘。**乙里它反过来**：身份由源数据给定，**存储迁就身份**。

`.ids` 那张表继续存在（段内行号 → 身份），但身份的含义从"第几个进库的"变成
"这是哪个实体"。**这是整个方案里唯一不可回避的改造**（spec §3.3）。

## 三条不能违反的

1. **id 原样保留，不做数值加工。** 回答 id 是 19 位数字（实测
   `2077887321098265864`），**超出 float 的精度**——`int(float(id))` 落回来差 8，
   任何经过浮点的转换都会静默改掉它。用户的 id 是 32 位 hex，**不能当数字解析**。
2. **边的身份是复合键，不是行号。** 行号会随 compaction 重写而变，而身份必须跨重写
   稳定（spec §3.2）。
3. **不认识的 kind 当场报错**，不兜底——兜底会让"拼错类型"变成"静默查错实体"。

## 计划原文的三处缺陷（G104，已就地改正）

1. **计划按"值的形状"定 id 空间**（`isinstance(src_id, str) and src_id.isdigit()`
   ⇒ 转 int）。那是错的：id 空间是**按 kind 声明**的——源数据的关系模式写着
   `users.user_id` 是 `CHAR(32)`、其余主键是 `BIGINT`（schema 决定 1，作者原话
   "**不要为了『好看』统一成一种**"）。按形状定的后果：一个**全数字的 32 位 hex 用户
   id**（`"0"*32` 是合法的 CHAR(32)）会被静默变成整数 `0`，于是同一个实体有了两个
   身份——而两边都不报错。现在按 kind 定：**一张 `_ID_SPACE` 注册表**（`user` → hex、
    其余 → bigint、`follow` → composite），查不到就当场报错，不许兜底成数字型。
2. **计划的 `__post_init__` 只校验、不归一**，于是
   `EntityKey("answer", "1000") != EntityKey("answer", 1000)`：同一张关系表里会同时
   存在两条"同一个实体"的行，而按主键查只命中其中一条。裁定：`__post_init__` 与
   `normalize()` 走**同一个归一路径**——**身份是 `(kind, id)` 的函数，与从哪个入口
   进来无关**。这是"一套身份"这句话的全部内容。
3. **计划的复合分支写的是 `pair = tuple(src_id)`**。字符串是序列，于是
   `normalize("follow", "ab")` 会**静默**得到 `("a", "b")`——凭空造出一条边；整数则
   抛 `TypeError`（不是"当场报错"）。裁定：复合键只接受**恰好两个元素的
   `tuple`/`list`**，字符串、集合、字典、生成器一律拒（集合没有方向：`(A→B)` 与
   `(B→A)` 是两条边，而 `{A,B} == {B,A}`），两个端点各自还要过一遍 user 的 id 空间。

## hex 大小写：原样保留

源数据里 3690 个 `user_id` 全是小写（实测 `user_id GLOB '*[^0-9a-f]*'` 命中 0 条），
所以"原样保留"与"转小写"在真数据上**观测不到差别**。裁定取**更简单的那条**：
一个字节都不动（"原样保留"是第 1 条的字面意思），不引入一处看不见的加工。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class _Kind(str, Enum):
    """七种实体（spec §3.2 + 2026-10-02 加的 `comment`）。混入 `str` 是为了**盘上存的就是它本身**。

    ⚠️ 这句原来写的是"**六种**" ✗ —— 加 `comment` 时当场名不副实 ✓。
    与 `test_the_six_kinds_are_registered` / `test_the_seven_tables_are_declared` 是
    **同一个毛病**：**别把会变的数写进名字/判据句里** ✓（数留在断言里 ✓）。
    """

    USER = "user"
    QUESTION = "question"
    ANSWER = "answer"
    ARTICLE = "article"
    PIN = "pin"
    FOLLOW = "follow"
    #: 评论（2026-10-02 加）。数据来自爬虫的 `answer_comments` 任务
    #: （`comment_v5/answers/{aid}/root_comment` ✓、逐条落盘成
    #: `<回答id>__answer_comments_p<页>.json` ✓）。
    #:
    #: **它为什么够格当一种实体**（而不是"回答的一个附属字段"）：
    #: 它有**自己的身份**（`comment_id` ✓）—— 一条评论可以被引用、被单独查询、
    #: 它的作者与回答的作者**可以不是同一个人** ✓（这是"谁参与了这条回答"的信息，
    #: 藏在回答行里表达不出来 ✗）。它也有**自己的文本**（`body_text` ⇒ 可向量化 ✓）。
    COMMENT = "comment"


def _available() -> str:
    """错误信息里那句"可用：…"——**报错的人读的正是这一句**。"""
    return ", ".join(kind.value for kind in _Kind)



# id 空间**按 kind 声明**，不按值的形状推断（源数据的关系模式，见模块文档第 1 条）。
#: 每种实体的 id 空间，取值只有 `"bigint"` / `"hex"` / `"composite"` 三种。
#: **这是注册表，不是推断**——漏声明一个 kind 的后果不是报错，而是静默按 `"bigint"` 处理，
#: 那正是"全数字的 hex 用户 id 被变成整数"那条缺陷的翻版。所以走 `_space_of()` 查，
#: 查不到当场报错。
_ID_SPACE: dict[_Kind, str] = {
    _Kind.USER: "hex",              # CHAR(32)：32 位 hex 串，**原样保留**
    _Kind.QUESTION: "bigint",
    _Kind.ANSWER: "bigint",
    _Kind.ARTICLE: "bigint",
    _Kind.PIN: "bigint",
    _Kind.FOLLOW: "composite",      # (follower_id, followee_id)：两个 user_id
    _Kind.COMMENT: "bigint",        # 2026-10-02 加：与 answer/article/pin 同一种数字 id
}

#: 哪些 kind 可向量化（决定它有没有向量投影，见 spec §5.1 与 §6 的 I-MODEL）。
#: `comment` 在里面 ✓ —— 评论有正文（`body_text` ✓），而"这条评论在说什么"正是
#: 混合查询会想按语义找的东西 ✓。
VECTORIZABLE = frozenset({_Kind.QUESTION, _Kind.ANSWER, _Kind.ARTICLE, _Kind.PIN,
                          _Kind.COMMENT})
#: 哪些 kind 有关系形态（决定它有没有关系投影，spec §5.2）。
#: `follow` **不在**里面：`follows` 表只有两个 user_id，它只有图的投影。
#: `comment` 在里面 ✓ —— 它是一行（`comment_id / answer_id / author_id / body_text / …` ✓）。
HAS_ROW = frozenset({_Kind.USER, _Kind.QUESTION, _Kind.ANSWER, _Kind.ARTICLE,
                     _Kind.PIN, _Kind.COMMENT})

#: `EntityKey.__post_init__` 热路径的快查表（**镜像** `_Kind`，模块加载时建）。
#:
#: 为什么要有它：`EntityKey` 在一次 `mm-verify` 里被构造 **58 万次**、一次 `mm-profile`
#: 里 **39 万次**，而每一份的 `_coerce_kind()` 都要付一次 `Enum.__call__`（实测 1.8 μs/次）；
#: 一次字典查找（约 0.05 μs）能替掉它。**只有入参已经是规范形态才走快路**，其余一律原路
#: 照走、报错一字不改。
#:
#: ⚠️ **id 空间必须在热路径上现查 `_ID_SPACE`，不能像这张表一样快照下来**：
#: `tests/test_identity.py::test_a_kind_the_registry_does_not_cover_is_refused_not_defaulted`
#: 用 monkeypatch 换掉 `_ID_SPACE` 来造"漏声明 / 空间名写错"这两种漂移——快照会让那条
#: 判据变成恒真（我第一版就是这么写坏的，测试当场报 DID NOT RAISE）。
_KIND_BY_NAME: dict[str, "_Kind"] = {kind.value: kind for kind in _Kind}


def _coerce_kind(kind) -> _Kind:
    """把字符串或枚举统一成 `_Kind`，不认识的**当场报错**。

    `None` 单独判（仓库规矩：`is not None` 先于类型校验）：`_Kind(None)` 报的是
    "None is not a valid _Kind"，那句话里既没有"实体"也没有"可用"。
    """
    if isinstance(kind, _Kind):
        return kind
    if kind is None:
        raise ValueError(f"实体类型不能是 None；可用：{_available()}")
    try:
        return _Kind(kind)
    except ValueError:
        raise ValueError(f"没有这种实体：{kind!r}；可用：{_available()}") from None


def _space_of(resolved: _Kind) -> str:
    """这个 kind 的 id 空间。**注册表里没有它 ⇒ 当场报错**，不兜底成数字型。

    兜底会怎样：以后加了一种 kind 却忘了在 `_ID_SPACE` 里声明，它的 id 就**静默**按
    BIGINT 处理——而"静默按数字处理"正是 G104 第 1 条那条缺陷的翻版。
    """
    try:
        return _ID_SPACE[resolved]
    except KeyError:
        raise ValueError(
            f"{resolved.value} 没有声明 id 空间——`identity._ID_SPACE` 漏了它；"
            f"已声明：{', '.join(kind.value for kind in _ID_SPACE)}") from None


def _coerce_src_id(resolved: _Kind, src_id, *, where: str):
    """把外部来的 id 归一成**源数据里的那种形态**：数字型 → `int`，hex 型 → `str`。

    三种 id 空间各走一条路（见 `_ID_SPACE`）。**两个入口（`normalize()` 与
    `EntityKey(...)`）共用这一个函数**——分成两份的话，同一个 `(kind, id)` 会因入口
    不同而得到两个键（见模块文档第 2 条）。
    """
    if src_id is None:
        raise ValueError(f"{where} 不能是 None（None 不是一个 id）")
    space = _space_of(resolved)

    if space == "composite":
        # 只认"恰好两个元素的 tuple/list"。**字符串是序列**——`tuple("ab")` 会把它拆成
        # ('a','b')，静默造出一条不存在的边；集合/字典不表达方向（(A→B) 与 (B→A)
        # 是两条不同的边，而 `{A,B} == {B,A}`），生成器用第二次就没了。
        if not isinstance(src_id, (tuple, list)):
            raise ValueError(
                f"{where} 是复合键，必须是恰好两个元素的 tuple/list，"
                f"收到 {type(src_id).__name__}：{src_id!r}")
        if len(src_id) != 2:
            raise ValueError(
                f"{where} 必须是二元组（follower_id, followee_id），"
                f"收到 {len(src_id)} 个元素：{src_id!r}")
        return (_coerce_src_id(_Kind.USER, src_id[0], where=f"{where} 的第一个元素"),
                _coerce_src_id(_Kind.USER, src_id[1], where=f"{where} 的第二个元素"))

    if space == "hex":
        if not isinstance(src_id, str):
            raise ValueError(
                f"{where} 在源数据里是 CHAR(32) 的 hex 串，只能是 str，"
                f"收到 {type(src_id).__name__}：{src_id!r}")
        if not src_id:
            raise ValueError(f"{where} 不能是空串（源数据里没有这一行）")
        return src_id

    if space != "bigint":                       # 注册表里写了一个不认识的空间名
        raise ValueError(
            f"{where} 的 id 空间 {space!r} 不认识（`identity._ID_SPACE` 只认 "
            f"hex / bigint / composite）")

    # 数字型 kind：源数据里是 BIGINT。**只接受 int 与纯数字串。**
    if isinstance(src_id, bool):
        raise ValueError(f"{where} 不能是 True/False（它不是一个 id）")
    if isinstance(src_id, int):
        return src_id
    if isinstance(src_id, str) and src_id.isascii() and src_id.isdigit():
        return int(src_id)
    # 注意这里**不写 `try: int(src_id)`**：`int()` 会笑纳 "1_000"、"+1000"、" 1000"
    # 和全角 "１２３"，它们都不是源数据里的 id；而 `float` 更要挡在门外——它进来
    # 就说明这个 id 已经被加工过了（19 位数字超出 float 精度，落回来差 8）。
    raise ValueError(
        f"{where} 在源数据里是 BIGINT，只能是 int 或纯数字串，"
        f"收到 {type(src_id).__name__}：{src_id!r}")


@dataclass(frozen=True, order=True)
class EntityKey:
    """一个实体的名字。**不可变、可哈希、可排序**（要当 B+ 树的键）。

    `kind` 与 `src_id` 都在 `__post_init__` 里**归一**（不只是校验）：同一个
    `(kind, id)` 必须给出同一个身份，不管调用方走的是 `normalize()` 还是直接构造
    `EntityKey(...)`。只校验不归一的后果见模块文档第 2 条。
    """

    kind: str
    src_id: object          # 单值 kind 是 int/str；复合 kind 是 tuple[str, str]

    #: **七种** kind 的枚举（`{k.value for k in EntityKey.KIND}` 就是那七个名字，
    #: 含只有图投影的 `follow`）。其中**六个有行形态**（`HAS_ROW`，`follow` 不在里面），
    #: **五个可向量化**（`VECTORIZABLE`，`user` 与 `follow` 都不在）。三个数别混用：
    #: 说"六类实体"时指的是行形态那六类。
    KIND = _Kind

    def __post_init__(self) -> None:
        """归一 `kind` 与 `src_id`（不只是校验）。

        ## 快路（`_KIND_BY_NAME`）挡的是"重复付枚举税"

        入参**已经是规范形态**时（`kind` 是那七个字符串之一、`src_id` 按该 kind 的 id
        空间已经是 `int` 或非空 `str`），两个字段都不需要改 ⇒ 直接返回：

        * 值不变 ⇒ `object.__setattr__` 那两次也不必做（`dataclass.__init__` 已经设过了）；
        * 校验没有少做：快路只接"`type(kind) is str` 且 `type(src_id)` 正好是该空间的
          规范类型"这一种情况，`bool`（`type(True) is bool`）、`float`、`None`、
          `str` 里的空串、复合 kind 全部落回下面那条原路，报错与原来**逐字相同**；
        * id 空间**现查** `_ID_SPACE`（不快照）：快照会让
          `test_a_kind_the_registry_does_not_cover_is_refused_not_defaulted` 那条
          monkeypatch 判据变成恒真。

        实测收益：`mm-verify` 一次 58 万次构造、`mm-profile` 一次 39 万次，单次从
        2.03 μs 降到 0.54 μs（数字串 2.08 → 1.14）。
        """
        kind, src_id = self.kind, self.src_id
        if type(kind) is str:                      # `_Kind` 成员走原路：要落成字符串
            resolved = _KIND_BY_NAME.get(kind)
            if resolved is not None:
                space = _ID_SPACE.get(resolved)    # **必须现查**（见 docstring 最后一条）
                if space == "hex":
                    if type(src_id) is str and src_id:
                        return                     # 已经是规范形态
                elif space == "bigint":
                    if type(src_id) is int:        # `True/False` 的类型是 bool ⇒ 落回原路
                        return
                    # 纯数字串按 BIGINT 归一成 int —— 与 `_coerce_src_id` 那两行同一个判据
                    # （`isascii()` 不能省：`"１２３".isdigit()` 也是 True，而全角数字不是 id）。
                    if type(src_id) is str and src_id.isascii() and src_id.isdigit():
                        object.__setattr__(self, "src_id", int(src_id))
                        return
        resolved = _coerce_kind(kind)
        # 存字符串：盘上是什么就存什么（段表 JSON / Task 5 的 `_pk` / 字典的键都是
        # 字符串；存枚举成员在别处可能观测不到差别，但这里的断言能观测到）。
        object.__setattr__(self, "kind", resolved.value)
        object.__setattr__(
            self, "src_id",
            _coerce_src_id(resolved, src_id, where=f"{resolved.value} 的 src_id"))

    @property
    def is_composite(self) -> bool:
        """这个 kind 的身份是不是复合键（目前只有 `follow`）。**只查注册表**。"""
        return _ID_SPACE.get(_Kind(self.kind)) == "composite"

    @property
    def has_vector(self) -> bool:
        """它该不该有向量投影（`false` 的 kind 缺向量**不是**不变量缺口）。"""
        return _Kind(self.kind) in VECTORIZABLE

    @property
    def has_row(self) -> bool:
        """它该不该有关系投影。"""
        return _Kind(self.kind) in HAS_ROW

    def as_tuple(self) -> tuple[str, str]:
        """给 B+ 树当键用的**全序**形式：先比 kind 字符串，再比 id 的字符串形式。

        **为什么树的键不用 `dataclass(order=True)` 那个自然序**：树的键要真的落进结点页
        （Task 3："键是短字符串元组"），而范围查询的端点是由 `str(值)` 拼出来的
        （Task 5 的 `_sort_key`）——两处必须是**同一个序**，否则端点会落在树的另一边，
        表现为"范围查询少几行"而**不报错**。

        代价是数字 id 按**字典序**而非数值序（`"10" < "100" < "9"`），但索引只需要一个
        全序，不需要数值序。
        """
        return (self.kind, str(self.src_id))


def normalize(kind, src_id) -> EntityKey:
    """把外部来的 (kind, id) 归一成 `EntityKey`。**写入口一律走它。**

    它和直接构造 `EntityKey(...)` **走同一条归一路径**（`__post_init__`），所以两者
    对同一个 `(kind, id)` 给出的键一定相等——这条不是巧合，是判据。
    """
    return EntityKey(_coerce_kind(kind).value, src_id)
