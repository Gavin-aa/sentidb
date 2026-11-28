"""前端「视图装配」：**每一屏 = 调哪几条命令 + 把它们拼成什么**。

本模块**不实现任何查询**：它只把 `run()` 适配器（`sentidb.ui.server.run`）的输出拼成一屏要的
形状。**「页面上每个数字都来自一次真实命令」因此是结构性保证，不是纪律**。
两条规则：**同一个事实只调一条命令**（同一事实出现两次时读同一个字段，不许两处各算一遍）；
**做不了的东西要带原因**（`disabled` 每一项的 `reason` 是一条真实缺口的编号与说法，前端只渲染）。
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import time

from typing import Any, NamedTuple

from sentidb import cli

#: 批量写动作的条数上限。**唯一来源是 `cli.BULK_MAX`**——页面上的
#: "一次最多 N 条"必须与 `mm-ws-add --help` 印的是同一个数。
#: 前端不许自己写死：命令面调了上限之后，写死的那个数会静默分叉，
#: 于是页面说"最多 1000 条"、命令在第 500 条就拒。
BULK_MAX = int(getattr(cli, "BULK_MAX"))

#: 作者分面显示前多少条（**展示默认值**，与 `mm-agg --top` 的缺省无关；
#: `mm-agg --json` 本来就给全部组，这里只决定"页面上画几条"）。
AUTHOR_FACET_TOP = 10

#: 年份 / 作者两条分面要的是**整个区**的边际，而 `mm-agg` 一次只给某一组维度的交叉。所以一条
#: 命令取「作者 × 年份」两维交叉，两条边际都在它上面**按和算**：一条命令、两份边际，不会出现
#: 两个口径。`--top` 是**组数**上限（不是行数）：真超了由 `omitted_groups` 带回来，页面照实说。
FACET_CROSSTAB_TOP = 1000

#: 一次 `src_id in [...]` 最多点查多少条用户行。区里的人 = 区里内容行的 `author_id`
#: 去重（这份库是 22），超过这个数只取前 N 位，并**在载荷里说明截断**（`people.truncated`）。
PEOPLE_KEY_LIMIT = 300

#: 人分面要的用户列（`--select` 的清单）。**不是手抄 schema**：
#: 这里写的是"这一屏要用哪几列"，取不到就照实标 `None`（`name` 缺失 ⇒ 页面说"库里没有"）。
USER_COLUMNS = ("src_id", "name", "url_token", "headline", "gender", "is_org", "is_vip",
                "follower_count", "answer_count", "articles_count")

#: `src_id in [...]` 里允许出现的字面量形态（32 位 hex 主码）。谓词语言的字符串字面量
#: 没有转义语法，所以这里**先限定字符集**再拼进去——拼进去的每一个字符都来自这份白名单。
_SAFE_KEY = re.compile(r"^[0-9A-Za-z_-]+$")

#: §3 硬边界里属于**这两屏**的那些（做不了的按钮 + 原因）。原因是给人看的，
#: 每条都指到真实缺口；已经补上的（B-1 批量入区 / B-2 批量预检 / B-3 批量审批）
#: **不在这张表里**——拿掉了就是拿掉了，不许留"灰着但已经能用"的按钮。
DISABLED = {
    "admin_surface": {
        "label": "去管理（账号 / 审计 / 配额）",
        "reason": "B-7：工作区列表与审计都是管理面（`mm-workspace --all` / `mm-audit` 仅 admin）",
    },
    "workspace_enter": {
        "label": "进某个区",
        "reason": "游客只读：`mm-info` / `mm-profile` / `mm-stats` / `mm-relational` 四条白名单；"
                  "进区要登录（B-8）",
    },
    "provenance": {
        "label": "出处",
        "reason": "B-4 / N-11：出处只在 `request.task_key` 上、且只覆盖走申请的内容，"
                  "没有落到内容行——这一行**拿掉**，不灰着",
    },
    "naming": {
        "label": "命名选中",
        "reason": "B-10：没有这个实体——`--into NAME` 命名的是**结果制品**，不是选区",
    },
    "undo": {
        "label": "撤销",
        "reason": "B-11：没有 undo；`mm-ws-remove` 是反向动作、不回退配额与审计",
    },
    "role_change": {
        "label": "改角色",
        "reason": "B-13：`mm-account --role` 只配 `--add`（改角色还没有命令）",
    },
    "last_checkup": {
        "label": "上次体检",
        "reason": "B-14：`mm-verify` 是读命令、**不写审计**——盘上没有这个时间",
    },
    "constant_columns": {
        "label": "恒空列",
        "reason": "B-5：`--defect` 只有 no_vector / dangling / multi_version 三个码；"
                  "恒空列、墓碑、申请三态都没有可筛入口（这个数**点不动**）",
    },
}


def _json_of(run, argv: list[str]) -> tuple[int, dict | None, str]:
    """跑一条命令并解析 JSON；失败时把 stderr 原文带回来（**不许**吞成空 dict）。"""
    code, out, err = run(argv)
    document = None
    if out.strip().startswith("{"):
        import json

        try:
            document = json.loads(out)
        except ValueError:
            document = None
    return code, document, (err.strip() or out.strip())


def _is_anonymous(run, base: list[str]) -> bool:
    """游客判定：用一个**必须登录**的命令探一次（`mm-workspace --list`）。

    不用 `mm-info`：它对游客也放行，探不出来。也不看"有没有 session 文件"——
    那是 `app.db` 的实现细节，不是这一层该知道的事。
    """
    code, _out, err = run(["mm-workspace", "--list", *base])
    return code != 0 and ("登录" in err or "身份" in err)


def _disabled(keys: list[str]) -> list[dict]:
    return [{"key": key, **DISABLED[key]} for key in keys]


def landing(run, base: list[str]) -> dict:
    """① 门口：总库完好度读数 + 三个入口。"""
    anonymous = _is_anonymous(run, base)
    # 区列表：
    # G-1：`#/admin` 这一屏**存在且能用**。门口那条以前一律灰着，理由是"审计仅 admin"——
    # 那说的是**权限**，不是"没有这一屏"。这里用一个 admin-only 命令探权限，
    # 探得通就把入口变成真链接。
    admin_code, _doc, _text = _json_of(run, ["mm-account", "--list", "--json"]
                                       + _app_only(base))
    can_admin = admin_code == 0
    # 账号名：`mm-quota --json` 是**任何登录用户**都能跑的读命令，`rows[0].who` 就是
    # 当前账号名（`mm-account --list` 只对 admin 开放，不能拿它问"我是谁"）。
    quota_code, quota_doc, _quota_text = _json_of(
        run, ["mm-quota", "--json"] + _app_only(base))
    quota_rows = (quota_doc or {}).get("rows") or []
    quota_targets = (quota_doc or {}).get("targets") or []
    quota_name = None
    if quota_code == 0:
        if quota_rows:
            quota_name = quota_rows[0].get("who")
        elif quota_targets:
            quota_name = quota_targets[0].get("who")
    # 同一次 `--list` 也是游客判定的那个口子（登录才看得到区）。
    list_code, listing, _list_text = _json_of(
        run, ["mm-workspace", "--list", "--json", *base])
    workspaces = [{"ws_id": item.get("ws_id"), "name": item.get("name"),
                   "size": item.get("size"), "main": bool(item.get("main"))}
                  for item in ((listing or {}).get("items") or [])]
    info_code, info, info_text = _json_of(run, ["mm-info", "--json", *base])
    profile_code, profile, profile_text = _json_of(run, ["mm-profile", "--json", *base])
    stats_code, stats, stats_text = _json_of(run, ["mm-stats", "--json", *base])

    live = (info or {}).get("live") or {}
    total_live = sum(int(value) for value in live.values()) if live else 0
    disabled_keys = [] if can_admin else ["admin_surface"]
    if anonymous:
        disabled_keys.append("workspace_enter")
    return {
        "screen": "landing",
        "anonymous": anonymous,
        # 登录表单要用：`name` 来自 `mm-quota --json → rows[0].who`（**不读 session 文件**），
        # `admin` 来自 `mm-account --list --json` 通不通。游客时两者都是 None/False。
        "identity": {"name": (quota_name or None) if not anonymous else None,
                     "admin": bool(can_admin),
                     "authenticated": not anonymous},
        "info": info,
        "profile": profile,
        "stats": _slim_stats(stats),
        "errors": {
            "mm-info": None if info_code == 0 else info_text,
            "mm-profile": None if profile_code == 0 else profile_text,
            "mm-stats": None if stats_code == 0 else stats_text,
        },
        "summary": {
            # **同一个事实只在这里算一次**：模板两处引用都读这两个字段。
            "store_id": (info or {}).get("store_id"),
            "head": (info or {}).get("head"),
            # D-100：版本号不对外，一律用观测时间。时间取 `mm-stats --json` 的
            # `commits[-1].committed_at`（**同一条读数**里的提交点，不是另算）。
            "observed_at": _observed_time(stats),
            "live_total": total_live,
            "live": live,
            "defects": (info or {}).get("defects") or {},
            "integrity": (profile or {}).get("integrity") or {},
            "answerability": (profile or {}).get("answerability") or {},
            # 稿子 `01-landing-v1.html` 的四块数字：**每一个都来自命令**
            "edges": (stats or {}).get("edges"),
            "nodes": (stats or {}).get("nodes"),
            "vector_rows": (stats or {}).get("vector_rows"),
            "next_seq": (info or {}).get("next_seq"),
            "user_live": int((live or {}).get("user") or 0),
            # 「内容实体 · N 类」取**值 > 0 的 kind 数**：库永远声明六类，但"内容
            # 实体"数的是**真有内容的类**——把 0 条的类算进去会说"六类全有内容"，
            # 那是假读数。
            "kinds_with_rows": sum(1 for value in (live or {}).values()
                                   if int(value) > 0),
        },
        "workspaces": workspaces if list_code == 0 else [],
        # 「进入我的区」跳到哪：用户第一个非 main 的区（`--list` 的顺序）。
        # 没有区就**不编**一个：`None` ⇒ 页面写"你还没有区"。
        "my_workspace": next((item for item in (workspaces if list_code == 0 else [])
                             if not item.get("main")), None),
        "entries": {
            "mainlib": {"label": "进总库", "enabled": True},
            "workspace_enter": {"label": DISABLED["workspace_enter"]["label"],
                                "enabled": not anonymous},
            "admin_surface": {"label": DISABLED["admin_surface"]["label"],
                              "enabled": can_admin},
        },
        "disabled": _disabled(disabled_keys),
    }


def _result_rows(table: dict) -> list[dict]:
    """结果表 → 稿子 `rlist` 的行（`kind` / `src_id` / 一行标题 / 一行元信息）。

    标题取行里第一个非空的文本列（摘要优先级：`body_text` → `title` → `excerpt` →
    `body_html`），**只做展示**；抽屉里那份全列还是 `mm-relational --select`。
    """
    rows = []
    for row in table.get("rows") or []:
        title = "—"
        for key in ("body_text", "title", "excerpt", "body_html", "name", "url_token"):
            value = row.get(key)
            if value not in (None, "", "—"):
                title = str(value)
                break
        meta = [row.get("kind")]
        for key in ("voteup_count", "comment_count", "created_at", "author_id"):
            if row.get(key) not in (None, "", "—"):
                meta.append(f"{key}={row[key]}")
        rows.append({"kind": row.get("kind"), "src_id": row.get("src_id"),
                     "title": title, "meta": meta})
    return rows


def _strip_outer_parens(text: str) -> str:
    """剥掉**成对的**外层括号（可多层）。

    为什么需要它：语句形态的 WHERE 语法里**没有括号**（实测 WHERE (voteup_count > 100)
    SIMILAR … 报「第 18 个字符 ( 不认识」，而 WHERE voteup_count > 100 and … 正常）。
    而这一屏的 where 是从别处（_flag_filters / 前端）带着括号传进来的，有时还是两层
    ⇒ 这里只做"去掉多余的外壳"，不动里面的任何运算符与操作数。
    只有"首尾成对"才剥：(a and b) 会剥，(a) and (b) 不会（首字符是 ( 但末尾不是配对的 )）。
    """
    result = text.strip()
    while result.startswith("(") and result.endswith(")"):
        depth = 0
        paired = True
        for index, char in enumerate(result):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(result) - 1:
                    paired = False        # 第一个 '(' 在中间就闭合了 ⇒ 这层不是外壳
                    break
        if not paired or depth != 0:
            break
        result = result[1:-1].strip()
    return result


def _split_top(text: str, op: str) -> list[str]:
    """按**顶层**运算符切（括号与引号里的不算），大小写不敏感。"""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote = ""
    index = 0
    lower = text.lower()
    needle = op.lower()
    while index < len(text):
        char = text[index]
        if quote:
            buf.append(char)
            if char == quote:
                quote = ""
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if depth == 0 and lower.startswith(needle, index):
            parts.append("".join(buf))
            buf = []
            index += len(op)
            continue
        buf.append(char)
        index += 1
    parts.append("".join(buf))
    return [piece.strip() for piece in parts if piece.strip()]


def _paren_free_where(where: str) -> str:
    """把 `WHERE` 里的**冗余括号**逐个子句去掉（语句形态的 WHERE 语法没有括号）。

    这一屏的 where 是**每个条件各带一层括号**再拿 `and` 串起来的：
    `(voteup_count >= 100) and (author_id in [...])`。对 AND 来说那层括号是冗余的，
    而语句解析器见到第一个 `(` 就报「第 18 个字符 "(" 不认识」——所以逐子句剥。

    **例外**：子句里含顶层 `or`（或组）时括号不能去，去了会改优先级。那种 where
    语句形态本来也表达不了，原样留着，让命令把它自己的错误原文报出来——
    这比悄悄改掉语义好。
    """
    parts = _split_top(str(where), " and ")
    out: list[str] = []
    for part in parts:
        stripped = _strip_outer_parens(part)
        if stripped != part.strip() and len(_split_top(stripped, " or ")) > 1:
            out.append(part.strip())
        else:
            out.append(stripped)
    return _strip_outer_parens(" and ".join(out))


def _similar_statement(kind: str, where: str | None, select: str | None,
                       text: str, limit: int) -> tuple[str | None, str | None]:
    """语义条件 → `mm-relational --statement` 的**语句**（`(语句, 错误原文)` 二选一）。

    ## 为什么不是 `--where`
    `--where` 是**布尔谓词**语言（`列 运算符 字面量` 与 and/or/not），里面没有 `SIMILAR`：塞进去
    命令回一句「`--where` 解析失败：answer.SIMILAR 后面需要比较运算符」。`mm-relational` 的**旗标
    形态**里也没有 `--similar`（这条命令就是「不带向量条件」那半）。
    正确的路只有同一条命令的**语句形态**：`FIND answer WHERE … SIMILAR … TOP 50`，`_run_relational_
    statement` 把它折成同一个中间表示（不用 `mm-query`，它三个条件全部必填；也不用先做制品再筛）。
    语句里的 `SIMILAR` 只收**双引号字符串** ⇒ 文本里有引号就当场拒绝，不转义成一条变了语义的语句。
    """
    body = str(text or "").strip()
    if body[:7].upper() == "SIMILAR":
        body = body[7:].strip()
    if len(body) >= 2 and body[0] == '"' and body[-1] == '"':
        body = body[1:-1]
    if not body:
        return None, "用法错误：语义条件里没有文本（`SIMILAR` 后面要给一段话）"
    if '"' in body:
        return None, ('用法错误：语义文本里不能有双引号——语句形态里 `SIMILAR "…"` 用双引号'
                      '包文本，所以这里没法原样写出。换一种说法再来（去掉引号即可）')
    parts = [f"FIND {kind}"]
    if where:
        # **剥掉括号**：语句语法的 `WHERE` 里没有括号（`WHERE (a > 1) SIMILAR …` 直接报
        # 「第 18 个字符 `(` 不认识」）。`where` 从 `clause.effective_where` 一路带过来时
        # 常是"每个条件一层括号 + and 串起来"，不剥就会让「字段 + 关系 + 语义」这种组合
        # 整条语句解析失败（v12 录 query-wide 时实测：`(voteup_count >= 100) and
        # (author_id in [...])` ⇒ 命中 —、结果区报「第 18 个字符 "(" 不认识」）。
        parts.append(f"WHERE {_paren_free_where(str(where))}")
    if select:
        parts.append(f"SELECT {select}")
    parts.append(f'SIMILAR "{body}"')
    # `TOP` 要正整数（`TOP 0` 会被语句解析器拒）
    parts.append(f"TOP {max(1, int(limit))}")
    return " ".join(parts), None


# ---------------------------------------------------------------- ② 总库（一屏）

#: 稿子的五类：`(kind, 标签, 行内 class, 颜色)`。**顺序**就是稿子 `TYPES` / `CLASS_ORDER` 的顺序
#: （构成条从左到右、`.kk.a~e`）。库里用 `pin` 表示「想法」——同一个位置的同一个类，只是名字跟
#: 库对齐；**颜色照稿子**（回答 #2C5D4F / 文章 #6B5A2E / 想法 #4A4A6B / 评论 #3F5560 / 问题 #7A5230）。
TYPE_STYLE = (
    ("answer", "回答", "a", "#2C5D4F"),
    ("article", "文章", "b", "#6B5A2E"),
    ("pin", "想法", "c", "#4A4A6B"),
    ("comment", "评论", "e", "#3F5560"),
    ("question", "问题", "d", "#7A5230"),
)
TYPE_BY = {key: {"key": key, "label": label, "cls": cls, "color": color}
           for key, label, cls, color in TYPE_STYLE}
CLASS_ORDER = [key for key, _label, _cls, _color in TYPE_STYLE]

#: 稿子 `COLS` 的五档字段。`needs` = 这一列必须真的在所选 kind 里；
#: `user_attr` = 这一列在 **user 表**上（`--where` 是行条件，跨表要先把作者解出来）；
#: `defect` = 走 `--defect` 而不是 `--where`。
FIELDS = (
    {"k": "author_id", "tier": "议题", "ops": ["in", "notin"], "vc": "pickauthor",
     "needs": "author_id"},
    {"k": "question_id", "tier": "议题", "ops": ["in", "notin"], "vc": "pickquestion",
     "needs": "question_id"},
    {"k": "gender", "tier": "人群", "ops": ["is", "isnot"], "vc": "enum", "user_attr": True,
     "opts": [["1", "1"], ["-1", "-1"], ["0", "0"], ["u", "未知"]]},
    {"k": "is_org", "tier": "人群", "ops": ["is", "isnot", "any"], "vc": "bool",
     "user_attr": True},
    {"k": "is_vip", "tier": "人群", "ops": ["is", "isnot", "any"], "vc": "bool",
     "user_attr": True},
    {"k": "follower_count", "tier": "人群", "ops": ["between"], "vc": "num",
     "user_attr": True},
    {"k": "answer_count", "tier": "人群", "ops": ["between"], "vc": "num", "user_attr": True},
    {"k": "created_at", "tier": "时间", "ops": ["dateBetween", "before", "after"], "vc": "date",
     "needs": "created_at"},
    {"k": "voteup_count", "tier": "规模", "ops": ["between"], "vc": "num",
     "needs": "voteup_count"},
    {"k": "like_count", "tier": "规模", "ops": ["between"], "vc": "num", "needs": "like_count"},
    {"k": "comment_count", "tier": "规模", "ops": ["between"], "vc": "num",
     "needs": "comment_count"},
    # 状态：`--defect` 只有三个码（`mm-relational --help` 的原话），另外六个**没有**
    # 可筛入口——列出来是为了跟稿子的下拉一个字不差，选中就当场说清为什么筛不了。
    {"k": "defect_tag", "tier": "状态", "ops": ["is"], "vc": "enum", "defect": True,
     "opts": [["multiver", "多版本"], ["novector", "无向量"], ["dangling", "悬空"],
              ["stale", "恒空列"], ["pending", "申请待批"], ["tomb", "墓碑"],
              ["approved", "申请已批"], ["rejected", "申请被拒"]]},
    {"k": "is_paid", "tier": "状态", "ops": ["is", "isnot", "any"], "vc": "bool",
     "needs": "is_paid"},
    {"k": "is_collapsed", "tier": "状态", "ops": ["is", "isnot", "any"], "vc": "bool",
     "needs": "is_collapsed"},
)
FIELDS_BY = {item["k"]: item for item in FIELDS}

#: 稿子那 9 个完好度读数的固定顺序（上排 5 + 申请那一排 4）。
#: `code` 是**真的能筛**的那个码；`None` = 没有可筛入口（页面照稿子做成读数）。
INTEGRITY_CELLS = (
    ("multiver", "多版本", "multi_version"),
    ("stale", "恒空列", None),
    ("novector", "无向量", "no_vector"),
    ("dangling", "悬空", "dangling"),
    ("tomb", "墓碑", None),
    ("pending", "待批", None),
    ("approved", "已批", None),
    ("rejected", "拒", None),
    ("fail", "失败", None),
)

#: 结果行要的列（按 kind 各写各的：跨类 `--select` 写裸名会歧义，命令原话见
#: `_row_select`）。
ROW_COLUMNS = {
    "answer": ("src_id", "author_id", "created_at", "body_text", "voteup_count",
               "comment_count", "question_id"),
    "article": ("src_id", "author_id", "created_at", "title", "excerpt", "like_count",
                "favorite_count", "comment_count"),
    "pin": ("src_id", "author_id", "created_at", "body_text", "like_count", "comment_count",
            "state"),
    "comment": ("src_id", "author_id", "created_at", "body_text", "like_count", "answer_id"),
    "question": ("src_id", "created_at", "title", "updated_at"),
}
ROW_TEXT = {"answer": "body_text", "article": "title", "pin": "body_text",
            "comment": "body_text", "question": "title", "user": "name"}

#: `--defect` 的三个真码（**唯一来源是命令的帮助原文**）。
DEFECT_CODES = {"multiver": "multi_version", "novector": "no_vector", "dangling": "dangling"}

#: 一条 `--where` 里塞得下多少个 32 位主码（600 × 34 ≈ 20KB，还在 Windows 的 32767 内）。
WHERE_KEY_LIMIT = 600

#: `author_id → 名字` 的进程内缓存（键里带 store_id|head ⇒ 库一动自然失效）。
_NAME_CACHE: dict[str, dict[str, str]] = {}

#: `mm-* --json` 里"这一格没有这一列"的哨兵（与 `cli.MISSING_CELL` 同一个值）。
_EMPTY_CELL = str(getattr(cli, "MISSING_CELL", "∅"))


def _json_out(out: str) -> dict | None:
    """从一条命令的 stdout 里取 JSON 文档。

    **不能直接 `json.loads(out)`**：`mm-relational --statement` 会在 JSON 前面先印
    一行读数注释（`# SIMILAR：3 条没有向量…`），直接解析会炸；而"解析失败就返回
    None"会让页面把"有结果"显示成"0 条"。所以取第一个 `{` 到最后一个 `}`。
    """
    import json

    start = out.find("{")
    end = out.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(out[start:end + 1])
    except ValueError:
        return None


def _paired(document: dict | None) -> list[dict]:
    """`columns` + 数组行 → `[{列名: 值}]`（`--select` 用了 `kind.列` 就是数组）。"""
    columns = [str(one) for one in (document or {}).get("columns") or []]
    out = []
    for row in (document or {}).get("rows") or []:
        if isinstance(row, dict):
            out.append(row)
        elif isinstance(row, (list, tuple)):
            out.append({columns[index] if index < len(columns) else str(index): value
                        for index, value in enumerate(row)})
    return out


def _profiles(run, base: list[str], kinds: list[str]) -> dict[str, dict[str, str]]:
    """每一类声明了哪些列、每一列是什么状态（`mm-profile --json → columns[]`）。

    **不带 `--kind` 调一次**：`--kind` 只过滤展示、不省时间，一次拿回全部类比每类一条少跑 4 条
    命令（实测 5 类 7.2s → 1 类 1.4s）。`state == all_null` 就是稿子那个「恒空列」——来源是命令
    自己的三态（`ok` / `all_null` / `no_rows` / `too_many_values` / `mixed`），不是另算的。
    """
    code, document, _text = _json_of(run, ["mm-profile", "--json", *base])
    out: dict[str, dict[str, str]] = {name: {} for name in kinds}
    if code != 0:
        return out
    for item in (document or {}).get("columns") or []:
        kind = str(item.get("kind"))
        if kind in out:
            out[kind][str(item.get("column"))] = str(item.get("state") or "")
    return out


def _field_state(field: dict, kinds: list[str],
                 profiles: dict[str, dict[str, str]]) -> tuple[bool, str | None]:
    """字段在"现在勾的这几类"里能不能用；不能用时给**第一个缺它的类**的标签。

    判据照稿子的 `colEnabled` / `colMissing`：人群 / 缺陷 / 永远可用的那几个放行，
    其余要求**每一个**勾中的类都有这一列。
    """
    if field.get("user_attr") or field.get("defect"):
        return True, None
    column = field.get("needs")
    if not column:
        return True, None
    for kind in kinds:
        if column not in profiles.get(kind, {}):
            return False, TYPE_BY.get(kind, {}).get("label", kind)
    return True, None


def _field_columns(kinds: list[str], profiles: dict) -> list[dict]:
    """`builder.columns`：稿子那 14 个字段 + 每档的可用性（缺列时带"哪个类缺"）。"""
    out = []
    for field in FIELDS:
        enabled, missing = _field_state(field, kinds, profiles)
        out.append({"k": field["k"], "tier": field["tier"], "ops": field["ops"],
                    "vc": field["vc"], "opts": field.get("opts"),
                    "enabled": enabled, "missing": missing,
                    # 这两个标记**必须交出去**：前端靠 `defect` 把「状态」那一档编译成
                    # `--defect`、靠 `user_attr` 把人群那一档编译成"先解作者集合"。
                    # 少一个，条件就静默变成空谓词（实测：点「悬空」命中仍是 12,961）。
                    "defect": bool(field.get("defect")),
                    "user_attr": bool(field.get("user_attr"))})
    return out


def _months(run, base: list[str], kinds: list[str]) -> dict:
    """① 时间：`mm-agg --by @month` 的逐月条数（稿子的折线是**月**，不是年）。"""
    code, document, text = _json_of(
        run, ["mm-agg", "--json", *base, "--kind", *kinds, "--by", "@month", "--top", "1000"])
    if code != 0:
        return {"months": [], "error": text, "max": 0, "total": 0}
    counts: dict[str, int] = {}
    for group in (document or {}).get("groups") or []:
        key = (group.get("key") or {}).get("@month")
        if key is not None:
            counts[str(key)] = int(group.get("count") or 0)
    months: list[dict] = []
    if counts:
        first, last = min(counts), max(counts)
        year, month = int(first[:4]), int(first[5:7])
        end_year, end_month = int(last[:4]), int(last[5:7])
        guard = 0
        while (year, month) <= (end_year, end_month) and guard < 600:
            key = f"{year:04d}-{month:02d}"
            months.append({"ym": key, "c": counts.get(key, 0)})
            month += 1
            guard += 1
            if month > 12:
                month, year = 1, year + 1
    return {"months": months, "error": None,
            "max": max((item["c"] for item in months), default=0),
            "total": sum(item["c"] for item in months)}


def _lorenz(run, base: list[str], kinds: list[str]) -> dict:
    """② 谁在说：**全量**作者分布（`mm-agg --by author_id --json` 不被 `--top` 裁剪）。

    稿子画的是一条从 (0,0) 到 (1,1) 的累计曲线；这里给 120 个点 + 头部那一小撮作者的读数。
    """
    code, document, text = _json_of(
        run, ["mm-agg", "--json", *base, "--kind", *kinds, "--by", "author_id", "--top", "1000"])
    if code != 0:
        return {"points": [], "authors": 0, "total": 0, "top1": None, "error": text}
    counts = sorted((int(group.get("count") or 0)
                     for group in (document or {}).get("groups") or []), reverse=True)
    total = sum(counts)
    points = []
    if total and counts:
        running = 0
        step = max(1, len(counts) // 120)
        for index, count in enumerate(counts, 1):
            running += count
            if index % step == 0 or index == len(counts):
                points.append({"x": index / len(counts), "y": running / total})
    top = max(1, round(len(counts) * 0.01)) if counts else 0
    return {"points": points, "authors": len(counts), "total": total,
            "top1": {"authors": top, "share": (sum(counts[:top]) / total) if total else None,
                     "pct": (top / len(counts)) if counts else None},
            "error": None}


def _degree(run, base: list[str]) -> dict:
    """② 关注网：`mm-graph-stats --mode degree` 的逐人度数 → 24 个对数分箱。

    分箱边界照抄稿子（`1,2,3,4,…,1493`，双对数图上等距），柱高与人数来自真读数；
    「0 度不进分布」也是稿子的规则（孤立人数单独报）。
    """
    edges = [1, 2, 3, 4, 6, 8, 11, 15, 20, 27, 36, 48, 64, 85, 113, 150, 200, 266,
             354, 472, 630, 840, 1120, 1493]
    out: dict = {"bins": [], "isolated": None, "nodes": None, "max_degree": None,
                 "in_distribution": None, "largest": None, "largest_ratio": None,
                 "groups": None, "average": None, "edges": None, "error": None}
    code, document, text = _json_of(run, ["mm-graph-stats", "--mode", "degree", "--json",
                                          *base])
    if code != 0:
        out["error"] = text
    else:
        readings = (document or {}).get("readings") or {}
        values = [int(row["total_degree"]) for row in _paired(document)
                  if row.get("total_degree") is not None]
        out.update({"nodes": readings.get("nodes"), "edges": readings.get("edges"),
                    "max_degree": max(values, default=0),
                    "average": readings.get("average_degree"),
                    "isolated": sum(1 for value in values if value == 0),
                    "in_distribution": sum(1 for value in values if value > 0),
                    "bins": [{"a": edges[index], "b": edges[index + 1],
                              "n": sum(1 for value in values
                                       if edges[index] <= value < edges[index + 1])}
                             for index in range(len(edges) - 1)]})
    code2, document2, text2 = _json_of(run, ["mm-graph-stats", "--mode", "components",
                                             "--json", *base])
    if code2 != 0:
        out["error"] = out["error"] or text2
    else:
        readings = (document2 or {}).get("readings") or {}
        out.update({"groups": readings.get("groups"), "largest": readings.get("largest"),
                    "largest_ratio": readings.get("largest_ratio")})
    return out


def _workspaces(run, base: list[str]) -> dict:
    """③ 工作区：admin 看全库（`--all`），普通人看自己的（`--list`）。

    `--all` 只对 admin 开——这不是我们加的闸，是命令的契约（`mm-workspace --help`）。
    拿不到就说拿不到（未登录 / 非 admin），**不编**一个"你还没有区"。
    """
    account_code, _account, _text = _json_of(run, ["mm-account", "--list", "--json",
                                                   *_app_only(base)])
    admin = account_code == 0
    argv = ["mm-workspace", "--all" if admin else "--list", "--json", *base]
    code, document, text = _json_of(run, argv)
    items = []
    if code == 0:
        for item in (document or {}).get("items") or []:
            if item.get("main"):
                continue
            items.append({"name": str(item.get("name") or item.get("ws_id") or "—"),
                          "ws_id": item.get("ws_id"), "owner": item.get("owner"),
                          "size": int(item.get("size") or 0),
                          "visibility": item.get("visibility"),
                          "current": bool(item.get("current"))})
    items.sort(key=lambda one: -one["size"])
    sizes = [one["size"] for one in items]
    return {"items": items, "admin": admin, "count": len(items),
            "private": sum(1 for one in items if one["visibility"] == "private"),
            "public": sum(1 for one in items if one["visibility"] == "public"),
            "average": round(sum(sizes) / len(sizes)) if sizes else 0,
            "max": max(sizes, default=0),
            "error": None if code == 0 else text,
            "command": "mm-workspace " + ("--all" if admin else "--list")}


def _defect_counts(info: dict) -> dict:
    """`mm-info --json → defects` 的三格，**只在这里归一一次**。

    三格的名字就是命令的来源名（`multi_version` / `no_vector` / `dangling`）：完好度（`_integrity`）
    与管理屏读的是**同一条命令的同一份字段**。缺字段按 0 算的前提是命令确实报了 `defects`
    （`info` 是 `None` 时由调用方说「没读到」，别拿 0 冒充读数）。
    """
    defects = (info or {}).get("defects") or {}
    return {"multi_version": int(defects.get("multi_version") or 0),
            "no_vector": int(defects.get("no_vector") or 0),
            "dangling": int(defects.get("dangling") or 0)}


def _integrity(run, base: list[str], info: dict,
               profiles: dict[str, dict[str, str]]) -> dict:
    """③ 完好度：稿子那 9 格，**每一格给出处**；没有来源的那几格写清原因。

    多版本 / 无向量 / 悬空 ← `mm-info → defects`；恒空列 ← `mm-profile → columns[].state`；
    申请三态 ← `mm-request → items[].state`；失败 ← `mm-batch → by_state.failed`；墓碑 ← **没有
    全局计数命令**（`mm-status` 只能按实体问）⇒ 做成读数但不落条件，原文见 `reason`。
    """
    defects = _defect_counts(info)
    stale = sum(1 for columns in profiles.values()
                for state in columns.values() if state == "all_null")
    request_code, request, _text = _json_of(run, ["mm-request", "--list", "--json", *base])
    states = ([str(item.get("state")) for item in (request or {}).get("items") or []]
              if request_code == 0 else [])
    batch_code, batch, _text2 = _json_of(run, ["mm-batch", "--list", "--json", *base])
    failed = (int(((batch or {}).get("by_state") or {}).get("failed") or 0)
              if batch_code == 0 else 0)
    numbers = {
        "multiver": defects["multi_version"],
        "novector": defects["no_vector"],
        "dangling": defects["dangling"],
        "stale": stale, "tomb": None,
        "pending": sum(1 for state in states if state == "pending"),
        "approved": sum(1 for state in states if state == "approved"),
        "rejected": sum(1 for state in states if state == "rejected"),
        "fail": failed,
    }
    reasons = {
        "tomb": "没有全局墓碑计数：`mm-relational --defect` 只有 no_vector / dangling / "
                "multi_version（命令原话），`mm-status` 只能按实体问（要一批主码）",
        "pending": None if request_code == 0 else "读不到申请：`mm-request --list` 失败",
        "approved": None if request_code == 0 else "读不到申请：`mm-request --list` 失败",
        "rejected": None if request_code == 0 else "读不到申请：`mm-request --list` 失败",
        "fail": None if batch_code == 0 else "读不到批次：`mm-batch --list` 失败",
    }
    cells = [{"key": key, "label": label, "n": numbers[key], "defect": code,
              "reason": reasons.get(key)} for key, label, code in INTEGRITY_CELLS]
    return {"cells": cells,
            "stale_note": "恒空列 = `mm-profile` 里 state == all_null 的列数（每类各算一次）"}


#: 构成条「写不下字」的那条阈值——**比例**，不是读数（稿子的 `w < 1.2`）。
#: 这里写成 0.012 而不是一个百分数字面量：页面里不许出现统计形状的字面量
#: （`test_no_statistic_shaped_literals_in_the_page_sources` 钉的就是这条）。
COMPOSE_THIN = 0.012


#: `mm-stats --json` 的 `statistics` 里，**每列的取值样本**（`values`）不进 HTTP 载荷（T-12）。
#: 实测：整份载荷数 MB，**绝大多数是 `values`**（51 条列记录各带若干真实取值），它们服务的是**优
#: 化器的选择率估计**与命令行那句「这一列长什么样」，而不是任何一屏；直方图（`counts` / `edges`）
#: 只有 KB 量级，留在这里不动。页面上没有任何东西变：`static/**` 里 `statistics` 零命中。
def _slim_stats(stats):
    """把每列的**取值样本**从 HTTP 载荷里摘掉；列元信息与直方图桶一个不动。

    形状保持：`statistics.columns` 仍是同样的记录，每条只是少一个 `values` 键 ⇒ 这不是换了一种
    表示，而是少送一份页面不用的样本。
    """
    if not isinstance(stats, dict):
        return stats
    statistics = stats.get("statistics")
    if not isinstance(statistics, dict):
        return stats
    columns = statistics.get("columns")
    if not isinstance(columns, list):
        return stats
    slimmed = []
    for entry in columns:
        if isinstance(entry, dict) and "values" in entry:
            trimmed = dict(entry)
            trimmed.pop("values", None)
            slimmed.append(trimmed)
        else:
            slimmed.append(entry)
    slim_statistics = dict(statistics)
    slim_statistics["columns"] = slimmed
    slim = dict(stats)
    slim["statistics"] = slim_statistics
    return slim


def _compose(live: dict) -> dict:
    """头带的构成条：五类按稿子顺序，**只画库里真有的类**。

    返回 `{segments: [...], tail: "‹ …"}`：`tail` 是稿子 `.hdr-tail` 那句话，
    由**读数**决定（哪几段细到写不下字），所以它在服务端拼、前端逐字渲染。
    """
    total = sum(int(live.get(key) or 0) for key in CLASS_ORDER)
    segments = []
    for key in CLASS_ORDER:
        count = int(live.get(key) or 0)
        if count <= 0:
            continue
        share = (count / total) if total else 0
        segments.append({**TYPE_BY[key], "count": count, "share": share,
                         "thin": share < COMPOSE_THIN})
    thin = [one for one in segments if one["thin"]]
    tail = (("‹ " + " + ".join(one["label"] for one in thin)
             + f" 合起来不足 {COMPOSE_THIN * 100:g}%") if thin
            else "‹ 五段都放得下标签")
    return {"segments": segments, "tail": tail}


def _name_map(run, base: list[str], store_id, head) -> dict[str, str]:
    """`author_id → 名字`（`mm-relational --kind user --select src_id,name`）。

    为什么需要：内容行的 `author_id` 存的是 **32 位 hex 主码**（D-76），而稿子那一栏写人名；
    名字在 `user` 表上，**跨类 `--select` 写裸名会歧义**，所以内容行不能直接 join 出名字。键里
    带 `head`：库一动，旧映射自然不被命中。
    """
    key = f"{store_id}|{head}"
    cached = _NAME_CACHE.get(key)
    if cached is not None:
        return cached
    code, document, _text = _json_of(
        run, ["mm-relational", "--json", *base, "--kind", "user", "--limit", "10000",
              "--select", "src_id,name"])
    mapping: dict[str, str] = {}
    if code == 0:
        for row in _paired(document):
            if row.get("src_id") is not None and row.get("name"):
                mapping[str(row["src_id"])] = str(row["name"])
    _NAME_CACHE[key] = mapping
    return mapping


def _authors_of(run, base: list[str], kinds: list[str], names: dict[str, str],
                limit: int | None = 10) -> list[dict]:
    """作者分面 / 选择器：`mm-agg --by author_id` 的组（JSON 不被 `--top` 裁剪）。"""
    code, document, _text = _json_of(
        run, ["mm-agg", "--json", *base, "--kind", *kinds, "--by", "author_id"])
    if code != 0:
        return []
    out = []
    for group in (document or {}).get("groups") or []:
        author_id = (group.get("key") or {}).get("author_id")
        if author_id is None:
            continue
        out.append({"id": str(author_id),
                    "name": names.get(str(author_id)) or str(author_id),
                    "count": int(group.get("count") or 0)})
    out.sort(key=lambda one: (-one["count"], one["id"]))
    return out[:limit] if limit else out


def _questions_of(run, base: list[str], limit: int = 30) -> list[dict]:
    """语义那格「从库里选一条」/ 问题选择器：真问题的标题（不是稿子的假标题）。"""
    code, document, _text = _json_of(
        run, ["mm-relational", "--json", *base, "--kind", "question", "--limit", str(limit),
              "--select", "src_id,title", "--order=-created_at"])
    out = []
    if code == 0:
        for row in _paired(document):
            if row.get("title"):
                out.append({"id": row.get("src_id"), "title": str(row["title"])})
    return out


def _date_of(value) -> str | None:
    """`created_at` 是 epoch 秒（Asia/Shanghai 自然日）→ `YYYY-MM-DD`。"""
    if value in (None, ""):
        return None
    try:
        stamp = int(value)
    except (TypeError, ValueError):
        return str(value)[:10]
    import datetime

    zone = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.fromtimestamp(stamp, zone).strftime("%Y-%m-%d")


def _epoch_of(day: str) -> int | None:
    """`YYYY-MM-DD`（Asia/Shanghai 的那一天 00:00）→ epoch 秒。"""
    import datetime

    try:
        year, month, date = (int(part) for part in str(day)[:10].split("-"))
        zone = datetime.timezone(datetime.timedelta(hours=8))
        return int(datetime.datetime(year, month, date, tzinfo=zone).timestamp())
    except (TypeError, ValueError):
        return None


def _row_select(kinds: list[str]) -> str:
    """结果行的投影。**跨类必须写 `kind.列`**（命令原话：裸名有歧义 ⇒ 3）。"""
    single = len(kinds) == 1
    parts, seen = [], set()
    for kind in kinds:
        for column in ROW_COLUMNS.get(kind, ("src_id",)):
            name = column if single else f"{kind}.{column}"
            if name not in seen:
                seen.add(name)
                parts.append(name)
    return ",".join(parts)


def _cross_select(kinds: list[str], columns_by_kind: dict[str, list[str]]) -> str:
    """跨类投影：**每一列都写成 `kind.列`**。

    `--select` 里的裸列名在两类里都有时命令**直接退 3**，而**不给** `--select` 时命令会退化成
    `kind / src_id / summary` 三列——页面于是整页「（这一行没有正文）」。所以跨类这一档：给每
    一类「`ROW_SELECT` 里它真有的列」+「它的正文列」，**以 `mm-profile` 的读数为准**。
    """
    parts: list[str] = []
    seen: set[str] = set()
    for kind in kinds:
        available = set(columns_by_kind.get(kind) or ROW_COLUMNS.get(kind) or ())
        wanted = [name for name in ROW_SELECT if name in available]
        wanted += [name for name in ROW_COLUMNS.get(kind, ()) if name in available]
        for column in wanted:
            name = f"{kind}.{column}"
            if name in seen:
                continue
            seen.add(name)
            parts.append(name)
    return ",".join(parts)


def _value_of(record: dict, kind: str, column: str, single: bool):
    """取一格。**`--select` 回来的列名永远是 `kind.列`**（哪怕只选了一个类，实测），
    所以先按限定名取、再退回裸名；`∅`（没有这一列）当空。"""
    value = record.get(f"{kind}.{column}")
    if value is None:
        value = record.get(column)
    return None if value in (None, "", _EMPTY_CELL) else value


def _row_view(kind: str, record: dict, kinds: list[str], names: dict[str, str]) -> dict:
    """一行 → 稿子 `rlist` 要的形状（标题 / 类型 / 作者 / 日期 / 赞数 / id / 正文）。"""
    single = len(kinds) == 1

    def pick(column):
        return _value_of(record, kind, column, single)

    src_id = pick("src_id")
    author_id = pick("author_id")
    title = " ".join(str(pick(ROW_TEXT.get(kind, "title")) or pick("excerpt") or "").split())
    # 稿子的标题是一行短句；真库里 answer/pin/comment **没有 title 列**，只有正文，
    # 所以标题 = 正文第一行。正文第一行可能上千字（实测 2000+），必须**在服务端截**：
    # 列表的 `.t1` 有 ellipsis，抽屉的 `.cw-title` 没有，不截会把抽屉挤成一片墙。
    if len(title) > 90:
        title = title[:90] + "…"
    likes = pick("voteup_count")
    if likes is None:
        likes = pick("like_count")
    if likes is None:
        likes = pick("favorite_count")
    body = pick("body_text") or pick("title") or ""
    paragraphs = [one.strip() for one in str(body).split("\n") if one.strip()]
    try:
        likes = int(likes) if likes is not None else None
    except (TypeError, ValueError):
        likes = None
    return {"kind": kind, "cls": TYPE_BY.get(kind, {}).get("cls", ""),
            "typeLabel": TYPE_BY.get(kind, {}).get("label", kind),
            "src_id": src_id, "title": title, "author_id": author_id,
            "author": names.get(str(author_id)) if author_id is not None else None,
            "date": _date_of(pick("created_at")), "likes": likes,
            "paragraphs": paragraphs,
            "question_id": pick("question_id") or pick("answer_id"),
            "state": pick("state")}


def _kind_of_row(record: dict, kinds: list[str]) -> str:
    """跨类查询的行没有 `kind` 列 ⇒ 看**哪一类的 `src_id` 有值**。"""
    if record.get("kind"):
        return str(record["kind"])
    for kind in kinds:
        if _value_of(record, kind, "src_id", False) is not None:
            return kind
    return kinds[0]


def _author_clause(ids: list[str]) -> str:
    return "author_id in [" + ", ".join(_quote(one) for one in ids) + "]"


def _quote(value) -> str:
    """谓词语言的字符串字面量：没有转义语法，所以先**限定字符集**再拼。"""
    text = str(value)
    return f"'{text}'" if _SAFE_KEY.match(text) else "'" + text.replace("'", "") + "'"


def _user_predicate(item: dict) -> str:
    """人群那一档 → **user 表上**的谓词（`gender` 是数值列，字面量不能加引号）。"""
    field = str(item.get("k") or "")
    op = item.get("op")
    if field == "gender":
        value = str(item.get("v") or "")
        if value == "u":
            return "gender != 1 and gender != -1 and gender != 0"
        try:
            number = int(float(value))
        except ValueError:
            return ""
        return f"gender {'!=' if op == 'isnot' else '='} {number}"
    if field in ("is_org", "is_vip"):
        if op == "any":
            return ""
        return f"{field} = {'false' if op == 'isnot' else 'true'}"
    low, high = item.get("a"), item.get("b")
    parts = []
    if low not in (None, ""):
        parts.append(f"{field} >= {_number_text(low)}")
    if high not in (None, ""):
        parts.append(f"{field} <= {_number_text(high)}")
    return " and ".join(parts)


def _number_text(value) -> str:
    try:
        return str(int(float(str(value).strip())))
    except ValueError:
        return "0"


def _author_ids_where(run, base: list[str], predicate: str,
                      label: str) -> tuple[str | None, str | None]:
    """人群条件 → `author_id in [...]`（解不出来就把命令的原话交回去）。"""
    if not predicate:
        return None, None
    code, document, text = _json_of(
        run, ["mm-relational", "--json", *base, "--kind", "user", "--where", predicate,
              "--limit", str(WHERE_KEY_LIMIT + 1), "--select", "src_id"])
    if code != 0:
        return None, f"{label}：`--kind user --where \"{predicate}\"` 失败：{text}"
    ids = [str(row.get("src_id")) for row in _paired(document)
           if row.get("src_id") is not None]
    if not ids:
        return None, f"{label}：这个属性条件下一位作者都没有命中"
    if len(ids) > WHERE_KEY_LIMIT:
        return None, (f"{label}：命中 {len(ids)} 位作者的属性，超过一条 `--where` 塞得下的"
                      f"上限 {WHERE_KEY_LIMIT}（32 位主码 × N 会撞命令行长度上限）——"
                      f"先缩小范围（勾少几类、或加一个时间条件）再来")
    return _author_clause(ids), None


def _graph_clause(run, base: list[str], seed: str, hops: int,
                  direction: str) -> tuple[str | None, str | None, int | None]:
    """关系条件：`mm-graph --seed … --hops … --direction …` → `author_id in [...]`。"""
    code, document, text = _json_of(
        run, ["mm-graph", "--json", *base, "--seed", seed,
              "--hops", str(max(1, min(3, int(hops)))), "--direction", direction])
    if code != 0:
        return None, f"关系条件：`mm-graph --seed {seed} --hops {hops}` 失败：{text}", None
    ids: list[str] = []
    for row in _paired(document):
        for key in ("src_id", "author_id", "seed", "id"):
            if row.get(key) is not None:
                ids.append(str(row[key]))
                break
    if seed not in ids:
        ids.append(seed)
    ids = sorted(set(ids))
    if len(ids) > WHERE_KEY_LIMIT:
        return None, (f"关系条件：这次展开 {len(ids)} 人，超过一条 `--where` 塞得下的上限 "
                      f"{WHERE_KEY_LIMIT}——把跳数降到 1 再来"), len(ids)
    return _author_clause(ids), None, len(ids)


def _flag_filters(base: list[str], *, kinds: list[str], where: str | None,
                  since: str | None, until: str | None, authors: list[str],
                  defects: list[str]) -> list[str]:
    """把"能在旗标形态里表达"的那几条条件合成一条 mm-relational 的 argv。"""
    parts = []
    if where:
        parts.append(f"({where})" if " or " in where else where)
    if authors:
        parts.append(_author_clause(authors))
    argv = ["mm-relational", "--json", *base, "--kind", *kinds]
    if parts:
        argv += ["--where", " and ".join(parts)]
    if since:
        argv += ["--since", since]
    if until:
        argv += ["--until", until]
    for code in defects:
        argv += ["--defect", code]
    return argv


def _run_rows(run, base: list[str], *, kinds: list[str], where, since, until, authors,
              defects: list[str], similar: str | None, threshold: float | None,
              limit: int, offset: int, random: bool, names: dict[str, str]) -> dict:
    """结果行：有语义条件走**语句形态**（每个类一条），否则旗标形态一条命令。"""
    import re
    import time

    if similar:
        if defects:
            return {"rows": [], "matched": 0, "returned": 0, "scanned": None, "index": None,
                    "ms": 0, "error": "语义条件与缺陷筛选是**互斥的两条命令形态**："
                                     "`--statement` 不能与 `--defect` 同时给；先去掉一个",
                    "statement": None, "window": None, "document": None,
                    "kinds": list(kinds), "dropped": []}
        return _semantic_rows(run, base, kinds=kinds, where=where, since=since, until=until,
                              authors=authors, seed=similar, threshold=threshold,
                              limit=limit, names=names)

    started = time.monotonic()
    kinds = list(kinds)
    dropped: list[dict] = []
    while True:
        argv = _flag_filters(base, kinds=kinds, where=where, since=since, until=until,
                             authors=authors, defects=defects)
        if random:
            argv += ["--random", str(max(1, limit))]
        else:
            argv += ["--limit", str(max(0, limit)), "--offset", str(max(0, offset))]
        argv += ["--select", _row_select(kinds)]
        code, out, err = run(argv)
        text = (err.strip() or out.strip())
        if code == 0 or len(kinds) <= 1:
            break
        # **有些 kind 没有关系表**（这份库是 `comment`）：只要谓词一进来，规划器就
        # 查不了它（命令原话见 `reason`）。这不是我们能补的，也不该让整条查询红掉——
        # 把这一类**排除掉并逐条记下来**（页面照实写"哪一类不参与"），重试一次。
        missing = re.search(r"`([a-z_]+)` 在 `relational\.schema` 里没有对应的表", text)
        if not missing or missing.group(1) not in kinds:
            break
        dropped.append({"kind": missing.group(1), "reason": text})
        kinds = [name for name in kinds if name != missing.group(1)]

    document = _json_out(out) if code == 0 else None
    readings = (document or {}).get("readings") or {}
    records = _paired(document)
    if len(kinds) == 1:
        rows = [_row_view(kinds[0], record, kinds, names) for record in records]
    else:
        rows = [_row_view(_kind_of_row(record, kinds), record, kinds, names)
                for record in records]
    return {"rows": rows[:limit], "kinds": kinds, "dropped": dropped,
            "matched": int(readings.get("matched") or readings.get("total") or 0),
            "returned": int(readings.get("returned") or len(records)),
            "scanned": readings.get("scanned"), "index": readings.get("index"),
            "ms": round((time.monotonic() - started) * 1000),
            "error": None if code == 0 else text,
            "statement": None, "window": None, "document": document,
            "argv": " ".join(argv)}


def _semantic_rows(run, base: list[str], *, kinds: list[str], where, since, until,
                   authors: list[str], seed: str, threshold: float | None, limit: int,
                   names: dict[str, str]) -> dict:
    """语义条件：**每个类一条 `--statement`**（语句形态只认一个 kind）。

    命令面的事实（实测）：`--statement` 与 `--kind/--where/--since` 互斥（"两个条件源
    会引出谁覆盖谁的规则"），所以日期/谓词要写进语句里；`SIMILAR` 只有 `TOP n`、
    **没有阈值形态** ⇒ 阈值在 `TOP` 窗口上按 `score` 筛（写在 `window` 里）。
    """
    import time

    started = time.monotonic()
    window = max(1, min(int(limit), 200))
    extra = []
    if where:
        # **一律不加括号**：语句形态的 `WHERE` 语法里**没有括号**——实测
        # `WHERE (voteup_count > 100) SIMILAR …` 报「第 18 个字符 `(` 不认识」，
        # 而 `WHERE voteup_count > 100 and created_at >= …` 正常（`and` / `or` / `not`
        # 都认）。这一屏的 `where` 是若干项的合取，本身就是最高优先级的 `and`；
        # 加括号只会让整条语句解析失败。传进来的 `where` 常是"每个条件一层括号 + and
        # 串起来"，所以先逐子句剥掉再拼（`_paren_free_where`）。
        extra.append(_paren_free_where(where))
    if authors:
        extra.append(_author_clause(authors))
    if since and _epoch_of(since) is not None:
        extra.append(f"created_at >= {_epoch_of(since)}")
    if until and _epoch_of(until) is not None:
        extra.append(f"created_at <= {_epoch_of(until)}")
    body = " and ".join(extra)
    rows: list[dict] = []
    errors: list[str] = []
    statement = None
    for kind in kinds:
        text, error = _similar_statement(kind, body or None, _row_select([kind]), seed, window)
        if error:
            errors.append(error)
            continue
        statement = text
        code, out, err = run(["mm-relational", "--json", *base, "--statement", text])
        if code != 0:
            errors.append(err.strip() or out.strip())
            continue
        document = _json_out(out)
        for record in _paired(document):
            row = _row_view(kind, record, [kind], names)
            row["score"] = record.get("score")
            if threshold is not None and row.get("score") is not None:
                if float(row["score"]) < float(threshold):
                    continue
            rows.append(row)
    rows.sort(key=lambda one: -(float(one.get("score") or 0)))
    return {"rows": rows[:limit], "matched": len(rows), "returned": len(rows),
            "scanned": None, "index": "idx-vec-hnsw",
            "ms": round((time.monotonic() - started) * 1000),
            "error": "；".join(errors) if errors else None, "statement": statement,
            "window": (f"SIMILAR 只有 `TOP {window}`、没有阈值形态 ⇒ 这一条是 TOP 窗口内 "
                       f"score ≥ {float(threshold):.2f} 的行数" if threshold is not None
                       else None),
            "document": None, "argv": None}


def _facets(run, base: list[str], *, kinds: list[str], live_kinds: list[str], where,
            since, until, authors: list[str], names: dict[str, str]) -> dict:
    """左栏三条分面：**各自略去自己那一维的条件**（稿子的 `skipRow`）。

    * 类型：按 `kind` 分组，**类别勾选不影响**各条自己的数（稿子 `hitScale('cls')`）
    * 年份：按 `@year` 分组，**不带** since/until（否则别的年份全是 0，点不动）
    * 作者：按 `author_id` 分组，**不带** author 条件
    """
    out: dict = {"types": [], "years": [], "authors": [], "error": None}

    def agg(by: str, facet_kinds: list[str], *, with_time: bool,
            with_author: bool) -> list[dict]:
        nonlocal out
        argv = ["mm-agg", "--json", *base, "--kind", *facet_kinds, "--by", by,
                "--top", "1000"]
        parts = [where] if where else []
        if with_author and authors:
            parts.append(_author_clause(authors))
        if parts:
            argv += ["--where", " and ".join(parts)]
        if with_time and since:
            argv += ["--since", since]
        if with_time and until:
            argv += ["--until", until]
        code, document, text = _json_of(run, argv)
        if code != 0:
            out["error"] = out["error"] or text
            return []
        return list((document or {}).get("groups") or [])

    for group in agg("kind", live_kinds, with_time=True, with_author=True):
        key = (group.get("key") or {}).get("kind")
        if key is None:
            continue
        out["types"].append({"kind": str(key),
                             "label": TYPE_BY.get(str(key), {}).get("label", str(key)),
                             "count": int(group.get("count") or 0)})
    # **顺序照稿子 `CLASS_ORDER`**（回答 / 文章 / 想法 / 评论 / 问题），不是按计数排——
    # `mm-agg` 的 JSON 是"计数降序"，直接画会变成 回答 / 问题 / 想法 / 文章 / 评论。
    out["types"].sort(key=lambda one: CLASS_ORDER.index(one["kind"])
                      if one["kind"] in CLASS_ORDER else len(CLASS_ORDER))
    for group in agg("@year", kinds, with_time=False, with_author=True):
        out["years"].append({"year": (group.get("key") or {}).get("@year"),
                             "count": int(group.get("count") or 0)})
    author_rows = []
    for group in agg("author_id", kinds, with_time=True, with_author=False):
        author_id = (group.get("key") or {}).get("author_id")
        if author_id is None:
            continue
        author_rows.append({"id": str(author_id),
                            "name": names.get(str(author_id)) or str(author_id),
                            "count": int(group.get("count") or 0)})
    author_rows.sort(key=lambda one: (-one["count"], one["id"]))
    out["authors"] = author_rows[:AUTHOR_FACET_TOP]
    out["author_total"] = len(author_rows)
    return out


#: 分组 / 月桶的度量：稿子的 `count` / `avgVote` / `median` → 命令的 `--measure`。
MEASURE_FLAGS = {"count": "count", "avgVote": "mean:voteup_count",
                 "median": "p50:voteup_count"}
GROUP_DIMENSIONS = {"author": "author_id", "year": "@year", "kind": "kind"}


def _aggregate(run, base: list[str], *, kinds: list[str], where, since, until,
               authors: list[str], compute: str, group_by: str,
               measure: str) -> dict:
    """「算」那一档：分组 / 月桶 / 聚类（**只报组数**，结果列表仍是平铺行）。

    `group` / `month` → `mm-agg`；`cluster` → `mm-events`：候选超过 5000 时它带**原话**拒绝
    （O(n²) 相似度图），那一刻页面照原话写「为什么没有组数」，不画一个假的 3–5 组。
    """
    if compute == "none":
        return {"groups": 0, "error": None, "command": None, "detail": None,
                "dimension": None, "measure": None}
    if compute == "cluster":
        argv = ["mm-events", "--json", *base, "--kind", *kinds]
        code, out, err = run(argv)
        document = _json_out(out) if code == 0 else None
        events = (document or {}).get("events") or (document or {}).get("clusters") or []
        return {"groups": len(events) if code == 0 else 0,
                "error": None if code == 0 else (err.strip() or out.strip()),
                "command": "mm-events --json --kind " + " ".join(kinds),
                "detail": (document or {}).get("readings"),
                "dimension": None, "measure": None}
    dimension = "@month" if compute == "month" else GROUP_DIMENSIONS.get(group_by, "author_id")
    flag = MEASURE_FLAGS.get(measure, "count")
    argv = ["mm-agg", "--json", *base, "--kind", *kinds, "--by", dimension,
            "--measure", flag, "--top", "1000"]
    parts = [where] if where else []
    if authors:
        parts.append(_author_clause(authors))
    if parts:
        argv += ["--where", " and ".join(parts)]
    if since:
        argv += ["--since", since]
    if until:
        argv += ["--until", until]
    code, document, text = _json_of(run, argv)
    groups = list((document or {}).get("groups") or []) if code == 0 else []
    return {"groups": len(groups), "error": None if code == 0 else text,
            "command": " ".join(argv), "detail": None,
            "dimension": dimension, "measure": flag}


def _semantic_only_hits(run, base: list[str], kinds: list[str], seed: str,
                        threshold: float | None) -> tuple[int | None, float | None]:
    """**只带这一条语义条件**时的 (命中数, 最高相似度)。

    它就是「去掉别的条件、只留这条语义」跑一遍的条数（N = 勾了几个类）。最高分**跟着库的向量
    模型走**：`HashingEmbedding` 上余弦挤在 0.2–0.4 ⇒ 任何 ≥0.5 的阈值都会「一条都没有」，
    `BgeEmbedding` 之后能到 0.5–0.7 ⇒ 这句话不要写成固定值。
    """
    text = str(seed or "").strip()
    if not text:
        return None, None
    window = 200
    total = 0
    failure = False
    best: float | None = None
    for kind in kinds:
        statement, error = _similar_statement(kind, None, _row_select([kind]), text, window)
        if error:
            failure = True
            continue
        code, out, _err = run(["mm-relational", "--json", *base, "--statement", statement])
        if code != 0:
            failure = True
            continue
        document = _json_out(out)
        for record in _paired(document):
            score = record.get("score")
            if score is None:
                continue
            value = float(score)
            best = value if best is None else max(best, value)
            if threshold is not None and value < float(threshold):
                continue
            total += 1
    if failure and total == 0:
        return None, best
    return total, best


def mainlib_history(run, base: list[str], kind: str, src_id: str) -> dict:
    """抽屉里那一格「版本」：`mm-history <kind> <src_id>` 的版本序列。

    稿子写的是「共 1 个 · 你看的是 #1」——**这个数得是真的**，所以抽屉打开时补一次
    这条读命令（只在点开时跑，不在首屏跑 50 次）。`committed_at` 是入库时间（观测）。
    """
    code, out, err = run(["mm-history", "--json", *base, str(kind), str(src_id)])
    document = _json_out(out) if code == 0 else None
    versions = list((document or {}).get("versions") or [])
    live = [item for item in versions if item.get("dead_seq") in (None, "")]
    return {"screen": "mainlib-history", "kind": kind, "src_id": src_id,
            "versions": versions, "live": live[-1] if live else None,
            "observed_at": _date_of((live[-1] or {}).get("committed_at")) if live else None,
            "error": None if code == 0 else (err.strip() or out.strip())}


def _empty_library(info, stats, info_code, info_text, stats_code, stats_text,
                   live: dict, live_kinds_all: list[str]) -> dict:
    """**空库**的载荷：形状与有数据时完全一样，只是每一块都没有数。

    为什么单独一条路：`mm-relational` 不给 `--kind` 会退 3（argparse 的
    "expected at least one argument"），而空库是完全合法的状态——把参数错误当成
    "查询失败"会让页面红着，读起来像库坏了。所以这里**不跑查询**，直接交 0 行。
    """
    return {
        "screen": "mainlib", "info": info, "stats": _slim_stats(stats), "empty": True,
        "query": {"kind": None, "kinds": live_kinds_all, "selected": [],
                  "where": None, "since": None, "until": None, "authors": [], "defects": [],
                  "similar": None, "threshold": None, "rel": None,
                  "compute": "none", "groupBy": "author", "measure": "count",
                  "random": False, "limit": 50, "offset": 0, "code": 0,
                  "document": None, "table": {"columns": [], "rows": []}, "rows": [],
                  "total": 0, "returned": 0, "scanned": 0, "index": None, "ms": 0,
                  "statement": None, "window": None, "error": None, "groups": 0,
                  "aggregate": {"groups": 0, "error": None, "command": None,
                                "detail": None, "dimension": None, "measure": None},
                  "facetError": None, "semHits": {}},
        "facets": {"types": [], "years": [], "authors": [], "error": None},
        "summary": {"store_id": (info or {}).get("store_id"), "head": (info or {}).get("head"),
                    "observed_at": _observed_time(stats), "indexes": (info or {}).get("indexes"),
                    "embedding": (info or {}).get("embedding"),
                    "vector_dim": (info or {}).get("vector_dim"),
                    "live": live, "live_total": sum(int(value) for value in live.values()),
                    "content_live": 0, "users": int(live.get("user") or 0),
                    "defects": (info or {}).get("defects") or {},
                    "edges": (stats or {}).get("edges"), "nodes": (stats or {}).get("nodes"),
                    "vector_rows": (stats or {}).get("vector_rows"),
                    "vector_live": (stats or {}).get("vector_live"),
                    "vector_dead": (stats or {}).get("vector_dead"),
                    "version_index_size": (stats or {}).get("version_index_size"),
                    "commits": len((stats or {}).get("commits") or [])},
        "errors": {"mm-info": None if info_code == 0 else info_text,
                   "mm-stats": None if stats_code == 0 else stats_text},
        "dash": {"time": {"months": [], "max": 0, "total": 0, "error": None,
                          "commits": [], "observed_at": _observed_time(stats)},
                 "lorenz": {"points": [], "authors": 0, "total": 0, "top1": None,
                            "error": None},
                 "degree": {"bins": [], "isolated": None, "nodes": None, "max_degree": None,
                            "in_distribution": None, "largest": None, "largest_ratio": None,
                            "groups": None, "average": None, "edges": None, "error": None},
                 "workspaces": {"items": [], "admin": False, "count": 0, "private": 0,
                                "public": 0, "average": 0, "max": 0, "error": None,
                                "command": None},
                 "integrity": {"cells": [], "stale_note": None},
                 "compose": {"segments": [], "tail": "‹ 库里还没有内容"},
                 "authors": [], "questions": [], "picker_authors": []},
        "builder": {"columns": _field_columns([], {}), "kinds": live_kinds_all,
                    "profiles": {}, "measures": ["count", "avgVote", "median"]},
        "disabled": _screen_disabled(),
    }


def _screen_disabled() -> list[dict]:
    """这一屏做不了的事（原因都指到真实缺口；`B-` / `N-` 是审计里的编号）。"""
    return _disabled(["provenance", "naming", "undo", "role_change", "last_checkup",
                      "constant_columns"])


def _row_table(rows: list[dict]) -> dict:
    """`query.table`：`kind` / `src_id` + 一行标题 + 一行元信息（B-3 的身份列）。"""
    columns = ["kind", "src_id", "title", "author", "date", "likes"] if rows else []
    return {"columns": columns,
            "rows": [{"kind": row["kind"], "src_id": row["src_id"], "title": row["title"],
                      "author": row["author"], "date": row["date"], "likes": row["likes"]}
                     for row in rows]}


def _selected_kinds(kinds: list[str] | None, kind: str | None,
                    live_kinds: list[str]) -> list[str]:
    """这次查哪几类：显式 `kinds` 优先，否则全部内容类；`kind=` 是旧的单选入口。"""
    selected = [name for name in (kinds or []) if name in live_kinds]
    if not selected:
        selected = live_kinds[:]
    if kind and kind in selected and len(selected) > 1:
        # 兼容旧调用（`kind=` 单选）
        selected = [kind]
    return selected


def _conditions_of(run, base: list[str], where: str | None, rel: str | None,
                   user_conditions: list[dict] | None
                   ) -> tuple[str | None, dict | None, list[str]]:
    """面板条件 → **行条件**：`rel` 走 `mm-graph`、`user_conditions` 走 user 表。

    两者都先解成**作者集合**（`--where` 是行条件，跨表筛不过去——实测原文见
    `_author_ids_where`），再与调用方给的 `where` 用 `and` 串起来。
    """
    # —— 关系条件：先把人解出来，再当作者条件用（`mm-graph`）——
    relation = None
    if rel:
        seed, _, tail = str(rel).partition(":")
        hops_text, _, direction = tail.partition(":")
        clause, error, total = _graph_clause(run, base, seed, int(hops_text or 2),
                                             direction or "out")
        relation = {"seed": seed, "hops": int(hops_text or 2), "dir": direction or "out",
                    "total": total, "error": error}
        if clause and not error:
            where = f"({where}) and {clause}" if where else clause

    # —— 人群条件：user 表上的属性先解成作者集合 ——
    user_errors: list[str] = []
    for item in user_conditions or []:
        clause, error = _author_ids_where(run, base, _user_predicate(item),
                                          f"「{item.get('k')}」条件")
        if error:
            user_errors.append(error)
        elif clause:
            where = f"({where}) and {clause}" if where else clause
    return where, relation, user_errors


def _dash_of(run, base: list[str], info: dict | None, stats: dict | None,
             profiles: dict, live: dict, live_kinds: list[str],
             names: dict[str, str]) -> dict:
    """仪表盘四块 + 构成条 + 作者/问题挑选器（每一块都是命令自己的数）。"""
    return {
        "time": dict(_months(run, base, live_kinds),
                     commits=[{"seq": item.get("seq"), "at": item.get("committed_at"),
                               "date": _date_of(item.get("committed_at"))}
                              for item in (stats or {}).get("commits") or []],
                     observed_at=_observed_time(stats)),
        "lorenz": _lorenz(run, base, live_kinds),
        "degree": _degree(run, base),
        "workspaces": _workspaces(run, base),
        "integrity": _integrity(run, base, info or {}, profiles),
        "compose": _compose(live),
        "authors": _authors_of(run, base, live_kinds, names, limit=AUTHOR_FACET_TOP),
        "questions": _questions_of(run, base),
        "picker_authors": _authors_of(run, base, live_kinds, names, limit=None),
    }


def _document_of(rows_result: dict, selected: list[str]):
    """兼容面：`query.document` 收成**默认投影**（`src_id` + 正文两列、数组行）的形态。

    旧接口与测试拿它跟"同一条命令不加 `--select`"的输出对拍。这不是第二条数据源：
    同一个 document 按默认投影取列，行序与条数都一样。
    """
    document = rows_result.get("document")
    if document is not None and len(selected) == 1:
        plain = [[_value_of(record, selected[0], "src_id", True),
                  _value_of(record, selected[0], "body_text", True)]
                 for record in _paired(document)]
        document = dict(document, columns=["src_id", "body_text"], rows=plain)
    return document


def _summary_of(info: dict | None, stats: dict | None, live: dict,
                content_live: int) -> dict:
    """页头汇总：库身份 + 版本号 + 活行构成 + 图的规模（全部来自 `mm-info` / `mm-stats`）。"""
    return {
        "store_id": (info or {}).get("store_id"),
        "head": (info or {}).get("head"),
        "observed_at": _observed_time(stats),
        "next_seq": (info or {}).get("next_seq"),
        "indexes": (info or {}).get("indexes"),
        "embedding": (info or {}).get("embedding"),
        "vector_dim": (info or {}).get("vector_dim"),
        "live": live,
        "live_total": sum(int(value) for value in live.values()) if live else 0,
        "content_live": content_live,
        "users": int(live.get("user") or 0),
        "defects": (info or {}).get("defects") or {},
        "edges": (stats or {}).get("edges"),
        "nodes": (stats or {}).get("nodes"),
        "vector_rows": (stats or {}).get("vector_rows"),
        "vector_live": (stats or {}).get("vector_live"),
        "vector_dead": (stats or {}).get("vector_dead"),
        "version_index_size": (stats or {}).get("version_index_size"),
        "commits": len((stats or {}).get("commits") or []),
    }


def mainlib(run, base: list[str], *, kinds: list[str] | None = None,
            where: str | None = None, since: str | None = None, until: str | None = None,
            authors: list[str] | None = None, defects: list[str] | None = None,
            similar: str | None = None, threshold: float | None = None,
            rel: str | None = None, user_conditions: list[dict] | None = None,
            compute: str = "none", group_by: str = "author", measure: str = "count",
            random: bool = False, limit: int = 50, offset: int = 0,
            facets: bool = True, kind: str | None = None,
            select: str | None = None, view: str | None = None,
            semhits: bool = False) -> dict:
    """② 总库：仪表盘四块 + 条件面板 + 结果表（**一个请求给全**）。

    四块图 + 构成条 + 结果行是**同一屏、同一时刻**的读数：拆成 6 个请求会出现「图 A 已经是新提
    交、图 B 还是旧提交」的撕裂，而 `run()` 按 `(argv, 库指纹)` 缓存，真正重跑的只有变了几条条件
    的那条命令。面板上的条件在前端编成**能在旗标形态里表达**的那几样，剩下两件在这里解：`rel` 走
    `mm-graph` 解成作者集合、`user_conditions` 走 user 表解成作者集合（`--where` 是行条件，跨表筛
    不过去）。
    """
    info_code, info, info_text = _json_of(run, ["mm-info", "--json", *base])
    stats_code, stats, _stats_text = _json_of(run, ["mm-stats", "--json", *base])
    live = (info or {}).get("live") or {}
    # `query.kinds` 是**库里有活行的全部类**（含 `user`）：它是"这个库有哪些 kind"
    # 这份读数，不是"这次查了哪几类"（后者在 `query.selected`）。
    live_kinds_all = [name for name, count in live.items() if int(count or 0) > 0]
    # 四块图 + 构成条只画**内容**五类（`user` 不是内容，稿子的五段里也没有它）。
    live_kinds = [name for name in CLASS_ORDER if int(live.get(name) or 0) > 0]

    selected = _selected_kinds(kinds, kind, live_kinds)

    if not selected:
        # **全空库**：一个内容活行都没有。这不是错误（空库合法），但也查不了——
        # `mm-relational` 不给 `--kind` 会退 3（argparse：`--kind` 至少要一个值）。
        # 所以照"0 行 + code 0"交回，页面画空态的那一行字。
        return _empty_library(info, stats, info_code, info_text, stats_code, _stats_text,
                              live, live_kinds_all)

    profiles = _profiles(run, base, live_kinds)
    names = _name_map(run, base, (info or {}).get("store_id"), (info or {}).get("head"))

    where, relation, user_errors = _conditions_of(run, base, where, rel, user_conditions)

    rows_result = _run_rows(run, base, kinds=selected, where=where, since=since, until=until,
                            authors=list(authors or []), defects=list(defects or []),
                            similar=similar, threshold=threshold, limit=limit, offset=offset,
                            random=random, names=names)
    if user_errors:
        rows_result["error"] = "；".join(user_errors + ([rows_result["error"]]
                                                        if rows_result["error"] else []))

    # **被关系规划器拒掉的类**（这份库是 `comment`）：结果行已经把它们排除了，
    # "算"与分面也要用同一份 kinds，否则会出现"结果集是 4 类、分面按 5 类算"的口径差。
    effective = rows_result.get("kinds") or selected
    aggregation = _aggregate(run, base, kinds=effective, where=where, since=since,
                             until=until, authors=list(authors or []), compute=compute,
                             group_by=group_by, measure=measure)
    facet_data = (_facets(run, base, kinds=effective, live_kinds=live_kinds, where=where,
                          since=since, until=until, authors=list(authors or []), names=names)
                  if facets else {"types": [], "years": [], "authors": [], "error": None})

    dash = _dash_of(run, base, info, stats, profiles, live, live_kinds, names)

    document = _document_of(rows_result, selected)

    content_live = sum(int(live.get(name) or 0) for name in live_kinds)
    # 面板上「这一条约 N 条」与「本库最高分」：一次 `mm-relational --statement` 扫描
    # 同时给出（`_semantic_only_hits` 返回值里两样都有），只在 `semhits=1` 时跑。
    semantic_hits, semantic_max = (_semantic_only_hits(run, base, effective, str(similar),
                                                       threshold)
                                   if (semhits and similar) else (None, None))
    return {
        "screen": "mainlib",
        "info": info,
        "stats": _slim_stats(stats),
        "query": {
            "kind": selected[0] if selected else None,
            "kinds": live_kinds_all,
            "selected": selected,
            "used": effective,
            "dropped": rows_result.get("dropped") or [],
            "where": where, "since": since, "until": until,
            "authors": list(authors or []), "defects": list(defects or []),
            "similar": similar, "threshold": threshold, "rel": relation,
            "compute": compute, "groupBy": group_by, "measure": measure,
            "random": bool(random), "limit": int(limit), "offset": int(offset),
            "code": 0 if rows_result["error"] is None else 3,
            "document": document,
            "table": _row_table(rows_result["rows"]),
            "rows": rows_result["rows"],
            "total": rows_result["matched"], "returned": rows_result["returned"],
            "scanned": rows_result["scanned"], "index": rows_result["index"],
            "ms": rows_result["ms"], "statement": rows_result["statement"],
            "window": rows_result["window"], "error": rows_result["error"],
            "groups": aggregation["groups"], "aggregate": aggregation,
            "facetError": facet_data["error"],
            # 面板上「· 这一条约 N 条」：**只带这一条语义条件**时的条数。
            # 只在面板里真有语义条件时才算（`semhits=1`），否则白跑 N 条命令。
            "semHits": ({str(similar): semantic_hits} if (semhits and similar) else {}),
            "semMax": ({str(similar): semantic_max} if (semhits and similar) else {}),
        },
        "facets": facet_data,
        "summary": _summary_of(info, stats, live, content_live),
        "errors": {"mm-info": None if info_code == 0 else info_text,
                   "mm-stats": None if stats_code == 0 else _stats_text},
        "dash": dash,
        "builder": {"columns": _field_columns(selected, profiles),
                    "kinds": live_kinds, "profiles": profiles,
                    "measures": ["count", "avgVote", "median"]},
        "disabled": _screen_disabled(),
    }


# ---------------------------------------------------------------- 区（最复杂的一屏）

#: 区这一屏做不了的事（§3 硬边界 + 目前命令面确实没有的）。**B-1 / B-2 / B-9 已经补上，
#: 所以不在这张表里**——拿掉了就是拿掉了。
WORKSPACE_DISABLED = {
    "provenance": DISABLED["provenance"],
    "naming": DISABLED["naming"],
    "undo": DISABLED["undo"],
    "role_change": DISABLED["role_change"],
    "last_checkup": DISABLED["last_checkup"],
    "constant_columns": DISABLED["constant_columns"],
    "cross_workspace_move": {
        "label": "移到另一个区",
        "reason": "没有这个命令：mm-ws-add / mm-ws-remove 一次只服务**一个**区，"
                  "跨区移动 = 先移出再移入（两个动作，要两步）",
    },
    "observed_time": {
        "label": "区锚（corpus_seq）",
        # 页头现在给的是**观测时间**（`mm-stats` 的最后一个提交点，D-100）。
        # 这一格说的是**区锚**：它仍然没有只读出口。
        "reason": "区锚（corpus_seq）**没有只读出口**：它只出现在 "
                  "mm-workspace --update --dry-run 里，而那是**写命令的 dry-run**。"
                  "页面加载时不调它（否则「打开页面」= 一次写权限探测）——"
                  "要看就点「检查更新」",
    },
    "export_selection": {
        "label": "导出选中",
        # 2026-11-19：**「ui 只读所以不能导出」这句已经不成立了** —— 研究台有一条受控写端点
        # （`POST /api/export`），「导出」真落文件。灰着的这一格说的是**另一件事**：「选中若干
        # 行再只导那几行」需要一套行选择机制，而这一屏没有多选。
        "reason": "「选中若干行再只导这些」需要**多选**，这一屏没有多选（点一行是打开抽屉）。"
                  "能导的有两处：总库屏的「导出」按**这次查询的条件**导、抽屉里的「导出」"
                  "按**这一条**导；两者都真落文件（`POST /api/export`，写进 "
                  "`<store 的父目录>/exports/`）",
    },
}


#: `mm-relational --json` 的哨兵："**这个 kind 没有这一列**"。它与"这一格是 NULL"是
#: 两件事（空值在 JSON 里是 `None`）。**唯一来源是 `cli.MISSING_CELL`**——写死一个字面量
#: 之后命令一改，这里会静默把"没有这一列"读成"值就是 ∅"。
_MISSING_CELL = str(getattr(cli, "MISSING_CELL", "∅"))


def _number_or_none(value):
    """`--select` 回来的一格 → `int` / `None`。`∅` 与空串都算"没有值"。"""
    if value is None:
        return None
    text = str(value)
    if text == "" or text == _MISSING_CELL:
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def _text_or_none(value):
    """`--select` 回来的一格文本 → `str` / `None`。`∅` 不是名字，不许当真名。"""
    if value is None:
        return None
    text = str(value)
    if text == "" or text == _MISSING_CELL:
        return None
    return text


def _margins_of(groups: list[dict]) -> tuple[dict, dict]:
    """`mm-agg --by author_id @year` 的**交叉组** → 两条边际（作者 / 年份）。

    每一条都是把另一维**按和拍平**得来的。两维都是 `NOT NULL` 的列，所以边际之和不小于行数——
    真少了只有一种原因：`--top` 把组截了，那由 `omitted_groups` 单独报出来，不在这里补。
    """
    authors: dict[str, int] = {}
    years: dict[str, int] = {}
    for group in groups:
        key = group.get("key") or {}
        count = int(group.get("count") or 0)
        author_id = key.get("author_id")
        if author_id is not None:
            authors[str(author_id)] = authors.get(str(author_id), 0) + count
        year = key.get("@year")
        if year is not None:
            years[str(year)] = years.get(str(year), 0) + count
    return authors, years


def _year_window(year: str, timezone: str | None) -> tuple[int, int] | None:
    """`2023` → `(这一年第一秒的 epoch, 下一年第一秒的 epoch)`；算不出就 `None`。

    ## 为什么是 epoch 秒，而不是 `--since/--until`
    这一屏取数走 `GET /api/workspace?…`，**参数表里没有它们的位置**。而谓词语言能写
    `created_at >= 1672502400 and created_at < …`：`created_at` 是 `INTEGER`，数字字面量正好对上，
    还走 `idx_answers_created`。**时区跟着载荷走、不写 +08:00**（写死偏移量的话换个库就差一天的行，
    而且差得没有声音）；`zoneinfo` 要 `tzdata`，没有就走 `None`——那一格会**灰着**并说清原因。
    """
    if timezone is None or not timezone:
        return None
    try:
        import datetime
        from zoneinfo import ZoneInfo

        zone = ZoneInfo(str(timezone))
        start = datetime.datetime(int(year), 1, 1, tzinfo=zone)
        end = datetime.datetime(int(year) + 1, 1, 1, tzinfo=zone)
    except Exception:  # noqa: BLE001 - `ZoneInfo` 找不到时区是 `ZoneInfoNotFoundError`，
        # 而它在 Windows 上就是"没有 tzdata"的常态；这里要的是"算不出来 ⇒ 灰着"，
        # 不是把整屏打成 500。返回 `None` 的那一格会在页面上带一句真原因。
        return None
    return int(start.timestamp()), int(end.timestamp())


def _order_tokens(order: str | None) -> list[str]:
    """`"-voteup_count,created_at"` → `["-voteup_count", "created_at"]`（空片丢掉）。

    `mm-relational` 的 `--order` 是**可重复**的键，先写的优先；`-` 前缀 = 降序。
    页面只送这一种形态（逗号分隔），这里只做切分、去空与字符白名单。
    """
    out = []
    for piece in str(order or "").split(","):
        token = piece.strip()
        bare = token.lstrip("-")
        if bare and bare.replace("_", "").replace("@", "").isalnum():
            out.append(token)
    return out


def _one_line(value) -> str:
    """正文压成一行（预览只放 60 字，换行会把浮层撑开）。"""
    return " ".join(str(value or "").split())


def _column_seat(columns) -> dict[str, int]:
    """`mm-relational --json` 的 `columns` 是**带类前缀**的（`answer.src_id`）：
    建索引时把全名和短名都放进去，读行时两个名字都能查。"""
    seat: dict[str, int] = {}
    for index, name in enumerate(columns or []):
        full = str(name)
        seat.setdefault(full, index)
        seat.setdefault(full.rsplit(".", 1)[-1], index)
    return seat


#: 分布页「筛选命中集」一次最多取多少 id。
#: 它**不是分页参数，而是上限**：命中多于它时 `matched_ids` 只是前这么多条，页面必须说「至少 N」
#: 而不是把截断后的数当成精确值。取 3000 的理由：再多这一屏也画不下，而 `--limit` 越大这条命令
#: 越慢；命中总数另有 `matched_total` 忠实报出。
_FILTER_MATCH_LIMIT = 3000


def _projection_points(out: str) -> list[dict]:
    """`mm-vector --all --project 2` 的一行 → 一个点（`kind src_id px py`；坏行丢掉）。"""
    points: list[dict] = []
    for line in (out or "").splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        try:
            px = float(fields[2])
            py = float(fields[3])
        except (TypeError, ValueError):
            continue
        points.append({"kind": fields[0], "src_id": fields[1], "px": px, "py": py})
    return points


def _filter_matches(run, base: list[str], kind, where: str | None,
                    points: list[dict]
                    ) -> tuple[list[str], str | None, int | None, bool]:
    """筛选命中集：`mm-vector` 没有 `--where`，所以命中集单独查一次。

    坐标仍是**全区投影**（好处：换筛选时点不跳），页面据此**淡显未命中的点**。`matched_total`
    是真实命中总数（**不受 `_FILTER_MATCH_LIMIT` 截断**），`matched_truncated` 是「这次被截断了」
    这件事本身——两者一起进载荷，页面才敢说「至少 N」。
    """
    matched_ids: list[str] = []
    filter_error = None
    matched_total = None
    matched_truncated = False
    if where and points:
        hit_code, hit_doc, hit_text = _json_of(
            run, ["mm-relational", "--json", *base, "--kind", str(kind),
                  "--where", str(where), "--select", "src_id",
                  "--limit", str(_FILTER_MATCH_LIMIT)])
        if hit_code == 0:
            hit_cols = [str(name) for name in (hit_doc or {}).get("columns") or []]
            hit_seat = _column_seat(hit_cols)
            index = hit_seat.get("src_id", 0)
            for row in (hit_doc or {}).get("rows") or []:
                if isinstance(row, list) and index < len(row) and row[index] is not None:
                    matched_ids.append(str(row[index]))
            readings = (hit_doc or {}).get("readings") or {}
            total = readings.get("matched")
            returned = readings.get("returned")
            if isinstance(total, int) and not isinstance(total, bool):
                matched_total = total
            if (isinstance(total, int) and isinstance(returned, int)
                    and not isinstance(total, bool) and not isinstance(returned, bool)):
                matched_truncated = total > returned
        else:
            filter_error = hit_text
    return matched_ids, filter_error, matched_total, matched_truncated


def _texts_of(run, base: list[str], kind, points: list[dict]
              ) -> tuple[dict[str, str], dict[str, int], str | None]:
    """预览正文：一次 `mm-relational --where "src_id in […]"` 取回全部点的前 60 字。

    顺带取回每条的 `created_at`（`stamps`）。失败时 `texts` 为空、`text_error` 带命令原文，
    页面照实说"正文没取到"，不编。
    """
    texts: dict[str, str] = {}
    stamps: dict[str, int] = {}
    text_error = None
    if points:
        ids = [str(point["src_id"]) for point in points]
        text_code, text_doc, text_text = _json_of(
            run, ["mm-relational", "--json", *base, "--kind", kind,
                  "--where", "src_id in [" + ",".join(ids) + "]",
                  "--select", "src_id,created_at,excerpt,body_text",
                  "--limit", str(len(ids) + 8)])
        if text_code == 0:
            columns = [str(name) for name in (text_doc or {}).get("columns") or []]
            seat = _column_seat(columns)

            def cell(row, name):
                index = seat.get(name)
                if index is None or index >= len(row):
                    return None
                return row[index]

            for row in (text_doc or {}).get("rows") or []:
                if not isinstance(row, list):
                    continue
                src = cell(row, "src_id")
                if src is None:
                    continue
                body = _one_line(cell(row, "excerpt") or cell(row, "body_text"))
                if body:
                    texts[str(src)] = body[:60]
                stamp = cell(row, "created_at")
                if stamp is not None:
                    try:
                        stamps[str(src)] = int(float(stamp))
                    except (TypeError, ValueError):
                        pass
        else:
            text_error = text_text
    return texts, stamps, text_error


def _projection_of(run, base: list[str], ws_id: str, kinds: list[str],
                   clusters: dict | None, where: str | None = None) -> dict:
    """分布视图的**簇地图**：`mm-vector --all --project 2` 的**真实坐标** × 同一次 `mm-events` 的成员。

    `--all` 不按相似度排序、不截断，投的是**作用域内全部活行**（以前是 `--similar … -k 600`，画的
    是「最像某句话的前 600 条」）；676 个点 / 0.8 s（实测）。簇来自**同一次** `mm-events` 调用的
    `members`：每个 `src_id` 归哪个 `event_id` 就是 `member_cluster`。**不用数组下标当簇 id**——
    阈值或作用域一变下标全变，颜色和「只看簇」都会指错。正文是一次 `mm-relational --where
    src_id in […]` 点查（766 个 id 一次 0.7 s），失败时 `texts` 空、`texts_error` 带命令原文。
    """
    kind = kinds[0] if kinds else None
    argv = ["mm-vector", *base, "--workspace", ws_id, "--kind", kind,
            "--all", "--project", "2"]
    code, out, err = run(argv)
    points = _projection_points(out)

    matched_ids, filter_error, matched_total, matched_truncated = _filter_matches(
        run, base, kind, where, points)

    texts, stamps, text_error = _texts_of(run, base, kind, points)

    member_cluster = (clusters or {}).get("member_cluster") or {}
    cluster_info = (clusters or {}).get("cluster_info") or {}
    for point in points:
        src = str(point["src_id"])
        key = member_cluster.get(src)
        entry = cluster_info.get(key) or {}
        point["cid"] = key
        #: 这一条自己的时间（`mm-relational` 的 `created_at`）；取不到才退到簇的起点
        point["at"] = stamps.get(src, entry.get("first"))

    # ---- 每簇摘要：条数 / 时间范围 / 代表正文（簇内最长那条）----
    groups: dict[str, dict] = {}
    for point in points:
        key = point.get("cid")
        if not key:
            continue
        bucket = groups.get(key)
        if bucket is None:
            info = cluster_info.get(key) or {}
            bucket = groups[key] = {"cid": key, "n": 0, "first": info.get("first"),
                                    "last": info.get("last"), "lead": None,
                                    "_lead": -1}
        bucket["n"] += 1
        body = texts.get(str(point["src_id"])) or ""
        if len(body) > bucket["_lead"]:
            bucket["_lead"] = len(body)
            bucket["lead"] = body
    ordered = sorted(groups.values(), key=lambda one: (-one["n"], str(one["cid"])))
    for seat, bucket in enumerate(ordered):
        bucket["num"] = seat + 1
        bucket.pop("_lead", None)

    return {
        "code": code,
        "command": " ".join(["mm-vector", "--workspace", ws_id, "--kind", str(kind),
                             "--all", "--project", "2"]),
        "similarity": (clusters or {}).get("similarity"),
        "points": points,
        #: 按点的归属重算的簇摘要（**全部**，不是前 N）：浮层、标签卡、「只看簇」都读它
        "groups": ordered,
        #: `src_id → 正文前 60 字`（预览用；取不到就是空）
        "texts": texts,
        "texts_error": text_error,
        "clusters": len(ordered),
        "total": len(points),
        #: 筛选命中集（`where` 为空时是空表 ⇒ 页面按「全部命中」处理）
        "matched_ids": matched_ids,
        #: 真实命中总数 / 是否被上限截断 / 那个上限是多少。
        #: **三个一起给**：只给 `matched_ids` 时页面无法区分"命中 3000 条"与"至少 3000 条"，
        #: 而那是个会静默错的数（T-01）。`where` 为空时三个都是 None / False。
        "matched_total": matched_total,
        "matched_truncated": matched_truncated,
        "matched_limit": _FILTER_MATCH_LIMIT if where else None,
        "filter": where,
        "filter_error": filter_error,
        "error": None if code == 0 else (err.strip() or out.strip()),
    }


def _month_of(stamp, timezone: str | None) -> str | None:
    """epoch 秒 → `YYYY-MM`（用 `mm-agg` 自报的时区；算不出就 `None`）。

    页头那一格「内容时间 2015-07 → 2024-11」的两个端点就是它：一个 `mm-agg` 的
    `min/max:created_at` 读数，不是页面自己扫一遍行。
    """
    if stamp is None:
        return None
    try:
        value = int(float(stamp))
    except (TypeError, ValueError):
        return None
    try:
        import datetime
        from zoneinfo import ZoneInfo

        moment = datetime.datetime.fromtimestamp(
            value, ZoneInfo(str(timezone)) if timezone else None)
        return moment.strftime("%Y-%m")
    except Exception:  # noqa: BLE001 - 没有 tzdata 就退到本地时区，仍是同一个月
        import datetime

        return datetime.datetime.fromtimestamp(value).strftime("%Y-%m")


def _year_of(stamp, timezone: str | None) -> str | None:
    """epoch 秒 → `YYYY`（与 `_month_of` 同一条时区口径；拿不到就是 `None`）。"""
    month = _month_of(stamp, timezone)
    return None if not month else month[:4]


def _people_of(author_counts: dict, users: dict) -> dict:
    """区里的人 = 区里内容行的 `author_id` 去重；属性来自 `user` 行。

    ## 为什么「没有内容」这一格结构性为 0
    人是从**成员行的 `author_id`** 反推的 ⇒ 进来的人必然至少有一条内容在区里。这一条要写在页面
    上，否则「没有 0」读起来像「查了，恰好 0 个」。
    `is_org` / `gender` 缺值单独数（`missing`），不当 0；`follower_count` 这份库**大多为空**
    （爬虫的 profile 请求没 `include` 它）——「空」是采集面的事实，不是这一屏没查。
    """
    org = {"1": 0, "0": 0}
    gender = {"1": 0, "-1": 0, "0": 0, "empty": 0}
    followers = {"lt1000": 0, "1000to5000": 0, "5000to10000": 0, "gte10000": 0,
                 "missing": 0}
    content = {"has": 0, "none": 0}
    #: 这一列**在库里有没有**：`--select` 对"这个 kind 没有这一列"给的是哨兵 `∅`
    #: （`cli.MISSING_CELL`），而空值是 `None`。两者混起来，"库里没有 gender 这一列"
    #: 会被读成"这些人恰好都没填性别"——那是一个看得出来的谎。
    present = {"gender": 0, "is_org": 0, "is_vip": 0, "follower_count": 0,
               "answer_count": 0}
    rows = []
    for author_id, zone_rows in author_counts.items():
        user = users.get(author_id) or {}
        found = bool(user)
        is_org = _number_or_none(user.get("is_org"))
        sex = _number_or_none(user.get("gender"))
        vip = _number_or_none(user.get("is_vip"))
        follower = _number_or_none(user.get("follower_count"))
        for key, value in (("gender", sex), ("is_org", is_org), ("is_vip", vip),
                           ("follower_count", follower),
                           ("answer_count", _number_or_none(user.get("answer_count")))):
            if value is not None:
                present[key] += 1
        if found:
            org["1" if is_org == 1 else "0"] += 1
            if sex is None:
                gender["empty"] += 1
            else:
                gender[str(sex)] = gender.get(str(sex), 0) + 1
            if follower is None:
                followers["missing"] += 1
            elif follower < 1000:
                followers["lt1000"] += 1
            elif follower < 5000:
                followers["1000to5000"] += 1
            elif follower < 10000:
                followers["5000to10000"] += 1
            else:
                followers["gte10000"] += 1
        content["has" if zone_rows > 0 else "none"] += 1
        rows.append({
            "src_id": author_id,
            "found": found,
            "name": _text_or_none(user.get("name")),
            "url_token": _text_or_none(user.get("url_token")),
            "headline": _text_or_none(user.get("headline")),
            "gender": sex,
            "is_org": is_org,
            "is_vip": vip,
            "follower_count": follower,
            "answer_count": _number_or_none(user.get("answer_count")),
            "articles_count": _number_or_none(user.get("articles_count")),
            # 这一条在区里的行数（`mm-agg` 的作者边际），不是他全库的 answer_count。
            "rows_in_zone": zone_rows,
        })
    rows.sort(key=lambda item: (-item["rows_in_zone"], str(item["name"] or ""),
                                str(item["src_id"])))
    return {
        "total": len(author_counts),
        "found": sum(1 for item in rows if item["found"]),
        #: 每一列**有值的人数**（0 = 这一列的每一格都是 `∅` 或空 → 页面据此说
        #: "这一列库里没有 / 全是空"，而不是画四个 0 的柱子冒充"查过了，0 人"）。
        "present": present,
        "rows": rows,
        "facets": {"org": org, "gender": gender, "followers": followers,
                   "content": content},
    }


# ---------------------------------------------------------------- 区：参数 → 命令
#
# 这一屏的条件**不止 `--where` 一条路**，每条落在一条**别的命令形态**上：字段/关系条件 →
# `--where`（关系是 `mm-graph` 展开成作者集合）；语义 → `--statement`；混合 → `mm-hybrid`；
# 聚类 → `mm-events`；分组 → `mm-agg`。没有一条是「灰着」的：失败就把命令的 stderr 原文带回。

#: 结果行要的列。**不带 `body_text` 全文**：一次 50 行会把载荷撑到几 MB。`excerpt` 在 schema
#: 里有、但这份库一行都没值（`mm-profile` 的 `n_present=0`），所以标题从 `body_text` 第一行取。
ROW_SELECT = ("src_id", "author_id", "question_id", "created_at", "voteup_count",
              "comment_count", "body_text",
              # `article` / `question` 的标题在** `title` 列**上（正文列是空的），
              # `user` 的"标题"是 `name`。这几列在没有它们的类里会被 `shared_columns`
              # 过滤掉，不影响别的类。
              "title", "name", "url_token")

#: 标题长度上限（**展示用**，不是数据）。稿子 `.row .ttl` 是 `nowrap` + 省略号，
#: 截断在这里做，因为把整段正文发到浏览器再让它自己截断只是白花带宽。
TITLE_CHARS = 120

#: 分组度量：稿子那三档 → `mm-agg --measure` 的表达式（`count` 是退化情形）。
MEASURES = {"count": "count", "avgVote": "mean:voteup_count", "median": "p50:voteup_count"}
MEASURE_LABELS = {"count": "条数", "avgVote": "平均赞", "median": "中位数"}

#: 稿子的分组键 → `mm-agg --by` 的维度。`month` 是稿子的第四档（「按 月分桶」）。
GROUP_DIMS = {"author": "author_id", "year": "@year", "kind": "kind", "month": "@month"}
GROUP_LABELS = {"author": "作者", "year": "年份", "kind": "类型", "month": "月份"}

#: 聚类的相似度阈值（`mm-events --similarity`）。**对稿子的一处有意偏离**：稿子默认 0.82（当年在
#: `HashingEmbedding` 上选的，那批向量无语义、余弦挤在 0.2-0.4），这里默认 **0.70**。换成
#: `BgeEmbedding` 后在**区里 676 条 answer** 上实测：0.75 → 470 单点/27 多簇团/最大团 135；
#: 0.70 → 370/30/175；0.68 → 317/34/275。0.70 与 0.68 的多簇团数并列最高，而 0.68 的最大团已
#: 涨到 275 ⇒ 取 0.70（再往下降团反而变少：那不是「更碎」，是「更糊」）。本文件不写百分比
#: 字面量（判据禁止），一律给条数。
DEFAULT_SIMILARITY = 0.70

#: `mm-events` 一次最多画几团（**展示默认值**；`--json` 本来给全部）。
CLUSTER_TOP = 24

#: 「问题」选择器最多列多少个（`mm-agg --by question_id --top` + 一次标题点查）。
#: 200 够覆盖一页 50 行里出现的问题（这份库 199 条答案挂在 ~90 个问题上）。
QUESTION_TOP = 200

#: **schema 事实**：`mm-agg --where` / `mm-relational --where` 是行条件，跨类查询要求谓词里的
#: 每一列在**每一个** `--kind` 里都存在，否则整条命令退 1。所以「分面要发哪些 kind」必须先按
#: 列筛一遍。下面这份表是 `mm-profile --kind user` / `--kind question` 的实测列清单，不是猜的。
SCHEMA_COLUMNS = {
    "user": {"src_id", "url_token", "name", "headline", "gender", "is_org", "is_vip",
             "follower_count", "answer_count", "articles_count", "voteup_count",
             "thanked_count", "detail_state", "depth", "found_via"},
    "question": {"src_id", "title", "created_at", "updated_at"},
    "__content__": {"src_id", "author_id", "question_id", "created_at", "updated_at",
                    "voteup_count", "comment_count", "body_text", "title", "url_token",
                    "name", "like_count", "favorite_count", "is_collapsed", "is_paid"},
}


def _title_of(text) -> str | None:
    """`body_text` → 一行标题（第一段非空文字，去掉 markdown 记号，截到 `TITLE_CHARS`）。

    这是**投影**不是查询：没有任何一个数从这里算出来，它只是把一列长文本收成一行，
    好让结果表能画出来。原文仍在库里，抽屉里看得到全文（`mm-relational --select body_text`）。
    """
    if text is None:
        return None
    body = str(text).replace("\r", "\n")
    for line in body.split("\n"):
        clean = line.strip().lstrip("#>*-+ \t").strip()
        if clean:
            return clean[:TITLE_CHARS] + ("…" if len(clean) > TITLE_CHARS else "")
    return None


def _rows_of_table(table: dict) -> list[dict]:
    """把 `_table` 的带身份行**再收一刀**：`body_text` 换成 `title`，列序按稿子的写法。"""
    rows = []
    for row in table.get("rows") or []:
        item = dict(row)
        body = item.pop("body_text", None)
        # `article` / `question` 有 `title` 列（正文列常常是空的）：先取正文第一行，
        # 再退到 `title` 列 —— 以前只认 `body_text`，于是文章与问题整列都是
        # 「（这一行没有正文）」，而载荷里明明带着标题。
        title = _title_of(body) or _text_or_none(item.get("title"))
        if not title:
            # `user` 行没有 `body_text`：它的「标题」就是名字。
            # 以前这里直接写 None —— 于是 `rows.table.rows[0].title` 是 null，
            # 而同一份载荷的 `columns.items` 说 `title` 有值，两处对不上（是**投影**的问题，
            # 不是数据没取到：`--kind user` 本来就没有 title 列，只是页面把它当标题位画）。
            title = _text_or_none(item.get("name"))
        item["title"] = title
        #: 抽屉里"正文（节选）"用：正文前 400 字。以前抽屉把 `titleOfRow` 又印一遍，
        #: 于是"节选"和标题一模一样（答案的标题就是正文第一行）。
        item["body_head"] = " ".join(str(body or "").split())[:400] or None
        rows.append(item)
    order = ["kind", "src_id", "title", "author_id", "created_at", "voteup_count",
             "comment_count", "question_id", "url_token", "name",
             #: 抽屉「正文（节选）」也是行上的一格：声明里就得有它，否则
             #: `table.columns` 与行键不是同一个集合（下面统一按"行里真有的"收）。
             "body_head"]
    present = {key for row in rows for key in row}
    columns = [name for name in order if name in present]
    #: 余下的列（`excerpt` / `like_count` / `score` …）**只按行里真有的补**。
    #: 以前这一格从 `table.columns` 取（`extra`）——跨类退化成 summary 时它把行里
    #: 根本没有的 `summary` 声明了出来，声明与内容两处对不上。
    columns += sorted(present - set(columns))
    return {"columns": columns, "rows": rows}


def _graph_of(run, base: list[str], seed: str, hops: int, direction: str) -> dict:
    """关系条件：`mm-graph --seed … --hops … --direction …`（**区内外的图都走**）。

    `--workspace` 的语义是「**两端都在区里**」⇒ 这个起点认识谁只剩区内那几个人（实测
    `--seed dannyw --hops 2` 三层全是 0 人，不带 `--workspace` 是 1/8/0）。稿子的这一条是
    **先展开、再报「区内 M 人」**，所以图按全库展开，交集在下面按作者算。
    """
    argv = ["mm-graph", "--json", *base, "--seed", str(seed), "--hops", str(hops),
            "--direction", direction]
    code, document, text = _json_of(run, argv)
    layers = []
    seen: dict[str, dict] = {}
    for entry in (document or {}).get("layers") or []:
        hop = int(entry.get("hop") or 0)
        nodes = []
        for node in entry.get("nodes") or []:
            item = {"src_id": node.get("src_id"), "url_token": node.get("url_token"),
                    "kind": node.get("kind")}
            nodes.append(item)
            if hop >= 1 and item["src_id"]:
                seen[str(item["src_id"])] = item
        layers.append({"hop": hop, "count": len(nodes), "nodes": nodes[:200]})
    return {
        "code": code,
        "command": " ".join(argv[:1] + ["--seed", str(seed), "--hops", str(hops),
                                        "--direction", direction, "--json"]),
        "seed": seed,
        "hops": hops,
        "dir": direction,
        "depth": (document or {}).get("depth"),
        # 展开出来的**人**（不含起点自己）：关系条件落成的就是这一批 `author_id`
        "total": len(seen),
        "author_ids": sorted(seen),
        "layers": layers,
        "error": None if code == 0 else text,
    }


NETWORK_TOP = 30
"""关系视图画多少位作者（稿子 `graphHTML`：「节点 = 作者（最多 30）」）。"""


def _flag_path(base: list[str], flag: str) -> str | None:
    """从**服务进程真实打开的那份** `base` 里取一个路径旗标（`--store` / `--app-db`）。"""
    try:
        index = base.index(flag)
    except ValueError:
        return None
    if index + 1 >= len(base):
        return None
    try:
        return os.path.abspath(base[index + 1])
    except OSError:
        return base[index + 1]


def _graph_induced_edges(run, base: list[str], ranked: list[dict]
                         ) -> tuple[int, list[list[str]], str]:
    """诱导子图（**只读**）：逐人 `mm-graph --seed <作者> --hops 1 --direction out --json`。

    口径与 `mm-graph --among NAME` 一字不差：那条命令对键集里的每个键走一跳、只留下**两端都在
    键集里**的边（`cli._graph_among` 的循环：`if neighbour not in keys: continue`）。差别只在
    **键集从哪来**——`--among` 只认 `<store>/.results/<NAME>.jsonl` 这份**制品**，而这一屏是
    **读路径**（`server.py:18-21`：读命令不写盘），不能为了画一张图先落一份制品，更不能把那制品
    **就地截断**（`--into` 造出来的东西带 manifest 指纹，截断之后 `mm-repro --check` 会判"不同"
    ——交付物就这么毁了）。

    所以键集直接来自前一条 `mm-agg --json` 的结果（`ranked` 里的 `src_id`），一跳邻居逐人问，
    入端不在**这一批 30 位**里的边照旧丢掉（"诱导"就是这一句，不是"从每个人出发各走一跳再取并"）。
    代价是 `NETWORK_TOP` 次命令换来"这一屏一个字节都不写"，那是一笔划算的账。

    返回 `(退出码, [(出端 url_token, 入端 url_token)], 错误文本)`；**0 条边是合法结果**
    （这一批人之间就是没有直接的关注边），不是错误。任何一位问不动就整体返回非 0：半份边集
    长得跟完整答案一样，那比报错更坏。
    """
    def token_of(node) -> str | None:
        """一格里的人 → `url_token`；没有就是 `None`（与 `_network_nodes` 认节点同一条口径）。"""
        token = (node or {}).get("url_token")
        return None if token is None or str(token) == "" else str(token)

    keep = {str(item["src_id"]) for item in ranked}
    pairs: list[list[str]] = []
    seen: set[tuple[str, str]] = set()
    for src_id in sorted(keep):
        code, document, text = _json_of(
            run, ["mm-graph", "--json", *base, "--seed", src_id, "--hops", "1",
                  "--direction", "out"])
        if code != 0:
            return code, [], (text or f"`mm-graph --seed {src_id} --hops 1` 没有读数")
        seed_token = None
        neighbours: list = []
        for layer in (document or {}).get("layers") or []:
            nodes = (layer or {}).get("nodes") or []
            if layer.get("hop") == 0:
                seed_token = token_of(nodes[0]) if nodes else None
            elif layer.get("hop") == 1:
                neighbours = nodes
        if seed_token is None:
            # 没有 `url_token` 的作者画不到图上（`_network_edges` 按 token 认节点）⇒ 他的边也不存在
            continue
        for node in neighbours:
            token = token_of(node)
            if token is None or (seed_token, token) in seen:
                continue
            if str((node or {}).get("src_id")) not in keep:
                # **诱导**：入端不在这 30 位里 ⇒ 这条边不属于"这批人之间的关注"
                continue
            seen.add((seed_token, token))
            pairs.append([seed_token, token])
    return 0, pairs, ""


def _ranked_authors(document: dict | None, top: int) -> list[dict]:
    """`mm-agg --by author_id` 的分组 → 条数最多的前 `top` 位作者（按 count 降序）。"""
    ranked: list[dict] = []
    for group in (document or {}).get("groups") or []:
        author_id = (group.get("key") or {}).get("author_id")
        if author_id is None:
            continue
        ranked.append({"src_id": str(author_id), "count": int(group.get("count") or 0)})
    ranked.sort(key=lambda one: (-one["count"], one["src_id"]))
    return ranked[:top]


def _network_artifact_name(ws_id: str, kind: str, document: dict | None,
                           where: str | None, top: int) -> str:
    """这份键集的**稳定名字**：`ws_id + head + 谓词 + top` 的摘要（库一动或换了筛选就是另一份）。

    ⚠️ 本视图**不写**这个名字：它只用来回答一件事——"这份键集在盘上是不是已经有一份制品了"
    （有就把名字/路径报给页面，没有就报 `None`）。名字留在读路径上只是为了**说出**制品在哪，
    不是为了造它或者裁它。
    """
    head_raw = (document or {}).get("head")
    if head_raw is None:
        store_doc = (document or {}).get("store")
        head_raw = store_doc.get("head") if isinstance(store_doc, dict) else None
    head_id = head_raw
    digest = hashlib.sha1(("|".join([str(ws_id), str(kind), str(head_id), str(where or ""),
                                      str(top)])).encode("utf-8")).hexdigest()[:10]
    return "ws_net_" + digest


def _user_profiles(run, base: list[str], ranked: list[dict], top: int) -> dict[str, dict]:
    """人名与 url_token：一次点查（`from`/`to` 是 url_token，左栏筛选要 src_id）。

    主码是 32 位 hex：谓词里必须**加引号**（`_quote` 与 `_author_clause` 同一口径），裸写会被
    解析器当成标识符切碎（实测「缺少右方括号」）。
    """
    id_code, id_doc, _id_text = _json_of(
        run, ["mm-relational", "--json", *base, "--kind", "user",
              "--where", "src_id in [" + ", ".join(_quote(item["src_id"]) for item in ranked) + "]",
              "--select", "src_id,name,url_token", "--limit", str(top + 6)])
    profiles: dict[str, dict] = {}
    if id_code == 0:
        columns = [str(one) for one in (id_doc or {}).get("columns") or []]
        seat = _column_seat(columns)
        for row in (id_doc or {}).get("rows") or []:
            if not isinstance(row, list):
                continue

            def cell(name_, row=row):
                index = seat.get(name_)
                return None if index is None or index >= len(row) else row[index]

            src = cell("src_id")
            if src is None:
                continue
            profiles[str(src)] = {"name": cell("name"), "url_token": cell("url_token")}
    return profiles


def _network_nodes(ranked: list[dict], profiles: dict[str, dict]
                   ) -> tuple[list[dict], dict[str, dict]]:
    """节点 = 作者（`mm-agg` 的 author_id + 条数）配一次点查来的名字 / url_token。"""
    by_token: dict[str, dict] = {}
    nodes: list[dict] = []
    for item in ranked:
        profile = profiles.get(item["src_id"]) or {}
        node = {"src_id": item["src_id"], "count": item["count"],
                "name": profile.get("name"), "url_token": profile.get("url_token")}
        nodes.append(node)
        if node["url_token"]:
            by_token[str(node["url_token"])] = node
    return nodes, by_token


def _network_edges(pairs: list[list[str]], by_token: dict[str, dict]) -> list[list[str]]:
    """边 = 逐人一跳回来的**真边**（`follow`），两端都在上面 `top` 位作者里。"""
    edges: list[list[str]] = []
    for left, right in pairs:
        a = by_token.get(left)
        b = by_token.get(right)
        if a is None or b is None:
            continue
        edges.append([a["src_id"], b["src_id"]])
    return edges


def _network_among_of(run, base: list[str], ws_id: str, kinds: list[str],
                      where: str | None, top: int = NETWORK_TOP) -> dict:
    """关系视图的**作者之间的关注网**：当前结果里条数最多的 `top` 位作者取**诱导子图**。

    `--seed 一个人 --hops 1` 给的是**星形**（实测 84 条边全是中心到某人），画出来是辐条；这里
    要的是"这几位**之间**的关注"：**两端都在这一批里**的边（`mm-graph --among` 的口径）。

    但 `--among` 只吃**制品**（`<store>/.results/<NAME>.jsonl`），而这一屏是**读路径**
    （`server.py:18-21`：读命令不写盘）⇒

    * 键集直接来自第一条 `mm-agg --json` 的 `--by author_id` 分组（前 `top` 位），**不落制品**；
    * 边逐人问一跳（`_graph_induced_edges`），**不落制品、更不裁制品**。

    于是 `rebuilt` 恒为 `False`（"这次是不是新落了一份制品"在这条路上永远不成立：本视图一个
    字节都不写），`artifact` / `artifact_path` 只在**盘上真的已经有**这份键集的制品时才给出名字
    与路径（那是用户自己 `--into` 落的交付物，本视图只回答"在不在"，不读它、不改它）——否则
    `None`。节点 = 作者 + 名字/url_token（一次点查）；边 = **真边**（`follow`）；点节点 → 左栏
    按 `author_id in […]` 筛。
    """
    kind = kinds[0] if kinds else "answer"

    # ---- ① 当前结果里条数最多的作者（一条 mm-agg，JSON 不被 --top 裁剪）----
    argv = ["mm-agg", "--json", *base, "--workspace", ws_id, "--kind", kind,
            "--by", "author_id", "--measure", "count"]
    if where:
        argv += ["--where", where]
    code, document, text = _json_of(run, argv)
    if code != 0:
        return {"code": code, "nodes": [], "edges": [],
                "command": " ".join(argv), "error": text}
    ranked = _ranked_authors(document, top)
    if not ranked:
        return {"code": 0, "nodes": [], "edges": [], "command": " ".join(argv),
                "nodes_total": 0, "edges_total": 0, "error": None,
                "note": "当前结果里没有作者（0 分组）"}

    # ---- ② 诱导子图（逐人一跳；**只读**，见 `_graph_induced_edges`）----
    started = time.time()
    edge_code, pairs, edge_text = _graph_induced_edges(run, base, ranked)
    elapsed = round(time.time() - started, 1)
    command = f"mm-graph --seed <作者> --hops 1 --direction out --json × {len(ranked)}"
    if edge_code != 0:
        return {"code": edge_code, "nodes": [], "edges": [],
                "command": command, "error": edge_text}

    profiles = _user_profiles(run, base, ranked, top)
    nodes, by_token = _network_nodes(ranked, profiles)
    edges = _network_edges(pairs, by_token)

    # 盘上**已经**有这份键集的制品时才报名字（只 `exists`，不打开、不写、不裁）。
    name = _network_artifact_name(ws_id, kind, document, where, top)
    store = _flag_path(base, "--store")
    target = None if store is None else os.path.join(store, ".results", name + ".jsonl")
    delivered = target is not None and os.path.exists(target)

    return {
        "code": 0,
        "command": command,
        "artifact": name if delivered else None,
        "artifact_path": target if delivered else None,
        # 读路径不写盘 ⇒ 从来没有"这次新造了一份制品"这回事。
        "rebuilt": False,
        "seconds": elapsed,
        "nodes": nodes,
        "edges": edges,
        "edges_raw": len(pairs),
        "nodes_total": len(nodes),
        "edges_total": len(edges),
        "top": top,
        "where": where,
        "error": None,
    }


def _clusters_of(run, base: list[str], ws_id: str, kinds: list[str],
                 similarity: float) -> dict:
    """聚类：`mm-events --workspace … --similarity …`（区里的成员，语义簇）。

    「事件」就是**语义簇**：两条内容的余弦 ≥ 阈值就连边、取连通分量。它只吃已存向量，所以簇
    是数据里真有的东西，不是页面编的。
    """
    argv = ["mm-events", "--json", *base, "--workspace", ws_id,
            "--similarity", f"{similarity:g}"]
    if kinds:
        argv += ["--kind", *kinds]
    code, document, text = _json_of(run, argv)
    events = []
    #: `src_id → 簇序号`（**全量**，不受 `CLUSTER_TOP` 截断）：分布视图的簇图用它给每个点
    #: 标"属于哪一团"。页面要画的是"这一批点各属哪团"，而列表只画前 `CLUSTER_TOP` 团——
    #: 两者读同一份 `mm-events`，只是截断位置不同。
    owner: dict[str, int] = {}
    #: `src_id → event_id`：簇的**稳定身份**。分布视图按它给点分组——下标不是身份，
    #: 阈值或作用域一变，下标全变（同一 `src_id` 会指到另一团）。
    member_cluster: dict[str, str] = {}
    #: `event_id → {size, first, last}`：**全部**簇（不受 `CLUSTER_TOP` 截断），
    #: 分布视图的标签卡与「只看簇」读这一份。
    cluster_info: dict[str, dict] = {}
    for index, entry in enumerate((document or {}).get("events") or []):
        event_key = entry.get("event_id")
        key = None if event_key is None else str(event_key)
        if key:
            cluster_info[key] = {"cid": key,
                                 "size": entry.get("size", len(entry.get("members") or [])),
                                 "first": entry.get("first_seen"),
                                 "last": entry.get("last_seen")}
        for member in entry.get("members") or []:
            if member.get("src_id") is not None:
                owner.setdefault(str(member.get("src_id")), index)
                if key:
                    member_cluster.setdefault(str(member.get("src_id")), key)
    for entry in ((document or {}).get("events") or [])[:CLUSTER_TOP]:
        members = entry.get("members") or []
        events.append({
            "event_id": entry.get("event_id"),
            "size": entry.get("size", len(members)),
            "first": entry.get("first_seen"),
            "last": entry.get("last_seen"),
            "members": members[:400],
            "src_ids": [str(member.get("src_id")) for member in members
                        if member.get("src_id") is not None],
        })
    return {
        "code": code,
        "command": " ".join(["mm-events", "--workspace", ws_id,
                             "--similarity", f"{similarity:g}", "--json"]),
        "similarity": similarity,
        #: `mm-events` 自己报的方法名（这份库是 `cosine-graph/connected-components`）：
        #: 页面把它照抄出来，读者就不用猜"相似度是单链还是全连接"。
        "method": (document or {}).get("method"),
        "event_count": (document or {}).get("event_count"),
        "candidate_count": (document or {}).get("candidate_count"),
        #: 命令这次**给了几个** event（`shown`）——`events` 只是**最大的前 N 个**，
        #: 不是全部。页面必须写「N 团里列出最大的 M 团」，否则读者会以为只有 M 团。
        "shown": (document or {}).get("shown"),
        #: 从 `events` 自己算的两个数（**不手写断言**）：
        #: 最大一团多少条、`events` 里有多少团只有一条。
        "largest": max([int(entry.get("size") or 0)
                        for entry in ((document or {}).get("events") or [])] or [0]),
        "single": sum(1 for entry in ((document or {}).get("events") or [])
                      if int(entry.get("size") or 0) <= 1),
        "events": events,
        "owner": owner,
        "member_cluster": member_cluster,
        "cluster_info": cluster_info,
        "error": None if code == 0 else text,
    }


def _months_of(run, base: list[str], ws_id: str, kinds: list[str],
               where: str | None, top: int = 400) -> dict:
    """时间视图的月桶：`mm-agg --by @month --measure count`（**同一个谓词**）。

    `@month` 是 `mm-agg` 自己的维度（时间列按命令自报的时区落桶），所以这张图不需要页面自己拿
    `created_at` 去分组——那会得出与命令不同的月份边界。`rows` 按月份升序，`omitted_groups`
    照 `mm-agg` 说的报出来：`--top` 截了组就要在页面上说出来。
    """
    argv = ["mm-agg", "--json", *base, "--workspace", ws_id]
    if kinds:
        argv += ["--kind", *kinds]
    if where:
        argv += ["--where", where]
    argv += ["--by", "@month", "--measure", "count", "--top", str(top)]
    code, document, text = _json_of(run, argv)
    rows = []
    for entry in (document or {}).get("groups") or []:
        key = (entry.get("key") or {}).get("@month")
        if key is None:
            continue
        rows.append({"month": str(key), "count": int(entry.get("count") or 0)})
    rows.sort(key=lambda item: item["month"])
    return {
        "code": code,
        "command": " ".join(argv),
        "rows": rows,
        "months": len(rows),
        "total": sum(item["count"] for item in rows),
        "omitted_groups": (document or {}).get("omitted_groups"),
        "timezone": (document or {}).get("timezone"),
        "error": None if code == 0 else text,
    }


def _groups_of(run, base: list[str], ws_id: str, kinds: list[str], where: str | None,
               by: str, measure: str) -> dict:
    """分组：`mm-agg --workspace … --by … --measure …`，**条件与结果行同一条 `--where`**。

    `mm-agg` 的 `--where` 是「先过滤再分组」，所以组计数之和 = 当前筛选的命中数（页面在
    `groups.rows_total` 上显示它）。上一版读的是 `members.kinds` / `facets.authors`——那是**整个
    区**的计数，于是「先筛到 77 条、再按作者分组」仍给出 199 条的分布，页面只好写一句免责。
    """
    dim = GROUP_DIMS.get(by) or "author_id"
    expression = MEASURES.get(measure) or "count"
    argv = ["mm-agg", "--json", *base, "--workspace", ws_id]
    if kinds:
        argv += ["--kind", *kinds]
    if where:
        argv += ["--where", where]
    argv += ["--by", dim, "--measure", expression, "--top", "200"]
    code, document, text = _json_of(run, argv)
    rows = []
    for group in (document or {}).get("groups") or []:
        key = group.get("key") or {}
        name = key.get(dim.split("@")[-1] if dim.startswith("@") else dim)
        if name is None:
            name = next((value for value in key.values() if value is not None), None)
        per = (group.get("per_measure") or {}).get(expression)
        if per is None:
            # `mm-agg` 的 key 就是**度量表达式原文**（`mean:voteup_count`）；取不到就退到
            # 那一组里唯一的度量——**不编一个值**。
            entries = (group.get("per_measure") or {})
            per = next(iter(entries.values())) if len(entries) == 1 else {}
        rows.append({
            "key": None if name is None else str(name),
            "count": group.get("count"),
            "share": group.get("share"),
            "value": per.get("value"),
            "n": per.get("n"),
            "missing": per.get("missing"),
            "available": per.get("available"),
        })
    return {
        "code": code,
        "command": " ".join(argv[:1] + ["--workspace", ws_id, "--by", dim,
                                        "--measure", expression]),
        "by": by,
        "dim": dim,
        "measure": measure,
        "expression": expression,
        "rows": rows,
        "shown": (document or {}).get("shown"),
        "omitted": (document or {}).get("omitted_groups"),
        # 组计数之和：它是**当前筛选**的行数（不是整个区），页面要能对着结果行核。
        "rows_total": (document or {}).get("rows"),
        "error": None if code == 0 else text,
    }


def _hybrid_of(run, base: list[str], ws_id: str, follower: str, query: str, order: str,
               k: int, min_vote: int | None = None) -> dict:
    """混合模板：`mm-hybrid --follower … --min-voteup … --query … -k … --order …`。

    `mm-hybrid` **没有 `--json`**，所以读它的**正文**：`#` 开头是备注与计划，其余是结果行；
    **不猜格式**，解析不出来的行留在 `raw` 里。`-k` 是**过滤前的名次预算**（命令原话：「区内
    成员可能不在全库 top-k 里」）⇒ k 小时「区内 0 条」是**正常结果**，命令印的那句话原样带回。
    """
    argv = ["mm-hybrid", *base, "--workspace", ws_id, "--follower", str(follower)]
    if min_vote is not None:
        argv += ["--min-voteup", str(int(min_vote))]
    argv += ["--query", str(query), "-k", str(max(1, k)), "--order", order]
    code, out, err = run(argv)
    plan = []
    rows = []
    raw = []
    for line in (out or "").splitlines():
        text = line.rstrip()
        if not text:
            continue
        if text.startswith("#") or text.startswith("计划") or text.startswith("关系侧候选") \
                or text.startswith("代价") or text.startswith("理由"):
            plan.append(text.lstrip("# ").strip())
            continue
        parts = text.split("\t")
        if len(parts) >= 2 and re.match(r"^[0-9.]+$", parts[0].strip()):
            rows.append({"score": parts[0].strip(), "src_id": parts[1].strip(),
                         "text": (parts[2] if len(parts) > 2 else "").strip()})
        else:
            raw.append(text)
    return {
        "code": code,
        "command": " ".join(["mm-hybrid", "--workspace", ws_id, "--follower", str(follower),
                             "--query", str(query), "-k", str(k), "--order", order]
                            + (["--min-voteup", str(int(min_vote))]
                               if min_vote is not None else [])),
        "order": order,
        "query": query,
        "follower": follower,
        "k": k,
        "min_vote": min_vote,
        "plan": plan,
        "rows": rows,
        "raw": raw[:6],
        "shown": len(rows),
        "error": None if code == 0 else (err.strip() or out.strip()),
    }


# workspace 的分块装配：下面这些函数把原来那段直线代码按块搬出来。
# 每一段的入参/出参都是**具名结构**（下面的 `NamedTuple`）：看签名就知道这一段拿的是
# 「区壳 / 谓词 / 请求 / 分面」里的哪一部分，不再按字母序摊成一长串位置参数。
# 命令的调用顺序、次数与拼出来的载荷键序都不变（对拍：`_scratch/simplify/pre_views/compare.py`）。


class _WsRequest(NamedTuple):
    """这一屏的请求参数——`workspace()` 的关键字参数原样一份。"""

    kind: str | None
    where: str | None
    limit: int
    similar: str | None
    statement: str | None
    hops: int | None
    seed: str | None
    direction: str
    hybrid: bool
    order: str
    query: str | None
    follower: str | None
    hybrid_k: int | None
    min_vote: int | None
    similarity: float | None
    cluster: bool
    group: str | None
    measure: str
    only: str | None
    select: str | None
    sort: str | None
    project: bool
    search: str | None
    search_kind: str | None
    search_from: str | None
    search_to: str | None
    search_mode: str | None
    facet_where_year: str | None
    facet_where_author: str | None
    #: `--net-seed` / `--net-hops` 页面仍会发，但命令面不用（见 `_ws_relations`
    #: 的注释）：留着是为了请求结构与 `workspace()` 的入参不分叉。
    net_seed: str | None
    net_hops: int | None
    sim_threshold: float | None
    #: 抽屉那一格在 `row=` 的早退分支里已经处理完；这里只为照原样带上请求。
    row: str | None
    anonymous: bool | None


class _WsZoneShell(NamedTuple):
    """区壳：`--list` / `--members` / `mm-info` 的读数 + 类与分页/排序。"""

    added_dir: str | None
    anonymous: bool
    command_tokens: list[str]
    identity: dict | None
    info0: dict | None
    items: list[dict]
    kind: str | None
    kinds: list[str]
    list_code: int
    list_text: str
    live_kinds: list[str]
    member_keys: set[tuple[str, str]]
    member_kinds: list[str]
    member_seq: dict[str, int]
    members: list[dict]
    members_code: int
    members_doc: dict | None
    members_text: str
    page_limit: int


class _WsColumnProfiles(NamedTuple):
    """逐类的列清单与逐列 `n_present`；多类时的交集也在这里算。"""

    column_present: dict[str, dict]
    columns_by_kind: dict[str, list[str]]
    profile_error: str | None
    shared_columns: list[str]


class _WsClause(NamedTuple):
    """关系条件落成的那条谓词，以及它展开出来的图。"""

    author_clause: str | None
    effective_where: str | None
    graph: dict | None


class _WsRows(NamedTuple):
    """结果行那一块：语义 / 混合 / 字段+关系三种形态的产物与读数。"""

    hybrid_result: dict | None
    hybrid_rows: list[dict]
    readings: dict
    code: int
    document: dict | None
    text: str
    semantics: dict | None


class _WsFacets(NamedTuple):
    """三条分面、区级作者边际、年份窗口，以及列缺失时的那句说明。"""

    agg_text: str
    author_counts: dict[str, int]
    #: `eligible(kinds, where)` —— `_facets_eligible` 把 `colprof` 显式绑在参数上，调用侧只当函数用。
    eligible: Any
    facet_commands: list[str]
    facet_where: str | None
    facet_where_author: str | None
    facet_where_year: str | None
    facets_note: str | None
    kind_counts: dict[str, int]
    live_counts: dict[str, int]
    ordered_authors: list[tuple[str, int]]
    timezone: str | None
    years: list[dict]
    zone_author_counts: dict[str, int]
    zone_kind_counts: dict[str, int]
    zone_kinds: list[str]
    zone_scope: str


class _WsPeople(NamedTuple):
    """人模式：作者分面（前 10 位）、点查用的键、人名单载荷与那次查询的错误。"""

    authors: list[dict]
    keys: list[str]
    payload: dict
    users_code: int
    users_text: str


class _WsColumns(NamedTuple):
    """「这一类的列」这一格：列清单与逐类的 `n_present`。"""

    columns: list[dict]
    present_by_kind: dict[str, dict[str, int]]
    profile_text: str | None


class _WsRelations(NamedTuple):
    """关系网、语义簇、投影、分组（分布 / 关系视图那几条命令）。"""

    clusters: dict | None
    groups: dict | None
    network: dict | None
    projection: dict | None


class _WsSearch(NamedTuple):
    """「加东西 · 搜索」的候选，以及那次用的语句（语义档会把它改写）。"""

    result: dict | None
    statement: str | None


class _WsTime(NamedTuple):
    """时间：页头的内容时间区间与按类的真月桶。"""

    months: dict | None
    span: dict


class _WsShellTail(NamedTuple):
    """页头读数（head / 观测时间）与「这次真算了哪几块」。"""

    can_write: bool
    computed: list[str]
    disabled_keys: list[str]
    info: dict | None
    info_code: int
    observed_at: str | None


def _ws_payload_head(shell, facets, tail, base, ws_id):
    """载荷第一段：身份、成员、总数。"""

    return {
        "screen": "workspace",
        "ws_id": ws_id,
        #: **服务进程真实打开的那两个路径**（就是 `base` 里的 `--store` / `--app-db`，
        #: 走 `os.path.abspath`）。「复制命令」用它拼出可直接粘贴的真命令——
        #: 页面**不硬编码**库路径，换一个库也不会静默拼出跑不通的命令。
        "store": _flag_path(base, "--store"),
        "app_db": _flag_path(base, "--app-db"),
        "parts": tail.computed,
        "anonymous": shell.anonymous,
        "can_write": tail.can_write,
        "identity": None if shell.identity is None else {
            "name": shell.identity.get("name"),
            "owner": shell.identity.get("owner"),
            "visibility": shell.identity.get("visibility"),
            # S-1：`--list` 的 `size` 会与 `--members` 的 `total` 分叉（`main` 区是 null）。
            # 同一屏只留**一个**来源：`--members` 的 `total`（下面 `members.total` 就是它）。
            "size": len(shell.members),
            "main": bool(shell.identity.get("main")),
        },
        "members": {
            "total": (shell.members_doc or {}).get("total", len(shell.members)),
            "alive": sum(1 for item in shell.members if item.get("alive")),
            "kinds": facets.kind_counts,
            "rows": shell.members[:200],
        },
        # 「N 条」用哪个数：区有成员行就用成员数；**`main` 没有成员行**（那是技术事实，不是「没有
        # 内容」）⇒ 退到 `mm-info` 的**内容活行数**（不含 user，稿子的「N 条」数的是内容）。
        # `users` 单列一格。两个数都出自 `mm-info --json → live`。
        "totals": {
            "content": (int((shell.members_doc or {}).get("total") or 0) if shell.members
                        else sum(count for kind, count in facets.live_counts.items()
                                 if kind != "user")),
            "all": (sum(count for kind, count in facets.live_counts.items()) if not shell.members
                    else sum(1 for item in shell.members if item.get("alive"))),
            "users": facets.live_counts.get("user", 0),
            "source": ("mm-workspace --members --json → total" if shell.members
                       else "mm-info --json → live（全库不入成员表）"),
        },
    }

def _ws_payload_rows(shell, rows, rel, clause, found, q, want, ws_id):
    """载荷第二段：结果行、关系、语义、混合、聚类、分组。"""

    return {
        "rows": {
            "code": rows.code,
            "document": rows.document,
            # 表只带画得出来的列（`body_text` 在服务端就收成一行 `title`，见 `_title_of`）。
            "table": (_rows_of_table({"columns": sorted({key for row in rows.hybrid_rows
                                                         for key in row}),
                                      "rows": rows.hybrid_rows})
                      if q.hybrid is True else _rows_of_table(_table(rows.document, shell.kind))),
            # matched 在某些查询形态下没有（例如不给 --kind）；退到 	otal，
            # 两者都没有就留 None —— **不拿 0 冒充"没有匹配"**。
            "matched": (len(rows.hybrid_rows) if q.hybrid is True
                        else rows.readings.get("matched", rows.readings.get("total"))),
            "returned": (len(rows.hybrid_rows) if q.hybrid is True
                         else rows.readings.get("returned", len(rows.hybrid_rows or []))),
            "error": None if rows.code == 0 else rows.text,
            # 这一次结果行是哪条命令给的（页面把它贴进命令预览）
            "command": (" ".join(["mm-relational", "--workspace", ws_id,
                                  "--kind", *shell.kinds]
                                 + (["--where", clause.effective_where]
                                    if clause.effective_where else [])
                                 + ["--limit", str(shell.page_limit)])
                        if not (found.statement or q.similar or q.hybrid) else None),
            #: 进命令的那条**有效谓词**（字段条件 + 关系条件落成的作者集合）
            "where": clause.effective_where,
        },
        # 关系条件：`mm-graph` 的展开结果（层 / 人 / 区内几个）
        "graph": clause.graph,
        # 关系视图的**真图**：起点 + 它的真邻居 + 真边（`mm-graph … --workspace`）
        "network": rel.network,
        # 语义条件：拼出来的语句 + 它的命中数
        "semantics": rows.semantics,
        # 混合模板：计划三行 + 结果行（`mm-hybrid` 没有 --json，正文在这里）
        "hybrid": rows.hybrid_result,
        # 聚类：`mm-events` 的语义簇
        "clusters": rel.clusters,
        # 分组：`mm-agg` 在**当前筛选**上按 author / year / kind / month 分
        "groups": rel.groups,
        # 「查哪些类」的可勾项：**区里真有成员的类**（空区退到活行名单）。
        # 局部请求（`only=` 里没有 `shell`）时这一格**没算** ⇒ 给 `None`，
        # 页面保留上一份。否则一次 `only=search` 会把「查哪些类」抹成空（真发生过）。
        "kinds": (shell.member_kinds or shell.live_kinds) if want("shell") else None,
        "classes": shell.kinds,
    }

def _ws_payload_mid(shell, facets, colprof, cols, people, questions, zones, timeline):
    """载荷第三段：分面、人、问题、区、时间、列。"""

    return {
        "facets": {
            "kinds": sorted(facets.kind_counts),
            #: 每一类**在当前筛选下**的条数（`filtered('kind')`：类这一维不生效）。
            #: 字典：左栏「这里有什么」的计数与条形都读它。
            "kind_counts": facets.kind_counts,
            #: 区级的六类条数（不跟筛选走）：只在上面那份算不出来时才是同一个数，
            #: 页面据 `kind_scope` 决定要不要标「区级」。
            "kind_zone_counts": facets.zone_kind_counts,
            "kind_scope": ("filter" if (facets.facet_where
                                        or len(shell.kinds) < len(shell.member_kinds))
                           else "zone"),
            #: 这几种**这一条谓词算不了**（它们缺谓词里用到的列，`mm-agg --where` 一跨类
            #: 就退 1）。页面把它们的计数画成 `—`，并在 title 里写原因——**不画 0**：
            #: 0 读起来是"这一类在这个筛选下没有"，而真相是"这一类根本没有那一列"。
            "kind_missing": [name for name in (shell.member_kinds or shell.live_kinds)
                             if name not in (facets.eligible([name for name in
                                                       (shell.member_kinds or shell.live_kinds)],
                                                      facets.facet_where) or [])],
            "authors": people.authors,
            # 「其它 N 位」：作者边际里减去上面画出来的那几位（**不是** `--top` 的差）。
            "authors_rest": max(0, len(facets.author_counts) - len(people.authors)),
            # 年份：按计数降序；每项带 epoch 区间（点它落成 `created_at` 的半开区间条件）。
            "years": facets.years,
            "years_timezone": facets.timezone,
            # 交叉表被 `--top` 截了几组（0 = 完整）。边际会因此偏小，页面要照实说。
            "crosstab_omitted": None,
            "crosstab_rows": None,
            "note": facets.facets_note,
            #: 这三条分面各自的谓词与命令（页面把它贴进命令预览：**显示的 = 执行的**）
            "where": facets.facet_where,
            "where_year": facets.facet_where_year,
            "where_author": facets.facet_where_author,
            "commands": facets.facet_commands,
            "error": None if not facets.agg_text else facets.agg_text,
        },
        # 人模式：区里的人 + 四个分面的计数（全量）。**人数不是本页 50 行**。
        "people": people.payload,
        # 问题多选的选择器（`mm-agg --by question_id` 的边际 + 一次标题点查）
        "questions": questions,
        # 「加进区 ▾」里能列出来的别的区（`--list` 的同一份 items）
        "zones": zones,
        # 页头「内容时间 from → to」（`mm-agg --measure min:created_at,max:created_at`）
        "time_span": timeline.span,
        # 时间视图的月桶（`mm-agg --by @month`；切到「时间」时才跑）
        "months": timeline.months,
        # ④ 这一类的列 + 每列有没有值（`mm-profile --json → columns[].n_present`）。
        "columns": {"kind": shell.kind, "items": cols.columns,
                    "error": cols.profile_text,
                    # 多类时：只在交集上给列（见 `shared_columns`）
                    "shared": colprof.shared_columns,
                    "by_kind": colprof.columns_by_kind,
                    # 逐类的 `n_present`：`present == 0` ⇒ 这一类**没有这一列的值**
                    "present_by_kind": cols.present_by_kind,
                    "kinds": shell.kinds},
    }

def _ws_payload_tail(shell, facets, rows, rel, clause, cols, people, found, timeline,
                     tail, q, want):
    """载荷第四段：head、观测、投影、搜索、口径、错误。"""

    return {
        # **不是区锚**：这是总库当前 head（区锚没有只读出口）。标注清楚，别让读者混淆。
        "head": (None if (tail.info_code != 0 or not tail.info) else tail.info.get("head")),
        # D-100：观测时间是真的（`mm-stats` 的最后一个提交点）；版本号只在 `head` 里。
        "observed": {"available": tail.observed_at is not None, "at": tail.observed_at,
                     "head": (None if not tail.info else tail.info.get("head")),
                     "command": "mm-stats --json → commits[-1].committed_at"},
        # 分布视图的簇图（`project=1` 才跑：`mm-vector` 的投影是几百毫秒级的活）
        "projection": rel.projection,
        # 「加东西 · 搜索」的候选（`search=…` 才跑；**不带区**，搜的是总库）
        "search": found.result,
        "queries": {
            "kind": shell.kind, "kinds": shell.kinds, "where": q.where, "limit": int(q.limit),
            "similar": q.similar, "statement": found.statement,
            "hops": q.hops, "seed": q.seed, "dir": q.direction,
            "hybrid": bool(q.hybrid), "order": q.order, "query": q.query,
            "follower": q.follower,
            "cluster": bool(q.cluster),
            "similarity": (None if not q.cluster else
                           float(q.similarity or DEFAULT_SIMILARITY)),
            "group": q.group, "measure": q.measure,
            # 排序（`.sorts` 的三档）原样回给页面：刷新/后退能回到同一个排序
            "sort": q.sort, "project": bool(q.project),
            "search": q.search, "search_mode": q.search_mode,
            # 「查哪些类」的可勾项（**不含**当前选择：选择在 `classes`）
            "kinds_available": (shell.member_kinds or shell.live_kinds) if want("shell") else None,
        },
        # 页面要显示"一次最多 N 条"时读这里，**不许写死**（见 BULK_MAX 的注释）。
        "limits": {"bulk_max": BULK_MAX, "page": int(q.limit)},
        # **观测时间这一格永远在"做不了"里**：它与 owner 无关，是**读口不存在**。
        # `provenance` / `constant_columns` 已经从稿子里拿掉了（页面上不出现那两个按钮）；
        # `naming` / `undo` / `export_selection` 在稿子上有按钮，所以带着原因灰着。
        "disabled": [{"key": key, **WORKSPACE_DISABLED[key]} for key in tail.disabled_keys
                     if key not in ("provenance", "constant_columns")],
        "notes": {"empty": None if shell.kind is not None else
                   "库里还没有活行（没有可查的 kind）：0 行不是错误"},
        # 一格里"来自哪条命令的哪个字段"——页面上每个数字都能对着这张表核。
        "sources": {
            "成员数": "mm-workspace --list --json → items[ws_id].size",
            "成员行数": "mm-workspace --members --json → total",
            "活成员": "mm-workspace --members --json → items[].alive 为真者计数",
            "分面·类": "mm-workspace --members --json → items[].kind 分组计数",
            "结果匹配数": "mm-relational --workspace … --json → readings.matched",
            "结果本页行数": "mm-relational --workspace … --json → rows 的长度",
            "分面·作者": "mm-agg --workspace … --by author_id @year --top 1000 --json → "
                        "groups 按 author_id 拍平的计数（和）",
            "分面·年份": "同一条 mm-agg 的 groups 按 @year 拍平的计数（和）；区间边界用"
                        "它自己报的 timezone 算出 epoch 秒",
            "作者真名": "mm-relational --kind user --where src_id in […] --json → "
                       "rows[].name / url_token / headline（**库里没有这条用户时留空**）",
            "区里的人": "同一条 mm-agg 的 author_id 边际（去重后的人数）",
            "人分面·机构/性别/粉丝": "mm-relational --kind user --where src_id in […] --json "
                                 "→ rows[].is_org / gender / follower_count",
            "人分面·有没有内容": "该人在区里的行数（author_id 边际）> 0",
            "列清单与空值率": "mm-profile --kind <类> --json → columns[].n_present / n_missing",
            "总库 head": "mm-info --json → head（**不是**区锚）",
            # 五条条件各自的命令（页面上的"命令预览"就是从这里取的，不是页面自己编）
            "语义条件": "mm-relational --workspace … --statement "
                       "'FIND <类> WHERE … SIMILAR \"…\" TOP n' --json → readings.matched",
            "关系 N 跳": "mm-graph --seed <token> --hops n --direction … --json → "
                       "layers[hop≥1].nodes[].src_id → 再落成 `author_id in […]`；"
                       "`in_zone` = 展开出的人 ∩ 区里的作者",
            "混合模板": "mm-hybrid --workspace … --follower … --query … -k … --order … → "
                       "正文（计划三行 + `得分\\t编号`），结果行再用一次 `src_id in […]` 点查",
            "聚类": "mm-events --workspace … --similarity … --json → events[].size / members",
            "分组·算": "mm-agg --workspace … --where <同一个谓词> --by <维度> "
                       "--measure <度量> --json → groups[]（**先过滤再分组**）",
        },
        "errors": {
            "mm-workspace --list": None if shell.list_code == 0 else shell.list_text,
            "mm-workspace --members": None if shell.members_code == 0 else shell.members_text,
            "mm-relational": None if rows.code == 0 else rows.text,
            "mm-agg": None if not facets.agg_text else facets.agg_text,
            "mm-relational --kind user": None if people.users_code == 0 else people.users_text,
            "mm-profile": cols.profile_text,
            "mm-graph": None if clause.graph is None else clause.graph.get("error"),
            "mm-events": None if rel.clusters is None else rel.clusters.get("error"),
            "mm-agg --where": None if rel.groups is None else rel.groups.get("error"),
            "mm-agg --by @month": None if timeline.months is None else timeline.months.get("error"),
            "mm-hybrid": None if rows.hybrid_result is None else rows.hybrid_result.get("error"),
        },
    }

def _ws_zone_shell(q, base, kinds, run, want, want_all_kinds, ws_id) -> _WsZoneShell:
    """壳：区身份、成员表、活行名单、能查的类与分页/排序参数。"""

    anonymous = q.anonymous

    if anonymous is None:
        anonymous = _is_anonymous(run, base)

    list_code, listing, list_text = (
        _json_of(run, ["mm-workspace", "--list", "--json", *base])
        if want("shell") else (0, None, ""))
    items = (listing or {}).get("items") or []
    identity = next((item for item in items if item.get("ws_id") == ws_id), None)

    #: `--members` 不只是壳：`facets.kind_counts` 就是在它上面数的。以前它只跟着 `shell` 走 ⇒
    #: `only=facets` 的局部请求返回空壳 `kind_counts = {}`，页面合并后六类全变 0。
    members_code, members_doc, members_text = (
        _json_of(run, ["mm-workspace", "--members", ws_id, "--json", *base])
        if (want("shell") or want("facets")) else (0, None, ""))
    members = (members_doc or {}).get("items") or []

    # 区里的关系查询**必须给 kind**（不给时 CLI 退 3）。缺省取**成员里出现过的第一个 kind**（排序
    # 后取首个，确定性）；空区与 `main` 区退到 `mm-info` 的活行名单——否则查询面板没有缺省 kind。
    info_code0, info0, _info_text0 = (
        _json_of(run, ["mm-info", "--json", *base])
        if (want("shell") or want("facets")) else (0, None, ""))
    live_kinds = sorted({str(name) for name, count in
                         ((info0 or {}).get("live") or {}).items() if int(count) > 0})
    member_kinds = sorted({str(item.get("kind")) for item in members})
    kinds = [piece for piece in (kinds or []) if piece]
    if want_all_kinds:
        # 顺序照 `CLASS_ORDER`（稿子 `CLASS_ORDER` 的同一份顺序），不是按成员表里碰到的先后。
        pool = member_kinds or live_kinds or []
        kinds = sorted(pool, key=lambda one: CLASS_ORDER.index(one)
                       if one in CLASS_ORDER else len(CLASS_ORDER))
    if not kinds:
        kinds = (member_kinds or live_kinds or [])[:1]
    kinds = kinds or []
    kind = kinds[0] if kinds else None
    page_limit = max(0, min(int(q.limit), 200))
    #: `.sorts` 的三个排序键（稿子 `detailHeadHTML` 那三个 `.sk`）：
    #: **「加入」不是行上的列**（它在成员表的 `at_seq` 上），所以它不进命令面，
    #: 而是拿到结果行之后按成员 `at_seq` 重排（见下面的 `member_seq`）。
    order_tokens = _order_tokens(q.sort)
    added_dir = next((token for token in order_tokens
                      if token.lstrip("-") == "at_seq"), None)
    command_tokens = [token for token in order_tokens
                      if token.lstrip("-") != "at_seq"]
    #: 成员键（kind, src_id）与它们的加入序：搜索结果的「已在区里」与「加入」排序都读它。
    member_keys = {(str(item.get("kind")), str(item.get("src_id"))) for item in members}
    member_seq = {str(item.get("src_id")): int(item.get("at_seq") or 0)
                  for item in members}

    return _WsZoneShell(
        added_dir=added_dir, anonymous=anonymous, command_tokens=command_tokens, identity=identity,
        info0=info0, items=items, kind=kind, kinds=kinds, list_code=list_code, list_text=list_text,
        live_kinds=live_kinds, member_keys=member_keys, member_kinds=member_kinds,
        member_seq=member_seq, members=members, members_code=members_code, members_doc=members_doc,
        members_text=members_text, page_limit=page_limit)

def _ws_column_profiles(shell, q, base, run, want) -> _WsColumnProfiles:
    """每一类的列清单与逐列 n_present（多类时交集只在这里算）。"""

    # ④ 每一类的列 + 每列有没有值（`mm-profile --kind <类> --json → columns[]`）。
    # **多类时一类一条**：可选列要收在「各类都有这一列」的交集上——混 kind 的谓词写到某类没有的
    # 列上，`mm-relational` 不是返回 0 行而**直接退 1**。`select` 由页面带上（`only=rows` 的请求
    # 就不必再跑一遍 `mm-profile`）。
    columns_by_kind: dict[str, list[str]] = {}
    column_present: dict[str, dict] = {}
    profile_error = None
    if q.select and len(shell.kinds) <= 1:
        # 单类：页面带回来的就是这一类的列（少跑一遍 `mm-profile`）。
        # **多类不吃它**：`select` 是各类的**交集**，而跨类投影还要 `answer.body_text` /
        # `article.title` 这些"只在某一类里有"的正文列 —— 那些只能按类从 `mm-profile`
        # 读回来（下面这一支）。
        shared_columns = [piece.strip() for piece in str(q.select).split(",") if piece.strip()]
    else:
        shared_columns: list[str] = []
        for name in (shell.kinds if (want("columns") or want("rows")) else []):
            code, document, text = _json_of(run, ["mm-profile", "--json", *base,
                                                  "--kind", name])
            if code != 0:
                profile_error = profile_error or text
                columns_by_kind[name] = []
                column_present[name] = {}
                continue
            columns_by_kind[name] = [str(entry.get("column"))
                                     for entry in (document or {}).get("columns") or []]
            column_present[name] = {str(entry.get("column")): entry
                                    for entry in (document or {}).get("columns") or []}
        #: 交集：只有在**每一个**当前类里都存在的列，才允许进 `--where`
        shared_columns = ([name for name in columns_by_kind[shell.kinds[0]]
                           if all(name in columns_by_kind[other] for other in shell.kinds)]
                          if (shell.kinds
                              and columns_by_kind.get(shell.kinds[0])) else shared_columns)

    return _WsColumnProfiles(
        column_present=column_present, columns_by_kind=columns_by_kind,
        profile_error=profile_error, shared_columns=shared_columns)

def _ws_relation_clause(q, base, run) -> _WsClause:
    """关系条件展开成作者集合，并落成命令面的有效谓词。"""

    # ---- 关系条件：先展开（mm-graph），再把这批作者落成谓词 ----
    graph = None
    author_clause = None
    if q.seed and q.hops and int(q.hops) > 0:
        graph = _graph_of(run, base, str(q.seed), int(q.hops), q.direction)
        ids = [value for value in graph["author_ids"] if _SAFE_KEY.match(str(value))]
        if ids:
            author_clause = "author_id in [" + ",".join(f"'{value}'" for value in ids) + "]"
        else:
            # 展开出 0 人不是"没有条件"：它是一条**筛不出东西**的真条件，
            # 落成一个恒假谓词，而不是悄悄放行整个区。
            author_clause = "author_id in []"

    #: 进命令的**有效谓词** = 用户写的字段条件 + 关系条件落成的作者集合。
    #: 两边都用括号包住：`where` 里可能已经带 `or`，不加括号会和 `and` 抢优先级。
    effective_where = (q.where or "").strip() or None
    if author_clause:
        effective_where = (f"({effective_where}) and ({author_clause})"
                           if effective_where else author_clause)

    return _WsClause(
        author_clause=author_clause, effective_where=effective_where, graph=graph)

def _ws_result_rows(shell, clause, q, colprof, base, run, want, ws_id) -> _WsRows:
    """结果行：语义 / 混合 / 字段+关系三种形态，外加各自的读数。"""

    # ---- 结果行：语句形态（语义）/ 混合 / 旗标形态（字段 + 关系）----
    semantics = None
    hybrid_result = None
    hybrid_rows: list[dict] = []
    readings: dict = {}
    if not want("rows"):
        rows_code, rows_doc, rows_text = 0, None, ""
        semantics = None
        hybrid_result = None
    elif q.statement or q.similar:
        # 语义条件：**同一条命令的语句形态**（`--where` 是布尔谓词，里面没有 SIMILAR）。
        # 语句的 `FIND` 只认**一个** kind，所以语义条件只在单类下给；多类时页面会提示。
        semantics = {"text": q.similar, "statement": None, "code": 0, "matched": None,
                     "error": None, "command": None}
        if q.statement:
            text_statement = str(q.statement).strip()
            statement_error = None
        elif shell.kind is None:
            text_statement, statement_error = None, "没有可查的类：先勾一个「查哪些类」"
        else:
            picked = [name for name in ROW_SELECT if name in colprof.shared_columns]
            # **阈值只能在 TOP 窗口上按 `score` 筛**——命令面没有阈值形态：`--similar/--vector`
            # 没有阈值参数（只有 `-k`）；语句关键字里 `SIMILAR` 后面只收双引号字符串；而
            # `WHERE score >= 0.3` 当场退 3（`score` 是 `SIMILAR` 的**合成列**，不是声明列）。
            # 所以拖滑块时把窗口放宽到 `--limit` 的上限（200）再筛 `score`，并在 `semantics.window`
            # 里把「这是窗口内的数」写出来——绝不把窗口说成全库。
            window = (max(shell.page_limit, 200) if q.sim_threshold is not None
                      else shell.page_limit)
            text_statement, statement_error = _similar_statement(
                shell.kind, clause.effective_where, ",".join(picked) or None,
                str(q.similar), window)
        semantics["statement"] = text_statement
        if statement_error:
            rows_code, rows_doc, rows_text = 3, None, statement_error
            semantics["code"] = 3
            semantics["error"] = statement_error
        else:
            argv = ["mm-relational", "--json", *base, "--workspace", ws_id,
                    "--statement", text_statement]
            rows_code, rows_doc, rows_text = _json_of(run, argv)
            semantics["command"] = " ".join(["mm-relational", "--workspace", ws_id,
                                             "--statement", text_statement, "--json"])
            semantics["code"] = rows_code
            semantics["matched"] = ((rows_doc or {}).get("readings") or {}).get("matched")
            semantics["error"] = None if rows_code == 0 else rows_text
        readings = (rows_doc or {}).get("readings") or {}
        if q.sim_threshold is not None and rows_doc:
            columns = [str(name) for name in rows_doc.get("columns") or []]
            if "score" in columns:
                seat = columns.index("score")
                windowed = (rows_doc.get("rows") or [])
                scores = [float(raw[seat]) for raw in windowed if raw[seat] is not None]
                kept = [raw for raw in windowed
                        if raw[seat] is not None and float(raw[seat]) >= float(q.sim_threshold)]
                rows_doc = dict(rows_doc, rows=kept[:shell.page_limit])
                readings = dict(readings, matched=len(kept),
                                returned=min(len(kept), shell.page_limit),
                                scored_window=min(window, int(readings.get("matched")
                                                             or 0) or window))
                semantics["matched"] = len(kept)
                semantics["max_score"] = max(scores) if scores else None
                semantics["window"] = (
                    "`SIMILAR` 没有相似度下限（关键字只有 FIND/WHERE/SIMILAR/TOP），"
                    f"阈值是在 TOP {window} 窗口上按 `score` 筛的："
                    f"「命中」= 窗口内 score ≥ {float(q.sim_threshold):.2f} 的行数"
                    + (f"（这条语句窗口里的最高分是 {max(scores):.4f}）" if scores else "")
                    + "；窗口外的行这次没有打分、也就没算进来")
    elif q.hybrid:
        # `-k` 是**过滤前的名次预算**：页面缺省 200（够把区里的成员覆盖进来），
        # 而它同时决定"要几条结果"——所以上限跟 `--limit` 一档（≤ 200）。
        k = max(1, min(int(q.hybrid_k or 200), 200))
        hybrid_result = _hybrid_of(run, base, ws_id, str(q.follower or ""),
                                   str(q.query or ""), q.order, k, q.min_vote)
        readings = {}
        rows_code = hybrid_result["code"]
        rows_text = hybrid_result["error"] or ""
        hybrid_rows: list[dict] = []
        if rows_code == 0 and hybrid_result["rows"]:
            # 混合给的是"得分 + 编号"，而这一屏的结果行是内容行：用一次 `src_id in […]`
            # 点查把标题/作者/时间取回来（**一次**，不是每人一次）。
            keys = [row["src_id"] for row in hybrid_result["rows"]
                    if _SAFE_KEY.match(str(row["src_id"]))]
            score_of = {row["src_id"]: row["score"] for row in hybrid_result["rows"]}
            if keys and shell.kind:
                argv = ["mm-relational", "--json", *base, "--kind", shell.kind,
                        "--select", ",".join(name for name in ROW_SELECT
                                             if name in colprof.shared_columns),
                        # 字面量按类加引号：`answer.src_id` 是 INTEGER，写成 `'123'`
                        # 会被谓词引擎按类型契约拒掉（见 `_literal`）。
                        "--where", "src_id in [" + ",".join(_literal(shell.kind, key)
                                                           for key in keys) + "]",
                        "--limit", str(len(keys))]
                code, document, text = _json_of(run, argv)
                if code == 0:
                    for row in _as_dicts(document):
                        row["kind"] = shell.kind
                        row["score"] = score_of.get(str(row.get("src_id")))
                        hybrid_rows.append(row)
                else:
                    rows_text = text
        order_of = {row["src_id"]: index for index, row in
                    enumerate(hybrid_result["rows"])}
        hybrid_rows.sort(key=lambda row: order_of.get(str(row.get("src_id")), 10 ** 6))
        rows_doc = None
    else:
        if shell.kind is None:
            # **空库不是错误**（B-2 的第二条边界）：一个可查的 kind 都没有时，
            # 不给 --kind 硬查会让命令退 3，页面就永远红着。这里直接给 0 行 + code 0，
            # 并在 `notes` 里说清「库里还没有活行」（读数口径仍在 `sources` 表里）。
            rows_code, rows_doc, rows_text = 0, None, ""
        else:
            argv = ["mm-relational", "--json", *base, "--workspace", ws_id,
                    "--kind", *shell.kinds]
            if clause.effective_where:
                argv += ["--where", clause.effective_where]
            picked = [name for name in ROW_SELECT if name in colprof.shared_columns]
            # **跨类必须自己拼 `--select`**：裸列名会被判歧义（退 3），而不给 `--select` 时命令退
            # 化成 `kind / src_id / summary` 三列 ⇒ 页面每一行都是「（这一行没有正文）」。见
            # `_cross_select`。
            if len(shell.kinds) > 1:
                cross = _cross_select(shell.kinds, colprof.columns_by_kind)
                if cross:
                    argv += ["--select", cross]
            elif picked:
                argv += ["--select", ",".join(picked)]
            # **多类时 `--order` / `--select` 都不能写裸列名**（`created_at` 在多个类里都有 ⇒ 退 3：
            # 「跨类查询要写成 `kind.列`」）⇒ 这一档不给排序，让命令按自己的缺省（`src_id`）。
            if len(shell.kinds) <= 1:
                #: **排序键必须是这一类真有的列**：切类时页面还带着上一类的 `sort`，而 `user` 没有
                #: `created_at` ⇒ 命令退 3。所以按 `mm-profile` 的列清单收一遍：不认识的排序键
                #: **丢掉**，不是原样发出去。
                allowed = {str(name) for name in colprof.shared_columns}
                for token in shell.command_tokens:
                    if allowed and token.lstrip("-") not in allowed:
                        continue
                    # `--order` 可重复；`-` 前缀 = 降序，而**负值必须写成 `--order=-voteup`**
                    # （裸写 `--order -voteup` 会被 argparse 当成选项，见 `mm-relational --help`）。
                    argv.append("--order=" + token)
            argv += ["--limit", str(shell.page_limit)]
            rows_code, rows_doc, rows_text = _json_of(run, argv)
            # 「加入」序：行里没有这一列，按成员 `at_seq` 重排（普通排序在主键上稳定）。
            if shell.added_dir and rows_doc:
                flat = [str(name).split(".", 1)[-1]
                        for name in (rows_doc.get("columns") or [])]
                if "src_id" in flat:
                    seat = flat.index("src_id")
                    rows_doc["rows"] = sorted(
                        rows_doc.get("rows") or [],
                        key=lambda raw: (shell.member_seq.get(str(raw[seat]), 0), str(raw[seat])),
                        reverse=shell.added_dir.startswith("-"))
        readings = (rows_doc or {}).get("readings") or {}

    return _WsRows(
        hybrid_result=hybrid_result, hybrid_rows=hybrid_rows, readings=readings, code=rows_code,
        document=rows_doc, text=rows_text, semantics=semantics)

def _facets_zone_counts(shell) -> tuple[dict[str, int], dict[str, int]]:
    """区里成员表的类计数，以及 `mm-info` 的活行计数（成员表为空时前者取后者）。"""

    # 分面「类」：**从 --members 那一份数**（不另调命令 ⇒ 两处同源）
    zone_kind_counts: dict[str, int] = {}
    for item in shell.members:
        key = str(item.get("kind"))
        zone_kind_counts[key] = zone_kind_counts.get(key, 0) + 1
    # **`main`（全库）不入成员表**：`mm-workspace --members main` 退 3 ⇒ `members` 与
    # `kind_counts` 都空，页面「命中 3383 条」与「回答 0」打架。用 `mm-info` 的 `live` 计数填。
    live_counts = {str(name): int(count)
                   for name, count in ((shell.info0 or {}).get("live") or {}).items()}
    if not shell.members and live_counts:
        zone_kind_counts = dict(live_counts)
    return zone_kind_counts, live_counts


def _facets_predicates(q, clause) -> tuple[str | None, str | None, str | None]:
    """三条分面谓词；关系条件（`author_clause`）三条都带上。"""

    # ============================================================
    # 分面 = **分面搜索**（照稿子 `filtered(skip)` L1734-1740）：每一组的计数 = **「其它条件都生效、这一组
    # 自己不生效」的结果集**上的计数——点完年份之后，「作者」那一栏要告诉你「这一年里每位作者
    # 几条」，而不是「整个区里每位作者几条」。三条各一次 `mm-agg`，**不是**在区级计数上乘系数。
    # ============================================================
    facet_where = (q.where or "").strip() or None
    # `facet_where_year` / `facet_where_author` 是页面给的两条「去掉自己那一维」的谓词。
    # **页面没给就不要猜**：退到「这一维不设条件」，而不是「退到完整谓词」——后者会把年份
    # 条件套在年份分面上，点一下 2026 其它年份全变 0，分面就只剩一格可点。
    facet_where_year = (q.facet_where_year or "").strip() or None
    facet_where_author = (q.facet_where_author or "").strip() or None
    # 关系条件落在 `author_clause` 上，它**不属于上面那三维中的任何一维** ⇒ 三条分面谓词都
    # 要带上它，否则「展开成 155 人」之后分面还在数整个区。
    if clause.author_clause:
        facet_where = (f"({facet_where}) and ({clause.author_clause})"
                       if facet_where else clause.author_clause)
        facet_where_year = (f"({facet_where_year}) and ({clause.author_clause})"
                            if facet_where_year else clause.author_clause)
        facet_where_author = (f"({facet_where_author}) and ({clause.author_clause})"
                              if facet_where_author else clause.author_clause)
    return facet_where, facet_where_year, facet_where_author


#: 勾中的类里**真有某一列**的那些：`mm-agg --by @year` / `--by author_id` 只要有一个勾中的
#: 类没有这一列就退 1，于是那一维分面整块空掉——而「六类全要」里必然有 `user`。
#: 稿子的口径：**这一类不进这一维的 `--by`，但也不代表别人不进**。
def _facets_kinds_having(shell_kinds, column, colprof) -> list[str]:
    out: list[str] = []
    for name in shell_kinds:
        cols = set(colprof.columns_by_kind.get(name) or []) or SCHEMA_COLUMNS.get(name) or set()
        if not cols:
            cols = SCHEMA_COLUMNS["__content__"]
        if column in cols:
            out.append(name)
    return out


def _facets_missing_columns(shell, colprof) -> list[str]:
    """这一年 / 作者两维里，勾中的类缺哪几列（`user` 两个都没有、`question` 没有 `author_id`）。"""

    # 这一年/作者两维在**勾中的每一个类**上都有吗（`user` 两个都没有、`question` 没有
    # `author_id`）。`columns_by_kind` 只在这次算了 `columns`/`rows` 时才有值——
    # **没算不等于没有**，所以判据是"至少知道一个类、且它确实缺这一列"。
    main_columns = colprof.columns_by_kind.get(shell.kind) or []
    known_kinds = [name for name in shell.kinds if colprof.columns_by_kind.get(name)]
    missing_facet_columns: list[str] = []
    if main_columns:
        for name in ("author_id", "created_at"):
            if any(name not in (colprof.columns_by_kind.get(other) or []) for other in known_kinds):
                missing_facet_columns.append(name)
    return missing_facet_columns


#: 谓词里用到的列名（从已知列清单里认：`mm-agg --where` 是**行条件**，跨类查询要求
#: 每一列在**每一个** `--kind` 里都存在，否则整条命令退 1）。
def _facets_where_columns(text_value, colprof) -> set[str]:
    if not text_value:
        return set()
    known: set[str] = set()
    for cols in colprof.columns_by_kind.values():
        known.update(cols)
    # `only=rows,facets` 的请求带着 `select=`（列清单是上一份载荷给的），这时
    # `columns_by_kind` 是**空的** ⇒ schema 事实那份表也要算进「已知列名」。
    for cols in SCHEMA_COLUMNS.values():
        known.update(cols)
    return {name for name in known
            if re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])",
                         text_value)}


def _facets_eligible(facet_kinds, text_value, colprof) -> list[str]:
    need = _facets_where_columns(text_value, colprof)
    if not need:
        return list(facet_kinds)
    out = []
    for name in facet_kinds:
        cols = set(colprof.columns_by_kind.get(name) or []) or SCHEMA_COLUMNS.get(name) or set()
        # 列清单既没算、又不是那两个"特殊类"（`user` / `question`）：按内容类的
        # 列清单算（`answer` / `article` / `pin` / `comment` 共享那一批）。
        if not cols:
            cols = SCHEMA_COLUMNS["__content__"]
        if need <= cols:
            out.append(name)
    return out


def _facets_agg(run, base, ws_id, by, where_text, facet_kinds,
                facet_commands) -> tuple[int, list[dict], str, str | None]:
    """一条 `mm-agg`；命令原文追加进 `facet_commands`（页面的命令预览就是它）。"""

    argv = ["mm-agg", "--json", *base, "--workspace", ws_id,
            "--kind", *facet_kinds, "--by", *by, "--top", str(FACET_CROSSTAB_TOP)]
    if where_text:
        argv += ["--where", where_text]
    facet_commands.append(" ".join(argv[:1] + ["--workspace", ws_id, "--kind", *facet_kinds,
                                               "--by", *by]
                                    + (["--where", where_text] if where_text else [])))
    code, doc, text = _json_of(run, argv)
    # 时区跟这次 `mm-agg` 一起回来（`doc["timezone"]`）——**不另跑一条**只为问时区
    return code, list((doc or {}).get("groups") or []), text, (doc or {}).get("timezone")


def _facets_by_kind_counts(run, base, ws_id, facet_kinds, facet_where, want, colprof,
                           facet_commands, facet_errors) -> dict[str, int]:
    """`filtered('kind')`：别的条件都生效、**类这一维不生效** ⇒ 六类的真实条数。"""
    if not facet_kinds or not want("facets"):
        return {}
    allowed = _facets_eligible(facet_kinds, facet_where, colprof) or list(facet_kinds)
    code, rows, text, _tz = _facets_agg(
        run, base, ws_id, ["kind"], facet_where, allowed, facet_commands)
    if code != 0:
        facet_errors.append(text)
        return {}
    out: dict[str, int] = {}
    for group in rows:
        key = (group.get("key") or {}).get("kind")
        if key is not None:
            out[str(key)] = out.get(str(key), 0) + int(group.get("count") or 0)
    return out


def _facets_marginals(shell, want, run, base, ws_id, colprof, facet_commands,
                      facet_where_year, facet_where_author):
    """年份 / 作者两条边际（各一条 `mm-agg`）、两条边际上的分组计数与年份窗口的时区。"""

    facets_note = None
    missing_facet_columns = _facets_missing_columns(shell, colprof)
    # 年份与作者两条边际：**各一条 `mm-agg`**，谓词各自去掉自己那一维。
    timezone = None
    if shell.kind is None or not want("facets") or missing_facet_columns:
        # 空库 / 这一类没有 `author_id` 或 `created_at`：两条分面给空，原因写进 note。
        year_code, year_rows, year_text = 0, [], ""
        author_code, author_rows, author_text = 0, [], ""
        if missing_facet_columns and shell.kind is not None:
            facets_note = ("「" + shell.kind + "」没有 " + " / ".join(missing_facet_columns)
                           + " 列："
                           + ("作者分面" if "author_id" in missing_facet_columns else "")
                           + ("与" if len(missing_facet_columns) == 2 else "")
                           + ("年份分面" if "created_at" in missing_facet_columns else "")
                           + "在这一类上不适用（`mm-profile --kind " + shell.kind + "` 的列里没有它）")
    elif shell.kind == "user" and len(shell.kinds) == 1:
        year_code, year_rows, year_text = 0, [], ""
        author_code, author_rows, author_text = 0, [], ""
        facets_note = ("「用户」这一类没有 `author_id` / `created_at` 两列："
                       "作者分面与年份分面在这一类上不适用（人模式看的是下面的四个属性分面）")
    else:
        # **按各维真有的列筛一遍 facet 的 kind 集合**：`--by @year` 只发有 `created_at`
        # 的类，`--by author_id` 只发有 `author_id` 的类。以前这里把整个 `kinds` 发进去，
        # 只要里面有 `user`（六类全要时必然有）两条分面就一起退 1 → 整块空。
        year_kinds = _facets_kinds_having(shell.kinds, "created_at", colprof)
        author_kinds = _facets_kinds_having(shell.kinds, "author_id", colprof)
        if year_kinds:
            (year_code, year_rows, year_text,
             timezone) = _facets_agg(run, base, ws_id, ["@year"], facet_where_year,
                                     year_kinds, facet_commands)
        else:
            year_code, year_rows, year_text = 0, [], ""
        if author_kinds:
            (author_code, author_rows, author_text,
             _author_tz) = _facets_agg(run, base, ws_id, ["author_id"], facet_where_author,
                                       author_kinds, facet_commands)
        else:
            author_code, author_rows, author_text = 0, [], ""

    year_counts: dict[str, int] = {}
    # ⚠️ **这里不许写 `timezone = None`**：`timezone` 是上面那次 `mm-agg --by @year` 一起
    # 回来的，`_year_window(year, timezone)` 靠它把 `YYYY` 切成 `[from, to)`；重置成 `None`
    # 之后每个年份项的 `from`/`to` 都是 `null`，页面点年份拼不出谓词、**点了没反应**。
    # ⚠️ 循环变量也不许叫 `group`：它是本函数的参数，被覆盖之后 `_groups_of(…, group, …)`
    # 收到 dict，`GROUP_DIMS.get(dict)` 抛 `TypeError: unhashable type` ⇒ 整个响应不返回。
    for year_group in year_rows:
        key = (year_group.get("key") or {}).get("@year")
        if key is not None:
            year_counts[str(key)] = (year_counts.get(str(key), 0)
                                     + int(year_group.get("count") or 0))
    author_counts: dict[str, int] = {}
    for author_group in author_rows:
        key = (author_group.get("key") or {}).get("author_id")
        if key is not None:
            author_counts[str(key)] = (author_counts.get(str(key), 0)
                                       + int(author_group.get("count") or 0))
    # `mm-agg` 自报的时区已经跟着上面那次 `--by @year` 回来了；取不到就是 `None`（页面照实写），**不另跑一条命令**只为问时区。

    return (year_counts, author_counts, timezone, facets_note,
            year_code, year_text, author_code, author_text)


# 年份 / 作者两条分面各自一条 `mm-agg`；万一还是失败就把命令原文说出来（`facets.note`），不静默给空。
def _facets_silent_note(agg_text, facets_note, want, kind, year_code, year_text,
                        author_code, author_text) -> tuple[str, str | None]:
    if want("facets") and kind is not None and not facets_note:
        silent = []
        if year_code != 0 and year_text:
            silent.append("年份分面：" + year_text.strip().splitlines()[0])
        if author_code != 0 and author_text:
            silent.append("作者分面：" + author_text.strip().splitlines()[0])
        if silent:
            facets_note = ("这两条分面各自要一条 `mm-agg`，这次没算出来（原文）："
                           + "；".join(silent)
                           + "。常见原因：勾中的类里有 `user`（它没有 `created_at` / "
                           + "`author_id`）。")
            agg_text = agg_text or silent[0]
    return agg_text, facets_note


def _facets_zone_authors(run, base, ws_id, zone_kinds, want,
                         author_counts) -> tuple[dict[str, int], str]:
    """区级作者边际（`mm-agg` **不给 `--kind`**）与它的口径（zone / filter / empty）。"""

    # ---- 区级 vs 筛选级：页头的「N 位作者」与人名单是**区级** ----
    # 左栏两条分面跟着筛选走，而页头的「N 位作者」、人模式的人名单是**这个区里有什么**：以前共用
    # 一个带 `--kind` 的 `author_counts`，选中「文章」时页头写「0 位作者」而「199 条」是区级的。
    zone_author_counts: dict[str, int] = {}
    zone_code = 0
    zone_text = ""
    if zone_kinds and want("facets"):
        zone_code, zone_doc, zone_text = _json_of(
            run, ["mm-agg", "--json", *base, "--workspace", ws_id,
                  "--kind", *zone_kinds, "--by", "author_id",
                  "--top", str(FACET_CROSSTAB_TOP)])
        zone_author_counts, _zone_years = _margins_of((zone_doc or {}).get("groups") or [])
    if not zone_author_counts:
        # 区级那份没算出来（空区 / 命令失败）：**退到筛选级**，但把口径写在载荷里，
        # 页面据此标「（当前筛选）」，不把两个口径混着写成一句。
        zone_author_counts = author_counts
        zone_scope = "filter" if author_counts else "empty"
    else:
        zone_scope = "zone"
    return zone_author_counts, zone_scope


def _facets_years(year_counts, timezone) -> list[dict]:
    """年份分面：按计数降序，每项带它能落成的那个区间（epoch 秒）。"""

    # 年份：按**计数降序**（稿子 `renderRail` 的排序），每项带它能落成的那个区间。
    # `from` / `to` 是 epoch 秒：页面点它时拼成
    # `created_at >= from and created_at < to`——谓词语言唯一能表达"在这一年之间"的写法。
    years = []
    for year, count in sorted(year_counts.items(), key=lambda item: (-item[1], item[0])):
        window = _year_window(year, timezone)
        years.append({"year": year, "count": count,
                      "from": None if window is None else window[0],
                      "to": None if window is None else window[1]})
    return years


def _ws_facets(shell, clause, colprof, q, base, run, want, ws_id) -> _WsFacets:
    """三条分面（类 / 年份 / 作者）、区级作者边际与年份窗口。"""

    zone_kind_counts, live_counts = _facets_zone_counts(shell)

    facet_where, facet_where_year, facet_where_author = _facets_predicates(q, clause)

    facet_commands: list[str] = []
    facet_errors: list[str] = []

    (year_counts, author_counts, timezone, facets_note,
     year_code, year_text, author_code, author_text) = _facets_marginals(
        shell, want, run, base, ws_id, colprof, facet_commands,
        facet_where_year, facet_where_author)

    #: `filtered('kind')` 的六类计数（**跟着筛选走**）。算不出来时退区级并在 note 里说。
    kind_counts = _facets_by_kind_counts(
        run, base, ws_id, [name for name in (shell.member_kinds or shell.live_kinds)],
        facet_where, want, colprof, facet_commands, facet_errors)
    if not kind_counts:
        kind_counts = dict(zone_kind_counts)
    agg_text = facet_errors[0] if facet_errors else ""
    agg_text, facets_note = _facets_silent_note(
        agg_text, facets_note, want, shell.kind,
        year_code, year_text, author_code, author_text)

    zone_kinds = [name for name in (shell.member_kinds or shell.live_kinds) if name != "user"]
    zone_author_counts, zone_scope = _facets_zone_authors(
        run, base, ws_id, zone_kinds, want, author_counts)

    years = _facets_years(year_counts, timezone)
    # 作者：按计数降序（同稿子），前 AUTHOR_FACET_TOP 位 + 「其它 N 位」。
    ordered_authors = sorted(author_counts.items(), key=lambda item: (-item[1], item[0]))

    #: `eligible(kinds, where)` —— `colprof` 显式绑在参数上，调用侧签名不变。
    eligible = functools.partial(_facets_eligible, colprof=colprof)
    return _WsFacets(
        agg_text=agg_text, author_counts=author_counts, eligible=eligible,
        facet_commands=facet_commands, facet_where=facet_where,
        facet_where_author=facet_where_author, facet_where_year=facet_where_year,
        facets_note=facets_note, kind_counts=kind_counts, live_counts=live_counts,
        ordered_authors=ordered_authors, timezone=timezone, years=years,
        zone_author_counts=zone_author_counts, zone_kind_counts=zone_kind_counts,
        zone_kinds=zone_kinds, zone_scope=zone_scope)

def _ws_people(facets, base, run, want) -> _WsPeople:
    """人模式：区里的人的属性行 + 左栏作者分面。"""

    # 人：区里的人 = 区里内容行的 `author_id` 去重（**区级**）。**不走 `--into` 制品链**：
    # ui 这一层是「只读：不写盘」，页面加载时写制品就越界了。一条 `src_id in [...]` 的点查
    # 拿回用户行，**作者分面与人分面共用这一份**：同一批人，不会两处不同源。
    zone_ordered = sorted(facets.zone_author_counts.items(), key=lambda item: (-item[1], item[0]))
    keys = [author_id for author_id, _ in zone_ordered
            if _SAFE_KEY.match(str(author_id))]
    truncated = len(keys) > PEOPLE_KEY_LIMIT
    keys = keys[:PEOPLE_KEY_LIMIT]
    if keys and want("facets"):
        users_code, users_doc, users_text = _json_of(
            run, ["mm-relational", "--json", *base, "--kind", "user",
                  "--select", ",".join(USER_COLUMNS),
                  "--where", "src_id in [" + ",".join(f"'{key}'" for key in keys) + "]",
                  "--limit", str(PEOPLE_KEY_LIMIT)])
    else:
        users_code, users_doc, users_text = 0, None, ""
    users = {str(row.get("src_id")): row for row in _as_dicts(users_doc)
             if row.get("src_id") is not None}

    # 作者分面（左栏）仍是**当前这一类**的前 10 位：它跟着筛选走，是分面不是名单。
    authors = []
    for author_id, count in facets.ordered_authors[:AUTHOR_FACET_TOP]:
        user = users.get(str(author_id)) or {}
        authors.append({
            "author_id": author_id, "count": count,
            # `name` 缺失 ⇔ 源库里没有这条 user（或它的 name 是空的）。页面据此显示
            # "（库里没有这条用户）"+ 短 id，**不拿一段 hex 冒充名字**。
            "name": user.get("name") or None,
            "url_token": user.get("url_token") or None,
            "headline": user.get("headline") or None,
            "found": bool(user),
        })

    # 人名单只放**点查回来的那批**（`keys`）：超出 `PEOPLE_KEY_LIMIT` 的人没有属性，
    # 硬画出来会是"（库里没有这条用户）"，那是假话——所以照实报「只算了前 N 位」。
    people_counts = {key: facets.zone_author_counts[key] for key in keys
                     if key in facets.zone_author_counts}
    people = _people_of(people_counts, users)
    people["truncated"] = truncated
    #: 区里的作者总数（**不受** `PEOPLE_KEY_LIMIT` 与当前筛选影响）
    people["total_zone"] = len(facets.zone_author_counts)
    #: `zone` = 名单是区级的；`filter` = 区级那份没算出来，退到了当前筛选
    people["scope"] = facets.zone_scope
    people["error"] = None if users_code == 0 else users_text

    return _WsPeople(
        authors=authors, keys=keys, payload=people, users_code=users_code, users_text=users_text)

def _ws_questions(shell, people, colprof, base, run, want, ws_id):
    """问题多选的候选（边际 + 一次标题点查）。"""

    keys = people.keys

    # 问题多选：`question_id in [ … ]` 是**一条真谓词**（`mm-relational --where`），
    # 所以选择器要能列出"这个区里出现过的问题"。边际来自 `mm-agg --by question_id`，
    # 标题来自一次 `--kind question --where src_id in […]` 点查（**一次**，不是每个问题一次）。
    questions: dict = {"rows": [], "total": 0, "error": None}
    if shell.kind is not None and "question_id" in colprof.shared_columns and want("questions"):
        code, document, text = _json_of(
            run, ["mm-agg", "--json", *base, "--workspace", ws_id, "--kind", *shell.kinds,
                  "--by", "question_id", "--measure", "count",
                  "--top", str(QUESTION_TOP)])
        margins: list[tuple[str, int]] = []
        for entry in (document or {}).get("groups") or []:
            value = (entry.get("key") or {}).get("question_id")
            if value is not None:
                margins.append((str(value), int(entry.get("count") or 0)))
        margins.sort(key=lambda item: (-item[1], item[0]))
        questions["total"] = len(margins)
        questions["error"] = None if code == 0 else text
        titles: dict[str, str] = {}
        # `question` 这一类**有 title 列**（`mm-profile --kind question` 实测 3086 条有值），
        # 所以标题直接取那一列，不拿正文第一行猜（回答那一侧的 `body_text` 常常是「感谢。」）。
        keys = [value for value, _ in margins[:QUESTION_TOP] if _SAFE_KEY.match(value)]
        if keys:
            code2, document2, _text2 = _json_of(
                run, ["mm-relational", "--json", *base, "--kind", "question",
                      "--select", "src_id,title",
                      # `question.src_id` 是**数字列**：字面量不加引号（见 `_literal`，
                      # 加了引号命令会退 1：「字符串比较会给出’错了但不报错’的答案」）。
                      "--where", "src_id in [" + ",".join(_literal("question", key)
                                                          for key in keys) + "]",
                      "--limit", str(len(keys))])
            if code2 == 0:
                for row in _as_dicts(document2):
                    titles[str(row.get("src_id"))] = _text_or_none(row.get("title")) or ""
        questions["rows"] = [{"src_id": value, "count": count,
                              "title": titles.get(value)}
                             for value, count in margins[:QUESTION_TOP]]

    return questions

def _ws_columns_payload(colprof, shell) -> _WsColumns:
    """「这一类的列」这一格：列表 + 逐类的 n_present。"""

    # ④ 查询面板要能自己判这一列有没有值：`mm-profile` 的 columns 里有 `n_present`。**不在这里手写
    # 哪几列是空的**——那是一句会过期的断言。这条命令上面按类取过一次，这里只把主类那份摊成列表。
    profile_code = 0 if shell.kind is not None else 0
    profile_text = colprof.profile_error
    columns = []
    for name, entry in (colprof.column_present.get(shell.kind) or {}).items():
        columns.append({"column": name,
                        "present": entry.get("n_present"),
                        "missing": entry.get("n_missing"),
                        "distinct": entry.get("n_distinct"),
                        "kind": entry.get("value_kind"),
                        "text": bool(entry.get("long_text")),
                        # 多类时：这一列是不是**每一类都有**（页面只在 `True` 上给选项）
                        "shared": name in colprof.shared_columns})

    #: **逐类的 `n_present`**：多选类时页面要看「这一列在**每一个**勾中的类上都有值吗」。
    #: 只在主类上有值是错的——`article.voteup_count` 全库 0 条有值。让页面在选中之前就知道。
    present_by_kind: dict[str, dict[str, int]] = {}
    for name, entries in colprof.column_present.items():
        present_by_kind[str(name)] = {
            str(column): int(entry.get("n_present") or 0)
            for column, entry in entries.items()}

    return _WsColumns(
        columns=columns, present_by_kind=present_by_kind, profile_text=profile_text)

def _ws_relations(shell, clause, facets, q, base, run, want, ws_id) -> _WsRelations:
    """关系网、语义簇、投影与分组（分布 / 关系视图的命令块）。"""

    # ---- 关系视图：**作者之间**的关注网（`mm-graph --among` 的诱导子图）----
    # `--seed 一个人 --hops 1` 是**星形**（实测 84 条边全是中心到某人），画出来是辐条。键集 =
    # 当前结果里条数最多的作者；`net_seed` 不再参与（页面照旧可以发，忽略即可）。
    network = None
    if want("graph"):
        network = _network_among_of(run, base, ws_id, shell.kinds, clause.effective_where)

    # ---- 聚类：`mm-events` 的语义簇（区里成员、已存向量）----
    # **必须在投影之前**：簇图要用这份簇 id 给每个点标「属于哪一团」，两处读**同一份**读数。
    clusters = None
    if (q.cluster or q.project) and shell.kind is not None and want("clusters"):
        clusters = _clusters_of(run, base, ws_id, shell.kinds,
                                float(q.similarity if q.similarity else DEFAULT_SIMILARITY))

    # ---- 投影：分布视图的簇图（`mm-vector --all --project 2` 的真实 px/py × 上面那份簇）----
    projection = None
    if q.project and shell.kind is not None and want("projection"):
        projection = _projection_of(run, base, ws_id, shell.kinds, clusters, clause.effective_where)

    # ---- 分组：`mm-agg` 在**当前筛选结果**上分组（与结果行同一个 `--where`）----
    groups = None
    if q.group and q.group != "none" and shell.kind is not None and want("groups"):
        groups = _groups_of(run, base, ws_id, shell.kinds, clause.effective_where,
                            q.group, q.measure)


    # 关系条件的「区内 M 人」：展开出的人 ∩ 区里的作者（两个数都来自真命令）
    # **只在这次真算了分面时才给这个数**：`only=rows` 的局部请求里 `author_counts` 是空的 ⇒
    # 交集恒为 0 ⇒ 页面会写「这条条件筛不出东西」。**算不了就说算不了**，不拿 0 冒充读数。
    if clause.graph is not None:
        if want("facets"):
            clause.graph["in_zone"] = len({str(value) for value in clause.graph["author_ids"]}
                                   & {str(value) for value in facets.author_counts})
        else:
            clause.graph["in_zone"] = None

    return _WsRelations(
        clusters=clusters, groups=groups, network=network, projection=projection)

def _ws_search(shell, facets, q, base, run, want) -> _WsSearch:
    """「加东西 · 搜索」：在总库里按正文找候选。"""

    statement = q.statement

    # ---- 「加东西 · 搜索」：在**总库**里按正文找（⑦）----
    #  **不给 `--workspace`**：这一栏的语义是「去总库里找」，区只用来标「已在区里」。
    #  谓词是 `body_text contains …`（`--where` 里唯一能表达「正文里出现过」的写法）。
    search_result = None
    if q.search is not None and want("search"):
        needle = str(q.search).strip().replace('"', "")
        joins = [name for name in str(q.search_kind or "").split(",") if name.strip()]
        joins = [name.strip() for name in joins] or [name for name in shell.live_kinds]
        buckets: list[dict] = []
        errors: list[str] = []
        commands: list[str] = []
        #: 「语义 / 字面」两档：**两条不同的命令形态**——字面 = `--where body_text contains …`；
        #: 语义 = 同一条命令的语句形态 `--statement`。
        semantic_mode = str(q.search_mode or "").lower() in ("semantic", "sem", "similar")
        for name in joins:
            clause = f'body_text contains "{needle}"'
            window = []
            if q.search_from and str(q.search_from).isdigit():
                window.append(f"created_at >= {int(str(q.search_from))}")
            if q.search_to and str(q.search_to).isdigit():
                window.append(f"created_at < {int(str(q.search_to))}")
            if window:
                clause = "(" + clause + ") and (" + " and ".join(window) + ")"
            if semantic_mode:
                statement, problem = _similar_statement(
                    name, " and ".join(window) or None,
                    "src_id,author_id,created_at,voteup_count,body_text", needle, 24)
                if problem:
                    errors.append(f"{name}: {problem}")
                    continue
                argv = ["mm-relational", "--json", *base, "--statement", statement]
            else:
                argv = ["mm-relational", "--json", *base, "--kind", name,
                        "--where", clause,
                        "--select", "src_id,author_id,created_at,voteup_count,body_text",
                        "--limit", "24"]
            commands.append(" ".join(argv))
            code, document, message = _json_of(run, argv)
            if code != 0:
                errors.append(f"{name}: {message.strip() or code}")
                continue
            for row in _as_dicts(document):
                row["kind"] = name
                buckets.append(row)
        buckets.sort(key=lambda row: (-int(row.get("voteup_count") or 0),
                                      str(row.get("src_id"))))
        search_result = {
            "q": needle,
            "mode": "semantic" if semantic_mode else "literal",
            "kinds": joins,
            "from_year": q.search_from, "to_year": q.search_to,
            "rows": [{
                "kind": row.get("kind"),
                "src_id": row.get("src_id"),
                "title": _title_of(row.get("body_text")),
                "author_id": row.get("author_id"),
                "at": row.get("created_at"),
                "year": _year_of(row.get("created_at"), facets.timezone),
                "voteup": row.get("voteup_count"),
                "in_zone": (str(row.get("kind")), str(row.get("src_id"))) in shell.member_keys,
            } for row in buckets[:60]],
            "matched": len(buckets),
            "in_zone": sum(1 for row in buckets
                           if (str(row.get("kind")), str(row.get("src_id"))) in shell.member_keys),
            "command": commands[0] if commands else None,
            "commands": commands,
            "error": "; ".join(errors) or None,
        }

    return _WsSearch(
        result=search_result, statement=statement)

def _ws_time(shell, clause, colprof, facets, base, run, want, ws_id) -> _WsTime:
    """时间：页头的内容时间区间 + 按类的真月桶。"""

    # 页头那一格「内容时间 from → to」：**一条** `mm-agg` 的 min/max 读数
    # （不给 `--by` 就是描述统计，只剩一组「全部」）。口径是**区级**（与页头的
    # 「N 条」「N 位作者」同一层），所以用 `zone_kinds` 而不是当前选中的类。
    time_span = {"from": None, "to": None}
    if facets.zone_kinds and want("span"):
        span_code, span_doc, _span_text = _json_of(
            run, ["mm-agg", "--json", *base, "--workspace", ws_id, "--kind", *facets.zone_kinds,
                  "--measure", "min:created_at,max:created_at"])
        per = ((span_doc or {}).get("total") or {}).get("per_measure") or {}
        low = (per.get("min:created_at") or {}).get("value")
        high = (per.get("max:created_at") or {}).get("value")
        zone = (span_doc or {}).get("timezone") or facets.timezone
        time_span = {"from": _month_of(low, zone), "to": _month_of(high, zone),
                     "code": span_code, "scope": "zone"}

    # ---- 时间视图：**按类分行的真月桶**（`mm-agg --by @month`，每类一条）----
    # 稿子 `timelineHTML` 是**每类一行柱子**，而 `mm-agg` 一次只认一个 `--by` 组合
    # （`--by kind @month` 的第二个维度会被丢掉），所以这里每类一条，且**只给有
    # `created_at` 的类**：`user` 没有时间列，给它画时间轴就是编一条不存在的曲线。
    months = None
    if want("months") and shell.kinds:
        series = []
        for one in shell.kinds:
            known = {str(name) for name in (colprof.columns_by_kind.get(one) or [])}
            has_time = ("created_at" in known) if known else (one != "user")
            series.append({"kind": one,
                           "months": (_months_of(run, base, ws_id, [one], clause.effective_where)
                                      if has_time else None)})
        months = {"dim": "kind",
                  "kinds": [piece["kind"] for piece in series],
                  "series": series,
                  "timezone": next((piece["months"].get("timezone") for piece in series
                                    if piece["months"] and piece["months"].get("timezone")),
                                   None),
                  "total": sum(int((piece["months"] or {}).get("total") or 0)
                               for piece in series),
                  "error": None}

    return _WsTime(
        months=months, span=time_span)

def _ws_shell_tail(shell, clause, rel, rows, timeline, found, base, run, want) -> _WsShellTail:
    """页头读数（head / 观测时间）与「这次真算了哪几块」。"""

    info_code, info, info_text = (
        _json_of(run, ["mm-info", "--json", *base]) if want("shell") else (0, None, ""))
    # D-100：页头给的是**观测时间**（`mm-stats` 的 `commits[-1].committed_at`），版本号
    # （head / 区锚）只进 `title`。`mm-stats` 是只读命令（report 模式开库，不取锁）。
    stats_code, stats_doc, _stats_text = (
        _json_of(run, ["mm-stats", "--json", *base]) if want("shell") else (0, None, ""))
    observed_at = _observed_time(stats_doc)

    disabled_keys = list(WORKSPACE_DISABLED)
    can_write = not shell.anonymous
    # **下拉不能空**（B-2）：区里还没有成员时退到 `mm-info` 的活行名单，不是手写常量表。
    # **这次真算了哪几块**：页面据此把响应合并进上一份载荷。`semantics` / `graph` /
    # `hybrid` 是**结果行的副产物**，只要这次算了 `rows` 就跟着算好了。
    computed = []
    for name, produced in (("shell", want("shell")), ("rows", want("rows")),
                           ("graph", clause.graph is not None),
                           ("semantics", rows.semantics is not None),
                           ("hybrid", rows.hybrid_result is not None),
                           ("clusters", rel.clusters is not None),
                           ("groups", rel.groups is not None),
                           ("facets", want("facets")), ("columns", want("columns")),
                           ("questions", want("questions")), ("span", want("span")),
                           ("months", timeline.months is not None),
                           ("search", found.result is not None),
                           ("projection", rel.projection is not None)):
        if produced:
            computed.append(name)

    return _WsShellTail(
        can_write=can_write, computed=computed, disabled_keys=disabled_keys, info=info,
        info_code=info_code, observed_at=observed_at)

def workspace(run, base: list[str], ws_id: str, *, kind: str | None = None,
              where: str | None = None, limit: int = 50,
              similar: str | None = None, statement: str | None = None,
              hops: int | None = None, seed: str | None = None,
              direction: str = "out", hybrid: bool = False, order: str = "auto",
              query: str | None = None, follower: str | None = None,
              hybrid_k: int | None = None, min_vote: int | None = None,
              similarity: float | None = None, cluster: bool = False,
              group: str | None = None, measure: str = "count",
              only: str | None = None, select: str | None = None,
              sort: str | None = None, project: bool = False,
              search: str | None = None, search_kind: str | None = None,
              search_from: str | None = None, search_to: str | None = None,
              search_mode: str | None = None,
              facet_where_year: str | None = None,
              facet_where_author: str | None = None,
              net_seed: str | None = None, net_hops: int | None = None,
              sim_threshold: float | None = None, row: str | None = None,
              anonymous: bool | None = None) -> dict:
    """区一屏的数据装配：**每一格都标着它来自哪条命令的哪个字段**（见下方 sources）。

    **页面加载时不调任何写命令的 dry-run**：观测时间因此不显示，只有点了「检查更新」才由
    `mm-workspace --update --dry-run` 给出时间区间；而「3 条有更新」这个数**命令面不提供**。
    `kind` 收**逗号分隔的多类**：多类只在「各类都有这一列」时才允许进 `--where`。
    稿子的 `state.classes` 空数组**不是**「什么都不查」（那个条件整个不生效 ⇒ 六类全回来），所以
    「全都不勾」是合法状态、等号右边是「全部」：页面发 `kind=ALL`，这里按区里真有的类展开。
    """
    kinds = [piece.strip() for piece in str(kind or "").split(",") if piece.strip()]
    kind = kinds[0] if kinds else None
    want_all_kinds = any(str(piece).upper() == "ALL" for piece in kinds)
    if want_all_kinds:
        kinds = []

    # ---- 抽屉那一格：`row=<kind>/<src_id>` 是**另一个请求**（点开一行才发）----
    #
    # 抽屉要的三格读数在内容行上取不到：**版本数**与**所在（在哪些区）**只在
    # `mm-status` 的 `items[0].versions / workspaces` 上。50 行各跑一次是不行的，
    # 所以这一格只在点开一行时补一条读命令（与 `mainlib` 抽屉的 `row=` 同一手法）。
    if row:
        row_kind, _, row_src = str(row).partition("/")
        if not row_kind or not row_src:
            return {"screen": "workspace-row", "ws_id": ws_id, "kind": None,
                    "src_id": None, "status": None,
                    "error": "row= 要写成 `<kind>/<src_id>`"}
        status_code, status_doc, status_text = _json_of(
            run, ["mm-status", "--json", *base, "--kind", row_kind,
                  "--src_id", row_src, "--workspace", ws_id])
        entry = ((status_doc or {}).get("items") or [None])[0]
        return {"screen": "workspace-row", "ws_id": ws_id,
                "kind": row_kind, "src_id": row_src, "status": entry,
                "error": None if status_code == 0 else status_text,
                "sources": {"版本数 / 所在": "mm-status --json → items[0].versions / workspaces"}}
    # `only`：**这次只算哪几块**（`rows,graph,facets,columns,questions,span,groups,clusters,shell`）。
    # 不给 = 全算（首屏）。给了就只跑那几块的命令——"加一个条件只多它自己那一条"
    # 靠的就是这个参数：页面改条件时只请求 `rows`，不会把 9 条命令重跑一遍。
    q = _WsRequest(
        kind=kind, where=where, limit=limit, similar=similar, statement=statement,
        hops=hops, seed=seed, direction=direction, hybrid=hybrid, order=order,
        query=query, follower=follower, hybrid_k=hybrid_k, min_vote=min_vote,
        similarity=similarity, cluster=cluster, group=group, measure=measure,
        only=only, select=select, sort=sort, project=project, search=search,
        search_kind=search_kind, search_from=search_from, search_to=search_to,
        search_mode=search_mode, facet_where_year=facet_where_year,
        facet_where_author=facet_where_author, net_seed=net_seed, net_hops=net_hops,
        sim_threshold=sim_threshold, row=row, anonymous=anonymous)

    parts = {piece.strip() for piece in str(q.only or "").split(",") if piece.strip()}

    def want(name: str) -> bool:
        return not parts or name in parts

    shell = _ws_zone_shell(q, base, kinds, run, want, want_all_kinds, ws_id)
    colprof = _ws_column_profiles(shell, q, base, run, want)
    clause = _ws_relation_clause(q, base, run)
    rows = _ws_result_rows(shell, clause, q, colprof, base, run, want, ws_id)
    facets = _ws_facets(shell, clause, colprof, q, base, run, want, ws_id)
    people = _ws_people(facets, base, run, want)
    questions = _ws_questions(shell, people, colprof, base, run, want, ws_id)

    # 加进区：另一个区的号（`mm-workspace --list --json` 的 items，**同一个来源**）。
    # 跨区"移动"没有命令（`WORKSPACE_DISABLED["cross_workspace_move"]`），但"加进区 X"
    # 就是一次 `mm-ws-add --workspace X --ids`——所以菜单里能列出别的区。
    zones = [{"ws_id": item.get("ws_id"), "name": item.get("name"),
              "main": bool(item.get("main"))}
             for item in shell.items if item.get("ws_id") != ws_id]

    cols = _ws_columns_payload(colprof, shell)
    rel = _ws_relations(shell, clause, facets, q, base, run, want, ws_id)
    found = _ws_search(shell, facets, q, base, run, want)
    timeline = _ws_time(shell, clause, colprof, facets, base, run, want, ws_id)
    tail = _ws_shell_tail(shell, clause, rel, rows, timeline, found, base, run, want)
    return {
        **_ws_payload_head(shell, facets, tail, base, ws_id),
        **_ws_payload_rows(shell, rows, rel, clause, found, q, want, ws_id),
        **_ws_payload_mid(shell, facets, colprof, cols, people, questions, zones,
                          timeline),
        **_ws_payload_tail(shell, facets, rows, rel, clause, cols, people, found,
                           timeline, tail, q, want),
    }

# ---------------------------------------------------------------- 抽屉 / 完整页（D-04 的两级）

#: 容器（完整页）与末梢（抽屉）——D-04 定的：人 / 问题是容器，其余是末梢。
CONTAINERS = {"user": "person", "question": "question"}
#: 末梢：回答 / 文章 / 想法 / 评论（抽屉，只读、一次一个、唯一出口是"变成完整页"）。
LEAVES = ("answer", "article", "pin", "comment")

#: 这三屏做不了的事（写在各屏自己身上，用户当场知道为什么）。
PAGE_DISABLED = {
    "provenance": DISABLED["provenance"],
    "naming": DISABLED["naming"],
    "undo": DISABLED["undo"],
    "role_change": DISABLED["role_change"],
    "last_checkup": DISABLED["last_checkup"],
    "constant_columns": DISABLED["constant_columns"],
    "answer_sort": {
        "label": "按赞数排序",
        "reason": "问题页的回答**默认不排序**：`--order` 一次只能单列，而降序要写成 "
                  "`--order=-voteup_count`（等号形式）。一个问题的回答通常很少，"
                  "按赞数排的收益要在**真实回答数**上才看得见——本页不写任何"
                  "「平均几条回答」的常量：那是要按命令算的数，不是页面上的字。",
    },
    "write": {
        "label": "在抽屉里改东西",
        "reason": "D-04：**抽屉只读**。要改请先「变成完整页」，或用左侧工作台",
    },
}


def _literal(kind: str, src_id: str) -> str:
    """谓词的字面量：**数字列不加引号、文本列加引号**（混用会给出"错了但不报错"的答案）。"""
    numeric = kind in ("answer", "article", "pin", "comment", "question")
    return str(src_id) if numeric else f"'{src_id}'"


def _as_dicts(document) -> list[dict]:
    """`mm-relational --json` 的 `rows` 是**位置数组**（与 `columns` 对齐），不是字典。

    这里只做一次对齐（`dict(zip(columns, row))`）；**列名来自命令自己的 `columns`**，
    所以不在这里抄一份 schema。
    """
    columns = [str(column).split(".", 1)[-1] for column in
               ((document or {}).get("columns") or [])]
    rows = (document or {}).get("rows") or []
    return [dict(zip(columns, row)) for row in rows]


def _observed_time(stats) -> str | None:
    """最新提交点的**观测时间**（`mm-stats --json → commits[]`，取最后一条）。

    D-100：页面上不出现「钉在 #N」，一律给观测时间（epoch 秒 → 本地 `YYYY-MM-DD HH:MM`）；
    拿不到就 `None`（页面显示 `—`，不造一个时间）。
    """
    commits = (stats or {}).get("commits") or []
    if not commits:
        return None
    stamp = commits[-1].get("committed_at")
    if stamp is None:
        return None
    import datetime

    try:
        moment = datetime.datetime.fromtimestamp(int(stamp))
    except (TypeError, ValueError, OSError):
        return None
    return moment.strftime("%Y-%m-%d %H:%M")


def _table(document, kind: str | None = None) -> dict:
    """`mm-relational --json` 的（位置数组）→ 一张**带身份列**的表。

    行是「位置数组 + columns」，而抽屉/点击要用 `row.kind` 与 `row.src_id` 定位到**哪一类
    的哪一条**：少了 `kind`，前端拿到 `undefined`，抽屉就打不开（B-3）。身份列由**这一层**
    补，且只补这一处（不指望每条查询都记得 `--select kind`）。
    """
    if not document:
        return {"columns": [], "rows": []}
    qualified = [str(name) for name in (document.get("columns") or [])]
    columns = [name.split(".", 1)[-1] for name in qualified]
    #: 一格属于哪一类：`--select` 写成 `kind.列` 时前缀就是它（单类时前缀也是同一个 kind）。
    seat_kind = [name.split(".", 1)[0] if "." in name else None for name in qualified]
    #: **跨类投影**：每列都带 `kind.` 前缀、而且前缀不止一个类。而 `--select`
    #: **不能选 `kind`**（命令原话「`kind` 不是这些 kind 的列」），所以"这一行是哪一类"
    #: 只能从**哪一类的 `src_id` 不是缺格哨兵**读出来（另一类的座位一律是 `∅`）。
    cross = len({seat for seat in seat_kind if seat}) > 1
    if cross:
        # 两类各有一个同名座位（`answer.src_id` / `article.src_id`）：不能
        # `dict(zip(...))` ——后一个会把前一个覆盖掉（答案行的 `src_id` 变成 `∅`）。
        ordered = ["kind", "src_id"] + [name for name in dict.fromkeys(columns)
                                        if name not in ("kind", "src_id")]
        rows = []
        for raw in document.get("rows") or []:
            cells = dict(enumerate(raw))
            row_kind = next((seat_kind[seat] for seat, name in enumerate(columns)
                             if name == "src_id" and seat_kind[seat]
                             and cells.get(seat) not in (None, "", _EMPTY_CELL)), None)
            row: dict = {}
            for name in ordered:
                if name == "kind":
                    row["kind"] = row_kind
                    continue
                seat = next((index for index, bare in enumerate(columns)
                             if bare == name and seat_kind[index] == row_kind), None)
                value = cells.get(seat) if seat is not None else None
                row[name] = None if value == _EMPTY_CELL else value
            rows.append(row)
        return {"columns": ordered, "rows": rows}
    rows = []
    for raw in document.get("rows") or []:
        row = dict(zip(columns, raw))
        row.setdefault("kind", kind)
        row.setdefault("src_id", row.get("src_id"))
        rows.append(row)
    return {"columns": ["kind", "src_id"] + [name for name in columns
                                             if name not in ("kind", "src_id")],
            "rows": rows}


def _profile_columns(run, base: list[str], kind: str) -> list[str] | None:
    """`mm-profile --json` → 这一类的**声明列**（抽屉要「这一条的全部列」）。

    **不在这里抄一份 schema**：列名就是命令的读数。拿不到就返回 `None`，抽屉退回缺省投影
    并在页面上说明。
    """
    code, document, _text = _json_of(run, ["mm-profile", "--json", *base])
    if code != 0 or not document:
        return None
    names = [str(item.get("column")) for item in (document.get("columns") or [])
             if str(item.get("kind")) == kind]
    return names or None


def _row_of(run, base: list[str], kind: str, src_id: str, *,
            select: str | None = None):
    argv = ["mm-relational", "--json", *base, "--kind", kind,
            "--where", f"src_id == {_literal(kind, src_id)}", "--limit", "1"]
    if select:
        argv += ["--select", select]
    code, document, text = _json_of(run, argv)
    rows = _as_dicts(document)
    if rows:
        rows[0]["kind"] = kind
    return code, (rows[0] if rows else None), text


def _events_of(run, base: list[str], kind: str, src_id: str) -> dict:
    code, document, text = _json_of(
        run, ["mm-event", "--of", f"{kind}/{src_id}", "--json", *base])
    return {"code": code, "events": (document or {}).get("events") or [],
            "error": None if code == 0 else text}


def content(run, base: list[str], kind: str, src_id: str) -> dict:
    """抽屉（`12-screen-content-drawer-v3`）：**只读、一次一个、末梢没有完整页**。

    **B-5**：`--json` 的缺省投影只有 `src_id` + 摘要列，抽屉要的是「这一条的**全部列**」——
    列名从 `mm-profile --json` 的 `columns[]` 拿（不抄 schema），拿不到就退回缺省投影并在
    `notes` 里说明。**正文**用 `body_text`；`body_html` **不是正文来源**，页面上只报字符数。
    """
    columns = _profile_columns(run, base, kind)
    select = None
    if columns:
        select = ",".join(name for name in columns if name != "kind")
    code, row, text = _row_of(run, base, kind, src_id, select=select)
    events = _events_of(run, base, kind, src_id)
    # 观测时间 / 版本序列：`mm-history <kind> <src_id> --json`（只读，不读向量）。
    observed = _observed_of(run, base, kind, src_id)
    # 「改过几次」的另一半：**那一版改成什么**（`mm-version --json`，缺省 at=head）。
    # 两个读的是同一个 key、同一份版本账；只给 `versions` 的话那个「几次」无法核查。
    version = version_of(run, base, kind, src_id)
    container = CONTAINERS.get(kind)

    # 作者的**名字**：稿子 `.cw-auth` 写的是「张三」，不是一串 id。
    # 一行 `mm-relational --kind user --where src_id == …`，拿不到就退回 id（不编造）。
    author_name = None
    author_handle = None
    if row is not None and row.get("author_id") not in (None, ""):
        u_code, user, _u_text = _row_of(run, base, "user", str(row["author_id"]))
        if u_code == 0 and user is not None:
            author_name = (user.get("name") or user.get("url_token")
                           or user.get("headline") or None)
            author_handle = user.get("url_token") or None

    # 稿子 `12` L341 的 `.cw-title` 写的是**问题标题**（「为什么年轻人越来越「卷」？」），
    # 不是回答正文的第一句。所以回答要带一段上下文：它挂在哪个问题下。
    context = None
    if row is not None and kind == "answer" and row.get("question_id") not in (None, ""):
        q_code, parent, _q_text = _row_of(run, base, "question",
                                          str(row["question_id"]))
        context = {"kind": "question", "src_id": str(row["question_id"]),
                   "title": (parent or {}).get("title")}

    return {
        "screen": "content",
        "store": _flag_path(base, "--store"),
        "app_db": _flag_path(base, "--app-db"),
        "kind": kind,
        "src_id": src_id,
        "row": row,
        "context": context,
        "columns": None if row is None else [key for key in row if key != "kind"],
        "error": None if code == 0 else text,
        "exists": row is not None,
        "events": events,
        # 稿子 `12` L355-360 的三行：观测（什么时候去看的）/ 版本（共几个、你在看第几个）/
        # 出处（从哪儿收录的）。前两个来自 `mm-history`（D-100：给时间，不钉 #N），
        # 第三个来自**内容行+它挂在哪个内容下**——库里没有"第几页"这一列。
        "observed_at": observed["observed_at"],
        "observed_version": observed["current"],
        "versions": {"total": observed["total"],
                     "current": observed["current"],
                     "items": observed["items"],
                     "error": observed["error"]},
        # 「这一版是怎么来的」：`mm-version --json` 的忠实转发（columns / changed /
        # previous_seq / n_versions / dead_seq 都是命令的原话）。`versions` 回答「改过
        # 几次」，`version` 回答「那次改成什么」——同一件事的两半，同一次打开都在。
        "version": version,
        "source": _source_of(kind, src_id, row, context),
        # 稿子 `.cw-auth`：名字 + 机构章。机构这一列库里没有 → 不画，也不编。
        "author": {"src_id": row.get("author_id") if row else None,
                   "name": author_name,
                   "handle": author_handle},
        # 末梢（回答/文章/想法/评论）**没有完整页**：稿子 `12` L395 明写
        # 「内容是末端，没有完整页，所以底栏没有「加宽」，也没有「打开完整页」」。
        # 容器（人/问题）才有完整页 —— 那是它们的 `.goto` 出口，不属于这颗抽屉。
        "full_page": (None if container is None else
                      {"screen": container, "src_id": src_id,
                       "label": "变成完整页"}),
        "read_only": True,
        # 抽屉的列**来自命令**：`mm-profile --json → columns[].column`（这一类的全部列）
        "column_source": ("mm-profile --json → columns（kind 相符者）→ "
                          "mm-relational --select <这些列> --json"
                          if columns else
                          "缺省投影（mm-profile 没给出这一类的列）"),
        # B-4 / B-10 / B-11 的要求是**拿掉**（整行拿掉、按钮拿掉），不是灰着——灰着会让人以为只是
        # 没开。末梢**没有完整页**（稿子 L395），所以改口说清楚「去左侧工作台」。
        "disabled": [{"key": "write", **{
            **PAGE_DISABLED["write"],
            "reason": ("D-04：**抽屉只读**，不改内容本身。"
                       + ("要改请先「变成完整页」，或用左侧工作台" if container
                          else "内容没有完整页，要改请用左侧工作台")),
        }}],
        "sources": {
            "这一行的列": f"mm-relational --kind {kind} --where src_id == … --json → rows[0]",
            "正文": "rows[0].body_text（纯文本，按换行分段）",
            "事件归属": "mm-event --of <kind>/<src_id> --json → events",
            "观测": f"mm-history {kind} <src_id> --json → versions[].committed_at（本地时间）",
            "版本": f"同一份 mm-history → versions 的条数；「你在看第几个」= 活版在序列里的位置",
            "这一版的列值与差异": (f"mm-version --kind {kind} --src_id {src_id} --json → "
                                  "columns / changed（与上一版逐列比）/ previous_seq / "
                                  "n_versions / dead_seq"),
            "出处": "内容行上**没有**来源列（出处只落在申请行的 task_key 上）——这里只给"
                    "它挂在哪个内容下（answer 的 question_id + 问题标题）",
        },
    }


def _month_buckets(rows, start_year: int, years: int = 8) -> dict:
    """把一批行按**月**落进 96 格（8 年 × 12 月），给时间页签的柱图用。

    稿子 `22` L727-761 是 `repeat(96,1fr)` 的 96 条 `.bcol`，纵轴 `repeat(8,1fr)` 的
    8 个年份标签。所以格子数是**写死的 96**，这里只负责把行放进去。
    月份用 `_month_of`（与工作区同一套时区口径），**不自己算本地时间**。
    """
    buckets = [{"month": None, "count": 0, "weight": 0} for _ in range(years * 12)]
    for index in range(years * 12):
        year = start_year + index // 12
        buckets[index]["month"] = f"{year:04d}-{index % 12 + 1:02d}"
    by_month = {bucket["month"]: bucket for bucket in buckets}
    low, high = buckets[0]["month"], buckets[-1]["month"]
    outside = 0
    for row in rows:
        month = _month_of(row.get("created_at"), None)
        if month is None or month < low or month > high:
            outside += 1
            continue
        by_month[month]["count"] += 1
        try:
            by_month[month]["weight"] += int(row.get("voteup_count") or 0)
        except (TypeError, ValueError):
            pass
    tallest = max([bucket["count"] for bucket in buckets] + [0])
    return {"start_year": start_year, "years": years, "buckets": buckets,
            "max": tallest, "outside": outside}


def _start_year(rows, fallback: int = 2019) -> int:
    """柱图的起年：**第一行内容所在的年**（稿子「2019-04 起」就是这么来的）。"""
    years = [int(month[:4]) for month in
             (_month_of(row.get("created_at"), None) for row in rows) if month]
    return min(years) if years else fallback


def _projection(run, base: list[str], ws: str | None,
                keys: list[tuple[str, str]], label: str, unit: str) -> dict:
    """人页 / 问题页的「全部投影进来」：**差集现算**，页面不自己拼数字。

    `keys` 是这一页已取到的那批 `(kind, src_id)`；区成员键走 `mm-workspace --members --json`，
    与区屏 `member_keys` 同一口径——这是「已在区里」的**唯一来源**。三条按不住的理由都是读出来
    的：没带 `?ws=`、成员表读不到（`reason` 带退出码与原文）、差集为空。
    """
    keys = list(dict.fromkeys((str(kind), str(src_id)) for kind, src_id in keys))
    total = len(keys)
    if not ws:
        return {
            "ws": None, "total": total, "already": 0, "keys": [],
            "zone_total": None,
            "reason": (f"URL 里没有 `?ws=`：这一页不知道{label}要投影进哪个区"
                       "（本页地址后面加 `?ws=<区>` 才带得上）。"),
            "error": None,
        }
    code, document, text = _json_of(
        run, ["mm-workspace", "--members", ws, "--json", *base])
    if code != 0:
        return {
            "ws": ws, "total": total, "already": 0, "keys": [], "zone_total": None,
            "reason": (f"读不到区 `{ws}` 的成员表（`mm-workspace --members` 退出码 {code}）："
                       + (text.strip() or "命令没有回话")),
            "error": text,
        }
    members = (document or {}).get("items") or []
    member_keys = {(str(item.get("kind")), str(item.get("src_id"))) for item in members}
    missing = [[kind, src_id] for kind, src_id in keys
               if (kind, src_id) not in member_keys]
    already = total - len(missing)
    reason = None
    if not missing:
        reason = (f"{label}的 {total} {unit}都已在 `{ws}` 里"
                  f"（区里现有 {len(members)} 条成员）。")
    return {"ws": ws, "total": total, "already": already, "keys": missing,
            "zone_total": len(members), "reason": reason, "error": None}


def _member_key_set(run, base: list[str], ws: str | None) -> set | None:
    """区成员键 `{(kind, src_id)}`——与区屏 `member_keys` / `_projection` **同一口径**。

    没带 `?ws=` ⇒ `None`（**不知道**他在哪个区，不是「不在区里」）；命令失败也 `None`。
    """
    if not ws:
        return None
    code, document, _text = _json_of(
        run, ["mm-workspace", "--members", ws, "--json", *base])
    if code != 0:
        return None
    return {(str(item.get("kind")), str(item.get("src_id")))
            for item in (document or {}).get("items") or []}


def _stamp_text(stamp) -> str | None:
    """epoch 秒 → 本地 `YYYY-MM-DD HH:MM`（**观测时间**；拿不到就 `None`）。"""
    if stamp is None:
        return None
    import datetime

    try:
        moment = datetime.datetime.fromtimestamp(int(stamp))
    except (TypeError, ValueError, OSError):
        return None
    return moment.strftime("%Y-%m-%d %H:%M")


def _observed_of(run, base: list[str], kind: str, src_id: str) -> dict:
    """一条实体的**观测时间**与**版本序列**（`mm-history <kind> <src_id> --json`）。

    D-100：观测一律给**时间**；版本只报「共几个 / 你在看第几个」，`seq` 留载荷里备查、不当
    `#N` 画出来。
    """
    code, document, text = _json_of(
        run, ["mm-history", str(kind), str(src_id), "--json", *base])
    versions = (document or {}).get("versions") or []
    items: list[dict] = []
    current = None
    for index, item in enumerate(versions, start=1):
        items.append({"seq": item.get("seq"),
                      "observed_at": _stamp_text(item.get("committed_at")),
                      "dead": item.get("dead_seq") is not None})
        if item.get("dead_seq") is None:
            current = index
    return {
        # 最新一次观测 = 最后那一版的入库时间（版本账里 head 那一版总是活的）。
        "observed_at": (items[-1]["observed_at"] if items else None),
        "total": (len(items) if code == 0 else None),
        "current": current,
        "items": items,
        "error": None if code == 0 else text,
    }


def version_of(run, base: list[str], kind: str, src_id: str,
               at: int | None = None) -> dict:
    """某一刻可见的那一版：列值 + 与上一版的差异（`mm-version --json` 的忠实转发）。

    「改过几次」（`mm-history`）与「那次改成什么」（本函数）是同一件事的两半。`at` 是**版本 seq**
    （缺省 = `head`），属于**库内部编号**（D-100）：只许进 URL、命令与 `title`，页面可见文字一律
    用 `committed_at` 或「第 N 版」。**差异不在这里算**：`changed` / `previous_seq` / `n_versions` /
    `dead_seq` 全是命令原话。失败时交回 `command` / `error` / `code`——不抛、不编。
    """
    moment = None if at in (None, "") else int(at)
    argv = ["mm-version", "--json", *base, "--kind", str(kind), "--src_id", str(src_id)]
    if moment is not None:
        argv += ["--at", str(moment)]
    code, out, err = run(argv)
    document = _json_out(out) if code == 0 else None
    if code != 0 or document is None:
        return {"screen": "content-version", "command": "mm-version", "code": code,
                "error": err.strip() or out.strip() or "mm-version 没有回话",
                "kind": kind, "src_id": src_id, "at": moment}
    payload = {"screen": "content-version", "command": "mm-version", "code": 0,
               "error": None, "kind": kind, "src_id": src_id}
    payload.update(document)
    return payload


def _people_of_nodes(run, base: list[str], nodes: list[dict],
                     member_keys: set | None) -> list[dict]:
    """图里的一批**用户节点** → 补 `name` / `follower_count` / `in_zone`。

    名字与粉丝数只发**一条** `src_id in [...]`（与出边同一份字段）；区成员键由
    `_member_key_set` 给。库里没有这一行 ⇒ `in_library=False`，名字/粉丝为 `null`。
    """
    ids = [str(node.get("src_id")) for node in nodes
           if node.get("kind") == "user" and node.get("src_id") is not None]
    found: dict[str, dict] = {}
    if ids:
        code, document, _text = _json_of(
            run, ["mm-relational", "--json", *base, "--kind", "user",
                  "--where", ("src_id in ["
                              + ", ".join(_quote(one) for one in ids[:PEOPLE_KEY_LIMIT])
                              + "]"),
                  "--select", "src_id,name,url_token,follower_count",
                  "--limit", str(PEOPLE_KEY_LIMIT)])
        if code == 0:
            found = {str(row.get("src_id")): row for row in _as_dicts(document)}
    out: list[dict] = []
    for node in nodes:
        item = dict(node)
        src_id = (str(node.get("src_id"))
                  if node.get("src_id") is not None else None)
        person = found.get(src_id) if src_id else None
        item["url_token"] = node.get("url_token") or (person or {}).get("url_token")
        item["name"] = (person or {}).get("name")
        item["follower_count"] = (person or {}).get("follower_count")
        item["in_library"] = person is not None
        item["in_zone"] = (None if member_keys is None
                           else ((str(node.get("kind")), str(src_id)) in member_keys))
        out.append(item)
    return out


def _crawl_scope_of(row) -> dict:
    """人页「抓取」那一格：`detail_state` / `depth` 是**采集深度列**（同一份信息）。

    取值语义只从代码里取：`relational/merge.py` 的 `DEPTH_FULL, DEPTH_LIST, DEPTH_BODY`
    与 `relational/loader.py` 的注释。`found_via` 在这份库里**全空**，所以只报值、不解释。
    """
    row = row or {}
    state = row.get("detail_state")
    depth = row.get("depth")
    found = row.get("found_via")
    labels = {"full": "详情页（资料页全量）",
              "list": "列表投影（只有列表页那几列）",
              "body": "正文里捎带出来的"}
    label = labels.get(str(state)) if state is not None else None
    if label is None and depth is not None:
        try:
            label = {0: labels["full"], 1: labels["list"],
                     2: labels["body"]}.get(int(depth))
        except (TypeError, ValueError):
            label = None
    text = label
    if text is not None and depth is not None:
        text = f"{text} · depth={depth}"
    return {
        "detail_state": state,
        "depth": depth,
        "found_via": found,
        "label": label,
        "text": text,
        "note": ("`detail_state` / `depth` 是采集深度列（`merge.py` 的 "
                 "`DEPTH_FULL, DEPTH_LIST, DEPTH_BODY = 0, 1, 2`：详情页 / 列表投影 / "
                 "正文里捎带出来）。稿子的「资料页 + 一跳关系」对不上任何一列："
                 "库里没有「一跳关系抓过没有」这一列（`found_via` 这一列在整份库里都是空的）"
                 "——所以这一格只报真实的两列，不编抓手。"),
    }


def _source_of(kind: str, src_id: str, row, context) -> dict:
    """抽屉「出处」那一格：**库里能追到的只有"挂在哪个内容下"**。

    内容行没有来源列——与 `DISABLED["provenance"]` 同一条事实（出处只落在申请行的
    `task_key` 上，没落到内容行）。所以页码一律 `null`，理由写在 `note` 里，
    不编「第 1 页」。
    """
    parent = context or {}
    title = parent.get("title")
    url = _origin_url(kind, row or {})
    if kind == "answer":
        text = (f"从问题《{title}》的回答列表里收录" if title
                else "按回答编号直接收录（这一条没有关联到问题标题）")
    elif kind == "article":
        text = "从专栏文章页收录"
    elif kind == "pin":
        text = "从想法页收录"
    elif kind == "comment":
        text = "从它所在的那条内容下收录"
    else:
        text = f"按 {kind}/{src_id} 收录"
    return {
        "kind": kind,
        "src_id": src_id,
        "url": url or None,
        "page": None,
        "parent": (parent or None),
        "text": text,
        "note": ("库里没有「来自第几页 / 抓取来源」这一列（出处只落在申请行的 "
                 "`task_key` 上，没落到内容行，与 `DISABLED[\"provenance\"]` 同一条事实）"
                 "——这一格只能给出它挂在哪个内容下。"),
    }


def person(run, base: list[str], user_id: str, ws: str | None = None) -> dict:
    """人的完整页（`22-person-page-v3-io`）：人是**容器**。

    `ws` 是 `?ws=` 带来的区：只有它才能回答「他的内容还有几条没进这个区」，没带就说清原因。
    """
    # 稿子的名头要 name / url_token / headline / is_org / follower_count 这几列。
    # 缺省投影对 `user` 只给 src_id + headline —— 不 `--select` 就拿不到名字，
    # 页面会退成"用户 <id>"。列名与抽屉同源：`mm-profile --json → columns`。
    user_columns = _profile_columns(run, base, "user")
    user_select = (",".join(name for name in user_columns if name != "kind")
                   if user_columns else None)
    code, user, text = _row_of(run, base, "user", user_id, select=user_select)
    answers_code, answers_doc, answers_text = _json_of(
        run, ["mm-relational", "--json", *base, "--kind", "answer",
              "--where", f"author_id == '{user_id}'",
              "--select", "src_id,author_id,question_id,body_text,created_at,voteup_count",
              "--limit", "2000"])
    answers = [{"kind": "answer", **row} for row in _as_dicts(answers_doc)]

    # 文章：稿子的「在库里：340 条回答、12 篇文章」是两个数，分开取。
    articles_code, articles_doc, articles_text = _json_of(
        run, ["mm-relational", "--json", *base, "--kind", "article",
              "--where", f"author_id == '{user_id}'",
              "--select", "src_id,author_id,title,created_at,voteup_count",
              "--limit", "2000"])
    articles = [{"kind": "article", **row} for row in _as_dicts(articles_doc)]

    events = _events_of(run, base, "user", user_id)

    # 关注：**两趟 `mm-graph`，方向是命令自己的旗标**（`--help`：`--direction {out,in,both}`，
    # 缺省 out）。`--seed` 吃**人能读的 `url_token`**（拿不到才退回主码）。两栏节点形状
    # **完全一样**，不因为方向不同另造一种。
    seed = str((user or {}).get("url_token") or user_id)
    graph_code, graph_doc, graph_text = _json_of(
        run, ["mm-graph", "--json", *base, "--seed", seed, "--hops", "1",
              "--direction", "out"])
    out_layers = (graph_doc or {}).get("layers") or []
    out_nodes = [node for layer in out_layers if int(layer.get("hop") or 0) == 1
                 for node in (layer.get("nodes") or [])
                 if node.get("kind") == "user" and node.get("src_id")]

    in_code, in_doc, in_text = _json_of(
        run, ["mm-graph", "--json", *base, "--seed", seed, "--hops", "1",
              "--direction", "in"])
    in_layers = (in_doc or {}).get("layers") or []
    in_nodes = [node for layer in in_layers if int(layer.get("hop") or 0) == 1
                for node in (layer.get("nodes") or [])
                if node.get("kind") == "user" and node.get("src_id")]

    # 成员键只读一次：`in_zone` 用它判（与区屏 `member_keys` 同一口径）。
    member_keys = _member_key_set(run, base, ws)
    outgoing = _people_of_nodes(run, base, out_nodes, member_keys)
    followers = _people_of_nodes(run, base, in_nodes, member_keys)

    # 参与的问题：**一条** `src_id in [...]`（执行器支持集合查询；实测
    # `--kind question --where "src_id in [49799754]"` → matched 1 / returned 1）。
    # 以前是逐个 `_row_of` 点查（最多 10 条）——那是执行器还不支持集合时的绕法。
    question_ids: list[str] = []
    for row in answers:
        value = row.get("question_id")
        if value is not None and str(value) not in question_ids:
            question_ids.append(str(value))
    questions: list[dict] = []
    questions_error = None
    if question_ids:
        q_code, q_doc, q_text = _json_of(
            run, ["mm-relational", "--json", *base, "--kind", "question",
                  "--where", ("src_id in ["
                              + ", ".join(_literal("question", one)
                                          for one in question_ids[:WHERE_KEY_LIMIT])
                              + "]"),
                  "--limit", str(WHERE_KEY_LIMIT)])
        if q_code != 0:
            questions_error = q_text
        else:
            by_id = {str(row.get("src_id")): row for row in _as_dicts(q_doc)}
            # 顺序照**他参与的顺序**（答案里的先后），不是命令的 src_id 序。
            questions = [{"kind": "question", **by_id[one]} for one in question_ids
                         if one in by_id]

    # 观测时间与版本：`mm-history user <主码> --json`（D-100：给时间，不钉 #N）。
    observed = _observed_of(run, base, "user", user_id)

    # 时间页签：96 格按月（回答 + 文章一起，这才是"他写过的东西"）
    dated = answers + articles
    start = _start_year(dated)
    return {
        "screen": "person",
        "store": _flag_path(base, "--store"),
        "app_db": _flag_path(base, "--app-db"),
        "src_id": user_id,
        "user": user,
        "error": None if code == 0 else text,
        "answers": answers,
        "answers_error": None if answers_code == 0 else answers_text,
        "articles": articles,
        "articles_error": None if articles_code == 0 else articles_text,
        "follows": outgoing,
        "follows_error": None if graph_code == 0 else graph_text,
        "followers": followers,
        "followers_error": None if in_code == 0 else in_text,
        "questions": questions,
        "questions_error": questions_error,
        # 一条 `in [...]` 能塞多少：超过上限只取前 WHERE_KEY_LIMIT 个（同上一条的
        # `--where` 长度上限），这里**照实标出来**，不假装全取到了。
        "questions_truncated": len(question_ids) > WHERE_KEY_LIMIT,
        "events": events,
        "viz": _month_buckets(dated, start),
        # 投影条要的"库里共多少条"：回答 + 文章（区里的那条线要成员表，见 project）
        "library_total": len(dated),
        # `?ws=` 决定"投影进哪个区"。**区从入参来、差集由成员表现算**——这里不写死 null。
        "workspace": ws,
        # 观测：最后那一版的入库时间 + 这是第几次观测（`mm-history` 的 versions）。
        "observed_at": observed["observed_at"],
        "observed_version": observed["current"],
        "observed_count": observed["total"],
        "observed_error": observed["error"],
        # 抓取：`detail_state` / `depth` 两列（采集深度），拿不到就是 null。
        "crawl_scope": _crawl_scope_of(user),
        "project": _projection(run, base, ws,
                               [(row.get("kind"), row.get("src_id")) for row in dated],
                               label="他", unit="条"),
        "tabs": ["他说了什么", "关系", "事件", "时间"],
        # 3-02 / 3-14：两栏与「他参与的问题」都已经是真读数，这两条不再是缺口。
        "disabled": [],
        "sources": {
            "他写的（回答）": "mm-relational --kind answer --where author_id == '<id>' --json → rows",
            "他写的（文章）": "mm-relational --kind article --where author_id == '<id>' --json → rows",
            "他的关注": "mm-graph --seed <url_token> --hops 1 --direction out --json → layers[hop=1].nodes",
            "关注他的人": "mm-graph --seed <url_token> --hops 1 --direction in --json → layers[hop=1].nodes（--help：`--direction {out,in,both}`，in = 粉丝）",
            "关系节点的人名/粉丝": "两批节点的 src_id 合起来发一条 mm-relational --kind user --where \"src_id in [...]\" --select src_id,name,url_token,follower_count",
            "节点在不在区里": "mm-workspace --members <区> --json → items（{(kind, src_id)}）",
            "他参与的问题": "mm-relational --kind question --where \"src_id in [<他的回答们的 question_id>]\" --json（**一条**，不是逐个点查）",
            "时间柱图": "上面两批 rows 的 created_at → _month_of 落进 96 格",
            "事件归属": "mm-event --of user/<id> --json → events",
            "观测": "mm-history user <主码> --json → versions[].committed_at（本地时间）",
            "抓取": "user 行的 detail_state / depth（采集深度列；`found_via` 这份库全空）",
        },
    }


def question(run, base: list[str], question_id: str, ws: str | None = None) -> dict:
    """问题的完整页（`23-question-page-v2-io`）：问题是**容器**。

    `ws` 同人页：`#/question/<id>?ws=<区>` 时才能回答"这题的回答还有几条没进区"。
    """
    # 名头要的是 `title`（缺省投影只给 src_id + 摘要，拿不到标题）。
    # 列名同样从 `mm-profile --json` 拿，不在这里抄一份 schema。
    question_columns = _profile_columns(run, base, "question")
    code, row, text = _row_of(
        run, base, "question", question_id,
        select=(",".join(name for name in question_columns if name != "kind")
                if question_columns else None))
    answers_code, answers_doc, answers_text = _json_of(
        run, ["mm-relational", "--json", *base, "--kind", "answer",
              "--where", f"question_id == {question_id}",
              "--select", "src_id,author_id,body_text,created_at,voteup_count",
              "--limit", "2000"])
    answers = [{"kind": "answer", **row} for row in _as_dicts(answers_doc)]
    authors = sorted({str(answer.get("author_id")) for answer in answers
                      if answer.get("author_id") is not None})

    # 「回答者」页签：按赞排，每个答主一行（人名 / 粉丝 / 他那条的赞 / 在不在区里）。
    by_author: dict[str, dict] = {}
    for answer in answers:
        key = str(answer.get("author_id") or "")
        if not key:
            continue
        row_votes = int(answer.get("voteup_count") or 0)
        if key not in by_author:
            by_author[key] = {"src_id": key, "name": None, "fans": None,
                              "likes": 0, "answers": 0}
        by_author[key]["likes"] += row_votes
        by_author[key]["answers"] += 1
    # 名字与粉丝数要再点查一次用户（一人一条，最多点查前 40 个——页面只画这些）。
    # `user` 的缺省投影只有 src_id + headline，所以这里也要显式 `--select`。
    answerers = sorted(by_author.values(), key=lambda item: (-item["likes"], item["src_id"]))
    user_columns = _profile_columns(run, base, "user")
    user_select = (",".join(name for name in user_columns if name != "kind")
                   if user_columns else None)
    for item in answerers[:40]:
        u_code, user, _u_text = _row_of(run, base, "user", item["src_id"],
                                        select=user_select)
        if u_code == 0 and user is not None:
            item["name"] = user.get("name") or user.get("url_token")
            item["fans"] = user.get("follower_count")

    start = _start_year(answers)
    # 「前 3 条回答合计占 X% 的赞」（稿子 `23` L657）：分母是**全题的总赞**，
    # 不是"前三条的平均"——所以两个数都从同一批 rows 上算，口径只此一处。
    votes = sorted((int(answer.get("voteup_count") or 0) for answer in answers), reverse=True)
    total_votes = sum(votes)
    top3_share = (f"{round(sum(votes[:3]) * 100 / total_votes)}%" if total_votes else None)
    return {
        "screen": "question",
        "store": _flag_path(base, "--store"),
        "app_db": _flag_path(base, "--app-db"),
        "src_id": question_id,
        "question": row,
        "error": None if code == 0 else text,
        "answers": answers,
        "answers_error": None if answers_code == 0 else answers_text,
        # 平台一人对一题只答一次 ⇒ **回答数 = 答主数**（这条恒等式不依赖任何"平均几条"的常量）
        "answer_count": len(answers),
        "author_count": len(authors),
        "answerers": answerers,
        "answerers_shown": min(len(answerers), 8),
        "top3_share": top3_share,
        "viz": _month_buckets(answers, start),
        "library_total": len(answers),
        # 同人页：区从 `?ws=` 来，差集在 `_projection` 里按成员表现算。
        "workspace": ws,
        "project": _projection(run, base, ws,
                               [(row.get("kind"), row.get("src_id")) for row in answers],
                               label="这个问题", unit="个回答"),
        "tabs": ["回答", "回答者", "时间"],
        "disabled": [{"key": "answer_sort", **PAGE_DISABLED["answer_sort"]}],
        "sources": {
            "回答数": "mm-relational --kind answer --where question_id == N --json → rows 长度",
            "答主数": "同一份 rows → author_id 去重计数（**回答数 = 答主数**，平台一人一答）",
            "答主粉丝": "每个 author_id 一次 mm-relational --kind user → follower_count",
            "前 3 条占比": "同一份 rows 的 voteup_count 降序前 3 之和 ÷ 全题总赞",
            "时间柱图": "同一份 rows 的 created_at → _month_of 落进 96 格",
        },
    }

# ---------------------------------------------------------------- 管理面（`#/admin`）

#: 管理面里做不了的事。**整屏是 admin 面**：非 admin / 匿名进来看到的是一整段说明，
#: 不是一排灰按钮（灰按钮会让人以为"点一点也许能开"）。
ADMIN_DISABLED = {
    "role_change": DISABLED["role_change"],
    "crawl_status": {
        # ⚠️ 2026-11-18 更正：原来这里写「`--status` 没有 `--json`」——**那句是假的**。
        # 命令面**有这个能力**，只是这一屏还没接。保留灰，但理由必须说真话。
        "label": "采集状态（JSON）",
        "reason": "这一屏还没接 `mm-crawl --status --json`（命令面**有这个能力**，"
                  "不是缺）；批次的汇总数现在走 `mm-batch --list --json`"
                  "（它把 interrupted / failed 分开）。",
    },
    "provenance": DISABLED["provenance"],
    "naming": DISABLED["naming"],
    "last_checkup": DISABLED["last_checkup"],
}


def _app_only(base: list[str]) -> list[str]:
    """只吃 `--app-db` 的命令（`mm-account` / `mm-audit` / `mm-quota`）不给 `--store`。"""
    out: list[str] = []
    index = 0
    while index < len(base):
        if base[index] == "--store":
            index += 2
            continue
        out.append(base[index])
        index += 1
    return out


def _origin_url(kind: str, row: dict) -> str:
    """一条实体在平台上的原文地址（申请行只带 `kind` + `src_id`，链接要拼出来）。

    **故意自己拼**、不复用页面渲染那一层的私有函数：管理屏不该依赖某个模板的内部实现。
    带 `question_id` 时拼成 `/question/<q>/answer/<id>`；拿不到就回空串。
    """
    src = row.get("src_id")
    src = "" if src is None else str(src)
    if not src:
        return ""
    if kind == "answer":
        question = row.get("question_id")
        if question not in (None, ""):
            return f"https://www.zhihu.com/question/{question}/answer/{src}"
        return f"https://www.zhihu.com/answer/{src}"
    if kind == "article":
        return f"https://zhuanlan.zhihu.com/p/{src}"
    if kind == "pin":
        return f"https://www.zhihu.com/pin/{src}"
    if kind == "question":
        return f"https://www.zhihu.com/question/{src}"
    return ""


def _admin_denied(accounts_text: str) -> dict:
    """非 admin / 匿名：**只有 `denied`**，一个灰按钮都不列。

    这一屏的每一个按钮都是高危动作，画一排灰的会让人以为"说不定能点开"。
    """
    anonymous = "登录" in accounts_text or "session" in accounts_text
    return {
        "screen": "admin",
        "allowed": False,
        "anonymous": anonymous,
        "denied": {
            "title": "这是管理面，你不是 admin",
            "detail": ("管理面（账号 / 审计 / 配额 / 维护 / 审批）只对 admin 开放。"
                       "游客请先 `mm-login`；登录了但不是 admin 的账号看不到这一屏。"),
            "reason": accounts_text.strip(),
        },
        "disabled": [],
        "sources": {},
    }


def _admin_spaces(spaces_doc: dict | None) -> list[dict]:
    """区清单（`mm-workspace --list --json → items`）：只有自己可见的区，main 也在里面。"""
    return [{"ws_id": item.get("ws_id"), "name": item.get("name"),
             "size": item.get("size"), "main": bool(item.get("main"))}
            for item in ((spaces_doc or {}).get("items") or [])]


def _admin_request_rows(items: list[dict], spaces: list[dict],
                        requests: dict | None
                        ) -> tuple[list[dict], list[dict], dict[str, int]]:
    """审批行补齐它自己不带的三样（申请人名字 / 区名 / 平台链接），再按 state 数一遍。

    守门的四个筛选片要**四种状态都在**，所以这里不筛、只补齐。`pending` 仍只算
    **pending + approved**（后者是可续跑的中间态）。
    """
    name_by_id = {str(item.get("id")): item.get("name") for item in items}
    name_by_ws = {str(item.get("ws_id")): item.get("name") for item in spaces}
    request_rows = []
    for row in ((requests or {}).get("items") or []):
        row = dict(row)
        row["who_name"] = name_by_id.get(str(row.get("requested_by")))
        row["zone_name"] = name_by_ws.get(str(row.get("ws_id")))
        row["link"] = _origin_url(str(row.get("kind") or ""), row)
        request_rows.append(row)
    pending = [row for row in request_rows
               if str(row.get("state")) in ("pending", "approved")]
    request_counts: dict[str, int] = {}
    for row in request_rows:
        key = str(row.get("state"))
        request_counts[key] = request_counts.get(key, 0) + 1
    return request_rows, pending, request_counts


def _admin_ledger(audit, audit_code: int, audit_text: str,
                  quota, quota_code: int, quota_text: str) -> dict:
    """② 记账：审计条数与今日配额（两条 `--json`，各自带自己的错误原文）。"""
    return {
        "audit": {
            "rows": (audit or {}).get("rows") or [],
            "limit": (audit or {}).get("limit"),
            "error": None if audit_code == 0 else audit_text,
        },
        "quota": {
            "day": (quota or {}).get("day"),
            "limits": (quota or {}).get("limits") or {},
            "rows": (quota or {}).get("rows") or [],
            "error": None if quota_code == 0 else quota_text,
        },
    }


def _admin_maintenance(verify, verify_code: int, verify_text: str,
                       stale, stalls: dict, stale_code: int, stale_text: str) -> dict:
    """③ 维护：投影完整性（`mm-verify`）与陈旧分布（`mm-stats --stale`）。

    **B-4**：真分桶在 `stale`，`statistics` 是 55 列列统计——读错那个键，页面就把「每列
    多少个值」当成「陈旧分布」。
    """
    return {
        "verify": {
            "ok": (verify or {}).get("ok"),
            "checked": (verify or {}).get("checked"),
            "head": (verify or {}).get("head"),
            "projections": (verify or {}).get("projections") or {},
            "gaps": (verify or {}).get("gaps") or [],
            "error": None if verify_code == 0 else verify_text,
        },
        "stale": {
            "buckets": stalls.get("buckets") or [],
            "bucket_labels": stalls.get("bucket_labels") or [],
            "commits": len((stale or {}).get("commits") or []),
            "error": None if stale_code == 0 else stale_text,
        },
    }


def _admin_batch(batch, by_state: dict, batch_code: int, batch_text: str) -> dict:
    """④ 写库：批次状态分布与前 200 行（`interrupted` 与 `failed` 分开显示）。"""
    return {
        # interrupted 与 failed **分开显示**（前者是"被打断"，后者是"做失败了"）
        "by_state": by_state,
        "interrupted": int(by_state.get("interrupted") or 0),
        "failed": int(by_state.get("failed") or 0),
        "running": int(by_state.get("running") or 0),
        "rows": (batch or {}).get("batches") or [],
        "error": None if batch_code == 0 else batch_text,
    }


def _admin_requests_payload(request_rows: list[dict], pending: list[dict],
                            request_counts: dict[str, int],
                            request_code: int, request_text: str) -> dict:
    """⑤ 审批：待办条数 / 按状态计数 / 前 200 行 / 这一屏列了多少。"""
    return {
        "total": len(pending),
        "counts": request_counts,
        "items": request_rows[:200],
        "listed": len(request_rows),
        "error": None if request_code == 0 else request_text,
    }


#: 管理面「每个数字 → 命令 → 字段」那张表的原文（页面原样渲染）。
ADMIN_SOURCES = {
    "账号数": "mm-account --list --status --json → total",
    "今日命令 / 字节": "同一条 → items[].cmd_today / bytes_today",
    "审计条数": "mm-audit --json → rows（含 outcome 列）",
    "配额上限": "mm-quota --json → limits",
    "体检结论": "mm-verify --json → ok / checked / gaps",
    "缺陷读数": "mm-info --json → defects（multi_version / no_vector / dangling）；"
                "与上一行的 gaps 不是同一个判据",
    "陈旧读数": "mm-stats --stale --json → statistics（按 30/90/365 天分桶）",
    "批次 running/interrupted/failed": "mm-batch --list --json → by_state",
    "待批申请": "mm-request --list --json → items 里 state ∈ {pending, approved}；"
                "四个筛选片的计数在 requests.counts（按 state 分）",
    "平台链接": "由 kind + src_id 拼出来（views._origin_url）；申请行本身不带 URL",
    "危险区·区清单": "mm-workspace --list --json → items（去掉 main）",
}

#: 管理面两处写盘动作的口径说明（页面原样渲染）。
ADMIN_NOTES = {
    "crawl": "`mm-crawl --start` 会**弹一个独立的命令行窗口**跑任务——"
             "它不在这个页面里执行，页面不会卡住，但也没有进度条。"
             "看进度请回这个页面点「批次」，或看那个窗口。",
    "destructive": "`mm-rebuild` / `mm-compact` / `mm-snapshot` / `mm-restore` 会改盘："
                   "按钮点一次开弹层，弹层里再点才发命令；`--dry-run` 不豁免那道门"
                   "（它不写盘，但会说清「会发生什么」）。",
}


def admin(run, base: list[str]) -> dict:
    """管理面（`24-screen-admin-v3`）：**整屏是 admin 面**，全部走 `--json`。

    非 admin / 匿名 ⇒ 只有 `denied`（页面把整屏换成一段说明），**不列灰按钮**：
    这一屏的每一个按钮都是高危动作，画一排灰的会让人以为"说不定能点开"。
    """
    app_base = _app_only(base)
    accounts_code, accounts, accounts_text = _json_of(
        run, ["mm-account", "--list", "--status", "--json", *app_base])
    if accounts_code != 0:
        return _admin_denied(accounts_text)

    audit_code, audit, audit_text = _json_of(
        run, ["mm-audit", "--json", "--limit", "20", *app_base])
    quota_code, quota, quota_text = _json_of(run, ["mm-quota", "--json", *app_base],
                                             )
    verify_code, verify, verify_text = _json_of(run, ["mm-verify", "--json", *base])
    stale_code, stale, stale_text = _json_of(run, ["mm-stats", "--stale", "--json",
                                                   *base])
    batch_code, batch, batch_text = _json_of(run, ["mm-batch", "--list", "--json",
                                                   *base])
    request_code, requests, request_text = _json_of(
        run, ["mm-request", "--list", "--json", *base])
    # 危险区（删区）要**区清单**：顺手带上，管理屏就只读自己这一份载荷。**只含自己可见的
    # 区**——`--all` 会让这一屏多一条「只有 admin 能跑」的读，收益不值。
    spaces_code, spaces_doc, spaces_text = _json_of(
        run, ["mm-workspace", "--list", "--json", *base])
    spaces = _admin_spaces(spaces_doc)
    # 维护面的**缺陷读数**：`mm-info → defects` 与 `mm-verify` 的 `gaps` 是两件事，**同一个
    # 库上可以 gaps 为空而 defects 不为零** ⇒ 两个数必须并排。三格归一再复用 `_defect_counts`。
    info_code, info, info_text = _json_of(run, ["mm-info", "--json", *base])

    items = (accounts or {}).get("items") or []
    by_state = (batch or {}).get("by_state") or {}
    # **B-4**：真分桶在 `stale`（`{bucket_labels, buckets:[{label,count,low_days,high_days}]}`），
    # `statistics` 是 55 列列统计——读错那个键，页面就把"每列多少个值"当成"陈旧分布"。
    stalls = (stale or {}).get("stale") or {}
    request_rows, pending, request_counts = _admin_request_rows(items, spaces, requests)

    return {
        "screen": "admin",
        "allowed": True,
        # 顶栏那条「最后观测 …」的读数：最新提交点的观测时间（`mm-stats --json → commits[]`，
        # 与其它屏的 `observed_at` 同一条来源、同一个 `_observed_time`）。
        "observed_at": _observed_time(stale),
        # ① 守门
        "accounts": {
            "total": (accounts or {}).get("total", len(items)),
            "items": items,
            "error": None if accounts_code == 0 else accounts_text,
        },
        # ② 记账
        **_admin_ledger(audit, audit_code, audit_text, quota, quota_code, quota_text),
        # ③ 维护
        **_admin_maintenance(verify, verify_code, verify_text,
                             stale, stalls, stale_code, stale_text),
        # ③ 维护 · 缺陷读数（`mm-info --json → defects`）。与 `verify.gaps` **不是一个数**：
        # gaps 量投影完整性，这里量悬空引用 / 缺向量 / 多版本；两处并排才不会被读成
        # "库很干净"。读不到时是 `None`，页面说读不到，**不编 0**。
        "defects": _defect_counts(info) if info_code == 0 else None,
        "defects_error": None if info_code == 0 else info_text,
        # ④ 写库
        "batch": _admin_batch(batch, by_state, batch_code, batch_text),
        # ⑤ 审批
        "requests": _admin_requests_payload(request_rows, pending, request_counts,
                                            request_code, request_text),
        # ⑥ 危险区：删区要的区清单（非 main；只含自己可见的区）
        "workspaces": {
            "items": [item for item in spaces if not item["main"]],
            "count": len([item for item in spaces if not item["main"]]),
            "error": None if spaces_code == 0 else spaces_text,
        },
        # `provenance` / `naming` 按硬边界要求**拿掉**（不是灰着）
        "disabled": [{"key": key, **ADMIN_DISABLED[key]}
                     for key in ("role_change", "crawl_status", "last_checkup")],
        # 每个数字 → 命令 → 字段（页面原样渲染这张表）
        "sources": ADMIN_SOURCES,
        "notes": ADMIN_NOTES,
    }
