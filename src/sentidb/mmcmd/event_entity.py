"""`mm-event-sign` / `mm-event-list` / `mm-event`：事件实体化（D-05）的**命令面**。

## 四条形状（实现在 `sentidb/eventstore.py`，这里只做命令）

1. 一个事件 = 一份**冻结的成员名单**（`.results/evt-E-001.jsonl`，`origin="keys"`）；
2. `E-001` 给人、`candidate_id` 给机器，两者都记在事件记录里；
3. 修订 = **另一份制品**（`.v2`），v1 永不改写；
4. 撤回 = 标记 `withdrawn`，**不物理删**——"我曾确认过这个事件"是研究过程的一部分，
   与"这个事件不存在"是两件事。

## 权限与留痕

签字/修订/撤回是**研究动作**：任何登录用户都能做（D-05 只说"只有人签字之后它才存在"，
没说必须是 admin），但每一次都写一行审计（谁、什么时候、几版、成员数）。
读命令（`mm-event-list` / `mm-event`）**不写审计**（`D-59 ⑧`）。

## `--dry-run`

签字之外的三条（新增/移出/撤回）都能"先看"：打印差在哪、最终几条，**盘上一个字节都不动**。
"""
from __future__ import annotations

import argparse
import json
import sys

from sentidb import cli as _cli
from sentidb import eventstore


def register(sub) -> None:
    _sign_parser(sub)
    _list_parser(sub)
    _event_parser(sub)


# ---------------------------------------------------------------- `mm-event-sign`


def _sign_parser(sub) -> None:
    parser = sub.add_parser(
        "mm-event-sign",
        help="签字：把一批候选成员冻结成一个事件（`E-001`）；也能加/移成员与撤回",
        description="**事件实体化的唯一写入口**（D-05）。三种形态：\n"
                    "  `--from <候选制品> [--cluster 摘要] [--name 名字]` ⇒ 签一个**新**事件；\n"
                    "  `--event E-001 --add <制品> [--remove <制品>]` ⇒ 出**新版**（`v2`…）；\n"
                    "  `--event E-001 --withdraw` ⇒ 标记撤回（**不删制品**）。\n\n"
                    "冻结的语义：名单一旦写出**永不改写**（修订是新制品 `evt-E-001.v2`）。\n"
                    "号与摘要解耦：`E-001` 给人（每库自增），候选摘要（成员键集）给机器。\n"
                    "`--dry-run` 打印「会写什么 / 差几条」，盘上一个字节都不动。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR", help="多模型库目录")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=_cli._APP_DB_HELP)
    parser.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                        help="候选制品（`mm-events --into` 写出来的那种）")
    parser.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                        help="`--from` / `--add` / `--remove` 的制品是在更早一版上算的也认下")
    parser.add_argument("--cluster", default=None, metavar="摘要",
                        help="候选摘要（成员的 sha256 前 12 位）；制品里只有一个候选时可省")
    parser.add_argument("--name", default=None, metavar="名字",
                        help="给人看的名字。**签新事件必填**（之后可改，但签字时不能空着）；"
                             "修订/撤回可省。已有事件如果当初没名字，列表里显示「未命名」"
                             "——**不**拿事件号冒充名字")
    parser.add_argument("--event", default=None, metavar="E-001",
                        help="已有事件：配合 `--add` / `--remove` / `--withdraw` 做修订或撤回")
    parser.add_argument("--add", default=None, metavar="NAME",
                        help="把这份制品里的键加进事件（`--event` 形态）")
    parser.add_argument("--remove", default=None, metavar="NAME",
                        help="把这份制品里的键移出事件（`--event` 形态）")
    parser.add_argument("--withdraw", action="store_true",
                        help="标记撤回（制品保留；撤回之后不能再改）")
    parser.add_argument("--reason", default=None, metavar="理由",
                        help="`--withdraw` 的理由（写进事件记录与审计）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只看会写什么：不写制品、不改索引、不写审计")
    parser.add_argument("--json", action="store_true", help="回执成一行 JSON")
    parser.set_defaults(handler=_cmd_sign)


