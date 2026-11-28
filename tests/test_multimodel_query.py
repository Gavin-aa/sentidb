"""多模型查询（Task 13）——**本方案的验收中心**。

"我关注的人写的、赞同 > 100 的回答里，和这句话最像的 10 条"
= 图（`follows` 遍历）+ 关系（`voteup_count` 范围）+ 向量（相似度），**一次计划**。

这条查询**用旧模型表达不出来**：`query(where=…)` 的谓词只认文档级字段，
而"我关注的人"要 `follows`；没有它就没有这个维度。而在这里它不是"两个库加一段胶水"
（线 4 的 `SentiDB.hybrid_query` 要调用方每次传 `content_ids=` 那座桥），
是**一个库、三个投影、一个提交点**上的一次多模型计划。

## 每条判据先问一句"什么样的错误实现也能让它通过？"

计划 Task 13 顶部的 🔴 块与自查块已经把最容易中招的几处写出来了，实施时又撞出两处
（见计划的 **G118**）。逐条落成判据：

1. **"三种顺序结果相同"对一个忽略 `order` 的实现恒真**（Task 8 那个错的形状）。
   补"读数两两不同"**还不够**——一个不做区分、但往 `work` 里塞一个"顺序名"字段的实现
   照样能让"两两不同"成立。所以本文件断的是**每一路四个读数的具体值**
   （`test_the_three_orders_do_the_exact_designed_work`），"两两不同"是它的推论。
2. **"每条都满足关系条件"对一个不筛的实现也可能过**（它返回全库最像的 10 条）。
   所以补了 `test_the_fixture_would_expose_an_unfiltered_top_k`：夹具**前提**必须可观测
   （不加条件的那批 id 里真的有违反条件的行）——没有它，判据 1 可以对着一个空前提变绿。
3. **整条查询与 oracle 逐条对拍**（判据 1 的加强版）：SQLite 判关系条件，名次由本文件
   手写的余弦判——被测代码一行都不复用。
4. **🔴 的判据**：新的 `hybrid` **不许接受 `content_ids=`**（`test_the_new_query_takes_no_content_ids_bridge`）。
   没有这个参数就写不出"两个库"那一版；而线 4 那条旧路**仍然**有这个参数（留作对照，
   按 spec §4.5 移出被测路径，不是删掉）。
5. **计划样例的两处跑不起来**：`v["work"]`（返回值是 `list`，`HybridResult` 才是读数所在）
   与 `text=`（要一个嵌入模型，而 `MultiModelStore` 原本没有——裁定为可选的 `embedding=`）。

## 夹具的口径（读数连口径一起写，spec §11 第 6 条）

`answer` **100** 行、`question` **6** 行、`user` **12** 行、`follows` **2** 条边；
`answer.voteup_count = i * 10`（i ∈ [0,100)）、`created_at = i`、`comment_count = i % 5`、
`question_id = 3001 + i % 6`；**关注边**：`uid(0) → uid(1)`、`uid(0) → uid(11)`
（后者**一条回答都没写**，所以它只把 `graph_nodes` 抬高 1，不改 `m`）。

* **候选**（`m = 12`）：`CANDIDATES = (11,13,…,33)` 这 12 条——作者是 `uid(1)`，
  且 `voteup_count ≥ 110 > 100`。别的行要么作者不是关注对象，要么赞同数不达标。
* **关注对象确实写过、但赞同数不达标的那一条**：`i = 4`（`voteup_count = 40`，作者
  `uid(1)`）。**它必须存在**（`test_the_fixture_has_a_followee_written_answer_that_fails_the_range`）：
  没有它，"向量先不筛赞同数"这个错误实现在这个夹具上是**等价**的（关注条件已经把它
  挡住了）——实测第一版夹具上那个变异体**存活**（全量 `1976 passed`）。
* **相似度**：把 100 条回答按一份**显式排列** `RANK` 排名次——候选拿
  `10,12,…,32`，其余按行号顺序填剩下的名次（于是"全库最像的 10 条"
  与候选集**不同**，判据 2 与判据 2' 才有前提）。查询向量 `[1, 0]`，分数 = 余弦，
  存储的向量**刻意不归一化**（模长 `1 + (i%7)*0.5`）："忘了除以模长"那个变异体
  因此才可观测（归一化的夹具上点积恰好等于余弦，那个变异体是等价的）。
* **成本**：`m = 12`、`n_live = 106`（100 回答 + 6 问题的向量）⇒ 关系先
  `6.8e-3 × 12 = 0.0816 ms`、向量先 `1.1e-3 × 106 = 0.1166 ms`（关系先更便宜）、
  翻转点 `m* = 16.176 / 100 × 106 = 17.147`。
"""
from __future__ import annotations

import inspect
import json
import math
import sqlite3

import pytest

from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import (HYBRID_ORDERS, WORK_KEYS, MultiModelStore, _cosine,
                                expected_projections)
from sentidb.optimizer import cost

# ---------------------------------------------------------------- 夹具的口径

ANSWERS = 100
QUESTIONS = 6
USERS = 12
#: 关系侧候选：12 条。**刻意不是 10**：`k=10` 时"返回 10 条"与"候选恰好 10 条"要分得开
#: （前者由 k 决定，后者由数据决定——混成一句的话，"它没筛"会以"恰好 10 条"的形式看起来正常）。
CANDIDATES = tuple(range(11, 34, 2))
MIN_VOTEUP = 100
K = 10
N_LIVE = ANSWERS + QUESTIONS                      # 106：回答 100 + 问题 6
#: 关注对象 `uid(1)` **确实写过**、但赞同数不达标的那一条（`voteup_count = 40`）。
#: 它让"范围"那一维在**向量先**那条路上也可观测：不筛赞同数的实现会在名次第 5 位
#: （rank 4）就把它收进结果。
LOW_VOTEUP_FOLLOWEE = 4
#: 关系先那条路要读的行：`voteup_count > 100` 的回答数（i ≥ 11）——**89 行**。
RANGE_ROWS = ANSWERS - 11
#: 图先那条路要读的行：关注对象 `uid(1)` 写的回答数——**13 行**（12 条候选 + 上面那条）。
FOLLOWEE_ROWS = len(CANDIDATES) + 1
#: 向量先那条路走到第 10 个候选时查过的回答行数：候选在名次 10,12,…,32 上，
#: 第 10 好的候选在名次 **28** 上（名次 10 起、每 2 名一个，第 10 个 = 10+2×9 = 28），
#: 而它前面一共 29 个名次（0…28）——每一个都要查一行才知道它是不是候选。
VECTOR_FIRST_ROWS = 29
QUERY = (1.0, 0.0)


