# 前端独立审查（`sentidb.ui` + `mm-ui`）

**日期**：2026-11-15
**范围**：`src/sentidb/ui/{__init__,server,views}.py`、`static/{index.html,app.css,app.js}`、`src/sentidb/mmcmd/ui.py`、`tests/test_ui.py`
**方法**：读代码 → `node --check` → 起真服务（`mm-ui --port 8099`，库 `_scratch/front/env2/{store,app.db}`）逐端点 GET/POST → 数字回命令对拍 → 杀服务。**全程只读**：21 次 GET 无写；5 次 POST 全落在**拒绝路径**（跑命令前返回），快照目标目录实测未生成；服务已杀（8099 只剩 `TimeWait`），临时文件已删。

---

## §0 结论先行

| 类 | 数 | 一句话 |
|---|---|---|
| **阻塞** | **5** | B-1 页面**一行 JS 都不执行**；B-2 总库/区**首屏默认就是一条失败查询**；B-3 表格行点击产出 `kind=undefined`；B-4 管理面"陈旧"读错字段；B-5 内容抽屉只拿到 2 列 |
| **应修** | **17** | §2 八条（F-1 / F-2 / F-3 / F-4 / G-1 / G-2 / G-3 / 批量通过无确认）、§3 三条（S-1 / S-2 / S-3）、§5 六条（无效区假装成功、`limit` 静默降级、`error` 字段被丢、`_json_of` 解析失败洞、问题行缺失不说明、截断数当总数） |
| **记录** | **10** | §8 边缘项十条（控制字符、`restore` 死代码、`aria-current`、`.armed` 无样式 …） |

**五条阻塞的编号与一句话**

| # | 一句话 | 位置 |
|---|---|---|
| B-1 | `app.js` 三处未转义双引号 → 整个脚本 `SyntaxError`，十屏全白 | `app.js:285`、`:823`、`:824` |
| B-2 | 首屏查询不给 `--kind` ⇒ 退出码 3；总库页一进去就是红字"查询失败"，区的下拉为空时无法自愈 | `views.py:143-149`、`:233-241`；实测 `/api/mainlib`、`/api/workspace?ws_id=main` |
| B-3 | 人/问题表格行点击用 `row.kind`，而行里没有 `kind` ⇒ 抽屉打开的是 `kind=undefined` | `app.js:535` + `views.py:363-372`、`:426-431` |
| B-4 | 管理面"陈旧分桶"读的是 `statistics`（55 列列统计），真分桶在 `stale` | `views.py:576`、`:611`；`app.js:790-792` |
| B-5 | 内容抽屉用不带 `--select` 的 `--json`，只拿到 `src_id`+`body_text`，没有作者/两个钟/赞数 | `views.py:377-385`；实测 `columns:["src_id","body_text"]` vs `--id` 的 13 列 |

**最严重的一条**：`app.js` 有 3 处未转义的双引号（`:285`、`:823`、`:824`），`node --check` 直接 `SyntaxError`。浏览器 `<script src="/static/app.js">` 整个文件解析失败 ⇒ 页面只剩顶栏、页脚和一句 "每个数字来自一次真实命令"，**所有屏都不渲染**。`tests/test_ui.py` 25 条测试里**没有一条**检查 JS 能否解析（`:153` 只断言 `body` 非空，`/static/app.js` 的 200 与 35832 字节已经够它过关）。

**页面上写死的数字**：**1 个真数字**（`问题平均 1.11 条回答`，两处渲染）+ **6 处写死的命令参数/上限**（50 / 10 / 1000 / 12 / 6）——见 §1。

**"能点但做不到"的按钮**：**3 个**（拍快照、刷新批次、进我的区），另**1 个**能点但结果错（表格行 → 抽屉）。

---

## §1 硬编码

### 1.1 当数据展示的写死数字（唯一真数字）

| 位置 | 代码 | 问题 |
|---|---|---|
| `app.js:608` | `"问题是**容器**（D-04）：完整页。回答默认**不排序**——问题平均 1.11 条回答，"` | **1.11** 写在页面正文里，没有任何命令产出它；换库/换语料后照样写 1.11 |
| `views.py:340` | `"reason": "问题平均 1.11 条回答——赞数排序在真实数据上几乎永远不起作用；"` | 同一数字第二次出现，作为灰按钮的 `title`（会被渲染） |
| `views.py:495` | `# 一个问题平均 1.11 条回答 ⇒ **回答数 = 答主数**` | 注释同源（不渲染，但测试 `tests/test_ui.py:352` 断言 `"1.11" in reason`，把这个写死值**固化成契约**） |

本库真值（`mm-relational --kind answer --json`：4 条 answer / 1 个 question = **4.0**），页面的 1.11 与当前库不符。

### 1.2 写死的命令参数与截断上限（会直接决定页面上的数）

| 位置 | 代码 | 影响 |
|---|---|---|
| `app.js:187` | `limit: "50",` | 总库"本页 N 条"的页大小写死在请求里（`views.py:148` 上限是 200，两处不一致） |
| `app.js:356` | `"加东西 / 移出（批量，一次最多 1000 条）"` | 1000 与 `server.py:227` 一致，但是**页面自报的额度**，不来自任何命令 |
| `app.js:305` / `views.py:256` | `"作者（mm-agg --by author_id --top 10）"` / `"--top", "10"` | 标签里的 10 与代码里的 10 两处手写；`app.js:306` 又 `.slice(0, 10)` 第三次 |
| `app.js:308` | `fmt(artist.author_id).slice(0, 12)` | 作者 id 截到 12 字符（32 位 hex 被截），页面不标注"截断" |
| `views.py:430`、`views.py:484` | `"--limit", "50"` | 人的回答 / 问题的回答**只取 50 条**，而 `app.js:550`、`app.js:614` 把它当总数显示（见 §5.3） |
| `views.py:449` | `for question_id in question_ids[:10]:` | "参与的问题（N 个）"最多 10；`app.js:580` 直接把 `.length` 当总数 |
| `views.py:257-259` | `groups = (author_doc or {}).get("groups")` | `mm-agg --json` 的 `omitted_groups` / `omitted_rows`（真输出里有：`"omitted_groups":0`）**被丢弃**，分面被 `--top 10` 截断而不说 |

### 1.3 写死的列名/列表（不是数字，但同类）

| 位置 | 代码 | 问题 |
|---|---|---|
| `app.js:554`、`app.js:619` | `renderTable(["src_id", "body_text"], data.answers)` | 列名手写；而命令实际返回 `columns` = `src_id,author_id,question_id,body_text,voteup_count`（`--select` 是 `views.py:429` 定的）⇒ 表头出现 **kind / src_id / src_id / body_text**，`kind` 全 `—`、`src_id` 重复、`voteup_count` 丢了 |
| `app.js:222` | `for (const column of ["kind", "src_id"].concat(columns))` | 永远前置 `kind`，但人/问题两页的 rows 里没有 `kind` 键 → 一列全 `—` |
| `app.js:725-726`、`763-764`、`840-841` | `["id","name","role","cmd_today","bytes_today","credential_expires_at"]` 等 | 管理面三张表的列名手写（本库实跑字段名对得上，但换字段就静默 `—`，没有 `columns` 兜底） |
| `views.py:466`、`views.py:498` | `data.tabs = ["写的","关注","参与的问题","事件"]` | 页签名写死（可接受，非数值） |

