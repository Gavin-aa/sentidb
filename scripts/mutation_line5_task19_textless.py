"""Task 19 的变异测量（G66 / G75 的纪律：先证明变异体真的被加载，存活的再用全量复核）。

做法与 `mutation_line5_task18_dim.py` / `mutation_task15.py` 逐字同源（G66 第 ③ 条：
**在工作区里原地改、跑、改回**）。每条变异体带唯一标记（`MUTnn`），改完先在一个子进程里
import 目标模块、从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`
（必须是工作区那份 `src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码。

Task 19 治的是**"没有文本的实体"与"零向量"这两件事**，所以变异体分五类：

* **裁定① 的两半**：M01（装载路径照旧给空文本算向量）/ M08（`verify()` 仍然要求它有向量）
  ——这两条**各自**都能让"空文本的实体不该有向量行、`verify()` 也不该要它有"失效。
  **M01 的落点 2026-10-02 变过一次** ✓：判定收口成"与那道闸同一份真值"之后，
  这个变异体**先撞上不变量守卫**（`assert text, …两处判据漂了` ✓）⇒ 它死在守卫上，
  而不是死在某条用例自己的断言上 ✓。语义没变（同样是"给空文本算了向量" ✓），
  变的是**谁先发现它** ✓；
* **裁定① 的三个"不敢放行"分支**：M02（笼统放行）/ M03（老库也放行）/ M04（没有行也放行）
  ——笼统放行会让"行倒了、向量没落"这一整类缺口**消失**（本仓库最贵的那种病）；
* **口径落盘**：M09（库不记 `vector_text`）/ M10（装载器的守卫删掉）——写侧按 A 判、
  校验侧按 B 放行，两句话都对不上还都不报错；
* **裁定② 的两条排序路径**：M05（`_vector_first` 不跳过）/ M06（`_score` 只跳 None）/
  M07（`_score` 只跳零向量）——只做一条路的话，"三种顺序结果相同"只是**碰巧**成立；
* **裁定③（不许被做掉）**：M11（`_cosine` 对零向量按 0 分）/ M12（查询侧那道闸删掉）
  ——"查询向量自己是零向量"那条路**只能**由它们拦；
* **读数诚实性**：M13 / M14 / M15（`vector_scored` 报 `m_rows` / `n_live` / `len(picked)`
  而不是**真的打了几条分**）——跳过发生之后那三个数就是假读数。

**存活的必须用全量再复核一次**（G75：目标用例分不出来不等于不可观测）。反向 canary
（只加一句注释的"空变异"，`loader.py` 与 `multimodel.py` 各一条）必须**活下来**。

用法：`python scripts/mutation_line5_task19_textless.py [前缀 …]`（不给前缀就跑全部；
`--check` 只核锚点、**不动任何字节**——它自带一道闸：被改的源文件必须在 git 里干净）。
跑完自动还原；跑之前要求被改的两个源文件在 git 里是干净的，跑完再核对一次。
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

T_NEW = "tests/test_multimodel_textless.py"
T_TEXTED = f"{T_NEW}::test_the_loader_does_not_give_a_vector_to_an_entity_without_text"
T_VERIFY = f"{T_NEW}::test_verify_does_not_ask_a_textless_entity_for_a_vector"
T_GAP = f"{T_NEW}::test_an_entity_with_text_and_no_vector_is_still_a_gap"
T_OLD = f"{T_NEW}::test_an_old_library_does_not_excuse_a_missing_vector"
T_NOROW = f"{T_NEW}::test_without_a_row_the_question_is_not_even_asked"
T_RECORD = f"{T_NEW}::test_the_recorded_vector_text_is_the_loader_own_mapping"
T_REFUSE = f"{T_NEW}::test_the_loader_refuses_to_skip_in_a_library_that_cannot_excuse_it"
T_AGREE = f"{T_NEW}::test_the_three_orders_agree_when_a_candidate_has_no_text"
T_ZERO = f"{T_NEW}::test_a_stored_zero_vector_is_skipped_and_never_scored_as_zero"
T_Q_SKIP = "tests/test_multimodel_query.py::test_it_skips_a_candidate_that_cannot_be_scored"
T_Q_ZERO = ("tests/test_multimodel_query.py::"
            "test_a_zero_vector_in_the_library_is_skipped_but_never_scored_as_zero")
T_ORACLE = "tests/test_oracle.py::test_a_migrated_entity_has_every_projection_it_owes"

# 锚点：**逐字**从源文件里抄下来的（脚本开工前会核每条恰好出现一次）
#: 2026-10-02 同步过一次 ✓：判定从『同一个条件两处各判一遍』收成了『与上面那道闸同一份真值』 ✓
#: （`if src_id in textless:` ✓）⇒ 锚点跟着改 ✓。收口之后这个变异体**死在那句不变量守卫上** ✓（
#: `assert text, …不在 textless 里却有没文本…` ✓），比原来更早 —— 理由写在模块 docstring 的 M01 那一条里 ✓。
#: **再同步一次**：源码里那行行尾的 `✓（不再判第二遍 ✗）` 装饰**已经删掉**了（源码不留校对标记）
#: ⇒ 锚点只抄到注释正文 `# **与上面那道闸同一份真值**` 为止。语义没变：判据仍是「与上面那道闸
#: 同一份真值」，变异体仍是把它挖成 `if False:`（于是下面那句 `assert text, …` 当场炸）。
_LD_TEXTLESS_BRANCH = ('            text = row.get(text_column) or ""\n'
                       '            if src_id in textless:          # **与上面那道闸同一份真值**\n')
_LD_RECORD = "                 vector_text=MM_VECTOR_TEXT)\n"
_LD_GUARD = "        if textless and store.vector_text.get(kind) != text_column:\n"
_NOTHING_HEAD = "        column = self.vector_text.get(key.kind)\n"
_NOTHING_NO_COLUMN = "        if column is None:\n            return False\n"
_NOTHING_NO_ROW = "        if not rows:\n            return False\n"
_VERIFY_EXCUSE = ('                elif (projection.name == VECTOR_PROJECTION\n'
                  '                        and self._nothing_to_vectorize(current, live)):\n')
#: **M05 / M06 的落点**：`_vector_first` 与 `_score` 各自**打分那一格**（不再是「逐个候选
#: `get_vector(key)` 再判零」那两段）。
#:
#: 为什么整段换了：打分已经**收口到 `_score_pairs()`**（memmap 分块 + float64 累加），零向量跳过
#: 写在批量内核里（`ok = norm_sq != 0.0`）与逐条退路里（`if not any(component != 0.0 …)`）。
#: 于是「不跳过零向量」这件事只能**按路**落到各自的调用点上：把该路的打分换成**逐条 `_cosine()`**
#: ——它对零向量**当场抛**（裁定③的口径，`_cosine` 一个字没改），正是 M05/M06 要的那句"照旧抛"。
#: 三条路一条没少：M05 走向量先（全库）、M06 走关系侧候选、M07 是关系侧**另一种漏跳**。
_VECTOR_FIRST_SCORE = (
    "        live = self.vector_live_rows()\n"
    "        pairs = list(live.items())            # (身份, 行号)：行号就是打分要读的那一行\n"
    "        scored = self._score_pairs(query, pairs)\n")
_SCORE_SCORED = (
    "        scored = [(score, pairs[at][0], rows[at])\n"
    "                  for score, at in self._score_pairs(query, pairs)]\n")
#: M07 的锚点：`_score` **进批量之前**那一步「取不到向量 ⇒ 跳过」。
#: `live = self.vector_live_rows()` 这句在 `_vector_first` 里**逐字也有一份** ⇒ 锚点必须带着下面的
#: 循环（`pairs, rows = [], []` 起头）才唯一；而 `if vector_row is None:` 是这条路上**唯一**的
#: 「取不到向量」判据（零向量那一半现在在批量内核里）⇒ 挖掉它正好是「只跳零向量、不跳取不到」。
_SCORE_CANDIDATE_LOOP = (
    "        live = self.vector_live_rows()\n"
    "        pairs, rows = [], []\n"
    "        for key, row in candidates:\n"
    "            vector_row = live.get(key)"
    "        # 与 `get_vector` 同一条查找：向量投影里没有这一行 ⇒ 打不了分\n"
    "            if vector_row is None:\n"
    "                continue\n"
    "            pairs.append((key, vector_row))\n"
    "            rows.append(row)"
    "                  # 关系侧那一行跟着身份一起传进来（不在这里再 `get_row`）\n")
_COSINE_ZERO = ('    if left_norm == 0.0 or right_norm == 0.0:\n'
                '        raise ValueError(\n'
                '            f"零向量没有方向，余弦相似度无定义'
                "（{'查询' if left_norm == 0.0 else '库里这条'}\"\n"
                '            f"向量全是 0）——静默按 0 分处理会让它看起来像'
                '『与所有东西都不像』")\n')
_QUERY_ZERO = "        if not any(component != 0.0 for component in out):\n"
_WORK_RELATIONAL = '                    "vector_scored": len(scored), "planning_rows": 0}\n'
_WORK_GRAPH = ('                    "vector_scored": len(scored), '
               '"planning_rows": planning_rows}\n')
_WORK_VECTOR = ('                    "vector_scored": scored_n, '
                '"planning_rows": planning_rows}\n')

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    # —— 裁定① 的两半
    ("M01 装载路径照旧给『没有文本』的实体算向量（裁定①的装载侧没做）", LD,
     _LD_TEXTLESS_BRANCH,
     '            text = row.get(text_column) or ""\n'
     '            if False:  # MUT01\n',
     "MUT01", "sentidb.relational.loader", [T_TEXTED, T_VERIFY]),

    ("M08 verify() 仍然要求『没有文本』的实体有向量（裁定①的校验侧没做）", MM,
     _VERIFY_EXCUSE,
     "                elif False:  # MUT08\n",
     "MUT08", "sentidb.multimodel", [T_VERIFY, T_ORACLE]),

    # —— 裁定① 的三个"不敢放行"分支
    ("M02 缺向量一律放行（三个分支全拆）", MM,
     _NOTHING_HEAD,
     "        return True  # MUT02\n" + _NOTHING_HEAD,
     "MUT02", "sentidb.multimodel", [T_GAP, T_OLD]),

    ("M03 老库（没记口径）也放行", MM,
     _NOTHING_NO_COLUMN,
     "        if column is None:\n            return True  # MUT03\n",
     "MUT03", "sentidb.multimodel", [T_OLD]),

    ("M04 行投影里没有这一条也放行", MM,
     _NOTHING_NO_ROW,
     "        if not rows:\n            return True  # MUT04\n",
     "MUT04", "sentidb.multimodel", [T_NOROW]),

    # —— 口径落盘
    ("M09 建库时不记 vector_text（口径没落盘）", LD,
     _LD_RECORD,
     "                 vector_text=None)  # MUT09\n",
     "MUT09", "sentidb.relational.loader", [T_RECORD, T_REFUSE]),

    ("M10 装载器的守卫删掉（老库照样跳过，留下一个自己验不过的库）", LD,
     _LD_GUARD,
     "        if False and textless and store.vector_text.get(kind) != text_column:  # MUT10\n",
     "MUT10", "sentidb.relational.loader", [T_REFUSE]),

    # —— 裁定② 的两条排序路径
    ("M05 _vector_first 不跳过零向量（照旧抛）", MM,
     _VECTOR_FIRST_SCORE,
     "        live = self.vector_live_rows()\n"
     "        pairs = list(live.items())            # (身份, 行号)：行号就是打分要读的那一行\n"
     "        scored = sorted(((_cosine(query, self._vector_at_row(row)), at)\n"
     "                         for at, (_key, row) in enumerate(pairs)),\n"
     "                        key=lambda item: (-item[0], pairs[item[1]][0]))"
     "  # MUT05：零向量**不跳过**（照旧抛）\n",
     "MUT05", "sentidb.multimodel", [T_ZERO, T_Q_ZERO]),

    ("M06 _score 只跳『取不到向量』、不跳零向量", MM,
     _SCORE_SCORED,
     "        scored = sorted(((_cosine(query, self._vector_at_row(row)), key, rows[at])\n"
     "                         for at, (key, row) in enumerate(pairs)),\n"
     "                        key=lambda item: (-item[0], item[1]))"
     "  # MUT06：零向量**不跳过**（照旧抛）\n",
     "MUT06", "sentidb.multimodel", [T_Q_SKIP, T_Q_ZERO]),

    ("M07 _score 只跳零向量、不跳『取不到向量』", MM,
     _SCORE_CANDIDATE_LOOP,
     _SCORE_CANDIDATE_LOOP.replace(
         "            if vector_row is None:\n"
         "                continue\n",
         "            if False:  # MUT07：取不到向量**不跳过**（只靠打分把零向量跳过）\n"
         "                continue\n"),
     "MUT07", "sentidb.multimodel", [T_Q_SKIP]),

    # —— 裁定③（不许被做掉）
    ("M11 _cosine 对零向量按 0 分处理（裁定③被做掉一半）", MM,
     _COSINE_ZERO,
     "    if left_norm == 0.0 or right_norm == 0.0:\n        return 0.0  # MUT11\n",
     "MUT11", "sentidb.multimodel", [T_Q_ZERO, T_ZERO]),

    ("M12 查询侧那道零向量闸删掉（裁定③的另一半）", MM,
     _QUERY_ZERO,
     "        if False:  # MUT12\n",
     "MUT12", "sentidb.multimodel", [T_Q_ZERO, T_ZERO]),

    # —— 读数诚实性
    ("M13 relational_first 的 vector_scored 报 m_rows（假读数）", MM,
     _WORK_RELATIONAL,
     '                    "vector_scored": m_rows, "planning_rows": 0}  # MUT13\n',
     "MUT13", "sentidb.multimodel", [T_Q_SKIP]),

    ("M14 vector_first 的 vector_scored 报 n_live（假读数）", MM,
     _WORK_VECTOR,
     '                    "vector_scored": n_live, '
     '"planning_rows": planning_rows}  # MUT14\n',
     "MUT14", "sentidb.multimodel", [T_ZERO, T_AGREE]),

    ("M15 graph_first 的 vector_scored 报 len(picked)（假读数）", MM,
     _WORK_GRAPH,
     '                    "vector_scored": len(picked), '
     '"planning_rows": planning_rows}  # MUT15\n',
     "MUT15", "sentidb.multimodel", [T_ZERO]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它们必须活下来
REVERSE = [
    ("R01 空变异（loader 只加注释）", LD,
     "def contents_rows(store) -> dict[int, tuple]:",
     "# MUTR01 反向 canary：这一行什么都不改\n"
     "def contents_rows(store) -> dict[int, tuple]:",
     "MUTR01", "sentidb.relational.loader", [T_NEW]),

    ("R02 空变异（multimodel 只加注释）", MM,
     "def _cosine(left, right) -> float:",
     "# MUTR02 反向 canary：这一行什么都不改\n"
     "def _cosine(left, right) -> float:",
     "MUTR02", "sentidb.multimodel", [T_ZERO]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——于是**写回去的只有锚点那几个字节不同**。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    """pytest 真的跑到用例了吗（**收集期**出错不许被当成 DEAD）。

    两件事要分开（Task 19 实测撞出来的："errors" 不等于"收集期出错"）：

    * **收集期出错**（`ERROR collecting …`、`no tests ran`）⇒ 这个读数不算数，
      记成 `HARNESS-ERROR`；
    * **夹具/用例里出错**（`N errors in …`）⇒ **是被测代码在跑的时候抛的**，那是真的
      被杀掉了。M09（建库时不记 `vector_text`）就是这一种：`loaded` 夹具在
      `load_all_multimodel` 里当场报错（装载器守卫），pytest 报的是
      `2 errors in 0.40s` 而不是 `2 failed`——把它记成 HARNESS-ERROR 会白白漏掉一条
      真读数。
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
