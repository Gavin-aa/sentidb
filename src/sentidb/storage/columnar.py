"""列式段文件：**按列**存一份 `kind` 的全部行，供"过全表"的命令做 numpy 聚合。

## 它解决的是什么

行段（`<kind>.rows`）是**逐行 JSON**：读任何一列都要把整行解成 dict。大库 210,106 行、
`answer.rows` 单行 8.6 KB ⇒ `mm-profile` 冷跑 6.8 s 里有一半是"解 JSON + 在纯 Python 里
过 710 万个值"。列式把同一列的值攒在一起：统计一列只碰那一列，而且能直接进 numpy。

## 它是**派生结构**，不是事实来源

行段永远是事实；本模块只写"从行段算出来的一份按列快照"。调用方（`columnar_cache`）
负责校验它跟当前提交点对得上；对不上就重算、坏文件就丢——**绝不拿它当真相**。

## 文件格式（`SDBCOL1`）

```
b"SDBCOL1\n"                    ← 魔数（版本就在里面）
<manifest 一行 JSON>\n           ← n_rows / 列清单（名字、类型、每段偏移与长度）
<数据区>                        ← 各列的字节，按 manifest 里的偏移切片
```

* **类型**：`int64` / `float64` / `bool` / `text` / `json`。
  - `int64`：整数列（**要求每个值都能精确装进 int64**，否则退 `float64` 或 `json`）；
  - `float64`：数值列（含 `1.5` 这种；整数若不都能精确表示成 double 就退 `json`）；
  - `bool`：整列都是 `true/false`（**`bool` 不当 int** —— profile 的类型标签要靠它）；
  - `text`：整列都是字符串（UTF-8）；
  - `json`：其余一切（嵌套对象 / 数组 / 混合类型）——逐值 `json.dumps`，读时 `json.loads`。
* **缺失与 `None`**：每个值槽位配一个**掩码字节**（1 = 有值且非 `None`）。
  ⚠️ "这一行没有这一列"与"这一列是 `None`"在这里**合并**成同一个掩码 0 ——
  这与 `mmcmd.profile._scan_kind` / `optimizer.stats._kind_histograms` 的口径**逐条相同**
  （它们都只看"非 None 的值"）。**需要区分这两件事的读口请走行段**，本模块不服务它们。
* **文本列**：`u32` 偏移表（`n_rows + 1` 项，末项 = 字节总长）+ UTF-8 字节；掩码 0 的行
  偏移不前进（长度 0）。
* 所有整数都是**小端**；`u32` 偏移意味着单列文本总量上限 4 GB（真库远低于此）。

## 读的一侧只做三件事：`array` / `texts` / `mask`

不提供"按行取整行"的口——那是行段的活。**只有列**。

## 校验（`ColumnFile.open` 会做的）

魔数、manifest 是 JSON、每段偏移落在文件内、`n_rows × 元素宽度` 与段长度自洽、
偏移表单调不减、末项与文本区长度相等。任何一条不满足 ⇒ `Corrupt`
（调用方据此丢掉这份派生文件、退回行段）。
"""
from __future__ import annotations

import json
import struct
from array import array as _array
from pathlib import Path

import numpy as np

MAGIC = b"SDBCOL1\n"
#: 掩码：一行一字节。位图能省 8 倍空间，但"读一行要不要解释位运算"会让每条判据都变脆。
MASK_DTYPE = np.dtype("u1")
INT64 = np.dtype("<i8")
FLOAT64 = np.dtype("<f8")
BOOL = np.dtype("u1")
OFFSET = np.dtype("<u4")

TYPES = ("int64", "float64", "bool", "text", "json")


class Corrupt(ValueError):
    """这份列式文件不能用（魔数/长度/偏移任一不自洽）。调用方应丢掉它并退回行段。"""


def _choose_type(values: list) -> str:
    """这一列该按哪种类型存：**只看有效值**（掩码 0 的不参与判定）。

    判据顺序就是"最省又最不会失真"的顺序：先整数、再浮点（**只在能精确表示时**）、
    再布尔、再文本，都不行就 `json`（永远正确，只是慢）。`bool` 必须排在 `int64` 前
    判断——`isinstance(True, int)` 为真，混进整数列会让 profile 的类型标签从 bool 变 number。
    """
    if not values:
        return "bool"                      # 全空：随便选一个定长类型，占位用
    if all(type(item) is bool for item in values):
        return "bool"
    if all(type(item) is int for item in values):
        if all(-(2 ** 63) <= item < 2 ** 63 for item in values):
            return "int64"
        return "json"                      # 超 int64：不截断、不转浮点，原样存 JSON
    if all(type(item) in (int, float) for item in values):
        # double 只有 53 位尾数：有任何一个整数装不下就整体退 json（宁慢不失真）
        if all(type(item) is float or abs(item) < 2 ** 53 for item in values):
            return "float64"
        return "json"
    if all(type(item) is str for item in values):
        return "text"
    return "json"