**对照**：`views.py:141` 的 kind 名单**确实**来自 `mm-info` 的 `live`（无手写常量表），`views.py:234-235` 的缺省 kind 来自 `--members` —— 这两处是干净的，不在此列。

---

## §2 假按钮

### 2.1 **能点但做不到**（更坏的一类）

| # | 位置 | 按钮 | 实测 |
|---|---|---|---|
| F-1 | `server.py:145` `argv = ["mm-snapshot", target, "--store", config.store]` | 管理面「拍快照（mm-snapshot）」`app.js:807` | 命令要 `--out DIR`（位置参数不接受）。实跑 POST `{"action":"snapshot","target":"…","confirm":true}` → `{"code":3,"stderr":"…error: the following arguments are required: --out"}`，**永远失败** |
| F-2 | `app.js:828-829` `el("button",…"刷新批次（mm-batch --list）")` → `act({action:"verify"})` | 管理面 ④「刷新批次」 | **跑的是 `mm-verify`**（`server.py:107-111` 里 `verify`→`mm-verify`），不是 `mm-batch`；`_admin_action` 里根本没有 batch 动作 |
| F-3 | `app.js:89-96` `const workspaceButton = el("button", …)` —— **此后再无 `addEventListener`** | 门口「进我的区」 | 已登录时 `disabled: !workspaceEntry.enabled` 为 false ⇒ **可点、点了什么都不发生**。`app.js` 里 `workspaceButton` 只出现这两次 |
| F-4 | `app.js:527-539` `location.hash = openDrawerLink(row.kind, row.src_id)` | 人页/问题页的表格行 | 两页的 rows 来自 `_as_dicts`（`views.py:363-372`），**没有 `kind` 字段**（真输出：`{"src_id":"1000","author_id":"…","question_id":"3001",…}`）⇒ 点进去是 `#/content/undefined/1000`，抽屉显示 `用法错误：这个库没有 undefined 这一类`（实测 `/api/content?kind=undefined&src_id=1000` 就是这个返回） |

### 2.2 **灰着但其实能做**

| # | 位置 | 按钮 | 证据 |
|---|---|---|---|
| G-1 | `views.py:98`/`128-129` + `app.js:98-103` | 门口「去管理（账号 / 审计 / 配额）」`disabled: true` | `#/admin` **路由存在且能用**：`index.html:21` 顶栏就有「管理」链接，`/api/admin` 实测 `allowed:true`。灰着的原因（`views.py:25`）是"工作区列表与审计仅 admin"，**不是"没有这一屏"** |
| G-2 | `app.js:744-750` `button.disabled = true; button.title = "缺『选中账号』这个状态：表格行还没有选中语义"` | 管理面「停用选中账号 / 启用选中账号」 | 命令有（`mm-account --disable/--enable`）、服务端动作也写好了（`server.py:118-134`，`ADMIN_ACCOUNT_ACTIONS`），表格里**已经有 `name`/`id` 列**。原因指向的是"我们没做选中"，不是命令面缺口（§3 的 15 条硬边界里没有这一条）。连 `tests/test_ui.py` 都没为它辩护 |
| G-3 | `views.py:32-36`（`provenance`）、`:37-40`（`naming`）、`:41-44`（`undo`） | 三个灰按钮「出处」「命名选中」「撤销」 | 硬边界原文要求**拿掉**：B-4「整行拿掉，不是灰着」、B-10「按钮拿掉」、B-11「收条里的撤销改成再移回来」。`views.py:35` 自己的 reason 里就写着"这一行**拿掉**，不灰着"，却仍进 `DISABLED` 被 `app.js:49-61` 渲染成灰按钮 |

### 2.3 动作等级不符（最危险的那个反而没有门）

| 位置 | 代码 | 问题 |
|---|---|---|
| `app.js:858` | `const approve = el("button", { class: "action" }, "批量通过全部待批（--all-pending）");` | ① 总纲 §3.10 明令「`全部通过` 是**描边不是黑底**」——这里是 `class:"action"`（黑底，`app.css:72-77`）；② 同屏 `rebuild` / `compact` / `snapshot` 都套了 `twoStepButton`（`app.js:799-811`），**唯独影响面最大、会真抓 N 次的这条是一次点击直接发**；③ 要求"确认文案要说破：逐条批准和它效果相同，只是不给你逐条看的机会"，页面只有一句"批量审批逐条报结果 + 汇总一行"（`app.js:862-863`）。服务端也没这道门（`server.py:113-116` 不查 `confirm`） |



### 2.4 灰着且原因成立（这部分是对的）

`role_change`（B-13，`mm-account --role` 只配 `--add`，已核）、`last_checkup`（B-14，`mm-verify` 不写审计）、`constant_columns`（B-5，`--defect` 只有三个码，已核）、`cross_workspace_move`、`observed_time`（区锚无只读出口，已核 `mm-workspace --help`）、`workspace_enter`（游客，`views.py:81-82` 用必须登录的命令探）。**B-1/B-2/B-3 确实已补齐**：`--ids`（`cli.py:9919`、`9950`）、`--all-pending`（`cli.py:9996`）、`mm-event --of`（`mmcmd/event_entity.py:352`）都是真参数，`server.py:237`、`:114`、`views.py:390` 用的是真命令——**没有拿假命令充数**。

---

## §3 两处同源失败的地方

| # | 同一事实 | 两处 | 结论 |
|---|---|---|---|
| S-1 | **成员数** | `identity.size`（`mm-workspace --list`，`views.py:274`，渲染在 `app.js:260`）vs `members.total`（`mm-workspace --members`，`views.py:278`，**没人渲染**） | 同一屏两个来源。实测 `ws_id=main`：`size:null` → 页面「成员 —」，而 `--members` 的 `total:0` 就在手上。`views.py:306-307` 的 sources 表还同时列出这两条 |
| S-2 | **陈旧分桶** | `views.py:576` `stalls = (stale or {}).get("statistics")` vs `views.py:639` 自称"`mm-stats --stale --json → statistics（按 30/90/365 天分桶）" | `mm-stats --stale --json` 的真字段是 **`stale`**：`{"bucket_labels":["30 天内",…],"buckets":[…4 桶…],"total":8}`；`statistics` 是**列统计**（`{"columns":[…55 列…]}`）。页面（`app.js:790-792`）`JSON.stringify` 出来是一坨列统计，标签写着"分桶" |
| S-3 | **顶栏 `store` / `head`** | `app.js:896` 统一写两个槽位，但各屏塞的东西不同：`:639` 把"用户 url_token"塞进 `store`、`:650` 塞"问题 3001"、`:886` 塞"管理面"，并把 `head` 一律置 `null` | 同一个位置同一标签（`index.html:13-14` 写的是 `store` / `head`）显示了三种不同事实；总库页有值时切到人页又变空 |
| S-4 | **`head` 的重复展示** | `app.js:75` 门口一格「head」+ 顶栏 `app.js:896` | 两处同源（都读 `mm-info.head`），数一致。**但 D-02 要求这一格应是观测时间**，见 §4 |

