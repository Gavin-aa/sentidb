# 可查询字段清单：条件构建器的候选面

**日期**：2026-11-12
**性质**：只读调研。**没有改任何代码或数据**（见 §I）。
**用途**：给前端做条件构建器——凡是要出现在界面上的列，本文给它的类型、索引、实测有值率、以及"能不能进构建器"的裁定。
**输入**：`docs/superpowers/handoff/WHAT-IT-IS.md`、`docs/superpowers/decisions.md`（D-01 / D-02）、`discussion/2026-11-10-cli-surface-survey.md`、`src/sentidb/` 源码、真库 `_scratch/bge/mm`（1139 用户 / 84 问 / 84 答 / 178 文 / 271 想法 / 0 评论，`head=2`）。

---

## 0. 结论先行

1. **六类 64 列**：user 15 / question 4 / answer 13 / article 11 / pin 12 / comment 9（`loader.py:403-422`，实测 `columns_of` 逐类相等）。**13 个索引落在 13 个列上**（`schema.json:80-106` / `loader.py:426-435`）。
2. **8 列在任何数据里全空**：`user.voteup_count` / `thanked_count` / `found_via`、`answer.excerpt` / `like_count` / `favorite_count`、`article.voteup_count` / `comment_count`（`WHAT-IT-IS.md:134-136`，本文 §A.8 实测逐列复核，一致）。**`comment` 整类 0 行 ⇒ 它的 9 列全部不可用。**
3. **`predicate.parse` 是一门"比较代数"，不是 WHERE**：支持 `= / == / != / <> / < / <= / > / >= / in / not in / and / or / not / 括号`；**不支持**字符串包含、前缀、正则、`IS NULL`、`BETWEEN` 关键字（§B）。**没有 LIKE，意味着文本列进不了条件构建器。**
4. **时间列只有 10 个**（五类 × `created_at` / `updated_at`）。**`publish_time` 不存在**——它只活在设计稿 HTML 里（`mockups/03-workspace-v1.html:385`、`mockups/04-prototype-v1.html:772`）。**也没有"抓取时间 / 加入时间"列**（`aggregate.py:151-154`、`aggregate.py:1677` 自己写了这件事）。
5. **WHERE 有白名单，且按 kind 判**：列必须在**每个**选中的 kind 里都存在，否则退 3（`cli.py:2992-3009`）。**类型只查"数值 vs 文本"两族冲突**（`cli.py:3297-3336`），**时间列填 ISO 字符串不查**——会落到执行器抛 `ValueError`、**退 1 而不是 3**（实测，§C.2）。
6. **未建索引的列能筛，但会全表扫**：读数在 `#! 取数：row_reads=N（kind:scan）`（`cli.py:3565-3566`）。实测：`answer.created_at` 区间走 `idx_answers_created`（reads=60，表共 84 行）；**同一个时间窗打在 `article` / `pin` 上是全表扫**（reads=178 / 271，`article` 与 `pin` 的 `created_at` 没有索引）。
7. **最危险的一类不是"空列返回 0 行"，是"空列 + 区间"直接退 1**：`article.voteup_count >= 0` 在真库上**抛错**（`executor.py:491-503`），不是 0 行。跨类查询里 `--where "voteup_count >= 100"` 会在 article 那一支上炸掉整条命令。
8. **`excerpt` 是同名不同义**：`answer.excerpt` = 摘要（全空），`article.excerpt` = **文章的正文本体**（`loader.py:775`、`:1218-1222` 的 `MM_VECTOR_TEXT`）。一个不带 kind 的 `excerpt` 条件框必然在撒谎。
9. **建议五档**（议题 / 人群 / 时间 / 规模 / 来源），**共 18 个可用列**；其中真正该出现在首屏的只有 11 个；**唯一该出现的"输入框"是人员/问题选择器，不是自由文本**（§F）。
10. **一句话给前端**：构建器 = 一个 kind 选择器 + 一个 `--where` 串（由 3–4 个条件 AND 出来）+ 一对 `--since/--until`。**时间不要写进 `--where`**（ISO 字符串会退 1；epoch 整数能跑但要自己算时区）。

---

## A. 六类实体的列全表

### A.0 口径

- 列与类型：`loader.py:403-422`（`MM_SCHEMA`，与 `relational/schema.py:33-92` 的 SQLite DDL **逐列对应**，`loader.py:394` 自己写了这条约束）。建库时写进 `<store>/schema.json`（`state_digest.py:92`），**建库后不能加列**（`WHAT-IT-IS.md:53`）。
- 索引：`<store>/schema.json` 的 `indexed` 段（`data/mm_demo/schema.json:80-106`），与 `loader.py:426-435` 的 `MM_INDEXES` 是同一份。
- 有值：**实测**，真库 `_scratch/bge/mm`，逐列数"非 `None` 且非空串"。口径与 `mm-profile` 的 `n_present` 一致（`profile.py:301-307`）。
- 类型标签用五档：文本 / 数值 / 时间 / 布尔 / 引用（另一个实体）。`src_id` 单独叫"身份"。

### A.1 `user`（15 列，1139 行）

| # | 列 | 类型 | 索引 | 有值 | 备注 |
|---|---|---|---|---|---|
| 1 | `src_id` | 身份（CHAR(32) 32 位 hex） | — | 1139/1139 | 主键；`author_id` 存的就是它（`loader.py:739-740`） |
| 2 | `url_token` | 文本（唯一） | — | 1139/1139 | 主页标识；**不是** `author_id` 的取值（要解析，`cli.py:3075-3120`） |
| 3 | `name` | 文本 | — | 1139/1139 | |
| 4 | `headline` | 文本 | — | 721（418 个 `""`） | 空串不是 NULL，`= ''` 可筛 |
| 5 | `gender` | 数值（SMALLINT） | — | 1139/1139 | 实测 3 档：`1:483 / -1:383 / 0:273`（`profile.py:114` 同一组数）；**取值语义未找到映射** |
| 6 | `is_org` | 布尔 | — | 1139/1139 | `0:1115 / 1:24` |
| 7 | `is_vip` | 布尔 | — | 1139/1139 | `0:955 / 1:184` |
| 8 | `follower_count` | 数值 | **✓** | 1100/1139 | 39 NULL（资料页分支不写） |
| 9 | `answer_count` | 数值 | **✓** | 1102/1139 | 37 NULL |
| 10 | `articles_count` | 数值 | — | 1102/1139 | |
| 11 | `voteup_count` | 数值 | — | **0/1139** | ⛔ 全空；装载器不写（`loader.py:1024-1030`） |
| 12 | `thanked_count` | 数值 | — | **0/1139** | ⛔ 全空；同上 |
| 13 | `detail_state` | 文本 | — | 1139/1139 | `list:1100 / full:39`；**装载器元数据** |
| 14 | `depth` | 数值（SMALLINT） | — | 1139/1139 | `1:1100 / 0:39`；**与 `detail_state` 完全同构** |
| 15 | `found_via` | 引用（user，自引用外键 `schema.py:127`） | — | **0/1139** | ⛔ 全空；装载器不写（`loader.py:1028`、`:166` 写 NULL） |

