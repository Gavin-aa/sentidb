# 区（工作区）那一屏：与 `21-prototype-v7-io.html` 的 1:1 复刻报告

> 稿子唯一标准：`docs/superpowers/design/mockups/21-prototype-v7-io.html`（5270 行 / 219KB；`<style>` 7–545、二次 `<style>` 547–603、骨架 879–917、脚本 918–5267）。
> 环境：`_scratch/demo5k/mm` + `_scratch/demo5k/app.db`，区 `ws_c862ef9c`（199 条 answer / 22 作者 / 2015-07 → 2024-01）。
> 验具：`scripts/ws_verify.py`（Playwright，三拍：点 → 取消 → 再点，每步截图到 `docs/superpowers/reviews/shots/2026-11-16-ws/`）、`scripts/ws_smoke.py`（结构冒烟）。

---

## 0 · 一句话结论

这一屏的**结构 / 文案 / CSS 数值 / 交互**现在都照稿子走：`phead / band / progress / toolbar / qpanel / body(rail,res,drawer) / modalhost / pkhost / tip` 九个容器都在，102 个 `data-act` 里可实现的都接了真命令（或真本地状态），**没有一个是"因为接口只拼 `--where`"而灰着的**；六个曾经灰着的入口现在各自有一条真命令（§2）。

---

## 1 · 新接口参数表（下一轮做别的屏的 agent 直接照这张表用）

`GET /api/workspace`（`server._views_workspace` → `views.workspace`）。**每条条件一个参数**，不塞进 `where`。

| 参数 | 取值 / 例子 | 落成的命令（原样） | 返回字段 |
|---|---|---|---|
| `ws_id` | `ws_c862ef9c`（必填） | `mm-workspace --list --json` / `--members <ws> --json` | `identity{name,owner,visibility,size,main}`、`members{total,alive,kinds,rows}` |
| `kind` | **逗号分隔多类**：`answer,article` | `mm-relational … --kind answer article` | `classes[]`、`rows.table.rows[].kind`、`columns.shared[]`（**多类交集列**） |
| `where` | `voteup_count >= 1000`、`question_id in [25023733,39101301]`、`(created_at >= 1672502400 and created_at < 1704038400)` | `mm-relational … --where …` | `rows.matched` / `rows.returned` / `rows.table{columns,rows[]}` / `rows.where` |
| `limit` | `50`（≤200） | `--limit` | `rows.returned`、`limits.page` |
| `similar` | `内卷` | `mm-relational --workspace <ws> --statement 'FIND answer WHERE … SELECT … SIMILAR "内卷" TOP 50' --json` | `semantics.statement`、`semantics.matched`、`rows.table`（多 `score` 列） |
| `statement` | 整条语句（原样） | 同上，不再拼 | 同上 |
| `seed` + `hops` + `dir` | `seed=dannyw&hops=3&dir=out`（`dir∈out,in,both`） | ① `mm-graph --seed dannyw --hops 3 --direction out --json`（**全库展开**，不给 `--workspace`）② 展开出的人落成 `--where author_id in […]` 交给 `mm-relational` | `graph{depth,total,in_zone,layers[{hop,count,nodes[{src_id,url_token,kind}]}],author_ids[],command}` |
| `hybrid=1` + `follower` + `query` + `order` + `k` + `voteup` | `hybrid=1&follower=yi-ke-xiao-hong-xin-41&query=内卷&order=vector_first&k=200&voteup=50` | `mm-hybrid --workspace <ws> --follower … --min-voteup 50 --query 内卷 -k 200 --order vector_first`（**无 `--json`，读正文**）+ 一次 `mm-relational --where src_id in […]` 取标题 | `hybrid{plan[],rows[{score,src_id,text}],shown,k,order,follower,command}`、`rows.table` |
| `cluster=1` + `similarity` | `cluster=1&similarity=0.82` | `mm-events --workspace <ws> --similarity 0.82 --kind answer --json` | `clusters{event_count,candidate_count,events[{event_id,size,first,last,src_ids[],members[]}],similarity,command}` |
| `group` + `measure` | `group=author&measure=avgVote`（`group∈author,year,kind,month`；`measure∈count,avgVote,median`） | `mm-agg --workspace <ws> --kind … --where <**与结果行同一个谓词**> --by author_id --measure mean:voteup_count --json` | `groups{rows[{key,count,value,share,n,missing}],rows_total,by,dim,expression,omitted,command}` |
| （隐式）分面 | — | `mm-agg --workspace … --kind … --by author_id @year --top 1000` | `facets{kind_counts{},authors[{author_id,name,url_token,count}],authors_rest,years[{year,count,from,to}],years_timezone}`、`people{total,rows[],facets{org,gender,followers,content},present{}}` |
| （隐式）问题多选 | — | ① `mm-agg --by question_id --measure count` ② `mm-relational --kind question --select src_id,body_text` | `questions{rows[{src_id,count,title}],total}` |
| （隐式）页头 | — | `mm-agg --workspace … --measure min:created_at,max:created_at` | `time_span{from:"2015-07",to:"2024-01"}` |
| （隐式）加进区菜单 | — | `mm-workspace --list --json` → `items` | `zones[{ws_id,name,main}]` |
| （隐式）列清单 | — | `mm-profile --kind <类> --json`（**每类一条**） | `columns{kind,items[{column,present,missing,distinct,kind,text,shared}],shared[],by_kind{}}` |
| `only` | `rows` / `rows,groups` / `clusters` / `facets` / `columns` / `questions` / `span` / `shell`（不给 = 整份载荷） | **只算这几块**（其余命令不跑） | `parts[]`（这次真算了哪几块） |
| `select` | `src_id,author_id,…` | 直接当 `mm-relational --select`（省掉拼它用的 `mm-profile`） | `rows.table.columns` |
| `disabled` | — | 不调命令 | `disabled[{key,label,reason}]`（`naming` / `undo` / `export_selection` / `observed_time` / `cross_workspace_move` …） |

