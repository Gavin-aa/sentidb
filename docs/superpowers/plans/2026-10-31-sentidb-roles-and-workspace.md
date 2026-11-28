# 线 6 / plan-2：角色、权限与工作区（补充篇的落地）

> **执行方式**：本计划由主控撰写，**执行交给 subagent，一个 Task 一个**。
> 每步必须有**能红的行为判据**（charter §9 五原则），不许写成报告句。
> **写完一条判据必须能回答**："我把这一行改错，哪条用例会红？" 答不上来的，标「预期存活（等价变异）」+ 理由。

**Goal:** 把"谁，能对哪个库、哪个工作区做哪件事；被拒绝时用户还有哪条路"变成**机制**：`app.db` 八张表、`principal` 两个角色、`mm-*` 命令层鉴权、`member` 按 `head` 的状态语义、申请/审批两条路径、配额按 `principal.id`。

**Spec（权威）:** `docs/superpowers/specs/2026-10-25-sentidb-roles-and-workspace.md`（**补充篇**；与 spec-3 §8 / spec-4 §3.2 / §4 冲突时**以本篇为准**）
**上位:** `docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`
**前一份计划:** `docs/superpowers/plans/2026-10-25-sentidb-temporality.md`（plan-1，**已收口**：12 Task + T-l2）

> ⚠️ **本文件里 `D-1` / `D-2` 指 spec-1 §2.2 的两条**（`seq` 是提交号 / `seq=0` 留给迁移基线），**不是** `DECISIONS.md` 的 `D-01` / `D-02`。
> ⚠️ 引用 `DECISIONS.md` 时一律写 **`D-21` / `D-25` / `D-09`** 这种两位形式。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `feat/temporality` @ **`b45c362`**（plan-1 收口后的 HEAD；**开工前用 `git log -1` 再确认**） |
| 工作树 | 干净 |
| 测试 | `python -m pytest -q -p no:cacheprovider` → **`2449 passed, 1 deselected`**（约 450 s）。⚠️ **撰写时的基线**：各 Task 的 `Expected` 一律记「当时基线 + 实测净增」，**绝对条数作废** |
| 标准 | **"比上一步只多不少"**：既有用例**一条不删、不放宽**；确需改写的逐个列出并说明理由 |
| 变异守卫 | `tests/test_mutation_anchors.py` 对 **37 个** `mutation_*.py` 跑 `--check`，必须全绿。**变异脚本自带"工作树必须干净"的闸门** ⇒ 变异测量一律放在**提交之后** |
| 变异闸门 | `--check` 会拒**空转变异**（去注释/空白后 `new == old`、锚点为空、变异体就是原文）。**新增变异体必须过这道闸门**，`REVERSE`/`空变异` canary 按名字豁免 |
| 文档引用守卫 | `python scripts/check_doc_references.py` 必须 `悬空 0`；**干净 `git archive` 副本里 `tests/test_doc_references.py` 必须绿** |
| `src/` 铁律 | 不许出现 `MUT`、不许 import `scripts/`；`print` 只许在 CLI 模块 |
| **变异体放哪** | **承重的变异锚点要入库**（`scripts/mutation_line6_*.py`，必须过 `mutation_anchors` 的空转闸门）；**一次性探针**用 `_scratch/`（不受变异脚本"工作树必须干净"的闸门约束，但**证据只在报告里**）。⚠️ **本计划初稿写的"不新增入库脚本"与"变异证据要入库"矛盾**——**以后者为准**（plan-1 的教训：证据不在仓库里 = 不可复跑）。 |

---

## ⚠️ 开工前必须知道的五处「spec 已过时 / 仓里没有」

spec 撰写于 plan-1 之前，且它假设的一些表**今天并不存在**。**逐条核实过**（不是照抄）：

| # | spec 说 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| **①** | 实施前提：退出码 3 的载体，`main()` 只有 0/1，**argparse 用法错误原样返回 2**（2 = `BUSY`） | **仍如此**（`return 2`/`return 3` 在 `cli.py` 零命中） | **T-a 建**：`UsageError` + argparse 2→3 |
| **②** | 实施前提：`commit.json` 要有 `head`/`next_seq`/`committed_rows`/`source_commit_seq`（"今天没有"） | **已有**（plan-1 的 T-a/T-e；`data/mm_demo/commit.json` 实测 8 键） | **不重做**；**T-b 加一条回归判据**钉住这四键（否则将来被误删会让 P1/P4 恒绿） |
| **③** | 实施前提：`without_embedding` 期望集**必须手写** | 仍成立 | **纪律**：每个新增 `mm-*` 都**手写**进期望集，报告里同时打印注册表算出的集合便于 diff |
| **④** | §5 说「另外 5 张表（`quota` / `audit` / `annotation` / 导入批次 / `dangling_exception`）仍由各自 spec 拥有」 | **`quota` 与 `audit` 在 `src/` 零命中**（`git grep quota -- src/` 空） | **本计划接管这两张表的 DDL**（P10 与"删账号保 audit"没有它们就无表可落）⇒ **登记 D-45** |
| **⑤** | 命令计数「19 既有 + 12 新增 = 31」 | 既有 **20**（17 doc + 3 `mm-*`）；`cli.py` docstring 实测写的是「**二十**」 | 新增 **11**，总数 **31 不变**；docstring「**二十**」→「**三十一**」（**不是**「十九」） |

**另有一处 spec 自认的边界**（不是过时，是分工）：

> **P11 的唯一载体 `IN workspace "<ws_id>"` 在 `src/` 零命中**；spec §0 明说 **`IN workspace` 的语法不归本篇**（归 spec-3 §2）。
> ⇒ **P11 拆成两半**：**P11a**（`--list` 不列别人 `private` 区）**本轮可测**；**P11b**（`IN workspace` 上"拒绝 vs 空集"）**本轮 BLOCKED**，依赖 spec-3 的语法 plan。见 T-j。

---

## Task 序（依赖见下表；**不许自行调整**）

| 批 | Task | 内容 | 依赖 |
|---|---|---|---|
| ⓪ | **T-a** | 退出码 3 的载体：`UsageError` + argparse 2→3 + 码表定死 | — |
| ① | **T-b** | **`appdb.py` 的唯一 DDL 出处**（本计划负责的八表 + `request_open` 索引 + 审计触发器 + `config` 播种）+ `principal` + `--init` + 口令 + 记账 helper + `commit.json` 四键回归判据 | T-a |
| ① | **T-c** | session：每 principal 一个文件 + `mm-login` / `mm-logout` + TTL + `store_id` | T-b |
| ② | **T-d** | 命令层鉴权骨架 + **唯一库打开入口** + `--app-db` 全覆盖（逐行命令表） | T-c |
| ② | **T-e** | `workspace` / `current_workspace` + `mm-workspace` 7 模式（`--list` 的**规模**判据落 T-f） | T-d |
| ③ | **T-f** | `member` 语义（`at_seq` 两条路径 / `UNIQUE` 不含 `op` / 就地覆盖）+ `mm-ws-add` / `mm-ws-remove` + 写入守卫 + P3/P4/P7 + `--list` 规模 | T-e |
| ③ | **T-g** | `request` + 三条流程 A/B/C + 幂等 + `mm-request` + P5/P6/P8/P9 | T-f |
| ④ | **T-h** | **`mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete` + `_fetch_raw` + `task_key`** | T-g |
| ④ | **T-i** | `quota`（`subject = principal.id`，只拒次数）+ `config` 阈值生效 | T-h |
| ⑤ | **T-j** | 权限矩阵 + P1/P2/P11a/P12 + `mm-info` + **P11b 的 BLOCKED 登记** | T-i |
| ⑤ | **T-k** | 收口：命令计数与六处清单 + `store_id` 失效处置 + `purge` 条款 + 明确不做 | T-j |

---

> ⚠️ **横切规则（每个"新增 `mm-*`"的 Task 都必须做，不许推给收口）**：
> 每加一条 `mm-*` 命令，**同一个 Task 里**就要同步 `tests/test_cli.py` 的 **5 处清单**（`names` / `main()` 的"可用：…" / 模块 docstring 的名字与**计数** / epilog 两段 / `without_embedding`），否则 `test_the_subcommand_lists_agree_with_the_registry` **立刻红**。
> 涉及的 Task：T-b（`mm-account`）、T-c（`mm-login`/`mm-logout`）、T-e（`mm-workspace`）、T-f（`mm-ws-add`/`mm-ws-remove`）、T-g（`mm-request`）、T-h（`mm-corpus-*` ×3）、T-j（`mm-info`）。

---

## Task T-a：退出码 3 的载体（`UsageError`）

**为什么第一个做**：spec 实施前提 ①。今天 `main()` 只有 0/1，而 **argparse 的用法错误原样返回 2**，而 **2 = `BUSY`（"可重试"）** ⇒ 上层会把一个**语法错误**当成"忙，等会儿重试"。

**Files:** `src/sentidb/cli.py`、`tests/test_cli.py`、`src/sentidb/storage/segment_kind.py`

**步骤**
1. `segment_kind.py` 加 `UsageError(ValueError)`（**单继承 `ValueError`**，不进 `DataDirBusy` 那棵树）。
2. `cli.py` 加**码表常量（唯一一份）**：`EXIT_OK, EXIT_ERROR, EXIT_BUSY, EXIT_USAGE, EXIT_CORRUPT, EXIT_UNSUPPORTED = 0, 1, 2, 3, 4, 5`。
   ⚠️ **六档**（按 `spec-3 §13`「已定」：0 成功 / 1 兜底 / 2 `BUSY` / 3 `USAGE` / **4 `CORRUPT`** / **5 `UNSUPPORTED_FORMAT`**）。**本计划初稿写的四档（`Corrupt ⇒ 1`）是错的，已由 `DECISIONS` D-47 取代。**
