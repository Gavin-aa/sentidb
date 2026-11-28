# 补充篇：角色、权限与工作区（覆盖 spec-3 §8 与 spec-4 §3.2 / §4）

- 日期：2026-10-25（第四稿：三轮自审后定稿）
- 状态：**补充篇**（**不占六篇 spec 的编号**；spec-3 与 spec-4 的**共同上位补充**）
- 上位：`charter` + `DECISIONS.md`
- 冲突时：**本篇与 spec-3 §8 / spec-4 §3.2 / §4 冲突，以本篇为准**；其余各节仍以原 spec 为准

---

## 0 定什么

**只回答一个问题**：*"谁，能对哪个库、哪个工作区做哪件事；被拒绝时，用户还有哪条路。"*

**不拥有**：掩码（spec-4 §2）、`corpus_seq`（spec-4 §4）、`IN workspace` 的语法（spec-3 §2）、级联 K1–K6（spec-2 §4）。

---

## 1 术语、范围与授权边界

| 术语 | 含义 | 存哪 |
|---|---|---|
| **principal** | **数据库使用者**（登录者），角色 ∈ {`admin`,`user`} | `app.db` 的 `principal` 表 |
| **user 实体** | **知乎账号**，`kind='user'` 的语料行 | 多模型库的 `user.rows` |
| **主工作区** | **全库**，`bits=None` 哨兵；**不入表、无成员行** | 不是实体，是缺省取景 |
| **个人工作区** | 主库的一个**取景**：静态 key 集合 + 三张掩码 | `app.db` 的 `workspace` / `member` |

### 1.1 授权模型只管 `mm-*` 命令

> **覆盖且只覆盖带 `mm-` 前缀的命令。** doc 库的 **17 条**（`import` `analyze` `query` `search` `hybrid` `update` `delete` `info` `rebuild` `events` `timeline` `docs` `segments` `compact` `migrate` `explain` `relational`）**不在本模型内**：它们没有 `--app-db`/`--store`，**定位不到 session**；硬塞进来只能二选一——从当前目录猜（§2 明确禁止）或给 17 条各加库参数（把库域语义搅乱）。**两条都不做。**
> doc 库命令的真实边界仍是 OS 目录 ACL（charter R12）。

**⇒ 未登录只拦 `mm-*` 命令；`mm-*` 命令**（含既有的 `mm-query` / `mm-hybrid`）**一律要求登录**。

### 1.2 三条推论

1. **个人工作区是取景，不是保密。** 普通用户对主工作区只读 ⇒ 他本就能读全库。所以 **P11 保护的是"工作区这个对象"**（名字 / 成员集 / 规模），**不是数据可达性**。
   ⚠️ **承认一件事**：拒绝 vs 空集的差别本身就是一个**存在性 oracle**（试 `IN workspace` 就能问出"这个区存不存在"）。这与"取景不是保密"自洽；`--list` 过滤的理由是**别让人一眼看出规模**，不是保密。
2. **个人工作区是静态 key 集合**，不是保存的筛选条件（订阅）——`AS OF` 回放语料、不回放筛选条件（§10）。
3. **主工作区 = 取景的全集**，不是成员集。

---

## 2 角色、登录与引导

