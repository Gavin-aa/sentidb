"""七张表的模式，以**可查询**的形式声明。

为什么不是一个 SQL 字符串了事：优化器要问"这一列上有索引吗""这张表的主键是什么"。
把模式写成字符串，那些问题就只能靠解析字符串来回答——那是在给自己造一个 SQL 解析器。

DDL 的权威副本在 `docs/superpowers/specs/2026-09-28-sentidb-relational-schema.md` §3，
每个列的选择理由也在那里；本模块只负责让它可被程序查询。

**"可被程序查询"的代价是"同一个模式有两份真值"**，而两份真值正是本项目历来当缺陷处理的
东西。所以 `tests/test_relational_schema.py` 里有一条用例**直接解析设计文档 §3 的 SQL 代码块**，
再把它建成的真实表（`PRAGMA table_info` / `foreign_key_list` / `index_list`）与文档逐列对拍：
文档与代码只要有一处被单独改动，用例就红。**改模式请改文档，再让用例把本模块拉回来。**

## 三个字典各自管什么（这个划分不是随意的）

`TABLES` 只放**裸类型**外加 `NOT NULL` / `DEFAULT` 这两个纯列约束；主键、唯一、外键各自
单独声明。为什么把主键从类型串里拆出来：`column_type()` 的调用方（优化器、线 3 的
字面量类型校验）要的是"这一列是什么类型"，而 `CHAR(32) PRIMARY KEY` 这样的返回值会让
**每一个**调用方都得自己剥一次约束——两处剥法迟早会不一致，而不一致的表现是把
`CHAR(32)` 与 `CHAR(32) PRIMARY KEY` 判成两列（G1）。

## 实施中发现的两处与设计文档不符（G1 / G2）

计划的原始代码把 `PRIMARY KEY` 写进了 `TABLES` 的类型串里，同时**丢掉了文档 §3 里所有
`REFERENCES` 子句**——前者让计划自己的用例（`column_type(...) == "CHAR(32)"`）必然红，
后者让 `store.py` 的 `PRAGMA foreign_keys = ON` 成了一句空话（Task 2 记的"外键直接炸"
这个坑因此**永远不会响**）。两条都按文档裁定，详见本计划的 `## 实施中发现的问题`。
"""
from __future__ import annotations