### A.2 `question`（4 列，84 行）

| # | 列 | 类型 | 索引 | 有值 | 备注 |
|---|---|---|---|---|---|
| 1 | `src_id` | 身份（BIGINT） | — | 84/84 | 主键 |
| 2 | `title` | 文本 | — | 84/84 | 84/84 互不相同 |
| 3 | `created_at` | 时间（epoch 秒） | **✓** | 84/84 | 2014-04-03 .. 2026-09-29（上海时区显示） |
| 4 | `updated_at` | 时间 | — | 84/84 | 2016-01-27 .. 2026-10-03；与 `created_at` 相同的 45/84 |

**没有 `body`、没有作者、没有回答数**——问题只是"回答的容器"（`aggregate.py:89` 用它当理由把 question 排除出默认分组）。

### A.3 `answer`（13 列，84 行）

| # | 列 | 类型 | 索引 | 有值 | 备注 |
|---|---|---|---|---|---|
| 1 | `src_id` | 身份（BIGINT） | — | 84/84 | |
| 2 | `author_id` | 引用 user | **✓** | 84/84 | 只覆盖 **8 个作者**（distinct=8） |
| 3 | `question_id` | 引用 question | **✓** | 84/84 | 84 个问题 / 84 条回答（一对一） |
| 4 | `body_text` | 文本 | — | 83（1 个 `""`） | 纯文本正文 |
| 5 | `body_html` | 文本 | — | 84/84 | 与 `body_text` 同源（`loader.py:757-758`） |
| 6 | `excerpt` | 文本 | — | **0/84** | ⛔ 全空；平台详情响应不含该字段（抽样 300/300 都没有） |
| 7 | `created_at` | 时间 | **✓** | 84/84 | 2018-10-24 .. 2026-10-01 |
| 8 | `updated_at` | 时间 | — | 84/84 | 与 `created_at` 相同的 58/84 |
| 9 | `voteup_count` | 数值 | **✓** | 84/84 | 67 个不同值 |
| 10 | `like_count` | 数值 | — | **0/84** | ⛔ 全空：`reaction` 在详情响应里恒 null（`loader.py:752` 取 `{}`） |
| 11 | `favorite_count` | 数值 | — | **0/84** | ⛔ 全空：同上 |
| 12 | `comment_count` | 数值 | — | 84/84 | 44 个不同值 |
| 13 | `is_collapsed` | 布尔 | — | 84/84 | `0:82 / 1:2` |

### A.4 `article`（11 列，178 行）

| # | 列 | 类型 | 索引 | 有值 | 备注 |
|---|---|---|---|---|---|
| 1 | `src_id` | 身份（BIGINT） | — | 178/178 | |
| 2 | `author_id` | 引用 user | **✓** | 178/178 | 只有 **11 个作者** |
| 3 | `title` | 文本 | — | 178/178 | |
| 4 | `excerpt` | 文本 | — | 178/178 | **这是文章正文本体**，不是摘要（`loader.py:775`、`:1219`） |
| 5 | `created_at` | 时间 | — | 178/178 | 2016-09-20 .. 2026-10-01；**无索引** |
| 6 | `updated_at` | 时间 | — | 178/178 | 与 `created_at` 相同的 100/178 |
| 7 | `voteup_count` | 数值 | — | **0/178** | ⛔ 全空；装载器**写死 None**（`loader.py:788-790`） |
| 8 | `like_count` | 数值 | **✓** | 178/178 | 43 个不同值 |
| 9 | `favorite_count` | 数值 | — | 178/178 | 77 个不同值 |
| 10 | `comment_count` | 数值 | — | **0/178** | ⛔ 全空；平台响应里一次都没有（`loader.py:877`） |
| 11 | `is_paid` | 布尔 | — | 178/178 | `0:160 / 1:18` |

### A.5 `pin`（12 列，271 行）

| # | 列 | 类型 | 索引 | 有值 | 备注 |
|---|---|---|---|---|---|
| 1 | `src_id` | 身份（BIGINT） | — | 271/271 | |
| 2 | `author_id` | 引用 user | **✓** | 271/271 | 26 个作者 |
| 3 | `body_text` | 文本 | — | 271/271 | 正文由 `pin_to_text` 拼（`loader.py:801-802`），**不含表情标记** |
| 4 | `created_at` | 时间 | — | 271/271 | 2020-05-01 .. 2026-10-03；**无索引** |
| 5 | `updated_at` | 时间 | — | 271/271 | 与 `created_at` 相同的 259/271 |
| 6 | `like_count` | 数值 | **✓** | 271/271 | 58 个不同值 |
| 7 | `comment_count` | 数值 | — | 271/271 | 33 个不同值 |
| 8 | `reaction_count` | 数值 | — | 271/271 | 58 个不同值；**与 `like_count` 强相关**（本库 58 vs 58） |
| 9 | `repin_count` | 数值 | — | 271/271 | `0:267 / 1:4`；近零方差 |
| 10 | `source_pin_id` | 引用 pin（**无外键**，`schema.py:123`） | — | **2/271** | 269 个 NULL；只在"转发"的 2 条上有值 |
| 11 | `state` | 文本 | — | 271/271 | `normal:269 / muted:2` |
| 12 | `is_deleted` | 布尔 | — | 271/271 | **只有 1 个取值**（`0:271`）⇒ 恒 0 |

### A.6 `comment`（9 列，**0 行**）

| # | 列 | 类型 | 索引 | 有值 | 备注 |
|---|---|---|---|---|---|
| 1 | `src_id` | 身份（BIGINT） | — | 0/0 | 整类无行 |
| 2 | `answer_id` | 引用 answer（**无外键**，`schema.py:134-140`） | **✓** | 0/0 | |
| 3 | `author_id` | 引用 user | **✓** | 0/0 | |
| 4 | `body_text` | 文本 | — | 0/0 | |
| 5 | `like_count` | 数值 | — | 0/0 | |
| 6 | `dislike_count` | 数值 | — | 0/0 | |
| 7 | `created_at` | 时间 | — | 0/0 | 无 `updated_at` |
| 8 | `child_comment_count` | 数值 | — | 0/0 | 默认 0 |
| 9 | `is_author` | 布尔 | — | 0/0 | 默认 0 |

