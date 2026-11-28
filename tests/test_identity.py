"""一套身份。**这是整个方案里唯一不可回避的改造**（spec §3.3）。

## 这一份用例在量什么

现在向量侧的身份是"段内行号"（`doc_id` 由 `count()` 分配）。乙里身份来自源数据，
**存储迁就身份**。所以这一份用例量的是三件**行为**，不是"模块存在"：

1. **id 原样保留**——回答 id 是 19 位数字（实测），用户 id 是 32 位 hex。
2. **边的身份是复合键**，不是行号；两个端点有方向。
3. **不认识的 kind 当场报错**，且 `(kind, id)` 只有一个身份（与入口无关）。

## 实测值的出处

`data/relational.db`（真实关系库）里赞同数最高的那条回答，`answer_id` 就是
`2077887321098265864`：SQLite 里 `typeof` 是 `integer`、末尾 19 位。用户 id 的样例
`c329b6c208d187555c62c232a40ecf15` 取自 `2026-09-28-sentidb-relational-schema.md`
决定 1 的实测表。**取数只取 id 与计数，没有取任何正文、昵称或 cookie。**

用例不读 `data/`：它在 `.gitignore` 里，别的机器上没有。所以实测值写死在下面，
并且**每条用例都先量一遍"这个值为什么能区分对错"**（例如
`int(float(id)) != id`），否则它就退化成"错误实现也能满足"的那类断言。

## 与计划原文的偏离（G104，三处，都是实测出来的）

| 计划原文 | 裁定 |
|---|---|
| 按**值的形状**（`str.isdigit()`）定 id 空间 | 按 **kind** 定（源数据里 `user` 是 CHAR(32)、其余是 BIGINT）：全数字的 32 位 hex 用户 id 否则会被静默变成整数 |
| `__post_init__` **只校验不归一** | 与 `normalize()` 走同一条归一路径：`EntityKey("answer","1000")` 必须 `== EntityKey("answer",1000)` |
| 复合分支 `tuple(src_id)` | 只接受恰好两个元素的 tuple/list：`tuple("ab")` 会**静默**拆成 `('a','b')` 造出一条不存在的边 |

## 本 Task 没有主路径调用方（如实说明）

`identity.py` 要在 Task 4/5/8/9 才接上主路径（`MultiModelStore.put` / `.ids` / 关系行），
所以这里按仓库规矩第 3 条办：**每个公开入口都有直接用例**。另外补一条
`test_the_interface_the_later_tasks_use_is_the_one_defined_here`——把计划里 Task 3/5/8
的用法逐字复刻一遍。理由与 G103 一样：Task 1 栽的就是"计划样例与真实接口对不上"，
而这次后面的 Task 是**照着 Task 2 的样例写**的。
"""
from __future__ import annotations

import json

import pytest

from sentidb.identity import HAS_ROW, VECTORIZABLE, EntityKey, normalize
from sentidb.identity import _ID_SPACE

#: 实测：`data/relational.db` 里赞同数最高的回答（`typeof(answer_id)` = integer，19 位）。
TOP_ANSWER_ID = 2077887321098265864
#: 实测样例：源数据里 32 位 hex 的用户 id（schema 决定 1 的实测表）。
HEX_A = "c329b6c208d187555c62c232a40ecf15"
#: 另一个用户 id（本仓库既有的假数据惯例：`"a"*32` 这种，长度合法、hex 合法）。
HEX_B = "b" * 32


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------

def test_the_declared_kinds_are_exactly_these():
    # ⚠️ 原来叫 `test_the_six_kinds_are_registered` ✗ —— 2026-10-02 加了第七种 `comment`
    # 之后它就名不副实了 ✓。这是本仓库**第三次**撞上同一个毛病
    # （`test_the_seven_tables_are_declared` / `test_the_real_1439_answers_...` / 这一个）：
    # **名字里别放会变的数** ✓ —— 数留在断言里 ✓。
    # 改名的同时必须改 `scripts/mutation_line5_task2_identity.py` 的 `T_KINDS` ✗：
    # 那个变异体钉着这个名字 ✓，不改的话它会"没跑任何用例 ⇒ 杀掉 0/1" ✗。
    """**七种**实体，一个不多一个不少（spec §3.2 + 2026-10-02 的 `comment`）——
    少一个就是"那个实体没有身份" ✓。

    ⚠️ 原来这里写的是"六种" + `== 6` ✗ —— 加 `comment` 时当场红 ✓，**这是对的** ✓：
    这一条的用处就是"词汇表变了必须有人看见" ✓。
    """
    assert {k.value for k in EntityKey.KIND} == {
        "user", "question", "answer", "article", "pin", "follow", "comment"}
    assert len(list(EntityKey.KIND)) == 7


