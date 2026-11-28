# 研究工作面 05 · 探索与理解数据

> 领地编号 05。本文回答一个问题：**一个研究者拿到这份库，在建模之前，怎么知道它长什么样、能问什么、哪里缺。**
> 所有读数来自真库 `_scratch/bge/mm` + `_scratch/bge/app.db`（2026-11-08 实测，探针在 `_scratch/probe05_*.py`）。
> 本轮**不写实现代码**、不改 `src/`。

---

## 0. 一句话

**今天这个库能告诉你它有多大（`mm-info`）、结构对不对得上（`mm-verify`）、每列有几个取值（`mm-stats`），
但它不告诉你——你的 1139 个用户里只有 28 个写过东西、8 列一个值都没有、发布时间横跨 12 年而观测窗只有 3 秒、
"粉丝数"这一列在你唯一关心的那 39 个人身上全是空的。**

这一块要交付的不是"更多统计"，是**一张可复算的可行性判据**：让研究者在写第一行分析代码之前，
就知道哪些问法在这份数据上**有答案**、哪些只能**答一半**、哪些**根本没有答案**，以及每一个"没有"卡在哪个读数上。

---

## 1. 判断：这块要解决什么、改哪一层

### 1.1 问题不在"缺统计命令"，在"缺席没有名字"

现状的九处读数（`edge_count` / `node_count` / `vector_rows` / `vector_dead_records` /
`version_index_size` / `orphan_tail_bytes` / `column_statistics` / `committed_at` / `temporality_gaps`）
已经全部接出来了（D-74）。**再往上加读数不会解决问题**，因为现在的问题不是"数字不够"，是：

> 一个数**没有**的时候，界面上看起来和"这件事不存在"一样。

实测：64 个声明列里 44 个有读数，另外 20 个**从表里消失**。这 20 个消失的原因有三种，
而界面对三种原因给出的是**同一句话**（`db_views.py:1943` 的「还没有行」）：

| 消失原因 | 列数 | 实测例子 | 界面上现在说 |
|---|---|---|---|
| 这一列 1139 行**全是 NULL** | 8 | `user.voteup_count` | 「还没有行」——**假话**（表里有 1139 行） |
| 这一列不同取值 **> 1024** | 3 | `user.src_id` / `url_token` / `name` | 「还没有行」——**假话** |
| 这一类**一行都没有** | 9 | `comment.*` 全 9 列 | 「还没有行」——这句对 |

三种"没有"必须是三个名字。这是本设计的第一个支点。

### 1.2 第二个支点：`n_rows` 不是表行数

`optimizer/stats.py:567` 的 `n_rows = sum(seen.values())` —— 它是**有值的行数**。
但 `mm-stats` 的表头就写 `n_rows`，P18 渲染成「1100 行」。

实测：`user.follower_count` 的 `n_rows = 1100`，而 `活行 user：1139`。
**39 行是空的，任何界面都不说。** 一个研究者拿 1100 当分母算缺失率，会算出 0%。

### 1.3 第三个支点：这份数据的"观测窗"和"内容时间"是两个时间，而它们从没并排出现过

- 内容时间：`question.created_at` 从 **2014-04-03** 到 **2026-09-29**（跨 4562 天 / 44 个月）。
- 观测窗：`commits.log` **只有 2 条**，相隔 **3 秒**（2026-11-08T09:46:36+08:00 → 09:46:39+08:00）。

这两件事放在一起，得出一个硬结论：**这份库里不存在"观测序列"**。
所有 1756 行都是在同一个 3 秒里入库的；「一件事怎么起来、怎么扩散、怎么落下」在数据上**不可观察**，
因为同一批数据只有一个时间点。而这个判断今天**没有任何命令能做**——`mm-stats --commits` 会给入库时间，
`column_statistics` 会给 `created_at` 的分桶，但两者的距离在界面上是无穷远。

### 1.4 改哪一层：新开一个只读分析层，**不碰** `column_statistics`、**不碰** `mm-stats`

这是本设计的核心裁定，理由三条：

1. **契约相反。** `column_statistics` 的契约是"估计用的近似，**允许没有**"——
   `_NO_COLUMN_STATS` 那句「这一列没有列统计」是它**故意**留给 `mm-explain` 念的；
   `n_distinct = 0` 表示"没数"；`COLUMN_VALUE_LIMIT = 1024` 让它**主动丢掉**列。
   画像是相反的契约：**一格都不许丢，缺席本身是一条读数**。把两种契约塞进一个返回类型，
   必然有一边被写坏（要么估计器被迫为画像的完整性付代价，要么画像继承了"丢掉是合法的"）。

2. **代价相反。** `column_statistics()` 被**每一次查询**触发（`selectivity_of` 一次查询问几百次），
   它的缓存粒度是"两次失效点之间"（`multimodel.py:1859`）。画像要算精确分位数与精确不同值，
   O(n log n)、并且必须**每次都是一份新的**（它是一次审计，不是一个估计）。放进查询路径上，
   等于让每条 `mm-query` 为一份审计买单。

3. **产物相反。** `column_statistics` **不落盘**（`optimizer/stats.py:598` 明写：带列统计就报错），
   因为它是内存估计。画像是一份**研究产物**：要能存、能 diff、能在论文附录里贴。
   两者的生命周期不同。

同样**不扩展 `mm-stats`**：D-74 已经钉死它的九个读口、两个句柄口径与 `--json` 形状，P14/P18 都解析它。
而且它现在的 `--json` 是 **1,070,594 字节**，其中 **99.1% 是 7 个长文本列的全量取值**
（`answer.body_html` 一列就 513,487 B）。往这上面加画像字段，是给一份已经看不完的输出再加 20 列。

**所以：新模块 `src/sentidb/profile.py`（采集器，纯函数）+ `src/sentidb/mmcmd/profile.py`（一条命令）+ `/db/profile`（一页）。**

