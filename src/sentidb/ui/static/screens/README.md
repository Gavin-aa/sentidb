# `screens/` —— 一屏一个文件

## 为什么拆

`app.js` 原来是一个 1391 行的单文件，六个屏的渲染函数全在里面。这样**没法并行改**：
两个人同时动 `app.js` 必然冲突。

拆开之后，**每屏一个 `.js` + 一个 `.css`**，谁也不必碰别人的文件。

## 接口（`screens/*.js` 必须照这个写）

```javascript
/* screens/mainlib.js */
(function () {
  "use strict";

  function render(data, ctx) {
    /* 返回一个 DOM 节点（通常是 <main> 里的内容）；ctx 见下 */
    return node;
  }

  window.SCREENS = window.SCREENS || {};
  window.SCREENS["#/mainlib"] = {
    render: render,
    load: load,          // 可选：自己取数据并渲染；不写就用 app.js 的缺省取数
    css: "mainlib",      // 对应的 CSS 文件（同名）
  };
})();
```

### `ctx` 里有什么（公共工具，别在屏幕里重写）

| 名字 | 干什么 |
|---|---|
| `ctx.app` | `#app` 那个节点（`render` 的返回值会被 `replaceChildren` 进去） |
| `ctx.el(tag, attrs, text)` | 建元素；`attrs` 支持 `class` / `id` / `dataset` / `on*` / 任意属性 |
| `ctx.fmt(value)` | 数字/空值格式化（`—` / 千分位） |
| `ctx.cell(label, value, hint)` | 一格统计块 |
| `ctx.grid(values, columns)` | 统计块栅格 |
| `ctx.renderTable(columns, rows)` | 渲染一张表（**不会**绑行点击） |
| `ctx.clickableRows(table, rows)` | 给表的每一行绑"点开抽屉"（**总库/区/人/问题共用这一套**） |
| `ctx.api(path)` | `fetch` 一个 `/api/*` 并解析 JSON；失败抛错 |
| `ctx.navigate(hash)` | 改地址栏 |
| `ctx.disabledNotice(entry)` | 把 `{label, reason}` 渲染成一条"做不到 + 为什么" |

## CSS 的三条规矩

1. **只写自己那一屏的类**，前缀用屏名：`.mainlib-*` / `.ws-*` / `.adm-*`。
2. **不许改 `app.css`** 里的公共变量与通用组件（`panel` / `grid` / `cell` / `note` / `tbl`）。
3. **参考稿子时，把稿子的 `<style>` 里对应的类原样抄过来**，加上前缀即可。
   稿子的类名是权威——`frames` / `rail` / `facet` / `qpanel` / `res` 这些名字
   **要保留语义**，不要另发明一套。

## 一个必须做的自检

写完把稿子里出现的**每一个主要 class 名** grep 一遍自己的 CSS：

```powershell
Select-String -Path src\sentidb\ui\static\screens\mainlib.css -Pattern '\.frames|\.rail|\.facet' |
  Measure-Object | Select-Object -ExpandProperty Count
```

**计数为 0 就说明那一块没照稿子做。** 这条是硬证据——上一版六个屏全部
"跑偏"，最硬的证据就是 `app.css` 里 `.frames/.rail/.facet/.qpanel` 计数全为 0。
