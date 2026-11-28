"""深度探查 pulsescope 的可复用真实数据。

统计：executor 发现项、tool 原始结果、dashboard_cache 条目。
只读，不改动 pulsescope。
"""

from __future__ import annotations

import json
import pathlib
import sqlite3
import os
from collections import Counter
from datetime import datetime, timezone

BASE = pathlib.Path(r"D:\thinking\数据库\pulsescope")


def probe_sessions() -> dict:
    files = sorted((BASE / "data" / "sessions").glob("*.jsonl"))
    findings: list[dict] = []
    tool_kinds: Counter[str] = Counter()
    tool_sample: list[dict] = []
    roles: Counter[str] = Counter()
    for f in files:
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                role = obj.get("role") or obj.get("type") or "?"
                roles[role] += 1
                if role == "executor":
                    try:
                        inner = json.loads(obj.get("content") or "{}")
                    except json.JSONDecodeError:
                        continue
                    inner["_session"] = obj.get("sessionId")
                    inner["_createTime"] = obj.get("createTime")
                    if obj.get("meta"):
                        inner["_meta"] = obj["meta"]
                    findings.append(inner)
                elif role == "tool":
                    meta = obj.get("meta") or {}
                    name = str(meta.get("tool") or meta.get("name") or "unknown")
                    tool_kinds[name] += 1
                    if len(tool_sample) < 3:
                        tool_sample.append(obj)
    return {"roles": roles, "findings": findings,
            "tool_kinds": tool_kinds, "tool_sample": tool_sample}


def probe_dashboard() -> dict:
    p = pathlib.Path(os.environ["TEMP"]) / "ps_db" / "pulsescope.db"
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    cur = con.cursor()
    rows = cur.execute(
        "select topic_title, platform, mention_count, items_json, last_fetched_at "
        "from dashboard_cache").fetchall()
    multi = [r for r in rows if r[4] and r[3]]
    item_counts = []
    sample_items: list[dict] = []
    for title, plat, mc, items_json, ts in rows:
        if not items_json:
            continue
        try:
            items = json.loads(items_json)
        except json.JSONDecodeError:
            continue
        item_counts.append(len(items))
        for it in items[:1]:
            if len(sample_items) < 3 and isinstance(it, dict):
                it = dict(it)
                it["_platform"] = plat
                it["_topic"] = title
                it["_ts"] = ts
                sample_items.append(it)
    con.close()
    return {"rows": len(rows), "with_items": len(item_counts),
            "item_counts": item_counts, "sample_items": sample_items}


def main() -> None:
    s = probe_sessions()
    print("=== Session 角色分布 ===")
    for k, v in s["roles"].most_common():
        print(f"  {k}: {v}")
    f = s["findings"]
    print(f"\n=== executor 发现项: {len(f)} 条 ===")
    keys: Counter[str] = Counter()
    for x in f:
        keys.update(x.keys())
    print("  字段频次:", keys.most_common())
    plats = Counter(str(x.get("sourcePlatform") or "?") for x in f)
    print("  平台分布:", plats.most_common())
    times = [x.get("_createTime") for x in f if x.get("_createTime")]
    if times:
        ts = sorted(str(t) for t in times)
        print(f"  时间范围: {ts[0]} ~ {ts[-1]}")
    lens = [len(str(x.get("text") or "")) for x in f]
    if lens:
        print(f"  文本长度: min={min(lens)} 中位={sorted(lens)[len(lens)//2]} max={max(lens)}")
    print("\n  发现项样例:")
    for x in f[:3]:
        print("   ", json.dumps(x, ensure_ascii=False)[:350])
    print("\n=== tool 记录 ===", s["tool_kinds"].most_common())
    for t in s["tool_sample"]:
        print("  顶层键:", list(t.keys()))
        print("  meta:", json.dumps(t.get("meta"), ensure_ascii=False)[:300])
        print("  content 前 300:", str(t.get("content"))[:300])
        print("  ---")

    d = probe_dashboard()
    print(f"\n=== dashboard_cache: {d['rows']} 行, {d['with_items']} 行含 items ===")
    if d["item_counts"]:
        print("  items 条数分布:",
              Counter(d["item_counts"]).most_common(8),
              "总计", sum(d["item_counts"]))
    for it in d["sample_items"]:
        print("  条目样例:", json.dumps(it, ensure_ascii=False)[:300])


if __name__ == "__main__":
    main()
