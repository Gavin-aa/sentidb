/* SentiDB 研究台：只摆数据，不做查询。
 *
 * 三个纪律（与 server.py / views.py 对齐）：
 * 1. **不硬编码任何数字**——所有值都来自 /api/*（它们背后是一次 `mm-* --json`）。
 * 2. **假按钮要禁用并写明原因**——原因来自视图层的 `disabled[].reason`（一条真实缺口），
 *    这里不自己编。
 * 3. **同一事实两处同源**——两处渲染都读同一个字段（`state.landing.summary.*`），
 *    不出现"一处调 A、一处调 B"。
 */
"use strict";

const app = document.getElementById("app");
const metaStore = document.getElementById("meta-store");
const metaHead = document.getElementById("meta-head");
const metaWho = document.getElementById("meta-who");

const state = { landing: null, mainlib: null, identity: null, guest: false };

function el(tag, attrs, text) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function fmt(value) {
  if (value === null || value === undefined) return "—";
  // **只有真的 number 才加千分位。** 字符串原样返回，因为 `src_id` / 日期 /
  // 版本号都是字符串——给 `"18728976"` 加逗号会把它变成一个不存在的 id。
  // 这一条不是格式偏好：稿子上的 `1,700` / `48,209` 是分组写法，而 `210074`
  // 这种七位数在屏幕上要靠数位才能读出来。
  if (typeof value === "number" && Number.isFinite(value)) {
    return value.toLocaleString("en-US");
  }
  return String(value);
}

function cell(label, value, hint) {
  const wrap = el("div", { class: "cell" });
  wrap.append(el("div", { class: "k" }, label));
  wrap.append(el("div", { class: "v" }, fmt(value)));
  if (hint) wrap.append(el("div", { class: "h" }, hint));
  return wrap;
}

function grid(values, columns) {
  const box = el("div", { class: "grid cols-" + columns });
  for (const item of values) box.append(item);
  return box;
}

/* ---------------------------------------------------------------- 登录 / 登出
 *
 * 三条硬要求（都在这里体现）：
 * 1. **口令只走 POST body**（`postJson("/api/login", {name, password})`），
 *    不进 URL、不进日志、不出现在任何消息里；
 * 2. **登录失败显示 CLI 的原话**（`message` 原样取自 stderr）——页面**不自己
 *    编**"账号或口令错误"，也就不改变命令面已经定下的"说清是哪一种"；
 * 3. **成功后清缓存并跳走**（`#/mainlib`），不原地假装成功。
 */
async function bootIdentity() {
  try {
    state.identity = await fetchJson("/api/whoami");
  } catch (error) {
    state.identity = { authenticated: false, name: null, admin: false };
  }
  return state.identity;
}

function renderLoginCard() {
  const card = el("div", { class: "panel login-card" });
  card.append(el("h2", {}, "登录"));
  card.append(el("p", { class: "note" },
    "登录后可按角色读写；不登录也能用「以游客身份浏览」（只读白名单："
    + "mm-info / mm-profile / mm-stats / mm-relational 四条）。"));

  const nameField = el("label", { class: "field" }, "账号");
  const nameInput = el("input", { type: "text", id: "login-name",
                                  autocomplete: "username" });
  nameField.append(nameInput);

  const passwordField = el("label", { class: "field" }, "口令");
  const passwordInput = el("input", { type: "password", id: "login-password",
                                      autocomplete: "current-password" });
  passwordField.append(passwordInput);

  const submit = el("button", { class: "action", id: "login-submit" }, "登录");
  const guest = el("button", { class: "action ghost", id: "login-guest" },
                   "以游客身份浏览");
  const message = el("p", { class: "note", id: "login-message" });

  const row = el("div", { class: "row" });
  row.append(nameField, passwordField, submit, guest);
  card.append(row);
  card.append(message);

  submit.addEventListener("click", async () => {
    message.textContent = "登录中…";
    try {
      // 口令**只在这里**进 body（不进 URL、不进 title、不进日志）
      const result = await postJson("/api/login", {
        name: nameInput.value.trim(),
        password: passwordInput.value,   // 不回填、不回显、不写进任何提示
      });
      passwordInput.value = "";          // 无论成败都立刻从输入框里抹掉
      if (result.ok) {
        await bootIdentity();
        state.guest = false;
        setIdentityMeta();
        location.hash = "#/mainlib";      // 成功就跳走，不原地假装
      } else {
        // **CLI 的原话**（它区分"没有这个账号"与"口令不对"，页面照抄不加工）
        message.textContent = result.message || ("登录失败（退出码 " + result.code + "）");
      }
    } catch (error) {
      message.textContent = "登录失败：" + error.message;
    }
  });

  guest.addEventListener("click", () => {
    state.guest = true;
    route();
  });

  return card;
}

