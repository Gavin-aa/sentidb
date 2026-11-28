# 工作区调研：完整性设计到底回答了哪一半

**日期**：2026-11-10
**性质**：只读调研。**没有改任何代码或数据**（见 §I）。
**输入**：`docs/superpowers/handoff/WHAT-IT-IS.md`、`docs/superpowers/decisions.md`、`docs/superpowers/specs/2026-10-24-sentidb-consistency.md`（spec-2）、`2026-10-24-sentidb-workspace.md`（spec-4）、`2026-10-25-sentidb-roles-and-workspace.md`（补充篇）、`2026-11-06-sentidb-workspace-members-identity.md`、`src/sentidb/`。
**没有做的事**：没跑 CLI、没跑测试、没开 `app.db`（本会话 `pwsh` 不可用，见 §I），没碰 `data/` 与 `_scratch/`。

---

## 0. 结论先行

1. **"完整性设计"是存在的，它叫"引用完整性"（referential integrity），落在 spec-2 第 9 条不变量 + 级联 K1–K6 + 例外登记表。它的口径是"读的时候报读数"——不拒绝写入、不查询补全、不显示占位。**（§A）
2. **它覆盖的对象是"总库内部"，不是"区"。** 七条声明外键全在实体之间（`answer.author_id` / `answer.question_id` / …），**`member` 表不在任何一条引用关系里**，也没有任何一处代码把成员集当成引用源或引用目标。（§A.4）
3. **所以那两个问题它一个也没有直接回答。** 作者/所属问题/父评论"不在区里"这件事，在代码里**不是一种状态**：引用指向的是总库，总库有那行，于是引用永远成立。（§B.1）
4. **读路径上，作者名仍然显示。** 区内容页/内容页的作者名走 `mm-relational --kind user --id …`，**不带 `--workspace`**，直接读总库；拿不到资料才落 `资料没入库`。（§B.1 表）
5. **但点进作者页会塌。** 作者页 P06 是按区取景的，作者不在成员集里 ⇒ 页面上说「总库里还没有这个人」，而那个人在库、有 12 条回答——这是代码里写明的已知缺陷（`user_ws.py:313`）。（§B.1）
6. **关注边根本不能被投影。** `member.kind` 在 DDL 里没有任何 CHECK，但 CLI 层在构造 `EntityKey` **之前**就把 `follow` 拒成 `USAGE`（`cli.py:5287-5291`）。所以"边被投影、它的一端不在区里"这个状态**不存在**——图查询完全不受区约束（`mm-graph` 连 `--workspace` 参数都没有）。（§B.2）
7. **"藏的是区，不是内容"这条，实现与它一致，一处冲突都没有找到。** 全部三处"藏"（`--list` 过滤 / `require_workspace_readable` 拒绝 / `--members` 要可读）藏的都是**区这个对象**；内容侧没有任何一处按成员资格拒绝或过滤。（§C.2）
8. **但"身处工作区就看不到外面"只对 6 条命令成立。** `mm-agg` / `mm-graph` / `mm-events` / `mm-timeline` / `mm-profile` / `mm-verify` **没有 `--workspace` 参数**；`mm-relational` / `mm-vector` / `mm-export` **故意不套 `current_workspace`**（只在显式给 `--workspace` 时生效）。所以"工作区"不是一个会话状态，是一个**逐命令的可选过滤器**。（§C.3）
9. **"改"在代码里只有一种含义**：`mm-corpus-update` = 去平台重抓、写进总库。**"用总库刷新工作区"没有命令、也不需要命令**——因为查询永远读当前 head，成员集只是一组键。负责人说的两件事，在代码里是"一条路径 + 它的副作用"。（§E）
10. **批准并抓取成功之后是 (b)：入库并自动投影进申请人的区**，`_join_member_and_finish` 在同一个事务里写 `done + member`（`cli.py:5669-5671`）。（§F）
11. **最需要拍板的一件事：工作区到底冻不冻。** `decisions.md:124` 已定"平时冻结，只有 update 才随总库更新"，而代码里**没有冻结机制**：读命令没有 `as_of`，成员行只有 `at_seq`，查询一律读当前 head。这一条不定，"区的历史""区的版本""上周的区和今天差在哪"全部无从谈起。（§D.2、§G.1）

---

## A. "完整性设计"到底是什么

### A.1 它在哪：四处，一个 spec + 三个实现点

| 层 | 位置 | 它做什么 |
|---|---|---|
| 规范 | `specs/2026-10-24-sentidb-consistency.md:48`（不变量 #9「引用完整性」） | 口径 = **DDL 声明 + `PRAGMA foreign_keys=ON` + 悬空清单** |
| 规范 | `consistency.md:43`（不变量 #4「级联一致」）、`consistency.md:127-152`（K1–K6） | 删用户之后不许留下引用已删实体的行；**口径只针对本次删掉的键** |
| 规范 | `consistency.md:154-173`（§4.3 例外登记表） | 允许存在"已知删失"，但必须登记进 `dangling_exception` 并双向差集互校 |
| 实现（读） | `src/sentidb/mmcmd/profile.py:619-646` `_integrity()` | 逐列数悬空，输出 `present / dangling / examples` |
| 实现（读） | `src/sentidb/referential.py:82-113` `dangling_refs()` | 关系库侧的四组读数（作者 / 孤儿评论 / 孤儿父 / 关注边两端） |
| 实现（删后自检） | `src/sentidb/cascade.py:114-134` `references_to()` | K6：删完找出仍引用已删键的行，返回清单 |
| 未实现 | `src/sentidb/appdb.py:5-7` | `dangling_exception` 表**本轮不建**，也不由 `appdb.py` 建 |