| 项 | 裁定 |
|---|---|
| 角色 | **只有两个**：`admin` / `user`。不许自定义、不许继承 |
| **引导**（第一个 admin） | **`mm-account --init <name>`**：**仅当 `principal` 表为空**可用，**不要求先登录**，口令由 `--password` 或环境变量给。**不许有默认口令**。这是"未登录不许跑 `mm-*`"的**唯一**豁免 |
| 身份来源 | **登录**。`mm-login` 写 `<app-db 目录>/.sentidb/<principal_id>.session`（**每个 principal 一个文件**——单文件会让后登录者静默顶替前一个人，那是越权不是"没做并发"） |
| session 内容 | 只有 `principal_id` / `store_id` / `expires_at`。**不放口令** |
| 路径基准 | **`--app-db` 的目录**（缺省 `data/app.db`，相对**仓库根**——仓库根 = 从 `__file__` 上溯到含 `pyproject.toml` 的目录，**可注入**）。**不许**从"当前工作目录"猜 |
| TTL | 常量 `32 天`，**可注入**（环境变量 `SENTIDB_SESSION_TTL`）；过期判定 `expires_at <= now` |
| 过期 | **与"未登录"同码**（`USAGE`=3，码表不再加长），但**消息文本必须不同**（含 `session expired`） |
| `--as admin\|self` | **作废**（charter R12 翻案，`DECISIONS` D-21） |
| 引擎层鉴权 | **仍然不做**。授权检查落在**命令层**，每条权限都要有能红的判据（§8） |
| 口令 | `pwd_hash = sha256(salt ‖ pwd)`。⚠️ **不构成安全性**（§10） |
| **删最后一个 admin** | **`USAGE`**。否则表非空 ⇒ 引导不再允许，库**永久只能读** |
| 删账号 | 其 `workspace` / `member` / `current_workspace` / `request` 行**一并删**；**删其 session 文件**；`audit` 行**保留**（`who` 快照成名字，标注主体已删）；`quota` 历史账**保留** |
| 口令重置 | **不做**（直接改 `app.db`） |

---

## 3 工作区与成员

| | 主工作区 | 个人工作区 |
|---|---|---|
| 是什么 | 全库（`bits=None`） | 主库的一个静态 key 子集 |
| 在哪 | **不入表** | `workspace` + `member` |
| 谁能改 | 没人能"改主工作区" | **`owner` 可改/改名/删/共享**；**admin 只能删**（不能替别人改内容） |
| 删它 | —— | 只删 `member` / `workspace` / 相关 `current_workspace` 行；语料零字节变动 |

### 3.1 成员语义（**按 `head` 是状态表，不是事件流**）

> 在 `s` 时刻的成员集 = 取所有 `at_seq ≤ s` 的行，按 `(at_seq, m_id)` 升序，对每个 `(ws_id, kind, src_id)` 保留**最后一条** `op`；`op='add'` 即在集合里。

**同一个 `at_seq` 内，一个 `(ws, key)` 只有一行**（`UNIQUE (ws_id, kind, src_id, at_seq)`）——它是"这个 head 上的状态"，就地改 `op`，不追加。

⚠️ **两点必须一起接受**：
1. **`UNIQUE` 不能含 `op`**：含 `op` 的话"同一个 head 窗口内 移出→移回"会撞唯一约束 ⇒ 只能 `INSERT OR IGNORE` ⇒ 按"最后一条 op"算出**仍是 remove** ⇒ **命令报成功、成员却不在集合里**，且没有判据看得见。
2. **成员不按 `AS OF` 回放"曾加过"这件事**：同一 head 内 add→remove 就地覆盖后，"曾经加过"消失。这是**故意**的——`member` 记的是"某个 head 上的状态"，不是事件流。spec-4 §3.3 的三条推论（回看 `s=4` 时成员可见等）**只在跨 `at_seq` 时成立**，同一 `at_seq` 内不可回看。**`m_id` 的作用随之缩为"同一 head 内多个 key 的稳定输出序"，不再用于判定"最后一条 op"的唯一性。**

### 3.2 `at_seq` 的唯一定义（**两条路径分开写**）

| 路径 | 顺序 | `at_seq` |
|---|---|---|
| **取景**（`mm-ws-add` 成员分支 / `mm-ws-remove`） | **读一次 head** → 同一次里做守卫判定 + 定 `at_seq` → 写成员行 | = 那次读到的 head |
| **审批·抓取** | 提交语料 → **读 head** → 守卫判定（此时实体**已存在**，守卫必过）→ 写成员行 | = 提交后的 head = `request.seq` |