---

## 2. 现状证据（逐条实测）

编号 EC-xx 在计划里被逐条引用为判据的依据。**每条都给了退路：这条读数拿不到时该写什么。**

### EC-01 缺席的三种原因被压成一句「还没有行」

```
$ mm-stats --json | jq '.statistics.columns | length'   → 44
声明列（schema.json 六类之和）                          → 64
差额                                                    → 20
  全空 8 列：user.voteup_count / thanked_count / found_via
             answer.excerpt / like_count / favorite_count
             article.voteup_count / comment_count
  不同值 >1024 3 列：user.src_id / url_token / name（各 1139 个不同值）
  零行 9 列：comment.*
```
`mm-stats --kind comment` 打的是「列直方图（0 列）：（无：**这个库里还没有可统计的列**）」——
主语错了：库里有 64 列，是**这一类** 0 行。

### EC-02 `n_rows` 是有值行数，缺失数不存在

| 列 | `n_rows`（有值） | `活行` | 缺失 |
|---|---|---|---|
| `user.follower_count` | 1100 | 1139 | **39** |
| `user.answer_count` | 1102 | 1139 | **37** |
| `user.articles_count` | 1102 | 1139 | **37** |

P18 把 1100 渲染成「1100 行」（`db_views.py:1946`）。

### EC-03 空串被当成空值，真缺失被当成 0

`db_views.py:1794` 的 `_empty_bucket` 把 `values` 里的 `""` 键数成「N 个空值」。
实测 `user.headline`：**418 个空串**（36.7%）、715 个不同值、真 NULL **0** 个 ⇒ 页面会说「418 个空值」。
反过来 `user.voteup_count` 有 **1139 个真 NULL**、0 个空串 ⇒ 页面一个字不说（它整列不在表里，见 EC-01）。
**同一个词「空值」在这一页上有两个互斥的含义。**

### EC-04 数值列的不同值恒显示 0

`ColumnHistogram.n_distinct` 走分桶那条路时是 **0**（`optimizer/stats.py:578`，docstring 写明"是 0 而不是零个"）。
实测 44 列里 **23 列是分桶**，`n_distinct` 全为 `0`，包括最有信息量的几列：

```
user.follower_count    n_distinct=0    ← 实际 750 个不同值
answer.created_at      n_distinct=0    ← 实际 84
answer.voteup_count    n_distinct=0    ← 实际 67
answer.question_id     n_distinct=0    ← 实际 84（而这一条恰好证明"每问恰好一答"）
```

### EC-05 分布只有桶数、没有桶边界

人读形态对 23 个数值列只印「分桶 16 段」（`db_views.py:1802` 的 `_shape_text`）；
`edges` / `counts` 只在 `--json` 里，而 P18 的 `_bars`（`db_views.py:1842`）画的是 16 根**无刻度**柱。
⇒ **时间覆盖率在任何界面上不可读**：

| kind | `created_at` 覆盖 | 跨度 | 有内容的天数 | 最密 5 天占比 |
|---|---|---|---|---|
| question | 2014-04-03 → 2026-09-29 | 4562 天（44 个月） | — | — |
| answer | 2018-10-24 → 2026-10-01 | 2899 天（21 个月） | 62 | 22.6% |
| article | 2016-09-20 → 2026-10-01 | 3664 天（45 个月） | 156 | 9.0% |
| pin | 2020-05-01 → 2026-10-03 | 2345 天（50 个月） | 196 | 9.2% |

### EC-06 观测窗只有 2 次提交、3 秒

```
commits.log:  seq=1 @ 2026-11-08T09:46:36+08:00
              seq=2 @ 2026-11-08T09:46:39+08:00
head=2  next_seq=3
version_index_size = 1756  ==  全部活行之和（84+84+178+271+1139）
```
最后一条是关键：**每个实体恰好一条版本区间 ⇒ 这份库里没有编辑史、没有改名史**（`mm-history` 每次都会只给一版）。
内容最晚 2026-10-03，首次入库 2026-11-08 ⇒ 入库比最新内容晚 **36 天**。

### EC-07 没有任何一条命令能做时间过滤

- `mm-query` 的 `WHERE` **只支持** `voteup_count > N`（help 原文：「写别的会当场报错」）。
- `mm-relational` 有 `--order created_at`，**没有** `--since` / `--until`。

⇒ 在知道窗口之后，"只看 2026-09" 这件事**做不到**。这是 EC-05 的下游，但它决定了画像的落点（见 §5.4）。

### EC-08 向量覆盖率按 kind 不可见

```
活向量 616  ==  question 84 + answer 83 + article 178 + pin 271
可向量化实体 617
差额 1     ==  answer/2087594052220932233（body_text == ""）
```
没有任何命令回答"哪条实体没有向量"。`mm-verify` 报「实体：验了 2907 条，0 处缺口 / 结论：没发现问题」——
按它自己的口径（**没有文本的实体不欠向量**，裁定①）这句话是对的，但读者会读成"数据没问题"。

### EC-09 引用完整性没有任何人查

```
pin.source_pin_id  有值 2 条 → 悬空 1 条（1917192586822660245 不在 pin 里）
answer.author_id / question_id、article.author_id、pin.author_id、comment.*  → 悬空 0
```
`mm-verify` 只对拍"派生结构 vs 事实来源"，不看外键。一次 repin 遍历会**静默**少一条边。

### EC-10 类别不平衡不可见，零方差列长得跟别人一样

| 列 | 分布 | 正例 |
|---|---|---|
| `answer.is_collapsed` | {0: 82, 1: 2} | **2** / 84 |
| `pin.state` | {normal: 269, muted: 2} | **2** / 271 |
| `article.is_paid` | {0: 160, 1: 18} | 18 / 178 |
| `pin.repin_count` | {0: 267, 1: 4} | **4** / 271 |
| `pin.is_deleted` | {0: 271} | **1 个取值（零方差）** |
| `user.gender` | {-1: 383, 0: 273, 1: 483} | `-1` 是"未填"，**不是第三性别** |
| `user.detail_state` / `depth` | full/list 39/1100、0/1 39/1100 | 两列**同一条信息的两份副本** |

