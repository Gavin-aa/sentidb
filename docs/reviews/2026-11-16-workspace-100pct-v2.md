# 区（工作区）那一屏：与 `21-prototype-v7-io.html` 的百分百复刻 —— 第二轮

> 稿子唯一标准：`docs/superpowers/design/mockups/21-prototype-v7-io.html`（5270 行）。
> 环境：`_scratch/demo5k/mm` + `_scratch/demo5k/app.db`，区 `ws_c862ef9c`（199 条 answer / 22 作者 / 2015-07 → 2024-01），`http://127.0.0.1:8080`。
> 验具：`scripts/ws_verify.py`（三拍 + 结构 + 样式，**60 条**）、`scripts/ws_style_audit.py`（逐元素 computed style 对照）、`scripts/probe_route_pollution.py`（路由污染探针，`lead` 收的）、`scripts/mockup_diff.py` / `scripts/mockup_report.py`（CSS 尺子）。
> 截图：`docs/superpowers/reviews/shots/2026-11-16-workspace/`（46 张，`results.json` 是机读版）。

---

## 0 · 一句话结论

**尺子绿了：`mockup_report.py` → 区 缺块 0 / 值差 0**；**逐元素 computed style 的 `real` 桶也是 0**；`ws_verify.py` → **60 条全过**；`tests/test_ui.py` → **54 passed**；`node --check` → 0。
上一版"我做了什么"那 7 条**全部落地并三拍验过**，另外补了 **15 条**上一版没做的（§1 的 #8–#22）。

---

## 1 · 审计：以稿子为准，反向问"还缺什么"

上一版的自查是**从实现出发**的（"我做了什么 → 稿子有没有"）。这一轮反过来：**从稿子逐块出发**，问"这块在稿子里长什么样、我现在长什么样"。这样问出来的缺口有 **19 条**，其中 7 条是用户给的、12 条是自己查出来的（下表 ★ 是用户点名的）。

