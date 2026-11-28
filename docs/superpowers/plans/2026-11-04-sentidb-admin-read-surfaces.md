# 线 6 / plan-3：管理视角的只读能力（子项目 0）

> **执行方式**：本计划由主控撰写，**执行交给 subagent，一个 Task 一个**。
> 每步必须有**能红的行为判据**（charter §9 五原则），不许写成报告句。
> **写完一条判据必须能回答**："我把这一行改错，哪条用例会红？" 答不上来的，标「预期存活（等价变异）」+ 理由。

**Goal:** 给 admin 一个"看全局"的入口，给普通用户一个"看自己额度"的入口——**六条只读表面**：`mm-workspace --all`（当前库全部工作区）、`mm-account --list --status`（在既有四列后追加五列状态）、`mm-audit`（读 `audit`，只写不读的那张表第一次有读口）、`mm-quota`（读 `quota` 两本账）、`mm-workspace --members`（一个区里**有哪些实体**，带"在库里还有没有活行"）。命令计数 **31 → 34**（六条表面里只有 `mm-audit` / `mm-quota` / `mm-relational` 是新命令，其余是既有命令的开关）。

**Spec（权威）:** `docs/superpowers/specs/2026-11-04-sentidb-admin-read-surfaces.md`（§5 是 A1–A13 共 13 条判据）
**上位:** `docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`
**前一份计划:** `docs/superpowers/plans/2026-10-31-sentidb-roles-and-workspace.md`（plan-2，**已收口**：11 Task + T-l2，`09c0901`，2726 passed）

> ⚠️ 引用 `DECISIONS.md` 时一律写 **`D-59` / `D-45` / `D-49`** 这种两位形式。
> ⚠️ 本文件**不写 `文件:行`**：本仓的规矩是注释与断言里不钉行号（行号会随下一次改动漂），计划里同理——定位用**函数名 / 常量名 / 语句原文**。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `master` @ **`26c6059`**（spec 修订：补第 6 条表面 **`mm-relational`** 与 A18–A26，并把 A13 改成 **34 / 十七条 / 26 项**；开工前用 `git log -1` 再确认） |
| 工作树 | 干净 |
| 测试 | `python -m pytest -q -p no:cacheprovider` → **`2726 passed, 1 deselected`**（约 450 s）。⚠️ **撰写时的基线**：各 Task 的 `Expected` 一律记「当时基线 + 实测净增」，**绝对条数作废** |
| 标准 | **"比上一步只多不少"**：既有用例**一条不删、不放宽**；确需改写的逐个列出并说明理由 |
| 变异守卫 | `tests/test_mutation_anchors.py` 对 **44 个** `mutation_*.py` 跑 `--check`，必须全绿；本计划新增 **1 个** ⇒ **45 个**。**变异脚本自带"工作树必须干净"的闸门**（`mutation_anchors.clean_tree_problem`）⇒ 变异测量一律放在**提交之后** |
| 变异闸门 | `--check` 会拒**空转变异**（去注释/空白后 `new == old`、锚点为空、变异体就是原文）。**新增变异体必须过这道闸门**，`REVERSE`/`空变异` canary 按名字豁免 |
| 文档引用守卫 | `python scripts/check_doc_references.py` 必须 `悬空 0`（今天：**289 文件 / 7595 引用 / 悬空 0**）；**干净 `git archive` 副本里 `tests/test_doc_references.py` 必须绿** |
| `src/` 铁律 | 不许出现 `MUT`、不许 import `scripts/`；`print` 只在 CLI 模块 |
| **变异体放哪** | **承重的变异锚点要入库**（新起 `scripts/mutation_admin_read.py`，必须过 `mutation_anchors` 的空转闸门）；**一次性探针**用 `_scratch/`（不受变异脚本"工作树必须干净"的闸门约束，但**证据只在报告里**） |

### 本计划新建的两个文件

| 文件 | 载体 |
|---|---|
| `tests/test_admin_read.py`（新） | A1–A26 的**行为判据**（六条表面共用一份夹具：一个 `app.db` + 一个真语料库） |
| `scripts/mutation_admin_read.py`（新） | **12 条变异体 + 1 条反向 canary**（`REVERSE`） |

---

## ⚠️ 开工前必须知道的六处「spec 没写 / 实测与直觉不同」

**逐条核实过（`git grep` + 读源码，不是照抄 brief）。** 前三条会直接影响判据怎么写，写错了就是恒真：

| # | 直觉 / spec 的写法 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| **①** | `工作区数` 要按 `store_id` 过滤（A5），而 `mm-account --list --status` **没有 `--store`**（spec §2 表格） | 唯一可用的"当前库"是**会话里的 `session.store_id`**（`mm-login --store` 写进凭据的三个键之一）；`--store` 不给是**有意的**——账号列表本来就不该要求再敲一遍库路径 | `工作区数 = count_workspaces(conn, pid, store_id=<执行者 session 的 store_id>)`；A5 的夹具**直插两行 `workspace`**（同一 owner、两个 `store_id`），会话绑其中一个 |
| **②** | spec §5 A4 写「`mm-logout` 后 ⇒ `凭据` 变 `—`」 | **这条只能在"别人"身上观察**：`current_session` 要求"**恰好一个**有效 session"，所以账号列表里最多只有**执行者自己**那一行能是「有效至」；执行者自己一 `mm-logout`，本命令立刻退 3（未登录），**看不到 `—`** | A4 的「凭据」腿拆成三条读数：**执行者行 = `有效至 <ISO>`（逐字等于 session 文件的 `expires_at`）**、**另一个 principal 有有效文件 ⇒ 不可能同时出现**（登记为结构性限制）、**`mm-logout --principal <他> ` 之后那一行 = `—` 且文件消失**（登出前先用 `read_session` 证明它是可读的有效凭据） |
| **③** | 「既有用例断的是 `mm-account --list` 的默认列」 | **实测：没有**。`tests/test_authz.py` 的两处 `--list` 只断"名字出现在输出里"；全仓没有任何用例钉住 `id / name / role / created_at` 这个表头 | **本计划新造这条判据**（`--status` 缺席时表头恰好四列、逐字相同）。它同时是"默认输出被改"这条变异的**唯一杀手**——不造它，那条变异会**存活** |
| **④** | `quota.subject` 指向 `principal.id` | `quota` **刻意不挂外键**（历史账要活过账号，`D-45`）⇒ `--all` 里可能读到已删账号的账 | 名字取不到 ⇒ 显示 `id=N（已删）`（与 `audit` 的「（已删）」同一套措辞）；**不是**恒真读数 |
| **⑤** | `mm-audit --cmd PREFIX` | `LIKE ? || '%'` 会把用户输入里的 `%` / `_` 当**通配符**（`--cmd 'mm-%'` 会匹配全部） | 用 `substr(cmd, 1, length(?)) = ?`（两处参数同一份前缀）：前缀就是前缀，没有转义表要维护 |
| **⑥** | spec §3.4「末尾**一行**汇总 `今日次 X/500 · 本月 Y/10000`」 | 阈值是**每人**的（`quota.cmd.per_day` / `per_month`）。`--all` 时把 N 个人的数加到一个分母下，那个分母就是假的 | 单人（默认 / `--principal`）⇒ 恰一行；`--all` ⇒ **每人一行**汇总（`# <name> 今日次 X/500 · 本月 Y/10000`）。理由写死在 handler 的 docstring 里 |

**另有两条不是"过时"，是范围边界：**

> **`audit` 除主键 `id` 外没有索引**（spec §6 已登记）⇒ `--who` / `--cmd` / `--kind` 是**全表扫**。本轮**不加索引**（加索引要改 DDL，与"只加读"的范围无关）。
> **`mm-audit` / `mm-quota` 都没有 `--store`**：它们只读 `app.db`，一个向量都不读（spec §2 表格的 `--store`=不要）。因此 `--all` 的 `mm-quota` **不做 store 过滤**：`quota` 表没有 `store_id` 列（它是"这个人用了多少次"，不是"在哪个库用了多少次"）。

---

## Task 序（依赖见下表；**不许自行调整**）

