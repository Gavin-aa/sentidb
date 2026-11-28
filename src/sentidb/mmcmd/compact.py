# mm-compact：回收派生结构（v1 边界见 spec §2）。spec: docs/superpowers/specs/migration/04-compact.md
"""`mm-compact`：先出一份「库为什么这么大」的账，再回收**能回收的那一小块**。

## v1 的边界（这一条命令的全部内容）

| 回收什么 | 怎么做 |
|---|---|
| 索引里的**墓碑旧项** | 调 `rebuild_indexes()`（与 `mm-rebuild` **同一份**引擎原语） |
| **不回收**：行段 / 向量段的物理重写 | v2（要先有"崩溃安全的段重写"） |
| **不回收**：`vector_dead.log` 的重写 | v2（它是**权威记账**：`commit.json` 自 T-d 起不再写 `vector_dead` 键，重写它等于造第二个提交点） |

⇒ 可见输出里**必须**有 `SIZE_NOTE` 那一句（「目录**不会变小**…」）：省了它，用户会
以为命令没生效——而"没生效"与"生效了、但目录尺寸不变"是两件事，这条命令只说后者。
判据 `tests/test_mm_compact.py` 的 **C-3** 逐字钉着它（那边是 spec 的抄本，不是这个常量）。

## 账的每个数字都指回一个读数（README §3.4：拿不到就不打，不拿 0 冒充"没有"）

| 输出 | 来源 |
|---|---|
| 实体行（活 / 已删） | `rows_in(kind)`、`all_rows(kind)`——口径与 `mm-stats` 的 `n_docs` / `n_live` / `n_deleted` **逐字同一套**（`n_docs` 含墓碑，`已删 = n_docs - 活`） |
| 索引条目 | `index_entries(kind, column)` 逐列求和（**主键 + 声明过的列**，与 `rebuild_indexes()` 遍历的那集合同序） |
| 含墓碑旧项（可回收） | 上一行 − `Σ` "活行里这一列**有值**的行数"。后半句就是 `_fill_index()` 建索引时用的同一条规则（墓碑行跳过、`None` 跳过）⇒ 它等于"指向墓碑行的旧条目数"，也就是重建会清掉的那些 |
| 向量行（活 / 死） | `vector_rows`、`vector_live_rows()`（`死 = 总 − 活`） |
| 死向量记录 | `vector_dead_records()`（条数，不是"死行号集合"的大小——同号重复记账时两者会不同，如实分开打） |
| 孤儿尾巴 | `orphan_tail_bytes()` |

## 两个句柄：账零副作用，`--dry-run` 一个字节都不改

* **账**永远走 `recover="report"` 的只读句柄。它**不取锁**（取锁会写 `LOCK` 的持有者
  记录）、**不截孤儿尾巴**、缺段时用 `_AbsentRowSegment` 顶替（`_rows_of` 的 report
  分支——`rows_in` / `all_rows` 因此**不会**懒建 0 字节的 `<kind>.rows`）。
  ⇒ "出账"这件事零副作用是**结构上**成立的，不是"这次刚好没写"。
* **真跑**：先开正常句柄（拿目录锁 ⇒ 别人占着时落 2；按提交点恢复），**拿着锁**再开
  只读句柄出账，最后在**同一只持锁句柄**上 `rebuild_indexes()`——账与"重建前"因此描述
  的是同一批字节，不是两次采样。
* 只读库（带 `SNAPSHOT.json` 的目录）被引擎**强制**成 report ⇒ `rebuild_indexes()` 的
  **第一句** `_refuse_write` 当场抛（删索引文件之前），消息原样出去、落 1——与
  `mm-rebuild` 同一条语义（spec §5）。

## 为什么 `--dry-run` 用只读句柄而不是"正常打开但什么都不写"

正常打开会 `_recover()`：盘上有孤儿尾巴时它**真的** `os.truncate`。那样
`--dry-run` 就成了"多数时候不改、崩溃后的库上会改"——而"一个字节都不改"是这条开关
的全部承诺（**C-5**）。代价是 `--dry-run` **不取锁**、也就不会报"忙（2）"：只读诊断
看到的就是盘上现有的字节，这正是 report 模式存在的理由（诊断一个正被写进程占着的库）。

## 一个如实的边角：`rebuild_indexes()` 会顺手建**0 字节**的空段占位

`_index_for_write()` → `_fill_index()` → `_rows_of()`，而 `_rows_of` 是
`create=not p.exists()` ⇒ 一个**从来没有行段**的 kind 会在回收时多出一个 0 字节的
`<kind>.rows`（与 R3 里 `mm-info` 那个洞同源）。它不改任何一条既有字节、也不可能改变
任何答案，所以 v1 的边界仍然成立（C-6 逐文件比 `size` + `mtime_ns`，并要求**新增**的
文件必须是 0 字节）；要让它彻底不出现得改 `multimodel.py` 的读路径，不在本命令的范围里。
真库（`data/mm_demo`）六个 kind 全都有段，所以那一格在真库上看不到。

## 退出码（spec §5）

| 码 | 什么时候 |
|---|---|
| 0 | 回收成功 / `--dry-run` 成功 |
| 1 | 只读句柄拒写（引擎 `_refuse_write` 那句原话）/ 库打不开（不是多模型库、路径不在） |
| 2 | 忙（真跑先拿目录锁；`--dry-run` 不取锁，所以不会落这一档） |
| 3 | 参数（argparse 的拒收；`--store` 必填） |
| 4 | 库损坏（`Corrupt`）/ 5 版本不认识（`UnsupportedFormat`）——两者由 `_report_error` 分 |
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass

from sentidb import cli
from sentidb.multimodel import PK_COLUMN

#: **spec 04 §2 明写"输出必须有一句"** 的那句话（判据 C-3）。
SIZE_NOTE = "目录**不会变小**：这一版只回收派生结构；行段与死向量日志的重写在 v2。"
#: 结尾的下一步（spec §4 的最后一行）。
NEXT_STEP = "`mm-verify` 复跑确认结构一致。"

#: `死向量记录` 那一行「见说明」指向的那句说明：**为什么 v1 一条都不回收**。
_DEAD_LOG_NOTE = (
    "# 说明：死向量记录 = `vector_dead.log` 里的条目。它是**权威记账**（`commit.json` "
    "自 T-d 起不再写 vector_dead 键）——重写它等于造第二个提交点，所以 v1 一条都不回收，"
    "这个数只用来看规模；重写排在 v2。")
#: `--json` 的尾注（与 `mm-stats` 同一句纪律：两种形态共用同一份读数）。
_JSON_HINT = "# 机器可读形态加 --json（只输出 JSON；与上面的读数同一份）"

#: 账里那一格标签的对齐宽度：最长的「死向量记录」是 10 列，**再留两格**——补到 10
#: 会让那一行变成「死向量记录0 条」，数字与标签粘在一起（spec §4 的样张里是 12 列）。
_LABEL_WIDTH = 12


@dataclass(frozen=True)
class _Account:
    """重建**之前**那一份账。每个字段都是一个引擎读数的落点（见模块 docstring 的表）。"""

    path: str
    head: int
    rows_total: int
    rows_live: int
    rows_deleted: int
    index_entries: int
    index_expected: int
    vector_rows: int
    vector_live: int
    vector_dead: int
    dead_records: int
    orphan_tail: int

    @property
    def stale_entries(self) -> int:
        """索引里**指向墓碑行**的旧条目数 = 重建会清掉的那些（= 可回收）。

        `max(0, …)` 不是为了好看：索引文件被删过 / 只建了一半时 `entries < expected`
        （索引**欠**账，重建是"补齐"不是"清除"）。那种库上打一个负数会让"可回收"
        变成一个没人能读懂的量——回收那一行紧接着用**实测**的 `→` 前后值说话，
        欠账在这里如实显示为 0。
        """
        return max(0, self.index_entries - self.index_expected)


def _account(store) -> _Account:
    """把账读出来。**只读**（传进来的句柄属于 `recover="report"`；见模块 docstring）。"""
    kinds = store.kinds()
    entries = 0
    expected = 0
    rows_total = 0
    rows_live = 0
    for kind in kinds:
        rows = store.all_rows(kind)                       # 全表扫；report 模式缺段不建文件
        rows_total += int(store.rows_in(kind))            # 行号空间（含墓碑）
        rows_live += len(rows)
        for column in (PK_COLUMN,) + store.indexed_columns(kind):
            entries += int(store.index_entries(kind, column))
            # `_fill_index()` 的口径：墓碑行跳过、`None` 跳过 ⇒ 这就是重建后这一列
            # 会写进去的条目数。
            expected += sum(1 for _key, row in rows if row.get(column) is not None)
    vector_rows = int(store.vector_rows)
    vector_live = len(store.vector_live_rows())
    return _Account(
        path=str(store.path),
        head=int(store.head),
        rows_total=rows_total,
        rows_live=rows_live,
        rows_deleted=rows_total - rows_live,
        index_entries=entries,
        index_expected=expected,
        vector_rows=vector_rows,
        vector_live=vector_live,
        vector_dead=vector_rows - vector_live,
        dead_records=len(store.vector_dead_records()),
        orphan_tail=int(store.orphan_tail_bytes()),
    )


def _label(text: str) -> str:
    """账里的一格标签：两个空格缩进 + 按**显示宽度**补齐（CJK 占两列）。"""
    return "  " + cli._pad(text, _LABEL_WIDTH)


def _account_lines(account: _Account) -> list[str]:
    """「账（重建前）」那五行——与 spec §4 的样张逐行对应。"""
    return [
        "账（重建前）：",
        f"{_label('实体行')}{account.rows_total:,}"
        f"（活 {account.rows_live:,} · 已删 {account.rows_deleted:,}）",
        f"{_label('索引条目')}{account.index_entries:,}"
        f"（含墓碑旧项 {account.stale_entries:,} —— 可回收）",
        f"{_label('向量行')}{account.vector_rows:,}"
        f"（活 {account.vector_live:,} · 死 {account.vector_dead:,}）",
        f"{_label('死向量记录')}{account.dead_records:,} 条"
        f"（可回收 {account.dead_records:,} · **日志不重写**，见说明）",
        f"{_label('孤儿尾巴')}{account.orphan_tail:,} 字节",
    ]


def _payload(account: _Account, *, dry_run: bool, after: int | None) -> dict:
    """`--json` 的那一份：键与默认形态的读数**同一份**（不另算一遍）。"""
    cleared = None if after is None else max(0, account.index_entries - after)
    return {
        "store": account.path,
        "dry_run": dry_run,
        "head": account.head,
        "entities": {"total": account.rows_total, "live": account.rows_live,
                     "deleted": account.rows_deleted},
        "index": {"entries": account.index_entries,
                  "expected": account.index_expected,
                  "stale": account.stale_entries},
        "vectors": {"rows": account.vector_rows, "live": account.vector_live,
                    "dead": account.vector_dead},
        "vector_dead_records": {"records": account.dead_records,
                                "reclaimable": account.dead_records,
                                "log_rewritten": False},
        "orphan_tail_bytes": account.orphan_tail,
        # `after` 是**实测**（`rebuild_indexes()` 的返回值）；`--dry-run` 没有它 ⇒
        # 给 `null`，不给 0（0 会被读成"重建完一棵索引都没有"）。
        "reclaimed": {"index_entries": cleared,
                      "index_entries_after": after,
                      "row_segments": False,
                      "vector_dead_log": False},
        "dir_will_shrink": False,
        "size_note": SIZE_NOTE,
        "next_step": "mm-verify",
    }


def _print_report(account: _Account, *, dry_run: bool, after: int | None) -> None:
    """默认形态：账 + 回收 + 结论 + 下一步，然后两条 `#` 说明（与其它 `mm-*` 同排版）。

    `after` 只在**真跑**时有值（`rebuild_indexes()` 的返回值）；`--dry-run` 传 `None`
    ——"没做的事"不许编一个数。
    """
    print(f"库路径：{account.path}")
    for line in _account_lines(account):
        print(line)
    if dry_run:
        print(f"回收：（--dry-run，只算不做）索引 {account.stale_entries:,} 条旧项待清除；"
              f"行段与死向量日志未动。")
    else:
        cleared = max(0, account.index_entries - int(after))
        print(f"回收：索引 {account.index_entries:,} → {after:,} 条"
              f"（清除旧项 {cleared:,} 条）；行段与死向量日志未动。")
    print(f"结论：{SIZE_NOTE}")
    print(f"下一步：{NEXT_STEP}")
    print(_DEAD_LOG_NOTE)
    print(_JSON_HINT)


def _cmd_mm_compact(args: argparse.Namespace) -> int:
    """`mm-compact` 的 handler。码：0 成功（含 `--dry-run`）/ 1 / 2 / 4 / 5，见 spec §5。"""
    if args.dry_run:
        # **只开只读句柄**：不取锁、不截孤儿尾巴 ⇒ "一个字节不改"是结构性的（C-5）。
        report = cli._open_mm_store(args, recover="report")
        try:
            account = _account(report)
        finally:
            report.close()
        if args.json:
            print(json.dumps(_payload(account, dry_run=True, after=None),
                             ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        else:
            _print_report(account, dry_run=True, after=None)
        return cli.EXIT_OK

    # 真跑：先拿锁（别人占着 ⇒ `Busy` ⇒ 2），再**在锁里**出账，最后在**同一只**句柄上重建。
    store = cli._open_mm_store(args)
    try:
        report = cli._open_mm_store(args, recover="report")   # 只读句柄：不取锁、不建空段
        try:
            account = _account(report)
        finally:
            report.close()
        # 只读库（`SNAPSHOT.json` 强制 report）在这里当场抛 `_refuse_write` 那句
        # ——**删任何索引文件之前**，消息原样交给 `_report_error`（⇒ 1）。
        after = int(store.rebuild_indexes())
    finally:
        store.close()

    if args.json:
        print(json.dumps(_payload(account, dry_run=False, after=after),
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    else:
        _print_report(account, dry_run=False, after=after)
    return cli.EXIT_OK


def register(sub) -> None:
    """把 `mm-compact` 挂进 `_build_parser()` 的 subparsers（见 `sentidb/mmcmd/__init__.py`）。"""
    parser = sub.add_parser(
        "mm-compact",
        help="回收派生结构：清掉索引里的墓碑旧项，并出一份「库为什么这么大」的账"
             "（v1 只回收派生结构，目录不会变小）")
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="多模型库目录（必须是已存在的库；不会替你在空路径上建一个）")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    parser.add_argument("--dry-run", action="store_true",
                        help="只出账、一个字节都不改（用只读句柄开库：不取锁、不截断）")
    parser.add_argument("--json", action="store_true",
                        help="机器可读形态（只输出 JSON；与默认形态同一份读数）")
    parser.set_defaults(handler=_cmd_mm_compact)
