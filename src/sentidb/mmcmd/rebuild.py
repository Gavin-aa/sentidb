"""`mm-rebuild`：重建派生索引。spec: `docs/superpowers/specs/migration/03-rebuild.md`

## 它把哪个能力接出来

索引里的**墓碑旧项只增不减**：行被删掉/换掉时 `index_entries()` 里那条旧项读路径只会
跳过它，谁也不会再回收（`index_entries` 的 docstring 写死了这一点）。回收它们的既有原语
是 `MultiModelStore.rebuild_indexes()`——删索引再按行段建一遍，`commit.json` **不在**
这条路上（索引是派生结构，不属于提交点）。本模块只做三件事：量一量现在差多少、调那个
原语、把"少了多少"印出来。**没有第二份重建逻辑**。

## 两种模式

* `--dry-run`：只报会做什么（每个索引现在多少条、该列有值的活行多少、差多少）。
  它走 `recover="report"` 的只读句柄——那个模式不取锁、不截孤儿尾巴、不建段，
  所以"一个字节都不改"是可复核的（**正常**句柄光开库就会写下 `LOCK` 的持有者记录）。
* 实际重建：正常句柄 → `rebuild_indexes()` → 重建前/重建后/少了多少。

## 只读句柄必须被拒

带 `SNAPSHOT.json` 的库在 `MultiModelStore.__init__` 里就被强制成 `recover="report"`
（机械约束，不依赖调用方记得传）。那种句柄上 `rebuild_indexes()` 的第一句就是
`_refuse_write`，它的消息**原样**上抛、由 `main()` 的异常出口落 **1**——本模块不另写
一份"只读"判断，也不替它换话术（换一份就是第二个真值）。

`--dry-run` 例外：它只读数、不写盘，所以在一份只读库上照样能算，输出里会明写
"这个库是只读的，实际重建会被拒"。

## 输出里的数字都是现算的

「含墓碑旧项 N 条」= Σ max(条目数 − 该列有值的活行数, 0)，逐个索引现算，**不估算**：
它是"重建到底能省多少"的唯一证据。活行数取的是 `all_rows(kind)`（跳过墓碑），按列判
`is not None`——与引擎自己的 `_index_readings` 同一条口径（空值不进索引）。
"""

from __future__ import annotations

import argparse
import json

from sentidb import cli
from sentidb.multimodel import PK_COLUMN, SNAPSHOT_MARKER


def register(sub) -> None:
    """把 `mm-rebuild` 注册进 `sub`（注册点见 `sentidb/mmcmd/__init__.py`）。"""
    parser = sub.add_parser(
        "mm-rebuild",
        help="重建派生索引：回收索引里指向已删行的旧项（只读句柄拒写，退 1）",
        description="**重建派生索引**：删掉全部 `idx-*.btree`、按行段重写一遍，"
                    "把索引里那些指向已删行（墓碑）的旧项收掉。\n\n"
                    "只动**派生结构**：行段、向量段、版本账一个字节都不碰"
                    "（重建前后每个 kind 的活行数逐项相同）。\n\n"
                    "`--dry-run` 只报会做什么：每个索引现在多少条、该列有值的活行多少、"
                    "差多少，**一个字节都不改**。没有 `--kind`：索引是全局派生结构，"
                    "重建就是全量重建（半个索引比没有更危险）。\n\n"
                    "退出码：重建成功 / `--dry-run` 成功 ⇒ 0；**实际重建**遇到只读句柄"
                    "（带 `SNAPSHOT.json` 的库）⇒ 1，消息沿用引擎的拒写话术；库打不开 1 / "
                    "忙 2 / 参数不合规 3 / 损坏 4 / 版本不认识 5。\n\n"
                    "`--json` 只输出 JSON（单行、键序定死）。\n"
                    "下一步：`mm-verify` 复跑一遍确认结构一致。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="多模型库目录（必须已经建好；没有默认值）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只报会做什么（每个索引现在的条目数 / 活行数 / 差多少），"
                             "**不动一个字节**：走只读句柄，不取锁、不建段")
    parser.add_argument("--json", action="store_true",
                        help="**只**输出机器可读的 JSON（单行、键序定死）："
                             "每个索引的条目数 / 活行数 / 差，以及重建前后的合计")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    parser.set_defaults(handler=_cmd_mm_rebuild)


def _index_readings(store) -> list[tuple[str, str, int, int]]:
    """每个索引的读数：`(kind, column, 条目数, 该列有值的活行数)`。

    索引域与 `rebuild_indexes()` **逐项一致**（主键 + 声明过的二级索引）：两边问的要是
    不同的集合，"重建前/后"这两个数就不可比。

    活行数按列现算（`row.get(column) is not None`）：空值不进索引，拿整个 kind 的活行数
    当分母会把"这一列本来就有空值"错报成"索引缺条目"。
    """
    readings: list[tuple[str, str, int, int]] = []
    for kind in store.kinds():
        live = store.all_rows(kind)
        for column in (PK_COLUMN,) + store.indexed_columns(kind):
            entries = int(store.index_entries(kind, column))
            wanted = sum(1 for _key, row in live if row.get(column) is not None)
            readings.append((kind, column, entries, wanted))
    return readings


