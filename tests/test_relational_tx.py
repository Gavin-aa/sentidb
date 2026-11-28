"""跨表事务：中途失败两张表一起回滚、真进程被杀不留半截行、并发写不静默覆盖。

**动机不是人造的**：重抓时赞同数会变，改一条回答的赞同数要**同时**改 `users` 上的汇总。
两处不一致的话，"按获赞总数排序"与"按单条回答排序"会给出互相矛盾的答案，
而且**没有任何东西会报错**——这正是任务 9 要的三条里最贵的一条。

三条纪律（都是从本线前面几个 Task 的 G 条目里学来的，不遵守就会写出恒真的用例）：

1. **账要在别的连接上核**（Task 1 的 `test_relational_schema.py` 已经立过这条）：
   只看同一条连接里的 `SELECT`，读到的可能只是它自己的未提交视图，"其实什么都没提交"
   也会绿。本文件对每条属性都**同时**在"自己这条连接"和"新连接"上看。
2. **判据要看组件自己交出来的账**（G18）：并发那条不去猜"最后那个数应该是多少"，
   而是看第二个写者**自己读到了几、写了几**——只有它能分开"读到旧值再写回"
   （静默丢失更新）与"等到了新值再写回"。
3. **真进程被杀**（线 3 的规矩：monkeypatch 一个异常不等于进程被杀）：
   子进程先验**注入点的凭据**（它从自己连接读回的两处写入），父进程再 `kill()`。
   不验凭据的话，"子进程在注入点之前就退了"与"崩在注入点"在父进程眼里一模一样。
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from sentidb.relational.store import RelationalStore

UID = "a" * 32                       # users.user_id
ANSWER = 1                           # answers.answer_id（初始 voteup_count = 4）
SEED_USER_VOTEUP = 10                # users.voteup_count（汇总）
SEED_ANSWER_VOTEUP = 4


# ---------------------------------------------------------------- 现场与读数

def _seed(store: RelationalStore) -> None:
    """一行用户 + 一行问题 + 一行回答。汇总(10) 与单条(4) 刻意不相等：
    相等的话"更新了错的表"这类错会读不出来。

    **末尾必须提交**：python 的 `sqlite3` 在第一条 INSERT 前会隐式开一个事务，
    不提交就进 `with store.transaction():`，那时的现场已经是"事务里再开事务"——
    严格版 `BEGIN IMMEDIATE` 会当场报 `cannot start a transaction within a transaction`，
    而宽松版会把种子写入并进这次事务、再跟着它一起回滚（本文件第一版就是这么红的）。
    真实场景里"重抓"也是从**已提交**的库开始的。
    """
    store.execute("INSERT INTO users(user_id, detail_state, depth, voteup_count) "
                  "VALUES (?, 'full', 0, ?)", (UID, SEED_USER_VOTEUP))
    store.execute("INSERT INTO questions(question_id, title) VALUES (1, '问题')")
    store.execute(
        "INSERT INTO answers(answer_id, question_id, author_id, body_text,"
        " created_at, updated_at, voteup_count) VALUES (?, 1, ?, '回答', 1, 1, ?)",
        (ANSWER, UID, SEED_ANSWER_VOTEUP))
    store.commit()


def _read_user(store: RelationalStore) -> int:
    return store.execute("SELECT voteup_count FROM users WHERE user_id = ?",
                         (UID,)).fetchone()[0]


def _read_answer(store: RelationalStore) -> int:
    return store.execute("SELECT voteup_count FROM answers WHERE answer_id = ?",
                         (ANSWER,)).fetchone()[0]


def _foreign(path, sql: str, params=()):
    """**另一条连接**上的读数。提交/回滚都靠它才算数。"""
    con = sqlite3.connect(path)
    try:
        return con.execute(sql, params).fetchone()[0]
    finally:
        con.close()


def _seeded_db(path) -> None:
    with RelationalStore(path) as store:
        store.create_schema()
        _seed(store)


# ---------------------------------------------------------------- ① 中途失败：两张表一起回滚

def test_a_midway_failure_rolls_back_every_table(tmp_path):
    """中途抛异常 ⇒ **两张表都回到原状**。只回滚一张是最坏的结果：
    数据不一致，而且看起来像"成功了一半"。"""
    path = tmp_path / "t.db"
    with RelationalStore(path) as store:
        store.create_schema()
        _seed(store)

        # 括号里的 `pytest.raises` 同时钉住两件事：回滚**和**异常继续往外传
        # （`__exit__` 返回 True 的话这里会变成 DID NOT RAISE）。
        with pytest.raises(RuntimeError, match="模拟中途失败"):
            with store.transaction():
                store.execute("UPDATE answers SET voteup_count = 999 WHERE answer_id = ?",
                              (ANSWER,))
                store.execute("UPDATE users SET voteup_count = 999 WHERE user_id = ?", (UID,))
                raise RuntimeError("模拟中途失败")

        # (a) **在自己这条连接上**先看一遍。少这一条的话，"异常时什么都不做"的实现
        #     （把回滚整个删掉）照样绿：另一个连接看到的永远是最后一次 commit 的状态，
        #     那半截写入只是"挂在那儿"，还没被谁看见。
        assert _read_answer(store) == SEED_ANSWER_VOTEUP
        assert _read_user(store) == SEED_USER_VOTEUP

        # (b) 再开一个**会成功**的事务并提交。这一条是给"没回滚"的实现准备的现形台：
        #     上一次的半截写入会跟着这一次一起提交，两张表都变成 999（数据不一致且报喜）。
        with store.transaction():
            store.execute("UPDATE answers SET like_count = 7 WHERE answer_id = ?", (ANSWER,))

    # (c) 落在盘上的账：成功的那个事务在，失败的那个一点痕迹都不留。
    assert _foreign(path, "SELECT like_count FROM answers WHERE answer_id = ?",
                    (ANSWER,)) == 7
    assert _foreign(path, "SELECT voteup_count FROM answers WHERE answer_id = ?",
                    (ANSWER,)) == SEED_ANSWER_VOTEUP
    assert _foreign(path, "SELECT voteup_count FROM users WHERE user_id = ?",
                    (UID,)) == SEED_USER_VOTEUP


# ---------------------------------------------------------------- ② 真进程被杀

_DRIVER = '''\
"""崩溃演练的子进程：**提交之前**写下"自己的账"，然后停住等着被杀。