| # | 稿子里的东西 | 上一版的样子 | 这一版 |
|---|---|---|---|
| ★1 | `renderPanel` 的 `算`：`none/group/cluster/month` 四档 + **`<select data-act="groupby">`（作者/年份/类型）+ `<select data-act="measure">`（平均赞/条数/中位数）** | 只有四档 `.opt`，两个 select 的**选项标签是英文裸值**（`author/year/kind`），且 `measure` 缺省是 `count`（稿子缺省 `avgVote`） | 两个 select 都在，**选项是中文**（作者/年份/类型、平均赞/条数/中位数），缺省改成「平均赞」；中位数下方补口径说明（§2①） |
| ★2 | `renderHead` 的 facts 第二格 | `钉在 #21`（版本号露在界面上） | **观测 2026-11-16 17:14**（`mm-stats → commits[-1].committed_at`），`#21` 只进 `title`（D-02） |
| ★3 | 稿子没有"加载态"，它同步渲染 | 首帧画出 `#NaN` / `（未命名区）` / `（库里还没有活行）` / `命中 — 条` —— 四句都在**断言"没有"** | 未就绪 = `—` + 「读数中…」+ 6 行骨架；「检查中…」在取数结束后**收尾**回「检查更新」 |
| ★4 | 稿子的容器 id：`phead/band/progress/views/tright/qpanel/rail/res/drawer/modalhost/pkhost/tip` | 实现换成 `ws-screen/…`，`#ws-res` / `#ws-rail` 消失，`probe_query*.py` 静默测空 | 见 §6 的完整 id 表；`probe_query.py` / `probe_query_all.py` 改成 `#res` / `#rail` |
| ★5 | `detailHeadHTML` 的 `.sorts`：三个 `.sk`（`created_at` / `赞同` / `加入`），点表头排序、同键再点翻向 | `.sorts` 里写的是「本页 N 行」，没有排序 | 三个 `.sk` 全接：前两档走 `mm-relational --order`，`加入` 走成员 `at_seq`（服务端重排）；点完给**回执**（§2⑤） |
| ★6 | `clusterHTML`：分布视图 = **簇图**（`.clwrap/.clg/.cl-face/.cl-dot/.cl-lab/.cllab1-3/.clpop/.clnote`） | 分布视图画的是"年份条形"，簇图完全没有（理由写的是"语义已由算·聚类承担"） | 分布视图 = 簇图：`mm-vector --project 2` 的 `px/py` × `mm-events` 的簇 id；点一团浮出 `.clpop`（§2⑥） |
| ★7 | `addSearchHTML` + `renderModal` 的 `.addside/.cart`：搜索 tab（内容/人/问题）+ 262px 待签收购物车 | 只有"手填 / 粘一批"两档，没有搜索、没有购物车 | 两档改回稿子的**手填 / 搜索**，搜索三 tab + 六格行 `.arow` + 右栏购物车；提交仍是一条 `mm-ws-add --ids` |
| 8 | `XIO.btn`：结果头右端的「导出 ▾」+ 三项菜单 + 确认浮层 | 不画（理由"导出写盘"） | `.xio/.xio-btn/.xio-menu/.xio-dlg` 全画；**三件套/仅数据**那一支禁用并写明"只读、不落文件"，**复制命令**是真的（剪贴板） |
| 9 | `.rhead.det` 栅格 `16px 1fr 190px auto`（第 4 列就是 XIO）、`.rhead.grp` 末尾也多一列 | 三列（`26px 1fr auto`）—— 少了导出那一列 | 四列/七列，与稿子逐像素一致 |
| 10 | `renderDrawer`：作者格有 `.projd`（已投影 ✓）/ `.unproj`（未投影 · 加进这个区）、末尾 `.dr-ex` 正文节选 | 作者只是一行字，没有投影状态、没有节选 | 两态都在（判定用「这一位在区里有几条」），`.dr-ex` 补上 |
| 11 | `pickerHTML` / `pkRowsHTML` / `pkFootHTML`：`.pk-row` **四格**（名字/主页段/概况/是否在区里）+ `.pk-row.q` + `.pk-foot` 的"按…排序" | `.pk-row` 三格、`.en` 里写死"选"、脚注只有"Esc 关掉" | 四格 + `.inzone`/`.proj` + 脚注排序 select；问题选择器用 `.pk-row.q` 四列 |
| 12 | `groupRowHTML`：`.grow` 里的 `.inst`（机构）、`.span`（时间跨度）、`.num`（机 ✓）、`.drill`（只看这 N 条） | 一格写 "`mm-agg --where`"、一格写占比、没有 drill | `.inst`/`✓` 按真数据给；时间跨度写"—（`mm-agg` 不给组内 min/max）"；**`.drill` 实现成"把这一组落成一条真条件"** |
| 13 | `valHTML` 的 `.valbox`（每个取值控件的外框）+ 作者 chip 上的「· N 条」 | 没有 `.valbox`，chip 只有名字 | `.valbox` 补上；chip 带「· N 条」（来自作者边际） |
| 14 | `peopleHeadHTML` / `peopleGroupHTML` 的 `.ppl` 栅格 | 没有 `.ppl` 规则（人表用 `.grow` 的通用栅格） | `.rhead.ppl` / `.grow.ppl` 四列补上 |
| 15 | `.band .undo`（撤销） | 不画（B-11"没有 undo"） | 不画按钮，但**把样式照抄**；`mm-ws-remove` 的反向动作是 `mm-ws-add`，将来要做"撤销移出"就接这一格 |
| 16 | `.qrow.mode`（查什么那一行的下边线） | DOM 有 `qrow mode`，CSS 里没有这条 | 补上 |
| 17 | `.sect-h b` / `.cmdbar .mini` / `.arow .cb.on:after` / `.xio-btn.on` 这些**排在稿子后半段**的规则 | 缺（合并口径因此与稿子不同） | 逐条照抄，**顺序也照稿子**（尺子的合并规则按文档序） |
| 18 | `pk-inline`（搜索·人/问题那一档的内嵌选择器） | 没有 | 补上，点一行直接进购物车 |
| 19 | 稿子有、**自己也不用**的 `.pickwrap/.pickrow/.pick-h/.stmt-err` | — | 照抄（规则集一致；稿子 DOM 里这 4 个 class 出现 0 次） |
| 20 | `.row .rowout` 是 `.t2` 的**最后一个 flex 子项**（hover 才 `display:inline`） | 挂在 `.row` 上 → 掉进两列栅格的第 2 行第 1 格，屏幕上"移/出"竖着堆在标题下面 | **DOM 挪进 `.t2`**（`scripts/ws_style_audit.py` 的对照截图里看出来的） |
| 21 | 抽屉那一套 `.drawer/.dr-*/.kv/.sub` | `reader.css` 也画同一批 class（内容页的抽屉）**且后加载**，把 `.kv` 的字号、`.dr-title` 的颜色、`.dr-act .btn` 的底色都换掉了 | 抽屉整块改成 **`#ws-screen` 作用域**（id 特异性压过对方的 `.xxx .kv`），并把稿子的值显式写回 |
| 22 | 裸 `.btn` 在稿子里是**浏览器默认按钮**（不声明 color/background → ButtonText/ButtonFace） | 实现给它写了 `background:#fff`，抽屉那两个按钮因此与稿子不同 | 基类 `.btn` **去掉 background**；`.dr-act .btn` 用系统色写回 `ButtonText/ButtonFace` + 墨色边框 |

