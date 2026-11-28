"""变异脚本的**锚点体检**（共享实现）：`--check` 的严格版。

## 为什么需要它（2026-10-31 复审 F3）

`scripts/mutation_*.py` 的每一个变异体的形状是 `(名字, 目标文件, 原文, 变异体, …)`，
真正的动作是 `源码.replace(原文, 变异体)`。三件事会**静默空转**：

1. **锚点找不到**（`count(原文) != 1`）⇒ `replace` 一个字节都没换；
2. **变异体就是原文**（`变异体 == 原文`）⇒ 换了个寂寞；
3. **变异体只差注释**（去掉注释与空白之后与原文相同）⇒ 源码的**执行语义没变**，
   用例当然一条都不会红——而那会被读成"这个变异体活着（测试杀不掉）"，
   于是一份"存活清单"里混进一个**根本没跑**的东西。

第 1、2 条各脚本早就在 `--check` 里查了；**第 3 条没有**，而它真的发生过：
`B01`（分裂后不写回父结点）在 T-l2 改掉段尾那句之后，`.replace()` 的目标串不再存在，
于是变异体与原文只差一行注释，`--check` 照旧打 `OK`。

## 判据

`strip_code(text)`：把**注释**删掉、把**空白**归一（保留字符串字面量原样——`#` 出现在
字符串里不是注释）。用 `tokenize` 做，不是正则：正则会把 `"a#b"` 里的 `#` 当注释切掉。

`integration_problems(old, new)` 返回问题描述列表（空 = 通过）：
* `OLD_EMPTY`：原文是空白/纯注释（锚点本身就是空的）；
* `NOOP`：`变异体 == 原文`；
* `COMMENT_ONLY`：去注释后相同 ⇒ 空转。

用法：
    python scripts/mutation_anchors.py            # 体检**全部**变异脚本
    python scripts/mutation_anchors.py --only B01  # 只看名字里带 B01 的

`tests/test_mutation_anchors.py` 会把它当闸门跑（除各脚本自己的 `--check` 之外）。
"""
from __future__ import annotations

import glob
import importlib.util
import io
import os
import re
import sys
import tokenize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EMPTY = "<empty>"


def strip_code(text: str) -> str:
    """去掉 Python **注释**、把空白归一；字符串字面量原样保留。

    `tokenize` 而不是正则：`"a#b"` 里的 `#` 不是注释，正则会把双引号里的内容切掉，
    于是两个语义不同的变异体会被误判成"只差注释"（反向假报）。
    片段（函数体中间那几行）tokenize 得通——它只要求**词法**合法，不要求语法完整。
    """
    if tokenize is None:                               # pragma: no cover - 视环境
        return re.sub(r"#.*", "", text).strip()
    lines = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE,
                              tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER):
                continue
            lines.append(token.string)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        # 词法都不合法的片段：退化成正则（宁可保守：它会**多**报差异，不会漏报）
        return re.sub(r"#.*", "", text).strip()
    return "".join(lines).strip()


def integration_problems(old: str, new: str) -> list[str]:
    """一个变异体的三条空转判据（空列表 = 通过）。"""
    problems = []
    if not strip_code(old):
        problems.append("OLD_EMPTY")
    if new == old:
        problems.append("NOOP")
    elif strip_code(new) == strip_code(old):
        problems.append("COMMENT_ONLY")
    return problems


#: 反向 canary 的命名特征。它们**故意**只加注释（用来证明"测量装置不会把没改的东西
#: 报成被杀"），所以"去注释后必须不同"这条对它们是**反的**——豁免。
CANARY_HINTS = ("空变异", "canary", "反向 canary")


def is_canary(name: str) -> bool:
    return any(hint in name for hint in CANARY_HINTS)


def gate_problems(name: str, old: str, new: str) -> list[str]:
    """**各脚本自己的 `--check` 用这一条**：真变异体必须真的改代码，反向 canary 豁免。

    与 `audit()` 同一套判据、同一份实现：36 个脚本不必各自写一遍"哪些名字算 canary"，
    那样 36 份清单迟早就漂——而漂的方式正是"某一条空转又静默通过"。
    """
    if is_canary(name):
        return []
    return integration_problems(old, new)