### A.2 判断口径：报读数，不是拒绝，也不是补全

这是本题最要紧的一句，逐档说清：

| 可能的口径 | 有没有 | 证据 |
|---|---|---|
| **拒绝写入**（入库时校验外键） | **总库没有；只有工作区成员那一处有** | `FK_DECLARATIONS`（`profile.py:202-210`）是一张**只被读面用**的常量表（`profile.py:718/747/798/846` 全是列展示与读数），`src/` 里**未找到**任何在写总库时校验 `author_id` / `question_id` 指向实体存在的代码。唯一的写入守卫是 `mm-ws-add` 的"主库有活行"（补充篇 §3.3） |
| **查询时补全**（把缺的引用行补进来） | **无** | 全仓未找到；`_filter_to_workspace` 只做过滤（`cli.py:4997-5009`） |
| **显示占位** | **无**（只有一处**状态列**，不是占位） | `mm-workspace --members` 的「在库里的状态」= `活` / `已删/墓碑`（`cli.py:5143`），它说的是**成员那一行**在库里还有没有活行，不是"引用的对象缺了" |
| **报读数**（数出来，不修） | **有，且是唯一口径** | `profile.py:619-646`；`cascade.py:114-134`；`referential.py:82-113` |

`verify` 明确不承担这件事，作者自己写下来了：

> 「它**不回答**数据有没有缺口 —— 全空列、悬空外键、缺向量、样本太小都不是它的判据」——`mmcmd/verify.py:225-230`

同一件事在调研文档里也记过一遍：「**EC-09 引用完整性没有任何人查**」（`specs/research/05-explore.md:175-181`）。那句话写在 `mm-profile` 的 `integrity` 段落地之前，但它指出的口径至今没变：**能发现、不修复**（`charter.md:96`）。

### A.3 它声明的外键只有七条

`profile.py:202-210`：

| # | 源 | 列 | 目标 |
|---|---|---|---|
| 1 | `answer` | `author_id` | `user` |
| 2 | `answer` | `question_id` | `question` |
| 3 | `article` | `author_id` | `user` |
| 4 | `pin` | `author_id` | `user` |
| 5 | `pin` | `source_pin_id` | `pin` |
| 6 | `comment` | `answer_id` | `answer` |
| 7 | `comment` | `author_id` | `user` |

`cascade.REFERENCES`（`cascade.py:44-46`）是同一组的子集，少 `answer.question_id` 与 `pin.source_pin_id`。

**两条口径必须一起读**：

1. **目标集合用活行的 `src_id`，不用行号空间**（`profile.py:620-623`）——"墓碑必须让目标不存在"；
2. **孤儿评论是刻意的常态**：`comments.answer_id` 73.4% 悬空（`consistency.md:149`、`cascade.py:33-35`），所以判据只对"本次删掉的键"生效，不是"全库零悬空"。

### A.4 它不覆盖"区"——三处证据

| 证据 | 说明 |
|---|---|
| `member` 表的 DDL 里 `kind` / `src_id` 都是裸 `TEXT NOT NULL`，**没有任何 `REFERENCES`**（`appdb.py:362-370`） | 成员行与语料行之间在库层面没有引用关系 |
| `FK_DECLARATIONS`（`profile.py:202-210`）里**没有一条**以 `member` 为源或以成员集为目标 | 完整性读数看不见区 |
| `cascade.REFERENCES`（`cascade.py:44-46`）与 `references_to()`（`cascade.py:114-134`）遍历的是 `store.all_rows(kind)`，**从不读 `app.db`** | 级联闭包与工作区无关 |

> **一句话**：完整性设计回答的是"**这个库内部自洽吗**"，不是"**这个投影闭合吗**"。负责人说的"我们的项目有关于完整性的设计"，如果指的是这一套，那它**不回答**那两个问题——它连"投影"这个词的语域都没进。

---

## B. 那两个问题，逐条验

### B.1 区里一条内容，它的作者 / 所属问题 / 父评论不在区里

**先给结论**：这在代码里**不是一种状态**。成员集是"哪些 `(kind, src_id)` 在区里"，它**不是**一条引用约束；引用的目标是总库，总库有那行，引用就成立。所以读路径上不会报错、不会补、不会占位——**它照常把总库那一行读出来**。

四个读面，四种实际行为：

| 读面 | 作者不在区里时**实际**发生什么 | 证据 |
|---|---|---|
| `mm-workspace --members` | **没有作者列**。它只有 4 列：`kind / src_id / 加入于 at_seq / 在库里的状态` | `cli.py:5144`（表头字面量）、`cli.py:5126-5153`（整个分支） |
| 区内容页 / 内容页的作者名 | **仍然显示**。作者名走 `Roster.author()` → `_fetch_row()` → `mm-relational --kind user --id …`，**不带 `--workspace`** ⇒ 读的是全库那一行 | `webpages/user_ws.py:552-560`、`user_ws.py:563-581`、`user_ws.py:1074-1083`（`author["name"] or "资料没入库"`） |
| 作者页 P06（从作者名点进去） | **塌**。P06 按区取景，作者不在成员集里 ⇒ 页面只能说「总库里还没有这个人」 | `webpages/user_ws.py:308-321`（作者自己写的成因）、`user_ws.py:1825-1856` |
| `mm-relational --join user:src_id:author_id` | **显示**。连接读的是全库 `user` 行；`--workspace` 过滤只打在**结果行自己**的 `(kind, src_id)` 上 | `cli.py:3636-3638`（过滤句）、`cli.py:3150-3190`（join 三段式） |
| `mm-agg --by author_id` | **完全不受区影响**——`mm-agg` 没有 `--workspace` 参数（全仓 grep 零命中）；分组键是 `author_id` 的**原始值**，不是名字 | `mmcmd/aggregate.py` 参数表 `194-220`；`aggregate.py:1374`（`authors` 集合读数） |