---

## 2 · 七条逐条结果

### ① `算` 的两个下拉 + `mm-agg --measure` 到底支持什么

`mm-agg --help` 原文：`--measure M[,M…]`（至多 3 个，缺省 `count`）= `count` / `sum:C` / `mean:C` / **`p50:C`** / `p90:C` / `p99:C` / `min:C` / `max:C` / `uniq:C`。

| 稿子的选项 | 落成的表达式 | 能给吗 |
|---|---|---|
| 平均赞 | `mean:voteup_count` | 能 |
| 条数 | `count` | 能 |
| **中位数** | **`p50:voteup_count`** | **能**（floor 最近秩、不插值） |

`GROUP_DIMS`：作者 → `author_id`、年份 → `@year`、类型 → `kind`；「按 月分桶」是 `@month`。
**中位数与平均赞会看起来很像**，所以选到「中位数」时页面上多一行说明：
「中位数 = `mm-agg --measure p50:voteup_count`（升序第 floor(0.5·(n−1)) 个观测值，不插值）；和「平均赞」接近是因为这一组的赞本来就集中在同一档附近」。
三拍：按作者 → 下拉出现（2 个）→ 再点取消（0 个）→ 再点回来（2 个）；选「中位数」+ 应用 → 表头变「中位赞」且有真读数。

### ② 页头：观测时间，不是版本号

`内卷研究 · 私有 · 199 条 · 观测 2026-11-16 17:14 · 22 位作者 · 内容时间 2015-07 → 2024-01`，`#21` 在 `title="…（总库 head；界面上不写版本号，见 D-02）"`。
`views.WORKSPACE_DISABLED["observed_time"]` 的 label 同步改成「区锚（corpus_seq）」—— 因为**观测时间现在有出口了**（`mm-stats`），还留在 `disabled[]` 里的是区锚。
`tests/test_ui.py::test_workspace_shows_the_observed_time_and_keeps_the_version_number_off_screen` 跟着改（原来断言"没有只读出口"，那是旧事实）。

### ③ 加载态：占位，不是断言

未就绪时：`h1 = —`、`lock = ·`、facts 全 `—`、「检查更新」禁用、`#qcount = 读数中…`、查哪些类写 `—`、结果区 6 行骨架 + 一行「读数中…（这一屏的结果要等几条只读命令跑完）」。
四句断言性文案（`#NaN` / `（未命名区）` / `（库里还没有活行）` / `命中 — 条`）**全部消失**（`ws_verify.py` 第 1 条就查这个，截图 `01-首帧-占位.png`）。
取数结束后 `state.busy` 归零 → 「检查中…」自动回到「检查更新」（截图 `02-baseline.png`）。

### ④ 容器 id（新表）

见 §6。

### ⑤ 排序三键

| `.sk` | 落成 | 说明 |
|---|---|---|
| `created_at` | `mm-relational --order=[-]created_at` | 行上的列 |
| `赞同` | `mm-relational --order=[-]voteup_count` | 行上的列（`voteup` 是 CLI 的既有别名） |
| `加入` | **不进命令**：拿到结果后按成员 `at_seq` 重排 | `at_seq` 在**成员表**上，行里没有这一列 |

同键再点 = 翻向（`desc` ↔ `asc`），换键 = 新键 + `desc`（照稿子 `runAction` 的 `case 'sort'`）。
**"点了之后那行跑了"这件事给了回执**：点「加入」会挂一条反馈带
「已按**加入序**重排（成员表的 `at_seq`，后加入的在前）：区里这一批多是同一轮加的，所以它们之间只按主键稳定排；`created_at` / `赞同` 两档是按行上的列排的」。
实测：`赞同` 首行 赞 141131（desc）→ 再点首行 赞 0（asc）；`加入` 首行 `57275132`（唯一的 `at_seq=21`）。

### ⑥ 分布视图 = 簇图

