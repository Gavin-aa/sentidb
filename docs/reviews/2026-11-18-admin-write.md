# 2026-11-18 · 管理屏「写库」两组按稿子重做（扩容 = 作业表单 / 处理 = 细节对齐）

工作区 `D:\thinking\数据库`，库 `_scratch/zone500bge/mm`（**BgeEmbedding 语义库**），区 `ws_26d9a236`
（13,910 成员 / 684 answer）。**只改了 `admin.js` + `admin.css`**；`workspace.js` / `views.py` /
`server.py` / `mainlib.js` / `reader.js` / `xio.js` / `cli.py` **一个字没碰**，也没重启 8080
（后端一行没改，不需要重启；期间 8080 一直被别的 agent 重启，我的实测都跑在能连上的那几次上）。

改一处记一行：

1. **先实测 DOM 再改**：`document.querySelector('nav.adminrail div.navitem')` → 点「写库」，
   拿到的是 `.tab` = `扩容 | 处理`，`#crawlForm` = **不存在**，`.receipt` = 1（"扩容在另一个窗口里跑"），
   `.rd3` = 1，批次表空，外加一块灰的 `采集状态（JSON）`。**确认了用户说的"批次监视器"。**
2. **命令面实测**（`python -m sentidb.cli mm-crawl --help`，不是猜）：有 `--start` / `--status` /
   `--stop` / `--retry` / `--from` / `--ids` / `--kind` / `--task` / **`--limit`** / `--allow-stale` /
   `--force` / `--foreground` / `--json` / `--dry-run`。**没有**种子、关注网扩散、跳数、
   全部回答、补抓评论、请求数上限任何一个参数。`mm-batch --help`：`--list/--show/--limit/--state/--json`（只读）。
3. **扩容 · 种子** → 命令面**没有**这个参数（`--start` 只吃 `--ids <文件>`（每行 `kind src_id`）或
   `--from <制品>`，都是已解析的键；"链接 → 对象"在 `scripts/crawl_zhihu.py`）⇒ 输入框 `disabled`，
   `title` 写全原因；`.fhint` 照稿子动态算「0 个种子 · 逗号分隔；链接会先展开成对象」。
4. **扩容 · 手段** → 四个控件全 `disabled` + 逐条 `title`：关注网扩散（无此开关；`mm-graph --hops` 是
   **读**命令，不建批次）、跳数（无 `--hops`）、该问题下全部回答（无此开关，键要自己写全）、
   补抓评论（无此开关，评论要当 `comment` 键单独给）。DOM：`#crawlExpand` `#crawlHops` `#crawlAll` `#crawlCm`。
5. **扩容 · 上限** → 唯一真控件的那个：「最多 ___ 条」= **`--limit N`**（`#crawlLimit`，可输入，缺省 0 =
   不截）；「最多 ___ 次请求」`disabled`，`title` 写「命令面没有 `--max-requests`，请求数跟着条数走」，
   它的值**跟条数同步**（不是另编一个上界）。
6. **扩容 · 预估** → 只保留一条有依据的推算并**标明估算**：「约 N 次请求（估算）」= `--limit` 条数，
   依据是 worker 一条键调一次 `_corpus_fetch_and_ingest`（`mmcmd/crawl.py`）；「展开约 N 人」写 `—`
   （命令面没有种子展开，算不出来）；配额那格给的是**上限** `quota.cmd.per_day` = 500（真载荷），
   `rows` 为空 ⇒ 已用 / 剩余读不到，不编"剩 3,800"。实测打字：`8000` → 预估「约 8,000 次请求（估算）」、
   请求数格变 8000、命令行变 `--limit 8000`；改回 `0` → 全部回到 `—`。
