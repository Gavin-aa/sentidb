"""`mm-explain`：解释**真实的**检索计划 —— 没有 ANN 索引，这是一次暴力扫。

## 为什么这一条难（spec §1「为什么这条命令难，以及我怎么拍」）

doc 侧的 `explain` 解释的是 **ANN 索引**的计划（`nlist` / `nprobe` / `recall_target`）。
多模型库里这些词**一次都不出现**（`multimodel.py` 里零命中）：向量检索是**暴力扫** ——
`vector_top_k` 从活向量表里逐条算余弦，没有桶、没有探测、没有召回目标。

所以本命令**唯一**能解释的对象是"真实的暴力扫计划"：候选多少条、扫多少条、走不走区过滤、
比较多少次、维数多少。它的红线也只有一条：**只解释真的在做的事，每个数字现算** ——
既不打印一张写死的表（那正是 doc 侧那条命令的 docstring 明令禁止的），也不假装有一个
ANN 计划（那比没有更贵：它会让人以为"调大 nprobe 会更快"）。

## 每个数字的来源（判据 X-1..X-7 钉的就是下面这张表）

| 输出 | 来源 | 为什么它不会撒谎 |
|---|---|---|
| 维数 | `store.vector_space_dim` + `store.embedding_recorded` | 维度由**第一条向量**定（spec §5.1）：库里没有向量 ⇒ 读数就是 `None` ⇒ 打「暂不显示」，**不许**用 512 冒充 |
| 前 k | `-k` | — |
| 库里活向量 | `len(store.vector_live_rows())` | 与 `mm-stats --json` 的 `vector_live` **同一个读数**（X-1）；换一个库它就变 |
| 类型过滤 | 同一张活向量表按 `--kind` 数一遍 | `vector_top_k` 也是**先按 kind 筛、再打分**（`if kind is not None and key.kind != kind: continue` 排在打分之前）⇒ 裁掉的候选**真的**不会被算距离（X-3） |
| 区过滤 | `_mm_workspace_view` 的成员集 ∩ 候选 | 与 `mm-vector --workspace` 同一份权限与同一份成员集折叠；**顺序**也一样：先取全库 top-k，再筛区内的（`D-54`） |
| 比较次数 | 候选 × 维数 | 按"每个候选一次"算。内核会**跳过全零向量**（裁定②），所以这个数是上界——`--run` 时把引擎自己报的打分条数打出来，两个数不一致时**明说差在哪**，而不是让它看起来一样 |
| 约 N ms | `perf_counter` 围住**真跑的那一次** `vector_top_k` | **只有 `--run` 才出现**（X-5）：估算出来的时间就是"写死的表"。这个数来自命令自己的计时，不是 `mm-vector` 的历史读数 |

## 只读：一个 `recover="report"` 句柄

本命令**不取目录锁、不探维、不建段**（`_open_mm_store(..., recover="report")`，与
`mm-stats` 采集统计那一路**同一个句柄模式**）：X-6 钉的是"跑完 `head` 不变、`audit` 行数
不变"，而 report 模式连"懒建 0 字节 `<kind>.rows`"这件事都做不到（缺段返回
`_AbsentRowSegment`）。**不写审计**（读命令不写审计，`D-59` ⑧）。

⚠️ 代价：report 模式**不取锁** ⇒ 别的进程正在写时本命令不会退 2，而是读一份**已提交**的
快照（那正是"只读诊断"想要的）。六档码里的 2 因此今天走不到；映射仍在唯一的
`cli._report_error` 里，哪天改成取锁就会自然落 2 —— 这一格不写"不可能"，只写"走不到"。

## 退出码（spec §5 + README §3 的六档）

| 码 | 情况 |
|---|---|
| 0 | 跑通。**包括 0 条候选**：空库、kind 里没向量、区内没成员，都是**答案**，不是错误 |
| 1 | 库打不开（`--store` 不存在 / 身份不对 / 库记录了一个认不出的模型 ⇒ `_mm_corpus_embedding`） |
| 2 | 忙（见上：report 模式不取锁 ⇒ 今天走不到；码表仍走 `cli._report_error`） |
| 3 | `--similar` / `--vector` 都给或都不给、`--vector` 维度不符、kind 不存在、`-k` 负数、`--similar` 空串 |
| 4 | 库损坏（`Corrupt`，由开库那一处抛） |
| 5 | 版本不认识（`UnsupportedFormat`，同上） |

## 它**不**做什么（spec §8）

不做 ANN 计划（没有 ANN 索引）、不做 `--hints` / 索引建议（没有可选索引，建议什么？）、
不把"估算耗时"写成固定文案。
"""

