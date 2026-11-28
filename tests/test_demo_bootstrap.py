"""`scripts/make_mm_demo.py` 打印的"接下来"命令**必须真的能跑**。

## 为什么这个文件存在

本仓反复栽在同一件事上：**文档与脚本里的示例命令从来没有任何判据看着**。

- README 两处写着「下面四条命令**逐条实跑过**，输出是原样转录」（`README.md:1119`、
  `README.md:1382`），而 plan-2 给 19 条 `mm-*` 加上了登录门（`_require_mm_login`）之后，
  那 7 条命令**全部 rc=3**（`app.db 不存在`），README 全篇又 0 次提到 `mm-account` /
  `mm-login` / `--app-db`。
- 同一件事发生在 `make_mm_demo.py`：它打印的下一条 `mm-hybrid` 命令**不带 `--app-db`**，
  于是"建完库就能跑"这句话在 plan-2 之后就不成立了。

两处都不是谁写错了，而是**没有任何测试去跑"文档里那条命令"**。这个文件补的就是那一道。

## 判据的判据

第 2 条（`test_without_bootstrap_nothing_is_created_for_you`）是给第 1 条兜底的：
如果 `--bootstrap` 变成"永远建 app.db"，第 1 条会更容易绿，而"不打扰用户"这条契约
就悄悄没了。所以**必须同时钉住"不给开关就什么都不做"**。
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "make_mm_demo.py"


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    env.pop("SENTIDB_PASSWORD", None)          # 别让外面的口令影响"用演示口令"那条路
    return subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                          env=env, timeout=180)


def _printed_commands(stdout: str) -> list[str]:
    """脚本打印的、以 `python -m sentidb.cli` 开头的命令行（去掉行首缩进）。"""
    return [line.strip() for line in stdout.splitlines()
            if line.strip().startswith("python -m sentidb.cli")]


@pytest.fixture()
def demo_dir(tmp_path: Path) -> Path:
    return tmp_path / "mm"


def test_the_bootstrap_command_it_prints_actually_runs(demo_dir: Path) -> None:
    """`--bootstrap` 之后，**脚本自己打印的那条命令**必须 rc=0 并给出真读数。

    这条不是"命令能不能跑"的泛泛检查：它跑的是**脚本输出里那一行原文**
    （`shlex.split` 之后按同一份 argv 执行），所以打印与可执行不会各说各话。
    """
    made = _run([sys.executable, str(SCRIPT), str(demo_dir), "--bootstrap"], cwd=REPO)
    assert made.returncode == 0, made.stdout + made.stderr

    commands = _printed_commands(made.stdout)
    assert len(commands) == 1, f"应当只打印一条可执行命令，实际 {commands!r}\n{made.stdout}"

    argv = shlex.split(commands[0])
    assert argv[:3] == ["python", "-m", "sentidb.cli"], argv
    ran = _run([sys.executable, *argv[1:]], cwd=REPO)
    assert ran.returncode == 0, (
        f"脚本打印的命令跑不起来（rc={ran.returncode}）：{commands[0]}\n{ran.stdout}{ran.stderr}")
    assert "计划：" in ran.stdout, ran.stdout


def test_without_bootstrap_nothing_is_created_for_you(demo_dir: Path) -> None:
    """不给 `--bootstrap` ⇒ 行为**一个字不变**：不建 `app.db`、不写 session。

    同时钉住另一半：它仍然要把**三道门**打印出来（而不是像以前那样只打一条跑不起来的
    命令）—— 那是"说清下一步"，与"替用户做"是两件事。
    """
    app_db = demo_dir.parent / "app.db"
    made = _run([sys.executable, str(SCRIPT), str(demo_dir)], cwd=REPO)
    assert made.returncode == 0, made.stdout + made.stderr

    assert not app_db.exists(), "没给 --bootstrap 却建了 app.db"
    assert not (demo_dir.parent / ".sentidb").exists(), "没给 --bootstrap 却写了 session"

    printed = "\n".join(_printed_commands(made.stdout))
    assert "mm-account" in printed, made.stdout
    assert "mm-login" in printed, made.stdout
    assert "--app-db" in printed, made.stdout