> `comment` 的两个索引是"为零行准备的"：建库时按 `MM_INDEXES` 建（`loader.py:432-434`），数据却一条没有。**这是"索引存在"≠"列可用"的最好例子。**

### A.7 13 个索引，落在哪 13 列上

| 索引 | kind.列 | 为什么建（`loader.py:426-435` 的声明 + `schema.py:150-161` 的理由） |
|---|---|---|
| 1 | `user.follower_count` | 粉丝数区间（`schema.py` 里没有、只有多模型库有） |
| 2 | `user.answer_count` | 回答数区间（同上） |
| 3 | `question.created_at` | 问题的时间范围（同上） |
| 4 | `answer.author_id` | 某用户的回答 |
| 5 | `answer.question_id` | 某问题下的回答 |
| 6 | `answer.voteup_count` | 范围 + 排序；实测 59.5× 收益（`schema.py:153`） |
| 7 | `answer.created_at` | 时间范围 |
| 8 | `article.author_id` | 某用户的文章 |
| 9 | `article.like_count` | （多模型库多出来的那一半） |
| 10 | `pin.author_id` | 某用户的想法 |
| 11 | `pin.like_count` | （同上） |
| 12 | `comment.answer_id` | 某条回答下的评论 |
| 13 | `comment.author_id` | 某人评论过哪些回答 |

**两份索引声明不是同一份**：关系侧 `schema.INDEXES` 只有 **10** 条（`schema.py:150-161`，其中 8 条是实体表、2 条是 `follows`），多模型库 **13** 条（`schema.json:80-106`）。差集是 `user.follower_count`、`user.answer_count`、`question.created_at`、`article.like_count`、`pin.like_count` 这 5 列——**规划器看不见它们**（它读 `schema.INDEXES`，`planner.py:270`），但执行器取数发生在 `MultiModelStore` 上。

> ⚠️ 两处计数不一致：`executor.py:53-54` 的注释说"反过来有 **6** 列在新库上有索引而规划器看不见"，我逐列对拍得到的是 **5** 列。**第 6 列未找到。**

**没建索引、但会被条件构建器砸上去的列**（重要）：
`article.created_at`、`pin.created_at`、`answer.updated_at`、`question.updated_at`、所有 `is_*`、`pin.state`、`comment.created_at`。⇒ **同一个时间窗，answer/question 走索引，article/pin 全表扫**（实测见 §C.3）。

### A.8 "全空"与"装载器不写"是两件事（实测复核）

| 列 | 实测 | 原因（代码） | 类别 |
|---|---|---|---|
| `user.voteup_count` | 0/1139 | 两个观测来源都不含它在 `USER_PROFILE_COLUMNS` / `USER_LISTING_COLUMNS`（`loader.py:649-654`），`_mm_user_row` 一律置 None（`:1026-1028`） | **装载器不写** |
| `user.thanked_count` | 0/1139 | 同上 | **装载器不写** |
| `user.found_via` | 0/1139 | 显式 `"found_via": None`（`loader.py:1028`）；SQL 路径也是 NULL（`:166`、`:198`） | **装载器不写**（D-03 将来要用） |
| `answer.excerpt` | 0/84 | 投影**读了**（`loader.py:758`），但详情响应没有该键（抽样 300/300 无 `excerpt`） | 平台不给 |
| `answer.like_count` | 0/84 | 读 `reaction.statistics.like_count`（`loader.py:752`、`:762`），而详情响应的 `reaction` 恒 null（抽样 300/300） | 平台不给 |
| `answer.favorite_count` | 0/84 | 同上（`statistics.favorites`） | 平台不给 |
| `article.voteup_count` | 0/178 | **写死 `None`**（`loader.py:788-790` 注释原话："这一列**恒 None**"） | **装载器不写** |
| `article.comment_count` | 0/178 | `payload.get("comment_count")` 恒缺失（`loader.py:877`） | 平台不给 |

**这两类对界面的后果完全一样：这一列没有值。** 区别只在将来修得动修不动——上面 4 条"装载器不写"里，`found_via` 有 D-03 明确要写（`decisions.md:194-203`），另外三条没有任何计划。

---

## B. `predicate.parse` 到底支持哪些谓词形式

解析器在 `src/sentidb/predicate.py`（633 行，自包含，`predicate.py:7-10` 明令不许 import 本项目其它模块）。**用户可写的语法由 `parse()` 一处定义**（`predicate.py:426-455`）。

### B.1 逐形式裁定

| 形式 | 结论 | 写法 | 证据 |
|---|---|---|---|
| **等值** | **支持** | `= x` / `== x` | 运算符表 `predicate.py:91`；`_OP` 映射 `translate.py:26-27`；求值 `:328-331` |
| **不等** | **支持** | `!= x` / `<> x` | 同上 `:330-331` |
| **数值比较** `>` `<` `>=` `<=` | **支持** | 只对**数字字面量**或 `表.列` | `:332-338`；但注意 §B.2 第 3 条——文本字面量也能过语法，运行期炸 |
| **区间** | **部分** | ❌ 没有 `BETWEEN` 关键字；✅ 两个比较 + `and` 等价 | `Between` 节点存在（`:345-398`）但**解析器不产生它**（`:366-373` 原话）；只由 `--since/--until` 造（`cli.py:3034-3049`） |
| **`in` 列表** | **支持** | `列 in [1, 2]` / `列 not in ['a']` | `:562-583`；`InSet` `:401-423`。空列表语义 = **谁也不匹配**（`:404-407`） |
| **字符串包含 / 前缀** | **不支持** | — | 没有 `LIKE` / `contains` / `%`；词法白名单里 `%` 是"无法识别的字符"（`:189-199`） |
| **空值判断** | **不支持** | — | 没有 `IS NULL` / `is null`；字面量只能是 `string` 或 `number`（`:586-591`），写 `= null` 会报"需要一个值" |
| **正则** | **不支持** | — | `~` 不在词法字符集（`:195-199`） |
| **`and`** | **支持**（扁平 n 元） | `and` 或 `&&` | `:502-508`、`And` `:597-608` |
| **`or`** | **支持**（扁平 n 元） | `or` 或 `\|\|` | `:482-499`、`Or` `:610-620` |
| **`not`** | **支持**（前缀） | `not` 或 `!` | `:511-520`、`Not` `:623-633` |
| **括号** | **支持** | `( … )`，**嵌套上限 100** | `:527-532`；上限 `:115`、判定 `:458-469` |

### B.2 三条必须知道的边界（不是"不支持"，是"支持了但危险"）

