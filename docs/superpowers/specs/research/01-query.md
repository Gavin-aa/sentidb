# 01 · 数据查询（研究工作面）

> 共用背景见 [`00-brief.md`](00-brief.md)。本文只写这一块。
> 所有读数取自真库 `_scratch/bge/mm` + `_scratch/bge/app.db`，探针在 `_scratch/p01/`，
> 日期 2026-11-08。**没有一条数字来自估算**；拿不到的写「暂无读数」。
> 本轮只落 spec/plan，不写实现（`src/` 一个字节不改）。

---

## 0. 一句话与"改哪一层"

**一句话**：这块要解决的不是"再给几条查询命令"，而是**"研究者的一个问题，能不能落成一次查询，拿到一张能拿去算的表"**。
今天不能：不是缺条件，是**五个维度被五条命令各锁死两三个**，而且**返回行的四条命令全部没有机器可读的输出**。

**改哪一层**（我判断的落点，含越界）：

| 层 | 判定 | 依据 |
|---|---|---|
| **CLI 面（主战场）** | 必须改：`mm-relational` 从"两种过滤 + 两列"扩成**一条集合查询**（kind 集 / 谓词 / 时间窗 / 投影 / 排序 / 分页 / 结果形态） | §2.1 五套分母、§2.2 结果不可读 |
| **引擎：谓词执行器** | **不改**，只用。`executor.execute` 已经能执行任意谓词、已经会按规划器选索引 | 实测 `row_reads` 84 → 39（§2.3） |
| **引擎：连接** | **不改**，只用。`join.execute_join` 已经能出宽表 | 实测 `answer⋈user` 84 行（§2.3） |
| **引擎：三处必须动** | ① 主码没有索引 ⇒ 连接探测退化成全表扫（9112 次回表）② 谓词语言没有区间节点 ⇒ 时间窗只下推一支（58 / 29 / 3）③ `scan_index` 的类型族不一致时**静默 0 行** | §2.5 / §2.6 / §2.7 |
| **文本层** | 必须改：`_table` 不转义 ⇒ 50 行结果 1245 行输出；网页已经在用正则从中文文案取数 | §2.2 |
| **既有 `querylang`** | **否掉**（见 §5） | 它只能表达一条查询，而那条在真库上最多 1 条 |
| **SQLite `relational`** | **不再长**：它是第二份连接执行器（`sqlite_join` 与 `join` 两个同名函数），而用户能跑到的那条跑在一个不存在的库上 | §2.1 / §5 |

---

## 1. 研究者实际要问的是什么（五问）

网络认知工程的研究者不会写 SQL，但他心里那五个问题是固定的。下面每一条都写成"今天怎么凑 / 凑出来会错在哪"。

### Q1 「某段时间里，某几类内容，按赞数排前 N，我要看作者和时间」

> "2026-04 那一整个月，回答和想法里赞数上 50 的，按赞排，我要 src_id、作者名、时间、赞数。"

**今天怎么凑**：`mm-relational` 一次只吃一个 `--kind`（`--kind` 是 `required` 单值）；**没有 `--since/--until`**；输出只有 `src_id` 加一列摘要（`_relational_summary_column` 取到第一个存在的 `title/body_text/excerpt/headline`）。
要拿作者名和赞数，只能再对每一行跑一次 `mm-relational --id`。

**凑出来的结论错在哪**：
- 时间窗根本表达不出来。`--order=-created_at` 能排，但**`created_at` 不在输出里**（实测：`--kind answer --order=-created_at --limit 1` 的输出只有 `src_id` 与 `body_text`）⇒ 用户无法核验"这是不是最近的那条"，也无法看出窗口边界切在哪。
- 跨类要跑 3 次（answer / article / pin），三次的 `--limit` 各算各的 ⇒ 拼出来的"前 50"是**三个前 50 的并**，不是全库前 50。
- 补作者要走 1+N：84 条回答 = 1 次列表 + 84 次 `--id`。单次命令墙钟中位 **607 ms**（5 次：652/607/562/603/607）⇒ 约 **51 秒**，且中间任何一次失败都会让"作者"这一列出现空档，而空档看起来像"这个人没名字"。

### Q2 「这一批内容的反面：谁没被写、哪一类是空的」

> "这个库里到底有没有评论？我这批数据的时间跨度是多少？"

**今天怎么凑**：`mm-info` 数个数；`mm-timeline` 给时间跨度（但它只吃 `answer/article/pin`）。
`comment` 在真库是 **0 行**（实测 `rows_in=0`，`live_rows=0`），而 `mm-relational --kind comment` 的回答是 **空表 + 「匹配 0 条」+ 退 0**——它说不出"这一类在这个库里一条都没有"与"条件筛掉了全部"的区别。

**错在哪**：两条命令的输出**逐字节相同**（实测）：

```
$ mm-relational ... --kind comment     --limit 0
$ mm-relational ... --kind answer --min-voteup 99999 --limit 0
src_id  body_text
# 全库：匹配 0 条，本页 0 条（--limit 0、--offset 0、--order src_id；`--limit 0` = 只数不列）
```

一个是"这个库根本没有这一类"，一个是"条件太严"。研究里这两件事完全不同：
前者要改采集，后者要改条件。而今天它们连一个字符都不差。

### Q3 「一个时间窗到底有多少行、窗口边界含不含」

> "2026-03-31 那天算不算在我这一周里？"

**今天**：`mm-timeline --since/--until` 定了口径（自然日、Asia/Shanghai、**含首含尾** ⇒ 内部 `[lo, hi)`），并在 `--json` 里给出 `window.from/to` 与 `until_inclusive: true`。
但**这套口径只活在时间线里**：任何"按行取数"的命令都没有时间窗参数，于是同一个人问同一个窗口，能拿到的只有**一串计数**（实测 2026-04-01..04-30 的 answer 是 3 条），拿不到那 3 行。

**错在哪**：计数与行是两次不同的计算。研究者在图上看"4 月有 3 条"，然后在 `mm-relational` 里筛，永远对不上——因为后者根本没有窗口，而且它的 row 集是**全部 84 条**（不是 3 条）。

### Q4 「这几条的作者是谁、他关注了谁」

> "把回答的作者名、粉丝数、是否机构号带上。"

**今天**：没有任何命令能出这种宽表。`mm-relational --id` 一次一个实体、只有该实体自己的列；`mm-query`/`mm-hybrid` 的图条件是**一个用户的关注对象**，不是"作者"。

**引擎其实能做**：`join.execute_join(base="answer", joins=[("user","author_id","src_id")])` 在真库上直接给出 84 行 × 28 列（`answer.*` + `user.*`），实测 **201.10 ms**，但——**它今天零生产调用方**（`src/sentidb/relational/join.py` 的 docstring 自己写着"`execute_join` 的调用方全在 `tests/`"）。

### Q5 「把这次查询原样记下来，明天再跑一次还是同一张表」

> "我要在论文里写清我用了什么条件。"

**今天**：`mm-query` 是唯一有"语句"形态的命令，但它的语句只能表达一种查询（见 §5）。其余命令的条件是旗标，旗标没有回显。
`mm-relational` 的收尾行会回显 `--limit/--offset/--order`，但**不回显 `--kind` 以外的过滤**（`--author`/`--min-voteup` 不在那行里），也没有 `--json` 可以存档。

**错在哪**：可复现性不能靠"我记得我敲了什么"。而今天的输出**连行都不稳定**：`--limit 50` 的结果里，单元格内换行没有转义（实测 50 行结果 = **1245 行文本**），任何下游按行解析都会把一条记录读成 25 条。

---

## 2. 现状证据（全部实测）

### 2.0 库基线（读数）

| 项 | 读数 |
|---|---|
| kind / 活行 | `user` 1139、`question` 84、`answer` 84、`article` 178、`pin` 271、`comment` **0** |
| 向量 | 512 维，库记录 `BgeEmbedding`，活向量 616 |
| 图 | 1139 节点 / 1151 边 / 关系只有 `follow` |
| 提交 | `head=2`（`committed_at` = 1794102396 / 1794102399） |
| 版本记录 | 1756 条；`temporality_gaps() == ()` |
| `created_at` 覆盖 | **617 / 617 行都有**（question 84 + answer 84 + article 178 + pin 271），**缺失 0** |
| `created_at` 量纲 | **全部是秒**（617 行无一例外；判据：`> 4e9 ⇒ ms`，617 行全部落在秒侧） |
| 时间跨度 | 2014-04 … 2026-10，共 **92 个月**；**中位每月 2 条、均值 6.71 条**；最大月 2026-09 = **122 条（19.8%）** |
| `answer` 的作者 | 84 条来自 **8 个作者**（12/12/12/12/12/11/11/2） |
| 图的分支 | 609/1139 有出边；最大出度 **21** |
| 索引声明 | `user`: follower_count, answer_count；`question`: created_at；`answer`: author_id, question_id, voteup_count, created_at；`article`: author_id, like_count；`pin`: author_id, like_count；`comment`: answer_id, author_id |

