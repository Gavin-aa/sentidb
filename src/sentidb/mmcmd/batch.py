"""`mm-batch`：**读**批次（`app.db` 的 `batch` + `batch_item`）。

## 为什么先只做读口

批次的**唯一生产者**是 `mm-crawl`（T-24）。没有生产者时，写口没有东西可验；而"进度落盘"
这件事恰恰要用**另一个进程**去读才能证明（页面关了、重开还看得见）。所以：

* `mm-batch --list`：当前库的批次（最新在前）+ 按状态的汇总；
* `mm-batch --show B`：一个批次的进度 + **逐条结果**（`--limit` 控制列几条，`0` = 只数不列）。

读命令**不写审计**（`D-59 ⑧`）。
"""
from __future__ import annotations

import argparse
import json

from sentidb import appdb
from sentidb import cli as _cli


def register(sub) -> None:
    parser = sub.add_parser(
        "mm-batch",
        help="读批次：进度 + **逐条结果**（失败原因就存在这里，重启不丢）",
        description="`app.db` 里的批次（T-22）：`--list` 列当前库的批次；"
                    "`--show B` 看一个批次的进度与逐条结果。\n\n"
                    "五个状态：`running` / `done` / **`partial`**（有成功也有失败，"
                    "**不是失败的一种**）/ `failed` / `interrupted`（叫停或进程没了，"
                    "**不是失败**）。\n\n"
                    "逐条结果的 `reason` 就是失败原因——它落在 `batch_item` 里，"
                    "不是只进过 stderr（T-21 的教训）。\n\n"
                    "**只读**：读命令不写审计、不 commit。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--app-db", default=None, metavar="PATH", help=_cli._APP_DB_HELP)
    parser.add_argument("--store", default=None, metavar="DIR",
                        help="多模型库目录（`--list` 按它算 `store_id`；`--show` 可省）")
    parser.add_argument("--list", action="store_true", help="列出当前库的批次（最新在前）")
    parser.add_argument("--show", type=int, default=None, metavar="B", help="看一个批次")
    parser.add_argument("--limit", type=int, default=20, metavar="N",
                        help="`--list` 列几个批次 / `--show` 列几条逐条结果（缺省 20；"
                             "`0` = 只数不列）")
    parser.add_argument("--state", action="append", default=None, metavar="STATE",
                        help="只列这些状态的批次（可重复）")
    parser.add_argument("--json", action="store_true", help="整份读数成一个 JSON")
    parser.set_defaults(handler=_cmd_mm_batch)


def _cmd_mm_batch(args: argparse.Namespace) -> int:
    if args.list == (args.show is not None):
        raise _cli.UsageError(
            "`--list` 与 `--show B` 恰好给一个：前者列批次，后者看一个批次的逐条结果")
    if args.limit < 0:
        raise _cli.UsageError(f"`--limit` 不能是负数：收到 {args.limit}（`0` = 只数不列）")
    states = None if not args.state else tuple(args.state)
    if states is not None:
        unknown = [state for state in states if state not in appdb.BATCH_STATES]
        if unknown:
            raise _cli.UsageError(
                f"--state 只有 {' / '.join(appdb.BATCH_STATES)}：收到 {' / '.join(unknown)}")
    if args.list and args.store is None:
        raise _cli.UsageError(
            "`--list` 要给 `--store`：批次按库分（`store_id` 是它的第一列）")

    path, conn = _cli._open_app_db(args)
    try:
        _cli._require_identity(path, conn, store=args.store)
        if args.list:
            store_id = appdb.store_id(args.store)
            rows = appdb.list_batches(conn, store_id=store_id, limit=args.limit,
                                      states=states)
            counts = appdb.batches_by_state(conn, store_id=store_id)
            if args.json:
                print(json.dumps({
                    "store_id": store_id,
                    "by_state": counts,
                    "batches": [dict(row) for row in rows],
                }, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                    default=str))
                return _cli.EXIT_OK
            table = [[str(row["id"]), str(row["kind"]), str(row["state"]),
                      f"{int(row['done'])}/{int(row['total'])}",
                      str(int(row["succeeded"])), str(int(row["failed"])),
                      str(row["initiator_name"]), str(row["created_at"]),
                      str(row["updated_at"])] for row in rows]
            if table:
                for line in _cli._table(["batch", "kind", "state", "done/total", "ok",
                                         "failed", "initiator", "created_at",
                                         "updated_at"], table):
                    print(line)
            elif args.limit == 0:
                # S-09：`--limit 0` 的语义是"只数不列"，不是"没有批次"——
                # 否则同一屏里会既说"还没有批次"又说"running 1"。
                print("# 没有列批次（`--limit 0` = 只数不列）；总数见下一行")
            else:
                print("# 这个库还没有批次（`mm-crawl --start` 会建第一个）")
            summary = " / ".join(f"{state} {counts[state]}" for state in appdb.BATCH_STATES)
            print(f"# 按状态：{summary}")
            return _cli.EXIT_OK

        row = appdb.batch_row(conn, int(args.show))
        items = appdb.batch_items(conn, int(args.show), limit=args.limit)
        failures = appdb.batch_items(conn, int(args.show), limit=args.limit,
                                     states=(appdb.BATCH_ITEM_FAILED,))
        if args.json:
            print(json.dumps({
                "batch": dict(row), "items": [dict(item) for item in items],
                "failures": [dict(item) for item in failures],
            }, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str))
            return _cli.EXIT_OK
        print(f"批次 {row['id']}：kind={row['kind']} state={row['state']}")
        print(f"# 进度 {int(row['done'])}/{int(row['total'])}"
              f"（成功 {int(row['succeeded'])} · 失败 {int(row['failed'])}）"
              f"；发起 {row['initiator_name']}")
        if row["parent_batch"] is not None:
            print(f"# 重试批：parent_batch={row['parent_batch']}"
                  f"（only_failed={int(row['only_failed'])}）")
        if row["interrupted_reason"]:
            print(f"# 中断原因：{row['interrupted_reason']}")
        print(f"# 心跳：updated_at={row['updated_at']}")
        table = [[str(item["ordinal"]), str(item["kind"]), str(item["src_id"]),
                  str(item["state"]),
                  "—" if item["seq"] is None else str(item["seq"]),
                  "" if not item["reason"] else str(item["reason"])] for item in items]
        if table:
            for line in _cli._table(["#", "kind", "src_id", "state", "seq", "reason"],
                                    table):
                print(line)
            print(f"# 共 {int(row['total'])} 条，这里列 {len(table)} 条"
                  f"（`--limit 0` = 只数不列）")
        elif args.limit == 0:
            print(f"# 逐条结果没有列出来（`--limit 0` = 只数不列）；这一批共 "
                  f"{int(row['total'])} 条（成功 {int(row['succeeded'])} · "
                  f"失败 {int(row['failed'])}）")
        else:
            print("# 逐条结果：没有（这一批是 0 条）")
        if failures:
            print(f"# 失败的 {len(failures)} 条（原因在 reason 列）；"
                  "重试用 `mm-crawl retry --batch <这个号>`")
        return _cli.EXIT_OK
    finally:
        conn.close()