def write(path: Path, *, kind: str, columns, rows) -> dict:
    """把 `rows`（**已解好的 dict**）按列写进 `path`；返回 manifest（给调用方做校验用）。

    `columns` 决定列的**顺序与集合**（与 `schema.json` 里那张表一致）：行里没有的列整列
    掩码 0；行里的**额外键**（schema 没有的）被丢掉——与 `_scan_kind(rows, columns)` 的
    口径相同（它也只认 `columns`）。

    内存：一次把整列攒在 Python list 里再落盘。大库一个 kind 最多 12.6 万值 × 34 列，
    实测峰值 < 200 MB；10× 规模请按 kind 分批调用（本模块不管分批，调用方管）。
    """
    columns = tuple(str(name) for name in columns)
    buckets: dict[str, list] = {name: [] for name in columns}
    valid: dict[str, list] = {name: [] for name in columns}
    n_rows = 0
    for row in rows:
        n_rows += 1
        for name in columns:
            value = row.get(name)
            ok = value is not None
            valid[name].append(1 if ok else 0)
            buckets[name].append(value if ok else None)

    parts = []
    for name in columns:
        values = [item for item, ok in zip(buckets[name], valid[name]) if ok]
        chosen = _choose_type(values)
        parts.append((name, chosen, _encode(chosen, buckets[name], valid[name]),
                      bytes(valid[name])))
    return assemble(path, kind=kind, n_rows=n_rows, parts=parts)


def assemble(path: Path, *, kind: str, n_rows: int, parts) -> dict:
    """把**已经编好的列**按格式落盘。`parts` 是 `[(列名, 类型, 数据字节, 掩码字节), …]`。

    单独抽出来是为了"按行区间并行建、再由父进程拼接"（`merge`）：那时各列的数据已经在
    子进程里编好了，父进程只需要把字节按顺序摆进一个文件，不必再把值解成 Python 对象。
    """
    manifest: dict = {"kind": str(kind), "n_rows": int(n_rows), "columns": []}
    blobs: list[bytes] = []
    offset = 0
    for name, chosen, payload, mask in parts:
        if len(mask) != int(n_rows):
            raise ValueError(f"列 {name} 的掩码 {len(mask)} B 与 n_rows {n_rows} 不等")
        manifest["columns"].append({
            "name": name, "type": chosen,
            "data_offset": offset, "data_length": len(payload),
            "mask_offset": offset + len(payload), "mask_length": len(mask),
        })
        blobs.append(payload)
        blobs.append(mask)
        offset += len(payload) + len(mask)
    head = MAGIC + json.dumps(manifest, ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8") + b"\n"
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "wb") as stream:
        stream.write(head)
        for blob in blobs:
            stream.write(blob)
    tmp.replace(path)
    manifest["header_length"] = len(head)
    return manifest


class TypeMismatch(ValueError):
    """同一列在不同行区间里被判成了不同类型（例如前半是字符串、后半是数字）。

    这时**不能**拼接（拼出来的文件读侧会解错），调用方要退回"整段串行建一份"。
    """


def merge(paths, out_path, *, kind: str) -> dict:
    """把同一个 kind 的若干**行区间**列存文件按顺序拼成一份。

    纯字节拼接：定长列直接 `np.concatenate`（C 层），文本列把偏移表整体平移后接上字节。
    **不重新解析任何值**——这一条是"按行区间并行建"能省钱的全部理由。

    任何一处对不上（列集合不同、某列类型不同、行数对不上）⇒ 抛 `TypeMismatch` /
    `Corrupt`，调用方退回串行建（结果一样，只是慢）。
    """
    handles = [ColumnFile.open(item) for item in paths]
    try:
        if not handles:
            raise Corrupt("没有可拼接的列存文件")
        columns = handles[0].columns
        n_rows = 0
        parts = []
        for other in handles:
            if other.columns != columns:
                raise TypeMismatch(
                    f"行区间的列集合不一致：{columns} vs {other.columns}")
            n_rows += other.n_rows
        for name in columns:
            types = {other.type_of(name) for other in handles}
            if len(types) != 1:
                raise TypeMismatch(f"列 {name} 在不同行区间里被判定成不同类型：{sorted(types)}")
            kind_of = types.pop()
            payload, mask = _merge_column(handles, name, kind_of)
            parts.append((name, kind_of, payload, mask))
        return assemble(out_path, kind=kind, n_rows=n_rows, parts=parts)
    finally:
        for other in handles:
            other.close()