`mm-stats` 会打「取值 {0: 82, 1: 2}」，但不会说"这份数据做不了分类"。

### EC-11 内容作者只有 28 人，而用户表有 1139 行

```
answer  84 条 / 8 个作者（第一名 12 条 = 14.3%）
article 178 条 / 11 个作者
pin    271 条 / 26 个作者
三类合并 533 条 / 28 个作者 = user 表的 2.5%
```
"用户行为"这一层的数据支持是 **28 个人**，不是 1139 个。没有任何界面把 533 与 1139 放在一起。

### EC-12 缺失是结构化的（MNAR），而且刚好把作者集排除在外

```
depth=0 / detail_state=full : 39 人，follower_count 缺 39/39，answer_count 缺 37/39
depth=1 / detail_state=list : 1100 人，follower_count 缺 0/1100
28 个内容作者 ⊂ 这 39 人（28/28 全在里面），11 人没写过东西
```
⇒ 唯一有 `follower_count` 的 1100 人，**一个都没写过本库里的内容**。
任何"粉丝数 vs 产出"的散点，要么只剩 0 行，要么被迫用 1100 个非作者。
**这不是随机缺失，是爬取深度决定的系统性缺失。**

### EC-13 重尾离群没有护栏

```
user.follower_count  n=1100  p50=451  p90=86,945  max=389,212,315（知乎日报）
                     mean=418,267 —— 是中位数的 927 倍；去掉 Top1 后 mean=64,497（差 6.5 倍）
                     >=1e8 的 1 人，>=1e6 的 14 人
answer.voteup_count  n=84  p50=94  p90=951  max=5579  Top10 占全部赞 61.2%，Top1 占 18.9%
```

### EC-14 同一个"用户"三种键，错的那种静默返回空

```
mm-query  FOLLOWING  收 url_token（"35-92-93-8"）
mm-graph  --from     先 url_token、再 src_id 兜底
mm-relational --author  帮助文字写「那里存的是 url_token，不是 hex id」
                        实测列里是 32 位 hex（018591f0a41ff6ffcdf9b634a39eabd9 == user.src_id）
                        传 url_token ⇒ 「匹配 0 条」+ 退 0
```
`mm-relational` 的这句帮助与 D-76 ③（`author_id ← author.id`，32 位 hex）**相反**，与真库也相反。

### EC-15 跨类型不可比，而两条命令各能算出一个数

| 列 | answer | article | pin |
|---|---|---|---|
| `voteup_count` | 有值 84/84 | **全空 178/178** | 列不存在 |
| `like_count` | **全空 84/84** | 有值 178/178 | 有值 271/271 |
| `comment_count` | 有值 84/84 | **全空 178/178** | 有值 271/271 |

"文章的赞比回答多吗"在本库里**没有共同口径**——两侧各有一个 `like_count` / `voteup_count` 的字段，
各能算出一个数，而其中一侧永远是空集。

### EC-16 一个 1MB 的输出，99.1% 是正文

```
mm-stats --json = 1,070,594 B
  answer.body_html   513,487 B   ← data-pid 自带 `--`（撞 §0.1 禁项，P18 已经拒绝渲染它）
  answer.body_text   285,946 B
  pin.body_text      134,638 B
  article.excerpt     72,780 B
  user.headline       34,190 B
  article.title       12,991 B
  question.title       7,033 B
  合计             1,061,065 B = 99.1%
其余 37 列的全部数字    ≈  9 KB = 0.9%
```
人读形态更糟：`mm-stats --kind user` 一条命令吐出 14,789 字符，其中 715 个不同的 headline 全列。

### EC-17 两条只读命令不能并发

```
$ mm-stats ... & mm-info ...        （同时）
错误：数据目录已被占用：_scratch\bge\mm
当前持有者：pid=37232
[exit code: 1]
```
库是单进程独占锁。这意味着"页面开着 + 命令行探一下"这种最自然的探索动作会撞墙。

### EC-18 概览页在说一句已经过期的话

`db_views.py:452` 硬编码：「建库用的向量模型：暂不显示（今天没有命令报出它） 」。
而 `mm-info` 从 55522ca 起就打出 `向量模型：BgeEmbedding` / `向量维度：512`；
`_info()`（`db_views.py:302`）只有 4 条正则（活行 / head / next_seq / 索引数），**没有第 5、第 6 条**。

---

## 3. 设计：`mm-profile`（数据画像 / 可问性体检）

### 3.1 它回答四个问题，四段输出，一段都不许空

| 段 | 回答 | 本库的答案（示例） |
|---|---|---|
| **覆盖** | 每一列在这类实体上有多少值、缺多少、几种取值 | 64 列：47 有值 / 8 全空 / 9 无行 |
| **时间** | 内容时间到哪、观测窗到哪、二者差多少 | 2014-04-03→2026-10-03；观测窗 2 次提交 3 秒；入库晚 36 天 |
| **可问性** | 十二种典型问法，这条数据能答哪一种 | 3 能答 / 3 部分 / 6 不能答 |
| **缺口** | 每一处"缺"点名、给读数、说清它会让哪个结论变假 | **24 条 / 10 种码**（分解见 §3.6） |

### 3.2 覆盖表：每列一行，**一格都不许省**

字段（每格）：