> **"同一次读"这条规则只约束取景路径。** 审批路径必然跨一次提交（它就是那次提交），所以它是"提交后读一次，同一次用于守卫与 `at_seq`"——两种写法都只有一个数，不存在"差 1"。
> **交错是允许的**：审批路径没有锁（charter R12）⇒ 语料提交与写成员行之间若插进别人的提交，`at_seq > request.seq`。语义仍然正确（成员行指向的实体在该 `at_seq` 上可见），所以判据是 **`at_seq >= request.seq`**，不是等号。

### 3.3 写入守卫（**不是全称不变量**）

> **`mm-ws-add` 不许把主库没有的 key 写进 `member`**——撞上就转申请（§6.2）。
> 但**已存在的成员行不因主库的变化而失效**：admin 合法删掉一个被引用实体之后，成员行**保留**，该 key 按墓碑不可见。

⚠️ 若写成全称不变量「`∀ key ∈ member: key 在主库有活行`」，它与**合法**的 `mm-corpus-delete` 冲突 ⇒ 任何校验恒红。

**`follow`（边）不进工作区**：没有行段、没有活行 ⇒ 「主库有活行」恒假 ⇒ `mm-ws-add follow …` 会永久转申请、每次扣配额。**裁定：`mm-ws-add` 收到 `follow` ⇒ `USAGE`（3）**。

**规模上限**（否则一个 user 能把 210,074 个实体全加进自己的区）：每区 ≤ **1,000** 个 key、每人 ≤ **20** 个区，**可注入**（`config` 表），超限 ⇒ `USAGE`。

### 3.4 "当前工作区"

```sql
current_workspace(principal INTEGER PRIMARY KEY REFERENCES principal(id),
                  ws_id TEXT NULL)      -- NULL = 主工作区
```

**优先级**：命令行给了 `--workspace` 就用它（覆盖，不改表）→ 否则用表里当前 principal 那一行 → **`ws_id IS NULL` = 主工作区** → 一行都没有 ⇒ 主工作区（**不是** `USAGE`）。

---

## 4 权限矩阵

| 动作 | admin | user → 主工作区 | user → 自己的区 | user → 别人的 | 未登录 |
|---|---|---|---|---|---|
| 查（`mm-*`） | ✓ | ✓ 只读、全见 | ✓ | 仅 `visibility='shared'` | ✗ |
| 增（语料） | ✓ 直写 | ✗ | 有 ⇒ 改映射；无 ⇒ **转申请** | ✗ | ✗ |
| 改（语料） | ✓ 直写 | ✗ | ✗（自动取新映射） | ✗ | ✗ |
| 删（语料实体） | ✓（K1–K6） | ✗ | ✗ | ✗ | ✗ |
| 从区里移出 | ✓ | —— | ✓ | ✗ | ✗ |
| 建/改名/删/共享区 | ✓ 删任意；内容只 `owner` 改 | —— | ✓ 自己的 | ✗ | ✗ |
| 审批 / 删账号 / 引导 | ✓ | ✗ | ✗ | ✗ | 仅引导 |

**三条要记进报告的**：
1. 这张矩阵是"**命令级 + 区级**"的，**不承诺行级保密**（§1.2-1）。
2. **user 侧零写主库**。⚠️ 但**不许写"主库里每一行 `audit.who` 恒为 admin"**：存量 210,074 个**实体**是 loader 装的，**既没有 `audit` 行、也不是 admin 写的**。
3. **`audit.who` 与 `observed_by` 是两件事**：`who` 由命令层从 session 写（**可信**，存 `principal.name` 快照，另列存 `principal_id`）；`observed_by` 是**自报**，标 `self_declared`。

---

## 5 数据形状（`app.db`：旁路、不进提交点）

**本节只定本轮新增 / 改动的 6 张表。** 另外 5 张仍由各自 spec 拥有：`quota`（spec-3 §7.1）、`audit`（spec-3 §7.2）、`annotation`（spec-4 §5.2）、导入批次表（spec-3 §3.1）、`dangling_exception`（spec-2 §4.3）。**"DDL 只有一处"这句话不成立**——真值分布是 6 + 5。
> ⚠️ **本段的后半句已被 `DECISIONS` D-45 取代**：`quota` 与 `audit` 两张的 DDL 由线 6 / plan-2 接管（它们在 `src/` 零命中，而 P10 与"删账号保 audit"没有表就落不了）⇒ **真值分布是 8 + 3**；`annotation` / 导入批次表 / `dangling_exception` 仍归各自 spec。

