"""逐元素核样式：稿子（`file://`）与实现（`:8080`）上**同一个选择器**的 computed style 并排比。

## 为什么分三桶

一律平铺着比，报出来的大多是**宿主差异**而不是这一屏的差异：

* **real**（必须 0）：字号 / 行高 / 字距 / 字重 / 颜色 / 背景 / 内边距 / 边框 / 文本变换 ——
  这些是"稿子怎么写的就该怎么长"。
* **layout**（允许非 0，逐条附原因）：`width` / `height` / `margin` / `gridTemplateColumns` ——
  它们随**宿主容器宽度**与**数据条数**走。稿子是 1320 的独立原型页，这一屏长在全站
  `#app`（1080 列 / 内容 1024）里，所以宽度必然不同；这一桶只用来**核对比例**（比如 `.det`
  的 `190px` 与 `auto` 那两列、`.rail` 的 196px 是不随宿主变的）。
* **missing**（只在一侧存在）：浮层要**先打开**才量得到。脚本会按顺序把抽屉 / 加东西浮层 /
  选择器 / 簇浮层在**两边都点开**，再量各自的那批选择器。

用法：
    py -3.11 scripts/ws_style_audit.py [--base http://127.0.0.1:8080] [--ws ws_c862ef9c]

退出码 0 = `real` 桶为空；1 = 有真差异。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
MOCKUP = ROOT / "docs/design/mockups/21-prototype-v7-io.html"
OUT = ROOT / "docs/reviews/shots/2026-11-16-workspace"

#: 只在浮层打开时才存在的选择器（下面按 `setp` 分组逐组打开再量）。
OVERLAY_SELECTORS = {
    "drawer": [".drawer", ".dr-h", ".dr-id", ".dr-title", ".dr-body .kv", ".dr-body .kv .k",
               ".dr-body .kv .v", ".dr-note", ".dr-act .btn", ".dr-ex", ".projd"],
    "modal": [".modal.add", ".m-h", ".addbody", ".addmain", ".addside", ".cart",
              ".c-empty", ".addfoot", ".sect-h", ".frow"],
    "picker": [".pk", ".pk-h", ".pk-q input", ".pk-list", ".pk-row", ".pk-row .nm",
               ".pk-row .tk", ".pk-row .mt", ".pk-row .en", ".pk-foot"],
    "cluster": [".clwrap", ".clg", ".cl-face", ".cl-dot", ".cl-lab", ".clnote"],
}

BASE_SELECTORS = [
    ".phead", ".phead h1", ".phead .lock", ".phead .facts", ".phead .facts b", ".phead .upd",
    ".band", ".progress", ".toolbar", ".views", ".view", ".view.on", ".tright",
    ".btn", ".btn.dark", ".btn.lite",
    ".qpanel", ".qrow", ".qrow.mode", ".qlab.cn", ".opt", ".opt.on", ".cnds", ".addrow",
    ".addcond", ".qfoot", ".qfoot .count", ".qfoot .cmd", ".sorts", ".sorts .sk",
    ".body", ".rail", ".rail-h", ".facet", ".facet .fh", ".facet .fb", ".facet .fb i",
    ".res", ".rhead.det", ".rhead.det span", ".row", ".row .cb", ".row .kind.a", ".row .ttl",
    ".row .t2", ".rfoot", ".empty", ".note", ".xio-btn", ".tip",
]

#: real 桶：这些属性差一点就是"不像"。
REAL_PROPS = ["fontSize", "lineHeight", "letterSpacing", "fontWeight", "fontStyle",
              "color", "backgroundColor", "padding", "paddingTop", "paddingBottom",
              "paddingLeft", "paddingRight", "border", "borderBottom", "borderTop",
              "textTransform", "fontFamily", "fontVariantNumeric"]
#: layout 桶：随宿主宽度与数据条数走。
LAYOUT_PROPS = ["width", "height", "margin", "marginLeft", "marginTop", "gap",
                "gridTemplateColumns", "display", "maxWidth", "minWidth", "maxHeight",
                "position", "overflow", "whiteSpace", "textAlign"]

PROPS = REAL_PROPS + LAYOUT_PROPS


def read(page, selectors: list[str]) -> dict:
    return page.evaluate(
        """(args) => {
            const [sels, props] = args;
            const out = {};
            for (const sel of sels) {
                let node = null;
                try { node = document.querySelector(sel); } catch (e) { node = null; }
                if (!node) { out[sel] = null; continue; }
                const cs = getComputedStyle(node);
                const row = {};
                for (const p of props) row[p] = cs[p];
                out[sel] = row;
            }
            return out;
        }""",
        [selectors, PROPS],
    )


def open_drawer(page) -> None:
    page.locator(".res .row, .row").first.click()
    page.wait_for_timeout(320)


def open_modal(page) -> None:
    page.locator(".tright .btn", has_text="加东西").first.click()
    page.wait_for_timeout(420)


def open_picker(page) -> None:
    page.locator(".addcond", has_text="字段条件").first.click()
    page.wait_for_timeout(320)
    page.locator(".cnds .cnd .valbox .addcond").first.click()
    page.wait_for_timeout(420)


def open_cluster(page) -> None:
    page.locator(".views .view", has_text="分布").first.click()
    page.wait_for_timeout(2500)
    node = page.locator(".clwrap .clg")
    if node.count():
        node.first.click()
        page.wait_for_timeout(320)


def collect(page, base_wait: bool) -> dict:
    got = {"base": read(page, BASE_SELECTORS)}
    for name, opener in (("drawer", open_drawer), ("modal", open_modal),
                         ("picker", open_picker), ("cluster", open_cluster)):
        page.keyboard.press("Escape")
        page.wait_for_timeout(220)
        try:
            opener(page)
            got[name] = read(page, OVERLAY_SELECTORS[name])
        except Exception as exc:                       # noqa: BLE001 - 量不到就照实说
            got[name] = {"__error__": str(exc)[:120]}
        page.keyboard.press("Escape")
        page.wait_for_timeout(220)
    return got


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--ws", default="ws_c862ef9c")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        page.goto(MOCKUP.as_uri(), wait_until="domcontentloaded")
        page.wait_for_timeout(900)
        mock = collect(page, True)
        page.close()
        # 换一张新页量实现：稿子那一页按过 Esc（它的全局 Esc 会 `history.back()`），
        # 同一个标签页继续导航会把状态带过来。
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        page.goto(f"{args.base}/#/workspace/{args.ws}", wait_until="domcontentloaded")
        page.wait_for_selector(".ws-screen", timeout=60000)
        page.wait_for_function(
            "() => !document.querySelector('.progress.on')"
            " && (document.querySelector('#phead h1') || {}).innerText"
            " && document.querySelector('#phead h1').innerText.trim() !== '—'", timeout=300000)
        page.wait_for_timeout(600)
        impl = collect(page, True)
        browser.close()

    real: list[dict] = []
    layout: list[dict] = []
    missing: list[str] = []
    for group, selectors in (("base", BASE_SELECTORS), *OVERLAY_SELECTORS.items()):
        for sel in selectors:
            want = (mock.get(group) or {}).get(sel)
            got = (impl.get(group) or {}).get(sel)
            if not want or not got:
                missing.append(f"{group}:{sel}（{'稿子' if not want else '实现'}没有）")
                continue
            for prop in PROPS:
                if want.get(prop) == got.get(prop):
                    continue
                item = {"group": group, "selector": sel, "prop": prop,
                        "mockup": want.get(prop), "impl": got.get(prop)}
                (real if prop in REAL_PROPS else layout).append(item)

    report = {"real": real, "layout": layout, "missing": missing}
    (OUT / "style-audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(f"real（真差异，必须 0）：{len(real)} 条")
    for item in real[:60]:
        print(f"   {item['selector']:<26} {item['prop']:<18} "
              f"稿子={item['mockup']!r:<26} 实现={item['impl']!r}")
    print(f"layout（随宿主宽度/数据条数走）：{len(layout)} 条")
    seen = set()
    for item in layout[:40]:
        key = (item["selector"], item["prop"])
        if key in seen:
            continue
        seen.add(key)
        print(f"   {item['selector']:<26} {item['prop']:<18} "
              f"稿子={item['mockup']!r:<26} 实现={item['impl']!r}")
    print(f"只在一侧存在：{len(missing)} 条")
    for line in missing[:20]:
        print("   ", line)
    return 0 if not real else 1


if __name__ == "__main__":
    raise SystemExit(main())