3. `main()` 按异常类型映射：`(Busy, DataDirBusy)` ⇒ 2（**两族合并成一条**：它们今天没有可观察差异，分开写会造出"谁必须在前"的**假必要性**）；`UsageError` ⇒ 3；**`Corrupt` ⇒ 4**；**`UnsupportedFormat` ⇒ 5**；其余 `ValueError`/`RuntimeError`/`OSError` ⇒ 1。
   ⚠️ **具体类型必须排在兜底之前**（两族都是 `(ValueError, …, RuntimeError, …)` 的子类）——这是**唯一**承重的顺序约束。
   ⚠️ **`web.py` 也要收敛到同一张码表**（`web.main` 原先把 `DataDirBusy` 落 1，与 CLI 的 2 分叉）⇒ 记作**范围追加**。
   ⚠️ **两族今天都没有可观察差异**（同一句话、同一个码）⇒ **合并成一条即可**，**不许**写成"`Busy` 那条不能省 / 漏了就报 1"——**实测删掉元组里的 `Busy` 仍退 2**（父类 `DataDirBusy` 接得住）。
4. **argparse 的 `SystemExit(2)` 接住转成 `UsageError`**（不许改 argparse 内部常量）。今天 `except SystemExit` 是 `return exc.code` ⇒ 2 原样穿出。
5. **`--help` 仍是 0**（走 `SystemExit(0)`）⇒ 别把 0 也转成 3。
6. **必须同步改写的既有断言（逐个列，不许漏）**：
   | 位置 | 为什么红 |
   |---|---|
   | `tests/test_cli.py::test_query_where_replaces_the_old_filter_flags`（**3 处**） | 它构造"用法错误"场景，现在拿到 3 而不是 2 |
   | `tests/test_cli.py::test_explain_reports_the_same_scan_the_query_executes`（**1 处**） | 同上 |
   | `tests/test_cli.py::test_segments_and_compact_refuse_a_missing_data_dir`（**2 处**） | **缺 `--data-dir` 是 `UsageError` ⇒ 3**，不是 2 |
   | **`tests/test_mm_facade.py:265`**（**1 处**，`assert code == 2, "…argparse 的用法错误 = 2"`，走 `cli_module.main([...--content-ids])`） | 重映射后是 3 |
   ⇒ **共 7 处**，逐处改成 3，并在报告里列出改了几处、每处原值。
   ⚠️ `tests/test_mm_lock.py:259` **不受影响**（子进程自己 `except Busy: sys.exit(2)`），**别去改它**。
7. **必须同步改写的文档（4 处，否则文档与码表自相矛盾）**：
   `cli.py:91`（「退出码只有两种」）· `cli.py:2344`（`--help` epilog「2 命令行用法错误」）· `cli.py:3158`（`main()` docstring）· **`segment_kind.py:49-51`**（它现在自己写着「退出码 2 归 spec-3 的 plan（BLOCKED）」⇒ **本 Task 把它兑现，改掉这句**）。

**判据**
| 判据 | 红的样子 |
|---|---|
| `mm-history --as-of abc`（类型错）⇒ **3** | 不重映射 ⇒ 2 ⇒ 红 |
| 未知子命令 ⇒ **3** | 同上 |
| 库被别的进程锁住 ⇒ **2**，消息含「**数据目录已被占用**」（`lockfile.py` 的实际文案） | 把 `(Busy, DataDirBusy)` 整条删掉 ⇒ 落进兜底 ⇒ **1** ⇒ 红。⚠️ **只删元组里的 `Busy` 不会红**（父类照样接住）——别把这句写成判据 |
| 库损坏 ⇒ **4**（**D-47**：六档按 spec-3 §13；初稿写 1 是错的） | 把 `Corrupt` 映射成 1 或 3 ⇒ 红 |
| **格式不认识**（旧索引 / 旧库）⇒ **5** | 映射成 1 ⇒ 红 |
| **`web.py` 与 `cli.py` 同码**：同一个被占的库，两个入口都 ⇒ 2；同一个坏库都 ⇒ 4 | 两个入口给不同的码 ⇒ 红 |
| `--help` ⇒ **0**（**回归**：`test_cli.py` 已有一条断它） | 把 `SystemExit(0)` 也转 ⇒ 红 |
| 码表**只有一份**：扫 `src/` 里 `return 3` / `SystemExit(3)` 只允许出现在映射处（**可写成 pytest，不必"靠审查"**） | 别处再写字面量 ⇒ 红 |

**变异锚点**：`UsageError` 映射 3→1；去掉 argparse 2→3 重映射。

---

## Task T-b：`appdb.py` 的**唯一 DDL 出处**（本计划负责的八表）+ 引导 + 口令

> **为什么 DDL 全在这一处**：**本计划负责的八张表**（spec §5 的六张 + 本计划接管的 `quota`/`audit`）+ `request_open` 索引 + 审计触发器若分散到 T-e/T-g/T-h，就是**同一契约多份实现**（plan-1 反复踩的病）。**本 Task 建全部；后续 Task 只许用，不许再写 DDL**。
> ⚠️ **但"全仓 DDL 只有一处"不成立**：spec §5 第 135 行自己写着"真值分布是 **6 + 5**"（`annotation` / 导入批次 / `dangling_exception` 也落在 `data/app.db`、归各自 spec）⇒ 本计划接管两张后是 **8 + 3**。**措辞不许写成"唯一一份 DDL"**——那是过度声称。

**Files:** 新建 `src/sentidb/appdb.py`、`src/sentidb/cli.py`、`tests/test_appdb.py`（新）、`tests/test_cli.py`

**步骤**
1. **DDL 按出处逐条写**，写成**一个** `SCHEMA` 常量（本计划负责的八表 + 索引 + 触发器的唯一出处）：
   - **`app.db` 的六张表**：spec §5（`2026-10-25-sentidb-roles-and-workspace.md` 第 137-174 行）——`principal` / `workspace` / `member` / `request` / `current_workspace` / `config`，**外加** `request_open` 部分唯一索引 `WHERE state IN ('pending','approved')`；
     ⚠️ **`principal.id` 收紧为 `AUTOINCREMENT`**（`D-48`：裸 `INTEGER PRIMARY KEY` 会**复用 id** ⇒ `quota` 历史账串到新账号、悬空引用指向另一个人）。**这是对 spec §5 字面的有意偏离。**
   - **`quota`**：**spec-3 §7.1**（`docs/superpowers/specs/2026-10-24-sentidb-commands.md` 第 268 行）——`quota(subject INTEGER, book TEXT, day TEXT, used_cmds INT, used_bytes INT, PK(subject, book, day))`。⚠️ **`book` 列必须保留**（它区分 `cmd` / `bytes` 两本账，少了它两张账会串）。
   - **`audit`**：**spec-3 §7.2**（同一文件第 289 行）——9 列 `id, at, who, cmd, target_kind, target_src_id, seq, affected_rows, note`，**外加本计划的 `principal_id` 列**，以及**"主体已删"标记列**（删账号后 `who` 是快照名、`principal_id` 置 NULL，需要一个布尔/时间列标明"主体已删"）。
   ⚠️ **`quota` 与 `audit` 的出处不是 spec §5**（spec §5 明说这两张归 spec-3）——本计划接管它们的 DDL 是 **D-45**。
   ⚠️ **外键类型必须一致**：`principal.id` 是 **INTEGER** ⇒ `workspace.owner` / `request.requested_by` / `current_workspace.principal` / `quota.subject` / `audit.principal_id` **全部 INTEGER**。spec 第三稿把 `owner` 写成 `TEXT`，那会让每条工作区写入在 `PRAGMA foreign_keys=ON` 下 **FK 失败**。
   ⚠️ **`member.src_id` 是 TEXT**（它是语料的 `src_id`，**不是** `principal.id`）。
⚠️ **别指望"类型写错会插不进去"**——SQLite 按**父键亲和性**转换子键：`owner TEXT` 列里写整数 `1` **照样插入成功、外键也通过**（`typeof='text'`、值 `'1'`）。**唯一可靠的判据是 `PRAGMA table_info` 的声明类型。**（这一句初稿写错过，T-b 实测纠正。）
2. **`PRAGMA foreign_keys=ON`** 在每个连接上开（否则上面的类型约束形同虚设）。
3. `app.db` 路径：缺省 `data/app.db`，**相对仓库根**（从 `__file__` 上溯到含 `pyproject.toml` 的目录，**可注入**）；`--app-db` 覆盖。**不许从当前工作目录猜**。
   **`app.db` 不跟着 store 走**：否则 demo 用 `build/mm_real_v3/mm` 时账号会落进可清理的 `build/`，且 `build/mm_real/mm` 与 `mm.pre_task20` 会共用同一个 `app.db`。
