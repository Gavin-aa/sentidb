# 内容抽屉 + 人的完整页 + 问题的完整页 · 100% 复刻审计清单

- 日期：2026-11-16
- 状态：**第一步（审计清单 + 已跑尺子；未改任何代码）**
- 唯一标准（三份）：
  - `docs/superpowers/design/mockups/12-screen-content-drawer-v3.html`（抽屉）
  - `docs/superpowers/design/mockups/22-person-page-v3-io.html`（人页）
  - `docs/superpowers/design/mockups/23-question-page-v2-io.html`（问题页）
- 目标：内容、功能、设计、字号**一模一样**。稿子没写的地方（Esc / 历史 / focus）不算"复刻"，只能算"我们的决定"，必须在 §6 单列，不许混进"复刻完成"里报。

---

## 0. 硬事实普查（先数，不整份吞）

### 0.1 三份稿子的规模

| 项 | 抽屉 12 | 人页 22 | 问题页 23 |
|---|---|---|---|
| 字节 / 行 | 21.4KB / 400 | 39.6KB / 849 | 40.1KB / 863 |
| `<style>` 块 | 1 | 1 + 1（XIO，L195） | 1 + 1（XIO，L196） |
| CSS 字节 | 9.6KB | 12.1KB | 13.8KB |
| CSS 规则组 | **104** | **134** | **154** |
| `@media` | **0** | **0** | **0** |
| `@keyframes` | 0 | 0 | 0 |
| `border-radius` | **0** | **0** | **0** |
| `box-shadow` | 1（`.trow.focus` 内阴影） | 2（XIO 菜单/弹窗） | 2（同上） |
| `transition` / `animation` | **0 / 0** | **0 / 0** | **0 / 0** |
| `1px` 发丝线 | 22 | 25 | 28 |
| `:hover` 规则 | 12 | 12 | 13 |
| `:focus` 规则 | **0** | 1（仅 `.xio-dlg textarea:focus`） | 1（同上） |
| `::before/::after` | 0 | 0 | 0 |
| `<script>` | **0** | 2（XIO） | 2（XIO） |
| `<svg>` | **0** | 0 | 0 |
| 可点：`button` / `<a>` | 3 / 3 | **18** / 0 | **16** / 0 |
| `cursor:pointer` | 7 | 8 | 9 |
| `<input>` / `<textarea>` | 0 | 1（导入名单） | 1 |
| 不同 class 名 | 67 | 79 | 77 |

**四条硬结论（直接影响做法）**：

1. **零圆角、零过渡、零动画、零 `@media`、零伪元素、零 SVG 图标。** 全屏直角、无位移。任何 `border-radius` / `transition` / 媒体查询出现在实现里都是**新加的**，不是复刻。
2. **抽屉稿 0 行 JS**，人页/问题页只有 XIO 导入导出的 JS。所以 **Esc、深链、历史、focus 陷阱、返回后滚动位置——稿子一个字都没写**。这些只能当"我们的决定"，不能当"复刻完成"。
3. 图标全是**字符**：`←`（返回）、`✕`（关）、`⋯`（更多）、`↗`（外链）、`▾`（展开）。不自造 SVG。
4. `--sel:#F3F0E8` 三份都**声明了但一次没用**，`reader.css` 里也没有 → **无影响，不用补**。

### 0.2 三份 `:root` 逐字节相同（13 token，必须逐个对齐，不许新造）

```
--bg:#FAF9F6  --ink:#191816  --ink-2:#3B3833  --muted:#6E6A62  --faint:#9A948A
--rule:#E4DFD5  --rule-soft:#EFEBE3  --panel:#F5F2EA  --sel:#F3F0E8
--yes:#2C5D4F  --no:#8E3B2C
--mono: ui-monospace,"SF Mono","JetBrains Mono",Consolas,"Liberation Mono",monospace
--sans: system-ui,-apple-system,"PingFang SC","Microsoft YaHei","Noto Sans SC",sans-serif
```

`reader.css` 现有 12 个（`--r-` 前缀，缺 `--sel`）→ 值全对，前缀隔离是故意的。

### 0.3 字号 / 字距 / 行高 —— 这是一份"要一模一样"的字号账

| 屏 | 不同 `font-size` 值 | 声明次数 |
|---|---|---|
| 抽屉 | **13 种**：8.5 / 9 / 9.5 / 10 / 10.5 / 11 / 11.5 / 12 / 12.5 / 13 / 13.5 / 15 / 19 | 35 |
| 人页 | **12 种**：9 / 9.5 / 10 / 10.5 / 11 / 11.5 / 12 / 12.5 / 13 / 13.5 / 14 / **26** | 49 |
| 问题页 | **12 种**：同上 | 60 |

- 字号**不是** 12/13/14 这种整档，**有 8.5 / 9.5 / 10.5 / 11.5 / 12.5 / 13.5 六个半档**。少一个半档就是"不一样"。
- `letter-spacing`：抽屉 **10 种**（`-.005em` `-.012em`* `.01` `.02` `.04` `.06` `.08` `.1` `.12` `.14` `.16`em）。小字号靠 `.08`/`.12`/`.14em` 撑开，**这是设计的一部分**，不是随手写的。
- `line-height`：抽屉 5 种（`1` `1.5` `1.6` `1.7` `1.75`）；两页 6 种（`1.25` `1.5` `1.6` `1.7` `1.8` `1.9`）。
- `font-weight` 只有 **500 / 600** 两档（没有 400/700）。等宽字体数字一律 500。
- `text-transform:uppercase` 只用在表头和侧栏小标（`.thead` / `.rail-h` / `.pthead` / `.arow.h`）。
- **`font-variant-numeric:tabular-nums` 抽屉 8 处 / 人页 18 处 / 问题页 24 处** —— 所有数字列必须等宽，否则"1,204"和"212"对不齐。

### 0.4 色值

- 变量 13 个（§0.2）+ 少量硬编码 hex。
- 硬编码里**必须原样保留**的（没有 token）：
  `#fff`（面板白）、`#FCFBF8`（浅底/表头）、`#FBF4F0`（危险按钮底）、`#F7ECE6`（危险 hover）、`#B3AB99`、`#B3ACA0`、`#C0B8A8`（柱子浅色）、`#C6BFB0`（勾选框边）、`#C9C2B2`、`#CBC3B2`（滚动条）、`#CFC8BA`、`#E4DFD5`（XIO 边框）、`#F0EBE1`（滚动条槽左边线）、`#F5F2EA`（XIO 按下）、`#191816`（XIO 文字，硬编码不用 var）、`#000`（`.btn.dark:hover`）、`#EDE8DC`（`.facet.on` 底）。
- `rgba()` 7~8 个，语义化：`rgba(44,93,79,.25/.28)`（yes 淡边）、`rgba(107,90,46,.28)`（b 类）、`rgba(74,74,107,.28)`（c 类）、`rgba(122,82,48,.28)`（d 类）、`rgba(142,59,44,.3/.38/.82/.07)`（no 系列）。
- **`.kind` 四色**（回答/文章/想法/评论）：`.a`→`#2C5D4F`、`.b`→`#6B5A2E`、`.c`→`#4A4A6B`、`.d`→`#7A5230`。稿子只画了 a/b，c/d 有样式。

