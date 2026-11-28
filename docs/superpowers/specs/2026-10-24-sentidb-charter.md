# SentiDB 方案定格（charter）：课程交付 + 研究底座

- 日期：2026-10-24（v4，**定稿**）
- 状态：**定稿** —— 六篇 spec 的共同前提；55 条落地核对已通过（未落 3 处已补，16 处文本级不一致已改）
- 变更规则：本文件**不再改写**；新增裁定一律追加 `DECISIONS.md`（编号 + 一行结论 + 落哪篇 spec + `supersedes`）
- 上位：`2026-10-20-sentidb-roadmap.md`、`2026-10-20-sentidb-roadmap-review.md`、
  `2026-10-20-sentidb-commands-and-cohort.md`、`docs/本地任务队列.md`
- 下位：spec-1 … spec-6（见 §5）
- 口径：**实测**带日期与出处；**判断**标"判断"；没验过的明说没验。

---

## 0. 这份文档是什么，不是什么

**是**：六篇 spec 的共同前提；四类陈述的登记表（**不变式 / 决定 / 缺陷 / 待定**）；给审查者的靶子（§12）。

**不是**：spec（不写 Task、Step、测试代码、提交命令）；也不是路线图。

**六条纪律**：

1. **四类陈述不许混写**：不变式（反过来只能整体换架构）、决定（可逆/半可逆）、**缺陷**（现在就错）、待定。
2. **每条决定必须写出「能翻案它的度量」**。写不出来 = 口味。
3. **每个数字带日期与方法**；旧读数不删，标"作废"。
4. **不许就地改写已签字裁定**：追加一行到附录 B，写 `supersedes`。
5. **判"某个事实不可得"之前，必须先枚举全部数据源**（本仓有四处，见 §2.0）。
6. **事实必须逐条可核，判断可以抽样**：审查时这两类分开派。

---

## 1. 为什么做这件事

### 1.1 作者语境（原样记下，它是设计约束）

> 网络认知工程领域本科生，正在上**数据库系统**课程，需要一份大作业。
> 不愿停在"货物管理系统"那种题目；灵感来自本领域**经常要爬取、分析某个社交平台的数据**。
> 现在的仓库是这条路走到一半的产物。
> 目标：**先把大作业做完，日后继续开发与研究**。
> 不怕"做太多"，愿意尽力推进；**语义级检索优先级要高**。
> 自认这个系统最难的**不是功能，是权衡**。

**⇒ 两条约束（判断）**：① 必须同时讨好课程评分者（深度、自洽）与未来的研究者（可用、可复现）；② 不能靠功能数取胜，只能靠**一条立得住的论证 + 一套经得起问的口径**。

### 1.2 明确不做什么

| 不做 | 为什么 |
|---|---|
| CRUD 业务系统 | 正确性是布尔的，没有可辩论也没有可发表的余量 |
| 通用多模型数据库 | 比广度必输（常数差 20–100×、1,000–3,000×） |
| 分析引擎 | 常数因子决定分析外移（Parquet + DuckDB）。**架构结论**，不是妥协 |
| 情感分析 | 本层提供"让情感分析可复现"的地基。`Senti` 与 `semantic` 两个名字都超配（§2.3-E6） |

### 1.3 一句话主张（thesis）——**只留两根柱子**

> **研究数据的"观测时态"与"跨模型一致"，应当是存储层的一等公民；现有工具要把它们做对，代价高一个量级。**

**三根柱子里撤掉一根半**（原话保留作背景）：
- **溯源**：只对**新抓取**成立。存量 `found_via` 可回填 ≥65%（R15），但"每一行都能回到原始响应"今天不成立（§7 第 11 类）。
- **跨模型一致**：只做到"**按 kind 的投影集**逐键一致（user = 行 + 图；五类内容实体 = 行 + 向量；**没有任何 kind 三种投影齐**）+ 派生结构不许进提交点"，**不**包括"多 embedding 同库"（I4 明确不做）。

演示形态：**冗余计数的经典代价是更新异常 → 教科书说别存冗余 → 本项目的做法是"存，但不 UPDATE——追加观测" → 于是"这个值什么时候变的"从考古变成查询。**

### 1.4 论证的边界（先把自己的命题钉死）

| 类 | 条数 | 本系统修得了吗 |
|---|---|---|
| **A. 真 3NF 违反** | 1（`depth → detail_state` 传递依赖） | **不该修**：两列服务不同消费者（装载优先级 vs 展示完整性）⇒ 这是"3NF 的处方在这里不适用"的**反例** |
| **B. 3NF 覆盖不到的冗余** | 4（跨表同文 / 引用完整性未生效 / 声明了不存在的列 / 时间维缺失） | 只修**时间维**这一类；其余**能发现、不能修复** |

**⇒ 报告必须写这一句**：*"追加观测只修'单值列无法表达历史'这一类；它不修跨表同文，也不修缺失的外键。"*

### 1.5 为什么这里的"对"不是布尔的

CRUD 的"对"是布尔值；本系统的"对"是**带口径的命题**，判据**延迟出现**。权衡难的两条根源：**决定耦合**、**判据延迟**。对策：

> **每个决定必须写出「能翻案它的那个度量」。写不出来，它就不是决定，是口味。**

| 档 | 特征 | 处理 |
|---|---|---|
| **可逆** | 改回来几小时 | 现在就定 |
| **半可逆** | 要一次迁移/重建 | 定，但**同时写迁移接口与"重建后等价"判据** |
| **不可逆** | 反过来只能整体换架构 | **命名为不变式 + 声明上限** |

### 1.6 报告第 2 章：范式与"3NF 看不见的"（**课程交付的核心**）

**结论先行**：

- **八张表里有一处真 3NF 违反**：`user_id → depth → detail_state`（`depth` 与 `detail_state` 都不是候选键）⇒ `detail_state` 对候选键**传递依赖**。实测 `depth → detail_state` 在 **126,308 行上无一例外**（0→full 32,811 / 1→list 93,030 / 2→list 467）。
- **但它不该在这里修**：真理由是 **`users` 只 INSERT 不 UPDATE**（重抓 = 追加新行 + 旧行墓碑）⇒ 冗余列**不会引发更新异常**；而 3NF 的处方（拆表或合并）要付一次重建（`schema.json` 一次写入就拒改，M20 ⇒ 半可逆）。⚠️ 原稿的"两列服务不同消费者（装载优先级 vs 展示完整性）"**已删**——实测两列在**同一个 INSERT 里成对硬编码**（`loader.py:162/174`、`:194/200`），不是两个独立观测，任何消费者一行 `CASE` 就能得到 `detail_state`。
- **⇒ 这一条的价值在于"知道 3NF 什么时候不适用"，而不是"违反了 3NF"**。

**B 类：3NF 覆盖不到的四类**，每类给独立 oracle：

| # | 类型 | 实测实例 | oracle | 为什么 3NF 管不到 |
|---|---|---|---|---|
| 1 | **跨表同文** | `contents` **37,909 行**与 answers/pins/articles 正文**逐字相同、0 处不同**，无任何机制维护；**235 段正文被 ≥2 owner 共用** | 双向差集 + 计数恒等式 | 3NF 只谈键与函数依赖，不管"同一段文本存两处" |
| 2 | **引用完整性未生效** | `pins.source_pin_id` 悬空 **1,257/1,274（98.7%）**；`comments.answer_id` 悬空 59 —— **这两列刻意没有声明 FK**（`schema.py:123-141`）。DDL 实为声明了 **8 条** FK，应用连接 `PRAGMA foreign_keys = ON`（`relational/store.py:33`），`foreign_key_check` 实测**返回空** ⇒ 悬空来自"没声明的列"，**不是**"PRAGMA 关着" | DDL 声明 + 悬空清单 | 3NF 不管引用 |
| 3 | **声明了不存在的东西** | `comments.child_comment_count` **16,321 行非零**，而 `comments` 表**没有 parent 列** | 无（该列不该存在） | 同上 |
| 4 | **时间维缺失** | `follower_count` 单值列；`updated_at ≠ created_at`：answers **2,573/8,410（30.6%）**、articles **5,692/10,791（52.7%）**、questions **3,188/7,574（42.1%）**、pins 1,002/19,755（5.1%）——且**四张表都只有终值** | 无 oracle（历史已丢）⇒ **声明上限** | 3NF 不看时间 |

