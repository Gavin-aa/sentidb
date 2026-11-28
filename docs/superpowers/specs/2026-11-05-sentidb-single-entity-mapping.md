# 平台单实体响应 → 行投影（子项目 1.6）

> **一句话**：`mm-corpus-add` / `mm-corpus-update` / 审批的抓取入库，今天把平台响应的**字段名当列名**用
> （`parse_raw` 里 `values = {str(k): v for k, v in payload.items()}`），于是真实 payload 一个都进不去。
> 本 spec 给这条映射**一个 owner**，并把它写成**与装载器同一份实现**——不是第二份能用的实现。

**上位：**
- `docs/superpowers/specs/2026-10-24-sentidb-charter.md`
- `docs/superpowers/specs/2026-09-28-sentidb-relational-schema.md`（七张表的列）
- `DECISIONS.md`：**D-76**（本轮的裁定）+ **D-59 ②**（本 spec 解除的那条限制）

---

## 1. 问题（实测，不是推测）

```
$ mm-corpus-add --store … --app-db … answer 1000002183
answer 没有这些列：allow_segment_interaction, answer_type, author, biz_ext,
  content_need_truncated, created_time, extras, id, is_publisher, is_jump_native,
  podcast_audio_enter, question, relationship, type, updated_time, url
——它的列是：src_id, author_id, question_id, body_text, body_html, excerpt,
  created_at, updated_at, voteup_count, like_count, favorite_count, comment_count, is_collapsed
```

`answer` 的响应是真的（`data/crawl/raw/1000002183__answer_detail_p0.json`，1821 字节，
`type=answer`、`content` 是一段 HTML、`author.id` 是 32 位 hex），`parse_raw` 也没有 bug
——**它按契约办事**（"键就是该 kind 的列名"），而契约缺了一条：**平台响应到列的那一步没人拥有**。

后果是结构性的，不是配置问题：**「提交申请 → 管理员批准 → 内容进区」的成功路径不存在**。
有网、cookie 有效也一样，卡在字段名上。审批路径与 `mm-corpus-add` 共用同一个
`corpus.ingest_raw`，所以它们一起失败。

D-59 ② 把这一格照实登记了：

> 平台原样响应（列表页 `{data, paging}`、嵌套 `author`/`question`、HTML 正文、`created_time`）
> 到行投影的**字段映射没有任何 spec 拥有**（今天只存在于 `scripts/crawl_zhihu.py` 与
> `relational.loader` 的装载路径；`src/` 不许 import `scripts/`）。

本 spec 就是那个 owner。**D-59 ② 由此解除**（解除的表述见 §8.1）。

---

## 2. 目标 / 非目标

**目标**

1. 给 `user` / `question` / `answer` / `article` / `pin` 五个 kind **逐列**给出
   「平台字段 → 列」的映射、取值规则、缺字段规则、忽略清单。
2. 让 `corpus.parse_raw` 产出的行与 `relational.loader` 装出来的行**逐列相等**——
   且这不是靠"照抄一遍"保证，而是**只有一份映射实现**。
3. 让 `mm-corpus-add` / `mm-corpus-update` / `mm-request --approve` 对**真实录制响应**
   能成功入库（M1）。

**非目标（明确不做，见 §8）**

1. 不给分页端点族（`question_answers` / `answer_comments`）造行投影（M3：仍然整体拒绝）。
2. 不给 `comment` 做单实体映射（结构性原因，见 §5.7）。
3. 不改 `FETCH_PATHS` / 端点族 / `task_key` 形状（D-59 ① 的协议一个字不动）。
4. 不做 `--from-raw`（D-59 ⑧ 仍然登记为"没做"）。
5. 不改任何命令的参数表与退出码。

---

## 3. 事实基线（本机实测，2026-11-05）

**真实录制响应的形状**（`data/crawl/raw/`，71812 个文件）：

| 文件族 | 文件数 | 顶层形状 | 说明 |
|---|---:|---|---|
| `profile_p0` | 33425 | 单实体（`type=people`） | 32811 条有效；**614 条是 `{"error": …}`**；457 条多一个 `profile_punishment_reminds` |
| `answer_detail_p0` | 8421 | 单实体（`type=answer`） | 8410 条有效；**11 条 `{"error": …}`**；键集有 13 种变体（`segment_infos` / `link_card_info` / `creation_disclaimer` / `column` / `paid_info` / `catalog`） |
| `answers_p0` | 2530 | 分页（`{data, paging}`） | 51957 条 answer 对象；比 detail 多 `excerpt` / `reaction`；35 个文件是 `{"error": …}` |
| `articles_p0` | 2531 | 分页 | 10791 条 article 对象；**100% 有 `author.id`**；4 种键集 |
| `pins_p0` | 2531 | 分页 | 19755 条 pin 对象；**100% 有 `author.id`**；5 种键集 |
| `answer_comments_p*` | 12252 | 分页 | 36297 条 comment 对象；**7 条没有 `author`** |
| `followees/followers_p{0,1}` | 10122 | 分页 | 用户列表投影 |

**关键读数**（都写进了判据）：

