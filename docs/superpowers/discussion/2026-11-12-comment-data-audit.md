# 评论数据核查：这 0 行是哪一种 0

**日期**：2026-11-12
**性质**：只读事实核查。**没有改任何代码、没有删任何文件、没有写任何库**（见 §E 手段说明）。
**问题**：`_scratch/bge/mm` 里 `comment` 是 0 行，`docs/superpowers/handoff/WHAT-IT-IS.md:44` 也写"零条评论"。这 0 行是「平台上没有 / 没去抓」，还是「抓了但装载器没写进去」？
**输入**：`scripts/crawl_zhihu.py`、`src/sentidb/relational/{loader,schema}.py`、`src/sentidb/{corpus,identity}.py`、`data/crawl/raw`（71,812 份录制）、`data/relational.db`、`_scratch/**` 的各个 store。

---

## 0. 结论先行（四行）

1. **爬虫支持抓评论**：支持——`comment_v5/answers/{aid}/root_comment` 端点在 `scripts/crawl_zhihu.py:155-158`，落盘成 `<answer_id>__answer_comments_p<页>.json`（`task_key` `:216-217` + 写盘 `:818`）。
2. **录制里抓过**：抓过——`data/crawl/raw` 里 `answer_comments` 类录制 **12,252 份**（占 71,812 的 17.1%，覆盖 12,128 条回答）；抽 40 份（等间隔）共 128 条评论，按此**外推约 3.9 万条**原始评论对象。
3. **装载器能装**：能——`relational/loader.py:318-356`（`_load_comments`，SQL 路径，`:1470` 调用）与 `:1178-1213`（`_mm_comments`，多模型路径，`:1283` 调用、`:1310-1312` 落 `comment` 实体），9 列逐列有取值代码；**实测已装进两处**（37,236 行，见 C）。
4. **真库 0 行的原因**：`_scratch/bge/mm` 只用 `_scratch/dbgraw/` 的 **324 份录制**（占 71,812 的 **0.45%**）建库，那批录制里**没有一份 `answer_comments`** ⇒ `glob("*__answer_comments_p*.json")` 零命中 ⇒ `comment` 0 行。**既不是平台没有，也不是装载器漏；是那份库的输入切片里没有评论录制。**

---

## A. 爬虫支不支持抓评论 —— 支持，且是"根端点"的一等公民

### A.1 端点与参数

| 项 | 值 | 出处 |
|---|---|---|
| kind | `answer_comments` | `scripts/crawl_zhihu.py:155`、`:163`（`COMMENT_ARRAY_KINDS = {"answer_comments"}`） |
| 端点 | `/api/v4/comment_v5/answers/{aid}/root_comment?order_by=score&limit=20&offset=` | `scripts/crawl_zhihu.py:155-158`（`ROOT_SPEC`）；`BASE = "https://www.zhihu.com/api/v4"` 在 `:79` |
| 页数上限 | `MAX_ROOT_PAGES = 8`（兜底；真判据是响应里的 `paging.is_end`） | `:133`、`:147`/`:156` |
| 首屏 `offset` 怪癖 | 第 0 页必须传**空串**（`offset=`），`offset=0` 实测返回 0 条 | `:806-810` |
| 续页 | 用 `paging.next` 的**完整 URL**（里面带游标），不是 `offset=20*page` | `:798-802` |

### A.2 什么时候排评论

- 每条**回答**入队一个 `answer_comments` 任务：`discover_root_edges` 里 `if aid and args.comments and depth < args.max_depth:` → `enqueue_answer_comments(...)`，`scripts/crawl_zhihu.py:623-624`。
- 评论响应的 `data[]` 里每条评论的**作者**会被当成新用户入队（扩散边）：`:628-629`。
- `--comments` **默认 True**（`:1004`），`--no-comments` 才关（`:1007`）。`--max-depth` **默认 1**（`:1011`）⇒ 评论只在"种子那圈及 depth 0 的回答"上排。
- 另有离线补排：`backfill_answer_comments()`（`:927-960`，`--enqueue-comments` `:1032-1033`）从**已落盘的回答文件**补排评论任务，不发网络请求 —— 这条解释了为什么 12,128 条回答有评论录制，而库里只有 8,410 条回答。