**⚠️ 两条已作废的旧论证**（保留作反面教材）：
- ~~"`follower_count` 26.4% 缺失 = 更新异常"~~ —— 实测 `follower_count IS NOT NULL AND depth<>1` 返回 **0 行**，而 profile 端点**不返回**该字段；真相是**加载器拿不含该字段的行覆盖**（`loader.py:199`/`:561`）⇒ 是**缺陷 D11**，不是范式问题。
- ~~"`depth` 是派生值物化（从 follows 派生）"~~ —— `depth` 是**来源标签**；用递归 CTE 重算会得到"51,002 个用户漂移"，而那是设计（那 51,002 个里 **50,948 有出边**）。

---

## 2. 现状基线（实测，2026-10-24）

### 2.0 数据源清单（**判"不可得"之前必须先看这四处**）

| 源 | 内容 | 备注 |
|---|---|---|
| `data/relational.db` | **8 张表**：answers 8,410 / articles 10,791 / comments 37,236 / contents 37,909 / follows 152,601 / pins 19,755 / questions 7,574 / users 126,308 | SQLite，`mode=ro` |
| `build/mm_real_v3/mm` | mm 库：6 kind + `vectors.seg`/`vectors.ids`/`nodes.map`/`edges` + **19 棵 `idx-*.btree`**（目录共 **33 个文件**） | `format_version=1`、`vector_dead=[]`、**无 `.del` 文件** |
| `data/crawl/raw` | **71,812 个文件 / 788,410,098 B** | 构成见 §2.1 |
| `data/crawl/state.db` | **2 张表**：`users`（33,427 行，含 `depth`/`found_via`/`expanded`/`gone`）、`tasks`（236,067 行，含 `state`/`status`/`updated_at`/`attempts`） | **爬虫的观测记录，很多事实的唯一来源** |

### 2.1 规模、文本与时间

**raw 的构成**（此前从未统计）：

| 后缀 | 文件数 | 涉及账号 |
|---|---|---|
| `profile` | 33,425 | 33,425（**614 个是错误体** `{"error":{"code":310000,"name":"UserRegulateError"}}`） |
| `answer_comments` | 12,252 | 12,128 |
| `answer_detail` | 8,421 | 8,421 |
| `followees` / `followers` | 5,062 / 5,060 | **2,531 / 2,530**（每账号 2 页 × 20） |
| `articles` / `pins` / `answers` 列表 | 2,531 / 2,531 / 2,530 | 同上 |

⇒ **种子 = 2,530–2,531 个账号，不是 32,811。** 32,811 是"拿到详情页的人数"。

**文本长度**：`answers` p50 379 / p90 2,476 / **p95 3,784** / max 105,064；`articles.excerpt` p95 393；`pins` p95 989；`comments` p95 **138**；`questions.title` p95 50。

**≤400 字占比**（决定切块策略）：

| kind | 非空 | ≤400 字 | 占比 |
|---|---|---|---|
| question | 7,574 | 7,574 | 100.0% |
| comment | 37,236 | 37,046 | 99.5% |
| article | 10,728 | 10,206 | 95.1% |
| pin | 18,795 | 15,216 | 81.0% |
| **answer** | 8,386 | 4,251 | **50.7%** |
| 合计 | **82,719** | **74,293** | **89.8%** |

**三条时间轴**：

| 轴 | 列 | 实测 | 用途 |
|---|---|---|---|
| 创作 | `created_at` | epoch 整数，`answers` **1,378,286,866 … 1,790,861,310**（2013-09-04 → **2026-10-01**） | 研究主时间轴（`Asia/Shanghai`，日/月分桶走 `+08:00`） |
| 最后编辑 | `updated_at` | 四张表**都只有终值**（比率见 §1.6-B4）；`articles` 另有 **93 行** `updated_at < created_at` | 只能表达最终态，**不构成版本** |
| 观测 | 待建 `observation` | 今天只在 `state.db.tasks`（`state`/`status`/`updated_at`/`attempts`） | 删失推断的唯一原材料 |

**⚠️ `users` 表零时间列**（126,308 行 = **60.1% 实体**）、**`comments` 无 `updated_at`** ⇒ 对 **78% 的实体**，"三条轴都报"不可满足。这条必须写进报告。

### 2.2 机制事实（看代码核过）

| # | 事实 | 位置 |
|---|---|---|
| M1 | 提交点 = `commit.json` 的**字节长度表**；数据追加 + fsync 后**一次** `os.replace` 翻指针；开库按 `lengths` 截断。**没有 `commit()`、没有段表** | `multimodel.py:1914-1927`、`:1962-1973` |
| M2 | **原子 ≠ 持久**：只 fsync 临时文件，**全仓无目录 fsync**（`O_DIRECTORY` 0 命中）⇒ 断电可能回到旧提交点 | 同上 |
| M3 | `.del` **不在** `_tracked_names()`/`lengths`；但 `RowSegment.fsync()` 同时压 `_fh` 与 `_del_fh` ⇒ 墓碑比提交点**更早**落盘 | `:2057-2069`、`row_segment.py:346-357` |
| M4 | 索引更新与墓碑写入在**翻指针之后**；`put`/`put_row`/`put_many` 三条写入口都有 `except BaseException → _rollback`，**`delete_many` 没有** | `:1418`→`:1422`；`:1623-1659` |
| M5 | `verify()` 三方独立、不是恒真；`ok = not gaps and not structural`，**`unverified` 不参与**；但已有 `fully_verified`/`checked`/`projections` | `:2921`、`:3335-3348` |
| M6 | 边墓碑让 `verify` 两头都错：`GraphProjection._keys`/`_edge_readings` 走全量 `edge_records()`（漏报）；`graph_gaps` 拿 CSR（跳过死边）对全量（误报） | `:3488-3497`、`:3089-3096`、`:3606`、`graph_segment.py:312-314` |
| M7 | 死行**字节永在**、`offset_of()` 可取偏移、`read()` 按内存墓碑返回 `None` | `row_segment.py:286-329` |
| M8 | **`multimodel.py` 的打分路径零 numpy**：`_cosine` 纯 Python，`get_vector` 每条 seek+read+unpack | `:490-511`、`:2221-2246` |
| M9 | 向量维度由**第一条向量的长度**决定；段格式无头 | `:2274-2278` |
| M10 | 查询侧调 `model.embed()`，**绕过** `embed_queries()`（隔壁 `db.py:2830` 是对的） | `:2546` vs `identical:2830` |
| M11 | `append()` 立刻改 `_offsets`；`read()` 用 `len(_offsets)`、**不看 `lengths`**；`_all_vector_ids`/`vector_live_rows` **故意**含本批 | `row_segment.py:241`、`:305`；`multimodel.py:2156-2199` |
| M12 | `_append_vector` 内部就调公开的 `vector_live_rows()`（⇒ 公开读不能一律报错） | `:2275` |
| M13 | 多模型库**无锁**；`_recover` 与 `_begin` 里的 `_drop_orphan_tails()` **都无条件 `os.truncate`** | `:751`、`:1835`、`:1990-2007` |
| M14 | 无公开 `rollback()`，只有私有 `_rollback` | `:2009` |
| M15 | 全库**无校验和**（`src/` 里 `crc32|checksum` 仅特征哈希与 docstring） | —— |
| M16 | `vectors.ids` 是 JSON 行 `{kind, src_id}`；**82,719 行 = 82,719 个不同身份、0 重复** | `:2283-2286` |
| M17 | FTS5 可用（SQLite **3.38.4**），库里无 FTS 表，`bm25` 0 命中；**trigram 对 2 字查询零召回**（`MATCH '就业'`→0 行、不报错；`LIKE '%就业%'`→395 行 / 85.8 ms） | 实测 |
| M18 | `_sort_key` 是**保序编码**（非负整数 → `f"{位数:03d}{数字}"`）；`as_tuple()` 是 **B+ 树键的全序形式**（字典序，"10"<"9"）⇒ 入库有**两个** tie 序（打分用自然序、索引扫用 `_id_part`=str、`verify` 用 str） | `:407-425`、`identity.py:233-244`、`test_identity.py:356` |
| M19 | `EntityKey` 是 `@dataclass(order=True)`（自然序）；复合键（`follow` 152,601 条）**进不了 `_sort_key`**（tuple 直接抛） | `:399-404` |
| M20 | `create()` 见到 `schema.json` 就抛 ⇒ **schema.json 一次写入、不可变** | `:836-839` |
| M21 | `cost.py` 的常数来自**线 3/4 的 numpy 内核**，而 mm 两条腿用同一个纯 Python `_cosine` ⇒ 翻转点从 `0.162·n` 应为 `≈n` | `cost.py:53-67`、`:399-412` |
| M22 | `catalog.FORMAT_VERSION = 2` 是**另一套存储**的布局版本；mm 是 `COMMIT_FORMAT = 1` ⇒ "v2"这个名字已被占用 | `catalog.py:29`、`multimodel.py:241` |
| M23 | `state.db.users.depth`（BFS：0→1 / 1→29,254 / 2→4,172）与 `relational.users.depth`（来源：0→32,811 / 1→93,030 / 2→467）**同名异义** | 实测 |
| M24 | `state.db.users.found_via` **33,426/33,427 有值**；`users.gone` **33,427 行全 0**（从不置位）；`tasks.state='gone'` **878** 条 | 实测 |
| M25 | `tasks.attempts` 分布：0→165,120 / 1→70,931 / **2→8 / 3→8** ⇒ **全库只重抓过 16 条** | 实测 |
| M26 | 三个崩溃注入钩子（`_fail_after`/`_pause_before_commit`/`_pause_after_commit`）+ `orphan_tail_bytes()` | `:1405-1406`、`:2071` |
| M27 | **今天没有任何 512 维真实库**（`mm_real*` 全 128 维）⇒ D1 的爆炸半径今天是 0 | 实测 |