- `author.id` **100% 存在**（answer/article/pin 全部；comment 有 7 条没有）；
- `question` 嵌套对象**只有 8 个字段**（`created` / `id` / `question_type` / `relationship` /
  `title` / `type` / `updated_time` / `url`），8410 条 detail 里 11 条没有它；
- `answer_detail` **没有** `excerpt` / `reaction`（这两个只在**列表版**响应里）——所以同一条回答
  的两份响应**列值不同**，这是既有的、装载器已经处理过的事实（规则 1 的来源）；
- `articles_p0` 里 `comment_count` 可以**不存在**（`article.get("comment_count")` → `None`），
  而 `created` / `updated` 是**秒**级 epoch。

**既有实现的位置（本 spec 不搬它，只把它变成可复用的一份）**：
`src/sentidb/relational/loader.py` 的 `html_to_text` / `pin_to_text` / `pick_body` 与
`_mm_users` / `_mm_questions_and_answers` / `_mm_articles` / `_mm_pins` 里按 kind 构造行的那几段。

---

## 4. 架构裁定：映射的**唯一实现**在装载器，`parse_raw` 调用它

### 4.1 裁定

| 谁 | 负责什么 |
|---|---|
| `relational.loader` | **字段 → 列**的映射本体（每 kind 一个 `project_*` 函数）；平台字段清单与忽略清单（`PLATFORM_FIELDS` / `PLATFORM_IGNORED`）；单实体严格入口 `project_payload(kind, src_id, payload)` |
| `corpus.parse_raw` | 分页闸 → 调 `project_payload`（有映射的 kind）→ 返回 values。**自己不写任何字段映射** |
| 装载器的那几个 `_mm_*` 循环 | 调**同一批** `project_*`，行为一个字不变 |

### 4.2 为什么是"复用装载器的函数"，不是"抽一份公共实现"

三条理由，按分量排：

1. **装载器就是今天的既成事实**。`data/relational.db`（126308 行）与多模型库里的行都是它写出来的；
   `tests/test_oracle.py` / `tests/test_migrate.py` 拿它当真值。**新抽一个模块**等于把真值搬一次家，
   而搬家期间两份实现会并存（这正是本仓反复栽的病）。
2. **搬家的收益是零**：`html_to_text` / `pin_to_text` / `pick_body` 之所以在 `loader.py`，
   是因为它们**只能**从真实数据里量出来（G4/G5/G6）。把它们搬到别处不改变任何行为，
   只改变 `import` 路径。
3. **拒绝的方向必须一致**：装载器在批量装载里是**宽松**的（没有 `id` / 没有 `author` 的行跳过），
   单实体入库必须**严格**（缺必需字段就拒，不许静默写一条错位的行）。
   同一条"必需字段"清单、两种策略 ⇒ 写成**一个函数的参数**（`missing="skip"` / `"raise"`），
   而不是两个函数各写一份清单。

### 4.3 被否掉的备选

| 备选 | 否掉的理由 |
|---|---|
| 在 `corpus.py` 里写一份映射 | 两份实现；M2 只能靠"记得同步"保证，而本仓为此栽过（见 D-73 的判据订正、T-h 的 R4/R9） |
| 新建 sentidb/projection.py，装载器反过来 import 它 | 等于把 §4.2 第 1 条反过来做：真值搬家、中间态两份。收益只是一个更好听的模块名 |
| `parse_raw` 保留"列名直通"、只对"看起来像平台响应"的 payload 做映射 | 形态判定（"看起来像"）没有可判定的定义；而列名直通正是**审批测试全绿、真实数据全失败**的那个世界（夹具形状与真实不符）。**注册的 kind 一律走映射，不猜**；只有**没有映射的 kind**（自定义 schema）保留直通 |

### 4.4 直通只留给"没有映射的 kind"

`parse_raw` 的既有能力（自定义 schema 的库可以拿任意 JSON 对象当行）**保留**，但只对
`PLATFORM_FIELDS` 里**没有登记**的 kind。六个注册 kind 一律走映射：给 `answer` 喂一份
"键是列名"的 payload 会被**明确拒绝**（消息指出"这看起来是行投影，不是平台响应"），
而不是静默地把它当平台响应——后者会让"这条数据缺了什么"永远查不出来（M6）。

---

## 5. 逐 kind 映射表

### 5.1 共同的取值规则（先看这一节，各表只写差异）

1. **时间单位是秒**。平台给 `created_time` / `created` / `updated_time` / `updated` 都是
   **epoch 秒**（例：`1580897790` = 2020-02-05）。装载器**原样存**，不换算、不乘 1000。
2. **"缺"与"0"是两件事**，且**按列定**（下表逐列写明）。装载器的既有写法有四种，必须逐字保留：
   - `X or 0` ⇒ 缺就给 `0`（`answer.created_at` / `answer.updated_at` / `answer.comment_count` /
     `question` 的 `created` 除外见下）；
   - `X` 原样 ⇒ 缺就是 `None`（`answer.voteup_count`、`article.comment_count`）；
   - `1 if X else 0` ⇒ 缺/假值都给 `0`（`is_collapsed` / `is_deleted` / `is_paid` / `is_author`）；
   - `int(bool(X))` ⇒ 同上一档但只用于 `user.is_org` / `user.is_vip`。