def _cmd_sign(args: argparse.Namespace) -> int:
    # B-05：**形态与动作一次判完**。原来三个 if 各管一半 ⇒
    # `--from X --withdraw` 把撤回**静默丢掉**、转去签了一个新事件（rc 0）。
    # "收下却不用就是撒谎"，而执行了另一件事比撒谎更坏。
    if args.from_result is not None:
        if args.event is not None:
            raise _cli.UsageError(
                "`--from` 与 `--event` 不能同时给：`--from` 是**签一个新事件**，"
                "`--event` 是**改一个已有事件**（加/移成员、撤回）")
        stray = [flag for flag, given in (("--withdraw", args.withdraw),
                                          ("--add", args.add is not None),
                                          ("--remove", args.remove is not None)) if given]
        if stray:
            raise _cli.UsageError(
                f"`--from` 形态下不能给 {' / '.join(stray)}：签新事件不会撤回、也不会增删成员"
                "——要改已有事件请用 `--event E-001 --add/--remove/--withdraw`")
    elif args.event is None:
        raise _cli.UsageError(
            "两种形态**恰好给一个**：`--from <候选制品>`（签新事件）或 "
            "`--event E-001`（加/移成员、撤回）")
    if args.event is not None and not (args.add or args.remove or args.withdraw):
        raise _cli.UsageError(
            "`--event E-001` 还要给一个动作：`--add <制品>` / `--remove <制品>` / `--withdraw`")
    if args.withdraw and (args.add or args.remove):
        raise _cli.UsageError("`--withdraw` 与 `--add` / `--remove` 不能同时给")
    if args.dry_run and args.withdraw and args.event is None:
        raise _cli.UsageError("`--dry-run` 只对修订与撤回有意义")

    path, conn = _cli._open_app_db(args)
    try:
        session = _cli._require_identity(path, conn, store=args.store)
        store = _cli._open_mm_store(args)
        try:
            head = int(store.head)
            observed = _cli._fmt_pinned_at(store, head)
            store_id = _appdb().store_id(str(store.path))
            now = _now_text()
            if args.from_result is not None:
                record = _sign_new(args, store, head=head, observed=observed,
                                   store_id=store_id, now=now,
                                   signed_by=session.principal_id, conn=conn,
                                   session=session)
            elif args.withdraw:
                record = _withdraw(args, store, now=now, principal_id=session.principal_id,
                                   conn=conn, session=session)
            else:
                record = _revise(args, store, head=head, observed=observed, now=now,
                                 principal_id=session.principal_id, conn=conn,
                                 session=session)
        finally:
            store.close()
    finally:
        conn.close()

    if args.dry_run:
        # S-01：`--dry-run --json` 以前在**人读行之后**才打 JSON ⇒ `json.loads(stdout)` 失败。
        # 每个分支只在自己的 `--json` 里出声，人读行一律走 `_print_receipt`。
        if args.json:
            latest = record["versions"][-1]
            print(json.dumps(_receipt(record, dry_run=True), ensure_ascii=False,
                             sort_keys=True, separators=(",", ":")))
        else:
            _print_receipt(record, dry_run=True)
        return _cli.EXIT_OK

    if args.json:
        print(json.dumps(_receipt(record, dry_run=False), ensure_ascii=False,
                         sort_keys=True, separators=(",", ":")))
        return _cli.EXIT_OK
    _print_receipt(record, dry_run=bool(args.dry_run))
    return _cli.EXIT_OK