from __future__ import annotations

import argparse
import json
import time
import unicodedata

from sentidb import cli

#: 输出的第一行：**红线**。X-2 钉的就是它（「没有 ANN 索引」+「暴力扫」两个串）。
#: 它同时是 `--json` 里的 `note`：脚本那条路也要能读到一个"这不是 ANN 计划"的字段。
NO_ANN_LINE = "没有 ANN 索引：这是一次暴力扫（逐条算距离）。下面每个数都是现算的。"

#: 区过滤那句**必须**解释顺序（X-4 钉的是这个串）。`mm-vector` 的口径是"先取全库
#: top-k，再筛区内的"（`D-54`，前端 P17 已经如实写过）——这里给的是**同一句**。
FILTER_AFTER_SORT = "过滤在排序之后"

#: 标签列宽（**显示宽度**：一个汉字占 2 列）。与 spec §4 的样张对齐——样张里
#: `库里活向量`（10 列）+ 1 个空格、`类型过滤`（8 列）+ 3 个空格都在第 11 列起算。
_LABEL_WIDTH = 11


def register(sub: "argparse._SubParsersAction") -> None:
    """把 `mm-explain` 挂进 CLI（注册点的约定见 `sentidb/mmcmd/__init__.py`）。

    `--store` 必填、**没有** `--embedding`：查询向量的模型**按库记录的那个**建
    （`_mm_corpus_embedding`，与 `mm-corpus-*` 同一处），因为换一个模型就是换一个向量
    空间、分数会全变而不报错。**没有** `--data-dir`（那是 doc 库的库域）。
    `--similar` / `--vector` 的二选一在 handler 里判：argparse 的互斥组对"都不给"没有
    话说，而"都不给"同样要 3（与 `mm-vector` 同一条）。
    """
    p = sub.add_parser(
        "mm-explain",
        help="解释**真实的**检索计划：没有 ANN 索引，这是一次暴力扫（每个数现算）",
        description="多模型库的**计划解释**：这条检索到底在扫什么、扫多少条。\n\n"
                    "doc 侧的 `explain` 解释 ANN 索引（nlist / nprobe / recall_target），\n"
                    "而多模型库**没有 ANN 索引** —— 向量检索是暴力扫。所以本命令只解释\n"
                    "**真的在做的事**：候选多少条、类型/区过滤裁掉多少、比较多少次、\n"
                    "维数多少。**每个数字都现算**，不打印写死的表。\n\n"
                    "查询来源**恰好一个**：`--similar TEXT`（模型按库记录的那个建）或\n"
                    "`--vector \"0.1, 0.2, …\"`（直接给，维度必须与库一致）。\n"
                    "两个都给 / 都不给 / 维度不符 / kind 不存在 ⇒ 3。\n\n"
                    "**不给 `--run` 就没有耗时**（估算出来的时间就是写死的表）；\n"
                    "给了才真跑一次 `vector_top_k`，耗时是那一次的实测。\n\n"
                    "`--workspace` **给了才生效**（不套当前区）：过滤在 top-k **之后**\n"
                    "（`D-54`）⇒ 区外成员会占掉 k 的名额，输出里如实说明顺序。\n\n"
                    "只读：不取目录锁、不建段、不写审计（`head` 与 `audit` 行数不变）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--store", required=True, metavar="DIR",
                   help="多模型库目录（schema.json 与三个投影都在这里；没有默认值）")
    p.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    p.add_argument("--similar", default=None, metavar="TEXT",
                   help="按文本算查询向量（模型按库记录的那个建；与 --vector 二选一）")
    p.add_argument("--vector", default=None, metavar="\"0.1, 0.2, …\"",
                   help="直接给查询向量（维度必须与库的向量空间一致；与 --similar 二选一）")
    p.add_argument("--kind", default=None, metavar="KIND",
                   help="只看这个 kind 的候选（不给 = 跨全部 kind；不认识 ⇒ 3）")
    p.add_argument("--workspace", default=None, metavar="WS_ID",
                   help="区内候选有多少（**给了才生效**；过滤在排序之后，D-54）")
    p.add_argument("-k", type=int, default=10, metavar="N",
                   help="这次检索要取前 N 条（缺省 10；`0` = 只数不列；负数 ⇒ 3）")
    p.add_argument("--run", action="store_true",
                   help="真跑一次 `vector_top_k` 并报实测耗时（不给就只算计划，不报耗时）")
    p.add_argument("--json", action="store_true",
                   help="只输出一行 JSON（与默认形态共用同一份读数）")
    p.set_defaults(handler=_cmd_mm_explain)