---

## 1. 架构维度 —— 待查/待验

### 1.1 抽屉到底是"覆盖层"还是"挤占布局"？稿子的答案是：**挤占，不是覆盖**

稿子原文（`12` L117）：

```css
.drawer{width:340px;flex-shrink:0;border-left:1px solid var(--rule);background:#fff;
  display:flex;flex-direction:column;min-height:0}
```

而它的父级是：

```css
.shell{...;height:860px;overflow:hidden}      /* 整屏定高 860 */
.body {flex:1;display:flex;min-height:0;overflow:hidden}
.rail {width:196px;flex-shrink:0}             /* 左 196 */
.res  {flex:1;min-width:0}                    /* 中 伸缩 */
```

**结论：抽屉是 `.body` 这一 flex 行里的第三个兄弟，340px 固定不吃亏，中间列表自己缩。** 全稿 `position:fixed` 出现 0 次、`z-index` 0 次、`backdrop-filter` 0 次、半透明遮罩 0 次。

**要验**：
- [ ] 我们画的是"覆盖到列表上"还是"和列表并排"？—— 必须是**并排挤占**，否则 340 的 `flex-shrink:0` 和"中间列表被压"的设计意图（L391「340 → 760 会把中间列表压到只剩两列」）都落空。
- [ ] 抽屉开着时，**左侧 rail(196) 与列表是否都还在**？（稿子都在，抽屉不是独立页）
- [ ] 有没有多余的遮罩 / `position:fixed` / `z-index` / 阴影？有就是新加的。
- [ ] `.shell` 的 860 定高要不要照搬到实际屏？照搬则短屏会切，这是稿子的取舍，**先记录不擅改**。

### 1.2 "变成完整页"跳哪？

- 人 → `22`（人页），问题 → `23`（问题页）。**这两条成立。**
- **内容（回答/文章/想法/评论）→ 稿子明写没有。** 见 §6 冲突 C1。

### 1.3 打开 / 关闭怎么改历史（**稿子未定义**）

稿子 0 行 JS，所以以下全部是我们的决定，**必须在实现里显式选一个并写进注释**：
- [ ] 开抽屉：`pushState` 还是 `replaceState`？关抽屉：`history.back()` 还是 `push` 一个新态？
- [ ] 连开 A→B→C 三张抽屉，要几次"关"才回到列表？
- [ ] 深链（`/c/answer/57275132` 直接打开）—— 抽屉态能不能直接落地？落地后点 ✕ 去哪？
- [ ] 返回键与页内 `← 返回「内卷研究」` 是**两条不同的路**：`.back` 是页内按钮（返回**区**），不是浏览器后退。别接成 `history.back()`。
- [ ] 关抽屉后**列表滚动位置**要不要还原（稿子未定；建议保留，因为抽屉是并排的，列表本来就没动）。

### 1.4 加载态 / 错误态 / 空态

- 稿子 **0 个 spinner、0 个 skeleton、0 个错误文案**。三份都是"已经拿到数据的成品态"。
- 所以加载/错误态**不能声称复刻**，只能自定，且**视觉语法要跟稿子一致**：直角、发丝线、`--faint` 小字、等宽小标。
- 稿子有真实空态的地方只有一处：**人页「事件」页签**（见 §4.1），而且是**红的**，不是灰的。

### 1.5 页签结构（页签数不一样，别抄错）

| 屏 | 页签 | 数量 |
|---|---|---|
| 人页 22 | 他说了什么 · 关系 · 事件 · 时间 | **4** |
| 问题页 23 | 回答 · 回答者 · 时间 | **3**（无"关系"、无"事件"） |

- 页签是**同一页内切换**（4 个 `.frame` 是 4 种状态稿），不是四个路由。
- [ ] 验：人页 4 个 / 问题页 3 个，标签文字逐字一致（`他说了什么` 不是"他说过什么"）。
- [ ] 验：切页签后 `.tabs` 那条 1px 底线**不许跳** —— `.tab{margin-bottom:-1px;border-bottom:2px solid transparent}`、`.tab.on{border-bottom-color:var(--ink)}` 靠负 1px 咬住容器线。
- [ ] 问题页的"回答者"页签里 `.ahead` 还有一行统计（`87 个回答 · 87 位答主` + `前 3 条回答合计占 12% 的赞`）—— 数据要现算。

### 1.6 人页/问题页的外框

两页都在 `.frame{max-width:1180px;margin:0 auto}` 里，`.page` 带 `1px solid var(--rule)` + `var(--bg)` 底；**没有 rail、没有 topbar、没有抽屉**。返回条 `.back` 是页内第一行。
- [ ] 验：1180 不是 1320（抽屉稿 `.frame` 是 **1320**）。两个宽度、别串。

---

## 2. 设计维度 —— 待查/待验（逐块数值）

> 下面是"要一模一样"的对照表。实现必须逐值相等，**不许四舍五入到整档**。

### 2.1 抽屉 `12`（宽 **340**，无圆角）

| 块 | 值 |
|---|---|
`.drawer` | `340px` / `flex-shrink:0` / `border-left:1px solid var(--rule)` / `#fff` / 竖 flex / `min-height:0`
`.dr-h` | `padding:12px 16px` `gap:8px` `border-bottom:1px rule` `flex:0 0 auto` `background:#fff`
`.dr-h .hr` | `margin-left:auto` `gap:11px`
`.dr-id` | mono `10px` `--faint` `ls .02em`
`.dr-h .x` | `13px` `--faint` `padding:2px 3px` `line-height:1`；hover `--ink`
`.dr-scroll` | `flex:1 1 auto` `min-height:0` `overflow-y:auto` `overflow-x:hidden` `scrollbar-gutter:stable` `scrollbar-width:thin` `scrollbar-color:#CBC3B2 #FCFBF8` `overscroll-behavior:contain`
滚动条 | `::-webkit-scrollbar{width:9px}`；track `#FCFBF8` + `border-left:1px solid #F0EBE1`；thumb `#CBC3B2` + `border:2px solid #FCFBF8` + `min-height:44px`；thumb:hover `#B3AB99`
`.dr-body` | `padding:0 16px 20px`
`.sec` | `padding:13px 0 12px` `border-bottom:1px rule-soft`；`.sec.last` 去线 + `padding-bottom:6px`
`.cw-title` | `15px` `600` `lh 1.5` `ls -.005em` `margin:0`
`.cw-auth` | `12.5px` `--ink` `lh 1.5`；`.inst` mono `8.5px` `ls .08em` `--yes` `border rgba(44,93,79,.25)` `padding:0 3px` `margin-left:6px` `vertical-align:1.5px`
`.romark` | `margin-top:6px` mono `9px` `lh 1.7` `#B3ACA0` `ls .02em`
`.kv` | `grid 34px 1fr` `gap:6px 10px` `11.5px`；`.k` mono `9.5px` `ls .06em` `--faint` `padding-top:2px`；`.v` `lh 1.6`；`.v b` mono `500` `tabular-nums`；`.sep` `margin:0 5px` `#CFC8BA`；`.nf` `--faint`；`.ann` `--muted`
`.sub` | mono `9.5px` `ls .12em` `--faint` `margin:0 0 8px`；`.sub i` `9px` `ls .04em` `#B3ACA0`
`.prose` | `13px` `lh 1.75` `ls .01em` `--ink-2`；`p{margin:0 0 9px}`，`p:last-child{margin-bottom:0}`
`.dr-foot` | `padding:11px 16px 13px` `gap:10px` `border-top:1px rule` `#fff` `flex:0 0 auto`
`.dr-foot .btn.warn` | `11.5px` `padding:6px 12px` `--no` `border rgba(142,59,44,.38)` `background:#FBF4F0`；hover `#F7ECE6` + `border-color:var(--no)`

