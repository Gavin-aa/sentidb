#!/usr/bin/env python
"""线 5 Task 13 的真库端到端实测：多模型查询跑在**真数据**上。

    python scripts/measure_line5_task13_hybrid.py                 # 按"候选最多"挑种子
    python scripts/measure_line5_task13_hybrid.py --seed <32位hex>
    python scripts/measure_line5_task13_hybrid.py --keep DIR      # 把建好的库留在 DIR 下

数据分**一个**库（这正是本 Task 与线 4 的差别）：

* `data/relational.db`（真库，**只读**打开）→ `MultiModelStore` 的**行段**与**边段**；
* 向量段由 `HashingEmbedding` 从正文现建（真数据里没有向量列；线 4 的 showcase 也是
  这么建的，所以两边的 `n_live` 有可比性）。

    "我关注的人写的、赞同 > 100 的回答里，和这句话最像的 10 条"
    = 图（follows）+ 关系（voteup_count）+ 向量（相似度），**一次计划、一个提交点**

报告四件事（缺一件这个 showcase 就不算数）：

1. 关系侧候选 `m`、向量侧 `n_live`、翻转点 `m*`（spec §7.3：`m* = 0.162 × n_live`）；
2. 三条顺序各自的**取数读数**，以及"结果相同"；
3. 规划器选了哪条路、两个代价各是多少；
4. **关系部分与 `data/relational.db` 上的裸 SQL 逐条相同**——真值来自另一个进程里的
   SQLite，不复用被测代码一行（spec §11 第 4 条）。

## 两个口径必须写在读数旁边

* **只装"有正文"的回答**（1433 条 / 全库 1439 条）：`HashingEmbedding` 对空正文给的是
  **零向量**（没有方向），而本实现拒收零向量。所以那 6 条既不进行段也不进向量段——
  脚本把"这 6 条里有没有本次种子的候选"单独查一遍并报出来，好让 `m` 与线 4 那个
  214 的对比是**同口径**的。
* **`data/` 一个字节都不动**：真库用 `mode=ro` 打开，工作目录在临时目录里（或 `--keep`
  指定的地方，那也不会是 `data/`）。
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sentidb.embedding.hashing import HashingEmbedding          # noqa: E402
from sentidb.identity import EntityKey                          # noqa: E402
from sentidb.multimodel import MultiModelStore                  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "relational.db"
K = 10
MIN_VOTEUP = 100
DIM = 128
QUERY_TEXT = "中美关税对市场的影响"

#: 线 4 在**同一个种子**上量到的三个数（`data/relational.db` + 按正文现建的向量库）。
#: 写在这里是为了让"新实现给出不同的数"这件事**可见**，不是拿来当验收标准。
LINE4 = {"m": 214, "crossover": 232, "n_live": 1433}

CANDIDATE_SQL = """
SELECT f.follower_id AS who, COUNT(DISTINCT a.answer_id) AS m
  FROM follows f JOIN answers a ON a.author_id = f.followee_id
 WHERE a.voteup_count > ?
   AND a.body_text IS NOT NULL AND a.body_text <> ''
 GROUP BY f.follower_id ORDER BY m DESC, who
