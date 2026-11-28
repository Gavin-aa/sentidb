# 界面参照清单 · 数据库类产品的开源实现

**日期**：2026-11-11
**范围**：只做调研。没有写代码，没有改仓库里别的东西。
**判断基准**：`docs/superpowers/handoff/WHAT-IT-IS.md` 与 `docs/superpowers/discussion/2026-11-10-frontend-interaction.md` 里的六条难题（A 多类型结果统一渲染 / B 查询控制台 / C 版本·提交·时间旅行 / D 集合·工作区作为虚拟子集 / E 分面·列表·详情 / F 选择与批量操作）。

---

## 0. 读法（先把口径说清楚，免得后面误读）

**star 数**：2026-11-11 当天用 GitHub REST API 取的（`stargazers_count`），不是估计值。

**License 列**：多数写着「GitHub 标 NOASSERTION」，意思是仓库自带 LICENSE 文件、但 GitHub 的识别器认不出来（常见于附了额外条款或用了非 SPDX 模板）。这类我一律加"须自查"，**没有替它下结论**。

**"3 句值到看哪里"**：每句前面带 〔A〕–〔F〕标记，说明这句对应哪一条难题。三句只覆盖这个项目**最能拿走的**那几条，不是六条都覆盖——六条都强的项目不存在。

**一个必须先说的限制**：下面这些站点从我这边网络**打不开**（DNS/连接失败，不是 404），所以它们的界面我**没有亲眼看到**，只能依据仓库源码结构、官方文档与产品常识判断：`aleph.occrp.org`、`datashare.icij.org`、`icij.org`、`uwazi.io`、`tropy.org`、`calibre-ebook.com`、`docs.neo4j.com`。凡是这类，我在条目里标了 **[正文未验]**，你本地浏览器能不能开请自己试一次——开着就比我说的准，打不开就退回我给的 GitHub 源码路径。

---

## 1. 排序总表（1–18）

排序标准只有一条：**对我们这个产品，拿走它能省下多少返工**。不是流行度，不是完成度。

| # | 名字 | 类 | star | 一句话为什么在这个位置 |
|---|---|---|---|---|
| 1 | OCCRP Aleph | OSINT / 调查 | 2,505 | 唯一一个把"实体 + 集合 + 图 + 时间轴 + 结论卡片"放进同一个工作面的开源产品；"区"的两层结构在它身上已经有雏形 |
| 2 | Zotero | 集合型 | 15,912 | collection 就是虚拟子集，而且它是**多对多 + 带计数 + 移出不删条目**，语义我们几乎可以照抄 |
| 3 | Dolt Workbench | 版本化 | 250 | "你在哪个 ref 上"是**顶栏常驻控件**，不是某页设置；这是 C 那条最难的问题唯一有现成答案的地方 |
| 4 | Datasette | SQL 控制台 | 11,571 | 分面 + 任意 SQL + 命名查询 + 导出，全部挤在一个 URL 里；实现成本最低、可抄度最高 |
| 5 | ICIJ Datashare | OSINT | 779 | 三栏（分面 / 列表 / 预览）+ 命名实体面板 + 底部动作条，是"在大堆文档里划范围"的标准答案 |
| 6 | OpenRefine | 集合型 | 12,096 | facet 被当成"活着的子集"而不是筛子；History 是可命名的步骤链，最接近"第 N 步"的朴素实现 |
| 7 | Directus | 数据库浏览器 | 38,690 | 右侧抽屉详情 + 底部批量条 + AND/OR 条件树 + bookmark，四条正好对上 E/F/D/B |
| 8 | lakeFS | 版本化 | 5,584 | 分支/提交/未提交改动做成三个常驻对象；但 diff 只到"文件"一级，正好反衬我们必须要列级 |
| 9 | Neo4j Browser | 图浏览 | 828 | 一次查询同时给 Graph/Table/Text/Code 四帧；`:param` 是真正的"命名中间结果" |
| 10 | NocoDB | 集合型 | 65,497 | 一份行集切五种视图（Grid/Gallery/Kanban/Calendar/Form），A 那条的最直接实现 |
| 11 | Supabase Studio | 数据库浏览器 | 114,793 | 形状最像我们的控制台；但机制最浅，拿它当"骨架"会缺 C 和 D |
| 12 | Uwazi (HURIDOCS) | 文献 / 档案 | 330 | 实体 + 集合 + 词典分面 + PDF 并排；"研究工具不是运维台"这个姿态它做对了 |
| 13 | Tropy | 文献 / 档案 | 1,170 | Lists（虚拟子集）+ 常驻右侧元数据/笔记面板；专门解决"我的判断放哪" |
| 14 | Rill | 链式 / 探索 | 2,993 | 换 measure/dimension/时间粒度就换看法，不重写查询；"换算法"这一动作的最佳交互 |
| 15 | OpenSearch Dashboards · Discover | 分面 + 结果 | 2,141 | 字段列表即分面 + 常驻命中数 + 右侧 flyout 详情；E 的教科书 |
| 16 | Qdrant Web UI | 向量 | 35,509 | Collection → Points/Search/Query 三页签，向量命中带 score 的最朴素表达 |
| 17 | marimo | 链式 / 笔记本 | 23,510 | 单元格名字就是变量名，下游自动失效；"命名中间结果"在这里是语言默认值 |
| 18 | Calibre | 集合型 | 26,413 | Virtual library = 一条保存的搜索被当成"另一个库"来切换；"区"的交互原型 |

