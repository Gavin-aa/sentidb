"""线 5 Task 11（连接真执行）的**四条判据读数**（现跑，口径随读数写）。

判据与口径（spec §11 第 6 条：实测数字必须连口径一起写）：

1. **逐行对拍**：三表连接 × 四种 `selectivity_of` × 四条谓词，与 SQLite oracle
   逐行相同，且**样本非空**（空对空是恒真）。口径：`src_id` 的排序列表相等。
2. **不为估而数**：同一条连接跑两遍，`row_reads`（口径：一次 `_row_at` 算一次）
   的**两次增量必须相等**；第二遍的估计函数记录自己被调了几次（防空转）。
3. **连接顺序改变取数**：把 `plan_join` 换成固定顺序，**表→取数次数**这份读数
   真的换了人。
4. **下推**：第一步的取数次数 < 该表全表行数，且等于 oracle 数出来的命中行数。

用法：`python scripts/measure_line5_task11_join.py`
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests"))

from sentidb.identity import EntityKey                                      # noqa: E402
from sentidb.multimodel import MultiModelStore                              # noqa: E402
from sentidb.predicate import parse                                         # noqa: E402
from sentidb.relational import join                                         # noqa: E402
from test_join_exec import (ANSWERS, JOINS, NO_ANSWER_USERS, QUESTIONS, USERS,  # noqa: E402
                            _JoinOracle, _fixed_plan, ids, uid)

CASES = [
    ('a."voteup_count" > 100', "answer.voteup_count > 100"),
    ('a."comment_count" = 0', "answer.comment_count = 0"),
    ('a."voteup_count" > 100 AND a."comment_count" = 0',
     "answer.voteup_count > 100 and answer.comment_count = 0"),
    ('a."voteup_count" > 250 OR a."comment_count" = 0',
     "answer.voteup_count > 250 or answer.comment_count = 0"),
]
SELECTIVITIES = [0.01, 0.1, 0.5, 1.0]


def build(path):
    s = MultiModelStore(path)
    s.create()
    for i in range(USERS):
        s.put_row(EntityKey("user", uid(i)),
                  {"name": f"用户{i}", "headline": f"签名{i}", "follower_count": i * 3,
                   "answer_count": 1 if i < USERS - NO_ANSWER_USERS else 0})
    for i in range(QUESTIONS):
        s.put_row(EntityKey("question", 3001 + i), {"title": f"问题{i}", "created_at": i})
    for i in range(ANSWERS):
        s.put_row(EntityKey("answer", 1000 + i),
                  {"author_id": uid(i % (USERS - NO_ANSWER_USERS)),
                   "question_id": 3001 + (i % QUESTIONS), "body_text": f"正文 {i}",
                   "voteup_count": i * 10, "comment_count": i % 5, "created_at": i})
    return s


def main():
    tmp = tempfile.mkdtemp(prefix="task11-")
    s = build(os.path.join(tmp, "mm"))
    oracle = _JoinOracle(s)
    print(f"夹具：{USERS} user / {QUESTIONS} question / {ANSWERS} answer"
          f"（口径：answer.voteup_count = i*10、comment_count = i%5、"
          f"author_id = uid(i%{USERS - NO_ANSWER_USERS})、question_id = 3001+i%{QUESTIONS}）")

    print("\n（一）判据 1：逐行对拍（口径：answer.src_id 的排序列表；selectivity_of 给常数）")
    for sql, expr in CASES:
        want = oracle.query(sql)
        line = [f"{expr:60s} oracle={len(want):3d}"]
        for sel in SELECTIVITIES:
            got = ids(join.execute_join(s, base="answer", joins=JOINS, where=parse(expr),
                                        selectivity_of=lambda *a, _s=sel: _s))
            line.append(f"s={sel}:{'✓' if got == want else '✗'} {len(got):3d}")
        print("  " + " | ".join(line))

    print("\n（二）判据 2：不为估而数（口径：MultiModelStore.row_reads 的增量）")
    where = parse("answer.voteup_count > 100")
    a0 = s.row_reads
    join.execute_join(s, base="answer", joins=JOINS, where=where,
                      selectivity_of=lambda *a: 0.1)
    own = s.row_reads - a0
    calls = []

    def counting(table, column, op, value):
        calls.append(1)
        return 0.1

    a1 = s.row_reads
    join.execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=counting)
    print(f"  纯估计函数的连接自身取数 = {own}")
    print(f"  带计数估计函数的连接取数   = {s.row_reads - a1}"
          f"（估计函数被调 {len(calls)} 次）")
    print(f"  两者相等 = {s.row_reads - a1 == own}；估计函数被调用过 = {bool(calls)}")

    print("\n（三）判据 3：连接顺序改变取数（口径：JoinResult.fetches，表→次数）")
    est = lambda t, *a: 0.05 if t == "answer" else 1.0
    greedy = join.execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=est)
    real = join.plan_join
    join.plan_join = _fixed_plan(["user", "answer", "question"])
    try:
        forced = join.execute_join(s, base="answer", joins=JOINS, where=where,
                                   selectivity_of=est)
    finally:
        join.plan_join = real
    print(f"  贪心（真 plan_join）  顺序={greedy.order} 取数={greedy.fetches} 合计={greedy.row_reads}")
    print(f"  固定（user 打头）     顺序={forced.order} 取数={forced.fetches} 合计={forced.row_reads}")
    print(f"  表→次数 换了人 = {greedy.fetches != forced.fetches}；"
          f"答案逐条相同 = {ids(greedy) == ids(forced)}")

    print("\n（四）判据 4：谓词下推（口径：第一步的取数次数 vs 该表全表行数）")
    want = oracle.query('a."voteup_count" > 100')
    pushed = join.execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=est)
    plain = join.execute_join(s, base="answer", joins=JOINS, where=None, selectivity_of=est)
    print(f"  三表连接的基表行数（answer）= {s.rows_in('answer')}")
    print(f"  下推：第一步 = {pushed.order[0]}，取数 = {pushed.fetches['answer']}"
          f"，oracle 命中 = {len(want)}")
    print(f"  不下推：第一步 = {plain.order[0]}，取数 = {plain.fetches['answer']}")
    print(f"  下推后取数 < 全表行数 = {pushed.fetches['answer'] < s.rows_in('answer')}")

    print("\n（五）索引探测的正面读数（口径：逐键探测读的是命中的行）")
    probe = join.execute_join(s, base="question", joins=[("answer", "src_id", "question_id")],
                              where=parse("question.src_id = 3001"))
    print(f"  顺序={probe.order} 取数={probe.fetches}"
          f"（questions 全表 {s.rows_in('question')} 行、answer 全表 {s.rows_in('answer')} 行）")

    oracle.close()
    s.close()


if __name__ == "__main__":
    main()