**"所属问题" / "父评论" 呢？** 没有任何读路径会去找它们：

- `question_id` / `answer_id` 只出现在两处：`_integrity` 的读数（`profile.py:204/208`）与 `cascade.references_to` 的 K6 自检（`cascade.py:46`）。两者都是**全库口径**，与区无关。
- 若用 `--join answer:question_id=question:src_id`，缺目标行会按**连接语义**丢掉那一行（内连接），那是 join 的行为，不是投影的行为——而且它同样不看区。

**分组统计进哪个桶？** 两个桶，取决于值：

| 情形 | 进哪个桶 | 证据 |
|---|---|---|
| `author_id` 有值（不管人在不在区里） | 按 `author_id` 分到它自己那一组 | `aggregate.py` 的维度折叠，组键 = 该列的值 |
| `author_id` 为 `None` | **「缺值组」**——`aggregate.py` 明写"进了「缺值组」，没有被丢掉" | `aggregate.py:1515-1516`、`aggregate.py:1066-1073` |

> **注意一个没实现的承诺**：`2026-11-06-sentidb-workspace-members-identity.md:72-81` 规定了 `--members` 的**八列**（第 5–8 列是 `作者 / 摘要 / 赞数 / 时间`），R1 判据是"表头逐字是八列"。**实现里没有这四列**（`cli.py:5144` 仍是四列）。所以"作者列是空？"这个问题在 CLI 上**问不出来**——那一列不存在。

### B.2 关注边：能不能被投影？

**不能，而且是硬拒，不是"投影后悬空"。**

| 层 | 行为 | 证据 |
|---|---|---|
| DDL | `member.kind TEXT NOT NULL`，**没有 CHECK、没有白名单** | `appdb.py:362-370` |
| CLI（唯一入口） | `mm-ws-add` / `mm-ws-remove` 在构造 `EntityKey` **之前**判 `kind is EntityKey.KIND.FOLLOW` ⇒ `UsageError`（3），消息点名"它既不进工作区，也不进语料" | `cli.py:5272-5292`（`_member_entity`，判定在 `5287-5291`） |
| 规范 | 「**`follow`（边）不进工作区**：没有行段、没有活行 ⇒ 「主库有活行」恒假 ⇒ `mm-ws-add follow …` 会永久转申请、每次扣配额。裁定：`mm-ws-add` 收到 `follow` ⇒ `USAGE`（3）」 | 补充篇 `roles-and-workspace.md:99` |
| 图查询 | `mm-graph` 的参数表里**没有 `--workspace`**，也没有成员集任何入口；边段只按 `--relation follow` 读 | `cli.py:7846-7877`；关系注册表 `multimodel.py:328` |

所以"边被投影但它的一端不在区里时图查询怎么处理"这个问题的答案是：**这个状态不可达**。图查询永远遍历全库边段，区对它没有任何影响——**既不过滤、也不裁边、也不报错**。

这算不算"完整性设计回答了这个问题"？**算，但方式是排除，不是投影。** 排除的理由是技术性的（边没有行段 ⇒ 写入守卫恒假），不是语义性的（"边该不该属于一个研究范围"这个问题没有被回答过）。这一条要点出来：**它把"边能不能投影"变成了"边没有活行"，用一个实现事实替代了一个设计问题。**

### B.3 写路径 / 读路径：这条界线必须说清

**结论：这套完整性设计既不覆盖"投影后引用悬空"的读路径，也不完整覆盖写路径——它是第三样东西：一个全库口径的读数。**

| 路径 | 有没有被覆盖 | 证据 |
|---|---|---|
| **写总库**（入库时校验外键） | **没有**。`FK_DECLARATIONS` 只被读面用 | `profile.py:202-210` + `718/747/798/846` |
| **写成员集**（`mm-ws-add` 时判"主库有没有"） | **有，唯一一处写守卫**。但它判的是"主库有活行"，**不是**"它的作者也在主库" | 补充篇 `roles-and-workspace.md:92-99`；实现 `cli.py:5368-5425` |
| **删语料**（K6 删后自检） | **有**，但口径限于"本次删掉的键" | `cascade.py:114-134`、`consistency.md:138` |
| **读（投影之后）** | **没有**。没有任何一处把"引用的对象是否也在成员集里"当条件 | 全仓未找到；`_filter_to_workspace` 只看行自己（`cli.py:5005`） |

**为什么这个区别要紧**：写路径的守卫保证"你加进来的东西在库里存在"；读路径的缺口是"你加进来的东西，它的邻居可能不在你眼前"。**后者不是前者的加强版，是另一个命题。** 项目今天只做了前者（而且还只做了一半——只对成员集做，不对总库做）。

---

## C. "藏的是区，不是内容"——和实现一致吗？

### C.1 先立标尺：文档自己怎么说的

