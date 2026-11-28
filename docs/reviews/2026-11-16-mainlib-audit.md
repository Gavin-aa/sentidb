# 总库那一屏 · 「100% 复刻」审计清单（第一步交付）

> **唯一标准**：`docs/superpowers/design/mockups/20-mainlib-v7-io.html`（111,019 B / 2,579 行）
> **本文件不含任何代码改动**。本轮只回答一个问题：要把这一屏做到与稿子 100% 复刻，从**架构 / 设计 / 功能 / 细节**四个方面，我要看哪些东西、验哪些东西。
> 稿子不是静态图：它自己带一套完整可交互逻辑（`MONTHS`/`hitCount`/`runAct`/`XIO`）。所以「复刻」= **DOM 结构 + CSS 值 + 交互状态机**三件事同时对齐，缺一个都算不一致。

---

## 0 · 稿子的硬事实（先数出来，作为后面每条判据的基线）

| 项 | 稿子实测 | 这一屏的意义 |
|---|---|---|
| `<style>` 规则数 | **249 条**（主样式表，不含 `.xio*` 那 40 条） | CSS 自检的分母 |
| `@media` | **0 条** | 稿子**完全不响应式**；唯一约束是 `.shell{max-width:1320px}`。我不许自己加断点 |
| `border-radius` | **2 处，都是 `50%`**（`input[type=range].semr` 的拇指，webkit/moz 各一条） | **稿子全屏无圆角**。任何卡片/按钮出现圆角 = 不一致 |
| 字号种类 | **12 种**：8 / 9 / 9.5 / 10 / 10.5 / 11 / 11.5 / 12 / 12.5 / 13 / 13.5 / 15 | 「哪怕字号」这句就是这 12 个数 |
| 字距种类 | **10 种**：.01 .02 .04 .06 .08 .1 .12 .14 .16 em / -.005em | 大写标签全是 .14em，正文 .01em |
| 行高种类 | **12 种**：1 / 1.2 / 1.25 / 1.4 / 1.5 / 1.6 / 1.65 / 1.7 / 1.75 / 1.85 / 1.9 / 2 | 小字标签用 `1`（靠 absolute 定位），正文 1.6 |
| 色值 | CSS 里 **33 个 hex + 11 个 rgba**；SVG 里另有 `#F1ECE2 #EDE7DA #B8B0A0` → 合计 **≈36 个** | 见 B1 台账 |
| `data-act` | **39 个属性 / 31 个不同值** | 见 C1 意图表 |
| `data-tip` | 2 处（度数柱、工作区柱） | 悬停浮层 |
| `data-tipzone` | 4 处（line / band / lorenz / degree） | 图表读数靠鼠标 x 比例算，不是 DOM 分片 |
| `data-xio` | 9 个属性 / 7 个值（open imp pick close go copy import） | 导出 ▾ / 导入名单 |
| 纵向滚动容器 | **4 个**（`.qpanel` 88vh、`.rail` calc(100vh−qh)、`.plist` 132px、`.dr-scroll` flex 约束） | 高度上限见 B5 |
| 横向滚动容器 | **1 个**（`.cmdpre` overflow-x） | 合计 5 个 |
| JS 状态对象 | `Q`（查询定义）+ `S`（视图/分页）+ `flashUntil` | 状态该存哪、存什么 |
| 外部依赖 | **0**（无字体文件、无图标库、无框架；色/字全是系统栈） | 不许引第三方 |

---

## 1 · 架构（A）—— 我要看/验的 15 件事

