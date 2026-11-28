"""缺陷（defect）的**唯一判据**：三条都只在这一支里算。

## 为什么是一个模块，而不是"筛选一处、读数一处"

界面上"点一个数进去看那一批"是最基本的信任动作；仪表盘说"悬空 831"、点进去筛出 1,240 行，
用户会以为系统坏了。所以判据只许有一份：`defect_sets()` 是**唯一**的实现，
`mm-info` 的读数与 `mm-relational --defect` 的筛选都调它。

## 三条判据（与既有读数同源）

| code | 判据 | 与谁同源 |
|---|---|---|
| `no_vector` | **可向量化**（`store.vector_text` 里注册过的 kind）的活行，没有活向量 | `mm-profile` 的 `missing_projection`（逐实体，目标用活行） |
| `dangling` | 该行**任一**声明外键（`FK_DECLARATIONS`）指向不存在的目标 | `mm-profile` 的 `dangling_fk`（逐列）——**行级是列级的并集**，两边用同一份声明与同一份活行目标集 |
| `multi_version` | 版本账里**出现超过一次**的键（= 被改过的条数） | 版本索引 `versions-by-key`（键 → 版本区间）；`mm-info` 的缺陷行读同一个数 |

⚠️ `multi_version` **不是**"行数 > 版本数"之类的推导：它数的是**键**，"有多少条东西被改过"。
一次扫描版本索引（`O(版本条目)`），不需要逐键 `history_of`。

## 一遍扫描（S-15 之后这一支的承重结构）

三条判据要的是**同一批活行**上的三样东西：

* `no_vector` 要每个可向量化 kind 的**活行键集**（再减去活向量键集）；
* `dangling` 要每个**声明了外键的列**在活行上的取值（再与目标 kind 的活行键集做差）；
* `multi_version` 不碰行段，只读版本索引。

所以 `_scan_rows()` **每个 kind 只扫一遍**，顺手把"键集"与"外键取值"一起收下来；三类缺陷
各扫一遍的话，中间夹一笔写入就会让两个数来自两个时刻，而"仪表盘那个数"与"筛出来的行数"
必须同源。目标键集同理**按 kind 取一次**，不是"每个外键值一次 `get_row`"。

`dangling` 的取值先按列堆成 `{值: [活行键, …]}`，扫描**结束**后才与目标键集做差：目标 kind
可能排在源 kind 后面，而"一遍"意味着不允许为了等目标集回头再扫第二遍。
"""
from __future__ import annotations

import json

from sentidb.mmcmd.profile import FK_DECLARATIONS
from sentidb.multimodel import ROW_SUFFIX
from sentidb import fastjson

#: 三个缺陷码（`--defect` 的取值；`dangling:<kind>.<column>` 是它的逐列细分）
CODES: tuple[str, ...] = ("no_vector", "dangling", "multi_version")

#: 身份列（`_row_payload` 写进行段的那一列；`all_rows` 的 `EntityKey` 也取它）
PK_COLUMN = "src_id"

#: 载荷尾部的身份锚点：`{"…":…,"src_id":<标量>}` 里 `src_id` 那一段（见 `_src_id_of`）
_PK_ANCHOR = b'"src_id":'

#: "这个 kind 一条活向量都没有"——`_no_vector` 做集合差时用的空集（不新建 dict 条目）
_NO_IDS: frozenset[str] = frozenset()

#: 外键声明表**只有一份**（`mmcmd.profile` 那份）：缺陷模块再抄一份，两边的"哪些列算外键"
#: 迟早分叉，而症状是"两个数不等"。
__all__ = ["CODES", "defect_sets", "counts", "dangling_columns"]