function setIdentityMeta() {
  const identity = state.identity || {};
  if (identity.authenticated) {
    metaWho.textContent = (identity.name || "已登录") + (identity.admin ? "（admin）" : "");
  } else {
    metaWho.textContent = "游客（只读）";
  }
  const logout = document.getElementById("logout");
  if (logout) logout.hidden = !identity.authenticated;
}

/** 顶栏导航里的「区」指向**我的区**——与门口那颗「进入我的区」同一个目标。
 *
 *  以前导航是写死的 `#/workspace/main`（主工作区 = 全库），而门口去的是
 *  `my_workspace.ws_id`（`ws_c862ef9c`，内卷研究）：同一个词「区」在同一份产品里
 *  指两个不同的区。`/api/landing` 的 `my_workspace` 就是那条**权威**读数，
 *  拿不到（游客 / 账号下还没有区）才落回主工作区，并把这件事写进 title。
 */
function pointNavToWorkspace(mine) {
  // `querySelectorAll`（而不是 `querySelector`）：页面的测试夹具只提供前者
  // （`route()` 里标 `aria-current` 用的也是它）。
  const found = document.querySelectorAll('[data-nav="workspace"]');
  const link = found && found.length ? found[0] : null;
  if (!link) return;
  const wsId = mine && mine.ws_id ? String(mine.ws_id) : null;
  if (wsId) {
    link.setAttribute("href", "#/workspace/" + encodeURIComponent(wsId));
    link.title = "我的区：" + (mine.name ? String(mine.name) : wsId)
      + "（门口「进入我的区」去的是同一个）";
  } else {
    link.setAttribute("href", "#/workspace/main");
    link.title = "主工作区（全库）：你的账号下读不到自己的区（游客或还没建区）";
  }
}

/* ---------------------------------------------------------------- 门口 */

/* ---------------------------------------------------------------- 门口（照稿子 01）

 * 结构、文案、字号都照 `docs/design/mockups/01-landing-v1.html`。
 * 只有两类改动允许：**数字换成命令的读数**、**交互接上真端点**。
 *
 * 大数怎么显示：**分组逗号 + 全位数**（`210,074`），不写「21.0万」。
 * 理由：稿子的字形本来就是"等宽数字 + 分组"，换"万"会丢精度、并且和稿子里
 * 那些"余"的模糊语感混在一起——一半精确一半模糊，读者没法判断哪个能对账。
 */

/** 数字 → 分组逗号（`210074` → `210,074`）；非数字原样 `—`。 */
function big(value) {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return number.toLocaleString("en-US");
}

function lg(tag, className, text) {
  const node = el(tag, className ? { class: className } : {});
  if (text !== undefined) node.textContent = text;
  return node;
}

function statBlock(value, suffix, label) {
  const box = lg("div", "lg-stat");
  const number = lg("b", null);
  number.textContent = big(value);
  if (suffix) {
    const tail = el("span", { style: "font-size:13px" }, suffix);
    number.append(tail);
  }
  box.append(number, lg("i", null, label));
  return box;
}

