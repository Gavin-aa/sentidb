"""级联删除：**以用户为中心**的那一层（spec 的 R1–R6）。

## 它是什么、为什么单独一层

引擎那一层（`MultiModelStore.delete_many`）只负责"**把一个实体干净地下掉**" ✓。
"删一个用户还要带走什么"是**规则** ✓，住在这一层 ✓。

分开的理由：**规则会变** ✓（比如"别人在他回答下的评论要不要一起删"这种是要拍板的 ✓），
而"怎么删一个实体"不会 ✓。混在一处的话，改规则就得动引擎的写路径 ✗。

## 六条规则（spec §3）

| # | 规则 | 谁在做 |
|---|---|---|
| R1 | 删 U 的 `answers` / `articles` / `pins` | 这一层（按 `author_id` 找 ✓）|
| R2 | 删 U 的 `comments` | 这一层 ✓ |
| R3 | **删"挂在 R1 那些回答上的评论"** | 这一层 ✓（评论随回答走 ✓）|
| R4 | 删 U 的 `follows` 出边 + 入边 | **引擎**（`delete_many` 用 `incident_edges` 带走 ✓）|
| R5 | **一个提交点** | **引擎**（`delete_many` 只提交一次 ✓）|
| R6 | 删完**不存在**引用已删实体的行 | 这一层的 `references_to()` ✓ + `delete_user()` 自检 ✓ |

## R3 为什么是"新"规则

`comments.answer_id` **故意没有外键** ✓（评论按回答 id 独立抓来 ✓，那条回答可能没装载 ✓）。
所以**没有任何外键**会替你级联到评论 ✗ —— 不做 R3 的话，删掉回答只会留下一批
指向"已经不存在的回答"的评论 ✓，而那**什么都不会报错** ✗。

## R6 为什么必须自己查

`verify()` 查的是"**实体的投影齐不齐**" ✓，**不查**"它引用的对象还在不在" ✗。
所以"删完之后有没有留下悬空引用"这件事**没有别人管** ✓ —— 这一层得自己管 ✓。

⚠️ **R6 的口径是"针对这次删掉的那些键"** ✓，不是"全库没有悬空引用" ✗：
`comments.answer_id` 指向没装载的回答是**今天 73.4% 的常态** ✓（刻意的 ✓），
把它算进来会让这条判据天天红 ✓ —— 红了就没人看 ✓。
"""
from __future__ import annotations

#: 用户**拥有**的内容：`(kind, 那一列指向作者)` ✓。
USER_OWNED = (("answer", "author_id"), ("article", "author_id"),
              ("pin", "author_id"), ("comment", "author_id"))

#: 引用关系：`(kind, 那一列, 它指向的 kind)` ✓ —— R6 逐条查这些 ✓。
REFERENCES = (("answer", "author_id", "user"), ("article", "author_id", "user"),
              ("pin", "author_id", "user"), ("comment", "author_id", "user"),
              ("comment", "answer_id", "answer"))


def _ident(value) -> str:
    """身份的**字符串化**形式 ✓ —— 跨来源比身份时一律先过这里 ✓。

    ⚠️ **为什么必须字符串化**（这是 R3 第一版不生效的原因 ✓）：`src_id` 的类型
    **按 kind 不同** ✓（`identity._ID_SPACE`：`user` 是文本 ✓、`answer` 是 `bigint` ✓）。
    一边是 `EntityKey("answer", 101).src_id` = **int 101** ✓，
    另一边是行里那个 `answer_id` = 读出来也是 101 但来源不同 ✓ ——
    拿原始值直接 `in` 一个集合，只要两边一处 int、一处 str 就**静默不相等** ✗：
    R3 一条评论都删不掉 ✓，而且**什么都不报** ✗。
    是我的用例当场逮住的 ✓（`502（挂在 u0 回答下的）必须也走` ✓）。
    """
    return str(value)


