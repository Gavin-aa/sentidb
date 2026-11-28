"""研究面五条命令（`mm-export` / `mm-agg` / `mm-profile` / `mm-repro` / `mm-events --since`）的
变异测量：**5 条真变异 + 1 条反向 canary**。

这四条新命令（外加 `mm-events` 的 `--since/--until`）各自的 agent 只做了**手工**变异：
手工试一次、看一眼红不红，然后写进报告——**没有留下可复跑的脚本**。本文件把它们补成
机械可复跑的读数：一条命令一条**真变异**，改的是那一行，杀的必须是**那一条**判据。

## 每条钉什么（改坏哪一行 ⇒ 哪条判据红）

| 标记 | 命令 | 改坏什么 | 该红的判据（目标用例） |
|---|---|---|---|
| MUTRES01 | `mm-export` | manifest 的 `as_of` 写成**字符串**（不是数字） | 硬线 4：`type(manifest["store"]["as_of"]) is int` |
| MUTRES02 | `mm-agg` | 零值被当成缺失（`if value is None or value == 0`） | **A2**：`pin.like_count` 有值 6 / 零值 3 / 均值 10.1666 |
| MUTRES03 | `mm-profile` | 三种缺席塌成一种（`all_null` / `too_many_values` / `no_rows` 走同一支） | P28 页面「三种缺席长得不一样」 |
| MUTRES04 | `mm-repro` | **不可比（退 3）改成退 0** | **R3**：只有 `state_tag` 的档案 ⇒ 3 |
| MUTRES05 | `mm-events` | `--since/--until` 只过滤**输出**、不参与聚类 | **W-1**：窗口里最大事件只剩 1 条 |
| MUTRESR0 | canary | 只往 `aggregate.py` 加一句注释（语义一个字节不改） | 必须**存活**（A1 的 floor 最近秩） |

**MUTRESR0** 是反向 canary：它**必须存活**——否则"五条全杀"只证明"把所有东西都弄红了"，
不证明任何判据存在。

## 锚点：**从源码现取**，一个手写转义都没有

本仓在这上面栽过三次（手写 `\\n` / 引号转义写错 ⇒ 锚点找不到 ⇒ 变异静默空转）。所以
本脚本的锚点**不是抄本**，而是开工时用 `block()` **读源码行拼出来的**：

    block(文件, 针, before=…, count=…)
    #  → 在源码里定位**恰好命中一次**的那一行，从它往前 before 行起取 count 行，
    #    按 "\\n" 拼成一个字符串（换行与缩进都来自源码本身）

`edited(锚点, (旧片, 新片), …)` 再在**这份现取的锚点**上做字面替换得到变异体——缩进与
空白因此全部继承原文，**没有一处是手抄的**。针不在（源码改了）或针不唯一（脚本自己写错）
⇒ 锚点退化成 `MISSING` 哨兵（一个**不可能**出现在源码里的串）：`--check` 报 `BAD`、
`audit()`（`scripts/mutation_anchors.py`）报空转、跑变异时 `_apply()` 当场拒绝。
**失败是响的，不是静默的。**

`--check` 逐条核对四件事并打印源码行：**锚点恰好 1 次命中** / 变异体真的改代码
（`gate_problems`：去注释后必须不同，canary 豁免）/ 标记在变异体里 / 锚点来自哪个文件哪几行。

## 用法

    python scripts/mutation_research.py --check      # 只核锚点（不动任何字节、不调 git）
    python scripts/mutation_research.py              # 跑全部 5 + 1 条
    python scripts/mutation_research.py R1           # 前缀匹配（标题或标记都认：R1 / MUTRES01）
    python scripts/mutation_research.py --only R1    # 同上，显式写法

⚠️ **跑变异时**才有的 git 闸门：被改的源文件必须在 git 里干净（`git diff --quiet HEAD`，
staged 改动也看得见）；干净副本（`git archive` 解出来的）要先 `git init && git add -A &&
git commit`，否则闸门**拒跑**。

⚠️ 本脚本会**原地改** `src/sentidb/mmcmd/{exports,aggregate,profile,repro,events}.py`、
逐条跑点名用例、最后在 `finally` 里**逐字节还原**（还完再读回来比对一次）。中途被打断要：

    git checkout -- src/sentidb/mmcmd/
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys

from mutation_anchors import clean_tree_problem, gate_problems  # --check 严格闸门（canary 豁免）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

#: 五条命令各自的实现模块（一条命令一个文件）。
EXPORTS = "src/sentidb/mmcmd/exports.py"
AGGREGATE = "src/sentidb/mmcmd/aggregate.py"
PROFILE = "src/sentidb/mmcmd/profile.py"
REPRO = "src/sentidb/mmcmd/repro.py"
EVENTS = "src/sentidb/mmcmd/events.py"

# ---- 目标用例（名字与 tests/ 里的函数逐字一致） ----
#: R1：manifest 的 `as_of` 必须是**数字**（不是 `"head"`、也不是 `"3"`）。
T_AS_OF = ("tests/test_mm_export.py::"
           "test_manifest_as_of_is_a_number_and_every_number_comes_from_the_engine")
#: R2：零值进分母（`pin.like_count = [0,0,0,10,20,31]`）。
T_A2 = "tests/test_mm_agg.py::test_a2_zeros_are_in_the_denominator_not_treated_as_missing"
#: R3：三种缺席长得不一样（P28 覆盖表的 `data-state` / 徽标 / 最后一格互不相同）。
T_THREE = "tests/test_web_profile.py::test_the_three_absences_look_different"
#: R4：只有 `state_tag` 的档案是**不可比**（3），不是"相同"。
T_R3 = "tests/test_mm_repro.py::test_r3_an_archive_with_only_the_state_tag_is_incomparable"
#: R5：窗口真的参与聚类（W-1）。
T_W1 = ("tests/test_mm_events_window.py::"
        "test_the_window_actually_takes_part_in_clustering")
#: canary 用的那一条：它必须**过**（空变异 ⇒ 目标用例照样绿）。选一条**纯函数**用例：
#: 不建库、不起服务，秒级，且只碰 `nearest_rank` 这一个纯函数。
T_CANARY = "tests/test_mm_agg.py::test_a1_the_median_is_nearest_rank_floor_not_interpolated"


# ============================================================================
# 锚点：**从源码现取**（`block()` 读源码行 + `edited()` 在它上面做字面替换）
# ============================================================================

#: 取不到锚点时的哨兵：它**不可能**出现在源码里（带 NUL），所以
#: `--check` 数出 0 次 ⇒ `BAD`；`audit()` 判 `NOOP`/`COMMENT_ONLY` ⇒ 也是响的。
MISSING = "\x00ANCHOR-MISSING\x00"

#: 取锚点时踩到的坑（针不在 / 针不唯一 / 替换落空）——`--check` 会逐条打出来。
ANCHOR_NOTES: list[str] = []


class Anchor(str):
    """一段**从源码现取**的锚点文本；额外记住它来自哪个文件、第几行起（只给报告用）。"""

    def __new__(cls, text: str, relative: str, first_line: int, line_count: int):
        anchor = super().__new__(cls, text)
        anchor.relative = relative
        anchor.first_line = first_line
        anchor.line_count = line_count
        return anchor

    @property
    def last_line(self) -> int:
        return self.first_line + self.line_count - 1

    @property
    def where(self) -> str:
        return f"{self.relative}:{self.first_line}-{self.last_line}"


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——于是**写回去的只有锚点那几个字节不同**。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _source(relative: str) -> str:
    """源码全文（换行先规整成 `\\n`：锚点与替换都在这个形态上做）。"""
    return _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")


def block(relative: str, needle: str, *, before: int = 0, count: int = 1) -> str:
    """**从源码现取**一段锚点：`needle` 所在行往前 `before` 行起、取 `count` 行。

    * 针必须在**恰好一行**里出现（否则它不是定位针，是模糊匹配 ⇒ 哨兵）；
    * 拼出来的锚点就是源码那几行本身（换行/缩进/引号都是原文，一个转义都没手写）。

    失败**不抛**：返回 `MISSING` 哨兵并把原因记进 `ANCHOR_NOTES` —— 这样 `--check`
    能打一行 `BAD`、`mutation_anchors.audit()` 也能把它读成空转，两处都响。
    """
    lines = _source(relative).split("\n")
    hits = [index for index, line in enumerate(lines) if needle in line]
    if len(hits) != 1:
        ANCHOR_NOTES.append(
            f"{relative}: 针 {needle!r} 命中 {len(hits)} 次（要恰好 1 次）")
        return MISSING
    start = hits[0] - before
    if start < 0 or start + count > len(lines):
        ANCHOR_NOTES.append(
            f"{relative}: 针 {needle!r} 在第 {hits[0] + 1} 行，"
            f"往前 {before} 行取 {count} 行越界")
        return MISSING
    return Anchor("\n".join(lines[start:start + count]),
                  relative, start + 1, count)


def edited(anchor: str, *pairs: tuple[str, str]) -> str:
    """在**现取的锚点**上做几处字面替换，得到变异体（缩进/空白全部继承原文）。"""
    text = anchor
    for old, new in pairs:
        if text.count(old) != 1:
            ANCHOR_NOTES.append(f"替换落空：{old!r} 在锚点里出现 {text.count(old)} 次")
            return MISSING
        text = text.replace(old, new)
    return text


# ---- R1：`mm-export` 的 manifest ----
#: `as_of` 取**数字**（`int(head …)`）。改成 `str(...)` ⇒ JSON 里是 `"3"` 而不是 `3`：
#: 明天数据变了它仍然"对"，而下游按数字读会当场炸（这是硬线 4 的红样子）。
_EXPORT_AS_OF = block(EXPORTS, '"as_of": int(')
_EXPORT_AS_OF_MUTANT = edited(
    _EXPORT_AS_OF,
    ('"as_of": int(', '"as_of": str('),
) + "  # MUTRES01 as_of 写成字符串（不是数字）"

# ---- R2：`mm-agg` 的零值 ----
#: 缺失的**唯一**判据是 `value is None`。把 `value == 0` 并进来，零值就进了缺失那一格
#: （真库 271 行里 140 个 0：均值从 73.7 变成 152.5，而且看不出错）。
_AGG_ZERO = block(AGGREGATE, "self.missing += 1", before=1, count=2)
_AGG_ZERO_MUTANT = edited(
    _AGG_ZERO,
    ("if value is None:", "if value is None or value == 0:  # MUTRES02 零值当成缺失"),
)

# ---- R3：`mm-profile` 的缺席三态 ----
#: 状态机的那 10 行：`no_rows` / `all_null` / `mixed` / `too_many_values` / `ok`。
#: 把前两支与 `too_many_values` 并进同一支 ⇒ 三种缺席塌成一个名字（"还没有行"）。
_PROFILE_STATE = block(PROFILE, "if n_live == 0:", count=10)
_PROFILE_STATE_MUTANT = edited(
    _PROFILE_STATE,
    ("    if n_live == 0:",
     "    if n_live == 0 or n_present == 0 or n_distinct > COLUMN_VALUE_LIMIT:"
     "  # MUTRES03 三种缺席塌成一种"),
    ('    elif n_present == 0:\n        state = "all_null"\n', ""),
    ('    elif n_distinct > COLUMN_VALUE_LIMIT:\n        state = "too_many_values"\n', ""),
)

# ---- R4：`mm-repro` 的三档退出码 ----
#: **不可比**（缺读数）退 3。改成退 0 ⇒「没证据」被当成「相同」（本仓反复栽过的那个坑）。
_REPRO_INCOMPARABLE = block(REPRO, '"exit_code": cli.EXIT_USAGE')
_REPRO_INCOMPARABLE_MUTANT = edited(
    _REPRO_INCOMPARABLE,
    ("cli.EXIT_USAGE", "cli.EXIT_OK"),
) + "  # MUTRES04 不可比改成退 0"

# ---- R5：`mm-events` 的时间窗 ----
#: 窗口的承重处：**规模闸与聚类都吃 `inside`**（窗口内那批）。改成吃 `ordered`（全部候选）
#: ⇒ 窗口只剩输出上的两个计数，「事件」又跨回了十年。
_EVENTS_WINDOW = block(EVENTS, "_similarity_components(inside, similarity)",
                       before=1, count=2)
_EVENTS_WINDOW_MUTANT = edited(
    _EVENTS_WINDOW,
    ("_require_graph_scale(len(inside))", "_require_graph_scale(len(ordered))"),
    ("_similarity_components(inside, similarity)",
     "_similarity_components(ordered, similarity)"),
) + "  # MUTRES05 窗口只用于输出、不参与聚类"

# ---- canary：只加一句注释 ----
#: 落点选一个**纯函数**的定义行（谁来都不会为了别的原因改到它）。
_CANARY_SPOT = block(AGGREGATE, "def nearest_rank(values, q: float):")
_CANARY_MUTANT = ("# MUTRESR0 反向 canary：只加这一句注释，一个字节的语义都不改\n"
                  + _CANARY_SPOT)

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("R1 manifest 的 as_of 写成字符串（不是数字）", EXPORTS,
     _EXPORT_AS_OF,
     _EXPORT_AS_OF_MUTANT,
     "MUTRES01", "sentidb.mmcmd.exports", [T_AS_OF]),

    ("R2 零值被当成缺失（`value is None or value == 0`）", AGGREGATE,
     _AGG_ZERO,
     _AGG_ZERO_MUTANT,
     "MUTRES02", "sentidb.mmcmd.aggregate", [T_A2]),

    ("R3 三种缺席塌成一种（all_null / too_many_values / no_rows 同一支）", PROFILE,
     _PROFILE_STATE,
     _PROFILE_STATE_MUTANT,
     "MUTRES03", "sentidb.mmcmd.profile", [T_THREE]),

    ("R4 不可比（退 3）改成退 0", REPRO,
     _REPRO_INCOMPARABLE,
     _REPRO_INCOMPARABLE_MUTANT,
     "MUTRES04", "sentidb.mmcmd.repro", [T_R3]),

    ("R5 `--since/--until` 只过滤输出、不参与聚类", EVENTS,
     _EVENTS_WINDOW,
     _EVENTS_WINDOW_MUTANT,
     "MUTRES05", "sentidb.mmcmd.events", [T_W1]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R0 反向 canary：空变异（`aggregate.py` 只加注释）", AGGREGATE,
     _CANARY_SPOT,
     _CANARY_MUTANT,
     "MUTRESR0", "sentidb.mmcmd.aggregate", [T_CANARY]),
]


# ============================================================================
# 跑
# ============================================================================

def _run(command, timeout=1800, env=None):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, env=env)


def _pythonpath_env():
    """子进程的环境：**本工作区的 `src` 排在最前**（理由同既有的几个变异脚本）。

    `import sentidb` 会按机器的安装方式解析：editable 安装指向**原仓库**，于是干净
    `git archive` 副本里的 canary 会去 import 原仓库（源码里当然没有变异标记）⇒
    "变异有没有被加载"量到的是另一棵树。另外钉死 `HF_HUB_OFFLINE=1`：夹具里用到语义
    向量时**不许去网上找模型**（离线跑才可复现，也不会把测试卡在网络上）。
    """
    src = os.path.join(ROOT, "src")
    existing = os.environ.get("PYTHONPATH") or ""
    value = src if not existing else src + os.pathsep + existing
    env = {**os.environ, "PYTHONPATH": value, "PYTHONDONTWRITEBYTECODE": "1"}
    env.setdefault("HF_HUB_OFFLINE", "1")
    return env


def _purge_bytecode(relative: str) -> None:
    """删掉这个源文件对应的 `.pyc`。

    变异**刚写完源码**，任何现存的 pyc 都是陈旧的；而 CPython 只在 `源 mtime + 源大小` 与
    pyc 头里记的**同时**不符时才重编译——等长变异 + 同一整秒的 mtime 会让它把旧字节码当
    有效的（实测过）。所以这里直接删，`_canary` 再断言"它不存在"。
    """
    source = os.path.join(ROOT, relative)
    cache_dir = os.path.join(os.path.dirname(source), "__pycache__")
    stem = os.path.splitext(os.path.basename(source))[0]
    if not os.path.isdir(cache_dir):
        return
    for name in os.listdir(cache_dir):
        if name.startswith(stem + ".") and name.endswith(".pyc"):
            os.unlink(os.path.join(cache_dir, name))


def _collected_ok(stdout: str) -> bool:
    """pytest 真的跑到用例了吗（`no tests ran` / 收集期出错不许被当成 KILLED）。"""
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
    if not isinstance(old, Anchor):
        raise AssertionError(f"{name}: 锚点没取到（`--check` 里逐条说明了原因）")
    path = os.path.join(ROOT, relative)
    original = _read(path)
    newline = "\r\n" if "\r\n" in original else "\n"
    normalized = original.replace("\r\n", "\n")      # 锚点按 `\n` 取，匹配前先规整
    if normalized.count(old) != 1:
        raise AssertionError(f"{name}: 锚点在原文里出现 {normalized.count(old)} 次")
    mutated = normalized.replace(old, new)
    assert mutated != normalized, f"{name}: 变异没有改动任何字节"
    io.open(path, "w", encoding="utf-8", newline="").write(mutated.replace("\n", newline))
    _purge_bytecode(relative)
    return path, original


def _canary(module, marker):
    """加载到的模块**真的带着这处变异**，而且**来自本工作区的 `src`**。

    只查输出里含 `src/sentidb` 是一条**恒真**的出处判定（editable 安装的原仓库也含它）。
    所以：模块文件必须在 `ROOT/src` 下、源码里必须有变异标记，且 `PYTHONPATH` 顶到那棵树。
    """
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


def _selected(prefixes):
    """前缀匹配：**标题与标记都认**（`R1` 与 `MUTRES01` 选中的是同一条）。"""
    items = MUTANTS + REVERSE
    if not prefixes:
        return items
    return [item for item in items
            if any(item[0].startswith(prefix) or item[4].startswith(prefix)
                   for prefix in prefixes)]


def _prefixes_of(argv):
    """`R1` / `--only R1` / `--only=R1` 三种写法都收（其余 `--` 开头的一律拒收）。"""
    prefixes: list[str] = []
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--only":
            index += 1                                  # 它的值在下一轮当普通前缀收
            continue
        if item.startswith("--only="):
            prefixes.append(item.split("=", 1)[1])
            index += 1
            continue
        if item.startswith("--"):
            raise SystemExit(f"不认识的选项：{item}（只认 --check / --only）")
        prefixes.append(item)
        index += 1
    return prefixes


def _print_anchor(old) -> None:
    """把锚点**按源码行号**印出来（报告里贴的就是这一段）。"""
    if not isinstance(old, Anchor):
        print(f"     ⌐ 锚点没取到 —— {ANCHOR_NOTES[-1] if ANCHOR_NOTES else '原因未知'}")
        return
    print(f"     ⌐ 锚点 {old.where}")
    for offset, line in enumerate(str(old).split("\n")):
        print(f"     {old.first_line + offset:>5}| {line}")


def _check():
    """只核锚点：不动任何字节、也不调 git。返回进程退出码。"""
    problems = []
    for item in MUTANTS + REVERSE:
        name, relative, old, new, marker, _module, _tests = item
        text = _source(relative)
        count = text.count(old) if isinstance(old, str) else 0
        issues = gate_problems(name, old, new)
        marked = isinstance(new, str) and marker in new
        stale = count != 1 or bool(issues) or not marked or not isinstance(old, Anchor)
        print(f"{'BAD' if stale else 'OK '} {name}: "
              f"锚点 {count} 次、变异{'有' if not issues else '**没有**'}改动、"
              f"标记{'在' if marked else '**不在**'}")
        _print_anchor(old)
        if stale:
            problems.append(name)
    if problems:
        print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
        for note in ANCHOR_NOTES:
            print(f"   · {note}")
        return 1
    print(f"\nOK  {len(MUTANTS)} 条真变异 + {len(REVERSE)} 条反向 canary：锚点全部恰好 1 次命中、"
          f"标记都在、变异体都真的改代码（canary 只加注释，闸门豁免）")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check" in argv:                              # 只核锚点（不动任何字节）
        return _check()

    prefixes = _prefixes_of(argv)
    selected = _selected(prefixes)
    if not selected:
        print(f"!! 没有一条变异匹配 {prefixes}")
        return 2

    files = sorted({item[1] for item in MUTANTS + REVERSE})
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    # 预检：所有锚点都必须**恰好出现一次**——在动任何一个字节之前先全查一遍
    for item in selected:
        name, relative, old, _new, _marker, _module, _tests = item
        assert isinstance(old, Anchor), f"{name}: 锚点没取到（先跑 --check）"
        text = _source(relative)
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
                print(f"SURVIVED {name} —— 目标用例没杀（要换落点或复核判据）")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)
            restored = _read(path)
            assert restored == original, f"{name}: 还原后字节不同（{path}）"
            _purge_bytecode(_relative)
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem

    killed = sum(1 for _name, status in results if status == "KILLED")
    print(f"\n{killed} / {len(results)} 条被杀；"
          f"存活/异常：{[name for name, status in results if status != 'KILLED']}")
    # **两个方向都要对**：变异体必须**被杀**，反向 canary 必须**活下来**。
    dead = {name for name, status in results if status == "KILLED"}
    alive = {name for name, status in results if status == "SURVIVED"}
    broken = [name for name, status in results if status not in ("KILLED", "SURVIVED")]
    missing = ([item[0] for item in selected if item in MUTANTS and item[0] not in dead]
               + [item[0] for item in selected if item in REVERSE and item[0] not in alive])
    if missing or broken:
        print(f"!! 应当被杀却存活 / canary 应当存活却被杀 / 运行异常：{missing + broken}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