3. **布尔列存 `0/1` 整数**，不存 `true/false`（装载器的既有口径；写成 `True/False` 会让
   M2 的逐列相等当场红）。
4. **正文取 HTML 的纯文本**：`body_text = html_to_text(content)`（块级标签转换行、行内直删、
   空白归一）。回答多一条规则：**若手上还有同一 answer 的列表版正文，取更完整的那个**
   （`pick_body(列表版, 详情版)`）。单实体入库手上只有一份响应 ⇒ 列表版缺席 ⇒ 详情版胜出
   （`pick_body(None, …)` 的既有语义，不是特例）。
5. **统计量在 `reaction.statistics` 里**：`like_count ← reaction.statistics.like_count`、
   `favorite_count ← reaction.statistics.favorites`（**注意是 `favorites`，不是 `likes`**）。
   列表版没有 `reaction` ⇒ 两列都是 `None`（装载器同一条：`stats.get(...)` 在空 dict 上给 `None`）。
6. **`author_id` = `author.id`**（32 位 hex 的 **user_id**），**不是** `author.url_token`。
   这是既成事实：`data/relational.db` 的 `answers.author_id` 是 `3616f808…` 这种 hex，
   而同一个 `author` 对象里 `url_token` 是 `1348675749`。装备器与真库都按 hex 存 ⇒
   `users.user_id` 才是它的目标列。**别搞反**（见 §8.2 的冲突登记）。
7. **`question_id` = `question.id`**（数字，`int`）。`question` 缺席 ⇒ `question_id = None`
   （装载器也是这么做的：`int(question["id"]) if question.get("id") else None`）。
8. **`is_*` 的空值**：`is_org` / `is_vip` 的原始字段可以是 `false` 或**缺席**，两种都落 `0`。
9. **`src_id` 由 key 给**，不落进 values；平台字段 `id` 只用来**核对身份**（§5.9）。

### 5.2 `user`（平台 `type = people`）

来源：`members/{id}` 的**单实体资料响应**（录制族 `profile_p0`）。列表投影（`followees` /
`followers` 的 `data[]`）是**另一条来源**，装载器把它与资料页合并成一列；本 spec 只定
**单实体**这一半（`mm-corpus-add user` 走的就是它）。

| 列 | 平台字段 | 取值 |
|---|---|---|
| `src_id` | `id` | 32 位 hex；**必须与 key 相同**（§5.9） |
| `url_token` | `url_token` | 原样 |
| `name` | `name` | 原样 |
| `headline` | `headline` | 原样（`""` 是合法值） |
| `gender` | `gender` | 原样（`0` / `1` / `-1` 都实测存在） |
| `is_org` | `is_org` | `int(bool(…))` |
| `is_vip` | `vip_info.is_vip` | `int(bool(…))`；`vip_info` 缺席 ⇒ `0` |
| `follower_count` | `follower_count` | 原样；**资料响应里通常没有这个字段**（爬虫的 profile 请求不带 `include`）⇒ `None` |
| `answer_count` | —— | **恒 `None`**（装载器的资料页分支不在 SET 里：它保留列表投影的原值；单实体没有列表投影可保留） |
| `articles_count` | —— | 恒 `None`（同上） |
| `voteup_count` | —— | 恒 `None`（资料响应没有它；列表投影也不带） |
| `thanked_count` | —— | 恒 `None`（同上） |
| `detail_state` | —— | 恒 `"full"`（这一份就是完整资料） |
| `depth` | —— | 恒 `0`（`DEPTH_FULL`：详情页 0 < 列表投影 1 < 正文捎带 2） |
| `found_via` | —— | 恒 `None`（"谁把这个人带进来的"不是资料的一部分） |

**缺就拒**：`id`（没有身份就无法核对）。
**缺就给默认**：其余全部（资料响应本来就不带计数）。

> ⚠️ **已知代价（登记）**：单实体资料响应没有计数 ⇒ `mm-corpus-add user` 写出的行
> `follower_count/answer_count/…` 是 `NULL`。这是 M2（与装载器逐列相等）的**直接后果**：
> 装载器对"只有资料页、没有列表页"的那种 raw 目录也给出同样的 `NULL`。
> 要计数就别用单实体入库，用装载器装那一族。

### 5.3 `question`（平台 `type = question`）

来源：**嵌套对象**——回答响应里的 `question`（8410/8421 条有效 detail 都带它）。
`questions/{id}` 这个端点**实测 403**（爬虫 `ROOT_SPEC` 的注释），所以 `question` 在本轮
**没有自己的单实体端点**：`mm-corpus-add question` 仍然被分页闸拒绝（M3）。本条映射照样是
契约的一部分，因为：

1. 装载器从嵌套对象造 `question` 行（它是唯一真值来源），本 spec 必须把它写下来；
2. `parse_raw("question", id, payload)` 对一份**单实体 question 对象**是有定义的
   ——判据 M2 用它把 `question` 行与装载器对拍（§7）。