> ⚠️ **这个库不是"随机样本"**：2026-08 与 2026-09 两个月占 **175/617（28.4%）**，其中 2026-09 一个月占 **122/617（19.8%）**。
> 中位月只有 **2** 条、均值 6.71 ⇒ 分布是**重尾**的：任何跨时间的比较都会把**抓取窗口**读成**舆情高峰**。
> 这一条必须写在查询输出的边界提示里，
> 也要写进 04（分析统计）的前置（本文只负责让"每月几条"这个读数可被诚实地说出来）。

### 2.1 五个查询面，五套分母

| 命令 | 能筛 | 能出哪些列 | 顺序 | 分母（谁能被看见） |
|---|---|---|---|---|
| `mm-relational` | `--author`、`--min-voteup`、`--workspace` | `src_id` + **一列**摘要（或 `--id` 的全部列，一次一条） | `src_id`/`voteup`/`created_at` 单键 | 该 kind 的**活行**；**无时间窗** |
| `mm-timeline` | `--since/--until`、`--kind` 集 | 桶计数 + `--json` 的 `items`（`created_at/kind/src_id/summary/version_seq`） | 时间 | **有向量的行**（实测 `answer` 83/84、全库 532/533，跳过 1 条 no_vector） |
| `mm-vector` | `--kind`、top-k | `score/kind/src_id/摘要` | 余弦相似度 | 有向量的活行（616） |
| `mm-query` / `mm-hybrid` | **必填**一个用户的关注对象 + `min_voteup`（默认 100）+ 向量 | `score/src_id/body_text` | 相似度 | 该用户关注对象的回答（实测最多 12/84） |
| `relational`（SQLite） | `--where`（完整谓词）+ `--join` + `--select` | 任意 | 无 | **一个不存在的库**：它要 `--db` 指向 SQLite 文件，仓里一个都没有 |

**这张表就是问题本身**：唯一能表达"任意条件 + 任意列"的命令（`relational`）跑在没有数据的 SQLite 上；能跑在真库上的三条各锁死两三个维度，**分母还各不相同**。
所以研究者拿到的每个数都得先问"你这个数是哪条命令的分母"。

### 2.2 结果契约：以行表为主体的四条命令全都没有 `--json`

| 有 `--json` 的命令 | 它的 `--json` 里有什么 |
|---|---|
| `mm-stats` / `mm-history` / `mm-events` / `mm-explain` | 读数、版本序列、事件、计划 —— **都不是一张行表** |
| `mm-timeline` | 桶计数 + `items`（**只 5 个固定字段**：`created_at/kind/src_id/summary/version_seq`）—— 唯一一个"带行"的 `--json` |
| **（没有）** `mm-relational` / `mm-vector` / `mm-query` / `mm-hybrid` | 它们的主体**就是**行表，而**一个都没有 `--json`** |

所以不是"完全没有机器可读输出"，而是**机器可读输出系统性缺席在"行表"这一侧**：
唯一的例外（`mm-timeline --json`）只给 5 个字段、且只吃有向量的行（`answer` 83/84）。
要"任意列"的行表，只有那 1245 行文本。

而默认输出是一条对齐表，`_table()` 不转义单元格：

```
$ mm-relational --store _scratch/bge/mm --kind answer --limit 50      # 实测输出行数 = 1245
    本应是：1 行表头 + 50 条记录 + 1 行收尾 = 52 行
```

数据本身长什么样（实测，`body_text` / `excerpt` 的换行数）：

| kind | 列 | 多行的行数 | 最多换行 | 含 `--` | 有 `#` 开头的行 |
|---|---|---|---|---|---|
| `answer` | `body_text` | **62 / 84（74%）** | **181**（`1994799338472375535`，6169 字符 = 182 行） | 1 / 84 | **0** |
| `article` | `excerpt` | 0 / 178 | 0 | 3 / 178 | 0 |
| `pin` | `body_text` | 0 / 271 | 0 | 0 | 0 |
| `question` | `title` | 0 / 84 | 0 | 0 | 0 |

⇒ 撑行的**全部**来自 `answer.body_text`（84 条里 62 条多行），而它正是默认摘要列。
这解释了两件事：① 为什么 `--limit 50` 会输出 1245 行；② 为什么"一行一条记录"必须先解决
`answer` 这一类，而不是所有 kind 一视同仁。

**下游已经在为这件事付代价**（`src/sentidb/webpages/query.py`）：

- `_parse_vector_rows()` 的 docstring 原话："**格内换行**算上一行的摘要续行"——它靠"这一行匹配不上 `得分 编号` 就并回上一条"来把表**猜**回去。
- `_parse_counts()` 用正则从**中文文案**里取数：`候选\s*(\d+)\s*条活向量`、`只给出\s*(\d+)\s*条（要了\s*(\d+)\s*条）`、`过滤前\s*(\d+)\s*条`。

⇒ **文案一改，网页的读数静默变化而没有任何判据会红**。这不是前端的问题，是"查询结果没有契约"的直接后果。

### 2.3 引擎已经能做，而且做得对（不该重写）

| 问法 | 引擎调用 | `row_reads`（引擎自带计数器） | 结果 |
|---|---|---|---|
| `all_rows('answer')` 后 Python 过滤 `voteup>=100` | —— | **84** | 39 |
| `predicate.parse` → `executor.execute` | 规划器选 `idx_answers_voteup` | **39** | 39 |
| `join.execute_join(answer ⋈ user)` | 84+9112 次回表 | —— | 84 行 × 28 列，201.10 ms |
| `join.execute_join(answer ⋈ question ⋈ user)` | 84+7056+9112 | —— | 84 行，324.38 ms |

规划器给出的理由是可读的（原样引用）：

```
用 idx_answers_voteup（answers.voteup_count >）：查找 0.008 ms + 回表 84 行 × 0.0004 ms/行
= 0.0416 ms；没选全表扫（0.2898 ms）
```

**所以本设计一条新执行器都不写**：`predicate.parse`（唯一谓词语言）+ `planner.plan_access`（选路）+ `executor.execute`（单表）+ `join.execute_join`（宽表）+ `mmcmd/events.py::_day_bounds`（时间窗）= 全部现成，全部有测试。

### 2.4 时间窗只有一份实现，而且锁在时间线里

`mmcmd/events.py::_day_bounds(since, until)` 是**唯一**一处把"自然日"翻成 `[lo, hi)` 的代码（Asia/Shanghai、含首含尾、倒置按**天**判）。`_timestamp_of()` 是唯一一处把行里的 `created_at` 翻成 `(epoch 秒, 是否看得懂)` 的代码，并且**刻意区分** `None`（没时间）与"有值但不是时间戳"（`bad_time`）。

⇒ 本设计**必须复用这两处，不许写第二份**；建议把它们从 `src/sentidb/mmcmd/events.py` 搬到 `mmcmd/_time.py`，两处引用同一份（判据见 plan **T1**）。

实测（`mm-timeline --json`，原样截取关键键）：

```json
{"bucket":"day","buckets":[{"bucket":"2026-04-09","count":1},{"bucket":"2026-04-20","count":1},
 {"bucket":"2026-04-25","count":1}],"candidate_count":83,"counts":{"answer":83},"in_window":3,
 "outside_window":80,"since":"2026-04-01","until":"2026-04-30",
 "skipped":{"bad_time":0,"no_row":0,"no_time":0,"no_vector":1,"total":1},
 "timezone":"Asia/Shanghai","utc_offset":"+08:00",
 "window":{"from":1774972800.0,"to":1777564800.0,"until_inclusive":true}}
```

**两个数要放在一起看**：`candidate_count: 83` 而 `answer` 活行是 **84**——差的 1 条是"没有向量"（`skipped.no_vector=1`）。
**同一个库、同一个 kind、同一个窗口，两条命令的分母天然差 1**，而两边都不会主动说这件事。

### 2.5 主码没有索引 ⇒ 连接探测退化成全表扫

`user` 的索引只有 `follower_count` / `answer_count`。主码 `src_id` **没有索引**。
`execute_join` 的每次探测都交给 `executor.execute`（`user.src_id = k`）⇒ 规划器无索引可用 ⇒ 全表扫 1139 行。

| 做法 | 回表次数 | 墙钟（中位） |
|---|---|---|
| `execute_join(answer ⋈ user)` | `fetches = {'answer': 84, 'user': 9112}` | **201.10 ms** |
| 手工：8 个作者 × `get_row(user)` | 8 | **1.45 ms**（`get_row` 0.181 ms/次 × 8） |
| 手工：一次 `all_rows('user')` 建映射 | 1139 | 18.00 ~ 22.45 ms |

9112 = 8（去重作者）× 1139（每次探测读一遍整表）。**同一件事差 100 倍以上**。

