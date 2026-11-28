"""`fastjson` 的差分判据：**快路与标准库必须逐条等价**。

## 为什么这条判据必须存在

`fastjson.loads` 在装了 `msgspec` 时会走另一套实现，而 `msgspec` 与标准库有几处已知差别
（报错原文、`NaN`/`Infinity` 直接拒、非 UTF-8 字节、嵌套深度）。`src/sentidb/fastjson.py`
用"出异常就退回标准库再解一次"把差别兜住了 —— 但**兜没兜住必须有判据**。

## 三层，各考一件事

1. **成功的解码**：`msgspec` 与标准库给出的对象必须**相等**（包括大整数这种"orjson 会
   静默转浮点"的形状）。这一层直接锻在解码器本体上——因为 pytest 里 `loads()` 会主动
   退回标准库（怕 monkeypatch 被两套实现掩盖），锻在 `loads()` 上会退化成"标准库跟自己比"。
2. **失败的解码**：`loads()` 必须抛出**与标准库逐字相同**的异常（类型名 + 原文）——
   本仓库多处把异常原文拼进给用户看的话（"第 N 行不是合法 JSON：…"）。这一层只能在
   **子进程**里验：`SENTIDB_NO_FASTJSON` 是导入时读一次的（逐次查表要 +5 μs/行）。
3. **整条命令**：同一份库、开快路与关快路，`mm-info` 的 stdout 必须逐字节相同。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sentidb import fastjson

ROOT = Path(__file__).resolve().parents[1]

#: 两种实现**都能解**的输入：比"解出来的对象是否相等"。
GOOD_CASES = [
    (b'{"a": 1, "b": [true, null, 1.5]}', "普通对象"),
    (b'{"src_id": 12345, "kind": "answer"}', "行段载荷形状"),
    ('{"t": "\u5730\u9707"}'.encode("utf-8"), "非 ASCII"),
    (b'{"big": 12345678901234567890123}', "超过 64 位的整数（排除 orjson 的正是这一格）"),
    (b'{"big": -12345678901234567890123}', "负的大整数"),
    (b'[]', "空数组"),
    (b'null', "裸 null"),
    ('"\u5730\u9707"'.encode("utf-8"), "裸字符串"),
    (b'{"a": 1, "a": 2}', "重复键（后者赢）"),
    (b'{"deep": ' + b'[' * 40 + b']' * 40 + b'}', "40 层嵌套"),
]

#: 两种实现**行为不同**的输入：`loads()` 必须在子进程里给出标准库那一种行为
#: （值或异常原文逐字相同）。这就是"兜底"那段的判据。
TRICKY_CASES = [
    (b'{"x": NaN}', "NaN（msgspec 拒、标准库收）"),
    (b'{"x": Infinity}', "Infinity（同上）"),
    (b'\xff\xfe{"a": 1}', "非 UTF-8 字节（两边都拒，原文不同）"),
    (b'{"a": 1', "截断的 JSON（两边都拒，原文不同）"),
    (b'', "空字节"),
]


def _outcome(loader, raw):
    """一次解码的结局：`("ok", 值)` 或 `("raise", 异常类型名, 原文)`。"""
    try:
        return ("ok", loader(raw))
    except Exception as exc:                     # noqa: BLE001 - 对拍要比异常本身
        return ("raise", type(exc).__name__, str(exc))


@pytest.mark.skipif(not fastjson.AVAILABLE, reason="这台机器没装 msgspec：快路不存在")
@pytest.mark.parametrize("raw, why", GOOD_CASES, ids=[why for _raw, why in GOOD_CASES])
def test_the_fast_decoder_decodes_exactly_like_the_standard_library(raw, why):
    """成功路径：两套实现解出来的对象**相等**。"""
    want = _outcome(json.loads, raw)
    got = _outcome(fastjson._decode, raw)
    assert got == want, f"{why}：快路 {got!r} ≠ 标准库 {want!r}"


def test_the_fallback_gives_the_standard_library_outcome_in_a_subprocess():
    """兜底路径：**在 pytest 之外**（子进程）`loads()` 的结局与标准库逐字相同。

    为什么必须在子进程里：`loads()` 在 pytest 里主动退回标准库，就地测等于恒真。
    """
    if not fastjson.AVAILABLE:
        pytest.skip("这台机器没装 msgspec：没有快路可退")
    payloads = [raw for raw, _why in TRICKY_CASES]
    script = (
        "import json, sys\n"
        "sys.path.insert(0, r'%s')\n"
        "from sentidb import fastjson\n"
        "rows = []\n"
        "for raw in %r:\n"
        "    got = []\n"
        "    for loader in (fastjson.loads, json.loads):\n"
        "        try:\n"
        "            got.append(('ok', loader(raw)))\n"
        "        except Exception as exc:\n"
        "            got.append(('raise', type(exc).__name__, str(exc)))\n"
        "    rows.append(got)\n"
        "print(json.dumps(rows, ensure_ascii=False))\n" % (ROOT / "src", payloads)
    )
    env = {key: value for key, value in os.environ.items()
           if key != fastjson.DISABLE_ENV}
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT,
                          capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    rows = json.loads(done.stdout)
    assert len(rows) == len(TRICKY_CASES)
    for (raw, why), got in zip(TRICKY_CASES, rows):
        assert got[0] == got[1], f"{why}：loads() {got[0]!r} ≠ 标准库 {got[1]!r}（输入 {raw!r}）"


def test_the_stats_reading_says_what_is_on():
    """排障读数自洽（三格都在，"当前在 pytest 里"这一格必须为真）。"""
    reading = fastjson.stats()
    assert set(reading) == {"available", "disabled_by_env", "in_pytest"}
    assert reading["in_pytest"] is True
    assert reading["available"] == fastjson.AVAILABLE


def test_the_env_switch_is_read_at_import_time():
    """`SENTIDB_NO_FASTJSON` 在**导入时**读一次：子进程里设上它，快路必须是关的。"""
    code = ("import json, sys; sys.path.insert(0, r'%s'); "
            "from sentidb import fastjson; print(json.dumps(fastjson.stats()))" % (ROOT / "src"))
    env = {k: v for k, v in os.environ.items() if k != fastjson.DISABLE_ENV}
    off = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                         text=True, env=dict(env, SENTIDB_NO_FASTJSON="1"))
    on = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                        text=True, env=env)
    assert off.returncode == on.returncode == 0, (off.stderr, on.stderr)
    assert json.loads(off.stdout)["disabled_by_env"] is True
    assert json.loads(on.stdout)["disabled_by_env"] is False
    assert json.loads(on.stdout)["in_pytest"] is False     # 子进程里没有 pytest


def test_a_command_prints_the_same_bytes_with_and_without_the_fast_path():
    """整条命令的差分：`mm-info` 在"开快路 / 关快路"两种环境下 stdout 逐字节相同。"""
    store = ROOT / "_scratch/zone500bge/mm"
    if not store.is_dir():
        pytest.skip("没有 _scratch/zone500bge/mm 就跳过（本机夹具，不在版本库里）")
    env = {key: value for key, value in os.environ.items()
           if key != fastjson.DISABLE_ENV}
    env["PYTHONPATH"] = str(ROOT / "src")
    argv = [sys.executable, "-m", "sentidb.cli", "mm-info",
            "--store", str(store), "--app-db", str(ROOT / "_scratch/zone500bge/app.db")]
    fast = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, env=env)
    slow = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True,
                          env=dict(env, SENTIDB_NO_FASTJSON="1"))
    assert fast.returncode == slow.returncode == 0, (fast.stderr, slow.stderr)
    assert fast.stdout == slow.stdout, "开快路与关快路打出来的字节不一样"