| 字段 | 含义 | 缺席时 |
|---|---|---|
| `state` | `ok` / `all_null` / `no_rows` / `too_many_values` / `mixed` | 必给 |
| `n_live` | 这一类**活行数**（`store.live_rows`） | — |
| `n_present` | 有值的行数 | `no_rows` ⇒ 0 |
| `n_missing` | **`n_live - n_present`**（真 NULL） | `no_rows` ⇒ 0 |
| `missing_rate` | `n_missing / n_live`，`n_live == 0` ⇒ `null` | 不许写 0 |
| `n_empty` | 值恰好是 `""` 的行数（**与 NULL 分开**） | 全空 ⇒ 0 |
| `n_zero` | 值恰好是 `0` 的行数（`False` 不算 0） | — |
| `n_distinct` | **精确**不同值个数 | 全空 ⇒ 0（且 `state` 说了原因） |
| `value_kind` | `number` / `string` / `bool` / `mixed` / `none` | 必给 |
| `min p25 p50 p75 p90 p99 max` | 分位数（**nearest-rank**，见 §3.5） | 非数值 ⇒ 不给 |
| `zero_share` | `n_zero / n_present` | — |
| `top_values` | `[[值, 条数], …]` 最多 12 条 + `other` 合计 | 数值列 ⇒ 空 |
| `text_len` | `{min, p10, p50, p90, max}`，**仅字符串列** | — |

**缺席三态的名字**（这是 §1.1 的正面回答）：

```
all_null        这一列在这类实体上一行都没值（n_live > 0，n_present == 0）
no_rows         这一类实体一行都没有（n_live == 0；它的列全都无从统计）
too_many_values 不同取值超过上限，**但 n_distinct 仍然精确给**
mixed           同一列里既有数字又有字符串（范围比较不可用，但计数仍给）
```

`too_many_values` 也**必须给 `n_distinct`**——这正是 `column_statistics` 做不到的（它直接返回 `None`）。
代价是内存：精确不同值要存下该列全部取值。这是可接受的，因为 `collect_relational` 本来就是
`all_rows(kind)` 整表进内存（`optimizer/stats.py:525`），画像是**同一个量级**，不是新代价。

### 3.3 时间段：把两个时间并排

```
观测窗: commits=2  span=3s  first=…09:46:36  last=…09:46:39  contiguous=false
每条内容时间轴（只对 columns 里叫 created_at / updated_at 的列）：
  kind=answer  column=created_at  min p25 p50 p75 p90 max
               covered_days=62  months=[[2026-09,32],…top6]  newest_gap_days=36
```

三条派生读数，各自有名字：

- `span_days`：`max - min` 的天数；
- `covered_days`：有内容的不同自然日（**北京时区**，`_fmt_time` 同一时区口径，D-42）；
- `newest_gap_days`：`observation.first - column.max` ⇒ "最新内容比入库早多少天"。
  本库 **36 天**；这个数是负的（内容比提交还新）时要**点名报警**（时钟错或未来时间）。

### 3.4 可问性：十种问法，判据是**算出来的**，不是写死的意见

这是本设计最要紧的一节。**不许**写成一张手写的"我们支持哪些分析"的意见表——
那会在数据一变就变成假话（本仓反复栽的正是这个）。每条判据都是对 §3.2/§3.3 读数的纯函数：

| id | 问法 | 判据（全满足 → `yes`；部分满足 → `partial`；否则 `no`） | 本库 |
|---|---|---|---|
| `semantic_search` | 语义检索 / 相似内容 | `vectors.dim != null` **且** `vectors.live >= 0.95 × expected` | **yes** 616/617 |
| `topic_cluster` | 话题聚类 | `semantic_search == yes` **且** 内容活行 ≥ 200 | **yes** 533 |
| `temporal_rhythm` | 用户/内容节律 | 每个内容 kind 的 `created_at.n_missing == 0` **且** 有内容天数 ≥ 60 **且** 作者数 ≥ 30 | **partial** 作者 28 |
| `observation_series` | 事件扩散 / 观测序列 | `observation.commits >= 3` **且** `observation.span_seconds >= 86400` | **no** 2 次 / 3 秒 |
| `diffusion_graph` | 传播路径 | 存在 `repost` / `quote` 关系边（`edge_relations()` 里除 `follow` 外还有别的） | **no** 只有 follow |
| `influence` | 影响力 / 大 V | `graph.in.max >= 1000` **或** 有传播边 | **no** 最大入度 21 |
| `local_subgraph` | 局部邻域 / 社区 | `graph.edges >= 1` **且** `max(in.max, out.max) <= 100` | **yes** 1151 边 / 21 |
| `bot_detection` | 机器人 / 协同操纵 | 存在二值列，正例 ≥ 30 且 `n_distinct == 2` | **no** 最大正例 18（`is_paid`），最近的标签 2 |
| `cross_type_heat` | 跨类型热度比较 | 存在一个列名在**全部**内容 kind 上 `n_missing == 0` → `yes`；只在 ≥ 2 个上成立 → `partial` | **partial** `like_count` 在 article/pin 都有值，answer **84/84 全空**；`voteup_count` 只在 answer 有 |
| `same_question_compare` | 同一问题下的回答对比 | 存在 `question_id` 分组 `count >= 2` | **no** 84 问 84 答 |
| `follower_output` | 粉丝 × 产出 | `follower_count` 在**同时有内容**的那批实体上 `n_missing == 0` | **no** 见 EC-12 |
| `full_text` | 全文分析（非摘要） | `vector_text` 指的那一列 `n_empty + n_missing == 0` **且** `p50 >= 200` | **partial** article 的正文是 `excerpt`（p50=126） |

每条输出三个字段：`verdict` / `why`（一句话，**必须带数字**）/ `evidence`（判据用到的读数）。
`why` 不是手写文案，是从 `evidence` 拼出来的——否则文案与读数会漂，而漂了没人发现。

### 3.5 统计口径（写死，不许各算各的）

- **分位数**：nearest-rank。`sorted(values)`，下标 `round(q × (n-1))`（四舍五入，`.5` 进位）。
  **不做线性插值**：插值会造出一个数据里不存在的值，而"p50 是观测到的某个值"这件事在复现时是有用的。