| # | 要看 / 要验 | 稿子的答案（判据） |
|---|---|---|
| A1 | **一趟首屏到底几个请求** | 稿子 0 个。真实现要自己定：我倾向 `GET /api/mainlib` **一次给全**（构成条 + 时间序列 + 洛伦兹曲线 + 度数直方图 + 工作区 + 完好度 + 页头元数据），因为四块图 + 构成条是**同一屏、同一时刻**的读数；拆成 6 个请求会出现「图 A 已经是新提交、图 B 还是旧提交」的撕裂 |
| A2 | **数据从哪来**：每个数字后面是哪条 `mm-*` 命令 | 见 §6 映射表。逐个字段标「命令 → 字段 → 用它画哪个像素」 |
| A3 | **状态存哪**：查询条件是 URL、sessionStorage 还是内存 | 稿子：**纯内存**（`Q`/`S` 两个对象，刷新即回仪表盘）。见 §5 待拍板 #2 |
| A4 | **刷新 / 后退 / 深链怎么恢复** | 稿子：**没有 URL 状态**，`location` 从不被写。`后退` = 离开页面。要 100% 一致就得接受「刷新回仪表盘」；若要深链，那是**超出稿子**的功能，得你点头（§5 #2） |
| A5 | **`✕ 回仪表盘` 清条件后回到什么** | `clearAll()`：`classes` 复位五类、`rows=[]`、`orGrp=null`、`compute='none'`、`groupBy='author'`、`measure='count'`、`open=false`、`picker=null`、`queried=false`、`random=false`、`limit=50`、`hideTip()`、**`scrollTo(0,0)`**。注意它**同时**收起面板并回到仪表盘形态——这是三件事一个动作 |
| A6 | **加载态** | 稿子**没有 loading 骨架**（假数据同步算）。真实现必有等待（区屏冷启动 6~15s 已经踩过）。要验的是：**必须与稿子同形的占位**（不新造 spinner 样式），且不能出现布局跳动（§7 第 5 项要量） |
| A7 | **错误态** | 稿子没有。真实现要定：一条 `mm-*` 失败时，是整屏失败还是那一块降级为「—」。★ 我倾向「块级降级」，因为「唯一允许灰」的规则要求失败必须写 `reason` |
| A8 | **只读边界** | 抽屉 `romark` 明写「作者不可点（D-04：抽屉只读）」；底部 `加入我的区` 按钮**没有绑事件**（死按钮）。要验：实现里不许给它接写操作，也不许把它做成 disabled 灰——稿子它是**正常深色主按钮** |
| A9 | **view 切换是怎么实现的** | `#shape`（仪表盘）与 `#results`（结果）用 `hidden` 互斥；`#rail` 只在结果态出现。**不是路由** |
| A10 | **`--qh` 是算出来的** | `syncQH()` 把 `--qh` 设成 `qpanel.offsetHeight + 'px'`，`render()` 后同步一次 + `requestAnimationFrame` 再同步一次 + `resize` 监听。这是 `rhead`/`rail` 的 sticky 基准线，**必须逐字照搬**，否则吸顶错位 |
| A11 | **查询条 sticky 与结果头 sticky 的层叠** | `.qpanel` z30 sticky top 0；`.rhead` z5 sticky top `var(--qh)`；`.rail` sticky top `var(--qh)`。三者共用一条 `--qh` |
| A12 | **「有结果」的判定** | `hasResult() = compute!=='none' 或 hitCount()<TOTAL`。**空条件不算结果**；勾一个类也算结果（`hitCount` 会降）。提交按钮 `#runq` 无条件落到结果态 |
| A13 | **总数从哪来** | 稿子写死 `TOTAL=486213`，但页头另一处写 `486,209`（band-cap「全部 486,209 条」）与 `486,213`。★ 这是稿子的**内部不一致**，实现只能取一个真值，我按 `mm-info` 的 total 统一，并在对照表里标「稿子自相矛盾」 |
| A14 | **`api/mainlib` 的契约** | 现在返回什么字段（`vector_rows`/`head`/`observed_at`/`live` 这些上版「给了没画」的），要逐字段列出「谁消费」；**没有消费者的字段删掉**，缺的字段补上（`/api/mainlib` 属我可改范围） |
| A15 | **冷启动期间的四块图** | 时间/洛伦兹/度数/工作区都是 SVG，首帧尺寸依赖容器宽度（`preserveAspectRatio="none"`）。要验：容器宽度为 0 时不应闪一帧错形；等待用「读数中消失 + 真出内容」双条件 |

---

## 2 · 设计（B）—— 我要对到「值」一级的 5 组

