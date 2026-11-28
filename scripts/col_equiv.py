#!/usr/bin/env python
"""列式旁路 vs 行段：**逐列读数**的等价性对拍台。

## 这个脚本证明什么（只有这一件事）

对每一个 `kind`、每一列，两条完全不同的读路给出的读数必须**逐条相同**：

```
行段侧：store.all_rows(kind)                     -> [(EntityKey, 行 dict), …]
列存侧：columnar_cache.column_file(store, kind)  -> handle.mask/array/texts
```

比的六项读数（`n_rows` 之后五项按列的**类型族**决定是否适用，不适用记 N/A、不计入合计）：

1. `n_rows`——两边各自怎么数（口径写在这里，不靠"应该一样"）：
   * 行段侧：`len(all_rows(kind))`，即**跳过墓碑后的活行数**；
   * 列存侧：`handle.n_rows`，即 manifest 里的行数。它由
     `columnar_cache.column_file` 拿 `store.iter_row_payloads(kind)` 建，那个口子的墓碑判定
     与 `all_rows` 是**同一条**（`segment._tombstones`），所以两边都是"活行"口径。
   * 对照：`store.rows_in(kind)` 是**含墓碑**的行号空间大小，**不参与比较**，只打出来
     让"墓碑被两边一起跳过"这件事可见。
2. 有效值个数（非 `None`）。⚠️ 列存把"整行没有这一列"与"这一列是 `None`"**合并**成掩码 0
   ——这与行段侧"只看非 None"的口径一致，前提是行段侧也用 `row.get(name)`。脚本会分别数出
   "缺键"与"显式 None"，核验`掩码 0 == 缺键 + 显式 None`；**若对不上就报差异，不改口径**。
3. 不同取值个数（数值列用精确值、文本列用字符串，规范化规则见 `_num_key` / `_token`）。
4. 数值列的 `min` / `max` / `sum` 与 `sorted(values)` 的 sha256（**先排序再哈希，所以顺序也被比了**）。
5. 文本列 `sorted(values)` 的 sha256（`repr` 后的字符串拼起来再哈希，避免编码歧义）。
6. 布尔列 `True` / `False` 的个数。

## 为什么这六项必须相同

列存是**派生结构**（`storage/columnar.py` 的模块契约：行段永远是事实）。列存只要在下面任何
一处与行段分岔，`mm-profile` / `mm-stats` / 优化器直方图这些"走列存算"的读数就会与"走行段算"
的读数不一致，而这种不一致**不会报错**（两边都是合法数字）——只能靠对拍台发现。所以这里比的是
"同一条问题问两遍，答案是否逐字相同"，不是"列存跑得快不快"。

## 这六项的**固有边界**（先登记，不跟它绕）

除 `n_rows` 外这六项都是**多重集级**（multiset）读数：排序、计数、聚合、排序哈希。因此：

* **同一批值只换个顺序（纯置换）这六项看不出来**。那是"比值、不比排列"这条口径的直接后果，
  不是脚本漏比；要抓置换得再加一项"按行号顺序的哈希"，本脚本按 spec 只做六项。
* `--tamper` 做的是"丢掉第一个值、末位补最后一个值"（真错位一格，行数不变）。只要首尾**不同**，
  多重集就变了 ⇒ 必然报差异；首尾**同值**则六项全不变。后者脚本自己会判成失败（退出码 3），
  不会安静地打出"0 处不同"。
* 掩码的**模式**（哪些行是 0）只通过"有效值个数 + 缺键/None 拆分核验"间接比较；掩码形状本身
  不逐位比（六项里没有这一项）。

## `--no-columnar`：证明**对拍台自己不是恒真的**

`--no-columnar` 时"列存侧"换成**行段的第二种读法**：`iter_row_payloads(kind)` + `fastjson.loads`
（不解 store 那条 `_row_at` 的路径，自己判墓碑）。两条都是行段 ⇒ 读数应当 0 差异。这一档同时是
**自检**：配合 `--tamper` 把某一列错位一格，脚本必须报差异并非 0 退出——否则说明比较代码把
"不同的输入"读成了"相同的读数"，整个台子就失去意义。

## 用法

```powershell
$env:PYTHONPATH='src'
python scripts/col_equiv.py                              # 两个库都跑（大库 + 小库）
python scripts/col_equiv.py --store _scratch/zone500bge/mm
python scripts/col_equiv.py --kind answer                # 只跑一个 kind
python scripts/col_equiv.py --no-columnar                # 列存侧改成"行段第二遍"，应 0 差异
python scripts/col_equiv.py --kind answer --tamper       # 故意把 answer.src_id 错位一格 ⇒ 必须报差异
python scripts/col_equiv.py --kind answer --tamper body_text --no-columnar
```

退出码：`0` = 全部相同；`1` = 至少一处不同（差异以"行段侧 vs 列存侧"打印）；
`2` = 用法/环境错误（含"一项都没比"——那不算通过）；`3` = 开了 `--tamper` 却没报出差异
（自检失效，同样不算通过）。

## 只读

进程内 `MultiModelStore(path)` 直接打开、结束 `close()`：不复制库、不改库、不写库目录。
唯一的写盘是 `columnar_cache` 自己的派生文件（系统临时目录下的 `sentidb-cols/`）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src").is_dir() and str(ROOT / "src") not in sys.path:
    # 方便直接 `python scripts/col_equiv.py`：与 `$env:PYTHONPATH='src'` 等价（后者优先）。
    sys.path.insert(0, str(ROOT / "src"))

DEFAULT_STORES: tuple[str, ...] = ("_scratch/bge_full/mm", "_scratch/zone500bge/mm")

#: 六项读数的名字（打印与比较共用这一份顺序）。
ITEMS: tuple[str, ...] = ("n_rows", "valid", "distinct", "stats", "hash", "bools")
LABELS: dict[str, str] = {
    "n_rows": "n_rows",
    "valid": "有效值",
    "distinct": "不同值",
    "stats": "min/max/sum",
    "hash": "排序sha256",
    "bools": "True/False",
}
#: 每一族**适用**哪几项（不适用的记 N/A，且**不计入合计**——否则"合计 N 项"会被空项灌水）。
APPLICABLE: dict[str, tuple[str, ...]] = {
    "numeric": ("n_rows", "valid", "distinct", "stats", "hash"),
    "text": ("n_rows", "valid", "distinct", "hash"),
    "bool": ("n_rows", "valid", "distinct", "bools"),
    "other": ("n_rows", "valid", "distinct", "hash"),
    "empty": ("n_rows", "valid", "distinct"),
}
FAMILY_CN: dict[str, str] = {
    "numeric": "数值", "text": "文本", "bool": "布尔", "other": "非标量", "empty": "全空",
}


# --------------------------------------------------------------------------- 小工具


def _width(text: str) -> int:
    """显示宽度（中文算 2）——表格对齐用，不影响任何比较。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    text = "" if text is None else str(text)
    return text + " " * max(0, width - _width(text))


