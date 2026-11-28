"""真实浏览器实测（Playwright + Chromium）：走一遍所有路由，截图 + 收集控制台错误。

为什么要有这个：DOM 桩只验"渲染函数跑得起来"，`node --check` 只验语法。
两者都验不了"真实浏览器里长什么样、有没有 CSS 塌掉、有没有 404、
点了按钮会不会真的发请求"。这一条补的就是那一层。

用法：
    py -3.11 scripts/ui_smoke.py [--base http://127.0.0.1:8080] [--login admin:demo1234]

产出：
    _scratch/ui_shots/*.png          每个路由一张全页截图
    _scratch/ui_shots/report.json    每个路由的 {url, title, consoleErrors, httpErrors, textLen}
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROUTES = [
    ("landing", "#/"),
    ("mainlib", "#/mainlib"),
    ("workspace", "#/workspace/main"),
    ("admin", "#/admin"),
]

SHOTS = Path("_scratch/ui_shots")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--login", default="", help="user:pass；给了就登录后再跑")
    args = parser.parse_args()

    SHOTS.mkdir(parents=True, exist_ok=True)
    report = {}

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})

        errors: list[str] = []
        failed: list[str] = []
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text}")
                if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("requestfailed",
                lambda r: failed.append(f"{r.method} {r.url} — {r.failure}"))
        page.on("response",
                lambda r: failed.append(f"HTTP {r.status} {r.url}")
                if r.status >= 400 else None)

        page.goto(args.base + "/", wait_until="networkidle", timeout=90000)

        if args.login:
            user, _, password = args.login.partition(":")
            page.fill("#u", user)
            page.fill("#p", password)
            page.click("text=进入我的区")
            page.wait_for_timeout(3000)

        for name, hash_ in ROUTES:
            errors.clear()
            failed.clear()
            page.goto(args.base + "/" + hash_, wait_until="networkidle", timeout=120000)
            page.wait_for_timeout(2500)
            body = page.inner_text("body")
            shot = SHOTS / f"{name}.png"
            page.screenshot(path=str(shot), full_page=True)
            report[name] = {
                "hash": hash_,
                "title": page.title(),
                "text_length": len(body),
                "head": body[:400].replace("\n", " | "),
                "console": list(errors),
                "network": list(failed),
                "shot": str(shot),
            }
            flag = "OK " if not errors and not failed else "!! "
            print(f"{flag}{name:12} text={len(body):6}  console={len(errors)}  net={len(failed)}")
            for one in errors[:3]:
                print(f"      console: {one[:150]}")
            for one in failed[:3]:
                print(f"      network: {one[:150]}")

        browser.close()

    (SHOTS / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告：{SHOTS / 'report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