---

## §4 `#N` 漏网

**字面量**：`app.js` / `views.py` 里**没有** `#` + 数字的渲染（`grep '#\s*\d'` 只命中 `href="#/…"` 与 CSS 色值）。

**实质漏网**：D-02（`decisions.md:269-277`）要求"版本号不对外，一律用观测时间"。实现里**版本号照样在页面上，观测时间一次都没出现**：

| 位置 | 代码 | 问题 |
|---|---|---|
| `app.js:75` | `cell("head", s.head, "当前提交点（mm-info）")` | 门口第一格显示裸提交号（实测 `8`），无时间 |
| `app.js:896` + `index.html:14` | `metaHead.textContent = fmt(summary.head)` | 顶栏固定一格 `head`，实测 `8` |
| `app.js:938` | `setMeta({store_id:(data.identity||{}).name, head: data.head}, …)` | 区屏把**总库 head** 放顶栏；`views.py:313` 已注明"不是区锚"，但页面没有任何标注 |
| — | 全站 | `mm-stats --json` 的 `commits[].committed_at`（实测 8 条）**从未被读**；区锚本该显示成 `观测于 11-08 14:22`，页面写的是"观测于：无只读出口"（`app.js:270`，这一条本身诚实，但结果是**全系统没有一个观测时间**） |

---

## §5 数据真假

### 5.1 失败显示成什么

| 落点 | 代码 | 行为 |
|---|---|---|
| 命令退出码 | `server.py:46-65` | 正确：`SystemExit` 归一、`main()` 返回值也归一。实测 `mm-info`=0、argparse 错误=3 都对 |
| 参数非法 | `server.py:193-198`、`:246-250` | **静默降级**：`limit=abc` → 50、`limit=-5` → 0，HTTP 200，页面照常（实测两种都 200 且不报错） |
| 区不存在 | `server.py:187-198` + `views.py:225` + `app.js:251` | **假装成功**：`/api/workspace?ws_id=nonexistent` 实测返回 `{"identity":null,"members":{"total":0},"can_write":true}`，200；页面 `const identity = data.identity || {}` 照画成"区 / 成员 — / 0 条"，**没有一句"这个区不存在"** |
| JSON 解析失败 | `views.py:61-72` + `views.py:405-408` + `app.js:468-470` | 有洞：`_json_of` 解析失败只把原文塞进第 3 个返回值，调用方 `error = None if code == 0 else text`。若某命令退出 0 但 stdout 不是 JSON，`row=None` / `error=None` ⇒ 抽屉显示「**这个库里没有这一行（可能已被删除）**」——把解析失败说成"没有" |
| 行不存在 | `views.py:397-408`（content 有 `exists`）vs `views.py:479-492`（question 无） | 不一致：`/api/question?src_id=3001` 实测 `{"question":null,"error":null}`（本库无 question 行）→ 问题页只剩标题和 4 条回答，**不说明"这个题不在库里"**；`content` 屏则会说"没有这一行" |
| 视图写动作失败 | `app.js:389-390` `payload.stdout \|\| payload.stderr \|\| ""` | **丢掉 `payload.error`**：服务端 `server.py:305-306` 把拒绝原因放在 `error` 字段。实测空清单 → `{"error":"…","code":3}`，页面只会显示「有失败（退出码 3）：」后面空白。管理面同一处（`app.js:697`）**有**兜 `result.error`，两处不一致 |

### 5.2 5 个数字实跑对拍

| # | 页面显示 | 页面取的字段 | 直接跑命令 | 结论 |
|---|---|---|---|---|
| 1 | 门口「活行总数 **8**」 | `summary.live_total`（`views.py:97`） | `mm-info --json .live` = `{answer:4,user:4,…}` 求和 = 8 | ✅ |
| 2 | 门口「悬空 / 无向量 / 多版本 **4 / 0 / 0**」 | `info.defects`（`views.py:118`） | `mm-info .defects` = `{dangling:4,multi_version:0,no_vector:0}`；`mm-profile .integrity` 里 `answer.question_id dangling=4` 亦一致 | ✅ |
| 3 | 总库「边 / 节点 **0 / 0**」 | `stats.edges/nodes`（`views.py:172-173`） | `mm-stats --json .edges=0 .nodes=0` | ✅ |
| 4 | 区「成员 **3**」 | `identity.size`（`views.py:274`） | `mm-workspace --list` → `ws_fecd398d size=3`；`--members` `total=3` | ✅（但 `main` 上是 `null` vs `0`，见 S-1） |
| 5 | 管理面「账号 **1** 个」 | `accounts.total`（`views.py:585`） | `mm-account --list --status --json .total=1` | ✅ |
| 6 | 管理面「陈旧：8 个提交点，分桶 `{…55 列…}`」 | `views.py:611` `"buckets": stalls`（= `statistics`） | 真值 `mm-stats --stale --json .stale` = `{bucket_labels:[…4 档…],buckets:[{count:8,…}],total:8}` | ❌ **读错字段**（S-2） |
| 7 | 内容抽屉的列 | `views.py:377-385`（`_row_of` 不带 `--select`） | `mm-relational --json --kind answer --where "src_id == 1000"` 实测 `columns = ["src_id","body_text"]`；而 `mm-relational --kind answer --id 1000`（人读表）给 **13 列**（author_id / question_id / created_at / updated_at / voteup_count / comment_count …） | ❌ 抽屉缺 11 列：**没有作者、没有发布钟、没有赞数**，`12-screen-content-drawer-v3` 的三段式撑不起来 |
| 8 | 问题页「回答（**4** 条，答主 1 人）」 | `answer_count = len(answers)`（`views.py:496`） | `mm-relational --kind answer --where question_id == 3001 --json .readings.matched = 4` | ✅ 本库对；但 >50 条时页面会把 50 当总数（§1.2） |

### 5.3 数字被截断却不标注（同一类问题的第三处）

`app.js:550` `data.tabs[0] + "（" + data.answers.length + " 条回答）"`、`app.js:614` `data.answer_count`、`app.js:580` `data.questions.length` —— 三个数都是**本页行数**（上限 50 / 50 / 10），字段名叫 count。`readings.matched` 就在同一份 `--json` 里而 `views.py:426-431`、`:480-485` 没有取。结果：一个人有 300 条回答，页面写「他写的（50 条回答）」。

---

## §6 交互实测

服务：`PYTHONPATH=src py -3.11 -m sentidb.cli mm-ui --store _scratch/front/env2/store --app-db _scratch/front/env2/app.db --port 8099`（后台起，测完杀；8099 现为 `TimeWait`，无监听）。

