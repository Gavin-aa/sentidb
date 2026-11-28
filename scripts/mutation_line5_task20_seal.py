"""Task 20 的变异测量（G66 / G75 的纪律：先证明变异体真的被加载，存活的再用全量复核）。

做法与 `mutation_line5_task19_textless.py` / `mutation_line5_task18_dim.py` 同源
（G66 第 ③ 条：**在工作区里原地改、跑、改回**）。每条变异体带唯一标记（`MUTnn`），
改完先确认**加载到的源码里真有这个标记**、且来自工作区那份 `src/`——没有这一步，
"全杀"可能量的是没改过的代码。

`--check` 只核锚点、不动任何字节（**先过一道闸**：被改的文件必须在 git 里干净）。

Task 20 治的是"**装载完成的库必须真的把派生邻接建出来**"（spec §5.3.2），
所以变异体对着**四件事**来：

* **开关的两半**：M01（`if seal:` 恒假）/ M02（默认改成 `True`）——一半让"装载完成
  没有派生邻接"，另一半让"未封存的库不能加边"（分阶段装载当场撞墙）；
* **封谁**：M03（照 `EDGE_KINDS` 全体封）/ M05（`edge_relations()` 不筛"盘上有边段"）
  ——两条都会给**还没有边**的关系建出空边段 + 空 CSR（装载器发明库里没有的东西）；
* **封存的约束力与读数**：M06（`seal()` 不置 `_sealed` ⇒ 封了还能加边）/
  M09（`seal()` 只报出边条目 ⇒ 条目数是一半）/ M07（**读路径顺手把 CSR 建出来**——
  这会让"退回扫边段"这个读数恒真）/ M08（`graph_gaps` 去掉"未封存不是缺口"那句）/
  M04（`seal_entries` 报关系数而不是条目数）；
* **生产路径**：M10（迁移脚本的 `seal=True` 去掉）/ M11（`main()` 绕开 `migrate_into`
  另写一处装载）/ M12（演示脚本的 `seal=True` 去掉）。

用法：

    python scripts/mutation_line5_task20_seal.py            # 跑全部
    python scripts/mutation_line5_task20_seal.py M01 M07    # 只跑这两条
    python scripts/mutation_line5_task20_seal.py --check    # 只核锚点，不改任何字节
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

LD = "src/sentidb/relational/loader.py"
MM = "src/sentidb/multimodel.py"
GS = "src/sentidb/storage/graph_segment.py"
MIG = "scripts/migrate_line5_task14.py"
DEMO = "scripts/make_mm_demo.py"

T_NEW = "tests/test_loader_seal.py"
T_SWITCH = f"{T_NEW}::test_the_seal_switch_defaults_to_leaving_the_library_unsealed"
T_SEAL = f"{T_NEW}::test_seal_true_builds_both_derived_adjacencies"
T_ROW = f"{T_NEW}::test_the_two_derived_adjacencies_match_the_edge_segment_row_by_row"
T_EDGES = f"{T_NEW}::test_an_unsealed_library_still_takes_edges_and_a_sealed_one_refuses"
T_COUNTERS = f"{T_NEW}::test_sealing_moves_the_query_off_the_scan_path_without_any_timing"
T_BOUNDARY = f"{T_NEW}::test_sealing_only_touches_relations_which_already_have_an_edge_segment"
T_EDGELESS = f"{T_NEW}::test_sealing_an_edgeless_load_invents_no_edge_segment"
T_VERIFY = f"{T_NEW}::test_sealing_does_not_change_what_verify_reports"
T_MIGRATE = f"{T_NEW}::test_the_migration_script_seals_the_library_it_fills"
T_TEXT = f"{T_NEW}::test_the_migration_script_has_exactly_one_load_call_and_main_uses_it"
T_DEMO = f"{T_NEW}::test_the_demo_script_builds_a_sealed_library_end_to_end"

# 锚点：**逐字**从源文件里抄下来的（脚本开工前会核每条恰好出现一次）
_LD_SWITCH = ("    seal_entries = 0\n"
              "    if seal:\n"
              "        for relation in store.edge_relations():\n"
              "            seal_entries += store.seal_graph(relation)\n")
_LD_SIGNATURE = "                        seal: bool = False) -> dict[str, int]:"
_LD_LOOP = "        for relation in store.edge_relations():\n"
_LD_COUNT = '    counts["seal_entries"] = seal_entries\n'
_MM_EDGE_RELATIONS = ("        return tuple(sorted(relation for relation in EDGE_KINDS\n"
                      "                            if self._edge_segment(relation, create=False) "
                      "is not None))\n")
_MM_UNSEALED_OK = ("    if not segment.sealed:\n"
                   "        # 还没封存：CSR 本来就该没有，这不是缺口。\n"
                   "        return ()\n")
_GS_SEAL = ("        written = self.rebuild_csr()\n"
            "        self._sealed = True\n"
            "        return written\n")
_GS_READ = ("        if not path.is_file():\n"
            "            return None\n")
_MIG_CALL = ("    return loader.load_all_multimodel(store, raw_dir, seal=True)\n")
_MIG_MAIN = "        counts = migrate_into(store, RAW)\n"
_DEMO_CALL = "        counts = loader.load_all_multimodel(store, raw, seal=True)\n"

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("M01 装载完成不再封存（`if seal:` 恒假）", LD,
     _LD_SWITCH,
     "    seal_entries = 0\n"
     "    if False:  # MUT01\n"
     "        for relation in store.edge_relations():\n"
     "            seal_entries += store.seal_graph(relation)\n",
     "MUT01", "sentidb.relational.loader", [T_SEAL, T_ROW]),

    ("M02 `seal` 默认改成 True（分阶段装载当场撞墙）", LD,
     _LD_SIGNATURE,
     "                        seal: bool = True) -> dict[str, int]:  # MUT02",
     "MUT02", "sentidb.relational.loader", [T_SWITCH, T_EDGES]),

    ("M03 封存照 `EDGE_KINDS` 转一圈（给没有边的关系也建空段）", LD,
     _LD_LOOP,
     '        for relation in ("follow", "likes"):  # MUT03\n',
     "MUT03", "sentidb.relational.loader", [T_EDGELESS, T_BOUNDARY]),

    ("M04 `seal_entries` 报关系数而不是条目数（假读数）", LD,
     _LD_COUNT,
     '    counts["seal_entries"] = len(store.edge_relations())  # MUT04\n',
     "MUT04", "sentidb.relational.loader", [T_SEAL, T_MIGRATE]),

    ("M05 `edge_relations()` 不筛『盘上有边段』", MM,
     _MM_EDGE_RELATIONS,
     "        return tuple(sorted(EDGE_KINDS))  # MUT05\n",
     "MUT05", "sentidb.multimodel", [T_EDGELESS, T_BOUNDARY]),

    ("M06 `seal()` 不置 `_sealed`（封了还能接着加边）", GS,
     _GS_SEAL,
     "        written = self.rebuild_csr()\n"
     "        return written  # MUT06\n",
     "MUT06", "sentidb.storage.graph_segment", [T_EDGES, T_VERIFY]),

    ("M07 读路径顺手把 CSR 建出来（`csr_fallbacks` 那个读数变成恒真）", GS,
     _GS_READ,
     "        if not path.is_file():\n"
     "            self.rebuild_csr()  # MUT07\n",
     "MUT07", "sentidb.storage.graph_segment", [T_COUNTERS, T_SWITCH]),

    ("M08 `graph_gaps` 把『未封存』报成缺口（裁定第一句被做掉）", MM,
     _MM_UNSEALED_OK,
     "    if False:  # MUT08\n"
     "        # 还没封存：CSR 本来就该没有，这不是缺口。\n"
     "        return ()\n",
     "MUT08", "sentidb.multimodel", [T_SWITCH, T_VERIFY]),

    ("M09 `seal()` 只报出边的条目数（出 + 入少一半）", GS,
     "        return out.n_entries + into.n_entries\n",
     "        return out.n_entries  # MUT09\n",
     "MUT09", "sentidb.storage.graph_segment", [T_SEAL, T_MIGRATE]),

    ("M10 迁移脚本的 `seal=True` 去掉（生产路径不封存）", MIG,
     _MIG_CALL,
     "    return loader.load_all_multimodel(store, raw_dir)  # MUT10\n",
     "MUT10", None, [T_MIGRATE]),

    ("M11 `main()` 绕开 `migrate_into` 另写一处装载", MIG,
     _MIG_MAIN,
     "        counts = loader.load_all_multimodel(store, RAW)  # MUT11\n",
     "MUT11", None, [T_TEXT, T_MIGRATE]),

    ("M12 演示脚本的 `seal=True` 去掉（README 那个库与真库不同形）", DEMO,
     _DEMO_CALL,
     "        counts = loader.load_all_multimodel(store, raw)  # MUT12\n",
     "MUT12", None, [T_DEMO]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它们必须活下来
REVERSE = [
    ("R01 空变异（loader 只加注释）", LD,
     "def load_all_multimodel(store, raw_dir: Path, *, embedding=None,",
     "# MUTR01 反向 canary：这一行什么都不改\n"
     "def load_all_multimodel(store, raw_dir: Path, *, embedding=None,",
     "MUTR01", "sentidb.relational.loader", [T_NEW]),

    ("R02 空变异（multimodel 只加注释）", MM,
     "def graph_gaps(segment, *, label: str | None = None) -> tuple[str, ...]:",
     "# MUTR02 反向 canary：这一行什么都不改\n"
     "def graph_gaps(segment, *, label: str | None = None) -> tuple[str, ...]:",
     "MUTR02", "sentidb.multimodel", [T_VERIFY]),
]

ALL = MUTANTS + REVERSE


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——于是**写回去的只有锚点那几个字节不同**。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    """pytest 真的跑到用例了吗（**收集期**出错不许被当成 DEAD）。"""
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

    被变异的是 `src/` 下的模块时，就真的 import 它、从 `inspect.getsource` 里找标记，
    并打印 `sentidb.__file__`（必须是工作区那份）。被变异的是 `scripts/` 下的脚本时，
    `importlib` 加载的就是**那个文件本身**，所以核对文件文本等价于核对加载到的源码
    （而且更便宜——那几个脚本 import 时会构造 `HashingEmbedding`）。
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