def plan_user_deletion(store, user) -> dict:
    """算出删这个用户要**一起带走**的一整批 ✓（不写盘 ✓）。

    返回 `{kind: [EntityKey, …], "comment_on_answers": [...]}` ✓ ——
    最后那一格是 R3 带出来的 ✓，**单独一格**是因为它是**派生**的 ✓
    （"别人写在他回答下的评论" ✓），与"他自己写的评论"（R2 ✓）不是一件事 ✓
    —— 报告里要能把这两样分开念 ✓。

    ⚠️ 代价如实说：这里用 `all_rows` **全表扫** ✓。真库 20 万行量级 ⇒ 一次删除扫几遍 ✓
    （可接受 ✓，因为删除不是热路径 ✓）；要更快得按列建索引再走它 ✓。
    """
    from sentidb.identity import EntityKey

    src = _ident(user.src_id if isinstance(user, EntityKey) else user)
    plan: dict = {kind: [] for kind, _column in USER_OWNED}
    for kind, column in USER_OWNED:
        for key, row in store.all_rows(kind):
            if _ident(row.get(column)) == src:
                plan[kind].append(key)

    owned_comments = set(plan["comment"])
    answers = {_ident(key.src_id) for key in plan["answer"]}
    derived = []
    if answers:
        for key, row in store.all_rows("comment"):
            if key in owned_comments:
                continue                      # 已经是他自己写的了（R2 ✓）
            if _ident(row.get("answer_id")) in answers:
                derived.append(key)           # R3：挂在他回答上的别人的评论 ✓
    plan["comment_on_answers"] = derived
    return plan


def batch_of(plan: dict, user) -> list:
    """把计划压成**一批操作** ✓（去重 ✓，用户自己也在里面 ✓）。"""
    from sentidb.multimodel import DeleteOp

    seen: set = set()
    out = []
    for kind, keys in plan.items():
        for key in keys:
            if key in seen:
                continue
            seen.add(key)
            out.append(DeleteOp(key))
    if user not in seen:
        out.append(DeleteOp(user))
    return out


def references_to(store, deleted) -> list:
    """**R6**：找出仍然引用"已删实体"的行 ✓。返回 `[(kind, src_id, 列, 指向)]` ✓。

    只看 `REFERENCES` 里那几列 ✓，而且只针对 `deleted` 里那些键 ✓
    （见模块 docstring 里关于口径的那一段 ✓）。
    """
    # ⚠️ 两边都先过 `_ident()` ✓ —— 同一个坑：一边 int、一边 str 就**静默不相等** ✗
    #（R3 第一版就是这么不生效的 ✓）。这里若漏掉，R6 会变成一条**恒真**的判据 ✗：
    # 删漏了它也说"没有悬空引用" ✓，而那种判据比没有判据更坏 ✗。
    gone = {(_ident(key.kind), _ident(key.src_id)) for key in deleted}
    out = []
    for kind, column, target_kind in REFERENCES:
        for key, row in store.all_rows(kind):
            value = row.get(column)
            if value is None:
                continue
            if (_ident(target_kind), _ident(value)) in gone:
                out.append((key.kind, key.src_id, column, value))
    return out


def delete_user(store, user) -> dict:
    """删一个用户：按 R1–R3 算闭包 ✓、**一次** `delete_many` ✓、然后自检 R6 ✓。

    返回一份读数 ✓（每一种各删了几条 ✓）—— 报告要念的就是它 ✓。
    """
    plan = plan_user_deletion(store, user)
    batch = batch_of(plan, user)
    counts = store.delete_many(batch)

    deleted = [op.key for op in batch]
    dangling = references_to(store, deleted)
    return {"answers": len(plan["answer"]), "articles": len(plan["article"]),
            "pins": len(plan["pin"]), "comments": len(plan["comment"]),
            "comments_on_answers": len(plan["comment_on_answers"]),
            "entities": len(batch), "rows_deleted": sum(counts),
            "dangling_refs": dangling}