def _sign_new(args, store, *, head, observed, store_id, now, signed_by, conn, session):
    from sentidb import result as result_module

    if args.name is None:
        raise _cli.UsageError(
            "签新事件要给 `--name`：名字是给人指认它的东西（可以之后改，但签字时不能空着）")
    source = result_module.read_result(store, args.from_result,
                                       allow_stale=bool(args.allow_stale))
    if "event_id" not in source.synthetic:
        raise _cli.UsageError(
            f"`{source.name}` 不是候选制品：它没有合成列 `event_id`"
            "（候选由 `mm-events --into <名字>` 写出）")
    groups: dict[str, list[tuple[str, str]]] = {}
    for row in source.rows:
        digest = str(row.get("event_id") or "")
        if not digest:
            continue
        groups.setdefault(digest, []).append((str(row["kind"]), str(row["src_id"])))
    if not groups:
        raise _cli.UsageError(f"`{source.name}` 里没有候选（0 行）")
    digest = args.cluster
    if digest is None:
        if len(groups) != 1:
            listed = "、".join(f"{key}（{len(value)} 条）" for key, value in
                              sorted(groups.items(), key=lambda item: -len(item[1]))[:6])
            raise _cli.UsageError(
                f"`{source.name}` 里有 {len(groups)} 个候选，要用 `--cluster` 指定一个：{listed}")
        digest = next(iter(groups))
    if digest not in groups:
        listed = "、".join(sorted(groups)[:6])
        raise _cli.UsageError(
            f"`{source.name}` 里没有候选 {digest}：有 {len(groups)} 个（{listed}）")
    members = groups[digest]
    if args.dry_run:
        return {"event_id": eventstore.allocate_id(store), "name": args.name,
                "candidate_id": digest, "withdrawn": None,
                "versions": [{"version": 1, "artifact": "(dry-run)", "members": len(members),
                              "added": len(members), "removed": 0, "head": head,
                              "observed_at": observed, "signed_by": "（dry-run）",
                              "signed_at": now, "note": "签字"}]}
    record = eventstore.sign(store, members=members, name=args.name, candidate_id=digest,
                             signed_by=_name_of(conn, signed_by), head=head,
                             observed_at=observed, store_id=store_id, now=now)
    eventstore.rebuild_index(store)
    _audit(conn, session, "mm-event-sign", record=record,
           note=f"{record['event_id']} v1：{len(members)} 条成员（候选 {digest}）")
    return record


def _revise(args, store, *, head, observed, now, principal_id, conn, session):
    from sentidb import result as result_module

    def keys_of(name: str | None) -> list[tuple[str, str]]:
        if name is None:
            return []
        artifact = result_module.read_result(store, name,
                                           allow_stale=bool(args.allow_stale))
        return [(str(row["kind"]), str(row["src_id"])) for row in artifact.rows]

    add = keys_of(args.add)
    remove = keys_of(args.remove)
    if args.dry_run:
        record = eventstore.read_record(store, args.event)
        current = set(eventstore.member_keys(store, args.event))
        added = {pair for pair in add} - current
        removed = current & set(remove)
        final = (current | added) - removed
        print(f"# --dry-run：{record['event_id']} 现在 {len(current)} 条；"
              f"+{len(added)} / -{len(removed)} ⇒ {len(final)} 条（没有写任何东西）")
        for kind, src in sorted(added):
            print(f"  + {kind}/{src}")
        for kind, src in sorted(removed):
            print(f"  - {kind}/{src}")
        return {"event_id": record["event_id"], "name": record.get("name"),
                "withdrawn": None,
                "versions": [{"version": len(record["versions"]) + 1,
                              "artifact": "(dry-run)", "members": len(final),
                              "added": len(added), "removed": len(removed), "head": head,
                              "observed_at": observed, "signed_by": "（dry-run）",
                              "signed_at": now, "note": "dry-run"}]}
    record, changed = eventstore.revise(store, event_id=args.event, add=add,
                                        remove=remove,
                                        signed_by=_name_of(conn, principal_id),
                                        head=head, observed_at=observed, now=now)
    eventstore.rebuild_index(store)
    latest = record["versions"][-1]
    if not changed:
        # B-06：**判据来自 `revise` 的返回值**，不是 `note` 文本。用文本当哨兵时，
        # v2 之后"没变化"永远匹配不上 ⇒ 写出一次没发生的修订的审计行 + 假回执。
        if not args.json:
            print(f"# {record['event_id']} 没有变化（成员一条没动，不产生新版本，也不写审计）")
        return record
    _audit(conn, session, "mm-event-sign",
           note=(f"{record['event_id']} v{latest['version']}：{latest['note']}，"
                 f"共 {latest['members']} 条成员"))
    return record


