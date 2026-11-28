"""真实使用区那一屏的查询：逐步记录 + 与稿子的设计逐条对比。

用户原话："查的具体设计明显有问题…没有 HTML 时期那么好用"。

**稿子（`21-prototype-v7-io.html` 的 `renderPanel` / `renderRail`）的设计前提：**

1. 条件是**可见的行**（`state.rows`），每行能看到字段/算子/值，可删；
2. **左栏分面与条件是同一个源头** —— 点分面就是往 `state.rows` 里加/改一条
   （`/* 左栏分面现在落成条件行，和条件构建器是同一个源头 */`）；
3. **命中数是每次渲染当场算的**（`id="qcount"`），改条件立刻变，不需要先点"应用"；
4. 「应用」只用于**算**那一段（`state.compute !== state.applied` 才高亮）；
5. 有**命令预览**（"看这条件等于什么命令 ▸"）；
6. 作者分面**显示名字**，可**多选**（`authorPicked` 判断 `vals.indexOf(name)`）。

这个脚本就是把上面六条逐条实测，输出"稿子有 / 我们有 / 差别"。

用法：py -3.11 scripts/probe_query.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8080"
WS = "ws_c862ef9c"
OUT = Path("_scratch/ui_query")
STEPS: list[dict] = []


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        def settle() -> None:
            page.wait_for_selector(".ws-screen", timeout=180000)
            page.wait_for_function(
                "() => { const b = document.querySelector('.ws-screen');"
                " return b && b.innerText.indexOf('读数中') === -1; }", timeout=180000)
            page.wait_for_timeout(900)

        def state_of(name: str, note: str) -> None:
            def text(sel: str) -> str:
                node = page.query_selector(sel)
                return node.inner_text().strip() if node else ""

            item = {
                "step": name,
                "note": note,
                "url": page.url,
                # 命中数：找"命中/匹配 N 条"那一句
                "count_line": next((ln.strip() for ln in text("#res").splitlines()
                                    if "命中" in ln or "匹配" in ln), ""),
                "cond_rows": len(page.query_selector_all("#qpanel .cnd")),
                "cond_text": " | ".join(
                    n.inner_text().replace("\n", " ")[:60]
                    for n in page.query_selector_all("#qpanel .cnd"))[:300],
                "where_value": (page.input_value("#ws-where")
                                if page.query_selector("#ws-where") else ""),
                "result_rows": len(page.query_selector_all("#res tbody tr, #res .trow")),
                "panel_open": bool(page.query_selector("#qpanel")
                                   and not page.query_selector("#qpanel").get_attribute("hidden")),
                "facet_labels": [f.inner_text().replace("\n", " ")[:22]
                                 for f in page.query_selector_all("#rail .facet")][:8],
                "errors": list(errors),
                "shot": str(OUT / f"{name}.png"),
            }
            page.screenshot(path=item["shot"], full_page=False)
            STEPS.append(item)
            errors.clear()
            print(f"[{name}] 行={item['result_rows']:4} 条件行={item['cond_rows']:2} "
                  f"where={item['where_value'][:24]!r}")
            print(f"        {item['count_line'][:80]}")

        page.goto(f"{BASE}/#/workspace/{WS}", wait_until="domcontentloaded", timeout=60000)
        settle()
        state_of("00-initial", "刚进区")

        # ① 点一个作者分面（看：有没有条件行长出来 / 命中数变了没）
        facets = page.query_selector_all("#rail .facet")
        authors = [f for f in facets if len(f.inner_text().replace("\n", "")) > 12]
        print(f"\n分面 {len(facets)} 个，其中作者类 {len(authors)} 个")
        if authors:
            authors[0].click()
            settle()
            state_of("10-facet-1", "点第 1 个作者分面")

            # ② 再点第 2 个作者：累加还是替换？（稿子是累加：`in` + vals）
            facets = page.query_selector_all("#rail .facet")
            authors = [f for f in facets if len(f.inner_text().replace("\n", "")) > 12]
            if len(authors) >= 2:
                authors[1].click()
                settle()
                state_of("11-facet-2", "再点第 2 个作者（看累加/替换）")

        # ③ 点那几个「+ …」chip，看条件行有没有变化
        for label in ("+ 字段条件", "+ 关系条件", "+ 或组", "+ 语义条件", "⊕ 混合模板"):
            chip = None
            for node in page.query_selector_all("#qpanel .addcond"):
                if node.inner_text().strip().startswith(label[:4]):
                    chip = node
                    break
            if chip is None:
                print(f"[chip] 找不到「{label}」")
                STEPS.append({"step": f"20-chip-{label}", "note": "找不到这个 chip"})
                continue
            before = len(page.query_selector_all("#qpanel .cnd"))
            chip.click()
            page.wait_for_timeout(700)
            after = len(page.query_selector_all("#qpanel .cnd"))
            state_of(f"20-chip-{label.strip('+ ⊕ ')}",
                     f"点「{label}」：条件行 {before} → {after}")

        # ④ where 打字 + 「应用」
        if page.query_selector("#ws-where"):
            page.fill("#ws-where", "voteup_count > 1000")
            page.wait_for_timeout(400)
            state_of("30-typed", "where 里输入，**还没点应用**（看命中数有没有当场变）")
            if page.query_selector("#ws-apply"):
                page.click("#ws-apply")
                settle()
                state_of("31-applied", "点「应用」之后")

        # ⑤ 算：五个选项
        for label in ("不分组", "按 类", "按 作者", "按 月分桶", "聚类"):
            target = None
            for node in page.query_selector_all("#qpanel .opt"):
                if node.inner_text().strip() == label:
                    target = node
                    break
            if target is None:
                print(f"[算] 找不到「{label}」")
                continue
            target.click()
            page.wait_for_timeout(2200)
            state_of(f"40-{label.replace(' ', '')}", f"算：点「{label}」")

        # ⑥ 命令预览
        if page.query_selector("#ws-cmd"):
            page.click("#ws-cmd")
            page.wait_for_timeout(700)
            state_of("50-cmd", "点命令预览")

        browser.close()

    (OUT / "steps.json").write_text(
        json.dumps(STEPS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{len(STEPS)} 步 → {OUT / 'steps.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())


