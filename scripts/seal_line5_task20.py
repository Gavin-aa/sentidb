#!/usr/bin/env python
"""Task 20 的真库复核：**把一个已经装载完的库重新封存**，并给出前后读数。

    python scripts/seal_line5_task20.py build/mm_real/mm            # 给读数并封存
    python scripts/seal_line5_task20.py build/mm_real/mm --dry-run  # 只看封存前的读数

## 为什么是"重新封存"而不是"重迁"

CSR 是**从边段文件重建**的（`GraphSegment.rebuild_csr()` 逐条读记录——spec §5.3 的
"事实来源是边段"那句话的可执行形式），所以封存**不需要当初装载时的任何内存状态**：
打开库 → 封存 → 关库。真库那一趟迁移实测 381 秒，重跑一次没有新信息。

## 四条读数（口径写清）

1. **盘上**：每个关系的 `<关系名>.edges` / `.out` / `.in` 各多少字节（不存在就写"不存在"）；
2. **`verify()`**：`str(report)` 原样 + 五个字段。封存**不改变**它是 spec §5.3.2 那条
   裁定的附带读数，也是"这个空缺为什么能一直全绿"的答案（校验器只问"封存过的那些对不对"）；
3. **三个现成的计数器**（`edge_reads` / `csr_lookups` / `csr_fallbacks`）：对**同一个节点**
   做**同一条出邻接查询**前后的差。节点由脚本自己挑——**出度最大的那个**
   （"走 CSR 读 k 条"与"扫边段读 E 条"的差因此最大，读数最不容易被巧合掩盖）；
   `edge_reads` 在封存后**不是不涨**：CSR 那条路也要把**命中的那几条**读出来，
   涨的是 k 而不是 0（计划原文写"不涨"，实测不成立，见 G124）。
4. **关掉再开**一次再查一遍：证明盘上那两份真的被**冷启动**读到了，而不是本进程的内存。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sentidb.multimodel import EDGE_SUFFIX, MultiModelStore      # noqa: E402

SUFFIXES = (EDGE_SUFFIX, ".out", ".in")


def sizes(root: Path, relation: str) -> str:
    """`<关系名>.edges` / `.out` / `.in` 三个文件的字节数（不存在就写"不存在"）。"""
    out = []
    for suffix in SUFFIXES:
        path = Path(root) / f"{relation}{suffix}"
        out.append(f"{relation}{suffix}={'不存在' if not path.is_file() else path.stat().st_size}")
    return "  ".join(out)


def busiest_node(store, relation: str) -> int:
    """出度最大的那个节点（并列取编号最小的，读数因此可复现）。"""
    counts: dict[int, int] = {}
    for edge in store._graph_segs[relation].edge_records():
        counts[edge.src] = counts.get(edge.src, 0) + 1
    return min(counts, key=lambda node: (-counts[node], node))


def counters(store, relation: str, node: int, where: str) -> list:
    """同一条出邻接查询，前后的计数器差（**不靠计时**）。"""
    segment = store._graph_segs[relation]
    before = (segment.edge_reads, segment.csr_lookups, segment.csr_fallbacks)
    found = store.out_neighbors(store.key_of(node), relation=relation)
    after = (segment.edge_reads, segment.csr_lookups, segment.csr_fallbacks)
    print(f"  [{where}] 出邻接 {len(found)} 条；edge_reads +{after[0] - before[0]}  "
          f"csr_lookups +{after[1] - before[1]}  csr_fallbacks +{after[2] - before[2]}")
    return found


def report(store, where: str):
    """`verify()` 的读数：`str` 原样 + 五个字段。"""
    got = store.verify()
    print(f"  [{where}] ok={got.ok} fully_verified={got.fully_verified} "
          f"checked={got.checked} gaps={len(got.gaps)} structural={list(got.structural)} "
          f"unverified={list(got.unverified)} projections={got.projections}")
    print(f"  [{where}] str：")
    for line in str(got).splitlines():
        print(f"        {line}")
    return got


def main() -> int:
    parser = argparse.ArgumentParser(description="重新封存一个已经装载完的多模型库，给前后读数")
    parser.add_argument("library", help="库目录（如 build/mm_real/mm）")
    parser.add_argument("--relation", default="follow", help="要封存的关系名（默认 follow）")
    parser.add_argument("--dry-run", action="store_true", help="只看封存前的读数，一个字节都不写")
    args = parser.parse_args()

    root = Path(args.library).resolve()
    print(f"库：{root}    关系：{args.relation}    dry-run={args.dry_run}")
    store = MultiModelStore(root)
    try:
        relations = store.edge_relations()
        print(f"  盘上有边段的关系：{relations}")
        if args.relation not in relations:
            print(f"  !! 这个库里没有 {args.relation}{EDGE_SUFFIX} 这个边段，无从封存")
            return 2
        print("封存前盘上：" + sizes(root, args.relation))
        segment = store._graph_segs[args.relation]
        print(f"  sealed={segment.sealed} has_csr={segment.has_csr} "
              f"edge_count={store.edge_count(args.relation)}")
        node = busiest_node(store, args.relation)
        print(f"  查询用的节点：{node}（该关系的出度最大者）")

        before = report(store, "封存前")
        first = counters(store, args.relation, node, "封存前")
        if args.dry_run:
            print("\n--dry-run：到这里为止，一个字节都没写。")
            return 0

        written = store.seal_graph(args.relation)
        print(f"  seal_graph({args.relation!r}) 返回 {written}（出 + 入的条目数）")
        counters(store, args.relation, node, "封存后（同进程）")
        after = report(store, "封存后")
        print("封存后盘上：" + sizes(root, args.relation))
        print(f"  verify 的输出前后逐字相同：{str(before) == str(after)}")
        if store.out_neighbors(store.key_of(node), relation=args.relation) != first:
            print("  !! 封存改变了答案——CSR 不是派生的")
            return 1
    finally:
        store.close()

    again = MultiModelStore(root)
    try:
        segment = again._graph_segs[args.relation]
        print(f"  [重开] sealed={segment.sealed} has_csr={segment.has_csr} "
              f"计数器起始={segment.edge_reads}/{segment.csr_lookups}/{segment.csr_fallbacks}")
        counters(again, args.relation, node, "重开后")
        report(again, "重开后")
        if again.out_neighbors(again.key_of(node), relation=args.relation) != first:
            print("  !! 重开之后答案变了")
            return 1
    finally:
        again.close()
    print("\n封存已落盘（关掉再开也验过了）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