```sql
principal(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
          role TEXT NOT NULL CHECK (role IN ('admin','user')),
          pwd_hash TEXT NOT NULL, salt TEXT NOT NULL, created_at TEXT NOT NULL)
-- ⚠️ 上面 `principal.id` 已被 `DECISIONS` D-48 收紧为 `INTEGER PRIMARY KEY AUTOINCREMENT`
--    （裸 INTEGER PRIMARY KEY 会复用行号 ⇒ 删账号后 `quota` 历史账会串到新账号、
--    悬空引用会指向另一个人）。

workspace(ws_id TEXT PRIMARY KEY, name TEXT NOT NULL,
          visibility TEXT NOT NULL DEFAULT 'private'
            CHECK (visibility IN ('private','shared')),
          created_at TEXT NOT NULL,
          owner INTEGER NOT NULL REFERENCES principal(id),
          store_id TEXT NOT NULL,
          UNIQUE (owner, name))

member(ws_id TEXT NOT NULL, kind TEXT NOT NULL, src_id TEXT NOT NULL,
       op TEXT NOT NULL CHECK (op IN ('add','remove')),
       at_seq INTEGER NOT NULL,
       m_id INTEGER PRIMARY KEY AUTOINCREMENT,
       UNIQUE (ws_id, kind, src_id, at_seq))

request(id INTEGER PRIMARY KEY,
        requested_by INTEGER NOT NULL REFERENCES principal(id),
        ws_id TEXT NOT NULL, kind TEXT NOT NULL, src_id TEXT NOT NULL,
        task_key TEXT NOT NULL,                    -- 抓取输入（见 §7）
        state TEXT NOT NULL
          CHECK (state IN ('pending','approved','done','failed','rejected','cancelled')),
        requested_at TEXT NOT NULL,
        decided_by INTEGER, decided_at TEXT,
        seq INTEGER,                               -- 仅"抓取路径"有值
        note TEXT, store_id TEXT NOT NULL)

current_workspace(principal INTEGER PRIMARY KEY REFERENCES principal(id),
                  ws_id TEXT NULL)                 -- NULL = 主工作区

config(key TEXT PRIMARY KEY, value TEXT NOT NULL)

CREATE UNIQUE INDEX request_open ON request (store_id, requested_by, kind, src_id)
  WHERE state IN ('pending','approved');
```

⚠️ **外键类型必须一致**（第三稿这里写错过）：`principal.id` 是 **INTEGER** ⇒ 所有引用它的列都必须是 **INTEGER**。第三稿写成 `owner TEXT … REFERENCES principal(id)`，SQLite 按父键亲和性比较 ⇒ `'alice'` 与 `1` 永不相等 ⇒ 开 `PRAGMA foreign_keys=ON` 时**每条工作区写入都 FK 失败**。

**五件必须一起看的**：

1. **`store_id`**：`at_seq` / `request.seq` 都是"某个库的 head"；盘上同时有 **13 个** `commit.json`。`store_id = sha256(store 绝对路径)[:12]`，由 `mm-login` 写进 session。
   **本轮裁定**：一个 `app.db` 只服务一个 store（登录时 `session.store_id` 与当前 `--store` 不符 ⇒ `USAGE`）。
   ⚠️ **已知边界**：`store_id` 按**路径**算 ⇒ 同路径换库（重建/还原）不会换 id。所以**重建 / `migrate` / 还原之后必须作废 `member` 与未决 `request`**（与 `purge` 同处置，§10）。
