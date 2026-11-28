"""`mm-rekey`：**换身份**——把一片 X 的键集投影成一片 Y 的键集（T-01）。

## 它补的是哪一格

D-01 的验收第一条是"事件 → 参与者 → 他们写的东西"，而这条链的**第二环**是断的：
一片"回答"的键集要变成一片"用户"的键集，才能接着走图或者再查。`--join author` 能把
用户列拼进宽表，但**行身份仍然是回答**，所以拼出来的东西喂不进 `mm-graph --among`。

这不是形状问题，是**身份**问题：需要一个"把一片东西的行身份换成另一类实体"的算子。

## 只做正向，反向不在这里

* **正向**（本命令）：一条内容 → 它的作者。这是"投影"，一次查表就能给。
* **反向**（这个人写了什么）：**已经有别的路**——`mm-relational --kind answer
  --among people --among-via author_id`（键集约束，行仍然来自库里）。把它也塞进本命令
  会让"换身份"和"用键集筛行"变成同一件事，而那正是 D-01 把 `--from` / `--among`
  分开时要避免的混淆。

## 悬空必须报出来（而且默认一条都不写）

真库上一定有"回答的作者没有 user 行"（没采到、或被删成墓碑）。这时**不许静默丢**：
默认 ⇒ **3**，消息给**条数 + 去重后的键数 + 举两个例子**；确认接受才加 `--drop-missing`。
这与 `mm-export --from-ids` 的 `--allow-missing` 是同一条纪律：默认宁停不混——
一份"少了 3 个人但长得一模一样"的键集，下游是查不出来的。

## 去重但保序

10 条回答来自 3 个人 ⇒ **3 个键**（不是 10 个）；顺序是**源行里第一次出现**的顺序
（与 `--from-ids` 的"按名单顺序"同一格）。这样"取前 5 个作者"与源里的先后一致。

## 不做 `url_token` 的二次解析

`--via` 的值必须是目标 kind 的**主码**。`mm-graph --seed` 那种"先按主码、再线性扫
`url_token`"是为**单值**输入设计的；对 412 行会退化成 412 × 12 万次比较。要按
`url_token` 换，先用 `mm-relational --select` 把那列换成主码再进来——不猜。
"""

from __future__ import annotations

import argparse
import json

from sentidb.storage.segment_kind import UsageError

#: 举例时最多列几个悬空键（消息要有用，但不能是一屏）。
EXAMPLES = 2

#: 一个键在输出行里的显示列（目标 kind 有这一列才有）。
DISPLAY_COLUMN = "url_token"


def register(sub) -> None:
    """把 `mm-rekey` 注册进 `sub`（约定见 `sentidb/mmcmd/__init__.py`）。"""
    from sentidb import cli

    p = sub.add_parser(
        "mm-rekey",
        help="换身份：把一片 X 的键集投影成一片 Y 的键集（只读库、只写制品）",
        description=(
            "**换的是行身份**：源制品里每一行的某一列写着目标实体的主码，本命令把那一列\n"
            "去重、按首次出现保序、逐个回库确认对端还在，产出一份 `origin=keys` 的键集。\n"
            "**只做正向**（内容 → 作者）。反向（这个人写了什么）请用\n"
            "`mm-relational --kind answer --among <键集> --among-via author_id`。\n"
            "**悬空默认报错**：有键在库里没有活行 ⇒ 3，消息给条数与两个例子（一条都不写）；\n"
            "确认接受才加 `--drop-missing`。\n"
            "**只读**：不写审计、不提交、不建段（`--into` 只往 `<store>/.results/` 写）。"),
        epilog=(
            "例：mm-rekey --store ./mm --from answers --via author_id --kind user --into people\n"
            "退出码：0 跑通（含 0 个键）；3 参数不合规（via 列不存在 / 主码写法不对 /\n"
            "悬空且没给 --drop-missing）；1/2/4/5 库打不开/忙/损坏/版本不认识。"))
    p.add_argument("--store", required=True, metavar="DIR",
                   help="多模型库目录（只读：report 模式打开，不取锁、不写盘）")
    p.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    p.add_argument("--from", dest="from_result", required=True, metavar="NAME",
                   help="源制品（`mm-relational --into` 写出来的那一份）")
    p.add_argument("--via", required=True, metavar="列",
                   help="源制品里**写着目标主码**的那一列（准确列名：`author_id` 或 "
                        "`answer.author_id`；不认缩写）")
    p.add_argument("--kind", required=True, metavar="KIND",
                   help="目标实体类型（如 `user`）")
    p.add_argument("--into", default=None, metavar="NAME",
                   help="把键集写成制品（已存在 ⇒ 3，加 --force 覆盖）")
    p.add_argument("--force", action="store_true", help="制品已存在时覆盖它")
    p.add_argument("--drop-missing", dest="drop_missing", action="store_true",
                   help="对端不存在的键**丢掉**（默认 ⇒ 3，一条都不写）")
    p.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                   help="接受『源制品是在旧版本上算的』（默认 ⇒ 3）")
    p.add_argument("--json", action="store_true", help="只输出一行 JSON")
    p.set_defaults(handler=_cmd_mm_rekey)


def _cli():
    """延迟 import `cli`：本模块由 `cli._build_parser()` 反向导入，模块级 import 会成环。"""
    from sentidb import cli

    return cli


