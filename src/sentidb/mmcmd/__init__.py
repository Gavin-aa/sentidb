"""doc → mm 能力迁移的**命令注册点**：一条命令一个模块，彼此不碰同一个文件。

## 为什么要有这一层

七条新命令（`mm-import` / `mm-verify` / `mm-rebuild` / `mm-compact` / `mm-events` /
`mm-timeline` / `mm-explain`）如果都写进 `cli.py`，**多个作者会改同一个文件、必然撞车**
（`cli.py` 已经约 9000 行）。这一层只做一件事：让每条命令在自己的模块里注册。

## 约定

```python
# src/sentidb/mmcmd/verify.py
def register(sub) -> None:
    p = sub.add_parser("mm-verify", help="…")
    p.add_argument("--store", required=True)
    p.set_defaults(handler=_cmd_mm_verify)
```

`register(sub)` 收到的就是 `cli._build_parser()` 里那个 `add_subparsers(...)` 的返回值，
所以模块里能用**和既有命令完全一样**的写法（同一个 `--store` / `--app-db` 生成方式）。

## 与既有命令的关系

- 既有 24 条**不动**（它们的 `add_parser` 仍在 `cli.py` 里）。
- 本包只加新命令；`register_all()` 在既有注册之后调用。
- **模块缺失不影响既有命令**：某个模块写坏或被删，`register_all()` 只跳过它并记进 `FAILED`
  —— 和前端注册表同一条理由：并发开发期一个半成品不该让整条 CLI 起不来。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    import argparse

#: 注册顺序即 `--help` 里的顺序；按"建库 → 体检 → 修 → 回收 → 分析 → 解释"排。
MODULES: tuple[str, ...] = (
    "imports",      # mm-import
    "verify",       # mm-verify
    "rebuild",      # mm-rebuild
    "compact",      # mm-compact
    "events",       # mm-events / mm-timeline
    "explain",      # mm-explain
    "exports",      # mm-export（研究面 03）
    "aggregate",    # mm-agg（研究面 04）
    "rekey",        # mm-rekey（T-01 换身份：一片内容 → 一片用户）
    "profile",      # mm-profile（研究面 05）
    "repro",        # mm-repro（研究面 06）
    "graph_stats",  # mm-graph-stats（M4a：度数 / 连通分量 / 社群划分）
    "event_entity",  # mm-event-sign / mm-event-list / mm-event（M5：事件实体化）
    "batch",         # mm-batch（M6 / T-22：读批次与逐条结果）
    "crawl",         # mm-crawl（M6 / T-24：扩库任务，独立进程 + 进度落 app.db）
    "restore",       # mm-restore（M6 / T-25：从快照目录恢复一个能用的库）
    "ui",            # mm-ui（本机研究台，已冻结迭代：GET 读面 + 经权限/confirm 校验的受控 POST）
)

#: 导入/注册失败的模块 → 原因（判据用 `assert not FAILED` 钉住发布时一个都不能坏）。
FAILED: dict[str, str] = {}


def register_all(sub: "argparse._SubParsersAction") -> None:
    """把本包里所有已实现的命令注册进 `sub`。重复调用无副作用（每模块只注册一次）。"""
    import importlib

    for name in MODULES:
        if name in FAILED:
            continue
        try:
            module = importlib.import_module(f"sentidb.mmcmd.{name}")
        except Exception as exc:                      # noqa: BLE001（并发期兜住一切）
            FAILED[name] = f"{type(exc).__name__}: {exc}"
            continue
        register = getattr(module, "register", None)
        if register is None:                          # 空壳模块（还没实现的）
            continue
        try:
            register(sub)
        except Exception as exc:                      # noqa: BLE001
            FAILED[name] = f"register: {type(exc).__name__}: {exc}"