def _merge_column(handles, name: str, kind_of: str) -> tuple[bytes, bytes]:
    """拼接一列：返回 `(数据字节, 掩码字节)`。"""
    if kind_of in ("int64", "float64"):
        chunks = [handle.array(name) for handle in handles]
        values = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        masks = [handle.mask(name).astype(MASK_DTYPE) for handle in handles]
        return values.tobytes(), np.concatenate(masks).tobytes()
    if kind_of == "bool":
        return (b"".join(bytes(item.array(name)) for item in handles),
                b"".join(item.mask(name).astype(MASK_DTYPE).tobytes() for item in handles))
    # text / json：偏移表整体平移，再拼字节
    offsets_out: list[int] = [0]
    blobs: list[bytes] = []
    base = 0
    for handle in handles:
        item = handle._by_name[name]                    # 同一个类的私有表，就地取边界
        data = bytes(handle._slice(item, "data"))
        need = (handle.n_rows + 1) * 4
        offsets = np.frombuffer(data, dtype=OFFSET, count=handle.n_rows + 1)
        for index in range(1, handle.n_rows + 1):
            offsets_out.append(base + int(offsets[index]))
        blob = data[need:]
        blobs.append(blob)
        base += len(blob)
    offsets_bytes = np.array(offsets_out, dtype=OFFSET).tobytes()
    masks = b"".join(item.mask(name).astype(MASK_DTYPE).tobytes() for item in handles)
    return offsets_bytes + b"".join(blobs), masks


def _encode(kind: str, values: list, valid: list) -> bytes:
    """把一列（含掩码 0 的槽位）编成字节。掩码 0 的槽位在定长类型里写 0、文本里写空串。"""
    if kind == "int64":
        numbers = np.array([item if ok else 0 for item, ok in zip(values, valid)],
                           dtype=INT64)
        return numbers.tobytes()
    if kind == "float64":
        numbers = np.array([item if ok else 0.0 for item, ok in zip(values, valid)],
                           dtype=FLOAT64)
        return numbers.tobytes()
    if kind == "bool":
        return bytes(1 if (ok and item) else 0 for item, ok in zip(values, valid))
    texts = []
    for item, ok in zip(values, valid):
        if not ok:
            texts.append("")
        elif kind == "text":
            texts.append(item)
        else:
            texts.append(json.dumps(item, ensure_ascii=False, sort_keys=True))
    offsets = _array("I", [0])
    total = 0
    for text in texts:
        total += len(text.encode("utf-8"))
        offsets.append(total)
    body = b"".join(text.encode("utf-8") for text in texts)
    return offsets.tobytes() + body