第一段事务是**正常提交**的：它给"杀进程"这件事一个对照组——
父进程要能分辨"这次 kill 只丢掉了未提交的那一段"与"这次 kill 把库毁了"。
"""
import sys
import time
from pathlib import Path

from sentidb.relational.store import RelationalStore

db, ready, uid = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
store = RelationalStore(db, timeout=10)

with store.transaction():                       # ① 会提交：answer 的赞同数 4 → 5
    store.execute("UPDATE answers SET voteup_count = 5 WHERE answer_id = 1")

with store.transaction():                       # ② 提交之前被杀：插一行 + 改汇总
    store.execute(
        "INSERT INTO answers(answer_id, question_id, author_id, body_text,"
        " created_at, updated_at, voteup_count)"
        " VALUES (99, 1, ?, '半截回答', 1, 1, 0)", (uid,))
    store.execute("UPDATE users SET voteup_count = 999 WHERE user_id = ?", (uid,))
    # ③ 凭据：从**自己这条连接**读回刚写的两处，写进 ready。
    #    "子进程在注入点之前就退了"与"崩在注入点"在父进程眼里长得一模一样（G66）。
    seen = (store.execute("SELECT count(*) FROM answers WHERE answer_id = 99").fetchone()[0],
            store.execute("SELECT voteup_count FROM users WHERE user_id = ?",
                          (uid,)).fetchone()[0])
    ready.write_text("%d|%d" % seen, encoding="utf-8")
    while True:                                 # 停在这里：commit 还没有发生
        time.sleep(0.05)
'''


def _kill_mid_transaction(tmp_path, path) -> int:
    """起真子进程、等它停在提交之前的注入点、**先验凭据**、再真 `kill()`；返回退出码。"""
    ready = tmp_path / "ready"
    driver = tmp_path / "tx_driver.py"
    driver.write_text(_DRIVER, encoding="utf-8")
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        [str(Path(__file__).resolve().parents[1] / "src")] + sys.path)
    child = subprocess.Popen(
        [sys.executable, str(driver), str(path), str(ready), UID],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment)
    try:
        deadline = time.time() + 120
        while not ready.is_file() and child.poll() is None:
            assert time.time() < deadline, "子进程没有走到注入点"
            time.sleep(0.05)
        assert child.poll() is None, f"子进程在注入点之前就退了（exit={child.poll()}）"
        child.kill()
        child.wait(timeout=60)
    finally:
        if child.poll() is None:
            child.kill()

    assert ready.read_text(encoding="utf-8") == "1|999"   # 凭据：两处写入在它自己眼里都在
    assert child.returncode != 0                          # 真被杀，不是正常退出
    return child.returncode


def test_a_process_kill_leaves_no_half_written_row(tmp_path):
    """真进程被杀（不是 monkeypatch 异常）⇒ 库能打开、没有半完成的行。

    **这条保证的归属要写清楚**：SQLite 的 WAL 保证"崩在提交之前 ⇒ 提交前的一切都没发生"，
    所以"半个页、半行"这种事不该由本用例声称是自己防住的。**本用例钉的是我们的那一半**：
    这两处写入确实在**同一个**事务里（把 `transaction()` 换成自动提交，或让事务在写第一条
    语句时就提交，两次写入就会各自落盘——那才会留下"一半新一半旧"的库）。
    判据因此是两段对照：已提交的那段**必须在**，未提交的那段**必须一点都不在**。
    """
    path = tmp_path / "t.db"
    _seeded_db(path)

    _kill_mid_transaction(tmp_path, path)

    # (a) 库还是好的：打开、完整性检查通过、`-wal` 能重放。
    con = sqlite3.connect(path)
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        con.close()

    # (b) 已提交的那一段（answer 4 → 5）在：这条挡住"kill 把整个库丢了"这种过度解读。
    assert _foreign(path, "SELECT voteup_count FROM answers WHERE answer_id = ?",
                    (ANSWER,)) == 5
    # (c) 未提交的那一段整个不在：半截插入的行没有，汇总也没被改过。
    assert _foreign(path, "SELECT count(*) FROM answers WHERE answer_id = 99") == 0
    assert _foreign(path, "SELECT count(*) FROM answers") == 1
    assert _foreign(path, "SELECT voteup_count FROM users WHERE user_id = ?",
                    (UID,)) == SEED_USER_VOTEUP

    # (d) 还写得动：被杀的那一段不会把写锁留在盘上。
    with RelationalStore(path) as store:
        with store.transaction():
            store.execute("UPDATE answers SET voteup_count = 6 WHERE answer_id = ?", (ANSWER,))
    assert _foreign(path, "SELECT voteup_count FROM answers WHERE answer_id = ?",
                    (ANSWER,)) == 6


# ---------------------------------------------------------------- ③ 并发写同一行

def test_a_concurrent_writer_does_not_silently_overwrite(tmp_path):
    """两个连接同时改同一行：后者**阻塞或失败**，不会静默覆盖。

    "静默覆盖"在这里是致命的——它是丢失更新（lost update），而且从结果上看不出来：
    两个写者各读 10、各写 11，最后盘上是 11，谁都没报错，"总数少了一次"这件事只存在于
    没人看见的中间态里。

    **判据不看"最后那个数是不是 12"**（G18：后果字段分不开两种过程），而看**第二个写者
    自己交出来的账**——它读到几、写了几：

    * 它读到 10 却写回 11 ⇒ 静默丢失更新，红；
    * 它读到 11、写回 12 ⇒ 它是在第一个写者提交**之后**才开始读的（`BEGIN IMMEDIATE`
      把写锁提到了读之前），绿；
    * 它报 `database is locked` ⇒ 它读到了旧值之后才失败，红。这一条比验收标准更严
      （"阻塞或失败"里"失败"也算过），理由见 `store.py` 的 `_Tx.__enter__`：
      "读过旧值之后的失败"要求调用方重试或整段作废，是延迟取锁的病，不是可接受的结局。
    """
    path = tmp_path / "t.db"
    _seeded_db(path)

    first_account: dict = {}
    second_account: dict = {}
    first_holding = threading.Event()      # 第一个写者已改完这一行（写锁在手）
    second_starting = threading.Event()    # 第二个写者即将进入事务
    first_may_commit = threading.Event()

    def bump(account, going_in, holding=None):
        """一个写者 = 一条**自己线程里开的**连接（`sqlite3` 默认不许跨线程用连接，
        而且真实场景里每个写者本来就是各自一条连接）+ 读-改-写一段事务。"""
        store = RelationalStore(path, timeout=10)
        if going_in is not None:
            going_in.set()
        try:
            with store.transaction():
                before = _read_user(store)
                account["read"] = before               # 先记账：写失败也留着"它读到过几"
                store.execute("UPDATE users SET voteup_count = ? WHERE user_id = ?",
                              (before + 1, UID))
                account["wrote"] = before + 1
                if holding is not None:
                    holding.set()
                    assert first_may_commit.wait(timeout=30), "测试自己没有放行第一个写者"
        except Exception as exc:                       # noqa: BLE001 —— 失败也是一种结局，要记账
            account["error"] = exc
        finally:
            store.close()

    threads = [
        threading.Thread(target=bump, args=(first_account, None, first_holding)),
        threading.Thread(target=bump, args=(second_account, second_starting)),
    ]
    try:
        threads[0].start()
        assert first_holding.wait(timeout=30), (
            f"第一个写者没能进入事务：{first_account.get('error')!r}")
        threads[1].start()
        assert second_starting.wait(timeout=30), "第二个写者没能起跑"
        # 让第二个写者真正撞在写锁上。这段 sleep **不是判据**：它早到就在 BEGIN 处等，
        # 晚到就直接读到 11——两种都对，所以不会 flake。
        time.sleep(0.3)
        first_may_commit.set()
        for thread in threads:
            thread.join(timeout=60)
            assert not thread.is_alive(), "写者没有收工"
    finally:
        first_may_commit.set()

    assert second_account.get("error") is None, (
        f"第二个写者是在读到旧值之后才失败的：{second_account.get('error')!r}")
    assert second_account["read"] == 11, (
        f"第二个写者读到的是 {second_account['read']}——它读到旧值再写回就是静默丢失更新")
    assert second_account["wrote"] == 12
    assert first_account["read"] == 10 and first_account["wrote"] == 11
    # 最后再在第三条连接上核一遍：两次自增都在盘上。
    assert _foreign(path, "SELECT voteup_count FROM users WHERE user_id = ?", (UID,)) == 12