- **`n_distinct`**：精确（`len(set(present))`），不估。
- **`n_missing`**：`n_live - n_present`，**不是** `count(None)`——两者在"墓碑行"与"部分行"上会分叉。
  口径与 `live_rows()` 一致（已提交且未被墓碑遮住）。
- **`n_empty`**：`value == ""`（只对 `str`）。**空串不是 NULL**，两个数分开给（EC-03）。
- **`n_zero`**：`value == 0 and not isinstance(value, bool)`（`False` 不是 0）。
- **不给 `mean`**。理由：本库 `follower_count` 的 mean 是中位数的 927 倍（EC-13）。
  要给就给 `p90/p99/max` 与 `max / p50` 的比值，让重尾自己显形。要均值的人应该走导出（03 的领地）。
- **时区**：一切时间展示走 `cli._fmt_time`（Asia/Shanghai，`+08:00`），`covered_days` 按北京时区切日。
- **"作者数"**：`author_id` 的非 NULL 精确不同值；`author_id` 不存在于该 kind ⇒ 不给这个数（不写 0）。

### 3.6 缺口清单：每条都带"会让哪个结论变假"

十条码，**逐条都由读数触发**，不是人工登记：

| code | 触发条件 | 本库实例 | 会让什么变假 |
|---|---|---|---|
| `no_rows` | 某 kind `live == 0` | `comment`（9 列） | "评论情感/互动"整类答不了 |
| `all_null` | `n_present == 0 and n_live > 0` | 8 列 | 按那列分组/求均值 ⇒ 空集或 0，两种都是假答案 |
| `single_value` | `n_distinct == 1 and n_present > 0` | `pin.is_deleted` | 当特征用 ⇒ 恒 0 权重；当筛选条件用 ⇒ 永远全中/全空 |
| `rare_positive` | 二值列且 `min(两类计数) < 30` | `is_collapsed`(2)、`state=muted`(2)、`repin_count`(4)、`is_paid`(18)、`is_org`(24) | 分类指标（AUC/F1）全部无意义 |
| `structured_missing` | 同一列在两个 `detail_state`/`depth` 分组上 `missing_rate` 差 ≥ 50pp | `follower_count`/`answer_count`/`articles_count`：39/39 vs 0/1100 | 任何按该列做的比较都混了爬取深度 |
| `dangling_fk` | 外键有值但目标不在活行里 | `pin.source_pin_id` 1 条 | 图遍历静默少一条边 |
| `missing_projection` | 可向量化实体没有活向量 | `answer/2087594052220932233` | "覆盖了全部内容"是假话；top-k 少一个候选 |
| `heavy_tail` | `max >= 100 × p50` | `follower_count`（**86.3 万倍**）、`answer_count`（237×） | 均值/方差/相关系数全部被单点支配 |
| `identity_mismatch` | 同一概念在两处键形不同：`answer.author_id` 100% 匹配 `^[0-9a-f]{32}$`，而 `user.url_token` 100% 不是 | 32-hex vs `35-92-93-8`（EC-14） | 过滤静默返回空 ⇒ "这个作者没写过东西" |
| `no_observation_window` | `commits < 3` 或 `span < 86400s` | 2 次 / 3 秒 | "事件怎么起来"不可观察 |

**十条码的判据必须是同一个函数**（`gaps(readings)`），页面只渲染、不重新判断。

**粒度**：一条缺口 = 一个 `(code, where)`。`where` 一般是 `kind.column`；`no_rows` 用 `kind`；
`missing_projection` 用 `kind/src_id`；`identity_mismatch` / `no_observation_window` 用库级标签。
按这个粒度，本库产出 **24 条 / 10 种**：

```
no_rows 1        (comment)
all_null 8       (user.voteup_count / thanked_count / found_via,
                  answer.excerpt / like_count / favorite_count,
                  article.voteup_count / comment_count)
single_value 1   (pin.is_deleted)
rare_positive 5  (answer.is_collapsed, pin.state, pin.repin_count, article.is_paid, user.is_org)
structured_missing 3 (user.follower_count / answer_count / articles_count)
dangling_fk 1    (pin.source_pin_id)
missing_projection 1 (answer/2087594052220932233)
heavy_tail 2     (user.follower_count, user.answer_count)
identity_mismatch 1
no_observation_window 1
```

**这个分解是可判定的**：计划里的 A-24 就断这 24 条逐条的 `(code, where)`，而不是断"根数 ≥ N"。

### 3.7 JSON 形状（契约）

```json
{"format_version": 1,
 "store": "...", "store_id": "35925e8f8a17", "head": 2, "next_seq": 3,
 "kinds": [{"kind": "answer", "live": 84, "rows_in": 84, "columns": 13, "indexed": 4}],
 "observation": {"commits": 2, "first": 1794102396, "last": 1794102399,
                 "span_seconds": 3, "contiguous": true},
 "columns": [{"kind": "user", "column": "follower_count", "state": "ok",
              "n_live": 1139, "n_present": 1100, "n_missing": 39,
              "missing_rate": 0.0342, "n_empty": 0, "n_zero": 70,
              "n_distinct": 750, "value_kind": "number",
              "min": 0, "p25": 31, "p50": 451, "p75": 7390, "p90": 86945,
              "p99": 1099938, "max": 389212315,
              "top_values": null, "other": null, "text_len": null}],
 "temporality": [{"kind": "answer", "column": "created_at",
                  "min": 1540395143, "p50": 1787214519, "max": 1790834939,
                  "span_days": 2898.6, "covered_days": 62,
                  "months": [["2026-09", 32]], "newest_gap_days": 36.4}],
 "vectors": {"rows": 616, "live": 616, "dead": 0, "dim": 512,
             "model": "BgeEmbedding", "expected": 617,
             "by_kind": [{"kind": "answer", "live": 84, "covered": 83,
                          "missing": 1, "missing_keys": ["2087594052220932233"]}]},
 "graph": {"relation": "follow", "edges": 1151, "nodes": 1139,
           "out": {"max": 21, "p50": 1, "p90": 1, "zero": 530},
           "in":  {"max": 21, "p50": 1, "p90": 1, "zero": 547}},
 "integrity": [{"kind": "pin", "column": "source_pin_id", "target": "pin",
                "present": 2, "dangling": 1, "examples": ["1917192586822660245"]}],
 "answerability": [{"id": "observation_series", "verdict": "no",
                    "why": "观测窗只有 2 次提交（相隔 3 秒），事件扩散不可观察",
                    "evidence": {"commits": 2, "span_seconds": 3}}],
 "gaps": [{"code": "all_null", "where": "user.voteup_count", "reading": 1139,
           "note": "1139 行全是 NULL：按它分组或求均值得到的都是假答案"}]}
```

