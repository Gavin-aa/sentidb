# spec-3：命令语言与权限

- 日期：2026-10-24
- 状态：**spec**
- 上位：`2026-10-24-sentidb-charter.md`（下称 charter）
- 本 spec **拥有**：五个动词、`AS OF` / `IN WINDOW` / `IN workspace` 的语法位置与优先级、幂等的两种口径、分页与全序、错误码、取消语义、配额与审计、权限（外围约定）、`purge` 条款、CLI 六处清单
- 本 spec **不拥有**：`seq` 语义（spec-1）、`verify`（spec-2）、成员表与掩码（spec-4）、raw 删除的实现（spec-6）

---

## 0 定什么

**"用户怎么说话"**：五个动词的语法、语义、错误、幂等、取消、权限边界，以及**一次读的坐标必须自足**（同一句话今天是这个结果、明天还是）。

**不回答**：这些动词背后的存储语义（各自由 spec-1/2/4/6 定义）。

---

## 1 五个动词与两个"删除"

> **2026-10-25 改**：五个动词被**按对象拆成两层**（`DECISIONS` D-24 / D-26，规范本体见**补充篇 §6**）。
> **取景层**改的是"我自己的工作区"；**语料层**改的是主库。**`user` 在语料层零权限。**

| 动词 | 层 | 语义 | 写什么 | 幂等 | 谁 |
|---|---|---|---|---|---|
| `mm-ws-add <kind> <id\|token>` | **取景** | 把这条加进**我的**工作区 | 主库有 ⇒ 只加一条 `member(op='add')`；主库无 ⇒ **转申请**（`request`） | **是**（同一 key 只留一条 `pending`/`approved`） | 所有登录用户（**申请**有配额） |
| `mm-ws-remove <entity>` | **取景** | **解绑** | 只加一条 `member(op='remove')` | 是 | 工作区的 `owner` |
| `mm-corpus-add <kind> <id\|token>` | **语料** | 观测"它现在是什么" | 抓取入库（没有就产出新实体的第一版） | **是**（按 `task_key`） | **仅 admin** |
| `mm-corpus-update <kind> <id\|token>` | **语料** | **再观测一次** | **追加新 `seq`**（不是覆盖） | 否 | **仅 admin**（配额 + 审计 + `observed_by`） |
| `mm-corpus-delete <kind> <id\|token>` | **语料** | 观测到"它不在了" | 带 `seq` 的墓碑 + 级联 K1–K6 | 是 | **仅 admin** + 二次确认 |
| `query …` | 读 | 在 `(as_of, workspace)` 下读 | —— | —— | 所有登录用户 |

**`user` 侧没有"改"**：他把某条取景进来之后，主库若被 admin 改了，他**自动取到新版**——`member` 一行不动（补充篇 §7 末段、判据 P12）。

**`user` 侧唯一会产生"主库之外的效果"的动作是 `mm-ws-add` 撞上主库没有的 key**：那时它**不报错**，而是写一条 `request(state='pending')`（补充篇 §6.2 / §7 流程 B）。

**`add` 的内容来源（2026-10-25 改：`add` 已按层拆开，见 `DECISIONS` D-24）**：

| 形态 | 行为 |
|---|---|
| `mm-ws-add <kind> <id>`（**user 的唯一"增"**） | 主库有 ⇒ 只加成员行；主库无 ⇒ 写一条 `request(pending)`，**不联网、不写语料** |
| `mm-corpus-add <kind> <id>`（**仅 admin**） | **从平台抓取并入库**（一次提交）。admin 也可以直接给自己挂取景 |
| `mm-corpus-add <kind> <id> --from-raw <dir>` | 从**本地 raw** 读该任务的响应并入库；找不到该任务 ⇒ `USAGE` |
| （审批通过后的那一次抓取） | 由 `mm-request --approve` 触发，**以 admin 身份**执行，等同 `mm-corpus-add` |