# ---------------------------------------------------------------- 小工具（显示宽度）


def _width(text: str) -> int:
    """显示宽度：汉字（East Asian `W`/`F`）占 2 列，其余 1 列（`_table` 之外的这张脸）。"""
    return sum(2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
               for char in text)


def _row(label: str, value: str, *, width: int = _LABEL_WIDTH) -> str:
    """`  标签      值`：按**显示宽度**补空格，于是汉字标签与 ASCII 标签的右边界对齐。"""
    return f"  {label}{' ' * max(1, width - _width(label))}{value}"


def _count(value: int) -> str:
    """计数一律带千分位（判据不许写死数字，人读也不该自己数位）。"""
    return f"{value:,}"


def _ms(value: float) -> str:
    """毫秒：< 1 ms 时给两位小数（0.0 会把"很快"读成"没测"）。"""
    return f"{value:.2f}" if value < 1 else f"{value:.1f}"


def _model_alias(recorded: str | None) -> str:
    """库记录的模型名 → 人能读的短名。**没记**就明说"没记"（老库口径，同 `mm-hybrid`）。"""
    if recorded is None:
        return "未记录（老库）"
    return {"HashingEmbedding": "hash", "BgeEmbedding": "bge"}.get(recorded, recorded)


def _dimension_text(dim: int | None, recorded: str | None) -> str:
    """「维数」那一行的右半边。**读不到就写「暂不显示」，不许编**（README §3 第 4 条）。"""
    if dim is None:
        return "暂不显示（库里还没有向量：向量空间由第一条向量定）"
    if recorded is None:
        return f"{dim}（库没记录模型（老库）：维度取自第一条向量）"
    return f"{dim}（库记录的是 {_model_alias(recorded)}({dim})）"


# ---------------------------------------------------------------- 计划：全是读数


