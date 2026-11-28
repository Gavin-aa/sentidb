"""线 6 / T-i（`quota`：唯一拒绝点 + 两张账 + 两段原子性）的变异测量。

**为什么要有这个脚本**：T-i 的判据全是"顺序 / 归属 / 事务边界"式的，最容易被写成
"命令退 0 就绿"。每条承重语义配一个能杀的变异体：

* **`subject = principal.id`**——扣账记到 1 号人头上 ⇒ bob 的额度永远不满、`quota.subject`
  断言也红（P10 的"换个人绕过"那一半）；
* **阈值只从 `config` 读**——日 / 月阈值各写死一个数 ⇒ 把 `config` 调成 1（或 2）之后
  行为不变 ⇒ P10 与"改 config 立刻生效"红；
* **判重先于配额判定**——在**外层查重之前**插一句 `require_command_quota` ⇒ `{cmd:1}` 下
  同一 key 第二次申请被拒 ⇒ 幂等用例红；
* **字节账不拒绝**——在 `require_command_quota` 里顺手读 `used_bytes` ⇒ 已用 > 1 GiB 的
  "仍能申请"用例红（spec §9 说这条分支是一句永远红不了的条款，不许实现）；
* **月额度按天求和**——把 `substr(day, 1, 7)` 换成整串 `day` ⇒ 同月另一天的已用看不见
  ⇒ 第三次不拒 ⇒ 月额度用例红；
* **日额度按天读**——把 `_quota_used` 的 `AND day = ?` 去掉（跨日求和）⇒ 第二天仍然被
  前一天用掉的额度拖住 ⇒ 跨日重置用例红；
* **配额判定在写锁里（并发双扣）**——把 `require_command_quota` 挪到 `BEGIN IMMEDIATE`
  之外 ⇒ 两条不同 key 的并发申请都读到 `used=0`、都扣、都插 ⇒ 并发用例红；
* **B 段同一事务**——在扣完配额之后插一次 `commit` ⇒ 注入点抛出时配额留下、申请没有
  ⇒ B 段原子性用例红；
* **C 段 progress 那一笔同一事务**——在写 `seq + 字节账` 之后插一次 `commit` ⇒ 注入点
  抛出时 `seq` / 字节留下 ⇒ C 段原子性用例红（D-58 ③：join 是另一笔）；
* **字节账记申请日**——把 `_request_day(requested_at)` 换成 `business_day()`（抓取日）
  ⇒ 跨日用例红（同日夹具区分不了这两种实现）；
* **流程 B 的 day 取 `business_day()`**——写死一个常量 ⇒ CLI 级 day 用例红。

用法：`python scripts/mutation_line6_quota.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；跑变异时才有那道 git 闸门
（`mutation_anchors.clean_tree_problem` 区分 0 / 1 / 128：128 = 不是 git 仓库 ⇒ 明确
拒跑，不再误报"树脏"）。

⚠️ 本脚本会**原地改 `src/`**，逐条跑点名用例，最后在 `finally` 里还原；中途被打断要
`git checkout -- src/sentidb/appdb.py src/sentidb/cli.py`。
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys

from mutation_anchors import clean_tree_problem, gate_problems

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

APP = "src/sentidb/appdb.py"
CLI = "src/sentidb/cli.py"

T_P10 = ("tests/test_quota.py::"
         "test_p10_the_daily_quota_is_per_principal_and_refuses_the_second_key")
T_DEDUPE = ("tests/test_quota.py::"
            "test_p10_dedupe_comes_before_the_quota_check")
T_CONFIG = ("tests/test_quota.py::"
            "test_the_threshold_is_read_from_config_and_takes_effect_immediately")
T_MONTH = ("tests/test_quota.py::"
           "test_the_monthly_quota_sums_the_month_and_ignores_other_months")
T_DAY = "tests/test_quota.py::test_the_daily_quota_resets_on_the_next_day"
T_BYTES_SEED = ("tests/test_quota.py::"
                "test_used_bytes_never_refuse_an_application_even_beyond_one_gib")
T_BYTES_BACKFILL = ("tests/test_quota.py::"
                    "test_used_bytes_are_backfilled_after_the_fetch_and_the_next_"
                    "application_is_allowed")
T_B_ATOMIC = ("tests/test_quota.py::"
              "test_the_b_segment_charge_and_request_roll_back_together")
T_C_ATOMIC = ("tests/test_quota.py::"
              "test_the_c_segment_progress_rolls_back_seq_bytes_and_member_together")
T_CONCURRENT = ("tests/test_quota.py::"
                "test_r1_two_concurrent_applications_cannot_overspend_the_daily_quota")
T_BYTES_REQUEST_DAY = ("tests/test_quota.py::"
                       "test_r8_the_byte_book_is_booked_on_the_request_day_not_the_"
                       "fetch_day")
T_FLOW_B_DAY = ("tests/test_quota.py::"
                "test_r10_flow_b_books_the_command_on_the_business_day")

# 锚点：**逐字**从源码抄下来的（脚本开工前会核每条恰好出现一次）
_CHARGE = ('            require_command_quota(conn, pid, day)\n'
           '            _charge_command(conn, pid, day)    # 只记账、不判阈值（阈值在上一行）')
_PER_DAY = ('    per_day = config_int(conn, CONFIG_QUOTA_CMD_PER_DAY)\n'
            '    per_month = config_int(conn, CONFIG_QUOTA_CMD_PER_MONTH)\n'
            '    used_day = _quota_used(conn, subject, QUOTA_BOOK_CMD, day)')
_PER_MONTH = ('    per_month = config_int(conn, CONFIG_QUOTA_CMD_PER_MONTH)\n'
              '    used_day = _quota_used(conn, subject, QUOTA_BOOK_CMD, day)')
_DEDUPE = ('    require_workspace(conn, text_ws, store_id=store_id)\n'
           '    existing = open_request(conn, store_id=store_id, requested_by=pid,\n'
           '                            kind=text_kind, src_id=text_id)\n'
           '    if existing is not None:\n'
           '        return existing, False')
_BYTES_GUARD = ('    if used_day < per_day and used_month < per_month:\n'
                '        return')
_MONTH_SUM = ('        "WHERE subject = ? AND book = ? AND substr(day, 1, 7) = ?",\n'
              '        (subject, QUOTA_BOOK_CMD, day[:7])).fetchone()')
_DAY_LOOKUP = ('    row = conn.execute(\n'
               '        "SELECT used_cmds, used_bytes FROM quota "\n'
               '        "WHERE subject = ? AND book = ? AND day = ?",\n'
               '        (subject, book, str(day))).fetchone()\n'
               '    if row is None:\n'
               '        return 0')
_QUOTA_OUTSIDE = (
    '    hook = _before_request_insert          # 只给判据用；生产路径恒 None\n'
    '    if hook is not None:\n'
    '        hook()\n'
    '    started = not conn.in_transaction\n'
    '    if started:\n'
    '        conn.execute("BEGIN IMMEDIATE")\n'
    '    created = False\n'
    '    try:\n'
    '        existing = open_request(conn, store_id=store_id, requested_by=pid,\n'
    '                                kind=text_kind, src_id=text_id)\n'
    '        if existing is not None:\n'
    '            row = existing                     # 另一个写者先到了：同一条，不重复扣\n'
    '        else:\n'
    '            # 唯一拒绝点（T-i）：撞上日/月额度 ⇒ UsageError。**排在查重之后**（上面两条\n'
    '            # `open_request` 都是查重），所以幂等命中不会被"配额不足"顶掉。\n'
    '            require_command_quota(conn, pid, day)')
_QUOTA_INSIDE = (
    '    hook = _before_request_insert          # 只给判据用；生产路径恒 None\n'
    '    if hook is not None:\n'
    '        hook()\n'
    '    require_command_quota(conn, pid, day)  # MUTQ10 配额判定挪到 BEGIN IMMEDIATE 外\n'
    '    started = not conn.in_transaction\n'
    '    if started:\n'
    '        conn.execute("BEGIN IMMEDIATE")\n'
    '    created = False\n'
    '    try:\n'
    '        existing = open_request(conn, store_id=store_id, requested_by=pid,\n'
    '                                kind=text_kind, src_id=text_id)\n'
    '        if existing is not None:\n'
    '            row = existing                     # 另一个写者先到了：同一条，不重复扣\n'
    '        else:\n'
    '            # 唯一拒绝点（T-i）：撞上日/月额度 ⇒ UsageError。**排在查重之后**（上面两条\n'
    '            # `open_request` 都是查重），所以幂等命中不会被"配额不足"顶掉。\n'
    '            pass  # MUTQ10 判定已在事务外')
_B_TXN = ('            _charge_command(conn, pid, day)    # 只记账、不判阈值（阈值在上一行）\n'
          '            hook = _after_charge               # 只给判据用；生产路径恒 None')
_C_TXN = ('        appdb._record_bytes(conn, int(request_row["requested_by"]),\n'
          '                            _request_day(str(request_row["requested_at"])), '
          'int(raw_len))\n'
          '        hook = appdb._after_ingest_progress   # 只给判据用；生产路径恒 None')
_FLOW_B_DAY = ('        src_id=str(key.src_id), task_key=task_key, store_id=store_id,\n'
               '        day=appdb.business_day(), title=title)')
_BYTES_DAY = ('        appdb._record_bytes(conn, int(request_row["requested_by"]),\n'
              '                            _request_day(str(request_row["requested_at"])), '
              'int(raw_len))')

MUTANTS = [
    ("M01 配额记到别人头上（不是 principal.id）", APP,
     _CHARGE,
     '            require_command_quota(conn, pid, day)\n'
     '            _charge_command(conn, 1, day)      # MUTQ01 额度记到 1 号人头上',
     "MUTQ01", "sentidb.appdb", [T_P10]),

    ("M02 日额度写死 500（不吃 config）", APP,
     _PER_DAY,
     '    per_day = 500  # MUTQ02 阈值写死\n'
     '    per_month = config_int(conn, CONFIG_QUOTA_CMD_PER_MONTH)\n'
     '    used_day = _quota_used(conn, subject, QUOTA_BOOK_CMD, day)',
     "MUTQ02", "sentidb.appdb", [T_P10, T_CONFIG]),

    ("M03 月额度写死 10000（不吃 config）", APP,
     _PER_MONTH,
     '    per_month = 10000  # MUTQ03 阈值写死\n'
     '    used_day = _quota_used(conn, subject, QUOTA_BOOK_CMD, day)',
     "MUTQ03", "sentidb.appdb", [T_MONTH]),

    ("M04 先判配额、后判重（幂等被顶掉）", APP,
     _DEDUPE,
     '    require_workspace(conn, text_ws, store_id=store_id)\n'
     '    require_command_quota(conn, pid, day)  # MUTQ04 先判配额\n'
     '    existing = open_request(conn, store_id=store_id, requested_by=pid,\n'
     '                            kind=text_kind, src_id=text_id)\n'
     '    if existing is not None:\n'
     '        return existing, False',
     "MUTQ04", "sentidb.appdb", [T_DEDUPE]),

    ("M05 字节账也参与拒绝（1 GiB 就拒绝）", APP,
     _BYTES_GUARD,
     '    if (used_day < per_day and used_month < per_month\n'
     '            and _quota_used(conn, subject, QUOTA_BOOK_BYTES, day)\n'
     '            < config_int(conn, CONFIG_QUOTA_BYTES_PER_DAY)):  # MUTQ05 字节也拒绝\n'
     '        return',
     "MUTQ05", "sentidb.appdb", [T_BYTES_SEED, T_BYTES_BACKFILL]),

    ("M06 月额度不跨日求和（月额度当日报）", APP,
     _MONTH_SUM,
     '        "WHERE subject = ? AND book = ? AND day = ?",\n'
     '        (subject, QUOTA_BOOK_CMD, day)).fetchone()  # MUTQ06 月额度当日报',
     "MUTQ06", "sentidb.appdb", [T_MONTH]),

    ("M09 日额度不按天读（跨日求和）", APP,
     _DAY_LOOKUP,
     '    row = conn.execute(\n'
     '        "SELECT COALESCE(SUM(used_cmds), 0), COALESCE(SUM(used_bytes), 0) "\n'
     '        "FROM quota WHERE subject = ? AND book = ?",\n'
     '        (subject, book)).fetchone()  # MUTQ09 日额度跨日求和\n'
     '    if row is None:\n'
     '        return 0',
     "MUTQ09", "sentidb.appdb", [T_DAY]),

    ("M10 配额判定挪到 BEGIN IMMEDIATE 外（并发双扣）", APP,
     _QUOTA_OUTSIDE, _QUOTA_INSIDE,
     "MUTQ10", "sentidb.appdb", [T_CONCURRENT]),

    ("M11 流程 B 的 day 写死（不取 business_day()）", CLI,
     _FLOW_B_DAY,
     '        src_id=str(key.src_id), task_key=task_key, store_id=store_id,\n'
     '        day="2026-01-01", title=title)  # MUTQ11 day 写死',
     "MUTQ11", "sentidb.cli", [T_FLOW_B_DAY]),

    ("M12 字节账记抓取日（不取 request.requested_at）", CLI,
     _BYTES_DAY,
     '        appdb._record_bytes(conn, int(request_row["requested_by"]),\n'
     '                            appdb.business_day(), int(raw_len))  # MUTQ12 记抓取日',
     "MUTQ12", "sentidb.cli", [T_BYTES_REQUEST_DAY, T_BYTES_BACKFILL]),

    ("M07 B 段扣配额先提交（两个事务）", APP,
     _B_TXN,
     '            _charge_command(conn, pid, day)    # 只记账、不判阈值（阈值在上一行）\n'
     '            conn.commit()                      # MUTQ07 扣配额先落\n'
     '            hook = _after_charge               # 只给判据用；生产路径恒 None',
     "MUTQ07", "sentidb.appdb", [T_B_ATOMIC]),

    ("M08 C 段 progress 先提交（两个事务）", CLI,
     _C_TXN,
     '        appdb._record_bytes(conn, int(request_row["requested_by"]),\n'
     '                            _request_day(str(request_row["requested_at"])), '
     'int(raw_len))\n'
     '        conn.commit()                          # MUTQ08 progress 先落\n'
     '        hook = appdb._after_ingest_progress   # 只给判据用；生产路径恒 None',
     "MUTQ08", "sentidb.cli", [T_C_ATOMIC]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（appdb.py 只加注释）", APP,
     "def require_command_quota(conn: sqlite3.Connection, principal_id: int, day: str) -> None:",
     "# MUTQR1 反向 canary：这一行什么都不改\n"
     "def require_command_quota(conn: sqlite3.Connection, principal_id: int, day: str) -> None:",
     "MUTQR1", "sentidb.appdb", ["tests/test_quota.py"]),
]


def _run(command, timeout=1800, env=None):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, env=env)


def _pythonpath_env():
    """子进程的 `PYTHONPATH`：**本工作区的 `src` 排在最前**（不靠 pyproject / editable 安装）。

    没有这一句，干净 `git archive` 副本里的 canary 会 import 到机器上 editable 安装的
    **原仓库**——`inspect.getsource` 拿到的是另一棵树的源码，判"变异有没有被加载"就失效。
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
    """不做换行翻译地读（`newline=""`）——于是写回去的只有锚点那几个字节不同。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed|error)", stdout) is not None


def _apply(item):
    name, relative, old, new, _marker, _module, _tests = item
    path = os.path.join(ROOT, relative)
    original = _read(path)
    newline = "\r\n" if "\r\n" in original else "\n"
    normalized = original.replace("\r\n", "\n")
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
