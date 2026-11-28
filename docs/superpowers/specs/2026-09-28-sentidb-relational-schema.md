# SentiDB 关系化改造 —— 模式设计

- 日期：2026-09-28
- 状态：设计稿
- 上位文档：`docs/superpowers/specs/2026-09-24-sentidb-database-identity-design.md`
- 数据来源：`scripts/crawl_zhihu.py` 抓取的知乎语料（81 个用户 / 2081 个请求 / 约 18 MB）

---

# 0. 这份文档要解决什么

现在的库是**一个表**：一份文档 = `{doc_id, text, source, timestamp, metadata}`，可查询的列只有三个
（`doc_id`/`source`/`timestamp`），`text` 只能当向量检索的输入、`metadata` 完全不可查。

**它长不出约束、连接、二级索引、聚合、事务——因为这些都需要"多张有结构的表"作土壤。**

这份文档把知乎的天然结构（问题-回答-文章-想法-用户-关注）落成七张表，
让已经建好的三条线的地基（谓词语言、统计信息、代价模型、分段存储）**第一次有真正的用武之地**。

---

# 1. 数据实况（模式里每个数字的来源）

抓取规模：

| 实体 | 量 | 说明 |
|---|---|---|
| ⚠️ **下面这张表的数字是 2026-10-01 扩数据之后的**（`data/crawl/raw/` 从 80 个账号扩到 700）——扩数据前后要分清：扩之前的量是 3,690 / 1,398 / 1,439 / 331 / 552 / 4,115 / 2,299 |  |  |
| 用户（在任何列表里出现过的） | **32,108** | 其中**只有 686 个有完整资料**（1 : 46）；原写 81，实测 `*__profile_p0.json` 只有 80 个、`detail_state='full'` 也只有 80 行（线 4 的 G4） |
| 关注边（去重后） | **40,920** | 出度上限 40（每人两页）、中位 1、平均 2.2 |
| 回答 | **3,242** | 列表版与详情版**各一份** |
| 问题（从回答里去重） | **3,103** | 只从回答的嵌套对象里得到 |
| 文章 | **5,375** | 只有 excerpt，**没有正文** |
| 想法 | **6,420** | 块数 1~15 |
| 机构号 | **421** | `is_org = true` |

关键分布（决定哪些列有区分度、哪些索引有意义）：

| 量 | 分布 |
|---|---|
| **回答正文长度** | min 28 / p25 70 / 中位 **180** / p75 908 / p95 4765 / **max 38,087** |
| **赞同数** | min 0 / 中位 **4** / p95 **446** / max **8,986**；**仅 26% 为 0** |
| 点赞数（`like_count`） | **68% 为 0** |
| 收藏数（`favorites`） | 57% 为 0 |
| `headline` 空 | 40% |
| `badge` 空 | 86% |

---

# 2. 七个决定，及各自的依据

## 决定 1：主键类型**不统一**，因为知乎的 id 本来就不统一

实测：

```
用户 id  : "c329b6c208d187555c62c232a40ecf15"     ← 32 位 hex
想法 id  : "2086501884278334743"                  ← 19 位数字串
回答 id  : "2087925145193145854"                  ← 数字串
```

所以 `users.user_id` 是 `CHAR(32)`，其余是 `BIGINT`。**不要为了"好看"统一成一种**——
hex 塞不进 int64，而数字串存成 CHAR 会让索引白白大一倍。

**并且：同一个实体的 URL 有两种形式**（`/people/cao-hao-peng-85` 用 url_token、
`/people/c329b6c2…` 用 id）。

> **规则：永远用响应里的 `id` 字段，绝不从 URL 反解。**

## 决定 2：`url_token` 是唯一键，**不是**主键

`url_token` 用户可以改（知乎甚至在 `vip_info.rename_days` 里跟踪改名冷却期）。
拿它当主键，一次改名就会让所有外键悬空。

**而且实测它可自愈**：`GET /api/v4/members/{hex_id}` 返回 200 且响应里带 `url_token`——
所以 token 过期可以反查回来。

## 决定 3：`users` 是**部分物化的维表**，需要三态标记

实测 3,690 个用户里**只有 81 个有完整资料**。剩下的只是在别人的关注/粉丝列表里出现过
（那些记录里也有 30 个字段，够建行，但缺 `voteup_count` 等）。

**没有这个标记，"按粉丝数排序"会得到一堆 0 而你不知道为什么。**

## 决定 4：赞同数与点赞数**分两列**，且赞同数取详情版