7. **`[启动任务]` = `disabled`**。原因（写进 `title`）：`mm-crawl --start` **在**命令面上（真跑会弹独立
   控制台窗口），但**这一层没有它的出口**——`server.py` 的 `ADMIN_*_ACTIONS` 白名单里没有 crawl-start，
   `POST /api/admin/action` 发不出去，而 `server.py` 这一轮不许我碰。**没有画假按钮**：按钮灰着，同时把
   拼好的 argv 印在表单下面（`mm-crawl --start --ids <文件> --limit N`，带当前条数，可直接粘）。
   （稿子那句底注"这个任务不在命令面上"**今天已不成立**，所以没有照抄它，改为写真实缺口。）
8. **批次监视器往下挪**：`.sec-h`（文字「进行中」）→ 紧跟 `#crawlForm` 的**下一个兄弟**
   （实测 `form.nextElementSibling === sec-h` 为 `true`）；下面是「刷新批次」+ `.rd3` 三格 +
   `完成 0 · 部分完成 0` + 8 列批次表。表单不再被它顶掉位置。
9. **处理 · `.srcrow` 补齐稿子的三颗按钮**（上一轮只有一句提示）：`粘贴名单`（`navigator.clipboard.readText`，
   真读，读进来还要点「预检」）、`选 CSV`（真 `FileReader`，每行第一个逗号/制表符换空格，表头行会被判
   「格式错」——不猜格式）、`从总库结果带过来` = **`disabled`**（缺一份键列表：`/api/admin` 载荷里没有
   跨屏选区）。隐藏 `input#procCsvFile` 也照稿子放上了。
10. **处理 · `.psum` 照稿子重排**：整句裹进一个 `<span>`，行尾补 `.pgo`「选动作 ↓」（`.pgo` 自带
    `margin-left:auto`，所以自己在最右）。实测文案：**「3 条 · 1 条认得 · 1 条已在库 · 1 条格式错」**
    + 「选动作 ↓」，与稿子 `24:1059-1062` 同构；稿子没有的那一格（`N 条被命令拒绝`，`mm-status --ids`
    逐行拒绝时才有）保留在句末，否则总数对不上。
11. **处理 · 预检表逐项对稿子**：列数 **4**、宽度 `#`26px / `你给的`330px / `预检` auto / `可用于`160px
    ——与稿子 `24:1064-1065` 逐格相同；行号两位（`01`…）、`预检` 格是 `.fate` 徽标 + `.fhint2` 说明、
    `可用于` 是 `.abil` 牌。实测三行：`answer 117837575`→已在库（重抓/删除）、`user f3le7w`→认得（收录）、
    坏行→格式错（`—`）。
12. **处理 · 收录卡文案换成稿子的**：「从平台取进来 · 消耗配额 · 慢 · 进「进行中」」（原来是我们自己写的
    "一条一次抓取 · 记进字节账"）。重抓 / 删除两句本来就与稿子逐字相同。
13. **补一条稿子有、`admin.css` 缺的样式** `.abil.on`（`24:279`：`color:var(--ink)` / `border-color:#CFC8BA`），
    行里的「可收录 / 可重抓 / 可删除」牌现在用 `.abil on`。**没发明新样式，是照稿子搬过来的那一条。**
14. **顶栏 `提交 #30` 撤掉**（D-02 显示口径：`docs/superpowers/decisions.md:269-271`「界面上不出现 `#N`，
    一律显示观测时间」）：现在 `.topbar .path` = `· 库的管理 · 观测 2026-11-17 22:33`，
    `span[title]` 里留 `corpus_seq = 30` + 来源 `mm-stats --json → commits[-1].committed_at`。
    实测 `document.body.innerText.includes('提交 #') === false`。稿子的「提交 #N · 最后观测 D」两个读数
    **同一个来源**（`views.admin` 的 `observed_at`），所以合成一个观测时间，不把同一时间写两遍。