### 2.3 勘误登记

| # | 原文 | 改成 | 依据 |
|---|---|---|---|
| **E1** | "`commit()` 换段表" | 没有 `commit()`/段表；是字节长度表 | M1 |
| **E2** | "一目录一写者" | 多模型库**无锁**；且**任何**打开都截断（没有 `--read-only` 这个模式） | M13 |
| **E3** | "首次向量 6.82 s / 随后 0.21 s" | 那两行测的是**线 3 的段/IVF 引擎**；mm 的**实测**只有 **0.98 s（128 维）**，**512 维的 3.17 s 是按算术量外推的**（今天没有任何 512 维真实库，M27） | M8 / M27 |
| **E4** | "`mm` 命名空间" | 只有平级 `mm-query`/`mm-hybrid` ⇒ 用 **`mm-` 前缀** | `cli.py:2620/2649` |
| **E5** | "墓碑与数据同一持久化窗口" | 耐久性对（M3）；但**顺序**上墓碑在提交**之后**写 ⇒ 只覆盖耐久性，不覆盖原子性 | M3/M4 |
| **E6** | 名字 `SentiDB` / "语义检索" | `semantic` 已证伪（同义改写 0.161 / 近重复 0.804）；`sentiment` 无原语。**名字暂留**（仓库名已固化），报告正文不使用"语义"承诺 | roadmap-review §3.2 |
| **E7** | answer p95 = 4,765 | 实测 **3,784** | 本轮 |
| **E8** | 代码 23,753 行 | **27,902 行 / 63 文件** | 本轮 |
| **E9** | "`follower_count` 缺失 = 采集口径问题" | **加载器缺陷**（D11）：profile 行不含该字段却覆盖 | M2.2 之外；`loader.py:199/561` |

---

## 3. 六篇 spec 的分工

| # | 文件名（`docs/superpowers/specs/`） | 拥有什么 | 取代谁 |
|---|---|---|---|
| **1** | `…-temporality.md` | `seq` 定义、`commit_format 2`、`_DEL v2`、墓碑带 seq（行+向量）、`AS OF`/`HISTORY`、三条时间轴、`source_commit_seq`/`corpus_lineage`、可见性水位、两进程失效模式、**H4（重建等价两级 + 装载顺序规格）**、**H10（整库重写条款：四本账 + 换 inode + 319 MB）** | `commands` §2、§11 #1–#2/#8/#10 |
| **2** | `…-consistency.md` | 十六类不变量 + 7 条补充、`verify(...)`、级联 **K1–K6 六条内容**、raw 校验和、`contents` 双向对拍、**七条补充不变量**、**H17（成本常数按内核）** | `roadmap` §4.1.4、`review` §2②、`commands` §11.0 |
| **3** | `…-commands.md` | 五命令、`AS OF`/`IN WINDOW` 语法位置、分页与全序、错误码表（含退出码与错误载体）、取消语义、配额与审计、权限（外围约定）、`purge` 条款、**`WHERE` 谓词文法与退出码表** | `commands` §1、§6、§8、§11 #7/#14 |
| **4** | `…-workspace.md` | 成员集与三张掩码、`Scope`/`ReadContext`、成员快照（**`at_seq` 单一时钟**，`mseq` 已撤）、`cohort`/`dataset_version`、`annotation` **sidecar（含 R13 的"只写条款"）**、抽样框与可推断域、**R10（demo 走 CLI + `web.py` 处置）**、demo 九步 | `commands` §5、§5.1、§7.3、§11 #11 |
| **5** | `…-semantic.md` | 编码器、文本表达式、切块、`memmap` 打分、混合检索、评估方法学（**R2 的 pooling / 单标注 / Δ**）、**R4 的 ceil 口径**、**H19 的"新索引 = 追加式 run"**、**R1 的嵌入指纹六字段** | 新；**收口** `2026-09-24-sentidb-database-identity-design.md:293` 与 `2026-09-25-sentidb-segmented-storage.md:61` |
| **6** | `…-provenance.md` | `raw_index`/`raw_history`/`observation`（含 `observed_at`/`seen`/`observed_by`）、`raw_sha256`、导出契约与 manifest、拟名化、保留期、**D11（加载器覆盖 bug：`COALESCE` + 93,030→≈101,990）**、**R15（`found_via` 回填 ≥65%）** | `commands` §4、§11.00②、§11 #3–#6 |

**⚠️ 七个新名字必须先有"存哪 / 谁写 / 落在哪个提交点"**：`snapshot`（目录，H15）、`raw_checksum`（`zlib.crc32` 清单，H16）、`observation`（表，spec-6）、`audit`（提交级记录，spec-3）、`quota`（配置+计数器，spec-3）、`mseq`（成员轴，spec-4）、`order_contract`（导出，R8）。

**写序**：`spec-1 → (spec-2 ∥ spec-5) → spec-3 → spec-4 → spec-6`。

---

## 4. 裁决清单

### 4.0 两个必须先钉死的定义

> **D-1：`seq` 是提交号**，一次提交写入的**每一行**都盖同一个 `seq`。
> **D-2：`seq = 0` 保留给迁移基线**（存量行全部盖 0），`next_seq` 从 **1** 起。

没有这两句，H1/H2/H3/H5 的记录形状各自成立、合起来不对；`AS OF 0 == 默认读` 这条判据也不成立。

### 4.1 不变式（反过来只能整体换架构）

| # | 不变式 | 上限 / 何时必须整体换掉 |
|---|---|---|
| **I1** | `EntityKey = (kind, src_id)`，**不带 seq**；`seq` 在**行**上，不在身份上 | 需要"同一实体在同一时刻多套身份"（多平台合并）⇒ 换身份空间 |
| **I2** | **一个提交点** = 单文件指针翻转 + 字节长度表 + 开库截断。**保证原子，不保证断电后存活**（无目录 fsync） | 需要持久 ⇒ 加目录 fsync / 写穿；需要并发写 ⇒ 换 WAL（**重写**） |
| **I3** | 已提交的 `seq` 单调、全库一个命名空间、**永不重用**；未提交的分配在回滚时作废 | 需要"撤销一次提交" ⇒ 改 append-only 提交链 |
| **I4** | 一库一嵌入；多库并存、永不交叉；跨库比较前必须断言 `corpus_lineage` 相同**且**嵌入指纹相同 | 需要同库多 embedding ⇒ 改段格式 |

**`I5` 拆成三条**（原来把三件事捆在一起，与 H10 冲突）：

- **I5-a 字节永在**：除 `purge` 与**已封存段的整段重写**（H10）之外，死行字节不销毁。
- **I5-b 行号稳定**：在 H10 之前，行号一旦分配不再变；H10 之后必须整库重映射并声明。
- **I5-c 行号即身份**：索引、`vector_dead`、`.del`、`versions.log` 都按行号引用 ⇒ 任何重映射必须同时改这四本账。

### 4.2 半可逆（一次迁移/重建，必须写"重建后等价"判据）

