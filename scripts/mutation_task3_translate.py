#!/usr/bin/env python
"""Task 3（谓词 AST → 参数化 SQL）的变异测量：证明每个改动点**真的**被钉住了。

每一条变异体都对应一条"必须死"的用例（都在 `tests/test_translate.py`，
另有 `tests/test_predicate.py` 那条 `1.2.3` 的）：

**四个改动点各来一条**（上一轮 Task 3 就是少接了其中一处而整条路走不通）：

* **M1 字面量拼进 SQL 文本**（Compare 分支把占位符换成 `{node.value!r}`）——注入面的本体。
  该被 `test_literals_never_appear_in_the_sql_text`（注入串）与
  `test_a_simple_comparison_becomes_a_placeholder`（SQL 文本逐字相等）杀掉。
* **M2 `_split` 不查 schema**（`schema.column_type(...)` → `pass`）——"拼错的列名当场炸"
  被拆掉，只剩执行期 SQLite 的英文报错。该被 `test_a_field_is_checked_against_the_schema_at_translate_time` 杀。
* **M3 `IN` / `NOT IN` 反了**——查到**补集**，而计划原文的五条用例一条都没碰过 `negated`。
* **M4 `IN` 只渲染一个占位符**——值与列数对不上（SQLite 当场炸，但报错是英文的）。
* **M5 别名被忽略**（`aliases.get(table, table)` → `table`）——多表 JOIN 里指到错的那张表。
* **M6 `and` 的每一段不包括号**——`a AND b OR c` 靠 SQL 优先级读出另一个意思。
* **M7 `!=` 不映到 `<>`**——同一件事两种写法在 SQL 文本上不同。
* **M8 未知节点不再报中文**——CLI/Web 契约（一句中文，不吐 traceback）被拆掉。
* **M9 字段校验退回 `field not in _FIELDS`**（就是上一轮 Task 3 的死因：带点字段被当未知字段）。
* **M10 `Compare.evaluate` 直接查内置表**——多表字段吐 `KeyError` 而不是那句中文。
* **M11 `_coerce_literal` 直接查内置表**——`表.列` 在解析期就 `KeyError`。
* **M12 词法不允许标识符里出现 `.`**——`answers.voteup_count` 根本写不出来。
* **M13 `register_fields` 不再拒绝覆盖内置四项**——线 1 的 33 条契约可以被悄悄改掉。
* **M14 两个词法分支换个顺序**（数字分支被挪到标识符分支**之后**）——`doc_id = 1.2.3`
  从「无法解析数字」变成「`doc_id` 后面需要一个值」。这是个**边界**变异体：它证明那条
  边界用例（`test_a_dotted_ident_does_not_swallow_a_malformed_number`）真的在守东西。
  注意"给标识符分支加个 `ch.isdigit()`"那种一行改动是**等价**的（数字先被上面的分支吃掉），
  所以这里换的是整段分支顺序，不是一行条件。
* **M15 `InSet.evaluate` 直接查内置表**——内存路径上**注册过**的字段（真实数据那条
  对拍用例用的就是它）会 `KeyError`：这一条是"对拍用例不止是对拍，还在守内存路径"的证据。

**R1/R2 反向 canary**：在翻译器与谓词层各挑一个锚点、只加注释（必须存活）——
证明"杀掉"来自行为变化，不是来自"碰了这个文件就会红"。

两道已知的闸照旧（见本目录其余变异脚本的同名说明；迁移闸那支已随 C 批删除）：canary 确认变异体**真的被加载**
（标记 + `sentidb.__file__` 指向工作区 `src`），`_collected_ok` 挡住"目标写成裸字符串
⇒ `no tests ran` 被读成 DEAD"。源文件读写全部 `newline=""`，还原是**逐字节**的。

用法：`python scripts/mutation_task3_translate.py [前缀 …]`（`--check` 只核锚点）。
跑之前被改的文件必须是干净的。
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
TRANSLATE = "src/sentidb/relational/translate.py"
PREDICATE = "src/sentidb/predicate.py"
T = "tests/test_translate.py"

T_SIMPLE = f"{T}::test_a_simple_comparison_becomes_a_placeholder"
T_INJECTION = f"{T}::test_literals_never_appear_in_the_sql_text"
T_IN = f"{T}::test_in_list_becomes_one_placeholder_per_value"
T_NOTIN = f"{T}::test_not_in_keeps_the_negation"
T_OPS = f"{T}::test_every_comparison_operator_maps_to_sql"
T_NEST = f"{T}::test_and_or_not_nest_with_parentheses"
T_ALIAS = f"{T}::test_an_unaliased_table_falls_back_to_its_own_name"
T_BARE = f"{T}::test_a_bare_column_is_rejected_because_multi_table_queries_need_qualification"
T_BARE_NODE = f"{T}::test_the_translator_itself_rejects_a_bare_column"
T_SCHEMA = f"{T}::test_a_field_is_checked_against_the_schema_at_translate_time"
T_BUILTIN = f"{T}::test_the_built_in_document_fields_have_no_relational_column"
T_MYSTERY = f"{T}::test_an_unknown_node_type_is_rejected_in_chinese"
T_EVAL = f"{T}::test_a_multi_table_field_cannot_be_evaluated_in_memory_and_says_so_in_chinese"
T_REGISTER = f"{T}::test_register_fields_plugs_a_field_into_the_memory_path"
T_NOOVERWRITE = f"{T}::test_register_fields_refuses_to_overwrite_a_built_in"
T_BADNUM = f"{T}::test_a_dotted_ident_does_not_swallow_a_malformed_number"
T_E2E = f"{T}::test_the_sql_path_and_the_in_memory_path_agree_on_the_real_database"
T_PRED_BADNUM = "tests/test_predicate.py::test_bad_numbers_are_rejected_in_chinese_with_a_column"

# ---- translate.py 的锚点 ----

A_COMPARE = (
    "    if isinstance(node, Compare):\n"
    "        table, column = _split(node.field)\n"
    '        qual = f"{aliases.get(table, table)}.{column}"\n'
    "        params.append(node.value)\n"
    '        return f"{qual} {_OP[node.op]} ?", params\n'
)
A_INSET = (
    "    if isinstance(node, InSet):\n"
    "        table, column = _split(node.field)\n"
    '        qual = f"{aliases.get(table, table)}.{column}"\n'
    "        params.extend(node.values)\n"
    '        marks = ", ".join("?" for _ in node.values)\n'
    '        kw = "NOT IN" if node.negated else "IN"\n'
    '        return f"{qual} {kw} ({marks})", params\n'
)
A_AND = '        return " AND ".join(f"({sql})" for sql, _ in parts), params\n'
A_OP_NE = '"!=": "<>", "<>": "<>",\n'
A_SCHEMA = '    schema.column_type(table, column)          # 不存在就当场报错，别拖到执行期\n'
A_MYSTERY = '    raise ValueError(\n        f"这类谓词还翻译不了：{type(node).__name__}"\n'

# M14 是"分支顺序被写反"的现场还原，所以锚点得是**整段两个分支**（不是一行）。
# 两次踩坑都记在这里，免得后人"简化"成一行：
#
# 1. 只把 `ch.isdigit()` 加到标识符分支的条件上 → **等价变异体**（数字永远先被上面的
#    数字分支吃掉）⇒ 必然 SURVIVED，只会让人误以为用例没用。
# 2. 只把两段代码换个顺序（条件跟着一起换）→ 也是**等价变异体**：标识符分支的条件
#    仍然是 `ch.isalpha() or ch == "_"`，`1.2.3` 照样走数字分支。
#    （实测：第一次这么写，M14 在全量 1456 条下 SURVIVED。）
#
# 所以真正的变异体是**两者一起**：标识符分支挪到前面，并且接受数字起手——
# 也就是"放开标识符里的 `.` 时顺手把数字也收进来"这一类错法。
_IDENT_HEAD = '        if ch.isalpha() or ch == "_":\n'
_PRED_SOURCE = io.open(os.path.join(ROOT, PREDICATE), encoding="utf-8",
                       newline="").read().replace("\r\n", "\n")
_NUM_START = '        if ch.isdigit() or (ch == "-" and i + 1 < n and text[i + 1].isdigit()):\n'
_IDENT_TAIL = ('            tokens.append(_Token("ident", text[start:i], start))\n'
               "            continue\n")
_NUM_END = _PRED_SOURCE.index(_IDENT_HEAD)
_BRANCHES = _PRED_SOURCE[_PRED_SOURCE.index(_NUM_START):
                         _PRED_SOURCE.index(_IDENT_TAIL, _NUM_END) + len(_IDENT_TAIL)]
_BRANCHES_SWAPPED = (_BRANCHES[_BRANCHES.index(_IDENT_HEAD):]
                     + _BRANCHES[:_BRANCHES.index(_IDENT_HEAD)])
_BRANCHES_SWAPPED = _BRANCHES_SWAPPED.replace(
    _IDENT_HEAD,
    '        if ch.isalpha() or ch == "_" or ch.isdigit():  # MUTT3M14\n', 1)

# ---- predicate.py 的锚点 ----

A_FIELD_CHECK = '    if _field_spec(field) is None and "." not in field:\n'
A_EVAL_COMPARE = "        left = _field_getter(self.field)(doc)\n"
A_EVAL_INSET = "        hit = any(_loose_eq(value, candidate) for candidate in self.values)\n"
A_COERCE = (
    "    spec = _field_spec(field)\n"
    "    if spec is None:\n"
    "        return token.value\n"
    "    kind = spec[1]\n"
)
A_IDENT = '            while i < n and (text[i].isalnum() or text[i] in "_."):\n'
A_REGISTER = "        if name in _FIELDS:\n"

MUTANTS = [
    ("M1 字面量拼进 SQL 文本（注入面）", TRANSLATE, A_COMPARE,
     A_COMPARE.replace("        params.append(node.value)\n", "")
     .replace('return f"{qual} {_OP[node.op]} ?", params',
              'return f"{qual} {_OP[node.op]} {node.value!r}", params  # MUTT3M1'),
     "MUTT3M1", "sentidb.relational.translate", [T_SIMPLE, T_INJECTION]),

    ("M2 `_split` 不查 schema（拼错的列名拖到执行期）", TRANSLATE, A_SCHEMA,
     "    pass  # MUTT3M2\n", "MUTT3M2", "sentidb.relational.translate", [T_SCHEMA]),

    ("M3 `IN` / `NOT IN` 反了", TRANSLATE,
     '        kw = "NOT IN" if node.negated else "IN"\n',
     '        kw = "IN" if node.negated else "NOT IN"  # MUTT3M3\n',
     "MUTT3M3", "sentidb.relational.translate", [T_NOTIN, T_IN]),

    ("M4 `IN` 只渲染一个占位符", TRANSLATE,
     '        marks = ", ".join("?" for _ in node.values)\n',
     '        marks = "?"  # MUTT3M4\n',
     "MUTT3M4", "sentidb.relational.translate", [T_IN]),

    ("M5 别名被忽略（多表 JOIN 指到错的那张表）", TRANSLATE, A_COMPARE,
     A_COMPARE.replace('qual = f"{aliases.get(table, table)}.{column}"',
                       'qual = f"{table}.{column}"  # MUTT3M5'),
     "MUTT3M5", "sentidb.relational.translate", [T_SIMPLE, T_NEST]),

    ("M6 `and` 的每一段不包括号", TRANSLATE, A_AND,
     '        return " AND ".join(sql for sql, _ in parts), params  # MUTT3M6\n',
     "MUTT3M6", "sentidb.relational.translate", [T_NEST, T_E2E]),

    ("M7 `!=` 不映到 `<>`", TRANSLATE, A_OP_NE,
     '       "!=": "!=", "<>": "<>",  # MUTT3M7\n',
     "MUTT3M7", "sentidb.relational.translate", [T_OPS]),

    ("M8 未知节点不再报中文", TRANSLATE, A_MYSTERY,
     '    return "", params  # MUTT3M8\n' + A_MYSTERY,
     "MUTT3M8", "sentidb.relational.translate", [T_MYSTERY]),

    ("M9 字段校验退回 `field not in _FIELDS`（上一轮 Task 3 的死因）", PREDICATE,
     A_FIELD_CHECK, "    if field not in _FIELDS:  # MUTT3M9\n",
     "MUTT3M9", "sentidb.predicate", [T_SIMPLE, T_IN, T_NEST, T_E2E]),

    ("M10 `Compare.evaluate` 直接查内置表（多表字段吐 KeyError）", PREDICATE,
     A_EVAL_COMPARE, "        left = _FIELDS[self.field][0](doc)  # MUTT3M10\n",
     "MUTT3M10", "sentidb.predicate", [T_EVAL]),

    ("M11 `_coerce_literal` 直接查内置表（解析期 KeyError）", PREDICATE,
     A_COERCE,
     "    if field not in _FIELDS:  # MUTT3M11\n"
     "        raise KeyError(field)\n"
     "    kind = _FIELDS[field][1]\n",
     "MUTT3M11", "sentidb.predicate", [T_SIMPLE, T_IN, T_NEST]),

    ("M12 词法不允许标识符里出现 `.`（多表字段根本写不出来）", PREDICATE,
     A_IDENT,
     '            while i < n and (text[i].isalnum() or text[i] == "_"):  # MUTT3M12\n',
     "MUTT3M12", "sentidb.predicate", [T_SIMPLE, T_BARE, T_E2E]),

    ("M13 `register_fields` 不再拒绝覆盖内置四项", PREDICATE,
     A_REGISTER, "        if False:  # MUTT3M13\n",
     "MUTT3M13", "sentidb.predicate", [T_NOOVERWRITE]),

    ("M14 两个词法分支换个顺序（`1.2.3` 的报错被换掉）", PREDICATE,
     _BRANCHES, _BRANCHES_SWAPPED,
     "MUTT3M14", "sentidb.predicate", [T_BADNUM, T_PRED_BADNUM]),

    ("M15 `InSet.evaluate` 直接查内置表（注册过的字段在内存路径炸）", PREDICATE,
     A_EVAL_INSET,
     "        hit = _FIELDS[self.field][0](doc) in self.values  # MUTT3M15\n",
     "MUTT3M15", "sentidb.predicate", [T_E2E]),
]

REVERSE = [
    ("R1 空变异（Compare 分支只加一行注释）", TRANSLATE, A_COMPARE,
     "    # MUTT3R1 反向 canary：这一行什么都不改\n" + A_COMPARE,
     "MUTT3R1", "sentidb.relational.translate", [T_SIMPLE]),
    ("R2 空变异（字段校验那一行只加注释）", PREDICATE, A_FIELD_CHECK,
     "    # MUTT3R2 反向 canary：这一行什么都不改\n" + A_FIELD_CHECK,
     "MUTT3R2", "sentidb.predicate", [T_SIMPLE, T_BARE]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译（理由见 `mutation_p8_provenance.py` 的同名函数）。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed)", stdout) is not None


def _apply(item):
    """按 `(旧, 新)` 替换一次；锚点先规整成 `\\n` 再匹配（仓库里的文件可能是 CRLF）。"""
    name, relative, old, new, _marker, _module, _tests = item
    path = os.path.join(ROOT, relative)
    original = _read(path)
    newline = "\r\n" if "\r\n" in original else "\n"
    normalized = original.replace("\r\n", "\n")
    if normalized.count(old) != 1:
        raise AssertionError(f"{name}: 锚点在 {relative} 里出现 {normalized.count(old)} 次")
    mutated = normalized.replace(old, new)
    assert mutated != normalized, f"{name}: 变异没有改动任何字节"
    io.open(path, "w", encoding="utf-8", newline="").write(mutated.replace("\n", newline))
    return path, original


def _canary(module, marker):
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
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        for item in MUTANTS + REVERSE:
            name, relative, old, _new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 else 'BAD'} {name}: 锚点 {count} 次")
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
    for item in MUTANTS + REVERSE:
        name, _relative, _old, _new, _marker, _module, tests = item
        assert isinstance(tests, list) and tests, f"{name}: 目标用例必须是**列表**"
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    results = []
    for item in selected:
        name, _relative, _old, _new, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded = _canary(module, marker)
            if loaded.returncode != 0 or os.path.join("src", "sentidb") not in loaded.stdout:
                results.append((name, "CANARY-FAILED", loaded.stdout + loaded.stderr))
                print(f"[CANARY-FAILED] {name}\n{loaded.stdout}{loaded.stderr}")
                continue
            target = _run([PY, "-m", "pytest", "-q", *tests])
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR", target.stdout[-500:]))
                print(f"[HARNESS-ERROR] {name}\n{target.stdout[-800:]}")
                continue
            killed = target.returncode != 0
            scope = "目标用例"
            tail = target.stdout
            if not killed:
                full = _run([PY, "-m", "pytest", "-q"])
                if not _collected_ok(full.stdout):
                    results.append((name, "HARNESS-ERROR", full.stdout[-500:]))
                    continue
                killed = full.returncode != 0
                scope = "全量"
                tail = full.stdout
            dead = [line for line in tail.splitlines() if line.startswith("FAILED")]
            results.append((name, "DEAD" if killed else "SURVIVED",
                            f"[{scope}] " + ("; ".join(dead[:3]) or tail.splitlines()[-1])))
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} ({scope}) "
                  f"loaded={loaded.stdout.strip()}", flush=True)
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    for name, verdict, _detail in results:
        if name.startswith("R") and verdict != "SURVIVED":
            print(f"!! 反向 canary 没存活：{name} —— 判据有问题")
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem
    print(f"\n杀掉 {sum(1 for item in results if item[1] == 'DEAD')} / {len(results)}"
          f"（反向 canary 必须存活）")


if __name__ == "__main__":
    main()
