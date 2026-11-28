"""`mm-repro`：把「这个数是在哪儿算的」写成一句别人能核对的话。spec: `06-repro.md`

## 它把哪个能力接出来

`state_tag` / `content_digest`（`sentidb/state_digest.py`，D-94）回答的是「**这批字节**是
不是同一批」；它们回答不了「**这份结果**是不是同一条」。本模块就做这一件事：

```
--stamp FILE   给一份产出物（结果文件）写一份档案：<FILE>.manifest.json
--check FILE   拿一份档案回来核对：状态 → 方法 → 结果，三档结论
```

产出物是 `FILE` 本身（CSV / TSV / JSONL / JSON），档案住在它**旁边**、名字由它派生。
为什么档案必须跟着**交付物**走、而不是写进 `app.db`：写进库里的日志活在出题人的机器上，
收件人没有它（06 的 E3：交付 = 换目录 = 换 `store_id`，收件人第一步就打不开）。所以本命令
**一个字节都不写 `app.db`**——D-59 ⑧ 的「读命令不写审计」不需要反转，我们要写的东西
本来就不在库里（06 的 4.4 纪律 1）。

## 三档退出码（一个布尔不够）

| 结论 | 码 | 条件 |
|---|---|---|
| **相同** | 0 | 状态、方法、结果**三样都可比且都比中** |
| **不同** | 1 | **有可比项**，且不一致；报**状态 → 方法 → 结果**里的**第一处** |
| **不可比** | 3 | 缺读数（老库没记模型、档案没有 `state_digest`、打印精度对不上…） |

**顺序不能反**：状态不同时结果必然也不同，先报结果会把人引到「重算一遍」而不是
「你拿错了库」。所以一旦某一级出现不同，下面两级记成「未比」，不参与结论。

**「没证据」不许退 0**：缺一格就是 3。这是本仓反复栽过的那个坑（`VerifyReport` 把
`ok` 与 `fully_verified` 分开说，就是同一个教训）。

5 = **档案格式不认识**（不是 JSON / 顶层键缺 / `schema` 版本不认识），4 = 库坏了
（由 `_open_mm_store` 与 `main()` 给出），1 也兜「产出物不存在」这类数据状态。

## 判定不比 `store_id`、不比路径（C7）

交付 = 换目录 = 换 `store_id`（E1）。让它参与判定，每一次交付都会被判「不同」。
两者只进说明段：`store_id` 写进档案（并写清 `store_id_basis`），路径只打在核对结果的
说明行里——**不进**判定，也不进档案（档案是要交付给别人的，路径对收件人没有意义）。

## 方法指纹里必须有的三样（4.2）

```
command / statement（空白折叠）/ argv（只放影响答案的参数）
embedding {recorded, model, dim, side, side_source, query_text, declared_side}
code      {version, commit, dirty}（读 git；拿不到就 null + 理由）
print     {score_digits}
```

三处判断：

1. **`print.score_digits` 是口径的一部分**：屏幕上打 4 位 ⇒ `0.47281` 与 `0.47284` 在
   产出物里是同一个数。`result.digest` 因此按**打印精度**算（B4 的显式取舍：跨 BLAS
   末几位本来就没有保证），档案里记着那个精度。
2. **`embedding.side` = 这份产出物**真的**用了哪一侧编码**。查询文本（语句里的
   `SIMILAR` 或 `argv` 里的 `similar` / `query` / `text`）必须走查询侧——`_query_vector`
   今天调的是 `embed_queries`（`embedding/base.py:30`）。这一格从**库的声明**读
   （`schema.json` 的 `embedding.query_side`），库没声明时**不许**猜：记 `null` 并把
   「用哪一侧没有读数」写成一条缺格 ⇒ 判 3。`--embedding-side` 可以显式覆盖，覆盖时
   抬头上**必须**看得见覆盖值与库声明（C6：覆盖不许静默）。
   `side_source` 说明这一格是从哪儿来的：`library` / `explicit` / `implementation`
   （后者只用于「这次方法根本没有编码文本」的 `side="none"`）。
3. **`code` 允许 `null`，但必须给理由**（`commit_absent_reason`）。`null` 与「没记」
   是两件事。`code` 在**同一进程内缓存**：跑着的代码不会因为别人提交而变，而
   `git rev-parse` 读到的是工作区**此刻**的状态——不缓存会让「先 stamp 再 check」在
   一个正被提交的仓库里偶发判「不同」。

## 档案里没有的东西

- 不进 `app.db`、不写审计、不取目录锁：`--check` 与 `--stamp` 都用
  `recover="report"` 打开库（与 `mm-verify` 同一档）。代价照实说：另一个进程正在写的
  时候，这一趟读到的是「已提交的那一版」——`commit.json` 是原子换的、段文件只追加，
  所以这就是一个合法状态，不是半份。
- 不做数字签名（B8）：抬头是**自述**，能被核对的是三个摘要，不是作者身份。

## 已知边界

老库（`schema.json` 的 `embedding` 只有类名）**补不出**模型身份：`create()` 是唯一合法
写入时机。所以老库上「编码了查询文本」的方法一律判 3；不用模型的方法（`mm-relational`
这类）不受影响——没有编码文本就没有「哪一侧」这个问题。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import sentidb
from sentidb import appdb, cli
from sentidb.state_digest import (CONTENT_DIGEST_ALGO, DIGEST_DIGITS, STATE_TAG_ALGO,
                                  STATE_TAG_CAVEAT, content_readout, state_tag)

#: 档案的格式版本。**不认识的版本退 5**（与 `UnsupportedFormat` 同一档）：
#: 把 2 号当 1 号读，读出来的是另一份数据的读数。
STUDY_SCHEMA = "sentidb.study/1"
#: 档案文件名 = 产出物文件名 + 这个后缀（C4：住产物旁边、同名）。
MANIFEST_SUFFIX = ".manifest.json"
#: 方法指纹的算法串（**随读数一起输出**：换了算法，旧档案该判「不可比」）。
METHOD_DIGEST_ALGO = "sha256/method/1"
#: 结果指纹的算法串。口径见模块文档第 1 条（按打印精度算）。
RESULT_DIGEST_ALGO = "sha256/rows/1"
#: 缺省打印精度：与 `cli.py` 里 `f"{score:.4f}"` 那两处同一个数（H6 的口径）。
DEFAULT_SCORE_DIGITS = 4
#: 缺省的"打分列"（用户可以用 `--score-column` 换）。
DEFAULT_SCORE_COLUMNS = ("score",)
#: 语句里出现这个词就说明这条方法**编码了查询文本**（于是"用哪一侧"要有个读数）。
_SIMILAR = re.compile(r"(?<![A-Za-z])SIMILAR(?![A-Za-z])", re.IGNORECASE)
#: `argv` 里这几格有值也算"编码了查询文本"（`mm-vector --similar` / `mm-hybrid --query`）。
_QUERY_TEXT_KEYS = ("similar", "query", "text")
#: `code` 的进程内缓存：见模块文档第 3 条（跑着的代码不会因为别人提交而变）。
_CODE_CACHE: dict | None = None


def register(sub) -> None:
    """把 `mm-repro` 注册进 `sub`（注册点见 `sentidb/mmcmd/__init__.py`）。"""
    parser = sub.add_parser(
        "mm-repro",
        help="可复现：给产出物写一份出处档案 / 拿档案回来核对（相同 0 · 不同 1 · 不可比 3）",
        description="**可复现**（只读库、只写产物旁边的档案）：\n"
                    "`--stamp FILE` 给一份产出物（CSV / TSV / JSONL / JSON）写\n"
                    "`<FILE>.manifest.json`：库身份 + 提交点 + `state_tag` +\n"
                    "`state_digest`（内容级，带算法与字节数）+ 模型身份六格 + 方法指纹\n"
                    "+ 结果指纹。\n"
                    "`--check FILE` 拿那份档案回来核对，**状态 → 方法 → 结果**依次比，\n"
                    "报**第一处不同**。\n\n"
                    "退出码：**相同 ⇒ 0**；**不同 ⇒ 1**；**不可比 ⇒ 3**（缺读数——老库\n"
                    "没记模型身份、档案没有 `state_digest`、打印精度对不上……「没证据」\n"
                    "不许退 0）；档案格式不认识 ⇒ 5；库坏了 ⇒ 4。\n\n"
                    "⚠️ `store_id` 与路径**不参与判定**（换目录 = 换身份，交付就会永远判\n"
                    "「不同」）：它们只进说明段。\n"
                    "⚠️ 档案住**产出物旁边**、不进 `app.db`：交付物跟着收件人走，库里的\n"
                    "日志不跟（不写审计，D-59 ⑧ 不被反转）。\n"
                    "⚠️ `--check` **只读**：`recover=\"report\"` 开库，孤儿尾巴不截、`LOCK`\n"
                    "不写——跑前后库目录逐文件字节相同。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--stamp", metavar="FILE", default=None,
                       help="给这份产出物写档案（档案写到 `<FILE>.manifest.json`；"
                            "已经存在 ⇒ 退 3，零字节不动）")
    modes.add_argument("--check", metavar="FILE", default=None,
                       help="拿 `<FILE>.manifest.json` 回来核对（只读；三档退出码）")
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="多模型库目录（必须是已经建好的库）")
    # ⚠️ `dest="method_command"` 不是风格：`command` 这个 dest 已经被**子命令名**占着
    # （`main()` 的鉴权门读 `args.command`），同名选项会把它覆盖成 `None`，于是所有
    # `mm-*` 的鉴权门当场 AttributeError。
    parser.add_argument("--command", dest="method_command", default=None, metavar="NAME",
                        help="产出它的命令（`mm-query` / `mm-hybrid` / `mm-relational` …）。"
                             "`--stamp` **必须**给：没有它，档案判不出「相同」，"
                             "等于写了一个以后补不上的默认值")
    parser.add_argument("--statement", default=None, metavar="TEXT",
                        help="那条查询语句的原文（空白折叠后进方法指纹；`mm-relational`"
                             "这类没有语句的方法可以不给）")
    parser.add_argument("--argv", action="append", default=[], metavar="K=V",
                        help="只放**影响答案**的参数，可重复：`--argv k=10`。**查询文本也走"
                             "这里**（`mm-query` 的 `SIMILAR` / `mm-vector --similar` ⇒ "
                             "`--argv similar=数据库`）——「用了哪一侧编码」就是从这一格判出来的。"
                             "值按 JSON 字面量归一（整数 / 小数 / true / false，其余原样）")
    parser.add_argument("--embedding-side", choices=("document", "query"), default=None,
                        help="显式声明这份产出物的查询文本走的是哪一侧（覆盖库的声明；\n"
                             "覆盖时抬头会印出覆盖值与库声明——不许静默）。缺省读库的\n"
                             "`schema.json` 的 `embedding.query_side`")
    parser.add_argument("--score-digits", type=int, default=DEFAULT_SCORE_DIGITS,
                        metavar="N",
                        help=f"结果指纹按几位小数算（缺省 {DEFAULT_SCORE_DIGITS}，与屏幕上"
                             f"打的那个精度一致；**它是口径的一部分**）")
    parser.add_argument("--score-column", action="append", default=None, metavar="NAME",
                        help="哪一列是分数（可重复；缺省 `score`）。分数按 `--score-digits`\n"
                             "归一后再进结果指纹——第 N+1 位不参与")
    parser.add_argument("--json", action="store_true",
                        help="**只**输出机器可读的 JSON（单行；`--stamp` 就是那份档案本身）")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    parser.set_defaults(handler=_cmd_mm_repro)


# ---------------------------------------------------------------- 小工具


def _short(hexadecimal: str) -> str:
    """完整 sha256 → 指纹（位数由 `state_digest.DIGEST_DIGITS` 决定，**只在这一处**印几位）。"""
    return hexadecimal[:DIGEST_DIGITS]


def _canonical(payload) -> bytes:
    """`sha256` 之前的那一份字节：键排序、无空格、UTF-8（与 `state_digest.py` 同一套）。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _digest_of(payload) -> str:
    return _short(hashlib.sha256(_canonical(payload)).hexdigest())


