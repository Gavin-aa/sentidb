"""线 5 Task 14（迁移到多模型存储）的变异测量。

骨架与 Task 1–13 的脚本**逐字同源**（原地改 → 证明变异真被加载 → 跑目标用例 →
全量兜底 → 还原后基线复核），实现直接复用 `mutation_line5_task12_stats` 里的那几个
函数——复制一份的话，两边的"证明变异被加载"迟早会不一样。

> 2026-11-28：原来那份骨架在 `mutation_line5_task13_hybrid.py` 里，而那个脚本在
> "删旧线"那一批里被删掉了（它的目标模块也不在了）。骨架函数与 `mutation_line5_task12_stats`
> 里的**逐字同源、签名一致**，所以改从这里 import——**不新建一个 `mutation_*.py`**
> （脚本数量被 `tests/test_mutation_anchors.py` 钉着，多一个文件那条用例就红）。
> 顺带去掉了 `REVERSE`：本文件里一个地方都没用到它（原来那条 import 顺手带进来的）。

用法：`python scripts/mutation_line5_task14_migration.py [前缀 …]`
      `python scripts/mutation_line5_task14_migration.py --check`   # 只验锚点，不改文件

## 变异体与它们该被哪条用例杀

| 变异 | 该被哪条用例杀 |
|---|---|
| 同一个身份 `put` 两遍（"一条记录一次"的替身） | `…test_put_is_called_exactly_once_per_entity` |
| `load_all` 分派写反（MM 走 SQL 那条路 = "绕过 put") | 迁移那四条（`AttributeError`） |
| `contents_rows` 丢掉"正文非空"的过滤 | `…test_the_migration_fills_the_same_seven_tables` + 逐行相同 |
| 补行的 `depth` 写成 0（不再区分来源） | `…test_the_migration_is_row_identical…` |
| `multimodel_counts` 用 `rows_in`（含墓碑）当行数 | `…test_the_migration_is_idempotent…` |
| `questions` 的 `setdefault` 改成无条件覆盖 | 逐行相同（同一问题被后一条回答改写标题） |

反向 canary（只加一句注释）**必须活下来**：它要是死了，说明判据本身有问题，
或者工作区里还挂着**别的**变异体（Task 4 撞过一次，排查了十几分钟）。
"""
from __future__ import annotations

import os
import sys
from mutation_anchors import clean_tree_problem, gate_problems  # --check 严格闸门：去注释/空白后 `new` 必须真的不同（反向 canary 按名字豁免）

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mutation_line5_task12_stats import (  # noqa: E402
    ROOT, _apply, _baseline_red, _canary, _collected_ok, _node_id, _read, _run,
)

LOADER = "src/sentidb/relational/loader.py"
T = "tests/test_oracle.py"
MIG = ["::".join([T, name]) for name in (
    "test_the_migration_fills_the_same_seven_tables",
    "test_the_two_write_paths_produce_row_identical_tables",
    "test_a_migrated_entity_has_every_projection_it_owes",
    "test_the_migration_is_row_identical_to_the_value_the_extractor_produced",
    "test_put_is_called_exactly_once_per_entity",
    "test_the_migration_is_idempotent_and_replaces_instead_of_appending")]
T_PUT = f"{T}::test_put_is_called_exactly_once_per_entity"
T_IDEM = f"{T}::test_the_migration_is_idempotent_and_replaces_instead_of_appending"
T_ROW = f"{T}::test_the_migration_is_row_identical_to_the_value_the_extractor_produced"
T_TWO = f"{T}::test_the_two_write_paths_produce_row_identical_tables"
T_SEVEN = f"{T}::test_the_migration_fills_the_same_seven_tables"