**这批里没有的东西**（这条比表格重要）：没有**任何一个**开源项目同时具备"提交序号 + 虚拟子集 + 多类型结果"。最接近的组合是 **Dolt Workbench（C）+ Zotero（D）+ Datasette（E/B）**——三家拼起来才是我们要的那一个。

---

## 2. 逐条

### 1. OCCRP Aleph

- 仓库：https://github.com/alephdata/aleph
- 文档：https://docs.alephdata.org/ （会 301 到 `docs.aleph.occrp.org`，本机不可达 **[正文未验]**）
- star / 栈 / License：2,505 ／ Python(Flask) + React/TypeScript ／ MIT
- 强项：**D E F A**；弱项：C（完全没有版本概念）

〔D〕它的界面文件里同时存在 `CollectionScreen / EntitySetScreen / EntitySetIndexScreen / ListScreen`（源码：https://github.com/alephdata/aleph/tree/main/ui/src/screens ）——**Collection 是"一堆文档"，EntitySet 是"从这些文档里抽出来的一批实体，被命名并保存下来"**。后者的成员是一份存下来的键列表，不动原数据。这正是"区"的两层：区 ⊃ 保存下来的查询结果。

〔A〕同一个 EntitySet 有两种摊法：`TimelineScreen` 把它摊成时间轴，`DiagramScreen` 把它摊成一张可以拖动的画布，画布上除了实体节点还能插入**一张文字卡片**（写结论）。"看关系"和"记结论"在同一张画布上，不用跳页。

〔E〕实体页（`EntityScreen`）是**整页**不是抽屉，正文区有一栏列出"哪些文档提到它"，点进去落到文档里的高亮位置；同时有 "Expand" 把一度邻居摊开。这是"从形状落到原文"最短的一条路径。

**不要抄它什么**：它没有版本、没有提交、"你在看第几版"这个位置在它的设计里根本不存在——它是"只有现在"的库。别把它的数据模型当成可冻结的样本库；它的价值全在 D/A/E 的形状上。

---

### 2. Zotero

- 仓库：https://github.com/zotero/zotero
- 文档：https://www.zotero.org/support/collections_and_tags （含左栏截图）
- star / 栈 / License：15,912 ／ JavaScript，Electron + SQLite(FTS) ／ AGPL-3.0（官网声明；GitHub 标 NOASSERTION）

〔D〕左栏 collection 树，**每个 collection 名字后面常驻条目数**；一个条目可以同时属于多个 collection（多对多，不是目录）；把条目从一个 collection 移出**不会删条目**；还有一个"Unfiled Items"专门装"还没进任何区"的东西。区成员的语义（加入/移出/多对多/计数/未归档）基本照抄。

〔D〕**Saved Search（智能 collection）= 用查询定义的一个虚拟子集**，成员不落库、每次点开重算。这是"投影"的另一半：Zotero 同时给你"成员是存下来的"和"成员是算出来的"两种区，而我们两种都要（区的成员是存的，区里的视图是算的）。

〔E〕〔F〕右栏是**常驻**信息面板（Info / Tags / Notes / Related 四个页签），中间是列表；多选条目之后**直接拖进左栏某个 collection 就完成"加入"**，不弹任何对话框。加入这个动作不需要一个"添加成员"的页面。

**不要抄它什么**：它的列表是书目标目式的窄列（标题/作者/年份），一屏塞不进我们六类实体的正文；三栏固定布局也没地方放图和时间轴。它证明的是**语义**，不是**版式**。

---

### 3. Dolt Workbench（重点）

