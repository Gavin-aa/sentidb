# 管理视角的只读能力（子项目 0）

**日期**：2026-11-04
**前置**：plan-2（`docs/superpowers/plans/2026-10-31-sentidb-roles-and-workspace.md`）已完成并合并入 `master`（`09c0901`，2726 passed）。
**关系**：本 spec 是 plan-2 的**补口**——plan-2 把"谁能写"规定到逐格（spec §4 权限矩阵），但没有给 admin 一个"看全局"的入口。Web 前端要做管理页，先得有这些读能力。

---

## 1. 问题（实测，不是推测）

| # | 实测事实 | 后果 |
|---|---|---|
| 1 | `appdb.list_workspaces` 的 SQL 是 `WHERE owner = ? OR visibility = 'shared'`，**没有 admin 分支** | admin **看不到**别人的 `private` 区 |
| 2 | 同一 admin 能 `mm-workspace --delete <别人的 ws_id>` 并返回 **0** | **能删、看不见** ⇒ 不知道 `ws_id` 就删不掉，而 `ws_id` 本该由列表给出 |
| 3 | `git grep 'INSERT INTO audit' -- src/` = **1**（`appdb.record_audit`），但**没有任何读 `audit` 的命令** | 审计**只写不读** ⇒ 记了没人看得到 |
| 4 | `quota` 表在记账（`_charge_command` / `_record_bytes`），但**没有任何命令读它** | 用户看不到"我今天还剩几次"，而额度耗尽是**命令退 3** 的真实原因 |
| 5 | `mm-account --list` 只输出 `id / name / role / created_at` | 没有"这个账号有几个区、用了多少配额、凭据还有效吗" |

**第 1 条要特别说清**：这**不是漏了**，是 P11a 的**有意设计**（"别人的 `private` 区不出现在 `--list`"）。所以本 spec **不许改 `--list`**，只能新增一条 admin 专用的路径。

---

## 2. 新增的读能力（方案 A：**3 条新命令 + 3 个 opt-in 开关**）

| # | 表面 | 谁能用 | `--store` | `--app-db` | 语义 |
|---|---|---|---|---|---|
| 1 | `mm-workspace --all` | **仅 admin** | 必需 | 必需 | 列出**当前库全部**工作区（所有 owner、所有可见性），带 `owner` 名字；与 `--list` **共存**，二者语义不同 |
| 2 | `mm-account --list --status` | **仅 admin** | 不要 | 必需 | 在 `--list` 的列后**追加**状态列（见 §3） |
| 3 | `mm-audit` | **仅 admin** | 不要 | 必需 | 读 `audit` 表，**倒序**（`id DESC`），默认 `--limit 50` |
| 4 | `mm-quota` | **任何登录者**（自己）；admin 加 `--all` 看全部 | 不要 | 必需 | 读 `quota` 表，按 `(book, day)` 汇总 |
| 5 | `mm-workspace --members WS_ID` | **能看到该区的人**（owner / 收到 `shared` / admin） | 必需 | 必需 | 列出该区的**活成员实体**（按 `(at_seq, m_id)` 折叠取最后一条 `op`），并标出每个实体**在库里是否还有活行** |
| 6 | `mm-relational` | **任何登录者**（区内则受工作区可见性约束） | 必需 | 可选 | **纯关系**读写面：按主码查单条 · 列表/浏览 · 按作者 · 按赞数 · 按区过滤。**不需要向量条件**（与 `mm-query` 的混合检索并列，互不替代） |

命令计数：**31 → 34**（`mm-audit` + `mm-quota` + `mm-relational`；`--all` / `--status` / `--members` 都是既有命令的开关，不加命令）。`mm-*` 由 **14 → 17 条**。

**为什么 `mm-quota` 必须独立、不能塞进 `mm-account --status`**：普通用户也要看"我今天还剩几次"。塞进 admin 专用命令，这个数字**只有 admin 能看到**，而它恰恰是**普通用户最需要知道的数字**（额度耗尽 ⇒ 退 3）。

**为什么 `--members` 也在本 spec**（第一条实测依据）：`appdb.workspace_member_keys` 今天**只被 `cli.py` 当作查询过滤器**（`_mm_workspace_view`），**没有任何命令把它打印出来** ⇒ 界面上"我的区里有哪些实体"这一页**没有后端能力**。而这是工作区概念的核心（"我盯的这批实体"），不是可选装饰。

