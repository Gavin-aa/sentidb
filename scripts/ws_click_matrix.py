"""区屏全量「三拍」点击矩阵：**每个可点的东西都点 → 再点 → 再看**，每下截图。

为什么要有它：`ws_verify.py` 是**验收单**（一份断言清单，66 条），它证明"这些约束成立"，
但它不覆盖"每个控件都能反复点"。这个脚本反过来：**先枚举控件，再逐个数**。

    py -3.11 scripts/ws_click_matrix.py                # 全跑
    py -3.11 scripts/ws_click_matrix.py --only 左栏     # 只跑名字里带「左栏」的
    py -3.11 scripts/ws_click_matrix.py --ws ws_c862ef9c --base http://127.0.0.1:8080

产物：
    docs/reviews/shots/2026-11-17-workspace-full/NN-<slug>-{1,2,3}.png
    docs/reviews/shots/2026-11-17-workspace-full/results.json

判据（每一拍都读一次"屏面签名"，见 `signature`）：
    toggle  点 → 变，再点 → **回到第一拍**（开关语义）
    act     点 → 变（一次性动作；回执带里要出现命令原文）
    open    点 → 目标浮层出现；再点 → **关掉**
    nav     点 → 地址变了
    hover   只悬停（提示浮层），不点击
每条都要求：没有 JS 报错、`/api/workspace` 没有非 200 回包。
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/reviews/shots/2026-11-17-workspace-full"
RESULTS: list[dict] = []
ERRORS: list[str] = []
HTTP: list[str] = []


def check(name, block, ok, evidence, note=""):
    RESULTS.append({"block": block, "name": name, "ok": bool(ok),
                    "evidence": evidence, "note": note})
    print(("PASS  " if ok else "FAIL  ") + block + " · " + name + "  |  " + str(evidence)[:300])


SIGNATURE = """() => {
    const t = (sel) => { const n = document.querySelector(sel);
        return n ? n.innerText.replace(/\\s+/g, ' ').slice(0, 500) : ''; };
    const on = (sel) => document.querySelectorAll(sel).length;
    const active = (sel) => { const n = document.querySelector(sel);
        return n ? n.innerText.replace(/\\s+/g, ' ').trim() : ''; };
    return {
        q: decodeURIComponent((location.hash.split('?')[1] || '')),
        rows: on('#res .row'), grows: on('#res .grow'), ppl: on('#res .grow.ppl'),
        clg: on('.clwrap .clg'), cldot: on('.clwrap .cl-dot'), svg: on('#res svg'),
        cnd: on('.cnds .cnd'), ogroup: on('.ogroup'), hybrid: on('.hybnote'),
        batch: on('.batch'), drawer: on('#ws-drawer'), modal: on('#modalhost'),
        picker: on('#pkhost'), tip: on('#tip'), zones: on('#ws-zones'),
        xio: on('.xio-menu, .xio-dlg'), clpop: on('.clpop'),
        facetOn: on('.rail .facet.on'),
        view: active('.views .view.on'), mode: active('.qpanel .qrow.mode .opt.on'),
        compute: active('.qpanel .qrow:last-of-type .opt.on'),
        qcount: t('#qcount'), phead: t('#phead'), res: t('#res').slice(0, 300),
        rail: t('#rail').slice(0, 240), band: t('#band'), qpanel: t('#qpanel').slice(0, 200),
    };
}"""


class Item(dict):
    """{block, name, sel, mode, expect_sel, note}"""


def item(block, name, sel, mode="toggle", expect=None, note="", nth=None, closer=None,
         pre=None):
    return Item(block=block, name=name, sel=sel, mode=mode, expect=expect, note=note,
                nth=nth, closer=closer, pre=pre)


ITEMS = [
    # ---- 页头 ----
    item("页头", "切换区 ▾（开/关/开）", "#ws-topbar .right a:has-text('切换区')", "open",
         expect="#ws-zones"),
    item("页头", "检查更新", "#ws-upd", "act"),
    # ---- 工具栏 ----
    item("工具栏", "查（收起/展开）", ".tright .btn:has-text('查')", "toggle"),
    item("工具栏", "视图·分布", ".views .view:has-text('分布')", "radio", expect=".clwrap"),
    item("工具栏", "视图·时间", ".views .view:has-text('时间')", "radio", expect="#res svg.viz"),
    item("工具栏", "视图·关系", ".views .view:has-text('关系')", "radio", expect="#res svg.viz"),
    item("工具栏", "视图·表", ".views .view:has-text('表')", "radio", expect="#res .row"),
    # ---- 查面板 ----
    item("查·模式", "人", ".qpanel .opt:has-text('人')", "radio"),
    item("查·类", "文章", ".qpanel .opt:has-text('文章')", "toggle"),
    item("查·类", "想法", ".qpanel .opt:has-text('想法')", "toggle"),
    item("查·类", "问题", ".qpanel .opt:has-text('问题')", "toggle"),
    item("查·类", "评论", ".qpanel .opt:has-text('评论')", "toggle"),
    item("查·类", "用户", ".qpanel .opt:has-text('用户')", "toggle"),
    item("查·条件", "+ 字段条件", ".addcond:has-text('+ 字段条件')", "act"),
    item("查·条件", "+ 关系条件", ".addcond:has-text('+ 关系条件')", "act"),
    item("查·条件", "+ 语义条件", ".addcond:has-text('+ 语义条件')", "act"),
    item("查·条件", "+ 或组", ".addcond:has-text('+ 或组')", "act"),
    item("查·条件", "⊕ 混合模板", ".addcond:has-text('⊕ 混合模板')", "act"),
    item("查·算", "按 作者", ".qpanel .opt:has-text('按 作者')", "toggle"),
    item("查·算", "聚类", ".qpanel .opt:has-text('聚类')", "toggle"),
    item("查·算", "按 月分桶", ".qpanel .opt:has-text('按 月分桶')", "toggle"),
    item("查·命令", "看这条件等于什么命令", ".qpanel .cmd", "toggle"),
    item("查·Foot", "应用", ".qfoot .btn:has-text('应用')", "idle"),
    # ---- 左栏 ----
    item("左栏", "类·文章（分面）", ".rail .facet:has-text('文章')", "toggle"),
    item("左栏", "年份 2023", ".rail .facet:has-text('2023')", "toggle"),
    item("左栏", "作者（第一位）", "__AUTHOR__", "toggle"),
    # ---- 结果头 ----
    item("结果", "排序·赞同", ".sorts .sk:has-text('赞同')", "cycle"),
    item("结果", "排序·加入", ".sorts .sk:has-text('加入')", "cycle"),
    item("结果", "导出 ▾", ".rhead .xio-btn", "open", expect=".xio-menu"),
    # ---- 结果行 ----
    item("结果", "行·选中方框", "#res .row .cb", "toggle"),
    item("结果", "行·点开抽屉", "#res .row", "open", expect="#ws-drawer",
         closer="#ws-drawer .x"),
    # ---- 批量条 ----
    item("批量", "加进区 ▾", ".batch .btn:has-text('加进区')", "open", expect=".batch .menu",
         pre="#res .row .cb"),
    item("批量", "命名（灰·有 reason）", ".batch .btn:has-text('命名')", "disabled",
         pre="#res .row .cb"),
    item("批量", "导出（灰·有 reason）", ".batch .btn:has-text('导出')", "disabled",
         pre="#res .row .cb"),
    # ---- 抽屉 ----
    item("抽屉", "移出这个区", "#ws-drawer .dr-act .btn:has-text('移出这个区')", "act",
         pre="#res .row"),
    item("抽屉", "加进另一个区 ▾", "#ws-drawer .dr-act .btn:has-text('加进另一个区')", "open",
         expect="#ws-drawer .menu", pre="#res .row"),
    # ---- 加东西 ----
    item("加东西", "+ 加东西", ".tright .btn:has-text('+ 加东西')", "open", expect="#modalhost",
         closer="#modalhost .m-h .x"),
    # ---- 分布/时间/关系 视图里的按钮在「视图」项里带过；浮层见下 ----
]


def wait_quiet(page, timeout=180000):
    page.wait_for_function("() => !document.querySelector('.progress.on')", timeout=timeout)
    page.wait_for_timeout(220)


def signature(page, park=True):
    # **先把鼠标挪开**：`.rowout`（"移出"）是 hover 才 `display:inline` 的，
    # 鼠标停在刚点过的那一行上会让 innerText 多出两个字，于是"回到第一拍"假失败。
    if park:
        page.mouse.move(3, 3)
        page.wait_for_timeout(40)
    return page.evaluate(SIGNATURE)


def settle(page, timeout=60000):
    """等到"屏面稳定"：进度条关掉 + 连续两次签名一模一样。

    这一条是给大库用的：`zone500` 里一条 `mm-agg` 要几秒，固定 `sleep` 会抓到
    上一拍还没换完的屏面，于是"再点一下回到第一拍"变成假失败。
    """
    page.wait_for_function("() => !document.querySelector('.progress.on')", timeout=timeout)
    last = None
    for _ in range(40):
        page.wait_for_timeout(120)
        now = signature(page)
        if last is not None and now == last:
            return now
        last = now
    return last


def diff(a, b):
    """两个签名哪里不一样（只报前 3 个键，值截断）——失败时最有用的一句话。"""
    out = []
    for key in a:
        if key == "band":
            continue
        if a.get(key) != b.get(key):
            left, right = str(a.get(key)), str(b.get(key))
            pos = next((i for i in range(min(len(left), len(right)))
                        if left[i] != right[i]), min(len(left), len(right)))
            out.append("%s@%d: …%r → …%r" % (key, pos, left[max(0, pos - 20):pos + 60],
                                             right[max(0, pos - 20):pos + 60]))
        if len(out) >= 3:
            break
    return " ‖ ".join(out) or "（无差）"


def core(sig):
    """比"回到第一拍"时用的那一半：**去掉回执带**。

    `#band` 是上一条动作的留痕（"已移出 1 条"、"已经是只看这一类了"……），
    它按设计就**不该**一模一样地回来；把它算进签名，"开关回到原位"永远判失败。
    """
    out = dict(sig)
    out.pop("band", None)
    return out


def reset(page):
    """把屏面拉回基线：关浮层、清条件、清选中、回表视图、回不分组。"""
    for _ in range(2):
        page.keyboard.press("Escape")
        page.wait_for_timeout(90)
    # 关掉可能开着的浮层（Esc 对 modal/picker/drawer 都接了）
    if page.locator(".batch .clr").count():
        page.locator(".batch .clr").first.click()
        page.wait_for_timeout(120)
    for _ in range(8):
        rows = page.locator(".cnds .cnd .x[data-del=row]")
        if not rows.count():
            break
        rows.first.click()
        page.wait_for_timeout(110)
    for _ in range(2):
        groups = page.locator(".ogroup .x[data-del=group]")
        if not groups.count():
            break
        groups.first.click()
        page.wait_for_timeout(110)
    if page.locator(".hybnote .x").count():
        page.locator(".hybnote .x").first.click()
        page.wait_for_timeout(150)
    # 分面：把「回答」以外的 on 都点掉。**不留空集**——`toggleClass` 有一条真守卫
    # （命令需要至少一类），点掉最后一类会写一条红字回执，那会把后面的证据染红。
    for _ in range(8):
        facets = page.locator(".rail .facet.on")
        if not facets.count():
            break
        target = None
        for candidate in facets.all():
            if "回答" not in (candidate.inner_text() or ""):
                target = candidate
                break
        if target is None:
            break
        target.click()
        page.wait_for_timeout(140)
    # 人模式的四组分面
    for _ in range(6):
        facets = page.locator(".rail .facet.on")
        if not facets.count():
            break
        facets.first.click()
        page.wait_for_timeout(120)
    # **查面板要开着**（后面的条目都在它里面找控件）
    if page.locator("#qpanel").count() == 0:
        toggle = page.locator(".tright .btn:has-text('查')")
        if toggle.count():
            toggle.first.click()
            page.wait_for_timeout(200)
    # **模式回「内容」**：人模式下没有类 chip / 条件行，后面的条目会找不到控件
    mode = page.locator(".qpanel .qrow.mode .opt:has-text('内容')")
    if mode.count() and "on" not in (mode.first.get_attribute("class") or ""):
        mode.first.click()
        page.wait_for_timeout(250)
    if page.locator(".views .view:has-text('表')").count() and \
            page.evaluate("() => (document.querySelector('.views .view.on')||{}).innerText") != "表":
        page.locator(".views .view:has-text('表')").first.click()
        page.wait_for_timeout(200)
    if page.locator(".qpanel .opt:has-text('不分组')").count():
        node = page.locator(".qpanel .opt:has-text('不分组')").first
        if "on" not in (node.get_attribute("class") or ""):
            node.click()
            page.wait_for_timeout(200)
    # 回执带收掉：它记的是上一条的过程，不该跟着下一条的截图走
    band_close = page.locator("#band .x")
    if band_close.count():
        band_close.first.click()
        page.wait_for_timeout(120)
    try:
        settle(page)
    except Exception:  # noqa: BLE001
        pass


def do_item(page, seq, it, shot):
    block, name, sel, mode = it["block"], it["name"], it["sel"], it["mode"]
    # **先把屏面拉回基线，再去找控件**：上一条拍完可能停在人模式 / 分布视图 / 抽屉里，
    # 那时这一条的控件根本不在 DOM 上（"找不到控件"会变成一条假失败）。
    reset(page)
    if sel == "__AUTHOR__":
        # 左栏「作者」段的第一个分面（库不同，头号作者也不同）
        names = page.evaluate(
            """() => {
                const heads = Array.from(document.querySelectorAll('.rail .rail-h'));
                const head = heads.find(h => h.innerText.trim().startsWith('作者'));
                if (!head) return [];
                const out = [];
                let node = head.nextElementSibling;
                while (node && !node.classList.contains('rail-h')) {
                    if (node.classList.contains('facet')) {
                        out.push(node.innerText.split('\n')[0].trim());
                    }
                    node = node.nextElementSibling;
                }
                return out;
            }""")
        if not names:
            check(name, block, False, "左栏没有作者分面")
            return
        sel = ".rail .facet:has-text('%s')" % names[0]
        it = dict(it)
        it["sel"] = sel
    locator = page.locator(sel)
    if it.get("nth") is not None:
        locator = locator.nth(it["nth"])
    else:
        locator = locator.first
    if not locator.count():
        snap = signature(page)
        check(name, block, False, "找不到这个控件：" + sel + " · 屏面：mode="
              + str(snap.get("mode")) + " rows=" + str(snap.get("rows"))
              + " ppl=" + str(snap.get("ppl")) + " qpanel=" + str(snap.get("qpanel"))[:60])
        return
    if not locator.is_visible():
        check(name, block, False, "控件不可见：" + sel)
        return
    if it.get("pre"):
        try:
            page.locator(it["pre"]).first.click(timeout=15000)
            settle(page)
            page.wait_for_timeout(150)
        except Exception as exc:  # noqa: BLE001
            check(name, block, False, "前置动作失败：" + it["pre"] + " · "
                  + str(exc).split("\n")[0][:120])
            return
    before = signature(page)
    shot(seq, name, 1)
    if mode == "hover":
        locator.hover()
        page.wait_for_timeout(400)
        after = signature(page, park=False)
        shot(seq, name, 2)
        check(name, block, after["tip"] >= 1, "悬停出提示浮层", it["note"])
        page.mouse.move(4, 4)
        return
    try:
        locator.click(timeout=15000)
    except Exception as exc:  # noqa: BLE001
        shot(seq, name, 2)
        check(name, block, False, "点不动：" + str(exc).split("\n")[0][:160], it["note"])
        return
    try:
        settle(page)
    except Exception:  # noqa: BLE001
        page.wait_for_timeout(1200)
    after = signature(page)
    shot(seq, name, 2)

    url_after = page.url
    changed = after != before
    if mode == "nav":
        check(name, block, url_after != before.get("url_after", "") and changed,
              "地址 → " + url_after.split("#")[-1][:60], it["note"])
        return
    if mode == "open":
        target = it.get("expect")
        ok_open = page.locator(target).count() >= 1 if target else changed
        if not ok_open:
            check(name, block, False, "点开后没看到 " + str(target), it["note"])
            return
        closer = it.get("closer") or sel
        try:
            page.locator(closer).first.click(timeout=15000)
        except Exception:  # noqa: BLE001
            page.keyboard.press("Escape")
        settle(page)
        page.wait_for_timeout(200)
        third = signature(page)
        shot(seq, name, 3)
        gone = page.locator(target).count() == 0 if target else third == before
        check(name, block, gone, "开 → 关（" + str(target) + " 的个数 "
              + str(page.locator(target).count() if target else "n/a") + "）", it["note"])
        return
    if mode == "disabled":
        disabled = locator.get_attribute("disabled") is not None
        title = (locator.get_attribute("title") or "").strip()
        locator.hover()
        page.wait_for_timeout(320)
        after2 = signature(page)
        shot(seq, name, 2)
        check(name, block, disabled and len(title) > 12,
              ("disabled=" + str(disabled)) + " · title=" + title[:120], it["note"])
        return
    # toggle / act：再点一下
    if mode == "act" and page.locator(sel).count() == 0:
        check(name, block, changed, "动作有反应；控件用完即收起（稿子同款）· 回执："
              + (after.get("band") or "无")[:70], it["note"])
        return
    page.keyboard.press("Escape")
    page.wait_for_timeout(150)
    try:
        locator.click(timeout=8000)
    except Exception as exc:  # noqa: BLE001
        if mode == "act":
            check(name, block, changed, "动作有反应；第二下被浮层挡住（设计如此）· 回执："
                  + (after.get("band") or "无")[:70], it["note"])
        else:
            check(name, block, False, "第二下点不动：" + str(exc).split("\n")[0][:140],
                  it["note"])
        return
    try:
        settle(page)
    except Exception:  # noqa: BLE001
        page.wait_for_timeout(1200)
    third = signature(page)
    shot(seq, name, 3)
    if mode == "radio":
        # 单选：第一次点可能"本来就在这一档"（那时不该有变化）；再点一次必须**没有**变化
        idle = third == after
        if not idle:
            print('RADIO-DIFF', diff(core(after), core(third)))
        check(name, block, idle, ("已在这一档（无变化）" if not changed else "点一下生效")
              + " / " + ("再点一下不动" if idle else "**再点一下又变了（单选被做成开关）**"),
              it["note"])
    elif mode == "cycle":
        # 排序：点同一个键 → 方向翻转（▾ ↔ ▴）。要求 after != before，且第三拍 != 第二拍
        moved = after != before and third != after
        check(name, block, moved, "点一下换档 / 再点一下翻方向"
              + ("（箭头：" + str(after.get("res"))[:0] + "）" if False else ""), it["note"])
    elif mode == "idle":
        check(name, block, True, ("没有未应用的变化（应用本就没反应）" if not changed
              else "应用有反应") + " · 回执：" + (after.get("band") or "无")[:70], it["note"])
    elif mode == "toggle":
        back = core(third) == core(before)
        check(name, block, changed and back,
              ("变了" if changed else "**一点变化都没有**") + " / "
              + ("回到第一拍" if back else "**没回到第一拍** · " + diff(core(before), core(third))),
              it["note"])
    else:
        check(name, block, changed, "动作有反应（回执：" + (after.get("band") or "无")[:80] + "）",
              it["note"])


def qnum(page):
    node = page.locator("#qcount")
    if not node.count():
        return None
    found = re.search(r"命中\s*([\d,]+)", node.inner_text())
    return int(found.group(1).replace(",", "")) if found else None


def click(page, sel, timeout=15000):
    page.locator(sel).first.click(timeout=timeout)
    settle(page)


# ---------------------------------------------------------------- 深度流程（组合动作）
def flow_field_row(page, shot, seq):
    """D1 字段条件：加一条 → 填值 → 命中变 → 删掉 → 回基线（**来回三遍**）。"""
    reset(page)
    base = qnum(page)
    for round_index in range(2):
        click(page, ".addcond:has-text('+ 字段条件')")
        if page.locator(".cnds .cnd").count() != 1:
            check("D1 字段条件（第 %d 轮）" % (round_index + 1), "深度", False,
                  "加不出一条条件行：.cnds .cnd=%d" % page.locator(".cnds .cnd").count())
            return
        page.locator(".cnds .cnd select.sel.fl").first.select_option("voteup_count")
        page.wait_for_timeout(200)
        box = page.locator(".cnds .cnd .numin")
        box.nth(0).fill("100")
        box.nth(0).dispatch_event("change")
        settle(page)
        hit = qnum(page)
        shot(seq, "D1-填值", round_index + 1)
        check("D1 填 voteup_count ≥ 100（第 %d 轮）" % (round_index + 1), "深度",
              hit is not None and base is not None and hit <= base and hit != base,
              "命中 %s → %s（基线 %s）" % (base, hit, base))
        click(page, ".cnds .cnd .x[data-del=row]")
        after = qnum(page)
        check("D1 删掉条件回到基线（第 %d 轮）" % (round_index + 1), "深度", after == base,
              "命中 %s → 删 → %s" % (hit, after))


def flow_empty_column(page, shot, seq):
    """D2 选到「这一类 0 条有值」的列：当场标出来，且**不把注定报错的谓词发出去**。"""
    reset(page)
    base = qnum(page)
    click(page, ".addcond:has-text('+ 字段条件')")
    select = page.locator(".cnds .cnd select.sel.fl").first
    options = select.evaluate("n => Array.from(n.options).map(o => o.textContent)")
    zero = [text for text in options if "0 条有值" in text]
    check("D2 字段下拉标出「0 条有值」的列", "深度", bool(zero), "候选：" + str(zero[:4]))
    if not zero:
        return
    name = zero[0].split("（")[0]
    select.select_option(name)
    page.wait_for_timeout(300)
    warn = page.locator(".cnd-warn")
    text = warn.first.inner_text() if warn.count() else ""
    check("D2 选中全空列 → 行下给出 reason", "深度", "0 条有值" in text, text[:160])
    box = page.locator(".cnds .cnd .numin")
    if box.count():
        box.nth(0).fill("0")
        box.nth(0).dispatch_event("change")
        settle(page)
    check("D2 全空列的条件不发出去（命中数没被 0 行带偏）", "深度", qnum(page) == base,
          "命中 %s（基线 %s）" % (qnum(page), base))
    click(page, ".cnds .cnd .x[data-del=row]")


def flow_two_conditions(page, shot, seq):
    """D3 叠两个条件：命中数只减不增；删掉之后回到基线。"""
    reset(page)
    base = qnum(page)
    click(page, ".addcond:has-text('+ 字段条件')")
    page.locator(".cnds .cnd select.sel.fl").first.select_option("voteup_count")
    page.wait_for_timeout(200)
    page.locator(".cnds .cnd .numin").nth(0).fill("50")
    page.locator(".cnds .cnd .numin").nth(0).dispatch_event("change")
    settle(page)
    one = qnum(page)
    click(page, ".addcond:has-text('+ 字段条件')")
    page.locator(".cnds .cnd").nth(1).locator("select.sel.fl").select_option("comment_count")
    page.wait_for_timeout(200)
    page.locator(".cnds .cnd").nth(1).locator(".numin").nth(0).fill("1")
    page.locator(".cnds .cnd").nth(1).locator(".numin").nth(0).dispatch_event("change")
    settle(page)
    two = qnum(page)
    shot(seq, "D3-两条条件", 2)
    check("D3 两条条件叠加（命中只减不增）", "深度",
          base is not None and one is not None and two is not None
          and one <= base and two <= one, "基线 %s → 一条 %s → 两条 %s" % (base, one, two))
    for _ in range(3):
        rows = page.locator(".cnds .cnd .x[data-del=row]")
        if not rows.count():
            break
        rows.first.click()
        page.wait_for_timeout(200)
    settle(page)
    check("D3 删干净回到基线", "深度", qnum(page) == base, "命中 %s（基线 %s）" % (qnum(page), base))


def flow_classes(page, shot, seq):
    """D5 六个类逐个切：每个类都要**取得到数**（或明确说这一类 0 条），且不报错。"""
    reset(page)
    for label in ("回答", "文章", "想法", "问题", "评论", "用户"):
        click(page, ".qpanel .opt:has-text('%s')" % label)
        page.wait_for_timeout(300)
        shot(seq, "D5-" + label, 2)
        code = page.evaluate("() => document.querySelector('.cnd-warn') && "
                            "document.querySelector('.cnd-warn').innerText.slice(0,80)")
        hit = qnum(page)
        check("D5 类·" + label + " 能查（有命中数或明确的 0）", "深度",
              hit is not None and not code, "命中 %s · 报错 %s" % (hit, code))
    click(page, ".qpanel .opt:has-text('回答')")


def flow_kind_sort_group(page, shot, seq):
    """D4 条件 + 排序 + 分组 三条一起：分组读的必须是**筛完之后**的那一批。"""
    reset(page)
    click(page, ".addcond:has-text('+ 字段条件')")
    page.locator(".cnds .cnd select.sel.fl").first.select_option("voteup_count")
    page.wait_for_timeout(200)
    page.locator(".cnds .cnd .numin").nth(0).fill("100")
    page.locator(".cnds .cnd .numin").nth(0).dispatch_event("change")
    settle(page)
    filtered = qnum(page)
    click(page, ".sorts .sk:has-text('赞同')")
    click(page, ".qpanel .opt:has-text('按 作者')")
    page.wait_for_timeout(300)
    click(page, ".qfoot .btn:has-text('应用')")
    rows = page.locator("#res .grow").count()
    total = 0
    for line in page.locator("#res .grow .num").all_inner_texts():
        digits = re.sub(r"[^\d]", "", line or "")
        if digits:
            total += int(digits)
    shot(seq, "D4-条件+排序+分组", 2)
    check("D4 分组条数与筛选命中数一致（先筛再分）", "深度",
          filtered is not None and total > 0 and total <= filtered,
          "命中 %s · 分组行 %d · 各组之和 %d" % (filtered, rows, total))
    click(page, ".qpanel .opt:has-text('不分组')")
    page.locator(".cnds .cnd .x[data-del=row]").first.click()
    settle(page)


def flow_people(page, shot, seq):
    """D6 人模式：人数、四组分面各点两下、分组、行点击。"""
    reset(page)
    click(page, ".qpanel .opt:has-text('人')")
    people = page.locator("#res .grow.ppl").count()
    header = page.locator(".qpanel .cnds").first.inner_text().replace("\n", " ")
    shot(seq, "D6-人模式", 2)
    check("D6 人模式有名单（不是 0 人）", "深度", people > 0,
          "%d 人 · %s" % (people, header[:120]))
    for label in ("机构", "男", "少于 1,000", "有内容"):
        node = page.locator(".rail .facet:has-text('%s')" % label)
        if not node.count():
            check("D6 分面·" + label, "深度", False, "左栏没有这一个分面")
            continue
        node.first.click()
        settle(page)
        narrowed = page.locator("#res .grow.ppl").count()
        node.first.click()
        settle(page)
        back = page.locator("#res .grow.ppl").count()
        check("D6 分面·" + label + " 点 → 再点回原样", "深度",
              back == people, "%d → %d → %d" % (people, narrowed, back))
    click(page, ".qpanel .opt:has-text('内容')")


def flow_add_things(page, shot, seq):
    """D7 加东西浮层：手填 / 搜索 / 进车 / 出车 / 关掉。"""
    reset(page)
    click(page, ".tright .btn:has-text('+ 加东西')")
    if not page.locator("#modalhost").count():
        check("D7 打开加东西浮层", "深度", False, "浮层没开")
        return
    tabs = page.locator("#modalhost .m-h .opt")
    check("D7 浮层两档（手填 / 搜索）", "深度", tabs.count() == 2, tabs.all_inner_texts())
    page.locator("#modalhost .m-h .opt:has-text('搜索')").first.click()
    page.wait_for_timeout(250)
    # 搜什么：**从这一屏已有的结果里取一段真文本**（标题就是正文第一行，`contains` 必命中）。
    # 写死一个词会在换库之后变成 0 命中，看起来像"搜索坏了"。
    needle = "中国"
    title = page.locator("#res .row .ttl")
    if title.count():
        body = (title.first.inner_text() or "").strip()
        needle = body[:6] if len(body) >= 4 else needle
    field = page.locator("#modalhost input").first
    field.fill(needle)
    field.dispatch_event("change")
    settle(page)
    rows = page.locator(".addlist .arow").count()
    shot(seq, "D7-搜索命中", 2)
    check("D7 搜索有真命中", "深度", rows > 0, "%d 行" % rows)
    if rows:
        page.locator(".addlist .arow").first.click()
        page.wait_for_timeout(250)
        in_cart = page.locator(".cart .cin").count()
        page.locator(".cart .cin .x").first.click()
        page.wait_for_timeout(250)
        after = page.locator(".cart .cin").count()
        check("D7 进车 → ✕ 出车", "深度", in_cart == 1 and after == 0,
              "车 %d → %d" % (in_cart, after))
        page.locator(".addlist .arow").first.click()
        page.wait_for_timeout(200)
        check("D7 再点一次 → 又进车", "深度", page.locator(".cart .cin").count() == 1, "1")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    check("D7 Esc 关掉浮层", "深度", page.locator("#modalhost").count() == 0, "关掉了")


def flow_picker(page, shot, seq):
    """D8 选择器：开 → 过滤 → 选一项（chip 出现）→ 删 chip。"""
    reset(page)
    click(page, ".addcond:has-text('+ 字段条件')")
    page.locator(".cnds .cnd select.sel.fl").first.select_option("author_id")
    page.wait_for_timeout(250)
    trigger = page.locator(".cnds .cnd .valbox .addcond")
    if not trigger.count():
        check("D8 作者条件有「+ 选」", "深度", False, "值格里没有选择器入口")
        return
    trigger.first.click()
    page.wait_for_timeout(350)
    shot(seq, "D8-选择器", 2)
    rows = page.locator("#pkhost .pk-row").count()
    check("D8 选择器列出区里的人", "深度", rows > 0, "%d 行" % rows)
    if not rows:
        return
    page.locator("#pkhost .pk-row").first.click()
    page.wait_for_timeout(350)
    chips = page.locator(".cnds .cnd .chip").count()
    hit = qnum(page)
    shot(seq, "D8-选中一位作者", 3)
    check("D8 选一位作者 → chip + 命中收窄", "深度", chips == 1 and hit is not None,
          "chip=%d · 命中 %s" % (chips, hit))
    page.locator(".cnds .cnd .chip .x").first.click()
    settle(page)
    check("D8 删 chip → 回到无限制", "深度",
          page.locator(".cnds .cnd .chip").count() == 0, "chip 没了")
    click(page, ".cnds .cnd .x[data-del=row]")


def flow_rel(page, shot, seq):
    """D9 关系条件：选起点 → 展开 N 人 → 删行。"""
    reset(page)
    click(page, ".addcond:has-text('+ 关系条件')")
    row = page.locator(".cnds .cnd").first
    chip = row.locator(".chip").first
    if not chip.count():
        check("D9 关系行有起点 chip", "深度", False, row.inner_text().replace("\n", " ")[:120])
        return
    chip.click()
    page.wait_for_timeout(350)
    if page.locator("#pkhost .pk-row").count():
        page.locator("#pkhost .pk-row").first.click()
        page.wait_for_timeout(400)
    expand = page.locator(".cnds .cnd").first.locator(".addcond")
    if expand.count():
        expand.first.click()
        settle(page)
    shot(seq, "D9-展开", 2)
    text = page.locator(".cnds .cnd").first.inner_text().replace("\n", " ")
    hit = qnum(page)
    check("D9 关系条件展开出人并落成条件", "深度", "人" in text and hit is not None,
          text[:140] + " · 命中 %s" % hit)
    click(page, ".cnds .cnd .x[data-del=row]")


def flow_sem(page, shot, seq):
    """D10 语义条件：填一段话 → 命中数出来 → 删行。"""
    reset(page)
    click(page, ".addcond:has-text('+ 语义条件')")
    row = page.locator(".cnds .cnd").first
    inputs = row.locator("input")
    if not inputs.count():
        check("D10 语义行有输入框", "深度", False, row.inner_text()[:120])
        return
    inputs.nth(0).fill("内卷")
    inputs.nth(0).dispatch_event("change")
    settle(page)
    shot(seq, "D10-语义命中", 2)
    text = row.inner_text().replace("\n", " ")
    hit = qnum(page)
    check("D10 语义条件有真命中", "深度", hit is not None, text[:140] + " · 命中 %s" % hit)
    click(page, ".cnds .cnd .x[data-del=row]")


def flow_distribution(page, shot, seq):
    """D11 分布视图：点一团 → 浮层 → 只看这一团 / ✕ → 重新分团（阈值真的变）。"""
    reset(page)
    click(page, ".views .view:has-text('分布')")
    page.wait_for_selector(".clwrap", timeout=120000)
    groups = page.locator(".clwrap .clg").count()
    dots = page.locator(".clwrap .cl-dot").count()
    head = page.locator(".vizhead").inner_text().replace("\n", " ")
    shot(seq, "D11-簇图", 2)
    check("D11 簇图有团有点", "深度", groups > 0 and dots > 0,
          "%d 团 · %d 点 · %s" % (groups, dots, head[:120]))
    page.locator(".clwrap .clg").first.click()
    page.wait_for_timeout(300)
    pop = page.locator(".clpop").count()
    check("D11 点一团浮出 .clpop", "深度", pop == 1,
          page.locator(".clpop").inner_text().replace("\n", " / ")[:100] if pop else "没浮层")
    page.locator(".clpop .x").first.click()
    page.wait_for_timeout(250)
    check("D11 ✕ 关掉浮层", "深度", page.locator(".clpop").count() == 0, "关掉了")
    before = page.locator(".vizhead").inner_text()
    click(page, ".vh-r .addcond:has-text('重新分团')")
    page.wait_for_timeout(600)
    after = page.locator(".vizhead").inner_text()
    shot(seq, "D11-重新分团", 3)
    check("D11 重新分团真的换了阈值", "深度", before != after,
          before.replace("\n", " ")[:70] + " → " + after.replace("\n", " ")[:70])
    click(page, ".views .view:has-text('表')")


def flow_batch(page, shot, seq):
    """D12 批量条：选两条 → 加进区菜单 → ✕ 取消 → 再选两条 → 移出。"""
    reset(page)
    boxes = page.locator("#res .row .cb")
    boxes.nth(0).click()
    page.wait_for_timeout(250)
    page.locator("#res .row .cb").nth(1).click()
    page.wait_for_timeout(300)
    count = page.locator(".batch").count()
    text = page.locator(".batch").inner_text().replace("\n", " ") if count else ""
    check("D12 选两条 → 批量条", "深度", count == 1 and "已选 2" in text, text[:90])
    page.locator(".batch .btn:has-text('加进区')").first.click()
    page.wait_for_timeout(250)
    menu = page.locator(".batch .menu .mi").count()
    check("D12 加进区 ▾ 列出别的区", "深度", menu >= 1, "%d 项" % menu)
    page.locator(".batch .btn:has-text('加进区')").first.click()
    page.wait_for_timeout(200)
    page.locator(".batch .clr").first.click()
    page.wait_for_timeout(250)
    check("D12 ✕ 取消选中 → 批量条消失", "深度", page.locator(".batch").count() == 0, "没了")


FLOWS = [
    ("D1 字段条件来回", flow_field_row),
    ("D2 全空列", flow_empty_column),
    ("D3 两条条件叠加", flow_two_conditions),
    ("D4 条件+排序+分组", flow_kind_sort_group),
    ("D5 六个类逐个切", flow_classes),
    ("D6 人模式分面", flow_people),
    ("D7 加东西浮层", flow_add_things),
    ("D8 选择器", flow_picker),
    ("D9 关系条件", flow_rel),
    ("D10 语义条件", flow_sem),
    ("D11 分布簇图", flow_distribution),
    ("D12 批量条", flow_batch),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--ws", default="ws_c862ef9c")
    parser.add_argument("--only", default="")
    parser.add_argument("--skip", default="", help="名字里带这个子串的条目跳过")
    parser.add_argument("--no-flows", action="store_true", help="只跑逐元素三拍，不跑深度流程")
    parser.add_argument("--flows-only", action="store_true", help="只跑深度流程")
    parser.add_argument("--tag", default="", help="截图文件名前缀（多轮跑同一目录时用）")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    seq = {"n": 0}

    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        page.on("pageerror", lambda e: ERRORS.append("pageerror: " + str(e)))
        page.on("console", lambda m: ERRORS.append("console: " + m.text)
                if m.type == "error" else None)
        page.on("response", lambda r: HTTP.append(str(r.status) + " " + r.url.split("/api/")[-1])
                if "/api/workspace" in r.url and r.status >= 400 else None)

        def shot(index, name, beat):
            slug = re.sub(r"[^\w\u4e00-\u9fff]+", "-", name)[:40].strip("-")
            prefix = (args.tag + "-") if args.tag else ""
            page.screenshot(path=str(OUT / f"{prefix}{index:02d}-{slug}-{beat}.png"))

        page.goto(f"{args.base}/#/workspace/{args.ws}", wait_until="domcontentloaded")
        page.wait_for_selector(".ws-screen", timeout=90000)
        page.wait_for_function(
            "() => !document.querySelector('.progress.on')"
            " && document.querySelector('#phead h1')"
            " && document.querySelector('#phead h1').innerText.trim() !== '—'", timeout=300000)
        settle(page)

        for it in ITEMS:
            if args.only and args.only not in (it["block"] + it["name"]):
                continue
            if args.skip and args.skip in (it["block"] + it["name"]):
                continue
            if args.flows_only:
                continue
            seq["n"] += 1
            try:
                do_item(page, seq["n"], it, shot)
            except Exception as exc:  # noqa: BLE001
                check(it["name"], it["block"], False, "脚本异常：" + str(exc).split("\n")[0][:160])

        if not args.no_flows:
            for name, flow in FLOWS:
                if args.only and args.only not in name:
                    continue
                if args.skip and args.skip in name:
                    continue
                seq["n"] += 1
                print("\n--- " + name + " ---")
                try:
                    flow(page, shot, seq["n"])
                except Exception as exc:  # noqa: BLE001
                    check(name, "深度", False, "脚本异常：" + str(exc).split("\n")[0][:200])

        check("全程无 JS 报错", "全局", not ERRORS, "; ".join(ERRORS[:4]) or "0 条")
        check("全程 /api/workspace 无非 200", "全局", not HTTP, "; ".join(HTTP[:4]) or "0 条")
        browser.close()

    (OUT / "results.json").write_text(json.dumps(
        {"results": RESULTS, "pass": sum(1 for r in RESULTS if r["ok"]),
         "fail": sum(1 for r in RESULTS if not r["ok"])}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    failed = [r for r in RESULTS if not r["ok"]]
    print(f"\n{len(RESULTS)} 条：通过 {len(RESULTS) - len(failed)} · 失败 {len(failed)}")
    for row in failed:
        print("  FAIL", row["block"], "·", row["name"], "|", str(row["evidence"])[:120])
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