### A.3 抓到的东西存到哪个文件名

- 文件名 = `task_key(root_id, kind, page)` = `f"{root_id}__{kind}_p{page}"`（`:216-217`），写盘 `(RAW / f"{key}.json").write_bytes(body)`（`:818`），`RAW = data/crawl/raw`（`:75-76`）。
- 所以评论录制的名字是 **`<answer_id>__answer_comments_p<页>.json`** —— 实体类型在第二段，回答 id 在**文件名**里（响应体里没有"我在哪条回答下"这个字段，`loader.py:1184-1185` 专门写了这件事）。

### A.4 边界（必须说清，不是 bug）

- **只有"回答下的根评论"**：`ROOT_SPEC` 里只有 `question_answers` 与 `answer_comments` 两项（`:140-158`）⇒ **文章评论、想法评论从未抓过**。这是数据的边界。
- **子评论（回复）没展开**：响应里带 `child_comments` / `child_comment_count`（`:152-154` 自己写了"这轮先不用"）；装载器只读顶层 `data[]`（`loader.py:340`、`:1197`）⇒ 库里只有根评论，`child_comment_count` 是"有几条回复"的计数，回复本身不在库里。
- **`is_end` 之外还有一次翻页**：12,252 份里有 124 份是 `_p1`（见 §B.2），即 124 条回答翻到了第二页。

---

## B. 录制里到底有没有评论 —— 有，12,252 份

### B.1 命名规则（先定规则，再统计）

`<root_id>__<kind>_p<页>.json`，由 `task_key()` 生成（`scripts/crawl_zhihu.py:216-217`）。**实体类型 = `__` 与 `_p<数字>` 之间那一段**。

全量核对：71,812 份 `.json`，**71,812 份全部匹配** `^[0-9a-f]+__[A-Za-z0-9_]+_p\d+\.json$`，**0 份不匹配** ⇒ 可以放心用文件名做类型统计（这是**全量**统计，不是抽样）。

### B.2 按文件名模式的类型直方图（全量，71,812 份）

| kind（文件名第二段） | 份数 | 占比 |
|---|---|---|
| `profile` | 33,425 | 46.5% |
| **`answer_comments`** | **12,252** | **17.1%** |
| `answer_detail` | 8,421 | 11.7% |
| `followees` | 5,062 | 7.0% |
| `followers` | 5,060 | 7.0% |
| `articles` | 2,531 | 3.5% |
| `pins` | 2,531 | 3.5% |
| `answers` | 2,530 | 3.5% |
| 合计 | 71,812 | 100% |

`answer_comments` 明细：**`_p0` 12,128 份 + `_p1` 124 份**；**去重后覆盖 12,128 条回答**；合计 **119.9 MB**；**0 份零字节**；修改时间 **2026-10-02 16:23:24 → 2026-10-03 16:31:38**（比 `_scratch/bge/mm` 的建库时间 2026-11-08 09:46 **早一个多月** ⇒ "建库时录制还不存在"这个解释不成立）。

体积分布（说明有一半是空页）：`<2KB` **5,493**、`2–5KB` 1,166、`5–20KB` 2,832、`20–100KB` 2,761、`≥100KB` 0；中位数 3,706 B。空评论页确实是 ~1.5 KB 的骨架 JSON（见 B.3 抽样）。

### B.3 抽样确认内容（抽了 **45 份**，两步）

**第一步：5 份确定性抽样**（首份、中位、末份、按体积的 1/4 与 3/4 分位）：

| 文件 | 体积 | `data` 条数 | 首个 item 的键 |
|---|---|---|---|
| `1000002183__answer_comments_p0.json` | 7,725 B | 3 | `_`, `author`, `child_comment_count`, `child_comments`, `collapsed`, `content`, `created_time`, `dislike_count`, `id`, `is_author`, `like_count`, … |
| `2078699414508532564__answer_comments_p0.json` | 6,980 B | 1 | 同上 |
| `996417132__answer_comments_p0.json` | 1,504 B | **0** | （空 `data`，骨架页） |
| `2070498075307684655__answer_comments_p0.json` | 1,521 B | **0** | （空 `data`，骨架页） |
| `2066562051019894883__answer_comments_p0.json` | 17,317 B | 3 | 同上 |