def defect_sets(store) -> dict:
    """三类缺陷的**键集**（`(kind, src_id 文本)`）——筛选与读数**都**调这一个函数。

    返回四个键：

    * `no_vector` / `dangling` / `multi_version`：`set[tuple[str, str]]`；
    * `dangling_by_column`：`dict[(kind, column)] -> set`，逐列明细（"到底是哪条外键在悬空"）。

    **活行只扫一遍**：`_scan_rows()` 一次给出三个 kind→键集、外键取值、首个活行的列集，
    三处判据都从这一份里取。
    """
    kinds = store.kinds()
    # ⚠️ **空 kind 一个字节都不碰**：`store.all_rows()` 会走 `_rows_of` 的
    # `create=not p.exists()`，在缺段的库上**懒建出 0 字节的 `<kind>.rows`**
    # （`mm-info` 的 R3 就是这个洞）。空 kind 本来也没有缺陷可数。
    # **目标集合必须每个 kind 都有一格**（空的给空集）：一个 0 活行的目标 kind 意味着
    # "指向它的每个非空外键都悬空"——那一格漏掉的话，`answer.question_id` 会被静默跳过
    # （缺陷数凭空少一半，而两边都读的是这个函数，所以"对拍"也发现不了）。
    live_ids: dict[str, set[str]] = {kind: set() for kind in kinds}
    fk_values, first_keys = _scan_rows(store, kinds, live_ids, _fk_columns_by_kind())
    # 活向量键集：`vector_live_rows()` 是**已缓存**的那一张（`_vector_live`），拿它做覆盖判断，
    # 而不是逐行 `has_vector`（那是每次一个索引查询 × 活行数）。
    covered = {(key.kind, str(key.src_id)) for key in store.vector_live_rows()}
    dangling, dangling_by_column = _dangling(live_ids, fk_values, first_keys)
    return {
        "no_vector": _no_vector(store, live_ids, covered),
        "dangling": dangling,
        "dangling_by_column": dangling_by_column,
        "multi_version": _multi_version(store),
    }


def counts(store) -> dict:
    """三类缺陷的**条数**（行级）——`mm-info` 的那一行与筛选用的是同一份 `defect_sets`。"""
    index = defect_sets(store)
    return {code: len(index[code]) for code in CODES}


def dangling_columns(index: dict) -> list[tuple[str, int]]:
    """逐列明细：`[("answer.author_id", 620), …]`（按条数降序，同数按列名）。"""
    items = [(f"{kind}.{column}", len(keys))
             for (kind, column), keys in index["dangling_by_column"].items() if keys]
    return sorted(items, key=lambda item: (-item[1], item[0]))


def _fk_columns_by_kind() -> dict[str, tuple[str, ...]]:
    """`FK_DECLARATIONS` 按**源 kind** 归并：扫描一个 kind 时该从行里取哪几列。

    归并只做一次（声明表是常量）：逐条声明各扫一遍源表的话，`answer` 那张表要读两遍。
    """
    grouped: dict[str, list[str]] = {}
    for kind, column, _target in FK_DECLARATIONS:
        columns = grouped.setdefault(kind, [])
        if column not in columns:
            columns.append(column)
    return {kind: tuple(columns) for kind, columns in grouped.items()}


