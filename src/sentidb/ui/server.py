"""`sentidb.ui` 的 HTTP 壳：**零依赖**（`http.server`）+ 一个 `run()` 适配器。

## 为什么是"进程内调 CLI"而不是子进程

前端**不实现任何查询**：它把 CLI 的 `--json` 摆出来。于是"每个数字来自真命令"是
**结构性保证**——这里根本没有第二条算数的路。进程内调而不是 `subprocess`：

* 快一个数量级（不用起解释器、不用重新开库）；
* `run()` 把 stdout/stderr **重定向到内存**，页面上不会出现命令的临时输出；
* `--json` 信封已经统一（T-20），解析一次就够。

## 三条纪律

1. `run()` **不吞异常**：`SystemExit` 归一成退出码，其余异常**原样抛出**
   （吞掉会让"页面空白"变成一个没有原因的状态）。
2. **一次只跑一条命令**（全局锁）：`main()` 会重定向进程级的 stdout，两条命令并发会
   互相截胡——锁的代价只有几毫秒，而截胡的表现是"数字串到别的屏"。
3. **读命令不写盘**：这一层的 GET 全是只读，`mm-ui` 自己也不写审计（`D-59 ⑧`）。
   写入只来自**显式动作**：管理面的改盘四样 / 审批 / 删账号 / 删区 / 写库·处理的三条
   语料命令（各过 `confirm` 那道门），以及研究台的 `POST /api/export`（`_export`，
   只写 `<store 的父目录>/exports/`）。
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from sentidb import cli
from sentidb.ui import views

#: 静态目录（与 `views.py` 同级）。
STATIC_DIR = Path(__file__).with_name("static")
#: 页面的**展示默认值**（不是命令的上限）：一页 50 条、最多 200 条。
#: 它们只决定"这一屏取多少行"，与 `mm-relational --limit` 自己的缺省无关；
#: 写进 `mm-ui --help` 就是为了"页面上看到的数与命令面上说的同源"。
DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 200

#: 一次只跑一条命令（`main()` 会重定向进程级 stdout）。
_CLI_LOCK = threading.Lock()

#: **这一次请求里真跑过的 argv**（按线程隔离）。用途只有一个：让结果框能显示"你刚点的那一下
#: 到底跑了哪条命令"，而且由服务端回显、前端不拼——前端自己维护一份"动作 → 命令"的映射
#: 就是第二处实现，正是这个项目反复出问题的地方（docs/21 §8.1-4）。
_LAST_CMDS = threading.local()

#: **只读 `--json` 调用的短期缓存**（秒）。`0` = 关掉。
#:
#: 为什么需要它：在 21 万行的真库上 `mm-info` 要 16 秒、`mm-profile` 19 秒 ——
#: 三条加起来 41 秒才画出门口那一屏。而**这些数在两次观测之间不会变**（只有
#: 写入才会让 head 前进），所以短 TTL 缓存是安全的。
#:
#: 三条边界，都是为了"宁可慢也不要显示旧数"：
#:
#: 1. **只缓存 `--json` 且退出码 0 的调用** —— 写命令的结果不缓存（那条路
#:    本来就不该走缓存），失败结果也不缓存（下一次可能是通的）。
#: 2. **TTL 之内的第二次请求才命中**；过了就重跑。研究场景下 60 秒里数据
#:    不变，但用户点了"移出几条"之后刷新必须看到新数。
#: 3. **写命令一律清空整个缓存** —— 与其猜"哪几个读命令受这次写影响"，
#:    不如全清。这条让"改完立刻看到"成立，也免掉一类难查的陈旧读数。
CACHE_TTL_SECONDS = float(os.environ.get("SENTIDB_UI_CACHE_TTL", "600"))

#: **永远不进缓存**的几个参数：它们的值本身就是秘密（口令），而缓存 key 里含 argv。
#: 扫过一遍：`--password`（`mm-login`）与 `--passwd`（`mm-account` 的那个旗标虽是
#: 命令名而非取值，仍一并排除），以及所有"身份会变"的命令 —— 那两条的**结果**由
#: 谁登录决定，缓存会把"上个身份看到的"给下一个人。
SENSITIVE_FLAGS = ("--password", "--passwd", "--token", "--secret")
SENSITIVE_COMMANDS = ("mm-login", "mm-logout")

_CACHE: dict[tuple, tuple[float, int, str, str]] = {}
_CACHE_LOCK = threading.Lock()


def _argv_flag(argv: list[str], flag: str) -> str | None:
    """从 `argv` 里取一个选项的值（支持 `--flag v` 与 `--flag=v`）。"""
    for index, token in enumerate(argv):
        if token == flag and index + 1 < len(argv):
            return str(argv[index + 1])
        if token.startswith(flag + "="):
            return token.split("=", 1)[1]
    return None


def _is_sensitive(argv: list[str]) -> bool:
    """这条调用**不许进缓存**（口令、或身份会变的命令）。

    为什么必须在这里拦：缓存 key 是 `(tuple(argv), 指纹)`，而 `mm-login name
    --password 明文` 的 argv 里有明文口令 —— 一旦进缓存，明文就长期留在进程内存
    的字典里（还可能被调试器/序列化看到）。身份命令的**结果**同样不能缓存：
    换个人登录，`_is_anonymous` 之类的读数就变了。
    """
    for token in argv:
        if token in SENSITIVE_COMMANDS:
            return True
        for flag in SENSITIVE_FLAGS:
            if token == flag or token.startswith(flag + "="):
                return True
    return False


def _clear_cache() -> None:
    """身份变了就**整片作废**：缓存里的读数是按上一个身份算的。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def _fingerprint(argv: list[str]) -> tuple:
    """缓存指纹：**语料库的 head + app.db 的 mtime**。

    为什么不按"写命令就清空缓存"来失效：判"哪条是写命令"要维护一张名单，
    而这张名单一定会漏（今天就漏过一次 —— `_is_anonymous` 跑的
    `mm-workspace --list` 不带 `--json`，被当成写命令，于是**每次打开门口都
    把整片缓存清空**，三条慢命令全重跑，40 秒白省）。

    **指纹是构造出来的自动失效**：数据一变，head 或 mtime 就变，旧缓存自然
    不被命中，不需要任何人记得去清。取不到指纹（路径不存在 / 不是库）时返回
    `None` ⇒ 这条调用**不缓存**（宁可不缓存，也不返回可能过期的数）。
    """
    store = _argv_flag(argv, "--store")
    app_db = _argv_flag(argv, "--app-db")
    stamp: list = []
    try:
        if store:
            commit_file = Path(store) / "commit.json"
            stamp.append(int(commit_file.stat().st_mtime_ns))
        else:
            stamp.append(0)
    except OSError:
        return None
    try:
        if app_db:
            stamp.append(int(Path(app_db).stat().st_mtime_ns))
        else:
            stamp.append(0)
    except OSError:
        stamp.append(0)
    return tuple(stamp)

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


def _record_command(argv) -> None:
    """把这条 argv 记进**当前线程**的清单（`_reset_commands()` 由写动作入口先清一次）。

    线程隔离而不是全局：`ThreadingHTTPServer` 一个请求一条线程，全局清单会在并发时把
    A 请求跑过的命令记到 B 的结果框里——那比不显示更坏（用户会以为自己点的那下跑了别的）。
    """
    bucket = getattr(_LAST_CMDS, "list", None)
    if bucket is None:
        return
    bucket.append(" ".join(str(part) for part in argv))


def _reset_commands() -> None:
    _LAST_CMDS.list = []


def _commands_of() -> list:
    return list(getattr(_LAST_CMDS, "list", []) or [])