| 请求 | 状态码 | 返回片段 |
|---|---|---|
| `GET /` | 200 | `<!DOCTYPE html>…`（1229 B） |
| `GET /static/app.js` | 200 | 35832 B，**含 3 处语法错误**（`node --check` → `SyntaxError: Unexpected identifier '多少条有更新'`，`app.js:285`） |
| `GET /static/app.css` | 200 | 5812 B |
| `GET /api/landing` | 200 | 41787 B；`"anonymous": false`（库里有 alice 的 session） |
| `GET /api/mainlib` | 200 | **`"code": 3`**，`"error": "用法错误：要给 --kind…"`；同时 `kinds:["answer","user"]` 就在同一份 payload 里 |
| `GET /api/admin` | 200 | `"allowed": true`；`accounts.total:1`、`audit.rows[0]` 含 `outcome`/`note`/`affected_rows`（列名对，`app.js:763` 没白写）；`stale.buckets` 是**55 列列统计** |
| `GET /api/content?kind=answer&src_id=1000` | 200 | `"row": {"src_id":"1000","body_text":"正文 0","kind":"answer"}`，`columns:["src_id","body_text"]` |
| `GET /api/person?src_id=000…002` | 200 | `answers:4`（含 `author_id/question_id/voteup_count`）、`questions:[]`、`events:{code:0,events:[]}`；`answers[0]` **无 `kind` 键** |
| `GET /api/question?src_id=3001` | 200 | `"question": null, "error": null, "answer_count": 4, "author_count": 1` |
| `GET /api/workspace?ws_id=main` | 200 | `rows.code:3`（无 kind）；`identity:{name:"主工作区",owner:null,size:null,visibility:null}`；`queries.kinds:[]` ⇒ **下拉是空的，点"查询"再发一次仍然 3** |
| `GET /api/workspace?ws_id=ws_fecd398d` | 200 | `identity.size:3`、`members.total:3`、`rows.matched:3`、`document.columns:["src_id","body_text"]` |
| `GET /api/workspace?ws_id=nonexistent` | **200** | `{"identity":null,"members":{"total":0},"can_write":true}` —— **没有"区不存在"这回事** |
| `GET /api/workspace`（缺 ws_id） | 200 | `{"screen":"workspace","error":"URL 里要有区号：…"}` |
| `GET /api/workspace/ws_fecd398d`（路径式） | **404** | 路由其实是 `?ws_id=`，不是 `/api/workspace/<id>` |
| `GET /api/nosuch` | 404 | `not found` |
| `GET /nope` | 404 | `not found` |
| `GET /static/../server.py` | 404 | 未越权（前缀校验见 §8 边缘项） |
| `POST /api/workspace/action {"action":"add","entries":[]}` | 200 | `{"error":"\u001bntries 要一批 kind src_id（列表）…","code":3}` —— **ESC 控制字符 + 掉字的 "ntries"**（`server.py:226` 源文件里是 `\x1b`），页面还不显示它（§5.1） |
| `POST …/action {"action":"destroy"}` | 200 | `{"error":"不认识的动作：'destroy'（只有 add / remove / check-update）","code":3}`（白名单在 `server.py:202`/`:213-214`，正确） |
| `POST /api/admin/action {"action":"rebuild"}` | 200 | `{"code":3,"stderr":"这是**改盘动作**：请求里要带 confirm…"}` —— 二次确认在服务端成立 |
| `POST … {"action":"snapshot","target":"…","confirm":true}` | 200 | `{"code":3,"stderr":"…required: --out\n用法错误…"}`，目录**未生成**（F-1） |
| `POST … {"action":"account-passwd",…}` | 200 | `{"code":3,"error":"改口令不在页面里做：…是交互式读口令的"}` —— 设计判断正确 |

**起不来的两种错配**（都是好消息）：`mm-ui --store <别的库> --app-db env2/app.db` → 退出 1，`用法错误：alice 的 session 绑的 store 与当前这个不是同一个…`；`--app-db <不存在的路径>` → 退出 1，`用法错误：app.db 不存在…`。**没有把这两种错误拖到页面上**（正因如此 `serve()` 本身不校验 store，`server.py:336-340`）。

---

## §7 与总纲十条规则对照

| 规则 | 成立？ | 证据 |
|---|---|---|
| ① 单击实体 → 抽屉；跳转只从抽屉里发生 | **不成立** | 总库表（`app.js:204`）与区表（`app.js:353`）的行**根本不可点**（没走 `clickableRows`）；人/问题表的行可点但产出的抽屉是坏的（F-4）；「人的抽屉」「问题的抽屉」两屏不存在 |
| ② 容器给页面、末端给抽屉 | **部分** | 人（`#/person`）/问题（`#/question`）有完整页；内容有抽屉（`views.py:395-420`，`full_page` 对末梢为 `None`，D-04 对了）；但问题被做成了整页而**没有抽屉**，人的抽屉缺失，D-04 的两级只落了一级 |
| ③ 抽屉只读、唯一出口「变完整页」 | **成立** | `views.content` 无动作按钮，`app.js:480-486` 只在 `full_page` 非空时画一个链接；`Escape`/✕ 走 `history.back()`（`app.js:460`、`:657`）——深链进入时按 Esc 会退出站点（小代价，未标注） |
| ④ 导入导出跟着对象走 | **不成立** | 全站**没有一处导出**：`grep -i export app.js` 命中 0；`views.py` 也从不调 `mm-export`。导入只有"手贴 kind src_id 文本域"（`app.js:359`），不是「导入名单（粘贴/CSV）+ 逐行预检」 |
| ⑤ 点选实时生效、输入必须提交；执行按钮带命中数 | **半** | 提交语义对（`app.js:176-190` 才发请求）；**按钮不带命中数**（只有"查询"两个字），而 `readings.matched` 现成（`views.py:288`）。"点完数字不许消失"也不成立：结果区整块重绘 |
| ⑥ 做不了的按钮灰着 + 写明原因 | **半** | 灰按钮都有 `title` 且原因多能指到 `B-n`（`views.py:22-58`）；但反向两条：灰着能做的 G-1/G-2、能点做不到的 F-1/F-2/F-3 |
| ⑦ 空态说清是"没有"的哪一种 | **不成立** | 全站只有一句「这个库里没有这一行（可能已被删除）」（`app.js:469`）；`mm-profile --json` 的 `gaps`（本库实测 **29 条**：all_null 15 / single_value 7 / no_rows 4 / dangling_fk 1 / identity_mismatch 1 / no_observation_window 1，整份 JSON 34 KB）在 `/api/landing` 里**原样带着却一处没渲染**；"条件筛掉了"没有「清除全部条件」 |
| ⑧ 同一事实不许两处不同数 | **不成立** | S-1 / S-2 / S-3 |
| ⑨ 每个数字要能回答"凭什么" | **半** | `views.py` 的 `sources` 有 8-9 条映射，但**被当成正文段落铺出来**（`app.js:597-599`、`628-630`、`873-876`，页面上直接读得到 `他写的（回答） ← mm-relational --kind answer …`）；总库/区屏**没有**这些说明；结果头四样只有 2 样（`app.js:199-203` 只有 matched/returned），而 `readings.index`（实测 `"answer:scan"`）、`readings.scanned`（实测 4）就在同一份 payload 里 |
| ⑩ 长任务是进程不是请求 | **记录** | 只有一段静态说明（`views.py:644-646`）说"会弹独立窗口、关掉就停"，没有状态/进度；`mm-crawl` 的 `--json` 缺口（`views.py:514`）如实写在 `ADMIN_DISABLED` |

