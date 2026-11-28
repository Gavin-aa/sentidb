"""数据目录的进程级独占锁：把"单写者"从文档约定变成运行时检查。

## 为什么需要它

段文件与向量文件都是**只追加**的普通文件，行号即实体序号。两个进程同时追加会交错
写入：`<kind>.rows` 的行与 `vectors.seg` 的向量不再一一对应（`vectors.ids` 同样），
而提交点只记长度——长度对得上、内容对不上，属于最难查的一类损坏。原先这一点只写在
docstring 里
（"一个数据目录只允许一个打开着的段……段自己不做文件锁"），运行时不拦。

## 为什么用 OS 级劝告锁而不是"锁文件是否存在"

用 `O_CREAT|O_EXCL` 造一个锁文件来标记"有人开着"，最怕的是**进程崩溃留下的陈锁**：
文件还在、进程没了，之后所有打开都被拒绝，用户只能手动删文件——而"崩溃恢复"恰恰是
本项目重点保证的能力，不能被一把锁破坏。

`flock`（POSIX）/ `msvcrt.locking`（Windows）由内核按"打开的文件"记账，
**进程退出（含被 kill）时自动释放**，所以不存在陈锁。这正是我们要的语义。

## 语义与边界

* **独占**：一个数据目录同时只允许一个进程打开。Web 演示也持锁——它是"打开着的库"，
  与写命令并发本来就是应该避免的组合（提示语会说明）。
* **不阻塞**：抢不到就立刻抛 `DataDirBusy`，绝不让命令静默挂住。
* **同进程重复打开也会被拒**：两次 `open()` 是两个文件对象，内核按对象记账，
  与"两个进程"对内核而言没有区别。这是刻意的——同进程同时开两个写句柄同样会交错写。
* **可重入**：同一实例第二次 `acquire()` 只加计数、**不碰内核**（同一句柄对同一区间
  重复加锁实测会失败），归零才真的解锁。多模型库的三处接线（`_recover` / `_begin` /
  `_commit_atomically`）靠这一条才能不把自己挡成"已被占用"。
* **正常释放会抹掉锁文件里的持有者记录**：`LOCK` 里还留着 `pid=` 只有一种解释——
  **上一个持有者没有机会正常关闭**（崩溃/被 kill/被删过锁文件）。不抹的话，"好好关
  掉的库"和"崩掉的库"在盘上长得一样，下一个进程会把前者的 pid 当成活持有者拒掉。
* **锁是劝告式的**：它只约束"也走这套代码的进程"。绕过 `StorageEngine` 直接写文件
  仍然会坏，那是任何劝告锁都拦不住的（提示语里写明了）。

## 平台/文件系统不支持锁时：**拒绝打开**，不静默降级

曾经的写法是"没有 `fcntl`/`msvcrt` 就打不开锁 ⇒ 记 `supported=False` 然后当没锁继续跑"。
那等于把一条保护措施变成"看起来装上了、其实谁都能开"（spec-1 §10.2 ① 明写"不许降级"）。
现在的两条出口都是 `UnsupportedFormat`（消息含 `UNSUPPORTED_FORMAT`）：

* **平台没有锁原语**（既没有 `fcntl` 也没有 `msvcrt`）⇒ 开库前直接拒绝（Z15）；
* **文件系统不提供互斥**（网络盘/同步盘上锁调用"成功"但不互斥）⇒ 用**第二个句柄**
  去抢同一段才能发现（同一句柄"锁→解→再锁"必然成功，证明不了任何东西）。

这条对旧行为的修正已登记 `DECISIONS`（D-36）。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

LOCK_NAME = "LOCK"

# 加锁的字节偏移：**不要锁第 0 字节**。
# Windows 的锁是强制的，被锁住的区间连读都会失败——锁在 0 的话，
# 抢占者想读锁文件里的 pid（用来告诉用户"该去结束谁"）会直接读不到。
# 锁在 1 MiB 处（远超元信息文本的长度，Windows 允许锁定超出 EOF 的范围），
# 前面那段诊断文本就始终可读。
_LOCK_OFFSET = 1 << 20

# 锁原语：**模块级**拿一次。拿不到就是"本平台没有文件锁"——由 `acquire()` 拒绝打开
# （Z15：静默降级成"没有锁"比拒绝更糟）。`_try_lock` 保留"不支持时返回 True"的
# 旧契约只是为了不把这一格的判断散在两个函数里：`acquire` 会先看 `supported`。
try:
    if os.name == "nt":
        import msvcrt as _lock_api
    else:
        import fcntl as _lock_api
except ImportError:                         # pragma: no cover - 平台相关
    _lock_api = None

# Windows：`OpenProcess` 的访问位与 `GetExitCodeProcess` 的"还活着"码。
# **不能用 `os.kill(pid, 0)`**：Windows 上 `signal.CTRL_C_EVENT == 0`，那会向共享
# 控制台发 Ctrl-C（把调用方自己打断），而且不存在的 pid 抛的是 `OSError(22, WinError 87)`
# 而不是 `ProcessLookupError`。
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_STILL_ACTIVE = 259
_ERROR_INVALID_PARAMETER = 87

# 锁文件里的持有者记录：`pid=<十进制>` 单独一行。**解析失败 ≠ 活持有者**（见 `_holder_pid`）。
_HOLDER_PID = re.compile(r"^pid=(\d+)\s*$", re.MULTILINE)


class DataDirBusy(RuntimeError):
    """数据目录已被另一个进程（或同进程的另一处代码）打开。

    **这是锁模块的内部类型**：多模型库对外转抛 `storage.segment_kind.Busy`
    （它同时是 `DataDirBusy` 与 `ValueError` 的子类，Z10）。
    """


class DataDirLock:
    """`<data_dir>/LOCK` 上的非阻塞独占锁；**可重入**，不支持锁的路径一律拒绝。"""

    def __init__(self, data_dir: str | Path) -> None:
        self.path = Path(data_dir) / LOCK_NAME
        self._fh = None
        #: 进入层数：0 = 没有锁；1 = 一次持有（开库长持或独立使用）；>1 = 嵌套节段。
        self._depth = 0
        self._supported = True

    # ---- 获取 / 释放 ----

    def acquire(self) -> None:
        """抢锁（可重入）；抢不到抛 `DataDirBusy`，不能可靠加锁抛 `UnsupportedFormat`。

        顺序（每一步都是一条判据）：

        1. `depth > 0` ⇒ 只加计数、**不碰内核**（同一句柄重复加锁会失败）；
        2. 平台没有锁原语 ⇒ `UnsupportedFormat`，**连锁文件都不碰**（Z15）；
        3. 锁文件打不开（只读文件系统等）⇒ 同样 `UnsupportedFormat`——那一条与
           "抢不到"是两回事，绝不能混成 `DataDirBusy`；
        4. `_try_lock` 抢不到 ⇒ `DataDirBusy`（被别人占着，附上持有者信息）；
        5. **拿到锁之后、写自己的持有者之前**读旧 `LOCK` 的 pid：另一个活进程 ⇒ 放锁 +
           `DataDirBusy`；死 pid / 解析不出来 / 是自己的陈旧记录 ⇒ 接管（Z18：顺序反过来
           会先把活进程的记录盖掉，再"发现"它活着——那两次都只能读到自己）；
        6. **两句柄互斥探针**（失效模式 ③）：第二个句柄在持有者还拿着锁的时候也抢到
           同一段 ⇒ 这个文件系统不提供互斥 ⇒ `UnsupportedFormat`；
        7. **最后**才 `_write_holder`：Windows 的字节范围锁是强制的，写入必须发生在
           拿到锁之后（早期"打开 → 写 pid → 加锁"的写法在第二个进程上直接抛 `OSError`，
           那个异常又被"平台不支持"的兜底吞掉，于是锁形同虚设——实测过）。
        """
        if self._depth > 0:
            self._depth += 1
            return
        if _lock_api is None:
            self._supported = False
            raise _unsupported_format(_NO_PRIMITIVE_TEXT.format(path=self.path))
        try:
            # 先确保目录存在：`create=True` 建库时这个目录**还没被建出来**
            # （meta.json 由 ensure_meta 稍后写），而锁文件开不出来会被当成
            # "平台不支持锁"而降级——于是新建的库从一开始就是无锁的（实测踩到过）。
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(self.path, "a+b")
        except OSError as exc:
            self._supported = False
            raise _unsupported_format(_NO_LOCKFILE_TEXT.format(path=self.path)) from exc

        try:
            if not _try_lock(fh):
                holder = _read_holder(self.path)
                raise DataDirBusy(
                    f"数据目录已被占用：{self.path.parent}\n"
                    f"{holder}"
                    f"SentiDB 只允许一个进程打开一个库（段与文档都是追加式文件，"
                    f"两个写者会交错写入并让行号与内容错位）。\n"
                    f"请先结束那个进程（Web 演示也算持有者：Ctrl+C 停止它），"
                    f"或把库复制一份再操作。"
                )
            # ← Z18：pid 判定必须在新 holder 落盘之前
            _take_over_or_refuse(self.path)
            # ← 失效模式 ③：拿到真锁之后才探针，且探针只用一个裸句柄（不重入 acquire）
            _probe_mutual_exclusion(self.path)
            self._write_holder(fh)      # 拿到锁之后才写：此时这一段归我们独占
        except BaseException:
            # 失败路径：放掉本进程占着的内核锁、关句柄。**不要去抹 holder**——
            # `_write_holder` 是最后一步，走到这里时文件里记的只可能是**别人的**记录
            # 或**死者的陈迹**：抹掉它等于毁掉 `BUSY` 的诊断（该去结束谁）与"接管"
            # 的证据。登记为已知边界，不改。
            _unlock(fh)
            fh.close()
            raise

        self._fh = fh
        self._depth = 1

    def release(self) -> None:
        """退出一层嵌套（幂等）；**归零才**真的解锁并关句柄。"""
        if self._depth == 0:
            return
        self._depth -= 1
        if self._depth > 0:
            return
        self._close_handle()

    def release_all(self) -> None:
        """一次放掉全部层级（关库 / 构造失败）：包括开库那一次的长持。"""
        self._depth = 0
        self._close_handle()

    def _close_handle(self) -> None:
        if self._fh is None:
            return
        fh, self._fh = self._fh, None
        try:
            # **正常释放要把持有者记录抹掉**：留着 `pid=` 会让"上一个进程好好关的库"
            # 和"进程崩掉"在盘上长得一样，而下一个进程只能靠这个记录区分两种情形
            # ⇒ 它会把自己人当活持有者拒掉（实测：父进程建库、关库、子进程重开，
            # 被误报成"持有者 pid=<父进程> 仍然活着"）。崩溃的进程没有机会抹 ⇒
            # 死 pid 留在文件里，正是"接管"那一格要看的证据。
            _clear_holder(fh)
            _unlock(fh)
        finally:
            fh.close()

    # ---- 元信息 ----

    @property
    def depth(self) -> int:
        """进入层数（0 = 没有锁；1 = 一次持有；>1 = 嵌套节段）。"""
        return self._depth

    @property
    def supported(self) -> bool:
        """这次打开是否真的加上了锁。

        `False` 只出现在"已经因为加不上锁而拒绝打开"的实例上（成功拿到的实例恒为
        `True`）：平台无锁原语、锁文件打不开都走拒绝路径（Z15）。
        """
        return self._supported

    @property
    def held(self) -> bool:
        """句柄是否还拿着内核锁（嵌套层数不影响它）。"""
        return self._fh is not None

    def __enter__(self) -> "DataDirLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()

    # ---- 内部 ----

    def _write_holder(self, fh) -> None:
        """把自己的 pid 写进锁文件：抢占失败的人读它就知道该去结束谁。

        写入失败不影响正确性（锁已经拿到了），所以**吞**异常——诊断信息不值得
        让一次正常的开库失败。但**不许留下半条 `pid=`**：那比没有记录更坏——
        下一个进程要么解析出半个 pid（指向无关进程 ⇒ 假 `BUSY`），要么解析失败
        （按"没有持有者"接管，而这里其实是"有持有者、只是记录写坏了"）。
        所以失败时把这一格抹回 0 字节（与"正常释放"同形）。
        """
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(f"pid={os.getpid()}\n".encode("utf-8"))
            fh.flush()
        except OSError:
            _clear_holder(fh)


_NO_PRIMITIVE_TEXT = (
    "UNSUPPORTED_FORMAT：本平台不提供文件锁原语（既没有 `fcntl` 也没有 `msvcrt`），"
    "因此 {path} 无法保证单写者。拒绝打开：静默降级成\"没有锁\"会让两个写者交错写坏文件。"
    "请在有文件锁的平台上打开这个库；若只是查看数据，请先把库复制到这样的机器上。")

_NO_LOCKFILE_TEXT = (
    "UNSUPPORTED_FORMAT：锁文件打不开（{path}）——只读文件系统或权限不足。"
    "拒绝在没有锁的情况下打开：这会把\"单写者\"退化成约定。"
    "请换一个有写权限的本机目录，或先用有权限的账户把库拷出来。")


def _unsupported_format(text: str):
    """构造 `UnsupportedFormat`。**延迟 import**：`segment_kind` 顶部要
    `from sentidb.storage.lockfile import DataDirBusy` 才能定义
    `Busy(DataDirBusy, ValueError)`（Z10）⇒ 本模块在顶部 import 它就成环。"""
    from sentidb.storage.segment_kind import UnsupportedFormat

    return UnsupportedFormat(text)


def _try_lock(fh) -> bool:
    """尝试加非阻塞独占锁：成功 True，被别人占着 False，平台不支持则当作成功。

    两种失败必须分开：`ImportError`（本平台没有 fcntl/msvcrt）是"不支持锁"，
    应当由 `acquire()` 的 `supported` 门拒绝；`OSError` 是"这一段已经被别人锁着"，
    必须拒绝。把它们合并成一个兜底，就会出现"锁看起来装上了、其实谁都能开"（实测过）。

    "平台不支持"这一格返回 **True** 而不是 False：False 的语义是"被别人占着"，
    混用会把"网络盘/无锁平台"报成 `BUSY`——那是错误的诊断。
    """
    if _lock_api is None:                   # pragma: no cover - 平台相关
        return True
    try:
        # **必须显式 seek**：`msvcrt.locking` 锁的是"从当前文件位置开始的
        # n 个字节"，而不是文件开头的 n 个字节。位置由流的游标决定，追加模式
        # （"a+b"）下写入会把游标推到末尾——于是持有者锁住的是第 0 字节、
        # 竞争者可能锁住第 11 字节，两者井水不犯河水，锁形同虚设
        # （实测：两处代码都"成功"加锁）。锁一个固定区间才有意义。
        fh.seek(_LOCK_OFFSET)
        if os.name == "nt":
            _lock_api.locking(fh.fileno(), _lock_api.LK_NBLCK, 1)
        else:
            # flock 是整文件锁，与位置无关，但仍统一 seek 让两条路径行为一致
            _lock_api.flock(fh.fileno(), _lock_api.LOCK_EX | _lock_api.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(fh) -> None:
    if _lock_api is None:                   # pragma: no cover - 平台相关
        return
    try:
        if os.name == "nt":
            fh.seek(_LOCK_OFFSET)           # 与加锁同一个区间（见 _try_lock 的说明）
            _lock_api.locking(fh.fileno(), _lock_api.LK_UNLCK, 1)
        else:
            _lock_api.flock(fh.fileno(), _lock_api.LOCK_UN)
    except OSError:                         # pragma: no cover - 关闭时尽力而为
        pass


def _clear_holder(fh) -> None:
    """抹掉锁文件里的持有者记录（**正常释放**时做；崩溃的进程不会走到这里）。

    Windows 的字节锁是强制的，但锁区间在 1 MiB 处、meta 文本在文件开头 ⇒ 持有者
    自己写这一段不会被自己的锁挡住（这也是锁为什么不能锁第 0 字节的原因）。
    写入失败不影响正确性（`_unlock` 之后别人照样能拿到锁），所以吞异常。

    **已知边界：先抹再 `_unlock`**（`_close_handle` 的顺序）。实测安全——截短的是
    文件内容，不释放内核锁，也不会被自己的强制锁挡住。反过来（先解锁再抹）会留下
    "锁已放开、记录还没抹"的窗口，那时别人抢到锁会读到我们的活 pid。**不改**。
    """
    try:
        fh.seek(0)
        fh.truncate()
        fh.flush()
    except OSError:                         # pragma: no cover - 关闭时尽力而为
        pass


def _read_holder(path: Path) -> str:
    """读锁文件里的持有者信息；读不到就返回空串（诊断信息，缺了也不影响报错）。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return f"当前持有者：{text}\n" if text else ""


