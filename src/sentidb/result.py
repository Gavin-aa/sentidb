"""`Result`：命令面「结果即制品」的**唯一**落盘口。依据 D-01（`docs/superpowers/decisions.md:17-131`）。

## 一句话

命令的"一片东西"落成 `<store>/.results/<NAME>.jsonl` + `<NAME>.jsonl.manifest.json`，
于是下一步能把它当成**行源**（`--from NAME`），而不是让人手抄 token。

## 为什么不造第二个 manifest 格式

manifest **就是** `sentidb.study/1`（`mmcmd/repro.py:104`）：`store` / `code` / `method` /
`result` 四段直接调 `mmcmd/repro.py:322-582` 的四个构造器**现算**，不在这里另算一遍。
收益是白拿一样东西：`mm-repro --check .results/<NAME>.jsonl` 立刻可用——`_manifest_path`
（`mmcmd/repro.py:1004-1006`）把档名钉成"产出物全名 + manifest 后缀"，所以本模块的
档名必须长成 `<NAME>.jsonl.manifest.json`（**不是** `<NAME>.manifest.json`）。
于是"这份结果是在第几版上算的"不是本模块编的字段，而是项目已有的核对命令。

另加两段 `rows` / `chain`：`_load_manifest` 只校验那四段是 dict（`repro.py:1122-1151`），
多出来的顶层键不报错 ⇒ 加段不影响 `mm-repro --check`。

## 行长什么样

flat（与 `mm-export` 的数据文件同形），`kind` / `src_id` **恒在**
（与 `mmcmd/exports.py:162` 的 `KIND_COLUMN` 同一条规矩），其余键 = 声明列 + 合成列：

    {"author_id": "…", "created_at": 1741…, "event_id": "9f2a…", "kind": "answer", "src_id": "1001"}

一行是一张**整齐的表**：每一行的键集相同（缺的格子写 `null`）——这是
`mm-repro --check` 的要求（`mmcmd/repro.py:482-491`），也是"制品能被核对"的前提。

键序是**字典序**，不是列序：JSONL 的 writer 只有一份（`mmcmd/exports.py:584` 的
`render_jsonl`，`sort_keys=True`），再写一份"按列序"的 writer 就是第二份真值。
**权威列序在 manifest 的 `rows.columns` 里**——读的人（与 `--from`）按它排，不按文件里的键序。

## 三种 origin：这份制品的行**是不是库里的实体**

| origin | 行的 key | 谁产 | 能喂给谁 |
|---|---|---|---|
| `rows` | 真的 `EntityKey` | 关系面 / 向量 / 图 / 事件 / 明细 | 全部 |
| `keys` | 真的 `EntityKey`（已解析的主码） | 换身份算子 | 全部 |
| `groups` | `GroupKey`（**不是** `EntityKey`，见下） | 分组面 | 只有分组与导出 |

`GroupKey` 不能换成 `EntityKey`：`identity._coerce_kind` 对不认识的 kind **当场报错**
（`identity.py:109-122`，那条"不认识的 kind 当场报错，不兜底"是故意的），
所以 `EntityKey("group", …)` 会抛 `ValueError`。而 `aggregate._Fold.step` 只用到
`key.kind` / `key.has_vector` / 可哈希三样（`mmcmd/aggregate.py:928-978`），`GroupKey` 够了。

## 读的五道闸（每道都必须响）

1. 名字合法 + 数据文件存在 —— 否则 **3**，消息列出已有的名字；
2. `manifest["schema"]` 是本模块认识的版本 —— 否则 **5**（与 `repro.py:1116-1121` 同一档：
   把 2 号当 1 号读，读出来的是另一份数据的读数）；
3. `manifest.store.head == store.head` —— 否则 **3**，消息给**两个数**（`--allow-stale` 才放）；
4. `origin == "rows"` 时，`rows.columns` 里每一列要么是某个 kind 的声明列、要么在
   `synthetic` 里 —— 否则 **5**（`groups` / `keys` 的列是**自描述**的：组的列是维度与度量名，
   键行的列是显示名，它们本来就不在 schema 里；对它们只校验"列名是字符串"）；
5. `origin` 在 `ORIGINS` 里 —— 否则 **5**。

## 写盘的纪律（四条）

1. **原子**：先写 `<NAME>.jsonl.tmp-<pid>` 再 `os.replace`；manifest **最后**落
   ⇒ "看得见 manifest" 就意味着 "jsonl 完整"；失败路径删掉 tmp，不留半成品。
2. **不静默覆盖**：目标任一文件已存在且没 `force` ⇒ **3**（与 `mm-snapshot` 的"目标非空"、
   `mm-export` 的"同名文件"同一取向）。
3. **读命令 + `--into` 就是自己声明要写盘**：本模块只往 `<store>/.results/` 写，
   而那个目录不在提交点里（`multimodel._tracked_names()` 是一张固定名字表）⇒
   不进 `commit.json`、不进 `verify()` 的缺口、不被 `mm-compact` 当孤儿尾巴、
   **也不进 `mm-snapshot`**（`multimodel.py:3190-3210` 只拷 schema + 已提交名字集）。
4. **不写审计**：与 `mm-export` / `mm-snapshot` 同一档（`mmcmd/exports.py:115-120`）。
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from sentidb.storage.segment_kind import UnsupportedFormat, UsageError

#: 制品住在库目录下的这个子目录（D-01 原文的 `<store>/.results/`）。
RESULTS_DIRNAME = ".results"

#: 数据文件的后缀。JSONL 一行一条记录。
DATA_SUFFIX = ".jsonl"

#: 档案后缀。**与 `mmcmd/repro.py:106` 同一条口径**：`<产出物全名> + ".manifest.json"`，
#: 所以档名是 `<NAME>.jsonl.manifest.json`——照 `mm-repro --check` 的读法长出来的，
#: 不是另起一个名字。
MANIFEST_SUFFIX = ".manifest.json"

#: 合成列：**不是** `schema.json` 声明的列，由某条命令现算出来挂在行上。
#: 这是全仓唯一一份（`mmcmd/exports.py:171-173` 从这里导入，不再自己维护一份）。
SYNTHETIC: tuple[str, ...] = ("score", "hop", "event_id", "subject_kind", "subject_id",
                              "group_key")

#: 行的身份列：恒在，且**不算**数据列（`mmcmd/exports.py:161-162` 同一条）。
IDENTITY_COLUMNS: tuple[str, ...] = ("kind", "src_id")

#: 三种来源。它们决定"这份制品的行是不是库里的实体"（见模块文档那张表）。
ORIGINS: tuple[str, ...] = ("rows", "groups", "keys")

#: 制品名：字母开头，之后字母/数字/`_`/`.`/`-`，至多 64 字。
#: **不许**出现路径分隔符、不许以 `.` 开头——`--from` 收的是名字，不是路径。
NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$"
_NAME_RE = re.compile(NAME_PATTERN)

#: 结果指纹按几位小数算。与 `mmcmd/repro.py:112` 的 `DEFAULT_SCORE_DIGITS` 同一个数
#: （它是"与屏幕上打的那个精度一致"的口径，本模块不另立一个）。
SCORE_DIGITS = 4


# ---------------------------------------------------------------- 小工具


def _cli():
    """延迟取 `cli`：本模块会被 `cli` 的 handler 反向 import，模块级 import 会成环。"""
    from sentidb import cli

    return cli


def _repro():
    """延迟取 `mmcmd.repro`：它模块级 import `cli`，反过来 import 会成环。"""
    from sentidb.mmcmd import repro

    return repro


def _exports():
    """延迟取 `mmcmd.exports`：它模块级 import 本模块的 `SYNTHETIC`（单向依赖）。"""
    from sentidb.mmcmd import exports

    return exports


def check_name(name) -> str:
    """名字闸：不合法 ⇒ **3**（这是用法错误，重试无用）。"""
    text = "" if name is None else str(name).strip()
    if not _NAME_RE.match(text):
        raise UsageError(
            f"制品名不合法：{name!r} —— 要字母开头，之后只能有字母/数字/`_`/`.`/`-`，"
            f"至多 64 字（`--from` 收的是**名字**，不是路径）")
    return text


def results_dir(store) -> Path:
    """`<store>/.results`（可能还不存在——本函数不建目录）。"""
    return Path(store.path) / RESULTS_DIRNAME


def data_path(store, name: str) -> Path:
    """`<store>/.results/<NAME>.jsonl`。"""
    return results_dir(store) / (check_name(name) + DATA_SUFFIX)


def manifest_path(store, name: str) -> Path:
    """`<store>/.results/<NAME>.jsonl.manifest.json`（`mm-repro --check` 认的那个名字）。"""
    return results_dir(store) / (check_name(name) + DATA_SUFFIX + MANIFEST_SUFFIX)


def list_results(store) -> tuple[str, ...]:
    """已有的制品名（字典序）。目录不在 ⇒ `()`——**"还没有"不是错**。"""
    directory = results_dir(store)
    if not directory.is_dir():
        return ()
    names = []
    for item in directory.iterdir():
        if item.is_file() and item.name.endswith(DATA_SUFFIX):
            names.append(item.name[: -len(DATA_SUFFIX)])
    return tuple(sorted(names))


def _names_text(store) -> str:
    names = list_results(store)
    if not names:
        return "这个库还没有任何制品（`--into NAME` 写第一个）"
    return "已有的：" + " / ".join(names)


# ---------------------------------------------------------------- 结构


@dataclass(frozen=True)
class GroupKey:
    """派生组的"键"：`kind="group"`、`has_vector=False`、`src_id="g:…"`。

    **不是 `EntityKey`**：`identity._coerce_kind` 对不认识的 kind 当场报错
    （`identity.py:109-122`），`EntityKey("group", …)` 会抛 `ValueError`。
    而消费它的人只用三样：`.kind` / `.has_vector` / 可哈希
    （`mmcmd/aggregate.py:928-978` 的 `_Fold.step`）——这三样这里都有。
    """

    src_id: str
    kind: str = "group"
    has_vector: bool = False


@dataclass(frozen=True)
class Result:
    """一份制品：**行 + 列序 + 合成列 + 出处**（读出来的样子）。"""

    name: str
    origin: str
    rows: tuple[dict, ...]
    columns: tuple[str, ...]
    synthetic: tuple[str, ...]
    manifest: dict

    @property
    def keys(self) -> tuple[tuple[str, object], ...]:
        """`((kind, src_id), …)`，**保持行序**（`--from-ids` 的"按名单顺序"同一格）。"""
        return tuple((row["kind"], row["src_id"]) for row in self.rows)

    @property
    def kinds(self) -> tuple[str, ...]:
        """制品里真的出现过的 kind（保持首次出现的顺序；可能含 `"group"`）。"""
        return tuple(dict.fromkeys(row["kind"] for row in self.rows))

    @property
    def head(self) -> int | None:
        """这份制品是在第几版上算的（manifest 里那个 `store.head`）。"""
        store = self.manifest.get("store") or {}
        head = store.get("head")
        return None if head is None else int(head)


# ---------------------------------------------------------------- 列契约


def _declared_columns(store) -> dict[str, tuple[str, ...]]:
    """`kind → 声明列`（**只问引擎**，不缓存、不猜）。"""
    return {kind: tuple(store.columns_of(kind)) for kind in store.kinds()}


def _check_columns(store, origin: str, columns, synthetic, *, where: str) -> None:
    """列契约：`origin="rows"` 时每一列必须是声明列或合成列。

    `groups` / `keys` 的列是**自描述**的（组的列是维度与度量名、键行的列是显示名），
    它们本来就不在 `schema.json` 里；对它们只校验"是一串非空字符串"。
    对 `rows` 却必须严——"表头少一列而没人报"是本仓反复抓过的那类假读数
    （`mmcmd/exports.py:247-255` 同一套判断）。
    """
    declared = _declared_columns(store)
    allowed = {column for columns_of_one in declared.values() for column in columns_of_one}
    # 合成列有**两份**来源：模块级 `SYNTHETIC`（score / hop / event_id / subject_*）与
    # **这一份制品自己在 manifest 里声明的** `synthetic`（`--into` 的调用方给的）。
    # 后者是 D-01 主键契约要求的（分组表的度量名、`group_key` 都不在 schema.json 里，
    # 但它们确实是派生列，不是声明列）。`read_result` 的闸 4 与写侧共用本函数，
    # 所以两处对"合法列"的判断永远一致。
    allowed |= set(SYNTHETIC)
    allowed |= {str(column) for column in (synthetic or ())}
    bad_shape = [column for column in columns
                 if not isinstance(column, str) or not column.strip()]
    if bad_shape:
        raise UnsupportedFormat(f"{where}：列名必须是字符串，收到 {bad_shape!r}")
    if origin != "rows":
        return
    unknown = [column for column in columns if column not in allowed]
    if unknown:
        raise UnsupportedFormat(
            f"{where}：这些列既不在这个库的声明列里、也不在合成列里：{'、'.join(unknown)}"
            f"（合成列：{' / '.join(SYNTHETIC)}；这个库的 kind：{' / '.join(declared)}）"
            "—— **不会**静默丢掉它们：一份少了列的结果，下游会把缺列当成没有这一项")


# ---------------------------------------------------------------- 写


def _ordered_row(row: dict, header: tuple[str, ...]) -> dict:
    """按 header 铺平一行：**每一格都在**，缺的写 `null`。

    ## 为什么是"铺平"而不是"缺键就不写"

    `mm-export` 的 `build_records` 刻意留着"缺键 ≠ null"（`mmcmd/exports.py:497-498`）。
    制品的 `.jsonl` **不能**照那条走：`mm-repro --check` 读产出物时要求**每一行的键集相同**
    （`mmcmd/repro.py:482-491`，否则它报"结果指纹要的是一张整齐的表"）。而"制品能被
    `mm-repro --check` 核对"是 D-01 验收第 3 条要买的东西之一，比"缺键可分"更值钱。
    代价如实登记：制品里读回来的"缺列"会变成 `null`；要保留三态区分，请在导出那一步
    直接读库（`mm-export --kind`），不要绕道制品。
    """
    return {column: row.get(column) for column in header}


def _atomic_write(path: Path, payload: bytes) -> None:
    """先写 `<path>.tmp-<pid>` 再 `os.replace`；失败删掉 tmp（"要么完整、要么不存在"）。"""
    temporary = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        temporary.write_bytes(payload)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def write_result(store, *, command: str, name: str, origin: str, rows, columns,
                 synthetic=(), argv=None, statement: str | None = None,
                 limit: int = 0, offset: int = 0, total: int = 0,
                 force: bool = False, from_name: str | None = None,
                 from_digest: str | None = None,
                 pin: int | None = None) -> Path:
    """把一批行写成一个制品；返回数据文件的路径。

    `columns` 是**声明列**（手册里的列序，权威），`synthetic` 是合成列；
    两者都不含 `kind` / `src_id`（它们恒在，`.jsonl` 里由 `_ordered_row` 排在最前）。

    ## `pin`：这批行是**按哪一版读出来的**（B-07）

    `store.head` 有两个意思：写盘那一刻库到了第几版（`manifest["store"]["head"]`），与
    **这批行是在第几版上算的**（读闸要比的那个数）。**按区取景**（D-02）之后两者分家了：
    区钉在第 2 版、库到第 3 版时，行来自第 2 版而 head 写 3 —— 于是读闸对"内容来自旧版"
    完全失明，`--allow-stale` 也救不了（它比的是两个都等于 3 的数）。

    所以按锚读出来的制品必须把锚写进 `rows.pin`；读闸在有 `pin` 时**比 pin**。
    **不改 `chain.head`**：那是"写盘时库的版本"，另一件事。
    """
    name = check_name(name)
    if origin not in ORIGINS:
        raise UsageError(
            f"origin 只能是 {' / '.join(ORIGINS)}：收到 {origin!r}（写盘方的问题，不是用户的）")
    columns = tuple(str(column) for column in columns)
    synthetic = tuple(str(column) for column in synthetic)
    clash = set(columns) & set(synthetic)
    if clash:
        raise UsageError(
            f"同一列既是声明列又是合成列：{'、'.join(sorted(clash))} —— 一个名字只能有一个来源")
    _check_columns(store, origin, (*columns, *synthetic), synthetic, where=f"--into {name}")

    header = (*IDENTITY_COLUMNS, *columns, *synthetic)
    normalized: list[dict] = []
    for position, row in enumerate(rows):
        if not isinstance(row, dict) or "kind" not in row or "src_id" not in row:
            raise UnsupportedFormat(
                f"第 {position + 1} 行没有 (kind, src_id)：{row!r} —— "
                "每一行的身份必须是一个二元组")
        flat = dict(row)
        flat["kind"] = str(flat["kind"])
        flat["src_id"] = str(flat["src_id"])
        normalized.append(_ordered_row(flat, header))

    directory = results_dir(store)
    directory.mkdir(parents=True, exist_ok=True)
    data = data_path(store, name)
    manifest_file = manifest_path(store, name)
    if not force:
        existing = [path for path in (data, manifest_file) if path.exists()]
        if existing:
            raise UsageError(
                f"制品已存在：{'、'.join(str(path) for path in existing)} —— 不静默覆盖"
                f"（与 `mm-snapshot` 的『目标非空』同一取向）。要重写就换个名字，或加 `--force`")

    exports_module = _exports()
    payload = exports_module.render_jsonl(normalized)
    _atomic_write(data, payload)

    # ⚠️ `_repro()` / `_cli()` 也在 `try` **里面**：档案那一段连"准备"都失败时，
    # 数据文件同样不许留下（否则盘上多出一份没有出处的 JSONL，谁也不知道它是哪来的）。
    try:
        repro = _repro()
        cli = _cli()
        state = repro._state_readout(store)
        code = repro._code_identity()
        embedding = repro._embedding_facts(store, side_override=None, query_text=False)
        method = repro._method_of(command, statement, argv or {}, embedding, code, SCORE_DIGITS)
        # 指纹的列序必须**等于文件里真的那一序**：`render_jsonl` 是 `sort_keys=True`
        # （`mmcmd/exports.py:584`），而 `mm-repro --check` 读文件时按**首行的键序**取列
        # （`mmcmd/repro.py:482-491`）。两边不一致 ⇒ 同一份数据算出两个指纹 ⇒ 判"不同"。
        # 所以这里按 `sorted(header)` 铺格，并把这一序记进 `result.columns`
        # （**`rows.columns` 仍是语义列序**，它服务的是 `--from` 与读的人）。
        physical = tuple(sorted(header))
        cells = [[row.get(column) for column in physical] for row in normalized]
        readout = repro._result_readout(physical, cells, score_digits=SCORE_DIGITS,
                                        score_columns=tuple(c for c in synthetic
                                                            if c == "score"))
        manifest = {
            "schema": repro.STUDY_SCHEMA,
            "created_at": cli._fmt_time(time.time()),
            "store": state,
            "code": code,
            "method": method,
            "result": readout,
            "rows": {"origin": origin,
                     "columns": list(columns),
                     "synthetic": list(synthetic),
                     # B-07：**按哪一版读出来的**（None = 当前版）。读闸在有它时比它。
                     "pin": None if pin is None else int(pin),
                     "limit": int(limit),
                     "offset": int(offset),
                     "total": int(total)},
            "chain": {"from": None if from_name is None else str(from_name),
                      "from_digest": from_digest,
                      "head": int(state["head"])},
        }
        _atomic_write(manifest_file,
                      (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2)
                       + "\n").encode("utf-8"))
    except BaseException:
        # 数据文件已经落了而档案没落成 ⇒ **两个都不留**（"要么完整、要么不存在"）。
        # 只删自己刚写的那个数据文件；`force` 覆盖的情形也一样——半份比没有更坏。
        data.unlink(missing_ok=True)
        manifest_file.unlink(missing_ok=True)
        raise
    return data


# ---------------------------------------------------------------- 读


def _load_manifest(path: Path) -> dict:
    """档案 → dict。**格式不认识一律 5**（不是"数据不同"）。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UnsupportedFormat(
            f"制品的档案读不出来：{path}（{type(exc).__name__}: {exc}）——"
            "这不是『数据不同』，是这一份读不出来") from None
    if not isinstance(payload, dict):
        raise UnsupportedFormat(f"制品的档案顶层是一个 {type(payload).__name__}，不是对象：{path}")
    repro = _repro()
    if payload.get("schema") != repro.STUDY_SCHEMA:
        raise UnsupportedFormat(
            f"档案的 schema 是 {payload.get('schema')!r}，本模块只认 {repro.STUDY_SCHEMA!r}："
            "把另一个版本当这一版读，读出来的是另一份数据的读数")
    missing = [key for key in ("store", "code", "method", "result", "rows")
               if not isinstance(payload.get(key), dict)]
    if missing:
        raise UnsupportedFormat(
            f"档案缺顶层段：{', '.join(missing)}（{path}）——"
            f"{repro.STUDY_SCHEMA} 要有 store / code / method / result，制品再加 rows")
    return payload