def _withdraw(args, store, *, now, principal_id, conn, session):
    record = eventstore.read_record(store, args.event)
    if args.dry_run:
        print(f"# --dry-run：会撤回 {record['event_id']}（制品保留，之后不能再改）")
        return record
    record = eventstore.withdraw(store, event_id=args.event,
                                 by=_name_of(conn, principal_id), now=now,
                                 reason=args.reason)
    eventstore.rebuild_index(store)
    _audit(conn, session, "mm-event-sign",
           note=f"{record['event_id']} 撤回" + (f"：{args.reason}" if args.reason else ""))
    return record


# ---------------------------------------------------------------- `mm-event-list`


def _list_parser(sub) -> None:
    parser = sub.add_parser(
        "mm-event-list",
        help="列出签字过的事件 + **还没签过字的候选**（后者回答「有没有新东西我没确认」）",
        description="已签字事件：号 / 名字 / 最新版本 / 成员数 / 签字人 / **观测时间** / 是否撤回。\n"
                    "外加一节 **未签字的候选**：扫 `.results/*.manifest.json` 里 `mm-events` 写出的\n"
                    "候选制品，把**还没被任何事件签过**的摘要与成员数列出来——"
                    "这是「巡」的时候最想知道的那个问题。\n\n"
                    "`--rebuild` 按事件记录重建索引（索引本身是派生物）。读命令**不写审计**。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR", help="多模型库目录")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=_cli._APP_DB_HELP)
    parser.add_argument("--json", action="store_true", help="整份读数成一个 JSON")
    parser.add_argument("--rebuild", action="store_true",
                        help="按事件记录重建 `.events/index.json`（索引是派生物）")
    parser.set_defaults(handler=_cmd_list)


