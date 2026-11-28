/* 最小 DOM 桩：只为"渲染函数跑得起来"这件事服务。
 *
 * 为什么需要它：`node --check` 只验语法，验不了"这个变量有没有定义"。
 * `queryTable is not defined` 这种 ReferenceError 语法完全合法，只有**真跑一遍**
 * 渲染函数才会炸。这里用一个够用的 DOM 替身把每个路由都跑一次。
 *
 * 输入：一个 JSON 文件 `{"/api/landing": {...}, ...}`（由 Python 侧从视图函数拿）。
 * 输出：`{route: renderedText}` 或 `{route: {"error": "..."}}`。
 */
"use strict";

const fs = require("fs");
const vm = require("vm");

const payloads = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const appJs = fs.readFileSync(process.argv[3], "utf8");

class Node {
  constructor(tag) {
    this.tag = tag;
    this.parent = null;
    this.children = [];
    this.attributes = {};
    this.className = "";
    this.dataset = {};
    this._text = "";
    this.listeners = {};
    this._classes = new Set();
  }
  get classList() {
    const self = this;
    return {
      add(...names) { for (const name of names) self._classes.add(name); },
      remove(...names) { for (const name of names) self._classes.delete(name); },
      contains(name) { return self._classes.has(name); },
      toggle(name) { if (self._classes.has(name)) self._classes.delete(name); else self._classes.add(name); },
    };
  }
  append(...kids) { for (const kid of kids) this.appendChild(kid); }
  appendChild(kid) {
    // `DocumentFragment`：真实 DOM 里挂上去的是它的**子节点**，自己不入树。
    // `admin.js` 用它批量建行；桩以前没有 `createDocumentFragment`，那里直接炸。
    if (kid && kid.tag === "#fragment") {
      for (const child of kid.children.slice()) this.appendChild(child);
      kid.children = [];
      return kid;
    }
    kid.parent = this;
    this.children.push(kid);
    return kid;
  }
  remove() {
    if (!this.parent) return;
    this.parent.children = this.parent.children.filter((kid) => kid !== this);
    this.parent = null;
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  getAttribute(name) { return this.attributes[name]; }
  addEventListener(name, handler) { (this.listeners[name] ||= []).push(handler); }
  replaceChildren(...kids) { this.children = []; this._text = ""; this.append(...kids); }
  get textContent() { return this._text; }
  set textContent(value) { this._text = String(value); }
  querySelector(selector) {
    const tag = String(selector).replace(/^[.#]/, "").split(" ")[0];
    const found = [];
    const walk = (node) => {
      for (const kid of node.children) {
        if (kid.tag === tag) found.push(kid);
        walk(kid);
      }
    };
    walk(this);
    return found[0] || null;
  }
  querySelectorAll(selector) {
    const tag = String(selector).replace(/^[.#]/, "").split(" ")[0];
    const found = [];
    const walk = (node) => {
      for (const kid of node.children) {
        if (kid.tag === tag) found.push(kid);
        walk(kid);
      }
    };
    walk(this);
    return found;
  }
  text() {
    const parts = [];
    if (this._text) parts.push(this._text);
    for (const kid of this.children) parts.push(kid.text());
    return parts.join(" ");
  }
}

const app = new Node("#app");
const listeners = { window: {}, document: {} };

//: `index.html` 里**静态存在**的 id（与那个文件一一对应；多一个都会让桩比浏览器宽容）。
const STATIC_IDS = ["app", "meta", "meta-store", "meta-head", "meta-who",
                    "footer-source", "app"];
const nodesById = new Map([["app", app]]);

const documentStub = {
  createDocumentFragment: () => new Node("#fragment"),
  createElement: (tag) => new Node(tag),
  createTextNode: (text) => {
    const node = new Node("#text");
    node.textContent = text;
    return node;
  },
  // **任何 id 都给一个节点**：真实 `index.html` 里有 `meta-store` / `meta-head` /
  // `meta-who` / `footer-source` 这些槽位。以前这里只认 `app`，于是
  // `metaStore.textContent = …` 抛 `Cannot set properties of null`——渲染根本没跑完，
  // 而失败被当成"一段正常文本"交回去了（假防线）。
  getElementById: (id) => {
    // 浏览器语义：**没挂上去的元素就是 null**。只对 `index.html` 里真的存在的 id
    // 返回节点——放宽到"任何 id 都给节点"会把 `getElementById(...).remove()` 这种
    // 真实分支掩盖掉（`drawer` 在打开之前不该存在）。
    if (STATIC_IDS.includes(id)) {
      if (!nodesById.has(id)) nodesById.set(id, new Node("#" + id));
      return nodesById.get(id);
    }
    return nodesById.get(id) || null;
  },
  querySelectorAll: () => [],
  addEventListener: (name, handler) => { listeners.document[name] = handler; },
  body: new Node("body"),
};

const locationStub = { hash: "#/" };

const windowStub = {
  addEventListener: (name, handler) => { listeners.window[name] = handler; },
  location: locationStub,
  history: { back() {} },
};

const fetchStub = async (url) => {
  const key = String(url).replace(/^.*\/api/, "/api");
  const path = key.split("?")[0];
  if (!(path in payloads)) throw new Error("没有这份载荷：" + path);
  return { ok: true, json: async () => payloads[path] };
};

const sandbox = {
  document: documentStub,
  window: windowStub,
  location: locationStub,
  fetch: fetchStub,
  console,
  URLSearchParams,
  String,
  Object,
  Array,
  JSON,
  Math,
  Number,
  encodeURIComponent,
  decodeURIComponent,
  setTimeout,
};
sandbox.globalThis = sandbox;

const context = vm.createContext(sandbox);
vm.runInContext(appJs, context, { filename: "app.js" });

// 可选的第 5 个参数：屏幕文件（`screens/*.js`），**逗号分隔可以给多个**。
// 载入后 `#/mainlib` 这类路由会走屏幕注册的 `render`，**不是** app.js 里的旧实现。
//
// ⚠️ 这一格必须与浏览器里 `<script>` 加载的那一组**一致**。少给一个文件，
// 那个屏就静默回退到旧实现 —— 测试绿着，但测的是另一份代码。
const screenJs = process.argv[5];
if (screenJs) {
  for (const file of screenJs.split(",").map((one) => one.trim()).filter(Boolean)) {
    if (fs.existsSync(file)) {
      vm.runInContext(fs.readFileSync(file, "utf8"), context, { filename: file });
    }
  }
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 20));

/**
 * 路由 → 载荷键。
 *
 * **参数化路由必须映射到不带参数的那个键**：`#/workspace/main` 的载荷来自
 * `/api/workspace?ws_id=main`，键是 `/api/workspace`。原来直接 `"/api" + route`
 * 会拼出 `/api/workspace/main`（不存在的键）⇒ 屏幕拿到**空载荷**，照样能跑完、
 * 照样 `ok:true` —— 测试绿着，但测的是一个没有数据的页面。
 *
 * 这条与"数据给了没画""假防线"同一类：**跑得起来 ≠ 测到了东西**。
 */
function payloadKeyFor(route) {
  const path = route.replace(/^#/, "");
  const [bare] = path.split("?");
  const segments = bare.split("/").filter(Boolean);
  // `/workspace/<id>` / `/person/<id>` / `/question/<id>` / `/content/<kind>/<id>`
  // 都归到第一段那个集合键上。
  if (segments.length > 1) return "/api/" + segments[0];
  return "/api" + bare;
}

async function renderRoute(route) {
  locationStub.hash = route;
  app.replaceChildren();
  const screen = sandbox.SCREENS && sandbox.SCREENS[route];
  if (screen && typeof screen.render === "function") {
    // 屏幕注册优先（与浏览器里 `route()` 的分派同一个判据）
    const payload = payloads[payloadKeyFor(route)] || {};
    const node = screen.render(payload, sandbox.SCREEN_CTX);
    if (node) app.appendChild(node);
    return (app.text() + " " + documentStub.body.text()).trim();
  }
  // `route()` 是 app.js 在 `hashchange` 上注册的那个
  const handler = listeners.window.hashchange;
  if (!handler) throw new Error("app.js 没有注册 hashchange（route 不可调用）");
  handler();
  await flush();
  await flush();
  return (app.text() + " " + documentStub.body.text()).trim();
}

(async () => {
  const routes = JSON.parse(process.argv[4] || "[]");
  const out = {};
  for (const route of routes) {
    try {
      out[route] = { ok: true, text: await renderRoute(route) };
    } catch (error) {
      // **失败与"渲染出一段话"必须能区分**：结构化返回，不许把异常写成文本
      out[route] = {
        ok: false,
        error: String(error && error.stack ? error.stack.split("\n")[0] : error),
      };
    }
  }
  process.stdout.write(JSON.stringify(out));
})();