**抽屉正文宽度算式（要验）**：340 − 16×2(内边距) − 细滚动条（9px 但 `scrollbar-gutter:stable` 常驻）→ **一行约 23 个汉字**。实测行宽对不上 23 字，就是这三项里有一项错。

### 2.2 人页 `22` / 问题页 `23` 共有

| 块 | 值 |
|---|---|
`.back` | `padding:13px 30px` `gap:9px` `border-bottom:1px rule` `12px` `--muted` `cursor:pointer`；`.ar` mono `12px` `--faint`；hover 两处转 `--ink`
`.phead` | `padding:24px 30px 0` `gap:12px` `align-items:flex-start`
`.pname` | **`26px`** `600` `lh 1.25` `ls -.012em` `flex baseline gap 10`
`.inst` | mono **`9.5px`** `ls .08em` `--yes` `border rgba(44,93,79,.25)` `padding:0 4px` `vertical-align:2px` ← 与抽屉的 8.5/0 3px **不同**
`.pacts` | `margin-left:auto` `gap:8px`
`.phandle` | `padding:6px 30px 18px` mono `11.5px` `--faint` `ls .02em`；`.ext` `#B3ACA0`
`.btn` | `12px` `padding:6px 14px` `border 1px rule` `#fff` `--ink` `lh 1.5`；hover `border-color:--ink`；`.dark`=`--ink`/`#FCFBF8`/hover `#000`；`.more`=`width:32px`/`padding:6px 0`/mono `13px`/`--muted`
`.kv` | **`grid 44px 1fr`** `gap:7px 16px` `padding:16px 30px 18px` **`13px`**；`.k` mono **`10px`** `ls .06em` `padding-top:2px`；`.v` **`lh 1.5`** ← 抽屉是 34px/6-10/11.5/9.5px/1.6，**同名不同值**
`.pos` | `padding:16px 30px 18px` `gap:4px` `14px` `--ink-2` `lh 1.6`；`b` mono 500 tabular；`.range` mono `12.5px` `--muted` `nowrap`
`.tabs` | `gap:32px` `padding:0 30px` `border-bottom:1px rule`
`.tab` | `padding:13px 0 12px` **`13.5px`** `--muted` `cursor:pointer` `border-bottom:2px transparent` `margin-bottom:-1px`；hover `--ink`；`.on` `--ink` `600` `border-bottom-color:--ink`
`.pthead`/`.ptrow` | 人页 `grid 16px 46px 1fr 92px 76px auto` / 问题页 `grid 16px 1fr 110px 92px 76px auto` `gap:14px` `padding:0 30px`
`.pthead` | `height:33px` `#FCFBF8` `border-bottom 1px rule` mono **`9px`** `ls .14em` uppercase `--faint`；`.e` 右对齐 / `.c` 居中
`.ptrow` | `padding:11px 30px` `border-bottom 1px rule-soft` `cursor:pointer`；hover `#fff`；`.ptable .ptrow:last-child` **无底线**
`.ttl` | `13.5px` `--ink` **单行 ellipsis**
`.mt` | mono `10.5px` `--faint` 右 `tabular-nums` `ls .02em`
`.num` | mono `11.5px` `--ink-2` 右 `tabular-nums`
`.kind` | **`width:46px`**（抽屉是 34px）mono `9px` `ls .08em` `padding:1px 0` `text-align:center` `border 1px rule` `--muted` `background:#fff`
`.cb` | `13px × 13px` `border 1px #C6BFB0` `#fff`；`.ptrow:hover .cb` `#9A948A`
`.proj` | `gap:16px` `padding:13px 30px` `border-top:1px rule` `#FCFBF8`；`.t` `12.5px` `--muted` + `b` mono 500 `--ink` tabular；`.btn` `margin-left:auto`
`.net` | `grid 1fr 1fr` `padding:24px 30px 34px`；col1 `padding-right:44px`；col2 `border-left:1px rule` + `padding-left:44px`
`.neth` | `13.5px` `600` `ls -.005em` `margin:0 0 3px`
`.netsum` | `11.5px` `--faint` `margin-bottom:12px` `lh 1.6`
`.nrow` | `grid 1fr 118px 78px` `gap:14px` `align-items:baseline` `padding:9px 0` `border-bottom 1px rule-soft`；`:last-child` 无线
`.person` | `13.5px` `--ink` `cursor:pointer` `border-bottom:1px transparent` `padding-bottom:1px`；hover 下划线 `--ink`
`.nfans` | mono `10.5px` `--faint` 右 tabular
`.nst` | mono `10.5px` 右 `ls .02em`；`.in`→`--ink` / `.lib`→`--muted` / `.none`→`--faint`
`.empty` | `padding:104px 30px 116px` `text-align:center`；`.l1` **`14px` `--no`** `margin-bottom:10px` `ls .01em`；`.l2` `11.5px` **`rgba(142,59,44,.82)`** `lh 1.7`；`code` mono `11px` `background:rgba(142,59,44,.07)` `padding:1px 5px` `--no`
`.viz` | `padding:22px 30px 32px`
`.vizhead` | `flex baseline` `margin-bottom:20px`
`.vizcap` | `12.5px` `--muted` + `b` mono 500 `--ink` tabular
`.legend` | `margin-left:auto` `gap:20px` `11px` `--muted`；`span` inline-flex gap 6；`i` **8×8**；`.lz` `--ink` / `.ll` `#C0B8A8`
`.plot` | **`grid repeat(96,1fr)`** `align-items:end` **`height:150px`** `border-bottom:1px rule-soft`
`.bcol` | `flex align-items:flex-end justify-content:center`
`.bar` | **`width:5px`** `flex column`；`i{display:block;width:100%}`
`.bar .lib` | `#C0B8A8` ／ `.bar .zone` `--ink`
`.axis` | **`grid repeat(8,1fr)`** `margin-top:7px`；`span` mono **`9px`** `--faint` `ls .04em`

### 2.3 问题页 `23` 独有