实测同一条回答：`voteup_count = 120` 而 `reaction.statistics.like_count = 2`。

- 列表端点 `/members/{token}/answers` **不返回 `voteup_count`**，而且无视 include 请求（实测）
- 只有 `/answers/{id}`（单条）才给
- **两者只有 24% 相等，74% 的情况下赞同数 > 点赞数**

合成一列就是把两个指标混成一个，而且是**静默**的。

## 决定 5：正文取**详情版**，列表版一并保留

实测 1,439 条（空白归一化后）：

| | 比例 |
|---|---|
| HTML 逐字相同 | 81.8% |
| **纯文本相同** | **99.0%** |
| 纯文本真的不同 | **1.0%**（14 条，**全部是全文更长**，中位差 8 字） |

所以列表版在 99% 的情况下够用，但那 1% 确实是截断。**既然两条都已经抓下来了，入库取详情版**，
截断问题自动消失；列表版留作对照与审计。

## 决定 6：正文提取**块级换行**，不能朴素剥标签

实测 112 条回答的标签分布：`p` 2106、`b` 272、`img` 55、`figure` 54、`noscript` 54、
`li` 38、`h2` 34、`span` 28、`br` 27、`h3` 20、`a` 18、`ul` 8、`figcaption` 4、`ol` 2、`hr` 1。

- **块级**（`p` `li` `h2` `h3` `figure` `figcaption` `br` `hr`）→ **换行**
- **行内**（`b` `span` `a`）→ 直删，保留文字
- **`img` / `noscript`** → 删除（无文字）

**理由**：朴素 `re.sub(r"<[^>]+>", "", html)` 会把相邻段落粘连——实测
`…台式不会？` 与 `真实的情况是这样的：` 直接接上，**改变文本语义**。

**另外空白必须归一化**：实测有 2 条"差异"其实是列表版 URL 前的缩进空格造成的，
不是内容差异。不归一化会误报。

## 决定 7：五个"相对于我"的字段**一律不入库**

```
is_following / is_followed / is_blocking / is_blocked
virtuals.is_liked  /  reaction.relation.liked
```

它们反映的是**抓取账号**与对方的关系——**换个账号抓同一批数据，这几列全变**。

正确位置是查询时算：`SELECT ... FROM follows WHERE follower_id=? AND followee_id=?`。

**这是"什么不该入库"的教科书案例，而且是我们自己的数据里天然存在的。**

---

# 3. 模式

