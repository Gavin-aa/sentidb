#!/usr/bin/env python
"""Task 2（载入器）的变异测量：证明那三条提取规则与外键补行**真的被钉住了**。

每一条变异体都对应一条"必须死"的用例（都在 `tests/test_relational_loader.py`）：

* **M1 `pick_body` 恒取详情版**（`len(listing) > len(detail)` → `False`）——规则 1 的
  判断被拆掉。"只读详情版文件"与"只读列表版文件"**行数一样**（各 1,439 条），
  所以这一条只能靠正文断言杀，杀它的正是夹具里那条"列表版更长"的回答。
* **M2 块级标签不转换行**（`_BLOCK.sub("\n", …)` → `""`）——规则 2 被拆掉，
  相邻段落会被粘成一句（实测 `…台式不会？` + `真实的情况是这样的：`）。
* **M3 不给边的端点补行**（`_insert_placeholder_user` 直接返回）——规则 4（G2 把外键
  建出来之后它才是硬约束）。悬空边会以 `IntegrityError` 的形式当场炸。
* **M4 `load_all` 不用事务**（`with store.transaction():` → `if True:`）——"全成或全不成"
  被拆掉：中途炸掉会留下半张表（原子性用例），而且新连接上什么都读不到（幂等用例）。
* **M5 `foreign_key_violations` 恒返回空**——"悬空边为 0"这个读数被扔掉，
  而它正是验收要报的那一行。
* **R1 反向 canary**：在 M1 的锚点上只加注释（必须存活——证明"杀掉"来自行为变化，
  不是来自"这个文件的任何改动都会让用例红"）。

两道已知的闸照旧（见本目录其余变异脚本的同名说明；迁移闸那支已随 C 批删除）：canary 确认变异体**真的被加载**
（标记 + `sentidb.__file__` 指向工作区 `src`），`_collected_ok` 挡住"目标写成裸字符串
⇒ `no tests ran` 被读成 DEAD"。源文件读写全部 `newline=""`，还原是**逐字节**的。

用法：`python scripts/mutation_task2_loader.py [前缀 …]`。跑之前被改的文件必须是干净的。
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
LOADER = "src/sentidb/relational/loader.py"
T_LOADER = "tests/test_relational_loader.py"

T_FILL = f"{T_LOADER}::test_load_all_fills_every_table_and_the_edge_endpoints"
T_BLOCK = f"{T_LOADER}::test_block_tags_become_newlines_so_paragraphs_do_not_glue_together"
T_ATOMIC = f"{T_LOADER}::test_load_all_is_atomic_when_a_later_phase_explodes"
T_IDEM = f"{T_LOADER}::test_load_all_is_idempotent"
T_ORPHAN = ("tests/test_relational_loader.py::"
            "test_foreign_key_violations_sees_an_orphan_that_got_in_through_a_half_open_connection")

ANCHOR_PICK = "    if len(listing) > len(detail):\n"
ANCHOR_BLOCK = '    text = _BLOCK.sub("\\n", text)\n'
ANCHOR_PLACEHOLDER = ('    store.execute(\n'
                      '        """INSERT OR IGNORE INTO users\n')
ANCHOR_TX = "    with store.transaction():\n"
ANCHOR_CHECK = '    return [tuple(row) for row in store.execute("PRAGMA foreign_key_check")]\n'

MUTANTS = [
    ("M1 `pick_body` 恒取详情版（规则 1 的判断被拆掉）", LOADER,
     ANCHOR_PICK, "    if False:  # MUTT2M1\n", "MUTT2M1",
     "sentidb.relational.loader", [T_FILL]),
    ("M2 块级标签不转换行（规则 2 被拆掉）", LOADER,
     ANCHOR_BLOCK, '    text = _BLOCK.sub("", text)  # MUTT2M2\n', "MUTT2M2",
     "sentidb.relational.loader", [T_BLOCK]),
    ("M3 不给边的端点补行（规则 4 被拆掉）", LOADER,
     ANCHOR_PLACEHOLDER,
     ANCHOR_PLACEHOLDER + "    return  # MUTT2M3\n",
     "MUTT2M3", "sentidb.relational.loader", [T_FILL]),
    ("M4 `load_all` 不用事务（原子性被拆掉）", LOADER,
     ANCHOR_TX, "    if True:  # MUTT2M4\n", "MUTT2M4",
     "sentidb.relational.loader", [T_ATOMIC, T_IDEM]),
    ("M5 `foreign_key_violations` 恒返回空", LOADER,
     ANCHOR_CHECK, "    return []  # MUTT2M5\n    # " + ANCHOR_CHECK.strip() + "\n",
     "MUTT2M5", "sentidb.relational.loader", [T_ORPHAN]),
]

REVERSE = [
    ("R1 空变异（`pick_body` 的比较那一行只加注释）", LOADER,
     ANCHOR_PICK, "    # MUTT2R1 反向 canary：这一行什么都不改\n" + ANCHOR_PICK,
     "MUTT2R1", "sentidb.relational.loader", [T_FILL]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译（理由见 `mutation_p8_provenance.py` 的同名函数）。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed)", stdout) is not None


def _apply(item):
    """按 `(旧, 新)` 替换一次；锚点先规整成 `\\n` 再匹配（仓库里的文件是 CRLF）。"""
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
    for name, verdict, _detail in results:
        if name.startswith("R") and verdict != "SURVIVED":
            print(f"!! 反向 canary 没存活：{name} —— 判据有问题")
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    print(f"\n杀掉 {sum(1 for item in results if item[1] == 'DEAD')} / {len(results)}"
          f"（反向 canary 必须存活）")


if __name__ == "__main__":
    main()