4. **`config` 默认值播种**（**在本 Task 播**，否则 T-e/T-i 读不到）：配额阈值（`cmd`：500/日、10,000/月）、规模上限（每区 1,000 key、每人 20 区）、**字节账的 1 GiB**（⚠️ **只记账不拒绝**，但阈值要播，否则 spec §9 那个数没落点）。**阈值只从 `config` 读，不吃环境变量**（唯一例外是 session TTL）。
5. `pwd_hash = sha256(salt ‖ pwd)`；`salt` 随机；**不许有默认口令**。
6. `mm-account --init <name>`：**仅当 `principal` 表为空**可用，**不要求登录**（这是"未登录不许跑 `mm-*`"的**唯一**豁免）；口令由 `--password` 或**环境变量 `SENTIDB_PASSWORD`** 给。
   ⚠️ **`--add` / `--list` / `--remove` 不在本 Task**（它们"仅 admin"，而 ① 批还没有 session ⇒ 判据做不出）⇒ **挪到 T-d**（鉴权骨架之后）。本 Task 只建 `--init`。
7. **删账号的清理函数**（`_purge_principal(conn, principal_id)`）：`workspace`/`member`/`current_workspace`/`request` 行**一并删**，**删其 session 文件**，`audit` 行**保留**（`who` 快照成名字 + **"主体已删"列置位**），`quota` 历史账**保留**。**本 Task 只建函数**；调用它的命令（`mm-account --remove`）在 **T-d**。
8. **没有迁移**：`app.db` 与上述表今天**根本不存在** ⇒ DDL 直接定死，不写 `ALTER`/版本迁移。
9. **记账 helper 也在本 Task**（**否则依赖倒置**：T-f/T-g 在 ③ 就要"扣配额"，而 `quota` 表到 T-i 才建）：提供 `_charge_command(conn, principal_id, day)`（`used_cmds += 1`）与 `_record_bytes(conn, principal_id, day, n)`，**只记账、不判阈值**；阈值与拒绝策略在 T-i。

**判据**
| 判据 | 红的样子 |
|---|---|
| **`app.db` 的 DDL 只有一处**：`CREATE TABLE` 在 `src/` 里**只允许出现在 `appdb.py`**（**范围要说清**：`src/sentidb/relational/store.py` 建的是**另一个库** `data/relational.db`，不在本条范围内 ⇒ 判据要按"表名属于 app.db 那八张"来断，**不是** `git grep -c 'CREATE TABLE' -- src/ == 0`——那个数今天就是 **1**，写死 0 会**永远绿不了**） | 在 T-e/T-g/T-h 各写一段 app.db 的表 ⇒ 红 |
| **`quota` 有 `book` 列**；**`audit` 有 9 列 + `principal_id` + "主体已删"列** | 少 `book` ⇒ 两张账串；少 `principal_id` ⇒ `who` 不可信 ⇒ 红 |
| 空表 ⇒ `--init` 成功；**非空表** ⇒ 拒绝（3） | 不判空表 ⇒ 谁都能重置引导 ⇒ 红 |
| 无 `--password` 也无 `SENTIDB_PASSWORD` ⇒ 3，**且不建库文件** | 有默认口令 ⇒ 红 |
| **FK 类型**：`owner` / `requested_by` / `current_workspace.principal` / `quota.subject` / `audit.principal_id` 的**声明类型是 INTEGER**（断 `PRAGMA table_info`，**不是**断"插不进去"——SQLite 按父键亲和性转换，写整数 `1` 进 TEXT 列照样成功）；另加行为侧"悬空 id 被拦" | 声明类型断言红 ⇒ 红；或写名字 `'alice'` 进 TEXT 列 ⇒ FK 失败 |
| **`member.src_id` 是 TEXT**：**必须用数字形状** `'777'`（INTEGER 列会存成 `777`，`'answer:777'` 这种非数字串存不进 INTEGER 列、读回仍是 str ⇒ **只断它不会红**）+ 声明类型断言 | 声明类型红 / `'777'` 读回变 int ⇒ 红 |
| `app.db` 缺省路径**相对仓库根**（**判据要注入临时目录**，否则第二次跑会撞"非空表"） | 用 cwd ⇒ 换目录就换库 ⇒ 红 |
| **`config` 有那五个默认值**（配额两条 + 规模两条 + 字节 1 GiB） | 不播种 ⇒ T-e/T-i 读不到 ⇒ 红 |
| **`_purge_principal` 的行为**（直接调函数测）：删账号 ⇒ `member`/`workspace`/`request`/`current_workspace` **全没**；`audit` 行**还在**且 `who` 是名字、"主体已删"置位；`quota` 历史账**还在** | 连带删 `audit`/`quota` ⇒ 红 |
| **`commit.json` 四键回归**：`head`/`next_seq`/`committed_rows`/`source_commit_seq` 都在（前提②） | 被误删 ⇒ P1/P4 恒绿 ⇒ 红 |

**变异锚点**：`--init` 去掉空表判定；`owner` 类型改 TEXT；`config` 不播种；`_purge_principal` 连带删 `audit`。

---

## Task T-c：session（每 principal 一个文件）+ 登录/登出 + TTL

**Files:** `src/sentidb/appdb.py`、`src/sentidb/cli.py`、`tests/test_session.py`（新）

**步骤**
1. `mm-login` 写 **`<app-db 目录>/.sentidb/<principal_id>.session`**（**每 principal 一个文件**——单文件会让后登录者**静默顶替**前一个人，那是**越权**）。
2. session 内容**只有** `principal_id` / `store_id` / `expires_at`；**不放口令**。
3. `store_id = sha256(store 绝对路径)[:12]`，由 `mm-login` 写进 session；登录时 `session.store_id` 与当前 `--store` 不符 ⇒ `UsageError`。
4. TTL：常量 **32 天**，**可注入**（`SENTIDB_SESSION_TTL`）；过期判定 `expires_at <= now`。
5. **过期与"未登录"同码（3）但消息必须不同**（过期含 `session expired`）。
6. `mm-logout` 删**本 principal** 的 session 文件。

**判据**
| 判据 | 红的样子 |
|---|---|
| 两个 principal 各自登录 ⇒ **两个文件都在**，各自读到自己的身份 | 单文件 ⇒ 后者顶替 ⇒ 红（**越权**） |
| TTL 注入 1 秒 ⇒ 过期返回 **3** 且含 `session expired`；**未登录**的消息**不含**它 | 同文案 ⇒ 用户分不清 ⇒ 红 |
| session 文件里**没有口令**（**读文件内容断言**：三个键之外没有 `pwd`/`hash`/`salt`） | 放了口令 ⇒ 红 |
| `store_id` 与 `--store` 不符 ⇒ 3 | 不校验 ⇒ 一个 `app.db` 服务多个库 ⇒ 红 |
| 登出后该 principal ⇒ 3；**另一个不受影响** | 删整个目录 ⇒ 红 |

**变异锚点**：session 改单文件；过期判定 `<` 而非 `<=`；`store_id` 不校验。

---

## Task T-d：命令层鉴权骨架 + **唯一库打开入口** + `--app-db` 全覆盖

**Files:** `src/sentidb/cli.py`、`tests/test_authz.py`（新）、`tests/test_cli.py`

**步骤**
1. **只覆盖带 `mm-` 前缀的命令**。doc 库 **17 条**（`import` `analyze` `query` `search` `hybrid` `update` `delete` `info` `rebuild` `events` `timeline` `docs` `segments` `compact` `migrate` `explain` `relational`）**不在本模型内**——它们没有 `--app-db`/`--store`，定位不到 session。
2. **豁免集合**（**D-50**，本计划初稿写的"唯一豁免 = `--init`"是**逻辑错误**）：`mm-account --init`（仅空表）+ **`mm-login` + `mm-logout`**。
   ⚠️ **为什么必须豁免 login/logout**：门挂在 `mm-login` 上 ⇒ 引导完第一个 admin 之后**谁也登不进来**（"登录要求先登录"自我封闭）；门挂在 `mm-logout` 上 ⇒ T-c 的「`session expired`」与「≥2 有效」两句**不可达**（它们正是 `mm-logout` 的出口）。
3. **唯一库打开入口**（spec §6.1 点名的"结构判据"）：`mm-*` 的 handler 一律经 `_open_mm_store(args)` / `_open_app_db(args)`，**不许**各自 `MultiModelStore(...)`。
   **今天 `cli.py` 里有 4 处 `MultiModelStore(`**，口径要写清：
   | 位置 | 性质 | 怎么处理 |
   |---|---|---|
   | `_mm_library_dim`（mm-query/mm-hybrid 共用的探维 helper） | **承重设计**：它**故意开两次**（探维 + 真查） | **并进 `_open_mm_store`**（入口内部允许开一次；探维改走同一个入口返回的 handle） |
   | `_cmd_mm_hybrid` / `_cmd_mm_query` / `_cmd_mm_history` | handler 各自开 | 全部改走入口 |
   ⇒ **完成标准是"`cli.py` 里 `MultiModelStore(` 的命中数 == 入口函数内部的那些"**，**不是**字面的 0。**报告里要写清最终是几处、各在哪。**
4. **逐行落命令表**（spec §6.1 那 15 行）：每条 `mm-*` 的 `--store` / `--app-db` 按表实现——
   - **所有 `mm-*` 都接受 `--app-db`**（session 要它定位）；
   - 需要语料的**还要 `--store`**；
   - `--data-dir` **一条都不许有**。
   ⚠️ 只做"`--store` 或 `--app-db` 之一"是**不够**的：会建出只有 `--store` 的 `mm-*`，session 定位不到而判据全绿。