def run(argv: list[str], *, fresh: bool = False) -> tuple[int, str, str]:
    """跑一条 `cli.main` 并把 `(退出码, stdout, stderr)` 交回来。

    `SystemExit` 归一成整数（`None` ⇒ 0，非整数 ⇒ 2，与 argparse 的约定一致）；
    **其它异常不许在这里变成 "失败"**——那会让原因消失。

    **读结果按 `CACHE_TTL_SECONDS` 缓存**，用 `_fingerprint` 自动失效：
    库 head 或 `app.db` 的 mtime 一变，旧缓存自然不被命中——不需要任何地方
    记得去清（那条"写命令就清空"的规则今天漏过一次，见 `_fingerprint`）。

    `fresh=True` ⇒ **绕过缓存读一次**：只有"删账号 / 删区"的 `confirm_name` 自查看这条。
    判据：缓存里可能是 10 分钟前的名字，而不可逆动作不能拿旧名字来核对新敲的名字。
    """
    cache_key = None
    stamp = None if (fresh or _is_sensitive(argv)) else _fingerprint(argv)
    if stamp is not None:
        cache_key = (tuple(argv), stamp)
        now = time.monotonic()
        with _CACHE_LOCK:
            hit = _CACHE.get(cache_key)
        if hit is not None and now - hit[0] < CACHE_TTL_SECONDS:
            return hit[1], hit[2], hit[3]

    out, err = io.StringIO(), io.StringIO()
    code = 0
    with _CLI_LOCK:
        _record_command(argv)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                # ⚠️ **main() 是「返回退出码」而不是「抛 SystemExit」**（用法错误走
                # _check_args 那条返回路径）。只看异常会把 3 读成 0 —— 那会让页面把
                # "命令没跑通"显示成成功。
                result = cli.main(list(argv))
            code = result if isinstance(result, int) else 0
        except SystemExit as exit_signal:
            value = exit_signal.code
            code = value if isinstance(value, int) else (0 if value is None else 2)
    stdout, stderr = out.getvalue(), err.getvalue()

    # 只缓存成功的结果：失败下一次可能是通的，缓存会把一次失败钉住。
    if cache_key is not None and code == 0:
        with _CACHE_LOCK:
            _CACHE[cache_key] = (time.monotonic(), code, stdout, stderr)
    return code, stdout, stderr


def _request_run(run):
    """**一屏之内，同一条 argv 只跑一次**（请求级的重复取数去重）。

    与 `_CACHE` 的分工：`_CACHE` 跨请求（TTL + head 指纹），这一层只管**一次渲染**。
    为什么还要这一层——`SENTIDB_UI_CACHE_TTL=0`（"每屏都读最新的"）时跨请求缓存是关的，
    而**同一屏里**重复的 argv 仍然不该跑第二遍：那两次读的是同一时刻的同一份数据。
    实测（小库、`calls` 由 `_scratch/perf_ui/profile_views.py` 数出来）：workspace 一屏
    20 条调用里有 1 条重复的 `mm-info --json`（`_ws_zone_shell` 与 `_ws_shell_tail`
    各要一次 head），mainlib 一屏 19 条里有 2 条重复的 `mm-agg --by author_id`。

    **不改变任何一个数**：命中时交回去的就是上一次的 `(code, stdout, stderr)` 三元组，
    argv 逐字相同 ⇒ 命令面的输出逐字相同。所以载荷的键、顺序、值类型、列表顺序都不动。

    三条边界与 `run()` 一致：
    1. `fresh=True` **穿透**（不可逆动作的自查不许拿旧名字核对新敲的名字）；
    2. **失败不记**（失败的下一次可能是通的——与 `_CACHE` 同一条判据）；
    3. 只活在这一个请求里（下次请求重新读，跨请求那份交给 `_CACHE`）。
    """
    seen: dict[tuple, tuple[int, str, str]] = {}

    def run_once(argv, *, fresh: bool = False) -> tuple[int, str, str]:
        key = tuple(argv)
        if fresh:
            return run(argv, fresh=True)
        hit = seen.get(key)
        if hit is not None:
            return hit
        result = run(argv)
        if result[0] == 0:
            seen[key] = result
        return result

    return run_once


class Config:
    """一次 `mm-ui` 的取景：库路径 + 旁路库路径。"""

    def __init__(self, store: str, app_db: str | None) -> None:
        self.store = str(store)
        self.app_db = None if app_db is None else str(app_db)

    @property
    def base(self) -> list[str]:
        argv = ["--store", self.store]
        if self.app_db is not None:
            argv += ["--app-db", self.app_db]
        return argv


def _views_landing(config: Config) -> dict:
    return views.landing(_request_run(run), config.base)


def _views_admin(config: Config, query: dict) -> dict:
    return views.admin(_request_run(run), config.base)


#: 管理面的动作。**改盘的那四个必须带 `confirm`**（页面上是弹层确认）；只读的不用。
ADMIN_READ_ACTIONS = ("verify", "stale", "approve-all", "batch-list")
ADMIN_WRITE_ACTIONS = ("snapshot", "rebuild", "compact", "restore")
ADMIN_ACCOUNT_ACTIONS = ("account-enable", "account-disable", "account-passwd")
#: 审批队列的**逐条 / 批量**动作（`24-screen-admin-v3` 的守门那一组）。
#: 命令面本来就有 `--approve <id>` / `--reject <id> --note`；这里只是把 web 这一层接上。
#: 批量批准走 `--approve --ids <文件>`（上限 1000）；批量驳回没有 `--ids`，
#: 服务端逐条 `--reject`，**一条失败不吞**（汇总里逐条报）。
ADMIN_REQUEST_ACTIONS = ("request-approve", "request-reject",
                         "request-approve-ids", "request-reject-ids")
#: **不可逆动作**：删账号 / 删区。除 `confirm` 外还要 `confirm_name`，且服务端**自己查一遍**
#: 名字再逐字比（前端传什么都证明不了"用户看见了什么"）。
#: 这两条留在 **admin 门内**（判据见 `_admin_action` 的注释），不靠前端判 admin。
ADMIN_DELETE_ACTIONS = ("account-remove", "workspace-delete")
#: 写库 · 处理（稿子 `24` 的 `write` 组）：**名单预检 + 三条语料写命令**。
#: * `corpus-precheck` 是 `mm-status --ids`（**只读**：不写 app.db / 语料 / 审计）；
#: * `corpus-add` / `corpus-update` / `corpus-delete` 是 `mm-corpus-{add,update,delete}`。
#:   三条命令**一次只吃一个 `kind src_id`**（`--help` 的 positional），所以"一批"
#:   由这一层**逐条**跑：一条一个提交点，一条失败不吞，结果逐条交回页面。
#:   `mm-corpus-delete` 另要 `--yes`（非交互形态缺它 ⇒ 3），页面上的**第二下**
#:   （弹层里再点）才给 `confirm`，这一层缺 `confirm` 也不发。
ADMIN_CORPUS_ACTIONS = ("corpus-precheck", "corpus-add", "corpus-update",
                        "corpus-delete")
#: 采集（扩库）：**一条动作**，因为命令面只有一条：`mm-crawl --start`。
#: * 收 `{lines|seed, limit, max_requests, expand_follow, hops, expand_question,
#:   with_comments, confirm}`；`lines` 与 `seed` **只能给一个**（命令面互斥）；
#: * **真起进程**：`mm-crawl --start` 自己 `Popen` 一个 worker（`sentidb.mmcmd.crawl
#:   _run`），所以这个 HTTP 请求只等"建批次"那一下，**爬取不在请求线程里跑**；
#: * `confirm` 缺失 ⇒ 3（与改盘 / 批量批准同一条门）：它会真抓 N 次。
ADMIN_CRAWL_ACTIONS = ("crawl-start",)


def _list_items(code: int, out: str) -> list[dict]:
    """一条 `--json` 的 stdout → `items[]`（拿不到就是空表，**不抛**）。"""
    if code != 0 or not out.strip().startswith("{"):
        return []
    try:
        document = json.loads(out)
    except ValueError:
        return []
    items = document.get("items") if isinstance(document, dict) else None
    return [item for item in (items or []) if isinstance(item, dict)]


def _command_failure(code: int, out: str, err: str) -> str:
    """一条命令失败时的**原因原文**：优先 `--json` 信封的 `reason`，否则 stderr。

    `mm-status` 之类的命令在 `--json` 下把原因写进 stdout 的 `{"outcome":"failed",
    "reason":…}`；只用 stderr 会把最准确的那句丢掉。两条都空也**不编**原因。
    """
    reason = ""
    if out.strip().startswith("{"):
        try:
            document = json.loads(out)
        except ValueError:
            document = None
        if isinstance(document, dict) and document.get("reason"):
            reason = str(document["reason"]).strip()
    return reason or err.strip() or f"命令退出码 {code}，没有给出原因"


