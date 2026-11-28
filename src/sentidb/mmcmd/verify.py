"""`mm-verify`：体检。spec: `docs/superpowers/specs/migration/02-verify.md`

## 它把哪个能力接出来

体检这件事引擎里**早就有**（`MultiModelStore.verify()` 返回 `VerifyReport`），但今天
只能写 Python 调它——"这个库有没有坏""快照里的库能不能当真值用"在命令行上**没有入口**。
本模块只做三件事：开库、调 `verify()`、把读数分块印出来。**没有第二份校验逻辑**：
缺口是什么、有几处、验了几条，全部来自那一个 `VerifyReport`。

## 三块读数 + 一行结论

| 块 | 来自 `VerifyReport` 的哪一格 | 回答什么 |
|---|---|---|
| 结构 | `structural` | 派生结构（B+ 树索引）与事实来源（行段）对得上吗 |
| 实体 | `gaps` + `checked` | **哪一条**实体缺**哪几个**投影（逐条点名，不是一句"不一致"） |
| 未验 | `unverified` | 这个库**该验、但今天没有投影可验**的名字 |

⚠️ **`ok` 与 `fully_verified` 分开说**（`VerifyReport` 的 docstring 特意区分的一件事）：
「没发现问题」**不等于**「全验过了」。只印"一致"而不印"没验的那几个"，用户会以为
已经签过字了——所以 `unverified` 非空时结论句里**必须**带一句「没有全验」。

## 退出码（spec §4）

| 情况 | 码 |
|---|---|
| 没有缺口（也不在 `--strict` 下带未验） | 0 |
| 没有缺口，但有未验（默认模式） | 0（体检跑通了，"我没发现问题、但没全验"**是答案，不是失败**） |
| 有缺口（`gaps` 或 `structural` 非空） | 4（缺口 = 数据与它的派生结构对不上，属损坏类；用 1 会与"库打不开"混成一档） |
| `--strict` 且有未验 | 4 |
| 库打不开 / 参数不合规 / 版本不认识 | 1 / 3 / 5（由 `_open_mm_store` 与 `main()` 的异常出口给出） |

## 只读

开库走 `_open_mm_store(..., recover="report")`：**不取目录锁**、不截孤儿尾巴、不建段
——那个模式的契约就是"开库前后逐文件字节相同"。所以跑完 `head` 与 `audit` 行数都不变，
判据钉的是这两个读数（不是"代码里没调 put"）。

`--json` 只输出 JSON（单行、键序定死），整份可 `json.loads`；两种形态的读数**同一份**。
"""

from __future__ import annotations

import argparse
import json

from sentidb import cli
from sentidb.identity import EntityKey
# 未验的**原因**也来自引擎自带的表：在这里重抄一份，改了一处就会与报告里那句分叉。
from sentidb.multimodel import _UNVERIFIED_REASON

#: 缺口最多逐条印多少行（真库上 `verify()` 能给出上万条缺口，全印会把结论顶出屏幕）。
#: **总数每次都印**，所以截断只影响"看到几条明细"，不影响"有几处"这个读数。
_MAX_GAP_LINES = 20