def _cmd_mm_rebuild(args: argparse.Namespace) -> int:
    """`mm-rebuild` 的 handler：量读数 →（可选）`rebuild_indexes()` → 报差值。"""
    # dry-run 走只读句柄（见模块 docstring）：正常句柄光开库就会写 LOCK 的持有者记录。
    store = cli._open_mm_store(args, recover="report" if args.dry_run else "truncate")
    try:
        library = str(store.path)
        head_before = int(store.head)
        readings = _index_readings(store)
        # 索引域 = 每 kind 一棵主键索引 + 声明过的二级索引。分开报是因为 `mm-info` /
        # `mm-stats` 的「索引数」只数**二级**索引：两个读数口径不同，不写清楚就会
        # 被当成"同一件事的两个数"。
        primary = len(store.kinds())
        before_total = sum(entries for _k, _c, entries, _w in readings)
        live_total = sum(wanted for _k, _c, _e, wanted in readings)
        stale = sum(max(entries - wanted, 0) for _k, _c, entries, wanted in readings)
        short = sum(max(wanted - entries, 0) for _k, _c, entries, wanted in readings)
        # 只读库（`SNAPSHOT.json` 把它强制成 report 模式）：dry-run 照样算得出来，
        # 但那只是计划——实际重建会在 `rebuild_indexes()` 的第一句被拒。
        read_only = (store.path / SNAPSHOT_MARKER).is_file()

        if args.dry_run:
            if args.json:
                print(json.dumps({
                    "store": library,
                    "dry_run": True,
                    "head_before": head_before,
                    "head_after": head_before,
                    "indexes": len(readings),
                    "primary_indexes": primary,
                    "entries_before": before_total,
                    "live_before": live_total,
                    "stale": stale,
                    "short": short,
                    "entries_after": None,
                    "removed": None,
                    "per_index": [
                        {"kind": kind, "column": column, "entries": entries,
                         "live": wanted, "diff": entries - wanted, "entries_after": None}
                        for kind, column, entries, wanted in readings],
                }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            else:
                print(f"库路径：{library}")
                print(f"head：{head_before}")
                print("# 计划：每个索引现在多少条、该列有值的活行多少、差多少（只报会做什么）")
                rows = [[kind, column, f"{entries:,}", f"{wanted:,}",
                         f"{entries - wanted:+,}"]
                        for kind, column, entries, wanted in readings]
                for line in cli._table(["kind", "column", "条目", "活行", "差"], rows):
                    print(line)
                print(f"合计：{len(readings)} 个索引（主键 {primary} + 二级 "
                      f"{len(readings) - primary}），{before_total:,} 条条目；"
                      f"活行侧应然 {live_total:,} 条 ⇒ 含墓碑旧项 {stale:,} 条（重建会回收）")
                if short:
                    print(f"另有 {short:,} 条**缺**的条目（索引没跟上行段，重建会补上）")
                if read_only:
                    print(f"# 注意：这个库自带 {SNAPSHOT_MARKER}（只读）——上面的计划算得出来，"
                          f"但实际重建会被拒；要重建请复制一份、在副本里删掉 "
                          f"{SNAPSHOT_MARKER} 再跑")
                print("# 一个字节都没有改（--dry-run 走只读句柄：不取锁、不截尾巴、不建段）")
                if read_only:
                    print("下一步：这个库重建不了 —— 先做一份可写的副本（在副本里删掉 "
                          f"{SNAPSHOT_MARKER}），在副本上去掉 `--dry-run` 重建；"
                          "重建后用 `mm-verify` 复跑一遍确认结构一致。")
                else:
                    print("下一步：去掉 `--dry-run` 真的重建；重建后用 `mm-verify` 复跑一遍"
                          "确认结构一致。")
            return cli.EXIT_OK

        # 只读句柄在这里被引擎拒绝（`_refuse_write` 是 `rebuild_indexes()` 的第一句，
        # 消息原样上抛 ⇒ `main()` 的异常出口落 1）。本模块不另写一份判断。
        written = int(store.rebuild_indexes())
        head_after = int(store.head)
        after = {(kind, column): int(store.index_entries(kind, column))
                 for kind, column, _e, _w in readings}
        delta = before_total - written
    finally:
        store.close()

    if args.json:
        print(json.dumps({
            "store": library,
            "dry_run": False,
            "head_before": head_before,
            "head_after": head_after,
            "indexes": len(readings),
            "primary_indexes": primary,
            "entries_before": before_total,
            "live_before": live_total,
            "stale": stale,
            "short": short,
            "entries_after": written,
            "removed": delta,
            "per_index": [
                {"kind": kind, "column": column, "entries": entries, "live": wanted,
                 "diff": entries - wanted, "entries_after": after[(kind, column)]}
                for kind, column, entries, wanted in readings],
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return cli.EXIT_OK

    print(f"库路径：{library}")
    print(f"head：{head_before}" + ("" if head_after == head_before
                                    else f" → {head_after}"))
    print(f"重建前：{len(readings)} 个索引（主键 {primary} + 二级 "
          f"{len(readings) - primary}），合计 {before_total:,} 条"
          f"（含墓碑旧项 {stale:,} 条）")
    print(f"重建后：{len(readings)} 个索引，合计 {written:,} 条")
    if stale == 0 and short == 0:
        print("少了 0 条 —— 索引本来就与行段对得上（没有墓碑旧项可回收）。")
    elif short == 0:
        print(f"少了 {stale:,} 条 —— 都是指向已删行的旧项。")
    elif stale == 0:
        print(f"补了 {short:,} 条 —— 索引本来缺条目（不是旧项多，是没跟上行段）。")
    else:
        print(f"回收 {stale:,} 条旧项、补上 {short:,} 条缺的条目（净少 {delta:,} 条）。")
    print("下一步：`mm-verify` 复跑一遍确认结构一致。")
    return cli.EXIT_OK