**十屏覆盖**：有 —— 门口（1）、总库（9，只有数字格，**没有 ① 时间折线/② 洛伦兹/度数分布/③ 84 根条带/完好度矩阵**）、区（3，无身份条的观测时间）、内容抽屉（4，只有 2 列）、人的完整页（6）、问题的完整页（8）、管理面（10，缺删区/删账号/扩容/逐条批准）。缺 —— 选区页（2）、人的抽屉（5）、问题的抽屉（7）。

---

## §8 确认过没问题的方面

1. **`run()` 适配器**（`server.py:46-65`）：`main()` 返回值与 `SystemExit` 两条路都归一，且**不吞其它异常**；实测 `mm-info`=0、argparse 错=3 与命令一致。
2. **命令存在性**：`mm-ws-add --ids`（`cli.py:9919`）、`mm-ws-remove --ids`（`:9950`）、`mm-request --approve --all-pending`（`:9996`）、`mm-event --of`（`mmcmd/event_entity.py:352`）**都是真参数**，没有为补齐 B-1/B-2/B-3 而编命令；`views.py:186-188` 的注释与代码一致。
3. **HTTP 壳**：`/api/nosuch`、`/nope`、`/static/../server.py` 全 404；静态白名单走 `STATIC_DIR`（`server.py:316-327`）；`log_message` 关掉噪声（`:329-331`）。
4. **只读**：本次 21 次 GET 全部未写盘；POST 的 5 条拒绝路径都在跑命令前返回（快照目标目录实测不存在）。`mmcmd/ui.py:47-61` 无审计写入。
5. **真同源的两处**：`defects`（门口与总库都读 `mm-info.defects`，实测都 4/0/0）、`edges/nodes`（都读 `mm-stats`）。
6. **非 admin / 匿名**：`views.py:546-560` 让整屏变成一段说明、`disabled:[]`，不铺灰按钮——设计意图与实现一致。
7. **二次确认**：`app.js:671-690` 的"再点一次"在服务端有对应门（`server.py:136-140`，实测缺 `confirm` → code 3）。
8. **口令**：`server.py:126-131` 明确拒绝在页面里改口令，理由是"会留在进程环境/日志"——正确且实测 code 3。
9. **`_literal`**（`views.py:357-360`）：数字 kind 不加引号、文本 kind 加引号，与 `mm-profile` 的 `identity_mismatch` 缺口（author_id 是 32 位 hex 字符串）相符；实测 `--where author_id == '<32hex>'` 能取到 4 条。

### 边缘项（记录，不阻塞）

- **`views.py:217`（docstring）与 `views.py:286`（注释）里有真控制字符**：源文件是 `给出 \x0crom_time / \to_time` 与 `退到 \total`（`\f`、`\t` 被写成了实际控制字节），文本已残缺（"from_time"→"rom_time"、"total"→"otal"）。`server.py:226` 的 `\x1b` 同源，但那条会显示给用户。
- **`restore` 是死代码且参数错**：`server.py:149-153` `["mm-restore", source, *base]`，而命令要求 `--from`/`--to`（`--help` 实测两个都 required）；`app.js` 里**没有**恢复按钮，所以现在没人触发它。
- **`server.py:92` `ADMIN_READ_ACTIONS` 含 `"stale"`**：动作实现了（`server.py:107-111`），但 `app.js` 无按钮调用；`"restore"` 同理。
- **跨区只读视图的写权限判定**：`views.py:264` `can_write = not anonymous`，**不看 owner**。看别人 shared 的区时"加东西/移出/检查更新"全亮，而 `--update` 仅 owner（`decisions.md:315`）⇒ 点了必被命令拒。
- **`app.js:954-958`** 的 `data-nav` 高亮：`else` 分支是 `!isMainlib && !workspaceMatch`，所以在 `#/admin` / `#/person` / `#/question` 上**「门口」也带 `aria-current`**。
- **`app.js:112`** `table.append(el("thead", {}, ""), head)`：空 `<thead>` + 把 `<tr>` 挂在 `<table>` 直属，结构不合法（门口"各类活行"表）。
- **`app.js:681`** `button.classList.add("armed")`：`app.css` 里**没有 `.armed` 规则**，"再点一次确认"只有文字变化，没有视觉状态。
- **`index.html:28`** 页脚把 `` `mm-* --json` `` 反引号原样显示（Markdown 语法漏到 UI）。
- **`server.py:318`** 用字符串前缀比路径（`str(target).startswith(str(STATIC_DIR.resolve()))`），`ui/staticX/` 这类同级目录会通过检查；现在没有该目录，故实测 404。
- **每屏成本**：`views.person` 一次加载最多 13 条命令（1 + 1 + 1 + `questions[:10]`），`/api/landing` 返回 41 KB（内含整份 `mm-profile`，其中 `answerability`/`integrity` 页面一处没用到），`/api/admin` 8 KB。所有命令走同一把全局锁（`server.py:36`），并发请求串行。

---
---

## §9 复核（2026-11-15，作者修完之后）

**复核对象**：提交 `bb5d181`（`fix(ui): 前端审查的 5 条阻塞 + 1 个写死数字 + 3 个假按钮`，改 6 个文件：`views.py` +163 / `app.js` +86 / `server.py` +34 / `mmcmd/ui.py` +6 / `tests/test_ui.py` +114 / 本文档）。`app.css`、`index.html` **未改**。

**这一轮多了一个手段**（上轮没有）：把 `app.js` 放进 Node 的 `vm` 里，配一个最小 DOM 桩（`createElement`/`append`/`setAttribute`/`classList`/`querySelector("tbody")`/事件表），**用它真跑 `renderLanding` / `renderMainlib` / `renderWorkspace` / `renderPerson` / `renderQuestion` / `renderAdmin` / `loadContent`，载荷是 8099 上真 `/api/*` 返回的 8 份 JSON**。原因：B-1 已经证明"脚本能解析"与"页面能用"是两件事，而这两件之间还有第三层——**脚本能跑，但跑到某一屏中途抛异常 / 把元素画错**。这一层 `node --check` 和 pytest 都看不见（见 §9.1 N-1 的实证）。桩脚本是临时文件，已删。

### 9.0 五条：真修 4（其中 2 条各留一处残留）、半修 1、另有 1 条假修

**一句话**：B-1 / B-3 / B-4 / B-5 的**主诉**都真修了（有实跑证据）；B-2 只修了"有活行的库"，空区首屏仍红字、全空库仍死；另外那三个假按钮里「拍快照」「进我的区」真修、「刷新批次」半修；**但「去管理」是假修**（只改了服务端），并且 B-1+B-2 两个正确的修合起来**触发了一条从未执行过的死分支**（N-1，阻塞级）。