def _cell(text, width: int) -> str:
    """按显示宽度截断（超长的 sha256 / sum 只影响**显示**，比较永远用全值），末尾留一格间隔。"""
    text = "" if text is None else str(text)
    if _width(text) <= width:
        return _pad(text, width) + " "
    out = ""
    for ch in text:
        if _width(out + ch) > width - 1:
            break
        out += ch
    return _pad(out + "…", width) + " "


def _sha(tokens) -> str:
    """把一串规范形 token 拼起来哈希（用 `\\n` 分隔：`["a","bc"]` 与 `["ab","c"]` 不会撞）。"""
    return hashlib.sha256("\n".join(tokens).encode("utf-8")).hexdigest()


def _json_canon(value) -> str:
    """非标量值的规范形。

    **为什么不用 `repr`**：列存侧 JSON 列是 `json.dumps(..., sort_keys=True)` 落盘、`json.loads`
    读回的，**键序**在这一来一回里被规范化了；`repr` 会把"键序不同"当成"值不同"，那是把编码
    细节当成数据差异。`sort_keys=True` 保留值、抹掉键序——两边同一口径。
    """
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(value)


def _num_key(value) -> str:
    """数值的规范形：**数值相等 ⇒ 同一个 key**，且大整数不丢位。

    为什么需要它：列存把整列都是整数时编成 `int64`，一旦混进一个浮点就整列退 `float64`
    （`columnar._choose_type`），于是 `3` 在列存侧读回来是 `3.0`。`3` 与 `3.0` 是**同一个值**，
    用 `repr` 比会把这种"类型归一"读成差异；而直接把一切转 `float` 又会让 2^53 以上的整数
    两个不同的值塌成一个（那是**真的**丢精度，必须报出来）。所以：装得进 double 且不丢位时
    用浮点规范形，装不下就保留整数原文。
    """
    if type(value) is bool:                    # bool 不是数值列的值（类型族在 _classify 里分开）
        return f"b:{value!r}"
    if type(value) is float:
        return f"n:{value!r}"
    try:
        as_float = float(value)
    except OverflowError:
        return f"i:{value!r}"
    if as_float == value and int(as_float) == value:   # 精确装进 double：与 float 同一 key
        return f"n:{as_float!r}"
    return f"i:{value!r}"