| 列 | 平台字段 | 取值 |
|---|---|---|
| `src_id` | `id` | 数字；必须与 key 相同 |
| `title` | `title` | `title or ""`（缺/空 ⇒ `""`） |
| `created_at` | `created` | 原样（**注意字段名是 `created`，不是 `created_time`**）；缺 ⇒ `None` |
| `updated_at` | `updated_time` | 原样；缺 ⇒ `None` |

**缺就拒**：`id`。

> ⚠️ **这条映射不改变"命令可用性"**：**`mm-corpus-add question` / `mm-corpus-update question`
> 今天仍然不可用**（`question` 走 `question_answers`，响应是分页对象 ⇒ M3 的分页闸在映射
> 之前就拒）。本条映射被 M2 用来对拍"问题行与装载器逐列相等"，也供**将来**出现单实体
> 问题端点时直接可用——但**不要**据此以为"补了映射就能 `mm-corpus-add question`"。

### 5.4 `answer`（平台 `type = answer`）

来源：`answers/{id}` 的**单实体响应**（录制族 `answer_detail_p0`）。
列表版（`members/{token}/answers` 的 `data[]`）形状不同：多 `excerpt` / `reaction`，
少 `podcast_audio_enter` / `relationship` 之类——**同一份映射要同时吃两种**（装载器就是这么用的）。

| 列 | 平台字段 | 取值 |
|---|---|---|
| `src_id` | `id` | 数字；必须与 key 相同 |
| `author_id` | `author.id` | 32 位 hex；**缺 ⇒ 拒**（`author_id NOT NULL` + 外键，装载器对同样的行走"跳过"） |
| `question_id` | `question.id` | `int`；`question` 缺席 ⇒ `None` |
| `body_text` | `content` 经 `html_to_text` | 有列表版正文时取更完整的那个（`pick_body`）；`content` 缺席 ⇒ `""` |
| `body_html` | `content` | 原样（HTML）；缺席 ⇒ `None` |
| `excerpt` | `excerpt` | 原样；**detail 响应没有它** ⇒ `None` |
| `created_at` | `created_time` | `… or 0` |
| `updated_at` | `updated_time` | `… or 0` |
| `voteup_count` | `voteup_count` | 原样（缺 ⇒ `None`；**不能**退到 `reaction.statistics.like_count`——那是"点赞"不是"赞同"，爬虫的注释也写了这件事） |
| `like_count` | `reaction.statistics.like_count` | 缺 ⇒ `None` |
| `favorite_count` | `reaction.statistics.favorites` | 缺 ⇒ `None` |
| `comment_count` | `comment_count` | `… or 0` |
| `is_collapsed` | `is_collapsed` | `1 if … else 0` |

**缺就拒**：`id`、`author.id`。
**缺就给默认**：`question`（`question_id=None`）、`content`（`body_text=""` / `body_html=None`，
它因此没有向量文本 ⇒ 按裁定①不欠向量）、`excerpt`（`None`）。

### 5.5 `article`（平台 `type = article`）

来源：`articles/{id}` 的单实体响应。**没有单实体录制**（爬虫只抓 `members/{token}/articles` 的列表页），
所以形状证据只有列表项（10791 条，100% 带 `author.id`）——映射按列表项写，单实体响应的差异
**登记为未验证**（§8.3）。

| 列 | 平台字段 | 取值 |
|---|---|---|
| `src_id` | `id` | 数字；必须与 key 相同 |
| `author_id` | `author.id` | hex；批量装载时**可以**退到"文件名里的 owner"（`author` 缺席时），单实体入库**没有 owner** ⇒ 缺就拒 |
| `title` | `title` | 原样（缺 ⇒ `None`） |
| `excerpt` | `excerpt` | 原样（**文章没有正文**：设计文档 §1。它是 `MM_VECTOR_TEXT["article"]`） |
| `created_at` | `created` | `… or 0`（字段名是 `created`） |
| `updated_at` | `updated` | `… or 0`（字段名是 `updated`） |
| `voteup_count` | —— | 恒 `None`（装载器硬编码 `None`：文章列表响应没有这个字段） |
| `like_count` | `reaction.statistics.like_count` | 缺 ⇒ `None` |
| `favorite_count` | `reaction.statistics.favorites` | 缺 ⇒ `None` |
| `comment_count` | `comment_count` | **原样**（缺 ⇒ `None`；不像 answer 那样 `or 0`——装载器就是这样） |
| `is_paid` | `paid_info` | `1 if paid_info else 0`（只看**有没有**这个对象，不看里面） |

**缺就拒**：`id`、`author.id`（单实体）。

### 5.6 `pin`（平台 `type = pin`）

来源：`pins/{id}` 的单实体响应。**同样没有单实体录制**（只有 `members/{token}/pins` 的列表项，
19755 条，100% 带 `author.id`）——见 §8.3。