| # | 判定 | 证据（实跑） |
|---|---|---|
| **B-1** 语法 | **真修** | `node --check` exit 0。**破坏性验证**：把 `app.js:304` 的「」改回未转义的 `"`，`pytest -k javascript_parses` → `1 failed`（`assert 1 == 0`）；复原后 → `1 passed`，`SHA256 = 4016F1A9…C5AC` 与改前逐字节一致 |
| **B-2** 首屏 kind | **半修** | 总库：`/api/mainlib` → `query.kind="answer"`、`query.code=0` ✅。区：`main`（0 成员）→ `queries.kinds=["answer","user"]` 非空 ✅，**但 `rows.code` 仍是 3** ⇒ 打开页面第一眼还是红字"查询失败"，要人再点一次「查询」才恢复。**全空库（live 全 0）**：`kinds=[]` → `kind=None` → `code=3`，下拉也空 ⇒ **仍然死**（见 §9.1 N-7） |
| **B-3** 行身份列 | **真修** | DOM 桩：`renderPerson` 后点第一行 → `location.hash = "#/content/answer/1000"`（上轮是 `undefined`）。四处行都带 `kind`：`table`/`person.answers`/`question.answers` 实测 `row.kind` 有值 |
| **B-4** 陈旧分桶 | **真修（数据面）/ 半修（页面口径）** | `/api/admin` → `stale.buckets` 是 **4 个桶**且带 `bucket_labels` ✅。但页面仍 `JSON.stringify(data.stale.buckets)` 原样打印一坨 JSON（`app.js:818-820`，`bucket_labels` 一次没用）；**`views.py:758` 的「每个数字的来源」还写着 `statistics`** ⇒ 页面自己那张来源表在指错的键 |
| **B-5** 抽屉列 | **真修（快乐路径）/ 半修（失败路径）** | `/api/content?kind=answer&src_id=1000` → **13 列**（`src_id…is_collapsed`）✅，DOM 桩里抽屉渲染出 13 个字段。失败路径：注入 `mm-profile` 失败 → 静默退回 `src_id`+`body_text` 两列，`column_source` 已写清"缺省投影（mm-profile 没给出这一类的列）"，**但 `app.js` 从不渲染 `column_source`**（全文件 0 次引用）⇒ `views.py:501` 承诺的"在页面 notes 里说明"不存在 |

### 9.1 新引入 / 新暴露的问题

#### N-1（**阻塞级**）`queryTable is not defined` —— 总库屏渲染到一半抛异常

`app.js:223`：

```js
      app.append(renderTable(queryTable.columns, queryTable.rows));
```

`queryTable` 在**全文件只出现这一次**（`grep` 命中 1 行），既没有 `const/let/var`，也没有全局。DOM 桩实跑：

```
[FAIL] renderMainlib  ReferenceError: queryTable is not defined
mainlib rendered text length=291
mainlib tail: "…匹配 4 条，本页 4 条（mm-relational 的读数）"
```

即：标题、四个数字格、查询面板、"匹配 4 条"都画出来了，**然后中断** → 结果表、"这里做不了的"（6 条灰按钮 + 原因）、`data.errors` 的命令错误行**全部不渲染**。

**为什么以前没炸、现在炸**（这是本次复核最该记的一条因果）：
1. 上轮 `app.js` 有语法错误 ⇒ 整份不执行，这一行是死代码；
2. 修 B-1 ⇒ 脚本真的跑起来；
3. 修 B-2 之前，`query.code` 恒为 3、`data.query.error` 非空 ⇒ `else if (document_)` 永远进不去，这一行仍是死分支；
4. 修 B-2 ⇒ `query.code=0`、`document_` 有值 ⇒ **第一次进入这条分支** ⇒ 命中一直没被执行过的未定义变量。

两个正确的修（B-1、B-2）合起来把一个从未执行过的分支点亮了。`views.py:187` 新增的 `query.table`（正确形状是 `{columns:["kind","src_id","body_text"], rows:[4]}`）**一次都没被读**——本该改的就是这一行，改成 `data.query.table`。

**34 条 UI 测试全绿**（`pytest tests/test_ui.py → 34 passed in 13.02s`）而总库屏是坏的：`test_mainlib_first_load_has_a_kind_and_succeeds`（`tests/test_ui.py:510-515`）断言的是 **payload**，不是**渲染结果**。

#### N-2 身份列被写两遍（`_table()` 与 `renderTable()` 各一次）

`views.py:457` 返回的 columns 已经以 `["kind","src_id"]` 开头：

```python
    return {"columns": ["kind", "src_id"] + [name for name in columns
                                             if name not in ("kind", "src_id")],
```

`app.js:241`/`:248` 又前置一次：`["kind","src_id"].concat(columns)`。DOM 桩实测表头：

| 屏 | 实测表头 | 应有 |
|---|---|---|
| 区（`ws_fecd398d`，3 行） | `kind, src_id, kind, src_id, body_text` | `kind, src_id, body_text` |
| 人（4 行） | `kind, src_id, src_id, body_text` | `kind, src_id, author_id, question_id, body_text, voteup_count` |
| 问题（4 行） | `kind, src_id, src_id, body_text` | 同上 |

人/问题两处的列名仍是硬编码 `["src_id","body_text"]`（`app.js:574`、`:639`），而 `--select` 取的是 5 列（`views.py:545`、`:598`）⇒ 重复一列、丢三列。**点击仍正确**（N-3 修好了数据侧），只是表格读起来是错的。

#### N-3 门口「去管理」是**假修**（G-1 只改了服务端，页面没接线）

`views.py:100-102` 用 admin-only 命令探出 `can_admin`，`entries.admin_surface.enabled = can_admin`、`disabled_keys = [] if can_admin`。但 `app.js:117-121`：

```js
  const adminButton = el("button", {
    class: "entry ghost",
    disabled: true,
    title: (data.disabled.find((item) => item.key === "admin_surface") || {}).reason,
  }, data.entries.admin_surface.label);
```

`disabled: true` **硬编码**，也**没有** `click`/`href`。DOM 桩（本库登录的 alice 就是 admin，载荷 `entries.admin_surface.enabled=true`、`disabled:[]`）：

```
[landing] admin button: found=true disabled=true handlers=0 title=undefined
```

⇒ admin 看到的是一个**灰着、没有原因、点了没反应**的按钮。按 §2⑥，这比修之前更差：修之前至少还有一条 `title` 解释。`#/admin` 路由本身是好的（顶栏 `index.html:21` 能进、`/api/admin` `allowed:true`）。

#### N-4 修 B-2 时新增的重复调用