| 块 | 值 |
|---|---|
`.pmeta` | `flex align-items:center gap:10px padding:10px 30px 18px`；`.pacts{margin-left:auto}`
`.qid` | mono `11px` `--faint` `ls .02em`
`.ik` | mono `10px` `--faint` `ls .06em` `margin-right:4px`
`.ptrow .au2` | `12px` `--muted` `nowrap` ellipsis
`.ahead` | `padding:20px 30px 14px`；`.l1` `13.5px` `--ink-2`；`.l2` `11.5px` `--faint` `margin-top:3px`；`b` mono 500 tabular
`.arow` | `grid 1fr 120px 120px 90px` `gap:14px` `align-items:baseline` `padding:11px 30px` `border-bottom 1px rule-soft`；`.arow.h` `padding:8px 30px` `border-bottom:1px rule` mono `9px` `ls .14em`；`.r` 右对齐
`.aname` | `13.5px` `--ink` `cursor:pointer` + hover 下划线（同 `.person`）
`.afans` | mono `10.5px` `--faint` 右 tabular
`.alike` | mono `11px` `--ink-2` 右 tabular
`.ast` | mono `10.5px` `--muted` 右 `ls .02em`；`.in`→`--ink` / `.none`→`--faint`
`.amore` | `padding:12px 30px 16px` mono `10px` `--faint`

**`.alist` 在稿子里没有 CSS。** 它在标记里是个纯容器（`.alist` 里装 `.arow`），样式全在 `.arow` 上。**所以实现里 `.alist` 计数为 0 是对的，别去给它补样式。**

### 2.4 XIO 导入 / 导出浮层（两页各 14 个 class，全缺）

| 块 | 值 |
|---|---|
`.xio` | `inline-flex align-items:center position:relative nowrap vertical-align:middle`
`.xio-btn` | `11px` `lh 1.5` `ls .02em` `padding:3px 9px` `cursor:pointer` `border 1px #E4DFD5` `#fff` `#191816`（**硬编码，不是 var**）；hover `border-color:#191816`；`.on` `border-color:#191816` `background:#F5F2EA`
挂载位 | `.rhead > .xio,.pthead > .xio,.vh-r > .xio{margin-left:auto}`；`.rhead>,.pthead>` 用 `justify-self:end;align-self:center`；`.proj > .xio{flex:0 0 auto;margin-left:0}`
`.xio-pre` | `100%` mono `9.5px` `lh 1.7` `#9A948A` `ls .02em` `margin-top:5px`
`.xio-mask` | `fixed 0/0/0/0` `z-index:900` `transparent`；`.dim` `rgba(25,24,22,.06)`
`.xio-menu` | `fixed` `z-index:901` `min-width:252px` `#fff` `border 1px #E4DFD5` `padding:3px 0` `box-shadow:0 10px 26px rgba(25,24,22,.12)`；`button` block 100% 左 `12px` `padding:7px 13px` 无边框；hover `#F5F2EA`
`.xio-dlg` | `fixed` `z-index:902` `width:404px` `max-width:calc(100vw - 24px)` `#fff`

> XIO 是**一个控件四处复用**（`.pthead` 导出、`.proj` 导出、`.rhead`、`.vh-r`）。稿子写死"同一个类名、同一个菜单结构"。**不许每处重写一套。**
> 语义（L197-198 原话）：导出 = 结果头同一行右端的「导出 ▾」；导入 = 「要一批键」的输入处那个「导入名单」；**样式跟次级按钮一致，不做黑底主按钮；都不下载文件**。

---

## 3. 功能维度 —— 每个可点东西的**意图**

### 3.1 抽屉（3 个 `button` + 3 个 `<a>`，但只有 1 个属于抽屉）

| 元素 | 意图 | 备注 |
|---|---|---|
`.dr-h .x` `✕` | 关抽屉 | `cursor:pointer`、`padding:2px 3px`、13px、hover 转 `--ink` |
`.dr-foot .btn.warn` `移出这个区` | **写操作（危险）** | 见 §6 冲突 C2 |
`.kind` 徽标 | 纯展示 | 不是按钮 |
正文里的作者「张三」/ 问题《…》 | **不可点** | L346/L395 明写：纯文本、无下划线、无手型。**不许加 hover underline、不许 `cursor:pointer`** |

**三条 D-04 纪律在稿子里的落点**（这是最容易做错的地方）：
- 列表里 `.au`（作者）**可点**（`cursor:pointer` + hover `border-bottom-color:--faint`）；
- 抽屉里同一个作者 **不可点**。
- 同一屏、同一个名字、两种可点性 → 实现里必须是两套 class，不能共用 `.au`。

### 3.2 人页（18 个 `button`）

| 元素 | 意图 | 备注 |
|---|---|---|
`.back` | 返回「内卷研究」（**区**，不是浏览器后退） |
`.pacts` → `只看他` | 结果集筛选到此人 |
`.pacts` → `⋯`（`.btn.more`） | 更多菜单（32px 宽、mono 13px） |
`.phandle` `↗` | 外链知乎主页（唯一外链） |
4 个 `.tab` | 切页签（不换路由） |
5 个 `.ptrow` | 点开**内容抽屉**（该条内容） |
`.proj` → `全部投影进来` | **写操作**：把库里 335 条拉进区里（全页唯一黑底主按钮） |
`.proj` 尾部 XIO | 导出"库里那 335 条" |
`.pthead` 尾部 XIO | 导出"他说了什么 · 表格 5 条" |
`.net .person`（关注他的人 / 他关注的人） | **点开的是抽屉，不换页**（L580 原话） |
`.nrow` 本身 | 无 `cursor:pointer`，不可点；只有里面的 `.person` 可点 |
`关系` 两栏表头 | 非按钮 |

> ⚠️ `.net .person` 点开"抽屉" → 需要一张**人的抽屉**（`10`/`13` 稿）。这超出本次三屏，但**点击必须落到某处**，不能死链。见 §6 待决 C4。

### 3.3 问题页（16 个 `button`）

| 元素 | 意图 |
|---|---|
`.back` | 返回区 |
3 个 `.tab`（回答 / 回答者 / 时间） | 切页签 |
8 个 `.ptrow`（回答页签） | 点开内容抽屉 |
`.pmeta .pacts` | 同人页的 只看他 / ⋯ |
`.proj` → `全部投影进来` | 写：79 个回答入区 |
`.proj` / `.pthead` 尾部 XIO | 导出 |
`.arow .aname`（8 个答主名） | 点开**人页**（`22`）或人抽屉？—— 需与 §3.2 一致 |
`.amore`「还有 79 位」 | **不是按钮**：`.amore` 无 `cursor:pointer`、无 hover 样式，是纯说明行 |
`.ahead` | 纯文字 |

### 3.4 交互里的"层级"规则（稿子明写）

- L487/L516 原话：**「浮层开着时 Esc 只关浮层，不惊动页面的『回仪表盘』」**。→ Esc 必须分层：XIO 弹窗 > XIO 菜单 > 页面返回。
- XIO 三层 z-index 已定死：mask **900** < menu **901** < dlg **902**。

---

## 4. 细节维度 —— 待查/待验

### 4.1 空态：只有一处，而且是**红的**