⚠️ 这里要说准：`get_row` 本身**也不是 O(1)**——`_row_ids_of` 的 docstring 写着"有主键索引就查它，
没有就**全表扫**"，本库没有主键索引。它快是因为**只读行号、只解析命中那一行**（0.181 ms）；
而 `execute_join` 的探测走 `executor.execute`，每探一次要把 1139 行**逐行 `json.loads`**
（`_row_at` 一行一次）——25 ms/次 × 8 = 201 ms。所以缺的不只是一个索引，
是"主码等值"这条路径**根本没有被走**。

### 2.6 谓词语言没有"区间"这个节点 ⇒ 时间窗只下推一支

`predicate` 的节点类型只有 `Compare / And / Or / Not / InSet`（实测 `dir(predicate)` 的大写集合）。
而"时间窗"是**一个区间**。写成两个 `Compare` 的 `And`，`executor._pushdown_of` 只从顶层合取里取**一支**当索引区间。

| 写法 | `row_reads` | 结果 |
|---|---|---|
| `answer.created_at >= 1774972800 and answer.created_at < 1777564800` | **58** | 3 |
| `answer.created_at < 1777564800 and answer.created_at >= 1774972800`（**只换了顺序**） | **29** | 3 |
| `scan_index('answer','created_at', 1774972800, 1777564800)`（一个区间） | **3** | 3 |

三个都是**同一个答案 3 行**。差别全在取数动作上：58 / 29 / 3。
⇒ ① 代价取决于**用户写谓词的顺序**，这在任何口径下都不能接受；② 正确做法（一个区间）是 **19 倍**的省。

### 2.7 类型族不一致时 `scan_index` **静默 0 行**

```
scan_index('answer', 'voteup_count', 100)   -> 39 行
scan_index('answer', 'voteup_count', '100') ->  0 行        （不报错）
```

CLI 的旗标值**一律是字符串**。所以任何"把参数直接交给 `scan_index`"的实现都会在**不报错**的情况下给出空集——而空集看起来像"这一列没有这些值"。

同理，字符串比较会给出**错误但非空**的答案：`str(voteup) > '100'` 在 84 条上得 **72 条**（把 `11`、`2` 也算进去），正确是 **39 条**。

### 2.8 引用声明有两份，且不一致

| 关系 | `cascade.REFERENCES` | `relational/schema.FOREIGN_KEYS` |
|---|---|---|
| `answer.author_id → user` | ✔ | ✔（→ `users.user_id`） |
| `article/pin.author_id → user` | ✔ | ✔ |
| `comment.author_id → user` | ✔ | ✔ |
| `comment.answer_id → answer` | ✔ | **缺** |
| `answer.question_id → question` | **缺** | ✔ |
| `users.found_via → users` | **缺** | ✔ |

**两份声明差三条**。任何"自动补连接"的设计都必须先回答"读哪一份"——读错一份就少一条关系，而少的那条**不会报错**，只会让宽表少一列（或让级联少一层）。

实测引用完整性（今天没有缺口，所以内连接不丢行）：

| 检查 | 命中 / 总数 |
|---|---|
| `answer.question_id ∈ question.src_id` | **84 / 84** |
| `answer.author_id ∈ user.src_id` | **84 / 84** |
| `article.author_id ∈ user.src_id` | **178 / 178** |
| `pin.author_id ∈ user.src_id` | **271 / 271** |
| 内连接 `answer⋈question` / `answer⋈user` / 三表 | 84 / 84 / 84 行 |

⚠️ 但**契约必须报这个数**：一次只抓到一半的 `mm-import`、或删掉一个 question 之后，内连接会**静默变短**，而"少行"看起来像"这些行不满足条件"。

### 2.9 三处输出/口径的直接缺陷（可立即判红）

| # | 现象 | 实测 | 判定 |
|---|---|---|---|
| ① | `mm-relational --author` 的 help 写"**存的是 url_token**，不是 hex id" | 传真实 `url_token` `shui-zhu-11-83` ⇒ **匹配 0 条，退 0**；传 32 位 hex ⇒ 2 条 | **与 `D-76` 的裁定相反**（`D-76`：`author_id` 取 hex `author.id`）。这是**假读数**：用户按 help 写，得到"这个人什么都没写" |
| ② | 排序键不在投影里 | `--order=-created_at` 的输出**没有 `created_at` 列** | 结论不可核验："最新的一条"凭什么 |
| ③ | 缺列时给的"可用过滤"是**索引列**，不是列集 | `--kind user --order created_at` ⇒ "可用的过滤：`follower_count`、`answer_count`"（`user` 实际还有 `voteup_count`/`articles_count`/`headline`…） | 答错了一个"这个 kind 有什么列"的问题 |

---

## 3. 设计：一条集合查询（`mm-relational` v2）

### 3.1 为什么是"扩 `mm-relational`"而不是新命令

- 它已经是"**一个向量都不读**的关系读面"，与 `mm-vector`/`mm-hybrid`（排序检索）分工清楚；集合查询属于它。
- 不新增命令 ⇒ 注册表仍是 48、"六处清单"只改参数表、覆盖矩阵（C1 = 30 页）不变。
- `mm-query` 的语句形态**并进来**（§5），于是"两套入口"归一套。

### 3.2 语法（逐旗标，全是既有旗标的扩展，`--kind/--limit/--offset/--order/--id/--workspace` 语义不变）

```
mm-relational --store DIR
    --kind K [K …]                       # 必填；多值 = 跨类（今天只允许单值）
  [ --where "谓词" ]                     # predicate.parse 原文；裸列名唯一时自动限定
  [ --since YYYY-MM-DD ] [ --until YYYY-MM-DD ]   # 自然日，Asia/Shanghai，含首含尾
  [ --select 列, … | "*" ]               # 投影；跨类必须限定 kind.column
  [ --order 键 ] …                       # 可重复，多键；"-" 前缀 = 降序
  [ --limit N ] [ --offset N ] [ --count-only ]
  [ --format table|tsv|json ]            # 缺省 table
  [ --explain ]                          # 只打计划，不打行
  [ --statement "…" | --file PATH ]      # 语句形态（与旗标形态同一编译产物）
```

**`--where` 不接受任何"近似理解"**。今天 `querylang` 对 `WHERE` 的形状检查（只认 `voteup_count > N`）**整段删掉**，交 `predicate.parse` 原样。
理由是既有裁定（`querylang` 自己的 docstring 写着"宁可窄而真，不要宽而假"）：窄的那一半现在交给**真正能执行它的执行器**，所以不必再窄。

**裸列名的限定规则（唯一，不许猜）**：

1. 语句只点了**一个** kind ⇒ 裸列名补成 `kind.列`。这是**上下文**，不是猜（`FIND answer` 已经说了表）。
2. 点了**多个** kind：该裸列名在**恰好一个** kind 的列集里 ⇒ 补那个。
3. 在**多个** kind 里都有（`voteup_count` 在 answer/article/pin 都有；`created_at` 在 question/answer/article/pin/comment 都有）⇒ **3**，消息列出候选 `answer.voteup_count / article.voteup_count / pin.voteup_count`。
4. 一个都没有 ⇒ **3**，消息列出"这些 kind 有哪些列"（并集，逐 kind 分组）。

**`--since/--until` 的编译**（这是本设计唯一一处"必须改引擎"的用法，见 §6.2）：

- 复用 `_day_bounds` 得到 `[lo, hi)`；`--since` 晚于 `--until` ⇒ **3**（沿用同一条文案）。
- 编译成**一个区间节点** `Between(kind.created_at, lo, hi)`（定义见 §6.2），**不是**两个 `Compare` 的 `And`。
- 该 kind 没有 `created_at`（`user`）⇒ **3**，消息列出"有时间的 kind：question / answer / article / pin / comment"（从 schema 算，不写死）。
- 库里该 kind **全空**（`comment` 0 行）⇒ 空结果，但**措辞不同**（§3.6）。

### 3.3 编译管线（每一格都指到现成实现）

```
旗标/语句
   ├─ ① 归一化        kind 集（store.kinds() 校验）、列名限定（§3.2 四条规则）
   ├─ ② 谓词          predicate.parse(text)                 ← 现成，一个字不改
   ├─ ③ 时间窗        mmcmd/_time.py::day_bounds(since,until) ← 现成（从 events.py 搬出）
   │                   → Between(kind.created_at, lo, hi)
   ├─ ④ 取数+判定     单 kind：executor.execute(store, node, table=kind,
   │                            selectivity=stats.selectivity_of(...))
   │                  多 kind：逐 kind 各跑一次 executor.execute，再按 §3.4 合并
   │                  宽表   ：join.execute_join(store, base=…, joins=[…], where=node,
   │                            aliases=…, selectivity_of=stats.selectivity_of)
   │                  ※ 走 join 还是逐表，由 --select 里是否出现 `别的kind.列` 决定
   ├─ ⑤ 投影          §3.4（列名空间 + 缺列写 ∅ + 强制追加排序键）
   ├─ ⑥ 排序          §3.4（多键 + 强制 tie-break）
   ├─ ⑦ 分页          matched → 排序 → [offset, offset+limit)
   └─ ⑧ 渲染          table / tsv / json（§3.5）
```

