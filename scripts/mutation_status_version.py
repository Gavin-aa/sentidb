"""子项目 2（未知平台字段策略 + 两条只读命令）的变异测量。

**为什么要有这个脚本**：这一轮的判据有一半是"**允许**某件事发生"（未知字段默认不拒、
库里没有不算错），而"允许"最容易写成**恒绿**——判据怎么写都能过。每条承重语义配一个
能杀的变异体，并且点名的用例就是它要杀的：

* `MA01` 忽略但不点名（`ignored_out` 通道断 ⇒ CLI 静默）——A1 红；
* `MA02` 严格档失效（`unknown and strict_fields` 恒假）——A2 / M6 红；
* `MA03` 严格档变成**默认**（默认档也拒）——A1 / A5 红；
* `MA04` 被忽略的字段照样进列（"忽略"做成"照收"）——A1 / A5 红；
* `MS01` "库里没有" ⇒ 预检报错（rc=1）——S1 / S3 红；
* `MS02` 墓碑判成"没有"（不看 `history_of`）——S2 红；
* `MS03` 批量按集合去重 + 排序——S3 红；
* `MS04` `--workspace` 读不到时不再说「权限」（透传原文）——S4 红；
* `MS05` 顺手写一行审计（"只读"被打破）——S5 红；
* `MV01` `--at` 缺省写成 `0`——V2 红；
* `MV02` 旧值取当前 head 那一行（不是上一版）——V3 红；
* `MV03` `--at > head` 交给引擎 `ValueError`（落 1）——V5 红。

`MVR01` 是**反向 canary**（只加一句注释，语义一个字不改）——它必须活下来。

## canary 是"守卫的守卫"

`_canary` 干两件事：① 把 `PYTHONPATH` 顶到本工作区的 `src`（不靠 pyproject、也不靠机器上
的 editable 安装）；② 断言 `import` 到的模块**文件就在那个 `src` 下**、源码里真的有这处
变异，并且该模块的 `.pyc` **不存在**（存在 ⇒ 读到的是旧字节码 ⇒ `CANARY-FAILED`）。

用法：`python scripts/mutation_status_version.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；跑变异时才有那道 git 闸门。

⚠️ 不许在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改** `loader.py` /
`cli.py`、逐条跑点名用例、最后在 `finally` 里还原；中途被打断要
`git checkout -- src/sentidb/relational/loader.py src/sentidb/cli.py`。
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

LOADER = "src/sentidb/relational/loader.py"
CLI = "src/sentidb/cli.py"

TESTS = "tests/test_row_projection.py"
STATUS = "tests/test_status_version.py"

#: 每个变异体点名跑哪几条用例。**一条都不许省**：判据就是它要杀的语义。
T_A1_LOADER = f"{TESTS}::test_a1_an_unregistered_platform_field_is_ignored_but_named_in_the_return"
T_A1_CLI = f"{TESTS}::test_a1_a_new_platform_field_ingests_and_is_named_on_stdout"
T_A2_CLI = f"{TESTS}::test_a2_strict_fields_restores_the_refusal_on_the_same_payload"
T_A5 = f"{TESTS}::test_a5_the_ignored_names_are_sorted_and_default_empty"
T_M6_LOADER = f"{TESTS}::test_project_payload_refuses_fields_it_cannot_account_for"
T_M6_CLI = f"{TESTS}::test_m6_an_unregistered_platform_field_is_refused_by_name"
T_S1 = f"{STATUS}::test_s1_missing_from_the_store_is_an_answer_not_an_error"
T_S2 = f"{STATUS}::test_s2_three_states_and_workspace_moves_only_its_own_cell"
T_S3 = f"{STATUS}::test_s3_a_batch_keeps_the_given_order"
T_S4 = f"{STATUS}::test_s4_another_private_workspace_is_a_permission_error"
T_S5 = f"{STATUS}::test_s5_status_is_read_only"
T_V2 = f"{STATUS}::test_v2_default_at_is_the_head"
T_V3 = f"{STATUS}::test_v3_the_diff_lists_only_changed_columns_and_old_comes_from_the_previous"
T_V5 = f"{STATUS}::test_v5_at_beyond_the_head_is_a_usage_error"

# 锚点：**逐字**从源码抄下来的（脚本开工前会核每条恰好出现一次）
_UNKNOWN_GATE = ("    unknown = sorted(set(payload) - contract.fields - contract.ignored)\n"
                 "    if unknown and strict_fields:")
_IGNORED_CHANNEL = ("    if ignored_out is not None:\n"
                    "        ignored_out.extend(unknown)")
_RETURN = ('    return ProjectedRow(contract.project(payload, missing="raise"),\n'
           '                        ignored_fields=unknown)')
_SIGNATURE = ("def project_payload(kind: str, src_id, payload: dict, *, "
              "strict_fields: bool = False,")

_IN_STORE = "                in_store = row is not None"
_TOMBSTONE = '                    "tombstone": (not in_store) and bool(history),'
_LOOP = "            for key in keys:"
_PERMISSION = '                raise UsageError(f"权限不足：{exc}") from None'
_PAIR = "                pair = (key.kind, str(key.src_id))"
_DEFAULT_AT = "        at = head if args.at is None else int(args.at)"
_PREVIOUS = ("        previous_row = None if previous is None else "
             "_row_at_seq(store, previous.seq, key)")
_BOUND = "        if at < 0 or at > head:"

MUTANTS = [
    ("MA01 忽略但不点名（ignored_out 通道断 ⇒ CLI 静默）", LOADER,
     _IGNORED_CHANNEL,
     "    if ignored_out is not None:  # MUTMA01 不点名\n"
     "        pass",
     "MUTMA01", "sentidb.relational.loader", [T_A1_CLI]),

    ("MA02 严格档失效（unknown and strict_fields 恒假）", LOADER,
     _UNKNOWN_GATE,
     "    unknown = sorted(set(payload) - contract.fields - contract.ignored)\n"
     "    if unknown and strict_fields and False:  # MUTMA02 严格档失效",
     "MUTMA02", "sentidb.relational.loader",
     [T_A2_CLI, T_M6_LOADER, T_M6_CLI]),

    ("MA03 严格档变成默认（默认档也拒）", LOADER,
     _SIGNATURE,
     "def project_payload(kind: str, src_id, payload: dict, *, "
     "strict_fields: bool = True,  # MUTMA03",
     "MUTMA03", "sentidb.relational.loader", [T_A1_CLI, T_A5]),

    ("MA04 被忽略的字段照样进列（忽略做成照收）", LOADER,
     _RETURN,
     '    _row = contract.project(payload, missing="raise")  # MUTMA04\n'
     "    _row.update({name: None for name in unknown})\n"
     "    return ProjectedRow(_row, ignored_fields=unknown)",
     "MUTMA04", "sentidb.relational.loader", [T_A1_CLI, T_A5]),

    ("MS01 库里没有 ⇒ 预检报错（rc=1）", CLI,
     _IN_STORE,
     "                in_store = row is not None\n"
     "                if not in_store:  # MUTMS01 预检报错\n"
     '                    raise ValueError("MUTMS01：库里没有不该进这条命令")',
     "MUTMS01", "sentidb.cli", [T_S1, T_S3]),

    ("MS02 墓碑判成没有（不看 history_of）", CLI,
     _TOMBSTONE,
     '                    "tombstone": False,  # MUTMS02 墓碑判成没有',
     "MUTMS02", "sentidb.cli", [T_S2]),

    ("MS03 批量按集合去重 + 排序", CLI,
     _LOOP,
     "            for key in sorted(set(keys)):  # MUTMS03",
     "MUTMS03", "sentidb.cli", [T_S3]),

    ("MS04 读不到区时不再说「权限」（透传原文）", CLI,
     _PERMISSION,
     '                raise UsageError(f"{exc}") from None  # MUTMS04 没有「权限」二字',
     "MUTMS04", "sentidb.cli", [T_S4]),

    ("MS05 顺手写一行审计（只读被打破）", CLI,
     _PAIR,
     '                _audit(conn, session, "mm-status", affected_rows=0)  # MUTMS05\n'
     "                conn.commit()\n"
     "                pair = (key.kind, str(key.src_id))",
     "MUTMS05", "sentidb.cli", [T_S5]),

    ("MV01 --at 缺省写成 0", CLI,
     _DEFAULT_AT,
     "        at = 0 if args.at is None else int(args.at)  # MUTMV01",
     "MUTMV01", "sentidb.cli", [T_V2]),

    ("MV02 旧值取 head 那一行（不是上一版）", CLI,
     _PREVIOUS,
     "        previous_row = None if previous is None else store.get_row(key)  # MUTMV02",
     "MUTMV02", "sentidb.cli", [T_V3]),

    ("MV03 --at 越界交给引擎（落 1 不是 3）", CLI,
     _BOUND,
     "        if False:  # MUTMV03 越界交给 read_at",
     "MUTMV03", "sentidb.cli", [T_V5]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("MVR01 空变异（cli.py 只加注释）", CLI,
     "def _cmd_mm_status(args: argparse.Namespace) -> int:",
     "# MUTMVR1 反向 canary：这一行什么都不改\n"
     "def _cmd_mm_status(args: argparse.Namespace) -> int:",
     "MUTMVR1", "sentidb.cli", [f"{STATUS}::test_s1_missing_from_the_store_is_an_answer_not_an_error"]),
]


def _run(command, timeout=1800, env=None):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, env=env)


def _pythonpath_env():
    """子进程的 `PYTHONPATH`：**本工作区的 `src` 排在最前**（不靠安装方式解析）。"""
    src = os.path.join(ROOT, "src")
    existing = os.environ.get("PYTHONPATH") or ""
    value = src if not existing else src + os.pathsep + existing
    return {**os.environ, "PYTHONPATH": value,
            # 不写新的 .pyc（读旧的那半由 `_purge_bytecode` + `_canary` 负责）
            "PYTHONDONTWRITEBYTECODE": "1"}


def _purge_bytecode(relative: str) -> None:
    """删掉这个源文件对应的 `.pyc`：等长变异 + 同一整秒的 mtime 会让 CPython 用旧字节码。"""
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
    """G66 的读数：加载到的模块**真的带着这处变异**、来自本工作区的 `src`、且不是旧字节码。"""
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
    return _run([PY, "-c", code], timeout=180, env=_pythonpath_env())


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
                # 失败消息里的 `E …` 那一行是"语义杀 / 崩杀"的分界：崩杀会是 Traceback /
                # 收集错误，而这里只认同被断言的业务句子。
                failed_line = next((line for line in target.stdout.splitlines()
                                    if line.startswith("E ")), "")
                kind = "崩杀" if "Traceback" in target.stdout or not failed_line else "语义杀"
                results.append((name, f"KILLED({kind})"))
                print(f"[KILLED/{kind}] {name} —— {failed_line or target.stdout.strip().splitlines()[-1]}")
            else:
                results.append((name, "SURVIVED"))
                print(f"[SURVIVED] {name} —— 目标用例没杀（判据不存在，要补判据，不许删变异）")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    killed = [name for name, status in results if status.startswith("KILLED")]
    print(f"\n{len(killed)} / {len(results)} 条被杀；"
          f"存活/异常：{[name for name, status in results if not status.startswith('KILLED')]}")
    dead = set(killed)
    alive = {name for name, status in results if status == "SURVIVED"}
    broken = [name for name, status in results
              if not status.startswith("KILLED") and status != "SURVIVED"]
    missing = ([item[0] for item in selected if item in MUTANTS and item[0] not in dead]
               + [item[0] for item in selected if item in REVERSE and item[0] not in alive])
    if missing or broken:
        print(f"!! 应当被杀却存活 / canary 应当存活却被杀 / 运行异常：{missing + broken}")
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    main()
