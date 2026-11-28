"""多进程并行的**唯一入口**：谁可以并行、开几个进程、怎么派工与收摊。

这个模块只用标准库（`multiprocessing` 是标准库的一部分，本轮不引入任何新依赖）。
全仓只有两个用户，也就是仅有的两处「天然可切」的重活：

* `MultiModelStore._verify_via_parallel()`：`mm-verify` 的逐 kind 对账
  （19 棵索引树 + 6 个 kind 彼此独立，只回计数与缺口清单）；
* `optimizer.stats.collect_relational()`：`mm-stats` 冷跑的逐 kind 列直方图
  （每个 kind 独立，只回直方图 bins 这种小对象）。

## 三条默认安全的规矩

1. **并行只是加速，不是判据。** 两个落点的串行实现**一个字没删**，并行结果与串行结果
   逐字节相同：两条路共用同一批叶子函数（`_live_rows_and_alive_range` /
   `_index_entries_of` / `_derived_gaps` / `_kind_histograms`），子进程只是**换一个进程**
   调同一批函数，没有任何一处重写判据。任何一步不顺（池建不起来、子进程崩、IPC 失败、
   行区间与父进程对不上）⇒ 调用方 `except Exception` **悄悄退回串行**：不打印、不改输出、
   不改退出码。这条是硬要求——排障时会看到"并行打开了但墙钟没变"，那正是它该有的样子。
2. `SENTIDB_NO_PARALLEL=1` ⇒ **强制串行**（测试与排障用）。
3. `PYTEST_CURRENT_TEST` 存在 ⇒ **强制串行**。理由与 `derived_cache` 的同名开关同一条：
   测试用 monkeypatch 改的是**本进程**里的实现，而 spawn 的子进程会**重新 import 模块**，
   看不见 monkeypatch ⇒ 并行路径会用「没被改过的实现」算出一份「看起来一样」的输出，
   把「改坏了」掩盖成「绿的」。

## 为什么默认 6 个进程，不是 `cpu_count()`

Windows 上只能用 spawn：每个子进程都要重新付一笔启动税——解释器（实测 ~0.11 s）+
`import numpy` / `sentidb.multimodel`（~0.25 s）+ 只读开库（本机大库 ~0.27 s）+
`sentidb.cli`（spawn 会把主模块再 import 一遍，~0.16 s），合计 **~0.8–0.9 s/进程**。
这笔税是**每进程各付一遍**，而且在这一批任务只有 6–9 片时它是**串行地**堆在关键路径上的
（核再多也不会让 6 个进程的 import 同时省掉）。同时每个子进程各自持一份自己那份数据
（行 dict / 索引条目表），峰值内存随进程数上涨——本库最大的一个 kind（`user`）占全部
工作量的一半，6 个进程时它已经被切成 1/3–1/2 一整片。所以缺省 `min(6, cpu_count())`
（本机实测拐点），要覆盖用 `SENTIDB_PARALLEL_WORKERS=N`。

## spawn 会重新执行 `__main__`

这是 spawn 与 fork 最要命的一处差别：子进程会把**主模块**再执行一遍。一个没写
`if __name__ == "__main__"` 保护的脚本，会因此在每个子进程里把整条命令再跑一遍
（子进程再开子进程，直到机器被占满）。所以 `enabled()` 还要求「重新 import 主模块
是安全的」（见 `_main_reimportable`）：`python -m sentidb.cli`（主模块是本包的模块，
孩子走 `runpy.run_module` 只执行定义）或安装出来的 console script（Windows 下是一个
`.exe`，spawn 的 preparation 会跳过它，不重新执行任何脚本）。用户脚本里直接
`store.verify()` 时并行**不启用**、退回串行——那条路的墙钟不是本轮的判据，而
「脚本被悄悄跑两遍」是不可接受的副作用。
"""

from __future__ import annotations

import multiprocessing
import os
import sys

#: 非空 ⇒ 强制串行（测试与排障用；与 `SENTIDB_NO_DERIVED_CACHE` 同一套命名）。
DISABLE_ENV = "SENTIDB_NO_PARALLEL"
#: 进程数覆盖（正整数；解析不了就退回缺省，不报错——它是调参用的，不是判据）。
WORKERS_ENV = "SENTIDB_PARALLEL_WORKERS"
#: pytest 在跑时设置的环境变量：存在 ⇒ 强制串行（理由见模块 docstring 第 3 条）。
PYTEST_ENV = "PYTEST_CURRENT_TEST"
#: 缺省进程数上限。不是 `cpu_count()`（理由见模块 docstring「为什么默认 6 个进程」）。
DEFAULT_WORKER_CAP = 6