function renderLanding(data) {
  app.replaceChildren();
  const identity = (state.identity || {});
  const authenticated = Boolean(identity.authenticated);
  const summary = data.summary || {};
  const workspaces = data.workspaces || [];
  const mine = data.my_workspace || null;

  document.body.classList.add("lg-mode");

  /* ---- header（稿子上的 bar：Sentidb / 知乎研究样本库 + 快照 + 这份数据） */
  const bar = lg("div", "lg-bar");
  const mark = lg("div", "lg-mark");
  mark.textContent = "Sentidb";
  mark.append(el("span", null, "知乎研究样本库"));
  const plate = lg("div", "lg-plate");
  plate.append(lg("span", null, "快照 " + (summary.observed_at || "—")));
  // 稿子这里是 `<a href="#">`（`01-landing-v1.html:137`）。写成 span 就等于
  // 一个"看起来是控件、其实什么都没有"的字——改成真链接，锚到本页下面那张
  // 「这份数据」大表（`renderPlate` 那个 `.lg-plate-lg`），不跳走、不改 hash 语义。
  plate.append(el("a", { href: "#lg-plate-lg", class: "lg-plate-link",
                         title: "拍摄时间 / 规模 / 缺什么 / 边界，全在下面那张表里" },
                  "这份数据"));
  bar.append(mark, plate);
  app.append(bar);

  /* ---- hero：h1 + 两段 lead + 四个统计 + door */
  const hero = lg("div", "lg-hero");
  const left = lg("div", null);
  const title = lg("h1");
  title.append(document.createTextNode("一个库，"));
  title.append(el("em", null, "三种看法"));
  title.append(document.createTextNode("，四个动作。"));
  left.append(title);
  left.append(lg("p", "lg-lead",
    "行段、关注图、语义向量——三张网装着同一批内容，所以从任何一头进去，都能从另外两头出来。"));
  left.append(lg("p", "lg-lead lg-lead-sub",
    "增删改查这四个动作，都不改数据本身，只改「你与数据之间的关系」。"));

  const stats = lg("div", "lg-stats");
  // **不加「余」。** 稿子上那几个 `1,700 余` 是它当时的估算；我们的数是
  // 一次命令算出来的精确值。给精确值加"余"等于把可对账的数说成模糊的
  // （`app.js` 开头那段注释讲过这条，这里原来自己违反了）。
  stats.append(statBlock(summary.live_total, "", "实体行"));
  stats.append(statBlock(summary.edges, "", "关注边"));
  stats.append(statBlock(summary.vector_rows, "", "语义向量"));
  stats.append(statBlock(summary.kinds_with_rows, " 类", "内容实体"));
  left.append(stats);
  hero.append(left);

  hero.append(renderDoor(data, authenticated, identity, mine, workspaces));
  app.append(hero);

  /* ---- 02 同一批内容，三种看法（逐字照稿子） */
  app.append(renderSection("02", "同一批内容，三种看法",
    "不是三个数据库拼在一起，是同一批东西用三种方式存了三遍——所以三种都能查到同一个它。",
    () => {
      const three = lg("div", "lg-three");
      const columns = [
        ["行段 · 一张表", "按条件取", "六类实体 · 四十余列",
          ["2021 年写过「内卷」的回答，按获赞排",
           "关注了 A 的机构号里，谁发过文章",
           "某个问题下，回答数与折叠数逐年变了吗"],
          "→ 出：一批带列的行"],
        ["关注图 · 一张网", "沿关系走", "有向边 · 可走多跳",
          ["这五个人互相关注吗？谁是枢纽？",
           "从某个人出发两跳，能碰到谁",
           "两个议题的参与者，重合几个"],
          "→ 出：一批节点 + 它们之间的边"],
        ["语义向量 · 一堆坐标", "找说得像的", "512 维 · 余弦相似",
          ["跟这段话说得像的还有哪些，像多少",
           "「卷」和「内卷」的讨论是不是同一批人",
           "把这个议题的内容聚成几团，各是什么"],
          "→ 出：带相似度分数的命中"],
      ];
      for (const [tag, heading, small, questions, outs] of columns) {
        const col = lg("div", "lg-col");
        col.append(lg("div", "lg-tag", tag));
        const h3 = lg("h3", null, heading);
        h3.append(el("small", null, small));
        col.append(h3);
        for (const question of questions) col.append(lg("p", "lg-q", question));
        col.append(lg("p", "lg-outs", outs));
        three.append(col);
      }
      return three;
    }, () => {
      const after = lg("p", "lg-after");
      after.append(document.createTextNode("关键不在「有三种」，在于"));
      after.append(el("b", null, "三种结果装在同一种盒子里"));
      after.append(document.createTextNode(
        "——都是一批带编号的东西。所以一次取出来的结果，可以直接喂给下一次，不用人复制粘贴。"));
      return after;
    }));

  /* ---- 03 增删改查，都不改数据（逐字照稿子） */
  app.append(renderSection("03", "增删改查，都不改数据",
    "四个动作改的全是「你与数据的关系」——这也是为什么普通用户能随便动，而库始终是那一份。",
    () => {
      const four = lg("div", "lg-four");
      const actions = [
        ["增", "投影进来", "库里有，就直接拿；库里没有，去平台取；", "碰到的账号顺手补元数据",
         "，并记下是怎么碰到它的。"],
        ["删", "移出取景", "只是移出你的取景，", "库里一个字节不动", "。删完再移回来，还是同一条。"],
        ["改", "更新取景", "不动数据，只动「你看的是哪一版」。", "平时停在你上次看的那一版",
         "，点了更新才跟上现在的库。"],
        ["查", "在取景里查", "默认只查你这个区。", "出了区就是只读", "；想往外走，得先把东西投影进来。"],
      ];
      for (const [char, line, pre, bold, post] of actions) {
        const act = lg("div", "lg-act");
        act.append(lg("div", "lg-act-char", char));
        act.append(lg("div", "lg-act-line", line));
        const paragraph = lg("p");
        paragraph.append(document.createTextNode(pre));
        paragraph.append(el("b", null, bold));
        paragraph.append(document.createTextNode(post));
        act.append(paragraph);
        four.append(act);
      }
      return four;
    }));

  /* ---- 04 区不是筛选结果（逐字照稿子；两个数字换成真读数） */
  app.append(renderSection("04", "区不是筛选结果，是一个你走进去的库",
    "一个区就是对总库的一次投影：只记「我关心哪些东西」，不复制内容。",
    () => {
      const ws = lg("div", "lg-ws");
      const leftBox = lg("div", "lg-ws-left");
      const flow = lg("div", "lg-flow");
      const totalBox = lg("div", "lg-box");
      totalBox.append(lg("b", null, "总库"));
      totalBox.append(lg("i", null, big(summary.live_total) + " 条 · 只读"));
      const arrow = lg("div", "lg-arrow", "—投影→");
      const mineBox = lg("div", "lg-box lg-box-on");
      mineBox.append(lg("b", null, mine ? mine.name : (authenticated ? "你还没有区" : "未登录")));
      mineBox.append(lg("i", null, mine
        ? (big(mine.size) + " 条 · " + (mine.visibility || "私有"))
        : (authenticated ? "—" : "未登录，看不到你的区")));
      flow.append(totalBox, arrow, mineBox);
      leftBox.append(flow);
      const notes = lg("ul", "lg-notes");
      for (const note of ["多对多：同一条可以同时在几个区里，各自计数",
                          "移出不删：移出区只撤掉投影，东西还在库里",
                          "平时停在你上次看的快照上，只有你点「更新」才跟上"]) {
        notes.append(lg("li", null, note));
      }
      leftBox.append(notes);

      const rightBox = lg("div", "lg-ws-right");
      for (const text of [
        ["区的私有，藏的是", "这个区", "——名字、成员、规模。内容本身在总库里，本来就人人可见。"],
        ["所以别人看不到「你在研究什么」，但看得到那些内容。它护的是意图，不是数据。", null, ""],
        ["往区里加东西要花代价的时候，会有一次明确的许可；不花代价的动作，随手就能撤。", null, ""],
      ]) {
        const q = lg("p", "lg-q");
        q.append(document.createTextNode(text[0]));
        if (text[1]) q.append(el("b", null, text[1]));
        if (text[2]) q.append(document.createTextNode(text[2]));
        rightBox.append(q);
      }
      ws.append(leftBox, rightBox);
      return ws;
    }));

  /* ---- 铭牌（拍摄 / 规模 / 缺 / 边界）——数字全部是命令读数 */
  app.append(renderPlate(summary));

  /* ---- footer 三句（逐字照稿子） */
  const footer = lg("div", "lg-footer");
  for (const line of ["课程作业 · 数据库系统", "数据来自知乎公开页面",
                      "仅用于研究，不对外分发"]) {
    footer.append(lg("span", null, line));
  }
  app.append(footer);
}