def _corpus_precheck(config: Config, payload: dict) -> dict:
    """**真预检**：名单 → 临时 `--ids` 文件 → `mm-status --ids --json` → 一行一结果。

    三条口径，都来自命令本身，不在这里另立一套：

    * `mm-status --ids` 的清单是**每行 `kind src_id`**（`--ids` 的 `--help`），
      且**一次只判一个 kind**（混着给 ⇒ 3「按 kind 拆成几份清单分别跑」）。
      所以这里只按 kind **分组写几份临时文件**，每一行的判定仍然由命令给——
      这一层不自己判"在不在库"，只把命令的 `items[]` 按给入顺序摆回表里。
    * 上限用 `cli.BULK_MAX`（命令自己写死的那个数），不另抄一个。
    * 行的状态就是命令的字段：`in_store` / `tombstone` / `versions` / `workspaces`；
      命令没判（格式读不懂 / 整组被拒）的行写命令的原因原文，**不编**一个状态。
    """
    base = config.base
    lines = payload.get("lines")
    if not isinstance(lines, list):
        return {"action": "corpus-precheck", "code": 3, "stdout": "", "stderr": "",
                "rows": [], "counts": _corpus_counts([]), "limit": cli.BULK_MAX,
                "error": "名单要是字符串数组（每条一行 `kind src_id`）"}

    rows: list[dict] = []
    groups: dict[str, list[int]] = {}
    for raw in lines:
        line = str(raw).strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        row = {"index": len(rows) + 1, "raw": line, "kind": None, "src_id": None,
               "state": "format", "versions": None, "workspaces": [],
               "reason": None}
        if len(parts) == 2:
            row["kind"], row["src_id"] = parts[0], parts[1]
            row["state"] = "pending"
            groups.setdefault(parts[0], []).append(len(rows))
        else:
            row["reason"] = ("认不出这一行：`mm-status --ids` 的清单是每行 "
                             f"`kind src_id`（收到 {len(parts)} 个词）")
        rows.append(row)

    if not rows:
        return {"action": "corpus-precheck", "code": 3, "stdout": "", "stderr": "",
                "rows": [], "counts": _corpus_counts([]), "limit": cli.BULK_MAX,
                "error": "名单是空的：预检要一行 `kind src_id`（空清单不是一次预检）"}
    if len(rows) > cli.BULK_MAX:
        return {"action": "corpus-precheck", "code": 3, "stdout": "", "stderr": "",
                "rows": [], "counts": _corpus_counts([]), "limit": cli.BULK_MAX,
                "error": (f"一次最多 {cli.BULK_MAX} 条（这一批 {len(rows)} 条）："
                          "分批跑（上限是 mm-status --ids 自己的）")}

    worst = 0
    first_error = None
    for kind, indexes in groups.items():
        handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                             encoding="utf-8")
        try:
            handle.write("".join(f"{kind} {rows[i]['src_id']}\n" for i in indexes))
            handle.close()
            code, out, err = run(["mm-status", "--ids", handle.name, "--json", *base])
        finally:
            try:
                Path(handle.name).unlink()
            except OSError:
                pass
        items = _list_items(code, out)
        if code == 0 and len(items) == len(indexes):
            for item, index in zip(items, indexes):
                row = rows[index]
                row["versions"] = int(item.get("versions") or 0)
                row["workspaces"] = item.get("workspaces") or []
                if item.get("in_store"):
                    row["state"] = "in_store"
                elif item.get("tombstone"):
                    row["state"] = "tombstone"
                else:
                    row["state"] = "missing"
            continue
        if code == 0:
            detail = (f"命令行数 {len(items)} 与名单 {len(indexes)} 不一致"
                      "（预检结果的顺序不可信，所以整组不算通过）")
        else:
            detail = _command_failure(code, out, err)
        worst = worst or code or 3
        first_error = first_error or detail
        for index in indexes:
            rows[index]["state"] = "refused"
            rows[index]["reason"] = detail

    return {"action": "corpus-precheck", "code": worst, "stdout": "", "stderr": "",
            "rows": rows, "counts": _corpus_counts(rows), "limit": cli.BULK_MAX,
            "error": first_error}


def _corpus_counts(rows: list[dict]) -> dict:
    """预检行的计数：每种状态几条、三颗动作各能作用于几条。**全部从 rows 现算**。"""
    counts = {"total": len(rows), "in_store": 0, "missing": 0, "tombstone": 0,
              "format": 0, "refused": 0, "add": 0, "refresh": 0, "remove": 0}
    for row in rows:
        state = str(row.get("state"))
        if state in counts:
            counts[state] += 1
        if state in ("missing", "tombstone"):
            counts["add"] += 1
        elif state == "in_store":
            counts["refresh"] += 1
            counts["remove"] += 1
    return counts


def _corpus_write(config: Config, action: str, payload: dict) -> dict:
    """三条语料写命令的**逐条**执行（一条一个提交点，一条失败不吞）。

    `mm-corpus-add/update/delete` 的契约是**一次一个 `kind src_id`**（positional，
    `--help` 的用法行），所以这里循环、逐条跑、逐条交回退出码与两端输出；页面的
    "N 条"就是这一份 `results` 的长度，不是另算的一个数。
    """
    if not payload.get("confirm"):
        return {"action": action, "code": 3, "stdout": "", "stderr": "",
                "error": ("这是真写库：请求里要带 confirm"
                          "（页面上是弹层里再点一次那一下）")}
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        return {"action": action, "code": 3, "stdout": "", "stderr": "",
                "error": "名单是空的：一次写至少要一条 `kind src_id`"}
    if len(items) > cli.BULK_MAX:
        return {"action": action, "code": 3, "stdout": "", "stderr": "",
                "error": (f"一次最多 {cli.BULK_MAX} 条（这一批 {len(items)} 条）："
                          "分批跑")}

    command = {"corpus-add": "mm-corpus-add",
               "corpus-update": "mm-corpus-update",
               "corpus-delete": "mm-corpus-delete"}[action]
    results = []
    ok = failed = 0
    worst = 0
    for item in items:
        kind = str((item or {}).get("kind") or "").strip()
        src = str((item or {}).get("src_id") or "").strip()
        if not kind or not src:
            results.append({"kind": kind, "src_id": src, "code": 3, "stdout": "",
                            "stderr": "缺 kind 或 src_id"})
            failed += 1
            worst = worst or 3
            continue
        argv = [command, kind, src, *config.base]
        if action == "corpus-delete":
            # 不可逆 ⇒ 命令自己还要 `--yes`（非交互形态缺它 ⇒ 3，不会挂住等输入）。
            argv.insert(3, "--yes")
        code, out, err = run(argv)
        results.append({"kind": kind, "src_id": src, "code": code,
                        "stdout": out.strip(), "stderr": err.strip()})
        if code == 0:
            ok += 1
        else:
            failed += 1
            worst = worst or code
    return {"action": action, "code": worst, "stdout": "", "stderr": "",
            "results": results, "ok": ok, "failed": failed,
            "total": len(items), "command": command}


def _seed_tokens(value) -> list[str]:
    """页面给的种子 → 一串 token（字符串或数组都认；**逗号分隔在这一层拆开**）。

    拆开只是把"一段话"还原成几颗种子，形状判定仍然交给命令（`--seed` 的三种形状：
    链接 ⇒ 展开成对象、`url_token` ⇒ `user <token>`、一句话关键词 ⇒ 退 3）。
    """
    if value is None:
        return []
    chunks = value if isinstance(value, list) else [value]
    tokens: list[str] = []
    for chunk in chunks:
        for token in str(chunk).replace("，", ",").split(","):
            text = token.strip()
            if text:
                tokens.append(text)
    return tokens