2. **`app.db` 在哪**：缺省 `data/app.db`（相对仓库根），`--app-db` 覆盖。**不跟着 store 走**——否则 demo 用 `build/mm_real_v3/mm` 时账号会落进可清理的 `build/`，且 `build/mm_real/mm` 与 `mm.pre_task20` 会共用同一个 `app.db`。
3. **没有迁移**：`app.db` 与上述表**今天根本不存在**（`src/` 0 命中，盘上 0 个）⇒ DDL 直接定死。
4. **为什么不进提交点**：它们不是语料事实（同 spec-3 §7.1 对 `quota` 的理由）。
5. **`quota.subject` 改成 `principal.id`**（`DECISIONS` D-25 的延伸）：原来按 `observed_by` 的**自报字符串**记 ⇒ 换一个自报值就是一套新额度，P10 可被一条参数绕过。

---

## 6 命令面

### 6.1 命名规则与库域

> **`mm-` 表示"这条命令不操作 doc 库"**——要么打 `--store`（语料库），要么打 `--app-db`（旁路库）。**不是"这条命令是新的"。**

**判据是两条合起来**（缺一条都不够）：
1. **每条 `mm-` 命令的参数表里必须出现 `--store` 或 `--app-db` 之一**（光禁 `--data-dir` 太弱：一个从缺省路径取库的命令照样能过）；
2. **每条 `mm-` 命令的参数表里不得出现 `--data-dir`**。

⚠️ **仍然是必要条件、不是充分条件**：给一条 doc 命令挂个没人读的 `--app-db` 也能过。**真要堵死，得靠"所有 `mm-` 命令只走唯一的库打开入口"，那是 plan 的结构判据，不是本节的。**

**旁路库路径**：缺省 `data/app.db`（相对仓库根），`--app-db` 覆盖。**所有 `mm-` 命令都接受 `--app-db`**（session 要它定位）；需要语料的还要 `--store`。

| 命令 | 谁 | `--store` | `--app-db` | 语义 |
|---|---|---|---|---|
| `mm-account --init <name>` | **任何人（仅空表）** | ✗ | ✓ | 引导第一个 admin |
| `mm-login <name>` | 任意 | ✓ | ✓ | 登录（要算 `store_id`） |
| `mm-logout` | 任意 | ✗ | ✓ | 删本 principal 的 session |
| `mm-account` | **仅 admin** | ✗ | ✓ | `--add` / `--list` / `--remove` |
| `mm-workspace` | 任意 | ✓ | ✓ | 7 个模式（下表） |
| `mm-ws-add` | 任意 | ✓ | ✓ | 加进自己的区；主库无 ⇒ 转申请；`follow` ⇒ `USAGE` |
| `mm-ws-remove <kind> <id\|token>` | 任意 | ✓ | ✓ | 从自己的区移出 |
| `mm-corpus-add` | **仅 admin** | ✓ | ✓ | 抓取入库 |
| `mm-corpus-update` | **仅 admin** | ✓ | ✓ | 再观测 |
| `mm-corpus-delete` | **仅 admin** | ✓ | ✓ | 删语料实体（K1–K6） |
| `mm-request` | admin `--list`/`--approve`/`--reject`；user `--mine`/`--cancel` | ✓ | ✓ | 审批 / 查自己的 / 撤回 |
| `mm-info` | 任意 | ✓ | ✓ | 多模型库信息（**不是 `info` 的别名**——它换了库域） |
| `mm-history` | 任意 | ✓ | ✓ | `HISTORY OF <key>`（spec-1 §6.2） |
| `mm-query` / `mm-hybrid` | 任意 | ✓ | ✓ | 既有两条，**本轮补 `--app-db`** |
| ~~`mm web`~~ | —— | —— | —— | **不存在**（charter R10 的"`mm web` 留 S2"改成"不留父命令；将来若做，也是 `mm-web --store`"） |

**`mm-workspace` 的 7 个模式**（**本节是唯一一份**；spec-3 §10 与 spec-4 §7 只写指针）：