```sql
PRAGMA foreign_keys = ON;

------------------------------------------------------------------ 用户
CREATE TABLE users(
    user_id        CHAR(32) PRIMARY KEY,      -- 32 位 hex，稳定
    url_token      TEXT UNIQUE,               -- 可改，只能当唯一键
    name           TEXT,
    headline       TEXT,                      -- 40% 空
    gender         SMALLINT,                  -- 1 / 0 / -1
    is_org         BOOLEAN,                   -- 70 个机构号，有真实两类
    is_vip         BOOLEAN,
    -- 列表投影里就有（3,690 人里 3,609 人只有这些）
    follower_count INTEGER,
    answer_count   INTEGER,
    articles_count INTEGER,
    -- 只有自己（me 端点）才给：3,690 里 1 个人有
    voteup_count   INTEGER,
    thanked_count  INTEGER,
    -- 采集状态
    detail_state   TEXT NOT NULL,             -- 'full' | 'list' | 'gone'
    depth          SMALLINT NOT NULL,         -- 第几层扩展来的（0 = 种子）
    found_via      CHAR(32) REFERENCES users(user_id)
);

------------------------------------------------------------------ 问题
CREATE TABLE questions(
    question_id BIGINT PRIMARY KEY,
    title       TEXT NOT NULL,
    created_at  INTEGER,
    updated_at  INTEGER
    -- answer_count / follower_count / view_count 故意不建：
    -- 列表端点不给，建了就是一排恒为 NULL 的列。要用再抓问题端点。
);

------------------------------------------------------------------ 回答
CREATE TABLE answers(
    answer_id     BIGINT PRIMARY KEY,
    question_id   BIGINT NOT NULL REFERENCES questions(question_id),
    author_id     CHAR(32) NOT NULL REFERENCES users(user_id),
    body_text     TEXT NOT NULL,              -- 详情版提取的纯文本
    body_html     TEXT,                       -- 详情版原始 HTML（精确复现用）
    excerpt       TEXT,                       -- 官方摘要
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL,
    voteup_count  INTEGER,                    -- 赞同（详情版才有）
    like_count    INTEGER,                    -- 点赞（列表版）——**与上一列不是一回事**
    favorite_count INTEGER,
    comment_count INTEGER NOT NULL DEFAULT 0,
    is_collapsed  BOOLEAN NOT NULL DEFAULT 0  -- 软删除；实测 100% 存在
);

------------------------------------------------------------------ 文章
CREATE TABLE articles(
    article_id    BIGINT PRIMARY KEY,
    author_id     CHAR(32) NOT NULL REFERENCES users(user_id),
    title         TEXT,
    excerpt       TEXT,                       -- **正文不抓**，见取舍 1
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL,
    voteup_count  INTEGER,
    like_count    INTEGER,
    favorite_count INTEGER,
    comment_count INTEGER,
    is_paid       BOOLEAN DEFAULT 0           -- paid_info
);

------------------------------------------------------------------ 想法
CREATE TABLE pins(
    pin_id        BIGINT PRIMARY KEY,
    author_id     CHAR(32) NOT NULL REFERENCES users(user_id),
    body_text     TEXT NOT NULL,              -- 多块 own_text 拼接（实测 1~15 块）
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL,
    like_count    INTEGER,
    comment_count INTEGER,
    reaction_count INTEGER,
    repin_count   INTEGER,
    source_pin_id BIGINT,                     -- 转发来源：想法之间的一条边
    state         TEXT,                       -- 'normal' 等
    is_deleted    BOOLEAN NOT NULL DEFAULT 0  -- 与 state 并存，两处表达同一件事
);

------------------------------------------------------------------ 关注边（多对多）
CREATE TABLE follows(
    follower_id CHAR(32) NOT NULL REFERENCES users(user_id),
    followee_id CHAR(32) NOT NULL REFERENCES users(user_id),
    PRIMARY KEY (follower_id, followee_id)
    -- 没有 created_at：列表端点不给"什么时候关注的"
);

------------------------------------------------------------------ 多态正文 + 向量
CREATE TABLE contents(
    content_id BIGINT PRIMARY KEY,
    owner_type TEXT NOT NULL,                 -- 'answer'|'article'|'pin'|'question'
    owner_id   BIGINT NOT NULL,
    body_text  TEXT NOT NULL,
    UNIQUE (owner_type, owner_id)
);

------------------------------------------------------------------ 评论（2026-10-02 加）
CREATE TABLE comments(
    comment_id   BIGINT PRIMARY KEY,
    answer_id    BIGINT NOT NULL,             -- ⚠️ **刻意不设 REFERENCES**，理由见下面那段
    author_id    CHAR(32) NOT NULL REFERENCES users(user_id),
    body_text    TEXT NOT NULL,
    like_count   INTEGER,
    dislike_count INTEGER,
    created_at   INTEGER NOT NULL,
    child_comment_count INTEGER NOT NULL DEFAULT 0,   -- 回复数（**回复本身这轮不抓**）
    is_author    BOOLEAN NOT NULL DEFAULT 0   -- 评论者就是这条回答的作者
);
```

> **为什么 `comments.answer_id` 没有 `REFERENCES answers(answer_id)`**（2026-10-02 的裁定）
>
> 评论是**按回答 id 独立抓来的**（`comment_v5/answers/{aid}/root_comment`）✓，
> 而那条回答**可能没被装载**：`answers` 行只从 `answer_detail_p0` 来（规则 1 要详情版 ✓），
> 而评论任务的覆盖面比回答详情广得多 —— **实测 12,128 条评论任务 vs 3,604 条回答详情**。
>
> 设了这条外键的后果**不是**"数据更干净"，是"**整批评论因为一条回答不在库里而全部失败**"
> （`foreign_keys=ON` 下 `INSERT` 直接 `IntegrityError`）。这与 `pins.source_pin_id`
> 不设外键是**同一类处置** ✓。
>
> **代价要留着说清**：`comments.answer_id` 因此**可能指向一条库里没有的回答**。
> 那不是"数据脏"（那个 id 是真的 ✓），是"**这批评论的回答没被装载**" ✓ ——
> 引用这个读数时不能把它说成"外键约束下的干净数据"。
>
> `author_id` 反过来**必须设**：评论作者绝大多数是**从评论里新发现**的人，
> 靠装载器的"外键补行"（`_insert_placeholder_user`）补 `users` 行 ✓。

**索引**（每一个都对着一条真实查询，不是"以防万一"）：

