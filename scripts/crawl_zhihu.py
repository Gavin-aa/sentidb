#!/usr/bin/env python
"""知乎滚雪球爬虫 —— **可断点续爬**。

## 怎么做到"断点续爬"

状态分两处存，两者都是"写下去就再也丢不掉"的：

1. **`data/crawl/state.db`（SQLite）** —— 队列与进度。每个请求是一行任务，
   状态 `pending / done / gone / failed`。SQLite 给的是**原子更新**：进程随时被杀，
   已经标成 `done` 的不会退回 `pending`。
2. **`data/crawl/raw/<key>.json`** —— 响应体逐字节落盘。文件名就是请求键，
   **文件在 = 这一条抓过了**。

所以"续爬"不需要任何额外的检查点逻辑：**直接再跑一遍同一条命令**。它只会去取
`state='pending'` 的行。`--status` 可以只看进度不抓。

## 为什么用 SQLite 而不是一个 JSON 文件

因为它要**做队列**：要按状态筛选、要原子地把一条从 pending 改成 done、要记录
重试次数。JSON 文件做不到原子更新——崩在写一半就是一个坏文件。SQLite 是标准库
自带的，零依赖。

这也顺带是本项目线 4 的预演：**"工作表"本身就是一张有状态、会被并发访问、
需要事务的表**。

## 抓什么（每个用户 8 个请求）

| kind | 页数 | 拿到什么 |
|---|---|---|
| `profile` | 1 | 公开资料（25 字段） |
| `followees` | 2 | 关注列表（每人 30 字段） |
| `followers` | 2 | 粉丝列表 |
| `answers` | 1 | 回答（**含正文纯文本**） |
| `articles` | 1 | 文章（**不含正文**，只有 excerpt） |
| `pins` | 1 | 想法（结构化块，含 `own_text`） |

## 三个实测得到的硬约束（别随手改）

1. **请求只能用 `url_token`**：`members/{hex_id}/followees` 实测返回 **404**，
   而 `members/{hex_id}`（资料）与 `members/{hex_id}/answers` 却是 200。
   **子资源的行为不一致**，所以统一用 token 最安全。
2. **hex `user_id` 是稳定主键，且可以用它反查 token**（`members/{hex_id}` 返回里带
   `url_token`）。所以 token 改名不会让这个爬虫迷路——`_resync_token()` 走这条路。
3. **`answers` 端点不遵守 `limit`**：实测 `limit=20` 返回 35/39/38 条且数目不定。
   所以**翻页靠 id 去重，不靠 offset 算术**。

## 鉴权失败的处置（重要）

`401/403` **不是**"这个用户抓不到"，而是**cookie 失效**。所以它**立刻中止整轮抓取**，
绝不把队列里剩下的几百条标成 failed——那会让一次过期污染整个工作量。

## 用法

    python scripts/crawl_zhihu.py --seed cao-hao-peng-85 --max-requests 50
    python scripts/crawl_zhihu.py --status          # 只看进度
    python scripts/crawl_zhihu.py --max-requests 5000 --sleep 1.5

cookie 取法见 `scripts/recon_zhihu.py` 的说明；本脚本读同一个位置。
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CRAWL = ROOT / "data" / "crawl"
RAW = CRAWL / "raw"
DB = CRAWL / "state.db"

BASE = "https://www.zhihu.com/api/v4"

# 与 recon_zhihu.py 同一套：UA 必须是会话建立时那个，X-Zse-93 是协议版本声明。
#
# ⚠️ **这一句原来写着「实测不需要 X-Zse-96 那个真正的签名」——2026-10-01 它变成了假话。**
# 实测：换**新 cookie**（含 `z_c0` 登录态）仍 `403 code 10003`；
# **逐项对齐**真实浏览器标头（UA 机型、`Sec-Ch-Ua`、`Accept-Language`、`Accept-Encoding`、
# `Priority`）之后**仍然 403** ⇒ 差的就是那个签名。
# ⇒ 取数改成**走真浏览器**（`--engine browser`，默认）：网页端的 JS 自己会算签名。
# 最小探针实测：headless Chromium + 页面上下文 `fetch` ⇒ **200** ✓。
# `--engine http`（urllib）留着做对照，但那条**现在过不去**。
# 与 recon_zhihu.py 同一套：UA 必须是会话建立时那个。
# **2026-10-01 对齐真实浏览器**：机型从 `Android 15; Pixel 9` 换成用户抓包里那个
# `Android 16; Pixel 10` —— 指纹级差异，差一代就可能被认出来。
UA = (
    "Mozilla/5.0 (Linux; Android 16; Pixel 10) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Edg/153.0.0.0 Mobile Safari/537.36"
)

RELATION_INCLUDE = (
    "data[*].answer_count,articles_count,gender,follower_count,"
    "follower_count_text,is_followed,is_following,"
    "badge[?(type=best_answerer)].topics"
)
# 回答：**voteup_count 必须显式要**。不要的话拿到的是 reaction.statistics.like_count,
# 那是「点赞」不是「赞同」——实测同一条回答 2 vs 120，而且不会有任何东西提示你拿错了。
ANSWER_INCLUDE = (
    "data[*].content,voteup_count,comment_count,created_time,updated_time,"
    "excerpt,is_collapsed,question.title,question.id,question.created,"
    "author.name,author.id,author.url_token"
)

# 每个用户要抓的请求：(kind, page, URL 相对路径, 需要的额外 query)
SPEC: list[tuple[str, int, str]] = [
    ("profile", 0, "members/{token}"),
    ("followees", 0, "members/{token}/followees?limit=20&offset=0&include=" + RELATION_INCLUDE),
    ("followees", 1, "members/{token}/followees?limit=20&offset=20&include=" + RELATION_INCLUDE),
    ("followers", 0, "members/{token}/followers?limit=20&offset=0&include=" + RELATION_INCLUDE),
    ("followers", 1, "members/{token}/followers?limit=20&offset=20&include=" + RELATION_INCLUDE),
    ("answers", 0, "members/{token}/answers?limit=20&offset=0&include=" + ANSWER_INCLUDE),
    ("articles", 0, "members/{token}/articles?limit=20&offset=0"),
    ("pins", 0, "members/{token}/pins?limit=20&offset=0"),
]

# 这些 kind 的响应里含"用户对象数组"，要从中发现新用户继续扩展
DISCOVERY_KINDS = {"followees", "followers"}


#: 每页多少条（与 `ROOT_SPEC` 模板里的 `limit=20` **必须一致** ✓ ——
#: 不一致的话 `offset = PAGE_SIZE * page` 就会跳页或重页 ✗）。
PAGE_SIZE = 20

#: 每个"根"最多翻几页。**真正的判据是响应里的 `paging.is_end`** ✓ ——
#: 这只是兜底：一个反常的响应若永远说"没到底"，没这个上限就会无限排页 ✗。
MAX_ROOT_PAGES = 8

#: **非用户为根**的端点：`kind -> (页数上限, 模板)`。
#: `{token}` 是根 id（问题 id / 回答 id），`{offset}` 是分页偏移。
#:
#: 与 `SPEC` 的差别：`SPEC` 是**每用户**的模板（`{token}` = 用户的 url_token）✓，
#: 这一个的根是问题/回答 ✓。
ROOT_SPEC: dict[str, tuple[int, str]] = {
    # ⚠️ **没有 `question` 这个 kind**（2026-10-02 实测）：`questions/{qid}` 这个端点
    # 本身返回 **403 code 10003** ✗（"请求参数异常"，与签名那次同一个错误码 ✓ ——
    # 而 `members/{token}` 与 `comment_v5/...` 同时都是 200 ✓ ⇒ 是**这个端点被挡** ✗）。
    # 而**本来也不需要它** ✓：设计文档写着"问题（从回答里去重）**只从回答的嵌套对象里得到**" ✓
    # —— `questions/{qid}/answers` 的每条回答里就带着 `question.id` ✓。
    # **留着一个必 403 的任务会让整轮死在它上面** ✗（403 的处置是中止整轮 ✓）。
    "question_answers": (
        MAX_ROOT_PAGES,
        "questions/{token}/answers?limit=20&offset={offset}&include=" + ANSWER_INCLUDE),
    # ⚠️ 评论要用 **`comment_v5`** 那一版（2026-10-02 用户给的、已探通 ✓）：
    #      `/api/v4/comment_v5/answers/{aid}/root_comment?order_by=score&limit=20&offset=`
    #    旧的 `answers/{id}/comments` 不是它 ✗。实测响应：顶层有 `data` + `paging`
    #    （`is_end` / `totals` ✓），每条评论带 **`author.url_token`** ✓ —— 扩散靠的就是它 ✓；
    #    还带 `child_comments` / `child_comment_count`（**回复**那条边也在 ✓，这轮先不用）。
    "answer_comments": (
        MAX_ROOT_PAGES,
        "comment_v5/answers/{token}/root_comment?order_by=score&limit=20&offset={offset}"),
}

#: 这些 kind 的响应里含**回答数组** ⇒ 从中发现作者（用户）与"这条回答的评论"
ANSWER_ARRAY_KINDS = {"answers", "question_answers"}
#: 这些 kind 的响应里含**评论数组** ⇒ 从中发现评论作者（用户）
COMMENT_ARRAY_KINDS = {"answer_comments"}


# ---------------------------------------------------------------- 状态

def open_db() -> sqlite3.Connection:
    CRAWL.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")          # 崩溃安全 + 并发读
    con.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            user_id   TEXT PRIMARY KEY,
            url_token TEXT,
            name      TEXT,
            depth     INTEGER NOT NULL,
            found_via TEXT,                          -- 从谁那里发现的（溯源）
            expanded  INTEGER NOT NULL DEFAULT 0,
            gone      INTEGER NOT NULL DEFAULT 0     -- 资料 404（账号不可见）
        );
        CREATE TABLE IF NOT EXISTS tasks(
            key        TEXT PRIMARY KEY,
            kind       TEXT NOT NULL,
            user_id    TEXT NOT NULL,
            url_token  TEXT NOT NULL,
            page       INTEGER NOT NULL,
            depth      INTEGER NOT NULL DEFAULT 0,   -- 2026-10-02：根任务也要有深度
            state      TEXT NOT NULL,                -- pending/done/gone/failed
            status     INTEGER,
            n_bytes    INTEGER,
            attempts   INTEGER NOT NULL DEFAULT 0,
            note       TEXT,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS tasks_state ON tasks(state);
        CREATE INDEX IF NOT EXISTS tasks_user  ON tasks(user_id);
    """)
    # ---- 模式迁移（2026-10-02）
    #
    # ⚠️ `CREATE TABLE IF NOT EXISTS` **不管"表已存在但少一列"** ✗ —— 现有库
    # （9k+ 行任务）早就建过表了 ⇒ 上面那句对它是**空操作** ✗ ⇒ 必须显式 `ALTER`。
    cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
    if "depth" not in cols:
        con.execute("ALTER TABLE tasks ADD COLUMN depth INTEGER NOT NULL DEFAULT 0")
        # 老行回填：老任务都是**用户任务** ⇒ 深度从 `users` 里取 ✓
        # （根任务是这一版才有的，老库里没有 ✓）。
        con.execute(
            "UPDATE tasks SET depth = COALESCE("
            "  (SELECT u.depth FROM users u WHERE u.user_id = tasks.user_id), 0)")
        print("  （迁移：tasks 加了 depth 列并回填了老行）")
    con.commit()
    return con