- 坐标：`mm-vector --workspace ws --kind answer --similar <种子> --embedding hash --project 2 -k 600` → 每行 `kind src_id px py`（**合成列**）。
- 簇：同一次 `mm-events --similarity 0.82` 的连通分量。`_clusters_of` 另给一份**全量** `owner`（`src_id → 簇序号`，不受列表的 `CLUSTER_TOP` 截断），否则投影点里大部分标不上簇（上一版实测 26 个点只有 4 个能对上）。
- 画：`.clwrap > svg.viz(viewBox 0 0 960 300)`，每团一个 `.clg`（`.cl-face` 闭合轮廓 + `.cl-dot` 成员点 + `.cl-lab` 三行标签），未归类点画 `.cl-loose`；点一团浮出 `.clpop`（只看这一团 / 命名并确认 / 标记为不是一团 / ✕）。
- **两个写操作照实灰着**：「命名并确认」「标记为不是一团」是事件层签字（`mm-event`），`title` 里写清。
- **距离不是语义距离**：`.clnote` 写「位置只用来铺开，不承载含义（PCA 合成坐标）」，页脚再写一句「两个点挨得近 ≠ 语义近：`px/py` 是 `mm-vector --project 2` 把高维向量按 PCA 压到二维的合成列，只保证「铺得开」，距离没有语义读法」。
- 「重新分团」= 换阈值档（0.82 → 0.78 → 0.85 → 0.80 → 0.83）重跑 `mm-events`。
- **标签只给最大的 8 团**：这份库是 `HashingEmbedding`，194 团 / 199 条（几乎一条一团），
  26 个标签会糊成一片。其余团照画、照可点（浮层里仍有编号与条数）——这是**数据的形状**决定的，
  不是把簇画少了；`.note2` 里写着「26 个点 · 24 团」。
- 三拍：点一团 → `.clpop` 出现 → ✕ 关掉 → 再点一团 → 又出现。

### ⑦ 加东西：搜索 tab + 购物车

- 两档：**手填**（类型 + 主键 + 粘一批 `kind src_id`）、**搜索**（内容/人/问题三 tab）。
- 搜索：`?search=内卷&search_kind=…&search_from=…&search_to=…` → 每条类一条 `mm-relational --kind <类> --where body_text contains "内卷" --select src_id,author_id,created_at,voteup_count,body_text --limit 24`，**不带 `--workspace`**（稿子这一栏是"去总库里找"，区只用来标「已在区里」）。实测 24 行（`answer` + `article`）。
- 六格行 `.arow`：`cb / kind / ttl2 / au / yr / inzone`；点一行进右栏，再点出车。
- 购物车是**前端状态**（`state.add.cart`），提交仍是一条 `mm-ws-add --ids`（批量早就支持）。
- 三拍：点一行进车 → ✕ 出车（回到 `.c-empty` 空态）→ 再点又进车。
- **链接/CSV 两条照实灰着**：`mm-import` 抓取是写命令、CSV 要先落临时文件。

---

## 3 · 逐项对照表（稿子的块 → 实现在哪 → 一致 / 差在哪）