| 模式 | 行为 |
|---|---|
| `--list` | 列**主工作区（合成一行，`ws_id=NULL`）+ 自己的区 + `shared` 给自己的区**，标当前区、**规模**；**不列别人 `private` 区** |
| `--create <name>` | `ws_id = "ws_" + 8hex`；`owner` = 当前 principal；**不自动切过去** |
| `--select <ws_id>` | 写 `current_workspace`；**`--select main` = 切回主工作区**（写 `ws_id=NULL`） |
| `--rename` / `--delete` | 仅 `owner`（admin 也能删）；删只删 `member` / `workspace` / 相关 `current_workspace` 行，并把指向它的 `pending` 申请置 `rejected` |
| `--share` / `--unshare` | `visibility` 在 `private` ↔ `shared` 间改；仅 `owner`。⚠️ 没有它 `shared` **永远写不出来** ⇒ P11 绿分支不可达 |

**寻址**：`--select` 与 `IN workspace` **只认 `ws_id`**（`name` 允许跨 owner 重名，仅用于显示）。`IN workspace "<name>"` 若命中多行 ⇒ `USAGE`，要求改用 `ws_id`。

**计数**：今天 **19** + 新增 **12**（`mm-login` `mm-logout` `mm-account` `mm-workspace` `mm-ws-add` `mm-ws-remove` `mm-corpus-add` `mm-corpus-update` `mm-corpus-delete` `mm-request` `mm-info` `mm-history`）= **31**。`cli` docstring 的"十九"→"三十一"。

### 6.2 `mm-ws-add` 的分叉

```
mm-ws-add <kind> <src_id>
  ├─ kind == 'follow' → USAGE（边不进工作区）
  ├─ 主库有活行       → member(op='add', at_seq=写入时 head)      # 纯改映射
  └─ 主库无活行       → request(state='pending', ws_id=当前区)     # 转申请
```

**分支顺序钉死**：**先判"主库有没有" → 再判重 → 再扣配额 → 再插申请**。
- 先判重会让"主库后来有了这个实体"永远返回旧 `request_id`（用户永远看不见它）；
- 判重必须在扣配额之前，否则 `{cmd:1}` 下同一 key 第二次申请会被拒，与幂等打架。

**成员路径幂等**：当前 head 下该 key 的最后一条 `op` 已是目标态 ⇒ 不写。
**申请路径幂等**：`(store_id, requested_by, kind, src_id)` 已有 `pending`/`approved` ⇒ 返回同一 `request_id`，**不看 `at_seq`**；**命中时必须打印它的 `state`**（否则用户会一直重复申请、不知道已经在队列里）。

---

## 7 三条流程

**A｜取景加入（主库有）**：`mm-ws-add answer 777` → 校验有活行 → `member(op='add')` → **主库零字节变动**。

**B｜取景加入（主库无）**：同上但 → 写 `request(pending, ws_id, task_key)` → 返回 `request_id`；`head` 不变；该 key **不进** `member`；配额 +1。

**C｜admin 审批**（`--approve`）：
1. 校验 `request.ws_id` 那个区还在；不在 ⇒ `rejected` + `note`；
2. **先查主库**：已有该实体 ⇒ 直接 `done` + 自动 join（**不再抓取**，`request.seq` **保持 NULL**）；
3. 否则 `approved` → **用 `request.task_key` 走 `_fetch_raw`** 抓取 → 提交入库（`seq` = 批准那一次）→ `done` 记 `seq`；
4. **提交之后**读 head → 守卫判定（实体已在）→ 写 `member(op='add', at_seq = 该 head)`（§3.2）；
5. 失败 ⇒ `failed` + `note`，**不写语料**。

**`--cancel`**：仅申请人、仅 `pending` → `state='cancelled'`（放行 `request_open` 索引，同一 key 可重新申请）；**`used_cmds` 不退**（命令已经发生过）。

**跨库半完成**：语料（`--store`）与 `request`/`member`（`app.db`）是两个库 ⇒ **`approved` 是"可续跑"中间态**，重入时先看主库有没有该实体，有就当第 2 步走。

**"改"没有流程**：admin 调 `mm-corpus-update` 后，`member` 一行不动，查询自动取新版。