def task_key(user_id: str, kind: str, page: int) -> str:
    return f"{user_id}__{kind}_p{page}"


def enqueue_user(con: sqlite3.Connection, user_id: str, url_token: str,
                 depth: int, found_via: str | None) -> int:
    """把用户写进表并为它排 8 个任务。已存在的任务不动（幂等）。"""
    con.execute(
        "INSERT OR IGNORE INTO users(user_id,url_token,name,depth,found_via) VALUES(?,?,?,?,?)",
        (user_id, url_token, None, depth, found_via),
    )
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    added = 0
    for kind, page, tpl in SPEC:
        key = task_key(user_id, kind, page)
        cur = con.execute(
            "INSERT OR IGNORE INTO tasks(key,kind,user_id,url_token,page,depth,state,updated_at) "
            "VALUES(?,?,?,?,?,?,'pending',?)",
            (key, kind, user_id, url_token, page, depth, now),
        )
        added += cur.rowcount
    con.commit()
    return added


def enqueue_user_kinds(con: sqlite3.Connection, user_id: str, url_token: str,
                       depth: int, found_via: str | None,
                       kinds: tuple[str, ...] | None = None) -> int:
    """只排**点名的**那几类用户任务（幂等）。`kinds=None` ⇒ 回到 `SPEC` 全部 8 类。

    为什么要这个收窄版：`enqueue_user()` 一定会把**关注网**（followees / followers ✓）
    也排进去 ✓，而"以用户为中心"这条线定了"只在关注网里出现的人不爬" ✓ ——
    那就不能用它 ✗。这个函数让调用方**只说他要什么** ✓。

    用的仍然是**同一份** `SPEC` 与**同一个** `task_key()` ✓（URL 模板只有一处真值 ✓）。

    与 `enqueue_user` 的另一个差别：**这里没有 `max_users` 那道闸** ✓。
    那道闸在 `_enqueue_authors` 里 ✗，而它现在正卡着（2 万上限已撞满 ✓）
    ⇒ 走正常发现路一个新作者都排不进去 ✓。显式入队就是要绕开它 ✓：
    **谁进来由调用方决定** ✓，这正是"停止规则"该有的样子 ✓。
    """
    con.execute(
        "INSERT OR IGNORE INTO users(user_id,url_token,depth,found_via) VALUES(?,?,?,?)",
        (user_id, url_token, depth, found_via),
    )
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    picked = [item for item in SPEC if kinds is None or item[0] in kinds]
    added = 0
    for kind, page, _tpl in picked:
        key = task_key(user_id, kind, page)
        cur = con.execute(
            "INSERT OR IGNORE INTO tasks(key,kind,user_id,url_token,page,depth,state,updated_at) "
            "VALUES(?,?,?,?,?,?,'pending',?)",
            (key, kind, user_id, url_token, page, depth, now),
        )
        added += cur.rowcount
    con.commit()
    return added