- 仓库：https://github.com/dolthub/dolt-workbench
- 截图：https://github.com/dolthub/dolt-workbench/tree/main/images
- 文档：https://docs.dolthub.com/ （`AS OF` 查询：https://docs.dolthub.com/sql-reference/version-control/querying-history ）
- star / 栈 / License：250 ／ TypeScript，Next.js + Electron + Go(GraphQL) ／ Apache-2.0

〔C〕组件目录里有 `DatabaseHeaderAndNav` 和 `FormSelectForRefs`（https://github.com/dolthub/dolt-workbench/tree/main/web/renderer/components ）——**"当前在看哪个分支/哪个提交"是顶栏的一个常驻下拉**，换掉它，下面所有面板（表、diff、SQL 结果）一起跟着变。它是全局状态，不是页面属性。这一条正是我们讨论里"最好的资产被关进了一个页面"的解法。

〔C〕`CommitGraph` + `CommitDiffTable` + `DiffSelector` + `DiffStat`：提交是一条条可点开的行，点开是"这次提交动了哪几张表、加减多少行"；并且任意两个提交之间可以选着比。diff 是**一等页面**，不是弹窗。

〔B〕`SqlEditor` 与 `SqlDataTable` 同屏（上编辑器/下结果），结果表旁边直接挂着"看这张表的 schema / 历史"入口；SQL 里写 `SELECT * FROM t AS OF 'commit'` 就回到那一刻——时间旅行与查询是同一种语言，不是两个功能。

**不要抄它什么**：它是连远端数据库的客户端，连接/克隆/推送/拉取这些词占了半条导航。我们没有远端，照抄会把"库"讲成"服务器"，这是概念污染，不只是多余的按钮。

---

### 4. Datasette

- 仓库：https://github.com/simonw/datasette ／ 在线 demo：https://latest.datasette.io/
- 文档：分面 https://docs.datasette.io/en/stable/facets.html ／ 语句与命名查询 https://docs.datasette.io/en/stable/sql_queries.html
- star / 栈 / License：11,571 ／ Python(ASGI) ／ Apache-2.0

〔E〕任意表/视图/查询页都能加 `?_facet=col`：左栏每个分面项带**计数**，点一下加一个过滤；**URL 就是完整视图状态**（可收藏、可贴给别人、可复现）。"看形状、划范围"在这里的实现成本是零。

〔B〕**Canned queries**：写进配置的命名 SQL，带 `:param` 占位，出现在首页的查询列表里，使用者填参数就跑、不必看 SQL。这是"命名一个查询"最轻的做法（注意：它命名的是一条**语句**，不是一次**结果**——差别见 §3 的说明）。

〔A〕同一个 URL 上并存：结果表格、`?_facet` 分面、`?sql=` 任意语句、以及可折叠的 "View and edit SQL"、外加 `.json/.csv` 同一份结果的导出。语句、结果、形状、导出是同一个东西的四个面。

**不要抄它什么**：它是只读的、没有"保存我的工作"、没有多步组合。它的"URL 即状态"很好，但别当成我们全部的状态模型——我们要记的不只是筛选条件，还有提交序号和区。

---

### 5. ICIJ Datashare

- 仓库：https://github.com/ICIJ/datashare
- 官网：https://datashare.icij.org/ （本机不可达 **[正文未验]**）
- star / 栈 / License：779 ／ Java(Elasticsearch) + Vue ／ AGPL-3.0

〔E〕左中右三栏：左边 filters（分面，每个值带命中数，含文件类型/日期/语言/命名实体），中间文档列表，右边文档预览——**点一条不移出列表**，预览在原位出正文并高亮命中词。

〔A〕文档详情里有一栏 **Named entities**（人名/机构/地点/邮箱/金额…），每个实体可点，点一下就按该实体筛全库。这是"正文 → 实体 → 全库"的三角循环，比我们的"落到原文"多走了一步回去。

〔F〕行首复选框，勾选后浮出动作条（加星、打标签、导出、下载），动作条上只有动作和计数、**不列选中项清单**。它把"选了多少"和"选了哪些"分开了——这一点值得保留，但"换一批命中之后选择还在不在"它没有给出答案，这恰恰是我们要自己定的。

**不要抄它什么**：一条 = 一份文件，没有类型层。它的 "project" 只是给文档分组，没有成员账、没有冻结、没有配额。我们的六类实体它没有对应物。

---

### 6. OpenRefine

- 仓库：https://github.com/OpenRefine/OpenRefine
- 文档：分面 https://openrefine.org/docs/manual/facets ／ 历史与撤销 https://openrefine.org/docs/manual/exploring
- star / 栈 / License：12,096 ／ Java(Jetty) + JS ／ BSD-3-Clause