**取抓取的输入从哪来**：`request.task_key`（`<prefix>__<endpoint>_p<n>`，与 `state.db.tasks` 的 key 同形）。**没有它，`answer` 这类实体变不出可抓的 URL**（答案要 question id）。

**取数器**：所有抓取只走一个模块级函数 `_fetch_raw(task_key) -> bytes`（**待造**）。用例一律注入 fake；真联网只允许手工验收。
⚠️ "只许有一个"**不可判** ⇒ 本轮**降为约定**，不假装它是判据（同 D-06 拒绝空集判据的理由）。

---

## 8 判据（12 条）

| # | 判据 | **红的样子**（错误实现会写成什么） |
|---|---|---|
| **P1** | user 跑 `mm-corpus-delete` ⇒ 拒绝（3），消息含"权限"且**不含** `session expired` / `mm-login` | ① 忘了 `mm-login alice` ⇒ 得到的是"未登录"⇒ 必须靠文案区分；② 拒绝前已经写了一个字节 |
| **P2** | user 触**写入口清单**任何一条 ⇒ 拒绝 | 清单：`put` / `put_edge` / `put_many` / `put_row` / `delete_many` 的落盘段。⚠️ 这些函数**没有身份参数**（引擎层不鉴权）⇒ 判据形态是**注入计数器断言"调用次数 == 0"**，不是"它抛错" |
| **P3** | 加入/移出 ⇒ 只改 `member` | 夹具先做 7 次提交把 `head` 钉成 7，再断言 `at_seq==7` 且前后 `head` 都是 7；错误实现写 `6` 或 `8` 就被抓 |
| **P4** | 主库无 ⇒ 转申请 | 实现"先加成员再申请"⇒ `member` 多了一行 ⇒ 红。⚠️ 断言是"**没有新的** `op='add'` 行"——不能写"该 key 不在 `member`"（那与"已存在成员行保留"冲突） |
| **P5** | **仅抓取路径**：实体首次出现于批准那一次的 `seq` | 实现把 `seq` 记成申请那一次的 ⇒ `AS OF (seq−1)` 查得到它 ⇒ 红 |
| **P6** | **仅抓取路径**：`request.ws_id` 那个区自动出现该 key，`at_seq >= request.seq` | 实现写成 `at_seq == 申请时 head` ⇒ 小于 `request.seq` ⇒ 红。⚠️ 用 `>=` 不用 `==`：无锁世界里审批期间可能插进别人的提交 |
| **P7** | 写入守卫：`mm-ws-add` 撞上主库没有的 key ⇒ `member` 行数不变；且已存在成员行在实体被删后**保留** | 前者写成"先加成员再申请"⇒ 行数变；后者写成"删实体时清 `member`"⇒ 行数变。**K1–K6 的范围限于语料表**，`app.db` 不在 `references_to()` 可达集内 |
| **P8** | 申请幂等 | 实现每次新建一行 ⇒ `request` 两行 ⇒ 红；实现不打印 `state` ⇒ 红（用户不知道已在队列） |
| **P9** | 批准时主库已有 ⇒ 不抓取 | 注入"一调就抛"的 `_fetch_raw` ⇒ 若被调用即红 |
| **P10** | 配额只拒次数：`config` 注入 `{cmd:1}`，同一 user 申请**第二个不同的 key** ⇒ 拒绝且消息模板为 `配额不足：剩余 0 次` | 实现把额度记在 `observed_by` 上 ⇒ 换一个自报值就绕过 ⇒ 红；admin 批准时误扣 user ⇒ 红 |
| **P11** | 别人的 `private` 区：`IN workspace "<ws_id>"` ⇒ 拒绝；`--list` 不出现它；`shared` ⇒ 可读 | 实现返回空集 ⇒ 红（拒绝与空结果必须分得开）；`--list` 漏过滤 ⇒ 红 |
| **P12** | "改"不动 `member` **且** owner 在区内**读到新版** | 只断言"`member` 不变"会被"什么都不做"过掉 ⇒ **必须有正断言**：update 后 `IN workspace` 查到新内容、旧内容查不到 |