人页「事件」页签（L680-682）：

```html
<div class="empty">
  <p class="l1">他属于哪些簇——这条还没做。</p>
  <p class="l2">缺的命令是「按用户查事件归属」，见 <code>decisions.md</code> 的 <code>T-05</code>。</p>
</div>
```

- `.l1` **14px `var(--no)` #8E3B2C**，`.l2` **11.5px `rgba(142,59,44,.82)`**，`code` 底 `rgba(142,59,44,.07)`。
- 上下留白极狠：`padding:104px 30px 116px`。
- [ ] 验：现在实现把 `.l1` 画成 `--r-ink-2`、`.l2` 画成 `--r-faint` → **空态被画灰了，必须改成红**（见 §5.2 第 11/12 行）。

### 4.2 超长正文 / 截断

- `.prose`：**全文不截断**（稿子 6 段全列，无渐隐、无省略号、无"展开"）。滚动条细而可见。
- `.ttl` / `.ptrow .ttl` / `.ptrow .au2`：**单行 ellipsis**（`overflow:hidden;text-overflow:ellipsis;white-space:nowrap`）。全稿 `text-overflow` 只出现在这几个标题上（抽屉 2 处 / 人页 1 处 / 问题页 2 处），**没有 `-webkit-line-clamp`（0 处）**，不许做多行截断。
- `.pos .range`：`white-space:nowrap`（日期区间不许折行）。
- [ ] 验：抽屉正文六段是否真的全渲染？有没有 `overflow:hidden` 少给、把最后一段吃掉？

### 4.3 `body_html` 怎么处理（**已知已修，必须保留**）

- 现状：键名以 `_html` 结尾的字段**只报"有多少字符"，不显示原文**。
- 与稿子的冲突：抽屉要显示**正文全文 6 段**（`.prose`），而"只报字符数"意味着**正文取不到**。
- [ ] **必查（阻塞项）**：`/api/content` 返回里，`.prose` 需要的正文从哪里来？
  - 若有独立纯文本字段（如 `body_text` / `body`）→ 用它渲染 `.prose`，`body_html` 继续只报字符数。
  - 若没有 → **抽屉无法显示全文**，这是"100% 复刻"的硬缺口，必须在 §6 报给用户定夺（不能自己把 HTML 塞进 `innerHTML`）。
- [ ] 验：`body_html` 的字符数显示位置和样式（稿子没有这个 UI，属于我们的附加信息，**样式须用 `--faint` mono 小字，不许抢正文**）。

### 4.4 数字对齐

- 所有数字列必须 `font-variant-numeric:tabular-nums`：`.kv .v b`、`.ptrow .mt`、`.ptrow .num`、`.nfans`、`.afans`、`.alike`、`.pos b`、`.vizcap b`、`.ahead b`、`.netsum b`、`.proj .t b`。
- 千分位逗号原样：`1,204` / `5,200` / `2.6万` / `1.2万`。**"万"字是稿子的写法**，别改成 `26,000`。
- 右对齐：`.mt` `.num` `.nfans` `.afans` `.alike` `.ast` `.r` `.e`。

### 4.5 Esc 层级 / focus

- Esc：稿子只有 XIO 那段一句规则（§3.4），**抽屉和页面的 Esc 是空的**。
- focus：稿子**只有** `.xio-dlg textarea:focus{border-color:#191816;background:#fff}`。**按钮、页签、行全都没有 `:focus-visible`**。
- [ ] 决定并记录：要不要补 `:focus-visible`？（补 = 偏离稿子但更可用；建议补，且只用 `--ink` 1px outline，**不引入新颜色/圆角/光晕**）
- [ ] 验：抽屉打开后 focus 是否落到抽屉内、关掉后是否回原焦点（稿子未定义，属于我们的决定）。

### 4.6 三份稿子里的"说明文字"不是 UI

三份稿子末尾都有 `.note` 段落（"加宽取消改成滚动""两个钟不许合并""335 条不是一个遗憾是一个动作"）。`screentag` 黑条同理。**这些是稿子的批注，不是要实现的界面元素**：
- `.note` / `.screentag` / `.frame` 属于"稿纸外框"，**不上生产页面**。
- 尺子把它们报成缺块（`screentag` `frame` `go` 3 个），**这 3 个应当允许长期缺失**，不算未复刻。

---

## 5. 尺子读数（`scripts/mockup_diff.py`，已跑）

### 5.1 基线复现 + 一个**尺子 bug**

```
22-person-page-v3-io   vs reader   缺块 28   共有 51 / 值不一致 60
23-question-page-v2-io vs reader   缺块 28   共有 64 / 值不一致 72
```

**但 60 / 72 里有 35 / 49 条是假差异。** 原因：`mockup_diff.py` L127 归一化只认 `--ws-` `--ml-` `--rd-` `--ad-`：

```python
text = re.sub(r"--(?:ws|ml|rd|ad)-", "--", text)   # --ws-rule → --rule
```

而 `reader.css` 的隔离前缀是 **`--r-`**（`--r-bg` / `--r-ink` / …，实测 `var(--r-…)` **155 处**，`var(--rd-…)` **0 处**）。于是每一条 `var(--muted)` vs `var(--r-muted)` 都被判成"颜色不一样"。

> **修法（一行，建议由 lead 统一改，我只报不改）**：把 `rd` 换成 `r`，即
> `re.sub(r"--(?:ws|ml|r|ad)-", "--", text)`。只影响含 `--r-` 的值，对 workspace/mainlib/admin 三屏零影响（它们的 `--ws-/--ml-/--ad-` 已在列表里）。
> 不能用 `--[a-z]{2,4}-`，会把 `--rule-soft` 也压掉（脚本注释里已记这个坑）。

**扣掉前缀噪声后的真实值差：人页 25 条、问题页 23 条。**

### 5.2 真实值差（两屏合并去重，按根因归组）

两屏共有 18 条**完全相同**的差异，根因只有一个：**`reader.css` 的 `.kv / .k / .kind / .v` 是按抽屉（340 宽）那套值写的，人页/问题页需要另一套**。