def _holder_pid(path: Path) -> int | None:
    """锁文件里记录的持有者 pid；**解析不出来给 `None`**。

    `None` 的语义是"没有已知持有者"，**不是**"持有者还活着"：
    正常释放会把它抹掉（见 `_clear_holder`），所以新建的库、上一次打开之后好好关掉的
    库、被手工删过内容的锁文件都会走到这一格；把它当成"活着"会让目录永久 `BUSY`
    （而且没有任何进程可指认）。
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _HOLDER_PID.search(text)
    return int(match.group(1)) if match else None


def _take_over_or_refuse(path: Path) -> None:
    """拿到内核锁**之后**校验旧 holder（失效模式 ④，Z18）。

    三种情形都接管：**没有记录 / 解析不出来**（那不是持有者——正常释放会抹掉记录，
    所以这一格是常态）、**死 pid**（进程没来得及正常关闭，锁文件是陈迹）、
    **记录的是自己**（本进程上一处持有已经放掉，而同一进程的第二个文件对象会被
    内核先挡掉，走不到这里 ⇒ 这个 pid 只可能是陈迹）。

    只有"另一个仍然活着的进程"才拒绝——而那只可能来自"锁文件被删过/换过 +
    上一个持有者还活着"（POSIX 才能删掉被锁住的文件；Windows 上是 `WinError 32`）。
    **已知边界：PID 复用**——死者的号被无关活进程复用会让目录一直 `BUSY`；
    报错里给 pid 与"确认后删 `LOCK`"的指引，不猜、也不自动清理。
    """
    holder = _holder_pid(path)
    if holder is None or holder == os.getpid() or not _pid_alive(holder):
        return
    raise DataDirBusy(
        f"数据目录已被占用：{path.parent}\n"
        f"锁文件 {path.name} 里记的持有者 pid={holder} **仍然活着**"
        f"（锁文件被删过/换过之后，新进程能拿到字节锁，但那里记着一个活进程）。\n"
        f"请先结束 pid={holder}（或等它退出）；若确认那个 pid 已经被无关进程复用，"
        f"删掉 {path} 再试。SentiDB 只允许一个写者：两个写者会交错写入并让行号与内容错位。")


def _probe_mutual_exclusion(path: Path) -> None:
    """失效模式 ③：用**第二个文件对象**验证"锁真的互斥"。

    同一句柄"锁→解→再锁"必然成功（解了当然能再锁），它只证明"文件能打开"；
    网络盘/SMB 的失效形态是"**锁调用成功但不互斥**"——只有另一个文件对象去抢
    同一段 `_LOCK_OFFSET` 才能发现。

    **探针只用一个裸句柄、不调 `acquire()`**：递归地走完整 acquire 会再进探针，
    自己套自己。抢到 ⇒ 立刻解开并抛 `UnsupportedFormat`；抢不到 ⇒ 正常。
    """
    try:
        probe = open(path, "a+b")
    except OSError as exc:
        raise _unsupported_format(_NO_LOCKFILE_TEXT.format(path=path)) from exc
    grabbed = False
    try:
        grabbed = _try_lock(probe)
    finally:
        if grabbed:
            _unlock(probe)
        probe.close()
    if grabbed:
        raise _unsupported_format(
            f"UNSUPPORTED_FORMAT：{path} 所在的文件系统**不提供可靠的字节锁**——"
            f"第二个句柄在持有者还拿着锁的时候也抢到了同一段字节（偏移 "
            f"{_LOCK_OFFSET}）。典型情形是网络盘/同步盘（SMB/NFS 上的 "
            f"`msvcrt.locking` / `flock` 会\"成功\"但不互斥）。"
            f"**不要把数据目录放在网络盘上**：请换到本机磁盘再打开，"
            f"或先把库复制到本机磁盘。")


def _pid_alive(pid: int) -> bool:
    """这个 pid 现在是否指向一个活进程。

    **只用于"锁文件里记录的持有者是不是另一个活进程"**，与重入无关（重入按实例计数）。

    Windows 不能 `os.kill(pid, 0)`：`signal.CTRL_C_EVENT == 0` ⇒ 那会向共享控制台
    发 Ctrl-C 把调用方自己打断；而且不存在的 pid 抛的是 `OSError(22, WinError 87)`
    而不是 `ProcessLookupError`。所以 Windows 走 `OpenProcess` + `GetExitCodeProcess`：
    `87`（参数无效）⇒ 死，`5`（拒绝访问）⇒ 活。
    """
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:                 # 进程在，只是不给我们发信号
        return True
    except OSError:                         # pragma: no cover - 其它平台错误：保守当活
        return True
    return True


def _open_process_error_means_alive(error: int) -> bool:
    """`OpenProcess` 失败时按错误码判"那个 pid 还在不在"。

    * `87` = `ERROR_INVALID_PARAMETER`：没有这个 pid ⇒ **死**（接管是安全的）；
    * `5` = `ERROR_ACCESS_DENIED`：进程在，只是不让我们查 ⇒ **活**。把 5 判死是
      **最危险的方向**：接管一个活进程的锁 = 两个写者，而那正是整个锁要防的事；
    * 其它错误保守当活（宁可拒绝，不猜）。

    单独拆成纯函数是为了**可判**：`err=5 ⇒ 活` 那一格在集成路径上很难稳定造出来
    （它取决于目标进程的 ACL），而把 5 改判死会让所有别的用例照旧绿。
    """
    return error != _ERROR_INVALID_PARAMETER


def _pid_alive_windows(pid: int) -> bool:   # pragma: no cover - 平台相关
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p,
                                            ctypes.POINTER(ctypes.c_ulong))
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, pid)
    if not handle:
        return _open_process_error_means_alive(ctypes.get_last_error())
    try:
        code = ctypes.c_ulong(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True                     # 查不到就保守当活（宁可拒绝，不猜）
        return code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)