**没有第二个执行器、没有第二份谓词解析、没有第二份时间窗**。
`selectivity_of` 的注入口径与 `join.execute_join(..., selectivity_of=stats.selectivity_of)` 完全一致（`optimizer/stats.py` 的 `column_statistics()`，已带缓存）。

### 3.4 跨类合并与排序契约

**跨类怎么合**：不同 kind 的行形状不同（`answer` 有 `question_id`，`article` 没有）。规则三条：

1. **列名一律 `kind.column`**（与 `join.execute_join` 返回的键逐字同形，实测返回的就是 `answer.src_id` / `user.name`）。**单 kind 时也带前缀**——一个形状，不许两种。
2. `--select` 里出现的列，不是每个 kind 都有 ⇒ 该 kind 的这些行在这一列上写 **`∅`**（U+2205），并在 `readings.missing` 里逐 kind 计数。**不许写空字符串**（空与缺是两件事，`_relational_summary_column` 的 docstring 已经为这件事写过一条裁定）。
3. 缺列**不算错**（跨类本来列就不同）；但 `--select` 里写了一个**任何 kind 都没有**的列 ⇒ **3**。

**排序**：

- `--order` 可重复（多键，先写的优先），`-` 前缀降序；键必须出现在基表（不必在 `--select` 里——**但会被强制追加到投影末尾**，因为"按一个看不见的列排序"就是 §2.9 ② 那条缺陷）。
- **缺省 `kind ASC, src_id ASC`**（跨类时先按类、再按主码，保证确定性）。
- **强制 tie-break**：用户给的键之后一律追加 `kind.src_id`（升序）。理由是可判的：`answer.voteup_count` 在真库有 **9 个取值并列、合计 26 行**（如 `389` 2 行、`116` 2 行、`22` 2 行、`1` 5 行、`0` 7 行）⇒ 不写 tie-break，"前 20 名"在并列处没有定义，两次分页可以切在同分行的两侧。
- 实际用的键必须**印在收尾行**：`# 排序: answer.voteup_count DESC, answer.src_id ASC`。

**分页**：`--offset/--limit` 作用在**排序之后**的 `matched` 上。`--limit 0` 沿用既有语义（只数不列）。
`--count-only` 是它的显式同义词（打印与 `--json` 里都给 `total`/`per_kind`，不打印行）——加它是因为 `--limit 0` 读起来像"不限"。

**上限**：

| 闸 | 值 | 超了怎么办 |
|---|---|---|
| `--limit` | 缺省 50（既有） | 负数 ⇒ 3 |
| `--max-rows` | 缺省 10000 | `limit > max_rows` ⇒ **3**，消息给"加 `--since/--until` 或 `--where`"（**不许静默截断**：截断后的分页分母是假的） |
| `--kind` 个数 | ≤ 6（= 库的 kind 上限） | 超了 ⇒ 3 |
| 跨类时走 `join` 的表数 | base + joins ≤ 4 | 超了 ⇒ 3，说明"再多要两步查询"（`plan_join` 的估计在这种规模上已无意义） |

### 3.5 输出契约（逐行）

#### 形态 A：`--format table`（缺省，给人看）

```
kind.src_id               kind.created_at  kind.voteup_count  user.name
answer.2031283337189381863  2026-04-25    1204              「某某」
#! 查询：kind=answer；since=2026-04-01；until=2026-04-30（Asia/Shanghai，含首含尾）
#! 分母：answer 活行 84 → 窗口内 3 → 谓词后 3 → 本页 3
#! 排序：answer.voteup_count DESC, answer.src_id ASC
#! 取数：row_reads=3（走 idx_answers_created 区间）
#! 时间：2026-04-01T00:00:00+08:00 .. 2026-05-01T00:00:00+08:00（[lo, hi)）
#! 转义：0 个单元格含换行（含换行会写成 ⏎）
```

**单元格必须转义**：`\r\n` / `\n` ⇒ `⏎`（U+23CE），`\t` ⇒ `⇥`（U+21E5）。转义发生过的格子数写进收尾行
（`#! 转义：3 个单元格含换行，已转义为 ⏎`；`--format tsv` 不转义，见形态 B）。
这一条直接对着 §2.2 的 1245 行：**一行一条记录**是这张表的契约，不是排版偏好。

表头**不带**前缀、数据行**不带**前缀、说明行**一律** `#!` 开头。

改 `#` → `#!` 的理由要**如实说**：今天真库里"以 `#` 开头的正文行"是 **0 / 617**（逐 kind 实测），
所以它不是一个已经发生的缺陷，而是**低成本硬化**——一旦按 `#` 解析的下游（比如 P17 的结果表）
存在了，再改就是破坏性变更。同时，转义已经把 `\n` 变成 `⏎`，所以"一行一条记录"**不依赖** `#!`；
`#!` 只解决一件窄事：**说明行与数据行在语法上可分**（`#!` 不可能是正文的第一个两字符，因为转义后正文里不出现换行，
而 `#` 开头的正文今天 0 条）。这条按 T4 待定项处理，实施前先跑一次 `#` 开头的统计再决定。

#### 形态 B：`--format tsv`（机读，一行一条记录）

- 第一行表头；字段用 TAB；四类字符**转义成"反斜杠 + 一个字母"两个字符**：
  `\`（反斜杠本身）⇒ `\\`、TAB ⇒ `\t`、LF ⇒ `\n`、CR ⇒ `\r`。
  选反斜杠而不是引号的理由：引号会让"这一行是不是一条记录"取决于解析器；反斜杠转义后
  **一条记录永远恰好占一行**，于是 `wc -l` 就是行数，`cut -f3` 就是第 3 列，而"反解"只有一条规则（按反斜杠反转义）。
- 说明行**不进 stdout**（去 stderr），于是 `mm-relational --format tsv > out.tsv` 是纯净的。

#### 形态 C：`--format json`（存档，可复现）

```json
{
  "query": {"kinds": ["answer"], "where": "answer.voteup_count > 100",
            "since": "2026-04-01", "until": "2026-04-30",
            "select": ["answer.src_id","answer.created_at","answer.voteup_count","user.name"],
            "order": [["answer.voteup_count","desc"],["answer.src_id","asc"]],
            "limit": 50, "offset": 0},
  "window": {"from": 1774972800.0, "to": 1777564800.0, "until_inclusive": true,
             "timezone": "Asia/Shanghai", "utc_offset": "+08:00"},
  "columns": ["answer.src_id", "answer.created_at", "answer.voteup_count", "user.name"],
  "rows": ["2031283337189381863", "1777075687", "1204", "某某"],
  "readings": {"scanned": 3, "matched": 3, "total": 3, "returned": 3,
               "per_kind": {"answer": {"live": 84, "matched": 3}},
               "skipped": {"no_time": 0, "bad_time": 0, "missing_column": 0},
               "unmatched": {}, "index": "idx_answers_created",
               "truncated": null},
  "store": "_scratch\\bge\\mm"
}
```

三件事必须这样：

1. **`window` 的键逐字沿用 `mm-timeline --json`**（`from/to/until_inclusive/timezone/utc_offset`）
   ⇒ 两个命令的窗口可以**逐值对拍**（判据见 plan **T1-1**），也让"含不含 4-30"永远只有一个答案。
2. **`query` 是完整可复现的条件**（含缺省值），且**不含墙钟**（`D-74` ③ 同一条理由：加了墙钟，"两次逐字节相同"就变成假话）。
3. **`rows` 总是数组的数组**（字符串），不是对象数组——因为列名在 `columns` 里，同一行在 tsv/json 下解析出**同一个结构**。
   数字**原样字符串**（不转 float：`src_id` 是 19 位整数，float 会改值；这一条和 `D-70 ②`「Web 层不算数、转录」同一个口径）。

### 3.6 空 / 错 / 部分失败（三态必须分开说）

#### 空（退 0），三种措辞，逐字规定

| 情形 | 判据（怎么识别） | 措辞（stdout 收尾行） |
|---|---|---|
| **这一类在这个库里没有行** | `live_rows(kind) == 0` | `#! kind=comment 在这个库里 0 行（这个库有的是：answer 84 / article 178 / pin 271 / question 84 / user 1139）` |
| **窗口内没有行** | 窗口过滤后 0、全库 > 0 | `#! 窗口 2026-04-01..2026-04-30 内 answer 0 行；全库 answer 84 行，时间跨度 2018-10..2026-10（最早/最晚逐条给出）` |
| **谓词筛掉了全部** | 窗口后 > 0、谓词后 0 | `#! 窗口内 3 行，谓词 answer.voteup_count > 100 筛掉 3 行（谓词后 0 行）` |

