"""造一个「内容齐全的区」：500 个**相互关联**的用户 + 他们写的全部东西。

## 为什么需要它

用户的原话：

> 「区里也装满各类内容。你在里面装 5000 个用户中的 500 个，最好是相互关联的用户。」

原来的 `ws_c862ef9c`（内卷研究）只有 199 条 answer，于是：

- 「查哪些类」六个 chip 里只有「回答」有数，其余五个全是 0
- 切到「文章」→ 命中 0 条，验不出文章相关的问题（页头 0 位作者、内容时间 → -）
- 「人」模式只有 22 个人，太少

**数据本来就在库里**（demo5k 含 5000 用户的全部内容），所以这个脚本**不造数据**，
只**建一个新区**，把挑出来的 500 人 + 他们的内容 + 被引用的 question 作为成员 key 装进去。

## 「相互关联」怎么挑

关注图当作**无向图**（A 关注 B 就把 A-B 连起来），按「度数降序 + BFS」取一个连通块：

1. 从**度数最高、且有内容**的用户出发
2. 广度优先，优先收有内容的邻居
3. 收满 500 人停

这样这 500 人之间**真的有边**，`mm-graph --hops`／关系视图才有东西可看。

## 用法

```powershell
# 库是独占锁，先停服务
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'mm-ui' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
$env:PYTHONPATH='src'
py -3.11 scripts/make_rich_zone.py --store _scratch/demo5k/mm --app-db _scratch/demo5k/app.db --users 500 --name "关联500人"
```

跑完再起服务。
"""
from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import tempfile
from collections import deque
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

#: 带 `author_id` 的类（按作者归集）。`question` 没有作者，单独处理。
#: 库里的真名是 `pin`（不是 `idea`）：`_coerce_kind` 只认
#  user / question / answer / article / pin / follow / comment。
AUTHORED = ("answer", "article", "pin", "comment")


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    """在进程内跑一条命令，拿 (code, stdout, stderr)。

    进程内跑而不是起子进程：库是独占锁，`mm-workspace` / `mm-ws-add`
    自己会开一次库，子进程会和外层重复打开。
    """
    from sentidb import cli

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main(list(argv)) or 0
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