5. **每加一条 `mm-*`，必须同步 `tests/test_cli.py` 的 5 处清单**（否则 `test_the_subcommand_lists_agree_with_the_registry` 立刻红，且**不能推给收口 Task**）：
   `names` 硬清单（约 2497-2505）/ `main()` 的"可用：…"（约 2512）/ 模块 docstring 的名字与**计数**（约 2516/2519）/ epilog 两段（约 2524/2535）/ `without_embedding`（约 2529-2533）。
   ⚠️ **`without_embedding` 的现状已经是"手写期望 + 同时算出实际集合便于 diff"**（约 2529 算实际、2531-2533 与字面量比对）⇒ 它**不是**"恒真"，**别去"修"它**；只需**手写**加进新命令的名字。这条是**回归**，不是新能力。
6. **每条 `mm-*` 在自己的 Task 里就挂上 `--store` / `--app-db`**（别等本 Task 的"逐行落命令表"——那时命令还不存在，会变成**对空对象写判据**）。本 Task 只做**对账**。
7. **`mm-account --add / --list / --remove` 归本 Task**（从 T-b 挪来，因为"仅 admin"要 session）：`--add` / `--list`；`--remove` 调 **T-b 的 `_purge_principal`**。**删最后一个 admin ⇒ `UsageError`**（否则表非空 ⇒ 引导永久失效，库只能读）。
8. **权限矩阵里之前没判据的 4 格，本 Task 补上**：user 跑 `mm-account --add`/`--remove` ⇒ 3；user 跑 `mm-request --approve`/`--reject` ⇒ 3；user 对**别人的区** `mm-ws-add`/`mm-ws-remove` ⇒ 3；user 对**别人的 `shared` 区** `mm-ws-add` ⇒ 3（只读）。

**判据**
| 判据 | 红的样子 |
|---|---|
| 未登录跑任一 `mm-*`（除 `--init`/`mm-login`/`mm-logout`）⇒ **3**，消息含"先登录"/`mm-login`。⚠️ **前提是 `app.db` 存在**：`app.db` 不存在时文案是「app.db 不存在…先用 `mm-account --init`」（**那才是对的下一步**，让它"先登录"是错的）⇒ 判据要**分这两种前置状态**各断一条 | 漏拦某条 ⇒ 红；`app.db` 不存在时却报"先登录" ⇒ 红 |
| doc 库 17 条在**未登录**下照常工作 | 顺手拦了 doc 命令 ⇒ 红 |
| **handler 里不再有 `MultiModelStore(`**（`_mm_library_dim` 也并进入口；最终命中数 == 入口内部数量，报告写清） | handler 各自 new ⇒ 红 |
| **每条 `mm-*` 都有 `--app-db`**（逐条断言，不是"至少一个"） | 只有 `--store` ⇒ session 定位不到 ⇒ 红 |
| 每条 `mm-*` **都没有 `--data-dir`** | 有 ⇒ 库域语义被搅乱 ⇒ 红 |
| **5 处清单与实际注册表一致**（`without_embedding` **回归**，只许加名字，不许改成"从注册表生成"） | 从注册表生成期望 ⇒ 恒真 ⇒ 红 |
| **`--app-db` 判据是 registry 驱动**：遍历**注册表里每一条 `mm-*`**，断言它接受 `--app-db`（**不许写死 8 个名字**，否则 T-e…T-j 新造的命令不受覆盖） | 手写列表 ⇒ 新命令漏检 ⇒ 红 |
| **`--store` 判据也 registry 驱动**：遍历 spec §6.1 表里"需要语料"的那些，断言它们有 `--store`（`mm-account`/`mm-logout` 除外） | 漏一条 ⇒ 红 |
| **`mm-account --add`/`--remove` 仅 admin**；user ⇒ 3 | 不判角色 ⇒ 红 |
| **删最后一个 admin ⇒ 3，且该行仍在**（从 T-b 挪来） | 允许删 ⇒ 红 |
| **矩阵格**：本 Task **只做 `mm-account --add`/`--remove` 两格**（命令已存在 ⇒ 可判）；**另外三格**（user → `mm-request --approve`/`--reject`、user → 别人的区 `mm-ws-add`/`mm-ws-remove`、user → 别人 `shared` 区的 `mm-ws-add`）**依赖 T-f/T-g 才存在的命令** ⇒ **登记 D-51"判据待 T-f/T-g 落地"**，**不许写恒红/恒真判据** | 写恒红判据 ⇒ 红；假装做了 ⇒ 红 | | 任一格放行 ⇒ 红 |

**变异锚点**：去掉 `--init` 豁免；某条 `mm-*` 绕过唯一入口；某条 `mm-*` 少 `--app-db`。

---

## Task T-e：`workspace` / `current_workspace` + `mm-workspace` 7 模式

**Files:** `src/sentidb/appdb.py`、`src/sentidb/cli.py`、`tests/test_workspace.py`（新）

**步骤**
1. `ws_id = "ws_" + 8hex`；`owner` = 当前 principal；`UNIQUE (owner, name)`；**`--create` 不自动切过去**。
2. **7 个模式**：
   - `--list`：**主工作区（合成一行，`ws_id=NULL`）+ 自己的区 + `shared` 给自己的区**，标当前区、**规模**；**不列别人 `private` 区**；
   - `--create <name>`；`--select <ws_id>`（**`--select main` ⇒ 写 `ws_id=NULL`**）；
   - `--rename` / `--delete`：**仅 `owner`**（**admin 也能删**，但不能替别人改内容）；删只删 `member`/`workspace`/相关 `current_workspace` 行，并把指向它的 `pending` 申请置 `rejected`；
   - `--share` / `--unshare`：`visibility` 在 `private` ↔ `shared` 间改，**仅 `owner`**（**没有它 `shared` 永远写不出来 ⇒ P11a 的绿分支不可达**）。
3. **寻址只认 `ws_id`**（`name` 可跨 owner 重名，仅用于显示）。
4. **规模上限**：每区 ≤ **1,000** key、每人 ≤ **20** 区，**从 `config` 读**（T-b 已播种），超限 ⇒ `UsageError`。
   ⚠️ **每区 1,000 key 依赖 `member` 的 `op` 语义（T-f 才定义）** ⇒ T-e 只做"每人 20 区"；1000 key 那条**登记 D-53**（判据待 T-f）。
   ⚠️ **退化语义的边界要说准**（T-e 实测纠正）：`member` 的 `UNIQUE (ws_id, kind, src_id, at_seq)` **不含 `op`** ⇒ **同一个 `at_seq` 只能有一行**（就地 UPDATE）⇒ **"同一 head 内 add→remove"根本不可表示**。所以"按 `op='add'` 的行数算规模"的多算**只发生在跨 `at_seq`**（add@8 + remove@9 ⇒ 行数 1、真成员集空）。**初稿把这两种情况混成一句，是错的。**
5. `current_workspace` 优先级：命令行 `--workspace`（覆盖，**不改表**）→ 表里当前 principal 那行 → `ws_id IS NULL` = 主工作区 → **一行都没有 ⇒ 主工作区（不是 `UsageError`）**。
   ⚠️ **`--workspace` 覆盖是 P12 的载体**（`IN workspace` 语法不存在）⇒ **本 Task 必须让 `mm-query` / `mm-hybrid` 接受 `--workspace <ws_id>`**，并给判据。

**判据**
| 判据 | 红的样子 |
|---|---|
| `--create` 后 `current_workspace` **未变** | 自动切过去 ⇒ 红 |
| `--list` 里**看不到**别人 `private` 区；能看到 `shared` 给自己的 | 漏过滤 ⇒ 红 |
| `--select main` 后 `ws_id IS NULL`，且**主工作区那一行**在 `--list` 里 | 写空串/删行 ⇒ 红 |
| 非 owner 的 user 调 `--rename`/`--delete`/`--share` ⇒ 3；**admin 能 `--delete` 但不能 `--rename` 别人的** | admin 能改内容 ⇒ 红 |
| 删区 ⇒ 指向它的 `pending` 申请变 `rejected` | 留 `pending` ⇒ `request_open` 卡住 ⇒ 红 |
| 第 **21** 个区 ⇒ 3（阈值从 `config` 读） | 写死/吃环境变量 ⇒ 红 |
| 一行 `current_workspace` 都没有 ⇒ 落到主工作区，**不报错** | 报 3 ⇒ 红 |
| **`--workspace <ws_id>` 覆盖生效**：`mm-query --workspace <ws>` 只返回该区成员；**且 `current_workspace` 表未被改**（覆盖≠切换） | 顺手写表 ⇒ 红 |
| **`ws_id` 形状**：`--create` 产出 `ws_` + 8 hex（正则断言） | 用自增数/名字当 id ⇒ 红 |

**变异锚点**：`--list` 不按 `visibility` 过滤；`--delete` 不清 `pending`；区上限写死。

---

## Task T-f：`member` 语义 + `mm-ws-add` / `mm-ws-remove` + 写入守卫

**Files:** `src/sentidb/appdb.py`、`src/sentidb/cli.py`、`tests/test_member.py`（新）