| # | class | prop | 稿子（页） | 实现 | 根因 / 判读 |
|---|---|---|---|---|---|
1 | `.kv` | `grid-template-columns` | `44px 1fr` | `34px 1fr` | 页用 44，抽屉用 34 → **两套**
2 | `.kv` | `font-size` | `13px` | `11.5px` | 页 13，抽屉 11.5
3 | `.kv` | `gap` | `7px 16px` | `6px 10px` | 同上
4 | `.k` | `font-size` | `10px` | `9.5px` | 同上
5 | `.v` | `line-height` | `1.5` | `1.6` | 同上（抽屉 1.6）
6 | `.kind` | `width` | `46px` | `auto` | 页 46，抽屉 34
7 | `.kind` | `padding` | `1px 0` | `1px 5px` | 页 `1px 0`+固定宽；抽屉也是 `1px 0` → **实现两屏都错**
8 | `.inst` | `font-size` | `9.5px` | `8.5px` | 页 9.5，抽屉 8.5
9 | `.inst` | `padding` | `0 4px` | `0 3px` | 页 4，抽屉 3
10 | `.pname` | `font-size` | `26px` | `25px` | **真·字号错**（差 1px）
11 | `.pname` | `line-height` | `1.25` | `1.35` | **真·行高错**
12 | `.note` | `line-height` | `1.9` | `1.7` | `.note` 本不该上页面（§4.6），若留则改 1.9
13 | `.note` | `color` | `var(--ink)` | `var(--r-faint)` | 同上
14 | `.netcol` | `border-left` | `1px solid rule` | `0` | **「关系」两栏的分隔竖线整个没了** —— 真错
15 | `.netcol` | `padding-left` / `-right` | `44px` / `44px` | `0` / `0` | 同上，两栏贴死
16 | `.nrow` | `grid-template-columns` | `1fr 118px 78px` | `1fr 90px 1fr` | 三列变两列+弹性 → **列宽全错**
17 | `.pthead` | `grid-template-columns` | 人 `16px 46px 1fr 92px 76px auto` / 问 `16px 1fr 110px 92px 76px auto` | `100px 1fr 96px` | **少三列**（勾选框/类型/导出全没有）
18 | `.ptrow` | `border-bottom` | `none`（最后一行） | `1px solid rule-soft` | 最后一行多一条线
19 | `.btn` | `color` | `var(--ink)` | `var(--r-faint)` | **次要按钮文字被画灰** —— 真错
20 | `.btn` | `background` | `#fff` | `var(--r-bg)` | `--bg` 是 `#FAF9F6`，比 `#fff` 灰 → **真错（色差）**
21 | `.more` | `color` | `var(--ink)` | `var(--r-muted)` | **真错**
22 | `.l1` | `font-size` | `14px` | `13.5px` | 人页空态（红）字号
23 | `.l1` | `color` | `var(--no)` | `var(--r-ink-2)` | **空态被画灰**（§4.1）
24 | `.l2` | `color` | `rgba(142,59,44,.82)` | `var(--r-faint)` | **空态被画灰**
25 | `.arow` | `grid-template-columns` | `1fr 120px 120px 90px` | `1fr 120px` | 问题页答主行**少两列**（赞/状态）

**判读口径（回答 lead 第 2 问）**：
- **第 1~9 条不是"错"，是"同名 class 在稿子里本来就有两个值"** —— 抽屉一套、页一套。尺子按 class 名归组，看不见 `.page .kv` 与 `.dr-body .kv` 的区别。正确的修法是**在 `reader.css` 里分作用域**（`.page .kv{…44px…}` / `.dr-body .kv{…34px…}`），**不是**二选一。
- **第 10~25 条是真错**：字号 1px（pname）、行高、竖线丢失、列宽错、次要按钮色、空态被画灰。
- **`--sel` 缺 token**：三份稿都声明未使用，**不算差异**。

### 5.3 28 个缺块，按块归（两屏完全相同的 28 个）

| 组 | 数量 | class |
|---|---|---|
**时间页签柱图** | **11** | `viz` `vizhead` `vizcap` `legend` `lz` `ll` `plot` `bcol` `bar` `axis` `zone` |
**XIO 导入导出浮层** | **14** | `xio` `xio-b` `xio-btn` `xio-dlg` `xio-ent` `xio-foot` `xio-hint` `xio-kv` `xio-line` `xio-mask` `xio-menu` `xio-pin` `xio-pre` `xio-sub` |
**稿纸外框（不应实现）** | **3** | `screentag` `frame` `go` |
合计 | **28** | |

> **回答 lead 第 1 问**：28 = **11（时间柱图）+ 14（XIO）+ 3（稿纸外框，不该做）**。真正要补的是 **25** 个。

### 5.4 `alist` / `viz` / `bcol` / `axis` 四个 class 的判定（回答 lead 第 3 问）

| class | 稿子里有没有 CSS | 属于哪块 | 结论 |
|---|---|---|---|
`viz` | 有（`.viz{padding:22px 30px 32px}`） | 时间柱图 | **是**，缺 → 要补 |
`bcol` | 有（`flex;align-items:flex-end;justify-content:center`） | 时间柱图 96 列 | **是**，缺 → 要补 |
`axis` | 有（`grid repeat(8,1fr)`，mono 9px） | 时间柱图年份轴 | **是**，缺 → 要补 |
`alist` | **没有（0 条规则，标记里是纯容器）** | 问题页答主列表的包裹层 | **不是**。"计数为 0"是**正确的**，不要去补 |

所以：
- `viz / bcol / axis`（+ `plot / bar / legend / lz / ll / zone / vizhead / vizcap` 共 11）→ **正好对应"时间页签与柱图"**，确认。
- `alist` → **不对应"关注他的人"**。"关注他的人"是 `.net / .netcol / .neth / .netsum / .nrow / .person / .nfans / .nst` 这 8 个，它们在 `reader.css` 里**已有且值基本对**（只有 `netcol`/`nrow` 错，见 §5.2 第 14~16 行）→ **"关注他的人"缺的是 DOM，不是 CSS。**

---

## 6. 与口述纪律 / 稿子冲突的地方 —— **需用户拍板**

### C1（最关键）抽屉的出口：「变成完整页」还是「什么都没有」

- 用户口述纪律 #3：「**抽屉唯一出口是「变成完整页」**」。
- 稿子 `12` L395 原话：「**守 D-04。内容是末端，没有完整页，所以底栏没有「加宽」，也没有「打开完整页」**」；L187 标题：「**正常宽度 340 · 正文用滚动读全文 · 不加宽**」。
- 稿子实际底栏只有 `移出这个区`，头部只有 `✕`。全稿 **`变成完整页` / `打开完整页` 出现 0 次**（`加宽` 出现 4 次，全在批注里，说明"取消了"）。

→ **两者直接相反。默认按稿子（无完整页出口），因为用户说"稿子是唯一标准"。若用户要"变成完整页"，等于推翻 v3 稿，请明确。**

### C2 抽屉「只读」vs 底栏 `移出这个区`

- 用户口述纪律 #1：「抽屉只读——不许有写按钮」。
- 稿子底栏有 `移出这个区`（`.btn.warn`，危险色 `--no`）→ **是写操作**。
- 稿子的"只读"指的是**正文里的作者/问题不可点**（L346 括号里那个 D-04），不是"整个抽屉没有任何动作"。

→ **需确认：`移出这个区` 留还是删？** 默认留（稿子画了），但标注为唯一写入口。

### C3 人页/问题页的「全部投影进来」也是写操作

- 纪律说"抽屉只读"，页上的 `.btn.dark` 全页唯一黑底主按钮就是它。→ **页可以有写按钮，抽屉不行**？还是两者都不行？需一句确认。

### C4 `.net .person` 点击落到哪

- 稿子 L580 原话：「两栏 · 人名可点，**点开的是抽屉，不换页**」。
- 但本次三屏里没有"人的抽屉"（那是 `10`/`13` 稿）。→ **点开人抽屉（需借用 13 稿）还是跳人页（22）？** 需确认，不能留死链。