**为什么 `mm-relational` 不可省**（三条实测依据）：
1. `mm-query` / `mm-hybrid` 的 **三个条件全部必填**（`FIND` + `FOLLOWING` + `SIMILAR`/`VECTOR`），我实测少一个就退 1 ⇒ **"列出一条用户的所有回答"这件事今天没有任何命令能做**；
2. `MultiModelStore.all_rows` / `live_rows` 在 `cli.py` 里**只被 `mm-info` 用来数个数** ⇒ **没有任何命令能列出实体**，而"从总库里挑实体加进区"必须能列；
3. `mm-history` 只给**版本摘要**（`digest` / `n_bytes`），**不吐正文** ⇒ **"按主码查一个实体并显示它"也做不到**，而这正是"确认要不要加它"的前置步骤。

⇒ 一条 `mm-relational` 同时覆盖上述三件事；`mm-query` 的语义**一个字不改**（它的判据全部保留）。

---

## 3. 每条的字段与默认值

### 3.1 `mm-workspace --all`
列：`ws_id / name / owner（principal.name）/ visibility / created_at / 规模`。
`规模` 与 `--list` 同口径（`workspace_size`，活行数）。
排序：`created_at, ws_id`（与 `--list` 一致）。

### 3.2 `mm-account --list --status` 追加的列
| 列 | 来源 | 说明 |
|---|---|---|
| `工作区数` | `appdb.count_workspaces(..., store_id=?)` | **当前库**的区数（不给 `store_id` 会跨库混算 ⇒ 必须给） |
| `今日次` | `quota(book='cmd', day=business_day())` | `used_cmds` |
| `本月次` | `quota(book='cmd')` 按 `substr(day,1,7)` 求和 | `used_cmds` 月累计 |
| `今日字节` | `quota(book='bytes', day=business_day())` | `used_bytes` |
| `凭据` | session 文件是否存在且未过期 | 显示 `有效至 <ISO>` 或 `—` |

⚠️ **不许叫「在线」**：session 文件是**凭据**，不是活连接；库里没有心跳概念。措辞固定为「**有效凭据**」。

### 3.3 `mm-audit`
列：`id / at / who / cmd / target_kind / target_src_id / seq / affected_rows / note`（`principal_deleted` 以 `who` 后缀 `（已删）` 呈现，不单列）。
参数：`--limit N`（默认 **50**，`0` ⇒ 只数不列）、`--who NAME`、`--cmd PREFIX`、`--kind KIND`。
排序：`id DESC`（最新在前）。
**只读**：本命令**不写 `audit`**（D-59 ⑧：读命令不写审计）。

### 3.4 `mm-quota`
默认：**自己的**行。admin 加 `--all` ⇒ 所有 principal（带名字）。
列：`who / book / day / used_cmds / used_bytes`；末尾一行汇总 `今日次 X/500 · 本月 Y/10000`（阈值从 `config` 读，与 T-i 同源）。
参数：`--all`（admin）、`--principal NAME`（admin，指定一个）。

### 3.5 `mm-workspace --members WS_ID`
列：`kind / src_id / 加入于 at_seq / 在库里的状态`。
- **活成员** = 按 `(at_seq, m_id)` 折叠后 `op='add'` 的那些（`workspace_member_keys` 的同一契约，D-56 ⑨：纯读不收 `store_id`）。
- `在库里的状态` ∈ {`活`（库里有活行）, `已删/墓碑`（库里没有活行了）} ⇒ **必须显示**：成员行会保留（spec §3.3 的写入守卫不是全称不变量），但**查询看不见墓碑** ⇒ 不显示这一列的话，用户会问"我明明加了它，为什么查不到"。
- `加入于 at_seq` 是**库的提交号**（不是时间）；要时间得从 `commits.log` 反查，本轮**不做**（§6 登记）。
- 权限：owner / 收到 `shared` 的人 / admin 可看；其余 ⇒ **3**（与 `mm-query --workspace` 同一套 `require_workspace_readable`）。
- 空区 ⇒ 表头 + 一行「这个区还没有成员」，退出码 **0**（**不是** 1：空区是合法状态）。

