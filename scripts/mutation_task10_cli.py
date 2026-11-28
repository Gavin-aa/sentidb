#!/usr/bin/env python
"""Task 10（关系 / 混合查询的 CLI 入口）的变异测量：证明这一层真的被钉住了。

每一条变异体都对应 `tests/test_cli.py` 里**必须杀死它**的那一条新用例：

* **M1 `--explain` 一条存取路径都不打**——`test_relational_explain_prints_the_index_the_join_
  order_and_both_costs`：索引那一行整段消失，`next(...)` 直接找不到。
* **M2 `--explain` 不打连接顺序**——同一条用例：`连接顺序：` 那一行消失。
  **第一版 M2 打错了地方**（去掉的是**非** `--explain` 那一处的打印）——它**存活**了，
  因为那条用例只查 `--explain` 的输出。这正是 G7 的形状：**"看起来正对着某个缺陷"
  不等于它真能杀死那个缺陷**。处置是两件事一起做：把 M2 挪到 `--explain` 那一处，
  再给"非 explain 也要报连接顺序"补一条断言（M9 就是为它准备的）。
* **M9 不打连接顺序（非 `--explain` 那一处）**——`test_relational_where_matches_raw_sql_
  row_for_row`：`query` 一直是"这次怎么查的要说出来"（计划/理由照打），relational 也一样。
* **M3 去掉开库前的谓词校验**——`test_a_bare_column_name_is_a_chinese_one_liner_with_a_
  nonzero_exit_code` 的后半段（库不存在 + 坏谓词）：报的会变成"打不开关系库"。
* **M4 `--join` 的三段顺序接反**（对端列与本表列互换）——`test_relational_where_matches_
  raw_sql_row_for_row`：连接图连不通，退出码 1。
* **M5 `hybrid` 不把关系谓词交给执行器**（只靠连接、不筛）——`test_hybrid_returns_k_rows_
  and_every_row_satisfies_the_relational_condition`：候选会从 3 条涨到 5 条，
  返回的 content_id 里出现 102，且 `m = 3` 那条断言也红。
* **M6 `hybrid` 的结果表把 content_id 与 doc_id 对调**——同一条用例：`#1` 那一行变成
  `(doc_id, content_id)`，具体的那一对 `(101, 0)` 直接红（"内容 id 与位置是两件事"）。
* **M7 `hybrid --explain` 不打顺序与理由**——`test_hybrid_explain_prints_the_chosen_order_
  and_its_reason`：`顺序：` / `理由：` 消失，剩下的 `代价：` 一行证明不了"选了哪个"。
* **M8 `--content-ids` 把 JSONL 的映射整个倒过来**——`test_hybrid_returns_k_rows...`：
  倒过来仍然是一个**双射**，所以"content_id 落在真值集合里"照样绿；杀它的是那条
  具体配对断言（`#1` 必须是 `(101, 0)`）——这正是 G7 的形状：**只断"落在某个集合里"
  对"错位一格/整体倒置"这类缺陷是无感的**。

**2026-11-28 迁锚**（旧 `query` / `relational` / `hybrid` 三个子命令已被 `mm-query` /
`mm-relational` / `mm-hybrid` 取代）：M1 / M2 / M3 / M5 / M7 / M9 / R1 的锚点按**当前
`src/sentidb/cli.py` 里等价的那个行为**重写（`_access_path_lines` / `_print_access_paths`
/ `_predicate_sql` / `_content_ids_bridge` 在 `src/` 里已经 **0 次命中**）；M6 / M8 的目标
在当前源码里**完全不存在**（`MultiModelStore.hybrid` 的参数表里没有 `content_ids=`，
`content_id` 在 `src/` 的代码里 0 次命中），没有等价行为可锚，故删除。⚠️ 下面每条点名的
`tests/test_cli.py::test_*` 用例今日**已不在** `tests/test_cli.py` 里（那一节只剩注释）——
本文件这一轮只修锚点，用例名那一层另行处置。

另加两条**反向 canary**（只加注释，必须存活）：证明"杀掉"来自行为变化，不是"改这个文件
里的任何东西都会让用例红"。两道已知的闸照旧：变异体**真被加载**（标记 + `sentidb.__file__`
指向工作区 `src`）、`_collected_ok` 挡住"目标写成裸字符串 ⇒ `no tests ran` 被读成 DEAD"。
源文件读写全部 `newline=""`，还原是**逐字节**的。

用法：`python scripts/mutation_task10_cli.py [前缀 …]`（`--check` 只核锚点）。
跑之前被改的文件必须是干净的（先提交）。
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
from mutation_anchors import clean_tree_problem, gate_problems, is_canary  # --check 严格闸门：去注释/空白后 `new` 必须真的不同（反向 canary 按名字豁免）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
S = "src/sentidb/cli.py"
T = "tests/test_cli.py"

T_REL = f"{T}::test_relational_where_matches_raw_sql_row_for_row"
T_EXPLAIN = f"{T}::test_relational_explain_prints_the_index_the_join_order_and_both_costs"
T_BARE = f"{T}::test_a_bare_column_name_is_a_chinese_one_liner_with_a_nonzero_exit_code"
T_HYBRID = (f"{T}::test_hybrid_returns_k_rows_and_every_row_satisfies_the_"
            f"relational_condition")
T_HY_EXPLAIN = f"{T}::test_hybrid_explain_prints_the_chosen_order_and_its_reason"

# ---- 锚点（cli.py 里**逐字**的一段）----
#
# 2026-11-28：旧的三条命令（`query` / `relational` / `hybrid`）连同它们的辅助函数一起
# 被 `mm-query` / `mm-relational` / `mm-hybrid` 取代，原锚点全部 0 次命中。下面每一条
# 都换成**当前源码里等价的那个行为**，并且仍然只在源码里出现一次。

#: M1 / R1：「这次是谁在回答」那一行（`取数：row_reads=…（index / scan / join / result:…）`）。
#: 旧 M1 空掉的是 `_access_path_lines` 的打印循环；今天存取路径只从这一行的括注里出来。
A_PATHS = ("    lines.append(f\"{REPORT_PREFIX} 取数：row_reads={readings['scanned']}\"\n"
           "                 f\"（{readings['index'] or '无'}）\")\n")

#: M2：连接那条取数路径的标签（`join:answer+follows`）——加号后面那串就是**连接顺序**。
A_JOIN_INDEX = ("            readings[\"index\"] = "
                "f\"join:{kind}+{'/'.join(t for t, _d, _s in joins)}\"\n")

#: M3：谓词校验（`--where` / `--author` 的每一列必须在每个 kind 里都存在 ⇒ 3）。
#: 旧的"开库**前**"那一半随旧链路消失（今天的 `_relational_cli_check` 不解析谓词），
#: 留下的等价行为就是这一处"列不存在 ⇒ 一句中文 + 非零退出码"。
A_PRECHECK = ("    if check_columns:\n"
              "        _check_where_columns(node, kinds, columns, where_text=checked)\n"
              "    return node\n")

#: M4：`--join` 三段顺序（这一条本轮**仍然 OK**，别动）。
A_JOINS = "        joins.append((parts[0], parts[1], parts[2]))\n"

#: M5：关系条件（`--min-voteup` 那个下限）交给执行器的那一处。
A_HYBRID_CALL = ("        result = store.hybrid(args.query, follower=args.follower,\n"
                 "                              min_voteup=args.min_voteup, k=args.k, "
                 "order=args.order)\n")

#: M7：`--explain` 与真跑**共用**的计划行（顺序一行 + 理由一行）。
A_PLAN_LINES = (
    "    return [\n"
    "        f\"计划：order={plan.order}（请求 {plan.requested_order}）\",\n"
    "        f\"关系侧候选：m = {plan.m_rows} 条；向量库存活 n_live = {plan.n_live}\",\n"
    "        f\"代价：关系先 {plan.relational_ms:.3f} ms（{plan.m_rows} 行 × pre 内核）；\"\n"
    "        f\"向量先 {plan.vector_ms:.3f} ms（{plan.n_live} 行 × post 内核）；\"\n"
    "        f\"翻转点 m* = {plan.crossover_rows:.0f} 行\",\n"
    "        f\"理由：{plan.reason}\",\n"
    "    ]\n")

#: M9：说明行里的 `join=…`（存取路径**之外**那一处的连接关系）。
A_JOIN_NOTE = ("    if options[\"joins\"]:\n"
               "        base = kinds[0]\n"
               "        query.append(\"join=\" + \"、\".join(\n"
               "            f\"{base}.{other} = {table}.{own}\"\n"
               "            for table, other, own in options[\"joins\"]))\n")

MUTANTS = [
    ("M1 --explain 一条存取路径都不打", S, A_PATHS,
     "    lines.append(f\"{REPORT_PREFIX} 取数：row_reads={readings['scanned']}\"\n"
     "                 \"（无）\")  # MUTT10M1：一条存取路径都不打\n",
     "MUTT10M1", "sentidb.cli", [T_EXPLAIN]),

    ("M2 --explain 不打连接顺序", S, A_JOIN_INDEX,
     "            readings[\"index\"] = f\"join:{kind}\"  # MUTT10M2：连接顺序不再报\n",
     "MUTT10M2", "sentidb.cli", [T_EXPLAIN]),

    ("M3 去掉开库前的谓词校验", S, A_PRECHECK,
     "    if check_columns:\n"
     "        pass  # MUTT10M3：谓词校验（列必须存在）整段去掉\n"
     "    return node\n",
     "MUTT10M3", "sentidb.cli", [T_BARE]),

    ("M4 --join 的三段顺序接反", S, A_JOINS,
     "        joins.append((parts[0], parts[2], parts[1]))  # MUTT10M4\n",
     "MUTT10M4", "sentidb.cli", [T_REL]),

    ("M5 hybrid 不把关系谓词交给执行器", S, A_HYBRID_CALL,
     "        result = store.hybrid(args.query, follower=args.follower,\n"
     "                              min_voteup=0, k=args.k, "
     "order=args.order)  # MUTT10M5\n",
     "MUTT10M5", "sentidb.cli", [T_HYBRID]),

    # M6 的目标（旧 `hybrid` 结果表里 `content_id` / `doc_id` 两列对照）已移除：今天
    # `mm-hybrid` 的结果表只有 `分数 \t src_id \t 正文` **一列身份**，`content_id` 在
    # `src/` 的代码里 0 次命中——"两个 id 对调、仍是双射"那个缺陷形态写不出来，故删除。

    ("M7 hybrid --explain 不打顺序与理由", S, A_PLAN_LINES,
     "    return [\n"
     "        f\"关系侧候选：m = {plan.m_rows} 条；向量库存活 n_live = {plan.n_live}\",\n"
     "        f\"代价：关系先 {plan.relational_ms:.3f} ms（{plan.m_rows} 行 × pre 内核）；\"\n"
     "        f\"向量先 {plan.vector_ms:.3f} ms（{plan.n_live} 行 × post 内核）；\"\n"
     "        f\"翻转点 m* = {plan.crossover_rows:.0f} 行\",  # MUTT10M7：顺序与理由都不打\n"
     "    ]\n",
     "MUTT10M7", "sentidb.cli", [T_HY_EXPLAIN]),

    # M8 的目标（`--content-ids` 那座"关系侧 content_id ↔ 向量侧 doc_id"的桥）已移除：
    # `MultiModelStore.hybrid` 的参数表里没有 `content_ids=`（`test_the_new_query_takes_no_
    # content_ids_bridge` 钉着），`src/` 里也没有第二份映射实现——没有等价行为可锚，故删除。

    ("M9 不打连接顺序（非 --explain 那一处）", S, A_JOIN_NOTE,
     "    if options[\"joins\"]:\n"
     "        pass  # MUTT10M9：说明行里的连接关系不再报\n",
     "MUTT10M9", "sentidb.cli", [T_REL]),
]

REVERSE = [
    ("R1 空变异（存取路径那个循环前只加注释）", S, A_PATHS,
     "    # MUTT10R1 反向 canary：这一行什么都不改\n" + A_PATHS,
     "MUTT10R1", "sentidb.cli", [T_EXPLAIN, T_HYBRID]),

    ("R2 空变异（--join 那一行前只加注释）", S, A_JOINS,
     "        # MUTT10R2 反向 canary：这一行什么都不改\n" + A_JOINS,
     "MUTT10R2", "sentidb.cli", [T_REL, T_HYBRID]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed)", stdout) is not None


def _apply(item):
    name, relative, old, new, _marker, _module, _tests = item
    path = os.path.join(ROOT, relative)
    original = _read(path)
    newline = "\r\n" if "\r\n" in original else "\n"
    normalized = original.replace("\r\n", "\n")
    if normalized.count(old) != 1:
        raise AssertionError(f"{name}: 锚点在 {relative} 里出现 {normalized.count(old)} 次")
    mutated = normalized.replace(old, new)
    assert mutated != normalized, f"{name}: 变异没有改动任何字节"
    io.open(path, "w", encoding="utf-8", newline="").write(mutated.replace("\n", newline))
    return path, original


def _canary(module, marker):
    code = (
        "import inspect\n"
        f"import {module} as mod\n"
        "source = inspect.getsource(mod)\n"
        f"assert {marker!r} in source, 'MUTANT NOT LOADED'\n"
        "import sentidb\n"
        "print(sentidb.__file__)\n"
    )
    return _run([PY, "-c", code], timeout=120)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        for item in MUTANTS + REVERSE:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            note = ""
            if count == 1:
                # 第二道判据也印在同一行上：**锚点唯一**与**变异真的改了代码**是两件事，
                # 只印前者时"锚点 OK、变异只差注释"那一档要在别处才看得见。
                note = ("、空变异（反向 canary：只加注释，豁免）" if is_canary(name)
                        else ("、变异有改动" if not gate_problems(name, old, new)
                              else "、变异没改动"))
            print(f"{'OK ' if count == 1 else 'BAD'} {name}: 锚点 {count} 次{note}")
        # **闸门必须会失败**（2026-10-01）：锚点过期/歧义、或变异等于原文（等价变异），
        # 一律非零退出。原先这里只打印不失败 —— 一个不会失败的闸门等于没有闸门。
        problems = [it[0] for it in MUTANTS + REVERSE
                    if _read(os.path.join(ROOT, it[1])).replace("\r\n", "\n").count(it[2]) != 1
                    or it[3] == it[2]
                    or gate_problems(it[0], it[2], it[3])]
        if problems:
            print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
            raise SystemExit(1)
        return

    files = sorted({item[1] for item in MUTANTS + REVERSE})
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    wanted = sys.argv[1:]
    for item in MUTANTS + REVERSE:
        name, _relative, _old, _new, _marker, _module, tests = item
        assert isinstance(tests, list) and tests, f"{name}: 目标用例必须是**列表**"
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    results = []
    for item in selected:
        name, _relative, _old, _new, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded = _canary(module, marker)
            if loaded.returncode != 0 or os.path.join("src", "sentidb") not in loaded.stdout:
                results.append((name, "CANARY-FAILED", loaded.stdout + loaded.stderr))
                print(f"[CANARY-FAILED] {name}\n{loaded.stdout}{loaded.stderr}")
                continue
            target = _run([PY, "-m", "pytest", "-q", *tests])
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR", target.stdout[-500:]))
                print(f"[HARNESS-ERROR] {name}\n{target.stdout[-800:]}")
                continue
            killed = target.returncode != 0
            dead = [line for line in target.stdout.splitlines() if line.startswith("FAILED")]
            results.append((name, "DEAD" if killed else "SURVIVED",
                            "; ".join(dead[:3]) or target.stdout.splitlines()[-1]))
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} "
                  f"loaded={loaded.stdout.strip()}", flush=True)
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    for name, verdict, _detail in results:
        if name.startswith("R") and verdict != "SURVIVED":
            print(f"!! 反向 canary 没存活：{name} —— 判据有问题")
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    print(f"\n杀掉 {sum(1 for item in results if item[1] == 'DEAD')} / {len(results)}"
          f"（反向 canary 必须存活）")


if __name__ == "__main__":
    main()