def clean_tree_problem(run, files, *, phase: str) -> str | None:
    """脏树闸门的**唯一实现**：先确认"这里是不是 git 仓库"，再读 `git diff`。

    ## 为什么不能只看 `git diff` 的退出码

    审查实测（并复现）了两层坑：

    1. **`git archive` 副本没有 `.git`** ⇒ `git diff` **不是**"退 128"那么干净：
       它会退回 **`--no-index`** 模式：
       * 两个路径 + `--quiet` ⇒ 警告 "Limiting comparison with pathspecs…" + usage，
         退 **129**；
       * 单路径 ⇒ `error: Could not access 'HEAD'`，退 **1**。
    ⇒ 只看"非 0 就是脏"会把**根本不是仓库**读成"树脏"（128 甚至 1 都会中招），
       让人去"清理"一个不存在的问题。

    所以顺序是：**先** `git rev-parse --is-inside-work-tree` 确认仓库存在（stdout 必须
    是 `true`），**再**读 `git diff --quiet HEAD`。第一道就不过 ⇒ 统一按"不是可判定的
    git 仓库"处理；`git diff` 给出 **0 / 1 之外**的任何码（HEAD 不存在、不可预期）也走
    同一条——**都不冒充"树脏"**。**环境里没有 git** 是第三种情况：`subprocess` 抛
    `FileNotFoundError`，本函数接住它并给一句"没有 git"的专门文案（不是"树脏"）。

    ## "不是 git 仓库"的处置：**拒跑**，但说清原因

    不放行：放行等于"闸门静默失效"，而它存在的意义正是"测量只针对已提交的代码"
    （变异前的脏改动会被 `finally` 原样还原，看起来什么都没发生）。消息里直接说
    "不是仓库、不是工作区有改动"，并给出补救动作（`git init && git add -A && git commit`）。

    ## 参数

    `run` 是各脚本自己的 `_run(command)`（子进程跑 git）；`files` 是被变异/还原的
    源文件列表；`phase` 只影响"树脏"那一档的文案（`before` 拒跑 / `after` 报还原失败）。
    返回 `None` 表示可以继续；返回字符串表示闸门不通过（调用方 `assert ... is None`）。
    """
    missing_git = ("环境里没有 git（`subprocess` 抛 `FileNotFoundError`）：这道闸门"
                   "判不了『干净』，按约定**拒跑**——先安装 git 或把它放进 `PATH`。")

    def run_git(command):
        try:
            return run(command)
        except FileNotFoundError:
            return None

    probe = run_git(["git", "rev-parse", "--is-inside-work-tree"])
    if probe is None:
        return missing_git
    inside = (probe.stdout or "").strip()
    if probe.returncode != 0 or inside != "true":
        detail = (probe.stderr or probe.stdout or "").strip()
        return (
            "`git rev-parse --is-inside-work-tree` 判不出一个 git 工作区"
            f"（退出码 {probe.returncode}、输出 {inside!r}）：**这里不是可判定的 git "
            "仓库**（最常见：`git archive` 副本没有 `.git`）。这道闸门判不了『干净』，"
            "按约定**拒跑**——**不是『工作区有改动』**。要跑就先 `git init && git add -A "
            "&& git commit`。" + (f"\n{detail}" if detail else ""))
    done = run_git(["git", "diff", "--quiet", "HEAD", "--", *files])
    if done is None:
        return missing_git
    if done.returncode == 0:
        return None
    if done.returncode == 1:
        stat_done = run_git(["git", "diff", "--stat", "--", *files])
        stat = "" if stat_done is None else (stat_done.stdout or "")
        if phase == "before":
            return "这些文件在工作区里已经有未提交的改动，先提交再跑变异测量：\n" + stat
        return "还原失败——工作区里还留着变异体，请手工 git checkout：\n" + stat
    detail = (done.stderr or done.stdout or "").strip()
    return (
        f"`git diff --quiet HEAD` 退出码 {done.returncode}：**这道闸门读不出"
        "『干净/脏』**（HEAD 不存在——`git init` 后还没 commit？/ 别的环境问题）。"
        "按约定**拒跑**，不冒充『工作区有改动』；先确认仓库可用、HEAD 有提交。"
        + (f"\n{detail}" if detail else ""))


# ---------------------------------------------------------------- 全仓体检

def mutation_scripts() -> list[str]:
    return sorted(glob.glob(os.path.join(ROOT, "scripts", "mutation_*.py")))


def _load(path: str):
    """按路径 import 一个变异脚本（**不执行 `main()`**）。"""
    name = "_mut_" + os.path.basename(path).replace(".py", "")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    system_path = sys.path[:]
    sys.path.insert(0, os.path.dirname(path))     # 让脚本里的 `import mutation_…` 能解析
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = system_path
    return module