**为什么 `user` 的路径默认不联网**：本项目的**判据**一律不许依赖网络（cookie 随时会死，charter §9-4）。

**⚠️ 联网是 admin 路径上的功能，不是判据**：`mm-corpus-add` 与审批触发的那次抓取**允许**联网，但**所有用例必须注入 fake 抓取器**（补充篇 §8 的注）。真跑一次是**手工验收**，读数进报告、不进 `pytest`。

### 1.1 `mm-ws-remove` 与 `mm-corpus-delete` 必须在词法上分开

| | 范围 | 谁 | 影响 |
|---|---|---|---|
| `mm-ws-remove` | **工作区（取景）** | 该工作区的 `owner` | 只是"我看不见了" ⇒ **总库一个字节不动** |
| `mm-corpus-delete` | **总库（语料）** | **仅 admin** | 级联 + 墓碑 ⇒ **所有人**都看不见了 |

**为什么必须在命令层就分开**：混成一句 ⇒ 普通用户点"删除"会把所有人的数据删掉。这不是 UI 问题，是**词法**问题。

**`owner` 是本模型新增的载体**（补充篇 §5 / `DECISIONS` D-24）：`workspace` 表原先**没有 owner 列**，于是"仅自己拥有的"根本无从判起。

### 1.2 `mm-corpus-delete` 的三个必答

1. **二次确认**（不可逆）——**非交互形态**：必须给 `--yes`；缺 `--yes` 时读 stdin 要 "yes"；**stdin 不是 TTY 且没给 `--yes` ⇒ 直接 `USAGE`（退出码 3），不许挂住等输入**（否则 CI 里的判据会卡死）；
2. **幂等**（重复删 = 不重复写墓碑，`tombstone` 已幂等）；
3. **审计**：一次提交级记录（谁、何时、对哪个实体、影响多少行），字段见 §7.2。

### 1.3 `delete_many` 的写序（缺陷修复，必须与本 spec 同批）

**事实**：`delete_many` **不 `_begin()`、无 `try/except`**，且**先提交 `vector_dead` 再写行墓碑** ⇒ 中途抛异常 = **向量已死、行还活**（反向半删），今天**没有修复路径**。

**裁定**：① 补 `_begin` + `try/except → _rollback`；② 行墓碑写入随 spec-1 的 H1 一起**挪到提交点之前**（`vector_dead` 本来就在提交点内）；③ 判据：中途抛异常后 `verify()` 不得报半删。

---

## 2 语法

```
FIND <kind> WHERE <谓词>                    -- 读
  [AS OF <int>]                             -- 系统时间（接 seq）
  [IN WINDOW [t1, t2] ON created_at]        -- 应用时间（接 epoch 整数）
  [IN workspace "<name>"]                   -- 取景（接 Scope）
  [TOP <k>]                                 -- 取 k 条（默认 10）
```

> ⚠️ **取条数的关键字是 `TOP`，不是 `LIMIT`**（2026-10-25 改）：实测 `querylang` 的 `_KEYWORDS` 只有 `TOP`，语句 `TOP n` 的默认值就是 10。v1 的 `[LIMIT <k>]` 与下文 §2.2 里"`LIMIT 10` 与'先取 10 再筛窗口'必须给出不同结果"里的 `LIMIT` 都读作 `TOP`——**同一个关键字不许有两种写法**，否则 demo 与判据会各写一种、其中一种直接 argparse 报错。

### 2.0 `WHERE` 的谓词文法（v1 缺整节，此处补齐）

```ebnf
predicate  := or_expr
or_expr    := and_expr ( "OR" and_expr )*
and_expr   := not_expr ( "AND" not_expr )*
not_expr   := [ "NOT" ] atom
atom       := "(" predicate ")"
            | IDENT OP literal
            | IDENT "IN" "(" literal ( "," literal )* ")"
            | IDENT "BETWEEN" literal "AND" literal
OP         := "=" | "!=" | "<" | "<=" | ">" | ">=" | "LIKE"
literal    := INTEGER | STRING          -- STRING 用双引号；单引号不接受（避免与 SQL 混淆）
```