def _normalize_statement(statement) -> str | None:
    """语句原文的规范化：**只折叠空白**，不改大小写、不动引号（那是另一条语句了）。"""
    if statement is None:
        return None
    collapsed = " ".join(str(statement).split())
    return collapsed or None


def _coerce_argument(raw: str):
    """`--argv` 的值：只在**写法已经是最简**时转成数字/布尔，否则原样保留。

    `k=10` ⇒ `10`（与 06 §4.4 的例子一致）；`k=010` ⇒ 字面量 `"010"`——归一会把它
    变成一个**没写过的**数，而 `argv` 是"只放影响答案的参数"的那一份记录。
    """
    lowered = raw.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if re.fullmatch(r"-?(0|[1-9]\d*)", raw):
        return int(raw)
    if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+", raw):
        number = float(raw)
        if repr(number) == raw:
            return number
    return raw


def _parse_arguments(pairs) -> dict:
    out: dict = {}
    for pair in pairs:
        name, separator, raw = str(pair).partition("=")
        name = name.strip()
        if not separator or not name:
            raise cli.UsageError(
                f"`--argv` 要写成 `名字=值`，收到 {pair!r}——只放**影响答案**的参数"
                f"（例如 `--argv k=10`）")
        if name in out:
            raise cli.UsageError(
                f"`--argv {name}` 给了两次：一个参数只有一个值（多值写进 --statement，"
                f"或换一个参数名）")
        out[name] = _coerce_argument(raw.strip())
    return out


def _query_text(statement: str | None, argv: dict) -> bool:
    """这条方法**编码了查询文本**吗？——只有编码了文本，"用哪一侧"才是个问题。

    两个来源：语句里出现 `SIMILAR`，或 `--argv` 里有一个**非空字符串**的
    `similar` / `query` / `text`。`--argv query=false` 不算（那是一个关掉开关的写法，
    不是一段要编码的文本）。
    """
    if statement and _SIMILAR.search(statement):
        return True
    for key in _QUERY_TEXT_KEYS:
        value = argv.get(key)
        if isinstance(value, str) and value.strip():
            return True
    return False


# ---------------------------------------------------------------- 代码身份（哪一版算的）


def _code_identity() -> dict:
    """`{version, commit, dirty, commit_absent_reason}` —— 进程内缓存一份（见模块文档）。"""
    global _CODE_CACHE
    if _CODE_CACHE is None:
        _CODE_CACHE = _measure_code_identity()
    return dict(_CODE_CACHE)