15. **撤掉「采集状态（JSON）」那一块**：它的理由来自载荷 `disabled[].crawl_status`，原文是
    「`--status` 没有 `--json`」——**实测已被推翻**：`mm-crawl --status --json` 在有批次时确实回一行 JSON
    （只有 0 批次时回人类文本"这个库还没有批次"，见 `crawl.py::_status`）。理由过期的块不留在屏上，
    批次读数本来就由「进行中」那一节的 `mm-batch --list --json` 给全。**这条要后端改**（见最后一节）。
16. **`node --check admin.js` → 退出码 0**（每轮改完都跑；最终一遍 `exit=0`）。
17. **数据完整性**：开工前 / 收工后各一次 `GET /api/workspace?ws_id=ws_26d9a236&limit=0` →
    `members.total = 13910`、`kinds.answer = 684`、`head = 30`，两次完全一致；`batch.by_state` 仍全 0。
    写库控件**一次都没点第二下**（这一轮只点了「预检」= `mm-status --ids`，只读命令）。
18. **没有触碰的文件**：`workspace.js` / `views.py` / `server.py` / `mainlib.js` / `reader.js` / `xio.js` / `cli.py`。
    改的只有 `src/sentidb/ui/static/screens/admin.js`、`admin.css`，外加这份新报告。

19. **收工前的最后一轮复测**（同一套 DOM 探针，`127.0.0.1:8080` 上真跑）：处理页 `.psum` =
    「2 条 · 1 条认得 · 1 条已在库 · 0 条格式错」+「选动作 ↓」；`.abil.on` = **3**（已在库那行两颗 +
    认得那行一颗）、`.abil.none` = 0；`members.total = 13910` / `kinds.answer = 684` / `head = 30`；
    `document.body.innerText.includes('提交 #') === false`。

## 需要 views.py 加什么（我改不了，列在这里）

1. **`crawl-start` 动作**（`POST /api/admin/action` + `server.py` 的 `ADMIN_WRITE_ACTIONS`）：收
   `{action:"crawl-start", limit:N, confirm:true, lines:[…]}`，把 `lines` 写成临时键文件后调
   `mm-crawl --start --ids <文件> --limit N --store … --app-db …`（`--foreground` 与否由你定：
   不带它就弹独立控制台窗口，正是稿子说的那个）。**加上它，`[启动任务]` 就能从 `disabled` 变成真按钮**，
   前端已经留好位置（`#crawlStart` 一个 `disabled` 属性的事）。
2. **`quota.targets` 进载荷**：`mm-quota --json` 的 `targets[].summary` 里就有「今日次 0/500」，
   现在 `views.admin` 只搬了 `limits`，`rows` 对 admin 是空的 ⇒ 预估行只能说上限、说不了"剩多少"。
3. **`disabled[].crawl_status` 删掉或改写**：理由「`--status` 没有 `--json`」已失效（实测有）。
   若保留，改成真话：「0 批次时 `--status --json` 回人类文本，不解析」。
4. **（可选）`seeds` / `expand` / `hops` / `all_answers` / `comments` / `max_requests` 的后端**：这六个
   现在只有在 `scripts/crawl_zhihu.py` 那一侧才存在。要真做成控件，得先让命令面长出这些开关
   ——在那之前它们只能是 `disabled`，这是命令面的事实，不是页面偷懒。


## 6. 扩容接到真参数

