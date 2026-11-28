"""多进程并行的差分判据：**并行只是加速，输出必须与串行逐字节相同**。

## 为什么必须在子进程里测

`parallel.enabled()` 在 pytest 里**一律返回假**（理由见 `sentidb/parallel.py` 的模块
docstring：spawn 的子进程会重新 import 模块，看不见 monkeypatch ⇒ 并行路径会用"没被改过
的实现"算出一份"看起来一样"的输出，把"改坏了"掩盖成绿的）。所以本文件**不用 pytest 的
进程**去跑并行路径：它起子进程，并**显式清掉** pytest 的环境变量，让那条路真的被打开。

## 三层

1. **等价性**：`mm-verify` / `mm-stats` 在"强制串行"与"并行"两种环境下 stdout **逐字节相同**；
2. **开关真的生效**：`SENTIDB_PARALLEL_WORKERS=1` ⇒ 不会开池（结果仍相同）；
3. **单元**：`enabled()` 在 pytest 里为假、`worker_count()` 的归一规则。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from sentidb import parallel

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "_scratch/zone500bge/mm"
APP = ROOT / "_scratch/zone500bge/app.db"


def _clean_env(**extra) -> dict:
    """去掉会强制串行/命中缓存的环境变量，其余原样继承。"""
    env = {key: value for key, value in os.environ.items()
           if key not in {parallel.PYTEST_ENV, parallel.DISABLE_ENV,
                          "SENTIDB_NO_DERIVED_CACHE", "SENTIDB_NO_FASTJSON"}}
    env["PYTHONPATH"] = str(ROOT / "src")
    env.update(extra)
    return env


def _run(argv: list[str], env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "sentidb.cli", *argv,
                           "--store", str(STORE), "--app-db", str(APP)],
                          cwd=ROOT, capture_output=True, text=True, env=env)


@pytest.mark.skipif(not STORE.is_dir(), reason="没有 _scratch/zone500bge/mm 就跳过（本机夹具）")
@pytest.mark.parametrize("case", [
    ("mm-verify", []),
    ("mm-stats", []),
    ("mm-stats", ["--json"]),
], ids=["verify", "stats", "stats-json"])
def test_parallel_and_serial_print_the_same_bytes(case):
    """强制串行 vs 并行：stdout、stderr、退出码三者相同。"""
    command, extra = case
    parallel_run = _run([command, *extra], _clean_env())
    serial_run = _run([command, *extra], _clean_env(**{parallel.DISABLE_ENV: "1"}))
    assert parallel_run.returncode == serial_run.returncode == 0, (
        parallel_run.stderr, serial_run.stderr)
    assert parallel_run.stdout == serial_run.stdout, f"{command} {extra} 并行与串行输出不同"
    assert parallel_run.stderr == serial_run.stderr


@pytest.mark.skipif(not STORE.is_dir(), reason="没有 _scratch/zone500bge/mm 就跳过（本机夹具）")
def test_one_worker_falls_back_and_still_agrees():
    """只有 1 个进程可用 ⇒ 不开池（退回串行），结果与真串行相同。"""
    one = _run(["mm-verify"], _clean_env(**{parallel.WORKERS_ENV: "1"}))
    serial = _run(["mm-verify"], _clean_env(**{parallel.DISABLE_ENV: "1"}))
    assert one.returncode == serial.returncode == 0, (one.stderr, serial.stderr)
    assert one.stdout == serial.stdout


def test_the_switch_is_off_inside_pytest():
    """pytest 里必须**永远**串行（否则 monkeypatch 会被子进程绕过）。"""
    assert parallel.enabled() is False
    assert parallel.reader_args(object()) is None       # 桩对象没有 _parallel_reader_args


def test_worker_count_normalizes_instead_of_raising(monkeypatch):
    """`worker_count` 是调参口：非法值逐个归一，不抛。"""
    monkeypatch.delenv(parallel.WORKERS_ENV, raising=False)
    assert parallel.worker_count() == min(parallel.DEFAULT_WORKER_CAP,
                                          max(1, os.cpu_count() or 1))
    assert parallel.worker_count(2) == 2
    assert parallel.worker_count(99) == max(1, os.cpu_count() or 1)   # 不超过 CPU 数
    assert parallel.worker_count(0) == 1                              # 非正数归一到 1
    monkeypatch.setenv(parallel.WORKERS_ENV, "not-a-number")
    assert 1 <= parallel.worker_count() <= max(1, os.cpu_count() or 1)
