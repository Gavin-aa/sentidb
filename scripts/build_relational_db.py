#!/usr/bin/env python
"""把抓到的知乎原始数据装进关系模式（`docs/superpowers/specs/2026-09-28-sentidb-relational-schema.md`）。

**这个脚本的作用不是"做个 ETL"，而是拿真实数据去撞模式。** 全部取数与提取规则都在
`sentidb.relational.loader`（那里有实测依据与用例），本脚本只负责：建库 → 调用载入器
→ 把结果与设计文档 §1 的那张表对照着打印出来，并**当场查一遍悬空外键**。

## 用法

    python scripts/build_relational_db.py            # 建库并灌数据
    python scripts/build_relational_db.py --queries  # 顺带跑几条演示查询
    python scripts/build_relational_db.py --keep     # 不清库（看幂等：行数应当一模一样）
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from sentidb.relational import loader
from sentidb.relational.store import RelationalStore

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "crawl" / "raw"
DB = ROOT / "data" / "relational.db"

# 设计文档 §1 的实测数字，逐项对照。**差一个就是发现，要写进报告**，不是改这里。
EXPECTED = [("users", 3690), ("questions", 1398), ("answers", 1439), ("articles", 331),
            ("pins", 552), ("follows", 4115), ("contents", 2299)]


def main() -> int:
    ap = argparse.ArgumentParser(description="把抓到的原始数据装进关系模式")
    ap.add_argument("--queries", action="store_true", help="装完跑几条演示查询")
    ap.add_argument("--keep", action="store_true",
                    help="复用已有的库（用来实测幂等；默认每次从空库重建）")
    args = ap.parse_args()

    if not RAW.is_dir():
        print(f"没有原始数据目录：{RAW}")
        return 2

    t0 = time.time()
    DB.parent.mkdir(parents=True, exist_ok=True)
    if not args.keep:
        for leftover in (DB, DB.with_name(DB.name + "-wal"), DB.with_name(DB.name + "-shm")):
            if leftover.exists():
                leftover.unlink()
    with RelationalStore(DB) as store:
        store.create_schema()
        counts = loader.load_all(store, RAW)
        violations = loader.foreign_key_violations(store)
        states = list(store.execute(
            "SELECT detail_state, COUNT(*) FROM users GROUP BY detail_state ORDER BY 1"))

    print("装入完成，用时 %.1f 秒\n" % (time.time() - t0))
    print("%-22s %8s %8s  %s" % ("表", "实测", "设计文档", ""))
    for table, expected in EXPECTED:
        actual = counts[table]
        print("  %-20s %6d %8d  %s"
              % (table, actual, expected, "" if actual == expected else "!! 与文档不符"))
    print("\n用户来源分布：")
    for state, number in states:
        print("  %-8s %6d" % (state, number))
    print("\n列表版正文更长的回答：%d 条（规则 1：应当接近 0，"
          "那 14 条截断的列表版会输给详情版）" % counts["answers_from_list"])
    print("悬空外键（PRAGMA foreign_key_check）：%d 条" % len(violations))
    if violations:
        print("!! 有悬空外键，前 5 条：%r" % violations[:5])

    if args.queries:
        print("\n" + "=" * 64)
        with RelationalStore(DB) as store:
            for name, sql in DEMO:
                print("\n### %s" % name)
                try:
                    for row in store.execute(sql):
                        print("   ", tuple(row))
                except Exception as exc:                      # noqa: BLE001 —— 演示脚本
                    print("    !", exc)
    print(f"\n库文件：{DB}")
    return 0


DEMO = [
    ("赞同数最高的 5 条回答（索引：idx_answers_voteup）",
     "SELECT a.answer_id, a.voteup_count, u.name, q.title "
     "FROM answers a JOIN users u ON u.user_id=a.author_id "
     "JOIN questions q ON q.question_id=a.question_id "
     "ORDER BY a.voteup_count DESC LIMIT 5"),
    ("最活跃的作者（GROUP BY + 聚合）",
     "SELECT u.name, COUNT(*) n, SUM(a.voteup_count) total "
     "FROM answers a JOIN users u ON u.user_id=a.author_id "
     "GROUP BY u.user_id ORDER BY n DESC LIMIT 5"),
    ("出度最高的用户（索引：idx_follows_follower）",
     "SELECT u.name, COUNT(*) out_deg FROM follows f "
     "JOIN users u ON u.user_id=f.follower_id "
     "GROUP BY f.follower_id ORDER BY out_deg DESC LIMIT 5"),
    ("入度最高的用户（索引：idx_follows_followee）",
     "SELECT u.name, COUNT(*) in_deg FROM follows f "
     "JOIN users u ON u.user_id=f.followee_id "
     "GROUP BY f.followee_id ORDER BY in_deg DESC LIMIT 5"),
    ("多表连接：高赞回答的作者是谁、他关注了谁",
     "SELECT a.voteup_count, u.name AS author, u2.name AS follows_who "
     "FROM answers a JOIN users u ON u.user_id=a.author_id "
     "JOIN follows f ON f.follower_id=u.user_id "
     "JOIN users u2 ON u2.user_id=f.followee_id "
     "WHERE a.voteup_count > 500 ORDER BY a.voteup_count DESC LIMIT 5"),
]


if __name__ == "__main__":
    raise SystemExit(main())
