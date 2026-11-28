# 命令面调研：它是不是一个代数

**日期**：2026-11-10
**性质**：只读调研 + 架构分析。**没有改任何代码或数据**（见 §I）。
**输入**：`docs/superpowers/handoff/WHAT-IT-IS.md`、`docs/superpowers/specs/2026-10-24-sentidb-commands.md` + `src/sentidb/` 源码。
**没有做的事**：没跑 CLI（本次会话语义下 `pwsh` 不可用，见 §I），没跑测试，没碰 `_scratch/` 与真库。

---

## 0. 结论先行

1. **它不是功能清单，但它也不是代数。它是四层：8 个算子 + 7 个视图 + 2 条制品（+ 5 条运维 / 13 条治理），共用一个平铺的 argv 命名空间。** 35 条 `mm-*` 不是一台机器（§A.0）。**doc 族 17 条是旧版本的迁移工具，按你的指示不参与任何计数与判断。**
2. **返回形状有 10 种**，其中 5 种是"一片东西"（T1–T5），5 种不是（V1–V3 / A1 / W1）。**5 种数据形状之间，互喂能力是 0**（§B）。
3. **闭包断在"没有任何命令接受一个键集作为输入"，第二处断在"两种标识空间之间只有单值解析器"。** 断点不在类型上（§B.2、§C）。
4. **命名在项目里是存在的，但放错了地方**：`workspace` 是一个可跨命令引用的具名 key 集，但它是治理对象（写路径 + 配额 + 审计），不是语言对象（不能 `view = query`）（§C.2、§G 反驳 3）。
5. **查询语言已经存在，而且它是两门语言**（`Query` / `RelationalStatement`），**不能嵌套、不能 group by、不能跨三种模式**；它的结果形状与其余命令**不是同一个东西**，只是恰好共用渲染（§D）。
6. **没有统一的结果头。** "几条"人人报，"扫了多少行 / 用了哪个索引"只有 `mm-relational` 报，"算在第几次提交上"**默认不报**（§F）。最硬的证据：**项目自己的网页要拿 CLI 的结果，只能正则解析人类表格**（`webpages/time_ops.py:355`）。
7. **六条打分（只对 15 条读面）**：闭包 ✗ / 命名 弱 / 位置统一 ✗（且不适用）/ 文本性 ✓ / 声明式+优化器 ✓（且过量）/ 局部错误 ✓（有一处退化）（§G）。
8. **我反驳你的五点**，最重的两条：**（a）"五十多条"这个基数里只有 35 条是 `mm-*`，而这 35 条里只有 15 条读面、8 条算子候选——被问"是不是代数"的是那 8 条；（b）"闭包"在这套架构里不是类型问题，是 I/O 契约问题——你的框架默认了一个进程内表达式语言，而这个项目的单位是"一次进程调用"。**（§G）
9. **推荐方案 B（结果即制品）**：它让三种模式收敛到同一个上类型，且不必重写语言。**A 不闭合；C 能闭合但性价比低**（§H）。
10. **"其实不需要闭包"只对一半成立**：六个研究面各自一条命令确实成立；但你点名的两条研究需求各需 2–3 步，而那 3 步今天一步都不通。**而且项目对"不可组合"的历史回应是"再加命令"——`mm-*` 在几天里从 24 涨到 31 再涨到 35，待拼的步数一步没少。**（§H.4）

---

## A. 命令清单

### A.0 先修一个前提：35 条 `mm-*` 里有四层不同的机器

**按你的指示，`doc` 族 17 条（`--data-dir`）是旧版本的迁移工具，本文不列、不计、不评。** 但要说清一件事：`cli.py` 里它们与 `mm-*` 住在同一个 `add_subparsers` 下（`cli.py:6709`），所以 `--help` 打出来的是一张 52 条的单子——**这就是"五十多条命令"这个印象的来源，其中 17 条是死的。**

`mm-*` 实测 **35 条**：`cli.py:6715` 先调 `mmcmd.register_all(sub)` 注册 11 条（`mmcmd/__init__.py:38-49`），然后 `cli.py:7143`–`7967` 注册 24 条。

| 层 | 条数 | 库域 | 性质 | 该不该进"代数"的讨论 |
|---|---|---|---|---|
| **读面** | 15 | `--store` | 取数 / 分析 / 视图 | **该**（核心） |
| **制品面** | 2 | `--store` | 导出 / 出处 | **该**（边界类型） |
| **运维面** | 5 | `--store` | 入库 / 体检 / 重建 / 回收 / 备份 | 弱相关 |
| **治理面** | 13 | `--app-db`（部分兼 `--store`） | 账号 / 区 / 申请 / 语料写 / 审计 / 配额 / 阈值 | **不该**（操作 `app.db`，不吐"一片东西"） |

合计 15 + 2 + 5 + 13 = **35** ✓。

> **文档里的 `mm-*` 计数有三个版本，每个都是旧的**：缺口盘点记 `41 = 17 + 24`（`2026-11-07-sentidb-doc-to-mm-command-gaps.md:25`，即 24 条 mm）；研究总纲记 `48 条（31 条 mm-*）`（`specs/research/00-brief.md:38`）；实测 35。**一份清单需要被反复重数，一个代数不需要**——这是 §H.4 那条诊断的第一个证据。

下面 A.1 全列 35 条 `mm-*`。

### A.1 全部 `mm-*`（35 条）

注册位置列给 `文件:行号`；"形状"用 §B 的编号。