**三条硬约束：**

1. **`--json` 里不放墙钟**（`analyzed_at` / `seconds`）——同一份库跑两次必须逐字节相同（与 D-74 ③ 同一纪律）。
2. **`top_values` 最多 12 条 + `other`**。全量取值**仍然只有 `mm-stats --json` 一处**，
   不许在画像里再造一份（那正是"二份实现"最容易发生的地方）。
3. **长文本列永不进 `top_values`**。判据由数据算：字符串列 `p90 长度 > 64` **或** 这一列是
   `store.vector_text` 里指的正文列 ⇒ 只给 `text_len` 与 `n_distinct`。
   （`answer.body_html` 也因此自动落进这一条，不需要第二份"哪些是长文本"的手写清单。）

### 3.8 人读形态：逐行

```
库路径：_scratch\bge\mm
store_id：35925e8f8a17
head：2  next_seq：3
实体行：1756（活 1756 · 删 0）
观测窗：2 次提交 · 2026-11-08T09:46:36+08:00 → 2026-11-08T09:46:39+08:00（3 秒）
内容时间：2014-04-03 → 2026-10-03 · 最新内容比首次入库早 36 天
  answer    84 行 · 2018-10-24 → 2026-10-01 · p50 2026-08-20 · 62 天有内容
  article  178 行 · 2016-09-20 → 2026-10-01 · p50 2024-12-04 · 156 天有内容
  pin      271 行 · 2020-05-01 → 2026-10-03 · p50 2026-05-06 · 196 天有内容
  question  84 行 · 2014-04-03 → 2026-09-29 · p50 2025-10-27 · 44 个月
  comment    0 行 · 这一类没有行
覆盖（64 列：有值 47 · 全空 8 · 无行 9）：
kind      column            有值/活行   缺  空串  不同值  这一列长什么样
user      follower_count    1100/1139   39    0    750    p50=451 p90=86,945 max=389,212,315
user      voteup_count         0/1139 1139    0      —    **全空**（1139 行一个值都没有）
user      src_id            1139/1139    0    0   1139    取值过多，只给计数
user      gender            1139/1139    0    0      3    {1:483, -1:383, 0:273}
comment   body_text              —       —    —      —    **这一类没有行**
…
缺口（24 条 · 10 种码）：
  - [all_null] user.voteup_count：1139 行全空 ⇒ 任何"用户获赞"是假答案
  - [all_null] user.thanked_count / user.found_via / answer.excerpt / answer.like_count
                / answer.favorite_count / article.voteup_count / article.comment_count（同形，逐列一条）
  - [structured_missing] user.follower_count：detail_state=full 的 39 人缺 39/39，
                        detail_state=list 的 1100 人缺 0/1100 ⇒ 按它做的比较混了爬取深度
  - [single_value] pin.is_deleted：271 行只有 {0} ⇒ 当特征恒 0 权重、当筛选永远全中
  - [rare_positive] answer.is_collapsed 2/84、pin.state=muted 2/271、pin.repin_count 4/271、
                   article.is_paid 18/178、user.is_org 24/1139 ⇒ 分类指标无意义
  - [dangling_fk] pin.source_pin_id → pin：2 条里 1 条指向不存在的 pin ⇒ 遍历少一条边
  - [missing_projection] answer/2087594052220932233：body_text 是空串 ⇒ 没有活向量
  - [heavy_tail] user.follower_count（max/p50 = 862,998）、user.answer_count（237）
                ⇒ 均值/方差/相关系数被单点支配
  - [identity_mismatch] answer.author_id 是 32 位 hex，而 user.url_token 是另一套
                        ⇒ 拿 token 过滤会得到"0 条"而不是"键形错了"
  - [no_observation_window] 2 次提交、相隔 3 秒 ⇒ 事件扩散不可观察
可问性：
  ✔ 语义检索与相似        616 活向量 / 512 维 / 覆盖 616 of 617
  ✔ 话题聚类              533 条内容有向量
  ✔ 局部邻域              1151 边 / 最大出入度 21
  ~ 用户行为节律          28 个作者（要 ≥30），62 天有内容
  ~ 全文分析              article 的正文是 excerpt（p50=126 字）
  ~ 跨类型热度            like_count 在 article/pin 有值，answer 84/84 全空
  ✘ 事件扩散              观测窗 2 次提交 / 3 秒
  ✘ 传播路径 / 影响力     只有 follow，最大入度 21
  ✘ 机器人检测            最近似标签正例 2 个（要 ≥30）
  ✘ 同题多答对比          84 问 84 答（每问恰好 1 条）
  ✘ 粉丝 × 产出           28 个作者 follower_count 全空
# 机器可读形态加 --json（只输出 JSON；与上面的读数同一份）
```

行数上界：`5 + kinds数 + 1 + 列数 + 缺口数 + 1 + 12` ⇒ 本库 **≈ 113 行**。
**不管库里有多少数据，输出行数只随"列数 × 类数"增长，不随行数增长。**