| 批 | Task | 内容 | 依赖 |
|---|---|---|---|
| ① | **T-1** | `mm-workspace --all`：`appdb.list_all_workspaces` + **仅 admin** 的门 + **不改 `--list`**（A1/A2/A3/A12） | — |
| ① | **T-2** | `mm-account --list --status`：五列（`工作区数` 按 session 的 `store_id`）+ `appdb.session_status` + **默认输出零改动**（A4/A5/A12） | T-1（同一份夹具） |
| ② | **T-3** | `mm-audit`：`appdb.read_audit`（`id DESC` / `--limit` 三边界 / 三过滤 / `who` 快照）+ **只读**（A6/A7/A8/A12） | T-2 |
| ② | **T-4** | `mm-quota`：`appdb.list_quota`（自己 / `--all` / `--principal`）+ 汇总阈值**从 `config` 读**（A9/A10/A11/A12） | T-3 |
| ② | **T-5** | `mm-workspace --members WS_ID`（spec 修订 `30e849c` 的第 5 条表面）：`appdb.workspace_members`（折叠口径的**唯一实现**）+ `在库里的状态` 列 + `require_workspace_readable` 的权限（A14/A15/A16/A17/A12） | T-1（同一个 `_cmd_mm_workspace`） |
| ③ | **T-6** | `mm-relational`（spec `26c6059` 的第 6 条表面）：`--id` 单条 / 列表浏览 / `--author`（存 `url_token`）/ `--min-voteup` / `--order` / `--workspace`；**不支持的过滤必须报错**（A18–A26） | T-5 |
| ④ | **T-7** | 收口：命令计数 **34 / 十七条 / 26 项** 的**对账** + `MM_WITHOUT_CORPUS` + 变异脚本完整跑 + 全量 + 干净副本（A13） | T-6 |

> ⚠️ **T-5 是 spec 修订（`30e849c`）带来的第 5 条表面**：它是**既有命令的开关**，所以命令计数仍是 **33**（`mm-audit` + `mm-quota` 两条新命令）；但它是**独立的一个 Task**，不塞进 T-1——它要读**语料**（`在库里的状态`），入口与判据都与 T-1 的"只读 `app.db`"不同。
>
> ⚠️ **T-6 是 spec 修订（`26c6059`）带来的第 6 条表面**：它是**新命令**（31→34），所以 **T-6 自己就要把六处清单改到 34 / 十七条 / 26 项**——这是 plan-2 的横切规则（不改就当场红）。**T-7 不是"再改一遍数值"**，而是**对账 + 全量 + 干净副本 + 完成标准**（主控 `26c6059` 的排期指示：收口必须是最后一个 Task，不许在 33 上先收口一次）。


> ⚠️ **横切规则（每个"新增 `mm-*`"的 Task 都必须做，不许推给收口）**：
> 每加一条 `mm-*` 命令，**同一个 Task 里**就要同步 `tests/test_cli.py` 的 **5 处清单**（`names` / `main()` 的"可用：…" / 模块 docstring 的名字与**计数** / `epilog` 两段 / `without_embedding`），否则 `test_the_subcommand_lists_agree_with_the_registry` **立刻红**。
> 涉及的 Task：**T-3**（`mm-audit` ⇒ 32 / 「三十二」）、**T-4**（`mm-quota` ⇒ 33 / 「三十三」）、**T-6**（`mm-relational` ⇒ **34 / 「三十四」/ 「十七条」/ `without_embedding` 26 项**）。T-1 / T-2 / T-5 **不新增命令**（只加开关），不动那五处。
> ⚠️ 计数那句的中文数**每加一条就要改一次**（`_chinese_number` 会把它读成整数并与注册表比）：T-3 改「三十二」、T-4 改「三十三」、**T-6 改「三十四」+「十七条」+ 26 项**。**不许把计数留到 T-7**：漏改就当场红。

---

## Task T-1：`mm-workspace --all`（admin 的全局视图，`--list` 一个字不改）

**为什么第一个做**：spec §1 的第 1、2 条实测事实——admin **能删**别人的区（`--delete` 返回 0）、**看不见**它（`--list` 没有 admin 分支）。`ws_id` 本该由列表给出，于是"知道就能删、不知道就删不掉"。这条命令补的就是那个洞。

**Files:** `src/sentidb/appdb.py`（新读函数）、`src/sentidb/cli.py`（`_cmd_mm_workspace` 的 `--all` 分支 + parser）、`tests/test_admin_read.py`（新）

**步骤**
1. **`appdb.list_all_workspaces(conn, *, store_id: str)`**：`SELECT ws_id, name, visibility, created_at, owner, store_id FROM workspace WHERE store_id = ? ORDER BY created_at, ws_id`。
   - **`store_id` 必填、无 `None` 默认**：`--all` 只列**当前库**；给一个默认 `None` 会让"漏传"变成"列全部库"，而 `workspace` 表里可能有别的 store 的遗留行（换库后的旧区）。
   - **不改 `list_workspaces` 一个字节**：它是 **P11a 的唯一载体**（"别人的 `private` 区不出现在 `--list`"），放宽它 = 让 plan-2 的一条判据变成假的（spec §4 第 1 行）。
   - 两个函数**不合并成一个带 `admin` 开关的**：合并之后"哪条命令给了 `admin=True`"就靠参数表考古，而 A3 要求的正是"两条命令的可见性**不同**"这件事在代码里**看得见**。
2. **`--all` 进 `modes` 列表**（第 8 个模式），与另外 7 个互斥：给两个 ⇒ 3（沿用既有那句"模式只能选一个"）。**不许**让 `--all` 当 `--list` 的修饰符——spec §2 明写二者**共存且语义不同**。
3. **admin 门**：`_require_admin(conn, principal_id, command="mm-workspace", mode="--all")`（**必须传这两个参数**：默认值是 `mm-account`，不传就会给出一句说错命令名的拒绝）。
   - 门的位置：`_require_store_dir` → `_open_app_db` → `_require_identity` → **`_require_admin`** → 读。顺序承重：未登录（3，含 `mm-login`）要**先于**"不是 admin"（3，含「权限」）——A1 的判据正是靠文案里有没有「登录」来区分的。
4. **输出列**：`ws_id / name / owner / visibility / created_at / 规模`（spec §3.1）。
   - `owner` 用 `appdb.principal_name`，取不到（已删账号遗留的区）⇒ `id=N（已删）`。
   - `规模` 走 `appdb.workspace_size(conn, ws_id)`——**与 `--list` 同一份实现**（两个口径各写一份，迟早只有一处被改对）。
   - 排序 `created_at, ws_id` 与 `--list` 一致。
5. 表尾一行说明（**不是判据，是防误读**）：`# 当前库全部工作区（所有 owner、所有可见性）；--list 仍然看不到别人的 private 区`。
   - 这一行的存在理由：`--all` 与 `--list` 的差别是**用户可见的契约**，而"两条命令看起来一样"正是最容易被下一个人顺手"统一"掉的地方。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **A1**：bob（user）跑 `--all` ⇒ **3**，`stderr` 含「**权限**」且**不含**「登录」/`mm-login`。⚠️ **字面口径不可满足**（见「实施中发现的问题」#1）：`_require_admin` 的既有文案含「不是登录状态」⇒ 实际断的是 **`mm-login` / `还没有登录` / `session expired` 三个登录档专有说法都不在** + 「不是登录状态」在 | 门写错（放给 user）⇒ 退 0 并列出全区 ⇒ 红。⚠️ 断言**必须两条方向都断**：只断"含权限"时，一个**恒拒**的实现（把 `_require_admin` 挪到 `--list` 上）会让 A2 红而 A1 绿 |
| **A1 的姊妹**：同一句拒绝里点名的命令是 `mm-workspace --all`（不是 `mm-account`） | 漏传 `command=` / `mode=` ⇒ 消息说错命令 ⇒ 红 |
| **A2**：alice（admin）跑 `--all` ⇒ 输出含 bob 的 `private` 区：它的 `ws_id`、名字、`bob`、`private` 四样都在**同一行** | 漏 admin 分支（`--all` 复用 `list_workspaces`）⇒ 那一行不出现 ⇒ 红 |
| **A3（P11a 的守护者）**：**同一个库、同一个 admin**，`--list` 的输出里**不含** bob 的 `private` `ws_id`，而 `--all` 的输出里**含**它 | 图省事把 `list_workspaces` 的 WHERE 放宽（或让 `--all` 顺手改了 `--list`）⇒ `--list` 也含 ⇒ 红。**这条是 spec §4 第 1 行的唯一机制守卫** |
| **A3 的读数不许恒真**：断言取的是**两个不同命令的输出**（`--list` 的 stdout 与 `--all` 的 stdout），不是"同一个集合的两次读" | 写成"两次都读 `--all` 的输出" ⇒ 恒真 ⇒ 红（自审项） |
| `--all` 与 `--list` 同给 ⇒ **3**（模式互斥），且**不打印任何表** | 让 `--list` 吞掉 `--all` ⇒ 退 0 ⇒ 红 |
| **A12**：`mm-workspace` 同时接受 `--store` 与 `--app-db`，**没有** `--data-dir`（注册表驱动，不是写死名字） | 少一个 ⇒ 红 |
| 规模与 `--list` **同口径**：区内 add 1 个 key 后，`--all` 那一行的 `规模` == `--list` 那一行的 `规模`（两边都取同一次读出的数） | `--all` 用 `COUNT(*)` 算规模 ⇒ 移出（`op='remove'`）之后两边分叉 ⇒ 红 |

