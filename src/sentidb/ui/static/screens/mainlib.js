/* 总库（`#/mainlib`）—— 照 `docs/design/mockups/20-mainlib-v7-io.html` 复刻。
 *
 * ## 这份文件怎么读
 *
 * 稿子是**一份完整可交互原型**（DOM + CSS + 一套 `Q`/`S` 状态机 + `runAct`）。复刻 =
 * 三件事同时对齐：**DOM 结构**（类名、嵌套、文案）、**CSS 值**（`mainlib.css` 由稿子
 * 机械生成）、**交互状态机**（`Q` = 查询定义、`S` = 视图状态，以及 31 个 `data-act`）。
 * 所以这里**逐块照稿子重写**，不另设计一层。
 *
 * ## 与稿子唯一的差别：数据是真的
 *
 * 稿子里的数字是假的（`TOTAL=486213`、`AUTHORS` 是十个假名字），这里每个数字都来自
 * `GET /api/mainlib`（背后是 `mm-* --json`）。因此：
 *
 * 1. **一次请求给全**（四块图 + 构成条 + 结果行是同一屏同一时刻的读数）；
 * 2. 改条件时只有"变了的那条命令"会重跑（服务端 `run()` 按 argv 缓存）；
 * 3. 稿子 `hitCount()` 那种**同步**命中数在真实现里不存在：命中数是服务端算的，
 *    所以 `liveUpdate()` 是"发一次请求 → 只回填读数，不重建面板"（保住焦点）。
 *
 * ## 稿子自相矛盾 / 死按钮的两处处理（审计 §5）
 *
 * - 稿子页头写 `486,213`、`band-cap` 写 `486,209` ⇒ 这里统一取 `mm-info` 的真值，
 *   页面上**只有一个数**，不存在两个数打架。
 * - 底部「加入我的区」稿子里**没有绑事件**，而项目有一条"假按钮要禁用并写原因"
 *   的纪律（`app.js:5-6`；`docs/21` §8.2 把这一条记成缺陷）⇒ 本轮**禁用**它，
 *   `title` 与旁边一行小字都写明缺口（`mm-ws-add` 只在区屏有入口），不接假实现。
 */
