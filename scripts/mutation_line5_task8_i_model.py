"""线 5 Task 8（`multimodel.py` 的 I-MODEL 校验）的变异测量：每条变异先证明
**真的被加载**，再看用例咬不咬。

做法与 Task 1–7 的脚本逐字同源（G66 第 ③ 条办法：工作区里原地改、跑、改回）。每条
变异体带唯一标记（`MUTT8..`），改完先在子进程里 import 目标模块、从 `inspect.getsource`
里确认标记在、并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——没有这一步，
"全杀"可能量的是没改过的代码。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 |
|---|---|
| 键集合取**交集**而不是并集（只在向量侧存在的实体整个消失） | `test_a_vector_entry_without_a_row_is_reported_as_a_missing_row` |
| `verify()` 恒返回空报告（`ok` 恒真、`gaps`/`checked` 恒空） | `test_a_row_without_a_vector_projection…` / `test_a_clean_store…` |
| 不看投影声明的 kind（每条实体都要求有向量） | `test_a_user_row_is_not_asked_for_a_vector_projection` |
| `verify(key)` 忽略参数、总查全库 | `test_a_single_entity_can_be_verified_without_the_rest` |
| 单条校验也做整库 `structural`（拿部分行比整棵索引） | 同上 |
| `verify` 的 key 类型校验去掉 | 同上 |
| `_unverified` 恒空（"未验"静默） | `test_a_clean_store…` / `test_a_healthy_graph_segment…` |
| `_unverified` 恒报全部（"报得太多"） | `test_a_user_row…` / `test_a_healthy_graph_segment…` |
| `_unverified` 不按 kind 归属（一个提供者顶一片） | `test_a_provider_that_covers_only_some_kinds…` |
| `_unverified` 不报 `node`（`nodes` 映射段还没落却当没事） | `test_a_healthy_graph_segment…` |
| `expected_projections` 把 `follow` 也算成有行 | `test_expected_projections…` / `test_a_follow_only_store…` |
| `expected_projections` 把 `user` 也算成可向量化 | `test_expected_projections…` / `test_a_user_row…` |
| 行投影认的 kind 只看"有行的那些"（没行的 kind 变成未验） | `test_a_clean_store…` |
| `Gap.__str__` 不印是哪一条实体 | `test_a_row_without_a_vector_projection…` |
| `VerifyReport.ok` 恒真 | 三条"报出缺口"的用例 |
| `_derived_gaps` 恒空（从不看派生结构） | `test_dropping_the_index_files…` |
| `_derived_gaps` 只查主键列 | 同上 |
| `_derived_gaps` 把 `None` 值的列也算成该有索引 | `test_a_clean_store…` |
| 条目指向墓碑行也算覆盖 | **等价变异（实测 SURVIVED）**：墓碑行是 `{}`，而紧随其后的身份比较对 `{}` 恒真 |
| 条目指向**另一条实体**的行也算覆盖 | `test_an_index_entry_that_points_at_another_entity…` |
| 条目只比值、不比身份（同值的另一条实体算覆盖） | `test_an_index_entry_for_the_same_value_but_another_entity…` |
| 索引文件不在也走全局读数（与实体级重复报） | `test_dropping_the_index_files…` |
| `_index_readings` 恒空（陈旧条目那个读数没有） | `test_a_stale_index_entry…` / `test_the_known_del_boundary…` |
| `_live_rows` 顺手建 `.rows` 文件（读路径写了盘） | `test_verify_creates_nothing_at_all` |
| 打开时不跑校验（`opened_verify` 恒 `None`） | `test_verify_runs_when_the_store_is_opened` |
| 打开时给一个**空**报告（没读盘） | `test_opening_a_broken_store…` / `test_verify_runs_when_the_store_is_opened` |
| `verify_on_open` 的类型校验去掉 | `test_verify_on_open_refuses_a_non_boolean` |
| 接投影时不查重名 | `test_attach_projection_refuses_a_duplicate_name` |
| 接投影时不查"这个 kind 该不该有这份投影" | `test_attach_projection_refuses_a_wire…` |
| 接投影时不查 `None` | `test_attach_projection_refuses_things_that_are_not_projections` |
| 接图段时不查形状 | `test_attach_graph_segment_refuses_things_that_are_not_graph_segments` |
| `graph_gaps` 恒空（从不看 CSR） | 四条图侧用例 |
| 未封存也要求 CSR（误报） | `test_an_unsealed_graph_is_not_a_reading` |
| 缺一份方向时不报 | `test_a_missing_direction_is_named` |
| 只比条目数、不比逐条内容 | `test_a_csr_with_the_right_count_but_the_wrong_entries…` |
| 每个节点只取第一条条目 | `test_a_clean_sealed_graph_has_no_reading` |
| 坏 CSR 文件直接抛（不报告） | `test_a_corrupt_csr_file_is_reported_not_raised` |
| `graph_gaps` 不查 `None` | `test_graph_gaps_refuses_none` |

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身有问题
（或者工作区里还有别的未提交改动在假杀）。脚本里带**还原后基线复核**：全量里红的用例先在
还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。

**已知的等价变异（如实列出来，不写成"用例松"）**：M19——`if not row: continue` 那一行今天
**观测不到**：`_row_at` 对墓碑行返回 `{}`，而紧随其后的 `row.get(PK_COLUMN) != key.src_id`
对 `{}` 恒真。留着它是防御（`_row_at` 的契约若变，这里不用再想一遍）。**同一处的可观测
部分**（"身份与值都要对上"）由 M20 与 M38 两条各自杀死。

用法：`python scripts/mutation_line5_task8_i_model.py [前缀 …]`；跑完自动还原，
跑之前要求被改的源文件在 git 里干净，跑完再核对一次。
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

MM = "src/sentidb/multimodel.py"
TESTS = "tests/test_i_model.py"

T_EXPECT = f"{TESTS}::test_expected_projections_agrees_with_the_identity_registries"
T_CLEAN = f"{TESTS}::test_a_clean_store_is_ok_and_reports_what_it_checked"
T_USER = f"{TESTS}::test_a_user_row_is_not_asked_for_a_vector_projection"
T_MISSING = f"{TESTS}::test_a_row_without_a_vector_projection_names_the_entity_and_the_projection"
T_GHOST = f"{TESTS}::test_a_vector_entry_without_a_row_is_reported_as_a_missing_row"
T_SINGLE = f"{TESTS}::test_a_single_entity_can_be_verified_without_the_rest"
T_BIG = f"{TESTS}::test_a_big_report_says_how_many_more_it_is_not_showing"
T_DROPIDX = f"{TESTS}::test_dropping_the_index_files_is_reported_per_entity_and_per_column"
T_TOMB = f"{TESTS}::test_an_index_entry_pointing_at_a_tombstoned_row_does_not_count_as_covering"
T_OTHER = f"{TESTS}::test_an_index_entry_that_points_at_another_entity_does_not_count_as_covering"
T_SAME = (f"{TESTS}::test_an_index_entry_for_the_same_value_but_another_entity"
          f"_does_not_count_as_covering")
T_STALE = f"{TESTS}::test_a_stale_index_entry_with_no_row_behind_it_is_reported_as_a_reading"
T_BOUNDARY = f"{TESTS}::test_the_del_boundary_is_gone_so_the_replaced_row_stays_gone"
T_NOWRITE = f"{TESTS}::test_verify_creates_nothing_at_all"
T_OPEN = f"{TESTS}::test_verify_runs_when_the_store_is_opened"
T_OPENBAD = f"{TESTS}::test_opening_a_broken_store_reports_it_instead_of_looking_clean"
T_OPENEMPTY = f"{TESTS}::test_verify_on_open_on_an_uncreated_directory_does_not_pretend"
T_OPENBOOL = f"{TESTS}::test_verify_on_open_refuses_a_non_boolean"
T_ATTACH = f"{TESTS}::test_attach_projection_refuses_things_that_are_not_projections"
T_WIRE = f"{TESTS}::test_attach_projection_refuses_a_wire_that_identity_does_not_support"
T_DUP = f"{TESTS}::test_attach_projection_refuses_a_duplicate_name"
T_PARTIAL = f"{TESTS}::test_a_provider_that_covers_only_some_kinds_leaves_the_rest_unverified"
T_CLEANG = f"{TESTS}::test_a_clean_sealed_graph_has_no_reading"
T_UNSEAL = f"{TESTS}::test_an_unsealed_graph_is_not_a_reading"
T_HALF = f"{TESTS}::test_a_missing_direction_is_named"
T_ROWWISE = f"{TESTS}::test_a_csr_with_the_right_count_but_the_wrong_entries_is_caught_row_by_row"
T_CORRUPT = f"{TESTS}::test_a_corrupt_csr_file_is_reported_not_raised"
T_GNONE = f"{TESTS}::test_graph_gaps_refuses_none"
T_STOREG = f"{TESTS}::test_a_broken_csr_is_visible_through_the_store_report"
T_HEALTHY = f"{TESTS}::test_a_healthy_graph_segment_adds_only_the_missing_node_mapping"
T_ATTACHG = f"{TESTS}::test_attach_graph_segment_refuses_things_that_are_not_graph_segments"
T_FOLLOW = f"{TESTS}::test_a_follow_only_store_says_the_graph_side_is_unverified"

# --- 锚点（逐字取自源文件） ---------------------------------------------------

A_PROJ_NONE = ('    if projection is None:\n'
               '        raise ValueError(\n'
               '            "投影不能是 None——`verify()` 会把它当成『这一份投影一份都不缺』")')
A_ATTACH_KNOWN = '        if projection.name in known or projection.name == ROW_PROJECTION:'
A_ATTACH_EXPECT = '            if projection.name not in expected:'
A_ATTACH_GRAPH = ('        for attr in ("out_path", "in_path", "edge_count", "edge_records", '
                  '"sealed", "has_csr"):')
A_OPEN_VERIFY = '            self.opened_verify = self.verify()'
A_OPEN_BOOL = '        if not isinstance(verify_on_open, bool):'
A_KEYTYPE = '        if key is not None and not isinstance(key, EntityKey):'
A_KEYS_UNION = '                set(live) | {k for p in providers for k in p.keys()},'
A_KEYS_ELSE = '        else:\n            keys = [key]'
A_KINDSKIP = ('                if current.kind not in projection.kinds():\n'
              '                    continue')
A_RETURN = ('        return VerifyReport(gaps=tuple(gaps), unverified=self._unverified(providers),\n'
            '                            structural=structural, checked=len(keys),\n'
            '                            projections=tuple(sorted(hits.items())))')
A_STRUCT = ('        structural: tuple[str, ...] = ()\n'
            '        if key is None:\n'
            '            structural = tuple(self._index_readings(live)) + tuple(')
A_LIVE_FILE = ('            if not (self.path / f"{kind}.rows").is_file():\n'
               '                continue          # 一个字节都还没写过：**校验不建文件**（见 verify 的用例）')
A_DERIVED_ROWS = '        if key.kind not in self._columns or not rows:\n            return []'
A_DERIVED_COLS = ('            for column in (PK_COLUMN,) + self._declared_indexes(key.kind):\n'
                  '                value = row.get(column)')
A_DERIVED_NONE = ('                if value is None:\n'
                  '                    continue                      # None 不进索引（Task 5 的裁定）')
# M19 的锚点：B4（2026-10-02）给 `_index_covers` 加了按行号的行缓存 ⇒ 读行那一段变长了 ✓。
# 锚点跟着扩到"取行"的全部代码 ✓ —— 变异体的语义**一个字没变** ✓：
# 仍然是"**不判墓碑**"（把 `if not row` 变成 `if False`）✓。
A_COVERS_ROW = ('            slot = (key.kind, row_id)\n'
                '            if cache is not None and slot in cache:\n'
                '                row = cache[slot]\n'
                '            else:\n'
                '                row = self._row_at(key.kind, row_id)\n'
                '                if cache is not None:\n'
                '                    cache[slot] = row\n'
                '            if not row:\n'
                '                continue')
A_COVERS_MATCH = ('            if row.get(PK_COLUMN) != key.src_id or row.get(column) != value:\n'
                  '                continue')
A_READINGS_NONE = '                if index is None:\n                    continue'
#: ⚠️ 2026-11-28 同步：`entries != wanted` 那句搬进了共用小函数 `_index_reading_line`
#: （写得对的两条路共用一句措辞），`_index_readings` 这一侧只剩"拿到一句话就记下来"。
#: 锚点因此换成**这一对**（取行 + 判空）：`if line is not None:` 单看有两处，加上
#: 上面那行的实参 `(kind, column, entries, wanted)` 才唯一指向 `_index_readings`。
#: 变异仍是"陈旧条目那个读数恒不出"（`out` 永远空）。
A_READINGS_LINE = ('                line = _index_reading_line(kind, column, entries, wanted)\n'
                   '                if line is not None:')
A_UNVER_ANY = ('                if not any(projection.name == name and kind in projection.kinds()\n'
               '                           for projection in providers):')
A_UNVER_RETURN = '        return tuple(sorted(names))'
A_UNVER_NODE = '        if self._graphs:\n            names.add(NODE_PROJECTION)'
A_EXPECT_GRAPH = '    if not names:\n        names.append("graph")'
A_EXPECT_VECTOR = '    if resolved in VECTORIZABLE:\n        names.append("vector")'
A_ROW_KINDS = '        return self._kinds'
A_GAP_STR = "        return f\"{self.key.kind}:{self.key.src_id} 缺 {', '.join(self.missing)}\""
A_OK = '        return not self.gaps and not self.structural'
A_G_NONE = ('    if segment is None:\n'
            '        raise ValueError("graph_gaps 的 segment 不能是 None（要图段，不是 None）")')
A_G_SEALED = '    if not segment.sealed:'
A_G_HALF = ('    if not segment.has_csr:\n'
            '        missing = [name for name, path in (("out", segment.out_path), '
            '("in", segment.in_path))')
A_G_EXC = ('        except (ValueError, OSError) as exc:\n'
           '            out.append(f"{where}: {direction} CSR 解不开（{exc}）")\n'
           '            continue')
A_G_GOT = '        got = {node: sorted(csr.of(node)) for node in csr.node_ids}'
A_G_DIFF = '        if got != want:'

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    # ------------------------------------------------ 键集合与报告的形状
    ("M01 键集合取**交集**（只在向量侧存在的实体整个消失）", MM,
     A_KEYS_UNION,
     '                set(live) & {k for p in providers for k in p.keys()},  # MUTT8M01',
     "MUTT8M01", "sentidb.multimodel", [T_GHOST, T_MISSING]),

    ("M02 `verify()` 恒返回空报告（ok 恒真、gaps/checked 恒空）", MM,
     A_RETURN,
     '        return VerifyReport(unverified=self._unverified(providers))  # MUTT8M02',
     "MUTT8M02", "sentidb.multimodel", [T_MISSING, T_CLEAN, T_DROPIDX, T_STALE, T_BIG]),

    ("M03 不看投影声明的 kind（每条实体都要求有向量）", MM,
     A_KINDSKIP,
     '                if False:  # MUTT8M03\n                    continue',
     "MUTT8M03", "sentidb.multimodel", [T_USER, T_CLEAN]),

    ("M04 `verify(key)` 忽略参数、总查全库", MM,
     A_KEYS_ELSE,
     '        else:  # MUTT8M04\n'
     '            keys = sorted(set(live) | {k for p in providers for k in p.keys()},\n'
     '                          key=lambda k: (k.kind, str(k.src_id)))',
     "MUTT8M04", "sentidb.multimodel", [T_SINGLE]),

    ('M05 单条校验也做整库 `structural`（拿部分行比整棵索引）', 'src/sentidb/multimodel.py',
     '        structural: tuple[str, ...] = ()\n        if key is None:\n            structural = (tuple(self._index_readings(live))\n',
     '        structural: tuple[str, ...] = ()\n        if True:  # MUTT8M05\n            structural = (tuple(self._index_readings(live))\n',
     'MUTT8M05', 'sentidb.multimodel', ['tests/test_i_model.py::test_a_single_entity_can_be_verified_without_the_rest']),

    ("M06 `verify` 的 key 类型校验去掉", MM,
     A_KEYTYPE,
     '        if False:  # MUTT8M06',
     "MUTT8M06", "sentidb.multimodel", [T_SINGLE]),

    ("M07 `_unverified` 恒空（『未验』静默）", MM,
     A_UNVER_RETURN,
     '        return ()  # MUTT8M07',
     "MUTT8M07", "sentidb.multimodel", [T_CLEAN, T_FOLLOW, T_HEALTHY]),

    ("M08 `_unverified` 恒报全部名字（报得太多）", MM,
     A_UNVER_RETURN,
     '        return ("graph", "node", "vector")  # MUTT8M08',
     "MUTT8M08", "sentidb.multimodel", [T_USER, T_HEALTHY, T_FOLLOW]),

    ("M09 `_unverified` 不按 kind 归属（一个提供者顶一片）", MM,
     A_UNVER_ANY,
     '                if not any(projection.name == name  # MUTT8M09\n'
     '                           for projection in providers):',
     "MUTT8M09", "sentidb.multimodel", [T_PARTIAL]),

    ('M10 `_unverified` 不说 `node`（nodes 映射段还没落却当没事）', 'src/sentidb/multimodel.py',
     '        if (self._graphs or self._graph_segs) and not self._node_map().forward:\n            names.add(NODE_PROJECTION)\n',
     '        if False:  # MUTT8M10\n            names.add(NODE_PROJECTION)\n',
     'MUTT8M10', 'sentidb.multimodel', ['tests/test_i_model.py::test_a_healthy_graph_segment_adds_only_the_missing_node_mapping']),

    ('M11 `expected_projections` 把 `follow` 也算成有行', 'src/sentidb/multimodel.py',
     '    if not names:\n        names.append(GRAPH_PROJECTION)\n',
     '    if False:  # MUTT8M11\n        names.append(GRAPH_PROJECTION)\n',
     'MUTT8M11', 'sentidb.multimodel', ['tests/test_i_model.py::test_expected_projections_agrees_with_the_identity_registries', 'tests/test_i_model.py::test_a_follow_only_store_says_the_graph_side_is_unverified']),

    ('M12 `expected_projections` 把 `user` 也算成可向量化', 'src/sentidb/multimodel.py',
     '    if resolved in VECTORIZABLE:\n        names.append(VECTOR_PROJECTION)\n',
     '    if resolved in HAS_ROW:  # MUTT8M12\n        names.append(VECTOR_PROJECTION)\n',
     'MUTT8M12', 'sentidb.multimodel', ['tests/test_i_model.py::test_expected_projections_agrees_with_the_identity_registries', 'tests/test_i_model.py::test_a_user_row_is_not_asked_for_a_vector_projection']),

    ("M13 行投影认的 kind 只看『有行的那些』", MM,
     A_ROW_KINDS,
     '        return frozenset(key.kind for key in self._live)  # MUTT8M13',
     "MUTT8M13", "sentidb.multimodel", [T_CLEAN, T_USER]),

    ("M14 `Gap.__str__` 不印是哪一条实体", MM,
     A_GAP_STR,
     '        return f"缺 {\', \'.join(self.missing)}"  # MUTT8M14',
     "MUTT8M14", "sentidb.multimodel", [T_MISSING, T_BIG]),

    ("M15 `VerifyReport.ok` 恒真", MM,
     A_OK,
     '        return True  # MUTT8M15',
     "MUTT8M15", "sentidb.multimodel", [T_MISSING, T_DROPIDX, T_STOREG]),

    # ------------------------------------------------ 派生结构与事实来源
    ("M16 `_derived_gaps` 恒空（从不看派生结构）", MM,
     A_DERIVED_ROWS,
     '        if True:  # MUTT8M16\n            return []',
     "MUTT8M16", "sentidb.multimodel", [T_DROPIDX, T_TOMB]),

    ("M17 `_derived_gaps` 只查主键列", MM,
     A_DERIVED_COLS,
     '            for column in (PK_COLUMN,):  # MUTT8M17\n                value = row.get(column)',
     "MUTT8M17", "sentidb.multimodel", [T_DROPIDX]),

    ("M18 `_derived_gaps` 把 `None` 值的列也算成该有索引", MM,
     A_DERIVED_NONE,
     '                if False:  # MUTT8M18\n                    continue',
     "MUTT8M18", "sentidb.multimodel", [T_CLEAN]),

    ("M19 条目指向墓碑行也算覆盖（**等价变异**：身份比较对 `{}` 恒真）", MM,
     A_COVERS_ROW,
     '            slot = (key.kind, row_id)\n'
     '            if cache is not None and slot in cache:\n'
     '                row = cache[slot]\n'
     '            else:\n'
     '                row = self._row_at(key.kind, row_id)  # MUTT8M19\n'
     '                if cache is not None:\n'
     '                    cache[slot] = row\n'
     '            if False:\n                continue',
     "MUTT8M19", "sentidb.multimodel", [T_TOMB, T_OTHER, T_SAME]),

    ("M20 条目指向**另一条实体**的行也算覆盖", MM,
     A_COVERS_MATCH,
     '            if False:  # MUTT8M20\n                continue',
     "MUTT8M20", "sentidb.multimodel", [T_OTHER, T_SAME]),

    ("M38 条目只比值、不比身份（同值的另一条实体算覆盖）", MM,
     A_COVERS_MATCH,
     '            if row.get(column) != value:  # MUTT8M38\n                continue',
     "MUTT8M38", "sentidb.multimodel", [T_SAME]),

    ("M21 `_index_readings` 恒空（陈旧条目那个读数没有）", MM,
     A_READINGS_LINE,
     '                line = _index_reading_line(kind, column, entries, wanted)\n'
     '                if False:  # MUTT8M21',
     "MUTT8M21", "sentidb.multimodel", [T_STALE, T_BOUNDARY]),

    ("M22 索引文件不在也走全局读数（与实体级重复报）", MM,
     A_READINGS_NONE,
     '                if index is None:  # MUTT8M22\n'
     '                    out.append(f"{kind}.{column}: 索引文件不在"); continue',
     "MUTT8M22", "sentidb.multimodel", [T_DROPIDX]),

    ('M23 `_live_rows` 顺手建 `.rows` 文件（读路径写了盘）', 'src/sentidb/multimodel.py',
     '            if not (self.path / f"{kind}{ROW_SUFFIX}").is_file():\n                continue          # 一个字节都还没写过：**校验不建文件**（见 verify 的用例）\n',
     '            if not (self.path / f"{kind}{ROW_SUFFIX}").is_file():\n                self._rows_of(kind)  # MUTT8M23：顺手把文件建出来了\n                continue\n',
     'MUTT8M23', 'sentidb.multimodel', ['tests/test_i_model.py::test_verify_creates_nothing_at_all']),

    # ------------------------------------------------ 打开库时校验与接投影
    ("M24 打开时不跑校验（`opened_verify` 恒 `None`）", MM,
     A_OPEN_VERIFY,
     '            pass  # MUTT8M24',
     "MUTT8M24", "sentidb.multimodel", [T_OPEN, T_OPENBAD]),

    ("M25 打开时给一个**空**报告（没读盘）", MM,
     A_OPEN_VERIFY,
     '            self.opened_verify = VerifyReport()  # MUTT8M25',
     "MUTT8M25", "sentidb.multimodel", [T_OPENBAD, T_OPEN]),

    ("M26 `verify_on_open` 的类型校验去掉", MM,
     A_OPEN_BOOL,
     '        if False:  # MUTT8M26',
     "MUTT8M26", "sentidb.multimodel", [T_OPENBOOL]),

    ("M27 接投影时不查重名", MM,
     A_ATTACH_KNOWN,
     '        if False:  # MUTT8M27',
     "MUTT8M27", "sentidb.multimodel", [T_DUP]),

    ("M28 接投影时不查『这个 kind 该不该有这份投影』", MM,
     A_ATTACH_EXPECT,
     '            if False:  # MUTT8M28',
     "MUTT8M28", "sentidb.multimodel", [T_WIRE]),

    ("M29 接投影时不查 `None`", MM,
     A_PROJ_NONE,
     '    if False:  # MUTT8M29\n        raise ValueError("投影不能是 None")',
     "MUTT8M29", "sentidb.multimodel", [T_ATTACH]),

    ("M30 接图段时不查形状", MM,
     A_ATTACH_GRAPH,
     '        for attr in ():  # MUTT8M30',
     "MUTT8M30", "sentidb.multimodel", [T_ATTACHG]),

    # ------------------------------------------------ 图侧：边与 CSR
    ("M31 `graph_gaps` 恒空（从不看 CSR）", MM,
     A_G_SEALED,
     '    return ()  # MUTT8M31\n    if not segment.sealed:',
     "MUTT8M31", "sentidb.multimodel", [T_ROWWISE, T_HALF, T_CORRUPT, T_STOREG]),

    ("M32 未封存也要求 CSR（误报）", MM,
     '    if not segment.sealed:\n'
     '        # 还没封存：CSR 本来就该没有，这不是缺口。\n'
     '        return ()',
     '    if False:  # MUTT8M32\n        return ()',
     "MUTT8M32", "sentidb.multimodel", [T_UNSEAL]),

    ("M33 缺一份方向时不报", MM,
     A_G_HALF,
     '    if not segment.has_csr:  # MUTT8M33\n        return ()\n'
     '        missing = [name for name, path in (("out", segment.out_path), ("in", segment.in_path))',
     "MUTT8M33", "sentidb.multimodel", [T_HALF]),

    ("M34 只比条目数、不比逐条内容", MM,
     A_G_DIFF,
     '        if False:  # MUTT8M34',
     "MUTT8M34", "sentidb.multimodel", [T_ROWWISE]),

    ("M35 每个节点只取第一条条目", MM,
     A_G_GOT,
     '        got = {node: sorted(csr.of(node))[:1] for node in csr.node_ids}  # MUTT8M35',
     "MUTT8M35", "sentidb.multimodel", [T_CLEANG]),

    ("M36 坏 CSR 文件直接抛（不报告）", MM,
     A_G_EXC,
     '        except (ValueError, OSError):  # MUTT8M36\n            raise',
     "MUTT8M36", "sentidb.multimodel", [T_CORRUPT]),

    ("M37 `graph_gaps` 不查 `None`", MM,
     A_G_NONE,
     '    if False:  # MUTT8M37\n        raise ValueError("不能是 None")',
     "MUTT8M37", "sentidb.multimodel", [T_GNONE]),
]

# 反向 canary：只加一句注释，行为一个字节都不变 ⇒ **必须存活**。
REVERSE = [
    ("RC01 反向 canary：`expected_projections` 前面加一句纯注释", MM,
     'def expected_projections(kind) -> tuple[str, ...]:',
     '    # 反向 canary RC01：这句话不改变任何行为\n'
     'def expected_projections(kind) -> tuple[str, ...]:',
     "RC01", "sentidb.multimodel", [T_EXPECT, T_CLEAN]),

    ("RC02 反向 canary：`graph_gaps` 前面加一句纯注释", MM,
     'def graph_gaps(segment, *, label: str | None = None) -> tuple[str, ...]:',
     '    # 反向 canary RC02：这句话不改变任何行为\n'
     'def graph_gaps(segment, *, label: str | None = None) -> tuple[str, ...]:',
     "RC02", "sentidb.multimodel", [T_CLEANG, T_ROWWISE]),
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


def _canary(module, marker):
    """G66 的读数：加载到的模块**真的带着这处变异**，而且来自工作区的 `src`。"""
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
            loaded = _canary(module, marker)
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
