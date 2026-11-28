"""p8 出处用例的信封变异测量：证明"换成实测并集"之后那两条用例仍然咬得住。

背景（`tests/test_optimizer_cost.py` 里 `P8_*_ENVELOPE_MS` 与两条用例的 docstring 有全部数字）：
收尾这一轮把 p8 §9 的两个探针在同一份库上重测了 8 轮、又重跑了两次整报告，发现
`score_ms / n_live` 的下界到了 4.824 µs/向量，而旧判据 `approx(中位读数, rel=0.40)` 的
下界是 `6.80 / 1.4 = 4.857`——**旧带子盖不住实测方差**（`|6.80 − 4.824| / 4.824 = 0.411`）。
处置是**重测并换成实测并集信封**（不是把 ±40% 改成 ±50%）。

这条脚本要回答的就是"换了之后还有没有判别力"：把 `PRE_SCAN_MS_PER_DOC` /
`PRE_MS_PER_VEC` 按"错一个数量级 / 错号 / 换一个常数 / 差 2 倍"逐个改坏，
看那两条出处用例红不红；再用**反向 canary**（只加注释的空变异）证明判据本身不是恒红。

## 两个已经骗过这个项目的坑（G66 / G75 / 上一次评审的 F-条目），这里各有一道闸

* **变异体根本没被加载**：每条变异体带唯一标记（`MUTP8xx`），改完先在子进程里
  `inspect.getsource` 目标模块确认标记在，并打印 `sentidb.__file__`——必须是工作区那份
  `src/sentidb/optimizer/cost.py`。canary 不过就记 `CANARY-FAILED`，**不**当成 DEAD。
* **目标列表写成裸字符串**：那样 `*tests` 会把字符串炸成一个个字符，
  `pytest -q t e s t s ...` ⇒ `no tests ran`（退出码非零）⇒ 看起来像"杀掉了"。
  `TARGETS` 是一个真正的 list，脚本还会检查 `_collected_ok()`：pytest 的输出里必须
  出现 `N passed/failed` 的汇总，否则记 `HARNESS-ERROR` 而不是 DEAD。

用法：`python scripts/mutation_p8_provenance.py [前缀 …]`（不给前缀就跑全部）。
跑之前被改的源文件必须是干净的，跑完自动还原并核对 `git diff --quiet`。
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
COST = "src/sentidb/optimizer/cost.py"
T_COST = "tests/test_optimizer_cost.py"

# **真正的 list**（不是字符串）：T_* 之间用逗号隔开，`*tests` 展开的是用例路径。
T_PROBES = f"{T_COST}::test_the_pre_path_constants_are_traceable_to_the_p8_probes"
T_KERNELS = f"{T_COST}::test_the_two_vector_kernels_are_priced_apart"

READ_LINE = "PRE_SCAN_MS_PER_DOC = 1.36e-3"
SCORE_LINE = "PRE_MS_PER_VEC = 6.80e-3"


def _red(line: str, marker: str) -> str:
    """给一行常数加标记（canary 靠它确认变异体真的被加载）。"""
    return f"{line}  # {marker}"


#: `(名字, [(旧, 新), …], 标记, 模块, [用例])`。旧串在文件里必须恰好出现一次。
MUTANTS = [
    ("P01 PRE_SCAN_MS_PER_DOC ← 0（把全库读折进每向量那一笔）", 
     [(READ_LINE, _red("PRE_SCAN_MS_PER_DOC = 0.0", "MUTP801"))],
     "MUTP801", "sentidb.optimizer.cost", [T_PROBES]),
    ("P02 PRE_SCAN_MS_PER_DOC ← 0.5e-3（约 0.37×）",
     [(READ_LINE, _red("PRE_SCAN_MS_PER_DOC = 0.5e-3", "MUTP802"))],
     "MUTP802", "sentidb.optimizer.cost", [T_PROBES]),
    ("P03 PRE_SCAN_MS_PER_DOC ← 3.0e-3（约 2.2×）",
     [(READ_LINE, _red("PRE_SCAN_MS_PER_DOC = 3.0e-3", "MUTP803"))],
     "MUTP803", "sentidb.optimizer.cost", [T_PROBES]),
    ("P04 PRE_SCAN_MS_PER_DOC ← −1.36e-3（错号）",
     [(READ_LINE, _red("PRE_SCAN_MS_PER_DOC = -1.36e-3", "MUTP804"))],
     "MUTP804", "sentidb.optimizer.cost", [T_PROBES]),
    ("P05 PRE_SCAN_MS_PER_DOC ← BRUTE_MS_PER_VEC（换成另一个**已定义**的常数）",
     [(READ_LINE, _red("PRE_SCAN_MS_PER_DOC = BRUTE_MS_PER_VEC", "MUTP805"))],
     "MUTP805", "sentidb.optimizer.cost", [T_PROBES]),

    ("P06 PRE_MS_PER_VEC ← 0",
     [(SCORE_LINE, _red("PRE_MS_PER_VEC = 0.0", "MUTP806"))],
     "MUTP806", "sentidb.optimizer.cost", [T_PROBES, T_KERNELS]),
    ("P07 PRE_MS_PER_VEC ← 2.5e-3（约 0.37×）",
     [(SCORE_LINE, _red("PRE_MS_PER_VEC = 2.5e-3", "MUTP807"))],
     "MUTP807", "sentidb.optimizer.cost", [T_PROBES, T_KERNELS]),
    ("P08 PRE_MS_PER_VEC ← 13.6e-3（2×）",
     [(SCORE_LINE, _red("PRE_MS_PER_VEC = 13.6e-3", "MUTP808"))],
     "MUTP808", "sentidb.optimizer.cost", [T_PROBES, T_KERNELS]),
    ("P09 PRE_MS_PER_VEC ← −6.80e-3（错号）",
     [(SCORE_LINE, _red("PRE_MS_PER_VEC = -6.80e-3", "MUTP809"))],
     "MUTP809", "sentidb.optimizer.cost", [T_PROBES, T_KERNELS]),
    ("P10 PRE_MS_PER_VEC ← BRUTE_MS_PER_VEC（旧模型：两条路同价）",
     [(SCORE_LINE, _red("PRE_MS_PER_VEC = BRUTE_MS_PER_VEC", "MUTP810"))],
     "MUTP810", "sentidb.optimizer.cost", [T_PROBES, T_KERNELS]),
    ("P11 两个常数写反（read ← 6.80e-3、score ← 1.36e-3）",
     [(READ_LINE, _red("PRE_SCAN_MS_PER_DOC = 6.80e-3", "MUTP811")),
      (SCORE_LINE, _red("PRE_MS_PER_VEC = 1.36e-3", "MUTP811"))],
     "MUTP811", "sentidb.optimizer.cost", [T_PROBES, T_KERNELS]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——必须活下来
REVERSE = [
    ("R01 空变异（`PRE_SCAN_MS_PER_DOC` 那一行只加注释）",
     [(READ_LINE, f"# MUTR81 反向 canary：这一行什么都不改\n{READ_LINE}")],
     "MUTR81", "sentidb.optimizer.cost", [T_PROBES]),
    ("R02 空变异（`PRE_MS_PER_VEC` 那一行只加注释）",
     [(SCORE_LINE, f"# MUTR82 反向 canary：这一行什么都不改\n{SCORE_LINE}")],
     "MUTR82", "sentidb.optimizer.cost", [T_PROBES, T_KERNELS]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _collected_ok(stdout: str) -> bool:
    """pytest 真的跑到了用例吗（`no tests ran` 不许被当成 DEAD，见模块 docstring）。"""
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed)", stdout) is not None


def _read(path: str) -> str:
    """读源文件**不做换行翻译**（`newline=""`）。

    踩过一次：默认的通用换行会把 `\\r\\n` 读成 `\\n`，写回去就成了 LF——**内容一个字节
    都没差，`git diff` 因此是空的**，可工作区里那份文件的行尾已经变了（`git status` 报 M、
    `git diff` 什么都不显示）。上一次评审正是栽在"看起来干净的还原"上，所以这里读与写
    都显式 `newline=""`，让"改回去"是**逐字节**的。
    """
    return io.open(path, encoding="utf-8", newline="").read()


def _apply(item):
    """按 `[(旧, 新), …]` 逐个替换（每个旧串必须恰好出现一次）。"""
    name, pairs, _marker, _module, _tests = item
    path = os.path.join(ROOT, COST)
    original = _read(path)
    mutated = original
    for old, new in pairs:
        if mutated.count(old) != 1:
            raise AssertionError(f"{name}: 锚点在原文里出现 {mutated.count(old)} 次：{old!r}")
        mutated = mutated.replace(old, new)
    assert mutated != original, f"{name}: 变异没有改动任何字节"
    io.open(path, "w", encoding="utf-8", newline="").write(mutated)
    return path, original


def _canary(module, marker):
    """变异体**真的被加载**了吗，而且来自工作区的 `src`。"""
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
    if len(sys.argv) > 1 and sys.argv[1] == "--check":           # 只查锚点（不动任何字节）
        for item in MUTANTS + REVERSE:
            name, pairs, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, COST))
            counts = [text.count(old) for old, _ in pairs]
            ok = all(count == 1 for count in counts)
            print(f"{'OK ' if ok else 'BAD'} {name}: 锚点计数 {counts}")
        # **闸门必须会失败**（2026-10-01）：锚点过期/歧义、或变异等于原文（等价变异），
        # 一律非零退出。原先这里只打印不失败 —— 一个不会失败的闸门等于没有闸门。
        # 这个脚本的形状不同：`it[1]` 是**一串 (旧行, 新行) 编辑**，不是路径。
        problems = [it[0] for it in MUTANTS + REVERSE
                    if not all(_read(os.path.join(ROOT, COST)).count(old) == 1
                               and new != old and not gate_problems(it[0], old, new)
                               for old, new in it[1])]
        if problems:
            print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
            raise SystemExit(1)
        return

    problem = clean_tree_problem(_run, [COST], phase="before")
    assert problem is None, problem
    wanted = sys.argv[1:]
    # 目标列表的形状：**必须**是 list（G75 那个"裸字符串炸成字符"的坑）
    for item in MUTANTS + REVERSE:
        name, _pairs, _marker, _module, tests = item
        assert isinstance(tests, list) and tests, f"{name}: 目标用例必须是**列表**"
        assert all(isinstance(entry, str) and entry.count("::") == 1 for entry in tests), (
            f"{name}: 目标用例得是 'path::name' 形状，收到 {tests!r}")

    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    results = []
    for item in selected:
        name, _pairs, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded = _canary(module, marker)
            if loaded.returncode != 0 or os.path.join("src", "sentidb") not in loaded.stdout:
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
                  f"loaded={loaded.stdout.strip()}", flush=True)
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    dead = sum(1 for item in results if item[1] == "DEAD")
    survived = sum(1 for item in results if item[1] == "SURVIVED")
    print(f"\n杀掉 {dead} / {len(results)}；存活 {survived}"
          f"（两条反向 canary 必须存活，其余每一条都该是 DEAD）")
    for name, verdict, _detail in results:
        if name.startswith("R") and verdict != "SURVIVED":
            print(f"!! 反向 canary 没存活：{name} —— 判据有问题，先查它")
        if not name.startswith("R") and verdict == "SURVIVED":
            print(f"!! 变异体存活：{name} —— 如实记录它的量级，不要偷偷放宽判据")

    problem = clean_tree_problem(_run, [COST], phase="after")
    assert problem is None, problem


if __name__ == "__main__":
    main()