def uid(i: int) -> str:
    return f"{i + 1:032x}"


SEED_USER = uid(0)
FOLLOWED = uid(1)
#: 第二个关注对象：**一条回答都没写**（它只让 `graph_nodes` 从 2 变成 3）。
SILENT_FOLLOWEE = uid(11)
#: 字面量的边表。oracle 用它建 `follow` 表——**不从 `out_neighbors` 取**：
#: 拿被测的图查询当真值，那条判据就退化成"两条路一样错"。
EDGES = ((SEED_USER, FOLLOWED), (SEED_USER, SILENT_FOLLOWEE))


def _ranks() -> dict:
    """行号 → 名次（从最像到最不像）。**显式排列**，不是算出来的。"""
    used = {10 + 2 * j for j in range(len(CANDIDATES))}
    free = [rank for rank in range(ANSWERS) if rank not in used]
    out: dict = {}
    rest = iter(free)
    for i in range(ANSWERS):
        out[i] = 10 + 2 * CANDIDATES.index(i) if i in CANDIDATES else next(rest)
    assert sorted(out.values()) == list(range(ANSWERS))
    return out


RANK = _ranks()


def answer_vector(i: int) -> list:
    """第 i 条回答的向量。角度由名次定（于是余弦随名次单调降），模长**刻意不为 1**。"""
    theta = math.pi * RANK[i] / ANSWERS
    scale = 1.0 + (i % 7) * 0.5
    return [scale * math.cos(theta), scale * math.sin(theta)]


def answer_author(i: int) -> str:
    if i == LOW_VOTEUP_FOLLOWEE:          # 关注对象写的、但赞同数不达标的那一条
        return FOLLOWED
    return FOLLOWED if i in CANDIDATES else uid(2 + (i % 9))


def question_vector(i: int) -> list:
    theta = 2 * math.pi * i / 41
    return [math.cos(theta), math.sin(theta)]


# ---------------------------------------------------------------- 三表 oracle


class _HybridOracle:
    """`answer ⋈ user ⋈ follow` 三张表的真值源：**SQLite 自己算关系条件**。

    为什么必须自带一份（计划 Task 13 的判据 3 也要求）：`tests/test_oracle.py` 的
    `SqliteOracle` 是**单表**的（`_column_of` 要求字段里的表名等于那张表），
    渲染不出"关注 ⋈ 回答"。Task 11 为连接自带过一份，这里同样处理。

    关系条件走 SQL；**名次**只能在本文件里手写一遍余弦（SQLite 没有向量类型）——
    那一半同样是独立实现，不复用被测代码一行。行与向量从 `store.all_rows` /
    `get_vector` 取（**事实来源**），而 `follow` 表从**字面量的 `EDGES`** 取。
    """

    def __init__(self, answers, users, edges) -> None:
        """`answers` = `[{src_id, author_id, voteup_count, vector}, …]`（字面量）。"""
        self._con = sqlite3.connect(":memory:")
        self._make("answer", ("src_id", "author_id", "voteup_count", "vector"),
                   [(row["src_id"], row["author_id"], row["voteup_count"],
                     json.dumps(list(row["vector"]))) for row in answers])
        self._make("user", ("src_id",), [(user,) for user in users])
        self._make("follow", ("follower_id", "followee_id"), list(edges))

    def _make(self, table: str, columns, rows) -> None:
        quoted = ", ".join(f'"{name}"' for name in columns)
        self._con.execute(f'DROP TABLE IF EXISTS "{table}"')
        # **不声明列类型**（BLOB 亲和）：倒进来的值原样参与比较，与 `test_oracle.py`
        # 同一条裁定（声明 INT 会让 SQLite 把文本静默变成整数）。
        self._con.execute(f'CREATE TABLE "{table}" ({quoted})')
        marks = ", ".join("?" for _ in columns)
        for row in rows:
            self._con.execute(f'INSERT INTO "{table}" ({quoted}) VALUES ({marks})', list(row))
        self._con.commit()

    @classmethod
    def from_store(cls, store, edges) -> "_HybridOracle":
        answers = []
        for key, row in store.all_rows("answer"):
            answers.append({"src_id": key.src_id, "author_id": row["author_id"],
                            "voteup_count": row["voteup_count"],
                            "vector": store.get_vector(key)})
        users = [key.src_id for key, _row in store.all_rows("user")]
        return cls(answers, users, edges)

    def followee_answers(self, follower, min_voteup: int) -> list:
        """关注 `follower` 的人写的、赞同数达标的回答（`EntityKey`，有序）。"""
        sql = ('SELECT DISTINCT a."src_id" FROM "answer" a '
               'JOIN "user" u ON u."src_id" = a."author_id" '
               'JOIN "follow" f ON f."followee_id" = u."src_id" '
               'WHERE f."follower_id" = ? AND a."voteup_count" > ?')
        return sorted(EntityKey("answer", src)
                      for (src,) in self._con.execute(sql, (follower, min_voteup)))

    def range_answers(self, min_voteup: int) -> list:
        """**不筛作者**、只按赞同数筛的那些回答。"""
        sql = 'SELECT "src_id" FROM "answer" WHERE "voteup_count" > ?'
        return sorted(EntityKey("answer", src)
                      for (src,) in self._con.execute(sql, (min_voteup,)))

    def top_k(self, query, follower, min_voteup: int, k: int) -> list:
        """整条查询的真值：SQL 判关系条件，**本文件手写的余弦**判名次。"""
        return [src for _score, src in self.scored(query, follower, min_voteup)[:k]]

    def matched(self, query, follower, min_voteup: int) -> list:
        """满足关系条件的那些行的 `(分数, src_id)`，按名次排（**未截到 k**）。"""
        return self.scored(query, follower, min_voteup)

    def scored(self, query, follower, min_voteup: int) -> list:
        if follower is None:
            sql = ('SELECT a."src_id", a."vector" FROM "answer" a '
                   'WHERE a."voteup_count" > ?')
            params: tuple = (min_voteup,)
        else:
            sql = ('SELECT a."src_id", a."vector" FROM "answer" a '
                   'JOIN "user" u ON u."src_id" = a."author_id" '
                   'JOIN "follow" f ON f."followee_id" = u."src_id" '
                   'WHERE f."follower_id" = ? AND a."voteup_count" > ?')
            params = (follower, min_voteup)
        scored = [(_cos(query, json.loads(vector)), src)
                  for src, vector in self._con.execute(sql, params)]
        scored.sort(key=lambda item: (-item[0], item[1]))
        return scored

    def close(self) -> None:
        self._con.close()