**真实调用示例**（三条，抄进下一轮的脚本就能跑）：

```
GET /api/workspace?ws_id=ws_c862ef9c&kind=answer&where=voteup_count+%3E%3D+1000&limit=50
GET /api/workspace?ws_id=ws_c862ef9c&kind=answer&similar=%E5%86%85%E5%8D%B7&limit=50
GET /api/workspace?ws_id=ws_c862ef9c&kind=answer&group=author&measure=avgVote&where=%28created_at+%3E%3D+1672502400+and+created_at+%3C+1704038400%29
```

补充三条**下一轮必须知道的**：

1. **多类只在"交集列"上给条件**：`--kind answer article --where voteup_count > 0` 会**退 1**（`article.voteup_count` 不存在，原文见 §2-③），所以 `views.workspace` 把每一类的 `mm-profile` 都跑了一遍，`columns.shared` 就是交集。
2. **`mm-graph` 不要加 `--workspace`**：那是"两端都在区里"，于是"这个起点认识谁"只剩区内那几个人（实测 `--workspace --seed dannyw --hops 2` 三层全 0）；稿子的语义是"先全库展开、再报区内几个人"，所以图全库走、交集在 `views` 里算（`graph.in_zone`）。
3. **`mm-hybrid` 没有 `--json`**，输出是"计划几行 + `得分\t编号\t正文`"；`-k` 是**过滤前的名次预算**（help 原话），k 小的时候"区内 0 条"是正常结果。

---

## 2 · 六个曾经灰着的入口：现在各跑哪条命令

| 稿子里的东西 | 现在落成的命令（**真跑过**） | 实测结果 |
|---|---|---|
| 关系 N 跳 | `mm-graph --seed dannyw --hops 3 --direction out --json` → `layers[0..3]`；再 `--where author_id in […]` | `depth:3`、层 `1/8/0/0`；页面上换 `一颗小红心` + 3 跳 → **展开 182 人 · 区内 4 人** → 命中 **29 条**（截图 `03-rel-on.png`） |
| 语义条件 | `mm-relational --workspace ws_c862ef9c --statement 'FIND answer SELECT … SIMILAR "内卷" TOP 50' --json` | 退出 0、`matched 199`；页面 `.vecnote` 贴出语句原文（截图 `04-sem-on.png`） |
| 问题多选 | `mm-relational --where "question_id in [25023733,39101301]"` | `matched 2`；页面用 `.pk` 选择器列出区里出现过的问题（`questions.rows`） |
| 聚类 | `mm-events --workspace ws_c862ef9c --similarity 0.82 --kind answer --json` | `candidate_count 199` → `event_count 194`（`HashingEmbedding` 下几乎一条一团，是数据真相）；页面「算·聚类」按成员数降序画（截图 `17-compute-cluster.png`） |
| 混合检索 | `mm-hybrid --workspace ws_c862ef9c --follower yi-ke-xiao-hong-xin-41 --min-voteup 50 --query 内卷 -k 200 --order vector_first` | 计划 3 行 + **7 行结果**；页面 `.hybnote` 里"执行顺序"四档直通 `--order`（截图 `06-hybrid-on.png`） |
| 分组跑在筛选结果上 | `mm-agg --workspace ws_c862ef9c --kind answer --where "(created_at >= 1672502400 and created_at < 1704038400)" --by author_id --measure count` | **12 组，组计数之和 77** = 当前筛选命中数（截图 `18-group-on-filter.png`；旧版这里是 199，页面只好写"计数=整个区"） |

**唯一还灰着的两个按钮**（都带原文理由，不是"没接"）：

- 「导出」（`export_selection`）：`mm-export` 是**写命令**（`--out` 落文件、`--into` 落制品），而 ui 这一层只读、不写盘；
- 「命名」（`naming`）：没有这个实体——`--into NAME` 命名的是**结果制品**，不是选区（B-10）。

---

## 3 · `mm-graph --hops 3` 区内为 0：这不是 bug

同一份库、同一个区（区里的作者集 = 22 人），对每个用户跑 `mm-graph --seed <token> --hops 3 --direction out`，把展开出的人与那 22 人求交：

| 用户 | 3 跳总节点 | 每层人数 | **区内交集** |
|---|---|---|---|
| `dannyw`（Denny.W） | 8 | 1 / 8 / 0 / 0 | **0** |
| `yi-ke-xiao-hong-xin-41`（一颗小红心） | 182 | 1 / 23 / 140 / 19 | **4** |
| `23-93-80-67-77`（一世迷离） | 247 | 1 / 21 / 141 / 85 | **2** |
| `13-sha-sha`（950mL的煞煞） | 174 | 1 / 8 / 25 / 141 | **1** |
| `xing-ke-17-48`（司马老贼） | 73 | 1 / 9 / 32 / 32 | **1** |
| `zhiyixu`（许之一） | 25 | 1 / 25 / 0 / 0 | **1** |

22 人里有 **17 人** 的 3 跳邻域与区作者集不相交、**5 人**相交（最多 4 人）——所以：

