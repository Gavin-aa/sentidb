"""线 6 / T-d（命令层鉴权骨架，`cli.py`）的变异测量。

**为什么要有这个脚本**：T-d 把鉴权门挂在**唯一的库打开入口**上，于是"漏拦"不再是显式的
`if` 写错，而是**结构**：哪个 handler 自己 `MultiModelStore(...)`，那条命令就匿名可用，
而它照样能跑、照样退 0。这二十条锚点钉的是同一件事的六个面：

* **门本身**（A01 整块拆掉）——`test_unlogged_mm_commands_are_refused…` 必须红；
* **绕过门的唯一入口**（A02 某个 handler 自己开库）——**结构**判据（AST 数构造发生在哪个
  函数）必须红；行为判据通常也会红，但只有结构判据对"那条命令的其它用例全绿"的情形也有效；
* **命令表**（A03 某条 mm-* 少 `--app-db`）——注册表驱动的判据必须红；
* **两条 admin 规则**（A04 `--init` 豁免没了 / A05 不判角色 / A06 允许删最后一个 admin）——
  对应的三条用例必须红。
* **T-j 的十条**（A11 `--list` 漏过滤 / A12 "改"不落新版本 / A13 `who` 取自自报通道 /
  A14 `mm-info` 复用 `info` 的 handler / A15 索引数恒 0 / A16 `audit.principal_id` 错位 /
  A17 `--approve` 不写 audit / A18 `live_rows` 退回懒建段 / A19 失败分支不写审计 /
  A20 抓取失败也写审计）——钉的是 P11a、P12 的正断言、
  审计的身份来源与覆盖面、`mm-info` 的库域与只读性。

每条变异体带一个唯一标记（`MUTA0n` / `MUTR01`），改完先在子进程里 `import sentidb.cli`、
从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`（必须是工作区那份
`src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码（G66 的纪律）。

用法：`python scripts/mutation_line6_authz.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；**跑变异时**才有那道 git 闸门（被改的源文件必须在 git 里干净——用 `git diff --quiet HEAD`，**staged 改动也看得见**）。

⚠️ **不许**在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改 `src/sentidb/cli.py`**、
逐条跑点名用例、最后在 `finally` 里还原；中途被打断要 `git checkout -- src/sentidb/cli.py`。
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
APP = "src/sentidb/appdb.py"
MM = "src/sentidb/multimodel.py"

T_GATE = ("tests/test_authz.py::"
          "test_unlogged_mm_commands_are_refused_with_the_next_step")
T_STRUCT = ("tests/test_authz.py::"
            "test_the_only_place_that_constructs_a_multimodel_store_is_the_entry")
T_APPDB = "tests/test_authz.py::test_every_mm_command_takes_app_db"
T_INIT = "tests/test_authz.py::test_mm_account_init_is_the_only_login_free_path"
T_USER = "tests/test_authz.py::test_mm_account_admin_modes_refuse_a_user"
T_LAST = ("tests/test_authz.py::"
          "test_removing_the_last_admin_is_a_usage_error_and_the_row_stays")
T_REMOVE_MISSING = ("tests/test_appdb.py::"
                    "test_resolve_principal_refuses_a_numeric_id_that_does_not_exist")
T_MODES = "tests/test_authz.py::test_mm_account_modes_are_mutually_exclusive"
T_NAMES = "tests/test_authz.py::test_account_names_are_bounded"
T_STORE = "tests/test_authz.py::test_a_wrong_store_path_is_refused_and_never_created"
#: T-j（权限矩阵 + mm-info + audit + P11a/P12）的四个目标用例
T_P11A = ("tests/test_workspace.py::"
          "test_list_shows_main_own_and_shared_but_never_another_private")
T_P12 = ("tests/test_corpus_cli.py::"
         "test_p12_the_update_moves_no_member_row_and_the_owner_reads_the_new_body")
T_INFO = ("tests/test_authz.py::"
          "test_mm_info_reports_every_field_and_is_not_the_info_handler")
T_AUDIT = ("tests/test_authz.py::"
           "test_audit_who_comes_from_the_session_and_all_nine_columns_are_filled")
#: 复审 R9 / R3 的两个目标用例（approve 的 audit、空库不懒建段）
T_R9 = ("tests/test_authz.py::"
        "test_r9_approve_writes_an_audit_row_that_survives_the_applicant")
T_R3 = ("tests/test_authz.py::"
        "test_r3_mm_info_does_not_lazy_create_row_segments_on_an_empty_store")
#: R15 的失败分支两个方向：提交后失败必须写 / 抓取失败不许写
T_R15A = ("tests/test_authz.py::"
          "test_r15_a_failure_after_the_corpus_commit_still_writes_audit")
T_R15B = ("tests/test_authz.py::"
          "test_r15_a_fetch_failure_before_the_commit_writes_no_audit")

# 锚点：**逐字**从源文件抄下来的（脚本开工前会核每条恰好出现一次）
_GATE = '    _require_identity(path, store=getattr(args, "store", None))'
_BYPASS = ('    store = _open_mm_store(args)\n'
           '    try:\n'
           '        head = store.head')
_APP_DB = ('    p_mm.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)\n'
           '    p_mm.add_argument("--workspace", default=None, metavar="WS_ID",\n'
           '                      help=_MM_HYBRID_WORKSPACE_HELP)\n'
           '    p_mm.add_argument("--follower", required=True, '
           'help="关注者 id（图那一侧的起点）")')
_INIT_EXEMPT = ('    if args.init is not None:\n'
                '        if args.role is not None:')
_ROLE_GATE = ('    role = None if row is None else str(row["role"])\n'
              '    if row is None or role != "admin":')
_LAST_ADMIN = '            if admins <= 1:'
_PRINCIPAL_EXISTS = ('    row = conn.execute("SELECT 1 FROM principal WHERE id = ?", '
                    '(principal_id,)).fetchone()\n'
                    '    if row is None:\n'
                    '        raise UsageError(')
_MODES = ('    if len(modes) > 1:\n'
          '        # **不挑优先级**：静默忽略用户明确给出的参数，等于让他以为做了两件事。\n'
          '        raise UsageError(\n'
          '            f"mm-account 的模式只能选一个：收到 {\' / \'.join(modes)}"')
_NAME_LENGTH = '    if len(account) > ACCOUNT_NAME_MAX:'
_STORE_EXISTS = '    if not Path(store).is_dir():'

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("A01 身份门整块拆掉（mm-* 匿名可用）", CLI,
     _GATE,
     '    pass  # MUTA01 门拆掉', 
     "MUTA01", "sentidb.cli", [T_GATE]),

    ("A02 mm-history 自己开库（绕过唯一入口与鉴权门）", CLI,
     _BYPASS,
     '    store = multimodel.MultiModelStore(args.store)  # MUTA02 绕过入口\n'
     '    try:\n'
     '        head = store.head',
     "MUTA02", "sentidb.cli", [T_STRUCT, T_GATE]),

    ("A03 mm-hybrid 少 --app-db（session 定位不到）", CLI,
     _APP_DB,
     '    # MUTA03 少 --app-db\n'
     '    p_mm.add_argument("--workspace", default=None, metavar="WS_ID",\n'
     '                      help=_MM_HYBRID_WORKSPACE_HELP)\n'
     '    p_mm.add_argument("--follower", required=True, '
     'help="关注者 id（图那一侧的起点）")',
     "MUTA03", "sentidb.cli", [T_APPDB]),

    ("A04 去掉 --init 豁免（引导完谁都进不来）", CLI,
     _INIT_EXEMPT,
     '    if args.init is not None and False:  # MUTA04 去掉 --init 豁免\n'
     '        if args.role is not None:',
     "MUTA04", "sentidb.cli", [T_INIT]),

    ("A05 不判角色（user 也能 --add / --list / --remove）", CLI,
     _ROLE_GATE,
     '    if False:  # MUTA05 不判角色',
     "MUTA05", "sentidb.cli", [T_USER]),

    ("A06 允许删最后一个 admin（库永久只能读）", CLI,
     _LAST_ADMIN,
     '            if False:  # MUTA06 不判最后一个 admin',
     "MUTA06", "sentidb.cli", [T_LAST]),

    ("A07 数字 id 不查存在性（`--remove 999` 拿到不存在的 id）", APP,
     _PRINCIPAL_EXISTS,
     '    row = conn.execute("SELECT 1 FROM principal WHERE id = ?", '
     '(principal_id,)).fetchone()  # MUTA07\n'
     '    if False:\n'
     '        raise UsageError(',
     "MUTA07", "sentidb.appdb", [T_REMOVE_MISSING]),

    ("A08 模式不互斥（`--add dave --remove bob` 静默只加 dave）", CLI,
     _MODES,
     '    if False:  # MUTA08 模式不互斥\n'
     '        raise UsageError(\n'
     '            f"mm-account 的模式只能选一个：收到 {\' / \'.join(modes)}"',
     "MUTA08", "sentidb.cli", [T_MODES]),

    ("A09 账号名不判长度（300 字照收，撑破 `--list`）", APP,
     _NAME_LENGTH,
     '    if False:  # MUTA09 不判长度',
     "MUTA09", "sentidb.appdb", [T_NAMES]),

    ("A10 不查 `--store` 是否存在（顺手建空目录）", CLI,
     _STORE_EXISTS,
     '    if False:  # MUTA10 不查 store 存在性',
     "MUTA10", "sentidb.cli", [T_STORE]),

    # ---- T-j：权限矩阵 + mm-info + audit + P11a/P12 ----

    ("A11 P11a：`--list` 去掉可见性过滤（别人的 private 区也列出来）", APP,
     '        "WHERE (owner = ? OR visibility = ?) AND store_id = ? ORDER BY created_at, ws_id",',
     '        "WHERE (owner = ? OR ? LIKE \'%\') AND store_id = ? ORDER BY created_at, ws_id",  # MUTA11',
     "MUTA11", "sentidb.appdb", [T_P11A]),

    ("A12 P12：`mm-corpus-update` 不落新版本（只断 member 不变的实现会活）", CLI,
     '            try:\n'
     '                seq, raw_len = _corpus_fetch_and_ingest(\n'
     '                    store, key, task_key, strict_fields=args.strict_fields,\n'
     '                    ignored_out=ignored)',
     '            try:\n'
     '                if mode == "update":  # MUTA12\n'
     '                    seq, raw_len = int(store.head), 0\n'
     '                else:\n'
     '                    seq, raw_len = _corpus_fetch_and_ingest(\n'
     '                        store, key, task_key, strict_fields=args.strict_fields,\n'
     '                        ignored_out=ignored)',
     "MUTA12", "sentidb.cli", [T_P12]),

    ("A13 audit.who 取自自报/非会话输入（不是 principal.name 快照）", CLI,
     '    who = appdb.principal_name(conn, session.principal_id)\n'
     '    if who is None:',
     '    who = str(getattr(session, "observed_by", "") or target_src_id\n'
     '              or target_kind or "unknown")  # MUTA13 自报通道\n'
     '    if who is None:',
     "MUTA13", "sentidb.cli", [T_AUDIT]),

    ("A14 mm-info 复用 info 的 handler（库域不同 ⇒ 必须红）", CLI,
     '    p_mm_info.set_defaults(handler=_cmd_mm_info)',
     '    p_mm_info.set_defaults(handler=_cmd_info)  # MUTA14 复用 info',
     "MUTA14", "sentidb.cli", [T_INFO]),

    ("A15 mm-info 的索引数恒 0（字段断言必须红）", CLI,
     '        indexes = sum(len(store.indexed_columns(kind)) for kind in kinds)',
     '        indexes = 0  # MUTA15 索引数恒 0',
     "MUTA15", "sentidb.cli", [T_INFO]),

    ("A16 audit 的 principal_id 写别人（可信的那一半错位）", CLI,
     '    appdb.record_audit(conn, who=who, principal_id=session.principal_id, cmd=command,',
     '    appdb.record_audit(conn, who=who, principal_id=session.principal_id + 1,  # MUTA16\n'
     '                       cmd=command,',
     "MUTA16", "sentidb.cli", [T_AUDIT]),

    # ---- 复审 R9 / R3（新一轮的判据各自也要有能杀的锚点） ----

    ("A17 `--approve` 不写 audit（申请人被删后那批语料没有 provenance）", CLI,
     '        _audit(conn, session, "mm-request --approve",\n'
     '               target_kind=str(request_row["kind"]),\n'
     '               target_src_id=str(request_row["src_id"]), seq=seq, affected_rows=1,\n'
     '               note=f"request_id={rid} 申请人={applicant}（流程 C）")',
     '        pass  # MUTA17 approve 不写 audit',
     "MUTA17", "sentidb.cli", [T_R9]),

    ("A18 `live_rows` 退回 `_rows_of`（mm-info 在空库上懒建 0 字节段）", MM,
     "        segment, opened = self._row_segment_for_visibility(name)",
     "        segment, opened = self._rows_of(name), False  # MUTA18 懒建空段",
     "MUTA18", "sentidb.multimodel", [T_R3]),

    # ---- 复审 R15：approve 失败分支的两个方向 ----

    ("A19 `--approve` 失败分支不写审计（提交后失败丢 provenance）", CLI,
     '    if seq is None or int(seq) < 1:\n        # `seq=0` / 负数 / 悬空值不是**合法提交号**（`seq=0` 只留给迁移基线）：那种行\n        # 没有"语料已经提交"这个事实，不该冒充提交级审计（备份/还原/手工 SQL 的 fail-closed）。\n        return\n    rid = int(request_row["id"])',
     '    return  # MUTA19 失败分支一律不写审计\n'
     '    rid = int(request_row["id"])',
     "MUTA19", "sentidb.cli", [T_R15A]),

    # T-21 改了口径：抓取就失败**也留一条**审计（`outcome='failed'` + `seq IS NULL`）。
    # 这条变异体于是改成"给它一个**提交号**"——那才把状态迁移冒充成提交级审计。
    ("A20 `--approve` 的抓取失败审计冒充提交级（给它一个 seq）", CLI,
     '                   target_src_id=str(request_row["src_id"]), seq=None,',
     '                   target_src_id=str(request_row["src_id"]), seq=1,  # MUTA20',
     "MUTA20", "sentidb.cli", [T_R15B]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（cli.py 只加注释）", CLI,
     "def _open_mm_store(args: argparse.Namespace, *, recover: str = \"truncate\"):",
     "# MUTR01 反向 canary：这一行什么都不改\n"
     "def _open_mm_store(args: argparse.Namespace, *, recover: str = \"truncate\"):",
     "MUTR01", "sentidb.cli", ["tests/test_authz.py"]),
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
            # R15：**不写**新的 .pyc（读旧的那半由下面两道闸负责）
            "PYTHONDONTWRITEBYTECODE": "1"}


def _purge_bytecode(relative: str) -> None:
    """删掉这个源文件对应的 `.pyc`（`__pycache__/<stem>.*.pyc`）。

    变异**刚写完源码**，任何现存的 pyc 都是陈旧的；而 CPython 只在
    `源 mtime + 源大小` 与 pyc 头里记的**同时**不符时才重编译——等长变异 + 同一整秒
    的 mtime 会让它把旧字节码当有效的（实测过）。所以这里直接删，`_canary` 再断言
    "它不存在"。
    """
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
    """G66 的读数：加载到的模块**真的带着这处变异**，而且**来自本工作区的 `src`**。

    只查输出里含 `src/sentidb` 是一条**恒真**的出处判定（editable 安装的原仓库也
    含它）。所以：模块文件必须在 `ROOT/src` 下、源码里必须有变异标记，且
    `PYTHONPATH` 顶到那棵树。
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
                print(f"[KILLED] {name} —— {target.stdout.strip().splitlines()[-1]}")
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
    # **两个方向都要对**：变异体必须**被杀**（否则那条判据分不出它），反向 canary 必须
    # **活下来**（否则"全杀"只是把什么都弄红了）。把 canary 也算进"必须被杀"里，
    # 这条闸门会**永远非零退出**——一个永远失败的闸门和一个永远绿的闸门一样没用。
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