def _stat_key(value) -> str:
    """min/max/sum 的比较形：`nan` 与自身不等，用固定 token 免得"两边都是 nan"被读成差异。"""
    if type(value) is float and value != value:
        return "n:nan"
    if value is None:
        return "none"
    return _num_key(value)


def _classify(values) -> str:
    """这一列属于哪一族——**只看有效值**（`None` 不参与判定，与 `_choose_type` 同一条口径）。

    族决定"六项里哪几项适用"，也决定两侧各自怎么取规范形。判定用**行段侧**的值（行段是事实）。
    """
    present = [v for v in values if v is not None]
    if not present:
        return "empty"
    if all(type(v) is bool for v in present):
        return "bool"
    if all(type(v) in (int, float) for v in present):
        return "numeric"
    if all(type(v) is str for v in present):
        return "text"
    return "other"


def _token(value, family: str):
    """不同取值判定用的哈希 token（可 hash，且"值相等 ⇒ token 相等"）。"""
    if family == "numeric":
        return ("n", _num_key(value))
    if family == "text":
        return ("s", value)
    if family == "bool":
        return ("b", value)
    return ("j", _json_canon(value))


def _hash_token(value, family: str) -> str:
    """排序哈希里每个值写成什么——文本用 `repr`（spec 里那条"避免编码歧义"）。"""
    if family == "numeric":
        return _num_key(value)
    if family == "text":
        return repr(value)
    return _json_canon(value)


def _sort_key(value, family: str):
    """排序键：数值按**数值序**（不能用字符串序，`"10" < "9"`），文本按字符串，其余按规范 JSON。"""
    if family == "numeric":
        return float(value)
    if family == "text":
        return value
    return _json_canon(value)


# --------------------------------------------------------------------------- 两条读路


class RowRoute:
    """行段侧：`store.all_rows(kind)` 交付的**已解好的 dict**。**事实来源**。"""

    route = "store.all_rows()"

    def __init__(self, rows, columns):
        self._rows = rows
        self.columns = tuple(columns)
        self._missing: dict[str, int] = {}
        self._none: dict[str, int] = {}

    def n_rows(self) -> int:
        return len(self._rows)

    def values(self, name: str) -> list:
        return [row.get(name) for row in self._rows]

    def type_of(self, name: str) -> str:
        return "-"                      # 行段没有"类型"这件事，只有值

    def absent(self, name: str) -> tuple[int, int]:
        """(整行缺这个键的行数, 显式写成 `None` 的行数)——列存把这两类合并成掩码 0。"""
        if name not in self._missing:
            missing = none = 0
            for row in self._rows:
                if name not in row:
                    missing += 1
                elif row[name] is None:
                    none += 1
            self._missing[name] = missing
            self._none[name] = none
        return self._missing[name], self._none[name]