# 列 → 裸类型（外加 NOT NULL / DEFAULT）。**顺序即建表顺序**，且必须与文档 §3 的列序一致
# （用例逐列对拍，不只看集合）。
TABLES: dict[str, dict[str, str]] = {
    "users": {
        "user_id": "CHAR(32)", "url_token": "TEXT",
        "name": "TEXT", "headline": "TEXT", "gender": "SMALLINT",
        "is_org": "BOOLEAN", "is_vip": "BOOLEAN",
        "follower_count": "INTEGER", "answer_count": "INTEGER",
        "articles_count": "INTEGER", "voteup_count": "INTEGER",
        "thanked_count": "INTEGER",
        "detail_state": "TEXT NOT NULL", "depth": "SMALLINT NOT NULL",
        "found_via": "CHAR(32)",
    },
    "questions": {
        "question_id": "BIGINT", "title": "TEXT NOT NULL",
        "created_at": "INTEGER", "updated_at": "INTEGER",
    },
    "answers": {
        "answer_id": "BIGINT", "question_id": "BIGINT NOT NULL",
        "author_id": "CHAR(32) NOT NULL", "body_text": "TEXT NOT NULL",
        "body_html": "TEXT", "excerpt": "TEXT",
        "created_at": "INTEGER NOT NULL", "updated_at": "INTEGER NOT NULL",
        # T-17（2026-11-15 定）：`like_count` / `favorite_count` **保留**，但它们是
        # **平台不提供**的列（知乎响应里的 `reaction` 恒为 null ⇒ 永远是空值），
        # 不是"我们没抓到"。展示层要标"平台不提供"，**不许**显示成空——空白格子有两种
        # 意思，混在一起之后这两列就变成了假读数。
        # 删除换不到任何好处：`schema.json` 建库时定死，删列与将来加列都要重建库。
        "voteup_count": "INTEGER", "like_count": "INTEGER",
        "favorite_count": "INTEGER", "comment_count": "INTEGER NOT NULL DEFAULT 0",
        "is_collapsed": "BOOLEAN NOT NULL DEFAULT 0",
    },
    "articles": {
        "article_id": "BIGINT", "author_id": "CHAR(32) NOT NULL",
        "title": "TEXT", "excerpt": "TEXT",
        "created_at": "INTEGER NOT NULL", "updated_at": "INTEGER NOT NULL",
        "voteup_count": "INTEGER", "like_count": "INTEGER",
        "favorite_count": "INTEGER", "comment_count": "INTEGER",
        "is_paid": "BOOLEAN DEFAULT 0",
    },
    "pins": {
        "pin_id": "BIGINT", "author_id": "CHAR(32) NOT NULL",
        "body_text": "TEXT NOT NULL",
        "created_at": "INTEGER NOT NULL", "updated_at": "INTEGER NOT NULL",
        "like_count": "INTEGER", "comment_count": "INTEGER",
        "reaction_count": "INTEGER", "repin_count": "INTEGER",
        "source_pin_id": "BIGINT", "state": "TEXT",
        "is_deleted": "BOOLEAN NOT NULL DEFAULT 0",
    },
    "follows": {
        "follower_id": "CHAR(32) NOT NULL", "followee_id": "CHAR(32) NOT NULL",
    },
    "contents": {
        "content_id": "BIGINT", "owner_type": "TEXT NOT NULL",
        "owner_id": "BIGINT NOT NULL", "body_text": "TEXT NOT NULL",
    },
    # 评论（2026-10-02 加）：数据来自爬虫的 `answer_comments` 任务
    # （`comment_v5/answers/{aid}/root_comment` ✓），逐条落盘成
    # `<answer_id>__answer_comments_p<页>.json` ✓。
    "comments": {
        "comment_id": "BIGINT", "answer_id": "BIGINT NOT NULL",
        "author_id": "CHAR(32) NOT NULL", "body_text": "TEXT NOT NULL",
        "like_count": "INTEGER", "dislike_count": "INTEGER",
        "created_at": "INTEGER NOT NULL",
        "child_comment_count": "INTEGER NOT NULL DEFAULT 0",
        "is_author": "BOOLEAN NOT NULL DEFAULT 0",
    },
}

# 主键：**每一张表都在这里**，包括单列主键。
# 为什么不把 `PRIMARY KEY` 留在 TABLES 的类型串里：见模块 docstring 的 G1。
# 为什么 `follows` 是两列：一条关注边由（谁，谁）共同确定，单独任何一列都不唯一。
PRIMARY_KEYS: dict[str, tuple[str, ...]] = {
    "users": ("user_id",),
    "questions": ("question_id",),
    "answers": ("answer_id",),
    "articles": ("article_id",),
    "pins": ("pin_id",),
    "follows": ("follower_id", "followee_id"),
    "contents": ("content_id",),
    "comments": ("comment_id",),
}

# 唯一约束：`url_token` 可改所以只能当唯一键（文档 §2 决定 2）；
# `contents` 的 (owner_type, owner_id) 钉住"一篇正文只有一行"。
UNIQUES: dict[str, tuple[tuple[str, ...], ...]] = {
    "users": (("url_token",),),
    "contents": (("owner_type", "owner_id"),),
}

# 外键：表 → ((本表列, 被引用表, 被引用列), ...)。
#
# **这些不能省**：`store.py` 打开连接就 `PRAGMA foreign_keys = ON`，而 SQLite 在
# `foreign_keys=ON` 下**只**执行建表时真的写出来的 REFERENCES。计划原文的表定义里一条都没有
# （G2），于是 Task 2 那条实测踩过的坑——"关注边会指向只在列表里出现过的用户，必须先补行，
# 否则外键直接炸"——在建表阶段就已经失效：它永远不会炸，悬空边会静默入库。
# 这正是本项目最忌讳的一类缺陷：**不报错，只是数据慢慢变脏**。
#
# `pins.source_pin_id`（转发自另一条想法）**不在**此列：文档 §3 没给它 REFERENCES，
# 这里不擅自加——模式以文档为准，文档没写的约束要靠报告去提，不能靠代码偷偷补。
# `contents.owner_id` 同理：它是多态外键（owner_type 决定指向哪张表），SQL 表达不了。
FOREIGN_KEYS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "users": (("found_via", "users", "user_id"),),
    "answers": (("question_id", "questions", "question_id"),
                ("author_id", "users", "user_id")),
    "articles": (("author_id", "users", "user_id"),),
    "pins": (("author_id", "users", "user_id"),),
    "follows": (("follower_id", "users", "user_id"),
                ("followee_id", "users", "user_id")),
    # ⚠️ **只设 `author_id` 这条** ✓ —— `answer_id` **刻意不设** ✗：
    # 评论是按回答 id 独立抓来的 ✓，而那条回答**可能没被装载** ✗（`answers` 行只从
    # `answer_detail_p0` 来 ✓，评论任务的覆盖比它广得多 ✓：实测 12,128 vs 3,604）。
    # 设了它的后果不是"数据干净"，是"**整批评论因为一条回答不在库里而全部失败**" ✗ ——
    # 与 `pins.source_pin_id` 不设外键同一类处置 ✓。
    # **代价**：`comments.answer_id` 可能指向库里没有的回答 ✓ ⇒ 说的时候要讲清
    # 那是"这批评论的回答没被装载"，不是"数据脏" ✓。
    "comments": (("author_id", "users", "user_id"),),
}