| # | 命令 | 注册 | 关键参数 | 返回形状 |
|---|---|---|---|---|
| 1 | `mm-import` | `mmcmd/imports.py:111` | `--store --from-raw --from-jsonl --embedding --seal --json` | **W1** 回执（`{head, counts…}`，`imports.py:488`） |
| 2 | `mm-verify` | `mmcmd/verify.py:58` | `--store --kind --src_id --strict --json` | **V1** 三块读数 + 结论（`"head"` 在 `verify.py:149`） |
| 3 | `mm-rebuild` | `mmcmd/rebuild.py:46` | `--store --dry-run --json` | **W1**（`head_before/after`，`rebuild.py:100,165`） |
| 4 | `mm-compact` | `mmcmd/compact.py:270` | `--store --dry-run --json` | **V1**（`{head, bytes…}`，`compact.py:184`） |
| 5 | `mm-events` | `mmcmd/events.py:160` | `--store --kind --similarity --since --until --limit --json` | **T5** 簇表（成员数/跨度/代表 id） |
| 6 | `mm-timeline` | `mmcmd/events.py:202` | `--store --kind --since --until --bucket day\|week --limit --json` | **T5** 的按桶投影 |
| 7 | `mm-explain` | `mmcmd/explain.py:85` | `--store --similar \| --vector --kind --workspace --run --json` | **V3** 计划（`"head"` 在 `explain.py:259`） |
| 8 | `mm-export` | `mmcmd/exports.py:1144` | `--store --out --kind \| --from-query FILE \| --from-ids FILE --format --columns --vectors --at --limit --offset --workspace --embedding` | **A1** 三件套 + `.mmq`（`exports.py:36-39`） |
| 9 | `mm-agg` | `mmcmd/aggregate.py:175` | `--store --kind --since --until --by --measure --top --json`（**没有 `--where`**，`aggregate.py:64`） | **T4** 分组表 |
| 10 | `mm-profile` | `mmcmd/profile.py:1561` | `--store --kind --json` | **V1** 四段（覆盖/时间/可问性/缺口） |
| 11 | `mm-repro` | `mmcmd/repro.py:125` | `--stamp FILE \| --check FILE --store --command --statement --argv --embedding-side --score-digits --json` | **A1** 档案 / 三档结论 |
| 12 | `mm-query` | `cli.py:7143` | `--store --workspace --embedding --file --verify` + 位置语句 | **T1** 或 **T2**（取决于语句形状） |
| 13 | `mm-hybrid` | `cli.py:7175` | `--store --workspace --follower --min-voteup --query -k --order --embedding --verify --explain` | **T2**（`HybridResult`） |
| 14 | `mm-history` | `cli.py:7223` | `kind src_id --store --as-of --json` | **V2** 版本序列 |
| 15 | `mm-status` | `cli.py:7254` | `--store --kind --src_id(可重复) --workspace --json` | **T3** 键 + 状态列（`{"items":[…]}`） |
| 16 | `mm-version` | `cli.py:7280` | `--store --kind --src_id --at --json` | **V2** 单版列值 + diff |
| 17 | `mm-info` | `cli.py:7313` | `--store --app-db` | **V1** 8 行读数 |
| 18 | `mm-account` | `cli.py:7338` | `--app-db --init/--add/--list/--status/--remove/--role/--password` | **W1** |
| 19 | `mm-login` | `cli.py:7382` | `name --store --app-db --password` | **W1** |
| 20 | `mm-logout` | `cli.py:7405` | `--app-db --principal` | **W1** |
| 21 | `mm-workspace` | `cli.py:7429` | `--store --app-db --list/--all/--members/--create/--select/--rename/--delete/--share/--unshare` | **T3**（`--members`）/ **W1**（其余） |
| 22 | `mm-ws-add` | `cli.py:7491` | `kind src_id --store --app-db --workspace` | **W1** |
| 23 | `mm-ws-remove` | `cli.py:7519` | 同上 | **W1** |
| 24 | `mm-request` | `cli.py:7546` | `--store --app-db --mine/--cancel/--list/--approve/--reject/--note` | **W1** / 列表 |
| 25 | `mm-corpus-add` | `cli.py:7584` | `kind src_id --store --app-db --strict-fields` | **W1** |
| 26 | `mm-corpus-update` | `cli.py:7611` | 同上 | **W1** |
| 27 | `mm-corpus-delete` | `cli.py:7634` | 同上 + `--yes` | **W1** |
| 28 | `mm-audit` | `cli.py:7666` | `--app-db --limit --who --cmd --kind` | **T1** 的变体（审计行，不是实体） |
| 29 | `mm-quota` | `cli.py:7694` | `--app-db --all --principal` | **V1** |
| 30 | `mm-relational` | `cli.py:7719` | `--store --kind --id --author --min-voteup --where --since --until --select --join --json --statement --file --limit --offset --order --workspace` | **T1**（+`.plan/.readings`） |
| 31 | `mm-vector` | `cli.py:7806` | `--store --similar \| --vector --kind -k --workspace --embedding` | **T2**（渲染只给 4 列，`cli.py:4030`） |
| 32 | `mm-graph` | `cli.py:7846` | `--store --from --hops \| --path --max-depth --relation --direction` | **T3**（层 + `url_token`，`cli.py:4149`） |
| 33 | `mm-snapshot` | `cli.py:7885` | `--store --app-db --out --force` | **W1** |
| 34 | `mm-stats` | `cli.py:7915` | `--store --app-db --kind --commits --json` | **V1** |
| 35 | `mm-config` | `cli.py:7948` | `--app-db --list \| --set KEY VALUE` | **V1** / **W1** |

### A.2 doc 族：不列

按指示排除。只留一条与本文论证有关的脚注：**`doc` 族的 `query`/`hybrid`/`relational` 与 `mm` 族的同名命令是同一套能力的两个库域（缺口盘点 `2026-11-07-...:48-60` 已对位）。** 这一事实在 §G 反驳 1 里只用一次：它说明"多出来的命令"不是语言在长，是库域在长。

---

## B. 返回形状有几种？

### B.1 十种，其中五种是"一片东西"

| 编号 | 形状 | 有没有 key | 谁产出 |
|---|---|---|---|
| **T1** | 实体行集（声明列，`(kind, src_id)` 唯一） | 有 | `mm-relational`、`mm-query`(关系语句)、`mm-audit`(审计行，无 kind) |
| **T2** | T1 + 名次分 `score` | 有 | `mm-vector`、`mm-hybrid`、`mm-query`(混合语句) |
| **T3** | 引用集（key 或 token，无声明列） | **部分**（`mm-status` 有；`mm-graph` 只有 token） | `mm-graph`、`mm-status`、`mm-workspace --members` |
| **T4** | 分组表（行 = 组，列 = 维度 + 度量） | **无** | `mm-agg` |
| **T5** | 簇表（行 = 簇，成员嵌套） | **无**（`event_id` 是位置下标） | `mm-events`、`mm-timeline` |
| **V1** | 库读数（scalar / 结构 / 直方图） | — | `mm-info`、`mm-stats`、`mm-profile`、`mm-verify`、`mm-compact`、`mm-quota`、`mm-config` |
| **V2** | 版本序列 / 单版快照 | 有（`(kind,src_id,seq)`） | `mm-history`、`mm-version` |
| **V3** | 计划（不返回数据） | — | `mm-explain`、各 `--explain` |
| **A1** | 制品（文件 + manifest） | 由文件名 | `mm-export`、`mm-repro` |
| **W1** | 写回执（状态变更） | 有 | 13 条治理 + 5 条运维 |

**T1–T5 是"一片东西"（可以当算子输出）；V1–V3 / A1 / W1 不是。** `mm-agg` 的 `_Reading`（`aggregate.py:1047`）、`mm-events` 的 `_EventView`（`events.py:413`）都是**专用 dataclass**，不是 `list` 的子类——与三个引擎结果类型（`HybridResult`/`JoinResult`/`ExecResult` 全是 `list` 子类，见 §H.1）分道扬镳，就是从这里开始的。

### B.2 它们能不能互相喂？（这张表就是本题的答案）

"能喂"的定义：**不经过人手重打、不重跑一次查询**。

| 生产者的输出 ↓ / 消费者的入口 → | `mm-relational` | `mm-agg` | `mm-vector` | `mm-graph` | `mm-events` | `mm-export` |
|---|---|---|---|---|---|---|
| **T1** 实体行集 | ✗ | ✗ | ✗ | ✗ | ✗ | 弱（`--from-ids` 收 `src_id` 名单，要人手挑一列存成文件） |
| **T2** +score | ✗ | ✗ | ✗ | ✗ | ✗ | 弱（同 T1；`score` 只能靠 `--from-query` 重跑一遍查询才有） |
| **T3** 引用集 | ✗（`--author TOKEN` 是**单值**，`cli.py:7760`） | ✗ | ✗ | ✗（`--from` 单值，`cli.py:7865`） | ✗ | 弱（`--from-ids` 能收，但 `url_token` 不是 key，要先解析） |
| **T4** 分组表 | ✗ | ✗ | ✗ | ✗ | ✗ | **✗（连导都导不出去）** |
| **T5** 簇表 | ✗ | ✗ | ✗ | ✗ | ✗ | **✗** |

