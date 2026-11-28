"""区屏冒烟：开页面 → 等 .ws-screen → 把结构/文案/计数打出来（并截图）。

用法：py -3.11 scripts/ws_smoke.py [--base http://127.0.0.1:8080]
"""
from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path("docs/reviews/shots/2026-11-16-ws")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--ws", default="ws_c862ef9c")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text}")
                if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))

        page.goto(args.base + "/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)
        try:
            page.fill("#door-name", "admin")
            page.fill("#door-password", "demo1234")
            page.click("#door-enter")
            page.wait_for_function("() => location.hash.indexOf('#/') >= 0", timeout=60000)
        except Exception as exc:  # noqa: BLE001
            print("登录步骤跳过：", exc.__class__.__name__)

        page.goto(args.base + f"/#/workspace/{args.cur}" if False else
                  args.base + f"/#/workspace/{args.ws}", wait_until="domcontentloaded",
                  timeout=60000)
        try:
            page.wait_for_selector("#ws-screen", timeout=180000)
        except Exception as exc:  # noqa: BLE001
            print("等 #ws-screen 超时：", exc.__class__.__name__)
        page.wait_for_function(
            "() => !document.querySelector('.progress.on')", timeout=180000)
        page.wait_for_timeout(800)

        def count(selector: str) -> int:
            return page.locator(selector).count()

        print("url:", page.url)
        print("phead h1:", page.locator(".phead h1").inner_text())
        print("facts:", page.locator(".phead .facts").inner_text())
        print("view chips:", page.locator(".views .view").all_inner_texts())
        print("tright:", page.locator(".tright").inner_text().replace("\n", " | "))
        print("qlab:", page.locator(".qpanel .qlab").all_inner_texts())
        print("addrow:", page.locator(".qpanel .addrow").inner_text().replace("\n", " | "))
        print("compute opts:", page.locator(".qpanel .qrow .opt").all_inner_texts())
        print("qcount:", page.locator("#qcount").inner_text())
        print("cmd:", page.locator(".qpanel .cmd").inner_text())
        print("rail heads:", page.locator(".rail .rail-h").all_inner_texts())
        print("facets:", count(".rail .facet"))
        print("rows:", count(".res .row"), "| grow:", count(".res .grow"),
              "| rhead:", count(".res .rhead"))
        print("rfoot:", page.locator(".res .rfoot").inner_text()
              if count(".res .rfoot") else "—")
        print("first row:", page.locator(".res .row").first.inner_text().replace("\n", " | ")
              if count(".res .row") else "—")
        print("note:", page.locator(".note").inner_text()[:120] if count(".note") else "—")
        page.screenshot(path=str(OUT / "smoke-01.png"), full_page=True)
        print("errors:", errors[:6])
        browser.close()
    print("shot:", OUT / "smoke-01.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