MUTANTS = [
    ("M01 用户也 `put` 两遍（同一个身份写两条）", LOADER,
     '    for user_id, row in users.items():\n'
     '        entities.append(PutOp(EntityKey("user", user_id), row))\n'
     '        puts += 1\n',
     '    for user_id, row in users.items():\n'
     '        entities.append(PutOp(EntityKey("user", user_id), row))  # MUTT14M01\n'
     '        entities.append(PutOp(EntityKey("user", user_id), row))\n'
     '        puts += 1\n',
     "MUTT14M01", "sentidb.relational.loader", [T_PUT]),

    ("M02 `load_all` 分派写反（多模型库走 SQL 那条路）", LOADER,
     '    if isinstance(store, MultiModelStore):\n'
     '        return load_all_multimodel(store, raw_dir)',
     '    if False:  # MUTT14M02\n'
     '        return load_all_multimodel(store, raw_dir)',
     "MUTT14M02", "sentidb.relational.loader", MIG),

    ("M03 `contents_rows` 丢掉『正文非空』的过滤", LOADER,
     '            body = row.get(column)\n'
     '            if not body:\n'
     '                continue',
     '            body = row.get(column)  # MUTT14M03\n'
     '            if False:\n'
     '                continue',
     "MUTT14M03", "sentidb.relational.loader", [T_SEVEN, T_ROW]),

    ("M04 补行的 `depth` 写成 0（不再区分三个来源）", LOADER,
     '    users[user_id] = _mm_user_row(user_id, url_token, name, depth=DEPTH_BODY,\n'
     '                                 detail_state="list")',
     '    users[user_id] = _mm_user_row(user_id, url_token, name, depth=DEPTH_FULL,\n'
     '                                 detail_state="list")  # MUTT14M04',
     "MUTT14M04", "sentidb.relational.loader", [T_ROW]),

    ("M05 `multimodel_counts` 拿 `rows_in`（含墓碑）当行数", LOADER,
     '    counts = {table: len(store.all_rows(kind)) for table, kind in MM_ROW_TABLES.items()}',
     '    counts = {table: store.rows_in(kind) for table, kind in MM_ROW_TABLES.items()}'
     '  # MUTT14M05',
     "MUTT14M05", "sentidb.relational.loader", [T_IDEM]),

    ("M06 问题行无条件覆盖（同一问题被后一条回答改写）", LOADER,
     '            questions.setdefault(int(question["id"]), project_question(question))',
     '            questions[int(question["id"])] = project_question(question)  # MUTT14M06',
     "MUTT14M06", "sentidb.relational.loader", MIG),

    ("M07 用户行丢掉列表投影的 `headline`", LOADER,
     '        row = _mm_user_row(user_id)\n'
     '        row.update(user_columns(user, source="listing"))',
     '        row = _mm_user_row(user_id)\n'
     '        columns = user_columns(user, source="listing")  # MUTT14M07\n'
     '        columns.pop("headline")\n'
     '        row.update(columns)',
     "MUTT14M07", "sentidb.relational.loader", [T_ROW, T_TWO]),

    ("RC01 反向 canary：`load_all_multimodel` 里加一句纯注释", LOADER,
     '    users = _mm_users(raw_dir)\n'
     '    questions, answers, list_wins = _mm_questions_and_answers(raw_dir, users)',
     '    # 反向 canary RC01：这句话不改变任何行为\n'
     '    users = _mm_users(raw_dir)\n'
     '    questions, answers, list_wins = _mm_questions_and_answers(raw_dir, users)',
     "RC01", "sentidb.relational.loader", MIG),
]

REVERSE_T14 = [item for item in MUTANTS if item[4] == "RC01"]
MUTANTS = [item for item in MUTANTS if item[4] != "RC01"]
ALL = MUTANTS + REVERSE_T14


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        for item in ALL:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 and not gate_problems(name, old, new) else 'BAD'} {name}: "
                  f"锚点 {count} 次、变异{'有' if not gate_problems(name, old, new) else '**没有**'}改动")
        # **闸门必须会失败**（2026-10-01）：锚点过期/歧义、或变异等于原文（等价变异），
        # 一律非零退出。原先这里只打印不失败 —— 一个不会失败的闸门等于没有闸门。
        problems = [it[0] for it in ALL
                    if _read(os.path.join(ROOT, it[1])).replace("\r\n", "\n").count(it[2]) != 1
                    or it[3] == it[2]
                    or gate_problems(it[0], it[2], it[3])]
        if problems:
            print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
            raise SystemExit(1)
        return

    files = sorted({item[1] for item in ALL})
    wanted = sys.argv[1:]
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    selected = [item for item in ALL
                if not wanted or any(item[0].startswith(p) for p in wanted)]
    for item in selected:
        name, relative, old, _new, _marker, _module, _tests = item
        text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
        assert text.count(old) == 1, f"{name}: 锚点在 {relative} 里出现 {text.count(old)} 次"

    results = []
    for item in selected:
        name, relative, _old, _new, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded = _canary(module, marker, relative)
            if not (loaded.returncode == 0 and os.path.join("src", "sentidb") in loaded.stdout):
                results.append((name, "CANARY-FAILED", loaded.stdout + loaded.stderr))
                print(f"[CANARY-FAILED] {name}\n{loaded.stdout}{loaded.stderr}")
                continue
            target = _run([PY, "-m", "pytest", "-q", *tests])
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR", target.stdout[-500:]))
                continue
            killed = target.returncode != 0
            scope, tail = "目标用例", target.stdout
            if not killed:
                full = _run([PY, "-m", "pytest", "-q"])
                real = [line for line in full.stdout.splitlines()
                        if line.startswith("FAILED") or line.startswith("ERROR")]
                if real:
                    base_red = _baseline_red(path, original, real)
                    real = [line for line in real if _node_id(line) not in base_red]
                killed, scope = bool(real), "全量"
                tail = "\n".join(real) or full.stdout
            dead = [line for line in tail.splitlines()
                    if line.startswith("FAILED") or line.startswith("ERROR")]
            results.append((name, "DEAD" if killed else "SURVIVED",
                            f"[{scope}] " + ("; ".join(dead[:3]) or
                                            tail.strip().splitlines()[-1])))
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} ({scope})")
        finally:
            import io
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    dead = sum(1 for item in results if item[1] == "DEAD")
    print(f"\n杀掉 {dead} / {len(results)}（其中 1 条反向 canary 必须存活）")
    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem


PY = sys.executable

if __name__ == "__main__":
    main()