def _measure_code_identity() -> dict:
    version = str(getattr(sentidb, "__version__", "") or "未记录")
    base = {"version": version, "commit": None, "dirty": None,
            "commit_absent_reason": None, "dirty_absent_reason": None}
    root = Path(__file__).resolve()
    while root != root.parent and not (root / ".git").exists():
        root = root.parent
    if not (root / ".git").exists():
        reason = ("工作区没有 .git：这一份是从归档 / 安装包跑的，没有提交号可记"
                  "（不是「没记」——是这个地方没有这个读数）")
        return {**base, "commit_absent_reason": reason, "dirty_absent_reason": reason}
    try:
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=15, check=False)
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain"],
            capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        reason = f"git 不可用（{type(exc).__name__}: {exc}）"
        return {**base, "commit_absent_reason": reason, "dirty_absent_reason": reason}
    if head.returncode != 0 or not head.stdout.strip():
        message = (head.stderr or head.stdout).strip().splitlines()
        reason = f"`git rev-parse HEAD` 失败：{message[-1] if message else head.returncode}"
        return {**base, "commit_absent_reason": reason, "dirty_absent_reason": reason}
    if status.returncode != 0:
        message = (status.stderr or status.stdout).strip().splitlines()
        reason = f"`git status --porcelain` 失败：{message[-1] if message else status.returncode}"
        return {**base, "commit": head.stdout.strip(), "commit_absent_reason": None,
                "dirty_absent_reason": reason}
    return {"version": version, "commit": head.stdout.strip(),
            "dirty": bool(status.stdout.strip()),
            "commit_absent_reason": None, "dirty_absent_reason": None}


def _code_text(code: dict) -> str:
    commit = code.get("commit")
    if commit:
        commit_text = f"提交 {commit[:12]}" + ("（工作区有未提交改动）"
                                             if code.get("dirty") else "（工作区干净）")
    else:
        commit_text = f"提交 未记录（{code.get('commit_absent_reason') or '没有理由'}）"
    return f"sentidb {code.get('version')} · {commit_text}"


# ---------------------------------------------------------------- 库身份（哪批字节）


def _state_readout(store) -> dict:
    """状态段：提交点 + 两级状态名 + 模型身份六格 + 每 kind 活行数。

    每个数都从引擎的只读口取（`commit_point` / `state_tag()` / `content_readout()` /
    `embedding_identity` / `live_rows`），**不在这里另算一份**：另算一份就是第二份真值。
    """
    point = store.commit_point
    readout = content_readout(store)
    head = int(point["head"])
    committed = store.committed_at(head)
    return {"store_id": appdb.store_id(store.path),
            "store_id_basis": ("sha256(store 绝对路径)[:12]：只说明是哪一份副本，"
                               "**不参与判定**（换目录即换身份，06 的 C7）"),
            "head": head,
            "next_seq": int(point["next_seq"]),
            "committed_at": None if committed is None else int(committed),
            "state_tag": state_tag(store),
            "state_tag_algo": STATE_TAG_ALGO,
            "state_digest": readout["state_digest"],
            "state_digest_algo": readout["algorithm"],
            "bytes_hashed": int(readout["bytes_hashed"]),
            "vector_dim": point["vector_dim"],
            "embedding": dict(store.embedding_identity),
            "kinds": {kind: int(store.live_rows(kind)) for kind in store.kinds()}}


def _embedding_facts(store, *, side_override: str | None, query_text: bool) -> dict:
    """方法段里的嵌入事实：库记录了什么 + 这一次**实际要走**哪一侧。

    **没有编码文本的方法，这一整段不携带库的模型身份**（`recorded/model/dim` 记 `None`）：
    方法指纹的口径是"只放**影响答案**的参数"（06 §4.4 对 `argv` 的同一句话）——一条
    `mm-relational` 的答案与这个库用的是 bge 还是 hash 无关，把模型名塞进它的方法指纹，
    只会让"换了个模型但没用到"变成"方法不同"。

    `side` 的三条来源（`side_source` 就是它）：

    * `implementation` —— 这次方法没有编码文本（`side="none"`）。没有编码就没有"哪一侧"。
    * `explicit` —— `--embedding-side` 显式覆盖（覆盖值与库声明都记下来）。
    * `library` —— 库的 `schema.json` 声明了 `embedding.query_side`。
    * 以上都不是 ⇒ `side=null` + `side_source="unrecorded"`：**不猜**。老库补不出这一格
      （`create()` 是唯一写入时机），而查询文本真的编码过——判 3 的那一格就是它。
    """
    identity = dict(store.embedding_identity)
    declared = identity.get("query_side")
    declared = declared if declared in ("document", "query") else None
    if not query_text:
        return {"recorded": None, "model": None, "dim": None,
                "side": "none", "side_source": "implementation",
                "query_text": False, "declared_side": None}
    if side_override is not None:
        side, source = side_override, "explicit"
    elif declared is not None:
        side, source = declared, "library"
    else:
        side, source = None, "unrecorded"
    return {"recorded": identity.get("name"),
            "model": identity.get("model"),
            "dim": identity.get("dim"),
            "side": side,
            "side_source": source,
            "query_text": True,
            "declared_side": declared}


def _method_payload(*, command, statement, argv, embedding, code, score_digits) -> dict:
    """方法指纹覆盖的**恰好**这几个键（04 §4.2）：不在这里的东西不参与"方法相同"。"""
    return {"command": command,
            "statement": statement,
            "argv": argv,
            "embedding": embedding,
            "code": code,
            "print": {"score_digits": int(score_digits)}}


def _method_of(command, statement, argv, embedding, code, score_digits) -> dict:
    payload = _method_payload(command=command, statement=statement, argv=argv,
                              embedding=embedding, code=code,
                              score_digits=score_digits)
    return {**payload, "method_digest": _digest_of(payload),
            "method_digest_algo": METHOD_DIGEST_ALGO}


# ---------------------------------------------------------------- 产出物（哪份结果）


def _score_columns(columns) -> tuple[str, ...]:
    seen = []
    for column in columns:
        name = str(column).strip()
        if name and name not in seen:
            seen.append(name)
    return tuple(seen)