1. **先实测 DOM 再改**（Playwright + Chromium，`127.0.0.1:8080` → `#nav > div` 点「写库」→ 页签「扩容」）：改前七个控件里只有「上限·条数」是亮的，种子 / 请求数 / 关注网扩散 / 跳数 / 全部回答 / 补抓评论 / [启动任务] 全 `disabled`，种子 hint 连 `id` 都没有。
2. **种子 `#crawlSeed`**：去掉 `disabled`，真输入框，`placeholder` 照稿子 = `「内卷」，为什么年轻人越来越「卷」， https://zhihu.com/question/19551119`，`title` 写 `--seed` 的三种形状与「关键词没有搜索 API ⇒ 退 3」；hint 加 `id="crawlSeedHint"`，文案「N 个种子 · 逗号分隔；链接会先展开成对象」（N 随输入实时变）。
3. **上限·请求数 `#crawlReqs`**：去掉 `disabled` → `--max-requests`（真值进 POST 的 `max_requests`；空 = 不带这个参数），`title` 写「候选池截到剩余预算，写进 `batch.params`」。
4. **该问题下全部回答 `#crawlAll`**：去掉 `disabled`，真 checkbox → `--expand-question`（勾了才进 body）。
5. **三格仍 `disabled`，理由换成真话**（`title` 原文）：关注网扩散 = 「底层没有取数端点（`corpus.FETCH_PATHS` 里没有 `follows/`），`--expand-follow` 会退 3。」；跳数 = 「`--hops` 只作用于 `--expand-follow`，而它底层没有端点（同上一格）。」；补抓评论 = 「评论只有分页端点，一页多条不能当行投影入库，`--with-comments` 会退 3。」
6. **[启动任务] 的启用条件** = 种子非空 **且** `--limit > 0`；不满足就 `disabled` + `title` 写缺哪一条，实测两种原文：「还不能启动：种子是空的（至少一个）；上限·条数要 > 0（`--limit 0` = 不截，候选池多大就跑多大）」与只缺条数时的「还不能启动：上限·条数要 > 0（……）」。
7. **第一下只开弹层**（`openCrawlModal` → 稿子的 `.ovl`）：不勾「全部回答」时时测文字 = 「启动扩容 / 这会真抓 **3** 次，占今日配额 **3** 次。/ 候选按 6 个种子展开，`--limit` 截到 3 条——两个上限取小的那个。/ `--max-requests` 8：本次最多发 8 次请求，到数就停。/ 任务在新开的控制台窗口里跑，关掉那个窗口它就会停。/ 今日配额上限 **500** 次命令/日（已用 / 剩余这一层读不到，只给上限）。请求带 confirm；缺了服务端直接拒。」；勾了「全部回答」时第二句换成「勾了「该问题下全部回答」（`--expand-question`）：问题种子先展开成全部回答，实际候选池比 6 个种子大，`--limit` 3 条是硬上限。」（因为展开后候选池比种子数大，页面数不到）——N = `min(种子数, --limit)`，配额是载荷 `quota.cmd.per_day` 的真值 500，不是稿子的 3,800。
8. **第一下确实没发请求**：同一次探针里 `/api/admin/action` 命中 **0** 次，而 `/api/` 命中 2 次（说明监听器是活的）；点弹层「取消」后弹层关、仍然 0 次。
9. **预估行按真参数算**：`展开约 — 人 · 约 8 次请求 · 今日配额上限 500 次命令/日`（8 = 填进 `--max-requests` 的值；不填就是 `—`），并在下面补一句可见的「「展开多少人」算不出来：展开在命令里做，页面拿不到预估值；「约 N 次请求」取 --max-requests（没填就是 —）。」+ `title` 里的同一条依据。
10. **第二下才 POST**：body 只带用户真填 / 真勾的 `{action:"crawl-start", confirm:true, seed, limit[, max_requests][, expand_question]}`（`limit` 发用户填的那个值，**不截成 min**——勾了 `--expand-question` 时候选池比种子数大，拿种子数去截会把问题下的回答砍掉）；`code===0` → 重取 `/api/admin`（批次区）+ 显示「批次 #N 已建」（N 取自命令那一行回执 JSON 的 `batch`，读不到退回批次表最大 id）；`code!==0` → 走 `resultText`，把服务端 `error` / `stderr` **原文**贴在顶部横幅上。**这条只写了代码，没真跑**（点第二下就是写库）。
11. **种子六种形状前端一条都不拦**：`dml9186, /question/123, /people/whoever, /answer/456, zhuanlan.zhihu.com/p/789, /pin/101112` → hint 变「6 个种子」，无校验、无弹窗、输入框原样保留；一句话关键词同样放行（`「内卷」，为什么年轻人越来越「卷」` → 「2 个种子」，因为全角逗号也切——和服务端 `server._seed_tokens` 是同一刀，不是我另立规矩）。
12. **命令行那一份跟着表单同步**：`mm-crawl --start --seed "dml9186,/question/123,…" --limit 3 --max-requests 8 --expand-question --json`（数字走 `String()`，`--limit 3` 不会被 `fmt` 写成 `3,000`）。
13. **`node --check src/sentidb/ui/static/screens/admin.js` → 退出码 0**。
14. **数据完整性**：开工前 / 收工后各一次 `GET /api/workspace?ws_id=ws_26d9a236&limit=0` → `members.total = 13910`、`members.kinds.answer = 684`，两次一致；`/api/admin` 的 `batch` 仍 1 条（`by_state.failed = 1`，就是原来那条）——**没有新批次 ⇒ 写库控件一次都没点第二下**。
15. **只改了一个文件**：`src/sentidb/ui/static/screens/admin.js`；`views.py` / `server.py` / `workspace.js` / `cli.py` / `admin.css` 都没碰，**没加一条新样式**（全用稿子 `24` 已有的 `.form` / `.frow` / `.flab` / `.fval` / `.fopts` / `.ck` / `.ck-in` / `.fcap` / `.estimate` / `.fhint` / `.mnote.wide` / `.startrow` / `.mono`）。
16. **「需要 views.py 加什么」那一段的第 4 条已经过期**：`seeds` / `all_answers` / `max_requests` 三条命令面现在真有（`--seed` / `--expand-question` / `--max-requests`），第 1 条的 `crawl-start` 也真有了；还缺的只有配额 `targets`（预估行至今只能给上限）。


