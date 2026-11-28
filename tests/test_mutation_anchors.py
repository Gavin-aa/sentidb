"""守卫：**每个变异脚本的锚点都必须是新的**（`--check` 必须退 0）。

## 为什么要有这一条

变异测量的可信度**全押在锚点上**：锚点是**源码文本的快照**，源码一改它就可能失效，
而**失效是静默的** —— 在 `--check` 会失败之前，它只打印一行 `BAD`，
**没有任何东西会因此变红** ✗。

2026-10-01 实测：**34 / 651** 条锚点已经过期（5.2%），其中 `mutation_task7_join.py`
那 12 条对应的是**已被取代的旧实现** —— 也就是说报告里那些"N 杀 / N"的读数
**当时已经不能照原样复跑**，而四查（全量/悬挂引用/变异残留/工作树）**一条都查不出来** ✗。

这条用例把"锚点过期"从"打印一行"变成"**CI 红**"——与 `test_reports.py`
（报告里的数字必须与源码逐字一致）是同一类守卫。

## 口径

* 只跑 `--check`：**不动任何字节**、不发网络、不跑用例（秒级）；
* 退出码**非 0 就是失败**，失败信息里带上脚本名与它的输出（哪几条过期一目了然）；
* 下面 `NO_CHECK_YET` 里的脚本**还没有 `--check`**，暂时跳过 ——
  **这是一份会缩短的名单**：补上之后就从这里删掉。
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = sorted((ROOT / "scripts").glob("mutation_*.py"))

#: **空名单**：42 个变异脚本现在**全部**支持 `--check`。
#: 最后两个（`mutation_task13.py` / `mutation_task15.py`）是 2026-10-01 补上的，
#: 而且**插在 `main()` 的第一行**——它们原来的 `main()` 一上来就是脏树闸门，
#: 照抄别处的位置会让 `--check` **被闸门挡住**（闸门确实非零退出，但那样 `--check` 根本没检查）。
NO_CHECK_YET: set[str] = set()


#: 变异脚本的**准确数量**（R5：原来只断 `>= 30`，删掉/漏掉一个脚本会**静默**通过）。
#: 加一个脚本就要把这里 +1——这不是"数字会过期"，而是**让人回来看一眼**的检查点：
#: 一份"证据脚本"从盘上消失与"锚点过期"是同一类事故（报告里的读数不可再复跑）。
#: 2026-11-02：T-h 新增 `mutation_line6_corpus.py`（42 → 43）。
#: 2026-11-03：T-i 新增 `mutation_line6_quota.py`（43 → 44）。
#: 2026-11-04：子项目 0 新增 `mutation_admin_read.py`（44 → 45；管理只读表面 24 条锚点）。
#: 2026-11-05：子项目 0.5 新增 `mutation_three_models_export.py`（45 → 46；两条新命令
#: 19 条锚点：`mm-vector` 8 条 + `mm-graph` 11 条）。
#: 2026-11-05：子项目 1 新增 `mutation_web_console.py`（46 → 47；Web 控制台 **31 条真变异** +
#: 1 条反向 canary = 32 条，全部锚在 `src/sentidb/web_mm.py`）。
#: 2026-11-05：子项目 1.5 新增 `mutation_engine_export.py`（47 → 48；三条新命令
#: **25 条真变异** + 1 条反向 canary = 26 条，全部锚在 `src/sentidb/cli.py`：
#: `mm-snapshot` 10 条 + `mm-stats` 8 条 + `mm-config` 7 条）。
#: 2026-11-05：子项目 1.6 新增 `mutation_line6_projection.py`（48 → 49；平台单实体响应 →
#: 行投影的 **10 条真变异** + 1 条反向 canary = 11 条，全部锚在
#: `src/sentidb/relational/loader.py` 的 `project_*` / `project_payload` / 字段清单上）。
#: 2026-11-05：子项目 2 新增 `mutation_status_version.py`（49 → 50；未知平台字段的
#: "忽略但点名" **4 条**（MA01–MA04）+ `mm-status` **5 条**（MS01–MS05）+
#: `mm-version` **3 条**（MV01–MV03）+ 1 条反向 canary = **13 条**，锚在
#: `loader.py` 的 `project_payload` 与 `cli.py` 的两个新 handler 上）。
#: 2026-11-07：迁移那七条命令新增 `mutation_mmcmd.py`（50 → 51；**17 条真变异** + 1 条
#: 反向 canary = 18 条，锚在 `src/sentidb/mmcmd/` 的六个模块上：`mm-verify` 3 条（V-2 /
#: V-4 / V-5）+ `mm-rebuild` 3 条（R-1 / R-4 / R-5）+ `mm-import` 3 条（I-3 / I-4 / I-6）+
#: `mm-compact` 2 条（C-1 / C-3）+ `mm-events`/`mm-timeline` 3 条（E-1 / E-2 / E-6）+
#: `mm-explain` 3 条（X-1 / X-2 / X-5））。
#: ⚠️ **口径**：51 = **50 个真变异脚本 + 1 个 helper（`mutation_anchors.py`）**；
#: helper 也被参数化跑 `--check`（它对 `--check` 打印 OK 并退 0），所以它算在"被检查的
#: `mutation_*.py`"里，但**不算一个变异脚本**（`python scripts/mutation_anchors.py`
#: 自己报的是"47 个变异脚本"）。DECISIONS 的 D-60 用的是同一个口径。
MUTATION_SCRIPT_COUNT = 39   # 2026-11-19：C 批删旧线，12 个锚在已删模块（db / 老存储层 /
                             # graph.traverse）上的变异脚本随模块一起删除（51 → 39）。
                             # 此前 52 那个数已经过期（A 批删 web 控制台时少了一个）。
                             # （研究面四条命令各一条真变异 + 一条反向 canary）


def test_there_are_mutation_scripts_to_check() -> None:
    """先钉住"确实扫到了东西"——否则下面那条会在空集合上恒真。"""
    assert len(SCRIPTS) == MUTATION_SCRIPT_COUNT, (
        f"扫到 {len(SCRIPTS)} 个变异脚本，而这里钉的是 {MUTATION_SCRIPT_COUNT}"
        "（新增/删除脚本要同步这个数：它会挡住'少了脚本但没人发现'）")
    # 名单为空时也要钉住"确实没有漏网的"——否则这条守卫会在空集合上恒真
    assert not NO_CHECK_YET, f"名单里还有没补 --check 的：{sorted(NO_CHECK_YET)}"


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_every_anchor_is_still_fresh(script: Path) -> None:
    """这个脚本的**每一条锚点**都还在（恰好出现一次，且变异真的改了东西）。"""
    if script.name in NO_CHECK_YET:
        pytest.skip(f"{script.name} 还没有 --check（名单会缩短，见模块 docstring）")
    done = subprocess.run([sys.executable, str(script), "--check"],
                          cwd=ROOT, capture_output=True, text=True)
    if done.returncode == 0:
        return
    stale = [ln.strip() for ln in (done.stdout + done.stderr).splitlines()
             if ln.strip().startswith("BAD")]
    pytest.fail(
        f"{script.name} 的 --check 退出码 {done.returncode}（该是 0）。\n"
        f"过期/有问题的锚点：\n  " + "\n  ".join(stale or ["（它没打印 BAD —— 看下面的原始输出）"]) +
        f"\n\n原始输出（尾部）：\n{(done.stdout + done.stderr)[-1200:]}"
    )


# ---------------------------------------------------------------- R12：闸门自己的判据


def _load_clean_tree_problem():
    """按路径 import `scripts/mutation_anchors.py` 里的闸门（不把 `scripts/` 塞进 sys.path）。"""
    path = ROOT / "scripts" / "mutation_anchors.py"
    spec = importlib.util.spec_from_file_location("_mutation_anchors_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.clean_tree_problem


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """在临时仓库里跑 git（固定身份，不依赖用户全局配置；**不联网**）。"""
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env)


def _git_runner(repo: Path):
    def run(command):
        return subprocess.run(command, cwd=repo, capture_output=True, text=True)
    return run


def test_clean_tree_problem_tells_four_states_apart(tmp_path: Path) -> None:
    """**R12：闸门自己的四态判据**（原来它一条用例都没有，回归会静默）。

    1. **clean**（`git init` + commit）⇒ `None`；
    2. **dirty**（改一个已跟踪文件）⇒ 文案含"未提交" + 文件名；`phase="after"` 说"还原失败"；
    3. **no-git**（纯目录）⇒ 含"不是可判定的 git 仓库"，且**不含**"树脏"/"未提交"
       （旧实现"只看 `git diff` 退出码"在这里会退 129/1 ⇒ 报"树脏" ⇒ 本态红）；
    4. **no-commit**（`init` + `add` 未 commit ⇒ HEAD 不存在）⇒ 含"读不出"，且**不含**
       "树脏"/"未提交"；
    5. **没有 git**（`subprocess` 抛 `FileNotFoundError`）⇒ 专门的"没有 git"文案，仍不含
       "树脏"/"未提交"（R14：这句以前是**不可达**的 overclaim，现在真的接住了）。
    """
    clean_tree_problem = _load_clean_tree_problem()

    # 1) clean
    clean_repo = tmp_path / "clean"
    clean_repo.mkdir()
    assert _git(clean_repo, "init", "-q").returncode == 0
    (clean_repo / "f.txt").write_text("a\n", encoding="utf-8")
    assert _git(clean_repo, "add", "f.txt").returncode == 0
    assert _git(clean_repo, "commit", "-qm", "x").returncode == 0
    assert clean_tree_problem(_git_runner(clean_repo), ["f.txt"], phase="before") is None

    # 2) dirty
    (clean_repo / "f.txt").write_text("b\n", encoding="utf-8")
    dirty = clean_tree_problem(_git_runner(clean_repo), ["f.txt"], phase="before")
    assert dirty is not None
    assert "未提交" in dirty and "f.txt" in dirty, dirty
    after = clean_tree_problem(_git_runner(clean_repo), ["f.txt"], phase="after")
    assert after is not None and "还原失败" in after, after

    # 3) no-git（纯目录）
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "f.txt").write_text("a\n", encoding="utf-8")
    no_git = clean_tree_problem(_git_runner(plain), ["f.txt"], phase="before")
    assert no_git is not None
    assert "不是可判定的 git 仓库" in no_git, no_git
    assert "树脏" not in no_git and "未提交" not in no_git, no_git

    # 4) no-commit（HEAD 不存在）
    no_commit = tmp_path / "no_commit"
    no_commit.mkdir()
    assert _git(no_commit, "init", "-q").returncode == 0
    (no_commit / "f.txt").write_text("a\n", encoding="utf-8")
    unreadable = clean_tree_problem(_git_runner(no_commit), ["f.txt"], phase="before")
    assert unreadable is not None
    assert "读不出" in unreadable, unreadable
    assert "树脏" not in unreadable and "未提交" not in unreadable, unreadable

    # 5) 环境里没有 git（subprocess 抛 FileNotFoundError）
    def no_git_binary(command):
        raise FileNotFoundError("git")

    missing = clean_tree_problem(no_git_binary, ["f.txt"], phase="before")
    assert missing is not None
    assert "没有 git" in missing, missing
    assert "树脏" not in missing and "未提交" not in missing, missing