**步骤**
1. **`UNIQUE (ws_id, kind, src_id, at_seq)`——不含 `op`**（T-b 已定）。⚠️ 含 `op` 会让"同一 head 窗口内 移出→移回"撞唯一约束 ⇒ 只能 `INSERT OR IGNORE` ⇒ 按"最后一条 `op`"算出**仍是 remove** ⇒ **命令报成功、成员却不在集合里**，且没有判据看得见。
2. **`at_seq` 两条路径分开写**：
   | 路径 | 顺序 | `at_seq` |
   |---|---|---|
   | **取景**（`mm-ws-add` 成员分支 / `mm-ws-remove`） | **读一次 `head`** → 同一次里做守卫判定 + 定 `at_seq` → 写成员行 | = 那次读到的 `head` |
   | **审批·抓取** | 提交语料 → **读 `head`** → 守卫判定（实体**已存在**）→ 写成员行 | = 提交后的 `head` = `request.seq` |
   ⚠️ "同一次读"**只约束取景路径**；审批路径**没有锁** ⇒ `at_seq > request.seq` 合法 ⇒ **判据是 `at_seq >= request.seq`，不是等号**。
3. **成员集语义**（按 `head` 是状态表）：取所有 `at_seq ≤ s` 的行，按 `(at_seq, m_id)` 升序，对每个 `(ws_id, kind, src_id)` 保留**最后一条** `op`；`op='add'` 即在集合里。**`m_id` 只用于"同一 head 内多个 key 的稳定输出序"**，不用于判定唯一性。
4. **写入守卫**（**不是全称不变量**）：`mm-ws-add` 不许把主库**没有**的 key 写进 `member`（撞上就转申请）；但**已存在的成员行不因主库变化而失效**（admin 合法删掉被引用实体后，成员行**保留**，该 key 按墓碑不可见）。
   ⚠️ 写成「∀ key ∈ member: key 在主库有活行」会与**合法**的 `mm-corpus-delete` 冲突 ⇒ 任何校验恒红。**K1–K6 的范围限于语料表**，`app.db` 不在 `references_to()` 可达集内。
5. **`follow`（边）不进工作区** ⇒ `mm-ws-add follow …` 直接 `UsageError`（否则恒转申请、每次扣配额）。
6. **分支顺序钉死**：**先判"主库有没有" → 再判重 → 再扣配额 → 再插申请**。
   ⚠️ **本 Task 只做"分支判定 + 守卫"**；**流程 B 的实现归 T-g**（`request` 表那时才有）——**不许在这里也写一份**（本计划禁止"同一契约多份实现"）。配额用 **T-b 的 `_charge_command`**。
7. **成员路径幂等**：当前 `head` 下该 key 的最后一条 `op` 已是目标态 ⇒ **不写**。
8. **`--list` 的规模**（T-e 欠的）：`--list` 的"规模"= 该区成员集里 `op='add'` 的 key 数（用第 3 步的语义算，**不许**直接 `COUNT(*)`）。

**判据**
| 判据 | 红的样子 |
|---|---|
| 夹具先做 **7 次提交**把 `head` 钉成 7，再 `mm-ws-add` ⇒ `at_seq == 7` 且**前后 `head` 都是 7** | 写 6 或 8 ⇒ 红 |
| 同一 head 内 移出→移回 ⇒ **成员在集合里** | `UNIQUE` 含 `op` + `INSERT OR IGNORE` ⇒ 报成功但不在集合 ⇒ 红 |
| **P3**：加入/移出只改 `member`（语料零字节变动） | 顺手动语料 ⇒ 红 |
| **P4**：主库无 ⇒ 转申请；**没有新的 `op='add'` 行** | 先加成员再申请 ⇒ 红。⚠️ 断言是"**没有新的** `op='add'` 行"，**不能**写"该 key 不在 `member`" |
| **P7**：撞主库没有的 key ⇒ `member` 行数不变；**且**已存在成员行在实体被删后**保留** | 前者"先加再申请" ⇒ 变；后者"删实体清 `member`" ⇒ 变 ⇒ 红 |
| `mm-ws-add follow …` ⇒ **3**，且**配额未扣** | 转申请 ⇒ 每次扣配额 ⇒ 红 |
| 幂等：连续两次同一 key ⇒ `member` **只多一行**（或零行） | 每次追加 ⇒ 红 |
| `--list` 的规模**按成员集语义**算（移出后不计） | `COUNT(*)` ⇒ 把 remove 行也算进去 ⇒ 红 |
| 第 **1001** 个 key ⇒ 3 | 写死/吃环境变量 ⇒ 红 |

**变异锚点**：`UNIQUE` 加 `op`；`at_seq` 取"写之前再读一次"；`follow` 走转申请；规模用 `COUNT(*)`。

---

## Task T-g：`request` + 三条流程 + 幂等 + `mm-request`

**Files:** `src/sentidb/appdb.py`、`src/sentidb/cli.py`、`tests/test_request.py`（新）

**步骤**
1. **流程 A（取景加入·主库有）**：校验有活行 → `member(op='add')` → **主库零字节变动**。
2. **流程 B（取景加入·主库无）**：写 `request(pending, ws_id, task_key)` → 返回 `request_id`；`head` **不变**；该 key **不进** `member`；配额 +1（**T-b 的 `_charge_command`**）。
3. **流程 C（admin `--approve`）**：
   1. `request.ws_id` 那个区还在？不在 ⇒ `rejected` + `note`；
   2. **先查主库**：已有 ⇒ 直接 `done` + 自动 join（**不再抓取**，`request.seq` **保持 NULL**）；
   3. 否则 `approved` → 用 `request.task_key` 走 `_fetch_raw`（T-h 建）→ 提交入库（`seq` = 批准那一次）→ `done` 记 `seq`；
   4. **提交之后**读 `head` → 守卫（实体已在）→ 写 `member(op='add', at_seq = 该 head)`；
   5. 失败 ⇒ `failed` + `note`，**不写语料**。
4. **申请路径幂等**：`(store_id, requested_by, kind, src_id)` 已有 `pending`/`approved` ⇒ 返回**同一** `request_id`，**不看 `at_seq`**；**命中时必须打印它的 `state`**。
5. `mm-request --mine` / `--cancel`（仅申请人、仅 `pending` ⇒ `cancelled`，放行 `request_open`；**`used_cmds` 不退**）；admin `--list` / `--reject`。
6. **跨库半完成**：`approved` 是**可续跑**中间态。**重入顺序钉死为**（`D-58 ③`，T-g 实测确认）：
   1. **先看 `request.seq` 是否已落** —— 已落 ⇒ **保留那个 `seq`**、**只补成员行**（**字节账已在 progress 那一次提交里记过，join 不再记**；**不许**重抓、**不许**把 `seq` 改写成新的 head）；
   ⚠️ **两阶段提交的形状**（`D-58 ③`，T-g 的 R1 落地）：`ingest_raw` 提交语料 ⇒ **立刻**单独提交 `approved + seq + 字节账`（progress 一次提交）⇒ 再落 `done + member`（第二次提交）。**所以"成员行写失败"回滚的是第二笔，`seq` 与字节账保留。**
   2. `seq` 为 NULL **且** 实体已在主库 ⇒ 当第 2 步走（`seq` **保持 NULL**）；
   3. 否则重抓。
   ⚠️ **初稿写"先看主库有没有"是错的**：`seq` 已落但成员行未写的那种半完成态，必须靠 `seq` 认出来；只看主库会把它误判成"主库已有"⇒ 丢 `seq` 与字节账。
7. **`task_key` 的来源与构造**：`request.task_key` 形如 `<prefix>__<endpoint>_p<n>`（与 `state.db.tasks` 的 key 同形）。**没有它，`answer` 这类实体变不出可抓的 URL**（答案要 question id）。**`mm-ws-add` 转申请时必须算出并落库**。

**判据**
| 判据 | 红的样子 |
|---|---|
| **P5**：实体首次出现于**批准那一次**的 `seq` ⇒ `AS OF (seq−1)` **查不到** | `seq` 记成申请那一次 ⇒ 查得到 ⇒ 红 |
| **P6**：批准后 `request.ws_id` 那个区**自动出现**该 key，且 `at_seq >= request.seq` | 写成 `at_seq == 申请时 head` ⇒ 小于 `request.seq` ⇒ 红 |
| **P8**：同一 key 连申请两次 ⇒ `request` **只有一行**，且**第二次打印了 `state`** | 每次新建 ⇒ 两行；不打印 `state` ⇒ 红 |
| **P9**：批准时主库**已有** ⇒ **不抓取**（注入"一调就抛"的 `_fetch_raw`） | 被调用即红 |
| `--cancel` 后同一 key **可重新申请** | 索引没放行 ⇒ 红 |
| 区被删后 `--approve` ⇒ `rejected` + `note`，**不抓取** | 照抓 ⇒ 红 |
| `--approve` 抓取失败 ⇒ `failed` + `note`，**语料零字节变动** | 写了一半 ⇒ 红 |
| **`task_key` 落库且形状对**（`<prefix>__<endpoint>_p<n>`） | 落 NULL / 乱拼 ⇒ 抓取无输入 ⇒ 红 |

**变异锚点**：`seq` 记成申请时；`at_seq ==` 代替 `>=`；幂等按 `at_seq` 查；`task_key` 落 NULL。

---

## Task T-h：`mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete` + `_fetch_raw`

> **为什么单列一个 Task**：spec §6.1 命令表里这三条是**新增命令**，且 **P1 / P12 / P2 的被测对象就是它们**。前一版计划只在判据里引用、没有 Task 去建 ⇒ **P1 无对象、T-k 的"31 条"实际只有 28**。

**Files:** `src/sentidb/corpus.py`（新，放 `_fetch_raw`）、`src/sentidb/cli.py`、`tests/test_corpus_cli.py`（新）、**`tests/test_member.py`**（"admin 删掉被引用实体后成员行保留"的夹具在这里）、**`tests/test_request.py`**（审批路径的抓取用它）、`tests/test_cli.py`（5 处清单）