* 图遍历**没坏**（同一命令换个人就出非 0，而且 `depth` 与分层人数都对得上）；
* `dannyw` 那个 0 是**数据事实**（他关注的人在 3 跳内确实没有一个在本区里），页面上照实写"这个起点展开的人没一个在这个区里，这条条件筛不出东西"，并把"区内 4 人"这种非 0 情况画在同一行 `.cnd-sub` 上。

---

## 4 · 设计：值与"不许现代化"的两条

- **0 个 `@media`**（实测 `workspace.css` 里 `CSSMediaRule` = 0；稿子 `<style>` 也是 0）——窄屏靠 `.res{min-width:0}` + `overflow`，**加断点 = 换一套排版规则**。这条写进了 `workspace.css` 顶部与函数注释。
- **0 处 `border-radius`**（运行时把 `.ws-screen *` 全扫一遍，非 `0px` 的 = **0 个**；只有滑杆拇指 / `.legend i` / `circle.dot` 是圆的，与稿子一致）。
- 另三条守则也写进了代码：**发丝线一律 1px**（`--ws-rule #E4DFD5` / `--ws-rule-soft #EFEBE3` / `#E8E2D6`，不许用 `box-shadow` 冒充）；**数字 `tabular-nums` 且右对齐**；**`.cb` 点击不开抽屉**。
- 运行时核对过的数值（`style-audit.json`）：正文 `13.5px / 21.6px`、`h1 19px/600`、`.rail-h 9px/字距 1.26px/大写`、`.rhead 9px/大写`、`.rail 196px`、`.qlab.cn 10.5px/不换大小写`、`.btn 12px`、`.kind 9px`、`.ttl 13px`、`.num 11.5px`。

---

## 5 · 逐项对照表（稿子 → 实现 → 差在哪）

> 三列：**稿子意图**（`runAction` 的哪一支 / 改哪个 state 键）｜**实现实际**｜**差在哪**。
> 「一致」= 结构、文案、像素、行为都对得上；「差」= 写清差在哪。

### 5.1 骨架与页头

| # | 稿子 | 实现 | 差 |
|---|---|---|---|
| 1 | `.shell` 1320px 宽 + 980px 高 + 左/右/下 1px 边 | `.ws-screen` 1320 外壳、flex 列、`min-height:0`；高度不写死（真页面外面还有全站页头） | **差**：高度 980 → 自适应，滚动容器从 `.shell` 挪到 `.rail/.res`（`max-height:760`）。结构不变 |
| 2 | `.topbar`（mark / path / right 三个 `noop` 链接） | 用全站 `app.js` 的顶栏（同一份身份/head 读数） | **差**：这一屏不重复画顶栏（稿子的顶栏是全站件）。`noop` 链接（去看总库/切换区/zhang）由全站导航代替 |
| 3 | `.phead`：`<h1>内卷研究</h1><span class="lock">私有</span>` + facts「199 条 · 钉在 #2 · 22 位作者 · 内容时间 2015-07 → 2024-11」 | 同结构、同文案；facts 四段来自 `members.total` / `head` / `people.total` / `time_span.from/to` | **一致**（数值不同是因为数据不同：`#21` / `2015-07 → 2024-01`） |
| 4 | `.phead .upd`：`12 条可更新`（假数） | `.upd`：文案「检查更新」，点了跑 `mm-workspace --update <ws> --dry-run --json` | **差**：「N 条可更新」这个数命令面不提供（`--update --dry-run` 只给计划），所以文案改成动作名，不编数字 |
| 5 | `.band`（反馈带 + 「撤销」`data-act="undo"`） | `.band` + `.x` 手动收起，9s 自动淡出 | **差**：没有「撤销」（B-11：`mm-ws-remove` 是反向动作，不回退配额与审计）——按钮不画，而不是画一个灰的 |
| 6 | `.progress`（2px 高、`.on` 时 100% 宽） | 同结构；`state.busy>0` 时 `.on` | **一致** |

### 5.2 工具条与批量条

| # | 稿子 | 实现 | 差 |
|---|---|---|---|
| 7 | 四个 `.view`（表/分布/关系/时间），人模式下 分布/时间 `.off` | 同四个 `.view`，人模式 `.off` + `title` 原文（用户没有语义向量 / 没有时间轴） | **一致** |
| 8 | 选中后 `.batch`：`已选 N 条` + ✕ + 加进区▾ + 移出 + 导出 + 命名 | 同顺序同文案；加进区▾ 列出 `--list` 里**别的区**；移出走 `mm-ws-remove`（要 `confirm`） | **差**：导出/命名 `.btn.lite[disabled]`（写命令 / 没有这个实体），原因写在 `title` 与 `disabled[]` |
| 9 | `.menu`（右对齐 32px、172px 宽） | 同 | **一致** |
| 10 | `togglepanel`：「查」按钮开合面板 | 同（`.qpanel` 不渲染 = 收起） | **一致**（三拍验过：开 → 关 → 开） |
| 11 | `addmodal`：「+ 加东西」开 920×620 浮层 | 同（`.modal.add`），两 tab：手填 / 粘一批 → `mm-ws-add --ids` | **差**：少了「搜索」tab（要一条按正文检索的命令；`mm-relational --where` 的谓词没有"包含"谓词），tab 数 3 → 2 |

### 5.3 查（qpanel）

