#!/usr/bin/env python
"""检查 docstring / 注释 / 文档里的**交叉引用**是否指向真实存在的东西。

## 为什么要有这个脚本

收尾核验线 4 时发现一处：`index/btree.py` 的 docstring 写着"持久化……**已在计划末尾
列为后续项**"，而计划末尾根本没有列它。这类缺陷的特征是——**它自带一个"已处理"的标签**，
所以读的人（包括三个月后的作者本人）会直接跳过。

人工读是查不完的：全仓库的 docstring 与文档里，带反引号的引用有几千处。
**能自动查的就不该靠人读**，所以写成脚本，进 CI 也行。

## 查四类引用

| 类 | 长什么样 | 判据 |
|---|---|---|
| **文件** | `` `src/sentidb/db.py` `` | 仓库里存在这个文件（或它是运行期产物，见下） |
| **章节** | `§3`、`§0.2` | 所在的文档里真有这一节 |
| **计划条目** | `G7`、`F24` | 那份计划里真有这一条 |
| **任务** | `Task 5` | 那份计划里真有这个 Task |

## 四类"不算悬空"

1. **运行期产物**：`data/**`、`storage/**`、`*.seg` / `*.ids` / `*.del` 这类名字由运行时
   生成，仓库里本来就不该有。判据：路径在 `data/` 下，或扩展名是段文件那一族。
2. **被 `.gitignore` 排除的路径**（`_scratch/`、`.tmp*/`、`pulsescope/` 之类）：
   它们**本来就不入库**，一份 `git archive` 的干净副本里当然没有。判据：路径命中
   `.gitignore` 里的目录/文件模式（见 `is_gitignored()`）。
3. **外部概念**：`§` 之外的单字母、`PEP 8` 之类。
4. **接口示例**：反引号里明显是占位符的（含 `<>`、`…`、`XXX`）。

**剩下的就是真悬空**，退出码非 0。

## 棘轮：只许降不许升（2026-11-29）

收紧 `prospective` 的放行域之后实测出一批存量悬空（289 处）。逐条读过：**绝大多数是
"历史叙述"**——那些活文档在讲**已被删除的旧线**（db.py、segments.py、tombstones.py、
engine.py、segment_store.py、graph/traverse.py、web.py、web_mm.py），路径是
**当时的证据**，不该被抹掉；但它们也**不该继续当活链接**——读的人会以为那是现役文件。

（上面那串文件名**故意不带反引号**：它们正是本文基线要记的存量，
写成反引号等于让这份说明自己给自己记一笔账。这个坑踩过一次，见下面的 `--all` 说明。）

这两条要求合起来只有一个解法：**基线**（`scripts/doc_refs_baseline.json`）。
把存量记在表里，判据变成"**新的一定红，旧的只许降**"：

| 判据 | 结果 |
|---|---|
| 某个文件**不在**基线里却出现悬空 | 失败（新增的悬空，一处都不许有） |
| 某个文件的悬空数 **> 基线** | 失败（不许涨） |
| 总数 **> 基线 total** | 失败（兜底：防止一处涨一处降相抵） |

基线文件**不存在 ⇒ 视为空基线**（任何悬空都算失败），所以这个口子是**显式开**的：
删掉 `scripts/doc_refs_baseline.json` 就回到最严的判据。

## 用法

    python scripts/check_doc_references.py            # 只看悬空
    python scripts/check_doc_references.py --all      # 连基线内的存量也逐条列出来
    python scripts/check_doc_references.py --write-baseline   # 按实测重写基线（只许降）
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: **棘轮基线**的路径。判据见模块 docstring 的"棘轮"一节。
#: 文件名里带 `doc_refs_` 前缀：`scripts/` 下东西多了，光叫 baseline.json 认不出是谁的。
BASELINE_PATH = ROOT / "scripts" / "doc_refs_baseline.json"

#: 写进基线文件的 `_reason`。**它必须解释"为什么这些悬空可以留着"**——
#: 一份只有数字的基线，下一个人只会把它当成"把报错的地方都记进来的清单"。
BASELINE_REASON = (
    "2026-11-29 收紧 prospective 放行域后实测的存量：这些文档在讲已被删除的旧线"
    "（db.py / segments.py / tombstones.py / engine.py / segment_store.py / "
    "graph/traverse.py / web.py / web_mm.py），路径是当时的证据，不该被抹掉。"
    "只许降不许升——修好一处就把数改小，降到 0 的文件从表里删掉。"
    "【例外，别当历史叙述处理】表里约 41 处（SNAPSHOT.json 37 处、index.json 4 处）"
    "是库目录里的运行期文件，仓库里本来就不该有，只是还没进 is_runtime() 的 RUNTIME_NAMES；"
    "正解是加名字，不是改文档——加完总数应当一次掉 41 处（见 docs/16 的 T-13）。"
)

# 扫哪些文件。**刻意含文档与报告**——这次抓到的那条就在 docstring 里，
# 但同一类写法在 .md 里更多。
SCAN_DIRS = ["src", "tests", "scripts", "docs", "docs/reports"]
SCAN_FILES = ["README.md"]

# 反引号里的东西
BACKTICK = re.compile(r"`([^`\n]+)`")

# 仓库的顶层目录。**路径判定必须先过这一关**——否则 `1/n_live`、`brute/pre`、
# `--since/--until` 这些"比值 / 枚举组合 / CLI 参数对"全会被当成路径。
# 第一版就是这么报出 144 处"悬空文件"的，其中真的一条都没有。
TOP_DIRS = ("src/", "tests/", "scripts/", "docs/", "docs/reports/", "data/",
            "storage/", "repro/", "web/")
# 真扩展名（不含 .db/.seg 那类运行期产物，它们单独判）
REAL_EXT = (".py", ".md", ".json", ".jsonl", ".toml", ".cfg", ".txt", ".yaml", ".yml")
# 运行期产物：仓库里本来就不该有
RUNTIME_EXT = (".seg", ".ids", ".del", ".db", ".tmp", ".log")
# v2 库布局里的文件名。文档正文里经常**只写文件名**（不带 `data/` 前缀），
# 所以光按路径判不够——见 `is_runtime()` 的说明。
RUNTIME_NAMES = {
    "meta.json",            # 库的档案
    "docs.jsonl",           # 第 N 行 = doc_id N
    "stats.json",           # 优化器的统计信息
    "manifest.json",        # 段目录的清单
    "vectors.seg",          # v1 时代的单文件向量
    "config.json",          # 嵌入模型配置
    "segments.json",
    "answers.jsonl",        # 混合查询演示里那份"桥"（行号即 doc_id）
    "commit.json",          # 多模型库的**统一提交点**（线 5 Task 9，与 manifest.json 同一类）
    "schema.json",          # 库的**元信息**（列声明 + 向量模型与维度）：与 commit.json 同一类，
                            # 每个库目录里各有一份、由 `mm-create`/`mm-import` 写出，
                            # 仓库里本来就不该有——所以正文里只写文件名时不该判悬空
    "SNAPSHOT.json",        # `mm-snapshot` 在快照目录里留的**标记**（`SNAPSHOT_MARKER`）：
                            # 它说的不是"这个库",而是"这个目录要用 report 打开"。
                            # 与 commit.json 同一类运行期文件，仓库里没有
    "index.json",           # `.events/` 下的事件索引（签字过的事件清单），派生结构、随签字重写
}

# **工作区里的同级项目。** 有些引用是相对它们的根写的，不是相对本仓库。
#
# 实例（历史）：`src/sentidb/ingest/pulsescope.py` 早期的 docstring 引用过
# pulsescope 项目里的两个 TypeScript 导出脚本——那两份文件**确实存在**，只是不在
# 本仓库的跟踪范围内（`pulsescope/` 被 `.gitignore` 排除）。那批引用已按 F10+
# 改成文字叙述；这条关系留着，是因为"同级项目"与"仓库内路径"在字形上分不开。
SUB_ROOTS = ("pulsescope",)

#: `.gitignore` 里的模式。**为什么不调 `git check-ignore`**：验收要在
#: `git archive` 出来的干净副本里跑，那里**没有 `.git`** ⇒ 只能静态读 `.gitignore`。
#: 解析结果在这里缓存一次（进程内不变）。**存 `(模式, 是不是目录模式)`**：
#: `_*/` 是"目录名叫这个"，`*.log` 是"文件名叫这个"——两者不能混着用（否则
#: `src/` 下一个以 `_` 开头的普通模块会因为 `_*` 被当成临时目录而逃过检查）。
_GITIGNORE_CACHE: tuple[tuple[str, bool], ...] | None = None


def gitignore_patterns() -> tuple[tuple[str, bool], ...]:
    """`.gitignore` 里的 `(模式, 是不是目录模式)`（去掉注释、空行与 `!` 否定）。"""
    global _GITIGNORE_CACHE
    if _GITIGNORE_CACHE is not None:
        return _GITIGNORE_CACHE
    path = ROOT / ".gitignore"
    patterns: list[tuple[str, bool]] = []
    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("!"):
                continue
            is_dir = line.endswith("/")
            patterns.append((line.strip("/").rstrip("/"), is_dir))
    _GITIGNORE_CACHE = tuple(patterns)
    return _GITIGNORE_CACHE


def is_gitignored(token: str) -> bool:
    """这个仓库内路径是不是**被 `.gitignore` 排除**的（工作区临时/外部产物）。

    ## 为什么要放过

    `_scratch/`、`.tmp*/`、`pulsescope/` 这些目录**本来就不入库**：一份
    `git archive` 的干净副本里当然没有它们。检查器的判据是"引用指向仓库里**该存在**
    的东西"——指向一个**按设计不入库**的路径不算悬空。把它报成悬空，等于要求每个
    读文档的人都先在自己的工作区里建出别人的临时目录。

    ## 为什么不能顺手把"真缺文件"也放过

    判据是 `token` 本身命中 `.gitignore` 的**目录/文件模式**，不是"路径不存在且
    看着像临时文件"。`src/`、`tests/`、`docs/` 下的任何路径都不会命中这张表——
    那几处真缺文件照样红。
    """
    from fnmatch import fnmatch

    core = str(token).replace("\\", "/")
    while core.startswith("./"):
        core = core[2:]
    parts = core.split("/")
    for pattern, is_dir in gitignore_patterns():
        if is_dir:
            # 目录模式（`_*/` / `pulsescope/` / `build/`）：命中任意一级目录即是
            if any(fnmatch(part, pattern) for part in parts[:-1]):
                return True
            if fnmatch(parts[-1], pattern) and (ROOT / parts[-1]).is_dir():
                return True
        else:
            # 文件模式（`*.log` / `*.pyc` / `data/` 的 `data`）：全路径或最后一段命中
            if fnmatch(core, pattern) or fnmatch(parts[-1], pattern):
                return True
    return False


SECTION = re.compile(r"§\s*(\d+(?:\.\d+)*)")
# 计划条目。**格式在不同计划里不统一**，实测有三种：
#   `**G1 —— …`（线 3/4）、`### F14 —— …`（线 2 后半）、`**F1. …`（线 2 开头，用句点）
# 只用 `——` 会漏掉 F1–F13 那一批，于是它们全被报成悬空。
PLAN_ENTRY = re.compile(r"^(?:\*\*|#{2,4}\s*)([GF])(\d+)\s*[.——]", re.M)
TASK = re.compile(r"\bTask\s+(\d+)\b")
PLACEHOLDER = re.compile(r"[<>…]|XXX|\.\.\.")


def path_core(token: str) -> str:
    """把 `路径::符号` / `路径:行号` / `路径:起-止` 削成路径本身。

    这三种写法在计划里到处都是（引用一条具体用例、一处行号），
    第一版把它们整串当路径查，于是每一条都报悬空。
    """
    core = token.split("::", 1)[0]
    # `cli.py:184-204` / `query.py:283` —— 冒号后是行号（全是数字与连字符）
    head, sep, tail = core.partition(":")
    if sep and tail and re.fullmatch(r"[\d\-–,]+", tail):
        core = head
    return core


def glob_matches(token: str, have: set[str]) -> bool:
    """通配引用（`tests/test_storage_*`、`scripts/mutation_*.py`）按通配匹配。"""
    from fnmatch import fnmatch
    return any(fnmatch(p, token) or fnmatch(Path(p).name, token) for p in have)



def looks_like_path(token: str) -> bool:
    """是不是一个**仓库内的路径**。

    判据放宽一点，噪声就会淹掉信号——这个脚本第一版报 288 处，其中真的一条都没有。
    现在四条必要条件：

    1. 不以 `-` 开头、不含 `--`（排除 `--since/--until` 这种参数对）
    2. 不是纯扩展名（`.py`、`.json` 是 CLI 帮助文本里的例子，不是路径）
    3. **要么**以真扩展名结尾，**要么**以已知顶层目录开头**且**最后一段带扩展名
       （后者挡掉 `docs/reports/p4/p5/p7` 这种"缩写"）
    4. 不是外链
    """
    if token.startswith("-") or "--" in token:
        return False
    if token.startswith(("http://", "https://", "zhihu")):
        return False
    if token.startswith(".") and token.count(".") == 1:
        return False                      # `.py` / `.json`：纯扩展名
    if token in BENIGN:
        return False
    if token.endswith(REAL_EXT):
        return True
    if token.startswith(TOP_DIRS):
        last = token.rstrip("/").split("/")[-1]
        return "." in last or (ROOT / token).is_dir()
    return False


# **白名单要带理由**——不然它迟早变成"把报错的地方都加进去"。
BENIGN = {
    "notes.txt": "用例里造的临时文件名，不是仓库文件",
    "sentidb.db": "旧版运行期库文件名，已由 v2 的目录布局取代",
}

# 否定语境：**这一处是检查器的固有盲区，必须显式处理。**
#
# 扫出 52 处之后逐条读，发现最后 10 处**全都在说"这个文件不存在"**：
#   · "**没有** `docs/reports/p4_storage_experiments.md` 这个文件，那条线索是错的"
#   · "仓库里**找不到** `scripts/mutation_task14.py`"
#   · "**那时才是**抽 `sentidb/timeparse.py` 的时机"（假想的将来文件）
#   · 我自己写的"明确不做 B+ 树持久化"说明
#
# 也就是说：**它分不清"引用一个该存在的文件"与"正在说明这个文件不存在"。**
# 这不是可以靠收紧路径判据解决的问题——两者在字形上一模一样，差别在语义。
# 所以只能认下这个盲区，用一句尽量窄的启发式挡住它，并写在这里。
#
# 代价：真实的"这个文件坏了/没写好"这类句子会被漏掉。**权衡之后认了**——
# 这里要抓的是"忘了建文件"，不是"对文件有意见"。
NEGATION = re.compile(
    r"没有|找不到|不存在|尚未|暂未|未建|不建|不做|不落盘|时机|将来|那时|"
    r"是错的|列为后续|后续项|规划中|计划中"
)


def in_negation_context(line: str, token: str) -> bool:
    """这个引用附近是不是在说"它不存在"。

    限定在**同一行、且距离 60 字以内**——不然一整段里只要出现一个"没有"，
    整段的引用就全被放过了。
    """
    idx = line.find(f"`{token}`")
    if idx < 0:
        return False
    window = line[max(0, idx - 60): idx + len(token) + 60]
    return bool(NEGATION.search(window))


# **精确放行**：`(文件, 引用)` → 理由。
#
# 与 `BENIGN` 的分工：`BENIGN` 放的是"这个串根本不是仓库文件"，
# 这里放的是"它确实是仓库文件、确实不存在，但**这篇文字正是在说这件事**"。
#
# 为什么不干脆把否定启发式放宽：那会连带漏掉真正的缺陷
# （反证过：把"不存在"写进句子里就能让任何悬空引用逃掉）。
# 所以宁可一条条列出来，每条写明理由——**放行名单短且带理由，是它还可信的前提。**
ACCEPTED: dict[tuple[str, str], str] = {
    ("docs/superpowers/plans/2026-09-28-sentidb-relational-line4.md",
     "index/btree_file.py"):
        "本条正是'B+ 树持久化列为后续项、本轮不做'的说明；文件不存在是它的结论",
    ("docs/superpowers/plans/2026-09-24-sentidb-analyze-cost-explain.md",
     "_mutate_task5.py"):
        "历史叙述：第一版变异脚本被环境杀掉、把变异留在源文件里，是那条教训的主体",
}






#: **历史材料目录**：记录**当时的实现**，不是活链接。
#:
#: 这三处（`docs/superpowers/` 的 plans·specs·discussion·handoff、`docs/reviews/` 的
#: 逐屏核验记录、`docs/reports/` 的实验报告）有一个共同点：它们写于当时，描述的是
#: **当时存在、后来被有意删除**的模块（旧线的库引擎与段表、断点续跑体检器、
#: 被整批移走的旧 Web 页面目录 …）。
#:
#: 对它们有两条路，选那条不撒谎的：
#:   1. **改写**成不带路径的叙述 —— 会抹掉"哪一行、哪个文件"这种可核对的证据；
#:   2. **放行并写明理由** —— 这门检查器保留对**活文档**（`README.md`、带编号的那批文档、
#:      `src/`、`tests/`、`scripts/`）的全部判据，只对明确标为历史材料的目录不做路径解析。
#:
#: 选 2，因为历史材料的价值**恰恰在于**它记下了当时的路径；把它们改成叙述，等于让
#: 「当时是这么实现的」这句话失去凭据。判定"哪些目录算历史材料"是**写死在这里的**，
#: 且 `tests/test_doc_references.py` 钉住这个集合——加一个目录必须同时改测试，不能顺手放宽。
HISTORICAL_DIRS: dict[str, str] = {
    "docs/superpowers/":
        "当时的计划/规格/讨论/交接记录：文件表按当时的样子写，引用的模块多在 B/C 批被删",
    "docs/reviews/":
        "逐屏核验与取证记录：写的是'当时点到了什么、当时的代码在哪'，改了就不是证据了",
    "docs/reports/":
        "实验报告与课程报告：数字与路径是那一轮实验的原样记录，课程报告还要引用它们",
}


def historical_reason(rel: str) -> str | None:
    """这份文件是不是历史材料（是 ⇒ 返回理由，路径解析不再要求它成立）。"""
    for prefix, reason in HISTORICAL_DIRS.items():
        if rel.startswith(prefix):
            return reason
    return None


def is_plan_in_progress(text: str) -> bool:
    """这份计划是不是**还在执行中**。

    ## 为什么需要这条

    检查器第一版把计划里的文件引用一视同仁，于是**它把一份刚写好的计划
    抓成 54 处"悬空"**——而那份计划**本来就在描述还不存在的文件**。
    检查器分不清"声称某个东西存在"与"计划要建某个东西"。

    ## 为什么不能简单地把计划排除掉

    `index/btree_file.py` 那条真发现**恰恰来自一份计划**：线 4 的文件表承诺了它，
    而它从未被创建，且 docstring 说"已在计划末尾列为后续项"（而末尾并没有列）。
    把计划整个排除，就等于放掉那类缺陷。

    ## 判据：**只看「完成标准」那一节**

    第一版判据写的是"文档里还有没有未勾选的 `- [ ]`"，**这是错的**——
    实测：**六份计划全被判成"执行中"**，包括线 1–4 那四份早已完成的。
    原因是 Step 级的复选框在执行时从来没人勾（真实进度记在
    `## 实施中发现的问题` 与 git 历史里，不在 Step 勾选里）。
    那条判据于是把**所有**计划的承诺一起放行——**恰恰把 `btree_file.py` 盖掉了**。

    正确信号是**完成标准那一节**：

    - 有 `## 完成标准`，其中框**全勾** ⇒ 已完成 ⇒ 它的文件引用是**承诺**，要查
    - 有 `## 完成标准`，还有未勾的 ⇒ 执行中 ⇒ 引用的文件是**将来的**，放过
    - 没有这一节 ⇒ 按执行中处理（保守：宁可放过，也不要对着在建的东西报错）
    """
    m = re.search(r"^##\s*完成标准\s*$(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    if m is None:
        return True
    return "- [ ]" in m.group(1)


def expand_braces(token: str) -> list[str]:
    """把 `optimizer/{cost,plan}.py` 展开成两个真路径。

    这种写法在文档里很常见（一次说清"这几个文件都要改"）。不展开就会
    把它们当成一个叫 `{cost,plan}.py` 的文件——而那个文件当然不存在，
    于是报 4 处假警报。
    """
    import re as _re
    m = _re.search(r"\{([^{}]*)\}", token)
    if not m:
        return [token]
    out = []
    for part in m.group(1).split(","):
        out.extend(expand_braces(token[: m.start()] + part.strip() + token[m.end():]))
    return out


def prospective_files_from(plans: dict[str, str]) -> set[str]:
    """**执行中的计划**承诺要建的文件集合。

    ## 为什么要有这个集合

    spec 与 plan 是配套的：spec 描述架构时**会引用 plan 将要建的文件**
    （`btree_file.py`、`multimodel.py`……）。只对 plan 自己放行是不够的——
    spec 里那几处照样会被报成悬空。

    所以做法是：**先扫一遍所有执行中的计划，收集它们承诺的文件**，
    然后在检查 `docs/superpowers/` 下的文档时把这些名字一起放行。

    ## 放行**只在这个档案目录内**生效（2026-11-29 收紧）

    原来它是**全局**的：任何文档里出现过的"某个计划承诺过的文件名"，一律放过。
    代价实测过一次，不能接受：`db.py`、`web_mm.py`、`graph/traverse.py`
    这些**早已删除**的模块，在 `docs/02` 的代码地图与 `README.md` 里照样过关——
    因为 1990 年代那批计划里有六份没有 `## 完成标准` 一节，被 `is_plan_in_progress()`
    按"执行中"处理，于是它们承诺的 **1,031 个文件名**成了全局白名单。
    结果就是"悬空 0"这个读数对**活文档**几乎不设防，而这门检查器存在的理由恰恰是活文档。

    现在的作用域判据写在 `main()` 的调用处：**扫的文件在 `docs/superpowers/` 下才 consult 它**。
    那条边界与 `HISTORICAL_DIRS` 一致——计划/规格互相引用是那个档案内部的约定；
    活文档引一个"计划将要建"的文件，等于让活文档永远追不上代码。

    这不削弱判据：**计划一旦完成（没有未勾选的框），它的承诺就不再进这个集合**，
    那时若文件还不存在，照样被抓——线 4 的 `btree_file.py` 就是这种。
    """
    out: set[str] = set()
    for text in plans.values():
        for token in BACKTICK.findall(text):
            token = token.strip()
            if looks_like_path(token):
                out.update(expand_braces(token))
                out.add(Path(token).name)
    return out


def scan_files(*, include_tmp: bool = False) -> list[Path]:
    out: list[Path] = []
    for d in SCAN_DIRS:
        p = ROOT / d
        if p.is_dir():
            out += [f for f in p.rglob("*")
                    if f.suffix in (".py", ".md") and (include_tmp or not f.name.startswith("_tmp_"))]
    for f in SCAN_FILES:
        p = ROOT / f
        if p.is_file():
            out.append(p)
    return sorted(set(out))


def is_runtime(path: str) -> bool:
    """是不是运行期产物——仓库里本来就不该有的东西。

    **按路径判 + 按文件名判，两条都要。** 只按路径判（`data/` 开头）会漏掉
    文档里那些**只写文件名**的引用：`meta.json`、`stats.json`、`docs.jsonl`
    是 v2 库布局的文件，它们出现在 `docs/` 的正文里时前面不带 `data/`。
    早先它们靠"`data/` 下确实有同名文件"蒙对了，直到把 `data/` 从
    `known_files()` 里拿掉（为了提速）才露出来——**290 处假警报**。
    """
    if path.startswith(("data/", "storage/")):
        return True
    if path.endswith(RUNTIME_EXT):
        return True
    return Path(path).name in RUNTIME_NAMES


def known_files() -> set[str]:
    """仓库里真实存在的路径（相对根），用于文件引用判定。

    **只走会被扫的那几个目录 + 根目录的几个文件。** 早先这里写的是
    `ROOT.rglob("*")`，于是它把 `data/crawl/raw/` 下 2000+ 个抓取文件也走了一遍——
    整个检查因此慢了十几倍，而**那些文件一个都不会被引用到**
    （它们是运行期产物，`is_runtime()` 直接放过）。
    """
    out: set[str] = set()
    skip = {".git", "__pycache__", ".pytest_cache", "node_modules"}
    for d in SCAN_DIRS:
        p = ROOT / d
        if not p.is_dir():
            continue
        for f in p.rglob("*"):
            if f.is_file() and not (skip & set(f.parts)):
                out.add(str(f.relative_to(ROOT)).replace("\\", "/"))
    for name in SCAN_FILES:
        p = ROOT / name
        if p.is_file():
            out.add(name)
    return out



def sections_of(text: str) -> set[str]:
    """文档里真实存在的章节号：`# 3.` / `## 3.1` / `# 8.1` 都算。"""
    return set(re.findall(r"^#{1,6}\s+(\d+(?:\.\d+)*)", text, re.M))


def collect(*, include_tmp: bool = False
            ) -> tuple[list[Path], list[tuple[str, int, str, str]], int, int]:
    """扫一遍，返回 `(扫到的文件, 悬空清单, 解析成功数, 历史材料文件数)`。

    **把"扫描"从"判据"里拆出来**，是因为基线也要这份结果：`--write-baseline`
    与棘轮比对必须吃**同一份**扫描输出，各写一遍就等于让基线和判据用的不是同一个数
    （而这正是本项目付过代价的那类缺陷：**工具还在跑，读数已经不对了**）。
    """
    files = scan_files(include_tmp=include_tmp)
    have = known_files()
    # 每个文件的内容 + 它的章节集（用于同文档内解析 §N）
    cache: dict[Path, str] = {}
    for f in files:
        try:
            cache[f] = f.read_text(encoding="utf-8")
        except Exception:
            cache[f] = ""

    # 计划文档里的条目号与 Task 号
    plan_entries: dict[str, set[str]] = defaultdict(set)
    plan_tasks: dict[str, set[str]] = defaultdict(set)
    for f in files:
        if "plans" in f.parts and f.suffix == ".md":
            key = f.name
            plan_entries[key] = {f"{m[0]}{m[1]}" for m in PLAN_ENTRY.findall(cache[f])}
            plan_tasks[key] = set(TASK.findall(cache[f]))

    # 执行中的计划承诺要建的文件。**放行域只限 `docs/superpowers/`**（判据写在下面
    # 的调用处）——早先这里是全局放行，代价见 prospective_files_from 的最后一节。
    in_progress = {f.name: cache[f] for f in files
                   if "plans" in f.parts and f.suffix == ".md"
                   and is_plan_in_progress(cache[f])}
    prospective = prospective_files_from(in_progress)

    dangling: list[tuple[str, int, str, str]] = []      # (文件, 行号, 类, 目标)
    resolved = 0
    historical = 0          # 历史材料文件数（不解析路径，见 HISTORICAL_DIRS）

    for f in files:
        rel = str(f.relative_to(ROOT)).replace("\\", "/")
        text = cache[f]
        if historical_reason(rel) is not None:
            historical += 1
            continue
        my_sections = sections_of(text)
        # 这份文件是不是某个计划的"上位计划"（同目录下唯一一份 plans/*.md 就认它）
        my_plan = f.name if ("plans" in f.parts and f.suffix == ".md") else None

        for lineno, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#!") or "check_doc_references" in line:
                continue

            for token in BACKTICK.findall(line):
                token = token.strip()
                if not token or PLACEHOLDER.search(token):
                    continue
                # **只查路径。** 符号名那条判据太弱（"这个名字在仓库里出现过"几乎恒真），
                # 拿它报出来的每一条都要人工再核一遍，等于没查——反而是噪声。
                if not looks_like_path(token):
                    continue
                if in_negation_context(line, token):
                    resolved += 1
                    continue
                if (rel, token.split("::")[0].split("/")[-1]) in ACCEPTED or (rel, token) in ACCEPTED:
                    resolved += 1
                    continue
                if token.startswith(TOP_DIRS) is False and "*" in token:
                    continue
                # 系统路径（报错信息里抄出来的）不是本仓库的引用
                if "site-packages" in token or token.startswith(("lib/", "usr/", "C:")):
                    resolved += 1
                    continue
                core = path_core(token)
                # 放行域**只限 `docs/superpowers/`**（见 `prospective_files_from` 末节）：
                # 活文档引用一个"计划将要建"的文件不算数——那会让活文档永远追不上代码。
                if prospective and rel.startswith("docs/superpowers/"):
                    # 花括号简写要展开后再比：`optimizer/{cost,plan}.py` 是两个文件
                    hits = expand_braces(core)
                    if any(h in prospective or Path(h).name in prospective
                           for h in hits):
                        resolved += 1
                        continue
                if is_runtime(core):
                    resolved += 1
                    continue
                # **按设计不入库的工作区产物**（`_scratch/`、`.tmp*/`、`pulsescope/`…）：
                # 干净副本里没有它们不是缺陷，见 `is_gitignored()`。
                if is_gitignored(core):
                    resolved += 1
                    continue
                if core in have or (ROOT / core).exists():
                    resolved += 1
                    continue
                # 相对**同级项目**的引用（见 SUB_ROOTS 的说明）
                if any((ROOT / sub / core).exists() for sub in SUB_ROOTS):
                    resolved += 1
                    continue
                base = core.split("/")[-1]
                if any(Path(p).name == base for p in have):
                    resolved += 1
                    continue
                if "*" in core and glob_matches(core, have):
                    resolved += 1
                    continue
                dangling.append((rel, lineno, "文件", token))

            for sec in SECTION.findall(line):
                # §N 先在本文档里解析；解析不到再看它是不是指向上位文档的
                if sec in my_sections:
                    resolved += 1
                elif any(sec in sections_of(cache[g]) for g in files
                         if g.suffix == ".md" and g != f):
                    resolved += 1
                else:
                    dangling.append((rel, lineno, "章节", f"§{sec}"))

            if my_plan:
                continue
            for entry in re.findall(r"\b([GF]\d{1,2})\b", line):
                if any(entry in s for s in plan_entries.values()):
                    resolved += 1
                else:
                    dangling.append((rel, lineno, "计划条目", entry))

    return files, dangling, resolved, historical


# ================================================================ 棘轮（只许降不许升）

def count_by_file(dangling: list[tuple[str, int, str, str]]) -> dict[str, int]:
    """悬空按文件计数——**棘轮的作用域是"文件"，不是"整个仓库"**。

    只盯总数是不够的：修好 `docs/04` 一处、同时弄坏 `docs/08` 一处，总数不变、
    判据全绿，而那正是这个口子最该防的事。所以逐个文件比。
    """
    counts: dict[str, int] = defaultdict(int)
    for rel, _lineno, _kind, _token in dangling:
        counts[rel] += 1
    return dict(counts)


def load_baseline(path: Path | None = None) -> tuple[dict[str, int], int, list[str]]:
    """读棘轮基线，返回 `(每文件悬空数, total, 基线自身的问题)`。

    **文件不存在 ⇒ 空基线（`{}`, 0）**，也就是"任何悬空都算失败"。
    这是刻意的向后兼容：一份 `git archive` 的老副本、或者有人删掉了基线，
    检查器都要回到最严的判据，而不是"没有基线就等于全放过"
    ——后者会让"删掉基线文件"变成一条**关闭检查的开关**。
    """
    path = path or BASELINE_PATH
    if not path.is_file():
        return {}, 0, []
    data = json.loads(path.read_text(encoding="utf-8"))
    files = {str(k): int(v) for k, v in (data.get("files") or {}).items()}
    total = int(data.get("total", sum(files.values())))
    problems: list[str] = []
    if total != sum(files.values()):
        problems.append(
            f"{BASELINE_PATH.name} 自己的读数不自洽：total={total}，"
            f"但 files 相加是 {sum(files.values())}。"
            f"（手改基线最容易出这个——用 --write-baseline 重生成）")
    return files, total, problems


def write_baseline(by_file: dict[str, int]) -> int:
    """按**本次实测**重写基线文件。只许降：总量变大就拒绝写。

    **首次创建是唯一的例外**：基线不存在时"现有总量"是 0，若照判据拒绝，
    这份文件就永远建不出来。所以只有"已经有一份基线"时才拦涨——那时涨一定有原因，
    而那个原因应该是"去修"，不是"改账"。

    **首次创建要跑两遍**（实测撞到过）：基线的文件名被 `tests/` 与本文档正文引用着，
    第一遍扫描时它还不存在 ⇒ 那几处被算成悬空；文件写出来之后它们就解析了。
    所以第一遍的 `total` 会偏大 1–2 处，第二遍才收敛。第二遍之后重复跑，
    输出的文件应当**逐字节相同**（否则说明有文件在并发改动，读数不可信）。
    """
    exists = BASELINE_PATH.is_file()
    old, old_total, _ = load_baseline()
    total = sum(by_file.values())
    if exists and total > old_total:
        print(f"拒绝重写基线：本次实测 {total} 处 > 现有基线 {old_total} 处。\n"
              f"棘轮只许降不许升——多出来的那些应该去修，不是记账：")
        for rel, n in sorted(by_file.items()):
            if n > old.get(rel, 0):
                print(f"  {rel}: 基线 {old.get(rel, 0)} → 现在 {n}（+{n - old.get(rel, 0)}）")
        return 1
    payload = {
        "_reason": BASELINE_REASON,
        "_generated_at": _dt.date.today().isoformat(),
        "total": total,
        # **只记 > 0 的文件**：降到 0 的文件从表里删掉（否则表会越积越长，
        # 而"这个文件曾经悬空过"是没有信息量的）。
        "files": {rel: n for rel, n in sorted(by_file.items()) if n > 0},
    }
    BASELINE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已按实测重写 {BASELINE_PATH.name}：total={total}，{len(payload['files'])} 个文件"
          f"（原基线 total={old_total}）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="检查文档/注释里的交叉引用是否悬空")
    ap.add_argument("--all", action="store_true",
                    help="把基线内的存量悬空也逐条列出来（默认只列新增/超出的）")
    ap.add_argument("--scan-tmp", action="store_true", help="连 _tmp_* 临时文件也扫（金丝雀用）")
    ap.add_argument("--write-baseline", action="store_true",
                    help="按本次实测重写棘轮基线（只许降，变大就拒绝）")
    args = ap.parse_args()

    files, dangling, resolved, historical = collect(include_tmp=args.scan_tmp)
    by_file = count_by_file(dangling)

    if args.write_baseline:
        return write_baseline(by_file)

    baseline, base_total, baseline_problems = load_baseline()

    # ---- 判据：新增一定红，存量只许降 ----
    # ① 不在基线里的文件出现悬空（一处都不许有）
    new_files = sorted(f for f in by_file if f not in baseline)
    # ② 某文件悬空数 > 基线
    over_files = sorted(f for f in by_file
                        if f in baseline and by_file[f] > baseline[f])
    # ③ 总数 > total（兜底：防"一处涨一处降"相抵）
    total_over = len(dangling) > base_total
    bad = bool(baseline_problems or new_files or over_files or total_over)

    if not dangling:
        drop = ""
    elif base_total:
        drop = f"（基线 {base_total}，均为已删旧线的历史叙述）"
    else:
        drop = "（无基线 ⇒ 判据是最严的那档：一处都不许有）"
    print(f"扫了 {len(files)} 个文件；引用 {resolved + len(dangling)} 处，"
          f"解析成功 {resolved} 处，悬空 {len(dangling)} 处{drop}"
          + (f"；另有 {historical} 个历史材料文件按设计不解析路径" if historical else ""))

    if not bad:
        if dangling:
            print("均在基线内：没有新增文件、没有超出基线的文件。")
        else:
            print("没有悬空引用。")
        if args.all and dangling:
            print()
            for rel, lineno, kind, token in dangling:
                print(f"  [{kind}] {rel}:{lineno}  →  {token}")
        return 0

    # ---- 红了：**只打新增/超出的那些条目**（289 条全打出来没人读，等于没报）----
    for problem in baseline_problems:
        print(f"\n!! {problem}")
    if new_files:
        print(f"\n### 新增悬空：{len(new_files)} 个文件不在基线里（一处都不许有）")
        for rel in new_files:
            print(f"  {rel}（{by_file[rel]} 处）")
            for r, lineno, kind, token in dangling:
                if r == rel:
                    print(f"    [{kind}] {rel}:{lineno}  →  {token}")
    if over_files:
        print(f"\n### 超出基线：{len(over_files)} 个文件的悬空数涨了")
        for rel in over_files:
            print(f"  {rel}：基线 {baseline[rel]} → 现在 {by_file[rel]}"
                  f"（+{by_file[rel] - baseline[rel]}）；下面把它现有的条目全列出来——"
                  f"新冒出来的那一处就在里面（基线不比行号，只比条数）")
            for r, lineno, kind, token in dangling:
                if r == rel:
                    print(f"    [{kind}] {rel}:{lineno}  →  {token}")
    if total_over:
        print(f"\n### 总数越界：现在 {len(dangling)} 处 > 基线 total {base_total} 处")
        if not (new_files or over_files):
            print("  （逐文件都没超，但总数超了 —— 说明基线的 total 与 files 不一致）")
    print("\n棘轮只许降不许升：修好一处就把 scripts/doc_refs_baseline.json 里的数改小，"
          "降到 0 的文件从表里删掉；确实要记新账，跑 --write-baseline（它拒绝变大）。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
