#!/usr/bin/env python
"""Task 9（跨表事务）的变异测量：证明三条属性真的被钉住了，而不是"写了几条会绿的用例"。

每一条变异体都对应 `tests/test_relational_tx.py` 里一条**必须杀死它**的用例：

* **M1 裸 BEGIN（延迟取锁）**——`test_a_concurrent_writer_does_not_silently_overwrite`
  断的是"第二个写者在 BEGIN 处等到前一个提交"，延迟取锁会让它在读到旧值之后才失败。
* **M2 根本不 BEGIN**（靠 pysqlite 的隐式事务）——同一条用例：读发生在事务之外，
  拿到的就是旧值。
* **M3 异常时不回滚**——`test_a_midway_failure_rolls_back_every_table` 的 (a)(b) 两面：
  自己这条连接上先看一遍（半截写入还挂着），再看它会不会跟着下一个事务一起提交。
* **M4 异常时提交**（把回滚写成提交）——同一条用例：(a) 就红。
* **M5 成功时不提交**——同一条用例：第二个事务会在 BEGIN 处报 "transaction within a
  transaction"，`like_count` 也永远落不到盘上。
* **M6 `__exit__` 返回 True（吞掉异常）**——同一条用例的 `pytest.raises` 变 DID NOT RAISE。
* **M7 等锁超时设成 0**——并发那条：第二个写者当场 `database is locked`。
* **M8 把"声明一个事务"换成"声明自动提交"**——`test_a_process_kill_leaves_no_half_written_row`：
  两处写入各自落盘，真被子进程 `kill()` 之后盘上留下"一半新一半旧"。
  这条变异体必须同时打掉**两层**事务（我们显式的那条 `BEGIN` 与 pysqlite 在第一条 DML
  前的隐式 `BEGIN`），否则第二层会顶上来——见下面 M8 的实现与报告里的自评。

另加两条**反向 canary**（只加注释，必须存活）：证明"杀掉"来自行为变化，不是来自
"改这个文件里的任何东西都会让用例红"。两道已知的闸照旧：变异体**真被加载**
（标记 + `sentidb.__file__` 指向工作区 `src`）、`_collected_ok` 挡住"目标写成裸字符串
⇒ `no tests ran` 被读成 DEAD"（G7/G13 的形状）。源文件读写全部 `newline=""`，
还原是**逐字节**的。

用法：`python scripts/mutation_task9_tx.py [前缀 …]`（`--check` 只核锚点）。
跑之前被改的文件必须是干净的（先提交）。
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
S = "src/sentidb/relational/store.py"
T = "tests/test_relational_tx.py"

T_ROLLBACK = f"{T}::test_a_midway_failure_rolls_back_every_table"
T_KILL = f"{T}::test_a_process_kill_leaves_no_half_written_row"
T_CONCURRENT = f"{T}::test_a_concurrent_writer_does_not_silently_overwrite"

# ---- 锚点（store.py 里**逐字**的一段）----

A_CONNECT = "        self._con = sqlite3.connect(self.path, timeout=timeout)\n"
A_ENTER = '        self._store.execute("BEGIN IMMEDIATE")\n'
A_ROLLBACK = "            self._store.rollback()\n"
A_COMMIT = "            self._store.commit()\n"
A_FALSE = "        return False\n"

MUTANTS = [
    ("M1 裸 BEGIN（延迟取锁：读到旧值之后才失败）", S, A_ENTER,
     '        self._store.execute("BEGIN")  # MUTT9M1\n',
     "MUTT9M1", "sentidb.relational.store", [T_CONCURRENT]),

    ("M2 根本不 BEGIN（读落在事务之外）", S, A_ENTER,
     "        pass  # MUTT9M2\n",
     "MUTT9M2", "sentidb.relational.store", [T_CONCURRENT]),

    ("M3 异常时不回滚（半截写入挂着）", S, A_ROLLBACK,
     "            pass  # MUTT9M3\n",
     "MUTT9M3", "sentidb.relational.store", [T_ROLLBACK]),

    ("M4 异常时提交（回滚写成提交）", S, A_ROLLBACK,
     "            self._store.commit()  # MUTT9M4\n",
     "MUTT9M4", "sentidb.relational.store", [T_ROLLBACK]),

    ("M5 成功时不提交", S, A_COMMIT,
     "            pass  # MUTT9M5\n",
     "MUTT9M5", "sentidb.relational.store", [T_ROLLBACK]),

    ("M6 __exit__ 吞掉异常（返回 True）", S, A_FALSE,
     "        return True  # MUTT9M6\n",
     "MUTT9M6", "sentidb.relational.store", [T_ROLLBACK]),

    ("M7 等锁超时设成 0（不等，当场报错）", S, A_CONNECT,
     "        self._con = sqlite3.connect(self.path, timeout=0.0)  # MUTT9M7\n",
     "MUTT9M7", "sentidb.relational.store", [T_CONCURRENT]),

    ("M8 BEGIN 换成自动提交（两层事务一起打掉）", S, A_ENTER,
     "        self._store._con.isolation_level = None  # MUTT9M8\n",
     "MUTT9M8", "sentidb.relational.store", [T_KILL, T_ROLLBACK]),
]

REVERSE = [
    ("R1 空变异（BEGIN 那一行前只加注释）", S, A_ENTER,
     "        # MUTT9R1 反向 canary：这一行什么都不改\n" + A_ENTER,
     "MUTT9R1", "sentidb.relational.store", [T_CONCURRENT, T_ROLLBACK]),

    ("R2 空变异（rollback 那一行前只加注释）", S, A_ROLLBACK,
     "            # MUTT9R2 反向 canary：这一行什么都不改\n" + A_ROLLBACK,
     "MUTT9R2", "sentidb.relational.store", [T_ROLLBACK, T_CONCURRENT]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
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
    normalized = original.replace("\r\n", "\n")
    if normalized.count(old) != 1:
        raise AssertionError(f"{name}: 锚点在 {relative} 里出现 {normalized.count(old)} 次")
    mutated = normalized.replace(old, new)
    assert mutated != normalized, f"{name}: 变异没有改动任何字节"
    io.open(path, "w", encoding="utf-8", newline="").write(mutated.replace("\n", newline))
    return path, original


def _canary(module, marker):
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
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        for item in MUTANTS + REVERSE:
            name, relative, old, _new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 else 'BAD'} {name}: 锚点 {count} 次")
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
    for item in MUTANTS + REVERSE:
        name, _relative, _old, _new, _marker, _module, tests = item
        assert isinstance(tests, list) and tests, f"{name}: 目标用例必须是**列表**"
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    results = []
    for item in selected:
        name, _relative, _old, _new, marker, module, tests = item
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
            dead = [line for line in target.stdout.splitlines() if line.startswith("FAILED")]
            results.append((name, "DEAD" if killed else "SURVIVED",
                            "; ".join(dead[:3]) or target.stdout.splitlines()[-1]))
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} "
                  f"loaded={loaded.stdout.strip()}", flush=True)
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    for name, verdict, _detail in results:
        if name.startswith("R") and verdict != "SURVIVED":
            print(f"!! 反向 canary 没存活：{name} —— 判据有问题")
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    print(f"\n杀掉 {sum(1 for item in results if item[1] == 'DEAD')} / {len(results)}"
          f"（反向 canary 必须存活）")


if __name__ == "__main__":
    main()
