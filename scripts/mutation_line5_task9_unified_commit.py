"""线 5 Task 9（`multimodel.py` 的统一提交）的变异测量：每条变异先证明
**真的被加载**，再看用例咬不咬。

做法与 Task 1–8 的脚本逐字同源（G66 第 ③ 条办法：工作区里原地改、跑、改回）。每条
变异体带唯一标记（`MUTT9..`），改完先在子进程里 import 目标模块、从 `inspect.getsource`
里确认标记在、并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——没有这一步，
"全杀"可能量的是没改过的代码。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 |
|---|---|
| 写完每个投影就提交一次（行、向量各提交一遍） | `test_a_failed_put_leaves_no_trace`（提交过的行留下了缺口） |
| 提交挪到写数据**之前**（`_pause_before_commit` 之后才提交） | 三条 kill 用例的"还没提交"那一步 |
| `_rollback` 空操作（失败不截尾巴） | `test_a_failed_put_rolls_back_the_bytes_it_already_wrote` |
| `_recover` 空操作（打开时不截孤儿尾巴） | `test_a_real_process_kill_leaves_either_all_or_nothing` |
| `_recover` 不报"短于提交点" | `test_a_file_shorter_than_the_commit_point…` |
| `_load_commit` 有痕迹、没有提交点也照样认账（不拒绝旧库） | `test_a_store_with_traces_but_no_commit_point_is_refused` |
| `create()` 不落那个空提交点 | `test_a_real_process_kill_during_the_first_ever_put…` |
| 提交点不记 `vector_dim` | `test_the_vector_projection_is_attached_once_a_vector_exists` |
| 提交点不记死行表（写进 `vector_dead.log` 但不 `_note` ⇒ `lengths` 里没有它） | `test_a_second_put_keeps_exactly_one_live_vector_row…` |
| 提交点不记 `nodes_next` | `test_a_node_is_assigned_once_and_survives_a_reopen` |
| `_sync_providers` 不接向量投影 | `test_the_vector_projection_is_attached_once_a_vector_exists` |
| `_sync_providers` 开机就接（"报得太多"的反面） | `test_a_clean_store_without_any_vector_still_says_vector_is_unverified` |
| `_sync_providers` 不接图投影 | 边那条 kill 用例的 `projections`/`hits("graph")` 读数 |
| `_append_vector` 不记死行（只追加） | `test_a_second_put_keeps_exactly_one_live_vector_row…` |
| `vector_live_rows` 不算死行 | 同上 |
| 向量的维度校验去掉 | `test_the_vector_dimension_is_fixed_by_the_first_put` |
| `put` 不要求行投影 | `test_put_refuses_a_partial_entity` |
| `put` 不要求向量投影 | 同上 |
| `put` 对不可向量化的 kind 也收向量 | 同上 |
| `put` 的 key 类型校验去掉 | 同上 |
| 三个测试钩子的形状校验去掉 | `test_the_test_hooks_refuse_a_typo_instead_of_being_inert` |
| `_begin` 不查"上一笔还没结束" | `test_a_nested_write_transaction_is_refused` |
| 派生结构（索引）挪到提交**之前**更新 | 三条 kill 用例（索引指向没提交的行 ⇒ 越界） |
| `orphan_tail_bytes` 恒 0 | `test_orphan_tail_bytes_counts_what_is_not_committed_yet` |
| `_drop_orphan_tails` 空操作 | 同上（断的是"那些字节不在文件里"） |
| `_node_for` 每次都分配新节点号 | `test_a_node_is_assigned_once_and_survives_a_reopen` |
| `_node_for` 不推进 `nodes_next` | 同上（两个身份撞同一个号 ⇒ 映射报重复） |
| `key_of` 查不到时返回 `None` 而不是报错 | `test_the_node_mapping_is_what_makes_an_edge_reachable` |
| `_edge_readings` 恒空（不看端点有没有节点号） | 同上 |
| `_node_map` 静默吞掉重复（不记 problems） | `test_a_duplicated_node_number_is_reported…` |
| `_load_edge_segments` 空操作（打开时不接边段） | 边那条 kill 用例的正面读数 |
| `_neighbors` 里出/入互换 | `test_an_edge_commit_makes_both_directions_visible_at_once` |
| `_vector_readings` 恒空 | `test_a_vector_identity_line_without_a_live_row_is_reported` |
| `_vector_readings` 不看"恰好一行" | `test_a_duplicated_live_vector_row_is_reported` |
| `_unverified` 有图段却不说 `node`（静默） | `test_a_healthy_graph_segment_adds_only_the_missing_node_mapping`（Task 8） |
| `_unverified` 恒说 `node`（报得太多） | `test_verify_stops_reporting_node_once_the_mapping_lands` |
| 提交点不校验格式版本 | `test_a_broken_commit_point_is_refused_instead_of_guessed` |
| `_check_count` 不挡负数/布尔 | 同上 |
| `put_row` 不提交（提交点漏了那条路径） | `test_reopening_the_store_keeps_everything`（Task 5） |
| 0 字节的 `.btree` 当成一棵树 | `test_a_zero_byte_index_file_left_by_a_crash_is_not_a_broken_tree` |
| 停顿落在**写盘之前**（"从来没写过"那类假阳性） | kill 那条的**夹具前提**（父进程永远等不到字节长出来） |
| `_fail_after="row"` 落在**写盘之前** | 同一条的夹具前提（失败信息里"这一笔已写"是空的） |

**计划变异表里那行"边只写 out 邻接"在这个设计里没有对应物**：出/入邻接是**同一条
记录的两个方向**（spec §4.4 "边是实体，只存一份"），两份 CSR 是封存时从边段派生的。
它的等价错法是"`in_neighbors` 直接返回 `out_neighbors`"（M33），实测被杀。

**两条已知的等价变异（如实列出来，不写成"用例松"）**：

- **M17**（`vector_live_rows` 不排除死行）：那个函数返回的是 `身份 → 行号` 的**字典**，
  同一个身份只剩最后一行；而死行**从来不是**最后一行（`_append_vector` 先把旧的记死、
  再追加新的）。所以"排除死行"这一步在**可达状态**上观测不到——要让 M17 可观测，得
  注入"最后一行的行号出现在死行表里"那种状态，而写路径造不出来。**同一处的可观测部分**
  （"追加了却忘了记死"、"死行表没进提交点"）由 M16 与 M10 各自杀死。
- **M45**（`_before_commit` 不 fsync）：进程被 kill（`TerminateProcess`／`SIGKILL`）之后
  **页缓存还在**，所以"数据先落盘"这一步在这套判据里观测不到；它只对**整机断电**有意义，
  而那不在本 Task 能跑的范围里。剩下的可观测部分（"提交点在数据之后换"）由 M02/M03 杀死。

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身有问题
（或者工作区里还有别的未提交改动在假杀）。脚本里带**还原后基线复核**：全量里红的用例先在
还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。

用法：`python scripts/mutation_line5_task9_unified_commit.py [前缀 …]`；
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

MM = "src/sentidb/multimodel.py"
NEW = "tests/test_unified_commit.py"
I_MODEL = "tests/test_i_model.py"
REL = "tests/test_relational_engine.py"

T_CLEAN_NOVEC = f"{NEW}::test_a_clean_store_without_any_vector_still_says_vector_is_unverified"
T_VEC_ATTACHED = f"{NEW}::test_the_vector_projection_is_attached_once_a_vector_exists"
T_SECOND_VEC = f"{NEW}::test_a_second_put_keeps_exactly_one_live_vector_row_and_the_new_value"
T_DIM = f"{NEW}::test_the_vector_dimension_is_fixed_by_the_first_put"
T_GETVEC = f"{NEW}::test_get_vector_answers_none_for_an_entity_which_has_none"
T_FAILED = f"{NEW}::test_a_failed_put_leaves_no_trace"
T_ROLLBACK = f"{NEW}::test_a_failed_put_rolls_back_the_bytes_it_already_wrote"
T_COMMITFAIL = f"{NEW}::test_a_commit_that_fails_leaves_no_trace_either"
T_TOMBSTONE = f"{NEW}::test_a_failed_put_does_not_resurrect_a_row_deleted_earlier"
T_BOTH_DIRS = f"{NEW}::test_an_edge_commit_makes_both_directions_visible_at_once"
T_NODE_ONCE = f"{NEW}::test_a_node_is_assigned_once_and_survives_a_reopen"
T_EDGE_IDEMPOTENT = f"{NEW}::test_putting_the_same_edge_twice_changes_nothing"
T_NODE_UNVERIFIED = f"{NEW}::test_verify_stops_reporting_node_once_the_mapping_lands"
T_NODE_MISSING = f"{NEW}::test_the_node_mapping_is_what_makes_an_edge_reachable"
T_NODE_DUP = f"{NEW}::test_a_duplicated_node_number_is_reported_instead_of_being_swallowed"
T_EDGE_FAILED = f"{NEW}::test_a_failed_edge_commit_leaves_neither_direction_nor_a_node"
T_KILL_BEFORE = f"{NEW}::test_a_real_process_kill_leaves_either_all_or_nothing"
T_KILL_AFTER = f"{NEW}::test_a_real_process_kill_after_the_commit_leaves_all_three_projections"
T_KILL_FIRST = f"{NEW}::test_a_real_process_kill_during_the_first_ever_put_commits_nothing"
T_KILL_EDGE = f"{NEW}::test_a_real_process_kill_keeps_the_committed_edge_and_drops_the_half_one"
T_ORPHAN = f"{NEW}::test_orphan_tail_bytes_counts_what_is_not_committed_yet"
T_MANIFEST = f"{NEW}::test_the_commit_manifest_is_the_only_place_lengths_come_from"
T_IDLINE = f"{NEW}::test_a_vector_identity_line_without_a_live_row_is_reported"
T_DUPLINE = f"{NEW}::test_a_duplicated_live_vector_row_is_reported"
T_SHORT = f"{NEW}::test_a_file_shorter_than_the_commit_point_is_reported_not_silently_accepted"
T_OLDSTORE = f"{NEW}::test_a_store_with_traces_but_no_commit_point_is_refused"
T_BADCOMMIT = f"{NEW}::test_a_broken_commit_point_is_refused_instead_of_guessed"
T_REOPEN = f"{REL}::test_reopening_the_store_keeps_everything"
T_ZEROIDX = f"{NEW}::test_a_zero_byte_index_file_left_by_a_crash_is_not_a_broken_tree"
T_PARTIAL = f"{NEW}::test_put_refuses_a_partial_entity"
T_HOOKS = f"{NEW}::test_the_test_hooks_refuse_a_typo_instead_of_being_inert"
T_EDGEARGS = f"{NEW}::test_put_edge_refuses_an_endpoint_which_is_none_or_a_wrong_kind"
T_NESTED = f"{NEW}::test_a_nested_write_transaction_is_refused"
T_SUFFIX = f"{NEW}::test_the_suffixes_come_from_segment_kind_in_one_place"
T_SEALED = f"{NEW}::test_sealing_the_store_graph_makes_the_csr_checkable_row_by_row"
T_HEALTHY = f"{I_MODEL}::test_a_healthy_graph_segment_adds_only_the_missing_node_mapping"

# --- 锚点（逐字取自源文件） ---------------------------------------------------

A_COMMIT_SEQ = ('            self._before_commit(_pause_before_commit)\n'
                '            self._commit_atomically()')
A_COMMIT_SEQ_PUT = ('            if values is not None:\n'
                    '                self._append_vector(key, values)\n'
                    '                self._fail_now("vector", _fail_after)\n'
                    + A_COMMIT_SEQ)
A_PUT_TAIL = ('            self._note(f"{key.kind}{ROW_SUFFIX}")\n'
              '            self._fail_now("row", _fail_after)')
A_ROW_APPEND = ('            row_id = self._rows_of(key.kind).append(\n'
                '                json.dumps(payload, ensure_ascii=False).encode("utf-8"))')
A_PUT_INDEX_MOVE = ('            self._before_commit(_pause_before_commit)\n'
                    '            self._commit_atomically()\n'
                    '        except BaseException:\n'
                    '            self._rollback()\n'
                    '            raise\n'
                    '        for old in old_ids:\n'
                    '            self._unindex_row(key, old)\n'
                    '            self._rows_of(key.kind).tombstone(old)\n'
                    '        for _column, index, index_key in handles:\n'
                    '            index.put(index_key, row_id)')
A_FSYNC = ('        self._fsync_pending()\n'
           '        if pause:\n'
           '            time.sleep(300)')
A_BEFORE_PAUSE = ('        if pause:\n'
                  '            time.sleep(300)')
A_ROLLBACK_BODY = ('        for name in sorted(self._pending):\n'
                   '            path = self.path / name\n'
                   '            if path.is_file():\n'
                   '                self._truncate_to_lengths(name)')
A_EDGE_READINGS = '        mapping = self._node_map()\n        out = list(mapping.problems)'
#: T-k 起 `_recover_body` 的截断受 `recover` 模式控制（`"report"` 只报告、不截断）。
#: 锚点从"`if size > want:` 整段"缩到"真截断那三行 + 两个分支"，前面多了 4 行注释——
#: `snapshot` / report 模式的引入改变了这一段形状，锚点随之更新（语义仍是"截与不截"）。
#: ⚠️ 三处截断收敛到 `_truncate_to_lengths()` 之后，真截断那一行从
#: `os.truncate(path, want)` 变成 `self._truncate_to_lengths(name)`；锚点跟着改，
#: 语义没变（仍是"report 不截、其余截到 `lengths`"）。
A_RECOVER_TAIL = ('                if self.recover != "report":\n'
                  '                    self._truncate_to_lengths(name)\n'
                  '                self.recovered_tails.append((name, size - want))')
A_RECOVER_BODY = ('                if self.recover != "report":\n'
                  '                    self._truncate_to_lengths(name)\n'
                  '                self.recovered_tails.append((name, size - want))\n'
                  '            elif size < want:\n'
                  '                self.recovered_short.append((name, want - size))')
#: **T-e 之后 `create()` 是先构造再赋值**（`committed = replace(...)` → 写盘 → 赋值）⇒
#: 锚点从两行变成三行。**不要**为了迁就旧锚点把赋值挪回写之前：那样 `_write_commit()`
#: 抛异常时内存会领先于盘（N1 的复审实测）。
A_CREATE_COMMIT = ('        self._write_commit(committed)\n'
                   '        self._committed = committed\n'
                   '        self._sync_providers()')
A_DIM_FIELD = ('            vector_dim=(self._pending_dim if self._pending_dim is not None\n'
               '                        else self._committed.vector_dim),')
#: T-d 之后死行表不在提交点的键里、而在 `vector_dead.log` 的**字节长度**里：
#: `_kill_vector_row` 是整个模块唯一写死行的地方（`_append_vector` / `delete_many` 都调它）。
A_KILL_APPEND = ('        self._pending_dead.add(row)\n'
                 '        self._append_bytes(VECTOR_DEAD,\n'
                 '                           _DEAD_REC.pack(row, born_seq, self._pending_seq))')
A_NODES_FIELD = ('            nodes_next=(self._pending_nodes if self._pending_nodes is not None\n'
                 '                        else self._committed.nodes_next))')
A_SYNC_VEC = '        if self._committed.vector_dim is not None and VECTOR_PROJECTION not in names:'
A_SYNC_GRAPH = '        if self._graph_segs and GRAPH_PROJECTION not in names:'
A_DIM_CHECK = '            if dim is not None and dim != len(values):'
A_DEAD_ADD = ('        old = live.get(key)\n'
              '        if old is not None:\n'
              '            self._kill_vector_row(old, self._born_seq_of_vector_row(old))')
A_LIVE_DEAD = ('        dead = self._committed_vector_dead() | set(self._pending_dead)\n'
               '        out: dict = {}')
A_ROW_REQUIRED = '        if row is None:'
A_VEC_REQUIRED = '            if vector is None:'
A_USER_NO_VEC = ('            if vector is not None:\n'
                 '                raise ValueError(\n'
                 '                    f"{key.kind} 在源数据里不可向量化')
A_PUT_KEYTYPE = ('        if not isinstance(key, EntityKey):\n'
                 '            raise ValueError(\n'
                 '                f"put 的 key 必须是 EntityKey（身份由 `identity` 归一），"')
A_HOOK_TYPES = ('        for name, value in (("_pause_before_commit", _pause_before_commit),\n'
                '                            ("_pause_after_commit", _pause_after_commit),\n'
                '                            ("_pause_after_flip", _pause_after_flip)):')
A_HOOK_STAGES = '        if _fail_after is not None and _fail_after not in stages:'
A_BEGIN_GUARD = ('        if self._pending:\n'
                 '            raise RuntimeError(\n'
                 '                "上一笔写事务还没结束（提交或回滚）——一次只能有一笔在飞")')
A_ORPHAN_TOTAL = ('        total = 0\n'
                  '        for name in self._tracked_names():')
A_DROP_TAILS = ('        dropped = False\n'
                '        for name in self._tracked_names():')
A_NODE_EXISTING = ('        existing = self.node_of(key)\n'
                   '        if existing is not None:\n'
                   '            return existing')
A_NODE_NEXT = '        self._pending_nodes = node + 1'
A_KEY_OF_GUARD = ('        reverse = self._node_map().reverse\n'
                  '        if node not in reverse:')
A_NODE_PROBLEMS = '        self._nodes = _NodeMap(forward=forward, reverse=reverse, problems=tuple(problems))'
A_LOAD_EDGES = ('        for path in sorted(self.path.glob(f"*{EDGE_SUFFIX}")):\n'
                '            relation = path.name[: -len(EDGE_SUFFIX)]')
A_NEIGHBORS = ('        found = (segment.out_neighbors(here) if direction == "out"\n'
               '                 else segment.in_neighbors(here))')
A_VEC_READINGS = ('        dim = self._committed.vector_dim\n'
                  '        if dim is None:\n'
                  '            return []')
#: ⚠️ 2026-11-28 同步：`if size != want:` 单看**两处**（另一处在提交点/长度那一侧
#: 的 `lengths` 校验里，`size` 是 `try/except OSError` 算出来的）⇒ 锚点往上扩三行到
#: `_vector_readings` 自己那段（`VECTOR_FILE` / `path.stat()` / `len(all_ids) * dim * 4`），
#: 就唯一指向"行数 × 维度 × 4 = 字节数"这条读数（I-IDS 同形那条）。
A_VEC_ROWCOUNT = ('        path = self.path / VECTOR_FILE\n'
                  '        size = path.stat().st_size if path.is_file() else 0\n'
                  '        want = len(all_ids) * dim * 4\n'
                  '        if size != want:')
A_VEC_DUPLICATE = '            if item in seen:'
A_UNVER_NODE = '        if (self._graphs or self._graph_segs) and not self._node_map().forward:'
A_FORMAT = ('        version = payload.get("format_version")\n'
            '        if version != COMMIT_FORMAT:')
A_CHECKCOUNT = '    if isinstance(value, bool) or not isinstance(value, int) or value < 0:'
A_PUTROW_COMMIT = ('            self._before_commit(False)\n'
                   '            self._commit_atomically()')
A_INDEX_READY = '        if _index_file_ready(p):\n            idx = BTreeFile(p, order=self.order, create=False)'

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    # ------------------------------------------------ 提交点的顺序
    # **T-b 之后墓碑插在 `_note(行段)` 与 `_pending_row_ids` 之间** ⇒ M01 的锚点跟着新文本走。
    ('M01 写完每个投影就提交一次（行、向量各提交一遍）', 'src/sentidb/multimodel.py',
     '        self._note(f"{key.kind}{ROW_SUFFIX}")\n        # **旧载荷先读**（墓碑一写，`_row_at` 就返回 `{}` 了——见 docstring）。\n        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]\n        for old, _payload in old_rows:\n            self._rows_of(key.kind).tombstone(old, self._pending_seq)\n            self._note(self._rows_of(key.kind).del_name)\n        self._pending_row_ids.setdefault(key, []).append(row_id)\n        self._fail_now("row", _fail_after)\n',
     '        self._note(f"{key.kind}{ROW_SUFFIX}")\n        self._commit_atomically()  # MUTT9M01\n        # **旧载荷先读**（墓碑一写，`_row_at` 就返回 `{}` 了——见 docstring）。\n        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]\n        for old, _payload in old_rows:\n            self._rows_of(key.kind).tombstone(old, self._pending_seq)\n            self._note(self._rows_of(key.kind).del_name)\n        self._pending_row_ids.setdefault(key, []).append(row_id)\n        self._fail_now("row", _fail_after)\n',
     'MUTT9M01', 'sentidb.multimodel', ['tests/test_unified_commit.py::test_a_failed_put_leaves_no_trace', 'tests/test_unified_commit.py::test_a_real_process_kill_leaves_either_all_or_nothing']),

    ('M02 提交挪到『停顿』之后（`_pause_before_commit` 时其实已经提交过了）', 'src/sentidb/multimodel.py',
     '            row_id, old_rows, handles = self._write_entity(key, row, values, _fail_after)\n            self._before_commit(_pause_before_commit)\n            self._commit_atomically()\n        except BaseException:\n',
     '            row_id, old_rows, handles = self._write_entity(key, row, values, _fail_after)\n            self._commit_atomically()  # MUTT9M02\n            self._before_commit(_pause_before_commit)\n        except BaseException:\n',
     'MUTT9M02', 'sentidb.multimodel', ['tests/test_unified_commit.py::test_a_real_process_kill_leaves_either_all_or_nothing', 'tests/test_unified_commit.py::test_a_real_process_kill_during_the_first_ever_put_commits_nothing']),

    ('M03 派生结构（索引）挪到提交**之前**更新', 'src/sentidb/multimodel.py',
     '            self._before_commit(_pause_before_commit)\n            self._commit_atomically()\n        except BaseException:\n            self._rollback()\n            raise\n        self._after_flip(_pause_after_flip)     # ← 必须在 except 之外（D-17）\n        self._apply_row_work(key, row_id, old_rows, handles)\n',
     '            for _column, index, index_key in handles:  # MUTT9M03\n                index.put(index_key, row_id)\n            self._before_commit(_pause_before_commit)\n            self._commit_atomically()\n        except BaseException:\n            self._rollback()\n            raise\n        self._after_flip(_pause_after_flip)     # ← 必须在 except 之外（D-17）\n',
     'MUTT9M03', 'sentidb.multimodel', ['tests/test_unified_commit.py::test_a_commit_that_fails_leaves_no_trace_either', 'tests/test_unified_commit.py::test_a_real_process_kill_leaves_either_all_or_nothing', 'tests/test_unified_commit.py::test_a_failed_put_leaves_no_trace']),

    # ------------------------------------------------ 回滚与恢复
    ("M04 `_rollback` 空操作（失败不截尾巴）", MM,
     A_ROLLBACK_BODY,
     '        pass  # MUTT9M04\n'
     '        if False:\n'
     '            os.truncate(self.path / "x", 0)',
     "MUTT9M04", "sentidb.multimodel", [T_ROLLBACK, T_FAILED, T_EDGE_FAILED]),

    ("M05 `_recover` 空操作（打开时不截孤儿尾巴）", MM,
     A_RECOVER_BODY,
     '                if False:  # MUTT9M05\n'
     '                    os.truncate(path, want)\n'
     '                self.recovered_tails.append((name, size - want))\n'
     '            elif size < want:\n'
     '                self.recovered_short.append((name, want - size))',
     "MUTT9M05", "sentidb.multimodel", [T_KILL_BEFORE, T_KILL_FIRST, T_KILL_EDGE]),

    ("M06 `_recover` 不报『短于提交点』（丢了数据当没事）", MM,
     '            elif size < want:\n'
     '                self.recovered_short.append((name, want - size))',
     '            elif False:  # MUTT9M06\n'
     '                self.recovered_short.append((name, want - size))',
     "MUTT9M06", "sentidb.multimodel", [T_SHORT]),

    # **M07 的锚点必须落在"拒绝"这一行上**（2026-10-26 修）：`_load_commit` 现在把
    # "有痕迹、没有提交点"直接拒掉，认账那一支只剩**空目录**能走到 —— 而空目录里
    # `_tracked_names()` 本就是空集，改那一支是**等价变异**（`--check` 查不出来，
    # 因为锚点还在）。改成改 `if traces:` 之后，凡是有痕迹的库都会被"认账"读下去，
    # `test_a_store_with_traces_but_no_commit_point_is_refused` 一定红。
    ("M07 有痕迹、没有提交点也照样认账（不拒绝旧库）", MM,
     '            if traces:',
     '            if False:  # MUTT9M07',
     "MUTT9M07", "sentidb.multimodel", [T_OLDSTORE]),

    ("M08 `create()` 不落那个空提交点", MM,
     A_CREATE_COMMIT,
     '        pass  # MUTT9M08\n        self._sync_providers()',
     "MUTT9M08", "sentidb.multimodel", [T_KILL_FIRST]),

    # ------------------------------------------------ 提交点里记了什么
    ("M09 提交点不记 `vector_dim`", MM,
     A_DIM_FIELD,
     '            vector_dim=None,  # MUTT9M09',
     "MUTT9M09", "sentidb.multimodel", [T_VEC_ATTACHED, T_DIM]),

    ("M10 提交点不记死行表（记录写下去但**不 `_note`** ⇒ `lengths` 里没有它）", MM,
     A_KILL_APPEND,
     '        self._pending_dead.add(row)\n'
     '        with open(self.path / VECTOR_DEAD, "ab", buffering=0) as handle:  # MUTT9M10\n'
     '            handle.write(_DEAD_REC.pack(row, born_seq, self._pending_seq))\n',
     "MUTT9M10", "sentidb.multimodel", [T_SECOND_VEC]),

    ("M11 提交点不记 `nodes_next`", MM,
     A_NODES_FIELD,
     '            nodes_next=0)  # MUTT9M11',
     "MUTT9M11", "sentidb.multimodel", [T_NODE_ONCE, T_KILL_EDGE]),

    # ------------------------------------------------ 投影接得对不对
    ("M12 `_sync_providers` 不接向量投影", MM,
     A_SYNC_VEC,
     '        if False:  # MUTT9M12',
     "MUTT9M12", "sentidb.multimodel", [T_VEC_ATTACHED, T_KILL_BEFORE]),

    ("M13 `_sync_providers` 开机就接向量投影（『报得太多』的反面）", MM,
     A_SYNC_VEC,
     '        if True:  # MUTT9M13',
     "MUTT9M13", "sentidb.multimodel", [T_CLEAN_NOVEC]),

    ("M14 `_sync_providers` 不接图投影", MM,
     A_SYNC_GRAPH,
     '        if False:  # MUTT9M14',
     "MUTT9M14", "sentidb.multimodel", [T_KILL_EDGE, T_NODE_UNVERIFIED]),

    ("M15 向量的维度校验去掉", MM,
     A_DIM_CHECK,
     '            if False:  # MUTT9M15',
     "MUTT9M15", "sentidb.multimodel", [T_DIM]),

    ("M16 `_append_vector` 不记死行（只追加）", MM,
     A_DEAD_ADD,
     '        old = live.get(key)  # MUTT9M16\n'
     '        if False:\n'
     '            self._kill_vector_row(old, self._born_seq_of_vector_row(old))',
     "MUTT9M16", "sentidb.multimodel", [T_SECOND_VEC, T_DUPLINE]),

    ("M17 `vector_live_rows` 不排除死行", MM,
     A_LIVE_DEAD,
     '        dead = set()  # MUTT9M17\n'
     '        out: dict = {}',
     "MUTT9M17", "sentidb.multimodel", [T_SECOND_VEC, T_DUPLINE]),

    # ------------------------------------------------ put 的入口校验
    ("M18 `put` 不要求行投影", MM,
     A_ROW_REQUIRED,
     '        if False:  # MUTT9M18',
     "MUTT9M18", "sentidb.multimodel", [T_PARTIAL]),

    ("M19 `put` 不要求向量投影", MM,
     A_VEC_REQUIRED,
     '            if False:  # MUTT9M19',
     "MUTT9M19", "sentidb.multimodel", [T_PARTIAL]),

    ("M20 `put` 对不可向量化的 kind 也收向量", MM,
     A_USER_NO_VEC,
     '            if False:  # MUTT9M20\n'
     '                raise ValueError(\n'
     '                    f"{key.kind} 在源数据里不可向量化',
     "MUTT9M20", "sentidb.multimodel", [T_PARTIAL]),

    ("M21 `put` 的 key 类型校验去掉", MM,
     A_PUT_KEYTYPE,
     '        if False:  # MUTT9M21\n'
     '            raise ValueError(\n'
     '                f"put 的 key 必须是 EntityKey（身份由 `identity` 归一），"',
     "MUTT9M21", "sentidb.multimodel", [T_PARTIAL]),

    ("M22 钩子的类型校验去掉", MM,
     A_HOOK_TYPES,
     '        for name, value in ():  # MUTT9M22',
     "MUTT9M22", "sentidb.multimodel", [T_HOOKS]),

    ("M23 钩子的取值校验去掉（拼错就静默不炸）", MM,
     A_HOOK_STAGES,
     '        if False:  # MUTT9M23',
     "MUTT9M23", "sentidb.multimodel", [T_HOOKS]),

    ("M24 `_begin` 不查『上一笔还没结束』", MM,
     A_BEGIN_GUARD,
     '        if False:  # MUTT9M24\n'
     '            raise RuntimeError(\n'
     '                "上一笔写事务还没结束（提交或回滚）——一次只能有一笔在飞")',
     "MUTT9M24", "sentidb.multimodel", [T_NESTED]),

    # ------------------------------------------------ 孤儿尾巴
    ("M25 `orphan_tail_bytes` 恒 0", MM,
     A_ORPHAN_TOTAL,
     '        total = 0  # MUTT9M25\n'
     '        for name in []:',
     "MUTT9M25", "sentidb.multimodel", [T_ORPHAN]),

    ("M26 `_drop_orphan_tails` 空操作", MM,
     A_DROP_TAILS,
     '        dropped = False  # MUTT9M26\n'
     '        for name in []:',
     "MUTT9M26", "sentidb.multimodel", [T_ORPHAN]),

    # ------------------------------------------------ 节点映射段
    ("M27 `_node_for` 每次都分配新节点号", MM,
     A_NODE_EXISTING,
     '        existing = None  # MUTT9M27\n'
     '        if existing is not None:\n'
     '            return existing',
     "MUTT9M27", "sentidb.multimodel", [T_NODE_ONCE, T_EDGE_IDEMPOTENT]),

    ("M28 `_node_for` 不推进 `nodes_next`", MM,
     A_NODE_NEXT,
     '        pass  # MUTT9M28',
     "MUTT9M28", "sentidb.multimodel", [T_NODE_ONCE, T_NODE_UNVERIFIED]),

    ("M29 `key_of` 查不到时返回 `None` 而不是报错", MM,
     A_KEY_OF_GUARD,
     '        reverse = self._node_map().reverse  # MUTT9M29\n'
     '        if False:',
     "MUTT9M29", "sentidb.multimodel", [T_NODE_MISSING]),

    ("M30 `_edge_readings` 恒空（不看端点有没有节点号）", MM,
     A_EDGE_READINGS,
     '        mapping = self._node_map()  # MUTT9M30\n'
     '        return []\n'
     '        out = list(mapping.problems)',
     "MUTT9M30", "sentidb.multimodel", [T_NODE_MISSING, T_NODE_DUP]),

    ("M31 `_node_map` 静默吞掉重复（不记 problems）", MM,
     A_NODE_PROBLEMS,
     '        self._nodes = _NodeMap(forward=forward, reverse=reverse)  # MUTT9M31',
     "MUTT9M31", "sentidb.multimodel", [T_NODE_DUP]),

    ("M32 `_load_edge_segments` 空操作（打开时不接边段）", MM,
     A_LOAD_EDGES,
     '        for path in sorted([]):  # MUTT9M32\n'
     '            relation = path.name[: -len(EDGE_SUFFIX)]',
     "MUTT9M32", "sentidb.multimodel", [T_KILL_EDGE]),

    ("M33 `_neighbors` 里出/入互换", MM,
     A_NEIGHBORS,
     '        found = (segment.in_neighbors(here) if direction == "out"  # MUTT9M33\n'
     '                 else segment.out_neighbors(here))',
     "MUTT9M33", "sentidb.multimodel", [T_BOTH_DIRS, T_KILL_EDGE]),

    ("M34 `_unverified` 有图段却不说 `node`（静默）", MM,
     A_UNVER_NODE,
     '        if False:  # MUTT9M34',
     "MUTT9M34", "sentidb.multimodel", [T_HEALTHY]),

    ("M35 `_unverified` 恒说 `node`（报得太多）", MM,
     A_UNVER_NODE,
     '        if True:  # MUTT9M35',
     "MUTT9M35", "sentidb.multimodel", [T_NODE_UNVERIFIED, T_CLEAN_NOVEC]),

    # ------------------------------------------------ 向量侧的两条读数
    ("M36 `_vector_readings` 恒空", MM,
     A_VEC_READINGS,
     '        return []  # MUTT9M36\n'
     '        dim = self._committed.vector_dim',
     "MUTT9M36", "sentidb.multimodel", [T_IDLINE, T_DUPLINE, T_SHORT]),

    ("M37 `_vector_readings` 不看『恰好一行』", MM,
     A_VEC_DUPLICATE,
     '            if False:  # MUTT9M37',
     "MUTT9M37", "sentidb.multimodel", [T_DUPLINE]),

    ("M38 `_vector_readings` 不比行数与字节数（I-IDS 同形那条）", MM,
     A_VEC_ROWCOUNT,
     '        path = self.path / VECTOR_FILE\n'
     '        size = path.stat().st_size if path.is_file() else 0\n'
     '        want = len(all_ids) * dim * 4\n'
     '        if False:  # MUTT9M38：行数与字节数不比了',
     "MUTT9M38", "sentidb.multimodel", [T_IDLINE]),

    # ------------------------------------------------ 提交点的读入校验
    ("M39 提交点不校验格式版本", MM,
     A_FORMAT,
     '        version = payload.get("format_version")  # MUTT9M39\n'
     '        if False:',
     "MUTT9M39", "sentidb.multimodel", [T_BADCOMMIT]),

    ("M40 `_check_count` 不挡负数/布尔", MM,
     A_CHECKCOUNT,
     '    if not isinstance(value, int):  # MUTT9M40',
     "MUTT9M40", "sentidb.multimodel", [T_BADCOMMIT]),

    # ------------------------------------------------ 别的写路径与索引文件
    ('M41 `put_row` 不提交（提交点漏了那条路径）', 'src/sentidb/multimodel.py',
     '            row_id, old_rows, handles = self._write_row_only(key, values, None)\n            self._before_commit(False)\n            self._commit_atomically()\n',
     '            row_id, old_rows, handles = self._write_row_only(key, values, None)\n            self._before_commit(False)  # MUTT9M41\n            pass\n',
     'MUTT9M41', 'sentidb.multimodel', ['tests/test_relational_engine.py::test_reopening_the_store_keeps_everything', 'tests/test_unified_commit.py::test_a_failed_put_rolls_back_the_bytes_it_already_wrote']),

    ("M42 0 字节的 `.btree` 当成一棵树", MM,
     A_INDEX_READY,
     '        if p.is_file():  # MUTT9M42\n            idx = BTreeFile(p, order=self.order, create=False)',
     "MUTT9M42", "sentidb.multimodel", [T_ZEROIDX, T_KILL_FIRST]),

    # ------------------------------------------------ 夹具前提：真的走到那一步了吗
    ('M43 停顿落在**写盘之前**（G113 现象一那类假阳性：从来没写过 ⇒ 当然不在）', 'src/sentidb/multimodel.py',
     '            row_id, old_rows, handles = self._write_entity(key, row, values, _fail_after)\n            self._before_commit(_pause_before_commit)\n',
     '            self._before_commit(_pause_before_commit)  # MUTT9M43\n            row_id, old_rows, handles = self._write_entity(key, row, values, _fail_after)\n',
     'MUTT9M43', 'sentidb.multimodel', ['tests/test_unified_commit.py::test_a_real_process_kill_leaves_either_all_or_nothing', 'tests/test_unified_commit.py::test_a_real_process_kill_during_the_first_ever_put_commits_nothing']),

    # M44 的锚点**跟着 T-c 的新文本走**：版本行登记（`_register_version`）插在"追加行"与
    # `_note(行段)` **之间**——插在 `_note` **之后**会同时打断 M01（它的锚点就从 `_note`
    # 那一行开始），所以登记点钉在 `_note` 之前，这里只重锚 M44。索引键的校验
    # （`_version_index_key`）在追加**之前**，不在锚内。
    ("M44 `_fail_after='row'` 落在**写盘之前**（同类的进程内版本）", 'src/sentidb/multimodel.py',
     '        row_id = self._rows_of(key.kind).append(\n            json.dumps(payload, ensure_ascii=False).encode("utf-8"))\n        self._register_version(key, row_id, version_key)\n        self._note(f"{key.kind}{ROW_SUFFIX}")\n        # **旧载荷先读**（墓碑一写，`_row_at` 就返回 `{}` 了——见 docstring）。\n        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]\n        for old, _payload in old_rows:\n            self._rows_of(key.kind).tombstone(old, self._pending_seq)\n            self._note(self._rows_of(key.kind).del_name)\n        self._pending_row_ids.setdefault(key, []).append(row_id)\n        self._fail_now("row", _fail_after)\n',
     '        self._fail_now("row", _fail_after)  # MUTT9M44\n        row_id = self._rows_of(key.kind).append(\n            json.dumps(payload, ensure_ascii=False).encode("utf-8"))\n        self._register_version(key, row_id, version_key)\n        self._note(f"{key.kind}{ROW_SUFFIX}")\n        # **旧载荷先读**（墓碑一写，`_row_at` 就返回 `{}` 了——见 docstring）。\n        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]\n        for old, _payload in old_rows:\n            self._rows_of(key.kind).tombstone(old, self._pending_seq)\n            self._note(self._rows_of(key.kind).del_name)\n        self._pending_row_ids.setdefault(key, []).append(row_id)\n',
     'MUTT9M44', 'sentidb.multimodel', ['tests/test_unified_commit.py::test_a_failed_put_leaves_no_trace', 'tests/test_unified_commit.py::test_a_failed_put_rolls_back_the_bytes_it_already_wrote', 'tests/test_unified_commit.py::test_a_failed_edge_commit_leaves_neither_direction_nor_a_node']),

    ("M45 `_before_commit` 不 fsync（**等价变异**：进程 kill 不丢页缓存）", MM,
     A_FSYNC,
     '        if pause:  # MUTT9M45\n'
     '            time.sleep(300)',
     "MUTT9M45", "sentidb.multimodel", [T_KILL_BEFORE, T_KILL_AFTER]),
]

# 反向 canary：只加一句注释，行为一个字节都不变 ⇒ **必须存活**。
REVERSE = [
    ("RC01 反向 canary：`put` 前面加一句纯注释", MM,
     '    def put(self, key, *, row=None, vector=None, _fail_after=None,',
     '    # 反向 canary RC01：这句话不改变任何行为\n'
     '    def put(self, key, *, row=None, vector=None, _fail_after=None,',
     "RC01", "sentidb.multimodel", [T_KILL_BEFORE, T_FAILED]),

    ("RC02 反向 canary：`_Committed` 前面加一句纯注释", MM,
     '@dataclass\nclass _Committed:',
     '@dataclass\n# 反向 canary RC02：这句话不改变任何行为\nclass _Committed:',
     "RC02", "sentidb.multimodel", [T_MANIFEST, T_ORPHAN]),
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