**零个"能喂"。** 唯一的成型数据流是 `.mmq` 语句文件 → `mm-query`/`mm-relational --file`（`cli.py:3687-3691`），以及 `mm-export` 制品 → `mm-repro --stamp`。也就是说：

> **项目已经有一条"制品链"（取数 → 交付 → 核对），但没有一条"计算链"（取数 → 再计算）。**

**T4 与 T5 是全表里最糟的两格：它们既是终点，又是孤儿。** `mm-agg` 的读数无法导出成制品（`mm-export` 的三个来源里没有"分组结果"，`exports.py:205-212`），所以它连 `mm-repro --stamp` 都进不去——**分析结果无法交付、无法核对**。

### B.3 你点名的例子：两跳 → 分组，逐步断

命令：`mm-graph --from <token> --hops 2` 的结果 → `mm-agg` 按维度分组。

| 步 | 发生什么 | 证据 |
|---|---|---|
| 1 | `mm-graph` 打印 `层 \| token` 两列，只有 `url_token`，**没有 kind/src_id，没有 `--json`** | `cli.py:4146-4154` |
| 2 | 想喂 `mm-agg`：它的入口参数只有 `--kind / --since / --until / --by / --measure / --top / --json`，**没有 `--where`、没有 `--from`** | `aggregate.py:194-220`；作者自己在 `aggregate.py:64` 写了"不做 `--where` 谓词" |
| 3 | 绕道 `mm-relational`：`--author TOKEN` 是**单值**，且它打的是 `author_id`（存的是 32 位 hex），要先把 token 解析成主码 | `cli.py:7760`、`cli.py:4063-4066`（作者自己记了这个坑） |
| 4 | 绕道导出再导入：`mm-export --columns src_id --format csv` 能产键表，但它的 `--kind` 是**整表**，收不下 `mm-graph` 的结果 | `exports.py:324-359` |
| 5 | 就算拿到了键表，`mm-agg` 仍然不收文件 | 回到第 2 步 |

**断点两处，都不是"形状不同"：**
- **断点 A（主因）**：**没有任何命令接受一个键集作为输入**。唯一的例外 `mm-export --from-ids` 在导出这一侧，而且是"交付"不是"计算"。
- **断点 B**：**两种标识空间之间只有单值解析器**（`url_token ↔ src_id`，`querylang.py:133-135`、`cli.py:4060-4079` 各写一遍，都是一次线性扫描 + 返回一个值）。

---

## C. 组合能力

### C.1 四种机制，逐个查

| 机制 | 有没有 | 证据 |
|---|---|---|
| **给中间结果命名** | **部分（错位）** | `workspace` 是可跨命令引用的具名 key 集（`cli.py:7429`），`--workspace` 出现在 `mm-query`(7158) / `mm-relational`(7795) / `mm-vector`(7834) / `mm-export`(1195) / `mm-status`(7272)。**但它是治理对象**：要一条一条 `mm-ws-add`（`cli.py:7491`），要 owner 权限、要扣配额、写审计。它不是 `VIEW v AS SELECT …` |
| **把输出作为输入（管道）** | **无** | 全仓 `stdin` 只有一处：`--yes` 的确认（`cli.py:6066`）。没有任何命令接受 `-` 或从 stdin 读数据 |
| **把输出作为输入（文件）** | **弱（2 处）** | `--file`（语句：`cli.py:3687`、`--file` 在 `mm-relational` 7784 / `mm-query` 7164）；`--from-query` / `--from-ids`（`exports.py:1171-1173`）。**没有任何命令把结果写成上述格式**——`.mmq` 是 `mm-export` 的回写（`exports.py:39`），`ids.txt` 要人自己写 |
| **变量 / 子查询** | **无** | 语句关键字表里没有 `WITH`/`AS`/`(`：`querylang.py:67`、`querylang.py:530-531` |
| **从文件读一批实体键再跑下一条** | **只有 1 条命令** | `mm-export --from-ids`（`exports.py:1171`，解析在 `421-429`）。`mm-status --src_id` 是**命令行重复**（`cli.py:7270`），`mm-ws-add` 一次一条 |

### C.2 今天的用户怎么完成多步任务

四条路，按实际使用频次：

1. **人手抄**：把 `mm-graph` 打出来的 token 复制到 `mm-relational --author`，一个一个来。这是 `mm-status` 的"输出按给入顺序"（`cli.py:7271`）和 `mm-workspace --members` 存在的理由——它们是给**人**看的。
2. **靠命令自带的第二阶段参数**：`mm-relational` 一次调用里塞满 `--kind --where --since --until --join --select --order --limit --offset`（`cli.py:7751-7797`）。**这是今天唯一真正可用的"组合"**，但它的组合深度是 1：所有条件必须同时写在一条 argv 上。
3. **靠 `--statement` 把这些旗标写成一句文本**：`cli.py:3712-3724`。这是把第 2 条从 argv 提升到文本，**不是**提升到组合。
4. **靠 `mm-export` + `mm-repro` 的制品链**：`exports.py:36-39` 三件套 + `repro.py:104-110` 档案。**这是唯一跨进程、可复核的链**，但它只往前（交付），不往后再计算。

> **一个反问**：为什么项目自己需要 `mm-relational` 这一条命令？它的 docstring 自己回答了：因为 `mm-query` / `mm-hybrid` 的三个条件全部必填，"列出一个人的所有回答"这类事**今天没有任何命令能做**（`cli.py:3819-3826`）。**这说明组合能力的缺口曾经被"新增一条更宽的命令"补过一次——补法就是症状本身。**

---

## D. 已有的查询语言

### D.1 它在哪，是什么

| 项 | 位置 |
|---|---|
| 词法 / 语法 / 两个 AST | `src/sentidb/querylang.py`（689 行） |
| 混合语句 `Query` | `querylang.py:75`；关键字表 `querylang.py:67` |
| 关系语句 `RelationalStatement` | `querylang.py:483`；关键字表 `querylang.py:530-531` |
| 唯一解析入口 | `querylang.py:663` `parse_statement()` |
| 唯一执行入口 | `cli.py:3712` `_run_statement()`，按 `wants_vectors()` 分流（3722） |
| 从文件读语句 | `cli.py:3687-3691` |
| 制品里的语句回写 | `exports.py:39`（`.mmq`） |

两门文法并排：

```
# 混合语句（Query）——图 + 关系 + 向量，三个都必填
[EXPLAIN] FIND answer
    FOLLOWING <url_token>            -- 必填（querylang.py:295-311）
    [WHERE voteup_count > <int>]     -- 只认这一个形状（querylang.py:65）
    SIMILAR "<文本>" | VECTOR <…>    -- 必填其一
    [TOP <int>] [PLAN auto|graph_first|relational_first|vector_first]

# 关系语句（RelationalStatement）——零个向量
[EXPLAIN] FIND <kind>[, <kind>…]
    [WHERE <谓词>] [SELECT <列>] [ORDER <列> [DESC]]
    [SINCE YYYY-MM-DD] [UNTIL YYYY-MM-DD] [TOP <int>]
```

### D.2 四个问题逐个答

