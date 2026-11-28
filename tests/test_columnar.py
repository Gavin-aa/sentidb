"""列式旁路（`storage/columnar.py` + `columnar_cache.py`）的判据：契约在哪，红在哪。

## 这个文件钉的是什么

`columnar` 是**派生结构**：行段是事实，列式只是"从行段算出来的一份按列快照"，读侧任何
自洽性不满足都该 `Corrupt`，让调用方退回行段。所以这里没有"跑通就行"的用例，每条都钉
一件**做错了不会报错、只会静默给出一个合理数字**的事：

1. **值不许变**（`test_every_value_round_trips`）：类型判定 + 编码 + 偏移表三处任一算错，
   读回来就是一个看起来合理的值；
2. **`bool` 不许被当整数**（`test_bool_is_not_an_integer_column`）：`isinstance(True, int)`
   为真，判据顺序一挪，profile 的类型标签就从 bool 变 number；
3. **缺失与 `None` 合并**（`test_a_missing_column_and_none_share_mask_zero`）：这是**有意**
   的口径（模块 docstring 写着"两者合并成掩码 0"），钉住它，别让后人"顺手修好"；
4. **坏文件必须 `Corrupt`**（8 条逐格）：魔数 / manifest 不是 JSON / manifest 缺 `columns` /
   段越界 / 掩码长度 / `int64` 宽度 / 文本偏移表末项 / 偏移表单调——任一格放行，读侧就会
   拿错字节当值，而且**不会报错**；
5. **缓存层**（`test_the_*` / `test_purge_*` 那五条）：pytest 里恒关、
   `SENTIDB_NO_COLUMNAR=1` 恒关、`purge(store)` 真删、以及列存的行数口径（**活行**）。

## 墓碑口径（读了实现 + 实测，两个结论不同）

`columnar_cache.column_file` 建文件时走 `store.iter_row_payloads(kind)`，而那个口**跳过墓碑**
（`multimodel.py` 的 `iter_row_payloads`：`if row_id in dead: continue`）⇒ 列存的
`n_rows` = **活行数** = `live_rows(kind)`，**不等于** `rows_in(kind)`（后者的 docstring 写着
"含已墓碑的行"）。

* 有墓碑的库：`n_rows == live_rows != rows_in`（`test_the_columnar_snapshot_counts_live_rows_not_tombstones`）；
* `_scratch/zone500bge/mm`（实测没有墓碑）：`n_rows == live_rows == rows_in == 载荷行数`
  （`test_the_real_fixture_yields_a_handle_over_its_live_rows`）。

任务书里"`n_rows == rows_in`"那一句只在**没有墓碑的库**上成立；本文件把两条都写成读数。

## 只读

`_scratch/*` 是共享夹具（**只读**）：真库一律 `recover="report"` 打开（不取锁、不截尾、
不建段，实测打开前后夹具目录的 mtime 一个都没变），要建库的用例走 `tmp_path` +
`create_multimodel_store`。列式文件落在系统临时目录，所以"文件真被删掉"那条用 `purge()` 收尾。
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
#: 正常跑（`PYTHONPATH=src`）时什么都不做；反向自检把 `PYTHONPATH` 指向**改坏过的副本**时，
#: 让副本胜出（所以**不能**无条件 `sys.path.insert(0, ROOT/"src")`）。
if importlib.util.find_spec("sentidb") is None:
    sys.path.insert(0, str(ROOT / "src"))

from sentidb import columnar_cache                                     # noqa: E402
from sentidb.embedding.hashing import HashingEmbedding                 # noqa: E402
from sentidb.identity import EntityKey                                 # noqa: E402
from sentidb.relational.loader import create_multimodel_store          # noqa: E402
from sentidb.storage import columnar                                   # noqa: E402

REAL_STORE = ROOT / "_scratch" / "zone500bge" / "mm"
DIM = 4
_MISSING = object()


def uid(index: int) -> str:
    return f"{index + 1:032x}"


# ============================================================================
# 1. round-trip：逐列逐值相同
# ============================================================================

ROWS = [
    # 第 1 行：每种类型都有一只
    {"i": 7, "f": 1.5, "big": 2 ** 70, "flag": True, "name": "中文行", "text_empty": "",
     "obj": {"a": 1, "b": [1, 2]}, "arr": [1, "x", None], "nothing": None,
     "blank": "   ", "extra_not_a_column": "schema 没有的键，该被丢掉"},
    # 第 2 行：空串不是缺失；嵌套更深一层
    {"i": -3, "f": -2.0, "big": -(2 ** 70) - 1, "flag": False, "name": "",
     "text_empty": "填", "obj": {"嵌套": {"deep": [1, {"x": None}]}}, "arr": [],
     "nothing": None, "blank": ""},
    # 第 3 行：**整行缺 `absent` 这一列**；`big` 正好踩 int64 边界之上
    {"i": 0, "f": 0.0, "big": 2 ** 63, "flag": True, "name": "hello", "text_empty": "e",
     "obj": [1, 2, 3], "arr": {"not": "list"}, "nothing": None, "absent": "有值",
     "blank": "x\ny"},
    # 第 4 行：`obj` / `arr` 是 None；`i` 踩 int64 边界之内
    {"i": 2 ** 62, "f": 1e300, "big": 0, "flag": False, "name": "emoji 😀",
     "text_empty": "z", "obj": None, "arr": None, "nothing": None, "blank": " "},
]
COLUMNS = ("i", "f", "big", "flag", "name", "text_empty", "obj", "arr", "nothing",
           "absent", "blank")


def _declared(row: dict, name: str):
    """输入侧的口径：**整行缺这一列**与 `None` 都是"没有值"（掩码 0）。"""
    return row[name] if name in row else _MISSING


def _assert_column_round_trips(handle, name: str, rows: list) -> None:
    """这一列的每一个槽位都必须与输入逐值相同（数值看 `array()+mask()`，文本/JSON 看 `texts()`）。"""
    kind = handle.type_of(name)
    if kind in ("text", "json"):
        texts = handle.texts(name)
        assert len(texts) == len(rows)
    else:
        mask = handle.mask(name)
        values = handle.array(name)
        assert len(mask) == len(rows), f"{name} 的掩码长度该是 {len(rows)}"
        assert len(values) == len(rows)
    for index, row in enumerate(rows):
        want = _declared(row, name)
        if want is _MISSING or want is None:
            if kind in ("text", "json"):
                # 掩码 0 的槽位读回来只能是 None（缺失与 None 合并，见判据 3）
                assert texts[index] is None, \
                    f"{name}[{index}] 该是掩码 0（读回 None），实际 {texts[index]!r}"
            else:
                assert bool(mask[index]) is False, f"{name}[{index}] 该是掩码 0"
                assert not values[index], f"{name}[{index}] 掩码 0 的槽位该是 0/False"
            continue
        if kind in ("text", "json"):
            got = texts[index]
        else:
            assert bool(mask[index]) is True, f"{name}[{index}] 该有值"
            got = values[index]
        assert got == want, f"{name}[{index}]：读回 {got!r}，写进去的是 {want!r}"


def test_every_value_round_trips(tmp_path):
    """写盘再读回，逐列逐值与输入相同（含大整数、嵌套 JSON、空串、整行缺列）。

    红：类型判定/`_encode`/偏移表任一处算错（比如掩码 0 的槽位写了上一行的值、
    文本偏移少算一列）⇒ 某列的某个下标读回来的值不是输入那一个。
    """
    path = tmp_path / "round-trip.cols"
    manifest = columnar.write(path, kind="answer", columns=COLUMNS, rows=ROWS)

    assert manifest["n_rows"] == len(ROWS)
    assert [item["name"] for item in manifest["columns"]] == list(COLUMNS)

    with columnar.ColumnFile.open(path) as handle:
        assert handle.n_rows == len(ROWS)
        assert handle.columns == COLUMNS, "列的顺序与集合必须与 `columns` 逐项相同"
        assert "extra_not_a_column" not in handle.columns, "schema 没有的键被丢掉"
        # 返回的 manifest 与盘上那一份逐格相同（调用方拿它做校验）
        assert [handle.type_of(name) for name in COLUMNS] == \
               [item["type"] for item in manifest["columns"]]
        for name in COLUMNS:
            _assert_column_round_trips(handle, name, ROWS)


# ============================================================================
# 2. 类型判定（`bool` 不是 int；超 int64 退 json；浮点列是 float64；全空 ⇒ 掩码全 0）
# ============================================================================


def test_bool_is_not_an_integer_column(tmp_path):
    """`{'x': True}` 必须判成 `bool`（**不是** int64/float64）。

    红：把 `_choose_type` 里的 bool 那一段挪到 int 之后 ⇒ `{'x': True}` 掉进
    "全部是 int/float" 那一支，`type_of('x')` 变成 `float64`，profile 的类型标签跟着变 number。
    混入整数之后整列退 `json`（不许把 `True` 悄悄当 1）也一并钉住。
    """
    path = tmp_path / "bools.cols"
    columnar.write(path, kind="k", columns=("x",), rows=[{"x": True}])
    with columnar.ColumnFile.open(path) as handle:
        assert handle.type_of("x") == "bool"
        assert handle.array("x").tolist() == [True]

    mixed = tmp_path / "bool-and-int.cols"
    columnar.write(mixed, kind="k", columns=("x",), rows=[{"x": True}, {"x": 1}])
    with columnar.ColumnFile.open(mixed) as handle:
        assert handle.type_of("x") == "json", "bool 与 int 混合 ⇒ json（不是 int64）"
        assert handle.texts("x") == [True, 1]
        assert isinstance(handle.texts("x")[1], int)


def test_an_integer_too_big_for_int64_falls_back_to_json(tmp_path):
    """超 int64 的整数原样退 `json`；边界（2**62 进、2**63 不进）逐格钉住。

    红：`_choose_type` 里那道 `-2**63 <= item < 2**63` 写宽了 ⇒ 2**63 那一行要么
    `np.array(..., dtype="<i8")` 直接溢出报错，要么被截断成一个错的数（更糟：不报错）。
    """
    inside = tmp_path / "inside.cols"
    columnar.write(inside, kind="k", columns=("v",), rows=[{"v": 2 ** 62}])
    with columnar.ColumnFile.open(inside) as handle:
        assert handle.type_of("v") == "int64"
        assert handle.array("v").tolist() == [2 ** 62]

    outside = tmp_path / "outside.cols"
    columnar.write(outside, kind="k", columns=("v",),
                   rows=[{"v": 2 ** 63}, {"v": -(2 ** 70) - 1}])
    with columnar.ColumnFile.open(outside) as handle:
        assert handle.type_of("v") == "json"
        assert handle.texts("v") == [2 ** 63, -(2 ** 70) - 1], "不截断、不转浮点"
        assert [type(item) for item in handle.texts("v")] == [int, int]


def test_a_column_with_a_fraction_is_float64(tmp_path):
    """含非整数浮点的列是 `float64`（整数进得去，但**装不下的整数**必须退 json）。

    红：把浮点分支写成"整数一律转 float" ⇒ 2**53 那一个被悄悄舍入成 9007199254740992.0，
    `texts()` 读回来就不再是原来的整数。
    """
    path = tmp_path / "floats.cols"
    columnar.write(path, kind="k", columns=("v",),
                   rows=[{"v": 1.5}, {"v": 2}, {"v": -0.25}])
    with columnar.ColumnFile.open(path) as handle:
        assert handle.type_of("v") == "float64"
        assert handle.array("v").tolist() == [1.5, 2.0, -0.25]

    too_big = tmp_path / "float-and-big-int.cols"
    columnar.write(too_big, kind="k", columns=("v",),
                   rows=[{"v": 2 ** 53}, {"v": 0.5}])
    with columnar.ColumnFile.open(too_big) as handle:
        assert handle.type_of("v") == "json", "double 只有 53 位尾数，装不下就退 json"
        assert handle.texts("v") == [2 ** 53, 0.5]


def test_a_column_that_is_empty_everywhere_has_an_all_zero_mask(tmp_path):
    """整列全空（每一行都缺这一列）⇒ 掩码全 0，`array()` 全 0；类型只是占位，不钉。

    红：掩码初值写成 1（或按 `n_rows` 补 1）⇒ `mask().sum()` 不是 0，下游会把
    一整列不存在的值统计成 0 值而不是"没有值"。
    """
    path = tmp_path / "empty.cols"
    columnar.write(path, kind="k", columns=("x",), rows=[{}, {}, {}])
    with columnar.ColumnFile.open(path) as handle:
        assert handle.n_rows == 3
        mask = handle.mask("x")
        assert mask.tolist() == [False, False, False]
        assert int(mask.sum()) == 0
        assert handle.type_of("x") in columnar.TYPES      # 占位：契约不指定具体类型
        if handle.type_of("x") in ("text", "json"):
            assert handle.texts("x") == [None, None, None]
        else:
            assert not any(handle.array("x").tolist()), "掩码 0 的槽位该是 0/False"


# ============================================================================
# 3. 缺失 vs None：**有意合并**成掩码 0
# ============================================================================


def test_a_missing_column_and_none_share_mask_zero(tmp_path):
    """第 2 行是 `None`、第 3 行**整行没有这一列**：两者落成同一个掩码 0，读数逐位相同。

    这是模块 docstring 写明的**有意合并**（"需要区分这两件事的读口请走行段"）。
    红：有人把两者分开（缺列写 2、`None` 写 0；或缺列干脆不占槽位）⇒ 掩码/`texts()`
    在这里立刻分家——那时是**改动契约**，该先改 docstring 再改这条用例，不是让它静默变绿。
    """
    path = tmp_path / "merged.cols"
    rows = [{"p": "x"}, {"p": None}, {"other": 1}, {"p": "y"}]
    columnar.write(path, kind="k", columns=("p",), rows=rows)
    with columnar.ColumnFile.open(path) as handle:
        assert handle.mask("p").tolist() == [True, False, False, True]
        assert handle.texts("p") == ["x", None, None, "y"]
        # 两条读数**逐位相同**：槽位 1（None）与槽位 2（整行缺列）不可区分
        assert handle.mask("p")[1] == handle.mask("p")[2]
        assert handle.texts("p")[1] is handle.texts("p")[2] is None


# ============================================================================
# 4. 坏文件必须 `Corrupt`（每格一条）
# ============================================================================


def _split(raw: bytes) -> tuple[dict, list]:
    """把一份好文件切成 (manifest, [data0, mask0, data1, mask1, ...])。"""
    assert raw.startswith(columnar.MAGIC)
    end = raw.index(b"\n", len(columnar.MAGIC))
    manifest = json.loads(raw[len(columnar.MAGIC):end].decode("utf-8"))
    base = end + 1
    parts: list[bytes] = []
    for item in manifest["columns"]:
        start = base + int(item["data_offset"])
        parts.append(raw[start:start + int(item["data_length"])])
        mask_start = base + int(item["mask_offset"])
        parts.append(raw[mask_start:mask_start + int(item["mask_length"])])
    return manifest, parts


def _rebuild(manifest: dict, parts: list) -> bytes:
    head = (columnar.MAGIC
            + json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            + b"\n")
    return head + b"".join(parts)


def _good_parts(tmp_path) -> tuple[dict, list]:
    """一份**好**文件：3 行，`n` 是 int64、`s` 是 text（偏移表 4 项：0/1/3/6）。"""
    path = tmp_path / "good.cols"
    columnar.write(path, kind="answer", columns=("n", "s"),
                   rows=[{"n": 1, "s": "a"}, {"n": 2, "s": "bb"}, {"n": 3, "s": "ccc"}])
    return _split(path.read_bytes())


def _expect_corrupt(path) -> None:
    with pytest.raises(columnar.Corrupt):
        columnar.ColumnFile.open(path).close()


def test_merging_row_chunks_equals_one_whole_write(tmp_path):
    """按行区间建三片再 merge，与**一次整段写**逐列逐值相同（含文本偏移表与掩码）。

    红：merge 忘了平移文本偏移表 / 掩码没接上 / 某列类型跨片不同却硬拼 ⇒ 这里立刻分家，
    或者抛 TypeMismatch 而用例要求它成功。
    """
    rows = [
        {"n": 1, "s": "甲", "b": True},
        {"n": 2, "s": None, "b": False},
        {"n": None, "s": "乙", "b": None},
        {"n": 4, "s": "", "b": True},
        {"s": "丁"},
        {"n": 6, "s": "戊", "b": False},
    ]
    columns = ("n", "s", "b")
    whole = tmp_path / "whole.cols"
    columnar.write(whole, kind="k", columns=columns, rows=rows)

    parts = []
    for index, (start, end) in enumerate(((0, 2), (2, 5), (5, 6))):
        piece = tmp_path / f"part{index}.cols"
        columnar.write(piece, kind="k", columns=columns, rows=rows[start:end])
        parts.append(piece)
    merged = tmp_path / "merged.cols"
    columnar.merge(parts, merged, kind="k")

    with columnar.ColumnFile.open(whole) as left, columnar.ColumnFile.open(merged) as right:
        assert left.n_rows == right.n_rows == len(rows)
        for name in columns:
            assert left.type_of(name) == right.type_of(name), name
            if left.type_of(name) in ("text", "json"):
                assert left.texts(name) == right.texts(name), name
            else:
                assert left.array(name).tolist() == right.array(name).tolist(), name
            assert left.mask(name).tolist() == right.mask(name).tolist(), name


def test_merging_chunks_whose_types_disagree_says_so(tmp_path):
    """同一列在两片里类型不同（前片全是整数、后片全是字符串）⇒ TypeMismatch，不硬拼。

    红：merge 按第一片的类型去解释第二片的字节 ⇒ 读出来是垃圾数字，而**不报错**。
    """
    first = tmp_path / "a.cols"
    second = tmp_path / "b.cols"
    columnar.write(first, kind="k", columns=("v",), rows=[{"v": 1}, {"v": 2}])
    columnar.write(second, kind="k", columns=("v",), rows=[{"v": "x"}, {"v": "y"}])
    with pytest.raises(columnar.TypeMismatch):
        columnar.merge([first, second], tmp_path / "c.cols", kind="k")


def test_a_file_without_the_magic_is_corrupt(tmp_path):
    """魔数不对 ⇒ `Corrupt`。

    红：`open()` 不比对 `SDBCOL1` ⇒ 这里拿到句柄而不抛（坏文件被当成好的读）。
    """
    manifest, parts = _good_parts(tmp_path)
    raw = _rebuild(manifest, parts)
    path = tmp_path / "bad-magic.cols"
    path.write_bytes(b"XDBCOL1\n" + raw[len(columnar.MAGIC):])
    _expect_corrupt(path)


def test_a_manifest_that_is_not_json_is_corrupt(tmp_path):
    """manifest 不是 JSON ⇒ `Corrupt`。

    红：`json.loads` 的异常被吞掉/不转成 `Corrupt` ⇒ 调用方接不住，一条坏缓存把整条命令打死。
    """
    _, parts = _good_parts(tmp_path)
    path = tmp_path / "bad-json.cols"
    path.write_bytes(columnar.MAGIC + b"{not json" + b"\n" + b"".join(parts))
    _expect_corrupt(path)


def test_a_manifest_without_columns_is_corrupt(tmp_path):
    """manifest 缺 `columns` ⇒ `Corrupt`（不是 `KeyError`）。

    红：形状检查漏掉 ⇒ 这里抛的是 `KeyError`，`columnar_cache` 的 `except Exception`
    虽然接得住，但调用方自己 `open()` 时看到的是"崩了"而不是"这份文件不能用"。
    """
    _, parts = _good_parts(tmp_path)
    head = json.dumps({"kind": "answer", "n_rows": 3}).encode("utf-8")
    path = tmp_path / "no-columns.cols"
    path.write_bytes(columnar.MAGIC + head + b"\n" + b"".join(parts))
    _expect_corrupt(path)


def test_a_segment_past_the_end_of_the_file_is_corrupt(tmp_path):
    """某段 `data_offset + data_length` 越界 ⇒ `Corrupt`。

    红：越界检查漏掉 ⇒ `_slice` 切出一段短的 `memoryview`，`np.frombuffer` 要么报
    "buffer is smaller than requested size"（不是 `Corrupt`），要么读进**别的列的字节**。
    """
    manifest, parts = _good_parts(tmp_path)
    damaged = json.loads(json.dumps(manifest))
    damaged["columns"][0]["data_length"] += 1_000_000
    path = tmp_path / "out-of-bounds.cols"
    path.write_bytes(_rebuild(damaged, parts))
    _expect_corrupt(path)


def test_a_mask_whose_length_is_not_n_rows_is_corrupt(tmp_path):
    """`mask_length != n_rows` ⇒ `Corrupt`。

    红：宽度检查里的掩码那一条删掉 ⇒ `mask()` 返回一个短数组，`mask[index]` 在尾部
    `IndexError`（不是 `Corrupt`），或者与值数组**错位**——最坏的那种：不报错、全错一行。
    """
    manifest, parts = _good_parts(tmp_path)
    damaged = json.loads(json.dumps(manifest))
    damaged["columns"][0]["mask_length"] -= 1
    path = tmp_path / "short-mask.cols"
    path.write_bytes(_rebuild(damaged, parts))
    _expect_corrupt(path)


def test_an_int64_column_whose_length_is_not_eight_bytes_per_row_is_corrupt(tmp_path):
    """`int64` 列长度不是 `8 × n_rows` ⇒ `Corrupt`（文件被截断的样子）。

    红：那条宽度检查删掉 ⇒ `np.frombuffer(dtype="<i8")` 在非 8 倍长度上抛
    `ValueError: buffer size must be a multiple of element size`；长度是 8 的倍数但少一行时
    **不报错**，值整列错位。
    """
    manifest, parts = _good_parts(tmp_path)
    damaged = json.loads(json.dumps(manifest))
    damaged["columns"][0]["data_length"] -= 8
    path = tmp_path / "short-int64.cols"
    path.write_bytes(_rebuild(damaged, parts))
    _expect_corrupt(path)


def test_a_text_offset_table_whose_last_entry_disagrees_is_corrupt(tmp_path):
    """文本列偏移表**末项**与文本区长度不等 ⇒ `Corrupt`。

    红：末项校验删掉 ⇒ `texts()` 按错的末项切最后一行：`UnicodeDecodeError`（半个汉字）
    或者**悄悄少切/多切几个字节**，读出一个不像错的错值。
    """
    manifest, parts = _good_parts(tmp_path)
    data = bytearray(parts[2])                       # 第 2 列（`s`）的 data
    last = int(manifest["n_rows"]) * 4               # 末项在偏移表里的字节位置
    data[last:last + 4] = (int.from_bytes(data[last:last + 4], "little") + 1).to_bytes(4, "little")
    damaged = list(parts)
    damaged[2] = bytes(data)
    path = tmp_path / "bad-last-offset.cols"
    path.write_bytes(_rebuild(manifest, damaged))
    _expect_corrupt(path)


def test_a_text_offset_table_that_goes_backwards_is_corrupt(tmp_path):
    """偏移表**非单调**（末项仍然对）⇒ `Corrupt`。

    红：单调性检查删掉 ⇒ `texts()` 用 `offsets[i] > offsets[i+1]` 切出空串/乱序片段，
    一行中文变成一行空文本——**不报错**，统计出来的文本长度全错。
    """
    manifest, parts = _good_parts(tmp_path)
    data = bytearray(parts[2])
    second = int.from_bytes(data[4:8], "little")     # offsets[1] = 1
    third = int.from_bytes(data[8:12], "little")     # offsets[2] = 3
    data[4:8] = third.to_bytes(4, "little")          # ⇒ [0, 3, 1, 6]：末项仍对，中间回头
    data[8:12] = second.to_bytes(4, "little")
    damaged = list(parts)
    damaged[2] = bytes(data)
    path = tmp_path / "backwards-offsets.cols"
    path.write_bytes(_rebuild(manifest, damaged))
    _expect_corrupt(path)


# ============================================================================
# 5. 缓存层（`columnar_cache`）
# ============================================================================


@pytest.fixture
def small_store(tmp_path):
    """`tmp_path` 里现建的小库（三个用户）——**不碰** `_scratch/*`。"""
    store = create_multimodel_store(tmp_path / "mm", embedding=HashingEmbedding(DIM))
    for index in range(3):
        store.put_row(EntityKey("user", uid(index)),
                      {"url_token": f"u{index}", "name": f"名{index}", "headline": ""})
    yield store
    store.close()
    columnar_cache.purge(store)


def _src_root() -> Path:
    """当前 `sentidb` 是从哪个目录 import 的（反向自检时把同一份路径传给子进程）。"""
    return Path(columnar.__file__).resolve().parents[2]


_CHILD = """
import json, sys
from pathlib import Path
from sentidb import columnar_cache
from sentidb.multimodel import MultiModelStore

