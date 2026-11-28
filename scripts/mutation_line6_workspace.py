"""线 6 / T-e（工作区，`appdb.py` + `cli.py`）的变异测量。

**为什么要有这个脚本**：T-e 往 `app.db` 里加了工作区与"当前工作区"这一层，它的判据几乎都是
**否定式**的（"不列别人的 private"、"建区不切过去"、"覆盖不写表"、"非 owner 不许改名"）——
否定式判据最容易被写成恒绿（少一个过滤、少一次权限判定、顺手多写一行，命令照样退 0）。
所以每条承重语义都要有一个**能杀的变异体**：

* `--list` 的可见性过滤（P11a）——去掉过滤 ⇒ `test_list_shows_main_own_and_shared…` 红；
* `--delete` 收掉指向该区的未决申请——不清 ⇒ `test_delete_cleans_members…` 红；
* 每人 20 区的阈值**从 `config` 读**——写死 ⇒ `test_the_21st_workspace_is_refused…` 红；
* `--create` **不**切当前区、`--select main` 真写 `NULL`——顺手切/写空串 ⇒ 对应用例红；
* `--list` 的规模写成 `COUNT(*)`（把 `op='remove'` 的行也数进去）⇒`test_list_size_counts_the_member_set` 红（跨 `at_seq` 那一档归 `tests/test_member.py` 的跨 head 判据，本用例对它零区分力）；
* `--workspace` **覆盖 ≠ 切换**（P12 的载体）——写回表 / 不过滤 ⇒ `test_the_workspace_override…` 红；
* 权限的两条边界：admin 不能替别人改名、普通 user 不能删别人的区；
* 寻址**只认 `ws_id`**——退回按名字找 ⇒ `test_workspace_targets_are_ws_ids…` 红；
* `main` 是主工作区的**哨兵**、不能当工作区名——不判 ⇒ 两个 `main` 用例红；
* **`--store` 必须存在**（D-52 ②）——不探 ⇒ `test_mm_workspace_probes_the_store…` 红；
* **换库后旧区不可寻址**（`store_id = 当前`）——不认 ⇒ `test_workspaces_are_scoped_to_the_current_store` 红；
* **admin 能读别人的 `private` 区**——去掉那一格 ⇒ `test_admin_can_read_anyones_private_workspace` 红；
* **当前指针不可读时**：`--list` 提示 + 查询文案给 `--select main` 出口——删掉 ⇒ `test_list_and_query_point_at_the_recovery_path…` 红；
* **取景告警走 stderr**（退出码仍 0）——写回 stdout ⇒ 同一条用例红；
* **跨库重名的文案要点名"另一个 store"**——退化成普通重名 ⇒ `test_a_name_used_in_another_store…` 红；
* **`main` 不是区**：改名/删除/共享它 ⇒ 3——去掉拦截 ⇒ `test_rename_delete_share_refuse_the_main_sentinel` 红。

每条变异体带一个唯一标记（`MUTW0n` / `MUTWR1`），改完先在子进程里 `import` 目标模块、
从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`（必须是工作区那份
`src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码（G66 的纪律）。

用法：`python scripts/mutation_line6_workspace.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；**跑变异时**才有那道 git 闸门
（被改的源文件必须在 git 里干净——用 `git diff --quiet HEAD`，**staged 改动也看得见**）。

⚠️ **不许**在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改 `src/`**、
逐条跑点名用例、最后在 `finally` 里还原；中途被打断要
`git checkout -- src/sentidb/appdb.py src/sentidb/cli.py`。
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

APP = "src/sentidb/appdb.py"
CLI = "src/sentidb/cli.py"

T_CREATE = ("tests/test_workspace.py::"
            "test_create_mints_ws_plus_eight_hex_and_does_not_switch_the_current_workspace")
T_LIST = ("tests/test_workspace.py::"
          "test_list_shows_main_own_and_shared_but_never_another_private")
T_SIZE = "tests/test_workspace.py::test_list_size_counts_the_member_set"
T_SELECT = ("tests/test_workspace.py::"
            "test_select_main_writes_null_and_list_marks_the_current_workspace")
T_PERM = ("tests/test_workspace.py::"
          "test_rename_and_share_are_owner_only_and_admin_may_delete_but_not_rename")
T_DELETE = ("tests/test_workspace.py::"
            "test_delete_cleans_members_current_pointers_and_rejects_open_requests")
T_LIMIT = ("tests/test_workspace.py::"
           "test_the_21st_workspace_is_refused_and_the_threshold_comes_from_config")
T_OVERRIDE = ("tests/test_workspace.py::"
              "test_the_workspace_override_filters_the_query_but_never_writes_the_table")
T_HYBRID = ("tests/test_workspace.py::"
            "test_mm_hybrid_accepts_the_same_workspace_override")
T_ADDRESS = ("tests/test_workspace.py::"
             "test_workspace_targets_are_ws_ids_and_names_do_not_address")
T_MAIN_NAME = ("tests/test_workspace.py::"
               "test_the_main_sentinel_can_neither_be_created_nor_renamed_to")
T_MAIN_API = ("tests/test_workspace.py::"
              "test_the_app_db_api_also_refuses_the_main_sentinel_name")
T_STORE_PROBE = ("tests/test_workspace.py::"
                 "test_mm_workspace_probes_the_store_before_touching_anything")
T_STORE_SCOPE = ("tests/test_workspace.py::"
                 "test_workspaces_are_scoped_to_the_current_store")
T_ADMIN_READ = ("tests/test_workspace.py::"
                "test_admin_can_read_anyones_private_workspace")
T_STALE = ("tests/test_workspace.py::"
           "test_list_and_query_point_at_the_recovery_path_when_the_pointer_is_unreadable")
T_MAIN_TARGET = ("tests/test_workspace.py::"
                 "test_rename_delete_share_refuse_the_main_sentinel")
T_DUPLICATE_STORE = ("tests/test_workspace.py::"
                     "test_a_name_used_in_another_store_is_refused_with_that_explanation")

# 锚点：**逐字**从源码抄下来的（脚本开工前会核每条恰好出现一次）
_LIST_SQL = ('        "SELECT ws_id, name, visibility, created_at, owner, store_id FROM workspace "\n'
             '        "WHERE (owner = ? OR visibility = ?) AND store_id = ? ORDER BY created_at, ws_id",\n'
             '        (pid, WORKSPACE_SHARED, store_id)).fetchall()')
_DELETE_REJECT = ('    target = str(row["ws_id"])\n'
                  '    _reject_open_requests_for(conn, [target], note=WORKSPACE_DELETED_NOTE)\n'
                  '    _delete_workspace_rows(conn, [target])')
_LIMIT = "    limit = config_int(conn, CONFIG_WORKSPACE_MAX_PER_PRINCIPAL)"
_CREATE_BRANCH = ('        ws_id = appdb.create_workspace(\n'
                  '            conn, principal_id, args.create, store_id=appdb.store_id(args.store),\n'
                  '            store_head=head)')
_SELECT_WRITE = ('        "INSERT INTO current_workspace(principal, ws_id) VALUES (?, ?) "\n'
                 '        "ON CONFLICT(principal) DO UPDATE SET ws_id = excluded.ws_id", (pid, target))')
_SIZE_SQL = "    return len(workspace_member_keys(conn, ws_id, as_of=as_of))"
_OVERRIDE_RESOLVE = ('    if target is not None:\n'
                     '        return appdb.resolve_workspace_target(\n'
                     '            conn, principal_id, target, admin=admin, store_id=store_id)')
_FILTER = ('    if members is None:\n'
           '        return rows')
_RENAME_CHECK = ('        appdb.require_workspace_owner(\n'
                 '            conn, ws_id, principal_id, action="改名", store_id=store_id)')
_DELETE_CHECK = ('    row = require_workspace(conn, ws_id, store_id=store_id)\n'
                 '    pid = _principal_id(principal_id)\n'
                 '    if admin or int(row["owner"]) == pid:\n'
                 '        return row\n'
                 '    owner = principal_name(conn, int(row["owner"])) or f"id={row[\'owner\']}"\n'
                 '    raise UsageError(\n'
                 '        f"只有 owner（或 admin）能删这个工作区：{ws_id} 的 owner 是 {owner}，"')
_ADDRESS = ('    if store_id is not None:\n'
            '        query += " AND store_id = ?"\n'
            '        params.append(store_id)\n'
            '    return conn.execute(query, params).fetchone()')
_MAIN_NAME = ('    if label == WORKSPACE_MAIN_SENTINEL:\n'
              '        raise UsageError(\n'
              '            f"{WORKSPACE_MAIN_SENTINEL!r} 是主工作区的哨兵名（`--select "\n'
              '            f"{WORKSPACE_MAIN_SENTINEL}` = 切回主工作区），不能用作工作区名——换一个名字")')
_STORE_PROBE = ('    # **写之前**先探 store：`--create` 会在 `workspace.store_id` 里记下它，路径不存在\n'
                '    # 就是"把一个区绑到不存在的库"；`--list` 也落同一档（与三条语料命令同一个前置状态）。\n'
                '    _require_store_dir(args.store)\n'
                '    store_id = appdb.store_id(args.store)')
_STORE_SCOPE = ('    if store_id is not None:\n'
                '        query += " AND store_id = ?"\n'
                '        params.append(store_id)')
_ADMIN_READ = ('    if admin or int(row["owner"]) == pid:\n'
               '        return row\n'
               '    if str(row["visibility"]) == WORKSPACE_SHARED:\n'
               '        return row')
_STALE_HINT = "        if stale is not None:"
_STALE_TO_STDOUT = ('            print(f"# ⚠ {stale}；要回主工作区请 `--select main`，或 "\n'
                    '                  "`--select <ws_id>` 换一个能读的区", file=sys.stderr)')
_DUPLICATE_STORE = ('    if str(duplicate["store_id"]) != store_id:\n'
                    '        raise UsageError(\n'
                    '            f"名字 {label!r} 已被你在**另一个 store** 里用过"')
_STALE_QUERY_HINT = ('        except appdb.UsageError as exc:\n'
                     '            raise appdb.UsageError(\n'
                     '                f"{exc}；要回主工作区请 `--select {appdb.WORKSPACE_MAIN_SENTINEL}`，"\n'
                     '                "或 `mm-workspace --select <ws_id>` 换一个能读的区") from None')
_MAIN_TARGET = ('    if str(ws_id).strip() == appdb.WORKSPACE_MAIN_SENTINEL:\n'
                '        raise appdb.UsageError(\n'
                '            f"{appdb.WORKSPACE_MAIN_SENTINEL!r} 是**主工作区**（它不入表，就是全库）："\n'
                '            f"没有可{action}的内容。要切回主工作区请 `--select "\n'
                '            f"{appdb.WORKSPACE_MAIN_SENTINEL}`")')

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("W01 --list 不按 visibility 过滤（别人的 private 区被列出来 = P11a 失守）", APP,
     _LIST_SQL,
     '        "SELECT ws_id, name, visibility, created_at, owner, store_id FROM workspace "\n'
     '        "WHERE (owner = ? OR ? <> \'\') AND store_id = ? ORDER BY created_at, ws_id",\n'
     '        (pid, WORKSPACE_SHARED, store_id)).fetchall()  # MUTW01',
     "MUTW01", "sentidb.appdb", [T_LIST]),

    ("W02 --delete 不清 pending 申请（悬空行占住 request_open 的部分唯一键）", APP,
     _DELETE_REJECT,
     '    target = str(row["ws_id"])\n'
     '    _delete_workspace_rows(conn, [target])  # MUTW02',
     "MUTW02", "sentidb.appdb", [T_DELETE]),

    ("W03 每人区数上限写死 20（不吃 config）", APP,
     _LIMIT,
     "    limit = 20  # MUTW03",
     "MUTW03", "sentidb.appdb", [T_LIMIT]),

    ("W04 --create 顺手切过去（建区改了当前工作区）", CLI,
     _CREATE_BRANCH,
     '        ws_id = appdb.create_workspace(\n'
     '            conn, principal_id, args.create, store_id=appdb.store_id(args.store),\n'
     '            store_head=head)\n'
     '        appdb.set_current_workspace(conn, principal_id, ws_id)  # MUTW04\n'
     '        conn.commit()',
     "MUTW04", "sentidb.cli", [T_CREATE]),

    ("W05 --select main 写成空串（不是 NULL）", APP,
     _SELECT_WRITE,
     '        "INSERT INTO current_workspace(principal, ws_id) VALUES (?, ?) "\n'
     '        "ON CONFLICT(principal) DO UPDATE SET ws_id = excluded.ws_id",\n'
     '        (pid, "" if target is None else target))  # MUTW05',
     "MUTW05", "sentidb.appdb", [T_SELECT]),

    ("W06 --list 规模用 COUNT(*)（把 op='remove' 的行也算进去）", APP,
     _SIZE_SQL,
     '    return int(conn.execute(\n'
     '        "SELECT COUNT(*) FROM member WHERE ws_id = ?", (ws_id,)).fetchone()[0])  # MUTW06',
     "MUTW06", "sentidb.appdb", [T_SIZE]),

    ("W07 --workspace 覆盖顺手写回表（覆盖≠切换）", CLI,
     _OVERRIDE_RESOLVE,
     '    if target is not None:\n'
     '        ws_id = appdb.resolve_workspace_target(\n'
     '            conn, principal_id, target, admin=admin, store_id=store_id)\n'
     '        appdb.set_current_workspace(\n'
     '            conn, principal_id, ws_id, store_id=store_id)  # MUTW07\n'
     '        conn.commit()\n'
     '        return ws_id',
     "MUTW07", "sentidb.cli", [T_OVERRIDE]),

    ("W08 查询不过滤工作区（--workspace 等于没给）", CLI,
     _FILTER,
     '    if members is None or True:  # MUTW08\n'
     '        return rows',
     "MUTW08", "sentidb.cli", [T_OVERRIDE, T_HYBRID]),

    ("W09 admin 也能替别人改名（越出「只能删」那一格）", CLI,
     _RENAME_CHECK,
     '        appdb.require_workspace_deletable(\n'
     '            conn, ws_id, principal_id, admin=admin, store_id=store_id)  # MUTW09',
     "MUTW09", "sentidb.cli", [T_PERM]),

    ("W10 普通 user 也能删别人的区（权限格消失）", APP,
     _DELETE_CHECK,
     '    row = require_workspace(conn, ws_id, store_id=store_id)\n'
     '    pid = _principal_id(principal_id)\n'
     '    if True:  # MUTW10\n'
     '        return row\n'
     '    raise UsageError(',
     "MUTW10", "sentidb.appdb", [T_PERM]),

    ("W11 寻址退回按名字找（name 变成第二套寻址）", APP,
     _ADDRESS,
     '    if store_id is not None:\n'
     '        query += " AND store_id = ?"\n'
     '        params.append(store_id)\n'
     '    row = conn.execute(query, params).fetchone()\n'
     '    if row is None:  # MUTW11 退回按名字找\n'
     '        row = conn.execute(\n'
     '            "SELECT ws_id, name, visibility, created_at, owner, store_id "\n'
     '            "FROM workspace WHERE name = ?", (ws_id,)).fetchone()\n'
     '    return row',
     "MUTW11", "sentidb.appdb", [T_ADDRESS]),

    ("W12 不判 `main` 哨兵（建一个叫 main 的区，`--select main` 永远指主区）", APP,
     _MAIN_NAME,
     '    if False:  # MUTW12\n'
     '        raise UsageError(\n'
     '            f"{WORKSPACE_MAIN_SENTINEL!r} 是主工作区的哨兵名（`--select "\n'
     '            f"{WORKSPACE_MAIN_SENTINEL}` = 切回主工作区），不能用作工作区名——换一个名字")',
     "MUTW12", "sentidb.appdb", [T_MAIN_NAME, T_MAIN_API]),

    ("W13 `mm-workspace` 不探 `--store`（已登录 + 路径不存在照退 0）", CLI,
     _STORE_PROBE,
     '    # MUTW13 不探 store：路径不存在也照跑\n'
     '    pass\n'
     '    store_id = appdb.store_id(args.store)',
     "MUTW13", "sentidb.cli", [T_STORE_PROBE]),

    ("W14 工作区不认 store_id（换库后旧区照用，member 行拿去过滤新库）", APP,
     _STORE_SCOPE,
     '    if False:  # MUTW14\n'
     '        query += " AND store_id = ?"\n'
     '        params.append(store_id)',
     "MUTW14", "sentidb.appdb", [T_STORE_SCOPE]),

    ("W15 admin 也不能读别人的 private 区（矩阵「查 ✓」那一格消失）", APP,
     _ADMIN_READ,
     '    if int(row["owner"]) == pid:  # MUTW15\n'
     '        return row\n'
     '    if str(row["visibility"]) == WORKSPACE_SHARED:\n'
     '        return row',
     "MUTW15", "sentidb.appdb", [T_ADMIN_READ]),

    ("W16 `--list` 不提示「当前指针不可读」（用户看不出取景被重置）", CLI,
     _STALE_HINT,
     '        if False:  # MUTW16',
     "MUTW16", "sentidb.cli", [T_STALE]),

    ("W17 当前指针不可读时 3 的文案不给 `--select main` 出口", CLI,
     _STALE_QUERY_HINT,
     '        except appdb.UsageError:\n'
     '            raise  # MUTW17 原样抛，不给出口',
     "MUTW17", "sentidb.cli", [T_STALE]),

    ("W18 改名/删除/共享把 `main` 当成一个区（报「没有这个工作区」）", CLI,
     _MAIN_TARGET,
     '    if False:  # MUTW18\n'
     '        raise appdb.UsageError(\n'
     '            f"{appdb.WORKSPACE_MAIN_SENTINEL!r} 是**主工作区**（它不入表，就是全库）："\n'
     '            f"没有可{action}的内容。要切回主工作区请 `--select "\n'
     '            f"{appdb.WORKSPACE_MAIN_SENTINEL}`")',
     "MUTW18", "sentidb.cli", [T_MAIN_TARGET]),

    ("W19 `--list` 的取景告警写回 stdout（只读 stdout 的脚本漏掉它）", CLI,
     _STALE_TO_STDOUT,
     '            print(f"# ⚠ {stale}；要回主工作区请 `--select main`，或 "\n'
     '                  "`--select <ws_id>` 换一个能读的区")  # MUTW19 回 stdout',
     "MUTW19", "sentidb.cli", [T_STALE]),

    ("W20 跨库重名退化成普通重名文案（用户不知道去哪个库处理）", APP,
     _DUPLICATE_STORE,
     '    if False:  # MUTW20\n'
     '        raise UsageError(\n'
     '            f"名字 {label!r} 已被你在**另一个 store** 里用过"',
     "MUTW20", "sentidb.appdb", [T_DUPLICATE_STORE]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（cli.py 只加注释）", CLI,
     "def _cmd_mm_workspace(args: argparse.Namespace) -> int:",
     "# MUTWR1 反向 canary：这一行什么都不改\n"
     "def _cmd_mm_workspace(args: argparse.Namespace) -> int:",
     "MUTWR1", "sentidb.cli", ["tests/test_workspace.py"]),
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