〔D〕〔E〕左栏 facet **不是筛子，是一个活着的子集**：每个 facet 上写着 `N matching rows`，多个 facet 叠加，随时能一键清空回到全量。"划范围"和"看规模"是同一个动作、同一个数字——我们要的"这个区现在多少条"就该长这样。

〔C〕History 页签把每次操作记成一条**可读的步骤**（"Text transform on 3 cells in column X"），点任意一步就回到那一步的状态，还能 "Extract" 成一串 JSON 让别人重放。这是"你正在看第 N 步"的最朴素实现——没有提交号，但有**有序、可命名、可回跳**的账。

〔F〕All / None / Invert 三个选择动词常驻；批量编辑本身就是一步历史，所以"批量操作"不会脱离账本单独发生。

**不要抄它什么**：它的默认视角是"一格一格改数据"的清洗工具，主按钮是编辑。我们不是改数据——别把"编辑"放成主操作，否则研究者会以为他在改库。

---

### 7. Directus

- 仓库：https://github.com/directus/directus ／ 文档：https://directus.com/docs/
- star / 栈 / License：38,690 ／ TypeScript，Vue3 + Node ／ 仓库自带 LICENSE，GitHub 标 NOASSERTION，**商用前须自查**

〔E〕列表点一行，**右侧滑出 item 抽屉**（不跳页），关掉抽屉后列表的滚动位置、筛选、排序全在。这正是"看一眼原文、关掉、继续扫"需要的姿态——详情是抽屉还是整页，这里给了明确答案：**扫描时用抽屉，深读时才给整页**。

〔F〕多选后底部浮出动作条：`1 item selected` + 批量编辑/删除/导出；跨页选择保留，页头另给一个"全选 N 条"的入口（"这页全选"和"全部匹配全选"是两句话，不是一个复选框）。

〔B〕〔D〕筛选器是 **AND/OR 分组的树**（组里可再嵌套），配好之后可以存成 bookmark 挂在侧栏——一个 bookmark 就是一次"划好的范围"，命名、复用、给别人。

**不要抄它什么**：它的左栏是 schema 目录（collection → 字段 → 关系）。我们的左栏应该是"区里的东西"，不是"库里有哪些表"——这条错了，整个产品就变成运维台。

---

### 8. lakeFS

- 仓库：https://github.com/treeverse/lakeFS
- 文档：提交与合并 https://docs.lakefs.io/quickstart/commit-and-merge/ ／ 分支 https://docs.lakefs.io/quickstart/branch/
- star / 栈 / License：5,584 ／ Go + React ／ Apache-2.0（LICENSE 附额外文本，GitHub 标 NOASSERTION）

〔C〕顶部常驻"仓库 + 分支"选择器，旁边是 **Uncommitted changes 的计数徽标**。"有未提交的改动"是一等对象、一直看得见，不是一个提示条。

〔C〕提交页 = 一次提交的完整 diff（新增/修改/删除各多少对象），并且任意两个提交之间可选着比；提交本身带 message、作者、时间。它把 "compare" 当成主按钮，而不是藏进菜单。

〔D〕**分支是虚拟子集的极端版本**：同一份数据、两个名字、各自可写、只有 merge 才真动数据。这是我们"区平时冻结、只有 update 才跟上"的另一种说法——只是它按写权限切，我们按可见性切。

**不要抄它什么**：它管的是对象存储里的**文件**（路径 + 字节），diff 只能到"这个文件变了"。我们的 diff 必须细到**列**，照抄它的 diff 粒度会丢掉我们最值钱的那部分。

---

### 9. Neo4j Browser

- 仓库：https://github.com/neo4j/neo4j-browser
- 文档：结果帧 https://neo4j.com/docs/browser-manual/current/operations/result-frames/ ／ 手册 https://neo4j.com/docs/browser-manual/current/
- star / 栈 / License：828 ／ TypeScript(React) ／ GPL-3.0

〔A〕一次查询的返回值**同时**给出 Graph / Table / Text / Code 四个 frame，用户自己切；同一份数据不重查就能换形状。这是"多类型结果统一渲染"最省力的答案：不是为每种类型设计一个页面，而是让**一次结果的四种投影**并排存在。

〔B〕`:param name => {...}` 设一个命名参数，之后任何语句里用 `$name` 引用；`:history` 是常驻侧栏，点一条就把它放回编辑器。**"命名中间结果 + 历史即补全"两件事在同一个面板里**。

〔B〕编辑器是多行语句，`Shift+Enter` 只跑**选中的那一段**——选择即作用域。长语句不用拆成多个框。

**不要抄它什么**：它把图当唯一主角，表格是配角。我们有六类实体，图只是其中一种看法；照抄会让"表"永远二等，而研究者大多数时候先看表。

