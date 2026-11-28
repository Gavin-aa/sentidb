"""把区那一屏的**每一个查询条件**都试一遍：能不能加、加了什么效果、能不能取消。

用户要求："把所有查的条件试一遍，而且要测试添加条件、取消条件"。

## 场景怎么组织

每个场景都是：**重新加载页面 → 做一步 → 记录 → 反向操作 → 记录**。
重载是为了让每个场景从同一个干净状态出发（不然上一个场景的条件会串味）。

记录的字段：
    where 框的值 / 命中数那一句 / 条件行数 / 结果行数 / 是否报错 / 截图

用法：py -3.11 scripts/probe_query_all.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8080"
WS = "ws_c862ef9c"
OUT = Path("_scratch/ui_query_all")
ROWS: list[dict] = []


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.png"):
        old.unlink()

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
            page.wait_for_timeout(700)

        def reload_clean() -> None:
            page.goto(f"{BASE}/#/workspace/{WS}", wait_until="domcontentloaded",
                      timeout=60000)
            settle()

        def where() -> str:
            node = page.query_selector("#ws-where")
            return page.input_value("#ws-where") if node else "(无 where 框)"

        def count_line() -> str:
            text = page.inner_text("#res")
            for line in text.splitlines():
                if "匹配" in line or "命中" in line:
                    return line.strip()[:70]
            return "(没有命中那一行)"

        def record(scenario: str, action: str, extra: str = "") -> None:
            item = {
                "scenario": scenario,
                "action": action,
                "where": where()[:90],
                "count": count_line(),
                "cond_rows": len(page.query_selector_all("#qpanel .cnd")),
                "result_rows": len(page.query_selector_all("#res tbody tr, #res .trow")),
                "extra": extra,
                "errors": list(errors),
                "shot": str(OUT / f"{scenario}__{action}.png"),
            }
            page.screenshot(path=item["shot"], full_page=False)
            ROWS.append(item)
            errors.clear()
            print(f"  [{action}] where={item['where'][:38]!r:42} {item['count'][:44]}")

        def apply_query() -> None:
            if page.query_selector("#ws-apply"):
                page.click("#ws-apply")
                settle()

        def find_chip(label: str):
            node = page.query_selector(f"#qpanel .addcond:text-is('{label}')")
            if node:
                return node
            for candidate in page.query_selector_all("#qpanel .addcond"):
                if candidate.inner_text().strip() == label:
                    return candidate
            return None

        # ── 场景 A：五个「+ …」chip ────────────────────────────────────
        print("\n=== A · 五个「+ …」chip ===")
        for label in ("+ 字段条件", "+ 关系条件", "+ 或组", "+ 语义条件", "⊕ 混合模板"):
            reload_clean()
            before = where()
            chip = find_chip(label)
            if chip is None:
                ROWS.append({"scenario": "A-chip", "action": label,
                             "where": "(找不到这个 chip)", "count": "", "cond_rows": 0,
                             "result_rows": 0, "extra": "不在 .addcond 里（可能是灰的）",
                             "errors": [], "shot": ""})
                print(f"  [{label}] 找不到（不在 .addcond 里）")
                continue
            chip.click()
            page.wait_for_timeout(800)
            record("A-chip", label, f"点前 where={before!r}")
            apply_query()
            record("A-chip", label + "-应用后")

        # ── 场景 B：where 里的各种谓词 ────────────────────────────────
        print("\n=== B · where 谓词 ===")
        CASES = [
            ("比较", "voteup_count > 1000"),
            ("等于", "src_id == '57275132'"),
            ("集合", "src_id in ['57275132','106170261']"),
            ("字面", "body_text contains '内卷'"),
            ("与", "voteup_count > 100 and comment_count > 100"),
            ("或", "voteup_count > 5000 or comment_count > 5000"),
            ("括号", "(voteup_count > 100 or comment_count > 100) and is_collapsed == '0'"),
            ("空集", "src_id in []"),
            ("坏语法", "((("),
        ]
        for name, text in CASES:
            reload_clean()
            page.fill("#ws-where", text)
            record("B-where", name + "-输入", text)
            apply_query()
            record("B-where", name + "-应用", text)

        # ── 场景 C：取消条件 ─────────────────────────────────────────
        print("\n=== C · 取消条件 ===")
        reload_clean()
        page.fill("#ws-where", "voteup_count > 1000")
        apply_query()
        record("C-clear", "有条件时")
        # 找 where 那一行的 ✕
        clear = page.query_selector("#qpanel .cnd .x")
        if clear:
            clear.click()
            page.wait_for_timeout(600)
            record("C-clear", "点了 where 行的 ✕")
            apply_query()
            record("C-clear", "✕ 之后再应用")
        else:
            ROWS.append({"scenario": "C-clear", "action": "找不到 where 行的 ✕",
                         "where": where(), "count": count_line(), "cond_rows": 0,
                         "result_rows": 0, "extra": "没有清除按钮", "errors": [], "shot": ""})
            print("  [清除] 找不到 .cnd .x")
        # 清空输入框再应用
        page.fill("#ws-where", "")
        apply_query()
        record("C-clear", "清空输入框再应用")

        # ── 场景 D：或组 ─────────────────────────────────────────────
        print("\n=== D · 或组 ===")
        reload_clean()
        chip = find_chip("+ 或组")
        if chip:
            chip.click()
            page.wait_for_timeout(700)
            record("D-or", "加了一个或组")
            first = page.query_selector("#qpanel .cnd input")
            orbox = page.query_selector("#ws-where-or")
            if first and orbox:
                page.fill("#ws-where", "voteup_count > 5000")
                page.fill("#ws-where-or", "comment_count > 5000")
                record("D-or", "两半都填了")
                apply_query()
                record("D-or", "应用")
            x = page.query_selector("#qpanel .ogroup .x")
            if x:
                x.click()
                page.wait_for_timeout(600)
                record("D-or", "移除或组")

        # ── 场景 E：分面点选 / 取消 ──────────────────────────────────
        print("\n=== E · 分面开关 ===")
        reload_clean()

        def author_facets():
            out = []
            for node in page.query_selector_all("#rail .facet"):
                text = node.inner_text().replace("\n", "")
                # 作者分面的特征是里面有 32 位 hex（现在是截断的 12 位 + …）
                if any(ch in text for ch in "0123456789abcdef") and "answer" not in text:
                    out.append(node)
            return out

        facets = author_facets()
        print(f"  作者分面 {len(facets)} 个")
        if facets:
            facets[0].click()
            settle()
            record("E-facet", "点第 1 个作者（开）")
            facets = author_facets()
            if facets:
                facets[0].click()
                settle()
                record("E-facet", "再点同一个（关）")

        # ── 场景 F：算 ───────────────────────────────────────────────
        print("\n=== F · 算 ===")
        reload_clean()
        page.fill("#ws-where", "voteup_count > 1000")
        apply_query()
        record("F-compute", "先筛出 16 条")
        for label in ("按 类", "按 作者", "按 月分桶", "聚类", "不分组"):
            target = None
            for node in page.query_selector_all("#qpanel .opt"):
                if node.inner_text().strip() == label:
                    target = node
                    break
            if target is None:
                print(f"  [算] 找不到「{label}」")
                continue
            target.click()
            page.wait_for_timeout(2200)
            record("F-compute", label)

        # ── 场景 G：命令预览 ─────────────────────────────────────────
        print("\n=== G · 命令预览 ===")
        if page.query_selector("#ws-cmd"):
            page.click("#ws-cmd")
            page.wait_for_timeout(700)
            cmd_text = page.inner_text("#qpanel") if page.query_selector("#qpanel") else ""
            record("G-cmd", "点命令预览",
                   next((ln for ln in cmd_text.splitlines() if "mm-" in ln), "")[:120])

        browser.close()

    (OUT / "rows.json").write_text(json.dumps(ROWS, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    print(f"\n{len(ROWS)} 条记录 → {OUT / 'rows.json'}；截图 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())


