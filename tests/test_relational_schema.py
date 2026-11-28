"""模式自省：优化器要靠它知道"哪些列有索引"，所以它必须是可查询的，不是一堆字符串。

本文件有两层，缺一层就漏一类错：

1. **数据层**——`schema` 的字典本身（列/类型/主键/唯一/外键/索引，以及四个查询函数）。
2. **真表层**——`RelationalStore.create_schema()` 建出来、再用 `PRAGMA` 读回来的表，
   与设计文档 §3 的 SQL 代码块**逐列对拍**。

为什么第 2 层必须存在：模式有**两份真值**（`docs/.../2026-09-28-sentidb-relational-schema.md`
的 §3 与本模块的字典），而"同一个东西有两份真值"正是本项目历来当缺陷处理的东西。
实施时这里真的抓到了两处漂移（计划原文把 `PRIMARY KEY` 写进了类型串、并且丢掉了文档里
**全部** `REFERENCES`），详见计划的 `G1` / `G2`。
"""
import re
import sqlite3
from pathlib import Path

import pytest

from sentidb.relational import schema
from sentidb.relational.store import RelationalStore

SPEC_PATH = (Path(__file__).resolve().parents[1]
             / "docs" / "superpowers" / "specs"
             / "2026-09-28-sentidb-relational-schema.md")


# ---------------------------------------------------------------- 计划原文的四条

def test_the_declared_tables_are_exactly_these():
    # ⚠️ 原来叫 `test_the_seven_tables_are_declared` ✗ —— 名字里带着"seven"，
    # 2026-10-02 加了第八张 `comments` 之后它就**名不副实**了 ✓。
    # 与 `test_the_real_1439_answers_build_a_balanced_tree` 那次是**同一个毛病**：
    # **名字里别放会变的数** ✓（数留在断言里 ✓）。
    assert set(schema.TABLES) == {"users", "questions", "answers", "articles",
                                  "pins", "follows", "contents", "comments"}


def test_primary_keys_match_the_measured_id_types():
    """用户 id 是 32 位 hex，其余是数字串——实测知乎就是这样，别统一。"""
    assert schema.column_type("users", "user_id") == "CHAR(32)"
    assert schema.column_type("answers", "answer_id") == "BIGINT"


def test_indexes_are_declared_per_table():
    assert "idx_answers_voteup" in schema.indexes_of("answers")
    assert schema.index_columns("idx_answers_voteup") == ("voteup_count",)


def test_unknown_column_raises_a_chinese_error():
    with pytest.raises(ValueError, match="没有这一列"):
        schema.column_type("answers", "nosuchcolumn")


# ---------------------------------------------------------------- 自省 API 的其余分支
#
# 计划原文的四条只碰到了 `column_type` 的正常路径、`indexes_of` 的一次包含判断、
# `index_columns` 的正常路径。剩下三个分支（表名拼错、索引名拼错、`indexes_on` 整个函数）
# 一行都没被调用——"没被调用的代码要有直接用例"。

def test_unknown_table_raises_a_chinese_error():
    with pytest.raises(ValueError, match="没有这张表"):
        schema.column_type("nosuchtable", "answer_id")


def test_unknown_index_raises_a_chinese_error():
    with pytest.raises(ValueError, match="没有这个索引"):
        schema.index_columns("idx_nosuchindex")


def test_indexes_on_finds_the_index_for_a_column_and_nothing_otherwise():
    """`indexes_on` 是优化器的核心问题（"这一列上有没有索引"），计划里没给它用例。

    断言**具体的索引名**而不是 `!= ()`：后者在"任何列都返回全部索引"的实现下也绿。
    """
    assert schema.indexes_on("answers", "voteup_count") == ("idx_answers_voteup",)
    assert schema.indexes_on("follows", "followee_id") == ("idx_follows_followee",)
    assert schema.indexes_on("answers", "body_text") == ()
    # 索引在别的表上、同名列存在：不能跨表命中
    assert schema.indexes_on("pins", "created_at") == ()
    assert schema.indexes_on("articles", "author_id") == ("idx_articles_author",)