**步骤**
1. **`mm-corpus-add <kind> <src_id>`**（**仅 admin**）：走 `_fetch_raw(task_key)` 抓取 → 提交入库。
2. **`mm-corpus-update`**（**仅 admin**）：再观测（抓取 + 提交）。
3. **`mm-corpus-delete`**（**仅 admin**）：删语料实体，**走 K1–K6 级联**（级联归 spec-2 §4，本计划只调用既有实现）。
4. **`_fetch_raw(task_key) -> bytes`**：**模块级唯一函数**（spec 说"待造"）。用例**一律注入 fake**，真联网只允许手工验收。
   ⚠️ "只许有一个"**不可判** ⇒ 本轮**降为约定**，不假装它是判据（同 D-06）。
5. 三条命令都要有 `--store` 与 `--app-db`（T-d 的逐行表）。
6. **`task_key` 的构造函数也落在 `src/sentidb/corpus.py`**：`make_task_key(kind, src_id) -> str`。
   ⚠️ **唯一现成实现是 `scripts/crawl_zhihu.py:216-217`** 的 `f"{user_id}__{kind}_p{page}"`，而 `src/` 铁律**不许 import `scripts/`** ⇒ **必须在 `src/` 里新落一份**，并用**形状正则判据**钉住（`<prefix>__<endpoint>_p<n>`）。

**判据**
| 判据 | 红的样子 |
|---|---|
| **P1**：user 跑 `mm-corpus-delete` ⇒ **3**，消息含"权限"且**不含** `session expired`/`mm-login` | 忘了登录 ⇒ 得到"未登录" ⇒ 靠文案区分；**拒绝前已写一个字节 ⇒ 红** |
| **P1 的"什么都没写"读数**：拒绝前后**语料字节数 + `head` + `commit.json` mtime** 都不变（**不许用恒真读数**，如 `orphan_tail_bytes()`） | 先写后拒 ⇒ 红 |
| admin 跑三条 ⇒ 成功，且 `mm-corpus-add` 后 `AS OF` 查得到 | 只建了 parser 没接线 ⇒ 红 |
| **`_fetch_raw` 被注入 fake**：三条命令都走它（不是各自联网） | 各自 `requests.get` ⇒ 红 |
| `mm-corpus-delete` 走**既有级联**（K1–K6），不自己写删除逻辑 | 自己写一套 ⇒ 红 |
| **`make_task_key` 形状**：`make_task_key("answer","777")` 匹配 `^.+__.+_p\d+$` | 乱拼/NULL ⇒ 抓取无输入 ⇒ 红 |

**变异锚点**：`mm-corpus-*` 不判角色；`_fetch_raw` 被绕过；`mm-corpus-delete` 不调级联。

---

## Task T-i：`quota`（`subject = principal.id`，只拒次数）

**Files:** `src/sentidb/appdb.py`、`src/sentidb/cli.py`、`tests/test_quota.py`（新）、`tests/test_member.py`（拒绝点在 `mm-ws-add`）、`tests/test_request.py`（拒绝点在 `--approve`）

**步骤**
1. **`quota.subject = principal.id`**（**不是** `observed_by` 的自报字符串——换一个自报值就是一套新额度，P10 可被一条参数绕过）。
   ⚠️ **`quota` 今天在 `src/` 与 `tests/` 都是 0 命中** ⇒ 不是"改"，是 **T-b 新建**（D-45）；本 Task 只加**阈值读取与拒绝**。
2. 两张账：`used_cmds`（**转申请那一刻 +1**，记**申请日**，**会拒绝**：500/日、10,000/月）；`used_bytes`（抓取完成后回填，记**申请日**，**不会拒绝**）。**记账调用 T-b 的两个 helper**。
3. ⚠️ **字节账不拒绝**：唯一拒绝点在转申请那一刻，那时字节数还不知道 ⇒ "1 GiB 就拒绝"是**永远红不了的条款**。
4. **阈值只从 `config` 读**（T-b 已播种）；**session TTL 是唯一走环境变量的例外**。
5. **原子性按流程分两段**（spec §9 的"三件套"在这两条流程里**不存在**：流程 A 不扣配额、B 不写成员行、C 不新增命令次数 ⇒ 照抄会写出恒红判据）：
   | 流程 | 同一 `BEGIN IMMEDIATE` 里必须一起落的 |
   |---|---|
   | **B（转申请）** | 扣 `used_cmds` + 写 `request` 行 |
   | **C（审批抓取）** | ⚠️ **这一格被 `D-58 ③` / `D-60` 取代**：T-g 的 R1 把 C 段拆成**两笔**（`progress` 一笔：`approved + seq + 字节回填`；`join` 一笔：`done + member`），**因为合成一笔会让"语料已提交、成员行未写"那个中间态不可恢复**（续跑路径会变成死代码）。⇒ **C 段的原子性判据钉 `progress` 那一笔**（seq / 字节 / 状态三者一起落或一起不落），**不许**要求"member + state + 字节同一笔" |
   ⚠️ spec §9 原文的"扣配额 + 写申请 + 写成员行三件套"**记进 `DECISIONS`**（D-46）说明它在这两条流程里被拆成两段，**不是漏做**。
   **注入点**：在 `appdb` 里加**两个**可注入钩子（默认 `None`）——`_after_charge`（B 段：扣账之后、写 `request` 之前）与 `_after_ingest_progress`（C 段：`progress` 那笔的 `seq`/字节写入之后、commit 之前）。用例把它们设成"抛异常"，用来证明**那一段**的原子性：
   - **B 段** ⇒ 配额与申请**都不落**；
   - **C 段** ⇒ **`progress` 那笔**（`seq` / 字节）一起回滚（⚠️ **不是**"成员行/状态/字节都不落"——`join` 是**另一笔**，见上一格）。

**判据**
| 判据 | 红的样子 |
|---|---|
| **P10**：`config` 注入 `{cmd:1}` ⇒ 同一 user 申请**第二个不同 key** ⇒ 拒绝且消息**含**模板 `配额不足：剩余 0 次`（⚠️ **不是"打头"**：`UsageError` 统一加前缀「用法错误：」⇒ 行首永远不是模板本身）| 额度记在自报字符串上 ⇒ 换自报值绕过 ⇒ 红；admin 批准时误扣 user ⇒ 红 |
| 阈值从 `config` 读：改 `config` **立刻生效** | 写死常量 ⇒ 红 |
| `used_bytes` 回填后**没有任何拒绝路径**（一条"超 1 GiB 仍能申请"的用例） | 拿字节数拒绝 ⇒ 红 |
| **B 段的同一事务**：`_after_charge` 抛 ⇒ 配额/申请**两者都不落** | 分两次提交 ⇒ 半完成 ⇒ 红 |
| **C 段的同一事务**（按 `D-60`）：`_after_ingest_progress` 抛 ⇒ **`progress` 那笔**（`seq` / 字节）一起回滚 | 在 `seq` 与字节之间插 commit ⇒ 半完成 ⇒ 红 |
| **字节账记的是【申请日】**（不是抓取日）：把 `request.requested_at` 改成过去某天、今天审批 ⇒ 字节账 `day` 是**那天** | 记抓取日 ⇒ 红。⚠️ **必须用"跨日"造**：同日抓取时"申请日"与"抓取日"**同值** ⇒ 同日夹具**区分不了** |
| **命令账记的是【申请日】**：`create_request` 的 `day` 取自 `business_day()`，**不是**调用方传入的常量 | 写死常量 ⇒ 跨日求和用例红 |
| **判重先于扣配额**（spec §6.2 明写理由）：`config` 注入 `{cmd:1}` + **同一 key** 申请两次 ⇒ **仍返回同一 `request_id` 且不报"配额不足"**（若先扣配额，第二次会被拒 ⇒ 红） | 顺序反了 ⇒ 第二次报配额不足 ⇒ 红 |

**变异锚点**（**M01–M12，共 12 条**，落 `scripts/mutation_line6_quota.py`；⚠️ **初稿只列了 3 类，实现时补到 12 条**）：
配额记到固定 principal（不是 `principal.id`）/ 阈值写死 / 扣配额与写申请分两个事务 / 拒绝点挪到查重**之前** / `used_bytes` 也参与拒绝 / 月额度写死 / 月额度不按 `substr(day,1,7)` 分组 / 扣账后插 `commit` / `progress` 落字节后插 `commit` / `_quota_used` 去掉 `AND day=?`（**必须用 `COALESCE(SUM(...),0)`，否则是"崩杀"不是"语义杀"**）/ 配额判定挪到取锁**之前**（并发双扣）/ 流程 B 的 `day` 写死 / 字节账记**抓取日**（不是申请日）。

---

## Task T-j：权限矩阵 + P1/P2/P11a/P12 + `mm-info` + P11b 登记

**Files:** `src/sentidb/cli.py`、`src/sentidb/appdb.py`、`src/sentidb/multimodel.py`、`tests/test_authz.py`、`tests/test_cli.py`

