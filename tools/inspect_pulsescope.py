"""探查 pulsescope 的数据资产：SQLite 表 + Session JSONL 结构。

只读；SQLite 从会话临时目录的副本读取，绝不改动原库。
运行：python tools/inspect_pulsescope.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sqlite3
import sys
from collections import Counter


def inspect_sqlite(path: pathlib.Path) -> None:
    print(f"=== SQLite: {path} ===")
    if not path.exists():
        print("  不存在")
        return
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    cur = con.cursor()
    tables = [r[0] for r in cur.execute(
        "select name from sqlite_master where type='table' order by name")]
    print("  表:", tables)
    for t in tables:
        n = cur.execute(f'select count(*) from "{t}"').fetchone()[0]
        cols = [c[1] for c in cur.execute(f'pragma table_info("{t}")')]
        print(f"  - {t}: {n} 行")
        print(f"      列: {cols}")
    # dashboard_cache 的样例
    try:
        rows = cur.execute(
            "select topic_title, platform, mention_count, last_fetched_at "
            "from dashboard_cache order by mention_count desc limit 10").fetchall()
        print("  dashboard_cache Top10:")
        for r in rows:
            print("   ", r)
        row = cur.execute(
            "select items_json from dashboard_cache "
            "where items_json is not null limit 1").fetchone()
        if row and row[0]:
            items = json.loads(row[0])
            print(f"  items_json 样例: {len(items)} 条, 首条键 = {list(items[0].keys())}")
            print("   首条:", json.dumps(items[0], ensure_ascii=False)[:300])
    except Exception as e:  # noqa: BLE001
        print("  dashboard_cache 读取失败:", e)
    con.close()


def inspect_sessions(dirpath: pathlib.Path, limit: int = 3) -> None:
    print(f"\n=== Session JSONL: {dirpath} ===")
    files = sorted(dirpath.glob("*.jsonl"))
    print(f"  文件数: {len(files)}  总大小: "
          f"{sum(f.stat().st_size for f in files) / 1e6:.1f} MB")
    if not files:
        return
    biggest = sorted(files, key=lambda f: -f.stat().st_size)[:limit]
    for f in biggest:
        print(f"\n  --- {f.name} ({f.stat().st_size / 1024:.0f} KB) ---")
        kinds: Counter[str] = Counter()
        samples: dict[str, dict] = {}
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = str(obj.get("type") or obj.get("role") or "?")
                kinds[kind] += 1
                samples.setdefault(kind, obj)
        for kind, cnt in kinds.most_common():
            print(f"    [{kind}] x{cnt}")
        for kind, obj in list(samples.items())[:2]:
            text = json.dumps(obj, ensure_ascii=False)
            print(f"    样例({kind}) 顶层键: {list(obj.keys())}")
            print(f"      {text[:400]}")


def main() -> None:
    base = pathlib.Path(r"D:\thinking\数据库\pulsescope")
    tmp_db = pathlib.Path(os.environ["TEMP"]) / "ps_db" / "pulsescope.db"
    inspect_sqlite(tmp_db if tmp_db.exists() else base / "data" / "sqlite" / "pulsescope.db")
    inspect_sessions(base / "data" / "sessions")


if __name__ == "__main__":
    sys.exit(main())
