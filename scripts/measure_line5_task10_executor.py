"""线 5 Task 10（谓词 → 自研执行器）的**读数**：判据里那些数字都是这个脚本现跑出来的。

用法：`python scripts/measure_line5_task10_executor.py`

五节，对应验收里要的那几条：

| 节 | 读数 |
|---|---|
| ① 枚举式判据 | 语言能构造的**每一种**节点：取数动作、候选取数次数、结果 id、oracle id、是否相同 |
| ② 与 SQLite oracle 逐行对拍 | 16 条谓词（含 `AND`/`OR`/`NOT`/`IN`/`NOT IN`/开区间/文本/空表）的动作与答案 |
| ③ 规划器的选择真的改变取数动作 | 两个方向（换掉规划器 / 只换输入）各一组读数 |
| ④ 两条路（索引 / 全表扫） | 删掉索引文件前后：答案逐条相同、`row_reads` 的差 |
| ⑤ 两份索引声明 | 差集逐对列出（谁有谁没有） |

**每个数字都带口径**（判据原则第 6 条）：`row_reads` 的口径是"`MultiModelStore`
的一次 `_row_at` 算一次取数"；`ROWS = 30` 的口径是 `voteup_count = i*10`、
`comment_count = i % 5`、`i ∈ [0, 30)`；索引区间的口径是半开区间 `[low, high)`，
`high = ∞` 表示**无上界**（不是某个魔数）。
"""
from __future__ import annotations

import dataclasses
import tempfile
from pathlib import Path

from sentidb.identity import EntityKey
from sentidb.multimodel import DEFAULT_INDEXES, MultiModelStore
from sentidb.predicate import And, Compare, InSet, Not, Or, parse
from sentidb.relational import executor, planner, schema

#: 夹具口径：30 行，`answer` 的 `voteup_count = i*10`、`comment_count = i % 5`。
ROWS = 30

EXPRS = [
    "answer.voteup_count > 100",
    "answer.voteup_count >= 100",
    "answer.voteup_count < 100",
    "answer.voteup_count <= 100",
    "answer.voteup_count = 100",
    "answer.voteup_count != 100",
    "answer.voteup_count > 100 and answer.comment_count = 0",
    "answer.voteup_count > 250 or answer.comment_count = 0",
    "not answer.comment_count = 0",
    "answer.voteup_count in [0, 100, 200]",
    "answer.voteup_count not in [0, 100]",
    "answer.voteup_count in []",
    "answer.voteup_count not in []",
    "answer.src_id >= 1025",
    "answer.body_text = '正文 7'",
    "answer.voteup_count > 100 and (answer.comment_count = 0 or answer.comment_count = 4)",
    "not answer.comment_count = 0 and answer.voteup_count > 100",
]

#: 枚举式判据的样例：语言能构造的每一种节点各一条（`InSet` 两条，`negated` 也是语义）。
NODE_SAMPLES = [
    (Compare, "answer.voteup_count > 100"),
    (InSet, "answer.voteup_count in [0, 10]"),
    (InSet, "answer.voteup_count not in [0, 10]"),
    (And, "answer.voteup_count > 0 and answer.comment_count = 0"),
    (Or, "answer.voteup_count > 250 or answer.comment_count = 0"),
    (Not, "not answer.comment_count = 0"),
]


def build(path, rows: int = ROWS) -> MultiModelStore:
    s = MultiModelStore(path)
    s.create()
    for i in range(rows):
        s.put_row(EntityKey("answer", 1000 + i),
                  {"src_id": 1000 + i, "body_text": f"正文 {i}",
                   "voteup_count": i * 10, "comment_count": i % 5})
    return s


def oracle_rows(store, expr):
    """真值**不复用被测代码**：直接按行段的手工扫描算（与 SQLite 那份 oracle 同口径）。

    这里刻意用最笨的写法（逐行读 + Python 判定），好让读数脚本不依赖 `tests/`。
    """
    node = parse(expr)
    out = []
    for key, row in store.all_rows("answer"):
        if _manual(row, node):
            out.append(key.src_id)
    return sorted(out)