---

### 10. NocoDB

- 仓库：https://github.com/nocodb/nocodb ／ 文档：https://docs.nocodb.com/
- star / 栈 / License：65,497 ／ TypeScript，Vue + NestJS ／ AGPL-3.0（GitHub 标 NOASSERTION）

〔A〕同一批行可以切成 Grid / Gallery / Kanban / Calendar / Form 五种视图，**视图只换渲染器，不复制数据**。我们要的"表格 / 图 / 时间轴 / 簇 / 向量命中"就是同一件事的五种渲染器。

〔D〕视图自带 filter/sort/字段显隐，而"视图"本身是**可命名、可分享、挂在表下面**的对象。这给了我们一个层级答案：区 > 保存的视图 > 临时的筛选。

〔F〕行首复选框 + 表头全选（"本页全选"与"全部匹配全选"两种语义分开），选中后出批量条；行点开是**弹层**（row expand），弹层里能上下翻相邻条——扫描时不必回列表。

**不要抄它什么**：它的视图配置藏在"视图设置"抽屉里，改一个筛选要三步。我们的"划范围"必须是一等公民、常在界面上，不能住进设置。

---

### 11. Supabase Studio

- 仓库：https://github.com/supabase/supabase ／ 文档：https://supabase.com/docs
- star / 栈 / License：114,793 ／ TypeScript，Next.js ／ Apache-2.0

〔E〕Table Editor：点一行，**右侧抽屉**出这条记录的全部列与关联，关掉表格不动。行内直接改单元格、改完即提交，没有"编辑页"。

〔B〕SQL Editor：编辑器与结果同屏；侧栏是**Snippets（可命名、可保存、可共享给同项目其他人的查询）**与 **History（历次执行）**两个列表，写过的语句随时能捡回来。

〔F〕表头常驻 `N rows` + filter/sort 条件条（条件以 chip 形式排开，可逐个删）；选中行后出现批量删除/导出。

**不要抄它什么**：它的左栏是产品模块清单（Auth / Storage / Edge Functions / Realtime…）。我们的左栏绝对不能是模块清单——那正是这次讨论里被点名的病（"侧栏是一份'系统有什么'的目录"）。

---

### 12. Uwazi（HURIDOCS）

- 仓库：https://github.com/huridocs/uwazi ／ 文档：https://uwazi.readthedocs.io/en/latest/
- 官网：https://uwazi.io/ （本机不可达 **[正文未验]**）
- star / 栈 / License：330 ／ TypeScript，React + Node ／ MIT

〔E〕Library 页：左栏是"实体类型 + 词典(thesaurus)分面"，中间是列表/卡片，点开是**整页**实体，页里 PDF 原文与抽取出来的元数据**左右并排**、可跳页对齐。文献综述那种"一边读一边填表"的工作面就是这个。

〔D〕Collections 把实体按主题捆成一层，实体本身不动，一个实体可同时在多个 collection 里。

〔A〕实体页上同时有：元数据表、与其它实体的连接（connections）、附件 PDF、以及"这份文档在库里的其它出现位置"。

**不要抄它什么**：它是给人权组织建档案的，字段是"案件/受害者/地点"这类强 schema，录入是表单驱动。我们的六类是平台实体，抓下来就成型，不要引入表单式录入。

---

### 13. Tropy

- 仓库：https://github.com/tropy/tropy
- 文档：Lists https://docs.tropy.org/in-the-project-view/lists ／ 选择 https://docs.tropy.org/in-the-item-view/selections ／ 笔记 https://docs.tropy.org/in-the-item-view/notes
- star / 栈 / License：1,170 ／ JavaScript，Electron ／ AGPL-3.0（GitHub 标 NOASSERTION）

〔D〕**Lists**：把照片按"我要论证的东西"分组，一张照片可在多个 list，list 只存成员、不复制照片。和"区"同构，而且它的文档专门讲"list 与 tag 什么时候用哪个"——这个区分我们也会遇到（区 vs. 标签）。

〔E〕中间是缩略图网格/列表，**右侧是常驻的 metadata + notes 面板**；选中多张时右侧改的是批量值。详情不是抽屉也不是整页，是**常驻第三栏**——第三种答案。

〔F〕选择是核心动作，官方文档单开一页讲 selections（点选、框选、Shift 连选），选中数常驻可见。

**不要抄它什么**：它是照片档案工具，主视图是缩略图墙。我们的主视图是内容的形状（时间/簇/图），不是图片网格。

---

### 14. Rill