function renderSection(number, title, subtitle, builder, extra) {
  const section = lg("section", "lg-section");
  const head = lg("div", "lg-sec-head");
  head.append(lg("div", "lg-sec-no", number));
  const body = lg("div", null);
  body.append(lg("h2", null, title));
  body.append(lg("p", null, subtitle));
  head.append(body);
  section.append(head, builder());
  if (extra) section.append(extra());
  return section;
}

function renderPlate(summary) {
  // 表头那颗「这份数据」链接的落点（`id` 是它的锚）。
  const plate = el("div", { class: "lg-plate-lg", id: "lg-plate-lg" });
  const defects = summary.defects || {};
  const missing = [];
  // **有就报，没有就写"无"**：不许照抄稿子里的"评论 0 条"。
  if (Number(summary.live && summary.live.comment || 0) === 0) {
    missing.push("无评论（`live.comment` = 0）");
  } else {
    missing.push(big(summary.live.comment) + " 条评论");
  }
  if (Number(defects.no_vector || 0) > 0) missing.push(big(defects.no_vector) + " 条无向量");
  if (Number(defects.dangling || 0) > 0) missing.push(big(defects.dangling) + " 条悬空引用");
  if (!missing.length) missing.push("无");

  const rows = [
    ["拍摄", summary.observed_at || "—", big(summary.next_seq) + " 个版本", "内容时间见行段"],
    ["规模", big(summary.live_total) + " 条实体", big(summary.user_live) + " 位用户",
     big(summary.edges) + " 条关注边", big(summary.vector_rows) + " 条向量",
     big(summary.kinds_with_rows) + " 类实体"],
    ["缺", missing.join(" · ")],
    ["边界", "只拍过这一次。所以关于「怎么变化」的问题答不了，关于「此刻有什么」的问题答得了。"],
  ];
  for (const [key, ...values] of rows) {
    plate.append(lg("div", "lg-k", key));
    const cell = lg("div", "lg-v");
    cell.textContent = values.join(" · ");
    plate.append(cell);
  }
  return plate;
}