---

## 4. 契约

### 4.1 语法

```
sentidb mm-profile --store STORE [--app-db PATH] [--kind KIND] [--json]
```

| 参数 | 语义 |
|---|---|
| `--store` | 多模型库目录（必填，无默认——默认一个目录就是替用户猜看哪个库） |
| `--app-db` | 旁路库（缺省 `<仓库根>/data/app.db`；**本命令只读它来算 `store_id`，不写、不需要登录**） |
| `--kind` | **只过滤 `columns` / `temporality` / `gaps` 的展示**；`observation` / `vectors` / `graph` / `integrity` / `answerability` 是**全库口径**，不随它裁（与 D-74 ② 同一条纪律）。不认识 ⇒ 3 并列出 `store.kinds()` |
| `--json` | 只输出一行 JSON（`json.loads(stdout)` 整体成功）；与默认形态**同一份读数** |

**不做** `--max-values`：截断常数（12）是模块级常量，写进契约。加一个"页面必须假装设一下"的旋钮
是给 C2 制造假动作。

### 4.2 三种状态

| 状态 | 表现 | 退出码 |
|---|---|---|
| **空库**（`head == 0` 且全部 `live == 0`） | `observation.commits = 0`；`columns` 每一格 `state = no_rows`；`answerability` 全 `no`；`gaps` 恰好 1 条 `no_rows` | 0 |
| **哪一格取不到** | 那一格 `state` 给名字；**不写 `—` 也不写 0**（`—` 是页面的事，JSON 里必须是可判定的值） | 0 |
| **打不开** | 路径不存在 ⇒ 1（`_require_store_dir` 同一档）；盘上字节坏 ⇒ 4；版本不认识 ⇒ 5；被占用 ⇒ 1（实测 EC-17） | 1/4/5 |

**部分失败**：某一列取值类型混杂 ⇒ `state = mixed`，计数与 `top_values` 照给，**范围类字段不给**
（不给 `min/max` 而不是给一个"字符串比大小"的值）。这一条要写进 docstring，因为它是最容易被"顺手兜底"的一格。

### 4.3 上限与代价

| 项 | 实测 / 推演 |
|---|---|
| 一次全表扫 | 本库 **0.55 s**（6 kind / 64 列 / 1756 行，含两次全库读，探针 `_scratch/probe05_explore.py`） |
| 对比：`mm-stats` | 0.74 s（`--json`，含 1 MB 序列化）；`mm-info` 0.59 s |
| 空间 | 峰值 ≈ 全表在内存（与 `collect_relational` 同一量级：它本就 `all_rows(kind)` 一次）。**不是新代价** |
| 50k 行 / 37 列 | 按线性外推 ≈ 15 s（**外推，不是实测**；本库没有这个规模） |
| 输出字节 | 人读 ≤ 130 行；`--json` 目标 < 64 KB（现状 1.07 MB 的 1/17） |
| `--kind` 省不省时间 | **不省**。与 D-74 ② 同口径：口径级读数（观测窗、向量、图、完整性）是全库的 |

### 4.4 只读

一个字节都不写：不建空段（走 `recover="report"` 的 `_AbsentRowSegment`，与 `mm-stats` 同一档）、
不取目录锁以外的动作、不写审计（读命令不写审计，D-59 ⑧）、不动 `app.db`。
判据：跑完前后目录逐字节相同（含"不多出一个 0 字节 `<kind>.rows`"——这是 `mm-info` R3 的老洞）。

**但**：它仍然**要求独占锁**（否则会读到撕裂的提交点）。所以 EC-17 那条并发冲突在本命令上依然存在，
文档要直说，不许假装解决。

---

## 5. 边界：与既有六条命令的分工（一句话一条，写进 docstring）

| 命令 | 回答 | 与画像的界线 |
|---|---|---|
| `mm-info` | 这个库的**身份与规模**：路径 / store_id / head / 每类活行 / 索引数 / 模型 / 维度 | 画像**引用**它的数（同一批 API），不重算 |
| `mm-stats` | 这个库的**结构一致性 + 优化器口径的列直方图** | 画像是**第二份契约**（§1.4）；全量取值仍然只在 `mm-stats --json` 里 |
| `mm-verify` | **派生结构与事实来源**对不对得上（投影缺不缺） | 画像回答"能不能用"，verify 回答"对不对得上"。**verify 绿 ≠ 数据可用**（本库就是绿的同时 8 列全空） |
| `mm-relational` / `mm-query` | **取数** | 画像不取数，只描述数 |
| `mm-events` / `mm-timeline` | 在向量上**现算**话题与时间线 | 画像只判断"这件事能不能做"，不替它做 |
| `mm-explain` | 解释**一次查询**的真实计划 | 画像不碰查询路径；`column_statistics` 的"这一列没有列统计"仍由 explain 念 |

### 5.1 明确不做的三件事（越界说明）

1. **不在画像里做时间过滤。** `--since/--until` 属于取数面（EC-07）。但画像必须
   **给出窗口的确切数字**，并且把契约开出来给 01/04：半开区间 `[since, until)`、epoch 秒、
   边界语义与 `created_at` 同单位、`n_missing` 的行**不落在任何窗口**且要单独报数。
   没有这一条，"知道窗口"仍然停在"知道"。

2. **不引入新的观测序列。** 想要"事件怎么起来"，唯一的正路是**多次入库**（`mm-corpus-add` 每次是一笔新提交）。
   画像只能说"你现在没有这个能力"（`observation_series = no`），
   不能从 `version_index_size = 1756` 里读出一个假的时间序列。**这一条要写死在 §3.4 的判据里**。

3. **不补标注、不补账号年龄、不改 schema**（总纲 §5.1）。`bot_detection = no`
   是本库的**结论**，不是待办——把"没有标注"改成"加一个标注表"是另一轮的事。