| 问题 | 答案 | 证据 |
|---|---|---|
| **能不能嵌套？** | **不能。** 没有 `WITH`、没有括号子查询、没有"语句作子句"。`_KEYWORDS` 里没有 `WITH`/`(`；`parse_statement` 只做"看一眼第一个词选形状" | `querylang.py:67, 530-531, 663-672` |
| **能不能 `GROUP BY`？** | **不能。** 两门语句的关键字表里都没有 `GROUP`/`MEASURE`/`BY`。分组只存在于 `mm-agg` 这一条**命令**的 `--by/--measure` 里 | `querylang.py:67, 530-531`；`aggregate.py:206-214` |
| **能不能跨三种模式？** | **只有混合语句跨，而且只有一种跨法**：一条关注边（一跳）→ 一个 `voteup_count` 下限 → 一次向量 top-k。**没有"图两跳"、没有"任意谓词"、没有"先分组再检索"** | `querylang.py:62`（`FIND` 只认 `answer`）、`65`（只认一个列）、`295-311`（`FOLLOWING` 必填） |
| **结果是什么形状？** | **T1 或 T2**，与 `mm-relational` / `mm-vector` 同形。混合分支渲染成 `分数\t编号\t正文`（`cli.py:3727-3742` 说明"一个字节都没改"） | — |
| **它和其余命令是同一个东西吗？** | **不是。** 它是两门语言、两种 AST、两个执行分支；它与 `mm-relational` 的关系是"**别名**"（`mm-query` 的 docstring 原话：`cli.py:2268-2281`），而不是"一个算子的另一个入口"。`mm-agg`/`mm-events`/`mm-graph` 三者**完全不在语言里**，也不接受语言 | `cli.py:2272-2281` |

### D.3 这门的语言已经死了多少

`mm-query` 自己的 docstring 承认：

> "D-95 之前它的身份是'一门查询语言'；实测它**只能表达一条查询**……而那条查询在真库上大概率是 0 条（`min_voteup` 缺省 100）。于是它不再是第二个入口，而是 `mm-relational --statement` 的**别名**。"（`cli.py:2272-2276`）

**这段话是本次调研最重要的单条证据**：项目已经自己判定"查询语言"退化成了"旗标的文本外壳"。而它退化之后，**没有一条命令的能力因此变强**——因为语句能表达的东西，旗标都能表达（`_relational_flags_given` 甚至专门拦"两个条件源同时给"，`cli.py:3695-3709`）。

---

## E. 每条命令是"算子"还是"功能"

### E.1 真算子（4 条）

| 命令 | 为什么算 | 缺什么才算完整 |
|---|---|---|
| `mm-relational` | 取行 / 谓词（`predicate.parse` 全集）/ 时间窗 / 连接 / 投影 / 排序 / 分页 / 版本无关 —— 七件齐全，且输出 `ExecResult`/`JoinResult` 自带读数 | **不能分组**；**不能吃键集**；**不能吃边**（见下） |
| `mm-vector` | 吃文本或向量，吐 top-k | 投影写死 4 列（`cli.py:4030`）；不吃键集；无 `--json` |
| `mm-graph` | 吃起点 + 深度，吐层 | 只吐 `url_token`，不吐 key；无 `--json` |
| `mm-events` | 吃向量 + 阈值，吐簇 | 簇无身份；不吃键集 |

> 关于 `mm-relational` 的一条硬边界：`--join` 的桥是 `executor.RELATIONAL_TABLES`，它只有 **5 个 kind**（`executor.py:110-116`），**`comment` 不在里面，`follow` 根本不是表**。所以 **"我关注的人写的回答"在关系面里表达不出来**——只能靠 `mm-hybrid --follower`（一跳、只回答）。**行与边之间没有桥，这是模式（schema）级断裂，不是返回形状级断裂。**

### E.2 宏 / 糖（理论上能展开，7 条）

| 命令 | 展开成什么 | 证据 |
|---|---|---|
| `mm-hybrid` | 图（一跳）→ 关系（一个下限）→ 向量 top-k，顺序由代价模型选 | `cli.py:2175-2219`、`multimodel.py:1113-1184` |
| `mm-query`（混合语句） | `mm-hybrid` 的语句外壳 | `cli.py:3727-3742` |
| `mm-query`（关系语句） | `mm-relational --statement` | `cli.py:2268` |
| `mm-explain` | `mm-hybrid --explain` 的独立版 | `mmcmd/explain.py:85`；差异作者自己记在 `cli.py:2188-2219` |
| `mm-status` | 一批 `get_row` + 版本数 | `cli.py:7254` |
| `mm-version` | `read_at(seq)` + 与上一版 diff | `cli.py:7280` |
| `mm-timeline` | `mm-events` 的按桶投影 | `mmcmd/events.py:202` |

### E.3 特例（只能单独用，输出别人吃不了，15 条 + 治理 13 条）

`mm-events`、`mm-timeline`、`mm-agg`、`mm-profile`、`mm-info`、`mm-stats`、`mm-history`、`mm-verify`、`mm-rebuild`、`mm-compact`、`mm-snapshot`、`mm-import`、`mm-repro`、`mm-export`、`mm-status`（这一条其实是 T3，最接近能改）。

### E.4 哪些"特例"能改写成算子（改造方案的原材料）

**这四条改动量很小，收益很大**，因为它们各自只差"输出换成一片行"或"输入多接一个键集"：

| 特例 | 改成算子只需 |
|---|---|
| **`mm-agg`** | ① 把 `_fold()` 里的 `store.fold(kind, …)`（`aggregate.py:1007`）换成一个**行源**迭代器；`_Fold.step(key, row)` 已经是纯回调（`aggregate.py:928-978`），**一行签名都不用改**；② 加 `--where`（`predicate.parse` 现成，`querylang.py:42-44` 已在用）；③ 加 `--from`。**这是全场最高性价比的一处。** |
| **`mm-events`** | 把 `_EventView.members`（嵌套 `list`，`events.py:417`）摊平成"行 + `event_id` 列"；`event_id` 从"组内最小下标"（`events.py:469-470`）换成一个**内容摘要**（比如成员键集的 sha256 前 8 位）——它至少在同一次提交上可复现。**这一步把 T5 降级成 T1，正好是你第 3 条规则（分组不产生新类型）。** |
| **`mm-graph`** | 输出加 `kind`/`src_id` 两列，`url_token` 降为显示列；加 `--json`。`layers` 里本来就有 `EntityKey`（`cli.py:4148`），只是渲染时被 `_display_token` 丢掉了（`cli.py:4149`）。**改 3 行的事。** |
| **`mm-vector`** | 把写死的 `["score","kind","src_id","摘要"]`（`cli.py:4031`）换成 `--select`；`score` 已经在 `mm-export` 的合成列表里登记（`exports.py:173`），把它提升为全命令级即可 |

---

## F. 统一的结果头

### F.1 渲染：一个对齐器，没有信封

- **唯一的公共组件**是 `cli._table()`（`cli.py:439`）——它只算列宽，不管语义。表头、说明行、`--json` 全都是每条命令自己写的。
- 说明行有约定俗成的形态（`#` / `#!` / `⚠️` 开头），但没有类型："`# 命中 N 条`"（`cli.py:4034`）、"`# 共 N 个节点`"（`cli.py:4153`）、"`#! 分母：…`"（`cli.py:3559`）、"`# as-of: …`"（`cli.py:2417`）——**四种前缀、四种措辞，没有任何一处能说明"这条命令的结果还带哪些读数"**。