# ---------------------------------------------------------------------------
# 第 1 条：id 原样保留
# ---------------------------------------------------------------------------

def test_a_user_key_keeps_the_32_hex_id_verbatim():
    """用户的 id 是 32 位 hex——**不能当数字解析**，也不能有任何别的加工。

    源数据那侧是 `CHAR(32)`：字符串就是它的形态，所以键里存的也必须是 `str`。
    大小写一并**原样保留**（真数据里 3690 个 `user_id` 全是小写，实测
    `user_id GLOB '*[^0-9a-f]*'` 命中 0 条），所以"转小写"在真数据上观测不到差别——
    那就取更简单的那条：一个字节都不动。
    """
    k = EntityKey("user", HEX_A)
    assert k.src_id == HEX_A
    assert type(k.src_id) is str

    mixed_case = "C329B6C208D187555C62C232A40ECF15"
    assert normalize("user", mixed_case).src_id == mixed_case, "hex 不许被转小写"


def test_an_answer_key_keeps_the_numeric_id_exactly():
    """回答的 id 是 19 位数字，**超出 float 的精度**——经过浮点的加工会改掉它。

    第一句是这条用例的**牙齿**：它证明这个夹具真的能区分"过没过浮点"。
    没有它，"经过浮点也相等"在别的 id 上可能碰巧成立，用例就白写了。
    """
    assert int(float(TOP_ANSWER_ID)) != TOP_ANSWER_ID, (
        "夹具必须超出 float 精度，否则这条用例区分不了 float 实现")
    assert TOP_ANSWER_ID - int(float(TOP_ANSWER_ID)) == 8        # 实测差值，不是推的

    k = EntityKey("answer", TOP_ANSWER_ID)
    assert k.src_id == TOP_ANSWER_ID
    assert type(k.src_id) is int
    assert str(k.src_id) == "2077887321098265864"
    # 源数据那侧（SQLite 的 BIGINT 读出来是 int，JSON 里可能是数字串）两种写法
    # 必须是**同一个身份**，连 hash 都要一致——否则它进不了 set / 字典。
    assert normalize("answer", "2077887321098265864") == k
    assert hash(normalize("answer", "2077887321098265864")) == hash(k)
    # 已经过了浮点的值不许进来：它已经不是那个 id 了（差 8 的那一个）。
    with pytest.raises(ValueError, match="BIGINT"):
        normalize("answer", float(TOP_ANSWER_ID))
    with pytest.raises(ValueError, match="BIGINT"):
        EntityKey("answer", float(TOP_ANSWER_ID))


def test_the_id_space_is_decided_by_the_kind_not_by_the_shape_of_the_value():
    """**计划原文的缺陷（G104 第 1 条）**：按 `str.isdigit()` 定 id 空间的话，
    一个**全数字的 32 位 hex 用户 id** 会被静默变成整数——同一个实体从此有两个身份
    （`"0"*32` 与 `0`），而两边都不报错。

    `"0"*32` 不是编出来的形状：hex 里 0-9 都合法，它就是一个合法的 CHAR(32) 值。
    """
    k = normalize("user", "0" * 32)
    assert k.src_id == "0" * 32
    assert type(k.src_id) is str
    assert k == EntityKey("user", "0" * 32)

    # 反过来：数字型的 kind 拿到的必须**不是**字符串（BIGINT 的形状）
    assert type(normalize("answer", "1000").src_id) is int
    assert type(EntityKey("pin", "2086501884278334743").src_id) is int

    # 同形的字符串在两种 id 空间里是两个身份（kind 不同，本来就不该相等）
    assert normalize("user", "1000") != normalize("answer", "1000")

    # 类型不对是**当场报错**，不是被"修好"
    with pytest.raises(ValueError, match="CHAR\\(32\\)"):
        normalize("user", 1234)
    with pytest.raises(ValueError, match="BIGINT"):
        normalize("answer", b"1000")
    # 1.0 也不行：浮点不是 BIGINT 的形状；`True` 尤其要拦（`isinstance(True, int)`
    # 为真，不单独拦就会被当成 id=1 收下）
    with pytest.raises(ValueError, match="BIGINT"):
        normalize("answer", 1.0)
    with pytest.raises(ValueError, match="True/False"):
        normalize("answer", True)