**变异锚点**：`--all` 不判角色；`--all` 复用 `list_workspaces`；`list_workspaces` 的 WHERE 放宽（A3，**必须被杀**）；`--all` 的规模用 `COUNT(*)`。

---

## Task T-2：`mm-account --list --status`（五列追加，默认四列一个字不改）

**Files:** `src/sentidb/appdb.py`（`session_status`）、`src/sentidb/cli.py`（`_cmd_mm_account` 的 `--status` 分支 + parser）、`tests/test_admin_read.py`

**步骤**
1. **`--status` 是 `--list` 的附加开关，不是第 5 个模式**：它**不进** `modes` 列表（否则 `--list --status` 会被判成"两个模式"⇒ 3，而这是**唯一**的正确用法）。改为：`if args.status and not args.list: raise UsageError("--status 是 --list 的附加开关：单独给 --status 不会列出账号，请写 `mm-account --list --status`")`。
2. **默认输出逐字不动**：`--status` 缺席时仍然是同一次 `_table(["id", "name", "role", "created_at"], rows)` 调用、同一行数据、同一个 `return EXIT_OK`。**禁止**写成"永远取九列、--status 只是截断"——那样默认列的表头就会随 `--status` 的改动漂（`④` 那条实测：今天**没有任何用例**钉住它，所以漂了不会有人喊）。
3. **五列的来源**（spec §3.2，逐列独立）：
   | 列 | 读法 |
   |---|---|
   | `工作区数` | `appdb.count_workspaces(conn, pid, store_id=<执行者 session 的 store_id>)` |
   | `今日次` | `appdb._quota_used(conn, pid, QUOTA_BOOK_CMD, business_day())` |
   | `本月次` | `appdb.commands_used_this_month(conn, pid, business_day())`（它内部 `substr(day,1,7)` 求和） |
   | `今日字节` | `appdb._quota_used(conn, pid, QUOTA_BOOK_BYTES, business_day())` |
   | `凭据` | 新的 `appdb.session_status(app_db, pid)`：`有效至 <ISO>` 或 `—` |
4. **`appdb.session_status(app_db, principal_id, *, now=None) -> Session | None`**：`_load_session` 的薄包装——文件不在 / 过期 / 形状不对 ⇒ `None`；否则返回 `Session`。
   - **过期判定不在新函数里写第二份**：`_load_session` 已经返回 `(session, expired)`，这里只是"过期 ⇒ 不是有效凭据"。
   - **为什么吞 `UsageError`**：这一列说的是"**有效**凭据"，读不了的文件就是不有效；而一条读命令不该为了"某人凭据文件坏了"整条退 3（那是"去看别人的账号"，不是"用别人的凭据"）。
5. **措辞是硬的**：列名叫「凭据」，内容叫「有效至」。**不许出现「在线」**（spec §3.2：session 文件是凭据，不是活连接；库里没有心跳概念）。
6. **`工作区数` 的 `store_id` 从 session 取**（`①` 那条）：`--status` 没有 `--store`，而一个 `app.db` 只服务一个 store ⇒ 会话绑的那个就是"当前库"。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **A4-默认**：`mm-account --list` 的表头**恰好**是 `id  name  role  created_at`（四列，逐字），且不含「工作区数」「今日次」「凭据」任一字样 | 把状态列无条件加上 ⇒ 表头变九列 ⇒ 红（**`④` 实测：今天没有别的用例挡这一格**） |
| **A4-追加**：`--list --status` 的表头 == 默认四列 **+** `工作区数 / 今日次 / 本月次 / 今日字节 / 凭据`（顺序固定） | 顺序漂 / 少一列 / 多一列 ⇒ 红 |
| **A4-① 工作区数**：`--create` 一个区之前/之后各读一次 ⇒ 那一格 `0 → 1`，**另外三列不变** | 写死 0 / 与别的列共用同一个数 ⇒ 红 |
| **A4-② 今日次**：`mm-ws-add answer <主库没有的 key>`（转申请，扣一次命令配额）之后 ⇒ `今日次 +1`；**`今日字节` 仍是 0** | 拿 `used_bytes` 填 `今日次` ⇒ 红 |
| **A4-③ 今日字节**：**直插一行 `quota(book='bytes', used_bytes=1234)`**（**不许**用 `mm-corpus-add`——那是真出网 `corpus._http_get`，读命令的判据不该依赖网络）⇒ `今日字节` 变 `1234`，`今日次` 不变 | 两列读同一本账 ⇒ 红 |
| **A4-④ 本月次 ≠ 今日次**：种一行 `quota(book='cmd', day=<本月另一天>, used_cmds=5)` ⇒ `今日次` 仍是 0、`本月次` **是 5** | 本月次读当日行（复述今日次）⇒ 红。⚠️ **同日夹具里两列永远同值**（"新增 1 次"会让两列一起 +1）⇒ **只用当日读数写这条是恒真**，必须跨日 |
| **A4-⑤ 凭据（正读数）**：执行者那一格是 `有效至 <ISO>`，那个 ISO **逐字等于** session 文件里的 `expires_at`（夹具用 `appdb.read_session` 读出来比） | 写死 `—` ⇒ 红；写当前时间 / 别的格式 ⇒ 红 |
| **A4-⑤ 凭据（负读数）**：另一个没有 session 文件的 principal ⇒ `—` | 只写 `有效至` 分支 ⇒ 红 |
| **A4-⑤ 凭据（过期）**：给 bob 写一份 `ttl` 已过期的 session ⇒ bob 那格 `—`（文件**在**，但无效） | 只断 `session_path(...).is_file()` ⇒ 红（这正是 `②` 那条结构性限制下的可判形态） |
| **A4-⑤ 凭据（登出）**：用**真的** `mm-logout --principal bob` 删掉他那份有效文件 ⇒ 那一格从 `有效至` 变 `—`。⚠️ 登出前先断言"文件在 + `read_session` 读得通"（证明它**当时是一份有效凭据**，否则"变 —"可能只是它从来就不在） | 不同步 session 文件 ⇒ 恒 `有效至` ⇒ 红 |
| **A5**：同一 owner 在**两个 `store_id`** 下各 1 个区（夹具直插 `workspace` 两行），会话绑库 A ⇒ `工作区数` 是 **1**（不是 2） | 漏 `store_id` ⇒ 2 ⇒ 红 |
| `--status` 不给 `--list` ⇒ **3**，消息点名 `--list --status` | 静默退 0（什么都不列）⇒ 红 |
| `--status` 仍**仅 admin**：bob 跑 `--list --status` ⇒ 3 + 「权限」 | 状态列绕过角色门 ⇒ 红 |

**变异锚点**：`工作区数` 漏 `store_id`；`今日次` 读 `used_bytes`；`本月次` 用当日行；`凭据` 只看 `is_file()`；`--status` 缺席时也输出九列（默认列被改）。

---

## Task T-3：`mm-audit`（第一次有读 `audit` 的命令，且它自己**不写**审计）

**Files:** `src/sentidb/appdb.py`（`read_audit`）、`src/sentidb/cli.py`（`_cmd_mm_audit` + parser + 六处清单）、`tests/test_admin_read.py`、`tests/test_cli.py`、`tests/test_authz.py`