**可用字段**：`src_id`（恒有）+ 该 kind 在 `schema.json.columns` 里声明的列。**别的字段一律 `USAGE`**，不许"返回空"。

**类型规则**（判错而不是强转）——**⚠️ 列的族从哪来：`schema.json.columns` 只有列名、没有类型**（真库实测），所以族的唯一来源是**下面这张常量表**，实现里必须落成一个 `COLUMN_FAMILY: dict[str, str]` 并有测试覆盖"每个已声明列都在表里"：

| 列族 | 允许的算子 | 违反时 |
|---|---|---|
| 文本（title / body_text / excerpt / body_html / url_token / name / headline / **gender** / state …） | `=` / `!=` / `LIKE` | `<` `>` 等 **`USAGE`** |
| 整数（各类 `*_count`、`created_at`、`updated_at`、`depth`、`attempts`、**所有 `*_id`（`user_id`/`question_id`/`answer_id`/`article_id`/`pin_id`/`comment_id`/`source_pin_id`/`owner_id`）**） | `=` `!=` `<` `<=` `>` `>=` `BETWEEN` | `LIKE` **`USAGE`** |
| 布尔标记（`is_collapsed` / `is_deleted` / `is_org` / `is_vip` / `is_paid` / `is_author`） | `=` / `!=`，字面量只收 `0`/`1` | 其余 **`USAGE`** |

**判据**：`schema.json` 里每个已声明列都能在 `COLUMN_FAMILY` 里查到族（缺一个 ⇒ 红）；三条"违反"用例各返 `USAGE`。

**三处执行口径**：

1. **能下推就下推**：单表谓词交给 `translate.to_sql`（关系侧唯一注入点）；
2. **不能下推就内存过滤**，但**必须**在 `EXPLAIN` 里标 `pushed: false` 与 `scanned_rows`；
3. **`LIKE` 只支持前后 `%` 的简单模式**（`%词%` / `词%` / `%词`），中间通配 **`USAGE`**——它无法下推，会退化成全扫。

**判据**：未知字段 / 类型不匹配 / 中间通配，三条各返 `USAGE` 且**不返回结果集**（不许"静默返回空"）。

### 2.1 三个修饰符为什么都进语言，而不只做 CLI flag

**裁定**：`AS OF` / `IN WINDOW` / `IN workspace` **都是语言构造**；`--as-of` / `--since` / `--workspace` 只是糖，desugar 到同一棵 AST。

**为什么**：charter §1.3 的 claim 是"可复现"。一句查询若要可复现，它必须**自足**——"我当时加了哪个 flag"不是查询的一部分。把坐标留在 CLI 里，"同一条查询"这个概念就不存在。

### 2.2 优先级（不写清就会出现两种合法实现）

| 顺序 | 修饰符 | 为什么 |
|---|---|---|
| 1 | **`IN WINDOW`** | 先定"在哪个时间窗里" ⇒ 它决定**分母** |
| 2 | `AS OF` | 再定"看哪一版" |
| 3 | `IN workspace` | 最后取景（掩码） |
| 4 | **`TOP`** / 聚合 | 最后取 k |
| 5 | `ORDER` | 最后排序（唯一序，§4.1） |

**判据**：`TOP 10` 与"先取 10 再筛窗口"必须给出不同结果（能区分 = 判据有效）。

> ⚠️ **2026-10-25**：本表原来写 `LIMIT`。实测 `querylang` 的 `_KEYWORDS` **只有 `TOP`**，`TOP n` 的默认值就是 10 ⇒ 全文的"`LIMIT`"一律读作 `TOP`（§2 的语法块已经改了）。**同一关键字不许两种写法**——照 `LIMIT` 写用例会拿到 argparse 的"unrecognized arguments"（退出码 2），而 2 在 §5.1 里是 `BUSY`。