def _query_vector(store, args: argparse.Namespace) -> tuple[list[float], str]:
    """这次查询的向量 + 它从哪来。**校验在这里，开库之后、算计划之前**。

    两条来源（与 `mm-vector` 同一套）：

    * `--vector`：直接给。**维度必须与库一致**——不一致是**用法错误（3）**，不是
      `vector_top_k` 的 `ValueError`（那会落 1，"去改输入"被读成"数据不对"）。
    * `--similar`：模型**按库记录的那个**建（`_mm_corpus_embedding`，与 `mm-corpus-*`
      **同一处**：模型选择只有一份实现）。**不猜**：换一个模型就换一个向量空间，
      分数会全变而不报错。

    ⚠️ `--similar` 即使不给 `--run` 也要**编码一次**：一份跑不起来的查询不该拿到一份
    计划（`mm-hybrid --explain` 的 docstring 已经付过这笔账）。
    """
    if args.vector is not None:
        vector = cli._parse_vector_argument(args.vector)
        source = f"--vector（直接给，{len(vector)} 维）"
    else:
        model = cli._mm_corpus_embedding(store)
        vector = [float(component) for component in model.embed([args.similar])[0]]
        recorded = store.embedding_recorded
        source = (f"--similar（库没记录模型（老库）：按 {type(model).__name__} 现算）"
                  if recorded is None else
                  f"--similar（库记录的是 {recorded}：按它现算）")
    dim = store.vector_space_dim
    if dim is not None and len(vector) != dim:
        raise cli.UsageError(
            f"查询向量有 {len(vector)} 维，而这个库的向量空间是 {dim} 维"
            f"（第一条向量定的，spec §5.1）——两套维度算出来的分是错的而不报错。"
            f"请按这个库的 {dim} 维给 --vector（或改用 --similar 让库记录的模型算）")
    if not any(component != 0.0 for component in vector):
        raise cli.UsageError(
            "查询向量是**零向量**：它没有方向，余弦相似度无定义（与 "
            "`storage/vector_index` 拒收零向量是同一条裁定）——静默按 0 分处理会让它"
            "看起来像『与所有东西都不像』")
    return vector, source


def _workspace_name(args: argparse.Namespace, ws_id: str) -> str:
    """区的**人能读的名字**（输出里给名字，不给 `ws_` 主码）。

    只读一行；权限与"这个区在不在这个库"已经由 `_mm_workspace_view` 判过（那一步不走
    第二份实现），这里只负责把名字取回来。取不到就退回主码——**不从输出里删掉这个区**。
    """
    from sentidb import appdb

    path, conn = cli._open_app_db(args)
    try:
        row = appdb.workspace_row(conn, ws_id, store_id=appdb.store_id(args.store))
    finally:
        conn.close()
    if row is None:
        return ws_id
    return f"{row['name']}"


def _build_plan(store, args: argparse.Namespace) -> tuple[dict, list[float]]:
    """把这次检索的**计划**读出来（一个数都不算"大概"）。

    返回 `(plan, query_vector)`；`plan` 里**没有**任何估算出来的时间——那个数只有
    `--run` 才有（X-5）。
    """
    vector, source = _query_vector(store, args)
    dim = store.vector_space_dim
    recorded = store.embedding_recorded
    kinds = store.kinds()
    if args.kind is not None and args.kind not in kinds:
        raise cli.UsageError(
            f"这个库没有 `{args.kind}` 这一类（有的是：{' / '.join(kinds)}）")

    # 候选：**活向量表**（墓碑与已删实体的向量不在里面，与 `vector_top_k` 同一个来源）。
    live = store.vector_live_rows()
    total_live = len(live)
    after_kind = (total_live if args.kind is None
                  else sum(1 for key in live if key.kind == args.kind))

    # 区过滤：**给了才生效**（不套 `current_workspace`：那会让"全库最像的 10 条"静默
    # 变成"某个区里最像的 10 条"）。区块里的数是"候选里有多少条在区内"——它是**上界**，
    # 因为真正的过滤发生在 top-k 之后（D-54），区外成员会占名额。
    ws_id = ws_name = None
    members = None
    in_workspace = None
    requested = args.workspace is not None
    if requested:
        # `_mm_workspace_view()` 回**三个**值：`(ws_id, 成员集, 取景锚)`。这里只要前两个
        # ——成员集已经按那个锚截断过了，本命令不报锚本身（计划的读数字段不变）。
        # ⚠️ 这一格曾经按两个解包，于是 `mm-explain --workspace` **整条命令退 1**
        # （`too many values to unpack (expected 2)`）：三次返回值是后来才加的，
        # 加的时候只改了 cli.py 里的调用点，漏了这里。两条例据
        # （`test_mm_explain.py::test_x4…` / `::test_the_region_without_members…`）
        # 一直是红的，红的正是这件事。
        ws_id, members, _pin = cli._mm_workspace_view(args)
        if members is not None:
            ws_name = _workspace_name(args, ws_id)
            in_workspace = sum(
                1 for key in live
                if (args.kind is None or key.kind == args.kind)
                and (key.kind, str(key.src_id)) in members)

    plan = {
        "store": str(store.path),
        "head": int(store.head),
        "dim": dim,
        "recorded": recorded,
        "k": args.k,
        "source": source,
        "kind": args.kind,
        "kinds": list(kinds),
        "live_vectors": total_live,
        "after_kind": after_kind,
        "workspace_requested": requested,
        "workspace": ws_id,
        "workspace_name": ws_name,
        "in_workspace": in_workspace,
        # 比较次数按**候选**算，不按区内的条数算：区过滤在排序之后，全库那批仍要逐条
        # 算距离（这正是用例「加了区过滤会不会快」的答案：不会）。
        "compared": after_kind,
        "comparisons": None if dim is None else after_kind * dim,
        "_members": members,
    }
    return plan, vector