def _cos(left, right) -> float:
    """本文件自己的余弦（与 `multimodel._cosine` **不是同一份代码**）。"""
    dot = sum(a * b for a, b in zip(left, right))
    return dot / (math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right)))


# ---------------------------------------------------------------- 夹具


def _embedded(model, text: str) -> list:
    """`model` 对一行文本算出来的向量（**逐行现算**：生产载入方做的就是这件事）。"""
    return [float(x) for x in model.embed([text])[0]]


def _load(store: MultiModelStore, *, dim: int | None = None) -> None:
    """把本文件那套小库写进 `store`（行、边、常数一份都不改）。

    `dim` **不给 ⇒ 本文件那套 2 维向量**（`answer_vector` / `question_vector`，
    `mq` 夹具与 `test_mm_facade.py` 一直用的就是它）。给了 ⇒ 每一行的向量改由
    `HashingEmbedding(dim)` 现算——`test_mm_facade.py` 用它建"**同一批行、只有维度不同**"
    的两个库，那是 Task 18 判据 1 的前提：只测一个维度的话，一个"永远按 `cli.HASH_DIM`
    建模型"的实现照样全绿，而它正是那个缺陷。**两个维度共用这一个夹具**（不另立一套）：
    另立一套的差别会变成"这条路对、那条路错"这种谁都看不懂的红。
    """
    model = None if dim is None else HashingEmbedding(dim=dim)

    def question_vec(i: int) -> list:
        return question_vector(i) if model is None else _embedded(model, f"问题{i}")

    def answer_vec(i: int) -> list:
        return answer_vector(i) if model is None else _embedded(model, f"正文 {i}")

    for i in range(USERS):
        store.put_row(EntityKey("user", uid(i)),
                      {"name": f"用户{i}", "headline": f"签名{i}",
                       "follower_count": i * 3, "answer_count": 1})
    for i in range(QUESTIONS):
        store.put(EntityKey("question", 3001 + i),
                  row={"title": f"问题{i}", "created_at": i},
                  vector=question_vec(i))
    for i in range(ANSWERS):
        store.put(EntityKey("answer", 1000 + i),
                  row={"author_id": answer_author(i), "question_id": 3001 + (i % QUESTIONS),
                       "body_text": f"正文 {i}", "voteup_count": i * 10,
                       "comment_count": i % 5, "created_at": i},
                  vector=answer_vec(i))
    for src, dst in EDGES:
        store.put_edge("follow", src, dst)


@pytest.fixture(scope="module")
def mq(tmp_path_factory):
    """建库一次（100+6 条 `put` 约 3 秒），**只读**地用在整个模块里。"""
    store = MultiModelStore(tmp_path_factory.mktemp("multimodel_query") / "mm")
    store.create()
    _load(store)
    yield store
    store.close()


@pytest.fixture(scope="module")
def oracle(mq):
    o = _HybridOracle.from_store(mq, EDGES)
    yield o
    o.close()


def ids(result) -> list:
    return sorted(row["src_id"] for row in result)


# ---------------------------------------------------------------- oracle 自检


def test_the_oracle_itself_is_right_on_hand_computed_cases():
    """**拿手工算出来的结果核对它**（不是拿被测代码核对它）。

    一个算错的 oracle 会让所有对拍变成"两条路一样错"。这里的期望值全部是手写的：
    名次用手写的余弦算，关系条件用眼睛数。
    """
    answers = [
        # src_id, author, voteup, 向量
        (1, uid(1), 200, [1.0, 0.0]),      # 最像
        (2, uid(1), 50, [0.9, 0.1]),       # 赞同数不达标
        (3, uid(2), 300, [0.8, 0.2]),      # 作者不是关注对象
        (4, uid(1), 400, [0.0, 1.0]),      # 正交 ⇒ 最不像
    ]
    rows = [{"src_id": s, "author_id": a, "voteup_count": v, "vector": vec}
            for s, a, v, vec in answers]
    o = _HybridOracle(rows, (uid(1), uid(2)), ((uid(0), uid(1)),))
    try:
        assert o.followee_answers(uid(0), 100) == [
            EntityKey("answer", 1), EntityKey("answer", 4)]     # 有序：按身份升序
        assert o.range_answers(100) == [
            EntityKey("answer", 1), EntityKey("answer", 3), EntityKey("answer", 4)]
        # 关注 + 赞同 ⇒ {1, 4}；按余弦排：1（1.0）在前，4（0.0）在后
        assert o.top_k((1.0, 0.0), uid(0), 100, 10) == [1, 4]
        # 不筛作者 ⇒ {1, 3, 4}；余弦 1.0 / 0.9701 / 0.0 ⇒ 1, 3, 4
        assert o.top_k((1.0, 0.0), None, 100, 10) == [1, 3, 4]
    finally:
        o.close()


# ---------------------------------------------------------------- 判据 1：端到端


