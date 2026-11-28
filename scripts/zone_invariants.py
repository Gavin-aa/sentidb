"""验自动化点击矩阵**测不到**的那一层。

## 为什么需要这个

`ws_click_matrix.py` 的判据是「点了之后屏面签名变了、再点回到第一拍」。
它证明的是**每个控件都有反应、且能撤销**——证明不了：

- 命中 684 是不是真该 684
- 页头 13,910、左栏六类之和、年份之和，**这几个数对不对得上**
- **页面上写的命令，真跑一遍是不是出同一个数**

最后一条最硬：页面有「看这条件等于什么命令」，那它就是一个**可检验的断言**。
不验它，等于接受"页面上写的命令"只是一段装饰文字。

## 两个阶段（因为库是独占锁）

    # 1) 服务开着，把每个状态的载荷与命令抓下来
    py -3.11 scripts/zone_invariants.py --phase capture --base http://127.0.0.1:8081

    # 2) 停掉服务，逐条真跑那些命令，比对 matched
    py -3.11 scripts/zone_invariants.py --phase verify

用法里的 ws/store 见文件末尾默认值。
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import urllib.parse
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

CAPTURE = ROOT / "_scratch/zone500/invariants.json"

#: 要抓的几个状态：(标签, 查询串)。覆盖"无条件 / 三个类 / 一个条件"。
STATES = [
    ("无条件-答案", "ws_id={ws}"),
    ("只看文章", "ws_id={ws}&kind=article"),
    ("只看想法", "ws_id={ws}&kind=pin"),
    ("只看问题", "ws_id={ws}&kind=question"),
    ("只看用户", "ws_id={ws}&kind=user"),
    ("答案+voteup>=100", "ws_id={ws}&kind=answer&where="
                        + urllib.parse.quote("voteup_count >= 100")),
    ("答案+年份2023", "ws_id={ws}&kind=answer&where="
                     + urllib.parse.quote("created_at >= 1672502400 and created_at < 1704038400")),
]

FAIL: list[str] = []
PASS: list[str] = []


def ok(label: str, detail: str = "") -> None:
    PASS.append(f"{label}  {detail}".strip())
    print(f"  OK   {label}" + (f"   {detail}" if detail else ""))


def bad(label: str, detail: str) -> None:
    FAIL.append(f"{label} —— {detail}")
    print(f"  !!   {label}   {detail}")


def api(base: str, query: str) -> dict:
    with urllib.request.urlopen(f"{base}/api/workspace?{query}", timeout=600) as response:
        return json.loads(response.read().decode("utf-8"))


def capture(args) -> int:
    print("=" * 72)
    print("阶段 1：从页面载荷里抓「不变量」与「命令」")
    print("=" * 72)

    body = api(args.base, f"ws_id={args.ws}")
    members = body.get("members") or {}
    facets = body.get("facets") or {}
    counts = facets.get("kind_counts") or {}
    kinds = members.get("kinds") or {}

    print("\n1. 载荷自洽")
    if counts and counts == kinds:
        ok("members.kinds == facets.kind_counts", f"{len(counts)} 类")
    elif counts != kinds:
        bad("members.kinds 与 facets.kind_counts 不一致",
            f"members={json.dumps(kinds, ensure_ascii=False)} "
            f"facets={json.dumps(counts, ensure_ascii=False)}")
    total = members.get("total")
    if total == sum(counts.values()):
        ok("members.total == 各类之和", str(total))
    else:
        bad("members.total != 各类之和", f"total={total} 和={sum(counts.values())}")

    print("\n2. 各状态的命中、类计数、年份之和、命令")
    captured = []
    for label, template in STATES:
        query = template.format(ws=args.ws)
        body = api(args.base, query)
        rows = body.get("rows") or {}
        facets = body.get("facets") or {}
        counts = facets.get("kind_counts") or {}
        queries = body.get("queries") or {}
        current = (queries.get("kinds") or ["answer"])[0]
        years = facets.get("years") or []
        year_sum = sum(int(item.get("count") or 0) for item in years)
        code = rows.get("code")
        matched = rows.get("matched")

        if code != 0:
            bad(f"{label}：查询失败", str(rows.get("error"))[:110])
            captured.append({"label": label, "query": query, "code": code,
                             "error": str(rows.get("error"))[:200]})
            continue

        # **命令从载荷里取**：页面那句"这条件等于什么命令"的数据源
        commands = body.get("commands") or body.get("sources") or []
        first = ""
        if isinstance(commands, list) and commands:
            first = commands[0] if isinstance(commands[0], str) else json.dumps(
                commands[0], ensure_ascii=False)
        elif isinstance(commands, dict):
            first = json.dumps(commands, ensure_ascii=False)[:400]

        print(f"      {label}: 命中 {matched} · 只该类 {counts.get(current)}"
              f" · 年份和 {year_sum}")
        if matched != counts.get(current):
            bad(f"{label}：命中 != 该类总数",
                f"命中={matched} 类计数={counts.get(current)}")
        else:
            ok(f"{label}：命中 == 该类总数", str(matched))
        if years and year_sum != matched:
            bad(f"{label}：年份之和 != 命中",
                f"年份和={year_sum} 命中={matched}")
        elif years:
            ok(f"{label}：年份之和 == 命中", str(year_sum))
        captured.append({"label": label, "query": query, "matched": matched,
                         "kind": current, "year_sum": year_sum,
                         "command": first, "statement": queries.get("statement")})

    CAPTURE.parent.mkdir(parents=True, exist_ok=True)
    CAPTURE.write_text(json.dumps(captured, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    print(f"\n抓到 {len(captured)} 个状态 → {CAPTURE}")
    print(f"\n通过 {len(PASS)} · 失败 {len(FAIL)}")
    for item in FAIL:
        print("  ✗ " + item)
    return 0 if not FAIL else 1


def verify(args) -> int:
    """停服后跑：把抓到的每个状态的**等价命令**真跑一遍，比对 matched。

    命令从 `queries` 还原（`statement` 或 `kinds/where`），因为页面里那句
    "看这条件等于什么命令"最终也是这几个参数拼出来的。
    """
    from sentidb import cli as cli_module

    states = json.loads(CAPTURE.read_text(encoding="utf-8"))
    base = ["--store", args.store, "--app-db", args.app_db, "--workspace", args.ws, "--json"]

    print("=" * 72)
    print("阶段 2：把每个状态对应的 mm-relational 真跑一遍，比对命中数")
    print("=" * 72)

    for item in states:
        if item.get("code") not in (None, 0) or "matched" not in item:
            continue
        argv = ["mm-relational", *base, "--kind", str(item["kind"]), "--limit", "0"]
        # 把 payload 的 query 串翻译回 argv
        params = urllib.parse.parse_qs(item["query"])
        if params.get("where"):
            argv += ["--where", params["where"][0]]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = cli_module.main(argv) or 0
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 2
        text = out.getvalue()
        if code != 0:
            bad(f"{item['label']}：命令跑不通", (text + err.getvalue())[:140])
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            bad(f"{item['label']}：输出不是 JSON", text[:120])
            continue
        rows = payload.get("rows") or {}
        got = rows.get("matched")
        want = item["matched"]
        if got == want:
            ok(f"{item['label']}：命令复现了页面上的数", f"matched={got}")
        else:
            bad(f"{item['label']}：命令与页面不一致",
                f"页面={want} 命令={got}")

    print("\n" + "=" * 72)
    print(f"通过 {len(PASS)} · 失败 {len(FAIL)}")
    for item in FAIL:
        print("  ✗ " + item)
    return 0 if not FAIL else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=("capture", "verify"), default="capture")
    parser.add_argument("--base", default="http://127.0.0.1:8081")
    parser.add_argument("--ws", default="ws_8cacb36d")
    parser.add_argument("--store", default="_scratch/zone500/mm")
    parser.add_argument("--app-db", default="_scratch/zone500/app.db")
    args = parser.parse_args()
    return capture(args) if args.phase == "capture" else verify(args)


if __name__ == "__main__":
    sys.exit(main())
