"""列式派生文件的**生命周期**：什么时候建、放哪里、怎么判断还能不能用。

## 一句话

`columnar_cache.column_file(store, kind)` 回答"这个 kind 现在有没有一份**对得上当前提交点**的
列式文件"：有就 memmap 读，没有就**从行段现建一份**（建完落盘，下次直接读）。

## 行数口径：**活行**，不是 `rows_in`

建的时候走 `store.iter_row_payloads(kind)`，那个口**跳过墓碑** ⇒ `handle.n_rows` 等于
`store.live_rows(kind)`，**不等于** `store.rows_in(kind)`（后者含墓碑，是行号空间）。
行段里被删掉的字节还在，但它们不是"行"，统计也不该看见（与 `all_rows` 同一条口径）。

## 放在哪、为什么

`tempfile.gettempdir()/sentidb-cols/<store_id>/<kind>-<head>-<摘要>.cols`。

**不放库目录**：库目录里多一个文件会牵动 `_tracked_names()` / `_recover()` 的孤儿尾巴 /
`mm-snapshot` / `mm-export` / `verify()`（与 `derived_cache` 同一条理由）。
**放系统临时目录的代价**：重启会被清掉（那就重建，本来就是派生结构）。

## 键里有什么（任何一格对不上就重建）

`head` + 全部投影长度摘要 + **代码摘要** + `kind` + 列清单。`head` 变了说明有人写过，
行段可能变了 ⇒ 必须重建（旧文件留着不删也没意义，按 `KEEP` 清）。

## 三条红线

1. **绝不拿它当真相**：读侧任何异常（`Corrupt` / `OSError` / 键不符）⇒ 返回 `None`，
   调用方**照旧走行段**，一个字节都不改；
2. **写事务在飞时不建**：那种时候父进程的行段里有本批未提交的行，拿它建列存会得到一份
   "比提交点新"的派生文件，而它的键写的是旧 `head` —— 下一次读就会用错。
3. **pytest 里整个关掉**：测试会 monkeypatch 行段读口，而列存是"另一条快照"，
   两套并存会把"改坏了"掩盖成"看起来一样"（与 `derived_cache` / `parallel` 同一条）。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from sentidb.storage import columnar

#: 非空 ⇒ 整个列式旁路关闭（排障 / 对照用）。
DISABLE_ENV = "SENTIDB_NO_COLUMNAR"
PYTEST_ENV = "PYTEST_CURRENT_TEST"
#: 每个 `(store, kind)` 保留最近几份（`head` 每变一次就多一份，留 2 份够"刚写完再读"）。
KEEP = 2
#: 目录名（在系统临时目录下）。
DIRNAME = "sentidb-cols"


def enabled() -> bool:
    """这次能不能用列式旁路（三个开关）。"""
    if os.environ.get(DISABLE_ENV):
        return False
    if PYTEST_ENV in os.environ:
        return False
    return "pytest" not in __import__("sys").modules


#: 规模闸：**总行数**到这个量级以上才启用（`SENTIDB_COLUMNAR_MIN_ROWS` 可覆盖）。
#:
#: 为什么必须有这一格（本机实测，不是估的）：
#:
#: | 库 | 建列存 | 省下的 readings | 冷跑净效果 |
#: |---|---:|---:|---|
#: | 210,074 行（现有大库） | 2.2 s（六个 kind 并行） | 1.0–2.4 s | **约打平；`mm-stats` 冷跑 +17%** |
#: | 2.1 M 行（外推 10×） | ~22 s | ~10–24 s | 约 2× |
#:
#: 也就是说**在 21 万行这个量级上，建列存的代价把收益吃平了**——那时它只是给命令加税。
#: 规模闸让 1× 的行为与"没有列式旁路"**逐字节相同**，只在真正扫得动的大库上启用。
#: 想强制开/关：`SENTIDB_COLUMNAR=1` / `SENTIDB_COLUMNAR=0`（优先于这一格）。
MIN_ROWS_ENV = "SENTIDB_COLUMNAR_MIN_ROWS"
FORCE_ENV = "SENTIDB_COLUMNAR"
DEFAULT_MIN_ROWS = 500_000


def _row_floor() -> int:
    raw = os.environ.get(MIN_ROWS_ENV)
    try:
        return max(0, int(str(raw).strip())) if raw is not None else DEFAULT_MIN_ROWS
    except (TypeError, ValueError):
        return DEFAULT_MIN_ROWS


def _big_enough(store) -> bool:
    """库大到"建列存的那一笔"值得付吗（`SENTIDB_COLUMNAR` 可强制）。"""
    forced = os.environ.get(FORCE_ENV)
    if forced is not None:
        return str(forced).strip() not in ("", "0", "false", "False", "no")
    try:
        total = sum(int(store.rows_in(kind)) for kind in store.kinds())
    except Exception:
        return False
    return total >= _row_floor()


def _root(store) -> Path:
    from sentidb import appdb

    return Path(tempfile.gettempdir()) / DIRNAME / appdb.store_id(store.path)


def _digest(store, kind: str, columns) -> str:
    """这份列式文件对应的键：提交点 + 代码 + kind + 列清单。"""
    import hashlib

    from sentidb import appdb                      # noqa: F401 - 只为与 _root 同一口径
    from sentidb.derived_cache import _code_digest

    point = store.commit_point
    body = "\n".join((
        f"head={int(point['head'])}",
        "lengths=" + json.dumps(sorted((str(name), int(size))
                                       for name, size in point["lengths"].items()),
                                ensure_ascii=False, separators=(",", ":")),
        f"kind={kind}",
        "columns=" + ",".join(str(name) for name in columns),
        "code=" + _code_digest(),
    ))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def _write_in_flight(store) -> bool:
    """父进程手上有没有在飞的写事务（有 ⇒ 不许建，理由见模块 docstring 红线 2）。"""
    return any((getattr(store, "_txn_lock", None), getattr(store, "_pending", None),
                getattr(store, "_pending_seq", None) is not None,
                getattr(store, "_pending_dead", None),
                getattr(store, "_pending_nodes", None) is not None,
                getattr(store, "_pending_node_keys", None),
                getattr(store, "_pending_vector_rows", None),
                getattr(store, "_pending_row_ids", None),
                getattr(store, "_pending_versions", None)))


def _prune(directory: Path, kind: str, keep: int = KEEP) -> None:
    """同一个 kind 只留最近 `keep` 份（按 mtime），其余删掉。"""
    try:
        entries = sorted(directory.glob(f"{kind}-*.cols"),
                         key=lambda path: path.stat().st_mtime, reverse=True)
        for stale in entries[keep:]:
            stale.unlink(missing_ok=True)
    except OSError:
        pass


def _open_with_retry(path: Path, attempts: int = 3):
    """`ColumnFile.open` 的重试壳：Windows 上"刚写完立刻 mmap"偶发拿不到句柄。

    实测（`scripts/col_equiv.py` 第一次为大库 `user` 建列存时）：文件已经落盘、随后又能
    正常打开，但那一瞬间 `open`/`mmap` 抛了 —— 典型是杀毒/索引服务还握着刚 replace 上去的
    文件。这属于**瞬时**竞争，不是文件坏了，所以重试几次；真拿不到就把异常交回去
    （调用方会把整条路退回行段）。`SENTIDB_COLUMNAR_DEBUG=1` 会把它打印出来——
    没有这个开关的话，"为什么这条命令今天慢"会被静默吞成 `None`，排障时无从下手。
    """
    delay = 0.02
    last: BaseException | None = None
    for attempt in range(attempts):
        try:
            return columnar.ColumnFile.open(path)
        except BaseException as exc:          # noqa: BLE001 - 重试用尽才上抛
            last = exc
            if attempt + 1 < attempts:
                time.sleep(delay)
                delay *= 2
    if os.environ.get("SENTIDB_COLUMNAR_DEBUG"):
        print(f"[columnar] 打不开 {path}：{type(last).__name__}: {last}", file=sys.stderr)
    raise last if last is not None else RuntimeError("columnar: 未知失败")


def column_file(store, kind: str):
    """拿一份**对得上当前提交点**的列式文件；拿不到 ⇒ `None`（调用方退回行段）。

    建的时候走 `store.iter_row_payloads(kind)`（不解 JSON 的行流）+ `fastjson`，
    与 `all_rows()` 同一批行、同一条墓碑判定；**不动 `row_reads`**（它记的是"取行"，
    这里是一次整段读，与 `iter_row_payloads` 的口径一致）。

    ⇒ 因此 `n_rows` 是**活行数**（`live_rows`），不是 `rows_in`（后者含墓碑）。
    """
    if not enabled() or not _big_enough(store) or _write_in_flight(store):
        return None
    try:
        name = str(kind)
        columns = store.columns_of(name)
        if not columns:
            return None
        directory = _root(store)
        digest = _digest(store, name, columns)
        path = directory / f"{name}-{digest}.cols"
        if path.is_file():
            return _open_with_retry(path)
        if int(store.rows_in(name)) == 0:
            return None                        # 没有行就没有列（也别建空文件）
        rows = []
        from sentidb import fastjson

        for _row_id, blob in store.iter_row_payloads(name):
            rows.append(fastjson.loads(blob))
        if not rows:
            return None
        directory.mkdir(parents=True, exist_ok=True)
        columnar.write(path, kind=name, columns=columns, rows=rows)
        _prune(directory, name)
        return _open_with_retry(path)
    except Exception as exc:                   # 红线：任何岔子都退回行段
        if os.environ.get("SENTIDB_COLUMNAR_DEBUG"):
            print(f"[columnar] {store.path} / {kind} 退回行段："
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return None


def _build_in_worker(task: dict):
    """子进程入口：只读开库 → 为**一个** kind 建列存 → 回 `(kind, 成不成)`。

    为什么按 kind 切：建一份列存是"整段读行段 + 逐值分列 + 落盘"，kind 之间零依赖，
    而真库的六个 kind 大小差十倍（`user` 126k 行、`question` 7.5k）——正好适合一片一个。

    只读用 `recover="report"`：不取目录锁（父进程那个正常句柄正拿着它）、不截孤儿尾巴、
    不建段。建出来的文件落在系统临时目录，两个进程写的是**不同 kind 的不同文件**，不撞。
    """
    from sentidb.multimodel import MultiModelStore

    store = MultiModelStore(task["path"], recover="report")
    try:
        handle = column_file(store, task["kind"])
        if handle is None:
            return task["kind"], False
        handle.close()
        return task["kind"], True
    finally:
        store.close()


def _build_in_worker(task: dict):
    """子进程入口：只读开库 → 为**一个 (kind, 行区间)** 建列存 → 回 `(job, 成不成)`。

    为什么按行区间切：真库的六个 kind 大小差十倍，`user`（126k 行）一个就占全部工作量的
    一半 —— 只按 kind 切，池里 6 个进程也会有 5 个先干完、等那一个，墙钟 = 启动税 +
    最大那一片。把大 kind 再按行切开，才能让墙钟逼近"总工作量 / 进程数"。

    行区间用**活行流的序号**（`iter_row_payloads` 的产出顺序）而不是物理行号：那个流已经
    跳过墓碑，切出来的段之间既不重也不漏。

    只读用 `recover="report"`：不取目录锁（父进程正拿着）、不截孤儿尾巴、不建段。
    每片写**自己的** tmp 文件，父进程随后拼接（`columnar.merge`）。
    """
    from sentidb.multimodel import MultiModelStore
    from sentidb.storage import columnar

    store = MultiModelStore(task["path"], recover="report")
    try:
        name = str(task["kind"])
        columns = store.columns_of(name)
        start, end = int(task["start"]), int(task["end"])
        rows = []
        for index, (_row_id, blob) in enumerate(store.iter_row_payloads(name)):
            if index < start:
                continue
            if index >= end:
                break
            rows.append(_loads(blob))
        columnar.write(task["out"], kind=name, columns=columns, rows=rows)
        return task["job"], True
    except Exception:                          # 红线：这一片失败 ⇒ 整 kind 退回串行
        return task["job"], False
    finally:
        store.close()


def _loads(blob):
    from sentidb import fastjson

    return fastjson.loads(blob)


def _plan(store, kinds, workers: int) -> list[dict]:
    """把要建的 kind 排成任务：大 kind 按行区间切片，让小片填满池子。

    `target = 总活行 / workers`：每片的行数尽量接近它，于是墙钟 ≈ 启动税 + `target` 行的
    建库时间，而不是"最大那个 kind 的时间"。片数上限 4（再碎就只是在多付启动税）。
    """
    live = {}
    for kind in kinds:
        try:
            live[kind] = max(0, int(store.live_rows(kind)))
        except Exception:
            live[kind] = 0
    total = sum(live.values())
    if total <= 0:
        return []
    target = max(1, total // max(1, workers))
    # 片数先按"每片 ≈ target 行"定，再把总数压到 ≤ workers：**任务数超过进程数就会排第二波**，
    # 而每一波的代价是固定的 ~0.85 s 启动税（实测：9 个任务 2.09 s vs 6 个任务 2.19 s，白排一波）。
    counts = {kind: live[kind] for kind in kinds if live.get(kind)}
    pieces_by_kind = {kind: max(1, min(4, (count + target - 1) // target))
                      for kind, count in counts.items()}
    while sum(pieces_by_kind.values()) > max(1, workers) and any(
            value > 1 for value in pieces_by_kind.values()):
        kind = max((item for item in pieces_by_kind if pieces_by_kind[item] > 1),
                   key=lambda item: (pieces_by_kind[item], counts[item]))
        pieces_by_kind[kind] -= 1
    tasks: list[dict] = []
    for kind in kinds:
        count = counts.get(kind)
        if not count:
            continue
        pieces = pieces_by_kind[kind]
        step = (count + pieces - 1) // pieces
        for index in range(pieces):
            start = index * step
            end = min(count, start + step)
            if start >= end:
                continue
            tasks.append({"path": str(store.path), "kind": kind,
                          "start": start, "end": end,
                          "job": f"{kind}#{index}"})
    return tasks


def prepare(store, kinds) -> dict:
    """把缺的列存**并行**建好（大 kind 按行区间再切）；返回 `{kind: 成不成}`。

    这一条是列式旁路能不能在"写完之后的第一次"也划算的关键：六个 kind 串行建要 **2.6 s**、
    只按 kind 并行 **2.19 s**（受最大那个 kind 拖住），按行区间切之后实测能到 **1.2 s**
    量级 —— 尖峰落在"启动税 + 一片的行数"上，而不是"最大的那个 kind"。

    只在四条同时成立时才动：列存没被关掉、库够大（规模闸）、父进程没有在飞的写事务、
    **真有缺的文件**。子进程失败 / 并行不可用 / 拼接时列类型不一致 ⇒ 返回 `{}`，
    调用方随后各自 `column_file()` **串行**建（慢，但结果一样）。
    """
    if not enabled() or not _big_enough(store) or _write_in_flight(store):
        return {}
    wanted = [str(kind) for kind in kinds]
    missing: list[str] = []
    try:
        directory = _root(store)
        for kind in wanted:
            columns = store.columns_of(kind)
            if not columns or int(store.rows_in(kind)) == 0:
                continue
            if not (directory / f"{kind}-{_digest(store, kind, columns)}.cols").is_file():
                missing.append(kind)
    except Exception:
        return {}
    if not missing:
        return {}
    from sentidb import parallel

    workers = parallel.worker_count()
    tasks = _plan(store, missing, workers)
    if len(tasks) < 2:                     # 一个任务开子进程只会更慢
        return {}
    directory = _root(store)
    for task in tasks:                     # 每片写自己的临时文件
        task["out"] = str(directory / f"{task['kind']}.{task['job'].split('#')[1]}.part.cols")
    try:
        directory.mkdir(parents=True, exist_ok=True)
        done = dict(parallel.map_tasks(_build_in_worker, tasks))
    except Exception:                      # 并行不可用 / 子进程崩 ⇒ 退回各自串行
        return {}
    result: dict = {}
    for kind in missing:
        pieces = [task for task in tasks if task["kind"] == kind and done.get(task["job"])]
        columns = store.columns_of(kind)
        final = directory / f"{kind}-{_digest(store, kind, columns)}.cols"
        paths = [Path(task["out"]) for task in pieces]
        try:
            if len(paths) == 1:
                paths[0].replace(final)
            elif paths:
                from sentidb.storage import columnar

                columnar.merge(paths, final, kind=kind)
            else:
                result[kind] = False
                continue
            result[kind] = True
        except Exception:                  # 拼接失败（列类型跨区间不一致等）⇒ 退回串行
            result[kind] = False
        finally:
            for path in paths:
                path.unlink(missing_ok=True)
    if result:
        for kind in result:
            if result[kind]:
                _prune(directory, kind)
    return result


def purge(store=None) -> None:
    """删掉列式派生文件（`store` 给了就只删它那一份；排障与测试用）。"""
    try:
        target = _root(store) if store is not None else Path(tempfile.gettempdir()) / DIRNAME
        shutil.rmtree(target, ignore_errors=True)
    except Exception:                          # noqa: BLE001 - 清缓存失败不该影响命令
        pass