def test_end_to_end_returns_k_rows_all_satisfying_the_relational_condition(mq):
    """端到端：返回 10 条，**每条都满足关系条件**。

    "每条都满足"这句要真的逐条查——只断言"返回了 10 条"的话，一个不筛的实现照样过
    （它返回的是全库最像的 10 条）。而"这个夹具里全库最像的 10 条真的违反条件"
    由 `test_the_fixture_would_expose_an_unfiltered_top_k` 单独钉住（判据的前提必须可观测）。

    `out_neighbors` 返回的是 **`EntityKey`**（spec §5.3.1，Task 9 的 G113 现象四）：
    计划原文写着 `row["author_id"] in mq.out_neighbors(SEED)`——拿一个字符串去比
    `EntityKey` 列表，那条断言**永远是 False**。
    """
    got = mq.hybrid(vector=QUERY, follower=SEED_USER, min_voteup=MIN_VOTEUP, k=K)
    assert len(got) == K, f"要 10 条，拿到 {len(got)} 条（{ids(got)}）"
    followees = set(mq.out_neighbors(SEED_USER))          # ← 是 EntityKey 的集合
    assert followees == {EntityKey("user", FOLLOWED), EntityKey("user", SILENT_FOLLOWEE)}
    for row in got:
        assert row["voteup_count"] > MIN_VOTEUP, f"{row['src_id']} 不满足赞同 > 100"
        assert EntityKey("user", row["author_id"]) in followees, \
            f"{row['src_id']} 的作者不是我关注的人"


def test_the_fixture_has_a_followee_written_answer_that_fails_the_range(mq):
    """**夹具前提**：关注对象写过一条**赞同数不达标**的回答（`i = 4`，赞同 40）。

    没有这一条，"向量先不筛赞同数"这个错误实现在这个夹具上是**等价**的——
    关注条件已经把它挡住了。**实测**：第一版夹具上那个变异体（M07）**存活**
    （目标用例全绿、全量 `1976 passed`）；补上这一行之后它当场被杀。

    这一条同时钉住两件事：那条回答在关系侧**存在**（作者对、赞同数不对），
    而它**不在**候选里（`min_voteup=100`）；把阈值降到 39 它才进来。
    """
    assert answer_author(LOW_VOTEUP_FOLLOWEE) == FOLLOWED
    assert LOW_VOTEUP_FOLLOWEE * 10 <= MIN_VOTEUP, "这一条得是**不达标**的那一类"
    key = EntityKey("answer", 1000 + LOW_VOTEUP_FOLLOWEE)
    mine = mq.relational_part(follower=SEED_USER, min_voteup=MIN_VOTEUP)
    assert key not in mine
    assert len(mine) == len(CANDIDATES)
    lower = mq.relational_part(follower=SEED_USER, min_voteup=LOW_VOTEUP_FOLLOWEE * 10 - 1)
    assert key in lower and len(lower) == len(mine) + 1


def test_the_fixture_would_expose_an_unfiltered_top_k(mq, oracle):
    """**夹具前提**：不加关系条件的那批 id 里真的有违反条件的行。

    没有这一条，判据 1 的"逐条满足"可以对着一个"全库最像的本来就是我关注的人"的夹具
    变绿——那时它量的是夹具，不是被测代码。真值来自 oracle（SQL + 手写余弦）。
    """
    unfiltered = oracle.top_k(QUERY, None, MIN_VOTEUP, K)
    assert unfiltered, "不筛的全库 top-10 是空的——判据当场空转"
    assert 1000 + 10 in unfiltered or any(
        a != FOLLOWED for a in (answer_author(s - 1000) for s in unfiltered)), \
        f"全库最像的 10 条里没有一条违反关系条件：{unfiltered}"
    # 更硬的一句：不筛结果与筛完的结果**不是同一批**
    assert unfiltered != oracle.top_k(QUERY, SEED_USER, MIN_VOTEUP, K)
    # 而且不筛结果里真的有关注对象以外的人写的回答
    assert any(answer_author(s - 1000) != FOLLOWED for s in unfiltered), \
        f"全库 top-10 全是关注对象写的：{unfiltered}"


def test_the_whole_query_agrees_with_the_oracle_row_by_row(mq, oracle):
    """**整条查询**与 oracle 逐条相同（三表 SQL + 手写余弦的独立真值）。

    这是判据 1 的加强版：它同时管住"筛"与"排序"——一个筛对了但**名次算反**的实现
    能过判据 1，过不了这一条。
    """
    got = mq.hybrid(vector=QUERY, follower=SEED_USER, min_voteup=MIN_VOTEUP, k=K)
    want = oracle.top_k(QUERY, SEED_USER, MIN_VOTEUP, K)
    assert want, "oracle 也是空的——空对空是恒真"
    assert ids(got) == want
    # 顺序也要一致（`hybrid` 按分数降序给，oracle 同理）。分数比到 1e-9：
    # 两边算的都是**库里那份 float32**（oracle 从 `get_vector` 倒进去），
    # 差别只可能来自求和顺序，而一个"忘了归一化"的实现差的是量级（夹具的模长 1~4）。
    assert [row["src_id"] for row in got] == want
    assert [row["score"] for row in got] == pytest.approx(
        [score for score, _src in oracle.matched(QUERY, SEED_USER, MIN_VOTEUP)[:K]], abs=1e-9)


def test_the_relational_part_agrees_with_sqlite_oracle(mq, oracle):
    """关系部分（图 + 范围）与 **SQLite oracle** 逐条相同。

    `relational_part` 返回 `EntityKey`（spec §5.3.1：跨模型说话一律用它）。
    """
    mine = sorted(mq.relational_part(follower=SEED_USER, min_voteup=MIN_VOTEUP))
    assert mine == sorted(oracle.followee_answers(SEED_USER, MIN_VOTEUP))
    assert mine, "两边都是空的——空对空是恒真（G105 的教训）"
    assert len(mine) == len(CANDIDATES) == 12, (
        f"候选数变了：拿到 {len(mine)} 条、夹具设计是 12 条——"
        f"夹具动过之后本文件所有读数都要跟着重算")


def test_the_relational_part_without_a_follower_is_the_whole_range(mq, oracle):
    """`follower=None` 是"**没有图条件**"，不是"关注集合是空集"。

    这两件事混起来会安静地把查询改掉：前者应当退回"只按赞同数筛"（89 条），
    后者是"我关注的人一个都没写过"（0 条）。判据断的是**两个都在**、而且**不相等**。
    """
    without = mq.relational_part(follower=None, min_voteup=MIN_VOTEUP)
    nobody = mq.relational_part(follower=uid(9), min_voteup=MIN_VOTEUP)   # 没有关注对象
    assert without == oracle.range_answers(MIN_VOTEUP)
    assert len(without) == RANGE_ROWS == 89
    assert nobody == []
    assert len(without) != len(nobody)


# ---------------------------------------------------------------- 判据 2：三种顺序