def _cmd_list(args: argparse.Namespace) -> int:
    path, conn = _cli._open_app_db(args)
    try:
        _cli._require_identity(path, conn, store=args.store)
        store = _cli._open_mm_store(args)
        try:
            if args.rebuild:
                eventstore.rebuild_index(store)
            index = eventstore.read_index(store)
            unsigned_report = eventstore.unsigned_candidates(store)
            unsigned = unsigned_report["candidates"]
            skipped_unsigned = unsigned_report["skipped"]
        finally:
            store.close()
    finally:
        conn.close()

    if args.json:
        print(json.dumps({"events": [dict(event_id=key, **value)
                                     for key, value in sorted(index.items())],
                          "unsigned": unsigned,
                          # B-02：读不了的候选制品**点名**，不许静默变成 0 组
                          "unsigned_skipped": skipped_unsigned},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return _cli.EXIT_OK
    rows = []
    for event_id, entry in sorted(index.items()):
        rows.append([event_id,
                     entry.get("name") or "未命名",
                     f"v{int(entry.get('version') or 1)}",
                     str(entry.get("members") or 0),
                     str(entry.get("signed_by") or "—"),
                     str(entry.get("observed_at") or "—"),
                     "已撤回" if entry.get("withdrawn") else "—"])
    if rows:
        for line in _cli._table(["event_id", "name", "version", "members", "signed_by",
                                 "observed_at", "withdrawn"], rows):
            print(line)
    else:
        print("# 还没有签字过的事件（`mm-event-sign --from <候选制品> --name …` 签第一个）")
    if unsigned:
        print(f"# 未签字的候选：{len(unsigned)} 组（扫 `.results/` 里的 `mm-events` 制品）")
        for entry in unsigned:
            print(f"#   {entry['candidate_id']}  {entry['members']} 条"
                  f"（来自 {'、'.join(entry['artifacts'][:3])}）")
        print("# 签字：`mm-event-sign --from <那份制品> --cluster <摘要> --name …`")
    else:
        print("# 未签字的候选：0 组（`mm-events --into` 之后这里会出现还没签的那几团）")
    for entry in skipped_unsigned:
        print(f"# ⚠ 有一份候选制品读不了：{entry['artifact']}（{entry['reason']}）"
              "——它不在上面的统计里")
    return _cli.EXIT_OK


# ---------------------------------------------------------------- `mm-event`（取成员）


def _event_parser(sub) -> None:
    parser = sub.add_parser(
        "mm-event",
        help="按事件号取成员（**只认签字过的事件**；撤回的拒、候选的拒并指向 `--from`）",
        description="按事件号取回成员列表（D-05 验收第 2 条）。\n\n"
                    "**只认已签字的事件**：候选摘要（成员键集的 sha256）在这里 ⇒ 3，并告诉你\n"
                    "用 `--from <候选制品>` 直接查候选、或先 `mm-event-sign` 签字。\n"
                    "已撤回的事件同样 ⇒ 3（消息里给撤回时间与人）。读命令**不写审计**。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR", help="多模型库目录")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=_cli._APP_DB_HELP)
    parser.add_argument("--of", default=None, metavar="kind/src_id",
                        help="**反查**：给一个实体，回答它属于哪些已签字事件"
                             "（一个实体可以属于多个事件，全列出来）")
    parser.add_argument("--event", required=False, default=None, metavar="E-001",
                        help="签字过的事件号（`E-001` 这种；**不是**候选摘要）")
    parser.add_argument("--version", type=int, default=None, metavar="N",
                        help="取哪一版（缺省最新版）")
    parser.add_argument("--json", action="store_true", help="成员成一行 JSON")
    parser.set_defaults(handler=_cmd_event)


def _cmd_event_of(args: argparse.Namespace) -> int:
    """`mm-event --of kind/src_id`：**反查事件归属**（B-9，人页「事件」页签的数据源）。"""
    text = str(args.of).strip()
    if "/" not in text:
        raise _cli.UsageError(
            f"`--of` 要写成 `kind/src_id`：收到 {text!r}"
            "（例如 `--of user/8f3a…`）")
    kind, src_id = text.split("/", 1)
    if not kind.strip() or not src_id.strip():
        raise _cli.UsageError(f"`--of` 的 kind 与 src_id 都不能为空：收到 {text!r}")

    path, conn = _cli._open_app_db(args)
    try:
        _cli._require_identity(path, conn, store=args.store)
        store = _cli._open_mm_store(args)
        try:
            found = eventstore.events_of(store, kind.strip(), src_id.strip())
        finally:
            store.close()
    finally:
        conn.close()

    if args.json:
        print(json.dumps({"kind": kind.strip(), "src_id": src_id.strip(),
                          "events": found}, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")))
        return _cli.EXIT_OK
    if not found:
        print(f"# {kind.strip()}/{src_id.strip()} 不在任何已签字事件里"
              "（候选未签字的不算——先 `mm-event-sign` 签字它才存在）")
        return _cli.EXIT_OK
    rows = [[item["event_id"], item.get("name") or "未命名",
             f"v{item['version']}", str(item.get("observed_at") or "—"),
             "已撤回" if item["withdrawn"] else "—",
             str(item.get("signed_by") or "—")] for item in found]
    for line in _cli._table(["event_id", "name", "version", "observed_at",
                             "withdrawn", "signed_by"], rows):
        print(line)
    # **多归属是常态不是错误**：v1 冻结后又签 v2、或两个事件都收了它。
    print(f"# 共 {len(found)} 条归属（一个实体可以属于多个事件/多个版本——这不是错误）")
    return _cli.EXIT_OK


def _cmd_event(args: argparse.Namespace) -> int:
    if args.of is not None:
        if args.event is not None:
            raise _cli.UsageError(
                "`--of` 与 `--event` 恰好给一个：前者是**反查**（实体 → 事件），"
                "后者是**取成员**（事件 → 成员）")
        return _cmd_event_of(args)
    if args.event is None:
        raise _cli.UsageError(
            "要给 `--event E-001`（取成员）或 `--of kind/src_id`（反查事件归属）")
    path, conn = _cli._open_app_db(args)
    try:
        _cli._require_identity(path, conn, store=args.store)
        store = _cli._open_mm_store(args)
        try:
            # **判定只有一份**：`_event_scope` 就是 `mm-relational --event` /
            # `mm-agg --event` 用的那个（未知号 / 候选摘要 / 已撤回都在那里拒，文案同一份）。
            _scope = _cli._event_scope(store, args.event)
            record = eventstore.read_record(store, args.event)
            members = (sorted(_scope["members"]) if args.version is None
                       else eventstore.member_keys(store, record["event_id"],
                                                   version=args.version))
            # B-08：回执/JSON/尾行都必须取**被查询的那一版**（不给才取最新版）。
            entry = (record["versions"][-1] if args.version is None else
                     next(item for item in record["versions"]
                          if int(item["version"]) == int(args.version)))
            # **墓碑是常态，不是错误**：签字之后某条内容被删了（墓碑），名单照样列出它，
            # 但必须标出来——否则读者会以为"这条还在库里"。
            from sentidb.identity import EntityKey as _EntityKey

            alive = {pair: store.get_row(_EntityKey(*pair)) is not None
                     for pair in members}
        finally:
            store.close()
    finally:
        conn.close()

    if args.json:
        print(json.dumps({"event_id": record["event_id"], "name": record.get("name"),
                          "version": int(entry["version"]),
                          "observed_at": entry.get("observed_at"),
                          "members": [{"kind": kind, "src_id": src,
                                       # S-04：JSON 也要带"在库里的状态"——D-05 的判据
                                       # 是"成员被删后仍列出并标出"，管理页靠这一格。
                                       "present": bool(alive[(kind, src)])}
                                      for kind, src in members]},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return _cli.EXIT_OK
    latest = entry                      # B-08：尾行说的是**被查询的那一版**
    for line in _cli._table(["kind", "src_id", "在库里的状态"],
                            [[kind, src, "活" if alive[(kind, src)] else "库里已删"]
                             for kind, src in members]):
        print(line)
    print(f"# {record['event_id']}「{record.get('name') or '未命名'}」v{latest['version']}："
          f"{len(members)} 条成员；观测于 {latest.get('observed_at') or '—'}"
          f"（签字 {latest['signed_by']} / {latest['signed_at']}）")
    return _cli.EXIT_OK


# ---------------------------------------------------------------- 小工具


def _appdb():
    from sentidb import appdb

    return appdb


def _now_text() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _name_of(conn, principal_id: int) -> str:
    from sentidb import appdb

    return appdb.principal_name(conn, int(principal_id)) or f"id={principal_id}"


def _audit(conn, session, command: str, *, note: str,
           record: dict | None = None) -> None:
    rows = None if record is None else int(record["versions"][-1]["members"])
    _cli._audit(conn, session, command, affected_rows=rows, note=note)
    conn.commit()


def _receipt(record: dict, *, dry_run: bool) -> dict:
    """回执的**唯一形状**（人读与 `--json` 同一份字段）。"""
    latest = record["versions"][-1]
    return {
        "event_id": record["event_id"], "name": record.get("name"),
        "version": int(latest["version"]), "artifact": str(latest["artifact"]),
        "members": int(latest["members"]), "added": int(latest["added"]),
        "removed": int(latest["removed"]),
        "observed_at": latest["observed_at"], "signed_by": latest["signed_by"],
        "signed_at": latest["signed_at"],
        "withdrawn": record.get("withdrawn"),
        "dry_run": bool(dry_run),
    }


def _print_receipt(record: dict, *, dry_run: bool) -> None:
    latest = record["versions"][-1]
    prefix = "（dry-run：没有写盘）" if dry_run else ""
    print(f"# {record['event_id']}「{record.get('name') or '未命名'}」"
          f"v{latest['version']}：{latest['members']} 条成员"
          f"（+{latest['added']} / -{latest['removed']}）；"
          f"观测于 {latest['observed_at']}{prefix}")
    if record.get("candidate_id"):
        print(f"# 候选摘要：{record['candidate_id']}（与事件号解耦：号给人，摘要给机器）")
    if record.get("withdrawn"):
        print(f"# 已撤回：{record['withdrawn']['at']} / {record['withdrawn']['by']}")
    if not dry_run:
        print(f"# 制品：{latest['artifact']}（冻结；修订会写新版本，不改这一份）")
