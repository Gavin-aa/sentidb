"""README 里那些 `mm-*` 示例命令**必须真的能跑**。

## 为什么不是"再加一行 CI 跑 `check_readme_examples.py`"

那个脚本（已随旧命令线一起删除）**依赖 `data/quickstart`**（`git ls-files data/` = 0），所以：

1. **在干净克隆上它跑不起来** —— 于是它从来没进过 CI（`.github/workflows/tests.yml`
   只跑 `pytest`），而"有检查脚本"这件事本身就成了假安心；
2. **它只覆盖线 2 / 线 3 两节**（脚本 docstring 自认），`mm-*` 那几节一条都不管。

⇒ 所以本文件换一条路：**直接从 `README.md` 里把命令抽出来跑**，而且用
`scripts/make_mm_demo.py --bootstrap` 现造一个自足的夹具（临时目录，不依赖 `data/`）。
这样它既能进 CI，也**天然不会与 README 漂移** —— 因为它跑的就是 README 那一行原文。

## 实测漂移（本判据存在的原因）

`2026-11-04` 的审计在一个**全新 `git clone`** 上照抄 README 实测：

- README:1119 / README:1382 两处写着「下面四条命令**逐条实跑过**，输出是原样转录」，
  而那 7 条命令**全部 rc=3**（`app.db 不存在`）—— plan-2 给 19 条 `mm-*` 加了登录门，
  README 全篇又 0 次提到 `mm-account` / `mm-login` / `--app-db`；
- 三条 `mm-query` 示例用 bash 式 `\\"` 却放在 ```powershell 围栏里 ⇒ PowerShell 下
  **rc=1**（`第 22 个字符 '\\' 不认识`），换单引号后 rc=0 且输出与 README 逐字相同。

两处都不是"谁写错了"，而是**没有任何测试去跑文档里那条命令**。
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
README = REPO / "README.md"

#: 这些命令**不在这里跑**，各自有理由（见下）。
SKIP_REASONS = {
    "--embedding bge": "要 `sentence-transformers` 与 HF 权重（CI 刻意不装）",
    "build/mm_real/mm": "要 `data/crawl/` 造出来的真库（不在 git 里）",
    # `mm-ui` **是前台服务**：它起一个 `http.server` 然后阻塞到 `Ctrl+C`。照抄这一行去跑，
    # 子进程永远不会自己退 ⇒ 这条用例只能等 `subprocess.run(timeout=…)` 把它掐掉，
    # 报出来的还是 `TimeoutExpired`（一句与被测文档毫无关系的错）。
    # 2026-11-18 实测撞到过：一个子代理的 `pytest` 卡在它上面四分多钟。
    "mm-ui --store": "它是个前台服务（Ctrl+C 停），照抄会一直阻塞；起服务的验证走 tests/test_ui.py",
}

#: 这些命令在 README 里是**故意演示拒绝**的（输出块就是那句错误、退出码 1）。
#: 不放进 `SKIP_REASONS`：拒绝本身也是契约，要**继续验**它真的还拒、且没有 traceback。
EXPECTED_REFUSALS = {
    "is_org = 0": "README:1423-1435 明确在演示「写了不支持的条件会当场说清为什么」",
}


def _readme_mm_commands() -> list[str]:
    """README 里所有 `python -m sentidb.cli mm-…` 的命令行（去掉行首缩进）。"""
    out = []
    for line in README.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if re.match(r"^python -m sentidb\.cli mm-", stripped):
            out.append(stripped)
    return out


@pytest.fixture(scope="module")
def bootstrapped(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """一个**自足**的夹具：现造小库 + 管理员 + 登录（不碰 `data/`）。"""
    root = tmp_path_factory.mktemp("readme_mm")
    demo = root / "mm"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    env.pop("SENTIDB_PASSWORD", None)
    made = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "make_mm_demo.py"), str(demo), "--bootstrap"],
        cwd=str(REPO), capture_output=True, text=True, env=env, timeout=300)
    assert made.returncode == 0, made.stdout + made.stderr
    return root


def test_readme_has_mm_commands_to_check() -> None:
    """先钉住"README 里确实有 mm 命令"——否则下面的参数化会静默变成零条。"""
    commands = _readme_mm_commands()
    assert len(commands) >= 6, f"只抽到 {len(commands)} 条 mm 命令：{commands}"
    # 每条都必须带 `--app-db`：不带就必然 rc=3（这是审计实测的那一处漂移）
    missing = [cmd for cmd in commands if "--app-db" not in cmd]
    assert not missing, f"这些命令没带 --app-db，在干净环境里跑不起来：{missing}"


@pytest.mark.parametrize("command", _readme_mm_commands())
def test_every_readme_mm_command_runs(command: str, bootstrapped: Path) -> None:
    """**照抄 README 那一行原文**跑一遍，必须 rc=0。

    夹具路径替换只做两件事：`data/mm_demo` → 临时库、`data/app.db` → 临时 app.db。
    其余一个字符都不改 —— 包括引号形式，因为**引号正是曾经错的那一处**
    （bash 的 `\\"` 在 PowerShell 里 rc=1）。
    """
    for needle, reason in SKIP_REASONS.items():
        if needle in command:
            pytest.skip(reason)

    demo = bootstrapped / "mm"
    app_db = bootstrapped / "app.db"
    argv = shlex.split(command)
    assert argv[:3] == ["python", "-m", "sentidb.cli"], argv
    argv = [str(demo) if part == "data/mm_demo" else part for part in argv]
    argv = [str(app_db) if part == "data/app.db" else part for part in argv]

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    ran = subprocess.run([sys.executable, *argv[1:]], cwd=str(REPO),
                         capture_output=True, text=True, env=env, timeout=300)

    refusal = next((why for needle, why in EXPECTED_REFUSALS.items() if needle in command), None)
    if refusal is not None:
        # 这一段在 README 里演示的就是"拒绝"：要**继续拒绝**，且**不许吐 traceback**。
        assert ran.returncode == 1, (
            f"这条命令在 README 里是【故意演示拒绝】的（{refusal}），现在却退了 "
            f"{ran.returncode}：\n  {command}\n{ran.stdout}{ran.stderr}")
        assert "错误：" in (ran.stdout + ran.stderr), ran.stdout + ran.stderr
        assert "Traceback" not in (ran.stdout + ran.stderr), ran.stdout + ran.stderr
        return

    assert ran.returncode == 0, (
        f"README 里这条命令跑不起来（rc={ran.returncode}）：\n  {command}\n"
        f"{ran.stdout}{ran.stderr}")
    assert ran.stdout.strip(), f"这条命令没有任何输出：{command}"