| # | 稿子 | 实现 | 差 |
|---|---|---|---|
| 12 | `qmode`：查什么 = 内容 / 人 | 同（`.opt`，人模式右侧给 `这个区里的用户 · 共 22 人`） | **一致** |
| 13 | `cls`：查哪些类，多选 `.opt`（回答/文章/…） | 同（多选 → `--kind answer article`）；**不许勾空**（勾空时命令退 3，页面拦下并说明） | **一致**（多类时列清单收在交集上） |
| 14 | 字段条件行：`rowfield` / `rowop` / `rowv|rownum|rowdate` / `rowfind` / `delval` / `delrow` | 同（列按 tier 分组；类型决定运算符与取值控件：键集→`.pk` 选择器、数值→两个 `.numin`、日期→两个 `.dtin`、布尔→是/否/不限） | **一致**（`.cnd-warn`/`.cnd-sub` 的提示按真数据算：不在区里的人、还没填完的条件） |
| 15 | `addrel`：关系条件（起点 + 跳数 + 方向 + 展开） | 同（起点 `.chip` 点开 `.pk` 选人；跳数 1–3；方向三档）→ `mm-graph --seed … --hops … --direction …` → `author_id in […]` | **差**：稿子有"展开/重新展开"按钮（`expandrel`），这里**没有那个按钮**——参数一改就自动展开（多一个按钮只会多一次取数）。`↳ 展开 N 人 · 区内 M 人` 那行照稿子 |
| 16 | `addsem`：语义条件（文本 + 阈值滑杆 + 取前 k 条 + 从区里选一条 + 向量缺口说明 `.vecnote`） | 文本 + `语句：`原文（`.vecnote`）；命中数来自 `semantics.matched` | **差**：① 阈值滑杆与 `取前 k 条` 只显示当前值（阈值不影响 `--statement` 的排序语义，改了就是假控制）；② `.vecnote` 里换成**语句原文**而不是"几条没有向量"（后者 `semantics` 不给，不编） |
| 17 | `oradd` / `orfield` / `orrel` / `orsem` / `grpHTML`：至多一个或组 | 或组 + 组内字段条件 + 谓词括号 `(a or b)`；组头 `.ogroup-h` 同文案「其中至少满足一项」 | **差**：组内只给「+ 组内条件」（字段），关系/语义那两档不给（多类 + 语句形态 + 图条件三者互斥，硬塞会给出读起来对、实际语义不同的条件） |
| 18 | `addhybrid` / `hybNote` / `hybridplan`：三段模板 + 执行顺序 | `.hybnote`：起点 select（22 人）+ 文本 + 执行顺序 4 档 + ✕；命令 `mm-hybrid … --order …` | **差**：段数 3 → 合并成一行（关系段 = `--follower`，语义段 = `--query`，字段段 = `--min-voteup`），因为真命令就是一条而不是三段拼 |
| 19 | `setcompute`：不分组 / 按 X / 聚类 / 按 月分桶 | 同四档 + `.groupby` / `.measure` 两个 select | **一致** |
| 20 | `apply`：`.btn.dark`（有未应用的改动）↔ `.lite`；`countHTMLOf` 的 `.dirty`「算 已改，待应用」 | 同：`state.compute !== state.applied` 时 dark + `.dirty` | **一致** |
| 21 | `togglecmd`：`看这条件等于什么命令 ▸` / `收起命令预览 ▴`，`.cmd.done` 变绿 | 同 | **一致** |
| 22 | `copycmd`：复制 + 「已复制」（2s） | 同（`navigator.clipboard` → 失败退 `execCommand`） | **一致** |
| 23 | `toggleplan`：`执行计划 ▸/▴` + `.planpre`（假数字） | `.planbar` + `.planpre`：混合那一条给 `mm-hybrid` 自己打印的**真**计划；其余照实说"`--json` 不给计划，要计划跑 `mm-explain`" | **差**：刻意不编数字（稿子的"预计 18ms"是假的） |
| 24 | `.qfoot`：`命中 N 条 → 分成 M 组` + 命令开关 + 应用 | 同 | **一致** |

### 5.4 左栏（rail）

| # | 稿子 | 实现 | 差 |
|---|---|---|---|
| 25 | `这里有什么` + 四类（按 `KIND_ORDER`）+ `.fb` 条形 | 同（类来自 `queries.kinds_available`，计数来自 `facets.kind_counts`，条形按最大类归一） | **一致** |
| 26 | `年份`（按计数降序，单选，再点取消） | 同（落成 `created_at` 半开区间；三拍：2023→77、2022→25、再点→199） | **一致** |
| 27 | `作者`（前 10 + `其它 N 位`，多选，显示真名） | 同（真名来自一次 `--kind user --where src_id in […]`；找不到就写「（库里没有这条用户）」+ 短 id） | **差**：作者的 `.fb` 条形固定 100%（作者边际不分层，画比例只会画成一根根等长条）；稿子也没有给作者条形 |
| 28 | `renderRailPeople`：机构 / 性别 / 粉丝量级 / 是否有内容 四段 | 同四段，计数来自 `people.facets`（机构 1/0、性别 1/-1/0/空、四档粉丝、有无内容） | **一致**（"没有内容"这一格结构性为 0，页面上有 `.mini` 说明为什么） |

### 5.5 结果（res）

