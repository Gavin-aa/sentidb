#!/usr/bin/env python
"""知乎 API 侦察：**只抓少量样本**，目的是把返回结构原样存下来，供设计模式用。

这不是爬虫，是**取样器**。它做三件事：

1. 对一组端点各抓 1~2 页，**把原始响应体逐字节存盘**（含失败的响应）；
2. 对每个端点打印一份"结构摘要"：顶层键、`data[]` 元素的键集、以及每个字段的类型与样例值；
3. 把所有端点的字段并成一张总表，好判断哪些字段跨端点一致、哪些只在一处出现。

为什么要原样存盘而不是边抓边解析：**结构是这一轮要研究的东西**。先入为主的解析
器会把"没预料到的字段"悄悄丢掉，而那恰恰是最有信息量的部分（比如知乎把同一个事实
同时给成 `follower_count` / `_text` / `_num` / `_unit` 四种表示）。

## cookie

知乎的 `/api/v4/` 基本都要登录态。按优先级取：

1. 环境变量 `ZHIHU_COOKIE`
2. 文件 `data/.zhihu_cookie`（该目录在 `.gitignore` 里，不会进版本库）

cookie 本身**不写进任何输出文件**——落盘的只有响应体。

## 用法

    python scripts/recon_zhihu.py --seed cao-hao-peng-85
    python scripts/recon_zhihu.py --seed cao-hao-peng-85 --pages 2

输出落在 `data/recon/`（已 gitignore）：

    data/recon/raw/<端点名>.json      原始响应体
    data/recon/structure.md           结构摘要（人读）

请求之间固定 sleep，**不并发**——侦察阶段宁可慢，也不要触发风控。
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RECON = ROOT / "data" / "recon"
RAW = RECON / "raw"

BASE = "https://www.zhihu.com/api/v4"

# 这套 headers 是**实测能通**的最小集合，逐条都有理由，别随手改：
#
# * UA 用移动端 Edge——它是会话建立时用的那个。知乎把登录态与 UA 绑得比较紧，
#   换成桌面 Chrome 那套会退化成 401，而错误信息只会说"身份未经过验证"，
#   完全指不到真正的原因。
# * `X-Zse-93: 101_3_3.0` 是签名协议版本声明。**实测：带上它、但不带
#   `X-Zse-96` 那个真正的签名，`/api/v4/` 依然全部 200**。所以本项目不需要
#   实现签名算法——这一点值得写进报告，因为它把"能不能抓"从一个逆向工程问题
#   降成了一个参数问题。
# * `Sec-Fetch-*` 与 `Sec-Ch-Ua-*` 是浏览器一定会发的；缺了它们，知乎更可能
#   判定为脚本（虽然本项目实测缺了也能通，但成本为零，没理由不发）。
# * `Referer` 必须是同源页面，否则一部分端点会回 403。
UA = (
    "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Edg/153.0.0.0 Mobile Safari/537.36"
)

# 回答/文章的 include：默认投影往往只有摘要与 id，正文要显式要。
# 这些名字来自知乎前端自己发的请求，写错不会静默失败——知乎会回 400 并指出非法字段。
ANSWER_INCLUDE = (
    "data[*].content,voteup_count,comment_count,created_time,updated_time,"
    "excerpt,is_collapsed,question.title,question.id,question.created,"
    "author.name,author.id,author.url_token"
)

# 关注/粉丝列表的 include。这一条是从知乎前端**实际发出的请求**里抄的，
# 里面有一处值得单独记下来：
#
#     badge[?(type=best_answerer)].topics
#
# 这是**过滤投影**——先按 `type` 把 badge 数组筛出 `best_answerer` 那一类，
# 再只取它的 `topics` 子字段。也就是说 badge 是个**多态数组**（身份认证、
# 优秀回答者、……各有不同形状），而这一句只要其中一种的一个字段。
#
# 对本项目的影响：**"优秀回答者的领域"这个属性，只在带了这段 include 的
# 请求里才存在**。资源端点默认不带它——所以同一个用户，抓法不同、拿到的
# 字段集就不同。这正是模式设计时"字段可空"的现实来源。
RELATION_INCLUDE = (
    "data[*].answer_count,articles_count,gender,follower_count,"
    "follower_count_text,is_followed,is_following,"
    "badge[?(type=best_answerer)].topics"
)


def read_cookie() -> str | None:
    cookie = os.environ.get("ZHIHU_COOKIE")
    if cookie:
        return cookie.strip()
    path = ROOT / "data" / ".zhihu_cookie"
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    return None


def fetch(url: str, cookie: str | None) -> tuple[int | str, bytes]:
    """取一个 URL，返回 (状态, 响应体)。**任何失败都返回响应体而不是抛异常**——
    403/401 的响应体本身就是要研究的东西（它说明需要什么）。"""
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.zhihu.com/",
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "X-Requested-With": "fetch",
        "Sec-Ch-Ua-Mobile": "?1",
        "Sec-Ch-Ua-Platform": '"Android"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "X-Zse-93": "101_3_3.0",
    }
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception as exc:  # noqa: BLE001 - 侦察阶段要看到全部失败形态
        return type(exc).__name__, str(exc).encode("utf-8")


def endpoints(seed: str, pages: int) -> list[tuple[str, str]]:
    """(名字, URL) 列表。名字会变成文件名，所以只用 ASCII 与下划线。"""
    out: list[tuple[str, str]] = [
        ("me", f"{BASE}/me?include=account_status"),
        ("profile", f"{BASE}/members/{seed}"),
    ]
    for page in range(pages):
        off = page * 20
        rel = f"limit=20&offset={off}&include={RELATION_INCLUDE}"
        ans = f"limit=20&offset={off}&include={ANSWER_INCLUDE}"
        out += [
            (f"followees_p{page}", f"{BASE}/members/{seed}/followees?{rel}"),
            (f"followers_p{page}", f"{BASE}/members/{seed}/followers?{rel}"),
            (f"answers_p{page}", f"{BASE}/members/{seed}/answers?{ans}"),
            (f"articles_p{page}", f"{BASE}/members/{seed}/articles?limit=20&offset={off}"),
            (f"pins_p{page}", f"{BASE}/members/{seed}/pins?limit=20&offset={off}"),
        ]
    return out


def type_of(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return f"list[{len(value)}]"
    if isinstance(value, dict):
        return f"dict{{{len(value)}}}"
    return type(value).__name__


def sample(value: Any, limit: int = 70) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    text = text.replace("\n", "\\n")
    return text[:limit] + ("…" if len(text) > limit else "")


def summarize(name: str, status: int | str, body: bytes,
              field_types: dict[str, dict[str, str]],
              field_samples: dict[str, str],
              field_seen: dict[str, list[str]]) -> list[str]:
    """把一个端点的响应归纳成几行 markdown，并把字段并进全局表。"""
    lines = [f"### `{name}`", "", f"- 状态：`{status}`"]
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception:
        lines += ["- **响应体不是 JSON**", "",
                  "```", body.decode("utf-8", "replace")[:400], "```", ""]
        return lines

    if isinstance(payload, dict) and "error" in payload:
        lines += ["- **错误响应**", "", "```json",
                  json.dumps(payload["error"], ensure_ascii=False, indent=2)[:400], "```", ""]
        return lines

    if isinstance(payload, dict) and "paging" in payload:
        paging = {k: v for k, v in payload["paging"].items() if k != "next" and k != "previous"}
        lines.append(f"- `paging`：`{json.dumps(paging, ensure_ascii=False)}`")
    if isinstance(payload, dict):
        lines.append(f"- 顶层键：`{sorted(payload.keys())}`")
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, list):
        lines.append(f"- `data`：{len(data)} 条")
        if data:
            keys = sorted(data[0].keys()) if isinstance(data[0], dict) else []
            lines.append(f"- `data[0]` 键（{len(keys)}）：`{keys}`")
            for item in data:
                if not isinstance(item, dict):
                    continue
                for key, value in item.items():
                    field_types[key][type_of(value)] = field_types[key].get(type_of(value), 0) + 1  # type: ignore[assignment]
                    field_samples.setdefault(key, sample(value))
                    if name not in field_seen[key]:
                        field_seen[key].append(name)
    lines.append("")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description="知乎 API 侦察（少量取样，不是爬虫）")
    ap.add_argument("--seed", default="cao-hao-peng-85", help="种子用户的 url_token")
    ap.add_argument("--pages", type=int, default=1, help="每个列表抓几页（每页 20 条）")
    ap.add_argument("--sleep", type=float, default=2.0, help="请求间隔秒数")
    args = ap.parse_args()

    cookie = read_cookie()
    print(f"cookie：{'已提供（%d 字符）' % len(cookie) if cookie else '**没有** —— 大概率 403/401'}")

    RAW.mkdir(parents=True, exist_ok=True)
    field_types: dict[str, dict[str, str]] = defaultdict(dict)
    field_samples: dict[str, str] = {}
    field_seen: dict[str, list[str]] = defaultdict(list)
    lines = [
        "# 知乎 API 侦察结果",
        "",
        f"- 种子：`{args.seed}`　每列表 {args.pages} 页　间隔 {args.sleep}s",
        f"- cookie：{'有' if cookie else '无'}",
        "",
        "> 原始响应体逐字节存在 `data/recon/raw/`。**正文里的字段值可能包含个人信息，",
        "> 这份文件只用于本机设计讨论，不要提交。**",
        "",
    ]

    for name, url in endpoints(args.seed, args.pages):
        status, body = fetch(url, cookie)
        (RAW / f"{args.seed}__{name}.json").write_bytes(body)
        lines += summarize(name, status, body, field_types, field_samples, field_seen)
        print(f"  {name:22} {status}  {len(body):>7} 字节")
        time.sleep(args.sleep)

    lines += ["## 字段总表", "", "| 字段 | 类型 | 出现在 | 样例 |", "|---|---|---|---|"]
    for key in sorted(field_types):
        types = "/".join(f"{t}×{n}" for t, n in sorted(field_types[key].items()))  # type: ignore[union-attr]
        where = ", ".join(field_seen[key][:4]) + ("…" if len(field_seen[key]) > 4 else "")
        lines.append(f"| `{key}` | {types} | {where} | {sample(field_samples[key], 40)} |")
    lines.append("")

    out = RECON / f"structure_{args.seed}.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n结构摘要：{out}")
    print(f"原始响应：{RAW}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