def test_the_three_orders_agree_on_the_result_but_not_on_the_work(mq):
    """三种顺序**结果相同、读数不同**（计划 Task 13 的判据 4）。

    **两个断言缺一不可**：
    - 只断"结果相同"⇒ 一个**忽略 `order` 参数**的实现照样过（三次走同一条路）；
    - 只断"读数不同"⇒ 一个**乱走但答案错**的实现能过。

    而"读数两两不同"**本身还是不够**：往 `work` 里塞一个"顺序名"字段的实现也能让
    三个元组不同。所以下一节把每一路四个读数的**具体值**都断出来。
    """
    runs = {order: mq.hybrid(vector=QUERY, follower=SEED_USER, min_voteup=MIN_VOTEUP,
                             k=K, order=order)
            for order in ("graph_first", "relational_first", "vector_first")}
    got = {order: ids(result) for order, result in runs.items()}
    assert got["graph_first"] == got["relational_first"] == got["vector_first"], \
        f"三种顺序结果不一致：{got}"
    assert len(got["graph_first"]) == K, "结果不是 10 条——'相同'可以是因为三边都空"
    for order, result in runs.items():
        assert result.order == order, f"要 {order}，走了 {result.order}"
        assert tuple(sorted(result.work)) == tuple(sorted(WORK_KEYS)), \
            f"{order} 的读数键集合不对：{sorted(result.work)}（多一个少一个都算改口径）"
    work = {order: tuple(sorted(result.work.items())) for order, result in runs.items()}
    assert len(set(work.values())) == 3, \
        f"三种顺序的取数读数没有两两不同——`order` 很可能被忽略了：{work}"


#: 每一路四个读数的**具体值**（口径写在 `tests` 的模块 docstring 里）。
#: 每一格都是**推出来的**，不是抄实现跑出来的：
#:   `graph_nodes = 1 + 2`（起点 + 两个关注对象）
#:   `relational_rows`：图先 = `uid(1)` 写的 12 条；关系先 = `voteup>100` 的 89 条；
#:                      向量先 = 走到第 10 个候选为止查过的 29 行
#:   `vector_scored`：给候选打分 = `m = 12`；向量先 = 全库活向量 `n_live = 106`
#:   `planning_rows`：选路要先数出 `m`，那一次枚举 = 89 行；关系先**复用**它 ⇒ 0
EXPECTED_WORK = {
    "graph_first": {"graph_nodes": 3, "relational_rows": FOLLOWEE_ROWS,
                    "vector_scored": len(CANDIDATES), "planning_rows": RANGE_ROWS},
    "relational_first": {"graph_nodes": 3, "relational_rows": RANGE_ROWS,
                         "vector_scored": len(CANDIDATES), "planning_rows": 0},
    "vector_first": {"graph_nodes": 3, "relational_rows": VECTOR_FIRST_ROWS,
                     "vector_scored": N_LIVE, "planning_rows": RANGE_ROWS},
}


@pytest.mark.parametrize("order", sorted(EXPECTED_WORK))
def test_the_three_orders_do_the_exact_designed_work(mq, order):
    """**每一路四个读数逐个断具体值**——这是"选了不同的路"唯一挡得住伪造的形式。

    "两两不同"能被"往 `work` 里塞个顺序名"满足；"各自等于设计值"不能。
    每一格都能独立地被一个错误实现打破：
    图先退回全表扫（`relational_rows` 变 100+）、关系先忘了走索引（变 100）、
    向量先只走前 k 名（`relational_rows` 变小）、`planning_rows` 与 `relational_rows`
    互换、向量先少打几条分（`vector_scored` 变小）。
    """
    result = mq.hybrid(vector=QUERY, follower=SEED_USER, min_voteup=MIN_VOTEUP,
                       k=K, order=order)
    assert result.work == EXPECTED_WORK[order], (
        f"{order} 的读数与设计不符：{result.work} ≠ {EXPECTED_WORK[order]}")
    assert result.plan.m_rows == len(CANDIDATES)
    assert result.plan.n_live == N_LIVE
    assert result.candidates == len(CANDIDATES)
    assert result.returned == K and result.exhausted is False


def test_the_pinned_order_does_no_extra_reading_than_auto(mq):
    """**钉死 order 与 auto 选中同一条路，总取数必须相同**（多算一遍才是缺陷）。

    选路要先数出 `m`：`auto` 花掉的是一次枚举，而 `relational_first` 要的候选集
    **就是**同一次读出来的——所以那条路必须**复用**它，而不是再读一遍
    （再读一遍的表现是总取数翻倍，而"读数怎么分摊"这件事本身在结果里看不出来）。
    """
    auto = mq.hybrid(vector=QUERY, follower=SEED_USER, min_voteup=MIN_VOTEUP, k=K)
    assert auto.order == "relational_first", \
        f"这个夹具上 auto 应当选关系先（PRE×12 = 0.0816 ≤ BRUTE×106 = 0.1166）"
    pinned = mq.hybrid(vector=QUERY, follower=SEED_USER, min_voteup=MIN_VOTEUP,
                       k=K, order="relational_first")
    assert auto.work == pinned.work, \
        f"auto 与钉死的同一条路取数不同（{auto.work} vs {pinned.work}）——多半是枚举了两遍"
    assert auto.work["relational_rows"] + auto.work["planning_rows"] == RANGE_ROWS
    assert ids(auto) == ids(pinned)