| 列 | 平台字段 | 取值 |
|---|---|---|
| `src_id` | `id` | 数字；必须与 key 相同 |
| `author_id` | `author.id` | hex；批量装载可退到 owner，单实体缺就拒 |
| `body_text` | `content` 经 `pin_to_text` | `content` 是**结构化块数组**（不是字符串）；取每块的 `own_text`（没有才取 `content`），用 `\n` 连接（`pin_to_text` 的既有实现）；不是数组 ⇒ `""` |
| `created_at` | `created` | `… or 0` |
| `updated_at` | `updated` | `… or 0` |
| `like_count` | `like_count` | 原样（缺 ⇒ `None`） |
| `comment_count` | `comment_count` | 原样 |
| `reaction_count` | `reaction_count` | 原样 |
| `repin_count` | `repin_count` | 原样 |
| `source_pin_id` | `source_pin_id` | `… or None`（`0` / `""` / `null` 一律 `None`） |
| `state` | `state` | 原样 |
| `is_deleted` | `is_deleted` | `1 if … else 0` |

**缺就拒**：`id`、`author.id`（单实体）。

### 5.7 `comment`：**没有单实体映射**（结构性原因，不是没做）

两条**都不成立**，所以不给它造映射：

1. **回答 id 不在响应里**。`comment_v5/answers/{aid}/root_comment` 的每条评论里**没有**"我在哪条
   回答下"这个字段（`reply_root_comment_id` 是父评论，不是回答 id）。装载器从**文件名**
   （`<answer_id>__answer_comments_p<页>.json`）取它。单实体入库没有文件名可依
   ⇒ `answer_id` 无来源。
2. **端点族是分页的**。它一次返回一页（实测 36297 条评论分在 12252 个文件里），
   分页闸在映射之前就拒了（M3）。

⇒ `mm-corpus-add comment` **仍然必然失败**，失败原因是"分页对象"（M3 保住的既有判据）。
`comments` 表的行今天**只能**由装载器从分页响应里造。这条与 D-59 ② 的解除不冲突：
解除的是"**单实体**响应到列的映射没有 owner"，评论那一格的问题是**根本没有单实体响应**。

### 5.8 忽略清单（M6 的"既定忽略清单"，逐条列出）

**规则**：一份平台响应里，每个顶层字段必须是三者之一：
① 映射**读取**的字段（`PLATFORM_FIELDS[kind]`）；② 本节的忽略清单（`PLATFORM_IGNORED[kind]`）；
③ 一个都没有 ⇒ **报错**（消息逐条列出没登记的字段，并说清下一步）。
**默认值不算**：忽略清单里的字段**一个字节都不会进库**，这是**明说的**，不是"忘了"。

**计数来源**：`PlatformFields[kind]`（读取）与下面的忽略清单**一起**必须恰好覆盖
真实录制里出现过的**每一个**顶层字段——覆盖不了的由**未知字段闸**当场报错。下表的分母
是实测的字段并集（`user` 27、`question` 8、`answer` 35、`article` 22、`pin` 29）。

**`user`（资料响应）读取 9 个**：`id`、`url_token`、`name`、`headline`、`gender`、`is_org`、
`vip_info`、`follower_count`、`type`。
（`follower_count` 在 32811 条资料响应里**一次都没出现**——爬虫的 profile 请求不带 `include`；
它仍然是"读取"字段：**若出现就照收**，装载器的资料页分支就是这么读的。）

**`user` 忽略 19 个**（按用途分组）：

- 展示/资料装饰：`use_default_avatar`、`avatar_url`、`avatar_url_template`、`headline_render`、
  `ip_info`、`project_count`、`available_medals_count`
- 账号标记：`user_type`、`is_advertiser`、`is_realname`、`org_verify_status`、
  `has_applying_column`、`is_new_rename`、`has_agent_content`
- 与 `vip_info` 并列的会员信息：`kvip_info`
- 平台协议位：`url`、`extra`
- 风控/提示：`ai_assistant_info`、`profile_punishment_reminds`
  （后者只在 457 条上出现——**正是"未知字段闸"第一个会撞到的真实变体**）

**`question`（嵌套对象）读取 5 个**：`id`、`title`、`created`、`updated_time`、`type`。
**忽略 3 个**：`question_type`、`relationship`、`url`。

**`answer` 读取 12 个**：`id`、`author`、`question`、`content`、`excerpt`、`created_time`、
`updated_time`、`voteup_count`、`comment_count`、`is_collapsed`、`reaction`、`type`。
**忽略 23 个**（按用途分组）：

- 展示/交互协议位：`answer_type`、`biz_ext`、`content_need_truncated`、`extras`、
  `force_login_when_click_read_more`、`is_copyable`、`is_jump_native`、`relationship`、`url`、
  `thumbnail`、`is_navigator`、`navigator_vote`、`vote_next_step`、`same_video_answers`
- 内容形态（分段/卡片/播客/专栏）：`allow_segment_interaction`、`segment_infos`、
  `link_card_info`、`podcast_audio_enter`、`column`
- 付费/声明元信息：`paid_info`、`creation_disclaimer`、`catalog`
- 推荐位：`endorsements`

（`segment_infos` / `link_card_info` / `column` / `catalog` 只出现在**详情版**；
`endorsements` / `creation_disclaimer` 只出现在**列表版**——两组都在清单里，否则其中一种形状必然过不了闸。）