def test_a_digit_string_that_is_not_a_plain_number_is_refused():
    """`int()` 会笑纳一堆不是 id 的东西：`"1_000"`（下划线）、`"+1000"`、`" 1000"`、
    全角 `"１２３"`。一条 `try: int(src_id)` 的实现会**静默**把它们收下——
    这正是"错误实现也能满足"的入口，所以这里逐个钉死。
    """
    for bad in ("1_000", "+1000", " 1000", "1000 ", "１２３", "1e3", "0x10", "-1", ""):
        with pytest.raises(ValueError, match="BIGINT"):
            normalize("answer", bad)


# ---------------------------------------------------------------------------
# 第 2 条：边的身份是复合键，不是行号
# ---------------------------------------------------------------------------

def test_a_follow_edge_key_is_a_normalized_pair_not_a_row_number():
    """**边的身份是复合键，不是行号**（spec §3.2）。

    写成行号的话，段被 compaction 重写之后身份就变了——而身份必须跨重写稳定，
    否则"同一次提交"在下一次 compaction 之后就对不上了。
    """
    a = EntityKey("follow", (HEX_A, HEX_B))
    b = normalize("follow", (HEX_A, HEX_B))
    assert a == b and hash(a) == hash(b)
    assert a.src_id == (HEX_A, HEX_B)
    assert type(a.src_id) is tuple, "盘上/字典里的形态必须是可哈希的 tuple"

    # **行号构造不出来**：一个整数不是一个边。这是"不是行号"的可观测形式。
    with pytest.raises(ValueError, match="复合键"):
        normalize("follow", 7)
    with pytest.raises(ValueError, match="二元组"):
        normalize("follow", (HEX_A, HEX_B, HEX_A))

    # JSON 回来的一定是 list（JSON 没有 tuple）——那条路必须给出同一个身份，
    # 否则 Task 4 的 `.ids` 一落盘再读回来，边就换了个人。
    back = json.loads(json.dumps({"kind": a.kind, "src_id": list(a.src_id)}))
    assert normalize(back["kind"], back["src_id"]) == a
    assert type(normalize(back["kind"], back["src_id"]).src_id) is tuple


def test_two_different_edges_are_not_equal():
    """反面：不同的边必须不等——否则树的键会互相覆盖。

    **这一条走 `normalize`，不走直接构造**：计划原文直接构造 `EntityKey`，于是
    "归一化时把两个端点排序/去重"那种变异它**杀不掉**（那处代码根本没被调用）。
    """
    a = normalize("follow", ("a" * 32, "b" * 32))
    b = normalize("follow", ("b" * 32, "a" * 32))   # 反向
    assert a != b
    assert a.as_tuple() != b.as_tuple(), "反过来的两条边在树的键上也不能撞"


def test_a_string_is_never_split_into_two_endpoints():
    """`normalize("follow", "ab")` 在计划原文里会**静默**得到 `('a','b')`——
    造出一条不存在的边，而且它还能被写进段里、还能被查。字符串是序列，
    复合键的入口必须把它挡在门外。

    集合也要挡：`{A,B} == {B,A}`，用它当身份会让 `(A→B)` 与 `(B→A)` 撞成一条。
    """
    for not_a_pair in ("ab", HEX_A, f"{HEX_A}{HEX_B}", {HEX_A, HEX_B},
                       {"a": HEX_A, "b": HEX_B}, iter((HEX_A, HEX_B))):
        with pytest.raises(ValueError, match="复合键"):
            normalize("follow", not_a_pair)


def test_the_two_endpoints_are_user_ids_not_anything_else():
    """两个端点也是 user_id（`CHAR(32)`）：拿两个整数当边，就是"行号当身份"的写法。"""
    with pytest.raises(ValueError, match="CHAR\\(32\\)"):
        normalize("follow", (1, 2))
    with pytest.raises(ValueError, match="CHAR\\(32\\)"):
        normalize("follow", (HEX_A, 7))
    with pytest.raises(ValueError, match="不能是 None"):
        normalize("follow", (HEX_A, None))
    with pytest.raises(ValueError, match="不能是空串"):
        normalize("follow", ("", HEX_B))