- 仓库：https://github.com/rilldata/rill ／ demo：https://ui.rilldata.com/
- 文档：https://docs.rilldata.com/build/dashboards/
- star / 栈 / License：2,993 ／ Go + Svelte ／ Apache-2.0

〔A〕Explore 页选一个 measure + 一组 dimension，立刻出"时间序列 + 排行榜(leaderboard) + 总计"三块；换 dimension 就换看法，**不写新查询**。这是"换算法"这个动作最好的交互：算法是结果上方的选择器，不是编辑器里的一段文本。

〔B〕〔C〕时间粒度（hour/day/week）是结果上方的下拉；"compare to previous period" 是一个开关，打开后图上直接多一条虚线。改看法不重写语句。

〔D〕保存下来的 explore 视图带 URL，能贴给别人；同一份数据不同人存不同视图。

**不要抄它什么**：它是 BI 的看板思路——数字要大、结论要现成、留给人的动作只有"切换维度"。我们的界面不是给人看结论，是给人改范围；把"仪表盘"当终点会杀死研究。

---

### 15. OpenSearch Dashboards · Discover

- 仓库：https://github.com/opensearch-project/OpenSearch-Dashboards ／ 在线 demo：https://playground.opensearch.org/
- 文档：https://opensearch.org/docs/latest/dashboards/discover/index-discover/
- star / 栈 / License：2,141 ／ TypeScript，React + EUI ／ Apache-2.0

〔E〕左栏是**字段列表**，每个字段展开就是该字段的 top-5 值 + 占比条，点一下即过滤。"分面"和"字段字典"在这里是同一个东西——我们"看形状"要的正是这个：不是先知道要筛什么，而是先看见有什么。

〔E〕顶部常驻 `N hits` + 时间范围选择器；中间是可选列的表格；点一行从**右侧滑出 doc 详情（flyout）**，不离开结果页。抽屉（drawer）与浮层（flyout）的差别就在这里：flyout 不挤压结果宽度。

〔B〕〔D〕查询栏 + 保存的 search（Saved search 是命名对象、可分享），手写 KQL 与点选字段并存——两种人用同一条路径。

**不要抄它什么**：它是日志检索，一条 = 一条压平的 JSON 文档，时间是唯一主轴。我们六类实体不能塌成扁文档，否则"回答属于哪个问题""评论属于哪条回答"这些结构就没了。

---

### 16. Qdrant Web UI

- 仓库：https://github.com/qdrant/qdrant ／ 在线 demo：https://ui.qdrant.tech/
- 文档：https://qdrant.tech/documentation/web-ui/
- star / 栈 / License：35,509 ／ Rust + React ／ Apache-2.0

〔A〕Collection 页三个页签 Points / Search / Query：同一批点，一边是带 payload 的表格，一边是"给一段文本或一个点 id 找最近的 k 个"，每条命中带 **score**。向量命中要有分数，这是硬要求。

〔E〕〔F〕Points 页支持 filter 表达式（must / should / must_not），过滤后仍显示总数；行可勾选做删除/导出。

〔B〕Query 页可以在"用向量查"与"用 id 查"之间切，参数（limit、score_threshold）就在结果上方。

**不要抄它什么**：它是向量库的运维面板，HNSW 的 `m` / `ef_construct` 这类索引参数摆在最前面。我们的向量只是六类实体的一条属性，调参不该出现在研究者的主界面。

---

### 17. marimo

- 仓库：https://github.com/marimo-team/marimo ／ 官网：https://marimo.io/ ／ 文档：https://docs.marimo.io/
- star / 栈 / License：23,510 ／ Python + TypeScript ／ Apache-2.0

〔B〕单元格的"名字"就是它定义的变量，别的单元格直接引用这个变量名。**"给中间结果起名字再引用"不是功能，是语言默认**——这提醒我们：命名中间结果如果不能像变量一样随手可用，做成一个"保存"按钮是没用的。

〔B〕依赖图：改一个单元格，所有下游失效重算；界面上永远能看出"这个数字依赖哪几个格子"。

〔C〕整个 notebook 是一个 `.py` 纯文本文件，可 diff、可版本控制。状态在文件里，不在内核里。

**不要抄它什么**：它要装包、要跑内核、是 Python 环境。我们的"链"必须是库里的查询，不是代码——照抄会变成"给研究者一个 IDE"，那是另一个产品。

---

### 18. Calibre

- 仓库：https://github.com/kovidgoyal/calibre
- 文档：Virtual libraries https://manual.calibre-ebook.com/virtual_libraries.html
- star / 栈 / License：26,413 ／ Python + Qt ／ GPL-3.0