### 2.3 与 spec-4 的边界

`IN workspace` **只表达"看哪一组实体"**，不表达"谁能看"。掩码的构造与 `corpus_seq` 的强制相等见 spec-4。

**但"谁能看"这件事必须在解析之前判**（2026-10-25 补，补充篇 §4 / P11）：`IN workspace` 指到一个**无权读的区** ⇒ **拒绝**（退出码 3），**不是**返回空集。两条分工写清楚：
- **语法层**只认"这是个区名"；
- **命令层**在解析前查"当前 principal 能不能读它"，不能就拒。

（否则同一句话两处矛盾：本节说"不管权限"，P11 说"必须拒"。）

---

## 3 幂等：两个口径，不许混

**事实**：`load_all_multimodel` 的 docstring 写"幂等"，而 `multimodel_counts` 的注释写"同一个身份写第二遍⇒行号空间翻倍"。

**裁定**：

| 名字 | 语义 | 今天 |
|---|---|---|
| **`state_idempotent`** | 跑两遍，**看到的库**一样（`all_rows` 跳过墓碑 ⇒ 内容相同） | ✅ 成立 |
| **`byte_idempotent`** | 跑两遍，**字节**一样（行段、`vectors.seg`、`vector_dead` 都不变） | ❌ **不成立**：导两遍行段与向量段各翻倍、`vector_dead` 0→82,719 |

**⇒ 命令层的"幂等"一律指 `state_idempotent`；报告里不许拿它当 `byte_idempotent`。**

### 3.1 导入器

**裁定**：导入器必须**自带批次行**：`(batch_key, raw_sha256, kind, src_id, committed_seq, rows)`，`batch_key = sha256(raw 文件名 + 内容 sha)`；重跑先比对批次表，命中即跳过。

**为什么不依赖 spec-6**：`raw_sha256` 的**落库**归 spec-6，但**算 sha 与存批次行**是本 spec 的事——否则"必修项在课程窗口内不可修"。

**判据**：同一 raw 目录导两遍 ⇒ 第二次 `rows == 0`，且 `byte_idempotent` 的两项（行段字节数、`vectors.seg` 字节数）不变。

---

## 4 分页与全序

### 4.1 唯一序

**事实**：库里今天有**三个序**——`as_tuple()`（字典序，**是 B+ 树持久键**）、`_sort_key`（保序编码，索引键第二段）、`EntityKey.__lt__`（自然序，打分并列用）。

**裁定**：

> **唯一序 = `(kind, _sort_key(src_id))`**；
> `as_tuple()` **是索引格式**（改它 = 一次索引迁移，**不改**）；
> **索引内序不外露**——任何要暴露顺序的地方（分页、导出）必须**显式按唯一序排一次**。

**为什么**：`_id_part` 是 `str(src_id)`（为可逆重构而设计，与 `_sort_key` 刻意不同）⇒ 同一列值内部的次序是**字典序**，在 `answer` 的 bigint id 上与数值序分叉（`"10" < "9"`）。不显式排，分页会跳。

**复合键**（`follow` 152,601 条）补一条序：`(kind, 'c', _sort_key(前件), _sort_key(后件))`——`_sort_key` 今天对 tuple **直接抛错**。

### 4.2 两种截断不许混

| 名字 | 含义 | 今天的近亲 |
|---|---|---|
| **`exhausted`** | **库里不够 k 条**（候选总数 < k） | **已实现** |
| **`pool_truncated`** | **候选池被截**（先取 N 条再聚合，N < 候选总数） | 新增 |

**裁定**：复用 `exhausted`，**新增** `pool_truncated`；`k > n` 返回 `min(k,n)` 条并置 `exhausted: true`。**不许**另造一个"`truncated`"——它与 `exhausted` 语义相反。

### 4.3 1:N 的顺序

**裁定**：**先按 key 去重、再读行、再聚合取 k**。