def enqueue_root(con: sqlite3.Connection, root_id: str, kind: str, page: int,
                 depth: int, found_via: str | None, next_url: str | None = None) -> int:
    """排一条**以问题/回答为根**的任务（幂等）。返回新增条数。

    `found_via` 现在只用于人看（`tasks` 没有这一列），所以这里接住但不落库 ✓ ——
    溯源信息在 `users.found_via` 上 ✓。
    """
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    key = task_key(root_id, kind, page)
    # `next_url` 存进 `note` ✓：`run()` 看到它以 `http` 开头就**照它抓** ✓
    # （`paging.next` 带游标，不是 `20*page` ✗ —— 见 run() 里的注释）。
    cur = con.execute(
        "INSERT OR IGNORE INTO tasks(key,kind,user_id,url_token,page,depth,state,note,"
        "updated_at) VALUES(?,?,?,?,?,?,'pending',?,?)",
        (key, kind, root_id, root_id, page, depth, next_url, now),
    )
    return cur.rowcount


def enqueue_question(con: sqlite3.Connection, qid: str, depth: int,
                     found_via: str | None) -> int:
    """把一个问题排进去：**它下面的回答**（第 0 页；后续页按 `paging.is_end` 续）。

    只排回答、**不排"问题自身"** ✓ —— 那个端点 403（见 `ROOT_SPEC` 上的注释 ✓），
    而且问题本身从回答的嵌套对象里就能得到 ✓。
    """
    added = enqueue_root(con, qid, "question_answers", 0, depth, found_via)
    con.commit()
    return added


def enqueue_answer_comments(con: sqlite3.Connection, aid: str, depth: int,
                            found_via: str | None) -> int:
    """把一条回答的**评论**排进去（第 0 页；后续页按 `paging.is_end` 续）。"""
    added = enqueue_root(con, aid, "answer_comments", 0, depth, found_via)
    con.commit()
    return added


# ---------------------------------------------------------------- 取数

def read_cookie() -> str:
    cookie = os.environ.get("ZHIHU_COOKIE")
    if cookie:
        return cookie.strip()
    path = ROOT / "data" / ".zhihu_cookie"
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    raise SystemExit("没有 cookie：设 ZHIHU_COOKIE 或写 data/.zhihu_cookie")


# ---------------------------------------------------------------- 取数引擎
#
# ## 为什么有两个引擎
#
# `http` 那条（urllib）**现在过不去**：换新 cookie、逐项对齐真实浏览器标头之后
# 仍然是 `403 code 10003`（"请求参数异常"）⇒ 差的是**签名**（`X-Zse-96`）。
# 爬虫原先的 docstring 写着"实测不需要它"——那是写的时候；知乎现在要了。
#
# `browser` 那条让**真浏览器**去发请求：网页端的 JS 自己会算那个签名。
# 实测（2026-10-01，headless Chromium）：页面上下文里
# `fetch('/api/v4/members/<token>')` ⇒ **200** ✓。
#
# ## 形状

class BrowserFetcher:
    """整个进程共用一个 Chromium + 一个停在 `zhihu.com` 的页面。

    **为什么共用**：每个请求都开一次浏览器要好几秒 ✗，而且每次都要重新握手 ✗。
    一个进程一个实例，`fetch` 只做一次 `page.evaluate` ✓。
    """

    def __init__(self, cookie: str):
        self._cookie = cookie
        self._pw = None
        self._build()

    def _build(self) -> None:
        """（重）建浏览器与页面。**自愈用**：页面死了就重建一次再试。"""
        from playwright.sync_api import sync_playwright          # 惰性：只有用 browser 才需要它

        if self._pw is None:
            self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        self._ctx = self._browser.new_context(
            user_agent=UA, locale="zh-CN",
            viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True,
        )
        self._ctx.add_cookies(_cookie_pairs(self._cookie))
        self._page = self._ctx.new_page()
        # 只打开一次首页：之后所有请求都在**页面上下文**里发（同源 ✓、签名由站点自己算 ✓）
        self._page.goto("https://www.zhihu.com/", wait_until="domcontentloaded", timeout=60000)

    def _one(self, url: str) -> tuple[int | str, bytes]:
        got = self._page.evaluate(
            """async (u) => {
                const r = await fetch(u, {credentials: 'include'});
                const t = await r.text();
                return {status: r.status, body: t};
            }""", url)
        return got["status"], got["body"].encode("utf-8")

    def get(self, url: str) -> tuple[int | str, bytes]:
        """取一次。**失败先自愈重建再试一次** —— 别让一次浏览器打嗝把任务标 failed。

        这与爬虫在 401/403 上的处置是同一条纪律（"一次过期不该污染整个工作量"），
        只是那次挡的是 cookie、这次挡的是**浏览器本身**。
        """
        try:
            return self._one(url)
        except Exception as first:                                # noqa: BLE001
            try:
                self.close()
                self._build()
                return self._one(url)
            except Exception as second:                           # noqa: BLE001
                return type(second).__name__, (
                    f"浏览器两次都失败：{type(first).__name__}: {first} / "
                    f"{type(second).__name__}: {second}").encode("utf-8")

    def close(self) -> None:
        """**全拆**（含 Playwright 实例本身）。

        ⚠️ 必须把 `_pw` 置回 `None`：否则 `get()` 自愈时先 `close()` 再 `_build()`，
        而 `_build()` 看到 `_pw` 非空就会**复用一个已经停掉的实例** ✗ ⇒ 自愈失败
        （实测抓到过：`TargetClosedError: … has been closed`）。
        """
        for step in (lambda: self._ctx.close(), lambda: self._browser.close(),
                     lambda: self._pw.stop()):
            try:
                step()
            except Exception:                                     # noqa: BLE001
                pass
        self._pw = None


def _cookie_pairs(cookie: str) -> list[dict]:
    """`a=1; b=2` → Playwright 要的 `[{name,value,domain,path}, …]`。**不打印内容**。"""
    out = []
    for part in cookie.split(";"):
        part = part.strip()
        if part and "=" in part:
            name, _, value = part.partition("=")
            out.append({"name": name.strip(), "value": value.strip(),
                        "domain": ".zhihu.com", "path": "/"})
    return out