### B1 色值台账（36 个，逐一对；**公共变量不许改**，所以映射到现有 token 或新增 `--ml-*`）
| 语义 | 值 | 用在哪 |
|---|---|---|
| 底 / 墨 | `#FAF9F6` / `#191816` | body 背景 / 正文 |
| 墨二 / 弱 / 最弱 | `#3B3833` / `#6E6A62` / `#9A948A` | 次级正文 / 说明 / 极小字 |
| 发丝线 / 软线 / 面板 / 线二 | `#E4DFD5` / `#EFEBE3` / `#F5F2EA` / `#E8E2D6` | 所有 1px 边框、图表基线、qpanel 底 |
| 白 / 近白 | `#FFF`(22 次) / `#FCFBF8`(13 次) | 卡片、rail 底、rhead 底、输入框底 |
| 分隔符 | `#CFC8BA`（6 处） | 所有 `·` 和 `.sep` |
| 中性柱 | `#C0B8A8` / `#CBC3B4` / `#B8B0A0` | facet 条、工作区柱、零值柱、度数柱 |
| 语义 | `#2C5D4F` 是 / `#8E3B2C` 否 | 校验通过 / 错误 / 观测竖线 / 洛伦兹标记 |
| 五类色 | `#2C5D4F` 回答 / `#6B5A2E` 文章 / `#4A4A6B` 想法 / `#7A5230` 问题 / `#3F5560` 评论 | 构成条 + 行内类型字 + 抽屉 kind；**同色 28% 透明度**做 kind 边框 |
| 选中 | `#EDE8DC`（facet.on） / `#F3F0E8`（--sel，定义未用） | 左栏选中行 |
| 图底 | `#EDE7DA`（面积填充） / `#F1ECE2`（中间网格） | 时间折线面积、洛伦兹面积 |
| 反馈 | `#E3EFE8` + `#C4D8CB`（rhead.flash 内阴影） | 提交后 500ms |
| 其他零散 | `#F7F4EC` 禁用底 / `#F0EBE1` 滚动槽边 / `#DED7C7`+`#E2DCCD` 或组 / `#DCD5C6` 滑块轨道 / `#CBC3B2` 滚动条 / `#000` btn.dark:hover | 逐处核 |
| 半透明 | `rgba(250,249,246,.45)` 段间线；`rgba(25,24,22,.06/.07/.09/.12/.16/.18/.28)` 七级阴影 | 构成条分段线 + tip/popbox/drawer/ovl/xio 阴影 |

### B2 字号台账（12 个，逐个核「谁用哪个」）
`8`(.demohint) · `9`(.rail-h .tlyl .xlabs .band-tag .obsmark .kind .romark .msub .blkh span? 否 → 9.5) · `9.5`(.qlab .mini .cnd-note .cnd-sub .ogroup-h .cseg i .blkh span .cap .r .msub? 否 .xio-sub .kv .k .sub) · `10`(.blkh b .facet .fh i .pi i .dr-id .rmore .cnt .band-cap .r .facet-h? ) · `10.5`(.qsum .adminlink .switch button .mi .l .mnote .hdr? .frames-foot .muted .rhead .row .t2 .chip b .tip) · `11`(.cnd-warn .cseg b .band-cap .xio-btn .btn.sm .dtin .xio-hint?9) · `11.5`(.opt .addcond .cnd .sel .chip .numin .psearch .pi .count .cw-meta .kv .dr-foot .btn .xio-b .hdr-meta .mi? ) · `12`(.topbar .btn .kv? 否11.5 .frames-foot .linkbtn .xio-menu button) · `12.5`(.cw-auth .note) · `13`(.row .t1 .prose .ovl-t .xio-dlg h4 .dr-h .x) · `13.5`(body) · `15`(.cw-title .mi b)
→ **验法**：实现里每个选择器 `font-size` 必须与稿子同名选择器**逐字符相等**；出现 14px/16px 之类串档值即不一致。

### B3 间距与栅格（要量的比例）
- `.shell` `max-width:1320px` + 1px 外框；`.topbar` 高 **42px**、左右 **22px**；`.qpanel` 左右 **22px**、上 **11px**
- `.frames` 左右 **24px**（注意比 topbar/rhead 的 22px **多 2px**，这是稿子的错位，必须照搬）
- `.two` = `grid 1fr 1fr`；`.cell` 左右各 **22px**，首列去左、末列去右 + 左发丝线 → **中线对齐 `.rhead` 的 22px**
- `.mgrid` `.mi{width:20%}` → **一行 5 格**；`.mi` 右上左下 padding `7px 8px 6px 0`
- `.ws` 高 **136px**、84 根柱、`gap:1px`、柱宽 flex 均分
- `.plot` 高 **150px**，`.py` 固定 **34px**，`.px` 左缩进 **42px**
- 时间轴：`.tlyl` 固定 **58px**，`.tlsep` 左缩进 **68px**，`.band-cap` 左缩进 **68px**
- `.rail` 固定 **196px**；`.dr` 固定 **380px**；`.ovl-p` **440px**；`.xio-menu` min **252px**；`.xio-dlg` **404px**
- 输入宽：`.cnd .sel.fl` **158px** 三件套写死；`.numin` **66px**；`.numin.w` min240/max560/flex1；`.semr` **220px**；`.chip` 内距 `1px 4px 1px 8px`
- 行高节奏：`.blk` `20px 0 22px`、`.blkh` 下 **12px**、`.hdr` `11px 0 10px`、`.row` `9px 22px`、`.rmore` `14px 22px 26px`