| 屏 | 现在的命令数 | 重复 |
|---|---|---|
| `/api/landing` | **6** | `mm-workspace --list` 跑**两次**：`_is_anonymous`（`views.py:85`）+ `--list --json`（`views.py:104`） |
| `/api/workspace` | **7** | `mm-info --json` 跑**两次**：`views.py:292`（head）与 `views.py:298`（B-2 的活行兜底）——第二次只为拿 `live` |
| `/api/content` | **3** | 每次开抽屉跑一整份 `mm-profile`（34 KB、55 列）**只为拿一个 kind 的列名**（`views.py:468-473`） |

全部串行在同一把锁上（`server.py:42`）。不影响正确性，但"打开一屏"的成本比上轮高。

#### N-5 `main` 区的「成员」从 `—` 变成了 **0**（S-1 的修法把 null 换成了假 0）

`views.py:313` `"size": len(members)`，而 `mm-workspace --members main` 是被命令**拒绝**的（`/api/workspace?ws_id=main` 的 `errors["mm-workspace --members"]` 原文：`'main' 是**主工作区**（它不入表，就是全库）：没有可列出成员的内容`）。于是页面同时显示：

- 身份条 `成员 0`
- 下面一行 `mm-workspace --members：用法错误：'main' 是主工作区…没有可列出成员的内容`

上轮的 `—`（null）在这里反而更诚实。另外 `views.py:348` 的来源表仍写 `成员数 ← mm-workspace --list --json → items[ws_id].size`，与实现（`len(members)`）不符——**S-1 的"同源"是靠改值改掉的，来源说明没跟着改**。

#### N-6 顶栏标签与内容不符 + 一个恒为「—」的死格

- `index.html:14` 的标签仍是 `head`，但 `setMeta` 现在往里写**观测时间**（`app.js:929`）⇒ 顶栏读作 `head 2026-11-15 14:32`。`index.html` 未改。
- `app.js:78-81` 新增一格「提交点」，值**硬编码** `"—"`，只有 `title` 里有 `head = 8`；而 `cols-4` 的格子里现在是 **5 格**（`活着总数 / 观测于 / 提交点 / 边·节点 / 悬空·无向量·多版本`）⇒ 换行。
- D-02 的 `#N`：可见文字已干净（进步），但提交号进了两处 `title`（`app.js:78`、`:930`）——tooltip 也算界面，若按字面口径执行，这两处也该去掉。

#### N-7 边界：**一个活行都没有的库**，B-2 的修法照样死

B-2 的修法是"缺省取活行里排序后的第一类"（`views.py:166-167`）。全空库时 `live` 全 0 ⇒ `kinds == []` ⇒ `kind` 仍是 `None` ⇒ `mm-relational` 不给 `--kind` ⇒ 退 3，**下拉也是空的、无法自愈**。实测（`tempfile` 里新建空库 + 临时 app.db，跑完即删）：

```
EMPTY STORE mainlib: kinds= []  kind= None  code= 3
EMPTY STORE ws:      kinds= []  rows.code= 3
```

修法方向（不是加常量表）：`live` 为空时**不跑那条查询**，页面直接写清"这个库还是空的：`mm-info` 的 live 全 0，没有可按 kind 取的行"——把"没有数据"和"命令失败"分开，才是 §5① 的空态口径。

### 9.2 反转的那条断言该怎么写

现状（`tests/test_ui.py:353-355`）：

```python
# **不许把"问题平均 1.11 条回答"写进页面**（本库真值是 4.0）：那种数字要按命令算，
assert "1.11" not in disabled["answer_sort"]["reason"], disabled["answer_sort"]
```

三个问题：

1. **它只禁一个字面量**。把假数字换成 `1.12`、`约 1 条`、`11 条回答里有 1 条` 都过；换成 `4.0`（本库真值）也过——但同样是**写死的数**。这正是你担心的"把假数字换成禁止某个数字"，换了一种错。
2. **它只管着一处**。原 bug 的正文在 `app.js:608`（渲染出来的段落），这条断言看的是 `views` 的 `reason`；**没有任何测试读 JS 的文案**，所以 `app.js` 里再写一个 1.11 不会被抓。
3. **它会在真值恰好是 1.11 的库上判红**——那时被测的是"数字碰巧等于 1.11"，不是"数字是算出来的"。测试从此禁止显示真数据。

**该怎么写**（两层，缺一层都会漏）：

```python
import re

NUMERIC_STAT = re.compile(r"\d+\.\d+|\d+\s*%|平均\s*\d")   # 静态文案里不许出现"统计量形状"

def test_disabled_reasons_carry_no_baked_statistics(env):
    """文案里只许有缺口编号与命令名，不许有"算出来的数"。"""
    screens = [views.landing(...), views.mainlib(...), views.workspace(...),
               views.content(...), views.person(...), views.question(...), views.admin(...)]
    for screen in screens:
        for item in screen.get("disabled") or []:
            assert not NUMERIC_STAT.search(item["reason"]), item
```

```python
def test_any_average_on_the_page_equals_the_command(env):
    """要显示统计量，就必须有载荷字段，且该字段 == 同一口径的命令输出。"""
    # 例：若将来页面上真的写了"平均 N 条回答"，它必须来自这里，且与 mm-agg 对拍
    _c, out, _e = server.run(["mm-agg", "--json", *env["base"], "--kind", "answer",
                              "--measure", "count"])           # 或 mm-relational 的 readings
    assert payload["answer_avg"] == pytest.approx(计算值)
```

一句话：**断言"这个数来自命令"，不要断言"页面里没有 1.11"**。再补一条 DOM 桩断言（§9.5），把 JS 正文也纳入"不含 `\d+\.\d+`"的范围，才盖得住 `app.js:608` 那一半。

### 9.3 复扫写死数字（§1 的增删）

**新增的假数据数字：0 个。** `1.11` 的两处渲染面确实删了（`app.js` 正文 + `views.py` 的 `answer_sort.reason`）；`views.py:610` 的**注释**还在（不渲染，可留）。

**仍写死的参数/上限 6 类**（会决定页面上的数，但不来自载荷）：

| 位置 | 值 | 本次修法 | 现状 |
|---|---|---|---|
| `app.js:206` | `limit: "50"` | 说"50 进 `mm-ui --help`" | 只进了 help 文案；JS **仍发字面量 50**，`server.py:38` 的 `DEFAULT_PAGE_LIMIT` 没传给前端 |
| `app.js:324`、`:325` | `--top 10` 标签 + `.slice(0,10)` | 说"10 进 `AUTHOR_FACET_TOP`" | `views.py:21` 有常量了 ✅，但**页面标签里的 10 和 `.slice(0,10)` 是另外两份字面量**，常量变了标签就撒谎 |
| `app.js:376` | `一次最多 1000 条` | 说"1000 改用 `cli.BULK_MAX`" | `server.py:245-246` 确实用了 `cli.BULK_MAX` ✅，但**页面文案仍是 "1000"**，载荷里没有这个数 |
| `views.py:174`、`:272` | `min(int(limit), 200)` | 说"200 进常量" | `server.py:39` 定义了 `MAX_PAGE_LIMIT = 200`，**全文件没人用**（views 仍写死 200） |
| `app.js:190`、`:351` | `placeholder: "例如 voteup_count > 10"` | — | 明写"例如"，属示例可接受 |
| `app.js:380`、`:379` | `"answer 1000"`、`rows: "6"` | — | 示例 / 布局 |