### F.2 四个读数，四个答案

| 要报的数 | 谁报 | 键名 | 覆盖率 |
|---|---|---|---|
| **几条** | 几乎全部 | 各种：`# 命中`、`# 共`、`count`、`returned` | 高 |
| **扫了多少行** | **只有 `mm-relational`** | `readings["scanned"]`（`cli.py:3356,3409`）→ 打印 `row_reads=`（`cli.py:3565`） | **1/15** |
| **用了哪个索引** | **只有 `mm-relational`** | `readings["index"]`（`cli.py:3386-3404`） | **1/15** |
| **算在哪个提交上** | `mm-info`/`mm-stats`/`mm-history`/`mm-version`/`mm-explain`/`mm-profile`/`mm-verify`/`mm-export`(manifest)/`mm-repro` | `head` / `at` / `as-of` | **但最常用的取数命令全都不报** |

**"算在哪个提交上"这一格的实测结论：**

- `mm-relational --json` 的 payload 是 `{query, window, columns, rows, readings, store}`（`cli.py:3503-3520`）——**有 `store` 路径，没有 `head`**。
- `mm-agg --json` 的 payload 有 `store`、`sampling.commits`（提交**次数**），**没有 `head`**（`aggregate.py:1399-1460`）。
- `mm-vector`、`mm-graph`、`mm-events` 的默认输出里没有任何版本坐标。

> 于是 `WHAT-IT-IS.md:20` 那句"**任何一次结果都能说清它是在库的第几次提交上算出来的**"，对**最常用的三条取数命令不成立**。成立的地方是 `mm-export` 的 manifest 与 `mm-repro` 的档案——也就是说，**这个承诺只在"交付"那一刻被兑现，在"计算"过程中不兑现**。

### F.3 最硬的证据：项目自己的网页在解析人类表格

因为 CLI 没有机器接口，网页控制台只能**正则解析打印出来的表**：

```python
# src/sentidb/webpages/time_ops.py:355
match = re.match(r"^活行\s+(\S+?)：\s*(\d+)$", text)
```

```python
# src/sentidb/web_mm.py:349-359
def _table_payload(text: str) -> dict:
    """`cli._table()` 的文本 → `{"columns","rows","raw_rows","notes"}`。
    ... 切不出来的行 ⇒ 进 raw_rows 原样显示 + 一句提示，不抛异常"""
```

后面这个 `_table_payload` 要按表头位置算列起点（`_column_starts`），并准备了一个 `raw_rows` 兜底分支——**这是"结果没有类型"的直接代价：同一个项目里的第二个消费者，只能靠切字符串来读第一个消费者的输出。** 换句话说，**`--json` 存在的地方（12 处）是为了绕开这个问题而逐个补的，不是因为它有一个统一的结果头。**

---

## G. 打分 + 反驳

打分对象：**只对 §A.0 的 15 条 mm 读面**（其余 37 条不该在这个轴上被评）。

### G.1 六条打分

| # | 来源 | 分 | 证据 |
|---|---|---|---|
| 1 | **闭包** | **无** | B.2 的矩阵：5 种数据形状，跨命令互喂为 0。`mm-agg` 既没有 `--where` 也没有 `--from`（`aggregate.py:194-220`、`64`） |
| 2 | **命名与引用** | **弱** | 有 `workspace` 这个可跨命令引用的具名 key 集（`cli.py:7429`、`--workspace` 出现在 5 条命令里），但它是治理对象（要 owner、扣配额、写审计）；文件层有 `.mmq` 与 `ids.txt` 两个"弱名字"。**没有 `VIEW`/`CTE`** |
| 3 | **一切皆表达式、位置统一** | **无（且不适用）** | `FIND` 只认 `answer`（`querylang.py:62`）；`WHERE` 只认一个下限（`65`）；`FOLLOWING`/`SIMILAR` 是必填**位置**而非可填子句（`295-311`）；关系语句里写 `FOLLOWING` 会被拒并让你换命令（`595-601`） |
| 4 | **文本性** | **有（最好的一条）** | 语句是字符串（`querylang.py:663`）；能 `--file`（`cli.py:3687-3691`）；`mm-export` 还把它回写成 `.mmq` 制品（`exports.py:39`）；`mm-repro` 把 `statement` 空白折叠后进方法指纹（`repro.py:161-168`） |
| 5 | **声明式 + 优化器** | **有（且过量）** | 四套代价/计划（`optimizer/cost.py:542`、`optimizer/plan.py:25`、`relational/planner.py:168`、`multimodel.py:1113` 含 `crossover_rows`）；五处 explain 出口 |
| 6 | **局部错误 + 快速迭代** | **有（一处退化）** | 六档退出码（`cli.py:333`）；argparse 的 2 归一到 3（`cli.py:8230-8251`）；语句错误带**字符位置**（`querylang.py:603`）；错误消息必给下一步。**退化**：同一个语法错误在两门语句之间会被导向"换一条命令"（`querylang.py:595-601`）——那不是"改那个字符就行" |

### G.2 我反驳你的五点

#### 反驳 1（最重）：**被检对象不是 35 条，是 15 条；而这 15 条里只有 8 条是算子候选。**

- 35 条 `mm-*` 里 **13 条操作 `app.db`**（账号/区/申请/审计/配额/阈值），**5 条是运维**（入库/体检/重建/回收/备份）。这 18 条**不在"代数"的语域里**——它们不吐"一片东西"，也不需要吐。
- 剩下 17 条里，**7 条是视图**（`mm-info` / `mm-stats` / `mm-profile` / `mm-history` / `mm-status` / `mm-version` / `mm-explain`）——它们吐"关于这个库的话"，不是"从这个库取出来的东西"；**2 条是制品**（`mm-export` / `mm-repro`）——它们向前交付，不向后计算。
- 所以真实结构是：**8 算子（`mm-query` / `mm-hybrid` / `mm-relational` / `mm-vector` / `mm-graph` / `mm-agg` / `mm-events` / `mm-timeline`）/ 7 视图 / 2 制品 / 5 运维 / 13 治理 = 35**。**只有那 8 个需要满足闭包。**
- 结论修正：**它不是"一份功能清单"——它已经有算子/视图的分层，而且是作者自己写进 docstring 的**（`aggregate.py:1-8` 明确说"本模块只加一个动作：按 DIM 分组，算 MEASURE……描述统计是它的退化情形"；`profile.py:65-77` 逐条划清与另外六条命令的界线）。**它缺的只有一件事：8 个算子互相不认对方的输出。** 这比"功能清单"这个诊断精确得多，也意味着改造面小得多——**只要动 8 个算子，其余 27 条一个字节都不用碰。**
- 顺带记一条：`mm-audit` 与 `mm-quota` 被我归进治理，但它们是 `app.db` 的**读**命令。这不影响上面的结论（它们读的不是语料），但说明"治理面"里也藏着两条视图——**分层的边界并不干净，这本身也是"命令按需生长"的痕迹。**

#### 反驳 2：**"闭包"在这套架构里不是类型问题，是 I/O 契约问题。你的六条默认了一个进程内表达式语言，而这个项目的单位是"一次进程调用"。**