def test_changing_a_cost_constant_changes_the_chosen_order(mq, monkeypatch):
    """**改代价常数会改变选择**——这是"规划器真的在算"的判据。

    **断两个具体值，不是只断"不相等"**：只断 `!=` 的话，一个"永远抛异常"的 `explain`
    也会以非预期异常收场，看起来像红、其实什么都没测（本线为这类空转栽过多次）。
    两个值都是算出来的：`PRE=6.8e-3`、`BRUTE=1.1e-3`、`m=12`、`n_live=106` ⇒
    `0.0816 ≤ 0.1166`（关系先）；把 pre 乘 100 ⇒ `8.16 > 0.1166`（向量先）。

    **这条判据还钉着一处陷阱**：`PRE_MS_PER_VEC` 必须以**模块属性**的方式读
    （`optimizer_cost.PRE_MS_PER_VEC`），而不是在 import 时绑成局部名——
    线 4 的 `db.py` 正是 `from … import PRE_MS_PER_VEC` 那种写法，
    照抄过来这个 `monkeypatch` 会一点作用都没有（代价常数改了、计划不变）。
    """
    before = mq.explain(vector=QUERY, follower=SEED_USER, min_voteup=MIN_VOTEUP, k=K)
    assert before.order == "relational_first", f"改之前应当是关系先，实测 {before.order}"
    assert before.m_rows == len(CANDIDATES) and before.n_live == N_LIVE
    assert before.relational_ms == pytest.approx(cost.PRE_MS_PER_VEC * len(CANDIDATES))
    assert before.vector_ms == pytest.approx(cost.BRUTE_MS_PER_VEC * N_LIVE)
    assert before.crossover_rows == pytest.approx(
        cost.BRUTE_MS_PER_VEC / cost.PRE_MS_PER_VEC * N_LIVE)
    monkeypatch.setattr(cost, "PRE_MS_PER_VEC", cost.PRE_MS_PER_VEC * 100)
    after = mq.explain(vector=QUERY, follower=SEED_USER, min_voteup=MIN_VOTEUP, k=K)
    assert after.order == "vector_first", \
        f"把 pre 内核价乘 100 之后应当翻到向量先，实测 {after.order}"
    assert before.order != after.order


# ---------------------------------------------------------------- 🔴 的判据


def test_the_new_query_takes_no_content_ids_bridge(mq):
    """🔴 的判据：新的 `hybrid` **不许接受 `content_ids=`**。

    那个参数是线 4"两个库"时代的桥（关系侧的 `content_id` ↔ 向量侧的 `doc_id`），
    要调用方每次自己维护；而这里三个投影同属一个库、同一个提交点——**没有桥要搭**。
    "没有这个参数就写不出两库版本"这句话因此是可以被断言的形式。

    **而线 4 那条旧路仍然有它**：它是被"移出被测路径"，不是被删掉（spec §4.5）。
    """
    parameters = list(inspect.signature(MultiModelStore.hybrid).parameters)
    assert parameters == ["self", "text", "follower", "min_voteup", "k", "order", "vector"], \
        f"hybrid 的参数表变了：{parameters}"
    assert "content_ids" not in parameters
    with pytest.raises(TypeError):
        mq.hybrid(vector=QUERY, follower=SEED_USER, k=K, content_ids=[1, 2, 3])


def test_the_one_store_really_owns_all_three_projections(mq):
    """三个投影在**同一个库**里、且 I-MODEL 是干净的——🔴 那句裁定的事实前提。

    "落在 `MultiModelStore` 上"的理由就是这一条：图（边段 + 节点映射）、关系（行段）、
    向量（`vectors.seg`）都在一个目录里，`verify()` 一次说清三者的缺口。
    """
    assert mq.projections == ("row", "vector", "graph")
    assert set(mq.kinds()) >= {"user", "question", "answer"}
    assert mq.edge_count("follow") == len(EDGES)
    assert len(mq.vector_live_rows()) == N_LIVE
    report = mq.verify()
    assert report.gaps == (), f"夹具自己就有 I-MODEL 缺口：{report.gaps}"
    assert report.unverified == (), f"有验不了的投影：{report.unverified}"
    assert report.ok and report.fully_verified
    assert expected_projections(EntityKey("answer", 0).kind) == ("row", "vector")


# ---------------------------------------------------------------- 入口校验与边界


def test_a_query_on_a_store_without_any_vector_is_refused(tmp_path):
    """没有向量投影的库**当场报错**，不是"所有惩罚都是 0 于是随便选一条路"。

    一条"代价恒等于 0"的计划不是选出来的——`auto` 会落在 `<=` 的左边，
    而那件事与"关系先真的更便宜"在读数上分不开。
    """
    store = MultiModelStore(tmp_path / "nov")
    store.create()
    store.put_row(EntityKey("answer", 1000), {"author_id": uid(1), "voteup_count": 900})
    try:
        with pytest.raises(ValueError, match="还没有向量投影"):
            store.hybrid(vector=QUERY, follower=uid(1), k=K)
        with pytest.raises(ValueError, match="还没有向量投影"):
            store.explain(vector=QUERY, follower=uid(1), k=K)
        assert store.relational_part(follower=None) == [
            EntityKey("answer", 1000)]          # 关系侧照样能问（它不要向量）
    finally:
        store.close()


def test_it_skips_a_candidate_that_cannot_be_scored(tmp_path):
    """打不了分的候选 ⇒ **跳过**，三条路同一个口径（Task 19 的裁定②，取代旧裁定）。

    ## 这条用例的旧读数（**被取代，不是被放宽**）

    它原来叫 `test_it_refuses_a_candidate_that_has_no_vector`，断的是：

        with pytest.raises(ValueError, match="却没有向量可取"):
            store.hybrid(vector=QUERY, follower=uid(0), k=K, order="relational_first")
        with pytest.raises(ValueError, match="却没有向量可取"):
            store.hybrid(vector=QUERY, follower=uid(0), k=K, order="graph_first")
        assert ids(store.hybrid(..., order="vector_first")) == [1000]

    即在关系侧那两条路上**当场报错**。那个裁定担心的是"静默跳过"与"库里就是这么多"
    在读数上分不开——而它成立的前提是"缺向量只可能意味着损坏"。

    Task 19 之后那个前提没了：**没有文本的实体不欠向量投影**（裁定①，它压根没有向量
    行），"缺向量"于是成了一个**合法状态**。而"一个无法打分的候选在相似度查询里不可能
    是答案"，所以现在三条路**都跳过它**——不统一的话，"三种顺序结果相同"（本方案的
    核心判据）只在**当前这份数据**上碰巧成立。

    ## 新读数（每一条都不比旧的少）

    * `relational_part(...)` 照样**枚举得到**那两条（跳过发生在打分那一步，不在取数）——
      "它不在结果里"与"它不在候选里"必须分得开；
    * `relational_first` / `graph_first` / `vector_first` **三条路都跑通**，且都**只**返回
      1000（打不了分的那条不在结果里）；
    * 三条路的**结果逐条相同**：这是裁定②真正要的读数（旧读数下它们互相矛盾）。
    """
    store = MultiModelStore(tmp_path / "half")
    store.create()
    store.put(EntityKey("answer", 1000),
              row={"author_id": uid(1), "voteup_count": 900}, vector=[1.0, 0.0])
    store.put_row(EntityKey("answer", 1001), {"author_id": uid(1), "voteup_count": 800})
    store.put_edge("follow", uid(0), uid(1))
    try:
        assert len(store.relational_part(follower=uid(0), min_voteup=100)) == 2
        for order in ("relational_first", "graph_first", "vector_first"):
            assert ids(store.hybrid(vector=QUERY, follower=uid(0), k=K,
                                    order=order)) == [1000], order
        # 正面读数：能打分的那一条**真的**打过分（不是"三条路都返回空"）。
        scored = store.hybrid(vector=QUERY, follower=uid(0), k=K, order="relational_first")
        assert scored.work["vector_scored"] == 1, scored.work
    finally:
        store.close()


