"""离线顾问：如果给这个库建 IVF 索引，这次查询会选哪条计划、估计多快、召回多少。

## 它**不是**生产选路（先说清，因为它最容易被误读）

多模型库今天**没有 ANN 索引**：向量检索是一次暴力扫——`mmcmd/explain.py` 的第一行原话就是
「没有 ANN 索引：这是一次暴力扫」。所以生产上**不存在** "ivf vs brute" 这个选择。
生产里真正被比较的两条路是**取数顺序**（关系先 / 向量先），算术只有一处：
`optimizer.cost.hybrid_score_costs`，由 `multimodel._choose` 调用。

## 那它是什么

`optimizer/plan.py` 的 `choose()` 与 `optimizer/cost.py` 的 `estimate()` / `candidates()`
是一套**离线模型**：把 P5 实测出来的召回 / 延迟曲线（`docs/reports/p5_index_experiments.md`）
套到"这个规模上的某条计划"上。它原来的消费方是老"文档库"引擎（那个 `SentiDB` 类），
那条线已整批删除，于是这套模型**没有生产调用方**——本脚本就是它今天的调用方，
用途只有一个：**回答"值不值得给这个库建 IVF 索引"**。

它回答的是一句**建议**，不是一次执行；所以它不写盘、不写审计、不改任何状态。

## 三个读数的来源（都不许现编）

| 输出 | 来源 |
|---|---|
| 活向量行数 `n_live` | `store.vector_live_rows()`（与 `mm-stats --json` 的 `vector_live` 同一读数） |
| 选择率 | `--selectivity`；不给就是 **1.0（不过滤）**，并在输出里说明这是"没有谓词"的假设 |
| 召回曲线 | `cost.curve_note(n_live)` 原样回显——它写着这次用的是哪一档实测、是不是外推 |

## 用法

    py -3.11 scripts/plan_advisory.py --store <库目录>
    py -3.11 scripts/plan_advisory.py --store <库目录> --k 20 --recall-target 0.95 --json

只读：用 `recover="report"` 打开库（不取目录锁、不截孤儿尾巴、不建段）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from sentidb.multimodel import MultiModelStore       # noqa: E402
from sentidb.optimizer import cost, plan             # noqa: E402

#: 后过滤每轮多取几倍候选。与 `query.py` 的调度同一量级；**它只是模型的一个输入**，
#: 不改变"先划召回线、再挑最快"那条规则。
DEFAULT_OVERSAMPLE = 4

#: 输出第一行：与 `mm-explain` 同一句口径（那条命令的红线），这里再说一遍是因为
#: 本脚本的结果**最容易被当成"生产计划"**。
CAVEAT = ("本库没有 ANN 索引：生产执行恒为一次暴力扫（post+brute）。"
          "下面这张表是「假如建了 IVF 索引」的估算，只用来判断值不值得建。")


def advise(*, n_live: int, k: int = 10, selectivity: float = 1.0,
           oversample: int = DEFAULT_OVERSAMPLE,
           recall_target: float = cost.DEFAULT_RECALL_TARGET,
           nlist: int = cost.DEFAULT_NLIST) -> dict:
    """算一次建议（纯函数：不碰盘，输入就是这几个数）。

    返回 `dict`，形状与 `plan.Choice.to_dict()` 对齐，外加三格：
    `caveat`（上面那句话）、`n_live`、`selectivity_assumed`（选择率是不是默认值）。
    """
    choice = plan.choose(n_live=n_live, selectivity=selectivity, k=k,
                         oversample=oversample, nlist=nlist,
                         recall_target=recall_target,
                         # **假设给一份段建了 IVF**（`n_index_segments=1`）：这才是
                         # "假如建了索引"这句话的字面意思。真值是 0（今天一个索引都没有），
                         # 但传 0 会让 ivf 那些候选的估计值全部塌到 brute 上，
                         # 于是这张表只剩"没有索引 ⇒ 索引没有收益"，问的人什么都没得到。
                         n_index_segments=1)
    payload = choice.to_dict()
    payload["caveat"] = CAVEAT
    payload["n_live"] = n_live
    payload["selectivity_assumed"] = selectivity == 1.0
    return payload


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="离线顾问：值不值得给这个库建 IVF 索引（不改状态、不是生产选路）")
    ap.add_argument("--store", required=True, help="库目录（只读打开）")
    ap.add_argument("--kind", default=None,
                    help="只数这一类内容的向量（默认全库）")
    ap.add_argument("-k", type=int, default=10, help="返回条数（默认 10）")
    ap.add_argument("--selectivity", type=float, default=1.0,
                    help="谓词的选择率，0~1（默认 1.0 = 没有谓词，不过滤）")
    ap.add_argument("--oversample", type=int, default=DEFAULT_OVERSAMPLE,
                    help=f"后过滤每轮多取几倍候选（默认 {DEFAULT_OVERSAMPLE}）")
    ap.add_argument("--recall-target", type=float, default=cost.DEFAULT_RECALL_TARGET,
                    help=f"召回目标，必须落在 (0,1]（默认 {cost.DEFAULT_RECALL_TARGET}）")
    ap.add_argument("--nlist", type=int, default=cost.DEFAULT_NLIST,
                    help=f"假设的 IVF 聚类数（默认 {cost.DEFAULT_NLIST}）")
    ap.add_argument("--json", action="store_true", help="机器可读")
    args = ap.parse_args(argv)

    if args.k < 1:
        print("错误：-k 必须是正整数", file=sys.stderr)
        return 3
    if not 0.0 <= args.selectivity <= 1.0:
        print("错误：--selectivity 必须落在 [0, 1]", file=sys.stderr)
        return 3

    store = MultiModelStore(args.store, recover="report")
    try:
        live = store.vector_live_rows()
        if args.kind is not None:
            live = {key: row for key, row in live.items() if key.kind == args.kind}
        n_live = len(live)
        dim = store.vector_space_dim
    finally:
        store.close()

    if n_live == 0:
        # 空库不是错误：它是一句答案（没有向量就没有"值不值得建索引"这个问题）
        if args.json:
            print(json.dumps({"n_live": 0, "caveat": CAVEAT, "note": "这个库还没有向量"},
                             ensure_ascii=False, indent=2))
        else:
            print(f"库：{args.store}")
            print("活向量 0 行 —— 这个库还没有向量，先入库再问「值不值得建索引」")
        return 0

    payload = advise(n_live=n_live, k=args.k, selectivity=args.selectivity,
                     oversample=args.oversample, recall_target=args.recall_target,
                     nlist=args.nlist)

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"库：{args.store}　活向量 {n_live} 行" + (f"　kind={args.kind}" if args.kind else ""))
    if dim is not None:
        print(f"向量维度：{dim}")
    print(f"# {CAVEAT}")
    if payload["selectivity_assumed"]:
        print("# 选择率按 1.0 算（没有谓词）。给了谓词就用 --selectivity 传进来。")
    print(f"\n建议：{payload['plan']['text']}　估计 {payload['plan']['estimated_ms']} ms"
          f"　估计召回 {payload['plan']['estimated_recall']}")
    print(f"理由：{payload['reason']}")
    for note in payload["notes"]:
        print(f"  · {note}")
    print("\n候选（按「先达标、再快」排序；`eligible` = 估计召回是否达到目标）：")
    print(f"  {'计划':<34}{'ms':>10}{'召回':>8}  说明")
    for item in payload["candidates"]:
        mark = "✓" if item["eligible"] else " "
        print(f"  {mark} {item['text']:<32}{item['estimated_ms']:>10.2f}"
              f"{item['estimated_recall']:>8.3f}  {item['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
