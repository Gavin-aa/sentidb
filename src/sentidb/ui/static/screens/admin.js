/* admin 屏（库的管理）—— 稿子：docs/design/mockups/24-screen-admin-v3.html

   ## 这一屏只做三件事（与 mainlib / workspace 同一个做法）

   1. **摆载荷**：每个数字都来自 `GET /api/admin`（`views.admin()`），页面自己不 query、
      也不算统计量。`views.admin` 背后是 8 条 `mm-* --json`：
       `mm-account --list --status` / `mm-audit` / `mm-quota` / `mm-verify` /
       `mm-stats --stale` / `mm-batch --list` / `mm-request --list` / `mm-info`。
   2. **照稿子摆块**：`adminrail`（左导航**五组**）+ `vhead` + 每一组自己的块
      （`filters` / `fw` / `batchbar` / `tbl` / `st` / `batchcard` / `blk` / `blkh` /
      `rd3` / `rd` / `concl` / `readings` / `tabs` / `tab` / `tabcap` / `quota` /
      `book` / `receipt` / `rcline` / `listfoot` / `note` / `plink` / `ovl*`）。
      类名照抄稿子；`scripts/mockup_diff.py` 逐值比对，缺块 0 / 值不一致 0。
      稿子的页面顶栏 `.topbar` **也照画**（`L339-345`，42px）；全站那层壳由
      `admin.css` 的 `html:has(.admin-screen)` 收起来，屏幕上只有稿子那一条。
      （一开始我按"再画一条就是两条页头"跳过了它——那是错判：没核对稿子的 markup。）
   3. **做不了的说清为什么**：`payload.disabled[]` 每一条都带 `reason`（一条真实缺口）。
      这一屏的三条各归各位：`role_change` → 记账·账号，`last_checkup` → 维护，
      `crawl_status` → 写库·扩容。**不自己编原因**，也不把做不到的画成可用。

   ## 五组各读哪条命令（稿子 `NAV = gate/write/maint/ledger/danger`）

   | 组 | 命令 | 载荷字段 |
   |---|---|---|
   | 守门（= 审批队列） | `mm-request --list --json` + `--approve <id>` / `--reject <id> --note` / `--approve --ids` / `--approve --all-pending` | `requests.items[]` / `requests.counts` |
   | 写库 | `mm-batch --list --json` / `mm-crawl --status` / `mm-status --ids` / `mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete` | `batch.by_state` / `batch.rows[]` / 预检 `rows` |
   | 维护 | `mm-verify --json` / `mm-stats --stale --json` / `mm-info --json` / `mm-snapshot` / `mm-restore` | `verify.*` / `stale.buckets[]` / `defects` |
   | 记账 | `mm-audit --json`（含 `outcome`）/ `mm-quota --json` / `mm-account --list --status` | `audit.rows[]` / `quota.*` / `accounts.items[]` |
   | 危险区 | `mm-account --remove` / `mm-workspace --delete` | `accounts.items[]` / `workspaces.items[]` |

   **「审批」不是一组**：稿子里它只是最近批次的记录类型 `kind`，内容住在守门的申请队列里。
   账号表在记账 · 账号那一页（`tabs` 的第三片），状态列读 `items[].status`
   （active / disabled / readonly）——这条读口是 `--list --status --json` 补上之后才有的。

   危险区的**区清单来自本屏载荷** `workspaces.items[]`（非 main、只含自己可见的区）。
   清单为空 ⇒ 退回"填区 id"，不画一个空下拉。

   ## 三条硬的

   * **确认走弹层，不是 `confirm()`**（项目无 alert）：稿子的 `.ovl`（`24:1483-1534`）。
     改盘四样（`mm-rebuild` / `mm-compact` / `mm-snapshot` / `mm-restore`）点一次开弹层、
     弹层里再点才发。**服务端也校验**：`POST /api/admin/action` 缺 `confirm: true`
     直接退 3（`server.py` 的 `ADMIN_WRITE_ACTIONS`），所以发出去的 body 一定带它。
     **`--dry-run` 不豁免**：它不写盘，但它会说清"会发生什么"，那也是信息。
   * **危险区是三次确认**（不可逆，比改盘更严）：敲出被删对象的准确名字 → 逐字相等才点亮
     红按钮（点它算第二道）→ 再点一层「确定吗」→ 才发。请求带 `confirm` + `confirm_name`。
     **服务端不认前端传的名字**：它自己跑 `mm-account --list` / `mm-workspace --list`
     再逐字比，对不上退 3 并回显"你写的 X，实际是 Y"；两条动作都在 admin 门内
     （`server.py` 的 `ADMIN_DELETE_ACTIONS`，判据是 `mm-account --list` 退 0）。
   * **`mm-crawl --start` 会弹一个独立的命令行窗口**：它不在这个页面里执行，
     页面不会卡住，但也没有进度条。写库 · 扩容那一页把这件事写在最上面
     （文案原文也来自载荷的 `notes.crawl`）。
   * **全部走 `--json`**：这一屏没有一处正则解析人类表格；`mm-crawl --status`
     没有 `--json` ⇒ 那一个读数**不做**（`disabled.crawl_status` 写了原因）。

   ## 新增账号 / 改口令：口令不进这个页面

   `mm-account --add` 的口令只认 `--password` 或环境变量 `SENTIDB_PASSWORD`（**没有 stdin
   交互**）；页面代填就得让服务端把口令塞进子进程 argv 或环境 —— 那正是 `server.py`
   拒绝 `--passwd` 的同一个理由。所以这两条都**只给可复制的命令 + 说明**，不做口令输入框。

   ## 批量上限

   `views.admin` 的 `limits` 来自 `mm-quota`，只有三个配额阈值（`quota.cmd.per_day` /
   `quota.cmd.per_month` / `quota.bytes.per_day`），**没有** `bulk_max`；`views.workspace`
   那条 `limits.bulk_max` 在这一屏的载荷里不存在 ⇒ 这一屏**不显示、也不写死**批量上限
   （配额阈值照样按载荷原样列出，key 与值都不手抄）。
*/
(function () {
  "use strict";

  /* ============================================================ 常量 */

  /*: 左导航的**五组**（照稿子的 `NAV`：`['gate','write','maint','ledger','danger']`）。
     稿子 `navHTML` 里 `rail-h` 写死「五组」，**危险区就是第五组**——不另起一段、
     不加 `.rail-sep`、不画成红的。「审批」在稿子里**不是一组**：它是记录类型
     `RECENT.kind`，内容住在守门（申请队列）。 */
  var VIEWS = [
    { k: "gate", label: "守门" },
    { k: "write", label: "写库" },
    { k: "maint", label: "维护" },
    { k: "ledger", label: "记账" },
    { k: "danger", label: "危险区" }
  ];

  /*: 每组的标题 / 一句说明 / 这一组的数字来自哪条命令（写在 `.vhead-r`）。 */
  var HEADS = {
    gate: ["守门",
      "进来的东西先在这儿排队。批准要真抓一次，驳回要写一句理由。",
      "mm-request --list --json"],
    write: ["写库",
      "扩容是抓新的，处理是对已有的动手。处理先预检再动手；三颗动作第二下才真写库。",
      "mm-batch --list · mm-status --ids · mm-corpus-*"],
    maint: ["维护",
      "体检、整理、备份。三样都不碰内容本身。改盘的两样要弹层确认。",
      "mm-verify --json · mm-stats --stale --json · mm-info --json"],
    ledger: ["记账",
      "谁做了什么、今天还剩多少、有哪几个账号。这一页只读。",
      "mm-audit --json · mm-quota --json"],
    danger: ["危险区",
      "删的两样没有撤销（新建区在上面：加一条，建错了删掉就是）。"
      + "删内容不在这儿——它是可恢复的，在写库 · 处理里。",
      "mm-workspace --create / --delete · mm-account --remove"]
  };

  /*: 载荷里的 `kind` → 徽标文案与配色类。**类只有外观**，kind 本身来自载荷。 */
  var KIND_META = {
    answer: { label: "回答", cls: "a" },
    article: { label: "文章", cls: "b" },
    idea: { label: "想法", cls: "c" },
    question: { label: "问题", cls: "d" },
    comment: { label: "评论", cls: "e" },
    user: { label: "用户", cls: "e" },
    url: { label: "链接", cls: "e" }
  };

  /*: 审计的 `outcome`（T-21 之后读口就有这一列）→ 徽标类与中文；取值 ok / failed / rejected。 */
  var OUTCOME_META = {
    ok: { cls: "approved", label: "成功" },
    failed: { cls: "failed", label: "失败" },
    rejected: { cls: "rejected", label: "拒绝" }
  };

  /*: 批次的 `state`（`appdb.BATCH_STATES` 五值）→ 文案与徽标类。
     `interrupted` 与 `failed` **分开**：前者是"被打断"，后者是"做失败了"。 */
  var BATCH_STATE = {
    running: { cls: "busy", label: "进行中" },
    done: { cls: "approved", label: "完成" },
    partial: { cls: "pending", label: "部分完成" },
    failed: { cls: "failed", label: "做失败" },
    interrupted: { cls: "interrupted", label: "被打断" }
  };

  /*: `interrupted_reason` 的三个值（`appdb.finish_batch` 的注释）：三件事，不是一件事。 */
  var INTERRUPTED = {
    user: "用户叫停",
    killed: "被硬杀",
    crash: "心跳停了（崩溃）"
  };

  /*: 申请的 `state`：`views.admin` 只放 pending / approved（后者是可续跑的中间态）。 */
  var REQUEST_STATE = {
    pending: { cls: "pending", label: "待批" },
    approved: { cls: "approved", label: "已批" },
    rejected: { cls: "rejected", label: "已拒" },
    failed: { cls: "failed", label: "失败" },
    done: { cls: "approved", label: "已完成" }
  };

  /*: `disabled[]` 里已经各自归位的那三条（其余若有新的，落到「这一屏做不到的」尾巴）。 */
  var PLACED_DISABLED = { role_change: true, last_checkup: true, crawl_status: true };

  /*: 页底说明（稿子的 `<div class="note">`）。稿子里"快照不能恢复"那一句已经不成立
     （`mm-restore` 有命令、服务端也有动作），所以这里改写成事实。 */
  var NOTE_PARAGRAPHS = [
    "**五组**是五个并列的住处，不是同一件事的五种看法：守门看人、记账看账、维护看盘、"
      + "写库看批次、审批看队列。所以用左导航，不用一条滚到底的长页。",
    "**日志在控制台，状态在界面。**长任务是一个进程，不是一次请求：`mm-crawl --start` 会弹一个"
      + "独立的命令行窗口，这个页面只回答「还在跑吗」，每一条请求都在那个窗口里。",
    "**做不了的按钮灰着、并写明原因。**原因是载荷 `disabled[].reason` 里的一条真实缺口，"
      + "这一屏不自己编——编出来的原因会把下一个人指到错的方向。",
    "**审批看不到内容正文**：申请的对象恰恰是库里还没有的东西，载荷只给申请人账号 id、"
      + "类型、申请人写的标题、目标区与 `task_key`。要判断就去平台上点开它。",
    "**改盘四样共用一道门。**点一次开弹层，弹层里再点才发；发出去的请求还要带 "
      + "`confirm`，缺了服务端直接拒（页面上的二次确认只是让它别误触）。"
  ];

  /* ============================================================ 状态 */

  var state = {
    view: "gate",
    data: null,
    tab: { write: "batch", ledger: "audit" },
    /*: 守门的筛选片照稿子是**四种状态**（待批 / 已批 / 已拒 / 失败），默认待批。 */
    filter: { gate: "pending" },
    /*: 勾选过的申请 id → true（批量批准 / 批量驳回用）。 */
    sel: {},
    /*: 快照 / 恢复的输入：稿子 `24:1033` 的备份块。恢复要 `--from` 与 `--to` 两个目录，
       外加三个开关（`--force` / `--no-rebuild` / `--dry-run`）——照 `mm-restore` 的真实参数。 */
    target: {
      snapshot: "",
      restoreFrom: "",
      restoreTo: "",
      force: false,
      noRebuild: false,
      dryRun: false
    },
    armed: null,          // 旧"上膛"态的 key（已由弹层取代；保留字段避免旧调用炸）
    busy: {},             // 正在跑的动作 key
    band: null,           // {text, error}
    lastError: null,
    /*: 记账·账号的「新增账号」命令块是否展开。 */
    addOpen: false,
    /*: 确认弹层（稿子的 `.ovl`）。`null` = 关着。
       `onOk(value)` 返回 `false` 表示"不关"（比如驳回没写理由）。 */
    modal: null,
    /*: 批量动作的收条（稿子的 `.gatebatch`）：{id, n, ok, bad} 或 null。 */
    gateRec: null,
    /*: 危险区的三次确认：`<t>Name` 是输入框里敲的那一遍（发请求时作 `confirm_name`）。
       稿子的门是「敲出准确名字 → 按钮点亮 → 弹层再确认」三道，服务端再自查一遍名字。 */
    danger: {
      acct: "", acctName: "", acctReceipt: "",
      zone: "", zoneName: "", zoneReceipt: "",
      /*: 新建区那一格的输入（不在这里发命令，见 `runCreate`）。 */
      newZone: ""
    },
    /*: 写库 · 处理：名单框 → 预检 → 三颗动作。
        `rows` = 预检结果（`null` = 还没预检）；`checked` = **被预检的那一版名单**
        （名单一改 `text !== checked`，三颗动作立刻熄）；`ok` = 预检命令全过
        （有一组被命令拒绝就 false，三颗都不亮）；`counts` 是服务端按行算的那组数。 */
    proc: {
      text: "", checked: "", rows: null, counts: null, ok: false,
      error: null, receipt: null
    },
    /*: 写库 · 扩容的作业表单（稿子 `24` L892-936）。**七格全是真控件**，逐格对上
       `mm-crawl` 的真参数：seed → `--seed`（可多次给、逗号分隔）、limit → `--limit`、
       maxRequests → `--max-requests`、expandQuestion → `--expand-question`、
       expandFollow → `--expand-follow`、hops → `--hops`（只跟 `--expand-follow` 走）、
       withComments → `--with-comments`。 */
    crawl: {
      seed: "", limit: "0", maxRequests: "", expandQuestion: false,
      expandFollow: false, hops: "2", withComments: false
    }
  };

  var ctxRef = null;

  /* ============================================================ 小工具 */

  function ctx() { return ctxRef || window.SCREEN_CTX; }
  function el(tag, attrs, text) { return ctx().el(tag, attrs, text); }
  function fmt(value) { return ctx().fmt(value); }
  function text(value) {
    return value === null || value === undefined ? "—" : String(value);
  }
  function data() { return state.data || {}; }

  function entryValue(input) {
    return input && input.value !== undefined ? String(input.value) : "";
  }

  function disabledEntry(key) {
    var list = data().disabled || [];
    for (var i = 0; i < list.length; i += 1) {
      if (list[i] && list[i].key === key) return list[i];
    }
    return null;
  }

  /** `ctx.disabledNotice` 是 README 里写明的公共工具；app.js 这一版还没导出它，
   *  所以退到同一个形状（disabled 按钮 + title + 页面里看得见的一句），
   *  **不是**自己编一套语义、更不编 reason。 */
  function notice(entry) {
    if (!entry) return el("span", { class: "mnote" }, "—");
    if (typeof ctx().disabledNotice === "function") return ctx().disabledNotice(entry);
    var wrap = el("span", { class: "dacts" });
    wrap.append(el("button", { class: "btn sm lite", disabled: true, title: entry.reason },
      entry.label));
    wrap.append(el("span", { class: "mnote" }, entry.reason));
    return wrap;
  }

  function kindMeta(kind) {
    return KIND_META[String(kind)] || { label: String(kind || "内容"), cls: "" };
  }

  function kindBadge(kind) {
    var meta = kindMeta(kind);
    return el("span", { class: "kind " + meta.cls, title: "kind = " + text(kind) }, meta.label);
  }

  function batchStateMeta(value) {
    return BATCH_STATE[String(value)] || { cls: "", label: text(value) };
  }

  function requestStateMeta(value) {
    return REQUEST_STATE[String(value)] || { cls: "", label: text(value) };
  }

  function outcomeMeta(value) {
    return OUTCOME_META[String(value)] || { cls: "", label: text(value) };
  }

  function setBand(message, bad) {
    state.band = { text: String(message), error: Boolean(bad) };
  }

  function headBlock(title, cap) {
    var head = el("div", { class: "blkh" });
    head.append(el("b", {}, title));
    head.append(el("span", {}, cap));
    return head;
  }

  function reading(label, value, sub) {
    var cell = el("div", { class: "rd" });
    cell.append(el("span", { class: "rl" }, label));
    cell.append(el("b", {}, value));
    cell.append(el("span", { class: "rs" }, sub));
    return cell;
  }

  function emptyRow(columns, message) {
    var line = el("tr");
    line.append(el("td", {
      colspan: String(columns),
      style: "padding:16px 0;color:var(--faint);font-size:11.5px"
    }, message));
    return line;
  }

  /* ============================================================ 动作（POST /api/admin/action）

   * **一条动作 = 一条真实命令**：`server._admin_action` 不重写命令，只把
   * `(code, stdout, stderr)` 原样交回。所以这里不解析人类表格，也绝不"猜"结果：
   * 读命令（verify / stale / batch-list）成功后直接重取 `/api/admin`（同一条命令，
   * 不另算一遍）；写命令（rebuild / compact / restore / snapshot / approve-all /
   * account-*）成功后同样重取，因为**盘变了，读数就得重新取**。
   */

  async function postAction(payload) {
    var response = await fetch("/api/admin/action", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify(payload || {})
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  function resultText(label, result) {
    var code = result && result.code;
    if (code === 0) {
      /* **成功也要说"做了什么"**：以前这里只回「完成（退出码 0）」，而这几条改盘命令的
         产出全在 stdout 里——`mm-compact` 会出一份「库为什么这么大」的账，`mm-rebuild`
         会说回收了多少旧项。丢掉它，用户点完只看到"完成"而盘上一个字节没变（`mm-compact`
         v1 **目录不会变小**），于是判定"按钮坏了"。这里贴前 3 行、截 240 字。
         JSON 形态（`--json`）不贴：那几行是给机器读的，贴上去只是噪音。 */
      var out = String((result && (result.stdout || "")) || "").trim();
      var head = out.slice(0, 1);
      var lines = out === "" || head === "{" || head === "["
        ? [] : out.split(/\r?\n/).filter(function (line) { return line.trim(); });
      var brief = lines.slice(0, 3).join(" · ");
      if (brief.length > 240) brief = brief.slice(0, 240) + "…";
      return label + "：完成（退出码 " + fmt(code) + "）" + (brief ? " — " + brief : "");
    }
    var detail = result && (result.error || result.stderr);
    return label + "：退出码 " + fmt(code)
      + (detail ? " — " + String(detail).trim() : "");
  }

  /* ============================================================ 反馈层（docs/21 §3）

   * `ctx().feedback` 由 app.js 注入（= `window.FEEDBACK`）；两处都缺席时**所有调用
   * 安全地什么都不做**（`feedback()` 返回 null，调用处先判空）。
   *
   * 判级只抄 `_scratch/ui/design/operations.md` 第 7 节（管理屏），不在这里另发明：
   * * **C** = 改盘 / 不可撤销 → 请求回来后 `fb.result`（确认框今天已有 `.ovl`，不新做；
   *   `commands` 用服务端回显的 argv，前端不拼命令）；
   * * **B** = 改状态但可撤销 / 只读但要一个数 → 回来成功后一句 `fb.toast`（≤30 字），
   *   长读数继续留在 `.band` / `.rcline`；
   * * **A** = 切视图 / 筛选 / 切标签：一个字都不加，加载条已经由 `feedback.js` 全站接管。
   */
  var ACTION_LEVEL = {
    "request-approve": "C", "request-approve-ids": "C",
    "request-reject": "C", "request-reject-ids": "C",
    "approve-all": "C", "crawl-start": "C",
    "corpus-add": "C", "corpus-update": "C", "corpus-delete": "C",
    "rebuild": "C", "compact": "C", "snapshot": "C", "restore": "C",
    "account-remove": "C", "workspace-delete": "C",
    "verify": "B", "batch-list": "B", "corpus-precheck": "B",
    "account-disable": "B", "account-enable": "B"
  };

  /*: toast 一句话，**≤30 汉字**（docs/21 §3.1）；更何况这里每句都在 20 字以内。 */
  var ACTION_TOAST = {
    "verify": "体检完成（不写盘）",
    "batch-list": "批次已刷新",
    "corpus-precheck": "预检完成（不写盘）",
    "account-disable": "账号已停用",
    "account-enable": "账号已启用"
  };

  function feedback() {
    var c = ctx();
    return (c && c.feedback) || window.FEEDBACK || null;
  }

  /** 结果框的正文：原料与 `resultText` 同一份（成功贴 `stdout` 前 2 行、`--json` 不贴；
   *  失败把 `stderr` / `error` 原文带上）。不重新跑命令，也不在前端拼命令。 */
  function resultSummary(label, result, ok) {
    var out = String((result && result.stdout) || "").trim();
    var head = out.slice(0, 1);
    var lines = out === "" || head === "{" || head === "["
      ? [] : out.split(/\r?\n/).filter(function (line) { return line.trim(); });
    var brief = lines.slice(0, 2).join("\n");
    if (ok) return brief || (label + "：完成（退出码 0）");
    var detail = String((result && (result.error || result.stderr)) || "").trim();
    return label + "：退出码 " + fmt(result && result.code) + (detail ? "\n" + detail : "");
  }

  function showResult(title, ok, summary, commands) {
    var fb = feedback();
    if (!fb || typeof fb.result !== "function") return;
    fb.result({
      title: title,
      ok: Boolean(ok),
      text: String(summary || ""),
      commands: Array.isArray(commands) ? commands : []
    });
  }

  function showToast(action, label) {
    var fb = feedback();
    if (!fb || typeof fb.toast !== "function") return;
    var words = ACTION_TOAST[action] || (label + "完成");
    if (words.length > 30) words = words.slice(0, 30);
    fb.toast(words);
  }

  /** 一条动作的反馈收尾：C 级结果框（成功/失败都弹，失败带 stderr）；
   *  B 级成功 toast。A 级与未登记的动作不动。 */
  function settleAction(action, label, result, ok) {
    if (ACTION_LEVEL[action] === "C") {
      showResult(label, ok, resultSummary(label, result, ok), result && result.commands);
    } else if (ok && ACTION_LEVEL[action] === "B") {
      showToast(action, label);
    }
  }

  async function runAction(key, payload, label) {
    if (state.busy[key]) return;
    state.armed = null;
    state.busy[key] = true;
    paint();
    var result = null;
    try {
      result = await postAction(payload);
    } catch (error) {
      result = { code: null, error: error.message };
    }
    state.busy[key] = false;
    var ok = Boolean(result && result.code === 0);
    var action = payload && payload.action;
    setBand(resultText(label, result), !ok);
    /* 结果框 / toast 放在 `refresh()` **之前**：重取要再跑一串读命令，
       结果不该等它；也免得重取失败把已经回来的结果吞掉。 */
    settleAction(action, label, result, ok);
    if (ok) await refresh();
    paint();
  }

  async function refresh() {
    try {
      state.data = await ctx().api("/api/admin");
      state.lastError = null;
    } catch (error) {
      state.lastError = error.message;
    }
  }

  /* ============================================================ 按钮

   * 普通动作按钮：忙时 disabled + 「执行中…」（不是画成能点的假按钮）。
   */
  function actButton(key, cls, label, payload, options) {
    var opts = options || {};
    var busy = Boolean(state.busy[key]);
    var node = el("button", {
      class: "btn " + cls,
      title: busy ? "命令还在跑" : (opts.title || "")
    }, busy ? "执行中…" : label);
    if (busy) { node.disabled = true; return node; }
    node.addEventListener("click", function () { runAction(key, payload, label); });
    return node;
  }

  /** **二次确认**：点一次开弹层（稿子的 `.ovl`），弹层里再点「确定」才发。
   *  不是 `confirm()`（项目无 alert）。`onConfirm` 发出去的 body 一定带 `confirm: true`
   *  ——服务端缺它直接退 3，所以页面上的这一下只是"别误触"，不是安全边界。 */
  function confirmButton(key, label, onConfirm, options) {
    var opts = options || {};
    var busy = Boolean(state.busy[key]);
    var node = el("button", {
      class: "btn " + (opts.cls || (opts.danger === false ? "dark" : "no")),
      title: busy ? "命令还在跑" : (opts.hint || "")
    }, busy ? (opts.busyText || "执行中…") : label);
    if (busy) { node.disabled = true; return node; }
    node.addEventListener("click", function () {
      openModal({
        title: opts.modalTitle || "确定吗",
        msg: opts.modalMsg || ("这会真的执行「" + label + "」。"),
        hint: opts.modalHint || "请求里会带 confirm；缺了服务端直接拒。",
        ok: label,
        /* 与 FEEDBACK.confirm 同一句：**由动作名查表，不在调用处长出第二种说法**。
           反馈层不在时留空（它仍然是可选的），确认框本体照样弹。 */
        warn: (window.FEEDBACK && window.FEEDBACK.warningFor)
          ? window.FEEDBACK.warningFor(key) : "",
        onOk: function () { onConfirm(); return true; }
      });
    });
    return node;
  }

  function bandEl() {
    if (!state.band) return null;
    return el("div", { class: state.band.error ? "warnline" : "rcline" }, state.band.text);
  }

  /* ============================================================ 块：确认弹层（稿子的 `.ovl`）

     稿子 `24:1483-1534`：`openModal({title,msg,hint,input,ok,onOk})`，Esc 只关弹层。
     这一屏用它做三种确认，**门数一道都不减**：

     * 改盘四样（rebuild / compact / snapshot / restore）：点按钮(1) → 弹层确定(2)，
       请求仍带 `confirm`；服务端缺它直接退 3。`--dry-run` 也走这道门。
     * 审批：驳回要**写一句理由**（弹层里的必填输入框）、全部通过与批量批准各一次弹层。
     * 危险区两样：敲出准确名字(1) → 按钮点亮(2) → 弹层确认(3)，请求带 `confirm`
       + `confirm_name`，且服务端**自己再查一遍**名字（不信前端传的值）。
  */

  /** 极小的安全富文本：`**这一段**` 变粗体，`\n` 变换行，其余**一律当纯文本**。
   *  这样调用处不用拼 HTML，也就不用担心把账号名 / 区名拼进标签里。 */
  function richText(value) {
    var frag = document.createDocumentFragment();
    var raw = String(value === null || value === undefined ? "" : value);
    raw.split("\n").forEach(function (line, lineIndex) {
      if (lineIndex) frag.append(document.createElement("br"));
      line.split("**").forEach(function (piece, index) {
        if (!piece) return;
        if (index % 2 === 1) frag.append(el("b", {}, piece));
        else frag.append(document.createTextNode(piece));
      });
    });
    return frag;
  }

  /** 载荷里的文案带 `**粗体**`（`views.admin` 的 notes 就是这么写的）。直接用 `text()`
   *  会把星号原样显示在页面上，所以凡是"说明性长句"都过一遍 `richText`。 */
  function richBlock(tagName, className, value) {
    var node = el(tagName, { class: className });
    node.append(richText(text(value)));
    return node;
  }

  function openModal(cfg) {
    state.modal = cfg || null;
    paint();
  }

  function closeModal() {
    if (!state.modal) return;
    state.modal = null;
    paint();
  }

  function modalHint(txt, bad) {
    var node = document.getElementById("ovlHint");
    if (!node) return;
    node.textContent = txt || "";
    node.className = "ovl-hint" + (bad ? " bad" : "");
  }

  function modalOk() {
    var cfg = state.modal;
    if (!cfg) return;
    var input = document.getElementById("ovlIn");
    var value = input ? input.value : "";
    var keep = cfg.onOk ? cfg.onOk(value) : true;
    if (keep !== false) closeModal();
  }

  function modalEl() {
    var cfg = state.modal;
    if (!cfg) return null;
    var overlay = el("div", { class: "ovl", id: "ovl" });
    var panel = el("div", { class: "ovl-p" });

    var head = el("div", { class: "ovl-h" });
    head.append(el("b", {}, cfg.title || "确定吗"));
    var shut = el("span", { class: "x", title: "关闭（Esc 也可以）" }, "✕");
    shut.addEventListener("click", closeModal);
    head.append(shut);
    panel.append(head);

    var body = el("div", { class: "ovl-b" });
    var words = el("div", { class: "ovl-t" });
    words.append(richText(cfg.msg || ""));
    body.append(words);
    if (cfg.input) {
      body.append(el("input", {
        class: "ovl-in", id: "ovlIn", type: "text", spellcheck: "false",
        placeholder: cfg.input.placeholder || "", value: cfg.input.value || ""
      }));
    }
    if (cfg.warn) {
      /* 「不能撤销」只在真的不能撤销时出现——文案来自 FEEDBACK.warningFor(action)，
         不由调用处决定（corpus-delete 加墓碑、可恢复，所以它那句里没有"不能撤销"）。 */
      body.append(el("div", { class: "ovl-warn", id: "ovlWarn" }, cfg.warn));
    }
    body.append(el("div", { class: "ovl-hint", id: "ovlHint" }, cfg.hint || ""));
    panel.append(body);

    var acts = el("div", { class: "ovl-a" });
    if (cfg.foot) acts.append(el("span", { class: "hint" }, cfg.foot));
    var cancel = el("button", { class: "btn lite" }, "取消");
    cancel.addEventListener("click", closeModal);
    acts.append(cancel);
    var ok = el("button", { class: "btn dark", id: "ovlOk" }, cfg.ok || "确定");
    ok.addEventListener("click", modalOk);
    acts.append(ok);
    panel.append(acts);
    overlay.append(panel);

    /* 点遮罩空白处也关（稿子只绑 Esc；顺手加上，免得弹层把人困住）。 */
    overlay.addEventListener("click", function (event) {
      if (event.target === overlay) closeModal();
    });
    return overlay;
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && state.modal) closeModal();
  });

  /* ============================================================ 块：左导航（稿子的 .adminrail） */

  function nav() {
    var d = data();
    var accounts = d.accounts || {};
    var requests = d.requests || {};
    var verify = d.verify || {};
    var batch = d.batch || {};
    var rail = el("nav", { class: "adminrail", id: "rail" });
    var list = el("div", { class: "navlist", id: "nav" });
    list.append(el("div", { class: "rail-h" }, "五组"));
    VIEWS.forEach(function (view) {
      var item = el("div", {
        class: "navitem" + (state.view === view.k ? " on" : ""),
        "data-act": "view",
        "data-v": view.k
      }, view.label);
      var badge = navBadge(view.k, accounts, requests, verify, batch);
      if (badge) item.append(badge);
      item.addEventListener("click", function () { setView(view.k); });
      list.append(item);
    });

    /* 稿子的 `.rail-foot` 常驻左栏底部：进行中 + 最近批次。 */
    var foot = el("div", { class: "rail-foot" });
    foot.append(el("div", { class: "rail-h" }, "进行中"));
    var running = (batch.rows || []).filter(function (row) {
      return String(row.state) === "running";
    });
    if (!running.length) {
      foot.append(el("div", { class: "run-empty" }, "没有进行中的任务"));
    }
    running.forEach(function (row) {
      var line = el("div", { class: "run-t" });
      line.append(el("span", { class: "pulse" }));
      line.append(el("span", {}, text(row.kind) + " #" + fmt(row.id)));
      foot.append(line);
      foot.append(el("div", { class: "run-meta" },
        "控制台窗口在跑 · 更新于 " + text(row.updated_at)
        + " · " + fmt(row.done) + "/" + fmt(row.total)));
    });
    foot.append(el("div", { class: "rail-sep" }));
    foot.append(el("div", { class: "rail-h" }, "最近批次"));
    var rows = batch.rows || [];
    if (!rows.length) {
      foot.append(el("div", { class: "run-empty" }, "还没有批次"));
    } else {
      var latest = rows[0];
      var meta = batchStateMeta(latest.state);
      foot.append(el("div", { class: "run-t", style: "font-size:11.5px" },
        text(latest.kind) + " #" + fmt(latest.id)));
      foot.append(el("div", { class: "run-meta" },
        meta.label + " · " + fmt(latest.done) + "/" + fmt(latest.total)
        + " · " + text(latest.updated_at)));
    }
    list.append(foot);
    rail.append(list);
    return rail;
  }

  /** 稿子的导航徽标只有两处：守门的**待批数**（`.nn` 灰）与维护的**缺口数**（`.nn.red`，
   *  `⚠ N`）。写库 / 记账 / 危险区在稿子里都不挂徽标——不要自己加。 */
  function navBadge(key, accounts, requests, verify, batch) {
    var count = null;
    var red = false;
    if (key === "gate") count = requests.total;
    else if (key === "maint" && ((verify.gaps || []).length > 0)) {
      count = (verify.gaps || []).length;
      red = true;
    }
    if (count === null || count === undefined) return null;
    if (Number(count) === 0) return null;
    return el("span", { class: "nn" + (red ? " red" : ""), title: "载荷里的计数" },
      (red ? "⚠ " : "") + fmt(count));
  }

  function setView(key) {
    state.view = key;
    state.armed = null;
    state.band = null;
    paint();
  }

  /* ============================================================ 块：视图头 / 每一组的身子 */

  function vhead(key) {
    var spec = HEADS[key] || HEADS.gate;
    var head = el("div", { class: "vhead" });
    var left = el("div");
    left.append(el("h1", {}, spec[0]));
    left.append(el("p", {}, spec[1]));
    head.append(left);
    var right = el("div", { class: "vhead-r" });
    right.append(el("span", { class: "mono dim", style: "font-size:9.5px" }, spec[2]));
    head.append(right);
    return head;
  }

  function pane() {
    var box = el("div", { class: "pane " + state.view, id: "pane" });
    var band = bandEl();
    if (band) box.append(band);
    box.append(vhead(state.view));
    if (state.view === "gate") box.append(gateBody());
    else if (state.view === "write") box.append(writeBody());
    else if (state.view === "maint") box.append(maintBody());
    else if (state.view === "ledger") box.append(ledgerBody());
    else box.append(dangerBody());
    var leftovers = disabledLeftovers();
    if (leftovers) box.append(leftovers);
    return box;
  }

  function disabledLeftovers() {
    var list = data().disabled || [];
    var rest = list.filter(function (entry) { return !PLACED_DISABLED[entry.key]; });
    if (!rest.length) return null;
    var box = el("div", { class: "blk" });
    box.append(headBlock("这一屏做不到的", "每一条都带载荷给的 reason"));
    rest.forEach(function (entry) {
      var row = el("div", { class: "rowin" });
      row.append(notice(entry));
      box.append(row);
    });
    return box;
  }

  /* ============================================================ ① 守门（申请队列）

   * 稿子 `24:646-742`：守门就是**审批队列**。「审批」不是另一组，它是这一组的内容
   * （稿子里 `审批` 只作为最近批次的记录类型 `kind` 出现）。
   *
   * 四个筛选片 = 申请的四种状态（待批 / 已批 / 已拒 / 失败），每片带计数。
   * 表 **7 列**：勾选 / 申请人 / 申请的是哪一条 / 进哪个区 / 申请时间 / 状态 / 动作。
   * 「申请的是哪一条」下面是 `kind/src_id · 平台链接 ↗`——标题**不可点**（那条东西不在
   * 本地），能点的是平台原文（稿子的 `.plink`，`24:296`）。载荷里的 `link` / `who_name`
   * / `zone_name` 由 `views.admin` 补齐。
   *
   * 动作面（都是命令面本来就有的）：
   *   `mm-request --approve <id>`、`--reject <id> --note TEXT`、
   *   批量 `--approve --ids <文件>`（驳回没有 `--ids`，服务端逐条 `--reject`）、
   *   全量 `--approve --all-pending`。
   */

  function gateCounts() {
    var counts = (data().requests || {}).counts || {};
    return {
      pending: Number(counts.pending || 0),
      approved: Number(counts.approved || 0),
      rejected: Number(counts.rejected || 0),
      failed: Number(counts.failed || 0)
    };
  }

  function requestList() {
    return (data().requests || {}).items || [];
  }

  function gateShown() {
    var filter = state.filter.gate;
    return requestList().filter(function (row) {
      return text(row.state) === filter;
    });
  }

  function selectedRequests() {
    return requestList().filter(function (row) {
      return Boolean(state.sel[String(row.id)]);
    });
  }

  function gateBody() {
    var requests = data().requests || {};
    var counts = gateCounts();
    var filter = state.filter.gate;
    var box = el("div");
    if (requests.error) {
      box.append(el("div", { class: "warnline" },
        "mm-request 读不到：" + text(requests.error)));
    }

    var filters = el("div", { class: "filters", id: "gate-filters" });
    [["pending", "待批"], ["approved", "已批"],
     ["rejected", "已拒"], ["failed", "失败"]].forEach(function (pair) {
      filters.append(fwChip("gate", pair[0], pair[1], counts[pair[0]],
        filter === pair[0]));
    });
    filters.append(el("span", { class: "fr" }, "申请人 / 条目 / 区"));

    /* 「全部通过」：稿子里在四数字右侧、描边、不抢逐条「批准」的位置。 */
    var waiting = Number(requests.total || 0);
    if (waiting && !state.busy["approve-all"]) {
      var passBtn = el("button", {
        class: "btn sm lite passall",
        title: "mm-request --approve --all-pending：逐条批准，效果相同，只是不给你逐条看的机会"
      }, "全部通过 " + fmt(waiting) + " 条 · 会真抓 " + fmt(waiting) + " 次");
      passBtn.addEventListener("click", function () {
        openModal({
          title: "全部通过",
          msg: "这会**真抓 " + fmt(waiting) + " 次**，占今日配额 " + fmt(waiting) + " 次。\n"
            + "逐条批准和它效果相同，只是不给你逐条看的机会。",
          hint: "请求带 confirm；服务端缺它直接拒。",
          ok: "确认全部通过",
          onOk: function () {
            runAction("approve-all", { action: "approve-all", confirm: true },
              "全部通过");
            return true;
          }
        });
      });
      filters.append(passBtn);
    }
    box.append(filters);

    var chosen = selectedRequests();
    if (chosen.length) box.append(gateBatchBar(chosen));

    box.append(requestsTable(gateShown(), gateEmptyText(filter, counts)));

    var receipt = gateBatchLine();
    if (receipt) box.append(receipt);

    box.append(el("div", { class: "listfoot" }, gateFoot(counts, filter)));
    box.append(el("div", { class: "mnote wide" },
      "「已批」是可续跑的中间态：批次跑完才变完成，所以 `--all-pending` 会把待批和已批"
      + "一起拿走（「全部通过 N 条」里的 N 就是这两类之和）。\n"
      + "标题是申请人自己写的那句话，不是权威标题——申请的对象恰恰是库里还没有的东西，"
      + "要判断就得自己点开平台链接。"));
    return box;
  }

  function gateFoot(counts, filter) {
    if (filter === "pending") {
      if (counts.pending) {
        return "这一类共 " + fmt(counts.pending) + " 条 · 批准会先抓一次，抓不到就是失败，不记录原因";
      }
      return gateTotal(counts)
        ? "这一类共 0 条 · 别的类还有 " + fmt(gateTotal(counts)) + " 条（切筛选看）"
        : "这一类共 0 条 · 这个库里还没有人提过申请";
    }
    return "显示最近 " + fmt(gateShown().length) + " 条 · 这一类共 "
      + fmt(counts[filter] || 0) + " 条";
  }

  function gateBatchLine() {
    var rec = state.gateRec;
    if (!rec) return null;
    var line = el("div", { class: "gatebatch" });
    /* 稿子这里写「批次 #N · …」。命令面对审批**不发批次号**（申请不是批次表的行），
       所以这里不编一个 N，改成「本次审批 · N/M」。 */
    if (!rec.bad) {
      line.append(el("span", {}, "本次审批 · 全部成功 " + fmt(rec.ok) + "/" + fmt(rec.n)
        + " · 失败的会留在「失败」里"));
    } else {
      line.append(el("span", {}, "本次审批 · 部分成功 " + fmt(rec.ok) + "/" + fmt(rec.n)
        + " · 失败 " + fmt(rec.bad) + " · 那几条留在「失败」里，可以逐条再批"));
    }
    return line;
  }

  function fwChip(which, key, label, count, on) {
    var node = el("div", { class: "fw" + (on ? " on" : ""), title: "只看「" + label + "」" });
    node.append(el("span", {}, label));
    node.append(el("b", {}, fmt(count)));
    node.addEventListener("click", function () {
      state.filter[which] = key;
      state.armed = null;
      paint();
    });
    return node;
  }

  function gateTotal(counts) {
    var total = 0;
    Object.keys(counts || {}).forEach(function (key) {
      total += Number(counts[key] || 0);
    });
    return total;
  }

  /** 守门面的空状态：**两种情形分得开**（数字全从 `requests.counts` 来）。
   *
   *  * 四类全空（counts 里没有任何非零）⇒ 换任何筛选都还是空，所以**不许**说
   *    "换个筛选看看"——那是把"这个库还没有真实申请"误说成"你筛错了"。
   *    用稿子 `02-post-login-v1.html` L258 的原句。
   *  * 只是这一类空、别的类有 ⇒ 报出别的类有多少条，这时候提示切筛选才是对的。
   */
  function gateEmptyText(filter, counts) {
    var total = gateTotal(counts);
    if (!total) {
      return "没有人在等你。这个库里还没有人提过申请——这条路还没有被真实数据走过一遍。";
    }
    return "这一类 0 条，别的类有 " + fmt(total - Number(counts[filter] || 0))
      + " 条。换个筛选看看。";
  }

  function requestsTable(rows, emptyText) {
    var table = el("table", { class: "tbl" });
    var thead = el("thead");
    var head = el("tr");

    /* 全选只选「待批且没在抓」的那些（稿子 `gselAll` 的判据）；一个都没有就灰着。 */
    var open = requestList().filter(function (row) {
      return text(row.state) === "pending" && !state.busy["req-" + row.id];
    });
    var allChosen = open.length > 0 && open.every(function (row) {
      return Boolean(state.sel[String(row.id)]);
    });
    var headCell = el("th", { class: "c", style: "width:26px" });
    var allBox = el("input", { type: "checkbox", title: "全选待批（正在抓的不算）" });
    allBox.checked = allChosen;
    if (!open.length) allBox.disabled = true;
    allBox.addEventListener("change", function (event) {
      var target = event && event.target ? event.target : allBox;
      open.forEach(function (row) {
        var key = String(row.id);
        if (target.checked) state.sel[key] = true;
        else delete state.sel[key];
      });
      paint();
    });
    headCell.append(allBox);
    head.append(headCell);
    ["申请人", "申请的是哪一条", "进哪个区", "申请时间", "状态", ""]
      .forEach(function (label) { head.append(el("th", {}, label)); });
    thead.append(head);
    table.append(thead);

    var body = el("tbody");
    if (!rows.length) body.append(emptyRow(7, emptyText));
    rows.forEach(function (row) { body.append(requestRow(row)); });
    table.append(body);
    return table;
  }

  function requestRow(row) {
    var key = String(row.id);
    var busy = Boolean(state.busy["req-" + key]);
    var line = el("tr");

    var cell = el("td", { class: "c" });
    if (text(row.state) === "pending" && !busy) {
      var checkbox = el("input", { type: "checkbox",
        title: "选中这条申请（批量批准 / 批量驳回用）" });
      checkbox.checked = Boolean(state.sel[key]);
      checkbox.addEventListener("change", function (event) {
        var target = event && event.target ? event.target : checkbox;
        if (target.checked) state.sel[key] = true;
        else delete state.sel[key];
        paint();
      });
      cell.append(checkbox);
    }
    line.append(cell);

    var who = el("td", { class: "who" });
    var whoName = row.who_name;
    who.append(el("span", {
      class: "acct", title: "request.requested_by → mm-account --list 里的 name"
    }, (whoName === null || whoName === undefined || whoName === "")
      ? ("id " + fmt(row.requested_by)) : text(whoName)));
    line.append(who);

    var target = el("td");
    target.append(kindBadge(row.kind));
    target.append(el("span", { class: "ttl" }, requestTitle(row)));
    var rid = el("div", { class: "rid" });
    rid.append(el("span", {}, text(row.kind) + "/" + text(row.src_id)));
    if (row.link) {
      rid.append(el("span", {}, " · "));
      rid.append(el("a", {
        class: "plink", href: text(row.link), target: "_blank",
        rel: "noopener noreferrer", title: "平台上的那一条（原文，会在新窗口打开）"
      }, "平台链接 ↗"));
    } else if (row.task_key) {
      rid.append(el("span", {}, " · "));
      rid.append(el("span", { class: "pk", style: "font-size:9.5px",
        title: "request.task_key（平台上的那一条）" }, text(row.task_key)));
    }
    target.append(rid);
    line.append(target);

    var zone = el("td", { class: "ws" });
    var zoneName = row.zone_name;
    zone.append(el("span", { title: "request.ws_id" },
      (zoneName === null || zoneName === undefined || zoneName === "")
        ? text(row.ws_id) : text(zoneName)));
    line.append(zone);

    line.append(el("td", { class: "tm" }, text(row.requested_at)));

    var status = el("td");
    if (busy) {
      status.append(el("span", { class: "st busy" }, "抓取中…"));
    } else {
      var meta = requestStateMeta(row.state);
      status.append(el("span", { class: "st " + meta.cls }, meta.label));
      if (text(row.state) === "rejected" && row.note) {
        status.append(el("div", { class: "stnote" }, text(row.note)));
      } else if (text(row.state) === "failed") {
        status.append(el("div", { class: "stnote" }, "原因未知（失败只写了 stderr）"));
      } else if (row.seq !== null && row.seq !== undefined) {
        status.append(el("div", { class: "stnote" }, "seq " + fmt(row.seq)));
      }
    }
    line.append(status);

    var acts = el("td", { class: "acts" });
    if (busy) {
      acts.append(el("span", { class: "mono dim", style: "font-size:10px" }, "抓取中…"));
    } else if (text(row.state) === "pending") {
      var strip = el("span", { class: "actsline" });
      /* 逐条「批准」按 docs/21 §8.1-5 补确认：它会**真抓一次、占今日配额**，
         而服务端单条 `request-approve` 不要求 confirm（server.py:649 的注释）——
         所以这是产品决定，复用页内既有的 `.ovl`（Esc / 焦点行为与别处一致）。 */
      var approve = confirmButton("req-" + key, "批准", function () {
        runAction("req-" + key, { action: "request-approve", id: row.id }, "批准");
      }, {
        cls: "sm dark",
        modalTitle: "批准这条申请",
        modalMsg: "这会真的抓一次（`mm-request --approve " + fmt(row.id) + "`），"
          + "占今日配额 1 次。\n主库已有就加入，否则抓取入库后加入；抓不到就是失败。",
        modalHint: "服务端单条批准不要求 confirm：这一下只是别误触，不是安全边界。",
        hint: "mm-request --approve " + fmt(row.id)
          + "：主库已有就加入，否则抓取入库后加入"
      });
      strip.append(approve);
      var reject = el("button", {
        class: "btn sm lite",
        title: "mm-request --reject " + fmt(row.id) + " --note '…'（理由必填）"
      }, "驳回");
      reject.addEventListener("click", function () { askReject([row]); });
      strip.append(reject);
      acts.append(strip);
    } else {
      acts.append(el("span", { class: "mono dim", style: "font-size:10px" }, "—"));
    }
    line.append(acts);
    return line;
  }

  /** 驳回：稿子 `24:833` 的弹层——**理由必填**，空的一律不放行（服务端也再判一次）。 */
  function askReject(rows) {
    if (!rows.length) return;
    var one = rows.length === 1 ? rows[0] : null;
    var msg;
    if (one) {
      var who = one.who_name;
      msg = "驳回 **" + ((who === null || who === undefined || who === "")
        ? ("id " + fmt(one.requested_by)) : text(who)) + "** 的申请：\n"
        + text(one.kind) + " " + requestTitle(one);
    } else {
      msg = "驳回 **" + fmt(rows.length) + "** 条申请。";
    }
    openModal({
      title: "驳回",
      msg: msg,
      input: { placeholder: "一句理由，会发给申请人" },
      hint: "必填。驳回不写审计。",
      ok: "确认驳回",
      onOk: function (value) {
        var reason = String(value || "").trim();
        if (!reason) { modalHint("得写一句理由", true); return false; }
        var payload = rows.length === 1
          ? { action: "request-reject", id: rows[0].id, note: reason }
          : { action: "request-reject-ids",
              ids: rows.map(function (row) { return row.id; }), note: reason };
        runAction(rows.length === 1 ? "reject-one" : "reject-ids", payload,
          rows.length === 1 ? "驳回" : "批量驳回");
        return true;
      }
    });
  }

  function gateBatchBar(chosen) {
    var bar = el("div", { class: "batchbar" });
    bar.append(el("span", {}, "已选 "));
    bar.append(el("b", {}, fmt(chosen.length)));
    bar.append(el("span", {}, " 条"));
    bar.append(el("span", { class: "mono dim" }, "·"));

    var approve = el("button", {
      class: "btn sm dark", title: "mm-request --approve --ids <文件>（会逐条真抓）"
    }, "批量批准");
    approve.addEventListener("click", function () { approveBatch(chosen); });
    bar.append(approve);
    bar.append(el("span", { class: "mono dim" }, "·"));

    var reject = el("button", {
      class: "btn sm lite", title: "逐条 mm-request --reject <id> --note '…'（一句理由，必填）"
    }, "批量驳回");
    reject.addEventListener("click", function () { askReject(chosen); });
    bar.append(reject);

    var clear = el("span", { class: "bx", title: "清空选择" }, "清空选择");
    clear.addEventListener("click", function () { state.sel = {}; paint(); });
    bar.append(clear);
    return bar;
  }

  function approveBatch(chosen) {
    if (!chosen.length) return;
    openModal({
      title: "批量批准",
      msg: "批准 **" + fmt(chosen.length) + "** 条：会逐条真抓，抓不到就是失败。\n"
        + "命令是 `mm-request --approve --ids <文件>`（上限 1000 条）。",
      hint: "请求带 confirm；服务端缺它直接拒。",
      ok: "确认批准 " + fmt(chosen.length) + " 条",
      onOk: function () {
        bulkApprove(chosen);
        return true;
      }
    });
  }

  /** 批量批准后写一条**真实**收条：`ok` / `bad` 是从**刷新后的载荷**数出来的，
   *  不是先编一个数再让它成真。 */
  async function bulkApprove(chosen) {
    var ids = chosen.map(function (row) { return row.id; });
    var key = "approve-ids";
    if (state.busy[key]) return;
    state.busy[key] = true;
    paint();
    var result = null;
    try {
      result = await postAction({ action: "request-approve-ids", ids: ids,
        confirm: true });
    } catch (error) {
      result = { code: null, error: error.message };
    }
    state.busy[key] = false;
    var ok = Boolean(result && result.code === 0);
    setBand(resultText("批量批准", result), !ok);
    /* C 级：`request-approve-ids` 会逐条真抓 ⇒ 结果框（命令原文取服务端回显）。 */
    showResult("批量批准 " + fmt(ids.length) + " 条", ok,
      resultSummary("批量批准", result, ok), result && result.commands);
    if (ok) {
      state.sel = {};
      await refresh();
      var failed = 0;
      requestList().forEach(function (row) {
        if (ids.indexOf(row.id) >= 0 && text(row.state) === "failed") failed += 1;
      });
      state.gateRec = { n: ids.length, ok: ids.length - failed, bad: failed };
    }
    paint();
  }

  /* 账号表（记账 · 账号那一页）。稿子 `24:1350-1368`：四列「名字 / 角色 / 状态 / 动作」。
     状态列现在是**真读数**：`mm-account --list --status --json` 的 `items[].status`
     ∈ active / disabled / readonly（这条读口补上之后，那一格才画得出来）。
     动作列：停用 / 启用是真命令；改角色、改口令**没有命令面**，照稿子灰着并写明原因。 */
  function accountsTable(items) {
    var table = el("table", { class: "tbl" });
    var thead = el("thead");
    var head = el("tr");
    ["名字", "角色", "状态", ""].forEach(function (label) {
      head.append(el("th", {}, label));
    });
    thead.append(head);
    table.append(thead);

    var body = el("tbody");
    if (!items.length) body.append(emptyRow(4, "这个库里还没有账号。"));
    items.forEach(function (item) { body.append(accountRow(item)); });
    table.append(body);
    return table;
  }

  function accountRow(item) {
    var line = el("tr");
    var who = el("td", { class: "who" });
    who.append(el("span", { class: "acct", title: "name（载荷的 items[].name）" },
      text(item.name)));
    line.append(who);
    line.append(el("td", {}, text(item.role)));

    var statusCell = el("td");
    var status = text(item.status);
    var label = status === "active" ? "正常"
      : (status === "disabled" ? "停用" : (status === "readonly" ? "只读" : status));
    statusCell.append(el("span", {
      class: "state" + (status === "active" ? "" : " off"),
      title: "items[].status = " + status + "（mm-account --list --status --json）"
    }, label));
    line.append(statusCell);

    var acts = el("td", { class: "acts" });
    var strip = el("span", { class: "actsline" });
    strip.append(accountButton(item, "account-disable", "停用"));
    strip.append(accountButton(item, "account-enable", "启用"));
    var roleEntry = disabledEntry("role_change");
    strip.append(el("button", {
      class: "btn sm lite", disabled: true,
      title: roleEntry ? roleEntry.reason : "改角色没有命令（--role 只配 --add）"
    }, "改角色"));
    strip.append(el("button", {
      class: "btn sm lite", disabled: true,
      title: "mm-account --passwd 是交互式读口令的：页面替它填会把口令留在进程环境 / 日志里"
    }, "改口令"));
    acts.append(strip);
    line.append(acts);
    return line;
  }

  function accountButton(item, action, label) {
    var key = "acct-" + action + "-" + text(item.id);
    var flag = action === "account-disable" ? "--disable" : "--enable";
    return actButton(key, "sm " + (action === "account-disable" ? "no" : "lite"), label,
      { action: action, name: item.name },
      { title: "mm-account " + flag + " " + text(item.name) });
  }

  /* ============================================================ ② 写库（扩容 / 处理）

   * 稿子 `24` L863-871：两个页签 **扩容 / 处理**——「扩容是抓新的，处理是对已有的动手」。
   *
   * 「扩容」在稿子 `24` L892-936 里是**一张"发起一次抓取"的作业表单**（种子 / 手段 /
   * 上限 / 预估 → `[启动任务]`），不是批次监视器。所以这里画表单；批次读数往下挪，
   * 单独一节「进行中」（`sec-h` + `.rd3` + 批次表），不占表单的位置。**两条互不替代。**
   *
   * 表单逐段对 `mm-crawl --help`（实测，不是照稿子猜）：
   *   种子 → `--seed TEXT`（可多次给、逗号分隔；`url_token` / 知乎链接 / 一句话关键词，
   *     关键词底层没有搜索 API ⇒ 退 3）；上限·条数 → `--limit N`（`0` = 不截，截前 N 条）；
   *   上限·请求数 → `--max-requests N`（候选池截到剩余预算，写进 `batch.params`）；
   *   该问题下全部回答 → `--expand-question`（`question <id>` 种子先翻完分页枚举回答 id）；
   *   关注网扩散 → `--expand-follow`（`members/{token}/followees`，两页/人，只扩出边）；
   *   跳数 → `--hops N`（1..6，**只跟 `--expand-follow` 走**：不勾扩散就灰着，
   *     免得单独给 `--hops` 让命令退 3）；
   *   补抓评论 → `--with-comments`（每条 answer 抓第 0 页评论，分页族按页记账）。
   *   **七格全是真控件**；勾了的才进 body。
   *   `[启动任务]`：种子非空 **且** `--limit > 0` 才亮；**第一下只开确认弹层**，
   *   弹层里再点「启动」才发 `POST /api/admin/action`（`action="crawl-start"`、带 `confirm`）。
   *
   * 「处理」**真写**：名单 → `mm-status --ids` 预检 → 收录 / 重抓 / 删除（三条
   * `mm-corpus-*`，一条一个提交点，第二下才发）。
   *
   * 载荷：`batch.by_state`（五态计数）+ `batch.rows[]`（batch 表的一行）+ `quota.limits`。
   * **`interrupted` 与 `failed` 分开显示**：前者是"被打断"（理由三值 user / killed / crash），
   * 后者是"做失败了"。合成一个数，就分不清该重试还是该修。
   */

  function writeBody() {
    var box = el("div");
    var tabs = el("div", { class: "tabs" });
    /* 键仍是 batch / crawl（状态里存的），显示名照稿子：扩容 / 处理。 */
    [["batch", "扩容"], ["crawl", "处理"]].forEach(function (pair) {
      var node = el("div", { class: "tab" + (state.tab.write === pair[0] ? " on" : "") },
        pair[1]);
      node.addEventListener("click", function () {
        state.tab.write = pair[0];
        state.armed = null;
        paint();
      });
      tabs.append(node);
    });
    box.append(tabs);
    box.append(state.tab.write === "crawl" ? processBlock() : batchBlock());
    return box;
  }

  /* ---- 扩容 · 作业表单（稿子 `24` L892-936）：种子 / 手段 / 上限 / 预估 → [启动任务]

     **每一段的开关都对着命令面写**，不是照稿子把控件画画：七格全是命令面上真有的
     七个参数（`--seed` / `--limit` / `--max-requests` / `--expand-question` /
     `--expand-follow` / `--hops` / `--with-comments`），所以七格都是真控件；唯一的
     联动是「跳数只在勾了扩散时可用」——那是命令的约束（单给 `--hops` 会退 3），
     不是页面偷懒。结构照稿子的 `.form` / `.frow` / `.flab` / `.fval`，
     不为缺东西发明新样式，也不画一颗点了没事发生的按钮。 */

  var CRAWL_WHY = {
    seed: "mm-crawl --seed TEXT：可多次给，逗号分隔。三种形状——`url_token` / 知乎链接 /"
      + " 一句话关键词（底层没有搜索 API ⇒ 退 3）。链接会先展开成对象"
      + "（`/question/1/answer/2` 先取 `answer/2`）。",
    reqs: "mm-crawl --max-requests N：本次最多发多少次请求；候选池截到剩余预算，"
      + "写进 `batch.params`。",
    allAnswers: "mm-crawl --expand-question：该问题下全部回答——`question <id>` 种子"
      + "先翻完分页枚举回答 id，再逐条抓。",
    expand: "mm-crawl --expand-follow：从 `user` 种子沿**出边**扩"
      + "（`members/{url_token}/followees`，两页/人）。只扩关注、不扩粉丝；"
      + "每扩一人算一次请求，计入 `--max-requests`。",
    hops: "mm-crawl --hops N（1..6，缺省 2）：第 1 跳扩种子的关注列表，"
      + "第 2 跳再扩那些人的。**只在勾了「关注网扩散」时可用**——"
      + "不勾时这个数没有任何作用（单独给 `--hops` 命令会退 3）。",
    comments: "mm-crawl --with-comments：每条 `answer` 多抓第 0 页评论"
      + "（`comment_v5/answers/{id}/root_comment`，一页 20 条）。分页族的产出**按页记账**"
      + "（`pages=1;comments=N`），零评论也算成功。**只对 `answer` 生效**。"
  };

  /** 种子的本地切分：只切逗号（半角 / 全角）、去空白、丢空串——**形状一个都不判**
   *  （`url_token` / 知乎链接 / 一句话都交给命令，前端拦一下只会把人拦错）。
   *  与服务端 `server._seed_tokens` 同一条切法。 */
  function crawlSeeds() {
    var raw = state.crawl.seed === null || state.crawl.seed === undefined
      ? "" : String(state.crawl.seed);
    return raw.replace(/，/g, ",").split(",").map(function (one) {
      return one.trim();
    }).filter(function (one) { return Boolean(one); });
  }

  /** 正整数读数：空 / 非数 / 0 都算 `0`（= 没填）。 */
  function crawlPositive(value) {
    var raw = String(value === null || value === undefined ? "" : value)
      .replace(/[^\d]/g, "");
    var n = raw ? parseInt(raw, 10) : 0;
    return Number.isFinite(n) && n > 0 ? n : 0;
  }

  /** `--limit` 的当前值：`0` = 不截（`mm-crawl` 的缺省语义）。 */
  function crawlLimit() { return crawlPositive(state.crawl.limit); }

  /** `--max-requests` 的当前值：`0` = 没填（不带上这个参数）。 */
  function crawlMaxRequests() { return crawlPositive(state.crawl.maxRequests); }

  /** 今日配额上限（`mm-quota --json → limits.quota.cmd.per_day`）。
   *  **只有上限**：`quota.rows` 是空的 ⇒ 今日已用 / 剩余这一层读不到，不编一个"剩 N"。 */
  function crawlQuotaPerDay() {
    var limits = (data().quota || {}).limits || {};
    var perDay = limits["quota.cmd.per_day"];
    return perDay === undefined || perDay === null ? null : perDay;
  }

  /** 预估那一行：**只写页面真拿得到的**。
   *  「约 N 次请求」= `--max-requests`（没填就是 `—`）；
   *  「展开约 N 人」算不出来——种子展开 / 关注网扩散 / 分页枚举全在 `mm-crawl` 命令内部做
   *  （勾了扩散时一跳就能扩出几十上百人），页面拿不到预估值 ⇒ 一律 `—`，不给假数字；
   *  配额只给上限（`quota.cmd.per_day`），不写"剩 N"。 */
  function crawlEstimate() {
    var reqs = crawlMaxRequests();
    var perDay = crawlQuotaPerDay();
    return {
      people: "—",
      reqs: reqs ? fmt(reqs) : "—",
      quota: perDay === null ? "—" : fmt(perDay)
    };
  }

  var CRAWL_EST_WHY = "「展开多少人」算不出来：种子展开、关注网扩散、翻页都在 `mm-crawl` 命令里做，"
    + "页面拿不到预估值（勾了扩散时一跳能扩出几十上百人）。「约 N 次请求」取 `--max-requests`"
    + "（没填就是 —）。今日配额只给上限（`quota.cmd.per_day`）：已用 / 剩余读不到，"
    + "`mm-quota` 的 `rows` 为空。";

  function fillCrawlEstimate(node) {
    var one = crawlEstimate();
    node.className = "estimate";
    node.setAttribute("title", CRAWL_EST_WHY);
    while (node.firstChild) node.removeChild(node.firstChild);
    node.append(document.createTextNode("展开约 "));
    node.append(el("b", {}, one.people));
    node.append(document.createTextNode(" 人 · 约 "));
    node.append(el("b", {}, one.reqs));
    node.append(document.createTextNode(" 次请求 · 今日配额上限 "));
    node.append(el("b", {}, one.quota));
    node.append(document.createTextNode(" 次命令/日"));
  }

  /** 页面上**要粘进控制台的那一份 argv**（跟表单同步）。参数顺序照 `mm-crawl --help`：
   *  `--seed` → `--expand-follow` → `--hops` → `--expand-question` → `--with-comments`
   *  → `--max-requests` → `--limit`。数字走 `String()` 而不是 `fmt()`——`fmt` 会给 8000
   *  加千分位，`--limit 8,000` 命令是不认的；种子用引号包住（一句话里会有空格和逗号）。 */
  function crawlCommandText() {
    var parts = ["mm-crawl --start"];
    var seeds = crawlSeeds();
    if (seeds.length) parts.push("--seed \"" + seeds.join(",") + "\"");
    if (state.crawl.expandFollow) {
      parts.push("--expand-follow");
      parts.push("--hops " + String(crawlHops()));
    }
    if (state.crawl.expandQuestion) parts.push("--expand-question");
    if (state.crawl.withComments) parts.push("--with-comments");
    var reqs = crawlMaxRequests();
    if (reqs) parts.push("--max-requests " + String(reqs));
    parts.push("--limit " + String(crawlLimit()));
    return parts.join(" ") + " --json";
  }

  /** `--hops` 的当前值：1..6，缺省 2（跟命令的 `HOPS_DEFAULT` 一致）。 */
  function crawlHops() {
    var n = crawlPositive(state.crawl.hops);
    if (!n) return 2;
    return Math.min(6, Math.max(1, n));
  }

  /** 能启动的两个条件：种子非空 **且** `--limit > 0`。缺哪个就写在 `title` 里。
   *  勾了扩散时再多一句提醒：**至少要有一颗 `user` 种子**（`url_token` / `/people/` 链接），
   *  否则命令那边 `_expand_follows` 会抛 UsageError 退 3——前端**不判形状**，只提醒。 */
  function crawlReady() { return crawlSeeds().length > 0 && crawlLimit() > 0; }

  function crawlMissing() {
    var miss = [];
    if (!crawlSeeds().length) miss.push("种子是空的（至少一个）");
    if (!crawlLimit()) miss.push("上限·条数要 > 0（`--limit 0` = 不截，候选池多大就跑多大）");
    return miss;
  }

  function crawlStartTitle() {
    if (state.busy.crawl) return "命令还在跑";
    var follow = state.crawl.expandFollow
      ? "扩散需要至少一颗 user 种子（url_token 或 /people/ 链接），否则命令退 3。" : "";
    var miss = crawlMissing();
    if (miss.length) {
      return "还不能启动：" + miss.join("；") + (follow ? "；" + follow : "");
    }
    return "点第一下只开确认弹层；弹层里再点「启动」才真发 —— "
      + "`POST /api/admin/action` 的 crawl-start（带 confirm，缺了服务端直接拒）"
      + (follow ? "；" + follow : "");
  }

  /** 弹层里的 N = **min(候选数, `--limit`)**。候选池是命令展开出来的，页面数不到；
   *  能数的只有种子数，所以按种子数算——这是页面上算得到的那个上界
   *  （勾了扩散 / 全部回答时真实候选池更大，弹层里照实说）。 */
  function crawlPlan() {
    var seeds = crawlSeeds();
    var limit = crawlLimit();
    return {
      seeds: seeds.length,
      limit: limit,
      fetches: seeds.length && limit ? Math.min(seeds.length, limit) : 0,
      maxRequests: crawlMaxRequests(),
      expandQuestion: Boolean(state.crawl.expandQuestion),
      expandFollow: Boolean(state.crawl.expandFollow),
      hops: crawlHops(),
      withComments: Boolean(state.crawl.withComments)
    };
  }

  /** POST 的 body：**只带用户真填 / 真勾的**（没填没勾就不带那个开关）。
   *  `hops` 跟着 `expand_follow` 走——不勾扩散就不带（命令那边单给 `--hops` 会退 3）。 */
  function crawlPayload() {
    var plan = crawlPlan();
    var body = {
      action: "crawl-start", confirm: true,
      seed: crawlSeeds().join(","), limit: plan.limit
    };
    if (plan.maxRequests) body.max_requests = plan.maxRequests;
    if (plan.expandQuestion) body.expand_question = true;
    if (plan.expandFollow) {
      body.expand_follow = true;
      body.hops = plan.hops;
    }
    if (plan.withComments) body.with_comments = true;
    return body;
  }

  /** 命令的回执是一行 JSON（`mm-crawl --start --json → {"batch": N, "total": M, …}`）。
   *  只认 `batch` 这一个字段，不去解析人话；读不到就返回 `null`（调用处退回批次表）。 */
  function crawlReceiptBatch(result) {
    var raw = result && result.stdout ? String(result.stdout).trim() : "";
    if (!raw) return null;
    var last = raw.split(/\r?\n/).filter(Boolean).pop() || "";
    try {
      var receipt = JSON.parse(last);
      var id = receipt ? receipt.batch : null;
      if (id !== null && id !== undefined && String(id) !== "") return id;
    } catch (error) {
      return null;
    }
    return null;
  }

  /** 批次表里最大的那个 id（回执不是 JSON 时的退路；`mm-batch --list` 的 rows）。 */
  function newestBatchId() {
    var rows = (data().batch || {}).rows || [];
    var best = null;
    rows.forEach(function (row) {
      if (!row || row.id === null || row.id === undefined) return;
      if (best === null || Number(row.id) > Number(best)) best = row.id;
    });
    return best;
  }

  /** 第一下：**只开弹层**，不发请求。N 与配额读数都是真值（配额只有上限）。
   *  `--limit` 发的是用户填的那个值（**不截成 min**）：勾了 `--expand-question` 时
   *  候选池比种子数大，页面数不到，拿种子数去截会把问题下的回答砍掉。 */
  function openCrawlModal() {
    var plan = crawlPlan();
    var perDay = crawlQuotaPerDay();
    var n = fmt(plan.fetches);
    var msg = "这会真抓 " + n + " 次，占今日配额 " + n + " 次。\n"
      + (plan.expandQuestion
        ? "勾了「该问题下全部回答」（`--expand-question`）：问题种子先展开成全部回答，"
          + "实际候选池比 " + fmt(plan.seeds) + " 个种子大，`--limit` " + fmt(plan.limit)
          + " 条是硬上限。"
        : "候选按 " + fmt(plan.seeds) + " 个种子展开，`--limit` 截到 " + fmt(plan.limit)
          + " 条——两个上限取小的那个。")
      + (plan.expandFollow
        ? "\n勾了「关注网扩散」（`--expand-follow --hops " + fmt(plan.hops)
          + "`）：沿出边按跳扩，每扩一人算一次请求，候选池会比上面那个数大得多"
          + "——" + n + " 只是种子数算出来的下界。"
        : "")
      + (plan.withComments ? "\n勾了「补抓评论」（`--with-comments`）：每条 answer 多抓第 0 页评论。" : "")
      + (plan.maxRequests ? "\n`--max-requests` " + fmt(plan.maxRequests)
        + "：本次最多发 " + fmt(plan.maxRequests) + " 次请求，到数就停。" : "")
      + "\n任务在新开的控制台窗口里跑，关掉那个窗口它就会停。";
    openModal({
      title: "启动扩容",
      msg: msg,
      hint: "今日配额上限 " + (perDay === null ? "—" : fmt(perDay)) + " 次命令/日"
        + "（已用 / 剩余这一层读不到，只给上限）。请求带 confirm；缺了服务端直接拒。",
      ok: "启动",
      onOk: function () {
        /* 自己收弹层：`startCrawl` 里那次 paint 会整页重画，返回 false 免得关两次。 */
        state.modal = null;
        startCrawl();
        return false;
      }
    });
  }

  /** 第二下：真发 `POST /api/admin/action`（`action="crawl-start"`）。
   *  `code===0` ⇒ 重取 `/api/admin`（批次区变了）并显示「批次 N 已建」；
   *  `code!==0` ⇒ 把服务端的 `error` / `stderr` **原文**贴出来（不吞、不改写）。 */
  async function startCrawl() {
    if (state.busy.crawl) return;
    state.busy.crawl = true;
    paint();
    var result = null;
    try {
      result = await postAction(crawlPayload());
    } catch (error) {
      result = { code: null, error: error.message };
    }
    state.busy.crawl = false;
    var ok = Boolean(result && result.code === 0);
    if (ok) {
      var batchId = crawlReceiptBatch(result);
      await refresh();
      if (batchId === null || batchId === undefined) batchId = newestBatchId();
      setBand("批次 " + (batchId === null || batchId === undefined
        ? "已建" : "#" + fmt(batchId) + " 已建")
        + "（`mm-crawl --start` 退出码 0；批次区已重取）", false);
    } else {
      setBand(resultText("扩容", result), true);
    }
    /* C 级：启动扩容会真抓、消耗配额 ⇒ 结果框；正文用 band 那句（成功时带批次号）。 */
    showResult("扩容", ok, state.band ? state.band.text : resultSummary("扩容", result, ok),
      result && result.commands);
    paint();
  }

  /** 输入时**只改这几个读数**，不重画（重画会丢焦点 / 光标，与名单框同一条理由）。 */
  function syncCrawlForm() {
    var hint = document.getElementById("crawlSeedHint");
    if (hint) {
      hint.textContent = String(crawlSeeds().length)
        + " 个种子 · 逗号分隔；链接会先展开成对象";
    }
    /* 跳数框**跟着「关注网扩散」走**：不勾扩散时它没有任何作用，所以灰着；
       灰着时值仍留着（重新勾回来还是用户填的那个数）。 */
    var hops = document.getElementById("crawlHops");
    if (hops) {
      hops.disabled = !state.crawl.expandFollow;
      hops.setAttribute("title", CRAWL_WHY.hops);
    }
    var est = document.getElementById("crawlEst");
    if (est) fillCrawlEstimate(est);
    var cmd = document.getElementById("crawlCmd");
    if (cmd) cmd.textContent = crawlCommandText();
    var start = document.getElementById("crawlStart");
    if (start && !state.busy.crawl) {
      start.disabled = !crawlReady();
      start.setAttribute("title", crawlStartTitle());
    }
  }

  /** 真的一格 → `--expand-follow` / `--expand-question` / `--with-comments`。
   *  勾了就带上那个参数（`crawlPayload` 里判），不勾就不带。 */
  function crawlToggle(id, label, checked, why, onChange) {
    var wrap = el("label", { class: "ck", title: why });
    var node = el("input", { type: "checkbox", id: id, title: why });
    node.checked = Boolean(checked);
    node.addEventListener("change", function (event) {
      onChange(Boolean(event.target.checked));
    });
    wrap.append(node);
    wrap.append(document.createTextNode(" " + label));
    return wrap;
  }

  function crawlForm() {
    var box = el("div", { class: "form", id: "crawlForm" });

    // 种子：`--seed TEXT`（可多次给、逗号分隔）——真输入框，形状交给命令判
    var seedRow = el("div", { class: "frow" });
    seedRow.append(el("div", { class: "flab" }, "种子"));
    var seedVal = el("div", { class: "fval" });
    var seedNode = el("input", {
      class: "in m", id: "crawlSeed", spellcheck: "false",
      title: CRAWL_WHY.seed,
      placeholder: "「内卷」，为什么年轻人越来越「卷」， https://zhihu.com/question/19551119",
      value: String(state.crawl.seed === null || state.crawl.seed === undefined
        ? "" : state.crawl.seed)
    });
    seedNode.addEventListener("input", function (event) {
      state.crawl.seed = entryValue(event.target);
      syncCrawlForm();
    });
    seedVal.append(seedNode);
    seedVal.append(el("div", { class: "fhint", id: "crawlSeedHint" },
      String(crawlSeeds().length) + " 个种子 · 逗号分隔；链接会先展开成对象"));
    seedRow.append(seedVal);
    box.append(seedRow);

    // 手段：三个开关都是真的 —— 扩散 → `--expand-follow`、跳数 → `--hops`、
    // 全部回答 → `--expand-question`、评论 → `--with-comments`。
    // **跳数只在勾了扩散时可用**（命令那边单给 `--hops` 会退 3）。
    var wayRow = el("div", { class: "frow" });
    wayRow.append(el("div", { class: "flab" }, "手段"));
    var wayVal = el("div", { class: "fval" });
    var opts = el("div", { class: "fopts" });
    opts.append(crawlToggle("crawlExpand", "关注网扩散", state.crawl.expandFollow,
      CRAWL_WHY.expand, function (on) {
        state.crawl.expandFollow = on;
        syncCrawlForm();
      }));
    var hops = el("span", { class: "ck-in", title: CRAWL_WHY.hops });
    hops.append(document.createTextNode("跳数 "));
    var hopsNode = el("input", {
      class: "numin", type: "number", min: "1", max: "6", id: "crawlHops",
      value: String(crawlHops()), title: CRAWL_WHY.hops
    });
    hopsNode.disabled = !state.crawl.expandFollow;
    hopsNode.addEventListener("input", function (event) {
      state.crawl.hops = entryValue(event.target);
      syncCrawlForm();
    });
    hops.append(hopsNode);
    opts.append(hops);
    opts.append(crawlToggle("crawlAll", "该问题下全部回答", state.crawl.expandQuestion,
      CRAWL_WHY.allAnswers, function (on) {
        state.crawl.expandQuestion = on;
        syncCrawlForm();
      }));
    opts.append(crawlToggle("crawlCm", "补抓评论", state.crawl.withComments,
      CRAWL_WHY.comments, function (on) {
        state.crawl.withComments = on;
        syncCrawlForm();
      }));
    wayVal.append(opts);
    wayRow.append(wayVal);
    box.append(wayRow);

    // 上限：条数 → `--limit`、请求数 → `--max-requests`（两个都是真控件）
    var capRow = el("div", { class: "frow" });
    capRow.append(el("div", { class: "flab" }, "上限"));
    var capVal = el("div", { class: "fcap" });
    capVal.append(document.createTextNode("最多 "));
    var limitNode = el("input", {
      class: "numin", type: "number", min: "0", id: "crawlLimit",
      value: String(state.crawl.limit === null || state.crawl.limit === undefined
        ? "0" : state.crawl.limit),
      title: "mm-crawl --start --limit N：最多扩多少条（缺省 0 = 全给的那批；>0 时截前 N 条）"
    });
    limitNode.addEventListener("input", function (event) {
      state.crawl.limit = entryValue(event.target);
      syncCrawlForm();
    });
    capVal.append(limitNode);
    capVal.append(document.createTextNode(" 条 · 最多 "));
    var reqsNode = el("input", {
      class: "numin", type: "number", min: "0", id: "crawlReqs",
      title: CRAWL_WHY.reqs, placeholder: "—",
      value: crawlMaxRequests() ? String(crawlMaxRequests()) : ""
    });
    reqsNode.addEventListener("input", function (event) {
      state.crawl.maxRequests = entryValue(event.target);
      syncCrawlForm();
    });
    capVal.append(reqsNode);
    capVal.append(document.createTextNode(" 次请求"));
    capRow.append(capVal);
    box.append(capRow);

    // 预估：能算的给真值，算不出的写 — 并说明为什么算不出
    var estRow = el("div", { class: "frow" });
    estRow.append(el("div", { class: "flab" }, "预估"));
    var estVal = el("div", { class: "fval" });
    var est = el("div", { class: "estimate", id: "crawlEst" });
    fillCrawlEstimate(est);
    estVal.append(est);
    estVal.append(el("div", { class: "fhint" },
      "「展开多少人」算不出来：展开在命令里做，页面拿不到预估值；"
      + "「约 N 次请求」取 --max-requests（没填就是 —）。"));
    estRow.append(estVal);
    box.append(estRow);

    // [启动任务]：种子非空 且 --limit > 0 才亮；第一下只开弹层
    var startRow = el("div", { class: "startrow" });
    var startNode = el("button", {
      class: "btn dark", id: "crawlStart", title: crawlStartTitle()
    }, state.busy.crawl ? "执行中…" : "启动任务");
    if (state.busy.crawl) startNode.disabled = true;
    else {
      startNode.disabled = !crawlReady();
      startNode.addEventListener("click", openCrawlModal);
    }
    startRow.append(startNode);
    box.append(startRow);

    var caveat = el("div", { class: "mnote wide" });
    caveat.append(richText(
      "七格全是真的（种子 / 上限·条数 / 上限·请求数 / 全部回答 / 关注网扩散 / 跳数 / 补抓评论），"
      + "对的是 `mm-crawl` 的真参数：`--seed`（`url_token` / 知乎链接 / 一句话关键词；"
      + "关键词底层没有搜索 API ⇒ 退 3）/ `--limit` / `--max-requests` / `--expand-question` / "
      + "`--expand-follow` / `--hops`（1..6，只跟 `--expand-follow` 走）/ `--with-comments`。"
      + "两件算不出来的照实说：**展开多少人**（扩散 / 翻页在命令里做，页面拿不到预估值）、"
      + "**今日配额已用 / 剩余**（`mm-quota` 的 `rows` 为空，只给上限）。"
      + "扩散还要求至少一颗 `user` 种子（`url_token` 或 `/people/` 链接）——种子全是回答 / 文章"
      + "链接时命令那边会退 3，页面不替你判形状。"));
    var cmdLine = el("div", { class: "fhint" });
    cmdLine.append(document.createTextNode("命令行的那一份（和表单同步）："));
    cmdLine.append(el("span", { class: "mono", id: "crawlCmd" }, crawlCommandText()));
    caveat.append(cmdLine);
    box.append(caveat);
    return box;
  }

  function batchBlock() {
    var d = data();
    var batch = d.batch || {};
    var box = el("div");

    /* ① 表单（稿子的四段）——扩容就该从"发起一次抓取"开始，不是从读批次开始。 */
    box.append(crawlForm());

    /* ② 进行中：批次读数挪到表单下面单独一节。这一节只回答「还在跑吗、跑到哪」，
       起任务的位置在表单里（[启动任务] 第一下只开弹层，见 `openCrawlModal`）。 */
    var sec = el("div", { class: "sec-h" });
    sec.append(el("span", {}, "进行中"));
    sec.append(el("span", { class: "ln" }));
    box.append(sec);

    if (batch.error) {
      box.append(el("div", { class: "warnline" }, "mm-batch 读不到：" + text(batch.error)));
    }

    var row = el("div", { class: "rowin", style: "margin-top:12px" });
    row.append(actButton("batch-list", "sm lite", "刷新批次", { action: "batch-list" },
      { title: "mm-batch --list --json（读命令：不改盘，也不写审计）" }));
    row.append(el("span", { class: "mnote" },
      "by_state 与 batches 来自同一条 --json；这一格只重取，不另算"));
    box.append(row);

    var rd3 = el("div", { class: "rd3" });
    rd3.append(reading("进行中", fmt(batch.running), "by_state.running"));
    rd3.append(reading("被打断", fmt(batch.interrupted),
      "by_state.interrupted（user / killed / crash）"));
    rd3.append(reading("做失败", fmt(batch.failed), "by_state.failed"));
    box.append(rd3);
    box.append(el("div", { class: "concl" },
      "「被打断」与「做失败」分开：前者是叫停 / 硬杀 / 崩溃，后者是抓取或写库出错——"
      + "合成一个数就分不清该重试还是该修。"));

    var states = batch.by_state || {};
    var others = Object.keys(states).filter(function (name) {
      return name !== "running" && name !== "interrupted" && name !== "failed";
    });
    if (others.length) {
      var readings = el("div", { class: "readings" });
      others.forEach(function (name, index) {
        if (index) readings.append(el("span", { class: "s" }, "·"));
        readings.append(el("span", {}, batchStateMeta(name).label + " "));
        readings.append(el("b", {}, fmt(states[name])));
      });
      box.append(readings);
    }

    box.append(batchTable(batch.rows || []));
    return box;
  }

  function batchTable(rows) {
    var table = el("table", { class: "tbl", style: "margin-top:12px" });
    var head = el("tr");
    ["批次", "种类", "状态", "进度", "成功", "失败", "发起", "更新"].forEach(function (label) {
      head.append(el("th", {}, label));
    });
    var thead = el("thead");
    thead.append(head);
    table.append(thead);

    var body = el("tbody");
    if (!rows.length) body.append(emptyRow(8, "这个库还没有批次（`mm-crawl --start` 会建第一个）。"));
    rows.forEach(function (row) {
      var line = el("tr");
      line.append(el("td", { class: "mono", style: "font-size:11px;color:var(--ink)" },
        "#" + fmt(row.id)));
      line.append(el("td", {}, text(row.kind)));
      var status = el("td");
      var meta = batchStateMeta(row.state);
      status.append(el("span", { class: "st " + meta.cls }, meta.label));
      if (row.interrupted_reason) {
        status.append(el("div", { class: "stnote" },
          "中断原因：" + (INTERRUPTED[String(row.interrupted_reason)]
            || text(row.interrupted_reason))));
      }
      if (row.parent_batch !== null && row.parent_batch !== undefined) {
        status.append(el("div", { class: "stnote" }, "重试批：parent_batch " + fmt(row.parent_batch)));
      }
      line.append(status);
      line.append(el("td", { class: "mono", style: "font-size:11px" },
        fmt(row.done) + "/" + fmt(row.total)));
      line.append(el("td", { class: "mono", style: "font-size:11px" }, fmt(row.succeeded)));
      line.append(el("td", { class: "mono", style: "font-size:11px" }, fmt(row.failed)));
      line.append(el("td", {}, text(row.initiator_name)));
      line.append(el("td", { class: "tm" }, text(row.updated_at)));
      body.append(line);
    });
    table.append(body);
    return table;
  }

  /* 稿子的「处理」（`24` L974+）：**粘贴名单 → 预检 → 收录 / 重抓 / 删除**。
     命令面三件事都有（`mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete --yes`），
     预检走 `mm-status --ids --json`（只读）。菜单是**真接的**：

     * 名单框里的每一行按 `mm-status --ids` 的清单格式写（`kind src_id`）；
       预检由服务端把名单按 kind 分组写成临时文件再跑命令（命令**一次只判一个 kind**），
       表里每一行的「预检」都是命令那一条 `items[]` 的字段，**不由页面猜**。
     * 三颗动作**默认熄着**：没预检 / 预检没全过 / 名单改过 / 这一类 0 条，四挡各有
       `title` 说清是哪一挡（不是一句"不可用"）。点亮后点第一下只开弹层，弹层里
       再点才发（请求带 `confirm`；服务端缺它直接拒），一条命令一个提交点。
     * 稿子还收「一条知乎链接」（`kind=url`）：`mm-corpus-*` 的 positional kind 没有
       `url` 这个类，所以这一路**照实不做**，写在名单框下面。 */

  function procCounts() {
    var counts = state.proc.counts || {};
    return {
      total: Number(counts.total || 0), in_store: Number(counts.in_store || 0),
      missing: Number(counts.missing || 0), tombstone: Number(counts.tombstone || 0),
      format: Number(counts.format || 0), refused: Number(counts.refused || 0),
      add: Number(counts.add || 0), refresh: Number(counts.refresh || 0),
      remove: Number(counts.remove || 0)
    };
  }

  function procDirty() {
    return state.proc.rows !== null && state.proc.text !== state.proc.checked;
  }

  function procHintText() {
    if (state.proc.rows === null) return "";
    if (procDirty()) return "名单改过 · 还没预检";
    return "预检过的是这一版名单（" + fmt(procCounts().total) + " 条）";
  }

  function procStateMeta(row) {
    var pair = text(row.kind) + " " + text(row.src_id);
    if (row.state === "in_store") {
      var zones = (row.workspaces || []).map(function (one) {
        return text(one.name || one.ws_id);
      });
      return {
        label: "已在库", cls: "lib",
        note: pair + " · " + fmt(row.versions) + " 个版本 · "
          + (zones.length ? ("还在 " + zones.join("、")) : "不在任何可见区")
      };
    }
    if (row.state === "tombstone") {
      return {
        label: "墓碑", cls: "lib",
        note: pair + " · 库里没有活行，有 " + fmt(row.versions)
          + " 个版本 · 收录会再入一次"
      };
    }
    if (row.state === "missing") {
      return {
        label: "认得", cls: "ok",
        note: pair + " · 库里没有，标题要抓回来才有"
      };
    }
    if (row.state === "refused") {
      return { label: "命令拒绝", cls: "bad", note: text(row.reason) };
    }
    return { label: "格式错", cls: "bad", note: text(row.reason) };
  }

  function procPreviewRow(row) {
    var line = el("tr");
    line.append(el("td", {
      class: "mono",
      style: "font-size:9.5px;color:var(--faint);padding-top:9px"
    }, (row.index < 10 ? "0" : "") + fmt(row.index)));

    var given = el("td");
    given.append(el("span", { class: "pk" }, text(row.raw)));
    line.append(given);

    var meta = procStateMeta(row);
    var fate = el("td");
    fate.append(el("span", { class: "fate " + meta.cls }, meta.label));
    fate.append(el("div", { class: "fhint2" }, meta.note));
    line.append(fate);

    var able = el("td");
    if (row.state === "in_store") {
      able.append(el("span", { class: "abil on" }, "重抓"));
      able.append(el("span", { class: "abil on" }, "删除"));
    } else if (row.state === "missing" || row.state === "tombstone") {
      able.append(el("span", { class: "abil on" }, "收录"));
    } else {
      able.append(el("span", { class: "abil none" }, "—"));
    }
    line.append(able);
    return line;
  }

  function procPreviewTable() {
    var rows = state.proc.rows || [];
    var table = el("table", { class: "tbl ptbl" });
    var thead = el("thead");
    var head = el("tr");
    head.append(el("th", { style: "width:26px" }, "#"));
    head.append(el("th", { style: "width:330px" }, "你给的"));
    head.append(el("th", {}, "预检"));
    head.append(el("th", { style: "width:160px" }, "可用于"));
    thead.append(head);
    table.append(thead);
    var body = el("tbody");
    if (!rows.length) {
      body.append(emptyRow(4, "框里是空的。粘几个键进来。"));
    }
    rows.forEach(function (row) { body.append(procPreviewRow(row)); });
    table.append(body);
    return table;
  }

  /*: 稿子 `24` L1059-1062 的 `.psum`：一整句 `<span>` 里是
     「N 条 · N 条认得 · N 条已在库 · N 条格式错」，行尾再挂一个 `.pgo`「选动作 ↓」
     （`.pgo` 有 `margin-left:auto`，所以它自己会被推到最右）。分隔符是 `.s` 的「·」。 */
  function procSummary() {
    var c = procCounts();
    var line = el("div", { class: "psum" });
    var sentence = el("span");
    function part(count, label) {
      sentence.append(el("b", {}, fmt(count)));
      sentence.append(el("span", {}, " " + label));
    }
    part(c.total, "条");
    sentence.append(el("span", { class: "s" }, "·"));
    part(c.missing + c.tombstone, "条认得");
    sentence.append(el("span", { class: "s" }, "·"));
    part(c.in_store, "条已在库");
    sentence.append(el("span", { class: "s" }, "·"));
    part(c.format, "条格式错");
    if (c.refused) {
      /* 稿子没有这一格：`mm-status --ids` 会逐行拒绝（比如一次只认一个 kind），
         拒绝的行既不是"格式错"也不是"认得"，不说就会凭空少几个数。 */
      sentence.append(el("span", { class: "s" }, "·"));
      part(c.refused, "条被命令拒绝");
    }
    line.append(sentence);
    line.append(el("span", { class: "pgo", title: "三颗动作在下面" }, "选动作 ↓"));
    return line;
  }

  function procSection(number, title) {
    var node = el("div", { class: "sec-h" });
    node.append(el("span", { class: "n" }, number));
    node.append(el("span", {}, title));
    node.append(el("span", { class: "ln" }));
    return node;
  }

  var PROC_ACTIONS = [
    { code: "add", action: "corpus-add", label: "收录", verb: "mm-corpus-add",
      desc: "从平台取进来 · 消耗配额 · 慢 · 进「进行中」" },
    { code: "refresh", action: "corpus-update", label: "重抓", verb: "mm-corpus-update",
      desc: "再观测一次 · 只追加新版本 · 不覆盖旧版" },
    { code: "remove", action: "corpus-delete", label: "删除", verb: "mm-corpus-delete",
      desc: "加墓碑 · 可恢复 · 旧值 mm-version 读得到" }
  ];

  /** 这三颗动作**为什么现在点不动**——四挡顺序判断，每一挡都是一条真实约束。 */
  function procActionState(meta) {
    var n = procCounts()[meta.code];
    var proc = state.proc;
    var why;
    if (proc.rows === null) {
      why = "还没预检：先点「预检」跑 mm-status --ids（只读，不写 app.db / 语料 / 审计）";
    } else if (!proc.ok) {
      why = "预检没全过：" + text(proc.error || "有一组被命令拒绝") + "——预检不过不亮";
    } else if (procDirty()) {
      why = "名单改过，还没重新预检：现在这份结果对应的是上一版名单";
    } else if (!n) {
      var c = procCounts();
      why = "这份名单里没有这种行（可收录 " + fmt(c.add) + " / 可重抓 "
        + fmt(c.refresh) + " / 可删除 " + fmt(c.remove) + " 条）";
    } else {
      why = "点第一下只开弹层；弹层里再点才真跑 " + meta.verb + "（一条一条，共 "
        + fmt(n) + " 次命令）";
    }
    return { n: n, enabled: proc.rows !== null && proc.ok && !procDirty() && n > 0,
             why: why };
  }

  function procTargets(code) {
    var rows = state.proc.rows || [];
    return rows.filter(function (row) {
      if (code === "add") return row.state === "missing" || row.state === "tombstone";
      return row.state === "in_store";
    }).map(function (row) {
      return { kind: String(row.kind), src_id: String(row.src_id) };
    });
  }

  function syncProcButtons() {
    PROC_ACTIONS.forEach(function (meta) {
      var node = document.getElementById("proc-" + meta.code);
      if (!node) return;
      var one = procActionState(meta);
      node.disabled = !one.enabled;
      node.title = one.why;
      node.textContent = meta.label + " " + fmt(one.n) + " 条";
    });
    var hint = document.getElementById("pDirty");
    if (hint) hint.textContent = procHintText();
  }

  function procActionCard(meta) {
    var one = procActionState(meta);
    var card = el("div", { class: "actcard" + (one.enabled ? "" : " dis") });
    var button = el("button", {
      class: "btn", id: "proc-" + meta.code, disabled: !one.enabled, title: one.why
    }, meta.label + " " + fmt(one.n) + " 条");
    /* 处理器**一律挂上**：名单一改 `syncProcButtons()` 会原地开关这颗按钮，
       不重画（重画会丢焦点 / 光标）；能不能点由点击那一刻再判一次。 */
    button.addEventListener("click", function () {
      var now = procActionState(meta);
      if (!now.enabled) return;
      openProcModal(meta, now.n);
    });
    card.append(button);
    card.append(el("div", { class: "ad" }, meta.desc));
    return card;
  }

  function openProcModal(meta, n) {
    var items = procTargets(meta.code);
    var notes = {
      add: "每条都要从平台抓一次；抓不到就那一条失败（语料零字节变动），失败原因逐条回在下面。",
      refresh: "每条只追加一个新版本，旧版本一条都不动；主库本来没有的会当首次入库。",
      remove: "每条加一条墓碑（可恢复）：行段字节不动，旧值 `mm-version` 读得到；"
        + "`user` 走 K1–K6 级联。不可逆，所以这是第二道门。"
    };
    openModal({
      title: meta.label + " " + fmt(n) + " 条",
      msg: "把 " + fmt(n) + " 条交给 **" + meta.verb + "**：命令一次只吃一个 "
        + "`kind src_id`，所以是 **" + fmt(n) + " 次命令、逐条跑**。\n" + notes[meta.code],
      hint: "这一下只是别误触：弹层里再点才发（请求带 confirm，服务端缺它直接拒）。",
      ok: "开始" + meta.label,
      onOk: function () {
        runProc(meta, items);
        return true;
      }
    });
  }

  async function runProc(meta, items) {
    var key = "proc-" + meta.code;
    if (state.busy[key]) return;
    state.busy[key] = true;
    paint();
    var result = null;
    try {
      result = await postAction({ action: meta.action, items: items, confirm: true });
    } catch (error) {
      result = { code: null, error: error.message };
    }
    state.busy[key] = false;
    /* 写完一条，预检就不成立了：**把结果作废**（三颗动作立刻回到"还没预检"那挡），
       否则下一批会拿一份过期的"在不在库"去点亮。 */
    state.proc.rows = null;
    state.proc.counts = null;
    state.proc.checked = "";
    state.proc.ok = false;
    var code = result ? result.code : null;
    var ok = Boolean(result && code === 0);
    var results = (result && result.results) || [];
    var failed = results.filter(function (one) { return one.code !== 0; });
    var text = meta.label + "：退出码 " + fmt(code)
      + (results.length ? (" · 成功 " + fmt(result.ok) + " / 失败 "
        + fmt(result.failed) + "（共 " + fmt(result.total) + " 条）") : "")
      + (failed.length ? " · 第一条失败原因：" + (failed[0].stderr || "—") : "");
    state.proc.receipt = { text: text, error: !ok };
    setBand(text, !ok);
    /* C 级：`corpus-add / update / delete` 会写语料 / 审计 ⇒ 结果框。 */
    showResult(meta.label, ok, text, result && result.commands);
    if (ok) await refresh();
    paint();
  }

  async function runProcPrecheck() {
    if (state.busy["proc-precheck"]) return;
    var submitted = String(state.proc.text || "");
    state.busy["proc-precheck"] = true;
    state.proc.receipt = null;
    paint();
    var lines = submitted.split(/\r?\n/);
    var result = null;
    try {
      result = await postAction({ action: "corpus-precheck", lines: lines });
    } catch (error) {
      result = { code: null, error: error.message };
    }
    state.busy["proc-precheck"] = false;
    state.proc.rows = (result && result.rows) || [];
    state.proc.counts = (result && result.counts) || null;
    /* `checked` 记的是**发出去的那一版**（请求在飞的时候用户还改了字，那几笔不算数）。 */
    state.proc.checked = submitted;
    state.proc.ok = Boolean(result && result.code === 0);
    state.proc.error = state.proc.ok ? null
      : ((result && (result.error || result.stderr)) || "预检没跑通");
    var c = procCounts();
    var message = state.proc.ok
      ? ("预检完成：" + fmt(c.total) + " 条 · 已在库 " + fmt(c.in_store)
        + " · 库里没有 " + fmt(c.missing) + " · 墓碑 " + fmt(c.tombstone)
        + " · 格式错 " + fmt(c.format) + " · 被命令拒绝 " + fmt(c.refused))
      : ("预检没通过：" + state.proc.error);
    setBand(message, !state.proc.ok);
    /* B 级：预检只读，但它是用户主动"要一个数" ⇒ 一句 toast（长读数在 band）。 */
    if (state.proc.ok) showToast("corpus-precheck", "预检");
    paint();
  }

  function procPrecheckButton() {
    var busy = Boolean(state.busy["proc-precheck"]);
    var button = el("button", {
      class: "btn sm dark", id: "proc-precheck", disabled: busy,
      title: "mm-status --ids --json（只读：不写 app.db、不写语料库、不写审计）"
    }, busy ? "预检中…" : "预检");
    if (!busy) button.addEventListener("click", runProcPrecheck);
    return button;
  }

  /* 名单的两个真入口（稿子 `.srcrow` 的前两颗）。**都只填框、不跑命令**：
     填完还要点「预检」，三颗动作才可能亮——中间那一步不能省，省了就变成"没预检也能点"。 */

  function setProcText(value) {
    state.proc.text = String(value === null || value === undefined ? "" : value);
    var area = document.getElementById("procKeys");
    if (area && area.value !== state.proc.text) area.value = state.proc.text;
    syncProcButtons();
  }

  async function pasteProcList() {
    var api = navigator.clipboard;
    if (!api || typeof api.readText !== "function") {
      setBand("这个浏览器不给读剪贴板（navigator.clipboard.readText 不可用）——手粘吧。", true);
      paint();
      return;
    }
    try {
      var raw = await api.readText();
      var lines = String(raw).split(/\r?\n/).filter(function (one) { return one.trim(); });
      setProcText(raw);
      setBand("从剪贴板读了 " + fmt(lines.length) + " 行——还要点「预检」才算数", false);
    } catch (error) {
      setBand("剪贴板读不到：" + (error && error.message ? error.message : error), true);
    }
    paint();
  }

  function readProcCsv(file) {
    var reader = new FileReader();
    reader.onload = function () {
      var raw = String(reader.result === null || reader.result === undefined ? "" : reader.result);
      var lines = raw.split(/\r?\n/).map(function (one) {
        var line = one.trim().replace(/^"|"$/g, "");
        if (!line) return "";
        /* CSV 的 `answer,12345` → 命令认的 `answer 12345`：只换**第一个**分隔符，
           后面的逗号留着不动（宁可让预检判「格式错」，也不猜用户的意思）。 */
        return line.replace(/[,\t]/, " ").replace(/\s+/g, " ").trim();
      }).filter(function (one) { return Boolean(one); });
      setProcText(lines.join("\n"));
      setBand("从 " + file.name + " 读了 " + fmt(lines.length) + " 行——还要点「预检」才算数", false);
      paint();
    };
    reader.onerror = function () {
      setBand("这个文件读不出来：" + file.name, true);
      paint();
    };
    reader.readAsText(file);
  }

  function processBlock() {
    var box = el("div");
    var proc = state.proc;

    box.append(procSection("01", "给一批键"));
    /* 稿子 `24` L1044-1049 的 `.srcrow`：三个入口 + 一句提示 + 一个隐藏的 file input。
       「粘贴名单」「选 CSV」是真的（都在浏览器里读，不碰后端）；
       「从总库结果带过来」缺一份键列表——载荷里没有它，所以那一颗灰着。 */
    var srcrow = el("div", { class: "srcrow" });
    var pasteBtn = el("button", {
      class: "btn sm lite", id: "procPaste",
      title: "读剪贴板（navigator.clipboard.readText）填进名单框；读进来还要点「预检」才算数"
    }, "粘贴名单");
    pasteBtn.addEventListener("click", pasteProcList);
    srcrow.append(pasteBtn);
    var csvBtn = el("button", {
      class: "btn sm lite", id: "procCsv",
      title: "选一个 .csv：每行第一个逗号 / 制表符换成空格（命令认 `kind src_id`），"
        + "表头行会被预检判成「格式错」"
    }, "选 CSV");
    csvBtn.addEventListener("click", function () {
      var input = document.getElementById("procCsvFile");
      if (input) input.click();
    });
    srcrow.append(csvBtn);
    srcrow.append(el("button", {
      class: "btn sm lite", id: "procMainlib", disabled: true,
      title: "缺一份「总库结果」的键列表：这一层没有把总库选区带过来的接口"
        + "（`/api/admin` 的载荷里没有它），所以这一格灰着"
    }, "从总库结果带过来"));
    srcrow.append(el("span", { class: "mnote" },
      "每行一个键（`kind src_id`，与 `mm-status --ids` 同格式；一次最多 1000 条）；"
      + "`#` 开头是注释。稿子的「一条知乎链接」这里不收：命令面没有 url 这个 kind。"));
    var fileInput = el("input", {
      type: "file", id: "procCsvFile", accept: ".csv,text/csv", hidden: true
    });
    fileInput.addEventListener("change", function (event) {
      var file = event.target.files && event.target.files[0];
      if (file) readProcCsv(file);
    });
    srcrow.append(fileInput);
    box.append(srcrow);

    var area = el("textarea", {
      class: "kin", id: "procKeys", spellcheck: "false",
      placeholder: "answer 117837575\narticle 2041918827332720566"
    });
    area.value = proc.text || "";
    /* 打字**不重画**：只把三颗按钮与脏标记原地开关（重画会丢焦点和光标）。 */
    area.addEventListener("input", function (event) {
      state.proc.text = entryValue(event.target);
      syncProcButtons();
    });
    box.append(area);

    var foot = el("div", { class: "kinfoot" });
    foot.append(procPrecheckButton());
    foot.append(el("span", { class: "mnote", id: "pDirty" }, procHintText()));
    box.append(foot);

    box.append(procSection("02", "逐行预检"));
    if (proc.rows === null) {
      box.append(el("div", { class: "mnote wide" },
        "还没有预检。点上面的「预检」跑 `mm-status --ids --json`（只读）——它给每行"
        + "「在库 / 墓碑 / 库里没有 / 版本数 / 还在哪些区」；三颗动作只认这一份结果。"));
    } else {
      box.append(procSummary());
      box.append(procPreviewTable());
      if (!proc.ok) {
        box.append(el("div", { class: "warnline" },
          "预检没全过：" + text(proc.error) + "——有行被命令拒绝，所以三颗动作都不点亮。"));
      }
    }

    box.append(procSection("03", "选动作"));
    box.append(el("div", { class: "mnote" },
      "三个动作并排，选之前不预设；同一份名单，它们认的行不一样。"
      + "「停用」的原因写在按钮的 title 里（没预检 / 预检没过 / 名单改过 / 这一类 0 条）。"));
    var grid = el("div", { class: "actgrid" });
    PROC_ACTIONS.forEach(function (meta) { grid.append(procActionCard(meta)); });
    box.append(grid);

    if (proc.receipt) {
      box.append(el("div", { class: proc.receipt.error ? "warnline" : "rcline",
        style: "margin-top:10px" }, proc.receipt.text));
    }
    return box;
  }

  /* ============================================================ ③ 维护（体检 / 改盘 / 备份 / 陈旧）

   * 载荷：`verify`（ok / checked / head / projections / gaps）、`stale`（buckets /
   * commits）。`mm-verify` **不写审计**（B-14）⇒ 没有"上次体检时间"这一格，
   * 用 `disabled.last_checkup` 明确说清（原因来自载荷）。
   */

  function maintBody() {
    var d = data();
    var verify = d.verify || {};
    var notes = d.notes || {};
    var box = el("div");

    // ---- 体检
    var block1 = el("div", { class: "blk" });
    block1.append(headBlock("体检", "结构 / 实体 / 缺口"));
    var row1 = el("div", { class: "rowin" });
    row1.append(actButton("verify", "sm dark", "运行体检", { action: "verify" },
      { title: "mm-verify --json（读命令：不写审计）" }));
    row1.append(el("span", { class: "mnote" },
      "它只回答结构 / 实体 / 缺口：全空列、悬空外键、缺向量都不是它的判据"));
    block1.append(row1);
    // `mm-verify` 在有缺口时**退出码非 0**，但读数仍然给了 stdout（views.admin 把
    // `error` 填成 stdout 那份 JSON）。所以只有"什么都没读到"（ok 为空）才当读失败；
    // 有缺口时下面那三格与 gaps 表就是读数本身。
    if (verify.error && (verify.ok === null || verify.ok === undefined)) {
      block1.append(el("div", { class: "warnline" }, "mm-verify 读不到：" + text(verify.error)));
    } else if (verify.error) {
      block1.append(el("div", { class: "mnote wide" },
        "mm-verify 的退出码非 0（有缺口时它就是这样），读数仍给了 stdout："
        + "这一页读的是那份 JSON，不是退出码。"));
    }
    var rd3 = el("div", { class: "rd3" });
    rd3.append(reading("检查条数", fmt(verify.checked), "verified.checked"));
    rd3.append(reading("缺口", fmt((verify.gaps || []).length), "gaps 的行数"));
    rd3.append(reading("结论", verify.ok === true ? "一致" : (verify.ok === false ? "有缺口" : "—"),
      "verified.ok"));
    block1.append(rd3);
    block1.append(richBlock("div", "concl", conclusionText(verify)));
    block1.append(defectsBlock(d.defects, d.defects_error, verify));
    var gaps = verify.gaps || [];
    if (gaps.length) block1.append(gapTable(gaps));
    var checkupEntry = disabledEntry("last_checkup");
    if (checkupEntry) {
      var row2 = el("div", { class: "rowin", style: "margin-top:10px" });
      row2.append(notice(checkupEntry));
      block1.append(row2);
    }
    box.append(block1);

    // ---- 整理索引 / 压缩（改盘）
    var block2 = el("div", { class: "blk danger" });
    block2.append(headBlock("整理索引 / 压缩", "改盘 · 弹层确认"));
    block2.append(projectionsTable(verify.projections || {}));
    var row3 = el("div", { class: "rowin", style: "margin-top:10px" });
    row3.append(confirmButton("rebuild", "重建索引", function () {
      runAction("rebuild", { action: "rebuild", confirm: true }, "重建索引");
    }, { hint: "改盘：mm-rebuild 重写索引与投影；弹层里再点才执行" }));
    row3.append(confirmButton("compact", "压缩", function () {
      runAction("compact", { action: "compact", confirm: true }, "压缩");
    }, { hint: "改盘：mm-compact 回收派生结构里的墓碑旧项，并出一份「库为什么这么大」的账；"
             + "**v1 不重写段文件、目录不会变小**（别指望点完盘上变小）" }));
    block2.append(row3);
    if (notes.destructive) {
      block2.append(richBlock("div", "mnote wide", notes.destructive));
    }
    box.append(block2);

    // ---- 备份 / 恢复
    var block3 = el("div", { class: "blk" });
    block3.append(headBlock("备份 / 恢复", "快照是一个目录，不带索引"));
    block3.append(backupForm());
    box.append(block3);

    // ---- 陈旧读数
    box.append(readingsBlock(d.stale || {}));
    return box;
  }

  function conclusionText(verify) {
    if (verify.ok === true) {
      return "投影与事实来源对拍通过（gaps 为空）。**这一句只说投影**：悬空引用 / "
        + "缺向量 / 多版本不是它的判据，看下面那三格。";
    }
    if (verify.ok === false) {
      return "有缺口：" + fmt((verify.gaps || []).length) + " 条，逐条列在下面。";
    }
    return "载荷里没有结论（ok 是空的）：先看上面的 error。";
  }

  /** 维护面的**缺陷读数**（`mm-info --json → defects`）：多版本 / 无向量 / 悬空。
   *
   *  为什么必须和 `gaps` 并排：`gaps`（`mm-verify`）量的是**投影完整性**，
   *  这三格量的是**悬空引用 / 缺向量 / 多版本**——同一个库可以 `gaps` 为空而
   *  这三格不为零。只报 `gaps` 会把"库很干净"读出来，那是错的。
   *  三个数都是载荷里的原值（`views._defect_counts` 与完好度共用一份归一）；
   *  命令没读到时写"读不到"，**不编 0**。 */
  function defectsBlock(defects, error, verify) {
    var block = el("div");
    if (error || !defects) {
      block.append(el("div", { class: "warnline", style: "margin-top:12px" },
        "mm-info 读不到缺陷读数：" + text(error || "载荷里没有 defects")));
      return block;
    }
    var total = Number(defects.multi_version || 0) + Number(defects.no_vector || 0)
      + Number(defects.dangling || 0);
    block.append(richBlock("div", "mnote wide",
      "下面三格是 `mm-info --json → defects`：**悬空引用 / 缺向量 / 多版本**。"
      + "它们与上面的 gaps 不是一个判据——gaps 量投影完整性（派生结构对不上事实来源），"
      + "属于引用与向量的那类缺陷不计进去。所以 gaps 为空不代表这三格为零。"));
    var rd3 = el("div", { class: "rd3" });
    rd3.append(reading("多版本", fmt(defects.multi_version),
      "mm-info → defects.multi_version"));
    rd3.append(reading("无向量", fmt(defects.no_vector),
      "mm-info → defects.no_vector"));
    rd3.append(reading("悬空", fmt(defects.dangling),
      "mm-info → defects.dangling"));
    block.append(rd3);
    block.append(el("div", { class: "concl" },
      "这三格合计 " + fmt(total) + " 处；上面体检的缺口是 "
      + fmt((verify.gaps || []).length) + " 条。两个数回答的不是一件事。"));
    return block;
  }

  function gapTable(gaps) {
    var wrap = el("div");
    var table = el("table", { class: "tbl", style: "margin-top:10px;max-width:620px" });
    var head = el("tr");
    ["kind", "src_id", "缺什么"].forEach(function (label) { head.append(el("th", {}, label)); });
    var thead = el("thead");
    thead.append(head);
    table.append(thead);
    var body = el("tbody");
    gaps.slice(0, 20).forEach(function (gap) {
      var line = el("tr");
      line.append(el("td", { class: "mono", style: "font-size:10px" }, text(gap.kind)));
      line.append(el("td", { class: "mono", style: "font-size:10px" }, text(gap.src_id)));
      line.append(el("td", { class: "mono", style: "font-size:10px" },
        (gap.missing || []).join("、")));
      body.append(line);
    });
    table.append(body);
    wrap.append(table);
    if (gaps.length > 20) {
      wrap.append(el("div", { class: "mnote" },
        "只列前 20 条，载荷里一共 " + fmt(gaps.length) + " 条。"));
    }
    return wrap;
  }

  function projectionsTable(projections) {
    var names = Object.keys(projections);
    if (!names.length) {
      return el("div", { class: "mnote" },
        "载荷里 verify.projections 是空的：没有可列的索引读数（不是「没有索引」）。");
    }
    var table = el("table", { class: "tbl", style: "max-width:520px" });
    var head = el("tr");
    head.append(el("th", {}, "索引 / 投影"));
    head.append(el("th", {}, "条目"));
    var thead = el("thead");
    thead.append(head);
    table.append(thead);
    var body = el("tbody");
    names.forEach(function (name) {
      var line = el("tr");
      line.append(el("td", { class: "mono", style: "font-size:11px;color:var(--ink)" }, name));
      line.append(el("td", { class: "mono", style: "font-size:11px" }, fmt(projections[name])));
      body.append(line);
    });
    table.append(body);
    return table;
  }

  function backupForm() {
    var form = el("div", { class: "form" });

    // ---- 拍快照：`mm-snapshot --out <目录>`
    var row1 = el("div", { class: "frow" });
    row1.append(el("div", { class: "flab" }, "快照"));
    var value1 = el("div", { class: "fval" });
    var input1 = el("input", {
      class: "in m", type: "text", spellcheck: "false",
      value: state.target.snapshot || "",
      placeholder: "目标目录，例如 D:\\sentidb\\backup\\刚才那一份"
    });
    input1.addEventListener("input", function (event) {
      state.target.snapshot = entryValue(event.target);
    });
    value1.append(input1);
    value1.append(el("div", { class: "fhint" },
      "mm-snapshot --out <目录>：快照是一个目录，不是一个文件；它不带索引"));
    var acts1 = el("div", { class: "dacts", style: "margin-top:8px" });
    acts1.append(confirmButton("snapshot", "拍快照", snapshotNow, {
      modalTitle: "拍快照",
      modalMsg: "往 **" + (state.target.snapshot || "（还没填目录）") + "** 写一份快照。\n"
        + "它改盘：请求带 confirm，服务端缺了不执行。",
      hint: "mm-snapshot --out <目录>：快照不带索引"
    }));
    value1.append(acts1);
    row1.append(value1);
    form.append(row1);

    // ---- 恢复：`mm-restore --store D --from DIR --to DIR [--force] [--no-rebuild] [--dry-run]`
    var row2 = el("div", { class: "frow" });
    row2.append(el("div", { class: "flab" }, "恢复"));
    var value2 = el("div", { class: "fval" });

    var fromInput = el("input", {
      class: "in m", type: "text", spellcheck: "false",
      value: state.target.restoreFrom || "",
      placeholder: "快照目录（--from，含 SNAPSHOT.json 的那个）"
    });
    fromInput.addEventListener("input", function (event) {
      state.target.restoreFrom = entryValue(event.target);
    });
    value2.append(fromInput);

    var toInput = el("input", {
      class: "in m", type: "text", spellcheck: "false",
      value: state.target.restoreTo || "",
      placeholder: "恢复到哪个目录（--to，可以还不存在）"
    });
    toInput.style.marginTop = "6px";
    toInput.addEventListener("input", function (event) {
      state.target.restoreTo = entryValue(event.target);
    });
    value2.append(toInput);

    value2.append(el("div", { class: "fhint" },
      "mm-restore --from <快照目录> --to <目标目录>：store_id 会变（恢复出来的是「同一份数据、"
      + "另一个库身份」）；快照不带索引，所以默认会重建"));

    var opts = el("div", { class: "fopts" });
    [["force", "覆盖目标（--force）",
      "目标非空时允许覆盖：只覆盖快照自己的文件，陌生文件一个都不删"],
     ["noRebuild", "跳过重建（--no-rebuild）",
      "快照不带索引：跳过重建，读会退化成扫描（输出里会警告）"],
     ["dryRun", "只看会做什么（--dry-run）",
      "一个字节都不写，但会把「会发生什么」列出来——所以它**也要过 confirm 这道门**"]
    ].forEach(function (spec) {
      var key = spec[0];
      var wrap = el("label", { class: "ck", title: spec[2] });
      var box = el("input", { type: "checkbox" });
      box.checked = Boolean(state.target[key]);
      box.addEventListener("change", function (event) {
        state.target[key] = Boolean(event.target.checked);
        paint();
      });
      wrap.append(box);
      wrap.append(el("span", {}, spec[1]));
      opts.append(wrap);
    });
    value2.append(opts);

    var acts2 = el("div", { class: "dacts", style: "margin-top:8px" });
    acts2.append(confirmButton("restore", "恢复", restoreNow, {
      modalTitle: "恢复",
      modalMsg: "从 **" + (state.target.restoreFrom || "（还没填快照目录）") + "**\n"
        + "恢复到 **" + (state.target.restoreTo || "（还没填目标目录）") + "**。\n"
        + (state.target.dryRun ? "这次是 --dry-run：一个字节都不写。"
          : "这会改盘：目标里的文件会被快照里的同名文件覆盖。"),
      hint: "请求带 confirm；服务端缺了不执行（--dry-run 也一样）"
    }));
    value2.append(acts2);
    row2.append(value2);
    form.append(row2);
    return form;
  }

  function snapshotNow() {
    var target = String(state.target.snapshot || "").trim();
    if (!target) {
      setBand("先填快照目录：mm-snapshot 要 --out，空的话命令会退 3。", true);
      paint();
      return;
    }
    runAction("snapshot", { action: "snapshot", target: target, confirm: true },
      "拍快照");
  }

  function restoreNow() {
    var from = String(state.target.restoreFrom || "").trim();
    var to = String(state.target.restoreTo || "").trim();
    if (!from) {
      setBand("先填「快照目录」：mm-restore 的 --from，空的话服务端会拒。", true);
      paint();
      return;
    }
    if (!to) {
      setBand("再填「恢复到哪个目录」：mm-restore 的 --to，空的话服务端会拒。", true);
      paint();
      return;
    }
    if (from.toLowerCase() === to.toLowerCase()) {
      setBand("--from 与 --to 不能是同一个目录：把快照恢复回它自己会删掉 SNAPSHOT.json，"
        + "那份快照就再也不能当快照用了。", true);
      paint();
      return;
    }
    runAction("restore", {
      action: "restore",
      source: from,
      dest: to,
      force: Boolean(state.target.force),
      no_rebuild: Boolean(state.target.noRebuild),
      dry_run: Boolean(state.target.dryRun),
      confirm: true
    }, state.target.dryRun ? "恢复（dry-run）" : "恢复");
  }

  function readingsBlock(stale) {
    var box = el("div", { class: "readings" });
    if (stale.error) {
      box.append(el("div", { class: "warnline" }, "mm-stats --stale 读不到：" + text(stale.error)));
      return box;
    }
    var buckets = stale.buckets || [];
    var line = el("div");
    line.append(el("span", {}, "陈旧读数（stale.buckets）"));
    if (!buckets.length) {
      line.append(el("span", { class: "s" }, "·"));
      line.append(el("span", {}, "载荷里没有分桶"));
    }
    box.append(line);
    buckets.forEach(function (bucket) {
      var span = el("span");
      span.append(el("span", {}, bucketSpan(bucket) + " "));
      span.append(el("b", {}, fmt(bucket.count)));
      span.append(el("span", {}, " 条"));
      box.append(span);
    });
    var commits = el("div");
    commits.append(el("span", {}, "提交点 "));
    commits.append(el("b", {}, fmt(stale.commits)));
    commits.append(el("span", { class: "s" }, "·"));
    commits.append(el("span", {}, "陈旧度 = 最后一次写进本库的时间，不是「最后抓取」"));
    box.append(commits);
    return box;
  }

  function bucketSpan(bucket) {
    var low = bucket.low_days;
    var high = bucket.high_days;
    if (low === null || low === undefined) return text(bucket.label);
    if (high === null || high === undefined) return text(bucket.label) + "（" + fmt(low) + " 天以上）";
    return text(bucket.label) + "（" + fmt(low) + "–" + fmt(high) + " 天）";
  }

  /* ============================================================ ④ 记账（审计 / 配额 / 账号）

   * 载荷：`audit.rows[]`（含 `outcome`）、`quota.*`、`accounts.items[]`。
   * 三页签照稿子（审计 / 配额 / 账号），账号那一页只读（停用/启用归守门）。
   */

  function ledgerBody() {
    var box = el("div");
    var tabs = el("div", { class: "tabs" });
    [["audit", "审计"], ["quota", "配额"], ["acct", "账号"]].forEach(function (pair) {
      var node = el("div", { class: "tab" + (state.tab.ledger === pair[0] ? " on" : "") },
        pair[1]);
      node.addEventListener("click", function () {
        state.tab.ledger = pair[0];
        state.armed = null;
        paint();
      });
      tabs.append(node);
    });
    box.append(tabs);
    if (state.tab.ledger === "quota") box.append(quotaBlock());
    else if (state.tab.ledger === "acct") box.append(acctBlock());
    else box.append(auditBlock());
    return box;
  }

  function auditBlock() {
    var d = data();
    var audit = d.audit || {};
    var rows = audit.rows || [];
    var box = el("div");
    if (audit.error) {
      box.append(el("div", { class: "warnline" }, "mm-audit 读不到：" + text(audit.error)));
    }
    var table = el("table", { class: "tbl", style: "margin-top:4px" });
    var head = el("tr");
    head.append(el("th", { style: "width:126px" }, "时间"));
    head.append(el("th", { style: "width:70px" }, "谁"));
    head.append(el("th", { style: "width:150px" }, "实体"));
    head.append(el("th", {}, "做了什么"));
    head.append(el("th", { style: "width:90px" }, "结果"));
    var thead = el("thead");
    thead.append(head);
    table.append(thead);

    var body = el("tbody");
    if (!rows.length) body.append(emptyRow(5, "载荷里没有审计行。"));
    rows.forEach(function (row) {
      var line = el("tr");
      line.append(el("td", {
        class: "mono", style: "font-size:9.5px;color:var(--faint);white-space:nowrap"
      }, text(row.at)));
      var who = el("td", { class: "who" });
      who.append(el("span", { class: "acct" }, text(row.who)));
      if (row.who_deleted) who.append(el("span", { class: "mnote" }, "（已删）"));
      line.append(who);
      line.append(el("td", { class: "mono", style: "font-size:10px" }, entityText(row)));
      var what = el("td");
      what.append(el("span", {}, text(row.cmd)));
      if (row.note) what.append(el("div", { class: "stnote" }, text(row.note)));
      line.append(what);
      var result = el("td");
      var meta = outcomeMeta(row.outcome);
      result.append(el("span", { class: "st " + meta.cls }, meta.label));
      if (row.affected_rows !== null && row.affected_rows !== undefined) {
        result.append(el("div", { class: "stnote" }, "影响行 " + fmt(row.affected_rows)));
      }
      line.append(result);
      body.append(line);
    });
    table.append(body);
    box.append(table);

    box.append(el("div", { class: "listfoot" },
      "limit " + fmt(audit.limit) + " · 载荷里 " + fmt(rows.length)
      + " 行（最新在前；读命令不写审计）"));
    box.append(el("div", { class: "mnote wide" },
      "结果列就是载荷里的 outcome（ok / failed / rejected）——"
      + "驳回、取消、运维命令都不写审计，所以这张表里也不会有它们。"));
    return box;
  }

  function entityText(row) {
    var kind = row.target_kind === null || row.target_kind === undefined
      ? "" : String(row.target_kind);
    var src = row.target_src_id === null || row.target_src_id === undefined
      ? "" : String(row.target_src_id);
    if (!kind && !src) return "—";
    if (!src) return kind;
    return kind + "/" + src;
  }

  function quotaBlock() {
    var d = data();
    var quota = d.quota || {};
    var box = el("div", { class: "quota" });
    if (quota.error) {
      box.append(el("div", { class: "warnline" }, "mm-quota 读不到：" + text(quota.error)));
    }
    var limits = quota.limits || {};
    var keys = Object.keys(limits);

    var cap = el("div", { class: "tabcap" });
    cap.append(el("span", {}, "只能读，不能调"));
    cap.append(el("span", { class: "t-mono" }, "day " + text(quota.day)));
    keys.forEach(function (key) {
      cap.append(el("span", {
        class: "t-mono",
        title: "mm-quota --json → limits[" + key + "]（config 里的阈值，页面只渲染）"
      }, key + " " + fmt(limits[key])));
    });
    box.append(cap);

    var rows = quota.rows || [];
    var table = el("table", { class: "tbl" });
    var head = el("tr");
    ["账号", "账本", "已用次", "已用字节", "日"].forEach(function (label) {
      head.append(el("th", {}, label));
    });
    var thead = el("thead");
    thead.append(head);
    table.append(thead);
    var body = el("tbody");
    if (!rows.length) body.append(emptyRow(5, "载荷里没有配额账（今天还没用过）。"));
    rows.forEach(function (row) {
      var line = el("tr");
      var who = el("td", { class: "who" });
      who.append(el("span", { class: "acct" }, text(row.who)));
      line.append(who);
      line.append(el("td", { class: "book" }, text(row.book)));
      line.append(el("td", { class: "mono", style: "font-size:11px" }, fmt(row.used_cmds)));
      line.append(el("td", { class: "mono", style: "font-size:11px" }, fmt(row.used_bytes)));
      line.append(el("td", { class: "tm" }, text(row.day)));
      body.append(line);
    });
    table.append(body);
    box.append(table);

    box.append(el("div", { class: "listfoot" },
      "两本账各一行（book = cmd / bytes）；阈值来自 mm-quota --json → limits"));
    return box;
  }

  function acctBlock() {
    var accounts = data().accounts || {};
    var items = accounts.items || [];
    var box = el("div");
    if (accounts.error) {
      box.append(el("div", { class: "warnline" }, "mm-account 读不到：" + text(accounts.error)));
    }

    var cap = el("div", { class: "tabcap" });
    var addButton = el("button", {
      class: "btn sm dark", id: "acct-add",
      title: "mm-account --add：口令在命令行里给，页面不代填"
    }, state.addOpen ? "收起新增账号命令" : "新增账号");
    addButton.addEventListener("click", function () {
      state.addOpen = !state.addOpen;
      paint();
    });
    cap.append(addButton);
    cap.append(el("span", { class: "t-mono" },
      "改角色、改口令都没有命令面；停用 / 启用有"));
    box.append(cap);

    if (state.addOpen) box.append(addAccountPanel());
    box.append(accountsTable(items));

    box.append(el("div", { class: "listfoot" },
      "共 " + fmt(accounts.total) + " 个账号 · 状态列 = `items[].status`"
      + "（active / disabled / readonly）"));
    var entry = disabledEntry("role_change");
    if (entry) {
      var row = el("div", { class: "rowin", style: "margin-top:10px" });
      row.append(notice(entry));
      box.append(row);
    }
    box.append(el("div", { class: "mnote wide" },
      "改口令不在页面里做：mm-account --passwd 是交互式读口令的，页面替它填会把口令"
      + "留在进程环境 / 日志里 —— 请到命令行里改。"));
    return box;
  }

  /** 「新增账号」为什么是一条命令而不是一个口令输入框：
   *  `mm-account --add` 的口令只有 `--password` / 环境变量 `SENTIDB_PASSWORD` 两条入口，
   *  **没有 stdin 交互**。页面代填就得让服务端把口令塞进子进程的 argv 或环境——
   *  那正是 server.py 拒绝 `--passwd` 的同一个理由（口令会留在进程环境 / 日志里）。
   *  所以这里与 `--passwd` 同一条路：给可复制的命令 + 说清口令在哪给。 */
  function addAccountPanel() {
    var box = el("div", { class: "dhit" });
    box.append(el("div", { class: "ht" }, "新增账号在命令行里跑：页面不代填口令"));
    box.append(el("div", {},
      "mm-account --add 的口令只认 --password 或环境变量 SENTIDB_PASSWORD（没有 stdin 交互）。"
      + "页面代填就得让服务端把口令塞进 argv 或子进程环境 —— 那正是 --passwd 被拒的同一个理由。"));
    box.append(el("pre", { class: "pk" },
      "$env:SENTIDB_PASSWORD = '<口令>'\nmm-account --add <名字> --role user"));
    box.append(el("div", { class: "mnote" },
      "跑完把那一行从 shell history 里清掉；要 admin 就把 --role user 换成 --role admin。"
      + "这一屏也没有 account-add 动作（server.py 的账号分支只有 enable / disable / passwd）。"));
    return box;
  }

  /* ⑤ 审批 —— **已并入守门**（稿子里它就不是独立一组）。
     这里只剩标题取值的那个小函数，`requestRow` / `asksReject` 用。 */

  function requestTitle(row) {
    var title = row.title;
    if (title === null || title === undefined || !String(title).trim()) {
      return "（申请人未提供标题）";
    }
    return String(title);
  }

  /* ============================================================ ⑥ 危险区（删账号 / 删区）

   * 稿子 `24:1371-1429`。这一组只剩**没有 undo** 的两件事（B-11：「没有 undo」那条缺口
     仍然在）：`mm-account --remove <name|id>` 删账号、`mm-workspace --delete <ws_id>` 删区。
     删一条内容不在这儿——那加的是墓碑、可恢复。

   * ## 三次确认（比改盘那四样更严，因为这两样不可逆）
   * 照稿子 `24:1404-1470`，三道门分别是：
   * 1. 在确认框里**敲出被删对象的准确名字**（输入框一直可敲，按钮灰着）；
   * 2. 名字**逐字相等**才把那颗红按钮点亮，点它算第二道；
   * 3. 点完弹一层「确定吗」（`.ovl`），弹层里再点才发。
   *   请求带 `confirm: true` + `confirm_name`。
   *    **服务端不认前端传的名字**：它自己跑 `mm-account --list` / `mm-workspace --list`
   *    再逐字比，对不上退 3 并回显"你写的 X，实际是 Y"。
   * **三道门没走完一次都不发请求**（`dangerControls` 的 `locked` / 相等判据）。

   * ## 删最后一个 admin 提前挡住
   * `mm-account --remove` 自己会拒（删掉最后一个 admin ⇒ 这个库再没人能管）。页面不等用户
   * 敲完名字才发现：选中那一个时就把按钮禁掉，并写清"先给另一个账号 admin"。

   * ## 区清单从哪来
   * 本屏载荷 `workspaces.items[]`（`views.admin` 的 `mm-workspace --list --json`，非 main、
   * 只含**自己可见的区**）。清单非空 ⇒ 照稿子给 `select.sel`；清单空/读不到 ⇒
   * 退回"直接填区 id"，**不画一个空下拉**。（以前借 `/api/landing`，那层耦合已拆。）
   */

  function zoneList() {
    var workspaces = data().workspaces || {};
    return (workspaces.items || []).filter(function (item) {
      return item && item.ws_id && item.main !== true;
    });
  }
  function zonesError() { return (data().workspaces || {}).error || null; }
  function accountItems() { return (data().accounts || {}).items || []; }

  function selectedZone() {
    var wanted = String(state.danger.zone || "");
    if (!wanted) return null;
    var list = zoneList();
    for (var i = 0; i < list.length; i += 1) {
      if (String(list[i].ws_id) === wanted) return list[i];
    }
    return null;
  }

  function selectedAccount() {
    var wanted = String(state.danger.acct || "");
    if (!wanted) return null;
    var list = accountItems();
    for (var i = 0; i < list.length; i += 1) {
      if (String(list[i].id) === wanted) return list[i];
    }
    return null;
  }

  function adminCount() {
    return accountItems().filter(function (item) {
      return String(item.role) === "admin";
    }).length;
  }

  /** 删最后一个 admin 的**提前**拦截（CLI 的判据会拒；页面先说明，别等敲完名字）。 */
  function lastAdminBlocked() {
    var account = selectedAccount();
    if (!account || String(account.role) !== "admin") return null;
    if (adminCount() > 1) return null;
    return "这是库里最后一个 admin：删掉它这个库就再没有人能管（`mm-account --remove` "
      + "自己也会拒）。先给另一个账号 admin，再来删它。";
  }

  function dangerTyped(target) {
    return target === "acct" ? String(state.danger.acctName || "")
      : String(state.danger.zoneName || "");
  }

  function setDangerTyped(target, value) {
    if (target === "acct") state.danger.acctName = value;
    else state.danger.zoneName = value;
  }

  function resetDanger(target) {
    if (target === "acct") {
      state.danger.acct = "";
      state.danger.acctName = "";
    } else {
      state.danger.zone = "";
      state.danger.zoneName = "";
    }
  }

  /** 危险区的控件照稿子 `24:1404-1427`：一个下拉（或填 id）+ 一个**确认输入框**
   *  + 一个红色按钮。输入框**一直可敲**；按钮只有在「敲的字与被删对象的名字逐字相等」
   *  时才点亮。点了它还会开一次弹层（`.ovl` 的「确定吗」），弹层里再点才真的发。

   * 门数一道没少：敲出名字(1) → 按钮点亮并点击(2) → 弹层确认(3)；
   * 请求带 `confirm` + `confirm_name`，且服务端**自己再查一遍**名字
   * （前端传什么都证明不了"用户看见了什么"）。 */
  function dangerControls(target, expected, label, send, blocked, cost) {
    var wrap = el("div", { class: "dacts" });
    var button = el("button", { class: "btn sm no" }, label);
    var input = el("input", {
      class: "in dinput", type: "text", spellcheck: "false",
      value: dangerTyped(target),
      placeholder: target === "zone" ? "输入区名" : "输入账号名"
    });
    var locked = Boolean(blocked) || !expected;

    function sync() {
      var typed = dangerTyped(target).trim();
      if (state.busy["danger-" + target]) {
        button.textContent = "执行中…";
        button.disabled = true;
        return;
      }
      if (locked) {
        button.textContent = label;
        button.disabled = true;
        button.setAttribute("title", blocked || "先选一个对象");
        return;
      }
      if (!typed) {
        button.textContent = "先敲出「" + expected + "」：" + label;
        button.disabled = true;
        button.setAttribute("title", "名字要先打一遍：差一个字都不动");
      } else if (typed !== expected) {
        button.textContent = "名字不对（要「" + expected + "」）";
        button.disabled = true;
        button.setAttribute("title", "敲的和「" + expected + "」对不上");
      } else {
        button.textContent = label;
        button.disabled = false;
        button.setAttribute("title",
          "名字对上了：点它还会开一次弹层，弹层里再点才发命令");
      }
    }

    button.addEventListener("click", function () {
      if (locked || state.busy["danger-" + target]) return;
      var typed = dangerTyped(target).trim();
      if (typed !== expected) {
        setBand("名字不对：要逐字敲出「" + expected + "」才发命令。", true);
        paint();
        return;
      }
      /* 第三道：稿子 `24:1431-1470` 的「确定吗」弹层（删区 / 删账号文案不同）。
         删区的**代价读数**来自载荷：成员数是 `mm-workspace --list --json → size`；
         「别人『当前区』指向它的 N 个」**命令没有这个读数**（items 里只有 current，
         那是当前身份的当前区），所以那一格写 — 并说清，不编一个 0。 */
      var isZone = target === "zone";
      openModal({
        title: "确定吗",
        msg: isZone
          ? ("删掉区 **" + expected + "**。\n"
            + (cost || "会物理删除这个区的成员行与 1 条区行。") + "\n"
            + "还会清掉别人「当前区」指向它的指针——那个数**没有读数**"
            + "（`mm-workspace --list/--all --json` 没有这一列），所以这里不写 N。"
            + "没有墓碑，读不回来。")
          : ("删掉账号 **" + expected + "**。\n"
            + "会连带删掉它建的区、它的申请、它的凭据。区里的成员行一并没。"),
        hint: isZone ? "输入的名字会和这个区比对，差一个字都不动。" : "",
        ok: label,
        onOk: function () {
          send(typed);
          return true;
        }
      });
    });
    input.addEventListener("input", function (event) {
      setDangerTyped(target, entryValue(event.target));
      sync();
    });
    wrap.append(button);
    wrap.append(input);
    sync();
    return wrap;
  }

  async function runDanger(target, payload, label) {
    var key = "danger-" + target;
    if (state.busy[key]) return;
    state.busy[key] = true;
    paint();
    var result = null;
    try {
      result = await postAction(payload);
    } catch (error) {
      result = { code: null, error: error.message };
    }
    state.busy[key] = false;
    var ok = Boolean(result && result.code === 0);
    setBand(resultText(label, result), !ok);
    /* C 级：`account-remove` / `workspace-delete` 不可撤销 ⇒ 结果框（失败带 stderr）。 */
    showResult(label, ok, resultSummary(label, result, ok), result && result.commands);
    if (ok) {
      if (target === "acct") {
        state.danger.acctReceipt = "账号已删除 · mm-account --remove " + text(payload.name);
      } else {
        state.danger.zoneReceipt = "区已删除 · mm-workspace --delete " + text(payload.ws_id);
      }
      resetDanger(target);
      await refresh();
    }
    paint();
  }

  /*: 建区走的是**区屏那条端点**（`POST /api/workspace/action`，`action="create"`）：
     命令只有一条（`mm-workspace --create`），所以服务端也只在一处实现它；本屏只借入口，
     不把同一条命令在 `/api/admin/action` 里再写一遍（那会变成两份会分叉的规则）。 */
  async function postWorkspaceAction(payload) {
    var response = await fetch("/api/workspace/action", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify(payload || {})
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  /** 新建区（`mm-workspace --create NAME`，C 级：确认框 → 结果框）。
   *
   *  **以前这一屏只能删区、不能建**：删区是 C 级三确认，建区却只能回终端敲
   *  `mm-workspace --create`（总库空态那句提示就是这么写的）。名字的规则**不在这里
   *  复制**——空名字、每人 20 个区的上限都由命令自己退 3 并说原因，页面只负责问一句、
   *  给一份回执（`commands` 是服务端回显的 argv）。
   *
   *  **建完不自动切过去**：`--create` 与 `--select` 是两次动作（命令契约），替用户切
   *  等于把一次写做成两次写。 */
  async function runCreate() {
    var key = "danger-create";
    if (state.busy[key]) return;
    var name = String(state.danger.newZone || "").trim();
    if (!name) {
      setBand("先填一个区名字（`mm-workspace --create NAME`）", true);
      paint();
      return;
    }
    var layer = feedback();
    if (layer && typeof layer.confirm === "function") {
      var go = await layer.confirm({
        label: "新建区",
        action: "workspace-create",
        command: "mm-workspace --create " + name,
        text: "建一个个人区「" + name + "」。只建空区：不复制行、不改语料、不切当前区。",
        hint: "名字只用于显示（允许重名），寻址认 ws_id；每人上限 20 个区。",
        ok: "新建"
      });
      if (!go) return;
    }
    state.busy[key] = true;
    paint();
    var result = null;
    try {
      result = await postWorkspaceAction({ action: "create", name: name, confirm: true });
    } catch (error) {
      result = { code: null, error: error.message };
    }
    state.busy[key] = false;
    var ok = Boolean(result && result.code === 0);
    var summary = ok
      ? ("区「" + name + "」建好了（ws_id " + text(result.ws_id) + "）。"
        + "没有自动切过去——要进去，从「我的区」顶栏的「切换区」点它。")
      : ("建区没成功：" + String((result && (result.error || result.stderr))
        || "命令没有回话"));
    setBand(summary, !ok);
    showResult("新建区 " + name, ok, summary, result && result.commands);
    if (ok) {
      state.danger.newZone = "";
      await refresh();               /* 区清单变了：下面「删一个区」的下拉也要重取 */
    }
    paint();
  }

  function createZoneBlock() {
    var busy = Boolean(state.busy["danger-create"]);
    var box = el("div", { class: "blk" });
    box.append(headBlock("新建一个区", "只建空区 · 不自动切过去"));

    var row = el("div", { class: "drow" });
    row.append(el("span", { class: "dlab" }, "名字"));
    var input = el("input", {
      class: "in dinput", type: "text", spellcheck: "false", id: "dz-newzone",
      value: String(state.danger.newZone || ""),
      placeholder: "例如：房价讨论", maxlength: "60"
    });
    input.addEventListener("input", function (event) {
      state.danger.newZone = entryValue(event.target);
      syncCreate();
    });
    input.addEventListener("keydown", function (event) {
      if (event.key && event.key === "Enter") {
        event.preventDefault();
        if (String(state.danger.newZone || "").trim()) runCreate();
      }
    });
    row.append(input);
    var button = el("button", {
      class: "btn dark", id: "dz-newzone-go",
      title: busy ? "命令还在跑" : "建一个空区（`mm-workspace --create`）"
    }, busy ? "执行中…" : "新建");
    if (busy) button.disabled = true;
    else {
      button.addEventListener("click", function () { runCreate(); });
    }
    row.append(button);
    box.append(row);

    box.append(el("div", { class: "warnline" },
      "只建一个空的个人区：不加任何行、不动语料、不改当前区。写的是 app.db 的一行区；"
      + "区本身可以再删掉（下面那一格）。"));
    /* 空名字时把按钮暗掉：与危险区"名字对上才点亮"同一条做法（不让人点了才知道不行）。 */
    function syncCreate() {
      var filled = String(state.danger.newZone || "").trim() !== "";
      button.disabled = busy || !filled;
    }
    syncCreate();
    box.append(richBlock("div", "mnote",
      "名字只用于显示，**允许重名**；寻址一律认 ws_id。每人上限 20 个区"
      + "（命令退 3 时会把原因带回来）。"));
    return box;
  }

  function dangerBody() {
    var box = el("div");
    /* 建区放在**最前**：危险区这一屏的阅读顺序是"先看能建什么，再看删什么"，
       而删账号 / 删区那两块是要滚下去才该碰的东西。 */
    box.append(createZoneBlock());
    box.append(deleteAccountBlock());
    box.append(deleteZoneBlock());
    box.append(el("div", { class: "mnote wide" },
      "删的两样都只写一行收条。收条之后没有「撤销」。"));
    box.append(el("div", { class: "mnote wide" },
      "三次确认只给删：先把名字敲一遍 → 逐字对上才点亮红按钮 → 再点一层「确定吗」才发。"
      + "请求带 confirm 与 confirm_name；服务端会自己再查一遍名字，对不上直接拒。"
      + "新建区是**加**一条，所以只要一次确认（建错了删掉就是）。"));
    box.append(el("div", { class: "mnote wide" },
      "删一条内容不在这儿：它加的是墓碑，旧值读得回来，重抓能变回活行——那件事在写库 · 处理。"));
    return box;
  }

  function deleteAccountBlock() {
    var account = selectedAccount();
    var blocked = lastAdminBlocked();
    var expected = account ? text(account.name) : "";
    var box = el("div", { class: "blk danger" });
    box.append(headBlock("删一个账号", "连带它建的区 · 没有 undo"));

    var row = el("div", { class: "drow" });
    row.append(el("span", { class: "dlab" }, "账号"));
    var select = el("select", { class: "sel", id: "dz-acct" });
    select.append(el("option", { value: "" }, "选一个账号 ▾"));
    accountItems().forEach(function (item) {
      select.append(el("option", {
        value: String(item.id),
        selected: String(item.id) === String(state.danger.acct)
      }, text(item.name) + "（" + text(item.role) + "）"));
    });
    select.value = String(state.danger.acct || "");
    select.addEventListener("change", function (event) {
      state.danger.acct = entryValue(event.target);
      state.danger.acctName = "";
      paint();
    });
    row.append(select);
    box.append(row);

    box.append(el("div", { class: "warnline" },
      "会连带删掉它建的区、它的申请、它的凭据——区里的成员行一并没。"));

    var hit = el("div", { class: "dhit" + (account ? "" : " miss") });
    if (account) {
      hit.append(el("span", { class: "ht" }, text(account.name) + "："));
      hit.append(el("span", { class: "hk" }, "建的区 "));
      hit.append(el("b", { class: "mono" }, fmt(account.workspaces)));
      hit.append(el("span", { class: "hk" }, " 个 · 今日命令 "));
      hit.append(el("b", { class: "mono" }, fmt(account.cmd_today)));
      hit.append(el("span", { class: "hk" }, " 次 · 凭据 "));
      hit.append(el("b", { class: "mono" }, account.credential_expires_at
        ? text(account.credential_expires_at) : "—"));
    } else {
      hit.append(el("span", {}, "还没选账号。"));
    }
    box.append(hit);
    box.append(el("div", { class: "mnote" },
      "「申请数」「凭据份数」不在 --list --status 的载荷里，所以这两格不画。"));
    if (blocked) box.append(el("div", { class: "warnline" }, blocked));

    var confirmRow = el("div", { class: "drow" });
    confirmRow.append(el("span", { class: "dlab" }, "确认"));
    confirmRow.append(dangerControls("acct", expected, "删除这个账号", function (typed) {
      runDanger("acct", {
        action: "account-remove",
        name: expected,
        confirm: true,
        confirm_name: typed
      }, "删除账号 " + expected);
    }, account ? blocked : "先选一个账号"));
    box.append(confirmRow);

    if (state.danger.acctReceipt) {
      box.append(el("div", { class: "rcline" }, state.danger.acctReceipt));
    }
    return box;
  }

  function deleteZoneBlock() {
    var zone = selectedZone();
    var list = zoneList();
    var expected = zone ? text(zone.name) : String(state.danger.zone || "").trim();
    var box = el("div", { class: "blk danger" });
    box.append(headBlock("删一个区", "物理删除 · 没有 undo"));

    var row = el("div", { class: "drow" });
    row.append(el("span", { class: "dlab" }, "区"));
    if (list.length) {
      var select = el("select", { class: "sel", id: "dz-zone" });
      select.append(el("option", { value: "" }, "选一个区 ▾"));
      list.forEach(function (item) {
        select.append(el("option", {
          value: String(item.ws_id),
          selected: String(item.ws_id) === String(state.danger.zone)
        }, text(item.name) + "（" + fmt(item.size) + " 条）"));
      });
      select.value = String(state.danger.zone || "");
      select.addEventListener("change", function (event) {
        state.danger.zone = entryValue(event.target);
        state.danger.zoneName = "";
        paint();
      });
      row.append(select);
    } else {
      var input = el("input", {
        class: "in dinput", type: "text", spellcheck: "false", id: "dz-zone-id",
        value: String(state.danger.zone || ""),
        placeholder: "区 id（ws_id）"
      });
      input.addEventListener("input", function (event) {
        state.danger.zone = entryValue(event.target);
        state.danger.zoneName = "";
      });
      row.append(input);
    }
    box.append(row);

    box.append(el("div", { class: "warnline" },
      "会物理删除成员行与区行，并清掉别人「当前区」的指针——收条之后没有撤销。"));

    var hit = el("div", { class: "dhit" + (zone ? "" : " miss") });
    if (zone) {
      hit.append(el("span", { class: "ht" }, text(zone.name) + "："));
      hit.append(el("span", { class: "hk" }, "成员 "));
      hit.append(el("b", { class: "mono" }, fmt(zone.size)));
      hit.append(el("span", { class: "hk" }, " 条 · 别人「当前区」指向它的 "));
      hit.append(el("b", {
        class: "mono",
        title: "mm-workspace --list / --all --json 的 items 没有这个字段"
      }, "—"));
      hit.append(el("span", { class: "hk" }, " 个 · 区 id "));
      hit.append(el("b", { class: "mono" }, text(zone.ws_id)));
    } else if (list.length) {
      hit.append(el("span", {}, "还没选区。"));
    } else {
      hit.append(el("span", {}, "还没选区（下面直接填区 id）。"));
    }
    box.append(hit);
    if (zone) {
      box.append(richBlock("div", "mnote",
        "「别人『当前区』指向它的有 N 个」这个数**命令没有读数**："
        + "`mm-workspace --list/--all --json` 的 items 只有 ws_id / name / size / "
        + "visibility / owner / current——`current` 只表示**这个身份自己**的当前区，"
        + "不是指向这个区的指针数。所以那一格写 —，不写 0；区 id 只是标识符，不是代价。"));
    }

    if (list.length) {
      box.append(el("div", { class: "mnote" },
        "区清单来自本屏载荷 workspaces.items（mm-workspace --list --json，"
        + "只含自己可见的区）；别人的区不在里面，那要用 mm-workspace --all（仅 admin）。"));
    } else {
      box.append(el("div", { class: "mnote" },
        "载荷里没有区清单（workspaces.items 是空的）"
        + (zonesError() ? "：" + text(zonesError()) : "")
        + "。所以这一格不画空下拉，改成填区 id。"));
    }

    var confirmRow = el("div", { class: "drow" });
    confirmRow.append(el("span", { class: "dlab" }, "确认"));
    confirmRow.append(dangerControls("zone", expected, "删除这个区", function (typed) {
      runDanger("zone", {
        action: "workspace-delete",
        ws_id: String(state.danger.zone || ""),
        name: expected,
        confirm: true,
        confirm_name: typed
      }, "删除区 " + expected);
    }, state.danger.zone ? null : "先选一个区（或填区 id）",
      zone ? ("会物理删除 " + fmt(zone.size) + " 条成员行与 1 条区行。")
        : "会物理删除这个区的成员行与 1 条区行——成员数没有读数"
          + "（本屏载荷的区清单里没有这个 ws_id）。"));
    box.append(confirmRow);

    if (state.danger.zoneReceipt) {
      box.append(el("div", { class: "rcline" }, state.danger.zoneReceipt));
    }
    return box;
  }

  /* ============================================================ 页脚说明（含每个数字的来源） */

  function noteEl() {
    var d = data();
    var note = el("div", { class: "note" });
    /* 稿子 `24:356-368` 的每一段都是「**加粗的那句** + 后面接着说完」：
       粗体是视觉骨架，不是记号。所以这里用 `richText` 渲染（`**…**` → `<b>`），
       段落的**内容**仍是本屏的真实事实（稿子那几句里有几条已经过时，比如"快照不能恢复"）。 */
    NOTE_PARAGRAPHS.forEach(function (paragraph) {
      var node = el("p");
      node.append(richText(paragraph));
      note.append(node);
    });
    var sources = d.sources || {};
    var labels = Object.keys(sources);
    if (labels.length) {
      var block = el("div", { class: "readings" });
      block.append(el("div", {}, "每个数字 ← 命令 ← 字段（载荷的 sources 表）"));
      labels.forEach(function (label) {
        var line = el("div");
        line.append(el("b", {}, label));
        line.append(el("span", { class: "s" }, "←"));
        line.append(el("span", {}, text(sources[label])));
        block.append(line);
      });
      note.append(block);
    }
    if (state.lastError) {
      note.append(el("p", { class: "warnline" }, "重新取数失败：" + state.lastError));
    }
    return note;
  }

  /* ============================================================ 块：页面顶栏（稿子的 `.topbar`）

     稿子 `24:339-345`：`.topbar` 是 `.shell` 的**第一个孩子**，42px。
     左边 `mark` = Sentidb；中间 `path` = `· 库的管理 · 提交 #N · 最后观测 YYYY-MM-DD`；
     右边 `回总库` + 当前身份。

     **`提交 #N` 不显示**：`DECISIONS.md` D-100「界面不显示内部编号」写着
     「`corpus_seq` 仍然存在，但**界面上不出现 `#N`**；所有需要指认版本的地方，
     一律显示**观测时间**」（稿子写 `#7` 是稿子自己违反 D-100 的地方）。所以这一格
     显示观测时间 `YYYY-MM-DD HH:MM`，`seq` 只进 `title`。
     另外，稿子的「提交 #N · 最后观测 D」两个读数**同一个来源**（`views.admin` 的
     `observed_at` 就是 `mm-stats --json → commits[-1].committed_at`），所以不把
     同一个时间在顶栏写两遍：一个观测时间，够了。

     **这是这一屏唯一的页头**：`admin.css` 里 `html:has(.admin-screen)` 把全站那层壳
     收起来了（纯 CSS，不挂 `hashchange`）。早先我以为"再画一条就是两条页头"而跳过了它，
     那是错的——稿子确实画了，而收壳这件事已经有解。

     身份 ← `SCREEN_CTX.identity()`（`/api/whoami`）。
  */

  /* `dateOnly()` 随「提交 #N · 最后观测 D」一起撤掉：那一格现在给的是观测时间
     `YYYY-MM-DD HH:MM`（D-100），不再按日期截断显示。 */

  function identityName() {
    var identity = null;
    try {
      identity = ctx().identity ? ctx().identity() : null;
    } catch (error) {
      identity = null;
    }
    var name = identity && identity.name;
    return name || "游客";
  }

  function topbar() {
    var source = data();
    var verify = source.verify || {};
    var bar = el("div", { class: "topbar" });
    bar.append(el("div", { class: "mark" }, "Sentidb"));

    /* 与稿子的 markup 同构：`.path` 里是「文本 + <b> + 文本 + <span>」，
       这样 flex 的 gap 与稿子落在同一处，不靠调 margin 去凑。
       **D-100**：这一格原本写 `提交 #30`——界面上不出现 `#N`，改成观测时间；
       `corpus_seq`（`verify.head`）只进 `title`。 */
    var observed = source.observed_at === null || source.observed_at === undefined
      ? "" : String(source.observed_at);
    var path = el("div", { class: "path" });
    path.append(document.createTextNode("· "));
    path.append(el("b", {}, "库的管理"));
    path.append(document.createTextNode(" · "));
    path.append(el("span", {
      title: "corpus_seq = " + fmt(verify.head)
        + "（D-100 显示口径：界面上不出现 #N，要指认版本一律给观测时间）"
        + " · 来源 mm-stats --json → commits[-1].committed_at"
    }, "观测 " + (observed || "—")));
    bar.append(path);

    var right = el("div", { class: "right" });
    right.append(el("a", { class: "adminlink", href: "#/mainlib", title: "回总库页" },
      "回总库"));
    right.append(el("a", { title: "当前登录的账号" }, identityName()));
    bar.append(right);
    return bar;
  }

  /* ============================================================ 组装 / 生命周期 */

  function deniedMain() {
    var d = data();
    var denied = d.denied || {};
    var main = el("main", { class: "adminmain", id: "adminmain" });
    var paneBox = el("div", { class: "pane" });
    var head = el("div", { class: "vhead" });
    var left = el("div");
    left.append(el("h1", {}, text(denied.title)));
    left.append(el("p", {}, text(denied.detail)));
    head.append(left);
    paneBox.append(head);
    // 这一格**不是一排灰按钮**：非 admin 看到的是整段说明（原因原样来自命令）。
    if (denied.reason) {
      paneBox.append(el("div", { class: "rcline" }, text(denied.reason)));
    }
    var back = el("p");
    var link = el("a", { class: "plink", href: "#/" }, "回门口");
    back.append(link);
    paneBox.append(back);
    main.append(paneBox);
    return main;
  }

  function build() {
    var root = el("div", { class: "admin-screen", id: "admin-screen" });
    var shell = el("div", { class: "shell" });
    if (!state.data || state.data.allowed === false) {
      shell.append(deniedMain());
      root.append(shell);
      return root;
    }
    shell.append(topbar());
    var body = el("div", { class: "body" });
    body.append(nav());
    var main = el("main", { class: "adminmain", id: "adminmain" });
    main.append(pane());
    main.append(noteEl());
    body.append(main);
    shell.append(body);
    /* 弹层挂在 `.shell` 里（`position:fixed` 铺满视口），这样重画时它跟着一起重画。 */
    var overlay = modalEl();
    if (overlay) shell.append(overlay);
    root.append(shell);
    return root;
  }

  function paint() {
    if (!ctxRef) return;
    ctxRef.app.replaceChildren(build());
    state.lastRender = paint;
    /* 弹层里有输入框时（驳回理由 / 危险区名字）把焦点放过去，光标落在末尾。 */
    var input = document.getElementById("ovlIn");
    if (input) {
      input.focus();
      if (input.setSelectionRange && input.value) {
        input.setSelectionRange(input.value.length, input.value.length);
      }
    }
  }

  function render(value, context) {
    ctxRef = context || window.SCREEN_CTX;
    if (value) {
      state.data = value;
      state.lastError = null;
    }
    return build();
  }

  async function load(path, params) {
    ctxRef = window.SCREEN_CTX;
    state.armed = null;
    state.busy = {};
    state.sel = {};
    state.band = null;
    state.danger = {
      acct: "", acctName: "", acctReceipt: "",
      zone: "", zoneName: "", zoneReceipt: "",
      newZone: ""
    };
    state.proc = {
      text: "", checked: "", rows: null, counts: null, ok: false,
      error: null, receipt: null
    };
    try {
      ctxRef.app.replaceChildren(ctxRef.el("p", { class: "loading" }, "读数中…"));
      state.data = await ctxRef.api("/api/admin");
      state.lastError = null;
    } catch (error) {
      state.data = null;
      ctxRef.app.replaceChildren(
        ctxRef.el("p", { class: "note error" }, "读数失败：" + error.message));
      return;
    }
    if (typeof ctxRef.setMeta === "function") {
      ctxRef.setMeta({
        store_id: state.data.allowed ? "管理面" : "非 admin",
        head: null,          // D-100：屏幕上不出现版本号
        observed_at: null    // 这一屏没有观测时间的只读出口
      }, false);
    }
    paint();
  }

  window.SCREENS = window.SCREENS || {};
  window.SCREENS["#/admin"] = {
    render: render,
    load: load,
    css: "admin",
    state: state
  };
})();

