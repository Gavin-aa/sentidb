"""CLI 测试：`main(argv)` 直调，覆盖 import → info → search → events → rebuild 全链路。

**为什么直调 `main()` 而不起子进程**：CLI 的真实契约是"参数进、退出码 + stdout 出"，
`main(argv) -> int` 把这两样暴露成普通返回值与普通字符串，测试就能像调用函数一样断言；
起子进程只会额外验证 "python -m" 的机制（那是解释器的事），却让失败信息变得难读。
"`main()` 不带参数读 sys.argv"这条路单独用一个用例钉住，`python -m sentidb.cli` 走的就是它。

**为什么必须钉住退出码**：CLI 是给脚本用的接口，退出码是它与 shell 之间的唯一协议——
0 之外一律表示"没干成"，且绝不能吐 traceback 吓调用方。所以参数错（未知子命令/缺 --input）、
数据错（--input 文件不存在）、库不对（目录里没有 meta.json）都要返回 1，
并给出一句中文说明；argparse 自己的用法错误是 3（用法错误那一档），同样非 0。

**为什么 `--embedding bge` 也要测**：CLI 是用户唯一会**手打**模型名的地方，
"拿 hash 建的库用 bge 去查"是这类工具最典型的静默错误（余弦名次全是噪声却不报错）。
用例里把 `BgeEmbedding` 换成桩，既不用加载真模型，又能钉住"开库即校验模型名"。

全程默认 `hash`（HashingEmbedding，确定性、离线）：CLI 的测试不该依赖真实模型，
否则 CI 上要么慢、要么因为下载不到权重而红。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
import pytest

from sentidb.cli import main
from sentidb.optimizer import stats as optimizer_stats

# ---- 测试数据 ----

BASE_TS = 1700000000.0        # → 2023-11-15T06:13:20+08:00（Asia/Shanghai，展示口径）

ROWS = [
    {"text": "四川长宁地震台网测定：震级 5.1 级，成都有震感",
     "source": "weibo", "timestamp": BASE_TS + 30, "metadata": {"url": "u0"}},
    {"text": "地震预警系统提前 20 秒向宜宾市民发出警报",
     "source": "zhihu", "timestamp": BASE_TS + 10, "metadata": {"url": "u1"}},
    {"text": "专家解读本次地震的余震序列与房屋抗震情况",
     "source": "bilibili", "timestamp": BASE_TS + 20, "metadata": {"url": "u2"}},
]


# ---- 全链路 ----

# ---- info ----

# ---- search ----

def test_wide_char_width_counts_cjk_and_ellipsis():
    """`_dw`：中文与省略号按 2 列算，ASCII 按 1 列算（表格对齐的唯一依据）。"""
    from sentidb.cli import _dw

    assert _dw("abc") == 3
    assert _dw("地震") == 4
    assert _dw("…") == 2
    assert _dw("震…") == 4


# ---- events ----

# ---- rebuild ----

# ---- delete / update 子命令（P7）----
#
# 删除在盘上只是给 `tombstones.log` 追加 8 字节，所以这两条子命令最该钉住的不是"文件
# 有没有变长"，而是**后续查询的结果变了**：删掉的那条不该再出现在 search / query 里，
# 更新之后新文本查得到、旧 doc_id 查不到。退出码规则与其它子命令一致：越界/未知的
# doc_id 是数据错误（1 + 一句中文，绝不吐 traceback），已删除是**幂等成功**（0）。
#
# 两条子命令都不需要 Embedding——删除不产生向量，更新在"没给 --text"时直接复用旧向量。
# 只有"改文本"才必须重新编码，所以 `--embedding` 在 update 上是**条件必需**的。


# ---- 参数错误 ----

def test_unknown_subcommand_exits_nonzero(capsys):
    code = main(["frobnicate", "--data-dir", "x"])
    captured = capsys.readouterr()
    assert code != 0
    assert "Traceback" not in captured.err


# ---- search：检索后端可切换（brute / ivf）----
#
# P5 的 CLI 要能把"用哪个索引"摆在命令行上，并且**说清楚这次是谁在回答**：
# 同一句查询在 brute 与 ivf 下给出不同名次是正常的（近似），但用户必须看得出差别从哪来。
# 所以这里既验"参数被真正转发"（两个后端在同一库上给出同一份名次），也验"输出如实标注"。


# ---- query / timeline / docs：混合查询与事件下钻（P6）----
#
# 这三条子命令把 P6 的查询层摆到命令行上。测试重点不在"能不能跑通"，而在**输出里
# 有没有说清这次查询是怎么查的**：backend（谁在算）、filter_mode（谓词与向量谁先谁后）、
# 候选数与被过滤数。这些数字是用户解释"为什么只拿到 3 条"的唯一依据，少一个，
# "候选不够"和"谓词太严"这两种完全不同的原因就分不开了。
#
# 时间在这里尤其要钉住：`query` 的时间窗走谓词（`timestamp >= '…' and timestamp < '…'`，
# 字面比较、不补整天），而 `timeline` 的 `--since/--until` 是**事件跨度重叠**语义。
# 两者名字不再相同（Task 12 把 query 的旧参数删掉了），所以"同名不同义"的坑已经填上；
# 但"只给日期该覆盖整天"这条规则在 timeline 那边仍然存在，差一天的错误不会报错，
# 只会安静地少（或多）几条，所以两种语义都各有用例钉住。


# 数据里最早/最晚一条的时间戳（epoch 字面量 + 偏移，不经过日期解析）：
# 时间线的排序与时间窗断言都对着它写，而不是对着某一行猜。
# ⚠️ 写法是**展示口径**（Asia/Shanghai，带 `+08:00`）：这些常量拿去和 CLI 的输出比，
# 所以它们必须与 `_fmt_time` 同一种口径——`Z` 的写法会整整差 8 小时。
TIMED_EARLIEST = "2023-11-15T06:13:30+08:00"     # BASE_TS + 10
TIMED_LATEST = "2023-11-15T06:14:00+08:00"       # BASE_TS + 40


# ---- timeline 时间窗改名（Task 14）----
#
# `timeline` 的窗口问的是"事件跨度与窗口有没有交集"，而 `query` 曾经的 `--since/--until`
# 问的是"单条文档落在哪"——同一个名字指两件事，README 只能靠一句警告兜着（Task 12 把
# `query` 那两个删了，Task 14 把 `timeline` 这两个改名）。所以这一节的判据主要落在
# **接口**上：新名字被认、旧名字仍是同一个参数、帮助文本自己说清语义。
#
# 计划教训 9（行为等价的重构，行为断言抓不住）在这里尤其成立：改名前后同一条命令的
# 输出**本来就该一样**，所以"跑通了"证明不了改名成功——只有"新名字存在"才证明得了。
# 反过来，窗口怎么算那部分（只给日期覆盖整天、倒置报错）仍要行为断言钉住，
# 免得改名顺手把 `until_exclusive=True` 或补整天的规则弄丢。

# ---- 事件参数：可指定、可持久化、可回显 ----
#
# 这一组钉住的是本仓库最贵的一个坑：事件树不落盘、每次打开都按参数重放重建，
# 而参数曾经既不在 CLI 上、也不在 meta.json 里 —— 于是一个按 threshold=1.1 建的库，
# 一次 `rebuild` 就被默认的 0.5 重放成了另一棵树（实测同一份 2000 条数据：
# 14 个事件 vs 1030 个），而且两边都不报错。


# ---- query --where：谓词语言成为唯一过滤入口（Task 12）----
#
# 这一组钉住的是**接口的替换**，不是"再加一个参数"：`--where` 取代了
# `--source/--since/--until`，所以旧参数必须**被 argparse 拒绝**（退出码 3，用法错误），
# 而不是"接受但静默忽略"——后者会让旧脚本照常退出 0、结果却全库返回，
# 那是最坏的一种"看起来没坏"。
#
# 断言为什么都带**行数**或**平台名**：只比较"退出码 0"或"where 的结果 == filters 的结果"
# 抓不住"where 被整条忽略"（计划教训 4）。每条都问过一句"这个特性完全没实现时它会红吗"。


def test_the_removed_source_flag_helper_is_gone():
    """`--source` 已从所有子命令上消失，为它写的那只解析函数不许再留在代码里当"锚点"。

    `_parse_sources` 是零调用的死函数，docstring 却还在描述一个**任何子命令都没有**的
    flag（`query` 的 `--source` 被 `--where` 取代，`timeline`/`update` 的同名参数各有
    自己的取值规则，不走它）。留着它的害处不是说谎那么简单：下一个读代码的人会以为
    "CLI 还有按来源过滤这条路"，或者顺手把一个没人验过的函数接回某个分支上——
    那样"来源过滤"就长出了第二处入口，而这次改造的全部意义正是消灭第二种写法。
    计划里"留着它当锚点"是 Task 13 的权宜（当时要在它附近加 `_parse_set`），
    本轮的评审要求随之作废：锚点已经不需要了，`_parse_set` 有自己的位置。
    """
    from sentidb import cli

    assert not hasattr(cli, "_parse_sources")


# ---- 端到端验收：四类操作共用同一套谓词（Task 16）----
#
# 计划原文这条测试的断言**不可能成立**（Task 16 的计划缺陷，已裁定）：
# `_cmd_query` 会把自己的 `--where` **原样回显**一行（`谓词：…（按此谓词过滤）`，
# Task 12 的设计：用户要对照自己写下的那行字），于是"weibo_old 在不在 stdout 里"
# 量到的是**回显行**而不是数据 —— `"weibo_old" in out` 恒真，`"weibo_old" not in out`
# 恒假（实测：删掉之后仍报 AssertionError，命中的就是回显那一行）。
# 裁定：四类操作、四个谓词表达式原样保留，断言落到**条数与落盘内容**上
# （计划教训 4/9/14：一次改造越是"行为等价"，行为断言越抓不住它，所以判据必须落到
# 条数这种会跟着特性一起变的东西上）。`where` 在这条链的任一步被短路，这里都会红。

# ---- 线 2：analyze / explain ----
#
# 两条新子命令都属于"不需要模型"那一档（统计只读文档；计划只取决于存活条数、选择率与 k），
# 所以它们的参数表里**没有** `--embedding`——那一档是 `info` / `events` / `rebuild` / `delete`
# 的既有约定，新命令照同一套走。


# ---- 线 2：explain（Task 10）----
#
# `explain` 与 `analyze` 同一档：参数表里**没有** `--embedding`（计划只取决于存活条数、
# 选择率与 k，与查询向量无关），开库走 `_open_any`。输出是"一张候选表 + 几行结论"，
# 所以断言的落点必须是**会跟着特性一起变的数**（选中的计划、统计状态、选择率），
# 只钉住几个标题词的写法，一个把值全写死的打印机也过得去（设计文档 §8 风险 3）。


# ---- 线 2：query 的执行方式由系统选（Task 11）----
#
# 设计文档 §1 诊断第 2 条（"执行方式由用户指定"）是让这个项目读起来像脚本而不是 DBMS 的
# 六个特征之一。这里把 `--backend` / `--filter-mode` / `--nlist` / `--nprobe` 从"用户告诉
# 系统怎么执行"降级为**调试开关**：不给 = 交给代价模型，给了 = 把计划空间钉在那一条上。
#
# "向后兼容"因此有**两半**，缺任何一半都挡不住"开关其实被忽略掉了"这种改法：
# ① 不给时选出来的必须是改造前的默认值（没跑 ANALYZE 的演示规模库上：`post+brute`，
#    适用范围见 F12：`k ≤ n_live ≤ 1 万`）；
# ② 给了时必须照给的那条执行——哪怕模型想选另一条、哪怕另一条估计更快。
# 另外两件事同样要在这层钉住：计划**要说出来**（既然不由用户定了，就必须回显），
# 以及统计信息的状态（缺了/过期了要如实提示，而不是拿着过期统计继续选计划）。


# ---- 线 3：一致性级别 strong / eventual（Task 10）----
#
# 这一层的交付物不是"多了一个参数"，而是**一行扫描口径**：这次查的是哪一档、扫了几段、
# 扫了多少行、跳过了谁。判据因此必须落在"两档的扫描范围与结果真的不同"上：
# 只断言"参数被接受、命令退出码 0"的用例，在 `--consistency` 被整个忽略掉的实现下
# 照样绿（本仓库 31+ 次同类缺陷，G46/G49/G50 都是"旋钮看起来转了、其实没接上"）。

CONSISTENCY_UNIQUE_TEXT = "独家：长宁地震现场最新消息与救援进展"


# ---- 线 2：Task 11 超出计划原文的补充 ----
#
# 计划原文那 4 条接不住四件事，都是本 Task 自己的验收项（前两条出自 F18 的推论）：
# ① **默认路径**上 `explain` 与 `query` 必须给出同一个计划——F18（三）实测过两者分家
#    （`explain` 说 pre、`query` 走 post、一条都没查回来），并把它留成了 Task 11 的验收项；
# ② `explain` 的 `--nlist` / `--nprobe` / `--recall-target` 必须与 `query` 同一套校验
#    （F18（四）：同一个坏参数，一条报参数错误、另一条先撞上"打不开库"）；
# ③ `p_query` 新加的 `--recall-target` 必须**真的传下去**——计划原文只写了参数表与校验，
#    没写 `_cmd_query` 里那次 `database.query(...)` 的调用，照抄落地就是一个"能过校验、
#    能被接受、然后被静默丢掉"的开关（F18（二）刚记过这类槽位接错）；
# ④ `--backend` 的默认值从 `brute` 改成 `auto` 在**演示规模上不可观测**（两者恰好选出
#    同一条计划，F12），所以那半个默认值只能靠"让代价模型说两次不同的话"来钉（F15）。


# ---- 线 2：info 报告统计信息状态 + 子命令清单收尾（Task 12）----
#
# `info` 是"看这个库"的那条命令：统计信息存下来之后，**看得见**才算真的补上了
# （spec §1 诊断第 4 条就是"库里一个统计数字都没存"）。所以下面钉的不是"有没有那一行字"，
# 而是**那一行说的状态与数字**：未收集 / 已收集（带存活条数与桶数）/ 已过期（带两个时刻
# 的计数，并且要告诉用户下一步怎么办）。


# ---- 线 2：端到端验收 ----


# ---- 线 3：`segments` / `compact` 两条维护子命令（Task 13）----


# ---- 线 3：`info` 的段报告（Task 15）----


# ---- 线 4：`relational` / `hybrid` 两条子命令（Task 10）----
#
# 这一节要钉的不是"能不能跑通"，而是四件**别的东西**：
#
# 1. `--where` 走的确实是**线 1 的那份谓词语言**（不是新语法），而且多表字段可用——
#    判据是**与同样条件的裸 SQL 逐条相同**（真值是 SQLite 自己算的，不是我们另一条路）。
# 2. `--explain` 里**真的出现**索引名、连接顺序与两个代价——不是"输出非空"就算过
#    （"非空"这种断言对"把计划写成一句常量"的实现是无感的）。
# 3. 裸列名给**一句中文**、退出码非 0、**不吐 traceback**。
# 4. `hybrid` 在候选集够大时返回 k 条，且**每一条都满足关系条件**——只断"返回了 k 条"
#    的话，一个"完全不过滤"的实现在候选库够大时照样能过。
#
# 夹具是一份**小到能手算**的关系库（3 用户 / 2 问题 / 5 回答），理由与 `tests/test_join.py`
# 相同：真值要能一个个数出来。真库（`data/relational.db`）上的端到端读数在 README 与
# 报告里，不进用例——`data/` 不入库，用例不能依赖它。

REL_USERS = 3
REL_TRUTH_IDS = [101, 103, 105]        # voteup > 100 且 is_org = 0 的三条


# ---- 线 6 / Task T-a：退出码 3 的载体（`UsageError`）----
#
# 这一组钉的是**退出码的语义分档**，不是"多一条子命令"：六档（spec-3 §13：
# 0 成功 / 1 兜底 / 2 `BUSY` / 3 `USAGE` / 4 `CORRUPT` / 5 `UNSUPPORTED_FORMAT`）里，
# 2 与 3 的区分是承重的——2 = "库被别人占着，**等会儿再试**"（可重试），3 = "命令本身
# 写错了，**重试无用**"。argparse 的用法错误原本原样返回 2 ⇒ 上层脚本会把一个语法错误
# 当成"忙"，重试到天亮也不会成功。下面每条用例各钉一档：


def test_the_exit_code_table_is_the_only_place_that_spells_out_codes():
    """码表**只有一份**：`src/` 里不许再手写退出码字面量，常量名也只许定义一处。

    为什么这条必须写成用例、不能"靠审查"：退出码是 CLI 与 shell 之间唯一的协议，
    而"顺手再写一个 `return 3`"在**任何**行为用例里都不会红——它只在**码值变了**或
    **多出一档**时才现形（那时两个地方各说各话，用户看到一个自相矛盾的工具）。
    同理，常量名抄到第二个模块后，`EXIT_BUSY` 改值时两份会悄悄分叉。

    扫的形态（每一种都要能红）：
    * `return 2/3/4/5`——手写的"非兜底"码；
    * **显式退出**：`SystemExit(2..5)` 与关键字形式 `SystemExit(code=2..5)`、
      `sys.exit(...)`、`os._exit(...)`、内建 `exit(...)`、以及任何 `X.exit(<int>)`
      （argparse 的 `parser.exit(status)` 就在这一类）；别名也算：`import sys as s`
      ⇒ `s.exit(...)`、`from os import _exit` ⇒ 裸 `_exit(...)`；
    * `X.error(...)`（**任何接收者**）：argparse 的 `parser.error()` 内部就是
      `SystemExit(2)`，等于手写了一个 BUSY 码。不按接收者名字过滤——`p.error(...)`
      与 `self.parser.error(...)` 都不叫 "parser"，按名字过滤会漏掉它们（审查实测）；
    * `EXIT_*` 的赋值（含元组解包与 `AnnAssign` 的 `EXIT_USAGE: int = 3`）：
      **每个名字只许一处**，且六个值就是 0/1/2/3/4/5。

    **不扫的几类，以及为什么**（不许默默漏）：
    * `return 0` / `return 1`：0/1 在纯函数里普遍是"假/真"或"计数"（今天 `src/` 里
      `return 0` 到处都是），扫它会逼着无关模块 import CLI 的码表；而 2..5 在 `src/`
      里没有任何"计数"用途（今天零命中），所以只扫这四个值；
    * `raise SystemExit(main())`（三个模块入口）：参数不是字面量，是**转发**码表已经
      算好的整数，扫它等于禁止 `python -m` 的标准入口写法；
    * `SystemExit()` / `sys.exit()` 无参：码是 `None`，不构成字面量；
    * 别名 import 只认**同文件**声明（跨模块再导出不可判，那属于更靠上的结构判据）——
      这条写在这里是为了说明边界，不是"已知漏扫"。

    用 `ast` 而不是正则：`multimodel.py` 的 docstring 里正当地写着子进程的
    `sys.exit(2)`（那是给读者看的示范），正则会把那段散文判红；`ast` 只看得懂**真代码**。
    """
    import ast
    from pathlib import Path

    import sentidb.cli as cli_module

    table = {"EXIT_OK": 0, "EXIT_ERROR": 1, "EXIT_BUSY": 2,
             "EXIT_USAGE": 3, "EXIT_CORRUPT": 4, "EXIT_UNSUPPORTED": 5}
    assert {name: getattr(cli_module, name) for name in table} == table, \
        "码表就是 spec-3 §13 那六档：0 成功 / 1 兜底 / 2 BUSY / 3 USAGE / 4 CORRUPT / 5 UNSUPPORTED"

    src = Path(cli_module.__file__).resolve().parents[1]
    assert src.name == "src", f"码表扫描的根目录不对：{src}"
    bad_codes = {2, 3, 4, 5}                 # 见 docstring「不扫的几类」
    names = set(table)
    definitions: list[tuple[str, int, str]] = []
    literal_exits: list[tuple[str, int, str]] = []

    def const_int(node):
        if (isinstance(node, ast.Constant) and isinstance(node.value, int)
                and not isinstance(node.value, bool)):
            return node.value
        return None

    def exit_arg(call):
        """显式退出的码：位置第 0 个实参，或关键字 `code=` / `status=`。"""
        if call.args:
            return const_int(call.args[0])
        for kw in call.keywords:
            if kw.arg in ("code", "status"):
                got = const_int(kw.value)
                if got is not None:
                    return got
        return None

    for path in sorted(src.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        here = str(path.relative_to(src))

        # 同文件内的 sys / os / 裸 exit 别名（跨模块再导出不可判，见 docstring）
        sys_names, os_names, bare_exits = set(), set(), {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "sys":
                        sys_names.add(alias.asname or "sys")
                    elif alias.name == "os":
                        os_names.add(alias.asname or "os")
            elif isinstance(node, ast.ImportFrom) and node.module in ("sys", "os"):
                for alias in node.names:
                    if (node.module, alias.name) in {("sys", "exit"), ("os", "_exit")}:
                        bare_exits[alias.asname or alias.name] = f"{node.module}.{alias.name}"

        for node in ast.walk(tree):
            if isinstance(node, ast.Return):
                got = const_int(node.value)
                if got in bad_codes:
                    literal_exits.append((here, node.lineno, f"return {got}"))
            elif isinstance(node, ast.Call):
                func, code = node.func, exit_arg(node)
                if isinstance(func, ast.Name):
                    if func.id == "SystemExit" and code in bad_codes:
                        literal_exits.append((here, node.lineno, f"SystemExit({code})"))
                    elif func.id == "exit" and code in bad_codes:
                        literal_exits.append((here, node.lineno, f"exit({code})"))
                    elif func.id in bare_exits and code in bad_codes:
                        literal_exits.append(
                            (here, node.lineno, f"{bare_exits[func.id]}({code})"))
                elif isinstance(func, ast.Attribute):
                    receiver = func.value
                    owner = None
                    if isinstance(receiver, ast.Name):
                        if receiver.id in sys_names:
                            owner = "sys"
                        elif receiver.id in os_names:
                            owner = "os"
                    if func.attr in ("exit", "_exit") and code in bad_codes:
                        literal_exits.append(
                            (here, node.lineno, f"{owner or '<接收者>'}.{func.attr}({code})"))
                    elif func.attr == "error":
                        # **所有** `.error(...)` 都扫，不按接收者名字过滤：`p.error(...)`
                        # 与 `self.parser.error(...)` 都是 argparse 的用法错误出口
                        # （内部 `SystemExit(2)`），而 `p` / `self.parser` 恰恰不叫
                        # "parser"。今天 `src/` 里 `.error(` **零命中**，所以不会误报；
                        # 将来引入 `logger.error(...)` 时这条会红——那时**显式**在代码里
                        # 给日志换个方法名（或在这条用例里登记豁免并写理由），
                        # 而不是把过滤条件放宽回去。
                        literal_exits.append(
                            (here, node.lineno, f"{ast.unparse(func.value)}.error(...)"
                                                " ⇒ SystemExit(2)"))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = (node.targets if isinstance(node, ast.Assign) else [node.target])
                for target in targets:
                    # 码表可以一个一个赋，也可以写成 `A, B, … = 0, 1, …`（元组解包）
                    leaves = target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]
                    for leaf in leaves:
                        if isinstance(leaf, ast.Name) and leaf.id in names:
                            definitions.append((here, node.lineno, leaf.id))

    where = [f"{f}:{line} {what}" for f, line, what in literal_exits]
    assert not where, ("退出码只许从码表里取（`return 3` 写 `return EXIT_USAGE`、"
                       "`SystemExit(2)` 写 `SystemExit(EXIT_BUSY)`、`parser.error()` 改报 "
                       f"`UsageError`）；命中：{where}")

    by_name: dict[str, list[str]] = {}
    for f, line, name in definitions:
        by_name.setdefault(name, []).append(f"{f}:{line}")
    assert set(by_name) == names, f"码表缺项：定义到的是 {sorted(by_name)}"
    for name, places in by_name.items():
        assert len(places) == 1, f"{name} 定义了 {len(places)} 处（码表只许一份）：{places}"


def test_an_unknown_subcommand_exits_3_not_2(capsys):
    """未知子命令 ⇒ **3**（用法错误），不是 2（`BUSY` = 可重试）。

    红的样子：argparse 的 `SystemExit(2)` 原样穿出 ⇒ 2；连 `SystemExit` 一起转、
    但抛的是 `ValueError` 而不是 `UsageError` ⇒ 落进通用出口 ⇒ 1。
    """
    code = main(["no-such-command"])
    err = capsys.readouterr().err
    assert code == 3, err
    assert "no-such-command" in err, "argparse 自己的提示不许被吞掉（要指出拼错的是哪个）"
    assert "用法错误" in err, "3 这一档要能看出来是用法错误，而不是原始 argparse 输出"
    assert "Traceback" not in err


def test_mm_history_rejects_a_non_numeric_as_of_as_a_usage_error(tmp_path, capsys):
    """`mm-history --as-of abc`（类型错）⇒ **3**。

    这是 `type=int` 那类错误的代表：argparse 在**开库之前**就拒收，所以这里不需要
    一个真库。红的样子三种：不归一成 `UsageError` ⇒ 2；把 `UsageError` 映射成 1 ⇒ 1；
    归一了但漏掉 `except UsageError` ⇒ 2。
    """
    code = main(["mm-history", "question", "1", "--store", str(tmp_path / "lib"),
                 "--as-of", "abc"])
    err = capsys.readouterr().err
    assert code == 3, err
    assert "--as-of" in err, "要指出是哪个参数错了（argparse 的原话不许被我们的出口覆盖）"
    assert "Traceback" not in err


def _logged_in_main(tmp_path, argv: list[str]) -> int:
    """跑一条 `mm-*` 之前先**真的**登录一次（T-d 起 `mm-*` 一律要求登录）。

    走 `appdb` 的 API 而不是 `mm-login`：后者会往 stdout 打字，而这些用例正在断言
    `mm-history` 的输出与退出码。session 绑到 argv 里那个 `--store`（命令层校验
    "一个 app.db 只服务一个库"）；app.db 放在 store 目录**之外**，不碰被测库的字节。
    """
    import sentidb.appdb as appdb

    store = Path(argv[argv.index("--store") + 1])
    app_db = Path(tmp_path) / "authz" / "app.db"
    if app_db.is_file():
        connection = appdb.connect(app_db)
        try:
            row = connection.execute(
                "SELECT id FROM principal WHERE name = ?", ("alice",)).fetchone()
            principal_id = int(row[0])
        finally:
            connection.close()
    else:
        principal_id = appdb.bootstrap_admin(app_db, "alice", "pw")
    appdb.write_session(app_db, principal_id, store=store)
    return main([*argv, "--app-db", str(app_db)])


def test_a_busy_data_dir_exits_2_and_keeps_the_lock_message(tmp_path, capsys):
    """库被另一个打开着的库占着 ⇒ **2**，消息含「数据目录已被占用」（`lockfile` 的原文）。

    为什么这条必须**真开两次库**，而不是打桩一个 `Busy`：要红的是"这一档根本没人接"
    这个实现——`Busy` 同时是 `ValueError`/`RuntimeError` 的子类，没人接就落进兜底报
    **1**（等于告诉上层"别重试"）。红的样子：删掉 `except (Busy, DataDirBusy)` ⇒ 1；
    把它映射成 3 ⇒ 3。

    ⚠️ **"删掉 `except Busy` 那一支"不会红**（实测）：`Busy` 是 `DataDirBusy` 的子类，
    同一元组里的 `DataDirBusy` 照样接得住、照样退 2。所以本族与 doc 库那族**没有可观察
    差异**，这也正是 `main()` 里把两族合成一条的依据；别把"少了它就会退错"写进注释。

    走 `mm-history`（`MultiModelStore`）：只有它把内部的 `DataDirBusy` 转抛成公开的
    `Busy`。第二次打开被**内核锁**挡下 ⇒ 真的 `Busy`，不靠打桩。
    """
    import sentidb.multimodel as mm

    lib = tmp_path / "lib"
    holder = mm.MultiModelStore(lib, embedding=None)
    holder.create()
    try:
        code = _logged_in_main(tmp_path, ["mm-history", "question", "1", "--store", str(lib)])
    finally:
        holder.close()
    err = capsys.readouterr().err
    assert code == 2, err
    assert "数据目录已被占用" in err, err
    assert err.startswith("错误："), f"2 这一档的出口前缀是「错误：」：{err}"
    assert "Traceback" not in err


def test_help_still_exits_0_although_usage_errors_exit_3(capsys):
    """`--help` 仍是 **0**：它走的也是 `SystemExit`，不许跟用法错误一起转成 3。

    同时钉住 **epilog 的六档文字**（那是用户唯一会读到的码表）：只改实现不改说明书，
    用户看到的仍是一张过期码表。红的样子：把 `SystemExit` 一律当成用法错误 ⇒ 0 变 3；
    epilog 少写 4/5 两档 ⇒ 第三句红。
    """
    assert main(["--help"]) == 0
    out, err = capsys.readouterr()
    # `segments` 这条命令在删线（`docs/13` §2.3）里已经删掉，断言改成"列表两端都还在"：
    # 只断一个名字抓不到"清单被截断"这种漏，两端各取一个才抓得到。
    assert "mm-account" in out and "mm-ws-remove" in out, "帮助文本没打印出来，0 就没有意义了"
    assert "4 库损坏" in out and "5 格式不认识" in out, \
        f"epilog 必须报全六档（4 库损坏 / 5 格式不认识）：{out[-400:]}"
    assert "用法错误" not in err, err

    assert main(["no-such-command"]) == 3        # 同一对：一个 0、一个 3


def test_a_plain_runtime_error_is_not_mistaken_for_a_busy_library(tmp_path, capsys, monkeypatch):
    """**没接宽**：非 `DataDirBusy` 的 `RuntimeError` 仍是 **1**，不是 2。

    红的样子：把 `except DataDirBusy` 写成 `except RuntimeError` ⇒ 这里拿到 2。
    不是"挑剔实现细节"：`RuntimeError` 是成千种内部错误的父类，被映射成"忙，等会儿
    重试"的后果是——真正的 bug 变成一句"等会儿再来"，重试一万次也不会成功。
    """
    import sentidb.cli as cli_module

    def boom(_args):
        raise RuntimeError("内部错误：与数据目录锁无关")

    monkeypatch.setattr(cli_module, "_cmd_mm_history", boom)
    store = tmp_path / "mm"
    store.mkdir()
    code = _logged_in_main(tmp_path, ["mm-history", "question", "1", "--store", str(store)])
    err = capsys.readouterr().err
    assert code == 1, err
    assert "数据目录已被占用" not in err, err
    assert "Traceback" not in err


def test_no_subcommand_is_a_usage_error_with_a_readable_message(capsys):
    """没给子命令 ⇒ **3**（用法错误），且 stderr 说清"缺什么、有哪些可用"。

    它是用法错误的**定义性例子**（用户什么都没给），留在 1 就是六档码表里一个
    **未文档化的例外**。红的样子：码留在 1 ⇒ 第一句红；只返回码不打字 ⇒ 后两句红。
    """
    assert main([]) == 3
    err = capsys.readouterr().err
    assert "用法错误" in err and "缺少子命令" in err, err
    # 同上：`segments` 已删（`docs/13` §2.3）；改成清单两端各取一个，防"被截断"。
    assert "mm-account" in err and "mm-ws-remove" in err, "可用子命令的清单不许丢"
    assert "usage:" in err.lower(), "argparse 的用法提示也要打出来（否则只剩一句断言）"


def test_a_corrupt_store_exits_4_not_1(tmp_path, capsys, monkeypatch):
    """库损坏 ⇒ **4**（`EXIT_CORRUPT`，spec-3 §13），不是 1、更不是 3。

    与 1 的区别是**给谁看**：1 是"你给的参数/数据不对，去改"；4 是"盘上的字节坏了，
    重试无用、按指引报修或从快照恢复"。`Corrupt` 是 `ValueError` 的子类，没人单独接
    就落进兜底报 1——这条用例的红样正是"没接"或"接成 3"。

    走 `mm-query` 那条路（不自己接 `Corrupt`）：`mm-history` 的 handler 自己接住了它，
    打桩到 handler 上测的只是"能不能抛出来"。这里直接让 handler 抛，只为在**分派层**
    钉住映射。
    """
    import sentidb.cli as cli_module
    from sentidb.storage.segment_kind import Corrupt

    def boom(_args):
        raise Corrupt("CORRUPT：question.rows 只有 0 字节，而提交点里记着 42 字节")

    monkeypatch.setattr(cli_module, "_cmd_mm_history", boom)
    store = tmp_path / "mm"
    store.mkdir()
    code = _logged_in_main(tmp_path, ["mm-history", "question", "1", "--store", str(store)])
    err = capsys.readouterr().err
    assert code == 4, err
    assert err.startswith("库损坏："), f"4 这一档的出口前缀是「库损坏：」：{err}"
    assert "错误：" not in err, f"不许落进兜底那一档：{err}"
    assert "Traceback" not in err


def test_an_unsupported_format_exits_5_not_1(tmp_path, capsys):
    """格式不认识 ⇒ **5**（`EXIT_UNSUPPORTED`，spec-3 §13），不是 1。

    夹具是"半成品库"：`schema.json` 在、`commit.json` 不在 ⇒ `_load_commit` 抛
    `UnsupportedFormat`（D-10：没有提交点 ⇒ 视为 v0，报错里带"删掉重建/从原始数据
    重建"两条出路）。红的样子：没有 `except UnsupportedFormat` ⇒ 落进兜底报 1，而 1
    的意思是"改改参数重跑"，与"这个库的版本不认识"完全不是一回事。
    """
    import sentidb.multimodel as mm

    half = tmp_path / "half"
    store = mm.MultiModelStore(half, embedding=None)
    store.create()
    store.close()
    (half / "commit.json").unlink()

    code = _logged_in_main(tmp_path, ["mm-history", "question", "1", "--store", str(half)])
    err = capsys.readouterr().err
    assert code == 5, err
    assert "重建" in err, f"5 这一档必须带处置指引（重建/删掉）：{err}"
    assert "Traceback" not in err


def test_a_systemexit_from_a_handler_does_not_escape_main(tmp_path, capsys, monkeypatch):
    """handler 里 `raise SystemExit(2)` 也不许穿出 `main()`：归成用法错误（3）。

    为什么接住它而不是"写进注释禁止"：`main()` 的契约是"**只返回整数、绝不抛异常**"，
    而 argparse 的 `parser.error()` 在 handler 里会抛 `SystemExit(2)`——那是最容易被
    顺手用上的一句（handler 自己也有一个 `parser` 时）。光写"不许用"挡不住它，接住才挡得住；
    而且原样穿出时码是 2（`BUSY`），上层会把"内部命令错误"读成"忙，重试就好"。

    红的样子：dispatch 段没有 `except SystemExit` ⇒ 异常逃出 `main()`（测试拿到
    `SystemExit` 而不是整数）；把它原样返回码 ⇒ 拿到 2。
    """
    import sentidb.cli as cli_module

    def boom(_args):
        raise SystemExit(2)

    monkeypatch.setattr(cli_module, "_cmd_mm_history", boom)
    store = tmp_path / "mm"
    store.mkdir()
    code = _logged_in_main(tmp_path, ["mm-history", "question", "1", "--store", str(store)])
    err = capsys.readouterr().err
    assert code == 3, err
    assert "用法错误" in err, err
    assert "Traceback" not in err

    def ok(_args):
        raise SystemExit(0)

    monkeypatch.setattr(cli_module, "_cmd_mm_history", ok)
    assert _logged_in_main(tmp_path, ["mm-history", "question", "1", "--store", str(store)]) == 0

    def boom_with_message(_args):
        raise SystemExit("磁盘满了：请先清理再启动")

    # **`SystemExit("消息")` 的码就是那句消息**（F14）：不许把它换成"退出码 1"，
    # 原消息是用户唯一能看到的诊断。
    monkeypatch.setattr(cli_module, "_cmd_mm_history", boom_with_message)
    code = _logged_in_main(tmp_path, ["mm-history", "question", "1", "--store", str(store)])
    err = capsys.readouterr().err
    assert code == 3, err
    assert "磁盘满了：请先清理再启动" in err, f"原消息不许被吞掉：{err}"
    assert "Traceback" not in err


# ---- `mm-info` 的模型与维度（P21「模型与维度」那一格的**唯一**读数来源）----


def _mm_store_with_vectors(lib):
    """造一个有向量的库，并返回**另一个句柄**读到的 `(模型名, 维度)`。

    用第二个句柄读，是为了让判据的期望值来自"打开这个库得到的事实"，而不是写库那次
    调用留下的局部变量——后者在"没有真的落盘"时也是对的（当前提坏掉，判据就恒真）。
    """
    from sentidb.embedding.hashing import HashingEmbedding
    from sentidb.identity import EntityKey
    from sentidb.multimodel import MultiModelStore
    from sentidb.relational import loader

    writer = loader.create_multimodel_store(lib, embedding=HashingEmbedding(dim=6))
    try:
        writer.put(EntityKey("question", "1"),
                   row={"title": "标题", "created_at": 1, "updated_at": 1},
                   vector=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6])
    finally:
        writer.close()
    reader = MultiModelStore(str(lib))
    try:
        return reader.embedding_recorded, reader.vector_space_dim
    finally:
        reader.close()


def test_mm_info_reports_the_model_and_dimension_read_off_the_store(tmp_path, capsys):
    """**MI-1**：`mm-info` 的「向量模型 / 向量维度」= `store.embedding_recorded` / `vector_space_dim`。

    两行都是**既有 API 的读数**，命令这边一个数都不算。判据钉的是那两个属性本身
    （不是某个字符串常量），所以"换了模型名/维度它就跟着变"也一起被钉住了。

    红的样子：把模型行写成这次开库给的 `--embedding`（不给时那行是「未记录（老库）」，
    与库里的记录不等 ⇒ 红）；把维度行写成 `store._committed.vector_dim or 0` 而不区分
    `None` ⇒ 空库那条红（见下一条）。
    """
    lib = tmp_path / "mm"
    model, dim = _mm_store_with_vectors(lib)
    # 夹具自己先立住：这两格要是空的，下面的断言就成了"空 == 空"。
    assert model == "HashingEmbedding", model
    assert dim == 6, dim

    from sentidb import appdb

    code = _logged_in_main(tmp_path, ["mm-info", "--store", str(lib)])
    captured = capsys.readouterr()
    out = captured.out
    assert code == 0, captured.err
    assert f"向量模型：{model}" in out, out
    assert f"向量维度：{dim}" in out, out
    # ① 既有那几行的顺序与措辞一个字不动（新行只加在末尾）
    assert out.splitlines()[:2] == [f"库路径：{lib}", f"store_id：{appdb.store_id(lib)}"], out
    assert out.splitlines()[-3:-1] == [f"向量模型：{model}", f"向量维度：{dim}"], out
    # M3c / N-05：缺陷那一行**只加在末尾**（既有行一个都不动）——它是
    # `defects.defect_sets` 的读数，与 `mm-relational --defect` 的筛选同源。
    assert out.splitlines()[-1].startswith("缺陷："), out


def test_mm_info_says_an_empty_library_has_no_vectors_instead_of_zero(tmp_path, capsys):
    """空库：维度行是「库里还没有向量」，**不是 0**；老库：模型行是「未记录（老库）」。

    为什么 0 与"还没有"必须分开：0 是一个真实维度，写成 0 之后"空库"与"零维库"在读数上
    一模一样，而页面只能照抄这一行 —— 一格假读数会一路假到底。

    红的样子：`print(f"向量维度：{dim or 0}")` ⇒ 第一段红（空库写成 0）；
    `print(f"向量模型：{model}")` ⇒ 第二段打出一个 `None` 字样 ⇒ 红。
    """
    from sentidb.embedding.hashing import HashingEmbedding
    from sentidb.multimodel import MultiModelStore
    from sentidb.relational import loader

    empty = tmp_path / "empty"
    loader.create_multimodel_store(empty, embedding=HashingEmbedding(dim=6)).close()
    reader = MultiModelStore(str(empty))
    try:
        assert reader.embedding_recorded == "HashingEmbedding"
        assert reader.vector_space_dim is None, "夹具不对：空库上不该有维度"
    finally:
        reader.close()

    assert _logged_in_main(tmp_path, ["mm-info", "--store", str(empty)]) == 0
    out = capsys.readouterr().out
    assert "向量模型：HashingEmbedding" in out, out
    assert "向量维度：库里还没有向量" in out, out
    assert "向量维度：0" not in out, out

    old = tmp_path / "old"                      # `schema.json` 里没有 embedding 段的老库
    store = MultiModelStore(str(old), embedding=None)
    store.create()
    store.close()
    assert _logged_in_main(tmp_path, ["mm-info", "--store", str(old)]) == 0
    out = capsys.readouterr().out
    assert "向量模型：未记录（老库）" in out, out
    assert "向量维度：库里还没有向量" in out, out
    assert "None" not in out, out