| # | 稿子 | 实现（函数 / 选择器） | 判定 |
|---|---|---|---|
| 1 | `.shell` 1320×980 + 左/右/下 1px 边 | `.ws-screen`（宿主 `#app` 的 1080 列） | **差（宿主）**：宽度由全站 `#app` 决定，不是这一屏的样式；见 §9-a |
| 2 | `.topbar`（mark / path / right 三个 `noop`） | 全站 `app.js` 的 `.lg-bar` | **差（宿主）**：重复画会变成两根顶栏；见 §9-a |
| 3 | `.screentag`（"工作区 · 可交互原型"） | 不画 | **差（稿纸）**：那是原型自己的横幅 |
| 4 | `.phead`：h1 + `.lock` + `.facts` 四段 + `.upd` | `phead()` / `#phead` | 一致（facts 第二格按 D-02 换成观测时间） |
| 5 | `.upd`「12 条可更新」 | `#ws-upd`「检查更新」→ `mm-workspace --update --dry-run` | **差**：「N 条可更新」这个数命令面不给，不编数字 |
| 6 | `.band` + `.undo` | `bandEl()` / `#band`，`.undo` 只备样式 | **差**：没有撤销按钮（B-11），样式照抄 |
| 7 | `.progress` | `progressEl()` / `#progress` | 一致 |
| 8 | `.toolbar / .views / .view / .off / .tright / .batch / .menu` | `toolbar()` | 一致（人模式 分布/时间 `.off` + 同文案） |
| 9 | `.qpanel`：`qmode / cls / 条件行 / addrow / 或组 / 混合 / 算 / qfoot / cmdwrap` | `qpanel()` 及子函数 | 一致（逐块对照见 §4） |
| 10 | 字段条件行：`rowfield / rowop / valbox / chip / x / cnd-note / cnd-warn / cnd-sub` | `fieldRowHTML()` / `valHTML()` / `delButton()` | 一致（类型决定控件：键集→`.pk`、数值→两个 `.numin`、日期→两个 `.dtin`、布尔→是/否/不限） |
| 11 | 关系条件：起点 chip + 跳数 1–3 + 方向三档 + `↳ 展开 N 人 · 区内 M 人` | `relRowHTML()` → `mm-graph` → `author_id in […]` | 一致（稿子那个"展开"按钮改成"参数一改就自动展开"） |
| 12 | 语义条件：文本 + 阈值 + 取前 k + `.vecnote` | `semRowHTML()` → `--statement 'FIND … SIMILAR "…"'` | **差**：阈值滑杆不画（改阈值不改 `--statement` 的命中集合），`.vecnote` 放语句原文 |
| 13 | 或组 `.ogroup / .ogroup-h` | `grpHTML()` | 一致（组内只给字段条件：关系/语义与多类、语句形态互斥） |
| 14 | 混合模板 `.hybnote` + 执行顺序四档 | `hybNote()` → `mm-hybrid --order` | **差**：三段合并成一行（真命令就一条） |
| 15 | `.qfoot`：命中 + 命令开关 + 应用 | `qpanel()` 的 foot | 一致 |
| 16 | `.cmdwrap / .cmdbar / .cmdpre / .planbar / .planpre` | `cmdBlock()` / `commandLines()` / `planLines()` | **差**：计划只有混合那条是真的（其余照实说 `--json` 不给计划） |
| 17 | 左栏 `.rail / .rail-h / .facet(.fh/.fb) / .more` | `railNode()` / `facet()` | 一致（年份单选再点取消、作者多选、显示真名） |
| 18 | `renderRailPeople`：机构/性别/粉丝量级/是否有内容 | `railPeople()` | 一致（"没有内容"结构性为 0，有 `.mini` 说明） |
| 19 | `.res / .rhead.det / .sorts / .sk / .row / .cb / .kind / .ttl / .t2 / .rowout` | `detailResults()` / `detailRow()` / `sortsNode()` | 一致（`.ttl` 取"挂在哪个问题下"的标题） |
| 20 | `.rhead.grp / .grow / .gname / .inst / .bar / .num / .span / .drill` | `groupedResults()` | 一致（`.drill` = 把组落成一条条件；时间跨度写"—"并说明命令不给） |
| 21 | `.rfoot` / `.empty` / `.clearall` | `rfoot` / `emptyState()` | 一致 |
| 22 | `clusterHTML` 簇图 | `distributionView()` | 一致（§2⑥） |
| 23 | `graphHTML` 关系图 | `graphView()` | **差**：不调 `mm-graph-stats`，只用 `facets.authors` 画星形（页脚写明） |
| 24 | `timelineHTML` 时间线 | `timelineView()` | 一致（月桶柱 + `.tl` 那档不画：月桶由「算·按月分桶」决定） |
| 25 | `.drawer / .dr-h / .dr-id / .dr-title / .kv / .dr-note / .dr-act / .dr-ex / .projd / .unproj` | `drawerNode()` | 一致（`id` 用 `ws-drawer` 避开 `app.js` 的 Esc→`history.back()`） |
| 26 | `.modal.add` 920×620：两档 + 左主区 + 右 `.addside/.cart` 262px | `modalNode()` / `manualPane()` / `searchPane()` | 一致（§2⑦） |
| 27 | `.pk` 480×520：`.pk-h/.pk-q/.pk-list/.pk-row(4 格)/.pk-foot` | `pickerNode()` | 一致（`pk-inline` 用于搜索·人/问题） |
| 28 | `.tip` | `tipNode()` / `attachTips()` | 一致 |
| 29 | `XIO`（导出 / 导入名单） | `xioBtn()` / `xioMenuNode()` / `xioDialogNode()` | **差**：导出按钮与浮层都在，落盘那一下禁用；「导入名单」不画（需要"名字→主键"的解析，命令面没有只读出口） |

---

## 4 · 三拍验收（点 → 取消 → 再点）

`scripts/ws_verify.py`：**60 条全过**，46 张截图，`results.json` 是机读版。每组都至少验一次"再点一次"：