### 3.6 `mm-relational`
```
mm-relational --store DIR --kind KIND [--id SRC_ID]
              [--author TOKEN] [--min-voteup N]
              [--limit N] [--offset N] [--order {src_id,voteup,-voteup,created_at,-created_at}]
              [--workspace WS_ID] [--app-db PATH]
```
- **`--kind` 必填**；合法值来自库的 schema（与 `mm-info` 的 `活行 <kind>` 行同一份来源）。不认识的 kind ⇒ **3** + 「这个库没有 `KIND` 这一类（有的是：…）」。
- **单条模式**：给了 `--id` ⇒ 输出该实体存活的全部列（表头 + 一行），退出 **0**；**库里没有活行** ⇒ 退出 **1** + 「总库里没有 `KIND/SRC_ID`」（**不是 3**：ID 格式没错，是数据没有它）。
- **列表模式**：`--limit` 默认 **50**、`--offset` 默认 **0**、`--order` 默认 `src_id`；`--limit 0` ⇒ **只输出计数行**。`--offset` 超出行数 ⇒ 空表 + 计数 0 + 退出 **0**（空结果是合法状态）。
- **只列活行**：墓碑不出现（与所有读路径一致）；单条模式查墓碑也按"没有"处理。
- **过滤按 kind 的声明列，不支持就报错、绝不静默忽略**：
  - `--author TOKEN` ⇒ 过滤 `author_id`。⚠️ **`author_id` 里存的是 `url_token`**（实测 answer 行 `author_id='u2'`），**不是 hex user_id** ⇒ 直接比较，不做解析。
  - `--min-voteup N` ⇒ 过滤 `voteup_count`（`>=` 语义在列名上写清）。
  - **声明列（实测 `indexed_columns`）**：`answer → author_id / question_id / voteup_count / created_at`；`question → created_at`；`user → follower_count / answer_count`；`article → author_id / like_count`；`pin → author_id / like_count`。
  - ⇒ 对**没有该列**的 kind 用该过滤（如 `question --author` / `user --min-voteup`）⇒ **3** + 「`question` 没有 `author_id` 这一列（可用的过滤：`created_at`）」。**静默忽略会给出假读数** —— 那是本仓反复栽过的坑。
- `--workspace WS_ID` ⇒ 只在**该区成员集**内（复用 `require_workspace_readable` 与 `_mm_workspace_view` 的同一套过滤；权限同 `mm-query --workspace`）。
- **输出列**：每 kind 一套，由 schema 声明；**至少含 `src_id`** 与一列摘要（有 `title` 用它，否则 `body_text`/`excerpt`/`headline`，都没有就只出 `src_id` + 列名清单）。
- **`--app-db` 有缺省值**（`<仓库根>/data/app.db`），它只是**session 的定位处**。⚠️ **不给 `--app-db` 不等于"免登录"**：`mm-` 前缀一律要求登录（spec-4 §1.1），`_require_mm_login` 对所有 `mm-*`（除 `--init` / `mm-login` / `mm-logout` 三条豁免）都要 session。所以 `mm-relational` **与其他 `mm-*` 一样要求已登录**；`--workspace` 的可见性判定额外要身份 ⇒ 未登录时也走 **3**。
  （本 spec 初稿曾写"不给 `--app-db` 则等价无身份"，**那是错的**：`--app-db` 的缺省值会让门照样生效。已按实现订正。）
- **R7 例外说明**：本命令只带 `--store`（不带 `--app-db` 也成立），满足「`--store` 或 `--app-db` 之一」。
---

## 4. 不许做的事

| 不做 | 理由 |
|---|---|
| 改 `mm-workspace --list` 的语义 | 会让 **P11a 的判据变成假的**（那是 plan-2 的一条判据） |
| 改 `mm-account --list` 的**默认**输出 | 既有用例断的是默认列；状态要 `--status` 才出现 |
| 改 `mm-query` / `mm-hybrid` 的语义（把必填变成可选） | 那是**混合查询的定义**；本 spec 用**另一条命令** `mm-relational` 提供"无向量"的查询，不动它们的判据 |
| 静默忽略不支持的过滤条件 | 会给出**假读数**（本仓反复栽过的坑）⇒ 必须报错并列出可用过滤 |
| 任何**写**能力 | 本 spec 只加读 |
| 「在线」这个词 | 见 §3.2 |
| 给 `audit` 加索引 | 见 §6 已知限制 |
| 批量加入工作区（一次提交多行成员） | 见 §6；界面按 N 次 `mm-ws-add` 调用实现，每次一条提交点 + 一条审计行 |

---

## 5. 判据（每条都给"改错哪一行会红"）

