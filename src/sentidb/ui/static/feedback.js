/* 全站加载条 + 三级操作反馈（A/B/C）。设计见 docs/21-全局加载条与操作反馈设计.md。
 *
 * 为什么拦 `window.fetch` 而不是各屏统一封装：全站 25 个请求点里 11 个走 `ctx().api`、
 * 7 个在屏里直接 `fetch`、7 个在 `app.js` —— 只有拦截能 25/25 覆盖，靠"记住用封装"迟早漏。
 *
 * 为什么条只报"状态"不报原因：同一个条要为四类失败服务（网络、HTTP、超时、排队），
 * 而"为什么失败"每屏都有自己的持久面（`#mainlib-error` / `.band` / `.rcline` / `#ovlHint`）。
 * 条只负责"在动、等了多久"，原因留给屏。
 *
 * 这个文件必须在 app.js **之前**执行（index.html 的 defer 顺序）：否则首屏那次
 * `/api/whoami` 已经发出去，不会被计数。
 */
(function () {
  "use strict";

  var GRACE = 250;        // 宽限：本地缓存命中常在 40–100 ms 回来，宽限内什么都不该闪
  /*: 两挡阈值做成**可写**（FEEDBACK.slowMs = 1500）：验收要确定性触发「变琥珀/变红」，
     否则只能干等 30 s / 2 min（docs/21 §6 第 10 条）。默认值就是设计里的 30 s / 120 s。 */
  var TIMING = { slowMs: 30000, stuckMs: 120000 };
  var ERR_HOLD = 1200;    // 失败色停留
  var TOAST_MS = 1500;    // 与 docs/21 §3.1 的"1.5 s 自消"一致

  var pending = 0;        // 在飞的 HTTP 请求数（不是命令数：一次请求里可能跑 20 条命令）
  var visible = false;
  var startedAt = 0, graceTimer = 0, hideTimer = 0, tick = 0;

  /*: 给验收用的确定性读数：等 DOM 之外还能看"条亮过几次"（docs/21 §6 要求不 sleep）。 */
  var counts = { requests: 0, shown: 0, toasted: 0, results: 0, confirms: 0 };

  var bar = null, fill = null, sayLine = null, toastBox = null, modal = null;

  function ensureBar() {
    if (bar || !document.body) return;
    bar = document.createElement("div");
    bar.id = "gbar";
    bar.hidden = true;
    bar.setAttribute("aria-busy", "false");
    fill = document.createElement("div");
    fill.className = "gbar-fill";
    bar.append(fill);
    sayLine = document.createElement("div");
    sayLine.id = "gbar-say";
    sayLine.setAttribute("role", "status");
    sayLine.setAttribute("aria-live", "polite");
    document.body.append(bar, sayLine);
  }

  function say(text) {
    if (sayLine) sayLine.textContent = text || "";
  }

  function isApi(url) {
    try {
      return new URL(String(url), location.href).pathname.indexOf("/api/") === 0;
    } catch (error) {
      return false;
    }
  }

  function begin() {
    pending += 1;
    counts.requests += 1;
    if (pending === 1) {
      if (visible) { window.clearTimeout(hideTimer); return; }   // 上一条正在淡出：续上，不重新宽限
      graceTimer = window.setTimeout(show, GRACE);
    } else {
      say(pending + " 条请求在跑 · " + (pending - 1) + " 条在服务端排队（一次只跑一条命令）");
    }
  }

  function show() {
    if (visible || pending === 0) return;
    ensureBar();
    if (!bar) return;
    visible = true;
    counts.shown += 1;
    startedAt = Date.now();
    bar.hidden = false;
    bar.classList.add("on");
    bar.setAttribute("aria-busy", "true");
    say("请求中…");
    tick = window.setInterval(function () {
      var seconds = Math.floor((Date.now() - startedAt) / 1000);
      if (seconds >= TIMING.stuckMs / 1000) {
        bar.dataset.state = "stuck";
        say("已等 " + Math.floor(seconds / 60) + " 分钟：可能卡在一条大查询上，可以继续等；"
            + "刷新不会中断命令");
      } else if (seconds >= TIMING.slowMs / 1000) {
        bar.dataset.state = "slow";
        say("已等 " + seconds + " 秒——服务端一次只跑一条命令，你的请求可能在排队");
      } else if (seconds >= 2) {
        say(pending > 1 ? ("已等 " + seconds + " 秒 · " + (pending - 1) + " 条在排队")
                        : ("已等 " + seconds + " 秒"));
      }
    }, 500);
  }

  function end(kind) {
    pending = Math.max(0, pending - 1);
    counts.last = kind;
    if (kind !== "ok") {
      if (bar) bar.dataset.state = "err";
      say(kind === "net" ? "请求没发出去（网络）" : ("请求失败（" + kind + "）"));
    }
    if (pending === 0) {
      window.clearTimeout(graceTimer);
      window.clearInterval(tick);
      hideTimer = window.setTimeout(function () {
        visible = false;
        if (bar) {
          bar.classList.remove("on");
          bar.hidden = true;
          bar.setAttribute("aria-busy", "false");
          delete bar.dataset.state;
        }
        say("");
      }, kind === "ok" ? 120 : ERR_HOLD);
    } else {
      say(pending + " 条请求在跑 · " + (pending - 1) + " 条在服务端排队（一次只跑一条命令）");
    }
  }

  var nativeFetch = window.fetch ? window.fetch.bind(window) : null;
  if (nativeFetch) {
    window.fetch = function (input, init) {
      var url = (input && input.url) ? input.url : input;
      if (!isApi(url)) return nativeFetch(input, init);
      begin();
      /* **两臂都要收尾**：只写 then 会在 reject 时把 `pending` 永久留高，条就永远亮着
         （docs/21 §9 点名的最大风险）。 */
      var request;
      try {
        request = nativeFetch(input, init);
      } catch (error) {
        end("net");
        throw error;
      }
      return request.then(function (response) {
        end(response && response.ok ? "ok" : ("HTTP " + (response ? response.status : "?")));
        return response;
      }, function (error) {
        end("net");
        throw error;
      });
    };
  }

  /* ---------------------------------------------------------------- toast */

  function ensureToastBox() {
    if (toastBox || !document.body) return;
    toastBox = document.createElement("div");
    toastBox.className = "fb-toastbox";
    document.body.append(toastBox);
  }

  /*: 一条 toast 最多两行（≈48 汉字）；超过就该写回屏里的持久面，见 docs/21 §3.1。 */
  function toast(text, kind) {
    ensureToastBox();
    if (!toastBox) return;
    counts.toasted += 1;
    var node = document.createElement("div");
    node.className = "fb-toast";
    if (kind === "bad") node.dataset.kind = "bad";
    node.textContent = String(text || "");
    toastBox.append(node);
    window.setTimeout(function () {
      node.classList.add("out");
      window.setTimeout(function () { node.remove(); }, 200);
    }, TOAST_MS);
  }

  /* ---------------------------------------------------------------- 弹窗 */

  function closeModal() {
    if (!modal) return;
    var back = modal.__invoker;
    modal.remove();
    modal = null;
    if (back && back.focus) { try { back.focus(); } catch (error) { /* 元素可能已不在 */ } }
  }

  function buildModal(cls) {
    closeModal();
    modal = document.createElement("div");
    modal.className = "fb-mask";
    var card = document.createElement("div");
    card.className = cls;
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-modal", "true");
    modal.append(card);
    modal.__card = card;
    modal.__report = document.createElement("div");
    modal.__report.setAttribute("role", "status");
    modal.__report.setAttribute("aria-live", "polite");
    modal.addEventListener("click", function (event) {
      if (event.target === modal) closeModal();
    });
    document.body.append(modal);
    return card;
  }

  /*: Esc 用 capture + stopPropagation：否则会顺手触发 app.js 的"关抽屉/后退"
     （与 xio.js:563-570 同一条做法）。 */
  function onKey(event) {
    if (!modal) return;
    if (event.key === "Escape") {
      event.stopPropagation();
      event.preventDefault();
      if (modal.__cancel) modal.__cancel();
      else closeModal();
    }
  }
  document.addEventListener("keydown", onKey, true);

  /** 结果框：C 级请求回来之后。`commands` 是服务端回显的真实 argv，前端不拼命令。 */
  function result(opts) {
    var options = opts || {};
    counts.results += 1;
    var card = buildModal("fb-result");
    card.dataset.kind = options.ok ? "ok" : "bad";
    if (options.invoker) modal.__invoker = options.invoker;

    var head = document.createElement("div");
    head.className = "fb-result-h";
    head.textContent = (options.title || "结果") + (options.ok ? "：完成" : "：没成功");
    card.append(head);

    var body = document.createElement("div");
    body.className = "fb-result-b";
    body.textContent = String(options.text || "");
    card.append(body);

    var commands = (options.commands || []).filter(Boolean);
    if (commands.length) {
      var pre = document.createElement("pre");
      pre.className = "fb-cmd";
      pre.textContent = commands.join("\n");
      card.append(pre);
    }

    var actions = document.createElement("div");
    actions.className = "fb-result-a";
    var close = document.createElement("button");
    close.className = "fb-btn";
    close.type = "button";
    close.textContent = "关闭";
    close.addEventListener("click", closeModal);
    actions.append(close);
    if (commands.length) {
      var copy = document.createElement("button");
      copy.className = "fb-btn fb-btn-strong";
      copy.type = "button";
      copy.textContent = "复制命令";
      copy.addEventListener("click", function () {
        var text = commands.join("\n");
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(function () { copy.textContent = "已复制"; },
                                                   function () { copy.textContent = "复制失败"; });
        } else {
          copy.textContent = "复制失败";
        }
      });
      actions.append(copy);
    }
    card.append(actions);
    modal.__cancel = closeModal;
    close.focus();
    return true;
  }

  /** 确认框：C 级点击之后、请求发出之前。返回 Promise<false|true|string>。
   *
   *  文案**只按动作名生成**（docs/21 §3.2）：调用处给 `label` + `action`，不给整段句子，
   *  否则 14 个调用点会长出 14 种说法。
   *
   *  `field`（可选，`{label, placeholder, value, max}`）在框里加一格输入：这时 resolve 的是
   *  **输入的那串字**（取消仍是 `false`）。只给"动作需要一个名字"的那几条用（建区）；
   *  空着不许发，Enter 等于点确定。没有 `field` 的调用点行为一个字都没变（还是 `true`/`false`），
   *  所以删区 / 重建索引那些老调用点不用改。 */
  var IRREVERSIBLE = {};   // action → 那句警示；没登记的就是可撤销/与稿子一致的那些
  ["rebuild", "compact", "snapshot", "restore", "account-remove", "workspace-delete",
   "corpus-add", "corpus-update", "corpus-delete", "approve-all", "approve-ids",
   "request-approve-ids", "account-disable", "crawl-start"].forEach(function (action) {
    IRREVERSIBLE[action] = "⚠ 不能撤销：命令跑完前，其它写操作会被全局锁挡住";
  });
  delete IRREVERSIBLE["corpus-delete"];     // 加墓碑、可恢复（admin.js 的原话）

  function confirmBox(opts) {
    var options = opts || {};
    counts.confirms += 1;
    return new Promise(function (resolve) {
      var card = buildModal("fb-result");
      card.dataset.kind = "confirm";
      if (options.invoker) modal.__invoker = options.invoker;

      var head = document.createElement("div");
      head.className = "fb-result-h";
      head.textContent = options.label || "确定吗";
      card.append(head);

      var body = document.createElement("div");
      body.className = "fb-result-b";
      body.textContent = options.text
        || ("这会真的执行 `" + (options.command || options.action || "命令") + "`。");
      card.append(body);

      var field = options.field || null;
      var input = null;
      if (field) {
        var wrap = document.createElement("label");
        wrap.className = "fb-field";
        var cap = document.createElement("span");
        cap.className = "fb-field-label";
        cap.textContent = String(field.label || "名字");
        input = document.createElement("input");
        input.className = "fb-input";
        input.type = "text";
        input.spellcheck = false;
        input.value = String(field.value === null || field.value === undefined ? "" : field.value);
        input.placeholder = String(field.placeholder || "");
        if (field.max) input.maxLength = Number(field.max) || 0;
        wrap.append(cap, input);
        card.append(wrap);
      }

      if (IRREVERSIBLE[options.action]) {
        var warn = document.createElement("div");
        warn.className = "fb-warn";
        warn.textContent = IRREVERSIBLE[options.action];
        card.append(warn);
      }
      if (options.hint) {
        var hint = document.createElement("div");
        hint.className = "fb-hint";
        hint.textContent = options.hint;
        card.append(hint);
      }

      var actions = document.createElement("div");
      actions.className = "fb-result-a";
      var cancel = document.createElement("button");
      cancel.className = "fb-btn";
      cancel.type = "button";
      cancel.textContent = "取消";
      function settle(value) { closeModal(); resolve(value); }
      cancel.addEventListener("click", function () { settle(false); });
      var go = document.createElement("button");
      go.className = "fb-btn" + (IRREVERSIBLE[options.action] ? " fb-btn-no" : " fb-btn-strong");
      go.type = "button";
      go.textContent = options.ok || options.label || "确定";
      function typedNow() { return input ? String(input.value || "").trim() : ""; }
      if (input) {
        /*: 空名字不许发：那颗按钮先暗着（与危险区"名字对上才点亮"同一条做法）。 */
        go.disabled = typedNow() === "";
        input.addEventListener("input", function () { go.disabled = typedNow() === ""; });
        input.addEventListener("keydown", function (event) {
          if (!event.key || event.key !== "Enter") return;
          event.preventDefault();
          if (!go.disabled) settle(typedNow());
        });
      }
      go.addEventListener("click", function () {
        if (input && typedNow() === "") return;
        settle(input ? typedNow() : true);
      });
      actions.append(cancel, go);
      card.append(actions);

      modal.__cancel = function () { settle(false); };
      /* 破坏性动作不把 Enter 交给它（docs/21 §3.3）；要输入的那种，焦点本来就在输入框里。 */
      if (input) input.focus();
      else cancel.focus();
    });
  }

  /*: 把「这一动作不能撤销吗」这一条**导出去**：管理页那个既有确认框（.ovl）也要显示同一句，
     否则同一个动作在两种确认框里的说法会分叉（docs/21 §3.2 的整条理由）。 */
  function warningFor(action) { return IRREVERSIBLE[String(action || "")] || ""; }

  window.FEEDBACK = {
    toast: toast,
    result: result,
    confirm: confirmBox,
    warningFor: warningFor,
  };
  /*: 给验收的两组读数：shown 是"条到底出现过没有"（不受 250 ms 宽限时序影响），
     last 是最后一次结束时的状态（ok / HTTP 500 / 
et）。 */
  FEEDBACK.slowMs = TIMING.slowMs;
  FEEDBACK.stuckMs = TIMING.stuckMs;
  Object.defineProperty(FEEDBACK, "slowMs", {
    get: function () { return TIMING.slowMs; },
    set: function (value) { TIMING.slowMs = Number(value) || 30000; },
  });
  Object.defineProperty(FEEDBACK, "stuckMs", {
    get: function () { return TIMING.stuckMs; },
    set: function (value) { TIMING.stuckMs = Number(value) || 120000; },
  });
  window.__feedback = counts;
})();