function renderDoor(data, authenticated, identity, mine, workspaces) {
  const door = lg("div", "lg-door");
  const top = lg("div", "lg-door-top");
  top.append(lg("p", "lg-door-h", "回到我的区"));

  if (authenticated) {
    top.append(lg("p", "lg-lead",
      "你已登录：" + (identity.name || "（名字读不到）")));
    const go = el("button", { class: "lg-btn-solid", id: "door-enter" }, "进入我的区");
    go.addEventListener("click", () => {
      if (mine && mine.ws_id) location.hash = "#/workspace/" + encodeURIComponent(mine.ws_id);
      else location.hash = "#/mainlib";
    });
    top.append(go);
    const out = el("button", { class: "lg-btn-ghost", id: "door-logout" }, "登出");
    out.addEventListener("click", async () => {
      await postJson("/api/logout", {});
      await bootIdentity();
      state.guest = false;
      await loadLanding();
    });
    top.append(out);
    door.append(top);
    return door;
  }

  const nameField = lg("div", "lg-field");
  const nameLabel = el("label", { for: "door-name" }, "账号");
  const nameInput = el("input", { id: "door-name", type: "text", placeholder: "例如 zhang",
                                  autocomplete: "username" });
  nameField.append(nameLabel, nameInput);

  const passwordField = lg("div", "lg-field");
  const passwordLabel = el("label", { for: "door-password" }, "口令");
  const passwordInput = el("input", { id: "door-password", type: "password",
                                      placeholder: "••••••••",
                                      autocomplete: "current-password" });
  passwordField.append(passwordLabel, passwordInput);

  const enter = el("button", { class: "lg-btn-solid", id: "door-enter" }, "进入我的区");
  const message = lg("p", "lg-hint", "");
  enter.addEventListener("click", async () => {
    message.textContent = "登录中…";
    try {
      const result = await postJson("/api/login", {
        name: nameInput.value.trim(),
        password: passwordInput.value,     // 只走 body；抹掉输入框
      });
      passwordInput.value = "";
      if (result.ok) {
        await bootIdentity();
        state.guest = false;
        // **登录成功就立刻刷身份**：漏了这一下，顶栏要等下一屏 `setMeta` 才更新，
        // 于是登录后的第一屏先写着「游客（只读）」再变——那是上一份身份，不是这一份。
        setIdentityMeta();
        const fresh = await fetchJson("/api/landing");
        const target = fresh.my_workspace;
        // 导航里的「区」跟着"我的区"走（不再是固定的主工作区）：
        // 门口那句「进入我的区」和顶栏那个「区」必须指同一个东西。
        pointNavToWorkspace(target);
        if (target && target.ws_id) {
          location.hash = "#/workspace/" + encodeURIComponent(target.ws_id);
        } else {
          location.hash = "#/mainlib";
        }
        return;
      }
      message.textContent = result.message || ("登录失败（退出码 " + result.code + "）");
    } catch (error) {
      message.textContent = "登录失败：" + error.message;
    }
  });
  top.append(nameField, passwordField, enter, message);
  door.append(top);

  door.append(lg("div", "lg-or", "或者"));

  const bottom = lg("div", "lg-door-bot");
  const guest = el("button", { class: "lg-btn-ghost", id: "door-guest" });
  guest.append(document.createTextNode("以游客身份看总库 "));
  guest.append(el("span", null, "只读 →"));
  guest.addEventListener("click", () => {
    state.guest = true;
    location.hash = "#/mainlib";
  });
  bottom.append(guest);
  bottom.append(lg("p", "lg-hint",
    "游客进的是主工作区：全库、只读、不需要账号。三种看法都能看，但什么都改不了。"));
  door.append(bottom);
  return door;
}

function renderTable(columns, rows) {
  // **列由调用方给全**（身份列 `kind`/`src_id` 由视图层的 `_table` 前置）。
  // 这里再前置一次就会出现 `kind,src_id,kind,src_id,body_text` 这种重复表头。
  const table = el("table");
  const head = el("tr");
  for (const column of columns) head.append(el("th", {}, column));
  const thead = el("thead");
  thead.append(head);
  table.append(thead);
  const tbody = el("tbody");
  for (const row of rows) {
    const line = el("tr");
    for (const column of columns) {
      const value = row[column];
      const attributes = { class: typeof value === "number" ? "num" : null };
      line.append(el("td", attributes, fmt(value)));
    }
    tbody.append(line);
  }
  table.append(tbody);
  return table;
}

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Accept": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error("HTTP " + response.status);
  return response.json();
}



/* ---------------------------------------------------------------- 抽屉
 *
 * 抽屉现在是 `screens/reader.js` 的实现（`#drawer` 那个覆盖层）。这里只剩三件
 * 全站都要用的东西：`openDrawerLink`（构造地址）、`clickableRows`（行点击语义，
 * 总库/区/人/问题共用一套）、`closeDrawer`（换路由时把上一层留下的 `#drawer`
 * 摘掉——它 `position:fixed`，留着会把整屏点击吃掉）。
 */
state.drawer = null;

function openDrawerLink(kind, srcId) {
  return "#/content/" + encodeURIComponent(kind) + "/" + encodeURIComponent(srcId);
}

function closeDrawer() {
  const node = document.getElementById("drawer");
  if (node) node.remove();
  state.drawer = null;
}