def _via_column(via: str, source) -> str:
    """`--via` → 制品里真的那一列（去 `kind.` 前缀）。不在里面 ⇒ **3 并列出可用的列**。"""
    text = str(via).strip()
    bare = text.split(".")[-1]
    if bare in source.columns or bare == "src_id":
        return bare
    raise UsageError(
        f"`--via {via}`：这份制品里没有这一列（制品 `{source.name}` 的列："
        f"{' / '.join(source.columns) or '（没有数据列）'}）——换身份只认**准确列名**"
        "（不认 `author` 这种缩写：猜一个等于替数据说它有一个不存在的列）")


def _cmd_mm_rekey(args: argparse.Namespace) -> int:
    """`mm-rekey` 的 handler：源制品 → 去重保序 → 回库确认对端 → 键集。"""
    cli = _cli()
    from sentidb import result as result_module
    from sentidb.identity import EntityKey

    target = str(args.kind)
    store = cli._open_mm_store(args, recover="report")
    try:
        if target not in store.kinds():
            raise UsageError(
                f"这个库没有 `{target}` 这一类（有的是：{' / '.join(store.kinds())}）")
        source = result_module.read_result(store, args.from_result,
                                           allow_stale=bool(args.allow_stale))
        if source.origin == "groups":
            raise UsageError(
                f"这份制品是分组表（origin=groups）：它的行是『某一组』，没有可换的身份。"
                f"换身份要一份 origin=rows 的制品（例如 `mm-relational --into …`）")
        column = _via_column(args.via, source)

        keys: list = []
        seen: set = set()
        no_value = 0
        bad: list[str] = []
        for row in source.rows:
            value = row.get(column)
            if value is None:
                no_value += 1
                continue
            try:
                key = EntityKey(target, value)
            except ValueError as exc:
                bad.append(str(value))
                continue
            if key.src_id in seen:
                continue
            seen.add(key.src_id)
            keys.append(key)
        if bad:
            shown = "、".join(repr(item) for item in bad[:EXAMPLES * 2]) or "—"
            raise UsageError(
                f"`--via {column}` 里有 {len(bad)} 个值不是 `{target}` 的合法主码：{shown}"
                f"（真正的原因见下一条）——本命令**不做 `url_token` 的二次解析**："
                "要按主页标识换，请先用 `mm-relational --select` 把那一列换成主码")
        source_rows = len(source.rows)

        kept: list[dict] = []
        missing: list = []
        for key in keys:
            row = store.get_row(key)
            if row is None:
                missing.append(key)
                continue
            values = {}
            token = row.get(DISPLAY_COLUMN)
            if token is not None:
                values[DISPLAY_COLUMN] = token
            kept.append({"kind": target, "src_id": str(key.src_id), **values})

        if missing and not args.drop_missing:
            examples = "、".join(f"{target}/{key.src_id}" for key in missing[:EXAMPLES])
            raise UsageError(
                f"`--via {column}`：去重后 {len(keys)} 个键里有 {len(missing)} 个在库里"
                f"没有 `{target}` 的活行（例如 {examples}）—— **一条都不写**："
                "一份『少了 3 个人但长得一模一样』的键集，下游是查不出来的。"
                "确认接受缺这几个人，请加 `--drop-missing`（丢掉的条数与例子会写进输出）")

        manifest = {"source": source.name, "via": column, "target": target,
                    "source_rows": source_rows, "no_value": no_value,
                    "keys": len(keys), "missing": len(missing), "written": len(kept)}
        if args.into is not None:
            columns = (DISPLAY_COLUMN,) if any(DISPLAY_COLUMN in row for row in kept) else ()
            result_module.write_result(
                store, command="mm-rekey", name=str(args.into), origin="keys",
                rows=kept, columns=columns, synthetic=(),
                argv={"from": source.name, "via": column, "kind": target,
                      "drop_missing": bool(args.drop_missing)},
                force=bool(args.force),
                from_name=source.name,
                from_digest=(source.manifest.get("result") or {}).get("digest"))

        if args.json:
            print(json.dumps({**manifest,
                              "rows": [{"kind": row["kind"], "src_id": row["src_id"],
                                        **({DISPLAY_COLUMN: row[DISPLAY_COLUMN]}
                                           if DISPLAY_COLUMN in row else {})}
                                       for row in kept]},
                             ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
            return cli.EXIT_OK

        rows = [[row["kind"], row["src_id"], row.get(DISPLAY_COLUMN, "—")] for row in kept]
        for line in cli._table([target, "src_id", DISPLAY_COLUMN], rows):
            print(line)
        print(f"# 源 {source_rows} 行 → 去重 {len(keys)} 个 {target} 键"
              + (f" → 丢 {len(missing)} 个没有对端" if missing else
                 f" → 对端都在（{len(kept)} 个）")
              + (f" → 写 {len(kept)} 行" if args.into is not None else ""))
        if no_value:
            print(f"# {no_value} 行的 `{column}` 是 null（这一行没有这一格，不是"
                  "『对端不存在』）")
        if missing:
            examples = "、".join(f"{target}/{key.src_id}" for key in missing[:EXAMPLES])
            print(f"# 丢掉 {len(missing)} 个没有对端的键（--drop-missing）：{examples}")
        print("# 换身份只做**正向**（内容 → 作者）；反向请用 "
              "`mm-relational --kind … --among … --among-via`")
        return cli.EXIT_OK
    finally:
        store.close()