def _scan_rows(store, kinds, live_ids: dict[str, set[str]],
               fk_columns: dict[str, tuple[str, ...]]):
    """**一遍**扫过每个有行段的 kind，收下三样东西。

    返回 `(外键取值, 首个活行的列集)`：

    * 外键取值：`{(kind, column): {值: [活行键, …]}}`——扫描结束才与目标键集做差
      （目标 kind 可能排在源 kind 后面，而"一遍"不许回头再扫）；
    * 首个活行的列集：与原实现"`column in 第一行`"同一条判定（声明里的列若这一行没有，
      这条声明就不算数），行号升序所以第一行就是 `column_rows[0]`。

    `live_ids` 原地填（调用方已按 `kinds` 建好每一格）：键集连"目标 kind 一个活行都没有"
    也要留下一格空集。

    ⚠️ 走 `_rows_of()` 之前先看段文件在不在：缺段 ⇒ 0 行，**一个字节都不建**（R3）。
    `preload()` 把整段一次读进来，之后按行号切片（逐行 `seek + read` 在 21 万行上是 42 万次
    系统调用）；墓碑判定用 `read()` 自己查的那一格墓碑集，判据与 `all_rows` / `fold` 同一条。
    `row_reads` 按行数加，与 `_row_at()` 的"取数动作"口径相同。

    ## 两条取键的路：要外键列的解整行，只要键的读尾部

    一个 kind 若要外键取值（`answer` / `article` / `pin` / `comment`），除了解整行没有别的
    办法。`user` / `question` 这种**只要键**的 kind 不必：`_row_payload()` 把身份写在载荷
    最后一个键上，`_src_id_of()` 从尾部即可取回，取不到才回落 `json.loads`。
    """
    fk_values: dict[tuple[str, str], dict[str, list[str]]] = {}
    first_keys: dict[str, set[str]] = {}
    for kind in kinds:
        if not (store.path / f"{kind}{ROW_SUFFIX}").is_file():
            continue                          # 缺段 ⇒ 0 活行（不建文件、不解析）
        segment = store._rows_of(kind)
        segment.preload()                     # 整段一次读：省掉逐行 pread
        payloads = segment._payloads          # `preload()` 的产物：行号 → 载荷
        dead = segment._tombstones            # `read()` 判墓碑用的就是这一格
        ids = live_ids[kind]
        columns = fk_columns.get(kind, ())
        if columns:
            # 每一列先拿到它自己的那一格（`{值: [活行键]}`）：逐行再 `setdefault` 一次键
            # 等于每行多一次哈希查找，而这张表只随声明变化。
            per_column = {column: fk_values.setdefault((kind, column), {})
                          for column in columns}
            for row_id, blob in enumerate(payloads):
                if row_id in dead:
                    continue                  # 墓碑行
                row = fastjson.loads(blob)
                src_id = str(row.get(PK_COLUMN))
                ids.add(src_id)
                if kind not in first_keys:
                    first_keys[kind] = set(row)
                for column, by_value in per_column.items():
                    value = row.get(column)
                    if value is not None:     # 空外键不是"悬空"（与逐列判据同一条）
                        by_value.setdefault(str(value), []).append(src_id)
        else:
            for row_id, blob in enumerate(payloads):
                if row_id in dead:
                    continue
                src_id = _src_id_of(blob)
                if src_id is None:            # 不是"身份在最后"那种形态 ⇒ 老实解整行
                    src_id = str(fastjson.loads(blob).get(PK_COLUMN))
                ids.add(src_id)
        store.row_reads += len(payloads)      # 与 `_row_at()` 同一条口径：读一行算一次取数
    return fk_values, first_keys