function clickableRows(table, rows) {
  const body = table.querySelector("tbody");
  if (!body) return table;
  Array.from(body.children).forEach((line, index) => {
    const row = rows[index];
    if (!row) return;
    line.classList.add("row-link");
    line.addEventListener("click", (event) => {
      /* **复选框 / 行内按钮 / 行内链接不是「打开这一行」的点击区**。
         以前整行是热区：点勾选框会打开抽屉并换页（3-10 / 4-09），点答主名会
         开出「回答」抽屉并改 hash（4-08）。这里按目标放行：勾选框自己切换选中，
         链接走自己的 href。 */
      const target = event && event.target;
      if (target && target.closest
          && target.closest(".cb, input[type=checkbox], button, a[href]")) return;
      location.hash = openDrawerLink(row.kind, row.src_id);
    });
  });
  return table;
}

document.addEventListener("DOMContentLoaded", () => {
  const logout = document.getElementById("logout");
  if (logout) {
    logout.addEventListener("click", async () => {
      try {
        await postJson("/api/logout", {});
      } catch (error) {
        /* 登出失败也要把自己这边的状态清掉：不能装作还登录着 */
      }
      await bootIdentity();
      state.guest = false;
      setIdentityMeta();
      location.hash = "#/";
      route();
    });
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && document.getElementById("drawer")) window.history.back();
});



/* ---------------------------------------------------------------- 取数与路由 */

function setMeta(summary, anonymous) {
  // **顶栏身份只看 `/api/whoami`（`state.identity`，启动 / 登录 / 登出都刷新它）。**
  // 载荷里的 `anonymous` 是服务端对**这一次请求**的同一个判定，所以它只能把身份
  // **往下**拉（说没登录就是游客），不能把它往上抬——顶栏永远不会比真实权限更宽。
  //
  // 以前这里是 `metaWho.textContent = anonymous ? "游客（只读）" : "已登录"`：一个
  // 布尔参数 + 调用方传字面量 `false`，就等于"写死已登录"（总库那一屏就是这么错的，
  // 游客态顶栏写着「已登录」而 `/api/whoami` 说 authenticated:false）。
  setIdentityMeta();
  metaStore.textContent = fmt(summary.store_id);
  // D-100：顶栏这一格是**观测时间**，不是版本号（提交号进 title）
  metaHead.textContent = fmt(summary.observed_at || "—");
  metaHead.title = summary.head === undefined || summary.head === null
    ? "" : ("head = " + fmt(summary.head));
  if (anonymous === true) {
    metaWho.textContent = "游客（只读）";
    const logout = document.getElementById("logout");
    if (logout) logout.hidden = true;
  }
}

async function fetchJson(url) {
  const response = await fetch(url, { headers: { "Accept": "application/json" } });
  if (!response.ok) throw new Error("HTTP " + response.status);
  return response.json();
}

async function loadLanding() {
  app.replaceChildren(el("p", { class: "loading" }, "读数中…"));
  try {
    const data = await fetchJson("/api/landing");
    state.landing = data;
    renderLanding(data);
    setMeta(data.summary, data.anonymous);
    pointNavToWorkspace(data.my_workspace);
  } catch (error) {
    app.replaceChildren(el("p", { class: "note error" }, "读数失败：" + error.message));
  }
}

/* ── 分派：六个屏已迁移，**没有 legacy 回退这条路** ────────────────────────
 *
 * `#/`（门口）是唯一的例外：`loadLanding` / `renderLanding` 就在本文件里，
 * 它就是那一屏的实现，不是"回退"。
 *
 * **自检（硬要求）：一个屏坏了，必须长得像"坏了"，不能长得像"另一个页面"。**
 * 这条是补 bug 补出来的——以前 `SCREENS[key]` 缺了就静默走 legacy，实测
 * 1/8 的首屏会变成旧式表单页：接口全 200、控制台一个字都没有，用户看到的
 * 是"另一个页面"。所以现在缺注册 = 装载失败，屏幕上写清是哪个文件没注册。
 */
const MIGRATED_SCREENS = {
  "#/mainlib": "mainlib",
  "#/workspace": "workspace",
  "#/content": "reader",
  "#/person": "reader",
  "#/question": "reader",
  "#/admin": "admin",
};

/* ── 代际守卫：最后点的那个路由必须赢 ──────────────────────────────────────
 *
 * 每个 `load` 自己 fetch、自己写 DOM，而 `route()` 是**同步分派**的：快的先
 * 返回、慢的后返回 —— 慢的那次会把屏幕盖成**上一个路由**的内容。所以每次
 * `route()` 领一个号，装载结束再比对：
 *
 *   mine === routeGeneration   我是最新的，屏幕上的东西就是我画的
 *   否则                        我被更新的一次调用取代了，而我的 DOM 写入可能
 *                               是最后落地的，于是**再分派一次**让最新的重画
 *
 * 号也当第三个参数交给 `load`：屏自己想在 `await` 之后查一下，可以调
 * `SCREEN_CTX.isCurrent(mine)`（不查也不影响正确性，兜底就是上面那次重画）。
 *
 * 验收：连续把 hash 改成两个不同路由，屏幕最终停在**后一个**。
 */