第三种是今天最容易读错的一种，所以**必须印出被筛掉的数**（`before_predicate`），否则
"0 条"永远分不清是数据没有还是条件太严。

#### 错（退 3，参数/用法），消息里必须给"可用的"

`--kind` 不认识 / `--select` 的列不存在 / `--select` 的列在多个 kind 里都有（列候选）/
`--order` 的键不存在 / `--since`|`--until` 不是自然日 / `--since` 晚于 `--until` /
`--where` 解析失败（回显原文 + `predicate` 的位置）/ `--where` 里出现**任何 kind 都没有的列** /
`--limit`|`--offset` 负数 / `--limit > --max-rows` / `--format` 不认识 /
`--statement` 与旗标同时给（互斥）/ `--join` 里的表不在库里。

退 **1**：库打不开、快照只读。退 **2**：目录锁被占。退 **4**：结构缺口。退 **5**：schema 版本不认识。
（沿用 `migration/README.md` §3 的六档，不新增码。）

#### 部分失败（退 0，但必须逐项报数）

| 缺口 | 计数键 | 该行的单元格写什么 |
|---|---|---|
| 行没有 `created_at` | `skipped.no_time` | `--since/--until` 下**该行不入选**（不是 0，也不是空） |
| 有 `created_at` 但不是时间戳 | `skipped.bad_time` | 同上，**与上一条分开计数**（`_timestamp_of` 已经这么判） |
| 行缺被投影的列 | `skipped.missing_column` | `∅` |
| 宽表引用未命中 | `unmatched.<"kind.col→kind">` | `∅`（**并计数**；今天 0/84、0/84、0/178、0/271） |
| 跨类时某个 kind 全空 | `per_kind[<kind>].matched = 0` | —— |

**"部分失败"不许退非 0**：跑通了就是跑通了。但任何一项 `> 0` 都必须出现在输出里，
且 `--format json` 下必须非空（空对象 vs 0 计数是两件事，这里一律给 0，不给缺键）。

### 3.7 与既有命令的边界

| 命令 | 它回答什么 | 与本设计的关系 |
|---|---|---|
| `mm-relational` | **哪些行、哪些列** | **本设计扩它**；`--id` 单条模式与既有旗标语义不变 |
| `mm-timeline` | 每天/每周**几条** | 计数序列；窗口定义**共用 `_day_bounds`**；它的分母是"有向量的行"（83/84、532/533）⇒ 本命令**不读向量**，两处数字差 1 必须在各自输出里说得清 |
| `mm-vector` | **最像的 N 条** | 排序检索，不属集合查询；`mm-relational` 仍**一个向量都不读**（既有契约） |
| `mm-hybrid` | 关注的人里**最像的 N 条** | 同上 |
| `mm-query` | 语句形态 | **降级为 `mm-relational --statement` 的别名**（同一编译产物；判据：两条命令输出逐字节相同） |
| `mm-events` | **聚成几个事件** | 纯派生，不读本层输出 |
| `relational`（SQLite） | 多表谓词 | **不再长**：它的四个旗标语义搬到 mm 侧；SQLite 那条只服务迁移 |
| `mm-stats` / `mm-info` | 库的整体读数 | 不变；本命令的 `readings` 不与它们竞争（一个是一次查询的读数，一个是库的读数） |

**明确不做**（留给别的领地，且写清为什么不在这一层）：

| 不做 | 为什么 | 归谁 |
|---|---|---|
| 聚合（group by / 分位数 / 置信区间） | 它需要的是**统计口径**，不是取数；`mm-timeline` 的桶计数与 `mm-stats` 的列直方图已经各占一格 | 04 |
| 写盘、命名、清单（导出件） | 本层只管"结果能被读"（`--format`），不管"落到哪个文件" | 03 |
| 主题/事件/方法论 | 派生语义，与"取哪几行"正交 | 06 |
| "这个库长什么样"的探索式摘要 | 一次查询的读数不等于库的画像 | 05 |

---

## 4. 判据方向（每条都写清"改坏哪一行会红"）

### 4.1 语义杀（断言红）

| # | 判据 | 改坏哪一行会红 |
|---|---|---|
| **Q-1** | `--where "answer.voteup_count > 100"` 与 `--min-voteup 100` 在同一个库上**逐行相同**（同序、同列） | 把 `--where` 编译成 `>=` / 用 `str()` 比较 / 忘了 `selectivity_of` |
| **Q-2** | 时间窗的 `readings.scanned` 必须是**区间内的行数**，不是"从下界到表尾" | 把 `Between` 编译成两个 `Compare` 的 `And`（实测 3 → 58） |
| **Q-3** | 交换 `--where` 里两个合取支的顺序，`readings.scanned` **不变** | 同上（今天 58 / 29 会红） |
| **Q-4** | 多键排序的 tie-break：`--order=-voteup --limit 10 --offset 0` 与 `--offset 10` 拼起来 == `--limit 20` | 去掉强制的 `kind.src_id` 追加（真库 26 行并列会切错） |
| **Q-5** | `--format tsv` 的输出里，**行数 == 1 + returned**（多行正文不许撑行） | 把 `\n` 不转义直接写（今天 50 行 → 1245 行） |
| **Q-6** | 同一份条件跑两次，`--format json` **逐字节相同** | 往 `query` 里塞墙钟/绝对路径的相对形式 |
| **Q-7** | 跨类时 `--select` 的裸列名歧义 ⇒ **3**，消息含全部候选 | 猜一个 kind（猜了就是"语法过了、结果不对"） |
| **Q-8** | `--author` 收 **hex**（`D-76`），url_token ⇒ **3** 并说"这不是 url_token 的列，要不要先解析" | 维持今天"静默 0 条"的行为 |
| **Q-9** | 空三态的措辞可区分（`comment` 0 行 / 窗口内 0 行 / 谓词筛空）| 三种都退化成"匹配 0 条" |
| **Q-10** | 宽表的 `unmatched` 计数与手工数出来的未命中数相等 | 内连接丢行不计数 |
| **Q-11** | `mm-query "<语句>"` 与 `mm-relational --statement "<语句>"` 输出**逐字节相同** | 两处各留一份编译（"二份实现"） |

### 4.2 崩杀（异常）

| # | 判据 | 改坏哪一行会红 |
|---|---|---|
| **Q-12** | `--kind user --since 2026-04-01` ⇒ 3（不是 `TypeError`、不是 0 行） | 时间窗编译时不查 `created_at` 在不在列集里 |
| **Q-13** | `--where "answer.voteup_count > '100'"` ⇒ 3（不是 0 行、不是 `TypeError`） | 不做类型族归一（今天 `scan_index` 静默 0 行） |
| **Q-14** | `--limit 999999999` ⇒ 3，且**不开始取数**（`row_reads == 0`） | 闸排在取数之后 |
| **Q-15** | 库被另一个进程锁住 ⇒ 2（不是 1、不是 Traceback） | 手写 `MultiModelStore(...)` 绕过 `_open_mm_store` |

### 4.3 变异锚点方向（交给 `scripts/mutation_*.py`）

| 锚点 | 变异 | 期望 |
|---|---|---|
| `_qualify` 的"唯一才补前缀"分支 | 改成"多 kind 时取第一个" | Q-7 红 |
| `Between` 的 `high` 端点 | 改成 `None`（只下界） | Q-2 红（scanned 58） |
| tie-break 的追加 | 删掉 | Q-4 红 |
| tsv 的 `\n` 转义 | 删掉 | Q-5 红 |
| `--author` 的 hex 校验 | 改成"两种都试" | Q-8 红（要的是**拒绝**，不是"两种都试"——试了就有两个口径） |
| `unmatched` 计数 | 恒 0 | Q-10 红 |

### 4.4 夹具必须覆盖的真库难点（`D-84`）

| 难点 | 取值（真库实测） | 为什么必须进夹具 |
|---|---|---|
| 正文**多行** | `answer.body_text`：**62/84 多行**，最多 **181** 个换行（`1994799338472375535`）；`article`/`pin`/`question` **全部单行** | 不转义就撑行（Q-5）；且只有 `answer` 这一类会触发 ⇒ 夹具必须**逐 kind** 有，不能只造一个多行的 `pin` |
| 正文含 `--` | `answer` 1/84、`article` 3/178（合计 4/617） | 用 `--` 当旗标分隔的地方会被注掉 |
| `#` 开头的行 | **0 / 617**（逐 kind 实测） | 今天没有实例 ⇒ `#!` 是按 T4 **待定**处理的硬化，不许把它写成"已在发生的缺陷" |
| 空值 | `article` 356 个 `None` 单元格、`user` 3530 个 | `∅` vs 空字符串 |
| 并列 | `voteup_count` 9 个取值并列、26 行 | Q-4 |
| 单值极端 | `2026-09` 一个月 122/617（19.8%）；中位月 2 条 | 时间窗的"重尾"不是 bug |
| 主码是 19 位整数 | `2031283337189381863` | json 里不许转 float |