def _crawl_start(config: Config, payload: dict) -> dict:
    """`crawl-start`：把页面的表单翻成 **`mm-crawl --start` 的一次真实调用**。

    这一层不做任何抓取判断：候选池、种子解析、展开、上限全在命令里
    （`sentidb.mmcmd.crawl`），这里只做三件事——过 `confirm` 门、把 `lines` 写成
    临时 `--ids` 文件（命令的 `--ids` 只吃文件）、把开关**原样**转成参数。

    返回里的 `stdout` 是命令的一行 JSON 回执（含 `batch` / `total`）：页面用它去
    `mm-crawl --status --batch N` 看进度（进度在 `app.db`，与本进程无关）。
    """
    if not payload.get("confirm"):
        return {"action": "crawl-start", "code": 3, "stdout": "", "stderr": "",
                "error": ("扩库要 confirm：它会真抓 N 次（每条候选一次 HTTP 请求 + 一次入库"
                          "提交），页面上是弹层里再点一次那一下")}

    seeds = _seed_tokens(payload.get("seed"))
    lines = payload.get("lines")
    if seeds and lines:
        return {"action": "crawl-start", "code": 3, "stdout": "", "stderr": "",
                "error": ("`lines` 与 `seed` 只能给一个：命令面是 `--ids` 与 `--seed` "
                          "互斥（候选池只能有一个来源）")}
    argv = ["mm-crawl", "--start", *config.base]
    ids_path: Path | None = None
    if lines:
        if not isinstance(lines, list):
            raise ValueError("`lines` 要是字符串数组（每行 `kind src_id`，或只写 id 并给 kind）")
        kept = [str(line).strip() for line in lines if str(line).strip()
                and not str(line).strip().startswith("#")]
        if not kept:
            return {"action": "crawl-start", "code": 3, "stdout": "", "stderr": "",
                    "error": "名单是空的：`lines` 里没有一行可用的 `kind src_id`"}
        if len(kept) > cli.BULK_MAX:
            return {"action": "crawl-start", "code": 3, "stdout": "", "stderr": "",
                    "error": (f"一次最多 {cli.BULK_MAX} 行（这一批 {len(kept)} 行）："
                              "分批扩")}
        handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                             encoding="utf-8")
        handle.write("\n".join(kept) + "\n")
        handle.close()
        ids_path = Path(handle.name)
        argv += ["--ids", str(ids_path)]
        kind = str(payload.get("kind") or "").strip()
        if kind:
            argv += ["--kind", kind]
    elif seeds:
        for token in seeds:
            argv += ["--seed", token]
    else:
        return {"action": "crawl-start", "code": 3, "stdout": "", "stderr": "",
                "error": ("要给候选池：`seed`（一段话 / `url_token` / 知乎链接，逗号分隔）"
                          "或 `lines`（每行 `kind src_id`），二选一")}

    for flag, key in (("--limit", "limit"), ("--max-requests", "max_requests"),
                      ("--hops", "hops")):
        value = payload.get(key)
        if value in (None, ""):
            continue
        try:
            argv += [flag, str(int(value))]
        except (TypeError, ValueError):
            return {"action": "crawl-start", "code": 3, "stdout": "", "stderr": "",
                    "error": f"`{key}` 要是整数：收到 {value!r}"}
    for flag, key in (("--expand-follow", "expand_follow"),
                      ("--expand-question", "expand_question"),
                      ("--with-comments", "with_comments")):
        if payload.get(key):
            argv.append(flag)
    # 回执要机器可读：页面拿 `batch` 去看进度，不去解析人话。
    argv.append("--json")
    try:
        code, out, err = run(argv)
    finally:
        if ids_path is not None:
            try:
                ids_path.unlink()
            except OSError:
                pass
    shown = [("--ids <临时名单>" if ids_path is not None and token == str(ids_path)
              else token) for token in argv]
    return {"action": "crawl-start", "code": code, "stdout": out, "stderr": err,
            "argv": shown}


def _admin_action(config: Config, payload: dict) -> dict:
    """执行一次管理面动作，把 `(code, stdout, stderr)` 原样交回。

    这里**不重写命令**：每个动作就是一条（或两条）真实命令。
    改盘动作缺 `confirm` ⇒ 直接 3（页面上的"再点一次"就是给它补这个字段）。
    """
    action = str(payload.get("action") or "")
    base = config.base
    app_base = views._app_only(base)

    if action in ("verify", "stale"):
        command = "mm-verify" if action == "verify" else "mm-stats"
        extra = ["--json"] if action == "verify" else ["--stale", "--json"]
        code, out, err = run([command, *extra, *base])
        return {"action": action, "code": code, "stdout": out, "stderr": err}

    if action == "batch-list":
        code, out, err = run(["mm-batch", "--list", "--json", *base])
        return {"action": action, "code": code, "stdout": out, "stderr": err}

    if action == "corpus-precheck":
        # **只读**：临时 ids 文件在这一层，跑完就删；`mm-status` 不写 app.db /
        # 语料 / 审计（`--help` 写明的契约）。结果按给入顺序一行一条。
        return _corpus_precheck(config, payload)

    if action == "approve-all":
        return _admin_approve_all(base, action, payload)

    if action in ADMIN_REQUEST_ACTIONS:
        return _admin_request_action(base, action, payload)

    if action in ADMIN_DELETE_ACTIONS:
        return _admin_delete_action(app_base, base, action, payload)

    if action in ADMIN_ACCOUNT_ACTIONS:
        return _admin_account_action(app_base, action, payload)

    if action in ADMIN_WRITE_ACTIONS:
        return _admin_write_action(config, base, action, payload)

    if action in ("corpus-add", "corpus-update", "corpus-delete"):
        # 写库 · 处理的三个动作。**缺 confirm 不发**（页面上的第二下才带它）；
        # 逐条跑、逐条交回（三条命令一次只吃一个 `kind src_id`）。
        return _corpus_write(config, action, payload)

    if action in ADMIN_CRAWL_ACTIONS:
        return _crawl_start(config, payload)

    raise ValueError(
        f"不认识的动作：{action!r}（只有 "
        + " / ".join(*[ADMIN_READ_ACTIONS + ADMIN_WRITE_ACTIONS + ADMIN_ACCOUNT_ACTIONS
                       + ADMIN_REQUEST_ACTIONS + ADMIN_DELETE_ACTIONS
                       + ADMIN_CORPUS_ACTIONS + ADMIN_CRAWL_ACTIONS]) + "）")


def _admin_approve_all(base: list[str], action: str, payload: dict) -> dict:
    """「全部通过」：会真抓 N 次 ⇒ 缺 `confirm` 不执行（与改盘动作同一档）。"""
    # 2.3：影响面最大的一条（会真抓 N 次）**反而**以前没有门。现在与改盘动作同级：
    # 缺 `confirm` 不执行，且确认文案说破"逐条批准与它效果相同，只是不给你逐条看"。
    if not payload.get("confirm"):
        return {"action": action, "code": 3, "stdout": "",
                "stderr": "批量通过要 confirm：它逐条批准，效果与一条条点相同，"
                          "只是不给你逐条看的机会（页面上是「再点一次确认」）"}
    code, out, err = run(["mm-request", "--approve", "--all-pending", "--json",
                          *base])
    return {"action": action, "code": code, "stdout": out, "stderr": err}


def _admin_request_action(base: list[str], action: str, payload: dict) -> dict:
    """审批队列的逐条 / 批量动作（每条的门与判据见块内注释）。"""
    # 审批队列的逐条 / 批量动作。判据与门：
    # * 批量批准（`--ids`）与「全部通过」**同级**：缺 `confirm` 不执行（会真抓 N 次）。
    # * 驳回**必须带一句理由**（`mm-request --reject` 的 `--note`）：页面上的弹层把
    #   它标成必填，服务端也再判一次——前端必填挡不住直接打 API 的人。
    # * 批准单条**不要** `confirm`：稿子里它就是一下点击（一行、看得见是哪一条）。
    ids = payload.get("ids")
    one = payload.get("id")
    note = str(payload.get("note") or "")

    if action in ("request-reject", "request-reject-ids") and not note.strip():
        return {"action": action, "code": 3, "stdout": "",
                "stderr": "驳回要一句理由：命令面是 `mm-request --reject <id> --note TEXT`，"
                          "空理由会让申请人不知道该怎么改"}

    if action == "request-approve":
        if one in (None, "", 0):
            raise ValueError("缺 `id`（要批准的申请号）")
        code, out, err = run(["mm-request", "--approve", str(int(one)), "--json",
                              *base])
        return {"action": action, "code": code, "stdout": out, "stderr": err}

    if action == "request-reject":
        if one in (None, "", 0):
            raise ValueError("缺 `id`（要驳回的申请号）")
        code, out, err = run(["mm-request", "--reject", str(int(one)),
                              "--note", note.strip(), "--json", *base])
        return {"action": action, "code": code, "stdout": out, "stderr": err}

    chosen = [str(int(item)) for item in (ids or []) if str(item).strip()]
    if not chosen:
        raise ValueError("缺 `ids`（要批量处理的申请号）")

    if action == "request-approve-ids":
        if not payload.get("confirm"):
            return {"action": action, "code": 3, "stdout": "",
                    "stderr": "批量批准要 confirm：它会逐条真抓，与「全部通过」是同一档"
                              "（页面上是弹层确认）"}
        # `--ids` 收一个**每行一个**申请号的文件；上限 1000 由命令自己判。
        import tempfile

        handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                             encoding="utf-8")
        try:
            handle.write("\n".join(chosen) + "\n")
            handle.close()
            code, out, err = run(["mm-request", "--approve", "--ids", handle.name,
                                  "--json", *base])
        finally:
            try:
                Path(handle.name).unlink()
            except OSError:
                pass
        return {"action": action, "code": code, "stdout": out, "stderr": err}

    # 批量驳回：命令面没有 `--ids`，逐条 `--reject`；**一条失败不吞**，逐条进汇总。
    results = []
    worst = 0
    for item in chosen:
        code, out, err = run(["mm-request", "--reject", item, "--note",
                              note.strip(), "--json", *base])
        results.append({"id": item, "code": code, "stdout": out,
                        "stderr": err})
        if code != 0:
            worst = code
    return {"action": action, "code": worst, "stdout": "", "stderr": "",
            "results": results}