_FETCHER: BrowserFetcher | None = None


def _browser_fetch(url: str, cookie: str) -> tuple[int | str, bytes]:
    """浏览器这条路取一个 URL。**异常一律转成"连接错误"信号** ✓（2026-10-02 补）。

    为什么必须有这段 try：浏览器这条路的失败**不是返回状态码，是抛异常** ✗ ——
    DNS 挂了、连接被重置、`goto` 超时都会抛。2026-10-02 夜里就是这么停的：

        playwright._impl._errors.Error: Page.goto: net:ERR_NAME_NOT_RESOLVED

    没接住 ⇒ 未捕获异常 ⇒ **退出码 1（崩溃）** ✗ ⇒ 监工按"崩了"计数 ⇒
    崩 4 次**彻底停手** ✗ —— 而它其实是**断网/DNS** ✓，`NetworkDown` 的 docstring
    本来就写着这一条 ✓（"连续连接错误（断网/DNS/浏览器打盹）"）✓。

    形状**照抄 `http` 那条路**（同文件 433-434 行 ✓）：状态码位置放**异常类名** ✓ ——
    于是它自然汇进 `run()` 里现成的 `isinstance(status, str)` 那一支 ✓ ⇒
    连续 2 次 ⇒ `NetworkDown` ⇒ 退出码 3 ⇒ 监工睡一会儿重试 ✓。
    """
    global _FETCHER
    try:
        if _FETCHER is None:
            _FETCHER = BrowserFetcher(cookie)
        return _FETCHER.get(url)
    except Exception as exc:  # noqa: BLE001
        # 半坏的浏览器**别复用**：不重建的话下次进来还是它 ✗。
        # `close()` 尽力而为（它自己也可能已经坏了 ✓）。
        if _FETCHER is not None:
            try:
                _FETCHER.close()
            except Exception:  # noqa: BLE001
                pass
            _FETCHER = None
        head = str(exc).splitlines()[0][:160] if str(exc) else ""
        return type(exc).__name__, head.encode("utf-8")