**步骤**
1. **`appdb.read_audit(conn, *, limit: int, who: str | None = None, cmd_prefix: str | None = None, kind: str | None = None) -> tuple[list[sqlite3.Row], int]`**：返回 `(这一页的行, 命中的总行数)`。
   - 排序 `ORDER BY id DESC`（spec §3.3：最新在前）。
   - `LIMIT ?` **无条件拼**（`limit=0` ⇒ SQL 的 `LIMIT 0` ⇒ 0 行）。**不许**写 `if limit: sql += " LIMIT ?"`——那正是"`0` 当不限"的实现形状（A7）。
   - 总数用**同一条 WHERE** 的 `COUNT(*)` 单独查（`LIMIT` 会截断，不能拿 `len(rows)` 当总数）。
   - `--cmd` 前缀用 `substr(cmd, 1, length(?)) = ?`（`⑤` 那条：`LIKE` 会把 `%`/`_` 当通配符）。
   - `--who` 是**快照名的等值匹配**（`who = ?`）：账号删了名字还在，所以删号之后照样查得到（A8）。
2. **`_cmd_mm_audit`**：`_open_app_db` → `_require_identity` → `_require_admin(conn, pid, command="mm-audit")` → `read_audit` → `_table`。
   - **门的位置与 T-1 同构**：未登录（3，含 `mm-login`）先于"不是 admin"（3，含「权限」）。
3. **列**：`id / at / who / cmd / target_kind / target_src_id / seq / affected_rows / note`（spec §3.3 的 9 列）。
   - `principal_deleted = 1` ⇒ `who` 后缀「（已删）」，**不单列**。
   - 空的 `seq` / `affected_rows` / `note` 显示 `—`（列不能因为"空"而消失——按表头定位列的读数会静默错位，`--list` 的 `—` 同一条理由）。
4. **参数校验**：`--limit` `< 0` ⇒ 3（负数不是"不限"，是"写错了"）；默认 **50**。
5. **汇总行**：`# 共 N 行，显示 M 行（--limit 0 = 只数不列；更新在最后一行）`。
6. **只读**：本命令**不调 `_audit`**（`D-59 ⑧`：读命令不写审计）。handler 里**一次 commit 都不许有**。
7. 六处清单：`tests/test_cli.py` 的 `names` + `without_embedding` + `main()` 的"可用：…" + docstring（名字 + 「三十二」）+ epilog 两段；`tests/test_authz.py` 的 `MM_WITHOUT_CORPUS` += `mm-audit`。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **A6（只读）**：跑 `mm-audit` 前后，`audit` 的**行数**、`MAX(id)`、`sqlite_sequence` 里 `audit` 那一行、`app.db` 的**文件 mtime** 四样全不变；语料库 `head` 也不变 | 顺手写一条审计行（"读审计也是一次操作"这种想法）⇒ 行数 +1 ⇒ 红 |
| **A7-0**：`--limit 0` ⇒ **一行数据都没有**，只剩汇总行（且汇总行里的"共 N 行" > 0） | 把 `LIMIT 0` 当"不限" ⇒ 列出全部 ⇒ 红（**只有这条能抓它**：`--limit 50` 在夹具里是"全部"） |
| **A7-1**：`--limit 1` ⇒ **恰好 1 个数据行**，且它是 `id` 最大的那一行 | 忽略 `limit` ⇒ 列全部 ⇒ 红；正序 ⇒ 取到最旧那行 ⇒ 红 |
| **A7-大**：`--limit 999`（> 总行数）⇒ 全部 N 行、**退 0**、不报错 | 拿 `limit` 当"必须有这么多行"⇒ 报错 ⇒ 红 |
| **A7-负**：`--limit -1` ⇒ **3** | 负数变成 `LIMIT -1`（SQLite 里 = 不限）⇒ 退 0 ⇒ 红 |
| **A8**：删掉 bob（`mm-account --remove bob`）之后，bob 的历史审计行**仍在**，`who` 一栏是 `bob（已删）` | 从 `principal` 表 join 名字 ⇒ 删号后变空 / 变成 `—` ⇒ 红；漏后缀 ⇒ 红（**两件事两个断言**） |
| **A8 的机制读数**：同一批行的 `principal_id IS NULL` 且 `principal_deleted = 1` | 只改 `who` 不改标记列 ⇒ 后缀就成了"猜的" ⇒ 红 |
| 倒序：三个数据行的 `id` 从上到下**严格递减** | `ORDER BY id` ⇒ 递增 ⇒ 红 |
| 三过滤各自生效：`--cmd 'mm-workspace --cr'`（前缀）⇒ 只留 `mm-workspace --create` 一族；`--kind answer` ⇒ 只留 `target_kind='answer'`；`--who alice` ⇒ 只留 alice 的行 | 任一过滤被忽略 ⇒ 多余行 ⇒ 红 |
| **A1 的姊妹（audit 的门）**：bob 跑 `mm-audit` ⇒ **3** + 「权限」+ **不含**「登录」 | 无门 ⇒ bob 读到全库操作历史（**越权读**）⇒ 红 |
| 注册表：`mm-audit` 接受 `--app-db`、**没有** `--data-dir` / `--store` / `--embedding` | 挂了 `--store` ⇒ 库域被搅乱 ⇒ 红 |

**变异锚点**：`mm-audit` 顺手写审计；`LIMIT 0` 当不限；排序改 ASC；`who` 从 `principal` 表 join；漏「（已删）」后缀；`--cmd` 用 `LIKE ? || '%'`。

---

## Task T-4：`mm-quota`（普通用户最需要的那个数字：我今天还剩几次）

**Files:** `src/sentidb/appdb.py`（`list_quota`）、`src/sentidb/cli.py`（`_cmd_mm_quota` + parser + 六处清单）、`tests/test_admin_read.py`、`tests/test_cli.py`、`tests/test_authz.py`

**步骤**
1. **`appdb.list_quota(conn, *, subjects: Sequence[int] | None = None) -> list[sqlite3.Row]`**：
   - `subjects is None` ⇒ 全部行（`--all`）；否则 `WHERE subject IN (…)`——**参数化**，不拼字符串。
   - `ORDER BY subject, day DESC, book`（同一个人按时间倒序，两本账相邻）。
   - 名字**不在这里取**（这里是纯读，不 join `principal`：`quota` 本就没有 `name`，而 join 会让"已删账号的账"消失——`LEFT JOIN` 才不丢，那就等于在 SQL 里做展示决定）。
2. **`_cmd_mm_quota`**：`_open_app_db` → `_require_identity` → 模式判定 → **admin 门（只在 `--all` / `--principal` 时）** → `list_quota` → 表格 + 汇总。
   - **默认（既没 `--all` 也没 `--principal`）= 自己的行**，**admin 也一样**（否则"admin 敲一下就看到全库"会成为默认行为，而 spec 要的是 opt-in）。
   - `--all` 与 `--principal` 同给 ⇒ 3。
   - `--principal NAME`：`appdb.resolve_principal`（名字或 id，非法取值一律 3——那是既有实现，别自己 `int()`）。
3. **列**：`who / book / day / used_cmds / used_bytes`。
   - `who` = `appdb.principal_name`，取不到 ⇒ `id=N（已删）`（`④` 那条：`quota` 刻意不挂外键，历史账活过账号）。
4. **汇总**：单人 ⇒ 恰一行 `# 今日次 X/500 · 本月 Y/10000`；`--all` ⇒ **每人一行** `# <who> 今日次 X/500 · 本月 Y/10000`（`⑥` 那条：阈值是每人阈值）。
   - 阈值：`appdb.config_int(conn, CONFIG_QUOTA_CMD_PER_DAY / CONFIG_QUOTA_CMD_PER_MONTH)`——**与 `require_command_quota` 同一处 config、同一套键**（"与 T-i 同源"，spec §3.4）。`今日次` 用 `_quota_used(book='cmd', day=business_day())`、`本月次` 用 `commands_used_this_month`。