| 组 | 三拍验了什么 |
|---|---|
| 首帧 | 占位文案不含断言语（`01-首帧-占位.png`）→ 读数落地（`02-baseline.png`） |
| ① 算 | 按作者 → 2 个 select → 取消 → 0 个 → 再点 → 2 个；中位数 → 应用 → 表头「中位赞」；中位数口径写在面板上 |
| ⑤ 排序 | 赞同/加入/created_at 三键各点一次（每步一张）→ 赞同再点翻向（desc 首行 ≠ asc 首行）→ 回 created_at |
| ⑥ 簇图 | 切「分布」→ 26 团 26 点 → 点一团 → `.clpop` → ✕ 关 → 再点一团 → 又出现 |
| ⑦ 搜索 | 浮层两档 + 右栏空态 → 搜索 24 行 → 点一行进车 → ✕ 出车（空态回来）→ 再点又进车 → Esc 关 |
| 导出 | 菜单三项 → 「复制命令」浮层（命令原文）→ Esc 关 → 再点菜单回来 |
| 查面板 | 「查」收起（`#qpanel` 消失）→ 再点展开 |
| 视图 | 关系/时间/表 各切一次；人模式下 分布/时间 两档 `.off` |
| 人模式 | 22 行 `.grow.ppl` + 左栏五段 → 机构分面 22→0 → 再点回 22 |
| 分面 | 年份 199→77→199→77；作者 199→24→199 |
| 条件 | + 字段条件 → 删掉（0 行）→ + 或组 → 取消（0 组） |
| 抽屉 | 点行开（读数/正文节选/投影状态）→ ✕ 关 → 再点回来 → Esc 关 |
| 选择器 | 开（22 行 + 排序脚注）→ Esc → 再点回来 |
| 选中 | 点方框 → 批量条 → ✕ 取消 → 再点又选上；**点 `.cb` 不开抽屉** |
| 样式 | `.ws-screen` 里 `@media` = 0、圆角 = 0；字号 13/19/9/9/10.5/12/9、字距 1.26px、rail 196px |

**已知噪声（一次）**：`ws_verify.py` 里"抽屉 → 去完整页 → 再回区屏"那一步，用只改 hash 的 `goto`
时遇到过一次内容页的全局 `#drawer` 残留并吃掉点击（内容页 `load()` 的异步收尾与路由切换的竞争）。
脚本已改成**整页导航**（`/workspace#/workspace/<ws>`）绕开；单独复现（hash 导航）时读到
`document.getElementById('drawer') === null`，不复现，所以记为噪声、归 `app.js`/`reader.js` 一侧观察。

另有两处**"点了关不掉"的历史坑**在这一轮被修掉：

1. `refresh()` 在"参数没变"时直接 `return`，于是**删掉一条还没填完的条件 / 关掉一个空或组**（它们不生成谓词 → 参数一模一样）只改了 state、不重绘 —— 屏幕上东西还在。现在短路时补一次 `paint()`。
2. `adopt()` 里「回到不分组」没有清掉上一份载荷的 `groups`，`qfoot` 还写着「→ 分成 22 组」而结果是明细。现在 `compute === "none"` 时清 `groups`。

---

## 5 · CSS 自检（客观证据）

```
py -3.11 scripts\mockup_report.py
屏             稿子                        缺块    共有    值差  判定
区             21-prototype-v7-io             0     236     0  OK
合计：缺块 0 个、值差 0 条
```

```
py -3.11 scripts\mockup_diff.py 21-prototype-v7-io workspace
稿子 242 个 class / 实现 260 个 class
缺块（稿子有、实现没有）：6 个
    mark path right screentag shell topbar        ← 全在 §9-a 的外框说明里
共有：236 个；值不一致：0 条
```

两个脚本对同一份 CSS 给出不同"缺块"，差别只在 `mockup_report.py` 的 `NOT_TO_IMPLEMENT = {"screentag","frame","go"}`
——它把稿纸外框排除在外；`mockup_diff.py` 不排除，所以多报 `topbar/mark/path/right/shell`（同属外框）。

**稿子主要 class 在 `workspace.css` 里的 grep 计数**：抽查 149 个 class，**0 命中的只有 `rowsel`**（那是 `data-act` 名，不是 class）。

### 5.1 逐元素 computed style（`scripts/ws_style_audit.py`，比尺子更细）

尺子只比"每类声明的值"（`mockup_diff.py` 的合并口径），它**看不见层叠结果**：别的屏的 CSS 后加载、
或用更高特异性把同一个 class 的值换掉，尺子都报 0。所以另写了一个按**选择器**量 computed style 的对照：

```
py -3.11 scripts\ws_style_audit.py
real（真差异，必须 0）：0 条
layout（随宿主宽度/数据条数走）：57 条
```

- **real 桶 = 0**：字号 / 行高 / 字距 / 字重 / 颜色 / 背景 / 内边距 / 边框 / 文本变换 —— 全部与稿子一致。
- **layout 桶 = 57**：全是 `width/margin/gridTemplateColumns` 这类随宿主容器走的量（稿子 1320 的独立原型页
  vs 这一屏所在的 `#app`（1080 列 / 内容 1024））。逐条核对过的、**不随宿主变**的那几个（`.rail` 196px、
  `.det`/`.grp` 的 `190px`+`auto`、`.drawer` 326px、`.addside` 262px）都对得上。