**内容证据**：每份的 `paging.next` 都是
`https://www.zhihu.com/api/v4/comment_v5/answers/<aid>/root_comment?limit=10&offset=…&order_by=score`
—— 和 `scripts/crawl_zhihu.py:155-158` 声明的端点逐字对应。

`data[0]` 的**完整键集**（`1000002183__answer_comments_p0.json`，45 个键）：
`_, author, author_tag, can_author_top, can_collapse, can_delete, can_dislike, can_hot, can_like, can_more, can_reply, can_share, can_truncate, can_unfold, child_comment_count, child_comment_next_offset, child_comments, collapsed, comment_tag, comment_type, content, content_tag, created_time, disclaimer_info, dislike_count, disliked, hot, id, is_author, is_author_top, is_delete, is_gift, is_visible_only_to_myself, like_count, liked, member_id, reply_author_tag, reply_comment_id, reply_root_comment_id, resource_type, reviewing, score, top, type, url`
—— 装载器要取的那 8 个字段**全在里面**。实测值：
`id='834241784'` · `content='应该是网络问题，我连手机热点可以登陆steam，但连家里wifi就不行'` · `created_time=1580908264` · `like_count=4` · `dislike_count=0` · `child_comment_count=3` · `is_author=False` · `author={id:'ebc50e2d55bdba0502da513c89d0c189', url_token:'wen-ming-de-xiu-li-gong', name:'文明的修理工'}`。**这就是评论，不是别的东西。**

**第二步：40 份等间隔抽样**（`files[::306][:40]`）数 `data` 条数：**共 128 条 / 40 份 = 均值 3.20 条/份**，其中 **13 份是空页**。按 12,252 份外推 ⇒ **约 39,200 条原始评论对象**（±未给区间，见 §B.4 置信度）。

### B.4 交叉验证与置信度

- **交叉验证 1**：`data/relational.db` 里 `comments` 落库 **37,236 行**（去重后），落在 **6,633 条**不同回答下 —— 与"外推 3.9 万、去重后 3.7 万"同一个量级。
- **交叉验证 2**：12,128 条有录制的回答 − 5,493 份 `<2KB` 的疑似空页 = **6,635**，而落库的不同 `answer_id` 是 **6,633**（差 2 条，可能是作者缺失被跳过）。**两个独立口径对上了** ⇒ 装载器把这些文件基本全吃进去了。
- **置信度**：
  - "有没有评论录制、多少份" = **全量统计，高**（71,812 份文件名全部解析，0 例不匹配）。
  - "内容确实是评论" = **抽样 45 份，高**（45/45 的 `paging.next` 都指向 `comment_v5/.../root_comment`）。
  - "总条数 ~3.9 万" = **抽样 40 份外推，中**（每份 0–3 条为主，方差不大，但空页比例 32.5% 决定了总数对抽样敏感；落库的 37,236 是精确值，可直接用它）。

### B.5 明确说清没做什么

- **没有逐个读七万个文件**。只对 45 份做了 JSON 解析（5 份确定性 + 40 份等间隔）；其余全部只读**文件名与体积元数据**（`Get-ChildItem`，不打开）。
- 没有对 12,252 份做全量 `data` 计数 —— 那要读 120 MB JSON，按约束用抽样+交叉验证替代。

---

## C. 装载器能不能装 —— 能，而且已经装了 37,236 行

### C.1 两条写入路径都有 comment

| 路径 | 函数 | 调用点 | 读文件的方式 |
|---|---|---|---|
| SQLite（`data/relational.db`） | `_load_comments` `relational/loader.py:318-356` | `_load_all_relational` `:1470`（在 `store.transaction()` 里，`:1464`） | `raw_dir.glob("*__answer_comments_p*.json")` `:333` |
| 多模型（`MultiModelStore`） | `_mm_comments` `:1178-1213` | `load_all_multimodel` `:1283`；落库在 `:1310-1312` 的 `("comment", comments)` 那一支、`:1341-1367` 逐实体 `put`/`put_row` | 同一个 glob `:1193` |