**步骤**
1. **权限矩阵逐格实现**（spec §4）：admin 全权；user 对主工作区**只读全见**；user 对自己的区**可加/移出/改可见性**；user 对别人的区**仅 `shared` 可读**；未登录 ⇒ `mm-*` 全拦（除 `--init`）。
   - 矩阵里 **"从区里移出" admin ✓**（admin 也能移出）—— 逐格实现时别漏这一格。
     ⚠️ **范围（T-k 订正，见 `DECISIONS.md` 的 D-63）**：这一格是「**admin 对自己 / 自己建的区**」；**对别人的区 ⇒ 3**（spec §3「admin 只能删（不能替别人改内容）」/ §4 下一行「内容只 `owner` 改」/ §10「取景只属于 `owner`」三处优先于 §4 该行的**裸 ✓**）。判据落在 `tests/test_member.py::test_only_the_owner_may_write_membership_even_for_admins` 的四格。
2. **`mm-info`**：多模型库信息（**不是 `info` 的别名**——它换了库域）。**定义输出字段**（库路径 / `head` / `next_seq` / 各 kind 的活行数 / 索引数），**并给判据**（按 plan 纪律 8：只有一行 bullet 等于没做）。
3. 给**既有** `mm-query` / `mm-hybrid` / `mm-history` **补 `--app-db`**（T-d 的逐行表）。
   ⚠️ **同时改写 `cli.py:2847-2848` 的注释**——它现在写着「本计划里没有 app.db … 加一个没人读的参数就是那个洞本身」，而本计划**正是来填这个洞的** ⇒ 注释必须跟着改，否则文档说"没有"、代码已经有了。
4. **P2 的写入口清单**：`put` / `put_edge` / `put_many` / `put_row` / `delete_many` 的**落盘段**。⚠️ 这些函数**没有身份参数**（引擎层不鉴权）⇒ 判据形态是**注入计数器断言"调用次数 == 0"**。**计数器注入点在本 Task 造**（`appdb` 或 `cli` 的 seam），并写清注入在哪。
5. **`audit.who` 与 `observed_by` 是两件事**：`who` 由命令层从 session 写（**可信**，存 `principal.name` 快照 + `principal_id` 列）；`observed_by` 是**自报**，标 `self_declared`。
6. **P11b 的 BLOCKED 登记**：`IN workspace "<ws_id>"` 的语法**不在本篇**（spec §0 明说归 spec-3 §2），`src/` 零命中 ⇒ **P11b（"拒绝 vs 空集"）本轮 BLOCKED**，依赖 **spec-3 的语法 plan**。在计划的「实施中发现的问题」与 `DECISIONS` 里各记一条。

**判据（P1–P12；P11b 除外）**
| 判据 | 红的样子 |
|---|---|
| **P1**（T-h 已覆盖）user 跑 `mm-corpus-delete` ⇒ 3 + "权限" + **不含** `session expired`/`mm-login`；**且证明什么都没写** | 文案混 ⇒ 红；先写后拒 ⇒ 红 |
| **P2** user 触写入口清单任一条 ⇒ **计数器 == 0** | 引擎层"它抛错"不算判据 ⇒ 红 |
| **P3/P4/P7**（T-f 覆盖） | 见 T-f |
| **P5/P6/P8/P9**（T-g 覆盖） | 见 T-g |
| **P10**（T-i 覆盖） | 见 T-i |
| **P11a**：别人的 `private` 区 **不出现在 `--list`**；`shared` 给自己的**能出现** | 漏过滤 ⇒ 红 |
| **P11b**：`IN workspace` 上的"拒绝 vs 空集" | **本轮 BLOCKED**（无语法载体）——**不写成判据**，写进 BLOCKED 表 |
| **P12**："改"不动 `member` **且** owner 在区内**读到新版**。**载体是 `mm-query --workspace <ws_id>`**（`IN workspace` 语法不存在，见 P11b） | 只断"`member` 不变"会被"什么都不做"过掉 ⇒ **必须有正断言**：`mm-corpus-update` 后 `mm-query --workspace <ws_id>` 查到**新内容**、旧内容查不到 |
| **`mm-info`**：输出含 `head` 与各 kind 活行数；与 `info` 的输出**不同**（不同库域） | 复用 `info` 的 handler ⇒ 红 |

**变异锚点**：P11a 把过滤去掉；P12 去掉正断言；`who` 从 `observed_by` 取；`mm-info` 复用 `info`。

---

## Task T-k：收口

**Files:** `src/sentidb/cli.py`（docstring 计数与 epilog）、`tests/test_cli.py`（清单对账）、`docs/superpowers/plans/2026-10-31-sentidb-roles-and-workspace.md`（勾完成标准）、`DECISIONS.md`（D-45 / BLOCKED 登记）

**步骤**
1. **命令计数**：`cli.py` docstring 实测是「**二十**」⇒ 改「**三十一**」（既有 20 + 新增 11）；**六处清单**逐条对（`add_parser` + `set_defaults(handler)` / `main()` 的"可用：…" / 模块 docstring / epilog 两段 / `without_embedding` 期望集 / `names` 硬清单）。
2. **`purge` 条款**（只写条款，不实现）：它换 `seq` 命名空间 ⇒ **必须清空 `member`、`commits.log`、`versions.log`，未决 `request` 置 `rejected`**。
   **同一条款旁边还要写**（承接 BLOCKED 那条）：**重建 / `migrate` / 还原之后同处置**（`store_id` 按**路径**算 ⇒ 同路径换库不会换 id，`member` 与未决 `request` 会指向已不存在的实体）。**这段只写条款、不写判据**（重建已由 D-09 移出本线；`migrate` 不经 `app.db`；"还原"无代码路径）。
3. **明确不做**（spec §10 全表）逐条落进"不做"表，注明"本轮不做 + 为什么"。
4. **`git archive` 干净副本**跑 `tests/test_doc_references.py`（**回归**：基线本来就绿，别改坏）。

**判据**
| 判据 | 红的样子 |
|---|---|
| 注册表实测 **31** 条；`without_embedding` 与 `names` 两个**手写**清单都对得上 | 从注册表生成期望 ⇒ 恒真 ⇒ 红；实际 28 ⇒ 红（说明 T-h 没落地）。⚠️ **消歧**：**31 是"全部 11 个 Task 做完后"的终态总数**；中间态是 T-h 做完 **30**、T-j 加 `mm-info` 才到 31 ⇒ **"28" = 31 − 3（T-h 那三条语料命令）**，不是拿中间态比 |
| 六处清单**逐处** grep 得到 | 漏一处 ⇒ "命令存在但走不到" ⇒ 红 |
| 干净副本 `test_doc_references` 绿（**回归**） | 只在本机绿 ⇒ 红 |

---

## 判据原则（spec §11 五条 + 本仓三条）

1. **拒绝必须与"空结果"分得开**（P11a；P11b 因无载体 BLOCKED）；
2. **每个"拒绝"都要证明"什么都没写"**，且**不许用恒真读数**（`orphan_tail_bytes()` 正常恒 0）；
3. **每条判据都要能证明"这次真的走了这条路"**（P9 的"一调就抛"、P1 的文案区分）；
4. **时间坐标只有 `seq`**；session TTL 是唯一例外且**必须可注入**；
5. **不许把约定写成机制**：口令 `sha256`、权限在命令层、`_fetch_raw` 唯一性——报告**照实写**。
6. **"等价变异" ≠ "当前用例不可判"**：前者任何用例都区分不了（**不需要**用例），后者有真实风险只是没造注入点（**应该**补用例）。
7. **测试红了先分清"被测对象错了"还是"测试信号放错了"**。
8. **实现有、判据无 = 没做**：每条新守卫都要有一条"删掉它就红"的用例。

---

## 完成标准

> ⚠️ **这一节必须保留未勾选的 `- [ ]`**：`scripts/check_doc_references.py` 用「`## 完成标准` 里有没有未勾选的框」判定计划**是否还在执行中**；写成编号列表会被判成"已完成"，于是本计划承诺新建的文件（`appdb.py` / `corpus.py` / 8 个测试文件）会被报成**悬空**。**全部做完后逐条勾上**。

