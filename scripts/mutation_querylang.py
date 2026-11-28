#!/usr/bin/env python
"""查询语言（`sentidb.querylang`）的变异测量：证明那几条判据真的钉住了东西 ✓。

这个模块是 2026-10-02 新加的（跨模型查询语言 ✓ —— "一条语句同时说图、关系、向量" ✓），
所以它必须**和这个仓库里另外 35 个模块同一套要求**：判据要能被证明会失败 ✓。

五个变异体，每一个都对应一个**真会犯的**错 ✓，而且每一个都在写这个脚本之前
**先手工注入过、确认过它会红** ✓（当时的临时探针，未入库 ✓）：

* **M1** `kwargs()` 把没写的 `min_voteup` 也填上默认值 —— 于是"他没写"与"他写了
  默认值"再也分不开 ✓。必须被 `test_the_compiled_kwargs_only_contain_what_was_written`
  杀掉 ✓。
* **M2** `WHERE` 里的裸列名不补前缀 —— 那我第一版撞上的那句
  "裸列名归哪张表是不确定的"就又回来了 ✓，而**端到端那条**（它写的就是裸列名 ✓）
  会红 ✓。（注意：**"拒绝"那条对此不敏感** ✓ —— 不补前缀时它**因为另一个理由**拒绝 ✓，
  消息里仍然有"只支持" ✓ ⇒ 指给它是**测不出来**的 ✓。这是"注入没红要先问
  '我指对用例了吗'"的现场 ✓。）
* **M3** `_resolve_follower` 不做名字解析（直接把 `url_token` 当 `user_id`）——
  这正是我第一版的错 ✓：**它不报错** ✗，只是 `graph_nodes` 只剩起点、结果为空 ✓，
  看起来像"这个人没关注谁" ✓。必须被 `test_the_follower_is_resolved_from_a_url_token`
  杀掉 ✓。
* **M4** `PLAN` 收任何取值 —— "优化器"这三个字就变成装饰 ✓。必须被
  `test_a_wrong_statement_is_refused_with_the_reason_named` 里那条 `PLAN nope` 杀掉 ✓。
* **M5** `run()` 忽略 `EXPLAIN`（永远跑 `hybrid`）—— 那就回到"`--explain` 报的与
  真跑做的不是同一份"那条老病 ✓。必须被 `test_explain_returns_a_plan_instead_of_rows`
  杀掉 ✓。

两条反向 canary（R1 / R2）只加注释 ⇒ **必须存活** ✓：它们是用来证明
"上面那五个红了是因为变异，不是因为环境或 harness 本身在红" ✓。

用法：`python scripts/mutation_querylang.py [前缀 …]`；
锚点体检：`python scripts/mutation_querylang.py --check` ✓（`tests/test_mutation_anchors.py`
会拿它当守卫 ✓）。跑之前被改的文件必须是干净的 ✓。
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
QL = "src/sentidb/querylang.py"

#: 目标用例（**必须是列表** ✓ —— harness 里有一句 `assert isinstance(tests, list)` ✓：
#: 写成裸字符串的话 `pytest` 会 `no tests ran` ✓，而那会被读成 DEAD ✗）。
T = "tests/test_querylang.py"
T_KWARGS = f"{T}::test_the_compiled_kwargs_only_contain_what_was_written"
T_E2E = f"{T}::test_one_statement_uses_all_three_models_in_one_plan"
T_FOLLOWER = f"{T}::test_the_follower_is_resolved_from_a_url_token"
T_REFUSE = f"{T}::test_a_wrong_statement_is_refused_with_the_reason_named"
T_EXPLAIN = f"{T}::test_explain_returns_a_plan_instead_of_rows"

#: 每个锚点都是**逐字**从 `querylang.py` 里抄下来的 ✓（缩进也算 ✓：
#: `kwargs` / `run` 在 dataclass 里是 8 空格 ✓，而 `_qualify` 的调用点在
#: **模块级函数**里、是 4 空格 ✓ —— 我第一版按 8 空格写，注入器当场报
#: "锚点出现 0 次" ✓）。
ANCHOR_KWARGS = '        out: dict = {"follower": follower_id or self.follower, "k": self.k}\n'
ANCHOR_QUALIFY = "    qualified = _qualify(text, kind)\n"
ANCHOR_RESOLVE = (
    '        for _key, row in store.all_rows("user"):\n'
    '            if row.get("url_token") == self.follower:\n'
    '                return row["src_id"]\n'
)
ANCHOR_ORDER = "            if order not in ORDERS:\n"
ANCHOR_EXPLAIN = (
    "        if self.explain:\n"
    "            return store.explain(**args)\n"
    "        return store.hybrid(**args)\n"
)

MUTANTS = [
    ("M1 `kwargs()` 把没写的 `min_voteup` 也填上默认值", QL,
     ANCHOR_KWARGS,
     # ⚠️ 这条替换第一版写错了 ✗：`ANCHOR_KWARGS.rstrip("\n") + ',\n  "min_voteup": …}'`
     # 把 `}` 留在原位、再往后续半行 ✓ ⇒ `IndentationError` ✓ ⇒ harness 报的是
     # **`IndentationError` 而不是 DEAD** ✓（既不是"被杀"也不是"存活" ✓ ——
     # 一条**根本没跑起来**的变异体 ✗，而它在汇总里看不出区别 ✗）。
     # 正确写法：**把第二个键放进字典里** ✓（原锚点末尾那个 `}` 一起去掉 ✓）。
     "        out: dict = {\"follower\": follower_id or self.follower, \"k\": self.k,\n"
     "                     \"min_voteup\": self.min_voteup if self.min_voteup is not None"
     " else 100}  # MUTQL1\n",
     "MUTQL1", "sentidb.querylang", [T_KWARGS]),

    ("M2 `WHERE` 里的裸列名不补前缀（回到'裸列名归哪张表不确定'）", QL,
     ANCHOR_QUALIFY,
     "    qualified = text  # MUTQL2\n",
     "MUTQL2", "sentidb.querylang", [T_E2E]),

    ("M3 `_resolve_follower` 不做名字解析（直接拿 `url_token` 当 `user_id`）", QL,
     ANCHOR_RESOLVE,
     "        return self.follower  # MUTQL3\n",
     "MUTQL3", "sentidb.querylang", [T_FOLLOWER]),

    ("M4 `PLAN` 收任何取值（优化器变成装饰）", QL,
     ANCHOR_ORDER,
     "            if False:  # MUTQL4\n",
     "MUTQL4", "sentidb.querylang", [T_REFUSE]),

    ("M5 `run()` 忽略 `EXPLAIN`（计划与真跑不再是同一份）", QL,
     ANCHOR_EXPLAIN,
     "        return store.hybrid(**args)  # MUTQL5\n",
     "MUTQL5", "sentidb.querylang", [T_EXPLAIN]),
]

REVERSE = [
    ("R1 空变异（`kwargs()` 那一行前面只加一句注释）", QL,
     ANCHOR_KWARGS,
     "        # MUTQLR1 反向 canary：这一行什么都不改\n" + ANCHOR_KWARGS,
     "MUTQLR1", "sentidb.querylang", [T_KWARGS]),

    ("R2 空变异（`PLAN` 校验那一行前面只加一句注释）", QL,
     ANCHOR_ORDER,
     "            # MUTQLR2 反向 canary：这一行什么都不改\n" + ANCHOR_ORDER,
     "MUTQLR2", "sentidb.querylang", [T_REFUSE]),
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
          f"（两条反向 canary 必须存活）")


if __name__ == "__main__":
    main()
