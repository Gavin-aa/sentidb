/* reader 屏：**内容抽屉 + 人的完整页 + 问题的完整页**（D-04 的两级深度）。
 *
 * - 容器（人 / 问题）→ 完整页 `#/person/<id>` / `#/question/<id>`
 * - 末梢（回答 / 文章 / 想法 / 评论）→ 抽屉 `#/content/<kind>/<id>`，340px 覆盖层
 *
 * 抽屉只读、一次一个、唯一出口是「变成完整页」（且只有容器有这一颗）；
 * Esc / 关闭 = `history.back()`；页面重绘会跳过「刚关掉抽屉回到的那一页」，
 * 因而列表位置不变。所有数字都取自 `/api/*` 载荷（views.py 已经按命令拼好）。
 *
 * 接口见 `screens/README.md`；不碰 app.js / app.css / index.html。
 */
(function () {
  "use strict";

  var LEAF_LABEL = {
    answer: "回答",
    article: "文章",
    pin: "想法",
    comment: "评论",
    question: "问题",
    user: "用户",
  };
  var KIND_CLASS = { answer: "a", article: "b", pin: "c", comment: "d", question: "d", user: "a" };

  /* 上一张完整页：回到同一张、且节点还在 #app 里 ⇒ 不重绘（抽屉关掉后位置不变）。 */
  var lastPageKey = null;
  var lastPageNode = null;
  var lastPerson = null;
  var lastQuestion = null;
  var personTab = 0;
  var questionTab = 0;
  /*: 抽屉里「移出这个区」的**上膛态**（2-07）。非空 = 已经点过第一下、还没确认。
     任何一次"改主意"（Esc / 点到别处 / 关抽屉）都必须把它清掉——上膛留着，
     下一次误点就是真删（今天那条被删掉的成员就是这么走的）。 */
  var drawerArm = null;

  /* **Esc = 撤销上膛，不关抽屉**。没有上膛时 Esc 就是「关抽屉」，而且和 ✕ 走
     **同一条出口**（`closeDrawer`）：以前它落到 app.js 的 `history.back()`，
     深链 / 重载之后会把整个应用退掉（hash 变空、body 0 字）。 */
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" && event.keyCode !== 27) return;
    if (drawerArm) {
      event.stopPropagation();
      event.preventDefault();
      drawerArm.disarm();
      return;
    }
    if (document.getElementById("drawer")) {
      event.stopPropagation();
      event.preventDefault();
      closeDrawer();
    }
  }, true);

  /* 点「上膛按钮」以外的地方也撤销（这一拍不算确认）。 */
  document.addEventListener("click", function (event) {
    if (!drawerArm) return;
    if (event.target && event.target.closest
        && event.target.closest("#drawer-remove")) return;
    if (Date.now() - drawerArm.at < 60) return;   /* 同一次点击里刚上膛 */
    drawerArm.disarm();
  }, true);

  function ctx() {
    return window.SCREEN_CTX || {};
  }

  /* 当前是哪个区：抽屉/页的地址上带 `?ws=<id>` 才知道。
     没有它就**不猜**——「移出这个区」「全部投影进来」都需要一个落点，
     猜错区的代价是一次真的写坏。 */
  function currentWorkspace() {
    var hash = String(window.location.hash || "");
    var mark = hash.indexOf("?");
    if (mark === -1) return null;
    var match = /(?:^|&)ws=([^&]+)/.exec(hash.slice(mark + 1));
    return match ? decodeURIComponent(match[1]) : null;
  }

  /* ── 「有没有站内上一屏」**不靠 `history.length` 猜** ─────────────────────
   * `history.length` 只说明这个标签页进过几条历史，不说明**站内**有没有上一屏：
   * 深链直接打开 / 重载之后，前面那条可能是浏览器自己的空白页或站外页面，
   * `history.back()` 会把整个应用退掉（实测 hash 变空、body 0 字，且退过去之后
   * 本页 JS 已经没了，补不回来）。
   *
   * 所以问 app.js：它在每次真正换了路由时把上一条 hash 记进
   * `SCREEN_CTX.previousRoute`。重载 / 深链 ⇒ 它还是 undefined ⇒ 走「确定的落点」。
   *
   * **不在 reader.js 里再挂 `window.addEventListener("hashchange")`**：
   * `tests/js/dom_stub.js` 的 window 监听器是**单槽**的，后挂的会把 app.js 的
   * `route` 顶掉（实测把 `#/` 门口渲染成空页）。
   */
  function inAppPrevious() {
    var previous = ctx().previousRoute;
    return typeof previous === "string" && previous.indexOf("#/") === 0;
  }

  /* 关抽屉节点（立刻、同步）——不等路由或浏览器替我们关。 */
  function closeDrawerNode() {
    drawerArm = null;
    var node = document.getElementById("drawer");
    if (node && node.parentNode) node.parentNode.removeChild(node);
  }

  /* **统一的退出口**：有站内上一屏 ⇒ `back()`；没有 ⇒ `replaceState` 到一个
     确定的落点（不新增历史），并当场关掉抽屉 / 重画那一屏。 */
  function goBack(landing) {
    /* 任何一次退出都先撤掉「上膛」（不然它会活到下一张抽屉上，Esc 就变成了
       "撤销一个已经不在页面上的按钮"）。 */
    drawerArm = null;
    if (inAppPrevious()) {
      window.history.back();
      return;
    }
    var target = landing || "#/mainlib";
    closeDrawerNode();
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, "", target);
      try {
        /* `replaceState` 不发 `hashchange` ⇒ 手动叫醒路由（app.js 的 `route`）。 */
        window.dispatchEvent(new HashChangeEvent("hashchange"));
      } catch (error) {
        window.location.hash = target;
      }
      return;
    }
    /* 老浏览器没有 replaceState：至少落在一个真屏上（这一下会多一条历史）。 */
    window.location.hash = target;
  }

  function el(tag, attrs, text) {
    return ctx().el(tag, attrs, text);
  }

  function fmt(value) {
    var formatter = ctx().fmt;
    return formatter ? formatter(value) : (value === null || value === undefined ? "—" : String(value));
  }

  /* `∅` 是命令面的哨兵："这一类没有这一列"（与"这一格是空的" `—` 分开）。
     页面不把它当成一个值画出来。 */
  var MISSING = "∅";

  function has(value) {
    return value !== null && value !== undefined && value !== "" && value !== MISSING;
  }

  function pad(value) {
    return value < 10 ? "0" + value : String(value);
  }

  /** 时间：`YYYYMMDD`（命令里的内容时间）/ epoch 秒 / 原样字符串。拿不到就是 `—`。 */
  function dateText(value) {
    if (!has(value)) return "—";
    var raw = String(value);
    if (/^\d{8}$/.test(raw)) {
      return raw.slice(0, 4) + "-" + raw.slice(4, 6) + "-" + raw.slice(6, 8);
    }
    if (/^\d{10}$/.test(raw)) {
      var moment = new Date(Number(raw) * 1000);
      if (!isNaN(moment.getTime())) {
        return moment.getFullYear() + "-" + pad(moment.getMonth() + 1) + "-" + pad(moment.getDate());
      }
    }
    return raw;
  }

  function firstLine(text) {
    if (!has(text)) return "—";
    return String(text).split(/\r?\n/)[0];
  }

  function kindLabel(kind) {
    return LEAF_LABEL[kind] || String(kind || "内容");
  }

  function kindTag(kind) {
    return el("span", { class: "kind " + (KIND_CLASS[kind] || "") }, kindLabel(kind));
  }

  function headlineOf(row, kind) {
    if (!row) return kindLabel(kind) + " #—";
    if (has(row.title)) return String(row.title);
    if (has(row.name)) return String(row.name);
    if (has(row.url_token)) return String(row.url_token);
    if (has(row.body_text)) return firstLine(row.body_text);
    return kindLabel(kind) + " #" + fmt(row.src_id);
  }

  function authorOf(row) {
    if (!row) return "—";
    if (has(row.author_id)) return String(row.author_id);
    if (has(row.url_token)) return String(row.url_token);
    if (has(row.name)) return String(row.name);
    return "—";
  }

  /* ------------------------------------------------------------------ 公共零件 */

  function dateRow(k, v, annotation) {
    var key = el("span", { class: "k" }, k);
    var value = el("span", { class: "v" });
    value.append(el("b", {}, fmt(v)));
    if (annotation) value.append(el("span", { class: "ann" }, annotation));
    return [key, value];
  }

  function kvGrid(pairs, extraClass) {
    var box = el("div", { class: "kv" + (extraClass ? " " + extraClass : "") });
    for (var index = 0; index < pairs.length; index += 1) {
      box.append(pairs[index][0]);
      box.append(pairs[index][1]);
    }
    return box;
  }

  /** 载荷里还有、但上面已经点名显示过的列，一律按原列名补在后面（不丢列）。 */
  function remainingPairs(row, shown) {
    var out = [];
    Object.keys(row || {}).forEach(function (key) {
      if (key === "kind" || key === "src_id" || shown.indexOf(key) !== -1) return;
      if (!has(row[key])) return;
      // **原始 HTML 不铺出来。** `body_html` 是一整段 `<p data-pid=…>`，
      // 当普通文本渲染就是满屏尖括号（用户实测看到的就是这个）。
      // 它不是给人读的：正文本体由上面那个「正文」小节渲染，
      // 这里只报"有多少字符"，并说清为什么不显示。
      if (/_html$/i.test(key) || /^html_/.test(key)) {
        var raw = String(row[key]);
        out.push([
          el("span", { class: "k" }, key),
          el("span", { class: "v dim", title: "原始 HTML，不是给读的；正文见上面的「正文」" },
             "（原始 HTML，" + raw.length + " 字符，不显示）"),
        ]);
        return;
      }
      var value = /_at$/.test(key) ? dateText(row[key]) : fmt(row[key]);
      out.push([el("span", { class: "k" }, key), el("span", { class: "v" }, value)]);
    });
    return out;
  }

  /** 「做不到 + 为什么」：原因只取载荷里的 `reason`，前端不自己编。 */
  /* 载荷里的理由用了 `**强调**` 的写法；直接 `textContent` 出来会把星号画在屏幕上
     （实测抽屉里那一句是「D-04：**抽屉只读**…」）。这里只去掉成对的 `**`，
     不解释、不改写任何一条理由的内容。 */
  function plainReason(text) {
    return String(text === null || text === undefined ? "" : text)
      .replace(/\*\*([^*]+)\*\*/g, "$1");
  }

  /* 2-05：抽屉里的「在抽屉里改东西」**没有落点**（D-04：末梢只读、没有完整页）。
     载荷原句写的是「要改请用左侧工作台」——那是假的：区屏/总库都没有编辑内容的
     入口。这里按 D-04 与命令面的真实能力把「没有去处」说清，按钮本身仍是 disabled：
       · 末梢没有完整页（`data.full_page === null`）；
       · 命令面也没有「改」——`mm-corpus-update` 只是再抓一次、追加一个**新版本**
         （`mm-corpus-update --help`：「本命令只追加一个新版本」）。 */
  function writeReason(data) {
    var leaf = !data || data.full_page === null;
    return "D-04：抽屉只读，不改内容本身。"
      + (leaf ? "这一条是末梢，没有完整页；" : "要改先「变成完整页」；")
      + "界面没有编辑内容的地方——命令面也没有「改」："
      + "`mm-corpus-update <kind> <src_id>` 只是再抓一次、追加一个新版本（旧版本还在）。";
  }

  function noticeReason(entry, data) {
    if (entry && entry.key === "write") return writeReason(data);
    /* 3-14 / 3-02：`question_in_set` 与 `followers` 两条**已经从载荷里消失**
       （后端补上了：集合查询是真能跑的，「他参与的问题」改成一条 `in [...]`；
       入边由 `mm-graph --direction in` 取）。这里不再留分支：留一条就多一处
       "灰按钮配一句过期理由"的土壤。 */
    return plainReason(entry && entry.reason);
  }

  function disabledNotice(entry, data) {
    if (typeof ctx().disabledNotice === "function") return ctx().disabledNotice(entry);
    var reason = noticeReason(entry, data);
    var box = el("div", { class: "disabled-note", title: reason });
    var button = el("button", {
      class: "btn ghost",
      type: "button",
      disabled: true,
      title: reason,
    }, entry.label);
    box.append(button);
    box.append(el("span", { class: "dn-reason" }, reason));
    return box;
  }

  function disabledBlock(entries, title, data) {
    var box = el("div", { class: "reader-disabled" });
    box.append(el("div", { class: "rd-h" }, title || "这一页做不了的"));
    for (var index = 0; index < entries.length; index += 1) {
      box.append(disabledNotice(entries[index], data));
    }
    return box;
  }

  function backBar() {
    var bar = el("div", { class: "back", role: "button", tabindex: "0",
      title: "返回上一屏（没有上一屏就回总库）" });
    bar.append(el("span", { class: "ar" }, "←"), el("span", {}, "返回"));
    function go() {
      /* 3-13 / 4-12：`history.back()` 在深链/重载下没有上一条 ⇒ 白屏。
         走统一退出口，没有站内上一屏就落到一个确定的落点。 */
      goBack("#/mainlib");
    }
    bar.addEventListener("click", go);
    bar.addEventListener("keydown", function (event) {
      if (event.key === "Enter" || event.key === " ") go();
    });
    return bar;
  }

  function tabsBar(labels, active, onPick) {
    var bar = el("div", { class: "tabs", role: "tablist" });
    labels.forEach(function (label, index) {
      var tab = el("div", {
        class: "tab" + (index === active ? " on" : ""),
        role: "tab",
        tabindex: "0",
        "aria-selected": index === active ? "true" : "false",
      }, label);
      tab.addEventListener("click", function () {
        onPick(index);
      });
      tab.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") onPick(index);
      });
      bar.append(tab);
    });
    return bar;
  }

  function emptyBlock(line1, line2) {
    var box = el("div", { class: "empty" });
    box.append(el("p", { class: "l1" }, line1));
    if (line2) box.append(el("p", { class: "l2" }, line2));
    return box;
  }

  /* ------------------------------------------------------------------ 时间柱图（96 格） */

  /* 稿子 `22` L727-761：`.plot` 是 `repeat(96,1fr)`，一格一根 5px 柱；柱由 `i` 叠成，
     `i.lib` 浅色（库里）、`i.zone` 深色（区里）。高度是**像素**，150px 是满格。 */
  function vizBlock(viz, caption) {
    var box = el("div", { class: "viz" });
    var head = el("div", { class: "vizhead" });
    var cap = el("div", { class: "vizcap" });
    (caption || []).forEach(function (piece, index) {
      if (index) cap.append(el("span", {}, " · "));
      if (piece.bold && has(piece.bold)) {
        cap.append(el("b", {}, String(piece.bold)));
        if (piece.text) cap.append(el("span", {}, " " + piece.text));
      } else {
        cap.append(el("span", {}, piece.text || ""));
      }
    });
    head.append(cap);

    var legend = el("div", { class: "legend" });
    (viz.series || []).forEach(function (item) {
      var span = el("span", {});
      span.append(el("i", { class: item.cls }));
      span.append(el("span", {}, item.label));
      legend.append(span);
    });
    if ((viz.series || []).length) head.append(legend);
    box.append(head);

    var plot = el("div", { class: "plot" });
    var tallest = viz.max || 0;
    (viz.buckets || []).forEach(function (bucket) {
      var col = el("div", { class: "bcol", title: bucket.month + "：" + bucket.count + " 条" });
      if (bucket.count > 0) {
        var bar = el("div", { class: "bar" });
        var height = tallest ? Math.max(2, Math.round(bucket.count / tallest * 150)) : 2;
        var fill = el("i", { class: "lib" });
        fill.style.height = height + "px";
        bar.append(fill);
        col.append(bar);
      }
      plot.append(col);
    });
    box.append(plot);

    var axis = el("div", { class: "axis" });
    var start = viz.start_year || 2019;
    for (var index = 0; index < (viz.years || 8); index += 1) {
      axis.append(el("span", {}, String(start + index)));
    }
    box.append(axis);
    return box;
  }

  /* ------------------------------------------------------------------ 导入 / 导出 · XIO */

  /* 稿子 \ L196 原话：**一处定义，四处同一套**。这一屏不再自己画菜单/浮层：
     共用件在 \static/screens/xio.js\（\window.XIO\，事实标准 = 总库那一套）。
     这里只负责把**本屏载荷里的真数字/真命令**填进 \opts\：
       what     导的是什么（人页 = 他写的 / 问题页 = 这个问题的回答 / 抽屉 = 这一条）
       n        几条（载荷里的真条数）
       total    命中多少（只有可算总数的面才给）
       commit   钉在哪个提交（载荷里没有提交号就不给——不编一个）
       command  一行能复现这次导出的命令 */
  function commitOf(data) {
    if (!has(data.observed_version) && !has(data.observed_at)) return "";
    var parts = [];
    if (has(data.observed_version)) parts.push('第 ' + fmt(data.observed_version) + ' 次提交');
    if (has(data.observed_at)) parts.push('（' + String(data.observed_at).slice(0, 10) + '）');
    return parts.join('');
  }

  function xioMount(options) {
    var opts = options || {};
    return window.XIO.exportSpan({
      what: opts.what || '结果',
      n: opts.n || '',
      total: opts.total || '',
      commit: opts.commit || '',
      spec: opts.spec || null,
      command: opts.command || opts.cmd || '',
    });
  }

  /* ------------------------------------------------------------------ 内容抽屉 */

  function drawerField(row, shown) {
    var keys = Object.keys(row || {});
    var out = [];
    for (var index = 0; index < keys.length; index += 1) {
      var key = keys[index];
      if (key === "kind" || key === "src_id" || shown.indexOf(key) !== -1) continue;
      if (!has(row[key])) continue;
      // **原始 HTML 不铺出来**（`remainingPairs` 里同一条规矩，两处都要有：
      // 抽屉走这个函数，人页/问题页走 `remainingPairs`）。
      // `body_html` 是一整段 `<p data-pid=…>`，当文本渲染就是满屏尖括号。
      if (/_html$/i.test(key) || /^html_/.test(key)) {
        out.push([el("span", { class: "k" }, key),
                  el("span", { class: "v dim",
                               title: "原始 HTML，不是给读的；正文见上面的「正文」" },
                     "（原始 HTML，" + String(row[key]).length + " 字符，不显示）")]);
        continue;
      }
      out.push([el("span", { class: "k" }, key),
                el("span", { class: "v" }, fmt(row[key]))]);
    }
    return out;
  }

  function drawerEvents(events) {
    var list = el("div", { class: "dr-events" });
    if (!events || events.code !== 0) {
      list.append(el("p", { class: "note error" },
        "事件归属读不到：" + ((events && events.error) || "")));
      return list;
    }
    if (!(events.events || []).length) {
      list.append(el("p", { class: "note" }, "不在任何已签字事件里（候选未签字的不算）。"));
      return list;
    }
    for (var index = 0; index < events.events.length; index += 1) {
      var event = events.events[index];
      list.append(el("p", { class: "dr-event" },
        event.event_id + "（v" + event.version + "）"
        + (event.name ? "「" + event.name + "」" : "")
        + (event.withdrawn ? " 已撤回" : "")));
    }
    return list;
  }

  /* ── 「这一版是怎么来的」────────────────────────────────────────────────
   *
   * `mm-history` 只回答「改过几次」（抽屉上面那几格）；「那次改成什么」是**另一条**
   * 读命令（`mm-version --json`）。同一件事的两半，只给一半就没法核查——所以这一节
   * 把后一半摊开：当前版/所选版的**全部列值**、与**上一版**逐列的差异、以及这一版
   * 是活的还是已经被删。
   *
   * **前端不实现查询**：`columns` / `changed` / `previous_seq` / `n_versions` /
   * `dead_seq` 全部来自载荷（服务端 `views.version_of` 对 `mm-version` 的转发）。
   *
   * **D-100**：`at`（= 版本 seq）/ `previous_seq` / `version_seq` 是库内部编号，只许
   * 进 URL 与 `title`；可见文字用 `committed_at`（观测时间）或「第 N 版」。
   *
   * 切换：点上面那一排「第 N 版 · 入库时间」中的某一版，只重画这一节的 `.dv-slot`
   * （`/api/version?…&at=<seq>`），不重读整颗抽屉。
   */
  var VERSION_CELL = 60;

  function versionCell(value) {
    return (value === null || value === undefined) ? "空" : String(value);
  }

  function versionShort(value) {
    var text = versionCell(value);
    return text.length > VERSION_CELL ? text.slice(0, VERSION_CELL) + "…" : text;
  }

  function versionDiff(version) {
    var box = el("div", { class: "dv-diff" });
    var changed = version.changed || [];
    if (!has(version.previous_seq)) {
      box.append(el("p", { class: "dv-none" },
        "这是第一版，没有上一版可比（命令给的 previous_seq 是 null，不是没读到）。"));
      return box;
    }
    if (!changed.length) {
      box.append(el("p", { class: "dv-none" },
        "与上一版没有列变化（命令给的 changed 是空表：这是真的，不是缺数据）。"));
      return box;
    }
    box.append(el("p", { class: "dv-count" },
      "与上一版相比，变了 " + changed.length + " 列："));
    var rows = el("div", { class: "dv-rows" });
    changed.forEach(function (item) {
      var oldText = versionCell(item.old);
      var newText = versionCell(item.new);
      var row = el("div", { class: "dv-row" });
      row.append(el("span", { class: "dv-k" }, String(item.column)));
      var line = el("span", { class: "dv-change" });
      line.append(el("span", { class: "dv-old", title: "旧值（全文）：" + oldText },
        versionShort(item.old)));
      line.append(el("span", { class: "dv-word" }, " 变成 "));
      line.append(el("span", { class: "dv-new", title: "新值（全文）：" + newText },
        versionShort(item.new)));
      row.append(line);
      rows.append(row);
    });
    box.append(rows);
    box.append(el("p", { class: "dv-hint" },
      "过长的值在这里截断；把鼠标放在旧值/新值上看全文。"));
    return box;
  }

  function versionColumns(version) {
    var box = el("div", { class: "dv-cols" });
    Object.keys(version.columns || {}).forEach(function (key) {
      var value = version.columns[key];
      var empty = value === null || value === undefined;
      var text = versionCell(value);
      var pair = el("div", { class: "dv-col" });
      pair.append(el("span", { class: "dv-k" }, String(key)));
      /* `body_html` 这类长字段（以及任何超过一屏的值）默认折叠：展开才铺全文，
         不然这一节会把整颗抽屉顶掉。`null` 显式写成「空」，不留白——空白会被读成
         "这一列没有这一项"，而真相是"这一项就是 null"。 */
      var long = !empty && (/_html$/i.test(key) || text.length > VERSION_CELL * 2);
      if (long) {
        var details = el("details", { class: "dv-long" });
        details.append(el("summary", {}, "长字段，展开看全文"));
        details.append(el("pre", { class: "dv-full" }, text));
        pair.append(details);
      } else {
        var span = el("span", {
          class: "dv-cell" + (empty ? " dv-empty" : ""),
          title: empty ? "这一列在这一版里是 null：显式写成「空」，不是没读到" : text,
        }, text);
        pair.append(span);
      }
      box.append(pair);
    });
    if (!Object.keys(version.columns || {}).length) {
      box.append(el("p", { class: "dv-none" }, "命令没有给出这一版的列（columns 是空表）。"));
    }
    return box;
  }

  /** 历史里一版的人话名字：**第几个 + 入库时间**（`seq` 只进 `title`）。 */
  function versionName(item, index) {
    var name = "第 " + (index + 1) + " 版";
    if (has(item.observed_at)) name += " · " + item.observed_at;
    if (item.dead) name += "（旧版）";
    return name;
  }

  function versionBody(version, index, items) {
    var box = el("div", { class: "dv-body" });
    if (!version || has(version.error)) {
      box.append(el("p", { class: "note error" },
        "读不到这一版：" + ((version && version.error) || "载荷里没有 mm-version 的读数")));
      return box;
    }
    var pick = (items || [])[index];
    var head = el("div", { class: "dv-head" });
    var name = el("b", {}, "第 " + (index + 1) + " 版");
    if (pick && has(pick.observed_at)) {
      name.append(el("span", { class: "dv-at" }, " · " + pick.observed_at));
    }
    head.append(name);
    var deleted = version.dead_seq !== null && version.dead_seq !== undefined;
    head.append(el("span", { class: "dv-tag" },
      deleted ? "已删" : (version.at === version.head ? "当前版" : "旧版")));
    /* D-100：这一串内部编号**只在提示里**。 */
    head.title = "库内部编号（只在这句提示里）：at=" + fmt(version.at)
      + " · version_seq=" + fmt(version.version_seq)
      + " · previous_seq=" + fmt(version.previous_seq)
      + " · head=" + fmt(version.head);
    box.append(head);

    if (deleted) {
      var dead = el("p", { class: "dv-state dead" },
        "这一版在某次提交后被删除：那之后它就不在库里了（是哪一次提交，写在提示里）。");
      /* 命令的 `note` 原话里可能带 `seq=`（内部编号）⇒ 只进 `title`（D-100）。 */
      if (has(version.note)) dead.title = "命令的说明（原话）：" + String(version.note);
      box.append(dead);
    } else {
      var alive = el("p", { class: "dv-state ok" },
        "这一版还在库里（没被删；旧版被后一版换掉不等于被删）。");
      if (has(version.note)) alive.title = "命令的说明（原话）：" + String(version.note);
      box.append(alive);
    }

    box.append(versionDiff(version));
    var cols = el("div", { class: "dv-colwrap" });
    cols.append(el("div", { class: "dv-colh" },
      "这一版的全部列值（null 显式写成「空」，长字段可折叠）"));
    cols.append(versionColumns(version));
    box.append(cols);
    return box;
  }

  function loadVersion(data, slot, items, index, onLoaded) {
    var item = items[index];
    slot.replaceChildren(el("p", { class: "dv-loading" }, "读数中…"));
    var url = "/api/version?kind=" + encodeURIComponent(String(data.kind))
      + "&src_id=" + encodeURIComponent(String(data.src_id))
      + "&at=" + encodeURIComponent(String(item.seq));
    ctx().api(url).then(function (version) {
      slot.replaceChildren(versionBody(version, index, items));
      if (onLoaded) onLoaded();
    }).catch(function (error) {
      slot.replaceChildren(el("p", { class: "note error" },
        "读不到那一版（原文）：" + error.message));
    });
  }

  function versionSection(data) {
    var section = el("div", { class: "sec dr-version" });
    var sub = el("div", { class: "sub" });
    sub.append(el("span", {}, "这一版是怎么来的"));
    sub.append(el("i", {}, "列值 · 与上一版的差异"));
    section.append(sub);

    var items = ((data.versions || {}).items) || [];
    var slot = el("div", { class: "dv-slot" });
    var buttons = [];
    var shown = 0;
    items.forEach(function (item, index) {
      if (data.version && item.seq === data.version.version_seq) shown = index;
    });

    function mark(index) {
      buttons.forEach(function (button, at) {
        var on = at === index;
        button.classList.toggle("on", on);
        button.setAttribute("aria-pressed", on ? "true" : "false");
      });
    }

    if (items.length) {
      var pick = el("div", { class: "dv-pick" });
      items.forEach(function (item, index) {
        var button = el("button", {
          class: "dv-v",
          type: "button",
          /* 点它 = 用**这一版的 seq** 再问一次命令；可见文字不含 seq。 */
          title: "看这一版（库内部编号 seq=" + fmt(item.seq) + "，只在这句提示里）",
          "aria-pressed": "false",
        }, versionName(item, index));
        button.addEventListener("click", function () {
          if (index === shown) return;
          shown = index;
          mark(index);
          loadVersion(data, slot, items, index);
        });
        buttons.push(button);
        pick.append(button);
      });
      section.append(pick);
      mark(shown);
    }
    section.append(slot);
    slot.append(versionBody(data.version, shown, items));
    return section;
  }

  /* 关抽屉：走**统一退出口** `goBack`。有站内上一屏就退一条历史；没有（深链 /
     重载）就 `replaceState` 到总库并当场摘掉抽屉——不再依赖"一定有历史"。 */
  function closeDrawer() {
    goBack("#/mainlib");
  }

  function renderDrawer(data) {
    /* 一次只看一个：先摘掉旧的覆盖层（不碰底下的 #app）。 */
    var old = document.getElementById("drawer");
    if (old && old.parentNode) old.parentNode.removeChild(old);
    /* 新抽屉 = 没有上膛态（旧的那个按钮已经不在页面上了）。 */
    drawerArm = null;

    var drawer = el("aside", {
      id: "drawer",
      class: "drawer",
      role: "dialog",
      "aria-label": "内容抽屉（只读）",
      "aria-modal": "false",
    });

    var head = el("div", { class: "dr-h" });
    head.append(kindTag(data.kind));
    head.append(el("span", { class: "dr-id" }, "#" + fmt(data.src_id)));
    var tools = el("div", { class: "hr" });
    var close = el("button", {
      class: "x",
      id: "drawer-close",
      type: "button",
      title: "关闭（Esc）",
    }, "✕");
    close.addEventListener("click", closeDrawer);
    tools.append(close);
    head.append(tools);
    drawer.append(head);

    var scroll = el("div", { class: "dr-scroll" });
    var body = el("div", { class: "dr-body" });
    var row = data.row;

    if (data.error) {
      body.append(el("p", { class: "note error" }, "读不到：" + data.error));
    } else if (!row) {
      body.append(el("p", { class: "note" }, "这个库里没有这一行（可能已被删除）。"));
      /* 被墓碑删掉的行：`mm-version` 仍然回答「那一刻可见的那一版 + 它是在哪一次
         提交之后被删的」（`dead_seq` 非 null）。这一节在这颗抽屉里比一句「没有
         这一行」有用，所以照画；从没入过库的（命令退 1）不画，只留上面那句话。 */
      if (data.version && !data.version.error) body.append(versionSection(data));
    } else {
      var title = el("div", { class: "sec" });
      /* 稿子 `12` L341：`.cw-title` 是**问题标题**（回答自己没有标题）。
         载荷给了 `context.title` 就用它；没有才退回正文首行。 */
      var heading = (data.context && has(data.context.title))
        ? String(data.context.title) : headlineOf(row, data.kind);
      title.append(el("h2", { class: "cw-title" }, heading));
      body.append(title);

      var who = el("div", { class: "sec" });
      var whoName = (data.author && has(data.author.name)) ? String(data.author.name) : authorOf(row);
      var authorNode = el("div", { class: "cw-auth" });
      authorNode.append(el("span", {}, whoName));
      if (whoName === "—") {
        // **一个光秃秃的 `—` 会被读成"这一条没有作者"**，而真相通常是"这一趟没有把
        // 作者列投出来"（`--select` 没给 author_id / url_token / name，或这一类没有那一列）。
        authorNode.textContent = "—（这一行没有作者列）";
        authorNode.title = "载荷里没有 author_id / url_token / name 三列之一："
          + "不是「没有作者」，是这一趟没有投出来";
      }
      who.append(authorNode);
      who.append(el("div", { class: "romark" },
        "作者与问题在本抽屉里不可点（D-04：抽屉只读）"));
      body.append(who);

      var shown = ["author_id", "body_text"];
      var meta = el("div", { class: "sec" });
      meta.append(el("div", { class: "sub" }, "元数据"));
      var pairs = [];
      if (has(row.created_at)) pairs.push(dateRow("发布", dateText(row.created_at)));
      if (has(row.updated_at)) pairs.push(dateRow("更新", dateText(row.updated_at)));
      if (has(row.voteup_count)) pairs.push(dateRow("赞同", row.voteup_count));
      if (has(row.comment_count)) pairs.push(dateRow("评论", row.comment_count));
      if (has(row.follower_count)) pairs.push(dateRow("粉丝", row.follower_count));
      if (has(row.answer_count)) pairs.push(dateRow("回答", row.answer_count));
      if (has(row.question_id)) pairs.push(dateRow("问题", row.question_id));
      shown = shown.concat(["created_at", "updated_at", "voteup_count",
                             "comment_count", "follower_count", "answer_count",
                             "question_id", "title", "name", "url_token", "headline"]);
      var rest = drawerField(row, shown);
      pairs = pairs.concat(rest);
      /* 稿子 `12` L355-360 的三行：观测 / 版本 / 出处。
         三个都来自载荷（不是行上的列）：观测与版本来自 `mm-history`（D-100：给时间，
         不钉 #N；这里的「#N」是**版本序号**，不是库提交号），出处来自服务端拼的
         `source`（内容行没有来源列，只有"挂在哪个内容下"）。 */
      if (has(data.observed_at) || (data.versions && has(data.versions.total))) {
        var observed = dateRow("观测", data.observed_at,
          has(data.observed_version) ? "（第 " + data.observed_version + " 次提交）" : null);
        if (!has(data.observed_at)) {
          observed[1].title = "载荷里 `observed_at` 是 null：`mm-history` 没读到这一条的版本账。";
          observed[1].append(el("span", { class: "ann" }, "（没读到版本账）"));
        }
        pairs.push(observed);
      }
      if (data.versions && has(data.versions.total)) {
        var vkey = el("span", { class: "k" }, "版本");
        var vval = el("span", { class: "v" });
        vval.append(el("b", {}, fmt(data.versions.total)));
        vval.append(el("span", {}, " 个"));
        if (has(data.versions.current)) {
          vval.append(el("span", {}, " · 你看到的是第 "));
          vval.append(el("b", {}, fmt(data.versions.current)));
          vval.append(el("span", {}, " 版"));
        }
        if ((data.versions.items || []).length) {
          vval.title = data.versions.items.map(function (item) {
            return "库提交点 seq=" + fmt(item.seq) + "：" + (has(item.observed_at) ? item.observed_at : "—")
              + (item.dead ? "（已被后一版换掉）" : "（当前这一版）");
          }).join("\n");
        }
        pairs.push([vkey, vval]);
      }
      if (data.source) {
        var skey = el("span", { class: "k" }, "出处");
        var sval = el("span", { class: "v" }, has(data.source.text) ? data.source.text : "—");
        sval.title = data.source.note || "";
        if (!has(data.source.text)) {
          sval.append(el("span", { class: "ann" }, "（没有来源列）"));
        }
        pairs.push([skey, sval]);
      }
      meta.append(kvGrid(pairs));
      meta.append(drawerEvents(data.events));
      body.append(meta);

      /* 「这一版是怎么来的」：上面那几格说「改过几次」，这一节说「那次改成什么」。
         载荷里没有 `version`（服务端没读到版本账）就不画这一节，不编一段空的。 */
      if (data.version) body.append(versionSection(data));

      if (has(row.body_text)) {
        var proseSec = el("div", { class: "sec last" });
        var paragraphs = String(row.body_text).split(/\r?\n+/).filter(function (text) {
          return text.trim().length > 0;
        });
        var sub = el("div", { class: "sub" });
        sub.append(el("span", {}, "正文"));
        sub.append(el("i", {}, "全文 · " + paragraphs.length + " 段"));
        proseSec.append(sub);
        var prose = el("div", { class: "prose" });
        for (var index = 0; index < paragraphs.length; index += 1) {
          prose.append(el("p", {}, paragraphs[index]));
        }
        proseSec.append(prose);
        body.append(proseSec);
      }
    }

    var entries = data.disabled || [];
    if (entries.length) body.append(disabledBlock(entries, "抽屉里做不了的", data));

    scroll.append(body);
    drawer.append(scroll);

    var foot = el("div", { class: "dr-foot" });
    /* 稿子 `12` L379-381：底栏只有 `移出这个区`，`.btn.warn`（危险色）。
       D-04 的「只读」说的是**不改内容本身**（不改回答的字、不加赞）；「从区里移出」
       改的是**关系**，所以它是抽屉里唯一那颗动作，而且要**两次确认**。 */
    var note = el("div", { class: "dr-note" });
    var remove = el("button", {
      class: "btn warn",
      id: "drawer-remove",
      type: "button",
    }, "移出这个区");
    var zone = currentWorkspace();
    if (!zone) {
      remove.setAttribute("disabled", "disabled");
      remove.title = "不知道当前是哪个区（URL 里没有 `?ws=`），移出没有落点";
      note.classList.add("error");
      note.textContent = "移出没有落点：这一步不知道当前是哪个区（URL 里没有 `?ws=`）。";
    } else {
      var armed = false;
      /*: 撤销上膛：按钮文案回到「移出这个区」，提示句也清掉。 */
      var disarm = function () {
        if (!armed) return;
        armed = false;
        drawerArm = null;
        remove.textContent = "移出这个区";
        note.textContent = "";
        note.classList.remove("error");
      };
      remove.addEventListener("click", function () {
        if (!armed) {
          armed = true;
          /* 记下"这一下是上膛"，外面那些点击监听据此判断是不是同一拍。 */
          drawerArm = { disarm: disarm, at: Date.now() };
          remove.textContent = "再点一次确认：从区里移出 1 条";
          note.classList.remove("error");
          note.textContent = "再点一次才真的移（服务端还要 confirm）。按 Esc 撤销。";
          return;
        }
        armed = false;
        drawerArm = null;
        remove.setAttribute("disabled", "disabled");
        remove.textContent = "移出中…";
        note.textContent = "";
        fetch("/api/workspace/action", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({
            action: "remove",
            ws_id: zone,
            confirm: true,
            entries: [String(data.kind) + " " + String(data.src_id)],
          }),
        }).then(function (response) {
          return response.json();
        }).then(function (result) {
          if (result && result.code === 0) {
            window.history.back();
            return;
          }
          remove.removeAttribute("disabled");
          remove.textContent = "移出这个区";
          note.classList.add("error");
          note.textContent = "移出失败（原文）："
            + ((result && (result.stderr || result.error)) || "命令没有回话");
        }).catch(function (error) {
          remove.removeAttribute("disabled");
          remove.textContent = "移出这个区";
          note.classList.add("error");
          note.textContent = "移出失败（原文）：" + error.message;
        });
      });
    }
    /* 稿子 \XIO\ 那套共用件在抽屉里**只长出导出**：抽屉是只读的（D-04），
       「导入名单」是「要一批键」处的增删改入口，抽屉里没有那个地方。 */
    var drawerWhat = data.kind ? (kindLabel(data.kind) || String(data.kind)) : "这一条";
    foot.append(remove, note, xioMount({
      what: "这一条" + drawerWhat + "（#" + fmt(data.src_id) + "）",
      n: "1 条",
      commit: commitOf(data),
      // 真导出的条件：**这一条**。`--from-ids` 认 `类型/编号`，所以一条也是合法名单。
      spec: { ids: [String(data.kind) + "/" + String(data.src_id)] },
      cmd: window.XIO.chain("--kind " + String(data.kind)
        + " --where src_id == " + String(data.src_id), "DRAWER_ROW", {store: data.store, app_db: data.app_db}),
    }));
    drawer.append(foot);

    document.body.append(drawer);
  }

  function loadContent(path) {
    var match = /^#\/content\/([^/]+)\/([^/?]+)(?:\?.*)?$/.exec(path);
    if (!match) return;
    var kind = decodeURIComponent(match[1]);
    var srcId = decodeURIComponent(match[2]);
    /* 底下的完整页/列表页留着：抽屉是覆盖层，不是新页面。 */
    ctx().api("/api/content?kind=" + encodeURIComponent(kind)
      + "&src_id=" + encodeURIComponent(srcId)).then(function (data) {
      renderDrawer(data);
    }).catch(function (error) {
      renderDrawer({
        kind: kind,
        src_id: srcId,
        row: null,
        error: error.message,
        events: { code: 1, events: [], error: error.message },
        full_page: null,
        disabled: [],
      });
    });
  }

  /* ------------------------------------------------------------------ 人的完整页 */

  function personHeader(data) {
    var row = data.user || {};
    var header = el("div", { class: "pheader" });
    var head = el("div", { class: "phead" });
    var name = has(row.name) ? row.name
      : (has(row.url_token) ? row.url_token : "用户 " + fmt(data.src_id));
    var heading = el("h1", { class: "pname" });
    heading.append(el("span", {}, name));
    /* 稿子 `.inst` 是机构章：库里这一列是 `is_org`，为真才画。 */
    if (String(row.is_org || "0") !== "0") heading.append(el("span", { class: "inst" }, "机构"));
    head.append(heading);

    var acts = el("div", { class: "pacts" });
    if (has(row.url_token)) {
      acts.append(el("a", {
        class: "btn",
        href: "https://www.zhihu.com/people/" + encodeURIComponent(row.url_token),
        target: "_blank",
        rel: "noreferrer",
      }, "只看他"));
    } else {
      acts.append(el("button", { class: "btn", type: "button", disabled: true,
        title: "这一行没有 url_token，拼不出知乎主页" }, "只看他"));
    }
    /* 稿子 `22` 的三个动作是 `只看他 / ⋯ / 导出 ▾`。`⋯` 没有菜单可开（稿子里也是空入口），
       照规矩画成 disabled + 说清，不画一个点不开的假菜单。 */
    acts.append(el("button", { class: "btn more", type: "button", disabled: true,
      title: "这一页没有更多动作：稿子里的「⋯」在原型上也是空入口，这里不画假菜单" }, "⋯"));
    head.append(acts);
    header.append(head);

    var handle = has(row.url_token) ? row.url_token : fmt(data.src_id);
    if (has(row.headline)) handle += " · " + row.headline;
    var phandle = el("div", { class: "phandle" }, handle);
    if (has(row.url_token)) {
      phandle.append(el("span", { class: "ext" }, " ↗"));
    }
    header.append(phandle);
    return header;
  }

  /* 稿子 `22` L517-524：`.kv` **正好三行** —— 粉丝 / 观测 / 抓取。
     库里没有"观测""抓取"这两列，也不把 `gender` / `is_vip` / `depth` 那些图元列铺上来
     （那不是设计稿要给人读的三行）。 */
  function personFacts(data) {
    var row = data.user || {};
    var pairs = [];
    /* 3-01：`粉丝 —` 不是 0，是**这一行没有这一列的值**（实测 `user.follower_count`
       是 null）。同一列在库里其它用户上有值，所以这不是"库里没有粉丝数"，
       而是"这一条的资料页没带"。图里的入边数（`mm-graph --direction in`）是
       本库抓到的关注边，**不是平台粉丝数**，不能拿来顶替——因此不写数字，
       只把"为什么是 —"写在旁边和 title 上。 */
    var fans = dateRow("粉丝", row.follower_count);
    if (!has(row.follower_count)) {
      fans[1].title = "载荷里 `user.follower_count` 是 null：这一行的资料页没带这一列"
        + "（不是 0）。图里的入边数不是平台粉丝数，不能拿来顶替，所以这里不写编出来的数。";
      fans[1].append(el("span", { class: "ann" }, "（这一行没收录）"));
    }
    pairs.push(fans);
    /* 3-01 的余下两行（稿子 `22` L520-523）：观测 / 抓取。
       观测 = `mm-history user <主码> --json → versions[].committed_at`（最后一次入库时间，
       "（第 N 次提交）"来自版本序号）；抓取 = user 行的 `detail_state` / `depth`
       （采集深度列）。两个都拿不到就写 `—` 并在 title 里说清是哪一列没有。 */
    var observed = dateRow("观测", data.observed_at,
      has(data.observed_version) ? "（第 " + data.observed_version + " 次提交）" : null);
    if (!has(data.observed_at)) {
      observed[1].title = "载荷里 `observed_at` 是 null：`mm-history user <主码> --json` "
        + "没有回话" + (has(data.observed_error) ? "（" + data.observed_error + "）" : "")
        + "——不是「没观测过」，是这一趟没读到版本账。";
      observed[1].append(el("span", { class: "ann" }, "（没读到版本账）"));
    }
    pairs.push(observed);
    var scope = data.crawl_scope || {};
    var crawl = dateRow("抓取", has(scope.text) ? scope.text : "—");
    crawl[1].title = scope.note || "";
    if (!has(scope.text)) {
      crawl[1].append(el("span", { class: "ann" }, "（这一行没有采集深度列）"));
    }
    pairs.push(crawl);
    pairs.push(dateRow("回答", row.answer_count));
    pairs.push(dateRow("文章", row.articles_count));
    return kvGrid(pairs);
  }

  /* 稿子 `22` L526-529：`.pos` 两行——「他在你这个区里：N 条 · 起 → 止」/「在库里：N 条回答、M 篇文章」。
     区里的读数要区的成员表；这一步拿不到就**不画那一行**，不写「0 条」（0 和「不知道」不是一回事）。 */
  function personPosition(data) {
    var box = el("div", { class: "pos" });
    if (data.zone) {
      var zoneLine = el("div", {});
      zoneLine.append(el("span", {}, "他在你这个区里："));
      zoneLine.append(el("b", {}, fmt(data.zone.count)));
      zoneLine.append(el("span", {}, " 条"));
      if (has(data.zone.range)) {
        zoneLine.append(el("span", { class: "range" }, " · " + data.zone.range));
      }
      box.append(zoneLine);
    }
    var libraryLine = el("div", {});
    libraryLine.append(el("span", {}, "在库里："));
    libraryLine.append(el("b", {}, fmt((data.answers || []).length)));
    libraryLine.append(el("span", {}, " 条回答、"));
    libraryLine.append(el("b", {}, fmt((data.articles || []).length)));
    libraryLine.append(el("span", {}, " 篇文章"));
    box.append(libraryLine);
    return box;
  }

  /* 稿子 `22` L81：6 列 —— 勾选 / 类型 46 / 标题 / 时间 92 / 赞 76 / 导出（auto） */
  function answerTable(rows, options) {
    var settings = options || {};
    var table = el("table", { class: "ptable" });
    var thead = el("thead");
    var head = el("tr", { class: "pthead" + (settings.question ? " q-a-head" : "") });
    head.append(el("th", {}), el("th", { class: "c" }, settings.kindHeader || "类型"));
    head.append(el("th", {}, settings.titleHeader || "标题"));
    head.append(el("th", { class: "e" }, settings.dateHeader || "时间"));
    head.append(el("th", { class: "e" }, settings.extraHeader || "赞"));
    var slot = el("th", {});
    slot.append(xioMount({
      what: settings.exportWhat || "这一片结果",
      n: rows.length + " 条",
      commit: settings.exportCommit || "",
      cmd: settings.exportCmd || "",
    }));
    head.append(slot);
    thead.append(head);
    table.append(thead);

    var tbody = el("tbody");
    for (var index = 0; index < rows.length; index += 1) {
      var row = rows[index];
      var line = el("tr", { class: "ptrow" + (settings.question ? " q-a" : "") });
      var check = el("td", {});
      /* 稿子 `div.ptrow .cb`：**点它只切换选中，不开抽屉、不换页**（3-10 / 4-09）。
         这一页没有批量条（稿子在这一格也是「零变化」），所以只切换这一格的选中态，
         不假装有"已选 N 条"那一条。`stopPropagation` 是这一格的语义：整行才是链接。 */
      var box = el("span", {
        class: "cb", role: "checkbox", tabindex: "0", "aria-checked": "false",
        title: "选中这一行（不打开抽屉）",
      });
      var toggle = function (event) {
        if (event) {
          event.stopPropagation();
          event.preventDefault();
        }
        var on = !box.classList.contains("on");
        box.classList.toggle("on", on);
        box.setAttribute("aria-checked", on ? "true" : "false");
      };
      box.addEventListener("click", toggle);
      box.addEventListener("keydown", function (event) {
        if (event.key === " " || event.key === "Enter") toggle(event);
      });
      check.append(box);
      line.append(check);
      var kind = el("td", { class: "c" });
      kind.append(kindTag(row.kind || settings.kind || "answer"));
      line.append(kind);
      var title = el("td", {});
      title.append(el("span", { class: "ttl" }, headlineOf(row, row.kind || "answer")));
      line.append(title);
      /* 稿子只给到「月」：`.mt` 是 10.5px 等宽（2021-03）。 */
      line.append(el("td", { class: "mt" }, (dateText(row.created_at) || "—").slice(0, 7)));
      line.append(el("td", { class: "num" },
        has(row[settings.extraField || "voteup_count"])
          ? fmt(row[settings.extraField || "voteup_count"]) : "—"));
      line.append(el("td", {}));
      tbody.append(line);
    }
    table.append(tbody);
    return table;
  }

  function clickable(table, rows) {
    if (typeof ctx().clickableRows === "function") return ctx().clickableRows(table, rows);
    /* 兜底：与公共实现同义（用 kind/src_id 打开抽屉）。 */
    var body = table.querySelector("tbody");
    if (!body) return table;
    Array.prototype.forEach.call(body.children, function (line, index) {
      var row = rows[index];
      if (!row) return;
      line.classList.add("row-link");
      line.addEventListener("click", function () {
        location.hash = "#/content/" + encodeURIComponent(row.kind)
          + "/" + encodeURIComponent(row.src_id);
      });
    });
    return table;
  }

  /* 「全部投影进来」：**差集在服务端算**（`views._projection` 跑
     `mm-workspace --members <ws> --json` 扣掉已在区里的），页面只照载荷画：
       project = {ws, total, already, keys, zone_total, reason}
     `keys` 是**还没进区**的那几条，空 = 真的没有可加的；`reason` 也是服务端拼的
     （带真实数字），前端不写死任何一句"为什么不能点"。 */
  function postAction(payload) {
    return fetch("/api/workspace/action", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify(payload),
    }).then(function (response) {
      if (!response.ok) throw new Error("HTTP " + response.status);
      return response.json();
    });
  }

  function projControls(data, onDone) {
    var project = data.project || {};
    var missing = project.keys || [];
    var zone = project.ws || currentWorkspace();
    var button = el("button", { class: "btn dark", type: "button" });
    var note = el("span", { class: "note" });
    if (!missing.length) {
      button.textContent = "全部投影进来";
      button.setAttribute("disabled", "disabled");
      button.title = project.reason || "载荷里没有算差集（没有 `project`）";
      note.textContent = project.reason || "";
      return { button: button, note: note };
    }
    var label = function () {
      return "全部投影进来（还有 " + missing.length + " 条没进区）";
    };
    button.textContent = label();
    button.title = "把 " + missing.length + " 条加进 `" + zone + "`（`mm-ws-add --ids`；"
      + "区里现有 " + fmt(project.zone_total) + " 条成员 → 加完 " + fmt(project.zone_total + missing.length) + " 条）";
    note.textContent = "区里现有 " + fmt(project.zone_total) + " 条成员；还有 "
      + missing.length + " 条没进（共 " + fmt(project.total) + " 条）。";
    button.addEventListener("click", function () {
      button.setAttribute("disabled", "disabled");
      button.textContent = "投影中…";
      note.classList.remove("error");
      note.textContent = "";
      postAction({
        action: "add",
        ws_id: zone,
        entries: missing.map(function (pair) {
          return String(pair[0]) + " " + String(pair[1]);
        }),
      }).then(function (result) {
        if (result && result.code === 0) {
          note.textContent = "已加进 `" + zone + "` " + missing.length
            + " 条（`mm-ws-add`）；正在重新核对区里的成员数…";
          if (onDone) onDone();
          return;
        }
        button.removeAttribute("disabled");
        button.textContent = label();
        note.classList.add("error");
        note.textContent = "加进失败（`mm-ws-add` 退出码 "
          + ((result && result.code) !== undefined ? result.code : "—") + "）："
          + ((result && (result.stderr || result.stdout)) || "命令没有回话");
      }).catch(function (error) {
        button.removeAttribute("disabled");
        button.textContent = label();
        note.classList.add("error");
        note.textContent = "加进失败：" + error.message;
      });
    });
    return { button: button, note: note };
  }

  /* 稿子 `22` L568：`.proj` 是「他在库里还有 N 条不在你的区里」+ 黑底「全部投影进来」+ 导出。
     「不在你的区里」这个差由服务端算；按键是否点亮只看 `project.keys` 空不空。 */
  function projBar(data) {
    var box = el("div", { class: "proj" });
    var text = el("span", { class: "t" });
    text.append(el("span", {}, "他在库里共 "));
    text.append(el("b", {}, fmt(data.library_total)));
    text.append(el("span", {}, " 条（回答 + 文章）"));
    box.append(text);
    var controls = projControls(data, function () { refreshPersonPage(); });
    box.append(controls.button);
    box.append(controls.note);
    box.append(xioMount({
      what: "他在库里的全部内容",
      n: fmt(data.library_total) + " 条",
      commit: commitOf(data),
      cmd: window.XIO.chain("--kind answer article --where author_id == \'" + fmt(data.src_id)
        + "\' --limit " + fmt(data.library_total), "PERSON_LIB", {store: data.store, app_db: data.app_db}),
    }));
    return box;
  }

  function answersTab(data) {
    var box = el("div", { class: "ptable-wrap" });
    if (data.answers_error) {
      box.append(el("p", { class: "dr-note error" }, data.answers_error));
      return box;
    }
    if (!(data.answers || []).length) {
      box.append(emptyBlock("他没有写过回答。", "库里这一类是空的——不是没读到。"));
      return box;
    }
    box.append(clickable(answerTable(data.answers, {
      exportWhat: "他说了什么 · 表格",
      exportCommit: commitOf(data),
      exportCmd: window.XIO.chain("--kind answer --where author_id == \'" + fmt(data.src_id)
        + "\' --limit " + data.answers.length, "PERSON_ZONE", {store: data.store, app_db: data.app_db}),
    }), data.answers));
    return box;
  }

  /* 稿子 `22` L112-130：两栏。左「关注他的人」，右「他关注的人」；每行 3 格：
     人名（可点，下划线只在 hover）/ 粉丝 / 状态（in · lib · none）。
     3-02：两栏都是**真读数**了——左栏 `mm-graph --direction in`（入边），
     右栏 `--direction out`（出边）；节点由服务端补齐 `name` / `follower_count` /
     `in_zone`（`in_zone === null` 表示"没带 ?ws=、不知道"，不是"不在区里"）。 */
  function relationColumn(title, rows, emptyLine) {
    var column = el("div", { class: "netcol" });
    column.append(el("h3", { class: "neth" }, title));
    var sum = el("div", { class: "netsum" });
    sum.append(el("b", {}, fmt(rows.length)));
    sum.append(el("span", {}, " 人"));
    var known = rows.filter(function (node) {
      return node.in_zone !== null && node.in_zone !== undefined;
    });
    if (known.length === rows.length) {
      var inZone = rows.filter(function (node) { return node.in_zone === true; });
      sum.append(el("span", {}, " · 其中 "));
      sum.append(el("b", {}, fmt(inZone.length)));
      sum.append(el("span", {}, " 人在本区"));
    } else if (known.length > 0) {
      sum.append(el("span", {}, " · 其中 "));
      sum.append(el("b", {}, fmt(known.filter(function (node) {
        return node.in_zone === true;
      }).length)));
      sum.append(el("span", {}, " 人在本区（另有 " + (rows.length - known.length)
        + " 位没判，见 title）"));
    } else {
      sum.append(el("span", { class: "ann" }, "（这一页没带 ?ws=，判不了在不在区里）"));
    }
    column.append(sum);
    if (!rows.length) {
      column.append(el("p", { class: "dr-note" }, emptyLine));
      return column;
    }
    rows.forEach(function (node) {
      var line = el("div", { class: "nrow" });
      var srcId = has(node.src_id) ? String(node.src_id) : "";
      var name = has(node.name) ? String(node.name)
        : (has(node.url_token) ? String(node.url_token) : (srcId || "—"));
      if (node.kind === "user" && srcId) {
        line.append(el("a", { class: "person", href: "#/person/" + encodeURIComponent(srcId) }, name));
      } else {
        line.append(el("span", { class: "person" }, name));
      }
      line.append(el("span", { class: "nfans" },
        has(node.follower_count) ? fmt(node.follower_count) + " 粉丝" : "—"));
      /* 状态格：`in`（在区里）/ `lib`（在库里、不在这个区）/ `none`（库里没有这一行）。
         `in_zone === null` ⇒ 没带 ?ws=，**判不了**——写 `—` 并在 title 里说清。 */
      var status;
      if (node.in_zone === true) {
        status = el("span", { class: "nst in" }, "在区里");
      } else if (node.in_library === false) {
        status = el("span", { class: "nst none" }, "没有记录");
        status.title = "`mm-relational --kind user --where \"src_id in [...]\"` 没返回这一行："
          + "这份库的用户表里没有它（图上有边，人没收录）";
      } else if (node.in_zone === false) {
        status = el("span", { class: "nst lib" }, "在库里");
        status.title = "人在库里，但不在这个区（`mm-workspace --members` 没有它）";
      } else {
        status = el("span", { class: "nst none" }, "—");
        status.title = "载荷里 `in_zone` 是 null：这一页没带 `?ws=`，"
          + "判不了他在不在区里（不是「不在」）";
      }
      line.append(status);
      column.append(line);
    });
    return column;
  }

  function relationsTab(data) {
    var box = el("div", { class: "net" });
    if (data.follows_error) {
      box.append(el("p", { class: "dr-note error" }, data.follows_error));
      return box;
    }
    /* 3-02：两栏都已经接上真数据（入边 / 出边各一趟 `mm-graph`）。空栏只说明
       "图里确实没有这条边"——不再有"缺一条命令"这种过期说法。 */
    box.append(relationColumn("关注他的人", data.followers || [],
      "图里没有入边（没有读到谁关注他）。这一趟是 `mm-graph --direction in` 的返回。"));
    box.append(relationColumn("他关注的人", data.follows || [],
      "图里没有出边（没有读到他关注谁）。"));
    return box;
  }

  /* 稿子 `22` L680：这一档**空着**，而且是**红的**（`.l1` 14px `--no`）。
     真读到事件就画事件——有数据不画是浪费；没有才落到这块红板上。 */
  function eventsTab(data) {
    var events = data.events;
    if (!events || events.code !== 0) {
      return emptyBlock("事件归属读不到。",
        "命令：" + ((events && events.error) || "mm-event 没有回话"));
    }
    if (!(events.events || []).length) {
      return emptyBlock("他属于哪些簇——这条还没做。",
        "缺的命令是「按用户查事件归属」，见 decisions.md 的 T-05。");
    }
    var box = el("div", { class: "evlist" });
    var head = el("div", { class: "evrow evhead" });
    head.append(el("span", {}, "事件"), el("span", {}, "版本"),
                el("span", {}, "名称"), el("span", {}, "状态"));
    box.append(head);
    events.events.forEach(function (event) {
      var line = el("div", { class: "evrow" });
      line.append(el("span", { class: "evid" }, event.event_id));
      line.append(el("span", { class: "evv" }, "v" + event.version));
      line.append(el("span", {}, event.name || "—"));
      line.append(el("span", { class: "evs" }, event.withdrawn ? "已撤回" : "已签字"));
      box.append(line);
    });
    return box;
  }

  function timeTab(data) {
    var viz = data.viz || { buckets: [], max: 0, start_year: 2019, years: 8, series: [] };
    var total = 0;
    (viz.buckets || []).forEach(function (bucket) { total += bucket.count; });
    var caption = [{ bold: total, text: "条 ·" }];
    if (viz.buckets && viz.buckets.length) {
      var dated = viz.buckets.filter(function (bucket) { return bucket.count > 0; });
      if (dated.length) {
        caption.push({ text: dated[0].month + " 起" });
        caption.push({ text: dated[dated.length - 1].month + " 之后没有新内容" });
      }
    }
    return vizBlock(viz, caption);
  }

  function personTabBody(data, tab) {
    var labels = data.tabs || ["他说了什么", "关系", "事件", "时间"];
    var name = labels[tab] || "";
    if (name === "关系") return relationsTab(data);
    if (name === "事件") return eventsTab(data);
    if (name === "时间") return timeTab(data);
    return answersTab(data);
  }

  function paintPerson(data, tab) {
    lastPerson = data;
    personTab = tab;
    var page = el("div", { class: "reader-page page person-page" });
    page.append(backBar());
    var frame = el("div", { class: "frame" });
    frame.append(personHeader(data));
    frame.append(personFacts(data));
    frame.append(personPosition(data));
    frame.append(tabsBar(data.tabs || ["他说了什么", "关系", "事件", "时间"], tab,
      function (index) {
        paintPerson(data, index);
      }));
    frame.append(personTabBody(data, tab));
    if ((data.answers || []).length) frame.append(projBar(data));
    page.append(frame);
    if (data.error) page.append(el("p", { class: "dr-note error" }, "读不到这个用户：" + data.error));
    if ((data.disabled || []).length) page.append(disabledBlock(data.disabled));
    ctx().app.replaceChildren(page);
    lastPageNode = page;
    lastPageKey = personKey(data.src_id);
  }

  /* `?ws=` 从地址里取（`currentWorkspace()` 读的是 `location.hash`）——投影要一个落点，
     服务端拿它去算「已经进了几条、还差几条」；没带就由服务端说清为什么按不动。 */
  function withWorkspace(url) {
    var zone = currentWorkspace();
    return zone ? (url + "&ws=" + encodeURIComponent(zone)) : url;
  }

  function personUrl(srcId) {
    return withWorkspace("/api/person?src_id=" + encodeURIComponent(srcId));
  }

  function questionUrl(srcId) {
    return withWorkspace("/api/question?src_id=" + encodeURIComponent(srcId));
  }

  /* 这张页的缓存键**包含 `?ws=`**：只改 `?ws=`（不重载）也必须重新取数，
     否则投影条上的「还差几条」还是上一个区的读数。 */
  function personKey(srcId) {
    var zone = currentWorkspace();
    return "#/person/" + encodeURIComponent(srcId)
      + (zone ? "?ws=" + encodeURIComponent(zone) : "");
  }

  function questionKey(srcId) {
    var zone = currentWorkspace();
    return "#/question/" + encodeURIComponent(srcId)
      + (zone ? "?ws=" + encodeURIComponent(zone) : "");
  }

  /* 真写过一次之后**重新取这一页**：差集与区里的成员数都重新算（不信前端自己减）。 */
  function refreshPersonPage() {
    var match = /^#\/person\/([^/?]+)/.exec(String(window.location.hash || ""));
    if (!match) return;
    var srcId = decodeURIComponent(match[1]);
    var app = ctx().app;
    lastPageKey = null;
    lastPageNode = null;
    app.replaceChildren(el("p", { class: "loading" }, "读数中…"));
    ctx().api(personUrl(srcId)).then(function (data) {
      paintPerson(data, personTab);
    }).catch(function (error) {
      app.replaceChildren(el("p", { class: "note error" }, "读数失败：" + error.message));
    });
  }

  function refreshQuestionPage() {
    var match = /^#\/question\/([^/?]+)/.exec(String(window.location.hash || ""));
    if (!match) return;
    var srcId = decodeURIComponent(match[1]);
    var app = ctx().app;
    lastPageKey = null;
    lastPageNode = null;
    app.replaceChildren(el("p", { class: "loading" }, "读数中…"));
    ctx().api(questionUrl(srcId)).then(function (data) {
      paintQuestion(data, questionTab);
    }).catch(function (error) {
      app.replaceChildren(el("p", { class: "note error" }, "读数失败：" + error.message));
    });
  }

  function loadPerson(path) {
    var match = /^#\/person\/([^/]+)$/.exec(path);
    if (!match) return;
    var srcId = decodeURIComponent(match[1]);
    var key = personKey(srcId);
    var app = ctx().app;
    /* 从抽屉回来：同一张页、节点还在 ⇒ 一个字节都不重绘（滚动位置原样）。 */
    if (lastPageKey === key && lastPageNode && app.firstElementChild === lastPageNode) return;
    app.replaceChildren(el("p", { class: "loading" }, "读数中…"));
    lastPageKey = null;
    lastPageNode = null;
    ctx().api(personUrl(srcId)).then(function (data) {
      paintPerson(data, 0);
      if (typeof window.scrollTo === "function") window.scrollTo(0, 0);
    }).catch(function (error) {
      app.replaceChildren(el("p", { class: "note error" }, "读数失败：" + error.message));
    });
  }

  /* ------------------------------------------------------------------ 问题的完整页 */

  function questionHeader(data) {
    var header = el("div", { class: "pheader" });
    var head = el("div", { class: "phead qhead" });
    head.append(el("h1", { class: "pname" },
      data.question ? headlineOf(data.question, "question") : "问题 #" + fmt(data.src_id)));
    header.append(head);

    /* 稿子 `23` L167：`.pmeta` 是「类型章 · 问题号 ·（右端 actions）」。 */
    var meta = el("div", { class: "pmeta" });
    meta.append(kindTag("question"));
    meta.append(el("span", { class: "qid" }, "#" + fmt(data.src_id)));
    var acts = el("div", { class: "pacts" });
    /* 稿子 `23` L167：`只看这个问题 / ⋯`。这两个都做不了：问题页没有"只看这一题"的
       收窄动作（要走总库的条件 `question_id == N`，这一跳没接），`⋯` 也没有菜单。
       disabled + title 说清，不画假入口。 */
    acts.append(el("button", { class: "btn", type: "button", disabled: true,
      title: "这一页没有「只看这个问题」的落点：收窄要走总库的条件（question_id == N），"
        + "这一跳还没接；稿子里这颗在原型上也是空入口" }, "只看这个问题"));
    /* 稿子 `23` L544：`⋯` 是 **空入口**（原型上点了也不出菜单）。4-01 实测这颗
       原来是 enabled 且只挂 `title="更多"`：点下去零变化、连原因都没有——那正是
       本项目禁止的假按钮。照人页 `⋯`（3-07）同一口径：disabled + 说清为什么不画菜单。 */
    acts.append(el("button", { class: "btn more", type: "button", disabled: true,
      title: "这一页没有更多动作：稿子里的「⋯」在原型上也是空入口，这里不画假菜单" }, "⋯"));
    meta.append(acts);
    header.append(meta);
    return header;
  }

  function questionFacts(data) {
    var row = data.question || {};
    var pairs = [];
    pairs.push(dateRow("提问于", dateText(row.created_at)));
    if (has(row.updated_at)) pairs.push(dateRow("更新", dateText(row.updated_at)));
    if (has(row.view_count)) pairs.push(dateRow("浏览", row.view_count));
    return kvGrid(pairs);
  }

  function questionPosition(data) {
    var box = el("div", { class: "pos" });
    var line = el("div", {});
    line.append(el("span", {}, "这个问题："));
    line.append(el("b", {}, fmt(data.answer_count)));
    line.append(el("span", {}, " 个回答 · "));
    line.append(el("b", {}, fmt(data.author_count)));
    line.append(el("span", {}, " 位答主"));
    box.append(line);
    return box;
  }

  function questionAnswersTab(data) {
    var box = el("div", { class: "ptable-wrap" });
    if (data.answers_error) {
      box.append(el("p", { class: "dr-note error" }, data.answers_error));
      return box;
    }
    if (!(data.answers || []).length) {
      box.append(emptyBlock("这个问题还没有回答。", "库里这一类是空的——不是没读到。"));
      return box;
    }
    var table = answerTable(data.answers, {
      question: true,
      kindHeader: "答主",
      titleHeader: "正文",
      extraHeader: "赞",
      exportWhat: "这个问题的回答",
      exportCmd: window.XIO.chain("--kind answer --where question_id == " + fmt(data.src_id)
        + " --limit " + data.answers.length, "QUESTION_TABLE", {store: data.store, app_db: data.app_db}),
    });
    /* 问题页的第二列不是类型章，是**答主名**（稿子 `23` L171 `.ptrow .au2`）。
       名字与「回答者」页签读同一份 `data.answerers`（同一个 `user.name`）；
       载荷只给前 40 位答主 join 过名字，没 join 到的先显示主码。 */
    var names = {};
    (data.answerers || []).forEach(function (item) {
      if (item && has(item.src_id) && has(item.name)) names[String(item.src_id)] = item.name;
    });
    Array.prototype.forEach.call(table.querySelectorAll("tbody .ptrow"), function (line, index) {
      var cell = line.children[1];
      if (!cell) return;
      cell.replaceChildren();
      var author = (data.answers[index] || {}).author_id;
      cell.className = "";
      if (!has(author)) {
        cell.append(el("span", { class: "au2" }, "—"));
        return;
      }
      var id = String(author);
      /* **点答主名 = 去这个人那儿，不是开「回答」抽屉**（4-08）：抽屉是覆盖层，
         所以这里换成人的完整页；`stopPropagation` 让整行的 row-link 不再抢这一下。 */
      var link = el("a", {
        class: "au2",
        href: "#/person/" + encodeURIComponent(id),
        title: names[id]
          ? "打开这个人的完整页（点名字不开「回答」抽屉）"
          : "载荷只给前 40 位答主 join 了名字，这一位没 join 到；先按主码显示",
      }, names[id] || id);
      link.addEventListener("click", function (event) { event.stopPropagation(); });
      cell.append(link);
    });
    box.append(clickable(table, data.answers));
    return box;
  }

  function projBarQuestion(data) {
    var box = el("div", { class: "proj" });
    var text = el("span", { class: "t" });
    text.append(el("span", {}, "这个问题在库里共 "));
    text.append(el("b", {}, fmt(data.library_total)));
    text.append(el("span", {}, " 个回答"));
    box.append(text);
    var controls = projControls(data, function () { refreshQuestionPage(); });
    box.append(controls.button);
    box.append(controls.note);
    box.append(xioMount({
      what: "这个问题在库里的全部回答",
      n: fmt(data.library_total) + " 个",
      cmd: window.XIO.chain("--kind answer --where question_id == " + fmt(data.src_id)
        + " --limit " + fmt(data.library_total), "QUESTION_LIB", {store: data.store, app_db: data.app_db}),
    }));
    return box;
  }

  /* 稿子 `23` L173-193：`.ahead` 两行 + `.arow.h` 表头（4 列）+ 每行一个答主 + `.amore`「还有 N 位」。 */
  function answerersTab(data) {
    var box = el("div", { class: "alist" });
    var ahead = el("div", { class: "ahead" });
    var line1 = el("div", { class: "l1" });
    line1.append(el("b", {}, fmt(data.answer_count)));
    line1.append(el("span", {}, " 个回答 · "));
    line1.append(el("b", {}, fmt(data.author_count)));
    line1.append(el("span", {}, " 位答主"));
    ahead.append(line1);
    if (has(data.top3_share)) {
      ahead.append(el("div", { class: "l2" },
        "前 3 条回答合计占 " + data.top3_share + " 的赞"));
    }
    box.append(ahead);

    if (data.answers_error) {
      box.append(el("p", { class: "dr-note error" }, data.answers_error));
      return box;
    }

    var head = el("div", { class: "arow h" });
    head.append(el("span", {}, "答主"),
                el("span", { class: "r" }, "粉丝"),
                el("span", { class: "r" }, "赞"),
                el("span", { class: "r" }, "区里"));
    box.append(head);

    var shown = data.answerers_shown || 8;
    var rows = (data.answerers || []).slice(0, shown);
    rows.forEach(function (item) {
      var line = el("div", { class: "arow" });
      if (has(item.src_id)) {
        line.append(el("a", {
          class: "aname",
          href: "#/person/" + encodeURIComponent(item.src_id),
        }, has(item.name) ? String(item.name) : String(item.src_id)));
      } else {
        line.append(el("span", { class: "aname" }, "—"));
      }
      line.append(el("span", { class: "afans" }, has(item.fans) ? fmt(item.fans) : "—"));
      line.append(el("span", { class: "alike" }, fmt(item.likes)));
      var state = has(item.in_zone) ? (item.in_zone ? "in" : "none") : "none";
      line.append(el("span", { class: "ast " + state }, state === "in" ? "在" : "—"));
      box.append(line);
    });

    var rest = (data.author_count || 0) - rows.length;
    if (rest > 0) box.append(el("div", { class: "amore" }, "还有 " + rest + " 位"));
    return box;
  }

  function questionTimeTab(data) {
    var viz = data.viz || { buckets: [], max: 0, start_year: 2019, years: 8, series: [] };
    var total = 0;
    (viz.buckets || []).forEach(function (bucket) { total += bucket.count; });
    return vizBlock(viz, [{ bold: total, text: "条 · 按月" },
                          { text: "深色 = 区里" }, { text: "浅色 = 库里" }]);
  }

  function paintQuestion(data, tab) {
    lastQuestion = data;
    questionTab = tab;
    var page = el("div", { class: "reader-page page question-page" });
    page.append(backBar());
    var frame = el("div", { class: "frame" });
    frame.append(questionHeader(data));
    frame.append(questionFacts(data));
    frame.append(questionPosition(data));
    var labels = data.tabs || ["回答", "回答者", "时间"];
    frame.append(tabsBar(labels, tab, function (index) {
      paintQuestion(data, index);
    }));
    var name = labels[tab] || "";
    if (name === "回答者") frame.append(answerersTab(data));
    else if (name === "时间") frame.append(questionTimeTab(data));
    else {
      frame.append(questionAnswersTab(data));
      if ((data.answers || []).length) frame.append(projBarQuestion(data));
    }
    page.append(frame);
    if (data.error) page.append(el("p", { class: "dr-note error" }, "读不到这个问题：" + data.error));
    if ((data.disabled || []).length) page.append(disabledBlock(data.disabled));
    ctx().app.replaceChildren(page);
    lastPageNode = page;
    lastPageKey = questionKey(data.src_id);
  }

  function loadQuestion(path) {
    var match = /^#\/question\/([^/]+)$/.exec(path);
    if (!match) return;
    var srcId = decodeURIComponent(match[1]);
    var key = questionKey(srcId);
    var app = ctx().app;
    if (lastPageKey === key && lastPageNode && app.firstElementChild === lastPageNode) return;
    app.replaceChildren(el("p", { class: "loading" }, "读数中…"));
    lastPageKey = null;
    lastPageNode = null;
    ctx().api(questionUrl(srcId)).then(function (data) {
      paintQuestion(data, 0);
      if (typeof window.scrollTo === "function") window.scrollTo(0, 0);
    }).catch(function (error) {
      app.replaceChildren(el("p", { class: "note error" }, "读数失败：" + error.message));
    });
  }

  /* ------------------------------------------------------------------ 注册 */

  window.SCREENS = window.SCREENS || {};
  window.SCREENS["#/content"] = {
    load: loadContent,
    render: function () {
      return document.getElementById("drawer");
    },
    css: "reader",
  };
  window.SCREENS["#/person"] = {
    load: loadPerson,
    render: function () {
      if (lastPerson) paintPerson(lastPerson, personTab);
      return lastPageNode;
    },
    css: "reader",
  };
  window.SCREENS["#/question"] = {
    load: loadQuestion,
    render: function () {
      if (lastQuestion) paintQuestion(lastQuestion, questionTab);
      return lastPageNode;
    },
    css: "reader",
  };
})();
