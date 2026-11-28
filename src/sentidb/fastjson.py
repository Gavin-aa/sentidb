"""JSON 解码的唯一入口：装了 `msgspec` 就用它，没装就退回标准库。

## 为什么值得单独一层

行段载荷是**逐行**解的：大库 210,106 行、`answer.rows` 单行 9 KB。标准库 `json.loads`
是纯 C 但仍有可观的对象构建开销；`msgspec.json.decode` 实测快 1.6–1.8 倍，而且**直接吃
`bytes`**——省掉调用点那次 `.decode("utf-8")`（21 万次解码，每次都要建一个新 str）。
`docs/19` 记着：`mm-profile` / `mm-verify` 冷跑里有一半 CPU 时间在解 JSON。

## 为什么是 `msgspec`，**不是** `orjson`（这条是实测换来的）

`orjson` 更快，但它有一处**不能用**的语义差别：**超过 64 位的整数不报错，静默转成浮点**。

| 输入 | 标准库 / `msgspec` | `orjson` |
|---|---|---|
| `{"big": 12345678901234567890123}` | `12345678901234567890123` | `1.2345678901234568e+22` |

这个库里"静默给错数"是**最坏的失败模式**。也试过"先扫一遍有没有 19 位以上连续数字，
有就不交给 orjson"：守住这条要多花 **0.2 s/命令**（扫 158 MB），比省下来的还多，实测
反而变成 **+13.6% 的倒退**。`msgspec` 精确保留大整数，那条门于是不需要了。

## 它和标准库的差别必须被兜住

`msgspec` 与标准库不同的地方：报错原文不同、`NaN` / `Infinity` 直接拒（标准库收）、
非 UTF-8 字节与过深嵌套也拒。所以规矩是：**先 `msgspec`，出任何异常就退回标准库再解一次**。
能解出来就用标准库的结果（慢一点，但正确）；解不出来就把**标准库**那个异常抛出去——
于是所有报错文案、所有"标准库能收、msgspec 不收"的输入，行为与没有这层时**逐字相同**。

## 三个开关与它们的代价（实测：为什么不能逐次查环境变量）

`os.environ` 在 Windows 上一次 `in` 判定约 **2.5 μs**；这个函数一次跑要调 21 万次，
两次判定就是 **+5 μs/行**（实测 18.3 → 23.7 μs/行，白扔掉一半收益）。所以：

* `SENTIDB_NO_FASTJSON` **在导入时读一次**（它是排障开关：要关就在启动进程前设好）；
* "现在是不是在 pytest 里"用 `"pytest" in sys.modules`（**普通字典查找，~0.1 μs**）判断。
  理由是测试会 monkeypatch 内部实现，两套实现并存会把"改坏了"掩盖成"和以前一样"
  （与 `derived_cache` 同一理由）。用 `sys.modules` 而不是 `PYTEST_CURRENT_TEST`，
  是因为后者在 import 期还没设——缓存它会让这条闸门形同不存在；
* 热路径上只剩"两次平凡判断 + 一次 try"。
"""
from __future__ import annotations

import json as _stdlib
import os
import sys

try:                                     # pragma: no cover - 取决于装没装
    import msgspec as _msgspec
    _decode = _msgspec.json.decode
except Exception:                        # noqa: BLE001 - 没装/装坏了都退回标准库
    _decode = None

DISABLE_ENV = "SENTIDB_NO_FASTJSON"

#: **导入时读一次**（见模块 docstring 最后一段：逐次查表要 +5 μs/行）。
_DISABLED = bool(os.environ.get(DISABLE_ENV))

#: 快路在不在（读数用；`mm-*` 的输出里不报它，只有排障脚本会看）。
AVAILABLE = _decode is not None


def stats() -> dict:
    """排障读数：装没装、导不导入期关掉、当前是不是在 pytest 里。"""
    return {"available": AVAILABLE, "disabled_by_env": _DISABLED,
            "in_pytest": "pytest" in sys.modules}


def loads(data, _dec=_decode):
    """`bytes` / `str` → Python 对象。语义与 `json.loads` **逐条相同**（见模块 docstring）。

    `_dec` 用**默认参数**在定义时绑好：热路径上不再做全局查表（21 万次属性查找也是钱）。
    """
    if _dec is not None and not _DISABLED and "pytest" not in sys.modules:
        try:
            return _dec(data)
        except Exception:                # noqa: BLE001 - 边界/坏输入：交给标准库定论
            pass
    return _stdlib.loads(data)