**为什么**：带 chunk 后同一 answer 最多 328 个 chunk（最长 105,064 字）；`_vector_first` 直接按候选行读，同一行会被 `_row_at` 读 328 次。

**`offset`**：只对**行级**接口开放（向量/混合不开放，理由同 `AS OF` 的边界）。

---

## 5 错误码表

**今天**：只有 `DataDirBusy`（`lockfile.py:45`）、满地的 `ValueError`、以及一个来历不明的"退出码 2 / 10003"。

**裁定**：四类，每类给"可重试？"

| 码 | 语义 | 可重试 | 典型来源 |
|---|---|---|---|
| `BUSY` | 有写者持锁 / 事务进行中 | **是** | `DataDirLock`、`_pending` 非空 |
| `CORRUPT` | 字节或结构坏了（**必须附路径**） | 否 | `.del` 残尾、长度前缀不符、CRC 不符 |
| `USAGE` | 参数/语法错 | 否 | 未知 kind、`AS OF` 越界、`TOP` 非法 |
| `UNSUPPORTED_FORMAT` | `COMMIT_FORMAT` 不认识（旧库） | 否（**附重建命令**） | spec-1 §3.4 |

**判据**：每一类至少一条用例；`CORRUPT` 的报错字符串必须含**文件路径**。

### 5.1 退出码（v1 推给 plan，此处定死）

| 码 | 语义 |
|---|---|
| **0** | 成功 |
| **1** | 其它错误（兜底，不打广告） |
| **2** | `BUSY`（**可重试**） |
| **3** | `USAGE` |
| **4** | `CORRUPT` |
| **5** | `UNSUPPORTED_FORMAT`（报错时**必须**打印重建命令） |

**两条口径**：

1. 爬虫的"退出码 2"是**另一个程序**的约定（`crawl_zhihu.py` 停下来 = 2），与 CLI 的 `BUSY=2` 同值不同义 ⇒ 报告与文档引用时必须带程序名；
2. **`10003` 不是退出码**，是知乎的接口错误码（"请求参数异常/缺签名"），**不许**出现在 CLI 的退出码表里。

---

## 6 取消语义

**事实**：一次 API 调用 = 一个事务（`put`/`put_row`/`put_many` 都有 `except BaseException → _rollback`），`delete_many` 今天**没有**。

**裁定**：

| 操作 | 取消 = |
|---|---|
| 一次写（`put`/`put_row`/`delete_many`） | **该调用回滚**，等价于 `_rollback()`；`orphan_tail_bytes() == 0` |
| `put_many` | **整批回滚**（不许部分提交） |
| 长只读（`verify` / 重建 / 嵌码） | 丢弃本次结果、**不写任何东西**；重建类必须"临时目录做完 + 一次 `os.replace` 切换" |

**判据**：Ctrl-C 后重开库，`verify()` 绿且 `recovered_short` 为空。

---

## 7 配额与审计

### 7.1 配额：三件事必须先定

| 问题 | 裁定 |
|---|---|
| 计什么 | **按命令次数 + 按 raw 字节**两本账（前者防刷、后者防带宽）。**两本账都记在"申请"名下**（`DECISIONS` D-25）：`used_cmds` 在**转申请那一刻** +1；`used_bytes` 在抓取完成后**回填**到申请人。admin 直写不记 `user` 的账 |
| 存哪 | **`data/app.db` 的 `quota` 表**（旁路，**不进提交点**——配额不是语料事实，且它每变一次就让 `seq` 前进是荒谬的）：`quota(subject INTEGER, book TEXT, day TEXT, used_cmds INT, used_bytes INT, PRIMARY KEY(subject, book, day))`；**`subject = principal.id`**（2026-10-25 改：原来按 `observed_by` 的**自报字符串**记 ⇒ 换一个自报值就是一套新额度，P10 可被一条参数绕过）；`book ∈ {'cmd','bytes'}`、`day` 是 `Asia/Shanghai` 的 `YYYY-MM-DD` |
| 重置 | **按日自然重置**（跨 `day` 即归零，不需要后台任务）；月预算 = 按 `day` 求和后比对，**不另存一行** |
| **阈值（缺省值，可注入）** | 日：**500 次命令** / **1 GiB raw 字节**；月：**10,000 次命令**。读数以 `quota` 表为准，缺配置就用这三个数 |
| 超限判据的夹具 | 把阈值注入成 `{cmd:1}`，第二条命令必须返 `USAGE` 且消息含**剩余额度 `0`** |
| 超限行为 | **拒绝**（`USAGE` 码 + 剩余额度），**不降级**——降级会让"为什么这条没抓到"变成静默。⚠️ **只有"命令次数"账会拒绝**；**"raw 字节"账只记账、不拒绝**（2026-10-25 改，见补充篇 §9：唯一的拒绝点在转申请那一刻，而那时字节数还不知道 ⇒ 写"1 GiB 就拒绝"是一句永远红不了的条款） |