| # | 决定 | 依据 | 代价 | 翻案判据 |
|---|---|---|---|---|
| **H1** | **`commit_format 2`**：① `.del` 进 `_tracked_names()`/`lengths`**并且每次追加后 `_note(del_name)`**（只 glob 不 note，`_recover` 会按 `want=0` 把它截成 0 字节）② `commit.json` 加 `next_seq` + 每 kind `committed_rows` ③ **墓碑写入挪到 `_commit_atomically()` 之前**（索引仍留之后）④ 长度取**整条记录边界** ⑤ 两族 `.del`（`*.rows.del` 与 `*.edges.del`）一起进 ⑥ `_rollback` 丢弃本笔内存墓碑 | M3/M4：墓碑写在提交之后，`.del` 一进 `lengths`，**下一次写就把它截掉** ⇒ 被删的行当场复活 | 一次提交点扩展 | 重开后同身份**不得有两行活行**；`_pause_after_commit` × 覆盖已存在 key 一格必须绿 |
| **H2** | **`_DEL v2`** = `<IQ`（行号 + seq），**独立版本号**，**加 4 字节文件头**（`b"SDB\x02"`；边墓碑 `b"SDB\x01"` + `<I`），并删掉两处 lenient 分支 | 4 B 记录文件长度常是 12 的倍数（3 条旧墓碑）⇒ 按 `<IQ` 解恰是 1 条"合法"记录，不报错 | 一次格式迁移（**真实库 0 个 `.del`，迁移成本为零**） | 旧文件按新格式读**必须报错**；`test_edge_tombstones.py:136` 那条"截尾继续"的守卫同步改红 |
| **H3** | 向量侧时态：**`vector_dead.log` 追加段**，每行 `(row, born_seq, dead_seq)`；**不进 `commit.json`**（否则每次提交整份重写 ≈1 MB） | 只给死亡方向不够：出生方向无处可查 ⇒ `AS OF 100` 会出现 seq 200 才追加的向量 | 一个追加段 | `AS OF s` 下向量的 (born, dead) 与行的 (born, dead) 逐条一致 |
| **H4** | **重建等价两级 + 装载顺序规格**：内容是"按 `(kind, src_id)` 比，**不比行号**"（`put` 不幂等，重装会让行号空间翻倍）；元数据只登记差异 | 文件顺序已 `sorted()` ⇒ "重建两次逐行相同"**永远不能红**；真正会漂的是**代码顺序**（`:751-755` 的 kind 次序 + `_mm_placeholder` 先到先得） | 一次重建 ≈30 min | **装载顺序规格表**逐 kind 断言（每条 user 的 `depth` 等于规格算出的来源码；`follower_count` 非空 ⟺ 来源是列表投影） |
| **H5** | **`versions.log`（`(kind, seq, start_row, n_rows)`，记录 17 B `<BQII`，无头，进 `lengths`）**，并声明它是真值、`committed_rows` 是它的派生 | 它**不可重建**（行段无 seq 列、`commit.json` 只有 HEAD）⇒ 不是派生索引 ⇒ 放在提交点外等于重演 D5 | 一个追加段 | `committed_rows[kind] == Σ n_rows`（该 kind 的**全部**版本行），**不是"与尾行对拍"**——尾行只含最后一批 |
| **H6** | **`source_commit_seq` 进 `commit.json`**（不是 `schema.json`：它一次写入就拒改，M20）；**`corpus_lineage` 存清单 + 哈希**（不是只存哈希，否则 raw 一长就算不出旧值） | 两处都落不了地（M20） | 清单文件 | 用清单能重算哈希并与存储值相等 |
| **H7** | `vector_text` 改**声明式表达式**（支持 join，如 `comment → answer.question.title + body_text`）+ **每向量一行 `vector_text_sha256`**；"没有文本"判据 = 表达式所有 parts 皆空 | 今天是 `kind → 单列名`（真库实测），表达不了两跳 join；拼出来的文本**不落盘** ⇒ 向量事后不可复核 | 一次整库重建 | 任意一条向量能按 `sha256` 找回它的输入文本 |
| **H8** | `vectors.ids` 加 `n`；`vector_live_rows()` 由 `key→int` 改 `key→list`；**重写实体时杀掉该身份的全部 chunk**；`get_vector()` 换成 `get_chunks(key)`；`n_live` 明写"活 chunk 数"；`_vector_readings` 的"同一身份不止一行=缺口"判据同步改 | 只杀 `[0]` 会让其余 chunk 带着**旧文本**继续活 ⇒ 检索返回改之前的措辞 | 打分聚合 + 判据重写 | 每个身份的 chunk 序号恰好是 `0..k−1`；父行重写后旧 chunk 全死 |
| **H9** | 打分改 **`np.memmap(path, dtype='<f4', shape=(n,dim))` 视图 + 一次 `matmul`**（**不是**整表复制），挂进 `_forget_read_caches()`；`_cosine` 本体不动 | `vectors.seg` 本来就是行主序 float32 无头数组 ⇒ 零拷贝；复制一份 200 MiB 是白付的 | 0（零拷贝） | 矩阵 top-k 与逐条 `_cosine` **集合相同、分数差 ≤1e-5** |
| **H10** | 段级冻结 + 重写，但**改名"整库重写"**：multimodel **一个 kind 只有一个段** ⇒ 代价 = 行段 158 MB + `vectors.seg` 42 MB + 19 棵索引 113 MiB ≈ **319 MB**；要同时重映射**四本账**（索引值、`*.del`、`vector_dead.log`、`versions.log.start_row`）；重写必须**换 inode**（`os.replace`） | 先例是半个（`seal()`/`rebuild_csr()` 不重映射任何号） | 一次全库重写，期间不可写 | 重写后按 key 的 `(seq → 内容)` 序列与墓碑集合**逐条相同**（不是只比 `AS OF 0`） |
| **H11** | 开库取 `DataDirLock`，**接线三个点**（`_recover`、`_begin`、`_commit_atomically`）；有写者即拒绝；**不承诺 `--read-only`**（那个模式不存在） | M13：不加锁，第二个进程会在 `_recover` 与每次 `_begin` 两处截断别人的字节 | 半天 | 网络盘/同步盘上 `msvcrt.locking` 失效 ⇒ 改用 `.lock` 目录 + pid 存活检测 |
| **H12** | **可见性水位 = `commit.json.committed_rows`**（依赖 H1）：`read_committed()` 默认、**必报 `uncommitted_rows: n` 计数**（不是布尔）；`read_uncommitted()` 显式入口；`delete_many` 必须补 `_begin` + `try/except` | 行是变长的，`lengths` 的字节数**推不出行数** ⇒ 必须靠 H1 | 一天 + 四条用例 | 事务中途 `read_committed()` 看不到本批行；`delete_many` 中途抛异常后 `verify` 不得报半删 |
| **H13** | **唯一序 = `(kind, _sort_key(src_id))`**；`as_tuple()` **是索引格式**（不改，改它 = 一次索引迁移）；**索引内序不外露**——分页与导出必须显式按唯一序排一次；复合键（follow 152,601 条）补一条序 `(kind, 'c', _sort_key(前件), _sort_key(后件))` | 今天库存三个序（M18）；`_id_part` = `str` 与唯一序在数字 id 上分叉 | 一次显式排序（210k ≈0.5 s），**不是 19 棵树重建** | 结果与 `sorted(keys, key=(kind, _sort_key))` 逐条相同，且多一条"索引扫 vs 打分 tie 同序"的用例 |
| **H14** | 分页与边界：**复用已有的 `exhausted`**（库里不够 k 条），新增 **`pool_truncated`**（候选池被截）；1:N **先按 key 去重再读行**，再聚合取 k；`offset` 只对行级接口开放 | `truncated` 与 `exhausted` 语义相反；带 chunk 后同一行会被读 328 次（最长 answer ⇒ 328 chunk） | 一处函数 | `pool_truncated` 与"空结果 ≠ 条件不成立"一起定义 |
| **H15** | `snapshot`：**只对已封存段 `os.link`，未封存段 copy**；最后拷 `commit.json`；快照以 **no-truncate** 模式打开；与 H6 的 `source_commit_seq`/`corpus_lineage` 一起冻结 | 段永远可追加（SEEK_END）⇒ `os.link` 让快照与活库共享 inode，打开快照时 `_recover` 会**截掉活库的字节** | 半天 | **活库再提交 N 次，快照的字节数与读数不变**（只查状态抓不到这个时序 bug） |
| **H16** | 完好性只对不可重建的一半做：**raw 的 `zlib.crc32` 清单**（`crc32c` 本机 ImportError）；段侧沿用既有"行数×行长 + 提交点长度"对拍；`verify(..., integrity=True)` 是**参数**（⚠️ 今天的签名只有 `verify(key=None)`，该参数由 spec-2 定义） | M15；段侧已经实现了，不新增检查 | 半天 + 一次全扫 | 清单以 **raw 自身写入时刻**为准（不是以 mm 提交点为准，两者无绑定） |
| **H17** | `cost.py` 常数**按内核分辨**（`hybrid_score_costs(..., kernel=…)`），**不动** `BRUTE_MS_PER_VEC=1.10`（被 `test_optimizer_cost.py` 信封夹住）；**排在 H9 之后** | M21：mm 两条腿用同一个纯 Python `_cosine` ⇒ 翻转点是 `≈n` 不是 `0.162n`；6× 错误这个语料上不改变决策，但 `reason` 会被打印给评分者 | 半天 | `EXPLAIN` 的估计与实测差 < 2× |
| **H18** | **`purge` 只写条款**：五步（raw 引用计数删 / 段级重写 / **新目录 + 原子切换** / purge 审计 / 声明旧 seq 作废），条款必须含 ①**库文件清单**（`mm_real_v3/mm` **33 个文件**，含 **19 棵** `.btree`）② **快照进 artifact 清单**（H15 的 `os.link` 会让快照持有旧字节）③ **依赖 spec-6 的 `raw_index`** ④ 先导出 `observation` 再删 raw（否则删失证据消失） | 不删 raw ⇒ "不可恢复"是假的；而 purge 后 seq 换命名空间会让引用旧 seq 的 artifact 全废 | 只写条款 | 若实现，验收 = 旧目录在切换前字节不变 |
| **H19** | **新建索引一律用"追加式有序 run"，禁止再建 B+ 树**；现有 19 棵 B+ 树保留，但加**前缀压缩 + 填充率控制**（190.6 B/条 → 目标 ≤60 B/条） | B+ 树**就地改页** ⇒ 永远进不了提交点（这正是 H5/D5/D6 一族问题的根因）；有序 run 只追加 ⇒ **能进 `lengths`**；且有序数据上前缀压缩几乎免费 | 索引重写一次（可重建） | 有序 run 的点查 ≤ 10 µs 且能进 `lengths`；B+ 树改进后 `user.src_id` 单条 ≤60 B |

