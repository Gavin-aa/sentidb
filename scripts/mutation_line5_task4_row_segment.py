"""线 5 Task 4（变长行段 `RowSegment`）的变异测量：每条变异先证明**真的被加载**，
再看用例咬不咬。

做法与 `mutation_line5_task1_segment_kind.py` / `mutation_line5_task2_identity.py`
逐字同源（G66 的第 ③ 条办法：工作区里原地改、跑、改回）。每条变异体带唯一标记
（`MUTR..`），改完先在子进程里 import 目标模块、从 `inspect.getsource` 里确认标记在、
并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——没有这一步，
"全杀"可能量的是没改过的代码。这个项目被假绿骗过两次。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 | 计划表里有吗 |
|---|---|---|
| `_scan` 不校验"这一行是否越过文件末尾" | `test_a_truncated_tail_names_the_row_it_died_on` | ✅（计划第 1 条） |
| `read` 不校验真读到的载荷长度 | `test_reading_after_an_external_truncation…` | ✅（计划第 2 条） |
| 墓碑改成"把这一行从表里删掉"（挪动后面所有行） | `test_a_tombstone_does_not_move_any_other_row` | ✅（计划第 3 条） |
| 长度前缀从 u32 改成 u16（64KB 处切坏行） | `test_zero_one_and_a_huge_row_all_round_trip` | ✅（计划第 4 条） |
| 超限载荷**先写前缀再报错**（盘上留下半截行） | `test_a_payload_over_the_limit_is_refused_not_truncated` | ➕ |
| `append` 不校验载荷类型（`bytes(5)` 静默写出一行 5 个零字节） | `test_a_payload_it_cannot_write_leaves_no_partial_row` | ➕ |
| 行号校验不单判 `None`/`bool`（`tombstone(True)` 静默删第 1 行） | `test_a_row_id_that_is_not_a_plain_integer…` | ➕（仓库规矩第 2 条） |
| 行号不查越界（消息变成 "list index out of range"） | 同上 | ➕（仓库规矩第 1 条） |
| `read` 不看墓碑（删掉的行照读） | `test_a_tombstone_does_not_move_any_other_row` | ➕ |
| 墓碑读成 `b""` 而不是 `None`（删掉的行与空行分不开） | 同上 | ➕ |
| `live` 不减墓碑数 | 同上 | ➕ |
| `create=True` 静默清空非空段文件 | `test_create_refuses_to_wipe_a_non_empty_segment` | ➕ |
| 缺 `create` 时静默建一个空段 | `test_a_missing_file_is_not_silently_a_new_empty_segment` | ➕ |
| `_scan` 不校验前缀完整性（2 字节补齐成 0） | `test_a_file_too_short_to_hold_a_prefix_is_refused` | ➕ |
| `append` 返回字节偏移而不是行号 | `test_zero_one_and_a_huge_row_all_round_trip` | ➕（接口契约） |
| `offset_of` 直接返回行号（把内存索引当事实来源） | `test_a_long_row_is_one_row_and_does_not_swallow_the_next_one` | ➕ |

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身
有问题（或者工作区里还有别的未提交改动在假杀）。脚本里带**还原后基线复核**：
全量里红的用例先在还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。

用法：`python scripts/mutation_line5_task4_row_segment.py [前缀 …]`；跑完自动还原，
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

ROW = "src/sentidb/storage/row_segment.py"
TESTS = "tests/test_row_segment.py"

T_EXTREMES = f"{TESTS}::test_zero_one_and_a_huge_row_all_round_trip"
T_LONG = f"{TESTS}::test_a_long_row_is_one_row_and_does_not_swallow_the_next_one"
T_NOHEADER = f"{TESTS}::test_there_is_no_file_header_so_the_first_row_starts_at_zero"
T_TRUNC = f"{TESTS}::test_a_truncated_tail_names_the_row_it_died_on"
T_PREFIX_END = f"{TESTS}::test_a_prefix_that_points_past_the_end_is_refused_by_name"
T_PREFIX_MAX = f"{TESTS}::test_a_prefix_wider_than_the_limit_is_refused_as_damage"
T_SHORT_PREFIX = f"{TESTS}::test_a_file_too_short_to_hold_a_prefix_is_refused"
T_READ_TRUNC = f"{TESTS}::test_reading_after_an_external_truncation_refuses_the_short_payload"
T_TOMBSTONE = f"{TESTS}::test_a_tombstone_does_not_move_any_other_row"
T_SCOPE = f"{TESTS}::test_a_tombstone_survives_reopening"
T_ROWID = f"{TESTS}::test_a_row_id_that_is_not_a_plain_integer_is_told_apart"
T_PARTIAL = f"{TESTS}::test_a_payload_it_cannot_write_leaves_no_partial_row"
T_OVERLIMIT = f"{TESTS}::test_a_payload_over_the_limit_is_refused_not_truncated"
T_CREATE = f"{TESTS}::test_create_refuses_to_wipe_a_non_empty_segment"
T_MISSING = f"{TESTS}::test_a_missing_file_is_not_silently_a_new_empty_segment"
T_REOPEN = f"{TESTS}::test_reopening_rebuilds_the_offset_table_from_the_bytes"
T_LIFECYCLE = f"{TESTS}::test_the_segment_is_a_context_manager_and_close_is_idempotent"
T_COMMIT = f"{TESTS}::test_it_shares_one_commit_with_a_vector_segment"

_SCAN_END_CHECK = ("            end = pos + _LEN.size + ln\n"
                   "            if end > size:")
_SCAN_PREFIX_CHECK = ("            prefix = self._read_at(pos, _LEN.size)\n"
                      "            if len(prefix) != _LEN.size:")
_APPEND_TYPE_CHECK = ('        if not isinstance(payload, _BYTES_LIKE):\n'
                      '            raise ValueError(\n'
                      '                f"append 的载荷必须是 bytes/bytearray/memoryview，"\n'
                      '                f"收到 {type(payload).__name__}：{payload!r}")\n'
                      '        blob = bytes(payload)')
_ROWID_CHECKS = ('    if row_id is None:\n'
                 '        raise ValueError(f"{where}的行号不能是 None（None 不是行号，也不会被当成第 0 行）")\n'
                 '    if isinstance(row_id, bool) or not isinstance(row_id, int):')
_ROWID_RANGE = ('    if not 0 <= row_id < count:\n'
                '        raise IndexError(f"{where}的行号越界：{row_id}（当前共 {count} 行）")')
_TOMBSTONE_BRANCH = ('        if row in self._tombstones:\n'
                     '            return None')

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("R01 `_scan` 不校验这一行是否越过文件末尾（截断的文件被读成一串错位的行）", ROW,
     _SCAN_END_CHECK,
     _SCAN_END_CHECK.replace("if end > size:", "if False:  # MUTR01"),
     "MUTR01", "sentidb.storage.row_segment", [T_TRUNC, T_PREFIX_END]),

    ("R02 `read` 不校验真读到的载荷长度（返回半截载荷）", ROW,
     "        blob = self._read_at(start + _LEN.size, ln)\n        if len(blob) != ln:",
     "        blob = self._read_at(start + _LEN.size, ln)\n        if False:  # MUTR02",
     "MUTR02", "sentidb.storage.row_segment", [T_READ_TRUNC]),

    ("R03 墓碑改成从偏移表里删掉这一行（后面所有行都挪位）", ROW,
     # 锚点跟着 `tombstone()` 的新写法走（2026-10-02 加了幂等检查与 `_append_tombstone`；
     # 2026-10-26 的 `_DEL v2` 又给 `_append_tombstone` 加了 `death_seq`；
     # T-f 把内存台账升成 `row_id → death_seq`，写入口从 `.add(row)` 变成下标赋值）——
     # 但**变异体的语义没变**：仍然是"从偏移表里删掉这一行"（挪行 ⇒ 所有索引静默指错）。
     '        if row in self._tombstones:\n'
     '            return                          # 幂等：不重复写盘\n'
     '        self._tombstones[row] = death_seq\n'
     '        self._append_tombstone(row, death_seq)',
     '        if row in self._tombstones:\n'
     '            return                          # 幂等：不重复写盘\n'
     '        self._offsets.pop(row)  # MUTR03',
     "MUTR03", "sentidb.storage.row_segment", [T_TOMBSTONE, T_SCOPE]),

    ("R04 长度前缀从 u32 改成 u16（64KB 的行当场切坏）", ROW,
     '_LEN = struct.Struct("<I")',
     '_LEN = struct.Struct("<H")  # MUTR04',
     "MUTR04", "sentidb.storage.row_segment",
     [T_EXTREMES, T_LONG, T_NOHEADER, T_PREFIX_MAX]),

    ("R05 超限载荷先写前缀再报错（盘上留下半截行）", ROW,
     '        blob = bytes(payload)\n'
     '        if len(blob) > MAX_PAYLOAD:\n'
     '            raise ValueError(\n'
     '                f"一行 {len(blob)} 字节，超过上限 {MAX_PAYLOAD}（拒绝写入，"\n'
     '                f"不截断——被悄悄砍短的正文比写入失败难查得多）")\n'
     '\n'
     '        self._fh.seek(0, os.SEEK_END)',
     '        blob = bytes(payload)\n'
     '        self._fh.seek(0, os.SEEK_END)  # MUTR05\n'
     '        self._fh.write(_LEN.pack(len(blob)))  # MUTR05\n'
     '        if len(blob) > MAX_PAYLOAD:  # MUTR05\n'
     '            raise ValueError(\n'
     '                f"一行 {len(blob)} 字节，超过上限 {MAX_PAYLOAD}（拒绝写入，"\n'
     '                f"不截断——被悄悄砍短的正文比写入失败难查得多）")\n'
     '        self._fh.seek(0, os.SEEK_END)',
     "MUTR05", "sentidb.storage.row_segment", [T_OVERLIMIT]),

    ("R06 `append` 不校验载荷类型（bytes(5) 静默写出一行 5 个零字节）", ROW,
     _APPEND_TYPE_CHECK,
     '        blob = bytes(payload)  # MUTR06',
     "MUTR06", "sentidb.storage.row_segment", [T_PARTIAL]),

    ("R07 行号不单判 `None`/`bool`（tombstone(True) 静默删掉第 1 行）", ROW,
     _ROWID_CHECKS,
     '    if not isinstance(row_id, int):  # MUTR07',
     "MUTR07", "sentidb.storage.row_segment", [T_ROWID]),

    ("R08 行号不查越界（错误信息退化成 list index out of range）", ROW,
     _ROWID_RANGE,
     '    if False:  # MUTR08\n' + _ROWID_RANGE.split("\n")[1],
     "MUTR08", "sentidb.storage.row_segment", [T_ROWID]),

    ("R09 `read` 不看墓碑（删掉的行照读）", ROW,
     _TOMBSTONE_BRANCH,
     '        if False:  # MUTR09\n            return None',
     "MUTR09", "sentidb.storage.row_segment", [T_TOMBSTONE]),

    ("R10 墓碑行读成 b\"\"（删掉的行与空行分不开）", ROW,
     _TOMBSTONE_BRANCH,
     '        if row in self._tombstones:\n            return b""  # MUTR10',
     "MUTR10", "sentidb.storage.row_segment", [T_TOMBSTONE]),

    ("R11 `live` 不减墓碑数（删了行还说都活着）", ROW,
     "        return len(self._offsets) - len(self._tombstones)",
     "        return len(self._offsets)  # MUTR11",
     "MUTR11", "sentidb.storage.row_segment", [T_TOMBSTONE]),

    ("R12 `create=True` 静默清空一个非空的段文件", ROW,
     '            if self.path.is_file() and self.path.stat().st_size > 0:\n'
     '                raise ValueError(\n'
     '                    f"create=True 却给了一个非空的段文件：{self.path}"\n'
     '                    f"（{self.path.stat().st_size} 字节）。行段的 create 是『从空开始』，"\n'
     '                    f"静默清空会把已经提交过的行删掉——要重建请先自己删掉文件")\n'
     '            self.path.parent.mkdir(parents=True, exist_ok=True)',
     '            self.path.parent.mkdir(parents=True, exist_ok=True)  # MUTR12',
     "MUTR12", "sentidb.storage.row_segment", [T_CREATE]),

    ("R13 缺 `create` 时静默建一个空段（拼错路径不再报错）", ROW,
     '        elif self.path.is_file():\n'
     '            self._fh = open(self.path, "r+b", buffering=0)\n'
     '        else:',
     '        elif True:  # MUTR13\n'
     '            self._fh = open(self.path, "a+b", buffering=0)\n'
     '        else:',
     "MUTR13", "sentidb.storage.row_segment", [T_MISSING]),

    ("R14 `_scan` 不校验前缀完整性（2 个字节补齐成 0，静默当成 0 长度行）", ROW,
     _SCAN_PREFIX_CHECK,
     '            prefix = self._read_at(pos, _LEN.size).ljust(_LEN.size, b"\\x00")  # MUTR14\n'
     '            if False:  # MUTR14',
     "MUTR14", "sentidb.storage.row_segment", [T_SHORT_PREFIX]),

    ("R15 `append` 返回字节偏移而不是行号（接口契约破了）", ROW,
     "        return len(self._offsets) - 1        # row_id",
     "        return offset  # MUTR15",
     "MUTR15", "sentidb.storage.row_segment", [T_EXTREMES, T_LONG]),

    ("R16 `offset_of` 直接返回行号（把内存索引当事实来源）", ROW,
     "        row = _row_id_of(row_id, \"取偏移\", len(self._offsets))\n"
     "        return self._offsets[row]",
     "        _row_id_of(row_id, \"取偏移\", len(self._offsets))  # MUTR16\n"
     "        return row_id",
     "MUTR16", "sentidb.storage.row_segment", [T_LONG, T_TOMBSTONE]),
]

# 反向 canary：只加一句注释，行为一个字节都不变 ⇒ **必须存活**。
REVERSE = [
    ("RC01 反向 canary：`_scan` 里加一句纯注释", ROW,
     "        self._offsets.clear()\n"
     "        size = os.fstat(self._fh.fileno()).st_size",
     "        self._offsets.clear()\n"
     "        # 反向 canary RC01：这句话不改变任何行为\n"
     "        size = os.fstat(self._fh.fileno()).st_size",
     "RC01", "sentidb.storage.row_segment", [T_TRUNC, T_EXTREMES]),

    ("RC02 反向 canary：`read` 里加一句纯注释", ROW,
     "        if row in self._tombstones:\n"
     "            return None",
     "        # 反向 canary RC02：这句话不改变任何行为\n"
     "        if row in self._tombstones:\n"
     "            return None",
     "RC02", "sentidb.storage.row_segment", [T_TOMBSTONE]),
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
    """pytest 的 FAILED 行 → 节点 id（去掉后面那段 ` - AssertionError: …`）。

    **这里不能写一个像路径的例子**（第一版写了"`FAILED tests/…::…`"那种字面量，
    于是 `scripts/check_doc_references.py` 把它当成一处悬空引用，全量复核里
    `test_doc_references.py` 直接红）。所以这里只用文字描述格式。
    """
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
