#!/usr/bin/env python
"""**常驻轮询器**：只要有网、就推进 P1/P2；没网就等下一轮。

    python scripts/crawl_poller.py                       # 默认每 600 秒一轮，最多 20 小时
    python scripts/crawl_poller.py --once                # 只跑一轮（排查用）
    python scripts/crawl_poller.py --dry-run             # 只探测与报告，不爬、不排
    python scripts/crawl_poller.py --interval 600 --hours 20

每一轮做四件事 ✓：

1. **探网**（TCP 连 `www.zhihu.com:443`，5 秒超时 ✓）—— 不通就睡到下一轮 ✓；
2. **补排 P1/P2**（`enqueue_tier12.py --authors --apply` ✓，幂等 ✓）——
   这一步是"要爬什么"的落点 ✓，名单从关系库反推 ✓；
3. **看一眼队列**（口径内还剩多少 pending ✓）—— **归零就收工** ✓；
4. **跑一轮爬取**（`crawl_zhihu.py --kinds …` ✓），然后按退出码决定下一步 ✓。

## 为什么 `--kinds` 就是"停止规则"（这一点很关键）

爬虫在**处理** `followees`/`followers` 的响应时才会去发现新用户 ✓
（那两类的响应会走 `discover()` ✓）。而我们只让它处理 `answer_detail` 与 `profile` ✓
⇒ 那两条发现路**一次都不会被走到** ✓ ⇒ **它不会自己滚出去** ✓✓。
队列里那约 12.4 万条"只在关注网里出现的人"的任务会一直躺着 ✓ —— 那是**故意的** ✓。

## 单实例：靠锁文件的**心跳**，不靠 PID 存活查询

`data/crawl/.poller.lock` 每一轮都会被重写 ✓（mtime 就是心跳 ✓）。
启动时若锁存在且 **mtime 比 2×interval 新** ⇒ 说明另一个轮询器还活着 ⇒ 直接退出 ✓
（不抢 ✓，也不重复爬 ✓）。用 PID 查存活在 Windows 上要靠 `os.kill(pid, 0)` ✓，
而那个调用在 Windows 上**不是**"只探测"✗ —— 不用它 ✓。

## 退出码怎么读（与爬虫约定一致）

* `2` ⇒ 被限流 / cookie 失效 ✓ ⇒ **停下并报警** ✓（这需要人来换 cookie ✓，硬撑只会更糟 ✗）；
* `3` ⇒ 断网 ✓ ⇒ 等下一轮 ✓；
* `1` ⇒ 崩 ✓ ⇒ 记数、退避 ✓（连崩 `--max-crashes` 次就停 ✓）；
* `0` ⇒ 正常 ✓ ⇒ 继续 ✓。
"""
from __future__ import annotations

import argparse
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "crawl" / "state.db"
LOCK = ROOT / "data" / "crawl" / ".poller.lock"
CRAWL = ROOT / "scripts" / "crawl_zhihu.py"
ENQUEUE = ROOT / "scripts" / "enqueue_tier12.py"


def stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def network_ok(host: str = "www.zhihu.com", port: int = 443, timeout: float = 5.0) -> bool:
    """**只探 TCP** ✓：不通就说明没网 ✓；通了也不代表 cookie 有效 ✓（那由第 4 步报 ✓）。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def in_scope_pending(kinds: tuple) -> int:
    con = sqlite3.connect(f"file:{STATE.as_posix()}?mode=ro", uri=True)
    try:
        marks = ",".join("?" * len(kinds))
        return con.execute(
            f"SELECT COUNT(*) FROM tasks WHERE state='pending' AND kind IN ({marks})",
            kinds).fetchone()[0]
    finally:
        con.close()


def done_in_scope(kinds: tuple) -> int:
    con = sqlite3.connect(f"file:{STATE.as_posix()}?mode=ro", uri=True)
    try:
        marks = ",".join("?" * len(kinds))
        return con.execute(
            f"SELECT COUNT(*) FROM tasks WHERE state='done' AND kind IN ({marks})",
            kinds).fetchone()[0]
    finally:
        con.close()


def take_lock(interval: float, who: str) -> bool:
    """拿锁 ✓。锁存在且心跳新鲜 ⇒ 返回 False（别人在跑 ✓）。"""
    if LOCK.exists():
        age = time.time() - LOCK.stat().st_mtime
        if age < 2 * interval:
            print(f"[{stamp()}] 另一个轮询器还活着（心跳 {age:.0f}s 前）⇒ 本进程退出 ✓")
            return False
        print(f"[{stamp()}] 锁是旧的（心跳 {age:.0f}s 前）⇒ 接管 ✓")
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(f"{who} {time.strftime('%Y-%m-%dT%H:%M:%S')}\n", encoding="utf-8")
    return True


def run(cmd: list, timeout: float | None = None) -> int:
    """子进程**继承** stdio ✓（不管道 ✗ —— 受限沙箱下管道会 EPERM ✓，且继承才能实时进日志 ✓）。

    `timeout` 只给**快命令**用（补排那一步 ✓）；爬取那一步不能用固定超时 ✗ ——
    它正常一轮就要 8 小时以上 ✓ ⇒ 用下面的 `run_crawl_watching_stall()` ✓。
    """
    try:
        return subprocess.run(cmd, cwd=ROOT, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        return 99                     # 自家约定：99 = 超时（见 `--max-crashes` 的处置 ✓）


def _kill_tree(pid: int) -> None:
    """杀**整棵**进程树 ✓ —— 卡住的是孙子（Playwright 的 node / 浏览器 ✓），
    只杀直接子进程会留下孤儿占着会话 ✓。"""
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                   cwd=ROOT, capture_output=True)


def run_crawl_watching_stall(cmd: list, kinds: tuple, stall_minutes: float) -> int:
    """跑一轮爬取，并**盯住 `done` 计数** ✓：长时间不动就杀树、返回 99 ✓。

    为什么盯 `done` 而不是盯输出：输出被继承进日志 ✓ 不好解析 ✗；
    而"口径内的 done 有没有涨"是**状态库里的真读数** ✓ —— 它不动就说明这一轮
    **一条都没完成** ✓，无论卡在哪一层（浏览器没起、cookie 挂了、被限流但没报 ✓）都成立 ✓。

    ⚠️ 已知边界：**一轮刚开始的几十秒**本来就还没写完第一条 ✓ ⇒
    停滞窗口（默认 10 分钟）必须显著大于"一条任务的最长耗时" ✓，
    否则会把正常的慢启动误杀 ✗。
    """
    before = done_in_scope(kinds)
    proc = subprocess.Popen(cmd, cwd=ROOT)          # stdio 继承 ✓ ⇒ 日志里能实时看到爬虫的输出 ✓
    last_done = before
    #: 连续**多少次观察**没涨（不是多少分钟 ✗）⇒ 见模块 docstring：
    #: 观察只在醒着时发生 ✓ ⇒ 合盖睡眠不会把健康的爬虫误杀 ✓。
    #: 30 秒一次 ⇒ `stall_minutes` 分钟 = `stall_minutes * 2` 次 ✓。
    quiet = 0
    limit = max(2, int(stall_minutes * 2))
    try:
        while proc.poll() is None:
            time.sleep(30)
            # ⚠️ **顺便刷心跳** ✓（2026-10-10 修）：锁原来只在**每轮开头**写一次 ✗，
            # 而一轮可以跑十几个小时 ✓（`--max-requests 20000` ÷ 33 条/分 ≈ 10 小时 ✓）
            # ⇒ 锁的 mtime 早就超过"2×interval 算新鲜"那个窗口 ✓
            # ⇒ **谁在这期间再起一个轮询器，它会认为旧的死了而"接管"** ✗✗
            # ⇒ 两个一起爬同一个 cookie ✓（而且两边都不知道 ✓）。
            # 实测就是这么发现的 ✓：锁写着 `round=2 07:53` ✓，而当时已经 11 点了 ✓。
            LOCK.write_text(f"pid={os.getpid()} round=running "
                            f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\n", encoding="utf-8")
            now = done_in_scope(kinds)
            if now != last_done:
                last_done, quiet = now, 0
                continue
            quiet += 1
            if quiet >= limit:
                print(f"  ⚠️ 连续 {quiet} 次观察（约 {quiet * 30 / 60:.0f} 分钟醒着的时间）"
                      f"done 一直停在 {now} ⇒ 杀掉整棵进程树（爬虫 + node + 浏览器）✓",
                      flush=True)
                _kill_tree(proc.pid)
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return 99
        return proc.returncode
    finally:
        if proc.poll() is None:
            _kill_tree(proc.pid)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=600, help="每轮间隔秒数（默认 600 = 10 分钟）")
    ap.add_argument("--retry-interval", type=float, default=60,
                    help="**断网 / 探网失败 / 补排失败**之后的重试间隔（默认 60 秒）✓。"
                         "它和 `--interval` 是两件事：后者是「轮与轮之间喘口气」✓，"
                         "前者是「网可能下一秒就通」✓ —— 合成一个的话，"
                         "用户刚连上网还要干等 10 分钟 ✗")
    ap.add_argument("--hours", type=float, default=20.0, help="总时限（默认 20 小时）")
    ap.add_argument("--kinds", default="answer_detail,profile",
                    help="只推进这些 kind ✓（默认就是 P1+P2 那两类 ✓）")
    ap.add_argument("--max-requests", type=int, default=20000, help="每轮请求预算")
    ap.add_argument("--sleep", type=float, default=1.5, help="爬虫内部请求间隔")
    ap.add_argument("--max-users", type=int, default=60000,
                    help="用户上限。**必须比现在大** ✗ —— 2 万已撞满时，"
                         "爬虫的发现路一个新作者都排不进去 ✓")
    ap.add_argument("--max-depth", type=int, default=2)
    ap.add_argument("--max-crashes", type=int, default=4)
    ap.add_argument("--stall-minutes", type=float, default=15.0,
                    help="口径内 done 连续多少次观察不涨就杀树重来（换算成分钟，默认 15）✓。"
                         "**它数的是「醒着时的观察次数」** ✓ ⇒ 合盖睡眠不会误杀 ✓；"
                         "**必须显著大于单条任务的最长耗时** ✓，否则会误杀慢启动的一轮 ✗")
    ap.add_argument("--once", action="store_true", help="只跑一轮")
    ap.add_argument("--dry-run", action="store_true", help="只探测与报告，不排也不爬")
    args = ap.parse_args()
    kinds = tuple(k for k in args.kinds.split(",") if k)

    # ⚠️ **干跑不碰锁** ✓（2026-10-10 修）：`--dry-run` 的"干"只是"不排不爬" ✓，
    # 而它照样会 `take_lock` ✓、退出时 `finally` 又 `unlink` ✓ ——
    # 于是**一个正在跑的轮询器的锁被它删掉** ✗✗（我就这么干了一次 ✓）。
    # 锁没了 ⇒ 下一个轮询器会毫无阻拦地起来 ⇒ 两个一起爬同一个 cookie ✓。
    if not args.dry_run:
        if not take_lock(args.interval, f"pid={os.getpid()}"):
            return 0
    deadline = time.time() + args.hours * 3600
    crashes = 0
    rounds = 0
    print(f"[{stamp()}] 轮询器启动：kinds={kinds} interval={args.interval:.0f}s "
          f"上限 {args.hours:.0f} 小时", flush=True)
    try:
        while time.time() < deadline:
            rounds += 1
            # ⚠️ 干跑**连心跳也不许写** ✓（2026-10-10 修第二次）：`--once --dry-run`
            # 照样会进这个循环 ✓ ⇒ 这一句会用**干跑进程的 pid** 覆盖掉正在跑那个轮询器的锁 ✗
            #（实测：锁从 `pid=52660 round=2` 变成了 `pid=44284 round=1` ✓）。
            # 锁是**单实例**的依据 ✓，被旁观者改写就等于没有单实例 ✓。
            if not args.dry_run:
                LOCK.write_text(f"pid={os.getpid()} round={rounds} "
                                f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\n",
                                encoding="utf-8")
            if not network_ok():
                print(f"[{stamp()}] 第 {rounds} 轮：**没有网络** ⇒ 睡 "
                      f"{args.retry_interval:.0f}s 再试 ✓", flush=True)
                if args.once:
                    return 0
                time.sleep(args.retry_interval)
                continue
            else:
                # ⚠️ **先补排、再数队列** ✓ —— 第一版是反的 ✗：全新状态下（还没排过 ✓）
                # 它会看到"口径内 pending = 0" ✓ ⇒ 立刻宣布"P1/P2 完工" ✗✗。
                # 那是一种**不会报错的假完工** ✓（正是这个项目一直在抓的那一类 ✓）。
                if not args.dry_run:
                    # 补排是**快命令**（十几秒 ✓）：给一个固定超时，卡住也算异常 ✓。
                    rc0 = run([sys.executable, str(ENQUEUE), "--authors", "--apply"],
                              timeout=900)
                    if rc0 != 0:
                        print(f"[{stamp()}] ⚠️ 补排返回 {rc0} ⇒ 本轮跳过爬取", flush=True)
                        if args.once:
                            return 0
                        time.sleep(args.retry_interval)
                        continue
                pending = in_scope_pending(kinds)
                done = done_in_scope(kinds)
                print(f"[{stamp()}] 第 {rounds} 轮：口径内 pending={pending:,} done={done:,}",
                      flush=True)
                if pending == 0:
                    print(f"[{stamp()}] **口径内队列归零 ⇒ P1/P2 完工** ✓"
                          f"（done={done:,}）—— 跑 `scripts/crawl_resume_check.py --strict` 体检 ✓")
                    return 0
                if not args.dry_run:
                    rc = run_crawl_watching_stall(
                        [sys.executable, str(CRAWL),
                         "--kinds", ",".join(kinds),
                         "--max-requests", str(args.max_requests),
                         "--max-depth", str(args.max_depth),
                         "--max-users", str(args.max_users),
                         "--sleep", str(args.sleep)],
                        kinds, args.stall_minutes)
                    if rc == 2:
                        print(f"\n[{stamp()}] **被限流 / cookie 失效 ⇒ 停下** ✗\n"
                              f"  一条没丢 ✓ —— 换个新 cookie 写回 data/.zhihu_cookie，"
                              f"再重跑本命令即可续爬 ✓", flush=True)
                        return 2
                    if rc == 3:
                        print(f"[{stamp()}]   断网 ⇒ {args.retry_interval:.0f}s 后再试 ✓"
                              f"（不是等满 {args.interval:.0f}s ✗ —— 网可能下一秒就通 ✓）",
                              flush=True)
                        if args.once:
                            return 0
                        time.sleep(args.retry_interval)
                        continue
                    elif rc in (1, 99):
                        crashes += 1
                        why = "停滞被杀" if rc == 99 else "崩溃"
                        print(f"[{stamp()}]   {why}（{crashes}/{args.max_crashes}）", flush=True)
                        if crashes >= args.max_crashes:
                            print(f"[{stamp()}] 连续 {crashes} 次异常 ⇒ 停下等人工 ✓"
                                  f"（**一条没丢** ✓，续跑重跑同一条命令 ✓）", flush=True)
                            return 1
                    else:
                        crashes = 0
            if args.once:
                return 0
            time.sleep(args.interval)
        print(f"[{stamp()}] 到时限（{args.hours:.0f} 小时）⇒ 正常收工 ✓ "
              f"（续跑：重跑同一条命令 ✓）")
        return 0
    finally:
        if not args.dry_run:                # 干跑没拿过锁 ⇒ 也不许删别人的 ✓
            LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