| # | 稿子 | 实现 | 差 |
|---|---|---|---|
| 29b | 行标题 `.row .ttl` 取「这条内容挂在哪个问题下」 | `questions.rows[].title`（`mm-relational --kind question --select src_id,title` 的 `title` 列，实测 3086 条有值） | **一致**（真数据里回答的 `body_text` 第一行常常是「感谢。」这类正文，所以标题取问题的 `title`；正文第一行留在抽屉里） |
| 29 | `.rhead.det`：`16px 1fr 190px auto`，三段（空白/标题 · 身份 · 列/排序/空白） | 同栅格（`16px 1fr 190px auto`），第二段文案「标题 · 身份 · 作者 · 时间」，第三段 `.sorts` 写「本页 N 行」 | **差**：`.sorts` 的四个排序键（`skind/smode/sort`）没接——排序要 `mm-relational --order`，而这一屏的接口没有 `order` 参数（下一轮要的话加一个 `?order=` 即可） |
| 30 | `.row`：`.cb` + `.kind` + `.ttl` + `.t2`（作者 · 时间 · 赞 · 评）+ hover 的 `.rowout` | 同（`.cb` 13×13、`.kind` 34px、`.ttl` 13px 省略号、`.t2` mono 10px、hover 出「移出」→ `mm-ws-remove`） | **一致**（`.ttl` 取"回答挂在哪个问题下"的标题——真数据里很多回答第一行是「感谢。」） |
| 31 | `rowsel` / `openrow`：点方框 = 选中，点行 = 开抽屉 | 同；`.cb` `stopPropagation`（**点方框不开抽屉**） | **一致** |
| 32 | `.rhead.grp` + `.grow`（16 1fr 56 68 1fr 42）+ `.drill` | 同栅格；度量/占比/来源三列真给（`mm-agg` 的 `count` / `value` / `share`） | **差**：`.drill`（hover 出现的"钻进去"）没有——点组行开的是抽屉（组的结构化读数 + 那条命令），不是二次查询 |
| 33 | `.rfoot`：`匹配 N 条 · 本页 M 条` | 同 + 分组时补「组计数之和 = 当前筛选命中数」 | **一致** |
| 34 | `.empty`：`这个条件下什么都没有。` + `清除全部条件` | 同 | **一致** |
| 35 | 四视图：分布 / 关系 / 时间 / 表（`.vizhead` / `.legend` / `.vizbody` / `svg.viz`） | 分布 = 年份条形 SVG；关系 = 区→作者星形；时间 = 月桶柱；表 = 行列表 | **差**：① 分布视图没有稿子的"聚类地图"（`clwrap/clg/cl-face/cl-dot`）——那一块的语义是 `mm-events` 的簇，本实现把它放在「算·聚类」里，视图里没重复画；② 关系视图不调 `mm-graph-stats`（只用 `facets.authors`，页脚写明） |

### 5.6 抽屉 / 浮层

| # | 稿子 | 实现 | 差 |
|---|---|---|---|
| 36 | `.drawer` 326px：`.dr-h`（kind + id + ✕）+ `.dr-title` + `.kv` 八行 + `.dr-act`（两个按钮）+ `.dr-note` | 同结构：主码/作者/时间/赞/评论/问题（+混合得分）/ 两个按钮（去完整页、从区里移出）/ 一句说明 | **差**：`id` 用 `ws-drawer`（不是 `drawer`）——`app.js` 的全局 Esc 会对 `#drawer` 做 `history.back()`，同 id 会让 Esc 把页面退回 `about:blank` |
| 37 | `unproj` / `projd`：未投影 → 一次投影 | 不给 | **差**：投影是写命令（`--into`），ui 层只读 |
| 38 | `.modal.add` 920×620：三 tab + 左主区 + 右购物车 262px | 920×620、两 tab、`.m-body` 文本区、`.m-foot`、`mm-ws-add` | **差**：右侧购物车（`.addside`/`.cart`）不画——加东西在这一屏是"粘一批 `kind src_id`"，购物车那一套是稿子的多步选择流程 |
| 39 | `.pk`（480×520）找人 / 找问题：`pkq` 过滤 + `pk-row` 四列 + `pk-foot` | 同（`作者 / 问题` 两种列表、输入过滤、点一行即选、Esc 关） | **一致**（`pk-sort`/`inzone`/`proj` 三格不画：稿子那三格是"是否已在区里/投影开关"，本屏的选择器只负责"选一个键") |
| 40 | `.tip`：悬停浮起（`.tip b` + `.tip span`） | 同（`data-tip` / `data-tipsub`，移开即收，Esc 先收它） | **一致** |

### 5.7 状态与数据来源

| # | 稿子 | 实现 | 差 |
|---|---|---|---|
| 41 | 数据全在内存（`memberItems()` / `USERS` / `Q_POOL` / 假图假簇） | 一条 `/api/workspace` → 7~12 条只读命令；页面不自己算任何数 | **差（本质）**：稿子是静态原型，这一屏每个数字都有命令出处（`sources` 表逐条列出） |
| 42 | 深链：无（单页） | `#/workspace/<ws>?kind=&where=&similar=&seed=&hops=&dir=&hybrid=&follower=&query=&order=&k=&voteup=&cluster=&similarity=&group=&measure=&limit=`；每次改条件 `history.replaceState` | **一致**（比稿子多：刷新/后退能回到同一屏同一查询） |
| 43 | 加载态：`runLoading(ms)` 假延迟 | `.progress.on` + 一次网络重试；失败时**保留上一份读数**并挂一句"这一次没取到" | **一致**（比稿子多：真延迟） |

---

## 6 · 三拍验收（点 → 取消 → 再点，每步截图）

`scripts/ws_verify.py` 跑 **45 条**，截图 30 张在 `docs/superpowers/reviews/shots/2026-11-16-ws/`（`results.json` 是机读版）。