class ParallelUnavailable(RuntimeError):
    """并行这条路**这次**不可用。

    这不是错误：调用方拿到它就退回串行（一条路都没少）。所以它继承 `RuntimeError`
    而不是 `ValueError`/`OSError`——那些会被命令层映射成"用户写错了"或"库坏了"。
    """


def _main_reimportable() -> bool:
    """spawn 的子进程会把主模块再 import 一遍——这一次重新 import 安全吗？

    三条判据（任一成立就安全）：

    * 主模块**是本包的模块**（`python -m sentidb.cli`）：孩子走
      `runpy.run_module(..., run_name="__mp_main__")`，只执行模块定义，不进
      `if __name__ == "__main__"` 那个分支；
    * 主模块的 `__file__` 是 `.exe`（pip 装出来的 console script，Windows 上就是
      `sentidb.exe`）：`multiprocessing.spawn.get_preparation_data` 对 `.exe` 主模块
      **不记录任何 init_main** ⇒ 孩子什么都不重跑；
    * 没有 `__file__` 也没有 `__spec__` 的主模块（极少数嵌入场景）——同样无从重新执行。

    其余情况（`python 某个脚本.py`，没有 `if __name__ == "__main__"` 保护时）返回假：
    宁可退回串行，也不接受「脚本被每个子进程重跑一遍」。
    """
    main = sys.modules.get("__main__")
    if main is None:
        return True
    spec = getattr(main, "__spec__", None)
    name = getattr(spec, "name", None) if spec is not None else None
    if name and (name == "sentidb" or name.startswith("sentidb.")):
        return True
    filename = getattr(main, "__file__", None)
    if not filename:
        return True
    return str(filename).lower().endswith(".exe")


def enabled() -> bool:
    """这次能不能开子进程（**三个开关 + 环境能力**，全部满足才行）。

    它是**唯一**的开关判定口：`reader_args` / `map_tasks` / `submit` 都先问它，
    所以"并行没打开"只有一处原因可查。
    """
    if os.environ.get(DISABLE_ENV):
        return False
    if PYTEST_ENV in os.environ:
        return False
    if not _main_reimportable():
        return False
    try:
        if "spawn" not in multiprocessing.get_all_start_methods():
            return False
    except Exception:                       # pragma: no cover - 平台没有 multiprocessing
        return False
    return (os.cpu_count() or 1) >= 2


def worker_count(requested: int | None = None) -> int:
    """这次开几个进程：`requested` > `SENTIDB_PARALLEL_WORKERS` > `min(6, cpu_count())`。

    非正数、解析不了、超过 CPU 数时**逐个归一**（不是报错）：它是调参口，不是判据。
    上限不超过 `cpu_count()`：再多只会多付启动税与内存，不会更快。
    """
    cpus = max(1, os.cpu_count() or 1)
    raw = requested if requested is not None else os.environ.get(WORKERS_ENV)
    count = DEFAULT_WORKER_CAP
    if raw is not None:
        try:
            count = int(str(raw).strip())
        except (TypeError, ValueError):
            count = DEFAULT_WORKER_CAP
    return max(1, min(cpus, count))


def _spawn_pool(count: int):
    """建一个 spawn 上下文里的进程池（**不复用**：一次命令一次池，收摊即关）。"""
    return multiprocessing.get_context("spawn").Pool(processes=count)


def _check_enabled() -> None:
    """`map_tasks` / `submit` 的**第一道闸**：开关说不行就当场抛，一个进程都不开。

    为什么两个入口各查一遍（而不是只信调用方先问过 `reader_args`）：`map_tasks` 是公开
    函数，任何直接调它的人都必须受同一套保护——尤其"spawn 会重新执行 `__main__`"这条：
    一次没写 `if __name__ == "__main__"` 保护的脚本调进来，会递归开子进程直到把机器占满。
    """
    if not enabled():
        raise ParallelUnavailable("并行没有打开（SENTIDB_NO_PARALLEL / pytest / 主模块不可重入）")


