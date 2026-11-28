"""线 6 / T-g（`request` 三条流程 + `mm-request`）的变异测量。

**为什么要有这个脚本**：T-g 的判据全是**流程式**的（"谁写申请 / 谁扣配额 / 谁写成员行"），
最容易被写成"命令退 0 就绿"。每条承重语义配一个能杀的变异体：

* **申请幂等**——去掉 `create_request` 里"已有未结申请就返回同一条"的判定 ⇒ 并发两条
  都会过外层查重、第二条撞 `request_open` 唯一索引 ⇒ 并发用例红（顺序调用在外层就
  return，内层复查不可达，所以 M01 的目标用例**必须**包含并发那条）；
* **流程 B 扣一次配额**——把 `_charge_command` 拿掉 ⇒ `used_cmds` 是 0 ⇒ 流程 B 红；
* **`seq` = 这次提交的号**——`ingest_raw` 返回 `head - 1` ⇒ P5 红；
* **成员行用提交后再读的 head**——`at_seq` 改成 `request.seq` ⇒ 交错提交下成员行落在
  旧 head ⇒ P6 的 `at_seq == head` 红；
* **P9 主库已有就不抓取**——把"已有 ⇒ 直接加入"改掉 ⇒ 注入的 fake 被调用 ⇒ P9 红；
* **`make_task_key` 的形状校验**——去掉最终正则检查 ⇒ 非法输入不再被拒 ⇒ 形状用例红；
* **D-51 那格**——把 admin 门改成空操作 ⇒ user 能审批 ⇒ D-51 红；
* **D-57 / R2 的 fail-closed**——去掉 `1 ≤ seq ≤ head` 的判定 ⇒ note 变成"实体不在
  主库"、0/负数/越界都放行 ⇒ D-57 与 R2 用例红；
* **R9 的"行 + 向量同一个提交点"**（T-h 交接后）——把 `store.put(…, vector=…)` 退回
  `put_row` ⇒ `get_vector` 变回 None、向量检索也找不到它 ⇒ 行/向量用例红；
* **R4 的"真实抓取"**（T-h 交接后）——`_fetch_raw` 不调传输层、直接 `return b""` ⇒
  注入的 `_http_get` 一次都不被调用 ⇒ R4 的"URL 逐字是那个端点"红。

用法：`python scripts/mutation_line6_request.py [前缀 …]`（不给前缀就跑全部）。
`--check` **只核锚点、不动任何字节、也不调 git**；跑变异时才有那道 git 闸门。

⚠️ **不许**在没有 `--check` 的情况下让本脚本跑起来就不管：它会**原地改 `src/`**、
逐条跑点名用例、最后在 `finally` 里还原；中途被打断要
`git checkout -- src/sentidb/appdb.py src/sentidb/cli.py src/sentidb/corpus.py`。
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
CORPUS = "src/sentidb/corpus.py"

T_P8 = ("tests/test_request.py::"
        "test_p8_the_same_key_requested_twice_is_one_row_and_prints_its_state")
T_P5 = ("tests/test_request.py::"
        "test_p5_p6_the_fetch_path_records_the_post_commit_seq_and_joins_at_the_head")
T_P6_HEAD = ("tests/test_request.py::"
             "test_p6_the_member_row_uses_the_head_read_after_the_commit")
T_P9 = ("tests/test_request.py::"
        "test_p9_an_existing_entity_is_joined_without_fetching_and_seq_stays_null")
T_KEY = "tests/test_request.py::test_the_task_key_shape_is_the_crawler_contract"
T_KEY_INVALID = ("tests/test_request.py::"
                 "test_make_task_key_refuses_inputs_that_would_break_the_contract")
T_ROW_NO_VECTOR = ("tests/test_request.py::"
                   "test_ingest_writes_the_vector_projection_too")
T_D51 = "tests/test_request.py::test_d51_a_user_cannot_approve_or_reject"
T_D57 = "tests/test_request.py::test_a_request_seq_beyond_the_current_head_fails_closed"
T_FLOW_B = ("tests/test_request.py::"
            "test_flow_b_charges_once_writes_a_pending_request_and_no_member_row")
T_CONCURRENT = ("tests/test_request.py::"
                "test_create_request_is_idempotent_under_two_concurrent_writers")
T_R1 = ("tests/test_request.py::"
        "test_a_crash_between_ingest_and_join_resumes_without_refetching")
T_R2 = [("tests/test_request.py::"
         "test_a_non_positive_request_seq_fails_closed[0]"),
        ("tests/test_request.py::"
         "test_a_non_positive_request_seq_fails_closed[-1]")]
T_R3 = ("tests/test_request.py::"
        "test_an_index_failure_after_the_corpus_commit_is_not_called_zero_bytes")
#: 同一句失败文案的**语料命令那一侧**（T-h 抽出来的 `_corpus_ingest_failure_note`）
T_INDEX = ("tests/test_corpus_cli.py::"
           "test_an_index_failure_after_the_corpus_commit_says_the_corpus_was_committed")
T_R4 = ("tests/test_request.py::"
        "test_the_real_fetch_path_fetches_through_the_injected_transport")

# 锚点：**逐字**从源码抄下来的（脚本开工前会核每条恰好出现一次）
_IDEMPOTENT = ('        existing = open_request(conn, store_id=store_id, requested_by=pid,\n'
               '                                kind=text_kind, src_id=text_id)\n'
               '        if existing is not None:\n'
               '            row = existing                     # 另一个写者先到了：同一条，不重复扣')
_CHARGE = ('            require_command_quota(conn, pid, day)\n'
           '            _charge_command(conn, pid, day)    # 只记账、不判阈值（阈值在上一行）')
_SEQ = ("    if vector is None:\n"
        "        store.put_row(key, values)                # 裁定①：没有文本 ⇒ 不欠向量\n"
        "    else:\n"
        "        store.put(key, row=values, vector=vector)\n"
        "    return int(store.head)")
_AT_SEQ = "                         at_seq=head, store_head=head, store_id=store_id)"
_P9 = ('        if store.get_row(key) is not None:\n'
       '            # P9：主库已有（且 request.seq 为 NULL ⇒ 没有为它提交过语料）⇒ 不再抓取。')
_TASK_KEY = "    if TASK_KEY_PATTERN.fullmatch(key) is None:"
_ADMIN = ('    role = None if row is None else str(row["role"])\n'
          '    if row is None or role != "admin":\n'
          '        name = f"（{row[\'name\']}）" if row is not None else ""')
_SEQ_GT_HEAD = "            if recorded < 1 or recorded > head:"
_INGEST_ROW = "        store.put(key, row=values, vector=vector)"
_PROGRESS = ("        _persist_ingest_progress(conn, request_row, seq=int(seq), "
             "raw_len=raw_len)")
_HEAD_ADVANCED = "    if head_after > head_before:"
_RAW_HTTP = "    return _http_get(build_fetch_url(task_key))"
_CHECK_TOKEN = '    _check_token(text_id, what="task_key 的 src_id")'

MUTANTS = [
    ("M01 去掉申请幂等（已有未结申请也照插）", APP,
     _IDEMPOTENT,
     '        existing = open_request(conn, store_id=store_id, requested_by=pid,\n'
     '                                kind=text_kind, src_id=text_id)\n'
     '        if False:  # MUTM01\n'
     '            row = existing                     # 另一个写者先到了：同一条，不重复扣',
     "MUTM01", "sentidb.appdb", [T_P8, T_CONCURRENT]),

    ("M02 流程 B 不扣命令配额", APP,
     _CHARGE,
     "            require_command_quota(conn, pid, day)\n"
     "            pass  # MUTM02 不扣配额",
     "MUTM02", "sentidb.appdb", [T_FLOW_B]),

    ("M03 seq 记成提交前的 head（不是这次提交的号）", CORPUS,
     _SEQ,
     "    if vector is None:\n"
     "        store.put_row(key, values)                # 裁定①：没有文本 ⇒ 不欠向量\n"
     "    else:\n"
     "        store.put(key, row=values, vector=vector)\n"
     "    return int(store.head) - 1  # MUTM03",
     "MUTM03", "sentidb.corpus", [T_P5]),

    ("M04 成员行 at_seq 用 request.seq（不是提交后再读的 head）", CLI,
     _AT_SEQ,
     "                         at_seq=(seq if seq is not None else head), "
     "store_head=head, store_id=store_id)  # MUTM04",
     "MUTM04", "sentidb.cli", [T_P6_HEAD]),

    ("M05 主库已有也照抓（P9 的'不抓取'失效）", CLI,
     _P9,
     '        if False:  # MUTM05\n'
     '            # P9：主库已有（且 request.seq 为 NULL ⇒ 没有为它提交过语料）⇒ 不再抓取。',
     "MUTM05", "sentidb.cli", [T_P9]),

    ("M06 make_task_key 不校验拼出来的形状", CORPUS,
     _TASK_KEY,
     "    if False:  # MUTM06",
     "MUTM06", "sentidb.corpus", [T_KEY, T_KEY_INVALID]),

    ("M07 审批不判 admin（user 也能批）", CLI,
     _ADMIN,
     '    if False:  # MUTM07\n'
     '        name = f"（{row[\'name\']}）" if row is not None else ""',
     "MUTM07", "sentidb.cli", [T_D51]),

    ("M08 去掉 seq 合法性检查（0 / 负数 / 越界都放行）", CLI,
     _SEQ_GT_HEAD,
     "            if False:  # MUTM08",
     "MUTM08", "sentidb.cli", [T_D57, *T_R2]),

    ("M09 ingest_raw 不写向量投影（R9 的交接退回 T-g 的样子）", CORPUS,
     _INGEST_ROW,
     "        store.put_row(key, values)  # MUTM09 向量投影不写",
     "MUTM09", "sentidb.corpus", [T_ROW_NO_VECTOR]),

    ("M10 不落 R1 的两阶段进度（approved + seq + 字节）", CLI,
     _PROGRESS,
     "        pass  # MUTM10 不落两阶段进度",
     "MUTM10", "sentidb.cli", [T_R1]),

    ("M11 失败文案一律说零字节（不看 head 是否前进）", CLI,
     _HEAD_ADVANCED,
     "    if False:  # MUTM11 不看 head",
     "MUTM11", "sentidb.cli", [T_R3, T_INDEX]),

    ("M12 _fetch_raw 不调传输层、直接返回空字节（「抓到了」是装出来的）", CORPUS,
     _RAW_HTTP,
     '    return b""  # MUTM12 不取证：接缝装成"抓到了"',
     "MUTM12", "sentidb.corpus", [T_R4]),

    ("M13 不校验 task_key 的 src_id（`_check_token` 失效）", CORPUS,
     _CHECK_TOKEN,
     "    pass  # MUTM13 不校验 task_key 的 token",
     "MUTM13", "sentidb.corpus", [T_KEY_INVALID]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它必须活下来
REVERSE = [
    ("R01 空变异（corpus.py 只加注释）", CORPUS,
     "def _fetch_raw(task_key: str) -> bytes:",
     "# MUTMR1 反向 canary：这一行什么都不改\n"
     "def _fetch_raw(task_key: str) -> bytes:",
     "MUTMR1", "sentidb.corpus", ["tests/test_request.py"]),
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