---

## 5. 否掉什么（我最想砍的那一条）

### 砍：`querylang` 作为"查询语言"的身份（`mm-query`）

三条理由，全部可判：

1. **它只能表达一条查询**。`FIND` 只认 `answer`（实测 `FIND article` ⇒ 退 1："FIND 目前只支持 answer"）；`FOLLOWING` 必填；`WHERE` 只认 `voteup_count > 整数`（`_min_voteup_from` 对别的形状精确拒绝）。**一门语言能说的句子只有一种**，这不是"刻意的窄"，这是"没有语言"。
2. **那条查询在真库上大概率是 0 条**。实测：
   - `FIND answer FOLLOWING "cao-hao-peng-85" SIMILAR "数据库 索引" TOP 5` ⇒ **0 条**，计划里 `m = 0`，退 **0**。
   - 出度最大的用户 `35-92-93-8`（21 个关注对象）⇒ 能看到 **12** 条 answer，其中 `voteup>100` 的 **1** 条；
   - `canglimo` / `gkcw2f`（各 20 个关注对象）⇒ **0** 条。
   - 而 `min_voteup` 的缺省值是 **100**。
   ⇒ 一个研究者第一次敲 `mm-query`，最可能的体验是"这个库是空的"。
3. **它是 `mm-hybrid` 的第二入口**。它自己的 docstring 原话："它做的事**和 `mm-hybrid` 一模一样**"。⇒ 两份入口、一份能力：用户得先猜该用哪个，而两者给的计划行逐字相同。

**替换路径**（不是删掉了事）：

- **保留文法骨架**：`EXPLAIN` / `FIND` / `WHERE` / `TOP` / `PLAN` 都是好词，且"整条语句可以复制粘贴复现"这件事有价值。
- **改三处**：`FIND` 收全部 kind（可多个）；`FOLLOWING` 从**必填**改成可选子句 `IN FOLLOWEES OF "<url_token>"`（写了才套图过滤，走 `_resolve_follower` + `InSet`，与今天 `_relational_candidates` 同一条路）；`WHERE` 交 `predicate.parse`（删掉 `_min_voteup_from` 那套形状检查）。
- **加四子句**：`SELECT` / `ORDER` / `SINCE` / `UNTIL`。
- **一个编译产物**：`mm-query` 保留为 `mm-relational --statement` 的别名一版，判据 Q-11 钉"逐字节相同"；下一轮删别名。

> 这条否掉的不是"语句"，是**"单形状"**。同一份文件里那句"宁可窄而真，不要宽而假"我完全同意——
> 只是它今天窄到了**只有一个答案**，而"真"的那一半在 `executor` 手里，没人接上去。

### 顺带否掉的两件

| 物件 | 处置 | 理由 |
|---|---|---|
| `_relational_summary_column()` 的"只给一列" | **降级为缺省投影**（`--select` 不给时的缺省值），不再是唯一可能 | §2.9 ②：排序键不在投影里，结论不可核验 |
| `mmcmd/events.py::_day_bounds` / `_timestamp_of` 的**位置** | 搬到 `mmcmd/_time.py`（一处实现两处引用） | 时间窗必须有唯一一份；放在 `src/sentidb/mmcmd/events.py` 里就意味着"第二个用它的人得从时间线里 import" |

### 不砍（明确保留，并说明为什么）

- `mm-hybrid` / `mm-vector`：排序检索是另一种操作（"最像的 N 条"没有"哪些行"这个语义），保留。
- `mm-timeline`：桶计数有用，且它的窗口实现要被本设计复用，不能让两处漂移。
- `relational`（SQLite）：**不砍，但也不长**。它服务的是 doc 库迁移那一路（`D-76` 的语境），
  在 `--db` 指向一个不存在的文件时它会报错（不是静默），所以它不是"假读数"来源；但**它的四个旗标不该有第二套语义**——mm 侧实现时按"语义照搬、实现不共享"，并加一条判据：同一个谓词在两个侧上（同一个库的快照 vs SQLite 导出）给出**同一批 src_id**（如果将来真有人做那个导出）。

---

## 6. 越界到引擎：三件必须在这一层改

### 6.1 主码要能当连接键

**问题**：`user` / `answer` / `question` 的 `src_id` **没有索引**（`indexed_columns` 实测）。`execute_join` 的每次探测走 `executor.execute(kind.src_id = k)` ⇒ 无索引可用 ⇒ 每次探测把整表 1139 行**逐行 `json.loads`**。`answer⋈user` = `fetches['user'] = 9112`（8 个作者 × 1139 行），**201.10 ms**。

对照：同一件事手工做是 8 次 `get_row`（每次 0.181 ms）= **1.45 ms**。`get_row` 快**不是**因为它是 O(1)（它没有主键索引，`_row_ids_of` 也全表扫），而是因为它只读行号、只解析命中那一行。

**改法（三选一，我倾向 ①）**：
① 给每个 kind 的 `PK_COLUMN` 建索引（派生结构，`rebuild_indexes()` 会重建，`verify()` 会逐条核对）⇒ 探测从"扫全表"变成"查索引"；
② `executor` 在"谓词是 `kind.PK = 常量`"时走 `store.get_row`（不加索引，只加一条快路径）；
③ 两者都做（① 让 `get_row` 也变快，② 让连接不再重新发明"主码等值"这件事）。

**判据**：`fetches['user']` 从 9112 降到 **8**，且 `answer⋈user` 的 84 行结果**逐行不变**（与 T0 基线逐列相等）。

### 6.2 谓词语言需要一个区间节点

**问题**：`predicate` 只有 `Compare/And/Or/Not/InSet`。时间窗只能写成两个 `Compare` 的 `And`，
而 `_pushdown_of` 只取一支 ⇒ 实测 **58 / 29 / 3**（顺序不同代价不同）。

**改法**：加 `Between(field, low, high)`（左闭右开，与 `scan_index(low, high)` 的语义**逐字相同**），并且：
- `translate.to_sql` 必须也认它（否则又回到"渲染得出来、执行不了"——`src/sentidb/relational/executor.py` 的模块 docstring 记着的第 ⑨ 条就是这个病）；
- `executor._pushdown_of` 认它为一个完整区间；
- `predicate.parse` **不新增语法**（不给用户写 `BETWEEN` 的口子）：`Between` 只由 `--since/--until` 编译产生，这样谓词语言的表面语法一个字不变。

**判据**：Q-2 / Q-3；另加一条"`Between` 与等价的 `And` 在**任意**数据上给出同一批 src_id"（语义等价，代价不同）。

### 6.3 类型族不一致必须报错，不许静默 0 行

**问题**：`scan_index(..., low='100')` ⇒ **0 行**（不报错）；而 `str` 比较会给出**错误但非空**的 72 条（正确 39）。

**改法**：`scan_index` 在 `low`/`high` 的类型族与**该列已存值**的类型族不一致时抛 `ValueError`（现在的检查只比 `low` 与 `high` 两个端点之间，不比"端点 vs 列"）。查询层则在编译期按 `column_statistics()` 的列类型把字面量归一，于是正常情况下走不到那个异常。

**判据**：Q-13；另加"`scan_index(kind,col,'100')` 与 `scan_index(kind,col,100)` 在 `voteup_count` 上 **不可能**一个 39 一个 0 且都不报错"（今天会）。

---

## 7. 反例（我会怎么错）

| 我的判断 | 怎么被推翻 |
|---|---|
| "跨类合并成一张表是刚需" | 若真实用法是"每类各出一张表"，那跨类合并反而制造 `∅`（`answer` 没有 `like_count` 之类）。**反证方式**：看 04 的分析是否按 kind 分开算——若分开，则 `--kind` 多值应改成"多次查询"而不是"一张宽表" |
| "宽表（`user.name`）是刚需" | 若研究者在 84 行上更愿意自己 `mm-relational --id` 逐条看（因为要读正文），则 `--select` 的价值只剩"导出"。**反证方式**：数一下 `webpages/query.py` 里有多少处需要作者名——若页面自己就是靠 `--id` 补的，说明这条路已经有人在走 |
| "`--json` 比 `--format tsv` 重要" | 若下游（04/03/06）都只吃 CSV，则 tsv 才是主形态。**反证方式**：看 `webpages/query.py::_csv_cell` 已经在产 CSV ⇒ csv 可能才是要的第三形态 |
| "主码索引值得建" | 若生产库是 5 万行、连接只在 84 行基表上跑，201 ms 也许可接受——那这条就是"优化"不是"缺陷"。**反证方式**：`user` 表在真库 1139 行、生产 12.6 万行（`querylang` docstring 的读数）⇒ 12.6 万行 × 每次探测 = 每次连接 12.6 万次回表，那是**秒级起**。这一条我保留但标"待生产库读数确认" |
| "砍 `mm-query` 不痛" | 若 P17 的 tab 1 与既有测试大量依赖它的语法，砍别名会牵连覆盖矩阵。**反证方式已做了一半**：`tests/test_querylang.py` 有 **16 个** `def test_`（实测 `Select-String '^def test_'`）；但"这些用例里有多少会在别名删除后失去意义"本轮未逐条分类，登记为待查 |

