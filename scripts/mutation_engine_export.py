"""子项目 1.5（三条「引擎已在、只差接线」的命令）的变异测量：**25 条真变异 + 1 条反向 canary**。

**为什么不并进别的脚本**：本轮的三个命令是**一条门面**（`mm-snapshot` / `mm-stats` /
`mm-config`），全部锚在 `src/sentidb/cli.py`；而 `mutation_three_models_export.py` 的自述是
"三模型的独立出口（`mm-vector` / `mm-graph`）"，并进去会让"一个脚本 = 一件事"的边界消失。

## 每个面各钉什么

* **S（`mm-snapshot`，10 条）**：
  * MS01 不判空 ⇒ 引擎抛 `ValueError` ⇒ **1**（判据要 **3**）；
  * MS02 `--force` 不清空 ⇒ 同样落到引擎的 1；
  * MS03/MS04/MS05 三道**路径闸**（同一目录 / 源库祖先 / 源库内部）各自失效 ⇒
    `--force` 会删源库或往源库里写快照（判据 S4 带 `--force`，否则"非空"那道闸会
    替它们报 3 ⇒ 恒真）；
  * MS06 "目标是文件"那道闸失效 ⇒ 引擎的 `ValueError` ⇒ 1；
  * MS07 不接 `RuntimeError`（在快照上再快照）⇒ 异常穿出 `main()`（判据 S7 直接禁止）；
  * MS08 先开库再判 `--out` ⇒ 顺序判据 S8 报的是"store 不存在"的 1；
  * MS09 用**源库的** `store_id` 冒充快照的 / MS10 不提示"快照是另一个库身份"
    ⇒ S9（快照换了路径就换了身份，而 `app.db` 的 session 绑的是身份）。
* **T（`mm-stats`，8 条）**：
  * MT01 `--kind` 不过滤 / MT02 未知 kind 当"全部" ⇒ 列直方图混 kind、退出码 0；
  * MT03 死行数写死 0 / MT06 `n_deleted` 写死 0 ⇒ T1 的"两个数都要动"只剩一个动；
  * MT04 默认形态混一行 JSON ⇒ T4（`D-67` 的纪律）；
  * MT05 `--commits` 打裸 epoch ⇒ T3 与 `mm-history` 逐字不同；
  * MT07 统计采集走**可写**句柄 ⇒ T5（空库上懒建 6 个 0 字节 `<kind>.rows`，R3 同一个洞）；
  * MT08 `range(1, head)` ⇒ T7（`head=1` 打出空表）。
* **C（`mm-config`，7 条）**：
  * MC01 不判 admin ⇒ 普通用户能改自己的配额；
  * MC02 未知键照写 / MC03 坏值兜底成 0 ⇒ C3 / C4；
  * MC04 `--list` 少打一个键 ⇒ C5；
  * MC05 不判"恰好一个模式" ⇒ C6；
  * MC06 `--set` 不写审计 / MC07 `--list` 也写审计 ⇒ C7（两个方向都要钉）。

**MXR01** 是反向 canary（`cli.py` 里只加一句注释）：它**必须存活**——否则"全杀"只是把
所有东西都弄红了，那种测量不证明任何判据存在。

每条变异体带一个唯一标记（`MS01` … `MC07` / `MXR01`），改完先在子进程里 `import` 目标
模块、从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`（必须是工作区那份
`src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码（G66 的纪律）。

用法：`python scripts/mutation_engine_export.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；**跑变异时**才有那道 git 闸门
（被改的源文件必须在 git 里干净——用 `git diff --quiet HEAD`，**staged 改动也看得见**）。

⚠️ **不许**在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改**
`src/sentidb/cli.py`、逐条跑点名用例、最后在 `finally` 里还原；中途被打断要
`git checkout -- src/sentidb/cli.py`。
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys

from mutation_anchors import clean_tree_problem, gate_problems  # --check 严格闸门：去注释/空白后必须真的不同（反向 canary 按名字豁免）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

CLI = "src/sentidb/cli.py"

# ---- 目标用例（名字与 `tests/test_engine_export.py` 里的函数逐字一致）----
T_S1 = "tests/test_engine_export.py::test_s1_snapshot_reopens_with_the_same_structure"
T_S3 = "tests/test_engine_export.py::test_s3_a_non_empty_out_is_refused_and_touches_nothing"
T_S4 = "tests/test_engine_export.py::test_s4_the_target_guards"
T_S6 = "tests/test_engine_export.py::test_s6_force_replaces_everything_in_the_target"
T_S7 = "tests/test_engine_export.py::test_s7_snapshot_of_a_snapshot_is_a_data_state_error"
T_S8 = "tests/test_engine_export.py::test_s8_out_is_checked_before_the_store_is_opened"
T_S9 = "tests/test_engine_export.py::test_s9_the_snapshot_says_it_is_another_library_identity"
T_T1 = "tests/test_engine_export.py::test_t1_deleting_one_entity_moves_both_numbers"
T_T2 = "tests/test_engine_export.py::test_t2_kind_filters_only_the_histograms"
T_T3 = "tests/test_engine_export.py::test_t3_commits_agree_with_mm_history_row_by_row"
T_T4 = "tests/test_engine_export.py::test_t4_json_and_default_forms_are_mutually_exclusive"
T_T5 = "tests/test_engine_export.py::test_t5_an_empty_library_is_all_zeros_and_creates_no_file"
T_T6 = "tests/test_engine_export.py::test_t6_the_readings_agree_with_the_engine"
T_T7 = "tests/test_engine_export.py::test_t7_the_commit_table_has_one_row_per_commit"
T_C1 = "tests/test_engine_export.py::test_c1_a_changed_threshold_takes_effect_immediately"
T_C2 = "tests/test_engine_export.py::test_c2_both_modes_are_admin_only"
T_C3 = "tests/test_engine_export.py::test_c3_an_unknown_key_lists_the_five_available_ones"
T_C4 = "tests/test_engine_export.py::test_c4_a_non_integer_or_out_of_range_value_is_refused"
T_C5 = "tests/test_engine_export.py::test_c5_list_shows_exactly_the_five_keys_in_declaration_order"
T_C6 = "tests/test_engine_export.py::test_c6_exactly_one_mode"
T_C7 = "tests/test_engine_export.py::test_c7_set_writes_one_audit_row_and_list_writes_none"

# 锚点：**逐字**从源文件抄下来的（脚本开工前会核每条恰好出现一次）
# ---- S：`mm-snapshot` ----
_EMPTY_CHECK = ('    if target.is_dir() and any(target.iterdir()):\n'
                '        if not args.force:\n'
                '            raise UsageError(\n')
_FORCE_CLEAR = ('        shutil.rmtree(target)\n'
                '        print(f"# --force：已清空目标目录 {target}")')
_SAME_DIR = ('    if target == source:\n'
             '        raise UsageError(\n'
             '            f"--out 与 --store 是同一个目录：{target} —— 快照要写进**另一个**目录"\n'
             '            "（写进自己会得到一个自己套自己的库）")')
_ANCESTOR = ('    if source.is_relative_to(target):\n'
             '        raise UsageError(\n'
             '            f"--out 是源库的**祖先目录**：{target} 包含 {source} —— 拒绝'
             '（`--force` 会把"\n'
             '            "源库整个删掉）")')
_INSIDE = ('    if target.is_relative_to(source):\n'
           '        raise UsageError(\n'
           '            f"--out 在源库**内部**：{target} 在 {source} 里面 —— 拒绝（快照文件会混进"\n'
           '            "源库的提交点视野，下次开库就不再是任何一笔提交的一致状态）")')
_IS_FILE = ('    if target.exists() and not target.is_dir():\n'
            '        raise UsageError(\n'
            '            f"--out 已存在且不是一个目录：{target} —— 快照要么写进一个新目录，要么写进"\n'
            '            "一个**空**目录")')
_RUNTIME_ERROR = '        except RuntimeError as exc:'
_SNAPSHOT_START = ('    target = Path(args.out).expanduser().resolve()\n'
                   '    source = Path(args.store).expanduser().resolve()')
_SNAPSHOT_ID = ('    print(f"# 快照 store_id：{target_key}（与源库的 {source_key} **不同**——"\n'
                '          "store_id 按库的绝对路径算）")')
_ID_HINT = ('    print("# 用它：要么把整个目录放回 --store 的原路径，要么配一个新的 app.db"\n'
            '          "（`mm-account --init` + `mm-login`）——同一个 app.db 的 session 绑的是"\n'
            '          "**库身份**，打不开另一个 store_id")')
_CANARY_SPOT = 'def _cmd_mm_snapshot(args: argparse.Namespace) -> int:'

# ---- T：`mm-stats` ----
_KIND_FILTER = '               if args.kind is None or kind == args.kind]'
_KIND_UNKNOWN = ('        if args.kind is not None and args.kind not in kinds:\n'
                 '            raise UsageError(\n'
                 '                f"--kind {args.kind} 不是这个库的一类：{library} 有的是 "\n')
_DEAD = '        dead = len(store.vector_dead_records())'
_JSON_HINT = '    print("# 机器可读形态加 --json（只输出 JSON；与上面的读数同一份）")'
_COMMIT_TIME = '            rows = [[str(seq), _fmt_time(at)] for seq, at in commits]'
_N_DELETED = '                "n_deleted": int(statistics.n_deleted),'
_READONLY_STORE = '    readonly = _open_mm_store(args, recover="report")'
_COMMIT_RANGE = '        for seq in range(1, head + 1):'

# ---- C：`mm-config` ----
_ADMIN_GATE = ('        _require_admin(conn, session.principal_id, command="mm-config",\n'
               '                       mode="--list" if has_list else "--set")')
_UNKNOWN_KEY = ('        if key not in appdb.CONFIG_DEFAULTS:\n'
                '            raise UsageError(\n')
_INT_PARSE = ('        try:\n'
              '            value = int(raw)\n'
              '        except (TypeError, ValueError):\n'
              '            raise UsageError(\n'
              '                f"{key} 的值必须是十进制整数：收到 {raw!r}（`config` 表只存整数文本，"\n'
              '                "坏值不会兜底成某个数）") from None')
_LIST_LOOP = ('            for key in appdb.CONFIG_DEFAULTS:\n'
              '                value = appdb.config_get(conn, key)')
_MODE_XOR = ('    if has_list == has_set:\n'
             '        raise UsageError(\n')
_SET_AUDIT = ('        _audit(conn, session, "mm-config --set", affected_rows=1,\n'
              '               note=f"{key}：{before} → {value}")')
_LIST_HINT = ('            print(f"# 共 {len(appdb.CONFIG_DEFAULTS)} 个键（`config` 表；"\n'
              '                  "只读，不写审计）")')

MUTANTS = [
    # ---- S：`mm-snapshot` ----
    ("MS01 不判空（让引擎抛 ⇒ 1 而不是 3）", CLI,
     _EMPTY_CHECK,
     '    if False:  # MS01 不判空、不清空\n'
     '        if not args.force:\n'
     '            raise UsageError(\n',
     "MS01", "sentidb.cli", [T_S3, T_S6]),

    ("MS02 `--force` 不清空目标（引擎抛 ⇒ 1）", CLI,
     _FORCE_CLEAR,
     '        print(f"# --force：已清空目标目录 {target}")  # MS02 不清空',
     "MS02", "sentidb.cli", [T_S6]),

    ("MS03 不判「--out 与 --store 同一目录」", CLI,
     _SAME_DIR,
     '    if False:  # MS03 不判同一目录\n'
     '        raise UsageError(\n'
     '            f"--out 与 --store 是同一个目录：{target} —— 快照要写进**另一个**目录"\n'
     '            "（写进自己会得到一个自己套自己的库）")',
     "MS03", "sentidb.cli", [T_S4]),

    ("MS04 不判「--out 是源库祖先」（--force 会删源库）", CLI,
     _ANCESTOR,
     '    if False:  # MS04 不判祖先\n'
     '        raise UsageError(\n'
     '            f"--out 是源库的**祖先目录**：{target} 包含 {source} —— 拒绝'
     '（`--force` 会把"\n'
     '            "源库整个删掉）")',
     "MS04", "sentidb.cli", [T_S4]),

    ("MS05 不判「--out 在源库内部」（快照混进源库）", CLI,
     _INSIDE,
     '    if False:  # MS05 不判内部\n'
     '        raise UsageError(\n'
     '            f"--out 在源库**内部**：{target} 在 {source} 里面 —— 拒绝（快照文件会混进"\n'
     '            "源库的提交点视野，下次开库就不再是任何一笔提交的一致状态）")',
     "MS05", "sentidb.cli", [T_S4]),

    ("MS06 不判「--out 已存在的文件」", CLI,
     _IS_FILE,
     '    if False:  # MS06 不判「是文件」\n'
     '        raise UsageError(\n'
     '            f"--out 已存在且不是一个目录：{target} —— 快照要么写进一个新目录，要么写进"\n'
     '            "一个**空**目录")',
     "MS06", "sentidb.cli", [T_S4]),

    ("MS07 不接 `RuntimeError`（在快照上再快照 ⇒ 异常穿出 main）", CLI,
     _RUNTIME_ERROR,
     '        except ZeroDivisionError as exc:  # MS07 不接 RuntimeError',
     "MS07", "sentidb.cli", [T_S7]),

    ("MS08 先开库再判 `--out`（顺序反了）", CLI,
     _SNAPSHOT_START,
     '    _open_mm_store(args).close()  # MS08 先开库再判 --out\n'
     '    target = Path(args.out).expanduser().resolve()\n'
     '    source = Path(args.store).expanduser().resolve()',
     "MS08", "sentidb.cli", [T_S8]),

    ("MS09 用**源库的** store_id 冒充快照的", CLI,
     _SNAPSHOT_ID,
     '    print(f"# 快照 store_id：{source_key}（与源库的 {source_key} **不同**——"'
     '  # MS09 源库 id 冒充\n'
     '          "store_id 按库的绝对路径算）")',
     "MS09", "sentidb.cli", [T_S9]),

    ("MS10 不提示「快照是另一个库身份」（两条出路都不说）", CLI,
     _ID_HINT,
     '    pass  # MS10 不提示快照是另一个库身份',
     "MS10", "sentidb.cli", [T_S9]),

    # ---- T：`mm-stats` ----
    ("MT01 `--kind` 不过滤列直方图", CLI,
     _KIND_FILTER,
     '               if True]  # MT01 不过滤',
     "MT01", "sentidb.cli", [T_T2]),

    ("MT02 未知 kind 当「全部」（退 0 而不是 3）", CLI,
     _KIND_UNKNOWN,
     '        if False:  # MT02 未知 kind 当全部\n'
     '            raise UsageError(\n',
     "MT02", "sentidb.cli", [T_T2]),

    ("MT03 死行数写死 0（两个数只动一个）", CLI,
     _DEAD,
     '        dead = 0  # MT03 死行数写死',
     "MT03", "sentidb.cli", [T_T1, T_T6]),

    ("MT04 默认形态混一行 JSON", CLI,
     _JSON_HINT,
     '    print(json.dumps({"head": head}, sort_keys=True))  # MT04 默认形态混 JSON',
     "MT04", "sentidb.cli", [T_T4]),

    ("MT05 `--commits` 打裸 epoch（与 mm-history 不一致）", CLI,
     _COMMIT_TIME,
     '            rows = [[str(seq), str(at)] for seq, at in commits]  # MT05 裸 epoch',
     "MT05", "sentidb.cli", [T_T3]),

    ("MT06 `n_deleted` 写死 0", CLI,
     _N_DELETED,
     '                "n_deleted": 0,  # MT06 n_deleted 写死',
     "MT06", "sentidb.cli", [T_T1]),

    ("MT07 统计采集走**可写**句柄（空库上懒建空段）", CLI,
     _READONLY_STORE,
     '    readonly = _open_mm_store(args)  # MT07 统计走可写句柄',
     "MT07", "sentidb.cli", [T_T5]),

    ("MT08 `range(1, head)`（head=1 打出空表）", CLI,
     _COMMIT_RANGE,
     '        for seq in range(1, head):  # MT08 off-by-one',
     "MT08", "sentidb.cli", [T_T7]),

    # ---- C：`mm-config` ----
    ("MC01 不判 admin", CLI,
     _ADMIN_GATE,
     '        pass  # MC01 不判 admin',
     "MC01", "sentidb.cli", [T_C2]),

    ("MC02 未知键照写", CLI,
     _UNKNOWN_KEY,
     '        if False:  # MC02 未知键照写\n'
     '            raise UsageError(\n',
     "MC02", "sentidb.cli", [T_C3]),

    ("MC03 坏值兜底成 0", CLI,
     _INT_PARSE,
     '        try:\n'
     '            value = int(raw)\n'
     '        except (TypeError, ValueError):\n'
     '            value = 0  # MC03 坏值兜底成 0',
     "MC03", "sentidb.cli", [T_C4]),

    ("MC04 `--list` 少打一个键", CLI,
     _LIST_LOOP,
     '            for key in list(appdb.CONFIG_DEFAULTS)[:-1]:  # MC04 少打一个键\n'
     '                value = appdb.config_get(conn, key)',
     "MC04", "sentidb.cli", [T_C5]),

    ("MC05 不判「--list 与 --set 恰好一个」", CLI,
     _MODE_XOR,
     '    if False:  # MC05 不判模式\n'
     '        raise UsageError(\n',
     "MC05", "sentidb.cli", [T_C6]),

    ("MC06 `--set` 不写审计", CLI,
     _SET_AUDIT,
     '        pass  # MC06 不写审计',
     "MC06", "sentidb.cli", [T_C7]),

    ("MC07 `--list` 也写审计（读命令写审计）", CLI,
     _LIST_HINT,
     '            _audit(conn, session, "mm-config --list")  # MC07 读命令也写审计\n'
     '            conn.commit()\n'
     '            print(f"# 共 {len(appdb.CONFIG_DEFAULTS)} 个键（`config` 表；"\n'
     '                  "只读，不写审计）")',
     "MC07", "sentidb.cli", [T_C7]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（cli.py 只加注释）", CLI,
     _CANARY_SPOT,
     "# MXR01 反向 canary：这一行什么都不改\n"
     "def _cmd_mm_snapshot(args: argparse.Namespace) -> int:",
     "MXR01", "sentidb.cli", ["tests/test_engine_export.py"]),
]


def _run(command, timeout=1800, env=None):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, env=env)


def _pythonpath_env():
    """子进程的 `PYTHONPATH`：**本工作区的 `src` 排在最前**。

    `import sentidb` 会按机器的安装方式解析：editable 安装指向**原仓库**，于是干净
    `git archive` 副本里的 canary 会去 import 原仓库（源码里当然没有变异标记）⇒
    "变异有没有被加载"量到的是另一棵树。
    """
    src = os.path.join(ROOT, "src")
    existing = os.environ.get("PYTHONPATH") or ""
    value = src if not existing else src + os.pathsep + existing
    return {**os.environ, "PYTHONPATH": value,
            "PYTHONDONTWRITEBYTECODE": "1"}


def _purge_bytecode(relative: str) -> None:
    """删掉这个源文件对应的 `.pyc`（等长变异 + 同一整秒的 mtime 会让旧字节码被当有效）。"""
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


def _failure_detail(stdout: str) -> str:
    """失败消息里**最能说明问题**的那一行（不是 `1 failed in …`）。

    ⚠️ 纪律：`[KILLED]` 只说明"用例没绿"，不说明"判据咬住了这个变异"。所以把
    pytest 输出里**第一行** `E ` 开头（断言详情）的行带出来——崩杀（`TypeError` /
    `KeyError` / `NameError`）与语义杀（`AssertionError: …`）在这一行上分得开。
    """
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    for line in lines:
        if line.startswith("E "):
            return line[:220]
    for line in lines:
        if "AssertionError" in line:
            return line[:220]
    return lines[-1][:220] if lines else ""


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
    _purge_bytecode(relative)
    return path, original


def _canary(module, marker):
    """G66 的读数：加载到的模块**真的带着这处变异**，而且**来自本工作区的 `src`**。"""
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
        # **闸门必须会失败**：锚点过期/歧义、或变异等于原文（等价变异）一律非零退出 ——
        # 一个不会失败的闸门等于没有闸门。
        if problems:
            print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
            raise SystemExit(1)
        return

    files = sorted({item[1] for item in MUTANTS + REVERSE})
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    wanted = sys.argv[1:]
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    # 预检：所有锚点都必须**恰好出现一次**——在动任何一个字节之前先全查一遍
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
                print(f"[KILLED] {name} —— {_failure_detail(target.stdout)}")
            else:
                results.append((name, "SURVIVED"))
                print(f"[SURVIVED] {name} —— 目标用例没杀（G75：要用全量再复核）")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)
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
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    main()