- SQL 的闭包发生在**一条语句内部**（子查询/CTE 都在同一个进程、同一棵 AST 里）。这个项目每条命令是一个独立进程：`main()` 返回整数就退（`cli.py:8291-8317`），进程之间**没有共享内存**。
- 所以这里能承载闭包的只有三样：**文件、stdin、命令自带的第二阶段参数**。项目里已经出现了两样（`--file`、`--from-ids`），**stdin 完全没用**（`stdin` 只用于 `--yes`，`cli.py:6066`）。
- 推论一：**"加一个上类型"本身不产生闭包**。必须先规定"结果怎么落盘、下一条怎么读回"。你的第 1 条（闭包）与第 4 条（文本性）在这里是同一件事的两半——**我把它们合并成一条："结果的文本形态就是它的接口"**。
- 推论二：**在 CLI 上，"命名"比"闭包"更基础**。因为命名（`--into NAME` / `--from NAME`）是你唯一能跨进程传递"一片东西"的手段；而闭包只是命名之后的自然结果。**你的重要性排序（闭包第一、命名第二）对一个库的查询语言成立，对一个 CLI 不成立，应该反过来。** 这条修正直接决定了 §H 推荐 B 而不是 C。

#### 反驳 3：**断裂点不是"三种模式形状不同"，是"标识的粒度不同"；你的"分组不产生新类型"这条规则，代码里已经被违反了。**

- 三种模式的输出标识根本不是一回事：

| 模式 | 输出的标识 | 稳定吗 |
|---|---|---|
| 行 | `(kind, src_id)`，`EntityKey`（`identity.py:195`） | **稳定、可跨命令解析** |
| 向量 | `(score, kind, src_id)` | **稳定**（键已经在里面了） |
| 图 | **`url_token`**（`cli.py:4149`） | **不是 key**；`author_id` 存的是 32 位 hex（`cli.py:4063-4066` 作者自己记了这个坑） |
| 簇 | **`event_id` = 组内最小下标**（`events.py:469-470`） | **不是身份**，是"这一次候选排序"的位置 |

- 所以"三种模式收敛到同一个上类型"卡的最后一环，**不是"要不要有 score 列 / hop 列"，而是"图与簇必须先产出可解析的 key"**。你的猜测（上类型 = 一组带类型的引用 + 它的来历）方向对，**但漏了这半步：带类型的引用必须先存在。`mm-graph` 今天根本不产引用，只产显示名。**
- 另一半：**"分组不产生新类型"这条规则在代码里被明确违反了**——`mm-agg` 的组键是一个裸 `tuple`（`aggregate.py:862`），不是一个"行里的列"；`mm-events` 的成员是嵌套 `list[_Candidate]`（`events.py:417`）。**只要把这两处改成"行 + 一列组号"，形状立刻回到 T1，闭包的成本降一个量级。** 这是本次调研里最省钱的改造点（§E.4）。

#### 反驳 4：**第 5 条（声明式 + 优化器）不是稀缺项，是过量供给；它掩盖了第 1 条的缺失。**

- 四套计划/代价实现、五处 explain 出口、`HybridPlan.crossover_rows` 连翻转点公式都给了（`multimodel.py:1126-1127`）。
- 但它们优化的全是**一条命令内部**的取数顺序。**没有一个优化器能优化"两条命令之间"。** 于是"写得笨也能跑"在这套系统里只对"一条命令写得笨"成立；对"一条研究写得笨"完全不成立。
- 打分时它确实该标"有"，但它**不产生灵活性**，只产生"这条命令跑得快"。把它当加分项会误导改造方向：**再加优化器不会让命令面更像代数，只会让唯一那条命令更快。**

#### 反驳 5：**第 3 条（一切皆表达式、位置统一）对这个项目是个反向指标，不是短板。**

- 这个项目的核心纪律是"宁可窄而真，不要宽而假"（`querylang.py:33-38` 原话）。`WHERE` 只支持一个下限（`65`）、`mm-agg` 不做 `--where`（`aggregate.py:64`）、`mm-hybrid --select` 只许一列（`cli.py:7116-7118`）——**这些都是故意的**，理由是"语法过了、结果不对"比"当场拒收"贵得多。
- 在"位置统一"这个轴上给它低分，等于给一个它自认为的设计胜利扣分。
- 框架应该改成：**位置统一只有在"每个位置都能填任意子表达式"时才有价值**。这个项目**连一层子表达式都没有**（`_KEYWORDS` 里没有 `WITH`/`(`），所以"位置统一"对它**不适用**，不是"弱"。真正该问的是另一个问题：**为什么 `FOLLOWING`/`SIMILAR` 是必填位置而不是可选子句？** 答案在 `querylang.py:295-311`：因为执行器只支持"三个条件都要有"的那一条管道。**这是执行器的形状在决定语言的形状，不是你框架里任何一条能描述的东西。**

### G.3 一条你没问、但我认为应该记的

**这个项目的错误信息质量高于它的组合能力。** 每条命令的 docstring 都在写"为什么不做 X"（`aggregate.py:62-67`、`profile.py:65-77`、`cli.py:2272-2281`），而且这些理由被降级成了**运行时消息**（例如"`--kind` 不认识 ⇒ 3，消息里列出这个库有的是哪些"，`cli.py:3886-3888`）。这是一个真实的资产：**它让"这个语言为什么窄"这个问题可以被用户读到，而不是只活在作者的脑子里。** 改造方案应该保住这一点——**B 与 C 都要保证新增的每一条通道都有同档次的拒绝消息。**

---

## H. 改造方案

三个方案，从保守到激进。**每个方案都要回答同一个问题：它让"三种模式的结果"收敛到同一个上类型了吗？**

### H.1 方案 A（保守）：键集通道

**改什么**
1. 抽一个公共模块 `sentidb/keyset.py`：格式 `kind<TAB>src_id`（每行一条，`#` 开头是注释），解析复用 `exports.py:421-429` 的 `_split_id`/`_lookup_id`（那里已经处理了"裸编号只在恰好一类里找得到时才算数"）。
2. 给 4 条算子加 `--from FILE`：`mm-relational`、`mm-agg`、`mm-events`、`mm-export`（后者已有 `--from-ids`，改成同一个解析器）。
3. 给能产出键的 3 条加"只出键"的出口：`mm-graph --json`、`mm-vector --json`、`mm-events --json`（后两个里的 `--json` 已在参数表上，但 `mm-vector`/`mm-graph` **没有**——`cli.py:7806-7877` 的参数表里确实没有 `--json`）。
4. `mm-graph` 输出加 `kind`/`src_id` 两列。

**不改什么**：引擎、`querylang`、schema、`mm-agg` 的折叠逻辑、`app.db`。

**能恢复六条里的哪几条**：第 1 条（**在文件层，弱**）、第 2 条（**文件即名，弱**）、第 4/6 条不变。

**代价**：1 个新模块（~200 行）+ 4 个 handler 的取数入口 + 1 处渲染。**约 300–500 行，3–5 天。**

**它不闭合，原因说清楚**：`--from` 对 `mm-agg` 只能做到"**限制到这些键**"，做不到"在这些键上按任意列分组"——因为 `mm-agg` 的折叠是 `for kind in kinds: store.fold(kind, …)`（`aggregate.py:1006-1007`），它拿不到"一片行"。**A 只是把"人复制粘贴"换成"文件"，没有改变"链的深度只能是 1"。**

### H.2 方案 B（中，推荐）：结果即制品

