#!/usr/bin/env python
"""Task 7（连接执行）的变异测量：证明"下推、连接顺序、真值对拍"这三件事真的被钉住了。

每一条变异体都对应一条"必须死"的用例（都在 `tests/test_join.py`）：

* **M1 谓词不下推**（第一步的估计行数取全表）——计划 Step 2 那句"证据不是结果对，
  要看第一步的估计行数"就是为它写的。杀它的是
  `test_the_predicate_is_pushed_before_the_join` 与 `test_the_pushdown_numbers_with_and_without`。
* **M2 `pushed` 不记录**（`EXPLAIN` 里看不见下推）——`test_the_executor_reports_the_plan_it_actually_used`
  断的是字面量 `answers=3（下推 1 条谓词：…）`，只断 `est_rows` 的话它会逃生。
* **M3 连接顺序写死成基表优先**（永远从 `base` 起）——杀它的是
  `test_the_plan_starts_from_the_most_selective_table` 与
  `test_the_join_order_changes_when_the_table_sizes_change`。
* **M4 顺序反着挑**（挑估计**最大**的表起）。
* **M5 边的换向去掉**（只能并入 `joins` 里点名的表）——`users` 起头时 `answers` 就并不进来，
  连不上时报错，`test_the_join_order_changes_…` 与真库 witness 一起红。
* **M6 顶层 `OR` 不拒绝**（按 `AND` 拆开）——`test_a_top_level_or_is_refused_not_silently_split`。
* **M7 裸列名不报错**（当成"任何一张表都算"）。
* **M8 参数不按片段切开**（整包传给每一步）——`test_the_second_table_is_applied_where_…`
  与真库 witness 会红（参数错位/数量对不上）。
* **M9 分块大小改成无穷**（一次绑完所有键）——`test_the_chunked_fetch_…` 断的是
  "IN 起码发两次"，所以它会红；这也是真库上 1,040 个键会踩到的那个坑。
* **M10 NULL 连接键不丢**——`test_a_null_join_key_matches_nothing_like_sql_does` 的第二层断言
  （绑下去的键参数里没有 None）直接红。
* **M11 亲和性校验去掉**——`test_a_cross_affinity_join_key_is_refused` 红。
* **M12 投影重名不报错**（随便取一张表的列）——`test_an_ambiguous_or_unknown_projection_column_is_refused`。
* **M13 默认投影改成"最后一张表的主键"**（就是计划 Step 2 原稿的返回口径）——
  `test_the_join_matches_sqlite_exactly` 立刻 `KeyError: answer_id`。
* **M14 `WHERE` 里的谓词一条都不应用**（下推变成"丢掉了"）——结果**多返回**行，
  与 SQLite 的对拍红（这正是"下推失效"与"结果对"分得开的证据）。
* **M15 右边整表读进来，不看连接键**（笛卡尔积）——`test_tables_are_joined_not_cross_joined`。
* **M16 `_edge_to` 不做"对端表必须已解析"的检查**（随便接一张表）——连不上时报错的用例红。

另加两条**反向 canary**（只加注释，必须存活）：证明"杀掉"来自行为变化，不是来自
"这个文件的任何改动都会让用例红"。反向 canary 只看目标用例，不做全量兜底
（理由见 `mutation_task6_planner.py` 的模块 docstring：全量里有一条与本变异无关的抖动用例）。

两道已知的闸照旧：canary 确认变异体**真的被加载**（标记 + `sentidb.__file__` 指向工作区 `src`），
`_collected_ok` 挡住"目标写成裸字符串 ⇒ `no tests ran` 被读成 DEAD"。
源文件读写全部 `newline=""`，还原是**逐字节**的。

用法：`python scripts/mutation_task7_join.py [前缀 …]`（`--check` 只核锚点）。
跑之前被改的文件必须是干净的。
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
from mutation_anchors import clean_tree_problem, gate_problems  # --check 严格闸门：去注释/空白后 `new` 必须真的不同（反向 canary 按名字豁免）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
JOIN = "src/sentidb/relational/join.py"
T = "tests/test_join.py"

T_MATCH = f"{T}::test_the_join_matches_sqlite_exactly"
T_PROJ = f"{T}::test_the_projection_can_span_several_tables"
T_SECOND = f"{T}::test_a_predicate_on_the_second_table_is_applied_where_that_table_is_resolved"
T_CROSS = f"{T}::test_tables_are_joined_not_cross_joined"
T_PUSH = f"{T}::test_the_predicate_is_pushed_before_the_join"
T_NUMBERS = f"{T}::test_the_pushdown_numbers_with_and_without"
T_REPORTS = f"{T}::test_the_executor_reports_the_plan_it_actually_used"
T_WITHOUT = f"{T}::test_without_pushdown_the_numbers_are_bigger_but_the_rows_are_the_same"
T_START = f"{T}::test_the_plan_starts_from_the_most_selective_table"
T_ORDER = f"{T}::test_the_join_order_changes_when_the_table_sizes_change"
T_DETERMINISTIC = f"{T}::test_the_join_order_is_deterministic"
T_EXPLAIN = f"{T}::test_explain_names_the_join_order_and_each_steps_estimated_rows"
T_OR = f"{T}::test_a_top_level_or_is_refused_not_silently_split"
T_BARE = f"{T}::test_a_bare_column_in_the_predicate_is_refused"
T_AMBIG = f"{T}::test_an_ambiguous_or_unknown_projection_column_is_refused"
T_PARAMS = f"{T}::test_a_wrong_parameter_count_is_refused_before_sqlite_sees_it"
T_TABLES = f"{T}::test_an_unknown_table_or_a_self_join_is_refused"
T_NULL = f"{T}::test_a_null_join_key_matches_nothing_like_sql_does"
T_AFFINITY = f"{T}::test_a_cross_affinity_join_key_is_refused"
T_EMPTY = f"{T}::test_an_empty_left_side_returns_no_rows"
T_CHUNK = f"{T}::test_the_chunked_fetch_does_not_change_the_result"
T_REAL = (f"{T}::test_on_the_real_database_every_witness_matches_sqlite_row_for_row")
# ⚠️ 用例名 2026-10-02 改过：去掉了名字里的 "by_6x" ✗ —— 那个数**本来就不对**
# （老数 3242/620 = 5.23×、新数 3604/657 = 5.49×，都不是 6 ✓）。
# **改名必须改这里** ✗ —— 不改的话这个变异体会变成"没跑任何用例 ⇒ 杀掉 0/1" ✗
# （本仓库踩过一次：task8 的 T_SCOPE ✓）。
T_REAL_PUSH = f"{T}::test_on_the_real_database_the_pushdown_shrinks_the_first_step"
T_REAL_PROJ = f"{T}::test_on_the_real_database_a_three_column_projection_matches_sqlite"

# ---- 锚点（都是 join.py 里**逐字**的一段）----

A_EST = "    est = {t: int(round(n_rows[t] * sel[t])) for t in tables}\n"
A_START = "    start = min(tables, key=lambda t: (est[t], t != base, t))\n"
A_KEY = "            key = (est[t], t)\n"
A_FORWARD_ONLY = "            on = _edge_to(t, resolved, joins)\n"
A_PUSHED = "    return tuple((pushed or {}).get(table, ()))\n"
A_OR = ('                if keyword == "OR":\n'
        "                    raise ValueError(\n")
A_REFS = ("    if not refs:\n"
          "        raise ValueError(\n")
A_AFFINITY = ("        if mine != theirs:\n"
              "            raise ValueError(\n")
A_AMBIG = "    if len(holders) > 1:\n"
A_DEFAULT_SELECT = ('        specs = [(None, f"{base}.{c}") for c in schema.PRIMARY_KEYS[base]]\n')
A_WHERE_OF = ('    where_of = {t: (" AND ".join(f for f, _ in items) or None)\n'
              "                for t, items in by_step.items()}\n"
              "    params_of = {t: tuple(v for _, fp in items for v in fp)\n"
              "                 for t, items in by_step.items()}\n")
A_STEP_FETCH = ('            marks = ", ".join("?" * len(chunk))\n'
                '            conds = [f"{step.table}.{own_col} IN ({marks})"]\n'
                "            if where:\n"
                "                conds.insert(0, where)\n"
                "            p = params_of[step.table] + tuple(chunk)\n")
A_FORWARD_ONLY = "            on = _edge_to(t, resolved, joins)\n"
A_NONE_DROP = ("            if value is None:          # SQL 的 `=` 不匹配 NULL；Python 的 == 会\n"
               "                continue\n")
A_CHUNK = "    for at in range(0, len(keys), size):\n"
A_SCAN = "    rows = _scan(store, first, where_of[first], params_of[first])\n"
A_PROJ_ROW = "    return JoinResult([{name: row[key] for name, key in cols} for row in rows], plan)\n"

MUTANTS = [
#: **M13「默认投影改成最后一张表的主键」已退役**（2026-10-01）：
#: 那套"默认投影 = 基表主键"的逻辑在 Task 11 重写之后**搬到了 `relational/sqlite_join.py:315`**
#: （`specs = [(None, f"{base}.{c}") for c in schema.PRIMARY_KEYS[base]]` —— SQL 那条路）。
#: `join.py` 里已经没有这个概念：现在的投影是 `_qualify`，**全部列都限定后带出来**。
#: 覆盖它的现在是 `mutation_line5_task11_join.py` 与 `sqlite_join` 自己的用例。


#: ## 两条**已退役**的变异体（2026-10-01）
#:
#: 它们测的行为在 Task 11 重写 `relational/join.py` 之后**不存在了**，所以从 `MUTANTS` 移出。
#: **不是"删掉省事"**——每一条都写明"为什么不在了、现在由什么覆盖"：
#:
#: * **M6 顶层 OR 不拒绝（按 AND 拆开）**：那是**旧 `where_sql` 切分器**的行为。
#:   现在谓词一律以 AST 进来、`Or`/`Not` 由 `executor` 逐行判定，`join.py` 的模块 docstring
#:   明确写着"**这一层不拒绝任何节点类型**（G115 推论 1）"⇒ 该行为**在设计上被删掉了**。
#:   覆盖它的现在是 `tests/test_join_exec.py` 的 OR 用例与 `mutation_line5_task11_join.py`。
#: * **M9 分块大小改成无穷（一次绑完所有键）**：那是**旧实现**的 `IN (?,?,…)` 分块。
#:   现在是**逐键探测**（每个键一次 `executor.execute`），没有"分块"这个参数 ⇒ 无处可落。
#:   覆盖它的是 M15（不看连接键 = 笛卡尔积）与逐键探测那一段的用例。

    ("M1 谓词不下推（估计取全表）", JOIN, A_EST,
     "    est = {t: int(n_rows[t]) for t in tables}  # MUTT7M1\n",
     "MUTT7M1", "sentidb.relational.join", [T_PUSH, T_NUMBERS, T_REPORTS, T_WITHOUT, T_REAL_PUSH]),

    ("M2 `pushed` 不记录（EXPLAIN 看不见下推）", JOIN, A_PUSHED,
     "    return ()  # MUTT7M2\n",
     "MUTT7M2", "sentidb.relational.join", [T_REPORTS, T_SECOND, T_REAL_PUSH]),

    ("M3 连接顺序写死成基表优先", JOIN, A_START,
     "    start = base  # MUTT7M3\n",
     "MUTT7M3", "sentidb.relational.join",
     [T_START, T_ORDER, T_REPORTS, T_REAL, T_REAL_PUSH]),

    ("M4 顺序反着挑（挑估计最大的表起）", JOIN, A_START,
     "    start = max(tables, key=lambda t: (est[t], t != base, t))  # MUTT7M4\n",
     "MUTT7M4", "sentidb.relational.join", [T_START, T_ORDER, T_REAL]),

    ('M5 边的换向去掉（只能并入 joins 点名的表）', 'src/sentidb/relational/join.py',
     '            on = _edge_to(t, resolved, joins, columns)\n',
     '            on = _edge_to(t, resolved, joins)  # MUTT7M5（换向去掉：只能并入 joins 点名的表）\n',
     'MUTT7M5', 'sentidb.relational.join', ['tests/test_join.py::test_the_join_order_changes_when_the_table_sizes_change', 'tests/test_join.py::test_on_the_real_database_every_witness_matches_sqlite_row_for_row', 'tests/test_join.py::test_the_plan_starts_from_the_most_selective_table']),

    ('M7 裸列名不报错（当成能对上）', 'src/sentidb/relational/join.py',
     '    for field in executor._fields_of(part):\n        table, _column = executor._split_field(field)\n        if table not in tables:\n',
     '    for field in executor._fields_of(part):\n        try:                                   # MUTT7M7（裸列名不报错，当成能对上）\n            table, _column = executor._split_field(field)\n        except ValueError:\n            table, _column = tables[0], field\n        if table not in tables:\n',
     'MUTT7M7', 'sentidb.relational.join', ['tests/test_join.py::test_a_bare_column_in_the_predicate_is_refused']),

    ('M8 参数不按片段切开（整包传给每一步）', 'src/sentidb/relational/join.py',
     '            node_probe = probe if not local[table] else And((probe, *local[table]))\n',
     '            node_probe = probe if not local[table] else And(  # MUTT7M8：整包传给每一步\n                (probe, *[p for parts in local.values() for p in parts]))\n',
     'MUTT7M8', 'sentidb.relational.join', ['tests/test_join.py::test_a_predicate_on_the_second_table_is_applied_where_that_table_is_resolved', 'tests/test_join.py::test_a_wrong_parameter_count_is_refused_before_sqlite_sees_it']),

    ('M10 NULL 连接键不丢', 'src/sentidb/relational/join.py',
     '            value = row[key]\n            if value is None:            # SQL 的 `=` 对 NULL 是 unknown，不匹配任何行\n                continue\n',
     '            value = row[key]  # MUTT7M10（NULL 也当键收进去）\n',
     'MUTT7M10', 'sentidb.relational.join', ['tests/test_join.py::test_a_null_join_key_matches_nothing_like_sql_does']),

    ('M11 亲和性校验去掉', 'src/sentidb/relational/join.py',
     '        _check_affinity(table, own_col, other_col, holders, columns)\n',
     '        pass  # MUTT7M11（亲和性校验去掉）\n',
     'MUTT7M11', 'sentidb.relational.join', ['tests/test_join.py::test_a_cross_affinity_join_key_is_refused']),

    ('M12 投影重名不报错（随便取一张表）', 'src/sentidb/relational/join.py',
     '        seen = owner.setdefault(column, table)\n        if seen != table:\n            raise ValueError(\n',
     '        seen = owner.setdefault(column, table)\n        if False:  # MUTT7M12（投影重名不报错，随便取一张表）\n            raise ValueError(\n',
     'MUTT7M12', 'sentidb.relational.join', ['tests/test_join.py::test_an_ambiguous_or_unknown_projection_column_is_refused']),

    ('M14 谓词一条都不应用（下推变成丢掉）', 'src/sentidb/relational/join.py',
     '    node_first = _conjunction(local[first])\n    if node_first is None:\n        node_first = _always_true(first)\n',
     '    node_first = _always_true(first)  # MUTT7M14（谓词一条都不应用）\n',
     'MUTT7M14', 'sentidb.relational.join', ['tests/test_join.py::test_the_join_matches_sqlite_exactly', 'tests/test_join.py::test_a_predicate_on_the_second_table_is_applied_where_that_table_is_resolved', 'tests/test_join.py::test_without_pushdown_the_numbers_are_bigger_but_the_rows_are_the_same', 'tests/test_join.py::test_on_the_real_database_every_witness_matches_sqlite_row_for_row']),

    ('M15 后并入的表不看连接键（笛卡尔积）', 'src/sentidb/relational/join.py',
     '            probe = Compare(f"{table}.{own_col}", "=", key)\n',
     '            probe = _always_true(table)  # MUTT7M15（不看连接键 = 笛卡尔积）\n',
     'MUTT7M15', 'sentidb.relational.join', ['tests/test_join.py::test_tables_are_joined_not_cross_joined', 'tests/test_join.py::test_the_join_matches_sqlite_exactly', 'tests/test_join.py::test_on_the_real_database_every_witness_matches_sqlite_row_for_row']),

    ('M16 投影不合并（只留最后一个键）', 'src/sentidb/relational/join.py',
     '                joined.append({**left, **{f"{table}.{name}": v for name, v in raw.items()}})\n',
     '                joined.append({f"{table}.{name}": v for name, v in raw.items()})  # MUTT7M16\n',
     'MUTT7M16', 'sentidb.relational.join', ['tests/test_join.py::test_the_projection_can_span_several_tables', 'tests/test_join.py::test_on_the_real_database_a_three_column_projection_matches_sqlite']),
]

REVERSE = [
    ("R1 空变异（`min` 那一行前只加注释）", JOIN, A_START,
     "    # MUTT7R1 反向 canary：这一行什么都不改\n" + A_START,
     "MUTT7R1", "sentidb.relational.join", [T_START, T_ORDER, T_MATCH, T_REAL]),

    ("R2 空变异（`_check_affinity` 那两行前只加注释）", JOIN, A_KEY,
     "    # MUTT7R2 反向 canary：这一行什么都不改\n" + A_KEY,
     "MUTT7R2", "sentidb.relational.join", [T_ORDER, T_AFFINITY, T_MATCH]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译（理由见 `mutation_p8_provenance.py` 的同名函数）。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed)", stdout) is not None


def _apply(item):
    """按 `(旧, 新)` 替换一次；锚点先规整成 `\\n` 再匹配（仓库里的文件可能是 CRLF）。"""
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
            name, relative, old, _new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 else 'BAD'} {name}: 锚点 {count} 次")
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
            scope = "目标用例"
            tail = target.stdout
            if not killed and not name.startswith("R"):
                # 变异体没被目标用例杀死时，看看全量里有没有别的用例顺手抓住它。
                # **反向 canary 不走这一步**：理由见模块 docstring。
                full = _run([PY, "-m", "pytest", "-q"])
                if not _collected_ok(full.stdout):
                    results.append((name, "HARNESS-ERROR", full.stdout[-500:]))
                    continue
                killed = full.returncode != 0
                scope = "全量"
                tail = full.stdout
            dead = [line for line in tail.splitlines() if line.startswith("FAILED")]
            results.append((name, "DEAD" if killed else "SURVIVED",
                            f"[{scope}] " + ("; ".join(dead[:3]) or tail.splitlines()[-1])))
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} ({scope}) "
                  f"loaded={loaded.stdout.strip()}", flush=True)
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    for name, verdict, _detail in results:
        if name.startswith("R") and verdict != "SURVIVED":
            print(f"!! 反向 canary 没存活：{name} —— 判据有问题（目标用例也红了？）")
    print("\n注：反向 canary 只按**目标用例**判存活（全量里有一条与本变异无关的抖动用例）。")
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    print(f"\n杀掉 {sum(1 for item in results if item[1] == 'DEAD')} / {len(results)}"
          f"（反向 canary 必须存活）")


if __name__ == "__main__":
    main()
