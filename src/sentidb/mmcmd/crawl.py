"""`mm-crawl`：**扩库任务**（T-24）——四个子命令，进度落在 `app.db` 的批次行里。

## 四条形状（实现在这一条命令里）

1. **独立进程**：`--start` 默认用 `CREATE_NEW_CONSOLE` 起一个控制台窗口跑 worker，
   启动器**立刻返回**（派活，不是干活）。`--foreground` 就地跑（CI / 无桌面会话）。
2. **单一真相 = `app.db`**：进度写 `batch` + `batch_item` 行，**不另造 json**。
   页面关了、换个终端 `--status`，看到的还是同一份进度。
3. **停止先协作后硬杀**：`--stop` 置 `stop_requested`，worker 每处理一条查一次；
   `--stop --force` 才 `taskkill /F /T`（PID 在 `<app.db 目录>/.sentidb/crawl-<批>.pid`）。
   **硬杀之后批次标 `interrupted` 且原因记 `killed`**——"用户主动停"（`user`）与
   "进程崩了"（`crash`）与"被杀"（`killed`）是三件事，不许混。
4. **重试 = 新批次引用旧批**（`parent_batch` + `only_failed`）：批次是"一次执行"，
   重试是"另一次执行"。

## 配额与门

扩库是**运维动作**：admin 门 + 审计一条批次一行；**不消耗用户命令配额**（配额的用途是
防普通用户滥用），但 **raw 字节账照记**（`D-60 ①`：否则"这个月抓了多少"会不准）。

## 中断不是失败

`interrupted` 的批次不进 `partial` / `failed` 统计：它说的是"这次没跑完"，不是"数据不行"。

## 关注网扩散与补抓评论：分页族的字节去哪

`--expand-follow` 与 `--with-comments` 抓的是**分页端点族**（`{data, paging}` 一页多条）：
`corpus.parse_raw` 明确拒绝把一页多条当一条实体的行投影（那是**单实体**那条路的契约），
所以这两件事**不走单实体入库**，而是把响应**逐页落盘**到装载器的 raw 目录
（`--raw-dir`，缺省 `data/crawl/raw`），文件名**照装载器的既有形状**：

    <user_id>__followees_p0.json / _p1.json     （出边；followers 是入边，默认不抓）
    <user_id>__profile_p0.json                  （反查 url_token 那一次的资料响应）
    <answer_id>__answer_comments_p0.json        （评论第 0 页）

装载器从这些文件名认身份（`loader._follow_edges` / `_mm_comments` 都是
`path.name.split("__")[0]`），所以**文件名里的页号是 0 基**，而 `task_key` 的页号是
**1 基**（`_p1` = 第一页 = `offset=0`）：两者差一，转换只在 `_archive_page` 一处发生。

⚠️ **用户 id 是 hex 的 `user_id`，不是 `url_token`**：真实录制里
`data/crawl/raw/001271d7…__followees_p0.json` 的前缀就是 32 位 hex（爬虫按稳定主键建 key），
而**请求路径**必须用 `url_token`（`members/{hex}/followees` 实测 404）。所以扩散先在
`members/{token}` 上反查一次 `id`，落盘与入库都按 hex，拼 URL 按 token。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from sentidb import appdb
from sentidb import cli as _cli

#: 每这么多条提交一次（或每 `COMMIT_SECONDS` 秒，先到为准）。
COMMIT_EVERY = 20
COMMIT_SECONDS = 2.0
#: 协作式停止的等待上限：超时之后 `--stop` 会提示"要硬杀加 --force"。
STOP_GRACE_SECONDS = 30

_PID_DIRNAME = ".sentidb"

#: `--hops` 的取值区间（关注网扩散的跳数）。
HOPS_MIN, HOPS_MAX, HOPS_DEFAULT = 1, 6, 2
#: 分页族的原始响应落到哪：**装载器吃这个目录**（`loader.load_all_multimodel` 的
#: `raw_dir`）。与爬虫（`scripts/crawl_zhihu.py` 的 `RAW`）是同一个约定位置。
DEFAULT_RAW_DIR = Path("data") / "crawl" / "raw"
#: 关注网一个人最多抓几页（爬虫的 `SPEC` 是 2 页）：`paging.is_end` 说了算，
#: 这里只是"万一平台永远不说到底"的兜底，不是主判据。
MAX_FOLLOW_PAGES = 2
#: `--expand-question` 一道题最多翻几页（`corpus.PAGE_SIZE` 条一页）——**有上限**才谈得上
#: "一个种子不会把配额吃光"；到底了会当场说清，不静默截断。
MAX_QUESTION_PAGES = 50
#: `--seed` 里"纯 ASCII 标识符"的判据：那种形状当 `url_token`（`user <token>`）。
#: 含空格 / 中文 / 别的标点的一律当"一句话关键词"（那是搜索，见 `_seed_one`）。
URL_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*$")
#: 链接 → 对象：**路径段 → kind**。顺序即优先级：`/question/1/answer/2` 认的是**回答**
#: （更具体的那一个），`/people/x` 认人，`/p/<id>` 是专栏文章。
LINK_SEGMENTS: tuple[tuple[str, str], ...] = (
    ("answer", "answer"), ("pin", "pin"), ("people", "user"),
    ("question", "question"), ("p", "article"),
)
#: 一个种子串里的分隔符：半角与全角逗号都认（界面上中英文都有人用）。
SEED_SEPARATOR = re.compile(r"[,，]")


def register(sub) -> None:
    parser = sub.add_parser(
        "mm-crawl",
        help="扩库任务：`--start` 起一个独立进程 / `--status` 看进度 / `--stop` 叫停 / `--retry` 重试失败的",
        description="**扩库**（T-24）：把一批键交给爬虫，在**独立进程**里一条条抓取入库。\n\n"
                    "四个动作恰好给一个：\n"
                    "  `--start --from <制品> | --ids <文件> | --seed <种子>` ⇒ 建批次 + 起 worker；\n"
                    "  `--status [--batch B]` ⇒ 进度（**从 `app.db` 读**，页面关了也不丢）；\n"
                    "  `--stop --batch B [--force]` ⇒ 先协作（`stop_requested`）后硬杀（PID）；\n"
                    "  `--retry --batch B` ⇒ 新批次，只带旧批里失败/未跑的那些。\n\n"
                    "状态五个：`running` / `done` / **`partial`** / `failed` / `interrupted`"
                    "（**中断不是失败**）。\n"
                    "`--dry-run`：`--start` 只报「会扩多少条」、`--retry` 只报「会重试几条」，"
                    "盘上一个字节都不动。\n"
                    "门与留痕：**admin**；审计**一条批次一行**（不是每条一行）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR", help="多模型库目录")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=_cli._APP_DB_HELP)
    parser.add_argument("--start", action="store_true", help="建批次并起 worker")
    parser.add_argument("--status", action="store_true", help="看进度（从 app.db 读）")
    parser.add_argument("--stop", action="store_true", help="叫停一个批次")
    parser.add_argument("--retry", type=int, default=None, metavar="B",
                        help="按旧批 B 的失败/未跑条目建一个新批次")
    parser.add_argument("--batch", type=int, default=None, metavar="B",
                        help="`--status` / `--stop` 指向的批次号")
    parser.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                        help="候选池：一份制品（`origin=rows`/`keys`）的全部行")
    parser.add_argument("--ids", default=None, metavar="PATH",
                        help="键清单文件：每行 `kind src_id` 或只写 id（那时要给 --kind）")
    parser.add_argument("--kind", default=None, metavar="KIND",
                        help="`--ids` 只写 id 时用它（也用来过滤 `--from` 的 kind）")
    parser.add_argument("--seed", action="append", default=None, metavar="TEXT",
                        help="种子：可多次给，一次给多颗用**逗号**分隔。三种形状："
                             "一句话关键词（要搜索 API，底层没有 ⇒ 退 3）/ `url_token`"
                             "（⇒ user <token>）/ 知乎链接（先展开成对象："
                             "`/question/123`⇒question 123、`/people/xxx`⇒user xxx、"
                             "`/answer/456`⇒answer 456、`/p/789`⇒article 789、"
                             "`/pin/789`⇒pin 789）。与 `--ids` / `--from` 互斥")
    parser.add_argument("--expand-follow", dest="expand_follow", action="store_true",
                        help="关注网扩散（按 `--hops` 跳）：`user` 种子先反查 `url_token`，"
                             "再抓 `members/<token>/followees` 两页；**只扩出边**"
                             "（粉丝是反方向，本开关不抓）。每人 2 次请求，全部计入 "
                             "`--max-requests`；页按装载器的名字落进 `--raw-dir`")
    parser.add_argument("--hops", type=int, default=None, metavar="N",
                        help=f"关注网扩散的跳数（{HOPS_MIN}..{HOPS_MAX}，缺省 "
                             f"{HOPS_DEFAULT}）；只作用于 `--expand-follow`")
    parser.add_argument("--expand-question", dest="expand_question",
                        action="store_true",
                        help="该问题下**全部回答**：`question <id>` 种子先翻完 "
                             "`questions/<id>/answers` 的分页，把页里的回答 id 逐条加进候选池")
    parser.add_argument("--with-comments", dest="with_comments", action="store_true",
                        help="补抓评论：每条 `answer <id>` 候选抓 `answer_comments` 第 0 页"
                             "（`limit=20&offset=0`，1 次请求），按 `<answer_id>__answer_comments"
                             "_p0.json` 落进 `--raw-dir`；`batch_item.reason` 记 `pages=…`"
                             "（分页族的产出按**页数**记账，不按行数）。零评论也是成功")
    parser.add_argument("--raw-dir", dest="raw_dir", default=None, metavar="DIR",
                        help=f"分页族的落盘目录（缺省 {DEFAULT_RAW_DIR}，装载器吃这个目录）；"
                             "`--expand-follow` / `--with-comments` 用")
    parser.add_argument("--max-requests", dest="max_requests", type=int, default=None,
                        metavar="N",
                        help="本次扩库最多发多少次抓取请求（展开的分页也计入；"
                             "每条候选恰好一次请求 ⇒ 候选会被截到剩余预算，且逐条说清）")
    parser.add_argument("--task", default="crawl", metavar="名字",
                        help="任务名（写进 params / 审计，给人看；缺省 crawl）")
    parser.add_argument("--limit", type=int, default=0, metavar="N",
                        help="最多扩多少条（缺省 0 = 全给的那批；>0 时截前 N 条）")
    parser.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                        help="`--from` 的制品是在更早一版上算的也认下（与 "
                             "`mm-relational --from` 同一语义）")
    parser.add_argument("--force", action="store_true",
                        help="`--stop` 的硬杀（taskkill /F /T），并记原因 `killed`")
    parser.add_argument("--foreground", action="store_true",
                        help="就地跑 worker（不弹新窗口；CI / 无桌面会话用）")
    parser.add_argument("--json", action="store_true", help="回执成一行 JSON")
    parser.add_argument("--dry-run", action="store_true", help="只看会做什么，不写盘")
    parser.set_defaults(handler=_cmd_mm_crawl)


# ---------------------------------------------------------------- 入口


def _cmd_mm_crawl(args: argparse.Namespace) -> int:
    actions = [args.start, args.status, args.stop, args.retry is not None]
    if sum(bool(action) for action in actions) != 1:
        raise _cli.UsageError(
            "`--start` / `--status` / `--stop` / `--retry B` **恰好给一个**")
    if args.limit < 0:
        raise _cli.UsageError(f"`--limit` 不能是负数：收到 {args.limit}")
    if args.hops is not None and not HOPS_MIN <= int(args.hops) <= HOPS_MAX:
        raise _cli.UsageError(
            f"`--hops` 只接受 {HOPS_MIN}..{HOPS_MAX}：收到 {args.hops}"
            f"（跳数是「扩散几次」：0 跳什么也不扩散，{HOPS_MAX} 跳以上乘出来的量级没人会跑）")
    if args.max_requests is not None and int(args.max_requests) < 1:
        raise _cli.UsageError(
            f"`--max-requests` 要 ≥ 1：收到 {args.max_requests}（0 次请求什么也抓不到）")
    path, conn = _cli._open_app_db(args)
    try:
        session = _cli._require_identity(path, conn, store=args.store)
        if args.start or args.stop or args.retry is not None:
            # 扩库是**运维动作** ⇒ admin 门（与 mm-corpus-add 同一条门，不另写一份）。
            _cli._require_admin(conn, session.principal_id, command="mm-crawl",
                                mode="--start/--stop/--retry")
        if args.start:
            return _start(args, conn, path, session)
        if args.retry is not None:
            return _retry(args, conn, path, session)
        if args.stop:
            return _stop(args, conn, path, session)
        return _status(args, conn, path, session)
    finally:
        conn.close()


# ---------------------------------------------------------------- start


def _collect_items(args, store) -> list[tuple[str, str]]:
    if (args.from_result is None) == (args.ids is None):
        raise _cli.UsageError(
            "`--start` 要给候选池：`--from <制品>` / `--ids <文件>` / `--seed <种子>` "
            "**恰好一个**")
    if args.from_result is not None:
        from sentidb import result as result_module

        source = result_module.read_result(store, args.from_result,
                                           allow_stale=bool(args.allow_stale))
        items = [(str(row["kind"]), str(row["src_id"])) for row in source.rows]
        if args.kind is not None:
            items = [item for item in items if item[0] == args.kind]
        return items
    target = Path(args.ids)
    if not target.is_file():
        raise _cli.UsageError(f"`--ids` 指的文件不存在：{target}")
    items = []
    for number, line in enumerate(target.read_text(encoding="utf-8").splitlines(), 1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        parts = text.split()
        if len(parts) == 2:
            items.append((parts[0], parts[1]))
        elif len(parts) == 1 and args.kind is not None:
            items.append((args.kind, parts[0]))
        else:
            raise _cli.UsageError(
                f"{target}:{number} 读不懂：`{text}`（写 `kind src_id`，或只写 id 并给 --kind）")
    return items


def _start(args, conn, path, session) -> int:
    _check_switches(args)
    seed_items = _collect_seed_items(args)
    requests_used = 0
    hops_done = 0
    notes: list[str] = []
    raw_dir = _raw_dir_of(args)
    if seed_items is None:
        store = _cli._open_mm_store(args)
        try:
            items = _collect_items(args, store)
        finally:
            store.close()
    else:
        items = seed_items
    if not items:
        raise _cli.UsageError("候选池是空的：没有要扩的内容（0 条）")
    capacity = None if args.max_requests is None else int(args.max_requests)
    if args.expand_question:
        # 分页端点族**只用来枚举 id**（`corpus.parse_raw` 明确拒绝把一页多条当行投影）。
        if args.dry_run:
            notes.append("# --dry-run：`--expand-question` **没有展开**（展开要真发请求、"
                         f"要凭据），所以下面只是**种子**（{len(items)} 条）；"
                         "真跑时每个 question 会先翻完它的回答分页，再逐条抓回答")
        else:
            before_questions = [item for item in items if item[0] == "question"]
            items, spent, detail = _expand_questions(
                items, capacity=None if capacity is None else capacity - requests_used)
            requests_used += spent
            notes.extend(detail)
            if before_questions:
                notes.append(
                    f"# 展开：question {len(before_questions)} 颗 ⇒ 回答 {len(items)} 条候选"
                    f"（枚举发了 {spent} 次请求；question 本身**不入库**——"
                    "`question_answers` 是分页端点族，一页多条不能当行投影）")
    if args.expand_follow:
        hops = int(args.hops if args.hops is not None else HOPS_DEFAULT)
        if args.dry_run:
            notes.append(
                f"# --dry-run：`--expand-follow --hops {hops}` **没有展开**（扩散要真发请求、"
                f"要凭据），所以下面只是**种子**（{len(items)} 条）；真跑时每个 user 先反查 "
                "`url_token`（1 次请求），再抓 `followees` 至多 "
                f"{MAX_FOLLOW_PAGES} 页（每人 {1 + MAX_FOLLOW_PAGES} 次请求），"
                "页落进 "
                f"{raw_dir}")
        else:
            # **给候选留一次请求**：扩散如果把预算吃干净，批次建了也一条都抓不到
            # （"建了批次、0 条能跑"比"没建"更难查）。所以扩散的可用量是 `剩余 - 1`。
            expansion_budget = (None if capacity is None
                                else max(0, capacity - requests_used - 1))
            items, spent, hops_done, detail = _expand_follows(
                items, hops=hops, capacity=expansion_budget, raw_dir=raw_dir)
            requests_used += spent
            notes.extend(detail)
    if args.limit > 0:
        items = items[:args.limit]
    if capacity is not None:
        remaining = capacity - requests_used
        if remaining <= 0:
            # **展开已经发出去的请求与落的页要跟着报错一起说**：那些字节已经在盘上了，
            # 只回一句"预算不够"会让"raw 目录里多出来的文件"没有出处。
            detail = ("\n".join(notes) + "\n") if notes else ""
            raise _cli.UsageError(
                f"{detail}`--max-requests {capacity}` 不够：展开已经发了 "
                f"{requests_used} 次请求，一条候选也抓不到 ⇒ 要么调大上限，要么去掉展开"
                "（展开抓到的页已经落在 raw 目录里，上面的文件名就是它们）")
        # 每条候选的请求数：`--with-comments` 让每条 `answer` 多一页评论（分页族的产出按
        # **页**记账，所以在预算上也是"多一次请求"，不是"多 N 行"）。
        costs = [_item_cost(kind, with_comments=bool(args.with_comments)) for kind, _ in items]
        affordable = 0
        spent_on_pool = 0
        for cost in costs:
            if spent_on_pool + cost > remaining:
                break
            spent_on_pool += cost
            affordable += 1
        if affordable < len(items):
            notes.append(
                f"# 上限：`--max-requests {capacity}`（展开已用 {requests_used} 次）"
                f"⇒ 候选截到 {affordable} 条（本来 {len(items)} 条）"
                + (f"；其中每条 answer 还要 1 次评论页（共 {spent_on_pool} 次请求）"
                   if args.with_comments else ""))
            items = items[:affordable]
        else:
            notes.append(f"# 上限：`--max-requests {capacity}`（展开已用 {requests_used} 次）"
                         f"⇒ 本次最多发 {spent_on_pool} 次抓取请求，没到上限")
    if args.with_comments and not any(kind == "answer" for kind, _ in items):
        notes.append("# 评论：候选池里**没有** `answer` ⇒ `--with-comments` 这次一次评论"
                     "请求都不会发（不是失败，是不适用）")
    store_id = appdb.store_id(str(args.store))
    extras = _new_params(args, requests_used=requests_used, hops_done=hops_done,
                         raw_dir=raw_dir)
    if args.dry_run:
        if args.json:
            payload = {"dry_run": True, "total": len(items),
                       "store_id": store_id,
                       "first": [{"kind": k, "src_id": s} for k, s in items[:5]]}
            payload.update(extras)
            if extras:
                # 只有用到新开关时才出现：`--from` / `--ids` 的 dry-run 回执逐字不变。
                payload["requests_used"] = requests_used
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
        else:
            _print_plan(items, args, store_id, extra_lines=notes)
        return _cli.EXIT_OK
    params = {"task": args.task, "from": args.from_result,
              "ids": args.ids, "kind": args.kind, "limit": args.limit}
    params.update(extras)
    batch_id = appdb.create_batch(
        conn, store_id=store_id, kind="crawl", initiator=session.principal_id,
        initiator_name=_name_of(conn, session.principal_id), items=items,
        params=json.dumps(params, ensure_ascii=False, sort_keys=True))
    conn.commit()
    _audit(conn, session, "mm-crawl start", batch_id=batch_id, total=len(items),
           note=(f"批次 {batch_id}：{args.task}，{len(items)} 条；"
                 "扩库不消耗用户命令配额（运维动作）"))
    _spawn(args, batch_id, foreground=args.foreground)
    if args.json:
        payload = {"batch": batch_id, "total": len(items),
                   "state": appdb.BATCH_RUNNING,
                   "foreground": bool(args.foreground)}
        payload.update(extras)
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")))
        return _cli.EXIT_OK
    for line in notes:
        print(line)
    print(f"# 批次 {batch_id}：{len(items)} 条，已{'就地' if args.foreground else '在独立窗口'}开始")
    if not args.foreground:
        print(f"# 进度：`mm-crawl --status --batch {batch_id}`（从 app.db 读，页面关了也在）")
        print(f"# 叫停：`mm-crawl --stop --batch {batch_id}`")
    return _cli.EXIT_OK


# ---------------------------------------------------------------- 种子 / 展开


def _check_switches(args) -> None:
    """开关之间的成对约束：**收下就一定用到**，用不到就当场退 3。

    这里原来有两条"底层没有端点"的拒绝（`--expand-follow` / `--with-comments`）——它们
    已经**删掉**：`corpus.FETCH_PATHS` 现在有 `followees` / `followers` 两族，评论那一族
    本来就存在（`answer_comments`），两条能力都是真实现（见 `_expand_follows` /
    `_run_batch` 的评论那一段）。剩下这一条是**真约束**：`--hops` 只对扩散有意义。
    """
    if args.hops is not None and not args.expand_follow:
        raise _cli.UsageError(
            f"`--hops {args.hops}` 只作用于 `--expand-follow`（关注网扩散的跳数）；"
            "不给 `--expand-follow` 时它没有任何东西可以作用 ⇒ 收下这个数就是假装用了它。"
            f"（缺省值 {HOPS_DEFAULT} 已经记在命令面上，不必显式传）")


def _raw_dir_of(args) -> Path:
    """分页族的落盘目录：`--raw-dir` 或约定位置（装载器吃的那个目录）。"""
    if args.raw_dir is not None:
        return Path(str(args.raw_dir))
    return DEFAULT_RAW_DIR


def _item_cost(kind: str, *, with_comments: bool) -> int:
    """一条候选要花几次请求：`--with-comments` 让每条 `answer` 多抓一页评论。"""
    return 2 if (with_comments and str(kind) == "answer") else 1


def _collect_seed_items(args) -> list[tuple[str, str]] | None:
    """`--seed` → `(kind, src_id)` 列表；没给 `--seed` ⇒ `None`（走老路径）。

    `--seed` 与 `--ids` / `--from` **互斥**（候选池只能有一个来源）；`--kind` /
    `--allow-stale` 都是老路径的修饰（过滤制品 / 制品版本），给了 `--seed` 还带着它们
    就是没作用——所以也拒，不退化成"悄悄忽略"。
    """
    if args.seed is None:
        return None
    if args.ids is not None or args.from_result is not None:
        raise _cli.UsageError(
            "`--seed` 与 `--ids` / `--from` **互斥**：候选池只能有一个来源"
            f"（收到 --seed {args.seed!r}、--ids {args.ids!r}、--from {args.from_result!r}）")
    if args.kind is not None:
        raise _cli.UsageError(
            "`--kind` 只过滤 `--ids` / `--from` 的候选池；`--seed` 的 kind 由种子形状"
            "决定（url_token ⇒ user、链接 ⇒ 那一种对象）")
    if args.allow_stale:
        raise _cli.UsageError(
            "`--allow-stale` 只作用于 `--from <制品>`（制品是在哪一版上算的）；"
            "`--seed` 没有制品，谈不上版本新旧")
    items: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for chunk in args.seed:
        for token in SEED_SEPARATOR.split(str(chunk)):
            text = token.strip()
            if not text:
                continue
            pair = _seed_one(text)
            if pair in seen:
                continue
            seen.add(pair)
            items.append(pair)
    if not items:
        raise _cli.UsageError("`--seed` 是空的：逗号分隔之后一颗种子都没有")
    return items


def _seed_one(text: str) -> tuple[str, str]:
    """一颗种子 → `(kind, src_id)`：链接先展开成对象，纯标识符当 `url_token`。

    三种形状（`--seed` 的 `--help`）：
    1. **知乎链接** ⇒ 展开：`/answer/456` ⇒ `answer 456`、`/question/123` ⇒
       `question 123`、`/people/xxx` ⇒ `user xxx`、`/p/789` ⇒ `article 789`、
       `/pin/789` ⇒ `pin 789`（`/question/1/answer/2` 认**回答**：更具体的那一个）；
    2. **`url_token`**（纯 ASCII 标识符，没有空格）⇒ `user <token>`；
    3. **一句话关键词** ⇒ 底层没有（要按关键词搜知乎，`src/` 里没有搜索端点族）⇒ 退 3。
    """
    if _looks_like_link(text):
        return _expand_link(text)
    if URL_TOKEN_PATTERN.match(text):
        return ("user", text)
    raise _cli.UsageError(
        f"种子 `{text}` 是「一句话关键词」形状：按关键词搜知乎要**外部搜索 API**，"
        "`src/` 里没有这个端点族（`corpus.FETCH_PATHS` 只有 "
        f"{' / '.join(sorted(_fetch_paths()))}；`_fetch_raw` 只认这几个）⇒ "
        "这颗种子拿不到任何实体，退出码 3。换成 `url_token` 或知乎链接："
        "`/people/<token>`、`/question/<id>`、`/answer/<id>`、`/p/<id>`、`/pin/<id>`")


def _fetch_paths() -> dict:
    from sentidb import corpus as corpus_module

    return corpus_module.FETCH_PATHS


def _looks_like_link(text: str) -> bool:
    lower = text.lower()
    if re.match(r"^[a-z][a-z0-9+.\-]*://", lower):
        return True
    if text.startswith("/"):
        return True
    return "zhihu.com" in lower


def _expand_link(text: str) -> tuple[str, str]:
    """知乎链接 → `(kind, src_id)`。认不出的形状**当场说清**（不猜一个 kind）。"""
    candidate = text if re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*://", text) \
        else "https://" + text.lstrip("/")
    parts = urllib.parse.urlsplit(candidate)
    host = (parts.netloc or "").lower()
    if not host.endswith("zhihu.com"):
        raise _cli.UsageError(
            f"种子链接 `{text}` 不是知乎域名（host={host or '空'}）：只认 *.zhihu.com 的实体链接")
    segments = [urllib.parse.unquote(segment) for segment in parts.path.split("/") if segment]
    for segment_name, kind in LINK_SEGMENTS:
        for index, segment in enumerate(segments):
            if segment == segment_name and index + 1 < len(segments):
                src_id = segments[index + 1].strip()
                if not src_id or "/" in src_id or any(char.isspace() for char in src_id):
                    break
                return (kind, src_id)
    raise _cli.UsageError(
        f"种子链接 `{text}` 拆不出实体：只认 "
        "`/question/<id>`（⇒ question）、`/answer/<id>`（⇒ answer）、"
        "`/people/<token>`（⇒ user）、`/p/<id>`（⇒ article）、`/pin/<id>`（⇒ pin）；"
        f"这条链接的路径段是 {segments!r}")


def _expand_questions(items, *, capacity: int | None = None):
    """`question <id>` → 它下面**全部回答**：分页端点族只用来**枚举 id**。

    返回 `(新候选池, 发了几次请求, 说清的话)`。回答 id 从页里的 `data[].id` 取，
    **不**把那一页当行投影（`corpus.parse_raw` 明确拒绝，见 `--with-comments` 那段）。
    到底的判据是 `paging.is_end`；`MAX_QUESTION_PAGES` 页还没到底 ⇒ 退 3 并说清
    （不静默截断），因为"扩了一部分却像扩全了"比失败更难查。
    """
    from sentidb import corpus as corpus_module

    expanded: list[tuple[str, str]] = []
    seen: set[str] = set()
    detail: list[str] = []
    requests_used = 0
    for kind, src in items:
        if kind != "question":
            expanded.append((kind, src))
            continue
        answers_before = len(seen)
        pages = 0
        for page in range(1, MAX_QUESTION_PAGES + 1):
            if capacity is not None and requests_used >= capacity:
                raise _cli.UsageError(
                    f"`--max-requests {capacity}` 不够展开 question/{src}："
                    f"翻到第 {page} 页就用满了（已发 {requests_used} 次请求）")
            task_key = corpus_module.make_task_key("question", src, page=page)
            raw = corpus_module._http_get(corpus_module.build_fetch_url(task_key))
            requests_used += 1
            pages += 1
            try:
                document = json.loads(bytes(raw).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise _cli.UsageError(
                    f"展开 question/{src} 第 {page} 页：响应不是 UTF-8 JSON（{exc}）") from None
            entries = document.get("data") if isinstance(document, dict) else None
            if not isinstance(entries, list):
                keys = sorted(document)[:8] if isinstance(document, dict) else type(document).__name__
                raise _cli.UsageError(
                    f"展开 question/{src} 第 {page} 页：响应里没有 `data` 数组"
                    f"（顶层是 {keys}）——分页端点族给的是 `{{data, paging}}`")
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("id") is None:
                    continue
                text = str(entry["id"])
                if text in seen:
                    continue
                seen.add(text)
                expanded.append(("answer", text))
            paging = document.get("paging") if isinstance(document, dict) else None
            if not entries or not isinstance(paging, dict) or paging.get("is_end"):
                break
        else:
            raise _cli.UsageError(
                f"question/{src} 翻到 {MAX_QUESTION_PAGES} 页（"
                f"{MAX_QUESTION_PAGES * corpus_module.PAGE_SIZE} 条回答）还没到底："
                "不静默截断——要么分批扩，要么先把上限提上来")
        detail.append(f"  · question/{src}：{pages} 页 ⇒ {len(seen) - answers_before} 个回答 id")
    return expanded, requests_used, detail


# ---------------------------------------------------------------- 关注网扩散 / 评论页


def _fetch_json(kind: str, prefix: str, page: int, *, where: str,
                target: Path | None = None) -> tuple[bytes, dict]:
    """按 `task_key` 抓一页，返回 `(原始字节, 解析后的对象)`。

    两个失败都**说清是哪一页、要落到哪**：

    * 传输/状态码（`corpus._urllib_get` 抛 `RuntimeError`）⇒ 原样带上，**再加**这次的目标
      落盘路径——401 的原文里没有"这一页本来要写哪里"，而验证时那正是要证明的东西；
    * 不是 UTF-8 JSON 对象 ⇒ `ValueError`（`parse_raw` 的同类判断在这里重来一遍是因为
      这条路**不经过** `parse_raw`：分页族不走单实体入库）。

    页面形状（`data` 数组）由调用方判：`followees` 要 `data[]`、评论要 `data[]`，两句的
    措辞不同，压在这里会变成一句"没有 data"的通用话。
    """
    from sentidb import corpus as corpus_module

    task_key = corpus_module.make_task_key(kind, prefix, page=page)
    url = corpus_module.build_fetch_url(task_key)
    try:
        raw = corpus_module._http_get(url)
    except Exception as exc:                                   # noqa: BLE001
        suffix = f"；这一页的目标落盘位置：{target}" if target is not None else ""
        raise RuntimeError(f"{where}：{exc}{suffix}") from None
    try:
        document = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{where}：响应不是 UTF-8 JSON（{exc}）；URL {url}") from None
    if not isinstance(document, dict):
        raise ValueError(
            f"{where}：响应顶层是 {type(document).__name__}，不是一个 JSON 对象；URL {url}")
    return bytes(raw), document


def _raw_page_path(raw_dir: Path, *, prefix: str, endpoint: str, page: int) -> Path:
    """装载器的文件名形状：`<prefix>__<endpoint>_p<页号>.json`。

    `page` 是**0 基**的文件名页号（`loader._glob(raw_dir, "followees_p0")` 认的正是它），
    而 `task_key` 的页号是 1 基（`_p1` = 第一页）。差一这件事只在这个函数里发生。
    """
    return Path(raw_dir) / f"{prefix}__{endpoint}_p{int(page)}.json"


def _archive_page(raw_dir: Path, *, prefix: str, endpoint: str, page: int,
                  raw: bytes) -> Path:
    """把一页响应**逐字节**落进 raw 目录（装载器的输入），返回落盘路径。

    三条纪律：

    * **先验 JSON 再落盘**：raw 目录的语义是"文件在 = 这一页抓回来了"，写进去一段坏字节
      就是让那句话变成谎（装载器 `read_json` 读到坏文件会当"没有"）；
    * **原子替换**（tmp + `os.replace`）：崩在写一半不会留下半个 JSON；
    * **文件名里的身份是 hex `user_id`**（不是 `url_token`）：装载器拿文件名当边的一端
      （`_follow_edges` 的 `path.name.split("__")[0]`），而 `users.user_id` 是 hex ——
      用 token 命名会造出一条接不上任何人的边。
    """
    path = _raw_page_path(raw_dir, prefix=prefix, endpoint=endpoint, page=page)
    try:
        document = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"{prefix} 的 {endpoint} 第 {page} 页不是 UTF-8 JSON（{exc}）：不落盘"
            "（写进去就等于说了句「这一页抓回来了」，而装载器读到坏文件会当它不存在）") from None
    if not isinstance(document, dict):
        raise ValueError(
            f"{prefix} 的 {endpoint} 第 {page} 页顶层不是 JSON 对象"
            f"（{type(document).__name__}）：不落盘")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(bytes(raw))
    os.replace(temporary, path)
    return path


def _entries_of(document: dict, *, where: str) -> list[dict]:
    """分页响应的 `data` 数组（**只取 id/url_token，不当行投影**）。"""
    entries = document.get("data")
    if not isinstance(entries, list):
        keys = ", ".join(sorted(document)[:8]) or "（空对象）"
        raise ValueError(
            f"{where}：响应里没有 `data` 数组（顶层键：{keys}）——"
            "分页端点族给的是 `{data, paging}`")
    return [entry for entry in entries if isinstance(entry, dict)]


def _is_end_of_page(document: dict) -> bool:
    """`paging.is_end`；没有 `paging` 就当"没到底"（宁可多抓一页也不假装到底）。"""
    paging = document.get("paging")
    return isinstance(paging, dict) and bool(paging.get("is_end"))


def _resolve_user(text: str, *, raw_dir: Path, where: str) -> tuple[str, str, Path]:
    """把一个 user 标识（`url_token` **或** hex `user_id`）解析成 `(user_id, url_token)`。

    为什么要这一步：关注页的 URL **必须**用 `url_token`（`members/{hex}/followees` 实测
    404），而库里的 `user` 身份与落盘文件名都是 hex `user_id`（`members/{hex}` 是 200）。
    两边不是同一个串，所以先抓一次 `members/{text}`（对 token 与 hex 都成立）把两个都拿到，
    响应本身按 `<user_id>__profile_p0.json` 存档（装载器的既有文件名，不是白抓一次）。

    返回 `(user_id, url_token, 落盘路径)`；两者任一缺失 ⇒ `ValueError`（这颗种子没法扩，
    而且"没法扩"必须说出来，不能当成"没有关注"）。
    """
    provisional = _raw_page_path(raw_dir, prefix=text, endpoint="profile", page=0)
    raw, document = _fetch_json("user", text, 1, where=where, target=provisional)
    user_id = document.get("id")
    token = document.get("url_token")
    if not user_id:
        raise ValueError(
            f"{where}：`members/{text}` 的响应里没有 `id` —— 拿不到稳定身份，"
            "这颗种子扩散不下去（不静默跳过）")
    path = _archive_page(raw_dir, prefix=str(user_id), endpoint="profile", page=0, raw=raw)
    if not token:
        raise ValueError(
            f"{where}：`members/{text}` 的响应里没有 `url_token`（user_id={user_id}）——"
            "关注页只能用 token 请求（`members/{hex}/followees` 实测 404），"
            "这个人这一跳就不扩了（资料页已存档到 "
            f"{path}）")
    return str(user_id), str(token), path


def _expand_follows(items, *, hops: int, capacity: int | None, raw_dir: Path):
    """`user` 种子 → 关注网**出边**扩散（`followees` 至多 `MAX_FOLLOW_PAGES` 页/人）。

    返回 `(候选池, 发了几次请求, 实际扩了几跳, 说清的话)`。

    ## 一跳是什么

    第 1 跳 = **种子的关注列表**（种子自己不算跳）。`--hops 2` 再对第 1 跳得到的人抓关注
    列表，依此类推。所以请求数按跳数增长：每个种子先 1 次反查 + 每页 1 次；每个发现的人
    只需要每页 1 次（列表项自带 `url_token`，不用再反查）。

    ## 预算

    `capacity` 是**这次扩散最多能发几次请求**（`--max-requests` 减掉已用的，再**留一次
    给候选**——见 `_start`）。用尽就**停**，并把"停在第几跳、第几跳只扩了几个人"说出来
    （`--expand-question` 那侧是直接退 3，这条路不同：扩散得到的候选本身就有用，
    停下来的账必须能对上）。

    ## 只扩出边

    `followers`（粉丝）是**反方向**，本函数不抓：它和 `followees` 等宽，顺手一起抓会让
    "一个人"变成 4 次请求，而"扩多远"这件事由出边决定。输出里会说这一句。

    ## 身份用 hex

    池里放的是 hex `user_id`（worker 会去抓 `members/{hex}`，200），而请求用
    `url_token`。别把 token 放进池：`project_payload` 的身份闸会拿响应里的 `id`(hex) 与
    池里的 id 比，token 一定对不上（那不是"平台拒绝"，是我们自己拼错了身份）。
    """
    pool: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    notes: list[str] = []
    requests_used = 0

    def add(kind: str, src_id: str) -> bool:
        pair = (str(kind), str(src_id))
        if pair in seen:
            return False
        seen.add(pair)
        pool.append(pair)
        return True

    seeds = [item for item in items if item[0] == "user"]
    if not seeds:
        raise _cli.UsageError(
            "`--expand-follow` 至少要有一颗 `user` 种子（`url_token` 或 `/people/<token>` "
            "链接）：关注网是从人开始扩的，候选池里全是 "
            f"{' / '.join(sorted({kind for kind, _ in items}))} 就一步也走不出去。"
            "退 3，批次一条也不建（不假装扩过）")

    # 第 0 步：解析种子（token ⇄ hex）。这一步**也是请求**，计入预算。
    frontier: list[tuple[str, str]] = []
    for kind, text in items:
        if kind != "user":
            add(kind, text)
            continue
        if capacity is not None and requests_used >= capacity:
            notes.append(f"# 预算：`--max-requests` 用尽（{requests_used} 次请求）⇒ "
                         f"种子 {text} 连反查都没做，**0 跳**")
            add(kind, text)
            continue
        try:
            user_id, token, path = _resolve_user(
                str(text), raw_dir=raw_dir, where=f"反查种子 {text} 的 url_token")
        except RuntimeError:
            raise
        except ValueError as exc:
            notes.append(f"  ! 种子 {text}：{exc}")
            add(kind, text)
            continue
        requests_used += 1
        add("user", user_id)
        frontier.append((user_id, token))
        notes.append(f"  · 种子 {text} ⇒ user_id {user_id} / url_token {token}"
                     f"（资料页存档 {path.name}）")

    hops_done = 0
    if not frontier:
        notes.append("# 扩散：一颗可扩的 `user` 都没有（上面逐条说了原因）⇒ 0 跳")
        return pool, requests_used, hops_done, notes

    for hop in range(1, hops + 1):
        started = requests_used
        discovered: list[tuple[str, str]] = []
        exhausted = False
        done_people = 0
        no_token = 0
        for user_id, token in frontier:
            fetched_any = False
            for page in range(1, MAX_FOLLOW_PAGES + 1):
                if capacity is not None and requests_used >= capacity:
                    exhausted = True
                    break
                target = _raw_page_path(raw_dir, prefix=user_id, endpoint="followees",
                                        page=page - 1)
                raw, document = _fetch_json(
                    "followees", token, page,
                    where=f"扩散第 {hop} 跳 {user_id} 第 {page} 页（`members/{token}/followees`）",
                    target=target)
                requests_used += 1
                fetched_any = True
                _archive_page(raw_dir, prefix=user_id, endpoint="followees",
                              page=page - 1, raw=raw)
                entries = _entries_of(document, where=f"{user_id} 的 followees 第 {page} 页")
                for entry in entries:
                    entry_id = entry.get("id")
                    entry_token = entry.get("url_token")
                    if not entry_id:
                        continue
                    if not add("user", str(entry_id)):
                        continue
                    if entry_token:
                        discovered.append((str(entry_id), str(entry_token)))
                    else:
                        # 没有 url_token ⇒ 进候选池（资料页能抓）但**下一跳扩不了**：
                        # 关注页必须用 token 请求。这件事要说出来，不能当成"他没关注人"。
                        no_token += 1
                if not entries or _is_end_of_page(document):
                    break
                if page == MAX_FOLLOW_PAGES:
                    notes.append(f"  ! {user_id} 的第 {MAX_FOLLOW_PAGES} 页仍说没到底："
                                 f"这一跳只取到前 {MAX_FOLLOW_PAGES * 20} 个关注"
                                 "（上限 `MAX_FOLLOW_PAGES`，不静默翻更多）")
            done_people += 1 if fetched_any else 0
            if exhausted:
                break
        hops_done = hop
        notes.append(f"  · 第 {hop} 跳：{done_people}/{len(frontier)} 个人 ⇒ "
                     f"{requests_used - started} 次请求（followees 页），"
                     f"新增 {len(discovered)} 个可继续扩的 user"
                     + (f"（另有 {no_token} 个没带 `url_token`：进候选池，下一跳不扩）"
                        if no_token else ""))
        if exhausted:
            notes.append(
                f"# 预算：`--max-requests` 用尽 ⇒ **停在第 {hop} 跳**"
                f"（第 {hop} 跳只扩了 {done_people}/{len(frontier)} 个人；"
                f"累计发了 {requests_used} 次请求）。已经扩到的人都在候选池里")
            break
        if not discovered:
            notes.append(f"# 第 {hop} 跳没有新用户 ⇒ 扩散到此为止（{hop} 跳）")
            break
        frontier = discovered
    else:
        notes.append(f"# 扩散完成：{hops} 跳")
    notes.append("  · 方向：**只扩出边**（`followees`）；粉丝（`followers`）是另一个方向，"
                 "本次没抓（要入边请另跑 `followers` 那一族）")
    return pool, requests_used, hops_done, notes


def _comment_page(answer_id: str, *, raw_dir: Path) -> tuple[Path, int, int, bool]:
    """抓一条回答的第 0 页评论（`limit=20&offset=0`），落盘并返回
    `(路径, 页数, 评论条数, 还有没有下一页)`。

    端点族是 `answer_comments`（`comment_v5/answers/{id}/root_comment`）：`task_key` 用
    kind `comment`（`TASK_ENDPOINTS` 里 `comment` → `answer_comments`），文件名用
    **0 基页号** `_p0`（装载器 `_mm_comments` 认的形状）。

    **零评论是成功**：`{"data": [], "paging": {"is_end": true}}` 是一份合法结果，页数照记
    1 页——把"这条回答没人评论"报成失败，会让重试无限循环。

    `还有没有下一页` 是要说出来的（页面上有 `paging.is_end`）：本次只抓第 0 页，所以
    "这条回答有 200 条评论而只落了 20 条"必须看得见，不能因为记账是"1 页"就显得抓全了。
    """
    target = _raw_page_path(raw_dir, prefix=answer_id, endpoint="answer_comments", page=0)
    raw, document = _fetch_json(
        "comment", answer_id, 1,
        where=(f"补抓评论 answer/{answer_id} 第 0 页"
               f"（`comment_v5/answers/{answer_id}/root_comment`）"),
        target=target)
    path = _archive_page(raw_dir, prefix=answer_id, endpoint="answer_comments", page=0, raw=raw)
    entries = _entries_of(document, where=f"answer/{answer_id} 的评论第 0 页")
    return path, 1, len(entries), not _is_end_of_page(document)


def _new_params(args, *, requests_used: int, hops_done: int = 0,
                raw_dir: Path | None = None) -> dict:
    """新开关落进 `batch.params` 的那几格。**只在用到时才出现**（老路径的 params
    逐字不变：`--from` / `--ids` 的批次记录与改前一个字节都不差）。"""
    params: dict = {}
    if args.seed is not None:
        params["seed"] = list(args.seed)
    if args.expand_question:
        params["expand_question"] = True
    if args.expand_follow:
        params["expand_follow"] = True
        params["hops"] = int(args.hops if args.hops is not None else HOPS_DEFAULT)
        params["follow_hops_done"] = int(hops_done)
    if args.with_comments:
        params["with_comments"] = True
        # worker 在**另一个进程**里跑：评论页要落到同一个目录，所以目录必须进批次记录
        # （worker 拿 `--raw-dir` 的缺省值会落到别处去，磁盘上就查不到那些页）。
        params["raw_dir"] = str(raw_dir if raw_dir is not None else DEFAULT_RAW_DIR)
    if args.max_requests is not None:
        params["max_requests"] = int(args.max_requests)
    if args.max_requests is not None or args.expand_follow or args.with_comments:
        params["requests_used"] = int(requests_used)
    return params



def _print_plan(items, args, store_id: str, *, extra_lines=()) -> None:
    print(f"# --dry-run：会建一个 crawl 批次，共 {len(items)} 条（store_id={store_id}）")
    for kind, src in items[:5]:
        print(f"  · {kind}/{src}")
    if len(items) > 5:
        print(f"  … 还有 {len(items) - 5} 条")
    for line in extra_lines:
        print(line)
    print("# 配额：扩库**不消耗用户命令配额**（admin 的运维动作），但 raw 字节账照记")
    print("# 没有写盘（批次表、逐条结果、pid 文件都没有动）")


def _spawn(args, batch_id: int, *, foreground: bool) -> None:
    if foreground:
        _run_batch(str(args.store), str(_app_db_path(args)), batch_id)
        return
    command = [sys.executable, "-m", "sentidb.mmcmd.crawl", "_run",
               "--store", str(args.store), "--app-db", str(_app_db_path(args)),
               "--batch", str(batch_id)]
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(command, creationflags=flags)  # noqa: S603 - 固定 argv
    # pid 文件由 **worker 自己**用独占创建写（见 `_run_batch`）：先写后起会让
    # "同一个批次起两个 worker"这件事看起来正常。


def _app_db_path(args) -> Path:
    return Path(_cli._app_db_path(args))


def _pid_path(args, batch_id: int) -> Path:
    return _app_db_path(args).parent / _PID_DIRNAME / f"crawl-{int(batch_id)}.pid"


# ---------------------------------------------------------------- retry


def _retry(args, conn, path, session) -> int:
    old = appdb.batch_row(conn, int(args.retry))
    # B-04：`cancelled` 也是"没跑"——它正是 `interrupted`（叫停）产生的那一档。
    # 原来只认 `failed`/`pending`，"叫停之后想继续"这个最常见的动作就永远重试不了。
    retryable = (appdb.BATCH_ITEM_FAILED, appdb.BATCH_ITEM_PENDING,
                 appdb.BATCH_ITEM_CANCELLED)
    leftover = [item for item in appdb.batch_items(conn, int(args.retry),
                                                   limit=10 ** 9)
                if str(item["state"]) in retryable]
    if not leftover:
        print(f"# 批次 {args.retry} 没有可重试的条目（失败 0、未跑 0、叫停后未跑 0）"
              "—— 不用重试")
        return _cli.EXIT_OK
    items = [(str(item["kind"]), str(item["src_id"])) for item in leftover]
    if args.dry_run:
        if args.json:
            print(json.dumps({"dry_run": True, "parent_batch": int(args.retry),
                              "total": len(items)},
                             ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
        else:
            print(f"# --dry-run：会按批次 {args.retry} 建一个新批次，重试 {len(items)} 条"
                  f"（旧批 total={int(old['total'])}、失败 {int(old['failed'])}）")
            print("# 没有写盘")
        return _cli.EXIT_OK
    batch_id = appdb.create_batch(
        conn, store_id=str(old["store_id"]), kind="crawl",
        initiator=session.principal_id,
        initiator_name=_name_of(conn, session.principal_id), items=items,
        params=old["params"], parent_batch=int(args.retry), only_failed=True)
    conn.commit()
    _audit(conn, session, "mm-crawl retry", batch_id=batch_id, total=len(items),
           note=f"批次 {batch_id}：重试 {args.retry} 的 {len(items)} 条（父批 {args.retry}）")
    _spawn(args, batch_id, foreground=args.foreground)
    if args.json:
        print(json.dumps({"batch": batch_id, "parent_batch": int(args.retry),
                          "total": len(items)}, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")))
        return _cli.EXIT_OK
    print(f"# 批次 {batch_id}：重试 {args.retry} 的 {len(items)} 条"
          f"（parent_batch={args.retry}，only_failed=1）")
    return _cli.EXIT_OK


# ---------------------------------------------------------------- stop


def _stop(args, conn, path, session) -> int:
    if args.batch is None:
        raise _cli.UsageError("`--stop` 要给 `--batch B`：停哪一个批次")
    row = appdb.batch_row(conn, int(args.batch))
    if str(row["state"]) != appdb.BATCH_RUNNING:
        print(f"# 批次 {args.batch} 已经是 {row['state']}，不用停")
        return _cli.EXIT_OK
    if args.dry_run:
        if args.json:
            print(json.dumps({"dry_run": True, "batch": int(args.batch),
                              "force": bool(args.force), "state": str(row["state"])},
                             ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
        else:
            print(f"# --dry-run：会给批次 {args.batch} 置 stop_requested=1"
                  f"（worker 每处理一条查一次）；{'并硬杀' if args.force else '不硬杀'}")
        return _cli.EXIT_OK
    appdb.request_batch_stop(conn, int(args.batch))
    conn.commit()
    if not args.force:
        _audit(conn, session, "mm-crawl stop", batch_id=int(args.batch), total=None,
               note=f"批次 {args.batch}：协作式停止请求（stop_requested=1）")
        if args.json:
            print(json.dumps({"batch": int(args.batch), "stop_requested": True,
                              "state": str(row["state"]),
                              "grace_seconds": STOP_GRACE_SECONDS},
                             ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
            return _cli.EXIT_OK
        print(f"# 已请求停止批次 {args.batch}（协作式：worker 处理完当前这条就收尾）")
        print(f"# worker 不响应（> {STOP_GRACE_SECONDS} 秒）时用 `--stop --batch "
              f"{args.batch} --force` 硬杀")
        return _cli.EXIT_OK

    killed = _kill(args, int(args.batch))
    appdb.note_batch_interrupt(conn, int(args.batch), reason="killed")
    state = appdb.finish_batch(conn, int(args.batch), interrupted_reason="killed")
    _cancel_leftover(conn, int(args.batch))
    conn.commit()
    _audit(conn, session, "mm-crawl stop", batch_id=int(args.batch), total=None,
           note=f"批次 {args.batch}：硬杀（taskkill /F /T，pid={'有' if killed else '无'}）")
    if args.json:
        print(json.dumps({"batch": int(args.batch), "state": state,
                          "interrupted_reason": "killed", "killed": killed},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return _cli.EXIT_OK
    print(f"# 批次 {args.batch} 已硬杀：state={state}，原因 killed"
          f"（与 `user` 主动停、`crash` 心跳断要分得开）")
    return _cli.EXIT_OK


def _kill(args, batch_id: int) -> bool:
    pid_file = _pid_path(args, batch_id)
    if not pid_file.is_file():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True, check=False)
        else:
            os.kill(pid, 15)
        return True
    except OSError:
        return False


def _cancel_leftover(conn, batch_id: int) -> None:
    """硬杀之后把还没跑的标 `cancelled`（它们没跑，**不是失败**）。"""
    conn.execute(
        "UPDATE batch_item SET state = ?, reason = ?, updated_at = ? "
        "WHERE batch = ? AND state = ?",
        (appdb.BATCH_ITEM_CANCELLED, "硬杀时还没轮到", appdb._now_text(),
         int(batch_id), appdb.BATCH_ITEM_PENDING))
    conn.commit()


# ---------------------------------------------------------------- status


def _status(args, conn, path, session) -> int:
    if args.batch is not None:
        batch_id = int(args.batch)
        row = appdb.batch_row(conn, batch_id)
    else:
        rows = appdb.list_batches(conn, store_id=appdb.store_id(str(args.store)),
                                  limit=1)
        if not rows:
            if args.json:
                # `--status --json` 在"还没有批次"时也要是**同一个信封**（`batch` 为 null）：
                # 界面那屏拿 `batch` 判有没有，喂一句人话会让它解析失败。
                print(json.dumps({"batch": None, "failures": [],
                                  "heartbeat_seconds": None, "stale": False},
                                 ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":")))
                return _cli.EXIT_OK
            print("# 这个库还没有批次（`mm-crawl --start` 会建第一个）")
            return _cli.EXIT_OK
        batch_id = int(rows[0]["id"])
        row = rows[0]
    items = appdb.batch_items(conn, batch_id, limit=10 ** 9)
    failed = [item for item in items if str(item["state"]) == appdb.BATCH_ITEM_FAILED]
    heartbeat = _heartbeat_seconds(row)
    stale = (str(row["state"]) == appdb.BATCH_RUNNING
             and heartbeat is not None and heartbeat > appdb.BATCH_HEARTBEAT_SECONDS)
    if stale and not args.json:
        # S-03：`crash` 原来**没有生产者**——进程没了，批次永远停在 `running`。
        # `--status` 已经算出 stale，这里补两行把它落盘（并结算）。
        appdb.note_batch_interrupt(conn, batch_id, reason="crash")
        appdb.finish_batch(conn, batch_id, interrupted_reason="crash")
        conn.commit()
        row = appdb.batch_row(conn, batch_id)
    if args.json:
        print(json.dumps({
            "batch": dict(row), "failures": [dict(item) for item in failed],
            "heartbeat_seconds": heartbeat, "stale": stale,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str))
        return _cli.EXIT_OK
    print(f"批次 {batch_id}：kind={row['kind']} state={row['state']}")
    print(f"# 进度 {int(row['done'])}/{int(row['total'])}"
          f"（成功 {int(row['succeeded'])} · 失败 {int(row['failed'])}）")
    limits = _params_of(row)
    if limits.get("max_requests") is not None:
        # `--max-requests` 的**账**：批次记录里那份（`params`）原样念出来，
        # 不在这里另算一次"发了多少"。
        print(f"# 上限：`--max-requests {limits['max_requests']}`"
              f"（建批次时展开已发 {limits.get('requests_used', 0)} 次请求）")
    if limits.get("expand_question"):
        print("# 展开：`--expand-question`（题目下的回答 id 是建批次时枚举出来的）")
    if limits.get("expand_follow"):
        print(f"# 展开：`--expand-follow --hops {limits.get('hops')}`"
              f"（实际扩了 {limits.get('follow_hops_done', 0)} 跳；建批次时抓的是"
              " `followees` 出边，页落在 raw 目录里）")
    if limits.get("with_comments"):
        print(f"# 评论：`--with-comments`（每条 answer 抓第 0 页评论，页数记在 "
              f"`batch_item.reason` 的 `pages=`；落在 {limits.get('raw_dir')}）")
    if heartbeat is not None:
        print(f"# 心跳：{heartbeat:.0f} 秒前更新"
              + (f"（超过 {appdb.BATCH_HEARTBEAT_SECONDS} 秒没动 ⇒ 判 `crash`）"
                 if stale else ""))
    if row["interrupted_reason"]:
        print(f"# 中断原因：{row['interrupted_reason']}")
    if failed:
        print(f"# 失败的 {len(failed)} 条（原因已落盘）：")
        for item in failed[:10]:
            print(f"  {item['ordinal']}. {item['kind']}/{item['src_id']}：{item['reason']}")
        if len(failed) > 10:
            print(f"  … 还有 {len(failed) - 10} 条（`mm-batch --show {batch_id}` 看全部）")
        print(f"# 重试：`mm-crawl --retry {batch_id}`"
              "（新批次引用旧批，只带失败/未跑的那些）")
    return _cli.EXIT_OK


# ---------------------------------------------------------------- worker


def _run_batch(store_dir: str, app_db_path: str, batch_id: int) -> int:
    """worker：**逐条**处理 `pending` 行，进度写 `app.db`，最后结算状态。"""
    from sentidb.identity import EntityKey
    from sentidb import corpus as corpus_module

    # S-12：**认领**。同一个批次只许一个 worker——用 pid 文件独占创建当判据
    # （两个 worker 各自看到同一批 `pending` 时，抓取动作会做两遍；计数不会，但抓取会）。
    pid_file = Path(app_db_path).parent / _PID_DIRNAME / f"crawl-{int(batch_id)}.pid"
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(pid_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        owner = pid_file.read_text(encoding="utf-8").strip()
        print(f"# 批次 {batch_id} 已经有 worker 在跑（pid {owner or '未知'}）："
              "这个 worker 不认领、直接退出")
        return _cli.EXIT_OK
    os.write(handle, str(os.getpid()).encode("utf-8"))
    os.close(handle)

    conn = appdb.connect(app_db_path)
    # **自动提交**（isolation_level=None）：worker 每次读 atch / 写 atch_item 之间
    # 还有别的写者（corpus.ingest_raw 会往 app.db 记字节账）。默认事务模式下，一次
    # SELECT 会把读事务一直开到下次 commit/rollback ⇒ 回滚日志模式下**读会挡住写**，
    # 于是一条内容也写不进去（实测：5 秒后 database is locked）。
    # 自动提交之后每条语句各成事务：没有长读事务，进度也是逐条落盘的（崩了也只丢当前这条）。
    conn.isolation_level = None
    try:
        row = appdb.batch_row(conn, int(batch_id))
        if str(row["state"]) != appdb.BATCH_RUNNING:
            return _cli.EXIT_OK
        args = argparse.Namespace(store=store_dir, app_db=app_db_path)
        # ⚠️ **这里原来写的是 `recover="report"`** —— 那是**只读诊断**句柄（`multimodel`
        # 的 `_refuse_write`："report 模式绝对禁写"），于是 worker 的每一条都以
        # `ValueError: … report 模式绝对禁写 …` 失败：抓取成功、语料一条也写不进去，
        # 而批次看起来只是"全失败"（实测：`--foreground` 跑一条 answer，batch_item 的
        # reason 就是这一句）。扩库是**写**操作，必须用正常句柄（缺省 `truncate`）。
        store = _cli._open_mm_store(args)
        try:
            params = _params_of(row)
            with_comments = bool(params.get("with_comments"))
            raw_dir = Path(str(params.get("raw_dir") or DEFAULT_RAW_DIR))
            items = appdb.batch_items(conn, int(batch_id), limit=10 ** 9)
            pending = [item for item in items
                       if str(item["state"]) == appdb.BATCH_ITEM_PENDING]
            last_commit = time.monotonic()
            since_commit = 0
            stop_reason = None
            for position, item in enumerate(pending):
                if _stop_requested(conn, int(batch_id)):
                    stop_reason = "user"
                    break
                key = EntityKey(str(item["kind"]), str(item["src_id"]))
                task_key = corpus_module.make_task_key(key.kind, str(key.src_id))
                try:
                    seq, _raw_len = _cli._corpus_fetch_and_ingest(store, key, task_key)
                except Exception as exc:                       # noqa: BLE001
                    appdb.step_batch_item(conn, int(batch_id), int(item["ordinal"]),
                                          state=appdb.BATCH_ITEM_FAILED,
                                          reason=_reason_of(exc))
                else:
                    if with_comments and str(key.kind) == "answer":
                        # 分页族的产出**按页数记账**（不按行数）：一条回答的正文是
                        # 一个实体、它的一页评论是**一页**。零评论 = `pages=1;comments=0`
                        # ——**成功**（把"没人评论"报成失败会让重试无限循环）。
                        try:
                            _path, pages, count, has_more = _comment_page(
                                str(key.src_id), raw_dir=raw_dir)
                        except Exception as exc:                # noqa: BLE001
                            appdb.step_batch_item(
                                conn, int(batch_id), int(item["ordinal"]),
                                state=appdb.BATCH_ITEM_FAILED, seq=int(seq),
                                reason=("评论页失败（回答正文已入库，只差这一页评论）："
                                        + _reason_of(exc)))
                        else:
                            appdb.step_batch_item(
                                conn, int(batch_id), int(item["ordinal"]),
                                state=appdb.BATCH_ITEM_OK, seq=int(seq),
                                reason=(f"pages={pages};comments={count}"
                                        + (";more=1" if has_more else "")))
                    else:
                        appdb.step_batch_item(conn, int(batch_id), int(item["ordinal"]),
                                              state=appdb.BATCH_ITEM_OK, seq=int(seq))
                since_commit += 1
                if (since_commit >= COMMIT_EVERY
                        or time.monotonic() - last_commit >= COMMIT_SECONDS):
                    since_commit = 0
                    last_commit = time.monotonic()
            if stop_reason is not None:
                _cancel_pending(conn, int(batch_id))
            appdb.finish_batch(conn, int(batch_id), interrupted_reason=stop_reason)
            conn.commit()
        finally:
            store.close()
    finally:
        conn.close()
        try:
            pid_file.unlink()
        except OSError:
            pass
    return _cli.EXIT_OK


def _stop_requested(conn, batch_id: int) -> bool:
    row = conn.execute("SELECT stop_requested FROM batch WHERE id = ?",
                       (int(batch_id),)).fetchone()
    return bool(row and int(row[0]))


def _cancel_pending(conn, batch_id: int) -> None:
    conn.execute(
        "UPDATE batch_item SET state = ?, reason = ?, updated_at = ? "
        "WHERE batch = ? AND state = ?",
        (appdb.BATCH_ITEM_CANCELLED, "叫停时还没轮到", appdb._now_text(),
         int(batch_id), appdb.BATCH_ITEM_PENDING))


def _reason_of(exc: BaseException) -> str:
    """失败原因**必须落盘**（T-21 的教训）：类型 + 一句话，截到 500 字符。"""
    text = str(exc).strip().replace("\n", " ")
    reason = f"{type(exc).__name__}: {text}" if text else type(exc).__name__
    return reason[:500]


def _heartbeat_seconds(row) -> float | None:
    stamp = row["updated_at"]
    if not stamp:
        return None
    from datetime import datetime, timezone

    try:
        moment = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - moment).total_seconds())


# ---------------------------------------------------------------- 小工具


def _name_of(conn, principal_id: int) -> str:
    return appdb.principal_name(conn, int(principal_id)) or f"id={principal_id}"


def _params_of(row) -> dict:
    """批次行的 `params`（建批次时写进去的那份 JSON）→ dict。

    读不懂就是空 dict：`--status` 不该因为一句旧记录里没有的开关而整条命令失败
    （`params` 是**给人看的记录**，不是判据的输入）。
    """
    if "params" not in row.keys():
        return {}
    raw = row["params"]
    if not raw:
        return {}
    try:
        document = json.loads(str(raw))
    except ValueError:
        return {}
    return document if isinstance(document, dict) else {}


def _audit(conn, session, command: str, *, batch_id: int, total: int | None,
           note: str) -> None:
    _cli._audit(conn, session, command, affected_rows=total, note=note)
    # **必须提交**：这条 INSERT 会握着写锁，而接下来 worker 在**另一个连接**上写进度。
    # 不提交的话 worker 的第一条 atch_item 会等到 busy_timeout 超时（实测 5 秒后
    # database is locked）——而"批次建了、一条都没跑"看起来像爬到一半崩了。
    conn.commit()


def _worker_main(argv: list[str]) -> int:
    """独立进程入口：python -m sentidb.mmcmd.crawl _run --store … --batch N。"""
    if argv and argv[0] == "_run":
        argv = argv[1:]
    parser = argparse.ArgumentParser(prog="mm-crawl _run")
    parser.add_argument("--store", required=True)
    parser.add_argument("--app-db", required=True)
    parser.add_argument("--batch", type=int, required=True)
    parsed, _unknown = parser.parse_known_args(argv)
    return _run_batch(str(parsed.store), str(parsed.app_db), int(parsed.batch))


if __name__ == "__main__":                                    # pragma: no cover
    raise SystemExit(_worker_main(sys.argv[1:]))