def _src_id_of(blob: bytes) -> str | None:
    """从载荷**尾部**取身份：`{"…":…,"src_id":<标量>}` 的最后一个键。

    识不出这种形态就返回 `None`（调用方回落 `json.loads`）——这是一个**只认一种写法**的
    快路，不是第二个 JSON 解析器：`user` 那种 12.6 万行的 kind 只需要键集，为它把 43 MB
    全部解成 dict 要多花约 0.5 s。

    三处锚点保证"取到的那一段确实是顶层最后一个键"：

    1. 取**最后一次**出现 `"src_id":` 的位置，且**载荷以 `}` 收尾**——身份是最后一个键时，
       它后面只剩"值 + 收尾括号"；
    2. 锚点前面（跳过 `json.dumps` 默认分隔符留下的空格）必须是 `,` 或 `{`（顶层键边界）：
       落在某个字符串值里的同名片段前面不会有这两种字节；
    3. 把这一段**真的**交给 `json.loads`（`{"src_id": …}`，十几字节），并要求解出来**只有
       一个键**。

    任何一条不成立（嵌套对象收尾、身份不在最后、值里有转义、数组载荷……）都落到 `None`，
    由调用方解整行——**慢，但不会错**。

    ## 切片快路（省掉第 3 步那一笔小 `json.loads`）

    大库 `user.rows` 12.6 万行实测：每行一次小 `json.loads` 是 294.8 ms，换成"引号之间
    切片"只要 113.3 ms（`_scratch/perf/probe11_srcid.py` 的对照：两种取法 0 行不同）。所以
    只在形态**恰好**是下面两种时，直接把字节读成字符串，**不解析 JSON**：

    * `"src_id":"<不含转义、不含引号、不含控制字节的串>"}` —— 取引号之间的字节，
      `decode("utf-8")`；
    * `"src_id":<非负整数>}` —— `int()` 一次。

    这两条之所以"不可能解错"，是因为在 JSON 里没有转义（`\\`）也没有控制字节的字符串，
    引号之间的字节**就是**解出来的那串字符；而非负整数（无前导零）的十进制写法与 `str()`
    的写法重合。快路成立时结果与 `json.loads` 那条路**逐字符相同**；只要有一丝不确定就
    落回第 3 步——**四条兜底**依次是：

    1. 形态门：首尾必须都是引号，且引号之间不许有 `"`、`\\`、`< 0x20` 的控制字节
       （后三类正是 `json.loads` 会改写或拒绝的写法）；
    2. `decode("utf-8")` 抛 `UnicodeDecodeError` ⇒ 落回；
    3. 数字门：只认 `isdigit()` 且无前导零（`-1` / `1.0` / `1e5` / `0123` 都落回）；
    4. `int()` 抛 `ValueError`（CPython 的 4300 位数字上限）⇒ 落回——那条路的 `json.loads`
       同样会抛，于是原路返回 `None`，两边仍然一致。
    """
    end = blob.rfind(_PK_ANCHOR)
    if end <= 0 or blob[-1:] != b"}":
        return None
    before = end - 1
    while before > 0 and blob[before] in b" \t":
        before -= 1
    if blob[before] not in b",{":
        return None
    rest = blob[end + len(_PK_ANCHOR):-1]
    if rest[:1] == b" " or rest[:1] == b"\t":     # `json.dumps` 默认分隔符 `": "`
        rest = rest.lstrip(b" \t")
    size = len(rest)
    if size >= 2 and rest[0] == 0x22 and rest[size - 1] == 0x22:
        # 快路①：`"…"`——引号之间的字节就是解出来的那串字符（无转义/无内嵌引号/无控制字节）
        inner = rest[1:-1]
        if 0x5C not in inner and 0x22 not in inner and not (inner and min(inner) < 0x20):
            try:
                return inner.decode("utf-8")
            except UnicodeDecodeError:
                pass
    elif rest.isdigit() and not (size > 1 and rest[0] == 0x30):
        # 快路②：非负整数——`str(int(x))` 与十进制写法重合（前导零不是合法 JSON，已排除）
        try:
            return str(int(rest))
        except ValueError:                        # 超过 4300 位数字：`int()` 的位数上限
            pass
    try:
        tail = json.loads(b"{" + blob[end:-1] + b"}")
    except ValueError:
        return None
    if len(tail) != 1:
        return None
    return str(tail.get(PK_COLUMN))