| 出处 | 原话 |
|---|---|
| `roles-and-workspace.md:36-37` | 「**个人工作区是取景，不是保密。** 普通用户对主工作区只读 ⇒ 他本就能读全库。所以 **P11 保护的是"工作区这个对象"**（名字 / 成员集 / 规模），**不是数据可达性**。」 |
| `specs/2026-10-24-sentidb-workspace.md:67` | 「主工作区 = **取景的全集**，**不是保密边界**……个人工作区的唯一作用是**把范围缩小**，不是"把数据藏起来"。」 |
| `roles-and-workspace.md:330` | 「明确不做：**行级保密**（主工作区对 user 全见）」 |
| `WHAT-IT-IS.md:94` | 「同一个库，不同的人可以只看到自己区里的那批内容。私有区对非成员不可见，公开区所有人可见。」← **这一句是全部文档里最容易被读成"内容隔离"的一句**，权威读法是前两条 |

### C.2 逐处查"内容也被藏"的候选

| 候选 | 藏的是什么 | 判定 | 证据 |
|---|---|---|---|
| `mm-workspace --list` 不列别人的 `private` | **区对象** | ✓ 一致 | `appdb.py:1897-1913`（`WHERE owner = ? OR visibility = shared`） |
| `require_workspace_readable` 对别人的 `private` 区 ⇒ `USAGE`(3) | **区对象**（拒绝，不是空集） | ✓ 一致 | `appdb.py:1740-1762` |
| `mm-workspace --members` 要"可读" | **区对象** | ✓ 一致 | `cli.py:5129-5131` |
| `mm-workspace --all`（仅 admin） | 不藏任何东西 | ✓ 一致（admin 是管理者） | `appdb.py:1916-1937`；CLI 分支 `cli.py:5107-5124` |
| `--workspace` 过滤（`mm-query`/`mm-hybrid`/`mm-relational`/`mm-vector`/`mm-export`） | **内容**——但藏的是"用户自己选的那撮之外"，是取景 | ✓ 一致（这正是定义要的"进了地图就看不到外面"） | `cli.py:4997-5009`、`2256`、`3757`、`3636-3638`、`4018-4023`、`exports.py:376` |
| `mm-status --workspace` 的「在区」列 | 不藏 | ✓ | `cli.py:2544-2549` |
| `mm-status` 的「还在这些区」列 | 只列**能枚举**的区（别人的 private 区不出现）⇒ 藏的是区 | ✓ 一致 | `cli.py:2477-2486` |
| Web 层 | **不算数**——所有页面走 CLI，没有一处自己判权限 | ✓ 一致（项目纪律） | `webpages/` 下 grep `require_workspace_readable` **零命中** |

**结论：一处冲突都没有找到。没有任何地方实现"非成员看不到区里的内容"。** 内容侧只有一种"看不到"：用户自己选了工作区，过滤把他筛掉了。

### C.3 但有三处必须记下来

**① "身处工作区"不是一个会话状态，是一个逐命令的可选参数。**

| 命令 | 默认套 `current_workspace` 吗 | 有 `--workspace` 吗 | 证据 |
|---|---|---|---|
| `mm-query` / `mm-hybrid` | **是** | 有 | `cli.py:4961-4994`（`_effective_workspace` 的唯一调用者之一）、`2256`、`3757` |
| `mm-relational` | **否（故意）** | 有 | `cli.py:3632-3635`「不给 `--workspace` ⇒ **全库**（不套用 `current_workspace`）」 |
| `mm-vector` | **否（故意）** | 有 | `cli.py:3989-3992`、`4018-4023` |
| `mm-export` | 否（`--kind` 源不套；`--from-query` 源套） | 有 | `mmcmd/exports.py:1044-1046` |
| `mm-explain` | 否 | 有 | `mmcmd/explain.py:98`、`241-249` |
| `mm-status` | **否**（不给就那一格不出现） | 有 | `cli.py:2544-2545` |
| **`mm-agg`** | **参数不存在** | **无** | `mmcmd/aggregate.py:194-220` |
| **`mm-graph`** | **参数不存在** | **无** | `cli.py:7846-7877` |
| **`mm-events` / `mm-timeline`** | **参数不存在** | **无** | `mmcmd/events.py:160`、`202` |
| **`mm-profile`** | **参数不存在**（且它自己声明完整性等读数是全库口径） | **无** | `mmcmd/profile.py:1531` |

所以"既然身处工作区，我们就不应该还看得到外面状态"这条，**今天在 6 条读命令上不成立**，而且是**故意**不成立的（`mm-relational` / `mm-vector` 的 docstring 都写了理由：套用当前区会让"全库最像的 10 条"静默变成别的东西）。

**② 名次预算在过滤之前**（D-54）。区里有 5 个成员，向量检索 top-10 里一个都没有 ⇒ 返回 0 条，而区里明明有内容。这不是"藏内容"，但它会让用户以为"区里没有"。（`cli.py:4976-4979`、`mmcmd/exports.py:108`）

**③ 拒绝 vs 空集本身是存在性 oracle**——项目自己承认了（`roles-and-workspace.md:37`）。这与"取景不是保密"自洽，不构成冲突。

---

## D. 成员表到底记了什么

### D.1 实际列与语义

`appdb.py:362-370`（DDL 与 spec 逐字一致，`appdb.py:331-337` 声明"除 `IF NOT EXISTS` 外逐字照出处"）：

```sql
CREATE TABLE IF NOT EXISTS member(
  ws_id  TEXT NOT NULL,
  kind   TEXT NOT NULL,          -- ← 无 CHECK、无白名单
  src_id TEXT NOT NULL,
  op     TEXT NOT NULL CHECK (op IN ('add','remove')),
  at_seq INTEGER NOT NULL,       -- ← 写入那一刻的 store.head
  m_id   INTEGER PRIMARY KEY AUTOINCREMENT,
  UNIQUE (ws_id, kind, src_id, at_seq)   -- ← 不含 op（故意的）
);
```