def _as_float(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _format_cell(column, value, score_digits: int, score_columns) -> str:
    """一格 → 字符串。**打分列先按 `score_digits` 归一**（第 N+1 位不参与指纹）。"""
    if str(column).strip().lower() in score_columns:
        number = _as_float(value)
        if number is not None:
            return f"{number:.{score_digits}f}"
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _escape_cell(text: str) -> str:
    """把一格里可能切断行/列的字符转义掉——否则 `"a\\tb"` 与 `"a<TAB>b"` 会撞成同一行。"""
    return (text.replace("\\", "\\\\").replace("\t", "\\t")
                .replace("\r", "\\r").replace("\n", "\\n"))


def _read_delimited(path: Path, delimiter: str) -> tuple[list[str], list[list[str]]]:
    """CSV / TSV：表头前允许 `#` 注释行（C9 的导出抬头就长这样）。"""
    header: list[str] | None = None
    rows: list[list[str]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        for line_number, cells in enumerate(reader, 1):
            if not cells:
                continue
            if header is None:
                if cells[0].lstrip().startswith("#"):
                    continue
                header = [cell.strip() for cell in cells]
                if not any(header):
                    raise ValueError(f"{path} 的表头是空的（第 {line_number} 行）")
                continue
            if len(cells) != len(header):
                raise ValueError(
                    f"{path} 第 {line_number} 行有 {len(cells)} 格、表头有 {len(header)} 格"
                    f"——格数对不上的行没法进结果指纹（它可能是一行被折开的正文，"
                    f"D-84）")
            rows.append(cells)
    if header is None:
        raise ValueError(
            f"{path} 里没有表头：结果指纹要的是「列名 + 每一行的每一格」，"
            f"先写出表头（CSV）或改用 JSONL")
    return header, rows


def _rows_from_objects(objects: list[dict], path: Path) -> tuple[list[str], list[list]]:
    columns = list(objects[0])
    if not columns:
        raise ValueError(f"{path} 的第一条记录没有键：列名是结果身份的一部分")
    for index, item in enumerate(objects, 1):
        if set(item) != set(columns):
            raise ValueError(
                f"{path} 里第 {index} 条记录的键与第一条不同"
                f"（{sorted(item)} vs {sorted(columns)}）——结果指纹要的是一张整齐的表")
    return columns, [[item.get(name) for name in columns] for item in objects]


def _read_jsonl(path: Path) -> tuple[list[str], list[list]]:
    objects: list[dict] = []
    with open(path, "r", encoding="utf-8-sig") as handle:
        for line_number, line in enumerate(handle, 1):
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            try:
                item = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path} 第 {line_number} 行不是 JSON：{exc}") from None
            if not isinstance(item, dict):
                raise ValueError(
                    f"{path} 第 {line_number} 行是一个 {type(item).__name__}，不是对象"
                    f"——JSONL 的每一行应该是一条记录（键 = 列名）")
            objects.append(item)
    if not objects:
        raise ValueError(f"{path} 里一条记录都没有（JSONL 的每一行应该是一条记录）")
    return _rows_from_objects(objects, path)


def _read_json(path: Path) -> tuple[list[str], list[list]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} 不是 JSON：{exc}") from None
    if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
        rows = payload["rows"]
        columns = payload.get("columns")
    elif isinstance(payload, list):
        rows, columns = payload, None
    else:
        raise ValueError(
            f"{path} 的形状不认识：要么是 `{{\"columns\": […], \"rows\": […]}}`，"
            f"要么是一个数组")
    if not rows:
        raise ValueError(f"{path} 里 `rows` 是空的：没有结果就没有结果指纹")
    if all(isinstance(row, dict) for row in rows):
        return _rows_from_objects(rows, path)
    if not all(isinstance(row, list) for row in rows):
        raise ValueError(f"{path} 的 `rows` 里既有对象又有数组——只认一种")
    if not columns:
        raise ValueError(f"{path} 的每一行是数组，却没有 `columns`：列名是结果身份的一部分")
    columns = [str(name) for name in columns]
    for index, row in enumerate(rows, 1):
        if len(row) != len(columns):
            raise ValueError(
                f"{path} 第 {index} 行有 {len(row)} 格、`columns` 有 {len(columns)} 个")
    return columns, rows


def _read_artifact(path: Path) -> tuple[list[str], list[list]]:
    """产出物 → `(列名, 行)`。格式按后缀认：`.csv` / `.tsv` / `.jsonl` / `.json`。"""
    if not path.is_file():
        raise ValueError(
            f"产出物不存在：{path} —— 档案钉的是**已经写出来的那份结果**，"
            f"没有产出物就没有可钉的东西（先把结果落到文件，再 `--stamp` 它）")
    suffix = path.suffix.lower()
    if suffix in (".jsonl", ".ndjson"):
        return _read_jsonl(path)
    if suffix == ".json":
        return _read_json(path)
    return _read_delimited(path, "\t" if suffix == ".tsv" else ",")


def _result_readout(columns, rows, *, score_digits: int, score_columns) -> dict:
    """结果段：行数 + 列名 + 打印精度 + 指纹（+ 前几行样本，只给人看）。

    指纹口径：每一行的每一格转成字符串（打分列先按 `score_digits` 归一）、转义掉会
    切断行/列的字符，然后 `\\t` 连接、`\\n` 分行、UTF-8 ⇒ `sha256[:16]`。
    """
    normalized = {str(name).strip().lower() for name in score_columns}
    lines = []
    sample = []
    for row in rows:
        pairs = [(column, _format_cell(column, value, score_digits, normalized))
                 for column, value in zip(columns, row)]
        lines.append("\t".join(_escape_cell(text) for _, text in pairs))
        if len(sample) < 3:                     # 样本只给人看：**不转义**（正文原样）
            sample.append([text if len(text) <= 200 else text[:200] + "…"
                           for _, text in pairs])
    digest = _short(hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest())
    return {"n_rows": len(rows),
            "columns": list(columns),
            "score_digits": int(score_digits),
            "score_columns": list(score_columns),
            "digest": digest,
            "digest_algo": RESULT_DIGEST_ALGO,
            "sample": sample}


# ---------------------------------------------------------------- 抬头（C1）


def _side_text(embedding: dict) -> str:
    side = embedding.get("side")
    source = embedding.get("side_source")
    declared = embedding.get("declared_side")
    declared_text = declared if declared is not None else "未记录"
    if source == "implementation" and side == "none":
        return "查询侧 未用到（这次方法里没有查询文本）"
    if source == "explicit":
        return f"查询侧 {side}（本次显式覆盖；库声明的是 {declared_text}）"
    if source == "library":
        return f"查询侧 {side}（库声明的）"
    return ("查询侧 未记录（库没记 query_side，本次也没给 --embedding-side："
            "方法真的编码了查询文本，而用哪一侧没有读数）")


def _record_line(state: dict, embedding: dict) -> str:
    """C1 的第 4 行：**既有的 `# 库记录: embedding=` 前缀一个字不改**，后面追加两格。"""
    identity = state["embedding"]
    recorded = identity.get("name") or "未记录（老库）"
    model = identity.get("model")
    if model:
        recorded = f"{recorded}（{model}）"
    dim = identity.get("dim")
    if dim is None:
        dim = state.get("vector_dim")
    dim_text = f"{dim} 维" if isinstance(dim, int) else "维数未记录"
    return f"# 库记录: embedding={recorded} · {dim_text} · {_side_text(embedding)}"


def _print_stamp_header(state: dict, method: dict, result: dict, code: dict) -> None:
    print(f"# 库身份：store_id {state['store_id']}（按库的绝对路径算；换目录即换身份）")
    committed = state.get("committed_at")
    if committed is None:
        when = f"未记录（head {state['head']}：这个库还没有提交）"
    else:
        when = cli._fmt_time(committed)
    print(f"# 提交点：head {state['head']} · next_seq {state['next_seq']} · 入库时间 {when}")
    print(f"# 状态标记：state_tag {state['state_tag']}（{STATE_TAG_CAVEAT}）")
    print(_record_line(state, method["embedding"]))
    if method.get("method_digest"):
        print(f"# 方法指纹：method_digest {method['method_digest']}"
              f"（{method['method_digest_algo']}）")
    else:
        print(f"# 方法指纹：method_digest 未记录（{method.get('absent_reason') or '没有理由'}）")
    print(f"# 状态指纹：state_digest {state['state_digest']}"
          f"（{state['state_digest_algo']}，{state['bytes_hashed']:,} B）")
    print(f"# 结果指纹：result.digest {result['digest']}"
          f"（{result['n_rows']} 行，{result['digest_algo']}，"
          f"score_digits {result['score_digits']}）")
    print(f"# 代码：{_code_text(code)}")


# ---------------------------------------------------------------- 判定（三档）


_MISSING_REASONS = {
    "store.state_tag": (
        "档案里连提交点标记都没有：这一份说不出「哪批字节的提交点形状」"),
    "store.state_digest": (
        "档案里没有内容级指纹：`state_tag` 只够判「提交点形状」，"
        "判不了「内容是不是同一批字节」（要内容级就在同一个库上重新 --stamp 一次）"),
    "store.state_digest_algo": (
        "两边的内容级算法串不同：换了算法，旧档案要判「不可比」，不是「不同」"
        "（算法名随读数一起输出，就是为了这一格）"),
    "store.state_tag_algo": (
        "两边的提交点算法串不同：换了算法要判「不可比」，不是「不同」"),
    "method.method_digest": (
        "档案里没有方法指纹：这一份回答不了「用哪条方法算的」"),
    "method.method_digest_algo": (
        "两边的方法指纹算法串不同：换了算法要判「不可比」，不是「不同」"),
    "method.print.score_digits": (
        "档案里的打印精度与本次命令不一致：精度是方法口径的一部分，"
        "两种精度算出来的「同一个数」不是同一个数"),
    "method.embedding.model": (
        "模型身份未记录：库的 `schema.json` 没有 `model` 这一格，而老库补不出来"
        "（`create()` 是唯一合法写入时机，06 的 4.3）——这一份证明不了向量是谁算的"),
    "method.embedding.dim": (
        "模型维数未记录：同上，补不出来"),
    "method.embedding.side": (
        "查询侧未记录：库没记 `embedding.query_side`，本次也没给 `--embedding-side`，"
        "而这条方法真的编码了查询文本——用哪一侧没有读数（引擎侧写声明的落点见 06 §8）"),
    "result.digest": (
        "档案里没有结果指纹：这一份回答不了「结果是不是逐字相同」"),
    "result.digest_algo": (
        "两边的结果指纹算法串不同：换了算法要判「不可比」，不是「不同」"),
    "result.score_digits": (
        "档案里的打印精度与本次命令不一致：精度是结果口径的一部分"),
    "result.score_columns": (
        "两边的「哪一列是分数」不一致：归一分数的列不同，两个结果指纹不可比"),
}


def _missing(cell: str) -> dict:
    return {"cell": cell, "reason": _MISSING_REASONS.get(cell, "缺读数（没有更细的理由）")}


def _level(verdict: str, *, detail: list[str], missing=None, mismatch=None,
           archive=None, current=None) -> dict:
    return {"verdict": verdict, "detail": list(detail),
            "missing": list(missing or []), "mismatch": mismatch,
            "archive": archive, "current": current}


def _judge_state(archive: dict, current: dict) -> dict:
    """状态那一级：**内容级优先**；只有 tag 的档案判「不可比」，不判「相同」。"""
    detail: list[str] = []
    missing: list[dict] = []
    digest = archive.get("state_digest")
    digest_algo = archive.get("state_digest_algo")
    tag = archive.get("state_tag")
    tag_algo = archive.get("state_tag_algo")
    digest_comparable = bool(digest) and digest_algo == CONTENT_DIGEST_ALGO
    tag_comparable = bool(tag) and tag_algo == STATE_TAG_ALGO

    if not digest:
        missing.append(_missing("store.state_digest"))
    elif not digest_comparable:
        missing.append(_missing("store.state_digest_algo"))
        detail.append(f"档案 state_digest_algo={digest_algo!r}，本命令是 "
                      f"{CONTENT_DIGEST_ALGO!r}——算法名不同的两个数不可比")

    if digest_comparable:
        if digest != current["state_digest"]:
            detail.append(f"state_digest 档案里 {digest} / 这次 "
                          f"{current['state_digest']}（{CONTENT_DIGEST_ALGO}）")
            return _level("different", detail=detail, mismatch="state_digest",
                          archive={"state_digest": digest},
                          current={"state_digest": current["state_digest"]})
        detail.append(f"state_digest {digest}（{CONTENT_DIGEST_ALGO}，"
                      f"{current['bytes_hashed']:,} B：已提交字节逐字节相同）")
        # 内容级都相同了，再看提交点：`commit.json` 不在 lengths 里，两枚状态名是两件事。
        if tag_comparable and tag != current["state_tag"]:
            detail.append(f"state_tag 档案里 {tag} / 这次 {current['state_tag']}"
                          f"（内容同、提交点不同：`commit.json` 不在摘要的覆盖面里）")
            return _level("different", detail=detail, mismatch="state_tag",
                          archive={"state_tag": tag},
                          current={"state_tag": current["state_tag"]})
        return _level("same", detail=detail,
                      archive={"state_digest": digest},
                      current={"state_digest": current["state_digest"]})

    # 内容级拿不到：只剩提交点形状可比。**一样也只是"不可比"**（C5）。
    if tag_comparable:
        if tag != current["state_tag"]:
            detail.append(f"只到提交点形状：state_tag 档案里 {tag} / 这次 "
                          f"{current['state_tag']}")
            return _level("different", detail=detail, missing=missing,
                          mismatch="state_tag",
                          archive={"state_tag": tag},
                          current={"state_tag": current["state_tag"]})
        detail.append(f"state_tag 相同 {tag}（只到提交点形状，不证明内容）")
    elif tag:
        missing.append(_missing("store.state_tag_algo"))
        detail.append(f"state_tag_algo 档案里 {tag_algo!r}，本命令是 {STATE_TAG_ALGO!r}")
    else:
        missing.append(_missing("store.state_tag"))
    return _level("incomparable", detail=detail, missing=missing,
                  archive={"state_tag": tag}, current={"state_tag": current["state_tag"]})


def _archive_method_payload(method: dict, code: dict) -> dict:
    """档案里方法指纹覆盖的那几个键（**从档案自己的字段重算**，不看别的）。"""
    return _method_payload(command=method.get("command"),
                           statement=method.get("statement"),
                           argv=method.get("argv") or {},
                           embedding=method.get("embedding") or {},
                           code=code or {},
                           score_digits=(method.get("print") or {}).get("score_digits"))


def _judge_method(archive: dict, current: dict, *, archive_code: dict) -> dict:
    """方法那一级：**内部自洽**（指纹与它自己记的字段）+ **环境一致**（code / embedding）。

    方法里的 `command` / `statement` / `argv` 是**自述**（B8：没有签名）——核对能做的是
    「这份档案没有被改过一个字」（内部指纹）与「它声明的环境与眼前这个库/这版代码一致」。
    这不是"重跑一遍"：重跑是 R3 的另一半，不在本命令里。
    """
    detail: list[str] = []
    missing: list[dict] = []
    digest = archive.get("method_digest")
    digest_comparable = bool(digest) and archive.get("method_digest_algo") == METHOD_DIGEST_ALGO
    if not digest:
        missing.append(_missing("method.method_digest"))
    elif not digest_comparable:
        missing.append(_missing("method.method_digest_algo"))
        detail.append(f"method_digest_algo 档案里 {archive.get('method_digest_algo')!r}，"
                      f"本命令是 {METHOD_DIGEST_ALGO!r}")
    else:
        recomputed = _digest_of(_archive_method_payload(archive, archive_code))
        if recomputed != digest:
            detail.append(f"档案里的 method_digest {digest} 与它自己记的字段算出来 "
                          f"{recomputed} 对不上（档案被改过）")
            return _level("different", detail=detail, mismatch="method_digest",
                          archive={"method_digest": digest},
                          current={"method_digest": recomputed})
        detail.append(f"method_digest {digest}（{METHOD_DIGEST_ALGO}；"
                      f"command/statement/argv 是**自述**，指纹证明的是档案没被改过）")

    # 打印精度是方法口径：对不上判「不可比」，不是「不同」。
    archive_digits = (archive.get("print") or {}).get("score_digits")
    current_digits = (current.get("print") or {}).get("score_digits")
    if archive_digits != current_digits:
        missing.append(_missing("method.print.score_digits"))
        detail.append(f"score_digits 档案里 {archive_digits!r} / 本次 {current_digits!r}")

    # 代码身份：`null` 与 `null` 是**可比**的（两边都记了"这里没有这个读数"，理由各写一份）；
    # 一有一无才是不同——同一条方法不可能一半有提交号、一半没有。
    for key in ("version", "commit", "dirty"):
        left = (archive_code or {}).get(key)
        right = (current.get("code") or {}).get(key)
        if left != right:
            detail.append(f"code.{key} 档案里 {left!r} / 这次 {right!r}")
            return _level("different", detail=detail, missing=missing,
                          mismatch=f"method.code.{key}",
                          archive={key: left}, current={key: right})

    # 嵌入事实：只有**真的编码了查询文本**时，"用哪一侧 / 哪个模型"才影响答案。
    query_text = bool((archive.get("embedding") or {}).get("query_text"))
    if query_text:
        left_embedding = archive.get("embedding") or {}
        right_embedding = current.get("embedding") or {}
        for key in ("recorded", "model", "dim", "side"):
            left = left_embedding.get(key)
            right = right_embedding.get(key)
            if key in ("model", "dim") and (left is None or right is None):
                cell = f"method.embedding.{key}"
                if not any(item["cell"] == cell for item in missing):
                    missing.append(_missing(cell))
                continue
            if key == "side" and (left is None or right is None):
                cell = "method.embedding.side"
                if not any(item["cell"] == cell for item in missing):
                    missing.append(_missing(cell))
                continue
            if left != right:
                detail.append(f"embedding.{key} 档案里 {left!r} / 这次 {right!r}")
                return _level("different", detail=detail, missing=missing,
                              mismatch=f"method.embedding.{key}",
                              archive={key: left}, current={key: right})

    # 最后一门：字段全对、且上面没有缺格时，两边的方法指纹必须逐字相同。
    if digest_comparable and not missing and current.get("method_digest") != digest:
        detail.append(f"method_digest 档案里 {digest} / 这次 "
                      f"{current.get('method_digest')}（字段都查过了，说明有一格没被查出来）")
        return _level("different", detail=detail, mismatch="method_digest",
                      archive={"method_digest": digest},
                      current={"method_digest": current.get("method_digest")})
    return _level("incomparable" if missing else "same", detail=detail, missing=missing)


def _judge_result(archive: dict, current: dict, *, score_digits) -> dict:
    detail = []
    missing = []
    digest = archive.get("digest")
    if not digest:
        missing.append(_missing("result.digest"))
    elif archive.get("digest_algo") != RESULT_DIGEST_ALGO:
        missing.append(_missing("result.digest_algo"))
        detail.append(f"result.digest_algo 档案里 {archive.get('digest_algo')!r}，"
                      f"本命令是 {RESULT_DIGEST_ALGO!r}")
    if archive.get("score_digits") != score_digits:
        missing.append(_missing("result.score_digits"))
        detail.append(f"score_digits 档案里 {archive.get('score_digits')!r} / 本次 "
                      f"{score_digits!r}")
    # ⚠️ 精度不同时**不许**再比指纹：按 4 位与按 6 位算出来的两个数本来就不是同一个口径，
    # 比出来"不同"会把一件"不可比"说成"数据不一致"。
    if digest and archive.get("digest_algo") == RESULT_DIGEST_ALGO and not missing:
        if digest != current["digest"]:
            detail.append(f"result.digest 档案里 {digest} / 这次 {current['digest']}"
                          f"（{RESULT_DIGEST_ALGO}，score_digits {score_digits}）")
            return _level("different", detail=detail, missing=missing,
                          mismatch="result.digest",
                          archive={"digest": digest}, current={"digest": current["digest"]})
        detail.append(f"result.digest {digest}（{current['n_rows']} 行，"
                      f"{RESULT_DIGEST_ALGO}，score_digits {score_digits}）")
        if list(archive.get("columns") or []) != list(current["columns"]):
            detail.append(f"列名档案里 {archive.get('columns')} / 这次 {current['columns']}")
            return _level("different", detail=detail, missing=missing,
                          mismatch="result.columns",
                          archive={"columns": archive.get("columns")},
                          current={"columns": current["columns"]})
        if archive.get("n_rows") != current["n_rows"]:
            detail.append(f"行数档案里 {archive.get('n_rows')!r} / 这次 {current['n_rows']}")
            return _level("different", detail=detail, missing=missing,
                          mismatch="result.n_rows",
                          archive={"n_rows": archive.get("n_rows")},
                          current={"n_rows": current["n_rows"]})
    return _level("incomparable" if missing else "same", detail=detail, missing=missing)


def _judge(manifest: dict, *, state: dict, method: dict, result: dict) -> dict:
    """三档结论：**状态 → 方法 → 结果**；某一级"不同"之后，下面两级记「未比」。

    ⚠️ 顺序不能反：状态不同时结果必然也不同，先报结果会把人引到"重算一遍"，
    而不是"你拿错了库"。所以一旦某级出现不同，下面两级**不参与结论**。
    """
    archive_store = manifest.get("store") or {}
    archive_method = manifest.get("method") or {}
    archive_result = manifest.get("result") or {}
    archive_code = manifest.get("code") or {}

    state_level = _judge_state(archive_store, state)
    levels: dict = {"state": state_level, "method": None, "result": None}
    if state_level["mismatch"]:
        levels["method"] = _level("skipped", detail=[])
        levels["result"] = _level("skipped", detail=[])
        return {"verdict": "different", "exit_code": cli.EXIT_ERROR,
                "first_mismatch": state_level["mismatch"], "levels": levels,
                "missing": state_level["missing"],
                "skipped_because": "状态"}

    method_level = _judge_method(archive_method, method, archive_code=archive_code)
    levels["method"] = method_level
    if method_level["mismatch"]:
        levels["result"] = _level("skipped", detail=[])
        return {"verdict": "different", "exit_code": cli.EXIT_ERROR,
                "first_mismatch": method_level["mismatch"], "levels": levels,
                "missing": state_level["missing"] + method_level["missing"],
                "skipped_because": "方法"}

    result_level = _judge_result(archive_result, result,
                                 score_digits=result["score_digits"])
    levels["result"] = result_level
    if result_level["mismatch"]:
        return {"verdict": "different", "exit_code": cli.EXIT_ERROR,
                "first_mismatch": result_level["mismatch"], "levels": levels,
                "missing": (state_level["missing"] + method_level["missing"]
                            + result_level["missing"]),
                "skipped_because": None}

    missing = (state_level["missing"] + method_level["missing"]
               + result_level["missing"])
    if missing:
        return {"verdict": "incomparable", "exit_code": cli.EXIT_USAGE,
                "first_mismatch": None, "levels": levels, "missing": missing,
                "skipped_because": None}
    return {"verdict": "same", "exit_code": cli.EXIT_OK, "first_mismatch": None,
            "levels": levels, "missing": [], "skipped_because": None}


# ---------------------------------------------------------------- 输出


_VERDICT_TEXT = {"same": "相同", "different": "不同", "incomparable": "不可比"}


def _print_check(state: dict, outcome: dict, *, artifact: Path, manifest_path: Path,
                 store_path: Path) -> None:
    levels = outcome["levels"]
    skipped_because = outcome.get("skipped_because")
    for name, title in (("state", "状态"), ("method", "方法"), ("result", "结果")):
        level = levels[name]
        if level["verdict"] == "skipped":
            if skipped_because == "状态":
                reason = f"状态这一级已经不同——先证明输入是同一批字节，再谈{title}"
            else:
                reason = f"方法这一级已经不同——{title}不参与结论"
            print(f"{title}：未比（{reason}）")
            continue
        detail = level["detail"]
        first = detail[0] if detail else ""
        print(f"{title}：{_VERDICT_TEXT[level['verdict']]} — {first}")
        for line in detail[1:]:
            print(f"  · {line}")
    verdict = outcome["verdict"]
    if verdict == "same":
        print(f"结论：相同 · 退出码 {outcome['exit_code']} —— "
              f"已提交字节逐字节相同、结果逐字相同")
    elif verdict == "different":
        print(f"结论：不同 · 退出码 {outcome['exit_code']} —— "
              f"第一处不同在 {outcome['first_mismatch']}")
    else:
        print(f"结论：不可比 · 退出码 {outcome['exit_code']} —— 缺 "
              f"{len(outcome['missing'])} 格读数，这份档案不足以回答「是否相同」")
        for item in outcome["missing"]:
            print(f"# 缺的格：{item['cell']} —— {item['reason']}")
    if verdict == "same":
        print(f"# 没有比的：store_id {state['store_id']}（只说明是哪一份副本，"
              f"换目录即换身份；06 的 C7）· 库路径")
    else:
        print(f"# 说明：store_id {state['store_id']} 不参与判定（换目录即换身份）")
    print(f"# 说明：档案 {manifest_path} · 产出物 {artifact} · 库 {store_path}")


def _check_json(state: dict, outcome: dict, manifest: dict, *, artifact: Path,
                manifest_path: Path, store_path: Path) -> str:
    return json.dumps({
        "verdict": outcome["verdict"],
        "exit_code": outcome["exit_code"],
        "first_mismatch": outcome["first_mismatch"],
        "provenance": {key: manifest.get(key) for key in ("store", "code", "method", "result")},
        "state": outcome["levels"]["state"],
        "method": outcome["levels"]["method"],
        "result": outcome["levels"]["result"],
        "missing": outcome["missing"],
        "store_id": state["store_id"],
        "archive": str(manifest_path),
        "artifact": str(artifact),
        "store": str(store_path),
    }, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------- 两个模式


def _require_artifact(path: Path) -> None:
    if str(path).lower().endswith(MANIFEST_SUFFIX):
        raise cli.UsageError(
            f"`--stamp` / `--check` 的参数是**产出物**，不是档案：{path} 看起来是档案名"
            f"（`{MANIFEST_SUFFIX}` 结尾）。档案由产出物派生：`<产出物>{MANIFEST_SUFFIX}`")
    if not path.is_file():
        raise ValueError(
            f"产出物不存在：{path} —— 档案钉的是**已经写出来的那份结果**，"
            f"没有产出物就没有可钉的东西（先把结果落到文件，再 `--stamp` 它）")


def _manifest_path(artifact: Path) -> Path:
    return Path(str(artifact) + MANIFEST_SUFFIX)


def _write_manifest(path: Path, payload: dict) -> None:
    """先写 `.tmp` 再 `os.replace`（与 `mm-snapshot` 的写盘纪律同族）。"""
    temporary = Path(str(path) + ".tmp")
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:                     # pragma: no cover - 盘拒绝删临时文件
                pass


def _stamp(args: argparse.Namespace) -> int:
    artifact = Path(args.stamp)
    manifest_path = _manifest_path(artifact)
    command = (args.method_command or "").strip()
    if not command:
        raise cli.UsageError(
            "`--stamp` 必须给 `--command`：没有它，这份档案判不出「相同」——"
            "那等于给一个看起来像证据的默认值（写档案的人知道是哪个命令产的，"
            "补的人补不出来）")
    if manifest_path.exists():
        raise cli.UsageError(
            f"档案已存在：{manifest_path} —— 不静默覆盖（与 `mm-snapshot` 的「目标非空」"
            f"同一个取向）。要重写就先把它删掉/改名")
    if args.score_digits < 0 or args.score_digits > 15:
        raise cli.UsageError(
            f"--score-digits 要在 0..15 之间，收到 {args.score_digits}")
    argv = _parse_arguments(args.argv)
    score_columns = _score_columns(args.score_column or DEFAULT_SCORE_COLUMNS)
    if not score_columns:
        raise cli.UsageError("--score-column 不能是空的")
    # 产出物 / 档案的存在性排在开库**之前**（"参数打错了"不该先碰一遍库，D-73 的同一条）。
    _require_artifact(artifact)
    columns, rows = _read_artifact(artifact)
    statement = _normalize_statement(args.statement)
    query_text = _query_text(statement, argv)
    if args.embedding_side is not None and not query_text:
        raise cli.UsageError(
            "`--embedding-side` 只对**编码了查询文本**的方法有意义：语句里没有 `SIMILAR`、"
            "`--argv` 里也没有 `similar` / `query` / `text` ⇒ 这一份没有编码文本，"
            "「用哪一侧」不成立（没有编码就没有可声明的侧）")
    code = _code_identity()

    store = cli._open_mm_store(args, recover="report")      # 只读句柄：不取锁、不写盘
    try:
        state = _state_readout(store)
        embedding = _embedding_facts(store, side_override=args.embedding_side,
                                     query_text=query_text)
    finally:
        store.close()

    method = _method_of(command, statement, argv, embedding, code, args.score_digits)
    result = _result_readout(columns, rows, score_digits=args.score_digits,
                             score_columns=score_columns)
    manifest = {"schema": STUDY_SCHEMA,
                "created_at": cli._fmt_time(time.time()),
                "store": state,
                "code": code,
                "method": method,
                "result": result}

    # 写之前先自检一次：这份档案拿回来核对，只许是「相同」或「不可比」，不许「不同」。
    outcome = _judge(manifest, state=state, method=method, result=result)
    if outcome["verdict"] == "different":                  # pragma: no cover - 写出即 bug
        raise RuntimeError(
            f"内部不一致：刚写出的档案自检判「不同」（{outcome['first_mismatch']}）——"
            f"这是本模块的 bug，不许把一份自相矛盾的档案写出去")
    _write_manifest(manifest_path, manifest)

    if args.json:
        print(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")))
        # `--json` 的 stdout 只能有 JSON：提示走 stderr（否则整份就 `json.loads` 不了）。
        if outcome["verdict"] == "incomparable":
            for item in outcome["missing"]:
                print(f"注意：这份档案不足以判「相同」——{item['cell']}：{item['reason']}",
                      file=sys.stderr)
        return cli.EXIT_OK

    _print_stamp_header(state, method, result, code)
    print(f"# 档案：{manifest_path}")
    if outcome["verdict"] == "incomparable":
        for item in outcome["missing"]:
            print(f"# 注意：这份档案不足以判「相同」——{item['cell']}：{item['reason']}")
    return cli.EXIT_OK


def _load_manifest(path: Path) -> dict:
    """档案 → dict；**格式不认识一律 `UnsupportedFormat`（5）**，不是"数据不同"（1）。"""
    if not path.is_file():
        raise ValueError(
            f"档案不存在：{path} —— 先 `mm-repro --stamp <产出物>` 写一份"
            f"（档名是 `<产出物>{MANIFEST_SUFFIX}`）")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise cli.UnsupportedFormat(
            f"档案不是 JSON：{path}（{type(exc).__name__}: {exc}）——"
            f"这不是「不同」，是这一份读不出来") from None
    if not isinstance(payload, dict):
        raise cli.UnsupportedFormat(
            f"档案的顶层是一个 {type(payload).__name__}，不是对象：{path}")
    schema = payload.get("schema")
    if schema != STUDY_SCHEMA:
        raise cli.UnsupportedFormat(
            f"档案的 schema 是 {schema!r}，本命令只认 {STUDY_SCHEMA!r}："
            f"把另一个版本当这一版读，读出来的是另一份数据的读数（与旧索引「格式不认识」"
            f"同一档，重试无用）")
    missing = [key for key in ("store", "code", "method", "result")
               if not isinstance(payload.get(key), dict)]
    if missing:
        raise cli.UnsupportedFormat(
            f"档案缺顶层段：{', '.join(missing)}（{path}）——"
            f"{STUDY_SCHEMA} 要有 store / code / method / result 四段")
    # 段内形状也校验：里面有几格会被 `.get` / `re.search` / `list()` 直接吃，形状不对时
    # 抛出来的会是 AttributeError / TypeError，而 `main()` **没有**这两档——
    # 那就成了一条带 Traceback 的命令。形状不认识属于 5，不是 1。
    method = payload["method"]
    for key in ("command", "statement"):
        value = method.get(key)
        if value is not None and not isinstance(value, str):
            raise cli.UnsupportedFormat(
                f"档案的 method.{key} 是 {type(value).__name__}，不是字符串（{path}）")
    for key in ("argv", "embedding", "print"):
        value = method.get(key)
        if value is not None and not isinstance(value, dict):
            raise cli.UnsupportedFormat(
                f"档案的 method.{key} 是 {type(value).__name__}，不是对象（{path}）")
    result = payload["result"]
    for key in ("columns", "score_columns", "sample"):
        value = result.get(key)
        if value is not None and not isinstance(value, list):
            raise cli.UnsupportedFormat(
                f"档案的 result.{key} 是 {type(value).__name__}，不是数组（{path}）")
    embedding = payload["store"].get("embedding")
    if embedding is not None and not isinstance(embedding, dict):
        raise cli.UnsupportedFormat(
            f"档案的 store.embedding 是 {type(embedding).__name__}，不是对象（{path}）")
    return payload


def _check(args: argparse.Namespace) -> int:
    artifact = Path(args.check)
    manifest_path = _manifest_path(artifact)
    if args.method_command or args.statement or args.argv:
        raise cli.UsageError(
            "`--command` / `--statement` / `--argv` 只属于 `--stamp`：核对时方法从档案里读"
            "（档案自带 command/statement/argv；要核对另一条方法就重新 stamp 一份）")
    if args.score_digits < 0 or args.score_digits > 15:
        raise cli.UsageError(
            f"--score-digits 要在 0..15 之间，收到 {args.score_digits}")
    # 产出物与档案的存在性排在开库**之前**（同 `_stamp`）。
    _require_artifact(artifact)
    manifest = _load_manifest(manifest_path)
    archive_result = manifest.get("result") or {}
    archive_method = manifest.get("method") or {}
    archive_print = archive_method.get("print") or {}
    # 结果段的精度与 `method.print` 是同一个口径；缺一格时按另一格补（不猜第三个值）。
    if archive_result.get("score_digits") is None:
        manifest["result"]["score_digits"] = archive_print.get("score_digits")

    recorded_columns = _score_columns(archive_result.get("score_columns")
                                      or DEFAULT_SCORE_COLUMNS)
    score_columns = (_score_columns(args.score_column) if args.score_column is not None
                     else recorded_columns)
    # 集合比较：顺序不影响"哪一列是分数"这条口径（只影响档案里那一行的写法）。
    columns_mismatch = set(score_columns) != set(recorded_columns)

    archive_embedding = archive_method.get("embedding") or {}
    query_text = bool(archive_embedding.get("query_text"))
    if args.embedding_side is not None and not query_text:
        raise cli.UsageError(
            "`--embedding-side` 只对**编码了查询文本**的方法有意义：这份档案的方法里"
            "没有查询文本（`query_text=false`）——「用哪一侧」不成立")

    columns, rows = _read_artifact(artifact)
    code = _code_identity()
    store = cli._open_mm_store(args, recover="report")      # **只读**（R7）
    try:
        state = _state_readout(store)
        embedding = _embedding_facts(store, side_override=args.embedding_side,
                                     query_text=query_text)
    finally:
        store.close()

    current_method = _method_of(archive_method.get("command"),
                                archive_method.get("statement"),
                                archive_method.get("argv") or {},
                                embedding, code, args.score_digits)
    result = _result_readout(columns, rows, score_digits=args.score_digits,
                             score_columns=score_columns)
    outcome = _judge(manifest, state=state, method=current_method, result=result)
    if columns_mismatch and outcome["verdict"] != "different":
        # 「哪一列是分数」是结果口径的一部分：口径不同，两个指纹不可比（不是不同）。
        cell = _missing("result.score_columns")
        outcome["missing"].append(cell)
        outcome["verdict"] = "incomparable"
        outcome["exit_code"] = cli.EXIT_USAGE
        level = outcome["levels"]["result"]
        if level["verdict"] != "skipped":
            level["verdict"] = "incomparable"
            level["missing"].append(cell)

    if args.json:
        print(_check_json(state, outcome, manifest, artifact=artifact,
                          manifest_path=manifest_path, store_path=Path(args.store)))
    else:
        _print_check(state, outcome, artifact=artifact, manifest_path=manifest_path,
                     store_path=Path(args.store))
    return outcome["exit_code"]


def _cmd_mm_repro(args: argparse.Namespace) -> int:
    """`mm-repro` 的 handler：`--stamp` 写档案 / `--check` 核对档案。"""
    if args.stamp is not None:
        return _stamp(args)
    if args.check is not None:
        return _check(args)
    # argparse 的互斥组必选一个，走到这里说明参数表被改坏了——按用法错误报，不猜。
    raise cli.UsageError("`--stamp` 与 `--check` 必须**恰好给一个**")
