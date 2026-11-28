"""把「500 个相互关联用户」装进新区 —— 成员只装他们，不装支撑图的那 9644 人。

## 为什么要单独一步

建库（`build_zone_store.py`）装了两种人：

| 谁 | 为什么装 | 该不该进区 |
|---|---|---|
| 选中的 500 人 | 他们就是"这个区" | **该** |
| 另外 9644 人 | 只为了让 500 人的关注边**两端都在库里**（否则悬空） | **不该** |

区是"我看的这一片"，不是"库里有谁"。所以成员集只放 500 人 + 他们写的
全部内容 + 被引用的 question。

## 那 500 人怎么重算出来

建库时是「度数最高且有内容的人出发，BFS 收 500」。这个选择**只依赖源库**，
所以在这里用同一段逻辑重算一遍，结果与建库时一致（确定性）。

用法：
    py -3.11 scripts/zone_add_members.py --source _scratch/p02/mm_full \
        --store _scratch/zone500/mm --app-db _scratch/zone500/app.db \
        --workspace ws_8cacb36d --users 500
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
from collections import deque
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

AUTHORED = ("answer", "article", "pin", "comment")


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    from sentidb import cli as cli_module

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli_module.main(list(argv)) or 0
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


def pick(source, wanted: int) -> list[str]:
    """与 `build_zone_store.py` **同一段逻辑**：度数优先 + BFS。"""
    adjacency: dict[str, set[str]] = {}
    segment = source._edge_segment("follow", create=False)
    if segment is not None:
        for record in segment.live_edge_records():
            try:
                left = source.key_of(record.src)
                right = source.key_of(record.dst)
            except Exception:                # noqa: BLE001
                continue
            if left.kind == "user" and right.kind == "user":
                adjacency.setdefault(left.src_id, set()).add(right.src_id)
                adjacency.setdefault(right.src_id, set()).add(left.src_id)

    has_content: set[str] = set()
    counts: dict[str, int] = {}
    for kind in AUTHORED:
        for _key, row in source.all_rows(kind):
            author = str(row.get("author_id") or "")
            if author:
                has_content.add(author)
                counts[author] = counts.get(author, 0) + 1

    candidates = [node for node in adjacency if node in has_content]
    seed = max(candidates, key=lambda n: (len(adjacency.get(n, ())), counts.get(n, 0)))
    chosen: list[str] = []
    seen = {seed}
    queue: deque[str] = deque([seed])
    while queue and len(chosen) < wanted:
        node = queue.popleft()
        chosen.append(node)
        for neighbour in sorted(adjacency.get(node, ()),
                                key=lambda n: (n not in has_content,
                                               -len(adjacency.get(n, ())))):
            if neighbour in seen:
                continue
            seen.add(neighbour)
            queue.append(neighbour)
    return chosen


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--store", required=True)
    parser.add_argument("--app-db", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--users-scope", choices=("all", "seed"), default="all",
                        help="all = 库里全部 user 行（500 人 + 他们关注网里的人，"
                             "后者只要元数据）；seed = 只要那 500 人")
    parser.add_argument("--dump-chosen", default=None,
                        help="把那 500 人的名单存成 json，便于复核")
    args = parser.parse_args()

    from sentidb.multimodel import MultiModelStore

    source = MultiModelStore(args.source)
    try:
        chosen = pick(source, args.users)
    finally:
        source.close()
    people = set(chosen)
    print(f"重算出 {len(people)} 人（与建库同一段逻辑）")

    if args.dump_chosen:
        Path(args.dump_chosen).write_text(
            json.dumps({"count": len(chosen), "users": chosen}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"  名单已存 {args.dump_chosen}")

    # 成员：这些人 + **他们写的**内容 + 被引用的 question。
    # 内容从新库里读（库里有什么才是真的有什么），再按 author_id 过滤。
    store = MultiModelStore(args.store)
    try:
        # 成员里的 user：**默认装库里全部 user 行**。
        # 这 500 人的关注网里那些人也必须有元数据（否则"他关注的人"查出来是悬空），
        # 但他们不需要进一步的关注网与语料——建库时就没装他们的内容和边。
        if args.users_scope == "all":
            member_users = sorted({str(row.get("src_id"))
                                   for _k, row in store.all_rows("user")
                                   if row.get("src_id")})
        else:
            member_users = sorted(people)
        keys: list[tuple[str, str]] = [("user", uid) for uid in member_users]
        per_kind = {"user": len(member_users)}
        print(f"  user 成员 {len(member_users)}"
              + ("（500 人 + 关注网里的人，只要元数据）" if args.users_scope == "all" else ""))
        for kind in AUTHORED:
            kept = 0
            for _key, row in store.all_rows(kind):
                if str(row.get("author_id") or "") in people:
                    keys.append((kind, str(row.get("src_id") or "")))
                    kept += 1
            per_kind[kind] = kept
        wanted_questions: set[str] = set()
        for _key, row in store.all_rows("answer"):
            if str(row.get("author_id") or "") in people and row.get("question_id") is not None:
                wanted_questions.add(str(row["question_id"]))
        qkept = 0
        for _key, row in store.all_rows("question"):
            src_id = str(row.get("src_id") or "")
            if src_id in wanted_questions:
                keys.append(("question", src_id))
                qkept += 1
        per_kind["question"] = qkept
    finally:
        store.close()

    print("成员 key：" + " · ".join(f"{k} {v}" for k, v in per_kind.items())
          + f"  合计 {len(keys)}")

    base = ["--store", args.store, "--app-db", args.app_db]
    from sentidb import cli as cli_module

    batch_max = int(getattr(cli_module, "BULK_MAX", 1000))
    staging = Path(tempfile.mkdtemp())
    added = 0
    total = (len(keys) + batch_max - 1) // batch_max
    for index in range(0, len(keys), batch_max):
        chunk = keys[index:index + batch_max]
        handle = staging / f"ids-{index // batch_max + 1}.txt"
        handle.write_text("".join(f"{kind} {src_id}\n" for kind, src_id in chunk),
                          encoding="utf-8")
        code, out, err = run_cli(["mm-ws-add", "--workspace", args.workspace,
                                  "--ids", str(handle), *base, "--json"])
        ok = (out or "").count('"state":"ok"') if out else 0
        added += ok
        print(f"  第 {index // batch_max + 1}/{total} 批（{len(chunk)}）rc={code} ok={ok}")
        if code != 0:
            print("    " + (out + err)[:300])
            break
    print(f"合计加入 {added} / {len(keys)}")
    return 0 if added == len(keys) else 1


if __name__ == "__main__":
    sys.exit(main())