| # | 事实 | 后果 | 证据 |
|---|---|---|---|
| 1 | **裸列名会被自动补前缀**，但只在"唯一"时 | 多 kind 共有列（`author_id`、`created_at`）写裸名 ⇒ 歧义 ⇒ 3 | `cli.py:2942-2964`（重写）→ `:3012-3031`（先原文后补前缀） |
| 2 | **`表.列` 在解析期不查存在性** | 列名拼错不会在 parse 期炸，要靠 `_check_where_columns`（`cli.py:2992`）或 `translate._split`（`translate.py:30-42`） | `predicate.py:542-558` |
| 3 | **`表.列` 的字面量类型在解析期不校验**（查不到类型契约就原样放行） | `answer.created_at >= '2026-01-01'` **能解析**，然后在执行器里 `int >= str` 抛错 | `predicate.py:250-260`（"查不到字段契约的…原样交出去"）、`executor.py:489-503` |

### B.3 在"哪一层"能用满这套语法

| 入口 | 谓词能力 | 证据 |
|---|---|---|
| `mm-relational --where` | **全集**（§B.1 全表） | `cli.py:7766-7768` → `_where_node` `:3012` |
| `mm-relational --statement … WHERE …` | **全集**（原文子串照抄给同一个解析器） | `querylang.py:537-539`（"谓词归 `predicate.parse`，本层一个字都不解析"）；`cli.py:3712-3724` |
| `mm-query` 关系语句 | **全集**（与上一条同一编译产物） | `cli.py:3712-3717` |
| **混合语句 / `mm-hybrid` 的 `WHERE`** | **只认 `voteup_count > 非负整数` 一个形状** | `querylang.py:33-38`、`:446-479`；`PUSHED_COLUMN` `:65` |
| `mm-agg` | **没有 `--where`** | `aggregate.py:64` 作者自述 |

> 于是"条件构建器能不能用满这套语法"的答案是：**能，但只在 `mm-relational` 这一条命令上**。前端若把条件接到 `mm-hybrid` 或 `mm-agg`，能用的只剩一个下限或无。

---

## C. WHERE 里能用哪些列

### C.1 有白名单，而且按 kind 判两次

| 判据 | 内容 | 证据 |
|---|---|---|
| **第一次：列存在吗** | 谓词里每个字段去掉前缀后的列名，必须在**每一个**选中的 kind 的声明列里；缺一个 ⇒ **3**，消息列出缺它的 kind 并建议 `--kind <有这列的那一类>` | `cli.py:2992-3009`（`_check_where_columns`） |
| **裸列名归一** | 写了 `kind.列` ⇒ 只核对；裸名在恰好一个 kind 里有 ⇒ 补前缀；多处有 ⇒ **3**（列候选全列出来）；一处没有 ⇒ **3** | `cli.py:2901-2939`（`_resolve_column`） |
| **前缀补写** | 先按原文解析，失败再把每个裸名补成 `kinds[0].列` 重解析一次；补完仍不行 ⇒ 3 | `cli.py:3012-3031` |
| **kind 本身** | 不在 `store.kinds()` ⇒ 3 | `cli.py:3585-3588` |

⇒ **`--where` 的列白名单 = 库自己声明的列**（`store.columns_of(kind)`），没有第二份清单。**这是好事**：schema 加了列，构建器不用改；坏处是**没有任何"这一列值不存在"的校验**（全空列照样过白名单，见 §C.4）。

### C.2 类型校验：查"数值 vs 文本"，不查时间

| 情形 | 结果 | 证据 |
|---|---|---|
| **数值列**，字面量是"看起来像数字的字符串"（`voteup_count > '100'`） | **3**，消息说"去掉引号" | `cli.py:3325-3330`；判据 `_looks_numeric` `:3291-3294` |
| **文本列**，字面量是数字（`name = 123`） | **3**，消息说"加引号" | `cli.py:3331-3336` |
| **时间列**（`INTEGER` 亲和），字面量是 ISO 字符串（`created_at >= '2026-01-01'`） | **不拦** ⇒ 执行器 `int >= str` ⇒ `ValueError` ⇒ **退 1** | 实测；`executor.py:489-503`；退出码映射 `cli.py:8260-8288` |
| 关系侧没声明的列（自定义 schema） | **跳过检查**（不猜类型） | `cli.py:3316-3319` |
| 文本列与文本字面量比较 | **不拦**（合法） | 同上 |
| 全空列与数字字面量做**区间** | **不拦** ⇒ 行里是 `None` ⇒ `TypeError` ⇒ `ValueError` ⇒ **退 1** | 实测：`article.voteup_count >= 0`；`executor.py:500-503` |
| 全空列与数字字面量做**等值/`in`** | **不拦，静默 0 行** | 实测：`answer.like_count = 0` ⇒ 0 行、退 0 |

> 所以"拿文本列比数字"是**当场 3（好）**；"拿时间列比日期串"是**跑到执行期 1（不好）**。**构建器必须自己保证：时间只通过 `--since/--until` 传，不进 `--where`。**

### C.3 未建索引的列：能用，会全表扫，读数看得出来

执行器的取数动作三档：`get_row`（主码等值）/ `scan_index` / `all_rows`（`executor.py:604-618`）。下推**只接受"非负整数能变成的区间"**（`executor.py:334-359`）：

- 文本相等、`!=`、负数、浮点 ⇒ **没有可用区间** ⇒ 全表扫（`:337-343` 原话）。
- 列上没索引 ⇒ 规划器只有"全表扫"一个候选（`planner.py:264-278`）。
- 有索引但代价不合算 ⇒ 也可能选全表扫（`planner.py:280`）。

**读数在哪**：人读形态最后一行 `#! 取数：row_reads=N（kind:scan 或 index idx_xxx）`（`cli.py:3565-3566`；`readings["index"]` 在 `:3399-3404` 组装），`--json` 在 `readings` 段（`:3518`）。

**实测（真库，逐条只读跑执行器）**：

| 谓词 | kind | 取数动作 | row_reads | 命中 | 索引 |
|---|---|---|---|---|---|
| `created_at ∈ [0, 1.79e9)` | answer | **index** | **60** | 60 | `idx_answers_created` |
| `created_at ∈ [0, 1.79e9)` | article | **scan** | **178** | 174 | — |
| `created_at ∈ [0, 1.79e9)` | pin | **scan** | **271** | 232 | — |
| `voteup_count >= 1` | answer | **index** | **77** | 77 | `idx_answers_voteup` |
| `like_count >= 1` | article | **scan** | **178** | 103 | — |
| `is_collapsed = 1` | answer | **scan** | 84 | 2 | — |
| `body_text = 'x'` | answer | **scan** | 84 | 0 | — |

