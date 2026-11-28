"""子项目 0.5（三模型的独立出口）的变异测量：`mm-vector` / `mm-graph` 的十九条锚点。

**为什么不并进 `mutation_admin_read.py`**：那个脚本的自述是"子项目 0 的管理只读表面
（24 条锚点）"。本轮是**两条新命令**（18 条行为判据，跨 `multimodel.py` 与 `cli.py`
两个文件），并进去会让"一个脚本 = 一件事"的边界消失；本仓其余脚本
（`mutation_line6_quota.py` / `mutation_line6_member.py` / …）都是按 Task/主题分的。

## 每个面各钉什么

* **V1 / V2（来源与模型）**：MUTV01 不判来源二选一 / MUTV02 没有模型时静默用 hash
  ⇒ 返回一堆"看起来正常"的**假读数**；
* **V3（拓扑）**：MUTV03 打分取负 ⇒ 最不像的排第一；
* **V4 / V7b（`-k` 的名次预算）**：MUTV04 `-k 0` 当"不限" / MUTV07 把 top-k 的预算放大到
  全部（`-k 1` 时区外第一名仍占名额）⇒ 这两条只有"逐行数"的判据能抓；
* **V5（只返回活行）**：MUTV05 候选从 `vectors.ids` 全量枚举（死行复活，墓碑又出现）；
* **V6（`--kind`）**：MUTV06 忽略 kind ⇒ `--kind answer` 里混进 question；
* **V7（`--workspace` + `D-54`）**：MUTV08 漏过滤 + 漏提示行（两条一起钉，因为它们是
  同一个分支的两半）；
* **G1（模式二选一）**：MUTG01 不判；
* **G2（第 0 层）**：MUTG02 漏第 0 层；
* **G3（G110 的守护者）**：MUTG03 去掉 `seen` 查重 ⇒ 分层变成"恰好 k 步可达"
  （`A→B`、`A→C→B` 时 B 在第 2 层也出现）；
* **G5（最短路）**：MUTG04 `A == B` 也给一条边 / MUTG05 父指针全指回起点
  （路径变短但不是真的边）；
* **G6（"没路径"与"端点不存在"）**：MUTG06 没路径退 1 / MUTG07 端点不存在当空结果退 0；
* **G7（方向）**：MUTG08 `in` 也走 `out_neighbors`；
* **G8（上限）**：MUTG09 拆掉 6 的上限；
* **G9（只读）**：MUTG10 只读路径用 `create=True` 建段 / MUTG11 顺手写一条审计行。

**MUTXR01** 是反向 canary（`cli.py` 里只加一句注释）：它**必须存活**——否则"全杀"
只是把所有东西都弄红了，那种测量不证明任何判据存在。

每条变异体带一个唯一标记（`MUTV01` … `MUTG11` / `MUTXR01`），改完先在子进程里
`import` 目标模块、从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`
（必须是工作区那份 `src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码
（G66 的纪律）。

用法：`python scripts/mutation_three_models_export.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；**跑变异时**才有那道 git 闸门
（被改的源文件必须在 git 里干净——用 `git diff --quiet HEAD`，**staged 改动也看得见**）。

⚠️ **不许**在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改**
`src/sentidb/*.py`、逐条跑点名用例、最后在 `finally` 里还原；中途被打断要
`git checkout -- src/sentidb/cli.py src/sentidb/multimodel.py`。
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys

from mutation_anchors import clean_tree_problem, gate_problems  # --check 严格闸门：去注释/空白后必须真的不同（反向 canary 按名字豁免）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

CLI = "src/sentidb/cli.py"
MM = "src/sentidb/multimodel.py"

# ---- 目标用例（名字与 `tests/test_three_models_export.py` 里的函数逐字一致）----
T_V1 = "tests/test_three_models_export.py::test_v1_exactly_one_vector_source"
T_V2 = ("tests/test_three_models_export.py::"
        "test_v2_similar_without_a_model_is_refused_not_silently_hashed")
T_V3 = ("tests/test_three_models_export.py::"
        "test_v3_topology_the_query_vector_ranks_itself_first")
T_V4 = "tests/test_three_models_export.py::test_v4_k_boundaries"
T_V5 = "tests/test_three_models_export.py::test_v5_a_deleted_entity_never_comes_back"
T_V6 = "tests/test_three_models_export.py::test_v6_kind_filter_and_cross_kind"
T_V7 = ("tests/test_three_models_export.py::"
        "test_v7_workspace_scope_and_the_d54_hint")
T_V7B = ("tests/test_three_models_export.py::"
         "test_v7b_the_workspace_filter_runs_after_top_k")
T_G1 = "tests/test_three_models_export.py::test_g1_exactly_one_mode"
T_G2 = "tests/test_three_models_export.py::test_g2_layers_basic_shape"
T_G3 = ("tests/test_three_models_export.py::"
        "test_g3_shortest_distance_not_exactly_k_hops")
T_G4 = ("tests/test_three_models_export.py::"
        "test_g4_layers_agree_with_the_sqlite_cte_oracle")
T_G5 = ("tests/test_three_models_export.py::"
        "test_g5_shortest_path_is_shortest_and_a_to_a_is_itself")
T_G6 = ("tests/test_three_models_export.py::"
        "test_g6_no_path_is_a_legal_result_but_a_missing_endpoint_is_not")
T_G7 = ("tests/test_three_models_export.py::"
        "test_g7_direction_in_and_out_are_reverse")
T_G8 = "tests/test_three_models_export.py::test_g8_hop_limits"
T_G9 = ("tests/test_three_models_export.py::"
        "test_g9_mm_graph_is_read_only_and_creates_no_segment")

# 锚点：**逐字**从源文件抄下来的（脚本开工前会核每条恰好出现一次）
# ---- T-1：`mm-vector` ----
#: V1：`--similar` / `--vector` 二选一（这一段现在挂在 `if all_rows:` 的 `elif` 上，
#: 所以锚点必须带 `elif` 这个词；只锚条件那一行在 cli.py 里出现 0 次）
_SOURCE_XOR = ('    elif (args.similar is None) == (args.vector is None):\n'
               '        raise UsageError(\n'
               '            "`--similar`（按文本算向量）与 `--vector`（直接给向量）**恰好给一个**："\n'
               '            "两个都不给就没有查询方向，两个都给时『用哪个』是猜的")')
#: V2：没有模型却给 `--similar`
_NO_MODEL = ('    if args.similar is not None and args.embedding is None:\n'
             '        raise UsageError(\n'
             '            "这条命令要用文本算向量，需要 `--embedding`；或者改用 `--vector` 直接给向量"\n'
             '            "（`MultiModelStore` 不猜嵌入模型：换一个模型就换一个向量空间，"\n'
             '            "分数会全变而不报错）")')
#: V3：打分（`vector_top_k` 把候选交给批量内核那一行，连它后面的三行一起锚）
#: ⚠️ 锚点必须带上下文：批量内核把三处打分收成一处（`_score` / `_vector_first` / 这里），
#: 单锚 `scored = self._score_pairs(query, pairs)` 会命中 3 次；`hits = []` + 那句 for
#: 只在 `vector_top_k` 里出现（T_V3 走的就是 `mm-vector` 这条路）
_SCORE = ('        scored = self._score_pairs(query, pairs)\n'
          '        hits = []\n'
          '        for score, at in scored:')
#: V4：`-k 0` 的落点
_TAKE_K = ('            if len(hits) >= k:\n'
           '                break')
#: V5：候选来源 + 活行守卫（死行复活要**两处一起**破：候选枚举与 `get_row` 那道闸）
#: 候选枚举与打分现在分开了（`pairs` 先筛、再交给 `_score_pairs`），所以整段一起锚
_CANDIDATES = ('        live = self.vector_live_rows()\n'
               '        pairs = []\n'
               '        for key, row in live.items():\n'
               '            if kind is not None and key.kind != kind:\n'
               '                continue\n'
               '            if keys is not None and key not in keys:\n'
               '                continue\n'
               '            pairs.append((key, row))          # 先按 kind / 候选池筛，**再**打分（裁掉的候选真的不算距离）\n'
               '        scored = self._score_pairs(query, pairs)\n'
               '        hits = []\n'
               '        for score, at in scored:\n'
               '            key = pairs[at][0]\n'
               '            if len(hits) >= k:\n'
               '                break\n'
               '            row = self.get_row(key)            # 活行守卫：墓碑/已删实体不出现\n'
               '            if not row:\n'
               '                continue\n'
               '            hits.append((score, key, row))\n'
               '        return hits, len(scored)')
#: V6：`--kind` 过滤
_KIND_FILTER = ('            if kind is not None and key.kind != kind:\n'
                '                continue')
#: V7b：top-k 的预算
_TOP_K_CALL = ('        hits, total = store.vector_top_k(text=args.similar, vector=query_vector,\n'
               '                                         kind=args.kind, k=args.k, keys=keyset)')
#: V7：工作区过滤 + D-54 提示（同一个分支的两半）。
#: 两半现在在 `if members is not None:` 里面（`--all` 与 top-k 两支各有各的说法），
#: 所以锚点把这段头 + 过滤三行一起抄下来：把 `if members is not None:` 换成
#: `if False:` 就**同时**漏掉过滤与提示行。只锚这一行会命中 3 次。
_WORKSPACE_FILTER = ('    if members is not None:\n'
                     '        hits = [item for item in hits\n'
                     '                if (item[1].kind, str(item[1].src_id)) in members]')

# ---- T-2：`mm-graph` ----
#: G1：`--seed` / `--path` / `--among` 三选一
_MODE_XOR = ('    if sum([args.from_token is not None, args.path is not None,\n'
             '            args.among is not None]) != 1:\n'
             '        raise UsageError(\n'
             '            "三种模式**恰好给一个**：`--seed TOKEN --hops N`（分层）/ "\n'
             '            "`--path A B --max-depth N`（最短路）/ `--among NAME`（诱导子图）"\n'
             '            "——两个都给时走哪条是猜的，一个都不给就没有遍历")')
#: G2：第 0 层
_LEVEL_ZERO = '        levels: dict[int, list] = {0: [key]}'
#: G3：`seen` 查重（去掉它 = "恰好 k 步可达"）
_SEEN_CHECK = ('                for neighbour in self._walk_neighbors(node, direction, relation):\n'
               '                    if neighbour in seen:\n'
               '                        continue\n'
               '                    seen.add(neighbour)\n'
               '                    discovered.append(neighbour)')
#: G5：`A == B` 的捷径
_SAME_ENDPOINT = ('        if start == goal:\n'
                  '            return [start]')
#: G5：父指针
_PARENT = '                previous[neighbour] = node'
#: G6：没有路径
_NO_PATH = ('            print(f"# 在 {depth} 跳内没有路径：{args.path[0]} → {args.path[1]}")\n'
            '            return EXIT_OK')
#: G6：端点解析
_RESOLVE_ENDPOINTS = ('        source = tokens.resolve(args.path[0])\n'
                      '        target = tokens.resolve(args.path[1])')
#: G7：方向
_DIRECTION = ('        if direction == "out":\n'
              '            return self.out_neighbors(node, relation=relation)\n'
              '        if direction == "in":\n'
              '            return self.in_neighbors(node, relation=relation)')
#: G8：上限
_CAP = ('    if depth > GRAPH_MAX_DEPTH:\n'
        '        raise UsageError(\n'
        '            f"{label} 的上限是 {GRAPH_MAX_DEPTH}：收到 {depth}（防爆的硬上限——"\n'
        '            f"要更深得先有按需分页/剪枝的设计）")')
#: G9：只读路径的 `create=False`
_EDGE_SEGMENT = ('        here = self.node_of(key)\n'
                 '        segment = self._edge_segment(relation, create=False)\n'
                 '        if here is None or segment is None:\n'
                 '            return []')
#: G9：读命令写审计（锚在 `_cmd_mm_graph` 里唯一的那段 `token_map` 之前）
_GRAPH_START = ('    store = _open_mm_store(args)            # 唯一库打开入口（含 --store 存在性检查）\n'
                '    try:\n'
                '        from sentidb.identity import EntityKey as _EntityKey\n'
                '\n'
                '        tokens = _UserTokens(store)')
#: R01 的落点：一个**不会被任何人改到语义**的位置
_CANARY_SPOT = "def _audit_cell(value) -> str:"

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("V01 不判来源二选一（缺省时交给 `_query_vector`）", CLI,
     _SOURCE_XOR,
     '    if False:  # MUTV01 不判来源\n'
     '        pass',
     "MUTV01", "sentidb.cli", [T_V1]),

    ("V02 没有模型却静默用 hash（假读数）", CLI,
     _NO_MODEL,
     '    if args.similar is not None and args.embedding is None:\n'
     '        args.embedding = "hash"  # MUTV02 静默降级',
     "MUTV02", "sentidb.cli", [T_V2]),

    ("V03 打分取负（最不像的排第一）", MM,
     _SCORE,
     '        scored = [(-score, at) for score, at in self._score_pairs(query, pairs)]  # MUTV03 打分取负\n'
     '        hits = []\n'
     '        for score, at in scored:',
     "MUTV03", "sentidb.multimodel", [T_V3]),

    ("V04 `-k 0` 当**不限**（列全部）", MM,
     _TAKE_K,
     '            if len(hits) >= k and k != 0:  # MUTV04 0 当不限\n'
     '                break',
     "MUTV04", "sentidb.multimodel", [T_V4]),

    ("V05 候选从 `vectors.ids` 全量枚举 + 不做活行守卫（死行复活）", MM,
     _CANDIDATES,
     '        pairs = [(key, row) for row, key in enumerate(self._committed_vector_ids())  # MUTV05 死行复活\n'
     '                 if (kind is None or key.kind == kind)\n'
     '                 and (keys is None or key in keys)]\n'
     '        scored = self._score_pairs(query, pairs)\n'
     '        hits = []\n'
     '        for score, at in scored:\n'
     '            key = pairs[at][0]\n'
     '            if len(hits) >= k:\n'
     '                break\n'
     '            hits.append((score, key, {}))\n'
     '        return hits, len(scored)',
     "MUTV05", "sentidb.multimodel", [T_V5]),

    ("V06 忽略 `--kind`（跨 kind 混进来）", MM,
     _KIND_FILTER,
     '            if False:  # MUTV06 忽略 --kind\n'
     '                continue',
     "MUTV06", "sentidb.multimodel", [T_V6]),

    ("V07 top-k 的预算放大到全部（`-k 1` 时区外第一名仍占名额）", CLI,
     _TOP_K_CALL,
     '        hits, total = store.vector_top_k(text=args.similar, vector=query_vector,\n'
     '                                         kind=args.kind, k=10 ** 9,  # MUTV07 预算放大\n'
     '                                         keys=keyset)',
     "MUTV07", "sentidb.cli", [T_V4, T_V7B]),

    ("V08 漏 `--workspace` 过滤 + 漏 D-54 提示行", CLI,
     _WORKSPACE_FILTER,
     '    if False:  # MUTV08 漏过滤 + 漏提示\n'
     '        hits = [item for item in hits\n'
     '                if (item[1].kind, str(item[1].src_id)) in members]',
     "MUTV08", "sentidb.cli", [T_V7]),

    ("MUTG01 不判模式二选一", CLI,
     _MODE_XOR,
     '    if False:  # MUTG01 不判模式\n'
     '        pass',
     "MUTG01", "sentidb.cli", [T_G1]),

    ("MUTG02 漏第 0 层（起点不出现）", MM,
     _LEVEL_ZERO,
     '        levels: dict[int, list] = {0: []}  # MUTG02 漏第 0 层',
     "MUTG02", "sentidb.multimodel", [T_G2]),

    ("MUTG03 去掉 `seen` 查重（分层变成「恰好 k 步可达」）", MM,
     _SEEN_CHECK,
     '                for neighbour in self._walk_neighbors(node, direction, relation):\n'
     '                    if False:  # MUTG03 不查重（恰好 k 步可达）\n'
     '                        continue\n'
     '                    seen.add(neighbour)\n'
     '                    discovered.append(neighbour)',
     "MUTG03", "sentidb.multimodel", [T_G3, T_G4]),

    ("MUTG04 `A == B` 也给一条边（路径长度 1）", MM,
     _SAME_ENDPOINT,
     '        if start == goal:\n'
     '            return [start, goal]  # MUTG04 A==B 也走一条边',
     "MUTG04", "sentidb.multimodel", [T_G5]),

    ("MUTG05 父指针全指回起点（路径变短但不是真的边）", MM,
     _PARENT,
     '                previous[neighbour] = start  # MUTG05 父指针都指回起点',
     "MUTG05", "sentidb.multimodel", [T_G5]),

    ("MUTG06 没有路径退 1（把合法结果当错误）", CLI,
     _NO_PATH,
     '            print(f"# 在 {depth} 跳内没有路径：{args.path[0]} → {args.path[1]}")\n'
     '            return EXIT_ERROR  # MUTG06 没路径当错误',
     "MUTG06", "sentidb.cli", [T_G6]),

    ("MUTG07 端点不存在当空结果退 0（拒绝与空集分不开）", CLI,
     _RESOLVE_ENDPOINTS,
     '        try:\n'
     '            source = tokens.resolve(args.path[0])\n'
     '            target = tokens.resolve(args.path[1])\n'
     '        except ValueError:  # MUTG07 端点不存在当空结果\n'
     '            print(f"# 在 {depth} 跳内没有路径：{args.path[0]} → {args.path[1]}")\n'
     '            return EXIT_OK',
     "MUTG07", "sentidb.cli", [T_G6]),

    ("MUTG08 `in` 也走 `out_neighbors`（忽略方向）", MM,
     _DIRECTION,
     '        if direction == "out":\n'
     '            return self.out_neighbors(node, relation=relation)\n'
     '        if direction == "in":\n'
     '            return self.out_neighbors(node, relation=relation)  # MUTG08 忽略 in',
     "MUTG08", "sentidb.multimodel", [T_G7]),

    ("MUTG09 拆掉 6 的上限（可被 10 万条边打爆）", CLI,
     _CAP,
     '    if False:  # MUTG09 拆掉上限\n'
     '        raise UsageError(\n'
     '            f"{label} 的上限是 {GRAPH_MAX_DEPTH}：收到 {depth}（防爆的硬上限——"\n'
     '            f"要更深得先有按需分页/剪枝的设计）")',
     "MUTG09", "sentidb.cli", [T_G8]),

    ("G10 只读路径用 `create=True` 建段（盘上多一个文件）", MM,
     _EDGE_SEGMENT,
     '        here = self.node_of(key)\n'
     '        segment = self._edge_segment(relation, create=True)  # MUTG10 只读命令建段\n'
     '        if here is None or segment is None:\n'
     '            return []',
     "MUTG10", "sentidb.multimodel", [T_G9]),

    ("G11 读命令顺手写一条审计行", CLI,
     _GRAPH_START,
     '    store = _open_mm_store(args)            # 唯一库打开入口（含 --store 存在性检查）\n'
     '    try:\n'
     '        from sentidb.identity import EntityKey as _EntityKey\n'
     '\n'
     '        _mut_conn = appdb.connect(_app_db_path(args))  # MUTG11 读命令写审计\n'
     '        _mut_conn.execute("INSERT INTO audit(at, who, cmd) VALUES "\n'
     '                          "(\'2026-01-01T00:00:00Z\', \'mut\', \'mm-graph\')")\n'
     '        _mut_conn.commit()\n'
     '        _mut_conn.close()\n'
     '        tokens = _UserTokens(store)',
     "MUTG11", "sentidb.cli", [T_G9]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（cli.py 只加注释）", CLI,
     _CANARY_SPOT,
     "# MUTXR01 反向 canary：这一行什么都不改\n"
     "def _audit_cell(value) -> str:",
     "MUTXR01", "sentidb.cli", ["tests/test_three_models_export.py"]),
]


def _run(command, timeout=1800, env=None):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, env=env)


def _pythonpath_env():
    """子进程的 `PYTHONPATH`：**本工作区的 `src` 排在最前**。

    `import sentidb` 会按机器的安装方式解析：editable 安装指向**原仓库**，于是干净
    `git archive` 副本里的 canary 会去 import 原仓库（源码里当然没有变异标记）⇒
    "变异有没有被加载"量到的是另一棵树。
    """
    src = os.path.join(ROOT, "src")
    existing = os.environ.get("PYTHONPATH") or ""
    value = src if not existing else src + os.pathsep + existing
    return {**os.environ, "PYTHONPATH": value,
            "PYTHONDONTWRITEBYTECODE": "1"}


def _purge_bytecode(relative: str) -> None:
    """删掉这个源文件对应的 `.pyc`（等长变异 + 同一整秒的 mtime 会让旧字节码被当有效）。"""
    source = os.path.join(ROOT, relative)
    cache_dir = os.path.join(os.path.dirname(source), "__pycache__")
    stem = os.path.splitext(os.path.basename(source))[0]
    if not os.path.isdir(cache_dir):
        return
    for name in os.listdir(cache_dir):
        if name.startswith(stem + ".") and name.endswith(".pyc"):
            os.unlink(os.path.join(cache_dir, name))


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——于是**写回去的只有锚点那几个字节不同**。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    """pytest 真的跑到用例了吗（`no tests ran` / 收集期出错不许被当成 DEAD）。"""
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed)", stdout) is not None


def _apply(item):
    name, relative, old, new, _marker, _module, _tests = item
    path = os.path.join(ROOT, relative)
    original = _read(path)
    newline = "\r\n" if "\r\n" in original else "\n"
    normalized = original.replace("\r\n", "\n")      # 锚点按 `\n` 写，匹配前先规整
    if normalized.count(old) != 1:
        raise AssertionError(f"{name}: 锚点在原文里出现 {normalized.count(old)} 次")
    mutated = normalized.replace(old, new)
    assert mutated != normalized, f"{name}: 变异没有改动任何字节"
    io.open(path, "w", encoding="utf-8", newline="").write(mutated.replace("\n", newline))
    _purge_bytecode(relative)
    return path, original


def _canary(module, marker):
    """G66 的读数：加载到的模块**真的带着这处变异**，而且**来自本工作区的 `src`**。"""
    root_src = os.path.abspath(os.path.join(ROOT, "src"))
    code = (
        "import inspect, os\n"
        f"import {module} as mod\n"
        f"root = {root_src!r}\n"
        "path = os.path.abspath(getattr(mod, '__file__', '') or '')\n"
        "assert path.startswith(root + os.sep), 'IMPORTED FROM ELSEWHERE: ' + path\n"
        f"assert {marker!r} in inspect.getsource(mod), 'MUTANT NOT LOADED'\n"
        "cached = getattr(mod, '__cached__', None)\n"
        "assert not (cached and os.path.exists(cached)), "
        "'LOADED FROM BYTECODE: ' + str(cached)\n"
        "print(path)\n"
    )
    return _run([PY, "-c", code], timeout=120, env=_pythonpath_env())


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":           # 只核锚点（不动任何字节）
        problems = []
        for item in MUTANTS + REVERSE:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            stale = count != 1 or bool(gate_problems(name, old, new))
            print(f"{'BAD' if stale else 'OK '} {name}: "
                  f"锚点 {count} 次、变异{'有' if not gate_problems(name, old, new) else '**没有**'}改动")
            if stale:
                problems.append(name)
        # **闸门必须会失败**：锚点过期/歧义、或变异等于原文（等价变异）一律非零退出 ——
        # 一个不会失败的闸门等于没有闸门。
        if problems:
            print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
            raise SystemExit(1)
        return

    files = sorted({item[1] for item in MUTANTS + REVERSE})
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    wanted = sys.argv[1:]
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    # 预检：所有锚点都必须**恰好出现一次**——在动任何一个字节之前先全查一遍
    for item in selected:
        name, relative, old, _new, _marker, _module, _tests = item
        text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
        assert text.count(old) == 1, f"{name}: 锚点在 {relative} 里出现 {text.count(old)} 次"

    results = []
    for item in selected:
        name, _relative, _old, _new, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded = _canary(module, marker)
            if loaded.returncode != 0:
                results.append((name, "CANARY-FAILED"))
                print(f"[CANARY-FAILED] {name}\n{loaded.stdout}{loaded.stderr}")
                continue
            target = _run([PY, "-m", "pytest", "-q", *tests], env=_pythonpath_env())
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR"))
                print(f"[HARNESS-ERROR] {name}\n{target.stdout[-800:]}")
                continue
            if target.returncode != 0:
                results.append((name, "KILLED"))
                print(f"[KILLED] {name} —— {target.stdout.strip().splitlines()[-1]}")
            else:
                results.append((name, "SURVIVED"))
                print(f"[SURVIVED] {name} —— 目标用例没杀（G75：要用全量再复核）")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    killed = sum(1 for _name, status in results if status == "KILLED")
    print(f"\n{killed} / {len(results)} 条被杀；"
          f"存活/异常：{[name for name, status in results if status != 'KILLED']}")
    # **两个方向都要对**：变异体必须**被杀**，反向 canary 必须**活下来**。
    dead = {name for name, status in results if status == "KILLED"}
    alive = {name for name, status in results if status == "SURVIVED"}
    broken = [name for name, status in results if status not in ("KILLED", "SURVIVED")]
    missing = ([item[0] for item in selected if item in MUTANTS and item[0] not in dead]
               + [item[0] for item in selected if item in REVERSE and item[0] not in alive])
    if missing or broken:
        print(f"!! 应当被杀却存活 / canary 应当存活却被杀 / 运行异常：{missing + broken}")
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    main()
