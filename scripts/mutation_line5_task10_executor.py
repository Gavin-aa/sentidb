"""线 5 Task 10（`relational/executor.py` 的谓词执行）的变异测量：每条变异先证明
**真的被加载**，再看用例咬不咬。

做法与 Task 1–9 的脚本逐字同源（G66 第 ③ 条办法：工作区里原地改、跑、改回）。每条
变异体带唯一标记（`MUTT10…`），改完先在子进程里 import 目标模块、从 `inspect.getsource`
里确认标记在、并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——没有这一步，
"全杀"可能量的是没改过的代码。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 |
|---|---|
| `_matches` 不支持 `Or`（抛"不认识"） | 枚举 + oracle 对拍 + OR 那条 |
| `_matches` 不支持 `Not`（抛"不认识"） | 枚举 + oracle 对拍 |
| `Or` 的实现写成 `all` | 枚举 + oracle 对拍 + OR 那条 |
| `And` 的实现写成 `any` | 枚举 + oracle 对拍 |
| `Not` 丢掉（直接返回子树的结果） | 枚举 + oracle 对拍 |
| `InSet` 忽略 `negated`（`not in` 当成 `in`） | oracle 对拍 |
| 候选集直接当答案（不再逐行判定） | oracle 对拍（`> 100 and comment_count = 0`：候选 19、答案 3） |
| `>` 的边界差一（**加宽**：`value+1` → `value`） | `test_the_planner_choice_changes_what_the_executor_does` 的 `row_reads == 19`（**只改取数、不改答案**的那一类） |
| `>=` 的边界差一（**收窄**：`value` → `value+1`） | `>= 100` 那条 oracle 用例 + 两条路那条（夹具里有 `voteup_count = 100`） |
| `<=` 的边界差一（收窄） | `<= 100` 那条 oracle 用例 |
| `_pushdown_of` 对 `Or` 也按第一支取区间 | `test_an_or_predicate_is_never_narrowed_by_one_of_its_branches` |
| 执行器忽略 `plan_access`，永远全表扫 | `test_the_planner_choice_changes_what_the_executor_does` |
| 执行器永远走索引（不管规划器说什么） | 同上 + `test_a_real_input_change_moves_the_fetch_action` |
| 规划器说"有索引"而库里没有 ⇒ 不检查（静默退回） | `test_the_planner_choice_the_store_cannot_honour_is_reported` |
| `_relational_column` 不做主键映射（`src_id` 直接交给规划器） | oracle 对拍的 `answer.src_id >= 1025` 那条 |
| `_table_of` 不挡多表谓词 | `test_a_multi_table_predicate_is_rejected` |
| `_table_of` 不核对 `table=` 的一致性 | 同上 |
| `_split_field` 不挡两个点的字段 | `test_a_field_must_be_written_as_table_dot_column` |
| `_check_ops` 不校验运算符 | `test_an_operator_which_is_not_in_the_language_is_refused` |
| `_value_of` 缺列当 NULL（`row.get`） | `test_a_row_missing_the_column_is_reported_instead_of_treated_as_null` |
| `all_rows` 不过滤墓碑行 | `test_all_rows_skips_a_row_which_was_replaced` |
| `_scan_all` 的开区间当成"没有行" | 开区间那条 + 两条路那条 + oracle 对拍 |
| `_scan_all` 不排序（两条路的顺序对不上） | `test_the_scan_and_the_index_agree_row_by_row` |
| `indexed_columns` 返回全部列（"有没有索引"恒真） | `test_the_planner_choice_the_store_cannot_honour_is_reported` |
| `kinds()` 的顺序换掉（声明序 → 字典序） | `test_all_rows_is_the_full_scan_reading` |
| oracle 的 `load` 攒着不清（并集） | `test_the_oracle_load_replaces_instead_of_accumulating` |
| oracle 的空 `in []` 渲染成恒真 | 空 `in []` 那条 + oracle 对拍 + 枚举 |
| oracle 的 `_column_of` 不核对表名 | `test_the_oracle_refuses_a_predicate_about_another_table` |
| oracle 的 `query` 不检查"还没装数据" | `test_the_oracle_refuses_to_answer_before_any_data_landed` |
| `!=` 也当成区间（`(0, None)`） | `test_a_predicate_without_a_range_never_touches_the_planner`（它断的是 `action == "scan"`、`choice is None`、`row_reads == 30`） |
| 不接住"比不了的比较"（把英文 `TypeError` 抛给用户） | `test_a_literal_which_cannot_be_compared_is_reported_in_chinese` |
| `_check_selectivity` 不单独挡 `bool` | `test_execute_refuses_the_shapes_that_would_make_the_action_a_guess`（`selectivity=True` 那一档） |
| `_check_selectivity` 不校验范围 | **预期的逃生者**（见下）：pushdown 路径上被规划器自己的校验挡住，no-pushdown 路径上这个参数根本不参与 |
| `_pushdown_of` 挑**最后**一条能用的合取支 | **允许的另一种实现**（见下） |

**一条"允许的另一种实现"（M30，如实留在存活里）**：`_pushdown_of` 挑哪一条合取支是
**策略**，不是对错——合取里**每一支**对任何命中的行都必须为真，所以按任一支取候选都
**不会少行**（最多候选集更宽、多读几行，而 `_matches` 照样把答案筛对）。要"杀掉"它只能
把"挑第一条"这个策略本身写进判据（钉住某条 AND 谓词的 `row_reads`），那是把实现细节
冻进用例；本 Task 的口径是"候选集必须**包含**全部答案"，不是"候选集必须最小"。
M30 实测 SURVIVED，**答案逐行仍与 oracle 相同**——这就是"逃生者"里那一类
**证明为不可观测**的（观测得到的只有取数次数）。

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身有问题
（或者工作区里还有别的未提交改动在假杀）。脚本里带**还原后基线复核**：全量里红的用例先在
还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。

**两轮骨架错误的读数（第一轮撞出来的，都记在这里）**：

| 骨架错误 | 症状 | 改法 |
|---|---|---|
| `tests/` 下的模块按**模块名** import | M26–M29 四条全报 `CANARY-FAILED`（`tests/` 不是包，子进程 `import test_oracle` 直接失败） | 按**文件路径** `importlib` 加载；**`CANARY-FAILED` 必须当骨架错误看，绝不能读成"杀不掉"** |
| M28 的替换串缩进与锚点不一致（8 空格 vs 4 空格） | 变异体 `IndentationError` ⇒ 又是 `CANARY-FAILED` | 缩进对齐后按同一条目标用例重跑 ⇒ DEAD |
| M31 的替换串漏了锚点里的 `return (0, value)` | 变异体 `IndentationError`（`if` 后面是空的）⇒ 又是 `CANARY-FAILED` | 补上之后重跑 ⇒ DEAD |

用法：`python scripts/mutation_line5_task10_executor.py [前缀 …]`；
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

EX = "src/sentidb/relational/executor.py"
MM = "src/sentidb/multimodel.py"
NEW = "tests/test_executor.py"
ORACLE = "tests/test_oracle.py"

T_ENUM = f"{NEW}::test_every_node_type_the_language_can_build_is_executable"
T_ORACLE = f"{NEW}::test_it_agrees_with_sqlite_row_by_row"
T_PLANNER = f"{NEW}::test_the_planner_choice_changes_what_the_executor_does"
T_REAL = f"{NEW}::test_a_real_input_change_moves_the_fetch_action"
T_CROSS = f"{NEW}::test_the_crossover_row_count_moves_the_fetch_action"
T_OR = f"{NEW}::test_an_or_predicate_is_never_narrowed_by_one_of_its_branches"
T_UNHONOUR = f"{NEW}::test_the_planner_choice_the_store_cannot_honour_is_reported"
T_PATHS = f"{NEW}::test_the_scan_and_the_index_agree_row_by_row"
T_OPEN = f"{NEW}::test_an_open_ended_range_means_no_upper_bound_and_both_paths_agree"
T_ALLROWS = f"{NEW}::test_all_rows_is_the_full_scan_reading"
T_TOMB = f"{NEW}::test_all_rows_skips_a_row_which_was_replaced"
T_NULL = f"{NEW}::test_a_row_missing_the_column_is_reported_instead_of_treated_as_null"
T_EMPTY = f"{NEW}::test_an_empty_table_is_an_empty_answer_not_a_crash"
T_MULTI = f"{NEW}::test_a_multi_table_predicate_is_rejected"
T_FIELD = f"{NEW}::test_a_field_must_be_written_as_table_dot_column"
T_SHAPES = f"{NEW}::test_execute_refuses_the_shapes_that_would_make_the_action_a_guess"
T_LIKE = f"{NEW}::test_an_operator_which_is_not_in_the_language_is_refused"
T_TYPE = f"{NEW}::test_a_literal_which_cannot_be_compared_is_reported_in_chinese"
T_NORANGE = f"{NEW}::test_a_predicate_without_a_range_never_touches_the_planner"
T_RESULT = f"{NEW}::test_the_result_reports_the_choice_it_actually_used"
T_ORACLE_EMPTY = f"{ORACLE}::test_the_oracle_treats_an_empty_in_list_as_nobody_and_everybody"
T_ORACLE_TABLE = f"{ORACLE}::test_the_oracle_refuses_a_predicate_about_another_table"
T_ORACLE_NODATA = f"{ORACLE}::test_the_oracle_refuses_to_answer_before_any_data_landed"
T_ORACLE_LOAD = f"{ORACLE}::test_the_oracle_load_replaces_instead_of_accumulating"

# --- 锚点（逐字取自源文件） ---------------------------------------------------

A_OR = ('    if isinstance(node, Or):\n'
        '        return any(_matches(row, part) for part in node.parts)')
A_NOT = ('    if isinstance(node, Not):\n'
         '        return not _matches(row, node.child)')
A_AND = ('    if isinstance(node, And):\n'
         '        return all(_matches(row, part) for part in node.parts)')
A_INSET = ('        hit = any(predicate_module._loose_eq(value, candidate)\n'
           '                  for candidate in node.values)\n'
           '        return (not hit) if node.negated else hit')
A_KEEP_INDEX = ('    return ExecResult(_keep(rows, node), action=choice.kind, choice=choice,\n'
                '                      reason=reason, table=kind, row_reads=store.row_reads - before)')
A_GT = '    if op == ">":\n        return (value + 1, None)'
A_GE = '    if op == ">=":\n        return (value, None)'
A_LE = '    if op == "<=":\n        return (0, value + 1)'
A_PUSHDOWN = '    parts = node.parts if isinstance(node, And) else (node,)'
A_IF_INDEX = '    if choice.kind == "index":\n        rows = [row for _key, row in'
A_UNHONOUR = '    if choice.kind == "index" and push.column not in declared:'
A_RELCOL = '    return column if column != "src_id" else PK_COLUMNS[kind]'
A_MULTI = '    if len(referenced) > 1:'
A_OTHERS = '        others = [name for name in referenced if name != table]'
A_SPLIT = '    if field.count(".") != 1 or field.startswith(".") or field.endswith("."):'
A_CHECKOPS = '        if isinstance(child, Compare) and child.op not in _OPS:'
A_VALUEOF = ('    _table, column = _split_field(field)\n'
             '    if column not in row:')
A_ALLROWS_TAIL = ('            row = self._row_at(name, row_id)\n'
                  '            if not row:                      # 墓碑行（或者根本没有这一行）\n'
                  '                continue\n'
                  '            out.append((EntityKey(name, row[PK_COLUMN]), row))')
A_SCANALL_OPEN = ('            if (low_key is None or low_key <= sort_key) and \\\n'
                  '                    (high_key is None or sort_key < high_key):')
A_SCANALL_SORT = '        found.sort(key=lambda item: (item[0], item[1]))'
A_INDEXED_COLS = '        return self._declared_indexes(name)'
A_KINDS = '        return tuple(self._columns)'
A_LOAD_DROP = '        self._con.execute(f\'DROP TABLE IF EXISTS "{self.table}"\')'
A_EMPTY_IN = '            return "1 = 1" if node.negated else "1 = 0"'
A_COLUMN_OF = '    if got != table:'
A_NODATA = '        if self._columns is None:'
A_FOR_PART = ('    for part in parts:\n'
              '        if not isinstance(part, Compare):\n'
              '            continue')
A_LT = '    if op == "<":\n        return (0, value)'
A_TRY_COMPARE = ('        try:\n'
                 '            return _OPS[node.op](left, node.value)\n'
                 '        except TypeError as exc:')
A_SEL_BOOL = '    if isinstance(selectivity, bool) or not isinstance(selectivity, (int, float)):'
A_SEL_RANGE = '        raise ValueError(f"selectivity 必须落在 [0, 1]，收到 {selectivity!r}")'


MUTANTS = [
    # ------------------------------------------------ 每一种节点的执行
    ("M01 `_matches` 不支持 `Or`（评审第 ⑨ 条那个现场）", EX, A_OR,
     '    if isinstance(node, Or):  # MUTT10M01\n'
     '        raise ValueError("这类谓词执行器还不认识：Or")',
     "MUTT10M01", "sentidb.relational.executor", [T_ENUM, T_ORACLE, T_OR]),

    ("M02 `_matches` 不支持 `Not`", EX, A_NOT,
     '    if isinstance(node, Not):  # MUTT10M02\n'
     '        raise ValueError("这类谓词执行器还不认识：Not")',
     "MUTT10M02", "sentidb.relational.executor", [T_ENUM, T_ORACLE]),

    ("M03 `Or` 的实现写成 `all`", EX, A_OR,
     '    if isinstance(node, Or):  # MUTT10M03\n'
     '        return all(_matches(row, part) for part in node.parts)',
     "MUTT10M03", "sentidb.relational.executor", [T_ENUM, T_ORACLE, T_OR]),

    ("M04 `And` 的实现写成 `any`", EX, A_AND,
     '    if isinstance(node, And):  # MUTT10M04\n'
     '        return any(_matches(row, part) for part in node.parts)',
     "MUTT10M04", "sentidb.relational.executor", [T_ENUM, T_ORACLE]),

    ("M05 `Not` 丢掉（直接返回子树的结果）", EX, A_NOT,
     '    if isinstance(node, Not):  # MUTT10M05\n'
     '        return _matches(row, node.child)',
     "MUTT10M05", "sentidb.relational.executor", [T_ENUM, T_ORACLE]),

    ("M06 `InSet` 忽略 `negated`（`not in` 当成 `in`）", EX, A_INSET,
     '        hit = any(predicate_module._loose_eq(value, candidate)\n'
     '                  for candidate in node.values)  # MUTT10M06\n'
     '        return hit',
     "MUTT10M06", "sentidb.relational.executor", [T_ORACLE, T_ENUM]),

    # ------------------------------------------------ 取数动作与判定分开
    ("M07 候选集直接当答案（不再逐行判定）", EX, A_KEEP_INDEX,
     '    return ExecResult(list(rows), action=choice.kind, choice=choice,  # MUTT10M07\n'
     '                      reason=reason, table=kind, row_reads=store.row_reads - before)',
     "MUTT10M07", "sentidb.relational.executor", [T_ORACLE, T_ENUM]),

    # ------------------------------------------------ 区间边界
    ("M08 `>` 的边界差一（**加宽**：只改取数不改答案）", EX, A_GT,
     '    if op == ">":  # MUTT10M08\n        return (value, None)',
     "MUTT10M08", "sentidb.relational.executor", [T_PLANNER, T_ORACLE]),

    ("M09 `>=` 的边界差一（收窄）", EX, A_GE,
     '    if op == ">=":  # MUTT10M09\n        return (value + 1, None)',
     "MUTT10M09", "sentidb.relational.executor", [T_ORACLE, T_PATHS]),

    ("M10 `<=` 的边界差一（收窄）", EX, A_LE,
     '    if op == "<=":  # MUTT10M10\n        return (0, value)',
     "MUTT10M10", "sentidb.relational.executor", [T_ORACLE]),

    # ------------------------------------------------ 下推的合法性
    ("M11 `_pushdown_of` 对 `Or` 也按第一支取区间（静默少返回行）", EX, A_PUSHDOWN,
     '    parts = node.parts if isinstance(node, (And, Or)) else (node,)  # MUTT10M11',
     "MUTT10M11", "sentidb.relational.executor", [T_OR, T_ORACLE]),

    # ------------------------------------------------ 规划器的选择必须被执行
    ("M12 执行器忽略 `plan_access`，永远全表扫", EX, A_IF_INDEX,
     '    if False:  # MUTT10M12\n        rows = [row for _key, row in',
     "MUTT10M12", "sentidb.relational.executor", [T_PLANNER, T_REAL, T_CROSS]),

    ("M13 执行器永远走索引（不管规划器说什么）", EX, A_IF_INDEX,
     '    if True:  # MUTT10M13\n        rows = [row for _key, row in',
     "MUTT10M13", "sentidb.relational.executor", [T_PLANNER, T_REAL]),

    ("M14 规划器说 index 而库里没有 ⇒ 不检查（静默退回全表扫）", EX, A_UNHONOUR,
     '    if False:  # MUTT10M14',
     "MUTT10M14", "sentidb.relational.executor", [T_UNHONOUR]),

    ("M15 `_relational_column` 不做主键映射（`src_id` 直接交给规划器）", EX, A_RELCOL,
     '    return column  # MUTT10M15',
     "MUTT10M15", "sentidb.relational.executor", [T_ORACLE]),

    # ------------------------------------------------ 表的解析与拒绝
    ("M16 `_table_of` 不挡多表谓词（挑第一张）", EX, A_MULTI,
     '    if False:  # MUTT10M16',
     "MUTT10M16", "sentidb.relational.executor", [T_MULTI]),

    ("M17 `_table_of` 不核对 `table=` 的一致性", EX, A_OTHERS,
     '        others = []  # MUTT10M17',
     "MUTT10M17", "sentidb.relational.executor", [T_MULTI]),

    ("M18 `_split_field` 不挡两个点的字段 / 裸列名", EX, A_SPLIT,
     '    if False:  # MUTT10M18',
     "MUTT10M18", "sentidb.relational.executor", [T_FIELD, T_MULTI]),

    ("M19 `_check_ops` 不校验运算符", EX, A_CHECKOPS,
     '        if False:  # MUTT10M19',
     "MUTT10M19", "sentidb.relational.executor", [T_LIKE]),

    ("M20 `_value_of` 缺列当 NULL（`row.get`）", EX, A_VALUEOF,
     '    _table, column = _split_field(field)\n'
     '    return row.get(column)  # MUTT10M20\n'
     '    if column not in row:',
     "MUTT10M20", "sentidb.relational.executor", [T_NULL]),

    # ------------------------------------------------ 存储层那几条读路径
    ("M21 `all_rows` 不过滤墓碑行", MM, A_ALLROWS_TAIL,
     '            row = self._row_at(name, row_id)\n'
     '            out.append((EntityKey(name, row[PK_COLUMN]), row))  # MUTT10M21',
     "MUTT10M21", "sentidb.multimodel", [T_TOMB]),

    ("M22 `_scan_all` 的开区间当成'没有行'", MM, A_SCANALL_OPEN,
     '            if low_key is not None and low_key <= sort_key and \\\n'
     '                    (high_key is None or sort_key < high_key):  # MUTT10M22',
     "MUTT10M22", "sentidb.multimodel", [T_OPEN, T_PATHS, T_ORACLE]),

    ("M23 `_scan_all` 不排序（两条路的顺序对不上）", MM, A_SCANALL_SORT,
     '        found.sort(key=lambda item: (item[0], item[1]), reverse=True)  # MUTT10M23',
     "MUTT10M23", "sentidb.multimodel", [T_PATHS]),

    ("M24 `indexed_columns` 返回全部列（'有没有索引'恒真）", MM, A_INDEXED_COLS,
     '        return tuple(self._columns_of(name))  # MUTT10M24',
     "MUTT10M24", "sentidb.multimodel", [T_UNHONOUR]),

    ("M25 `kinds()` 的顺序换成字典序（声明序丢了）", MM, A_KINDS,
     '        return tuple(sorted(self._columns))  # MUTT10M25',
     "MUTT10M25", "sentidb.multimodel", [T_ALLROWS]),

    # ------------------------------------------------ oracle 自己的判据
    ("M26 oracle 的 `load` 攒着不清（并集）", ORACLE, A_LOAD_DROP,
     '        pass  # MUTT10M26',
     "MUTT10M26", "test_oracle", [T_ORACLE_LOAD]),

    ("M27 oracle 的空 `in []` 渲染成恒真", ORACLE, A_EMPTY_IN,
     '            return "1 = 1"  # MUTT10M27',
     "MUTT10M27", "test_oracle", [T_ORACLE_EMPTY, T_ORACLE, T_ENUM]),

    ("M28 oracle 的 `_column_of` 不核对表名", ORACLE, A_COLUMN_OF,
     '    if False:  # MUTT10M28',
     "MUTT10M28", "test_oracle", [T_ORACLE_TABLE]),

    ("M29 oracle 的 `query` 不检查'还没装数据'", ORACLE, A_NODATA,
     '        if False:  # MUTT10M29',
     "MUTT10M29", "test_oracle", [T_ORACLE_NODATA]),

    # ------------------------------------------------ 两条"允许的另一种实现"（见文件头）
    ("M30 `_pushdown_of` 挑**最后**一条能用的合取支（**允许的另一种实现**）", EX, A_FOR_PART,
     '    for part in reversed(parts):  # MUTT10M30\n'
     '        if not isinstance(part, Compare):\n'
     '            continue',
     "MUTT10M30", "sentidb.relational.executor", [T_ORACLE, T_ENUM, T_PLANNER]),

    ("M31 `!=` 也当成区间（`(0, None)`）", EX, A_LT,
     '    if op in ("!=", "<>"):  # MUTT10M31\n'
     '        return (0, None)\n'
     '    if op == "<":\n'
     '        return (0, value)',
     "MUTT10M31", "sentidb.relational.executor", [T_NORANGE, T_ORACLE]),

    # ------------------------------------------------ 后补的两处代码路径
    ("M32 不接住比不了的比较（把 Python 的英文 TypeError 抛给用户）", EX, A_TRY_COMPARE,
     '        if True:  # MUTT10M32\n'
     '            return _OPS[node.op](left, node.value)\n'
     '        try:\n'
     '            return _OPS[node.op](left, node.value)\n'
     '        except TypeError as exc:',
     "MUTT10M32", "sentidb.relational.executor", [T_TYPE, T_ORACLE, T_ENUM]),

    ("M33 `_check_selectivity` 不单独挡 `bool`", EX, A_SEL_BOOL,
     '    if not isinstance(selectivity, (int, float)):  # MUTT10M33',
     "MUTT10M33", "sentidb.relational.executor", [T_SHAPES]),

    ("M34 `_check_selectivity` 不校验范围（**预期的逃生者**，见文件头）", EX, A_SEL_RANGE,
     '        if False:  # MUTT10M34\n'
     '            raise ValueError(f"selectivity 必须落在 [0, 1]，收到 {selectivity!r}")',
     "MUTT10M34", "sentidb.relational.executor", [T_SHAPES, T_NORANGE]),
]

# 反向 canary：只加一句注释，行为一个字节都不变 ⇒ **必须存活**。
REVERSE = [
    ("RC01 反向 canary：`execute` 前面加一句纯注释", EX,
     'def execute(store, node, *, table: str | None = None, selectivity=None) -> ExecResult:',
     '    # 反向 canary RC01：这句话不改变任何行为\n'
     'def execute(store, node, *, table: str | None = None, selectivity=None) -> ExecResult:',
     "RC01", "sentidb.relational.executor", [T_ENUM, T_PLANNER]),

    ("RC02 反向 canary：`_matches` 里加一句纯注释", EX,
     '    if isinstance(node, Not):\n        return not _matches(row, node.child)',
     '    # 反向 canary RC02：这句话不改变任何行为\n'
     '    if isinstance(node, Not):\n        return not _matches(row, node.child)',
     "RC02", "sentidb.relational.executor", [T_ENUM, T_ORACLE]),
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
    文件不行——`tests/` 不是包、`test_oracle` 只在 pytest 的 sys.path 里，所以子进程要
    按**文件路径**加载。第一轮就是这么撞的：M26–M29 四条全部 `CANARY-FAILED`，
    而那**不是"变异没被加载"**，是这道闸自己写错了——按规矩那四种读数（存活/被杀/
    canary 失败）里，`CANARY-FAILED` 必须当**骨架错误**处理，绝不能读成"杀不掉"。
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
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    wanted = sys.argv[1:]
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    for item in selected:
        name, relative, old, _new, _marker, _module, _tests = item
        text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
        assert text.count(old) == 1, f"{name}: 锚点在 {relative} 里出现 {text.count(old)} 次"

    results = []
    for item in selected:
        name, _relative, _old, _new, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded = _canary(module, marker, _relative)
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