def _no_vector(store, live_ids: dict[str, set[str]],
               covered: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """可向量化的 kind 里，**活行没有活向量**的那些键。

    "可向量化"的判据是 `store.vector_text`（schema 里注册过向量文本列的那些 kind）——
    与 `mm-profile` 的 `missing_projection` 同一条（`user` 这类不注册的 kind 不算缺陷）。
    `covered` 是活向量键集（**一次**取好），不是逐行 `has_vector`。

    差值按 kind 走**集合差**（`ids - covered_of_kind`，C 里跑一遍），不是"每个活行键
    去 `covered` 里查一次"：这一支覆盖的是 8 万多条活行，而差出来的只有一千条。
    """
    registered = {str(kind) for kind in getattr(store, "vector_text", {})}
    covered_of_kind: dict[str, set[str]] = {}
    for kind, src_id in covered:
        covered_of_kind.setdefault(kind, set()).add(src_id)
    missing: set[tuple[str, str]] = set()
    for kind, ids in live_ids.items():
        if kind not in registered:
            continue
        for src_id in ids - covered_of_kind.get(kind, _NO_IDS):
            missing.add((kind, src_id))
    return missing


def _dangling(live_ids: dict[str, set[str]],
              fk_values: dict[tuple[str, str], dict[str, list[str]]],
              first_keys: dict[str, set[str]]):
    """声明外键指向**不存在的目标**（目标集合 = 目标 kind 的**活行** `src_id`）。

    返回 `(行级并集, 逐列明细)`。墓碑让目标"不存在"——"看得见的才能连"与"删掉了就断"
    是同一件事的两面（与 `mm-profile._integrity` 逐字同一条）。

    逐条声明取**已经收好的**那一列取值（`_scan_rows` 的产物），与目标键集做差；
    行级结果是列级结果的并集。
    """
    rows_out: set[tuple[str, str]] = set()
    by_column: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for kind, column, target in FK_DECLARATIONS:
        if kind not in first_keys or target not in live_ids:
            continue                          # 没有活行 / 库里没有这个目标 kind
        if column not in first_keys[kind]:
            continue                          # 这个 kind 的行里没有这一列
        targets = live_ids[target]
        bad: set[tuple[str, str]] = set()
        for value, src_ids in fk_values.get((kind, column), {}).items():
            if value not in targets:
                bad.update((kind, src_id) for src_id in src_ids)
        by_column[(kind, column)] = bad
        rows_out |= bad
    return rows_out, by_column


def _multi_version(store) -> set[tuple[str, str]]:
    """版本账里**出现超过一次**的键（"有多少条东西被改过"）。

    数的是**键**，不是版本行：一次扫描 `versions-by-key` 的区间表，
    `len(intervals) > 1` 即"这个键被写过不止一次"。与逐键 `history_of` 的结论一致，
    但不需要逐键展开区间。

    ⚠️ **已经载入过就别再载**：`_finish_open()` 开库时就调过一次 `_load_versions()`，
    而它每次都把两份账（`versions.log` + `versions-by-key.tsv`，生产库 12.8 MB）重新读一遍。
    同一份缓存再读一遍只是白花一次 I/O；`_forget_read_caches()` 会把它清成 `None`，
    那才是"该重读"的信号。

    ⚠️ 索引键里 `src_id` 那一段是**保序编码**（`_sort_key`：整数是 `"0031001"` 这种
    "位数前缀 + 数字"），不是行的原样文本 ⇒ 这里要**解回**原文（整数去掉前缀当十进制，
    文本原样），否则"多版本 1"在读数里对、`--defect multi_version` 却筛出 0 行。
    """
    if getattr(store, "_versions_by_key", None) is None:
        store._load_versions()                # 惰性缓存：开库没载过才载
    index = store._versions_by_key or {}
    return {(kind, _decode_sort_key(key_text))
            for (kind, key_text), intervals in index.items() if len(intervals) > 1}


def _decode_sort_key(text: str) -> str:
    """`_sort_key` 的逆：`"0031001"` → `"1001"`；文本（32 位 hex / 非纯数字）原样。

    位数前缀是三位十进制；`len(digits) == 前缀` 且后半全是数字 ⇒ 它是一个整数编码。
    """
    value = str(text)
    if len(value) > 3 and value[:3].isdigit():
        digits = value[3:]
        if len(digits) == int(value[:3]) and digits.isdigit():
            return str(int(digits))
    return value