def test_indexes_of_is_exactly_the_declared_set_per_table():
    assert schema.indexes_of("answers") == ("idx_answers_question", "idx_answers_author",
                                            "idx_answers_voteup", "idx_answers_created")
    assert schema.indexes_of("follows") == ("idx_follows_follower", "idx_follows_followee")
    assert schema.indexes_of("users") == ()
    assert schema.indexes_of("questions") == ()  # 有表、没索引——这一格与上一格不是一回事


def test_primary_keys_and_uniques_cover_every_table():
    """每一张表都有主键，且主键列真的在那张表里（拼错的列名会让建表直接炸）。"""
    assert set(schema.PRIMARY_KEYS) == set(schema.TABLES)
    for table, cols in schema.PRIMARY_KEYS.items():
        assert cols, table
        for col in cols:
            assert col in schema.TABLES[table], (table, col)
    assert schema.PRIMARY_KEYS["follows"] == ("follower_id", "followee_id")
    assert schema.UNIQUES["users"] == (("url_token",),)
    assert schema.UNIQUES["contents"] == (("owner_type", "owner_id"),)


def test_foreign_keys_are_declared_per_the_design_doc():
    """`PRAGMA foreign_keys = ON` 只有在建表真的写了 `REFERENCES` 时才有意义（G2）。

    计划原文的表定义里**一条外键都没有**，于是 `store.py` 那句 PRAGMA 是装饰品，
    Task 2 记的"关注边会指向没有 users 行的用户 ⇒ 外键直接炸"永远不会响。
    """
    assert schema.foreign_keys_of("answers") == (("question_id", "questions", "question_id"),
                                                 ("author_id", "users", "user_id"))
    assert schema.foreign_keys_of("follows") == (("follower_id", "users", "user_id"),
                                                 ("followee_id", "users", "user_id"))
    assert schema.foreign_keys_of("users") == (("found_via", "users", "user_id"),)
    assert schema.foreign_keys_of("questions") == ()
    # 多态外键（contents.owner_id）与文档没写 REFERENCES 的 pins.source_pin_id 都不许偷偷加
    assert schema.foreign_keys_of("contents") == ()
    assert schema.foreign_keys_of("pins") == (("author_id", "users", "user_id"),)


# ---------------------------------------------------------------- 设计文档 §3 ↔ 真表 对拍

def _spec_sql_block(text: str) -> str:
    """§3 里**所有** ```sql 代码块拼起来。找不到就大声炸，不静默返回空串。

    为什么不是"第一个块"：§3 把建表与建索引分成了两个块（中间夹着一段解释"两个方向的
    索引都是必须的"）。只取第一块会得到"索引清单为空"，而对拍那一步会**恒真**——
    这正是"解析器写错 ⇒ 用例失去意义"的典型形态，所以下面另有一条用例先钉住解析器。
    """
    heading = "# 3. 模式"
    assert heading in text, f"设计文档里找不到 {heading!r}——改标题就要改这里（{SPEC_PATH}）"
    start = text.index(heading)
    stop = text.find("# 4.", start)
    section = text[start:stop if stop != -1 else len(text)]
    blocks = re.findall(r"```sql(.*?)```", section, re.S)
    assert blocks, f"§3 里一个 ```sql 块都没有（{SPEC_PATH}）"
    return "\n".join(blocks)


def _split_top_level(text: str) -> list[str]:
    """按**最外层**逗号切分——`PRIMARY KEY (a, b)` 与 `CHAR(32)` 里的逗号不算。"""
    items, depth, current = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            items.append("".join(current))
            current = []
        else:
            current.append(ch)
    items.append("".join(current))
    return [" ".join(item.split()) for item in items if item.strip()]


def _ident_list(text: str) -> tuple[str, ...]:
    """`PRIMARY KEY (a, b)` / `UNIQUE (a)` → `("a", "b")`。"""
    start, end = text.index("("), text.rindex(")")
    return tuple(part for part in
                 (" ".join(p.split()) for p in text[start + 1:end].split(",")) if part)


_BASE_TYPE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*\s*(?:\(\s*\d+\s*\))?)")