- [x] 每个 Task 的判据全绿，且**每条都能指出"改错哪一行会红"**（各 Task 的变异杀灭记录见 D-58…D-60 与 `scripts/mutation_line6_*.py`）；
- [x] 全量按「基线 + 实测净增」报，**绝对条数作废**（基线 **2449** ⇒ 收口 **2726 passed / 1 deselected**，净增 **+277**）；
- [x] `tests/test_mutation_anchors.py` 全绿（**46 passed**，钉 44 个 `mutation_*.py`；含新变异体过空转闸门）；
- [x] `check_doc_references.py` 悬空 **0**（288 文件 / 7581 引用）；**干净 `git archive` 副本 `test_doc_references.py` 绿**（副本内 `sentidb.__file__` 指向**副本**、**49 passed**；⚠️ 解包必须用 **python `tarfile`**，Windows `bsdtar` 会解坏非 ASCII 文件名 ⇒ 假红；⚠️ `extractall()` 在 Python 3.11 **没有** `filter=` 参数，用它会让解包失败而 pytest 退回**真实仓库**跑 ⇒ 假绿）；
- [x] ⚠️ **口径已改准**：**本轮不新增** `MUT` 标记、**不新增** CLI 外的 `print`、`import scripts/` = **0**。基线本来就有 **3 处** `MUT*`（`multimodel.py` / `row_segment.py` 的注释里**引用变异锚点原文**——**删了会破坏锚点**）与 **14 处** CLI 外 `print`（`db.py` 1 / `pulsescope.py` 2 / `web.py` 11）⇒ 原句"`src/` 无 `MUT`、`print` 只在 CLI"**在基线上就是红的**，是**判据写错**，不是没做；
- [x] **`app.db` 的八张表只由 `appdb.py` 的 `SCHEMA` 建**（真实建库后 `sqlite_master` = 8 张 `APP_TABLES` + `sqlite_sequence`，索引只 `request_open`；`git grep 'CREATE TABLE' -- src/` = **9**，其中 **1** 在 `relational/store.py` 建的是**另一个库** `data/relational.db`；`executescript` 与 `sqlite3.connect` 全在 `appdb.py`；守卫用例 `test_the_eight_app_tables_are_only_created_in_appdb` 绿）；
- [x] ⚠️ **口径已改准**：`git grep 'return 3' -- src/` = **0 命中**（不是"只命中码表"）；码表是**元组解包** `EXIT_OK, …, EXIT_UNSUPPORTED = 0, 1, 2, 3, 4, 5`，真守卫是 AST 用例 `test_the_exit_code_table_is_the_only_place_that_spells_out_codes`（绿）。全仓另有 1 处 `return 3` 在 `scripts/crawl_zhihu.py`（脚本自己的退出码，不在 `src/`）；
- [x] **`cli.py` 的 handler 里 `MultiModelStore(` 出现 0 次**（5 处命中：3 处是注释/docstring，**2 处都在 `_open_mm_store`**；AST 用例 `test_the_only_place_that_constructs_a_multimodel_store_is_the_entry` 绿，`{"_open_mm_store": 2}`）；
- [x] 注册表 **31** 条（**14 条 `mm-*` + 17 条 doc 库**），六处清单逐处对上（`add_parser` / `set_defaults(handler)` / `main()` 的"可用：…" / 模块 docstring「三十一」 / epilog 两段含「十四条 mm-*」 / `without_embedding` 与 `names` 两份**手写**清单；漏名 0）；
- [x] **P11b 的 BLOCKED 登记**（spec-3 §2 依赖）在计划（BLOCKED 表 + 明确不做 + T-j 步骤 6）与 `DECISIONS`（**D-61** + 分级表行）里都有。

---

## 明确不做（spec §10 + 本计划补充）

| 不做 | 为什么 |
|---|---|
| 保存的筛选条件 / 订阅 | `AS OF` 不回放筛选条件（spec §1.2-2） |
| 用户触发"再观测" | 裁定"甲"：user 只能等 admin；代价是视图可能长期过期且**没有信号** ⇒ 读接口必须附 `seq` 与入库时间 |
| 口令重置 / 多**进程**并发登录 / 角色自定义 / 口令强度 / 传输加密 | 课程 demo；但"每 principal 一个 session 文件"**要做** |
| 给别人的 `shared` 区写权限 | 取景只属于 `owner` |
| 行级保密 | 主工作区对 user 全见（spec §1.2-1） |
| 成员按 `AS OF` 回放历史 | `member` 是状态表，不是事件流（spec §3.1） |
| `mm` 父命令 / `mm web` | charter R10 的"`mm web` 留 S2"作废（父命令形态违 R7） |
| doc 库命令进授权模型 | spec §1.1 |
| `purge` 的实现 | 仍只写条款（见 T-k） |
| 引擎层鉴权 | spec §2：授权检查落在**命令层** |
| `_fetch_raw` 唯一性的自动判据 | **不可判** ⇒ 降为约定（同 D-06） |
| **`IN workspace` 的语法（含 P11b）** | spec §0 明说归 **spec-3 §2**；`src/` 零命中 ⇒ **本轮 BLOCKED** |
| **`annotation` / 导入批次 / `dangling_exception` 三张表** | 仍由各自 spec 拥有；本轮**不建**（`quota`/`audit` 例外，见 D-45） |

---

## BLOCKED（本轮不做，有具名依赖）

| 项 | 依赖 | 解除条件 |
|---|---|---|
| **P11b**：`IN workspace "<ws_id>"` 上"拒绝 vs 空集" | **spec-3 §2 的语法 plan** | 该语法落地后，P11b 可按"拒绝码 ≠ 空集"写成能红的判据 |
| **`store_id` 的失效处置**（重建 / `migrate` / 还原后作废 `member` 与未决 `request`） | **spec-6 的重建 plan** + **`restore` 功能**（全仓无 restore 代码路径） | 判据无处挂：重建（T-m）已被 D-09 移出本线；`migrate` 是 **doc 库**命令（吃 `data_dir`，不经 `app.db`）；"还原"没有代码路径。**本轮只保留条款文字**（写进 T-k 的 `purge` 条款旁），**不写判据**——写了就是恒红 |

---

## 实施中发现的问题（执行期间逐条追加；T-k 汇总为索引）

每条只写**指针 + 一句话**，完整裁定（含 supersedes / 分级）见 `DECISIONS.md` 的同号条目。

| # | 发现（计划与代码不符 / 计划没写到） | 登记 |
|---|---|---|
| 1 | T-e 的 `--list` 规模与 `--workspace` 成员集先按 `op='add'` 的**行数**算（跨 `at_seq` 的 add→remove 会多算）；「每区 ≤ 1,000 key」的判据要等 `mm-ws-add` 存在才能写 | D-53 → D-57 |
| 2 | 工作区取景发生在**全库 top-k 之后**：成员没进 top-k 就看不到（`hybrid` 没有候选集参数）⇒ P12 必须用「库小 / 成员少 / 调大旋钮」的夹具 | D-54 |
| 3 | spec §6.1 只写 `mm-workspace` 的 7 个模式名、没写签名；`main` 成了主工作区的哨兵，与"工作区名"抢同一写法 ⇒ 禁用作名字 | D-55 |
| 4 | 工作区必须按当前 `store_id` 过滤（否则换库后拿 A 的 `member` 行过滤 B）；删账号会清掉**别人**指向被删区的 `current_workspace` 指针（用户可见：静默回主工作区） | D-56 |
| 5 | spec §3.1 的 `s` 是"快照"，实现的成员集取"全部已写入行"（命令可产生的状态里两者等价；只有手工 `at_seq > head` 的夹具会不同） | D-57 |
| 6 | 计划把 `corpus.py` / `make_task_key` / `_fetch_raw` 放在 T-h，但 T-h 依赖 T-g、流程 C 又要调它们 ⇒ 文件创建提前到 T-g，P4 的四条断言随之改写（"没有新的 `op='add'` 行"保住） | D-58 |
| 7 | 真实抓取只能定**平台侧协议**（单实体那一半 + 传输层接缝）；平台响应到行投影的**字段映射没有 spec 拥有** ⇒ 实际 4/6 kind 可用；`audit` 写点在 T-h 没有 Task 承载，主控裁定归 T-j；canary 的"输出含 `src/sentidb`"是恒真读数，已改成"模块文件在 `ROOT/src` 下且 `.pyc` 不存在" | D-59 |
| 8 | 计划 T-i 表格里「写 `member` + 改 `request.state/seq` + 字节回填在同一 `BEGIN IMMEDIATE`」与 D-58 ③ 的两阶段提交冲突 ⇒ 以 D-58 ③ 为准；`mm-ws-add` 额度耗尽 **0 → 3** 是有意的行为变更 | D-60 |
| 9 | P11b 的唯一载体 `IN workspace` 在本篇**没有语法**（spec §0 归 spec-3 §2）⇒ 本轮 BLOCKED，**不写判据** | D-61 |
| 10 | 「取景为空」的第二个原因：`--min-voteup` 默认 **100**（`hybrid(..., min_voteup=100)`），成员 `voteup_count` 缺失或 ≤ 100 就进不了关系侧候选 | D-62 |
| 11 | spec §4 矩阵「从区里移出」的 admin **裸 ✓** 与 §3 / §4 下一行 / §10 的「内容只 `owner` 改」打架 ⇒ admin 对自己区 ✓、**对别人的区 ⇒ 3** | D-63 |
| 12 | spec-3 §7.2 的 282 与 295 打架（`who` 是会话快照还是自报值）⇒ 按 282 实现，295 标为过时残留 | D-64 |
| 13 | `purge` / 重建 / `migrate` / 还原之后的 `store_id` 失效处置**只有条款**（`purge` / `restore` 在本仓无代码路径、`migrate` 不经 `app.db`）⇒ 不写判据 | D-65 |
| 14 | 默认 schema（无 `comment`）上 `mm-corpus-delete answer` 退 **1**（`cascade.references_to` 全扫 `comment` 撞 `ValueError`）；删除已提交、`audit` 未写；用装载器 schema 或改删 `question` 可规避 | D-66 |

---

## 裁定记录（本计划开工时的既有裁定，冲突时以此为准）

| 编号 | 内容 |
|---|---|
| **D-21** | `--as admin\|self` **作废**（charter R12 翻案） |
| **D-25** | `quota.subject` 改成 `principal.id`（原按 `observed_by` 自报串） |
| **D-09** | 重建（T-m）整体移出 plan-1，归 spec-6 的 plan |
| **D-06** | 拒绝"不可判"的空集判据 ⇒ `_fetch_raw` 唯一性降为约定 |
| **D-45（本计划新立）** | **`quota` 与 `audit` 两张表的 DDL 由本计划接管**（spec §5 原说归 spec-3，但它们在 `src/` 零命中，而 P10 与"删账号保 audit"没有它们无表可落）；`audit` 增 `principal_id` 列，`who` 存 `principal.name` 快照 |
| **spec §6.1** | 命名规则是"`mm-` = 不操作 doc 库"，判据是"**所有 `mm-*` 都接受 `--app-db`** + 无 `--data-dir`"；**唯一入口**是本计划的结构判据 |