def map_tasks(worker, tasks) -> list:
    """把 `tasks` 分给子进程，按**入参顺序**返回结果列表。

    * 不可并行 / 任务数 ≤ 1 ⇒ 抛 `ParallelUnavailable`（调用方据此走串行）；
    * 子进程抛任何异常、池建不起来、IPC 失败 ⇒ 原样上抛（调用方 `except Exception`
      退回串行）；
    * `chunksize=1`：每个任务在真库上都是零点几秒到几秒的量级，攒批只会让负载更不均。

    收摊用 `terminate()`+`join()`：结果已经拿到，子进程此刻空闲，不需要走"优雅关池"
    （`close()` 要等它们自己退出，在"任务里有长尾"时反而更慢）。
    """
    tasks = list(tasks)
    if not tasks:
        return []
    _check_enabled()
    if not callable(worker):
        raise ParallelUnavailable(f"worker 不可调用：{worker!r}")
    count = min(worker_count(), len(tasks))
    if count <= 1:
        raise ParallelUnavailable(
            f"只有 {len(tasks)} 个任务、可用进程 {count} 个：开子进程只会更慢")
    pool = _spawn_pool(count)
    try:
        return pool.map_async(worker, tasks, chunksize=1).get()
    finally:
        pool.terminate()
        pool.join()


class Job:
    """一次**已经派出去**的并行任务（只收结果，不再派工）。

    存在的唯一理由：`mm-stats` 冷跑里 `column_statistics()` 之前还有约 1.8 s 的
    结构读数（`temporality_gaps` / `node_count` / `live_rows`），而子进程那笔 ~0.9 s 的
    启动税完全可以在这段时间里付掉（见 `MultiModelStore.column_statistics_deferred`）。
    """

    def __init__(self, pool, pending) -> None:
        self._pool = pool
        self._pending = pending

    def result(self) -> list:
        """取结果（子进程的异常在这里原样上抛），并关池。取过一次之后再取会报错。"""
        pool, self._pool = self._pool, None
        if pool is None:
            raise RuntimeError("这个 Job 已经收过摊了（result/abandon 只许调一次）")
        try:
            return self._pending.get()
        finally:
            pool.terminate()
            pool.join()

    def abandon(self) -> None:
        """不要结果了，直接关池（**幂等**：`result()` 之后调它是 no-op）。

        为什么必须给这一个口：`mm-stats` 在派工与收结果之间还要跑一串结构读数，
        那串里任何一步抛异常都要能把已经派出去的子进程收掉——否则一次失败的
        `mm-stats` 会留下一批占着文件句柄的僵尸进程（Windows 上它们还挡删目录）。
        """
        pool, self._pool = self._pool, None
        if pool is None:
            return
        pool.terminate()
        pool.join()


def submit(worker, tasks) -> Job:
    """与 `map_tasks` 同一套判定，但**只派工、不等待**（结果由 `Job.result()` 取）。"""
    tasks = list(tasks)
    if not tasks:
        raise ParallelUnavailable("没有任务可派")
    _check_enabled()
    if not callable(worker):
        raise ParallelUnavailable(f"worker 不可调用：{worker!r}")
    count = min(worker_count(), len(tasks))
    if count <= 1:
        raise ParallelUnavailable(
            f"只有 {len(tasks)} 个任务、可用进程 {count} 个：开子进程只会更慢")
    pool = _spawn_pool(count)
    try:
        pending = pool.map_async(worker, tasks, chunksize=1)
    except BaseException:
        pool.terminate()
        pool.join()
        raise
    return Job(pool, pending)


def reader_args(store) -> dict | None:
    """子进程**怎么只读地重开**父进程正在用的这个库；不可并行 ⇒ `None`。

    判定分两半：本模块的三个开关（`enabled()`）与**这个 store 自己**说能不能
    （`MultiModelStore._parallel_reader_args()`：有在飞的写事务就说不能，因为那种时候
    父进程看得见本批未提交的行、子进程看不见）。任何一半说不，调用方就走串行。
    """
    if not enabled():
        return None
    getter = getattr(store, "_parallel_reader_args", None)
    if getter is None:
        return None                         # 测试桩 / 别的 store 实现：没有说"可以"就串行
    try:
        args = getter()
    except Exception:                       # 判定本身出岔子也只是回到串行
        return None
    if not isinstance(args, dict) or not args.get("path"):
        return None
    return args
