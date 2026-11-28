#!/usr/bin/env python
"""Task 6（存取路径规划器）的变异测量：证明"算出取舍"这件事真的被钉住了。

每一条变异体都对应一条"必须死"的用例（都在 `tests/test_relational_planner.py`）：

* **M1 有索引就选索引**（在 `if names:` 里直接 return，不看回表成本）——"有索引就用"
  这种写法。杀它的是 `test_the_choice_flips_with_selectivity`（随机 I/O 口径下
  s = 0.95 必须走全表扫）与 `test_a_one_row_table_still_prefers_the_scan_…`。
* **M2 `indexes_on` 永远返回空**（有索引也不认）——该被
  `test_an_indexed_range_predicate_chooses_the_index` 杀。
* **M3 永远返回一个假索引**（没索引也编一个）——该被
  `test_an_unindexed_column_falls_back_to_a_full_scan` 杀。
* **M4 代价里漏掉 `INDEX_SEEK_MS`**——计划 Step 4 说它"**不一定会红**"。
  实测**会红**：n = 1、s = 1 时全表扫 0.00345 ms vs 索引 0.0084 ms，去掉查找就翻成
  索引赢，`test_a_one_row_table_still_prefers_the_scan_because_the_seek_is_not_free` 直接红。
* **M5 `reason` 里不报落选者**——计划明确要求"必须给出为什么没选另一个"。
  杀它的不止一条用例（索引那几条断言 `没选全表扫`，翻转那条断言 `没选idx_answers_voteup`）。
* **M6 `crossover_selectivity` 的减号写成加号**——8.6111 这个数字被写死在各处断言里。
* **M7 `crossover_rows` 分母 ≤ 0 时返回 0**（而不是 `math.inf`）——"很大的有限数"那种
  错的近亲：把"永远翻不了身"报成一个看起来像门槛的数。
* **M8 `op` 不校验**——它是本模块唯一**不影响代价**的输入。不校验它，它就等于被丢掉了。
* **M9 未知列不再报中文**（`schema.column_type` 那一行换成 `pass`）。
* **M10 `selectivity` / `n_rows` 越界不校验**。
* **M11 索引路的 `est_rows` 记成全表行数**（回表行数＝表大小）。
* **M12 `_ms` 退回两位小数**（就是计划原文的 `:.2f`）——1 行的表上两个代价都会印成
  `0.00`，"为什么没选另一条"于是不可核对。用例断言的是**字面量**，所以这一条会红；
  如果当初写成 `planner._ms(...) in reason`，它就会**逃生**（断言自己和自己一致）。
* **M13 全表扫路的 `est_rows` 记成命中数**。
* **M14 `crossover_selectivity` 忽略传入的 `row_fetch_ms`**（用模块常数）——
  "翻转点随口径变"这件事被拆掉。

另加两条**反向 canary**（只加注释，必须存活）：证明"杀掉"来自行为变化，
不是来自"这个文件的任何改动都会让用例红"。

**反向 canary 只看目标用例，不做全量兜底**（本脚本对 Task 3/4 的老写法的一处修正）：
老写法在目标用例通过之后还会跑一遍全量，而全量里有一条**抖动用例**
（`tests/test_compaction.py::test_the_two_workers_run_at_the_same_time_without_a_wrong_read`，
实测**干净树上 6 次里红 2 次**，报的是 `assert first["worker"]["error"]` 那条竞态断言）。
本次 R2 第一次跑就撞上它，于是"只加了一行注释"被判成 DEAD——那是**测量工具在骗人**，
与 G7/G13 同一形状。第二条理由更根本：`_apply` 已经断言"新文本 = 旧文本 + 一行注释"，
行为等价是**结构性**的，全量兜底对 canary 提供不了额外信息。变异体仍然跑全量兜底
（"这个变异体被别的用例顺手抓住了"是有用的信息）。

两道已知的闸照旧（见本目录其余变异脚本的同名说明；迁移闸那支已随 C 批删除）：canary 确认变异体**真的被加载**
（标记 + `sentidb.__file__` 指向工作区 `src`），`_collected_ok` 挡住"目标写成裸字符串
⇒ `no tests ran` 被读成 DEAD"。源文件读写全部 `newline=""`，还原是**逐字节**的。

用法：`python scripts/mutation_task6_planner.py [前缀 …]`（`--check` 只核锚点）。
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
PLANNER = "src/sentidb/relational/planner.py"
T = "tests/test_relational_planner.py"

T_INDEXED = f"{T}::test_an_indexed_range_predicate_chooses_the_index"
T_UNINDEXED = f"{T}::test_an_unindexed_column_falls_back_to_a_full_scan"
T_HIGH_SEL = f"{T}::test_on_this_library_the_index_wins_even_at_95_percent"
T_S_STAR = f"{T}::test_the_crossover_selectivity_lies_outside_the_unit_interval_on_this_library"
T_MONOTONE = f"{T}::test_a_bigger_table_pushes_the_crossover_further_out_not_in"
T_N_STAR = f"{T}::test_the_row_crossover_is_about_three_rows_which_is_why_the_index_wins_here"
T_FLIP = f"{T}::test_the_choice_flips_with_selectivity"
T_WIDE = f"{T}::test_the_wide_projection_calibration_puts_the_crossover_inside_the_measured_bracket"
T_ONE_ROW = f"{T}::test_a_one_row_table_still_prefers_the_scan_because_the_seek_is_not_free"
T_BAD_INPUT = f"{T}::test_an_unknown_table_or_column_raises_a_chinese_error"
T_OPS = f"{T}::test_the_comparison_operator_table_is_the_translators"
T_REAL_PATH = (f"{T}::test_the_chosen_path_executes_exactly_the_rows_plain_sql_returns"
               "[voteup_count->-500-index-idx_answers_voteup-61]")
T_REAL_FLIP = f"{T}::test_on_the_real_database_the_flip_appears_only_under_the_random_io_calibration"

# ---- 锚点（都是 planner.py 里**逐字**的一段）----

A_NAMES = "    names = schema.indexes_on(table, column)\n    if names:\n"
A_HIT_MS = "        hit_ms = INDEX_SEEK_MS + est_rows * ROW_FETCH_MS\n"
A_OTHERS = "    others = [c for c in candidates if c is not best]\n"
A_S_STAR = "    return (n_rows * row_scan_ms - index_seek_ms) / (n_rows * row_fetch_ms)\n"
A_INF = "        return math.inf\n"
A_OP_CHECK = ('    if op not in _COMPARISON_OPS:\n'
              "        raise ValueError(\n"
              '            f"存取路径规划不认这个运算符：{op!r}"\n'
              "            f\"（可用：{', '.join(sorted(_COMPARISON_OPS))}）\")\n")
A_COLUMN_TYPE = "    schema.column_type(table, column)          # 不存在就当场报错（中文）\n"
# `selectivity` 那两行在 `crossover_rows` 里**也有一份**，所以锚点必须带上紧随其后的
# `n_rows` 那两行才唯一（否则 `_apply` 会因为"锚点出现 2 次"直接 AssertionError）。
A_RANGES = ('    if not 0.0 <= selectivity <= 1.0:\n'
            '        raise ValueError(f"selectivity 必须落在 [0, 1]，收到 {selectivity!r}")\n'
            "    if n_rows <= 0:\n"
            '        raise ValueError(f"n_rows 必须是正整数，收到 {n_rows!r}")\n')
A_EST_INDEX = ('            kind="index", table=table, index=names[0], milliseconds=hit_ms,\n'
               "            est_rows=est_rows,\n")
A_MS = '    return f"{value:.4g}"\n'
A_EST_SCAN = "        est_rows=n_rows,\n"
A_MIN = "    best = min(candidates, key=lambda p: p.milliseconds)\n"

# `if names:` 里直接返回索引路：后面的候选构造与 `min` 都成了死代码，但语法成立。
_RETURN_INDEX = (
    "    names = schema.indexes_on(table, column)\n"
    "    if names:\n"
    "        return AccessPath(  # MUTT6M1\n"
    '            kind="index", table=table, index=names[0],\n'
    "            milliseconds=INDEX_SEEK_MS + est_rows * ROW_FETCH_MS,\n"
    '            est_rows=est_rows, reason="MUTT6M1 有索引就用")\n'
)

MUTANTS = [
    ("M1 有索引就选索引（不看回表成本）", PLANNER, A_NAMES, _RETURN_INDEX,
     "MUTT6M1", "sentidb.relational.planner", [T_FLIP, T_ONE_ROW, T_REAL_FLIP]),

    ("M2 `indexes_on` 永远返回空（有索引也不认）", PLANNER, A_NAMES,
     "    names = ()  # MUTT6M2\n    if names:\n",
     "MUTT6M2", "sentidb.relational.planner", [T_INDEXED, T_REAL_PATH]),

    ("M3 永远返回一个假索引", PLANNER, A_NAMES,
     '    names = ("idx_fake",)  # MUTT6M3\n    if names:\n',
     "MUTT6M3", "sentidb.relational.planner", [T_UNINDEXED]),

    ("M4 代价里漏掉 `INDEX_SEEK_MS`", PLANNER, A_HIT_MS,
     "        hit_ms = est_rows * ROW_FETCH_MS  # MUTT6M4\n",
     "MUTT6M4", "sentidb.relational.planner", [T_ONE_ROW]),

    ("M5 `reason` 里不报落选者", PLANNER, A_OTHERS,
     "    others = []  # MUTT6M5\n",
     "MUTT6M5", "sentidb.relational.planner", [T_INDEXED, T_HIGH_SEL, T_FLIP]),

    ("M6 `crossover_selectivity` 的减号写成加号", PLANNER, A_S_STAR,
     "    return (n_rows * row_scan_ms + index_seek_ms) / (n_rows * row_fetch_ms)  # MUTT6M6\n",
     "MUTT6M6", "sentidb.relational.planner", [T_S_STAR, T_MONOTONE]),

    ("M7 `crossover_rows` 分母 ≤ 0 时返回 0（不是 inf）", PLANNER, A_INF,
     "        return 0.0  # MUTT6M7\n",
     "MUTT6M7", "sentidb.relational.planner", [T_N_STAR]),

    ("M8 `op` 不校验", PLANNER, A_OP_CHECK,
     "    if False:  # MUTT6M8\n        raise ValueError('unreachable')\n",
     "MUTT6M8", "sentidb.relational.planner", [T_BAD_INPUT, T_OPS]),

    ("M9 未知列不再报中文", PLANNER, A_COLUMN_TYPE,
     "    pass  # MUTT6M9\n",
     "MUTT6M9", "sentidb.relational.planner", [T_BAD_INPUT]),

    ("M10 `selectivity` / `n_rows` 越界不校验", PLANNER, A_RANGES,
     "    pass  # MUTT6M10\n",
     "MUTT6M10", "sentidb.relational.planner", [T_BAD_INPUT]),

    ("M11 索引路的 `est_rows` 记成全表行数", PLANNER, A_EST_INDEX,
     '            kind="index", table=table, index=names[0], milliseconds=hit_ms,\n'
     "            est_rows=n_rows,  # MUTT6M11\n",
     "MUTT6M11", "sentidb.relational.planner", [T_INDEXED, T_FLIP]),

    ("M12 `_ms` 退回两位小数（计划原文的 `:.2f`）", PLANNER, A_MS,
     '    return f"{value:.2f}"  # MUTT6M12\n',
     "MUTT6M12", "sentidb.relational.planner", [T_ONE_ROW, T_INDEXED]),

    ("M13 全表扫路的 `est_rows` 记成命中数", PLANNER, A_EST_SCAN,
     "        est_rows=est_rows,  # MUTT6M13\n",
     "MUTT6M13", "sentidb.relational.planner", [T_UNINDEXED]),

    ("M14 `crossover_selectivity` 忽略传入的 `row_fetch_ms`", PLANNER, A_S_STAR,
     "    return (n_rows * row_scan_ms - index_seek_ms) / (n_rows * ROW_FETCH_MS)  # MUTT6M14\n",
     "MUTT6M14", "sentidb.relational.planner", [T_FLIP, T_WIDE]),
]

REVERSE = [
    ("R1 空变异（`min` 那一行前只加注释）", PLANNER, A_MIN,
     "    # MUTT6R1 反向 canary：这一行什么都不改\n" + A_MIN,
     "MUTT6R1", "sentidb.relational.planner", [T_INDEXED, T_UNINDEXED, T_FLIP]),

    ("R2 空变异（`column_type` 那一行前只加注释）", PLANNER, A_COLUMN_TYPE,
     "    # MUTT6R2 反向 canary：这一行什么都不改\n" + A_COLUMN_TYPE,
     "MUTT6R2", "sentidb.relational.planner", [T_BAD_INPUT, T_INDEXED]),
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
                # **反向 canary 不走这一步**：理由见模块 docstring（全量里有一条抖动用例）。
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
    print("\n注：反向 canary 只按**目标用例**判存活（全量里有一条与本变异无关的抖动用例，"
          "见模块 docstring）。")
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    print(f"\n杀掉 {sum(1 for item in results if item[1] == 'DEAD')} / {len(results)}"
          f"（反向 canary 必须存活）")


if __name__ == "__main__":
    main()