```sql
CREATE INDEX idx_answers_question  ON answers(question_id);   -- 某问题下的回答（1398 组）
CREATE INDEX idx_answers_author    ON answers(author_id);     -- 某用户的回答
CREATE INDEX idx_answers_voteup    ON answers(voteup_count);  -- 范围 + 排序（26% 非零，跨 4 个数量级）
CREATE INDEX idx_answers_created   ON answers(created_at);    -- 时间范围
CREATE INDEX idx_follows_follower  ON follows(follower_id);   -- 我关注了谁（出边）
CREATE INDEX idx_follows_followee  ON follows(followee_id);   -- 谁关注了我（入边）
CREATE INDEX idx_articles_author   ON articles(author_id);
CREATE INDEX idx_pins_author       ON pins(author_id);
CREATE INDEX idx_comments_answer   ON comments(answer_id);    -- 某条回答下的评论
CREATE INDEX idx_comments_author   ON comments(author_id);    -- 某人评论过哪些回答
```

> **两个方向的索引都是必须的**：`follows(follower_id)` 与 `follows(followee_id)` 服务
> **两种不同的查询**。只建一个，另一个就是全表扫——这是图数据在关系模型里的经典问题。

---

# 4. 关系清单

| 关系 | 类型 | 来源 |
|---|---|---|
| `users ──关注──> users` | 多对多，自反 | 抓 A 的 `followees` 得出边；`followers` 得入边 |
| `users ──写──> answers / articles / pins` | 一对多 | 各自的 `author` |
| `questions ──被回答──> answers` | 一对多 | 回答里的 `question` 嵌套对象 |
| `answers/articles/pins/questions ──正文──> contents` | 多态一对一 | 派生 |
| `pins ──转发自──> pins` | 自反，可空 | `source_pin_id` |

**一个刻意不建的关系**：点赞/收藏的**明细**。列表只给聚合计数
（`reaction.statistics`），而 `relationship.upvoted_followees` 只列"**我关注的人**里谁点了赞"——
**相对于抓取账号且不完整**，所以不入库。所以本模式**没有 `votes` 表**，只有计数。

---

# 5. 与向量层的关系

**向量不进关系表**。`contents` 只存元数据行，向量仍住在自研的分段存储里
（`segments/*.seg`）——**这正是"向量库 + 关系库分工"的真实形态**，也是一个值得写进报告的论点。

- **一个向量空间**，不分实体：线 3 的分段存储**一行不用改**
- 检索时按 `owner_type` 过滤
- **必须承认的语义问题**：短文本（问题标题 ~20 字）与长文本（回答中位 180 字、p95 4765 字）
  放同一个空间比余弦，本身不完全可比。查询时按类型过滤，并在报告里写明

---

# 6. 已知的取舍（要如实写进报告）

**取舍 1：文章没有正文，只有摘要。**
理由是它是**唯一需要为每条额外发一次请求**的实体，而实测有用户的文章数达 1,137 篇，
请求数会失控。**代价是文章的检索质量低于回答**——这是有意识的取舍，不是遗漏。

**取舍 2：关注图是采样的，不是完整的。**
每人固定抓 2 页（40 条）。实测种子用户的粉丝总数是 **211,876**，抓 2 页 = **覆盖 0.019%**。

> `users.follower_count` 是权威总数，与 `follows` 表里的入边数**必然不一致**——
> 差值就是未被采样的部分。**这个差值是可解释的，不是 bug。**

**取舍 3：问题表只有标题与时间。**
计数（回答数/关注数/浏览数）在列表端点里没有，要单独抓问题端点。**宁可不建列，也不建一排恒为 NULL 的列。**

**取舍 4：`is_org` 只有 70 个正例（占 1.9%）。**
基数偏低，作为过滤条件的收益有限——但它是一个真实的二值属性，值得保留。

---

# 7. 与三条已有线的关系（为什么这不是推翻重来）

| 已有 | 在单表世界 | 在这套模式里 |
|---|---|---|
| **谓词语言**（线 1） | 4 个硬编码字段 | 解析器**一行不用改**，字段表从硬编码改成按模式解析 |
| **统计信息**（线 2） | 来源分布 + 时间直方图 | 每列直方图 + 每表基数 + **连接选择率** |
| **代价模型**（线 2） | 存取路径只有 `{brute,ivf} × {post,pre}` | 增加**用哪个二级索引**、连接顺序 |
| **`EXPLAIN`**（线 2） | 只能解释"选哪个向量后端" | 解释索引选择、连接顺序、谓词下推 |
| **分段存储 / compaction**（线 3） | 向量物理层 | **原封不动** |