| 判据 | 红了长什么样 |
|---|---|
| **A1** `--all` 仅 admin：bob 跑 ⇒ **3** + 消息含「权限」+ **`mm-login` / `还没有登录` / `session expired` 三个登录档专有说法都不在** + 「不是登录状态」**在**。⚠️ **不许写成"不含『登录』"**：既有文案本身就含"不是**登录**状态"（实测），那条判据字面不可能满足 | 门写错（放给 user）⇒ 红；文案混 ⇒ 红 |
| **A2** `--all` 能看到别人的 `private` 区（含 `owner` 名字） | 漏 `admin` 分支 ⇒ 红 |
| **A3** `--all` **不改变** `--list`：同一库、同一 admin，`--list` 仍**看不到** bob 的 `private` | 图省事把 `--list` 也放宽 ⇒ 红（**这条保护 P11a**） |
| **A4** `--status` 的五个读数**各自可红**：建 1 个区 ⇒ `工作区数` +1；申请 1 次 ⇒ `今日次` +1；**直接往 `quota` 表种一行 `book='bytes'`** ⇒ `今日字节` 变正数；`mm-logout` 后 ⇒ `凭据` 变 `—` | 任一列写死/复述别的列 ⇒ 红。⚠️ **不许用 `mm-corpus-add` 造字节**：那是真出网（`corpus._http_get`）的命令，读命令的判据不该依赖网络；种一行 `quota` 就够了（本条测的是**读**，不是记账） |
| **A5** `--status` 的 `工作区数` 只数**当前库**（跨库夹具：同一人在两个库各 1 个区 ⇒ 各显示 1，不是 2） | 漏 `store_id` ⇒ 显示 2 ⇒ 红 |
| **A6** `mm-audit` **只读**：跑前后 `app.db` 的 `audit` 行数不变、`head` 不变 | 顺手写了审计行 ⇒ 红 |
| **A7** `mm-audit --limit` 边界：`0` ⇒ 只出汇总行；`1` ⇒ 恰好 1 行；`> 总行数` ⇒ 全部行、不报错 | 把 `LIMIT 0` 当"不限" ⇒ 红 |
| **A8** `mm-audit` 的 `who` 是**快照**：删掉某账号后，该账号的历史行仍显示其名字 + 「（已删）」 | 从 `principal` 表 join 名字 ⇒ 删号后变空 ⇒ 红 |
| **A9** `mm-quota` 自己：bob 只看到 bob 的行 | 未过滤 ⇒ 看到别人的 ⇒ 红 |
| **A10** `mm-quota --all`：非 admin ⇒ **3** + 「权限」 | 无门 ⇒ 红 |
| **A11** `mm-quota` 的 `今日/本月` 阈值**从 `config` 读**：改 `config` ⇒ 立刻反映 | 写死 500 / 10000 ⇒ 红 |
| **A12** `R7`：**五条**表面（`--all` / `--status` / `--members` / `mm-audit` / `mm-quota`）每条都带 `--app-db`（`--all` 与 `--members` 另带 `--store`）；**`mm-relational` 的 R7 由 A26 单独覆盖**；再加一条**注册表驱动**的全体检查：每条 `mm-*` 都有 `--app-db`、都**没有** `--data-dir` | 少一个 ⇒ 六处清单/参数判据红 |
| **A13** 命令计数 **34**：`add_parser` / `set_defaults(handler)` / `main()` 的"可用：…" / 模块 docstring「**三十四**」 / epilog 两段含「**十七条 mm-***」/ `without_embedding` 与 `names` 两份**手写**清单（`without_embedding` 由 23 项 → **26 项**：三条新命令都不需要模型） | 任一漏改 ⇒ 红（T-j 已把这个模式钉成判据） |
| **A14** `--members` 的权限：owner ⇒ **0**；收到 `shared` 的人 ⇒ **0**；**既非 owner 也没收到共享** ⇒ **3** + 消息含「没有共享给你」（与 `mm-query --workspace` 同一句） | 用 `--list` 的过滤当权限门 ⇒ 别人 private 区返回空表 **0** ⇒ 红（**拒绝必须与空集分得开**） |
| **A15** 成员折叠：`add → remove → add` 同一实体 ⇒ 列表里**只出现一次**（活）；`add → remove` ⇒ **不出现** | 直接 `SELECT ... FROM member` 不折叠 ⇒ 出现 2 次或残留 ⇒ 红 |
| **A16** `在库里的状态`：把某 memed 实体在语料侧删掉（墓碑）⇒ 列表里**仍然出现**它、状态显示「已删/墓碑」；同时该实体**不出现在查询结果**里 | 用「库里有活行」过滤掉它 ⇒ 用户看到"加了却查不到、列表也没有" ⇒ 红 |
| **A17** 空区 ⇒ 退出码 **0** + 一行「这个区还没有成员」（**不是** 1） | 把空区当错误 ⇒ 红 |
| **A18** `mm-relational --id` 单条：库里有活行 ⇒ **0** + 全部列；库里没有（或只有墓碑）⇒ **1** + 「总库里没有 `KIND/SRC_ID`」 | 用 3 报"没有" ⇒ 红（**数据没有 ≠ 参数错**）；吐出墓碑行 ⇒ 红 |
| **A19** 列表只列活行：把某条删掉（墓碑）⇒ 它**不在**列表里，但 `--id` 查它也报"没有" | 列表用 `rows_in` 或不过滤墓碑 ⇒ 红 |
| **A20** `--author` 打的是 `author_id`（**存 `url_token`**）：造两个作者各 2 条 ⇒ 各出 2 条；用 hex id 当 author ⇒ 0 条（**不静默当成"没写"**） | 拿 `user.src_id` 去 join 或错当 hex ⇒ 红 |
| **A21** `--min-voteup` 阈值上下各一条：`>100` ⇒ 只出 ≥100 的 | `>` / `>=` 口径写错 ⇒ 边界那一条红 |
| **A22** **不支持的过滤要报错、不许静默忽略**：`--kind question --author u1`（question 只有 `created_at` 索引列）⇒ **3** + 「`question` 没有 `author_id` 这一列（可用的过滤：`created_at`）」 | 静默忽略该条件 ⇒ 返回全表当"过滤结果" ⇒ 红（**这是假读数**） |
| **A23** `--limit 0` ⇒ 只出计数行；`--offset` 超界 ⇒ 空表 + 计数 0 + **0**；`--limit 50 --offset 50` 与 `--limit 50` 的行**不重叠** | 把 `LIMIT 0` 当不限 / 忽略 offset ⇒ 红 |
| **A24** `--workspace` 作用域：区内 1 条 vs 全库 5 条（同一夹具同一 filter） | 漏过滤 ⇒ 两个读数相同 ⇒ 红 |
| **A25** `--kind` 不认识 ⇒ **3** + 「这个库没有 `KIND` 这一类（有的是：…）」 | 空表 + 0 ⇒ 红（拒绝必须与空集分得开） |
| **A26** `R7`：`mm-relational` 的参数表里有 `--store` | 少一个 ⇒ 六处清单/参数判据红 |

