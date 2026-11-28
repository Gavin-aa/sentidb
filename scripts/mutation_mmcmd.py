"""迁移那七条命令（`src/sentidb/mmcmd/`）的变异测量：**17 条真变异 + 1 条反向 canary**。

七条命令（`mm-import` / `mm-verify` / `mm-rebuild` / `mm-compact` / `mm-events` /
`mm-timeline` / `mm-explain`）的实现在**六个模块**里（`mmcmd/events.py` 一条模块挂两条
命令）。本脚本的锚点全在这六个文件里，**一条命令都占到了**，且每条变异都对着
`docs/superpowers/specs/migration/` 那份 spec 的**主判据**（README §5 + 各分册 §6）：
不是"随便改一行看红不红"，而是"改坏**这一行**，**那一条**判据必须红"。

## 每条钉什么（改坏哪一行 ⇒ 哪条判据红）

| 标记 | 命令 | 改坏什么 | 该红的判据（目标用例） |
|---|---|---|---|
| MUTMMV02 | `mm-verify` | 有缺口却退 0 | **V-2** 有缺口 ⇒ 4（`assert 0 == 4`） |
| MUTMMV05 | `mm-verify` | 结论句不印「没有全验」 | **V-5** `ok ≠ fully_verified`（两句话只剩一句） |
| MUTMMV04 | `mm-verify` | 单条模式调 `verify()` 不带 key | **V-4** 只验一条（`assert 3 == 1`） |
| MUTMMB01 | `mm-rebuild` | 只打印不调 `rebuild_indexes()` | **R-1**（主判据）条目数不减（3 → 3） |
| MUTMMB05 | `mm-rebuild` | `--dry-run` 也拿正常句柄 | **R-5** `--dry-run` 不改字节（`LOCK` 的 mtime 变） |
| MUTMMB04 | `mm-rebuild` | 接住 `_refuse_write` 当成功 | **R-4** 只读句柄拒写 ⇒ 1（`assert 0 == 1`） |
| MUTMMI03 | `mm-import` | 非空目录照灌（不判空） | **I-3** 非空 ⇒ 3 且一个字节不动（`assert 1 == 3`） |
| MUTMMI04 | `mm-import` | 失败不清半成品 | **I-4** 目录**不存在**（不是"存在但空"） |
| MUTMMI06 | `mm-import` | JSONL 多键静默丢 | **I-6** 多键 ⇒ 3 并点名（`assert 0 == 3`） |
| MUTMMC01 | `mm-compact` | 账里把活向量写成物理行 | **C-1** 账与引擎读数逐项相等（`活` / `死` 一起错） |
| MUTMMC03 | `mm-compact` | 「目录不会变小」换成同义句 | **C-3** 可见输出含 spec §2 那一句（含 `**`） |
| MUTMME01 | `mm-events` | 喂聚类前 `random.shuffle`（事件号随输入序） | **E-1**（主判据）两次跑的输出不同（可重放被破坏） |
| MUTMME02 | `mm-events` | 默认 kind 混进 `question` | **E-2** 默认只吃 answer/article/pin |
| MUTMME06 | `mm-timeline` | 自然日按 **UTC** 落端点 | **E-6** 上海自然日的边界（12 号那两条） |
| MUTMMX01 | `mm-explain` | 候选数用**物理行**冒充活向量 | **X-1**（主判据）== `mm-stats` 的 `vector_live` |
| MUTMMX02 | `mm-explain` | 删掉「没有 ANN 索引」那一行 | **X-2** 第一行就是红线 |
| MUTMMX05 | `mm-explain` | 不给 `--run` 也真跑并印耗时 | **X-5** 不跑就不给耗时 |

**MUTMMR01** 是反向 canary（`mmcmd/verify.py` 里只加一句注释，语义一个字节不改）：
它**必须存活**——否则"全杀"只证明"把所有东西都弄红了"，不证明任何判据存在。

## 锚点为什么是"抄原文的三引号片段"

锚点 = **源码原样的那几行**（用三引号**逐字复制**，不手写换行符 / 引号转义）：
手写转义的坑上一轮已经踩过两次（转义写错 ⇒ 锚点找不到 ⇒ 变异静默空转）。
`--check` 会逐条核对"锚点恰好 1 次 + 变异真的改代码（去注释后不同）"，那是这份抄本的
机械校验（闸门实现在 `scripts/mutation_anchors.py` 的 `gate_problems`）。

## 用法

    python scripts/mutation_mmcmd.py --check          # 只核锚点（不动任何字节、不调 git）
    python scripts/mutation_mmcmd.py                  # 跑全部 17 + 1 条
    python scripts/mutation_mmcmd.py MUTMMV           # 只跑前缀匹配的（**标题或标记**都认：
                                                      # `MUTMMV` / `V02` / `MUTMMX` 都行）

⚠️ **跑变异时**才有的那道 git 闸门：被改的源文件必须在 git 里干净（`git diff --quiet
HEAD`，staged 改动也看得见）。干净副本（`git archive` 解出来的）要先
`git init && git add -A && git commit`，否则闸门**拒跑**（它不回退成"树脏"）。

⚠️ 本脚本会**原地改** `src/sentidb/mmcmd/*.py`、逐条跑点名用例、最后在 `finally` 里
还原。中途被打断要：`git checkout -- src/sentidb/mmcmd/`。
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys

from mutation_anchors import clean_tree_problem, gate_problems  # --check 严格闸门

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

#: 六个实现模块（一条命令一个模块；`events.py` 挂 `mm-events` + `mm-timeline` 两条）。
VERIFY = "src/sentidb/mmcmd/verify.py"
REBUILD = "src/sentidb/mmcmd/rebuild.py"
IMPORTS = "src/sentidb/mmcmd/imports.py"
COMPACT = "src/sentidb/mmcmd/compact.py"
EVENTS = "src/sentidb/mmcmd/events.py"
EXPLAIN = "src/sentidb/mmcmd/explain.py"

# ---- 目标用例（名字与 `tests/test_mm_*.py` 里的函数逐字一致） ----
V = "tests/test_mm_verify.py::"
B = "tests/test_mm_rebuild.py::"
I = "tests/test_mm_import.py::"
C = "tests/test_mm_compact.py::"
E = "tests/test_mm_events.py::"
X = "tests/test_mm_explain.py::"

T_V2 = V + "test_v2_a_missing_index_file_is_four_and_names_every_entity"
T_V5 = V + "test_v5_no_problem_found_is_not_the_same_as_fully_verified"
T_V4 = V + "test_v4_single_mode_verifies_exactly_one_entity"
T_R1 = B + "test_r1_rebuild_reclaims_the_entries_pointing_at_deleted_rows"
T_R5 = B + "test_r5_dry_run_reports_the_plan_and_changes_no_byte"
T_R4 = B + "test_r4_a_read_only_handle_is_refused_and_nothing_changes"
T_I3 = I + "test_i3_a_non_empty_store_is_refused_and_not_touched"
T_I4 = I + "test_i4_a_failure_mid_load_leaves_no_directory"
T_I6 = I + "test_i6_an_undeclared_key_is_refused_and_named"
T_C1 = C + "test_c1_every_number_in_the_account_equals_the_engine_reading"
T_C3 = C + "test_c3_the_visible_output_says_the_directory_will_not_shrink"
T_E1 = E + "test_e1_the_same_library_twice_gives_the_same_events"
T_E2 = E + "test_e2_the_default_kind_set_is_answer_article_pin"
T_E6 = E + "test_e6_the_timeline_window_is_a_shanghai_natural_day"
T_X1 = X + "test_x1_the_candidate_count_equals_mm_stats_live_vectors"
T_X2 = X + "test_x2_the_first_line_says_no_ann_index_this_is_a_brute_scan"
T_X5 = X + "test_x5_no_timing_without_run"
#: canary 用的那一条：它必须**过**（空变异 ⇒ 目标用例照样绿）。
T_CANARY = T_X2

# ============================================================================
# 锚点原文（**从源码逐字抄的**三引号片段；`--check` 会核对"恰好 1 次"）
# ============================================================================

# ---- mm-verify（02-verify.md §5 的 V-2 / V-4 / V-5） ----
#: 退出码的三行：`gap_count` 非 0 ⇒ `EXIT_CORRUPT`（4）。V-2 断的就是这一句的结果。
_VERIFY_EXIT = """    code = cli.EXIT_OK
    if gap_count:
        code = cli.EXIT_CORRUPT"""

#: 结论句的最后一条分支：`unverified` 非空时必须**同时**说「没发现问题」与「没有全验」。
_VERIFY_CONCLUSION = """    elif unverified:
        print(f"结论：派生结构没发现问题（仅限这一层），但没有全验："
              f"{'、'.join(unverified)}"
              + ("——--strict 把「该验而未验」也算失败，所以这次算不通过" if args.strict else ""))"""

#: 单条模式的那一次 `verify(subject)`（带 key 才是"只验一条"）。
_VERIFY_SINGLE = """            report = store.verify(subject)"""

#: canary 的落点：`mm-verify` 的 handler 定义行（只往它上面加一句注释）。
_VERIFY_HANDLER = """def _cmd_mm_verify(args: argparse.Namespace) -> int:"""

# ---- mm-rebuild（03-rebuild.md §5 的 R-1 / R-4 / R-5） ----
#: 唯一真正动索引的那一句（R-1 断"条目数真的少了"，R-4 断"只读句柄在这里被拒"）。
_REBUILD_WRITE = """        written = int(store.rebuild_indexes())"""

#: `--dry-run` 的句柄选择：report（不取锁、不截尾巴）vs 正常（truncate）。
_REBUILD_HANDLE = """    store = cli._open_mm_store(args, recover="report" if args.dry_run else "truncate")"""

# ---- mm-import（01-import.md §6 的 I-3 / I-4 / I-6） ----
#: `--store` 非空的拒收（I-3：非空 ⇒ 3，且那个库一个字节都不动）。
_IMPORT_EMPTY = """        entries = sorted(child.name for child in path.iterdir())
        if entries:"""

#: 失败清理（I-4：`--store` 目录**不存在**，不是"存在但空"）。
_IMPORT_DISCARD = """        _discard(target, existed=existed)
        raise"""

#: JSONL 的多键拒收（I-6：多出来的键 ⇒ 3 并点名，**不许静默丢**）。
_IMPORT_EXTRA = """        if extra:
            raise cli.UsageError("""

# ---- mm-compact（04-compact.md §6 的 C-1 / C-3） ----
#: 账里「向量行」的**活**那一格：`len(vector_live_rows())`（不是物理行数）。
_COMPACT_VECTOR_LIVE = """    vector_live = len(store.vector_live_rows())"""

#: 可见输出里那句 spec §2 要求的「目录不会变小」（C-3 逐字钉着它）。
_COMPACT_SIZE_NOTE = """    print(f"结论：{SIZE_NOTE}")"""

# ---- mm-events / mm-timeline（05-events.md §6 的 E-1 / E-2 / E-6） ----
#: **规模闸 + 聚类调用**这两行（E-1 可重放的承重处：分组与输入顺序无关，但事件号与
#: 输出次序都来自**这一份**有序候选；往里塞一个 `random.shuffle`，人读形态就不再逐字节相同）。
_EVENTS_ORDER = """        _require_graph_scale(len(inside))
        members = _similarity_components(inside, similarity)"""

#: T2 的默认 kind 集合（E-2 断"默认只吃 answer/article/pin"）。
_EVENTS_KINDS = """DEFAULT_KINDS: tuple[str, ...] = ("answer", "article", "pin")"""

#: 自然日的端点：**上海**零点（E-6 断的就是这个时区）。
_EVENTS_DAY_START = """    return datetime(day.year, day.month, day.day, tzinfo=_shanghai()).timestamp()"""

# ---- mm-explain（06-explain.md §6 的 X-1 / X-2 / X-5） ----
#: 候选数：活向量表的长度（X-1 的主判据就是它与 `mm-stats` 相等）。
_EXPLAIN_TOTAL = """    total_live = len(live)"""

#: 输出的第一行（X-2 的**红线**：没有 ANN 索引 + 暴力扫）。
_EXPLAIN_NO_ANN = """    lines = [NO_ANN_LINE, "", "查询："]"""

#: `--run` 才真跑（X-5：不跑就**没有**耗时那一行）。
_EXPLAIN_RUN = """        plan, vector = _build_plan(store, args)
        if args.run:
            _run_scan(store, args, plan, vector)"""

MUTANTS = [
    # ---- mm-verify ----
    ("V02 有缺口却退 0（V-2 的红样子：4 变 0）", VERIFY,
     _VERIFY_EXIT,
     """    code = cli.EXIT_OK
    if gap_count:  # MUTMMV02 有缺口却退 0
        code = cli.EXIT_OK""",
     "MUTMMV02", "sentidb.mmcmd.verify", [T_V2]),

    ("V05 结论不印「没有全验」（ok 与 fully_verified 塌成一句）", VERIFY,
     _VERIFY_CONCLUSION,
     """    elif unverified:  # MUTMMV05 不印「没有全验」
        print("结论：没发现问题。")""",
     "MUTMMV05", "sentidb.mmcmd.verify", [T_V5]),

    ("V04 单条模式验全库（`verify(subject)` 退成 `verify()`）", VERIFY,
     _VERIFY_SINGLE,
     """            report = store.verify()  # MUTMMV04 单条模式验全库""",
     "MUTMMV04", "sentidb.mmcmd.verify", [T_V4]),

    # ---- mm-rebuild ----
    ("B01 只打印不重建（不调 `rebuild_indexes()`）", REBUILD,
     _REBUILD_WRITE,
     """        written = int(before_total)  # MUTMMB01 只打印不重建""",
     "MUTMMB01", "sentidb.mmcmd.rebuild", [T_R1]),

    ("B05 `--dry-run` 也拿正常句柄（开库就写 LOCK）", REBUILD,
     _REBUILD_HANDLE,
     """    store = cli._open_mm_store(args, recover="truncate")  # MUTMMB05 dry-run 也拿正常句柄""",
     "MUTMMB05", "sentidb.mmcmd.rebuild", [T_R5]),

    ("B04 接住 `_refuse_write` 当成功（只读句柄退 0）", REBUILD,
     _REBUILD_WRITE,
     """        try:  # MUTMMB04 接住 _refuse_write 当成功
            written = int(store.rebuild_indexes())
        except ValueError:
            written = 0""",
     "MUTMMB04", "sentidb.mmcmd.rebuild", [T_R4]),

    # ---- mm-import ----
    ("I03 非空目录照灌（不判空）", IMPORTS,
     _IMPORT_EMPTY,
     """        entries = sorted(child.name for child in path.iterdir())
        if False:  # MUTMMI03 非空目录照灌""",
     "MUTMMI03", "sentidb.mmcmd.imports", [T_I3]),

    ("I04 失败不清半成品（目录留下来了）", IMPORTS,
     _IMPORT_DISCARD,
     """        pass  # MUTMMI04 失败不清半成品
        raise""",
     "MUTMMI04", "sentidb.mmcmd.imports", [T_I4]),

    ("I06 JSONL 多键静默丢（不报错就退 0）", IMPORTS,
     _IMPORT_EXTRA,
     """        if False:  # MUTMMI06 JSONL 多键静默丢
            raise cli.UsageError(""",
     "MUTMMI06", "sentidb.mmcmd.imports", [T_I6]),

    # ---- mm-compact ----
    ("C01 账里把活向量写成物理行（死 = 0）", COMPACT,
     _COMPACT_VECTOR_LIVE,
     """    vector_live = vector_rows  # MUTMMC01 活向量写成物理行""",
     "MUTMMC01", "sentidb.mmcmd.compact", [T_C1]),

    ("C03 不写「目录不会变小」（换成同义句）", COMPACT,
     _COMPACT_SIZE_NOTE,
     """    print("结论：这次省下的只有派生结构；目录尺寸不变（v1 边界）。")  # MUTMMC03""",
     "MUTMMC03", "sentidb.mmcmd.compact", [T_C3]),

    # ---- mm-events / mm-timeline ----
    ("E01 喂聚类前打乱顺序（事件号随输入序 ⇒ 人读形态不再逐字节相同）", EVENTS,
     _EVENTS_ORDER,
     """        import random  # MUTMME01 喂聚类前打乱顺序
        random.shuffle(inside)
        _require_graph_scale(len(inside))
        members = _similarity_components(inside, similarity)""",
     "MUTMME01", "sentidb.mmcmd.events", [T_E1]),

    ("E02 默认 kind 混进 question（容器被算两次）", EVENTS,
     _EVENTS_KINDS,
     """DEFAULT_KINDS: tuple[str, ...] = ("answer", "article", "pin", "question")  # MUTMME02""",
     "MUTMME02", "sentidb.mmcmd.events", [T_E2]),

    ("E06 自然日按 UTC 解释（整体错开 8 小时）", EVENTS,
     _EVENTS_DAY_START,
     """    from datetime import timezone  # MUTMME06 日期按 UTC 解释
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()""",
     "MUTMME06", "sentidb.mmcmd.events", [T_E6]),

    # ---- mm-explain ----
    ("X01 候选数用物理行冒充活向量", EXPLAIN,
     _EXPLAIN_TOTAL,
     """    total_live = int(store.vector_rows)  # MUTMMX01 物理行冒充活向量""",
     "MUTMMX01", "sentidb.mmcmd.explain", [T_X1]),

    ("X02 删掉「没有 ANN 索引」那一行", EXPLAIN,
     _EXPLAIN_NO_ANN,
     """    lines = ["", "查询："]  # MUTMMX02 删掉「没有 ANN 索引」那一行""",
     "MUTMMX02", "sentidb.mmcmd.explain", [T_X2]),

    ("X05 不给 `--run` 也真跑并印耗时", EXPLAIN,
     _EXPLAIN_RUN,
     """        plan, vector = _build_plan(store, args)
        _run_scan(store, args, plan, vector)  # MUTMMX05 不给 --run 也真跑并印耗时""",
     "MUTMMX05", "sentidb.mmcmd.explain", [T_X5]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（mmcmd/verify.py 只加注释）", VERIFY,
     _VERIFY_HANDLER,
     """# MUTMMR01 反向 canary：只加这一句注释，一个字节的语义都不改
def _cmd_mm_verify(args: argparse.Namespace) -> int:""",
     "MUTMMR01", "sentidb.mmcmd.verify", [T_CANARY]),
]