| 问题 | 答案 | 证据 |
|---|---|---|
| **允许的 kind 集合** | **库层面：任意 TEXT**。CLI 层面：`EntityKey` 认的 6 个实体 kind，`follow` 被显式拒 | `appdb.py:364`（无 CHECK）；`cli.py:5287-5291`（follow 拒） |
| **记了"加入时的提交序号"吗** | **记了**，`at_seq` = 写入那一刻读到的 `head`（审批路径是提交后的 head，故 `at_seq >= request.seq`） | `appdb.py:2138-2141`、`2145-2153`；补充篇 §3.2 |
| **记了"加入者"吗** | **没有**。没有任何列。想追只能查 `audit`，而项目**明令不许从审计反推** | `appdb.py:362-370`（六列里没有）；`webpages/user_ws.py:1433`「**不显示添加人**（数据里没有）」；`specs/frontend/07-user-workspace.md:532`（V05-6：`[data-added-by]` 与「谁加的」各 0 命中） |
| **"移出"是物理删除还是墓碑** | **两种都有，别混**：<br>① 移出 = 追加/覆盖一行 `op='remove'`（**状态行，保留**）<br>② 删区 = **物理 `DELETE`** 全部成员行 | ① `appdb.py:2181-2184`<br>② `appdb.py:2435`（`DELETE FROM member WHERE ws_id IN (…)`） |
| **同一 head 内 add→remove 会怎样** | **就地覆盖**，`ON CONFLICT … DO UPDATE SET op` ⇒ "曾经加过"这件事消失 | `appdb.py:2181-2184`；补充篇 §3.1 第 2 条（`roles-and-workspace.md:78-80`）承认这是故意的 |

### D.2 工作区本身有没有版本 / 历史？

**答不了"我上周的区和今天差在哪"。** 四道墙：

| 墙 | 事实 | 证据 |
|---|---|---|
| 1 | `workspace` 表只有 `created_at`，**没有 `updated_at`、没有版本号、没有 revision** | `appdb.py:351-360` |
| 2 | 成员集是**状态表**，不是事件流；同一 `at_seq` 内就地覆盖（见 D.1 最后一行） | `appdb.py:2181-2184`；`roles-and-workspace.md:72-80` |
| 3 | **读口没有 `as_of`**：`workspace_members(conn, ws_id)` 只收 `ws_id`，折叠的是**全部行** | `appdb.py:2006-2047`（签名在 `2006-2007`，折叠在 `2041-2047`） |
| 4 | 删区是**物理删除**，历史一起没 | `appdb.py:2414-2441`、`2435` |

**但有半件已经在了**：`_member_last_op(conn, ws_id, kind, src_id, *, as_of)` **收 `as_of`**（`appdb.py:2083-2096`），它按 `at_seq <= as_of` 折叠。也就是说**数据模型留了这个口**，只是**没有任何读命令用它**——它唯一的调用点是 `set_member` 判幂等（`appdb.py:2165`）。

**还剩下什么**：`audit` 里有 `mm-workspace --create / --rename / --delete / --share / --unshare` 的行，`note` 里写了 `ws_id` 与 visibility 的前后值（`cli.py:5199-5200`、`5225-5226`、`5238-5239`、`5256-5258`）。**所以"区对象本身的变化"有流水，"成员集的变化"只有状态。** 另外 `--select` **不写审计**（`cli.py:5208-5217` 整段没有 `_audit`）。

---

## E. "改"在代码里有几种含义

### E.1 两件事，逐个查

| | (a) 去平台**重新抓取**并写进总库 | (b) 用**总库当前内容刷新**工作区的投影状态 |
|---|---|---|
| **命令** | `mm-corpus-update <kind> <src_id>`（`cli.py:7612`；handler `cli.py:6092-6099` → `_corpus_write(mode="update")`） | **不存在**。全仓 grep `ws-update` / `workspace.*update` 零命中 |
| **权限** | **仅 admin**（`_require_admin` 排在开库之前，`cli.py:5997`） | — |
| **抓取平台吗** | 是，`corpus._fetch_raw` + `corpus.ingest_raw`（`cli.py:6007-6009`） | 否 |
| **消耗配额吗** | **不扣 `used_cmds`**（"那两条命令没有申请"）；**只把 raw 字节记到执行者名下**（只入账、不拒绝） | — |
| **走审批吗** | **不走**。审批是 `mm-request --approve` 的事 | — |
| **写审计吗** | **写**，`cmd="mm-corpus-update"`，`seq` = 本次提交后的 head，`affected_rows=1` | — |
| **写 `member` 吗** | **一行不动** | — |
| 证据 | `cli.py:5948-6040`（配额口径 `5962-5967`；字节账 + 审计 `6017-6023`；输出 `6034-6036`） | — |

### E.2 答案：一种含义，两件事是"一条路径 + 它的副作用"

代码里**只有 (a) 这条路径**。(b) 不需要存在，因为：

> 「**"改"没有流程**：admin 调 `mm-corpus-update` 后，`member` 一行不动，**查询自动取新版**。」——补充篇 `roles-and-workspace.md:275`

实现原话同义：

> 「已再观测：…（新版本 seq=…；**member 一行未动**——查询自动取新版…）」——`cli.py:6034-6036`

