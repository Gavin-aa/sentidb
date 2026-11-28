/* 区（工作区）那一屏 —— **1:1 复刻** `docs/design/mockups/21-prototype-v7-io.html`。
 *
 * 稿子是唯一标准：结构（phead / band / progress / toolbar / qpanel / body(rail,res,drawer) /
 * modalhost / pkhost / tip）、文案（逐字）、CSS 数值（字号 / 行高 / 间距 / 色值 / 栅格比例）、
 * 交互（每一个 `data-act`）都照它。作用域是 `.ws-screen`（`screens/README.md` 第 1 条），
 * **值一个都不许改**：改的是"这一格在真数据上怎么算"，不是"它长什么样"。
 *
 * ## 不许"顺手优化"的五条（下一个人最容易改坏的）
 *
 * 1. **0 个 `@media`**：稿子没有断点（实测 `@media` 出现 0 次）。窄屏靠 `.res{min-width:0}`
 *    + `overflow`，不靠断点。加断点 = 改变稿子的排版规则。
 * 2. **0 处圆角**：全站方角（`border-radius` 只出现在滑杆拇指、`.legend i` 的圆点、
 *    `circle.dot`）。加圆角 = 换了一套设计语言。
 * 3. **发丝线是 1px**（`--ws-rule #E4DFD5` / `--ws-rule-soft #EFEBE3` / `#E8E2D6`）：
 *    不许用 `box-shadow` 冒充分隔线（`.menu` / `.popbox` 的阴影是浮层投影，不是分隔线）。
 * 4. **数字 `tabular-nums` 且右对齐**（`.num` / `.count` / `.share`）：等宽数字是这一屏的
 *    读法，`1,235` 与 `1235` 在等宽下才对得齐。
 * 5. **`.cb` 上的点击不开抽屉**（选中 ≠ 打开）：`stopPropagation` 是这一格的语义。
 *
 * ## 数据从哪来（**一条都不许在页面里算**）
 *
 * 一次 `GET /api/workspace`（`views.workspace`）→ 里面每条命令各管一块：
 * 字段条件 → `mm-relational --where`；语义 → `--statement 'FIND … SIMILAR "…"'`；
 * 关系 N 跳 → `mm-graph --seed … --hops …`（展开出来的作者落成 `author_id in […]`）；
 * 混合 → `mm-hybrid --follower … --query … -k … --order …`；聚类 → `mm-events --similarity`；
 * 分组 → `mm-agg --where <同一个谓词> --by … --measure …`；分面 → `mm-agg --by author_id @year`；
 * 人 → `mm-relational --kind user --where src_id in […]`；列 → `mm-profile --kind …`。
 */