**核心一句话**：`mm-export` 与 `mm-repro` **已经实现了上类型需要的全部字段**，把它们从"交付"提升为"通用结果"，其余命令接上去。

**上类型长什么样**（不是发明，是现有字段的合并）：

```
Result = {
  rows:      [{kind, src_id, <schema.json 声明的列>, <合成列>}]
  columns:   [列名…]                       # 渲染与导出共用
  synthetic: ["score", "hop", "event_id"]  # ← exports.py:173 已有 ("kind","score")
  readings:  {…}                           # ← 各引擎已有（.plan/.work/.readings）
  manifest:  {store_id, head, command, statement|argv, funnel, sha256s}
}                                           # ← repro.py:104-110 与 exports.py:36-39 已有
```

**改什么**
1. 新模块 `sentidb/result.py`：写/读 `Result`，落盘在 `<store>/.results/<NAME>.jsonl` + `<NAME>.manifest.json`；`manifest` 的 schema **直接沿用 `repro.py:104-110` 的 `sentidb.study/1`**（不造第二个格式）。
2. 8 条算子各加两个参数：`--into NAME`（写）与你需要的 `--from NAME`（读）。**`--from` 的语义是"把结果集换成一个行源"**，不是"换一个过滤条件"。
3. `mm-agg` 的 `_fold()`（`aggregate.py:981-1008`）改成一个**行源**遍历：`_Fold.step(key,row)` 不动（它是纯回调）；`store.fold(kind, init=…, step=…)` 换成 `for key,row in source: state.step(key,row)`。**这是 B 里唯一有内部风险的改动，但 `_Fold` 已经是纯累加器，风险有界。**
4. 三处形状降级（§E.4）：`mm-graph` 的 `hop`、`mm-vector` 的 `score`、`mm-events` 的 `event_id` 都变成**合成列**，行身份统一为 `(kind, src_id)`。
5. `mm-export` 的 `--kind` / `--from-query` / `--from-ids`（`exports.py:205-212`）扩成 `--kind` / `--from-query` / `--from-ids` / `--from NAME` 四选一。

**不改什么**：`querylang`、`mm-hybrid` 的计划器、存储引擎、`app.db`、`schema.json`。

**能恢复六条里的哪几条**
- **第 1 条 闭包：有（真闭包，在制品层）**——任意两条算子可以串，中间物有名字、有版本坐标、能 diff。
- **第 2 条 命名：有**——`--into NAME` 就是 `CREATE VIEW`，`--from NAME` 就是引用；而且因为带了 manifest，它比 SQL 的 view 多一样东西：**它自己会说"我是在第几次提交上算的"**。
- **第 3 条 位置统一：弱**（`FOLLOWING`/`SIMILAR` 仍是必填位置）。**建议单独补一条小改动**：把 `WHERE` 从"只认一个 `voteup_count` 下限"（`querylang.py:65`）放开到 `predicate.parse` 全集——`querylang.py:42-44` 已经在用那个解析器，执行器下推不支持的部分可以用 `mm-relational` 的"内存过滤 + `pushed: false`"（spec-3 §2.0 已定的口径）。**约 100 行，收益大于做 C 的一半。**
- **第 4 条 文本性：有（且加强）**——`Result` 是 JSONL，可 diff、可进版本库、可贴进论文附录、可被另一个程序生成。
- **第 5/6 条：不变**（已经最强）。

**代价**
- 新模块 `result.py` ~400 行；8 条算子的参数表与 handler 各 2 处；`mm-agg` 的 `_fold` 改签名；`mm-graph`/`mm-events` 的渲染改成"行 + 合成列"；`mm-export` 的第四个来源。
- **合计约 1200–1800 行，不碰引擎，不碰 3400+ 条测试里与语言相关的部分。**
- 风险点：`Result` 的列契约要与 `schema.json` 对齐（未知列必须 3，不能静默——`exports.py:248-255` 已有这套判断，直接复用）。

**问答：它让三种模式收敛到同一个上类型了吗？——是。** 三种模式各自只需多产出一列（`score` / `hop` / `event_id`），行身份统一为 `(kind, src_id)`，`readings` 与 `manifest` 同源。**这是唯一一个"不重写语言也能收敛"的方案。**

**但有一句要直说**：`mm-agg` 的输出（组表）**不进**这个上类型。它是"派生表"：没有 key，所以不能被算子吃，只能被导出、被 stamp。**这与你"分组不产生新类型"的说法相反**——我的判断是：**分组确实产生了一种新东西（无 key 的行集），它可以是合法的终点，但不能是中间结果。** 除非给组一个稳定 id 并允许它被回灌（那需要"组 = 一个集合身份"，代价大于收益；`discussion/2026-11-10-frontend-interaction.md` 第 3 轮已经因为"库会更新"否掉了"定义即身份"，同一条理由在这里同样成立）。

### H.3 方案 C（激进）：语言层管道

```
FIND answer
  [WHERE <任意谓词>] [FOLLOWING "…" [HOPS n]] [SIMILAR "…"] [SINCE .. UNTIL ..]
  | GROUP BY kind, @month MEASURE p50:comment_count
  | ORDER BY count DESC TOP 20
  | SAVE AS q1
```

**改什么**
1. 把 `Query`（`querylang.py:75`）与 `RelationalStatement`（`483`）**合成一个 AST**；`_KEYWORDS` 与 `_RELATIONAL_KEYWORDS`（`67` / `530-531`）合成一张表；`parse_statement`（`663`）的类型分派消失，`_run_statement`（`cli.py:3712-3724`）的类型分派消失。
2. `FOLLOWING`/`SIMILAR` 从**必填位置**变成**可选子句**——这是对第 3 条唯一诚实的修法。
3. 一个 stage 执行器：`|` 之后的每一段吃"上一步的行集"，输出"另一片行集"。`mm-agg` 与 `mm-events` 从"命令"降级为"stage 实现"。
4. `SAVE AS` 与 `NAME` ⇒ 命名（第 2 条）。

**能恢复**：1、2、3、4、6 **全恢复**。

**代价**：`querylang` 两门合一 + stage 执行器 + 把 `mm-agg` 的 32 个参数表拆成语句子句（向后兼容要保留 `--by`/`--measure` 别名，否则 `docs/superpowers/plans/research/04-analysis.md` 那一轮的全部判据要重写）。**约 3000–5000 行，3–6 周**，且要动已经有判据的语言相关测试。

**它收敛三种模式吗？——是，而且是唯一在"算子级"收敛的方案**（B 只在"行级"收敛：B 里 `mm-agg` 能吃 `--from` 的产物，但"分组"本身仍不是语言的一部分，所以"先分组再检索"这类组合在 B 里表达不出来）。**但收益的高峰在 B 已经拿到了**：B 之后 C 的边际收益只剩"第 3 条"与"嵌套"，而第 3 条可以花 100 行单独修（见 H.2）。

### H.4 有没有可能"其实不需要闭包"？

**一半成立。我给两个方向的证据，你自己判。**

**正证（不需要）**：`docs/superpowers/specs/research/` 下六个研究面，**每个面恰好一条命令**：