另有一处**新增**的恒空显示值：`app.js:80` 的 `"—"`（见 N-6）。

### 9.4 剩余的"能点但做不到"

| 按钮 | 上轮 | 现在 | 证据 |
|---|---|---|---|
| 拍快照 | 永远 code 3 | **真修** | POST `{"action":"snapshot","target":…,"confirm":true}` → `code:0`，`SNAPSHOT.json` 写出（`server.py:162` 已补 `--out`；`tests/test_ui.py:557-567` 也验了）。**我这次跑出来的那个快照目录已删** |
| 刷新批次 | 跑的是 `mm-verify` | **半修** | 现在跑 `action=batch-list` → `mm-batch --list --json`，实跑 `code:0` ✅。**但界面数字不刷新**：`actionRunner` 只把命令 stdout 写进一行文字，不重取 `/api/admin`；DOM 桩里点它前后都是 `running 0 · interrupted 0 · failed 0`。按钮名承诺的是"刷新" |
| 进我的区 | 无事件 | **真修** | DOM 桩：`links=["#/workspace/ws_fecd398d :: w（3 条）"]`；该目标 `renderWorkspace` 无异常、表 3 行、`rows.code=0`。游客态仍灰着并带原因 ✅ |
| 去管理 | 灰着但路由可用 | **假修** | N-3：页面仍 `disabled:true`、无处理、且**没有原因** |
| 停用/启用账号 | 灰着但命令有 | **真修** | 改成"输入账号名"（`app.js:766-778`）；DOM 桩：`account-target` 存在，空名字点 → `"先填账号名"`，不崩 |
| 重建/压缩/快照的二次确认 | 有 | 仍是隐患 | `.armed` 类在 `app.css` 里**没有规则**（css 本次未改），第一次点击只有文字变化；"点了没反应"的观感不变 |
| `restore` | 死代码 + 参数错 | **未修** | `server.py:170` 仍 `["mm-restore", source, *base]`（命令要 `--from`/`--to`）；仍无按钮，所以没人触发 |
| 表格行 | `kind=undefined` | **真修** | DOM 桩 `#/content/answer/1000` ✅；但总库表因 N-1 整块不渲染，区/人/问题的表头重复（N-2） |

### 9.5 DOM id 对照（第 ⑥ 条）

**`/` 返回的 HTML**：`#app` 是空的（`index.html:25` `<main id="app" aria-live="polite"></main>`），全靠 JS 填 —— 与上轮一致；`app.js` 末尾 `route()`（`:1019`）是唯一入口。

**每个 `getElementById` / `querySelector` 的目标，逐个核**：

| 引用处 | 目标 | 存在？ |
|---|---|---|
| `app.js:12` | `app` | ✅ `index.html:25` |
| `app.js:13-15` | `meta-store` / `meta-head` / `meta-who` | ✅ `index.html:13-15` |
| `app.js:457`、`:677` | `drawer` | ✅ JS 自建（`renderContentDrawer`）；两处都有 null 保护（`if (node)`、`&&`） |
| `app.js:548` | `table.querySelector("tbody")` | ✅ `renderTable` 必先建 `tbody`；且 `if (!body) return table` |
| `app.js:773` | `account-target` | ✅ `app.js:766-767` 自建；DOM 桩实测取到 |
| `app.js:836` | `snapshot-target` | ✅ `app.js:833` 自建；DOM 桩实测取到 |
| `app.js:990` | `querySelectorAll("[data-nav]")` | ✅ 4 条导航（`index.html:18-21`）+ 门口 1 个按钮，空集也安全 |

**结论：没有一个 DOM id 对不上。** 页面炸的原因是**变量**（N-1），不是元素。附带：`index.html` 里 `id="meta"`、`id="footer-source"` 从未被引用（无害）。

**每个路由都有渲染函数**：`#/`→`renderLanding` ✅、`#/mainlib`→`renderMainlib`（**抛 N-1**）、`#/workspace/<id>`→`renderWorkspace` ✅（空区 `main` 也渲染，附错误行）、`#/content/<kind>/<id>`→`renderContentDrawer` ✅（13 字段）、`#/person`→`renderPerson` ✅、`#/question`→`renderQuestion` ✅、`#/admin`→`renderAdmin` ✅。未匹配的 hash（如 `#/nope`）落到 `else` → 静默显示门口（不报错，也不提示路由写错了）。

**老问题仍在**：`aria-current` 在 `#/admin`、`#/person`、`#/question` 上会同时点亮「门口」（`app.js:990-995` 的 `else` 分支）。

### 9.6 缺的那层测试（建议补上，否则 N-1 这类还会再犯）

`tests/test_ui.py` 现在有三层：payload 对拍（✅ 好）、静态文件 >500B（✅）、`node --check`（✅ 但只到"能解析"）。**缺第四层：把 `app.js` 真跑一遍**。零依赖的做法（我这次用的就是它，约 50 行）：

```python
def test_every_screen_renders_without_throwing(env, tmp_path):
    """把 app.js 塞进 node 的 vm + 最小 DOM 桩，对**真载荷**跑每个渲染函数。
    抓的是 node --check 抓不到的那一类：未定义变量、`.value` 取空、表头重复。"""
    payloads = {name: views.X(...) for ...}          # 直接调 views，不起 HTTP
    script = r'''
      ... dom 桩（createElement/append/setAttribute/classList/querySelector）...
      for (const [name, fn] of Object.entries(screens)) {
        app.kids.length = 0;
        try { fn(payloads[name]); } catch (e) { console.log("FAIL " + name + " " + e); process.exit(1); }
      }
    '''
    ...
```

断言三件：① 每个 render 函数都不抛；② `#app` 的文本非空且含该屏的关键词；③ 每张表头**没有重复列名**（`len(h) == len(set(h))`）。这三条一起，N-1 / N-2 都会被挡在合并之前。

### 9.7 复核的干净性声明

- 只读代码；**唯一一次改仓库文件**是为了验证测试会红：`app.js:304` 引号改回未转义 → 跑 1 条测试（红）→ 从备份恢复，`SHA256` 前后一致（`4016F1A9…C5AC`），`git status` 干净。
- 起过一次服务（8099），测完已杀（端口无监听）；抓的 8 份 JSON 与 DOM 桩脚本**全在 `%TEMP%\ui928`，已删**。
- 越界一次并已收拾：一次 `mm-snapshot` 实测时 `%TEMP%` 没被 PowerShell 展开，写出 `仓库根\%TEMP%\ui928snap`，已 `Remove-Item` 并确认仓库根不再有该目录。
- 临时库（`tempfile.mkdtemp()`）里的空库边界测试、`mm-profile` 失败注入，全部在系统临时目录，脚本退出时 `rmtree`。
- 没有跑全量测试；只跑了 `tests/test_ui.py`（34 条，13 秒）。