### C5 问题页答主名 `.aname` 点击落点

- 稿子未写。按 `.person` 同构，最可能是人抽屉或人页。需与人页保持一致。

---

## 7. 验收清单（口径：三拍截图 + 逐按键）

> 顺序按用户的方法：**先读懂稿 → 再看实现 → 逐按键对照 → 截图实操（点 / 取消 / 再点）**。

### 7.1 尺子
- [ ] `mockup_diff.py 22-…` → **exit 0**（或剩余项已逐条书面豁免，尤其 `screentag/frame/go` 3 个）
- [ ] `mockup_diff.py 23-…` → **exit 0**（同上）
- [ ] 交付时贴两次 exit 0 的完整输出

### 7.2 设计（逐值）
- [ ] 抽屉宽 **340**、无圆角、无 `@media`、无过渡
- [ ] 13 个字号值逐一对齐（含 8.5/9.5/10.5/11.5/12.5/13.5 六个半档）
- [ ] `letter-spacing` 10 档齐（`.02/.04/.06/.08/.1/.12/.14/.16em` + 两个负值）
- [ ] 抽屉正文一行 ≈ **23 汉字**
- [ ] 柱图：`repeat(96,1fr)`、高 **150px**、柱宽 **5px**、区里深 `--ink` / 库里浅 `#C0B8A8`、年份轴 `repeat(8,1fr)` mono 9px
- [ ] 空态「事件」是**红的**（14px `--no` + `rgba(142,59,44,.82)` + `code` 底 `rgba(142,59,44,.07)`）
- [ ] `.pthead` 6 列、`.arow` 4 列、`.nrow` 3 列
- [ ] 所有数字 `tabular-nums`，右对齐，"万"与千分位保留

### 7.3 功能（每个按键 · 点/取消/再点 三拍）
- [ ] 抽屉 `✕`：开→关→再开；关后列表滚动位置不变
- [ ] 抽屉 `移出这个区`（若留）：点 → 二次确认？取消 → 回到原样
- [ ] 人页 `.back` → 回区；`.tab` ×4 逐个点、再点回第一个；`.ptrow` ×5 开抽屉
- [ ] 人页 `.proj` `全部投影进来`：点 / 取消 / 再点
- [ ] 人页 `.net .person` ×N：点开（抽屉？页？）
- [ ] 问题页 `.tab` ×3、`.ptrow` ×8、`.aname` ×8、`.amore`（**验它点不动**）
- [ ] XIO：`导出 ▾` 打开菜单 → Esc 关闭（页面不动）→ 再开；`导入名单` 弹窗 → Esc → 再开
- [ ] Esc 分层：弹窗 > 菜单 > 页面

### 7.4 架构
- [ ] 抽屉与列表是**并排**，不是覆盖；无遮罩、无 `position:fixed`
- [ ] 开/关抽屉对 history 的影响（按 §1.3 决定）
- [ ] 深链直开抽屉的表现（按 §1.3 决定）
- [ ] 人页/问题页宽 **1180**，抽屉稿 `.frame` **1320**（不串）
- [ ] 页签切换不换路由、`.tabs` 底线不跳

### 7.5 细节（不许灰）
- [ ] `body_html` 仍只报字符数（**保留**），正文全文另有来源（§4.3，**阻塞项**）
- [ ] 抽屉里的作者/问题**不可点**，列表里的作者**可点**
- [ ] 「还有 79 位」不可点
- [ ] 三个 XIO 层级 z-index 900/901/902
- [ ] 任何需要的数据不得写死假值；取不到就把命令与失败原因写进 `reason`，**不许静默灰**

---

## 8. 下一步（等确认后）

1. 拍板 §6 的 C1–C5（尤其 **C1** 和 §4.3 `body_html` 正文来源）。
2. 按 §5.2 的**根因**改 `reader.css`：先做"抽屉一套 / 页一套"的作用域拆分（解决 1~9），再修 10~25。
3. 补 25 个真缺块（11 柱图 + 14 XIO），跳过错块 3 个。
4. 补 DOM：人页「关系」两栏 + 「全部投影进来」bar、问题页「回答者」列表 + `还有 N 位`。
5. 跑 `mockup_diff.py` 至 exit 0，贴输出。
6. 三拍截图，逐按键回填 §7。

---

# 第二步 · 交付记录（2026-11-16 晚）

## 9. 尺子读数（`scripts/mockup_report.py`）

```
人的完整页       22-person-page-v3-io     缺块 0   共有 77   值差 0   OK
问题的完整页     23-question-page-v2-io   缺块 0   共有 90   值差 0   OK
内容抽屉         12-screen-content-drawer-v3  缺块 1   共有 39   值差 11  差
```

**人页 / 问题页都是 0 / 0。**

### 9.1 抽屉剩下的 1 + 11 条 —— 全部是**那张稿里工作区的公共类**，不是抽屉自己的

抽屉稿 `12` 是**合成图**：`<aside class="drawer">` 右侧叠在**整个工作区**（`topbar / phead / toolbar / views / rail / tbl / rfoot`）上。所以它的 `<style>` 里同时有工作区的类。逐条对过稿子的行号：

| 差项 | 稿子值 | 出处（抽屉稿） | 归属 |
|---|---|---|---|
| `thead`（缺块） | `.thead{display:grid;grid-template-columns:16px 34px 1fr 82px 96px;…}` | L88-91 | **工作区表头**，实现里在 `workspace.css` |
| `.btn` `border`/`padding` | `1px solid var(--ink)` / `5px 13px` | L59-60 | **工作区工具栏按钮**（页面的 `.btn` 是 `rule` + `6px 14px`，照 `22` L49，是对的） |
| `.frame` `max-width` | `1320px` | L21 | **工作区外框**（人/问题页是 `1180`，照 `22` L12，是对的） |
| `.more` | `10.5px`/`--faint`/`3px 15px 2px` | L83 | **左栏 facet 的"更多"**（`.btn.more` 是 13px/32px，照 `22` L54，是对的） |
| `.mt` `font-size` | `9.5px` | L101 | **工作区列表行时间**（页面表格是 `10.5px`，照 `22` L92，是对的） |
| `.on` `background` | `#EDE8DC` / `var(--bg)` | L75 `.facet.on`、L57 `.view.on` | **工作区左栏/视图开关** |
| `.phead` `padding`/`gap` | `18px 22px 16px` / `11px` | L? | **工作区块头**（人页 `.phead` 是 `24px 30px 0`/`12px`，照 `22` L39，是对的） |
| `.ttl` `font-size` | `12.5px` | L97 | **工作区列表标题**（页面是 `13.5px`，照 `22` L90，是对的） |

**结论：这 12 项一条都不能在 `reader.css` 里"改对"** —— 改对就等于把另一个屏（区，已经 0/0）的值搬进 reader，反而把区屏弄坏。它们该由 `workspace.css` 那一侧对齐（区屏已经是 0/0，说明那边本来就对），**尺子对"值"还没有做跨文件/跨屏归属**（缺块已经做了，值还没有）。

