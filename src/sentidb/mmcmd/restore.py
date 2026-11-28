"""`mm-restore`：把一份**快照目录**恢复成一个能用的库（T-25）。

## 恢复为什么不是"拷过去就行"

`mm-snapshot` 的快照带着 `SNAPSHOT.json`，`MultiModelStore.__init__` 见到它就**强制**
`recover="report"` 并禁写（spec-1 §8.1 裁定③）——那是为了"按缺省打开一份快照也不会截掉
活库字节"。代价是：**快照本身不能被 `mm-*` 当库用**。恢复要做两件事：

1. 把快照的文件拷到目标目录，**并删掉 `SNAPSHOT.json`**（否则目标仍是"只读快照"）；
2. **重建派生索引**（`idx-*.btree`）：快照不拷索引（`mm-snapshot` 的输出里写着这一点），
   不重建的话每次读都退化成扫描——**"拷过去了但慢十倍"不是恢复**。

## 三条表态（都写进成功输出）

* **`store_id` 会变**（按绝对路径算）⇒ 恢复出来的是"**同一份数据、另一个库身份**"。
  伪装成源库会让"这份制品是哪份库算的"永远答不准；
* **重建的代价要说出来**：条目数 + 耗时，否则用户以为恢复是瞬时的；
* **`--force` 只覆盖快照自己的文件**：目标里的陌生文件**一个都不删**（那是别人的东西）。

## 门与留痕

恢复**替换一个库** ⇒ **admin 门 + 一行审计**（写**当前** `app.db`，因为快照里的
`app.db` 属于另一个库身份）。`--dry-run` 不写盘、不写审计。
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

from sentidb import appdb
from sentidb import cli as _cli
from sentidb.multimodel import SNAPSHOT_MARKER


def register(sub) -> None:
    parser = sub.add_parser(
        "mm-restore",
        help="从快照目录恢复一个能用的库（删 SNAPSHOT.json + 重建索引）",
        description="把 `mm-snapshot` 写出的快照恢复成一个**能直接跑命令**的库。\n\n"
                    "恢复做三件事：① 拷快照文件；② 删掉目标里的 `SNAPSHOT.json`"
                    "（它在 ⇒ 目标被当成只读快照）；③ **重建派生索引**并报出条目数与耗时"
                    "（快照不带索引，不重建就是「拷过去了但慢十倍」）。\n\n"
                    "**`store_id` 会变**（按绝对路径算）：恢复出来的是「同一份数据、另一个"
                    "库身份」。这是有意的——伪装成源库会让「这份制品是哪份库算的」永远答不准。\n\n"
                    "`--force`：目标非空时允许覆盖，但**只覆盖快照自己的文件**；目标里的陌生"
                    "文件一个都不删。`--dry-run`：列出会拷哪些文件、重建会做什么、"
                    "目标已存在时怎么处理，**一个字节都不写**。\n\n"
                    "门与留痕：**admin**；审计写**当前** `app.db`（一行）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="当前的多模型库目录（用它做身份与审计；不是恢复目标）")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=_cli._APP_DB_HELP)
    parser.add_argument("--from", dest="from_dir", required=True, metavar="DIR",
                        help="快照目录（含 `SNAPSHOT.json` 的那个）")
    parser.add_argument("--to", dest="to_dir", required=True, metavar="DIR",
                        help="恢复到哪个目录（可以还不存在）")
    parser.add_argument("--force", action="store_true",
                        help="目标非空时允许覆盖（**只覆盖快照自己的文件**，不删陌生文件）")
    parser.add_argument("--no-rebuild", action="store_true",
                        help="跳过索引重建（读会退化成扫描；输出里会警告）")
    parser.add_argument("--json", action="store_true", help="回执成一行 JSON")
    parser.add_argument("--dry-run", action="store_true",
                        help="只列出会做什么：拷哪些文件、重建会做什么、目标怎么处理")
    parser.set_defaults(handler=_cmd_mm_restore)


def _cmd_mm_restore(args: argparse.Namespace) -> int:
    source = Path(args.from_dir).expanduser().resolve()
    target = Path(args.to_dir).expanduser().resolve()

    if not source.is_dir():
        raise _cli.UsageError(
            f"`--from` 不是一个目录：{source} —— 要给 `mm-snapshot` 写出来的那个快照目录")
    if not (source / SNAPSHOT_MARKER).is_file():
        raise _cli.UsageError(
            f"`--from` 不是快照目录：{source} 里没有 `{SNAPSHOT_MARKER}`"
            "（普通库目录请直接用 `--store`，不要恢复）")
    if target == source:
        raise _cli.UsageError(f"`--to` 与 `--from` 是同一个目录：{target}")
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise _cli.UsageError(
            f"`--to` 与 `--from` 不能互相包含：{source} / {target}"
            "（在快照里恢复会把快照改成半份库；包含快照会把它删掉）")
    if target.exists() and not target.is_dir():
        raise _cli.UsageError(f"`--to` 已存在且不是一个目录：{target}")

    files = sorted(path for path in source.rglob("*") if path.is_file())
    payload = [path for path in files if path.name != SNAPSHOT_MARKER]
    owned = {path.relative_to(source) for path in payload}
    strangers: list[Path] = []
    if target.is_dir():
        for path in target.rglob("*"):
            if path.is_file() and path.relative_to(target) not in owned:
                strangers.append(path.relative_to(target))
    non_empty = target.is_dir() and any(target.iterdir())
    total_bytes = sum(path.stat().st_size for path in payload)

    # ------------------------------------------------------------ 门（**dry-run 也过**）
    #
    # S-13 / 2026-11-15 裁决：`--dry-run` **不许绕门**。理由不是"安全第一"，是**信息级
    # 权限**：dry-run 会告诉你"会拷哪些文件、目标是哪个目录、里面有几个人"，这些**本身
    # 就是信息**，而权限检查的对象是"你能知道什么"，不是"你能做什么"。
    # 与 `decisions.md` 同一条：权限表是**命令 × 角色**，不许退化成**命令 × 模式 × 角色**。
    path, conn = _cli._open_app_db(args)
    try:
        session = _cli._require_identity(path, conn, store=args.store)
        _cli._require_admin(conn, session.principal_id, command="mm-restore",
                            mode="恢复一个库")
        if args.dry_run:
            return _dry_run(args, source, target, payload, strangers, non_empty,
                            total_bytes)

        # -------------------------------------------------------- 真正的恢复
        if non_empty and not args.force:
            raise _cli.UsageError(
                f"`--to` 必须是一个空目录：{target} 里已经有文件 —— 加 `--force` 才会覆盖"
                "（**只覆盖快照自己的文件**，目标里的陌生文件不会被删）")
        target.mkdir(parents=True, exist_ok=True)
        for relative in sorted(owned):
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, destination)
        # 标记必须删掉：留着它，目标库就是"只读快照"，一条命令都跑不了。
        marker = target / SNAPSHOT_MARKER
        if marker.is_file():
            marker.unlink()

        rebuild_entries = None
        rebuild_seconds = None
        if not args.no_rebuild:
            started = time.monotonic()
            store = _cli._open_mm_store(
                argparse.Namespace(store=str(target), app_db=args.app_db,
                                   recover="report"))
            try:
                rebuild_entries = int(store.rebuild_indexes())
                head = int(store.head)
                kinds = store.kinds()
                live = {kind: store.live_rows(kind) for kind in kinds}
            finally:
                store.close()
            rebuild_seconds = time.monotonic() - started
        else:
            store = _cli._open_mm_store(
                argparse.Namespace(store=str(target), app_db=args.app_db,
                                   recover="report"))
            try:
                head = int(store.head)
                kinds = store.kinds()
                live = {kind: store.live_rows(kind) for kind in kinds}
            finally:
                store.close()
        target_id = appdb.store_id(str(target))
        source_id = appdb.store_id(str(source))
        _cli._audit(
            conn, session, "mm-restore", affected_rows=None,
            note=(f"从 {source} 恢复到 {target}（{len(owned)} 个文件、"
                  f"{total_bytes} 字节；重建索引={not args.no_rebuild}；"
                  f"store_id {source_id} → {target_id}）"))
        conn.commit()
    finally:
        conn.close()

    if args.json:
        print(json.dumps({
            "restored_to": str(target), "from": str(source),
            "files": len(owned), "bytes": int(total_bytes),
            "strangers_kept": [str(item) for item in strangers],
            "store_id": target_id, "source_store_id": source_id,
            "head": head,
            "live_rows": {kind: int(count) for kind, count in live.items()},
            "rebuild": ({"entries": rebuild_entries,
                         "seconds": round(rebuild_seconds, 3)}
                        if rebuild_entries is not None else None),
            "dry_run": False,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return _cli.EXIT_OK

    print(f"# 恢复完成：{target}")
    print(f"# 源快照：{source}（{len(owned)} 个文件、{total_bytes} 字节）")
    print(f"head：{head}")
    for kind in kinds:
        print(f"活行 {kind}：{live[kind]}")
    if rebuild_entries is not None:
        print(f"# 索引已重建：{rebuild_entries} 个条目，耗时 {rebuild_seconds:.2f} 秒"
              "（快照不带派生索引；不重建的话每次读都退化成扫描）")
    else:
        print("# ⚠ 索引**没有**重建（`--no-rebuild`）：读会退化成全表扫描、答案不变；"
              "要补就再跑一次不带 `--no-rebuild` 的恢复，或直接 `mm-rebuild`")
    print(f"# store_id：{target_id}（与快照的 {source_id} **不同**）——"
          "恢复出来的是「**同一份数据、另一个库身份**」。"
          "这不是缺陷：store_id 按绝对路径算，伪装成源库会让"
          "「这份制品是哪份库算的」永远答不准")
    print("# `SNAPSHOT.json` 已删掉：那份标记会让目标被当成**只读快照**（一条命令都跑不了）")
    if strangers:
        print(f"# 目标里原有的陌生文件 {len(strangers)} 个，一个都没动："
              f"{'、'.join(str(item) for item in strangers[:3])}"
              + ("…" if len(strangers) > 3 else ""))
    print("# 下一步：这个库要配自己的 app.db（`mm-account --init` + `mm-login`）——"
          "同一个 app.db 的 session 绑的是**库身份**，打不开另一个 store_id")
    return _cli.EXIT_OK


def _dry_run(args, source: Path, target: Path, payload: list[Path],
             strangers: list[Path], non_empty: bool, total_bytes: int) -> int:
    print(f"# --dry-run：会把 {source} 恢复成 {target}")
    print(f"# 会拷 {len(payload)} 个文件、{total_bytes} 字节：")
    for path in payload[:8]:
        print(f"  · {path.relative_to(source)}")
    if len(payload) > 8:
        print(f"  … 还有 {len(payload) - 8} 个")
    print(f"# 会删掉目标里的 `{SNAPSHOT_MARKER}`（它在 ⇒ 目标被当成只读快照）")
    if non_empty:
        if args.force:
            print("目标非空：`--force` 会给过了——**只覆盖快照自己的文件**，"
                  f"目标里 {len(strangers)} 个陌生文件不会被删")
        else:
            print("目标非空且**没有** `--force`：真的跑会退 3"
                  "（加 `--force` 只覆盖快照自己的文件）")
    if args.no_rebuild:
        print("# 不会重建索引（`--no-rebuild`）：读会退化成扫描")
    else:
        print("# 会重建派生索引（`idx-*.btree`）——快照不带索引，"
              "不重建就是「拷过去了但慢十倍」；耗时取决于活行数")
    print("# store_id 会变：恢复出来的是「同一份数据、另一个库身份」")
    print("# 没有写盘（目标目录、快照目录、app.db 都没有动）")
    if args.json:
        print(json.dumps({
            "restored_to": str(target), "from": str(source),
            "files": len(payload), "bytes": int(total_bytes),
            "strangers_kept": [str(item) for item in strangers],
            "rebuild": not args.no_rebuild, "dry_run": True,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return _cli.EXIT_OK
