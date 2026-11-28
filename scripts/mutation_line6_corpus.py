"""线 6 / T-h（`mm-corpus-add` / `-update` / `-delete` + 真实抓取）的变异测量。

**为什么要有这个脚本**：T-h 的判据全是**流程式**的（"谁有权 / 抓取走哪一处 / 删了什么 /
记了什么账"），最容易被写成"命令退 0 就绿"。每条承重语义配一个能杀的变异体：

* **P1 的 admin 门**——把 `_corpus_write` 里那道 `_require_admin` 拿掉 ⇒ 普通 user 也能
  抓取入库/删语料 ⇒ `test_p1_…` 红（文案不再含"权限"、且真的写了字节）；
* **抓取只经 `corpus._fetch_raw`**——把它换成 `b"{}"` ⇒ 注入的传输层一次不被调用 ⇒
  "三条命令共用一个抓取接缝"与"add 落到 answers 端点"两条红；
* **delete 走既有级联（K1–K6）**——把 `cascade.delete_user` 换成"什么都不删"⇒ 用户的
  回答/文章/想法/评论都还在 ⇒ K1–K6 那条红；
* **不发明级联**——删 `answer` 时顺手把评论也删掉（spec-2 §4.2 明确禁止）⇒ "留下了 N 条
  评论"与"评论还在"两条红；
* **字节账**——把 `_record_fetch_bytes` 拿掉 ⇒ 抓取完成后 `used_bytes` 是 0 ⇒ add 那条红；
* **`--yes` 二次确认**——去掉"stdin 不是终端"那道判定 ⇒ 非交互环境去 `input()` ⇒ 退出码
  从 3 变 1（spec-4 §1.2 的"不许挂住"被绕过）⇒ 那条红；
* **二次确认的三种"没有终端"**——分别去掉 `stdin is None` 判定（AttributeError 穿出
  `main()`）与 `except EOFError`（Ctrl-D / Windows NUL 的 EOF 穿出 `main()`）⇒ 各一条红；
* **分页闸**——去掉"`data` 是数组且带 `paging`"那道闸 ⇒ 一页实体被当行投影 ⇒ R5 与 R1 红；
* **状态码与响应大小**——去掉"非 200 不读 body" ⇒ 403 的 body 被当数据（`read()` 被调）；
  去掉 `MAX_RESPONSE_BYTES` 上限 ⇒ 超大响应照读 ⇒ 各一条红。

## canary 是"守卫的守卫"，它自己也得能被证伪

`_canary` 干两件事，缺一不可：① **`PYTHONPATH` 顶到本工作区的 `src`**（不靠 pyproject、
也不靠机器上的 editable 安装）；② 断言 `import` 到的模块**文件就在那个 `src` 下**、且源码
里真的有这处变异。只查 `stdout` 含 `src/sentidb` 是**不够**的：干净 `git archive` 副本里，
editable 安装的**原仓库**也含这串子串——那时"变异有没有被加载"量到的是另一棵树。

用法：`python scripts/mutation_line6_corpus.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；跑变异时才有那道 git 闸门。

⚠️ **不许**在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改 `src/`**、
逐条跑点名用例、最后在 `finally` 里还原；中途被打断要
`git checkout -- src/sentidb/cli.py`。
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

CLI = "src/sentidb/cli.py"
CORPUS = "src/sentidb/corpus.py"

T_P1 = ("tests/test_corpus_cli.py::"
        "test_p1_a_user_cannot_touch_the_corpus_and_nothing_is_written")
T_ADD = ("tests/test_corpus_cli.py::"
         "test_admin_add_lands_the_row_and_the_vector_at_one_commit")
T_SEAM = ("tests/test_corpus_cli.py::"
          "test_the_three_corpus_commands_share_one_fetch_seam")
T_CASCADE = ("tests/test_corpus_cli.py::"
             "test_delete_of_a_user_runs_the_existing_cascade_k1_to_k6")
T_ANSWER = ("tests/test_corpus_cli.py::"
            "test_delete_of_an_answer_keeps_the_comments_and_says_how_many")
T_YES = ("tests/test_corpus_cli.py::"
         "test_delete_without_yes_is_a_usage_error_and_writes_nothing")
T_STDIN_NONE = ("tests/test_corpus_cli.py::"
                "test_the_confirmation_survives_a_missing_stdin")
T_EOF = ("tests/test_corpus_cli.py::"
         "test_the_confirmation_treats_eof_as_cancel")
T_PAGE = ("tests/test_corpus_cli.py::"
          "test_parse_raw_refuses_a_page_only_when_paging_is_present_and_names_the_kind")
T_PAGINATED = ("tests/test_corpus_cli.py::"
               "test_the_paginated_endpoint_families_refuse_a_page_as_a_row_projection")
T_HTTP = ("tests/test_corpus_cli.py::"
          "test_urllib_get_refuses_non_200_and_never_reads_the_body")
T_OVERSIZE = ("tests/test_corpus_cli.py::"
              "test_urllib_get_refuses_an_oversized_response")
T_ENDPOINT = ("tests/test_corpus_cli.py::"
              "test_an_unregistered_endpoint_family_is_refused_before_any_fetch")

# 锚点：**逐字**从源码抄下来的（脚本开工前会核每条恰好出现一次）
_ADMIN = ("        _require_admin(conn, principal_id, command=command)\n"
          "        store = _open_mm_store(args)")
_FETCH = "    raw = corpus._fetch_raw(task_key)"
_CASCADE = ("            if key.kind == \"user\":\n"
            "                reading = cascade.delete_user(store, key)")
_ANSWER_LEFT = ("                if key.kind == \"answer\":\n"
                "                    left = [item for item in cascade.references_to(store, [key])\n"
                "                            if item[2] == \"answer_id\"]")
_BYTES = "            _record_fetch_bytes(conn, principal_id, appdb.business_day(), raw_len)"
_YES = "    if stream is None or not stream.isatty():"
_STDIN_NONE = ("    stream = sys.stdin\n"
               "    if stream is None or not stream.isatty():")
_EOF_CATCH = "    except EOFError:"
_STATUS_200 = "            if status != 200:"
_SIZE_CAP = "    if len(body) > MAX_RESPONSE_BYTES:"
_PAGE_GUARD = '    if isinstance(payload.get("data"), list) and "paging" in payload:'
_ENDPOINT_GUARD = "    if template is None:"

MUTANTS = [
    ("M01 mm-corpus-* 不判 admin（P1 的门失效）", CLI,
     _ADMIN,
     "        pass  # MUTM01 不判角色\n"
     "        store = _open_mm_store(args)",
     "MUTM01", "sentidb.cli", [T_P1]),

    ("M02 语料命令绕过唯一抓取入口（不调 corpus._fetch_raw）", CLI,
     _FETCH,
     '    raw = b"{}"  # MUTM02 不取证：绕过唯一抓取入口',
     "MUTM02", "sentidb.cli", [T_SEAM, T_ADD]),

    ("M03 删用户不调既有级联（K1–K6 失效）", CLI,
     _CASCADE,
     "            if key.kind == \"user\":\n"
     "                reading = {\"answers\": 0, \"articles\": 0, \"pins\": 0, \"comments\": 0,\n"
     "                           \"comments_on_answers\": 0, \"entities\": 0,\n"
     "                           \"rows_deleted\": 0, \"dangling_refs\": []}  # MUTM03",
     "MUTM03", "sentidb.cli", [T_CASCADE]),

    ("M04 删 answer 时顺手带走评论（发明了 K3 之外的级联）", CLI,
     _ANSWER_LEFT,
     "                if key.kind == \"answer\":\n"
     "                    doomed = [item for item in cascade.references_to(store, [key])\n"
     "                              if item[2] == \"answer_id\"]\n"
     "                    store.delete_many([multimodel.DeleteOp(\n"
     "                        multimodel.EntityKey(\"comment\", str(item[1]))) for item in doomed])"
     "  # MUTM04\n"
     "                    left = [item for item in cascade.references_to(store, [key])\n"
     "                            if item[2] == \"answer_id\"]",
     "MUTM04", "sentidb.cli", [T_ANSWER]),

    ("M05 不记字节账（抓取完成后的回填失效）", CLI,
     _BYTES,
     "            pass  # MUTM05 不记字节账",
     "MUTM05", "sentidb.cli", [T_ADD]),

    ("M06 不判 --yes（非交互环境直接去读 stdin）", CLI,
     _YES,
     "    if False:  # MUTM06 不判二次确认",
     "MUTM06", "sentidb.cli", [T_YES]),

    ("M07 不判 stdin 是不是 None（AttributeError 穿出 main）", CLI,
     _STDIN_NONE,
     "    stream = sys.stdin\n"
     "    if not stream.isatty():  # MUTM07",
     "MUTM07", "sentidb.cli", [T_STDIN_NONE]),

    ("M08 不接 EOFError（Ctrl-D / NUL 的 EOF 穿出 main）", CLI,
     _EOF_CATCH,
     "    except ZeroDivisionError:  # MUTM08 不接 EOF",
     "MUTM08", "sentidb.cli", [T_EOF]),

    ("M09 不判分页对象（一页实体被当行投影）", CORPUS,
     _PAGE_GUARD,
     "    if False:  # MUTM09 不判分页对象",
     "MUTM09", "sentidb.corpus", [T_PAGE, T_PAGINATED]),

    ("M10 状态码不判（非 200 的 body 照读）", CORPUS,
     _STATUS_200,
     "            if False:  # MUTM10 不判状态码",
     "MUTM10", "sentidb.corpus", [T_HTTP]),

    ("M11 响应没有大小上限（整页/整库读进内存）", CORPUS,
     _SIZE_CAP,
     "    if False:  # MUTM11 不设大小上限",
     "MUTM11", "sentidb.corpus", [T_OVERSIZE]),

    ("M12 不认识的端点族也照拼 URL（去撞 404）", CORPUS,
     _ENDPOINT_GUARD,
     "    if False:  # MUTM12 不判端点族",
     "MUTM12", "sentidb.corpus", [T_ENDPOINT]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（cli.py 只加注释）", CLI,
     "def _corpus_write(args: argparse.Namespace, *, mode: str) -> int:",
     "# MUTMR1 反向 canary：这一行什么都不改\n"
     "def _corpus_write(args: argparse.Namespace, *, mode: str) -> int:",
     "MUTMR1", "sentidb.cli", [T_ADD]),
]


def _run(command, timeout=1800, env=None):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, env=env)


def _pythonpath_env():
    """子进程的 `PYTHONPATH`：**本工作区的 `src` 排在最前**。

    不这么做的话，子进程里的 `import sentidb` 会按机器的安装方式解析——今天这台机器是
    editable 安装，指向的是**原仓库**；在一份干净 `git archive` 副本里跑本脚本，canary 就会
    去 import 原仓库（它的源码里当然没有变异标记）⇒ 量到的是另一棵树。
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
    """G66 的读数：加载到的模块**真的带着这处变异**，而且**来自本工作区的 `src`**。

    只查输出里含 `src/sentidb` 是不够的（那是一条**恒真**的出处判定：editable 安装的原
    仓库也含这串子串）。这里改成两条真断言：模块文件的绝对路径在 `ROOT/src` 下、源码里
    有这处变异标记；并把 `PYTHONPATH` 顶到 `ROOT/src`，让解析不依赖安装方式。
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