def _admin_delete_action(app_base: list[str], base: list[str], action: str, payload: dict) -> dict:
    """删账号 / 删区：admin 门 + `confirm` + 服务端自查名字的 `confirm_name`。"""
    # **admin 门**：`/api/admin/action` 这一层没有 HTTP 会话——身份由命令自己判。
    # `mm-account --list --json` **只对 admin 开放**（与 `_identity_views` 判 admin 的
    # 是同一条判据）⇒ 它退 0 才是 admin。删账号 / 删区都在门内，**页面不判 admin**。
    # `fresh=True`：这个名字要拿去跟用户刚敲的那一遍逐字比，不能用 10 分钟前的缓存。
    admin_code, admin_out, admin_err = run(
        ["mm-account", "--list", "--json", *app_base], fresh=True)
    if admin_code != 0:
        return {"action": action, "code": admin_code, "stdout": admin_out,
                "stderr": admin_err or "管理面动作需要 admin"}
    # 1. `confirm`：与 rebuild / compact 同一档（缺了不执行）
    if not payload.get("confirm"):
        return {"action": action, "code": 3, "stdout": "",
                "stderr": "这是**不可逆动作**：请求里要带 confirm（页面上是「再点一次确认」）"}
    # 2. `confirm_name`：用户敲的那一遍。**服务端自己查名字**，不信前端。
    typed = str(payload.get("confirm_name") or "")
    if not typed.strip():
        return {"action": action, "code": 3, "stdout": "",
                "stderr": "缺 confirm_name：它是用户在输入框里敲的那个名字，"
                          "服务端要拿自己查到的名字跟它逐字比"}

    if action == "account-remove":
        wanted = str(payload.get("name") or "")
        if not wanted:
            raise ValueError("缺 `name`（账号名或 id）")
        actual = None
        for item in _list_items(admin_code, admin_out):
            if wanted in (str(item.get("name")), str(item.get("id"))):
                actual = str(item.get("name"))
                break
        if actual is None:
            return {"action": action, "code": 3, "stdout": "",
                    "stderr": f"账号名单里没有 {wanted!r}（mm-account --list --json "
                              "的 items）"}
        if typed != actual:
            return {"action": action, "code": 3, "stdout": "",
                    "stderr": f"confirm_name 与实际名字不一致：你写的是 {typed!r}，"
                              f"服务端查到的是 {actual!r}"}
        code, out, err = run(["mm-account", "--remove", wanted, *app_base])
        return {"action": action, "code": code, "stdout": out, "stderr": err}

    ws_id = str(payload.get("ws_id") or "")
    if not ws_id:
        raise ValueError("缺 `ws_id`（要删的区）")
    ws_code, ws_out, ws_err = run(
        ["mm-workspace", "--list", "--json", *base], fresh=True)
    if ws_code != 0:
        return {"action": action, "code": ws_code, "stdout": ws_out, "stderr": ws_err}
    actual = None
    for item in _list_items(ws_code, ws_out):
        if str(item.get("ws_id")) == ws_id:
            actual = str(item.get("name"))
            break
    if actual is None:
        return {"action": action, "code": 3, "stdout": "",
                "stderr": f"区清单里没有 {ws_id!r}（mm-workspace --list --json 看不到它）"}
    if typed != actual:
        return {"action": action, "code": 3, "stdout": "",
                "stderr": f"confirm_name 与实际区名不一致：你写的是 {typed!r}，"
                          f"服务端查到的是 {actual!r}"}
    code, out, err = run(["mm-workspace", "--delete", ws_id, *base])
    return {"action": action, "code": code, "stdout": out, "stderr": err}


def _admin_account_action(app_base: list[str], action: str, payload: dict) -> dict:
    """账号启用 / 停用 / 改口令（改口令在页面里不做）。"""
    name = str(payload.get("name") or "")
    if not name:
        raise ValueError("缺 `name`（账号名或 id）")
    if action == "account-passwd":
        password = str(payload.get("password") or "")
        if not password:
            raise ValueError("缺 `password`（新口令）")
        argv = ["mm-account", "--passwd", name, *app_base]
        # **口令不经命令行**：`mm-account --passwd` 从标准输入读；这里用环境变量
        # 那条口子会把口令留在进程环境里——所以这一项**不做**，交给命令行交互。
        raise ValueError(
            "改口令不在页面里做：`mm-account --passwd` 是**交互式**读口令的，"
            "页面替它填会把口令留在进程环境/日志里——请到命令行里改")
    flag = "--enable" if action == "account-enable" else "--disable"
    code, out, err = run(["mm-account", flag, name, *app_base])
    return {"action": action, "code": code, "stdout": out, "stderr": err}


def _admin_write_action(config: Config, base: list[str], action: str, payload: dict) -> dict:
    """改盘四样（snapshot / restore / rebuild / compact）：缺 `confirm` 不执行。"""
    if not payload.get("confirm"):
        # `--dry-run` **不豁免**：它不写盘，但它会说清"会发生什么"——那也是信息，
        # 泄露出去的后果和真做一次差不多（改盘四样都按这一档）。
        return {"action": action, "code": 3,
                "stdout": "",
                "stderr": "这是**改盘动作**：请求里要带 confirm（页面上是弹层确认）。"
                          "`--dry-run` 也一样要过这道门：它不写盘，但会透露"
                          "\u201c会发生什么\u201d"}
    if action == "snapshot":
        target = str(payload.get("target") or "")
        if not target:
            raise ValueError("缺 `target`（快照目录）")
        # **B-1 的假按钮**：这里以前丢掉了 `--out`，于是"拍快照"永远 code 3。
        argv = ["mm-snapshot", "--out", target, "--store", config.store]
        if config.app_db:
            argv += ["--app-db", config.app_db]
        code, out, err = run(argv)
    elif action == "restore":
        # `mm-restore` 的真实形状：`--store D --from DIR --to DIR [--force]
        # [--no-rebuild] [--json] [--dry-run]`。上一版把源目录**当成位置参数**传
        # （`mm-restore <source> --store …`），argparse 直接判"缺 --from/--to"——
        # 也就是说这个按钮一直是坏的。现在按真实参数拼。
        source = str(payload.get("source") or "")
        dest = str(payload.get("dest") or "")
        if not source:
            raise ValueError("缺 `source`（快照目录，`mm-restore --from`）")
        if not dest:
            raise ValueError("缺 `dest`（恢复到哪个目录，`mm-restore --to`）")
        if Path(source).resolve() == Path(dest).resolve():
            raise ValueError("`--from` 与 `--to` 是同一个目录："
                             "把快照恢复回它自己会把 SNAPSHOT.json 删掉，"
                             "那一份快照就再也不能当快照用了")
        argv = ["mm-restore", *base, "--from", source, "--to", dest, "--json"]
        if payload.get("force"):
            argv.append("--force")
        if payload.get("no_rebuild"):
            argv.append("--no-rebuild")
        if payload.get("dry_run"):
            argv.append("--dry-run")
        code, out, err = run(argv)
    elif action == "rebuild":
        code, out, err = run(["mm-rebuild", *base])
    else:
        code, out, err = run(["mm-compact", *base])
    return {"action": action, "code": code, "stdout": out, "stderr": err}


def _identity_views(config: Config) -> dict:
    """当前身份（`/api/whoami`）：**从读命令算**，不读 session 文件。

    * 会话存在与否：`mm-quota --json` 是任何登录用户都能跑的读命令；它退 3
      且消息里有"还没有登录" ⇒ 游客。
    * 账号名：同一条命令的 `rows[0].who`（配额表按"谁"记账，那个 who 就是账号名）。
    * 是不是 admin：`mm-account --list --json` 通得过就是（它只对 admin 开放）。
    """
    quota_code, quota, quota_text = _cli_json(["mm-quota", "--json",
                                               "--app-db", config.app_db]
                                              if config.app_db else
                                              ["mm-quota", "--json"])
    if quota_code != 0:
        return {"authenticated": False, "name": None, "admin": False,
                "anonymous": "登录" in quota_text or "session" in quota_text,
                "reason": None}
    # 账号名：`rows[]` 是**记过账的行**（今天还没用过配额时是空的），
    # `targets[]` 是**这个主体本身**（`mode: self` 时总有一行）——两处都看。
    rows = (quota or {}).get("rows") or []
    targets = (quota or {}).get("targets") or []
    name = (rows[0].get("who") if rows else
            (targets[0].get("who") if targets else None))
    account_code, _doc, _text = _cli_json(
        ["mm-account", "--list", "--json"]
        + (["--app-db", config.app_db] if config.app_db else []))
    return {"authenticated": True, "name": name, "admin": account_code == 0,
            "anonymous": False, "reason": None}