| 组 | 验了什么 | 结果 |
|---|---|---|
| ① 五个 chip | 字段（`voteup_count >= 1000` → 16 条）｜关系（3 跳 + 一颗小红心 → 29 条，`展开 182 人 · 区内 4 人`）｜语义（`--statement` 原文）｜或组（两条组内条件 → 谓词里真有 `or`）｜混合（换起点 → 7 行）；**每一条都验了"再点取消 → 回 199"** | 全过 |
| ② 年份分面 | 2023 → 77、2022 → 25（单选不叠加）、再点 → 199 | 全过 |
| ③ 作者分面 | 真名（Denny.W / 孙少军 / …）、点一位 → 10 条、再点 → 199 | 全过 |
| ④ 人模式 | 22 行 `.grow.ppl`；机构/性别/粉丝量级/有内容 四个分面都点得动（22 人 → 0 人 → 复原） | 全过 |
| ⑤ 四视图 | 分布/关系/时间 = 各 1 张 `svg.viz`；表 = 50 行 | 全过 |
| ⑥ 算 | 按作者 22 组｜按月分桶 70 组｜聚类 194 团｜**先在 2023(77) 上分组 → 12 组、和 = 77** | 全过 |
| ⑦ 命令预览 | `.cmdpre` 里是 `mm-relational --workspace … --where …`（分组时是 `mm-agg … --by … --measure …`）；`.planbar` 能展开 | 全过 |
| ⑧ 四个浮层 | 抽屉 / modal / picker / tip：都能开、都能关，Esc 逐层退（tip → picker → modal → drawer） | 全过 |
| 面板开合 | 「查」再点一次能收起、再点回来 | 全过 |
| 样式 | 13.5/21.6、h1 19/600、`.rail-h` 9px+1.26px+大写、`.rhead` 9px 大写、`.rail` 196px、`.qlab.cn` 10.5px、**0 个 `@media`**、**0 处圆角**、`tabular-nums` | 全过 |

**"再点关不掉"的历史问题**：这一轮专门为此改了两处——

1. `paint()` **不可重入**：`replaceChildren` 拆掉焦点输入框时浏览器会同步派发 `blur/change`，处理器再调 `paint()` 会抛「node to be removed is no longer a child」，于是 `state.busy` 停在 1、加载条永远亮着（"点了没反应"的另一种长相）。现在重入直接丢弃。
2. 取数 **同一时刻只跑一条**，且参数没变就不重复发（失焦会重复派发 `change`）；写动作后用 `refresh(true)` 强刷。

---

## 7 · 性能：加一个条件只多一条命令（**关掉缓存量的**）

`scripts/ws_perf.py` 起一个独立进程（`SENTIDB_UI_CACHE_TTL=0`，端口 8099），按**页面真实发的请求**量：

| 场景 | 只请求这几块（`only=`） | 命令条数 | 耗时 |
|---|---|---|---|
| 首屏（整份载荷） | （不给 `only`） | 9 条 | **6.47 s** |
| 改一条字段条件 `voteup>=1000` | `rows` + `select` | **1 条**（`mm-relational`） | **0.27 s**（省 95.8%） |
| 加语义条件 | `rows` | **1 条**（`mm-relational --statement`） | **0.75 s**（省 88.5%） |
| 加关系条件 3 跳 | `rows`（图在同一条路径里展开） | **2 条**（`mm-graph` + `mm-relational`） | **4.74 s**（省 26.8%） |
| 切聚类 | `clusters` | **1 条**（`mm-events`） | **1.04 s**（省 83.9%） |
| 切分组（按作者） | `groups` | **1 条**（`mm-agg`） | **0.57 s**（省 91.1%） |
| 分组 + 年份筛选 | `rows,groups` | **2 条** | **0.82 s**（省 87.4%） |

**做法**：页面把参数和上一次比，只把变了的块写进 `only=`（`partsFor()`），服务端见到 `only`
就只跑那几块的命令（`views.workspace` 的 `want()`）；响应里带 `parts[]`，页面按它**局部合并**
（`merge()`），左栏与页头不会跟着闪。写动作（加/移出）才走整份载荷。

关系条件那 4.74 s 是真代价：谓词里落了 **182 个 `author_id` 字面量**（`author_id in […]`），
`mm-relational` 要按这批键扫一遍；要更快得先在命令侧支持「按键集取行」，那是 CLI 的事。

## 8 · `test_ui`

```
py -3.11 -m pytest tests/test_ui.py -q
54 passed in 165.56s (0:02:45)
```

本轮碰到的两个真实回归（都已修，且是这一轮才暴露的）：

1. `phead()` 用了 `facts.lastChild` —— `tests/js/dom_stub.js` 的 DOM 桩没有这个属性，`test_every_route_renders_without_a_reference_error` 直接报 `Cannot read properties of undefined`。改成显式节点变量 / `children[length-1]`。
2. `shared_columns` 在「空库 + 只要某几块」的分支里没被赋值（`UnboundLocalError`），`test_an_empty_library_is_zero_rows_not_an_error` 抓到的。


---

## 9 · 还差什么（下一轮可继续，不影响这一屏"可点通"）

1. **排序**（`.sorts .sk`）：要 `mm-relational --order`，本屏接口没有 `?order=`，加一个参数即可。
2. **分布视图的聚类地图**（`.clwrap/.clg/.cl-face/.cl-dot/.clpop`）：语义上已由「算·聚类」承担，视图里没重复画。
3. **加东西的三 tab**：缺「搜索」（要一条按正文检索的命令）。
4. **抽屉的投影开关**（`.unproj/.projd`）：投影是写命令。
5. **`.model` 命名 / 导出**：前者没有实体，后者写盘（都在 `disabled[]` 里带原文）。