---

## 8. 待定项（我在实施中拍板，拍完写回这里）

| # | 待定 | 倾向 |
|---|---|---|
| **T1** | 跨类合并成一张表，还是每类一张表？ | **一张表**（`kind.column` 的键空间天然允许），但 `--kind` 多值上限与 §3.4 那张表一致（≤6），且必须给 `per_kind` 分母 |
| **T2** | `--count-only` 与 `--limit 0` 并存？ | **并存**。`--limit 0` 是既有语义（不动），`--count-only` 是它的可读别名；两者输出必须逐字节相同 |
| **T3** | `--select` 不给时的缺省列 | 沿用 `_relational_summary_column()` 的那一列，**再追加 `kind.src_id`**（今天已经有 src_id）**与排序键**（§3.4 的强制追加） |
| **T4** | 说明行前缀 `#` → `#!` 是否算破坏既有契约 | **算**（所以要写进 DECISIONS），但**今天不是修缺陷**：实测「以 `#` 开头的正文行」是 **0/617**。它是低成本硬化——一旦有下游按 `#` 解析就改不动了。实施前先重跑这条统计，若真库变了就以那次读数为准 |
| **T5** | `--where` 的字段要不要允许**不带 kind 的裸列**（单 kind 时） | **允许**（`querylang._qualify` 已经这么做过一次，且理由成立：表由 `--kind` 定了） |
| **T6** | `--statement` 与旗标同时给 | **3**（互斥）。两个都收会引出"谁覆盖谁"的第二条规则 |
| **T7** | 是否给 `--order` 支持表达式（`length(body_text)`） | **不做**。它会把"排序"变成第二个表达式语言；要它的人应该用 04 的分析 |

---

## 9. 探针清单（每个读数出自哪个脚本）

全部在 `_scratch/p01/`（`_*/` 在 `.gitignore` 里，故不入库；重跑需要真库 + `HF_HUB_OFFLINE=1`）。
这一节存在的理由只有一条：**任何一个数字都要能回到一条命令**。

| 脚本 | 产出哪一节读数 |
|---|---|
| `_scratch/p01/p01_base.py` | §2.0 基线：kinds / 行数 / 索引列 / 节点边数 / head / committed_at / dim / 版本记录 |
| `_scratch/p01/p02_time.py` | 时间列与索引可用性（被 `p11`/`p14` 取代，保留作交叉核对） |
| `_scratch/p01/p03_join.py` | 作者关联、`author_id` 形态（hex vs url_token）、宽表 1+N 代价 |
| `_scratch/p01/p04_types.py` | 值类型分布、`scan_index` 的类型族陷阱（int vs `'100'`）、谓词执行器在真库上跑通 |
| `_scratch/p01/p05_join_real.py` | `answer⋈user` / 三表连接的 `fetches` 与计划步、`ORDER BY`/`LIMIT` 缺席 |
| `_scratch/p01/p06_pk.py` | 主码访问代价、1+N、`is_org` 取值 |
| `_scratch/p01/p07_opts.py` | 13 条查询相关命令的**参数表面**（谁有 `--json`、谁有 `--since`） |
| `_scratch/p01/p08_shape.py` | 作者分布（8 个）、`voteup` 并列（9 值/26 行）、出度分布、`mm-query` 可达集 |
| `_scratch/p01/p09_index_use.py` | `row_reads`：全表扫 84 vs 索引 39；`_relational_candidates` 是唯一的 executor 生产调用方 |
| `_scratch/p01/p10_range.py` | 时间窗下推：58 / 29 / 3；`predicate` 的节点类型枚举 |
| `_scratch/p01/p11_months.py` | 逐月分布（注意：该脚本的标题里那个「433」是我硬编码写错的标签，**真值是 `p14` 的 617**） |
| `_scratch/p01/p12_refs.py` | 引用完整性 84/84、84/84、178/178、271/271；内连接行数 |
| `_scratch/p01/p13_cost.py` | 代价表：`all_rows` / `scan_index` / `get_row` / 两种连接 / `vector_top_k` |
| `_scratch/p01/p14_recount.py` | `created_at` 覆盖 **617/617**（0 缺失）+ 逐月求和与总量对账 |
| `_scratch/p01/p15_median.py` | 中位月 2 条、均值 6.71、2026-08+09 = 28.4%、2026-09 = 19.8% |
| `_scratch/p01/p16_body.py` / `_scratch/p01/p17_hash.py` | 正文换行（`answer` 62/84 多行、最多 181）、`--` 与 `#` 开头的行（`#` 为 **0/617**） |

> ⚠️ `p11` 那条自我订正**故意留在这里**：第一版把总数当成 433 写进了标题（那是手写常量，不是算出来的），
> 后来 `p14` 逐 kind 重数得 **617**，`p11` 的月份求和也自证是 617。spec 里所有 617 / 19.8% / 28.4%
> 都来自 `p14` / `p15`；如果谁在别处看到 433，那是没订正的旧稿。

---

## 10. 交接（给 03 / 04 / 06 的三句话）

| 给谁 | 一句话 |
|---|---|
| **03 导出与交付** | 本层负责**把结果变成可读结构**（`--format tsv/json`，`columns` 与 `rows` 对齐、数字保持字符串）；**写到哪个文件、叫什么名、要不要清单**归 03。请不要在 03 里重写一层"取数"，`--format json` 已经是那个接口 |
| **04 分析与统计** | 本层给的是**分母**：每一行输出都带 `scanned / matched / total / per_kind`。04 的任何比率、分位数、置信区间都应该拿 `matched`（不是 `total`、更不是 `returned`）当分母，并在输出里写出来；`mm-timeline` 的分母是"有向量的行"（`answer` 83/84），**与 `mm-relational` 差 1**，两处并排出现时必须能解释这 1 条 |
| **06 可复现与产出物** | 复现一条查询需要三样，本层都给了：`query`（含缺省值的完整条件）、`window`（与 `mm-timeline` 逐值相同）、`readings`（这次真的读了什么）。**没有墙钟、没有随机序**⇒ 同库同条件两次跑出的 json 逐字节相同（判据 Q-6） |

---

## 11. 实施记录：与设计的偏离（2026-11-08，D-95）

> 只写**与上文不一样**的地方与**为什么**。每一条都能回到一个读数或一条判据；
> 判据在 `tests/test_query_face.py`（29 条），红的样子写在各用例的 docstring 里。

### 11.1 已经做到的（与设计一致）

| 设计条目 | 实现位置 | 真库读数 |
|---|---|---|
| `--since/--until` = 上海自然日、含首含尾、打 `created_at` | `cli._window_node` + `Between` + `mmcmd.events._day_bounds` | 2026-04-01..04-30 的 `answer`：**3 行**，`row_reads=3`，走 `idx_answers_created` |
| `--where` 走 `predicate.parse`，裸列名唯一时自动限定 | `cli._where_node` / `_qualify_bare_where` / `_rewrite_fields` | `--where "voteup_count > 100"` 与 `--min-voteup 100` 同一批 **39 行**（`row_reads=39`，走 `idx_answers_voteup`） |
| 时间窗是**一个区间节点** | `Between(field, lo, hi)` | 交换合取支顺序，`scanned` 不变 |
| `--join` 宽表（主码快路径） | `relational.join.execute_join` | `answer⋈user`：84 行 × 2 列，`row_reads = 84 + 8`（8 = 去重作者）；"1+N 次 `--id`"那条路是 85 次命令 |
| `--json` 整份可解析 | `cli._relational_render` | 六个顶层键 + `readings` 七键；同条件两次**逐字节相同**；19 位主码是字符串 |
| 三种空态措辞分开 | `cli._relational_empty_note` | `comment` 0 行 / 窗口内 0 行（附全库跨度）/ 谓词筛掉 3 行 —— 三条**两两不同** |
| `mm-query` 降级为 `--statement` 的同一编译产物 | `cli._run_statement`（两条命令都调它） | 旧写法与关系语句**各一组**：stdout + stderr 逐字节相同 |
| §4.5 ①：`--author` 收 hex 也收 `url_token` | `cli._author_value` | 真库同一个人：hex ⇒ **12 条**；`35-92-93-8` ⇒ **12 条**（修前 **0 条且退 0**） |
| §4.5 ②：旧语句仍按原样工作 | `cli._run_hybrid_statement`（原文照搬） | 真库 `FIND answer FOLLOWING "35-92-93-8" … SIMILAR "数据库 索引" TOP 3` ⇒ 1 条 + 计划行，与修前逐字相同 |