def test_a_zero_vector_in_the_library_is_skipped_but_never_scored_as_zero(mq, tmp_path):
    """零向量：**排序路径上跳过**，但**既不按 0 分处理、也不许把 `_cosine` 改软**。

    ## 这条用例的旧读数（**被取代，不是被放宽**）

    它原来叫 `test_a_zero_vector_is_refused_instead_of_scoring_zero`，四块断言：

    | 旧断言 | 现在 |
    |---|---|
    | `_cosine([0,0],[1,0])` 抛"零向量" | **一字不动**（`_cosine` 一个字没改） |
    | `_cosine([1,0],[0,0])` 抛"零向量" | **一字不动**（同上） |
    | `hybrid(vector=[0,0], …)` 抛"查询向量是" | **一字不动**——裁定③ 的**可达落点** |
    | `store.hybrid(vector=QUERY, …)` 遇库里那条零向量 ⇒ 抛"零向量" | **被取代**：跑得通，而那条实体**不在结果里** |

    第四块是 spec §6.2 的裁定②故意改掉的行为：**"没有方向的向量"在相似度检索里不可能
    是候选，跳过是语义精确的**。旧的那句"抛"在**同一个夹具**上把三条路拆成
    "两条抛、一条跑通"（`auto` 在这一格选的是 `vector_first`：m=2 > m*=0.324），
    而那正是真库 `build/mm_real/mm` 上的现象（23 条零向量让 `--order vector_first`
    退出码 1）。**跳过 ≠ 按 0 分处理**：它连名次都不进——下面 `vector_scored` 那一格
    钉着这一条（真打分的只有 1 条，不是 2 条）。

    裁定③ 依赖的是**前三块**：`_cosine` 与查询侧那两句是"零向量没有方向"唯一的权威，
    谁把它们改成返回 0 分（或改成跳过），`hybrid(vector=[0,0])` 那条路就再也没有闸了。
    """
    with pytest.raises(ValueError, match="零向量"):
        _cosine([0.0, 0.0], [1.0, 0.0])
    with pytest.raises(ValueError, match="零向量"):
        _cosine([1.0, 0.0], [0.0, 0.0])
    # 查询向量自己是零向量：**在打分之前**就该报错（"查询向量是"这句只有这一处）
    with pytest.raises(ValueError, match="查询向量是"):
        mq.hybrid(vector=[0.0, 0.0], follower=SEED_USER, k=K)
    store = MultiModelStore(tmp_path / "zero")
    store.create()
    # 库里存一条零向量（`_check_vector` 只校验形状，不校验方向），另一条是正常的
    store.put(EntityKey("answer", 1000),
              row={"author_id": uid(1), "voteup_count": 900}, vector=[1.0, 0.0])
    store.put(EntityKey("answer", 1001),
              row={"author_id": uid(1), "voteup_count": 800}, vector=[0.0, 0.0])
    store.put_edge("follow", uid(0), uid(1))
    try:
        # 三条路都跑得通，且零向量那条**不在结果里**（跳过，不是"与谁都不像"）。
        for order in ("auto", "relational_first", "graph_first", "vector_first"):
            result = store.hybrid(vector=QUERY, follower=uid(0), k=K, order=order)
            assert ids(result) == [1000], order
            assert result.work["vector_scored"] == 1, (order, result.work)
        # `auto` 这一格走的是 `vector_first`（m=2 > m*=0.324）——旧读数就是在这里抛的。
        assert store.explain(vector=QUERY, follower=uid(0), k=K).order == "vector_first"
    finally:
        store.close()


def test_the_query_vector_must_be_given_exactly_once(mq):
    """`text` / `vector`：**两个都不给、或都给，都当场报错**。

    "两个都给"不许静默取一个：取谁是一个隐式决定，而两者不一致时结果会变、不会报错。
    """
    with pytest.raises(ValueError, match="必须给一个"):
        mq.hybrid(follower=SEED_USER, k=K)
    with pytest.raises(ValueError, match="只能给一个"):
        mq.hybrid(text="地震", vector=QUERY, follower=SEED_USER, k=K)


def test_a_query_vector_of_the_wrong_dimension_is_refused(mq):
    """查询向量维度必须与这个库的向量空间一致（两条向量混在一个空间里，分数是错的而不报错）。"""
    with pytest.raises(ValueError, match="查询向量有 3 维"):
        mq.hybrid(vector=[1.0, 0.0, 0.0], follower=SEED_USER, k=K)


def test_text_is_embedded_by_the_injected_model(tmp_path):
    """`text=` 那条路：**模型由调用方给**（`embedding=`），而且它的输出真的被用上了。

    `MultiModelStore` 原本没有嵌入模型，而计划 Task 13 的样例全用 `text=`——
    裁定是可选注入（与 `SentiDB(data_dir, embedding=…)` 同一个做法），**绝不猜一个模型**：
    换一个模型就是换一个向量空间，分数会全变而不报错。

    判据不是"没抛异常"，而是**同一段文本与显式给向量给出同一批结果**。
    """
    class _Stub:
        """两句文本 → 两个正交方向：`甲` 与回答 0/1 的向量同向，`乙` 与它们正交。"""
        def embed(self, texts):
            return [[1.0, 0.0] if "甲" in text else [0.0, 1.0] for text in texts]

    store = MultiModelStore(tmp_path / "embed", embedding=_Stub())
    store.create()
    store.put(EntityKey("answer", 1000),
              row={"author_id": uid(1), "voteup_count": 900}, vector=[1.0, 0.0])
    store.put(EntityKey("answer", 1001),
              row={"author_id": uid(1), "voteup_count": 800}, vector=[0.0, 1.0])
    store.put_edge("follow", uid(0), uid(1))
    try:
        by_text = store.hybrid(text="甲", follower=uid(0), k=K)
        by_vector = store.hybrid(vector=[1.0, 0.0], follower=uid(0), k=K)
        assert ids(by_text) == ids(by_vector) == [1000, 1001], \
            f"text 那条路的名次不对：{[r['src_id'] for r in by_text]}"
        assert [row["score"] for row in by_text] == [1.0, 0.0]
        with pytest.raises(ValueError, match="text 必须是非空字符串"):
            store.hybrid(text="", follower=uid(0), k=K)
        with pytest.raises(ValueError, match="text 必须是非空字符串"):
            store.hybrid(text=123, follower=uid(0), k=K)
    finally:
        store.close()