〔D〕**Virtual library = 一条保存下来的搜索，被当成"另一个书库"来用**：顶部下拉切换，切进去之后所有列表、计数、搜索都只在这个子集里；退出就回全库。这是"区"最完整的交互原型——区不是过滤器，是**你走进的另一个库**。（这一条和我们讨论里"进房间"的比喻对得上。）

〔E〕左栏 Tag browser（作者/标签/系列/评分，每项带数量），中间书目列表，右侧详情面板。

〔F〕多选后右键批量改元数据，作用范围就是"当前虚拟库里可见的选中项"。

**不要抄它什么**：它的虚拟库只是"同一个人的同一个库"的过滤，**没有权限、没有成员账、没有配额**。我们比它多出来的正是这三样，而这三样恰恰不能从它这里学。

---

## 3. 三组"最值得直接照着做"

### 3.1 最值得直接照着做我们"区"页面的 3 个

1. **Zotero** —— 拿它的**成员语义**：多对多、带计数、移出不删、Unfiled 兜底、拖入即加入。这五条定完，"区"的数据模型就不用再讨论了。
2. **Calibre** —— 拿它的**切换姿态**：区不是"筛选后的列表"，是"走进去的另一个库"，顶栏一个下拉进出。这一条决定用户心里"我在里面还是外面"。
3. **OCCRP Aleph** —— 拿它的**两层结构与两种摊法**：Collection（一堆文档）⊃ EntitySet（一批命名的实体），而 EntitySet 能摊成时间轴也能摊成画布（`TimelineScreen` / `DiagramScreen`）。"区里有形状"这件事它有现成答案。

> 第四个（如果只多要一个）：**ICIJ Datashare** 的动作条——勾选之后底部浮出的那条，把"选了多少"和"能做什么"压在一行里。

### 3.2 最值得直接照着做"查询控制台"的 3 个

1. **Datasette** —— 拿它的**一页四态**：结果 / 分面 / 任意语句 / 导出，同一个 URL 上互相可逆。实现最便宜，收益最直接。
2. **Dolt Workbench** —— 拿它的**三件套布局**：顶栏 ref 选择器 + 上编辑器下结果 + 结果旁挂"这张表的历史"。控制台必须知道自己站在哪个提交上。
3. **Neo4j Browser** —— 拿它的**两件机制**：一果四帧（Graph/Table/Text/Code 并排切换）+ `:param` 命名参数与 `:history` 常驻侧栏。"命名中间结果"离我们最近的开源实现就在这里。

> 第四个：**Supabase Studio** —— 形状最像（编辑器/结果/History/Snippets 四个都在），但机制最浅；适合当版式参考，不适合当机制参考。
> 另注：**marimo** 只在"命名"这一点上值得偷（名字即变量、下游自动失效），整体不要学。

### 3.3 最值得看"版本 / 时间旅行"的 2 个

1. **Dolt Workbench** —— "你在哪个 ref"是顶栏常驻控件；提交是列表、diff 是一等页面；`AS OF` 让时间旅行变成语句的一部分。这是唯一一个把这三件事都做全了的开源界面。
2. **lakeFS** —— "未提交改动"是常驻徽标、分支是常驻下拉、任意两提交可比。它教的是**把版本状态做成常驻物**，而不是一个"历史"页。

> 反例价值：lakeFS 的 diff 只到文件级——正好用来反推我们必须要列级 diff（"哪个实体的哪一列从 A 变成 B"）。

---

## 4. 没进前 18 的（你点名过的都在这里，附我查到的数）

