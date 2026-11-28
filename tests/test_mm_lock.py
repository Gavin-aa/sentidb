"""多模型库的目录锁：三点接线 + 四条失效模式。

判据来源：spec-1 §10.2（含四条失效模式的期望行为表）。这个库原先**零锁**
（doc 库有 `DataDirLock`，多模型库没有），所以这一组用例同时钉两件事：

1. **接线**：`_recover` / `_begin` / `_commit_atomically` 三处都要真的进出锁
   （漏一处 = 锁存在但那条路不经过它，静默失效）；
2. **四条失效模式**：① 后到者 `BUSY`、② `snapshot`（本轮不可判，见计划 Z2）、
   ③ 网络盘探针、④ 锁文件里的 pid（死则接管、活则 `BUSY`）。

⚠️ 计数的口径：`lock_depth` **只数嵌套节段**（开库那次长持不计），所以"没有事务在飞"
时它是 0；开库的长持锁由 `held` 表示。这不是"真加了第二把锁"——同一实例的重入
只加计数、**不碰内核**（`msvcrt.locking` 对同一句柄重复锁同一区间会失败）。

⚠️ 这一组**不用 `sleep` 等竞态**：跨进程那两条都靠"kernel 持有即失败"或
"显式写 LOCK 的 pid"造出确定状态；失败后仍在同一个目录上重开，顺带钉住
"异常路径要把锁放掉"。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm
import sentidb.storage.lockfile as lk


def _answer_row(src_id: int) -> dict:
    return {"src_id": src_id, "voteup_count": 1, "comment_count": 0}


def test_a_second_store_on_the_same_dir_is_refused_with_busy(tmp_path):
    """失效模式 ①：两进程同时开 ⇒ 后到者 **`BUSY`**（退出码 2），**不许降级只读**。

    这里用"同进程第二次构造"代表后到者：内核按**打开的文件对象**记账，同进程的
    第二个文件对象与另一个进程对内核而言没有区别（`tests/test_lockfile.py` 同一口径）。
    """
    first = mm.MultiModelStore(tmp_path, embedding=None)
    first.create()
    try:
        with pytest.raises(mm.Busy):
            mm.MultiModelStore(tmp_path, embedding=None)
    finally:
        first.close()
    # 放锁之后必须能开：失败一次不该把目录永久锁死
    mm.MultiModelStore(tmp_path, embedding=None).close()


def test_busy_is_one_condition_on_both_paths():
    """`Busy` **双继承**是契约，不是顺手（计划 Step 2.1 / Z10）。

    * `DataDirBusy` ⇒ doc 库的既有用例（`pytest.raises(DataDirBusy)`）与
      `web.py` 的 `RuntimeError` 分支一条都不用改；
    * `ValueError` ⇒ 与 `UnsupportedFormat` / `Corrupt` 同一层，CLI 的统一出口
      本来就把 `ValueError` 打成"错误：…"。

    少任何一个基类都是"同一个条件在两条路径上分叉"，而分叉的表现是某一侧静默
    接不住（`Busy` 是子类，父类**不会**接住它）。
    """
    assert issubclass(mm.Busy, lk.DataDirBusy)
    assert issubclass(mm.Busy, ValueError)


def test_the_lock_is_taken_at_recover_begin_and_commit(tmp_path):
    """spec-1 §10.2 的**三个接线点**：`_begin` 进、`_rollback` 退。

    红的样子：只在开库时取锁 ⇒ 两个进程可以**交替**提交，`_drop_orphan_tails`
    会互截。`lock_depth` 的口径是"嵌套节段"，所以别把它当成"第二把锁"。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        assert store.lock_depth == 0, "没有事务在飞时深度必须是基线 0"
        store._begin()
        try:
            assert store.lock_depth == 1, "`_begin` 必须恰好持一层（开库长持之外的窗口）"
        finally:
            store._rollback()
        assert store.lock_depth == 0, "回滚后放锁"
    finally:
        store.close()