> ⚠️ 一个隐藏坑：`_relational_fetch` 只把**第一个** kind 的索引标签写进 `readings["index"]`（`cli.py:3399`，`if readings["index"] is None`）。**跨类查询的读数只说第一个 kind 用了什么**，其余 kind 的取数方式不在读数里（per-kind 的 `scanned` 是分开的，`:3409`）。

### C.4 白名单之外，真正该拦而没人拦的

| 该拦的 | 今天发生什么 | 建议 |
|---|---|---|
| 全空列做区间/比较 | **退 1 抛错**（§C.2 最后两行） | 构建器根本不提供这些列（§E） |
| 全空列做等值 | **静默 0 行** | 同上；若要兜底，靠 `mm-profile` 的 `all_null` 提示（`05-explore.md:478-487`） |
| 时间列写 ISO 串 | **退 1** | 时间走 `--since/--until` |
| 布尔列写 `true` / `false` | 解析期报"需要一个值" ⇒ 3 | 构建器一律发 `= 1` / `= 0` |
| `article.created_at` / `pin.created_at` 区间 | 能用，全表扫（178 / 271 行，本库还无所谓） | 可接受；在万行库上要提前说 |

---

## D. 时间列到底有几个

### D.1 列级：10 个，只有两个名字

| kind | `created_at` | `updated_at` | 语义 | 证据 |
|---|---|---|---|---|
| `question` | ✓ | ✓ | 问题提出 / 最后编辑 | `loader.py:721-722`（`created` / `updated_time`） |
| `answer` | ✓ | ✓ | 回答发布 / 最后编辑 | `loader.py:759-760`（`created_time` / `updated_time`） |
| `article` | ✓ | ✓ | 文章发布 / 最后编辑 | `loader.py:786-787`（`created` / `updated`） |
| `pin` | ✓ | ✓ | 想法发布 / 最后编辑 | `loader.py:811-812`（`created` / `updated`） |
| `comment` | ✓ | ✗ | 评论发布；**没有 `updated_at`** | `loader.py:1210` |
| `user` | ✗ | ✗ | **一个时间列都没有**（没有账号年龄，`WHAT-IT-IS.md:133`） | `loader.py:404-406` |

**取值 = 秒级 epoch 整数**（`multimodel.py:622`、`loader.py:741`）。缺席落 `0`（answer/article/pin/comment）或 `None`（question，`loader.py:721-722` 没有 `or 0`）——**两种"没有时间"的表示并存**，这是构建器要注意的：`created_at = 0` 的行在做区间判断时会被算成 1970 年。

### D.2 不是列、但同名的"时间"

| 名字 | 是什么 | 能不能进 WHERE | 证据 |
|---|---|---|---|
| `committed_at` | **入库时间**：`commits.log` 每条提交的秒级 epoch（16 B `<Qq>` = seq + committed_at） | **不能**（不是列，只在 `--json` / `mm-version` 的读数里） | `multimodel.py:515`、`:4639-4672`；展示口径 `cli.py:2357-2360` |
| `born_seq` / `dead_seq` | 版本坐标（这一行在第几次提交出生/死亡） | **不能**（版本账，不是列） | `multimodel.py:606-622` |
| `member.at_seq` | 区成员加入时**那一刻的 head**（D-02） | **不能**（在 `app.db`，且语义是"取哪一版的快照"，不是"什么时候加入"） | `decisions.md:140-146`；`appdb.py:362-370` |
| `publish_time` | **只在设计稿 HTML 里出现的语法糖** | **不存在** | `docs/superpowers/design/mockups/03-workspace-v1.html:385`、`04-prototype-v1.html:772,780,800` |
| 抓取时间 / 采集时间 | **没有这一列** | 不存在 | `aggregate.py:151-154`（列了一串候选名，正因库里没有）；`aggregate.py:1677` 原话："行里没有「采集时间」这一列（created_at 是内容自己的时间，不是入库时间）" |

### D.3 时区：三个口径，别混

| 场景 | 口径 | 证据 |
|---|---|---|
| **库里的值** | epoch 秒（UTC 瞬间），**不带时区** | `loader.py:741`；`multimodel.py:622` |
| **谓词里的时间字面量**（`--where "created_at >= '…'"`） | 带 `Z` / `+08:00` 按其解；**不带时区一律按 UTC** | `predicate.py:42-61`（原话："静默按本地时区解释会让同一份脚本在两台机器上切出不同的窗口"） |
| **`--since` / `--until`** | **Asia/Shanghai 自然日，含首含尾**，翻成 `[lo, hi)` | `events.py:613-637`；`TZ_NAME` `:143`；`_day_start` `:654-656` |
| **导出的 `*_at` 双写** | 原值 epoch int + `<列名>_sh`（`Asia/Shanghai` + `+08:00`） | `exports.py:91-100` |
| **历史版本的人读形态** | `created_at`/`updated_at` **按 payload 原样显示**（库不改它的时区）；`committed_at` 按上海显示 | `cli.py:2357-2360` |
| **页面/分析的分桶** | 上海自然日 / 周 / 月 / 季 / 年；另有 `@hour` / `@weekday` 节律维度 | `aggregate.py:97-100`、`:143-144` |

> **同一件事（"2026-03-12 这一天"）在三个地方有三种解释方式**：`--since` 是上海自然日、`--where` 的裸日期是 UTC、导出的 `_sh` 是上海。`events.py:617-621` 自己把这条冲突写成了注释。**条件构建器只有一个正确出口：时间走 `--since/--until`。**

---

## E. 哪些列"看起来能筛、实际没用"

这一节按"为什么不该进条件构建器"分六类。**每一类都给可复核的读数。**

### E.1 全空列（8 列）——**绝对不进**

| 列 | 读数 | 把它放进构建器的后果 |
|---|---|---|
| `user.voteup_count` | 0/1139 | `> 0` ⇒ **退 1**；`= 0` ⇒ **静默 0 行** |
| `user.thanked_count` | 0/1139 | 同上 |
| `user.found_via` | 0/1139 | 同上（等值静默 0 行） |
| `answer.excerpt` | 0/84 | 同上 |
| `answer.like_count` | 0/84 | 同上 |
| `answer.favorite_count` | 0/84 | 同上 |
| `article.voteup_count` | 0/178 | 同上 |
| `article.comment_count` | 0/178 | 同上 |

**为什么不该进**：用户会看到"0 条结果"并以为数据里真没有；做区间时更糟，整条命令**退 1**（实测，§C.2）。而 `mm-profile` 早就把 `all_null` 报成缺口（`05-explore.md:478-487`），**构建器没有理由再把这些列摆出来让人踩一次**。

### E.2 整类无行（`comment` 的 9 列）——**绝对不进**