def register(sub) -> None:
    """把 `mm-verify` 注册进 `sub`（注册点见 `sentidb/mmcmd/__init__.py`）。"""
    parser = sub.add_parser(
        "mm-verify",
        help="体检：派生结构与事实来源对拍 + 逐条点名缺哪些投影（只读；有缺口退 4）",
        description="**体检**（只读）：一个库有没有坏、快照里的库能不能当真值用、"
                    "该不该重建索引。\n\n"
                    "输出三块 + 一行结论：`结构`（派生结构与事实来源对拍）/ `实体`"
                    "（验了 N 条，逐条点名 key 与缺的投影）/ `未验`（这个库该验、今天"
                    "没有投影可验的名字）。\n\n"
                    "`--kind K --src_id N` 只验那一条；两个都不给 ⇒ 验全库"
                    "（单条模式不产出结构读数：那是按 kind 算的整库对拍）。\n"
                    "`--strict` 把「该验而未验」也算失败。\n\n"
                    "退出码：**没有缺口 ⇒ 0**（即使有未验，默认模式也是 0）；**有缺口 ⇒ 4**；"
                    "`--strict` 且有未验 ⇒ 4；库打不开 1 / 参数不合规 3 / 版本不认识 5。\n\n"
                    "⚠️ 「没发现问题」**不等于**「全验过了」：未验非空时结论句里会明写"
                    "「没有全验」。\n\n"
                    "`--json` 只输出 JSON（单行、键序定死），整份可 `json.loads`。\n"
                    "**只读**：不取目录锁、不写盘、不写审计（跑前后 `head` 与 `audit` "
                    "行数都不变）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="多模型库目录（必须已经建好；没有默认值——默认一个目录就是"
                             "替用户猜看哪个库）")
    parser.add_argument("--kind", default=None, metavar="KIND",
                        help="只验这一类的这一条（**必须与 --src_id 一起给**；"
                             "取值取决于库的 schema，见 `mm-info`）")
    parser.add_argument("--src_id", default=None, metavar="ID",
                        help="实体 id（与该 kind 的身份空间一致；数字形态会归一成整数）")
    parser.add_argument("--strict", action="store_true",
                        help="把「该验而未验」也算失败（有未验 ⇒ 退出码 4）")
    parser.add_argument("--json", action="store_true",
                        help="**只**输出机器可读的 JSON（单行、键序定死）："
                             "`ok` / `fully_verified` / `checked` / `gaps` / `structural` / "
                             "`unverified` 等；整份可 `json.loads`")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    parser.set_defaults(handler=_cmd_mm_verify)


