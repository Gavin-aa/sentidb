"""线 5 Task 2（一套身份 `EntityKey`）的变异测量：每条变异先证明**真的被加载**，再看用例咬不咬。

做法与 `mutation_line5_task1_segment_kind.py` 逐字同源（G66 的第 ③ 条办法：工作区里
原地改、跑、改回）。每条变异体带唯一标记（`MUTI..` / `MUTR..`），改完先在子进程里
import 目标模块、从 `inspect.getsource` 里确认标记在、并打印 `sentidb.__file__`
（必须是工作区的 `src/sentidb/...`）——没有这一步，"全杀"可能量的是没改过的代码。
这个项目被假绿骗过两次。

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 | 计划表里有吗 |
|---|---|---|
| 数字型 id 过一遍 `float` 再转回来 | `test_an_answer_key_keeps_the_numeric_id_exactly` | ✅（计划第 1 条） |
| 数字串不转 int（存成字符串） | `test_the_same_identity_from_either_entry_point` | ➕（G104 第 2 条） |
| hex 型 id 按形状转成数字 | `test_the_id_space_is_decided_by_the_kind…` | ➕（G104 第 1 条） |
| hex 型 id 转小写 | `test_a_user_key_keeps_the_32_hex_id_verbatim` | ➕（计划没写这条裁定） |
| 复合键排序后存（丢掉方向） | `test_two_different_edges_are_not_equal` | ✅（计划第 3 条） |
| 复合键用 `tuple(src_id)` 直接拆（计划的写法） | `test_a_string_is_never_split_into_two_endpoints` | ✅（计划第 2 条的**真实**入口） |
| 两个端点不做 user id 校验 | `test_the_two_endpoints_are_user_ids_not_anything_else` | ➕ |
| 空串端点放行 | 同上 | ➕ |
| `_coerce_kind` 对未知 kind 兜底成 `answer` | `test_normalize_refuses_a_kind_it_does_not_know` | ✅（计划第 4 条） |
| `kind` 存枚举成员而不是字符串 | `test_kind_is_a_plain_string…` | ➕（Task 1 里这条是等价变异，**这里不是**） |
| `as_tuple` 按数值序（不是字典序） | `test_as_tuple_is_the_key_the_bplus_tree_uses` | ➕ |
| `as_tuple` 丢掉 kind | 同上 | ➕ |
| `has_vector` 恒 True | `test_the_flags_of_every_kind…` | ➕ |
| `has_row` 恒 True | 同上 | ➕ |
| `is_composite` 恒 False | 同上 | ➕ |
| `src_id is None` 不单独判（落到类型校验） | `test_none_is_told_apart_from_a_wrong_type` | ➕（仓库规矩第 2 条） |
| `kind is None` 兜底成 `answer` | 同上 | ➕ |
| `normalize` 绕开 `__post_init__`（两个入口两份归一） | `test_the_same_identity_from_either_entry_point` | ➕（G104 第 2 条的要害） |
| 注册表把 `user` 声明成 `bigint` | `test_the_id_space_is_decided_by_the_kind…` | ➕ |
| 注册表漏声明的 kind 兜底成 `bigint` | `test_a_kind_the_registry_does_not_cover…` | ➕ |
| 空间名写错也不报错（落进数字型分支） | 同上 | ➕ |
| 去掉 `dataclass(order=True)`（键不再可排序） | `test_keys_are_ordered_so_they_can_be_sorted…` | ➕ |

反向 canary（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据本身
有问题。第一次跑这条脚本时 R02 就被 `tests/test_doc_references.py` **假杀**过一次
（单独应用 R02、只跑那两条检查器用例是绿的），所以脚本里加了**还原后基线复核**：
全量里红的用例先在还原后的树上再跑一遍，还原后还红的**不算这个变异杀的**。
Task 1 的脚本是硬编码"已知红"文件名，这里改成量出来的——不靠名单。

用法：`python scripts/mutation_line5_task2_identity.py [前缀 …]`；跑完自动还原，
跑之前要求被改的源文件在 git 里干净，跑完再核对一次。
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
from mutation_anchors import clean_tree_problem, gate_problems  # --check 严格闸门：去注释/空白后 `new` 必须真的不同（反向 canary 按名字豁免）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

IDENTITY = "src/sentidb/identity.py"
TESTS = "tests/test_identity.py"

# ⚠️ 这个名字 2026-10-02 改过（加第七种 `comment` 时 ✓）：用例名里原来带
# "six" ✗，加了 kind 就名不副实 ✓。**改名必须改这里** ✗ —— 不改的话
# 这个变异体会变成"没跑任何用例 ⇒ 杀掉 0/1" ✗（本仓库踩过一次 ✓）。
T_KINDS = f"{TESTS}::test_the_declared_kinds_are_exactly_these"
T_HEX = f"{TESTS}::test_a_user_key_keeps_the_32_hex_id_verbatim"
T_NUMERIC = f"{TESTS}::test_an_answer_key_keeps_the_numeric_id_exactly"
T_SPACE = f"{TESTS}::test_the_id_space_is_decided_by_the_kind_not_by_the_shape_of_the_value"
T_DIGITS = f"{TESTS}::test_a_digit_string_that_is_not_a_plain_number_is_refused"
T_PAIR = f"{TESTS}::test_a_follow_edge_key_is_a_normalized_pair_not_a_row_number"
T_DIFFERENT = f"{TESTS}::test_two_different_edges_are_not_equal"
T_NOTSPLIT = f"{TESTS}::test_a_string_is_never_split_into_two_endpoints"
T_ENDPOINTS = f"{TESTS}::test_the_two_endpoints_are_user_ids_not_anything_else"
T_UNKNOWN = f"{TESTS}::test_normalize_refuses_a_kind_it_does_not_know"
T_NONE = f"{TESTS}::test_none_is_told_apart_from_a_wrong_type"
T_SAME = f"{TESTS}::test_the_same_identity_from_either_entry_point"
T_KINDSTR = f"{TESTS}::test_kind_is_a_plain_string_because_it_goes_on_disk_and_into_dicts"
T_REGISTRY = f"{TESTS}::test_every_kind_declares_its_id_space"
T_DRIFT = f"{TESTS}::test_a_kind_the_registry_does_not_cover_is_refused_not_defaulted"
T_ASTUPLE = f"{TESTS}::test_as_tuple_is_the_key_the_bplus_tree_uses"
T_ORDER = f"{TESTS}::test_keys_are_ordered_so_they_can_be_sorted_without_a_key_function"
T_FLAGS = f"{TESTS}::test_the_flags_of_every_kind_are_the_source_schematic_facts"
T_CONTRACT = f"{TESTS}::test_the_interface_the_later_tasks_use_is_the_one_defined_here"

_HEX_RETURN = ('            raise ValueError(f"{where} 不能是空串（源数据里没有这一行）")\n'
               '        return src_id')

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("I01 数字型 id 过一遍 float 再转回来（19 位数字会差 8）", IDENTITY,
     "        return int(src_id)\n"
     '    # 注意这里**不写 `try: int(src_id)`**',
     "        return int(float(src_id))  # MUTI01\n"
     '    # 注意这里**不写 `try: int(src_id)`**',
     "MUTI01", "sentidb.identity", [T_NUMERIC]),

    ("I02 数字串不转 int（同一个实体两个键）", IDENTITY,
     "        return int(src_id)\n"
     '    # 注意这里**不写 `try: int(src_id)`**',
     "        return src_id  # MUTI02\n"
     '    # 注意这里**不写 `try: int(src_id)`**',
     "MUTI02", "sentidb.identity", [T_SAME, T_SPACE, T_DIGITS]),

    ("I03 hex 型 id 按形状转成数字（全数字的 hex 会变成 int）", IDENTITY,
     _HEX_RETURN,
     _HEX_RETURN.replace("return src_id",
                         "return int(src_id) if src_id.isdigit() else src_id  # MUTI03"),
     "MUTI03", "sentidb.identity", [T_SPACE, T_HEX]),

    ("I04 hex 型 id 转小写（偷偷做一处加工）", IDENTITY,
     _HEX_RETURN,
     _HEX_RETURN.replace("return src_id", "return src_id.lower()  # MUTI04"),
     "MUTI04", "sentidb.identity", [T_HEX]),

    ("I05 复合键排序后存（(A→B) 与 (B→A) 撞成一条）", IDENTITY,
     '        return (_coerce_src_id(_Kind.USER, src_id[0], where=f"{where} 的第一个元素"),\n'
     '                _coerce_src_id(_Kind.USER, src_id[1], where=f"{where} 的第二个元素"))',
     "        first, second = sorted(src_id)  # MUTI05\n"
     '        return (_coerce_src_id(_Kind.USER, first, where=f"{where} 的第一个元素"),\n'
     '                _coerce_src_id(_Kind.USER, second, where=f"{where} 的第二个元素"))',
     "MUTI05", "sentidb.identity", [T_DIFFERENT, T_PAIR]),

    ("I06 复合键用 tuple(src_id) 直接拆（计划的写法：\"ab\" → ('a','b')）", IDENTITY,
     "        if not isinstance(src_id, (tuple, list)):",
     "        if False:  # MUTI06",
     "MUTI06", "sentidb.identity", [T_NOTSPLIT, T_PAIR, T_ENDPOINTS]),

    ("I07 两个端点不做 user id 校验（(1, 2) 也能当边）", IDENTITY,
     '        return (_coerce_src_id(_Kind.USER, src_id[0], where=f"{where} 的第一个元素"),\n'
     '                _coerce_src_id(_Kind.USER, src_id[1], where=f"{where} 的第二个元素"))',
     "        return (src_id[0], src_id[1])  # MUTI07",
     "MUTI07", "sentidb.identity", [T_ENDPOINTS]),

    ("I08 空串端点放行（源数据里没有这一行）", IDENTITY,
     '        if not src_id:\n'
     '            raise ValueError(f"{where} 不能是空串（源数据里没有这一行）")',
     '        if False:  # MUTI08\n'
     '            raise ValueError(f"{where} 不能是空串（源数据里没有这一行）")',
     "MUTI08", "sentidb.identity", [T_ENDPOINTS]),

    ("I09 未知 kind 兜底成 answer", IDENTITY,
     "    try:\n"
     "        return _Kind(kind)\n"
     "    except ValueError:\n"
     '        raise ValueError(f"没有这种实体：{kind!r}；可用：{_available()}") from None',
     "    try:\n"
     "        return _Kind(kind)\n"
     "    except ValueError:\n"
     "        return _Kind.ANSWER  # MUTI09",
     "MUTI09", "sentidb.identity", [T_UNKNOWN]),

    ("I10 kind 存枚举成员而不是字符串", IDENTITY,
     '        object.__setattr__(self, "kind", resolved.value)',
     '        object.__setattr__(self, "kind", resolved)  # MUTI10',
     "MUTI10", "sentidb.identity", [T_KINDSTR, T_CONTRACT]),

    ("I11 as_tuple 按数值序（不是字典序）", IDENTITY,
     "        return (self.kind, str(self.src_id))",
     '        return (self.kind, f"{int(self.src_id):020d}"  # MUTI11\n'
     "                if isinstance(self.src_id, int) else str(self.src_id))",
     "MUTI11", "sentidb.identity", [T_ASTUPLE]),

    ("I12 as_tuple 丢掉 kind（跨 kind 会撞键）", IDENTITY,
     "        return (self.kind, str(self.src_id))",
     '        return ("", str(self.src_id))  # MUTI12',
     "MUTI12", "sentidb.identity", [T_ASTUPLE, T_DIFFERENT]),

    ("I13 has_vector 恒 True", IDENTITY,
     "        return _Kind(self.kind) in VECTORIZABLE",
     "        return True  # MUTI13",
     "MUTI13", "sentidb.identity", [T_FLAGS]),

    ("I14 has_row 恒 True（follow 也被要求有关系行）", IDENTITY,
     "        return _Kind(self.kind) in HAS_ROW",
     "        return True  # MUTI14",
     "MUTI14", "sentidb.identity", [T_FLAGS]),

    ("I15 is_composite 恒 False", IDENTITY,
     '        return _ID_SPACE.get(_Kind(self.kind)) == "composite"',
     "        return False  # MUTI15",
     "MUTI15", "sentidb.identity", [T_FLAGS, T_PAIR]),

    ("I16 src_id is None 不单独判（落到类型校验，报错说的是别的事）", IDENTITY,
     "    if src_id is None:\n"
     '        raise ValueError(f"{where} 不能是 None（None 不是一个 id）")',
     "    if src_id is None and False:  # MUTI16\n"
     '        raise ValueError(f"{where} 不能是 None（None 不是一个 id）")',
     "MUTI16", "sentidb.identity", [T_NONE]),

    ("I17 kind is None 兜底成 answer", IDENTITY,
     '        raise ValueError(f"实体类型不能是 None；可用：{_available()}")',
     "        return _Kind.ANSWER  # MUTI17",
     "MUTI17", "sentidb.identity", [T_NONE]),

    ("I18 normalize 绕开 __post_init__（两个入口两份归一）", IDENTITY,
     "    return EntityKey(_coerce_kind(kind).value, src_id)",
     "    key = EntityKey.__new__(EntityKey)  # MUTI18\n"
     '    object.__setattr__(key, "kind", _coerce_kind(kind).value)\n'
     '    object.__setattr__(key, "src_id", src_id)\n'
     "    return key",
     "MUTI18", "sentidb.identity", [T_SAME, T_PAIR, T_SPACE]),

    ("I19 注册表把 user 声明成 bigint（全数字的 hex 用户 id 又会被转成整数）", IDENTITY,
     '    _Kind.USER: "hex",              # CHAR(32)：32 位 hex 串，**原样保留**',
     '    _Kind.USER: "bigint",  # MUTI19',
     "MUTI19", "sentidb.identity", [T_SPACE, T_REGISTRY, T_HEX]),

    ("I20 注册表漏声明的 kind 兜底成 bigint（静默按数字处理）", IDENTITY,
     "    try:\n"
     "        return _ID_SPACE[resolved]\n"
     "    except KeyError:\n"
     "        raise ValueError(\n"
     '            f"{resolved.value} 没有声明 id 空间——`identity._ID_SPACE` 漏了它；"\n'
     '            f"已声明：{\', \'.join(kind.value for kind in _ID_SPACE)}") from None',
     '    return _ID_SPACE.get(resolved, "bigint")  # MUTI20',
     "MUTI20", "sentidb.identity", [T_DRIFT]),

    ("I21 注册表里写了个不认识的空间名也不报错（落进数字型分支）", IDENTITY,
     "    if space != \"bigint\":                       # 注册表里写了一个不认识的空间名",
     "    if False:  # MUTI21",
     "MUTI21", "sentidb.identity", [T_DRIFT]),

    ("I22 去掉 dataclass 的 order=True（键不再可排序）", IDENTITY,
     "@dataclass(frozen=True, order=True)",
     "@dataclass(frozen=True)  # MUTI22",
     "MUTI22", "sentidb.identity", [T_ORDER]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它们必须活下来
REVERSE = [
    ("R01 空变异（identity.py 的注册表上方只加注释）", IDENTITY,
     "#: 哪些 kind 可向量化（决定它有没有向量投影，见 spec §5.1 与 §6 的 I-MODEL）。",
     "# MUTR01 反向 canary：这一行什么都不改\n"
     "#: 哪些 kind 可向量化（决定它有没有向量投影，见 spec §5.1 与 §6 的 I-MODEL）。",
     "MUTR01", "sentidb.identity", [T_FLAGS]),

    ("R02 空变异（normalize 上方只加注释）", IDENTITY,
     "def normalize(kind, src_id) -> EntityKey:",
     "# MUTR02 反向 canary：这一行什么都不改\n"
     "def normalize(kind, src_id) -> EntityKey:",
     "MUTR02", "sentidb.identity", [T_SAME, T_CONTRACT]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——写回去的只有锚点那几个字节不同（G94 的教训）。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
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
    return path, original


def _node_id(failed_line: str) -> str:
    """pytest 的 FAILED 行 → 节点 id（去掉后面那段 ` - AssertionError: …`）。

    **这里不能写一个像路径的例子**（第一版写了"`FAILED tests/…::…`"那种字面量，
    于是 `scripts/check_doc_references.py` 把它当成一处悬空引用，全量复核里
    `test_doc_references.py` 直接红——这正是那个检查器自己的 docstring 警告过的坑：
    写判据的时候，判据本身也在被检查）。所以这里只用文字描述格式。
    """
    return failed_line.split(" ", 1)[1].split(" - ")[0].strip()


def _baseline_red(path, original, real_failures) -> set:
    """这些用例在**还原后**的树上还红不红？还红的那几条不算这个变异杀的。

    改法：把文件还原 → 只跑那几条 → 记下还原后仍红的节点 → 再把变异体写回去
    （循环末尾的 `finally` 无论如何都会还原成 `original`）。
    """
    node_ids = [_node_id(line) for line in real_failures]
    io.open(path, "w", encoding="utf-8", newline="").write(original)
    baseline = _run([PY, "-m", "pytest", "-q", *node_ids])
    return {_node_id(line) for line in baseline.stdout.splitlines()
            if line.startswith("FAILED")}


def _canary(module, marker):
    """G66 的读数：加载到的模块**真的带着这处变异**，而且来自工作区的 `src`。"""
    code = (
        "import inspect\n"
        f"import {module} as mod\n"
        "source = inspect.getsource(mod)\n"
        f"assert {marker!r} in source, 'MUTANT NOT LOADED'\n"
        "import sentidb\n"
        "print(sentidb.__file__)\n"
    )
    return _run([PY, "-c", code], timeout=120)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":           # 只查锚点（不动任何字节）
        for item in MUTANTS + REVERSE:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 and not gate_problems(name, old, new) else 'BAD'} {name}: 锚点 {count} 次、"
                  f"变异{'有' if not gate_problems(name, old, new) else '**没有**'}改动")
        # **闸门必须会失败**（2026-10-01）：锚点过期/歧义、或变异等于原文（等价变异），
        # 一律非零退出。原先这里只打印不失败 —— 一个不会失败的闸门等于没有闸门。
        problems = [it[0] for it in MUTANTS + REVERSE
                    if _read(os.path.join(ROOT, it[1])).replace("\r\n", "\n").count(it[2]) != 1
                    or it[3] == it[2]
                    or gate_problems(it[0], it[2], it[3])]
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
            ok = loaded.returncode == 0 and os.path.join("src", "sentidb") in loaded.stdout
            if not ok:
                results.append((name, "CANARY-FAILED", loaded.stdout + loaded.stderr))
                print(f"[CANARY-FAILED] {name}\n{loaded.stdout}{loaded.stderr}")
                continue
            target = _run([PY, "-m", "pytest", "-q", *tests])
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR", target.stdout[-500:]))
                print(f"[HARNESS-ERROR] {name}\n{target.stdout[-800:]}")
                continue
            killed = target.returncode != 0
            scope, tail = "目标用例", target.stdout
            if not killed:
                # 目标用例没杀 ⇒ 用**全量**再确认一次（免得把"杀它的用例在别的文件"误报成存活）
                full = _run([PY, "-m", "pytest", "-q"])
                if not _collected_ok(full.stdout):
                    results.append((name, "HARNESS-ERROR", full.stdout[-500:]))
                    continue
                real = [line for line in full.stdout.splitlines() if line.startswith("FAILED")]
                # **假杀防线**：全量里红的用例，先在**还原后**的树上再跑一遍——还原后也红的
                # 与本变异无关（第一次跑这条脚本时 R02 就被 `test_doc_references.py` 假杀过一次，
                # 而单独应用 R02 再跑那两条是绿的）。Task 1 的脚本是硬编码"已知红"文件名，
                # 这里改成量出来的：不靠名单，靠"还原后还红不红"。
                if real:
                    base_red = _baseline_red(path, original, real)
                    real = [line for line in real if _node_id(line) not in base_red]
                killed, scope = bool(real), "全量"
                tail = "\n".join(real) or full.stdout
            dead = [line for line in tail.splitlines() if line.startswith("FAILED")]
            results.append((name, "DEAD" if killed else "SURVIVED",
                            f"[{scope}] " + ("; ".join(dead[:3]) or tail.strip().splitlines()[-1])))
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} ({scope}) "
                  f"loaded={loaded.stdout.strip()}")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    dead = sum(1 for item in results if item[1] == "DEAD")
    print(f"\n杀掉 {dead} / {len(results)}（其中 {len(REVERSE)} 条反向 canary 必须存活）")

    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem


if __name__ == "__main__":
    main()