5. **A12**：`mm-quota` 接受 `--app-db`，**没有** `--store` / `--data-dir` / `--embedding`。
6. 六处清单：同 T-3（名字 + 「三十三」+ `MM_WITHOUT_CORPUS`）。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **A9**：夹具给 bob 与 carol 各种一行 `quota`（不同的 `used_cmds`），bob 登录跑 `mm-quota` ⇒ 输出只含 bob 那一行；**carol 的 `used_cmds` 那个数**与 `carol` 这个名字都不出现 | 未按人过滤 ⇒ 看到别人的 ⇒ 红。⚠️ 断言取"carol 那一行的**数**"（夹具给一个独特数，如 4321），不只断名字——名字断言会被"表头里恰好有 carol"这类巧合骗过 |
| **A9 的姊妹**：**admin 默认**（不给 `--all`）也只看到自己的行 | admin 默认就 `--all` ⇒ 看到 bob 的行 ⇒ 红 |
| **A10**：bob 跑 `mm-quota --all` ⇒ **3** + 「权限」+ 不含「登录」；bob 跑 `--principal carol` ⇒ **3** + 「权限」 | 无门 ⇒ 普通用户看到全库用量（**越权读**，而且 `quota` 里就是"谁用了多少"）⇒ 红 |
| **A11**：把 `config` 的 `quota.cmd.per_day` 改成 **7**、`quota.cmd.per_month` 改成 **9**，再跑一次 ⇒ 汇总行出现 `X/7 · Y/9` | 写死 500 / 10000 ⇒ 红。⚠️ 断言**取 config 里的数**（不是"含 500"反向断言）——反向断言在"默认恰好也是 500"时是**恒真**的 |
| **A11 的读数不许恒真**：改 config **之后**再读一次（两次不同进程的 CLI 调用），且旧值 `500` **不再出现** | 只在开库时读一次（缓存）⇒ 第二次仍是 500 ⇒ 红 |
| 行内容来自 `quota` 那一行：种 `(bob, 'bytes', day, 0, 1234)` ⇒ 输出里 `book=bytes` 那一行三个数都对 | 把 `used_cmds` / `used_bytes` 两列写反 ⇒ 红 |
| `--all` 汇总**每人一行**，且 bob 那一行里的 `X` 是 bob 的数（不是全库合计） | 把 N 个人的数加到一个分母下 ⇒ bob 那行的数变成合计 ⇒ 红 |
| `mm-quota` 无 `--store` / `--data-dir`；默认（自己）在**非 admin** 下退 0（不是只给 admin 看） | 把 `mm-quota` 也做成 admin-only ⇒ 普通用户看不到"我今天还剩几次"（spec §2 的最后一段）⇒ 红 |
| `--all` + `--principal` 同给 ⇒ 3 | 挑一个优先级静默执行 ⇒ 红 |

**变异锚点**：未按人过滤（A9）；`--all` 无 admin 门（A10）；阈值写死 500/10000（A11）；admin 默认等同 `--all`；`--all` 汇总把人数乘进分母（每人阈值被算成合计阈值）。

---

## Task T-5：`mm-workspace --members WS_ID`（一个区里**有哪些实体**，带"在库里还有没有活行"）

> **spec 修订 `30e849c` 带来的第 5 条表面**。它是**既有命令的开关**（命令计数仍 **33**），但**独立成一个 Task**：它要读**语料**（`在库里的状态`），入口与判据都与 T-1 的"只读 `app.db`"不同。

**为什么它在本轮**：`appdb.workspace_member_keys` 今天是**纯内部函数**——只被 `cli._mm_workspace_view` 当成查询过滤器，**没有任何命令把成员集打印出来**。于是"我的区里有哪些实体"这一页在界面上**没有后端能力**，而它是工作区概念的核心（"我盯的这批实体"）。

**Files:** `src/sentidb/appdb.py`（`workspace_members` 成为折叠语义的**唯一实现**）、`src/sentidb/cli.py`（`--members` 模式 + parser）、`tests/test_admin_read.py`

**步骤**
1. **`appdb.workspace_members(conn, ws_id) -> list[tuple[str, str, int]]`**：返回活成员的 `(kind, src_id, at_seq)`，`at_seq` 是该 key **最后一条 `op='add'` 行**的提交号（"加入于"）。
   - 折叠口径照 spec §3.1：`ORDER BY at_seq, m_id` 逐行覆盖同一个 `(kind, src_id)` 的最后一条 `op`，`op='add'` 即在集合里。
   - **它必须成为唯一实现**：`workspace_member_keys` 改成它上面的**集合视图**（`{(k, s) for k, s, _ in …}`），`workspace_size` 仍是 `len(workspace_member_keys)`。不这么做就是**同一契约两份折叠实现**（本仓反复踩的病），而两份只在"取 `at_seq`"或"取成员"的某一侧被改对。
   - **纯读不收 `store_id`**（`D-56 ⑨`）：加参数只会变成"签名里有、无人能违背"的装饰；归属校验是调用方责任（`require_workspace_readable`）。
2. **`--members WS_ID` 进 `modes`**（第 9 个模式），互斥规则同另外 8 个。
3. **权限**：`appdb.require_workspace_readable(conn, ws_id, principal_id, admin=admin, store_id=store_id)`（owner / 收到 `shared` / admin 可看；其余 ⇒ 3 + 「没有共享给你」，与 `mm-query --workspace` **同一句**）。
   - **不许**用 `list_workspaces` 的过滤当权限门：那样别人的 `private` 区会拿到**空表 + 退 0**，与"这个区是空的"分不开（A14 的红样子）。
4. **`在库里的状态`**：`store.get_row(EntityKey(kind, src_id)) is None` ⇒ `已删/墓碑`，否则 `活`。
   - 所以它要 `--store`（spec 第 5 行 `--store`=必需的理由），且语料库必须走 `_open_mm_store` 这个唯一入口。
   - **不许**用"库里有活行"把墓碑成员**过滤掉**：成员行在实体被删后保留（spec §3.3 的写入守卫不是全称不变量），过滤掉之后用户会得到"加了它、查询看不见、列表里也没有"。
5. **`main` 目标 ⇒ 3**（`_reject_main_target`）：主工作区不入表、没有成员集。
6. **空区 ⇒ 0** + 表头 + 一行 `# 这个区还没有成员`（**不是** 1：空区是合法状态）。
7. 列：`kind / src_id / 加入于 at_seq / 在库里的状态`；`加入于 at_seq` 是**库的提交号**，不是时间（要时间得从 `commits.log` 反查，本轮**不做** → §6 登记）。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **A14-owner**：owner 跑 `--members <自己的区>` ⇒ 0 且列出成员 | 权限写成 admin-only ⇒ 红 |
| **A14-shared**：bob 把区 `--share` 出去，carol（**非 owner**）跑 `--members` ⇒ 0 且列出成员 | 只看 owner 不看 `visibility` ⇒ carol 拿到 3 ⇒ 红 |
| **A14-拒绝**：carol 跑 bob 的 **`private`** 区 ⇒ **3** + 「没有共享给你」，且 stdout **一张表都没有** | 用 `--list` 的过滤当门 ⇒ 空表 + 退 0 ⇒ 红（**拒绝必须与空集分得开**） |
| **A14-admin**：admin 跑别人的 `private` 区 ⇒ 0（admin 全见那一格） | 漏 admin ⇒ 3 ⇒ 红 |
| **A15-add→remove→add**：同一 key `at_seq` 1(add) → 2(remove) → 3(add) ⇒ 列表里**恰好出现一次**，`加入于 at_seq` 是 **3** | 直接 `SELECT … FROM member` ⇒ 出现两次 ⇒ 红；取最早那条 add ⇒ `at_seq` 是 1 ⇒ 红 |
| **A15-add→remove**：1(add) → 2(remove) ⇒ **不出现**（且 `--list` 的规模是 0） | 按"存在过 add 行"取 ⇒ 残留 ⇒ 红 |
| **A16**：把某成员实体在语料侧删掉（墓碑）⇒ 列表里**仍然出现**、状态「已删/墓碑」；同时 `mm-query --workspace <ws>` **看不到**它 | 用"库里有活行"过滤 ⇒ 列表里消失 ⇒ 红（**这正是不显示那一列会导致的误解**） |
| **A16 的正控制**：同一个区里一个活成员 ⇒ 状态是「活」 | 状态列写死「已删/墓碑」（或反之）⇒ 红 |
| **A17**：空区 ⇒ **0** + 一行「这个区还没有成员」，且**没有**数据行 | 把空区当错误（1 或 3）⇒ 红 |
| `--members main` ⇒ 3 + 点名"主工作区"（不是「没有这个工作区：main」） | 用户以为打错了一个 `ws_id` ⇒ 红 |
| `--members <不存在的 ws_id>` ⇒ 3（**拒绝 ≠ 空集**） | 返回空表 + 退 0 ⇒ 红 |
| **A12 的第五条**：`--members` 走到 `--store` 与 `--app-db`（注册表驱动） | 少一个 ⇒ 红 |