def _cmd_mm_verify(args: argparse.Namespace) -> int:
    """`mm-verify` 的 handler：只读开库 → `verify()` → 三块 + 一行结论。"""
    single = args.kind is not None or args.src_id is not None
    # "给了 --kind 却没给 --src_id"属于**参数不合规**（3），不是"数据不对"（1）：
    # 用户想问的东西没说全，改一下写法就能跑，与库里的字节毫无关系。
    if single and (args.kind is None or args.src_id is None):
        raise cli.UsageError(
            "`--kind` 与 `--src_id` 必须**一起**给（单条模式）；两个都不给 = 验全库")

    # 只读句柄：不取锁、不截孤儿尾巴、不建段（见模块 docstring 的"只读"）。
    store = cli._open_mm_store(args, recover="report")
    try:
        library = str(store.path)
        head = int(store.head)
        subject = None
        if single:
            kinds = store.kinds()
            if args.kind not in kinds:
                raise cli.UsageError(
                    f"--kind {args.kind} 不是这个库的一类：{library} 有的是 "
                    f"{' / '.join(kinds)}（两个都不给 = 验全库）")
            try:
                subject = EntityKey(args.kind, args.src_id)
            except ValueError as exc:
                raise cli.UsageError(
                    f"--src_id 不是 {args.kind} 能用的 id：{exc}（写法见 `mm-info`）") from None
            report = store.verify(subject)
        else:
            report = store.verify()
    finally:
        store.close()

    checked = int(report.checked)
    gaps = tuple(report.gaps)
    structural = tuple(report.structural)
    unverified = tuple(report.unverified)
    gap_count = len(gaps) + len(structural)
    # 单条模式下 `checked` 恒为 1（引擎按"点名的那一条"算）；全库模式下它才是"真读了多少条"，
    # 所以"0 条"只可能出现在全库模式、且库真的一条活行都没有——那时不能说"没问题"。
    nothing_checked = checked == 0

    code = cli.EXIT_OK
    if gap_count:
        code = cli.EXIT_CORRUPT
    elif args.strict and unverified:
        code = cli.EXIT_CORRUPT

    if args.json:
        print(json.dumps({
            "store": library,
            "mode": "single" if single else "library",
            "kind": subject.kind if subject is not None else None,
            "src_id": str(subject.src_id) if subject is not None else None,
            "head": head,
            "strict": bool(args.strict),
            "checked": checked,
            "ok": bool(report.ok),
            "fully_verified": bool(report.fully_verified),
            "gaps": [{"kind": gap.key.kind, "src_id": str(gap.key.src_id),
                      "missing": list(gap.missing)} for gap in gaps],
            "structural": list(structural),
            "unverified": list(unverified),
            "projections": {name: count for name, count in report.projections},
            "exit_code": code,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return code

    print(f"库路径：{library}")
    print(f"head：{head}")
    if subject is not None:
        print(f"只验这一条：{subject.kind}/{subject.src_id}")

    # ---- 结构 ----
    print("# 结构：派生结构（B+ 树索引）与事实来源（行段）对拍")
    if single:
        print("结构：单条模式不验（`verify(key)` 的 structural 是空元组：那一组读数按 kind "
              "算，拿单条的去比整棵索引会凭空造出缺口）")
    elif structural:
        print(f"结构：{len(structural)} 处缺口")
        for line in structural:
            print(f"  - {line}")
    else:
        print("结构：一致")

    # ---- 实体 ----
    print("# 实体：逐条点名 key 与缺的投影（总数与明细都在这里）")
    if gaps:
        print(f"实体：验了 {checked} 条，{len(gaps)} 处缺口")
        for gap in gaps[:_MAX_GAP_LINES]:
            print(f"  - {gap.key.kind}/{gap.key.src_id} 缺 {len(gap.missing)} 个投影："
                  f"{' '.join(gap.missing)}")
        if len(gaps) > _MAX_GAP_LINES:
            print(f"  …另有 {len(gaps) - _MAX_GAP_LINES} 条（上面只印前 {_MAX_GAP_LINES} 条；"
                  f"全部明细用 --json）")
    else:
        print(f"实体：验了 {checked} 条，0 处缺口")

    # ---- 未验 ----
    print("# 该验而未验：这些投影今天没有读数（它们不进 ok，只进 fully_verified）")
    if unverified:
        for name in unverified:
            reason = _UNVERIFIED_REASON.get(name)
            print(f"未验：{name}" + (f"（{reason}）" if reason else ""))
    else:
        print("未验：无（这个库该验的投影都有提供者）")

    # ---- 一行结论 ----
    if gap_count:
        print(f"结论：发现 {gap_count} 处缺口。")
        # 只有"缺的全是索引"时重建才是对症的那一步：缺 `row` / `vector` / `graph` 是
        # **事实来源那一侧**少了东西，`mm-rebuild` 只重建派生索引，修不了它们。
        other = sorted({name for gap in gaps for name in gap.missing
                        if not name.startswith("index:")})
        if other:
            print(f"下一步：缺口里有不是索引的投影（{'、'.join(other)}）——`mm-rebuild` 只重建"
                  f"索引，修不了这些；先备份，再按上面点名的实体逐条查。")
        else:
            print("下一步：`mm-rebuild` 重建索引；重建后复跑这条命令。")
    elif nothing_checked:
        print("结论：没有可验的东西 —— 这个库里一条可对拍的实体都没有。")
        print("# 别把这个结论读成「没问题」：什么都没验过，所以什么都证明不了。")
    elif unverified:
        print(f"结论：派生结构没发现问题（仅限这一层），但没有全验："
              f"{'、'.join(unverified)}"
              + ("——--strict 把「该验而未验」也算失败，所以这次算不通过" if args.strict else ""))
    else:
        print("结论：派生结构没发现问题（仅限这一层）。")
    # **结论句必须带适用范围**（D-98）。这条命令验的是"派生结构（索引 / 向量投影 /"
    # "边段）与事实来源对不对得上"，它**不回答数据能不能用**。真库实测：这句话打成
    # 「没发现问题」的同一时刻，那份库有 8 列 100% 为 NULL、1 条外键悬空、1 条实体没有
    # 向量、最近似的标注正例只有 2 个 —— 没有一件属于它的判据。去掉括号里的范围，
    # 这句话就会被读成"数据是干净的"。
    if code == 0:
        print("# 适用边界：这条命令只对拍派生结构与事实来源（索引条目 / 向量投影 / 边段）。"
              "它**不回答**数据有没有缺口 —— 全空列、悬空外键、缺向量、样本太小都不是它的判据；"
              "要知道这份库能回答什么，用 `mm-profile`。")
    return code