真属于抽屉、且已经按稿子对齐的：`.drawer`(340/发丝线/无圆角无阴影无动画)、`.dr-h`、`.dr-id`、`.dr-h .x`、`.dr-h .kind`(**34px / padding 1px 0**，稿子 L106)、`.dr-scroll`(9px 滚动条/槽/滑块/`min-height:44px`/`gutter:stable`/`overscroll:contain`)、`.dr-body`、`.sec`/`.sec.last`、`.cw-title`、`.cw-auth`、`.cw-auth .inst`(8.5/0 3px)、`.romark`、`.kv`(34px 1fr/6px 10px/11.5)、`.kv .k`(9.5)、`.kv .v`(1.6)、`.sub`、`.prose`(13/1.75/ls .01)、`.dr-foot`(11px 16px 13px)、`.dr-foot .btn.warn`。

## 10. 这一轮改了什么

**CSS（`reader.css`，只动本屏）**

- 补 11 个柱图块：`viz vizhead vizcap legend lz ll plot bcol bar axis zone`（`repeat(96,1fr)` / 150px / 柱宽 5px / `repeat(8,1fr)` 年份轴）。
- 补 14 个 XIO 块：`xio xio-b xio-btn xio-dlg xio-ent xio-foot xio-hint xio-kv xio-line xio-mask xio-menu xio-pin xio-pre xio-sub`（+`.go`），硬编码 hex 照抄稿子。
- 补 `.frame{max-width:1180px}`（**不是** 1320）。
- 修 6 处真错：`.pname` 26/1.25（删掉 `.qhead .pname` 的 25/1.35 覆盖）、`.netcol` 竖线+两侧 44px（删掉自造的 `.net.rel` 单栏变体）、`.nrow` 三列 `1fr 118px 78px`、`.pthead/.ptrow` 六列、`.arow` 四列、`.ptable .ptrow:last-child` 去线。
- **发现并修掉一个真 bug**：`.reader-page .person-page .ptrow` 这种后代写法**永远匹配不到**（`.person-page` 和 `.reader-page` 是同一个元素），六列栅格因此从没生效、整行竖着叠。改成 `.reader-page.person-page`。
- 删掉 `box-shadow` / `@keyframes` / `prefers-reduced-motion` / `.facts` / `.qtable` / `.evlist` 的越界变体；抽屉 `.note` 改名 `.dr-note`（稿子的 `.note` 是页脚批注，同名会被尺子误判）。

**JS（`reader.js`）**

- 人页：`.pacts`（只看他 / 导出 ▾）、`.kv` 三行、`.pos`、**4 个页签**（他说了什么 / 关系 / 事件 / 时间）、6 列表格（勾选/类型/标题/时间/赞/导出）、`.proj` 投影条、关系两栏、事件（有数据显示/没有显示红板）、柱图。
- 问题页：`.pmeta`（章 + 问题号 + 导出/⋯）、**3 个页签**（回答 / 回答者 / 时间）、`.ahead` 两行、`.arow` 四列、`.amore`「还有 N 位」、柱图。
- 抽屉：头只留 类型 + 编号 + ✕（删掉自造的 `.facts`）；标题改用**所属问题的标题**（稿子 `12` L341）；正文用 `body_text` 分段；`body_html` 只报字符数；底栏只留 **`移出这个区`（两次确认）**。
- 新增 XIO 控件（一处定义、四处挂载：人页表头 / 投影条 / 问题页头 / 问题表头），Esc 只关浮层（capture 阶段拦，不惊动页面）。
- 深链直开抽屉时关不掉的老问题：`history.length <= 2` 就直接落到 `#/workspace/main`（实测 `back()` 会退到浏览器空白页，而且退过去之后本页 JS 已经没了，补不回来）。

**API（`views.py` 三个函数 + 一个 `PAGE_DISABLED` 键）**

- `content`：新增 `author{name,handle}`（`.cw-auth` 要的是名字不是 id）、`context{title}`（回答的标题取所属问题）、末梢 `full_page=None`、只读原因按"有没有完整页"分两种说法。
- `person`：`tabs` 改成稿子的四个；新增 `articles`、`viz`（96 格按月）、`library_total`、`relations_reason`、`workspace`/`proj_reason`。
- `question`：`tabs` 三个；新增 `answerers`（人名/粉丝/赞）、`answerers_shown`、`top3_share`（前 3 条占总赞）、`viz`、`library_total`。
- `_month_buckets` / `_start_year` 两个纯函数复用工作区那套 `_month_of`（时区口径只此一处）。

## 11. D-04 三条 · 实测证据（Playwright，1440×1000，`http://127.0.0.1:8131`）

| 检查 | 结果 |
|---|---|
末梢抽屉**没有**「变成完整页」 | 抽屉正文全文匹配 `变成完整页` = **0 次**；`加宽` = **0 次** |
末梢抽屉底栏 | 只有一颗 `移出这个区`（`.btn.warn`），没有第二颗 |
抽屉不改内容 | 正文、元数据全部只读；唯一动作是"移出关系"，两次确认 |
容器有完整页 | 人页 `#/person/<id>`、问题页 `#/question/<id>` 本身就是；`.ptrow` 点开的是**抽屉**，`.aname` / `.person` 点开的是**人页** |
三拍 · ✕ | 点 ✕ → 抽屉消失（`!document.getElementById('drawer')` = true）→ 再开 → 在 |
三拍 · 移出 | 第一拍文案变 `再点一次确认：从区里移出 1 条`，说明变 `再点一次才真的移（服务端还要 confirm）`；**第二拍故意没按**（共用 demo 库，不能为了截图删别人的成员行；服务端 `confirm` 闸已单独验过） |
Esc | 关抽屉；XIO 浮层开着时只关浮层 |
柱图 | `.bcol` = **96**，年份轴 = `2019…2026` |
表格列 | 人页 `.pthead` 直接子元素 = **6** |
页面 JS 错误 | **无** |

截图：`docs/superpowers/reviews/shots/reader-01…11-*.png`

## 12. 仍然诚实留白的四处（都不是"灰"，都有原文原因）

1. **「他在你这个区里：N 条」** —— 要区的成员表；当前 `person()` 拿不到，所以**这一行不画**（不写 0，0 和"不知道"不是一回事）。
2. **「关注他的人」** —— `mm-graph --hops 1` 只给一跳邻居、层里**不带方向**，入边/出边分不开。两栏里右栏是出边（真实 23 人），左栏空着并写明缺哪条命令（`PAGE_DISABLED["followers"]`）。
3. **「还有 N 位」** —— 逻辑已实现（`author_count - 已画行数`）；这一题的答主只有 1 位，所以**不出现**（`rest = 0`）。
4. **「全部投影进来」/「移出这个区」的落点** —— 需要 `?ws=<ws_id>`。没有就把按钮置灰并**把原因写在按钮旁边**（"URL 里没有 `?ws=`"）。现在还没有任何一处入口会拼这个参数（要从区屏带过来），这是下一件要接的事。