def test_text_is_refused_without_an_embedding_model(mq):
    """不给 `embedding=` 就不能用 `text=`——报错里要指向**两条出路**（给模型，或给向量）。"""
    assert mq.embedding is None
    with pytest.raises(ValueError, match="没有给 embedding="):
        mq.hybrid(text="地震", follower=SEED_USER, k=K)


def test_a_bad_embedding_object_is_refused_at_construction(tmp_path):
    """`embedding=` 必须有一个可调用的 `embed(texts)`——**建库时就拦**。

    放到第一次查询才炸的表现是：一个拼错的模型参数让库"读得开、查不了"。
    """
    with pytest.raises(ValueError, match="可调用的 `embed"):
        MultiModelStore(tmp_path / "bad1", embedding=object())
    with pytest.raises(ValueError, match="可调用的 `embed"):
        MultiModelStore(tmp_path / "bad2", embedding={"embed": "不是函数"})
    ok = MultiModelStore(tmp_path / "ok3", embedding=type("M", (), {"embed": staticmethod(
        lambda texts: [[1.0, 0.0]] * len(texts))})())
    assert ok.embedding is not None


@pytest.mark.parametrize("kwargs, message", [
    ({"k": 0}, "k 必须 ≥ 1"),
    ({"k": -1}, "k 必须 ≥ 1"),
    ({"k": True}, "k 必须是整数"),
    ({"k": "10"}, "k 必须是整数"),
    ({"k": None}, "k 不能是 None"),
    ({"min_voteup": -1}, "min_voteup 必须 ≥ 0"),
    ({"min_voteup": 1.5}, "min_voteup 必须是整数"),
    ({"order": "relational"}, "未知的执行顺序"),
    ({"order": None}, "order 不能是 None"),
    ({"order": 3}, "未知的执行顺序"),
])
def test_bad_counts_and_orders_are_refused(mq, kwargs, message):
    """计数参数与 `order` 的校验。**`None` 先于类型校验**（仓库规矩第 2 条）。

    线 4 的顺序名是 `relational` / `vector`（不带 `_first`），照着那边写会当场报错——
    静默退到 `auto` 会让"钉死的顺序"变成一句空话。
    """
    call = {"vector": QUERY, "follower": SEED_USER, "k": K}
    call.update(kwargs)
    with pytest.raises(ValueError, match=message):
        mq.hybrid(**call)
    with pytest.raises(ValueError, match=message):
        mq.explain(**call)


def test_graph_first_needs_a_follower(mq):
    """`order='graph_first'` 要一个关注对象：那条路的第一步就是遍历 follows。"""
    with pytest.raises(ValueError, match="graph_first"):
        mq.hybrid(vector=QUERY, follower=None, k=K, order="graph_first")
    for order in HYBRID_ORDERS:
        if order in ("auto", "graph_first"):
            continue
        assert mq.hybrid(vector=QUERY, follower=None, k=K, order=order).order == order


def test_a_follower_with_no_followees_gives_an_empty_answer_not_an_error(mq):
    """关注集合为空 ⇒ **空结果**（`candidates == 0`、`exhausted`），不是报错。

    它是"我关注的人一个都没写过"（一个结论），与"这条查询根本没有关注条件"
    （`follower=None`，89 条）必须分得开——两者的读数都在这一条里。

    `relational_rows` 是 **89 而不是 0**：空关注集合是**逐行判定**那一层筛掉的
    （`InSet` 不是区间，进不了索引），而候选行在那之前已经按 `voteup_count > 100`
    从索引里读出来了。这与"干脆没去读"是两件事，读数上必须能分开。
    """
    nobody = mq.hybrid(vector=QUERY, follower=uid(9), min_voteup=MIN_VOTEUP, k=K)
    assert list(nobody) == [] and nobody.candidates == 0
    assert nobody.returned == 0 and nobody.exhausted is True
    assert nobody.work == {"graph_nodes": 1, "relational_rows": RANGE_ROWS,
                           "vector_scored": 0, "planning_rows": 0}
    every = mq.hybrid(vector=QUERY, follower=None, min_voteup=MIN_VOTEUP, k=K)
    assert every.candidates == RANGE_ROWS
    assert ids(every) != ids(nobody)


def test_the_oracle_and_the_implementation_are_two_different_codepaths(oracle):
    """oracle 的独立性本身也要有读数：`range_answers` 与 `followee_answers` 不同。"""
    assert oracle.range_answers(MIN_VOTEUP) != oracle.followee_answers(SEED_USER, MIN_VOTEUP)
    assert len(oracle.followee_answers(SEED_USER, MIN_VOTEUP)) == len(CANDIDATES)


def test_cosine_refuses_two_vectors_of_different_dimensions():
    """`_cosine` 的维度守卫有**直接用例**（它走不到主路径上：两边的维度都由库那一处定）。

    没有它时 `zip` 会**静默截断**——4 维与 2 维算出"看起来正常"的分数。
    """
    assert _cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert _cosine([2.0, 0.0], [5.0, 0.0]) == pytest.approx(1.0)      # 模长不影响余弦
    assert _cosine([1.0, 0.0], [1.0, 1.0]) == pytest.approx(math.sqrt(0.5))
    with pytest.raises(ValueError, match="维度不一样"):
        _cosine([1.0, 0.0], [1.0, 0.0, 0.0])