| 列 | 读数 |
|---|---|
| `comment.src_id` / `answer_id` / `author_id` / `body_text` / `like_count` / `dislike_count` / `created_at` / `child_comment_count` / `is_author` | **0 行**（真库 `comment` 表 0 条） |

**为什么不该进**：一个"评论数 > N"或"评论者"条件在今天的库里**永远 0 条**，而且**没有任何读数会说"这一类没有数据"**——`mm-relational --kind comment` 会走"这一类在这个库里 0 行"的空态（`cli.py:3452-3470`），但条件构建器如果只渲染"评论"分组，用户会以为筛选生效了。

> 更细的一层：`comment` 的两条索引是**建了但永远用不上**（§A.6）。索引的存在会让人误判"评论查询是被支持的"。

### E.3 装载器元数据（2 列）——**不该进**

| 列 | 读数 | 为什么 |
|---|---|---|
| `user.detail_state` | `list:1100 / full:39` | 这是**我们抓得多深**，不是这个人的属性。筛"full"等于筛"我们多抓了 39 个人" |
| `user.depth` | `1:1100 / 0:39` | **与 `detail_state` 完全同构**（`loader.py:645-654` 三档来源：详情 0 < 列表 1 < 补行 2） |

**为什么不该进**：这是数据采集的元信息，不是研究对象。而且**两列表达同一件事**（0↔full，1↔list），放进构建器必然出现"筛了 depth=0 又筛 detail_state=list ⇒ 0 条"这种自相矛盾的组合。它们该出现在"数据质量"面板，不该出现在条件里。

### E.4 语义近义，只该用其中一个（4 组）

| 组 | 近义对 | 读数 | 该留哪个 |
|---|---|---|---|
| **时间** | `created_at` vs `updated_at` | 完全相同：question 45/84、answer 58/84、article 100/178、pin 259/271 | **留 `created_at`**（"发布时间"）；`updated_at` 只在 article 上有 44% 的差异，question 差 46%、answer 差 31%、pin 只差 4%，且它回答的是"平台最后动过它"，不是研究场景里的"何时发生" |
| **正文** | `body_text` vs `body_html` | answer：84 与 83 行有值，同一份内容 | **留 `body_text`**；`body_html` 只在展示层用（`mm-agg` 也把 `body_html` 排进长度列的最后一位，`aggregate.py:94-95`） |
| **跨类同名** | `answer.excerpt` vs `article.excerpt` | answer 0/84（摘要）；article 178/178（**正文本体**） | **两个都不进构建器**：一个全空，另一个语义是"正文"，而正文没有 LIKE（§E.7） |
| **身份** | `user.src_id` vs `user.url_token` | 1139/1139 都唯一；但内容表的 `author_id` 存的是 **`src_id`（32 位 hex）**，不是 `url_token` | **构建器只认 `src_id`**；用户输 `url_token` 必须由前端解析（`cli.py:3075-3120` 那套三步，否则"同一个人两个答案"） |

### E.5 零方差 / 近零（3 列）——**不进**

| 列 | 读数 | 后果 |
|---|---|---|
| `pin.is_deleted` | **只有 1 个取值**（`0:271`） | 筛 `=1` 永远 0 条；筛 `=0` 恒全中（等于没筛）。`05-explore.md:388` 把"单值列"列为反模式："当筛选条件用 ⇒ 永远全中/全空" |
| `pin.repin_count` | `0:267 / 1:4` | 只有 4 条非零；`>= 1` 命中 4 条，`>= 2` 命中 0 条——**分档没有意义** |
| `pin.source_pin_id` | **2/271 有值** | 等值能筛（269 个 NULL 被 `None == x` 排掉，实测命中 1 条），但**做区间/`>=` 会退 1**；从"转发链"研究的角度看它只有 2 条，撑不起一个筛选维度 |

### E.6 跨类不可比（一组）——**不该做成"全局热度筛选"**

| 列 | 哪些 kind 有值 | 为什么不能并成一个条件 |
|---|---|---|
| `voteup_count` | **只有 answer**（84/84）；article 全空；pin **没有这一列** | 跨类 ⇒ article 分支退 1 |
| `like_count` | article 178/178、pin 271/271、answer **0/84** | 跨类 ⇒ answer 分支静默 0 行 / 区间退 1 |
| `comment_count` | answer 84/84、pin 271/271、article **0/178** | 同上 |
| `favorite_count` | article 178/178；answer 0/84 | 同上 |
| `reaction_count` / `repin_count` | 只有 pin | 只是想法自己的量纲 |

**证据链**：`05-explore.md:242-244` 的跨类型表、`:358`（`cross_type_heat` = `partial`）、`04-analysis.md:78`（8 条全空列逐 kind）、以及本节的实测。**结论：`voteup_count` / `like_count` / `comment_count` 是三个不同的量纲，不能放进同一个"热度 ≥ N"控件**——构建器必须先固定 kind，再给该 kind 有的那个量。

### E.7 有值、但"筛"这个动词不成立（文本列）——**不进入条件区**

| 列 | 读数 | 为什么 |
|---|---|---|
| `question.title` | 84/84，84 个不同值 | 只能 `= '完整标题'`（精确相等），没有 LIKE / 包含 / 前缀（§B.1） |
| `answer.body_text` / `body_html` | 83 / 84 | 同上；`body_html` 是 HTML 串，精确相等几乎不可能命中 |
| `article.title` / `excerpt` | 178 / 178 | 同上 |
| `pin.body_text` | 271/271 | 同上 |
| `user.name` / `headline` / `url_token` | 1139 / 721 / 1139 | 同上 |

**实测**：`answer.body_text = 'x'` 能跑，全表扫 84 行，命中 0（§C.3）。

**为什么不该进条件构建器**：用户对文本列的期望是"包含关键词"，而这门语言**没有这个能力**（`predicate.py:189-199` 的词法里没有 `%`、`:586-591` 的字面量只有数字与字符串）。把它做成输入框，等于承诺一个做不到的交互。**文本的入口是 `mm-vector` / `mm-hybrid`（相似检索），不是 WHERE。**

> 这一条是本文最容易被忽略的：**一个"标题包含"输入框会在界面上看起来完全正常，然后永远返回 0 条。**

### E.8 一句话汇总"绝对不进"的清单

**8 个全空列** + **comment 的 9 列** + `user.detail_state` + `user.depth` + `pin.is_deleted` + `pin.repin_count` + `pin.source_pin_id` + 全部文本列（作为筛选条件）+ `updated_at`（作为时间条件）+ `body_html`。

---

## F. 建议的分档

排序按**研究场景**，不按 schema 顺序。**五档 + 一个前置选择器。**

### F.0 第 0 档（前置，不是条件）：kind 选择器