# ---------------------------------------------------------------------------
# 第 3 条：不认识的 kind 当场报错；一个 (kind, id) 只有一个身份
# ---------------------------------------------------------------------------

def test_every_kind_declares_its_id_space():
    """**注册表本身就是判据**（G104 第 1 条）：id 空间按 kind 声明。

    漏声明一个 kind 的后果不是报错，而是**静默按 BIGINT 处理**——那正是"全数字的
    hex 用户 id 被变成整数"那条缺陷的翻版。所以：键集合必须与 `EntityKey.KIND` 逐字
    相同，每一格的值必须与源数据的关系模式一致（`users` → CHAR(32)，其余主键 → BIGINT）。
    """
    assert {kind.value for kind in _ID_SPACE} == {kind.value for kind in EntityKey.KIND}
    assert {kind.value: space for kind, space in _ID_SPACE.items()} == {
        "user": "hex", "question": "bigint", "answer": "bigint",
        "article": "bigint", "pin": "bigint", "follow": "composite",
        # 评论 id 与 answer/article/pin 同一种数字 id ✓（源数据的事实 ✓，不是选择 ✓）。
        "comment": "bigint"}


def test_a_kind_the_registry_does_not_cover_is_refused_not_defaulted(monkeypatch):
    """漂移防线：注册表漏了一格 / 写了个不认识的空间名 ⇒ **当场报错**，不兜底。

    六种 kind 现在都声明齐了，所以这一格只有"以后加了 kind 却忘了声明"时才走到——
    而那正是要防的事，因此用 monkeypatch 把那两种漂移造出来（否则这段防线没有任何
    直接判据，等于没写）。
    """
    from sentidb import identity

    monkeypatch.setattr(identity, "_ID_SPACE", {identity._Kind.USER: "hex"})
    with pytest.raises(ValueError, match="没有声明 id 空间"):
        identity.normalize("answer", 1)

    drifted = {kind: space for kind, space in _ID_SPACE.items()}
    drifted[identity._Kind.ANSWER] = "weird"          # 空间名写错，同样不许兜底
    monkeypatch.setattr(identity, "_ID_SPACE", drifted)
    with pytest.raises(ValueError, match="不认识"):
        identity.normalize("answer", 1)


def test_normalize_refuses_a_kind_it_does_not_know():
    """兜底会让"拼错类型"变成"静默查错实体"。两个入口都要拒。"""
    with pytest.raises(ValueError, match="没有这种实体"):
        normalize("nosuchkind", 1)
    with pytest.raises(ValueError, match="没有这种实体"):
        EntityKey("nosuchkind", 1)
    # 报错里必须能读到"可用的是什么"
    with pytest.raises(ValueError, match="follow"):
        normalize("nosuchkind", 1)
    with pytest.raises(ValueError, match="nosuchkind"):
        EntityKey("nosuchkind", 1)


def test_none_is_told_apart_from_a_wrong_type():
    """仓库规矩第 2 条：**`is not None` 先于类型校验**。

    不然 `EntityKey("follow", None)` 报的是"必须是恰好两个元素的 tuple/list"——
    那句话把"你没给 id"说成了"你的 id 类型不对"，读的人会去改类型。
    """
    with pytest.raises(ValueError, match="不能是 None"):
        EntityKey("answer", None)
    with pytest.raises(ValueError, match="不能是 None"):
        EntityKey("follow", None)
    with pytest.raises(ValueError, match="不能是 None"):
        normalize("answer", None)
    with pytest.raises(ValueError, match="实体类型不能是 None"):
        EntityKey(None, 1)
    with pytest.raises(ValueError, match="实体类型不能是 None"):
        normalize(None, 1)