def _parse_column(flat: str) -> tuple[str, str, bool, str | None]:
    """一列（`created_at INTEGER NOT NULL`）→ `(名, 裸类型, 是否 NOT NULL, 默认值)`。"""
    col, _, rest = flat.partition(" ")
    match = _BASE_TYPE.match(rest)
    assert match, f"设计文档里的这一列读不出类型：{flat!r}"
    base = match.group(1).replace(" ", "")
    rest_upper = rest.upper()
    default = re.search(r"\bDEFAULT\s+(\S+)", rest)
    return col, base, "NOT NULL" in rest_upper, default.group(1) if default else None


def _spec_schema() -> dict:
    """把文档 §3 的 DDL 解析成与 `store` 真表**同一个形状**，好直接相等比较。"""
    doc = SPEC_PATH.read_text(encoding="utf-8")
    # 行注释（`-- ...`）里有关键词，先剥掉，否则每一列的注释都会被当成约束
    sql = "\n".join(line.split("--")[0] for line in _spec_sql_block(doc).splitlines())
    tables: dict[str, dict] = {}
    for match in re.finditer(r"CREATE TABLE\s+(\w+)\s*\((.*?)\)\s*;", sql, re.S):
        name, inner = match.group(1), match.group(2)
        columns: list[tuple[str, str, bool, str | None]] = []
        primary_key: tuple[str, ...] = ()
        uniques: set[tuple[str, ...]] = set()
        foreign_keys: set[tuple[str, str, str]] = set()
        for item in _split_top_level(inner):
            upper = item.upper()
            if upper.startswith("PRIMARY KEY"):
                primary_key = _ident_list(item)
                continue
            if upper.startswith("UNIQUE"):
                uniques.add(_ident_list(item))
                continue
            assert not upper.startswith("FOREIGN KEY"), f"表级外键还没见过：{item!r}"
            col, base, notnull, default = _parse_column(item)
            if "PRIMARY KEY" in upper:
                primary_key = (col,)
            if "UNIQUE" in upper:
                uniques.add((col,))
            ref = re.search(r"\bREFERENCES\s+(\w+)\s*\(\s*(\w+)\s*\)", item)
            if ref:
                foreign_keys.add((col, ref.group(1), ref.group(2)))
            columns.append((col, base, notnull, default))
        tables[name] = {"columns": tuple(columns), "primary_key": primary_key,
                        "uniques": frozenset(uniques),
                        "foreign_keys": frozenset(foreign_keys)}
    return tables


def _spec_indexes() -> dict:
    doc = SPEC_PATH.read_text(encoding="utf-8")
    sql = "\n".join(line.split("--")[0] for line in _spec_sql_block(doc).splitlines())
    return {name: (table, _ident_list(f"({cols})"))
            for name, table, cols in re.findall(
                r"CREATE INDEX\s+(\w+)\s+ON\s+(\w+)\s*\(([^)]*)\)", sql)}