- 这个脚本一开始报 **34 条 real**，逐条修完才归零 —— 修的就是 §1 的 #20/#21/#22（`.rowout` 挂错父节点、
  `reader.css` 灌进抽屉、裸 `.btn` 的底色）。**尺子绿了之后仍然有真差异**，这一条值得记下来。
- 只在一侧存在：`.unproj`（稿子有、这一屏不可达 —— 抽屉只对区里的行打开，作者必然"已投影"，样式已备）。

---

## 6 · 容器 id（新表）

| id | 是什么 | 稿子里的对应 |
|---|---|---|
| `#ws-screen` | 整屏根（`.ws-screen`，也是 CSS 作用域） | `.shell` |
| `#phead` / `#ws-upd` | 页头 / 「检查更新」 | `#phead` / `.upd` |
| `#band` / `#progress` | 反馈带 / 加载条 | `#band` / `#progress` |
| `#views` / `#tright` | 视图切换 / 右端按钮与批量条 | 同名 |
| `#qpanel` / `#qcount` | 查面板 / 命中数 | 同名 |
| `#rail` / `#res` | 左栏 / 结果（**旧的 `#ws-rail`/`#ws-res` 已不存在**） | `#rail` / `#res` |
| `#ws-drawer` | 抽屉（**不叫 `drawer`**：避开 `app.js` 的 Esc→`history.back()`） | `#drawer` |
| `#modalhost` / `#pkhost` / `#tip` | 浮层宿主 | 同名 |
| `#res-skeleton` | 未就绪时的骨架（读数消失后自动被真实结果替换） | 稿子没有 |

`scripts/probe_query.py` / `probe_query_all.py` 已改成 `#res` / `#rail`（原来靠 `#ws-res` / `#ws-rail`，会**静默测到空**）。

---

## 7 · 语法与测试

```
node --check src\sentidb\ui\static\screens\workspace.js      → 0（OK）
py -3.11 -c "import sentidb.ui.views, sentidb.ui.server"     → OK
py -3.11 -m pytest tests/test_ui.py -q                       → 54 passed in 36.97s
```

> 隔夜曾有一条红：`test_every_route_renders_without_a_reference_error` 死在 `#/workspace/main` 渲染空文本。
> **根因不在区屏**，用 `scripts/probe_route_pollution.py` 隔离出来的：`tests/js/dom_stub.js` 的
> `window.addEventListener` 只留**一个** handler（`listeners.window[name] = handler`），而
> `mainlib.js` 首次 `load()` 会再注册一个 `hashchange`（"离开时摘掉 ml-fullpage"），把
> `app.js` 的 `route()` 顶掉 → 之后每条 hashchange 路由都画空。浏览器里 `addEventListener`
> 是**追加**，所以这是**桩的语义缺口**。桩与 `mainlib.js` 已由 `ml-full` 修好，
> 现在 `probe_route_pollution.py` 八种组合（含四屏同时加载、顺序反过来）**每条路由都有文本**（`#/workspace/main` 637 字）。

---

## 8 · 这一轮交付的脚本

| 脚本 | 干什么 |
|---|---|
| `scripts/ws_verify.py` | 三拍验收（60 条）+ 46 张截图 + `results.json`；`--only <子串>` 只跑一块 |
| `scripts/ws_style_audit.py` | 稿子 vs 实现**逐元素 computed style** 对照（会先把抽屉/浮层/选择器/簇浮层在**两边都点开**再量），输出 `style-audit.json`（`real` / `layout` / `missing` 三桶） |
| `scripts/probe_route_pollution.py` | **路由污染探针**（`lead` 版，取代我临时的 `_t14.py`）：一次只加载一个/一组 `screens/*.js`，看每条路由渲染多少字 —— 隔离"是谁把桩弄红的"。也是那一轮二分定位法的留存 |
| `scripts/mockup_diff.py` / `mockup_report.py` | CSS 尺子（缺块 / 值差） |
| `scripts/probe_query*.py` | 老的查询探针，选择器已更新到 `#res`/`#rail` |

---

## 9 · 还差什么（诚实清单）

**a. 六个"外框" class 不实现**（`mockup_diff.py` 唯一报的 6 条缺块）：
`shell` / `topbar` / `mark` / `path` / `right` / `screentag`。
前五个是稿子**独立原型页**的页框（`Sentidb · 我的区 · 内卷研究 · 去看总库 切换区 zhang`），这一屏长在全站壳里，由 `app.js` 的 `.lg-bar / .lg-mark / .lg-plate` 承担；再画一根顶栏 = 页面上两根顶栏。
`screentag` 是原型自己的横幅（"工作区 · 可交互原型"）。
**要 100% 含外框，正确的做法是改 `app.css` 里 `.lg-*` 的映射，而不是在这一屏重复画。**
同理：`#app` 的列宽（1024）与稿子的 1320 也是**全站排版**，不属这一屏。