def listing(store):
    root = columnar_cache._root(store)
    return sorted(str(item) for item in root.glob("*.cols")) if root.exists() else []

store = MultiModelStore(Path(sys.argv[1]), recover="report")
try:
    kind = sys.argv[2]
    out = {"enabled": columnar_cache.enabled()}
    out["rows_in"] = int(store.rows_in(kind))
    out["live_rows"] = int(store.live_rows(kind))
    out["payloads"] = sum(1 for _ in store.iter_row_payloads(kind))
    # 临时目录是按 `store_id` 共享的（同一台机器上别的进程也可能在用它），所以**只看
    # 这一次调用前后差了什么**，不断言"目录里一共几个文件"。
    out["files_before"] = listing(store)
    handle = columnar_cache.column_file(store, kind)
    out["has_handle"] = handle is not None
    out["n_rows"] = None if handle is None else int(handle.n_rows)
    out["files_after"] = listing(store)
    if handle is not None:
        handle.close()          # Windows：mmap 还开着时删不掉，先关再 purge
    columnar_cache.purge(store)
    out["survivors_after_purge"] = [name for name in out["files_after"]
                                    if Path(name).exists()]
    print(json.dumps(out))
finally:
    store.close()
"""


def _run_child(store, kind: str = "answer", **extra_env) -> dict:
    """起一个**没有 pytest** 的子进程（列式旁路在那边才是开的），把读数带回来。"""
    env = {key: value for key, value in os.environ.items()
           if key not in {columnar_cache.PYTEST_ENV, columnar_cache.DISABLE_ENV}}
    env["PYTHONPATH"] = str(_src_root())
    env.update(extra_env)
    done = subprocess.run([sys.executable, "-c", _CHILD, str(store), kind],
                          cwd=ROOT, capture_output=True, text=True, env=env)
    assert done.returncode == 0, f"子进程失败：{done.stderr}"
    return json.loads(done.stdout)


@pytest.mark.skipif(not REAL_STORE.is_dir(),
                    reason="没有 _scratch/zone500bge/mm 就跳过（本机夹具，不在版本库里）")
def test_the_real_fixture_yields_a_handle_over_its_live_rows():
    """真库：拿到句柄、`n_rows` 与行流同源；`purge(store)` 把那份派生文件**真删掉**。

    红：`column_file` 恒返回 None / `n_rows` 拿错口径 / `purge` 变空操作——任一条都让
    这里的读数对不上。实测（本机夹具）`answer`：rows_in 684 = live 684 = 载荷 684（无墓碑）。
    """
    got = _run_child(REAL_STORE, **{columnar_cache.FORCE_ENV: "1"})   # 放开规模闸
    assert got["enabled"] is True, "子进程里没有 pytest，这条旁路该是开的"
    assert got["has_handle"] is True, "真库上该拿到一份列式文件"
    assert got["n_rows"] == got["payloads"], "列存的行数必须与建它时消费的行流逐行相同"
    assert got["n_rows"] == got["live_rows"] == got["rows_in"], \
        "这个夹具没有墓碑 ⇒ 三种口径应当相等（有墓碑时见 test_the_columnar_snapshot_…）"
    assert got["n_rows"] > 0
    assert got["files_after"], "调过 column_file 之后，临时目录里该有这份派生文件"
    assert got["survivors_after_purge"] == [], "purge(store) 该把这份派生文件真删掉"


@pytest.mark.skipif(not REAL_STORE.is_dir(),
                    reason="没有 _scratch/zone500bge/mm 就跳过（本机夹具，不在版本库里）")
def test_the_disable_env_closes_the_whole_path():
    """`SENTIDB_NO_COLUMNAR=1` ⇒ `enabled()` 假、`column_file` 返回 None、一个文件都不落。

    对照：同一个子进程、不给这个变量时**拿到句柄**（否则"恒返回 None"的实现也能过）。
    红：`enabled()` 里删掉 `DISABLE_ENV` 那两行 ⇒ 带变量那次照样建出一份 `.cols`。
    """
    off = _run_child(REAL_STORE, **{columnar_cache.DISABLE_ENV: "1"})
    assert off["enabled"] is False
    assert off["has_handle"] is False
    assert off["files_after"] == off["files_before"], "关掉的旁路不该建任何文件"

    on = _run_child(REAL_STORE, **{columnar_cache.FORCE_ENV: "1"})
    assert on["enabled"] is True and on["has_handle"] is True


def test_a_small_store_is_left_alone_until_it_is_big_enough(small_store, monkeypatch):
    """规模闸：小库**默认不建**列存（建它 2.2 s、省下约 1 s，纯亏），强制才建。

    红：把 _big_enough() 从两条入口删掉 ⇒ 21 万行那个量级的库也会建列存，
    mm-stats 冷跑实测 +17%（见 columnar_cache 里那张表）。
    """
    monkeypatch.setattr(columnar_cache, "enabled", lambda: True)
    monkeypatch.delenv(columnar_cache.FORCE_ENV, raising=False)
    assert columnar_cache._big_enough(small_store) is False
    assert columnar_cache.column_file(small_store, "user") is None, "小库默认不该建"
    root = columnar_cache._root(small_store)
    assert not (root.exists() and any(root.glob("*.cols")))

    monkeypatch.setenv(columnar_cache.FORCE_ENV, "1")
    assert columnar_cache._big_enough(small_store) is True
    handle = columnar_cache.column_file(small_store, "user")
    assert handle is not None, "强制开之后必须真建出来"
    handle.close()
    columnar_cache.purge(small_store)


def test_the_columnar_path_is_always_off_inside_pytest(small_store):
    """pytest 里 `enabled()` 恒假、`column_file` 恒 None、临时目录里一个 `.cols` 都不多。

    红：`enabled()` 里删掉 pytest 两道闸（`PYTEST_CURRENT_TEST` / `"pytest" in sys.modules`）
    ⇒ 这里拿到句柄、临时目录里多出 `user-*.cols`，而测试 monkeypatch 过的行段读口
    会与这份"另一条快照"并存，把"改坏了"掩盖成"看起来一样"。
    """
    assert columnar_cache.enabled() is False
    assert columnar_cache.column_file(small_store, "user") is None
    root = columnar_cache._root(small_store)
    assert not (root.exists() and any(root.glob("*.cols")))


def test_the_columnar_snapshot_counts_live_rows_not_tombstones(monkeypatch, small_store):
    """口径：列存的行 = `iter_row_payloads` = **活行**（墓碑跳过）≠ `rows_in`（含墓碑）。

    红：建文件那段从 `iter_row_payloads` 换成含墓碑的读口 ⇒ `n_rows` 变 3、被删的
    `u1` 也回到 `texts()` 里（墓碑行"复活"，而两份投影就此分家）。
    """
    monkeypatch.setattr(columnar_cache, "enabled", lambda: True)
    monkeypatch.setattr(columnar_cache, "_big_enough", lambda store: True)
    assert small_store.rows_in("user") == 3
    assert small_store.delete_many([EntityKey("user", uid(1))]) == [1]
    assert small_store.rows_in("user") == 3, "`rows_in` 含已墓碑的行（墓碑不改行号空间）"
    assert small_store.live_rows("user") == 2

    handle = columnar_cache.column_file(small_store, "user")
    assert handle is not None
    try:
        assert handle.n_rows == small_store.live_rows("user") == 2
        assert handle.n_rows != small_store.rows_in("user"), \
            "列存不含墓碑行——这是实现的实测口径（见本文件模块 docstring）"
        assert handle.texts("url_token") == ["u0", "u2"], "被删的 u1 不该出现在列存里"
    finally:
        handle.close()


def test_purge_removes_the_columnar_file_of_that_store(monkeypatch, small_store):
    """`purge(store)` 把这一份派生文件真删掉（目录一起没）。

    红：`purge` 变成空操作 / 删错目录 ⇒ 这里文件还在，坏缓存永远清不掉。
    """
    monkeypatch.setattr(columnar_cache, "enabled", lambda: True)
    monkeypatch.setattr(columnar_cache, "_big_enough", lambda store: True)
    handle = columnar_cache.column_file(small_store, "user")
    assert handle is not None
    root = columnar_cache._root(small_store)
    assert list(root.glob("*.cols")), "该建出一份列式文件"
    handle.close()
    columnar_cache.purge(small_store)
    assert not root.exists(), f"purge(store) 之后 {root} 还活着"