### 4.3 可逆决定

| # | 决定 | 翻案判据 |
|---|---|---|
| **R1** | 编码器梯队 `bge-small-zh-v1.5` 先上；BGE 路径已在 CLI（8 处）。**`schema.json.embedding` 必须扩成 `{name, model, revision, dim, max_tokens, normalized}` 并逐项断言**（只比类名时 small/base/m3 恒同名） | small 的主题 nDCG@10 不够 |
| **R2** | 评估集四类（改写 / 近重复 / **精确串（含 2 字档）** / 主题）；**pooling**（四基线 top-10 ∪ top-100 去重）；主题类 ≥50 query、每 query ≥20 条判定；三档 gain；**单标注者声明**；bootstrap 以 query 为重抽样单元 | 主题类 < 50 条 ⇒ 主指标不成立 |
| **R3** | **先做两库对照**（hashing 基线 + bge）；第三、四库只在评估显示瓶颈时建 | **单库重建 > 1 小时** ⇒ 已触发（装载 30 min + 编码 28.7–35.4 min ≈ 59–65 min）⇒ 四库对照**不做** |
| **R4** | 切块只做 answer；**窗口 400 字 / 步长 320（80 重叠）/ 整段滑窗（★不先按换行切）** ⇒ **31,947 chunk / 62.4 MiB / 切块后 106,280 行 / 矩阵 207.5 MiB**。⚠️ 若改成"先按单换行切、再逐段滑窗"，同一规格会得 **180,566** chunk ⇒ **规格必须二选一，不许混**。**按 §1.5 属半可逆**（依赖 H8） | 切块后主题 nDCG@10 相对提升 < 0.05 |
| **R5** | 中文走 FTS5 `trigram` + **<3 字降级腿**（`LIKE`，实测 395 行 / 85.8 ms）；**降级腿必须有分数**（按命中次数归一）才能进 RRF | 2 字查询召回 < 0.3（**须先记降级腿自己的读数**） |
| **R6** | 三条时间轴并列；`HISTORY` **能报的报、缺的记 `null`** 并声明覆盖（`users` 零时间列、`comments` 无 `updated_at` ⇒ 仅 22% 实体三条齐）；`AS OF` 只接 `seq`，应用时间走 `IN WINDOW [t1,t2] ON created_at`；**窗口先于候选生成** | 若 `created_at` 与抓取时刻 Spearman ρ ≥ 0.5（**今天算不出来：抓取全在同一天窗口内**） |
| **R7** | **`mm-` 前缀表示"这条命令不操作 doc 库"**——要么打 `--store`（多模型语料库），要么打 `app.db`（旁路库）；**不是"这条命令是新的"**（`DECISIONS` D-22 / D-27）。可红判据 = **每条 `mm-` 命令的参数表里必须出现 `--store` 或 `--app-db` 之一**（光禁 `--data-dir` 太弱）。**守卫是六处**（注册表 / `main()` 可用列表 / docstring 中文数字 / epilog 两段 / `without_embedding` 硬集合 / `test_cli.py` 的硬清单） | 出现必须保留 subparser 结构的调用方 |
| **R8** | 导出写 **`order_contract: "H13"`**（不写 `sort_key` 列——那会成为第三份真值，文本族里 `_sort_key` 直接返回原值） | DuckDB 里复原不出唯一序 |
| **R9** | 统计是估计、不参与 `AS OF`；`EXPLAIN` 带 `stats_seq`（**来源待定**：统计建在 relational 侧，与 mm 的 seq 无可比对象 ⇒ spec-2 必须定义它的口径） | 后端选择差异不能由基数解释 |
| **R10** | 课程 demo 走 CLI；**必须处置 `web.py`（54 KB）+ `test_web.py`（52 KB）**：它们绑 doc 级 `SentiDB`，`mm web` 留 S2，报告要明说 | 评分要求"有界面" |
| **R11** | 发布三条：原文不发 / **向量不发**（可反演）/ 只发加盐假名 + 标注 + 聚合；**盐由谁管、换盐怎么办**必须有条款；假名覆盖列清单含 `found_via`/`source_pin_id`；给 k-匿名下限 | 平台许可明确允许再分发 |
| **R12** | **身份进机制、授权留命令层**（`DECISIONS` D-21）：`--as admin\|self` **作废**，角色由**登录**得来（`principal` 表 + session）；**引擎层仍不做鉴权**，授权检查落在**命令层**且每一格都要有可红判据（补充篇 §4 / §8）；`observed_by` 是**自报**（loader 无调用者身份）⇒ 标注 `self_declared`；审计证明"操作发生了"，**不证明"是谁"**；真实边界仍是 OS 目录 ACL 与 `DataDirLock`——⚠️ **`DataDirLock` 今天只接在 doc 库（`storage/engine.py`），多模型库仍然没有锁**（spec-1 §10.2 才接线） | 出现第二个使用者（**已触发**：admin / user 两角色） |
| **R13** | `annotation` 放 **sidecar**（**不是新 kind**：`(target_ref, annotator)` 这种 tuple 身份**进不了索引**，M19）；manifest 强制 `annotation_set_hash`（**一个字段，不是两个**）；课程期只写条款 | 实现成本 > 3 天 |
| **R14** | 归一化**只做三件事**：去零宽（U+200B 等，实测 **357 条**：pins 206 / answers 71 / comments 15 / headline 60 / questions 5）、`U+3000`→空格、折空白。**不做 NFKC**（会改写 **91.5%** 正文，检索零收益）；**不改关系行正文**（否则 D10 全红） | 归一后 `contents` 去重结构变化（实测不变：distinct 36,209、共用 235） |
| **R15** | ~~`found_via` 不可回填~~ ⇒ **可回填 ≥65%**：源 = `state.db.users.found_via`（33,426/33,427）+ raw 文件名（100,503 用户，82,782 来源唯一）。**不得塞 `'unknown'`**（`found_via` 有 FK→`users.user_id`，会造 126,308 条悬空） | 回填后仍有 >35% 空 ⇒ 那部分标 `null` 并声明 |

### 4.4 已知缺陷（**必修**）

