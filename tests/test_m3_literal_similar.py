"""M3：T-03 字面检索（`contains`）+ T-04 `SIMILAR` 进关系语句。

## ① `contains`

- **甲**（`predicate.Contains` 一个 AST 节点）——不是"在关系层把某个标记偷偷译成 SQL LIKE"：
  那会造出**第二份谓词语法**，而"语法只有一处定义"是这个项目的纪律。
  代价：5 个文件各加一支（`predicate` / `relational.executor` / `relational.translate` /
  `relational.join` / `cli` 的字段遍历），每一支都只是"认这个节点"。
- 语义三条：子串（**`%`/`_` 就是普通字符**）、大小写不敏感、`None` ⇒ 不匹配。
- 三条路都得通：`mm-relational --where`、`mm-agg --where`、`--from` 的制品。

## ② `SIMILAR "…" [TOP k]`

语句里的**可选**子句：关系管道插一次向量打分，结果带 `score`、缺省按它降序。
它不是混合查询（没有图条件），所以 `RelationalStatement.wants_vectors()` 仍是 `False`，
判别键从"有没有 SIMILAR"改成"有没有 FOLLOWING / VECTOR"。
"""
from __future__ import annotations

import pytest

from sentidb import appdb
from sentidb import predicate
from sentidb import querylang
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader
from sentidb.relational import translate

DIM = 8


# ---------------------------------------------------------------- ① 节点与翻译


def test_contains_parses_and_prints_the_same_text():
    node = predicate.parse('answer.body_text contains "内卷"')
    assert isinstance(node, predicate.Contains)
    assert node.field == "answer.body_text" and node.text == "内卷"
    assert node.to_text() == 'answer.body_text contains "内卷"'


def test_contains_requires_the_keyword_and_a_quoted_string():
    """`contains` 的右端**只收字符串**：`contains 3` 是"有没有字符 3"的猜法，不是它的本义。"""
    with pytest.raises(ValueError) as exc:
        predicate.parse("answer.body_text contains 3")
    assert "字符串" in str(exc.value)
    # 不带 `contains` 的裸词仍按"这里需要比较运算符"拒（措辞不变）
    with pytest.raises(ValueError) as exc:
        predicate.parse("answer.body_text whatever 3")
    assert "比较运算符" in str(exc.value)


def test_contains_evaluation_is_a_case_insensitive_substring():
    # `evaluate(doc, …)` 只认文档字段（doc_id/source/timestamp/ts）：多表字段那条路
    # 归 `relational.executor._matches`（下面那条用例用命令行覆盖它）。
    node = predicate.parse('source contains "Nei Juan"')
    assert node.evaluate({"source": "关于 NEI JUAN 的研究"}, None) is True
    assert node.evaluate({"source": "无关"}, None) is False
    # `None` ⇒ 不匹配（doc 缺这一格时 `_field_getter` 自己会报错，那是文档那条路的契约；
    # 关系那条路上"没这一格"是 `_contains` 收到 None 的情形）
    assert node.evaluate({"source": None}, None) is False


def test_contains_does_not_treat_sql_wildcards_as_wildcards():
    """`%` / `_` 是**普通字符**：译成 `LIKE` 的话它们会变成通配符，
    筛出来一行、它其实不包含那几个字，而且不报错。"""
    node = predicate.parse('source contains "100%"')
    assert node.evaluate({"source": "涨了 100% 的人"}, None) is True
    assert node.evaluate({"source": "涨了 1000 的人"}, None) is False


def test_translate_renders_contains_without_any_literal_in_the_sql():
    """参数化：SQL 文本里**不许出现字面量**（注入面的唯一保证），且不用 `LIKE`。"""
    sql, params = translate.to_sql(predicate.parse('answers.body_text contains "内卷"'), {})
    assert sql == "instr(lower(CAST(answers.body_text AS TEXT)), ?) > 0"
    assert params == ["内卷"]
    assert "内卷" not in sql and "LIKE" not in sql.upper()