def test_the_same_identity_from_either_entry_point():
    """**这是"一套身份"的全部内容**（G104 第 2 条）：身份是 `(kind, id)` 的函数，
    与"从哪个入口进来"无关。

    计划原文的 `__post_init__` 只校验不归一，于是 `EntityKey("answer","1000")` 与
    `EntityKey("answer",1000)` 是两个不相等的键：同一张关系表里会同时存在两条
    "同一个实体"的行，而按主键查只命中其中一条（两边的 hash 也不同，去不掉重）。
    """
    assert EntityKey("answer", "1000") == EntityKey("answer", 1000)
    assert hash(EntityKey("answer", "1000")) == hash(EntityKey("answer", 1000))
    assert len({EntityKey("answer", "1000"), normalize("answer", 1000),
                EntityKey("answer", 1000), normalize("answer", "1000")}) == 1
    assert len({EntityKey("user", HEX_A), normalize("user", HEX_A)}) == 1
    assert len({EntityKey("follow", (HEX_A, HEX_B)),
                normalize("follow", [HEX_A, HEX_B])}) == 1


def test_kind_is_a_plain_string_because_it_goes_on_disk_and_into_dicts():
    """`kind` 存的是**字符串**，不是枚举成员。

    Task 1 里"存成员还是存字符串"观测不到差别（`(str, Enum)` 的成员与它的值 `==`
    且 `hash` 相同），那条变异体因此活了下来。**这里观测得到**：Task 5 的
    `_pk: dict[str, …]`、Task 8 的 `sorted(key=lambda k: (k.kind, …))`、段表 JSON
    里用的都是字符串，所以直接钉住 `type(k.kind) is str`。
    """
    for kind, src_id in (("user", HEX_A), ("answer", 1), ("follow", (HEX_A, HEX_B))):
        k = EntityKey(kind, src_id)
        assert type(k.kind) is str
        assert k.kind == kind, f"{k.kind!r} 与 {kind!r} 声称相等"
        # 枚举成员与字符串 `==` 且 hash 相同 ⇒ **只断言 `==` 是不够的**，
        # 上面那句 `type(...) is str` 才是这条用例的牙齿。
        assert type(k.kind).__name__ == "str"


# ---------------------------------------------------------------------------
# 树的键：`as_tuple()`
# ---------------------------------------------------------------------------

def test_keys_are_ordered_so_they_can_be_sorted_without_a_key_function():
    """`dataclass(order=True)`：`__lt__` 也是公开行为（`sorted(keys)` 不带 key 时会走它）。

    同一 kind 内类型一致（id 空间按 kind 定），跨 kind 先比 kind 字符串——所以**不会**
    出现 int 与 str / tuple 相比的 `TypeError`。注意它与 `as_tuple()` **故意不同**：
    这里同 kind 内是**数值序**（9 < 10），而树的键是**字典序**（"10" < "9"）；前者是
    Python 对象的自然序，后者是 B+ 树要的全序，两个都要有、且不能互相冒充。
    """
    assert EntityKey("answer", 1) < EntityKey("answer", 2)
    keys = [EntityKey("answer", 100), EntityKey("answer", 9), EntityKey("answer", 10)]
    assert [k.src_id for k in sorted(keys)] == [9, 10, 100]
    # 跨 kind：src_id 的类型不同（int / str / tuple），但 kind 先分胜负，不会 TypeError
    mixed = [EntityKey("user", HEX_A), EntityKey("follow", (HEX_A, HEX_B)),
             EntityKey("answer", 1)]
    assert [k.kind for k in sorted(mixed)] == ["answer", "follow", "user"]


def test_as_tuple_is_the_key_the_bplus_tree_uses():
    """`as_tuple()` 是 Task 3 那棵 B+ 树的键（计划原文："键是短字符串元组"）。

    它必须**跨 kind 可比**（`dataclass(order=True)` 直接比 `src_id` 时，int 与 str
    相比会 `TypeError`），必须是**字典序**（数字 id 按数值序的实现会给出另一种顺序），
    并且必须长得像"短字符串元组"。
    """
    numeric = sorted([EntityKey("answer", 9), EntityKey("answer", 10), EntityKey("answer", 100)],
                     key=EntityKey.as_tuple)
    assert [k.src_id for k in numeric] == [10, 100, 9], (
        "树的键是字典序：数值序的实现会给出 [9, 10, 100]")

    mixed = [EntityKey("answer", 1), EntityKey("user", HEX_A),
             EntityKey("follow", (HEX_A, HEX_B))]
    assert [k.kind for k in sorted(mixed, key=EntityKey.as_tuple)] == ["answer", "follow", "user"]
    for k in mixed:
        pair = k.as_tuple()
        assert isinstance(pair, tuple) and len(pair) == 2
        assert all(isinstance(part, str) for part in pair)
        assert json.loads(json.dumps(pair)) == [pair[0], pair[1]], "键要能落进 JSON"