| # | 缺陷 | 修在哪 |
|---|---|---|
| **D1** | 查询侧绕过 `embed_queries()`（`db.py:2830` 是正确式样）⇒ 会得出"换模型没用"的假结论。**今天爆炸半径为 0**（只有 hashing 库，而 `hashing.embed_query` 复用 `embed`）；建 bge 库后为 100% | 3 行 + 1 条用例；**不用重建库**（文档侧本就不加前缀） |
| **D2** | 无锁 + `_recover`/`_drop_orphan_tails` 两处无条件截断 | H11 |
| **D3** | 未提交追加可读、`verify()` 含本批。可达路径不是"只有三个钩子"：**`delete_many` 不 `_begin`、无 `try/except`**，而且它**先提交 `vector_dead` 再写行墓碑** ⇒ 中途抛异常 = **向量已死、行还活**（反向半删），今天**没有修复路径** | H12 + H1 |
| **D5** | `.del` 不在 `lengths`；真实失效链路是"**删除不在提交窗口内 ⇒ 半删/复活**"，不是"回滚不截断" | H1 |
| **D6** | 边墓碑让 `verify` 两头都错（三处调用点：`_keys`/`_edge_readings`/`graph_gaps`）。修法必须**双向对拍**（全量 vs 全量、活 vs 活），否则误报变漏报 | spec-2 |
| **D7** | `cost.py` 常数跨内核借用 ⇒ `reason` 打印错数字：模型给 `1.10e-3 × 82,719 = 90.99 ms`，而实测 memmap 一次点积 **4.69 ms**（**19.4×**）。**正确翻转点应 ≈ `n_live`**（mm 两条腿用同一个纯 Python `_cosine`），模型给 `0.162·n = 13,383`；**"690" 是把 19.4× 反过来除出来的，不是测出来的**，必须删 | H17 |
| **D8** | `put` **字节不幂等**（重装一遍行段与向量段各翻倍，`vector_dead` 0→82,719）。必须区分 `state_idempotent` 与 `byte_idempotent`；批次行并入 H1 的 `committed_rows` | spec-3 + H1 |
| **D9** | 门禁与退出码用 `ok` 而非 `fully_verified` | spec-2：`ok` 之外必须报覆盖率；CLI 退出码改 `fully_verified` |
| **D10** | `contents` 与三源表逐字相同但无机制；**判据必须双向**（现附录只查 `contents→源`）；且 `content_id = owner_id` + `PK(content_id)` ⇒ 三表 id 空间重叠，撞即静默丢行 | spec-2：双向差集 + 计数恒等式 + "三表 id 不碰撞" |
| **D11** | **加载器覆盖 bug**：profile 行（不含 `follower_count`）用 `excluded.follower_count` 覆盖列表页的值 ⇒ 出现在 follows 里的 **8,960 个 depth=0 用户 `follower_count` 全 NULL**；`voteup_count`/`thanked_count` **126,308 行全 NULL** | 一行可修（`COALESCE(excluded.x, users.x)`）；修后覆盖率 93,030 → **≈101,990** |

### 4.5 待定

| # | 问题 | 我的建议 |
|---|---|---|
| **P1** | `HISTORY OF <key>` 进 spec-1 | **必须进**。前置：H1②+H3+H5；还需"按 key 的版本索引"一节；**演示库必须只装过一次**（否则 D8 会让全库"被改过"） |
| **P2** | `purge` 条款的四点补齐（见 H18） | 只写条款，但四点必须齐全 |
| **P3** | `annotation` sidecar 的 manifest 字段与保留期 | 与 R13 一起定 |

---

## 5. 六篇 spec 的展开目录

| spec | 一级章节 |
|---|---|
| **1 时态** | 0 定什么 / 1 `AS OF` 不等于"什么时候变的" / 2 `seq` 的粒度与 `seq 0` / 3 `commit_format 2` 与 `_DEL v2` / 4 墓碑带 seq（行 + 向量）/ 5 读死行 / 6 `AS OF` 与 `HISTORY` / 7 三条时间轴 / 8 库级快照声明 / 9 派生索引 `min(seq)` / 10 可见性水位与两进程 / 11 明确不做 / 12 判据五原则 |
| **2 一致性** | 0 定什么 / 1 一致性与完好性是两件事 / 2 十六类不变量 + 七条补充 / 3 `verify(...)` 的签名与代价模型 / 4 级联 K1–K6 与例外登记 / 5 raw 校验和与"以 raw 时刻为准" / 6 `contents` 双向对拍与 id 碰撞 / 7 统计口径与 `stats_seq` / 8 崩溃矩阵的读数约定 / 9 损坏注入的三条判据 / 10 明确不做 / 11 与 spec-1 / spec-5 的接口 / 12 判据五原则 |
| **3 命令** | 0 定什么 / 1 五个动词与两个"删除" / 2 语法（`AS OF` / `IN WINDOW` / `IN workspace` 的次序与优先级）/ 3 幂等（`state_idempotent` vs `byte_idempotent`）与导入器 / 4 分页、`exhausted`、`pool_truncated` / 5 错误码表 / 6 取消语义 / 7 配额与审计（`self_declared`）/ 8 权限（外围约定）/ 9 `purge` 条款 / 10 CLI 六处清单的维护 / 11 明确不做 / 12 判据五原则 |
| **4 工作区** | 0 定什么 / 1 工作区 = cohort / 2 成员与三张掩码 + `mseq` 快照 / 3 `Scope`/`ReadContext` / 4 与 `AS OF` 的合成（`mseq ≤ s` 的成员快照）/ 5 `annotation` sidecar 与 manifest / 6 `dataset_version` / 7 抽样框与可推断域 / 8 demo 九步 / 9 与 spec-3 的边界 / 10 明确不做 / 11 未定项 / 12 判据五原则 |
| **5 语义** | 0 定什么 / 1 "语义"是光谱（名字暂留）/ 2 L0–L8 / 3 文本表达式、归一化与切块 / 4 `memmap` 打分与索引 / 5 混合（含 2 字降级腿）与 RRF / 6 评估方法学（pooling / 三档 / 单标注 / CI）/ 7 复现契约 / 8 与 spec-1 的 `min(seq)` 接口 / 9 算力预算（48.1 docs/s） / 10 明确不做 / 11 未定项 / 12 判据五原则 |
| **6 溯源** | 0 定什么 / 1 `raw_index` 与 `raw_history` / 2 `observation`（从 `state.db.tasks` 导）/ 3 `raw_sha256` 与行 / 4 导出契约与 manifest / 5 拟名化与保留期 / 6 `purge` 的 raw 删除 / 7 与 spec-4 的 manifest 边界 / 8 保留期与清理 / 9 明确不做 / 10 未定项 / 11 与 H19 索引的接口 / 12 判据五原则 |

---

## 6. 语义检索（九层管线）——**名字暂留**：报告正文称"稠密检索 / 字面检索"，不主张"语义"

| 层 | 裁定 |
|---|---|
| **L0 编码器** | `bge-small-zh-v1.5`（512 维、**显式 `max_seq_length=512`**、`batch_size=32`、L2 归一化）；**`normalize_embeddings=True` ⇒ 余弦退化成点积，但 `_cosine` 仍重算两模**（纯浪费，H9 落地时顺手优化） |
| **L1 查询侧** | **必须** `embed_queries()`；**修 D1 不需要重建库** |
| **L2 文本** | H7 的声明式表达式 + R14 的三件事（不做 NFKC） |
| **L3 切块** | 只切 answer：400/320/单换行 ⇒ **31,947 chunk / 62.4 MiB**（24.5% 的 answer 超 512 token，**静默截尾**必须显式记录） |
| **L4 存储** | 另起一库；`vector_dim` 由第一条向量定（**第一条错就锁死整库** ⇒ 加前置断言） |
| **L5 索引** | **不做 ANN**；`memmap` 零拷贝 + 一次 `matmul`（512 维 **4.69 ms**，出处见附录 A 的注：`_scratch` 脚本、未入库） |
| **L6 融合** | 两腿**同粒度 = chunk**；FTS5 `trigram` + BM25 + RRF(k=60) 1:1；**<3 字走 `LIKE` 降级腿（须有分数）**；**分数拆三列** `score_dense/score_bm25/rrf`（RRF 分不是相似度） |
| **L7 评估** | 评估脚本（**待建**，产出入 `data/eval/`，形状见 spec-5 §6.5）；四类 query；**pooling**；Recall@10/@100；nDCG@10（三档 gain）；bootstrap（以 query 为单位）；**"随机"与"hashing"两条基线其实是同一个下界** ⇒ 必须单列 BM25-only |
| **L8 复现** | 显式 `torch.set_num_threads`；`BgeEmbedding(revision=…)`（**现在没有这个形参**）；`sentence-transformers` 卡成 `==`（现在是 `>=2.7`，无上界） |

---

## 7. 一致性：十六类不变量 + 七条补充