---

## 6. 已知限制（登记，不修）

| 限制 | 说明 |
|---|---|
| `audit` 表**无过滤索引** | 除主键 `id` 外无索引 ⇒ `--who` / `--cmd` / `--kind` 是**全表扫**。课程规模可接受；要快得加索引，那会改 DDL 与本 spec 范围无关 |
| 「有效凭据」不等于"在线" | 只反映 session 文件存在且未过期；多机/多进程不适用（charter 明确不做多进程并发登录） |
| `工作区数` 只数**拥有**的区 | 不含"共享给自己的"（那是别人的区） |
| 用户看不到自己的审计 | 本轮 admin-only；要开放"我自己的操作历史"是另一条（登记为不做） |
| **不支持批量加入工作区** | 界面"勾选 N 条一起加"= **N 次 `mm-ws-add`**（每次一条提交点 + 一条审计行）。要一次原子加多行得改 `mm-ws-add` 的契约，属"写能力"，不在本 spec |
| **`mm-relational` 无全文/前缀搜索** | `--author` 是**等值**过滤；正文相似度只能走混合检索（`mm-query`）。本轮**不做** `--grep` 之类的正文子串扫描（那是另一条，且无索引） |
| **`mm-relational` 的 `--order` 只支持声明列** | `src_id` / `voteup` / `created_at` 三种；任意表达式排序不做 |
| **跨 kind 的"这个人写的所有东西"要多次调用** | `--author` 只打该 kind 的 `author_id` 列；要"回答 + 文章 + 想法一起看"得三次调用（界面自行合并） |
| **A1 的措辞已按实测修正** | `_require_admin` 的既有文案里本来就含「这是**权限**，不是**登录状态**」⇒ 「不含『登录』」**字面上不可能满足**。判据必须断的是「`mm-login` / `还没有登录` / `session expired` 三个**登录档专有说法**都不在」+「『不是登录状态』在」。**这一条是对 spec 初稿的自我修正**，文案一个字不改（改了就是动 plan-2 的契约） |

---

## 7. 与既有文档的关系

- **不改** plan-2 的任何判据；本 spec **新增**能力。
- `P11a`（"别人的 private 区不出现在 `--list`"）**继续成立** ⇒ A3 就是它的守护者。
- `D-59 ⑧`（读命令不写审计）**继续成立** ⇒ A6 是它的守护者。
- `D-60 ①`（字节账只记不拒）**继续成立** ⇒ `今日字节` 只是**显示**，不参与任何拒绝。
- `R7`（`mm-` 前缀 = 不操作 doc 库）⇒ A12。
- 「六处清单」与「六处」的计数口径沿用 T-j 建立的做法（见 plan-2 §T-j）。