def pick_connected(store, wanted: int) -> tuple[list[str], dict]:
    """在关注图上按「度数优先 + BFS」取一个 500 人的连通块。

    返回 (选中的 user src_id 列表, 统计)；统计里记下"为什么是这些人"，
    免得以后有人以为那是随机抽样。
    """
    # ── 谁的关注关系最多 ─────────────────────────────────────────────
    # **一次扫完全部边再筛**，不逐节点问邻居：`graph_stats` 里逐节点那一版
    # 在 5000 用户的库上实测 24 秒，扫边只要几百毫秒（同一个语义）。
    # 注意 `live_edge_records()` 给的是**数字节点号**，要 `key_of()` 解回 (kind, src_id)。
    adjacency: dict[str, set[str]] = {}
    edges = 0
    segment = store._edge_segment("follow", create=False)
    if segment is not None:
        for record in segment.live_edge_records():
            try:
                left = store.key_of(record.src)
                right = store.key_of(record.dst)
            except Exception:            # noqa: BLE001 - 解不回键的边跳过
                continue
            # 只要 user→user 的边：这一层的图是"谁关注谁"
            if left.kind != "user" or right.kind != "user":
                continue
            adjacency.setdefault(left.src_id, set()).add(right.src_id)
            adjacency.setdefault(right.src_id, set()).add(left.src_id)
            edges += 1

    # ── 谁写过东西（有内容的优先收）────────────────────────────────────
    authored: dict[str, list[tuple[str, str]]] = {}
    for kind in AUTHORED:
        if int(store.live_rows(kind)) == 0:
            continue
        for key, row in store.all_rows(kind):
            author = str(row.get("author_id") or "")
            if author:
                authored.setdefault(author, []).append((kind, str(row.get("src_id"))))

    # ── 起点：度数最高、且有内容的人 ─────────────────────────────────
    candidates = [node for node in adjacency if node in authored]
    if not candidates:
        candidates = sorted(adjacency, key=lambda n: len(adjacency[n]))
    seed = max(candidates, key=lambda n: (len(adjacency.get(n, ())), len(authored.get(n, ()))))

    # ── BFS，优先收有内容的邻居 ──────────────────────────────────────
    chosen: list[str] = []
    seen = {seed}
    queue: deque[str] = deque([seed])
    while queue and len(chosen) < wanted:
        node = queue.popleft()
        chosen.append(node)
        # 邻居按「有内容 + 度数」排序，让连通块又紧又有料
        neighbours = sorted(
            adjacency.get(node, ()),
            key=lambda n: (n not in authored, -len(adjacency.get(n, ()))),
        )
        for neighbour in neighbours:
            if neighbour in seen:
                continue
            seen.add(neighbour)
            queue.append(neighbour)
            if len(seen) > wanted * 40:      # 别把整张图都排进去
                break

    stats = {
        "edges_total": edges,
        "seed": seed,
        "seed_degree": len(adjacency.get(seed, ())),
        "seed_authored": len(authored.get(seed, ())),
        "picked": len(chosen),
        "picked_with_content": sum(1 for n in chosen if n in authored),
        "nodes_in_graph": len(adjacency),
    }
    return chosen, {"stats": stats, "authored": authored}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--app-db", required=True)
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--name", default="关联500人")
    parser.add_argument("--max-keys", type=int, default=20000,
                        help="把 workspace.max_keys 抬到这个值（缺省 1000 装不下）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if str(ROOT / "src") not in sys.path:
        sys.path.insert(0, str(ROOT / "src"))
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(args.store)
    try:
        users, context = pick_connected(store, args.users)
        authored = context["authored"]

        # ── 成员 key：用户 + 他们的内容 + 被引用的 question ──────────────
        keys: list[tuple[str, str]] = [("user", uid) for uid in users]
        per_kind: dict[str, int] = {"user": len(users)}
        wanted_questions: set[str] = set()

        for uid in users:
            for kind, src_id in authored.get(uid, ()):
                keys.append((kind, src_id))
                per_kind[kind] = per_kind.get(kind, 0) + 1

        # 他们的 answer 引用了哪些 question
        people = set(users)
        for key, row in store.all_rows("answer"):
            if str(row.get("author_id")) in people and row.get("question_id") is not None:
                wanted_questions.add(str(row["question_id"]))

        # question 行本身在库里的话就一起装
        available_questions = set()
        for key, row in store.all_rows("question"):
            src_id = str(row.get("src_id") or "")
            if src_id in wanted_questions:
                available_questions.add(src_id)
                keys.append(("question", src_id))
        per_kind["question"] = len(available_questions)

        print(f"选中 {len(users)} 人（种子 {context['stats']['seed'][:12]}…，"
              f"度数 {context['stats']['seed_degree']}，"
              f"其中 {context['stats']['picked_with_content']} 人有内容）")
        print("各类成员 key：" + " · ".join(f"{k} {v}" for k, v in sorted(per_kind.items())))
        print(f"合计 {len(keys)} 个 key（上限要 ≥ 这个数）")
    finally:
        store.close()

    base = ["--store", args.store, "--app-db", args.app_db]

    # ── 抬上限（缺省 1000 装不下）────────────────────────────────────
    # `mm-config` 只读写旁路库 app.db 的 config 表，**不接受 --store**（不吃语料库）
    config_base = ["--app-db", args.app_db]
    code, out, err = run_cli(["mm-config", "--list", *config_base, "--json"])
    current = ""
    if code == 0:
        try:
            payload = json.loads(out)
            for item in (payload.get("items") or []):
                if item.get("key") == "workspace.max_keys":
                    current = str(item.get("value"))
        except json.JSONDecodeError:
            pass
    if current != str(args.max_keys):
        code, out, err = run_cli(["mm-config", "--set", "workspace.max_keys",
                                  str(args.max_keys), *config_base, "--json"])
        print(f"workspace.max_keys: {current or '(未知)'} → {args.max_keys}  "
              f"(rc={code}) {'' if code == 0 else (out + err)[:200]}")
    else:
        print(f"workspace.max_keys 已是 {args.max_keys}")

    # ── 建区 ────────────────────────────────────────────────────────
    code, out, err = run_cli(["mm-workspace", "--create", args.name, *base, "--json"])
    if code != 0:
        print("建区失败：" + (out + err)[:400])
        return 1
    payload = json.loads(out)
    ws_id = (payload.get("ws_id") or payload.get("workspace")
             or (payload.get("item") or {}).get("ws_id"))
    if not ws_id:
        print("建区回执里没有 ws_id：", json.dumps(payload, ensure_ascii=False)[:400])
        return 1
    print(f"新区：{args.name}  ws_id={ws_id}")

    # ── 装成员：`mm-ws-add` 每批硬上限 1000（`cli.BULK_MAX`），分批跑 ────────
    # **那个上限是故意的**：每条 key 都可能是一次配额扣账，所以不放开。
    from sentidb import cli as cli_module

    batch_max = int(getattr(cli_module, "BULK_MAX", 1000))
    staging = Path(tempfile.mkdtemp())
    code = 0
    total_batches = (len(keys) + batch_max - 1) // batch_max
    for index in range(0, len(keys), batch_max):
        chunk = keys[index:index + batch_max]
        handle = staging / f"ids-{index // batch_max + 1}.txt"
        handle.write_text("".join(f"{kind} {src_id}\n" for kind, src_id in chunk),
                          encoding="utf-8")
        code, out, err = run_cli(["mm-ws-add", "--workspace", ws_id,
                                  "--ids", str(handle), *base, "--json"])
        label = f"第 {index // batch_max + 1}/{total_batches} 批（{len(chunk)} 条）"
        print(f"  装成员 {label} rc={code}  {(out or err).strip()[:160]}")
        if code != 0:
            break

    result = {"ws_id": ws_id, "name": args.name, "keys": len(keys), "per_kind": per_kind,
              "stats": context["stats"]}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