| # | 不变量 | 现状 |
|---|---|---|
| 1 | 按 kind 的投影集一致（I-MODEL） | ⚠️ 有，但 `ok` 只覆盖已接上的投影（D9）；且**不存在三种投影齐的 kind**——`vectors.ids` 82,719 行全是 5 个内容 kind，`nodes.map` 101,990 行全是 user |
| 2 | 墓碑一致（`.del` / `vector_dead` / 边 `.del`） | ❌ 两头都错（D6）；且今天真库**零覆盖** |
| 3 | 提交点一致（`lengths` vs 盘上字节） | ❌ 只在开库那一刻看；**且是"定义"不是"可违反的陈述"**（`_recover` 会截断使其恒真） |
| 4 | 级联一致（K1–K6） | ⚠️ 孤儿 59/37,236（0.16%）⇒ "零悬空 + 例外登记"；`comments.answer_id` **无 FK** |
| 5 | 版本一致（每个 `(key, seq ≤ head)` 恰好一行） | ❌ 待建；**今天恒假**（无 seq 列） |
| 6 | 时态一致（`AS OF s` 重建 == 当时真读；`AS OF 0` == 默认读） | ❌ 待建；**今天不可测**（`as_of` 0 命中） |
| 7 | 跨库一致 | ❌ 改成"差集 ⊆ 冻结快照后新增 + 每条能在 `raw_index` 找源 + 嵌入指纹相同" |
| 8 | 派生索引一致（FTS 的 `source_commit_seq`；混合报 `min`） | ❌ 待建；**今天无 `source_commit_seq` 列** |
| 9 | 引用完整性（声明 + 生效） | ❌ DDL 声明 **8 条** FK、应用连接 `PRAGMA foreign_keys = ON`、`foreign_key_check` 空；悬空只来自**刻意未声明 FK 的两列**（`source_pin_id` 1,257/1,274、`comments.answer_id` 59） |
| 10 | 派生表 = 源表（`contents`） | ⚠️ 今天 0 处不同，但**无机制**；判据须双向 |
| 11 | 行 → 源可追溯 | ❌ 今天 `found_via` 全 NULL（**可回填 ≥65%**，R15）；且"源是哪个 raw 文件"与"谁带进来的"是两件事 |
| 12 | 文本规范化一致 | ❌ **357 条**含零宽（pins 206 / answers 71 / comments 15 / headline 60 / questions 5） |
| 13 | 时间戳完备（`updated_at ≥ created_at`） | ❌ **`articles` 已有 93 行违反**；`users` 零时间列 |
| 14 | Scope 一致（掩码长度 == 投影上界；`sum(mask)` 对拍） | ❌ 待建；`corpus_seq == as_of_seq` 是**定义**，不许占一条 |
| 15 | 导出一致（manifest 的 sha256/rows/schema_version/`annotation_set_hash`） | ❌ 待建 |
| 16 | 编码一致（查询侧走 `embed_query`；`vector_dim` 双处相等；归一化） | ❌ D1 |

**七条补充**（代码里已有读数，只是没进目录）：① `len(ids)×dim×4 == vectors.seg` 字节数（`_vector_readings` 已实现）；② `nodes.map` 与边段端点一致；③ `orphan_tail_bytes() == 0`（`_begin` 前）；④ `recovered_short` 为空；⑤ 开库后 `_pending` 为空；⑥ `.del`/`vector_dead.log` 每条记录解析合法且行号 < 该段行数；⑦ 统计与数据同源（R9 的 `stats_seq` 口径）。

### 7.1 抽样框与可推断域（**研究底座的前提**）

**实测**：

| 事实 | 值 |
|---|---|
| 图上的"种子" | **1 个根**（`state.db.users.found_via IS NULL` 恰 1 行） |
| 被展开邻接表的账号 | **2,531**（口径 = `followees` 5,062 文件 ÷ 2 页；注意 `state.db.users.expanded=1` 是 **6,889**，其中 **4,411 没有任何 `done` 的 follows 任务** ⇒ 两个口径必须写明用哪个） |
| 只在列表/正文里出现 | 92,881 |
| 有详情页 | 33,425 次尝试，**成功 32,811**（614 个注销错误体） |
| 每侧截断 | 出度恰好 40 的 **1,531** 人、入度恰好 40 的 **1,155** 人；最大出 143 / 入 247 ⇒ 截断**按批次**施加 |
| 队列未完成 | `tasks.pending` **164,248 / 236,067 = 69.6%** |
| 重抓次数 | `attempts`：0→165,120 / 1→70,931 / 2→8 / 3→8 ⇒ **只有 16 条被重抓过** |
| 注销（首抓即观测到） | `tasks.state='gone'` **878**（profile 615、followees/followers 各 108、answers 36、answer_detail 11），其中 410 ×866、404 ×12 |
| 平台侧抑制（不是"死"） | `answers.is_collapsed=1` **91**；`pins.state='muted'` **154**（**内容仍在、仍进向量**） |
| `state.db.users.gone` | **33,427 行全 0**（从不置位 ⇒ 删除信号在落库时被丢） |

**⇒ 四条硬规矩**：

1. **样本是"雪球"**（1 根 + 2,531 展开 + 92,881 从无任何抓取任务），**且每侧 ≤40 截断** ⇒ **度数 / 中心性 / 传播类指标不可报**（理由是"截断 + 抽样设计"，不是"1 跳双向"）。
   ⚠️ 雪球描述的是**抓取过程形状**，不是样本划分（三者相加 95,413 ≠ 126,308）。真实划分是：**92,881（无任何任务）+ 32,811（profile 成功）+ 616（614 错误体 + 2 个无 profile 的队列用户）= 126,308**。
2. **给定某个被展开账号的邻域清单可报**，但必须标 `censored_at: 40`。
3. 任何**分布类**结论必须声明可推断域 = "**一次未完成（69.6%）的雪球抓取**"，并附 `relational.users.depth`（0/1/2 = 详情页 / 列表 / 正文）的**来源分层表**；**不要**用 `state.db.users.depth` 的分层（那是 BFS 层，与前者同名异义，M23）。
4. **消失率不可报**：只有一次抓取、**16 条重抓** ⇒ 死亡区间宽度 = 整个 15 天窗口（零分母）。这条进 §8。

---

## 8. 明确不做（这一轮）

| 不做 | 为什么 |
|---|---|
| 事务隔离级别 | 单写者 + 原子提交；读者靠 `snapshot`（H15）。但**锁**要做（H11） |
| **空间回收（H10 的实现）** | 319 MB 整库重写 + 四本账重映射，与 `AS OF` 互斥；只写条款 |
| ANN / 量化 | 82k 规模精确检索已足够 |
| 同库多 embedding | I4 |
| DDL / 通用 SQL | 分析外移 DuckDB |
| `annotation` 的实现 | R13 sidecar，只写条款 |
| `purge` 的实现 | H18 条款 |
| **消失率 / 删失推断** | 零分母（§7.1 规矩 4） |
| **NFKC 归一化** | 改写 91.5% 正文、零检索收益（R14） |
| 情感分析 / Web 界面 | §1.2 / R10 |

---

## 9. 判据怎么写（五原则）

1. **能区分对错**：期望值来自别处（独立 oracle / 下界 / 从数据现算），不许抄被测实现；
2. **能红**：先写失败测试；**"永远不能红"的判据等于没有**（例："重建两次逐行相同"因 `sorted()` 恒真 ⇒ 换成装载顺序规格断言）；
3. **口径齐全**：数字带日期、数据、方法；
4. **不与现场读数绑定**：下界 / 独立 oracle / 从数据算；
5. **守卫不许破**：`test_mutation_anchors.py`、`test_doc_references.py`、`test_cli.py` 六处清单、`src/` 不许 import `scripts/`、`src/` 不许 `MUT`。

**补充**：性能判据一律用"**同机同进程 A/B 比**"（如"纯 Python ÷ memmap ≥ 10×"），并标 `slow`；绝对上界单独列、标"本机"。

---

## 10. 四周排期

| 周 | 工作 | 判据 |
|---|---|---|
| **W1a** | D1（查询侧编码）+ H9（memmap 打分）+ **H17（按内核给常数）** | `embed_query` 有用例；矩阵 top-k 与逐条 `_cosine` 集合相同、分差 ≤1e-5；`EXPLAIN` 估计与实测差 < 2× |
| **W1b** | **H4 先做**（装载顺序规格）→ H1（含墓碑顺序）/ H2 / H3 / H5 | 装载规格逐 kind 断言绿；重开后同身份不得两行活行；`AS OF 0` 与默认读逐行相同 |
| **W2** | H11（锁三点）+ H12（水位）+ 崩溃矩阵（3 钩子 × 5 stage × 2 模型）+ 3 条损坏注入 | 每格"恢复后 `verify()` 绿 + 无孤儿尾字节"；损坏注入必须红 |
| **W2 末** | **打 tag（只冻结内核）** | 全量 2,163 绿 + **`verify()` 绿且 `fully_verified` 真、`checked>0`**（今天的 API；`verify(full, integrity=True)` 还不存在） |
| W3a | 评估集（pooling、主题 50 条人工标、含 2 字档）+ bge 单库 | 四基线并排 + CI |
| W3b | 切块库 + 混合检索 + 两库并排 | 数字 + 相对提升 + CI |
| W4 | spec-5 定稿 + 报告（第 2 章按 §1.6）+ `golden_path` | 报告只引用 tag 之后的数字 |
| 缓冲 | 不许提前用掉 | —— |

---

