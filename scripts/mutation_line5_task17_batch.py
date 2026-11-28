"""Task 17 的变异测量（G66 / G75 的纪律：先证明变异体真的被加载，存活的再用全量复核）。

做法与 `mutation_line5_task20_seal.py` / `mutation_line5_task19_textless.py` 同源
（G66 第 ③ 条：**在工作区里原地改、跑、改回**）。每条变异体带唯一标记（`MUTnn`），
改完先确认**加载到的源码里真有这个标记**、且来自工作区那份 `src/`——没有这一步，
"全杀"可能量的是没改过的代码。

`--check` 只核锚点、不动任何字节（**先过一道闸**：被改的文件必须在 git 里干净）。

## 这一份治的是什么

Task 17 把"每条一次提交"改成"一批一次提交"（spec §4.6.1），并把两个缓存的失效时机
改成"只在提交点动"（spec §4.6.2）。于是**三张增量表**（`_pending_node_keys` /
`_pending_vector_rows` / `_pending_row_ids`）成了正确性的必要条件——它们不是优化。
变异体对着**五件事**来（计划 Step 5 列的那五条，一条不少）：

* **增量表查了但不合并**：M01（`_node_for` 不先查增量 ⇒ 同一身份两个节点号）；
* **缓存永不失效**：M04（提交点换了也不丢缓存）；
* **回滚不清增量**：M08（`_forget_read_caches` 不清节点增量）；
* **`put_many` 逐个提交**：M05（每项 `_commit_atomically()` 一次）；
* **`put_many` 失败时不回滚**：M06（异常照抛，但一个字节都不截）。

另外五条钉的是同一批代码的其它面：

* M02 / M03：向量与**行**那两个投影上的同一个洞（增量对读侧不可见 ⇒ 两行活行）；
* M07：把 Task 17 **删掉的那两行**（追加就清缓存）放回去——它就是被判据 1 量出来的
  那个 `O(E×N)`，所以它必须死在**读数**上，不是死在"看起来慢"上；
* M09：批的形状校验不验钩子拼写（拼错的钩子会**静默地什么都不炸**）；
* M10：读侧不按提交点切（读整个文件 ⇒ 缓存含本批未提交的行 ⇒ 行号错位一格）。

反向 canary 两条（纯注释）必须**存活**。

## 一条口径（Task 19 实测，别混）

**锚点是源码文本的快照**：改到被它引到的行，锚点就失效——而失效的表现是
**`CANARY-FAILED`（骨架错误）**，**不是"变异存活"**。两者混起来会得出正好相反的结论
（G118 的 M04 就是这么一次）。同理：**夹具里出错（`2 errors`）不算骨架错误**，
只有 `no tests ran` / `ERROR collecting` 才算。

用法：

    python scripts/mutation_line5_task17_batch.py            # 跑全部
    python scripts/mutation_line5_task17_batch.py M01 M05    # 只跑这两条
    python scripts/mutation_line5_task17_batch.py --check    # 只核锚点，不改任何字节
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
LD = "src/sentidb/relational/loader.py"

T_NEW = "tests/test_batch_commit.py"
T_NODES = f"{T_NEW}::test_a_batch_allocates_one_node_number_per_identity"
T_TWICE = (f"{T_NEW}::"
           f"test_a_second_write_of_one_identity_in_a_batch_keeps_exactly_one_live_row_and_vector")
T_THREE = f"{T_NEW}::test_one_identity_written_twice_with_an_edge_in_the_same_batch"
T_VISIBLE = f"{T_NEW}::test_a_committed_batch_is_visible_to_the_next_one"
T_ROLLBACK = f"{T_NEW}::test_a_rolled_back_batch_leaves_no_node_numbers_visible"
T_ONE_COMMIT = (f"{T_NEW}::"
                f"test_a_batch_of_entities_and_edges_replaces_the_commit_point_exactly_once")
T_COUNTER = f"{T_NEW}::test_the_commit_counter_would_see_a_one_by_one_writer"
T_FAIL_MID = f"{T_NEW}::test_a_bad_operation_in_the_middle_of_a_batch_leaves_none_of_them"
T_FAIL_ROW = f"{T_NEW}::test_a_batch_failing_after_a_row_is_written_leaves_none_of_them"
T_SHAPE = f"{T_NEW}::test_a_batch_whose_shape_is_wrong_writes_nothing"
T_READER = f"{T_NEW}::test_the_reader_only_sees_the_commit_point"
T_LOADER = f"{T_NEW}::test_the_production_loader_replaces_the_commit_point_twice"
T_NODE_READS = f"{T_NEW}::test_the_node_map_is_read_a_constant_number_of_times_per_batch"
T_VEC_READS = (f"{T_NEW}::"
               f"test_the_vector_id_table_is_read_a_constant_number_of_times_per_batch")

# 锚点：**逐字**从源文件里抄下来的（脚本开工前会核每条恰好出现一次）
_MM_DELTA_LOOKUP = ("        existing = self._pending_node_keys.get(key)\n"
                    "        if existing is None:\n"
                    "            existing = self.node_of(key)\n")
# M02 的锚点：**整个** `vector_live_rows()` 的函数体（2026-10-02 B1 之后）。
#
# 为什么不能只覆盖"增量那一段"：B1 给这个函数加了缓存，开头多了
# `if self._vector_live is not None: return ...` ⇒ 缓存命中时增量那段**根本到不了** ✗
# ⇒ 变异体成了"没生效"，表现为 SURVIVED（看起来像"测试抓不住" ✗）。
# 所以锚点覆盖整个函数体，替换写成"**无缓存 + 无增量**"（= B1 之前的行为 ✓）——
# 语义仍然是"**向量增量对读侧不可见**" ✓，正是 M02 要测的那件事 ✓。
_MM_VECTOR_PENDING = ("        if self._vector_live is not None:\n"
                      "            return self._vector_live\n"
                      "        dead = self._committed_vector_dead() | set(self._pending_dead)\n"
                      "        out: dict = {}\n"
                      "        for row, key in enumerate(self._committed_vector_ids()):\n"
                      "            if row not in dead:\n"
                      "                out[key] = row\n"
                      "        for key, row in self._pending_vector_rows:\n"
                      "            if row not in dead:\n"
                      "                out[key] = row\n"
                      "        self._vector_live = out\n"
                      "        return out\n")
_MM_ROW_PENDING = ("        return idx.get(_idx_key(key.src_id, key)) "
                   "+ list(self._pending_row_ids.get(key, ()))\n")
# M04 的锚点：提交点换掉那一段——**含**紧随其后的 `_restore_read_caches_after_commit()`。
#
# 为什么一路锚到 restore 那一句（而不是只锚 `self._pending_nodes = None` 到
# `self._forget_read_caches()`）：B1 之后提交点换掉这件事变成了**两句**——先
# `_forget_read_caches()` 把缓存整份丢掉，再 `_restore_read_caches_after_commit()` 按本笔的
# 增量把那四份 `append` 回去。只删前一句的话，后一句会把本笔的行**再追加一遍**到**没被丢过**
# 的缓存上 ⇒ 量到的是「同一行进了两次」（行号错位），不是「缓存永不失效」✗。锚点覆盖两句 ⇒
# 变异体把「丢」与「补」一起拿掉，四份缓存停在**上一批**的状态 ✓（正是 M04 要测的那件事）。
_MM_COMMIT_FORGET = (
    "        self._pending_nodes = None\n"
    "        # **提交点换了 ⇒ 除了那四份，其余读缓存与增量表整份丢**（`AS OF` 视图 / 段句柄 / `_stats` /\n"
    "        # 两份版本账 / `_commits` / `_shape_ok` / 死行表）。**顺序**：必须在 `self._committed = committed`\n"
    "        # 之后——否则缓存的「已提交」口径会对上一个**旧**提交点。\n"
    "        self._forget_read_caches()\n"
    "        # 四份可增量维护的缓存紧接着按本笔的增量装回去（`list.append` / `dict[k]=v`）。上面那一句\n"
    "        # 同时就是**退化路径**：回滚、外部变更、提交号不连号或判不了时，这里什么都不做，下一次读\n"
    "        # 从盘上整份重建（`_read_caches_can_patch()` 逐条判）。\n"
    "        self._restore_read_caches_after_commit(previous, kept, added_vectors, added_nodes)\n")
_MM_APPEND_TAIL = ("        self._note(name)\n"
                   "\n"
                   "    def _forget_read_caches(self) -> None:\n")
_MM_FORGET_NODES = ("        self._pending_node_keys.clear()\n"
                    "        self._pending_vector_rows.clear()\n")
_MM_BATCH_COMMIT = ("                ids.append(row_id)\n"
                    "                works.append((op.key, row_id, old_rows, handles))\n"
                    "            self._before_commit(False)\n"
                    "            self._commit_atomically()\n")
# M06 的锚点：批那一段的「唯一提交点 + 失败回滚」。
#
# 为什么带上前后的注释与 `_after_flip(_pause_after_flip)`：`self._before_commit(False)` +
# `self._commit_atomically()` 这两行在 `put_row()` 里也有一份**逐字相同**的（`put_many` 与
# `put_row` 同一个写函数、同一个提交点口径）⇒ 只锚那两行会命中 2 次。`_after_flip(...)` 之后
# 那句「按操作的顺序」只出现在批里 ⇒ 整段唯一 ✓。
_MM_BATCH_ROLLBACK = ("            self._before_commit(False)\n"
                      "            self._commit_atomically()\n"
                      "        except BaseException:\n"
                      "            self._rollback()\n"
                      "            raise\n"
                      "        # **提交点已翻、派生结构还没动**"
                      "——`_pause_after_flip` 停在这唯一的一格。\n"
                      "        self._after_flip(_pause_after_flip)\n"
                      "        # **提交之后**才动派生结构，且**按操作的顺序**"
                      "（见 `_apply_row_work`）。\n")
_MM_HOOK_CHECK = ("            self._check_write_hooks(op.fail_after, stages, "
                  "False, False, _pause_after_flip)\n")
_MM_COMMITTED_READ = ("        want = self._committed.lengths.get(path.name, 0)\n"
                      "        with open(path, \"rb\") as handle:\n"
                      "            blob = handle.read(want)\n")
_MM_PUT_MANY_DEF = ("    def put_many(self, operations, *, _pause_after_flip: bool = False)"
                    " -> list[int]:\n")
_LD_ENTITY_BATCH = "    store.put_many(entities)\n"

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("M01 增量表查了但不合并（`_node_for` 不先查增量 ⇒ 同一身份两个节点号）", MM,
     _MM_DELTA_LOOKUP,
     "        existing = self.node_of(key)  # MUT01\n",
     "MUT01", "sentidb.multimodel", [T_NODES, T_THREE]),

    ("M02 向量增量对读侧不可见（`vector_live_rows` 不含本批）", MM,
     _MM_VECTOR_PENDING,
     "        dead = self._committed_vector_dead() | set(self._pending_dead)\n"
     "        out: dict = {}\n"
     "        for row, key in enumerate(self._committed_vector_ids()):\n"
     "            if row not in dead:\n"
     "                out[key] = row\n"
     "        return out  # MUT02\n",
     "MUT02", "sentidb.multimodel", [T_TWICE]),

    ("M03 行增量不可见（`_row_ids_of` 不补本批的行）", MM,
     _MM_ROW_PENDING,
     "        return idx.get(_idx_key(key.src_id, key))  # MUT03\n",
     "MUT03", "sentidb.multimodel", [T_TWICE, T_THREE]),

    ("M04 缓存永不失效（提交点换了也不丢缓存）", MM,
     _MM_COMMIT_FORGET,
     "        self._pending_nodes = None\n"
     "        # MUT04：提交点换了却**不丢缓存**、也不按增量补——就是\"永不失效\"的实现。\n"
     "        self._pending_node_keys.clear()\n"
     "        self._pending_vector_rows.clear()\n"
     "        self._pending_row_ids.clear()\n",
     "MUT04", "sentidb.multimodel", [T_VISIBLE, T_NODES]),

    ("M05 `put_many` 逐个提交（每项 `_commit_atomically()` 一次）", MM,
     _MM_BATCH_COMMIT,
     "                ids.append(row_id)\n"
     "                works.append((op.key, row_id, old_rows, handles))\n"
     "                self._commit_atomically()  # MUT05：每项提交一次\n"
     "            self._before_commit(False)\n"
     "            self._commit_atomically()\n",
     "MUT05", "sentidb.multimodel", [T_ONE_COMMIT, T_LOADER, T_COUNTER]),

    ("M06 `put_many` 失败时不回滚（异常照抛，一个字节都不截）", MM,
     _MM_BATCH_ROLLBACK,
     "            self._before_commit(False)\n"
     "            self._commit_atomically()\n"
     "        except BaseException:\n"
     "            raise  # MUT06：失败**不回滚**\n"
     "        # **提交点已翻、派生结构还没动**——`_pause_after_flip` 停在这唯一的一格。\n"
     "        self._after_flip(_pause_after_flip)\n"
     "        # **提交之后**才动派生结构，且**按操作的顺序**（见 `_apply_row_work`）。\n",
     "MUT06", "sentidb.multimodel", [T_FAIL_MID, T_FAIL_ROW]),

    ("M07 追加时又清缓存（把 Task 17 删掉的那两行放回去 ⇒ `O(E×N)` 回来）", MM,
     _MM_APPEND_TAIL,
     "        self._note(name)\n"
     "        if name == VECTOR_IDS:      # MUT07：Task 17 删掉的那两行\n"
     "            self._vector_ids = None\n"
     "        if name == NODE_FILE:\n"
     "            self._nodes = None\n"
     "\n"
     "    def _forget_read_caches(self) -> None:\n",
     "MUT07", "sentidb.multimodel", [T_NODE_READS, T_VEC_READS]),

    ("M08 提交/回滚不清节点增量（那个号在回滚之后还看得见）", MM,
     _MM_FORGET_NODES,
     "        self._pending_vector_rows.clear()  # MUT08：节点增量**不清**\n",
     "MUT08", "sentidb.multimodel", [T_ROLLBACK, T_NODES]),

    ("M09 批的形状校验不验钩子拼写（拼错的钩子静默地什么都不炸）", MM,
     _MM_HOOK_CHECK,
     "            pass  # MUT09：钩子拼写不验\n",
     "MUT09", "sentidb.multimodel", [T_SHAPE]),

    ("M10 读侧不按提交点切（读整个文件 ⇒ 缓存含本批未提交的行）", MM,
     _MM_COMMITTED_READ,
     "        with open(path, \"rb\") as handle:      # MUT10：读整个文件\n"
     "            blob = handle.read()\n",
     "MUT10", "sentidb.multimodel", [T_READER]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它们必须活下来
REVERSE = [
    ("R01 空变异（multimodel 只加注释）", MM,
     _MM_PUT_MANY_DEF,
     "    # MUTR01 反向 canary：这一行什么都不改\n" + _MM_PUT_MANY_DEF,
     "MUTR01", "sentidb.multimodel", [T_NEW]),

    ("R02 空变异（loader 只加注释）", LD,
     _LD_ENTITY_BATCH,
     "    # MUTR02 反向 canary：这一行什么都不改\n" + _LD_ENTITY_BATCH,
     "MUTR02", "sentidb.relational.loader", [T_NEW]),
]

ALL = MUTANTS + REVERSE


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——于是**写回去的只有锚点那几个字节不同**。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    """pytest 真的跑到用例了吗（**收集期**出错不许被当成 DEAD）。

    口径（Task 19 实测）：**夹具里出错（`2 errors`）不算骨架错误**，
    只有 `no tests ran` / `ERROR collecting` 才算。
    """
    if "no tests ran" in stdout or "ERROR collecting" in stdout:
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


def _canary(relative, module, marker):
    """G66 的读数：**加载到的源码真的带着这处变异**，而且来自工作区。

    被变异的是 `src/` 下的模块，所以真的 import 它、从 `inspect.getsource` 里找标记，
    并打印 `sentidb.__file__`（必须是工作区那份）。
    """
    absolute = os.path.join(ROOT, relative)
    if module is None:
        text = _read(absolute)
        return marker in text, f"{relative}: marker={'yes' if marker in text else 'NO'}"
    code = (
        "import inspect\n"
        f"import {module} as mod\n"
        f"assert {marker!r} in inspect.getsource(mod), 'MUTANT NOT LOADED'\n"
        "import sentidb\n"
        "print(sentidb.__file__)\n"
    )
    done = _run([PY, "-c", code], timeout=120)
    return done.returncode == 0 and os.path.join("src", "sentidb") in done.stdout, \
        done.stdout + done.stderr


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":           # 只核锚点（不动任何字节）
        for item in ALL:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 and not gate_problems(name, old, new) else 'BAD'} {name}: "
                  f"锚点 {count} 次、变异{'有' if not gate_problems(name, old, new) else '**没有**'}改动")
        # **闸门必须会失败**（2026-10-01）：锚点过期/歧义、或变异等于原文（等价变异），
        # 一律非零退出。原先这里只打印不失败 —— 一个不会失败的闸门等于没有闸门。
        problems = [it[0] for it in ALL
                    if _read(os.path.join(ROOT, it[1])).replace("\r\n", "\n").count(it[2]) != 1
                    or it[3] == it[2]
                    or gate_problems(it[0], it[2], it[3])]
        if problems:
            print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
            raise SystemExit(1)
        return

    files = sorted({item[1] for item in ALL})
    wanted = sys.argv[1:]
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    selected = [item for item in ALL
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    # 预检：所有锚点都必须**恰好出现一次**——在动任何一个字节之前先全查一遍
    # （否则跑到一半才发现锚点写歪，会留下一个"部分测量"的结果表）
    for item in selected:
        name, relative, old, _new, _marker, _module, _tests = item
        text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
        assert text.count(old) == 1, f"{name}: 锚点在 {relative} 里出现 {text.count(old)} 次"

    results = []
    for item in selected:
        name, relative, _old, _new, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded, detail = _canary(relative, module, marker)
            if not loaded:
                results.append((name, "CANARY-FAILED", detail))
                print(f"[CANARY-FAILED] {name}\n{detail}")
                continue
            target = _run([PY, "-m", "pytest", "-q", *tests])
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR", target.stdout[-500:]))
                print(f"[HARNESS-ERROR] {name}\n{target.stdout[-800:]}")
                continue
            killed = target.returncode != 0
            scope = "目标用例"
            tail = target.stdout
            if not killed:
                # G75：目标用例没杀 ⇒ 用**全量**再确认一次（免得把"杀它的用例在别的文件"
                # 误报成存活）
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
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} ({scope}) {detail.strip()}")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    dead = sum(1 for item in results if item[1] == "DEAD")
    print(f"\n杀掉 {dead} / {len(results)}（其中两条反向 canary 必须存活）")

    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem


if __name__ == "__main__":
    main()