### B4 线、圆角、阴影、发丝
- **全部 1px**；SVG 里靠 `class="nss"` + `vector-effect:non-scaling-stroke` 保 1px 不被缩放拉粗 —— **这条最容易漏**（`preserveAspectRatio="none"` 会把 1px 拉成 3px）
- dasharray：观测线 `3 3`；洛伦兹对角线 `3 3`
- stroke-width：1（网格/基线）、1.3（主折线/洛伦兹曲线）、1.4（观测竖线）
- 圆角：**0**（只有 slider 拇指 `50%`）
- 阴影：7 个，全在浮层类上（见 B1 末行）；正文区**无任何阴影**

### B5 三态 + 滚动容器（5 个，高度上限逐个核）
| 容器 | 上限 | 溢出 | 备注 |
|---|---|---|---|
| `.qpanel` | **max-height:88vh** | overflow-y:auto | sticky top 0 / z30；高过 88vh 才滚 |
| `.rail` | **max-height:calc(100vh − var(--qh))** | overflow-y:auto + `scrollbar-width:thin` | sticky top var(--qh) |
| `.plist`（选人浮框） | **max-height:132px** | overflow-y:auto | |
| `.dr-scroll` | 无 vh 上限，靠 `flex:1 1 auto; min-height:0` | overflow-y:auto + `scrollbar-width:thin` + `scrollbar-color:#CBC3B2 #FCFBF8` + webkit 槽 9px | 唯一自定义滚动条 |
| `.cmdpre` | — | **overflow-x:auto**（只横） | `white-space:pre-wrap` |

