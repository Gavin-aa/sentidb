"""区屏性能：**关掉缓存**（`SENTIDB_UI_CACHE_TTL=0`）量"首屏"与"加一个条件"。

关缓存是故意的：有缓存时"加了条件只多一条命令"会被缓存糊住，
看不出实现到底发了几条。这里起一个独立的服务进程（端口 8099），量完就杀。

用法：py -3.11 scripts/ws_perf.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = "http://127.0.0.1:8099/api/workspace"
WS = "ws_c862ef9c"
#: 每一条都照**页面真实发的请求**发：首屏不带 `only`（整份载荷），
#: 之后只带变的那几块（+ `select`，免得为拼 `--select` 再跑一遍 `mm-profile`）。
SELECT = ("src_id,author_id,question_id,created_at,voteup_count,comment_count,body_text")
CASES = [
    ("首屏（整份载荷）", {}),
    ("再取一次（同参数 · only 为空）", {"only": ""}),
    ("+ 字段条件 voteup>=1000", {"kind": "answer", "where": "voteup_count >= 1000",
                              "only": "rows", "select": SELECT}),
    ("+ 语义条件", {"kind": "answer", "similar": "内卷", "only": "rows",
                "select": SELECT}),
    ("+ 关系条件 3 跳", {"kind": "answer", "seed": "yi-ke-xiao-hong-xin-41",
                     "hops": "3", "dir": "out", "only": "rows", "select": SELECT}),
    ("+ 聚类", {"kind": "answer", "cluster": "1", "similarity": "0.82",
              "only": "clusters", "select": SELECT}),
    ("+ 分组（按作者）", {"kind": "answer", "group": "author", "measure": "count",
                     "only": "groups", "select": SELECT}),
    ("+ 分组 + 年份筛选", {"kind": "answer", "group": "author", "measure": "count",
                        "where": "(created_at >= 1672502400 and created_at < 1704038400)",
                        "only": "rows,groups", "select": SELECT}),
]


def fetch(params: dict) -> tuple[float, int]:
    query = {"ws_id": WS, "limit": "50"}
    query.update(params)
    url = ROOT + "?" + urllib.parse.urlencode(query)
    started = time.time()
    with urllib.request.urlopen(url, timeout=600) as response:
        body = response.read()
    return time.time() - started, len(body)


def main() -> int:
    env = dict(os.environ)
    env.update({"PYTHONPATH": "src", "PYTHONIOENCODING": "utf-8",
                "SENTIDB_UI_CACHE_TTL": "0"})
    server = subprocess.Popen(
        [sys.executable, "-m", "sentidb.cli", "mm-ui", "--store", "_scratch/demo5k/mm",
         "--app-db", "_scratch/demo5k/app.db", "--port", "8099"],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen("http://127.0.0.1:8099/api/whoami", timeout=2)
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        print("（缓存已关：SENTIDB_UI_CACHE_TTL=0；端口 8099 独立进程）")
        rows = []
        for name, params in CASES:
            seconds, size = fetch(params)
            rows.append((name, seconds, size))
            print(f"  {name:28s} {seconds:6.2f}s  {size / 1024:6.0f} KB")
        base = rows[0][1]
        print()
        for name, seconds, size in rows[1:]:
            print(f"  {name:28s} 比首屏省 {100 * (1 - seconds / base):5.1f}%")
        return 0
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    raise SystemExit(main())