### 5.2 我认为该改/该废的三处（越界建议，不在本轮实现）

1. **`mm-stats` 的人读形态不该转储取值。** 一条 `mm-stats` 打 1 MB，其中 99.1% 是正文（EC-16）。
   建议：人读形态对"取值"那条路只给 top-6 + 其他（`db_views.py:1825` 已经这么做了，CLI 却没做）。
   `--json` 不动（它是契约，P14/P18 在解析）。**不改的理由**：D-74 钉着它的输出；
   **改的理由**：这是库唯一一处把正文全量倒到 stdout 的地方，而它对"理解数据"零贡献。

2. **`mm-relational --author` 的帮助文字是假话**（EC-14）。它说 `url_token`，实际是 32-hex。
   建议：改 help 与 `require_column` 的报错文案，**并让三种键形在报错里互相指认**
   （"你给的是 url_token，这一列要的是 32 位 hex；用 `mm-relational --id` 查一下 `user`"）。
   错键返回空集 + 退 0 是这一族里最贵的一个坑。

3. **`db_views.py:452` 那句「今天没有命令报出它」已经过期**（EC-18）。`mm-info` 打了，
   `_info` 没接。建议：`_info` 加两条正则，P14 直接印。

---

## 6. 六个反例（研究者最容易得出的错误结论）

### 反例 1：「1139 个用户里，1100 个有粉丝数 ⇒ 缺失率 3.4%，可以忽略」

**为什么会得出**：`mm-stats` 的表头写 `n_rows`，P18 渲染「1100 行」，而唯一的对照数字
（`活行 user：1139`）在**另一条命令**的第一屏。两个数不在同一个视野里，就没人会去减。
**错在哪**：那 39 个缺失的人**恰好是全部 28 个作者所在的集合**（EC-12），
剩下 1100 个有粉丝数的人**一条内容都没写过**。缺失率 3.4% 的那个 3.4% 是"人数占比"，
不是"与研究对象的距离"——它 100% 覆盖了研究对象。

### 反例 2：「`mm-verify` 说没发现问题 ⇒ 数据是干净的」

**为什么会得出**：`mm-verify` 的结论句是「结论：没发现问题。」，退 0。
**错在哪**：它问的是"派生结构（B 树索引、向量投影、边段）与事实来源对不对得上"。
同一时刻这份库有：8 列 100% 空、1 条外键悬空、1 条实体没有向量、一个二值列只有 2 个正例。
**四件事没有一件是 verify 的领域**，而它们每一件都能否掉一类研究。

### 反例 3：「内容都发在 2026-11-08」

**为什么会得出**：`mm-stats --commits` 会印两行入库时间，都在 2026-11-08；
`created_at` 只在 `--json` 的 `edges` 里出现，而人读形态只给「分桶 16 段」。
**错在哪**：2026-11-08 是**入库时间**。发布时间从 2014-04-03 到 2026-10-03（EC-05）。
按入库时间做事件轴，整条时间线会塌成一个点——而"一件事怎么扩散"恰恰需要一个时间轴，
于是研究会得出"这份数据没有时间维度"的结论，然后放弃一个本来可答的问题（节律）。

### 反例 4：「这个作者在本库里没有回答」

**为什么会得出**：`mm-relational --kind answer --author <url_token>` 返回
「全库：匹配 0 条」，**退 0**（不是错误），而 help 明写"那里存的是 url_token"（EC-14）。
**错在哪**：列里存的是 32 位 hex。同一份库、同一个人，换一种键形就是 84 条里的若干条。
**"匹配 0 条 + 退 0" 与 "这个人没写过" 在输出上完全一样。**

### 反例 5：「知乎用户平均 41 万粉丝」

**为什么会得出**：`user.follower_count` 是一列干净的数字列，`p50` 那类数在界面上不出现
（`n_distinct=0`、只给「分桶 16 段」），而 max 与 mean 一算就有。
**错在哪**：中位数 451，均值 418,267，差 927 倍。Top1（知乎日报，389,212,315）一个人
决定了均值；去掉它均值掉 6.5 倍（EC-13）。这一列的重尾不是"分布偏斜"，是**单点支配**。

### 反例 6：「文章的赞比回答多」

**为什么会得出**：`article.like_count` 有值（p50=1、max=234），`answer.voteup_count` 有值（p50=94、max=5579），
两条命令各能算出一个数，都退 0。
**错在哪**：`answer.like_count` **84/84 全空**，`article.voteup_count` **178/178 全空**（EC-15）。
拿 `like` 比 `voteup` 是把两个不同口径的字段当成同一件事；而"两边各有各的字段"这个事实
在任何界面上都不显示——因为全空的列**不在表里**（EC-01）。

---

## 7. 这一轮不做的（如实登记）

- **不做抽样/置信区间**。本库是**全量快照**（84 条就是全部 84 条），没有"从总体里抽了样本"这层结构；
  给一个置信区间会凭空造出一个不存在的抽样框。等有"多批入库"（真正的观测序列）再谈。
- **不做近重复检测**。本库 `answer.body_text` 83 条正文 0 组重复、`question.title` 84 条 0 组重复，
  没有真实夹具能证明它有用；而"什么样的两条算近重复"是一个需要阈值的研究决定，不该由一个画像命令替研究者定。
- **不做列间相关/共线**。需要每列两两配对，O(列²×行)，且它属于分析层（04 的领地）。
- **`--kind` 不省时间**（§4.3）——如实写，不假装做了裁剪。

---

## 8. 一句话收束

研究者需要的不是"更多数字"，是**每个数字缺的时候有人告诉他缺了、以及缺了会让哪个结论变假**。
本设计的全部重量在 §3.2 的三态、§3.4 的可算判据、§3.6 的十条码——
**其余部分是这三样的包装**。