**变异锚点**：`--members` 的权限用 `--list` 的过滤顶替；不折叠（直接 `SELECT … FROM member`）；用"库里有活行"过滤掉墓碑成员；空区退 1；`加入于 at_seq` 取最早那条 add。

---

## Task T-6：`mm-relational`（**无向量条件**的关系读写面：按主码查 / 列出实体 / 按作者 / 按赞数 / 按区）

> **spec 修订 `26c6059` 带来的第 6 条表面**。它是**新命令**（31→34）⇒ 本 Task **自己**就要把六处清单改到 **34 / 十七条 / 26 项**（不改就当场红，那是 plan-2 的横切规则）。

**为什么不塞进 `mm-query`**（spec §4 第 3 行）：`mm-query` / `mm-hybrid` 的三个条件**全部必填**（`FIND` + `FOLLOWING` + `SIMILAR`/`VECTOR`）——"列出一个人的所有回答""按主码看一个实体长什么样""把总库里的实体列出来挑进工作区"这三件事**今天没有任何命令能做**。把必填改成可选就是改**混合查询的定义**，所以用**另一条命令**：`mm-relational` 完全不碰向量。

**Files:** `src/sentidb/cli.py`（`_cmd_mm_relational` + parser + 六处清单）、`tests/test_admin_read.py`

**步骤**
1. **库的声明是唯一真值**（不写死表）：`kind` 的合法集与顺序来自 `store.kinds()`（`schema.json` 的声明序）；列来自 `store.columns_of(kind)`；**索引列**来自 `store.indexed_columns(kind)`（"这一列能不能过滤"问的是**声明**）。
2. **三种拒绝，三种码**（这是本 Task 最承重的分工）：
   | 情形 | 码 | 消息要点 |
   |---|---|---|
   | `--kind` **不是**这个库的一类 | **3** | 「这个库没有 `KIND` 这一类（有的是：…）」 |
   | 过滤条件**这个 kind 没有那一列**（`question --author`） | **3** | 「`question` 没有 `author_id` 这一列（可用的过滤：`created_at`）」——**绝不静默忽略**（静默忽略 = 返回全表当"过滤结果" = **假读数**） |
   | `--id` 的**数据不存在**（含只有墓碑） | **1** | 「总库里没有 `KIND/SRC_ID`」（**ID 格式没错，是数据没有它** ⇒ 不许用 3） |

   顺序钉死：**先 kind 合法 → 再列存在 → 再数据存在**（先报 kind 才说得清"可用过滤有哪些"）。
3. **单条模式**（给了 `--id`）：`store.get_row(EntityKey(kind, src_id))`——走主键索引、不物化整表。活行 ⇒ 表头 + 一行**全部列**、退 0；没有 ⇒ 退 **1**。
4. **列表模式**：
   - `--limit` 默认 **50**、`--offset` 默认 **0**、`--order` 默认 `src_id`；
   - `--limit 0` ⇒ **只出计数行**（没有数据行）；
   - `--offset` 超出行数 ⇒ 空表 + 本页 0 条 + 退 **0**（空结果是**合法状态**，不是错误）；
   - **只列活行**：`store.live_rows(kind) == 0` ⇒ 直接当作空（**不许**为了列空表去 `all_rows` 物化行段——那会在空库上懒建 0 字节段文件，`mm-info` 的 R3 就是这个问题）。
5. **两个过滤打的是声明列**（不是主键、不是 hex）：
   - `--author TOKEN` ⇒ `author_id`，**直接按字符串比较**：这一列存的是 `url_token`（实测 answer 行 `author_id='u2'`），**不是** hex `user_id` ⇒ 不做解析、不 join `user.src_id`；
   - `--min-voteup N` ⇒ `voteup_count`，**含等号**（`>=`）；
   - 两者都在**声明列**里判存在性（`columns_of`），不在就按第 2 步的"列不存在"拒。
6. **`--order`**：`src_id`（默认）/ `voteup` / `-voteup` / `created_at` / `-created_at`。`voteup` / `created_at` 两族映射到 `voteup_count` / `created_at`，**同样先判列存在**（缺列 ⇒ 3，不静默退回默认序）。`src_id` 排序按**数字优先**（`1001 < 1002 < 999` 的数字序，不是字符串序）。
7. **`--workspace WS_ID`**：只在**该区成员集**内（`appdb.workspace_member_keys`，与查询过滤同一份折叠实现）；权限用 `require_workspace_readable`（owner / 收到 `shared` / admin；其余 ⇒ 3，与 `mm-query --workspace` 同一句）。**要 `--app-db`**。
8. **`--app-db` 是可选参数**（默认与其他 `mm-*` 一样是 `<仓库根>/data/app.db`）：命令层的登录门照旧覆盖它（spec §1.1「带 `mm-` 前缀的命令一律要求登录」）——见「实施中发现的问题」#3。
9. 六处清单（**34 / 「三十四」/ 「十七条」/ `without_embedding` 26 项**）：`add_parser` 的注册、`set_defaults(handler)`、`main()` 的"可用：…"、模块 docstring（名字 + 计数 + 分档说明）、`epilog` 两段、`tests/test_cli.py` 的 `names` 与 `without_embedding` 两份**手写**清单。`MM_WITHOUT_CORPUS` **不加**它（它 `--store` 必填）。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **A18-活行**：`--id 1001` ⇒ **0**，表头是该 kind 的**全部列**，且那一行的 `src_id` / `body_text` 都对 | 只打一列 / 退 3 ⇒ 红 |
| **A18-没有**：`--id 8888`（库里没有）⇒ **1** + 「总库里没有 `answer/8888`」 | 用 3 报"没有" ⇒ 红（**数据没有 ≠ 参数错**）；退 0 出空表 ⇒ 红 |
| **A19**：删掉 1001（墓碑）⇒ 它**不在**列表里；`--id 1001` 也报"没有"（**退 1**） | 列表走 `rows_in`/`all_rows` 不过滤墓碑 ⇒ 红 |
| **A20**：`--author followed` ⇒ 恰好 2 条（1001/1002）；`--author <32 位 hex>` ⇒ **0 条**（不静默当成"没写"） | 拿 `user.src_id` join 或把 hex 当匹配 ⇒ 红 |
| **A21**：夹具给 `voteup_count` 99 / 100 / 101，`--min-voteup 100` ⇒ **100 与 101 两条**（含等号） | 写成 `>` ⇒ 100 那条丢 ⇒ 红 |
| **A22**：`--kind question --author u1` ⇒ **3** + 「`question` 没有 `author_id` 这一列（可用的过滤：`created_at`）」；且 stdout **没有表** | 静默忽略该过滤 ⇒ 返回全表 ⇒ 红（**假读数**） |
| **A23-a**：`--limit 0` ⇒ **没有数据行**，只有计数行 | 把 `LIMIT 0` 当"不限" ⇒ 全列 ⇒ 红 |
| **A23-b**：`--offset 999` ⇒ 空表 + 本页 0 条 + **0** | 越界报错（1/3）⇒ 红 |
| **A23-c**：5 条数据上 `--limit 2` 与 `--limit 2 --offset 2` 的 `src_id` **不重叠**，且并起来 4 条 | 忽略 `--offset` ⇒ 两页相同 ⇒ 红 |
| **A24**：`--workspace <区内 1 条>` 与不带 `--workspace`（全库 5 条）在同一夹具同一过滤下**读数不同** | 漏工作区过滤 ⇒ 两个读数相同 ⇒ 红 |
| **A25**：`--kind nosuchkind` ⇒ **3** + 「这个库没有 `nosuchkind` 这一类（有的是：…）」 | 空表 + 0 ⇒ 红（**拒绝必须与空集分得开**） |
| **A26（R7）**：`mm-relational` 的参数表里有 `--store`（且 `--app-db` 可选存在），**没有** `--data-dir` / `--embedding` | 少 `--store` ⇒ 红 |
| `--order -voteup` 真的倒序（三个已知 `voteup_count` 的行按降序排） | 忽略 `--order` ⇒ 红 |
| **只读**：跑前后语料库 `head` 不变，且空库上**不多出 0 字节段文件** | 顺手表化行段 ⇒ 多出 `<kind>.rows` ⇒ 红 |

**变异锚点**：`--id` 查不到退 3（不是 1）；`--kind` 不认识返回空表（不是 3）；不支持的过滤静默忽略；`--author` 去解析 hex；`--min-voteup` 用 `>`；`--limit 0` 当不限；忽略 `--offset`；漏 `--workspace` 过滤；空 kind 也物化行段。