## 7. 扩容接到真参数（第二版）

1. **先实测 DOM 再改**（Playwright + Chromium，`127.0.0.1:8080` → `#nav > div` 点「写库」→ 页签「扩容」）：改前三格 `disabled=true`（关注网扩散 / 跳数 / 补抓评论），改后 `document.querySelector` 实测七个 input 分别是 `crawlSeed`/`crawlLimit`/`crawlReqs`/`crawlExpand`/`crawlAll`/`crawlCm` 全 `disabled=false`，只有 `crawlHops` 在**没勾扩散时** `disabled=true`（联动，不是常灰）。
2. **关注网扩散 `#crawlExpand`** 改成 `crawlToggle` → `state.crawl.expandFollow`；`title` 原文：「mm-crawl --expand-follow：从 `user` 种子沿**出边**扩（`members/{url_token}/followees`，两页/人）。只扩关注、不扩粉丝；每扩一人算一次请求，计入 `--max-requests`。」
3. **跳数 `#crawlHops`** 改成真输入框（1..6，缺省 2）→ `state.crawl.hops`；`disabled` 跟着扩散走；`title` 原文：「mm-crawl --hops N（1..6，缺省 2）：第 1 跳扩种子的关注列表，第 2 跳再扩那些人的。**只在勾了「关注网扩散」时可用**——不勾时这个数没有任何作用（单独给 `--hops` 命令会退 3）。」
4. **补抓评论 `#crawlCm`** 改成 `crawlToggle` → `state.crawl.withComments`；`title` 原文：「mm-crawl --with-comments：每条 `answer` 多抓第 0 页评论（`comment_v5/answers/{id}/root_comment`，一页 20 条）。分页族的产出**按页记账**（`pages=1;comments=N`），零评论也算成功。**只对 `answer` 生效**。」
5. **跳数联动实测两个方向**：勾「关注网扩散」→ `#crawlHops.disabled` 由 `true` 变 `false`；取消勾 → 由 `false` 变回 `true`（填过的值仍留着，实测填 3 后取消再勾回来还是 3）。
6. **命令文本（勾了扩散、跳数缺省 2）**：`mm-crawl --start --seed "dml9186,/people/whoever" --expand-follow --hops 2 --limit 5 --json`；参数顺序照 `mm-crawl --help`（`--seed` → `--expand-follow` → `--hops` → `--expand-question` → `--with-comments` → `--max-requests` → `--limit`）。
7. **POST body（不发送，用文件里同一段源码在 Node 里跑）**：`{"action":"crawl-start","confirm":true,"seed":"dml9186,/question/123,/people/whoever","limit":3,"max_requests":8,"expand_follow":true,"hops":2,"with_comments":true}`；不勾的三条实测不出现 —— `{"action":"crawl-start","confirm":true,"seed":"dml9186","limit":5}`。`hops` 只跟 `expand_follow` 一起带（不勾扩散就不带，免得命令退 3）。
8. **[启动任务] 第一下**：弹层文字 = 「启动扩容 / 这会真抓 3 次，占今日配额 3 次。/ 候选按 6 个种子展开，`--limit` 截到 3 条——两个上限取小的那个。/ 勾了「关注网扩散」（`--expand-follow --hops 3`）：沿出边按跳扩，每扩一人算一次请求，候选池会比上面那个数大得多——3 只是种子数算出来的下界。/ 勾了「补抓评论」（`--with-comments`）：每条 answer 多抓第 0 页评论。/ `--max-requests` 8：本次最多发 8 次请求，到数就停。/ 任务在新开的控制台窗口里跑，关掉那个窗口它就会停。/ 今日配额上限 500 次命令/日（已用 / 剩余这一层读不到，只给上限）。请求带 confirm；缺了服务端直接拒。」
9. **第一下没发请求**：同一次探针里 `/api/admin/action` 命中 **0** 次（`#/admin` 的两次 `/api/` 读请求被记到，说明监听器是活的）；`[启动任务]` 的 `title` 在勾了扩散时会多一句「扩散需要至少一颗 user 种子（url_token 或 /people/ 链接），否则命令退 3。」——只提醒，**不判种子形状**。
10. **caveat 那段整段重写**（旧的「灰着的三格是底层没有端点的三条」是假话，已删）：「七格全是真的（种子 / 上限·条数 / 上限·请求数 / 全部回答 / 关注网扩散 / 跳数 / 补抓评论），对的是 `mm-crawl` 的真参数：…… / `--hops`（1..6，只跟 `--expand-follow` 走）/ `--with-comments`。两件算不出来的照实说：**展开多少人**（扩散 / 翻页在命令里做，页面拿不到预估值）、**今日配额已用 / 剩余**（`mm-quota` 的 `rows` 为空，只给上限）。扩散还要求至少一颗 `user` 种子（`url_token` 或 `/people/` 链接）——种子全是回答 / 文章链接时命令那边会退 3，页面不替你判形状。」
11. **预估行**：勾了扩散后「展开约 **—** 人」仍是 `—`（扩散一跳能扩出几十上百人，页面数不到），`title` 与可见的一句都写明「展开在命令里做，页面拿不到预估值」；「约 N 次请求」= `--max-requests`（实测填 8 → 「约 8 次请求」）。**没给任何看起来像真值的假数字。**
12. **`node --check src/sentidb/ui/static/screens/admin.js` → 退出码 0**（改完复跑仍是 0）。
13. **数据完整性**：开工前 / 收工后各一次 `GET /api/workspace?ws_id=ws_26d9a236&limit=0` → `members.total = 13910`、`members.kinds.answer = 684`，两次一致；`/api/admin` 的批次仍 1 条（`by_state.failed = 1`，就是原来那条）——**没有新批次 ⇒ 写库控件一次都没点第二下**。
14. **只改 `admin.js`**：`workspace.js` / `views.py` / `server.py` / `cli.py` / `corpus.py` / `admin.css` 都没碰；顺带删掉了随之变成死代码的 `crawlCheck()`（恒灰那格已全部改成 `crawlToggle`），样式一条没加。