(function () {
  "use strict";

  /* ============================================================ 0 · 常量（照稿子抄） */

  /* 稿子 21 的 `clsChips` 是 `KIND_ORDER.map(...)` —— **固定全渲染**，不管区里有没有那一类。
     所以这里是**全集**（库里的 6 类，`mm-info --json → live` 的键）：区里没有的那几类照样可点，
     点下去查出 0 条也是真结果（"这个区里没有这一类"本来就是可查的）。 */
  var KIND_ALL = ["answer", "article", "pin", "question", "comment", "user"];
  var KIND_ORDER = KIND_ALL;
  /*: 开屏选中哪几类 —— **稿子的初值**（`21` L1400 `state.classes: ['answer','article']`）。
     开屏就是多选，不是单选：这是"选择模型"的第一条可观察事实。 */
  var DEFAULT_CLASSES = ["answer", "article"];
  var KIND_META = {
    answer: { label: "回答", cls: "a", color: "#2C5D4F" },
    article: { label: "文章", cls: "b", color: "#6B5A2E" },
    pin: { label: "想法", cls: "c", color: "#4A4A6B" },
    idea: { label: "想法", cls: "c", color: "#4A4A6B" },
    question: { label: "问题", cls: "d", color: "#7A5230" },
    comment: { label: "评论", cls: "e", color: "#3F5560" },
    user: { label: "用户", cls: "f", color: "#6E6A62" }
  };
  var GROUP_LABEL = { author: "作者", year: "年份", kind: "类型" };
  var MEASURE_LABEL = { count: "条数", avgVote: "平均赞", median: "中位数" };
  var VIEWS = [
    { k: "table", label: "表" },
    { k: "field", label: "分布" },
    { k: "graph", label: "关系" },
    { k: "timeline", label: "时间" }
  ];
  var HYBRID_ORDER = ["auto", "graph_first", "relational_first", "vector_first"];
  /* 「加东西」的类型清单：照稿子 `ENTITY_ORDER` / `ENTITY_LABEL`。`user` 在第一位
     （它是唯一能"加一个人进来"的实体），其余按内容的种类排。 */
  var ENTITY_ORDER = ["user", "answer", "article", "idea", "question", "comment"];
  var ENTITY_LABEL = { user: "用户", answer: "回答", article: "文章", idea: "想法",
    question: "问题", comment: "评论" };
  var OP_LABEL = {
    "==": "等于", "!=": "不等于", ">=": "不小于", "<=": "不大于",
    between: "介于", in: "在…里", notin: "不在…里", dateBetween: "介于", before: "早于", after: "晚于"
  };
  /* 列的"取值形态"：照稿子 `COLS` 的四类（枚举 / 是否 / 数值区间 / 日期区间）+ 键集。
     键集（`key`）走选择器（作者 / 问题）；`num`/`date` 走两个输入框。 */
  var COLUMN_FORMS = {
    author_id: { form: "key", picker: "author", label: "作者" },
    question_id: { form: "key", picker: "question", label: "问题" },
    src_id: { form: "key", picker: null, label: "主码" },
    created_at: { form: "date", label: "创建时间" },
    updated_at: { form: "date", label: "更新时间" },
    is_org: { form: "bool", label: "是机构" },
    is_vip: { form: "bool", label: "是会员" },
    is_collapsed: { form: "bool", label: "被折叠" },
    is_paid: { form: "bool", label: "是付费" },
    is_deleted: { form: "bool", label: "已删除" },
    gender: { form: "enum", label: "性别", opts: [["1", "男"], ["-1", "女"], ["0", "其它"]] }
  };
  var TIERS = ["议题", "人群", "时间", "规模", "状态"];
  var TIER_OF = {
    author_id: "议题", question_id: "议题", gender: "人群", is_org: "人群", is_vip: "人群",
    follower_count: "规模", answer_count: "规模", articles_count: "规模",
    created_at: "时间", updated_at: "时间",
    voteup_count: "规模", like_count: "规模", comment_count: "规模",
    is_collapsed: "状态", is_paid: "状态", state: "状态", is_deleted: "状态"
  };
  /* 稿子字段下拉里的那 15 项（`select.sel.fl` 实测：15 个 `<option>`，其中 6 个
     `disabled`）。**列在、但这一类的行上没有**的要留在清单里并禁用——用户的要求是
     "其余 disabled 并在 title 写清原因"，不是"从清单里删掉"。 */
  var MOCKUP_COLUMNS = ["author_id", "question_id", "gender", "is_org", "is_vip",
    "follower_count", "answer_count", "articles_count", "created_at", "voteup_count",
    "like_count", "comment_count", "is_collapsed", "is_paid", "state"];
  /* 这些列**不在内容行上**：它们属于别的 entity。原因里点名"它是哪一类的列"，
     读者才知道该去勾哪一类（而不是以为这一列不存在）。 */
  var COLUMN_FAMILY = {
    gender: "用户", is_org: "用户", is_vip: "用户", follower_count: "用户",
    answer_count: "用户", articles_count: "用户", state: "想法（收藏）"
  };
  var PAGE_LIMIT = 50;

  /* ============================================================ 0 · 危险动作的上膛

     **每一条「真写」的动作都两次确认**（点第一下只上膛，第二下才发）。

     这不是讲究，是两条成员被删掉换来的：`2026-11-17T09:22:23Z` 与
     `2026-11-17T23:50:47Z` 各删掉一条（`mm-ws-remove answer/…`，审计表有行）。
     两次都不是有人想删——是「移出」这个字看起来像"选中/移开"，点一下就没了。

     所以三处「移出」（行悬停、抽屉、批量）共用这一个助手：
       * 第一下：文案换成「再点一次确认…」，不发请求
       * 第二下：才真发
       * `Esc` / 点到别处 / 换屏：撤销上膛。**上膛留着，下一次误点就是真删。**
     `reader.js` 里有它自己的一份（那是另一个抽屉），两处都要有——只修一处
     就等于没修：从区屏点行进的是这一个。
  */
  var arming = null;

  function disarmArming() {
    if (!arming) return;
    var armed = arming;
    arming = null;
    if (armed.button) armed.button.textContent = armed.base;
    if (armed.onDisarm) armed.onDisarm();
  }

  /** 把 `button` 变成「两次确认」。`armedText` 是上膛后的文案。 */
  function armToConfirm(button, baseText, armedText, run, onDisarm) {
    button.addEventListener("click", function (event) {
      if (event && event.stopPropagation) event.stopPropagation();
      if (arming && arming.button === button) {
        /* 第二下：**先撤上膛再跑**，跑的过程里再点也不会重复发。 */
        arming = null;
        button.textContent = baseText;
        run();
        return;
      }
      disarmArming();
      button.textContent = armedText;
      arming = { button: button, base: baseText, at: Date.now(), onDisarm: onDisarm };
    });
  }

  /* `Esc` 撤销上膛，**不顺手关抽屉**（"取消上膛"和"退出这一屏"是两件事）。 */
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" && event.keyCode !== 27) return;
    if (!arming) return;
    event.stopPropagation();
    event.preventDefault();
    disarmArming();
  }, true);

  /* 点「上膛按钮」以外的地方也算改主意。`< 60ms` 是同一次点击冒泡上来的，不算。 */
  document.addEventListener("click", function (event) {
    if (!arming) return;
    var target = event.target;
    if (target === arming.button) return;
    if (arming.button && arming.button.contains && arming.button.contains(target)) return;
    if (Date.now() - arming.at < 60) return;
    disarmArming();
  }, true);

  /* ============================================================ 1 · 状态 */

  var state = {
    wsId: "main",
    data: null,
    ready: false,                    /* 载荷到没过：**没到之前一律用占位，不许写"没有"** */
    error: null,
    mode: "content",                 /* content | people */
    classes: [],                     /* 查哪些类（多选，→ `--kind a b`） */
    rows: [],                        /* 顶层「并且」条件 [{id, t:'field'|'rel'|'sem', …}] */
    extra: [],                       /* 不由条件行拥有的谓词片段 */
    yearPick: null,                  /* 左栏年份分面的选中项（单选；再点取消） */
    authorPicks: [],                 /* 左栏作者分面选中的 author_id（多选） */
    clusterPick: null,               /* 从「分布」里点进来的一团 {label, src_ids, from, to} */
    clPoint: null,                   /* 分布视图里点中的**一个点**（浮层的 src_id；簇浮层用 clSel） */
    rawWhere: "",                    /* 地址栏带来的、页面认不出的那一段（照实显示） */
    orGrp: null,                     /* {id, rows:[…]} 或组，至多一个 */
    hybrid: null,                    /* {order, follower, query, k, voteup} 三段模板 */
    compute: "none",                 /* none | group | cluster | month */
    applied: "none",                 /* 上一次真正发出去的那一档（dirty 判定） */
    groupBy: "author",               /* author | year | kind */
    measure: "avgVote",              /* count | avgVote | median（**稿子缺省是「平均赞」**） */
    sort: { key: "created_at", dir: "desc" },   /* 稿子 `state.sort`，三档 */
    similarity: null,                /* 聚类阈值（载荷给了就跟它） */
    view: "table",                   /* table | field | graph | timeline */
    panelOpen: true,
    showCmd: false,
    showPlan: false,
    copied: false,
    sel: {},                         /* key → row */
    selOrder: [],
    drawer: null,                    /* {title, rows, note, kind, srcId, zone} */
    drawerZone: false,               /* 抽屉里「加进另一个区 ▾」开着没 */
    modal: null,                     /* {tab} */
    picker: null,                    /* {kind, q, act, rowId} */
    tip: null,                       /* {title, sub, x, y} */
    zoneMenu: false,
    topZones: false,                 /* 页头「切换区」的下拉 */
    naming: false,
    band: null,                      /* {text, error} */
    limit: PAGE_LIMIT,               /* 这一屏要几条（`--limit`，上限 200；稿子没有翻页，这里是"再看 50 条"） */
    busy: 0,
    slow: null,
    peopleFacet: { org: null, gender: null, tier: null, content: null },
    /* ---- 人模式的条件构建器（稿子 `state.pRows` / `pGroup` / `pMeasure`，L1403-1405）----
     *
     * `pRows` 是**人模式自己的条件行**（`t:'field'|'rel'`），与内容模式的 `state.rows`
     * 互不相干：人没有时间列、没有正文向量，字段集与运算符都不同（见 `P_FIELDS`）。
     * 以前这一整块没渲染 → 人模式加不了任何条件。 */
    pRows: [],
    pGroup: "none",                  /* none | org | gender | tier */
    pMeasure: "avgFollow",           /* avgFollow | count */
    relSets: {},                     /* 条件行 id → 展开出来的 author_id 列表 */
    pBusy: null,
    /* ---- 加东西浮层（稿子 `state.add`）---- */
    add: {
      mode: "manual",                /* manual | search */
      tab: "content",                /* content | user | question */
      key: "", keyState: null, url: "",
      q: "", sMode: "literal",       /* semantic | literal（字面 = `body_text contains`） */
      kinds: { answer: true, article: true, idea: true, question: true, comment: true },
      y0: null, y1: null,            /* 年份窗口（null = 不限） */
      cart: []                       /* [{id, kind, label, src_id}] 待签收 */
    },
    /* ---- 分布视图的簇图（稿子 `clSel` / `clSeed`）---- */
    clSel: null,
    clSeed: 0
  };

  var rowSeq = 10;
  var ctxRef = null;
  /* **这一次装载的代际号**（`external.load(path, params, mine)` 的第三个参数）。
   *
   *  这一屏是**唯一**写地址栏的屏（`mainlib/reader/admin` 都不写），所以过期装载
   *  最坏的后果在它身上：路由已经从 `#/workspace/…` 换成 `#/admin`，屏幕上画的是
   *  admin，而一个**上一代**的 `refresh()` 回来把 hash 写回工作区——刷新和复制链接
   *  于是都指向错的那一屏。写地址栏之前先问 `ctx().isCurrent(myGeneration)`。 */
  var myGeneration = null;

  /** 这一次装载还是不是当前那一次（`null` = 老 app.js 没给代际号，一律放行）。 */
  function stillCurrent() {
    if (myGeneration === null) return true;
    var context = ctx() || {};
    if (typeof context.isCurrent !== "function") return true;
    return Boolean(context.isCurrent(myGeneration));
  }

  function ctx() { return ctxRef || window.SCREEN_CTX; }
  function el(tag, attrs, text) { return ctx().el(tag, attrs, text); }
  function fmt(value) { return ctx().fmt(value); }
  function num(value) { return ctx().fmt(value); }

  /* ============================================================ 2 · 小工具 */

  function kindMeta(kind) {
    return KIND_META[kind] || { label: String(kind), cls: "", color: "#6E6A62" };
  }
  function classesLabel(kinds) {
    return (kinds || []).map(function (kind) { return kindMeta(kind).label; }).join("、");
  }
  function fmtNum(value) {
    if (value === null || value === undefined) return "—";
    return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  }
  function fixed(value, digits) {
    if (value === null || value === undefined || !isFinite(Number(value))) return "—";
    return Number(value).toFixed(digits);
  }
  function text(value) { return value === null || value === undefined ? "" : String(value); }
  function esc(value) { return text(value); }

  /** epoch 秒 → `YYYY-MM`（用载荷自报的时区，不用浏览器本地时区）。 */
  function monthOf(value) {
    if (value === null || value === undefined || value === "") return "";
    var stamp = Number(value);
    if (!isFinite(stamp)) {
      var asText = String(value);
      return /^\d{4}-\d{2}/.test(asText) ? asText.slice(0, 7) : "";
    }
    var zone = ((state.data || {}).facets || {}).years_timezone || "Asia/Shanghai";
    try {
      var parts = new Intl.DateTimeFormat("zh-CN", {
        timeZone: zone, year: "numeric", month: "2-digit"
      }).formatToParts(new Date(stamp * 1000));
      var year = parts.filter(function (p) { return p.type === "year"; })[0];
      var month = parts.filter(function (p) { return p.type === "month"; })[0];
      if (year && month) return year.value + "-" + month.value;
    } catch (error) { /* 时区表缺失：退到 UTC，页面上仍是一个真月份 */ }
    var moment = new Date(stamp * 1000);
    return moment.getUTCFullYear() + "-" + ("0" + (moment.getUTCMonth() + 1)).slice(-2);
  }

  function dateOf(value) {
    if (value === null || value === undefined || value === "") return "—";
    var stamp = Number(value);
    if (!isFinite(stamp)) return String(value);
    var zone = ((state.data || {}).facets || {}).years_timezone || "Asia/Shanghai";
    try {
      return new Intl.DateTimeFormat("zh-CN", {
        timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit"
      }).format(new Date(stamp * 1000)).replace(/\//g, "-");
    } catch (error) {
      return new Date(stamp * 1000).toISOString().slice(0, 10);
    }
  }

  /** 把"做不了的原因"洗成人话：去掉 markdown 记号与内部决策编号（`B-10：` / `D-100：`）。 */
  function cleanReason(text) {
    var body = String(text || "");
    body = body.replace(/\*\*/g, "");
    body = body.replace(/^[A-Z]-\d+：\s*/, "");
    return body;
  }

  function disabledEntry(key) {
    var list = ((state.data || {}).disabled) || [];
    for (var i = 0; i < list.length; i++) {
      if (list[i].key === key) return list[i];
    }
    return null;
  }

  function band(textValue, isError) {
    state.band = { text: textValue, error: Boolean(isError), at: Date.now() };
    paint();
    var mine = state.band;
    window.setTimeout(function () {
      if (state.band === mine) { state.band = null; paint(); }
    }, 9000);
  }

  /*: 全站反馈层（`static/feedback.js` → `window.FEEDBACK`）。**允许它不在**：没加载到
     就当这一层不存在，屏内 `.band` 照旧写——反馈层不能变成这一屏的硬依赖
     （`app.js` 里 `SCREEN_CTX.feedback` 也允许是 `null`，docs/21 §7 同一条精神）。 */
  function fb() {
    var context = null;
    try { context = ctx(); } catch (error) { context = null; }
    return (context && context.feedback) || window.FEEDBACK || null;
  }

  /** B 级的一句轻提示：1.5 s 自消、最多两行（≈30 汉字）。
   *
   *  **超过 30 字就不该走这里**：那条 toast 1.5 s 读不完 = 写了没人读（docs/21 §3.1）。
   *  读数类的长文案（检查更新的"区锚 … → 总库 …"就是 60+ 字）继续写回 `.band`，
   *  toast 只负责"这一下点成功了"这一句。这里的截断是**兜底**：正常文案都在 30 字内，
   *  它只防将来有人把一整段命令回执塞进来。
   *
   *  **只给成功用**：失败不 toast，原因仍由 `.band` 写（docs/21 §2.5「条只报状态，
   *  原因由屏写」）——`mm-ws-remove` 的 stderr 常带整段命令原文，塞进 1.5 s 等于扔掉。 */
  function toastOf(textValue) {
    var layer = fb();
    if (!layer || typeof layer.toast !== "function") return;
    var body = String(textValue || "");
    if (body.length > 30) body = body.slice(0, 29) + "…";
    try { layer.toast(body); } catch (error) { /* 反馈层坏了不许影响这一屏 */ }
  }

  /* ============================================================ 3 · 条件 → 谓词 */

  /*: 载荷 `columns.items[].kind` 的词表：`number` / `string` / `bool` …（`mm-profile` 的口径）。
      **原来这里只认 `int` / `real`**，而实际词是 `number` ⇒ `src_id` 被判成非数字 ⇒
      `quoted("src_id", …)` 给它加引号 ⇒ 命令退 3：
      「`--where` 里的 src_id 是**数字列**，而字面量 '2686689940' 是字符串」。
      这就是"改过一次还犯"的根因：**上层两处调 `quoted()` 是对的，底层判定是错的**。
      所以判定改成词表匹配，并且**把数字词写在前面**（`number` 优先于 `int`）。 */
  var NUMERIC_KINDS = ["number", "integer", "int", "real", "float", "double", "numeric"];

  function numericColumn(name) {
    var items = ((state.data || {}).columns || {}).items || [];
    for (var i = 0; i < items.length; i++) {
      if (String(items[i].column) !== String(name)) continue;
      var kind = String(items[i].kind || "").toLowerCase();
      if (NUMERIC_KINDS.indexOf(kind) >= 0) return true;
      if (kind) return false;                 /* 有词表但不是数字词 ⇒ 明确不是数字 */
      break;
    }
    /* 读不到这一列的读数：**按非数字处理**（加引号）。理由是错要错得响：
       给数字加引号命令会当场退 3 并说清原因；而不加引号遇到字符串列，
       可能被当成裸标识符解析成一个**看起来对的值**。 */
    return false;
  }

  /** 一组值 → `col in [...]`（`notin` 出 `not in`）。**唯一入口**：引号只由列类型决定。 */
  function inList(column, values, negated) {
    var list = (values || []).map(function (value) {
      return quoted(column, value);
    }).join(",");
    return column + (negated ? " not in [" : " in [") + list + "]";
  }

  function quoted(name, value) {
    var raw = String(value);
    if (numericColumn(name) && /^-?\d+(\.\d+)?$/.test(raw)) return raw;
    return "'" + raw.replace(/'/g, "") + "'";
  }

  /** `mm-profile` 里这一列的读数（`present` / `missing` / `kind`）。
   *  条件行据此**当场**说"这一列在这一类上有没有值"，而不是等命令退 1 再显示原文。 */
  function columnStat(name) {
    var items = (((state.data || {}).columns || {}).items) || [];
    for (var i = 0; i < items.length; i++) {
      if (String(items[i].column) === String(name)) return items[i];
    }
    return null;
  }

  /** 一条字段条件 → 谓词片段（**空串 = 这条还没填完 / 这一类没有这一列，暂时不限制**）。 */
  function clauseOf(row) {
    var column = row.column;
    if (!column) return "";
    /* 切类之后，上一条条件可能落在**这一类没有的列**上（回答有 `created_at`，
       用户没有）：发出去 `mm-relational` 不是给 0 行而是退 3（"--order 里的
       created_at 不是这些 kind 的列"），页面就只剩一片红。按"暂时不限制"处理，
       并在行下写清为什么（见 `clauseWarn`）。 */
    var shared = (((state.data || {}).columns || {}).shared) || [];
    if (shared.length && shared.indexOf(column) < 0) return "";
    /* 「列存在但全空」（`n_present = 0`）：任何比较都会撞上 None 并让命令退 1。
       这一条同样不发出去 —— 这一屏的规矩是"读数是命令给的、断言是读数给的"。 */
    var stat = columnStat(column);
    if (stat && Number(stat.present || 0) === 0) return "";
    var form = (COLUMN_FORMS[column] || {}).form || "num";
    if (form === "key") {
      var values = row.vals || [];
      if (!values.length) return "";
      var list = values.map(function (value) { return quoted(column, value); }).join(",");
      return column + (row.op === "notin" ? " not in [" : " in [") + list + "]";
    }
    if (form === "bool") {
      if (row.op === "any") return "";
      return column + " == " + (String(row.v) === "1" ? "1" : "0");
    }
    if (form === "enum") {
      return column + (row.op === "isnot" ? " != " : " == ") + quoted(column, row.v);
    }
    if (form === "date") {
      var from = row.from !== null && row.from !== undefined && row.from !== ""
        ? Math.floor(new Date(row.from + "T00:00:00").getTime() / 1000) : null;
      var to = row.to !== null && row.to !== undefined && row.to !== ""
        ? Math.floor(new Date(row.to + "T00:00:00").getTime() / 1000) + 86400 : null;
      if (row.op === "before" && to !== null) return column + " < " + to;
      if (row.op === "after" && from !== null) return column + " >= " + from;
      if (from === null && to === null) return "";
      if (from !== null && to !== null) {
        return "(" + column + " >= " + from + " and " + column + " < " + to + ")";
      }
      return from !== null ? column + " >= " + from : column + " < " + to;
    }
    /* num：区间（a/b 任一为空就是单边） */
    var low = row.a !== null && row.a !== undefined && row.a !== "" ? row.a : null;
    var high = row.b !== null && row.b !== undefined && row.b !== "" ? row.b : null;
    if (low === null && high === null) return "";
    if (low !== null && high !== null) return "(" + column + " >= " + low + " and " + column + " <= " + high + ")";
    return low !== null ? column + " >= " + low : column + " <= " + high;
  }

  function allRows() {
    var list = state.rows.slice();
    if (state.orGrp) list = list.concat(state.orGrp.rows);
    return list;
  }

  /** 顶层「并且」的谓词 = 各行片段 + 或组 + 不由行拥有的片段 + 地址栏带来的那一段。
   *
   *  `skip` 是稿子 `filtered(skip)` 的那一维（`'year'` / `'author'`）：给了就把**自己这一维**
   *  的那一段排除掉，好让那一组的分面在"其余条件都生效"的集合上数（见 `params()`）。 */
  function composedWhere(skip) {
    var parts = [];
    state.rows.forEach(function (row) {
      var clause = clauseOf(row);
      if (clause) parts.push(clause);
    });
    if (state.orGrp) {
      var inner = state.orGrp.rows.map(clauseOf).filter(Boolean);
      if (inner.length) parts.push("(" + inner.join(" or ") + ")");
    }
    state.extra.forEach(function (clause) { if (clause) parts.push(clause); });
    /* 左栏两条分面：年份是**单选**（再点取消），作者是**多选**。两边都落成真谓词，
       所以"点了分面"与"命中数变了"是同一件事（不是页面上筛一遍内存）。 */
    var year = state.yearPick;
    if (skip !== "year" && year && year.from !== null && year.from !== undefined
        && year.to !== null && year.to !== undefined) {
      parts.push("(created_at >= " + year.from + " and created_at < " + year.to + ")");
    }
    if (skip !== "author" && state.authorPicks.length) {
      /* 引号交给 `inList` → `quoted` → `numericColumn`。**不要在这里手拼单引号**：
         `author_id` 是 string 列（要引号）、`src_id` 是 number 列（不能引号），
         手拼一次就把两类混成一个样子了。 */
      parts.push(inList("author_id", state.authorPicks));
    }
    if (skip !== "cluster" && state.clusterPick) {
      parts.push(inList("src_id", state.clusterPick.src_ids));
    }
    if (state.rawWhere) parts.push(state.rawWhere);
    return parts.join(" and ");
  }

  function semRow() {
    for (var i = 0; i < state.rows.length; i++) if (state.rows[i].t === "sem") return state.rows[i];
    return null;
  }
  function relRow() {
    for (var i = 0; i < state.rows.length; i++) if (state.rows[i].t === "rel") return state.rows[i];
    return null;
  }

  /* ============================================================ 4 · 参数 → 地址 → 取数 */

  /** 状态 → `/api/workspace` 的参数（**每条条件一个参数**，不是全塞进 `where`）。 */
  function params() {
    var out = { ws_id: state.wsId, limit: state.limit || PAGE_LIMIT };
    /* **空 = 六类全要**（稿子 `cmdLines` L2169-2172：`state.classes.length` 为 0 时
       发 `KIND_ORDER.slice()`）。服务端认的写法是 `kind=ALL`（`views.workspace` 里
       按区里真有的类展开）——所以这里永远发 `kind`，空选就发 `ALL`。 */
    out.kind = state.classes.length ? state.classes.join(",") : "ALL";
    /* 「三段都铺好了、但语义那一段还没填文本」这一档**不发混合**：`mm-hybrid` 的
       `--query` 必填（空串当场退 1），发下去只会红一次。这时退回三行各自的条件，
       并在 `.hybnote` 里说清楚（见 `hybNote`）。 */
    var hybridMode = hybridReady();
    var where = hybridMode ? "" : composedWhere();
    if (where) out.where = where;
    /* ---- `filtered(skip)`：左栏三组分面各自跳过自己那一维 ----
     *
     * 稿子 L1734 `filtered(skip)` + L1715 `matchConds(it, skip)`：**应用除自己这一维以外的
     * 所有条件，在剩下的集合上数**。所以三组分面各要一条**不同的**谓词：
     *
     *   `facet_where`         = 全部条件（类那一段本来就在 `kind` 参数里，不在 where 里）
     *                           → 「这里有什么」的六类计数
     *   `facet_where_year`    = 全部条件 **去掉年份那一段** → 年份分面
     *   `facet_where_author`  = 全部条件 **去掉作者那几位** → 作者分面
     *
     * 以前这三条**一条都没发**：服务端只好退到"这一维不设条件"以外的口径，三组数字就都
     * 变成"加了条件也不动"。**空的那两条就是不发**：服务端（`views.workspace` L2516-2520）
     * 对"没给"的处理正是"这一维不设条件"——点一下 2026 之后年份分面还得列出别的年份，
     * 否则分面只剩一格可点。
     *
     * `facet_where` **不用发**：类那一段在 `kind` 参数里、从来不在 `where` 里，所以
     * 「这里有什么」的六类计数要的谓词就是 `where` 本身（服务端 L2512 已经这么取值）。
     */
    var noYear = composedWhere("year");
    if (noYear && !hybridMode) out.facet_where_year = noYear;
    var noAuthor = composedWhere("author");
    if (noAuthor && !hybridMode) out.facet_where_author = noAuthor;
    var sem = semRow();
    /* 语义条件的阈值：拖滑块就把它发下去（服务端落成"TOP 200 窗口内按 `score` 筛"）。
       **只在这一条填了文本时发**——没填文本的语义条件不参与查询，阈值也就无处可用。
       **混合检索就绪时也不发**：那三段在 `mm-hybrid` 里是 `--similar` 一个参数；
       再发 `similar` 会让服务端走语句形态（`--statement … SIMILAR`），
       于是混合那条命令根本没被调用、页面上命中被语义阈值筛成 0（实测过一次）。 */
    if (!hybridMode && sem && String(sem.seed || "").trim()) {
      out.similar = String(sem.seed).trim();
      out.simthr = String(sem.thr === null || sem.thr === undefined ? 0.70 : sem.thr);
    }
    var rel = relRow();
    /* 关系条件**只有点过「展开」才发 `--seed`**（稿子 `r.expanded`）：没展开那一步，
       这一条在页面上写着「还没展开，这一条暂时不限制」，它就不该悄悄改结果。
       混合检索就绪时同样不发：起点由 `out.follower` 带（`mm-hybrid --follower`）。 */
    if (!hybridMode && rel && rel.seed && rel.expanded) {
      out.seed = rel.seed;
      out.hops = String(rel.hops || 2);
      out.dir = rel.dir || "out";
    }
    /* 人模式的关系条件：同样走 `mm-graph`（`only=graph` 那一次读出 `author_ids`）。 */
    if (state.mode === "people") {
      var pRel = null;
      state.pRows.forEach(function (r) {
        if (r.t === "rel" && r.expanded && r.startId && !pRel) pRel = r;
      });
      if (pRel) {
        out.seed = String(pRel.startId);
        out.hops = String(pRel.hops || 2);
        out.dir = pRel.dir || "out";
      }
    }
    /* 混合检索：稿子 `hybridCmdLine()`（L2149-2157）——
       `mm-hybrid --follower <关系那一段的起点> --min-voteup <字段那一段> --similar <语义那一段> -k … --plan …`。
       三段就是**同一条管道**，所以这时**不发** `where` / `seed` / `similar`：`mm-hybrid`
       的参数表里没有 `--where`，硬发下去只会被服务端忽略（比"少几个条件"更糟）。 */
    if (hybridMode) {
      var hGraph = hybridRow("graph"), hVote = hybridRow("vote"), hVec = hybridRow("vec");
      var plan = (state.hybrid || {}).order || "auto";
      out.hybrid = "1";
      out.follower = hGraph.seedToken || "";
      out.query = String(hVec.seed || "").trim();
      out.order = plan;
      out.k = String(hVec.k || 200);
      if (hVote.a !== null && hVote.a !== undefined && hVote.a !== "") {
        out.voteup = String(hVote.a);
      }
    }
    if (state.compute === "cluster") {
      out.cluster = "1";
      out.similarity = String(state.similarity || 0.70);
    } else if (state.compute === "group" || state.compute === "month") {
      out.group = state.compute === "month" ? "month" : state.groupBy;
      out.measure = state.measure;
    } else if (state.view === "field") {
      /* 分布视图下的「重新分团」是真的换阈值：`mm-events --similarity` 与
         `mm-vector --project 2` 两条都要按新阈值重跑。以前 `similarity` 只在
         「算·聚类」那一档才进参数，于是在分布视图里点「重新分团」什么都不会变——
         按钮有回执、图不动。**不写 `cluster=1`**：那个开关会让「算」跳到聚类档。 */
      out.similarity = String(state.similarity || 0.70);
    }
    /* 结果表右上那三个 `.sk`：`created_at` / `voteup_count` 是行上的列（→ `--order`），
       `at_seq` 是**成员表上的加入序**（行里没有这一列，服务端拿到结果后按成员重排）。
       **切类之后要收敛**：`user` 没有 `created_at`，还把这个键发过去 `mm-relational`
       会退 3（"--order 里的 created_at 不是这些 kind 的列"）。所以这里只发这一屏
       真有的列；一个都不剩就不发 `sort`（让命令按自己的缺省排）。 */
    var sortEntry = sortEntryOf(state.sort.key);
    if (sortEntry && sortAvailable(sortEntry)) {
      var tokens = [sortEntry.column];
      if (state.sort.dir === "desc") tokens = tokens.map(function (name) { return "-" + name; });
      out.sort = tokens.join(",");
    }
    /* 分布视图 = 簇图：坐标来自 `mm-vector --project 2`，簇 id 来自同一次 `mm-events`。
       **不写 `cluster=1`**：那个参数是「算·聚类」那一档的开关，写进来会让页面以为
       用户选了聚类（服务端见到 `project=1` 会自己把簇算出来给簇图用）。 */
    if (state.view === "field") out.project = "1";
    /* 「加东西 · 搜索」：**在总库里找**（不带区；区只用来标「已在区里」）。 */
    if (state.modal && state.add.mode === "search" && String(state.add.q || "").trim()) {
      out.search = String(state.add.q).trim();
      var onKinds = Object.keys(state.add.kinds).filter(function (name) {
        return state.add.kinds[name];
      });
      out.search_kind = (onKinds.length ? onKinds : ["answer"]).join(",");
      /* 语义 / 字面两档：两条不同的命令形态（`--statement SIMILAR` / `--where contains`）。 */
      out.search_mode = state.add.sMode === "semantic" ? "semantic" : "literal";
      if (state.add.y0) out.search_from = String(yearStart(state.add.y0));
      if (state.add.y1) out.search_to = String(yearStart(state.add.y1 + 1));
    }
    return out;
  }

  /* 稿子的三个排序键 → 命令面的列名。**`加入` 没有列**：它在成员表的 `at_seq` 上。 */
  var SORT_COLUMN = { created_at: "created_at", voteup: "voteup_count", added: "at_seq" };

  /** `YYYY` → 那年 1 月 1 日 00:00 的 epoch 秒（Asia/Shanghai 口径由命令自己定）。 */
  function yearStart(year) {
    var stamp = Date.UTC(Number(year), 0, 1, 0, 0, 0) / 1000;
    return Math.round(stamp - 8 * 3600);
  }

  /** 这次要重算哪几块（`only=`）：**只请求变了的那一块**。
   *
   *  这是"加一个条件只多一条命令"的实现面：改一条字段条件 → `only=rows`，
   *  服务端只跑 `mm-relational` 一条；切聚类 → `only=clusters`，只跑 `mm-events`。
   *  首屏与写动作（加/移出）没有 `only`（全算）。
   */
  function partsFor(previous, next) {
    if (!previous) return null;
    var changed = {};
    var keys = {};
    Object.keys(next).forEach(function (key) { keys[key] = 1; });
    Object.keys(previous).forEach(function (key) { keys[key] = 1; });
    Object.keys(keys).forEach(function (key) {
      if (String(next[key] === undefined ? "" : next[key])
          !== String(previous[key] === undefined ? "" : previous[key])) changed[key] = 1;
    });
    if (!Object.keys(changed).length) return [];
    var parts = [];
    function any(names) {
      return names.some(function (name) { return changed[name]; });
    }
    if (changed.kind) parts.push("rows", "facets", "columns", "groups", "clusters");
    /* 条件（含"去掉自己那一维"的两条分面谓词）改了 → **行与分面一起重算**。
     *
     *  以前这里只有 `rows`：命中从 683 掉到 62，左栏三组数字一个都不动——因为那三组是
     *  上一次（甚至首屏区级）的读数。稿子的 `filtered(skip)` 是"每一次重绘都重数"，
     *  落到命令面就是**同一批 `mm-agg` 跟着这次筛选重跑一次**。 */
    if (any(["where", "similar", "simthr", "seed", "hops", "dir", "hybrid", "follower", "query",
      "order", "k", "voteup", "limit", "facet_where_year", "facet_where_author"])) {
      parts.push("rows", "facets");
    }
    if (any(["sort"])) parts.push("rows");
    if (any(["group", "measure"])) parts.push("groups");
    if (any(["cluster", "similarity"])) parts.push("clusters");
    /* 切到「分布」= 要投影（**点**）与簇 id（**团**）两块一起：簇图缺任一块都画不出来。 */
    if (any(["project"])) parts.push("clusters", "projection");
    if (any(["search", "search_kind", "search_from", "search_to", "search_mode"])) {
      parts.push("search");
    }
    /* 时间视图里的月桶是**另一条命令**（`mm-agg --by @month`）：在时间视图里改条件、
       改类、改语义，这块都得跟着重算，否则曲线画的还是上一批数据。 */
    if (state.view === "timeline" && any(["where", "similar", "simthr", "seed", "hops", "dir",
      "hybrid", "follower", "query", "order", "k", "voteup", "sort"])) {
      parts.push("months");
    }
    /* 「分布」视图下换阈值：坐标（`mm-vector`）与簇 id（`mm-events`）两条一起重跑。 */
    if (state.view === "field" && any(["similarity"])) parts.push("clusters", "projection");
    return parts.filter(function (name, index, list) { return list.indexOf(name) === index; });
  }

  function hashOf() {
    var query = new URLSearchParams(params()).toString();
    return "#/workspace/" + encodeURIComponent(state.wsId) + "?" + query;
  }

  function syncHash() {
    /* 过期装载**不许改地址栏**：屏幕上可能是别人的屏，把 hash 写回自己这条会让
       「刷新」与「复制链接」都指向错的页面（实测：50ms 内 `#/workspace/…` → `#/admin`，
       屏幕是 admin 而地址栏被写回工作区）。 */
    if (!stillCurrent()) return;
    try { history.replaceState(null, "", hashOf()); } catch (error) { /* file:// 下会抛，忽略 */ }
  }

  /** 取数：**同一时刻只跑一条**（后来者合并成"跑完再跑一次"）。
   *
   *  一个输入框失焦会同时触发 `change` 与重绘，两下都要刷新时不该发两条命令——
   *  页面上"加一个条件只该多一条命令"，多出来的那条既是浪费也会让计数闪。
   */
  var inFlight = false;
  var lastKey = null;
  var currentKey = null;

  async function refresh(force) {
    var next = params();
    var parts = force ? null : partsFor(state.lastParams, next);
    /* 参数没变：**不重复发命令**，但界面可能已经改了（删掉一条还没填完的条件、
       关掉一个空或组——它们不生成谓词，所以参数一模一样）。所以这里补一次重绘，
       否则"点了关不掉"（东西还在屏幕上，命令却一条没发）。 */
    if (parts && !parts.length) { paint(); return; }
    var query = {};
    Object.keys(next).forEach(function (key) { query[key] = next[key]; });
    if (parts && parts.length) {
      query.only = parts.join(",");
      /* 把列的清单带上：`only=rows` 的请求就不必再跑一遍 `mm-profile` 来拼 `--select`。
         **换类的那一次不能带**：`select` 是上一类的交集列，换到别的类上会踩
         "这一列在这一类里不存在"（`mm-relational` 退 1，页面就只剩「命中 — 条」）。 */
      var shared = ((state.data || {}).columns || {}).shared;
      var recolumns = parts.indexOf("columns") >= 0;
      if (shared && shared.length && !recolumns) query.select = shared.join(",");
    }
    var key = new URLSearchParams(query).toString();
    if (inFlight) {
      /* 参数没变就是同一件事（失焦会重复派发 `change`）：不排队。 */
      if (key !== currentKey) state.again = true;
      return;
    }
    if (!force && key === lastKey) return;
    currentKey = key;
    inFlight = true;
    state.busy += 1;
    paint();
    /* **"已等 N 秒"的计时器挂在这里，不挂在 `markBusy` 上**：`markBusy` 是点按钮后
       `setTimeout(0)` 再看 `state.busy` 才启动的，而「查」的处理函数是异步的——那一瞬间
       `busy` 还是 0，于是它一次都没启动（实测：提示条会出来，但秒数永远不动）。`
       `refresh()` 自己知道"从哪一刻开始等"，所以计时的所有权在这里。 */
    var busyStartedAt = Date.now();
    var busyTicker = window.setInterval(function () {
      var banner = document.getElementById("res-busy");
      if (!banner) { window.clearInterval(busyTicker); return; }
      var seconds = Math.floor((Date.now() - busyStartedAt) / 1000);
      var base = banner.getAttribute("data-base") || "";
      banner.textContent = seconds >= 2 ? base + "（已等 " + seconds + " 秒）" : base;
    }, 250);
    var data = null;
    try {
      data = await ctx().api("/api/workspace?" + key);
    } catch (error) {
      /* **一次重试**：网络层抖动（连接被对端提前关掉）不该把整屏打成「读数失败」——
         这一屏一条命令要几百毫秒，重试一次只多一次取数，比白屏便宜。
         真的还失败才落 `state.error`，而**上一份载荷继续显示**（见 `resNode`）。 */
      try {
        await new Promise(function (resolve) { window.setTimeout(resolve, 250); });
        data = await ctx().api("/api/workspace?" + key);
      } catch (again) {
        state.error = again.message;
      }
    }
    /* `await` 之后**先查代际**：这一代已经不是屏幕上的那一屏了，就别 adopt / 别写地址栏 /
       别重画（`app.js` 那边有兜底重画，这里查只是省一次白跑的命令与一次中间态闪）。
       **要在 `merge` 之前查**：把上一代的读数并进 `state.data` 会让新一屏显示旧数字。 */
    if (!stillCurrent()) {
      inFlight = false;
      state.busy = Math.max(0, state.busy - 1);
      window.clearInterval(busyTicker);
      return;
    }
    if (data) {
      merge(data);
      state.error = null;
      adopt(state.data);
      state.lastParams = next;
    }
    state.busy = Math.max(0, state.busy - 1);
    inFlight = false;
    lastKey = key;
    syncHash();
    paint();
    window.clearInterval(busyTicker);
    if (state.again) { state.again = false; await refresh(true); }
  }

  /** 点按钮**立刻**进加载态（稿子的「读数中…」）。
   *
   *  以前只有「检查更新」那一颗会变字，其余按钮点下去要等命令回来屏幕才有任何变化
   *  （用户原话：「我点击各种按钮 反应似乎很慢 我觉得应该点击后 按钮马上有反应 然后
   *  显示正在加载 加载完后页面再变」）。这里在**捕获阶段**装一只耳朵：按钮自己的
   *  click 处理跑完（`setTimeout 0`）之后看 `state.busy`——它涨了就说明这一下真的发了
   *  请求，立刻把这颗按钮打进加载态。**只复用 `state.busy`**，不另造状态。
   *
   *  回来的判据也是 `state.busy` 归零：**成功/失败分得开**——`state.error` 有值就是失败，
   *  按钮变「失败 · 重试」并把命令原文挂进 `title`；否则恢复原字。绝不"先假装成功"。
   */
  function markBusy(button, label) {
    if (!button || button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("data-ws-idle-label", button.textContent);
    button.setAttribute("aria-busy", "true");
    button.setAttribute("disabled", "disabled");
    button.textContent = label || "读数中…";
    /* 旧 #progress 不再点亮（见 progressEl() 那条注释）：全站条是 #gbar。 */
    var startedAt = Date.now();
    var tick = window.setInterval(function () {
      /* **让"在跑"这件事看得见在动**：语义首次查询实测 11.9 s，一个静止的"查询中…"仍会
         被当成卡死。这里每秒把"已等 N 秒"贴到结果区那条提示上（原文存在 `data-base`）。 */
      var banner = document.getElementById("res-busy");
      if (banner && state.busy > 0) {
        var seconds = Math.floor((Date.now() - startedAt) / 1000);
        var base = banner.getAttribute("data-base") || "";
        banner.textContent = seconds >= 2 ? base + "（已等 " + seconds + " 秒）" : base;
      }
      if (state.busy > 0 && Date.now() - startedAt < 60000) return;
      window.clearInterval(tick);
      var idle = button.getAttribute("data-ws-idle-label") || "重试";
      button.removeAttribute("aria-busy");
      button.removeAttribute("disabled");
      if (state.error) {
        button.textContent = "失败 · 重试";
        button.setAttribute("data-failed", "1");
        button.setAttribute("title", "上一次读数失败：" + state.error);
      } else {
        button.textContent = idle;
      }
      /* 旧条的点亮路径已全部切断（docs/21 §2.4）：这里无事可做。 */
    }, 120);
  }

  if (!window.__wsBusyHook) {
    window.__wsBusyHook = true;
    document.addEventListener("click", function (event) {
      var target = event.target;
      var button = target && target.closest ? target.closest("button") : null;
      if (!button || button.getAttribute("disabled") !== null) return;
      if (button.getAttribute("data-no-busy") === "1") return;
      window.setTimeout(function () {
        if (state.busy > 0) markBusy(button);
      }, 0);
    }, true);
  }

  /** 把这次算出来的块合并进上一份载荷（**只覆盖 `parts` 里的键**）。
   *
   *  `only=rows` 的响应里没有 `facets` / `people` / `columns`……那些键要么缺、要么是
   *  空壳；不合并它们，左栏与页头才不会在每次改条件时闪一下 0。
   */
  function merge(data) {
    var parts = (data.parts || []).filter(function (name, index, list) {
      return list.indexOf(name) === index;
    });
    /* 整份载荷（带 `shell` 的那一次）= 直接换掉；**局部的**才合并。
       局部响应里 `parts` 可能是空的（比如切到「不分组」只请求了 groups 而服务端没算），
       那时**什么都不覆盖**——把空壳并进去会把左栏与分面一起抹掉。 */
    if (!state.data || parts.indexOf("shell") >= 0) { state.data = data; state.ready = true; return; }
    if (!parts.length) { state.data.queries = data.queries; return; }
    parts.forEach(function (name) {
      if (name === "rows") { state.data.rows = data.rows; }
      else if (name === "graph") { state.data.graph = data.graph; }
      else if (name === "semantics") { state.data.semantics = data.semantics; }
      else if (name === "hybrid") { state.data.hybrid = data.hybrid; }
      else if (name === "clusters") { state.data.clusters = data.clusters; }
      else if (name === "groups") { state.data.groups = data.groups; }
      else if (name === "facets") {
        /* **六类计数不许被空壳抹掉**。`only=facets` 的局部包以前会把 `kind_counts`
           换成一个 `{}`（服务端那时只在 `shell` 里数成员），于是左栏六类全变 0，
           而同一份载荷里的年份分面有数 —— 看起来像"这个区六个类都是 0 条"。
           服务端现在不再给空壳（见 `views.workspace` 的 members 门），这里再兜一道：
           新包里 `kind_counts` 缺失/为空而旧的有数时，**保留旧的**。 */
        var nextFacets = data.facets || {};
        var keepFacets = state.data.facets || {};
        var mergedFacets = {};
        Object.keys(keepFacets).forEach(function (key) { mergedFacets[key] = keepFacets[key]; });
        Object.keys(nextFacets).forEach(function (key) {
          var value = nextFacets[key];
          if (value === null || value === undefined) return;
          if (key === "kind_counts" && !Object.keys(value).length
              && Object.keys(keepFacets.kind_counts || {}).length) return;
          mergedFacets[key] = value;
        });
        state.data.facets = mergedFacets;
        if (data.people) { state.data.people = data.people; }
      } else if (name === "columns") { state.data.columns = data.columns; }
      else if (name === "questions") { state.data.questions = data.questions; }
      else if (name === "span") { state.data.time_span = data.time_span; }
      else if (name === "months") { state.data.months = data.months; }
      else if (name === "projection") { state.data.projection = data.projection; }
      else if (name === "search") { state.data.search = data.search; }
      else if (name === "shell") {
        ["identity", "members", "zones", "head", "observed", "kinds", "classes",
          "disabled", "limits", "sources", "notes", "errors"].forEach(function (field) {
          if (data[field] !== undefined) state.data[field] = data[field];
        });
      }
    });
    state.data.queries = mergedQueries(state.data.queries, data.queries);
    state.data.parts = parts;
  }

  /** `queries` 只覆盖**这一次真算了**的键。
   *
   *  `only=search` 那种局部请求里，`kinds` / `kinds_available` 没算（服务端给 `None`），
   *  整份覆盖会把「查哪些类」抹成空——所以这三格遇到 `null` 就保留上一份。 */
  function mergedQueries(previous, next) {
    var out = {};
    Object.keys(previous || {}).forEach(function (key) { out[key] = previous[key]; });
    Object.keys(next || {}).forEach(function (key) {
      var value = next[key];
      if ((value === null || value === undefined)
          && (key === "kinds" || key === "kinds_available" || key === "kind")) return;
      out[key] = value;
    });
    return out;
  }

  /** 载荷里"真值"的部分用来校正本地状态（多类 / 算 / 聚类阈值 / 相似度）。 */
  function adopt(data) {
    var queries = data.queries || {};
    /* **本地"一类都没选"（= 六类全要）不许被载荷纠正**：那时发出去的就是全集，
       载荷回来 `kinds` 是六类，按老逻辑会把六个 chip 全点亮——与"我刚把最后一类点掉"
       对不上（稿子这时 chip 全灭、`--kind` 仍是全集）。 */
    if (queries.kinds && queries.kinds.length && state.classes.length) {
      state.classes = queries.kinds.slice();
    }
    if (queries.cluster) state.compute = "cluster";
    else if (queries.group === "month") state.compute = "month";
    else if (queries.group) { state.compute = "group"; state.groupBy = queries.group; }
    else if (state.compute !== "none" && !queries.group) state.compute = state.compute;
    state.applied = state.compute;
    if (queries.similarity) state.similarity = queries.similarity;
    if (!state.similarity) state.similarity = 0.70;
    if (queries.measure) state.measure = queries.measure;
    if (queries.sort) {
      var raw = String(queries.sort).split(",")[0] || "";
      var descending = raw.charAt(0) === "-";
      var bare = raw.replace(/^-/, "");
      var key = bare === "at_seq" ? "added" : (bare === "voteup_count" ? "voteup" : "created_at");
      state.sort = { key: key, dir: descending ? "desc" : "asc" };
    }
    /* 「算」回到不分组时，上一份载荷里的 `groups` 必须清掉：否则 qfoot 还写着
       「→ 分成 22 组」，而结果行已经回到明细——两处说的是两件事。 */
    if (state.compute === "none") state.data.groups = null;
  }

  /* ============================================================ 5 · 屏内动作 */

  function update(mutate) {
    mutate();
    refresh();
  }

  function addFieldRow(preferred) {
    /* 缺省列：**稿子点「+ 字段条件」出来的那一行是时间条件**
       （`[字段▾] [在…之间/早于/晚于] [值] 至 [值] → --since/--until`，见 #27 的实测）。
       只在**这一屏真能用的列**里挑（`columnBlockReason` 为 null 的那些：这一类有、
       且有值）——否则第一眼就落在一个禁用项上。 */
    var items = fieldCatalog().filter(function (name) { return !columnBlockReason(name); });
    var preferred_order = ["created_at", "author_id", "voteup_count", "question_id",
      "comment_count", "like_count", "is_org", "is_vip", "gender", "is_collapsed"];
    var pick = null;
    for (var i = 0; i < preferred_order.length && !pick; i += 1) {
      if (items.indexOf(preferred_order[i]) >= 0) pick = preferred_order[i];
    }
    var column = preferred || pick || items[0] || null;
    var form = (COLUMN_FORMS[column] || {}).form || "num";
    rowSeq += 1;
    var row = {
      id: "c" + rowSeq, t: "field", column: column,
      op: form === "date" ? "dateBetween" : (form === "key" ? "in" : (form === "bool" ? "is" : "between")),
      vals: [], v: form === "bool" ? "1" : "1", a: "", b: "", from: "", to: ""
    };
    state.rows.push(row);
    paint();
  }

  function addRelRow() {
    rowSeq += 1;
    var people = (((state.data || {}).people || {}).rows) || [];
    var first = people[0] || {};
    /* 稿子 `addrel`：新增**一行**，起点是行内那个 chip（默认取区里第一位），
       下面写着「展开 / 还没展开，这一条暂时不限制」。**不弹浮层**——
       上一轮"自动弹出找人浮层"是 #29 的偏差之一。 */
    state.rows.push({
      id: "c" + rowSeq, t: "rel", seed: first.src_id || null, seedToken: first.url_token || null,
      seedName: first.name || "", hops: 2, dir: "out", expanded: false
    });
    paint();
  }

  function addSemRow() {
    rowSeq += 1;
    state.rows.push({ id: "c" + rowSeq, t: "sem", seed: "", thr: 0.70, k: 10 });
    paint();
  }

  /** 混合模板：稿子 `mkHybrid()`（L2158-2164）一次铺**三条并列的条件行**——
   *  关系（`g.hz='graph'`）+ 字段 `voteup_count`（`hz='vote'`）+ 语义（`hz='vec'`），
   *  执行顺序在 `.hybnote` 那个 `select[data-act="hybridplan"]` 上（稿子 L2807-2811）。
   *
   *  实测稿子（`grep addhybrid` + 点击）：点「⊕ 混合模板」后 `.cnd` 行数 1→4、
   *  新增的三行依次是「作者 在此人的 跳内 张三 方向 …」「voteup_count 区间 至」
   *  「意思相近于 … ≥ 0.82 命中 0 条」，并且命令预览从
   *  `--kind/--since/--where` 三行变成**一条** `mm-hybrid --follower … --min-voteup … --similar … -k … --plan …`
   *  （`hybridOn()` ⇒ `cmdLines()` 只发混合那一条）。
   *
   *  以前这里放的是一块「带执行顺序 + 起点下拉的模板」：粒度不同（一块 vs 三行），
   *  而且三条条件不可编辑、不可单独删。 */
  function addHybrid() {
    if (hybridOn()) return;
    /* 稿子 `addhybrid` 先清掉上一条混合模板的行（`keepRows`），再 concat 新的三条。 */
    state.rows = state.rows.filter(function (row) { return !row.hz; });
    var people = (((state.data || {}).people || {}).rows) || [];
    var first = people[0] || {};
    if (!state.hybrid) state.hybrid = { order: "auto" };
    rowSeq += 1;
    state.rows.push({
      id: "c" + rowSeq, t: "rel", seed: first.src_id || null,
      seedToken: first.url_token || null, seedName: first.name || "", hops: 1, dir: "out",
      /* 稿子 `mkHybrid` 把这三段当成**同一条管道**的三步：都参与，不存在"还没展开"。 */
      expanded: true, hz: "graph"
    });
    rowSeq += 1;
    state.rows.push({
      id: "c" + rowSeq, t: "field", column: "voteup_count", op: "between",
      vals: [], v: "1", a: "100", b: "", from: "", to: "", hz: "vote"
    });
    rowSeq += 1;
    state.rows.push({ id: "c" + rowSeq, t: "sem", seed: "", thr: 0.70, k: 10, hz: "vec" });
    /* 稿子点完这一下**命中立刻变**（244→70）：三条行都带着缺省值（起点 = 区里第一位、
       `voteup_count >= 100`），所以这里要真的重取一次，不是只重画面板。 */
    refresh();
  }

  function hybridRow(role) {
    for (var i = 0; i < state.rows.length; i++) {
      if (state.rows[i].hz === role) return state.rows[i];
    }
    return null;
  }

  /** 稿子 `hybridOn()`（L2144）：三段**都在**才算混合检索。 */
  function hybridOn() {
    return !!(hybridRow("graph") && hybridRow("vote") && hybridRow("vec"));
  }

  /** 三段都在、而且语义那一段**真填了文本**：`mm-hybrid` 的 `--query` 必填
   *  （空串当场退 1：「text 必须是非空字符串」），所以"铺好了但没填文本"这一档
   *  不能发混合，只能退回三行各自的条件（并在 `.hybnote` 里说清楚）。 */
  function hybridReady() {
    if (!hybridOn()) return false;
    return Boolean(String(hybridRow("vec").seed || "").trim());
  }

  /** 去掉一条条件：**状态变了就要重取**（否则页面上"删了"而结果还是筛过的——
   *  那种"点了没反应"比灰着更坏）。参数没变时 `refresh()` 自己会跳过。 */
  function delRow(id) {
    state.rows = state.rows.filter(function (row) { return row.id !== id; });
    if (state.orGrp) state.orGrp.rows = state.orGrp.rows.filter(function (row) { return row.id !== id; });
    refresh();
  }

  function rowById(id) {
    var list = allRows();
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }

  /* ============================================================ 6 · 选中集 */

  function keyOf(row) { return String(row.kind) + ":" + String(row.src_id); }
  function isSelected(row) { return Boolean(state.sel[keyOf(row)]); }

  function toggleSel(row) {
    var key = keyOf(row);
    if (state.sel[key]) {
      delete state.sel[key];
      state.selOrder = state.selOrder.filter(function (each) { return each !== key; });
    } else {
      state.sel[key] = row;
      state.selOrder.push(key);
    }
    paint();
  }

  function selectedRows() {
    return state.selOrder.map(function (key) { return state.sel[key]; }).filter(Boolean);
  }

  function clearSel() {
    state.sel = {};
    state.selOrder = [];
    state.zoneMenu = false;
    state.topZones = false;
    state.naming = false;
    paint();
  }

  /* ============================================================ 7 · 区上的写动作（真的 POST） */

  async function postAction(payload) {
    var response = await fetch("/api/workspace/action", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  /** 建一个区（`mm-workspace --create NAME`，C 级：确认框里填名字 → 结果框）。
   *
   *  **为什么在这里**：区列表为空时，`mainlib.js` 的空态一直写着"`mm-workspace --create
   *  <名字>` 建一个"——那是叫用户回终端。命令行这条命令一直都在，缺的只是页面上的入口，
   *  所以这里不新造语义：名字交给命令校验（空名 / 每人 20 个区的上限都由它退 3 并说原因），
   *  页面只做两件事——**问一句**（`confirm` 带 `field`）和**回执**（服务端回显的 argv）。
   *
   *  **建完不自动切过去**：命令契约如此（`--create` 与 `--select` 是两次动作）。所以结果框
   *  里直接写"从顶栏「切换区」进去"，不替用户切——切了就等于把一次写做成两次写。
   */
  async function createZone() {
    var layer = fb();
    if (!layer || typeof layer.confirm !== "function") {
      band("这一版没有反馈层：建区请在命令行跑 mm-workspace --create <名字>", true);
      return;
    }
    var name = "";
    try {
      name = await layer.confirm({
        label: "新建区",
        action: "workspace-create",
        command: "mm-workspace --create <名字>",
        /* 这里是纯文本（`fb-result-b` 用 textContent）：**不写 `**` 记号**，
           它不会被渲染成粗体，只会原样显示两个星号。 */
        text: "建一个个人区。它只会建空区：不复制任何行、不改语料、也不把当前区切过去。",
        hint: "名字只用于显示（允许重名），寻址认 ws_id。每人上限 20 个区。",
        ok: "新建",
        field: { label: "区名字", placeholder: "例如：房价讨论", max: 60 }
      });
    } catch (error) { name = ""; }
    if (!name) return;                 /* 取消 / 空名字（按钮本来也是暗的） */
    state.busy += 1;
    paint();
    var result = null;
    try {
      result = await postAction({ action: "create", name: String(name), confirm: true });
    } catch (error) {
      result = { code: null, error: error.message };
    }
    state.busy = Math.max(0, state.busy - 1);
    var ok = Boolean(result && result.code === 0);
    var words = ok
      ? ("区「" + String(name) + "」建好了（ws_id " + text(result.ws_id) + "）。\n"
        + "命令不会自动切过去——顶栏「切换区」里点它才进去。")
      : ("建区没成功：" + String((result && (result.error || result.stderr)) || "命令没有回话"));
    /* C 级：写了一次 app.db（一行区）⇒ 结果框，成功失败都弹，命令用服务端的回显。 */
    if (typeof layer.result === "function") {
      layer.result({ title: "新建区", ok: ok, text: words,
        commands: (result && result.commands) || [] });
    }
    band(ok ? ("区「" + String(name) + "」建好了（没自动切过去）") : words, !ok);
    if (ok) {
      toastOf("区已建好（mm-workspace --create）");
      await refresh(true);             /* 区清单变了，顶栏那个菜单得重取 */
    }
    paint();
  }

  async function removeSelected() {
    var rows = selectedRows();
    if (!rows.length) return;
    state.busy += 1;
    paint();
    try {
      var result = await postAction({
        action: "remove", ws_id: state.wsId, confirm: true,
        entries: rows.map(function (row) { return String(row.kind) + " " + String(row.src_id); })
      });
      if (result.code === 0) {
        clearSel();
        band("已从区里移出 " + rows.length + " 条（`mm-ws-remove`）", false);
        /* B 级：撤得回（「加进区」放回来），一句 toast 就够；`.band` 保留是因为它带命令名，
           用户回头还能看（docs/21 §3.1「≤30 字走 toast」）。 */
        toastOf("已移出 " + rows.length + " 条（mm-ws-remove）");
        await refresh(true);
      } else {
        band("移出失败（mm-ws-remove 退出码 " + result.code + "）："
          + (result.stderr || result.stdout || ""), true);
      }
    } catch (error) {
      band("移出失败：" + error.message, true);
    }
    state.busy = Math.max(0, state.busy - 1);
    paint();
  }

  async function addEntries(entries, zoneId) {
    if (!entries.length) return;
    state.busy += 1;
    paint();
    try {
      var result = await postAction({
        action: "add", ws_id: zoneId || state.wsId, entries: entries
      });
      if (result.code === 0) {
        state.modal = null;
        band("已加进 " + (zoneId && zoneId !== state.wsId ? zoneId : "这个区")
          + " " + entries.length + " 条（`mm-ws-add`）", false);
        /* 目标是哪个区由 `.band` 说（区名长短不定）；toast 只放**恒短**的那一句，
           否则长区名 + 命令名一过 30 字就成了"1.5 s 读不完的废话"（docs/21 §3.1）。 */
        toastOf("已加进 " + entries.length + " 条（mm-ws-add）");
        if (!zoneId || zoneId === state.wsId) await refresh(true);
        else paint();
      } else {
        band("加进失败（mm-ws-add 退出码 " + result.code + "）："
          + (result.stderr || result.stdout || ""), true);
      }
    } catch (error) {
      band("加进失败：" + error.message, true);
    }
    state.busy = Math.max(0, state.busy - 1);
    paint();
  }

  async function checkUpdate() {
    state.busy += 1;
    paint();
    try {
      var result = await postAction({ action: "check-update", ws_id: state.wsId });
      if (result.code === 0) {
        var document = null;
        try { document = JSON.parse(result.stdout); } catch (error) { document = null; }
        var from = document && (document.from_time || document.pin);
        var to = document && (document.to_time || document.head);
        band("检查更新（`mm-workspace --update --dry-run`）：区锚 " + fmt(from)
          + " → 总库 " + fmt(to) + "（这一步**不写盘**）", false);
        /* **读数（60+ 字）继续留在 `.band`**，toast 只写"检查完了、没写盘"这一句：
           把区锚/总库那两个时间塞进 1.5 s 的 toast 等于把读数扔掉（docs/21 §3.1 的
           "检查更新"就是这条规则的原始例子）。 */
        toastOf("检查完成（不写盘）");
      } else {
        band("检查更新失败（退出码 " + result.code + "）："
          + (result.stderr || result.stdout || ""), true);
      }
    } catch (error) {
      band("检查更新失败：" + error.message, true);
    }
    state.busy = Math.max(0, state.busy - 1);
    paint();
  }

  /* ============================================================ 8 · 块：phead / band / progress */

  /** 页头（稿子的 `.topbar`，42px 那条）。
   *
   *  稿子 21 的 `.topbar` 是**这一屏自己的身份条**（`Sentidb · 我的区 · 内卷研究`
   *  ＋ `去看总库 / 切换区 / <登录名>`），不是外框——所以它长在 `.ws-screen` 里，
   *  并把全站那层壳用 `:has()` 收起来（见 `workspace.css` 末尾；**不用 JS 挂类**，
   *  那会踩 `dom_stub` 的 `window.addEventListener` 单槽）。
   *
   *  三个控件都接真事：`去看总库` 走 `#/mainlib`；`切换区` 列出 `mm-workspace --list`
   *  的区（点一下换区）；第三个是当前登录名（`/api/whoami`，没有就写 `—`）。
   */
  function topbar() {
    var data = state.data || {};
    var identity = data.identity || {};
    var bar = el("div", { class: "topbar", id: "ws-topbar" });
    bar.append(el("div", { class: "mark" }, "Sentidb"));
    var path = el("div", { class: "path" });
    path.append(document.createTextNode("· "));
    path.append(el("span", {}, identity.main ? "主区" : "我的区"));
    path.append(document.createTextNode(" · "));
    path.append(el("b", {}, state.ready
      ? (text(identity.name) || "（这个区没有名字）") : "—"));
    bar.append(path);

    var right = el("div", { class: "right" });
    var toLibrary = el("a", { href: "#/mainlib", title: "去总库（`#/mainlib`）" }, "去看总库");
    right.append(toLibrary);
    var switcher = el("a", {
      href: "#", title: "换一个区（`mm-workspace --list` 里能看到的都在这里）"
    }, "切换区");
    switcher.addEventListener("click", function (event) {
      if (event && event.preventDefault) event.preventDefault();
      state.topZones = !state.topZones;
      paint();
    });
    right.append(switcher);
    var who = "—";
    try {
      var me = ctx().identity ? ctx().identity() : null;
      if (me && me.name) who = text(me.name) + (me.admin ? "（admin）" : "");
    } catch (error) { who = "—"; }
    right.append(el("a", {
      href: "#/admin", title: "当前身份（`/api/whoami`）；点一下进管理面"
    }, who));
    bar.append(right);

    if (state.topZones) {
      var menu = el("div", { class: "menu", id: "ws-zones",
        style: "top:42px;right:22px" });
      /* `data.zones` 是 `mm-workspace --list` **减掉当前区**（那一份是给「加进区 ▾」用的）。
         这里要的是"所有区"，所以把当前区补回第一位并标「当前」—— 不另发命令。 */
      var zones = [{ ws_id: state.wsId, name: text(identity.name) || state.wsId,
        current: true }].concat(data.zones || []);
      if (zones.length === 1) menu.append(el("div", { class: "mi" }, "只有这一个区"));
      zones.forEach(function (zone) {
        var isHere = zone.current || String(zone.ws_id) === String(state.wsId);
        var item = el("div", { class: "mi" + (isHere ? " on" : "") },
          text(zone.name) || text(zone.ws_id));
        if (isHere) item.append(el("i", {}, "当前"));
        item.addEventListener("click", function () {
          state.topZones = false;
          location.hash = "#/workspace/" + encodeURIComponent(String(zone.ws_id));
        });
        menu.append(item);
      });
      /* 菜单最后一条是这一屏**唯一**的写动作（建区）：单独一行、用一条分隔线拉开，
         免得点在"切区"的手感上——它写的是 app.db，不是换路由。 */
      var newZone = el("div", {
        class: "mi", id: "ws-newzone",
        style: "margin-top:5px;padding-top:6px;border-top:1px solid rgba(0,0,0,.09);"
          + "color:#7a4a2b",
        title: "建一个个人区（`mm-workspace --create <名字>`）：只建空区、"
          + "不自动切过去、会往 app.db 写一行区"
      }, "＋ 新建区");
      newZone.addEventListener("click", function () {
        state.topZones = false;
        paint();
        createZone();
      });
      menu.append(newZone);
      right.append(menu);
    }
    return bar;
  }

  function phead() {
    var data = state.data || {};
    var identity = data.identity || {};
    var members = data.members || {};
    var people = data.people || {};
    var span = data.time_span || {};
    var observed = data.observed || {};
    /* **没读到就用占位**（`—`），不写「未命名区」/「没有数据」这种断言：
       真相只是"还没读回来"，而用户第一次打开这一屏看到的正是这一刻。 */
    var ready = Boolean(state.ready);
    var facts = el("div", { class: "facts" });
    var totalSpan = el("span", { title: "区里的内容行数（区级：`mm-workspace --members` 的 total；"
      + "与「查哪些类」和条件无关）" });
    var totals = data.totals || {};
    var contentTotal = totals.content !== undefined && totals.content !== null
      ? totals.content : members.total;
    totalSpan.append(el("b", {}, ready ? fmt(contentTotal) : "—"));
    totalSpan.append(document.createTextNode(" 条"));
    facts.append(totalSpan);
    facts.append(el("span", { class: "dot" }, "·"));
    /* D-100：界面上**不出现版本号**，一律给观测时间（`mm-stats` 的最后一个提交点）。
       稿子那句「钉在 #7」是稿子的错；`#head` 只进 `title`，不进展面。 */
    var when = el("span", { title: "#" + fmt(data.head) + "（总库 head；界面上不写版本号，见 D-100）" },
      "观测 ");
    when.append(el("b", {}, ready ? (observed.at || "—") : "—"));
    facts.append(when);
    facts.append(el("span", { class: "dot" }, "·"));
    /* **口径**：这一行三个数都是**区级**的。以前「199 条」是区级、「0 位作者」是筛选级
       （选中「文章」——这个区里 0 篇 → 0 位作者），一行两个口径，读起来像"这个区没有作者"。
       现在作者数取 `people.total_zone`（区里内容行的作者去重，与筛选无关）；
       只有区级那份没算出来时才退到筛选级，并且**当场标出来**。 */
    var authors = el("span", {
      title: people.scope === "filter"
        ? "（当前筛选）这一屏的条件筛完之后还有几位作者"
        : "区里的人：区里内容行的 author_id 去重（区级，与「查哪些类」和条件无关）"
    });
    authors.append(el("b", {}, ready ? fmt(people.total_zone === undefined
      || people.total_zone === null ? people.total : people.total_zone) : "—"));
    authors.append(document.createTextNode(" 位作者"
      + (people.scope === "filter" ? "（当前筛选）" : "")));
    facts.append(authors);
    facts.append(el("span", { class: "dot" }, "·"));
    var covers = el("span", { title: "区里内容的时间跨度（区级：`mm-agg --measure "
      + "min:created_at,max:created_at`，不含 user）" }, "内容时间 ");
    covers.append(el("b", {}, (span.from || "—") + " → " + (span.to || "—")));
    facts.append(covers);

    var head = el("div", { class: "phead", id: "phead" });
    head.append(el("h1", {}, ready ? (text(identity.name) || "（这个区没有名字）") : "—"));
    head.append(el("span", { class: "lock" },
      ready ? (identity.visibility === "public" ? "公开" : "私有") : "·"));
    head.append(facts);
    var update = el("div", {
      class: "upd" + (state.busy ? " busy" : ""), id: "ws-upd",
      disabled: !ready || state.busy > 0 ? true : null,
      title: "`mm-workspace --update <ws> --dry-run --json`：只算计划、不写盘。"
        + "「N 条可更新」这个数命令面不提供，所以这里只给动作，不编数字。"
    }, state.busy ? "检查中…" : "检查更新");
    update.addEventListener("click", function () {
      if (!ready || state.busy) return;
      checkUpdate();
    });
    head.append(update);
    return head;
  }

  function bandEl() {
    if (!state.band) return null;
    var node = el("div", { class: "band", id: "band" });
    node.append(el("b", {}, state.band.error ? "命令失败" : "已执行"));
    node.append(el("span", {}, state.band.text));
    var close = el("span", { class: "x", title: "收起这条" }, "✕");
    close.addEventListener("click", function () { state.band = null; paint(); });
    node.append(close);
    return node;
  }

  function progressEl() {
    /* 旧条**恒不点亮**：它的样式挂在子元素 .progress i 上（workspace.css:83-85），
       而这里从来没造过子元素 ⇒ 它今天在视觉上本就不存在。全站加载条改由
       feedback.js 的 #gbar 承担（docs/21 §2.4）；这一行保留 DOM 是为了不动
       与稿子逐属性对齐的那 5 行 CSS（mockup_report.py 的 0/0 靠它）。 */
    return el("div", { class: "progress", id: "progress" });
  }

  /* ============================================================ 9 · 块：toolbar */

  function toolbar() {
    var bar = el("div", { class: "toolbar" });
    var views = el("div", { class: "views", id: "views" });
    VIEWS.forEach(function (view) {
      var off = state.mode === "people" && (view.k === "field" || view.k === "timeline");
      var node = el("div", {
        class: "view" + (state.view === view.k ? " on" : "") + (off ? " off" : ""),
        "data-act": "view", "data-view": view.k,
        title: off
          ? (view.k === "field" ? "用户没有语义向量" : "用户没有时间轴")
          : "切到「" + view.label + "」视图（同一个载荷，不重新取数）"
      }, view.label);
      node.addEventListener("click", function () {
        if (off) return;
        state.clSel = null;
        state.view = view.k;
        /* 「分布」要投影 + 簇，「时间」要月桶：这两块各自是**别的命令**
           （`mm-vector --project 2` / `mm-events` / `mm-agg --by @month`），第一次切过去时
           载荷里还没有，所以那一档得取一次数；已经有了就直接重绘，不再发命令。 */
        var needField = view.k === "field" && !((state.data || {}).projection);
        var needMonths = view.k === "timeline" && !((state.data || {}).months);
        if (needField || needMonths) {
          refresh(true);
        } else {
          /* **地址栏要跟着换视图收敛**：`project=1` / `similarity` 只在「分布」里才是
             这一屏的查询参数。切回「表」时不收敛，地址栏就留着一个已经不属于当前视图的
             `project=1`（刷新一次会白跑一次 `mm-vector --project 2`），
             而"这一屏的地址 = 这一屏的状态"是这一屏唯一的可复现出口。 */
          syncHash();
          paint();
        }
      });
      views.append(node);
    });
    bar.append(views);

    var right = el("div", { class: "tright", id: "tright" });
    var picked = state.selOrder.length;
    if (picked > 0) {
      var batch = el("div", { class: "batch" });
      batch.append(el("span", { class: "selcount" },
        "已选 " + picked + (state.mode === "people" ? " 人" : " 条")));
      var clear = el("span", { class: "clr", title: "取消全部选中" }, "✕");
      clear.addEventListener("click", function () { clearSel(); });
      batch.append(clear);
      var addBtn = el("button", { class: "btn lite" }, "加进区 ▾");
      addBtn.addEventListener("click", function () {
        state.zoneMenu = !state.zoneMenu;
        state.naming = false;
        paint();
      });
      batch.append(addBtn);
      /* 批量移出同样是**真写**：选中 12 条点一下就没 12 条，所以也两次确认。 */
      var removeBtn = el("button", { class: "btn lite", title: "把选中的移出这个区；要两次确认" }, "移出");
      armToConfirm(removeBtn, "移出", "再点一次确认", function () { removeSelected(); },
        function () { paint(); });
      batch.append(removeBtn);
      var exportBtn = el("button", { class: "btn lite", disabled: true,
        title: cleanReason((disabledEntry("export_selection") || {}).reason) }, "导出");
      batch.append(exportBtn);
      var nameBtn = el("button", { class: "btn lite", disabled: true,
        /* 稿子点「命名」会切输入态（`placeholder="给这 1 条起个名字"` + 「保存」）。
           我们**没有这条命令**——核实过（`mm-relational --help` / 命令总表）：
           `--into NAME` 写的是**结果制品**（`<store>/.results/NAME.jsonl` + 同名
           `.manifest.json`，只写这一页的行、不是这个选区），`--from NAME` 只是把制品
           换成行源；`mm-workspace --create` 命名的是**区**，`mm-event-sign` 命名的是
           **事件**。没有任何一条命令给"选区"起名字，所以这一格保持灰着并把可查的
           原文写进 title。 */
        title: cleanReason((disabledEntry("naming") || {}).reason)
          + "——查法：`mm-relational --help` 的 `--into NAME` 两行"
          + "（`<store>/.results/<NAME>.jsonl` + manifest，写的是本页行、不是选区）；"
          + "`--from NAME` 只把制品当行源；命令总表里没有「给选区命名」这一条" }, "命名");
      batch.append(nameBtn);

      if (state.zoneMenu) {
        var menu = el("div", { class: "menu" });
        var zones = (state.data || {}).zones || [];
        if (!zones.length) {
          menu.append(el("div", { class: "mi" }, "没有别的区"));
        }
        zones.forEach(function (zone) {
          var item = el("div", { class: "mi" }, text(zone.name) || text(zone.ws_id));
          item.append(el("i", {}, String(picked)));
          item.addEventListener("click", function () {
            addEntries(selectedRows().map(function (row) {
              return String(row.kind) + " " + String(row.src_id);
            }), zone.ws_id);
          });
          menu.append(item);
        });
        batch.append(menu);
      }
      right.append(batch);
    } else {
      var panelBtn = el("button", { class: "btn dark" }, "查");
      panelBtn.addEventListener("click", function () {
        state.panelOpen = !state.panelOpen;
        syncHash();
        paint();
      });
      right.append(panelBtn);
      var addBtn2 = el("button", { class: "btn lite" }, "+ 加东西");
      addBtn2.addEventListener("click", function () {
        state.modal = { tab: state.add.mode || "manual" };
        paint();
      });
      right.append(addBtn2);
    }
    bar.append(right);
    return bar;
  }

  /* ============================================================ 10 · 块：qpanel（查） */

  function modeOpt(mode, label, title) {
    var on = state.mode === mode;
    var node = el("span", { class: "opt" + (on ? " on" : ""), title: title || "" }, label);
    node.addEventListener("click", function () {
      if (state.mode === mode) return;
      state.mode = mode;
      state.view = "table";
      /* 稿子 `qmode`：换模式时把选中清掉、把批量条上的两个浮层收起——
         选中是"结果行上的东西"，切到人模式之后那批行已经不在屏幕上了，
         留着批量条就会出现"已选 12 条 / 移出"而屏幕上是人名单。 */
      state.sel = {}; state.selOrder = [];
      state.zoneMenu = false; state.naming = false;
      paint();
    });
    return node;
  }

  function qpanel() {
    var data = state.data || {};
    var panel = el("div", { class: "qpanel", id: "qpanel" });

    /* 查什么：内容 / 人 */
    var modeRow = el("div", { class: "qrow mode" });
    modeRow.append(el("span", { class: "qlab cn" }, "查什么"));
    modeRow.append(modeOpt("content", "内容", "内容行：`mm-relational --workspace … --kind …`"));
    modeRow.append(modeOpt("people", "人",
      "这个区里的用户：人是由内容行的 author_id 反推的（区里没有 user 成员）"));
    if (state.mode === "people") {
      modeRow.append(el("span", { class: "mini", style: "margin-left:4px" },
        "这个区里的用户 · 共 " + (state.ready ? fmt((data.people || {}).total) : "—") + " 人"));
    }
    panel.append(modeRow);

    if (state.mode === "people") {
      panel.append(peoplePanel());
      return panel;
    }

    /* 查哪些类 */
    var kindRow = el("div", { class: "qrow" });
    kindRow.append(el("span", { class: "qlab cn" }, "查哪些类"));
    var chipBox = el("div", { style: "display:flex;gap:6px;flex-wrap:wrap" });
    var counts = ((data.facets || {}).kind_counts) || {};
    KIND_ALL.forEach(function (kind) {
      var on = state.classes.indexOf(kind) >= 0;
      var meta = kindMeta(kind);
      var node = el("span", {
        class: "opt" + (on ? " on" : ""),
        title: "`mm-relational --kind " + kind + "`：这个区里 " + fmt(counts[kind] || 0) + " 条"
          + "（点一下 = 切换这一类；一类都不选 = 六类全要）"
      }, meta.label);
      node.addEventListener("click", function () { toggleClass(kind); });
      chipBox.append(node);
    });

    kindRow.append(chipBox);
    panel.append(kindRow);

    /* 条件行 */
    var cnds = el("div", { class: "cnds" });
    /* 分面 / 时间柱 / 关系图节点落下的筛选**也是条件**：它们进 `composedWhere()`，
       命中数会变。以前它们只在左栏高亮，面板照写「还没有条件，命中就是整个区」——
       读者看到命中 5 却找不到是谁在筛。这里把它们摊成可删的行（`data-del=facet`）。 */
    var facetChips = [];
    if (state.yearPick) {
      facetChips.push({
        label: "年份 " + state.yearPick.year,
        clear: function () { state.yearPick = null; }
      });
    }
    state.authorPicks.forEach(function (id) {
      facetChips.push({
        label: "作者 " + authorLabel(id),
        clear: function () {
          state.authorPicks = state.authorPicks.filter(function (each) { return each !== id; });
        }
      });
    });
    if (state.clusterPick) {
      facetChips.push({
        label: state.clusterPick.label + " · " + (state.clusterPick.src_ids || []).length + " 条",
        clear: function () { state.clusterPick = null; }
      });
    }
    var noConditions = !state.rows.length && !state.rawWhere && !state.orGrp
      && !facetChips.length;
    if (noConditions) {
      cnds.append(el("div", { class: "cnd-sub" }, "还没有条件，命中就是整个区。"));
    }
    state.rows.forEach(function (row) {
      cnds.append(rowHTML(row, false));
    });
    facetChips.forEach(function (chip) {
      var node = el("div", { class: "cnd g" });
      node.append(el("span", { class: "mini" }, "分面"));
      node.append(el("span", { class: "chip" }, chip.label));
      var close = el("span", { class: "x", "data-del": "facet", title: "去掉这一条分面" }, "✕");
      close.addEventListener("click", function () { chip.clear(); refresh(); });
      node.append(close);
      cnds.append(node);
    });
    if (state.rawWhere) cnds.append(rawWhereRow());
    cnds.append(grpHTML());
    if (hybridOn()) cnds.append(hybNote());
    cnds.append(addRow());
    panel.append(cnds);

    /* 算 */
    var compute = el("div", {
      class: "qrow", style: "margin-top:8px;padding-top:10px;border-top:1px solid #E8E2D6"
    });
    compute.append(el("span", { class: "qlab cn" }, "算"));
    var computeBox = el("div", { style: "display:flex;gap:6px;align-items:center;flex-wrap:wrap" });
    computeBox.append(computeOpt("none", "不分组"));
    computeBox.append(computeOpt("group", "按 " + GROUP_LABEL[state.groupBy]));
    computeBox.append(computeOpt("cluster", "聚类"));
    computeBox.append(computeOpt("month", "按 月分桶"));
    if (state.compute === "group") {
      computeBox.append(el("span", { class: "mini" }, "分组"));
      computeBox.append(selectNode(["author", "year", "kind"], state.groupBy, function (value) {
        state.groupBy = value;
        paint();
      }, GROUP_LABEL));
      computeBox.append(el("span", { class: "mini" }, "度量"));
      computeBox.append(selectNode(["avgVote", "count", "median"], state.measure, function (value) {
        state.measure = value;
        paint();
      }, MEASURE_LABEL));
      /* 「中位数」与「平均赞」在这份库里常常**看起来一样**：`p50` 是「升序第
         floor(0.5·(n−1)) 个观测值」（`mm-agg --help` 原话，不插值），当一组的赞
         集中在同一个值附近时，中位数与均值会非常接近——**它们不是同一个算法**，
         所以这里把口径写出来，别让读者以为只是换了个标签。 */
      if (state.measure === "median") {
        computeBox.append(el("span", { class: "mini", style: "width:100%" },
          "中位数 = `mm-agg --measure p50:voteup_count`（升序第 floor(0.5·(n−1)) 个观测值，"
          + "不插值）；和「平均赞」接近是因为这一组的赞本来就集中在同一档附近"));
      }
    } else if (state.compute === "cluster") {
      var clusters = data.clusters || {};
      /* 还没算（`clusters.event_count` 为 null）时**不许写「簇 — 个」**：
         那看起来像"零个簇"，而真相是"这条命令还没跑"。 */
      computeBox.append(el("span", { class: "mini" },
        (clusters.event_count === undefined || clusters.event_count === null)
          ? "还没算（`mm-events` 要跑一次：切到「分布」或点「应用」）· 相似度 ≥ "
            + fixed(state.similarity, 2)
          : "簇 " + fmt(clusters.event_count) + " 个 · 相似度 ≥ " + fixed(state.similarity, 2)
            + "（`mm-events --similarity`）"));
      computeBox.append(rangeNode(min0(), state.similarity, function (value) {
        state.similarity = value;
        return true;
      }, function (value) { state.similarity = value; return true; }));
    } else if (state.compute === "month") {
      computeBox.append(el("span", { class: "mini" }, "按 created_at 的年-月分桶"));
    }
    compute.append(computeBox);
    panel.append(compute);

    /* qfoot */
    var foot = el("div", { class: "qfoot" });
    var rows = data.rows || {};
    var groups = data.groups;
    var count = el("span", { class: "count", id: "qcount",
      "data-tip": "命中数来自 readings.matched",
      "data-tipsub": "mm-relational --workspace … --json → readings.matched / returned" });
    count.innerHTML = countHTMLOf(rows.matched, groups ? (groups.rows || []).length : 0,
      state.compute !== state.applied);
    foot.append(count);
    var cmd = el("span", { class: "cmd" + (state.showCmd ? " done" : "") },
      state.showCmd ? "收起命令预览 ▴" : "看这条件等于什么命令 ▸");
    cmd.addEventListener("click", function () {
      state.showCmd = !state.showCmd;
      paint();
    });
    foot.append(cmd);
    var run = el("div", { class: "run" });
    var apply = el("button", {
      class: "btn " + (state.compute !== state.applied ? "dark" : "lite")
    }, "应用");
    apply.addEventListener("click", function () {
      state.applied = state.compute;
      refresh();
    });
    run.append(apply);
    foot.append(run);
    panel.append(foot);

    if (state.showCmd) panel.append(cmdBlock());
    return panel;
  }

  function min0() { return 0; }

  function selectNode(values, current, onChange, labels) {
    var node = el("select", { class: "sel" });
    values.forEach(function (value) {
      var option = el("option", { value: value }, (labels || {})[value] || value);
      if (String(value) === String(current)) option.setAttribute("selected", "");
      node.append(option);
    });
    node.addEventListener("change", function (event) { onChange(event.target.value); });
    return node;
  }

  function rangeNode(low, current, onInput, onChange) {
    var node = el("input", {
      class: "semr", type: "range", min: String(low), max: "1", step: "0.01",
      value: String(current === null || current === undefined ? 0.70 : current)
    });
    node.addEventListener("input", function (event) { onInput(Number(event.target.value)); });
    node.addEventListener("change", function (event) {
      var value = Number(event.target.value);
      onChange(value);
      state.similarity = value;
      refresh();
    });
    return node;
  }

  function countHTMLOf(matched, groupCount, dirty) {
    var suffix = state.mode === "people" ? " 人" : " 条";
    /* **还没读回来就不写"命中 — 条"**：`—` 读起来是"这个区没有东西"，
       而真相是"这一次还没回来"。所以未就绪时说的是正在做的事。 */
    if (!state.ready) return "读数中…";
    var html = "命中 <b>" + fmtNum(matched === undefined ? null : matched) + "</b>" + suffix;
    if (groupCount) {
      html += ' <span class="arrow">→</span> 分成 <b>' + fmtNum(groupCount) + "</b> 组";
    }
    if (dirty) html += ' <span class="dirty">· 算 已改，待应用</span>';
    return html;
  }

  /** 「查哪些类」的点击语义：**每次点击都是 toggle**，没有修饰键、没有例外。
   *
   *  这是稿子 `case 'cls'` 的原文（L4340-4346）：
   *
   *      var li = state.classes.slice();
   *      var ati = li.indexOf(ds.val);
   *      if (ati >= 0) li.splice(ati, 1); else li.push(ds.val);
   *      state.classes = KIND_ORDER.filter(x => li.indexOf(x) >= 0);
   *
   *  三点都是照抄、不是"顺手"：
   *
   *  1. **普通点击就是 toggle**。稿子全文 `shiftKey|ctrlKey|metaKey|altKey` **0 命中**——
   *     没有"Shift+点加选"这回事。以前这里把"普通点击"做成独占单选、Shift 才多选，
   *     于是点「文章」会把「回答」灭掉（稿子不会），点已选中的那个会弹一句
   *     「命令失败 已经是「只看这一类」了」——**那句红字本身就是错的**：稿子判的是"取消"。
   *  2. **空了不是错**。`state.classes` 空 = 六类全要（稿子 `matchConds` L1716
   *     `if (skip!=='kind' && state.classes.length && …)`、`cmdLines` L2169
   *     `state.classes.length ? filter(...) : KIND_ORDER.slice()`）。所以这里既不弹红条、
   *     也不"至少留一类"。
   *  3. **点完必须发查询**（`refresh()`）：chip 亮了而命中和分面还是上一类的数，
   *     就是"点了没反应"。
   */
  function toggleClass(kind) {
    var list = state.classes.slice();
    var at = list.indexOf(kind);
    if (at >= 0) list.splice(at, 1); else list.push(kind);
    /* 顺序按 `KIND_ORDER` 收敛（稿子同一行做的事）：hash 里的 `kind=` 才稳定。 */
    state.classes = KIND_ORDER.filter(function (name) { return list.indexOf(name) >= 0; });
    refresh();
  }



  function rawWhereRow() {
    var row = el("div", { class: "cnd g" });
    row.append(el("span", { class: "mini" }, "地址栏带来的条件"));
    var input = el("input", { class: "numin w", value: state.rawWhere });
    input.addEventListener("change", function (event) {
      state.rawWhere = String(event.target.value || "").trim();
      refresh();
    });
    row.append(input);
    var close = el("span", { class: "x", title: "去掉这一段" }, "✕");
    close.addEventListener("click", function () { state.rawWhere = ""; refresh(); });
    row.append(close);
    return row;
  }

  /* ---- 一行条件 ---- */

  function rowHTML(row, inGroup) {
    if (row.t === "field") return fieldRowHTML(row, inGroup);
    if (row.t === "rel") return relRowHTML(row, inGroup);
    if (row.t === "sem") return semRowHTML(row, inGroup);
    return el("div", { class: "cnd" });
  }

  function rowHead(row, inGroup) {
    return el("div", { class: "cnd" + (inGroup ? " g" : "") });
  }

  function delButton(row) {
    var close = el("span", { class: "x", "data-del": "row", title: "去掉这条条件" }, "✕");
    close.addEventListener("click", function () { delRow(row.id); });
    return close;
  }

  /** 一列是不是"这一类真有的、且有值"的列。返回 `null` = 可选；否则返回禁用的原因。
   *
   *  判据全部来自载荷：`columns.by_kind`（每一类声明了哪些列，`mm-profile --kind K`）
   *  与 `columns.present_by_kind`（每一类每一列 `n_present`）。**`present = 0` 就是
   *  "这一类没有这一列的值"**——稿子把这一类的东西禁用掉（实测：内容模式下
   *  `gender / is_org / is_vip / follower_count / answer_count / articles_count`
   *  六个 `<option>` 带 `disabled`，`optgroup` 的 label 写着"人群属性在用户行上"）。
   *
   *  我们多一层：`voteup_count` 在**文章**上 `n_present = 0`（794 行全空），
   *  这种"列在、值全空"的也必须禁用——发出去 `>= 100` 只会撞 `NoneType` 退 1。 */
  function columnBlockReason(name) {
    var columns = (state.data || {}).columns || {};
    var byKind = columns.by_kind || {};
    var present = columns.present_by_kind || {};
    var now = (columns.kinds || []).slice();
    if (!now.length && columns.kind) now = [String(columns.kind)];
    if (!now.length) return null;
    var having = now.filter(function (kind) { return (byKind[kind] || []).indexOf(name) >= 0; });
    if (!having.length) {
      var family = COLUMN_FAMILY[name];
      return "「" + name + "」不是 " + now.join(" / ") + " 的列（`mm-profile --kind "
        + now[0] + "` 的 columns 里没有它）"
        + (family ? "——它是**" + family + "行**上的列：勾上那一类才用得上" : "");
    }
    if (having.length < now.length) {
      return "多类查询里 `--where` 要求每一列在**每一类**里都有；「" + name + "」只在 "
        + having.join(" / ") + " 上有（`mm-profile --kind <类>` 对照）";
    }
    var empty = having.filter(function (kind) {
      var table = present[kind] || {};
      return Object.prototype.hasOwnProperty.call(table, name) && Number(table[name]) === 0;
    });
    if (empty.length) {
      var stat = columnStat(name);
      var rows = stat ? (Number(stat.present || 0) + Number(stat.missing || 0)) : null;
      return "「" + name + "」在 " + empty.join(" / ") + " 上 0 条有值（`mm-profile --kind "
        + empty[0] + "` → n_present=0" + (rows ? "，" + fmt(rows) + " 行一格都没值" : "")
        + "）：这一列每一格都是 None，任何比较都会让命令退 1";
    }
    return null;
  }

  /** 字段下拉里那**一份清单**：这一类真有的列 + 稿子里那 15 项里剩下的（禁用）。 */
  function fieldCatalog() {
    var columns = (state.data || {}).columns || {};
    var byKind = columns.by_kind || {};
    var now = (columns.kinds || []).slice();
    if (!now.length && columns.kind) now = [String(columns.kind)];
    var seen = {};
    var out = [];
    function push(name) {
      name = String(name);
      if (!name || seen[name]) return;
      seen[name] = 1;
      out.push(name);
    }
    /* ① 当前这几类声明的列（这一类真有的，顺序照 `mm-profile`） */
    now.forEach(function (kind) { (byKind[kind] || []).forEach(push); });
    /* ② 稿子那 15 项里剩下的：**列出来、禁用、写原因**（不"消失"）
     *
     *  稿子 `COLS`（L2335 `mkField` / L2593 那一带）就是这 15 项，其中 6 项在内容模式下
     *  是 `disabled` 的。用户的原话：只列"这一类真有且 present>0"的，其余 disabled 并
     *  在 `title` 写清原因 —— 所以这里不把它们藏起来。 */
    MOCKUP_COLUMNS.forEach(push);
    return out;
  }

  function fieldRowHTML(row, inGroup) {
    var node = rowHead(row, inGroup);
    var columnSelect = el("select", { class: "sel fl" });
    /* 切类之后，上一条条件可能选着**这一类没有的列**：下拉里要还看得见它（否则
       select 会静默显示成第一个选项，读者以为条件变了），并标出它在这一类里没有。 */
    var catalog = fieldCatalog();
    if (row.column && catalog.indexOf(row.column) < 0) {
      var stale = el("option", { value: row.column }, "（这一类没有：" + row.column + "）");
      stale.setAttribute("selected", "");
      stale.setAttribute("disabled", "");
      columnSelect.append(stale);
    }
    TIERS.forEach(function (tier) {
      var group = el("optgroup", {
        label: tier === "人群" ? "人群 · 人群属性在用户行上，内容行只有作者编号" : tier
      });
      var any = false;
      catalog.forEach(function (name) {
        if ((TIER_OF[name] || "规模") !== tier) return;
        any = true;
        /* 列名后面跟上 `mm-profile` 的读数：`present = 0` 就是"这一类没有这一列的值"。
           禁用的那几项另加一行短标记，鼠标悬停有完整原因（`title`）。 */
        var stat = columnStat(name);
        var blocked = columnBlockReason(name);
        var label = name;
        if (blocked) {
          label = name + (stat && Number(stat.present || 0) === 0
            ? "（这一类 0 条有值）" : "（这一类没有）");
        } else if (stat && Number(stat.missing || 0) > 0 && Number(stat.present || 0) > 0) {
          label = name + "（" + fmt(stat.missing) + " 条空）";
        }
        var option = el("option", { value: name }, label);
        if (blocked) {
          option.setAttribute("disabled", "");
          option.setAttribute("title", blocked);
          if (String(name) === String(row.column)) option.setAttribute("selected", "");
        }
        if (String(name) === String(row.column)) option.setAttribute("selected", "");
        group.append(option);
      });
      if (any) columnSelect.append(group);
    });
    columnSelect.addEventListener("change", function (event) {
      var name = event.target.value;
      row.column = name;
      var form = (COLUMN_FORMS[name] || {}).form || "num";
      row.op = form === "date" ? "dateBetween" : (form === "key" ? "in" : (form === "bool" ? "is" : "between"));
      row.vals = []; row.a = ""; row.b = ""; row.from = ""; row.to = "";
      paint();
    });
    node.append(columnSelect);

    var form = (COLUMN_FORMS[row.column] || {}).form || "num";
    var ops = form === "key" ? ["in", "notin"]
      : form === "bool" ? ["is", "isnot", "any"]
        : form === "enum" ? ["is", "isnot"]
          : form === "date" ? ["dateBetween", "before", "after"]
            : ["between"];
    var opSelect = selectNode(ops, row.op, function (value) {
      row.op = value;
      paint();
    }, OP_LABEL);
    node.append(opSelect);
    node.append(valHTML(row, form));

    var clause = clauseOf(row);
    if (!clause) node.append(el("span", { class: "cnd-note" }, "这条还没填完，暂时不限制"));
    node.append(delButton(row));
    var warn = clauseWarn(row);
    if (!warn) return node;
    var box = el("div", {});
    box.append(node);
    box.append(warn);
    return box;
  }

  function clauseWarn(row) {
    var shared = (((state.data || {}).columns || {}).shared) || [];
    var kindName = text(((state.data || {}).columns || {}).kind) || "这一类";
    if (shared.length && row.column && shared.indexOf(row.column) < 0) {
      return el("div", { class: "cnd-warn" }, "「" + row.column + "」不是 " + kindName
        + " 的列（`mm-profile --kind " + kindName + "` 里没有它）：这条条件**不会发出去**。"
        + "换回有这一列的那一类，或者改选一列。");
    }
    var stat = columnStat(row.column);
    if (stat && Number(stat.present || 0) === 0) {
      return el("div", { class: "cnd-warn" }, "「" + row.column + "」在 " + kindName
        + " 上 0 条有值（`mm-profile` → n_present=0 / missing=" + fmt(stat.missing)
        + "）：这一列每一格都是 None，任何比较都会让命令退 1。"
        + "这条条件**不会发出去**——换一列有值的（如 `voteup_count` / `like_count`）。");
    }
    if (row.column !== "author_id") return null;
    var counts = {};
    (((state.data || {}).facets || {}).authors || []).forEach(function (item) {
      counts[String(item.author_id)] = item.count;
    });
    var missing = (row.vals || []).filter(function (value) { return !counts[String(value)]; });
    if (!missing.length) return null;
    return el("div", { class: "cnd-sub" }, "选的人里有 " + missing.length
      + " 位不在这个区里（区内没有他的内容），这条条件对他们筛不出东西");
  }

  function valHTML(row, form) {
    var box = el("span", { class: "valbox" });
    if (form === "key") {
      var chips = (row.vals || []).map(function (value) {
        var chip = el("span", { class: "chip" });
        chip.append(el("b", {}, labelOfKey(row.column, value)));
        /* 稿子在这一格还写着"这一位在区里有几条"：键集里的值查得到就带上，查不到就不写。 */
        var rowsHere = row.column === "author_id" ? authorZoneRows(value) : 0;
        if (rowsHere) {
          /* 这里是**区里**的条数（`people.rows[].rows_in_zone`，跨类合计），
             与当前类的命中数不是一个口径 —— 所以写全「区里 N 条」。 */
          chip.append(document.createTextNode(" · 区里 " + fmt(rowsHere) + " 条"));
        }
        var close = el("span", { class: "x", title: "去掉这个键" }, "✕");
        close.addEventListener("click", function () {
          row.vals = row.vals.filter(function (each) { return String(each) !== String(value); });
          refresh();
        });
        chip.append(close);
        box.append(chip);
      });
      var find = el("span", { class: "addcond" }, "+ 选");
      find.addEventListener("click", function () {
        state.picker = {
          kind: row.column === "question_id" ? "question" : (row.column === "author_id" ? "author" : "key"),
          act: "rowfind", rowId: row.id, q: ""
        };
        paint();
      });
      box.append(find);
      return box;
    }
    if (form === "bool") {
      if (row.op === "any") return el("span", { class: "mini" }, "不限");
      box.append(selectNode(["1", "0"], String(row.v), function (value) {
        row.v = value;
        refresh();
      }, { "1": "是", "0": "否" }));
      return box;
    }
    if (form === "enum") {
      var opts = ((COLUMN_FORMS[row.column] || {}).opts) || [];
      var labels = {};
      opts.forEach(function (pair) { labels[pair[0]] = pair[1]; });
      box.append(selectNode(opts.map(function (pair) { return pair[0]; }), String(row.v),
        function (value) { row.v = value; refresh(); }, labels));
      return box;
    }
    if (form === "date") {
      var from = el("input", {
        class: "dtin", type: "date", value: text(row.from)
      });
      from.addEventListener("change", function (event) { row.from = event.target.value; refresh(); });
      box.append(from);
      if (row.op === "dateBetween") {
        box.append(el("span", { class: "mini" }, "至"));
        var to = el("input", { class: "dtin", type: "date", value: text(row.to) });
        to.addEventListener("change", function (event) { row.to = event.target.value; refresh(); });
        box.append(to);
        box.append(el("span", { class: "cnd-note" }, "→ created_at 的半开区间"));
      } else {
        box.append(el("span", { class: "cnd-note" },
          "→ " + (row.op === "before" ? "created_at < 那一天" : "created_at ≥ 那一天")));
      }
      return box;
    }
    var low = el("input", { class: "numin", value: text(row.a), placeholder: "不限" });
    low.addEventListener("change", function (event) { row.a = event.target.value; refresh(); });
    box.append(low);
    box.append(el("span", { class: "mini" }, "至"));
    var high = el("input", { class: "numin", value: text(row.b), placeholder: "不限" });
    high.addEventListener("change", function (event) { row.b = event.target.value; refresh(); });
    box.append(high);
    return box;
  }

  function labelOfKey(column, value) {
    var list = column === "question_id"
      ? (((state.data || {}).questions || {}).rows || [])
      : (((state.data || {}).people || {}).rows || []);
    for (var i = 0; i < list.length; i++) {
      if (String(list[i].src_id) === String(value)) {
        return column === "question_id"
          ? (text(list[i].title).slice(0, 16) || ("#" + value))
          : (text(list[i].name) || ("（库里没有这条用户）" + String(value).slice(0, 8)));
      }
    }
    return String(value).slice(0, 16);
  }

  function relRowHTML(row, inGroup) {
    var box = el("div", {});
    var node = rowHead(row, inGroup);
    node.append(el("span", { class: "mini" }, "作者"));
    node.append(el("span", { class: "mini" }, "在此人的"));
    var hops = el("input", {
      class: "numin", type: "number", min: "1", max: "3", style: "width:46px",
      value: String(row.hops || 2)
    });
    hops.addEventListener("change", function (event) {
      row.hops = Math.max(1, Math.min(3, Number(event.target.value) || 2));
      refresh();
    });
    node.append(hops);
    node.append(el("span", { class: "mini" }, "跳内"));
    var chip = el("span", {
      class: "chip", style: "cursor:pointer", title: "换一个起点"
    });
    chip.append(el("b", {}, text(row.seedName) || "选一个起点"));
    chip.append(el("span", { class: "x" }, "▾"));
    chip.addEventListener("click", function () {
      state.picker = { kind: "relstart", act: "relstart", rowId: row.id, q: "" };
      paint();
    });
    node.append(chip);
    node.append(el("span", { class: "mini" }, "方向"));
    node.append(selectNode(["out", "in", "both"], row.dir || "out", function (value) {
      row.dir = value;
      refresh();
    }, { out: "他关注的", in: "关注他的", both: "双向" }));
    node.append(delButton(row));
    box.append(node);

    var graph = (state.data || {}).graph;
    if (!row.seed) {
      box.append(el("div", { class: "cnd-sub" }, "还没选起点：这一条暂时不限制"));
    } else if (!row.expanded) {
      /* 稿子 `rowHTML`（L2565-2566）：**先「展开」才生效**。
       * 「加一条关系条件」不是一个已经生效的筛选，而是一句待展开的话——不展开时
       * 这一条**不限制**（`--seed` 不发给 `mm-graph`），点「展开」才真跑那条命令。 */
      var info0 = el("div", { class: "cnd-sub" });
      var go = el("span", { class: "addcond" }, "展开");
      go.addEventListener("click", function () {
        row.expanded = true;
        refresh();
      });
      info0.append(go);
      info0.append(el("span", { class: "mini" }, "还没展开，这一条暂时不限制"));
      box.append(info0);
    } else if (!graph) {
      box.append(el("div", { class: "cnd-sub" }, "正在展开…"));
    } else if (graph.error) {
      box.append(el("div", { class: "cnd-warn" }, "展开失败（mm-graph）：" + graph.error));
    } else {
      var info = el("div", { class: "cnd-sub" }, "↳ 展开 ");
      info.append(el("b", {}, fmt(graph.total)));
      info.append(document.createTextNode(" 人 · 区内 "));
      info.append(el("b", {}, graph.in_zone === null || graph.in_zone === undefined
        ? "这次没算" : fmt(graph.in_zone)));
      info.append(document.createTextNode(graph.in_zone === null || graph.in_zone === undefined
        ? "（这次只请求了结果块，分面没算：`only=rows`）" : " 人（深度 " + fmt(graph.depth) + "）"));
      box.append(info);
      /* "筛不出东西"只在**两个读数都指向 0** 时才说（区内交集 0 且结果 0）；
         交集没算（null）时不许下这个结论。 */
      if (graph.in_zone === 0 && Number(((state.data || {}).rows || {}).matched) === 0) {
        box.append(el("div", { class: "cnd-warn" },
          "这个起点展开的人没一个在这个区里，这条条件筛不出东西（`mm-graph` 是全库展开，"
          + "区内交集在页面这一层算）"));
      }
    }
    return box;
  }

  function semRowHTML(row, inGroup) {
    var box = el("div", {});
    var node = rowHead(row, inGroup);
    node.append(el("span", { class: "mini" }, "意思相近于"));
    var input = el("input", {
      class: "numin w", value: text(row.seed), spellcheck: "false",
      placeholder: "一段话（`SIMILAR \"…\"`：语句形态里只收双引号字符串，所以不能含 \"）"
    });
    input.addEventListener("change", function (event) {
      row.seed = String(event.target.value || "").trim();
      refresh();
    });
    node.append(input);
    node.append(delButton(row));
    box.append(node);

    var semantics = (state.data || {}).semantics;
    var matched = semantics && semantics.text === row.seed ? semantics.matched : null;
    var line = el("div", { class: "valbox", style: "width:100%;padding:2px 0 0 1px" });
    /* 阈值滑块（稿子 `input[type=range]`，step 0.01，**能拖**）。
     *
     * 稿子实测：把 0.82 拖到 0.60，`#qcount` 从「命中 62 条」变「命中 146 条」，
     * 语义行自己的「· 命中 80 条」变「· 命中 191 条」——两边都跟着变。
     *
     * 命令面**没有阈值形态**（`mm-vector` 只有 `-k`；语句关键字只有
     * `EXPLAIN/FIND/FOLLOWING/WHERE/SIMILAR/VECTOR/TOP/PLAN`；`WHERE score >= x` 退 3：
     * 「`score` 在 answer 里没有这一列」——它是 `SIMILAR` 的合成列）。所以阈值不是
     * 命令的开关，而是**在 TOP 200 窗口上按 `score` 筛**：拖一下 = 真的重发一次
     * `--statement '… SIMILAR "…" TOP 200'`，命中数是"窗口内 score ≥ 阈值"的行数，
     * 服务端把这句话写在 `semantics.window` 里，页面照原样贴出来。 */
    var thr = row.thr === null || row.thr === undefined ? 0.70 : row.thr;
    var slider = el("input", {
      class: "semr", type: "range", min: "0", max: "1", step: "0.01",
      value: String(thr),
      title: "阈值：`SIMILAR` 没有下限档，这一格落成「TOP 200 窗口内按 score 筛」——"
        + "拖动会重发同一条 --statement"
    });
    var thrLabel = el("span", { class: "mini" }, "阈值 ≥ " + fixed(thr, 2));
    slider.addEventListener("input", function (event) {
      thrLabel.textContent = "阈值 ≥ " + fixed(Number(event.target.value), 2);
    });
    slider.addEventListener("change", function (event) {
      row.thr = Number(event.target.value);
      refresh();
    });
    line.append(slider);
    line.append(thrLabel);
    line.append(el("span", { class: "mini" }, "· 命中 " + fmt(matched) + " 条"));
    line.append(el("span", { class: "mini" }, "· 取前 " + fmt(row.k) + " 条"));
    box.append(line);
    if (semantics && semantics.window) {
      box.append(el("div", { class: "vecnote", "data-tip": "阈值是怎么落成命令的",
        "data-tipsub": "`SIMILAR` 没有阈值形态：`top-k` 之后按 score 筛" },
        text(semantics.window)));
    }

    if (semantics && semantics.statement) {
      var note = el("div", {
        class: "vecnote", "data-tip": "这一条数是怎么来的",
        "data-tipsub": "mm-relational --workspace … --statement 'FIND … SIMILAR …' --json",
        title: "点/悬停看语句原文"
      }, "语句：" + semantics.statement);
      box.append(note);
    } else if (semantics && semantics.error) {
      box.append(el("div", { class: "cnd-warn" }, "语义条件失败：" + semantics.error));
    } else if (!text(row.seed)) {
      box.append(el("div", { class: "cnd-sub" },
        "还没填文本：这一条暂时不限制（语义走 `--statement`，不是 `--where`）"));
    }
    return box;
  }

  function grpHTML() {
    if (!state.orGrp) return el("span", { style: "display:none" });
    var box = el("div", { class: "ogroup" });
    var head = el("div", { class: "ogroup-h" });
    head.append(el("span", {}, "其中至少满足一项"));
    head.append(el("span", { class: "ln" }));
    var close = el("span", { class: "x", "data-del": "group", title: "去掉或组" }, "✕");
    close.addEventListener("click", function () { state.orGrp = null; refresh(); });
    head.append(close);
    box.append(head);
    var inner = el("div", { class: "cnds", style: "margin-top:2px" });
    if (!state.orGrp.rows.length) inner.append(el("div", { class: "cnd-sub" }, "组里还没有条件"));
    state.orGrp.rows.forEach(function (row) { inner.append(rowHTML(row, true)); });
    box.append(inner);
    var add = el("div", { class: "addrow" });
    var field = el("span", { class: "addcond" }, "+ 组内条件");
    field.addEventListener("click", function () {
      rowSeq += 1;
      state.orGrp.rows.push({
        id: "c" + rowSeq, t: "field", column: (columnNames()[0] || null),
        op: "between", vals: [], v: "1", a: "", b: "", from: "", to: ""
      });
      paint();
    });
    add.append(field);
    box.append(add);
    return box;
  }

  function columnNames() {
    /* 组内条件的缺省列：同样只给**这一屏真能用**的列（与字段下拉同一个判据）。 */
    return fieldCatalog().filter(function (name) { return !columnBlockReason(name); });
  }

  function hybNote() {
    var box = el("div", { class: "hybnote" });
    box.append(el("span", {}, "这是混合检索的三段，顺序会影响速度"));
    box.append(el("span", { class: "sep" }, "·"));
    box.append(el("span", { class: "mini" }, "执行顺序"));
    var select = el("select", { class: "sel" });
    HYBRID_ORDER.forEach(function (order) {
      var option = el("option", { value: order }, order);
      if (order === ((state.hybrid || {}).order || "auto")) option.setAttribute("selected", "");
      select.append(option);
    });
    select.addEventListener("change", function (event) {
      if (!state.hybrid) state.hybrid = { order: "auto" };
      state.hybrid.order = event.target.value;
      refresh();
    });
    box.append(select);
    /* 三段之外还挂着别的条件行时**要说出来**：`mm-hybrid` 的参数表里没有 `--where`，
       那几条这一趟不参与（稿子同样只发混合那一条，但它不说）。 */
    var extra = state.rows.filter(function (row) { return !row.hz; }).length;
    if (extra) {
      box.append(el("span", { class: "sep" }, "·"));
      box.append(el("span", { class: "mini" },
        "另外 " + extra + " 条条件这次不参与（`mm-hybrid` 没有 `--where`）"));
    }
    /* 「铺好了但语义那一段还没填文本」：**发不出混合**（`--query` 必填），
       这时页面上发的是三行各自的条件——必须说出来，否则读者以为混合已经跑了。 */
    if (hybridOn() && !hybridReady()) {
      box.append(el("span", { class: "mini", style: "width:100%;color:#8E3B2C" },
        "语义那一段还没填文本：`mm-hybrid` 的 `--query` 是必填的，所以这一趟发的是"
        + "三行各自的条件（关系 + 字段 + 语义），不是一条 `mm-hybrid`"));
    }
    var remove = el("span", { class: "x", title: "去掉这三条混合模板条件" }, "✕");
    remove.addEventListener("click", function () {
      state.rows = state.rows.filter(function (row) { return !row.hz; });
      refresh();
    });
    box.append(remove);
    var hybrid = (state.data || {}).hybrid;
    if (hybrid && hybrid.plan && hybrid.plan.length) {
      box.append(el("span", { class: "mini", style: "width:100%;color:var(--ws-faint)" },
        hybrid.plan[0] || ""));
    }
    return box;
  }

  function addRow() {
    var row = el("div", { class: "addrow" });
    function addcond(label, title, onClick, enabled) {
      var node = el("span", { class: "addcond", title: title }, label);
      if (enabled === false) { node = el("span", { class: "opt dim", title: title }, label); return node; }
      node.addEventListener("click", onClick);
      return node;
    }
    row.append(addcond("+ 字段条件", "加一条 `列 运算符 值`（→ `--where`）", function () {
      addFieldRow();
    }));
    row.append(addcond("+ 关系条件",
      "`mm-graph --seed <起点> --hops n --direction …` → 展开出一批作者 → `author_id in […]`",
      function () { addRelRow(); }, Boolean((((state.data || {}).people || {}).rows || []).length)));
    row.append(addcond("+ 语义条件",
      "`mm-relational --statement 'FIND … SIMILAR \"…\" TOP n'`（`--where` 里没有 SIMILAR）",
      function () { addSemRow(); }, true));
    if (!state.orGrp) {
      row.append(addcond("+ 或组", "组内条件用 `or` 连起来（与顶层条件是 `and`）", function () {
        rowSeq += 1;
        state.orGrp = { id: "g" + rowSeq, rows: [] };
        paint();
      }));
    }
    row.append(addcond("⊕ 混合模板",
      "一次铺三条并列条件（关系 + 字段 voteup_count + 语义），三段是同一条 `mm-hybrid` 管道",
      function () { addHybrid(); }, !hybridOn()));
    return row;
  }

  function computeOpt(mode, label) {
    var on = state.compute === mode;
    var node = el("div", { class: "opt" + (on ? " on" : "") }, label);
    node.addEventListener("click", function () {
      state.compute = on ? "none" : mode;
      paint();
    });
    return node;
  }

  /* ---- 命令预览 + 执行计划 ---- */

  function cmdBlock() {
    var wrap = el("div", { class: "cmdwrap" });
    var bar = el("div", { class: "cmdbar" });
    bar.append(el("span", { class: "mini" }, "命令预览 · 只读"));
    var copy = el("button", { class: "btn lite" }, "复制");
    copy.addEventListener("click", function () { copyCmd(); });
    bar.append(copy);
    if (state.copied) bar.append(el("span", { class: "mini", style: "color:var(--ws-yes)" }, "已复制"));
    wrap.append(bar);
    wrap.append(el("pre", { class: "cmdpre" }, commandLines().join("\n")));
    var planbar = el("div", { class: "planbar" });
    var planh = el("span", { class: "mini planh" },
      "执行计划 " + (state.showPlan ? "▴" : "▸"));
    planh.addEventListener("click", function () {
      state.showPlan = !state.showPlan;
      paint();
    });
    planbar.append(planh);
    if (state.showPlan) planbar.append(el("span", { class: "mini" }, "只读"));
    wrap.append(planbar);
    if (state.showPlan) wrap.append(el("pre", { class: "planpre" }, planLines().join("\n")));
    return wrap;
  }

  /** 命令预览：**这一屏真正发出去的每一条命令**（不是"等价物"）。 */
  function commandLines() {
    var data = state.data || {};
    var ws = text(data.ws_id) || state.wsId;
    var lines = [];
    if (state.mode === "people") {
      lines.push("mm-agg --workspace " + ws + " --kind " + (state.classes.join(" ") || "…")
        + " --by author_id @year --top 1000 --json        # 作者边际 = 区里的人");
      lines.push("mm-relational --kind user --select src_id,name,url_token,gender,is_org,is_vip,"
        + "follower_count,answer_count,articles_count --where \"src_id in […]\" --json");
      lines.push("# 人模式四个分面在**这份载荷上**过滤，不再发命令");
      return lines;
    }
    var where = composedWhere();
    var rel = relRow();
    /* 混合检索就绪时**不画 `mm-graph` 那一行**：起点的展开是 `mm-hybrid --follower`
       自己的事（稿子 `hybridCmdLine()` 只给一条命令）。 */
    if (rel && rel.seed && !hybridReady()) {
      lines.push("mm-graph --seed " + rel.seed + " --hops " + (rel.hops || 2)
        + " --direction " + (rel.dir || "out") + " --json");
    }
    var sem = semRow();
    if (hybridReady()) {
      /* 稿子 `hybridCmdLine()`：混合检索时命令预览**只剩这一条**（三段是同一条管道）。 */
      var hg = hybridRow("graph"), hv = hybridRow("vote"), hs = hybridRow("vec");
      lines.push("mm-hybrid --workspace " + ws + " --follower " + (hg.seedToken || "…")
        + " --min-voteup " + (hv.a === "" || hv.a === null || hv.a === undefined ? "0" : hv.a)
        + " --similar \"" + (text(hs.seed).trim() || "…") + "\" -k " + (hs.k || 200)
        + " --plan " + ((state.hybrid || {}).order || "auto") + " --json");
    } else if (sem && text(sem.seed).trim()) {
      lines.push("mm-relational --workspace " + ws + " --statement 'FIND "
        + (state.classes[0] || "…") + (where ? " WHERE " + where : "")
        + " SIMILAR \"" + text(sem.seed).trim() + "\" TOP " + PAGE_LIMIT + "' --json");
      /* 阈值不是命令开关：它在 TOP 之后按 `score` 筛（见 `semRowHTML`）。 */
      if (sem.thr !== null && sem.thr !== undefined) {
        lines.push("# 阈值 " + fixed(sem.thr, 2) + "：`SIMILAR` 没有下限档 ⇒ TOP "
          + Math.max(PAGE_LIMIT, 200) + " 之后按 score 筛（服务端同一句话写在 semantics.window）");
      }
    } else {
      lines.push("mm-relational --workspace " + ws + " --kind " + (state.classes.join(" ") || "…")
        + (where ? " --where \"" + where + "\"" : "") + " --limit " + PAGE_LIMIT + " --json");
    }
    lines.push("mm-agg --workspace " + ws + " --kind " + (state.classes.join(" ") || "…")
      + " --by author_id @year --top 1000 --json        # 左栏：年份 / 作者两条分面");
    if (state.compute === "cluster") {
      lines.push("mm-events --workspace " + ws + " --similarity " + fixed(state.similarity, 2) + " --json");
    } else if (state.compute === "group" || state.compute === "month") {
      var dim = state.compute === "month" ? "@month" : (state.groupBy === "author" ? "author_id"
        : state.groupBy === "year" ? "@year" : "kind");
      var measure = state.measure === "avgVote" ? "mean:voteup_count"
        : state.measure === "median" ? "p50:voteup_count" : "count";
      lines.push("mm-agg --workspace " + ws + " --kind " + (state.classes.join(" ") || "…")
        + (where ? " --where \"" + where + "\"" : "") + " --by " + dim
        + " --measure " + measure + "        # 分组跑在**当前筛选**上");
    }
    lines.push("mm-profile --kind " + (state.classes[0] || "…") + " --json        # 列清单与空值率");
    return lines;
  }

  /** 执行计划：**真数**只有混合那一条有（`mm-hybrid` 自己打印代价与翻转点）；其余照实说。 */
  function planLines() {
    var hybrid = (state.data || {}).hybrid;
    if (hybrid && hybrid.plan && hybrid.plan.length) return hybrid.plan.slice();
    return [
      "这一屏的命令都是单条只读命令，`--json` 不给执行计划。",
      "要计划得单独跑 `mm-explain`（本屏不调：它是另一条命令，会让这一屏多发一次取数）。",
      "所以这里不编数字：上面那几条命令的代价，命令行上跑一次 `mm-explain` 就有。"
    ];
  }

  function copyCmd() {
    var body = commandLines().join("\n");
    function done() {
      state.copied = true;
      paint();
      window.setTimeout(function () { state.copied = false; paint(); }, 2000);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(body).then(done, function () { fallbackCopy(body, done); });
      return;
    }
    fallbackCopy(body, done);
  }

  function copyPlain(body, done) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(body).then(done, function () { fallbackCopy(body, done); });
      return;
    }
    fallbackCopy(body, done);
  }

  function fallbackCopy(body, done) {
    var area = document.createElement("textarea");
    area.value = body;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.left = "-9999px";
    document.body.appendChild(area);
    area.select();
    try { document.execCommand("copy"); done(); } catch (error) { band("复制失败：" + error.message, true); }
    document.body.removeChild(area);
  }

  /* ============================================================ 11 · 块：人模式的查面板 */

  /* 稿子 `P_FIELDS`（L1797-1807）**逐条照抄**：8 个字段各自允许的运算符、取值形态。
   * 这一张表就是"人模式能加什么条件"的全部——上一轮它整块没渲染，于是人模式加不了
   * 任何条件（稿子有「+ 字段条件」「+ 关系条件」两个入口）。 */
  var P_FIELDS = {
    user: { k: "user", tier: "人", ops: ["is", "isnot"], vc: "who" },
    gender: {
      k: "gender", tier: "人群", ops: ["is", "isnot"], vc: "enum",
      opts: [["1", "男"], ["-1", "女"], ["0", "其它"], ["u", "未知"]]
    },
    is_org: { k: "is_org", tier: "人群", ops: ["is", "isnot", "any"], vc: "bool" },
    is_vip: { k: "is_vip", tier: "人群", ops: ["is", "isnot", "any"], vc: "bool" },
    follower_count: { k: "follower_count", tier: "人群", ops: ["between"], vc: "num" },
    answer_count: { k: "answer_count", tier: "人群", ops: ["between"], vc: "num" },
    articles_count: { k: "articles_count", tier: "人群", ops: ["between"], vc: "num" },
    has_content: { k: "has_content", tier: "状态", ops: ["is", "isnot", "any"], vc: "bool" }
  };
  /* 条件行的字段下拉只给这六档：`user` / `has_content` 是点分面或点图才冒出来的
     （稿子 `PEOPLE_FIELD_KEYS` L1809）。 */
  var P_FIELD_KEYS = ["gender", "is_org", "is_vip", "follower_count", "answer_count",
    "articles_count"];
  var P_OP_LABEL = { is: "是", isnot: "不是", any: "任意", between: "在…之间" };
  var P_TIERS = [
    { key: "lt1000", label: "少于 1,000" },
    { key: "1000to5000", label: "1,000 – 5,000" },
    { key: "5000to10000", label: "5,000 – 10,000" },
    { key: "gte10000", label: "10,000 以上" }
  ];

  function pRowNew(field) {
    rowSeq += 1;
    var col = P_FIELDS[field] || P_FIELDS.is_org;
    return {
      id: "p" + rowSeq, t: "field", field: col.k, op: col.ops[0],
      v: col.vc === "enum" ? col.opts[0][0] : (col.vc === "who" ? "" : "1"),
      a: "", b: ""
    };
  }

  function pRelNew() {
    rowSeq += 1;
    var people = (((state.data || {}).people || {}).rows) || [];
    return {
      id: "p" + rowSeq, t: "rel", start: people.length ? (people[0].name || "") : "",
      startId: people.length ? people[0].src_id : null,
      hops: 2, dir: "out", expanded: false
    };
  }

  /** 一个条件行 vs 一个**人**（`people.rows` 里的一条）。
   *
   *  `skip` 是稿子 `pRowMatch(u, r, skip)` 的那一维（`org` / `gender` / `content` /
   *  `followers`）：给了就把落在那一维上的条件**跳过**，好让左栏那一组在"其余条件都
   *  生效"的集合上数（= `filtered(skip)`）。
   */
  function pRowMatch(person, r, skip) {
    var skipField = skip === "org" ? "is_org" : skip === "gender" ? "gender"
      : skip === "content" ? "has_content" : skip === "followers" ? "follower_count" : "";
    if (r.t === "rel") {
      if (skip === "rel") return true;
      if (!r.expanded) return true;           /* 稿子：没展开 = 这一条暂时不限制 */
      var graph = (state.data || {}).graph || {};
      var set = (state.relSets[r.id] || graph.author_ids || []).map(String);
      if (!set.length) return false;          /* 展开了但一个人都没有 = 筛不出东西 */
      return set.indexOf(String(person.src_id)) >= 0;
    }
    if (r.t !== "field") return true;
    if (skipField && r.field === skipField) return true;
    var col = P_FIELDS[r.field];
    if (!col) return true;
    if (col.vc === "who") {
      var name = String(person.name || "");
      return r.op === "isnot" ? name !== r.v : name === r.v;
    }
    var value = person[r.field];
    if (col.vc === "bool") {
      if (r.op === "any") return true;
      var have = r.field === "has_content"
        ? (Number(person.rows_in_zone || 0) > 0 ? "1" : "0")
        : (Number(value) === 1 ? "1" : "0");
      var want = r.v === "1" ? "1" : "0";
      return r.op === "isnot" ? have !== want : have === want;
    }
    if (col.vc === "enum") {
      var got = value === null || value === undefined ? "u" : String(value);
      return r.op === "isnot" ? got !== r.v : got === r.v;
    }
    /* num：**空值不参与**。`follower_count` 在这份库里大多为空（区内 250 人只有
       8 人有值），谓词语言也没有 null 判定，`>=` / `between` 撞到空行必退 1——
       所以区间只对**有值**的行成立，空的那一行不算"落在区间里"也不报错。 */
    if (value === null || value === undefined || value === "") return false;
    var n = Number(value);
    if (r.a !== "" && r.a !== null && r.a !== undefined && n < Number(r.a)) return false;
    if (r.b !== "" && r.b !== null && r.b !== undefined && n > Number(r.b)) return false;
    return true;
  }

  /** 人模式的命中集合（**只在载荷上过滤，不再发命令**：`people.rows` 已经是区级的全名单）。
   *  `skip` 见 `pRowMatch`。 */
  function peopleFiltered(skip) {
    var panel = (state.data || {}).people || {};
    var list = (panel.rows || []).slice();
    var facet = state.peopleFacet;
    return list.filter(function (row) {
      if (skip !== "org" && facet.org) {
        var wantOrg = facet.org === "1";
        if (Boolean(row.is_org) !== wantOrg) return false;
      }
      if (skip !== "gender" && facet.gender) {
        var gender = row.gender === null || row.gender === undefined ? "empty" : String(row.gender);
        if (gender !== facet.gender) return false;
      }
      if (skip !== "tier" && facet.tier) {
        var followers = row.follower_count;
        if (followers === null || followers === undefined) return false;
        var tier = followers < 1000 ? "lt1000" : followers < 5000 ? "1000to5000"
          : followers < 10000 ? "5000to10000" : "gte10000";
        if (tier !== facet.tier) return false;
      }
      if (skip !== "content" && facet.content) {
        var has = Number(row.rows_in_zone || 0) > 0;
        if ((facet.content === "has") !== has) return false;
      }
      for (var i = 0; i < state.pRows.length; i += 1) {
        if (!pRowMatch(row, state.pRows[i], skip)) return false;
      }
      return true;
    });
  }

  /** 一个下拉（人模式的条件行用）：`options` 是 `[[value, label], …]`。 */
  function pWrap(children) {
    var node = el("div", {});
    children.forEach(function (child) { node.append(child); });
    return node;
  }

  function pSelect(options, current, onChange, className) {
    var node = el("select", { class: "sel " + (className || "") });
    options.forEach(function (pair) {
      var option = el("option", { value: pair[0] }, pair[1]);
      if (String(pair[0]) === String(current)) option.setAttribute("selected", "");
      node.append(option);
    });
    node.addEventListener("change", function (event) { onChange(event.target.value); });
    return node;
  }

  function pNumInput(width, value, onChange) {
    var node = el("input", { class: "numin", style: "width:" + width + "px", type: "number" });
    node.value = value === null || value === undefined ? "" : String(value);
    node.addEventListener("change", function (event) { onChange(event.target.value); });
    return node;
  }

  /** 「这一列在这批人里有几个有值」——条件行旁边必须写出来。
   *  `follower_count` 在这份库里**大多为空**：区内 250 人只有 8 人有值。不写清，
   *  "在 1,000 – 5,000 之间"命中的 1 人会读成"只有 1 个人在这个区间"。 */
  function pPresent(key) {
    var present = (((state.data || {}).people || {}).present) || {};
    var total = (((state.data || {}).people || {}).total) || 0;
    if (present[key] === undefined || present[key] === null) return null;
    return { has: Number(present[key]), total: Number(total) };
  }

  function pRowNode(r) {
    var line = el("div", { class: "cnd prow" });
    if (r.t === "field") {
      var col = P_FIELDS[r.field] || P_FIELDS.is_org;
      line.append(pSelect(P_FIELD_KEYS.map(function (k) { return [k, k]; }), r.field,
        function (value) {
          var fresh = pRowNew(value);
          r.field = fresh.field; r.op = fresh.op; r.v = fresh.v; r.a = ""; r.b = "";
          paint();
        }, "fl"));
      line.append(pSelect(col.ops.map(function (o) { return [o, P_OP_LABEL[o] || o]; }), r.op,
        function (value) { r.op = value; paint(); }));
      if (col.vc === "enum") {
        line.append(pSelect(col.opts, r.v, function (value) { r.v = value; paint(); }));
      } else if (col.vc === "bool") {
        if (r.op === "any") {
          line.append(el("span", { class: "mini" }, "任意值都算"));
        } else {
          line.append(pSelect([["1", "是"], ["0", "否"]], r.v, function (value) {
            r.v = value; paint();
          }));
        }
      } else if (col.vc === "who") {
        var names = (((state.data || {}).people || {}).rows || []).map(function (person) {
          return [person.name || String(person.src_id), person.name || String(person.src_id)];
        });
        line.append(pSelect(names, r.v, function (value) { r.v = value; paint(); }));
      } else {
        line.append(pNumInput(64, r.a, function (value) { r.a = value; paint(); }));
        line.append(el("span", { class: "mini" }, "至"));
        line.append(pNumInput(64, r.b, function (value) { r.b = value; paint(); }));
      }
      var close = el("span", { class: "x", title: "去掉这一条条件" }, "✕");
      close.addEventListener("click", function () { pDel(r.id); });
      line.append(close);
      var stat = col.vc === "num" ? pPresent(r.field) : null;
      if (stat) {
        var box = el("div", { class: "cnd-sub" },
          stat.has ? ("这一列**只有 " + fmt(stat.has) + " 人有值**（其余 "
            + fmt(stat.total - stat.has) + " 人是空）：区间只对有值的人生效，"
            + "空值不算「落在区间里」，也不会让条件报错")
            : ("这一列在这个区的人里**一个值都没有**：这一条加不出结果（`mm-profile` 的 "
              + "`n_present = 0`），不是「筛完是 0 人」"));
        return pWrap([line, box]);
      }
      return line;
    }
    /* 关系行（人）：起点是**内联下拉**（稿子 `pRowHTML` 的 `select.sel`），不是浮层。 */
    line.append(el("span", { class: "mini" }, "这个人"));
    line.append(el("span", { class: "mini" }, "在"));
    var people = (((state.data || {}).people || {}).rows) || [];
    line.append(pSelect(people.map(function (person) {
      return [person.name || String(person.src_id), person.name || String(person.src_id)];
    }), r.start, function (value) {
      r.start = value;
      people.forEach(function (person) {
        if ((person.name || String(person.src_id)) === value) r.startId = person.src_id;
      });
      r.expanded = false;
      refresh();
    }));
    line.append(el("span", { class: "mini" }, "的"));
    line.append(pNumInput(46, r.hops, function (value) {
      r.hops = Math.max(1, Math.min(3, Number(value) || 2));
      r.expanded = false;
      refresh();
    }));
    line.append(el("span", { class: "mini" }, "跳内"));
    line.append(el("span", { class: "mini" }, "方向"));
    line.append(pSelect([["out", "他关注的"], ["in", "关注他的"], ["both", "双向"]], r.dir,
      function (value) { r.dir = value; r.expanded = false; refresh(); }));
    var x = el("span", { class: "x", title: "去掉这一条条件" }, "✕");
    x.addEventListener("click", function () { pDel(r.id); });
    line.append(x);
    var info = el("div", { class: "cnd-sub" });
    if (!r.expanded) {
      var more = el("span", { class: "addcond" }, "展开");
      more.addEventListener("click", function () { pExpand(r); });
      info.append(more);
      info.append(el("span", { class: "mini" }, "还没展开，这一条暂时不限制"));
    } else {
      var set = state.relSets[r.id] || [];
      var inZone = 0;
      people.forEach(function (person) {
        if (set.indexOf(String(person.src_id)) >= 0) inZone += 1;
      });
      info.append(el("span", {},
        "↳ " + fmt(r.hops || 2) + " 跳内 " + fmt(set.length) + " 人 · 区内 "
        + fmt(inZone) + " 人"));
    }
    return pWrap([line, info]);
  }

  function pDel(id) {
    state.pRows = state.pRows.filter(function (r) { return r.id !== id; });
    delete state.relSets[id];
    paint();
  }

  /** 关系条件的「展开」：真发一次 `mm-graph --seed … --hops … --direction …`。
   *  展开出来的 `author_ids` 就是 `mm-graph` 那一次的读数（`state.data.graph`），
   *  人名单按它过滤；`params()` 把这条行的 `--seed/--hops/--dir` 发上去。 */
  function pExpand(r) {
    if (!r.startId) return;
    r.expanded = true;
    refresh();
  }

  function peoplePanel() {
    var box = el("div", {});
    var panel = (state.data || {}).people || {};
    var cnds = el("div", { class: "cnds" });
    if (!state.pRows.length) {
      cnds.append(el("div", { class: "cnd-sub" }, "还没有条件，命中就是这个区的全部用户。"));
    }
    state.pRows.forEach(function (r) { cnds.append(pRowNode(r)); });
    var addrow = el("div", { class: "addrow" });
    var addField = el("span", { class: "addcond" }, "+ 字段条件");
    addField.addEventListener("click", function () {
      state.pRows.push(pRowNew("is_org"));
      paint();
    });
    var addRel = el("span", { class: "addcond" }, "+ 关系条件");
    addRel.addEventListener("click", function () {
      state.pRows.push(pRelNew());
      paint();
    });
    addrow.append(addField);
    addrow.append(addRel);
    cnds.append(addrow);
    cnds.append(el("div", { class: "cnd-sub" }, "用户没有时间列，按时间筛不了"));
    cnds.append(el("div", { class: "cnd-sub" }, "用户没有正文向量"));
    box.append(cnds);

    /* 算：不分组 / 按机构 / 按性别 / 按粉丝量级（+ 分组时的度量） */
    var compute = el("div", {
      class: "qrow", style: "margin-top:8px;padding-top:10px;border-top:1px solid #E8E2D6"
    });
    compute.append(el("span", { class: "qlab cn" }, "算"));
    var row = el("div", { style: "display:flex;gap:6px;align-items:center;flex-wrap:wrap" });
    [["none", "不分组"], ["org", "按 机构"], ["gender", "按 性别"], ["tier", "按 粉丝量级"]]
      .forEach(function (pair) {
        var on = (state.pGroup || "none") === pair[0];
        var node = el("div", { class: "opt" + (on ? " on" : "") }, pair[1]);
        node.addEventListener("click", function () {
          state.pGroup = pair[0];
          paint();
        });
        row.append(node);
      });
    if ((state.pGroup || "none") !== "none") {
      row.append(el("span", { class: "mini" }, "度量"));
      row.append(pSelect([["avgFollow", "平均粉丝"], ["count", "条数"]],
        state.pMeasure || "avgFollow", function (value) { state.pMeasure = value; paint(); }));
    }
    compute.append(row);
    box.append(compute);

    var foot = el("div", { class: "qfoot" });
    var count = el("span", { class: "count", id: "qcount" });
    var groups = pGroupsOf(peopleFiltered(null));
    count.innerHTML = countHTMLOf(peopleFiltered(null).length, groups ? groups.length : 0, false);
    foot.append(count);
    foot.append(el("span", { class: "mini" },
      "人模式的条件在**这份载荷的人名单上**过滤（区里每个人一条，不再发命令）"));
    box.append(foot);
    return box;
  }

  /** 人模式的分组（「算」那一档）：`avgFollow` 与 `count` 两个度量。 */
  function pGroupsOf(list) {
    var mode = state.pGroup || "none";
    if (mode === "none" || !list.length) return null;
    var order = [];
    var buckets = {};
    list.forEach(function (person) {
      var key;
      if (mode === "org") key = Number(person.is_org) === 1 ? "1" : "0";
      else if (mode === "gender") {
        key = person.gender === null || person.gender === undefined ? "u" : String(person.gender);
      } else {
        var followers = person.follower_count;
        key = followers === null || followers === undefined ? "missing"
          : followers < 1000 ? "lt1000" : followers < 5000 ? "1000to5000"
            : followers < 10000 ? "5000to10000" : "gte10000";
      }
      if (!buckets[key]) { buckets[key] = { key: key, rows: [] }; order.push(key); }
      buckets[key].rows.push(person);
    });
    var labels = {
      "1": mode === "org" ? "机构" : "男", "0": mode === "org" ? "个人" : "其它",
      "-1": "女", u: "性别未知",
      lt1000: "粉丝少于 1,000", "1000to5000": "粉丝 1,000 – 5,000",
      "5000to10000": "粉丝 5,000 – 10,000", gte10000: "粉丝 10,000 以上",
      missing: "粉丝数未知"
    };
    return order.map(function (key) {
      var rows = buckets[key].rows;
      var withFollowers = rows.filter(function (person) {
        return person.follower_count !== null && person.follower_count !== undefined;
      });
      var sum = withFollowers.reduce(function (acc, person) {
        return acc + Number(person.follower_count || 0);
      }, 0);
      return {
        key: key, label: labels[key] || key, rows: rows,
        measure: state.pMeasure === "count" ? String(rows.length)
          : (withFollowers.length ? fmt(Math.round(sum / withFollowers.length)) : "—"),
        measureNote: state.pMeasure === "count" ? "条数" : "平均粉丝（只对 "
          + fmt(withFollowers.length) + " 位有粉丝数的人平均）"
      };
    }).sort(function (left, right) { return right.rows.length - left.rows.length; });
  }


  /* ============================================================ 12 · 块：rail（左栏分面） */

  function rail() {
    return el("div", { class: "rail", id: "rail" }, null);
  }

  function railNode() {
    var data = state.data || {};
    var box = el("div", { class: "rail", id: "rail" });
    if (state.mode === "people") return railPeople(box);
    var facets = data.facets || {};
    var counts = facets.kind_counts || {};
    /* 这一条谓词算不了的那几类（它们缺谓词里用到的列：`user` 没有 `created_at` /
       `created_at` 的条件一跨类让 `mm-agg` 退 1）。计数画 `—`、title 写原因——
       **不画 0**：0 读起来是"这一类在这个筛选下没有"。 */
    var kindMissing = facets.kind_missing || [];

    box.append(el("div", { class: "rail-h" }, "这里有什么"));
    /* 稿子 `renderRail` 也是 `KIND_ORDER.map(...)`：**固定全集**，区里没有的那一类计数就是 0
       （0 是真读数，不是"没查"）。条形的分母取这批里的最大值。 */
    var kindMax = 1;
    KIND_ALL.forEach(function (kind) { kindMax = Math.max(kindMax, Number(counts[kind] || 0)); });
    KIND_ALL.forEach(function (kind) {
      var on = state.classes.indexOf(kind) >= 0;
      var unknown = kindMissing.indexOf(kind) >= 0;
      var count = unknown ? null : Number(counts[kind] || 0);
      /* **0 条的分面也是控件**（稿子 `#rail .facet` 全绑了 `cls` 动作）：这一维在这一屏
         是 0，点下去照样切类、照样发查询——0 是"这一类在这个筛选下没有"，不是"按钮坏了"。 */
      box.append(facet(kindMeta(kind).label, count,
        unknown ? 0 : count / kindMax, on, function () {
          toggleClass(kind);
        }, unknown
          ? ("类 " + kind + "：这条条件里有这一列没有的列，`mm-agg --where` 一跨类就退 1，"
            + "所以这一类的计数算不出来（不是 0）。点一下仍然可以切换这一类")
          : ("类 " + kind + "：这个筛选下这一类的条数；0 = 这一类在这个筛选下没有。"
            + "点一下 = 切换这一类（与「查哪些类」的 chip 同一个动作）")));
    });

    var years = facets.years || [];
    if (facets.note) {
      box.append(el("div", { class: "cnd-sub", style: "padding:6px 12px 0" }, facets.note));
    }
    if (years.length) {
      var yearMax = 1;
      years.forEach(function (item) { yearMax = Math.max(yearMax, Number(item.count || 0)); });
      box.append(el("div", { class: "rail-h sec" }, "年份"));
      years.forEach(function (item) {
        var on = state.yearPick && String(state.yearPick.year) === String(item.year);
        box.append(facet(item.year, item.count, Number(item.count || 0) / yearMax, Boolean(on),
          function () {
            /* 年份**单选**：再点同一个就取消（三个动作都要能回到原样）。 */
            state.yearPick = on ? null : item;
            refresh();
          },
          on ? "再点一下取消这一年" : "点一下只看这一年（落成 created_at 的半开区间）"));
      });
    }

    var authors = facets.authors || [];
    /* 这一类的**作者数**（不是行数）：前 10 位 + 「其它 N 位」。 */
    var authorTotal = authors.length + Number(facets.authors_rest || 0);
    if (authors.length) {
      box.append(el("div", { class: "rail-h sec" }, "作者"));
      /* 口径：**这一段是"当前这一类"的作者**，页头那个「N 位作者」是区级
         （区里全部内容行的作者去重）。两个数本来就不该相等，所以要写出来。 */
      box.append(el("div", { class: "cnd-sub", style: "padding:4px 12px 2px" },
        "这一类的作者 " + fmt(authorTotal) + " 位（前 " + fmt(authors.length)
        + " + 其它 " + fmt(facets.authors_rest || 0) + "）：页头那个「位作者」是区级，"
        + "两个数不是一个集合"));
      authors.forEach(function (item) {
        var id = String(item.author_id);
        var on = state.authorPicks.indexOf(id) >= 0;
        var label = text(item.name) || ("（库里没有这条用户）" + id.slice(0, 8));
        box.append(facet(label, item.count, 1, on, function () {
          if (on) state.authorPicks = state.authorPicks.filter(function (each) { return each !== id; });
          else state.authorPicks.push(id);
          refresh();
        }, on ? "再点一下取消这一位" : "点一下只看这一位（author_id in […]）"));
      });
      var rest = Number(facets.authors_rest || 0);
      if (rest > 0) box.append(el("div", { class: "more" }, "其它 " + rest + " 位"));
    }
    return box;
  }

  function facet(label, count, ratio, on, onClick, title) {
    var node = el("div", {
      class: "facet" + (on ? " on" : ""), title: title || ""
    });
    var head = el("div", { class: "fh" });
    head.append(el("span", {}, label));
    head.append(el("i", {}, fmt(count)));
    node.append(head);
    var bar = el("div", { class: "fb" });
    bar.append(el("i", { style: "width:" + Math.round(Math.max(0, Math.min(1, ratio || 0)) * 100) + "%" }));
    node.append(bar);
    node.addEventListener("click", onClick);
    return node;
  }

  function railPeople(box) {
    var panel = (state.data || {}).people || {};
    box.append(el("div", { class: "rail-h" }, "区里的人"));
    box.children[box.children.length - 1].append(el("i", {}, fmt(
      panel.total_zone === undefined || panel.total_zone === null ? panel.total : panel.total_zone)));

    /* 左栏这四组计数与内容模式的三组同一个规矩：**`filtered(skip)`** —— 应用除自己
       这一维以外的所有条件（含上面的条件行、含别的分面），在剩下的集合上数。
       以前这里是载荷里的区级四组数字（加条件一个都不动）。 */
    function block(title, options, key) {
      box.append(el("div", { class: "rail-h sec" }, title));
      var counts = options.map(function (option) {
        return peopleFiltered(key).filter(function (person) {
          if (key === "org") return (String(Number(person.is_org) === 1 ? "1" : "0")) === option.value;
          if (key === "gender") {
            var got = person.gender === null || person.gender === undefined ? "unknown"
              : String(person.gender);
            return got === option.value;
          }
          if (key === "content") {
            return (Number(person.rows_in_zone || 0) > 0 ? "has" : "none") === option.value;
          }
          var followers = person.follower_count;
          if (followers === null || followers === undefined) return option.value === "missing";
          return (followers < 1000 ? "lt1000" : followers < 5000 ? "1000to5000"
            : followers < 10000 ? "5000to10000" : "gte10000") === option.value;
        }).length;
      });
      var max = 1;
      counts.forEach(function (n) { max = Math.max(max, n); });
      options.forEach(function (option, index) {
        var on = state.peopleFacet[key] === option.value;
        box.append(facet(option.label, counts[index], counts[index] / max, on,
          function () {
            state.peopleFacet[key] = on ? null : option.value;
            paint();
          }, option.title || ""));
      });
    }

    block("机构", [
      { value: "1", label: "机构" },
      { value: "0", label: "个人" }
    ], "org");
    block("性别", [
      { value: "1", label: "男" },
      { value: "-1", label: "女" },
      { value: "0", label: "其它" },
      { value: "unknown", label: "未知" }
    ], "gender");
    block("粉丝量级", P_TIERS.map(function (tier) {
      return { value: tier.key, label: tier.label };
    }), "tier");
    block("是否有内容", [
      { value: "has", label: "有内容" },
      { value: "none", label: "没有内容" }
    ], "content");
    return box;
  }

  /* ============================================================ 13 · 块：res（结果） */

  function resNode() {
    var box = el("div", { class: "res", id: "res" });
    var data = state.data || {};
    /* 未就绪 = 骨架，不是"空结果"：`.empty` 那句「这个条件下什么都没有」是个断言，
       在读数回来之前说它就是错的。 */
    if (!state.ready) {
      var skeleton = el("div", { class: "skeleton", id: "res-skeleton" });
      /* 骨架里**明确写出"在读数"**：一片空白会被读成"这个区没有东西"，
         而真相只是"还没回来"。这几个字也是渲染冒烟测试唯一能看到的文本。 */
      skeleton.append(el("div", { class: "mini", style: "padding:4px 0 8px" },
        "读数中…（这一屏的结果要等几条只读命令跑完）"));
      for (var line = 0; line < 6; line += 1) {
        skeleton.append(el("div", { class: "sk-row" }, null));
      }
      box.append(skeleton);
      return box;
    }
    if (state.error && !state.data) {
      box.append(el("p", { class: "cnd-warn" }, "读数失败：" + state.error));
      return box;
    }
    if (state.error) {
      /* 上一份载荷还在：**照常画它**，只在上面挂一句"这一次没取到"——
         把页面清空比留着旧数更坏（旧数至少是某次真命令的读数，而空白什么都不是）。 */
      box.append(el("p", { class: "cnd-warn" },
        "这一次没取到（" + state.error + "）：下面是上一次成功的读数"));
    }
    if (state.busy > 0) {
      /* **慢查询的唯一可见反馈**（用户原话：「点击语义查询要有反应，要有查询的样子」）。
         语义条件首次要载模型，本机实测 **11.9 s**（`probe_sem_timeline`），而结果区按上面
         那条注释**故意保留旧数据**——两件事叠起来就是"点下去十几秒屏幕上什么都没变"。
         这一行只描述"在跑、大概多久"，不遮旧数据、不进骨架态、不改任何判定。 */
      var slowSem = semRow() && String(semRow().seed || "").trim();
      var busyText = slowSem
        ? "查询中…语义条件首次要先载模型（约 10–15 秒），之后每次都很快" : "查询中…";
      box.append(el("div", { class: "mini", id: "res-busy", "data-base": busyText,
                             style: "padding:4px 0 8px" }, busyText));
    }
    if (state.mode === "people") return peopleResults(box);
    if (state.view === "field") return distributionView(box);
    if (state.view === "graph") return graphView(box);
    if (state.view === "timeline") return timelineView(box);
    if (state.compute === "group" || state.compute === "month") return groupedResults(box);
    if (state.compute === "cluster") return clusterResults(box);
    return detailResults(box);
  }

  /** `.sorts`：稿子 `detailHeadHTML` 的三个 `.sk`（点击 = `data-act="sort"`）。
   *
   *  * 同键再点 → 方向翻转（稿子 `runAction` 的 `case 'sort'`：`desc` ↔ `asc`）；
   *  * 换键 → 新键 + `desc`；
   *  * 三档落成命令：`created_at` / `voteup_count` 走 `mm-relational --order`，
   *    `加入`（`at_seq`）是**成员表上的序**，服务端拿到结果后按成员重排。
   */
  var SORT_KEYS = [
    { key: "created_at", label: "created_at", column: "created_at" },
    { key: "voteup", label: "赞同", column: "voteup_count" },
    { key: "added", label: "加入", column: "at_seq" }
  ];

  function sortEntryOf(key) {
    for (var i = 0; i < SORT_KEYS.length; i++) {
      if (SORT_KEYS[i].key === key) return SORT_KEYS[i];
    }
    return null;
  }

  /** 这一档排序在当前这一类上做得了吗？
   *
   *  `加入` 走成员表的 `at_seq`（服务端拿到行之后重排），任何类都能用；
   *  另外两档是**行上的列**，`user` 没有 `created_at`/`voteup_count`——
   *  发过去 `mm-relational --order created_at` 会退 3。用 `mm-profile` 的共享列判。 */
  function sortAvailable(entry) {
    if (!entry) return false;
    if (entry.key === "added") return true;
    var shared = (((state.data || {}).columns || {}).shared) || [];
    if (!shared.length) return true;
    return shared.indexOf(entry.column) >= 0;
  }

  function sortsNode() {
    var box = el("span", { class: "sorts" }, "排序");
    SORT_KEYS.forEach(function (entry) {
      var on = state.sort.key === entry.key;
      var usable = sortAvailable(entry);
      var arrow = on ? (state.sort.dir === "desc" ? " ▾" : " ▴") : "";
      var node = el("b", {
        class: "sk" + (on ? " on" : "") + (usable ? "" : " off"),
        title: !usable
          ? ("这一类没有 `" + entry.column + "` 这一列（`mm-profile` 的共享列里没有它）："
            + "`--order=" + entry.column + "` 会让命令退 3，所以这一档在这一类上不发送")
          : (entry.key === "added"
            ? "按**加入区的先后**排（成员表的 `at_seq`；行上没有这一列，所以服务端拿到结果后重排）"
            : "按 `" + entry.column + "` 排（`mm-relational --order=" +
              (state.sort.dir === "desc" && on ? "-" : "") + entry.column + "`）")
      }, entry.label + arrow);
      node.addEventListener("click", function () {
        if (!usable) {
          band("「" + entry.label + "」在这一类上排不了：`" + entry.column
            + "` 不在这一类的列里（命令会退 3）。切回有这一列的那一类再排。", true);
          paint();
          return;
        }
        if (state.sort.key === entry.key) {
          state.sort = { key: entry.key, dir: state.sort.dir === "desc" ? "asc" : "desc" };
        } else {
          state.sort = { key: entry.key, dir: "desc" };
        }
        /* **回执**：点完「加入」整页会重排（不是那一行跳走——是每一行都换了位置），
           所以要说清"按什么排的、为什么看起来和刚才不一样"。否则读者只会觉得"我点的那行跑了"。 */
        if (entry.key === "added") {
          band("已按加入序重排（成员表的 at_seq，后加入的在前）：区里这一批多是同一轮加的，"
            + "所以它们之间只按主键稳定排；created_at / 赞同 两档是按行上的列排的",
            false);
        } else {
          band("已按 " + entry.column + " 重排（mm-relational --order="
            + (state.sort.dir === "desc" ? "-" : "") + entry.column + "）", false);
        }
        refresh();
      });
      box.append(node);
    });
    return box;
  }

  /* ---- XIO：结果头右端的「导出 ▾」（稿子 `XIO.btn` / `openDlg`）----
   *
   *  **这一层只读**：`mm-export` 是写命令（`--out` 落文件 / `--into` 落制品）。
   *  所以菜单与确认浮层的**结构、文案、位置都照稿子**，只有真正落盘的那一下
   *  （「开始导出」）灰着并在 `title` 里写明原因；「复制命令」是真的（剪贴板）。
   */
  function xioBtn(spec) {
    var wrap = el("span", { class: "xio" });
    var button = el("button", { type: "button", class: "xio-btn" }, "导出 ▾");
    button.addEventListener("click", function (event) {
      event.stopPropagation();
      state.xio = state.xio && state.xio.trigger === button ? null
        : { stage: "menu", trigger: button, spec: spec };
      paint();
    });
    wrap.append(button);
    return wrap;
  }

  function xioMenuNode() {
    var xio = state.xio;
    var spec = (xio && xio.spec) || {};
    var mask = el("div", { class: "xio-mask", id: "xio-mask" });
    mask.addEventListener("click", function () { state.xio = null; paint(); });
    /* **按按钮锚定**（稿子：菜单就贴在「导出 ▾」下方）。以前这里靠 CSS 定在页面左上角，
       于是浮层盖住页头——菜单内容一个字都不差，位置是错的。坐标用 `getBoundingClientRect()`
       现取：菜单和按钮是同一次绘制的，`state.xio.trigger` 可能已经被替换掉，所以兜底
       再查一次页面上的 `.xio-btn`。 */
    var anchor = xio && xio.trigger && xio.trigger.isConnected
      ? xio.trigger : document.querySelector("#res .xio-btn, .xio-btn");
    var style = "";
    if (anchor && anchor.getBoundingClientRect) {
      var rect = anchor.getBoundingClientRect();
      var width = 260;
      var left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
      style = "left:" + Math.round(left) + "px;top:" + Math.round(rect.bottom + 4) + "px";
    }
    var menu = el("div", { class: "xio-menu", id: "xio-menu", style: style });
    [["pack", "三件套（数据 + 变量字典 + 出处）"],
      ["data", "仅数据（CSV / JSONL）"],
      ["cmd", "复制命令"]].forEach(function (pair) {
      var item = el("button", { type: "button" }, pair[1]);
      item.addEventListener("click", function () {
        state.xio = { stage: "dialog", kind: pair[0], spec: spec };
        paint();
      });
      menu.append(item);
    });
    return [mask, menu];
  }

  function xioDialogNode() {
    var xio = state.xio;
    var spec = xio.spec || {};
    var isCmd = xio.kind === "cmd";
    var wrap = el("div", { class: "xio-mask dim", id: "xio-mask" });
    wrap.addEventListener("click", function () { state.xio = null; paint(); });
    var dialog = el("div", { class: "xio-dlg", id: "xio-dlg" });
    dialog.append(el("h4", {}, "导出确认"));
    dialog.append(el("div", { class: "xio-sub" }, isCmd ? "复制命令" : (xio.kind === "pack"
      ? "三件套（数据 + 变量字典 + 出处）" : "仅数据（CSV / JSONL）")));
    var kv = el("div", { class: "xio-kv" });
    var line1 = el("div", {});
    line1.append(el("i", {}, "会导出"));
    line1.append(el("span", {}, isCmd
      ? "一行能复现这次导出的命令，直接进剪贴板"
      : (text(spec.what) || "结果") + "，" + (xio.kind === "pack"
        ? "数据 + 变量字典 + 出处，三个文件" : "只有数据，CSV 或 JSONL 二选一")));
    kv.append(line1);
    var line2 = el("div", {});
    line2.append(el("i", {}, "多少条"));
    line2.append(el("b", {}, text(spec.n) || "—"));
    kv.append(line2);
    dialog.append(kv);
    if (isCmd && spec.cmd) dialog.append(el("pre", {}, String(spec.cmd)));
    var pin = el("div", { class: "xio-pin" }, "钉在提交 ");
    pin.append(el("b", {}, text(state.data && state.data.observed
      && state.data.observed.head) || "#" + fmt(state.data && state.data.head)));
    pin.append(document.createTextNode("　·　导出件凭这个提交能复现同一份"));
    dialog.append(pin);
    var foot = el("div", { class: "xio-foot" });
    foot.append(el("span", { class: "xio-hint" },
      "这一屏只给命令 · 真导出在总库屏与抽屉（会落文件）"));
    var cancel = el("button", { type: "button", class: "xio-b" }, "取消");
    cancel.addEventListener("click", function () { state.xio = null; paint(); });
    foot.append(cancel);
    if (isCmd) {
      var copy = el("button", { type: "button", class: "xio-b go" }, "复制命令");
      copy.addEventListener("click", function () {
        copyPlain(String(spec.cmd || ""), function () {
          state.band = { text: "命令已复制：" + String(spec.cmd || ""), error: false };
          state.xio = null;
          paint();
        });
      });
      foot.append(copy);
    } else {
      foot.append(el("button", {
        type: "button", class: "xio-b go", disabled: true,
        title: cleanReason((disabledEntry("export_selection") || {}).reason) || "导出是写命令"
      }, "开始导出"));
    }
    dialog.append(foot);
    wrap.append(dialog);
    return wrap;
  }

  function rhead(className, cells) {    var head = el("div", { class: "rhead " + className });
    cells.forEach(function (cell) {
      head.append(typeof cell === "string" ? el("span", {}, cell) : cell);
    });
    return head;
  }

  function detailResults(box) {
    var data = state.data || {};
    var rows = data.rows || {};
    var table = rows.table || { columns: [], rows: [] };
    box.append(rhead("det", ["", "标题 · 作者 · 时间 · 规模", sortsNode(),
      xioBtn({
        what: "表视图 · " + (text((data.identity || {}).name) || "这个区"),
        n: fmt((table.rows || []).length) + " 条",
        cmd: (rows.command || "") + " --format csv"
      })]));
    if (rows.error) {
      box.append(el("p", { class: "cnd-warn" }, "查询失败（命令原文）：" + rows.error));
      return box;
    }
    var list = table.rows || [];
    if (!list.length) {
      box.append(emptyState());
      return box;
    }
    list.forEach(function (row) { box.append(detailRow(row)); });
    var foot = el("div", { class: "rfoot" });
    foot.append(el("span", {}, "匹配 " + fmt(rows.matched) + " 条 · 本页 " + fmt(rows.returned)
      + " 条（`readings.matched` / `readings.returned`）"));
    /* 稿子的表是"整批过滤"的（前端全量），这一屏是命令面 —— 一次只取 `--limit` 条。
       所以"还有更多"这件事必须给一个出口：再看 50 条（上限 200），到顶就写清为什么。 */
    var limit = Number(state.limit || PAGE_LIMIT);
    var matched = Number(rows.matched || 0);
    if (matched > limit) {
      if (limit < 200) {
        var more = el("span", { class: "addcond", style: "margin-left:12px",
          title: "把 `--limit` 从 " + limit + " 提到 " + Math.min(200, limit + 50)
            + "（上限 200，命令面一次最多这么多）" }, "再看 50 条 ▸");
        more.addEventListener("click", function () {
          state.limit = Math.min(200, Number(state.limit || PAGE_LIMIT) + 50);
          refresh();
        });
        foot.append(more);
      } else {
        foot.append(el("span", { class: "mini", style: "margin-left:12px" },
          "到上限了：`--limit` 最多 200，剩下的 " + fmt(matched - 200)
          + " 条请用条件收窄（这一屏不是全量导出）"));
      }
    }
    box.append(foot);
    return box;
  }

  function detailRow(row) {
    var node = el("div", {
      class: "row" + (isSelected(row) ? " sel" : ""),
      title: "点一下开抽屉；左边的方框是选中（批量移出用）"
    });
    var cb = el("span", { class: "cb", title: "选中这一行" });
    cb.addEventListener("click", function (event) {
      /* **`.cb` 上的点击不开抽屉**（选中 ≠ 打开）。 */
      if (event && event.stopPropagation) event.stopPropagation();
      toggleSel(row);
    });
    node.append(cb);
    var content = el("div", { class: "content" });
    var line1 = el("div", { class: "t1" });
    line1.append(el("span", { class: "kind " + kindMeta(row.kind).cls }, kindMeta(row.kind).label));
    line1.append(el("span", { class: "ttl" }, titleOfRow(row)));
    content.append(line1);
    var line2 = el("div", { class: "t2" });
    var isPerson = String(row.kind) === "user";
    /* `user` 行没有 `author_id`（它自己就是人）：第二行的第一格改成 `@url_token`，
       否则这一栏对用户行永远写「—」，读者看不出点开的是谁。 */
    var hasAuthor = row.author_id !== null && row.author_id !== undefined;
    line2.append(el("span", { title: isPerson ? "url_token" : "author_id" },
      isPerson ? ("@" + (text(row.url_token) || "—"))
        : (hasAuthor ? authorLabel(row.author_id) : "（这一行没有作者列）")));
    if (!isPerson) {
      line2.append(el("span", { class: "sep" }, "·"));
      line2.append(el("span", { title: "created_at" }, dateOf(row.created_at)));
    }
    if (row.voteup_count !== undefined && row.voteup_count !== null) {
      line2.append(el("span", { class: "sep" }, "·"));
      line2.append(el("span", {}, "赞 " + fmt(row.voteup_count)));
    }
    if (row.comment_count !== undefined && row.comment_count !== null) {
      line2.append(el("span", { class: "sep" }, "·"));
      line2.append(el("span", {}, "评 " + fmt(row.comment_count)));
    }
    if (row.score !== undefined && row.score !== null) {
      line2.append(el("span", { class: "sep" }, "·"));
      line2.append(el("span", {}, "得分 " + fixed(row.score, 3)));
    }
    content.append(line2);
    node.append(content);
    var out = el("span", { class: "rowout",
      title: "从区里移出这一条（`mm-ws-remove`）；要两次确认" }, "移出");
    /* **`.rowout` 在 `.t2` 里面**（稿子 `detailRowHTML` 就是这么写的）：
       它是 `.t2` 的最后一个 flex 子项、hover 才 `display:inline`。放到 `.row` 上会
       掉进 `.row` 两列栅格的第 2 行第 1 格 —— 屏幕上就是"移/出"竖着堆在标题下面。 */
    line2.append(out);
    armToConfirm(out, "移出", "再点一次确认", function () {
      addEntries([], state.wsId);
      postAction({
        action: "remove", ws_id: state.wsId, confirm: true,
        entries: [String(row.kind) + " " + String(row.src_id)]
      }).then(function (result) {
        band(result.code === 0 ? "已移出 1 条（`mm-ws-remove`）"
          : "移出失败：" + (result.stderr || result.stdout || ""), result.code !== 0);
        if (result.code === 0) {
          /* 行内「移出」不在 `_scratch/ui/design/operations.md` 区那张表里（漏了一行），
             但它与批量/抽屉里那两颗是**同一条** `mm-ws-remove`、同样可撤销 ⇒ B 级。 */
          toastOf("已移出 1 条（mm-ws-remove）");
          refresh();
        }
      });
    });
    node.addEventListener("click", function () { openDrawer(row); });
    return node;
  }

  /** 一行的"标题"：**回答挂在哪个问题下**才是它的标题（知乎的读法；稿子的 `.ttl` 也是这个位置）。
   *  正文第一行（`title`）只在拿不到问题时兜底——真实数据里很多回答的第一行是「感谢。」。
   *  问题的标题来自 `questions.rows[].title`（`mm-relational --kind question` 的读数）。 */
  function titleOfRow(row) {
    var questions = (((state.data || {}).questions || {}).rows) || [];
    var key = row.question_id;
    if (key !== null && key !== undefined) {
      for (var i = 0; i < questions.length; i++) {
        if (String(questions[i].src_id) === String(key) && text(questions[i].title)) {
          return text(questions[i].title);
        }
      }
    }
    var body = text(row.title);
    return body || "（这一行没有正文）";
  }

  /** `author_id` → 真名。**先查 `people.rows`（区里的人，全量）**，再退到 `facets.authors`（前 10）。 */
  /** 从这一屏跳到别的屏时**带上区号**：`?ws=<ws_id>`。
   *
   *  人页的「全部投影进来」「移出这个区」要知道是哪个区（`rd-full` 报的缺口：
   *  那边需要 `?ws=`，但**没有入口会带**）。入口在这里：抽屉的「去完整页」、
   *  人表里点一行——两处都从区屏出发，所以由区屏把 `ws` 拼在地址上。
   *  `app.js` 的 `route()` 会把 `#/person/x?ws=y` 拆成 `path` + `params`，屏幕的
   *  `load(path, params)` 拿得到 `params.ws`；对方不读也不影响这一屏。
   */
  function wsQuery() {
    return "?ws=" + encodeURIComponent(String(state.wsId || ""));
  }

  function authorLabel(authorId) {
    var peopleRows = (((state.data || {}).people || {}).rows) || [];
    for (var i = 0; i < peopleRows.length; i++) {
      if (String(peopleRows[i].src_id) === String(authorId) && text(peopleRows[i].name)) {
        return text(peopleRows[i].name);
      }
    }
    var authors = ((state.data || {}).facets || {}).authors || [];
    for (var j = 0; j < authors.length; j++) {
      if (String(authors[j].author_id) === String(authorId)) {
        return text(authors[j].name) || ("（库里没有这条用户）" + String(authorId).slice(0, 8));
      }
    }
    /* 没有作者（`question` 没有 `author_id` 这一列）：写「—」，**不写 "undefine"**。
       以前 `String(undefined).slice(0,8)` 会把这个词打到页面上。 */
    if (authorId === null || authorId === undefined || authorId === "") return "—";
    return String(authorId).slice(0, 8);
  }

  /** 点开一行。**版本数与"所在哪些区"不在内容行上**——它们是 `mm-status` 的读数，
   *  所以抽屉打开时补**一条**读命令（`/api/workspace?row=<kind>/<src_id>`）；
   *  首屏不为 50 行各跑一次。读数回来之前那两格写"（取数中）"，**不写 0 / —**。 */
  function openDrawer(row) {
    state.drawer = { row: row, zone: false, status: null, busy: true, error: null };
    var request = "/api/workspace?ws_id=" + encodeURIComponent(state.wsId)
      + "&row=" + encodeURIComponent(String(row.kind) + "/" + String(row.src_id));
    paint();
    fetch(request, { headers: { "Accept": "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (payload) {
        if (!state.drawer) return;
        state.drawer.status = payload.status || null;
        state.drawer.error = payload.error || null;
        state.drawer.busy = false;
        paint();
      })
      .catch(function (error) {
        if (!state.drawer) return;
        state.drawer.busy = false;
        state.drawer.error = String(error && error.message ? error.message : error);
        paint();
      });
  }

  function groupedResults(box) {
    var data = state.data || {};
    var groups = data.groups || { rows: [] };
    var label = state.compute === "month" ? "月份" : GROUP_LABEL[state.groupBy];
    var measureLabel = state.compute === "cluster" ? "条"
      : (state.measure === "count" ? "条数"
        : (state.measure === "median" ? "中位赞" : "平均赞"));
    box.append(rhead("grp", ["", label, "条", measureLabel, "时间跨度", "机",
      xioBtn({
        what: "组表视图 · " + (text((data.identity || {}).name) || "这个区"),
        n: fmt((groups.rows || []).length) + " 组",
        cmd: (groups.command || "") + " --format csv"
      })]));
    if (groups.error) {
      box.append(el("p", { class: "cnd-warn" }, "分组失败（mm-agg 原文）：" + groups.error));
      return box;
    }
    var list = groups.rows || [];
    if (!list.length) { box.append(emptyState()); return box; }
    var max = 1;
    list.forEach(function (group) { max = Math.max(max, Number(group.count || 0)); });
    list.slice(0, 40).forEach(function (group) {
      var node = el("div", { class: "grow", title: "点一下：只看这一组（把它落成一条条件）" });
      node.append(el("span", { class: "cb" }));
      var name = el("div", {});
      var gname = el("div", { class: "gname" }, groupLabelText(group));
      /* `.inst` 只在"作者分组 + 这一位是机构"时出现（稿子 groupRowHTML 同一条判断）。 */
      if (state.groupBy === "author" && isOrgAuthor(group.key)) {
        gname.append(el("span", { class: "inst" }, "机构"));
      }
      name.append(gname);
      var bar = el("div", { class: "bar" });
      bar.append(el("i", { style: "width:" + Math.max(3,
        Math.round(Number(group.count || 0) / max * 100)) + "%" }));
      name.append(bar);
      node.append(name);
      node.append(el("div", { class: "num" }, fmt(group.count)));
      node.append(el("div", { class: "num big" },
        group.value === null || group.value === undefined ? "—"
          : (state.measure === "count" ? fmt(group.value) : fixed(group.value, 1))));
      /* 时间跨度：`mm-agg --json` 的组里**没有** min/max（只有计数、度量、占比），
         所以这一格写"命令不给"而不是画一个假区间。 */
      node.append(el("div", { class: "span", title: "`mm-agg` 的组只给 count / per_measure / "
        + "share，没有组内 min(created_at)；要跨度得对每一组再跑一条 mm-agg" }, "—"));
      node.append(el("div", { class: "num" },
        state.groupBy === "author" && isOrgAuthor(group.key) ? "✓" : ""));
      node.append(el("span", { class: "drill" }, "只看这 " + fmt(group.count) + " 条"));
      node.addEventListener("click", function () { drillIntoGroup(group); });
      box.append(node);
    });
    var foot = el("div", { class: "rfoot" });
    foot.append(el("span", {}, "共 " + fmt(list.length) + " 组 · 组计数之和 "
      + fmt(groups.rows_total) + " 条 = 当前筛选的命中数（**不是整个区**）"));
    box.append(foot);
    return box;
  }

  /** 这一位作者是不是机构（`people.rows[].is_org === 1`）。 */
  function isOrgAuthor(authorId) {
    var list = (((state.data || {}).people || {}).rows) || [];
    for (var i = 0; i < list.length; i += 1) {
      if (String(list[i].src_id) === String(authorId)) return Number(list[i].is_org) === 1;
    }
    return false;
  }

  /** 稿子的 `.drill`「只看这 N 条」：把一组落成**一条真条件**（不是再跑一条查询）。 */
  function drillIntoGroup(group) {
    var key = group.key;
    if (key === null || key === undefined) return;
    if (state.compute === "month") {
      var year = String(key).slice(0, 4);
      var month = Number(String(key).slice(5, 7));
      var from = yearStart(year) + (month - 1) * 31 * 86400;
      state.extra.push("(created_at >= " + from + " and created_at < " + (from + 31 * 86400) + ")");
    } else if (state.groupBy === "author") {
      if (state.authorPicks.indexOf(String(key)) < 0) state.authorPicks.push(String(key));
    } else if (state.groupBy === "year") {
      var window = null;
      (((state.data || {}).facets || {}).years || []).forEach(function (item) {
        if (String(item.year) === String(key)) window = item;
      });
      if (window) state.yearPick = window;
      else {
        state.extra.push("(created_at >= " + yearStart(key) + " and created_at < "
          + yearStart(Number(key) + 1) + ")");
      }
    } else if (state.groupBy === "kind") {
      state.classes = [String(key)];
    }
    refresh();
  }

  function groupLabelText(group) {
    var key = group.key;
    if (key === null || key === undefined) return "（没有这一列）";
    if (state.compute === "month") return String(key);
    if (state.groupBy === "author") {
      var authors = ((state.data || {}).facets || {}).authors || [];
      for (var i = 0; i < authors.length; i++) {
        if (String(authors[i].author_id) === String(key)) {
          return text(authors[i].name) || ("（库里没有这条用户）" + String(key).slice(0, 8));
        }
      }
      return String(key).slice(0, 12) + "…";
    }
    if (state.groupBy === "kind") return kindMeta(key).label + "（" + key + "）";
    return String(key);
  }

  function clusterResults(box) {
    var clusters = (state.data || {}).clusters || {};
    box.append(el("div", { class: "vizhead" }, "分布 · 语义簇"));
    var computed = clusters.event_count !== undefined && clusters.event_count !== null;
    var note = el("span", { class: "note2" }, computed
      ? ("`mm-events --similarity " + fixed(clusters.similarity, 2) + "`：区里 "
        + fmt(clusters.candidate_count) + " 条候选 → " + fmt(clusters.event_count) + " 团")
      : "还没算：`mm-events` 还没跑（切到「分布」或点「应用」）");
    box.append(el("div", { class: "legend" }, null));
    box.children[box.children.length - 1].append(note);
    if (clusters.error) {
      box.append(el("p", { class: "cnd-warn" }, "聚类失败（mm-events 原文）：" + clusters.error));
      return box;
    }
    var list = (clusters.events || []).slice(0, 24);
    /* **还没算 ≠ 没有簇**：不算的时候给"还没算"，不落空态那句"这个条件下什么都没有"。 */
    if (!list.length && !computed) return box;
    if (!list.length) { box.append(emptyState()); return box; }
    var max = 1;
    list.forEach(function (event) { max = Math.max(max, Number(event.size || 0)); });
    list.forEach(function (event, index) {
      var node = el("div", { class: "grow", title: "点一下：只看这一团（src_id in […]）" });
      node.append(el("span", { class: "cb" }));
      var name = el("div", {});
      var gname = el("div", { class: "gname" }, "簇 " + (index + 1) + "「" + text(event.event_id) + "」");
      gname.append(el("span", { class: "inst" }, "mm-events"));
      name.append(gname);
      var bar = el("div", { class: "bar" });
      bar.append(el("i", { style: "width:" + Math.round(Number(event.size || 0) / max * 100) + "%" }));
      name.append(bar);
      node.append(name);
      node.append(el("div", { class: "num" }, fmt(event.size)));
      node.append(el("div", { class: "num big" }, fmt(event.size)));
      node.append(el("div", { class: "span" }, dateOf(event.first) + " → " + dateOf(event.last)));
      node.append(el("div", { class: "num" }, ""));
      node.addEventListener("click", function () {
        state.clusterPick = {
          label: "簇 " + (index + 1), src_ids: event.src_ids || [],
          from: dateOf(event.first), to: dateOf(event.last)
        };
        refresh();
      });
      box.append(node);
    });
    var foot = el("div", { class: "rfoot" });
    /* **不加手写断言**：这几句全是从载荷算出来的。以前这里写着"0.82 时几乎一条一团"，
       而这份库的最大一团有 343 条 —— 那句是上一版的眼睛记下的，不是读数。 */
    foot.append(el("span", {}, "`" + text(clusters.method || "cosine 连边 + 连通分量")
      + "`：区里 " + fmt(clusters.candidate_count) + " 条候选 → **共 "
      + fmt(clusters.event_count) + " 团（全部，不是这张表）· 其中 "
      + fmt(clusters.single || 0) + " 团只有 1 条 · 最大一团 " + fmt(clusters.largest || 0)
      + " 条 · 下面只画最大的 " + fmt(list.length) + " 团（载荷给的就这么多个）。"
      + "单链传播会把两团并成一团，所以团数不随阈值单调"));
    box.append(foot);
    return box;
  }

  /* ---- 分布视图 = **聚类地图**（稿子 `clusterHTML` / `clusterModel`）----
   *
   *  稿子把簇画在 `960×300` 的 `viewBox` 里：每团一个 `.clg`（`.cl-face` 轮廓 +
   *  `.cl-dot` 成员点 + `.cl-lab` 标签框三行），未归类的点画成 `.cl-loose`，
   *  点开一团浮出 `.clpop`（只看这一团 / 命名并确认 / 标记为不是一团 / ✕）。
   *
   *  ## 坐标不是编的
   *
   *  `mm-vector --project 2` 把这一批向量 PCA 到二维，坐标是合成列 `px` / `py`
   *  （`views._projection_of` 读回来的 `projection.points[]`）。簇 id 来自**同一次**
   *  `mm-events --similarity` 的连通分量（`clusters.owner`），两处读同一份读数。
   *  位置仍然"只用来铺开、不承载含义"（`.clnote` 那句话照稿子写着）。
   */
  var CL_COLORS = ["#2C5D4F", "#6B5A2E", "#4A4A6B", "#7A5230", "#3F5560", "#7C3F4E"];
  var CL_W = 960, CL_H = 300;

  function clNum(value, digits) {
    var scale = Math.pow(10, digits || 1);
    return String(Math.round(Number(value) * scale) / scale);
  }

  /** 闭合轮廓：椭圆上取 9 个**确定**抖动的点，再用二次曲线连成团状（稿子 `clBlob`）。 */
  function clBlobPath(cx, cy, rx, ry, seed) {
    var jitter = [0.07, -0.09, 0.05, -0.06, 0.1, -0.08, 0.04, -0.1, 0.06];
    var points = [];
    var i;
    for (i = 0; i < 9; i += 1) {
      var angle = (i / 9) * Math.PI * 2;
      var factor = 1 + jitter[((i + seed) % 9 + 9) % 9];
      points.push([cx + Math.cos(angle) * rx * factor, cy + Math.sin(angle) * ry * factor]);
    }
    var path = "M" + clNum(points[0][0]) + " " + clNum(points[0][1]);
    for (i = 0; i < 9; i += 1) {
      var head = points[i];
      var tail = points[(i + 1) % 9];
      var midX = (head[0] + tail[0]) / 2;
      var midY = (head[1] + tail[1]) / 2;
      path += " Q" + clNum(head[0]) + " " + clNum(head[1]) + " "
        + clNum(midX) + " " + clNum(midY);
    }
    return path + " Z";
  }

  function clShorten(value, limit) {
    var body = String(value === null || value === undefined ? "" : value);
    return body.length > limit ? body.slice(0, limit) + "…" : body;
  }

  function distributionView(box) {
    var data = state.data || {};
    var projection = data.projection || null;
    var clusters = data.clusters || {};
    var points = (projection || {}).points || [];
    /* 筛选命中集：分布页以前对筛选**完全无感**（实测「赞>100」命中 176 条，图上仍 676 点、
       一个点都不变），因为 `mm-vector` 没有 `--where`。现在服务端单独查一次命中 id，
       这里据此**淡显未命中的点**——坐标不动（换筛选时点不会跳），只是把非目标压到背景。

       **「有筛选但命中集是空的」与「没有筛选」必须分开**（T-01）：
       · 没有筛选 ⇒ `filter` 是 null ⇒ 所有点都算命中（不淡显任何东西）；
       · 有筛选、但一条都没命中 ⇒ 命中集是空表，**所有点都不算命中** ⇒ 全淡显。
       旧版把两者都当成"全部命中"，于是"筛出来 0 条"会被画成"筛出来全部"——一个静默反着的答案。 */
    var hasFilter = Boolean((projection || {}).filter);
    var hitIds = (projection || {}).matched_ids || [];
    var filterError = (projection || {}).filter_error || null;
    var matchedTotal = (projection || {}).matched_total;
    var matchedTruncated = (projection || {}).matched_truncated === true;
    var matchedLimit = (projection || {}).matched_limit;
    var hitSet = null;
    if (hasFilter && !filterError) {
      hitSet = {};
      hitIds.forEach(function (id) { hitSet[String(id)] = true; });
    }
    var hitCount = 0;
    points.forEach(function (point) {
      point._hit = hitSet ? Boolean(hitSet[String(point.src_id)]) : true;
      if (point._hit) hitCount += 1;
    });
    /* 这一行是**判据**：三种状态要能从文字上分辨出来 —— 没有筛选 / 筛选生效 / 筛选没生效。
       旧版把"没生效"渲染成空串，于是它和"没有筛选"长得一模一样。 */
    function filterNote() {
      if (!hasFilter) return "";
      if (filterError) {
        return " · **筛选没有生效**：" + String(filterError).replace(/\s+/g, " ").slice(0, 120)
          + "（这张图是全量，坐标仍是全区投影）";
      }
      var head = " · **筛选命中 " + (matchedTruncated ? "至少 " : "") + fmt(hitCount)
        + " / " + fmt(points.length) + " 点**";
      if (matchedTruncated) {
        return head + "（命中清单只取了前 " + fmt(matchedLimit) + " 条，库里共 "
          + fmt(matchedTotal) + " 条命中；未命中的点淡显，坐标仍是全区投影）";
      }
      if (hitCount === 0) {
        return head + "（这次筛选一条都没命中：所有点淡显，坐标仍是全区投影）";
      }
      return head + "（未命中的点淡显，坐标仍是全区投影）";
    }
    /* 簇摘要**按点自己重算**（`projection.groups`，后端用同一次 `mm-events` 的
       `events[].members` 按 `src_id` 对上）：簇身份是 `event_id`，不是数组下标。 */
    var info = {};
    var order = [];
    var groups = (projection || {}).groups || [];
    groups.forEach(function (group) {
      info[group.cid] = group;
      order.push(group.cid);
    });

    /* 三类分开数：**说的必须和画的一致**。
       轮廓只画 ≥3 条的团（调研 A 段：2 条簇画圈等于把噪声当结构），
       所以头部不能还写「团块 29 团」——那会让人以为图上有 29 个圈，实际只有 16 个。 */
    var singles = groups.filter(function (group) { return group.n === 1; }).length;
    var pairs = groups.filter(function (group) { return group.n === 2; }).length;
    var blobs = groups.filter(function (group) { return group.n > 2; }).length;
    var loose = points.filter(function (point) { return !point.cid; }).length;

    var vizhead = el("div", { class: "vizhead" });
    vizhead.append(el("span", {}, "分布"));
    vizhead.append(el("span", { class: "note2" }, projection
      ? ("按 " + fixed(Number(projection.similarity || clusters.similarity || 0.70), 2)
        + " 聚类 · " + fmt(points.length) + " 个点（`mm-vector --all` 全量投影）· 共 "
        + fmt(groups.length) + " 团 · 其中 " + fmt(singles) + " 团只有 1 条 · "
        + fmt(pairs) + " 团 2 条（只画点）· " + fmt(blobs) + " 团有轮廓"
        + (loose ? " · 没进簇 " + fmt(loose) + " 点" : ""))
      : "簇图要 `mm-vector --all --project 2` 的真实坐标"));
    /* 标签实际画了多少、被挤掉多少：**画完才知**，所以先留一个占位 span。
       调研 C 段的结论是「放不下就降级」，那就必须把「降级了几个」说出来，
       否则用户会以为只有这几团。 */
    var labNote = el("span", { class: "note2" });
    vizhead.append(labNote);
    var right = el("span", { class: "vh-r" });
    var recluster = el("span", { class: "addcond", title: "换一个相似度阈值重新分团（下一条 `mm-events --similarity`）" },
      "重新分团");
    recluster.addEventListener("click", function () {
      /* 五档阈值轮换：**真的重发** `mm-events --similarity` 与 `mm-vector --all --project 2`。 */
      var ladder = [0.70, 0.68, 0.74, 0.66, 0.72];
      state.clSeed = (state.clSeed + 1) % ladder.length;
      state.similarity = ladder[state.clSeed];
      state.clSel = null;
      state.clPoint = null;
      band("已按相似度 " + fixed(state.similarity, 2) + " 重新分团（`mm-events --similarity`）",
        false);
      /* B 级：只是换一个相似度阈值重发（不写盘），一句"已重分团"就够；
         具体阈值留在 `.band`，因为它加命令名已经 30+ 字（docs/21 §3.1）。 */
      toastOf("已按新阈值重新分团");
      refresh();
    });
    right.append(recluster);
    right.append(xioBtn({
      what: "分布 · 这一屏的 " + fmt(groups.length) + " 个簇",
      n: fmt(points.length) + " 个点",
      cmd: (projection || {}).command || ""
    }));
    vizhead.append(right);
    box.append(vizhead);

    if (!projection) {
      box.append(el("p", { class: "cnd-warn" },
        "这一屏还没取到投影（`mm-vector --all --project 2`）。切到「分布」会请求它。"));
      return box;
    }
    if (projection.error) {
      box.append(el("p", { class: "cnd-warn" }, "投影失败（命令原文）：" + projection.error));
      return box;
    }
    if (!points.length) { box.append(emptyState()); return box; }

    /* px / py → viewBox 坐标。坐标**全部来自命令**（PCA 合成列），不在这里编。y 轴翻过来。 */
    var lo = { x: Infinity, y: Infinity }, hi = { x: -Infinity, y: -Infinity };
    points.forEach(function (point) {
      lo.x = Math.min(lo.x, point.px); hi.x = Math.max(hi.x, point.px);
      lo.y = Math.min(lo.y, point.py); hi.y = Math.max(hi.y, point.py);
    });
    var spanX = (hi.x - lo.x) || 1;
    var spanY = (hi.y - lo.y) || 1;
    var padX = 76, padY = 62;
    function placeX(value) { return padX + ((value - lo.x) / spanX) * (CL_W - padX * 2); }
    function placeY(value) { return padY + ((hi.y - value) / spanY) * (CL_H - padY * 2); }

    var wrap = el("div", { class: "clwrap" });
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "viz");
    svg.setAttribute("viewBox", "0 0 " + CL_W + " " + CL_H);
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");

    /* 每个点的屏幕坐标先算一遍：团块半径、凸包、浮层落点都读它（不重复算）。 */
    points.forEach(function (point) {
      point._x = placeX(point.px);
      point._y = placeY(point.py);
    });

    var byCluster = {};
    var loosePoints = [];
    points.forEach(function (point) {
      if (!point.cid) { loosePoints.push(point); return; }
      if (!byCluster[point.cid]) byCluster[point.cid] = [];
      byCluster[point.cid].push(point);
    });

    /* ---- ① 团块 + 成员点 + 标签卡（≥2 条才画轮廓；1 条只画一个点）---- */
    var selected = null;
    var labelled = order.slice(0, 10);

    /* ---- 标签避让（调研 C 段）：8 个候选位 + 贪心；放不下就降级 ----
       宽度**按字估**而不是 `getBBox()`：676 个点时 `getBBox` 要先把节点挂到 DOM 再回填坐标，
       会多一次重排；估宽的误差只在标签边缘几个像素，肉眼看不出来。
       降级链：两行卡（编号+条数 / 代表正文） → 一行卡（只有编号+条数） → 编号气球 →
       **都不行就计入「未标出」**（并在头部说出来，绝不静默丢）。 */
    var placedLabels = [];
    var labelledCount = 0;
    var squeezedCount = 0;

    function clTextWidth(value, size) {
      var total = 0;
      String(value || "").split("").forEach(function (ch) {
        total += /[\u4e00-\u9fff\uff00-\uffef]/.test(ch) ? size : size * 0.56;
      });
      return total;
    }

    function clOverlap(rect) {
      for (var i = 0; i < placedLabels.length; i += 1) {
        var other = placedLabels[i];
        if (!(rect.x + rect.w < other.x || other.x + other.w < rect.x
              || rect.y + rect.h < other.y || other.y + other.h < rect.y)) return true;
      }
      return false;
    }

    function clPlace(cx, cy, rx, ry, w, h) {
      var spots = [
        [cx - w / 2, cy - ry - 12 - h],
        [cx - w / 2, cy + ry + 12],
        [cx + rx + 10, cy - h / 2],
        [cx - rx - 10 - w, cy - h / 2],
        [cx - w / 2, cy - ry - 20 - h * 2],
        [cx - w / 2, cy + ry + 20 + h],
        [cx + rx + 10, cy - ry - 12 - h],
        [cx - rx - 10 - w, cy - ry - 12 - h]
      ];
      for (var i = 0; i < spots.length; i += 1) {
        var rect = {
          x: Math.max(4, Math.min(CL_W - w - 4, spots[i][0])),
          y: Math.max(4, Math.min(CL_H - h - 4, spots[i][1])),
          w: w, h: h
        };
        if (!clOverlap(rect)) { placedLabels.push(rect); return rect; }
      }
      return null;
    }

    order.forEach(function (cid, seat) {
      var members = byCluster[cid] || [];
      var meta = info[cid] || {};
      var color = CL_COLORS[seat % CL_COLORS.length];
      /* 调研结论（`2026-11-18-cluster-scatter-research.md` A 段）：**描边等于把噪声当结构**。
         2 条簇在图上与单点没有区别，画个圈只会让人以为那是一「团」。所以轮廓只给 ≥3 条的团；
         <3 的成员点在下面 `②` 那段统一只画点（`.cl-loose`）——**不隐藏，只是不算团**。 */
      if (members.length < 3) return;
      var xs = members.map(function (point) { return point._x; });
      var ys = members.map(function (point) { return point._y; });
      var cx = (Math.min.apply(null, xs) + Math.max.apply(null, xs)) / 2;
      var cy = (Math.min.apply(null, ys) + Math.max.apply(null, ys)) / 2;
      /* 轮廓半径：**面积跟条数走，且封顶**（调研 B 段）。
         原来直接取包围盒的一半 ⇒ PCA 把点云拉成 25:1 的狭长带时，这条团块就横贯全屏。
         现在上限 = 24 + √n × 11（横）/ 16 + √n × 8（纵），且不超过包围盒所需。
         封顶只影响**轮廓画多大**，不移动任何点——「位置只用来铺开」这条口径不变。 */
      var spanHalfX = (Math.max.apply(null, xs) - Math.min.apply(null, xs)) / 2;
      var spanHalfY = (Math.max.apply(null, ys) - Math.min.apply(null, ys)) / 2;
      var root = Math.sqrt(members.length);
      var rx = Math.max(22, Math.min(spanHalfX + 16, 24 + root * 11));
      var ry = Math.max(16, Math.min(spanHalfY + 12, 16 + root * 8));
      var isSel = state.clSel === cid;
      if (isSel) selected = { cid: cid, meta: meta, members: members, cx: cx, cy: cy,
        rx: rx, ry: ry, color: color };

      var group = document.createElementNS("http://www.w3.org/2000/svg", "g");
      group.setAttribute("class", "clg");
      if (state.clSel && !isSel) group.setAttribute("opacity", "0.22");
      group.setAttribute("data-cid", cid);
      var face = document.createElementNS("http://www.w3.org/2000/svg", "path");
      face.setAttribute("class", "cl-face" + (isSel ? " conf" : ""));
      face.setAttribute("d", clBlobPath(cx, cy, rx, ry, seat));
      face.setAttribute("fill", color);
      face.setAttribute("stroke", color);
      group.append(face);
      members.forEach(function (point) {
        var dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        dot.setAttribute("class", "cl-dot");
        dot.setAttribute("cx", clNum(point._x));
        dot.setAttribute("cy", clNum(point._y));
        dot.setAttribute("r", point._hit ? "3.2" : "2.0");
        if (!point._hit) dot.setAttribute("opacity", "0.14");
        dot.setAttribute("fill", color);
        dot.setAttribute("data-id", String(point.src_id));
        dot.addEventListener("click", function (event) {
          event.stopPropagation();
          state.clPoint = state.clPoint === String(point.src_id) ? null : String(point.src_id);
          state.clSel = null;
          paint();
        });
        group.append(dot);
      });

      /* 标签卡：默认**两行**（编号+条数 / 代表正文），`<title>` 里始终三行；
         放不下 → 一行 → 编号气球 → 计入「未标出」并在头部说出来。 */
      if (labelled.indexOf(cid) >= 0 || isSel) {
        var head = "簇 " + (meta.num || 0) + " · " + fmt(members.length) + " 条";
        /* 代表正文按**能塞进框**的长度截：框宽上限 240，11px 汉字 ≈ 11px/字 ⇒ 18 字够。
           以前截 22 字而框只有 196 宽，于是文字压在虚线框外面（实测过）。 */
        var lead = clShorten(meta.lead || "（这一团没有正文）", 18);
        var span = (meta.first ? dateOf(meta.first) : "—") + " → "
          + (meta.last ? dateOf(meta.last) : "—");
        var tooltip = head + "\n" + (meta.lead || "（这一团没有正文）") + "\n" + span;

        var twoW = Math.max(110, Math.min(240,
          14 + Math.max(clTextWidth(head, 11), clTextWidth(lead, 11))));
        var spot = clPlace(cx, cy, rx, ry, twoW, 34);
        var oneLine = false, balloon = false;
        if (!spot) {
          oneLine = true;
          spot = clPlace(cx, cy, rx, ry, Math.max(74, 14 + clTextWidth(head, 11)), 20);
        }
        if (!spot) {
          balloon = true;
          spot = clPlace(cx, cy, rx, ry, 26, 18);
        }
        if (!spot) {
          squeezedCount += 1;
        } else {
          labelledCount += 1;
          var labelBox = document.createElementNS("http://www.w3.org/2000/svg", "g");
          labelBox.setAttribute("class", "cl-lab");
          labelBox.setAttribute("style", "cursor:pointer");
          var tip = document.createElementNS("http://www.w3.org/2000/svg", "title");
          tip.textContent = tooltip;
          labelBox.append(tip);
          if (balloon) {
            var balloonCircle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
            balloonCircle.setAttribute("cx", clNum(spot.x + 13));
            balloonCircle.setAttribute("cy", clNum(spot.y + 9));
            balloonCircle.setAttribute("r", "9");
            balloonCircle.setAttribute("fill", "#FCFBF8");
            balloonCircle.setAttribute("stroke", color);
            balloonCircle.setAttribute("stroke-opacity", "0.7");
            labelBox.append(balloonCircle);
            var balloonText = document.createElementNS("http://www.w3.org/2000/svg", "text");
            balloonText.setAttribute("class", "cllab1");
            balloonText.setAttribute("x", clNum(spot.x + 13));
            balloonText.setAttribute("y", clNum(spot.y + 12.5));
            balloonText.setAttribute("text-anchor", "middle");
            balloonText.setAttribute("fill", "#8E3B2C");
            balloonText.textContent = String(meta.num || 0);
            labelBox.append(balloonText);
          } else {
            var boxRect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
            boxRect.setAttribute("x", clNum(spot.x)); boxRect.setAttribute("y", clNum(spot.y));
            boxRect.setAttribute("width", String(spot.w));
            boxRect.setAttribute("height", String(spot.h));
            boxRect.setAttribute("fill", "#FCFBF8");
            boxRect.setAttribute("stroke", color);
            boxRect.setAttribute("stroke-opacity", "0.6");
            boxRect.setAttribute("stroke-dasharray", "4 3");
            labelBox.append(boxRect);
            var headText = document.createElementNS("http://www.w3.org/2000/svg", "text");
            headText.setAttribute("class", "cllab1");
            headText.setAttribute("x", clNum(spot.x + 7));
            headText.setAttribute("y", clNum(spot.y + 13));
            headText.setAttribute("fill", "#8E3B2C");
            headText.textContent = head;
            labelBox.append(headText);
            if (!oneLine) {
              var leadText = document.createElementNS("http://www.w3.org/2000/svg", "text");
              leadText.setAttribute("class", "cllab2");
              leadText.setAttribute("x", clNum(spot.x + 7));
              leadText.setAttribute("y", clNum(spot.y + 27));
              leadText.setAttribute("fill", "#6E6A62");
              leadText.textContent = lead;
              labelBox.append(leadText);
            }
          }
          labelBox.addEventListener("click", function (event) {
            event.stopPropagation();
            state.clSel = state.clSel === cid ? null : cid;
            state.clPoint = null;
            paint();
          });
          group.append(labelBox);
        }
      }
      svg.append(group);
    });

    labNote.textContent = " · 标出 " + fmt(labelledCount) + " 团"
      + (squeezedCount ? " · " + fmt(squeezedCount) + " 团挤不下（见下方簇列表）" : "")
      + filterNote();

    /* ---- ② 单点团与 2 条团 + 没进簇的点：只画点，不画轮廓（稿子 `.cl-loose`）---- */
    points.forEach(function (point) {
      var members = point.cid ? (byCluster[point.cid] || []) : null;
      if (members && members.length > 2) return;
      var dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      dot.setAttribute("class", "cl-loose");
      dot.setAttribute("cx", clNum(point._x));
      dot.setAttribute("cy", clNum(point._y));
      dot.setAttribute("r", point._hit ? "3.1" : "2.0");
      if (!point._hit) dot.setAttribute("opacity", "0.14");
      dot.setAttribute("data-id", String(point.src_id));
      dot.setAttribute("style", "cursor:pointer");
      dot.addEventListener("click", function (event) {
        event.stopPropagation();
        state.clPoint = state.clPoint === String(point.src_id) ? null : String(point.src_id);
        state.clSel = null;
        paint();
      });
      svg.append(dot);
    });

    var note = document.createElementNS("http://www.w3.org/2000/svg", "text");
    note.setAttribute("class", "clnote");
    note.setAttribute("x", "14");
    note.setAttribute("y", String(CL_H - 10));
    note.textContent = "位置只用来铺开，不承载含义";
    svg.append(note);
    wrap.append(svg);

    /* ---- ③ 浮层：点一团 = 只看簇；点一个点 = 这一条的预览 ---- */
    var picked = null;
    if (state.clPoint) {
      points.forEach(function (point) {
        if (String(point.src_id) === String(state.clPoint)) picked = point;
      });
      if (!picked) state.clPoint = null;
    }
    if (picked) {
      var pickedMeta = picked.cid ? (info[picked.cid] || {}) : null;
      var px = Math.max(6, Math.min(70, picked._x / CL_W * 100));
      var py = Math.max(4, Math.min(78, (picked._y + 10) / CL_H * 100));
      var pop = el("div", { class: "clpop", style: "left:" + px.toFixed(2) + "%;top:"
        + py.toFixed(2) + "%" });
      pop.append(el("b", {}, "answer " + String(picked.src_id)));
      pop.append(el("span", { class: "mini" },
        (picked.at ? dateOf(picked.at) : "无时间")
        + (pickedMeta ? (" · 簇 " + (pickedMeta.num || 0)) : " · 未进簇")));
      pop.append(el("span", { class: "mini", title: "正文前 60 字（`mm-relational` 的 excerpt / body_text）" },
        (projection.texts || {})[String(picked.src_id)]
          || "（这一条的正文没取到）"));
      var closePoint = el("span", { class: "x", title: "收起这一条的预览" }, "✕");
      closePoint.addEventListener("click", function (event) {
        event.stopPropagation();
        state.clPoint = null;
        paint();
      });
      pop.append(closePoint);
      wrap.append(pop);
    }

    if (selected && !state.clPoint) {
      var metaSel = selected.meta || {};
      var popX = Math.max(6, Math.min(64, (selected.cx - 40) / CL_W * 100));
      var popY = Math.max(2, (selected.cy + selected.ry + 6) / CL_H * 100);
      var clusterPop = el("div", { class: "clpop", style: "left:" + popX.toFixed(2) + "%;top:"
        + popY.toFixed(2) + "%" });
      clusterPop.append(el("b", {}, "簇 " + (metaSel.num || 0) + " · " + selected.members.length + " 条"));
      var only = el("button", { class: "clbtn", type: "button" }, "只看这一团");
      only.addEventListener("click", function () {
        /* 落成一条真条件：`src_id in [...]`（`state.clusterPick`，见 `params()` 的
           `clusterPick` 分支——它不是页面内存里筛一遍）。 */
        state.clusterPick = {
          label: "簇 " + (metaSel.num || 0),
          src_ids: selected.members.map(function (point) { return String(point.src_id); }),
          from: metaSel.first ? dateOf(metaSel.first) : "—",
          to: metaSel.last ? dateOf(metaSel.last) : "—"
        };
        state.clSel = null;
        refresh();
      });
      clusterPop.append(only);
      clusterPop.append(el("button", {
        class: "clbtn", type: "button", disabled: true,
        title: "「命名并确认」是事件层的写操作（`mm-event` 签字），这一层只读"
      }, "命名并确认"));
      clusterPop.append(el("button", {
        class: "clbtn warn", type: "button", disabled: true,
        title: "「标记为不是一团」也是事件层的写操作（`mm-event` 否掉），这一层只读"
      }, "标记为不是一团"));
      var closeCluster = el("span", { class: "x", title: "收起这一团的浮起标签" }, "✕");
      closeCluster.addEventListener("click", function (event) {
        event.stopPropagation();
        state.clSel = null;
        paint();
      });
      clusterPop.append(closeCluster);
      wrap.append(clusterPop);
    }
    box.append(wrap);

    var foot = el("div", { class: "rfoot" });
    foot.append(el("span", {}, "坐标：`" + text((projection || {}).command) + "`（"
      + fmt(points.length) + " 个点，全部真实坐标）；簇：同一次 `mm-events --similarity "
      + fixed(Number((projection || {}).similarity || clusters.similarity || 0.70), 2)
      + "` 的 `events[].members`，按 `src_id` 对上（" + fmt(groups.length) + " 团，"
      + fmt(pairs + blobs) + " 团 ≥2 条，其中 " + fmt(blobs) + " 团 ≥3 条画了轮廓）。"
      + "点一个点看这一条的预览，点标签卡只留这一团。"
      + "位置只用来铺开，不承载含义。"
      + ((projection || {}).texts_error ? " 正文没取到（命令原文）：" + projection.texts_error : "")));
    box.append(foot);
    return box;
  }

  /* ---- 关系视图 = **作者之间的关注网**（稿子 `graphHTML`）
   *
   *  稿子的连线是按下标凑的（`(e1*31 + e2*17) % 37 < 3`），它自己的说明也写着
   *  「连线 = 假的关注关系」。这一屏给**真边**：`views._network_among_of` 用
   *  `mm-graph --among <制品>`（诱导子图：只返回**两端都在**这份键集里的边）拿到
   *  作者与作者之间的 `follow` 边。以前这里是 `--seed 一个人 --hops 1`，那是**星形**
   *  （实测 84 条边全是 `[中心, 某人]`），画出来是辐条、不是网。
   *
   *  外观照稿子：半径 `5 + sqrt(n) * 2.2`、线色 `#DCD5C6`、点节点 = 按作者筛。
   */
  var GW = 720, GH = 420;

  function graphLayout(nodes, edges) {
    var index = {};
    nodes.forEach(function (node, seat) {
      index[node.src_id] = seat;
      /* 初始位置在圆上：**确定**（不给随机种子，两次画出来同一张图） */
      var angle = (seat / Math.max(1, nodes.length)) * Math.PI * 2;
      node._x = GW / 2 + Math.cos(angle) * 150;
      node._y = GH / 2 + Math.sin(angle) * 150;
    });
    var iterations = 220;
    for (var step = 0; step < iterations; step += 1) {
      var i, j;
      /* 斥力 */
      for (i = 0; i < nodes.length; i += 1) {
        for (j = i + 1; j < nodes.length; j += 1) {
          var dx = nodes[j]._x - nodes[i]._x;
          var dy = nodes[j]._y - nodes[i]._y;
          var dist = Math.sqrt(dx * dx + dy * dy) || 0.01;
          if (dist > 260) continue;
          var push = 2400 / (dist * dist);
          nodes[i]._x -= (dx / dist) * push;
          nodes[i]._y -= (dy / dist) * push;
          nodes[j]._x += (dx / dist) * push;
          nodes[j]._y += (dy / dist) * push;
        }
      }
      /* 边上的弹簧（真边才拉） */
      edges.forEach(function (edge) {
        var a = nodes[index[edge[0]]], b = nodes[index[edge[1]]];
        if (!a || !b) return;
        var dx = b._x - a._x, dy = b._y - a._y;
        var dist = Math.sqrt(dx * dx + dy * dy) || 0.01;
        var pull = (dist - 96) / dist * 0.06;
        a._x += dx * pull; a._y += dy * pull;
        b._x -= dx * pull; b._y -= dy * pull;
      });
      /* 向心 + 不出画布 */
      nodes.forEach(function (node) {
        node._x += (GW / 2 - node._x) * 0.004;
        node._y += (GH / 2 - node._y) * 0.004;
        node._x = Math.max(36, Math.min(GW - 36, node._x));
        node._y = Math.max(28, Math.min(GH - 28, node._y));
      });
    }
    return index;
  }

  function graphView(box) {
    var data = state.data || {};
    var network = data.network || null;

    var vizhead = el("div", { class: "vizhead" });
    vizhead.append(el("span", {}, "关系"));
    vizhead.append(el("span", { class: "note2" }, network
      ? ("节点 = 当前结果里条数最多的作者（最多 " + fmt(network.top || 30) + " 位）· 大小 = 条数 · "
        + "连线 = 真实关注关系（`mm-graph --among` 的诱导子图，两端都在下面这批人里）· "
        + "点节点按作者筛")
      : "这张图要 `mm-graph --among` 的诱导子图"));
    var vhRight = el("span", { class: "vh-r" });
    vhRight.append(xioBtn({
      what: "关系 · 这一屏的子图",
      n: fmt(((network || {}).nodes || []).length) + " 个节点",
      cmd: (network || {}).command || ""
    }));
    vizhead.append(vhRight);
    box.append(vizhead);

    if (!network) {
      box.append(el("p", { class: "cnd-warn" },
        "这一屏还没取到关系图（`mm-graph --among`）。切到「关系」会请求它。"));
      return box;
    }
    if (network.error) {
      box.append(el("p", { class: "cnd-warn" }, "关系图失败（命令原文）：" + network.error));
      return box;
    }
    var nodes = network.nodes || [];
    var edges = network.edges || [];
    if (!nodes.length) {
      box.append(el("div", { class: "legend" }, null));
      box.children[box.children.length - 1].append(el("span", { class: "note2" },
        (network.note || "当前结果里没有作者") + "（`mm-agg --by author_id` 0 组）"));
      box.append(emptyState());
      return box;
    }

    graphLayout(nodes, edges);
    var max = 1;
    nodes.forEach(function (node) { max = Math.max(max, Number(node.count || 0)); });

    var wrap = el("div", { class: "vizbody" });
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "viz");
    svg.setAttribute("viewBox", "0 0 " + GW + " " + GH);
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");

    var byId = {};
    nodes.forEach(function (node) { byId[node.src_id] = node; });

    /* 先画线（真边），再画点，标签最后（不然线会压在字上） */
    edges.forEach(function (edge) {
      var a = byId[edge[0]], b = byId[edge[1]];
      if (!a || !b) return;
      var line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", a._x.toFixed(1)); line.setAttribute("y1", a._y.toFixed(1));
      line.setAttribute("x2", b._x.toFixed(1)); line.setAttribute("y2", b._y.toFixed(1));
      line.setAttribute("stroke", "#DCD5C6");
      line.setAttribute("stroke-width", "1");
      var tip = document.createElementNS("http://www.w3.org/2000/svg", "title");
      tip.textContent = (a.name || a.url_token) + " 关注 " + (b.name || b.url_token)
        + "（`mm-graph --relation follow`）";
      line.append(tip);
      svg.append(line);
    });

    nodes.forEach(function (node) {
      var name = text(node.name) || text(node.url_token) || String(node.src_id).slice(0, 8);
      var picked = state.authorPicks.indexOf(String(node.src_id)) >= 0;
      var radius = 5 + Math.sqrt(Number(node.count || 0)) * 2.2 * (0.6 + 0.4 * Number(node.count || 0) / max);
      var dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      dot.setAttribute("class", "dot");
      dot.setAttribute("cx", node._x.toFixed(1));
      dot.setAttribute("cy", node._y.toFixed(1));
      dot.setAttribute("r", radius.toFixed(1));
      dot.setAttribute("fill", picked ? "#8E3B2C" : "#2C5D4F");
      dot.setAttribute("style", "cursor:pointer");
      var title = document.createElementNS("http://www.w3.org/2000/svg", "title");
      title.textContent = name + " · 区内 " + fmt(node.count) + " 条"
        + (node.url_token ? "（" + node.url_token + "）" : "");
      dot.append(title);
      svg.append(dot);

      var label = document.createElementNS("http://www.w3.org/2000/svg", "text");
      label.setAttribute("class", "axis");
      label.setAttribute("x", (node._x + radius + 4).toFixed(1));
      label.setAttribute("y", (node._y + 3).toFixed(1));
      label.setAttribute("style", "cursor:pointer" + (picked ? ";font-weight:600" : ""));
      label.textContent = name;
      svg.append(label);

      /* 稿子 `node`：点一个作者 = **在左栏作者分面里选他**（落成 `author_id in […]`
         谓词，不是页面内存里筛一遍）。再点一次取消。 */
      [dot, label].forEach(function (mark) {
        mark.addEventListener("click", function () {
          var authorId = String(node.src_id);
          var at = state.authorPicks.indexOf(authorId);
          if (at >= 0) state.authorPicks.splice(at, 1);
          else state.authorPicks.push(authorId);
          band((at >= 0 ? "已取消作者：" : "已选作者：") + name + "（作者分面）", false);
          refresh();
        });
      });
    });
    wrap.append(svg);
    box.append(wrap);

    var foot = el("div", { class: "rfoot" });
    var stat = "节点 " + fmt(nodes.length) + " 位 / " + fmt(edges.length) + " 条边"
      + (edges.length ? "" : "（这 " + fmt(nodes.length) + " 位之间没有直接的关注边——`--among` 0 行是合法结果，不是画不出来）")
      + "；边来自 `" + text(network.command) + "`"
      + "（" + fmt(network.seconds) + " s）"
      + (network.artifact
        ? "，边表逐人现取（盘上已有这份键集的制品 `" + text(network.artifact)
          + "`，本屏只读、不改它）"
        : "，边表逐人现取（本屏不落任何制品）")
      + "。边的两端都在" + "这 " + fmt(nodes.length) + " 位里（诱导子图的定义），"
      + "所以这不是「星形」的辐条图。";
    foot.append(el("span", {}, stat));
    box.append(foot);
    return box;
  }

  /** 稿子 `timelineHTML`（L3499-3559）：**每类一行柱子**，行右端是这一类的合计。
   *
   *  实测稿子（点「时间」）：`vizhead` 是「时间 / 按 类型 分行 · 不分组时按类型分行 ·
   *  细条 = 该月密度 · 点一条加时间条件」，`svg` 里有 5 行 `<text class="axis2">`
   *  （回答 / 文章 / 想法 / 问题 / 评论），**`#res` 里 0 个导出按钮**（`xioInRes: 0`）。
   *  我们以前是一条合并月桶 + 一个视图级「导出 ▾」：行数不对、按钮是多的。
   *
   *  数据面：每类一条 `mm-agg --kind K --by @month`（见 `views.workspace` 的 `months`），
   *  所以"一行"就是"一条命令"。`user` 没有 `created_at`，给它画行就是编一条曲线。
   */
  function timelineView(box) {
    var data = state.data || {};
    var months = data.months || null;
    var vizhead = el("div", { class: "vizhead" });
    vizhead.append(el("span", {}, "时间"));
    vizhead.append(el("span", { class: "note2" },
      "按 类型 分行 · 不分组时按类型分行 · 细条 = 该月密度 · 点一条加时间条件"));
    /* **没有「导出 ▾」**：稿子的时间视图右侧只有那两句说明（`#res .xio-btn` = 0）。 */
    box.append(vizhead);

    if (!months) {
      box.append(el("div", { class: "legend" }, null));
      box.children[box.children.length - 1].append(el("span", { class: "note2" },
        "月桶还在取（每类一条 `mm-agg --by @month`）"));
      box.append(emptyState());
      return box;
    }
    if (months.error) {
      box.append(el("p", { class: "cnd-warn" }, "月桶失败（mm-agg 原文）：" + months.error));
      return box;
    }

    var series = months.series || [];
    /* **稿子是固定 5 行**（`21:3492-3496`）：
         KIND_ORDER.forEach(k => rows.push({... items: items.filter(it => it.kind === k)}))
       它按 `KIND_ORDER` 逐项 push，`items` 空了也照样占一行——所以 `rows.length` 恒为 5，
       于是 `H = 16 + 5*38 + 22 = 228`，在 1090 宽下 svg ≈ 259px（我实测稿子 260）。
       我们原来 `rowCount = series.length`（服务端给几条画几行），单类时只有 1 行、
       `H = 76`，图只有 87px 高——这才是"下面一大片空白"的真正原因。
       这里照稿子补齐到固定的五类（`user` 不在 `KIND_ORDER` 里，稿子也没有它）。 */
    var ROW_KINDS = KIND_ORDER.filter(function (name) { return name !== "user"; });
    var byKind = {};
    series.forEach(function (piece) { byKind[piece.kind] = piece; });
    series = ROW_KINDS.map(function (name) {
      return byKind[name] || { kind: name, months: { rows: [] }, columns: [], filled: false };
    });
    /* 横轴 = 所有类出现过的月份的并集（升序）。稿子用固定的 2019-03…2026-06；
       我们是真月份，所以轴从数据里来，不给"空月份"编格子。 */
    var monthsAxis = [];
    var seen = {};
    series.forEach(function (piece) {
      (((piece.months || {}).rows) || []).forEach(function (item) {
        if (seen[item.month]) return;
        seen[item.month] = 1;
        monthsAxis.push(item.month);
      });
    });
    monthsAxis.sort();
    if (!monthsAxis.length) {
      box.append(el("div", { class: "legend" }, null));
      box.children[box.children.length - 1].append(el("span", { class: "note2" },
        "`mm-agg --by @month` 在这个条件下返回 0 个月份"));
      box.append(emptyState());
      return box;
    }

    /* 每类的月桶摊成一张表，并算出**全局最大值**：稿子 `max` 是跨行共用的
       （`timelineHTML` 里 `if (grid[ri][mk] > max) max = ...`）——分行但同尺。 */
    var grid = {};
    var max = 1;
    series.forEach(function (piece) {
      var row = {};
      (((piece.months || {}).rows) || []).forEach(function (item) {
        row[item.month] = Number(item.count || 0);
        if (Number(item.count || 0) > max) max = Number(item.count || 0);
      });
      grid[piece.kind] = row;
    });

    var rowCount = series.length;
    /* 稿子 `timelineHTML` 的几何：W=960 / L=66 / R=18 / T=16 / H = T + 行数*rowH + 22。照抄。 */
    var left = 66;
    var rightPad = 18;
    var rowH = rowCount > 6 ? 26 : 38;
    var top = 16;
    /* 稿子 `timelineHTML` 的 `W = 960`（固定宽度、`preserveAspectRatio="xMidYMid meet"`）：
       月份多的时候是**柱子变细**，不是画布横向长出去。这里照这个：宽度固定，
       `bw = plotW / 月份数`。SVG 的 CSS 是 `width:100%; height:auto`，所以
       viewBox 的长宽比决定行高——宽 2164 时两行会被压成 60px 高的细条（实测过）。
       所以 W 照稿子的 960 抄：同一个屏宽下，3 行 ≈ 260px 高（稿子实测）。 */
    var width = 960;
    var height = top + rowCount * rowH + 22;
    var wrap = el("div", { class: "vizbody" });
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "viz");
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    var plotW = width - left - rightPad;
    var bw = plotW / monthsAxis.length;

    /* 年份刻度（稿子同样只写年份，不写月份） */
    monthsAxis.forEach(function (mon, index) {
      if (mon.slice(5) !== "01") return;
      var x = left + index * bw;
      var line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", String(x.toFixed(1)));
      line.setAttribute("y1", String(top - 4));
      line.setAttribute("x2", String(x.toFixed(1)));
      line.setAttribute("y2", String(top + rowCount * rowH));
      line.setAttribute("stroke", "#EFEBE3");
      svg.append(line);
      var label = document.createElementNS("http://www.w3.org/2000/svg", "text");
      label.setAttribute("x", String(x.toFixed(1)));
      label.setAttribute("y", String(top + rowCount * rowH + 15));
      label.setAttribute("class", "clnote");
      label.textContent = mon.slice(0, 4);
      svg.append(label);
    });

    series.forEach(function (piece, seat) {
      var meta = kindMeta(piece.kind);
      var counts = grid[piece.kind] || {};
      var rowTop = top + seat * rowH;
      var base = rowTop + rowH - 4;
      var total = 0;
      monthsAxis.forEach(function (mon) { total += Number(counts[mon] || 0); });
      if (!piece.months) {
        /* 这一类没有时间列（`user`）：画一条说明 + 不画柱子（不编一条假的曲线）。 */
        var note = document.createElementNS("http://www.w3.org/2000/svg", "text");
        note.setAttribute("x", String(left + 4));
        note.setAttribute("y", String(base - 6));
        note.setAttribute("class", "clnote");
        note.textContent = meta.label + " 没有 created_at（`mm-profile --kind "
          + piece.kind + "` 的列清单里没有它），画不出时间轴";
        svg.append(note);
        return;
      }
      var swatch = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      swatch.setAttribute("x", "10");
      swatch.setAttribute("y", String(base - 8));
      swatch.setAttribute("width", "6");
      swatch.setAttribute("height", "6");
      swatch.setAttribute("fill", meta.color);
      swatch.setAttribute("fill-opacity", "0.75");
      svg.append(swatch);
      var name = document.createElementNS("http://www.w3.org/2000/svg", "text");
      name.setAttribute("x", "21");
      name.setAttribute("y", String(base - 3));
      name.setAttribute("class", "clnote");
      name.textContent = meta.label;
      svg.append(name);
      var rule = document.createElementNS("http://www.w3.org/2000/svg", "line");
      rule.setAttribute("x1", String(left));
      rule.setAttribute("y1", String(base));
      rule.setAttribute("x2", String(width - rightPad));
      rule.setAttribute("y2", String(base));
      rule.setAttribute("stroke", "#E9E4D9");
      svg.append(rule);

      monthsAxis.forEach(function (mon, index) {
        var count = Number(counts[mon] || 0);
        var barH = count ? Math.max(2, Math.round(count / max * (rowH - 14))) : 0;
        var bx = left + index * bw;
        if (count) {
          var bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
          bar.setAttribute("x", (bx + 0.6).toFixed(1));
          bar.setAttribute("y", String(base - barH));
          bar.setAttribute("width", Math.max(1.6, bw - 1.2).toFixed(1));
          bar.setAttribute("height", String(barH));
          bar.setAttribute("fill", meta.color);
          bar.setAttribute("fill-opacity", "0.55");
          svg.append(bar);
        }
        /* 每个格子都是**可点的热区**（稿子 `rect[data-act=tl]`，透明填充、带
           `<title>`）：点一下落一条 `created_at` 条件，再点同一根取消。 */
        var cell = document.createElementNS("http://www.w3.org/2000/svg", "rect");
        cell.setAttribute("class", "tl-cell");
        cell.setAttribute("x", bx.toFixed(1));
        cell.setAttribute("y", String(rowTop - 2));
        cell.setAttribute("width", bw.toFixed(1));
        cell.setAttribute("height", String(rowH - 2));
        cell.setAttribute("fill", "transparent");
        cell.setAttribute("style", "cursor:pointer");
        cell.setAttribute("data-act", "tl");
        cell.setAttribute("data-month", mon);
        var tip = document.createElementNS("http://www.w3.org/2000/svg", "title");
        tip.textContent = mon + " · " + meta.label + " " + fmt(count) + " 条"
          + " · 点了落 " + mon.slice(0, 4) + " 年那一条 `created_at` 条件";
        cell.append(tip);
        cell.addEventListener("click", function () { setYearCond(mon.slice(0, 4)); });
        svg.append(cell);
      });

      var sum = document.createElementNS("http://www.w3.org/2000/svg", "text");
      sum.setAttribute("x", String(width - rightPad));
      sum.setAttribute("y", String(base - 3));
      sum.setAttribute("class", "clnote");
      sum.setAttribute("text-anchor", "end");
      sum.textContent = fmt(total);
      svg.append(sum);
    });
    wrap.append(svg);
    box.append(wrap);

    var foot = el("div", { class: "rfoot" });
    var commands = series.filter(function (piece) { return piece.months; }).length;
    foot.append(el("span", {}, "每类一行 = " + fmt(commands) + " 条 `mm-agg --kind K --by @month`"
      + " · 共 " + fmt(months.total) + " 条 · 横轴是数据里真有的 " + fmt(monthsAxis.length)
      + " 个月（" + monthsAxis[0] + " → " + monthsAxis[monthsAxis.length - 1] + "）"
      + " · 月份边界按命令自报的时区（" + text(months.timezone) + "）落桶"));
    box.append(foot);
    return box;
  }

  /** 稿子 `case 'tl': setYearCond(+ds.month.slice(0,4))`（L4709-4711）。
   *
   *  实测稿子：点 `2022-07` 那一格 → 条件区那**一条** `created_at` 行被改成
   *  `2022-01-01 至 2022-12-31`（命中 244→76）；再点同一格 → 那一条**被删掉**
   *  （条件区 0 行）。所以这里改的是"那一条条件行"，不是"在内存里筛一遍"。
   *  `clauseOf` 把它编成 `(created_at >= … and created_at < …)` 走 `--where`。 */
  function setYearCond(year) {
    var found = null;
    state.rows.forEach(function (row) {
      if (!found && row.t === "field" && row.column === "created_at") found = row;
    });
    var from = year + "-01-01";
    var to = year + "-12-31";
    if (found && found.op === "dateBetween" && found.from === from && found.to === to) {
      band("已取消时间条件：" + year + " 这一年", false);
      delRow(found.id);
      return;
    }
    if (!found) {
      rowSeq += 1;
      found = { id: "c" + rowSeq, t: "field", column: "created_at", op: "dateBetween",
        vals: [], v: "1", a: "", b: "", from: "", to: "" };
      state.rows.push(found);
    }
    found.op = "dateBetween";
    found.from = from;
    found.to = to;
    band("已落一条时间条件：" + from + " 至 " + to + "（`--where` 的 created_at 区间）", false);
    refresh();
  }


  function peopleRow(row) {
    var node = el("div", { class: "grow ppl", title: "点一下开人页（#/person/<id>）" });
    node.append(el("span", { class: "cb" }));
    var name = el("div", {});
    var gname = el("div", { class: "gname" }, text(row.name) || ("（库里没有这条用户）"
      + String(row.src_id).slice(0, 8)));
    if (row.is_org) gname.append(el("span", { class: "inst" }, "机构"));
    if (row.is_vip) gname.append(el("span", { class: "inst vip" }, "会员"));
    name.append(gname);
    name.append(el("div", { class: "t2", style: "font-family:var(--ws-mono);font-size:10px;"
      + "color:var(--ws-faint)" }, "@" + (text(row.url_token) || "—")));
    node.append(name);
    node.append(el("div", { class: "num" }, fmt(row.rows_in_zone)));
    node.append(el("div", { class: "num" }, row.follower_count === null
      || row.follower_count === undefined ? "—" : fmt(row.follower_count)));
    node.addEventListener("click", function () {
      location.hash = "#/person/" + encodeURIComponent(row.src_id) + wsQuery();
    });
    return node;
  }

  function peopleResults(box) {
    var panel = (state.data || {}).people || {};
    var list = peopleFiltered(null);
    var groups = pGroupsOf(list);
    /* 「关系」视图在人模式下**没有边可画**：区的成员集里没有 user 行，`mm-graph` 的边是
       follow，要按人逐个 `--seed` 展开（22 个人 = 22 条命令）。所以这一档不编一张星形图，
       而是照实说清楚，并把名单照常列出来（点人仍能进人的完整页）。 */
    if (state.view === "graph") {
      box.append(el("div", { class: "vizhead" }, "关系 · 区里的人"));
      box.append(el("p", { class: "note2", style: "padding:0 0 8px" },
        "区里的人之间没有边可画：区的成员集里没有 user 行，`mm-graph` 的边是 `follow`，"
        + "要按人逐个 `--seed` 展开（" + fmt(panel.total_zone === undefined
          || panel.total_zone === null ? panel.total : panel.total_zone)
        + " 个人就是 " + fmt(panel.total_zone === undefined || panel.total_zone === null
          ? panel.total : panel.total_zone) + " 条命令）。这一档因此只给名单，"
        + "不给一张编出来的星形图；要看关系请用查面板里的「+ 关系条件」（那条是真 `mm-graph`）。"));
    }
    box.append(rhead("ppl", ["", "名字 · url_token", "在区里", "粉丝数"]));
    if (!list.length) { box.append(emptyState()); return box; }
    if (groups) {
      /* 「算 · 按 机构/性别/粉丝量级」：分组头一行（人数 + 口径），组内成员照常列。
         点组头 = 把这一组落成左栏那条分面（同一条语义，不是页面上另算一遍）。 */
      groups.forEach(function (group) {
        var head = el("div", { class: "grow ppl ghead", title: "点一下只看这一组（= 左栏那一条分面）" },
          group.label + " · " + fmt(group.rows.length) + " 人 · "
          + group.measureNote + " " + group.measure);
        head.addEventListener("click", function () {
          var facet = { org: "org", gender: "gender", tier: "tier" }[state.pGroup];
          if (facet) state.peopleFacet[facet] = group.key === "missing" ? null : group.key;
          paint();
        });
        box.append(head);
        group.rows.forEach(function (row) { box.append(peopleRow(row)); });
      });
      var gfoot = el("div", { class: "rfoot" });
      gfoot.append(el("span", {}, fmt(groups.length) + " 组 · " + fmt(list.length)
        + " 人（分组在**这份载荷**上做，不再发命令）"));
      box.append(gfoot);
      return box;
    }
    list.forEach(function (row) { box.append(peopleRow(row)); });
    var foot = el("div", { class: "rfoot" });
    foot.append(el("span", {}, fmt(list.length) + " 人 · 人的名单来自 `mm-agg` 的 author_id 边际，"
      + "属性来自一次 `mm-relational --kind user --where src_id in […]`"));
    box.append(foot);
    return box;
  }

  function emptyState() {
    var box = el("div", { class: "empty" });
    box.append(el("p", {}, "这个条件下什么都没有。"));
    /* **语义条件的"0 条"要说清为什么**：`SIMILAR` 没有相似度下限，阈值是在 TOP 窗口上
       按 `score` 筛的，所以"0 条"多半是**阈值高于本库的最高分**，不是查坏了。命令那侧
       已经把这件事连同最高分写进 `semantics.window`（`views.py:3156`），这里照原话贴出。
       空态最忌讳只有一句"什么都没有"——用户没法判断该改条件还是该怀疑系统。 */
    var semanticNote = ((state.data || {}).semantics || {}).window;
    if (semanticNote) box.append(el("p", { class: "cnd-sub" }, semanticNote));
    /* 稿子**没有**「清除全部条件」这个控件（`/清除全部条件/` 全页 0 命中，`/清除/` 只命中
       `<script>`）。以前这里挂了一个能用的按钮——那是"稿子表达不了"的东西，删掉。 */
    return box;
  }

  /* ============================================================ 14 · 浮层：抽屉 / modal / picker / tip */

  /** 这一位作者在区里有几条内容。**先查 `people.rows`（区里 22 人全量）**，再退 `facets.authors`。 */
  function authorZoneRows(authorId) {
    var peopleRows = (((state.data || {}).people || {}).rows) || [];
    for (var i = 0; i < peopleRows.length; i += 1) {
      if (String(peopleRows[i].src_id) === String(authorId)) {
        return Number(peopleRows[i].rows_in_zone || 0);
      }
    }
    var authors = (((state.data || {}).facets || {}).authors) || [];
    for (var j = 0; j < authors.length; j += 1) {
      if (String(authors[j].author_id) === String(authorId)) return Number(authors[j].count || 0);
    }
    return 0;
  }

  function drawerNode() {
    if (!state.drawer) return null;
    var drawer = el("aside", { class: "drawer slide", id: "ws-drawer" });
    var head = el("div", { class: "dr-h" });
    var row = state.drawer.row;
    if (row) {
      head.append(el("span", { class: "kind " + kindMeta(row.kind).cls },
        kindMeta(row.kind).label));
      head.append(el("span", { class: "dr-id" }, String(row.src_id)));
    } else {
      head.append(el("span", { class: "dr-id" }, "分组"));
    }
    var close = el("span", { class: "x", title: "关掉（Esc）" }, "✕");
    close.addEventListener("click", function () { state.drawer = null; paint(); });
    head.append(close);
    drawer.append(head);

    var body = el("div", { class: "dr-body" });
    if (row) {
      body.append(el("h2", { class: "dr-title" }, text(row.title) || "（这一行没有正文）"));
      var kv = el("div", { class: "kv" });
      /* ---- 一格读数的两种"空"（用户点名的那个错在这里分开）----
       *
       *   `—` = **这一行没有这个值**（列在、这一格是 None）；
       *   `∅` = **这一类没有这一列**（`mm-profile --kind <类>` 的列清单里没有它）。
       *   以前两处都写 `—`：`comment` 行的「赞 / 评论 / 问题」看着像三个空值，
       *   其实是这一类的行上根本没有 `voteup_count` / `comment_count` / `question_id`。 */
      var declared = (((state.data || {}).columns || {}).by_kind || {})[row.kind] || null;
      function cellOf(column, render) {
        var cell = el("div", { class: "v" });
        if (declared && declared.indexOf(column) < 0) {
          cell.append(el("span", {
            class: "ws-nil",
            title: "「" + column + "」不是 " + kindMeta(row.kind).label + " 的列"
              + "（`mm-profile --kind " + row.kind + "` 的 columns 里没有它）——"
              + "这是「这一类没有这一列」，不是「这一行没有值」"
          }, "∅"));
          return cell;
        }
        var value = row[column];
        if (value === undefined || value === null || value === "") {
          cell.append(el("span", { title: "这一行这一列是 null（`mm-relational --select "
            + column + "` 的取值是 None）——列在，值没有" }, "—"));
          return cell;
        }
        if (render) cell.append(render(value));
        else cell.textContent = String(value);
        return cell;
      }
      function pairCell(key, cell) {
        kv.append(el("div", { class: "k" }, key));
        kv.append(cell);
      }
      var status = state.drawer.status || null;
      var busy = state.drawer.busy;
      /* **所在**（稿子的「所在 专栏 · 内卷观察」）：真实数据里"这一条挂在哪儿"是两个
         可查的读数——在哪几个区（`mm-status → workspaces`），以及回答挂在哪个问题下
         （`question_id`）。两个都来自命令，不编库里没有的"专栏"。 */
      var where = [];
      if (status && (status.workspaces || []).length) {
        where.push("区 " + status.workspaces.map(function (item) {
          return text(item.name) || text(item.ws_id);
        }).join("、"));
      }
      if (row.question_id !== undefined && row.question_id !== null) {
        where.push("问题 " + row.question_id);
      }
      if (busy && !status) {
        pairCell("所在", el("div", { class: "v" }, "（取数中：`mm-status`）"));
      } else if (where.length) {
        pairCell("所在", el("div", { class: "v" }, where.join(" · ")));
      } else {
        pairCell("所在", cellOf("question_id", function (value) { return String(value); }));
      }
      /* **作者**那一格带投影状态（稿子 `.projd` / `.unproj`）。 */
      var inZone = Number(authorZoneRows(row.author_id)) > 0;
      var authorCell = el("span", {}, authorLabel(row.author_id) + " ");
      authorCell.append(el("span", {
        class: inZone ? "projd" : "unproj",
        title: inZone
          ? "这一位在区里有 " + fmt(authorZoneRows(row.author_id)) + " 条内容（`mm-agg` 的作者边际）"
          : "投影是写命令（`--into` 落制品 / `mm-project`），这一层只读"
      }, inZone ? "已投影 ✓" : "未投影 · 加进这个区"));
      pairCell("作者", authorCell);
      pairCell("时间", cellOf("created_at", function (value) { return dateOf(value); }));
      pairCell("赞", cellOf("voteup_count", function (value) {
        return el("b", {}, fmt(value));
      }));
      pairCell("评论", cellOf("comment_count", function (value) {
        return el("b", {}, fmt(value));
      }));
      pairCell("问题", cellOf("question_id", function (value) { return String(value); }));
      if (row.score !== undefined && row.score !== null) {
        pairCell("得分", el("div", { class: "v" }, fixed(row.score, 4)));
      }
      /* **出处**：稿子写「从「问题 543616」第 1 页抓到 · 共 2 个版本」。
         出处**没有落到内容行**（只在 `request.task_key` 上、且只覆盖走申请的内容），
         所以这一格是 `∅` + 原因——不是留一个 `—` 让人以为"这一行恰好没值"。 */
      var sourceCell = el("div", { class: "v" });
      sourceCell.append(el("span", {
        class: "ws-nil",
        title: "B-4 / N-11：出处只在 `request.task_key` 上、且只覆盖走申请的内容，"
          + "没有落到内容行——这一行拿不到「从哪儿抓到」"
      }, "∅"));
      sourceCell.append(el("span", { class: "mini" }, " 没有落到内容行（B-4 / N-11）"));
      pairCell("出处", sourceCell);
      /* **共 N 个版本**：`mm-status → versions`（只在这一格开抽屉时跑一次）。 */
      if (busy && !status) {
        pairCell("版本", el("div", { class: "v" }, "（取数中：`mm-status`）"));
      } else if (state.drawer.error) {
        pairCell("版本", el("div", { class: "v", title: state.drawer.error },
          "读不到（`mm-status` 报错）"));
      } else {
        pairCell("版本", el("div", { class: "v" },
          "共 " + fmt((status || {}).versions) + " 个版本"));
      }
      /* **按观测时间取景**（D-100：界面上不出现 `#N`，所以把稿子的「按 #2 取景」
         换成观测时间——页头那一格用的也是它：`mm-stats → commits[-1].committed_at`）。 */
      var observed = ((state.data || {}).observed || {}).at;
      var versions = Number((status || {}).versions || 0);
      pairCell("取景", el("div", { class: "v" },
        "这一条在你的区里按观测 " + (text(observed) || "（`mm-stats` 还没取到）")
        + " 取景" + (versions > 1
          ? "；它一共有 " + fmt(versions) + " 个版本（版本序列看 `mm-history`）" : "")));
      body.append(kv);
      var acts = el("div", { class: "dr-act" });
      /* 「去完整页」与「主码」是**我们多出来的**两样（稿子的抽屉里都没有）：前者是
         这一屏的导航冗余，后者与标题行里的主码重复。按稿子拿掉。 */
      var remove = el("button", { class: "btn", title: "从区里移出这一条（`mm-ws-remove`）；要两次确认" },
        "移出这个区");
      armToConfirm(remove, "移出这个区", "再点一次确认：从区里移出 1 条", function () {
        postAction({
          action: "remove", ws_id: state.wsId, confirm: true,
          entries: [String(row.kind) + " " + String(row.src_id)]
        }).then(function (result) {
          band(result.code === 0 ? "已移出 1 条（`mm-ws-remove`）"
            : "移出失败：" + (result.stderr || result.stdout || ""), result.code !== 0);
          if (result.code === 0) {
            toastOf("已移出 1 条（mm-ws-remove）");
            state.drawer = null;
            refresh();
          }
        });
      });
      acts.append(remove);
      /* 稿子 `drawerzone`：抽屉里也能把这一条加进**另一个区**（`mm-ws-add --workspace X --ids`）。
         菜单来自 `data.zones`（`mm-workspace --list` 减掉当前区），与批量条同一个来源。 */
      var zones = (state.data || {}).zones || [];
      if (zones.length) {
        var zoneBtn = el("button", { class: "btn", title: "把这一条加进另一个区（`mm-ws-add`）" },
          "加进另一个区 ▾");
        zoneBtn.addEventListener("click", function (event) {
          if (event && event.stopPropagation) event.stopPropagation();
          state.drawerZone = !state.drawerZone;
          paint();
        });
        acts.append(zoneBtn);
        if (state.drawerZone) {
          var menu = el("div", { class: "menu" });
          zones.forEach(function (zone) {
            var item = el("div", { class: "mi" }, text(zone.name) || text(zone.ws_id));
            item.addEventListener("click", function () {
              state.drawerZone = false;
              addEntries([String(row.kind) + " " + String(row.src_id)], zone.ws_id);
            });
            menu.append(item);
          });
          acts.append(menu);
        }
      }
      body.append(acts);
      body.append(el("p", { class: "dr-note" }, "标题是 `body_text` 的第一行（服务端截断）；"
        + "全文在完整页里，抽屉只放读数。"));
      body.append(el("div", { class: "sub" }, "正文（节选）"));
      body.append(el("p", { class: "dr-ex" },
        text(row.body_head) || titleOfRow(row)));
    } else {
      body.append(el("h2", { class: "dr-title" }, text(state.drawer.title)));
      var kv2 = el("div", { class: "kv" });
      (state.drawer.lines || []).forEach(function (pair2) {
        kv2.append(el("div", { class: "k" }, pair2[0]));
        kv2.append(el("div", { class: "v" }, pair2[1]));
      });
      body.append(kv2);
      if (state.drawer.note) body.append(el("p", { class: "dr-note" }, state.drawer.note));
    }
    drawer.append(body);
    return drawer;
  }

  /* ---- 加东西浮层（稿子 `renderModal` / `addManualHTML` / `addSearchHTML`）----
   *
   *  两档：`手填`（我知道要哪一条）/ `搜索`（我不知道要哪些 → 去总库里找）。
   *  右栏是 262px 的**待签收**（稿子 `.addside` / `.cart`）：搜到 → 挑几条 → 一起带进区。
   *  这是**前端状态**（`state.add.cart`），提交仍是一条 `mm-ws-add --ids`（批量早就支持）。
   */
  function cartHas(id) {
    return state.add.cart.some(function (item) { return item.id === id; });
  }

  function cartAdd(kind, srcId, label) {
    var id = String(kind) + ":" + String(srcId);
    if (cartHas(id)) return;
    state.add.cart.push({ id: id, kind: String(kind), src_id: String(srcId), label: label });
    paint();
  }

  function cartDel(id) {
    state.add.cart = state.add.cart.filter(function (item) { return item.id !== id; });
    paint();
  }

  function modalNode() {
    if (!state.modal) return null;
    var data = state.data || {};
    var name = text((data.identity || {}).name) || "这个区";
    var host = el("div", { class: "modalhost", id: "modalhost" });
    var overlay = el("div", { class: "overlay" });
    overlay.addEventListener("click", function (event) {
      if (event.target === overlay) { state.modal = null; paint(); }
    });
    var modal = el("div", { class: "modal add" });

    var head = el("div", { class: "m-h" });
    head.append(el("b", {}, "加进「" + name + "」"));
    /* **没有「手填 / 搜索」页签**：稿子这一层是一张表单（上面「我知道要哪一条」、
       下面「我不知道要哪些 → 去总库里找 →」），页签是上一轮多出来的。
       两个入口都还在（`manualPane` / `searchPane`），只是不再挂在标题栏上——
       理由见 `manualPane` 末尾那句「次要入口」。 */
    var close = el("span", { class: "x", title: "关掉（Esc）" }, "✕");
    close.addEventListener("click", function () { state.modal = null; paint(); });
    head.append(close);
    modal.append(head);

    var body = el("div", { class: "addbody" });
    var main = el("div", { class: "addmain" });
    main.append(state.add.mode === "search" ? searchPane() : manualPane());
    body.append(main);

    /* ---- 右栏：待签收 ---- */
    var side = el("div", { class: "addside" });
    var sideHead = el("div", { style: "padding:12px 12px 6px" });
    var sideTitle = el("div", { class: "sect-h" }, "待签收 ");
    sideTitle.append(el("b", {}, String(state.add.cart.length)));
    sideTitle.append(document.createTextNode(" 条"));
    sideHead.append(sideTitle);
    side.append(sideHead);
    var cart = el("div", { class: "cart" });
    if (!state.add.cart.length) {
      cart.append(el("div", { class: "c-empty" }, "右栏空着。左边加一条，或者去总库里找。"));
    }
    state.add.cart.forEach(function (item) {
      var row = el("div", { class: "cin" });
      row.append(el("span", { class: "kdot" }, kindMeta(item.kind).label));
      row.append(el("span", { class: "cm" }, String(item.label)));
      row.append(el("span", { class: "sm st ok" }, "✓ " + item.src_id));
      var remove = el("span", { class: "x", title: "从待签收里去掉" }, "✕");
      remove.addEventListener("click", function () { cartDel(item.id); });
      row.append(remove);
      cart.append(row);
    });
    side.append(cart);
    body.append(side);
    modal.append(body);

    var foot = el("div", { class: "addfoot" });
    var summary = el("span", {}, "");
    /* 稿子 `addfoot` 的原文：`N 条 · 其中 M 条要去平台取`。
       `M` 只数**预检说"不在库"的那几条**（CSV 那一格的 `mm-status --ids` 结果），
       没预检过就是 0——不猜。 */
    var needFetch = state.add.cart.filter(function (item) { return item.need_fetch; }).length;
    summary.append(el("span", { class: "n" }, String(state.add.cart.length)));
    summary.append(document.createTextNode(" 条 · 其中 "));
    summary.append(el("span", { class: "n" }, String(needFetch)));
    summary.append(document.createTextNode(" 条要去平台取"));
    summary.append(el("span", { class: "mini", style: "margin-left:10px" },
      "`mm-ws-add --workspace " + state.wsId + " --ids <文件>`"
      + "（一次最多 " + fmt(((data.limits) || {}).bulk_max) + " 条）"));
    foot.append(summary);
    var right = el("span", { class: "r" });
    var cancel = el("button", { class: "btn lite" }, "关掉");
    cancel.addEventListener("click", function () { state.modal = null; paint(); });
    right.append(cancel);
    var commit = el("button", {
      class: "btn " + (state.add.cart.length ? "dark" : "lite"),
      disabled: state.add.cart.length ? null : true
    }, "带进区 " + state.add.cart.length + " 条");
    commit.addEventListener("click", function () {
      if (!state.add.cart.length) return;
      addEntries(state.add.cart.map(function (item) {
        return item.kind + " " + item.src_id;
      }), state.wsId);
      state.add.cart = [];
    });
    right.append(commit);
    foot.append(right);
    modal.append(foot);

    overlay.append(modal);
    host.append(overlay);
    return host;
  }

  /* 稿子那句说明的形状：`/answer/` 回答 · `/question/` 问题 · `/people/` 用户 ·
   *  `/p/` 文章 · `/pin/` 想法。解析是**纯字符串**：不抓取、不 import、不写盘。 */
  var LINK_SHAPES = [
    ["/answer/", "answer"],
    ["/question/", "question"],
    ["/people/", "user"],
    ["/pin/", "pin"],
    ["/p/", "article"]
  ];

  /** 一条链接 → `{kind, src_id, raw}`；认不出给 `null`。
   *  同一个 URL 里出现多个形状时取**最后一个**（`/question/123/answer/456`
   *  是"问题 123 下的回答 456"，该加的是那条回答）。 */
  function parseLinkLine(line) {
    var body = String(line || "").trim();
    if (!body) return null;
    var best = null;
    LINK_SHAPES.forEach(function (shape) {
      var at = body.lastIndexOf(shape[0]);
      if (at < 0) return;
      var tail = body.slice(at + shape[0].length).split(/[?#\/\s]/)[0];
      if (!/^[A-Za-z0-9_-]+$/.test(tail)) return;
      if (!best || at > best.at) best = { at: at, kind: shape[1], src_id: tail };
    });
    if (!best) return null;
    return { kind: best.kind, src_id: best.src_id, raw: body };
  }

  /** `kind,src_id` / `kind src_id` / `kind<tab>src_id` → `{kind, src_id}`。 */
  function parseKindPair(line) {
    var body = String(line || "").trim().replace(/^["']|["']$/g, "");
    if (!body) return null;
    var parts = body.split(/[,;\t ]+/).filter(function (piece) { return piece; });
    if (parts.length < 2) return null;
    var kind = parts[0].toLowerCase();
    if (ENTITY_ORDER.indexOf(kind) < 0) return null;
    if (!/^[A-Za-z0-9_-]+$/.test(parts[1])) return null;
    return { kind: kind, src_id: parts[1] };
  }

  /** 一批链接（一行一条）→ `{ok:[…], bad:[原文…]}`。 */
  function parseLinkBatch(body) {
    var ok = [];
    var bad = [];
    String(body || "").split(/\r?\n/).forEach(function (line) {
      if (!line.trim()) return;
      var hit = parseLinkLine(line);
      if (hit) ok.push(hit);
      else bad.push(line.trim());
    });
    return { ok: ok, bad: bad };
  }

  /** 手填：`类型 + 主键` 直接加一条；再给一块"粘一批 `kind src_id`"（同一批 `--ids`）。 */
  function manualPane() {
    var pane = el("div", { class: "sect" });
    var section = el("div", { class: "sect-h" }, "我知道要哪一条");
    pane.append(section);
    var box = el("div", { class: "mbox" });

    var line = el("div", { class: "frow" });
    line.append(el("span", { class: "mini" }, "类型"));
    var select = el("select", { class: "sel" });
    ENTITY_ORDER.forEach(function (kind) {
      var option = el("option", { value: kind }, ENTITY_LABEL[kind]);
      if (kind === state.add.type) option.setAttribute("selected", "");
      select.append(option);
    });
    select.addEventListener("change", function (event) { state.add.type = event.target.value; });
    line.append(select);
    var input = el("input", {
      class: "tin", id: "addkey", spellcheck: "false",
      placeholder: "只贴主键或编号", value: String(state.add.key || "")
    });
    input.addEventListener("input", function (event) { state.add.key = event.target.value; });
    line.append(input);
    var add = el("button", { class: "btn lite" }, "加");
    add.addEventListener("click", function () {
      var key = String(state.add.key || "").trim();
      if (!key) { band("先贴一个主键（`mm-ws-add --ids` 要的是编号）", true); return; }
      cartAdd(state.add.type, key, key);
      state.add.key = "";
    });
    line.append(add);
    box.append(line);
    var status = el("div", { class: "frow", style: "justify-content:flex-end;min-height:16px" });
    status.append(el("span", { class: "st" }, ""));
    box.append(status);

    box.append(el("div", { class: "ruleline" }));

    /* ---- 粘贴知乎链接：**纯字符串解析**，一条命令都不发 ----
       上一轮这一格灰着、写「抓取是写命令（`mm-import`），这一层只读」——那句话不成立：
       把 `…/answer/987654` 解析成 `answer 987654` 只是切字符串，**不需要** `mm-import`。
       五种路径形状照稿子那句说明：`/answer/` `/question/` `/people/` `/p/` `/pin/`。 */
    var linkLine = el("div", { class: "frow" });
    var linkInput = el("input", {
      class: "tin", id: "addlink", spellcheck: "false",
      placeholder: "粘贴知乎链接，例如 …/question/123456/answer/987654"
    });
    linkInput.value = String(state.add.link || "");
    linkInput.addEventListener("input", function (event) {
      state.add.link = event.target.value;
    });
    linkLine.append(linkInput);
    var linkOut = el("div", { class: "cnd-sub" });
    var linkAdd = el("button", { class: "btn lite" }, "解析并放进待签收");
    linkAdd.addEventListener("click", function () {
      var parsed = parseLinkBatch(String(state.add.link || ""));
      if (!parsed.ok.length && !parsed.bad.length) {
        band("先粘一条链接（一行一条也行）", true);
        return;
      }
      parsed.ok.forEach(function (item) {
        cartAdd(item.kind, item.src_id, item.raw);
      });
      state.add.link = "";
      linkInput.value = "";
      linkOut.className = "cnd-sub" + (parsed.bad.length ? " bad" : "");
      linkOut.textContent = "认出 " + parsed.ok.length + " 条"
        + (parsed.bad.length
          ? ("；认不出 " + parsed.bad.length + " 条：" + parsed.bad.slice(0, 4).join(" / "))
          : "")
        + "（`/answer/` 回答 · `/question/` 问题 · `/people/` 用户 · `/p/` 文章 · `/pin/` 想法；"
        + "**这一下没调任何命令**，只是把链接切成了 `kind src_id`）";
      if (parsed.ok.length) paint();
    });
    linkLine.append(linkAdd);
    box.append(linkLine);
    box.append(linkOut);

    /* ---- CSV：读文本 → 逐行解析 → `mm-status --ids` **逐行预检**（只读）→ 确认后走
       同一个 `--ids` 路径（弹窗底部「带进区」发的那一条 `mm-ws-add --ids`）。 ---- */
    var csvLine = el("div", { class: "frow" });
    var csvFile = el("input", { type: "file", class: "tin", accept: ".csv,text/csv,text/plain" });
    csvLine.append(csvFile);
    csvLine.append(el("span", { class: "mini" }, "或直接贴 CSV 文本"));
    box.append(csvLine);
    var csvArea = el("textarea", {
      class: "tin", rows: "3", spellcheck: "false",
      placeholder: "每行一条：链接，或 `kind,src_id`（例：answer,1234567）"
    });
    csvArea.value = String(state.add.csv || "");
    csvArea.addEventListener("input", function (event) { state.add.csv = event.target.value; });
    box.append(csvArea);
    var csvOut = el("div", { class: "cnd-sub" });
    box.append(csvOut);
    var csvButtons = el("div", { class: "frow" });
    var csvRun = el("button", { class: "btn lite" }, "逐行预检（`mm-status --ids`，只读）");
    var csvCommit = el("button", { class: "btn lite", disabled: true }, "确认放进待签收");
    csvButtons.append(csvRun);
    csvButtons.append(csvCommit);
    box.append(csvButtons);
    var csvReady = [];
    var csvMissing = [];
    csvFile.addEventListener("change", function (event) {
      var picked = event.target.files && event.target.files[0];
      if (!picked) return;
      var reader = new FileReader();
      reader.onload = function () {
        state.add.csv = String(reader.result || "");
        csvArea.value = state.add.csv;
        csvOut.className = "cnd-sub";
        csvOut.textContent = "已读入 " + picked.name + "（"
          + state.add.csv.split(/\r?\n/).filter(function (line) { return line.trim(); }).length
          + " 行）";
      };
      reader.onerror = function () {
        csvOut.className = "cnd-sub bad";
        csvOut.textContent = "读这个文件失败：" + String(reader.error || "未知原因");
      };
      reader.readAsText(picked, "utf-8");
    });
    csvRun.addEventListener("click", function () {
      var lines = String(state.add.csv || "").split(/\r?\n/).filter(function (line) {
        return line.trim();
      });
      if (!lines.length) { band("先选一个 CSV 文件，或把文本贴进来", true); return; }
      var entries = [];
      var bad = [];
      lines.forEach(function (line) {
        var hit = parseLinkLine(line) || parseKindPair(line);
        if (hit) entries.push(hit.kind + " " + hit.src_id);
        else bad.push(line.trim());
      });
      if (!entries.length) {
        csvOut.className = "cnd-sub bad";
        csvOut.textContent = "这 " + lines.length + " 行一条都没认出来：" + bad.slice(0, 6).join(" / ");
        return;
      }
      csvOut.className = "cnd-sub";
      csvOut.textContent = "预检中…（" + entries.length + " 条交给 `mm-status --ids`，只读）";
      postAction({ action: "precheck", ws_id: state.wsId, entries: entries }).then(function (result) {
        csvReady = [];
        if (result.code !== 0) {
          csvOut.className = "cnd-sub bad";
          csvOut.textContent = "预检失败（mm-status 退出码 " + result.code + "）："
            + (result.stderr || result.stdout || "");
          return;
        }
        var document = null;
        try { document = JSON.parse(result.stdout); } catch (error) { document = null; }
        var items = (document && (document.items || document.rows)) || [];
        var counts = { in_store: 0, tombstone: 0, missing: 0, other: 0 };
        var detail = [];
        entries.forEach(function (entry, seat) {
          var item = items[seat] || {};
          var state_ = item.in_store ? "in_store" : (item.tombstone ? "tombstone" : "missing");
          counts[state_] = (counts[state_] || 0) + 1;
          if (state_ === "in_store" && !item.tombstone) csvReady.push(entry);
          if (state_ === "missing") csvMissing.push(entry);
          detail.push(entry + " → " + (state_ === "in_store" ? "在库"
            : (state_ === "tombstone" ? "已删（墓碑）" : "不在库")))
        });
        csvOut.className = "cnd-sub" + (counts.missing ? " bad" : "");
        csvOut.textContent = "预检完：" + entries.length + " 条里 在库 " + counts.in_store
          + " · 已删 " + counts.tombstone + " · 不在库 " + counts.missing
          + (bad.length ? (" · 认不出的行 " + bad.length) : "")
          + "。逐行：" + detail.slice(0, 8).join(" | ")
          + (detail.length > 8 ? " …" : "");
        /* B 级（只读 POST，但用户主动"要一个数"）：toast 报一句"预检完了、在库几条"；
           逐行明细继续留在 `csvOut`（它才是那一格的结果面）。 */
        toastOf("预检完成：在库 " + counts.in_store + " 条（不写盘）");
        csvCommit.textContent = "确认放进待签收（" + csvReady.length + " 条）";
        if (csvReady.length) csvCommit.removeAttribute("disabled");
        else csvCommit.setAttribute("disabled", "disabled");
      }).catch(function (error) {
        csvOut.className = "cnd-sub bad";
        csvOut.textContent = "预检失败：" + error.message;
      });
    });
    csvCommit.addEventListener("click", function () {
      if (!csvReady.length) return;
      csvReady.forEach(function (entry) {
        var pair = entry.split(" ");
        cartAdd(pair[0], pair[1], entry);
      });
      csvMissing.forEach(function (entry) {
        var pair = entry.split(" ");
        cartAdd(pair[0], pair[1], entry);
        state.add.cart.forEach(function (item) {
          if (item.id === pair[0] + ":" + pair[1]) item.need_fetch = true;
        });
      });
      csvOut.className = "cnd-sub";
      csvOut.textContent = "已放进待签收 " + csvReady.length + " 条（右栏最下面那颗「带进区」"
        + "会走同一条 `mm-ws-add --ids`）";
      csvReady = [];
      csvCommit.textContent = "确认放进待签收";
      csvCommit.setAttribute("disabled", "disabled");
    });
    /* 稿子 `addmodal` 浮层里那一句（实测原文）：按 URL 的形状判类。
       **它是这一格的解释，不是控件**——所以照抄，不加交互。 */
    box.append(el("div", { class: "cnd-sub", style: "margin-top:6px" },
      "按路径形状自动判类：/answer/ 回答 · /people/ 用户 · /question/ 问题 · "
      + "/p/ 文章 · /pin/ 想法"));
    pane.append(box);

    var other = el("div", { class: "sect", style: "margin-top:16px;padding-top:14px;"
      + "border-top:1px solid var(--ws-rule-soft)" });
    other.append(el("div", { class: "sect-h" }, "我不知道要哪些"));
    var goLine = el("div", { class: "frow" });
    var go = el("button", { class: "btn lite" }, "去总库里找 →");
    go.addEventListener("click", function () {
      state.add.mode = "search";
      paint();
      refresh();
    });
    goLine.append(go);
    other.append(goLine);
    pane.append(other);

    /* ---- 次要入口：稿子没有的两档，为什么必须留 ----
     *
     * 稿子这一层只收「一条一条加」（类型 + 主键 / 链接 / CSV）。真实库里两个缺口：
     * ① 一次要加的是**几十条 id**（`mm-ws-add --ids` 收的就是一份清单，上限见
     *   `limits.bulk_max`），一条一条点 50 次不是同一条命令的形态；
     * ② `url_token` / 主键的形状不总能判类（`/people/` `answer/` 之外还有 `/pin/`、
     *   裸数字主键），所以要有一个**直接贴 `kind src_id`** 的手填入口。
     * 两档都放在这一格，写清为什么在这儿。 */
    var secondary = el("div", { class: "sect", style: "margin-top:16px;padding-top:14px;"
      + "border-top:1px solid var(--ws-rule-soft)" });
    secondary.append(el("div", { class: "sect-h" }, "次要入口 · 粘一批"));
    secondary.append(el("div", { class: "cnd-sub" },
      "稿子只有单条加。真实库里一次加的是几十条 id（`mm-ws-add --ids` 收一份清单），"
      + "而主键形状不总能判类（`/pin/`、裸数字 id），所以要一个能一次贴一批的入口——"
      + "它落到**同一条** `mm-ws-add --ids`，不是第二个实现。"));
    var pasteLine = el("div", { class: "frow" });
    pasteLine.append(el("span", { class: "mini" }, "粘一批"));
    var area = el("textarea", {
      class: "tin", rows: "4", spellcheck: "false",
      placeholder: "一行一条：<kind> <src_id>\n例：answer 1234567"
    });
    area.value = String(state.add.text || "");
    area.addEventListener("input", function (event) {
      state.add.text = event.target.value;
      var parsed = parseEntries(state.add.text || "");
      status.children[0].textContent = parsed.ok
        ? "认出来 " + parsed.entries.length + " 条" : parsed.error;
      status.children[0].className = "st " + (parsed.ok ? "ok" : "bad");
    });
    pasteLine.append(area);
    var pasteAdd = el("button", { class: "btn lite" }, "全放进待签收");
    pasteAdd.addEventListener("click", function () {
      var parsed = parseEntries(state.add.text || "");
      if (!parsed.ok) { band(parsed.error, true); return; }
      parsed.entries.forEach(function (entry) {
        var pair = entry.split(" ");
        cartAdd(pair[0], pair[1], pair[1]);
      });
      state.add.text = "";
    });
    pasteLine.append(pasteAdd);
    secondary.append(pasteLine);
    pane.append(secondary);
    return pane;
  }

  /** 搜索：`body_text contains "…"`（总库，不带区）；命中一批直接点进右栏。 */
  function searchPane() {
    var add = state.add;
    var pane = el("div", { class: "sect" });
    var head = el("div", { class: "frow" });
    var back = el("span", { class: "addcond" }, "← 返回");
    back.addEventListener("click", function () { state.add.mode = "manual"; paint(); });
    head.append(back);
    head.append(el("span", { class: "mini" }, "搜总库"));
    pane.append(head);

    var tabs = el("div", { class: "frow", style: "margin-top:9px" });
    [["content", "内容"], ["user", "人"], ["question", "问题"]].forEach(function (pair) {
      var on = state.add.tab === pair[0];
      var chip = el("span", { class: "opt" + (on ? " on" : "") }, pair[1]);
      chip.addEventListener("click", function () { state.add.tab = pair[0]; paint(); });
      tabs.append(chip);
    });
    pane.append(tabs);

    if (state.add.tab !== "content") return searchPickedPane(pane);

    /* 语义 / 字面与输入框**同一行**（稿子 `addSearchHTML` 就是这么排的）。
       以前只写了 `frow`，窄一点就被 `flex-wrap` 挤到下一行——所以钉死 nowrap。 */
    var inputLine = el("div", { class: "frow", style: "margin-top:9px;flex-wrap:nowrap" });
    var input = el("input", {
      class: "tin", id: "addq", spellcheck: "false",
      placeholder: "一句话：想要什么（内卷 / 绩点 / 工时 …）", value: String(add.q || "")
    });
    input.addEventListener("change", function (event) {
      state.add.q = String(event.target.value || "");
      refresh();
    });
    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        state.add.q = String(event.target.value || "");
        refresh();
      }
    });
    input.addEventListener("blur", function () { state.add.q = String(input.value || ""); });
    inputLine.append(input);
    var semantic = el("span", {
      class: "opt" + (add.sMode === "semantic" ? " on" : ""),
      title: "语义：`mm-relational --statement 'FIND <类> SIMILAR \"…\" TOP 24'`"
        + "（按库里的向量打分取前 24，不是子串匹配）"
    }, "语义");
    semantic.addEventListener("click", function () {
      add.sMode = "semantic";
      refresh();
    });
    inputLine.append(semantic);
    var literal = el("span", {
      class: "opt" + (add.sMode === "semantic" ? "" : " on"),
      title: "字面：`--where body_text contains \"…\"`（正文里出现过这段字）"
    }, "字面");
    literal.addEventListener("click", function () {
      add.sMode = "literal";
      refresh();
    });
    inputLine.append(literal);
    pane.append(inputLine);

    var kindsLine = el("div", { class: "frow", style: "margin-top:9px" });
    kindsLine.append(el("span", { class: "mini" }, "类型"));
    KIND_ORDER.forEach(function (kind) {
      /* **「用户」不在这一排**：稿子的 `KIND_ORDER` 是
         `['answer','article','idea','question','comment']`，人另有「人」那一档。 */
      if (kind === "user") return;
      var on = Boolean(add.kinds[kind]);
      var chip = el("span", { class: "opt" + (on ? " on" : "") }, kindMeta(kind).label);
      chip.addEventListener("click", function () {
        add.kinds[kind] = !add.kinds[kind];
        if (!Object.keys(add.kinds).some(function (name) { return add.kinds[name]; })) {
          add.kinds[kind] = true;
          band("至少留一类：`--where` 要在某一类的列上判", true);
          return;
        }
        refresh();
      });
      kindsLine.append(chip);
    });
    /* 年份：**两个下拉并排**（`2019 ▾ 至 2026 ▾`）。稿子这一行没有「不限」那一档，
       也没有单独一行的空选择 —— 默认值取**这批数据自己的年份跨度**（`facets.years`
       的两端，取不到才退到近 12 年），所以它不是编的、也不会一开就是空筛。 */
    kindsLine.append(el("span", { class: "mini", style: "margin-left:8px" }, "年份"));
    var yearItems = ((state.data || {}).facets || {}).years || [];
    var yearNumbers = yearItems.map(function (item) {
      var raw = item && (item.year !== undefined ? item.year : (item.id !== undefined
        ? item.id : (item.key !== undefined ? item.key : item.label)));
      var value = parseInt(String(raw), 10);
      return isNaN(value) ? null : value;
    }).filter(function (value) { return value !== null; });
    var nowYear = new Date().getFullYear();
    var yearLow = yearNumbers.length ? Math.min.apply(null, yearNumbers) : nowYear - 7;
    var yearHigh = yearNumbers.length ? Math.max.apply(null, yearNumbers) : nowYear;
    if (add.y0 === null || add.y0 === undefined) add.y0 = yearLow;
    if (add.y1 === null || add.y1 === undefined) add.y1 = yearHigh;
    [["y0", "至"], ["y1", null]].forEach(function (pair, seat) {
      if (pair[1]) kindsLine.append(el("span", { class: "mini" }, pair[1]));
      var select = el("select", {
        class: "sel",
        title: "年份窗口（落成 `created_at` 的区间条件；两端都在这里改）"
      });
      for (var year = yearLow; year <= yearHigh; year += 1) {
        var option = el("option", { value: String(year) }, String(year));
        if (String(add[pair[0]]) === String(year)) option.setAttribute("selected", "");
        select.append(option);
      }
      select.addEventListener("change", function (event) {
        add[pair[0]] = event.target.value ? Number(event.target.value) : null;
        refresh();
      });
      kindsLine.append(select);
    });
    pane.append(kindsLine);

    var found = (state.data || {}).search || null;
    var statLine = el("div", { class: "frow", style: "margin-top:11px" });
    var stat = el("span", { class: "mini" }, "命中 ");
    stat.append(el("b", {}, found ? fmt(found.matched) : "—"));
    stat.append(document.createTextNode(" 条 · 区里已有 "));
    stat.append(el("b", {}, found ? fmt(found.in_zone) : "—"));
    stat.append(document.createTextNode(" 条"));
    statLine.append(stat);
    var all = el("button", { class: "btn lite", style: "margin-left:auto" }, "全加入");
    all.addEventListener("click", function () {
      ((found || {}).rows || []).forEach(function (row) {
        cartAdd(row.kind, row.src_id, text(row.title) || String(row.src_id));
      });
    });
    statLine.append(all);
    pane.append(statLine);

    var list = el("div", { class: "addlist", style: "margin-top:7px" });
    var rows = (found || {}).rows || [];
    if (!rows.length) {
      var empty = el("div", { class: "arow" });
      empty.append(el("span", {}, null));
      empty.append(el("span", { class: "mini" }, state.add.q
        ? "没有命中（`body_text contains` 只在正文里找）" : "打一句话再回车"));
      list.append(empty);
    }
    rows.forEach(function (row) {
      var node = el("div", { class: "arow", title: "点一下：进右边的待签收" });
      var id = String(row.kind) + ":" + String(row.src_id);
      var cb = el("span", { class: "cb" + (cartHas(id) ? " on" : "") });
      node.append(cb);
      node.append(el("span", { class: "kind " + kindMeta(row.kind).cls },
        kindMeta(row.kind).label));
      node.append(el("span", { class: "ttl2" }, text(row.title) || ("#" + row.src_id)));
      node.append(el("span", { class: "au" }, authorLabel(row.author_id)));
      node.append(el("span", { class: "yr" }, text(row.year) || "—"));
      node.append(el("span", { class: "inzone" }, row.in_zone ? "已在区里" : ""));
      node.addEventListener("click", function () {
        if (cartHas(id)) cartDel(id);
        else cartAdd(row.kind, row.src_id, text(row.title) || String(row.src_id));
      });
      list.append(node);
    });
    pane.append(list);
    if (found && found.command) {
      pane.append(el("div", { class: "mini", style: "margin-top:9px;color:var(--ws-faint)" },
        found.command));
    }
    return pane;
  }

  /** 搜索 · 人 / 问题：整块换成**内嵌的选择器**（点一行直接进待签收）。 */
  function searchPickedPane(pane) {
    var wrap = el("div", { class: "pk-inline" });
    if (state.add.tab === "question") {
      var questions = (((state.data || {}).questions || {}).rows) || [];
      if (!questions.length) wrap.append(el("div", { class: "pk-none" }, "这个区里还没有问题行"));
      questions.forEach(function (row) {
        var node = el("div", { class: "pk-row q" });
        node.append(el("span", { class: "nm" }, text(row.title) || ("#" + row.src_id)));
        node.append(el("span", { class: "mt" }, fmt(row.count) + " 条"));
        node.append(el("span", { class: "mt" }, ""));
        var flag = el("span", { class: "en" });
        flag.append(el("span", { class: "inzone" }, "已在区里"));
        node.append(flag);
        node.addEventListener("click", function () {
          cartAdd("question", row.src_id, text(row.title) || String(row.src_id));
        });
        wrap.append(node);
      });
    } else {
      var people = (((state.data || {}).people || {}).rows) || [];
      people.forEach(function (row) {
        var node = el("div", { class: "pk-row" });
        node.append(el("span", { class: "nm" }, text(row.name) || String(row.src_id).slice(0, 8)));
        node.append(el("span", { class: "tk" }, text(row.url_token) || "—"));
        node.append(el("span", { class: "mt" }, fmt(row.rows_in_zone) + " 条在区里"));
        var flag = el("span", { class: "en" });
        flag.append(el("span", { class: "inzone" }, "已在区里"));
        node.append(flag);
        node.addEventListener("click", function () {
          cartAdd("user", row.src_id, text(row.name) || String(row.src_id).slice(0, 8));
        });
        wrap.append(node);
      });
      if (!people.length) wrap.append(el("div", { class: "pk-none" }, "这个区里还没有人"));
    }
    pane.append(wrap);
    pane.append(el("div", { class: "frow", style: "margin-top:9px" },
      "点一行就进右边的待签收，不用再点「加」"));
    return pane;
  }

  function parseEntries(body) {
    var lines = String(body || "").split("\n").map(function (line) { return line.trim(); })
      .filter(Boolean);
    var entries = [];
    for (var i = 0; i < lines.length; i++) {
      var parts = lines[i].split(/[\s,]+/).filter(Boolean);
      if (parts.length < 2) {
        return { ok: false, error: "第 " + (i + 1) + " 行认不出来：要 `<kind> <src_id>`", entries: [] };
      }
      entries.push(parts[0] + " " + parts[1]);
    }
    if (!entries.length) return { ok: false, error: "还没有内容", entries: [] };
    return { ok: true, entries: entries };
  }

  function pickerNode() {
    if (!state.picker) return null;
    var picker = state.picker;
    var host = el("div", { class: "pkhost", id: "pkhost" });
    var overlay = el("div", { class: "pk-overlay" });
    var panel = el("div", { class: "pk" });
    var head = el("div", { class: "pk-h" });
    head.append(el("b", {}, picker.kind === "question" ? "找问题" : "找人"));
    head.append(el("span", { class: "pk-hint" },
      picker.kind === "question" ? "`question_id in […]`" : "作者 / 关系起点"));
    var close = el("span", { class: "x", title: "关掉（Esc）" }, "✕");
    close.addEventListener("click", function () { state.picker = null; paint(); });
    head.append(close);
    panel.append(head);
    var search = el("div", { class: "pk-q" });
    var input = el("input", { placeholder: "过滤：名字 / url_token / 编号" });
    input.value = picker.q || "";
    input.addEventListener("input", function (event) {
      state.picker.q = event.target.value;
      paint();
      var next = document.querySelector(".pk-q input");
      if (next) { next.focus(); next.setSelectionRange(next.value.length, next.value.length); }
    });
    search.append(input);
    panel.append(search);

    var list = el("div", { class: "pk-list" });
    var rows = pickerRows(picker);
    if (!rows.length) list.append(el("div", { class: "pk-none" }, "没有对得上的"));
    rows.slice(0, 80).forEach(function (row) {
      var node = el("div", {
        class: "pk-row" + (picker.kind === "question" ? " q" : ""),
        title: text(row.token) || String(row.value)
      });
      var name = el("div", { class: "nm" });
      name.append(el("b", {}, text(row.name)));
      node.append(name);
      /* 稿子 `.pk-row` 是**四格**：名字 / 主页段 / 概况 / 是否在区里。 */
      node.append(el("span", { class: picker.kind === "question" ? "mt" : "tk" },
        picker.kind === "question" ? text(row.meta) : ("@" + (text(row.token) || "—"))));
      node.append(el("span", { class: "mt" }, picker.kind === "question"
        ? (text(row.at) || "—") : text(row.meta)));
      var flag = el("span", { class: "en" });
      flag.append(el("span", { class: row.inZone ? "inzone" : "proj" },
        row.inZone ? "已在区里" : "+ 投影"));
      node.append(flag);
      node.addEventListener("click", function () { pickOne(picker, row); });
      list.append(node);
    });
    panel.append(list);

    var foot = el("div", { class: "pk-foot" });
    /* 稿子 `pkFootHTML`：按 <哪一列> 排序 + 源里几个 / 匹配几个。
       这一屏的排序键只有服务端给的那几列，所以选择器里只画**真能排**的那两档。 */
    foot.append(el("span", { class: "mini" }, "按"));
    var sortSelect = el("select", { class: "sel" });
    [["zone", "区里的条数"], ["name", "昵称 / 编号"]].forEach(function (pair) {
      var option = el("option", { value: pair[0] }, pair[1]);
      if ((picker.sort || "zone") === pair[0]) option.setAttribute("selected", "");
      sortSelect.append(option);
    });
    sortSelect.addEventListener("change", function (event) {
      state.picker.sort = event.target.value;
      paint();
    });
    foot.append(sortSelect);
    foot.append(el("span", { class: "mini" }, "排序"));
    foot.append(el("span", { class: "sp" },
      fmt(rows.length) + (picker.kind === "question" ? " 个问题" : " 人") + " · "
      + fmt(rows.length) + " 个匹配"));
    panel.append(foot);
    overlay.append(panel);
    host.append(overlay);
    return host;
  }

  function pickerRows(picker) {
    var q = String(picker.q || "").toLowerCase();
    var out = [];
    if (picker.kind === "question") {
      var questions = (((state.data || {}).questions || {}).rows) || [];
      questions.forEach(function (row) {
        var title = text(row.title) || ("#" + row.src_id);
        if (q && (title.toLowerCase().indexOf(q) < 0 && String(row.src_id).indexOf(q) < 0)) return;
        out.push({
          value: String(row.src_id), name: title.slice(0, 40) || ("#" + row.src_id),
          token: String(row.src_id), meta: fmt(row.count) + " 条", at: "",
          inZone: true
        });
      });
    } else {
      var people = (((state.data || {}).people || {}).rows) || [];
      people.forEach(function (row) {
        var name = text(row.name) || ("（库里没有这条用户）" + String(row.src_id).slice(0, 8));
        var token = text(row.url_token);
        if (q && (name.toLowerCase().indexOf(q) < 0 && token.toLowerCase().indexOf(q) < 0
            && String(row.src_id).indexOf(q) < 0)) return;
        out.push({
          value: String(row.src_id), token: token, name: name,
          meta: fmt(row.rows_in_zone) + " 条在区里"
            + (Number(row.is_org) === 1 ? " · 机构" : ""),
          inZone: Number(row.rows_in_zone || 0) > 0
        });
      });
    }
    if ((picker.sort || "zone") === "name") {
      out.sort(function (left, right) { return String(left.name).localeCompare(String(right.name), "zh"); });
    }
    return out;
  }

  function pickOne(picker, row) {
    if (picker.act === "relstart") {
      var rel = rowById(picker.rowId) || relRow();
      if (rel) {
        rel.seed = row.token;
        rel.seedToken = row.token;
        rel.seedName = row.name;
      }
      state.picker = null;
      refresh();
      return;
    }
    var target = rowById(picker.rowId);
    if (target) {
      if (!target.vals) target.vals = [];
      if (target.vals.indexOf(row.value) < 0) target.vals.push(row.value);
    }
    state.picker = null;
    refresh();
  }

  function tipNode() {
    if (!state.tip) return null;
    var tip = el("div", { class: "tip", id: "tip" });
    tip.setAttribute("style", "left:" + Math.round(state.tip.x) + "px;top:"
      + Math.round(state.tip.y) + "px");
    tip.append(el("b", {}, state.tip.title));
    if (state.tip.sub) tip.append(el("span", {}, state.tip.sub));
    return tip;
  }

  /** 悬停提示：任何带 `data-tip` 的节点都能浮起 `.tip`，移开就收。
   *
   *  只在**提示真的变了**的时候重绘（否则 `mouseover` → 重绘 → 新节点再 `mouseover`
   *  会自激成一个死循环）。Esc 也先收它（浮层由浅到深逐层退）。 */
  function attachTips() {
    if (attachTips.done) return;
    attachTips.done = true;
    document.addEventListener("mouseover", function (event) {
      var node = event.target && event.target.closest ? event.target.closest("[data-tip]") : null;
      if (!node) return;
      var title = node.getAttribute("data-tip") || "";
      var sub = node.getAttribute("data-tipsub") || "";
      if (!title) return;
      if (state.tip && state.tip.title === title && state.tip.sub === sub) return;
      var rect = node.getBoundingClientRect();
      state.tip = { title: title, sub: sub, x: rect.left, y: rect.bottom + 6 };
      if (document.getElementById("ws-screen")) paint();
    });
    document.addEventListener("mouseout", function (event) {
      var node = event.target && event.target.closest ? event.target.closest("[data-tip]") : null;
      if (!node || !state.tip) return;
      state.tip = null;
      if (document.getElementById("ws-screen")) paint();
    });
  }

  /* ============================================================ 15 · 组装与重绘 */

  function build() {
    /* **别的屏留下的全局浮层要清掉**：内容页（`reader.js`）的抽屉是挂在 `body` 上的
       `#drawer`，它 `position:fixed` 盖在整屏上，会把这一屏的点击**全吃掉**——
       实测：点一行 →「去完整页」→ 浏览器后退回区屏，那个 `#drawer` 还在，
       于是这一屏上连抽屉的 ✕ 都点不动（Playwright 报 "subtree intercepts pointer events"）。
       这一屏自己的抽屉是 `#ws-drawer`，所以 `#drawer` 一定不是这一屏的。 */
    var stale = document.getElementById("drawer");
    if (stale && stale.parentNode) stale.parentNode.removeChild(stale);
    var root = el("div", { class: "ws-screen shell", id: "ws-screen" });
    root.append(topbar());
    root.append(phead());
    var band2 = bandEl();
    if (band2) root.append(band2);
    root.append(progressEl());
    root.append(toolbar());
    if (state.panelOpen) root.append(qpanel());
    var body = el("div", { class: "body" });
    if (state.panelOpen || true) body.append(railNode());
    body.append(resNode());
    var drawer = drawerNode();
    if (drawer) body.append(drawer);
    root.append(body);
    var note = el("div", { class: "note" });
    note.append(el("b", {}, "这一屏是可点的。"));
    note.append(document.createTextNode("条件（字段 / 关系 / 语义 / 或组 / 混合）、算（分组 / 聚类"
      + " / 月桶）、视图（表 / 分布 / 关系 / 时间）、左栏分面、行选中、批量移出、加东西、"
      + "检查更新、抽屉，都接着同一个状态。"));
    root.append(note);
    var modal = modalNode();
    if (modal) root.append(modal);
    if (state.xio && state.xio.stage === "menu") {
      xioMenuNode().forEach(function (node) { root.append(node); });
    }
    if (state.xio && state.xio.stage === "dialog") root.append(xioDialogNode());
    var picker = pickerNode();
    if (picker) root.append(picker);
    var tip = tipNode();
    if (tip) root.append(tip);
    return root;
  }

  /** 重绘：**不可重入**。
   *
   *  `replaceChildren` 拆掉获得焦点的输入框时，浏览器会同步派发 `blur` / `change`，
   *  那些处理器可能又调 `paint()`；连着调两次 `replaceChildren` 会抛
   *  「The node to be removed is no longer a child of this node」，于是 `state.busy`
   *  停在 1、加载条永远亮着（这就是"再点关不掉"的另一种长相）。
   *  所以：正在重绘时进来的重绘直接丢掉——外层那次画的就是最新状态。
   */
  var painting = false;

  function paint() {
    if (!ctxRef || painting) return;
    /* **重画就撤销上膛**：整棵 DOM 会被换掉，旧按钮连同它的「再点一次确认」文案
       一起消失。留着 `arming` 会让下一次点新按钮先"撤销"一个已经不在屏幕上的东西，
       更糟的是文案看起来没上膛、其实状态里还压着一次确认。 */
    disarmArming();
    /* **唯一的 DOM 写入口**：过期代际不许重画（屏幕上这一屏已经是别人的了）。
       `app.js` 有兜底重画（`track` + `repaintCurrent`），这里查是为了不闪、
       也为了不把上一代的读数画到别人的屏上。 */
    if (!stillCurrent()) return;
    painting = true;
    var keep = 0;
    var res = document.getElementById("res");
    if (res) keep = res.scrollTop;
    try {
      ctxRef.app.replaceChildren(build());
      var next = document.getElementById("res");
      if (next) next.scrollTop = keep;
      attachTips();
    } finally {
      painting = false;
    }
  }

  /* ============================================================ 16 · 键盘（Esc 逐层退） */

  function onKey(event) {
    if (event.key !== "Escape") return;
    if (state.tip) { state.tip = null; paint(); return; }
    if (state.xio) { state.xio = null; paint(); return; }
    if (state.clSel) { state.clSel = null; paint(); return; }
    if (state.picker) { state.picker = null; paint(); return; }
    if (state.modal) { state.modal = null; paint(); return; }
    if (state.drawer) { state.drawer = null; paint(); return; }
    if (state.topZones) { state.topZones = false; paint(); return; }
    if (state.zoneMenu || state.naming) { state.zoneMenu = false; state.naming = false; paint(); }
  }

  /* ============================================================ 17 · 屏接口 */

  function render(data, context) {
    ctxRef = context || window.SCREEN_CTX;
    if (data) {
      state.data = data;
      state.wsId = data.ws_id || state.wsId;
      state.ready = true;
      adopt(data);
    }
    return build();
  }

  async function load(path, paramsIn, mine) {
    /* **代际号**：`app.js` 的 `external.load(path, params, mine)` 把这一代的号传进来。
       过期的那一代不许改地址栏（见 `stillCurrent`），也不该在 `await` 之后白跑命令。 */
    myGeneration = mine === undefined ? null : mine;
    ctxRef = window.SCREEN_CTX;
    var match = String(path || "").match(/^#\/workspace\/([^/?]+)/);
    state.wsId = match ? decodeURIComponent(match[1]) : (state.wsId || "main");
    var query = paramsIn || {};
    /* 换一次取数就把"上一份载荷上"的东西清掉：条件行指向的是**这份** rows。 */
    state.rows = [];
    state.orGrp = null;
    state.hybrid = null;
    state.extra = [];
    state.yearPick = null;
    state.authorPicks = [];
    state.clusterPick = null;
    state.rawWhere = query.where ? String(query.where) : "";
    /* 地址里有 `kind=` 就照它；**没有就按稿子的开屏**（`state.classes` 初值
       `['answer','article']`，L1400）+ 本库的第一类。地址里 `kind=` 为空串是表达不出来的，
       所以"空 = 六类全要"只在页面里把 chip 全点掉时才出现。 */
    state.classes = query.kind
      ? String(query.kind).split(",").filter(Boolean)
      : DEFAULT_CLASSES.slice();
    state.compute = query.cluster ? "cluster" : query.group ? (query.group === "month" ? "month" : "group") : "none";
    state.applied = state.compute;
    if (query.group && query.group !== "month") state.groupBy = query.group;
    if (query.measure) state.measure = query.measure;
    if (query.similarity) state.similarity = Number(query.similarity);
    state.sel = {};
    state.selOrder = [];
    state.drawer = null;
    state.modal = null;
    state.picker = null;
    state.band = null;
    if (query.similar) {
      /* 地址里的 `simthr` 就是那一格滑块的读数（`--statement` 没有阈值开关，
         服务端把它落成"TOP 窗口内按 score 筛"）。地址里没有就退回 0.70。 */
      var thr = query.simthr === undefined || query.simthr === "" ? 0.70 : Number(query.simthr);
      state.rows.push({ id: "c1", t: "sem", seed: String(query.similar),
        thr: isFinite(thr) ? thr : 0.70, k: 10 });
    }
    if (query.seed) {
      state.rows.push({
        id: "c2", t: "rel", seed: String(query.seed), seedName: null,
        hops: Number(query.hops || 2), dir: query.dir || "out",
        /* 地址里有 `seed`：这一条已经是"展开过"的（`params()` 只在展开后才发 seed），
           所以回到页面上它也该是展开态，否则地址与页面说的不是同一件事。 */
        expanded: true
      });
    }
    if (String(query.hybrid || "") === "1") {
      /* **混合模板要按三条行重建**（稿子 `mkHybrid` 的三段），不是一块 `state.hybrid`：
         否则刷新一次地址就只剩一条"混合"标记，页面上却没有任何一条可编辑的行。 */
      state.hybrid = { order: query.order || "auto" };
      rowSeq += 1;
      state.rows.push({ id: "c" + rowSeq, t: "rel", seed: query.seed || null,
        seedToken: query.follower || null, seedName: null, hops: 1,
        dir: query.dir || "out", expanded: true, hz: "graph" });
      rowSeq += 1;
      state.rows.push({ id: "c" + rowSeq, t: "field", column: "voteup_count", op: "between",
        vals: [], v: "1",
        a: query.voteup === undefined || query.voteup === null ? "" : String(query.voteup),
        b: "", from: "", to: "", hz: "vote" });
      rowSeq += 1;
      state.rows.push({ id: "c" + rowSeq, t: "sem", seed: query.query || "",
        thr: 0.70, k: Number(query.k || 200), hz: "vec" });
      state.rawWhere = "";
    }
    state.lastParams = null;   /* 新的一次装载：整份载荷都要（没有 `only=`） */
    document.addEventListener("keydown", onKey, { once: false });
    ctxRef.app.replaceChildren(ctxRef.el("p", { class: "loading" }, "读数中…"));
    await refresh(true);
  }

  /* 悬停提示：`.chip` / `.facet` 的 title 已经有原文，`.tip` 只用于"这条数怎么来的"。
     移开就收：`mouseout` 在节点被重绘换掉时不一定会到，所以 `mousemove` 里再兜一次
     「指针底下没有 `[data-tip]` 就收掉」——否则提示会一直挂在屏幕上（"关不掉"）。 */
  document.addEventListener("mousemove", function (event) {
    if (!state.tip) return;
    var node = event.target && event.target.closest
      ? event.target.closest("[data-tip]") : null;
    if (node) return;
    state.tip = null;
    if (document.getElementById("ws-screen")) paint();
  });

  window.SCREENS = window.SCREENS || {};
  window.SCREENS["#/workspace"] = {
    render: render,
    load: load,
    css: "workspace",
    state: state
  };
})();

