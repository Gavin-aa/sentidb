"""跨模型查询语言的用例（`sentidb.querylang`）。

## 这份用例管两件事

1. **解析**（不碰数据 ✓）：子句读对没有、编译出来的关键字参数是不是"只含用户写了的"
   ✓、以及**每一类写错都要当场拒绝并且理由说清** ✓；
2. **一条语句真的把三种模型都用上** ✓（合成库上端到端 ✓）—— 图的邻居、关系的下限、
   向量的打分，**在同一次计划里** ✓，而且 `work` 那四个读数能证明"三个都真的动了" ✓。

## 为什么"拒绝"也要逐条断

这座语言的契约是"**支持得窄、但绝不假装支持**" ✓ —— 所以"写了不支持的 WHERE"
必须**报错**而不是"尽量理解" ✗。每一条都断**消息里点了名**（哪个子句 / 支持什么 ✓），
只断"抛了 `QuerySyntaxError`"是不够的 ✗：那样把消息改成"出错了"也照样绿 ✓。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore          # noqa: F401  （类型说明用）
from sentidb.querylang import QuerySyntaxError, parse_query
from sentidb.relational.loader import create_multimodel_store

DIM = 8


def uid(i: int) -> str:
    return f"{i + 1:032x}"


#: `(用户序号, 名字)`：0 是我，1 与 2 是被我关注的两个人，3 是陌生人。
PEOPLE = ((0, "me"), (1, "alice"), (2, "bob"), (3, "stranger"))


def _vector(seed: float) -> list[float]:
    return [seed] + [0.0] * (DIM - 1)


@pytest.fixture
def qs(tmp_path):
    """一个小库：3 个用户 + 4 条回答 + 2 条关注边 ✓（三种投影都有一点点 ✓）。

    回答的布局是**手工算得出来的**（下面用例里的期望值都是手写的 ✓）：

        answer 101: 作者 alice ✓赞同 200 ✓向量最像查询 ✓   ⇒ 应当入选
        answer 102: 作者 alice ✓赞同  50 ✗不达标 ✓            ⇒ 被关系条件筛掉
        answer 103: 作者 bob   ✓赞同 300 ✓向量一般 ✓         ⇒ 应该入选
        answer 104: 作者 stranger ✗不是关注对象 ✓赞同 400 ✓  ⇒ 被图条件筛掉

    ⚠️ 建库走**生产那条路**（`loader.create_multimodel_store` ✓）而不是裸
    `MultiModelStore(...).create()` ✗：后者的默认模式里 `user` **没有 `url_token`** ✓，
    而"`FOLLOWING` 收 `url_token`、由这一层解析成 `user_id`"正是要测的东西 ✓ ——
    拿一个没有那一列的模式去测，测到的就不是真模式 ✗。
    """
    store = create_multimodel_store(tmp_path / "mm", embedding=HashingEmbedding(DIM))
    _populate(store)
    yield store
    store.close()


def _populate(store) -> None:
    """把这批数据塞进**一个已经建好的**库 ✓（夹具与 CLI 用例共用同一份 ✓）。

    抽出来是因为 CLI 那条用例要**自己建、自己关、再调 `main()`** ✓ ——
    多模型库有锁文件 ✓，让 CLI 去开一个**还开着**的库会撞锁 ✓。
    """
    for i, name in PEOPLE:
        store.put_row(EntityKey("user", uid(i)),
                      {"url_token": f"person-{i}", "name": name, "headline": ""})
    rows = ((101, 1, 200, 1.0), (102, 1, 50, 0.9), (103, 2, 300, 0.5), (104, 3, 400, 1.0))
    for answer_id, author, voteup, seed in rows:
        store.put(EntityKey("answer", answer_id),
                  row={"author_id": uid(author), "voteup_count": voteup,
                       "body_text": f"正文 {answer_id}", "question_id": 1,
                       "created_at": answer_id, "comment_count": 0},
                  vector=_vector(seed))
    store.put_edge("follow", uid(0), uid(1))
    store.put_edge("follow", uid(0), uid(2))


#: 不带 `TOP` / `PLAN` 的骨架 —— 那两处用例要自己接 ✓
#: （接在 `SHOWCASE` 后面会写重 ✗ —— 我第一版就是这么写的，两个「TOP 写了两次」
#:   当场把它逮住 ✓）。
BASE = 'FIND answer FOLLOWING "person-0" WHERE voteup_count > 100 SIMILAR "查询"'
SHOWCASE = BASE + ' TOP 10 PLAN auto'


# ---------------------------------------------------------------- 解析

def test_the_parser_reads_every_clause():
    q = parse_query(SHOWCASE)
    assert (q.kind, q.follower, q.min_voteup, q.text, q.k, q.order, q.explain) == (
        "answer", "person-0", 100, "查询", 10, "auto", False)


def test_the_parser_is_case_insensitive_and_takes_both_vector_forms():
    upper = parse_query('find answer following "u" similar "x" top 3 plan VECTOR_FIRST'
                        .replace("VECTOR_FIRST", "vector_first"))
    assert upper.k, upper.order == (3, "vector_first")
    by_vector = parse_query('FIND answer FOLLOWING "u" VECTOR [0.5, 1, 2]')
    assert by_vector.vector == (0.5, 1.0, 2.0)


def test_explain_is_a_prefix_not_a_clause():
    q = parse_query('EXPLAIN FIND answer FOLLOWING "u" SIMILAR "x"')
    assert q.explain is True


def test_the_compiled_kwargs_only_contain_what_was_written():
    """**没写的不许替用户填** ✓ —— 填了默认值，"他没写"与"他写了默认值"就分不出来 ✗。"""
    minimal = parse_query('FIND answer FOLLOWING "u" SIMILAR "x"').kwargs()
    assert minimal == {"follower": "u", "k": 10, "text": "x"}, (
        "min_voteup / order 都没写 ⇒ 不该出现在编译结果里")
    full = parse_query('FIND answer FOLLOWING "u" WHERE voteup_count > 7 '
                       'SIMILAR "x" TOP 2 PLAN graph_first').kwargs()
    assert full == {"follower": "u", "k": 2, "order": "graph_first",
                    "min_voteup": 7, "text": "x"}


def test_the_kwargs_take_an_explicit_follower_id():
    """名字解析的结果要能覆盖原文 ✓（`url_token` -> `user_id` 由执行那一层做 ✓）。"""
    q = parse_query('FIND answer FOLLOWING "person-0" SIMILAR "x"')
    assert q.kwargs("deadbeef")["follower"] == "deadbeef"


# ---------------------------------------------------------------- 拒绝：逐条断"理由点名了"

REFUSALS = (
    ('FIND answer SIMILAR "x"', "FOLLOWING"),
    ('FIND answer FOLLOWING "u"', "向量条件"),
    ('FIND user FOLLOWING "u" SIMILAR "x"', "只支持 answer"),
    ('FIND answer FOLLOWING "u" SIMILAR "x" PLAN nope', "PLAN"),
    ('FIND answer FOLLOWING "u" SIMILAR "x" TOP 0', "正整数"),
    ('FIND answer FOLLOWING "u" SIMILAR "x" TOP x', "整数"),
    ('FIND answer FOLLOWING "u" SIMILAR "x" SIMILAR "y"', "两次"),
    ('FIND answer FOLLOWING "u" WHERE is_org = 0 SIMILAR "x"', "只支持"),
    ('FIND answer FOLLOWING "u" WHERE voteup_count > 1 and voteup_count < 9 SIMILAR "x"',
     "单个"),
    ('FIND answer FOLLOWING "u" WHERE voteup_count > -5 SIMILAR "x"', "非负"),
    ('FIND answer FOLLOWING "u" WHERE SIMILAR "x"', "WHERE"),
    ('FIND answer FOLLOWING u SIMILAR "x"', "字符串"),
    ('EXPLAIN FIND answer FOLLOWING "u" SIMILAR "x" EXPLAIN', "EXPLAIN"),
    ('FIND answer FOLLOWING "u" SIMILAR "x" @', "不认识"),
    ('FIND answer FOLLOWING "u" SIMILAR "x', "收尾"),
    ('FIND answer FOLLOWING "u" VECTOR [1, ]', "数字"),
    ('', "空"),
)


@pytest.mark.parametrize("source,needle", REFUSALS)
def test_a_wrong_statement_is_refused_with_the_reason_named(source, needle):
    with pytest.raises(QuerySyntaxError) as exc:
        parse_query(source)
    assert needle in str(exc.value), (
        f"{source!r} 的报错里应当点名 {needle!r}——只断「抛了错」挡不住"
        "把消息改成一句没用的「出错了」")


# ---------------------------------------------------------------- 端到端

def test_one_statement_uses_all_three_models_in_one_plan(qs):
    """**一条语句同时用上图、关系、向量** ✓ —— 这也是这层存在的全部理由 ✓。

    期望值是**手写的**（夹具里那四条回答是照着这个期望摆的 ✓）：

    * 图：只有 alice(1) 与 bob(2) 写的回答在候选里 ⇒ 陌生人那条被筛掉 ✓；
    * 关系：`voteup_count > 100` ⇒ alice 那条 50 赞的被筛掉 ✓；
    * 向量：剩下的两条都打上分 ✓。
    """
    result = parse_query(SHOWCASE).run(qs)
    assert sorted(row["src_id"] for row in result) == [101, 103]
    work = dict(result.work)
    assert work["graph_nodes"] >= 3, f"图遍历应当碰到我关注的那两个人：{work}"
    assert work["vector_scored"] >= 1, f"向量应当真的打过分：{work}"
    assert work["relational_rows"] >= 1, f"关系侧应当读过行：{work}"


def test_the_top_k_actually_limits(qs):
    assert len(parse_query(BASE + ' TOP 1').run(qs)) == 1


def test_explain_returns_a_plan_instead_of_rows(qs):
    plan = parse_query("EXPLAIN " + SHOWCASE).run(qs)
    assert plan.order in ("graph_first", "relational_first", "vector_first")
    assert plan.n_live > 0 and plan.m_rows > 0
    assert plan.reason, "计划必须带一句理由（报告要引的就是它）"


def test_the_pinned_order_is_the_order_that_runs(qs):
    """钉死 `PLAN` 时选路必须照办 ✓（否则"优化器"这三个字就是假的 ✓）。"""
    for order in ("graph_first", "relational_first", "vector_first"):
        plan = parse_query(f"EXPLAIN {BASE} PLAN {order}").run(qs)
        assert plan.order == order, f"钉了 {order}，跑出来是 {plan.order}"


def test_the_follower_is_resolved_from_a_url_token(qs):
    """`FOLLOWING` 收的是**人能读的 `url_token`** ✓，引擎要的 `user_id` 由这一层解析 ✓。"""
    assert len(parse_query(SHOWCASE).run(qs)) == 2


def test_an_unknown_follower_is_refused_not_silently_empty(qs):
    """**找不到的人不能变成"他没关注谁"** ✗ —— 那两种情况的读数分不开 ✓。"""
    with pytest.raises(QuerySyntaxError) as exc:
        parse_query('FIND answer FOLLOWING "nobody-here" SIMILAR "x"').run(qs)
    assert "找不到" in str(exc.value)


# ---------------------------------------------------------------- CLI（`mm-query`）

def _main_after_login(tmp_path, store_path, argv: list[str]) -> int:
    """T-d 起 `mm-*` 一律要求登录：先**真的**登录一次，再跑 `mm-query`。

    走 `appdb` 的 API 而不是 `mm-login`：后者会往 stdout 打字，而这些用例正在断言
    `mm-query` 的输出。session 必须绑到 argv 里那个 `--store`（命令层校验"一个 app.db
    只服务一个库"）。app.db 放在 store 目录**之外**，别污染被测目录的字节快照。
    """
    from sentidb import appdb
    from sentidb.cli import main

    app_db = Path(tmp_path) / "authz" / "app.db"
    if app_db.is_file():
        connection = appdb.connect(app_db)
        try:
            row = connection.execute(
                "SELECT id FROM principal WHERE name = ?", ("alice",)).fetchone()
            principal_id = int(row[0])
        finally:
            connection.close()
    else:
        principal_id = appdb.bootstrap_admin(app_db, "alice", "pw")
    appdb.write_session(app_db, principal_id, store=store_path)
    return main([*argv, "--app-db", str(app_db)])


def test_the_cli_runs_a_statement(tmp_path, capsys):
    """`mm-query` 真的能跑 ✓ —— 查询语言有 CLI 入口，"统一接口"这句话才落地 ✓。

    ⚠️ 这里**自己建库、建完就关** ✓：夹具那个库是**开着**的 ✓，而 CLI 会再开一次 ✓
    多模型库有锁文件 ⇒ 撞锁 ✓。
    """
    from sentidb.cli import main

    path = tmp_path / "cli_mm"
    store = create_multimodel_store(path, embedding=HashingEmbedding(DIM))
    _populate(store)
    store.close()

    code = _main_after_login(tmp_path, path, ["mm-query", "--store", str(path),
                 'FIND answer FOLLOWING "person-0" WHERE voteup_count > 100 '
                 'SIMILAR "查询" TOP 10'])
    out = capsys.readouterr().out
    assert code == 0
    assert "计划：" in out, "结果里必须带这次用的计划（报告要引的就是它）"
    assert "101" in out and "103" in out, f"两条该入选的回答要在结果里：{out[:300]}"
    assert "库记录:" in out, "库是哪个模型建的必须打出来（不静默）"


def test_the_cli_explain_prints_only_the_plan(tmp_path, capsys):
    """`EXPLAIN` 是**语句的前缀** ✓ ⇒ 只出计划、**一行结果都没有** ✓。"""
    from sentidb.cli import main

    path = tmp_path / "cli_mm"
    store = create_multimodel_store(path, embedding=HashingEmbedding(DIM))
    _populate(store)
    store.close()

    code = _main_after_login(tmp_path, path, ["mm-query", "--store", str(path),
                 'EXPLAIN FIND answer FOLLOWING "person-0" SIMILAR "查询" TOP 10'])
    out = capsys.readouterr().out
    assert code == 0
    assert "计划：" in out and "理由：" in out
    assert "\t" not in out, f"EXPLAIN 不该打出结果行（那些行是 tab 分隔的）：{out[:300]}"


def test_the_cli_refuses_a_wrong_statement_with_one_chinese_line(tmp_path, capsys):
    """**退出码 1 + stderr 一句中文 + 不抛异常** ✓ —— 这是 CLI 的契约 ✓。

    它成立的理由是 `QuerySyntaxError` 是 `ValueError` 的子类 ✓（`main()` 捕的就是它 ✓）
    —— 把这条钉住：哪天那个异常换了基类，这条会红 ✓。
    """
    from sentidb.cli import main

    path = tmp_path / "cli_mm"
    store = create_multimodel_store(path, embedding=HashingEmbedding(DIM))
    _populate(store)
    store.close()

    code = _main_after_login(tmp_path, path, ["mm-query", "--store", str(path),
                 'FIND answer FOLLOWING "person-0" WHERE is_org = 0 SIMILAR "x"'])
    err = capsys.readouterr().err
    assert code == 1
    assert err.startswith("错误："), f"要打一句中文错误，而不是 traceback：{err!r}"
    assert "voteup_count" in err, "错误里必须点名支持的是什么"


def test_the_cli_takes_a_statement_from_a_file(tmp_path, capsys):
    """多行语句走 `--file` ✓（在 shell 里给一整条多行语句引用很别扭 ✓）。"""
    from sentidb.cli import main

    path = tmp_path / "cli_mm"
    store = create_multimodel_store(path, embedding=HashingEmbedding(DIM))
    _populate(store)
    store.close()
    script = tmp_path / "q.sentidb"
    script.write_text('EXPLAIN FIND answer FOLLOWING "person-0"\n'
                      '        SIMILAR "查询" TOP 3\n', encoding="utf-8")

    code = _main_after_login(tmp_path, path, ["mm-query", "--store", str(path), "--file", str(script)])
    out = capsys.readouterr().out
    assert code == 0 and "计划：" in out