**三条实施前提（plan 必须先建）**：

1. **退出码 3 的载体**：今天 `main()` 只有 0/1，**argparse 的用法错误原样返回 2**（而 2 = `BUSY`，语义是"可重试"⇒ 上层会重试一个语法错误）。plan 必须建 `UsageError` + **把 argparse 的 2 重映射成 3**。
2. **`commit.json` 要有 `head` / `next_seq` / `committed_rows` / `source_commit_seq`**：今天**没有**（实测 `build/mm_real_v3/mm/commit.json` 只有 5 个键）。P1/P4 与 spec-1 §6.3 判据 5 都读 `head` ⇒ 造出来之前，`payload["head"]` 会红、`payload.get("head")` 会**恒绿**。
3. **`without_embedding` 期望集**：`test_cli.py` 里是**手写**的集合，**必须手写**（从同一张参数表生成期望 = 恒真断言）。写法是"手写期望 + 同时打印注册表算出的集合，便于 diff"。

---

## 9 配额

| 账 | 何时记 | 记到哪一天 | 会不会拒绝 |
|---|---|---|---|
| `used_cmds` | 转申请那一刻 +1 | **申请日** | **会**（500 次/日、10,000 次/月） |
| `used_bytes` | 抓取完成后回填 | **申请日** | **不会** |

⚠️ **字节账不拒绝**：唯一拒绝点在转申请那一刻，而那时字节数还不知道；回填之后没有任何路径再查 ⇒ "1 GiB 就拒绝"是永远红不了的条款。

**`subject = principal.id`**（不是自报串）。**阈值/规模上限都从 `config` 表读，不吃环境变量**；**session TTL 走环境变量**（唯一例外，用例必须能造过期）。回填只入账、不追溯拒绝。**扣配额 + 写申请 + 写成员行都在同一个 `app.db` 连接 + `BEGIN IMMEDIATE` 里。**

---

## 10 明确不做

| 不做 | 为什么 |
|---|---|
| 保存的筛选条件 / 订阅 | `AS OF` 不回放筛选条件（§1.2-2） |
| 用户触发"再观测" | 裁定"甲"：user 只能等 admin 定时跑。代价：视图可能长期过期且**没有信号** ⇒ 读接口必须附 `seq` 与入库时间（spec-1 §7） |
| 口令重置 / 多**进程**并发登录 / 角色自定义 / 口令强度 / 传输加密 | 课程 demo，安全性暂缓。但"每 principal 一个 session 文件"**要做** |
| 给别人的 `shared` 区写权限 | 取景只属于 `owner` |
| 行级保密 | 主工作区对 user 全见（§1.2-1） |
| 成员按 `AS OF` 回放历史 | `member` 是状态表，不是事件流（§3.1） |
| `mm` 父命令 / `mm web` | charter R10 的那句"`mm web` 留 S2"作废（父命令形态违 R7） |
| doc 库命令进授权模型 | §1.1 |
| `purge` 的实现 | 仍只写条款。⚠️ 它换 `seq` 命名空间 ⇒ **必须清空 `member`、`commits.log`、`versions.log`，未决 `request` 置 `rejected`**；**重建 / `migrate` / 还原之后同处置**（`store_id` 按路径算，同路径换库不觉察） |

---

## 11 判据五原则（本篇专属）

1. **拒绝必须与"空结果"分得开**（P11）；
2. **每个"拒绝"都要证明"什么都没写"**，且**不许用恒真读数**（`orphan_tail_bytes()` 正常恒 0）；
3. **每条判据都要能证明"这次真的走了这条路"**（P9 的"一调就抛"、P1 的文案区分）；
4. **时间坐标只有 `seq`**；session TTL 是唯一例外且必须可注入；
5. **不许把约定写成机制**：口令 `sha256`、权限在命令层、`_fetch_raw` 唯一性是约定——报告照实写。