let routeGeneration = 0;
let paintedGeneration = 0;   // 已经收官（DOM 已写完）的最大代际
let requestedHash = null;    // 最新一次 `route()` 实际分派的地址
let lastRoutedHash = null;   // 上一次真正分派的地址（给屏判断"有没有站内上一屏"）
let repairPending = false;

function repaintCurrent() {
  // 合并相邻的几次"过期装载"：同一轮只重画一次，且重画出来的那次是最新路由，
  // 它自己的装载结束时 `generation === routeGeneration`，不会再触发重画（不会来回抖）。
  //
  // **重画的是"用户最后点的那个路由"，不是现在地址栏里的东西**：过期的那次装载
  // 会顺手改地址（实测 `screens/workspace.js` 装载完会 `history.replaceState` 写回
  // 自己那一屏），照地址栏重画就等于让过期的那次投票决定屏幕 —— 那正是这个 bug
  // 的另一种长相。地址栏怎么改是屏的事（那一侧该按 `isCurrent(mine)` 自己收敛），
  // 这里只保证屏幕上是后点的那个路由。
  if (repairPending) return;
  repairPending = true;
  Promise.resolve().then(() => {
    repairPending = false;
    route(requestedHash === null ? undefined : requestedHash);
  });
}

function settle(generation, screenKey, error) {
  const isCurrent = generation === routeGeneration;
  // 谁最后落地谁就是屏幕上的东西：如果我过期了、但最新那次**早就收官**，
  // 那屏幕上现在是我的旧内容 —— 要重画。反过来（最新那次还在飞）它会在我之后
  // 落地，把屏幕改成对的内容，不必白跑一次。
  const newestAlreadyPainted = paintedGeneration >= routeGeneration;
  if (generation > paintedGeneration) paintedGeneration = generation;
  if (!isCurrent) {
    if (newestAlreadyPainted) repaintCurrent();
    if (error) {
      console.error("[route] 屏 " + screenKey + " 的一次过期装载失败（已被更新的路由取代）", error);
    }
    return;
  }
  if (!error) return;
  console.error("[route] 屏 " + screenKey + " 装载失败", error);
  screenBroken("这一屏在装载时抛错了：" + ((error && (error.message || error)) || "（没有消息）")
    + "（" + screenKey + "）", "屏自己的 try/catch 没接住，才轮到这一页；错误原文在控制台。");
}

function track(generation, screenKey, result) {
  Promise.resolve(result).then(
    () => settle(generation, screenKey, null),
    (error) => settle(generation, screenKey, error));
}

function screenBroken(headline, detail) {
  const box = el("section", { class: "panel", id: "screen-broken" });
  box.append(el("h1", {}, "这一屏没能显示"));
  box.append(el("p", { class: "note error" }, headline));
  if (detail) box.append(el("p", { class: "note" }, detail));
  const reload = el("button", { class: "action", id: "screen-broken-reload" }, "重载这一页");
  reload.addEventListener("click", () => location.reload());
  box.append(reload);
  box.append(el("p", { class: "note" },
    "重载之后还是这一页：控制台里有同一条记录；`Ctrl+Shift+R` 可以强制重新取一次脚本。"));
  app.replaceChildren(box);
}

function screenMissing(screenKey, file) {
  const headline = "这一屏的实现没有加载上：`screens/" + file + ".js` 未注册（"
    + screenKey + " 的 load 不是函数）。";
  console.error("[route] " + headline);
  screenBroken(headline, "页面不会回退到 app.js 里的旧实现——回退会让「坏了」长得像「另一个页面」。");
}