def _run(command, timeout=1800, env=None):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, env=env)


def _pythonpath_env():
    """子进程的 `PYTHONPATH`：**本工作区的 `src` 排在最前**（理由同既有的几个变异脚本）。"""
    src = os.path.join(ROOT, "src")
    existing = os.environ.get("PYTHONPATH") or ""
    value = src if not existing else src + os.pathsep + existing
    return {**os.environ, "PYTHONPATH": value, "PYTHONDONTWRITEBYTECODE": "1"}


def _purge_bytecode(relative: str) -> None:
    """删掉这个源文件对应的 `.pyc`（等长变异 + 同一整秒 mtime 会让 CPython 用旧字节码）。"""
    source = os.path.join(ROOT, relative)
    cache_dir = os.path.join(os.path.dirname(source), "__pycache__")
    stem = os.path.splitext(os.path.basename(source))[0]
    if not os.path.isdir(cache_dir):
        return
    for name in os.listdir(cache_dir):
        if name.startswith(stem + ".") and name.endswith(".pyc"):
            os.unlink(os.path.join(cache_dir, name))


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——于是**写回去的只有锚点那几个字节不同**。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    """pytest 真的跑到用例了吗（`no tests ran` / 收集期出错不许被当成 DEAD）。"""
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed)", stdout) is not None