**`article` 读取 10 个**：`id`、`author`、`title`、`excerpt`、`created`、`updated`、`reaction`、
`comment_count`、`paid_info`、`type`。
**忽略 13 个**：`article_type`、`comment_permission`、`content_need_truncated`、
`copyright_permission`、`creation_disclaimer`、`endorsements`、`excerpt_title`、
`force_login_when_click_read_more`、`image_url`、`is_navigator`、`navigator_vote`、`url`、
`vote_next_step`。
（`comment_count` 在 10791 条 article 对象里**一次都没出现** ⇒ `article.comment_count` 恒 `None`；
它是"读取"字段，"缺"按 §5.1 第 2 条原样落 `None`。）

**`pin` 读取 13 个**：`id`、`author`、`content`、`created`、`updated`、`like_count`、
`comment_count`、`reaction_count`、`repin_count`、`source_pin_id`、`state`、`is_deleted`、`type`。
**忽略 16 个**：`admin_closed_comment`、`annotation_detail`、`comment_permission`、`comments`、
`excerpt_title`、`is_admin_close_repin`、`location`、`meet_reaction_guide_conditions`、
`origin_pin`、`repin`、`tag_specials`、`tags`、`upvoted_followees`、`url`、`view_permission`、
`virtuals`。

> ⚠️ **口径**：`id`（身份闸）与 `type`（类型闸）是**读取**字段，**不**在忽略清单里。
> 「读取 + 忽略」的并集必须**恰好**覆盖真实录制出现过的顶层字段并集——多一个不多、
> 少一个就报错。机器可读的那一份是 `loader.PLATFORM_FIELDS` / `loader.PLATFORM_IGNORED`，
> 本节的字段名与它**逐字相同**由一条用例钉着
> （tests/test_row_projection.py 里的 test_the_spec_lists_exactly_the_fields_the_code_reads_and_ignores）。

### 5.9 三道闸（顺序钉死）

1. **错误对象闸**（最先）：payload 里有 `error` 且没有 `id` ⇒ 拒绝，消息里带平台的
   `error.code` / `error.name` / `error.message`。真实录制里有 614 + 11 + 35 个这样的响应
   （"该账号已注销" / "该内容已被作者删除"），它们**不是**"格式错误"，说成格式错误会把人
   引到错的地方。
2. **身份闸**：payload 必须有 `id`，且 `EntityKey(kind, payload["id"]) == EntityKey(kind, src_id)`
   ——**用 `EntityKey` 归一后比**，不另写一套比较规则（`answer` 的 `"1000002183"` 与 key 的
   `1000002183` 是同一个身份；`user` 的 hex 大小写**原样**，与 `identity` 的既有裁定一致）。
   不一致 ⇒ 拒绝（"一条实体只能有一个身份"）。**缺 `id` 而键全是列名**时，这句错话里另给一句
   "这看起来是一份行投影"（本轮以前唯一被接受过的形状）——否则读到"缺 id"的人第一反应是
   "我明明有 `src_id`"。
3. **类型闸**：payload 有 `type` 且与这个 kind 的期望值不同 ⇒ 拒绝
   （`user` ↔ `people`、`question` ↔ `question`、`answer` ↔ `answer`、`article` ↔ `article`、
   `pin` ↔ `pin`）。`type` **缺席不拒**（缺席不是矛盾）。这条挡的是"端点返回了另一种实体而
   我们照写"——那会写出一行字段全错位的实体。

然后才是**未知字段闸**（§5.8）与映射本身。

---

## 6. 与装载器的关系（一句话版）

- 映射函数**只有一份**（§4.1）；
- 装载器的批量路径与 `parse_raw` 对同一个实体给出**逐列相等**的行（M2）；
- 装载器保留它今天的**宽松**策略（缺 `id` / 缺 `author` 的行跳过），`parse_raw` 用**严格**策略
  （缺必需字段拒绝）。两者共用**同一个**必需字段清单，策略是 `project_*` 的显式参数
  （`missing="skip"` / `"raise"`），不是两份清单。

---

## 7. 判据（每条都说得出"改错哪一行会红"）