**所以负责人说的两件事，在代码里是同一件事的两个视角**：(a) 是动作，(b) 是结果。**"刷新工作区"不是一个操作，是一个推论**——因为成员集只存键，不存内容。

### E.3 但这带出一个和已定结论的正面冲突

| 出处 | 说 |
|---|---|
| `decisions.md:124`（已定 #6） | 「工作区**平时冻结**，只有 update 命令才随总库更新」 |
| 实现 | **没有冻结机制**。读命令没有 `as_of`（`cli.py` 里 `as_of` 只出现在 `mm-history` / `mm-version`，`2378` / `2623`），成员行只存 `at_seq`（不参与取数），`mm-relational` / `mm-query` / `mm-vector` 一律读当前 `head` |

**换句话说：今天的工作区是"活的"，不是"冻结的"。** 库里加了一条内容、改了某个人的粉丝数，任何区里的下一次查询立刻看到新值。`at_seq` 只记"这个键是什么时候进区的"，**不钉住内容版本**。

这不是实现漏了，是设计上根本没定"冻结"的载体：**冻结需要"区有自己的 `corpus_seq`"**，而 `member.at_seq` 是**逐键**的、且语义是"加入时刻"而不是"取景时刻"。两者不能互相替代。

---

## F. 申请批准之后，东西去哪了

### F.1 答案：(b) 入库并**自动投影**进申请人的区

流程 C 的五步（补充篇 `roles-and-workspace.md:264-269`）与实现一一对上：

| 步 | 规范 | 实现 | 证据 |
|---|---|---|---|
| 1 | 区不在了 ⇒ `rejected` + `note`，**不抓取** | 同 | `cli.py:5747-5758` |
| 2 | `seq` 已有（`approved` 中间态）⇒ **可续跑**，不重抓、不重扣 | 同，且 `seq` 越界 fail-closed | `cli.py:5765-5788` |
| 3 | 主库已有 ⇒ 直接 `done` + 自动加入（**不抓取**） | 同（P9） | `cli.py:5789-5792` |
| 4 | `approved` → `_fetch_raw` → 提交入库（`seq` = 这一次）→ **提交之后**读 head → 写成员行 + `done`（同一事务） | 同 | `cli.py:5793-5825`（抓取 `5802-5803`、提交后重读 head `5823`） |
| 5 | 失败 ⇒ `failed` + `note`，**不写语料** | 同（且区分"语料已提交 / 零字节变动"） | `cli.py:5804-5811`、`_corpus_ingest_failure_note` `5942-5945` |

**落点那一句就是答案**：

```python
appdb.finish_request(conn, rid, admin_id, seq=seq)
appdb.set_member(conn, str(request_row["ws_id"]), str(request_row["kind"]),
                 str(request_row["src_id"]), appdb.MEMBER_ADD,
                 at_seq=head, store_head=head, store_id=store_id)
```
——`cli.py:5668-5671`（`_join_member_and_finish`，`cli.py:5634-5692`）

**`done + member` 在同一个事务里**，且 `at_seq = head`（提交之后读到的那个），所以判据是 `at_seq >= request.seq` 而不是等号（`cli.py:5638-5642`、补充篇 §3.2）。

### F.2 三个必须一起看的边界

1. **区被删了 ⇒ 不抓取**：申请置 `rejected`，note 里写"工作区不存在"（`cli.py:5748-5758`）。
2. **主库已有 ⇒ 不抓取、但仍然自动投影**：`seq` 保持 `NULL`（`cli.py:5789-5792`）。
3. **写成员行失败 ⇒ 整段回滚 + 置 `failed`**，不留半条成员行；但 `seq` 与字节账**保留**（前一笔已提交），重跑 `mm-ws-add` 走流程 A 补成员（`cli.py:5650-5651`、`5680-5689`）。

---

## G. 我的判断：工作区还有哪些东西没定 / 没实现

**只列能用证据支撑的。**

### G.1 未定（有冲突或根本没有裁定）

| # | 事项 | 现状 | 证据 |
|---|---|---|---|
| 1 | **冻不冻** | `decisions.md:124` 已定"平时冻结，只有 update 才随总库更新"，**代码里没有冻结机制**，也没有载体（成员行只有逐键的 `at_seq`，读命令没有 `as_of`） | §E.3 |
| 2 | **区里"缺邻居"的读路径口径** | **未定**：没有 spec、没有实现。今天的行为是"作者名照读总库、作者页塌、分组不分桶"——**三处各不相同，且没有一处是裁定过的** | §B.1 表 |
| 3 | **一个实体能同时在几个区** | **没有上限，也没有人问过**。只找到两条上限：每区 ≤ 1,000 key（`appdb.py:60`、`2171-2177`）、每人 ≤ 20 区（`appdb.py:61`、`1806-1813`） | `appdb.py:60-61`；`member` 主键只约束 `(ws_id, kind, src_id, at_seq)`，跨区不互斥（`appdb.py:369`） |
| 4 | **"共享"的粒度** | `visibility` 是二值 `private` / `shared`，**没有按人授权**。`shared` 的实际含义 = **所有登录用户可只读** | `appdb.py:354-355`；`webpages/collab.py:2065-2066`（"共享（所有登录的人可只读）"） |
| 5 | **删区的用户可见代价** | 已实现，但**会静默重置别人的当前区指针**（文档自己登记为"本 Task 如实登记的代价"） | `appdb.py:2414-2431`（`2425-2429` 是那段承认）、`2469-2472` |
| 6 | **成员集的加法上限之外，`at_seq` 是否该被读面用** | `_member_last_op` 收 `as_of`，但**没有任何读命令用它** | `appdb.py:2083-2096`（唯一调用点 `2165`） |

