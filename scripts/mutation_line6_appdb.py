"""线 6 / T-c（session 与凭据层，`appdb.py`）的变异测量。

**为什么要有这个脚本**：T-c 往 `appdb.py` 塞了 session / 口令校验的那一层，而它此前
**一条入库的变异锚点都没有**——`_scratch/` 里那 12 条是一次性的，**仓库不可复跑**。
"每 principal 一个文件"、"过期判定含等号"、"身份不确定就不猜"这三条都是**越权级**的
契约，它们的锚点必须留在仓库里、由 `tests/test_mutation_anchors.py` 的 `--check` 守着。

每条变异体带一个唯一标记（`MUTA0n` / `MUTR01`），改完先在子进程里 `import sentidb.appdb`、
从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`（必须是工作区那份
`src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码（G66 的纪律）。

用法：`python scripts/mutation_line6_appdb.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；**跑变异时**才有那道 git 闸门（被改的源文件必须在 git 里干净——用 `git diff --quiet HEAD`，**staged 改动也看得见**）。

⚠️ **不许**在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改 `src/`**、
逐条跑点名用例、最后在 `finally` 里还原；中途被打断要 `git checkout -- src/sentidb/appdb.py`。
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

T_TWO_FILES = "tests/test_session.py::test_two_principals_each_get_their_own_session_file"
T_EXPIRY = ("tests/test_session.py::"
            "test_expiry_is_inclusive_at_the_boundary_and_ttl_defaults_to_32_days")
T_AMBIGUOUS = ("tests/test_session.py::"
               "test_two_valid_sessions_refuse_and_name_both_principals")
T_LOGOUT_ONE = ("tests/test_session.py::"
                "test_logout_principal_removes_only_that_principals_file")
T_PASSWORD = ("tests/test_session.py::"
              "test_login_needs_the_right_password_and_writes_nothing_on_failure")

# 锚点：**逐字**从 `appdb.py` 抄下来的（脚本开工前会核每条恰好出现一次）
_SESSION_PATH = ('    return session_dir(app_db) / '
                 'f"{_principal_id(principal_id)}{SESSION_SUFFIX}"')
_EXPIRY = "    return Session(stored, shared, expires), expires <= _utc(now)"
_AMBIGUITY = ('    if len(valid) > 1:\n'
              '        who = _session_labels(app_db, '
              '[session.principal_id for session in valid], conn=conn)\n'
              '        raise UsageError(\n'
              '            f"无法确定身份：当前有 {len(valid)} 个有效 session（{who}）；"\n'
              '            f"`--principal` 可填其中之一（名字）：{who}；"\n'
              '            "请先 `mm-logout --principal <name>` 退出其中一个再继续")\n'
              '    return valid[0]')
_DELETE_ONE = ('    path = session_path(app_db, principal_id)\n'
               '    try:\n'
               '        path.unlink()\n'
               '    except FileNotFoundError:\n'
               '        return False\n'
               '    return True')
_VERIFY = "    if not verify_password(str(row[1]), str(row[2]), password):"

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("A01 session 改单文件（后登录者顶替前一个 = 越权）", APP,
     _SESSION_PATH,
     '    return session_dir(app_db) / f"session{SESSION_SUFFIX}"  # MUTA01',
     "MUTA01", "sentidb.appdb", [T_TWO_FILES]),

    ("A02 过期判定 <= 改成 <（过期还能多活一秒）", APP,
     _EXPIRY,
     "    return Session(stored, shared, expires), expires < _utc(now)  # MUTA02",
     "MUTA02", "sentidb.appdb", [T_EXPIRY]),

    ("A03 身份不确定时猜最近登录者（命令按别人的身份执行）", APP,
     _AMBIGUITY,
     "    return valid[-1]  # MUTA03",
     "MUTA03", "sentidb.appdb", [T_AMBIGUOUS]),

    ("A04 delete_session 删整个 .sentidb 目录（把别人也登出）", APP,
     _DELETE_ONE,
     '    for candidate in session_dir(app_db).glob(f"*{SESSION_SUFFIX}"):\n'
     '        candidate.unlink()  # MUTA04\n'
     '    return True',
     "MUTA04", "sentidb.appdb", [T_LOGOUT_ONE]),

    ("A05 authenticate 跳过口令校验（错口令也能登录）", APP,
     _VERIFY,
     "    if False:  # MUTA05",
     "MUTA05", "sentidb.appdb", [T_PASSWORD]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它们必须活下来
REVERSE = [
    ("R01 空变异（appdb.py 只加注释）", APP,
     "def session_dir(app_db: str | os.PathLike) -> Path:",
     "# MUTR01 反向 canary：这一行什么都不改\n"
     "def session_dir(app_db: str | os.PathLike) -> Path:",
     "MUTR01", "sentidb.appdb", [T_TWO_FILES]),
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
    raise SystemExit(0 if killed == len(results) else 1)


if __name__ == "__main__":
    main()