def _cli_json(argv: list[str]) -> tuple[int, dict | None, str]:
    """跑一条命令并解析 JSON（`views._json_of` 的薄封装，共用同一个 `run`）。"""
    code, out, err = run(argv)
    document = None
    if out.strip().startswith("{"):
        try:
            document = json.loads(out)
        except ValueError:
            document = None
    return code, document, (err.strip() or out.strip())


def _login(config: Config, payload: dict) -> dict:
    """`POST /api/login`：调 `mm-login`。

    **口令只走 POST body**，进 argv 是 CLI 的唯一口子（它支持 `--password`），但
    这条调用被 `_is_sensitive` 挡住、**永远不进缓存**；口令也不会出现在返回给
    页面的任何字段里（只回 `code` 与 CLI 的 stderr/stdout 原文）。
    """
    name = str(payload.get("name") or "").strip()
    password = str(payload.get("password") or "")
    if not name or not password:
        # 这句是**给用户看的**：只说"该填什么"。口令走 POST body 是这一层与 CLI 的
        # 实现约定（见上面的 docstring），写进用户提示只是把内部结构念给他听。
        return {"ok": False, "code": 3, "message": "账号与口令都要填。"}
    argv = ["mm-login", name, "--password", password]
    if config.app_db:
        argv += ["--app-db", config.app_db]
    if config.store:
        argv += ["--store", config.store]
    code, out, err = run(argv)
    # 身份变了：缓存里的读数按"上一个身份"算的，一律作废
    _clear_cache()
    return {"ok": code == 0, "code": code,
            "message": (err.strip() or out.strip())}


def _logout(config: Config) -> dict:
    argv = ["mm-logout"]
    if config.app_db:
        argv += ["--app-db", config.app_db]
    code, out, err = run(argv)
    _clear_cache()
    return {"ok": code == 0, "code": code, "message": (err.strip() or out.strip())}


def _export(config: Config, payload: dict) -> dict:
    """`POST /api/export`：研究台**唯一的写动作** —— 把一次取数交付成三件套。

    它不自己算一行数据：全部落在 `exporting.export()` 里，而那一层只拼 argv 调
    `cli.main`。所以登录门、配额、`--max-bytes`、`--columns` 的校验、manifest 的
    sha256 都是**命令面那一份**，这里不复制。

    写哪儿：`<store 的父目录>/exports/`（见 `exporting.default_dir`）——
    **不写库、不写 app.db、不写仓库里的任何文件**。这是"开写端点"时能接受的最小面。

    三种失败都原样交回去（rc + CLI 的人话），不许兜成成功：
    没给来源 / 拿不到库路径 / `mm-export` 自己退非 0。
    """
    from sentidb.ui import exporting

    kinds = payload.get("kinds") or []
    ids = payload.get("ids") or []
    if isinstance(kinds, str):
        kinds = [kinds]
    if isinstance(ids, str):
        ids = [ids]
    result = exporting.export(
        run, config.base,
        kinds=[str(one) for one in kinds if str(one).strip()] or None,
        where=(str(payload.get("where")).strip() if payload.get("where") else None),
        limit=(int(payload["limit"]) if str(payload.get("limit") or "").strip().isdigit()
               else None),
        ids=[str(one) for one in ids if str(one).strip()] or None,
        workspace=(str(payload.get("workspace")) if payload.get("workspace") else None),
        bundle=str(payload.get("bundle") or "full"),
        fmt=str(payload.get("format") or "csv"),
        out_dir=(str(payload.get("out")) if payload.get("out") else None),
        force=payload.get("force", True) is not False,
    )
    return result


def _views_content(config: Config, query: dict) -> dict:
    kind = (query.get("kind") or [""])[0]
    src_id = (query.get("src_id") or [""])[0]
    if not kind or not src_id:
        return {"screen": "content", "error": "URL 里要有 kind 与 src_id：`#/content/<kind>/<src_id>`"}
    return views.content(_request_run(run), config.base, kind, src_id)


def _views_version(config: Config, query: dict) -> dict:
    """`GET /api/version?kind=…&src_id=…[&at=<seq>]`：抽屉里的「这一版是怎么来的」。

    与 `/api/content` 分开一条路由的理由：抽屉打开时先画头部、历史与正文，用户点
    历史里的某一版只该重画**这一节**（`at=<seq>`），不必把整颗抽屉重新读一遍
    （那会多跑 6 条命令）。

    `at` 缺省 = head。它要一个**版本 seq**；不是整数就当场退回 3 并说清（与
    `mm-version --at` 同一条判据），不把它原样塞进命令让 argparse 去猜。
    返回值全部来自 `views.version_of`（即 `mm-version --json` 的原话）。
    """
    kind = (query.get("kind") or [""])[0]
    src_id = (query.get("src_id") or [""])[0]
    if not kind or not src_id:
        return {"screen": "content-version", "command": "mm-version", "code": 3,
                "error": "URL 里要有 kind 与 src_id：`/api/version?kind=answer&src_id=1000`"}
    raw = (query.get("at") or [None])[0]
    moment = None
    if raw not in (None, ""):
        try:
            moment = int(raw)
        except (TypeError, ValueError):
            return {"screen": "content-version", "command": "mm-version", "code": 3,
                    "error": f"`at` 要一个版本 seq（整数），收到 {raw!r}",
                    "kind": kind, "src_id": src_id, "at": None}
    return views.version_of(_request_run(run), config.base, kind, src_id, moment)


def _views_person(config: Config, query: dict) -> dict:
    src_id = (query.get("src_id") or [""])[0]
    if not src_id:
        return {"screen": "person", "error": "URL 里要有人的主码：`#/person/<src_id>`"}
    # `?ws=`：这一页要投影进哪个区（页面地址上带着；没带 = 不知道落点）。
    ws = (query.get("ws") or [None])[0] or None
    return views.person(_request_run(run), config.base, src_id, ws=ws)


def _views_question(config: Config, query: dict) -> dict:
    src_id = (query.get("src_id") or [""])[0]
    if not src_id:
        return {"screen": "question", "error": "URL 里要有问题主码：`#/question/<src_id>`"}
    ws = (query.get("ws") or [None])[0] or None
    return views.question(_request_run(run), config.base, src_id, ws=ws)