| 判据 | 内容 | 红了长什么样 |
|---|---|---|
| **M1** | 用 `data/crawl/raw/` 的**真实录制字节**当夹具（committed 副本见 §7.1）：`mm-corpus-add user <hex>` 与 `mm-corpus-add answer <id>` 各 **rc=0**，且 `store.get_row(...)` 能读出那一行、关键列与平台字段对得上 | 映射拿列名当平台字段 ⇒ 未知字段闸拒（rc=1）；`author_id` 取错 ⇒ 行里的 `author_id` 不是 hex；`body_text` 没走 `html_to_text` ⇒ 行里带 `<p>` 标签 |
| **M2** | 同一个真实实体，两条路逐列相等：`mm-corpus-add` 入库的行 vs `loader.load_all_multimodel(只含那一条录制的 raw 目录)` 的行。**逐列**比（`get_row` 的 dict 相等）。**已验证**：`answer` / `user`（有单实体录制）；**UNVERIFIED**：`article` / `pin`（只有列表项录制 ⇒ 判据只说"列表项形状下两侧相等"，**不**声称单实体端点已验证，见 §8.3）；`question` 只在函数层比（端点 403，命令不可用） | 任何一处映射漂了（时间单位、`or 0`、`1 if`、`favorites` vs `likes`、`pick_body`）⇒ 该列不等 |
| **M3** | `{"data": [...], "paging": …}` **仍然拒绝**；`question`/`comment` 的 `mm-corpus-add` 仍然失败；`data` 数组但**没有** `paging` 时按行投影处理（自定义 kind） | 谁把分页族改成返回行投影 ⇒ `code != 0` 与"零字节"两条红 |
| **M4** | 缺关键列：`answer` 缺 `author` ⇒ **拒绝**（消息点名字段）；缺 `question` / `content` ⇒ **按 §5.4 给默认**（`question_id=None`、`body_text=""`），不静默写错位的行 | 把"缺 `author`"写成"写一行 `author_id=None`" ⇒ 红；把"缺 `content`"写成报错 ⇒ 红（与装载器不一致） |
| **M5** | `body_text` 与 `pick_body` 同源、`author_id` 与装载器同源（**hex `author.id`**）、统计量从 `reaction.statistics` 同源 | 取 `author.url_token` ⇒ `author_id` 那一列红；正文取 `body_html` 原样 ⇒ `body_text` 红 |
| **M6** | 未登记的平台字段 ⇒ **报错**（列出字段名）；忽略清单里的 ⇒ 静默不携带但**清单本身逐条可查**（spec §5.8 == `loader.PLATFORM_IGNORED`） | 删掉未知字段闸 ⇒ 一条"键是平台字段、列全错位"的行被写进库；spec 与代码的忽略清单漂了 ⇒ 那条对拍用例红 |

### 7.1 夹具（真实字节，不用合成 payload）

`data/` 在 `.gitignore` 里 ⇒ 干净 `git archive` 副本里没有录制文件。所以把**四条真实录制**
逐字节复制进仓库（`tests/fixtures/zhihu/`，总量约 6.8 KB），并：

1. **provenance 用例**：committed 副本与 `data/crawl/raw/` 里的同名文件**逐字节相同**
   （录制文件不在时 skip，理由写清）；
2. **全量扫查用例**：`data/crawl/raw/` 在时，把 33425 个 `profile_p0` + 8421 个
   `answer_detail_p0` + `answers_p0` / `articles_p0` / `pins_p0` 的每一个**实体对象**都过一遍
   严格闸：有效的必须**全部投影成功**，`{"error": …}` 的必须被错误对象闸拒（且拒得像那句话）；
   顺带核对"声明的读取字段是诚实的"（只用声明字段构一个 payload，投影结果必须与全 payload 相同）。

| 夹具 | 源录制 | 字节 |
|---|---|---:|
| `tests/fixtures/zhihu/user_000694b0d4a28fb13c524b5e1ce3d1a0.json` | `data/crawl/raw/000694b0d4a28fb13c524b5e1ce3d1a0__profile_p0.json` | 914 |
| `tests/fixtures/zhihu/answer_1000002183.json` | `data/crawl/raw/1000002183__answer_detail_p0.json` | 1821 |
| `tests/fixtures/zhihu/article_2082414616102098911.json` | `data/crawl/raw/d860be5f2341068337e4fd21cd74aae3__articles_p0.json` 的 `data[0]` | 1210 |
| `tests/fixtures/zhihu/pin_1377028186048524288.json` | `data/crawl/raw/855c2e5da452cdf7f79b5dc5e97150ee__pins_p0.json` 的 `data[0]` | 1243 |
| `tests/fixtures/zhihu/answers_page_e797111a.json` | `data/crawl/raw/e797111a63f412f877312a1be449c0da__answers_p0.json`（列表版形状，带 `reaction`/`excerpt`） | 2220 |
| `tests/fixtures/zhihu/error_1956868547574734960.json` | `data/crawl/raw/1956868547574734960__answer_detail_p0.json`（`{"error": …}`） | 108 |

> article / pin 的两个 `.json` 是**从真实分页响应里摘出来的实体对象**（不是手写的），
> 摘取方式写进 provenance 用例（"从哪个文件、哪一项"），保证它们可复跑。
> 这也让"同一个实体"在 M2 两侧是**同一份字节**：装载器吃那份分页响应，`mm-corpus-add` 吃这份实体对象。

---

## 8. 冲突、已知边界、登记

### 8.1 D-59 ② 的解除（登记）

**解除的表述**（写进 D-76）：平台单实体响应 → 行投影的映射**由本 spec 拥有**，实现落在
`relational.loader`（`project_*` + `PLATFORM_FIELDS` / `PLATFORM_IGNORED` + `project_payload`）。
D-59 ② 说的"没有任何 spec 拥有它"**从此不成立**；D-59 ② 里**仍然成立**的部分是
"**分页**端点族不能入库"（M3 保住）与"`--from-raw` 没做"（§2 非目标 4）。

### 8.2 与交接书的一处**事实冲突**（只记录，不按交接书改）

交接书的 M5 写着："注意 `author_id` 存的是 `url_token`，不是 hex `id` —— 这是既有事实"。
**实测相反**：

