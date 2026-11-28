"""SQLite 真值源（spec §8）。

**它只算真值，不参与被测代码。** 这一路我们靠"不复用被测代码一行"抓出过真问题
（多段归并漏 top-k 是拿裸字节重算抓到的；线 4 的连接执行器是拿 SQLite 自己的结果
逐行对拍验证的），所以 SQLite 留在测试里是**净收益**，不是历史包袱。

## 它自己也要被测

一个算错的 oracle 会让所有对拍变成"两条路一样错"。所以下面那几条用例拿**手工算出来的**
小结果核对它，而不是拿被测代码核对它（判据原则第 4 条）。

## 这份 oracle 与 `relational/translate.py` 的关系：**不复用**

`translate.to_sql` 渲染的是 `表.列` 那套名字（复数、主键叫 `answer_id`），而且要过
`schema.column_type` 的校验；而这里倒进来的是 `MultiModelStore` 的行（kind 单数、
主键列叫 `src_id`）。要让 `translate` 能用，就得把谓词文本里的表名改写一遍——那是
**在一个 oracle 里做被测代码要做的事**，正好把"独立真值"这件事毁掉。所以这里的渲染器
**自己写**（30 行，只管 SQL 文本，不含任何判定逻辑）：`Or`/`Not`/`And` 的语义由
SQLite 自己算，这才是对拍的意义。

**Task 10 先用上了它**（计划把它排在 Task 14 的 Step 1）：Task 10 的验收要"与 SQLite
oracle 逐行相同（含 AND/OR/NOT/IN）"，没有它那一条就落不下来。Task 14 可以直接用，
只是别把它变成"被测代码的第二条路"。
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import EdgeOp, RowOp
from sentidb.predicate import And, Compare, InSet, Not, Or, parse, Contains
from sentidb.relational import loader
from sentidb.relational.store import RelationalStore

#: 倒进来的行段里**无条件存在**的那一列（`MultiModelStore.PK_COLUMN`）。
#: 写死在这里而不是 import 被测模块：oracle 连"主键叫什么"都不该问被测代码。
PK = "src_id"


class SqliteOracle:
    """把行倒进一个内存 SQLite，再让 SQLite 自己算谓词的真值。"""

    def __init__(self, table: str = "answer") -> None:
        self.table = table
        self._con = sqlite3.connect(":memory:")
        self._columns: tuple[str, ...] | None = None

    # ------------------------------------------------------------ 装数据

    def load(self, rows, columns) -> "SqliteOracle":
        """**换掉**这份数据（与 `put_row` 的"同一个身份写第二遍是换掉"同一个口径：
        攒着不清会让"两次装载"变成一次静默的并集）。

        `rows` 里每一项可以是 dict（键就是列名），也可以是与 `columns` 对位的元组/列表。
        某一列没给的行走 NULL——**SQL 的三值逻辑是这里的真值**，见
        `tests/test_executor.py::test_a_row_missing_the_column_is_reported_instead_of_treated_as_null`。
        """
        self._columns = tuple(columns)
        if PK not in self._columns:
            raise ValueError(f"倒进来的行段必须有 {PK} 这一列（它是身份），收到：{self._columns}")
        quoted = ", ".join(f'"{name}"' for name in self._columns)
        marks = ", ".join("?" for _ in self._columns)
        self._con.execute(f'DROP TABLE IF EXISTS "{self.table}"')
        # **不声明列类型**（BLOB 亲和）：倒进来的值原样参与比较。声明 INT 会让 SQLite 把
        # 文本 '0001' 静默变成整数 1 —— 那正是线 4 关于亲和性那条裁定的现场，
        # oracle 不该再踩一次（踩了就会给出一个"和被测代码不一样、但也不是真值"的答案）。
        self._con.execute(f'CREATE TABLE "{self.table}" ({quoted})')
        for row in rows:
            values = [row.get(name) for name in self._columns] if isinstance(row, dict) \
                else list(row)
            if len(values) != len(self._columns):
                raise ValueError(
                    f"一行有 {len(values)} 个值，而列有 {len(self._columns)} 个：{row!r}")
            self._con.execute(
                f'INSERT INTO "{self.table}" ({quoted}) VALUES ({marks})', values)
        self._con.commit()
        return self

    @classmethod
    def from_store(cls, store, kind: str = "answer") -> "SqliteOracle":
        """从 `MultiModelStore` 倒一份数据。

        **只读行段**（`all_rows`：事实来源），不调它的执行器、也不调它的索引 ——
        "oracle 参与被测代码"这句话一旦破了，对拍就只剩"两条路一样错"。
        """
        pairs = store.all_rows(kind)
        rows = [row for _key, row in pairs]
        columns: list[str] = [PK]
        for row in rows:
            for name in row:
                if name not in columns:
                    columns.append(name)
        return cls(kind).load(rows, tuple(columns))

    # ------------------------------------------------------------ 问真值

    def query(self, node) -> list:
        """谓词（文本或 AST）→ 满足的行**主键列表**（顺序 = SQLite 给的顺序）。"""
        if self._columns is None:
            raise ValueError("oracle 里还没有数据：先 load(...) 或 from_store(...)")
        if isinstance(node, str):
            node = parse(node)
        params: list = []
        where = _where_sql(node, self.table, params)
        sql = f'SELECT "{PK}" FROM "{self.table}" WHERE {where}'
        return [row[0] for row in self._con.execute(sql, params)]

    def close(self) -> None:
        self._con.close()


def _where_sql(node, table: str, params: list) -> str:
    """谓词 AST → SQL 文本（**参数化**，值一律走 `?`）。

    括号规则与 `translate._render` 同源（每个子表达式由父结点包一层），但**不是同一份代码**
    —— oracle 的独立性比"少写十行"重要。

    空 `in []` 是一个**边界**：SQLite 的 `x IN ()` 是语法错误，而谓词语言的语义是明确的
    （`in []` = 谁也不匹配、`not in []` = 全匹配，见 `predicate.InSet` 的 docstring），
    所以这里渲染成 `1 = 0` / `1 = 1`。
    """
    if isinstance(node, And):
        return " AND ".join(f"({_where_sql(p, table, params)})" for p in node.parts)
    if isinstance(node, Or):
        return " OR ".join(f"({_where_sql(p, table, params)})" for p in node.parts)
    if isinstance(node, Not):
        return f"NOT ({_where_sql(node.child, table, params)})"
    if isinstance(node, Contains):
        # 子串匹配：`LIKE '%text%'`，text 走参数绑定。
        # `_` 与 `%` 是 LIKE 的通配符，**必须转义**——否则 `contains "a_b"`
        # 会连 `axb` 一起匹配，两次查询的答案就悄悄不同。
        column = _column_of(node.field, table)
        params.append(
            "%" + str(node.text).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        return f'"{column}" LIKE ? ESCAPE \'\\\''
    if isinstance(node, (Compare, InSet)):
        column = _column_of(node.field, table)
        if isinstance(node, Compare):
            params.append(node.value)
            return f'"{column}" {_OP[node.op]} ?'
        if not node.values:
            return "1 = 1" if node.negated else "1 = 0"
        params.extend(node.values)
        marks = ", ".join("?" for _ in node.values)
        return f'"{column}" {"NOT IN" if node.negated else "IN"} ({marks})'
    raise ValueError(f"oracle 不认识这类节点：{type(node).__name__}")


#: 与 `translate._OP` 同一套（`==`/`=` 与 `!=`/`<>` 各自映到同一个 SQL 运算符）。
_OP = {"=": "=", "==": "=", "!=": "<>", "<>": "<>",
       "<": "<", "<=": "<=", ">": ">", ">=": ">="}


def _column_of(field: str, table: str) -> str:
    if not isinstance(field, str) or field.count(".") != 1:
        raise ValueError(f"oracle 只收 表.列 形式的字段，收到 {field!r}")
    got, column = field.split(".", 1)
    if got != table:
        raise ValueError(
            f"谓词引用的表是 {got!r}，而这份 oracle 装的是 {table!r} 的行——"
            f"对不上的话对拍就是拿别的东西当真值")
    return column


# ---------------------------------------------------------------- oracle 自检
#
# **拿手工算出来的结果核对它**（不是拿被测代码核对它）：下面几条的期望值全部是手写的。

def test_the_oracle_itself_is_right_on_hand_computed_cases():
    o = SqliteOracle()
    o.load([(1, 10), (2, 200), (3, 150)], ("src_id", "voteup_count"))
    assert sorted(o.query("answer.voteup_count > 100")) == [2, 3]
    assert sorted(o.query("answer.voteup_count > 100 and answer.voteup_count < 200")) == [3]
    assert sorted(o.query("answer.voteup_count > 150 or answer.voteup_count < 20")) == [1, 2]
    assert sorted(o.query("not answer.voteup_count = 150")) == [1, 2]
    assert sorted(o.query("answer.voteup_count in [10, 150]")) == [1, 3]
    assert sorted(o.query("answer.voteup_count not in [10, 150]")) == [2]
    o.close()


def test_the_oracle_treats_an_empty_in_list_as_nobody_and_everybody():
    """`in []` = 谁也不匹配；`not in []` = 全匹配（与 `predicate.InSet` 同口径）。"""
    o = SqliteOracle()
    o.load([(1, 10), (2, 200)], ("src_id", "voteup_count"))
    assert o.query("answer.voteup_count in []") == []
    assert sorted(o.query("answer.voteup_count not in []")) == [1, 2]
    o.close()


def test_the_oracle_refuses_a_predicate_about_another_table():
    """**对拍的前提交给判据**：装的是 `answer` 的行，就别拿 `question` 的谓词问它。"""
    o = SqliteOracle()
    o.load([(1, 10)], ("src_id", "voteup_count"))
    with pytest.raises(ValueError, match="引用的表是 'question'"):
        o.query("question.voteup_count > 1")
    o.close()


def test_the_oracle_refuses_to_answer_before_any_data_landed():
    o = SqliteOracle()
    with pytest.raises(ValueError, match="还没有数据"):
        o.query("answer.voteup_count > 1")
    o.close()


def test_the_oracle_load_replaces_instead_of_accumulating():
    """**换掉**，不是攒着：攒着会让第二次装载静默变成并集（同一个身份两条行）。"""
    o = SqliteOracle()
    o.load([(1, 10)], ("src_id", "voteup_count"))
    o.load([(2, 200)], ("src_id", "voteup_count"))
    assert sorted(o.query("answer.voteup_count >= 0")) == [2]
    o.close()


# ============================================================================
# Task 14：`loader` 的**第二条写入路径**（`MultiModelStore`）的四条迁移判据
# ============================================================================
#
# 这里用的是**合成夹具**（快、随代码一起演进）：真数据那一条在
# `scripts/migrate_line5_task14.py`（10 MB 真库 + 7410 次 `put()`，跑一次几分钟），
# 它打的是同一批读数。
#
# **四条判据，每一条都要能区分对错**——所以每一条下面都写清了"什么样的错实现过不了它"：
#
# 1. 七张表行数逐表相同 —— 挡住"少装一批"；**但挡不住正文被截断**（G6 的现场），
#    所以还有第 3 条。
# 2. 抽一条实体的各投影都在（`verify(key)`）—— 挡住"只倒了行、没落向量"。
# 3. 逐行相同（与另一个引擎）—— 挡住"行数对、值错"（这正是 G6 那一类）。
# 4. `put` 的调用次数 == 实体数 —— 挡住"把新库挂到旧段表上"（那样 `put` 一次都不会被调），
#    也挡住"一条记录一次 `put`"（那样同一个身份会被写好几遍）。

_MIG_RAW = None          # 由 `_migration_fixture()` 填，只建一次


def _write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _migration_raw(tmp_path):
    """一个最小的 `raw/`：覆盖七张表、三条提取规则与外键补行的三种端点。

    与 `tests/test_relational_loader.py` 里那份**同源**（同样的文件、同样的值），
    这样两条写入路径的读数可以直接比。
    """
    raw = tmp_path / "raw"
    raw.mkdir()
    # `headline` 是**列表投影里唯一一个"只在列表页出现"的文本列**：第一版 `_mm_users`
    # 漏了它，夹具（列表项没有 headline）**看不出来**，是真库尺度那条对拍抓到的
    # （3690 个用户里有 3 个的用户行 headline 被静默丢成 NULL，而七张表行数一个不差）。
    _write_json(raw / "u1__followees_p0.json",
                {"data": [{"id": "u2", "name": "被关注的人", "headline": "被关注的人的签名"}]})
    _write_json(raw / "u1__profile_p0.json", {"id": "u1", "url_token": "u1", "name": "我",
                                              "follower_count": 7, "answer_count": 3,
                                              "vip_info": {"is_vip": True}})
    _write_json(raw / "a1__answer_detail_p0.json",
                {"id": 7, "content": "<p>详情版正文更长一些</p>", "created_time": 100,
                 "updated_time": 200, "voteup_count": 5, "comment_count": 3,
                 "reaction": {"statistics": {"like_count": 1, "favorites": 2}},
                 "question": {"id": 5, "title": "题", "created": 1, "updated_time": 2},
                 "author": {"id": "u3", "name": "作者"}})
    _write_json(raw / "a2__answer_detail_p0.json",
                {"id": 8, "content": "<p>短</p>", "created_time": 1, "updated_time": 2,
                 "question": {"id": 5, "title": "题（第二版）"}, "author": {"id": "u3"}})
    # 回答 12：**正文是空的**。它是"派生 `contents` 必须丢掉空正文"这条口径的现场——
    # 少了它，`contents_rows` 里那句 `if not body: continue` 一次都不会被问到
    # （变异 M03 实测就是**逃生**的，见 `scripts/mutation_line5_task14_migration.py`）。
    _write_json(raw / "a3__answer_detail_p0.json",
                {"id": 12, "content": "", "created_time": 5, "updated_time": 6,
                 "question": {"id": 6, "title": "空正文那题"}, "author": {"id": "u3"}})
    _write_json(raw / "u1__answers_p0.json",
                {"data": [{"id": 7, "content": "<p>列表版被截断的正文</p>"},
                          {"id": 8, "content": "<p>列表版更长的一段正文</p>"}]})
    _write_json(raw / "u1__articles_p0.json",
                {"data": [{"id": 9, "title": "文章", "excerpt": "摘要",
                           "author": {"id": "u4"}, "created": 3, "updated": 4}]})
    _write_json(raw / "u1__pins_p0.json",
                {"data": [{"id": 11, "author": {"id": "u5"},
                           "content": [{"own_text": "块一"}, {"content": "块二"}]}]})
    return raw


def _migrated(tmp_path):
    """跑一次迁移，返回 `(store, 调用计数, raw_dir, 载入读数)`。

    `put` / `put_row` / `put_edge` / `put_many` 的调用次数**在实例上换掉绑定方法**数出来：
    载入器自己返回的那个 `counts["puts"]` 是"实现自己说的"，判据要的是**外面看得见的**。

    ## 这台仪器改过两次口径（口径史本身就是证据）

    | 口径 | 生效于 | 为什么 |
    |---|---|---|
    | 只数 `put` | Task 14 | 那时每个实体都走 `put` |
    | **加上 `put_row`** | Task 19 裁定① | 一条**没有文本**的实体不欠向量投影，装载器走 `put_row`（它 docstring 的原话是"**这一条也是一次提交**"）。只数 `put` 的话，夹具里那条空正文回答（answer 12）会让读数从 12 掉到 11——那是**仪器漏了一条路**，不是判据变了 |
    | **再加上批里的项**（`batch_put` / `batch_row` / `batch_edge`） | Task 17 批提交 | 装载改走 `put_many`（实体一批、边一批）⇒ 落到**调用**上的计数会变成 0，而"一个实体一次提交"这条判据在批里问的是"**每一项都是一个实体**" ⇒ 计数必须落到**项**上 |

    `commits` 数的是**提交点被替换了几次**（`_write_commit`）：它是"批到底有没有真的
    批起来"唯一不可伪造的读数——数据对了、`verify()` 全绿，一个"逐个提交"的实现照样全绿。

    ⚠️ **口径必须与 `scripts/migrate_line5_task14.py` 的 `counting_store` 逐字相同**：
    两边数的是同一件事（"每一个实体都经过一次『写一个实体』的入口"），而**两处不会
    同时被跑**（这一处在默认套件里，那一处在真库尺度那条路上）⇒ **分叉了不会有任何
    东西报出来**，直到下一次有人在真库上跑那条判据、看到一个与套件里不一样的读数为止。
    **数错一边就会得出相反的结论**（一边绿一边红，而两边都"有判据"）。
    """
    raw = _migration_raw(tmp_path)
    store = loader.create_multimodel_store(tmp_path / "mm")
    calls = {"put": 0, "put_row": 0, "put_edge": 0,
             "batch_put": 0, "batch_row": 0, "batch_edge": 0, "commits": 0}
    real_put, real_row, real_edge = store.put, store.put_row, store.put_edge
    real_many = store.put_many

    def put(*args, **kwargs):
        calls["put"] += 1
        return real_put(*args, **kwargs)

    def put_row(*args, **kwargs):
        calls["put_row"] += 1
        return real_row(*args, **kwargs)

    def put_edge(*args, **kwargs):
        calls["put_edge"] += 1
        return real_edge(*args, **kwargs)

    def put_many(operations, *args, **kwargs):
        ops = list(operations)
        for op in ops:
            if isinstance(op, EdgeOp):
                calls["batch_edge"] += 1
            elif isinstance(op, RowOp):
                calls["batch_row"] += 1
            else:
                calls["batch_put"] += 1
        return real_many(ops, *args, **kwargs)

    # **提交点的计数器最后装**：`create_multimodel_store` 自己已经落过一个空提交点。
    real_commit = store._write_commit

    def write_commit(committed):
        calls["commits"] += 1
        return real_commit(committed)

    store.put = put
    store.put_row = put_row
    store.put_edge = put_edge
    store.put_many = put_many
    store._write_commit = write_commit
    counts = loader.load_all(store, raw)
    return store, calls, raw, counts


def test_the_migration_fills_the_same_seven_tables(tmp_path):
    """判据 1：七张表的行数。期望值是**手写的**（从 `tests/test_relational_loader.py`
    那份同源夹具抄下来的），不是从迁移结果反推的。

    挡得住：少装一批回答/文章/想法、外键补行少补一个端点、`contents` 少算一类。
    **挡不住**：行数一个不差而某一列的值错了（G6：14 条正文被静默截断）——那是第 3 条。
    """
    store, _calls, _raw, counts = _migrated(tmp_path)
    assert {name: counts[name] for name in
            ("users", "questions", "answers", "articles", "pins", "follows",
             "contents")} == {"users": 5, "questions": 2, "answers": 3, "articles": 1,
                             "pins": 1, "follows": 1, "contents": 4}
    # 两个正面读数：一条边真的进了边段、四个**非空**正文真的进了派生表。
    # 回答 12 的正文是空串 ⇒ **不进** `contents`（少这一步它就是 5 条，变异 M03 会活下来）。
    assert store.edge_count("follow") == 1
    assert len(loader.contents_rows(store)) == 4
    store.close()


def test_the_two_write_paths_produce_row_identical_tables(tmp_path):
    """判据 3（对拍版）：**逐行相同**，对着另一条写入路径产出的真表。

    `foreign_key_violations` 的替代物是 `verify()`，但那是**另一种读数**
    （`gaps`，不是一组行），所以这里不搬旧用例，而是**另起一条**：
    拿 `data/relational.db` 的现场（同一个 `RelationalStore` + 同一个 `raw/`）
    当真值，逐表、逐列对拍。

    **口径**：真值那一侧只走 `SELECT`（`RelationalStore.execute`），不调多模型那一侧
    的任何东西；多模型那一侧只走 `all_rows`（事实来源），不走 `scan_index`。
    两边的列名不同（SQL 那边主键叫 `answer_id`，这边叫 `src_id`），**错的抄写会在
    这里红**——映射写错了不可能两边同时错。

    这条挡住的正是判据 1 挡不住的那一类（G6）：行数一个不差而正文被截断、
    `NULL` 被整行覆盖、布尔列被写成 `True` 而不是 `1`。
    """
    mm, _calls, raw, _counts = _migrated(tmp_path)
    with RelationalStore(tmp_path / "rel.db") as sql:
        sql.create_schema()
        loader.load_all(sql, raw)
        for table, kind, pk in (("users", "user", "user_id"),
                                ("questions", "question", "question_id"),
                                ("answers", "answer", "answer_id"),
                                ("articles", "article", "article_id"),
                                ("pins", "pin", "pin_id")):
            columns = [name for name in loader.MM_SCHEMA[kind] if name != "src_id"]
            order = ", ".join(f'"{name}"' for name in columns)
            truth = {row[0]: tuple(row[1:]) for row in
                     sql.execute(f"SELECT {pk}, {order} FROM {table}")}
            mine = {row["src_id"]: tuple(row.get(name) for name in columns)
                    for _key, row in mm.all_rows(kind)}
            assert mine == truth, table
        # 派生表 `contents` 也一样逐行对拍。
        truth_contents = {row[0]: (row[1], row[2], row[3]) for row in
                          sql.execute("SELECT content_id, owner_type, owner_id, body_text"
                                      " FROM contents")}
        assert loader.contents_rows(mm) == truth_contents
    mm.close()


def test_a_migrated_entity_has_every_projection_it_owes(tmp_path):
    """判据 2：抽一条实体，**它的各投影都在**。

    挡得住：只倒了行、没落向量（那样 `verify(key)` 会报 `answer:7 缺 vector`）；
    也挡住"向量维度与已有空间不一致"（那会在 `put` 里当场报错）。
    """
    store, _calls, _raw, _counts = _migrated(tmp_path)
    for answer_id in (7, 8):
        one = store.verify(EntityKey("answer", answer_id))
        assert one.ok, str(one)
        assert one.fully_verified, str(one)
        assert list(one.gaps) == []
    # 正面读数：这条实体真的在行段与向量段里都答过话（不是"什么都没验"）。
    assert store.verify(EntityKey("answer", 7)).hits("row") == 1
    assert store.verify(EntityKey("answer", 7)).hits("vector") == 1
    whole = store.verify()
    assert whole.ok and whole.fully_verified, str(whole)
    store.close()


def test_the_migration_is_row_identical_to_the_value_the_extractor_produced(tmp_path):
    """判据 3：逐行相同。真值**手写**在这里（规则 1/2/3 的现场读数）。

    挡得住 G6 那一类（行数不差、正文被截断）：断言的是**具体字符串**，
    "取列表版"与"取详情版"在这里给出不同的值。
    """
    store, _calls, _raw, counts = _migrated(tmp_path)
    assert counts["answers_from_list"] == 1        # 夹具里恰好一条列表版更长
    bodies = {row["src_id"]: row["body_text"] for _k, row in store.all_rows("answer")}
    assert bodies == {7: "详情版正文更长一些", 8: "列表版更长的一段正文", 12: ""}
    # 回答 12 的正文是空串 ⇒ **不进**派生的 `contents`（口径与 SQL 那边
    # `WHERE body_text <> ''` 一致）。断言的是"没有它"，不是"有 4 条"。
    assert 12 not in loader.contents_rows(store)
    # 同一个问题（id=5）被两条回答带到：**先到先得**（SQL 那边是 `INSERT OR IGNORE`），
    # 所以标题是第一条回答给的那个，不是第二条的"题（第二版）"。
    assert store.get_row(EntityKey("question", 5))["title"] == "题"
    assert store.get_row(EntityKey("question", 6))["title"] == "空正文那题"
    pin = store.get_row(EntityKey("pin", 11))
    assert pin["body_text"] == "块一\n块二"
    # 资料页那一条是 `ON CONFLICT DO UPDATE` 且 SET 里只有九列：这一行由**资料页**
    # 单独带进来（u1 不在任何列表页里），所以插入分支给的那四列保持 `None`——
    # 整行覆盖成列表投影的值同样是错的，两种情况都钉在这里。
    me = store.get_row(EntityKey("user", "u1"))
    assert (me["detail_state"], me["depth"], me["follower_count"]) == ("full", 0, 7)
    assert me["answer_count"] is None
    assert me["found_via"] is None
    # 只有 id 的作者是**补行**出来的：depth=2、detail_state='list'。
    author = store.get_row(EntityKey("user", "u3"))
    assert (author["detail_state"], author["depth"], author["name"]) == ("list", 2, "作者")
    # 列表投影那三列（`url_token` / `name` / `headline`）一个都不许丢：
    # `headline` 是只在这里出现的那一个（见 `_migration_raw` 的注释）。
    listed = store.get_row(EntityKey("user", "u2"))
    assert (listed["url_token"], listed["name"], listed["headline"]) == \
        (None, "被关注的人", "被关注的人的签名")
    store.close()


def test_put_is_called_exactly_once_per_entity(tmp_path):
    """判据 4（§4.5 强约束的可观测形式）：**一次提交一次实体** ⇒ 每个实体恰好一个提交入口项。

    这一条是**唯一**能区分两种迁移做法的读数：

    * "读旧库 → 一次 `put()` 进新库" ⇒ 提交入口被调 `实体数` 次；
    * "把新库挂到旧段表上" ⇒ 被调 **0** 次（判据 1/2/3 可能全都照样过，
      因为数据确实在盘上——只是没经过统一提交那个入口）。

    也挡住"一条记录一次 `put()`"（照抄 SQL 路径的边提取边插）：那样
    `_insert_placeholder_user` 会在每个回答上再叫一次，读数会大于实体数。

    ## 口径改过两次（这条判据的第三个形态，见 `_migrated` 那张表）

    * **Task 19 起**：一条没有文本的实体不欠向量投影，装载器走 `put_row`
      ⇒ 口径从"只数 `put`"变成"**两个入口相加**"。夹具**恰好**有一条这样的实体
      （answer 12，正文是空串），所以两个数都钉死：`put_row` **恰好 1 次**、
      `put` 恰好 11 次。只断总和的话，一个"对没有文本的实体调两次"的实现照样能凑出 12。
    * **Task 17 起**：装载改走 `put_many` ⇒ 计数落到**批里的项**上（`put`/`put_row`
      因此都是 0——落到调用上的话这条判据会变成恒假）。**判据的意思一个字没变**：
      每一个实体都真的经过一次"写一个实体"的入口。同时**新增**一条读数：
      装载只换 **2** 次提交点（实体一批、边一批）——"批到底有没有真的批起来"。
    """
    store, calls, _raw, counts = _migrated(tmp_path)
    entities = 5 + 2 + 3 + 1 + 1      # users + questions + answers + articles + pins
    commits = (calls["put"] + calls["put_row"]
               + calls["batch_put"] + calls["batch_row"])
    assert commits == entities == 12
    assert calls["put_row"] + calls["batch_row"] == 1, (
        "夹具里恰好一条实体没有文本（answer 12，`body_text` 是空串）——"
        "它该走 put_row / RowOp，而不是 put(…, vector=零向量)")
    assert calls["put"] + calls["batch_put"] == entities - 1
    assert calls["put_edge"] + calls["batch_edge"] == 1
    assert counts["puts"] == commits  # 实现自己报的与外面数出来的必须一致
    assert calls["commits"] == 2, (
        f"一次装载该换 2 次提交点（实体一批、边一批），数到 {calls['commits']}——"
        f"逐条提交的实现会让这个数是 12 + 1")
    # 反面：挂到旧段表上的那种做法会让这个读数变成 0——所以断言不能写成 ">= 0"。
    assert commits > 0
    store.close()


def test_the_migration_is_idempotent_and_replaces_instead_of_appending(tmp_path):
    """跑两遍行数必须一样（`put` 的"同一个身份写第二遍是换掉"）。

    挡得住："再插一条"的实现——那样 `rows_in` 会翻倍，而按主键查只命中旧的那条。
    """
    store, calls, raw, first = _migrated(tmp_path)
    second = loader.load_all(store, raw)
    for table in ("users", "questions", "answers", "articles", "pins", "follows",
                  "contents"):
        assert first[table] == second[table], table
    written = (calls["put"] + calls["put_row"]
               + calls["batch_put"] + calls["batch_row"])
    assert written == 24                       # 第二遍又写了 12 个实体，但一行都没多
    assert calls["put_row"] + calls["batch_row"] == 2   # 那条没正文的回答第二遍照样走那一格
    assert calls["commits"] == 4, "两遍 × 2 批（实体一批、边一批）"
    assert store.get_row(EntityKey("answer", 7))["body_text"] == "详情版正文更长一些"
    store.close()