---

## Task T-7：收口（命令计数 34 的对账 + 变异脚本 + 全量）

**Files:** `src/sentidb/cli.py`（docstring 计数与 epilog）、`tests/test_cli.py`（清单对账）、`tests/test_authz.py`（`MM_WITHOUT_CORPUS`）、`scripts/mutation_admin_read.py`（新）、本计划（勾完成标准）

**步骤**
1. **命令计数 34 的**六处**逐处对**（T-6 落地 `mm-relational` 时**已经**改到位——本 Task 只**对账**，不重改）：
   | # | 处 | 今天 | 收口后 |
   |---|---|---|---|
   | ① | `sub.add_parser(...)` 的调用数 | 31 | **34** |
   | ② | `set_defaults(handler=...)` | 31 | **34** |
   | ③ | `main()` 的"可用：…" | 31 个名字 | **34 个** |
   | ④ | 模块 docstring 的「三十一个子命令」+ 三条新命令的分档说明 | 三十一 | **三十四** |
   | ⑤ | `epilog` 两段（第一段的 `without_embedding` 名单；最后一段的「**十四条** mm-*」） | 十四条 | **十七条** |
   | ⑥ | `tests/test_cli.py` 的 `names`（手写集合）与 `without_embedding`（手写期望，**23 → 26** 项） | 31 / 23 | **34 / 26** |
2. **`epilog` 的「十七条」要**有判据**：既有用例只断"每个名字在 epilog 里露过脸"，**不断人数** ⇒ 在 `test_the_subcommand_lists_agree_with_the_registry` 里加一条"epilog 里那句 `十七条 mm-*` 的 17 == 注册表里 `mm-` 前缀的条数"。
3. **`tests/test_authz.py` 的 `MM_WITHOUT_CORPUS`** += `mm-audit` / `mm-quota`（**不加** `mm-relational`：它 `--store` 必填）：两者都只读 `app.db`，一个向量都不读 ⇒ 没有 `--store` 是**对的**，不是漏挂。
4. **`scripts/mutation_admin_read.py`**：**24 条变异体 + 1 条反向 canary**（A1–A17 十五条 + A18–A26 九条）（结构与 `mutation_line6_authz.py` 逐节同形：`--check` 只用 `gate_problems`、跑变异时用 `clean_tree_problem` 的脏树闸门、每条带唯一 `MUTXnn` 标记、`_canary` 断言"模块来自本工作区 `src` 且源码里带标记且不是从 `.pyc` 加载"）。
   - **为什么新起一个脚本、不并进 `mutation_line6_authz.py`**：那个脚本的自述是"T-d 的门 + T-j 的十条锚点"，本轮是**一整族新的读表面**（24 条，跨 `cli.py` 与 `appdb.py` 两个文件）；并进去会让"一个脚本 = 一件事"的边界消失，而本仓其余脚本都是按 Task/主题分的。新脚本被 `tests/test_mutation_anchors.py` 的 `mutation_*.py` glob **自动收进**，不需要改那个测试。
5. **全量**：`python -m pytest -q -p no:cacheprovider`，按「基线 **2726** + 实测净增」报，**绝对条数只作记录**。
6. **`--check` 全部脚本**：44 个既有 + 1 个新增 = **45 个**，逐个跑 `--check`（只核锚点、不动字节、不调 git）。
7. **干净 `git archive` 副本**：副本内 `git init && git add -A && git commit`，在里面**完整跑一次** `scripts/mutation_admin_read.py`（这次是真跑，不是 `--check`）——证明"全杀"不是只在脏工作区里成立。⚠️ 解包必须用 **python `tarfile`**（Windows `bsdtar` 会解坏非 ASCII 文件名 ⇒ 假红），且 `extractall()` 在 3.11 上**没有** `filter=` 参数。
8. `python scripts/check_doc_references.py` ⇒ 悬空 **0**。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **A13-注册表**：`_subcommands()` 有 **34** 条，其中 `mm-` 前缀 **17** 条 | 少一条 ⇒ 红（T-3/T-4/T-6 没落地） |
| **A13-names**：`tests/test_cli.py` 的手写 `names` 集合 == 注册表集合（34 个） | 从注册表生成期望 ⇒ 恒真 ⇒ 红；漏一个名字 ⇒ 红 |
| **A13-计数**：docstring 那句中文数 == 34（`_chinese_number("三十四")`） | 改漏 ⇒ 红（这就是"每加一条命令就改一次"的那一格） |
| **A13-可用**：`main([])` 的"可用：…"里恰好 34 个名字 | 漏 ⇒ 红 |
| **A13-epilog**：第一段含全部 `without_embedding`（**26** 项）；最后一段那句「十七条 mm-*」的 17 == `mm-` 条数 | 漏一条 `without_embedding` ⇒ 红；写「十四条」/「十六条」⇒ 红 |
| **A13-门面**：`without_embedding` == **26** 项的手写期望集（23 + `mm-audit` + `mm-quota` + `mm-relational`） | 从注册表生成 ⇒ 恒真 ⇒ 红；两条新命令里挂一个 `--embedding` ⇒ 红 |
| 45 个 `mutation_*.py` 的 `--check` 全绿 | 任一锚点过期 / 空转 ⇒ 红 |
| 全量用例：基线 2726 + 净增，**既有用例一条不删不放宽** | 删/放宽 ⇒ 红（"比上一步只多不少"） |
| 干净副本里 `mutation_admin_read.py` **完整跑一次**全杀（24/24），反向 canary 存活 | 只在脏工作区全杀 ⇒ 红 |

**变异锚点**（`scripts/mutation_admin_read.py`，**MUTX01–MUTX24 + R01**）：
`--all` 的 admin 门拆掉 / `--list` 的 WHERE 顺手放宽（**A3，必须被杀**）/ `工作区数` 漏 `store_id` / `今日次` 读 `uses_bytes` 那本账 / 本月次用当日行 / 凭据只看 `is_file()` / `mm-audit` 顺手写审计 / `LIMIT 0` 当不限 / `mm-audit` 排序改 ASC / `who` 从 `principal` 表 join / 漏「（已删）」后缀 / `mm-quota` 未按人过滤 / 阈值写死 500 / `--members` 的权限用 `--list` 的过滤顶替 / 不折叠（直接 `SELECT … FROM member`）/ 用"库里有活行"过滤掉墓碑成员 / `--id` 查不到退 3 / `--kind` 不认识返回空表 / 不支持的过滤静默忽略 / `--author` 解析 hex / `--min-voteup` 用 `>` / 忽略 `--offset`；**R01** = `--all` 分支里只加一句注释（空变异，必须**存活**）。

---

## 判据原则（spec §5 的 13 条 + 本仓三条纪律）

1. **每条判据都要给"改错哪一行会红"**：写不出 = 这条判据不存在（本计划的每个 Task 都配了变异锚点，T-7 把它们落成脚本）。
2. **"变异被杀"要区分语义杀与崩杀**：看**失败消息**，不只看 `[KILLED]`。`int(None)` 的 `TypeError` 也算"杀掉"，但不证明任何语义 —— 报告里逐条标注。
3. **恒真有三种形态**：① 恒抛（`pytest.raises` 对任何输入都抛）；② 双侧过滤后的 `set` 差集；③ **断言取的值在"正确实现"与"错误实现"下相同**。
   ⚠️ **第四种**：**锚点钉在不会被执行的代码上** —— 变异体"存活"其实是因为那条路径没跑。
4. **"等价变异" ≠ "当前用例不可判"**：前者任何用例都区分不了（**不需要**用例），后者有真实风险只是没造注入点（**应该**补用例）。
5. **实现有、判据无 = 没做**：每条新守卫都要有一条"删掉它就红"的用例。
6. **拒绝必须与"空结果"分得开**：A1/A10 的 `3 + 权限` 与"列出 0 行"是两件事（`--all` 在**空库**上退 0 并列出 0 行；**不是 admin** 退 3）。
7. **不许把约定写成机制**：`audit` 无索引（全表扫）、凭据≠在线、`工作区数` 只数**拥有**的区——报告照实写。

---

## 完成标准