# 索引：名字 → (表, 列, 建它的理由)。**理由必须写**，因为本线的核心就是
# "索引有没有被用、值不值得建"，一个说不出理由的索引就是在浪费写入成本。
#
# 两个方向的关注索引都是必须的（文档 §3 的注）：`follower_id` 服务"我关注了谁"、
# `followee_id` 服务"谁关注了我"。只建一个，另一个就是全表扫——这是图数据在关系模型里的
# 经典问题，也是本线"连接顺序值不值得换"那组实验的现实基础。
INDEXES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "idx_answers_question": ("answers", ("question_id",), "某问题下的回答（1,398 组）"),
    "idx_answers_author": ("answers", ("author_id",), "某用户的回答"),
    "idx_answers_voteup": ("answers", ("voteup_count",), "范围+排序；实测 59.5× 收益"),
    "idx_answers_created": ("answers", ("created_at",), "时间范围"),
    "idx_follows_follower": ("follows", ("follower_id",), "出边：我关注了谁"),
    "idx_follows_followee": ("follows", ("followee_id",), "入边：谁关注了我"),
    "idx_articles_author": ("articles", ("author_id",), "某用户的文章"),
    "idx_pins_author": ("pins", ("author_id",), "某用户的想法"),
    "idx_comments_answer": ("comments", ("answer_id",), "某条回答下的评论"),
    "idx_comments_author": ("comments", ("author_id",), "某人评论过哪些回答"),
}


def column_type(table: str, column: str) -> str:
    """这一列的**裸类型**（含 `NOT NULL` / `DEFAULT`，不含主键/唯一/外键）。

    不存在的表或列一律抛 `ValueError`：静默返回空串会让"列名拼错"在优化器里变成
    "这一列没有索引，走全表扫"——一个看起来合理的错误答案。
    """
    if table not in TABLES:
        raise ValueError(f"没有这张表：{table}（可用：{', '.join(sorted(TABLES))}）")
    if column not in TABLES[table]:
        raise ValueError(
            f"表 {table} 没有这一列：{column}（可用：{', '.join(sorted(TABLES[table]))}）")
    return TABLES[table][column]


def indexes_of(table: str) -> tuple[str, ...]:
    """这张表上建了哪些索引（**顺序 = `INDEXES` 的声明序**）。"""
    return tuple(name for name, (t, _, _) in INDEXES.items() if t == table)


def index_columns(name: str) -> tuple[str, ...]:
    """这个索引的列（复合索引按声明序）。拼错索引名要炸，理由同 `column_type`。"""
    if name not in INDEXES:
        raise ValueError(f"没有这个索引：{name}")
    return INDEXES[name][1]


def indexes_on(table: str, column: str) -> tuple[str, ...]:
    """这一列上有哪些索引——**优化器的核心问题就是这个**。

    返回的是索引名而不是布尔值：优化器要写进 `EXPLAIN` 的正是"用了哪个索引"，
    在 `plan.py` 里为它反查一次名字就是重复真值。
    """
    return tuple(name for name, (t, cols, _) in INDEXES.items()
                 if t == table and column in cols)


def foreign_keys_of(table: str) -> tuple[tuple[str, str, str], ...]:
    """这张表的外键 `(列, 被引用表, 被引用列)`——连接顺序的合法性由它决定。"""
    return FOREIGN_KEYS.get(table, ())