def _views_workspace(config: Config, query: dict) -> dict:
    """`GET /api/workspace`：**五条条件各有各的参数**（不再只有 `--where` 一条路）。

    | 参数 | 落成的命令 |
    |---|---|
    | `kind=answer,article` | `mm-relational --kind answer article`（多类） |
    | `where=…` | `mm-relational --where …`（布尔谓词） |
    | `similar=…` | `mm-relational --statement 'FIND … SIMILAR "…" TOP n'` |
    | `seed=…&hops=3&dir=out` | `mm-graph --seed … --hops … --direction …` → `author_id in […]` |
    | `hybrid=1&follower=…&query=…&order=…` | `mm-hybrid --follower … --query … --order …` |
    | `cluster=1&similarity=0.75` | `mm-events --similarity …` |
    | `group=author&measure=avgVote` | `mm-agg --where … --by author_id --measure mean:voteup_count` |
    """
    ws_id = (query.get("ws_id") or [""])[0]
    if not ws_id:
        return {"screen": "workspace", "error": "URL 里要有区号：#/workspace/<ws_id>"}
    kind = (query.get("kind") or [None])[0]
    where = (query.get("where") or [None])[0]
    limit = (query.get("limit") or [str(DEFAULT_PAGE_LIMIT)])[0]
    try:
        parsed_limit = int(limit)
    except (TypeError, ValueError):
        parsed_limit = DEFAULT_PAGE_LIMIT

    def flag(name):
        """`?name=1` / `?name=on` / `?name=true` 都算真；缺省 = 假。"""
        value = (query.get(name) or [""])[0]
        return str(value).strip().lower() in ("1", "on", "true", "yes")

    hops_raw = (query.get("hops") or [None])[0]
    try:
        hops = None if hops_raw in (None, "", "0") else int(hops_raw)
    except (TypeError, ValueError):
        hops = None
    similarity_raw = (query.get("similarity") or [None])[0]
    try:
        similarity = None if similarity_raw in (None, "") else float(similarity_raw)
    except (TypeError, ValueError):
        similarity = None
    order = (query.get("order") or ["auto"])[0]
    if order not in ("auto", "graph_first", "relational_first", "vector_first"):
        order = "auto"
    measure = (query.get("measure") or ["count"])[0]
    # `only`：这次只算哪几块（`rows,graph,facets,columns,questions,span,groups,clusters,shell`）。
    # 页面改一条条件时只发 `only=rows`，所以服务端只跑那一条命令——这是"加一个条件
    # 只多一条命令"的落点（不给 `only` = 整份载荷，首屏才这样）。
    only = (query.get("only") or [None])[0]
    select = (query.get("select") or [None])[0] or None
    k_raw = (query.get("k") or [None])[0]
    try:
        hybrid_k = None if k_raw in (None, "") else int(k_raw)
    except (TypeError, ValueError):
        hybrid_k = None
    vote_raw = (query.get("voteup") or [None])[0]
    try:
        min_vote = None if vote_raw in (None, "") else int(vote_raw)
    except (TypeError, ValueError):
        min_vote = None
    net_hops_raw = (query.get("net_hops") or [None])[0]
    try:
        net_hops = None if net_hops_raw in (None, "") else int(net_hops_raw)
    except (TypeError, ValueError):
        net_hops = None
    # 语义条件的阈值（稿子 `input[type=range]` 那一格）：**命令面没有阈值形态**，
    # 服务端把它落成"TOP 200 窗口内按 `score` 筛"（见 `views.workspace` 的说明）。
    simthr_raw = (query.get("simthr") or [None])[0]
    try:
        sim_threshold = None if simthr_raw in (None, "") else float(simthr_raw)
    except (TypeError, ValueError):
        sim_threshold = None

    return views.workspace(
        _request_run(run), config.base, ws_id, kind=kind, where=where, limit=parsed_limit,
        similar=(query.get("similar") or [None])[0],
        statement=(query.get("statement") or [None])[0],
        hops=hops,
        seed=(query.get("seed") or [None])[0],
        direction=(query.get("dir") or ["out"])[0] or "out",
        hybrid=flag("hybrid"),
        order=order,
        query=(query.get("query") or [None])[0],
        follower=(query.get("follower") or [None])[0],
        hybrid_k=hybrid_k,
        min_vote=min_vote,
        similarity=similarity,
        cluster=flag("cluster"),
        group=(query.get("group") or [None])[0],
        measure=measure,
        only=only,
        select=select,
        # 结果表右上那三个 `.sk`（`created_at` / `+voteup_count` / `+at_seq`）
        sort=(query.get("sort") or [None])[0],
        # 分布视图的簇图（`mm-vector --project 2`）：只在切到「分布」时才要
        project=flag("project"),
        # 「加东西 · 搜索」：`search=` 是那一段正文关键词，`search_kind` 是勾的类，
        # `search_from` / `search_to` 是年份窗口（epoch 秒，缺省不限）。
        search=(query.get("search") or [None])[0],
        search_kind=(query.get("search_kind") or [None])[0],
        search_from=(query.get("search_from") or [None])[0],
        search_to=(query.get("search_to") or [None])[0],
        # 「语义 / 字面」两档（稿子 `smode`）：字面走 `--where contains`，语义走
        # `--statement 'FIND … SIMILAR "…"'`。两条是**不同的命令形态**，不是同一个开关。
        search_mode=(query.get("search_mode") or [None])[0],
        # 分面搜索：**"去掉自己那一维"的谓词**（稿子 `filtered(skip)`）。
        # 只有页面知道哪一段是它自己拼的（`composedWhere('year')` 与 `composedWhere()` 的差），
        # 所以两条都由页面给；缺省时服务端退到完整谓词（= 不跳过，计数会偏小）。
        facet_where_year=(query.get("facet_where_year") or [None])[0],
        facet_where_author=(query.get("facet_where_author") or [None])[0],
        # 关系视图的真图：起点（`url_token` 或主码）+ 跳数
        net_seed=(query.get("net_seed") or [None])[0],
        net_hops=net_hops,
        # 语义条件的阈值（拖滑块时真发下去：`simthr=0.55`）
        sim_threshold=sim_threshold,
        # 抽屉那一格：`row=<kind>/<src_id>`（只在点开一行时请求，见 `views.workspace`）
        row=(query.get("row") or [None])[0],
    )


#: 区屏允许的**显式**动作（都走真命令；页面加载**不会**触发它们）。
#: `create` 是唯一**不收 `ws_id`** 的一个：区这时还不存在，输入是名字
#: （`mm-workspace --create NAME`）——所以它在 `ws_id` 那道校验**之前**分出去。
WORKSPACE_ACTIONS = ("add", "remove", "check-update", "precheck", "create")


def _workspace_action(config: Config, payload: dict) -> dict:
    """执行一次区上的显式动作，把 (code, stdout, stderr) 原样交回。

    **不做第二个实现**：加/移走 mm-ws-add / mm-ws-remove 的批量形态（--ids 文件），
    "检查更新"走 mm-workspace --update --dry-run（**只有它**能给出观测时间），
    建区走 mm-workspace --create（**只有它**能给出新区的 ws_id）。
    """
    action = str(payload.get("action") or "")
    ws_id = str(payload.get("ws_id") or "")
    if action not in WORKSPACE_ACTIONS:
        raise ValueError(f"不认识的动作：{action!r}（只有 {' / '.join(WORKSPACE_ACTIONS)}）")
    base = config.base

    # **建区是一条真写 app.db 的命令**（`mm-workspace --create`：加 1 条区行），
    # 与「移出」同一档：请求里必须带 `confirm: true`，缺了退 3、一行都不写。
    # 名字由命令自己校验（空名字 / 超上限 20 个区都由它退 3 并说原因），这里不复制那套规则。
    # `--create` **不自动切过去**（命令契约）：回执里的 ws_id 只给页面显示"建哪一个"，
    # 切区仍然是另一次 `--select`。
    if action == "create":
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("缺 name（要建的那个区的名字；`mm-workspace --create NAME`）")
        if not payload.get("confirm"):
            return {"action": action, "code": 3, "stdout": "",
                    "stderr": "建区要 confirm：它会往 app.db 写一行区（`mm-workspace --create`）。"
                              "页面上是确认框里那一下「新建」"}
        code, out, err = run(["mm-workspace", "--create", name, "--json", *base])
        created = ""
        try:
            created = str(json.loads(out).get("ws_id") or "")
        except (TypeError, ValueError, AttributeError):
            created = ""        # 失败时 stdout 不是 JSON：就不给 id，不猜一个
        return {"action": action, "code": code, "stdout": out, "stderr": err,
                "name": name, "ws_id": created}

    if not ws_id:
        raise ValueError("缺 ws_id")

    if action == "check-update":
        code, out, err = run(["mm-workspace", "--update", ws_id, "--dry-run", "--json",
                              *base])
        return {"action": action, "code": code, "stdout": out, "stderr": err}

    # **移出是一条真删成员行的命令**（`mm-ws-remove`），所以与「重建索引 / 压缩 / 删账号」
    # 同一档：请求里必须带 `confirm: true`（页面上是"再点一次确认"）。缺了直接退 3，
    # 不执行——前端那道闸是给人看的，这一道才是能拦住误触的。
    # 移出是**可逆**的（`mm-ws-add` 加得回来），所以只要求一次 `confirm`，
    # 不像删账号 / 删区那样再要 `confirm_name`。
    if action == "remove" and not payload.get("confirm"):
        return {"action": action, "code": 3, "stdout": "",
                "stderr": "移出要 confirm：它会真删成员行（`mm-ws-remove`）。"
                          "页面上是「再点一次确认：从区里移出 N 条」那一下"}

    entries = payload.get("entries") or []
    if not isinstance(entries, list) or not entries:
        raise ValueError("entries 要一批 kind src_id（列表），空清单不是一次动作")
    # **同一个上限**：批量上限只有 `cli.BULK_MAX` 一处定义（`mm-ws-add --help` 印的也是它）。
    if len(entries) > cli.BULK_MAX:
        raise ValueError(f"一次最多 {cli.BULK_MAX} 条（与命令行同一个上限）")
    import tempfile
    from pathlib import Path

    # **预检 = `mm-status --ids`，只读**（「加东西 · CSV」那一格用它逐行告诉用户
    # "这一条在库 / 已删 / 不在库"，先看清楚再决定要不要 `mm-ws-add`）。
    # 与 `add` 走**同一个 `--ids` 文件形状**：预检通过的那一份清单，加的时候原样交给
    # `mm-ws-add --ids`——所以"这一层不写盘"那句是错的，这里也不写库。
    if action == "precheck":
        if len(entries) > cli.BULK_MAX:
            raise ValueError(f"一次最多 {cli.BULK_MAX} 条（与命令行同一个上限）")
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "ids.txt"
            target.write_text(chr(10).join(str(entry) for entry in entries) + chr(10),
                              encoding="utf-8")
            code, out, err = run(["mm-status", "--ids", str(target), "--json", *base])
        return {"action": action, "code": code, "stdout": out, "stderr": err}

    command = "mm-ws-add" if action == "add" else "mm-ws-remove"
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "ids.txt"
        body = chr(10).join(str(entry) for entry in entries) + chr(10)
        target.write_text(body, encoding="utf-8")
        code, out, err = run([command, "--workspace", ws_id, "--ids", str(target),
                              "--json", *base])
    return {"action": action, "code": code, "stdout": out, "stderr": err}