class PayloadRoute:
    """行段第二遍：`iter_row_payloads(kind)` + `fastjson.loads`（自己判墓碑、自己解 JSON）。

    它只在 `--no-columnar` 里充当"列存侧"。与 `all_rows` 的区别是**整条取数路径**（字节流
    + 本脚本的解析），所以"两边都读行段却仍逐条相同"这件事本身有意义：它证明下面的比较逻辑
    不是恒真的，同时又不碰 `columnar_cache` 一个字节。
    """

    route = "iter_row_payloads()+fastjson"

    def __init__(self, rows, columns):
        self._rows = rows
        self.columns = tuple(columns)

    def n_rows(self) -> int:
        return len(self._rows)

    def values(self, name: str) -> list:
        return [row.get(name) for row in self._rows]

    def type_of(self, name: str) -> str:
        return "-"

    def absent(self, name: str) -> tuple[int, int]:
        missing = sum(1 for row in self._rows if name not in row)
        none = sum(1 for row in self._rows if name in row and row[name] is None)
        return missing, none


class ColumnRoute:
    """列存侧：`columnar_cache.column_file(...)` 的**按列**读口（`mask` / `array` / `texts`）。

    只有列，没有行——所以 `values()` 是"用掩码把列还原成行序的值串"，行段侧则相反（从行里
    取一格）。两条路的**存取方向相反**，这正是要证明"结果一样"的原因。
    """

    route = "column_file().mask/array/texts"

    def __init__(self, handle):
        self.handle = handle
        self.columns = tuple(handle.columns)

    def n_rows(self) -> int:
        return int(self.handle.n_rows)

    def type_of(self, name: str) -> str:
        return str(self.handle.type_of(name))

    def values(self, name: str) -> list:
        kind = self.handle.type_of(name)
        mask = self.handle.mask(name)
        if kind in ("text", "json"):
            # texts() 已经把掩码 0 的槽位还原成 None（文本/json 列没有"定长 0"这回事）。
            return list(self.handle.texts(name))
        raw = self.handle.array(name).tolist()
        return [value if flag else None for value, flag in zip(raw, mask.tolist())]

    def absent(self, name: str) -> tuple[int, int]:
        """列存侧只知道自己有几个掩码 0；"缺键"与"显式 None"的拆分只有行段侧知道。"""
        raise NotImplementedError

    def mask_zero(self, name: str) -> int:
        return int(self.n_rows() - int(self.handle.mask(name).sum()))

    def close(self) -> None:
        self.handle.close()


def _tamper(values: list) -> list:
    """故意把一列**错位一格**：去掉第一个元素，末尾补最后一个。

    行数不变（所以 `n_rows` 那一项仍然相同），但**值整体左移一格**——正是"列存写错一行"
    在用户眼里最像的样子。用来证明下面的比较逻辑不是恒真的。
    """
    if len(values) < 2:
        return list(values)
    return list(values[1:]) + [values[-1]]


# --------------------------------------------------------------------------- 读数


def _readings(side, name: str, family: str, *, tamper: bool = False) -> dict:
    """算一根列在**一侧**的六项读数（`n_rows` 也在这里取，口径见模块 docstring）。

    返回值里不适用的项是 `None`（比较时按 `APPLICABLE[family]` 跳过）。读不出来的异常由调用方
    接住记成差异：读不出来本身就是差异，不能让它静默变成"这一项跳过"。
    """
    values = side.values(name)
    if tamper:
        values = _tamper(values)
    present = [v for v in values if v is not None]
    out: dict = {"n_rows": side.n_rows(), "valid": len(present), "distinct": None,
                 "stats": None, "hash": None, "bools": None}
    if family in ("numeric", "text", "bool", "other"):
        out["distinct"] = len({_token(v, family) for v in present})
    else:
        out["distinct"] = 0                     # 全空列：没有取值可数
    if family == "numeric":
        ordered = sorted(present, key=lambda v: float(v))
        total = 0
        for value in ordered:                   # Python int 不溢出；float 与行段同序同精度
            total = total + value
        out["stats"] = (
            _stat_key(ordered[0]) if ordered else "none",
            _stat_key(ordered[-1]) if ordered else "none",
            _stat_key(total),
        )
        out["stats_display"] = (repr(ordered[0]), repr(ordered[-1]), repr(total)) \
            if ordered else ("-", "-", "-")
        out["hash"] = _sha([_hash_token(v, family) for v in ordered])
    elif family in ("text", "other"):
        ordered = sorted(present, key=lambda v: _sort_key(v, family))
        out["hash"] = _sha([_hash_token(v, family) for v in ordered])
    elif family == "bool":
        truthy = sum(1 for v in present if v)
        out["bools"] = (truthy, len(present) - truthy, len(present))
    return out


