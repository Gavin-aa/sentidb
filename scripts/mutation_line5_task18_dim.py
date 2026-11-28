"""Task 18 的变异测量（G66 / G75 的纪律：先证明变异体真的被加载，存活的再用全量复核）。

做法与 `mutation_task15.py` 逐字同源（G66 给的第 ③ 条办法：**在工作区里原地改、跑、改回**）。
每条变异体带一个唯一标记（`MUTnn`），改完先在一个子进程里 import 目标模块、从
`inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`（必须是工作区那份
`src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码。

Task 18 治的是**"hash 的维度被两处各定了一次"**：库按 `loader` 的默认建（128），
CLI 按 `cli.HASH_DIM` 建（512）。所以这里的变异体分四类：

* **维度从哪儿来**（M01 恒按 `HASH_DIM` / M02 读成常量 128 / M04 只读内存里那一次事务）
  ——它们都该被**参数化两个维度**的那条用例杀掉：128 那一半杀"恒按 512"，
  512 那一半杀"读成常量 128"。**只测一个维度的话，前一半的变异体是恒真的**；
* **模型名那道闸**（M08 打开时不传模型、事后赋值）——它必须被既有用例
  `test_mm_hybrid_refuses_the_wrong_model` 杀掉（Task 18 正文那条 ⚠️）；
* **bge 那一格**（M03 干脆不报错 / M06 条件写反）——判据 2；
* **话术类**（M07 那句错里只剩一个数）——"两个数都要在句子里"是判据 2 的全部内容，
  少一个数就是少一半，所以这一类**必须有用例守**。

**存活的必须用全量再复核一次**（G75：目标用例分不出来不等于不可观测）。反向 canary
（只加一句注释的"空变异"，`cli.py` 与 `multimodel.py` 各一条）必须**活下来**。

用法：`python scripts/mutation_line5_task18_dim.py [前缀 …]`（不给前缀就跑全部；
`--check` 只核锚点、**不动任何字节**——它自带一道闸：被改的源文件必须在 git 里干净）。
跑完自动还原；跑之前要求被改的源文件相对 `HEAD` 是干净的（`git diff --quiet HEAD`：staged 改动也看得见），跑完再核对一次。

⚠️ **另一个执行者在改 `multimodel.py` 的提交/追加那一片**（Task 17）：M04 是唯一一条
改 `multimodel.py` 的变异体，所以它被排在**最前面**、也可以单独跑
（`python scripts/mutation_line5_task18_dim.py M04`），把那个文件的变异窗口压到一次。
脚本开工前会核这两个文件的 `git diff --quiet HEAD`（staged 改动也看得见），还原写在 `finally` 里。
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

CLI = "src/sentidb/cli.py"
MM = "src/sentidb/multimodel.py"

T_FACADE = "tests/test_mm_facade.py"
T_DIM = f"{T_FACADE}::test_mm_hybrid_queries_a_library_of_any_hash_dim"
T_BGE = f"{T_FACADE}::test_the_bge_path_says_both_numbers_when_the_dim_does_not_match"
T_WRONG = f"{T_FACADE}::test_mm_hybrid_refuses_the_wrong_model"
T_READER = f"{T_FACADE}::test_the_public_dim_reader_says_what_the_library_records"

# 四段锚点：**逐字**从源文件里抄下来的（脚本开工前会核每条恰好出现一次）
_HASH_BRANCH = ('    if kind == "hash":\n'
                '        return _embedding_class(kind)('
                'dim=HASH_DIM if library_dim is None else library_dim)')
# T-d 把探维那一趟并进了 `_open_mm_store`（唯一库打开入口）：锚点跟着那一次搬家。
_READ_DIM = "        library_dim = probe.vector_space_dim"
_DIM_GUARD = ('    model_dim = getattr(model, "dim", None)\n'
              '    if library_dim is None or model_dim is None or model_dim == library_dim:\n'
              '        return')
_DIM_SENTENCE = '        f"这个库的向量空间是 {library_dim} 维，而 {who} 是 {model_dim} 维——"'
_SECOND_OPEN = ("    store = MultiModelStore(args.store, embedding=model)\n"
                 "    _instrument_writes(store)\n"
                 "    return store")
_PROPERTY_BODY = "        return self._current_dim()"

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    # —— 第一条改的是 `multimodel.py`（Task 17 也在改那个文件），所以排最前、可单独跑
    ("M04 公开只读口只读内存里那一次事务，不读提交点", MM,
     _PROPERTY_BODY,
     "        return self._pending_dim  # MUT04",
     "MUT04", "sentidb.multimodel", [T_READER, T_DIM]),

    ("M01 hash 恒按 cli.HASH_DIM 建（不问库）", CLI,
     _HASH_BRANCH,
     '    if kind == "hash":\n'
     '        return _embedding_class(kind)(dim=HASH_DIM)  # MUT01',
     "MUT01", "sentidb.cli", [T_DIM]),

    ("M02 库的维度读成常量 128", CLI,
     _READ_DIM,
     "        library_dim = 128  # MUT02",
     "MUT02", "sentidb.cli", [T_DIM]),

    ("M03 bge 那条不报错（维度检查整块拆掉）", CLI,
     _DIM_GUARD,
     "    return  # MUT03",
     "MUT03", "sentidb.cli", [T_BGE]),

    ("M06 维度条件写反（相符时报错、不符时放行）", CLI,
     _DIM_GUARD,
     '    model_dim = getattr(model, "dim", None)\n'
     '    if library_dim is None or model_dim is None or model_dim != library_dim:\n'
     '        return  # MUT06',
     "MUT06", "sentidb.cli", [T_BGE, T_DIM]),

    ("M07 那句错里只剩库的维度（模型的维度那个数没了）", CLI,
     _DIM_SENTENCE,
     '        f"这个库的向量空间是 {library_dim} 维，而 {who} 的维度不一样——"  # MUT07',
     "MUT07", "sentidb.cli", [T_BGE]),

    ("M08 打开时不传模型、事后赋值（绕过模型名那道闸）", CLI,
     _SECOND_OPEN,
     "    store = MultiModelStore(args.store)  # MUT08\n"
     "    store.embedding = model\n"
     "    return store",
     "MUT08", "sentidb.cli", [T_WRONG]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它们必须活下来
REVERSE = [
    ("R01 空变异（CLI 只加注释）", CLI,
     "def _open_mm_store(args: argparse.Namespace, *, recover: str = \"truncate\"):",
     "# MUTR01 反向 canary：这一行什么都不改\n"
     "def _open_mm_store(args: argparse.Namespace, *, recover: str = \"truncate\"):",
     "MUTR01", "sentidb.cli", [T_FACADE]),

    ("R02 空变异（multimodel.py 只加注释）", MM,
     "    def _current_dim(self) -> int | None:",
     "    # MUTR02 反向 canary：这一行什么都不改\n"
     "    def _current_dim(self) -> int | None:",
     "MUTR02", "sentidb.multimodel", [T_READER]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——于是**写回去的只有锚点那几个字节不同**。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    """pytest 真的跑到用例了吗（`no tests ran` / 收集期出错不许被当成 DEAD）。"""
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


def _canary(module, marker):
    """G66 的读数：加载到的模块**真的带着这处变异**，而且来自工作区的 `src`。"""
    code = (
        "import inspect\n"
        f"import {module} as mod\n"
        f"source = inspect.getsource(mod)\n"
        f"assert {marker!r} in source, 'MUTANT NOT LOADED'\n"
        "import sentidb\n"
        "print(sentidb.__file__)\n"
    )
    return _run([PY, "-c", code], timeout=120)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":           # 只核锚点（不动任何字节）
        for item in MUTANTS + REVERSE:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 and not gate_problems(name, old, new) else 'BAD'} {name}: "
                  f"锚点 {count} 次、变异{'有' if not gate_problems(name, old, new) else '**没有**'}改动")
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

    wanted = sys.argv[1:]
    #: `--check` 也要过那道闸：`files` 因此取**全部**变异体碰的文件，不是"这次选中的那几个"
    #: （否则 `--check` 一进来 `selected` 就是空的，闸门变成空转——§47.2 补这一条时的坑）。
    files = sorted({item[1] for item in MUTANTS + REVERSE})
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix)
                                     for prefix in wanted)]
    results = []
    # 预检：所有锚点都必须**恰好出现一次**——在动任何一个字节之前先全查一遍
    # （否则跑到一半才发现锚点写歪，会留下一个"部分测量"的结果表）
    for item in selected:
        name, relative, old, _new, _marker, _module, _tests = item
        text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
        assert text.count(old) == 1, f"{name}: 锚点在 {relative} 里出现 {text.count(old)} 次"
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
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} ({scope}) "
                  f"loaded={loaded.stdout.strip()}")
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