def _run_scan(store, args: argparse.Namespace, plan: dict, vector: list[float]) -> None:
    """**真跑一次**（`--run`）：计时围住 `vector_top_k` 本体 + 区过滤，读数写回 `plan`。

    为什么调引擎而不是自己再扫一遍：自己写一份扫就是**第二份实现**，而"解释器"与"执行器"
    各扫一遍时，两个数字不一致什么都不会报（那正是本命令要消灭的那类假读数）。
    引擎自己会回答 `total`（打分了几条），这个数与计划的候选数**对得上才是同一次计划**。
    """
    started = time.perf_counter()
    hits, scored = store.vector_top_k(vector=vector, kind=args.kind, k=args.k)
    raw_hits = len(hits)
    members = plan["_members"]
    if members is not None:
        hits = [item for item in hits if (item[1].kind, str(item[1].src_id)) in members]
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    plan["elapsed_ms"] = elapsed_ms
    plan["scored"] = scored
    plan["hits"] = len(hits)
    plan["hits_unfiltered"] = raw_hits


# ---------------------------------------------------------------- 渲染


def _candidate_lines(plan: dict) -> list[str]:
    lines = [_row("库里活向量", f"{_count(plan['live_vectors'])} 条")]
    kind = plan["kind"]
    if kind is None:
        lines.append(_row("类型过滤", "没有 --kind ⇒ 全部 kind 一起找 ⇒ "
                                     f"{_count(plan['after_kind'])} 条"))
    else:
        lines.append(_row("类型过滤", f"只在 {kind} 里找 ⇒ "
                                     f"{_count(plan['after_kind'])} 条"))
    if not plan["workspace_requested"]:
        lines.append(_row("区过滤", "没有 --workspace ⇒ 不过滤（真要筛也是**"
                                    f"{FILTER_AFTER_SORT}**：先取全库前 k，再筛区内的）"))
    elif plan["workspace_name"] is None:
        # `--workspace main`：主工作区**就是全库**（不入表）⇒ 不过滤。
        lines.append(_row("区过滤", "主工作区 = 全库（不过滤；真要筛也是**"
                                    f"{FILTER_AFTER_SORT}**：先取全库前 k，再筛区内的）"))
    else:
        lines.append(_row(
            "区过滤",
            f"「{plan['workspace_name']}」⇒ {_count(plan['in_workspace'])} 条"
            f"（**{FILTER_AFTER_SORT}**：先取全库前 k，再筛区内的）"))
    return lines