### 7.2 审计：它证明什么

**事实**：`observed_by` 来自 CLI 参数 ⇒ **自报、可伪造**；loader 没有调用者身份。

**裁定**：

- 审计证明"**操作发生了**"（谁调、何时、对哪个实体、影响多少行）；
- **`who` 与 `observed_by` 是两件事**（2026-10-25 改，`DECISIONS` D-21）：
  - **`who`** 由**命令层从 session 写**（`principal`）⇒ **可信**，它是"这次操作是谁发起的"；
  - **`observed_by`** 是**自报**（CLI 参数 / loader 无身份）⇒ 标 `self_declared`，导出 manifest 里照样带这个限定。
- ⚠️ 存量 210,074 行是 loader 装的 ⇒ 它们**既没有 `audit` 行、也不是"恒为 admin"**。"主库里每一行 `audit.who` 恒为 admin"这句话**不成立**，不许写进报告。

**审计记录（v1 只说"有一次记录"，此处给形状）**：

```
audit(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, who TEXT, cmd TEXT NOT NULL,
      target_kind TEXT, target_src_id TEXT, seq INTEGER, affected_rows INTEGER, note TEXT)
```

- 存 `data/app.db`（旁路，**不进提交点**）；
- `seq` 是这次写完成后的 `head`（可为 `NULL`：读命令不写审计）；
- `who` 就是 `self_declared` 的值本身，**不做校验**——本 spec 不假装它是身份；
- **manifest 侧**：spec-6 的 manifest 必须带 `observed_by_basis: "self_declared"`（该字段由 spec-6 §4.2 定义，本 spec 只要求它存在）。

**判据**：任取一条 `audit` 行，能按 `seq` 找到那次提交点；且 `affected_rows` 与实际变动的行数一致。

**为什么必须写死**：不写，答辩问一句"凭什么信这条审计"就穿。

---

## 8 权限：边界在外围，身份进机制

> **本节于 2026-10-25 收敛为指针**：权限矩阵、角色、审批流程的**规范本体**在
> `docs/superpowers/specs/2026-10-25-sentidb-roles-and-workspace.md`（下称**补充篇**）。
> 同一句话不许两处定义——本节只留 spec-3 拥有的那部分，其余一律引过去。

**裁定（改，见 `DECISIONS` D-21）**：

1. **引擎层仍然不做鉴权**——存储层不关心是谁；
2. **但身份不再是自报参数**：CLI 参数 `--as admin|self` **作废**（它不可约束：任何人打上就是 admin）。角色由**登录**得来（`principal` 表 + session）；
3. 授权检查落在**命令层**，且每一格都要有一条**能红**的判据（补充篇 §8 的 P1–P12）；
4. 真实边界仍是 **OS 目录 ACL** 与 `DataDirLock`（后者由 spec-1 §10.2 接线）。

**⇒ 报告必须写**："**身份**是机制，**授权**是命令层检查，口令是 `sha256` 且**不构成安全性**。"权限矩阵描述的是"**谁能调用哪个命令**"，不是"谁能读哪一行"。

