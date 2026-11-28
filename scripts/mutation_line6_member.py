"""线 6 / T-f（`member` 语义 + `mm-ws-add` / `mm-ws-remove`）的变异测量。

**为什么要有这个脚本**：T-f 的判据几乎都是**语义式**的（"按最后一条 `op` 算"、"就地改
`op`"、"主库没有就不写"、"只属于 owner"）——这类判据最容易被写成"命令退 0 就绿"。
所以每条承重语义都要有一个**能杀的变异体**：

* **成员集取最后一条 `op`**——取第一条（`setdefault`）⇒ 跨 head 的 add@7 + remove@8
  仍算成员 ⇒ `test_cross_head_add_then_remove_…` 红；
* **规模 = 成员集大小**——退回数 `op='add'` 的行（D-53 的退化版）⇒ 同一条规模断言红；
* **同一个 `at_seq` 就地覆盖**——`ON CONFLICT … DO NOTHING`（等价于唯一键含 `op`）⇒
  "同 head 内 add→remove"不生效 ⇒ `test_same_head_add_then_remove_…` 红；
* **`at_seq` = 写入那一刻读到的 head**——写成 `head + 1` ⇒
  `test_add_writes_at_the_head_it_read_once` 红；
* **写入守卫**（主库无 ⇒ 流程 B：写申请、扣一次配额、不写成员行）——去掉守卫 ⇒
  `test_p4_a_missing_entity_writes_a_request_but_no_member_row` 红；
* **移出不看主库**——给 `mm-ws-remove` 也加"主库有活行"⇒ 实体删掉之后移不掉 ⇒
  `test_p7_a_deleted_entity_keeps_its_member_row_and_can_still_be_removed` 红；
* **`follow` ⇒ 3**——不判 ⇒ `EntityKey("follow", …)` 抛 ValueError（1）⇒
  `test_follow_is_refused_with_a_usage_error_and_no_quota` 红；
* **仅 owner**——把 owner 判定换成"读得到就行"⇒ user 对别人的 `shared` 区、admin 对
  别人的区都能写 ⇒ `test_only_the_owner_may_write_membership_even_for_admins` 红；
* **每区上限从 `config` 读**——不判 ⇒ 第 1001 个 key 照写 ⇒
  `test_the_1000_key_limit_comes_from_config` 红（第二段"改 config 之后成功"还另外
  杀掉"写死 1000"的写法）；
* **成员路径幂等**——去掉"最后一条 op 已是目标态就不写" ⇒ 每次命令都写一遍 ⇒
  `test_repeating_the_same_add_writes_nothing` 红（`_writes_log` 非空）；
* **"从没加过"的 key 移出不写**——去掉那一格 ⇒ 多一行 remove 读数 ⇒
  `test_remove_of_a_non_member_writes_nothing` 红；
* **`member.src_id` 落归一后的 id**——写原始 argv ⇒ `answer 01001` 落成 `"01001"` ⇒
  `test_the_key_is_stored_in_its_normalized_form` 红；
* **目标区先看 `--workspace`（覆盖）**——忽略覆盖只用当前区 ⇒ 不存在的 `ws_id`
  变成"照当前区写" ⇒ `test_the_current_workspace_is_the_default_target_…` 红；
* **写入口校验 `at_seq ≤ 当前 head`**（D-57 的"全部行 = `at_seq ≤ head`"靠它从约定变成
  不变式）——去掉那条拒 ⇒ `test_member_refuses_an_at_seq_beyond_the_current_head` 红。

每条变异体带一个唯一标记（`MUTM0n` / `MUTMR1`），改完先在子进程里 `import` 目标模块、
从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`（必须是工作区那份
`src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码（G66 的纪律）。

用法：`python scripts/mutation_line6_member.py [前缀 …]`（不给前缀就跑全部）。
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

T_HEAD = "tests/test_member.py::test_add_writes_at_the_head_it_read_once"
T_SAME = ("tests/test_member.py::"
          "test_same_head_add_then_remove_is_one_row_and_can_be_added_back")
T_CROSS = ("tests/test_member.py::"
           "test_cross_head_add_then_remove_leaves_the_member_set_and_the_list_size_at_zero")
T_P4 = ("tests/test_member.py::"
        "test_p4_a_missing_entity_writes_a_request_but_no_member_row")
T_P7_DELETED = ("tests/test_member.py::"
                "test_p7_a_deleted_entity_keeps_its_member_row_and_can_still_be_removed")
T_FOLLOW = "tests/test_member.py::test_follow_is_refused_with_a_usage_error_and_no_quota"
T_OWNER = ("tests/test_member.py::"
           "test_only_the_owner_may_write_membership_even_for_admins")
T_LIMIT = "tests/test_member.py::test_the_1000_key_limit_comes_from_config"
T_IDEMPOTENT = "tests/test_member.py::test_repeating_the_same_add_writes_nothing"
T_NON_MEMBER = "tests/test_member.py::test_remove_of_a_non_member_writes_nothing"
T_NORMALIZED = "tests/test_member.py::test_the_key_is_stored_in_its_normalized_form"
T_HEAD_ONCE = "tests/test_member.py::test_add_reads_the_store_head_exactly_once"
T_AT_SEQ_BEYOND = "tests/test_member.py::test_member_refuses_an_at_seq_beyond_the_current_head"
T_TARGET = ("tests/test_member.py::"
            "test_the_current_workspace_is_the_default_target_and_unknown_ids_are_refused")

# 锚点：**逐字**从源码抄下来的（脚本开工前会核每条恰好出现一次）
#: ⚠️ 2026-11-04（子项目 0 的 T-5）：折叠的实现从 `workspace_member_keys` 挪进了
#: `workspace_members`（`--members` 要「加入于 at_seq」，而集合视图拿不到它；折叠只许有
#: 一份实现 ⇒ 集合视图改成 `workspace_members` 之上的推导）。**变异语义一个字没变**：
#: 仍是"取第一条 op"而不是"最后一条"。锚点跟着代码走，判据（`T_CROSS`）不变。
_FOLD = ('    for kind, src_id, op, at_seq in rows:\n'
         '        state[(str(kind), str(src_id))] = (str(op), int(at_seq))   '
         '# 后写覆盖前写 = 最后一条 op\n'
         '    members = [(kind, src_id, at_seq)')
_SIZE = "    return len(workspace_member_keys(conn, ws_id, as_of=as_of))"
_UPSERT = ('    conn.execute(\n'
           '        "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, ?, ?, ?, ?) "\n'
           '        "ON CONFLICT(ws_id, kind, src_id, at_seq) DO UPDATE SET op = excluded.op",\n'
           '        (target, kind, text_id, op, seq))')
#: M04 锚两行：`if used >= limit:` 在 4 空格缩进下与 `create_workspace` 的同名判定撞车，
#: 所以把上一行（`workspace_size` 只出现在这里）一起锚上；变异体只改第二行，逐字保留。
_LIMIT = ('    used = workspace_size(conn, target)\n'
          '    if used >= limit:')
_GUARD_ADD = ('            if store.get_row(key) is None:\n'
              '                # 实体不在库里 ⇒ 流程 B（转申请）')
_OWNER = ('    row = appdb.require_workspace_owner(conn, ws_id, principal_id, action=action,\n'
          '                                        store_id=store_id)')
#: M07 只锚**第二行**（`at_seq=head` 那一行）——M12 锚的是第一行，两条不是同一段文本
_AT_SEQ = "                                       appdb.MEMBER_ADD, at_seq=head, store_head=head,"
#: M14 锚的是写入口自己的"at_seq ≤ 当前 head"校验（D-57 的等价性靠它兜着）
_AT_SEQ_GUARD = "    if seq > head:"
_REMOVE_WRITE = ('            ws_id = _member_workspace(\n'
                 '                args, conn, principal_id, admin=admin,\n'
                 '                store_id=store_id, action="把成员移出")\n'
                 '            written = appdb.set_member(conn, ws_id, key.kind, str(key.src_id),\n'
                 '                                       appdb.MEMBER_REMOVE, at_seq=head, store_head=head,\n'
                 '                                       store_id=store_id)')
_FOLLOW = "    if kind is EntityKey.KIND.FOLLOW:"
_IDEMPOTENT = ('        last = _member_last_op(conn, target, kind, text_id, as_of=seq)\n'
               '        if last == op:\n'
               '            pass                                   # 幂等：最后一条 op 已是目标态')
_NON_MEMBER = ('        elif op == MEMBER_REMOVE and last is None:\n'
               '            pass                                   # 从没有过成员行：没有状态可改')
#: M12 锚**第一行**（`str(key.src_id)`）；第二行是上下文——与 M07 的第二行锚点不同
_RAW_ARGV = ('            written = appdb.set_member(conn, ws_id, key.kind, str(key.src_id),\n'
             '                                       appdb.MEMBER_ADD, at_seq=head, store_head=head,')
_TARGET = ('    ws_id = _effective_workspace(conn, principal_id, getattr(args, "workspace", None),\n'
           '                                 admin=admin, store_id=store_id)')

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("M01 成员集取**第一条** op（不是最后一条）", APP,
     _FOLD,
     '    for kind, src_id, op, at_seq in rows:\n'
     '        state.setdefault((str(kind), str(src_id)), (str(op), int(at_seq)))  '
     '# MUTM01 取第一条\n'
     '    members = [(kind, src_id, at_seq)',
     "MUTM01", "sentidb.appdb", [T_CROSS]),

    ("M02 规模退回数 op='add' 的行（D-53 的退化版）", APP,
     _SIZE,
     '    return int(conn.execute(\n'
     '        "SELECT COUNT(*) FROM member WHERE ws_id = ? AND op = \'add\'",\n'
     '        (ws_id,)).fetchone()[0])  # MUTM02',
     "MUTM02", "sentidb.appdb", [T_CROSS]),

    ("M03 同一 at_seq 不就地覆盖（等价于唯一键含 op）", APP,
     _UPSERT,
     '    conn.execute(\n'
     '        "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, ?, ?, ?, ?) "\n'
     '        "ON CONFLICT(ws_id, kind, src_id, at_seq) DO NOTHING",  # MUTM03\n'
     '        (target, kind, text_id, op, seq))',
     "MUTM03", "sentidb.appdb", [T_SAME]),

    ("M04 每区 key 上限不判（config 的 workspace.max_keys 失效）", APP,
     _LIMIT,
     '    used = workspace_size(conn, target)\n'
     '    if False and used >= limit:  # MUTM04',
     "MUTM04", "sentidb.appdb", [T_LIMIT]),

    ("M05 mm-ws-add 不判『主库有没有活行』（先加成员再转申请）", CLI,
     _GUARD_ADD,
     '            if False:  # MUTM05\n'
     '                # 实体不在库里 ⇒ 流程 B（转申请）',
     "MUTM05", "sentidb.cli", [T_P4]),

    ("M06 成员写权限退化成『读得到就行』（admin / 别人的 shared 区也可写）", CLI,
     _OWNER,
     '    row = appdb.require_workspace_readable(\n'
     '        conn, ws_id, principal_id, admin=admin, store_id=store_id)  # MUTM06',
     "MUTM06", "sentidb.cli", [T_OWNER]),

    ("M07 at_seq 写成 head + 1（不是那次读到的 head）", CLI,
     _AT_SEQ,
     "                                       appdb.MEMBER_ADD, at_seq=head + 1, "
     "store_head=head,  # MUTM07",
     "MUTM07", "sentidb.cli", [T_HEAD]),

    ("M08 mm-ws-remove 也要求『主库有活行』（删掉的实体移不掉）", CLI,
     _REMOVE_WRITE,
     '            ws_id = _member_workspace(\n'
     '                args, conn, principal_id, admin=admin,\n'
     '                store_id=store_id, action="把成员移出")\n'
     '            if store.get_row(key) is None:  # MUTM08\n'
     '                raise UsageError("主库里没有这个实体")\n'
     '            written = appdb.set_member(conn, ws_id, key.kind, str(key.src_id),\n'
     '                                       appdb.MEMBER_REMOVE, at_seq=head, store_id=store_id)',
     "MUTM08", "sentidb.cli", [T_P7_DELETED]),

    ("M09 follow 不拒（边走进成员分支 ⇒ 落 1 而不是 3）", CLI,
     _FOLLOW,
     "    if False:  # MUTM09",
     "MUTM09", "sentidb.cli", [T_FOLLOW]),

    ("M10 成员路径不幂等（每次命令都写一遍 member）", APP,
     _IDEMPOTENT,
     '        last = _member_last_op(conn, target, kind, text_id, as_of=seq)\n'
     '        if False:  # MUTM10 幂等判定失效\n'
     '            pass                                   # 幂等：最后一条 op 已是目标态',
     "MUTM10", "sentidb.appdb", [T_IDEMPOTENT]),

    ("M11 移出一个从没加过的 key 也写一行 remove", APP,
     _NON_MEMBER,
     "        elif False:  # MUTM11\n"
     "            pass                                   # 从没有过成员行：没有状态可改",
     "MUTM11", "sentidb.appdb", [T_NON_MEMBER]),

    ("M12 member.src_id 落原始 argv（不是 EntityKey 归一后的 id）", CLI,
     _RAW_ARGV,
     '            written = appdb.set_member(conn, ws_id, key.kind, str(args.src_id),\n'
     '                                       appdb.MEMBER_ADD, at_seq=head, store_head=head,  # MUTM12',
     "MUTM12", "sentidb.cli", [T_NORMALIZED]),

    ("M13 目标区忽略 --workspace（只用当前区）", CLI,
     _TARGET,
     '    ws_id = appdb.current_workspace(conn, principal_id)  # MUTM13 --workspace 失效',
     "MUTM13", "sentidb.cli", [T_TARGET]),

    ("M14 写入口不校验 at_seq ≤ 当前 head（D-57 的等价性退化成约定）", APP,
     _AT_SEQ_GUARD,
     "    if False:  # MUTM14",
     "MUTM14", "sentidb.appdb", [T_AT_SEQ_BEYOND]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（cli.py 只加注释）", CLI,
     "def _cmd_mm_ws_add(args: argparse.Namespace) -> int:",
     "# MUTMR1 反向 canary：这一行什么都不改\n"
     "def _cmd_mm_ws_add(args: argparse.Namespace) -> int:",
     "MUTMR1", "sentidb.cli", ["tests/test_member.py"]),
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
    # 锚点"恰好一次"由 `main()` 的预检统一保证（在动任何字节之前）；这里只换，不重复核。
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
            no_change = bool(gate_problems(name, old, new))
            stale = count != 1 or no_change
            print(f"{'BAD' if stale else 'OK '} {name}: "
                  f"锚点 {count} 次、变异{'有' if not no_change else '**没有**'}改动")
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
