"""线 5 Task 6（图段 `graph_segment.py` + CSR `csr.py`）的变异测量：每条变异先证明
**真的被加载**，再看用例咬不咬。

做法与 Task 1–5 的脚本逐字同源（G66 的第 ③ 条办法：工作区里原地改、跑、改回）。每条
变异体带唯一标记（`MUTT6..`），改完先在子进程里 import 目标模块、从 `inspect.getsource`
里确认标记在、并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——没有这一步，
"全杀"可能量的是没改过的代码。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 | 计划表里有吗 |
|---|---|---|
| `add_edge` 一条边写两份记录（出、入各一份） | `test_each_edge_is_stored_exactly_once` | ✅（计划第 1 行） |
| `in_neighbors` 返回 `out_neighbors` | `test_both_directions_work_and_are_reverses_of_each_other` | ✅（计划第 2 行） |
| 条目去重（`sorted(set(...))`，去掉"重复邻居"） | —（**等价变异**：边号在同一节点下不可能重复，见 G109） | ✅（计划第 3 行，那一行杀不掉） |
| 未知节点夹到最后一个节点（"缺边的节点返回 [0]"那一类） | `test_a_node_with_no_edges_is_not_invented` | ✅（计划第 4 行） |
| `add_edge` 无条件追加（不幂等） | `test_the_same_edge_twice_is_one_record_and_one_kind` | ➕ |
| `edge_count` 从内存集合数（不看文件） | `test_the_csr_is_rebuilt_from_the_edge_segment_file_not_from_memory` | ➕ |
| 入邻接按 `src` 建（方向写反） | `test_the_two_directions_are_reverses_on_a_reversed_graph` | ➕ |
| `rebuild_csr` 只写 `.out`、不写 `.in` | `test_the_rebuilt_csr_is_byte_identical_to_the_sealed_one` | ➕ |
| `_write_csr` 不做 `os.replace`（派生结构不落盘） | `test_seal_writes_both_csr_files_and_the_queries_use_them` | ➕ |
| 读路径缺 CSR 时**顺手重建** | `test_dropping_the_csr_keeps_the_answers_and_costs_more_reads` | ➕ |
| CSR 不在时**当成空索引**（邻接恒空） | 同上 | ➕ |
| `drop_csr_for_test` 只删文件、**不清内存** | 同上 | ➕ |
| CSR 查询不计数（判据失去读数） | `test_seal_writes_both_csr_files_and_the_queries_use_them` | ➕ |
| 退回扫边段时**从内存表答**（不读文件） | `test_without_a_csr_the_answers_come_from_scanning_the_edge_segment` | ➕ |
| 封存之后还能加边 | `test_adding_an_edge_after_sealing_is_refused` | ➕ |
| 重开时认不出"封存过" | `test_a_reopened_sealed_segment_also_refuses_new_edges` | ➕ |
| `seal` 不置"已封存" | 同上（同一个对象那条） | ➕ |
| 不验"大小是 17 的整数倍"（截断的尾巴被当成"就到这儿"） | `test_a_truncated_tail_names_the_record_it_died_on` | ➕ |
| 不验重复端点对 | `test_a_duplicated_endpoint_pair_in_the_file_is_refused` | ➕ |
| 边号越界回绕（`% count`） | `test_an_edge_id_out_of_range_is_refused` | ➕ |
| 短读补零（外部截断读出一条假边） | `test_a_read_after_the_file_shrank_under_it_is_refused` | ➕ |
| `kind` 静默取低 8 位 | `test_a_kind_outside_the_u8_range_is_refused` | ➕ |
| `create=True` 不拒绝非空文件（静默清空） | `test_create_does_not_clear_an_existing_segment` | ➕ |
| 缺文件时静默新建 | `test_a_missing_file_without_create_is_not_silently_created` | ➕ |
| 主文件后缀不校验（派生结构路径各拼一次） | `test_a_path_that_is_not_named_edges_is_refused` | ➕ |
| `has_csr` 用 `or`（半份也算齐全） | `test_a_half_written_derived_structure_is_not_a_healthy_seal` | ➕ |
| `edge_records` / `edge_set` 从内存表答 | 同上 + `test_the_csr_is_rebuilt_from_the_edge_segment_file...` | ➕ |
| `kind` 不落盘（打包成 0） | `test_the_edge_kind_survives_a_round_trip_and_a_reopen` | ➕ |
| `edge_at` 交换 `src`/`dst` | `test_both_directions_work_and_are_reverses_of_each_other` | ➕ |
| `_require_open` 不挡"关闭之后再用" | `test_close_is_idempotent_and_use_after_close_is_refused` | ➕ |
| 记录格式改成 `<qqi`（spec 定的是 u8） | `test_the_edge_record_format_is_fixed_size` | ➕ |
| CSR：条目引用未声明节点时**静默丢掉** | `test_csr_refuses_an_entry_whose_node_is_not_declared` | ➕（计划样例就是这个写法） |
| CSR：`of` 用 `bisect_right` | `test_csr_looks_up_only_the_entries_of_that_node` | ➕ |
| CSR：条目只按边号排序（丢掉按节点分组） | 同上（构造期就炸） | ➕ |
| CSR：头里的节点数写成条目数 | `test_csr_round_trips_through_bytes` | ➕ |
| CSR：不验魔数 / 不验长度 | `test_csr_refuses_a_truncated_or_foreign_file` | ➕ |
| CSR：不验 offsets 单调 / 节点号升序 / 切片内升序 | `test_csr_refuses_a_file_whose_offsets_do_not_add_up` | ➕ |
| CSR：`of` 返回内部数组（不是副本） | `test_the_returned_entries_are_a_copy` | ➕ |
| CSR：重复条目不报 | `test_csr_refuses_the_same_edge_twice_under_one_node` | ➕ |
| CSR：负边号不报 | `test_csr_refuses_a_negative_edge_id` | ➕ |
| CSR：`bool` 被当成 0/1（`isinstance(True, int)`） | `test_a_node_that_is_not_an_int_is_refused` | ➕ |
| CSR：`_pair_of` 把字符串逐字符拆开 | `test_csr_refuses_a_malformed_entry` | ➕ |

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身有问题
（或者工作区里还有别的未提交改动在假杀）。脚本里带**还原后基线复核**：全量里红的用例先在
还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。

用法：`python scripts/mutation_line5_task6_graph_segment.py [前缀 …]`；跑完自动还原，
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

CSR = "src/sentidb/storage/csr.py"
GS = "src/sentidb/storage/graph_segment.py"
TESTS = "tests/test_graph_segment.py"

T_ONCE = f"{TESTS}::test_each_edge_is_stored_exactly_once"
T_COUNT = f"{TESTS}::test_the_edge_count_is_the_number_of_records_on_disk"
T_TWICE = f"{TESTS}::test_the_same_edge_twice_is_one_record_and_one_kind"
T_FORMAT = f"{TESTS}::test_the_edge_record_format_is_fixed_size"
T_BIG = f"{TESTS}::test_a_nineteen_digit_id_round_trips"
T_I64 = f"{TESTS}::test_an_id_outside_i64_is_refused_by_name"
T_TRUNC = f"{TESTS}::test_a_truncated_tail_names_the_record_it_died_on"
T_DUP = f"{TESTS}::test_a_duplicated_endpoint_pair_in_the_file_is_refused"
T_CREATE = f"{TESTS}::test_create_does_not_clear_an_existing_segment"
T_MISSING = f"{TESTS}::test_a_missing_file_without_create_is_not_silently_created"
T_PATH = f"{TESTS}::test_a_path_that_is_not_named_edges_is_refused"
T_DIR = f"{TESTS}::test_both_directions_work_and_are_reverses_of_each_other"
T_REV = f"{TESTS}::test_the_two_directions_are_reverses_on_a_reversed_graph"
T_LOOP = f"{TESTS}::test_a_self_loop_is_in_both_directions"
T_TARGET = f"{TESTS}::test_a_node_that_only_appears_as_a_target_has_no_out_neighbors"
T_NOEDGE = f"{TESTS}::test_a_node_with_no_edges_is_not_invented"
T_SEAL = f"{TESTS}::test_seal_writes_both_csr_files_and_the_queries_use_them"
T_SEALN = f"{TESTS}::test_sealing_reports_how_many_entries_it_wrote"
T_SCAN = f"{TESTS}::test_without_a_csr_the_answers_come_from_scanning_the_edge_segment"
T_ROWWISE = f"{TESTS}::test_the_csr_matches_the_edge_segment_row_by_row"
T_DERIVED = f"{TESTS}::test_the_csr_is_derived_and_can_be_rebuilt"
T_DROP = f"{TESTS}::test_dropping_the_csr_keeps_the_answers_and_costs_more_reads"
T_BYTES = f"{TESTS}::test_the_rebuilt_csr_is_byte_identical_to_the_sealed_one"
T_FROMFILE = f"{TESTS}::test_the_csr_is_rebuilt_from_the_edge_segment_file_not_from_memory"
T_CORRUPT = f"{TESTS}::test_a_corrupt_csr_is_refused_by_name_and_rebuild_fixes_it"
T_REOPEN = f"{TESTS}::test_the_csr_survives_a_reopen_and_is_still_used"
T_EMPTY = f"{TESTS}::test_an_empty_segment_seals_into_a_valid_empty_csr"
T_SEALEDADD = f"{TESTS}::test_adding_an_edge_after_sealing_is_refused"
T_REOPENADD = f"{TESTS}::test_a_reopened_sealed_segment_also_refuses_new_edges"
T_HALF = f"{TESTS}::test_a_half_written_derived_structure_is_not_a_healthy_seal"
T_GROW = f"{TESTS}::test_an_unsealed_segment_still_takes_edges_after_a_reopen"
T_NODEINT = f"{TESTS}::test_a_node_that_is_not_an_int_is_refused"
T_KIND = f"{TESTS}::test_a_kind_outside_the_u8_range_is_refused"
T_KINDKEEP = f"{TESTS}::test_the_edge_kind_survives_a_round_trip_and_a_reopen"
T_EDGEID = f"{TESTS}::test_an_edge_id_out_of_range_is_refused"
T_LAYOUT = f"{TESTS}::test_the_files_layout_matches_the_segment_kind_registry"
T_CLOSE = f"{TESTS}::test_close_is_idempotent_and_use_after_close_is_refused"
T_SHORT = f"{TESTS}::test_a_read_after_the_file_shrank_under_it_is_refused"
T_CSRLOOKUP = f"{TESTS}::test_csr_looks_up_only_the_entries_of_that_node"
T_CSRUNDECL = f"{TESTS}::test_csr_refuses_an_entry_whose_node_is_not_declared"
T_CSRDUP = f"{TESTS}::test_csr_refuses_the_same_edge_twice_under_one_node"
T_CSRMAL = f"{TESTS}::test_csr_refuses_a_malformed_entry"
T_CSRNEG = f"{TESTS}::test_csr_refuses_a_negative_edge_id"
T_CSRCOPY = f"{TESTS}::test_the_returned_entries_are_a_copy"
T_CSRRT = f"{TESTS}::test_csr_round_trips_through_bytes"
T_CSRTRUNC = f"{TESTS}::test_csr_refuses_a_truncated_or_foreign_file"
T_CSRSHAPE = f"{TESTS}::test_csr_refuses_a_file_whose_offsets_do_not_add_up"
T_CSRGOOD = f"{TESTS}::test_a_good_hand_built_blob_loads"

# --- 锚点（逐字取自源文件） ---------------------------------------------------

A_PAIR = ('    if isinstance(item, (tuple, list)):\n'
          '        if len(item) == 2:\n'
          '            return item[0], item[1]')
A_UNDECL = ('            if node not in declared:\n'
            '                raise ValueError(\n'
            '                    f"CSR 的条目引用了没声明的节点 {node}（声明的节点是 "\n'
            '                    f"{self.node_ids[:8]}{\'…\' if len(self.node_ids) > 8 else \'\'}）——"\n'
            '                    f"留着它的话，offsets 数不到这一条，它会从邻接里静默消失")')
A_OF = ('        k = bisect.bisect_left(self.node_ids, value)\n'
        '        if k >= len(self.node_ids) or self.node_ids[k] != value:\n'
        '            return []\n'
        '        return self.entries[self.offsets[k]: self.offsets[k + 1]]')
A_SORT = '        pairs.sort()                              # 按 (节点, 边号) 升序'
A_HEADER = '        out = bytearray(_HEADER.pack(MAGIC, len(self.node_ids), len(self.entries)))'
A_MAGIC = ('        if magic != MAGIC:\n'
           '            raise ValueError(')
A_LEN = ('        expected = _HEADER.size + (n_nodes + n_entries + n_nodes + 1) * _I64.size\n'
         '        if len(blob) != expected:')
A_MONO = ('        for a, b in zip(offsets, offsets[1:]):\n'
          '            if a > b:')
A_NODEORDER = ('        for a, b in zip(node_ids, node_ids[1:]):\n'
               '            if a >= b:')
A_BLOCK = ('            for a, b in zip(block, block[1:]):\n'
           '                if a >= b:')
A_COPY = '        return self.entries[self.offsets[k]: self.offsets[k + 1]]'
A_DUP = ('            if (node, edge_id) in seen_entries:\n'
         '                raise ValueError(')
A_NEG = ('            if edge_id < 0:\n'
         '                raise ValueError(f"CSR 的边号不能是负数：{edge_id}")')
A_BOOL = '    if isinstance(value, bool) or not isinstance(value, int):'

B_EXISTING = ('        existing = self._identity.get((s, d))\n'
              '        if existing is not None:')
B_PACK = '        blob = RECORD.pack(s, d, k)         # 先打包：范围/类型的问题在这里就报'
B_WRITE = ('        blob = RECORD.pack(s, d, k)         # 先打包：范围/类型的问题在这里就报\n'
           '        self._fh.seek(0, os.SEEK_END)\n'
           '        self._fh.write(blob)\n'
           '        self._fh.flush()')
B_COUNT = ('        self._require_open()\n'
           '        return os.fstat(self._fh.fileno()).st_size // RECORD_BYTES')
B_IN = '        return self._neighbors(node, "in")'
B_INENTRY = '            in_entries.append((edge.dst, edge_id))'
B_WRITEBOTH = ('        self._write_csr(self.out_path, out)\n'
               '        self._write_csr(self.in_path, into)')
B_REPLACE = '            os.replace(temporary, path)'
B_PRESENT = ('        if not path.is_file():\n'
             '            return None')
B_DROP = ('        self._out = None\n'
          '        self._in = None\n'
          '        for path in (self.out_path, self.in_path):')
B_LOOKUP = '        self.csr_lookups += 1'
#: ⚠️ 2026-10-10 同步：退化扫描改用 `live_edge_records()` ✓（边墓碑接上时改的 ✓）。
#: 锚点过期是**全量里的锚点守卫**逮出来的 ✓ —— 与本仓库那条纪律完全一致 ✓。
B_FALLBACK = ('                return [edge.dst for edge in self.live_edge_records() if edge.src == value]\n'
              '            return [edge.src for edge in self.live_edge_records() if edge.dst == value]')
B_SEALEDADD = ('        if self._sealed:\n'
               '            raise ValueError(')
B_SEALEDDETECT = '        self._sealed = self.out_path.is_file() or self.in_path.is_file()'
B_SEALFLAG = ('        written = self.rebuild_csr()\n'
              '        self._sealed = True\n'
              '        return written')
B_SIZE = ('        size = os.fstat(self._fh.fileno()).st_size\n'
          '        if size % RECORD_BYTES:\n'
          '            raise ValueError(\n'
          '                f"边段的大小 {size} 字节不是记录长度 {RECORD_BYTES} 的整数倍——"\n'
          '                f"第 {size // RECORD_BYTES + 1} 条记录被截断了（{self.path}）")\n'
          '        count = size // RECORD_BYTES')
B_DUPCHECK = ('                seen = self._identity.get((src, dst))\n'
              '                if seen is not None:\n'
              '                    raise ValueError(')
B_RANGE = ('        if not 0 <= value < count:\n'
           '            raise IndexError(f"边号越界：{value}（这一段共 {count} 条边记录）")')
B_SHORT = ('        raw = self._read_at(value * RECORD_BYTES, RECORD_BYTES)\n'
           '        if len(raw) != RECORD_BYTES:')
B_KIND = ('        if not 0 <= value <= KIND_MAX:\n'
          '            raise ValueError(\n'
          '                f"边的 kind 必须落在 0…{KIND_MAX}（记录里它是一个 u8），收到 {value}")\n'
          '        return value')
#: ⚠️ 2026-11-28 同步：`edge_records()` 现在是一行转调 `_bulk_edge_records(live_only=False)`
#: （块读，见 `_bulk_edge_records` 的 docstring）✓ 锚点是那一行，语义不变：
#: "全部边记录 = **从边段的字节**解出来的" ✓。
B_RECORDS = '        return self._bulk_edge_records(live_only=False)'
#: ⚠️ 2026-10-10 同步：`edge_set` 改用 `live_edge_records()` ✓（同上 ✓）。
B_SET = '        return {edge.pair for edge in self.live_edge_records()}'
B_SWAP = '        return Edge(edge_id=value, src=src, dst=dst, kind=kind)'
B_CREATE = '            if self.path.is_file() and self.path.stat().st_size > 0:'
B_MISSING = ('            raise FileNotFoundError(\n'
             '                f"边段文件不存在：{self.path}（要新建请显式 create=True）")')
B_PATH = ('        if not name.endswith(MAIN_SUFFIX):\n'
          '            raise ValueError(')
B_HASCSR = '        return self.out_path.is_file() and self.in_path.is_file()'
B_REQUIRE = ('    def _require_open(self) -> None:\n'
             '        if self._closed:\n'
             '            raise ValueError("图段已关闭（要接着读写请重新打开）")')
B_RECORD = 'RECORD = struct.Struct("<qqB")'

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    # ---------------------------------------------------------- 判据 1：一条边只存一次
    ("M01 `add_edge` 无条件追加（同一条边写第二遍就多一条记录）", GS,
     B_EXISTING,
     '        existing = None  # MUTT6M01\n'
     '        if existing is not None:',
     "MUTT6M01", "sentidb.storage.graph_segment", [T_TWICE, T_COUNT]),

    ("M02 一条边写两份记录（出边一份、入边一份）", GS,
     B_WRITE,
     '        blob = RECORD.pack(s, d, k)  # MUTT6M02\n'
     '        self._fh.seek(0, os.SEEK_END)\n'
     '        self._fh.write(blob)\n'
     '        self._fh.write(RECORD.pack(d, s, k))\n'
     '        self._fh.flush()',
     "MUTT6M02", "sentidb.storage.graph_segment", [T_ONCE, T_COUNT]),

    ("M03 `edge_count` 从内存集合数（不看文件）", GS,
     B_COUNT,
     '        self._require_open()\n'
     '        return len(self._identity)  # MUTT6M03',
     "MUTT6M03", "sentidb.storage.graph_segment", [T_FROMFILE, T_COUNT]),

    ("M04 `edge_records` 从内存表答（不读边段）", GS,
     B_RECORDS,
     '        return [Edge(eid, s, d, k) for (s, d), (eid, k)\n'
     '                in self._identity.items()]  # MUTT6M04',
     "MUTT6M04", "sentidb.storage.graph_segment", [T_FROMFILE]),

    ("M05 `edge_set` 从内存表答（不读边段）", GS,
     B_SET,
     '        return set(self._identity)  # MUTT6M05',
     "MUTT6M05", "sentidb.storage.graph_segment", [T_FROMFILE]),

    ("M06 不验『大小是 17 的整数倍』（截断的尾巴被当成『就到这儿』）", GS,
     B_SIZE,
     '        count = self.edge_count  # MUTT6M06',
     "MUTT6M06", "sentidb.storage.graph_segment", [T_TRUNC]),

    ("M07 不验重复端点对（边段里两条同样的边照收）", GS,
     B_DUPCHECK,
     '                seen = self._identity.get((src, dst))\n'
     '                if False:  # MUTT6M07\n'
     '                    raise ValueError(',
     "MUTT6M07", "sentidb.storage.graph_segment", [T_DUP]),

    ("M08 `create=True` 不拒绝非空文件（静默清空已提交的边）", GS,
     B_CREATE,
     '            if False:  # MUTT6M08',
     "MUTT6M08", "sentidb.storage.graph_segment", [T_CREATE]),

    ("M09 缺文件时静默新建（拼错路径看不出错）", GS,
     B_MISSING,
     '            self._fh = open(self.path, "w+b", buffering=0)  # MUTT6M09',
     "MUTT6M09", "sentidb.storage.graph_segment", [T_MISSING]),

    ("M10 主文件后缀不校验（派生结构路径各拼一次）", GS,
     B_PATH,
     '        if False:  # MUTT6M10\n'
     '            raise ValueError(',
     "MUTT6M10", "sentidb.storage.graph_segment", [T_PATH, T_LAYOUT]),

    ("M11 记录格式改成 `<qqi`（spec 定的是 i64+i64+u8）", GS,
     B_RECORD,
     'RECORD = struct.Struct("<qqi")  # MUTT6M11',
     "MUTT6M11", "sentidb.storage.graph_segment", [T_FORMAT]),

    ("M12 `kind` 不落盘（打包成 0）", GS,
     B_PACK,
     '        blob = RECORD.pack(s, d, 0)  # MUTT6M12',
     "MUTT6M12", "sentidb.storage.graph_segment", [T_KINDKEEP]),

    ("M13 `kind` 静默取低 8 位（越界不报）", GS,
     B_KIND,
     '        return value & 0xFF  # MUTT6M13',
     "MUTT6M13", "sentidb.storage.graph_segment", [T_KIND]),

    # ---------------------------------------------------------- 判据 2：两个方向互为反向
    ("M14 `in_neighbors` 返回 `out_neighbors`", GS,
     B_IN,
     '        return self._neighbors(node, "out")  # MUTT6M14',
     "MUTT6M14", "sentidb.storage.graph_segment", [T_DIR, T_REV]),

    ("M15 入邻接按 `src` 建（方向写反）", GS,
     B_INENTRY,
     '            in_entries.append((edge.src, edge_id))  # MUTT6M15',
     "MUTT6M15", "sentidb.storage.graph_segment", [T_DIR, T_REV]),

    ("M16 `edge_at` 交换 `src`/`dst`", GS,
     B_SWAP,
     '        return Edge(edge_id=value, src=dst, dst=src, kind=kind)  # MUTT6M16',
     "MUTT6M16", "sentidb.storage.graph_segment", [T_DIR, T_LOOP]),

    ("M17 边号越界回绕（`% count`，读出一条别的边）", GS,
     B_RANGE,
     '        value = value % count  # MUTT6M17',
     "MUTT6M17", "sentidb.storage.graph_segment", [T_EDGEID]),

    ("M18 短读补零（外部截断读出一条假边）", GS,
     B_SHORT,
     '        raw = self._read_at(value * RECORD_BYTES, RECORD_BYTES)  # MUTT6M18\n'
     '        raw = raw.ljust(RECORD_BYTES, b"\\x00")\n'
     '        if len(raw) != RECORD_BYTES:',
     "MUTT6M18", "sentidb.storage.graph_segment", [T_SHORT]),

    # ---------------------------------------------------------- 判据 3：CSR 是派生的
    ("M19 读路径缺 CSR 时顺手重建（删掉派生结构观测不到）", GS,
     B_PRESENT,
     '        if not path.is_file():\n'
     '            self.rebuild_csr()  # MUTT6M19\n'
     '            return self._out if direction == "out" else self._in',
     "MUTT6M19", "sentidb.storage.graph_segment", [T_DROP, T_SCAN]),

    ("M20 CSR 不在时当成空索引（邻接恒空）", GS,
     B_PRESENT,
     '        if not path.is_file():\n'
     '            return CSR([], [])  # MUTT6M20',
     "MUTT6M20", "sentidb.storage.graph_segment", [T_SCAN, T_DROP]),

    ("M21 `drop_csr_for_test` 只删文件、不清内存", GS,
     B_DROP,
     '        for path in (self.out_path, self.in_path):  # MUTT6M21',
     "MUTT6M21", "sentidb.storage.graph_segment", [T_DROP]),

    ("M22 CSR 查询不计数（判据失去读数）", GS,
     B_LOOKUP,
     '        self.csr_lookups += 0  # MUTT6M22',
     "MUTT6M22", "sentidb.storage.graph_segment", [T_SEAL, T_REOPEN, T_EMPTY]),

    ("M23 退回扫边段时从内存表答（不读文件）", GS,
     B_FALLBACK,
     '                return [d for (s, d) in self._identity if s == value]  # MUTT6M23\n'
     '            return [s for (s, d) in self._identity if d == value]',
     "MUTT6M23", "sentidb.storage.graph_segment", [T_SCAN, T_DROP]),

    ("M24 `rebuild_csr` 只写 `.out`、不写 `.in`", GS,
     B_WRITEBOTH,
     '        self._write_csr(self.out_path, out)  # MUTT6M24',
     "MUTT6M24", "sentidb.storage.graph_segment", [T_BYTES, T_DERIVED]),

    ("M25 `_write_csr` 不做 `os.replace`（派生结构不落盘）", GS,
     B_REPLACE,
     '            pass  # MUTT6M25',
     "MUTT6M25", "sentidb.storage.graph_segment", [T_SEAL, T_REOPEN, T_EMPTY]),

    ("M26 `has_csr` 用 `or`（半份也算齐全）", GS,
     B_HASCSR,
     '        return self.out_path.is_file() or self.in_path.is_file()  # MUTT6M26',
     "MUTT6M26", "sentidb.storage.graph_segment", [T_HALF, T_DROP]),

    ("M27 封存之后还能加边（盘上的 CSR 悄悄过期）", GS,
     B_SEALEDADD,
     '        if False:  # MUTT6M27\n'
     '            raise ValueError(',
     "MUTT6M27", "sentidb.storage.graph_segment", [T_SEALEDADD, T_REOPENADD]),

    ("M28 重开时认不出『封存过』", GS,
     B_SEALEDDETECT,
     '        self._sealed = False  # MUTT6M28',
     "MUTT6M28", "sentidb.storage.graph_segment", [T_REOPENADD, T_HALF]),

    ("M29 `seal` 不置『已封存』", GS,
     B_SEALFLAG,
     '        written = self.rebuild_csr()  # MUTT6M29\n'
     '        self._sealed = False\n'
     '        return written',
     "MUTT6M29", "sentidb.storage.graph_segment", [T_SEALEDADD]),

    ("M30 `_require_open` 不挡『关闭之后再用』", GS,
     B_REQUIRE,
     '    def _require_open(self) -> None:  # MUTT6M30\n'
     '        if False:\n'
     '            raise ValueError("图段已关闭（要接着读写请重新打开）")',
     "MUTT6M30", "sentidb.storage.graph_segment", [T_CLOSE]),

    # ---------------------------------------------------------- CSR 本体
    ("M31 CSR：条目引用未声明节点时静默丢掉（计划样例的写法）", CSR,
     A_UNDECL,
     '            if node not in declared:  # MUTT6M31\n'
     '                continue',
     "MUTT6M31", "sentidb.storage.csr", [T_CSRUNDECL]),

    ("M32 CSR：`of` 用 `bisect_right`", CSR,
     '        k = bisect.bisect_left(self.node_ids, value)',
     '        k = bisect.bisect_right(self.node_ids, value)  # MUTT6M32',
     "MUTT6M32", "sentidb.storage.csr", [T_CSRLOOKUP]),

    ("M33 CSR：未知节点夹到最后一个节点（『缺边的节点返回 [0]』那一类）", CSR,
     A_OF,
     '        k = bisect.bisect_left(self.node_ids, value)  # MUTT6M33\n'
     '        k = max(0, min(k, len(self.node_ids) - 1))\n'
     '        return self.entries[self.offsets[k]: self.offsets[k + 1]]',
     "MUTT6M33", "sentidb.storage.csr", [T_NOEDGE, T_CSRLOOKUP]),

    ("M34 CSR：条目只按边号排序（丢掉『按节点分组』）", CSR,
     A_SORT,
     '        pairs.sort(key=lambda item: item[1])  # MUTT6M34',
     "MUTT6M34", "sentidb.storage.csr", [T_CSRLOOKUP, T_ROWWISE]),

    ("M35 CSR：头里的节点数写成条目数", CSR,
     A_HEADER,
     '        out = bytearray(_HEADER.pack(MAGIC, len(self.entries), len(self.entries)))  # MUTT6M35',
     "MUTT6M35", "sentidb.storage.csr", [T_CSRRT, T_BYTES, T_ROWWISE]),

    ("M36 CSR：不验魔数", CSR,
     A_MAGIC,
     '        if False:  # MUTT6M36\n'
     '            raise ValueError(',
     "MUTT6M36", "sentidb.storage.csr", [T_CSRTRUNC]),

    ("M37 CSR：不验长度与头是否自洽", CSR,
     A_LEN,
     '        expected = len(blob)  # MUTT6M37\n'
     '        if len(blob) != expected:',
     "MUTT6M37", "sentidb.storage.csr", [T_CSRTRUNC, T_CSRSHAPE]),

    ("M38 CSR：不验 offsets 单调", CSR,
     A_MONO,
     '        for a, b in zip(offsets, offsets[1:]):  # MUTT6M38\n'
     '            if False:',
     "MUTT6M38", "sentidb.storage.csr", [T_CSRSHAPE]),

    ("M39 CSR：不验节点号严格升序", CSR,
     A_NODEORDER,
     '        for a, b in zip(node_ids, node_ids[1:]):  # MUTT6M39\n'
     '            if False:',
     "MUTT6M39", "sentidb.storage.csr", [T_CSRSHAPE]),

    ("M40 CSR：不验切片内边号升序", CSR,
     A_BLOCK,
     '            for a, b in zip(block, block[1:]):  # MUTT6M40\n'
     '                if False:',
     "MUTT6M40", "sentidb.storage.csr", [T_CSRSHAPE]),

    ("M41 CSR：`of` 返回内部数组（不是副本）", CSR,
     A_COPY,
     '        return self.entries  # MUTT6M41',
     "MUTT6M41", "sentidb.storage.csr", [T_CSRCOPY]),

    ("M42 CSR：重复条目不报", CSR,
     A_DUP,
     '            if False:  # MUTT6M42\n'
     '                raise ValueError(',
     "MUTT6M42", "sentidb.storage.csr", [T_CSRDUP]),

    ("M43 CSR：负边号不报", CSR,
     A_NEG,
     '            if False:  # MUTT6M43\n'
     '                raise ValueError(f"CSR 的边号不能是负数：{edge_id}")',
     "MUTT6M43", "sentidb.storage.csr", [T_CSRNEG]),

    ("M44 CSR：`bool` 被当成 0/1（`isinstance(True, int)` 为真）", CSR,
     A_BOOL,
     '    if not isinstance(value, int):  # MUTT6M44',
     "MUTT6M44", "sentidb.storage.csr", [T_NODEINT]),

    ("M45 CSR：`_pair_of` 把字符串逐字符拆开", CSR,
     A_PAIR,
     '    if isinstance(item, (tuple, list, str)):  # MUTT6M45\n'
     '        if len(item) == 2:\n'
     '            return item[0], item[1]',
     "MUTT6M45", "sentidb.storage.csr", [T_CSRMAL]),

    ("M46 CSR：条目去重（`sorted(set(...))`，计划表里那一行的对象）", CSR,
     A_SORT,
     '        pairs = sorted(set(pairs))  # MUTT6M46',
     "MUTT6M46", "sentidb.storage.csr", [T_CSRLOOKUP, T_ROWWISE, T_DERIVED]),
]

# 反向 canary：只加一句注释，行为一个字节都不变 ⇒ **必须存活**。
REVERSE = [
    ("RC01 反向 canary：`csr.py` 里加一句纯注释", CSR,
     'def checked_i64(value: int, *, where: str) -> int:',
     '    # 反向 canary RC01：这句话不改变任何行为\n'
     'def checked_i64(value: int, *, where: str) -> int:',
     "RC01", "sentidb.storage.csr", [T_CSRLOOKUP, T_CSRSHAPE]),

    ("RC02 反向 canary：`graph_segment.py` 里加一句纯注释", GS,
     '    def seal(self) -> int:',
     '    # 反向 canary RC02：这句话不改变任何行为\n'
     '    def seal(self) -> int:',
     "RC02", "sentidb.storage.graph_segment", [T_SEAL, T_DROP]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——写回去的只有锚点那几个字节不同（G94 的教训）。"""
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
            if line.startswith("FAILED")}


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
                real = [line for line in full.stdout.splitlines() if line.startswith("FAILED")]
                # **假杀防线**：全量里红的用例，先在**还原后**的树上再跑一遍——还原后也红的
                # 与本变异无关。
                if real:
                    base_red = _baseline_red(path, original, real)
                    real = [line for line in real if _node_id(line) not in base_red]
                killed, scope = bool(real), "全量"
                tail = "\n".join(real) or full.stdout
            dead = [line for line in tail.splitlines() if line.startswith("FAILED")]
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