**矩阵**：见**补充篇 §4**（不在此重复）。

**本节自己拥有的两条判据**：

| # | 判据 | 红的样子 |
|---|---|---|
| 1 | 未登录时执行任何写命令 ⇒ `USAGE`（退出码 3），消息里点名 `mm-login` | 不许退化成"用缺省身份静默执行" |
| 2 | 见**补充篇 P1**（本节**只留指针，不重复定义**——同一句话不许两处定义） | 口径与 P1 完全一致：三计数不变 + `commit.json` 的 `lengths` / `head` 逐键不变；**不用** `orphan_tail_bytes()`（它正常路径恒 0） |

---

## 9 `purge` 条款（只写不实现）

**语义**：`purge` 是 `delete` 的对偶词——**物理清除**。

**今天**：`src/` 里 `purge` **0 命中**，`§8` 把实现列进"明确不做"。

**裁定**：本 spec 只写**验收条款**，四点必须齐（细则归 spec-6）：

1. **库文件清单**（`mm_real_v3/mm` **33 个文件，含 19 棵 `.btree`**）；
2. **快照进 artifact 清单**（`snapshot` 硬链接会让快照持有旧字节）；
3. 依赖 spec-6 的 `raw_index`（按引用计数删 raw）；
4. **先导出 `observation` 再删 raw**——否则删失证据永久消失。

**另**：`purge` 会**换 `seq` 命名空间** ⇒ 引用旧 `seq` 的 artifact 一律作废，必须在报告里声明。

---

## 10 CLI 的六处清单

**事实**：加子命令要同步的**不是五处，是六处**：① `add_parser` 注册表 ② `main()` 的"可用：…" ③ docstring 的中文数字 ④ epilog 的两段 ⑤ `without_embedding` 硬集合 ⑥ `test_cli.py` 的硬清单（含一处写死的名字集合）。

**裁定（2026-10-25 改，见 `DECISIONS` D-22）**：**`mm-` 前缀表示"这条命令操作多模型库（`--store`）"，不是"这条命令是新的"**；**不改 subparser 结构**（代码里没有 `mm` 父命令）。

> 依据是实测：19 条子命令里只有 `mm-query` / `mm-hybrid` 用 `--store`，其余 15 条用 `--data-dir`（`migrate` / `relational` 各有自己的参数）。前缀原本就是**库域**标记。

**本轮新增 / 改名 / 不新增的那批**（2026-10-25；本节**只列变动项**，不重复"今天那 19 条"——那张全量表请用注册表现算，别手抄）：

| 命令 | 状态 | 库域 | 语义 |
|---|---|---|---|
| `mm-info` | **新增** | `--store` | 多模型库的库信息。**不是 `info` 的别名**——它换了库域（`info` 只有 `--data-dir`）；旧 `info` 保留不删 |
| `mm-login` / `mm-logout` | 新增 | `--store` + `--app-db` | 登录 / 删 session（补充篇 §2） |
| `mm-account` | 新增 | `--app-db` | `--add` / `--list` / `--remove`（**仅 admin**） |
| `mm-workspace` | 新增 | `--store` + `--app-db` | **7 个模式，清单只写在补充篇 §6.1**（含 `--select` / `--share` / `--unshare`） |
| `mm-ws-add` | 新增 | `--store` | 加进自己的区；**主库无 ⇒ 转申请**；`follow` ⇒ `USAGE`（补充篇 §6.2） |
| `mm-ws-remove` | 新增 | `--store` + `--app-db` | 从自己的区移出 |
| `mm-corpus-add` | 新增 | `--store` | 抓取入库（**仅 admin**） |
| `mm-corpus-update` | 新增 | `--store` | 再观测（**仅 admin**） |
| `mm-corpus-delete` | 新增 | `--store` | 清除语料实体（**仅 admin** + 二次确认） |
| `mm-request` | 新增 | `--store` + `--app-db` | admin `--list`/`--approve`/`--reject`；user `--mine`/`--cancel` |
| `mm-history` | **沿用**（spec-3 原表） | `--store` | `HISTORY OF <key>`（spec-1 §6.2） |
| ~~`mm-add` / `mm-update` / `mm-delete` / `mm-remove`~~ | **改名** | —— | 按对象拆成 `mm-ws-*`（取景）与 `mm-corpus-*`（语料） |
| ~~`mm-search`~~ | **不新增** | —— | 两个缺省并入 `mm-query`（§13） |