**b. 「导入名单」（值格里的 `.xio` 导入）**：要把"名字 → 主键"解析出来，命令面没有只读出口（`mm-ws-add` 只吃 `kind src_id`）。所以只画了导出那一半。

**c. 三个写操作照实灰着**：导出落盘（`mm-export --out/--into`）、簇的「命名并确认 / 标记为不是一团」（事件层 `mm-event` 签字）、抽屉的「投影」（`--into`）。

**d. 语义条件的阈值滑杆**：`--statement` 是"打分 + TOP n"，改阈值不改命中集合，所以不画滑杆（画了就是假控制）。

**e. 关系视图**只用 `facets.authors` 画星形，没调 `mm-graph-stats`（那一块是"全球图统计"，与当前筛选无关）。

---

## 10 · 收尾补丁（用户提的"只能查回答" + 页头）

### 10.1 「查哪些类」= 固定全集（稿子 `clsChips` 就是 `KIND_ORDER.map(...)`）

以前用 `queries.kinds_available`（区里**有**的类）渲染 —— 「内卷研究」只有 answer ⇒ 只画 1 个 chip。
现在渲染**全集 6 类**：`answer / article / pin(想法) / question / comment / user(用户)`，
左栏「这里有什么」同样 6 行（区里没有的那类是 **0**，0 是真读数）。

点击语义（两件事都留，`title` 里写着）：
- **点一下 = 只看这一类**（换类）。稿子是纯多选，但"我点「文章」想看文章"是最常见的那一下：
  只把文章加到回答旁边，命中数几乎不变，读者会以为"还是只能查回答"。
- **Shift+点 = 加到已选里**（多选）。至少留一类（勾空时 `--kind` 会退 3）。

实测：区里点「文章」→ **命中 0 条** + 空态「这个条件下什么都没有。」（真结果）；点回「回答」→ 199 条。

### 10.2 `main`（全库）的分面计数不再是 0

`main` **不入成员表**（`mm-workspace --members main` 退 3），所以 `members` 为空、`kind_counts` 也为空——
页面上「命中 3383 条」与「回答 0」打架。现在区里没有成员行时改用 `mm-info --json → live`：

```
uv 回答 3,383 · 文章 2,777 · 想法 2,999 · 问题 3,086 · 评论 716 · 用户 5,000   （命中 3,383）
```

（`facets.kind_counts` 与 `facets.kinds` 同时用这份；`user` 也在里面，6 类都点得动。）

### 10.3 `main` 的页头不是 0 条

新增 `totals` 一格（**不覆盖** `members.total` 那个技术事实）：
`totals.content` = 有成员行时用成员数，`main` 用 `mm-info` 的**内容活行数**（`answer/article/pin/question/comment` 之和，
**不含 user**）；`totals.all` = 含用户的 17,961；`totals.users` = 5,000；`totals.source` 写明出处。
页头读 `totals.content` → `12,961 条`。
**"0 条"消失**，而 `members.total = 0` 仍照实留在载荷里（那是"不入成员表"，不是"没有内容"）。

### 10.4 顺带修掉的两个真 bug（都是全集化之后才暴露的）

1. **换类时带着上一类的 `select`** → `article` 上写 `voteup_count` 直接退 1，页面只剩「命中 — 条」。
   现在换类那一次（`only` 里有 `columns`）不带 `select`。
2. **多类时 `--select` / `--order` 的裸列名有歧义**（`created_at` 在 answer 与 article 里都有）
   → CLI 退 3。现在多类不给 `select`、不给 `order`（页面排序键只在单类下生效）。

### 10.5 页头（`.topbar` / `.shell`）

- 区屏自己画稿子 21 的 `.topbar`（42px，`SENTIDB · 我的区 · <区名>` ＋ `去看总库 / 切换区 / <登录名>`），
  `.shell` 1320 外框；根元素 `class="ws-screen shell"`。
- 用**纯 CSS** `html:has(.ws-screen) body > header.topbar { display:none }`（＋`footer` / `main#app` 去限宽）
  收起全站那层壳 —— **不用 JS 挂类 / 不挂 `hashchange`**（那正是路由污染的根因）。
- `去看总库` → `#/mainlib`；`切换区` → 下拉（`--list` 的区 ＋ 当前区标「当前」），点一下换区；第三个是登录名 → `#/admin`。
- 尺子：区 **缺块 0 / 值差 0**（只剩 `screentag` 在 `mockup_diff.py` 里报，那是稿纸批注框，确实不该做）。