**不是"函数写了但没人调"**：两个函数都在主装载函数的**同一条直线**上，SQL 路径与多模型路径各一条，没有分支条件能绕过它们。

### C.2 `comment` 的 9 列逐列都有取值代码

列定义 `relational/schema.py:84-91`（主键 `:105`），多模型侧 `loader.py:420-421`，两边逐列同名：

| # | 列 | SQL 路径取值（`loader.py`） | 多模型路径取值（`loader.py`） |
|---|---|---|---|
| 1 | `comment_id`（= 多模型的 `src_id`） | `int(c["id"])` `:351` | `int(c["id"])` 作 dict 键 `:1205` |
| 2 | `answer_id` | 文件名 `path.name.split("__")[0]` `:334` | 同 `:1194` |
| 3 | `author_id` | `author.get("id")` `:344` | 同 `:1201` |
| 4 | `body_text` | `html_to_text(c.get("content")) or ""` `:352` | 同 `:1207` |
| 5 | `like_count` | `c.get("like_count")` `:353` | `:1208` |
| 6 | `dislike_count` | `c.get("dislike_count")` `:353` | `:1209` |
| 7 | `created_at` | `c.get("created_time") or 0` `:354` | `:1210` |
| 8 | `child_comment_count` | `c.get("child_comment_count") or 0` `:355` | `:1211` |
| 9 | `is_author` | `1 if c.get("is_author") else 0` `:356` | `:1212` |

**只有两种行会被跳过**，都不是"整类不装"：文件名不是纯数字（`:335`）、评论没有 `author.id`（`:345`）。作者要补占位用户行，否则外键炸（`:329-331`、`:347`）。

### C.3 历史 bug 一处（已修，且不影响 0 行）

`MM_ROW_TABLES`（`loader.py:448-450`）当初漏了 `comments` ⇒ 迁移脚本**数不出来**，但**行已经装进去了**（`loader.py:440-445` 自己记了这件事）。这是"读不到数"，不是"没写"。今天这份清单是 6 项，含 `comments`。

### C.4 实测：装载器确实装成功了

| 库 | `comment` 行数 | 证据 |
|---|---|---|
| `data/relational.db` | **37,236**（6,633 条回答 / 29,375 个作者） | 本次用 `sqlite3` **只读**打开实测；同库 user 126,308 / question 7,574 / answer 8,410 / article 10,791 / pin 19,755 |
| `_scratch/p02/mm_full` | **37,236** | `commit.json` 的 `committed_rows.comment = 37236`；`comment.rows` = 13,340,881 B；有 `idx-comment-answer_id/author_id/src_id.btree` 三条索引；`_scratch/p02/import_full.log:1` 一行 JSON：`{"input":"data\\crawl\\raw", "rows":{"comments":37236, …}, "follows":152601}` |

⇒ **"抓了但装载器没写进去"这个解释，被两处 37,236 行直接否掉。**

---

## D. 别的地方有没有评论行 —— 有，至少 5 个库是满的

一次轻量扫描：仓库里所有 `commit.json`（多模型库的元数据）+ 各库 `comment.rows` 的体积 + 一处 SQLite 查询。**只读元数据，不打开段文件**。

| 库 | `committed_rows.comment` | `comment.rows` 字节 | 判定 |
|---|---|---|---|
| `_scratch/p02/mm_full` | **37,236** | 13,340,881 | 满 |
| `_scratch/probe02_full` | **37,236** | 13,340,881 | 满（副本） |
| `_scratch/bench_mm` | （元数据无 `committed_rows` 键） | 13,340,881 | 满（同尺寸） |
| `build/mm_probe_perkind/mm` | （同上） | 13,340,881 | 满（同尺寸） |
| `build/mm_real_v3/mm` | （同上） | 13,340,881 | 满（同尺寸） |
| `data/relational.db`（SQLite） | — | — | **37,236 行**（`SELECT count(*) FROM comments`） |
| `_scratch/p02/seal_test` / `rev02_idem` / `rev02_seal` | 42 | 20,382 | 夹具 |
| `_scratch/p02/user_upd` | 21 | 10,191 | 夹具 |
| `_scratch/tmp5eekxmht/store` | 2 | 407 | 夹具 |
| **`_scratch/bge/mm`** | **0** | **0** | **空**（要核的那一个） |
| 其余 ~40 个 store（`bge2/mm`、`dbg/mm`、`dbg-uw/mm`、`04probe/mm`、`audit/*`、`repro06/*`、`review*/`、`verify_time/mm`、`data/mm_demo`…） | 0 | 0 | 空（都是切片/演示/夹具） |

