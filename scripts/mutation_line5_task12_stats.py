"""线 5 Task 12（按列的统计 → 估计入口 → 连接规划器）的变异测量：每条变异先证明
**真的被加载**，再看用例咬不咬。

做法与 Task 1–11 的脚本逐字同源（G66 第 ③ 条办法：工作区里原地改、跑、改回）。每条
变异体带唯一标记（`MUTT12…`），改完先在子进程里 import 目标模块、从 `inspect.getsource`
里确认标记在、并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——没有这一步，
"全杀"可能量的是没改过的代码。**`CANARY-FAILED` 永远当骨架错误看，绝不能读成"杀不掉"**。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 |
|---|---|
| 认不出的字段仍按"全部命中"（`return _Leaf(1.0)`） | `…unknown_column_is_not_reported_as_all_rows` |
| 等值那一支改回旧兜底（`1/n_live`） | 同上（第二条断言） |
| "未知"只给数、不带理由 | 同上（`unknown` / `note` 为空） |
| 未知不往上传（`and` 那一支丢掉） | `…reported_through_a_conjunction…` |
| 未知不去重 | 同上（同一列念两遍） |
| 列统计答不了时返回 0（把缺口说成结论） | `…cannot_answer_is_not_a_conclusion` |
| 注入点自己重写算术（忽略运算符） | `…injection_point_and_the_public_entry_agree` + `…decide_the_join_order` |
| 低基数列也分桶（不用精确取值计数） | `…answered_exactly_on_a_low_cardinality_column` |
| 取值计数那条路的 `<` 写成 `<=`（`>` 写成 `>=`） | 同上（数字是手算出来的） |
| 分桶那条路去掉整数后继 | `…answered_on_a_bucketed_column` |
| `列 = v` 不夹上界 | `…point_estimate_stays_a_proportion` |
| 桶摊分"沾边就算整个" | `…not_exactly_right_and_the_error_is_bounded`（估 0.633 = 实测） |
| 空列也产出一张分布 | `…with_no_rows_contributes_no_column_statistics` |
| `None` 也计入这一列的行数 | `…null_values_are_not_rows_of_that_column` |
| 取值上限不生效（整列硬记） | `…too_many_distinct_values_is_left_without_statistics` |
| 列统计不落盘时不报错（静默丢） | `…not_silently_dropped_when_writing` |
| 关系侧快照的 `n_docs` 用存活行数 | `…counts_tombstones_the_way_the_class_says` |
| 不校验"分布挂错了地方" | `…contradicts_itself_is_rejected_at_construction` |
| `with_column_histogram` 什么都不换 | `…estimate_follows_the_histogram_of_that_column` |
| 字段形状的桥也接受裸名 | 几乎每一条（`_split_field` 那一侧） |
| `estimate_selectivity` 丢掉下界 | `test_optimizer_stats.py::…floor_and_the_ceiling` |
| **认不出的节点类型也按未知**（改错地方） | 计划自己那条 `…custom_predicate_object_is_one` |
| **`join._every_row` 改成 0.333**（改那个不许动的默认值） | 本 Task 补的 `…default_estimator_never_reads_the_column_statistics` |

最后两条是**边界守卫**：它们量的不是"新功能对不对"，而是"有没有改错地方"。

## `M23` 的特别读数：计划 ⚠️ 块说"Task 11 的用例钉着它"——实测不成立

`M23` 把 `join._every_row` 从 `1.0` 改成 `0.333`。计划 ⚠️ 块写着
"Task 11 的用例钉着它（'全按 1.0 估时起点该是那张 6 行的小表'）"，而那条用例传的是
`selectivity_of=lambda *a: 1.0`（**显式注入**）——它钉的是注入点的语义，不是默认值。
脚本对 M23 额外跑一遍 `tests/test_join_exec.py`（Task 11 自己的 27 条）并打印读数：
**一条都不红**。所以本 Task 补了那条判据（见计划 G117），加完之后 M23 才是 DEAD。

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身有问题
（或者工作区里还有别的未提交改动在假杀）。脚本里带**还原后基线复核**：全量里红的用例先在
还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。

用法：`python scripts/mutation_line5_task12_stats.py [前缀 …]`；
`--check` 只核锚点、不动任何字节。跑完自动还原，跑之前要求被改的源文件在 git 里干净，
跑完再核对一次。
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

ST = "src/sentidb/optimizer/stats.py"
MM = "src/sentidb/multimodel.py"
JN = "src/sentidb/relational/join.py"
NEW = "tests/test_stats_to_planner.py"
OLD = "tests/test_optimizer_stats.py"
T11 = "tests/test_join_exec.py"

T_UNKNOWN = f"{NEW}::test_a_column_without_statistics_is_not_reported_as_all_rows"
T_MERGE = f"{NEW}::test_the_unknown_column_is_reported_through_a_conjunction_and_deduplicated"
T_CANNOT = f"{NEW}::test_a_distribution_that_cannot_answer_is_not_a_conclusion"
T_FOLLOWS = f"{NEW}::test_the_estimate_follows_the_histogram_of_that_column"
T_NOT_FOLLOWS = f"{NEW}::test_the_estimate_does_not_follow_another_columns_histogram"
T_BOUNDED = f"{NEW}::test_the_estimate_is_not_exactly_right_and_the_error_is_bounded"
T_DEFAULT = f"{NEW}::test_the_default_estimator_never_reads_the_column_statistics"
T_ORDER = f"{NEW}::test_the_column_statistics_really_decide_the_join_order"
T_AGREE = f"{NEW}::test_the_injection_point_and_the_public_entry_agree"
T_EXACT_OPS = f"{NEW}::test_every_operator_is_answered_exactly_on_a_low_cardinality_column"
T_BUCKET_OPS = f"{NEW}::test_every_operator_is_answered_on_a_bucketed_column"
T_POINT = f"{NEW}::test_a_point_estimate_stays_a_proportion"
T_TWO = f"{NEW}::test_the_two_collectors_read_two_different_files"
T_EMPTY_TABLE = f"{NEW}::test_a_table_with_no_rows_contributes_no_column_statistics"
T_TOMBSTONE = f"{NEW}::test_the_relational_snapshot_counts_tombstones_the_way_the_class_says"
T_NULL = f"{NEW}::test_null_values_are_not_rows_of_that_column"
T_LIMIT = f"{NEW}::test_a_column_with_too_many_distinct_values_is_left_without_statistics"
T_WRITE = f"{NEW}::test_column_statistics_are_not_silently_dropped_when_writing"
T_CONTRACT = f"{NEW}::test_a_statement_that_contradicts_itself_is_rejected_at_construction"
T_SPLIT = f"{NEW}::test_a_dotted_field_that_is_not_a_column_is_unknown_not_all_rows"
T_BARE = f"{NEW}::test_the_bare_names_keep_their_old_branches"
T_ALIEN = f"{NEW}::test_an_unknown_node_type_is_still_the_upper_bound"
T_FLOOR = f"{OLD}::test_estimate_selectivity_respects_the_floor_and_the_ceiling"
T_CUSTOM = f"{OLD}::test_selectivity_of_a_custom_predicate_object_is_one"

# --- 锚点（逐字取自源文件） ---------------------------------------------------

A_RANGE_FALLBACK = '    return _unknown(field, _NO_COLUMN_STATS)\n'
A_EQUALITY_FALLBACK = '    return _unknown(field, _NO_COLUMN_STATS, equality=True)\n'
A_UNKNOWN = '    return _Leaf(fraction, (UnknownField(str(field), reason),))'
A_MERGE = ('    out: list = []\n'
           '    seen: set = set()\n'
           '    for leaf in leaves:')
A_AND_UNKNOWN = '        return _Leaf(value, _merge(leaves))'
A_CANNOT = ('        try:\n'
            '            number = float(value)\n'
            '        except (TypeError, ValueError):\n'
            '            return None')
A_INJECTION = '        leaf = _selectivity(Compare(f"{table}.{column}", op, value), self)'
A_LOWCARD = '    if not numeric or len(seen) <= bins:'
A_LT = '                    matched = observed < value'
A_GT = '                    matched = observed > value'
A_SUCCESSOR = '        successor = number + 1.0 if self.integral else number'
A_POINT = '            return min(1.0, count / (self.n_rows * width))'
A_APPORTION = '            overlap = 0.0 if covered <= 0.0 else min(1.0, covered / width)'
A_EMPTY = '    if n_rows == 0:\n        return None'
A_NONE_SKIP = '        if value is None:\n            continue'
A_VALUE_LIMIT = '    if not numeric and len(seen) > COLUMN_VALUE_LIMIT:'
A_TOJSON = '    if stats.columns:\n        raise ValueError('
A_NDOCS = '        n_docs += int(result["rows_in"])'
A_COLUMNS_KEY = '            if (histogram.kind, histogram.column) != key:'
A_WITH_HIST = '    return replace(stats, columns=columns)'
A_SPLIT = ('    if field.count(".") != 1 or field.startswith(".") or field.endswith("."):\n'
           '        return None')
A_ESTIMATE = '    return explain_selectivity(predicate, stats).fraction'
A_NODE_FALLBACK = '    return _Leaf(1.0)'
A_EVERY_ROW = '    return 1.0\n\n\ndef _check_estimator(selectivity_of):'
# M25 的锚点：**整个** `column_statistics()` 的函数体（2026-10-02 B2 之后）。
# B2 给它加了缓存，并把 import 挪进了 `if self._stats is None:` 那一支 ✓ ——
# 所以**替换也必须自带 import** ✓：不然变异体会在 `optimizer_stats` 上报未定义 ✗，
# 那就成了"error 型 kill"，测不到"恒返回空统计"这件事本身 ✓。
A_MM_COLSTAT = ("        if self._stats is None:\n"
                "            from sentidb.optimizer import stats as optimizer_stats\n"
                "            self._stats = optimizer_stats.collect_relational(self)\n"
                "        return self._stats")

MUTANTS = [
    ("M01 认不出的字段仍按「全部命中」（`_range` 的兜底改回 1.0）", ST, A_RANGE_FALLBACK,
     '    return _Leaf(1.0)  # MUTT12M01\n', "MUTT12M01", "sentidb.optimizer.stats", [T_UNKNOWN]),

    ("M02 等值那一支改回旧兜底（`1/n_live`）", ST, A_EQUALITY_FALLBACK,
     '    return _Leaf(1.0 / stats.n_live)  # MUTT12M02\n', "MUTT12M02",
     "sentidb.optimizer.stats", [T_UNKNOWN]),

    ("M03 「未知」只给数、不带理由", ST, A_UNKNOWN,
     '    return _Leaf(fraction, ())  # MUTT12M03', "MUTT12M03",
     "sentidb.optimizer.stats", [T_UNKNOWN, T_MERGE]),

    ("M04 未知不往上传（`and` 那一支丢掉）", ST, A_AND_UNKNOWN,
     '        return _Leaf(value)  # MUTT12M04', "MUTT12M04",
     "sentidb.optimizer.stats", [T_MERGE]),

    ("M05 未知不去重", ST, A_MERGE,
     '    return tuple(item for leaf in leaves for item in leaf.unknown)  # MUTT12M05\n'
     '    out: list = []\n'
     '    seen: set = set()\n'
     '    for leaf in leaves:', "MUTT12M05", "sentidb.optimizer.stats", [T_MERGE]),

    ("M06 列统计答不了时返回 0（把缺口说成结论）", ST, A_CANNOT,
     '        try:\n'
     '            number = float(value)\n'
     '        except (TypeError, ValueError):\n'
     '            return 0.0  # MUTT12M06', "MUTT12M06",
     "sentidb.optimizer.stats", [T_CANNOT]),

    ("M07 注入点自己重写算术（忽略运算符）", ST, A_INJECTION,
     '        leaf = _selectivity(Compare(f"{table}.{column}", ">", value), self)  # MUTT12M07',
     "MUTT12M07", "sentidb.optimizer.stats", [T_AGREE, T_ORDER]),

    ("M08 低基数列也分桶（不用精确取值计数）", ST, A_LOWCARD,
     '    if not numeric and False:  # MUTT12M08', "MUTT12M08",
     "sentidb.optimizer.stats", [T_EXACT_OPS, T_NOT_FOLLOWS]),

    ("M09 取值计数那条路的 `<` 写成 `<=`", ST, A_LT,
     '                    matched = observed <= value  # MUTT12M09', "MUTT12M09",
     "sentidb.optimizer.stats", [T_EXACT_OPS]),

    ("M10 取值计数那条路的 `>` 写成 `>=`", ST, A_GT,
     '                    matched = observed >= value  # MUTT12M10', "MUTT12M10",
     "sentidb.optimizer.stats", [T_EXACT_OPS]),

    ("M11 分桶那条路去掉整数后继（`<= v` 不再等于 `< v+1`）", ST, A_SUCCESSOR,
     '        successor = number  # MUTT12M11', "MUTT12M11",
     "sentidb.optimizer.stats", [T_BUCKET_OPS]),

    ("M12 `列 = v` 不夹上界（桶宽小于 1 时给出 > 1 的比例）", ST, A_POINT,
     '            return count / (self.n_rows * width)  # MUTT12M12', "MUTT12M12",
     "sentidb.optimizer.stats", [T_POINT]),

    ("M13 桶摊分「沾边就算整个」", ST, A_APPORTION,
     '            overlap = 1.0 if covered >= 0.0 else 0.0  # MUTT12M13', "MUTT12M13",
     "sentidb.optimizer.stats",
     [T_BOUNDED, f"{OLD}::test_time_fraction_apportions_the_buckets_the_window_cuts_in_half"]),

    ("M14 空列也产出一张分布", ST, A_EMPTY,
     '    if False:  # MUTT12M14\n        return None', "MUTT12M14",
     "sentidb.optimizer.stats", [T_EMPTY_TABLE]),

    ("M15 `None` 也计入这一列的行数", ST, A_NONE_SKIP,
     '        if False:  # MUTT12M15\n            continue', "MUTT12M15",
     "sentidb.optimizer.stats", [T_NULL]),

    ("M16 取值上限不生效（整列硬记下来）", ST, A_VALUE_LIMIT,
     '    if False:  # MUTT12M16', "MUTT12M16",
     "sentidb.optimizer.stats", [T_LIMIT]),

    ("M17 列统计不落盘时不报错（静默丢掉）", ST, A_TOJSON,
     '    if False:  # MUTT12M17\n        raise ValueError(', "MUTT12M17",
     "sentidb.optimizer.stats", [T_WRITE]),

    ("M18 关系侧快照的 `n_docs` 用存活行数（口径错）", ST, A_NDOCS,
     '        n_docs += int(result["n_rows"])  # MUTT12M18', "MUTT12M18",
     "sentidb.optimizer.stats", [T_TOMBSTONE]),

    ("M19 不校验「分布挂错了地方」", ST, A_COLUMNS_KEY,
     '            if False:  # MUTT12M19', "MUTT12M19",
     "sentidb.optimizer.stats", [T_CONTRACT]),

    ("M20 `with_column_histogram` 什么都不换", ST, A_WITH_HIST,
     '    return stats  # MUTT12M20', "MUTT12M20",
     "sentidb.optimizer.stats", [T_FOLLOWS, T_NOT_FOLLOWS]),

    ("M21 字段形状的桥也接受裸名", ST, A_SPLIT,
     '    if False:  # MUTT12M21\n        return None', "MUTT12M21",
     "sentidb.optimizer.stats", [T_BARE, T_SPLIT, T_UNKNOWN]),

    ("M22 `estimate_selectivity` 丢掉下界（绕过 `explain_selectivity`）", ST, A_ESTIMATE,
     '    return _selectivity(predicate, stats).fraction  # MUTT12M22', "MUTT12M22",
     "sentidb.optimizer.stats", [T_FLOOR]),

    ("M23 认不出的节点类型也按「未知」——**改错地方**", ST, A_NODE_FALLBACK,
     '    return _unknown(str(type(node).__name__), "认不出的节点")  # MUTT12M23',
     "MUTT12M23", "sentidb.optimizer.stats", [T_ALIEN, T_CUSTOM]),

    ("M24 `join._every_row` 改成 0.333——**改那个不许动的默认值**", JN, A_EVERY_ROW,
     '    return 0.333  # MUTT12M24\n\n\ndef _check_estimator(selectivity_of):', "MUTT12M24",
     "sentidb.relational.join", [T_DEFAULT]),

    ("M25 `MultiModelStore.column_statistics` 恒返回空统计", MM, A_MM_COLSTAT,
     '        from sentidb.optimizer import stats as optimizer_stats  # MUTT12M25\n'
     '        return optimizer_stats.Statistics(n_docs=0, n_live=0, n_deleted=0)  # MUTT12M25',
     "MUTT12M25", "sentidb.multimodel", [T_UNKNOWN, T_TWO]),
]

#: 计划 ⚠️ 块那条断言的**实测读数**：M24 在 Task 11 自己的用例上一条都不红。
EVIDENCE = {
    "M24": ("Task 11 自己的用例（计划说它钉着这个默认值）", T11),
}

# 反向 canary：只加一句注释，行为一个字节都不变 ⇒ **必须存活**。
REVERSE = [
    ("RC01 反向 canary：`explain_selectivity` 前面加一句纯注释", ST,
     'def explain_selectivity(predicate, stats: Statistics) -> SelectivityEstimate:',
     '    # 反向 canary RC01：这句话不改变任何行为\n'
     'def explain_selectivity(predicate, stats: Statistics) -> SelectivityEstimate:',
     "RC01", "sentidb.optimizer.stats", [T_UNKNOWN, T_FOLLOWS]),

    ("RC02 反向 canary：`_column_histogram` 里加一句纯注释", ST,
     '    seen: dict = {}\n    for row in rows:',
     '    seen: dict = {}\n    # 反向 canary RC02：这句话不改变任何行为\n    for row in rows:',
     "RC02", "sentidb.optimizer.stats", [T_TWO, T_EXACT_OPS]),

    ("RC03 反向 canary：`column_statistics` 里加一句纯注释", MM,
     '        if self._stats is None:\n'
     '            from sentidb.optimizer import stats as optimizer_stats\n'
     '            self._stats = optimizer_stats.collect_relational(self)',
     '        if self._stats is None:\n'
     '            # 反向 canary RC03：这句话不改变任何行为\n'
     '            from sentidb.optimizer import stats as optimizer_stats\n'
     '            self._stats = optimizer_stats.collect_relational(self)',
     "RC03", "sentidb.multimodel", [T_TWO]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——写回去的只有锚点那几个字节不同（G94 的教训）。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed|error)", stdout) is not None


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
    return path, original


def _node_id(failed_line: str) -> str:
    """pytest 的 FAILED 行 → 节点 id（去掉后面那段 ` - AssertionError: …`）。"""
    return failed_line.split(" ", 1)[1].split(" - ")[0].strip()


def _baseline_red(path, original, real_failures) -> set:
    """这些用例在**还原后**的树上还红不红？还红的那几条不算这个变异杀的。"""
    node_ids = [_node_id(line) for line in real_failures]
    io.open(path, "w", encoding="utf-8", newline="").write(original)
    baseline = _run([PY, "-m", "pytest", "-q", *node_ids])
    return {_node_id(line) for line in baseline.stdout.splitlines()
            if line.startswith("FAILED") or line.startswith("ERROR")}


def _canary(module, marker, relative):
    """G66 的读数：加载到的模块**真的带着这处变异**，而且来自工作区的 `src`。"""
    if module.startswith("sentidb"):
        loader = f"import {module} as mod"
    else:
        loader = ("import importlib.util\n"
                  "spec = importlib.util.spec_from_file_location(\n"
                  f"    'canary_mod', r'{os.path.join(ROOT, relative)}')\n"
                  "mod = importlib.util.module_from_spec(spec)\n"
                  "spec.loader.exec_module(mod)")
    code = (
        "import inspect\n"
        + loader + "\n"
        "source = inspect.getsource(mod)\n"
        f"assert {marker!r} in source, 'MUTANT NOT LOADED'\n"
        "import sentidb\n"
        "print(sentidb.__file__)\n"
    )
    return _run([PY, "-c", code], timeout=120)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":           # 只查锚点（不动任何字节）
        for item in MUTANTS + REVERSE:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 and not gate_problems(name, old, new) else 'BAD'} {name}: 锚点 {count} 次、"
                  f"变异{'有' if not gate_problems(name, old, new) else '**没有**'}改动")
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
    wanted = sys.argv[1:]
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    for item in selected:
        name, relative, old, _new, _marker, _module, _tests = item
        text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
        assert text.count(old) == 1, f"{name}: 锚点在 {relative} 里出现 {text.count(old)} 次"

    results = []
    for item in selected:
        name, relative, _old, _new, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded = _canary(module, marker, relative)
            ok = loaded.returncode == 0 and os.path.join("src", "sentidb") in loaded.stdout
            if not ok:
                results.append((name, "CANARY-FAILED", loaded.stdout + loaded.stderr))
                print(f"[CANARY-FAILED] {name}\n{loaded.stdout}{loaded.stderr}")
                continue
            prefix = name.split(" ", 1)[0]
            if prefix in EVIDENCE:
                label, extra = EVIDENCE[prefix]
                proof = _run([PY, "-m", "pytest", "-q", extra])
                verdict = "全红/有红" if proof.returncode != 0 else "**一条都不红**"
                print(f"[evidence] {prefix} 在 {label} 上的读数：{verdict}"
                      f"（{proof.stdout.strip().splitlines()[-1] if proof.stdout else ''}）")
            target = _run([PY, "-m", "pytest", "-q", *tests])
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR", target.stdout[-500:]))
                print(f"[HARNESS-ERROR] {name}\n{target.stdout[-800:]}")
                continue
            killed = target.returncode != 0
            scope, tail = "目标用例", target.stdout
            if not killed:
                # 目标用例没杀 ⇒ 用**全量**再确认一次（免得把"杀它的用例在别的文件"误报成存活）
                full = _run([PY, "-m", "pytest", "-q"])
                if not _collected_ok(full.stdout):
                    results.append((name, "HARNESS-ERROR", full.stdout[-500:]))
                    continue
                real = [line for line in full.stdout.splitlines()
                        if line.startswith("FAILED") or line.startswith("ERROR")]
                # **假杀防线**：全量里红的用例，先在**还原后**的树上再跑一遍——还原后也红的
                # 与本变异无关。
                if real:
                    base_red = _baseline_red(path, original, real)
                    real = [line for line in real if _node_id(line) not in base_red]
                killed, scope = bool(real), "全量"
                tail = "\n".join(real) or full.stdout
            dead = [line for line in tail.splitlines()
                    if line.startswith("FAILED") or line.startswith("ERROR")]
            results.append((name, "DEAD" if killed else "SURVIVED",
                            f"[{scope}] " + ("; ".join(dead[:3]) or tail.strip().splitlines()[-1])))
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} ({scope}) "
                  f"loaded={loaded.stdout.strip()}")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    dead = sum(1 for item in results if item[1] == "DEAD")
    print(f"\n杀掉 {dead} / {len(results)}（其中 {len(REVERSE)} 条反向 canary 必须存活）")

    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem


if __name__ == "__main__":
    main()