```
$ python -c "…SELECT answer_id, author_id FROM answers LIMIT 1"
(1000002183, '3616f8081722e3a9d6278392df1789a6')     # = 该 answer 的 author.id（hex）
```

`data/relational.db`（126308 行）与 `loader` 的 `project` 路径都按 **hex `author.id`** 存；
`users.user_id` 是 hex，`url_token` 是另一列（`1348675749`）。所以：

- **按 §4.2 第 1 条（装载器是既成事实）与 M2（逐列相等）**，`author_id ← author.id`（hex）；
- 交接书那句**不成立**，本 spec 不按它改实现（改了 M2 与真库都会红）；
- 若将来真要改成 `url_token`，那是一次**改契约**（改 `relational` 的列语义 + 迁移 12 万行），
  不属于本轮。

### 8.3 未验证的单实体形状（登记）

`article` / `pin` 的**单实体**响应（`articles/{id}` / `pins/{id}`）**没有录制**：爬虫只抓
`members/{token}/articles` 与 `.../pins` 的列表页。映射按**列表项**写（100% 带 `author.id`），
判据 M2 的两侧也吃列表项。**如果单实体响应换了形状**（例如 article 详情带 `content`），
映射不会因此写错列（`content` 不在 article 的读取字段里 ⇒ 未知字段闸会**拒**而不是静默丢弃
——那时要补的是"article 是否该有正文"这个设计问题，不是让它静默过）。
这条登记是为了不假装"已验证"。

### 8.4 单实体入库**不带**关联实体（登记）

`mm-corpus-add answer` 只写**回答那一行**：它不会顺手写嵌套的 `question` 行，也不写 `author`
的用户行。理由与 `mm-corpus-delete` 不发明级联同构（spec-2 §4.2）：一条命令的语义是
"把这一条实体观测入库"，不是"把这一片图补齐"。后果：
`answer.question_id` 指向的 `question` 可能不在库里（`questions` 的列在当前库里**没有**外键，
见 `relational/schema.py`；`verify()` 也不会因此报缺口）。要问题行，用装载器。

### 8.5 既有用例的改写（记录，不是"顺手改了"）

三处必须改，原因都是**夹具形状**（不是语义变了）：

1. `tests/test_corpus_cli.py` 的 `_answer_body` / `_fake_raw` 与 `tests/test_request.py` 的
   `_fake_raw`：它们造的是**列形状**的 payload（`author_id=`、`body_text=`），而 §4.4 之后
   注册 kind 一律走平台映射 ⇒ 换成**平台形状**的构造函数（字段集来自 §7.1 的真实录制，
   只覆写取值）。**原意全部保住**：那些用例断言的是提交点 / 成员行 / 配额 / 审计，不是字段名。
2. `test_parse_raw_refuses_a_page_only_when_paging_is_present_and_names_the_kind` 的 ①②：
   用 `answer` 演示"没有 `paging` 的 `data` 数组按行投影处理"。这个语义只对**没有映射的
   kind** 成立（自定义 schema）⇒ 改用未注册的 kind，**判据本身一条没放松**。
3. `test_parse_raw_refuses_a_src_id_that_disagrees_with_the_key`：平台形状的身份字段是 `id`
   （不是 `src_id`）⇒ 夹具换成 `id`，断言的"不一致就拒 / 一致才放"原意不变。
4. 分页闸的**错误文案**：原文说"字段映射没有 spec 拥有（D-59 ②）"⇒ 现在改为"单实体映射
   有 owner（D-76），但分页响应不是单实体"。用例里对 `D-59` 的字面断言同步改成 `D-76`。

---

## 9. 变异纪律

新增 scripts/mutation_line6_projection.py：**真变异 ≥ 8 条 + 1 条反向 canary**，
全部锚在 `src/sentidb/relational/loader.py` / `src/sentidb/corpus.py` 的新代码上
（`--check` 只核锚点、不动字节、不调 git；跑变异时有干净树闸门）。
每条必须**语义杀**（失败消息是被断言的业务句子），不许靠崩杀。
具体锚点见 plan 的 T-4。

---

## 10. 完成标准

1. M1–M6 每条都有**实测读数**（不是"绿了"）；
2. 映射只有一份实现：`git grep` 在 `src/` 里找不到第二处 `author_id ← author` 的映射；
3. 五个 kind 的映射表与本 spec §5 逐列一致（`PLATFORM_FIELDS` 的键集 == §5 的读取字段集）；
4. `data/crawl/raw/` 在时，全量扫查所有录制通过（有效 payload 全部投影成功、错误对象全部被拒）；
5. 新变异脚本完整跑一次、每条记语义杀/崩杀；
   ⚠️ **未验证的东西不许写成已验证**：`article` / `pin` 的单实体形状（§8.3）与
   "真实 cookie 下平台今天的响应形状"（§4 末尾）都只能是 UNVERIFIED；
6. 全量 pytest 与干净 `git archive` 副本各一次，四个数（collected / passed / skipped / deselected）都写；
7. `D-76` 主表 + 分级表各登记一次；`MUTATION_SCRIPT_COUNT` 48 → 49。