# ---------------------------------------------------------------------------
# 三个标记：源数据的事实
# ---------------------------------------------------------------------------

def test_the_flags_of_every_kind_are_the_source_schematic_facts():
    """三个标记是**源数据的事实**，不是可调参数（spec §3.1/§5.1/§5.2 与 §6 的 I-MODEL）：
    `follows` 表只有两个 `user_id`——没有正文、没有向量；`user` 有资料行但没有正文。
    逐 kind 钉住，一个 kind 写错就会让 `verify()` 报出一条**假缺口**（或漏掉真缺口）。
    """
    expected = {
        #            has_vector, has_row, is_composite
        "user":     (False, True,  False),
        "question": (True,  True,  False),
        "answer":   (True,  True,  False),
        "article":  (True,  True,  False),
        "pin":      (True,  True,  False),
        "follow":   (False, False, True),
        # 评论有正文（可向量化 ✓）也有自己的行（answer_id / author_id / body_text…✓），
        # 但它**不是复合键** ✓ —— 身份就是 comment_id 一个 ✓。
        "comment":  (True,  True,  False),
    }
    for kind, (vector, row, composite) in expected.items():
        key = EntityKey(kind, (HEX_A, HEX_B) if composite else (HEX_A if kind == "user" else 1))
        assert (key.has_vector, key.has_row, key.is_composite) == (vector, row, composite), kind

    # 两个集合本身也是公开的（属性就是从它们来的）：直接钉一遍内容，
    # 免得属性被改成硬编码之后集合变成没人看的死代码。
    assert {member.value for member in VECTORIZABLE} == {
        "question", "answer", "article", "pin", "comment"}
    assert {member.value for member in HAS_ROW} == {
        "user", "question", "answer", "article", "pin", "comment"}


# ---------------------------------------------------------------------------
# 跨文档的接口契约：后面的 Task 就是照着 Task 2 写的
# ---------------------------------------------------------------------------

def test_the_interface_the_later_tasks_use_is_the_one_defined_here():
    """**这一条是给后面的 Task 用的**（理由与 G103 一样，Task 1 栽的就是这个）。

    `identity.py` 要到 Task 4/5/8/9 才接上主路径，而那几节的样例代码是照着 Task 2
    写的。所以这里把它们的用法**逐字复刻**一遍：接口在 Task 2 定错了，当场红，
    而不是等到 Task 5 才发现（那时改一处要动三处）。

    复刻的四行（都逐字来自计划）：
      Task 5 `get_row`:   `idx.get((key.kind, str(key.src_id)))`
      Task 5 `_key_of`:   `EntityKey(kind, int(sort_key) if sort_key.isdigit() else sort_key)`
      Task 8 `_all_keys`: `sorted(keys, key=lambda k: (k.kind, str(k.src_id)))`
      Task 3 B+ 树:       `EntityKey.as_tuple()` 的产物
    """
    # Task 5 的主键索引：键是 (kind, str(src_id)) 的二元组
    index = {(EntityKey("answer", 1000 + i).kind,
              str(EntityKey("answer", 1000 + i).src_id)): i for i in range(6)}
    assert index[("answer", "1005")] == 5

    # Task 5 的 `_key_of`：从索引里拼回一个 EntityKey（数字串 → int）
    sort_key = "1005"
    assert EntityKey("answer", int(sort_key) if sort_key.isdigit()
                     else sort_key) == EntityKey("answer", 1005)

    # Task 8 的 `_all_keys`：进 set（要可哈希）、再按 (kind, str(src_id)) 排
    keys = {EntityKey("answer", 2), EntityKey("user", HEX_A),
            EntityKey("follow", (HEX_A, HEX_B))}
    assert len(keys) == 3
    assert [k.kind for k in sorted(keys, key=lambda k: (k.kind, str(k.src_id)))] == [
        "answer", "follow", "user"]

    # Task 3 的 B+ 树键：`as_tuple()` 的产物是短字符串元组，能直接当 dict 的键
    tree = {EntityKey("answer", 1).as_tuple(): "row-0"}
    assert tree[("answer", "1")] == "row-0"