def _failure_line(stdout: str) -> str:
    """pytest 输出里失败消息的**那一行**：优先 `E assert …` 的比较行。

    为什么不取"第一个 `E` 行"：带消息的断言（`assert code == 4, (out, err)`）第一行是
    **整份输出**（几百字），贴上来看不出"语义杀还是崩杀"。pytest 自己会把比较结果再写
    一行（`E       assert 0 == 4`），那一行才是判据的读数——取**最后一条** `E assert …`。
    没有它（收集期 / 导入期就炸了）就退回最后一条 `E` 行，再退回最后一行。
    """
    comparisons = []
    errors = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if stripped != "E" and not stripped.startswith("E "):
            continue
        errors.append(stripped)
        body = stripped[1:].strip()                 # `E       assert …` → `assert …`
        if body.startswith("AssertionError: "):     # 链式比较会这样写：`AssertionError: assert 9 == 8`
            body = body[len("AssertionError: "):].strip()
        if body.startswith("assert "):
            comparisons.append(body)
    if comparisons:
        return comparisons[-1]
    if errors:
        return errors[-1]
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    return lines[-1] if lines else "(没有输出)"


def _apply(item):
    name, relative, old, new, _marker, _module, _tests = item
    path = os.path.join(ROOT, relative)
    original = _read(path)
    newline = "\r\n" if "\r\n" in original else "\n"
    normalized = original.replace("\r\n", "\n")
    if normalized.count(old) != 1:
        raise AssertionError(f"{name}: 锚点在原文里出现 {normalized.count(old)} 次")
    mutated = normalized.replace(old, new)
    assert mutated != normalized, f"{name}: 变异没有改动任何字节"
    io.open(path, "w", encoding="utf-8", newline="").write(mutated.replace("\n", newline))
    _purge_bytecode(relative)
    return path, original


