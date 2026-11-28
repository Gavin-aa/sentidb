"""线 5 Task 5（多模型存储的关系投影 `multimodel.py`）的变异测量：每条变异先证明
**真的被加载**，再看用例咬不咬。

做法与 Task 1–4 的脚本逐字同源（G66 的第 ③ 条办法：工作区里原地改、跑、改回）。每条
变异体带唯一标记（`MUTM..`），改完先在子进程里 import 目标模块、从 `inspect.getsource`
里确认标记在、并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——没有这一步，
"全杀"可能量的是没改过的代码。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 | 计划表里有吗 |
|---|---|---|
| `scan_index` 用 `index_key[1]`（**被扫的那一列的值**）反推实体 | `test_the_index_key_carries_the_entity_id_not_the_column_value` | ✅（计划原文的 `k[1]`） |
| `_sort_key` 用 `str(值)`（字典序，不是数值序） | `test_a_secondary_index_answers_a_range` | ✅（计划原文的 `_sort_key`） |
| `put_row` 只维护主键索引，跳过二级索引 | `test_a_put_updates_every_index_on_that_table` | ✅（计划第 1 条） |
| `scan_index` 改成全表扫（不用索引） | `test_deleting_the_index_file…` | ✅（计划第 2 条） |
| 索引键不带 `src_id`（计划原文的两段键） | 同上 | ✅（G104 的修法） |
| 校验挪到写盘之后（失败的行已经落段） | `test_a_value_out_of_the_schema_is_refused` | ➕ |
| 更新时**不下掉**旧行的索引项 | `test_replacing_a_row_does_not_grow_the_index` | ➕ |
| 更新时**不记墓碑** | `test_putting_the_same_key_again_replaces_the_row` | ➕ |
| 主键索引不维护（`get_row` 退回全表扫，结果照样对） | `test_get_row_reads_exactly_one_row…` | ➕（原则 2） |
| 读路径缺索引时**顺手建一棵空树** | `test_deleting_the_index_file…` | ➕ |
| 写路径现建索引时**不补已有的行**（只放新行） | `test_an_index_missing_on_disk_is_rebuilt_on_the_next_write` | ➕ |
| `row_reads` 不计数（判据失去读数） | `test_the_index_scan_reads_only_the_rows_in_range` | ➕ |
| 全表扫用 `str(值)` 比较（两条路结果不一致） | `test_deleting_the_index_file…` | ➕ |
| 全表扫忘了范围谓词 | 同上 | ➕ |
| 端点反了不报错（静默给空结果） | `test_a_reversed_range_is_refused…` | ➕（G105 推论 1） |
| 索引键长不设上限（撞上"页面溢出"，且行已落段） | `test_a_key_too_long_for_a_page_is_refused…` | ➕ |
| 给 schema 里**每一列**建索引（计划原文的做法） | `test_a_column_without_an_index_still_answers_correctly` | ➕ |
| `__init__` 无条件 `_load()`（计划原文的做法） | 夹具（每条用例） | ➕ |
| 已有库再 `create()` 时静默换掉 schema | `test_create_refuses_to_redefine_an_existing_store` | ➕ |
| 值为 0 时不进索引（真假判断取代 `is not None`） | `test_a_zero_count_is_indexed_too` 的**后半笔**（后插的 0） | ➕（仓库规矩第 2 条） |
| `INDEX_ORDER` 用计划原文的 64（真数据的键装不下） | `test_the_index_key_limit_is_derived…` | ➕ |
| 负数当普通整数编码（静默按字典序排） | `test_a_negative_bool_or_float_value_is_refused…` | ➕ |
| `True/False` 当 0/1 进索引 | 同上 | ➕ |
| 列名不在 schema 里也静默收下 | `test_a_value_out_of_the_schema_is_refused` | ➕ |
| 载荷里的 `src_id` 与 key 不一致时静默以 key 为准 | `test_a_row_carries_its_own_identity` | ➕ |

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身有问题
（或者工作区里还有别的未提交改动在假杀）。脚本里带**还原后基线复核**：全量里红的用例先在
还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。

用法：`python scripts/mutation_line5_task5_multimodel.py [前缀 …]`；跑完自动还原，跑之前要求
被改的源文件在 git 里干净，跑完再核对一次。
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
TESTS = "tests/test_relational_engine.py"

T_GET = f"{TESTS}::test_get_finds_the_row_by_primary_key"
T_RANGE = f"{TESTS}::test_a_secondary_index_answers_a_range"
T_DROP = f"{TESTS}::test_deleting_the_index_file_changes_how_much_work_is_done_but_not_the_answer"
T_EVERY = f"{TESTS}::test_a_put_updates_every_index_on_that_table"
T_REOPEN = f"{TESTS}::test_reopening_the_store_keeps_everything"
T_ONLY_RANGE = f"{TESTS}::test_the_index_scan_reads_only_the_rows_in_range"
T_GET_ONE = f"{TESTS}::test_get_row_reads_exactly_one_row_through_the_primary_key_index"
T_SAME_ORDER = f"{TESTS}::test_the_two_paths_return_the_same_rows_in_the_same_order"
T_KEY_ID = f"{TESTS}::test_the_index_key_carries_the_entity_id_not_the_column_value"
T_ZERO = f"{TESTS}::test_a_zero_count_is_indexed_too"
T_REPLACE = f"{TESTS}::test_putting_the_same_key_again_replaces_the_row"
T_NO_GROW = f"{TESTS}::test_replacing_a_row_does_not_grow_the_index"
T_BOUNDARY = f"{TESTS}::test_a_replaced_row_does_not_come_back_after_reopening"
T_REBUILT = f"{TESTS}::test_an_index_missing_on_disk_is_rebuilt_on_the_next_write"
T_REBUILD_ALL = f"{TESTS}::test_rebuild_indexes_restores_the_read_count_and_the_same_answers"
T_NO_INDEX = f"{TESTS}::test_a_column_without_an_index_still_answers_correctly"
T_NO_ROW = f"{TESTS}::test_a_kind_without_a_row_projection_is_refused"
T_UNKNOWN = f"{TESTS}::test_an_unknown_kind_or_column_is_refused_by_name"
T_UNKNOWN_COL = f"{TESTS}::test_a_value_out_of_the_schema_is_refused"
T_BAD_VALUE = f"{TESTS}::test_a_negative_bool_or_float_value_is_refused_by_the_index"
T_REVERSED = f"{TESTS}::test_a_reversed_range_is_refused_instead_of_silently_returning_nothing"
T_ENDPOINTS = f"{TESTS}::test_range_endpoints_of_different_types_are_refused"
T_IDENTITY = f"{TESTS}::test_a_row_carries_its_own_identity"
T_LIMIT = f"{TESTS}::test_the_index_key_limit_is_a_contract_not_a_side_effect_of_the_order"
T_DENSITY = (f"{TESTS}::test_the_rebuilt_indexes_reach_the_spec_nine_targets"
             f"_on_the_rebuild_path")
T_LONG_KEY = f"{TESTS}::test_an_index_key_as_long_as_the_schema_allows_still_round_trips"
T_TOO_LONG = f"{TESTS}::test_a_key_too_long_for_a_page_is_refused_before_anything_is_written"
T_RECREATE = f"{TESTS}::test_create_refuses_to_redefine_an_existing_store"
T_NOSCHEMA = f"{TESTS}::test_a_directory_without_a_schema_is_not_silently_an_empty_store"

# --- 锚点（逐字取自源文件） ---------------------------------------------------

_IDX_KEY_BODY = ('    return (key.kind,\n'
                 '            _sort_key(value, where=f"{where}的值"),\n'
                 '            _id_part(key.src_id))')
_ENTRIES_LOOP = ('        out: list[tuple[str, tuple]] = []\n'
                 '        for column in (PK_COLUMN,) + self._declared_indexes(key.kind):')
#: ⚠️ 2026-11-28 同步：`scan_index` 的取数那一半搬进了 `_scan_range`，`_scan_all` 多了
#: `limit` 实参（`--limit` 的提前停）⇒ 锚点补上 `, limit`。语义不变：这里仍是
#: "有索引就走索引、没有才全表扫"的**分叉点**。
_SCAN_PICK = ('        idx = self._index_if_present(name, column)\n'
              '        if idx is None:\n'
              '            return self._scan_all(name, column, low_key, high_key, limit)')
_READ_PRESENT = ('        p = self._index_path(kind, column)\n'
                 '        if not p.is_file():\n'
                 '            return None\n'
                 '        idx = BTreeFile(p, order=self.order, create=False)')
_WRITE_FILL = ('            idx = BTreeFile(p, order=self.order, create=True)\n'
               '            try:\n'
               '                self._fill_index(kind, column, idx)\n'
               '            except BaseException:')
_ROW_AT = ('        self.row_reads += 1\n'
           '        blob = self._rows_of(kind).read(row_id)')
#: ⚠️ 2026-11-28 同步：`_scan_all` 的范围谓词多了一半 `low_key is None`（`scan_index(low=None)`
#: 的"显式无下界"），还断成了两行（反斜杠续行）⇒ 锚点跟着换成现在的**两行条件**。
#: M13 / M14 共用这一处锚点：M13 改 `sort_key` 的算法、M14 把谓词整个拿掉。
_SCAN_ALL = ('            sort_key = _sort_key(value, where=f"{name}.{column}")\n'
             '            if (low_key is None or low_key <= sort_key) and \\\n'
             '                    (high_key is None or sort_key < high_key):')
_REVERSED = ('            if low_key is not None and low_key > high_key:\n'
             '                # G105 推论 1 的现场：端点反了**不报错**，只静默少行（甚至一条都没有）\n'
             '                raise ValueError(')
_KEY_LIMIT = '        if length > self.key_limit:'
#: T-k 起 `_finish_open` 的补锁多了 `recover != "report"` 那一半（report 模式只读、
#: 不取锁——取锁会在目录里写 `LOCK` 的持有者记录）。后一轮又把那两行注释重排成
#: 「`LOCK`」「的持有者记录」两句（全角引号）⇒ 2026-11-28 按现在的文字重新同步。
#: 语义不变：这一段仍是"`schema.json` 在 ⇒ 先持锁、再 `_load`"。
_INIT_LOAD = ('        meta = self.path / "schema.json"\n'
              '        if meta.is_file():\n'
              '            if self.recover != "report" and not self._lock.held:\n'
              '                # 竞态补偿：判定说「是库」就必须**先持锁再读**。report 模式**故意不取锁**（它只读，取锁会写下 `LOCK`\n'
              '                # 的持有者记录，破坏「开库前后逐文件字节相同」）。\n'
              '                self._acquire_lock()\n'
              '            self._load(meta)')
_CREATE_EXISTS = ('        if meta.is_file():\n'
                  '            raise ValueError(\n'
                  '                f"这个库已经建过了（{meta} 在）：create 会静默换掉整张表的列定义，"')
_TRUE_IS_NONE = ('            value = row.get(column)\n'
                 '            if value is None:                # `is not None` 先于"真假"：0 与 "" 都要进索引\n'
                 '                continue')
_NEGATIVE = ('    if value < 0:\n'
             '        raise ValueError(\n'
             '            f"{where} 是负数 {value}；本轮索引列都是计数与时间戳（非负）——负数的保序编码"\n'
             '            f"要定宽补码，没做，所以遇到它当场报错：**静默按字典序排会给出一个看不出错的错序**")\n'
             '    digits = str(value)')
_BOOL_CHECK = ('    if isinstance(value, bool):\n'
               '        raise ValueError(\n'
               '            f"{where} 是 True/False；bool 是 int 的子类，静默当 0/1 会让布尔列与整数列"\n'
               '            f"用同一套索引键而看不出来——要索引它请显式写 0/1")')
_UNKNOWN_COL = '        if unknown:'
_SRC_MISMATCH = ('            given = EntityKey(key.kind, row[PK_COLUMN])\n'
                 '            if given.src_id != key.src_id:')
_SORT_INT = ('    digits = str(value)\n'
             '    if len(digits) > 999:\n'
             '        raise ValueError(f"{where} 有 {len(digits)} 位十进制数字，超过 999 位（位数前缀装不下）")\n'
             '    return f"{len(digits):03d}{digits}"')
_ORDER_LINE = 'INDEX_ORDER = 255'

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("M01 `scan_index` 用 `index_key[1]`（被扫的那一列的值）反推实体", MM,
     "            out.append((EntityKey(name, index_key[2]), row))",
     "            out.append((EntityKey(name, index_key[1]), row))  # MUTM01",
     "MUTM01", "sentidb.multimodel", [T_KEY_ID, T_RANGE]),

    ("M02 `_sort_key` 用 `str(值)`（字典序，数字列上范围是空的）", MM,
     _SORT_INT,
     '    return str(value)  # MUTM02',
     "MUTM02", "sentidb.multimodel", [T_RANGE, T_KEY_ID]),

    ("M03 `put_row` 只维护主键索引，跳过二级索引", MM,
     _ENTRIES_LOOP,
     '        out: list[tuple[str, tuple]] = []\n'
     '        for column in (PK_COLUMN,):  # MUTM03',
     "MUTM03", "sentidb.multimodel", [T_EVERY]),

    ("M04 `scan_index` 改成全表扫（索引一次都不读）", MM,
     _SCAN_PICK,
     '        idx = None  # MUTM04：索引一次都不读，直接全表扫\n'
     '        if idx is None:\n'
     '            return self._scan_all(name, column, low_key, high_key, limit)',
     "MUTM04", "sentidb.multimodel", [T_DROP, T_ONLY_RANGE]),

    ("M05 索引键不带 `src_id`（计划原文的两段键）", MM,
     _IDX_KEY_BODY,
     '    return (key.kind,\n'
     '            _sort_key(value, where=f"{where}的值"))  # MUTM05',
     "MUTM05", "sentidb.multimodel", [T_RANGE, T_KEY_ID]),

    ("M06 索引项校验挪到写盘之后（失败的行已经落段）", MM,
     '        entries = self._index_entries(key, row)       # 校验全部先于写盘\n        old_ids = self._row_ids_of(key)               # 旧的同一个身份（0 或 1 条）\n        handles = [(column, self._index_for_write(key.kind, column), index_key)\n                   for column, index_key in entries]\n        row_id = self._rows_of(key.kind).append(\n            json.dumps(row, ensure_ascii=False).encode("utf-8"))\n',
     '        old_ids = self._row_ids_of(key)               # 旧的同一个身份（0 或 1 条）\n        row_id = self._rows_of(key.kind).append(\n            json.dumps(row, ensure_ascii=False).encode("utf-8"))  # MUTM06\n        entries = self._index_entries(key, row)       # MUTM06：挪到写盘之后\n        handles = [(column, self._index_for_write(key.kind, column), index_key)\n                   for column, index_key in entries]\n',
     "MUTM06", "sentidb.multimodel", [T_UNKNOWN_COL, T_TOO_LONG]),

    # **T-b 之后墓碑搬到了提交之前**（spec-1 §3.2 ③）⇒ 原先"`_unindex_row` 与 `tombstone`
    # 在同一个连续块"的锚点再也表达不出 M07 的语义（"保留墓碑、只拆掉下索引"）：
    # M07 现在只锚**下索引**那一行（变异成 `pass`）；墓碑那一半归 M08 / M08'。
    ("M07 更新时下掉墓碑但**不下掉**旧行的索引项", MM,
     '        self._unindex_row(key, old, payload)',
     '        pass  # MUTM07',
     "MUTM07", "sentidb.multimodel", [T_NO_GROW, T_REPLACE]),

    # M08 跟着墓碑的新位置走：`put_row`（`_write_row_only`）的墓碑两行删掉 ⇒ 旧行还在。
    ("M08 更新时下掉索引项但**不记墓碑**（旧行还在）", MM,
     '        self._note(f"{key.kind}.rows")\n'
     '        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]\n'
     '        for old, _payload in old_rows:\n'
     '            self._rows_of(key.kind).tombstone(old, self._pending_seq)\n'
     '            self._note(self._rows_of(key.kind).del_name)',
     '        self._note(f"{key.kind}.rows")  # MUTM08\n'
     '        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]\n'
     '        for old, _payload in old_rows:\n'
     '            pass  # MUTM08：不记墓碑（旧行还在）',
     "MUTM08", "sentidb.multimodel", [T_REPLACE, T_BOUNDARY]),

    # **M08'（T-b 新增）**：`_write_entity`（`put` 那条路）的墓碑两行删掉 ——
    # `_write_row_only` 与 `_write_entity` 是**两处**写点，只测一处会漏掉另一条写路径。
    ("M08' `put` 那条路不记墓碑（旧行还在）", MM,
     '        self._note(f"{key.kind}{ROW_SUFFIX}")\n'
     '        # **旧载荷先读**（墓碑一写，`_row_at` 就返回 `{}` 了——见 docstring）。\n'
     '        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]\n'
     '        for old, _payload in old_rows:\n'
     '            self._rows_of(key.kind).tombstone(old, self._pending_seq)\n'
     '            self._note(self._rows_of(key.kind).del_name)',
     '        self._note(f"{key.kind}{ROW_SUFFIX}")  # MUTM08B\n'
     '        # **旧载荷先读**（墓碑一写，`_row_at` 就返回 `{}` 了——见 docstring）。\n'
     '        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]\n'
     '        for old, _payload in old_rows:\n'
     '            pass  # MUTM08B：不记墓碑（旧行还在）',
     "MUTM08B", "sentidb.multimodel",
     ['tests/test_unified_commit.py::test_the_row_tombstone_is_tracked_by_the_commit_point',
      'tests/test_delete_many.py::test_overwriting_a_key_at_the_flip_leaves_exactly_one_live_row']),

    ("M09 主键索引不维护（`get_row` 退回全表扫，结果照样对）", MM,
     _ENTRIES_LOOP,
     '        out: list[tuple[str, tuple]] = []\n'
     '        for column in self._declared_indexes(key.kind):  # MUTM09',
     "MUTM09", "sentidb.multimodel", [T_GET_ONE]),

    ("M10 读路径缺索引时顺手建一棵空树", MM,
     '        p = self._index_path(kind, column)\n        if not _index_file_ready(p):\n            return None\n        idx = BTreeFile(p, order=self.order, create=False)\n',
     '        p = self._index_path(kind, column)\n        if not _index_file_ready(p):\n            idx = BTreeFile(p, order=self.order, create=True)  # MUTM10\n            self._index[key] = idx\n            return idx\n        idx = BTreeFile(p, order=self.order, create=False)\n',
     "MUTM10", "sentidb.multimodel", [T_DROP, T_SAME_ORDER]),

    ("M11 写路径现建索引时不补已有的行（只放新行）", MM,
     _WRITE_FILL,
     '            idx = BTreeFile(p, order=self.order, create=True)\n'
     '            try:\n'
     '                pass  # MUTM11\n'
     '            except BaseException:',
     "MUTM11", "sentidb.multimodel", [T_REBUILT]),

    ("M12 `row_reads` 不计数（判据失去读数）", MM,
     _ROW_AT,
     '        blob = self._rows_of(kind).read(row_id)  # MUTM12',
     "MUTM12", "sentidb.multimodel", [T_ONLY_RANGE, T_GET_ONE, T_DROP]),

    ("M13 全表扫用 `str(值)` 比较（两条路结果不一致）", MM,
     _SCAN_ALL,
     '            sort_key = str(value)  # MUTM13\n'
     '            if (low_key is None or low_key <= sort_key) and \\\n'
     '                    (high_key is None or sort_key < high_key):',
     "MUTM13", "sentidb.multimodel", [T_DROP, T_SAME_ORDER]),

    ("M14 全表扫忘了范围谓词（把整张表都返回）", MM,
     _SCAN_ALL,
     '            sort_key = _sort_key(value, where=f"{name}.{column}")\n'
     '            if True:  # MUTM14：范围谓词整个拿掉',
     "MUTM14", "sentidb.multimodel", [T_DROP, T_NO_INDEX]),

    # ⚠️ 2026-11-28 同步：端点反了那一句现在躲在 `if high is not None:` 里面（上界与下界
    # 各自算键之后才比），条件文字也从 `low_key > high_key` 换成
    # `low_key is not None and low_key > high_key` ⇒ 锚点按现在的缩进/文字重写。
    # 语义仍是：**端点反了当场报错**（M15 把它换成 `if False` ⇒ 静默给一个空区间）。
    ("M15 端点反了不报错（静默给一个空区间）", MM,
     _REVERSED,
     '            if False:  # MUTM15：端点反了不报错，静默给一个空区间\n'
     '                raise ValueError(',
     "MUTM15", "sentidb.multimodel", [T_REVERSED]),

    ("M16 索引键长不设上限（撞上页面溢出，且行已经落段）", MM,
     _KEY_LIMIT,
     '        if False:  # MUTM16',
     "MUTM16", "sentidb.multimodel", [T_TOO_LONG]),

    ("M17 给 schema 里每一列都建索引（计划原文的做法）", MM,
     _ENTRIES_LOOP,
     '        out: list[tuple[str, tuple]] = []\n'
     '        for column in self._columns_of(key.kind):  # MUTM17',
     "MUTM17", "sentidb.multimodel", [T_NO_INDEX]),

    ("M18 `__init__` 无条件 `_load()`（没有 schema.json 就抛）", MM,
     _INIT_LOAD,
     '        meta = self.path / "schema.json"\n'
     '        self._load(meta)  # MUTM18',
     "MUTM18", "sentidb.multimodel", [T_GET, T_NOSCHEMA]),

    ("M19 已有库再 `create()` 时静默换掉 schema", MM,
     _CREATE_EXISTS,
     '        if False:  # MUTM19\n'
     '            raise ValueError(\n'
     '                f"这个库已经建过了（{meta} 在）：create 会静默换掉整张表的列定义，"',
     "MUTM19", "sentidb.multimodel", [T_RECREATE]),

    ("M20 值为 0 时不进索引（真假判断取代 `is not None`）", MM,
     _TRUE_IS_NONE,
     '            value = row.get(column)\n'
     '            if not value:  # MUTM20\n'
     '                continue',
     "MUTM20", "sentidb.multimodel", [T_ZERO]),

    ("M21 `INDEX_ORDER` 回到 32（一页 32 条的地板回来 ⇒ 每条又变成 128 B）", MM,
     _ORDER_LINE,
     'INDEX_ORDER = 32  # MUTM21',
     "MUTM21", "sentidb.multimodel", [T_DENSITY]),

    ("M26 `MAX_INDEX_KEY` 绑回 `max_key_bytes(INDEX_ORDER)`（键长又跟着 order 走）", MM,
     'MAX_INDEX_KEY = 115',
     'MAX_INDEX_KEY = max_key_bytes(INDEX_ORDER)  # MUTM26',
     "MUTM26", "sentidb.multimodel", [T_LIMIT, T_LONG_KEY]),

    ("M22 负数当普通整数编码（静默按字典序排）", MM,
     _NEGATIVE,
     '    digits = str(value)  # MUTM22',
     "MUTM22", "sentidb.multimodel", [T_BAD_VALUE]),

    ("M23 `True/False` 当 0/1 进索引", MM,
     _BOOL_CHECK,
     '    if False:  # MUTM23\n'
     '        raise ValueError("bool 不再单独挡")',
     "MUTM23", "sentidb.multimodel", [T_BAD_VALUE]),

    ("M24 列名不在 schema 里也静默收下", MM,
     _UNKNOWN_COL,
     '        if False:  # MUTM24',
     "MUTM24", "sentidb.multimodel", [T_UNKNOWN_COL]),

    ("M25 载荷里的 `src_id` 与 key 不一致时静默以 key 为准", MM,
     _SRC_MISMATCH,
     '            given = EntityKey(key.kind, row[PK_COLUMN])\n'
     '            if False:  # MUTM25',
     "MUTM25", "sentidb.multimodel", [T_IDENTITY]),
]

# 反向 canary：只加一句注释，行为一个字节都不变 ⇒ **必须存活**。
REVERSE = [
    ("RC01 反向 canary：`_sort_key` 里加一句纯注释", MM,
     '    family = _family_of(value, where=where)',
     '    # 反向 canary RC01：这句话不改变任何行为\n'
     '    family = _family_of(value, where=where)',
     "RC01", "sentidb.multimodel", [T_RANGE, T_ZERO]),

    # ⚠️ 2026-11-28 同步：`idx = self._index_if_present(...)` + `if idx is None:` 这两行现在
    # 出现**两处**（`iter_index_keys` 与 `_scan_range`）⇒ 锚点往下扩一行到
    # `return self._scan_all(...)`，就唯一指向 `scan_index` 那条取数路（canary 仍然只加注释）。
    ("RC02 反向 canary：`scan_index` 里加一句纯注释", MM,
     '        idx = self._index_if_present(name, column)\n'
     '        if idx is None:\n'
     '            return self._scan_all(name, column, low_key, high_key, limit)',
     '        # 反向 canary RC02：这句话不改变任何行为\n'
     '        idx = self._index_if_present(name, column)\n'
     '        if idx is None:\n'
     '            return self._scan_all(name, column, low_key, high_key, limit)',
     "RC02", "sentidb.multimodel", [T_DROP, T_ONLY_RANGE]),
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