def _live_schema(store: RelationalStore) -> dict:
    """用 `PRAGMA` 把**真的建出来的表**读回来，形状与 `_spec_schema()` 相同。"""
    tables: dict[str, dict] = {}
    names = [row["name"] for row in store.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    for name in names:
        columns, pk_pairs = [], []
        for row in store.execute(f"PRAGMA table_info({name})"):
            columns.append((row["name"], row["type"], bool(row["notnull"]),
                            row["dflt_value"]))
            if row["pk"]:
                pk_pairs.append((row["pk"], row["name"]))
        uniques = set()
        for row in store.execute(f"PRAGMA index_list({name})"):
            if row["origin"] == "u":  # 'pk' 的自动索引不是 UNIQUE 约束
                uniques.add(tuple(info["name"] for info in
                                  store.execute(f"PRAGMA index_info({row['name']})")))
        tables[name] = {
            "columns": tuple(columns),
            "primary_key": tuple(col for _, col in sorted(pk_pairs)),
            "uniques": frozenset(uniques),
            "foreign_keys": frozenset(
                (row["from"], row["table"], row["to"])
                for row in store.execute(f"PRAGMA foreign_key_list({name})")),
        }
    return tables


def _live_indexes(store: RelationalStore) -> dict:
    out = {}
    for name in list(_live_schema(store)):
        for row in store.execute(f"PRAGMA index_list({name})"):
            if row["origin"] == "c":  # 显式 CREATE INDEX 的；'u'/'pk' 是约束自带的
                out[row["name"]] = (name, tuple(
                    info["name"] for info in
                    store.execute(f"PRAGMA index_info({row['name']})")))
    return out


def test_the_design_doc_parser_itself_reads_the_documented_values():
    """先钉住解析器：它要是"什么都没解析出来"，上面那条对拍就恒真了。

    这里的期望值是**从文档抄下来的具体值**（不是从 `schema` 推出来的），
    所以解析器坏掉、文档被改动、或者 `schema` 漂移，三条路都会红。
    """
    doc = _spec_schema()
    assert tuple(doc) == ("users", "questions", "answers", "articles",
                          "pins", "follows", "contents", "comments")
    assert doc["users"]["columns"][0] == ("user_id", "CHAR(32)", False, None)
    assert doc["answers"]["columns"][11] == ("comment_count", "INTEGER", True, "0")
    assert doc["answers"]["columns"][8] == ("voteup_count", "INTEGER", False, None)
    assert doc["follows"]["primary_key"] == ("follower_id", "followee_id")
    assert doc["contents"]["uniques"] == frozenset({("owner_type", "owner_id")})
    assert doc["users"]["uniques"] == frozenset({("url_token",)})
    assert doc["answers"]["foreign_keys"] == frozenset(
        {("question_id", "questions", "question_id"), ("author_id", "users", "user_id")})
    # **`comments` 的刻意不对称**（2026-10-02）：`author_id` 有外键、`answer_id` **没有** ✓。
    # 钉住它是因为它是**取舍**，不是漏写 ✗ —— 理由写在文档 §3 那段里（评论按回答 id
    # 独立抓来，而那条回答可能没被装载 ⇒ 设了会让整批评论一起失败 ✗）。
    # 哪天有人"顺手补齐"这条外键，这里要红 ✓。
    assert doc["comments"]["foreign_keys"] == frozenset({("author_id", "users", "user_id")})
    assert doc["comments"]["primary_key"] == ("comment_id",)
    assert len(_spec_indexes()) == 10
    assert _spec_indexes()["idx_answers_voteup"] == ("answers", ("voteup_count",))
    assert _spec_indexes()["idx_follows_followee"] == ("follows", ("followee_id",))
    assert _spec_indexes()["idx_comments_answer"] == ("comments", ("answer_id",))


def test_every_column_type_is_the_bare_type_from_the_design_doc():
    """`column_type()` 给的必须是**裸类型**（G1）。

    计划原文把 `PRIMARY KEY` 写进了类型串，于是 `column_type("users", "user_id")`
    返回 `"CHAR(32) PRIMARY KEY"`，与它自己的用例冲突；而"每个调用方自己剥一次约束"
    迟早会剥出两种结果。
    """
    doc = _spec_schema()
    for table, info in doc.items():
        assert tuple(schema.TABLES[table]) == tuple(c for c, *_ in info["columns"]), table
        for name, base, notnull, default in info["columns"]:
            declared = schema.column_type(table, name)
            found = re.search(r"\bDEFAULT\s+(\S+)", declared)
            assert declared.split()[0] == base, (table, name, declared, base)
            assert ("NOT NULL" in declared) == notnull, (table, name, declared)
            assert (found.group(1) if found else None) == default, (table, name, declared, default)


def test_the_created_tables_match_the_design_doc_exactly(tmp_path):
    """**本文件的核心**：把真表读回来，与文档 §3 逐列对拍。

    比的是 `PRAGMA` 读回来的东西，不是 `schema` 的字典——所以它同时证明
    "字典对"和"建表语句真的按字典建了"（少了主键、外键、`NOT NULL`、默认值都会红）。
    """
    with RelationalStore(tmp_path / "db.sqlite") as store:
        store.create_schema()
        live, live_indexes = _live_schema(store), _live_indexes(store)
    assert live == _spec_schema()
    assert live_indexes == _spec_indexes()


# ---------------------------------------------------------------- create_schema 的幂等与约束
#
# 计划原文没有给 `store.py` **任何** 用例——建表、事务、`explain` 全是没被调用的代码。

def test_create_schema_is_idempotent_and_keeps_the_data(tmp_path):
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
        first = (_live_schema(store), _live_indexes(store))
        store.execute("INSERT INTO users(user_id, detail_state, depth) VALUES (?, ?, ?)",
                      ("a" * 32, "full", 0))
        store.commit()
        store.create_schema()  # 第二次：不许炸，也不许动已经有的东西
        second = (_live_schema(store), _live_indexes(store))
        kept = store.execute("SELECT count(*) FROM users").fetchone()[0]
    assert second == first
    assert kept == 1
    assert _count(path, "SELECT count(*) FROM users") == 1


def test_create_schema_is_idempotent_on_a_reopened_database(tmp_path):
    """第二次是**新连接**——即"关掉再打开"这条真实路径。"""
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
    with RelationalStore(path) as store:
        store.create_schema()
        assert _live_schema(store) == _spec_schema()
        assert _live_indexes(store) == _spec_indexes()


def test_the_foreign_keys_are_really_enforced(tmp_path):
    """建表写了 `REFERENCES` **且** 连接上开了 `foreign_keys`，两个都要有才算数。

    `pytest.raises` 里匹配 `FOREIGN KEY` 是关键：不匹配的话，"因为 NOT NULL 而失败"
    也会让这条用例绿——那是另一回事。
    """
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
        insert_answer = ("INSERT INTO answers(answer_id, question_id, author_id, "
                         "body_text, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)")
        # 悬空外键：question 与 author 都不存在
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            store.execute(insert_answer, (1, 999, "b" * 32, "正文", 0, 0))
        # 补上行之后就插得进去——证明上一条炸的确实是外键，不是别的原因
        store.execute("INSERT INTO users(user_id, detail_state, depth) VALUES (?, ?, ?)",
                      ("b" * 32, "full", 0))
        store.execute("INSERT INTO questions(question_id, title) VALUES (?, ?)", (999, "题"))
        store.execute(insert_answer, (1, 999, "b" * 32, "正文", 0, 0))
        store.commit()
        assert store.execute("SELECT count(*) FROM answers").fetchone()[0] == 1


def test_a_follow_edge_to_a_user_without_a_row_is_rejected(tmp_path):
    """这条正是 Task 2 的实测坑：关注边会指向"只在列表里出现过"的用户。

    计划把"必须先为边的端点补行"写成了注意事项，但如果表上没有外键（G2），
    悬空边会**静默入库**——不报错，只是数据慢慢变脏。
    """
    with RelationalStore(tmp_path / "db.sqlite") as store:
        store.create_schema()
        store.execute("INSERT INTO users(user_id, detail_state, depth) VALUES (?, ?, ?)",
                      ("c" * 32, "list", 0))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            store.execute("INSERT INTO follows(follower_id, followee_id) VALUES (?, ?)",
                          ("c" * 32, "d" * 32))  # followee 没有 users 行


def test_self_referential_found_via_is_enforced(tmp_path):
    """`users.found_via` 指向 `users` 自己——自反外键是最容易被漏掉的一条。"""
    with RelationalStore(tmp_path / "db.sqlite") as store:
        store.create_schema()
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            store.execute(
                "INSERT INTO users(user_id, detail_state, depth, found_via) "
                "VALUES (?, ?, ?, ?)", ("e" * 32, "list", 1, "f" * 32))


# ---------------------------------------------------------------- 事务
#
# 提交/回滚都到**另一个连接**上核对：只看同一个连接里的 SELECT，读到的可能只是它自己的
# 未提交视图，"其实没提交"也会绿。

def _count(path: Path, sql: str, params=()) -> int:
    con = sqlite3.connect(path)
    try:
        return con.execute(sql, params).fetchone()[0]
    finally:
        con.close()


def _insert_user(store: RelationalStore, uid: str) -> None:
    store.execute("INSERT INTO users(user_id, detail_state, depth) VALUES (?, ?, ?)",
                  (uid, "full", 0))


def test_transaction_commits_on_success(tmp_path):
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
        with store.transaction() as tx:
            assert tx is store  # `__enter__` 的契约：交出 store 本身，好写 `with ... as s`
            _insert_user(store, "1" * 32)
    assert _count(path, "SELECT count(*) FROM users") == 1


def test_transaction_rolls_back_on_exception_and_does_not_swallow_it(tmp_path):
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
        _insert_user(store, "2" * 32)
        store.commit()
        # 括号里那条 `pytest.raises` 同时钉住两件事：回滚**和**异常继续往外传
        # （`__exit__` 返回 True 的话这里会变成 DID NOT RAISE）。
        with pytest.raises(RuntimeError, match="boom"):
            with store.transaction():
                _insert_user(store, "3" * 32)
                raise RuntimeError("boom")
    assert _count(path, "SELECT count(*) FROM users") == 1
    assert _count(path, "SELECT count(*) FROM users WHERE user_id = ?", ("3" * 32,)) == 0


def test_executemany_then_explicit_rollback_leaves_nothing(tmp_path):
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
        store.executemany(
            "INSERT INTO users(user_id, detail_state, depth) VALUES (?, ?, ?)",
            [(f"{i:032d}", "list", 0) for i in range(5)])
        assert _count(path, "SELECT count(*) FROM users") == 0  # 还没提交
        store.commit()
        assert _count(path, "SELECT count(*) FROM users") == 5
        store.executemany(
            "INSERT INTO users(user_id, detail_state, depth) VALUES (?, ?, ?)",
            [(f"{i:032d}", "list", 0) for i in range(5, 8)])
        store.rollback()
    assert _count(path, "SELECT count(*) FROM users") == 5


def test_the_context_manager_closes_the_connection(tmp_path):
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
        con = store._con
    with pytest.raises(sqlite3.ProgrammingError):
        con.execute("SELECT 1")


def test_parent_directories_are_created(tmp_path):
    """`RelationalStore` 自己 `mkdir(parents=True)`——段存储也这么做，理由是同一个：
    调用方不该为了"目录还不存在"先写三行样板。"""
    nested = tmp_path / "a" / "b" / "db.sqlite"
    assert not nested.parent.exists()
    with RelationalStore(nested) as store:
        store.create_schema()
    assert nested.exists()


def test_explain_reports_the_index_the_planner_will_use(tmp_path):
    """`EXPLAIN QUERY PLAN` 的封装：只留人读的那一列（`row[-1]`），且它**不执行**查询。

    **用新连接**是刻意的，也是计划里记的那条实测坑：同一个连接在做完 schema 变更之后
    `EXPLAIN QUERY PLAN` 会给出陈旧计划。这里建完表就关掉重开，正是为了不踩它。
    """
    path = tmp_path / "db.sqlite"
    with RelationalStore(path) as store:
        store.create_schema()
    with RelationalStore(path) as store:
        store.executemany(
            "INSERT INTO users(user_id, detail_state, depth) VALUES (?, ?, ?)",
            [(f"{i:032d}", "full", 0) for i in range(200)])
        store.executemany(
            "INSERT INTO questions(question_id, title) VALUES (?, ?)",
            [(i, f"题 {i}") for i in range(200)])
        store.executemany(
            "INSERT INTO answers(answer_id, question_id, author_id, body_text, "
            "created_at, updated_at, voteup_count) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(i, i, f"{i:032d}", "正文", 0, 0, i * 10) for i in range(200)])
        store.commit()
        plan = store.explain("SELECT answer_id FROM answers WHERE voteup_count > ?", (500,))
        scan = store.explain("SELECT answer_id FROM answers WHERE body_text = ?", ("正文",))
        # 副作用：`EXPLAIN QUERY PLAN` 不执行查询，所以计数没变
        assert store.execute("SELECT count(*) FROM answers").fetchone()[0] == 200
    # 钉住**整行**而不是"包含索引名"：`row[-1]` 被写成 `row[0]`（返回值列错）要红，
    # 返回整行 tuple 也要红——"包含 idx_answers_voteup"这种弱断言两种都放过去。
    assert plan == ["SEARCH answers USING INDEX idx_answers_voteup (voteup_count>?)"], plan
    # 反面：没有索引的列必须是全表扫。少了这条，`explain()` 恒返同一句话也会绿。
    assert scan == ["SCAN answers"], scan