def edits_of(item) -> list[tuple[str, str]]:
    """把一个变异体条目归一成 `[(原文, 变异体), …]`。

    仓库里出现过三种形状，都收：
    * `(名字, 相对路径, 原文, 变异体, 标记, 模块, 用例[, 额外])`（多数脚本）；
    * `(名字, [(原文, 变异体), …], 标记, 模块, 用例)`（`p8_provenance` 那种一串编辑）；
    * `REVERSE` 在个别脚本里是**单条**而不是列表（`mutation_task13`）——
      由调用方先包成列表再进来。
    """
    if isinstance(item[2], str) and isinstance(item[3], str):
        return [(item[2], item[3])]
    return [(old, new) for old, new in item[1]]


def _mutant_groups(module) -> list[list]:
    """脚本里的变异体条目（三种常量名都看），**只认真正的列表**。

    `REVERSE` 在个别脚本里是**单条 tuple**（不是 list）——那种也要收（包成一项）；
    而 `ALL` 在某些脚本里根本不存在。所以这里按类型判，不按名字猜。
    """
    groups: list[list] = []
    for attr in ("MUTANTS", "REVERSE", "ALL"):
        value = getattr(module, attr, None)
        if isinstance(value, (list, tuple)) and value and isinstance(value[0], str):
            groups.append([value])                 # 单条（`REVERSE = (…)` 或 `MUTANTS = (…)`）
        elif isinstance(value, (list, tuple)):
            groups.append([item for item in value if isinstance(item, (list, tuple))])
    return groups


def audit(only: str | None = None) -> list[str]:
    """全仓体检，返回问题行（空 = 全通过）。**只读**，不动任何源码。

    ## 只审**真变异体**：`REVERSE`/`空变异` 是刻意留的 canary，豁免

    `REVERSE`（以及名字里带"空变异"的那些）是**反向 canary**：它们的全部作用就是
    "只加一行注释、语义不变"，用来证明测量装置**不会**把没改的东西报成"被杀"。
    把它们也按"必须改代码"去审，等于把 canary 本身判成缺陷。

    所以：`MUTANTS` / `ALL` 里**不在 `REVERSE` 名单**上的才审，`REVERSE` 里的跳过。
    """
    problems: list[str] = []
    for path in mutation_scripts():
        if os.path.basename(path) == "mutation_anchors.py":
            continue
        module = _load(path)
        reverse_names = _reverse_names(module)
        seen = set()
        for group in _mutant_groups(module):
            for item in group:
                if not isinstance(item, (list, tuple)) or len(item) < 4:
                    continue
                name = item[0]
                if name in reverse_names or "空变异" in name or "canary" in name:
                    continue                       # 反向 canary：刻意只加注释
                if only and only not in name:
                    continue
                if name in seen:
                    continue
                seen.add(name)
                for old, new in edits_of(item):
                    found = integration_problems(old, new)
                    if found:
                        problems.append(
                            f"BAD {os.path.basename(path)} | {name} | {','.join(found)}")
    return problems


#: 反向 canary 的常量名在仓库里有三种（`REVERSE` / `REVERSE_T14` / …）——
#: 按**前缀**认，不按某一个名字认（task14 就是 `REVERSE_T14`）。
_REVERSE_ATTRS = ("REVERSE",)


def _reverse_names(module) -> set[str]:
    """这个脚本里所有"反向 canary"条目的名字（哪怕它们还留在 `MUTANTS` 里）。"""
    names: set[str] = set()
    for attr in dir(module):
        if not attr.startswith(_REVERSE_ATTRS):
            continue
        for item in _as_items(getattr(module, attr, None)):
            if isinstance(item, (list, tuple)) and item:
                names.add(item[0])
    return names


def _as_items(value) -> list:
    """把一个常量（列表 / 单条 tuple / None）归一成"条目列表"。"""
    if isinstance(value, (list, tuple)) and value and isinstance(value[0], str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, (list, tuple))]
    return []


def main(argv: list[str]) -> int:
    only = None
    if argv[:1] == ["--only"] and len(argv) > 1:
        only = argv[1]
    problems = audit(only)
    total = 0
    scripts = [p for p in mutation_scripts()
               if os.path.basename(p) != "mutation_anchors.py"]
    for path in scripts:
        module = _load(path)
        reverse_names = _reverse_names(module)
        for group in _mutant_groups(module):
            for item in group:
                if isinstance(item, (list, tuple)) and len(item) >= 4:
                    if (item[0] not in reverse_names and "空变异" not in item[0]
                            and "canary" not in item[0]):
                        total += 1
    if problems:
        print(f"!! {len(problems)} / {total} 个**真变异体**空转"
              f"（去注释后与原文相同 / 锚点为空 / 变异体就是原文）：")
        for line in problems:
            print("   " + line)
        return 1
    print(f"OK  {len(scripts)} 个变异脚本、{total} 条真变异体："
          f"锚点非空、去注释后都与原文不同（`REVERSE` 空变异 canary 豁免）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