### 11.2 偏离（逐条给理由）

| # | 设计说 | 实际做 | 为什么 |
|---|---|---|---|
| 1 | §3.4 规则 1：列名**一律** `kind.column` | **缺省投影**（不给 `--select`）仍是 `src_id` + 摘要列 | 网页 `db_views._parse_list` 用 `_column_starts(header, ["src_id", summary])` 定位列，`test_admin_read` 的 A20–A24 也按这两列读。改成 `answer.src_id` 会让那条解析器**静默**退回"每行一个编号"那一支——一次真实的假读数。给了 `--select` 才切到 `kind.列` |
| 2 | §3.4：`--order` 的键**强制追加**到投影末尾 | 只在**给了 `--select` 或开了 `--json`** 时追加 | 同上：缺省两列是既有契约（网页会把追加出来的第 3 列并进摘要格）。`--json` 一定追加，所以"按看不见的列排序"在机器可读那一侧不成立 |
| 3 | §3.2 规则 2/3：裸列名在多个 kind 里都有 ⇒ 候选 | `--select` 照办（⇒ 3）；**`--where` 更严**：谓词里的每一列必须在**每一个**选中 kind 里都有，否则 3 | 谓词是**行条件**：一个 kind 没有这一列时，"不满足条件"与"没这一列"在读数上分不开。要按 `question_id` 过滤就只查 `answer`——消息里直接给出 `--kind answer` |
| 4 | §3.3：`selectivity_of=stats.selectivity_of` 注入 | **没接**（`executor.execute` 用缺省上界 1.0） | 实测：同一个窗口在 `selectivity=1.0` 与 `0.036` 下 `row_reads` **都是 3**（下推已给出精确区间，估计只影响 `est_rows` 那个展示数）；接上它会让**每一次**查询多一趟 `column_statistics()`（生产库实测 1.036 s），并污染 `scanned` 这个读数 |
| 5 | §3.6：`skipped.no_time` / `bad_time` 的行为"该行不入选，计数" | **不这样做**：`created_at` 不是数字的那一行会让这次查询**明确报错** | 让时间窗"跳过坏行并计数"等于给执行器加第二条 NULL 语义，而 `relational/executor.py` 不在本轮的改动面内（引擎已交付 `b68ebca`）。现行行为不是静默：它给一句中文（"区间比较做不了：这一行里是 str"）并退 1 |
| 6 | §3.6：`unmatched.<kind.col→kind>` 计未命中的连接行 | **没实现**（`--json` 里没有这个键） | `join.execute_join` 不返回它；要数就得把基表重扫一遍，那会让 `scanned` 变成两个数。真库今天未命中是 **0/84、0/178、0/271**（§2.8），所以这个缺口今天没有读数被它影响；夹具里"缺作者"的情形会**少一行**——这一点写在这里，而不是编一个 0 |
| 7 | §3.5 形态 B：`--format tsv` | **没做**，只做了 `--json` | 硬伤是"50 条记录 = 1245 行文本"，两条路都解决它：① 表格形态**逐格转义**（`\n`⇒`⏎`、`\t`⇒`⇥`，本轮已做；`--limit 50` 的输出行数 = 1 + 50 + 说明行）；② `--json` 整份可解析。tsv 是**再加一种**渲染，不是解决缺陷的必要条件——留给 03 真需要 `cut -f3` 的那一天，届时它必须建在同一份转义实现上 |
| 8 | §3.4：`--count-only`、`--max-rows` 两个旗标 | `--limit 0` 沿用（不加 `--count-only`）；上限做成常量 `RELATIONAL_MAX_ROWS = 10000`（不加 `--max-rows`） | 同一件事两个旗标会引出"两个都没给时是多少"，而 `--limit 0` 已经是既有语义；上限是**闸**不是旋钮，可调就等于"把闸拧开" |
| 9 | §3.4：跨类时行里怎么记"这是哪一类"没说 | 新给一列 `kind`（只在 `--kind` 多值且没给 `--select` 时出现） | 不给的话跨类结果里 `src_id` 是两个身份空间的并集，读者分不清哪个编号属于哪类 |
| 10 | §3.6 第一条空态的措辞里 kind 是 `answer 84 / article 178 / …` | 同一句话，但顺序 = **库的声明序**（`user / question / answer / article / pin / comment`） | 与 `mm-info`、`mm-events` 的逐 kind 顺序同一份（`store.kinds()`），不另抄一个字典序 |
| 11 | §3.2：语句形态写 `ORDER -voteup` | 语句里写 `ORDER voteup_count DESC`（`ASC`/`DESC` 后缀） | `querylang._tokenize` 不认**行首**的 `-`（`-5` 是数字、`-voteup` 不是任何一类）。旗标形态仍是 `--order=-voteup`；两种写法的换算只有 `cli._order_spec_from_statement` 一处 |
| 12 | §3.2：语句形态的子句语法 | `WHERE` / `SELECT` / `ORDER` / `SINCE` / `UNTIL` 一律**取原文子串**，语言层不解析 | 与 `WHERE` 今天在混合语句里的做法同一条：谓词归 `predicate`、日期归 `_day_bounds`。语言层多一套解析器就是第二份真值 |
| 13 | §5：`FOLLOWING` 改成可选、可考虑新拼法 `IN FOLLOWEES OF` | `FOLLOWING` 在**混合语句**里仍然必填（`parse_query` 一个字没改）；关系语句里**没有**这个子句 | `tests/test_querylang.py` 的 17 条拒绝用例钉着"没有 FOLLOWING ⇒ 报 FOLLOWING"与"`FIND user … SIMILAR` ⇒ 只支持 answer"——那是**混合**语句的契约，本轮不许改（它们不是本 Task 的判据面）。关系语句用 `--where "author_id in […]"` 表达同一件事。新拼法没做：两套拼法 = 两套边界规则 |
| 14 | §2.4 / T1：把 `_day_bounds` / `_timestamp_of` 搬到 `mmcmd/_time.py` | **没搬**。`cli` 从 `mmcmd.events` **import 同一份**（`_day_bounds` / `_timestamp_of` / `TZ_NAME` / `_utc_offset_text`） | `mmcmd/` 不在本轮 C5 的可改文件里（`git status` 显示 `mmcmd/events.py` 当时干净，但改它就要新建 `_time.py` 并同步四个模块的 import）。"一处实现两处引用"的目标已经达成（`cli.py` 里没有第二份自然日换算），**位置**留待 A 组做——搬的时候 `cli` 这一侧的 import 不用动 |
| 15 | §3.2：`--statement` 与旗标互斥 ⇒ 3 | 照办；另把 `--limit/--offset` 的**非缺省值**也算"旗标" ⇒ 3 | 语句自己用 `TOP` 说行数；两个都给时"谁覆盖谁"没有唯一答案。缺省值（50 / 0）不算：否则两条命令无法逐字节相同 |
| 16 | `mm-query` 的 `--embedding` 缺省 hash | **不变** | 真库是 bge 建的，所以 `mm-query` 在它上面必须给 `--embedding bge`（修前就是这样）。`mm-relational --statement` 的参数表里**没有** `--embedding`（`test_a26` 钉着），它按**库记录**的模型建（`_recorded_embedding_flag`，与 `mm-corpus-*` 同一条"库是权威"）；同一个库上两条命令拿到同一个模型，判据因此逐字节成立 |

### 11.3 两条纪律的执行记录

* **判据先看红**（手工改坏 → 贴失败消息 → 改回）：

  | 改坏的那一处 | 红的那一条 | 失败消息（原文截断） |
  |---|---|---|
  | `_window_node` 的 `high` 恒 `None` | `test_the_window_reads_only_the_rows_inside_it` | `assert 5 == 4`（`matched: 5` vs 窗口内 4） |
  | `_relational_empty_note` 恒 `return None` | 三条空态用例 | `assert 'answer' in 'src_id  body_text\n#! 查询：kind=comment…'` |
  | `_cmd_mm_query` 多打一行 | `test_the_two_entry_points_produce_the_same_bytes` | `+ # mm-query 自己的那一份编译`（两段输出只差这一行） |

* **没有第二份实现**：`--where`→`predicate.parse`、时间窗→`mmcmd.events._day_bounds` + `predicate.Between`、
  取数→`executor.execute`、宽表→`join.execute_join`、`--kind` 压平→`mmcmd.events._flatten_kinds`、
  `--join` 三段式→`_parse_joins`、数字优先排序→`_order_value`、模型旗标→`_EMBEDDING_FLAGS`。
  `cli.py` 里**新写**的只有三件：谓词字段的命名空间改写（`_qualify_bare_where` / `_rewrite_fields`）、
  字面量类型族的编译期检查（`_check_literal_family`）、渲染与三种空态措辞。