function route(forcedHash) {
  // 每次分派领一个号：装载结束时用它判断"我还是不是最新的那次调用"
  const mine = ++routeGeneration;
  // `forcedHash` 只由 `repaintCurrent()` 传（`hashchange` 事件对象不是字符串，会被忽略）：
  // 重画"用户最后点的那个路由"，不被过期装载改过的地址栏带跑
  const hash = typeof forcedHash === "string" ? forcedHash : (location.hash || "#/");
  requestedHash = hash;
  /* 给屏一个"上一条路由"（`reader.js` 的退出口要靠它判断有没有站内上一屏：
     重载 / 深链直开时它是 `undefined`，屏就知道不能 `history.back()`）。
     只有**未强制重画**的分派才算一次导航——`repaintCurrent()` 的重画不是。 */
  if (typeof forcedHash !== "string" && window.SCREEN_CTX) {
    if (lastRoutedHash !== null && lastRoutedHash !== hash) {
      window.SCREEN_CTX.previousRoute = lastRoutedHash;
    }
    lastRoutedHash = hash;
  }
  const isLanding = !hash.startsWith("#/mainlib") && !hash.startsWith("#/workspace")
    && !hash.startsWith("#/content") && !hash.startsWith("#/person")
    && !hash.startsWith("#/question") && !hash.startsWith("#/admin");
  if (!isLanding) document.body.classList.remove("lg-mode");
  const [path, search] = hash.split("?");
  const params = Object.fromEntries(new URLSearchParams(search || ""));
  const isMainlib = path.startsWith("#/mainlib");
  const workspaceMatch = path.match(/^#\/workspace\/([^/]+)$/);
  const contentMatch = path.match(/^#\/content\/([^/]+)\/([^/]+)$/);
  const personMatch = path.match(/^#\/person\/([^/]+)$/);
  const questionMatch = path.match(/^#\/question\/([^/]+)$/);
  const adminMatch = path === "#/admin";
  for (const link of document.querySelectorAll("[data-nav]")) {
    const wanted = link.dataset.nav === "mainlib" ? isMainlib
      : (link.dataset.nav === "workspace" ? Boolean(workspaceMatch) : !isMainlib && !workspaceMatch);
    if (wanted) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }

  // ── 分派（`screens/*.js`）───────────────────────────────────────────────
  //
  // 一屏一个文件，谁也不必碰别人的 `.js` / `.css` —— 这是"能不能并行做"
  // 的前提（`screens/README.md` 写了接口）。
  //
  // **自检：一个屏坏了，必须长得像"坏了"，不能长得像"另一个页面"。**
  // 六个已迁移的屏没有"回退到旧实现"这条路：`SCREENS[key]` 缺了就是装载失败
  // （见上面 `MIGRATED_SCREENS` 的注释），屏幕上是明确的错误页 + 控制台的
  // `console.error`，不是一个看起来正常的旧式表单页。
  const screenKey = contentMatch ? "#/content"
    : personMatch ? "#/person"
      : questionMatch ? "#/question"
        : adminMatch ? "#/admin"
          : workspaceMatch ? "#/workspace"
            : isMainlib ? "#/mainlib" : "#/";
  const screenFile = MIGRATED_SCREENS[screenKey];
  if (screenFile) {
    const external = window.SCREENS && window.SCREENS[screenKey];
    if (!hash.startsWith("#/content")) closeDrawer();
    if (!external || typeof external.load !== "function") {
      screenMissing(screenKey, screenFile);
      return;
    }
    // `mine` 是第三个参数：屏想在 `await` 之后自查可以调 `SCREEN_CTX.isCurrent(mine)`
    track(mine, screenKey, external.load(path, params, mine));
    return;
  }

  // 门口（`#/`）：`loadLanding` 就是它的实现，不是回退
  closeDrawer();
  track(mine, "#/", loadLanding());
}

// ── 公共工具交给 `screens/*.js` ───────────────────────────────────────────
//
// 屏幕文件不该重写这些（重写就会出现两套 `renderTable`、两套行点击语义，
// 而"两处算同一个东西"正是这个项目反复出问题的地方）。
window.SCREEN_CTX = {
  app,
  el,
  fmt,
  cell,
  grid,
  renderTable,
  clickableRows,
  setMeta,
  setIdentityMeta,
  api: fetchJson,
  navigate: (hash) => { location.hash = hash; },
  identity: () => state.identity,
  anonymous: () => state.guest,
  // 屏自己在 `await` 之后可以问一句"我还是最新那次分派吗"（不查也不影响正确性：
  // `track()` 里那次兜底重画会把屏幕改成最新路由）
  isCurrent: (generation) => generation === routeGeneration,
  generation: () => routeGeneration,
  //: 全站反馈层（`static/feedback.js`：加载条 + toast + 结果/确认框）。屏文件不必写
  //: `window.` 前缀；没加载到它时是 `undefined`，调用处要允许"没有反馈层"也能跑
  //: （`docs/21` §7 那条"新增文件不参与稿子比对"的同一精神：不让反馈层变成硬依赖）。
  feedback: window.FEEDBACK || null,
};

// ── 首屏：**等屏脚本都跑完**再 `route()` ─────────────────────────────────
//
// `index.html` 里五个 `<script>` 都是 `defer`，而 `DOMContentLoaded` 一定在
// **全部** defer 脚本执行之后才触发。首屏 `route()` 挂在这里，就不会再和
// `screens/*.js` 的加载赛跑。
//
// 以前是 `bootIdentity().then(() => route())`：那是一次网络请求，它的 `.then`
// 和后面那些 `<script>` 在赛跑，谁先到就决定这一屏走新实现还是旧实现 ——
// 实测 1/8 的首屏变成旧式表单页，就是这么来的。
window.addEventListener("hashchange", route);

let booted = false;

function boot() {
  if (booted) return;
  booted = true;
  bootIdentity().then(() => {
    setIdentityMeta();
    route();
  });
}

if (document.readyState === "complete") {
  boot();                       // 脚本是后插进来的：DOMContentLoaded 已经过去了
} else {
  document.addEventListener("DOMContentLoaded", boot);
  window.addEventListener("load", boot);   // 兜底；`boot` 自身幂等
}