---

# 8. 一个必须先定的问题：关系层用什么实现

这是本设计里**最大的一个分叉**，而且它决定后面所有任务的形态。

**方案 A：用 SQLite 做关系层，自研分段存储做向量层。**
- 优点：立刻可跑、真 SQL、真 `EXPLAIN QUERY PLAN`、真事务；且这正是工业界做法（Milvus + PostgreSQL）
- 缺点：关系引擎不是自己写的

**方案 B：在已有存储引擎上自建关系层**（行存储 + B+ 树索引 + 连接执行 + 自己的 `EXPLAIN`）
- 优点：**"数据库原理"这门课要你造的东西，你全都造了**——切题度最高
- 缺点：工作量是 A 的数倍；而且会重新实现一遍成熟的东西

**我倾向 A 先做、B 作为其中一两个模块的深入**：
关系层用 SQLite 快速把七张表与查询跑通，**但索引那一块自己实现一遍**（B+ 树或哈希索引），
并让自研优化器在"用 SQLite 索引"与"扫自己的文件"之间做选择。
这样既有可跑的完整系统，又有"我造过索引"的实质。

---

## 8.1 已拍板：A + 索引自研（2026-09-29 实施完成）

**决定**：按上面那个倾向执行。理由是把钱花在**理解与对照**上，而不是重新发明连接与事务——
但**索引不能外包**，因为"索引怎么工作"是这门课唯一无法外包的东西。

**它最终长成了什么**（十步、39 个提交、合并于 `93fcc73`）：

| 层 | 谁实现 | 说明 |
|---|---|---|
| 关系查询（连接、事务、SQL） | **SQLite** | 真 SQL、真 `EXPLAIN QUERY PLAN`、真 WAL |
| **B+ 树索引** | **自研** | `src/sentidb/index/btree.py`：叶子存全键、分裂复制、删除再平衡 |
| **存取路径规划器** | **自研** | `src/sentidb/relational/planner.py`：按代价在索引/全表扫之间选 |
| 连接执行 | **自研** | `src/sentidb/relational/join.py`：谓词下推 + 连接顺序，与 SQLite 逐行对拍 |
| 向量检索 | **自研（线 3）** | 分段存储**一行未改**——这正是当初"一个向量空间"那个决定的回报 |

**对照实验的结论**（`reports/p10_relational_experiments.md`，三条臂 × 六档 × 30 次 × 3 轮）：

```
>500   命中 61   全表扫 5.100 ms | SQLite 索引 0.028 ms (182×) | 自研 B+ 0.020 ms (252×)
```

**自研 B+ 树在只取 id 时比 SQLite 的索引还快**——但这个读数必须**如实解释**：
在那个规模（1,439 行、全内存）下，它量的是 sqlite3 的 **C 边界每行开销**，不是算法优势；
而且自研树**给不出投影**（多要一列 `body_text` 时索引从 0.028 涨到 0.396 ms）。
**这个数据规模上 SQLite 的索引更划算**，报告里就是这么写的。

**模型的一处必须写清的外推**：标定出的 `ROW_FETCH_MS`（0.0004 ms/行）是**内存口径**。
真实磁盘库上它是随机 I/O，会大一到两个数量级——**那才是"选择性高时索引反而更慢"的原因**。
本库上翻转点算出来是 `s* ≈ 8.6`，而 `s ≤ 1`，**所以在这份数据上索引永远更划算**。
把这个结论原样写出来，比硬凑一个"翻转"更诚实。

**已知边界**（报告的"这不是什么"一节）：

- 关系层是 SQLite，**不是自研**；自研的只有 B+ 树、规划器与连接执行
- 自研 B+ 树**只索引一列**（`answers.voteup_count`），它是对照实验的对象，不是通用索引层
- 自研 B+ 树是**内存版、不落盘**——持久化要引入页格式与页分配，是独立的一件事
- `web.py` 没有暴露关系查询（Task 10 的 Files 列了它，但 Step 里没给判据，故未动）
- 不做：WAL/ARIES 自研、量化、grouping search、分区裁剪

**这一节记的是"当初为什么这么选"，不是"最终做成了什么"的完整清单**——
后者见 `docs/superpowers/plans/2026-09-28-sentidb-relational-line4.md`
（含 `G1–G24` 二十四条实施中发现的问题）。