**计数**：今天 **19** + 新增 **12** = **31**。
**库域**：`--store` / `--app-db` 的**完整对应表只在补充篇 §6.1**（本节不重复——第一版在这里写过一个"库域"列，7 条写成"——"，与补充篇当场对不上）。

**判据**：新增一条命令后，六处全部同步，且那条"清单一致"的守卫用例绿；改任意一处而漏其余 ⇒ 必须红。

**⚠️ 六处里有两处会当场变红，且**不能手抄**：
1. `cli` 模块 docstring 现在是"**十九**个子命令"，加完 31 条必须改成"**三十一**"；
2. `without_embedding` 期望集（今天 **11** 条）必须**按参数表枚举重算**——已知会落进去的至少含 **`mm-history`**（`DECISIONS` D-13 的原例）、`mm-corpus-delete`（纯写墓碑），以及 `mm-login` / `mm-logout` / `mm-account` / `mm-workspace` / `mm-ws-add` / `mm-ws-remove` / `mm-request`。**凡是落进这个集合的，必须同时出现在 epilog 第一段。**

---

## 11 明确不做

| 不做 | 为什么 |
|---|---|
| `BEGIN/COMMIT/ROLLBACK` 语句 | 事务边界 = 一次 API 调用（charter I2）；没有交互式事务，加它就是给单写者加壳 |
| `ORDER BY` 下推 | 关系侧今天 0 处 `ORDER BY`（两处 docstring 明写不做下推）；排序由命令层显式做 |
| `OFFSET` 的向量/混合分页 | 与 `AS OF` 的边界同源：向量侧的时间旅行今天不做 |
| 引擎层鉴权 | §8 |
| `purge` 的实现 | §9 |

---

## 12 判据五原则（本 spec 专属）

1. **`IN WINDOW` 先于 `TOP`**：两条顺序给出不同结果（§2.2）；
2. **`remove` 不动总库**：前后对比三个计数（行 / 向量 / 边）**一字不变**——这是整套设计的"签名"；
3. **`byte_idempotent`**：同目录导两遍，行段与向量段字节数不变（§3.1）；
4. **`exhausted` / `pool_truncated` 分得开**：造一个候选不足的查询与一个池被截的查询；
5. **六处清单**：改一处漏五处必须红。

## 13 本轮不再留未定项（原三条已定）

| 原开放项 | 裁定 |
|---|---|
| 退出码映射 | **已定**：§5.1（0 成功 / 1 兜底 / 2 `BUSY` / 3 `USAGE` / 4 `CORRUPT` / 5 `UNSUPPORTED_FORMAT`） |
| `quota` 重置周期 | **已定**：按日自然重置（§7.1）；**月预算**按 `day` 求和比对，不另存行 |
| `mm-search` 与 `query` | **已改（`DECISIONS` D-22 / D-26）**：**不新增 `mm-search`**——那两个缺省（`LIMIT 10`、排序按稠密/混合）**并入 `mm-query`**。理由：`mm-` 前缀表示"操作多模型库（`--store`）"，而 `query` 是 **doc 库**（`--data-dir`）的命令 ⇒ 名字与库域矛盾，用户会以为它吃 `--store` |

**仅剩一条真未定**：`quota` 的**月预算上限**数值（运营参数，取决于 cookie 风险与带宽），本轮只定机制、不定数值。
