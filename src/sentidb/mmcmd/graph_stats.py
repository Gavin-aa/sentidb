"""`mm-graph-stats`：图上的三项**读数**（度数 / 连通分量 / 社群划分）。

## 形状（`docs/superpowers/decisions.md` 的暂缓节，T-05 第一批）

| mode | 每行 | 合成列 |
|---|---|---|
| `degree` | 一个用户键 | `out_degree` / `in_degree` / `total_degree` |
| `components` | 一个用户键 | `component_id` / `component_size` |
| `community` | 一个用户键 | `community_id` / `community_size` |

走 **D-01 的 `Result`**：行身份是 `(kind, src_id)`，其余列是**合成列**；读数走 `readings`；
`--into` 可落成制品（于是能被 `mm-graph --among` / `mm-agg --from` 接着吃），`--json` 可机器读。

## 三条硬要求

1. **确定性**：`community` **不用 `random`**。初始标签由**键的哈希**给出（blake2b 前 4 字节），
   迭代按**键的排序**走、邻居标签取最小值、并列时取最小标签，最后按"最小键"重新编号。
   同一份数据两次跑**逐行相同**——一个每次跑都不一样的分组等于没有结果。
2. **不引入第三方依赖**：标签传播是 40 行，`networkx` 一条都不需要。
3. **只读**：不写审计、不提交、不建段（`recover="report"` 的句柄）。

## 空集边界（先想清再写）

* 图里**没有边**不等于"没有东西可分"：每个节点各自成一组（`components` 与 `community`
  都是 1 个节点 1 组）。返回 **0 行**会让"这 30 个人互不认识"与"这 30 个人不存在"读起来
  一样——而前者恰恰是研究里要的那个结论。
* **空节点集**（库里没有 user，或 `--among` 给了一份空集）⇒ **0 行**，退 0，附一句读数。
  这不是错误：0 与"算出来没有"是同一件事。
* `degree` 在**无边**时照样每个节点一行（三个数都是 0）。

## 方向（`--direction`）

一个旋钮，缺省 `both`：`degree` 按它算；`components` / `community` 是**无向**的，
给 `out` / `in` ⇒ **3**（不静默忽略：那两个 mode 里方向没有意义，收下却不用就是撒谎）。

`total_degree = out_degree + in_degree`：**不按边去重**。`a→b` 与 `b→a` 是**两条边**
（`follow` 的边段按 `(src, dst)` 存，方向是它的一部分），自环 `a→a` 于是 +2——"出"与"入"
是两条读数，合成一个数时把方向抹掉才是那个错。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import deque

from sentidb import cli
from sentidb import result as result_module
from sentidb.identity import EntityKey

#: 三个 mode（顺序即 `choices` 与帮助里的顺序）。
GRAPH_STATS_MODES: tuple[str, ...] = ("degree", "components", "community")

#: 每个 mode 的合成列（顺序是**输出列序**）。
GRAPH_STATS_COLUMNS: dict[str, tuple[str, ...]] = {
    "degree": ("out_degree", "in_degree", "total_degree"),
    "components": ("component_id", "component_size"),
    "community": ("community_id", "community_size"),
}

DIRECTIONS: tuple[str, ...] = ("out", "in", "both")


def register(sub) -> None:
    """注册 `mm-graph-stats`（`mmcmd` 的约定：一个模块一条命令）。"""
    parser = sub.add_parser(
        "mm-graph-stats",
        help="图上的读数：度数 / 连通分量 / 社群划分（只读；社群划分固定种子、可复现）",
        description="**图上的三项读数**（T-05 第一批）：\n"
                    "`--mode degree` ⇒ 每行一个用户键 + `out_degree` / `in_degree` / "
                    "`total_degree`；\n"
                    "`--mode components` ⇒ `component_id` / `component_size`（连通分量）；\n"
                    "`--mode community` ⇒ `community_id` / `community_size`（标签传播，**固定种子**："
                    "同一份数据两次跑逐行相同）。\n\n"
                    "行身份是 `(kind, src_id)`，其余列是合成列——所以 `--into` 落成的制品能被 "
                    "`mm-graph --among` / `mm-agg --from` 接着吃。\n\n"
                    "边界：**没有边**时每个节点各自一组（不是 0 组）；**空节点集**⇒ 0 行、退 0。\n"
                    "`components` / `community` 是**无向**的，配 `--direction out|in` ⇒ 3。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="多模型库目录（只读打开：不取锁、不建段）")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    parser.add_argument("--mode", required=True, choices=GRAPH_STATS_MODES,
                        metavar="degree|components|community",
                        help="算哪一项读数（三选一）")
    parser.add_argument("--relation", default="follow", metavar="NAME",
                        help="用哪种边（缺省 follow：它两端都是人）")
    parser.add_argument("--direction", default="both", choices=DIRECTIONS,
                        help="度数用哪个方向（缺省 both = 入 + 出，**不按边去重**）；"
                             "components / community 只认 both")
    parser.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                        help="`--among` 的制品是在更早一版上算的也认下")
    parser.add_argument("--among", default=None, metavar="NAME",
                        help="键集约束：只在制品的键集里算（复用 `--from` 那套键集解析）")
    parser.add_argument("--workspace", default=None, metavar="WS_ID",
                        help="只算区里的用户，且只保留**两端都在区里**的边")
    parser.add_argument("--json", action="store_true",
                        help="整份输出成一个 JSON（`mode/columns/rows/readings`）")
    parser.add_argument("--into", default=None, metavar="NAME",
                        help="把结果落成制品（走 D-01 的 `Result`：行 + 合成列 + 出处）")
    parser.add_argument("--force", action="store_true",
                        help="`--into` 的目标已存在时覆盖")
    parser.set_defaults(handler=_cmd_mm_graph_stats)


# ---------------------------------------------------------------- 图（节点集 + 边集）


def _scope_keys(args, store) -> set[EntityKey]:
    """算谁的：`--among` ∩ `--workspace`，都不给就是全库活着的 user。"""
    keys: set[EntityKey] | None = None
    if args.among is not None:
        result = result_module.read_result(
            store, args.among,
            allow_stale=bool(getattr(args, "allow_stale", False)))
        foreign = sorted({kind for kind, _src in result.keys if kind != "user"})
        if foreign:
            raise cli.UsageError(
                f"`--among` 要一份 **user** 的键集：这份制品里有 {' / '.join(foreign)}"
                "（图只有一种关系，两端都是人）")
        keys = {EntityKey("user", src_id) for _kind, src_id in result.keys}

    members, _pin = cli._workspace_every(args)
    if members is not None:
        region = {EntityKey("user", src) for kind, src in members if kind == "user"}
        keys = region if keys is None else (keys & region)
    elif args.workspace is not None:
        # `_workspace_every` 只在区真的被解析出来时返回成员；给了 `--workspace` 却拿不到
        # 成员 = 区不存在/不可读 ⇒ 那里已经抛过 UsageError，走到这里说明是"空区"
        keys = set()

    if keys is None:
        keys = {key for key, _row in store.all_rows("user")}
    return keys


def _edges(store, keys: set[EntityKey], *, relation: str) -> set[tuple[EntityKey, EntityKey]]:
    """诱导边集：**两端都在 `keys` 里**的边（`mm-graph --among` 同一个口径）。

    ## 为什么不再逐个节点问邻居

    原来这一段是 `for key in keys: store.graph_layers(key, hops=1)` ——
    **每个节点一次图查询**。5000 个用户的库上实测 **24.2 秒**（进程内，
    已登录），而它只是这一屏四块里的一块。慢的原因不是节点多，是那
    5000 次调用各自走一遍图段的定位与解码。

    **一次读全部边再筛**是同一个语义（诱导 = 两端都在集合里），实测
    `live_edge_records()` 拿完 15 万条边也只要几百毫秒。这条路径就是
    `scripts/sample_store.py` 抽边时验证过的那个写法。
    """
    edges: set[tuple[EntityKey, EntityKey]] = set()
    segment = store._edge_segment(relation, create=False)
    if segment is None:
        return edges
    for record in segment.live_edge_records():
        try:
            src_key = store.key_of(record.src)
            dst_key = store.key_of(record.dst)
        except Exception:                    # noqa: BLE001 - 节点号解不回键：跳过这条边
            continue
        if src_key in keys and dst_key in keys:
            edges.add((src_key, dst_key))
    return edges


# ---------------------------------------------------------------- 三个 mode


#: 标签传播的轮数上限。**改它也要改 `_communities` 的 docstring**（S-07 的那条教训）。
_MAX_ROUNDS = 8


def _degrees(keys: set[EntityKey], edges: set[tuple[EntityKey, EntityKey]],
             direction: str) -> list[dict]:
    out_degree = {key: 0 for key in keys}
    in_degree = {key: 0 for key in keys}
    for source, target in edges:
        out_degree[source] = out_degree.get(source, 0) + 1
        in_degree[target] = in_degree.get(target, 0) + 1
    rows = []
    for key in sorted(keys):
        out_n = out_degree.get(key, 0)
        in_n = in_degree.get(key, 0)
        if direction == "out":
            # S-06：**没算**的列给 `None`（渲染成「—」），不给 0——
            # "这个人在这一批里没有人关注"与"你只让我算入度"必须分得开
            # （T-17「空白格子有两种意思」）。
            row = {"out_degree": out_n, "in_degree": None, "total_degree": out_n}
        elif direction == "in":
            row = {"out_degree": None, "in_degree": in_n, "total_degree": in_n}
        else:
            # 不按边去重：`a→b` 与 `b→a` 是两条边（方向是边的一部分）。
            row = {"out_degree": out_n, "in_degree": in_n,
                   "total_degree": out_n + in_n}
        rows.append({"kind": key.kind, "src_id": str(key.src_id), **row})
    return rows


def _undirected_components(keys: set[EntityKey],
                           edges: set[tuple[EntityKey, EntityKey]]) -> list[dict]:
    """连通分量：**无向**、孤立节点各自一组（不是 0 组）。"""
    adjacency: dict[EntityKey, set[EntityKey]] = {key: set() for key in keys}
    for source, target in edges:
        adjacency.setdefault(source, set()).add(target)
        adjacency.setdefault(target, set()).add(source)
    component_of: dict[EntityKey, int] = {}
    sizes: dict[int, int] = {}
    next_id = 0
    for key in sorted(keys):
        if key in component_of:
            continue
        next_id += 1
        queue = deque([key])
        component_of[key] = next_id
        size = 0
        while queue:
            node = queue.popleft()
            size += 1
            for neighbour in sorted(adjacency.get(node, ())):
                if neighbour not in component_of:
                    component_of[neighbour] = next_id
                    queue.append(neighbour)
        sizes[next_id] = size
    return [{"kind": key.kind, "src_id": str(key.src_id),
             "component_id": component_of[key], "component_size": sizes[component_of[key]]}
            for key in sorted(keys)]


def _seed_label(key: EntityKey) -> int:
    """初始标签：**键的哈希**（blake2b 前 4 字节）。

    这是"固定种子"的落点：不用 `random`，所以同一份数据在任何机器、任何进程、任何
    `PYTHONHASHSEED` 下都得到同一组初始标签。碰撞不重要——标签只是"从哪开始"，最后的
    编号按最小键重排。
    """
    digest = hashlib.blake2b(f"{key.kind}/{key.src_id}".encode("utf-8"),
                             digest_size=4).digest()
    return int.from_bytes(digest, "big")


def _communities(keys: set[EntityKey],
                 edges: set[tuple[EntityKey, EntityKey]]) -> list[dict]:
    """社群划分：**确定性的标签传播**。

    每轮按**键的排序**逐个节点，取邻居标签的**最小值**；自己原来的标签也参与比较，
    所以不会被噪声推来推去（并列时取小，收敛后再按最小键重新编号 ⇒ 两次跑的编号也相同）。

    轮数上限 `_MAX_ROUNDS`（**不是"三轮就够了"**——S-07 指出 docstring 与代码不一致）。
    返回值第三项 `converged` 表示"是在上限内收敛的"：**没收敛的结果与收敛的结果在
    输出上一模一样**，所以必须报出来（长度 > 上限的链在 8 轮内传不到头）。
    """
    adjacency: dict[EntityKey, set[EntityKey]] = {key: set() for key in keys}
    for source, target in edges:
        adjacency.setdefault(source, set()).add(target)
        adjacency.setdefault(target, set()).add(source)
    label = {key: _seed_label(key) for key in keys}
    order = sorted(keys)
    converged = False
    rounds = 0
    for _round in range(_MAX_ROUNDS):
        rounds = _round + 1
        changed = False
        for key in order:
            neighbours = adjacency.get(key) or set()
            if not neighbours:
                continue
            candidate = min([label[key], *(label[n] for n in neighbours)])
            if candidate != label[key]:
                label[key] = candidate
                changed = True
        if not changed:
            converged = True
            break
    # 按**最小键**重新编号：编号本身也必须可复现（哈希值会变，它不是给人看的 id）
    renumber: dict[int, int] = {}
    for key in order:
        value = label[key]
        if value not in renumber:
            renumber[value] = len(renumber) + 1
    sizes: dict[int, int] = {}
    for key in order:
        sizes[renumber[label[key]]] = sizes.get(renumber[label[key]], 0) + 1
    rows = [{"kind": key.kind, "src_id": str(key.src_id),
             "community_id": renumber[label[key]],
             "community_size": sizes[renumber[label[key]]]} for key in order]
    return rows, converged, rounds


# ---------------------------------------------------------------- 输出与制品


def _readings(mode: str, keys: set[EntityKey],
              edges: set[tuple[EntityKey, EntityKey]], rows: list[dict]) -> dict:
    readings: dict[str, object] = {"nodes": len(keys), "edges": len(edges),
                                   "mode": mode}
    if mode in ("components", "community"):
        id_column = "component_id" if mode == "components" else "community_id"
        size_column = "component_size" if mode == "components" else "community_size"
        groups = {row[id_column] for row in rows}
        readings["groups"] = len(groups)
        biggest = max((row[size_column] for row in rows), default=0)
        readings["largest"] = biggest
        readings["largest_ratio"] = (round(biggest / len(rows), 4) if rows else 0.0)
    if mode == "degree":
        readings["total_degree"] = sum(int(row["total_degree"]) for row in rows)
        readings["average_degree"] = (round(readings["total_degree"] / len(rows), 4)
                                      if rows else 0.0)
    return readings


def _render(mode: str, rows: list[dict], readings: dict) -> None:
    columns = GRAPH_STATS_COLUMNS[mode]
    # S-06：None = **没算**这一列，渲染成「—」（不是 0，也不是字面的 None）
    table = [[str(row["kind"]), str(row["src_id"])]
             + ["—" if row[column] is None else str(row[column]) for column in columns]
             for row in rows]
    for line in cli._table(["kind", "src_id", *columns], table):
        print(line)
    print(f"# 图：{readings['nodes']} 个节点 / {readings['edges']} 条边")
    if mode == "degree":
        print(f"# 度数和：{readings['total_degree']}（平均 {readings['average_degree']}）")
    else:
        print(f"# {'组件' if mode == 'components' else '社群'}数：{readings['groups']}；"
              f"最大{'组件' if mode == 'components' else '社群'}：{readings['largest']} 个节点"
              f"（占比 {readings['largest_ratio']}）")
    if mode == "community":
        print("# 社群划分是**确定性的**：初始标签取键的哈希、按排序迭代、收敛后按最小键"
              "重新编号 ⇒ 同一份数据两次跑逐行相同（没有 `random`）")
        # S-07：不报收敛的话，"8 轮没收敛"与"收敛了"看起来一模一样。
        print(f"# 收敛：{'是' if readings.get('converged') else '**否**'}"
              f"（用了 {readings.get('rounds')} 轮，上限 {readings.get('max_rounds')}）"
              + ("" if readings.get("converged") else
                 "——没收敛的社群数取决于轮数上限，别当它是稳定的划分"))
    print("# 只读：不写审计、不提交、不建段")


def _cmd_mm_graph_stats(args: argparse.Namespace) -> int:
    if args.direction != "both" and args.mode in ("components", "community"):
        raise cli.UsageError(
            f"`--mode {args.mode}` 是**无向**的，`--direction {args.direction}` 在那里"
            "没有意义：这两个 mode 只认 `--direction both`（收下却不用就是撒谎）")
    store = cli._open_mm_store(args, recover="report")   # 只读句柄：不取锁、不建段
    try:
        keys = _scope_keys(args, store)
        edges = _edges(store, keys, relation=args.relation)
        if args.mode == "degree":
            rows = _degrees(keys, edges, args.direction)
        elif args.mode == "components":
            rows = _undirected_components(keys, edges)
        else:
            rows, community_reading = _community_summary(keys, edges)
        readings = _readings(args.mode, keys, edges, rows)
        if args.mode == "community":
            readings.update(community_reading)
        columns = GRAPH_STATS_COLUMNS[args.mode]

        if args.into is not None:
            path = result_module.write_result(
                store, command="mm-graph-stats", name=args.into, origin="rows",
                rows=rows, columns=(), synthetic=columns, argv=sys.argv[1:],
                limit=len(rows), total=len(rows), force=args.force)
            cli._note_artifact(path, None, json_mode=args.json)
        if args.json:
            print(json.dumps({"mode": args.mode, "columns": ["kind", "src_id", *columns],
                              "rows": rows, "readings": readings},
                             ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
            return cli.EXIT_OK
        _render(args.mode, rows, readings)
        return cli.EXIT_OK
    finally:
        store.close()


def _community_summary(keys: set[EntityKey],
                       edges: set[tuple[EntityKey, EntityKey]]) -> tuple[list[dict], dict]:
    """社群划分 + **收敛读数**（S-07：没收敛的结果与收敛的结果输出上一模一样）。"""
    rows, converged, rounds = _communities(keys, edges)
    return rows, {"converged": bool(converged), "rounds": int(rounds),
                  "max_rounds": _MAX_ROUNDS}
