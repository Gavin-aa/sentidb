"""核对：给定了 N 个用户，样本库里**他们该有的东西是不是真在**。

用户的核心要求（原话）：

> 「我让你装这 500 个用户时，那这 500 个用户的所有数据，**包括元数据、关注网、
>   发表的所有内容**，都是需要入库的。这一直是我们项目的核心思想。」

所以判据不是"建一个区、把这些 key 挂成成员"，而是：**这三样东西在库里都是活的**：

| 这一层 | 该有什么 | 怎么判 |
|---|---|---|
| 元数据 | 这 500 个 user 行本身 | `get_row("user", id)` 有活行 |
| 内容 | 他们写的 answer / article / pin / comment **全部**（不是抽样） | 源库里作者是他们的行，样本库里一个不少 |
| 关注网 | 他们的**出边与入边**都在（另一端也得入库，否则是悬空） | 源库里两端涉及他们的边，样本库里都在 |
| 引用 | 他们 answer 指向的 question | 在库里存在 |

## 为什么必须拿源库比

样本库自己说"我有 3383 条 answer"，这**不能证明**这 500 人的 answer 齐了——
抽样时是按"作者在 5000 人里"整条带上的，但如果**抽样本身**少带了，
库里不会有任何告警，只会安静地少几条。

用法：
    py -3.11 scripts/check_user_data.py --source _scratch/p02/mm_full --store _scratch/demo5k/mm
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentidb.identity import EntityKey  # noqa: E402  (要在 sys.path 之后)

#: 带 `author_id` 的类（按作者归集）。
AUTHORED = ("answer", "article", "pin", "comment")


def load_source_users(source) -> dict[str, dict]:
    users: dict[str, dict] = {}
    for _key, row in source.all_rows("user"):
        src_id = str(row.get("src_id") or "")
        if src_id:
            users[src_id] = row
    return users


def authored_by(source, people: set[str]) -> dict[str, set[str]]:
    """源库里「作者是这些人」的全部行号，按 kind 分组。"""
    out: dict[str, set[str]] = {kind: set() for kind in AUTHORED}
    for kind in AUTHORED:
        if int(source.live_rows(kind)) == 0:
            continue
        for _key, row in source.all_rows(kind):
            if str(row.get("author_id") or "") in people:
                out[kind].add(str(row.get("src_id") or ""))
    return out


def edges_touching(source, people: set[str]) -> tuple[set[tuple[str, str]], set[str]]:
    """源库里**任一端是这些人**的边，以及这些边的另一端（支撑集）。"""
    edges: set[tuple[str, str]] = set()
    others: set[str] = set()
    segment = source._edge_segment("follow", create=False)
    if segment is None:
        return edges, others
    for record in segment.live_edge_records():
        try:
            left = source.key_of(record.src)
            right = source.key_of(record.dst)
        except Exception:                    # noqa: BLE001
            continue
        if left.kind != "user" or right.kind != "user":
            continue
        if left.src_id in people or right.src_id in people:
            edges.add((left.src_id, right.src_id))
            if left.src_id not in people:
                others.add(left.src_id)
            if right.src_id not in people:
                others.add(right.src_id)
    return edges, others


def is_live(store, kind: str, src_id: str) -> bool:
    """有没有**活行**。

    ⚠️ 不能用"`all_rows` 里出现过"当判据：墓碑行的记录还在，但它已经不在了。
    活着的定义是 `get_row(EntityKey(...))` 有返回。
    """
    form = EntityKey(kind, src_id)
    return store.get_row(form) is not None


def live_ids(store, kind: str) -> set[str]:
    """库里真正有活行的 src_id。**用 `live_rows` 判活**，不是"有没有 row 记录"：
    墓碑行的记录还在，但它已经不在了。"""
    out: set[str] = set()
    for key, row in store.all_rows(kind):
        src_id = str(row.get("src_id") or "")
        if not src_id:
            continue
        if is_live(store, kind, src_id):
            out.add(src_id)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--store", required=True)
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    from sentidb.multimodel import MultiModelStore

    source = MultiModelStore(args.source)
    store = MultiModelStore(args.store)
    report: dict = {}
    try:
        # 挑「度数最高 + 有内容」的种子，再 BFS 取连通块（和建区脚本一个口径）
        adjacency: dict[str, set[str]] = {}
        segment = source._edge_segment("follow", create=False)
        if segment is not None:
            for record in segment.live_edge_records():
                try:
                    left = source.key_of(record.src)
                    right = source.key_of(record.dst)
                except Exception:            # noqa: BLE001
                    continue
                if left.kind == "user" and right.kind == "user":
                    adjacency.setdefault(left.src_id, set()).add(right.src_id)
                    adjacency.setdefault(right.src_id, set()).add(left.src_id)

        users = load_source_users(source)
        # 谁有内容（种子要有内容，否则选出来的人全是空壳）
        has_content: set[str] = set()
        for kind in AUTHORED:
            for _key, row in source.all_rows(kind):
                author = str(row.get("author_id") or "")
                if author:
                    has_content.add(author)

        candidates = [n for n in adjacency if n in has_content]
        seed = max(candidates, key=lambda n: (len(adjacency.get(n, ())),
                                              len(adjacency[n])))
        from collections import deque
        chosen: list[str] = []
        seen = {seed}
        queue: deque[str] = deque([seed])
        while queue and len(chosen) < args.users:
            node = queue.popleft()
            chosen.append(node)
            for neighbour in sorted(adjacency.get(node, ()),
                                    key=lambda n: (n not in has_content,
                                                   -len(adjacency.get(n, ())))):
                if neighbour in seen:
                    continue
                seen.add(neighbour)
                queue.append(neighbour)
        people = set(chosen)

        # ── 1. 元数据 ────────────────────────────────────────────────
        missing_users = [uid for uid in chosen if not is_live(store, "user", uid)]
        report["users"] = {"wanted": len(people), "in_store": len(people) - len(missing_users),
                           "missing": missing_users[:10], "missing_count": len(missing_users)}

        # ── 2. 内容：源库里他们写的每一条，在库里都得有活行 ───────────
        wanted_content = authored_by(source, people)
        content_report = {}
        for kind in AUTHORED:
            ids = wanted_content[kind]
            if not ids:
                content_report[kind] = {"wanted": 0, "in_store": 0, "missing": 0}
                continue
            present = {src_id for src_id in ids if is_live(store, kind, src_id)}
            content_report[kind] = {"wanted": len(ids), "in_store": len(present),
                                    "missing": len(ids) - len(present),
                                    "missing_sample": sorted(ids - present)[:5]}
        report["content"] = content_report

        # ── 3. 关注网：涉及他们的边，两端都得在库里 ──────────────────
        edges, others = edges_touching(source, people)
        present_edges = 0
        missing_edges_sample = []
        for left, right in edges:
            if is_live(store, "user", left) and is_live(store, "user", right):
                present_edges += 1
            elif len(missing_edges_sample) < 5:
                missing_edges_sample.append([left[:10], right[:10]])
        others_in_store = sum(1 for uid in others if is_live(store, "user", uid))
        report["graph"] = {
            "edges_touching": len(edges),
            "edges_both_ends_in_store": present_edges,
            "edges_missing": len(edges) - present_edges,
            "edges_missing_sample": missing_edges_sample,
            "other_endpoints": len(others),
            "other_endpoints_in_store": others_in_store,
        }

        # ── 4. 引用：他们 answer 指向的 question ────────────────────
        wanted_questions: set[str] = set()
        for _key, row in source.all_rows("answer"):
            if str(row.get("author_id") or "") in people and row.get("question_id") is not None:
                wanted_questions.add(str(row["question_id"]))
        q_present = sum(1 for qid in wanted_questions
                        if is_live(store, "question", qid))
        report["questions"] = {"referenced": len(wanted_questions), "in_store": q_present,
                               "missing": len(wanted_questions) - q_present}
    finally:
        source.close()
        store.close()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print("=" * 66)
    print(f"核对 {report['users']['wanted']} 个用户：三样东西在库里齐不齐")
    print("-" * 66)
    u = report["users"]
    print(f"  元数据 user   {u['in_store']:>5}/{u['wanted']:<5}  缺 {u['missing_count']}")
    for kind, item in report["content"].items():
        flag = "" if item["missing"] == 0 else "   ← 缺"
        print(f"  内容 {kind:8} {item['in_store']:>5}/{item['wanted']:<5}  缺 {item['missing']}{flag}")
    g = report["graph"]
    print(f"  关注网 边     {g['edges_both_ends_in_store']:>5}/{g['edges_touching']:<5}  "
          f"缺 {g['edges_missing']}")
    print(f"        另一端用户 {g['other_endpoints_in_store']:>5}/{g['other_endpoints']:<5}"
          f"   （这 500 人的关注对象里，有多少人也在库里）")
    q = report["questions"]
    print(f"  引用 question {q['in_store']:>5}/{q['referenced']:<5}  缺 {q['missing']}")
    total_missing = (u["missing_count"]
                     + sum(i["missing"] for i in report["content"].values())
                     + g["edges_missing"] + q["missing"])
    print("-" * 66)
    print(f"  合计缺 {total_missing} 处" + ("（齐了）" if total_missing == 0 else " ← 这三层没齐"))
    return 0 if total_missing == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