> ⚠️ **这一节必须保留未勾选的 `- [ ]`**：`scripts/check_doc_references.py` 用「`## 完成标准` 里有没有未勾选的框」判定计划**是否还在执行中**；写成编号列表会被判成"已完成"，于是本计划承诺新建的文件（`tests/test_admin_read.py` / `scripts/mutation_admin_read.py`）会被报成**悬空**。**全部做完后逐条勾上**。

- [x] A1–A26 逐条有能红的用例，且报告里逐条给出**实测读数**（不是"绿了"三个字；读数由 `_scratch/readings.py` 逐条打出，夹具与 `tests/test_admin_read.py` 同一份）；
- [x] 每个 Task 的判据全绿，**每条都能指出"改错哪一行会红"**（变异杀灭记录见 `scripts/mutation_admin_read.py`）；
- [x] 全量按「基线 2726 + 实测净增」报，**绝对条数只作记录**（基线 **2726 passed / 1 deselected** ⇒ 收口 **2779 passed / 1 deselected**，净增 **+53** = `test_admin_read.py` 的 52 条 + `test_mutation_anchors.py` 为新脚本多出的 1 条参数化）；
- [x] `tests/test_mutation_anchors.py` 全绿（**47 passed**，钉 **45** 个 `mutation_*.py` = 44 个真脚本 + 1 个 helper；含新变异体过空转闸门）；
- [x] `check_doc_references.py` 悬空 **0**；干净 `git archive` 副本的 `test_doc_references.py` 绿（**3 passed**，副本内 `git init && git add -A && git commit` 之后跑）；
- [x] 注册表 **34** 条（**17 条 `mm-*` + 17 条 doc 库**），六处清单逐处对上（含 epilog 的「十七条」、`without_embedding` **26** 项）；
- [x] `src/` 不留 `TODO` / 临时文件；`import scripts/` = **0**；`print` 只在 CLI + 基线那 3 个模块（`db.py` 1 / `pulsescope.py` 2 / `web.py` 11，**本轮一个都没加**）；`MUT` 仍是基线那 **3 处**（`multimodel.py` 1 / `row_segment.py` 2，都是**引用变异锚点原文**的注释——删了会破坏锚点）；
- [x] **24/24 变异体全杀**：工作区一次（24/25，R01 存活）+ **干净 `git archive` 副本一次**（24/25，R01 存活，退出码 0）；每条都核对过**失败消息**（语义杀 vs 崩杀，见报告）；
- [x] `git status` 干净（**不提交 plan-2 / spec 的既有文档**）。

---

## 明确不做（spec §4 / §6 + 本计划补充）

| 不做 | 为什么 |
|---|---|
| 改 `mm-workspace --list` 的语义 | 会让 **P11a** 的判据变成假的（那是 plan-2 的一条判据；A3 就是它的守护者） |
| 改 `mm-account --list` 的默认输出 | 状态要 `--status` 才出现（`④`：今天**没有**用例挡这一格 ⇒ 本计划新造） |
| 任何写能力 | 本 spec 只加读 |
| 「在线」这个词 | session 文件是**凭据**，不是活连接（spec §3.2） |
| 给 `audit` 加索引 | 要改 DDL，与"只加读"的范围无关（spec §6 已登记全表扫） |
| `mm-audit --limit` 之外的分页（`--offset` / 游标） | spec 没要；`--limit` + `--who`/`--cmd`/`--kind` 已够课程规模 |
| `mm-quota` 的历史曲线 / 导出 | 只列 `(book, day)` 明细 + 一行汇总 |
| `--members` 的「加入于」显示成**时间** | `at_seq` 是提交号；反查 `commits.log` 才能给出"哪一刻加入的"，本轮不做（spec §3.5 末句） |
| 用户看**自己的**审计 | spec §6 登记：本轮 admin-only |
| `工作区数` 含"共享给自己的区" | spec §6：只数**拥有**的区 |
| doc 库命令进授权模型 | 仍是 OS 目录 ACL（charter R12） |

---

## 已知限制（承 spec §6；本轮实测追加两条）

| 限制 | 说明 |
|---|---|
| `audit` 表**无过滤索引** | 除主键 `id` 外无索引 ⇒ `--who` / `--cmd` / `--kind` 是**全表扫**。课程规模可接受 |
| 「有效凭据」不等于"在线" | 只反映 session 文件存在且未过期；多机/多进程不适用 |
| `工作区数` 只数**拥有**的区 | 不含"共享给自己的" |
| 用户看不到自己的审计 | 本轮 admin-only |
| **（实测追加①）账号列表里最多只有一行是「有效至」** | `current_session` 要求**恰好一个**有效 session ⇒ 能同时显示「有效至」的只有执行者自己；其他人要么没文件、要么过期 ⇒ `—`。A4 的「mm-logout 后变 —」因此只能在**别人**身上观察（见 `②`） |
| **（实测追加②）`mm-quota --all` 不做 store 过滤** | `quota` 表没有 `store_id` 列（它是"这个人用了多少次"，与库无关）；`工作区数` 才按 store 过滤 |
| **（实测追加③）`--members` 的「加入于」是提交号，不是时间** | 成员行只有 `at_seq`；要时间得反查 `commits.log`（本轮不做，见「明确不做」） |

---

## 实施中发现的问题（执行期间逐条追加；T-7 汇总为索引）

每条只写**指针 + 一句话**，完整裁定（含 supersedes / 分级）见 `DECISIONS.md` 的同号条目。

| # | 发现（计划与代码不符 / 计划没写到） | 登记 |
|---|---|---|
| 1 | **A1 的「不含「登录」」不可字面满足**：`_require_admin` 的既有文案是「这是**权限**，不是登录状态 …… 角色在 `principal` 表里，登录不会改它」——它**故意**把两个词并排说出来。忠实形态 = 断 `mm-login` / `还没有登录` / `session expired` 三个登录档专有说法都不在 + 「不是登录状态」在。**文案一个字都不改**（改它就是改 plan-2 的契约） | 计划 T-1 的判据已按忠实形态写；`DECISIONS` 无需新立（不改契约） |
| 2 | **`mm-account --list` 的默认列今天没有任何用例钉住**（brief 说"既有用例断的是默认列"，实测**不是**：`tests/test_authz.py` 两处只断名字出现过）⇒ 本计划在 T-2 新造了这条判据 | 计划 `④`；不改既有用例 |
| 3 | **spec §3.6 的「`--app-db` 不给则等价『无身份』」与 §1.1 的门冲突**：命令层的 `_require_mm_login` 对**所有** `mm-*`（除三条豁免）都要 session，而 `--app-db` 有缺省值 ⇒ 不给它仍要登录。**本计划按既有门实现**（不动 §1.1、不加第 4 条豁免），把 §3.6 那句登记为**待主控裁定** | 报告「冲突」一节；不改契约 |
| 4 | **排期**：`mm-relational` 是新命令 ⇒ 六处清单**必须在 T-6 就改到 34/17/26**，否则 `test_the_subcommand_lists_agree_with_the_registry` 当场红。所以收口（T-7）**不是再改一遍数值**，而是对账 + 全量 + 干净副本 + 完成标准 | 计划 T-6 步骤 9 / T-7 步骤 1 |

---

## 裁定记录（本计划开工时的既有裁定，冲突时以此为准）

| 编号 | 内容 |
|---|---|
| **D-45** | `quota` 与 `audit` 两张表的 DDL 由 plan-2 接管；`audit.who` 是 `principal.name` **快照** + `principal_id` 可信那一半 + `principal_deleted` 标记列 |
| **D-49** | 身份规则：**恰好一个有效 session** 才是当前身份；多有效 ⇒ 列名字、绝不猜 |
| **D-59 ⑧** | 读命令**不写审计** ⇒ A6 是它的守护者 |
| **D-60 ①** | 字节账**只记不拒** ⇒ `今日字节` 只是显示，不参与任何拒绝 |
| **P11a** | "别人的 `private` 区不出现在 `--list`" ⇒ A3 是它的守护者 |
| **R7** | `mm-` 前缀 = 不操作 doc 库 ⇒ A12（全部 `mm-*` 都接受 `--app-db`、都没有 `--data-dir`） |
| **「六处清单」口径** | 沿用 plan-2 的 T-j / T-k：`add_parser` / `set_defaults(handler)` / `main()` 的"可用：…" / 模块 docstring（名字 + 中文计数）/ `epilog` 两段 / `tests/test_cli.py` 的 `names` 与 `without_embedding` 两份**手写**清单 |
