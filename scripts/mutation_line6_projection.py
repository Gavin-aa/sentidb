"""子项目 1.6（平台单实体响应 → 行投影）的变异测量。

**为什么要有这个脚本**：这一轮的判据全部指着"同一个实体在两条路上给出同一行"，而最容易
骗过它的是**看起来合理的一处小改动**——`author_id` 取 `url_token`、正文不过 `html_to_text`、
`favorites` 写成 `likes`、布尔不落 `0/1`、未知字段照收。每一条都能让"某个用例绿"，
所以每条承重语义配一个能杀的变异体：

* `MP01` `author_id` 取 `author.url_token` —— 真库与装载器存的是 `author.id`（hex）；
* `MP02` 正文不过 `html_to_text`（行里带 HTML 标签）；
* `MP03` 正文不看列表版（规则 1 的那一半被拆掉）；
* `MP04` 去掉未知字段闸（未登记的平台字段照收）；
* `MP05` `PLATFORM_FIELDS["answer"]` 少登记 `content`（声明的读取字段不诚实）；
* `MP06` 去掉身份闸（不比 `id` 与 key）；
* `MP07` 去掉类型闸（端点返回另一种实体也照写）；
* `MP08` `is_collapsed` 直接返回原始布尔（不是 `0/1`）；
* `MP09` `favorite_count` 取 `likes` 而不是 `favorites`；
* `MP10` 去掉错误对象闸（`{"error": …}` 被报成"缺 id"而不是平台自己的话）。

`MPR01` 是**反向 canary**（只加一句注释，语义一个字不改）——它必须活下来。

## canary 是"守卫的守卫"

`_canary` 干两件事：① 把 `PYTHONPATH` 顶到本工作区的 `src`（不靠 pyproject、也不靠机器上的
editable 安装）；② 断言 `import` 到的模块**文件就在那个 `src` 下**、源码里真的有这处变异，
并且该模块的 `.pyc` **不存在**（存在 ⇒ 读到的是旧字节码 ⇒ `CANARY-FAILED`）。
只查输出里含 `src/sentidb` 是不够的：干净副本里 editable 安装的**原仓库**也含这串子串。

用法：`python scripts/mutation_line6_projection.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；跑变异时才有那道 git 闸门。

⚠️ 不许在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改 `loader.py`**、
逐条跑点名用例、最后在 `finally` 里还原；中途被打断要
`git checkout -- src/sentidb/relational/loader.py`。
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

TESTS = "tests/test_row_projection.py"

#: 每个变异体点名跑哪几条用例。**一条都不许省**：判据就是它要杀的语义。
T_AUTHOR = f"{TESTS}::test_project_answer_uses_the_author_hex_id_not_the_url_token"
T_BODY = f"{TESTS}::test_project_answer_takes_the_longer_listing_body_when_one_is_in_hand"
T_FLAGS = f"{TESTS}::test_zero_or_none_defaults_are_per_column_not_one_rule"
T_STATS = f"{TESTS}::test_statistics_come_from_reaction_statistics_and_favorites"
T_GATES = f"{TESTS}::test_project_payload_refuses_fields_it_cannot_account_for"
T_ID_TYPE = f"{TESTS}::test_project_payload_refuses_a_disagreeing_identity_and_a_wrong_type"
T_ERROR_OBJ = "tests/test_row_projection.py::test_project_payload_refuses_an_error_object_with_the_platforms_own_words"
T_M1_ANSWER = f"{TESTS}::test_m1_the_real_recorded_answer_lands_as_a_row_plus_a_vector"
T_M1_USER = f"{TESTS}::test_m1_the_real_recorded_profile_lands_as_a_user_row"
T_M2_ANSWER = f"{TESTS}::test_m2_the_real_answer_row_is_column_for_column_the_same_as_the_loaders"
T_M6_CLI = f"{TESTS}::test_m6_an_unregistered_platform_field_is_refused_by_name"
T_M1_IDENTITY = f"{TESTS}::test_m1_an_error_recording_and_a_disagreeing_identity_say_what_happened"

# 锚点：**逐字**从源码抄下来的（脚本开工前会核每条恰好出现一次）
_AUTHOR = ('    author_id = (payload.get("author") or {}).get("id")\n'
           '    if not author_id:\n'
           '        return _missing_field("answer", "author.id", missing)')
_BODY = '    return pick_body(list_text, html_to_text(payload.get("content")))'
_UNKNOWN = ("    unknown = sorted(set(payload) - contract.fields - contract.ignored)\n"
            "    if unknown and strict_fields:")
_ANSWER_FIELDS = '    "id", "author", "question", "content", "excerpt", "created_time",'
_IDENTITY = '    if EntityKey(str(kind), raw_id) != EntityKey(str(kind), src_id):'
_TYPE = '    if platform_type is not None and platform_type != contract.platform_type:'
_COLLAPSED = '        "is_collapsed": 1 if payload.get("is_collapsed") else 0,'
_STATS = ('        "like_count": stats.get("like_count"),\n'
          '        "favorite_count": stats.get("favorites"),\n'
          '        "comment_count": payload.get("comment_count") or 0,')
_ERROR_GATE = '    if "error" in payload and "id" not in payload:'

MUTANTS = [
    ("MP01 author_id 取 author.url_token（真库存的是 hex 的 author.id）", LOADER,
     _AUTHOR,
     '    author_id = (payload.get("author") or {}).get("url_token")  # MUTMP01\n'
     '    if not author_id:\n'
     '        return _missing_field("answer", "author.id", missing)',
     "MUTMP01", "sentidb.relational.loader", [T_AUTHOR, T_M2_ANSWER]),

    ("MP02 正文不过 html_to_text（行里带 HTML 标签）", LOADER,
     _BODY,
     '    return pick_body(list_text, payload.get("content") or "")  # MUTMP02',
     "MUTMP02", "sentidb.relational.loader", [T_M1_ANSWER, T_M2_ANSWER]),

    ("MP03 正文不看列表版正文（规则 1 的那一半被拆掉）", LOADER,
     _BODY,
     '    return html_to_text(payload.get("content")), False  # MUTMP03',
     "MUTMP03", "sentidb.relational.loader", [T_BODY]),

    ("MP04 去掉未知字段闸（没登记的平台字段照收，严格档也照收）", LOADER,
     _UNKNOWN,
     '    unknown = []  # MUTMP04（未登记字段照收，严格档也不再拒）\n'
     '    if unknown and strict_fields:',
     "MUTMP04", "sentidb.relational.loader", [T_GATES, T_M6_CLI]),

    ("MP05 PLATFORM_FIELDS['answer'] 少登记 content（声明不诚实）", LOADER,
     _ANSWER_FIELDS,
     '    "id", "author", "question", "excerpt", "created_time",  # MUTMP05',
     "MUTMP05", "sentidb.relational.loader", [T_M1_ANSWER, T_M6_CLI]),

    ("MP06 去掉身份闸（不比 id 与 key）", LOADER,
     _IDENTITY,
     '    if False:  # MUTMP06 不比身份',
     "MUTMP06", "sentidb.relational.loader", [T_ID_TYPE, T_M1_IDENTITY]),

    ("MP07 去掉类型闸（端点返回另一种实体也照写）", LOADER,
     _TYPE,
     '    if False:  # MUTMP07 不判类型',
     "MUTMP07", "sentidb.relational.loader", [T_ID_TYPE]),

    ("MP08 is_collapsed 直接返回原始布尔（不是 0/1）", LOADER,
     _COLLAPSED,
     '        "is_collapsed": payload.get("is_collapsed"),  # MUTMP08',
     "MUTMP08", "sentidb.relational.loader", [T_FLAGS]),

    ("MP09 favorite_count 取 likes 而不是 favorites", LOADER,
     _STATS,
     '        "like_count": stats.get("like_count"),\n'
     '        "favorite_count": stats.get("likes"),  # MUTMP09\n'
     '        "comment_count": payload.get("comment_count") or 0,',
     "MUTMP09", "sentidb.relational.loader", [T_STATS]),

    ("MP10 去掉错误对象闸（平台自己的话被吞掉）", LOADER,
     _ERROR_GATE,
     '    if False:  # MUTMP10 不判错误对象',
     "MUTMP10", "sentidb.relational.loader", [T_ERROR_OBJ, T_M1_IDENTITY]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("MPR01 空变异（loader.py 只加注释）", LOADER,
     'def answer_body(payload: dict, list_text: str | None) -> tuple[str, bool]:',
     '# MUTMPR1 反向 canary：这一行什么都不改\n'
     'def answer_body(payload: dict, list_text: str | None) -> tuple[str, bool]:',
     "MUTMPR1", "sentidb.relational.loader", [T_M2_ANSWER]),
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