| 名字 | star | 为什么没进前 18 | 还值不值得看 |
|---|---|---|---|
| Prisma Studio（`prisma/prisma`，仓库现名 `prisma/orm`） | 47,663 / Apache-2.0 | 只有"表 + 行编辑器"，没有分面、没有历史、没有集合 | 半小时看完，用来确认"最简"长什么样 |
| Baserow | 6,316（主仓在 GitLab） | 与 NocoDB 同型但更弱，重复 | 不必看 |
| Beekeeper Studio | 23,873 | 桌面 SQL 客户端，编辑器/结果/结构三栏做得干净，但无版本、无集合 | 想看"干净的 SQL 客户端"可看 |
| DBeaver | 52,395 / Apache-2.0 | 功能过载（ER 图、数据传输、驱动管理），是"什么都有的运维台"的典型 | 当反面参照：我们的"不要变成什么" |
| Hasura Console | 32,127 / Apache-2.0 | GraphQL 时代的控制台，语句是构造出来的不是写出来的 | 只看它的"权限预览"页 |
| Metabase / Redash / SQLPad | 50,272 / 28,878 / 5,179 | 都是 BI 或"保存查询+图表"，与 Datasette、Rill 重叠且更重 | 想抄"命名查询列表"可看 Redash |
| JupyterLab | 15,397 | 单元格 + 输出，但中间结果没有"名字"这个概念（靠变量，且状态在内核里） | 与 marimo 二选一，选 marimo |
| TerminusDB | 3,474 / Apache-2.0 | 有 dashboard 与 WOQL 时间旅行，但界面成熟度低、文档分散 | C 类想再看一家时看 |
| Attu（Milvus 控制台，`zilliztech/attu`） | 3,234 | 与 Qdrant Web UI 同型，且偏运维 | 不必看 |
| Cytoscape.js / Gephi / Graphistry | 11,281 / 6,700 / 2,580 | 是图**库**与图**分析**，不是"浏览+划范围"的产品界面 | 需要做图渲染时再看 |
| Weaviate / Milvus / Chroma | 16,943 / 46,638 / 29,671 | 控制台在云上（闭源）或没有独立 Web UI | 不必看 |
| Neo4j Bloom / Linkurious / Maltego / Postico / DataGrip / Airtable / Notion | — | **闭源**，看不到实现，只能看成品 | Maltego 的"实体+关系+结论卡片"布局值得单独找视频看一次 |

---

## 5. URL 速查（全部实测，标了可达性）

| 用途 | URL | 2026-11-11 实测 |
|---|---|---|
| Aleph 源码/界面文件清单 | https://github.com/alephdata/aleph/tree/main/ui/src/screens | 200 |
| Aleph 文档 | https://docs.alephdata.org/ | 301 → `docs.aleph.occrp.org`，本机不可达 |
| Zotero collection 文档（带截图） | https://www.zotero.org/support/collections_and_tags | 200 |
| Dolt Workbench 截图目录 | https://github.com/dolthub/dolt-workbench/tree/main/images | 200 |
| Dolt Workbench 组件清单 | https://github.com/dolthub/dolt-workbench/tree/main/web/renderer/components | 200 |
| Dolt `AS OF` 查询 | https://docs.dolthub.com/sql-reference/version-control/querying-history | 200 |
| Datasette 在线 demo | https://latest.datasette.io/ | 200 |
| Datasette 分面 / 命名查询 | https://docs.datasette.io/en/stable/facets.html ｜ https://docs.datasette.io/en/stable/sql_queries.html | 200 / 200 |
| OpenRefine 分面 / 历史 | https://openrefine.org/docs/manual/facets ｜ https://openrefine.org/docs/manual/exploring | 200 / 200 |
| Directus 文档 | https://directus.com/docs/ | 200（`docs.directus.io` 会跳到这里） |
| NocoDB 文档 | https://docs.nocodb.com/ | 200 |
| Supabase 文档 | https://supabase.com/docs | 200 |
| lakeFS 提交与合并 / 分支 | https://docs.lakefs.io/quickstart/commit-and-merge/ ｜ https://docs.lakefs.io/quickstart/branch/ | 200 / 200 |
| Neo4j Browser 结果帧 | https://neo4j.com/docs/browser-manual/current/operations/result-frames/ | 200 |
| Uwazi 文档 | https://uwazi.readthedocs.io/en/latest/ | 200（官网 `uwazi.io` 本机不可达） |
| Tropy Lists / Selections / Notes | https://docs.tropy.org/in-the-project-view/lists ｜ https://docs.tropy.org/in-the-item-view/selections ｜ https://docs.tropy.org/in-the-item-view/notes | 200 / 200 / 200 |
| Qdrant Web UI demo | https://ui.qdrant.tech/ | 200 |
| Qdrant Web UI 文档 | https://qdrant.tech/documentation/web-ui/ | 200 |
| Rill 本地 demo | https://ui.rilldata.com/ | 200 |
| OpenSearch Discover 文档 / Playground | https://opensearch.org/docs/latest/dashboards/discover/index-discover/ ｜ https://playground.opensearch.org/ | 200 / 200 |
| marimo 文档 | https://docs.marimo.io/ | 200 |
| Calibre 虚拟库文档 | https://manual.calibre-ebook.com/virtual_libraries.html | 200 |

---

## 6. 一句话

我们真正缺的不是"更好看的表格"，是**一个能同时说出"这是哪个区、在第几版、由哪条语句算出来的结果"的位置**——这四样没有一家全给，但 Aleph 给了"区+形状"、Zotero 给了"区的成员语义"、Dolt Workbench 给了"第几版"、Datasette 给了"语句即视图"。抄的时候按这四块分头抄，别指望抄一家。