"""


def connect():
    """**只读**打开真库（`mode=ro`）：这个脚本一个字节都不许写进 `data/`。"""
    return sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)


def pick_seed(con, wanted):
    rows = [tuple(r) for r in con.execute(CANDIDATE_SQL, (MIN_VOTEUP,))]
    if wanted:
        for who, m in rows:
            if who == wanted:
                return who, m, rows
        raise SystemExit(f"{wanted} 不在候选人里（它不是任何一条边的主体，或候选为 0）")
    if not rows:
        raise SystemExit("真库里没有'关注 + 高赞'的种子用户")
    return rows[0][0], rows[0][1], rows


def build(work: Path, con) -> MultiModelStore:
    """把真库装进 `MultiModelStore`：行段（回答）+ 向量段 + 边段（关注）。"""
    store = MultiModelStore(work / "mm", embedding=HashingEmbedding(DIM))
    store.create()
    started = time.perf_counter()
    rows = list(con.execute(
        "SELECT answer_id, question_id, author_id, body_text, voteup_count, comment_count,"
        "       created_at FROM answers"
        " WHERE body_text IS NOT NULL AND body_text <> '' ORDER BY answer_id"))
    model = HashingEmbedding(DIM)
    for answer_id, question_id, author_id, body, voteup, comment, created in rows:
        store.put(EntityKey("answer", answer_id),
                  row={"author_id": author_id, "question_id": question_id,
                       "body_text": body, "voteup_count": voteup,
                       "comment_count": comment, "created_at": created},
                  vector=[float(x) for x in model.embed([body])[0]])
    edges = list(con.execute("SELECT follower_id, followee_id FROM follows"))
    for src, dst in edges:
        store.put_edge("follow", src, dst)
    print(f"装载：{len(rows)} 条回答（含向量）+ {len(edges)} 条关注边，"
          f"耗时 {time.perf_counter() - started:.1f}s")
    return store


def main() -> int:
    parser = argparse.ArgumentParser(description="多模型查询的真库端到端实测")
    parser.add_argument("--seed", default=None, help="种子用户 id（32 位 hex）")
    parser.add_argument("--k", type=int, default=K)
    parser.add_argument("--keep", default=None, metavar="DIR",
                        help="把建好的库留在这个路径下（默认跑完就删）")
    parser.add_argument("--no-build", action="store_true",
                        help="配合 --keep：复用那个目录里已经建好的库（省掉装载时间）")
    args = parser.parse_args()

    if not DB.is_file():
        print(f"真库不在本机：{DB}（data/ 不入库）")
        return 2

    keep = Path(args.keep).resolve() if args.keep else None
    if keep is not None and (keep == ROOT / "data" or (ROOT / "data") in keep.parents):
        raise SystemExit("工作目录不许落在 data/ 里——那里的东西绝不入库、也不许改写")

    con = connect()
    try:
        seed, m_sql, rows = pick_seed(con, args.seed)
        name = con.execute("SELECT name FROM users WHERE user_id = ?", (seed,)).fetchone()
        print(f"真库 {DB}（只读）；种子 {seed}（{name[0] if name else '（没有这一行）'}）")
        print(f"候选最多的前 5 个种子：{[(w[:8] + '…', m) for w, m in rows[:5]]}")
        # 那 6 条没有正文的回答里，有没有本次种子的候选？（口径必须写清）
        bodyless = con.execute(
            "SELECT COUNT(DISTINCT a.answer_id) FROM answers a JOIN follows f"
            "  ON f.followee_id = a.author_id"
            " WHERE f.follower_id = ? AND a.voteup_count > ?"
            "   AND (a.body_text IS NULL OR a.body_text = '')", (seed, MIN_VOTEUP)).fetchone()[0]
        print(f"口径：行段只装'有正文'的回答（1433 / 全库 1439）；"
              f"本次种子里正文为空的候选有 {bodyless} 条（>0 时下面的 m 与线 4 的 214 不同口径）")

        if keep is not None:
            if args.no_build:
                work = keep
                store = MultiModelStore(work / "mm", embedding=HashingEmbedding(DIM))
            else:
                if keep.exists():
                    shutil.rmtree(keep)
                keep.mkdir(parents=True)
                store = build(keep, con)
        else:
            work = Path(tempfile.mkdtemp(prefix="hybrid_task13_"))
            try:
                store = build(work, con)
            except BaseException:
                shutil.rmtree(work, ignore_errors=True)
                raise

        try:
            report = store.verify()
            n_live = len(store.vector_live_rows())
            print(f"\n库：kinds={store.kinds()}；向量活行 {n_live}；边 {store.edge_count('follow')}；"
                  f"projections={store.projections}")
            print(f"verify：ok={report.ok} fully_verified={report.fully_verified} "
                  f"unverified={report.unverified} gaps={len(report.gaps)}")

            plan = store.explain(text=QUERY_TEXT, follower=seed, min_voteup=MIN_VOTEUP, k=args.k)
            print(f"\n计划：order={plan.order} m={plan.m_rows} n_live={plan.n_live} "
                  f"关系先={plan.relational_ms:.3f}ms 向量先={plan.vector_ms:.3f}ms "
                  f"翻转点 m*={plan.crossover_rows:.1f}")
            print(f"  理由：{plan.reason}")
            print(f"  线 4 在同一个种子上量到的是 m={LINE4['m']}、m*={LINE4['crossover']}、"
                  f"n_live={LINE4['n_live']}——**新实现的数如实报，不比照它验收**")

            # ---- 关系部分与裸 SQL 逐条相同（真值在另一个进程的 SQLite 里）----
            mine = store.relational_part(follower=seed, min_voteup=MIN_VOTEUP)
            truth = sorted(EntityKey("answer", r[0]) for r in con.execute(
                "SELECT DISTINCT a.answer_id FROM answers a JOIN follows f"
                "  ON f.followee_id = a.author_id"
                " WHERE f.follower_id = ? AND a.voteup_count > ?"
                "   AND a.body_text IS NOT NULL AND a.body_text <> ''",
                (seed, MIN_VOTEUP)))
            print(f"\n关系部分：自研 {len(mine)} 条 vs 裸 SQL {len(truth)} 条；"
                  f"逐条相同 = {mine == truth}")
            assert mine == truth, "自研的关系部分与裸 SQL 不一致"
            assert mine, "两边都是空的——空对空是恒真"

            # ---- 三条顺序 ----
            print(f"\n三条顺序（k={args.k}）：")
            seen = {}
            for order in ("graph_first", "relational_first", "vector_first"):
                result = store.hybrid(text=QUERY_TEXT, follower=seed, min_voteup=MIN_VOTEUP,
                                      k=args.k, order=order)
                seen[order] = sorted(row["src_id"] for row in result)
                print(f"  {order:17} order={result.order:17} n={result.returned:2} "
                      f"cand={result.candidates:4} exhausted={result.exhausted} "
                      f"work={result.work}")
            same = seen["graph_first"] == seen["relational_first"] == seen["vector_first"]
            print(f"  三边结果相同 = {same}；条数 = {len(seen['graph_first'])}")
            assert same or len(seen["graph_first"]) < args.k, \
                "三种顺序给出了**不同**的 k 条结果——那不是'近似'，是错"
            readings = {}
            for order in seen:
                got = store.hybrid(text=QUERY_TEXT, follower=seed, min_voteup=MIN_VOTEUP,
                                   k=args.k, order=order)
                readings[order] = tuple(sorted(got.work.items()))
            print(f"  三种顺序的读数两两不同 = {len(set(readings.values())) == 3}")

            # ---- auto 与钉死同一条路的总取数必须相同 ----
            auto = store.hybrid(text=QUERY_TEXT, follower=seed, min_voteup=MIN_VOTEUP, k=args.k)
            pinned = store.hybrid(text=QUERY_TEXT, follower=seed, min_voteup=MIN_VOTEUP,
                                  k=args.k, order=auto.order)
            totals = {name: value["relational_rows"] + value["planning_rows"]
                      for name, value in (("auto", auto.work), ("pinned", pinned.work))}
            print(f"\nauto 选了 {auto.order}；总关系取数 auto={totals['auto']} "
                  f"pinned={totals['pinned']}（必须相同）")
            assert auto.work == pinned.work, "auto 与钉死同一条路的取数不同——枚举了两遍"
        finally:
            store.close()
            if keep is None:
                shutil.rmtree(work, ignore_errors=True)
    finally:
        con.close()

    print("\n完成；`data/` 一个字节都没动（真库以 mode=ro 打开）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
