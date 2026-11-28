"""真实浏览器全流程走一遍 + 每步截图。

流程：门口 → 填表登录 → 我的区 → 总库 → 点一行开抽屉 → 管理 → 登出
每步截图，并记录控制台错误、网络失败、以及**等到真正有内容**才继续
（不是死等固定秒数——这个库有 21 万行，接口冷启动要几十秒）。

用法：
    py -3.11 scripts/ui_flow.py [--base http://127.0.0.1:8080] [--user admin] [--password demo1234]

产出：_scratch/ui_flow/*.png + flow.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path("_scratch/ui_flow")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="demo1234")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    steps: list[dict] = []

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})

        console: list[str] = []
        network: list[str] = []
        page.on("console", lambda m: console.append(f"{m.type}: {m.text}")
                if m.type == "error" else None)
        page.on("pageerror", lambda e: console.append(f"pageerror: {e}"))
        page.on("requestfailed",
                lambda r: network.append(f"FAILED {r.method} {r.url}"))
        page.on("response",
                lambda r: network.append(f"HTTP {r.status} {r.url}")
                if r.status >= 400 else None)

        def shot(name: str, note: str) -> None:
            path = OUT / f"{name}.png"
            page.screenshot(path=str(path), full_page=True)
            body = page.inner_text("body")
            steps.append({
                "step": name,
                "note": note,
                "url": page.url,
                "text_length": len(body),
                "head": body[:500].replace("\n", " ⏎ "),
                "console": list(console),
                "network": list(network),
                "shot": str(path),
            })
            print(f"[{name}] {note}")
            print(f"   url={page.url}  text={len(body)}  "
                  f"console={len(console)}  net={len(network)}")
            print(f"   {body[:180].replace(chr(10), ' | ')}")
            console.clear()
            network.clear()

        # ── 1. 门口 ────────────────────────────────────────────────────
        page.goto(args.base + "/", wait_until="domcontentloaded", timeout=60000)
        # 门口要等 mm-info + mm-profile + mm-stats（21 万行上冷启动约 45 秒）
        page.wait_for_selector("text=四个动作", timeout=180000)
        page.wait_for_timeout(1500)
        shot("01-landing", "门口（未登录）")

        # ── 2. 填表登录 ────────────────────────────────────────────────
        # 表单 id 是 `door-name` / `door-password` / `door-enter`（见 app.js 的
        # `renderDoor`）；不是稿子里的 `#u` / `#p`——稿子是静态稿，实现用带前缀的 id。
        page.fill("#door-name", args.user)
        page.fill("#door-password", args.password)
        shot("02-typed", "已在表单里填好账号口令（口令不落盘，只看界面）")
        page.click("#door-enter")
        # 登录后会跳到「我的区」或总库。**两件事都要等**：
        #   ① 地址栏真的换了 hash（否则还在门口，门口本身就有 1400 字，
        #      只等"字数够"会立刻返回上一屏——这就是第一次截到登录中的原因）
        #   ② 新屏的「读数中…」消失（这一屏冷启动要十几秒）
        try:
            page.wait_for_function(
                "() => location.hash.indexOf('#/workspace/') === 0"
                " || location.hash.indexOf('#/mainlib') === 0", timeout=60000)
            page.wait_for_function(
                "() => document.body.innerText.indexOf('读数中') === -1",
                timeout=120000)
        except Exception as exc:
            print(f"   等首屏超时：{exc.__class__.__name__}")
        page.wait_for_timeout(1200)
        shot("03-after-login", "点「进入我的区」之后")

        # ── 3. 我的区 ──────────────────────────────────────────────────
        page.goto(args.base + "/#/workspace/main", wait_until="domcontentloaded",
                  timeout=60000)
        try:
            page.wait_for_selector(".ws-screen", timeout=120000)
        except Exception:
            pass
        page.wait_for_timeout(3000)
        shot("04-workspace", "区（主工作区）")

        # ── 4. 总库 ────────────────────────────────────────────────────
        page.goto(args.base + "/#/mainlib", wait_until="domcontentloaded",
                  timeout=60000)
        try:
            page.wait_for_selector(".qbar, .frames", timeout=180000)
        except Exception:
            pass
        page.wait_for_timeout(4000)
        shot("05-mainlib", "总库（仪表盘四块 + 查询面板 + 结果表）")

        # ── 5. 点结果表的一行开抽屉 ────────────────────────────────────
        clicked = False
        for selector in ("table tbody tr", ".rlist .row", ".trow", "tbody tr"):
            rows = page.query_selector_all(selector)
            if rows:
                rows[0].click()
                clicked = True
                break
        page.wait_for_timeout(4000)
        shot("06-drawer", f"点第一行之后的抽屉（点到了：{clicked}）")

        # ── 6. 管理 ────────────────────────────────────────────────────
        page.goto(args.base + "/#/admin", wait_until="domcontentloaded",
                  timeout=60000)
        try:
            page.wait_for_selector(".adminrail, .vhead", timeout=180000)
        except Exception:
            pass
        page.wait_for_timeout(3000)
        shot("07-admin", "管理（五组）")

        # ── 7. 登出 ────────────────────────────────────────────────────
        try:
            page.click("text=登出", timeout=10000)
            page.wait_for_timeout(4000)
        except Exception as exc:
            print(f"   登出按钮没点到：{exc}")
        shot("08-after-logout", "登出之后")

        browser.close()

    (OUT / "flow.json").write_text(
        json.dumps(steps, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n截图目录：{OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