| 项 | 内容 |
|---|---|
| 控件 | **多选**（checkbox），默认 `answer`（`mm-relational` 的缺省语义是"给一个 kind"，`cli.py:3583-3584`） |
| 为什么必须在条件之前 | ① 跨类同名列不同义（§E.4）；② 热度不可比（§E.6）；③ 谓词要求列在**每个**选中 kind 里都有（`cli.py:2992-3009`）——先选类，条件面板才知道能摆哪些列 |
| 输出 | `--kind a b` |

### F.1 第 1 档：**议题**（what it's about）

| 列 | kind | 控件 | 说明 / 输出 |
|---|---|---|---|
| `question_id` | answer | **引用选择器**（搜标题、选一个问题，显示 `title`，提交 `src_id`） | `--where "question_id = 123"`。**这是"议题"唯一诚实的入口**：answer 与 question 在本库是 1:1（84/84），一个问题就是一个议题边界 |
| `author_id` | answer/article/pin/comment | **引用选择器**（搜人名，提交 `src_id`） | `--where "author_id = '018591f0…'"`；**绝不要让用户手输 `url_token`**（要解析，`cli.py:3075-3120`） |
| `title` / `body_text` / `excerpt` | 各类 | **不出现** | 无 LIKE（§E.7）；关键词入口属于相似检索，不属于条件 |
| `source_pin_id` | pin | **不出现** | 2/271（§E.5） |

> 这一档最重要的一句话：**"议题"在今天的可查询面上不是文本，是 `question_id` 与 `author_id` 两个引用。** 想按"讲什么"筛，得走 `mm-vector --similar`，那是另一个入口。

### F.2 第 2 档：**人群**（who）

| 列 | kind | 控件 | 输出 |
|---|---|---|---|
| `gender` | user | **单选下拉**（3 档：1 / -1 / 0，附"未知"标签） | `--where "gender = 1"`。**取值语义未找到映射**（§A.1 / §I），标签需产品确认 |
| `is_org` | user | **三态下拉**（是 / 否 / 不限）→ `= 1` / `= 0` | `--where "is_org = 1"` |
| `is_vip` | user | 同上 | `--where "is_vip = 1"` |
| `follower_count` | user | **区间**（两个数字框，任一可空） | `--where "follower_count >= 1000"` + `"… < 10000"`；**走索引**（§A.7） |
| `answer_count` | user | 区间 | 走索引 |
| `articles_count` | user | 区间 | **无索引**，全表扫（1139 行，可接受） |

> 注意：这一档的列在 `user` 上，而**内容行只有 `author_id`**。想"筛出粉丝 > 1 万的作者的回答"需要一次**换身份**（`decisions.md:92-103` 记的 D-01 待补件），**今天没有这个算子**。所以首版构建器只能在 `--kind user` 时提供人群条件；跨到回答要靠 `--join user:src_id:author_id` 拼宽表后筛（`cli.py:3147-3189`），**行身份仍是回答**。这一条建议在界面上写成一句提示，而不是假装它成立。

### F.3 第 3 档：**时间**（when）——只有一格

| 列 | kind | 控件 | 输出 |
|---|---|---|---|
| `created_at` | answer/article/pin/question/comment | **日期区间**（两个日期选择器，含首含尾） | **`--since` / `--until`**，不写进 `--where` |
| `updated_at` | — | **不出现**（可放"高级"折叠） | 理由：与 `created_at` 相同比例 54%–96%（question 45/84、answer 58/84、article 100/178、pin 259/271，§E.4）；且"最后编辑时间"不是研究场景里的主时间轴 |
| 采集时间 / 加入时间 | — | **不出现** | 不存在这一列（§D.2） |

**必须写在界面上的两句**：① 时区 = Asia/Shanghai 自然日、含首含尾（`events.py:613-637`）；② **不要**把它改写成 `--where "created_at >= '2026-01-01'"` —— ISO 串会让命令退 1（§C.2 实测）。

### F.4 第 4 档：**规模**（how much）——按 kind 变

| 列 | 可用 kind | 控件 | 输出 |
|---|---|---|---|
| `voteup_count` | **answer** | 区间 | `--where "voteup_count >= 100"`；走索引 |
| `like_count` | **article / pin** | 区间 | 两类的数值量纲相同（都是"喜欢"），可共用；answer 上全空 ⇒ **answer 被选中时这一格禁用** |
| `comment_count` | **answer / pin** | 区间 | article 上全空 ⇒ 选中 article 时禁用 |
| `favorite_count` | **article** | 区间 | 仅 article |
| `reaction_count` | **pin** | 区间 | 仅 pin |
| `repin_count` | pin | **不出现** | 267/271 为零（§E.5） |
| `child_comment_count` | comment | **不出现** | 整类 0 行 |
| `@len`（正文长度分段） | — | **不出现** | 它是 `mm-agg` 的**维度**（`aggregate.py:94-95`、`:104`），不是 WHERE 条件，无法在 `mm-relational` 里表达 |

> 这一档的 UI 关键是**随 kind 联动禁用**。同一个"热度"控件在不同 kind 下指的是不同的列；界面上必须显示列名或量纲（"赞同数" / "喜欢数" / "评论数"），不能只写"热度"。

### F.5 第 5 档：**来源 / 状态**（provenance & state）

| 列 | kind | 控件 | 输出 |
|---|---|---|---|
| `is_collapsed` | answer | 三态下拉（被折叠 / 未折叠 / 不限） | `= 1` / `= 0`；`1:2` 只有 2 条 |
| `is_paid` | article | 三态下拉 | `0:160 / 1:18` |
| `state` | pin | **下拉**（2 值：`normal` / `muted`） | `--where "state = 'muted'"`（文本列，只能等值，全表扫） |
| `is_deleted` | pin | **不出现** | 恒 0（§E.5） |
| `detail_state` / `depth` | user | **不出现**（属"数据质量"面板） | §E.3 |
| `url_token` / `src_id` | 各类 | **不出现**（"定位一条"用 `--id`，不是条件） | — |

### F.6 五档的界面形态（一张表）

| 档 | 场景 | 列 | 控件 | 提交到 |
|---|---|---|---|---|
| 0 | 先决 | kind | 多选 | `--kind` |
| 1 | 议题 | `question_id`、`author_id` | 引用选择器（**唯一需要"输入"的地方，且是搜+选，不是自由文本**） | `--where`（等值） |
| 2 | 人群 | `gender`、`is_org`、`is_vip`、`follower_count`、`answer_count`、`articles_count` | 下拉 / 三态 / 区间 | `--where`（等值 + 区间） |
| 3 | 时间 | `created_at` | 日期区间 | **`--since` / `--until`** |
| 4 | 规模 | `voteup_count`、`like_count`、`comment_count`、`favorite_count`、`reaction_count` | 区间（随 kind 禁用） | `--where` |
| 5 | 来源/状态 | `is_collapsed`、`is_paid`、`state` | 下拉 / 三态 | `--where` |