(function () {
  "use strict";

  var CTX = window.SCREEN_CTX;
  var MONO = 'ui-monospace, "SF Mono", "JetBrains Mono", Consolas, monospace';

  /* ================================================================ 状态 */
  /* 状态定义与稿子 `Q` / `S` 一一对应（查询定义 / 视图状态），只是多了几个
     服务端回传的读数（hit / groups / rows…），因为命中数不再能本地算。 */
  var Q = {
    open: false,
    classes: [],
    rows: [],
    orGrp: null,
    compute: "none",
    groupBy: "author",
    measure: "count",
    showCmd: true,
    copied: false,
    picker: null,
    random: false,
    queried: false,
    limit: 50,
    offset: 0,
    openRow: null,
    admin: false,
    tip: null
  };

  /* 稿子 `S`：视图状态 */
  var S = { limit: 50, queried: false, random: false, openRow: null };

  var D = null;          // 最近一次载荷
  var REFS = {};         // 渲染时抓住的"要打补丁的节点"（liveUpdate 不重建面板）
  var flashUntil = 0;
  var rowSeq = 10;
  var requestSeq = 0;
  var pending = false;
  var loadGeneration = null;    // 这次装载的代际号（app.js 传给 `load` 的第三个参数）

  /* ================================================================ 小工具 */

  function fmt(value) {
    if (value === null || value === undefined) return "—";
    if (typeof value === "number" && isFinite(value)) {
      return String(Math.round(value)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    }
    return String(value);
  }

  function pad2(n) { return n < 10 ? "0" + n : "" + n; }
  /** 观测时间是 `YYYY-MM-DD HH:MM`；稿子那里只写到**日**。 */
  function dateOnly(text) {
    var value = String(text === null || text === undefined ? "" : text);
    return value ? value.slice(0, 10) : "—";
  }
  function clamp(v, a, b) { return v < a ? a : (v > b ? b : v); }
  function esc(text) {
    return String(text === null || text === undefined ? "" : text)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /* DOM 构建：稿子是 `innerHTML` 字符串，这里必须用**节点**——
   * `tests/js/dom_stub.js` 只实现了节点 API（没有 innerHTML 解析），而
   * `test_the_mainlib_route_renders_the_mockup_blocks` 靠它读渲染出来的文字。
   * 用字符串拼的话测试读到的是空页面（绿得假）。 */
  function h(tag, attrs) {
    var node = document.createElement(tag);
    var key;
    for (key in attrs || {}) {
      if (!Object.prototype.hasOwnProperty.call(attrs, key)) continue;
      var value = attrs[key];
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = String(value);
      else if (key === "dataset") {
        node.dataset = node.dataset || {};
        for (var name in value) node.dataset[name] = value[name];
      } else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (var index = 2; index < arguments.length; index += 1) {
      add(node, arguments[index]);
    }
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

  function svg(tag, attrs, children) {
    var node = document.createElementNS
      ? document.createElementNS("http://www.w3.org/2000/svg", tag) : h(tag);
    for (var key in attrs || {}) {
      if (!Object.prototype.hasOwnProperty.call(attrs, key)) continue;
      if (attrs[key] === null || attrs[key] === undefined) continue;
      node.setAttribute(key, String(attrs[key]));
    }
    for (var index = 0; index < (children || []).length; index += 1) {
      node.appendChild(children[index]);
    }
    return node;
  }

  function sline(attrs) { return svg("line", attrs, []); }
  function spath(attrs) { return svg("path", attrs, []); }

  /* ================================================================ 从载荷派生常量 */

  function compose() { return (D && D.dash && D.dash.compose) || {}; }
  function types() { return compose().segments || []; }
  function kinds() { return (D && D.query && D.query.kinds) || []; }
  /** **内容五类**：面板勾选条 / 分面 / 「全部五类」的计数都只认它们。
   *  `query.kinds` 是"这个库有哪些 kind"，里面还有 `user`（人不是内容）。 */
  function contentKinds() {
    return types().map(function (one) { return one.key; });
  }
  function typeBy(key) {
    var all = types();
    for (var index = 0; index < all.length; index += 1) {
      if (all[index].key === key) return all[index];
    }
    return { key: key, label: key, cls: "", color: "#C0B8A8", count: 0 };
  }
  function summary() { return (D && D.summary) || {}; }
  function dash() { return (D && D.dash) || {}; }
  function query() { return (D && D.query) || {}; }
  function groups() { return Number(query().groups) || 0; }

  function classBase() {
    var total = 0;
    var all = types();
    for (var index = 0; index < all.length; index += 1) {
      if (Q.classes.indexOf(all[index].key) >= 0) total += Number(all[index].count) || 0;
    }
    return total || 1;
  }

  function months() { return (dash().time && dash().time.months) || []; }
  function monthDen() { return Math.max(1, months().length - 1); }
  function yTop() {
    var top = Number(dash().time && dash().time.max) || 1;
    // 取一个"好读"的顶：向上取到 1 / 2 / 5 × 10^k
    var power = Math.pow(10, Math.floor(Math.log(top) / Math.LN10));
    var scaled = top / power;
    var nice = scaled <= 1 ? 1 : scaled <= 2 ? 2 : scaled <= 5 ? 5 : 10;
    return Math.ceil(nice * power);
  }
  function observedIndex() {
    var list = months();
    if (!list.length) return 0;
    var last = list[list.length - 1].ym;
    var observed = (dash().time && dash().time.observed_at) || "";
    var match = /(\d{4})-(\d{2})/.exec(observed || "");
    if (!match) return list.length - 1 + 1.25;
    var first = list[0].ym;
    var index = (Number(match[1]) - Number(first.slice(0, 4))) * 12
      + (Number(match[2]) - Number(first.slice(5, 7)));
    return clamp(index, list.length - 1, list.length - 1 + 1.25);
  }

  /* 观测那一格只有三个事实：时间 / 总量 / 观测次数。**tip 的两处都从这里取**
     （circle 自己的 `data-tip` 与 band 区的悬停读数），不各拼一份。 */
  function observedReading() {
    var time = dash().time || {};
    return {
      date: (time.observed_at || "—").slice(0, 10),
      total: time.total,
      commits: time.commits ? time.commits.length : 0
    };
  }

  /* ================================================================ 命令行 / 条件编译 */

  var GROUP_LABEL = { author: "作者", year: "年份", kind: "类型" };
  var OP_LABEL = { in: "是其中之一", notin: "不是其中之一", is: "是", isnot: "不是",
                   any: "不限", between: "区间", dateBetween: "在…之间", before: "早于",
                   after: "晚于" };
  var TIERS = ["议题", "人群", "时间", "规模", "状态"];

  function builder() { return (D && D.builder) || {}; }
  function columns() { return builder().columns || []; }
  function columnOf(name) {
    var list = columns();
    for (var index = 0; index < list.length; index += 1) {
      if (list[index].k === name) return list[index];
    }
    return null;
  }

  /** 这一列在哪些类里存在（`builder.profiles` 来自 `mm-profile`，不是手抄 schema）。 */
  function kindsWithField(field) {
    var profiles = builder().profiles || {};
    return contentKinds().filter(function (key) {
      var columns = profiles[key] || {};
      return columns[field] !== undefined;
    });
  }

  /** 加一条**字段条件**时，把勾选收敛到"真有这一列"的类。
   *
   *  稿子的数据里 `author_id` 对每一类都有（`avail:'all'`），所以勾着全部五类也能查；
   *  真库里 `question` **没有** `author_id`（`mm-profile` 的列清单为证），而 `--where`
   *  是**行条件**、跨类查询要求每一列在每一个 kind 里都有（命令原话）。不收敛的话，
   *  点一下左栏作者分面就会得到一条 `查询失败`。收敛是**看得见的**：类勾选条会少一个。 */
  function narrowForField(field) {
    if (!field) return;
    var keep = kindsWithField(field);
    if (keep.length) Q.classes = keep;
  }

  function mkRow(t) { rowSeq += 1; return { id: "c" + rowSeq, t: t }; }

  function mkField(field) {
    var spec = columnOf(field) || { ops: ["in"], vc: "pickauthor", opts: null };
    var row = mkRow("field");
    row.field = field;
    row.op = spec.ops[0];
    row.vals = []; row.a = ""; row.b = "";
    row.v = spec.vc === "enum" && spec.opts ? spec.opts[0][0] : "1";
    if (spec.vc === "date") { row.op = "dateBetween"; row.a = "2020-01-01"; row.b = "2022-12-31"; }
    return row;
  }

  function mkRel() {
    var row = mkRow("rel");
    var authors = (dash().picker_authors || []);
    row.start = authors.length ? authors[0].id : "";
    row.startName = authors.length ? authors[0].name : "";
    row.hops = 2; row.dir = "out";
    row.expanded = false; row.total = 0; row.busy = false;
    return row;
  }

  function mkSem() {
    var row = mkRow("sem");
    row.seed = "「内卷」是一种低水平的重复与自我消耗";
    row.seedApplied = row.seed;
    row.thr = 0.70; row.from = "";
    return row;
  }

  function allRows() {
    var out = Q.rows.slice();
    if (Q.orGrp) out = out.concat(Q.orGrp.rows);
    return out;
  }
  function findRow(id) {
    var all = allRows();
    for (var index = 0; index < all.length; index += 1) {
      if (all[index].id === id) return all[index];
    }
    return null;
  }
  function delRow(id) {
    var index;
    for (index = 0; index < Q.rows.length; index += 1) {
      if (Q.rows[index].id === id) { Q.rows.splice(index, 1); return; }
    }
    if (Q.orGrp) {
      for (index = 0; index < Q.orGrp.rows.length; index += 1) {
        if (Q.orGrp.rows[index].id === id) {
          Q.orGrp.rows.splice(index, 1);
          if (!Q.orGrp.rows.length) Q.orGrp = null;
          return;
        }
      }
    }
  }

  function hasAnyCond() {
    if (Q.rows.length) return true;
    if (Q.orGrp && Q.orGrp.rows.length) return true;
    if (Q.classes.length !== contentKinds().length) return true;
    if (Q.compute !== "none") return true;
    if (Q.random) return true;
    return false;
  }

  function numCondition(row) {
    var parts = [];
    if (row.a !== "" && row.a !== null) parts.push(row.field + " >= " + row.a);
    if (row.b !== "" && row.b !== null) parts.push(row.field + " <= " + row.b);
    return parts.join(" and ");
  }

  function rowPredicate(row) {
    if (row.t === "rel") {
      if (!row.expanded) return "";
      return 'author_id in graph("' + row.start + '", ' + row.hops + ", " + row.dir + ")";
    }
    if (row.t === "sem") {
      if (!row.seedApplied) return "";
      var seed = row.seedApplied.length > 12
        ? row.seedApplied.slice(0, 12) + "…" : row.seedApplied;
      return 'semantic_sim("' + seed + '") >= ' + Number(row.thr).toFixed(2);
    }
    var spec = columnOf(row.field);
    if (!spec) return "";
    if (spec.vc === "date") return "";
    if (spec.vc === "pickauthor" || spec.vc === "pickquestion") {
      if (!row.vals || !row.vals.length) return "";
      var quote = spec.vc === "pickquestion"
        ? function (v) { return String(v); }
        : function (v) { return "'" + v + "'"; };
      var head = row.vals.slice(0, 4).map(quote).join(", ");
      var tail = row.vals.length > 4 ? ", …" : "";
      return row.field + (row.op === "notin" ? " not in [" : " in [") + head + tail + "]";
    }
    if (spec.vc === "bool") {
      if (row.op === "any") return "";
      return row.field + " = " + (row.op === "isnot" ? "false" : "true");
    }
    if (spec.vc === "enum") {
      if (row.field === "defect_tag") return "";
      return row.field + (row.op === "isnot" ? " != " : " = ") + "'" + row.v + "'";
    }
    if (spec.vc === "num") return numCondition(row);
    return "";
  }

  /* 条件 → 真的参数（服务端按这些参数拼命令）。 */
  function compile() {
    var out = { where: [], since: null, until: null, authors: [], defects: [],
                rel: null, similar: null, threshold: null, user: [] };
    var all = allRows();
    for (var index = 0; index < all.length; index += 1) {
      var row = all[index];
      if (row.t === "sem") {
        if (row.seedApplied) { out.similar = row.seedApplied; out.threshold = Number(row.thr); }
        continue;
      }
      if (row.t === "rel") {
        if (row.expanded && row.start) {
          out.rel = row.start + ":" + row.hops + ":" + row.dir;
        }
        continue;
      }
      var spec = columnOf(row.field);
      if (!spec) continue;
      if (row.field === "created_at") {
        if (row.op === "dateBetween") { out.since = row.a || out.since; out.until = row.b || out.until; }
        else if (row.op === "before") out.until = row.a || out.until;
        else if (row.op === "after") out.since = row.a || out.since;
        continue;
      }
      if (spec.defect) {
        var code = { multiver: "multi_version", novector: "no_vector",
                     dangling: "dangling" }[row.v];
        if (code) out.defects.push(code);
        continue;
      }
      if (spec.user_attr) {
        out.user.push([row.field, row.op, row.v, row.a, row.b].join(":"));
        continue;
      }
      if (row.field === "author_id" && row.vals.length) {
        out.authors = out.authors.concat(row.vals.map(String));
        continue;
      }
      var predicate = rowPredicate(row);
      if (predicate) out.where.push(predicate);
    }
    if (Q.orGrp && Q.orGrp.rows.length) {
      var inner = [];
      for (var each = 0; each < Q.orGrp.rows.length; each += 1) {
        var one = rowPredicate(Q.orGrp.rows[each]);
        if (one) inner.push(one);
      }
      if (inner.length) out.where.push("(" + inner.join(" or ") + ")");
    }
    return out;
  }

  function indexName(compiled) {
    if (compiled && compiled.similar) return "idx-vec-hnsw";
    var all = allRows();
    for (var index = 0; index < all.length; index += 1) {
      if (all[index].t === "field" && all[index].field === "author_id"
          && all[index].vals && all[index].vals.length) return "idx-author";
    }
    return "idx-created_at";
  }

  function cmdString() {
    var selected = Q.classes.length ? Q.classes : contentKinds();
    var compiled = compile();
    var lines = [
      "sentidb query --kind " + selected.join(" "),
      "  --since " + (compiled.since || "*") + " --until " + (compiled.until || "*"),
      '  --where "' + (compiled.where.length ? compiled.where.join(" and ") : "true") + '"'
    ];
    if (Q.compute === "group") lines.push("  --group-by " + Q.groupBy + " --measure " + Q.measure);
    else if (Q.compute === "month") lines.push("  --bucket month --measure " + Q.measure);
    else if (Q.compute === "cluster") lines.push("  --cluster 3-5");
    lines.push("  --index " + indexName(compiled) + " --limit 50");
    return lines.join("\n");
  }

  function barSummary() {
    var all = contentKinds();
    var selected = Q.classes.filter(function (key) { return all.indexOf(key) >= 0; });
    var label = selected.length === all.length ? "全部五类"
      : selected.length ? selected.map(function (key) { return typeBy(key).label; }).join(" ")
      : "没有类";
    var count = Q.rows.length + (Q.orGrp ? Q.orGrp.rows.length : 0);
    var compare = Q.compute === "none" ? "不分组"
      : Q.compute === "group" ? "按" + GROUP_LABEL[Q.groupBy] + "分 · "
        + ({ count: "条数", avgVote: "平均赞", median: "中位数" })[Q.measure]
      : Q.compute === "month" ? "按月分桶" : "聚类 3–5";
    var node = h("span", { class: "qsum" });
    add(node, [h("b", { text: label }),
      h("span", { class: "sep", text: "·" }), h("span", { class: "k", text: "条件" }),
      " ", count ? h("b", { text: String(count) }) : "0", " 条",
      h("span", { class: "sep", text: "·" }), compare,
      h("span", { class: "sep", text: "·" }), h("span", { class: "k", text: "命中" }),
      " ", h("b", { text: fmt(hit()) }), " 条"]);
    return node;
  }

  function hit() { return Number(query().total) || 0; }

  /* 「我的区」= 载荷 `dash.workspaces.items` 里**真有的那个区**（`current` 优先，否则第一个）。
     以前这里写死 `#/workspace/main`：那是 `main` 这个**主工作区**的壳，不是这个库里
     13,910 条的区——点过去标题写「主区」，`members` 读的是另一份数。 */
  function myZone() {
    var items = (dash().workspaces || {}).items || [];
    for (var index = 0; index < items.length; index += 1) {
      if (items[index] && items[index].current) return items[index];
    }
    return items[0] || null;
  }

  /* ================================================================ 顶栏 */

  function topbar() {
    var sum = summary();
    var bar = h("div", { class: "topbar" });
    add(bar, h("div", { class: "mark", text: "Sentidb" }));
    var path = h("div", { class: "path" });
    // **纪律：界面上不出现内部编号（`#N`）。** 提交号只进 `title`，可见文字是观测时间——
    // 与 `app.js:629-632` 顶栏那一格、`admin.js` 的 `corpus_seq` 那一格同口径。
    // 这一格原来写的是「提交 #N」，与那两处相反；编号一旦示人就会被当成业务含义引用。
    add(path, ["· ", h("b", { text: "总库" }), " · ",
      h("span", { text: "最后观测 " + dateOnly(sum.observed_at),
                  title: "head = " + fmt(sum.head) })]);
    add(bar, path);

    var right = h("div", { class: "right" });
    var zone = myZone();
    add(right, [
      /* 1-14：落到**载荷里真有的那个区**（`ws_id`），不是写死的 `main` 壳。
         区列表为空时仍给 `main`（主工作区）——那是一个真路由，不是编的 id。 */
      h("a", {
        href: zone ? "#/workspace/" + encodeURIComponent(String(zone.ws_id)) : "#/workspace/main",
        title: zone
          ? "去「" + String(zone.name || zone.ws_id) + "」（" + fmt(zone.size) + " 条成员）"
          : "这个库里还没有个人工作区（到「我的区」顶栏的「切换区 → ＋ 新建区」建一个；"
            + "命令行 `mm-workspace --create <名字>` 同效）",
        text: "去看我的区"
      }),
      h("span", { class: "who", text: identityName() }),
      adminLink(),
      demoSwitch()
    ]);
    add(bar, right);
    return bar;
  }

  function identityName() {
    var identity = (CTX.identity && CTX.identity()) || {};
    return identity.name || "游客";
  }

  function isAdmin() {
    var identity = (CTX.identity && CTX.identity()) || {};
    return Boolean(identity.admin);
  }

  function adminLink() {
    // 普通用户那里**什么都没有**：不是灰掉的按钮，是这个入口不存在（稿子只给
    // 管理员留这一个入口；真入口在 `#/admin`）。
    if (!previewRole()) return h("a", { class: "adminlink", hidden: true, text: "库的管理" });
    return h("a", { class: "adminlink", href: "#/admin", text: "库的管理" });
  }

  /*: 稿子 `20` L721-727 的演示开关：点「管理员」⇒ 顶栏出现「库的管理」，
      点「普通用户」⇒ 收起。**这是视觉预览，不是权限**：真正的权限在服务端
      （`/api/whoami` 的 `admin`、以及各命令自己的 admin 闸），所以手输 `#/admin`
      仍然能进管理面——拦不拦是服务端的事，前端不伪造权限。
      初始值 = **真实身份**（不是稿子的 `S.admin = false`）。 */
  var previewAdmin = null;

  function previewRole() {
    if (previewAdmin === null) previewAdmin = isAdmin();
    return previewAdmin;
  }

  function demoSwitch() {
    var admin = previewRole();
    var real = isAdmin();
    var box = h("div", { class: "switch", id: "switch",
      title: "演示开关（稿子 20 的 `#switch`）：只收起 / 显示顶栏这一个「库的管理」入口，"
        + "不改任何权限——真正的权限在服务端（`/api/whoami` 的 admin 与各命令的 admin 闸），"
        + "所以普通用户视角下手输 `#/admin` 仍会到管理面。"
        + "当前登录身份：" + identityName() + (real ? "（管理员）" : "（普通用户）") });
    [["0", "普通用户"], ["1", "管理员"]].forEach(function (pair) {
      var on = (pair[0] === "1") === admin;
      var button = h("button", { class: on ? "on" : "", "data-admin": pair[0],
        type: "button", "aria-pressed": on ? "true" : "false", text: pair[1] });
      button.addEventListener("click", function () {
        var want = pair[0] === "1";
        if (want === previewRole()) return;
        previewAdmin = want;
        /* 稿子 `20` L2047：切回普通用户时把「库的管理」的占位层收掉。 */
        if (!want) {
          var overlay = document.getElementById("ovl");
          if (overlay) overlay.hidden = true;
        }
        rerender();
      });
      add(box, button);
    });
    var demo = h("div", { class: "demo" });
    add(demo, [box, h("span", { class: "demohint", text: "演示用" })]);
    return demo;
  }

  /* ================================================================ 查询条 */

  function qpanel() {
    var panel = h("div", { class: "qpanel", id: "qpanel" });
    var bar = h("div", { class: "qbar" });
    // 稿子这两个按钮**一直在 DOM 里**、靠 `hidden` 显隐（`updateBar()`）：
    // 面板展开时不重复一个「收起」（底部「收起面板 ▴」是唯一入口）。
    add(bar, h("button", { class: "btn dark", id: "qgo", hidden: Q.open ? true : null,
                           text: "查 ▾" }));
    add(bar, barSummary());
    var right = h("div", { class: "right" });
    add(right, h("button", { class: "btn lite", id: "back",
                             hidden: (Q.queried || Q.open) ? null : true,
                             text: "✕ 回仪表盘" }));
    add(bar, right);
    add(panel, bar);
    if (Q.open) add(panel, panelHTML());
    return panel;
  }

  function qlab(text, cn) {
    return h("span", { class: "qlab" + (cn ? " cn" : ""), text: text });
  }
  function mini(text) { return h("span", { class: "mini", text: text }); }
  function addcond(text, act, attrs) {
    return h("span", Object.assign({ class: "addcond", "data-act": act, text: text },
      attrs || {}));
  }

  function option(value, label, selected, disabled) {
    return h("option", { value: String(value), selected: selected ? true : null,
                         disabled: disabled ? true : null, text: label });
  }

  function tierLabel(tier) {
    return tier === "人群" ? "人群 · 按内容作者的用户属性筛" : tier;
  }

  function fieldSelect(row) {
    var select = h("select", { class: "sel fl", "data-act": "rowfield", "data-row": row.id });
    var list = columns();
    TIERS.forEach(function (tier) {
      var group = document.createElement("optgroup");
      group.setAttribute("label", tierLabel(tier));
      list.forEach(function (spec) {
        if (spec.tier !== tier) return;
        add(group, option(spec.k, spec.k + (spec.missing ? "（" + spec.missing + "没有这一列）" : ""),
          row.field === spec.k, spec.enabled === false));
      });
      add(select, group);
    });
    return select;
  }

  function opSelect(row, spec) {
    var select = h("select", { class: "sel", "data-act": "rowop", "data-row": row.id });
    (spec.ops || []).forEach(function (op) {
      add(select, option(op, OP_LABEL[op] || op, row.op === op));
    });
    return select;
  }

  function chipNode(row, value, name) {
    var chip = h("span", { class: "chip" });
    add(chip, [h("b", { text: name }), " ",
      h("span", { class: "x", "data-act": "delval", "data-row": row.id,
                  "data-val": value, text: "✕" })]);
    return chip;
  }

  /** 选择器：作者列表 / 问题列表（稿子 `.popbox` + `.plist`，132px 上限滚动）。 */
  function pickerNode(row, kind) {
    var items = kind === "author"
      ? (dash().picker_authors || []).map(function (one) {
        return { value: one.id, label: one.name, count: one.count };
      })
      : (dash().questions || []).map(function (one) {
        return { value: String(one.id), label: one.title, count: null };
      });
    var list = h("div", { class: "plist" });
    items.forEach(function (item) {
      var cell = h("div", { class: "pi", "data-act": "pickitem", "data-row": row.id,
                            "data-val": item.value });
      add(cell, [h("span", { text: item.label }),
        h("i", { text: item.count === null ? "" : fmt(item.count) + " 条" })]);
      add(list, cell);
    });
    var box = h("div", { class: "popbox" });
    add(box, [h("input", { class: "psearch", "data-act": "picksearch", autocomplete: "off",
                           placeholder: kind === "author" ? "搜作者…" : "搜问题…" }), list]);
    return box;
  }

  function valBox(row, spec) {
    if (spec.vc === "pickauthor" || spec.vc === "pickquestion") {
      var kind = spec.vc === "pickauthor" ? "author" : "question";
      var box = h("span", { class: "valbox" });
      row.vals.forEach(function (value) {
        var name = kind === "author" ? (authorName(value)) : (questionTitle(value));
        var short = name.length > 14 ? name.slice(0, 14) + "…" : name;
        add(box, chipNode(row, value, short));
      });
      add(box, h("span", { class: "addcond", "data-act": "rowfind",
                           "data-row": row.id, text: "+ 选" }));
      if (kind === "author") add(box, xioImportSpan());
      var out = h("span");
      add(out, [box]);
      if (Q.picker === row.id) add(out, pickerNode(row, kind));
      return out;
    }
    if (spec.vc === "enum") {
      var select = h("select", { class: "sel", "data-act": "rowv", "data-row": row.id });
      (spec.opts || []).forEach(function (pair) {
        add(select, option(pair[0], pair[1], row.v === pair[0]));
      });
      return h("span", { class: "valbox" }, [select]);
    }
    if (spec.vc === "bool") {
      if (row.op === "any") return h("span", { class: "valbox" }, [mini("不限")]);
      var toggle = h("select", { class: "sel", "data-act": "rowv", "data-row": row.id });
      add(toggle, [option("1", "是", row.v === "1"), option("0", "否", row.v !== "1")]);
      return h("span", { class: "valbox" }, [toggle]);
    }
    if (spec.vc === "num") {
      return h("span", { class: "valbox" }, [
        h("input", { class: "numin", "data-act": "rownum", "data-row": row.id,
                     "data-part": "a", value: row.a, placeholder: "不限" }),
        mini("至"),
        h("input", { class: "numin", "data-act": "rownum", "data-row": row.id,
                     "data-part": "b", value: row.b, placeholder: "不限" })
      ]);
    }
    if (spec.vc === "date") {
      if (row.op === "dateBetween") {
        return h("span", { class: "valbox" }, [
          h("input", { type: "date", class: "dtin", "data-act": "rowdate", "data-row": row.id,
                       "data-part": "a", value: row.a }), mini("至"),
          h("input", { type: "date", class: "dtin", "data-act": "rowdate", "data-row": row.id,
                       "data-part": "b", value: row.b }),
          h("span", { class: "cnd-note", text: "→ --since/--until" })
        ]);
      }
      return h("span", { class: "valbox" }, [
        h("input", { type: "date", class: "dtin", "data-act": "rowdate", "data-row": row.id,
                     "data-part": "a", value: row.a }),
        h("span", { class: "cnd-note",
                    text: "→ " + (row.op === "before" ? "--until" : "--since") })
      ]);
    }
    return h("span");
  }

  function authorName(id) {
    var list = (dash().picker_authors || []);
    for (var index = 0; index < list.length; index += 1) {
      if (String(list[index].id) === String(id)) return list[index].name;
    }
    return String(id);
  }

  function questionTitle(id) {
    var list = (dash().questions || []);
    for (var index = 0; index < list.length; index += 1) {
      if (String(list[index].id) === String(id)) return list[index].title;
    }
    return String(id);
  }

  function rowNode(row, inGroup) {
    var cls = "cnd" + (inGroup ? " g" : "");
    var spec = columnOf(row.field);
    if (row.t === "field") {
      var warn = spec && spec.missing
        ? h("div", { class: "cnd-warn",
                     text: "当前勾的类里没有 " + row.field + " 这一列，这条筛不出东西" })
        : null;
      var box = h("div", { class: cls });
      add(box, [fieldSelect(row), opSelect(row, spec), valBox(row, spec),
        h("span", { class: "x", "data-act": "delrow", "data-row": row.id, text: "✕" })]);
      var wrap = h("div");
      add(wrap, [box, warn]);
      return wrap;
    }
    if (row.t === "rel") {
      var start = h("span", { class: "chip", style: "cursor:pointer", "data-act": "relstart",
                              "data-row": row.id, title: "换一个起点" });
      add(start, [h("b", { text: row.startName || row.start }),
        h("span", { class: "x", text: "▾" })]);
      var hops = h("input", { class: "numin", style: "width:46px", type: "number",
                              min: "1", max: "3", "data-act": "rowhops",
                              "data-row": row.id, value: String(row.hops) });
      var dir = h("select", { class: "sel", "data-act": "rowdir", "data-row": row.id });
      [["out", "他关注的"], ["in", "关注他的"], ["both", "双向"]].forEach(function (pair) {
        add(dir, option(pair[0], pair[1], row.dir === pair[0]));
      });
      var box2 = h("div", { class: cls });
      add(box2, [mini("作者"), mini("在此人的"), hops, mini("跳内"), start, mini("方向"), dir,
        h("span", { class: "x", "data-act": "delrow", "data-row": row.id, text: "✕" })]);
      var info;
      if (row.busy) info = h("div", { class: "cnd-sub", text: "正在展开…" });
      else if (!row.expanded) {
        info = h("div", { class: "cnd-sub" }, [
          h("span", { class: "addcond", "data-act": "expandrel", "data-row": row.id, text: "展开" }),
          " ", mini("还没展开，这一条暂时不限制")]);
      } else {
        info = h("div", { class: "cnd-sub" }, ["↳ 展开 ",
          h("b", { text: fmt(row.total) }), " 人 · 其中 ",
          h("b", { text: fmt(Math.round(row.total * 0.34)) }), " 人在这里有内容 ",
          h("span", { class: "addcond", "data-act": "expandrel", "data-row": row.id,
                      text: "重新展开" })]);
      }
      var wrap2 = h("div");
      add(wrap2, [box2, info]);
      return wrap2;
    }
    if (row.t === "sem") {
      var pick = h("select", { class: "sel", "data-act": "semfrom", "data-row": row.id });
      add(pick, h("option", { value: "", text: "从库里选一条 ▾" }));
      (dash().questions || []).forEach(function (one) {
        var title = one.title.length > 22 ? one.title.slice(0, 22) + "…" : one.title;
        add(pick, option(one.title, title, row.from === one.title));
      });
      var seed = h("input", { class: "numin w", id: "semseed-" + row.id, "data-act": "semseed",
                              "data-row": row.id, value: row.seed, spellcheck: "false",
                              placeholder: "打一段话，回车生效" });
      var hint = mini("· 未提交，回车或点「查」生效");
      hint.id = "semhint-" + row.id;
      if (row.seed === row.seedApplied) hint.style.display = "none";
      var slider = h("input", { class: "semr", type: "range", min: "0", max: "1", step: "0.01",
                                "data-act": "semthr", "data-row": row.id,
                                value: String(row.thr) });
      var label = mini("≥ " + Number(row.thr).toFixed(2));
      label.id = "semlab-" + row.id;
      var hits = mini("");
      hits.id = "semhits-" + row.id;
      var single = semHits(row);
      add(hits, ["· 这一条约 ", h("b", { text: single === null ? "—" : fmt(single) }), " 条"]);
      // 阈值高于本库分布时（演示库是 HashingEmbedding，相似度 0.2–0.4），照实说
      // "最高多少"——否则"约 0 条"读起来像语义检索坏了。
      var best = semMaxScore(row);
      if (single === 0 && best !== null && best !== undefined) {
        add(hits, ["（本库最高 ", h("b", { text: Number(best).toFixed(2) }),
          "，把阈值拖低才有结果）"]);
      }
      var box3 = h("div", { class: cls });
      add(box3, [mini("意思相近于"), seed, hint,
        h("span", { class: "x", "data-act": "delrow", "data-row": row.id, text: "✕" }),
        h("span", { class: "valbox", style: "width:100%" }, [pick]),
        h("span", { class: "valbox", style: "width:100%" }, [slider, label, hits])]);
      return box3;
    }
    return h("span");
  }

  function semHits(row) {
    // 稿子是本地假算；真实现里"这一条约多少条"= **只带这一条语义条件**跑一遍的条数。
    // 服务端按 seed 文本给（`query.semHits[seed]`），面板里有语义条件时才算。
    var map = query().semHits || {};
    var key = row.seedApplied || row.seed;
    if (map[key] !== undefined && map[key] !== null) return Number(map[key]);
    return null;
  }

  function semMaxScore(row) {
    var map = query().semMax || {};
    var key = row.seedApplied || row.seed;
    if (map[key] === undefined || map[key] === null) return null;
    return Number(map[key]);
  }

  function groupNode() {
    if (!Q.orGrp) return null;
    var inner = Q.orGrp.rows.map(function (row) { return rowNode(row, true); });
    var list = h("div", { class: "cnds", style: "margin-top:2px" });
    if (inner.length) add(list, inner);
    else add(list, h("div", { class: "cnd-sub", text: "组里还没有条件" }));
    var group = h("div", { class: "ogroup" });
    var head = h("div", { class: "ogroup-h" });
    add(head, ["其中至少满足一项 · 只能一层", h("span", { class: "ln" })]);
    add(group, [head, list,
      h("div", { class: "addrow" }, [
        addcond("+ 组内条件", "orfield"),
        h("span", { class: "mini", style: "cursor:pointer", "data-act": "orrel", text: "+ 关系" }),
        h("span", { class: "mini", style: "cursor:pointer", "data-act": "orsem", text: "+ 语义" })
      ])]);
    return group;
  }

  function panelHTML() {
    var box = h("div", { class: "qbuild", id: "qbuild" });
    var chips = h("div", { style: "display:flex;gap:6px;flex-wrap:wrap" });
    contentKinds().forEach(function (key) {
      var on = Q.classes.indexOf(key) >= 0;
      add(chips, h("span", { class: "opt" + (on ? " on" : ""), "data-act": "cls",
                             "data-val": key, text: typeBy(key).label }));
    });
    add(box, h("div", { class: "brow" }, [
      qlab("查哪些类", true), chips, mini("不勾 = 全部五类")]));
    // **被关系规划器拒掉的类**：命令原话写在这一行（不是"灰一个勾"了事）。
    // 这份库是 `comment`：它没有关系表，一加谓词就查不了（见 `query.dropped`）。
    var dropped = query().dropped || [];
    if (dropped.length) {
      add(box, h("div", { class: "cnd-sub" }, [
        dropped.map(function (one) { return typeBy(one.kind).label; }).join(" + "),
        " 不参与这一条查询：",
        (dropped[0].reason || "").split("——")[0].slice(0, 60) + "…"]));
    }

    var list = h("div", { class: "cnds" });
    if (Q.rows.length) Q.rows.forEach(function (row) { add(list, rowNode(row, false)); });
    else add(list, h("div", { class: "cnd-sub", text: "还没有条件，命中就是整个总库。" }));
    add(list, groupNode());
    add(list, h("div", { class: "addrow" }, [
      addcond("+ 字段条件", "addfield"),
      addcond("+ 关系条件", "addrel"),
      addcond("+ 语义条件", "addsem"),
      Q.orGrp ? null : addcond("+ 或组", "oradd")
    ]));
    add(box, list);

    var computeBox = h("div", { style: "display:flex;gap:6px;align-items:center;flex-wrap:wrap" });
    [["none", "不分组"], ["group", "按 作者·年份·类型"], ["cluster", "聚类"], ["month", "按 月分桶"]]
      .forEach(function (pair) {
        add(computeBox, h("div", { class: "opt" + (Q.compute === pair[0] ? " on" : ""),
                                   "data-act": "setcompute", "data-mode": pair[0],
                                   text: pair[1] }));
      });
    if (Q.compute === "group") {
      var by = h("select", { class: "sel", "data-act": "groupby" });
      ["author", "year", "kind"].forEach(function (key) {
        add(by, option(key, GROUP_LABEL[key], Q.groupBy === key));
      });
      var measure = h("select", { class: "sel", "data-act": "measure" });
      [["count", "条数"], ["avgVote", "平均赞"], ["median", "中位数"]].forEach(function (pair) {
        add(measure, option(pair[0], pair[1], Q.measure === pair[0]));
      });
      add(computeBox, [mini("分组"), by, mini("度量"), measure]);
    } else if (Q.compute === "cluster") {
      add(computeBox, mini("簇 3–5 · 成员按标题相似度假装"));
    } else if (Q.compute === "month") {
      var measure2 = h("select", { class: "sel", "data-act": "measure" });
      [["count", "条数"], ["avgVote", "平均赞"]].forEach(function (pair) {
        add(measure2, option(pair[0], pair[1], Q.measure === pair[0]));
      });
      add(computeBox, [mini("按 created_at 的年-月分桶"), mini("度量"), measure2]);
    }
    add(box, h("div", { class: "brow",
                        style: "margin-top:8px;padding-top:10px;border-top:1px solid var(--line2)" },
      [qlab("算", true), computeBox]));

    var foot = h("div", { class: "qfoot" });
    var count = h("span", { class: "count", id: "qcount" });
    add(count, ["命中 ", h("b", { text: fmt(hit()) }), " 条"]);
    if (groups()) {
      add(count, [" ", h("span", { class: "arrow", text: "→" }), " 分成 ",
        h("b", { text: String(groups()) }), " 组"]);
    }
    var toggle = h("span", { class: "cmd", "data-act": "togglecmd",
                             text: Q.showCmd ? "收起命令预览 ▴" : "看这条件等于什么命令 ▸" });
    var run = h("div", { class: "run" });
    add(run, [
      h("button", { class: "btn lite sm", id: "clear", text: "清除" }),
      h("button", { class: "btn lite sm", "data-act": "collapse", text: "收起面板 ▴" }),
      runButton(),
      h("span", { class: "okmark", id: "okmark", text: "✓" })
    ]);
    add(foot, [count, toggle, run]);
    add(box, foot);

    if (Q.showCmd) {
      var pre = h("pre", { class: "cmdpre", text: cmdString() });
      add(box, h("div", { class: "cmdwrap" }, [
        h("div", { class: "cmdbar" }, [
          mini("命令预览 · 只读"),
          h("button", { class: "btn lite sm", "data-act": "copycmd", text: "复制" }),
          Q.copied ? h("span", { class: "mini", style: "color:var(--yes)", text: "已复制" }) : null
        ]), pre]));
    }
    return box;
  }

  function runButton() {
    var label = hasAnyCond() ? "查 · " : "查";
    var button = h("button", { class: "btn dark", id: "runq" });
    add(button, [label, h("span", { class: "rn", text: hasAnyCond() ? fmt(hit()) + " 条" : "" })]);
    return button;
  }

  /* ================================================================ ① 时间 */

  function xlabels(firstYear, lastYear, monthDen) {
    var out = h("div", { class: "xlabs" });
    for (var year = firstYear; year <= lastYear; year += 1) {
      var index = (year - firstYear) * 12;
      var pct = (index / monthDen) * 100;
      add(out, h("span", { style: "left:" + pct.toFixed(2) + "%;transform:"
        + (year === firstYear ? "none" : "translateX(-50%)"), text: String(year) }));
    }
    return out;
  }

  function gridLines(height, firstYear, lastYear, monthDen) {
    var lines = [];
    for (var year = firstYear; year <= lastYear; year += 1) {
      var x = ((year - firstYear) * 12 / monthDen) * 1000;
      lines.push(sline({ class: "nss", x1: x.toFixed(1), y1: 0, x2: x.toFixed(1), y2: height,
                         stroke: "#EFEBE3", "stroke-width": 1 }));
    }
    return lines;
  }

  function timeBlock() {
    var block = h("div", { class: "blk", id: "blk-time" });
    var time = dash().time || {};
    var title = h("div", { class: "blkh" });
    add(title, [h("b", { text: "① 时间 · 内容 vs 观测" }),
      h("span", { text: "上下同一时间域 " + (time.months && time.months.length
        ? time.months[0].ym + " → " + time.months[time.months.length - 1].ym : "—") + " · 月" })]);
    add(block, title);
    if (time.error) {
      add(block, h("div", { class: "mnote err", text: "读不到：" + time.error }));
      return block;
    }
    var list = time.months || [];
    if (!list.length) {
      add(block, h("div", { class: "cnd-sub", text: "这个库还没有带 created_at 的内容。" }));
      return block;
    }

    var firstYear = Number(list[0].ym.slice(0, 4));
    var lastYear = Number(list[list.length - 1].ym.slice(0, 4));
    var den = Math.max(1, list.length - 1);
    var top = yTop();
    var LH = 132;

    var points = list.map(function (item, index) {
      var x = (index / den) * 1000;
      var y = LH - (Number(item.c) / top) * LH;
      return x.toFixed(1) + " " + y.toFixed(1);
    });
    var area = "M " + (0).toFixed(1) + " " + LH + " L " + points.join(" L ") + " L "
      + (1000).toFixed(1) + " " + LH + " Z";
    /* **观测月晚于最后一个内容月时，点会落到 viewBox 外面**（实测 observed_at
       2026-11-17、最后一个内容月 2026-10 ⇒ cx=1005.4）：线画不出来、`circle` 的
       中心也不在图内，`elementFromPoint` 落在父层上，于是「点了零变化」（1-08）。
       把位置夹回图内（圆心 + 半径都留在一个像素以内），读数绑在点上。 */
    var obsX = clamp((observedIndex() / den) * 1000, 6, 1000 - 6);
    var observed = observedReading();
    var obsTip = observed.date + " · " + fmt(observed.total) + " 条 · "
      + fmt(observed.commits) + " 次观测";

    var lineChildren = gridLines(LH, firstYear, lastYear, den).concat([
      spath({ d: area, fill: "#EDE7DA" }),
      spath({ class: "nss", d: "M " + points.join(" L "), fill: "none", stroke: "#191816",
              "stroke-width": 1.3, "stroke-linejoin": "round", "stroke-linecap": "round" }),
      sline({ class: "nss", x1: 0, y1: LH - 0.5, x2: 1000, y2: LH - 0.5,
              stroke: "#E4DFD5", "stroke-width": 1 }),
      sline({ class: "nss", x1: 0, y1: LH / 2, x2: 1000, y2: LH / 2,
              stroke: "#F1ECE2", "stroke-width": 1 }),
      sline({ class: "nss", x1: obsX.toFixed(1), y1: 0, x2: obsX.toFixed(1), y2: LH,
              stroke: "#8E3B2C", "stroke-width": 1, "stroke-dasharray": "3 3" })
    ]);
    var lineSVG = svg("svg", { viewBox: "0 0 1000 " + LH, preserveAspectRatio: "none",
                               height: LH, "aria-hidden": "true" }, lineChildren);

    var BH = 56;
    var ticks = [];
    for (var year = firstYear; year <= lastYear; year += 1) {
      var tx = ((year - firstYear) * 12 / den) * 1000;
      ticks.push(sline({ class: "nss", x1: tx.toFixed(1), y1: 26, x2: tx.toFixed(1), y2: 32,
                         stroke: "#C0B8A8", "stroke-width": 1 }));
    }
    var bandChildren = gridLines(BH, firstYear, lastYear, den).concat([
      sline({ class: "nss", x1: 0, y1: 32.5, x2: 1000, y2: 32.5, stroke: "#B3ACA0",
              "stroke-width": 1 })
    ], ticks, [
      sline({ class: "nss", x1: obsX.toFixed(1), y1: 8, x2: obsX.toFixed(1), y2: BH - 2,
              stroke: "#191816", "stroke-width": 1.4 }),
      svg("circle", { cx: obsX.toFixed(1), cy: 32.5, r: 2.4, fill: "#191816",
                      "data-tip": obsTip }, [])
    ]);
    var bandSVG = svg("svg", { viewBox: "0 0 1000 " + BH, preserveAspectRatio: "none",
                               height: BH, "aria-hidden": "true" }, bandChildren);

    var tl = h("div", { class: "tl" });
    add(tl, h("div", { class: "tlrow" }, [
      h("div", { class: "tlyl" }, [
        h("span", { class: "t", text: fmt(top) }),
        h("span", { class: "m", text: fmt(top / 2) }),
        h("span", { class: "b", text: "0 条/月" })]),
      h("div", { class: "tlplot", "data-tipzone": "line" }, [lineSVG])
    ]));
    add(tl, h("div", { class: "tlsep" }));
    var obsMark = h("div", { class: "obsmark",
      style: "left:" + ((obsX / 1000) * 100).toFixed(2) + "%",
      text: (time.observed_at || "").slice(0, 10) || "—" });
    add(tl, h("div", { class: "tlrow" }, [
      h("div", { class: "tlyl" }, [
        h("span", { class: "t band-tag", text: "观测" }),
        h("span", { class: "b band-tag", text: fmt(time.commits ? time.commits.length : 0) + " 次" })]),
      h("div", { class: "tlplot", "data-tipzone": "band" }, [bandSVG, obsMark])
    ]));
    add(tl, h("div", { class: "tlrow" }, [
      h("div", { class: "tlyl2" }),
      h("div", { class: "tlplot" }, [xlabels(firstYear, lastYear, den)])
    ]));
    var cap = h("div", { class: "band-cap" });
    add(cap, [h("span", { text: "内容按发布月 · 折线 = 每月的条数" }),
      h("span", { class: "r", text: fmt(time.commits ? time.commits.length : 0)
        + " 次观测 · 全部 " + fmt(time.total) + " 条" })]);
    add(tl, cap);
    add(block, tl);
    return block;
  }

  /* ================================================================ ② 谁在说 */

  function lorenzSVG() {
    var lorenz = dash().lorenz || {};
    var pts = [];
    var points = lorenz.points || [];
    var index;
    for (index = 0; index < points.length; index += 1) {
      pts.push((points[index].x * 100).toFixed(2) + " "
        + (100 - points[index].y * 100).toFixed(2));
    }
    if (!pts.length) pts = ["0 100", "100 0"];
    var back = [];
    for (index = (lorenz.points || []).length - 1; index >= 0; index -= 1) {
      var xb = (lorenz.points[index].x * 100).toFixed(2);
      back.push(xb + " " + (100 - lorenz.points[index].x * 100).toFixed(2));
    }
    back.push("0 0");
    var top = lorenz.top1 || {};
    var p1 = top.pct ? top.pct * 100 : 1;
    var q1 = top.share ? top.share * 100 : 0;
    return svg("svg", { viewBox: "0 0 100 100", preserveAspectRatio: "none",
                        "aria-hidden": "true" }, [
      spath({ d: "M " + pts.join(" L ") + " L " + back.reverse().join(" L ") + " Z",
              fill: "#EDE7DA" }),
      sline({ class: "nss", x1: 0, y1: 100, x2: 100, y2: 0, stroke: "#B3ACA0",
              "stroke-width": 1, "stroke-dasharray": "3 3" }),
      spath({ class: "nss", d: "M " + pts.join(" L "), fill: "none", stroke: "#191816",
              "stroke-width": 1.3 }),
      sline({ class: "nss", x1: 0, y1: 100, x2: 100, y2: 100, stroke: "#E4DFD5",
              "stroke-width": 1 }),
      sline({ class: "nss", x1: 0, y1: 0, x2: 0, y2: 100, stroke: "#E4DFD5",
              "stroke-width": 1 }),
      sline({ class: "nss", x1: 0, y1: 50, x2: 100, y2: 50, stroke: "#F1ECE2",
              "stroke-width": 1 }),
      sline({ class: "nss", x1: 50, y1: 0, x2: 50, y2: 100, stroke: "#F1ECE2",
              "stroke-width": 1 }),
      sline({ class: "nss", x1: p1.toFixed(2), y1: 100, x2: p1.toFixed(2),
              y2: (100 - q1).toFixed(2), stroke: "#8E3B2C", "stroke-width": 1 }),
      svg("circle", { cx: p1.toFixed(2), cy: (100 - q1).toFixed(2), r: 1.6,
                      fill: "#8E3B2C" }, [])
    ]);
  }

  function lorenzCell() {
    var lorenz = dash().lorenz || {};
    var cell = h("div", { class: "cell" });
    add(cell, h("div", { class: "blkh" }, [
      h("b", { text: "② 谁在说" }), h("span", { text: "作者累计占比 × 内容累计占比" })]));
    if (lorenz.error) {
      add(cell, h("div", { class: "mnote err", text: "读不到：" + lorenz.error }));
      return cell;
    }
    add(cell, h("div", { class: "plot" }, [
      h("div", { class: "py col" }, [h("span", { text: "100%" }), h("span", { text: "50%" }),
        h("span", { text: "0" })]),
      h("div", { class: "pv", "data-tipzone": "lorenz" }, [lorenzSVG()])
    ]));
    add(cell, h("div", { class: "px" }, [
      h("span", { class: "e", style: "left:0", text: "0" }),
      h("span", { class: "e", style: "left:50%;transform:translateX(-50%)", text: "50%" }),
      h("span", { class: "e", style: "right:0", text: "100% 作者" })
    ]));
    var top = lorenz.top1 || {};
    var cap = h("div", { class: "cap" });
    add(cap, [
      h("span", {}, ["前 ", h("b", { text: top.pct ? (top.pct * 100 < 10
        ? (top.pct * 100).toFixed(1) : String(Math.round(top.pct * 100))) + "%" : "—" }),
        " 的作者写了 ",
        h("b", { text: top.share !== null && top.share !== undefined
          ? String(Math.round(top.share * 100)) + "%" : "—" })]),
      h("span", { class: "r", text: "共 " + fmt(lorenz.authors) + " 位作者" })]);
    add(cell, cap);
    return cell;
  }

  /* ================================================================ ② 关注网 */

  function degreeSVG() {
    var degree = dash().degree || {};
    var bins = degree.bins || [];
    var maxN = 0;
    bins.forEach(function (one) { if (one.n > maxN) maxN = one.n; });
    var children = [];
    var LO = Math.log(1500);
    bins.forEach(function (one) {
      var x0 = (Math.log(one.a) / Math.log(10)) / (LO / Math.log(10)) * 100;
      var x1 = (Math.log(one.b) / Math.log(10)) / (LO / Math.log(10)) * 100;
      var width = Math.max(0.6, x1 - x0 - 0.35);
      var height = Math.max(1.4, Math.log(one.n + 1) / Math.log(maxN + 1) * 100);
      children.push(svg("rect", { x: x0.toFixed(2), y: (100 - height).toFixed(2),
                                  width: width.toFixed(2), height: height.toFixed(2),
                                  fill: "#B8B0A0",
                                  "data-tip": "度数 " + one.a + "–" + one.b + " · "
                                    + fmt(one.n) + " 人" }, []));
    });
    children.push(sline({ class: "nss", x1: 0, y1: 100, x2: 100, y2: 100, stroke: "#E4DFD5",
                          "stroke-width": 1 }));
    return svg("svg", { viewBox: "0 0 100 100", preserveAspectRatio: "none" }, children);
  }

  function graphCell() {
    var degree = dash().degree || {};
    var cell = h("div", { class: "cell" });
    add(cell, h("div", { class: "blkh" }, [
      h("b", { text: "② 关注网" }), h("span", { text: "度数分布 · 双对数" })]));
    if (degree.error) {
      add(cell, h("div", { class: "mnote err", text: "读不到：" + degree.error }));
      return cell;
    }
    add(cell, h("div", { class: "plot" }, [
      h("div", { class: "py col" }, [h("span", { text: "人数" }), h("span", { text: "" }),
        h("span", { text: "0" })]),
      h("div", { class: "pv", "data-tipzone": "degree" }, [degreeSVG()])
    ]));
    var px = h("div", { class: "px" });
    [["1", 1], ["10", 10], ["100", 100], ["1k", 1000]].forEach(function (pair) {
      var pos = Math.log(pair[1]) / Math.log(1500) * 100;
      add(px, h("span", { class: "e", style: "left:" + pos.toFixed(1)
        + "%;transform:translateX(-50%)", text: pair[0] }));
    });
    add(cell, px);
    var cap = h("div", { class: "cap" });
    add(cap, [
      h("span", {}, ["孤立 ", h("b", { text: fmt(degree.isolated) }), " 人（",
        h("b", { text: degree.nodes ? Math.round(degree.isolated / degree.nodes * 100) + "%" : "—" }),
        "）· 最大分量占 ",
        h("b", { text: degree.largest_ratio !== null && degree.largest_ratio !== undefined
          ? Math.round(degree.largest_ratio * 100) + "%" : "—" })]),
      h("span", { class: "r", text: "0 度不进分布" })]);
    add(cell, cap);
    return cell;
  }

  /* ================================================================ ③ 工作区 */

  function wsHTML() {
    var spaces = dash().workspaces || {};
    var items = spaces.items || [];
    var cell = h("div", { class: "cell" });
    add(cell, h("div", { class: "blkh" }, [
      h("b", { text: "③ 工作区" }),
      h("span", { text: fmt(spaces.count) + " 根 · 按大小降序 · 对数刻度" })]));
    if (spaces.error) {
      add(cell, h("div", { class: "mnote err", text: "读不到：" + spaces.error }));
      return cell;
    }
    if (!items.length) {
      add(cell, h("div", { class: "cnd-sub",
        text: "这个库里还没有个人工作区（到「我的区」顶栏的「切换区 → ＋ 新建区」建一个；"
          + "命令行 `mm-workspace --create <名字>` 同效）。" }));
      return cell;
    }
    var max = spaces.max || 1;
    var bars = h("div", { class: "ws" });
    // 稿子的图是"84 根一屏"的分布；`.wsb{flex:1}` 让每根均分宽度。库里只有 1 个区时，
    // 均分会把**唯一一根**拉成一整块墨色矩形（实测 567×136 的黑砖）——那不是数据，
    // 是刻度槽位没定义。所以每根最多占"84 槽里的一槽"：84 根以上完全等于稿子，
    // 不足 84 根时保持对数刻度的形状，不把一根放大成一块。
    var slot = 100 / Math.max(84, items.length);
    items.slice(0, 84).forEach(function (one) {
      var height = one.size <= 0 ? 1
        : Math.max(2, Math.log(one.size + 1) / Math.log(max + 1) * 100);
      add(bars, h("div", { class: "wsb" + (one.size <= 0 ? " zero" : ""),
                           style: "height:" + height.toFixed(1) + "%;max-width:"
                             + slot.toFixed(3) + "%",
                           "data-tip": one.name + " · " + one.size + " 条" }));
    });
    var yl = h("div", { class: "py" });
    [[max, 98], [Math.max(1, Math.round(max / 4)), 75], [Math.max(1, Math.round(max / 40)), 40],
      [1, 11]].forEach(function (pair) {
      add(yl, h("span", { style: "position:absolute;right:0;bottom:" + pair[1] + "%",
                          text: fmt(pair[0]) }));
    });
    add(cell, h("div", { class: "plot" }, [
      yl, h("div", { class: "pv", style: "padding-top:2px" }, [bars])]));
    add(cell, h("div", { class: "px" }, [
      h("span", { class: "e", style: "left:0",
                  text: fmt(items.length) + " 个工作区 · 降序 · 对数刻度" }),
      h("span", { class: "e", style: "right:0", text: "空区 →" })]));
    var cap = h("div", { class: "cap" });
    add(cap, [h("span", {}, ["私 ", h("b", { text: fmt(spaces.private) }), " / 公 ",
      h("b", { text: fmt(spaces.public) }), " · 平均 ", h("b", { text: fmt(spaces.average) }),
      " 条 · 最大 ", h("b", { text: fmt(max) }), " 条"]),
      spaces.admin ? null : h("span", { class: "r", text: "全库分布仅 admin" })]);
    add(cell, cap);
    return cell;
  }

  /* ================================================================ ③ 完好度 */

  function integrityCell() {
    var integrity = dash().integrity || {};
    var cells = integrity.cells || [];
    var cell = h("div", { class: "cell" });
    add(cell, h("div", { class: "blkh" }, [
      h("b", { text: "③ 完好度" }), h("span", { text: "小字读数 · 带下划线的能按" })]));
    var grid = h("div", { class: "mgrid" });
    var second = h("div", { class: "mgrid" });
    cells.forEach(function (one, index) {
      var item = h("div", { class: "mi" + (one.defect ? " act" : ""),
                            "data-defect": one.defect || null,
                            title: one.reason || (one.label + "：" + one.n) });
      add(item, [h("span", { class: "l", text: one.label }),
        h("b", { text: one.n === null || one.n === undefined ? "—" : fmt(one.n) })]);
      add(index < 5 ? grid : second, item);
    });
    add(cell, [grid, h("div", { class: "msub", text: "申请" }), second]);
    var note = h("div", { class: "mnote" });
    add(note, ["悬空 = 指向了不存在的条目；无向量 = 进了库但没算嵌入，语义检索搜不到它。",
      h("br"), "点一个数字 = 柜台上多一条状态条件，和手打条件走同一条路。"]);
    add(cell, note);
    return cell;
  }

  /* ================================================================ 头带 */

  function header() {
    var sum = summary();
    var wrap = h("div", { class: "hdr" });
    var meta = h("div", { class: "hdr-meta" });
    // 稿子的顺序是「数 词 · 数 词 · 提交 #n · 索引 n · 向量」——**语序照抄**：
    // 值在前、量词在后；「提交 / 索引」是词在前、值在后。
    add(meta, [h("b", { text: fmt(sum.content_live) }), " 条",
      h("span", { class: "s", text: "·" }),
      h("b", { text: fmt(sum.users) }), " 位用户",
      h("span", { class: "s", text: "·" }),
      h("b", { text: fmt(sum.edges) }), " 条关注边",
      h("span", { class: "s", text: "·" }),
      // **纪律：这一格渲染观测时间，`head` 只进 `title`**（与 app.js 顶栏那一格同口径）。
      // 稿子在这里写「提交 #n」，但稿子的数字是占位符；编号不许当可见文字。
      "提交 ", h("b", { title: "head = " + fmt(sum.head),
                        text: dateOnly(sum.observed_at) }),
      h("span", { class: "s", text: "·" }),
      "索引 ", h("b", { text: fmt(sum.indexes) }),
      h("span", { class: "s", text: "·" })]);
    var vec = h("span", { class: "vec" });
    add(vec, [h("b", { text: fmt(sum.vector_rows) }), " 条向量 · ",
      h("b", { text: fmt(sum.vector_dim) }), " 维 · ",
      h("b", { text: String(sum.embedding || "—") })]);
    add(meta, [vec, h("button", { class: "linkbtn rand", id: "rand",
                                  style: "margin-left:auto",
                                  text: "随机抽 50 条看看" })]);
    add(wrap, meta);

    var comp = h("div", { class: "comp" });
    types().forEach(function (one) {
      var width = (Number(one.share) || 0) * 100;
      // 阈值由服务端给（`thin`）：稿子是 `w < 1.2`，但那个数不该由前端另写一遍。
      var thin = one.thin === true;
      var seg = h("div", { class: "cseg" + (thin ? " thin" : ""),
                           "data-type": one.key,
                           style: "width:" + width.toFixed(4) + "%;background:" + one.color,
                           title: one.label + " " + fmt(one.count) });
      if (!thin) add(seg, [h("b", { text: one.label }), h("i", { text: fmt(one.count) })]);
      add(comp, seg);
    });
    add(wrap, comp);
    add(wrap, h("div", { class: "hdr-tail", text: compose().tail || "" }));
    return wrap;
  }

  /* ================================================================ 结果区 */

  function results() {
    var wrap = h("div", { class: "results", id: "results" });
    var q = query();
    var head = h("div", { class: "rhead", id: "rhead" });
    if (q.error) {
      add(head, [h("span", { class: "idx", text: "命中" }),
        h("b", { class: "err", text: "查询失败" })]);
    } else {
      add(head, [h("span", { class: "idx", text: "命中" }), " ", h("b", { text: fmt(q.total) }), " 条"]);
      if (groups()) {
        add(head, [" ", h("span", { class: "arrow", text: "→" }), " 分成 ",
          h("b", { text: String(groups()) }), " 组"]);
      }
      add(head, [" ", h("span", { class: "sep", text: "·" }), " 显示前 ",
        h("b", { text: fmt(q.returned) }), "",
        h("span", { class: "sep", text: "·" }), " 扫了 ",
        h("b", { text: fmt(q.scanned) }), " 行 ",
        h("span", { class: "idx", text: "（" + (q.index || "—") + "）" }),
        h("span", { class: "sep", text: "·" }), " ",
        h("b", { text: String(q.ms === null || q.ms === undefined ? "—" : q.ms) }), "ms"]);
    }
    add(head, xioExportSpan());
    add(wrap, head);

    if (q.error) {
      var fail = h("div", { class: "mnote err", id: "mainlib-error" });
      add(fail, [h("b", { text: "这条查询没跑成（不是 0 条）： " }), String(q.error)]);
      add(wrap, fail);
    }

    var list = h("div", { class: "rlist", id: "rlist" });
    (q.rows || []).forEach(function (row, index) {
      var line = h("div", { class: "row", "data-i": String(index) });
      add(line, [h("div", { class: "t1", text: row.title || "（这一行没有标题）" })]);
      var meta = h("div", { class: "t2" });
      add(meta, [h("span", { class: "kk " + (row.cls || ""), text: row.typeLabel })]);
      add(meta, h("span", { class: "dot", text: "·" }));
      add(meta, h("span", { text: row.author || row.author_id || "—" }));
      add(meta, h("span", { class: "dot", text: "·" }));
      add(meta, h("span", { text: row.date || "—" }));
      add(meta, h("span", { class: "dot", text: "·" }));
      add(meta, h("span", { text: fmt(row.likes) + " 赞" }));
      add(line, meta);
      add(list, line);
    });
    if (!(q.rows || []).length && !q.error) {
      add(list, h("div", { class: "cnd-sub", text: "0 条：这一组条件下没有命中的内容。" }));
    }
    add(wrap, list);

    var more = h("div", { class: "rmore", id: "rmore" });
    var shown = Number(q.returned) || 0;
    var total = Number(q.total) || 0;
    if (q.error) {
      add(more, h("span", { class: "cnt", text: "查询失败，没有可翻的页" }));
    } else if (shown < total) {
      add(more, [h("button", { class: "btn", id: "more", text: "再给 50 条" }),
        h("span", { class: "cnt", text: "已显示 " + fmt(shown) + " / " + fmt(total) })]);
    } else {
      // 到底了：稿子这里只有一行字。按钮留着但**真禁用**——它读的是服务端的
      // `matched`，`shown == total` 就是"没有下一批"，不是"灰着一个能用的东西"。
      add(more, [h("button", { class: "btn", id: "more", disabled: true,
                               title: "已经到底了：这一组条件下共 " + fmt(total) + " 条",
                               text: "再给 50 条" }),
        h("span", { class: "cnt", text: "已显示 " + fmt(shown) + " 条，到底了" })]);
    }
    add(wrap, more);
    return wrap;
  }

  /* ================================================================ 左栏分面 */

  function railTypeOn(key) {
    return Q.classes.indexOf(key) >= 0 && Q.classes.length < contentKinds().length;
  }

  function yearOn(year) {
    var since = compile().since;
    var until = compile().until;
    if (!since && !until) return false;
    if (since && year < Number(since.slice(0, 4))) return false;
    if (until && year > Number(until.slice(0, 4))) return false;
    return true;
  }

  function authorOn(id) {
    var all = allRows();
    for (var index = 0; index < all.length; index += 1) {
      var row = all[index];
      if (row.t === "field" && row.field === "author_id"
          && row.vals && row.vals.indexOf(id) >= 0) return true;
    }
    return false;
  }

  function facetNode(label, count, on, bar, attrs) {
    var node = h("div", { class: "facet" + (on ? " on" : ""), title: label });
    Object.keys(attrs || {}).forEach(function (key) { node.setAttribute(key, attrs[key]); });
    add(node, [h("div", { class: "fh" }, [h("span", { text: label }),
      h("i", { text: fmt(count) })]),
      h("div", { class: "fb" }, [h("i", { style: "width:" + bar + "%" })])]);
    return node;
  }

  function rail() {
    var bar = h("div", { class: "rail", id: "rail" });
    var facets = (D && D.facets) || {};
    var list = facets.types || [];
    var max = 0;
    list.forEach(function (one) { if (one.count > max) max = one.count; });
    add(bar, h("div", { class: "rail-h", text: "类型（= 查哪些类）" }));
    list.forEach(function (one) {
      add(bar, facetNode(one.label, one.count, railTypeOn(one.kind),
        Math.max(2, Math.round(one.count / (max || 1) * 100)), { "data-f": "type",
                                                                  "data-v": one.kind }));
    });

    var years = facets.years || [];
    var yearMax = 0;
    years.forEach(function (one) { if (one.count > yearMax) yearMax = one.count; });
    add(bar, h("div", { class: "rail-h sec", text: "年份" }));
    years.forEach(function (one) {
      add(bar, facetNode(String(one.year), one.count, yearOn(Number(one.year)),
        Math.max(2, Math.round(one.count / (yearMax || 1) * 100)),
        { "data-f": "year", "data-v": String(one.year) }));
    });

    var authors = facets.authors || [];
    var authorMax = 0;
    authors.forEach(function (one) { if (one.count > authorMax) authorMax = one.count; });
    add(bar, h("div", { class: "rail-h sec", text: "作者 · 前 10" }));
    authors.forEach(function (one) {
      add(bar, facetNode(one.name, one.count, authorOn(one.id),
        Math.max(2, Math.round(one.count / (authorMax || 1) * 100)),
        { "data-f": "author", "data-v": one.id }));
    });
    if (facets.error) {
      add(bar, h("div", { class: "mnote err", text: "分面读不到：" + facets.error }));
    }
    return bar;
  }

  /* ================================================================ 抽屉 / 浮层 / 说明 */

  function drawerNode() {
    // **id 不叫 `drawer`**：`app.js` 给旧抽屉挂了一条全局 escape（`getElementById("drawer")`
    // 存在就 `history.back()`）。稿子的抽屉是**页内**的（不写 URL），若沿用那个 id，
    // 按一下 Esc 会把页面导航走（实测：`about:blank`）。类名/结构照稿子，只换 id。
    var drawer = h("aside", { class: "drawer", id: "ml-drawer",
                              hidden: S.openRow ? null : true });
    if (!S.openRow) return drawer;
    var row = S.openRow;
    add(drawer, h("div", { class: "dr-h" }, [
      h("span", { class: "kind " + (row.cls || ""), text: row.typeLabel }),
      h("span", { class: "dr-id", text: "#" + row.src_id + "…"
        + String(row.src_id).slice(-2) }),
      h("span", { class: "hr" }, [h("span", { class: "x", id: "drx", text: "✕" })])
    ]));
    var body = h("div", { class: "dr-body" });
    add(body, h("div", { class: "sec" }, [h("h2", { class: "cw-title", text: row.title })]));
    add(body, h("div", { class: "sec" }, [
      h("div", { class: "cw-auth", text: row.author || row.author_id || "—" }),
      h("div", { class: "romark", text: "作者不可点（D-04：抽屉只读）" })]));
    var meta = h("div", { class: "cw-meta" });
    add(meta, [h("div", {}, ["发布 ", h("b", { text: row.date || "—" }),
      h("span", { class: "sep", text: "·" }), "赞同 ",
      h("b", { text: fmt(row.likes) })]),
    h("div", {}, ["观测 ", h("b", { text: row.observed_at || dateOnly(summary().observed_at) }),
      h("span", { class: "ann", text: "（第 " + (row.version !== undefined && row.version !== null
        ? fmt(row.version) : "—") + " 次提交）" })])]);
    add(body, h("div", { class: "sec" }, [meta]));
    var kv = h("div", { class: "kv" });
    // 出处：内容行自己没有"抓取来源"这一列（B-4 的缺口），能追到的是**它挂在哪个问题**下
    // （answer/comment 的 `question_id` / `answer_id`）。拿不到就写"总库 · <类>"，不编。
    var origin = row.question_id
      ? "总库 · 问题 #" + row.question_id
      : "总库 · " + (row.typeLabel || "内容");
    var versionText;
    if (row.historyError) versionText = "读不到：`mm-history` 失败";
    else if (row.versions === undefined || row.versions === null) versionText = "读数中…";
    /* D-100：界面上不出现内部编号（`#N`）。这里原来写的是"你看的是 #12"，
       改成"你看的是第 12 版"——与内容页抽屉同一句话，seq 本身仍可读，只是不带 `#`。 */
    else versionText = "共 " + row.versions.length + " 个 · 你看的是第 "
      + ((row.version !== undefined && row.version !== null) ? row.version : "—") + " 版";
    add(kv, [h("span", { class: "k", text: "出处" }),
      h("span", { class: "v", text: origin }),
      h("span", { class: "k", text: "版本" }),
      h("span", { class: "v", text: versionText })]);
    add(body, h("div", { class: "sec" }, [kv]));
    var paragraphs = row.paragraphs || [];
    var last = h("div", { class: "sec last" });
    var subtitle = h("div", { class: "sub" });
    add(subtitle, [h("span", { text: "正文" }),
      h("i", { text: "全文 · " + paragraphs.length + " 段" })]);
    var prose = h("div", { class: "prose" });
    paragraphs.slice(0, 12).forEach(function (text) {
      add(prose, h("p", { text: text.slice(0, 600) }));
    });
    add(last, [subtitle, prose]);
    add(body, last);
    add(drawer, [h("div", { class: "dr-scroll" }, [body]),
      h("div", { class: "dr-foot" }, [
        // 稿子这里只有按钮、没有事件；而项目纪律是"假按钮要禁用并写原因"
        // （`app.js:5-6`，`docs/21` §8.2 把这一条记成缺陷）。所以**禁用它**，
        // 原因同时写在 `title` 与旁边一行小字里——不接一个假实现，也不让它
        // 看起来像能点（`.mainlib .btn.dark` 会盖掉全局 `button[disabled]` 的灰）。
        h("button", { class: "btn dark", disabled: true,
                      style: "opacity:.45;cursor:not-allowed",
                      title: "不可用：这一条还没有接上写命令（mm-ws-add 只在区屏有入口）",
                      text: "加入我的区" }),
        h("span", { class: "romark",
                    text: "这一条还没有接上写命令（mm-ws-add 只在区屏有入口）；"
                      + "要加进区，请到区屏用「加进区」。" })])]);
    return drawer;
  }

  function tipNode() { return h("div", { class: "tip", id: "tip", hidden: true }); }

  function ovlNode() {
    var ovl = h("div", { class: "ovl", id: "ovl", hidden: true });
    add(ovl, h("div", { class: "ovl-p" }, [
      h("div", { class: "ovl-h" }, [h("b", { text: "库的管理" }),
        h("span", { class: "x", id: "ovlx", text: "✕" })]),
      h("div", { class: "ovl-b" }, [
        h("div", { class: "ovl-t", text: "管理员入口 · 占位层，本原型不进去" }),
        h("div", { class: "ovl-list", text: "收录 / 重抓 / 删除 / 配额 / 审计 / 账号" }),
        h("div", { class: "ovl-f" }, ["普通用户那里什么都没有：不是灰掉的按钮，是这个入口不存在。",
          h("br"), "真进去以后是一个独立的管理页，不影响总库的阅读形态。",
          h("br"), h("a", { class: "linkbtn", href: "#/admin", text: "进管理页 →" })])
      ])
    ]));
    return ovl;
  }

  function noteNode() {
    var note = h("div", { class: "note" });
    [["查 = 条件 + 算。", "总库没有「区」这一层，所以命令里没有 --workspace，其余和工作区里那套一样：五档字段、三族条件、或组、分组/聚类/月桶，最后落成一条能复制的命令。"],
     ["仪表上每个刻度都能按下去。", "四张图都有悬停读数，完好度那几行数字点一下就直接落成一条条件。"],
     ["权限差异是一个入口，不是一条工具条。", "普通用户看到的总库是完整的，不是「缺了什么」。"]]
      .forEach(function (pair) {
        add(note, [h("b", { text: pair[0] }), " ", pair[1], h("br")]);
      });
    return note;
  }

  /* ================================================================ XIO（导出 / 导入）
   *
   * 一套共用件，四处同一套：`static/screens/xio.js` 定义（`window.XIO`），本屏只填
   * 自家载荷里的数字与命令。菜单三项、浮层结构、文案都在共用件里，这里**不再各写一份**。
   */

  function xioExportSpan() {
    var q = query();
    return window.XIO.exportSpan({
      what: "查询结果 · 总库",
      n: fmt(q.returned) + " 条",
      total: "命中 " + fmt(q.total) + " 条",
      commit: "c " + String(summary().head) + " · 第 "
        + fmt(summary().head) + " 次提交（"
        + (summary().observed_at || "—").slice(0, 10) + "）",
      // 「复制命令」= 两步真链：`mm-relational` 取数落制品 → `mm-export` 交付三件套。
      // kind 取这一次真查的类，limit 取这一次真返回的条数；库路径优先用载荷给的
      // `store` / `app_db`（总库载荷今天还没有这两个字段 ⇒ 退到共用件里的兜底）。
      // `spec` 是**真导出**（`POST /api/export`）的条件：必须与这一屏展示的那次查询逐字相同
      // —— kinds / where / limit 都从载荷的 `query` 块取，不由这里另算一遍。
      spec: {
        kinds: (q.kinds && q.kinds.length ? q.kinds : (Q.classes || [])),
        where: q.where || null,
        limit: q.returned || null
      },
      command: window.XIO.chain("--kind " + (Q.classes.length ? Q.classes.join(" ")
        : "answer article pin") + " --limit " + fmt(q.returned), "MAINLIB_RESULT",
        { store: summary().store, app_db: summary().app_db })
    });
  }

  function xioImportSpan() {
    var known = (dash().picker_authors || []).slice(0, 2).map(function (one) {
      return one.name;
    }).join(",");
    return window.XIO.importSpan({ key: "author", has: known, face: "作者" });
  }

  /* ================================================================ 组装 */

  function shell() {
    var root = h("div", { class: "mainlib" });
    var box = h("div", { class: "shell" });
    // 稿子的结构是**两块都在 DOM 里**、用 `hidden` 互斥（不是条件渲染）：
    // `#shape`（仪表盘）与 `#results`（结果）互斥，`#rail` 只在结果态出现。
    var shape = frames();
    var resultBox = results();
    var railBox = rail();
    if (Q.queried) { shape.hidden = true; } else { resultBox.hidden = true; railBox.hidden = true; }
    add(box, [topbar(), qpanel(),
      h("div", { class: "body" }, [railBox,
        h("div", { class: "res", id: "res" }, [shape, resultBox])])]);
    add(root, [box, drawerNode(), tipNode(), ovlNode(), noteNode()]);
    return root;
  }

  function frames() {
    var wrap = h("div", { class: "frames", id: "shape" });
    add(wrap, header());
    add(wrap, timeBlock());
    add(wrap, h("div", { class: "blk" }, [h("div", { class: "two" }, [lorenzCell(), graphCell()])]));
    add(wrap, h("div", { class: "blk" }, [h("div", { class: "two" }, [wsHTML(), integrityCell()])]));
    add(wrap, h("div", { class: "frames-foot" }, [
      h("span", { class: "muted", text: "构成 · 时间 · 分布 · 完好度" }),
      h("span", { class: "dot", text: "·" }),
      h("span", { class: "muted", text: "最近入库 " + dateOnly(summary().observed_at) })]));
    return wrap;
  }

  /* ================================================================ 渲染入口 */

  function render(data) {
    D = data || {};
    var q = query();
    if (!Q.classes.length) Q.classes = (q.selected || contentKinds()).slice();
    return shell();
  }

  window.SCREENS = window.SCREENS || {};
  window.SCREENS["#/mainlib"] = { render: render, load: load, css: "mainlib" };

  /* ================================================================ 请求 */

  function params() {
    var compiled = compile();
    return {
      kinds: Q.classes.join(","),
      where: compiled.where.join(" and "),
      since: compiled.since || "", until: compiled.until || "",
      authors: compiled.authors.join(","), defects: compiled.defects.join(","),
      similar: compiled.similar || "",
      threshold: compiled.similar ? String(compiled.threshold) : "",
      rel: compiled.rel || "",
      user: compiled.user.join(","),
      compute: Q.compute, by: Q.groupBy, measure: Q.measure,
      random: Q.random ? 1 : 0,
      limit: Q.limit, offset: Q.offset,
      facets: Q.queried ? 1 : 0,
      // 面板里有语义条件时才算「这一条约 N 条」（否则白跑 N 条命令）
      semhits: hasSemRow() ? 1 : 0
    };
  }

  function hasSemRow() {
    var all = allRows();
    for (var index = 0; index < all.length; index += 1) {
      if (all[index].t === "sem") return true;
    }
    return false;
  }

  async function fetchPayload() {
    var query = new URLSearchParams();
    var values = params();
    Object.keys(values).forEach(function (key) {
      if (values[key] === "" || values[key] === null || values[key] === undefined) return;
      query.set(key, values[key]);
    });
    var url = "/api/mainlib" + (query.toString() ? "?" + query.toString() : "");
    var response = await fetch(url, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  /* 全站反馈层可能不在（`tests/js/dom_stub.js` 的 ctx 就没有 `feedback`）：取不到就
     静默降级，屏自己的错误面照写——反馈层是增强，不是硬依赖（`app.js:852-855`）。 */
  function feedback() {
    return (CTX && CTX.feedback) || window.FEEDBACK || null;
  }

  function toastBad(text) {
    var layer = feedback();
    if (layer && typeof layer.toast === "function") layer.toast(text, "bad");
  }

  /** 读失败**不毁屏**：上一份载荷还在屏幕上，就地加一条持久错误面。
   *
   * 以前这里是 `CTX.app.replaceChildren(h("p", …))`——整屏被一行字换掉，查询条、
   * 类 chip、结果行一起消失，失败一次就只能刷新（判据："失败之后页面仍然可操作"）。
   * 现在：有载荷 ⇒ 只往结果区顶部写已有的 `#mainlib-error`；没有载荷（首次装载）
   * 才整屏报错。短句进 toast，长句留在持久面（`docs/21` §3.1 的分工）。
   */
  function showLoadError(error) {
    // 过期装载（用户已经切到别的屏）不许写 DOM：否则会把新屏盖成这一屏的错误页。
    if (loadGeneration !== null && CTX && typeof CTX.isCurrent === "function"
        && !CTX.isCurrent(loadGeneration)) return;
    var message = String((error && error.message) || error || "未知错误");
    var host = CTX && CTX.app && CTX.app.querySelector
      ? CTX.app.querySelector("#results") : null;
    var res = CTX && CTX.app && CTX.app.querySelector
      ? CTX.app.querySelector("#res") : null;
    if (!host || !res || !D || !D.query) {
      // 首次装载就失败：屏幕上还没有"上一份载荷"可保，只能整屏报错。
      toastBad("读数失败：这一屏没能装载");
      CTX.app.replaceChildren(h("p", { class: "note error" }, "读数失败：" + message));
      return;
    }
    toastBad("读数失败，仍显示上一次的读数");
    var fail = document.getElementById("mainlib-error");
    if (!fail) fail = h("div", { class: "mnote err", id: "mainlib-error" });
    fail.replaceChildren(h("b", { text: "读数失败（这一屏保留的是上一次的载荷）： " }),
      message, "。可以重试，或改一个条件再查一次。");
    // 结果态放 `#rhead` 之下（与 `q.error` 那条错误面同一位置）；仪表盘态
    // `#results` 是 hidden，改放 `#res` 顶部——否则这句长话根本看不见。
    var container = host.hidden ? res : host;
    if (fail.parentNode !== container) {
      var head = document.getElementById("rhead");
      if (container === host && head && head.parentNode === host) {
        host.insertBefore(fail, head.nextSibling);
      } else {
        container.insertBefore(fail, container.firstChild);
      }
    }
  }

  async function reload(options) {
    var settings = options || {};
    if (pending && !settings.force) return;
    pending = true;
    var sequence = ++requestSeq;
    var wantsResults = settings.results === undefined ? Q.queried : settings.results;
    try {
      if (wantsResults) Q.queried = true;    // 先按结果态取分面，回来再按命中数收敛
      var data = await fetchPayload();
      if (sequence !== requestSeq) return;
      D = data;
      // `hasResult()`：命中变少、或者动了算，才算"有结果"；空条件回仪表盘。
      if (settings.results === undefined) {
        Q.queried = wantsResults && (hasAnyCond()
          || Number((data.query || {}).total) < Number((data.summary || {}).content_live));
      }
      var root = render(data);
      CTX.app.replaceChildren(root);
      mount(root);
      syncQH();
      if (window.requestAnimationFrame) window.requestAnimationFrame(syncQH);
      if (CTX.setMeta) {
        CTX.setMeta({ store_id: (data.summary || {}).store_id,
                      head: (data.summary || {}).head,
                      observed_at: (data.summary || {}).observed_at });
      }
      if (settings.flash) flashDone();
    } catch (error) {
      // 更晚的一次请求已经接管屏幕：这一条的失败已经是旧闻，别再盖一层错误面。
      if (sequence === requestSeq) showLoadError(error);
    } finally {
      pending = false;
    }
  }

  var GLOBALS = false;

  async function load(path, options, mine) {
    loadGeneration = (mine === undefined || mine === null) ? null : mine;
    // 这一屏按稿子画**整张页面**（含自己的 `.topbar`），全站那层壳交给 CSS 的
    // `html:has(.mainlib)` 收起来——**不用给 window 挂 `hashchange`**：
    // 测试桩 `tests/js/dom_stub.js` 的 `listeners.window[name]` 是**单槽**，
    // 后注册的会顶掉 `app.js` 的 `route`（实测：加载本文件后，`#/mainlib` 之后
    // 所有路由都渲染成空文本）。用 `:has()` 之后这件事变成纯 CSS 的、自动的。
    if (!GLOBALS) {
      GLOBALS = true;
      document.addEventListener("keydown", onKey);
      window.addEventListener("resize", syncQH);
    }
    Q.classes = [];
    Q.rows = []; Q.orGrp = null; Q.compute = "none";
    Q.queried = false; Q.random = false; Q.limit = 50; Q.offset = 0;
    Q.open = false; Q.showCmd = true; Q.openRow = null; Q.picker = null;
    S.openRow = null;
    await reload({ force: true, results: false });
  }

  /* ================================================================ 交互 */

  function mount(root) {
    REFS.root = root;
    if (root.__mounted) return;
    root.__mounted = true;
    root.addEventListener("click", onClick);
    root.addEventListener("input", onInput);
    root.addEventListener("change", onChange);
    root.addEventListener("mousemove", onMove);
  }

  function syncQH() {
    var panel = document.getElementById("qpanel");
    if (!panel || panel.offsetHeight === undefined) return;
    // 稿子把 `--qh` 设到**根元素**上；这一屏的变量落在 `.mainlib` 自己身上，
    // 所以两处都设：`.mainlib` 上那份会盖住继承下来的值。
    var root = REFS.root;
    if (root && root.style) root.style.setProperty("--qh", panel.offsetHeight + "px");
    if (document.documentElement && document.documentElement.style) {
      document.documentElement.style.setProperty("--qh", panel.offsetHeight + "px");
    }
  }

  function flashDone() {
    flashUntil = Date.now() + 500;
    var head = document.getElementById("rhead");
    var mark = document.getElementById("okmark");
    if (head && !document.getElementById("results").hidden) head.classList.add("flash");
    if (mark) mark.classList.add("on");
    setTimeout(function () {
      flashUntil = 0;
      var again = document.getElementById("rhead");
      if (again) again.classList.remove("flash");
      var mark2 = document.getElementById("okmark");
      if (mark2) mark2.classList.remove("on");
    }, 500);
  }

  function submit() {
    // 提交：文本条件在这里才生效（稿子 `commitText`），然后落到结果态
    allRows().forEach(function (row) {
      if (row.t === "sem") row.seedApplied = row.seed;
    });
    Q.queried = true; Q.random = false; Q.limit = 50; Q.offset = 0;
    reload({ force: true, results: true, flash: true }).then(function () {
      window.scrollTo(0, 0);
    });
  }

  function applyQuery() {
    // 稿子 `applyQuery`：`S.queried = hasResult()`——只有真筛出东西才进结果态。
    // 命中数是服务端算的，所以这里先按"有条件就试结果态"，回包再收敛（见 reload）。
    Q.queried = hasAnyCond();
    Q.limit = 50; Q.offset = 0;
    reload({ force: true });
  }

  function liveUpdate() {
    // 改一个输入：**不重建面板**（保焦点）；命中数回包后由 `render` 重新给。
    reload({ force: true });
  }

  function resetState() {
    Q.classes = contentKinds().slice();
    Q.rows = []; Q.orGrp = null;
    Q.compute = "none"; Q.groupBy = "author"; Q.measure = "count";
    Q.open = false; Q.picker = null;
    Q.queried = false; Q.random = false;
    Q.limit = 50; Q.offset = 0; S.openRow = null;
    hideTip();
  }

  function clearAll() {
    resetState();
    reload({ force: true, results: false }).then(function () { window.scrollTo(0, 0); });
  }

  function actAdd(kind) {
    if (kind === "addfield") { var added = mkField("author_id"); Q.rows.push(added); narrowForField(added.field); }
    if (kind === "addrel") Q.rows.push(mkRel());
    if (kind === "addsem") Q.rows.push(mkSem());
    if (kind === "oradd" && !Q.orGrp) Q.orGrp = { rows: [mkField("author_id")] };
    if (kind === "orfield" && Q.orGrp) Q.orGrp.rows.push(mkField("author_id"));
    if (kind === "orrel" && Q.orGrp) Q.orGrp.rows.push(mkRel());
    if (kind === "orsem" && Q.orGrp) Q.orGrp.rows.push(mkSem());
    applyQuery();
  }

  function runAct(act, node) {
    var row;
    switch (act) {
      case "cls": {
        var value = node.getAttribute("data-val");
        var at = Q.classes.indexOf(value);
        if (at >= 0) Q.classes.splice(at, 1); else Q.classes.push(value);
        Q.classes = contentKinds().filter(function (key) { return Q.classes.indexOf(key) >= 0; });
        applyQuery();
        return;
      }
      case "addfield": case "addrel": case "addsem": case "oradd":
      case "orfield": case "orrel": case "orsem":
        actAdd(act); return;
      case "delrow":
        delRow(node.getAttribute("data-row")); Q.picker = null; applyQuery(); return;
      case "rowfield":
        row = findRow(node.getAttribute("data-row"));
        if (!row) return;
        row.field = node.value;
        var spec = columnOf(row.field) || { ops: ["in"], vc: "pickauthor" };
        row.op = spec.ops[0];
        row.vals = []; row.a = ""; row.b = "";
        row.v = spec.vc === "enum" && spec.opts ? spec.opts[0][0] : "1";
        if (spec.vc === "date") { row.op = "dateBetween"; row.a = "2020-01-01"; row.b = "2022-12-31"; }
        narrowForField(row.field);
        Q.picker = null;
        applyQuery(); return;
      case "rowop":
        row = findRow(node.getAttribute("data-row"));
        if (!row) return;
        row.op = node.value;
        applyQuery(); return;
      case "rowv":
        row = findRow(node.getAttribute("data-row"));
        if (!row) return;
        row.v = node.value;
        liveUpdate(); return;
      case "rowfind":
        row = findRow(node.getAttribute("data-row"));
        if (!row) return;
        if (Q.picker === row.id) { Q.picker = null; rerender(); }
        else { Q.picker = row.id; rerender(); focusPicker(); }
        return;
      case "pickitem":
        row = findRow(node.getAttribute("data-row"));
        if (!row) return;
        var picked = node.getAttribute("data-val");
        if (row.vals.indexOf(picked) < 0) row.vals.push(picked);
        narrowForField(row.field);
        Q.picker = null;
        applyQuery(); return;
      case "delval":
        row = findRow(node.getAttribute("data-row"));
        if (!row) return;
        var index = row.vals.indexOf(node.getAttribute("data-val"));
        if (index >= 0) row.vals.splice(index, 1);
        applyQuery(); return;
      case "relstart": {
        row = findRow(node.getAttribute("data-row"));
        if (!row) return;
        var list = dash().picker_authors || [];
        var at2 = list.map(function (one) { return one.id; }).indexOf(row.start);
        var next = list[(at2 + 1) % list.length] || { id: "", name: "" };
        row.start = next.id; row.startName = next.name;
        row.expanded = false; row.total = 0;
        applyQuery(); return;
      }
      case "expandrel":
        row = findRow(node.getAttribute("data-row"));
        if (!row || row.busy) return;
        row.busy = true;
        rerender();
        expandRelation(row);
        return;
      case "togglecmd": Q.showCmd = !Q.showCmd; rerender(); return;
      case "copycmd": copyText(cmdString(), function () {
        Q.copied = true; rerender();
        setTimeout(function () { Q.copied = false; rerender(); }, 1200);
      }); return;
      case "setcompute": Q.compute = node.getAttribute("data-mode"); applyQuery(); return;
      case "collapse": Q.open = false; rerender(); return;
      default: return;
    }
  }

  async function expandRelation(row) {
    try {
      Q.rows.forEach(function (one) {
        if (one.id === row.id) { one.expanded = false; }
      });
      row.expanded = true;
      var data = await fetchPayload();
      D = data;
      row.busy = false;
      row.total = Number((data.query.rel && data.query.rel.total) || 0);
      row.expanded = !(data.query.rel && data.query.rel.error);
      rerender();
    } catch (error) {
      row.busy = false;
      rerender();
    }
  }

  function rerender() {
    if (!D) return;
    // 重新渲染 = **新 root + 新监听器**：`render()` 每次都给一棵新树，所以这里必须
    // 重新 `mount()`（早先在这里预先打了 `__mounted` 标记，于是 `mount()` 直接
    // 早退——新树上一条监听器都没有，面板里所有按钮都"点了没反应"）。
    var root = render(D);
    CTX.app.replaceChildren(root);
    mount(root);
    syncQH();
    if (window.requestAnimationFrame) window.requestAnimationFrame(syncQH);
  }

  function focusPicker() {
    var box = document.querySelector(".popbox .psearch");
    if (box && box.focus) box.focus();
  }

  function onClick(event) {
    var target = event.target;
    if (!target || !target.closest) return;

    // XIO（导入 / 导出）在共用件里用 document 级 capture 监听接管（`static/screens/xio.js`），
    // 走到这里就说明不是那套控件。

    var act = target.closest("[data-act]");
    if (act && act.closest("#qbuild")) {
      event.preventDefault();
      if (act.tagName === "SELECT") return;   // select 走 change
      runAct(act.getAttribute("data-act"), act);
      return;
    }

    var defect = target.closest("[data-defect]");
    if (defect && defect.getAttribute("data-defect")) {
      var code = defect.getAttribute("data-defect");
      Q.rows = Q.rows.filter(function (row) {
        return !(row.t === "field" && row.field === "defect_tag");
      });
      var row = mkField("defect_tag");
      row.v = { multi_version: "multiver", no_vector: "novector", dangling: "dangling" }[code];
      if (row.v) Q.rows.push(row);
      Q.classes = contentKinds().slice();
      // 稿子这里**不开面板**：读数点一下就直接落成结果（面板收起，`.qsum` 里多一条条件）。
      applyQuery();
      return;
    }

    if (target.closest("#qgo")) { Q.open = !Q.open; rerender(); return; }
    if (target.closest("#runq")) { submit(); return; }
    if (target.closest("#back") || target.closest("#clear")) { clearAll(); return; }
    if (target.closest("#ovlx") || target.closest("#ovl")) {
      document.getElementById("ovl").hidden = true; return;
    }
    if (target.closest("#switch button")) return;   // 只读指示（角色来自会话）

    var cseg = target.closest(".cseg");
    if (cseg) {
      Q.classes = [cseg.getAttribute("data-type")];
      applyQuery(); return;
    }

    var facet = target.closest(".facet");
    if (facet) {
      var field = facet.getAttribute("data-f");
      var value = facet.getAttribute("data-v");
      if (field === "type") {
        var at = Q.classes.indexOf(value);
        if (at >= 0) { if (Q.classes.length > 1) Q.classes.splice(at, 1); }
        else Q.classes.push(value);
        applyQuery();
      }
      if (field === "year") {
        var year = Number(value);
        var on = yearOn(year);
        Q.rows = Q.rows.filter(function (row) {
          return !(row.t === "field" && row.field === "created_at");
        });
        if (!on) {
          var dateRow = mkField("created_at");
          dateRow.op = "dateBetween";
          dateRow.a = year + "-01-01";
          dateRow.b = year + "-12-31";
          Q.rows.push(dateRow);
        }
        applyQuery();
      }
      if (field === "author") {
        var was = authorOn(value);
        Q.rows = Q.rows.filter(function (row) {
          return !(row.t === "field" && row.field === "author_id");
        });
        if (!was) {
          var authorRow = mkField("author_id");
          authorRow.vals = [value];
          Q.rows.push(authorRow);
          // 与 `addfield` 同一条理由：`question` 没有 `author_id`，勾着它这一条查不了。
          narrowForField("author_id");
        }
        applyQuery();
      }
      return;
    }

    if (target.closest("#rand")) {
      // 稿子：`clearAll()` 之后 `queried + random`，50 条无条件
      resetState();
      Q.queried = true; Q.random = true; Q.limit = 50; Q.offset = 0;
      reload({ force: true, results: true });
      return;
    }

    if (target.closest("#more")) {
      Q.limit += 50;
      reload({ force: true });
      return;
    }

    var rowNode2 = target.closest(".row");
    if (rowNode2) {
      var index = Number(rowNode2.getAttribute("data-i"));
      var rows = (D.query && D.query.rows) || [];
      if (rows[index]) openDrawer(rows[index]);
      return;
    }

    if (target.closest("#adminlink")) {
      // 稿子这里开的是**占位层**（原型不进去）；产品里真正的管理面在 `#/admin`，
      // 所以占位层照旧弹（外观一致），层里多一个「进管理页 →」的真入口。
      event.preventDefault();
      var overlay = document.getElementById("ovl");
      if (overlay) overlay.hidden = false;
      return;
    }

    if (target.closest("#drx")) {
      S.openRow = null; rerender(); return;
    }
  }

  /** 点一行：先把抽屉打开（本行数据已经在手里），再补 `mm-history` 的版本序列。 */
  async function openDrawer(row) {
    S.openRow = row;
    rerender();
    try {
      var data = await CTX.api("/api/mainlib?row=" + encodeURIComponent(row.kind)
        + "/" + encodeURIComponent(row.src_id));
      if (S.openRow !== row) return;
      row.versions = Array.isArray(data.versions) ? data.versions : [];
      row.observed_at = data.observed_at;
      row.historyError = data.error;
      row.version = data.live && data.live.seq !== undefined ? data.live.seq : null;
      rerender();
    } catch (error) {
      row.versions = [];
      row.historyError = String(error.message || error);
      rerender();
    }
  }

  function onInput(event) {
    var target = event.target;
    if (!target || !target.getAttribute) return;
    var act = target.getAttribute("data-act");

    if (act === "picksearch") {
      var text = String(target.value || "").toLowerCase();
      var box = target.parentNode;
      var list = box.querySelectorAll(".pi");
      for (var index = 0; index < list.length; index += 1) {
        list[index].hidden = Boolean(text)
          && String(list[index].textContent || "").toLowerCase().indexOf(text) < 0;
      }
      return;
    }
    if (act === "rownum" || act === "rowdate") {
      var row = findRow(target.getAttribute("data-row"));
      if (!row) return;
      row[target.getAttribute("data-part")] = target.value;
      liveUpdate();
      return;
    }
    if (act === "rowhops") {
      var hopRow = findRow(target.getAttribute("data-row"));
      if (!hopRow) return;
      hopRow.hops = clamp(Number(target.value) || 1, 1, 3);
      hopRow.expanded = false; hopRow.total = 0;
      liveUpdate();
      return;
    }
    if (act === "semseed") {
      var semRow = findRow(target.getAttribute("data-row"));
      if (!semRow) return;
      semRow.seed = target.value;
      var hint = document.getElementById("semhint-" + semRow.id);
      if (hint) hint.style.display = semRow.seed !== semRow.seedApplied ? "" : "none";
      return;
    }
    if (act === "semthr") {
      var thrRow = findRow(target.getAttribute("data-row"));
      if (!thrRow) return;
      thrRow.thr = Number(target.value);
      var label = document.getElementById("semlab-" + thrRow.id);
      if (label) label.textContent = "≥ " + Number(thrRow.thr).toFixed(2);
      liveUpdate();
      return;
    }
  }

  function onChange(event) {
    var target = event.target;
    if (!target || !target.getAttribute) return;
    var act = target.getAttribute("data-act");
    if (act === "rowfield") { runAct("rowfield", target); return; }
    if (act === "rowop") { runAct("rowop", target); return; }
    if (act === "rowv") { runAct("rowv", target); return; }
    if (act === "rowdir") {
      var row = findRow(target.getAttribute("data-row"));
      if (!row) return;
      row.dir = target.value;
      row.expanded = false; row.total = 0;
      applyQuery();
      return;
    }
    if (act === "semfrom") {
      var semRow = findRow(target.getAttribute("data-row"));
      if (!semRow) return;
      semRow.from = target.value;
      if (target.value) {
        semRow.seed = target.value;
        semRow.seedApplied = target.value;
        semRow.thr = semRow.thr;
      }
      applyQuery();
      return;
    }
    if (act === "groupby") { Q.groupBy = target.value; applyQuery(); return; }
    if (act === "measure") { Q.measure = target.value; applyQuery(); return; }
  }

  function onKey(event) {
    if (event.key === "Enter") {
      var target = event.target;
      if (target && target.closest && target.closest("#qbuild")) {
        event.preventDefault();
        submit();
      }
      return;
    }
    if (event.key !== "Escape") return;
    // 稿子的 Esc 阶梯：XIO 浮层 → ovl → picker → 回仪表盘。
    // XIO 那一级在共用件里（`static/screens/xio.js`）capture 阶段就处理掉了。
    var ovl = document.getElementById("ovl");
    if (ovl && !ovl.hidden) { ovl.hidden = true; return; }
    if (Q.picker) { Q.picker = null; rerender(); return; }
    clearAll();
  }

  /* ---- 悬停读数（稿子：x+14 / y+16，右侧翻左、下侧翻上） ---- */
  function showTip(html, x, y) {
    var tip = document.getElementById("tip");
    if (!tip) return;
    tip.textContent = "";
    var text = h("span");
    add(text, html);
    tip.appendChild(text);
    tip.hidden = false;
    var width = tip.offsetWidth || 0;
    var height = tip.offsetHeight || 0;
    var left = x + 14;
    var top = y + 16;
    if (left + width > window.innerWidth - 8) left = x - width - 12;
    if (top + height > window.innerHeight - 8) top = y - height - 12;
    tip.style.left = Math.max(4, left) + "px";
    tip.style.top = Math.max(4, top) + "px";
  }

  function hideTip() {
    var tip = document.getElementById("tip");
    if (tip) tip.hidden = true;
  }

  function zoneTip(zone, event) {
    var kind = zone.getAttribute("data-tipzone");
    var rect = zone.getBoundingClientRect();
    var fraction = clamp((event.clientX - rect.left) / (rect.width || 1), 0, 1);
    if (kind === "line") {
      var list = months();
      var index = Math.round(fraction * monthDen());
      var item = list[clamp(index, 0, list.length - 1)];
      if (!item) return "";
      var probe = h("span");
      add(probe, [item.ym, " · ", h("b", { text: fmt(item.c) }), " 条"]);
      return probe;
    }
    if (kind === "band") {
      var observed = observedReading();
      var text = h("span");
      add(text, [observed.date, " · ",
        h("b", { text: fmt(observed.total) }), " 条",
        h("span", { style: "color:#B3ACA0",
                    text: " · " + fmt(observed.commits) + " 次观测" })]);
      return text;
    }
    if (kind === "lorenz") {
      var share = Math.pow(Math.max(0.004, fraction), 0.2343);
      var pct = fraction * 100;
      var node = h("span");
      add(node, ["前 " + (pct < 10 ? pct.toFixed(1) : Math.round(pct)) + "% 的作者 → ",
        h("b", { text: Math.round(share * 100) + "%" }), " 的内容"]);
      return node;
    }
    return "";
  }

  function onMove(event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var item = target.closest("[data-tip]");
    if (item) { showTip(item.getAttribute("data-tip"), event.clientX, event.clientY); return; }
    var zone = target.closest("[data-tipzone]");
    if (zone) {
      var html = zoneTip(zone, event);
      if (html) { showTip(html, event.clientX, event.clientY); return; }
    }
    hideTip();
  }

  /* ---- 复制 ---- */
  function copyText(text, done) {
    try {
      var area = h("textarea");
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

  
})();
