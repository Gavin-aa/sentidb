/* 导入 / 导出 · 共用控件（一处定义，四处同一套）
 *
 * 事实标准 = 稿子 `docs/design/mockups/21-prototype-v7-io.html`
 * L546-607 的规格段 + L608-875 的 `XIO` 实现；DOM 以**总库（`#/mainlib`）改造前
 * 真正渲染出来的那一份**为准（见 `docs/reviews/2026-11-18-xio.md`）。
 *
 * 导出的三项永远一样：三件套 / 仅数据 / 复制命令；点开只弹确认浮层，不真下载。
 * 导入只在「要一批键」的输入处长出来，逐行预检。
 *
 * 用法：
 *   XIO.exportSpan({ what, n, total, commit, command })   → <span class="xio">导出 ▾
 *   XIO.importSpan({ key, has, face })                    → <span class="xio">导入名单
 *
 * 挂载点作用域：每条 `.xio*` 规则都带屏作用域前缀（`.mainlib` / `.reader-page`），
 * 所以浮层挂在**触发按钮所在的那张屏的根**里，而不是 `document.body`——挂 body 会
 * 一条规则都匹配不到（实测菜单变成页面底部一个裸块）。`position:fixed` 仍相对视口，
 * 像素与稿子一致。
 */
(function () {
  "use strict";

  function h(tag, attrs) {
    var node = document.createElement(tag);
    for (var key in attrs || {}) {
      if (!Object.prototype.hasOwnProperty.call(attrs, key)) continue;
      var value = attrs[key];
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = String(value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (var index = 2; index < arguments.length; index += 1) add(node, arguments[index]);
    return node;
  }

  function add(node, child) {
    if (child === null || child === undefined || child === false) return;
    if (Array.isArray(child)) {
      for (var index = 0; index < child.length; index += 1) add(node, child[index]);
      return;
    }
    if (typeof child === "string" || typeof child === "number") {
      node.appendChild(document.createTextNode(String(child)));
      return;
    }
    node.appendChild(child);
  }

  /* 稿子 L609-613：菜单三项，文案与顺序逐字。 */
  var MENU = [
    ["pack", "三件套（数据 + 变量字典 + 出处）"],
    ["data", "仅数据（CSV / JSONL）"],
    ["cmd", "复制命令"]
  ];

  var STATE = { trig: null, kind: null, commit: "", n: "", total: "", cmd: "", what: "",
                spec: {}, format: "csv" };

  /* 库路径：页面后面那个服务是用 `mm-ui --store … --app-db …` 起的，这两条**不在
     任何一次 `/api/*` 的业务载荷里**（`summary.store_id` 只有 sha256 前缀；只有
     落地页的 `info.store` 有，人页 / 问题页 / 抽屉不取落地页）。所以在这里定一次，
     换库只改这两行；拼命令的**其余每个参数都来自载荷**（kind / where 的主码 / limit
     的条数 / 制品名）。
     —— 这是**兜底**：载荷一旦给了 `store` / `app_db`（`/api/workspace|person|question|
     content` 的顶层字段），就用载荷那份，见 `storePaths()`。 */
  var FALLBACK_STORE = "_scratch/zone500bge/mm";
  var FALLBACK_APP_DB = "_scratch/zone500bge/app.db";

  /** 库路径：① 载荷给的最优先；② 载荷没有才退回上面那两条常量；
   *  ③ 两样都没有 ⇒ `null`（**不许猜一条路径**——猜出来的命令跑不了，比灰着更坏）。 */
  function storePaths(opts) {
    var options = opts || {};
    if (options.store && options.app_db) {
      return { store: String(options.store), app_db: String(options.app_db) };
    }
    var known = window.XIO || {};
    if (known.STORE && known.APP_DB) {
      return { store: String(known.STORE), app_db: String(known.APP_DB) };
    }
    return null;
  }

  /* 带空格的路径要引起来（Windows 上很常见），否则 `--store` 会被拆成两截。 */
  function quoted(path) {
    return /[\s"]/.test(path) ? '"' + path.replace(/"/g, '\\"') + '"' : path;
  }

  /** 「复制命令」里那两步真链（跑得通、有产物，实测见
   *  `docs/reviews/2026-11-18-xio.md` §2.4）：
   *    ① `mm-relational … --into NAME`：取数落成制品 `<store>/.results/NAME.jsonl`
   *    ② `mm-export … --from NAME`：把制品交付成三件套（数据 + 变量字典 + 出处）
   *  `relArgs` 是这一次取数的真条件（kind / where / limit），`name` 是制品名，
   *  `opts` 是载荷里的 `store` / `app_db`。拿不到库路径 ⇒ 返回 **空串**
   *  （调用方据此把「复制命令」灰掉并写 `(未知库路径)`，不拼一条猜的命令）。 */
  function chain(relArgs, name, opts) {
    var paths = storePaths(opts);
    if (!paths) return "";
    var head = "--store " + quoted(paths.store) + " --app-db " + quoted(paths.app_db);
    return "mm-relational " + head + " " + relArgs + " --into " + name + " --force\n"
      + "mm-export " + head + " --out ./.exports --from " + name
      + " --format csv --bundle full --force";
  }

  /** 浮层宿主：离按钮最近的屏根（`.mainlib` / `.reader-page`）。
   *  内容抽屉是 `body` 上的覆盖层，它自己不是屏根——抽屉里那颗导出仍挂在
   *  底下那张 `.reader-page` 上（同一套 `.reader-page .xio*` 规则照得上）。 */
  function hostFor(trig) {
    var node = trig;
    while (node && node.nodeType === 1) {
      if (node.classList
          && (node.classList.contains("mainlib") || node.classList.contains("reader-page"))) {
        return node;
      }
      node = node.parentElement;
    }
    var found = document.querySelector(".mainlib") || document.querySelector(".reader-page");
    return found || document.body;
  }

  function close() {
    ["xio-menu", "xio-dlg", "xio-mask"].forEach(function (id) {
      var node = document.getElementById(id);
      if (node && node.parentNode) node.parentNode.removeChild(node);
    });
    if (STATE.trig && STATE.trig.classList) STATE.trig.classList.remove("on");
    STATE.trig = null;
  }

  function mask(host, dim) {
    var node = h("div", { id: "xio-mask", class: "xio-mask" + (dim ? " dim" : "") });
    host.appendChild(node);
    return node;
  }

  function placeMenu(box, host, trig) {
    host.appendChild(box);
    var rect = trig.getBoundingClientRect();
    var width = box.offsetWidth || 252;
    var height = box.offsetHeight || 100;
    var left = Math.max(10, Math.min(rect.right - width, window.innerWidth - width - 10));
    var top = rect.bottom + 5;
    if (top + height > window.innerHeight - 10) top = Math.max(10, rect.top - height - 5);
    box.style.left = Math.round(left) + "px";
    box.style.top = Math.round(top) + "px";
  }

  function centerBox(box, host) {
    host.appendChild(box);
    var width = box.offsetWidth || 404;
    var height = box.offsetHeight || 260;
    var left = Math.round(Math.max(10, (window.innerWidth - width) / 2));
    var top = Math.round(Math.max(10, Math.min((window.innerHeight - height) / 2,
      window.innerHeight - height - 10)));
    box.style.left = left + "px";
    box.style.top = top + "px";
  }

  /* ---------------------------------------------------------------- 全站反馈层
   *
   * `window.FEEDBACK`（`static/feedback.js`，设计见 `docs/21` §3）。**每一处调用都允许
   * 它不在**：反馈层是新增文件，缺了它按钮要能点、导出要能跑；没有它就静静少一条提示，
   * 不抛错（与 `app.js` 里 `SCREEN_CTX.feedback` 的契约同一句）。
   *
   * 加载条**不在这里造**：它已经拦 `window.fetch` 全站生效（`feedback.js:121-144`），
   * 导出这次 POST 自然会亮条——再造一条就是第二条进度条（`docs/21` §2.4 明令禁止）。
   */
  function fbLayer() {
    var known = window.FEEDBACK;
    if (known) return known;
    /* 没有 `window.FEEDBACK` 时才走 `ctx().feedback`（屏的上下文）；`ctx` 本身可能
       不存在、也可能在没有登录态时抛，所以既 `typeof` 检查又包 try。 */
    if (typeof ctx !== "function") return null;
    try {
      var here = ctx();
      return (here && here.feedback) || null;
    } catch (error) {
      return null;
    }
  }

  /** 轻量提示（B 级）：≤30 汉字、1.5 s 自消。返回"有没有真弹出去"，便于验证。 */
  function say(text, kind) {
    var layer = fbLayer();
    if (!layer || typeof layer.toast !== "function") return false;
    layer.toast(text, kind);
    return true;
  }

  /** 结果框（C 级）：`commands` 只放**服务端回显**的命令，前端不拼。 */
  function showResult(opts) {
    var layer = fbLayer();
    if (!layer || typeof layer.result !== "function") return false;
    layer.result(opts);
    return true;
  }

  /** 一次调用里"真跑过的命令"，**按服务端字段名取，一条都不在这里拼**：
   *  `commands`（`server.py` 的 `_record_command` 回显）/ `argv`（`/api/crawl` 那种）/
   *  `command`（单条）/ `steps`（`exporting.py:179`、`:194` 的 `" ".join(argv)`，
   *  今天 `/api/export` **就在回这个**）。全都取不到 ⇒ 交 `[]`，宁可不显示命令，
   *  也不在前端编一条"应该跑了什么"。 */
  function commandsOf(result) {
    var payload = result || {};
    var picked = payload.commands || payload.argv || payload.command || payload.steps || [];
    if (typeof picked === "string") picked = [picked];
    if (!Array.isArray(picked)) picked = [];
    return picked.map(function (one) {
      if (typeof one === "string") return one;
      if (Array.isArray(one)) return one.join(" ");
      return String(one);
    }).filter(function (one) { return one; });
  }

  /** ≤2 行摘要：结果框正文就两行（`docs/21` §3.1），第 3 行起没有意义。 */
  function brief(text, maxChars) {
    var lines = String(text === undefined || text === null ? "" : text)
      .replace(/\r/g, "").split("\n")
      .map(function (one) { return one.replace(/^[\s]+|[\s]+$/g, ""); })
      .filter(function (one) { return one; });
    var out = lines.slice(0, 2).join("\n");
    var limit = maxChars || 150;
    if (out.length > limit) out = out.slice(0, limit - 1) + "…";
    return out;
  }

  /* ---------------------------------------------------------------- 两个控件 */

  function exportSpan(opts) {
    var options = opts || {};
    var command = options.command || options.cmd || "";
    var box = h("span", { class: "xio" });
    var button = h("button", { type: "button", class: "xio-btn", "data-xio": "open",
      "data-xio-what": options.what || "结果",
      "data-xio-n": options.n || "",
      "data-xio-total": options.total || "",
      "data-xio-commit": options.commit || "",
      "data-xio-cmd": command,
      text: "导出 ▾" });
    button.setAttribute("data-xio-spec", options.spec ? JSON.stringify(options.spec) : "");
    /* 库路径两样都拿不到 ⇒ 命令那格会是 `(未知库路径)`、「复制命令」灰掉。
       这里在按钮上也写清为什么，免得用户点进去才发现。 */
    if (!command) {
      button.setAttribute("title",
        "这一屏的载荷里没有库路径（store / app_db），拼不出一条跑得通的导出命令："
        + "「复制命令」会显示 (未知库路径) 并灰掉。数据别处照常。");
    }
    add(box, button);
    return box;
  }

  function importSpan(opts) {
    var options = opts || {};
    var box = h("span", { class: "xio" });
    add(box, h("button", { type: "button", class: "xio-btn", "data-xio": "imp",
      "data-xio-key": options.key || "author",
      "data-xio-has": options.has || "",
      "data-xio-for": options.face || "作者",
      text: "导入名单" }));
    return box;
  }

  /* ---------------------------------------------------------------- 导出浮层 */

  /** 这一屏能不能**真导出**：要有这次取数的条件（kinds / where / limit）或一页的 ids。
   *  没有它就只剩「复制命令」那条——那一条永远可用，且它给的是一条真能跑的命令。 */
  function canExport() {
    var spec = STATE.spec || {};
    return Boolean((spec.kinds && spec.kinds.length) || (spec.ids && spec.ids.length));
  }

  function openMenu(trig) {
    close();
    STATE.trig = trig;
    STATE.what = trig.getAttribute("data-xio-what") || "结果";
    STATE.n = trig.getAttribute("data-xio-n") || "0 条";
    STATE.total = trig.getAttribute("data-xio-total") || "";
    STATE.commit = trig.getAttribute("data-xio-commit") || "";
    STATE.cmd = trig.getAttribute("data-xio-cmd") || "";
    /* 「能真导出」的条件是**这一屏的取数条件**：`data-xio-spec` 是 `{kinds, where,
       limit}` 或 `{ids}`（mainlib 给前者，别处暂时只给 `cmd`）。没有 spec ⇒
       三件套/仅数据那两个选项灰掉并写明原因，不画一颗点了会说"已导出"的假按钮。 */
    try {
      STATE.spec = JSON.parse(trig.getAttribute("data-xio-spec") || "{}") || {};
    } catch (error) { STATE.spec = {}; }
    if (trig.classList) trig.classList.add("on");
    var host = hostFor(trig);
    mask(host, false);
    var menu = h("div", { id: "xio-menu", class: "xio-menu" });
    MENU.forEach(function (pair) {
      var item = h("button", { type: "button", "data-xio": "pick", "data-xio-k": pair[0],
        text: pair[1] });
      if (pair[0] !== "cmd" && !canExport()) {
        item.setAttribute("disabled", "disabled");
        item.setAttribute("title",
          "这一屏的载荷里没有这次取数的条件（kinds / where / limit），导不了「你看到的这些行」。"
          + "「复制命令」那条仍然可用：它给你的是一条能跑的两步命令。");
      }
      add(menu, item);
    });
    placeMenu(menu, host, trig);
  }

  function openDialog(kind) {
    var trig = STATE.trig;
    close();
    if (!trig) return;
    STATE.trig = trig;
    STATE.kind = kind;
    if (trig.classList) trig.classList.add("on");
    var host = hostFor(trig);
    mask(host, true);
    var label = "";
    MENU.forEach(function (pair) { if (pair[0] === kind) label = pair[1]; });
    var dialog = h("div", { id: "xio-dlg", class: "xio-dlg" });
    add(dialog, [h("h4", { text: "导出确认" }),
      h("div", { class: "xio-sub", text: label })]);
    var kv = h("div", { class: "xio-kv" });
    if (kind === "cmd") {
      add(kv, [h("div", {}, [h("i", { text: "会导出" }),
        h("span", { text: "一行能复现这次导出的命令，直接进剪贴板" })]),
      h("div", {}, [h("i", { text: "多少条" }),
        h("span", {}, [h("b", { text: STATE.n }),
          STATE.total ? "（" + STATE.total + "）" : ""])])]);
    } else {
      add(kv, [h("div", {}, [h("i", { text: "会导出" }),
        h("span", { text: STATE.what + "，"
          + (kind === "pack" ? "数据 + 变量字典 + 出处，三个文件"
            : "只有数据，CSV 或 JSONL 二选一") })]),
      h("div", {}, [h("i", { text: "多少条" }),
        h("span", {}, [h("b", { text: STATE.n }),
          STATE.total ? "（" + STATE.total + "）" : ""])])]);
    }
    add(dialog, kv);
    if (kind === "cmd") {
      /* 拿不到库路径时**不编命令**：命令那格写 `(未知库路径)`，「复制命令」灰掉。 */
      if (STATE.cmd) {
        add(dialog, h("pre", { text: STATE.cmd }));
      } else {
        add(dialog, h("pre", { text: "(未知库路径)" }));
      }
    }
    /* 「钉在提交」只在**载荷真的给了提交号**时才画：人页 / 抽屉给 `observed_version`，
       问题页的载荷没有版本账，就不画这一格——不编一个提交号出来。 */
    if (STATE.commit) {
      var pin = h("div", { class: "xio-pin" });
      add(pin, ["钉在提交 ", h("b", { text: STATE.commit }),
        "　·　导出件凭这个提交能复现同一份"]);
      add(dialog, pin);
    }
    var foot = h("div", { class: "xio-foot" });
    var go = h("button", { type: "button", class: "xio-b go",
      "data-xio": kind === "cmd" ? "copy" : "go",
      text: kind === "cmd" ? "复制命令" : "开始导出" });
    if (kind === "cmd" && !STATE.cmd) {
      /* 没有库路径就没有命令：这一颗灰掉，并写清卡在哪（不画一颗点了会复制空串的按钮）。 */
      go.setAttribute("disabled", "disabled");
      go.setAttribute("title",
        "没有库路径：这一屏的载荷里没有 store / app_db，拼不出能跑的 "
        + "`mm-relational … --into …` 与 `mm-export … --from …`，所以不给复制。");
    }
    if (kind !== "cmd" && !canExport()) {
      go.setAttribute("disabled", "disabled");
      go.setAttribute("title", "这一屏没有这次取数的条件（kinds / ids），导不了。");
    }
    /* 真导出要选**数据文件形态**：CSV（带 BOM，Excel 不乱码）或 JSONL（null/缺键/空串分得开）。
       从前这一行写的是「演示 · 不会真的下载文件」—— 现在那句话不成立了，换成它写哪儿。 */
    var hint = kind === "cmd"
      ? h("span", { class: "xio-hint", text: "只给命令，不落文件" })
      : h("span", { class: "xio-hint", text: "写进 <库的父目录>/exports，不动库" });
    var controls = [hint, h("button", { type: "button", class: "xio-b",
      "data-xio": "close", text: "取消" }), go];
    if (kind !== "cmd") {
      var picker = h("select", { class: "xio-fmt", "data-xio": "format" });
      [["csv", "CSV"], ["jsonl", "JSONL"]].forEach(function (pair) {
        var option = document.createElement("option");
        option.setAttribute("value", pair[0]);
        option.textContent = pair[1];
        picker.appendChild(option);
      });
      controls.unshift(picker);
    }
    add(foot, controls);
    add(dialog, foot);
    centerBox(dialog, host);
  }

  function copyText(text, done) {
    var copied = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text);
        copied = true;
      }
    } catch (error) { copied = false; }
    if (copied) { done(); return; }
    try {
      var area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.left = "-9999px";
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      document.body.removeChild(area);
      done();
    } catch (error) { done(); }
  }

  /** **真导出**：把"这一屏这次取数"POST 给 `/api/export`，让它落三件套。
   *
   *  这一层是研究台**唯一的写动作**（见 `src/sentidb/ui/exporting.py` 的模块 docstring）。
   *  准则有三条：① 不在前端算任何数（条件原样交给后端，后端交给 CLI）；
   *  ② 结果里每个文件都来自响应里的 `files`（名字 + 字节 + sha256），不编；
   *  ③ 失败就把 `error` 原样显示 —— 从前这里写的是「已导出 N 条 · 演示未落文件」，
   *  那句话在什么都没落的情况下说了"已导出"，已删。 */
  function finishExport() {
    var dialog = document.getElementById("xio-dlg");
    if (!dialog) return;
    var foot = dialog.querySelector(".xio-foot");
    var kind = STATE.kind;
    var body = {};
    var spec = STATE.spec || {};
    if (spec.kinds && spec.kinds.length) {
      body.kinds = spec.kinds;
      if (spec.where) body.where = spec.where;
      if (spec.limit) body.limit = spec.limit;
      if (spec.workspace) body.workspace = spec.workspace;
    } else if (spec.ids && spec.ids.length) {
      body.ids = spec.ids;
    } else {
      foot.textContent = "";
      add(foot, [h("span", { class: "xio-hint", style: "color:#8E3B2C",
        text: "这一屏没有导出条件（kinds / ids），导不了" }),
      h("button", { type: "button", class: "xio-b", "data-xio": "close", text: "关闭" })]);
      say("这一屏没有导出条件，导不了", "bad");
      return;
    }
    body.bundle = kind === "pack" ? "full" : "data";
    var picker = dialog.querySelector("select[data-xio='format']");
    body.format = picker ? picker.value : (STATE.format || "csv");
    foot.textContent = "";
    add(foot, [h("span", { class: "xio-hint", text: "正在导出…" })]);

    fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    }).then(function (response) { return response.json(); }).then(function (result) {
      var done = h("div", { class: "xio-kv" });
      if (result.ok !== true) {
        add(done, [h("div", {}, [h("i", { text: "没有导出" }),
          h("span", { text: String(result.error || ("退出码 " + result.code)) })]),
        h("div", {}, [h("i", { text: "试过的命令" }),
          h("span", { text: (result.steps || []).join("  ⏎  ") || "—" })])]);
      } else {
        add(done, [h("div", {}, [h("i", { text: "落在" }),
          h("span", { text: result.dir || "—" })]),
        h("div", {}, [h("i", { text: "文件" }),
          h("span", { text: (result.files || []).map(function (one) {
            return one.name + "（" + one.bytes + " B）";
          }).join("　") })])]);
        /* 出处：**库身份在 `manifest.store.{store_id, head}` 里**，不在顶层。
           第一版读的是 `manifest.store_id`／`manifest.head`，于是永远读不到，还把
           "三件套"误报成"这次是 --bundle data"（2026-11-19 在浏览器里点出来的）。 */
        var manifest = result.manifest || {};
        var info = manifest.store || {};
        var counts = manifest.counts || {};
        var sid = info.store_id || "";
        var head = (info.head === undefined || info.head === null) ? null : info.head;
        var origin;
        if (sid) {
          origin = "库 " + String(sid) + (head === null ? "" : " · 第 " + head + " 版")
            + (counts.rows === undefined || counts.rows === null ? "" : " · " + counts.rows + " 行");
        } else if (result.bundle === "data") {
          origin = "这次是仅数据（--bundle data）：按设计不带变量字典与出处";
        } else {
          origin = "出处件已生成（目录里的 manifest），这次没读到它的库身份字段";
        }
        add(done, [h("div", {}, [h("i", { text: "出处" }), h("span", { text: origin })])]);
      }
      var holder = dialog.querySelector(".xio-kv");
      if (holder && holder.parentNode) { holder.parentNode.replaceChild(done, holder); }
      else { dialog.appendChild(done); }
      foot.textContent = "";
      add(foot, [h("span", { class: "xio-hint",
        style: result.ok === true ? "color:#2C5D4F" : "color:#8E3B2C",
        text: result.ok === true ? "文件已经落在上面那个目录" : "这次没有落任何文件" }),
      h("button", { type: "button", class: "xio-b", "data-xio": "close", text: "关闭" })]);
      /* 浮层里这几行是"回头看"的持久面，**再弹一次结果框**是给"点完就走"的人看的
         （`docs/21` §3.1：结果句 1 行 + 命令 `pre` + 下一步 1 行）。
         `commands` 只放服务端回显（见 `commandsOf`），前端**不拼**命令；
         关闭结果框后焦点回到浮层那颗「关闭」，浮层本身不关——里面的字还在。 */
      var doneClose = foot.querySelector("[data-xio='close']");
      if (result.ok === true) {
        showResult({
          title: "导出 " + (STATE.what || "结果"),
          ok: true,
          text: brief("落在 " + (result.dir || "—") + "\n"
            + (result.files || []).length + " 个文件 · " + origin),
          commands: commandsOf(result),
          invoker: doneClose
        });
      } else {
        showResult({
          title: "导出 " + (STATE.what || "结果"),
          ok: false,
          /* 失败时正文 = 退出码 + `stderr` 摘要（`exporting.py:184-195` 把 CLI 的
             out+err 合成 `error` 交回来；这里只裁成两行，不改一个字）。 */
          text: brief("退出码 " + (result.code === undefined ? "?" : result.code)
            + " · " + String(result.error || "这次没有落任何文件")),
          commands: commandsOf(result),
          invoker: doneClose
        });
      }
    }).catch(function (error) {
      foot.textContent = "";
      add(foot, [h("span", { class: "xio-hint", style: "color:#8E3B2C",
        text: "请求没发出去：" + String(error) }),
      h("button", { type: "button", class: "xio-b", "data-xio": "close", text: "关闭" })]);
      /* 连响应都没有：同样是"导出失败"，一样弹结果框（没有命令可回显 ⇒ `[]`）。 */
      showResult({
        title: "导出 " + (STATE.what || "结果"),
        ok: false,
        text: brief("请求没发出去（网络 / 服务不在）：" + String(error)),
        commands: [],
        invoker: foot.querySelector("[data-xio='close']")
      });
    });
  }

  function copyExportCommand() {
    var dialog = document.getElementById("xio-dlg");
    if (!dialog) return;
    var pre = dialog.querySelector("pre");
    var text = pre ? pre.textContent : "";
    var foot = dialog.querySelector(".xio-foot");
    copyText(text, function () {
      foot.textContent = "";
      add(foot, [h("span", { class: "xio-hint", style: "color:#2C5D4F",
        text: "命令已复制 · 只复制，不落文件" }),
      h("button", { type: "button", class: "xio-b", "data-xio": "close", text: "关闭" })]);
      /* 轻量提示（≤30 字）走 toast，浮层那行留着（`docs/21` §3.1：B 级 1.5 s 自消）。 */
      say("命令已复制");
    });
  }

  /* ---------------------------------------------------------------- 导入浮层 */

  var IMPORT_SAMPLE = "张三\n李四\n王小波\n陈丹青\n刘瑜\n许知远\n梁文道\n周濂\n刘擎\n罗翔\n张鸣\nzhang@san";

  function precheck(text, has) {
    var known = String(has || "").split(",").map(function (one) {
      return one.replace(/^\s+|\s+$/g, "");
    }).filter(function (one) { return one; });
    var lines = String(text || "").split(/\r?\n/);
    var seen = {};
    var out = { rows: 0, ok: 0, has: 0, bad: 0 };
    var pattern = /^[\u4e00-\u9fa5A-Za-z0-9_\-·.()（） ]{2,40}$/;
    for (var index = 0; index < lines.length; index += 1) {
      var one = lines[index].replace(/^\s+|\s+$/g, "").replace(/^["']|["']$/g, "");
      if (!one) continue;
      out.rows += 1;
      if (!pattern.test(one)) { out.bad += 1; continue; }
      if (seen[one] || known.indexOf(one) >= 0) { out.has += 1; continue; }
      seen[one] = 1; out.ok += 1;
    }
    return out;
  }

  function preText(result) {
    var node = h("span");
    add(node, [h("b", { text: String(result.rows) }), " 行 · ",
      h("b", { text: String(result.ok) }), " 行认得 · ",
      h("b", { text: String(result.has) }), " 行库里已有 · ",
      h("b", { text: String(result.bad) }), " 行格式错"]);
    return node;
  }

  function openImport(trig) {
    var known = trig.getAttribute("data-xio-has") || "";
    var face = trig.getAttribute("data-xio-for") || "作者";
    close();
    STATE.trig = trig;
    STATE.kind = "import";
    var host = hostFor(trig);
    mask(host, true);
    var result = precheck(IMPORT_SAMPLE, known);
    var dialog = h("div", { id: "xio-dlg", class: "xio-dlg" });
    add(dialog, [h("h4", { text: "导入名单" }),
      h("div", { class: "xio-sub", text: face + " · 一批键" })]);
    var area = h("textarea", { id: "xio-ta", spellcheck: "false", placeholder: "一行一个" });
    area.value = IMPORT_SAMPLE;
    add(dialog, [h("div", { class: "xio-ent" }, [h("span", { text: "粘贴" }), area]),
      h("div", { class: "xio-ent" }, [h("span", { text: "选文件" }),
        h("input", { type: "file", id: "xio-file",
          accept: ".csv,.txt,text/csv,text/plain" })])]);
    var line = h("div", { class: "xio-line", id: "xio-pre" });
    add(line, preText(result));
    add(dialog, line);
    var ok = h("button", { type: "button", class: "xio-b go", "data-xio": "import",
      id: "xio-ok", text: "导入这 " + result.ok + " 行" });
    add(dialog, h("div", { class: "xio-foot" }, [
      h("span", { class: "xio-hint", text: "演示 · 不联网，不落文件" }),
      h("button", { type: "button", class: "xio-b", "data-xio": "close", text: "取消" }), ok]));
    centerBox(dialog, host);

    function sync() {
      var state = precheck(area.value, known);
      line.textContent = "";
      add(line, preText(state));
      ok.textContent = "导入这 " + state.ok + " 行";
      if (state.ok) ok.removeAttribute("disabled"); else ok.setAttribute("disabled", "disabled");
    }
    area.addEventListener("input", sync);
    sync();
  }

  function finishImport() {
    var dialog = document.getElementById("xio-dlg");
    if (!dialog) return;
    var area = dialog.querySelector("#xio-ta");
    var trig = STATE.trig;
    var result = precheck(area ? area.value : "", trig ? trig.getAttribute("data-xio-has") : "");
    var text = "已导入 " + result.ok + " 行 · 已在库里 " + result.has + " 行跳过 · 格式错 "
      + result.bad + " 行跳过";
    close();
    if (!trig || !trig.parentNode) return;
    var box = trig.parentNode.parentNode || trig.parentNode;
    var note = box.querySelector ? box.querySelector(".xio-pre") : null;
    if (!note && box.appendChild) {
      note = h("span", { class: "xio-pre" });
      box.appendChild(note);
    }
    if (note) note.textContent = text;
  }

  /* ---------------------------------------------------------------- 事件 */

  function handle(node) {
    var action = node.getAttribute("data-xio");
    if (action === "open") { openMenu(node); return; }
    if (action === "imp") { openImport(node); return; }
    if (action === "pick") { openDialog(node.getAttribute("data-xio-k")); return; }
    if (action === "close") { close(); return; }
    if (action === "go") { finishExport(); return; }
    if (action === "copy") { copyExportCommand(); return; }
    if (action === "import") { finishImport(); return; }
  }

  /* 稿子 L848-863：**一处** document 级 capture 监听，四处同一套。
     只接管本组件画出来的控件（`[data-xio]`）；别的屏自己那套没有这个属性，
     不会被这里抢走。 */
  document.addEventListener("click", function (event) {
    var target = event.target;
    var node = target && target.closest ? target.closest("[data-xio]") : null;
    if (node) {
      event.preventDefault();
      event.stopPropagation();
      handle(node);
      return;
    }
    if (target && target.id === "xio-mask" && STATE.trig) {
      event.preventDefault();
      close();
    }
  }, true);

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" && event.keyCode !== 27) return;
    /* 浮层开着时 Esc **只关浮层**，不惊动页面的「回仪表盘」（稿子 L865-872）。 */
    if (!STATE.trig && !document.getElementById("xio-dlg")) return;
    event.preventDefault();
    event.stopPropagation();
    close();
  }, true);

  window.XIO = {
    MENU: MENU,
    /* 兜底库路径（载荷没有 `store` / `app_db` 时才用；置空 ⇒ 命令那格写
       `(未知库路径)`、复制按钮灰掉）。 */
    STORE: FALLBACK_STORE,
    APP_DB: FALLBACK_APP_DB,
    chain: chain,
    storePaths: storePaths,
    exportSpan: exportSpan,
    importSpan: importSpan,
    close: close,
    precheck: precheck
  };
})();