三态清单（每个都要有、且**只有**这些）：
- hover：`.btn:hover`(底变 bg) `.btn.dark:hover`(#000) `.btn.lite:hover`(边变墨) `.opt:hover` `.addcond:hover` `.sel:hover` `.facet:hover`(#fff) `.cseg:hover`(brightness 1.15) `.row:hover`(#fff) `.mi:hover b`(墨) `.mi.act:hover`(下划线转墨+标签转墨) `.pi:hover`(面板底) `.cmd:hover` `.linkbtn:hover`(opacity .65) `.cnd .x:hover`(转 no) `.chip .x:hover` `.wsb:hover`(变墨) `.dr-h .x:hover` `.adminlink:hover` `.topbar .right a:hover` `.xio-btn:hover` `.xio-menu button:hover`
- 选中：`.opt.on` `.switch button.on` `.facet.on` `.okmark.on` `.kind.a~e` `.cnd.g` `.cseg` 无选中态
- 禁用：`.cnd select:disabled{color:faint;background:#F7F4EC;cursor:not-allowed}`（字段下拉按类可用性 disable，文案后缀「（回答没有这一列）」）+ `.xio-b[disabled]{opacity:.45}`
- **focus**：只有 `.numin:focus` `.dtin:focus` `.psearch:focus` `textarea:focus` 有可见变化；`.sel{outline:none}` 且**没有 focus 规则** → 键盘聚焦 select 时**视觉无提示**。★ 这是稿子唯一的 a11y 漏洞，见 §5 #6

---

## 3 · 功能（C）—— 每个可点东西的**意图**（不是"点了有反应"，是"点了改哪个状态、那个状态反映到哪些像素"）

### C1 · 31 个 `data-act` 意图表（分 3 个事件监听器归属）
| act | 归属 | 改什么状态 | 反映到哪些像素 |
|---|---|---|---|
| `cls` | click | `Q.classes`（按 CLASS_ORDER 重排；空=全部五类） | 构成条类计数、qaum 摘要、命中数、字段下拉可用性、可见类 |
| `addfield` | click | push `mkField('author_id')` | 条件行 + 命令 + 命中 |
| `addrel` | click | push `mkRel()`（start=首位作者, hops2, dir out, 未展开） | 同上 + 「还没展开，这一条暂时不限制」 |
| `addsem` | click | push `mkSem()`（thr .82，seed=「内卷」…） | 同上 + 滑块 + 「约 N 条」 |
| `oradd` | click | `Q.orGrp={rows:[mkField]}` | 或组外框 + 摘要里条件数 +1 |
| `orfield`/`orrel`/`orsem` | click | 往 `orGrp.rows` 推一行 | 组内行 + 命中（或逻辑乘） |
| `delrow` | click | 从 rows 或 orGrp.rows 删；组空则 `orGrp=null` | 行消失、或组整块消失 |
| `rowfield` | click+change | 换字段 → op/vals/a/b/v **全部重置**（date→`2020-01-01`/`2022-12-31`），关 picker | 整行控件换形 + 命令 + 命中 |
| `rowop` | click+change | `row.op` | 值区控件换形（between/before/after） |
| `rowv` | click+change | `row.v` | 命令 + 命中（**liveUpdate**：不重建面板，保焦点） |
| `rowfind` | click | 开/关 picker（`Q.picker`），开时 focus 搜索框 | 弹出 `.popbox`（159 作者 或 15 问题，各带「N 条」） |
| `picksearch` | input | 无状态，只按文本隐藏 `.pi` | 列表过滤（**不重建面板**） |
| `pickitem` | click | 往 `row.vals` 加值，关 picker | chip 出现 + 命中 |
| `delval` | click | 从 `row.vals` 删 | chip 消失 |
| `relstart` | click | start 轮转到下一个作者；expanded=false | chip 文字 + 「还没展开」 |
| `rowhops` | input | hops 1..3（clamp） | 展开人数公式 + 命中 |
| `rowdir` | change | out/in/both（both 系数 ×1.7） | 命中 |
| `expandrel` | click | busy 380ms → expanded，total 按 hops 档位（40~300 / 900~4100 / 8000~29000） | 「正在展开…」→「↳ 展开 N 人 · 其中 N 人在这里有内容」+ 重新展开 |
| `semfrom` | change | 选中即 `seed=seedApplied=选项`（**立即生效**） | 输入框文字 + 命令 + 命中 |
| `semseed` | input | **只改草稿**，不动查询 | 出现「· 未提交，回车或点「查」生效」提示；命中**不变** |
| `semthr` | input | thr 0..1 | 「≥ 0.82」+「约 N 条」+ 命中（live） |
| `rownum` | input | `row.a/row.b` | 命令 `>= / <=` + 命中（live） |
| `rowdate` | input | `row.a/row.b` | 命令 `--since/--until` + 命中（live） |
| `groupby` | change | `Q.groupBy` | 命令 `--group-by` + 摘要 |
| `measure` | change | `Q.measure` | 命令 `--measure` + 摘要 |
| `setcompute` | click | `Q.compute` none/group/cluster/month | 多出「分组/度量」下拉 或「簇 3–5…」或「按月分桶」；qfoot「→ 分成 G 组」；rhead 同 |
| `togglecmd` | click | `Q.showCmd` | 命令预览区块出现/消失；链接文字换「收起命令预览 ▴ / 看这条件等于什么命令 ▸」 |
| `copycmd` | click | `Q.copied` 1200ms | 「已复制」出现在复制按钮右侧 |
| `collapse` | click | `Q.open=false` | 面板整体收起，「查 ▾」按钮回来 |

**不在 `#qbuild` 里的 12 个可点面**（走外层 click 委托，顺序即优先级）：
`#switch button`（切 admin，控制 `#adminlink` 显隐 + `.switch .on`）→ `#adminlink`（开 `.ovl` 占位层）→ `#ovlx`/`#ovl`（关）→ **`[data-defect]`（5 个读数：先删掉所有 `defect_tag` 行，再插一条 `v=该值`，`classes` 复位五类，立刻落结果）** → `#qgo`（开合面板）→ `#runq`（提交：`seedApplied=seed`、`queried=true`、`limit=50`、`scrollTo(0,0)`、闪 500ms）→ `#back`/`#clear`（`clearAll`）→ `.cseg`（`classes=[该类型]` 单选）→ `.facet`（type 增删但**不许删到 0**；year 换 `created_at` 行；author 换 `author_id` 行）→ `#rand`（`clearAll` 后 `queried+random`，50 条无条件）→ `#more`（`limit+=50`，**不滚动**）→ `.row`（开抽屉）→ `#drx`（关抽屉）

### C2 · 四块仪表盘的可点性（"仪表上每个刻度都能按下去"是稿子的设计主张，要逐条兑现）
1. **构成条** 5 段：点一段 = 只看这一类（`classes=[k]`）→ 立刻进结果态。`.thin` 段（<1.2%）不写字，只留 `title`
2. **① 时间**：折线区 hover → 「2019-07 · 48,913 条」；条带区 hover → 「2026-11-08 · 486,209 条 · 唯一一次」。**不可点**
3. **② 谁在说（洛伦兹）**：hover → 「前 x% 的作者 → y% 的内容」（y 由 `p^0.2343` 现算）。**不可点**
4. **② 关注网（度数）**：每根柱 `data-tip` = 「度数 a–b · N 人」。**不可点**
5. **③ 工作区**：每根柱 `data-tip` = 「工作区名 · N 条」。**不可点**
6. **③ 完好度**：**5 个带下划线的数字可点**（多版本 1204 / 无向量 4201 / 悬空 831 / 墓碑 62 / 待批 12），点了 = 落一条 `defect_tag = x` 的状态条件；其余 4 个（恒空列 5 / 已批 89 / 拒 3 / 失败 1）**无下划线、不可点**
7. **左栏 28 个分面**（类型 5 + 年份 13 + 作者 10）：点 = 落对应条件；已选中再点 = 取消；类型栏**至少留一个**
8. **结果行 50 条**：点任一行开抽屉（**上版这里没绑事件，是明确的回归项**）

### C3 · 状态机（5 个「切换点」要验翻转正确）
- `qgo` 与面板开合：面板开时 `#qgo` **隐藏**（不重复一个「收起」），底部「收起面板 ▴」是唯一入口
- `#back` 显隐 = `queried || open`
- 仪表盘 ⇄ 结果：`queried` 一票决定；`liveUpdate` 时若 `queried` 已为真则**每次编辑都重渲染结果**（保焦点靠"不重建面板"实现，不是靠 diff）
- 提交闪烁：`rhead.flash` + `#okmark.on` 各 500ms，**数字不动**
- Esc 三级阶梯：`xio 浮层开 → 只关浮层`（capture 阶段拦截，不冒泡）→ `ovl 开 → 关 ovl` → `picker 开 → 关 picker` → 否则 `clearAll()`
- Enter：焦点在 `#qbuild` 内任意处 = 点「查」

---

## 4 · 细节（D）—— 14 条容易"看着像但其实不一样"的

| # | 项 | 稿子的做法（判据） |
|---|---|---|
| D1 | 空态 | 三处在手写文案：「还没有条件，命中就是整个总库。」「组里还没有条件」「已显示 N 条，到底了」 |
| D2 | 0 条 | **稿子恒 ≥1**（`hitCount` 里 `Math.max(1,n)`）。真要 0 条时画什么，稿子没给 → §5 #1 |
| D3 | 超长截断 | 5 处：行标题 `.t1` ellipsis；分面名 `.fh span` ellipsis；chip 作者名 >14 字截 + `…`；命令里语义 seed >12 字截；下拉里问题标题 >22 字截 |
| D4 | 数字对齐 | `body{font-variant-numeric:tabular-nums}` 全局；`.facet .fh i`/`.rhead b`/`.cw-meta b`/`.numin`/`.dtin`/`#runq .rn` 再各写一遍 |
| D5 | 单位与量词 | 「条/月」「条」「人」「位用户」「万 条关注边」「维」「ms」「赞」「%」「组」「次观测」「#7」（提交号） |
| D6 | 标题层级 | `h2.cw-title` 15/600 → `.blkh b` 10/500 → `.msub` 9 → `.sub` 9.5 → `.mi .l` 10.5；`.blkh span` 右侧说明 9.5 且 `#B3ACA0` |
| D7 | Tab 顺序 | 稿子**不管理** tabindex，靠 DOM 顺序（面板在 DOM 里位于 topbar 与 body 之间，所以 Tab 会先进面板再进结果） |
| D8 | focus | 见 B5 末行：只有 4 处输入有 focus 视觉 |
| D9 | 复制 | 两条路径：`copycmd`（命令预览→execCommand，文字「已复制」1200ms）；`XIO.copyCmd`（先 `navigator.clipboard`，失败回落 textarea，文字「命令已复制 / 复制不可用，可手动选中」） |
| D10 | 数值格式 | `fmt()` 千分位（`\B(?=(\d{3})+$)`）；日期 `YYYY-MM-DD` 零填充；百分比 1 位小数（<10%）否则取整；阈值 `≥ 0.82` 两位小数 |
| D11 | 鼠标光标 | 可点的一律 `cursor:pointer`；`.wsb` 是 `cursor:default`（柱不可点，只 hover 读数） |
| D12 | 悬停浮层定位 | `x+14 / y+16`；右侧溢出翻到左侧 `x−w−12`；下侧溢出翻到上 `y−h−12`；最小 4px；`pointer-events:none` |
| D13 | 抽屉内容顺序 | kind+id → 标题 → 作者 + 「作者不可点（D-04：抽屉只读）」→ 发布/赞同/观测（第 7 次提交）→ 出处/版本 → 正文（「全文 · 6 段」）→ 底部「加入我的区」 |
| D14 | 稿子末尾 `.note` 三段 + `.ovl` 占位层 | `.note` 是**设计注解，不是产品 UI**；`.ovl` 是"库的管理"占位层（原型不进去）。两者是否进产品，见 §5 #3/#4 |

---

## 5 · 需要你拍板的 6 个点（100% 复刻本身无法自决）

| # | 问题 | 我看到的两个选项 |
|---|---|---|
| 1 | **0 条结果画什么** | (a) 复用 `.cnds` 里那行 `cnd-sub` 文字，一行小字「0 条」，其余留白（最省、不新造样式）；(b) 你给一句文案。→ 我默认 (a) |
| 2 | **刷新/深链/后退** | (a) 严格照稿：纯内存，刷新回仪表盘，`后退` 离开页面；(b) 把 `Q` 序列化进 URL hash（超出稿子，但能用）。→ 我默认 (a) |
| 3 | **`.note` 那三段设计注解** | (a) 不进产品页；(b) 作为"说明"留在页底。→ 我默认 (a) |
| 4 | **`.ovl`「库的管理」占位层 + `#switch 普通用户/管理员` 演示开关** | 稿子里这俩是**原型脚手架**（`demohint` 就 8px 小字写「演示用」）。真实现有 `admin/demo1234` 真角色：(a) 保留占位层但把开关改成读会话角色（顶部像素会变窄）；(b) 照稿连演示开关一起复刻。→ 我默认 (a)，因为"权限差异是一个入口"这句是设计主张，不是演示控件 |
| 5 | **稿子内部自相矛盾的两处** | ① 总数 `486,213` vs `486,209`；② 「84 个工作区」vs 真实库工作区数。→ 我按真值统一，并在对照表注明"稿子此处自相矛盾" |
| 6 | **`.sel{outline:none}` 导致 select 键盘聚焦无视觉** | (a) 照稿（100% 像素一致，但键盘用户看不到焦点）；(b) 只在 `:focus-visible` 补 1px 墨色边（鼠标点击时像素**完全不变**）。→ 我默认 (b)，理由：`focus-visible` 不影响任何鼠标态截图 |

---

## 6 · 数据映射：四块仪表盘 + 构成条 × 字段 × 命令（逐个"跑一遍才算数"）

| 屏上元素 | 需要的字段 | 候选命令（**必须实跑**） | 风险 |
|---|---|---|---|
| 构成条 5 段 | 每类 count + 比例（<1.2% 走 thin） | `mm-info` / `mm-agg --by kind` | 五类是否都有 |
| 页头元数据 | 总条数、用户数、关注边数、提交号、索引数、向量条数/维度/模型 | `mm-info`（`head`/`vector_rows`/`observed_at`） | ★ 上版"给了没画"，这次必须落到像素 |
| ① 时间折线 | **逐月** 156 个点（2014-01…2026-12），y 轴顶 14,000 | `mm-agg --by @year` ✓12 组；**逐月要 `--by @month` 或 `@year,@month`** | ★ 只有年度 → 折线没有月波动。「接口没参数不是理由」，`/api/mainlib` 可改 |
| ① 观测竖线 + 条带 | 观测时刻、观测次数、该次覆盖条数 | `mm-info.observed_at` / `live` | 竖线位置 = 观测时刻在时间域里的比例 |
| ② 洛伦兹 | **完整分布**（10~100 个累积点），不是 top10 | `mm-agg --kind answer --by author_id --top 10` ✓173 组，前 2 位占 2.3% | ★ top N 画不出整条曲线；要 `--top 0`（全量）或分位点 |
| ② 度数分布 | 24 个对数分箱（1…1500）的人数 + 孤立人数 + 最大分量占比 | `mm-graph-stats --mode components` ✓5000 节点/3782 组/最大 1206 | ★ 直方图字段是否存在 |
| ③ 工作区 | 84 根柱的条数（降序）+ 私/公 + 平均 + 最大 | `mm-workspace --list`（admin 才 `--all`） | 柱数与真库不一致时按真值画 |
| ③ 完好度 | 多版本/恒空列/无向量/悬空/墓碑 + 待批/已批/拒/失败 | `mm-info` 的 `defects` ✓无向量 120 / 悬空 354 | 9 个数字要对得上 |
| 结果 50 行 | 标题、类型、作者名、日期、赞数、id | `mm-query --kind ... --limit 50` + `--where` | 行点击要能开抽屉 |
| 分组/聚类/月桶 | 组数（→「分成 G 组」） | `mm-agg --group-by` / `mm-cluster` | 顺序：抽 3–5 簇 |
| 语义条件 | 命中条数 + 「约 N 条」 | `mm-relational --statement 'FIND answer WHERE … SIMILAR "内卷" TOP 3'` ✓1235 | 阈值↔条数的映射 |
| 关系条件 | 展开人数、「其中 N 人在这里有内容」 | `mm-graph --hops N` | 上版踩过 `--hops 3` 为 0 |

> **"唯一允许灰"的判定**：每一条都按上表跑一遍真命令。失败 → 把那行命令 + stderr 原文写进该块的 `reason`。跑通 → 必须画出来，不许留「—」。

---

## 7 · 验收怎么跑（做完后的 5 项，判据先写死）

1. **逐项对照表**：稿子 249 条样式规则 × 约 60 个 DOM 块 → 实现里"在哪一行 / 一致 / 差在哪"。差的地方要写**差值**（例：`font-size 11.5px → 12px，差 0.5px`）
2. **三拍截图**：`docs/superpowers/reviews/shots/2026-11-16-mainlib/`，每步一张，命名 `NN-<面>-1点.png / -2取消.png / -3再点.png`；覆盖 §C1/C2 归并出的约 22 组（构成条、5 个完好度读数、3 类分面、查询条按钮、面板 31 act 归并、结果行、抽屉、导出、导入、Esc 阶梯、`✕ 回仪表盘`）
3. **CSS 自检**：把稿子主样式表的 249 个选择器名（`.frames .rail .facet .qpanel .cseg .cnd .chip .ogroup .numin .semr .mgrid .mi .msub .tl .tlyl .xlabs .obsmark .band-cap .two .plot .py .px .cap .ws .wsb .blkh .rhead .row .rmore .tip .drawer .kind` …）在 `screens/mainlib.css` 里逐个 `grep -c`，**贴计数表**；目标：稿子里出现的 class 计数 ≥1，且不出现稿子没有的 class（新增必须能说出理由）
4. `node --check screens/mainlib.js` + `tests/test_ui.py` 全绿
5. **首屏耗时**（DevTools 关缓存 + 服务端已冷启动完）：`DOMContentLoaded`、`/api/mainlib` 响应、四块 SVG 首帧、`.qpanel` 高度稳定（`--qh` 不再变）四个时间点；并与"等待 `读数中` 消失 + 真出内容"双条件对齐

---

## 8 · 我不打算做的事（避免"另起炉灶"重演）

- 不新增稿子里没有的组件（卡片、圆角、阴影、图标、渐变、骨架屏样式、空状态插画）
- 不改 `app.css` 的公共变量；需要的新变量一律 `mainlib.css` 内 `--ml-*` 前缀
- 不把四块图换成图表库；四块图都是**手写 SVG**（`preserveAspectRatio="none"` + `.nss` 保发丝线）
- 不把 `分组` 画成表格（稿子只在 rhead 写「→ 分成 G 组」，结果列表始终是平铺行）
- 不动 `workspace.*` / `reader.*` / `admin.*` / `app.js` / `app.css` 公共变量；`views.py` 只改 `mainlib` 段

---

**下一步**：等你对 §5 的 6 个点给一句话（或全按我的默认），我就按 §1–§7 开工，先出**逐项对照表骨架 + CSS 值级 diff 脚本**，再动 JS。
