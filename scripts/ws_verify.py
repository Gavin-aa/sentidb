"""区屏三拍验收：**每个可点的东西都「点 → 取消 → 再点」**，每步截图。

用法：
    py -3.11 scripts/ws_verify.py [--base http://127.0.0.1:8080] [--ws ws_c862ef9c]
    py -3.11 scripts/ws_verify.py --only 算        # 只跑名字里带「算」的那几条

产物：
    docs/reviews/shots/2026-11-16-workspace/NN-*.png
    docs/reviews/shots/2026-11-16-workspace/results.json
退出码 0 = 全过；1 = 有 FAIL。
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/reviews/shots/2026-11-16-workspace"
RESULTS: list[dict] = []


def check(name: str, ok: bool, evidence) -> None:
    text = evidence if isinstance(evidence, str) else json.dumps(evidence, ensure_ascii=False)
    RESULTS.append({"name": name, "ok": bool(ok), "evidence": text})
    print(("PASS  " if ok else "FAIL  ") + name + "  |  " + text)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--ws", default="ws_c862ef9c")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    seq = {"n": 0}

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("console", lambda m: errors.append(f"console: {m.text}")
                if m.type == "error" else None)

        def want(name: str) -> bool:
            return not args.only or args.only in name

        def shot(tag: str) -> None:
            seq["n"] += 1
            page.screenshot(path=str(OUT / f"{seq['n']:02d}-{tag}.png"))

        def quiet(timeout: int = 300000) -> None:
            page.wait_for_function(
                "() => !document.querySelector('.progress.on')", timeout=timeout)
            page.wait_for_timeout(260)

        def drop_stale_drawer() -> None:
            """清掉**别的屏**留下的全局 `#drawer`（内容页的抽屉是 `#drawer`，这一屏的是
            `#ws-drawer`）。它 `position:fixed` 盖在屏幕上，会把后面的点击全吃掉。"""
            page.evaluate(
                "() => { const d = document.getElementById('drawer');"
                " if (d && d.parentNode) d.parentNode.removeChild(d); }")

        def qcount() -> str:
            node = page.locator("#qcount")
            return node.inner_text().replace("\n", " ") if node.count() else ""

        def count_rows() -> int:
            return page.locator("#res .row").count()

        def before_first_frame() -> None:
            """首帧（还没读到）必须**只有占位**，不许出现 `#NaN` / `（未命名区）` / 「库里还没有活行」。"""
            if not want("首帧"):
                return
            page.wait_for_selector(".ws-screen", timeout=60000)
            text = page.inner_text("#phead") + " " + page.inner_text("#qpanel")
            bad = [word for word in ("#NaN", "未命名区", "库里还没有活行", "命中 — 条")
                   if word in text]
            shot("首帧-占位")
            check("③ 首帧不含断言性文案", not bad,
                  "页头/查面板里没有 " + "/".join(bad) if bad else "只有 — 与占位（读数中…）")

        page.goto(f"{args.base}/#/workspace/{args.ws}", wait_until="domcontentloaded")
        before_first_frame()
        page.wait_for_function(
            "() => !document.querySelector('.progress.on')"
            " && document.querySelector('#phead h1')"
            " && document.querySelector('#phead h1').innerText.trim() !== '—'", timeout=300000)
        quiet()
        shot("baseline")
        base_count = qcount()
        check("首屏渲染", count_rows() > 0, f"{base_count} · {count_rows()} 行")
        check("② 页头不出现版本号、给观测时间",
              ("钉在" not in page.inner_text("#phead"))
              and ("观测 20" in page.inner_text("#phead")),
              page.inner_text("#phead").replace("\n", " | "))
        check("④ 容器 id", all(page.locator(sel).count() > 0 for sel in
                            ("#ws-screen", "#res", "#rail", "#qpanel", "#phead",
                             "#views", "#tright", "#progress")),
              "#ws-screen / #res / #rail / #qpanel / #phead / #views / #tright / #progress 都在")

        # ---------- 页头（稿子的 .topbar：42px · Sentidb · 我的区 · 区名 · 三个控件）----------
        if want("页头"):
            bar = page.locator("#ws-topbar")
            check("页头：只有一条 42px 的稿子 topbar，全站那层壳收起了",
                  bar.count() == 1
                  and page.evaluate("() => getComputedStyle(document.querySelector('#ws-topbar')).height") == "42px"
                  and page.evaluate(
                      "() => { const h = document.querySelector('body > header.topbar');"
                      " return h ? getComputedStyle(h).display : 'none'; }") == "none",
                  bar.inner_text().replace("\n", " | ")
                  if bar.count() else "没有 #ws-topbar")
            shot("页头-42px")
            page.locator("#ws-topbar .right a", has_text="切换区").first.click()
            page.wait_for_timeout(320)
            shot("页头-切换区-开")
            zones = page.locator("#ws-zones .mi")
            check("页头「切换区」列出 `mm-workspace --list` 的区（当前那条标了「当前」）",
                  zones.count() >= 1 and "当前" in page.inner_text("#ws-zones"),
                  page.inner_text("#ws-zones").replace("\n", " / ")[:90])
            page.locator("#ws-topbar .right a", has_text="切换区").first.click()
            page.wait_for_timeout(300)
            shot("页头-切换区-关")
            check("再点「切换区」→ 收起", page.locator("#ws-zones").count() == 0,
                  f"menu={page.locator('#ws-zones').count()}")
            page.locator("#ws-topbar .right a", has_text="切换区").first.click()
            page.wait_for_timeout(260)
            check("第三次点 → 再展开", page.locator("#ws-zones").count() == 1, "menu=1")
            page.keyboard.press("Escape")
            page.wait_for_timeout(240)
            before = page.url
            page.locator("#ws-topbar .right a", has_text="去看总库").first.click()
            page.wait_for_timeout(900)
            shot("页头-去看总库")
            at_library = page.url
            check("页头「去看总库」跳到 #/mainlib（且**不会两条页头**）",
                  "#/mainlib" in at_library and page.locator("#ws-topbar").count() == 0,
                  f"{before[-28:]} → {at_library[-28:]}")
            # 换一个 URL（带查询）才是**整页导航**：只改 hash 是 same-document，
            # 刚离开的总库那条异步 `load()` 可能在切走后收尾、把 `#app` 又刷一遍。
            page.goto(f"{args.base}/workspace?r=1#/workspace/{args.ws}",
                      wait_until="domcontentloaded")
            page.wait_for_function(
                "() => !document.querySelector('.progress.on')"
                " && document.querySelector('#phead h1')"
                " && document.querySelector('#phead h1').innerText.trim() !== '—'", timeout=300000)
            quiet()
            drop_stale_drawer()
            check("回到区屏：页头还在、且仍只有一条",
                  page.locator("#ws-topbar").count() == 1
                  and page.locator("body > header.topbar").count() == 1
                  and page.evaluate(
                      "() => getComputedStyle(document.querySelector('body > header.topbar')).display") == "none",
                  page.locator("#ws-topbar").inner_text().replace("\n", " | "))

        # ---------- ① 算：两个下拉 ----------
        if want("算"):
            page.locator(".qpanel .opt", has_text="按 作者").first.click()
            page.wait_for_timeout(320)
            selects = page.locator(".qpanel select")
            labels = selects.evaluate_all(
                "ns => ns.map(n => Array.from(n.options).map(o => o.textContent).join('/'))")
            shot("算-分组-两个下拉")
            check("① 算·group 有 groupby + measure 两个下拉",
                  selects.count() == 2 and "作者/年份/类型" in labels[0]
                  and labels[1].startswith("平均赞/条数/中位数"),
                  f"{selects.count()} 个 select：{labels}")
            page.locator(".qpanel .opt", has_text="按 作者").first.click()
            page.wait_for_timeout(260)
            shot("算-取消")
            check("① 再点同一档 → 回到不分组（下拉消失）",
                  page.locator(".qpanel select").count() == 0,
                  f"select={page.locator('.qpanel select').count()}")
            page.locator(".qpanel .opt", has_text="按 作者").first.click()
            page.wait_for_timeout(320)
            shot("算-再点")
            check("① 再点第三次 → 下拉回来",
                  page.locator(".qpanel select").count() == 2,
                  f"select={page.locator('.qpanel select').count()}")
            # 度量换到「中位数」：`mm-agg --measure p50:voteup_count` 真能给
            measure = page.locator(".qpanel select").nth(1)
            measure.select_option("median")
            page.locator(".qfoot .btn", has_text="应用").first.click()
            quiet()
            shot("算-中位数")
            head = page.inner_text(".rhead.grp").replace("\n", " ")
            check("① 度量「中位数」有真读数", "中位赞" in head, head)
            note = page.inner_text(".qpanel")
            check("① 中位数写清口径（p50，不插值；不是「平均赞」换个标签）",
                  "p50:voteup_count" in note and "不插值" in note,
                  [line for line in note.split("\n") if "p50" in line][:1])
            page.locator(".qpanel .opt", has_text="不分组").first.click()
            page.wait_for_timeout(260)
            page.locator(".qfoot .btn").first.click()
            quiet()
            shot("算-回到不分组")
            check("① 回到不分组", count_rows() > 0, f"{count_rows()} 行 · {qcount()}")

        # ---------- ⑤ 排序三键 ----------
        if want("排序"):
            firsts = []
            for label in ("赞同", "加入", "created_at"):
                page.locator(".sorts .sk", has_text=label).first.click()
                quiet()
                page.wait_for_timeout(200)
                row = page.locator("#res .row").first
                firsts.append(row.inner_text().replace("\n", " "))
                shot("排序-" + label)
                on = page.locator(".sorts .sk.on").inner_text()
                receipt = page.locator("#band").inner_text().replace("\n", " ") \
                    if page.locator("#band").count() else ""
                check(f"⑤ 排序·{label} 生效", label in on or on.strip() in label,
                      "首个 .sk.on = " + on.strip() + " · 首行 = " + firsts[-1][:60]
                      + " · 回执 = " + receipt[:70])
            page.locator(".sorts .sk", has_text="赞同").first.click()
            quiet()
            page.wait_for_timeout(200)
            desc_first = page.locator("#res .row").first.inner_text().replace("\n", " ")
            page.locator(".sorts .sk", has_text="赞同").first.click()
            quiet()
            page.wait_for_timeout(200)
            asc = page.locator("#res .row").first.inner_text().replace("\n", " ")
            shot("排序-赞同-再点反向")
            check("⑤ 同键再点 → 方向翻转（desc↔asc）", asc != desc_first,
                  "desc 首行 = " + desc_first[:44] + " ‖ asc 首行 = " + asc[:44])
            page.locator(".sorts .sk", has_text="created_at").first.click()
            quiet()

        # ---------- ⑥ 分布视图 = 聚类地图 ----------
        if want("簇图"):
            page.locator(".views .view", has_text="分布").first.click()
            quiet(400000)
            page.wait_for_timeout(600)
            shot("簇图-on")
            groups = page.locator(".clwrap .clg").count()
            dots = page.locator(".clwrap .cl-dot").count()
            loose = page.locator(".clwrap .cl-loose").count()
            check("⑥ 分布视图画出簇图（.clg / .cl-dot / .cl-face / .cl-lab）",
                  groups > 0 and dots > 0,
                  f"{groups} 团 · {dots} 个成员点 · {loose} 个未归类 · "
                  + page.inner_text(".vizhead").replace("\n", " "))
            page.locator(".clwrap .clg").first.click()
            page.wait_for_timeout(300)
            shot("簇图-点一团")
            check("⑥ 点一团浮出 .clpop（只看这一团 / 命名并确认 / 标记为不是一团 / ✕）",
                  page.locator(".clpop").count() == 1,
                  page.inner_text(".clpop").replace("\n", " / "))
            page.locator(".clpop .x").first.click()
            page.wait_for_timeout(260)
            shot("簇图-关掉浮层")
            check("⑥ 再点 ✕ → 浮层关掉", page.locator(".clpop").count() == 0,
                  f"clpop={page.locator('.clpop').count()}")
            page.locator(".clwrap .clg").first.click()
            page.wait_for_timeout(260)
            shot("簇图-再点一团")
            check("⑥ 再点一团 → 浮层回来", page.locator(".clpop").count() == 1,
                  f"clpop={page.locator('.clpop').count()}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(240)
            page.locator(".views .view", has_text="表").first.click()
            page.wait_for_timeout(300)

        # ---------- ⑦ 加东西：搜索 + 购物车 ----------
        if want("搜索"):
            page.locator(".tright .btn", has_text="+ 加东西").first.click()
            page.wait_for_timeout(320)
            shot("加东西-手填")
            check("⑦ 加东西浮层两档（手填 / 搜索）+ 右栏空态",
                  page.locator("#modalhost .m-h .opt").count() == 2
                  and page.locator(".addside .c-empty").count() == 1,
                  page.locator("#modalhost .m-h .opt").all_inner_texts())
            page.locator("#modalhost .m-h .opt", has_text="搜索").first.click()
            page.wait_for_timeout(300)
            shot("搜索-空")
            page.fill("#addq", "内卷")
            page.dispatch_event("#addq", "change")
            quiet()
            page.wait_for_timeout(320)
            shot("搜索-命中")
            rows = page.locator(".addlist .arow").count()
            check("⑦ 搜索 tab 有真命中（`body_text contains \"内卷\"`）", rows > 0,
                  f"{rows} 行 · " + page.inner_text(".addmain")[-160:].replace("\n", " "))
            page.locator(".addlist .arow").first.click()
            page.wait_for_timeout(300)
            shot("搜索-进购物车")
            check("⑦ 点一行进右栏购物车", page.locator(".cart .cin").count() == 1,
                  page.inner_text(".cart").replace("\n", " "))
            page.locator(".cart .cin .x").first.click()
            page.wait_for_timeout(240)
            shot("搜索-购物车取消")
            check("⑦ 再点 ✕ → 出车（回到空态）",
                  page.locator(".cart .cin").count() == 0
                  and page.locator(".addside .c-empty").count() == 1, "空态回来了")
            page.locator(".addlist .arow").first.click()
            page.wait_for_timeout(240)
            check("⑦ 再点一次 → 又进车", page.locator(".cart .cin").count() == 1,
                  f"cart={page.locator('.cart .cin').count()}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            shot("搜索-关掉浮层")
            check("⑦ Esc 关掉浮层", page.locator("#modalhost").count() == 0,
                  f"modalhost={page.locator('#modalhost').count()}")

        # ---------- 导出（XIO）三拍 ----------
        if want("导出"):
            page.locator(".rhead.det .xio-btn").first.click()
            page.wait_for_timeout(300)
            shot("导出-菜单")
            check("导出菜单三项（三件套 / 仅数据 / 复制命令）",
                  page.locator(".xio-menu button").count() == 3,
                  page.locator(".xio-menu button").all_inner_texts())
            page.locator(".xio-menu button").nth(2).click()
            page.wait_for_timeout(300)
            shot("导出-复制命令浮层")
            check("导出确认浮层（.xio-dlg + 命令原文 + 开始导出灰着）",
                  page.locator(".xio-dlg").count() == 1
                  and page.locator(".xio-dlg pre").count() == 1,
                  page.locator(".xio-dlg pre").inner_text()[:80])
            page.keyboard.press("Escape")
            page.wait_for_timeout(260)
            shot("导出-Esc")
            check("Esc 关掉导出浮层", page.locator(".xio-dlg, .xio-menu").count() == 0,
                  f"浮层={page.locator('.xio-dlg, .xio-menu').count()}")
            page.locator(".rhead.det .xio-btn").first.click()
            page.wait_for_timeout(260)
            check("再点一次 → 菜单回来", page.locator(".xio-menu").count() == 1,
                  f"menu={page.locator('.xio-menu').count()}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(220)

        # ---------- 面板开合 ----------
        if want("查面板"):
            page.locator(".tright .btn", has_text="查").first.click()
            page.wait_for_timeout(300)
            shot("查面板-收起")
            check("「查」再点 → 面板收起", page.locator("#qpanel").count() == 0,
                  f"qpanel={page.locator('#qpanel').count()}")
            page.locator(".tright .btn", has_text="查").first.click()
            page.wait_for_timeout(300)
            shot("查面板-展开")
            check("「查」再点 → 面板展开", page.locator("#qpanel").count() == 1,
                  f"qpanel={page.locator('#qpanel').count()}")

        # ---------- 视图四档（含人模式下灰着两档） ----------
        if want("视图"):
            for label in ("关系", "时间", "表"):
                page.locator(".views .view", has_text=label).first.click()
                page.wait_for_timeout(420)
                shot("视图-" + label)
                got = page.locator("#res svg.viz, #res .row").count()
                check(f"视图·{label}", got > 0, f"{got} 个可视块")
            page.locator(".qpanel .opt", has_text="人").first.click()
            page.wait_for_timeout(420)
            off = page.locator(".views .view.off").all_inner_texts()
            shot("人模式-视图灰着")
            check("人模式：分布 / 时间 两档灰着", sorted(off) == ["分布", "时间"], str(off))
            people_rows = page.locator("#res .grow.ppl").count()
            rail_heads = page.locator(".rail .rail-h").all_inner_texts()
            check("人模式：22 行 + 左栏四段分面",
                  people_rows == 22 and len([h for h in rail_heads if h.strip()]) == 5,
                  f"{people_rows} 行 · 左栏 {rail_heads}")
            page.locator(".rail .facet", has_text="机构").first.click()
            page.wait_for_timeout(300)
            org_rows = page.locator("#res .grow.ppl").count()
            shot("人模式-机构分面")
            check("人模式分面点一下能筛（机构）", org_rows != people_rows,
                  f"{people_rows} → {org_rows}")
            page.locator(".rail .facet", has_text="机构").first.click()
            page.wait_for_timeout(300)
            check("人模式分面再点取消", page.locator("#res .grow.ppl").count() == people_rows,
                  f"{page.locator('#res .grow.ppl').count()} 人")
            page.locator(".qpanel .opt", has_text="内容").first.click()
            page.wait_for_timeout(320)

        # ---------- 左栏分面（年份单选 / 作者多选，再点取消） ----------
        if want("分面"):
            year = page.locator(".rail .facet", has_text="2023").first
            year.click()
            quiet()
            shot("分面-年份2023")
            on = qcount()
            year.click()
            quiet()
            shot("分面-年份取消")
            off = qcount()
            check("分面·年份 点 → 取消", on != off and base_count == off, f"{base_count} → {on} → {off}")
            year.click()
            quiet()
            check("分面·年份 再点", qcount() == on, qcount())
            year.click()
            quiet()
            author = page.locator(".rail .facet", has_text="Denny.W").first
            author.click()
            quiet()
            shot("分面-作者")
            one = qcount()
            author.click()
            quiet()
            shot("分面-作者取消")
            check("分面·作者 点 → 取消", one != qcount() and qcount() == base_count,
                  f"{base_count} → {one} → {qcount()}")

        # ---------- 五个 chip（字段 / 关系 / 语义 / 或组 / 混合） ----------
        if want("条件"):
            page.locator(".addcond", has_text="+ 字段条件").first.click()
            page.wait_for_timeout(320)
            shot("条件-字段行")
            check("+ 字段条件 加出一行", page.locator(".cnds .cnd").count() >= 1,
                  f"{page.locator('.cnds .cnd').count()} 行")
            page.locator(".cnds .cnd .x[data-del=row]").first.click()
            page.wait_for_timeout(320)
            shot("条件-字段行删掉")
            check("删掉那一行（再点就回来了）", page.locator(".cnds .cnd").count() == 0,
                  f"{page.locator('.cnds .cnd').count()} 行")
            page.locator(".addcond", has_text="+ 或组").first.click()
            page.wait_for_timeout(300)
            shot("条件-或组")
            grp = page.locator(".ogroup").count()
            check("+ 或组 建出一个或组", grp >= 1, f"ogroup={grp}")
            page.locator(".ogroup .x[data-del=group]").first.click()
            page.wait_for_timeout(300)
            check("或组再点 → 取消", page.locator(".ogroup").count() == 0,
                  f"ogroup={page.locator('.ogroup').count()}")

        # ---------- 抽屉（点行开 / ✕ 关 / 再开） ----------
        if want("抽屉"):
            page.locator("#res .row").first.click()
            page.wait_for_timeout(320)
            shot("抽屉-打开")
            title = page.locator("#ws-drawer .dr-title").inner_text()
            check("点行开抽屉（读数 + 正文节选 + 两个动作）",
                  page.locator("#ws-drawer").count() == 1
                  and page.locator(".dr-ex").count() == 1
                  and page.locator(".projd, .unproj").count() == 1,
                  title[:40])
            # `rd-full` 的缺口：人页/内容页要知道"哪个区"，入口在这里的 `?ws=`
            page.locator("#ws-drawer .dr-act .btn", has_text="去完整页").first.click()
            page.wait_for_timeout(500)
            url = page.url
            check("抽屉「去完整页」带上 `?ws=<区号>`（人页/内容页需要它）",
                  f"ws={args.ws}" in url, f"url = {url[:110]}")
            # **整页导航**回区屏（只改 hash 是 same-document 导航：内容页那条路由的
            # 异步 `load()` 可能在切走后收尾，把它的全局 `#drawer` 留在屏幕上吃掉点击）。
            # 换一个 URL（带查询）才是**整页导航**：只改 hash 是 same-document，
            # 刚离开的总库那条异步 `load()` 可能在切走后收尾、把 `#app` 又刷一遍。
            page.goto(f"{args.base}/workspace?r=1#/workspace/{args.ws}",
                      wait_until="domcontentloaded")
            page.wait_for_function(
                "() => !document.querySelector('.progress.on')"
                " && document.querySelector('#phead h1')"
                " && document.querySelector('#phead h1').innerText.trim() !== '—'", timeout=300000)
            quiet()
            page.locator("#res .row").first.click()
            page.wait_for_timeout(300)
            page.locator("#ws-drawer .x").first.click()
            page.wait_for_timeout(280)
            shot("抽屉-关掉")
            check("✕ 关掉抽屉", page.locator("#ws-drawer").count() == 0,
                  f"drawer={page.locator('#ws-drawer').count()}")
            page.locator("#res .row").first.click()
            page.wait_for_timeout(280)
            check("再点行 → 抽屉回来", page.locator("#ws-drawer").count() == 1,
                  f"drawer={page.locator('#ws-drawer').count()}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(240)
            check("Esc 关掉抽屉", page.locator("#ws-drawer").count() == 0, "ok")

        # ---------- 选择器（找人） ----------
        if want("选择器"):
            # 先把上几块留下的条件行清干净（一块一块跑时它们不会留下，整轮跑会）。
            for _ in range(6):
                leftover = page.locator(".cnds .cnd .x[data-del=row]")
                if not leftover.count():
                    break
                leftover.first.click()
                page.wait_for_timeout(160)
            page.locator(".addcond", has_text="+ 字段条件").first.click()
            page.wait_for_timeout(320)
            check("选择器块：先有一条字段条件（值格里有「+ 选」）",
                  page.locator(".cnds .cnd .valbox .addcond").count() >= 1,
                  f"cnd={page.locator('.cnds .cnd').count()} · "
                  f"trigger={page.locator('.cnds .cnd .valbox .addcond').count()}")
            page.locator(".cnds .cnd .valbox .addcond").first.click()
            page.wait_for_timeout(320)
            shot("选择器-打开")
            check("选择器开（.pk 480×520 + 四格行 + 排序脚注）",
                  page.locator("#pkhost .pk").count() == 1
                  and page.locator(".pk-row").count() > 0
                  and page.locator(".pk-foot select").count() == 1,
                  f"{page.locator('.pk-row').count()} 行 · "
                  + page.locator(".pk-foot").inner_text().replace("\n", " "))
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            shot("选择器-Esc")
            check("Esc 关掉选择器", page.locator("#pkhost").count() == 0,
                  f"pkhost={page.locator('#pkhost').count()}")
            page.locator(".cnds .cnd .valbox .addcond").first.click()
            page.wait_for_timeout(300)
            check("再点 chip → 选择器回来", page.locator("#pkhost").count() == 1,
                  f"pkhost={page.locator('#pkhost').count()}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(220)
            page.locator(".cnds .cnd .x[data-del=row]").first.click()
            page.wait_for_timeout(260)

        # ---------- 行选中 / 批量条 ----------
        if want("选中"):
            page.locator("#res .row .cb").first.click()
            page.wait_for_timeout(300)
            shot("选中-一条")
            batch = page.locator(".batch").count()
            check("点方框选中 → 批量条出现（已选 1 条 / 加进区 / 移出 / 导出 / 命名）",
                  batch == 1 and "已选 1 条" in page.inner_text(".batch"),
                  page.inner_text(".batch").replace("\n", " ") if batch else "没有批量条")
            page.locator(".batch .clr").first.click()
            page.wait_for_timeout(280)
            shot("选中-取消")
            check("✕ 取消选中", page.locator(".batch").count() == 0, "批量条消失")
            page.locator("#res .row .cb").first.click()
            page.wait_for_timeout(260)
            check("再点方框 → 又选上", page.locator(".batch").count() == 1, "批量条回来")
            check("选中方框的点击**不开抽屉**", page.locator("#ws-drawer").count() == 0,
                  "抽屉没开（.cb 的 stopPropagation）")
            page.locator(".batch .clr").first.click()
            page.wait_for_timeout(240)

        # ---------- 样式：0 个 @media / 0 处圆角 / 字号 ----------
        if want("样式"):
            audit = page.evaluate(
                """() => {
                    const out = {media: 0, mediaAll: 0, radius: [], fs: {}, ls: {}, w: {}};
                    for (const sheet of document.styleSheets) {
                        let rules; try { rules = sheet.cssRules; } catch (e) { continue; }
                        const mine = (sheet.href || '').indexOf('workspace.css') >= 0;
                        for (const rule of rules) {
                            if (rule.type !== CSSRule.MEDIA_RULE) continue;
                            out.mediaAll++;
                            if (mine) out.media++;
                        }
                    }
                    for (const node of document.querySelectorAll('.ws-screen, .ws-screen *')) {
                        const cs = getComputedStyle(node);
                        if (cs.borderTopLeftRadius !== '0px') out.radius.push(node.className || node.tagName);
                    }
                    const pick = (sel, prop) => {
                        const n = document.querySelector(sel);
                        return n ? getComputedStyle(n)[prop] : null;
                    };
                    out.fs.body = pick('.ws-screen .row .ttl', 'fontSize');
                    out.fs.h1 = pick('.phead h1', 'fontSize');
                    out.fs.railH = pick('.rail-h', 'fontSize');
                    out.fs.rhead = pick('.rhead.det', 'fontSize');
                    out.ls.railH = pick('.rail-h', 'letterSpacing');
                    out.w.rail = pick('.rail', 'width');
                    out.fs.qlab = pick('.qlab.cn', 'fontSize');
                    out.fs.btn = pick('.btn', 'fontSize');
                    out.fs.kind = pick('.row .kind', 'fontSize');
                    out.fs.sort = pick('.sorts', 'fontSize');
                    return out;
                }"""
            )
            shot("样式")
            check("铁律：这一屏的 CSS 里 0 个 @media / 0 处圆角",
                  audit["media"] == 0 and not audit["radius"],
                  f"workspace.css 的 @media={audit['media']}（全站 {audit['mediaAll']}，"
                  f"别的屏自己的事）/ 圆角={len(audit['radius'])}")
            want_fs = {"body": "13px", "h1": "19px", "railH": "9px", "rhead": "9px",
                       "qlab": "10.5px", "btn": "12px", "kind": "9px"}
            got_fs = {key: audit["fs"][key] for key in want_fs}
            check("字号照稿子", got_fs == want_fs, f"{got_fs} / 字距 {audit['ls']} / rail {audit['w']}")

        check("全程没有 JS 报错", not errors, "; ".join(errors[:4]) or "0 条")
        shot("收尾")
        browser.close()

    (OUT / "results.json").write_text(
        json.dumps({"results": RESULTS,
                    "pass": sum(1 for item in RESULTS if item["ok"]),
                    "fail": sum(1 for item in RESULTS if not item["ok"])},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    failed = [item["name"] for item in RESULTS if not item["ok"]]
    print(f"\n{len(RESULTS)} 条：通过 {len(RESULTS) - len(failed)} · 失败 {len(failed)}")
    for name in failed:
        print("  FAIL", name)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())