**`data/` 下**：`data/mm_demo/commit.json` 的 `comment` = 0（演示库，4 个用户）；`data/app.db`、`data/crawl/state.db` 不是内容库（会话 / 抓取队列）。**没有第二个"建好的库"漏了评论。**

---

## E. 这份核查是怎么做的（可复核）

- **手段**：`pwsh` 可用，全部用它执行；SQLite 用 `python 3.14` 的 `sqlite3` 以 **`file:…?mode=ro` 只读 URI** 打开（`data/relational.db`），没有任何 `INSERT/UPDATE/PRAGMA`；JSON 用 `json.load` 只读解析 45 份文件。
- **没做的**：没跑 `mm-verify` / `mm-info` / `mm-import`（会碰锁与写入路径，且对结论无增量）；没打开任何 `*.rows` / `*.seg` 段文件的内容（只看体积）；没读七万个录制。
- **复现**（三条就够）：
  1. 类型直方图：`Get-ChildItem data/crawl/raw -Filter *.json | %{ if ($_.Name -match '^[0-9a-f]+__(.+)_p\d+\.json$') { $matches[1] } } | Group-Object`
  2. 落库行数：`python -c "import sqlite3;c=sqlite3.connect('file:data/relational.db?mode=ro',uri=True);print(c.execute('select count(*) from comments').fetchone())"`
  3. 真库为何 0：`Get-ChildItem _scratch/dbgraw -Filter *.json | %{ …同样的正则… } | Group-Object` —— **输出里没有 `answer_comments`**。

---

## F. 判定

> **数据在，装载器也装了。**
>
> 严格讲这一条要分两句说：**「数据在」成立**（`data/relational.db` 与 `_scratch/p02/mm_full` 各 37,236 行，`_scratch/bench_mm`、`build/mm_real_v3` 等还是满的）；**「装载器漏了」不成立**——两条写入路径的 comment 投影都在主路径上、9 列逐列有值、实测把 12,252 份录制吃成了 37,236 行。
>
> `_scratch/bge/mm`（以及 `WHAT-IT-IS.md:44` 那句"零条评论"）的 0 行，原因是**那份库只喂了 `_scratch/dbgraw/` 的 324 份录制，而 324 份里没有一份 `answer_comments`**（`docs/superpowers/specs/research/02-crawl.md:19-21` 早已记下这件事，本次独立复核一致）。
>
> 所以：**不是「平台上没有 / 没去抓」（抓了 12,252 份、约 3.9 万条），也不是「抓了但装载器没写」（写进去了 37,236 行），而是「那份库里没有评论，因为它的输入里就没有评论的录制」。**
>
> 在三选一里最接近 **① 数据在**（可修），但"漏"的位置要改口径：**漏的不是装载器，是 `_scratch/bge/mm` 的建库输入**——用全量 `data/crawl/raw` 重建一次库即可，代码一行都不用改（`_scratch/p02/mm_full` 就是这么建出来的，`import_full.log:1` 是它的读数）。
>
> **真正的数据边界在别处**（不是 bug，别再找）：① 文章评论、想法评论**从未抓过**（`ROOT_SPEC` 只有两项，`crawl_zhihu.py:140-158`）；② 子评论（回复）只在 `child_comment_count` 里留了个数，正文没抓（`:152-154`、`loader.py:340`）；③ `comments.answer_id` 有 73.4% 指向库里没有的回答（`src/sentidb/cascade.py:34` 记的就是这件事——评论按回答 id 独立抓来，那条回答可能没装载）。