### G.2 已定但没实现

| # | 事项 | 状态 | 证据 |
|---|---|---|---|
| 7 | **`--members` 的八列**（作者 / 摘要 / 赞数 / 时间） | spec 已定、R1 判据逐字规定八列；**实现仍是四列** | `specs/2026-11-06-...-members-identity.md:72-81` vs `cli.py:5144` |
| 8 | **`dangling_exception` 例外登记表** | spec 给了 DDL 与互校规则；**本轮不建** | `consistency.md:154-173` vs `appdb.py:5-7` |
| 9 | **工作区的版本 / 历史** | 数据模型留了口（`as_of`），**读面没有**；`workspace` 无 `updated_at` | §D.2 |
| 10 | **`--select` 的审计** | 其余五个模式都写 `audit`，`--select` 不写 | `cli.py:5208-5217`（对照 `5199` / `5225` / `5238` / `5256`） |

### G.3 已定且已实现（供对照，免得把"没做"和"不做"混起来）

| 事项 | 裁定 | 证据 |
|---|---|---|
| **别人能不能往我的区里加东西** | **不能**。`mm-ws-add` / `mm-ws-remove` 要 `require_workspace_owner`，**admin 也不能替别人加/移** | `cli.py:5302-5314`；`appdb.py:1706-1721`；补充篇 `roles-and-workspace.md:329`（"给别人的 shared 区写权限"= 明确不做） |
| **admin 对别人的区** | **能删、不能改** | `appdb.py:1723-1738` |
| **区的删除** | 已实现：删 `member` + `workspace` + 指向它的 `current_workspace` + 把未决申请置 `rejected` | `appdb.py:1881-1895`、`2396-2411`、`2414-2441` |
| **私有 ↔ 公开转换** | 已实现（`--share` / `--unshare`），仅 owner | `appdb.py:1863-1879`；`cli.py:5245-5264` |
| **`follow` 能不能被投影** | **不能**，`USAGE`(3) | `cli.py:5287-5291`；补充篇 §3.3 |
| **区的所有权转移** | **没有命令**（`owner` 只在 `create` 时写，全仓无 `UPDATE workspace SET owner`） | 全仓 grep `SET owner` / `transfer` **零命中**；`appdb.py:1824` 是唯一写 `owner` 的 INSERT |

---

## H. 我最想让负责人拍板的一件事

**工作区到底冻不冻——以及"冻结"的载体是什么。**

理由不是"实现没做"，而是**三条已定结论现在互相打架，且它们都指向同一个没定的东西**：

1. `decisions.md:124` 说"平时冻结，只有 update 才随总库更新"；
2. `roles-and-workspace.md:275` 说"'改'没有流程……查询自动取新版"；
3. 代码按 2 实现（§E.3），于是 1 是空的。

而且这一条不定，后面三件事全悬着：

- **"我上周的区和今天差在哪"** —— 要冻结才有"上周的区"这个概念（§D.2）；
- **"区里一条内容的作者不在区里怎么办"** —— 冻结之后这个问题才有意义：如果区钉在 `seq=7`，作者那一行在 `seq=7` 存不存在是一个**确定的**事实，可以定口径（拒绝？占位？补全？）；不冻结的话它永远是一个"当前恰好如此"的偶然（§B.1）；
- **`member.at_seq` 的语义** —— 现在它同时被当成"加入时刻"和（潜在的）"取景时刻"，而这两个数**必然不同**：加入时刻是逐键的，取景时刻是区级的。要么给区加一个 `corpus_seq`，要么承认 `at_seq` 只记加入时刻、永远不做取景。

**建议的拍板问法（三选一，互斥）**：

| 选项 | 含义 | 代价 |
|---|---|---|
| **A. 不冻结**（承认现在是活的） | 改 `decisions.md:124`；"区的历史"不做；作者缺失的口径按"读总库"定死 | 最省；但"可复现的研究范围"这个卖点没了 |
| **B. 冻结在成员集**（区级 `corpus_seq` = 最近一次 update 时的 head） | 新增一条命令（`mm-ws-update` 之类）与一列；读面全部要接 `as_of` | 中；会与"查询自动取新版"（§E.2）正面冲突，`--workspace` 的五条命令都要改 |
| **C. 冻结在制品层**（区不冻结，导出时钉 `head`） | 与 D-01 的 `Result.manifest.head` 同一条路；`mm-export --workspace` 已经写了 `workspace` 字段（`exports.py:1102`） | 小；但"区里的查询"仍然不冻结 |

---

## I. 只读声明

- **改了 0 个字节的代码，动了 0 条数据。** 本文是本轮唯一写出的文件。
- 本会话 `pwsh` **不可用**：对工作区执行时返回 `SetNamedSecurityInfoW failed (Win32 5): grantWrite(D:\thinking\数据库)`（与上一份同类调研 `2026-11-10-cli-surface-survey.md:502` 遇到的同一条）。所以**没有跑过 `--help`、没有跑过 `python -m sentidb.cli`、没有开过 `app.db`**。所有结论来自 `add_parser` / `add_argument` / handler / DDL / docstring 的静态阅读。
- 这意味着本文里没有一条"运行时实测"。凡是需要实测才能定的（例如某个区在真库上的成员数），本文一律不给数。
- 没有碰 `_scratch/`、`data/`、`app.db`、`build/`。

**明确"未找到"的七项**（都是否定性结论，供质疑）：