def _workload_lines(plan: dict) -> list[str]:
    dim = plan["dim"]
    compared = plan["compared"]
    if dim is None:
        lines = [_row("比较次数", "暂不显示（库里还没有向量：一条向量都没有，就没有距离要算）")]
    elif compared == 0:
        lines = [_row("比较次数", "0 次（没有候选：不用算距离）")]
    else:
        lines = [_row(
            "比较次数",
            f"{_count(compared)} × {dim} = {_count(plan['comparisons'])} 次浮点乘加"
            "（按『每个候选一次』算；内核会跳过全零向量）")]
    if "elapsed_ms" in plan:
        lines.append(_row(
            "实测耗时",
            f"约 {_ms(plan['elapsed_ms'])} ms（--run 本次实测：真跑一次 `vector_top_k`）"))
        scored, hits = plan["scored"], plan["hits"]
        if scored == compared:
            lines.append(_row("引擎读数", f"打分 {_count(scored)} 条 / 命中 {_count(hits)} 条"
                                          "（与上面的候选数对得上）"))
        else:
            skip = compared - scored
            lines.append(_row(
                "引擎读数",
                f"打分 {_count(scored)} 条 / 命中 {_count(hits)} 条"
                f"（比候选少 {_count(skip)} 条：全零向量没有方向，内核跳过、不算距离）"))
        # spec §2 的第三个问题「这条明明很像却没进前 10」：名额先给了全库，区只筛后来的。
        unfiltered = plan["hits_unfiltered"]
        if unfiltered != hits:
            lines.append(_row(
                "区外占用",
                f"全库前 {_count(unfiltered)} 条里只有 {_count(hits)} 条在区内——"
                f"其余 {_count(unfiltered - hits)} 个名额被区外成员占掉了（D-54）"))
    return lines


def _next_step_lines(plan: dict) -> list[str]:
    """「下一步」：教用户**这条读数之后该做什么**（X-7 在空库那一格钉的就是它）。

    三个"0 条候选"各自有出路，混成一句会让用户拿着"库里没有向量"的答案去改 `--kind`。
    """
    if plan["live_vectors"] == 0:
        return ["  这个库里还没有向量：先把语料灌进去（`mm-corpus-add`，或 loader 批量建库），"
                "再回来看这份计划。",
                "  0 条候选不是错误：库是空的，所以没有距离要算。"]
    if plan["after_kind"] == 0:
        return [f"  「{plan['kind']}」这个 kind 里没有活向量（库里 "
                f"{_count(plan['live_vectors'])} 条都在别的 kind）：换一个 --kind，"
                "或先给这个 kind 入库。"]
    if plan["workspace"] is not None and plan["in_workspace"] == 0:
        return [f"  「{plan['workspace_name']}」里没有候选：换一个区，或不给 --workspace。",
                f"  注意{FILTER_AFTER_SORT}（D-54）：前 k 个名额先被全库占走，"
                "区里没有成员就什么都不剩。"]
    lines = ["  想更快：收窄 --kind（它真的裁候选：先按 kind 筛、再打分）；"
             "或等 v2 的 ANN 索引（尚未排期）。"]
    if plan["workspace"] is not None:
        # 顺序那句话**只有一处来源**（`FILTER_AFTER_SORT`）：两处各写一份，哪天
        # 只改对一处，输出就会自己和自己打架，而两条判据都还是绿的。
        lines.insert(0, f"  --workspace 不省时间：{FILTER_AFTER_SORT}，全库那批仍要逐条"
                        "算距离；它只决定 k 个名额里谁能留下。")
    return lines