**合计 18 个可用列**（第 1 档 2 + 第 2 档 6 + 第 3 档 1 + 第 4 档 5 + 第 5 档 3 + kind 本身），其中首屏该出现的 11 个（kind、question_id、author_id、gender、is_org、follower_count、created_at、voteup_count、like_count、is_collapsed、state）。

### F.7 构建器必须替用户挡掉的五件事

1. **时间不进 `--where`**（ISO 串退 1，§C.2）。
2. **布尔只发 `= 1` / `= 0`**（`= true` 在解析期就报错，§B.2）。
3. **跨 kind 一个条件**：只允许"每类都有的列"（`author_id`、`created_at`、`body_text`…），且**数值列一律按 kind 拆开**（§E.6）。
4. **字符串一律加引号，数字一律不加**（`cli.py:3325-3336` 会查，但让用户看到这条错误就是失败）。
5. **`in` 的写法是 `列 in [值, 值]`**，方括号不能省（`predicate.py:568-582`）。

---

## I. 只读声明

- **改了 0 个字节的代码，动了 0 条数据。** 本文是本轮唯一写出的文件。
- 本次 `pwsh` **可用**（与前两次调研的 ACL 报错不同），但我**没有跑任何 `mm-*` 命令**：它们有登录门，且默认开库路径会取目录锁。所有对库的读取都走 **`MultiModelStore(..., recover="report")`**——`report` 模式按设计"只报告、一个字节都不写、禁用全部写入口"（`multimodel.py:1374-1377`、`:1390-1393`）。
- 读数来源：真库 `_scratch/bge/mm`（`head=2`，1139 / 84 / 84 / 178 / 271 / 0）。`data/mm_demo` 也读了元数据，**schema 与索引逐列相同**（它只有 4 个用户，不适合看有值率）。
- 库外读数：抽样 300 份 `answer_detail_p0` 的原始录制，查 `reaction` / `excerpt` 键是否出现（300/300 都没有）。
- 引用位置全部给到 `文件:行号`。

**明确"未找到"的六项**（都是否定性结论，供质疑）：

| 找什么 | 结果 |
|---|---|
| `publish_time` 这一列 | **未找到**（只出现在两份设计稿 HTML 的 mock 语法里，不在 schema 与代码里） |
| 任何"抓取时间 / 采集时间 / 入库时间"列 | **未找到**（`aggregate.py:151-154` 列的是一串"如果库里有就该叫这些名字"的候选，恰恰说明没有） |
| `LIKE` / 包含 / 前缀 / 正则 / `IS NULL` | **未找到**（词法字符集 `predicate.py:189-199`；字面量只收 string/number `:586-591`） |
| `user.gender` 的 1/-1/0 各表示什么 | **未找到**（代码里没有任何标签映射；`profile.py:114` 只把这三个数当取值表打出来） |
| `executor.py:53-54` 说的"6 列"索引差集里的第 6 列 | **未找到**（我逐列对拍 `schema.json:80-106` 与 `schema.py:150-161`，差集是 5 列） |
| `comment` 的真实数据表现 | **无法核对**（真库 0 行；它的 9 列只能从 schema 与代码判，不能从数据判） |

---

## 附录：本文引用的关键位置

| 结论 | 位置 |
|---|---|
| 六类实体与列数（15/4/13/11/12/9） | `WHAT-IT-IS.md:54-58`；`loader.py:403-422` |
| 13 个索引 | `data/mm_demo/schema.json:80-106`；`loader.py:426-435`；`WHAT-IT-IS.md:128` |
| 关系侧只有 10 条索引 | `schema.py:150-161` |
| 12 个索引的理由 | `schema.py:144-161` |
| 8 个全空列（文档口径） | `WHAT-IT-IS.md:134-136`；`specs/research/04-analysis.md:78` |
| 8 个全空列（实测口径） | `specs/research/05-explore.md:96`、`:478-487` |
| 谓词语法全集 | `predicate.py:426-633` |
| 区间节点存在但解析器不产生 | `predicate.py:345-373` |
| `in` / `not in` | `predicate.py:562-583` |
| `and`/`or`/`not`/括号 / 嵌套上限 | `predicate.py:482-536`、`:597-633`、`:115` |
| 时间字面量按 UTC | `predicate.py:42-61` |
| WHERE 的列白名单 | `cli.py:2992-3009`、`:2901-2939` |
| 字面量类型两族校验 | `cli.py:3297-3336` |
| 时间窗 → `Between` | `cli.py:3034-3049` |
| `--since/--until` 上海自然日 | `events.py:613-637`、`:654-656` |
| 取数读数 `row_reads` / `index` | `cli.py:3339-3411`、`:3565-3566` |
| 执行器的三档取数 | `executor.py:599-693` |
| 下推只认非负整数区间 | `executor.py:334-359` |
| 空值比较抛错（退 1） | `executor.py:489-517` |
| 规划器按代价选 scan/index | `planner.py:249-290` |
| 单个 kind 一次 execute | `cli.py:3339-3351`（模块注释） |
| 用户投影只覆盖九 / 十一列 | `loader.py:649-654`、`:657-686` |
| 用户行三个来源与补行 | `loader.py:1024-1041` |
| `article.voteup_count` 写死 None | `loader.py:788-790` |
| `article.comment_count` 恒缺 | `loader.py:877` |
| `answer.excerpt` 读但平台不给 | `loader.py:758`（+ 抽样 300/300） |
| `answer.like_count` / `favorite_count` 来自 `reaction.statistics` | `loader.py:752`、`:762-763` |
| `pin.source_pin_id` 无外键 | `schema.py:123` |
| `comments.answer_id` 无外键 | `schema.py:134-141` |
| `found_via` 自引用外键 | `schema.py:127` |
| 导出的时间双写 `_sh` | `exports.py:91-100` |
| 没有采集时间列（作者自述） | `aggregate.py:151-154`、`:1677` |
| 版本时间与入库时间的两种显示口径 | `cli.py:2357-2360`；`multimodel.py:4639-4672` |
| `publish_time` 只活在设计稿 | `design/mockups/03-workspace-v1.html:385`、`04-prototype-v1.html:772` |
| 跨类热度不可比 | `specs/research/05-explore.md:242-244`、`:358` |
| 单值列当筛选用=永远全中/全空 | `specs/research/05-explore.md:388` |
| 换身份的缺口（D-01 待补） | `decisions.md:92-103` |