def _canary(module, marker):
    """加载到的模块**真的带着这处变异**，而且**来自本工作区的 `src`**。"""
    root_src = os.path.abspath(os.path.join(ROOT, "src"))
    code = (
        "import inspect, os\n"
        f"import {module} as mod\n"
        f"root = {root_src!r}\n"
        "path = os.path.abspath(getattr(mod, '__file__', '') or '')\n"
        "assert path.startswith(root + os.sep), 'IMPORTED FROM ELSEWHERE: ' + path\n"
        f"assert {marker!r} in inspect.getsource(mod), 'MUTANT NOT LOADED'\n"
        "cached = getattr(mod, '__cached__', None)\n"
        "assert not (cached and os.path.exists(cached)), "
        "'LOADED FROM BYTECODE: ' + str(cached)\n"
        "print(path)\n"
    )
    return _run([PY, "-c", code], timeout=120, env=_pythonpath_env())


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":           # 只核锚点（不动任何字节）
        problems = []
        for item in MUTANTS + REVERSE:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            stale = count != 1 or bool(gate_problems(name, old, new))
            print(f"{'BAD' if stale else 'OK '} {name}: "
                  f"锚点 {count} 次、变异{'有' if not gate_problems(name, old, new) else '**没有**'}改动")
            if stale:
                problems.append(name)
        if problems:
            print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
            raise SystemExit(1)
        return

    files = sorted({item[1] for item in MUTANTS + REVERSE})
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    wanted = sys.argv[1:]
    # 前缀匹配**标题与标记都认**：`MUTMMV`（标记）与 `V02`（标题）选中的都是同一条，
    # 两种叫法都写在报告的表格里，让它们都能复跑那一行。
    selected = [item for item in MUTANTS + REVERSE
                if not wanted
                or any(item[0].startswith(prefix) or item[4].startswith(prefix)
                       for prefix in wanted)]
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
            if loaded.returncode != 0:
                results.append((name, "CANARY-FAILED"))
                print(f"[CANARY-FAILED] {name}\n{loaded.stdout}{loaded.stderr}")
                continue
            target = _run([PY, "-m", "pytest", "-q", *tests], env=_pythonpath_env())
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR"))
                print(f"[HARNESS-ERROR] {name}\n{target.stdout[-800:]}")
                continue
            if target.returncode != 0:
                results.append((name, "KILLED"))
                print(f"KILLED {name} —— {_failure_line(target.stdout)}")
            else:
                results.append((name, "SURVIVED"))
                print(f"SURVIVED {name} —— 目标用例没杀（要用全量再复核）")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    killed = sum(1 for _name, status in results if status == "KILLED")
    print(f"\n{killed} / {len(results)} 条被杀；"
          f"存活/异常：{[name for name, status in results if status != 'KILLED']}")
    dead = {name for name, status in results if status == "KILLED"}
    alive = {name for name, status in results if status == "SURVIVED"}
    broken = [name for name, status in results if status not in ("KILLED", "SURVIVED")]
    missing = ([item[0] for item in selected if item in MUTANTS and item[0] not in dead]
               + [item[0] for item in selected if item in REVERSE and item[0] not in alive])
    if missing or broken:
        print(f"!! 应当被杀却存活 / canary 应当存活却被杀 / 运行异常：{missing + broken}")
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    main()