def test_a_successful_put_closes_the_lock_window(tmp_path, monkeypatch):
    """`_commit_atomically` 的成功路径也要把这次进入还掉（计划阻断-2）。

    红的形态：只在 `_rollback` 还深度 ⇒ `_begin` 的成功路径留下**永久 +1**、
    下一次 `_begin` 变 2、永远回不到 0，而只测回滚的用例一条都不会红。

    第二段钉 `_begin` 自己的失败路径：`_drop_orphan_tails()` 会截文件，它炸了也必须
    把刚进的锁还掉（`_begin` 在调用方的 `try` **之外**，没人替它回滚）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        store.put_row(EntityKey("answer", 1), _answer_row(1))
        assert store.lock_depth == 0, "put 成功之后窗口必须已经关闭"

        def boom():
            raise RuntimeError("夹具：开事务之后炸")

        monkeypatch.setattr(store, "_drop_orphan_tails", boom)
        with pytest.raises(RuntimeError, match="夹具"):
            store._begin()
        assert store.lock_depth == 0, "`_begin` 失败也要还锁"
    finally:
        store.close()


def test_the_lock_is_held_before_and_during_recovery(tmp_path, monkeypatch):
    """开库点与 `_recover` 接线点：锁必须在**任何读盘之前**，且恢复期间是持锁的。

    两格断言各钉一行：
    * `_load_commit` 被调用时 `held` 必须为真——否则就是"先读了半截再上锁"；
    * `_recover` 在飞时 `lock_depth` 必须是 1（开库长持 1 + `_recover` 这一段 1 = 2）
      ——否则 `_recover` 这个接线点是装饰。
    """
    seen: dict[str, object] = {}
    # 先建一个**已存在的库**：`__init__` 只对"已经有 `schema.json`"的目录取锁
    # （还没建库的目录不取，见 `test_a_directory_without_a_schema_is_not_locked_yet`）。
    seed = mm.MultiModelStore(tmp_path, embedding=None)
    seed.create()
    seed.close()

    real_load_commit = mm.MultiModelStore._load_commit
    real_recover_body = mm.MultiModelStore._recover_body

    def spy_load_commit(self):
        seen["held_at_first_read"] = self._lock.held
        return real_load_commit(self)

    def spy_recover_body(self):
        # 钉 `_recover_body` 而不是 `_recover`：后者的外壳正是"进锁/放锁"本身，
        # 换掉它就绕过了要测的那两行。
        seen["depth_during_recover"] = self.lock_depth
        return real_recover_body(self)

    monkeypatch.setattr(mm.MultiModelStore, "_load_commit", spy_load_commit)
    monkeypatch.setattr(mm.MultiModelStore, "_recover_body", spy_recover_body)
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert seen["held_at_first_read"] is True, "锁必须在任何读盘之前拿到"
        assert seen["depth_during_recover"] == 1, "`_recover` 必须真的进出锁（接线点①）"
    finally:
        store.close()


def test_a_store_created_between_the_two_checks_is_still_locked(tmp_path, monkeypatch):
    """J1：判定"不是库"之后、读盘之前，别人把目录建成了库 ⇒ **必须立刻补锁**。

    确定性模拟（不靠 `sleep`）：`schema.json` 的第一次 `is_file()` 返回 `False`
    （`__init__` 的门），第二次返回真（`_finish_open` 的门）。不补锁时的形态是
    `held_in_recover=False`——`_load` / `_load_commit` / `_recover` 全是**无锁读**；
    而且本实例没有"开库长持"⇒ 首笔 `put` 的 `_begin` 只叠 1 层、`_commit_atomically`
    就把它放掉 ⇒ `held_after_put=False`（第三个进程能与它同开）。
    """
    seed = mm.MultiModelStore(tmp_path, embedding=None)
    seed.create()
    seed.close()

    seen: dict[str, object] = {}
    real_is_file = Path.is_file
    checks = {"schema": 0}

    def fake_is_file(self):
        if self.name == "schema.json":
            checks["schema"] += 1
            if checks["schema"] == 1:
                return False              # 第一次判定：这个目录还不是库
        return real_is_file(self)

    real_recover_body = mm.MultiModelStore._recover_body

    def spy_recover_body(self):
        seen["held_in_recover"] = self._lock.held
        return real_recover_body(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    monkeypatch.setattr(mm.MultiModelStore, "_recover_body", spy_recover_body)
    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert checks["schema"] >= 2, "二次判定必须真的发生（否则这条用例没模拟到竞态）"
        assert seen["held_in_recover"] is True, \
            "第二次判定为真时必须已经持锁（否则 _load / _load_commit / _recover 全是无锁读）"
        store.put_row(EntityKey("answer", 1), _answer_row(1))
        assert store._lock.held is True, \
            "首笔 put 之后长持必须还在（J1 的连锁：只叠 1 层就会在提交时被放掉）"
    finally:
        store.close()


def test_a_dead_lock_holder_is_taken_over(tmp_path):
    """失效模式 ④：`LOCK` 里的 pid **已死** ⇒ 接管（不是永久 `BUSY`）。

    夹具用 `pid=999999`：**不存在但格式合法**，不能拿真 pid 冒充死者。
    "解析不出来"（空文件/垃圾文本/没写 `pid=`）是**另一个判定**：那不是持有者，
    按"没有已知持有者"接管——第 3 段断言这一格。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()
    lock = tmp_path / "LOCK"

    lock.write_text("pid=999999\n", encoding="utf-8")       # 不存在的 pid
    # ⚠️ 夹具假设 999999 在本机**不存在**（Windows 的 pid 远小于它）。若哪台机器的
    # pid 空间真的用到了它，这条用例会假红（`Busy` 而不是接管）——那时改用"刚退出
    # 的子进程 pid"，不要为此放宽断言。
    again = mm.MultiModelStore(tmp_path, embedding=None)     # 不许抛
    try:
        assert lock.read_text(encoding="utf-8").startswith(f"pid={os.getpid()}"), \
            "接管之后必须把自己的 pid 写回去（否则下一次还以为是死者）"
    finally:
        again.close()
    assert lock.read_text(encoding="utf-8") == "", \
        "**正常释放**要抹掉持有者记录：留着活 pid 会让下一个进程把'好好关的库'" \
        "误判成'崩溃的库'"

    lock.write_text("这不是一条持有者记录\n", encoding="utf-8")   # 解析失败
    mm.MultiModelStore(tmp_path, embedding=None).close()          # 按"没有持有者"接管