def _diff_cell(label: str, left, right) -> str:
    """差异在表格里怎么显示：`行段侧 vs 列存侧`（短形），全量在明细块里。"""
    if label == "hash":
        return f"{str(left)[:8]}≠{str(right)[:8]}"
    if label == "stats":
        # 只点出 min/max/sum 里**哪几项**不同——三格的完整值在明细块里。
        names = ("min", "max", "sum")
        bad = [name for name, here, there in zip(names, left, right) if here != there]
        return "≠" + "/".join(bad) if bad else "≠"
    return f"{left}≠{right}"


def _show(item: str, readings: dict) -> str:
    """表格里这一项显示成什么（用行段侧的值；不同时另外处理）。"""
    if item == "stats":
        if readings.get("stats_display"):
            low, high, total = readings["stats_display"]
            return f"{low}..{high} Σ{total}"
        return "N/A"
    if item == "hash":
        digest = readings.get("hash")
        return f"#{digest[:8]}" if digest else "N/A"
    if item == "bools":
        counts = readings.get("bools")
        return f"T{counts[0]}/F{counts[1]}" if counts else "N/A"
    return str(readings.get(item))


# --------------------------------------------------------------------------- 打开库


def _open_store(path: str):
    """进程内只读打开；目录锁被占（`DataDirBusy`）时等最多 10 秒再重试。"""
    from sentidb.multimodel import MultiModelStore
    from sentidb.storage.lockfile import DataDirBusy

    deadline = time.monotonic() + 10.0
    waited = 0
    while True:
        try:
            return MultiModelStore(path)
        except DataDirBusy:
            if time.monotonic() >= deadline:
                raise
            waited += 1
            if waited == 1 or waited % 5 == 0:
                print(f"  … 目录锁被占（DataDirBusy），等最多 10 秒后重试：{path}", flush=True)
            time.sleep(0.5)


def _column_handle(store, kind: str, *, attempts: int = 3):
    """拿列存句柄，拿不到就**把原因也带回来**（`column_file` 把一切异常都吞成 `None`）。

    重试几次的理由：文件刚落盘就被 mmap 时，Windows 上偶发瞬时占用会让那个 `except Exception`
    吞掉一次 `OSError`，于是"这一列存永远不可用"看起来像个结构性结论。重试 3 次（0.2 s 间隔）
    之后仍拿不到，才把真实异常打出来——**原因不许被吞掉**，否则对拍台会安静地少比一个 kind。
    """
    from sentidb import columnar_cache

    for attempt in range(attempts):
        handle = columnar_cache.column_file(store, kind)
        if handle is not None:
            return handle, None
        if attempt + 1 < attempts:
            time.sleep(0.2)
    return None, _explain_unavailable(store, kind)


