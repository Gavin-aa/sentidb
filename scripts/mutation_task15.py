"""Task 15 的变异测量 —— **目标已移除，条目全部删除**（2026-11-28）。

## 这个脚本原来量什么

"分段被正确地看见"：CLI `info` 的段目录打印（`段：` / `sealed` / `growing` / 每段的
`rows`·`live`·`dead` / 脏段清扫报告 / v1 归档那一行）、`info` 的 help 文案、`delete`
那句"墓碑只追加、不回收空间"的提示，以及 Web 状态栏的段计数（`src/sentidb/web.py`）。
共 **12 条真变异 + 2 条反向 canary**。

## 为什么删掉，而不是"把锚点挪过去"

C 批"删旧线"把这一整套实现都删了（不是改名、不是重构到别处）：

* `src/sentidb/cli.py` 里已经没有 `info` / `delete` / `compact` 三个子命令；
  `_cmd_info`、`段：`、`待回收`、`sealed`、`growing`、`legacy.is_dir()` 这些字样
  `grep` 全是 **0 次**（今天 `mm-info` 打的是 `库路径` / `store_id` / `head` /
  `next_seq` / `活行 <kind>` / `索引数`，与"段目录"不是同一件事）；
* `src/sentidb/web.py` **整个文件不存在**（Web 控制台在 A 批被删）；
* 钉它们的两条用例（`test_info_reports_the_segment_directory` /
  `test_delete_says_what_stays_and_what_compact_reclaims`）也不在 `tests/test_cli.py` 里了。

⇒ 这 14 条锚点**没有等价位置可迁移**。按变异测试的纪律，处置是**删条目 + 留一句
"目标已移除，故删除"**，而**不**去随便挑一段今天的代码、改坏它、再挂上
"M03 待回收报 deleted"这种名字——那会把一个**量别的东西**的变异体伪装成这条读数，
正是这个仓库一直在防的"静默空转"。

## 为什么文件本身还留着

`tests/test_mutation_anchors.py` 把 `mutation_*.py` 的**数量**钉死了（39 个），
删文件会让那条守卫变红，而且"一份证据脚本从盘上消失"本身就是那次守卫要抓的事故。
留下一个**空脚本**是诚实的：`--check` 会明说 `0 条变异体`。将来 `info` / `delete`
这类命令要是回来，从本文件的 git 历史里把这 14 条取回来即可。

用法：`python scripts/mutation_task15.py --check`（只验锚点；现在 0 条 ⇒ 打印 0 条并退 0）
"""

from __future__ import annotations

import sys

#: 目标已移除，故删除：原来的 12 条真变异（M01–M08 CLI / M09–M12 Web）
#: 与 2 条反向 canary（R01 CLI / R02 Web）全在这一处。详见模块 docstring。
#: 保留**空列表**而不是删掉常量：`mutation_anchors.audit()` 按类型收条目，
#: 空列表读作"没有条目"，删掉常量则读作"没有变异体"——两者对体检是同一件事，
#: 但留着常量能让下一个人一眼看到"这里被清过、清的是什么"。
MUTANTS: list = []
REVERSE: list = []


def main() -> int:
    """`--check` 与其它 38 个脚本同一份判据（锚点恰好一次、变异真的改代码）。

    本脚本没有条目 ⇒ 没有可判的东西。这里**明说 0 条**，不打印一句"全绿"冒充
    一份读数（"0 / 0 全杀"与"14 条都被删了"必须能分清）。
    """
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        print("OK  mutation_task15：0 条变异体（目标 CLI/Web 侧已移除，见模块 docstring）")
        return 0
    print("mutation_task15：0 条变异体（目标已移除，见模块 docstring）；没有东西可跑。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