# ---------------------------------------------------------------- ① 命令行三条路


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for src, text in ((1001, "内卷研究的第一条"), (1002, "别的话题"), (1003, "内卷 与 焦虑")):
        store.put(EntityKey("answer", src),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": 5, "comment_count": 0, "created_at": src},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()
    return model


class Env:
    def __init__(self, app_db, store, cli) -> None:
        self.app_db = app_db
        self.store = store
        self.cli = cli

    def run(self, *argv: str):
        return self.cli(*argv, "--store", str(self.store), "--app-db", str(self.app_db))


@pytest.fixture
def cli(capsys, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture
def env(tmp_path, cli) -> Env:
    store = tmp_path / "store"
    _make_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    return Env(app_db, store, cli)


def _ids(out: str) -> list[str]:
    return [line.split()[0] for line in out.splitlines()
            if line and not line.startswith("#") and not line.startswith("src_id")
            and not line.startswith("answer.")]


def test_mm_relational_filters_with_contains(env):
    code, out, err = env.run("mm-relational", "--kind", "answer", "--select", "src_id",
                             "--where", 'body_text contains "内卷"')
    assert code == 0, (out, err)
    assert _ids(out) == ["1001", "1003"], out


def test_mm_agg_filters_with_contains(env):
    code, out, err = env.run("mm-agg", "--kind", "answer", "--measure", "count",
                             "--where", 'body_text contains "内卷"')
    assert code == 0, (out, err)
    assert "过滤：`body_text contains \"内卷\"`" in out, out
    assert "全部  2" in out or "全部 2" in out, out


def test_from_an_artifact_without_the_column_is_a_usage_error(env):
    """**验收那一格**：制品里有那一列才行；没有 ⇒ 3（不是"0 行"）。"""
    code, out, err = env.run("mm-relational", "--kind", "answer", "--select", "src_id",
                             "--into", "only_ids", "--force")
    assert code == 0, (out, err)
    code, out, err = env.run("mm-agg", "--kind", "answer", "--measure", "count",
                             "--from", "only_ids", "--where", 'body_text contains "内卷"')
    assert code == 3, (out, err)
    assert "body_text" in err, err


# ---------------------------------------------------------------- ② SIMILAR


def test_similar_parses_as_an_optional_clause_not_a_hybrid_statement():
    statement = querylang.parse_statement(
        'FIND answer WHERE voteup_count > 0 SIMILAR "内卷" TOP 3')
    assert isinstance(statement, querylang.RelationalStatement)
    assert statement.similar == "内卷"
    assert statement.where == "voteup_count > 0" and statement.limit == 3
    # 仍是**关系**语句：混合管道的判别键不是"读不读向量"
    assert statement.wants_vectors() is False


def test_similar_without_quotes_is_refused():
    with pytest.raises(querylang.QuerySyntaxError) as exc:
        querylang.parse_statement("FIND answer SIMILAR 内卷")
    assert "双引号" in str(exc.value)


def test_following_still_routes_to_the_hybrid_parser():
    """`FOLLOWING` 出现 ⇒ 仍是混合语句（它缺向量条件 ⇒ 报"向量条件"）。"""
    with pytest.raises(querylang.QuerySyntaxError) as exc:
        querylang.parse_statement('FIND answer FOLLOWING "u"')
    assert "向量条件" in str(exc.value)


def test_mm_relational_statement_with_similar_scores_and_sorts(env):
    code, out, err = env.run(
        "mm-relational", "--statement",
        'FIND answer SELECT src_id SIMILAR "内卷研究的第一条" TOP 2')
    assert code == 0, (out, err)
    lines = [line for line in out.splitlines()
             if line and not line.startswith("#") and not line.startswith("answer.")]
    assert lines[0].split()[0] == "1001", out      # 最像的那条排第一
    assert "score" in out.splitlines()[0], out      # 表头带 score
    assert len(lines) == 2, out                     # TOP 2


def test_statement_without_similar_is_unchanged(env):
    """不带 `SIMILAR` 的语句行为**字节不变**：没有 score 列、按默认排序。"""
    code, out, err = env.run("mm-relational", "--statement", "FIND answer SELECT src_id")
    assert code == 0, (out, err)
    assert "score" not in out, out
    assert _ids(out) == ["1001", "1002", "1003"], out