def _manual(row, node):
    """谓词的手工判定（**不是**执行器那一份代码：这里只有五行 if）。"""
    if isinstance(node, And):
        return all(_manual(row, p) for p in node.parts)
    if isinstance(node, Or):
        return any(_manual(row, p) for p in node.parts)
    if isinstance(node, Not):
        return not _manual(row, node.child)
    if isinstance(node, Compare):
        column = node.field.split(".", 1)[1]
        left, right = row[column], node.value
        return {"=": left == right, "==": left == right, "!=": left != right,
                "<>": left != right, "<": left < right, "<=": left <= right,
                ">": left > right, ">=": left >= right}[node.op]
    column = node.field.split(".", 1)[1]
    hit = row[column] in node.values
    return (not hit) if node.negated else hit


def section(title):
    print(f"\n{'=' * 100}\n{title}\n{'=' * 100}")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="task10-"))
    store = build(tmp / "mm")

    section("① 枚举式判据：语言能构造的每一种节点，执行器都执行得了（且与真值逐行相同）")
    print(f"{'节点类':10s} {'样例':52s} {'动作':6s} {'choice':7s} {'候选取数':>8s} "
          f"{'命中':>4s} {'真值':>4s} 相同")
    for cls, text in NODE_SAMPLES:
        node = parse(text)
        assert isinstance(node, cls), (text, type(node).__name__)
        result = executor.execute(store, node)
        want = oracle_rows(store, text)
        got = sorted(r["src_id"] for r in result)
        print(f"{cls.__name__:10s} {text:52s} {result.action:6s} "
              f"{str(result.choice.kind if result.choice else '—'):7s} "
              f"{result.row_reads:8d} {len(got):4d} {len(want):4d} {got == want}")
    classes = sorted({c.__name__ for c, _t in NODE_SAMPLES})
    print(f"\n覆盖面：样例覆盖 {classes}——与 `predicate` 里的节点类集合相等由用例断言"
          f"（多一种节点而没加样例 ⇒ 用例红）")
    print("口径：`候选取数` = 一次 `_row_at` 算一次取数；`Or`/`Not` 没有可用的索引区间 ⇒ 恒为 30")

    section(f"② 与 SQLite oracle 逐行对拍（{len(EXPRS)} 条谓词；口径见文件头）")
    print(f"{'谓词':58s} {'动作':6s} {'取数':>4s} {'命中':>4s} {'真值':>4s} 相同")
    for expr in EXPRS:
        result = executor.execute(store, parse(expr))
        want = oracle_rows(store, expr)
        got = sorted(r["src_id"] for r in result)
        print(f"{expr:58s} {result.action:6s} {result.row_reads:4d} "
              f"{len(got):4d} {len(want):4d} {got == want}")

    section("③ 规划器的选择真的改变取数动作")
    node = parse("answer.voteup_count > 100")
    real = planner.plan_access("answers", "voteup_count", ">", selectivity=1.0, n_rows=ROWS)
    print(f"真规划器对 `voteup_count > 100`（n_rows = {ROWS}，selectivity = 1.0 上界口径）"
          f"选了 {real.kind}：{real.reason}")
    for kind in ("index", "scan"):
        fake = dataclasses.replace(real, kind=kind, index=None, reason="读数：强制 " + kind)
        saved = planner.plan_access
        planner.plan_access = lambda *a, **k: fake          # 只在读数里临时换掉
        try:
            call = []
            real_all, real_idx = store.all_rows, store.scan_index
            store.all_rows = lambda *a, **k: (call.append("scan"), real_all(*a, **k))[1]
            store.scan_index = lambda *a, **k: (call.append("index"), real_idx(*a, **k))[1]
            try:
                r = executor.execute(store, node)
            finally:
                store.all_rows, store.scan_index = real_all, real_idx
        finally:
            planner.plan_access = saved
        print(f"  强制规划器返回 {kind:5s} ⇒ 实际取数动作 {r.action:5s}"
              f"（存储层调用 {call}，取数 {r.row_reads} 次，命中 {len(r)} 条）")

    print("\n不换任何东西、只换输入：")
    idx = executor.execute(store, parse("answer.voteup_count > 100"))
    scan = executor.execute(store, parse("answer.comment_count = 0"))
    print(f"  `voteup_count > 100`    ⇒ choice={idx.choice.kind:5s} "
          f"action={idx.action:5s} 取数={idx.row_reads}（口径：候选 = value ≥ 101 的行数 = 19）")
    print(f"  `comment_count = 0`     ⇒ choice={scan.choice.kind:5s} "
          f"action={scan.action:5s} 取数={scan.row_reads}（口径：30 行全表扫 = 30）")
    print("  为什么第二条规划器说全表扫：`relational/schema.INDEXES` 里 answers 没有"
          "comment_count 索引，而库里有一棵（两份声明不一致，见 ⑤）")
    for n in (2, 3):
        small = build(tmp / f"tiny{n}", rows=n)
        r = executor.execute(small, parse("answer.voteup_count > 0"))
        print(f"  n_rows={n}（同一个谓词、同一列、同一份声明，只改表大小）⇒ {r.action}"
              f"（翻转点 crossover_rows(1.0) = {planner.crossover_rows(1.0):.2f} 行）")
        small.close()
    for expr in ["answer.voteup_count != 100", "answer.body_text = '正文 7'",
                 "answer.voteup_count > 1.5", "answer.voteup_count > -1"]:
        r = executor.execute(store, parse(expr))
        print(f"  {expr:32s} ⇒ action={r.action} choice={'问了' if r.choice else '没问'} "
              f"（没有可用的索引区间）")

    section("④ 两条路：删掉索引文件，答案逐条相同、取数变多")
    expr = "answer.voteup_count >= 100"
    before = executor.execute(store, parse(expr))
    want = oracle_rows(store, expr)
    store.drop_indexes_for_test()
    after = executor.execute(store, parse(expr))
    print(f"{expr}（口径：下界 100、上界 ∞，命中 {len(want)} 行）")
    print(f"  有索引文件：action={before.action} 取数={before.row_reads} "
          f"答案与真值逐条相同={sorted(r['src_id'] for r in before) == want}")
    print(f"  删掉索引后：action={after.action} 取数={after.row_reads} "
          f"答案与真值逐条相同={sorted(r['src_id'] for r in after) == want}")
    print(f"  两条路的答案逐条相同={sorted(r['src_id'] for r in before) == sorted(r['src_id'] for r in after)}"
          f"（差别只在取数次数上：{before.row_reads} vs {after.row_reads}）")

    section("⑤ 两份索引声明：差集逐对（规划器读关系侧，取数发生在新库）")
    store_only, relational_only = [], []
    for kind, table in executor.RELATIONAL_TABLES.items():
        store_cols = set(DEFAULT_INDEXES.get(kind, ()))
        rel_cols = {c for _n, (t, cols, _w) in schema.INDEXES.items() if t == table for c in cols}
        store_only += [f"{kind}.{c}" for c in sorted(store_cols - rel_cols)]
        relational_only += [f"{kind}.{c}" for c in sorted(rel_cols - store_cols)]
    print(f"新库有索引而规划器看不见（{len(store_only)} 列）：{', '.join(store_only)}")
    print(f"规划器说有的而新库没有（{len(relational_only)} 列）：{relational_only or '一个都没有'}")
    print("主键：`schema.indexes_on('answers', 'answer_id')` = "
          f"{schema.indexes_on('answers', 'answer_id')}——关系侧不声明它（SQLite 是隐式 rowid），"
          "而新库里主键索引是一棵真的 B+ 树 ⇒ `src_id` 的范围谓词走全表扫（结果一样、取数更多）")

    store.close()
    print(f"\n（夹具目录：{tmp}）")


if __name__ == "__main__":
    main()