def test_a_live_lock_holder_makes_a_new_process_busy(tmp_path):
    """失效模式 ④ 的另一半：pid **活着** ⇒ `BUSY`（退出码 2）。

    ⚠️ 三个坑都在这里：
    ① **先把第一个 store `close()` 放掉内核锁**——否则子进程连 `_try_lock` 都过不去，
       测到的只是 ①，pid 判定一行都没被走到；
    ② 子进程**必须自己 `except Busy: sys.exit(2)`**——未捕获异常的退出码是 **1**，
       断言 `== 2` 恒假；
    ③ `sys.path` 不能用 `r'src'`（pytest 的 cwd 未必是仓库根，`pythonpath=["src"]`
       **不传给子进程**）⇒ 用 `Path(__file__).resolve().parents[1] / "src"`。

    这一条同时是 **pid 判定顺序**的判据：若先把 `_write_holder` 写掉再读 pid，
    读到的只会是自己的 pid ⇒ 子进程会正常开库（退 0）。
    """
    src = Path(__file__).resolve().parents[1] / "src"
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()                     # ← 内核锁必须已经放掉，只剩 LOCK 里的 pid
    (tmp_path / "LOCK").write_text(f"pid={os.getpid()}\n", encoding="utf-8")

    code = (
        "import sys\n"
        f"sys.path.insert(0, {str(src)!r})\n"
        "from sentidb.multimodel import MultiModelStore\n"
        "from sentidb.storage.segment_kind import Busy\n"
        "try:\n"
        f"    MultiModelStore({str(tmp_path)!r}, embedding=None)\n"
        "except Busy:\n"
        "    sys.exit(2)\n"
        "sys.exit(0)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 2, \
        f"子进程应退 2（BUSY），实际 {done.returncode}：{done.stderr[-400:]}"


def test_a_filesystem_without_working_locks_is_refused_by_probe(tmp_path, monkeypatch):
    """失效模式 ③：**两句柄互斥探针**失败 ⇒ `UNSUPPORTED_FORMAT` + 提示。

    "锁不互斥"的形态不是 `_try_lock → False`（那是"被别人占着" = `Busy`），而是
    **第二个文件对象也能抢到**。所以夹具让第 2 次 `_try_lock`（探针那个句柄）
    假装成功。

    探针失败也必须把自己刚拿到的真锁放掉——所以最后把桩拆了再开一次库。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()

    real_try_lock = lk._try_lock
    calls = {"n": 0}

    def fake_try_lock(fh):
        calls["n"] += 1
        # 第一次（真锁）正常；第二次（探针句柄）**假装抢到了** ⇒ 说明锁不互斥
        return True if calls["n"] >= 2 else real_try_lock(fh)

    monkeypatch.setattr(lk, "_try_lock", fake_try_lock)
    with pytest.raises(mm.UnsupportedFormat) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text and "网络盘" in text, text
    assert calls["n"] == 2, "探针只该多抢一次；多了说明有别的路径在抢锁"

    monkeypatch.setattr(lk, "_try_lock", real_try_lock)
    mm.MultiModelStore(tmp_path, embedding=None).close()   # 失败路径没漏锁


def test_a_platform_without_lock_primitives_is_refused(tmp_path, monkeypatch):
    """Z15：`supported=False` ⇒ 直接 `UNSUPPORTED_FORMAT`，**不许静默降级成没有锁**。

    模拟"平台既没有 `fcntl` 也没有 `msvcrt`"：旧代码的 `_try_lock` 遇到这种情形
    返回 `True`（"不支持当作成功"）⇒ 库在**无锁**状态下打开。这里钉死的是
    `acquire` 里的 `supported` 门：它必须在探针**之前**把这种情况报出来，而且
    诊断话术要说"平台不提供文件锁原语"（与"网络盘不互斥"是两件事）。

    必须先有库（`schema.json`）：没建库的目录按设计不取锁（见下一条用例），
    那样就够不到 `acquire`。

    "不碰锁文件"的判据必须是**零次 `open()`**，不能只比字节：`open(…, "a+b")` 不改
    内容，把 `supported` 门挪到 `open()` 之后，字节比较照样全绿。
    """
    seed = mm.MultiModelStore(tmp_path, embedding=None)
    seed.create()
    seed.close()
    lock = tmp_path / "LOCK"
    before = lock.read_bytes()

    import builtins

    real_open = builtins.open
    opened: list[str] = []

    def spy_open(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(lk, "_lock_api", None)
    monkeypatch.setattr(lk, "open", spy_open, raising=False)
    with pytest.raises(mm.UnsupportedFormat) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text and "平台不提供文件锁原语" in text, text
    assert opened == [], f"平台不支持时要**零次**打开（含 LOCK）：{opened}"
    assert lock.read_bytes() == before
    # `_try_lock` 的"不支持"必须是 True（"当作成功"），**不是 False**：
    # False 的语义是"被别人占着"，混用会把"无锁平台"诊断成 `Busy`。
    assert lk._try_lock(None) is True


def test_open_process_error_codes_say_who_is_alive():
    """J3：`OpenProcess` 的 `ERROR_ACCESS_DENIED`（5）必须判**活**。

    把 5 判死是最危险的方向：**接管一个活进程的锁 = 两个写者**。只有
    `ERROR_INVALID_PARAMETER`（87，"没有这个 pid"）才判死；其它错误保守当活。
    纯函数判据——这一格在集成路径上取决于目标进程的 ACL，造不稳。
    """
    assert lk._open_process_error_means_alive(5) is True
    assert lk._open_process_error_means_alive(87) is False
    assert lk._open_process_error_means_alive(0) is True


@pytest.mark.skipif(os.name != "nt", reason="pid 4 的 OpenProcess 行为只在 Windows 上成立")
def test_pid_4_is_treated_as_alive():
    """集成那一格：Windows 的 pid 4（System）通常以 5 拒绝访问 ⇒ 必须判活。"""
    assert lk._pid_alive(4) is True


def test_a_lock_file_that_cannot_be_opened_is_refused(tmp_path):
    """D-36 ②：**锁文件打不开**（只读文件系统 / 权限 / 名字被目录占住）⇒ 拒绝打开。

    这里用"LOCK 被一个同名目录占住"造 `OSError`（`open(…, "a+b")` 必抛），
    跨平台且不依赖权限设置。红的形态是旧行为：置 `supported=False` 然后当没锁继续开。
    """
    seed = mm.MultiModelStore(tmp_path, embedding=None)
    seed.create()
    seed.close()
    lock = tmp_path / "LOCK"
    lock.unlink()
    lock.mkdir()

    with pytest.raises(mm.UnsupportedFormat) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text and "锁文件打不开" in text, text


def test_a_raising_rollback_still_releases_the_lock_window(tmp_path, monkeypatch):
    """J7：`_rollback()` 正文中途抛异常，也必须在 `finally` 里还锁。

    正文会截文件、重开段、读边段；任何一步抛都不能跳过还锁——否则 `_txn_lock` 停在
    True、`lock_depth` 永远多一层，后续读数全失真。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        def boom():
            raise RuntimeError("夹具：回滚中途炸")

        monkeypatch.setattr(store, "_forget_segments", boom)
        store._begin()
        with pytest.raises(RuntimeError, match="夹具"):
            store._rollback()
        assert store.lock_depth == 0, "回滚正文炸了也必须回到基线"
        assert store._txn_lock is False
    finally:
        store.close()


def test_a_raising_close_still_releases_the_directory_lock(tmp_path, monkeypatch):
    """J7：`close()` 关段/关树抛异常，也必须在 `finally` 里 `release_all()`。

    不还的话这个进程自己会一直占着目录，下一次开就是 `BUSY`——而锁本来是随句柄
    关闭就会释放的，"把锁留到进程退出"没有任何理由。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_row(EntityKey("answer", 1), _answer_row(1))
    segment = next(iter(store._rows.values()))
    real_close = segment.close

    def boom():
        real_close()                     # 先真的关掉，别让句柄泄漏干扰后面的重开
        raise OSError("夹具：关段失败")

    monkeypatch.setattr(segment, "close", boom)
    with pytest.raises(OSError, match="夹具"):
        store.close()

    mm.MultiModelStore(tmp_path, embedding=None).close()   # 锁已经放掉了


def test_a_user_error_in_create_does_not_lock_the_directory(tmp_path):
    """J2：`create()` 的**校验错误**（缺列/坏索引/坏 `vector_text`）不许把目录锁到 `close()`。

    取锁必须在**全部校验之后**：否则用户把列名打错一次，目录就被锁住，另一个进程
    `create()` 只会拿到一句误导性的 `Busy`（实测退 2）。这里不 `close()` 第一个 store，
    直接让第二个 store 建库——它拿得到锁才算"校验错误没取锁"。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    with pytest.raises(ValueError, match="src_id"):
        store.create({"answer": ("body_text",)})     # 缺 PK_COLUMN：纯用户错误
    try:
        other = mm.MultiModelStore(tmp_path, embedding=None)
        other.create()                               # 若第一个还持锁，这里 Busy
        other.close()
    finally:
        store.close()


def test_a_stale_holder_record_with_our_own_pid_is_taken_over(tmp_path):
    """J6：`LOCK` 里是本进程自己的 pid ⇒ **接管**，不是 `BUSY`。

    这是安全阀：`_clear_holder` 万一写失败（盘满/权限），上一次的 pid 会留在文件里。
    没有 `holder == os.getpid()` 这一格，**同一个进程再开同一个库**会被自己的陈旧记录
    永久挡住。同进程的第二个**同时**持有会先被内核挡在 `_try_lock`，所以走到这里的
    "自己"只可能是陈迹。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()
    (tmp_path / "LOCK").write_text(f"pid={os.getpid()}\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)     # 不许抛 Busy
    again.close()


def test_a_failed_holder_write_does_not_leave_half_a_pid(tmp_path):
    """J8：`_write_holder` 写失败（盘满等）⇒ 抹回 0 字节，**不许留半条 `pid=`**。

    半条记录比没有记录更坏：下一个进程要么解析出半个 pid（指向无关进程 ⇒ 假
    `BUSY`），要么解析失败（按"没有持有者"接管，而这里其实有持有者）。
    """
    lock = lk.DataDirLock(tmp_path)

    class _BoomHandle:
        def __init__(self):
            self.calls = []

        def seek(self, position):
            self.calls.append(("seek", position))

        def truncate(self):
            self.calls.append(("truncate",))

        def write(self, data):
            self.calls.append(("write", len(data)))
            raise OSError("盘满")

        def flush(self):
            self.calls.append(("flush",))

    handle = _BoomHandle()
    lock._write_holder(handle)
    names = [call[0] for call in handle.calls]
    assert names[:3] == ["seek", "truncate", "write"], names
    assert names[3:] == ["seek", "truncate", "flush"], \
        f"写失败之后必须再抹一次（否则留下半条 pid=）：{names}"


def test_a_directory_without_a_schema_is_not_locked_yet(tmp_path):
    """还没 `create()` 的目录**不是库**：构造它不许在盘上留下任何东西。

    判据来自 CLI 的只读命令（`mm-history --store <空目录>`）：它必须**一句人话 +
    非零退出 + 递归快照前后相同**，所以"还不是库"这条路上连 `LOCK` 都不该出现。
    第一笔 `create()` 才把目录变成库并取锁（下一条断言）。
    """
    mm.MultiModelStore(tmp_path, embedding=None).close()
    assert not (tmp_path / "LOCK").exists(), "非库目录的构造不该留 LOCK"

    store = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()               # 从这一刻起目录是库：必须持锁
        assert store._lock.held
    finally:
        store.close()
    assert (tmp_path / "LOCK").exists(), "锁文件本身留着（内容是空 = 正常释放）"


def test_the_same_lock_instance_is_reentrant(tmp_path):
    """同一实例 `acquire` ×2 / `release` ×2：第一次 release 之后 `held` 仍真。

    同一句柄第二次 `_try_lock` 实测**返回 False**（`msvcrt.locking` 对同一区间
    重复加锁失败）⇒ 重入只能靠计数、**跳过内核调用**；否则 `_begin` 会把自己挡成
    `BUSY`。
    """
    lock = lk.DataDirLock(tmp_path)
    lock.acquire()
    try:
        lock.acquire()
        assert lock.depth == 2
        lock.release()
        assert lock.held, "第一次 release 只是退出一层嵌套，内核锁必须还在"
        assert lock.depth == 1
    finally:
        lock.release()
    assert not lock.held


def test_the_lock_is_released_when_opening_fails(tmp_path):
    """开库中途 `Corrupt` 之后，这个目录必须**还能再开**。

    锁不是靠 GC 放的（异常对象被引用住时 GC 不会来）：`__init__` 的
    `except BaseException` 要显式放。这里造一个 `Corrupt`（把 `versions.log`
    截到半条记录），修好之后再开一次。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_row(EntityKey("answer", 1), _answer_row(1))
    store.close()

    log = tmp_path / "versions.log"
    good = log.read_bytes()
    assert good and len(good) % 17 == 0, "夹具前提：已提交的版本账是整条记录"
    log.write_bytes(good[:5])          # 残尾：n % 17 != 0

    held = None
    with pytest.raises(mm.Corrupt):
        try:
            mm.MultiModelStore(tmp_path, embedding=None)
        except mm.Corrupt as exc:
            held = exc                  # **保留引用**：锁不能靠 GC 释放
            raise

    log.write_bytes(good)               # 修好文件
    mm.MultiModelStore(tmp_path, embedding=None).close()
    # `held` 只需要**活到函数结束**：保活引用，堵死"靠 GC 放锁"的侥幸路径。