| 研究面 | 命令 | 自带交付 |
|---|---|---|
| 01 查询 | `mm-relational` / `mm-query` | `mm-export` |
| 02 抓取 | `mm-corpus-*` / `mm-request` | 审计行 |
| 03 导出 | `mm-export` | 三件套 |
| 04 分析 | `mm-agg` | 表 + `--json` |
| 05 探索 | `mm-profile` | 四段 + 12 条可问性 |
| 06 复现 | `mm-repro` | 档案 |

**如果研究者的动作是"一个问题 → 一条命令 → 一份交付"，现有命令面已经够用。** 这时候问题在**发现性**：35 条 `mm-*`、没有一张"我能问什么"的地图（唯一近似物是 `mm-profile` 的 `answerability` 十二问，`mmcmd/profile.py:52-55`），以及 `mm-agg` 没有 `--where` 这种"找不到就以为没有"的坑。

**反证（需要）**：你自己在 `discussion/2026-11-10-frontend-interaction.md` 第 2 轮写的两条诉求，**都不是一条命令能答的**：

1. "事件研究……不止停留于向量库，而是**可以直接和另外两个库相通**" ⇒ `mm-events` 出簇 → 把簇成员拿去 `mm-agg` 分组 / `mm-relational` 取列 / `mm-export` 交付。**三步。今天一步都不通**（B.2 表里 T5 那一行全是 ✗）。
2. "一个用户相关的所有信息，包括元数据、语料、关注网" ⇒ `mm-graph` 出关注网 → 把邻接 token 拿去取行。**两步。今天只能一个个手抄，且 token 不是 key。**

**而最强的证据是历史的**：`specs/research/00-brief.md:24` 自己写着——

> "把它们串成'一项研究'时，每一步都要**人肉拼**：时间窗没有、宽表要 1+N 次调用、导出没有、聚合没有、事件每次现算。"

**这一轮的回应是"再加六条命令"**（`mm-relational` / `mm-agg` / `mm-export` / `mm-profile` / `mm-events` / `mm-repro`）。结果：**待拼的步数一步没少，`mm-*` 从 24 条涨到 31 条再涨到 35 条**（缺口盘点 `2026-11-07-...:25` → 研究总纲 `00-brief.md:38` → 实测）。

> **这就是"功能清单"这个诊断最强的证据：项目对"不可组合"的修复方式是"加命令"，而"加命令"正是不可组合的症状。** 一个代数不会因为缺一件事就多一条命令——它会多一个算子，或者多一种组合方式。

**结论**：不是"只在文档和发现性"。**发现性是第二问题；第一问题是"链"。** 而修的优先级应当是：**先让链能连（B），再让地图能看（发现性——那是前端/`mm-profile` 的事，本次不谈）。**

### H.5 推荐

**推荐 B，理由三条：**

1. **引擎层已经收敛了，CLI 把收敛扔掉了。** `HybridResult`（`multimodel.py:1140`）、`JoinResult`（`join.py:124`）、`ExecResult`（`executor.py:175`）**三个都是 `list` 的子类，都自带 `.plan`/`.work`/`.reason`**。也就是说"一片行 + 这一次的读数"这个上类型**在引擎层已经存在**，只是在渲染时被丢成了纯文本。**B 是把已经存在的东西接出来；C 是造不存在的东西。**
2. **上类型的字段已经全部实现过一遍**：`head` / `store_id` / `command` / `statement` / `argv` / 漏斗 / 两个 sha256 —— 在 `repro.py:104-110` 与 `exports.py:36-39`。**B 不需要发明任何格式。**
3. **A 不闭合，C 的边际收益低。** A 只把"粘贴"换成"文件"；C 的收益（第 3 条、嵌套）有 100 行的替代修法（放开 `WHERE` 到 `predicate.parse` 全集）。**在"研究可用性"这个目标上，B + 那 100 行 > C。**

---

## I. 只读声明

- **改了 0 个字节的代码，动了 0 条数据。** 本文是本轮唯一写出的文件。
- 本会话里 `pwsh` 工具**不可用**（对工作区执行时返回 `SetNamedSecurityInfoW failed (Win32 5): grantWrite(D:\thinking\数据库)`），所以**连 `--help` 和 `python -m sentidb.cli` 都没有跑**。所有命令清单、参数表、返回形状都是从 `add_parser` / `add_argument` / handler 源码读出来的，不是从运行时读数得来的。这也意味着 §A 的"关键参数"是**源码事实**，不是"某次运行的实测"。
- 没有碰 `_scratch/`、`data/`、`app.db`。
- 引用位置全部给到 `文件:行号`；凡是无法从源码确认的，本文写作"未找到"或直接不给（见下）。

**明确"未找到"的四项**（都是否定性结论，供质疑）：

| 找什么 | 结果 |
|---|---|
| 任何 `stdin` 数据通道 | **未找到**（`sys.stdin` 只出现在 `--yes` 确认，`cli.py:6066`） |
| 用户语言里的 `WITH` / CTE / 括号子查询 | **未找到**（`querylang.py:67`、`530-531` 的关键字表里没有） |
| 任何 `--into` / `--emit` / `--keys` / `--save-as` | **未找到**（全仓 grep 零命中） |
| 任何命令把"结果"写成可被另一条命令读回的键集/行集 | **未找到**（`mm-export` 写的是交付制品，`ids.txt` 无人产出） |

---

## 附录：本文引用的关键位置

| 结论 | 位置 |
|---|---|
| 命令注册表（35 条 `mm-*`；doc 族 17 条按指示不计） | `cli.py:6715, 7143-7967`；`mmcmd/__init__.py:38-49, 55-73` |
| 查询语言两门 AST | `querylang.py:67, 75, 483, 530-531, 663` |
| 混合语句三个必填条件 | `querylang.py:62, 65, 295-311` |
| `WHERE` 只认一个下限 | `querylang.py:65, 475-479` |
| 语句错误带字符位置 | `querylang.py:603` |
| 三种引擎结果都是 `list` + 读数 | `multimodel.py:1140-1184`、`relational/join.py:124-147`、`relational/executor.py:175-202` |
| 计划/代价四处 | `optimizer/cost.py:542`、`optimizer/plan.py:25`、`relational/planner.py:168`、`multimodel.py:1113-1137` |
| `mm-agg` 无 `--where` | `aggregate.py:64, 194-220` |
| `mm-agg` 只能按 kind 折叠 | `aggregate.py:1006-1007` |
| `mm-agg` 组键是裸 tuple | `aggregate.py:862` |
| `mm-events` 簇无身份 | `events.py:412-429, 469-470` |
| `mm-graph` 只吐 token | `cli.py:4146-4154` |
| `mm-vector` 投影写死 | `cli.py:4025-4035` |
| `mm-relational` 的 readings | `cli.py:3356-3410, 3503-3520, 3537-3569` |
| 合成列已有 `kind`/`score` | `exports.py:173` |
| 制品三件套 | `exports.py:36-39` |
| `--from-ids` 是唯一键集入口 | `exports.py:1171-1173, 394-429` |
| 档案 schema（上类型的原型） | `repro.py:104-110, 157-168` |
| 关系面的 5 个 kind（无 comment/follow） | `relational/executor.py:110-116` |
| 网页正则解析人类表格 | `webpages/time_ops.py:355`；`web_mm.py:349-382` |
| 退出码六档 / argparse 归一 | `cli.py:333, 8230-8251` |
| 项目对"不可组合"的历史回应 | `specs/research/00-brief.md:24, 38`；`2026-11-07-...:25` |