class ColumnFile:
    """一份列式段文件的**只读**句柄（数据走 `mmap` + `np.frombuffer`，**不整份读进内存**）。"""

    def __init__(self, path: Path, mapping, manifest: dict, base: int) -> None:
        self.path = Path(path)
        self._map = mapping
        self._base = base                  # 数据区在 mmap 里的起点（manifest 之后）
        self.manifest = manifest
        self.kind = str(manifest["kind"])
        self.n_rows = int(manifest["n_rows"])
        self.columns = tuple(str(item["name"]) for item in manifest["columns"])
        self._by_name = {str(item["name"]): item for item in manifest["columns"]}

    # ---------------------------------------------------------------- 打开

    @classmethod
    def open(cls, path) -> "ColumnFile":
        """读魔数与 manifest，并把每段的边界校验一遍（不校验内容）。

        **用 `mmap` 而不是 `read_bytes()`**：`answer.cols` 现在是 74 MB，100× 时是 7.4 GB
        —— 整份读进内存既慢又会把内存打爆，而这里真正需要的只是"按偏移切一段"。
        """
        path = Path(path)
        with open(path, "rb") as stream:
            head = stream.read(1 << 20)            # manifest 远小于 1 MB
        if not head.startswith(MAGIC):
            raise Corrupt(f"不是列式段文件（魔数不对）：{path}")
        end = head.find(b"\n", len(MAGIC))
        if end < 0:
            raise Corrupt(f"列式段文件的 manifest 没有换行收尾：{path}")
        try:
            manifest = json.loads(head[len(MAGIC):end].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise Corrupt(f"列式段文件的 manifest 读不懂（{exc}）：{path}") from exc
        if not isinstance(manifest, dict) or "columns" not in manifest:
            raise Corrupt(f"列式段文件的 manifest 形状不对：{path}")
        import mmap

        stream = open(path, "rb")
        try:
            mapping = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
        finally:
            stream.close()
        base = end + 1
        body = len(mapping) - base
        for item in manifest["columns"]:
            for kind in ("data", "mask"):
                offset, length = int(item[f"{kind}_offset"]), int(item[f"{kind}_length"])
                if offset < 0 or length < 0 or offset + length > body:
                    mapping.close()
                    raise Corrupt(
                        f"列式段文件里 {item['name']}.{kind} 越界（offset={offset} "
                        f"length={length} 数据区 {body} B）：{path}")
        handle = cls(path, mapping, manifest, base)
        try:
            handle._check_widths()
        except BaseException:
            handle.close()
            raise
        return handle

    def _check_widths(self) -> None:
        """定长列的长度必须正好是 `n_rows × 宽度`；文本列的偏移表必须单调且末项对得上。"""
        for item in self.manifest["columns"]:
            name, kind = str(item["name"]), str(item["type"])
            data = self._slice(item, "data")
            mask = self._slice(item, "mask")
            if len(mask) != self.n_rows:
                raise Corrupt(
                    f"列式段文件里 {name} 的掩码有 {len(mask)} 字节，应该 {self.n_rows}"
                    f"（一行一字节）：{self.path}")
            if kind == "int64" and len(data) != self.n_rows * 8:
                raise Corrupt(f"{name} 是 int64 列，数据区该 {self.n_rows * 8} B，"
                              f"实际 {len(data)} B：{self.path}")
            if kind in ("float64",) and len(data) != self.n_rows * 8:
                raise Corrupt(f"{name} 是 float64 列，数据区该 {self.n_rows * 8} B，"
                              f"实际 {len(data)} B：{self.path}")
            if kind == "bool" and len(data) != self.n_rows:
                raise Corrupt(f"{name} 是 bool 列，数据区该 {self.n_rows} B，"
                              f"实际 {len(data)} B：{self.path}")
            if kind in ("text", "json"):
                need = (self.n_rows + 1) * 4
                if len(data) < need:
                    raise Corrupt(f"{name} 是 {kind} 列，偏移表要 {need} B，"
                                  f"实际只有 {len(data)} B：{self.path}")
                offsets = np.frombuffer(data, dtype=OFFSET, count=self.n_rows + 1)
                if offsets[-1] != len(data) - need:
                    raise Corrupt(
                        f"{name} 的偏移表末项 {int(offsets[-1])} 与文本区 "
                        f"{len(data) - need} B 不等：{self.path}")
                if self.n_rows and np.any(np.diff(offsets.astype(np.int64)) < 0):
                    raise Corrupt(f"{name} 的偏移表不是单调不减：{self.path}")

    # ---------------------------------------------------------------- 读

    def _slice(self, item: dict, part: str) -> memoryview:
        start = self._base + int(item[f"{part}_offset"])
        return memoryview(self._map)[start:start + int(item[f"{part}_length"])]

    def type_of(self, name: str) -> str:
        return str(self._by_name[str(name)]["type"])

    def mask(self, name: str) -> np.ndarray:
        """这一列哪些行"有值且非 `None`"（`bool` 数组，长度 = `n_rows`）。"""
        return np.frombuffer(self._slice(self._by_name[str(name)], "mask"),
                             dtype=MASK_DTYPE).astype(bool)

    def array(self, name: str) -> np.ndarray:
        """数值/布尔列的值（**掩码 0 的槽位是 0 / False**；要用请配 `mask()`）。

        文本列也能调：返回偏移表（`n_rows + 1` 项）。但通常你要的是 `texts()`。
        """
        item = self._by_name[str(name)]
        data = self._slice(item, "data")
        kind = str(item["type"])
        if kind == "int64":
            return np.frombuffer(data, dtype=INT64)
        if kind == "float64":
            return np.frombuffer(data, dtype=FLOAT64)
        if kind == "bool":
            return np.frombuffer(data, dtype=BOOL).astype(bool)
        return np.frombuffer(data, dtype=OFFSET, count=self.n_rows + 1)

    def texts(self, name: str) -> list:
        """文本/JSON 列的值（掩码 0 的槽位是 `None`；JSON 列逐值 `json.loads`）。"""
        item = self._by_name[str(name)]
        kind = str(item["type"])
        if kind not in ("text", "json"):
            raise ValueError(f"{name} 是 {kind} 列，不是文本列——用 `array()`")
        data = self._slice(item, "data")
        need = (self.n_rows + 1) * 4
        offsets = np.frombuffer(data, dtype=OFFSET, count=self.n_rows + 1)
        blob = bytes(data[need:])
        mask = self.mask(name)
        out: list = []
        for index in range(self.n_rows):
            if not mask[index]:
                out.append(None)
                continue
            piece = blob[int(offsets[index]):int(offsets[index + 1])].decode("utf-8")
            out.append(piece if kind == "text" else json.loads(piece))
        return out

    def close(self) -> None:
        if self._map is not None:
            try:
                self._map.close()
            except (BufferError, ValueError):
                pass                      # 还有 ndarray 视图活着：交给 GC
            self._map = None

    def __enter__(self) -> "ColumnFile":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