def fetch(path: str, cookie: str, engine: str = "browser") -> tuple[int | str, bytes]:
    """取一个端点。`engine="browser"`（默认）走真浏览器——**签名由站点自己算**。"""
    if engine == "browser":
        return _browser_fetch(BASE + "/" + path, cookie)
    headers = {
        "User-Agent": UA, "Cookie": cookie, "Referer": "https://www.zhihu.com/",
        "Accept": "*/*",
        # 浏览器发的是 `zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6` —— 逐字对齐
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
        # ⚠️ **刻意只请求 gzip/deflate**：浏览器的 `br`/`zstd` 标准库解不了，
        # 请求了却解不开比不请求更糟。
        "Accept-Encoding": "gzip, deflate",
        "X-Requested-With": "fetch", "X-Zse-93": "101_3_3.0",
        # 浏览器还发这两个（缺了就是指纹差异）
        "Sec-Ch-Ua": '"Microsoft Edge";v="153", "Not_A Brand";v="8", "Chromium";v="153"',
        "Priority": "u=1, i",
        "Sec-Ch-Ua-Mobile": "?1", "Sec-Ch-Ua-Platform": '"Android"',
        "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }
    req = urllib.request.Request(BASE + "/" + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            blob = resp.read()
            # 我们请求了 gzip/deflate ⇒ 要自己解（urllib 不替你做）
            enc = (resp.headers.get("Content-Encoding") or "").lower()
            if enc == "gzip":
                blob = gzip.decompress(blob)
            elif enc == "deflate":
                blob = zlib.decompress(blob, -zlib.MAX_WBITS)
            return resp.status, blob
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__, str(exc).encode("utf-8")


#: 403 的**两种**含义 —— 实测（2026-10-13）它们混在同一个状态码里 ✗。
#:
#: ① **登录态被撤**：响应带 `need_login` / `unhuman`（跳 `/account/unhuman`）✓
#:    ⇒ 真的失效 ⇒ **立刻中止整轮** ✓（这条原来的处置是对的 ✓）。
#: ② **风控节流**：响应是 `{"error":{"message":"请求参数异常…","code":10003}}` ✓
#:    ⇒ **不是失效** ✗ —— 实测：同一条 cookie 在两次 403 之间**能正常返回 200** ✓
#:    （2026-10-13：抓 20~50 条被掐一次 ✓，换新 cookie 一样 ✓，
#:     把间隔从 1.5 秒放到 2 秒只是**推迟** ✓ ⇒ 它按**条数**计，不是按速率 ✓）
#:    ⇒ 处置必须是**退避后继续** ✓，否则每两分钟白跑一轮 ✗
#:    （那天早上就是这么起来的：10:09 起、10:10:46 停 ✓，只抓到 20 条 ✓）。
def classify_403(body: bytes) -> str:
    """`"auth"` = 登录态被撤 ✓（中止整轮）；`"throttle"` = 被节流 ✓（退避继续）。

    ⚠️ **未知的 403 一律判成节流** ✓ —— 只有看到明确的登录信号才当中止 ✓。
    理由：把它当中止会让爬虫**停着不动** ✗，那是更坏的一边 ✓；
    而"无脑重试"这条错路的出口由 `THROTTLE_GIVE_UP` 管着 ✓（连续太多次就认输停下 ✓）。
    """
    text = body[:400].decode("utf-8", "replace")
    return "auth" if ("need_login" in text or "unhuman" in text) else "throttle"


#: 节流的退避参数 ✓。
#:
#: ⚠️ **2026-10-13 从「保守档」换成「激进档」** ✓ —— 用户拍的板 ✓（"你换吧" ✓）。
#: 保守档是 45 / 300 / 8（耐心约 25 分钟 ✓）；实测那半天**空洞占 56%** ✗
#: ⇒ 吞吐掉到 15.2 条/分钟 ✓，而 10-11 之前是 33 条/分钟且**零节流** ✓。
#:
#: ⚠️ 换档的**代价必须写在这里** ✗：12 秒起 ⇒ 被掐之后**更快地再撞一次** ✓，
#: 理论上更容易从"被节流"升级成"被封" ✗ —— 而 10-11 那次封了 **45 小时** ✗✗。
#: **这一点无法用一个下午的 A/B 测出来** ✗（要几小时才显形 ✓）⇒ 只能靠人判断 ✓。
THROTTLE_FIRST = 12.0
THROTTLE_CAP = 90.0
THROTTLE_GIVE_UP = 8


class AuthExpired(Exception):
    """cookie 失效。**必须中止整轮**，不能把剩余任务标失败。"""


class NetworkDown(Exception):
    """连续连接错误（断网/DNS/浏览器打盹）。

    **与 `AuthExpired` 同一类**：暂时且全局 ⇒ **中止整轮**，而不是把任务一个个标 failed。

    2026-10-01 夜里断网一夜，就因为没这条：连接错误落进"普通失败"⇒ 重试耗尽 ⇒
    **42 条被标成 failed** ✗（后来由主控退回重跑 ✓）。
    403 那条"一次过期不该污染整个工作量"的纪律，对断网同样成立 ✓。
    """


def discover(con: sqlite3.Connection, user_id: str, kind: str, body: bytes,
             depth: int, max_depth: int, max_users: int) -> int:
    """从关注/粉丝响应里发现新用户，按 depth+1 排队。返回新增人数。

    **两个上限是必须的，不是保守**：从种子出发每层 ×40（每人两页关注 + 两页粉丝），
    第二层就是六千多人、五万多任务。没有上限的 BFS 不是"抓得多"，是"跑不完"。
    """
    if kind not in DISCOVERY_KINDS or depth >= max_depth:
        return 0
    try:
        data = json.loads(body.decode("utf-8")).get("data") or []
    except Exception:
        return 0
    have = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    new = 0
    for u in data:
        uid, tok = u.get("id"), u.get("url_token")
        if not uid or not tok:
            continue
        if have + new >= max_users:
            break
        cur = con.execute(
            "INSERT OR IGNORE INTO users(user_id,url_token,name,depth,found_via) "
            "VALUES(?,?,?,?,?)",
            (uid, tok, u.get("name"), depth + 1, user_id),
        )
        if cur.rowcount:
            enqueue_user(con, uid, tok, depth + 1, user_id)
            new += 1
    con.commit()
    return new


def discover_root_edges(con: sqlite3.Connection, kind: str, token: str, page: int,
                        body: bytes, depth: int, args) -> int:
    """从"根"响应里发现**新的边**（2026-10-02）。返回新发现的用户数。

    三件事，都在这里：

    1. **回答数组**（`answers` / `question_answers`）⇒ 每条回答的**作者**进 `users`；
    2. **回答数组** ⇒ 每条回答排一个 `answer_comments`（**这就是循环的那条边** ✓）；
    3. **评论数组**（`answer_comments`）⇒ 每条评论的**作者**进 `users`。

    再加上**续页**：响应里 `paging.is_end` 说没到底 ⇒ 排下一页 ✓（`MAX_ROOT_PAGES` 兜底 ✓）。

    ⚠️ 三件事都受 `args.max_depth` 管 ✓ —— 与 `discover` 同一套口径 ✓（不另发明一套 ✓）。
    """
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception:
        return 0
    items = payload.get("data") or []
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    new_users = 0

    # ---- 续页：**跟 `paging.next` 的完整 URL 走** ✓（不是 `20*page` ✗，见 run() 的注释）
    if kind in ROOT_SPEC:
        max_pages = ROOT_SPEC[kind][0]
        paging = payload.get("paging") or {}
        nxt = paging.get("next")
        if not paging.get("is_end") and isinstance(nxt, str) and nxt and page + 1 < max_pages:
            added = enqueue_root(con, token, kind, page + 1, depth, f"page:{kind}",
                                 next_url=nxt)
            if added and page == 0:
                # ⚠️ **只在第 0 页打这一行**：实测这条日志会把输出刷成几十万行 ✗
                # （每条回答最多 8 页 ⇒ 上万条回答就是上万行 ✓），
                # 把真正要紧的行（本轮的进度与收尾读数）全冲掉了 ✗。
                print(f"    ⇒ 有续页，已按 paging.next 排上")
            con.commit()

    # ---- 回答数组：作者进 users + 每条回答排评论
    if kind in ANSWER_ARRAY_KINDS:
        for a in items:
            aid = a.get("id")
            if aid and args.comments and depth < args.max_depth:
                enqueue_answer_comments(con, str(aid), depth, f"answers:{kind}")
        new_users += _enqueue_authors(con, items, depth, args, f"answer:{kind}")

    # ---- 评论数组：作者进 users
    if kind in COMMENT_ARRAY_KINDS:
        new_users += _enqueue_authors(con, items, depth, args, f"comment:{token}")

    con.commit()
    return new_users


def _enqueue_authors(con: sqlite3.Connection, items: list, depth: int, args,
                     found_via: str) -> int:
    """从一串含 `author` 的对象里发现新用户（评论与回答共用）。返回新增人数。

    上限与 `discover()` 同一套：`depth >= max_depth` 直接不扩 ✓、`max_users` 硬顶 ✓。
    """
    if depth >= args.max_depth:
        return 0
    new = 0
    for item in items:
        author = item.get("author") or {}
        uid, tok = author.get("id"), author.get("url_token")
        if not uid or not tok:
            continue                      # 匿名/已注销：没有 url_token 就没法开会话
        have = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if have >= args.max_users:
            break
        if con.execute("SELECT 1 FROM users WHERE user_id=?", (uid,)).fetchone():
            continue                      # 已经在表里（也就已经排过它的 8 个任务 ✓）
        enqueue_user(con, uid, tok, depth + 1, found_via)
        new += 1
    return new


def enqueue_answer_details(con: sqlite3.Connection, body: bytes) -> int:
    """从一页回答里取出 id，为每条排一个 `answer_detail` 任务。

    **为什么赞同数要单独抓**：实测 `/members/{token}/answers`（列表）**不返回
    `voteup_count`**，而且它无视 include 里对它的请求；只有 `/answers/{id}`（单条）
    才给。列表里能拿到的是 `reaction.statistics.like_count`——那是**「点赞」**，
    不是「赞同」（实测同一条回答 2 vs 120，两个指标）。

    **为什么单独成一个 kind 而不是并进每用户那 8 个请求**：这条开销随回答数线性增长。
    depth 1 是约 1.4 千次；depth 2 会变成十万次量级。做成独立的 kind 之后，
    它有自己的预算（`--answer-details`），加规模时可以只抓一部分、或者不抓。
    """
    try:
        data = json.loads(body.decode("utf-8")).get("data") or []
    except Exception:
        return 0
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    added = 0
    for a in data:
        aid = a.get("id")
        if not aid:
            continue
        key = f"{aid}__answer_detail_p0"
        cur = con.execute(
            "INSERT OR IGNORE INTO tasks(key,kind,user_id,url_token,page,state,updated_at) "
            "VALUES(?,?,?,?,0,'pending',?)",
            (key, "answer_detail", aid, aid, now))
        added += cur.rowcount
    con.commit()
    return added


def resolve_seed(cookie: str, seed_token: str, engine: str = "browser") -> tuple[str, str]:
    """先把种子的真 `user_id` 解析出来，**再**入队。

    一开始想省这一次请求，用 url_token 当占位 id——结果是留下一行假的 `users` 记录，
    抓到真资料后还得把它标成 gone。**一次请求换一张干净的表，划算。**
    """
    status, body = fetch(f"members/{seed_token}", cookie, engine)
    if isinstance(status, str):
        # **连接错误**（DNS / 断网 / 浏览器打盹 ⇒ `_browser_fetch` 转出来的字符串 ✓）。
        #
        # 2026-10-02 夜里的现场：`Page.goto: net::ERR_NAME_NOT_RESOLVED` 从浏览器
        # 那条路**原样抛出去** ✗ ⇒ 未捕获 ⇒ 退出码 1（**崩溃**）⇒ 监工按"崩了"计数 ⇒
        # 崩 4 次**彻底停手** ✗。而它其实是**断网** ✓ —— `NetworkDown` 的 docstring
        # 本来就写着"连续连接错误（**断网/DNS**/浏览器打盹）" ✓，也就是这早在设计范围内 ✓。
        #
        # 所以这里**不能** `SystemExit` ✗：那是"种子这个人不存在"的意思 ✓，
        # 而连接错误是**临时且全局**的 ✓，与 403 同一类 ⇒ 中止整轮、队列不动 ✓
        # ⇒ 退出码 3 ⇒ 监工睡一会儿自动重试 ✓。
        raise NetworkDown(f"解析种子时连接错误（{status}）："
                          f"{body[:120].decode('utf-8', 'replace')}——**已中止整轮**，"
                          f"队列未受影响；网络恢复后重跑同一条命令即可续爬。")
    if status != 200:
        raise SystemExit(f"解析种子失败：HTTP {status} {body[:150].decode('utf-8', 'replace')}")
    p = json.loads(body.decode("utf-8"))
    uid = p.get("id")
    if not uid:
        raise SystemExit(f"种子的响应里没有 id：{list(p)[:12]}")
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / f"{uid}__profile_p0.json").write_bytes(body)
    return uid, p.get("url_token") or seed_token


# ---------------------------------------------------------------- 主循环

def run(args: argparse.Namespace) -> int:
    cookie = read_cookie()
    con = open_db()
    RAW.mkdir(parents=True, exist_ok=True)

    # 先把种子的真 user_id 解析出来，再入队——不留下占位行
    if args.seed_kind == "user":
        seed_id, seed_token = resolve_seed(cookie, args.seed, args.engine)
        enqueue_user(con, seed_id, seed_token, 0, None)
    elif args.seed_kind == "question":
        # 问题为根：它自己 + 它下面的回答（回答的作者进 users、每条回答排评论 ⇒ 循环开始 ✓）
        n = enqueue_question(con, args.seed, 0, "seed:question")
        print(f"  种子=问题 {args.seed}：排了 {n} 条根任务 ✓")
    else:
        # 回答为根：先拿这条回答的作者（从 `answers/{id}` 里读 ✓），再排"它的评论"
        status, body = fetch(f"answers/{args.seed}", cookie, args.engine)
        if status != 200:
            raise SystemExit(f"解析种子回答失败：HTTP {status}")
        RAW.mkdir(parents=True, exist_ok=True)
        (RAW / f"{args.seed}__answer_detail_p0.json").write_bytes(body)
        con.execute(
            "INSERT OR IGNORE INTO tasks(key,kind,user_id,url_token,page,depth,state,"
            "updated_at) VALUES(?,?,?,?,?,?, 'done', ?)",
            (task_key(args.seed, "answer_detail", 0), "answer_detail", args.seed,
             args.seed, 0, 0, time.strftime("%Y-%m-%dT%H:%M:%S")))
        author = (json.loads(body.decode("utf-8")).get("author") or {})
        if author.get("id") and author.get("url_token"):
            enqueue_user(con, author["id"], author["url_token"], 1, "seed:answer")
        n = enqueue_answer_comments(con, args.seed, 0, "seed:answer")
        print(f"  种子=回答 {args.seed}：作者={author.get('url_token')}，排了 {n} 条评论任务 ✓")
    con.commit()
    con.commit()

    done = gone = failed = discovered = 0
    consecutive_auth = 0
    consecutive_net = 0
    consecutive_throttle = 0

    for _ in range(args.max_requests):
        # `--kinds`：**跑什么由口径决定，不由队列深度决定** ✓（2026-10-03 加）。
        # 待办是 FIFO（`ORDER BY rowid`）✓，而队列里约 12.4 万条（68%）是
        # "只在关注网里出现的人"的关注网与内容 ✓ —— 那些按本轮口径**不做** ✗。
        # 不过滤的话，爬虫会安静地花大约 5 天去干它们 ✗（而且**不会报错** ✗）。
        # 名单仍然只有一处真值（`tasks` 表 ✓）：这里只是**筛选条件** ✓，不是第二份名单 ✓。
        if args.kinds:
            marks = ",".join("?" * len(args.kinds))
            row = con.execute(
                "SELECT key,kind,user_id,url_token,page,attempts,depth,note FROM tasks "
                f"WHERE state='pending' AND kind IN ({marks}) ORDER BY rowid LIMIT 1",
                tuple(args.kinds),
            ).fetchone()
        else:
            row = con.execute(
                "SELECT key,kind,user_id,url_token,page,attempts,depth,note FROM tasks "
                "WHERE state='pending' ORDER BY rowid LIMIT 1"
            ).fetchone()
        if row is None:
            # 队列空了：把还没展开的用户展开（正常情况下 discover 已经排过）
            left = con.execute(
                "SELECT user_id,url_token,depth FROM users WHERE expanded=0 AND gone=0 LIMIT 1"
            ).fetchone()
            if left is None:
                break
            enqueue_user(con, left[0], left[1], left[2], None)
            con.execute("UPDATE users SET expanded=1 WHERE user_id=?", (left[0],))
            con.commit()
            continue

        key, kind, user_id, token, page, attempts, task_depth, task_note = row
        if kind == "answer_detail":
            # 单条回答：只有这条路给 voteup_count
            path = (f"answers/{token}?include=content,voteup_count,"
                    f"comment_count,created_time,updated_time")
        elif task_note and task_note.startswith("http"):
            # **续页**：`paging.next` 给的是**完整 URL** ✓ ⇒ 照它抓 ✓（剥掉 BASE 前缀 ✓）。
            # 为什么不能用 `offset = 20*page` 拼：实测 `comment_v5` 的 `offset=20` 返回
            # **0 条**、而 `offset=`（空）返回 7 条 ✗ ⇒ 那个 `next` 里带的是游标/session ✓。
            path = task_note[len(BASE) + 1:] if task_note.startswith(BASE + "/") else task_note
        elif kind in ROOT_SPEC:
            # 以问题/回答为根的端点（2026-10-02）
            #
            # ⚠️ **`comment_v5` 的第一页 `offset` 必须是空串**（实测）：
            #      offset=      ⇒ 7 条 ✓（用户给的 URL 末尾就是空的 ✓）
            #      offset=0     ⇒ **0 条** ✗
            # 而 `questions/{qid}/answers` 两种写法都返回数据 ✓ ⇒ 只对前者特殊处理 ✓。
            offset = "" if (kind == "answer_comments" and page == 0) else PAGE_SIZE * page
            path = ROOT_SPEC[kind][1].format(token=token, offset=offset)
        else:
            path = next(t for k, p, t in SPEC if k == kind and p == page).format(token=token)
        status, body = fetch(path, cookie, args.engine)
        now = time.strftime("%Y-%m-%dT%H:%M:%S")

        if status == 200:
            (RAW / f"{key}.json").write_bytes(body)
            con.execute(
                "UPDATE tasks SET state='done',status=200,n_bytes=?,attempts=?,updated_at=? "
                "WHERE key=?", (len(body), attempts + 1, now, key))
            done += 1
            consecutive_auth = 0
            consecutive_net = 0
            consecutive_throttle = 0
            # 深度从**任务行**上取（2026-10-02）—— 根任务（问题/回答）没有对应的
            # `users` 行，原来那句 `SELECT depth FROM users` 对它们返回 None ⇒ 深度 0
            # ⇒ `max_depth` 那道闸门对新的根**完全失效** ✗。
            depth = task_depth or 0
            discovered += discover(con, user_id, kind, body,
                                   depth, args.max_depth, args.max_users)
            # ---- 新的边（2026-10-02）：回答 ↔ 评论 ↔ 用户
            discovered += discover_root_edges(con, kind, token, page, body, depth, args)
            if kind == "answers" and args.answer_details:
                enqueue_answer_details(con, body)
        elif status in (404, 410):
            # **404 与 410 都是"这个人取不到了"，而且都是永久的**——不要重试。
            #
            # 实测知乎**两个都用**：411 个用户里有一个全程 410，另一个（recon 阶段的
            # wang-ji-shi-jian-50-5）是 404。写成只判 404 会让 410 走"可重试"那条路，
            # 白重试 3 次 × 5 个端点 = 15 个请求，而且最后把它们记成"失败"——
            # 让一份正常的数据看起来像有 6 个错误。
            #
            # 更怪的是**同一个用户的不同端点会互相矛盾**：上面那个 410 用户，
            # 它的 `pins` 和 `articles` 是 200，只有资料/关注/粉丝/回答是 410。
            # 所以"这个人存不存在"不是用户级属性，是**端点级**属性——库里也因此
            # 不能只用一个 `gone` 布尔，要能表达"资料取不到但想法取得到"。
            (RAW / f"{key}.json").write_bytes(body)
            con.execute("UPDATE tasks SET state='gone',status=?,n_bytes=?,updated_at=? "
                        "WHERE key=?", (status, len(body), now, key))
            gone += 1
        elif status in (401, 403):
            con.commit()
            if classify_403(body) == "auth":
                consecutive_auth += 1
                con.close()
                raise AuthExpired(
                    f"HTTP {status}：**登录态被撤**（响应里有 need_login / unhuman）✓。"
                    f"**已中止整轮**，队列未受影响——换新 cookie 后重跑同一条命令即可续爬 ✓。"
                    f"（响应：{body[:120].decode('utf-8', 'replace')}）")
            # ---- ② 被节流 ✓：**不是 cookie 失效** ✗ ⇒ 退避之后继续 ✓
            #
            # ⚠️ 这一条留到**下一轮**再抓 ✓（本轮不重试它 ✓）—— 重试同一条等于
            # 在风控的窗口里再撞一次 ✓，而队列本来就是幂等的 ✓，下一轮自然会再来 ✓。
            consecutive_throttle += 1
            pause = min(THROTTLE_FIRST * (2 ** (consecutive_throttle - 1)), THROTTLE_CAP)
            print(f"    被风控节流（第 {consecutive_throttle} 次，HTTP {status}）"
                  f"⇒ 退避 {pause:.0f} 秒后继续 ✓（这一条留到下一轮 ✓）")
            time.sleep(pause)
            if consecutive_throttle >= THROTTLE_GIVE_UP:
                con.close()
                raise AuthExpired(
                    f"连续 {consecutive_throttle} 次被风控节流（HTTP {status}，"
                    f"响应是 code 10003）——**不是 cookie 失效** ✗，是被挡住了 ✓。"
                    f"队列未受影响 ✓，过一阵子重跑同一条命令即可续爬 ✓。")
            continue
        elif isinstance(status, str):
            # **连接类错误**（不是 HTTP 状态码 ⇒ 来自 `fetch` 的异常路径）：
            # 与 403 同类 —— 暂时且全局。当成普通失败重试的话，重试一耗尽就把任务标 failed ✗
            # （2026-10-01 断网一夜就是这么丢了 42 条）。
            consecutive_net += 1
            con.commit()
            print(f"    连接错误（{status}），连续 {consecutive_net} 次…")
            if consecutive_net >= 2:
                con.close()
                raise NetworkDown(
                    f"连续 {consecutive_net} 次连接错误（{status}）——**已中止整轮**，"
                    f"队列未受影响：网络恢复后重跑同一条命令即可续爬。")
            time.sleep(args.sleep * 2)
        elif status == 429:
            print("    429 限速，退避 30 秒…")
            time.sleep(30)
            continue                                  # 不改状态，下轮重试
        else:
            note = str(status)
            if attempts + 1 >= args.max_attempts:
                con.execute("UPDATE tasks SET state='failed',status=?,attempts=?,note=?,"
                            "updated_at=? WHERE key=?", (status if isinstance(status, int) else None,
                                                         attempts + 1, note, now, key))
                failed += 1
            else:
                con.execute("UPDATE tasks SET attempts=?,note=?,updated_at=? WHERE key=?",
                            (attempts + 1, note, now, key))
            con.commit()
            time.sleep(args.sleep * 2)

        con.commit()
        if done % 20 == 0 and done:
            print(f"    …已抓 {done}")
        time.sleep(args.sleep)

    # 收尾统计
    def n(state: str) -> int:
        return con.execute("SELECT COUNT(*) FROM tasks WHERE state=?", (state,)).fetchone()[0]

    users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    print()
    print(f"本轮：成功 {done}｜404 {gone}｜失败 {failed}｜发现新用户 {discovered}")
    print(f"累计：用户 {users}｜任务 完成 {n('done')} / 待办 {n('pending')} / "
          f"404 {n('gone')} / 失败 {n('failed')}")
    print(f"状态库 {DB}")
    print(f"响应体 {RAW}")
    con.close()
    return 0


def backfill_answer_comments(con: sqlite3.Connection) -> int:
    """从**已经落盘**的回答文件里补排 `answer_comments` 任务（不发网络请求）。

    为什么需要这个：**"用户 → 回答 → 评论"那条边只在 `answers` 任务成功那一刻触发** ✓，
    而老用户的 `answers` 早就 `done` 了 ✗ ⇒ 那条边对他们**永远不会触发** ✗ ⇒
    现成的回答一条评论都抓不到 ✗。

    这与 `backfill_answer_details` 是**同一个问题、同一个解法** ✓ —— 那个的注释写着
    "对'先抓了回答、后来才决定要赞同数'的情况，得有一个从不依赖网络的重放入口" ✓；
    评论是同一件事 ✓。

    读两种文件：用户回答列表（`*__answers_p0.json` ✓）与问题下的回答
    （`*__question_answers_p0.json` ✓）—— 两处的 `data[i].id` 都是回答 id ✓。
    """
    added = 0
    seen: set[str] = set()
    for pattern in ("*__answers_p0.json", "*__question_answers_p0.json"):
        for f in sorted(RAW.glob(pattern)):
            try:
                data = json.loads(f.read_text(encoding="utf-8")).get("data") or []
            except Exception:
                continue
            for a in data:
                aid = a.get("id")
                if not aid or str(aid) in seen:
                    continue
                seen.add(str(aid))
                added += enqueue_root(con, str(aid), "answer_comments", 0, 0,
                                      "backfill:comments")
    con.commit()
    return added


def backfill_answer_details(con: sqlite3.Connection) -> int:
    """从**已经落盘**的回答文件里补排 `answer_detail` 任务。

    为什么需要这个：`answers` 任务在第一次抓取时就已经 `done` 了，
    `enqueue_answer_details` 只在它刚成功那一刻被调用过。所以对"先抓了回答、
    后来才决定要赞同数"的情况，得有一个从不依赖网络的重放入口——
    正好也是这个爬虫"响应体就是账本"的设计红利。
    """
    added = 0
    for f in sorted(RAW.glob("*__answers_p0.json")):
        added += enqueue_answer_details(con, f.read_bytes())
    return added


def status() -> int:
    if not DB.is_file():
        print("还没有抓过（state.db 不存在）")
        return 0
    con = open_db()
    print("任务进度：")
    for state, cnt in con.execute(
            "SELECT state, COUNT(*) FROM tasks GROUP BY state ORDER BY 2 DESC"):
        print(f"  {state:8} {cnt}")
    print("\n按 kind：")
    for kind, state, cnt in con.execute(
            "SELECT kind, state, COUNT(*) FROM tasks GROUP BY kind, state ORDER BY kind, state"):
        print(f"  {kind:11} {state:8} {cnt}")
    print("\n按 depth：")
    for depth, cnt in con.execute(
            "SELECT depth, COUNT(*) FROM users GROUP BY depth ORDER BY depth"):
        print(f"  depth {depth}: {cnt} 人")
    print(f"\n共 {con.execute('SELECT COUNT(*) FROM users').fetchone()[0]} 人")
    con.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="知乎滚雪球爬虫（可断点续爬）")
    ap.add_argument("--seed", default="cao-hao-peng-85",
                    help="种子。含义由 --seed-kind 决定：用户 url_token / 问题 id / 回答 id")
    ap.add_argument("--seed-kind", choices=("user", "question", "answer"), default="user",
                    help="种子是什么：user（默认，用户 url_token）/ question（问题 id）/ "
                         "answer（回答 id）。后两种会顺着"
                         "'回答 → 评论 → 用户 → 回答 → …'循环扩散")
    ap.add_argument("--comments", action="store_true", default=True,
                    help="抓每条回答的评论、并从评论作者继续扩散（默认开 ✓ —— "
                         "这正是'回答↔评论↔用户'那条循环）")
    ap.add_argument("--no-comments", dest="comments", action="store_false",
                    help="关掉评论那条边（只要用户/回答，不要评论扩散）")
    ap.add_argument("--max-requests", type=int, default=100,
                    help="本轮最多发多少个请求（预算，不是总量）")
    ap.add_argument("--max-depth", type=int, default=1,
                    help="展开到第几层：0=只抓种子，1=种子+它的邻居（默认），2=再扩一层。"
                         "**每层约 ×40**，调大之前先用 --status 看任务数")
    ap.add_argument("--max-users", type=int, default=5000,
                    help="用户数硬上限，防止 BFS 失控")
    ap.add_argument("--max-attempts", type=int, default=3, help="单条最多重试几次")
    ap.add_argument("--sleep", type=float, default=1.5, help="请求间隔秒数")
    ap.add_argument("--kinds", default="",
                    help="只跑这些 kind 的待办（逗号分隔，如 profile,answer_detail）✓。"
                         "**不给就全跑** —— 而队列里约 12.4 万条属于已排除的口径 ✗，"
                         "所以补数据时应当显式点名 ✓")
    ap.add_argument("--answer-details", action="store_true",
                    help="额外为每条回答抓一次单条详情以取得 voteup_count（赞同数）。"
                         "**开销随回答数线性增长**——depth 1 约 1.4 千次请求，"
                         "depth 2 会到十万量级。默认关闭。")
    ap.add_argument("--engine", choices=("browser", "http"), default="browser",
                    help="取数引擎：browser（默认，真浏览器，签名由站点自己算）"
                         "或 http（urllib；现在会被 403 挡住，留着对照）")
    ap.add_argument("--status", action="store_true", help="只看进度，不抓")
    ap.add_argument("--enqueue-details", action="store_true",
                    help="从已落盘的回答文件里补排 answer_detail 任务（不发网络请求）")
    ap.add_argument("--enqueue-comments", action="store_true",
                    help="从已落盘的回答文件里补排 answer_comments 任务（不发网络请求）。"
                         "**必须跑一次** —— 否则老用户的'回答→评论'那条边永远不触发 ✗")
    args = ap.parse_args()
    # `--kinds` 是逗号分隔的字符串 ✓ ⇒ 在这里变成元组 ✓（空串 -> None = 不过滤 ✓）。
    # ⚠️ 不转的话 `len(args.kinds)` 会当成**字符数** ✗、`tuple(args.kinds)` 会变成
    # 一串单字符 ✗ —— 而那不会报错，只会安静地"什么都不匹配" ✓（本轮加它时正是这么漏的）。
    args.kinds = tuple(k for k in args.kinds.split(",") if k) or None
    if args.status:
        return status()
    if args.enqueue_details:
        con = open_db()
        n = backfill_answer_details(con)
        print(f"从已落盘的回答里补排了 {n} 条 answer_detail 任务")
        con.close()
        return status()
    if args.enqueue_comments:
        con = open_db()
        n = backfill_answer_comments(con)
        print(f"从已落盘的回答里补排了 {n} 条 answer_comments 任务")
        con.close()
        return status()
    try:
        return run(args)
    except AuthExpired as exc:
        print(f"\n!! {exc}")
        return 2
    except NetworkDown as exc:
        print(f"\n!! {exc}")
        return 3
    finally:
        # 浏览器是进程级单例 ⇒ 收尾时关掉（`http` 引擎下它是 None，关也无害）
        if _FETCHER is not None:
            _FETCHER.close()


if __name__ == "__main__":
    raise SystemExit(main())