def _views_mainlib(config: Config, query: dict) -> dict:
    """`GET /api/mainlib`：**一屏一次请求**（条件全部摊成参数，见 `views.mainlib` 的
    docstring）。

    参数与命令面的对应（每一个都真的落到某条 `mm-*`，不是前端自己算的）：

    | 参数 | 落成的命令 |
    |---|---|
    | `kinds=answer,article` | `mm-relational --kind answer article`（与 `--kind` 同义） |
    | `where=…` | `mm-relational --where …`（布尔谓词；面板上那些字段条件编出来的） |
    | `since/until=YYYY-MM-DD` | `mm-relational --since/--until`（Asia/Shanghai 自然日） |
    | `authors=<32位主码,…>` | `author_id in [...]`（作者分面 / 作者选择器） |
    | `defects=novector,dangling` | `mm-relational --defect no_vector --defect dangling` |
    | `similar=…&threshold=0.75` | `mm-relational --statement 'FIND … SIMILAR "…" TOP n'` |
    | `rel=<seed>:<hops>:<out\\|in\\|both>` | `mm-graph --seed … --hops … --direction …` → 作者集合 |
    | `user=<字段>:<op>:<值[:值]>` | `mm-relational --kind user --where …` → 作者集合 |
    | `compute=none\\|group\\|month\\|cluster` | `mm-agg --by @month/author_id/…`、`mm-events` |
    | `random=1` | `mm-relational --random N` |
    """
    def one(name: str) -> str | None:
        return (query.get(name) or [None])[0] or None

    def many(name: str) -> list[str]:
        raw = one(name)
        return [piece.strip() for piece in (raw or "").split(",") if piece.strip()]

    # `row=<kind>/<src_id>`：抽屉里「版本」那一格（`mm-history` 的版本序列）。
    # 只在点开一行时请求，不在首屏替 50 行各跑一次。
    row = one("row")
    if row:
        kind, _, src_id = str(row).partition("/")
        return views.mainlib_history(_request_run(run), config.base, kind, src_id)

    limit = one("limit") or str(DEFAULT_PAGE_LIMIT)
    try:
        parsed_limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        parsed_limit = DEFAULT_PAGE_LIMIT
    offset_raw = one("offset") or "0"
    try:
        parsed_offset = max(0, int(offset_raw))
    except (TypeError, ValueError):
        parsed_offset = 0
    threshold_raw = one("threshold")
    try:
        threshold = None if threshold_raw in (None, "") else float(threshold_raw)
    except (TypeError, ValueError):
        threshold = None
    # `user=` 的条件写成 `字段:op:值[:值]`（一到两条就够，人群那一档只有四种）。
    user_conditions = []
    for piece in many("user"):
        parts = piece.split(":")
        if len(parts) < 2:
            continue
        field, op = parts[0], parts[1]
        values = parts[2:]
        user_conditions.append({"t": "field", "field": field, "op": op,
                                "v": values[0] if values else "",
                                "a": values[0] if values else "",
                                "b": values[1] if len(values) > 1 else ""})
    compute = one("compute") or "none"
    if compute not in ("none", "group", "month", "cluster"):
        compute = "none"
    return views.mainlib(
        _request_run(run), config.base,
        kinds=many("kinds"),
        where=one("where"),
        since=one("since"), until=one("until"),
        authors=many("authors"), defects=many("defects"),
        similar=one("similar"), threshold=threshold,
        rel=one("rel"), user_conditions=user_conditions,
        compute=compute, group_by=one("by") or "author",
        measure=one("measure") or "count",
        random=(one("random") in ("1", "on", "true", "yes")),
        limit=parsed_limit, offset=parsed_offset,
        facets=(one("facets") not in ("0", "off", "false")),
        semhits=(one("semhits") in ("1", "on", "true", "yes")),
        kind=one("kind"), select=one("select"), view=one("view"))


def make_handler(config: Config):
    class Handler(BaseHTTPRequestHandler):
        server_version = "sentidb-ui/0.1"

        def do_GET(self) -> None:                      # noqa: N802 - http.server 的约定
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/landing":
                self._json(_views_landing(config))
                return
            if path == "/api/mainlib":
                self._json(_views_mainlib(config, parse_qs(parsed.query)))
                return
            if path == "/api/workspace":
                self._json(_views_workspace(config, parse_qs(parsed.query)))
                return
            if path == "/api/whoami":
                self._json(_identity_views(config))
                return
            if path == "/api/admin":
                self._json(_views_admin(config, parse_qs(parsed.query)))
                return
            if path == "/api/content":
                self._json(_views_content(config, parse_qs(parsed.query)))
                return
            if path == "/api/version":
                self._json(_views_version(config, parse_qs(parsed.query)))
                return
            if path == "/api/person":
                self._json(_views_person(config, parse_qs(parsed.query)))
                return
            if path == "/api/question":
                self._json(_views_question(config, parse_qs(parsed.query)))
                return
            if path in ("/", "/index.html", "/mainlib", "/workspace", "/admin"):
                self._static("index.html")
                return
            if path.startswith("/static/"):
                self._static(path[len("/static/"):])
                return
            self.send_error(404, "not found")

        def do_POST(self) -> None:                     # noqa: N802 - http.server 的约定
            parsed = urlparse(self.path)
            if parsed.path not in ("/api/workspace/action", "/api/admin/action",
                                   "/api/login", "/api/logout", "/api/export"):
                self.send_error(404, "not found")
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except ValueError:
                self.send_error(400, "body 不是 JSON")
                return
            try:
                if parsed.path == "/api/login":
                    self._json(_login(config, payload))
                    return
                if parsed.path == "/api/logout":
                    self._json(_logout(config))
                    return
                if parsed.path == "/api/export":
                    self._json(_export(config, payload))
                    return
                if parsed.path == "/api/admin/action":
                    # 结果框要显示"你刚点的那一下跑了哪条命令"：**服务端回显，前端不拼**
                    # （docs/21 §8.1-4）。在这里统一收口，就不用改 `_admin_action` 的
                    # 十几个 return（改那个等于把同一件事在 15 处各写一遍）。
                    _reset_commands()
                    outcome = _admin_action(config, payload)
                    if isinstance(outcome, dict):
                        outcome = dict(outcome, commands=_commands_of())
                    self._json(outcome)
                else:
                    # 与上面 admin 那条同一个理由：结果框要显示"跑了哪条命令"，
                    # 服务端回显，前端不拼（建区的回显才看得出名字被怎么转义）。
                    _reset_commands()
                    outcome = _workspace_action(config, payload)
                    if isinstance(outcome, dict):
                        outcome = dict(outcome, commands=_commands_of())
                    self._json(outcome)
            except ValueError as exc:
                self._json({"error": str(exc), "code": 3})

        def _json(self, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", _MIME[".json"])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _static(self, name: str) -> None:
            root = STATIC_DIR.resolve()
            target = (root / name).resolve()
            # 必须按路径分量判包含：`static-private/` 的字符串也以 `static` 开头。
            if not target.is_relative_to(root) or not target.is_file():
                self.send_error(404, "not found")
                return
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type",
                             _MIME.get(target.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:   # noqa: A002
            # 默认实现每个请求打一行 stderr；命令行窗口里那是一片噪声。
            return

    return Handler


def serve(store: str, app_db: str | None, *, port: int = 8080,
          host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """建好（**不启动**）一个服务器——启动留在 `mm-ui` 里做，方便测试拿到端口。"""
    config = Config(store, app_db)
    return ThreadingHTTPServer((host, int(port)), make_handler(config))