## 11. 风险

| 风险 | 概率 | 早期信号 | 动作 |
|---|---|---|---|
| **两库对照也超预算**（单库 59–65 min） | 中 | W3a 超两天 | 降到"一库 + 抽样查询"，并在报告里声明样本量 |
| 内核继续改，报告数字作废 | 高 | 又动 `storage/` | W2 末先 tag；之后只许加法 |
| **D1 在 bge 库上才显现，而今天没有 bge 库** | 高 | W3a 忘修 D1 | D1 排在 W1a 第一位 |
| 矩阵路径改掉 tie-break | 中 | `test_multimodel_query.py:670/856` 红 | H13 的显式排序 |
| 文档矛盾复利 | 高 | 又出现"已定/待定"重复 | 追加制 + 附录 B |
| 数据供给断（cookie 不通） | 已发生 | 退出码 2 / `10003` | 不依赖网络做判据 |

---

## 12. 给审查者的靶子

1. **四类陈述有没有混**：§4.1 的不变式有没有其实是决定或缺陷？§4.4 的缺陷有没有其实是不变式？
2. **§1.6 的 A/B 二分**：把 `depth → detail_state` 定性为"真 3NF 违反但不该修"，把另外四类定性为"3NF 管不到"——这个框架站得住吗？四个 oracle 能红吗？
3. **§7.1 的雪球表述**够不够让一次真实研究成立？"度数不可报 / 邻域清单可报但标 `censored_at: 40`"这个两分是否过严或过松？
4. **两客户平衡**：课程要的（§1.6、§7、崩溃矩阵）与研究要的（三条时间轴、溯源、拟名化）有没有一边被牺牲？
5. **六篇边界是否闭合**：有没有"两个都不管"的地带？
6. **名不副实**：还有哪些"名字承诺 > 实现交付"？

---

## 附录 A：实测读数索引（2026-10-24）

| 读数 | 值 |
|---|---|
| 实体 / 边 / 派生表 / 向量 | 210,074 / 152,601 / 37,909 / 82,719×128 |
| 原始层 | 788,410,098 B = **751.9 MiB** / 71,812 文件（profile 33,425 · answer_comments 12,252 · answer_detail 8,421 · followees 5,062 · followers 5,060 · articles/pins/answers 列表 2,531/2,531/2,530） |
| 代码 / 用例 | 63 文件 / **27,902 行** / **2,163** |
| 索引 | 19 棵 / **112.9 MiB**；`user.src_id` **190.6 B/条**（键 32 B） |
| 打分 | 128 维 **0.98 s**（实测）/ 512 维 **3.17 s**（**外推，无 512 维真库**）/ memmap+matmul **4.69 ms**（⚠️ 出处是当时的临时基准探针，**脚本未入库、H9 未实现**；按 §0 纪律 3 引用时必须带这条注） |
| 成本模型 | `1.10e-3 × 82,719 = 90.99 ms` ⇒ 与实测差 **19.4×**；错翻转点 13,383 vs 真值 ≈690 |
| answer 长度 | p50 379 / p90 2,476 / p95 **3,784** / max 105,064 |
| ≤400 字 | **74,293 / 82,719 = 89.8%**（question 100 / comment 99.5 / article 95.1 / pin 81.0 / answer **50.7**） |
| 切块（ceil，整段滑窗） | **31,947 chunk / 62.4 MiB**；切块后 **106,280** 行 / **207.5 MiB**（按单换行先切再滑窗会得 180,566，**规格必须二选一**，见 R4） |
| `contents` | 与三源表 **0 处不同**；235 段被 ≥2 owner 共用；`content_id = owner_id` 且三表 id 区间**重叠** |
| `source_pin_id` 悬空 | **1,257 / 1,274（98.7%）** |
| `comments.answer_id` | 悬空 59；**DDL 无 FK** |
| `depth × detail_state` | 0/full 32,811 · 1/list 93,030 · 2/list 467（**无一例外**） |
| 入度/出度（depth=0） | 有入边 **6,229（19.0%）**、有出边 **5,614**；`depth=1` 无入边 **51,002**，其中 **50,948 有出边** |
| 截断 | 出度=40 **1,531** / 入度=40 **1,155**；max 出 143 / 入 247 |
| `updated_at ≠ created_at` | answers 2,573/8,410（30.6%）· articles 5,692/10,791（52.7%）· questions 3,188/7,574（42.1%）· pins 1,002/19,755（5.1%） |
| `updated_at < created_at` | articles **93** |
| 零宽字符 | **357**（pins 206 / answers 71 / comments 15 / headline 60 / questions 5） |
| profile 错误体 | **614 / 33,425** |
| `state.db` | users 33,427（`found_via` 33,426 非空、`gone` 全 0、`depth` BFS 0/1/2 = 1/29,254/4,172）；tasks 236,067（pending 164,248、gone 878、`attempts` 2+3 = 16） |
| BGE-small | 加载 6.32 s；**48.1 docs/s**；**24.5% 的 answer 超 512 token 被静默截尾** |
| 应用时间跨度 | 1,378,286,866 … 1,790,861,310（2013-09-04 → **2026-10-01**） |

## 附录 B：与既有文档的取代关系

| 既有位置 | 被谁取代 / 保留 | 动作 |
|---|---|---|
| `commands` §2、§11 #1–#2、#8、#10 | spec-1 + H1/H2/H3/H5 | `supersedes` |
| `commands` §5、§5.1、§7.3、§11 #11 | spec-4 + P1–P3 | `supersedes` |
| `commands` §1、§6、§8、§11 #7、#14 | spec-3 + R7/R10 | `supersedes` |
| `commands` §4、§11.00②、§11 #3–#6 | spec-6 | `supersedes` |
| `roadmap` §4.1.2、§4.1.4、`review` §2②、`commands` §11.0 | spec-2 + R6 | `supersedes` |
| `roadmap` §4.2.1（annotation 进库） | **R13 改判为 sidecar** | `supersedes` |
| `2026-09-24-sentidb-database-identity-design.md:293`、`2026-09-25-sentidb-segmented-storage.md:61`（"混合检索不做"） | spec-5 | **收口** |
| `review` 裁决③（向量墓碑带 seq） | H3（保留并执行） | 保留 |
| charter v3 的 §1.6 / §7.1 / R15 / D4 | **全部作废**（见 §1.6 末段、§4.3-R15、§4.4） | `supersedes` |
| `2026-10-20-sentidb-commands-and-cohort.md` 全文 | 拆散后归档 | 归档 |
| 2026-10-02 的爬虫状态报告（当时记 **20,000 用户 / 36,080 文件 / 667 MB / gone 309**，该文件已不在仓库里） | **作废**：现为 33,427 / 71,812 / 751.9 MiB / 878 | 标"作废" |

## 附录 C：术语状态表

| 名字 | 状态 | 位置 |
|---|---|---|
| `EntityKey` / `as_tuple()` / `_sort_key` | 已实现 | `identity.py:233`、`multimodel.py:407` |
| 提交点（`commit.json`，`COMMIT_FORMAT=1`） | 已实现 | `multimodel.py:241` |
| `BgeEmbedding` / `embed_queries` | 已实现（mm 未用：D1） | `embedding/` |
| CLI `--embedding bge` | 已实现（8 处） | `cli.py` |
| `fully_verified` / `checked` / `projections` | **已实现** | `multimodel.py:3335-3348` |
| `COMMIT_FORMAT=2`（`.del` 进 lengths + `next_seq` + `committed_rows`） | 已裁定，待实现 | H1 |
| `_DEL v2`（`<IQ` + magic 头） | 已裁定，待实现 | H2 |
| `vector_dead.log`（`row, born, dead`） | 已裁定，待实现 | H3 |
| `versions.log`（进 `lengths`，真值） | 已裁定，待实现 | H5 |
| `AS OF`（接 seq）/ `IN WINDOW`（接应用时间）/ `HISTORY` | 已裁定，待实现 | P1 / R6 |
| `source_commit_seq`（进 `commit.json`）/ `corpus_lineage`（清单+哈希） | 已裁定，待实现 | H6 |
| `snapshot`（只 link 封存段） | 已裁定，待实现 | H15 |
| `order_contract`（导出） | 已裁定，待实现 | R8 |
| `observation`（从 `state.db.tasks` 导） | 提案 | spec-6 |
| `Scope` / `ReadContext` / `cohort` / `dataset_version` / `mseq` | 提案 | spec-4 |
| `annotation`（sidecar + `annotation_set_hash`） | 已裁定，只写条款 | R13 |
| `purge` | 已裁定，只写条款 | H18 |
| `mm-` 前缀命令 | 已裁定，待实现 | R7 |