def _explain_unavailable(store, kind: str) -> str:
    """复现一次"建列存"，把 `column_file` 吞掉的异常原样抓出来（**不改实现**，只在进程内打补丁）。"""
    from sentidb import columnar_cache
    from sentidb.storage import columnar

    name = str(kind)
    if not columnar_cache.enabled():
        return ("列式旁路被关掉了（SENTIDB_NO_COLUMNAR 或 pytest 环境）"
                "——column_file 按设计直接返回 None")
    if not store.columns_of(name):
        return "这个 kind 在 schema 里没有列（column_file 直接返回 None）"
    if int(store.rows_in(name)) == 0:
        return "这个 kind 没有活行（column_file 不建空列存）"
    caught: list[str] = []
    origin_write = columnar.write

    def spy_write(*args, **kwargs):
        try:
            return origin_write(*args, **kwargs)
        except BaseException as exc:            # noqa: BLE001 - 只为了把原因带出去
            caught.append(f"columnar.write 抛 {type(exc).__name__}: {exc}")
            raise

    origin_open = columnar.ColumnFile.open

    def spy_open(*args, **kwargs):
        try:
            return origin_open(*args, **kwargs)
        except BaseException as exc:            # noqa: BLE001
            caught.append(f"ColumnFile.open 抛 {type(exc).__name__}: {exc}")
            raise

    columnar.write = spy_write
    columnar.ColumnFile.open = spy_open
    try:
        columnar_cache.column_file(store, name)
    finally:
        columnar.write = origin_write
        columnar.ColumnFile.open = origin_open
    return "；".join(caught) if caught else "未知（column_file 返回 None 但没触发可观测的异常）"


# --------------------------------------------------------------------------- 主流程


class Report:
    """累计"比了多少项 / 差了多少处"，并负责把明细打出来。"""

    def __init__(self) -> None:
        self.items = 0
        self.diffs = 0
        self.detail: list[str] = []
        self.kinds = 0
        self.columns = 0
        self.unavailable: list[str] = []

    def add(self, store: str, kind: str, column: str, item: str,
            left, right, side_left: str, side_right: str) -> None:
        self.diffs += 1
        self.detail.append(
            f"  ✗ {store} / {kind}.{column} / {LABELS[item]}："
            f"{side_left} {left!r} vs {side_right} {right!r}")


def _print_table_header() -> None:
    head = ["kind", "列名", "族", "列存", "n_rows", "有效值", "不同值",
            "min/max/sum", "排序sha256", "True/False", "全同"]
    print("  " + "".join(_pad(text, _COLUMN_WIDTHS[index]) + " "
                         for index, text in enumerate(head)))
    print("  " + "".join("-" * (_COLUMN_WIDTHS[index] + 1) for index in range(len(head))))


#: 各列的显示宽度（`族` = 行段侧的类型族，`列存` = 列存侧 manifest 里的类型）。
_COLUMN_WIDTHS = (8, 15, 6, 6, 7, 7, 7, 26, 12, 9, 4)