### 5.8 102 个 `data-act` 逐个对照（稿子 `runAction` 那一支 → 实现 → 差）

> 说明：`一致` = 结构/文案/像素/行为都对得上；`差` 写清差在哪；`不画` = 稿子有这个 act，但它的命令面是写操作或没有实体，所以按钮不出现（原因在 `disabled[]` 里带原文）。

| act | 稿子意图（改哪个 state / 干什么） | 实现 · 差在哪 |
|---|---|---|
| `noop` | 顶栏三个链接，点了不做事 | 不画（顶栏由全站 `app.js` 提供） |
| `view` | `state.view` = table/field/graph/timeline，重画 `.res` | 一致（四视图都能画） |
| `viewoff` | 人模式下 分布/时间 两档灰着（`title` 说原因） | 一致（人模式 `.off` + 同文案） |
| `togglepanel` | `state.panelOpen` 开合 `.qpanel` | 一致（三拍验过） |
| `addmodal` | `state.modal` 开 920×620 浮层 | 一致（两 tab：手填 / 粘一批） |
| `clearsel` | 清空 `state.sel`，批量条消失 | 一致 |
| `zonemenu` | 开「加进区 ▾」`.menu` | 一致（列 `--list` 里别的区） |
| `pickzone` | 把选中的 N 条加进另一个区 | 一致（`mm-ws-add --workspace <别的区> --ids`） |
| `removesel` | 批量移出（真删成员行，要 confirm） | 一致（`mm-ws-remove`，`confirm:true`） |
| `exportsel` | 导出选中 | 不画（`mm-export` 写盘；`disabled.export_selection` 带原文） |
| `namesel` / `namesave` | 「命名」`.menu.pad` + `.tin` | 不画（B-10：没有"选区命名"这个实体） |
| `qmode` | content / people 两套面板 | 一致 |
| `cls` | 多选类 → `--kind a b` | 一致（不许勾空，勾空时命令退 3） |
| `addtab` | 加东西浮层切 tab | 一致（两 tab：手填 / 粘一批） |
| `addfield` | 加一条字段条件（`mkField`） | 一致（列按 tier 分组，类型决定控件） |
| `addrel` | 加一条关系条件（`mkRel`：起点 + 跳数 + 方向） | 一致（起点走 `.pk`；参数一改自动展开，没有单独的"展开"按钮） |
| `addsem` | 加一条语义条件（`mkSem`：文本 + 阈值 + k） | 差：阈值/`取前 k 条` 只显示当前值（`--statement` 不吃阈值） |
| `addhybrid` | 一次插三段（关系/赞/语义）+ `.hybnote` | 差：三段合并成一行（真命令 `mm-hybrid` 只有一条） |
| `oradd` | 建一个或组（至多一个） | 一致 |
| `orfield` / `orrel` / `orsem` | 或组内加 字段/关系/语义 | 差：只给「+ 组内条件」（字段）；关系/语义与多类、语句形态互斥 |
| `delrow` | 删一条条件 | 一致（删了就重取） |
| `delval` | 去掉键集里的一个 chip | 一致 |
| `rowfield` | 换列 → 运算符与取值控件跟着换 | 一致 |
| `rowop` | 换运算符（`in/notin/is/isnot/any/between/dateBetween/before/after`） | 一致（按类型给可用档） |
| `rowv` | 枚举/布尔的取值 | 一致 |
| `rownum` | 数值区间的 a/b 两格 | 一致 |
| `rowdate` | 日期的起止（`→ --since/--until` 的等价物） | 差：落成 `created_at` 的 epoch 半开区间（`--where` 没有 `--since` 位置），`.cnd-note` 已写明 |
| `rowfind` | 打开共用选择器选一批键（作者/问题） | 一致（`.pk` 480×520 + 输入过滤） |
| `rowhops` | 关系行跳数 1–3 | 一致 |
| `rowdir` | 关系行方向 out/in/both | 一致 |
| `relstart` | 换关系起点（`.chip ▾`） | 一致 |
| `rowstart` | 同上（行内起点按钮） | 一致（同一个 `.pk`） |
| `expandrel` | 手动"展开/重新展开" | 差：没有这个按钮（参数变即展开） |
| `semseed` | 语义文本输入 | 一致 |
| `semfrom` | 从区里选一条正文当语义种子 | 差：不画（要一次"取前 N 条标题"的下拉；`questions.rows` 只覆盖问题的标题） |
| `semthr` | 阈值滑杆 ≥0.82 | 差：不画滑杆（`--statement` 的语义是"打分 + TOP n"，改阈值不会改命中集合） |
| `semk` | 取前 k 条 | 差：只读显示（TOP 由 `limit` 决定） |
| `semgap` | `.vecnote` 展开"本区 N 条没有向量" | 差：`.vecnote` 放的是**语句原文**（向量缺口 `semantics` 不给，不编） |
| `setcompute` | none/group/cluster/month | 一致 |
| `groupby` | 分组键 author/year/kind | 一致 |
| `measure` | 度量 avgVote/count/median → `mean:/count/p50:voteup_count` | 一致 |
| `apply` | 应用（`state.applied = state.compute`，dark→lite） | 一致 |
| `togglecmd` | 命令预览开合 + `.cmd.done` | 一致 |
| `copycmd` | 复制命令 + 「已复制」2s | 一致 |
| `toggleplan` | 执行计划 `.planbar ▸/▴` + `.planpre` | 差：只有混合那条有真计划，其余照实说"`--json` 不给计划" |
| `hybridplan` | 混合检索的执行顺序（四档） | 一致（`--order`） |
| `facet` | 左栏三组（kind 多选 / year 单选 / author 多选），再点取消 | 一致（三拍：2023→77、2022→25、取消→199） |
| `pfacet` | 人模式四组（org/gender/tier/content） | 一致（22 人 → 0 人 → 复原） |
| `pgroup` / `pmeasure` | 人模式的分组与度量 | 差：只给四档分组（`按 机构/性别/粉丝量级`），没有度量 select（人的度量只有"人数"） |
| `paddfield` / `paddrel` / `pdelrow` / `prowfield` | 人模式的条件行 | 差：人模式条件行不画（人不是行源，`--workspace` 对 `user` 是空的；四组 `.facet` 已覆盖这四种筛选） |
| `toggle` / `togglegroup` | 人模式分组行的开合 | 差：不画（人表按分面过滤，不分段折叠） |
| `rowsel` | `.cb` 选中一行（`.row.sel` + 批量条） | 一致（`.cb` 点击 `stopPropagation`，**不开抽屉**） |
| `openrow` | 点行开抽屉（`.drawer` + `.row.focus`） | 一致（`.row.focus` 没画：抽屉是并排一节，不是覆盖层） |
| `rowout` | hover 出现的「移出」 | 一致（`mm-ws-remove` 单条） |
| `userout` | 人行的「移出」 | 一致（人行点开人页；移出仍在结果行上） |
| `drill` | 组行的「钻进去」 | 差：点组行开抽屉（结构化读数），不做二次查询 |
| `sort` | 结果排序（`.sorts .sk`） | 差：不接（要 `?order=` 参数，本屏接口没有） |
| `skind` / `smode` | 排序的类/模式 | 差：同上 |
| `clearall` | 空态里的「清除全部条件」 | 一致（清行/或组/混合/年份/作者/簇/地址栏条件） |
| `closedrawer` | 关抽屉 | 一致（`id` 用 `ws-drawer`，避开 `app.js` 的 Esc→`history.back()`） |
| `unproj` / `projd` | 未投影 → 一次投影 | 不画（投影写盘） |
| `drawerremove` | 抽屉里「从区里移出」 | 一致（`mm-ws-remove` + confirm） |
| `drawerzone` | 抽屉里「加进区」 | 差：不画（抽屉只放读数 + 两个动作） |
| `addtype` | 加东西：选手填/搜索/导入 | 差：只剩"手填 / 粘一批"（搜索要一条按正文检索的命令） |
| `smode` | 搜索模式（人/问题） | 差：不画（同上） |
| `skind`（加东西） | 搜索的类 | 差：不画（同上） |
| `addsearch` | 搜索按钮 | 差：不画（同上） |
| `addurladd` / `addurlin` | 粘知乎链接直接加 | 差：不画（要 `mm-import` 抓取=写命令） |
| `addkeyadd` / `addkeyin` | 按主码加 | 一致（这就是"手填"那条：`kind src_id`） |
| `csvopen` / `csvfile` | 读 CSV 文件 | 差：不画（浏览器读文件 + `mm-ws-add --ids` 需要落临时文件，本屏只读不写盘） |
| `addpick` / `addq` / `addall` | 从池子里挑一条/全部加进购物车 | 差：不画（没有购物车那一套） |
| `cartdel` | 购物车里去掉一条 | 差：同上 |
| `addcommit` | 提交购物车 → `mm-ws-add` | 一致（`mm-ws-add --ids`，上限 `BULK_MAX`） |
| `addback` | 回到上一步 | 差：不画（没有多步流程） |
| `addfind` | 在选择器里搜 | 一致（`.pk-q input` 输入过滤） |
| `pkq` | 选择器过滤 | 一致 |
| `pkpick` | 选一行 | 一致 |
| `pkclose` | 关选择器 | 一致（✕ 与 Esc） |
| `pksort` | 选择器按列排序 | 差：不画（排序键只在服务端给的那一列上，没有第二列可排） |
| `pkovl` | 选择器的遮罩（点外面关掉） | 一致（`.pk-overlay` 存在；点遮罩关掉见 §9 待办） |
| `node` / `pnode` | 选择器里的树节点展开 | 差：不画（列表不是树） |
| `overlay` | 浮层遮罩 | 一致 |
| `clclose` | 关簇的浮起标签 `.clpop` | 差：不画（聚类用 `.grow` 列表，没有 `.clpop`） |
| `clsel` / `clonly` / `clconfirm` / `clreject` / `clrecluster` | 簇的选/只看这一团/签字/否掉/重新分团 | 差：只实现「只看这一团」（`src_id in […]`）；签字/否掉是事件层的写操作（`mm-event`） |
| `tl` | 时间线的桶粒度切换 | 差：不画（月桶由「算·按月分桶」决定） |
| `update` | 「N 条可更新」→ `mm-workspace --update --dry-run` | 一致（文案改成「检查更新」，点一次跑 dry-run，不写盘；「N 条」这个数命令面没有） |
| `undo` | 撤销上一步 | 不画（B-11：没有 undo；`mm-ws-remove` 是反向动作） |
| `tip`（`mousemove`） | 悬停浮起 `.tip` | 一致（`data-tip`；移开即收；Esc 先收它） |
