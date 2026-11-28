"""子项目 0（管理视角的**只读**能力）的变异测量：`mm-workspace --all` / `mm-workspace --members` /
`mm-account --list --status` / `mm-audit` / `mm-quota` 的十五条锚点。

**为什么不并进 `mutation_line6_authz.py`**：那个脚本的自述是"T-d 的门 + T-j 的十条锚点"。本轮是
**一整族新的读表面**（15 条，跨 `cli.py` 与 `appdb.py` 两个文件），并进去会让"一个脚本 = 一件事"
的边界消失；本仓其余脚本（`mutation_line6_quota.py` / `mutation_line6_member.py` / …）都是按
Task/主题分的。

## 每个面各钉什么

* **A1/A10 的门**（MUTX01 / MUTX13 的对侧）：`--all` 与 `mm-quota --all` 的 admin 门拆掉 ⇒
  bob 拿到 **0 + 全区数据**，而"他看不到别人的区/别人的用量"这件事别处都没有读数；
* **A3（P11a 的守护者）MUTX02**：把 `list_workspaces` 的 WHERE 放宽（`--all` 图省事的写法）⇒
  `--list` 也列出别人的 `private` 区。**这条是 plan-2 的 P11a 判据的机制守卫**：它一红，
  "两条命令可见性不同"这句话就不成立了；
* **A4 的五列各自可红**（MUTX03 `工作区数` 漏 `store_id` / MUTX04 `今日次` 读字节账 /
  MUTX05 本月次用当日行 / MUTX06 凭据只看文件在）：每一列都由一次**只影响它**的操作推动；
* **A6 / A7 / A8（`mm-audit`）**：MUTX07 顺手写审计（读命令写审计）/ MUTX08 `LIMIT 0` 当不限 /
  MUTX09 排序改 ASC / MUTX10 `who` 从 `principal` 表 join（删号后变空）/ MUTX11 漏「（已删）」；
* **A9 / A11（`mm-quota`）**：MUTX12 未按人过滤 / MUTX13 阈值写死 500；
* **A14 / A16（`--members`）**：MUTX14 用 `--list` 的过滤顶替权限门（别人 `private` 区变成
  **空表 + 0**，与"空区"分不开）/ MUTX15 用"库里有活行"过滤掉墓碑成员。
* **A18–A26（`mm-relational`）**：MUTX16 `--id` 查不到退 3 / MUTX17 未知 kind 当空表 /
  MUTX18 不支持的过滤静默忽略 / MUTX19 `--author` 不生效 / MUTX20 `--min-voteup` 用 `>` /
  MUTX21 `--limit 0` 当不限 / MUTX22 忽略 `--offset` / MUTX23 漏 `--workspace` 过滤 /
  MUTX24 空 kind 也物化行段。
* **缺陷 A（前端反馈）**：`mm-history` 的那行裸 JSON 改成 `--json` 之后，**两个方向都要红**——
  MUTX25 默认路径改回"无条件吐" / MUTX26 去掉 `--json` 判定（永远不吐）。
* **缺陷 B（前端反馈，`data/mm_demo` 写不了）**：order 是**库的属性**（记在每棵 `idx-*.btree`
  的文件头里）⇒ MUTX27 写路径改回"打开者说了算"（旧 order 的库又被拒开）/ MUTX28 把"显式
  传错 order 就拒开"整条删掉（"干脆不检查了"那种修法）。

**MUTXR01** 是反向 canary（`cli.py` 里只加一句注释）：它**必须存活**——否则"全杀"只是把所有
东西都弄红了，那种测量不证明任何判据存在。

每条变异体带一个唯一标记（`MUTX01` … `MUTXR01`），改完先在子进程里 `import` 目标模块、
从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`（必须是工作区那份
`src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码（G66 的纪律）。

用法：`python scripts/mutation_admin_read.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；**跑变异时**才有那道 git 闸门（被改的源文件
必须在 git 里干净——用 `git diff --quiet HEAD`，**staged 改动也看得见**）。

⚠️ **不许**在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改** `src/sentidb/*.py`、
逐条跑点名用例、最后在 `finally` 里还原；中途被打断要 `git checkout -- src/sentidb/cli.py
src/sentidb/appdb.py`。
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
BTREE = "src/sentidb/index/btree_file.py"
LOADER = "src/sentidb/relational/loader.py"

# ---- 目标用例（名字与 `tests/test_admin_read.py` 里的函数逐字一致）----
T_A1 = ("tests/test_admin_read.py::"
        "test_a1_workspace_all_is_admin_only_and_the_refusal_names_the_permission")
T_A2 = ("tests/test_admin_read.py::"
        "test_a2_workspace_all_shows_another_owners_private_workspace_with_the_owner_name")
T_A3 = "tests/test_admin_read.py::test_a3_workspace_all_widens_nothing_for_list"
T_A4DEFAULT = ("tests/test_admin_read.py::"
               "test_a4_account_status_is_opt_in_and_the_default_columns_are_unchanged")
T_A4TODAY = "tests/test_admin_read.py::test_a4_today_count_moves_alone"
T_A4MONTH = "tests/test_admin_read.py::test_a4_month_count_is_not_the_today_count"
T_A4CRED = ("tests/test_admin_read.py::"
            "test_a4_credential_column_reads_the_session_file_and_its_expiry")
T_A5 = "tests/test_admin_read.py::test_a5_workspace_count_is_scoped_to_the_current_store"
T_A6 = "tests/test_admin_read.py::test_a6_mm_audit_is_read_only"
T_A7 = "tests/test_admin_read.py::test_a7_mm_audit_limit_boundaries"
T_A7B = "tests/test_admin_read.py::test_a7b_mm_audit_is_newest_first"
T_A8 = ("tests/test_admin_read.py::"
        "test_a8_mm_audit_who_is_a_snapshot_that_survives_the_account")
T_A9 = "tests/test_admin_read.py::test_a9_mm_quota_shows_only_your_own_rows"
T_A11 = "tests/test_admin_read.py::test_a11_mm_quota_thresholds_come_from_config"
T_A14 = ("tests/test_admin_read.py::"
         "test_a14_members_permission_owner_shared_admin_and_the_refusal")
T_A16 = ("tests/test_admin_read.py::"
         "test_a16_members_mark_tombstones_instead_of_hiding_them")
T_A15 = "tests/test_admin_read.py::test_a15_members_fold_last_op_wins"
# ---- T-6（`mm-relational`）的目标用例 ----
T_A18B = ("tests/test_admin_read.py::"
          "test_a18b_missing_id_is_a_data_error_not_a_usage_error")
T_A20 = "tests/test_admin_read.py::test_a20_author_filters_on_the_stored_token"
T_A21 = "tests/test_admin_read.py::test_a21_min_voteup_is_inclusive"
T_A22 = ("tests/test_admin_read.py::"
         "test_a22_an_unsupported_filter_is_refused_not_ignored")
T_A23 = "tests/test_admin_read.py::test_a23_limit_and_offset_boundaries"
T_A24 = "tests/test_admin_read.py::test_a24_workspace_scopes_the_list"
T_A25 = "tests/test_admin_read.py::test_a25_an_unknown_kind_is_refused"
T_RELRO = ("tests/test_admin_read.py::"
           "test_relational_is_read_only_and_does_not_materialise_empty_kinds")
#: 缺陷修复（前端反馈）：`mm-history` 的默认输出不再带裸 JSON
T_HISTORY_JSON = ("tests/test_history.py::"
                  "test_mm_history_json_is_opt_in_and_the_default_carries_no_json")
#: 缺陷 B（旧 order 的库写不了）
T_FRESH_DEMO = ("tests/test_index_order.py::"
                "test_a_freshly_built_demo_is_writable")
T_WAYS_OUT = ("tests/test_index_order.py::"
              "test_the_refusal_names_executable_ways_out_and_those_ways_work")

# 锚点：**逐字**从源文件抄下来的（脚本开工前会核每条恰好出现一次）
#: A1：`--all` 的 admin 门
_GATE_ALL = ('        _require_admin(conn, principal_id, command="mm-workspace", mode="--all")')
#: A3：`list_workspaces` 的可见性过滤（**P11a 的载体**）
_WHERE_LIST = ('        "WHERE (owner = ? OR visibility = ?) AND store_id = ? ORDER BY created_at, ws_id",\n'
               '        (pid, WORKSPACE_SHARED, store_id)).fetchall()')
#: A4-①：`工作区数` 的 `store_id`（T-20 起这五格先算进变量、JSON 与表格共用同一份，
#: 所以锚点跟着换成"变量赋值"那一行；变异体仍然是"漏 store_id / 串账 / 当日行"）
_COUNT_STORE = ('        workspaces = int(appdb.count_workspaces(conn, principal_id,\n'
                '                                                store_id=session.store_id))')
#: A4-②：`今日次` 读命令那本账
_TODAY_CMDS = ('        today_cmds = int(appdb._quota_used(conn, principal_id, '
               'appdb.QUOTA_BOOK_CMD, day))')
#: A4-④：`本月次`
_MONTH_CMDS = ('        month_cmds = int(appdb.commands_used_this_month(conn, principal_id, day))')
#: A4-⑤：`凭据`（过期 ⇒ 不是有效凭据）
_CREDENTIAL = "    return None if expired else session"
#: A6：`mm-audit` 的读口（顺手写审计就锚在这一行的**前面**）
_READ_AUDIT = ('        rows, total = appdb.read_audit(conn, limit=args.limit, who=args.who,\n'
               '                                       cmd_prefix=args.cmd, kind=args.kind)')
#: A7：总数那条 COUNT（`LIMIT 0` 当"不限"的注入点）
_TOTAL = ('    total = int(conn.execute(f"SELECT COUNT(*) FROM audit{clause}", '
          'params).fetchone()[0])')
#: A7b：排序（T-20 把 `outcome` 加进读口之后，这一句变成 `f"{clause} ORDER BY …"`；
#: 变异体仍然是"DESC 改 ASC"那一件事）
_ORDER = '        f"{clause} ORDER BY id DESC LIMIT ?",'
#: A8：`who` 的来源（快照那一列）
_SELECT_WHO = ('        "SELECT id, at, who, cmd, target_kind, target_src_id, seq, '
               'affected_rows, note, "')
#: A8：`（已删）` 后缀
_DELETED_SUFFIX = '            if int(row["principal_deleted"]):'
#: A9：默认模式的 subject 列表
_OWN_SUBJECT = ('            subjects = [principal_id]\n'
                '            targets = [principal_id]')
#: A11：日阈值
_PER_DAY = "    per_day = appdb.config_int(conn, appdb.CONFIG_QUOTA_CMD_PER_DAY)"
#: A14：`--members` 的权限门
_MEMBERS_PERM = ('        row = appdb.require_workspace_readable(\n'
                 '            conn, args.members, principal_id, admin=admin, store_id=store_id)')
#: A16：成员折叠的结果（`--members` 的循环）
_MEMBERS_LOOP = "            for kind, src_id, at_seq in members:"
#: R01 的落点：一个**不会被任何人改到语义**的位置
_CANARY_SPOT = "def _audit_cell(value) -> str:"

# ---- T-6（`mm-relational`）的锚点 ----
#: A18：`--id` 的数据不存在（**1**，不是 3）
_MISSING_ID = ('                raise ValueError(\n'
               '                    f"总库里没有 {kind}/{key.src_id}（没有活行：没入库、或已被删成墓碑）")')
#: A25：不认识的 kind
_UNKNOWN_KIND = """        for name in names:
            if name not in available:
                raise UsageError(
                    f"这个库没有 `{name}` 这一类（有的是：{' / '.join(available)}）")"""
#: A22：不支持的过滤（**必须报错**）
_COLUMN_GUARD = """            if column in columns[kind]:
                return"""
#: A20：`--author` 编译出来的**谓词节点**（它不参与查询 ⇒ 结果就是全表）
_AUTHOR_FILTER = '        extra.append(Compare(f"{kinds[0]}.author_id", "=", value))'
#: A21：`--min-voteup` 的谓词节点（`>=` ⇒ 边界那条也在）
_VOTEUP_FILTER = '        extra.append(Compare(f"{kinds[0]}.voteup_count", ">=", int(options["min_voteup"])))'
#: A23：分页切片（`limit` / `offset` 的落点）
_PAGE = '    page = ordered[options["offset"]:options["offset"] + options["limit"]]'
#: A24：`--workspace` 的成员集过滤（**只在给了 `--workspace` 时**）
_WORKSPACE_FILTER = """    if members is not None and not pinned_now:
        records = [record for record in records
                   if (record["kind"], record["src_id"]) in members]"""
#: 只读：空 kind 不许物化行段（`_relational_fetch` 里数完活行就按 `live == 0` 跳过取数；
#: 这一跳过没了，空 kind 会走到 `all_rows`（或快路的 `scan_index` → `_scan_all`），
#: 两条都要经 `_rows_of(create=not exists)` 把 0 字节的 `<kind>.rows` 懒建出来）
_LIVE_GUARD = "        if live == 0:\n            continue"

# ---- 缺陷 A（`mm-history` 的 JSON 改成 opt-in）----
#: 默认形态最后那行提示（"无条件吐 JSON"那个变异就锚在它上面）
_HISTORY_HINT = ('        print("# 机器可读形态加 --json（只输出 JSON；与上表的版本集合相同）")')
#: `--json` 的判定（**必须带下一行的注释才唯一**：`mm-status` / `mm-version` 也有
#: `if args.json:`，只锚那一行会让这条锚点在 cli.py 里出现 3 次 ⇒ `--check` 报 BAD）
_HISTORY_JSON_GUARD = ('        if args.json:\n'
                       '            # `--json` ⇒ **只有 JSON**（不混表格、不混 `#` 说明行）：')

# ---- 缺陷 B（旧 order 的库写不了）----
#: 新建库的缺省 order（`make_mm_demo.py` 不传 order，所以它决定了 demo 的形状）
_LOADER_ORDER_DEFAULT = "def create_multimodel_store(path, *, order: int = INDEX_ORDER, embedding=None):"
#: 拒开消息里那条**可执行**的出路（**order 不符**那一支；旧魔数那一支另有同样的字样，
#: 锚这一点必须带「按当前」才唯一——实测两处都含 `rebuild_indexes`）
_REBUILD_HINT = ('                f"已经是 `format_version: 2`，请用 '
                 'MultiModelStore.rebuild_indexes() 按当前 "')

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("X01 `--all` 不判 admin（user 拿到全部工作区）", CLI,
     _GATE_ALL,
     '        pass  # MUTX01 门拆掉',
     "MUTX01", "sentidb.cli", [T_A1]),

    ("X02 `--list` 的可见性过滤被放宽（P11a 变成假的）", APP,
     _WHERE_LIST,
     '        "WHERE (owner = ? OR ? LIKE \'%\') AND store_id = ? '
     'ORDER BY created_at, ws_id",  # MUTX02\n'
     '        (pid, WORKSPACE_SHARED, store_id)).fetchall()',
     "MUTX02", "sentidb.appdb", [T_A3]),

    ("X03 `工作区数` 漏 store_id（跨库混算）", CLI,
     _COUNT_STORE,
     '        workspaces = int(appdb.count_workspaces(conn, principal_id))  # MUTX03 漏 store_id',
     "MUTX03", "sentidb.cli", [T_A5]),

    ("X04 `今日次` 读字节账（两列串了）", CLI,
     _TODAY_CMDS,
     '        today_cmds = int(appdb._quota_used(conn, principal_id, '
     'appdb.QUOTA_BOOK_BYTES, day))  # MUTX04',
     "MUTX04", "sentidb.cli", [T_A4TODAY]),

    ("X05 `本月次` 用当日行（复述 `今日次`）", CLI,
     _MONTH_CMDS,
     '        month_cmds = int(appdb._quota_used(conn, principal_id, '
     'appdb.QUOTA_BOOK_CMD, day))  # MUTX05 当日行',
     "MUTX05", "sentidb.cli", [T_A4MONTH]),

    ("X06 `凭据` 只看文件在（过期也认）", APP,
     _CREDENTIAL,
     "    return session  # MUTX06 只看文件在、不看过期",
     "MUTX06", "sentidb.appdb", [T_A4CRED]),

    ("X07 `mm-audit` 顺手写一条审计（读命令写审计）", CLI,
     _READ_AUDIT,
     '        appdb.record_audit(conn, who=appdb.principal_name(conn, session.principal_id),\n'
     '                           principal_id=session.principal_id, cmd="mm-audit",\n'
     '                           affected_rows=0)  # MUTX07\n'
     '        conn.commit()\n'
     '        rows, total = appdb.read_audit(conn, limit=args.limit, who=args.who,\n'
     '                                       cmd_prefix=args.cmd, kind=args.kind)',
     "MUTX07", "sentidb.cli", [T_A6]),

    ("X08 `LIMIT 0` 当**不限**（列出全部）", APP,
     _TOTAL,
     '    total = int(conn.execute(f"SELECT COUNT(*) FROM audit{clause}", '
     'params).fetchone()[0])\n'
     '    limit = 10 ** 9 if limit == 0 else limit  # MUTX08 0 当不限',
     "MUTX08", "sentidb.appdb", [T_A7]),

    ("X09 `mm-audit` 排序改 ASC（最旧在前）", APP,
     _ORDER,
     '        f"{clause} ORDER BY id ASC LIMIT ?",  # MUTX09',
     "MUTX09", "sentidb.appdb", [T_A7B]),

    ("X10 `who` 从 principal 表 join（删号后变空）", APP,
     _SELECT_WHO,
     '        # MUTX10 who 改成从 principal 表 join（不再读快照）\n'
     '        "SELECT id, at, (SELECT name FROM principal WHERE principal.id = '
     'audit.principal_id) AS who, "\n'
     '        "cmd, target_kind, target_src_id, seq, affected_rows, note, "',
     "MUTX10", "sentidb.appdb", [T_A8]),

    ("X11 漏「（已删）」后缀（历史行看起来像活账号）", CLI,
     _DELETED_SUFFIX,
     '            if False:  # MUTX11 不标已删',
     "MUTX11", "sentidb.cli", [T_A8]),

    ("X12 `mm-quota` 默认不按人过滤（看到别人的账）", CLI,
     _OWN_SUBJECT,
     '            subjects = None  # MUTX12 不按人过滤\n'
     '            targets = [principal_id]',
     "MUTX12", "sentidb.cli", [T_A9]),

    ("X13 日阈值写死 500（改 config 不反映）", CLI,
     _PER_DAY,
     "    per_day = 500  # MUTX13 阈值写死",
     "MUTX13", "sentidb.cli", [T_A11]),

    ("X14 `--members` 用 `--list` 的过滤当权限门（别人 private 区 = 空表 0）", CLI,
     _MEMBERS_PERM,
     '        visible = {str(item["ws_id"]) for item in  # MUTX14 过滤当门\n'
     '                   appdb.list_workspaces(conn, principal_id, store_id=store_id)}\n'
     '        if str(args.members) not in visible:\n'
     '            for line in _table(["kind", "src_id", "加入于 at_seq", '
     '"在库里的状态"], []):\n'
     '                print(line)\n'
     '            print("# 这个区还没有成员")\n'
     '            return EXIT_OK\n'
     '        row = appdb.require_workspace(conn, args.members, store_id=store_id)',
     "MUTX14", "sentidb.cli", [T_A14]),

    ("X15 `--members` 用「库里有活行」过滤掉墓碑成员（用户会问「加了却没有」）", CLI,
     _MEMBERS_LOOP,
     '            members = [item for item in members  # MUTX15 用活行过滤\n'
     '                       if store.get_row(EntityKey(item[0], item[1])) is not None]\n'
     '            for kind, src_id, at_seq in members:',
     "MUTX15", "sentidb.cli", [T_A15, T_A16]),

    # ---- T-6：`mm-relational`（A18–A26）----

    ("X16 `--id` 的数据不存在退 3（把「数据没有」读成「命令写错了」）", CLI,
     _MISSING_ID,
     '                raise UsageError(\n'
     '                    f"总库里没有 {kind}/{key.src_id}（没有活行：没入库、或已被删成墓碑）")'
     '  # MUTX16',
     "MUTX16", "sentidb.cli", [T_A18B]),

    ("X17 `--kind` 不认识 ⇒ 空表 + 0（拒绝与空集分不开）", CLI,
     _UNKNOWN_KIND,
     """        for name in names:  # MUTX17 未知 kind 当空表
            if name not in available:
                print(f"# `{name}` 一条都没有")
                return EXIT_OK""",
     "MUTX17", "sentidb.cli", [T_A25]),

    ("X18 不支持的过滤被静默忽略（返回全表当「过滤结果」= 假读数）", CLI,
     _COLUMN_GUARD,
     """            if True:  # MUTX18 静默忽略不可用的过滤
                return""",
     "MUTX18", "sentidb.cli", [T_A22]),

    ("X19 `--author` 过滤不生效（忽略这个条件）", CLI,
     _AUTHOR_FILTER,
     '        pass  # MUTX19 忽略 --author（这个谓词节点不参与查询）',
     "MUTX19", "sentidb.cli", [T_A20]),

    ("X20 `--min-voteup` 用 `>`（开区间，边界那条丢）", CLI,
     _VOTEUP_FILTER,
     '        extra.append(Compare(f"{kinds[0]}.voteup_count", ">", int(options["min_voteup"])))  # MUTX20',
     "MUTX20", "sentidb.cli", [T_A21]),

    ("X21 `--limit 0` 当**不限**（列全部）", CLI,
     _PAGE,
     '    page = ordered[options["offset"]:options["offset"] + (options["limit"] or len(ordered))]  # MUTX21 0 当不限',
     "MUTX21", "sentidb.cli", [T_A23]),

    ("X22 忽略 `--offset`（两页相同）", CLI,
     _PAGE,
     '    page = ordered[0:options["limit"]]  # MUTX22 忽略 offset',
     "MUTX22", "sentidb.cli", [T_A23]),

    ("X23 漏 `--workspace` 过滤（区内 / 全库两个读数相同）", CLI,
     _WORKSPACE_FILTER,
     """    if False:  # MUTX23 漏工作区过滤
        records = [record for record in records
                   if (record["kind"], record["src_id"]) in members]""",
     "MUTX23", "sentidb.cli", [T_A24]),

    ("X24 空 kind 也去物化行段（只读命令留下 0 字节副作用）", CLI,
     _LIVE_GUARD,
     "        if False:  # MUTX24 空 kind 也去物化行段\n"
     "            continue",
     "MUTX24", "sentidb.cli", [T_RELRO]),

    # ---- 缺陷修复（前端反馈）：`mm-history` 的裸 JSON 改成 opt-in ----

    ("X25 `mm-history` 默认形态改回「表后无条件吐一行 JSON」", CLI,
     _HISTORY_HINT,
     '        print(json.dumps({"versions": payload}, ensure_ascii=False,  # MUTX25\n'
     '                         sort_keys=True, separators=(",", ":")))',
     "MUTX25", "sentidb.cli", [T_HISTORY_JSON]),

    ("X26 去掉 `--json` 的判定（永远不吐 JSON）", CLI,
     _HISTORY_JSON_GUARD,
     '        if False:  # MUTX26 从来不吐 JSON\n'
     '            # `--json` ⇒ **只有 JSON**（不混表格、不混 `#` 说明行）：',
     "MUTX26", "sentidb.cli", [T_HISTORY_JSON]),

    # ---- 缺陷 B（旧 order 的库写不了）：只钉"新库别再埋坑"与"拒开时的路真能走通" ----

    ("X27 新建库用旧 order（`create_multimodel_store` 的缺省退回 32）", LOADER,
     _LOADER_ORDER_DEFAULT,
     "def create_multimodel_store(path, *, order: int = 32, embedding=None):  # MUTX27",
     "MUTX27", "sentidb.relational.loader", [T_FRESH_DEMO]),

    ("X28 拒开时**不给出可执行的出路**（把 order 不符那支的 `rebuild_indexes()` 指引删掉）", BTREE,
     _REBUILD_HINT,
     '                f"已经是 `format_version: 2`，目前没有办法（"  # MUTX28 不给出路',
     "MUTX28", "sentidb.index.btree_file", [T_WAYS_OUT]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（cli.py 只加注释）", CLI,
     _CANARY_SPOT,
     "# MUTXR01 反向 canary：这一行什么都不改\n"
     "def _audit_cell(value) -> str:",
     "MUTXR01", "sentidb.cli", ["tests/test_admin_read.py"]),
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