def _render(plan: dict) -> list[str]:
    """人读形态。**第一行是红线**，之后每一行都能指回一个读数（见模块 docstring 的表）。"""
    lines = [NO_ANN_LINE, "", "查询："]
    # 这一份读数属于哪个库的哪个提交点：没有它，数字换个库就复现不出来（README §3 第 4 条）。
    lines.append(_row("库路径", f"{plan['store']}（head {plan['head']}）"))
    lines.append(_row("维数", _dimension_text(plan["dim"], plan["recorded"])))
    lines.append(_row("前 k", str(plan["k"])))
    lines.append(_row("查询来源", plan["source"]))
    lines.append("候选：")
    lines.extend(_candidate_lines(plan))
    lines.append("工作量：")
    lines.extend(_workload_lines(plan))
    lines.append("下一步：")
    lines.extend(_next_step_lines(plan))
    return lines


def _json_payload(plan: dict) -> dict:
    """`--json` 的形态：与默认形态**共用同一份读数**（不另算一遍，否则两个形态会分叉）。

    时间只在真跑过之后才出现（`elapsed_ms` **没有键**时就是"没跑"）：给一个 `0.0` 或
    `null` 都会让脚本读成"测过了、很快"。
    """
    payload = {
        "ann_index": False,
        "scan": "brute_force",
        "note": NO_ANN_LINE,
        "filter_order": "top_k_then_workspace",
        "filter_order_note": FILTER_AFTER_SORT,
        "store": plan["store"],
        "head": plan["head"],
        "dimension": plan["dim"],
        "dimension_recorded": plan["recorded"],
        "k": plan["k"],
        "query_source": plan["source"],
        "kind": plan["kind"],
        "kinds": plan["kinds"],
        "candidates": {
            "live_vectors": plan["live_vectors"],
            "after_kind": plan["after_kind"],
            "workspace_requested": plan["workspace_requested"],
            "workspace": plan["workspace"],
            "workspace_name": plan["workspace_name"],
            "in_workspace": plan["in_workspace"],
            "compared": plan["compared"],
        },
        "comparisons": plan["comparisons"],
    }
    if "elapsed_ms" in plan:
        payload["elapsed_ms"] = plan["elapsed_ms"]
        payload["scored"] = plan["scored"]
        payload["hits"] = plan["hits"]
        payload["hits_unfiltered"] = plan["hits_unfiltered"]
    return payload


# ---------------------------------------------------------------- handler


def _cmd_mm_explain(args: argparse.Namespace) -> int:
    """`mm-explain`：解释这次检索**真实的**暴力扫计划（spec §4 的每一行都指得回来源）。

    顺序是承重的：

    1. **参数**（`--similar`/`--vector` 二选一、`-k` 非负）在**开库之前**判 —— 与
       `mm-vector` 同一条：坏参数与库里的数据无关，先撞开库只会把话埋进无关的 I/O 里；
    2. **开库**只有 `cli._open_mm_store` 一个入口（`recover="report"`，只读）；
    3. **算计划**（读数）；
    4. `--run` 才真跑一次并计时 —— 不跑就**没有**耗时那一行（X-5）。
    """
    if (args.similar is None) == (args.vector is None):
        raise cli.UsageError(
            "`--similar`（按文本算向量）与 `--vector`（直接给向量）**恰好给一个**："
            "两个都不给就没有查询方向，两个都给时『用哪个』是猜的")
    if args.similar is not None and not args.similar.strip():
        raise cli.UsageError("--similar 不能是空串（空文本没有方向）")
    if args.k < 0:
        raise cli.UsageError(f"-k 不能是负数：收到 {args.k}（`0` = 只数不列）")

    # 只读句柄：不取目录锁、不探维、不建段（见模块 docstring 的"只读"一节）。
    store = cli._open_mm_store(args, recover="report")
    try:
        plan, vector = _build_plan(store, args)
        if args.run:
            _run_scan(store, args, plan, vector)
    finally:
        store.close()

    if args.json:
        # `--json` ⇒ **只有** JSON（`json.loads(stdout)` 必须整体成功；与 `mm-stats` 同一纪律）
        print(json.dumps(_json_payload(plan), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")))
        return cli.EXIT_OK
    for line in _render(plan):
        print(line)
    return cli.EXIT_OK