def read_result(store, name: str, *, allow_stale: bool = False) -> Result:
    """读一份制品。五道闸见模块文档；任何一道不过都**抛**（不返回半份）。"""
    name = check_name(name)
    data = data_path(store, name)
    if not data.is_file():
        raise UsageError(
            f"没有这个制品：{name} —— {_names_text(store)}"
            f"（`--into {name}` 先把它写出来）")
    manifest = _load_manifest(manifest_path(store, name))

    rows_section = manifest["rows"]
    origin = rows_section.get("origin")
    if origin not in ORIGINS:
        raise UnsupportedFormat(
            f"制品的 rows.origin 是 {origin!r}，本模块只认 {' / '.join(ORIGINS)}（{name}）")
    columns = tuple(str(column) for column in (rows_section.get("columns") or ()))
    synthetic = tuple(str(column) for column in (rows_section.get("synthetic") or ()))
    _check_columns(store, origin, (*columns, *synthetic), synthetic,
                   where=f"--from {name}")

    head = (manifest["store"] or {}).get("head")
    if head is None:
        raise UnsupportedFormat(f"档案的 store.head 缺失（{name}）：判不出这份结果是哪一版算的")
    current = int(store.head)
    # B-07：**按锚读出来的制品，比的是锚**。没有 pin（老制品 / 当前版）才比 head。
    pin = rows_section.get("pin")
    expected = int(head) if pin is None else int(pin)
    if expected != current and not allow_stale:
        raise UsageError(
            f"这份制品是在第 {expected} 版上算的"
            + ("（按区取景，锚就在那一版）" if pin is not None else "")
            + f"，库已经到第 {current} 版"
            f"（{name}）—— 行、列与向量都可能已经变了，拿它接着算就是拿一个**别的库**在算。"
            f"先把上一步重跑一遍（`--into {name} --force`），或者加 `--allow-stale` 认下这批行")

    rows: list[dict] = []
    for line_number, raw in enumerate(data.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise UnsupportedFormat(
                f"制品的第 {line_number} 行不是 JSON（{data}）：{exc}") from None
        if not isinstance(row, dict) or "kind" not in row or "src_id" not in row:
            raise UnsupportedFormat(
                f"制品的第 {line_number} 行没有 (kind, src_id)（{data}）")
        allowed = set(IDENTITY_COLUMNS) | set(columns) | set(synthetic)
        extra = sorted(set(row) - allowed)
        if extra:
            raise UnsupportedFormat(
                f"制品的第 {line_number} 行有 manifest 没声明的列：{'、'.join(extra)}"
                f"（{data}）—— 文件与档案说的不是同一件事")
        rows.append({column: row[column] for column in row})
    return Result(name=name, origin=origin, rows=tuple(rows), columns=columns,
                  synthetic=synthetic, manifest=manifest)


# ---------------------------------------------------------------- 互转


def to_records(result: Result, *, kinds=None) -> list[dict]:
    """制品行 → 关系面/折叠面的**行源**形状：`[{"kind","src_id","values"}]`。

    `values` 的键一律写成 `kind.列`（`cli._relational_fetch` 产出的是同一套，
    见 `cli.py:3394`）——于是"制品来的行"与"库里来的行"在下游**分不开**，这是刻意的。
    `src_id` **进 `values`**（`_relational_fetch` 的 `values` 里就有它：库里的行字典本来
    带着主码列）；`kind` 不进（它不是任何一张表的列，`record["kind"]` 已经说了）。
    """
    wanted = None if kinds is None else {str(kind) for kind in kinds}
    out: list[dict] = []
    for row in result.rows:
        kind = row["kind"]
        if wanted is not None and kind not in wanted:
            continue
        values = {f"{kind}.{column}": value for column, value in row.items()
                  if column != "kind"}
        out.append({"kind": kind, "src_id": str(row["src_id"]), "values": values})
    return out


def to_pairs(result: Result, *, kinds=None) -> list[tuple]:
    """制品行 → `(key, row)`。`key` 是 `EntityKey`（`rows`/`keys`）或 `GroupKey`（`groups`）。"""
    from sentidb.identity import EntityKey

    wanted = None if kinds is None else {str(kind) for kind in kinds}
    pairs: list[tuple] = []
    for row in result.rows:
        kind = row["kind"]
        if wanted is not None and kind not in wanted:
            continue
        if result.origin == "groups":
            key = GroupKey(src_id=str(row["src_id"]))
        else:
            key = EntityKey(kind, row["src_id"])
        pairs.append((key, dict(row)))
    return pairs


def from_records(records, *, columns) -> list[dict]:
    """行源形状 → 制品行（`to_records` 的逆；`values` 去掉 `kind.` 前缀）。"""
    header = tuple(str(column) for column in columns)
    out: list[dict] = []
    for record in records:
        kind = str(record["kind"])
        values = record.get("values") or {}
        row: dict = {"kind": kind, "src_id": str(record["src_id"])}
        for column in header:
            for key in (f"{kind}.{column}", column):
                if key in values:
                    row[column] = values[key]
                    break
        out.append(row)
    return out


def cell(record, column: str):
    """一条行源记录里的一格：先查 `values`（`kind.列` 与裸列名两种写法），再查身份列。"""
    kind = str(record["kind"])
    values = record.get("values") or {}
    for key in (f"{kind}.{column}", column):
        if key in values:
            return values[key]
    if column in IDENTITY_COLUMNS:
        return kind if column == "kind" else str(record["src_id"])
    return None
