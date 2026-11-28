"""五屏「与稿子一致度」汇总 —— 一条命令给出全部客观读数。

四个 agent 各自声称做到 100%，这个脚本用**同一把尺子**一次量五份稿子，
并给出一张总表。它只读文件，**不需要服务、不抢库锁**，随时可跑。

用法：
    py -3.11 scripts/mockup_report.py
    py -3.11 scripts/mockup_report.py --json      # 给机器读
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mockup_diff import (build_var_alias, extract_style, index_by_class,  # noqa: E402
                         norm, parse_rules)

ROOT = Path(__file__).resolve().parents[1]
MOCKUPS = ROOT / "docs/design/mockups"
SCREENS = ROOT / "src/sentidb/ui/static/screens"

#: (稿子, 实现 css, 人类可读的屏名)
PAIRS = [
    ("01-landing-v1", None, "门口"),
    ("02-post-login-v1", None, "登录后"),
    ("20-mainlib-v7-io", "mainlib", "总库"),
    ("21-prototype-v7-io", "workspace", "区"),
    # 抽屉稿是**合成图**：`<aside class="drawer">` 叠在整个工作区上，
    # 所以它的 <style> 里混着工作区的类。只比抽屉自己那套。
    ("12-screen-content-drawer-v3", "reader", "内容抽屉"),
    ("22-person-page-v3-io", "reader", "人的完整页"),
    ("23-question-page-v2-io", "reader", "问题的完整页"),
    ("24-screen-admin-v3", "admin", "管理"),
]

COMPARABLE = (
    "font-size", "line-height", "letter-spacing", "font-weight", "font-style",
    "color", "background", "background-color",
    "border", "border-top", "border-bottom", "border-left", "border-right",
    "padding", "padding-top", "padding-bottom", "padding-left", "padding-right",
    "margin", "margin-top", "margin-bottom", "margin-left", "margin-right",
    "display", "gap", "grid-template-columns", "width", "max-width", "min-width",
    "height", "max-height", "text-transform", "text-align", "overflow",
    "white-space", "position", "font-variant-numeric",
)

#: 稿子自己的批注框，不该实现（`screentag` / `frame` / `go` 是稿纸外框）。
NOT_TO_IMPLEMENT = {"screentag", "frame", "go"}


#: 合成图的白名单：只比这些前缀的 class（见 PAIRS 里的注释）。
ONLY_PREFIXES = {
    "12-screen-content-drawer-v3": (
        "drawer", "dr-", "cw-", "romark", "prose", "kv", "k", "v", "note",
        "sec", "sub", "x", "ins", "lu",
    ),
}


def measure(mockup: str, screen: str) -> dict:
    html = MOCKUPS / f"{mockup}.html"
    css = SCREENS / f"{screen}.css"
    if not html.exists() or not css.exists():
        return {"error": f"缺文件：{html.name if not html.exists() else css.name}"}

    mock_css = extract_style(html.read_text(encoding="utf-8"))
    impl_css = css.read_text(encoding="utf-8")

    # 别名表靠 `norm` 的模块级状态，逐对重设（五份稿子的变量名不同）
    import mockup_diff

    mockup_diff._ALIAS = build_var_alias(mock_css, impl_css)

    mock = index_by_class(parse_rules(mock_css))
    impl = index_by_class(parse_rules(impl_css))

    # 缺块要在**全部**样式文件里找：`rail`/`facet` 这类公共组件在 workspace.css，
    # 抽屉里用它是复用，不是缺失。只看一个文件会误报。
    all_css = "\n".join(p.read_text(encoding="utf-8")
                         for p in sorted(SCREENS.glob("*.css"))
                         + sorted([SCREENS.parent / "app.css"]))
    everywhere = set(index_by_class(parse_rules(all_css)))
    only = ONLY_PREFIXES.get(mockup, ())

    def keep(name: str) -> bool:
        return (not only) or name.startswith(only)

    missing = sorted(n for n in mock if keep(n)
                     and n not in impl and n not in everywhere
                     and n not in NOT_TO_IMPLEMENT)
    reused = sorted(n for n in mock if n not in impl and n in everywhere)
    shared = sorted(n for n in mock if keep(n) and n in impl)
    mismatched = []
    for name in shared:
        for prop in COMPARABLE:
            want_set = mock[name].get(prop) or set()
            got_set = impl[name].get(prop) or set()
            if not want_set or not got_set:
                continue
            if {norm(v) for v in want_set} & {norm(v) for v in got_set}:
                continue
            mismatched.append({"class": name, "prop": prop,
                               "mockup": " / ".join(sorted(want_set)),
                               "impl": " / ".join(sorted(got_set))})
    return {
        "mockup": mockup, "screen": screen,
        "mockup_classes": len(mock), "impl_classes": len(impl),
        "missing": missing, "reused": reused,
        "shared": len(shared), "mismatched": mismatched,
        "alias_pairs": len(mockup_diff._ALIAS),
    }


def main(argv: list[str]) -> int:
    want_json = "--json" in argv
    rows: list[dict] = []
    for mockup, screen, label in PAIRS:
        if screen is None:
            rows.append({"label": label, "mockup": mockup, "screen": None,
                         "note": "没有独立 css（在 app.js/app.css 里）"})
            continue
        row = measure(mockup, screen)
        row["label"] = label
        rows.append(row)

    if want_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    print("=" * 78)
    print(f"{'屏':<14}{'稿子':<30}{'缺块':>6}{'共有':>6}{'值差':>6}  判定")
    print("-" * 78)
    total_missing = total_mismatch = 0
    for row in rows:
        if row.get("screen") is None:
            print(f"{row['label']:<14}{row['mockup']:<30}{'—':>6}{'—':>6}{'—':>6}  {row.get('note','')}")
            continue
        if row.get("error"):
            print(f"{row['label']:<14}{row['mockup']:<30}  {row['error']}")
            continue
        miss, mism = len(row["missing"]), len(row["mismatched"])
        total_missing += miss
        total_mismatch += mism
        verdict = "OK" if miss == 0 and mism == 0 else "差"
        print(f"{row['label']:<14}{row['mockup']:<30}{miss:>6}{row['shared']:>6}{mism:>6}  {verdict}")

    print("-" * 78)
    print(f"合计：缺块 {total_missing} 个、值差 {total_mismatch} 条")

    problems = [r for r in rows if r.get("screen") and
                (r.get("missing") or r.get("mismatched"))]
    if problems:
        print("\n需要处理的缺块（前 12 个）与值差（前 12 条）：")
        for row in problems:
            print(f"\n  【{row['label']}】")
            if row["missing"]:
                print(f"    缺块 {len(row['missing'])}："
                      + " ".join(row["missing"][:12])
                      + (" …" if len(row["missing"]) > 12 else ""))
            for item in row["mismatched"][:12]:
                print(f"    .{item['class']:<12} {item['prop']:<20} "
                      f"稿子={item['mockup']!r:20} 实现={item['impl']!r}")
            if len(row["mismatched"]) > 12:
                print(f"    …（还有 {len(row['mismatched']) - 12} 条值差）")
    else:
        print("\n全部对齐。")
    return 0 if total_missing == 0 and total_mismatch == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