def _kind_block(store_path: str, store, kind: str, *, use_columnar: bool,
                tamper_column: str | None, report: Report) -> None:
    """一个 kind 的对拍：两路各读一遍，逐列逐项比，打表 + 收集差异。"""
    from sentidb import fastjson

    columns = tuple(store.columns_of(kind))
    rows_in = int(store.rows_in(kind))          # 含墓碑（只作参照，不参与比较）
    row_route = RowRoute([row for _key, row in store.all_rows(kind)], columns)

    column_route = None
    if use_columnar:
        handle, reason = _column_handle(store, kind)
        if handle is None:
            print(f"  [{kind}] 列存不可用（column_file → None）：{reason}")
            report.unavailable.append(f"{store_path} / {kind}：{reason}")
            return
        column_route = ColumnRoute(handle)
    else:
        payloads = [fastjson.loads(blob) for _row_id, blob in store.iter_row_payloads(kind)]
        column_route = PayloadRoute(payloads, columns)

    try:
        report.kinds += 1
        left_name = row_route.route
        right_name = column_route.route
        print(f"\n  [{kind}] {left_name}  n_rows={row_route.n_rows()}"
              f"　|　{right_name}  n_rows={column_route.n_rows()}"
              f"　|　rows_in(含墓碑)={rows_in}　列数={len(columns)}")
        if tuple(column_route.columns) != columns:
            # 列清单不一致：这是结构差异，不是读数差异——照样报，并且把两边列名打全。
            missing = [name for name in columns if name not in column_route.columns]
            extra = [name for name in column_route.columns if name not in columns]
            print(f"  ⚠ 列清单不一致：列存侧缺 {missing}，多 {extra}")
            for name in missing + extra:
                report.add(store_path, kind, name, "n_rows", "<列存在>", "<列缺失>",
                           left_name, right_name)
        _print_table_header()

        merge_notes: list[str] = []
        for name in columns:
            values_row = row_route.values(name)
            family = _classify(values_row)
            report.columns += 1
            applicable = APPLICABLE[family]
            try:
                left = _readings(row_route, name, family)
            except Exception as exc:            # noqa: BLE001 - 读不出来 = 差异
                print(f"  ✗ 行段侧读 {kind}.{name} 失败：{type(exc).__name__}: {exc}")
                report.diffs += 1
                continue
            try:
                right = _readings(
                    column_route, name, family,
                    tamper=(tamper_column is not None and name == tamper_column))
            except Exception as exc:            # noqa: BLE001
                print(f"  ✗ 列存侧读 {kind}.{name} 失败：{type(exc).__name__}: {exc}")
                report.diffs += 1
                continue

            cells: dict[str, str] = {}
            differ: list[str] = []
            for item in ITEMS:
                if item not in applicable:
                    cells[item] = "-"
                    continue
                report.items += 1
                if item == "n_rows":
                    left_value, right_value = row_route.n_rows(), column_route.n_rows()
                else:
                    left_value, right_value = left.get(item), right.get(item)
                if left_value == right_value:
                    cells[item] = _show(item, left)
                else:
                    differ.append(item)
                    cells[item] = _diff_cell(item, left_value, right_value)
                    report.add(store_path, kind, name, item, left_value, right_value,
                               left_name, right_name)

            # 有效值这一项顺带核验"缺键 + 显式 None == 掩码 0"（合并口径，不是差异来源）。
            try:
                missing, explicit_none = row_route.absent(name)
            except Exception:                   # noqa: BLE001 - PayloadRoute 总有；保险起见
                missing = explicit_none = 0
            merged = missing + explicit_none
            if merged:
                if isinstance(column_route, ColumnRoute):
                    mask_zero = column_route.mask_zero(name)
                    tag = "一致" if mask_zero == merged else f"**不一致（掩码 0 = {mask_zero}）**"
                else:
                    tag = "（本档列存侧也是行段，无掩码）"
                merge_notes.append(
                    f"    · {kind}.{name}：整行缺键 {missing} 行 / 显式 None {explicit_none} 行"
                    f" ⇒ 列存掩码 0 应 = {merged}，{tag}")

            same = "是" if not differ else "否"
            print("  " + _cell(kind, _COLUMN_WIDTHS[0])
                  + _cell(name, _COLUMN_WIDTHS[1])
                  + _cell(FAMILY_CN[family], _COLUMN_WIDTHS[2])
                  + _cell(column_route.type_of(name), _COLUMN_WIDTHS[3])
                  + _cell(cells["n_rows"], _COLUMN_WIDTHS[4])
                  + _cell(cells["valid"], _COLUMN_WIDTHS[5])
                  + _cell(cells["distinct"], _COLUMN_WIDTHS[6])
                  + _cell(cells["stats"], _COLUMN_WIDTHS[7])
                  + _cell(cells["hash"], _COLUMN_WIDTHS[8])
                  + _cell(cells["bools"], _COLUMN_WIDTHS[9])
                  + _cell(same, _COLUMN_WIDTHS[10]))
            if differ:
                print(f"      ↑ 不同：{', '.join(LABELS[item] for item in differ)}"
                      f"（{left_name} vs {right_name}）")
                for item in differ:
                    if item == "hash":
                        print(f"        {LABELS[item]}：左边 {left.get('hash')}")
                        print(f"        {LABELS[item]}：右边 {right.get('hash')}")
                if tamper_column is not None and name == tamper_column:
                    print("        （本列是 --tamper 故意错位的那一列）")
        if merge_notes:
            print("  缺键/None 合并口径核验：")
            for note in merge_notes:
                print(note)
    finally:
        if isinstance(column_route, ColumnRoute):
            column_route.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="列式旁路 vs 行段：逐列六项读数的等价性对拍台（只读；差异 ⇒ 非 0 退出）")
    parser.add_argument("--store", action="append", metavar="PATH",
                        help="库目录（可重复）；缺省跑 " + " 与 ".join(DEFAULT_STORES))
    parser.add_argument("--kind", help="只跑这一个 kind")
    parser.add_argument("--no-columnar", action="store_true",
                        help="列存侧改成『行段第二遍』（iter_row_payloads + fastjson），"
                             "用来证明对拍台自己不是恒真的")
    parser.add_argument("--tamper", nargs="?", const="src_id", metavar="COLUMN",
                        help="故意把这一列错位一格（缺省 src_id）；必须报差异并非 0 退出")
    args = parser.parse_args(argv)

    stores = tuple(args.store) if args.store else DEFAULT_STORES
    tamper_column = args.tamper
    report = Report()

    print("=" * 108)
    print("列式旁路 vs 行段：逐列读数对拍"
          f"　列存侧 = {'行段第二遍（--no-columnar）' if args.no_columnar else 'column_file()'}")
    if tamper_column:
        print(f"⚠ 已启用 --tamper {tamper_column}：列存侧的这一列被人为错位一格"
              f"（应当报差异、非 0 退出）")
    print("=" * 108)

    exit_code = 0
    for store_path in stores:
        resolved = Path(store_path)
        if not resolved.is_absolute():
            resolved = ROOT / resolved
        print(f"\n### 库 {store_path}" + ("" if resolved.is_dir() else "（目录不存在）"))
        if not resolved.is_dir():
            print(f"  ✗ 库目录不存在：{resolved}")
            exit_code = 2
            continue
        try:
            store = _open_store(str(resolved))
        except Exception as exc:                # noqa: BLE001 - 开不了库要说清是哪一档
            print(f"  ✗ 打不开：{type(exc).__name__}: {exc}")
            exit_code = 2
            continue
        try:
            kinds = tuple(store.kinds())
            print(f"  kind 数 = {len(kinds)}：{', '.join(kinds)}")
            if args.kind:
                if args.kind not in kinds:
                    print(f"  ✗ 这个库没有 kind {args.kind!r}（有：{', '.join(kinds)}）")
                    exit_code = 2
                    continue
                run_kinds = (args.kind,)
            else:
                run_kinds = kinds
            if tamper_column:
                for kind in run_kinds:
                    if tamper_column not in store.columns_of(kind):
                        print(f"  ✗ kind {kind!r} 没有列 {tamper_column!r}"
                              f"（有：{', '.join(store.columns_of(kind))}）")
                        return 2
            for kind in run_kinds:
                _kind_block(str(store_path), store, kind,
                            use_columnar=not args.no_columnar,
                            tamper_column=tamper_column, report=report)
        finally:
            store.close()

    print("\n" + "=" * 108)
    if report.unavailable:
        print("列存不可用的 kind（未参与比较，原因如下——不吞掉）：")
        for line in report.unavailable:
            print(f"  ! {line}")
    if report.detail:
        print(f"差异明细（{len(report.detail)} 处）：")
        for line in report.detail:
            print(line)
    print(f"比较范围：{report.kinds} 个 kind、{report.columns} 列、{report.items} 项读数")
    print(f"合计比了 {report.items} 项，{report.diffs} 处不同")
    if report.items == 0:
        # "0 处不同"只有在**真的比过**时才算通过：一项都没比（列存整片不可用、kind 都不存在）
        # 打出同样的 0 会让人读成"全绿"，所以这里必须自己把它判成失败。
        print("⚠ 一项都没比：这不是『0 处不同』，而是没有可比对象（见上面的原因）")
        return 2
    if tamper_column and report.diffs == 0:
        # 开了 --tamper 却一处差异都没报 ⇒ 要么这一列首尾同值（错位后多重集不变），要么比较
        # 逻辑本身坏了。两种情况都不能算"通过"——自检必须自己咬住自己。
        print(f"⚠ 启用了 --tamper {tamper_column} 却没报出差异：这一列可能首尾同值"
              f"（错位后多重集不变），或者比较逻辑坏了。换一列再试。")
        return 3
    if report.diffs:
        return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
