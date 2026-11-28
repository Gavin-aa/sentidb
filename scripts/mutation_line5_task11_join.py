"""线 5 Task 11（`relational/join.py` 的连接真执行）的变异测量：每条变异先证明
**真的被加载**，再看用例咬不咬。

做法与 Task 1–10 的脚本逐字同源（G66 第 ③ 条办法：工作区里原地改、跑、改回）。每条
变异体带唯一标记（`MUTT11…`），改完先在子进程里 import 目标模块、从 `inspect.getsource`
里确认标记在、并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——没有这一步，
"全杀"可能量的是没改过的代码。**`CANARY-FAILED` 永远当骨架错误看，绝不能读成"杀不掉"**
（Task 10 的第一轮四条就是这么撞出来的）。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 |
|---|---|
| 无条件那张表用 `in []`（恒假） | 几乎每一条（`where=None` 的那些） |
| 顶层合取**不拆**（整棵树当一支） | 判据 4 下推（`fetches == 19`）；它同时让跨表支全变成本地支 |
| 估计函数被调、返回值**扔掉** | `test_the_estimate_really_decides_the_order` |
| `selectivity_of` 的返回值不校验 | `test_selectivity_of_must_answer_with_a_proportion` |
| `selectivity_of` 不是可调用的也收 | 同上 |
| `_edge_to` 去掉"反向接边"那一支 | 判据 3（固定顺序走的就是反向） |
| 不查连接键的亲和性 | `test_a_cross_affinity_join_key_is_refused_in_kind_space` |
| `src_id` 不做 `PK_COLUMNS` 映射 | 同上（查不到类型 ⇒ 检查被静默跳过） |
| 校验用的列不从库里取（回落到 `DEFAULT_SCHEMA`） | `test_the_columns_the_join_validates_against_come_from_the_library` |
| 同名列跨表时不报错（取先遇到的那个） | `test_a_crossing_conjunct_over_a_shared_column_name_is_refused` |
| 别名不翻译 | `test_an_alias_is_translated_before_the_executor_sees_it` |
| 别名与表名撞车不报错 | 同上（第二条 `match="别名"`） |
| 谓词引用参与集合之外的表时不报错 | `test_the_shapes_that_would_make_the_join_a_guess_are_refused` |
| 谓词不是节点也收 | 同上 |
| 探测键**不去重**（同一个键探两遍 ⇒ 结果里出现重复行） | oracle 逐行对拍（判据 1） |
| 探测键 `None` 不丢（拿 NULL 去探） | `test_an_explicit_null_join_key_matches_nothing_like_sql_does` |
| 连接键缺列时静默当 NULL（`row.get`） | `test_a_missing_join_column_is_reported_instead_of_treated_as_null` |
| 第一步不带本地谓词（不下推） | 判据 4 |
| 跨表支**不判**（`_apply` 空转） | `test_a_multi_table_conjunct_is_judged_after_both_tables_are_in` |
| `row_reads` 另算一份（用 `len`） | `test_the_result_reports_the_plan_it_actually_used` |
| 第一步的 `fetches` 不量（恒 0） | 判据 3 / 判据 4 |
| 打平时不优先基表（顺序不再确定） | `test_the_estimate_really_decides_the_order` |
| 不校验连接键那一列在不在 | `test_the_shapes_that_would_make_the_join_a_guess_are_refused` |
| 自连接不挡 | 同上 |
| `store=None` 不挡 | 同上 |
| 连接行不按 `表.列` 限定（裸列名） | 任何多步连接（`KeyError`/错列） |
| `columns_of` 扫行段而不读声明 | `test_columns_of_is_the_declaration_and_the_join_validates_against_it` |

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身有问题
（或者工作区里还有别的未提交改动在假杀）。脚本里带**还原后基线复核**：全量里红的用例先在
还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。

用法：`python scripts/mutation_line5_task11_join.py [前缀 …]`；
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

JN = "src/sentidb/relational/join.py"
MM = "src/sentidb/multimodel.py"
NEW = "tests/test_join_exec.py"
EXEC = "tests/test_executor.py"

T_ORACLE = f"{NEW}::test_it_agrees_with_sqlite_oracle_row_by_row"
T_OR = f"{NEW}::test_the_or_predicate_is_not_refused_like_the_sqlite_version_did"
T_COUNT = f"{NEW}::test_it_never_counts_rows_to_estimate"
T_EST = f"{NEW}::test_the_estimate_really_decides_the_order"
T_ORDER = f"{NEW}::test_the_join_order_changes_what_is_actually_read"
T_REPORT = f"{NEW}::test_the_result_reports_the_plan_it_actually_used"
T_PUSH = f"{NEW}::test_the_predicate_is_pushed_before_the_join"
T_PROBE = f"{NEW}::test_an_indexed_join_key_probes_instead_of_rescanning"
T_EMPTY = f"{NEW}::test_an_empty_left_side_reads_nothing_from_the_right"
T_ALIAS = f"{NEW}::test_an_alias_is_translated_before_the_executor_sees_it"
T_CROSS = f"{NEW}::test_a_multi_table_conjunct_is_judged_after_both_tables_are_in"
T_SHARED = f"{NEW}::test_a_crossing_conjunct_over_a_shared_column_name_is_refused"
T_MISSING = f"{NEW}::test_a_missing_join_column_is_reported_instead_of_treated_as_null"
T_NULLKEY = f"{NEW}::test_an_explicit_null_join_key_matches_nothing_like_sql_does"
T_SHAPES = f"{NEW}::test_the_shapes_that_would_make_the_join_a_guess_are_refused"
T_SEL = f"{NEW}::test_selectivity_of_must_answer_with_a_proportion"
T_AFFINITY = f"{NEW}::test_a_cross_affinity_join_key_is_refused_in_kind_space"
T_AND = f"{NEW}::test_each_conjunct_of_a_cross_table_and_is_pushed_to_its_own_table"
T_TIE = f"{NEW}::test_a_tie_starts_from_the_base_table_not_from_the_alphabetically_first"
T_ALIEN = f"{NEW}::test_a_predicate_node_the_join_does_not_know_is_reported"
T_DISCONNECT = f"{NEW}::test_a_disconnected_join_graph_is_refused"
T_EMPTYTABLE = f"{NEW}::test_an_empty_table_gives_an_empty_join_and_zero_reads"
T_COLUMNS_STORE = f"{NEW}::test_the_columns_the_join_validates_against_come_from_the_library"
T_COLUMNS_OF = f"{EXEC}::test_columns_of_is_the_declaration_and_the_join_validates_against_it"

# --- 锚点（逐字取自源文件） ---------------------------------------------------

A_ALWAYS_TRUE = '    return InSet(f"{table}.src_id", (), True)'
A_CONJUNCTS = ('    if isinstance(where, And):\n'
               '        return list(where.parts)\n'
               '    return [where]')
A_TABLE_EST = ('    if not isinstance(node, Compare):\n'
               '        return 1.0\n'
               '    _t, column = executor._split_field(node.field)\n'
               '    return _asked(selectivity_of, table, column, node.op, node.value)')
A_ASKED = '    if isinstance(got, bool) or not isinstance(got, (int, float)):'
A_ESTIMATOR = ('    if not callable(selectivity_of):\n'
               '        raise ValueError(\n'
               '            f"selectivity_of 必须是可调用的（`(表, 列, 运算符, 值) -> [0, 1] 的比例`），"\n'
               '            f"收到 {type(selectivity_of).__name__}：{selectivity_of!r}")\n'
               '    return selectivity_of')
A_EDGE_REV = ('        elif joined in resolved and other_col in _columns_of(table, columns):\n'
              '            return (other_col, joined, own_col)')
A_AFFINITY_BODY = ('    mine = _declared_type(table, own_col, columns)\n'
                   '    if mine is None:\n'
                   '        return\n'
                   '    for other in holders:')
A_AFFINITY_CMP = '        if mine_affinity != affinity_of(other, other_col):'
A_PK_BRIDGE = '    mapped_column = executor.PK_COLUMNS[table] if column == "src_id" else column'
A_COLS_STORE = '    columns = _columns_from_store(store, base, joins)'
A_PROJECT = ('        seen = owner.setdefault(column, table)\n'
             '        if seen != table:')
A_RENAME_FIELD = ('def _rename_field(field, aliases: dict) -> str:\n'
                  '    table, column = executor._split_field(field)\n'
                  '    return f"{aliases.get(table, table)}.{column}"')
A_ALIAS_COLLIDE = ('        if alias in tables:\n'
                   '            raise ValueError(\n'
                   '                f"别名 {alias!r} 与参与连接的表同名——谓词里的 {alias}.列 会指到两张"\n'
                   '                f"不同的东西上，而那是猜的（请换一个别名）")')
A_PART_TABLE = ('        if table not in tables:\n'
                '            raise ValueError(\n'
                '                f"谓词里的 {field!r} 引用的是 {table}，它不参与这次连接"\n'
                '                f"（参与的是：{\', \'.join(tables)}）——不报错的话这一支会被**静默丢掉**")')
A_NODE_CHECK = ('    if not isinstance(where, _Node):\n'
                '        raise ValueError(\n'
                '            f"execute_join 的谓词必须是谓词节点（`predicate.parse` 的产物）或 None，"\n'
                '            f"收到 {type(where).__name__}：{where!r}")')
A_DEDUPE = ('            if value not in seen:\n'
            '                seen.add(value)\n'
            '                keys.append(value)')
A_NULL_SKIP = '            if value is None:            # SQL 的 `=` 对 NULL 是 unknown，不匹配任何行'
A_KEY_MISSING = ('            if key not in row:\n'
                 '                raise ValueError(\n'
                 '                    f"这一步要拿左边的 {key} 当连接键，而这一行里没有它"\n'
                 '                    f"（这一行有：{\', \'.join(sorted(row)) or \'（空行）\'}）。"\n'
                 '                    f"**连接键缺列不等同于 NULL**：执行器对缺列的裁定是\'当场报错\'"\n'
                 '                    f"（见 `relational/executor.py`），因为 `row.get()` 会把缺列读成 None，"\n'
                 '                    f"而 None 在连接语义里正大光明地\'不匹配任何行\'——那是一次静默少返回行")\n'
                 '            value = row[key]')
A_FIRST_PRED = ('    node_first = _conjunction(local[first])\n'
                '    if node_first is None:\n'
                '        node_first = _always_true(first)')
A_APPLY_LOOP = ('def _apply(parts: list, rows: list[dict]) -> list[dict]:\n'
                '    """把"跨表/不能下推"的那几支在**连接之后**判掉。"""\n'
                '    for part in parts:')
A_ROWREADS = '        self.row_reads = sum(self.fetches.values())'
A_FETCH_FIRST = '    fetches[first] = store.row_reads - before'
A_START = '    start = min(tables, key=lambda t: (est[t], t != base, t))'
A_OWNCOL_CHECK = ('        if own_col not in _columns_of(table, columns):\n'
                  '            raise ValueError(\n'
                  '                f"表 {table} 没有这一列：{own_col}"\n'
                  '                f"（可用：{\', \'.join(sorted(_columns_of(table, columns)))}）")')
A_SELFJOIN = ('        if table == base:\n'
              '            raise ValueError(\n'
              '                f"joins 里的 {table!r} 与基表同名：自连接没有实现（说明限制，不猜一条连法）")')
A_STORE_NONE = ('    if store is None:\n'
                '        raise ValueError("execute_join 的 store 不能是 None（没有库就没有取数动作）")')
A_QUALIFY = '    return [{f"{table}.{name}": value for name, value in row.items()} for row in rows]'
A_MM_COLUMNS = ('        name = _coerce_kind(kind).value\n'
                '        return self._columns_of(name)')

MUTANTS = [
    ("M01 无条件那张表用 `in []`（恒假）", JN, A_ALWAYS_TRUE,
     '    return InSet(f"{table}.src_id", (), False)  # MUTT11M01',
     "MUTT11M01", "sentidb.relational.join", [T_ORACLE, T_PUSH, T_EMPTYTABLE]),

    ("M02 顶层合取**不拆**（整棵树当一支）", JN, A_CONJUNCTS,
     '    if False:  # MUTT11M02\n'
     '        return list(where.parts)\n'
     '    return [where]',
     "MUTT11M02", "sentidb.relational.join", [T_AND, T_PUSH]),

    ("M03 估计函数被调、返回值**扔掉**", JN, A_TABLE_EST,
     '    if not isinstance(node, Compare):\n'
     '        return 1.0\n'
     '    _t, column = executor._split_field(node.field)\n'
     '    _asked(selectivity_of, table, column, node.op, node.value)  # MUTT11M03\n'
     '    return 1.0',
     "MUTT11M03", "sentidb.relational.join", [T_EST]),

    ("M04 `selectivity_of` 的返回值不校验", JN, A_ASKED,
     '    if False:  # MUTT11M04',
     "MUTT11M04", "sentidb.relational.join", [T_SEL]),

    ("M05 `selectivity_of` 不是可调用的也收", JN, A_ESTIMATOR,
     '    if False:  # MUTT11M05\n'
     '        raise ValueError("x")\n'
     '    return selectivity_of',
     "MUTT11M05", "sentidb.relational.join", [T_SEL]),

    ("M06 `_edge_to` 去掉反向接边那一支", JN, A_EDGE_REV,
     '        elif False:  # MUTT11M06\n'
     '            return (other_col, joined, own_col)',
     "MUTT11M06", "sentidb.relational.join", [T_ORDER, T_EST]),

    ("M07 不查连接键的亲和性", JN, A_AFFINITY_CMP,
     '        if False:  # MUTT11M07',
     "MUTT11M07", "sentidb.relational.join", [T_AFFINITY]),

    ("M08 `src_id` 不做 `PK_COLUMNS` 映射（类型查不到 ⇒ 检查被跳过）", JN, A_PK_BRIDGE,
     '    mapped_column = column  # MUTT11M08',
     "MUTT11M08", "sentidb.relational.join", [T_AFFINITY]),

    ("M09 校验用的列不从库里取（回落 `DEFAULT_SCHEMA`）", JN, A_COLS_STORE,
     '    columns = {}  # MUTT11M09',
     "MUTT11M09", "sentidb.relational.join", [T_COLUMNS_STORE]),

    ("M10 同名列跨表时不报错（取先遇到的那个）", JN, A_PROJECT,
     '        seen = owner.setdefault(column, table)\n'
     '        if False:  # MUTT11M10',
     "MUTT11M10", "sentidb.relational.join", [T_SHARED]),

    ("M11 别名不翻译", JN, A_RENAME_FIELD,
     'def _rename_field(field, aliases: dict) -> str:\n'
     '    return field  # MUTT11M11',
     "MUTT11M11", "sentidb.relational.join", [T_ALIAS]),

    ("M12 别名与表名撞车不报错", JN, A_ALIAS_COLLIDE,
     '        if False:  # MUTT11M12\n'
     '            raise ValueError("x")',
     "MUTT11M12", "sentidb.relational.join", [T_ALIAS]),

    ("M13 谓词引用参与集合之外的表时不报错（静默丢掉那一支）", JN, A_PART_TABLE,
     '        if False:  # MUTT11M13\n'
     '            pass',
     "MUTT11M13", "sentidb.relational.join", [T_SHAPES]),

    ("M14 谓词不是节点也收", JN, A_NODE_CHECK,
     '    if False:  # MUTT11M14\n'
     '        raise ValueError("x")',
     "MUTT11M14", "sentidb.relational.join", [T_SHAPES]),

    ("M15 探测键**不去重**（同一个键探两遍 ⇒ 结果里出现重复行）", JN, A_DEDUPE,
     '            if True:  # MUTT11M15\n'
     '                seen.add(value)\n'
     '                keys.append(value)',
     "MUTT11M15", "sentidb.relational.join", [T_ORACLE, T_CROSS]),

    ("M16 探测键 `None` 不丢（拿 NULL 去探）", JN, A_NULL_SKIP,
     '            if False:  # MUTT11M16',
     "MUTT11M16", "sentidb.relational.join", [T_NULLKEY]),

    ("M17 连接键缺列时静默当 NULL", JN, A_KEY_MISSING,
     '            value = row.get(key)  # MUTT11M17',
     "MUTT11M17", "sentidb.relational.join", [T_MISSING]),

    ("M18 第一步不带本地谓词（不下推）", JN, A_FIRST_PRED,
     '    node_first = _always_true(first)  # MUTT11M18\n'
     '    if False:\n'
     '        node_first = _always_true(first)',
     "MUTT11M18", "sentidb.relational.join", [T_PUSH, T_PROBE]),

    ("M19 跨表支**不判**（`_apply` 空转）", JN, A_APPLY_LOOP,
     'def _apply(parts: list, rows: list[dict]) -> list[dict]:\n'
     '    """把"跨表/不能下推"的那几支在**连接之后**判掉。"""\n'
     '    for part in []:  # MUTT11M19',
     "MUTT11M19", "sentidb.relational.join", [T_CROSS]),

    ("M20 `row_reads` 另算一份（用 `len`）", JN, A_ROWREADS,
     '        self.row_reads = len(self.fetches)  # MUTT11M20',
     "MUTT11M20", "sentidb.relational.join", [T_REPORT]),

    ("M21 第一步的 `fetches` 不量（恒 0）", JN, A_FETCH_FIRST,
     '    fetches[first] = 0  # MUTT11M21',
     "MUTT11M21", "sentidb.relational.join", [T_PUSH, T_ORDER]),

    ("M22 打平时不优先基表（顺序不再确定）", JN, A_START,
     '    start = min(tables, key=lambda t: (est[t], t))  # MUTT11M22',
     "MUTT11M22", "sentidb.relational.join", [T_TIE]),

    ("M23 不校验连接键那一列在不在", JN, A_OWNCOL_CHECK,
     '        if False:  # MUTT11M23\n'
     '            raise ValueError("x")',
     "MUTT11M23", "sentidb.relational.join", [T_SHAPES, T_COLUMNS_STORE]),

    ("M24 自连接不挡", JN, A_SELFJOIN,
     '        if False:  # MUTT11M24\n'
     '            raise ValueError("x")',
     "MUTT11M24", "sentidb.relational.join", [T_SHAPES]),

    ("M25 `store=None` 不挡", JN, A_STORE_NONE,
     '    if False:  # MUTT11M25\n'
     '        raise ValueError("x")',
     "MUTT11M25", "sentidb.relational.join", [T_SHAPES]),

    ("M26 连接行不按 `表.列` 限定（裸列名）", JN, A_QUALIFY,
     '    return [dict(row) for row in rows]  # MUTT11M26',
     "MUTT11M26", "sentidb.relational.join", [T_ORACLE, T_ORDER]),

    ("M27 `columns_of` 扫行段而不读声明（空库上给出空元组）", MM, A_MM_COLUMNS,
     '        name = _coerce_kind(kind).value\n'
     '        return tuple(sorted({c for _k, row in self.all_rows(name)\n'
     '                             for c in row}))  # MUTT11M27',
     "MUTT11M27", "sentidb.multimodel", [T_COLUMNS_OF]),
]

# 反向 canary：只加一句注释，行为一个字节都不变 ⇒ **必须存活**。
REVERSE = [
    ("RC01 反向 canary：`execute_join` 前面加一句纯注释", JN,
     'def execute_join(store, *, base: str, joins: list[tuple[str, str, str]],',
     '    # 反向 canary RC01：这句话不改变任何行为\n'
     'def execute_join(store, *, base: str, joins: list[tuple[str, str, str]],',
     "RC01", "sentidb.relational.join", [T_ORACLE, T_ORDER]),

    ("RC02 反向 canary：`_apply` 里加一句纯注释", JN,
     'def _apply(parts: list, rows: list[dict]) -> list[dict]:',
     'def _apply(parts: list, rows: list[dict]) -> list[dict]:\n'
     '    # 反向 canary RC02：这句话不改变任何行为',
     "RC02", "sentidb.relational.join", [T_CROSS, T_ORACLE]),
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
    """G66 的读数：加载到的模块**真的带着这处变异**，而且来自工作区的 `src`。

    `src/` 下的模块按**模块名** import（那正是 pytest 会加载的那一个）。`tests/` 下的
    文件不行——`tests/` 不是包、`test_join_exec` 只在 pytest 的 sys.path 里，所以子进程
    要按**文件路径**加载（Task 10 的第一轮就是这道闸自己写错，四条全报 `CANARY-FAILED`）。
    """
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
