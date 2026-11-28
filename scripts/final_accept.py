"""最终验收：真实浏览器逐屏截图 + 控制台/网络错误 + **页头一致性**。

为什么单独查页头：三个屏对「这一屏要不要画稿子那条 `.topbar`」做了**不同决定**——

    总库（ml-full）：画稿子的 .topbar，并用 `html:has(.mainlib)` 收起全站壳 → 一条页头
    区  （ws-fix）  ：不画 .topbar，用全站壳                      → 一条页头
    管理（ad-full） ：不画 .topbar，用全站壳                      → 一条页头

**结果都是"一条页头"，但内容与样式不是同一条。** 用户在总库看到
`SENTIDB · 总库 · 提交 #21`，切到区变成 `SentIDB 研究台 store 内卷研究 …`。
这个脚本把三屏的页头**实际文本与几何**都量出来，让差异无处可藏。

用法：py -3.11 scripts/final_accept.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8080"
OUT = Path("_scratch/final")
WS = "ws_c862ef9c"
ANSWER = "57275132"
PERSON = "04b47d06775686a393f1c0fba3d46dc9"
QUESTION = "25023733"

#: (名字, 路由, **目标屏的根元素**)。
#:
#: 第三个字段是必需的，不是装饰：`page.goto` 对"只有 hash 不同"的 URL 是
#: **同文档导航**（SPA 内跳），旧屏的 DOM 还在。第一版只等"字数 > 40 且不含
#: 读数中"，SPA 跳完之后旧内容立刻满足条件 ⇒ **截到的是上一屏**
#: （`#/workspace/...` 的截图里出现的是总库）。等具体根元素才不会再错。
ROUTES = [
    ("01-door", "#/", "#app > *"),
    ("02-mainlib", "#/mainlib", ".mainlib"),
    ("03-workspace", f"#/workspace/{WS}", ".ws-screen"),
    ("04-workspace-main", "#/workspace/main", ".ws-screen"),
    ("05-drawer", f"#/content/answer/{ANSWER}", ".dr-screen, .ws-drawer, aside.drawer"),
    ("06-person", f"#/person/{PERSON}", ".reader-page"),
    ("07-question", f"#/question/{QUESTION}", ".reader-page"),
    ("08-admin", "#/admin", ".admin-screen"),
]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    report: list[dict] = []
    with sync_playwright() as play:
        browser = play.chromium.launch()

        for name, route, root_sel in ROUTES:
            # **每个路由一个全新 page**：同文档导航会让旧屏 DOM 残留，
            # 等待条件就永远"满足"。开新 page = 冷启动，与用户第一次打开一致。
            context = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = context.new_page()
            console: list[str] = []
            network: list[str] = []
            page.on("pageerror", lambda e: console.append(f"pageerror: {e}"))
            page.on("console", lambda m: console.append(f"{m.type}: {m.text}")
                    if m.type == "error" else None)
            page.on("response", lambda r: network.append(f"{r.status} {r.url}")
                    if r.status >= 400 else None)

            page.goto(f"{BASE}/{route}", wait_until="domcontentloaded", timeout=120000)
            try:
                page.wait_for_selector(root_sel, timeout=180000)
                page.wait_for_function(
                    "() => document.body.innerText.indexOf('读数中') === -1",
                    timeout=180000)
            except Exception as exc:
                console.append(f"等待超时：{exc.__class__.__name__} ({root_sel})")
            page.wait_for_timeout(2000)

            # ── 页头：把所有可能是"顶栏"的东西都找出来，量它的位置与文本 ──
            headers = page.evaluate("""() => {
                const out = [];
                const cands = document.querySelectorAll('.topbar, header.topbar, .ml-screen .topbar, header');
                cands.forEach((el) => {
                    const r = el.getBoundingClientRect();
                    if (r.height < 8 || r.top > 120) return;   // 只要顶部那一条
                    const style = getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden') return;
                    out.push({
                        cls: String(el.className || ''),
                        text: (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 90),
                        top: Math.round(r.top), height: Math.round(r.height),
                        bg: style.backgroundColor, font: style.fontSize,
                    });
                });
                return out;
            }""")

            item = {
                "step": name,
                "route": route,
                "url": page.url,
                "text_length": page.evaluate(
                    "() => (document.querySelector('#app') || document.body).innerText.trim().length"),
                "headers": headers,
                "console": list(console),
                "network": list(network),
                "shot": str(OUT / f"{name}.png"),
            }
            page.screenshot(path=item["shot"], full_page=False)
            report.append(item)
            flag = "OK " if not console and not network else "!! "
            print(f"{flag}{name:20} {item['text_length']:>7} 字  页头 {len(headers)} 条")
            for h in headers:
                print(f"      top={h['top']:>3} h={h['height']:>3} bg={h['bg']:<20} "
                      f"font={h['font']:<8} {h['text'][:60]}")
            if console:
                print(f"      控制台: {console[:2]}")
            if network:
                print(f"      网络: {network[:2]}")
            context.close()

        browser.close()

    (OUT / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # ── 页头一致性裁决 ───────────────────────────────────────────────
    print("\n" + "=" * 78)
    print("页头一致性检查（同一个产品，顶部那条应该是同一条）")
    print("-" * 78)
    shapes = {}
    for item in report:
        if not item["headers"]:
            key = "（没有页头）"
        else:
            key = " | ".join(f"{h['cls'].split()[0] if h['cls'] else 'header'}"
                             f"@{h['height']}px" for h in item["headers"])
        shapes.setdefault(key, []).append(item["step"])
    for shape, steps in shapes.items():
        print(f"  {shape:<46} ← {', '.join(steps)}")
    print(f"\n共 {len(shapes)} 种页头形态。"
          + ("（一致）" if len(shapes) <= 1 else "（**不一致，见上**）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