| 找什么 | 结果 |
|---|---|
| 任何"用总库刷新工作区"的命令（`ws-update` / `workspace update` / 冻结） | **未找到**（全仓 grep 零命中） |
| 任何读命令上的 `as_of`（除 `mm-history --as-of` / `mm-version --at`） | **未找到** |
| 任何按"成员资格"拒绝或过滤**内容**的代码 | **未找到**（`_filter_to_workspace` 只按用户选定的区过滤，不是按归属判权限） |
| 任何在**写总库**时校验外键的代码 | **未找到**（`FK_DECLARATIONS` 只被读面用） |
| `member` 表上的 `kind` CHECK / 白名单 | **未找到**（`appdb.py:364` 是裸 `TEXT NOT NULL`） |
| 工作区的所有权转移 | **未找到**（无 `UPDATE workspace SET owner`） |
| 工作区/成员的版本号或 `updated_at` | **未找到**（`workspace` 只有 `created_at`） |

---

## 附录：本文引用的关键位置

| 结论 | 位置 |
|---|---|
| 引用完整性不变量（口径 = 声明 + PRAGMA + 悬空清单） | `specs/2026-10-24-sentidb-consistency.md:48` |
| 级联 K1–K6 / 只针对本次删掉的键 | `consistency.md:43, 127-152, 138` |
| 例外登记表 `dangling_exception`（未建） | `consistency.md:154-173`；`src/sentidb/appdb.py:5-7` |
| 七条声明外键 | `src/sentidb/mmcmd/profile.py:202-210` |
| 完整性读数（只报不修） | `src/sentidb/mmcmd/profile.py:619-646, 213-217, 1440-1447` |
| `verify` 不回答数据缺口 | `src/sentidb/mmcmd/verify.py:225-230` |
| K6 自检 `references_to` | `src/sentidb/cascade.py:33-35, 114-134` |
| 关系库侧四组悬空读数 | `src/sentidb/referential.py:82-113` |
| `--members` 只有四列 | `src/sentidb/cli.py:5144, 5126-5153` |
| 八列 spec（未实现） | `specs/2026-11-06-sentidb-workspace-members-identity.md:72-81` |
| 作者名读总库（不带 `--workspace`） | `src/sentidb/webpages/user_ws.py:552-560, 563-581, 1074-1083` |
| 作者页塌（作者不在区里） | `src/sentidb/webpages/user_ws.py:308-321, 1825-1856` |
| 缺值组 | `src/sentidb/mmcmd/aggregate.py:1515-1516, 1066-1073` |
| `follow` ⇒ `USAGE`(3) | `src/sentidb/cli.py:5272-5292`（判定 `5287-5291`） |
| "边不进工作区"裁定 | `specs/2026-10-25-sentidb-roles-and-workspace.md:99` |
| `mm-graph` 无 `--workspace` | `src/sentidb/cli.py:7846-7877` |
| "取景不是保密" | `roles-and-workspace.md:36-37`；`specs/2026-10-24-sentidb-workspace.md:67` |
| 区的对象级隐藏（`--list` / 可读性 / `--all`） | `src/sentidb/appdb.py:1740-1762, 1897-1937` |
| 内容过滤（只按用户选的区） | `src/sentidb/cli.py:4997-5009, 2256, 3636-3638, 3757, 4018-4023`；`mmcmd/exports.py:376, 1044-1046` |
| 逐命令不套 `current_workspace` | `src/sentidb/cli.py:3632-3635, 3989-3992`；`mmcmd/explain.py:98` |
| `member` DDL（六列、无 kind CHECK） | `src/sentidb/appdb.py:362-370` |
| `workspace` DDL（无 `updated_at`） | `src/sentidb/appdb.py:351-360` |
| 成员集读口无 `as_of` | `src/sentidb/appdb.py:2006-2047` |
| `_member_last_op` 收 `as_of`（只用于写入判幂等） | `src/sentidb/appdb.py:2083-2096, 2165` |
| 同 head 就地覆盖 op | `src/sentidb/appdb.py:2181-2184`；`roles-and-workspace.md:78-80` |
| 删区 = 物理删成员行 | `src/sentidb/appdb.py:1881-1895, 2414-2441`（`2435`） |
| `mm-corpus-update` = 再观测（不扣命令、只记字节、写审计） | `src/sentidb/cli.py:6092-6099, 5948-6040`（`5962-5967`, `6017-6023`） |
| "改"没有流程 / 查询自动取新版 | `roles-and-workspace.md:275`；`cli.py:6034-6036` |
| "平时冻结"（与实现冲突） | `decisions.md:124` |
| 审批后自动投影 | `src/sentidb/cli.py:5634-5692`（`5668-5671`）, `5707-5827` |
| 流程 C 五步 | `roles-and-workspace.md:264-269`；`specs/2026-10-24-sentidb-workspace.md:251` |
| 仅 owner 能加/移（admin 也不行） | `src/sentidb/cli.py:5302-5314`；`src/sentidb/appdb.py:1706-1721` |
| admin 能删不能改 | `src/sentidb/appdb.py:1723-1738` |
| 规模上限 1000 / 20 | `src/sentidb/appdb.py:60-61, 1806-1813, 2171-2177` |
| `shared` = 所有登录用户可只读 | `src/sentidb/webpages/collab.py:2065-2066` |
| 不显示添加人 / 不从审计反推 | `src/sentidb/webpages/user_ws.py:1433`；`specs/frontend/07-user-workspace.md:532` |
| 删区会重置别人的指针（已知代价） | `src/sentidb/appdb.py:2414-2431, 2469-2472` |
