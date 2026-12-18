"""docstring / 文档里的交叉引用不许悬空。

## 为什么这是一条测试而不是一个"记得跑的脚本"

线 4 收尾时抓到过两次同类缺陷：

1. `index/btree.py` 的 docstring 写着"持久化……已在计划末尾列为后续项"，
   **而计划末尾根本没有列它**；
2. `G94` / `G95` 这两个编号被 **42 处**引用（含 `src/sentidb/optimizer/cost.py` 四处、
   `plan.py`、db.py、`storage/migrate.py` 以及多个测试与脚本），
   **却从来没有被定义过**——顺着一处代码注释里的编号去查，查不到任何东西。

这两条的共同点是：**它们自带一个"已处理"的标签**，所以读的人（包括三个月后的作者）
会直接跳过。人眼查不完（仓库里带反引号的引用有三千多处），
所以判据必须是**自动的**——写在这里，跟着 `pytest` 一起跑。

## 这个检查器的已知盲区（写在这里，免得它被当成万能的）

- **否定语境会被放过**：一句"`X.py` 不存在"里的 `X.py` 不算悬空。
  代价是真实的"这个文件坏了"也会被漏掉。反证过：不这样做，
  任何悬空引用只要在句子里加个"不存在"就能逃掉。
- **符号名不查**：也曾想查"这个函数名在仓库里存不存在"，但那判据几乎恒真
  （随便一个常见词都能命中），报出来的每一条都要人工再核——等于没查。
- **放行名单是精确的**：`ACCEPTED` 里一条条列着"文件确实不存在、但这段文字正是
  在说这件事"，每条带理由。**名单短且带理由，是这个检查还可信的前提。**
- **存量挂账（棘轮，已清零）**：历史上曾用一份基线文件登记过旧线历史叙述的
  悬空数。2026-12-18 清零并删除该文件后，判据回到“任何悬空都红”；`load_baseline()` 仅
  为旧分支保留兼容，当前仓库不再有白名单。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKER = ROOT / "scripts" / "check_doc_references.py"
BASELINE = ROOT / "scripts" / "doc_refs_baseline.json"


def test_the_checker_itself_exists():
    assert CHECKER.is_file(), f"检查器不见了：{CHECKER}"


def test_no_dangling_references_in_source_or_docs():
    """全仓库扫一遍。有悬空就红，并把清单打出来。"""
    proc = subprocess.run([sys.executable, str(CHECKER)],
                          capture_output=True, text=True, cwd=ROOT)
    assert proc.returncode == 0, (
        "文档/注释里有悬空的交叉引用——它指向的东西不存在：\n"
        + proc.stdout + proc.stderr)


def test_the_checker_actually_bites(tmp_path):
    """**反向验证：检查器真的抓得到东西。**

    一条只会说"通过"的检查与没有检查是同一件事。本项目为此付过代价
    （两次被自己的测量工具骗过去），所以这里放一条金丝雀：
    造一个引用不存在文件的模块，检查器**必须**报它。

    放在 `src/sentidb/` 下是因为检查器扫的就是那几个目录；
    用 `_canary` 前缀并在 finally 里删掉，不留痕。

    **名字是拼出来的，不是字面量**：第一版把它写成完整的反引号路径，
    于是**检查器把自己的金丝雀当成了悬空引用**（它扫 `tests/`，
    而那句话里就有一个指向不存在文件的引用）。这很讽刺，但它是真的：
    写检查器的测试时，测试自己也在被检查。
    """
    name = "nosuchmodule" + "_canary.py"
    # **文件名必须带 PID。** 第一版用的是固定名（不带 PID 的那个 _tmp_refcheck 名字），
    # 于是**两个 pytest 同时跑就会撞车**——本仓库的变异工具会跑全量 pytest，
    # 而主控那边也可能同时在跑。撞车的症状很迷惑：另一边看到"悬空 1 处，
    # 指向那个 _tmp_refcheck 文件"，而它是**这一边正在用的**。
    # 实测撞到过一次（Task 2 实施期间），排查花了十几分钟。
    canary = ROOT / "src" / "sentidb" / f"_tmp_refcheck_{os.getpid()}.py"
    canary.write_text(f'"""见 `src/sentidb/{name}` 的实现。"""\n', encoding="utf-8")
    try:
        proc = subprocess.run([sys.executable, str(CHECKER), "--scan-tmp"],
                              capture_output=True, text=True, cwd=ROOT)
        assert proc.returncode != 0, (
            "检查器没抓到一条明显的悬空引用——它已经失去作用了\n" + proc.stdout)
        assert name in proc.stdout, (
            "报错了，但报的不是那条金丝雀：\n" + proc.stdout)
    finally:
        canary.unlink(missing_ok=True)

# ================================================================ 历史材料的口子

def _checker_module():
    """把检查器当模块加载（它是个脚本，没有包路径）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("_refcheck_for_test", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_historical_directories_are_pinned_and_each_says_why():
    """**整片放行的口子只有三个目录，每个都得写明理由。**

    这是检查器里唯一一处"不解析路径"的豁免。若谁能顺手往里加一个目录，
    那片区域就对它永久失明，而输出里只会多一行"另有 N 个文件不解析"——
    那正是本项目最怕的失败形状：**工具还在跑，判据已经没了。**

    所以把集合钉在这里：要加目录，必须同时改这条测试，改的人就会被迫想一遍
    "这片为什么算历史材料"。
    """
    checker = _checker_module()
    assert set(checker.HISTORICAL_DIRS) == {
        "docs/superpowers/", "docs/reviews/", "docs/reports/",
    }, "历史材料目录集合变了：加/减目录都要同时改这条测试并说明理由"
    for prefix, reason in checker.HISTORICAL_DIRS.items():
        assert prefix.endswith("/"), f"必须是目录前缀（否则会误放行同名文件）：{prefix}"
        assert len(reason.strip()) >= 15, f"{prefix} 的理由太短，读不出为什么：{reason!r}"
    # 反过来：活文档不在豁免里（`docs/` 下带编号的那批必须继续被查）
    for live in ("docs/01-立项与核心设计.md", "docs/16-待办清单.md", "README.md"):
        assert checker.historical_reason(live) is None, f"{live} 不该被当成历史材料"


def test_a_dangling_reference_in_a_live_doc_still_bites(tmp_path):
    """活文档里的悬空引用**仍然**要被抓到（豁免只对历史材料生效）。"""
    import subprocess
    import sys

    # **名字必须拼出来，不能写字面量**：检查器扫描 `tests/`，它会把自己这份
    # 金丝雀声明当成一条真的悬空引用（`test_the_checker_actually_bites` 的注释里
    # 记着同一个坑，我在这里又踩了一次）。所以路径由片段拼出。
    token = "src/sentidb/" + "nosuchfile" + "_livecanary" + ".py"
    canary = ROOT / "docs" / f"_live_canary_{__import__('os').getpid()}.md"
    canary.write_text("见 `" + token + "`。\n", encoding="utf-8")
    try:
        proc = subprocess.run([sys.executable, str(CHECKER)],
                              capture_output=True, text=True, cwd=ROOT)
        assert proc.returncode != 0, (
            "活文档里的悬空引用没被抓到——历史材料的豁免漏到了活文档上\n" + proc.stdout)
        assert "nosuchfile_livecanary" in proc.stdout, proc.stdout
    finally:
        canary.unlink(missing_ok=True)

# ================================================================ 棘轮的账本

def test_baseline_files_all_exist_and_total_adds_up():
    """**基线里的每个文件都必须真实存在，且 `total` 等于 `files` 之和。**

    ## 为什么这条要紧

    棘轮（只许降不许升）的全部安全性，都建立在"基线记的是哪些文件、各多少处"之上。
    这张表一旦**对不上现实**，它就悄悄退化成一张废纸：

    - 文件**改名或删掉**之后，它那一行还在 ⇒ 表里永远有一条不会被任何人核对的账，
      而基线总数因为它是"合法存量"而一直放行 —— **死行占着额度**；
    - `total` 手改过（比如为了让自己那次 PR 变绿，只把 `total` 调大）⇒ 判据 ③
      （总数兜底）形同虚设，而逐文件的判据 ①② 还在，于是**表内自相矛盾却全绿**。

    所以核三件事：**文件在、条数正直、总数自洽**。

    ## 基线整个不存在是**允许**的

    `load_baseline()` 把"文件不存在"当成空基线（也就是任何悬空都算失败）。
    所以删掉这份基线不是绕过检查，而是**回到最严的判据** —— 它正是
    `docs/16-待办清单.md` 那条"把历史叙述收干净"的终点。终点不该被自己的测试判红。
    """
    if not BASELINE.is_file():
        return                      # 空基线 == 最严判据，没有表要核（见 docstring 末节）

    import json

    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    files = data["files"]

    missing = sorted(rel for rel in files if not (ROOT / rel).is_file())
    assert not missing, (
        "基线里的这些文件已经不存在了（改名/删除？）——"
        "留着它们等于给一个没人能核的行永久留额度，删掉或改成新名字：\n  "
        + "\n  ".join(missing))
    for rel in files:
        assert not rel.endswith("/"), f"基线按**文件**计数，不收目录：{rel}"

    assert data["total"] == sum(files.values()), (
        f"基线自己的 total={data['total']} 与 files 相加 {sum(files.values())} 不一致。"
        f"别手改——跑 `python scripts/check_doc_references.py --write-baseline` 重生成")

    zero = sorted(rel for rel, n in files.items() if n <= 0)
    assert not zero, (
        "基线只该记 > 0 的文件；降到 0 的要从表里删掉（否则表只会越来越长）：\n  "
        + "\n  ".join(zero))

    assert len(data.get("_reason", "").strip()) >= 40, (
        "基线必须写明**为什么这些悬空可以留着**，否则下一个人只会把它当成"
        f"「把报错的地方都记进来的清单」：{data.get('_reason')!r}")



def test_results_artifacts_are_runtime_not_historical_debt():
    """`.results/` 是库内运行时制品，不是待清理的历史源码路径。"""
    checker = _checker_module()
    assert checker.is_runtime(".results/evt-E-001.jsonl")
    assert checker.is_runtime(".results/generated-manifest.json")
    assert not checker.is_runtime("docs/results/evt-E-001.jsonl")
