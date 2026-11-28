"""`app.db`：角色 / 工作区 / 申请 / 配额 / 审计 —— **本计划负责的八张表（+ `request_open`
索引 + 审计触发器）的唯一出处**，以及这个旁路库的读写入口。

它是**旁路库**：装「谁、对哪个库/哪个工作区做过什么」，**不是语料事实** ⇒ 不进提交点
（这些行每变一次就让语料的 `seq` 前进是荒谬的），也不跟着 store 目录走（跟着走，账号会
落进可清理的 `build/`，而同一路径换库会共用一份账号：`store_id` 按**路径**算）。

**八张表的 DDL 只有一处**：按「用到它的 Task」分散就是同一契约多份实现——表形状只有一处
权威，改一处漏一处不会有任何东西报错。后续 Task **只许用、不许再写 DDL**
（`tests/test_appdb.py` 按表名扫 `src/` 钉住它；`relational/store.py` 建的是另一个库
`data/relational.db`，不在本条范围内）。

## 外键类型必须一致（这不是风格问题）

`principal.id` 是 **INTEGER** ⇒ 引用它的列都必须是 **INTEGER**（`workspace.owner` /
`request.requested_by` / `current_workspace.principal` / `audit.principal_id`）。写成
`TEXT` 之后 SQLite 按**父键亲和性**比较子键：存 id 会被静默转成文本，而一旦有代码写名字
（如 `alice`），`PRAGMA foreign_keys=ON` 下**每条工作区写入都 FK 失败**。
反过来 **`member.src_id` 是 TEXT**（语料的 `src_id`，`answer:777` 这种，**不是**
`principal.id`）：写错时 SQLite 会**静默**把 `777` 存成整数，于是按字符串查永远查不到。

## `app.db` 在哪、`config` 的缺省值

缺省 `<仓库根>/data/app.db`，仓库根从 `__file__` 上溯到**含 `pyproject.toml`** 的目录
（可注入，`root=`）；**不许从 cwd 猜**——换个目录敲同一条命令就换了一个库。`--app-db`
覆盖它（`resolve_app_db`）。

阈值**只从 `config` 表读**（唯一例外是 session TTL），键名只有 `CONFIG_*` 一份定义：
`quota.cmd.per_day`=500、`quota.cmd.per_month`=10000、`quota.bytes.per_day`=1 GiB
（**只记账、不拒绝**——拒绝点在转申请那一刻，那时字节数还不知道）、`workspace.max_keys`=1000、
`workspace.max_per_principal`=20。缺省值**只播一次**（`INSERT OR IGNORE`）：第二次开库
不能把运维调过的值覆盖回去。

## 口令

`pwd_hash = sha256(salt ‖ pwd)`，`salt` **随机**，**没有默认口令**：没给口令就拒绝，且
**不建库文件**。这是课程 demo 的哈希，**不是**口令方案（无 KDF、无强度校验、无传输加密）。

## 删账号：历史账与审计都留着

**「这个人干过什么」不能因为他被删就消失**：`audit` 行**保留**（`who` 快照成名字、
`principal_id` 置 NULL、「主体已删」置位）、`quota` 历史账**保留**（`quota.subject`
**不挂外键**：挂了要么删不掉账号、要么把历史账抹成 NULL）；被删的只是**状态**。

## 三条流程各写 `request` 的一半（D-46）

| 流程 | 写 `request` | 扣 `used_cmds` | 写 `member` |
|---|---|---|---|
| **A｜取景加入·主库有** | 否 | 否 | `member(op=add)` |
| **B｜取景加入·主库无** | `pending` | +1（申请日） | 否 |
| **C｜审批·抓取** | `approved` → `done` | 否（申请时已扣） | `at_seq` = 提交后的 head |

照着「三件套一次做完」实现会造出三件反例：A 平白多一条申请、B 先加成员再申请、C 重复扣
配额。配额账里 **`used_cmds` 会拒绝，`used_bytes` 永不拒绝**：唯一拒绝点在 `create_request`
的 `require_command_quota`，排在**查重之后**（幂等命中不扣不拒）。

## session 与「我是谁」（D-49）

`<app-db 目录>/.sentidb/<principal_id>.session`，**每 principal 一个文件**——单文件会让
后登录者**静默顶替**前一个人，那是**越权**。文件里**只有三个键**，**不放口令**。
解析规则：**恰好一个有效** ⇒ 当前身份；**一个都没有** / **全过期** ⇒ 3（后者文案含
`session expired`）；**两个及以上有效** ⇒ 3 并列出名字、指向 `mm-logout --principal`。
**绝不猜「最近登录的那个」**。`store_id = sha256(store 绝对路径)[:12]`，**一个 `app.db`
只服务一个 store**：已有 session 绑了别的 `store_id` ⇒ 3 且**一个字节都不写**。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sentidb.storage.segment_kind import Busy, UsageError

# ---- 路径 ----

#: 缺省 `app.db` **相对仓库根**的位置（不是相对 cwd，也不是相对 store）。
APP_DB_RELATIVE_PATH = Path("data") / "app.db"
#: 判定"仓库根"的锚文件。
_REPO_ANCHOR = "pyproject.toml"

# ---- 表名（判据与文档共用的**唯一**清单）----

APP_TABLES = (
    "principal",
    "workspace",
    "member",
    "request",
    "current_workspace",
    "config",
    "quota",
    "audit",
    # M6 / T-22：批次与逐条结果（两张表，**不是**把结果塞进 batch.params）
    "batch",
    "batch_item",
)

# ---- config 的键（阈值只从这张表读；键名只此一份）----

CONFIG_QUOTA_CMD_PER_DAY = "quota.cmd.per_day"
CONFIG_QUOTA_CMD_PER_MONTH = "quota.cmd.per_month"
CONFIG_QUOTA_BYTES_PER_DAY = "quota.bytes.per_day"
CONFIG_WORKSPACE_MAX_KEYS = "workspace.max_keys"
CONFIG_WORKSPACE_MAX_PER_PRINCIPAL = "workspace.max_per_principal"

GIB = 1024 ** 3

#: SQLite INTEGER 的上界（`config` 里的阈值必须落在 0..这个数，见 `config_int`）。
_SQLITE_INT_MAX = 2 ** 63 - 1

CONFIG_DEFAULTS: dict[str, str] = {
    CONFIG_QUOTA_CMD_PER_DAY: "500",
    CONFIG_QUOTA_CMD_PER_MONTH: "10000",
    CONFIG_QUOTA_BYTES_PER_DAY: str(GIB),
    CONFIG_WORKSPACE_MAX_KEYS: "1000",
    CONFIG_WORKSPACE_MAX_PER_PRINCIPAL: "20",
}

# `quota` 的两本账（`book` 列把命令次数与 raw 字节分开；少了它两张账会串）。
QUOTA_BOOK_CMD = "cmd"
QUOTA_BOOK_BYTES = "bytes"
QUOTA_BOOKS = (QUOTA_BOOK_CMD, QUOTA_BOOK_BYTES)

#: 配额拒绝的**消息模板**（spec §8 的 P10 逐字断言它）。为什么要有一个常量：判据断的是
#: 用户看到的那句话，而"剩余 0 次"是拒绝时唯一可能的读数——两个阈值里先撞上的那个把
#: 剩余量压到 0。文案只在这里出现一次，改口径时判据跟着一起红。
QUOTA_EXHAUSTED_MESSAGE = "配额不足：剩余 0 次"

# ---- workspace（工作区）----
#
# **寻址只认 `ws_id`**：`name` 允许跨 owner 重名，只用于显示。`--select` / `--rename` /
# `--delete` / `--share` / `--unshare` 与查询上的 `--workspace` **一律按 `ws_id` 查表**，
# 不按名字——按名字寻址会让"两个 owner 各有一个叫『我的区』"变成两种解析结果。
#
# 两个规模阈值**只从 `config` 表读**（键名见上文的 `CONFIG_WORKSPACE_*`）：
# 吃环境变量会让"第 21 个区"这种判据随跑的人不同而不同。

WS_ID_PREFIX = "ws_"
#: `ws_id` 里十六进制的**字符数**（8 ⇒ 32 位随机；每人 20 区绰绰有余）。
WS_ID_HEX_CHARS = 8
WORKSPACE_NAME_MAX = 64
WORKSPACE_PRIVATE = "private"
WORKSPACE_SHARED = "shared"
WORKSPACE_VISIBILITIES = (WORKSPACE_PRIVATE, WORKSPACE_SHARED)
#: 工作区被删时，指向它的未决申请被置 `rejected` 用的那句 note。**与删账号同一句**：
#: "区没有了"只有一个说法；两处各写一份就会有一天只改对一处。
WORKSPACE_DELETED_NOTE = "系统置为 rejected（工作区已删除）"
#: `--select main` / `--workspace main` 的哨兵：**不是名字**，是"主工作区"的写法。
#: 主工作区**不入表**，它的表示就是 `ws_id IS NULL`。
WORKSPACE_MAIN_SENTINEL = "main"

# ---- member（工作区成员：按 head 的**状态表**，不是事件流）----
#
# `UNIQUE (ws_id, kind, src_id, at_seq)` **不含 `op`**（DDL 里定死）：同一个 `at_seq`
# 上，一个 `(ws, key)` 只有**一行**——add→remove→add 是**就地改 `op`**，不追加。
# 这正是"按 `(at_seq, m_id)` 取最后一条 op"能算对的前提：含 `op` 的话同一 head 内的
# "移出→移回"会撞唯一键，只能 `INSERT OR IGNORE`，于是命令报成功、成员却不在集合里。
#
# `m_id` 只给出同一个 `at_seq` 内多个 key 的**稳定输出序**，不参与判定"最后一条 op"。
MEMBER_ADD = "add"
MEMBER_REMOVE = "remove"
MEMBER_OPS = (MEMBER_ADD, MEMBER_REMOVE)

# ---- request（申请：流程 B 写、流程 C 结）----
#
# 状态机：`pending` → `approved` → `done`；`failed` / `rejected` / `cancelled` 是终结态。
# **`pending` / `approved` 是"未结"**（占着 `request_open` 的部分唯一键），其余三档放行
# ——"放行"是部分索引的字面语义，不是这里另加的规则。
#
# `seq` 只有**抓取路径**有值：它是"抓取入库那一次提交的 seq"。"主库已有 ⇒ 直接加入"
# 那一条不提交语料，`seq` 保持 `NULL`（spec §7 的流程 C 第 2 步）。
REQUEST_PENDING = "pending"
REQUEST_APPROVED = "approved"
REQUEST_DONE = "done"
REQUEST_FAILED = "failed"
REQUEST_REJECTED = "rejected"
REQUEST_CANCELLED = "cancelled"
REQUEST_STATES = (REQUEST_PENDING, REQUEST_APPROVED, REQUEST_DONE,
                  REQUEST_FAILED, REQUEST_REJECTED, REQUEST_CANCELLED)
#: 占 `request_open` 索引的两档（**与 DDL 的 `WHERE state IN (...)` 同一集合**）。
REQUEST_OPEN_STATES = (REQUEST_PENDING, REQUEST_APPROVED)
#: `request` 的 SELECT 列清单——三处读口（`request_row` / `open_request` /
#: `list_requests`）**只从这里取**，不各抄一份（抄三份的后果是"加一列只改对两处"）。
REQUEST_COLUMNS = ("id, requested_by, ws_id, kind, src_id, task_key, state, "
                   "requested_at, decided_by, decided_at, seq, note, store_id, title")

# ---- session（每 principal 一个文件）----
#
# 路径规则同样只有这一份定义：`mm-login` / `mm-logout` 写删它，`_purge_principal` 删它。
# **一个 principal 一个文件**：单文件会让后登录者静默顶替前一个人，那是越权。

SENTIDB_PASSWORD_ENV = "SENTIDB_PASSWORD"
SESSION_DIR_NAME = ".sentidb"
SESSION_SUFFIX = ".session"

#: session 里**只有**这三个键（顺序只影响可读性，判据按集合比）。**不放口令**。
SESSION_KEYS = ("principal_id", "store_id", "expires_at")

#: session TTL 的**唯一例外**：这一个值吃环境变量（阈值一律只从 `config` 读，见上文）。
SESSION_TTL_ENV = "SENTIDB_SESSION_TTL"
#: 缺省 TTL = **32 天**（spec §2）。
SESSION_TTL_SECONDS = 32 * 86400

_SHANGHAI = ZoneInfo("Asia/Shanghai")

#: **只给判据用**的注入点，默认 `None`（生产路径零成本）：`bootstrap_admin` 在「读到空表」
#: 与「插入」之间调它一次，把并发窗口撑开（否则两条真线程常被 SQLite 写锁串行掉）。
_before_bootstrap_insert: Callable[[], None] | None = None

#: 同上：`set_member` 在「判完上限」与「写成员行」之间调它一次（**同一个写事务里**）。
_before_member_write: Callable[[], None] | None = None

#: 同上：`create_request` 在**外层查重之后、取写锁之前**调它一次。内层复查（拿到写锁之后）
#: 才是真正拦住重复插入的那一道——只在顺序调用下测，它永远不可达。
_before_request_insert: Callable[[], None] | None = None

#: 同上：`create_request` 在**扣完命令配额之后、写申请行之前**调它一次（同一个
#: `BEGIN IMMEDIATE` 里）。用例把它设成「抛异常」：B 段两笔要么一起落、要么都不落。
_after_charge: Callable[[], None] | None = None

#: 同上：审批流程在 `approved + seq + 字节账` 写完、**提交之前**调它一次（同一个写事务）。
#: 它抛 ⇒ 三样都不落，申请停在抓取之前那一笔 `approved`（可续跑中间态）。
_after_ingest_progress: Callable[[], None] | None = None

#: **所有**只给判据用的注入点（模块名 → 属性名）。生产路径上每个都必须是 `None`：
#: `tests/test_request.py` 一条判据遍历它断言 `None`，另一条用 `ast` 扫 `src/sentidb` 下
#: 所有模块级 `_before_*` / `_after_*` 变量与它逐一比对——**漏登记或登记错名字都会红**。
#: ⚠️ 钩子的命名前缀是**判据的一部分**：叫 `_after_*` / `_before_*` 才会被扫到。
TEST_HOOKS: dict[str, tuple[str, ...]] = {
    "sentidb.appdb": ("_before_bootstrap_insert", "_before_member_write",
                      "_before_request_insert", "_after_charge",
                      "_after_ingest_progress"),
    "sentidb.corpus": ("_after_request_ingest",),
}

# ---- 这八张表的唯一 DDL（+ `request_open` 索引 + 审计触发器）----
#
# ⚠️ **与 spec 字面有意多一处 `IF NOT EXISTS`**：`ensure_schema()` 每次开库都会跑一遍
# （幂等建表），去掉它第二次开库就炸。**除这个创建模式外，列与约束逐字照出处**
# ——别把这份 DDL 当成"与 spec 逐字相同"。
# 出处：补充篇 §5（六张表 + `request_open`）、spec-3 §7.1（`quota`，`NOT NULL` 与
# `DEFAULT 0` 的收紧见 D-45）、§7.2（`audit`，`principal_id` 与"主体已删"见 D-45）。
SCHEMA = """
CREATE TABLE IF NOT EXISTS principal(
  -- AUTOINCREMENT 是对 spec §5 字面（`id INTEGER PRIMARY KEY`）的**有意收紧**
  -- （DECISIONS D-48）：id 一旦复用，`quota.subject` 的历史账会**串到新账号**、
  -- 悬空引用会**指向另一个人**。删账号保历史的整套设计都以"id 不复用"为前提。
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin','user')),
  pwd_hash TEXT NOT NULL,
  salt TEXT NOT NULL,
  created_at TEXT NOT NULL,
  -- N-10：**状态**，不是角色。`active` 正常；`disabled` 停用（登录与命令都拒）；
  -- `readonly` 只读（能跑只读命令，任何写命令拒）。
  -- ⚠️ "只读"刻意**不做成 role 的第三个值**：`role` 的 CHECK 是**表级**约束，SQLite 改它
  -- 要重建整张 `principal`（而 `workspace.owner` 外键指着它）；而"停用/只读"本来就
  -- 是**状态**不是身份——`admin` 停用之后仍然是 admin，只是不能登录。
  status TEXT NOT NULL DEFAULT 'active'
    CHECK (status IN ('active','disabled','readonly'))
);

CREATE TABLE IF NOT EXISTS workspace(
  ws_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  visibility TEXT NOT NULL DEFAULT 'private'
    CHECK (visibility IN ('private','shared')),
  created_at TEXT NOT NULL,
  owner INTEGER NOT NULL REFERENCES principal(id),
  store_id TEXT NOT NULL,
  -- D-02：这个区**钉在**哪个提交上（**区级**锚，全区同岁）。读区里任何一条都按它取景，
  -- 不取当前版；`--update` 把它推到当前 head。`0` = 建区时库里还没有任何提交。
  -- 老库（这一列还不存在的库）由 `migrate_workspace_columns` 补成**当时的 head**。
  corpus_seq INTEGER NOT NULL DEFAULT 0,
  -- N-04：「上次进入」——`--select` 切到这个区的那一刻（UTC 文本，与 `created_at` 同口径；
  -- 展示层的时区/格式归显示层）。可为 NULL：从来没进过。
  last_entered_at TEXT,
  UNIQUE (owner, name)
);

CREATE TABLE IF NOT EXISTS member(
  ws_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  src_id TEXT NOT NULL,
  op TEXT NOT NULL CHECK (op IN ('add','remove')),
  at_seq INTEGER NOT NULL,
  m_id INTEGER PRIMARY KEY AUTOINCREMENT,
  UNIQUE (ws_id, kind, src_id, at_seq)
);

CREATE TABLE IF NOT EXISTS request(
  id INTEGER PRIMARY KEY,
  requested_by INTEGER NOT NULL REFERENCES principal(id),
  ws_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  src_id TEXT NOT NULL,
  task_key TEXT NOT NULL,
  state TEXT NOT NULL
    CHECK (state IN ('pending','approved','done','failed','rejected','cancelled')),
  requested_at TEXT NOT NULL,
  -- decided_by 是**已知悬空引用**（spec §5 原样：无外键、无快照列，见 DECISIONS D-48）：
  -- 审批人账号被删之后这一列会指向一个不存在的 principal.id。要"谁批的"看 audit
  -- 的 who 快照，不要指望从这里解析出名字。
  decided_by INTEGER,
  decided_at TEXT,
  seq INTEGER,
  note TEXT,
  store_id TEXT NOT NULL,
  -- N-08：申请人**自己写的**标题（可选）。语义是**申请人的说法**，不是权威标题：
  -- 申请的对象往往**不在库里**（那正是申请的原因），所以库这边根本没有权威标题可抄。
  -- 入库之后以库里的为准；审批时它只作参考。`NULL` = 申请人没提供，
  -- 展示层必须说"没提供"，**不许**拿 `src_id` 冒充。
  title TEXT
);

CREATE TABLE IF NOT EXISTS current_workspace(
  principal INTEGER PRIMARY KEY REFERENCES principal(id),
  ws_id TEXT NULL
);

CREATE TABLE IF NOT EXISTS batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  store_id TEXT NOT NULL,
  kind TEXT NOT NULL
    CHECK (kind IN ('crawl','approve','corpus','delete','import')),
  initiator INTEGER REFERENCES principal(id) ON DELETE SET NULL,
  -- 发起人**快照名**：发起人账号被删之后，"谁发起的"仍然答得出（与 audit.who 同一条）。
  initiator_name TEXT NOT NULL,
  state TEXT NOT NULL
    CHECK (state IN ('running','done','partial','failed','interrupted')),
  total INTEGER NOT NULL DEFAULT 0,
  done INTEGER NOT NULL DEFAULT 0,
  succeeded INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  parent_batch INTEGER REFERENCES batch(id),
  only_failed INTEGER NOT NULL DEFAULT 0 CHECK (only_failed IN (0, 1)),
  -- 这次跑的参数（JSON）。**不许**把逐条结果塞进来：网页轮询会把"更新一条"变成
  -- "重写整份 JSON"，而逐条结果在 batch_item 里。
  params TEXT,
  note TEXT,
  -- 协作式停止：这一列置 1 之后，worker 每处理一条查一次 ⇒ 自己收尾（并把进度落盘）。
  stop_requested INTEGER NOT NULL DEFAULT 0 CHECK (stop_requested IN (0, 1)),
  -- 中断原因：`user`（用户叫停）/`killed`（硬杀）/`crash`（心跳停了）。**三者不是同一件事**。
  interrupted_reason TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  updated_at TEXT NOT NULL,
  ended_at TEXT
);
CREATE INDEX IF NOT EXISTS batch_store_state ON batch(store_id, state);

CREATE TABLE IF NOT EXISTS batch_item(
  batch INTEGER NOT NULL REFERENCES batch(id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL,
  kind TEXT NOT NULL,
  src_id TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('pending','ok','failed','skipped','cancelled')),
  -- 失败原因**必须落盘**（T-21 的教训：只进 stderr 的原因等于丢了）。
  reason TEXT,
  seq INTEGER,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (batch, ordinal)
);
CREATE INDEX IF NOT EXISTS batch_item_state ON batch_item(batch, state);

CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- quota.subject = principal.id。**刻意不挂** REFERENCES principal(id)：历史账要活过账号
-- （删账号只删状态，不删"他用了多少"），而外键要么拦住删账号（NO ACTION），要么把
-- subject 抹成 NULL（SET NULL）——两者都会毁掉这本账。
CREATE TABLE IF NOT EXISTS quota(
  subject INTEGER NOT NULL,
  book TEXT NOT NULL,
  day TEXT NOT NULL,
  used_cmds INT NOT NULL DEFAULT 0,
  used_bytes INT NOT NULL DEFAULT 0,
  PRIMARY KEY (subject, book, day)
);

-- audit：spec-3 §7.2 的 9 列，外加 principal_id（可信的那一半——who 只是快照）与
-- "主体已删"标记（删账号后 who 仍是名字、principal_id 置 NULL、这一位置位）。
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  who TEXT,
  cmd TEXT NOT NULL,
  target_kind TEXT,
  target_src_id TEXT,
  seq INTEGER,
  affected_rows INTEGER,
  note TEXT,
  principal_id INTEGER REFERENCES principal(id) ON DELETE SET NULL,
  principal_deleted INTEGER NOT NULL DEFAULT 0
    CHECK (principal_deleted IN (0, 1)),
  -- T-21 / T-27：这次动作的**结果**。`ok` = 做成了；`failed` = 试过但没做成（原因在
  -- `note`）；`rejected` = 动作本身就是"驳回/撤回"（业务结果是否定）。
  -- 默认 'ok' ⇒ 老行与不传这个词的调用点仍是"做成了"，与加这一列之前语义相同。
  -- ⚠️ **它与 `seq` 是两条独立的读数**：`seq` 说"有没有造出语料"，`outcome` 说"这个动作
  -- 成没成"——一条 `failed` + `seq IS NULL` 的行是"抓取就失败了、一粒语料都没有"，
  -- 不是"提交级审计"（R15 的那条区分靠这两列一起看）。
  outcome TEXT NOT NULL DEFAULT 'ok'
    CHECK (outcome IN ('ok', 'failed', 'rejected'))
);

-- 同一 (store_id, requested_by, kind, src_id) 同时只能有一条**未结**申请：
-- pending / approved 是"未结"，done / failed / rejected / cancelled 都放行。
CREATE UNIQUE INDEX IF NOT EXISTS request_open ON request (store_id, requested_by, kind, src_id)
  WHERE state IN ('pending','approved');

-- "主体已删"是**机制**，不是调用方的约定：任何一条 `DELETE FROM principal`（包括绕过
-- `_purge_principal` 的直接删除）都会在删除**之前**把该账号的审计行落成
-- "who = 快照名 / principal_id = NULL / principal_deleted = 1"。
-- ⚠️ **已知边界**：`INSERT OR REPLACE` 撞 `principal.name` 的唯一键时，SQLite 在默认
-- `recursive_triggers=0` 下**不触发** `BEFORE DELETE` ⇒ 这条路径上外键会把
-- audit.principal_id 置 NULL，而 principal_deleted 仍是 0（见 D-45 与那条"已知行为"用例）。
-- 必须用 BEFORE DELETE：AFTER DELETE 时外键的 ON DELETE SET NULL 已经先把
-- principal_id 抹成 NULL，触发器就再也认不出这些行是"谁的"了。
-- 自己把 principal_id 置 NULL 也让这条行为不依赖 `PRAGMA foreign_keys` 是否打开。
CREATE TRIGGER IF NOT EXISTS audit_principal_deleted
BEFORE DELETE ON principal
BEGIN
  UPDATE audit SET who = COALESCE(who, OLD.name),
                   principal_id = NULL,
                   principal_deleted = 1
   WHERE principal_id = OLD.id;
END;
"""


# ------------------------------------------------------------------ 路径


def repo_root(anchor: str | os.PathLike | None = None) -> Path:
    """从**本文件**（或注入的 `anchor`）上溯到含 `pyproject.toml` 的目录。

    `app.db` 的缺省路径相对它，**不许**相对 cwd（换目录敲命令就换库）。
    注入点在这里而不是在 `Path.cwd()`：测试要一个临时仓库根时不必改全局状态。
    """
    start = (Path(__file__) if anchor is None else Path(anchor)).resolve()
    for candidate in (start, *start.parents):
        if (candidate / _REPO_ANCHOR).is_file():
            return candidate
    raise RuntimeError(
        f"找不到仓库根：从 {start} 一路向上都没有 {_REPO_ANCHOR}"
        "（`app.db` 的缺省路径相对仓库根，不是相对当前目录）")


def default_app_db(*, root: str | os.PathLike | None = None) -> Path:
    """缺省 `app.db`：`<仓库根>/data/app.db`（`root` 可注入，判据用它换临时目录）。"""
    base = repo_root() if root is None else Path(root)
    return Path(base) / APP_DB_RELATIVE_PATH


def resolve_app_db(explicit: str | os.PathLike | None, *,
                   root: str | os.PathLike | None = None) -> Path:
    """`--app-db` 给了就用它，否则缺省路径。

    **显式给了就赢**（哪怕与 `root` 无关）：它的全部用处就是「这一次用这个库」。⚠️「锚在
    仓库根」只对缺省值成立——显式给的相对路径按**当前目录**解析（原样交给 sqlite，与所有
    命令行工具一致）：说「别把 cwd 当成缺省库的位置」，不等于「用户手写的相对路径也要改锚」。
    空串不算「给了」：它会被当成当前目录，在 sqlite 里是一个目录，报出来的错离真实原因很远。
    """
    if explicit is None:
        return default_app_db(root=root)
    text = str(explicit)
    if not text:
        raise UsageError("--app-db 不能是空串：要么给一个路径，要么别给这个参数")
    return Path(explicit).expanduser()


# ------------------------------------------------------------------ 连接


def connect(path: str | os.PathLike, *, create_parents: bool = False) -> sqlite3.Connection:
    """打开 `app.db`，并在**这个连接上**开 `PRAGMA foreign_keys=ON`。

    外键检查在 SQLite 里是**每连接**的开关（默认关）：少了这一句，前面那些 `REFERENCES`
    就只是注释（写进一个不存在的 `principal.id` 也能成功）。
    **所有 `sqlite3.Error` 在这里归一成 `ValueError`**（与 `ensure_schema` 同一个出口）：
    `--app-db` 指到一个**目录**时 `sqlite3.connect` 抛 `OperationalError`，它不在 `main()`
    的兜底元组里 ⇒ 原样穿出去就是一段 Traceback，而「绝不吐 traceback」是这个 CLI 的契约。
    """
    target = Path(path)
    if create_parents:
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = None
    try:
        conn = sqlite3.connect(str(target))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        # M6 / T-24：爬虫进程与 Web 进程会同时写 app.db。SQLite 的缺省 `busy_timeout`
        # 是 **0**（一撞锁立刻 "database is locked"），在这之前任何并发写都直接失败。
        # 5 秒 = 爬虫两次提交之间的窗口（每 20 条 / 每 2 秒提交一次）。
        # ⚠️ **不开 WAL**：单锁数据库不会互相等死（没有嵌套加锁），最坏只是等对方那一笔
        # 事务（毫秒级）；而 `-wal`/`-shm` 会让"手工拷 app.db"漏文件丢数据。
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn
    except sqlite3.Error as exc:
        if conn is not None:
            conn.close()
        raise ValueError(f"app.db 打不开：{target} —— {exc}") from None


def ensure_schema(conn: sqlite3.Connection) -> None:
    """建表（幂等）+ 播种 `config` 的缺省值（只在缺失时写）。

    ⚠️ **它会提交**（`executescript` 隐含一次提交，`seed_config` 自己再提交一次）：调用方
    若已经开着事务，这里会把那些未提交的改动一并提交。它是**刚打开库时**的引导动作，不是
    「事务中可用的工具函数」。
    """
    try:
        conn.executescript(SCHEMA)
        migrate_audit_columns(conn)       # 老库补 `outcome`（幂等：列在就不写）
        migrate_principal_columns(conn)   # 老库补 `status`（N-10，同样幂等）
        migrate_request_columns(conn)     # 老库补 `title`（N-08）
        seed_config(conn)
    except sqlite3.OperationalError as exc:
        message = str(exc)
        if "locked" in message or "busy" in message:
            # 别的写者握着锁超过 `busy_timeout` ⇒ 这是**可重试**（退出码 2），
            # 不是"参数/数据错了"（1）。`--init` 是唯一免登录的写入口、不在 T-d 的
            # 库打开入口里，所以这条归一必须现在就做。
            raise Busy(f"app.db 忙：另一个进程正握着写锁，等会儿重试（{message}）") from None
        raise ValueError(f"app.db 打不开或不是 SQLite 数据库：{message}") from None
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"app.db 打不开或不是 SQLite 数据库：{exc}") from None


# ------------------------------------------------------------------ config


def seed_config(conn: sqlite3.Connection) -> None:
    """播种**五个**阈值缺省值。`INSERT OR IGNORE`——已经在那里的值**不许**被覆盖。

    覆盖的后果不是"多写一行"，而是"运维把日额度调成 3 之后，下一次任何 `mm-*`
    开库都把它改回 500"，而用户看到的是"配额明明超了却还能继续"。
    """
    conn.executemany("INSERT OR IGNORE INTO config(key, value) VALUES (?, ?)",
                     list(CONFIG_DEFAULTS.items()))
    conn.commit()


def migrate_audit_columns(conn: sqlite3.Connection) -> list[str]:
    """老库补 `audit.outcome`（T-21），返回**这次新加的**列名。**不提交**。

    **幂等靠「列在不在」**（与 `migrate_workspace_columns` 同一条纪律）：`PRAGMA table_info`
    逐列判，第二次调用一句 SQL 都不写；不设版本号 / `config` 标记——那会让「迁没迁过」与
    「列在不在」变成两份可以互相矛盾的状态。`ALTER TABLE` 那一支**不带 CHECK**，值域由写侧
    `record_audit` 守（**只有一个写入口**）；老行一律 `ok`（那时失败路径压根不写审计）。
    """
    columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(audit)")}
    if not columns or "outcome" in columns:
        return []
    conn.execute("ALTER TABLE audit ADD COLUMN outcome TEXT NOT NULL DEFAULT 'ok'")
    return ["outcome"]


#: `batch.kind` 的五个取值（**不是**状态；状态见 `BATCH_STATES`）。
BATCH_KINDS: tuple[str, ...] = ("crawl", "approve", "corpus", "delete", "import")

#: `batch.state`：**五个**。`partial` 是独立状态（"8000 条里 7990 条成功"与"全失败"在管理页
#: 上要做的事完全不同）；`interrupted` 也不是失败（那是我们叫停的，或进程没了）。
BATCH_RUNNING, BATCH_DONE, BATCH_PARTIAL = "running", "done", "partial"
BATCH_FAILED, BATCH_INTERRUPTED = "failed", "interrupted"
BATCH_STATES: tuple[str, ...] = (BATCH_RUNNING, BATCH_DONE, BATCH_PARTIAL,
                                 BATCH_FAILED, BATCH_INTERRUPTED)

#: `batch_item.state`：`skipped`（旧批里成功、重试时跳过）/`cancelled`（叫停时还没轮到）。
BATCH_ITEM_PENDING, BATCH_ITEM_OK, BATCH_ITEM_FAILED = "pending", "ok", "failed"
BATCH_ITEM_SKIPPED, BATCH_ITEM_CANCELLED = "skipped", "cancelled"
BATCH_ITEM_STATES: tuple[str, ...] = (BATCH_ITEM_PENDING, BATCH_ITEM_OK,
                                      BATCH_ITEM_FAILED, BATCH_ITEM_SKIPPED,
                                      BATCH_ITEM_CANCELLED)

#: 心跳窗口：`updated_at` 超过这么久没动 + 进程不在 ⇒ 判 `interrupted`（原因 `crash`）。
BATCH_HEARTBEAT_SECONDS = 60


def create_batch(conn: sqlite3.Connection, *, store_id: str, kind: str,
                 initiator: int, initiator_name: str,
                 items: list[tuple[str, str]], params: str | None = None,
                 parent_batch: int | None = None, only_failed: bool = False) -> int:
    """建一个批次 + 逐条 `pending` 行，返回批次号。**不提交**（事务边界属于调用方）。

    `items` 是 `(kind, src_id)` 列表；顺序就是 `ordinal`（0 起）——重试批按旧批的
    `ordinal` 顺序灌，所以"第几条是什么"在两个批次里对得上。
    """
    if kind not in BATCH_KINDS:
        raise ValueError(f"批次类型只有 {' / '.join(BATCH_KINDS)}：收到 {kind!r}")
    stamp = _now_text()
    cursor = conn.execute(
        "INSERT INTO batch(store_id, kind, initiator, initiator_name, state, total, "
        "parent_batch, only_failed, params, created_at, started_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (store_id, kind, initiator, initiator_name, BATCH_RUNNING, len(items),
         parent_batch, 1 if only_failed else 0, params, stamp, stamp, stamp))
    batch_id = int(cursor.lastrowid)
    conn.executemany(
        "INSERT INTO batch_item(batch, ordinal, kind, src_id, state, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [(batch_id, ordinal, str(item_kind), str(src_id), BATCH_ITEM_PENDING, stamp)
         for ordinal, (item_kind, src_id) in enumerate(items)])
    return batch_id


def batch_row(conn: sqlite3.Connection, batch_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM batch WHERE id = ?", (int(batch_id),)).fetchone()
    if row is None:
        raise UsageError(
            f"没有这个批次：{batch_id}（`mm-batch --list` 能看到当前库的全部批次）")
    return row


def batch_items(conn: sqlite3.Connection, batch_id: int, *, limit: int = 0,
                states: tuple[str, ...] | None = None) -> list[sqlite3.Row]:
    """逐条结果（按 `ordinal`）。`limit=0` ⇒ **一行都不返回**（"只数不列"）。"""
    query = "SELECT * FROM batch_item WHERE batch = ?"
    params: list = [int(batch_id)]
    if states:
        query += f" AND state IN ({','.join('?' * len(states))})"
        params.extend(str(state) for state in states)
    query += " ORDER BY ordinal"
    if limit > 0:
        query += " LIMIT ?"
        params.append(int(limit))
    else:
        query += " LIMIT 0"
    return list(conn.execute(query, params))


def list_batches(conn: sqlite3.Connection, *, store_id: str, limit: int = 20,
                 states: tuple[str, ...] | None = None) -> list[sqlite3.Row]:
    query = "SELECT * FROM batch WHERE store_id = ?"
    params: list = [store_id]
    if states:
        query += f" AND state IN ({','.join('?' * len(states))})"
        params.extend(str(state) for state in states)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    return list(conn.execute(query, params))


def step_batch_item(conn: sqlite3.Connection, batch_id: int, ordinal: int, *,
                    state: str, reason: str | None = None,
                    seq: int | None = None) -> None:
    """写一条逐条结果，并**增量**推进批次计数。**不提交**（调用方按批提交）。

    计数只在"pending → 终态"那一次加：重复调用（重入）不会把 `done` 推过 `total`。
    """
    if state not in BATCH_ITEM_STATES:
        raise ValueError(f"batch_item.state 只有 {' / '.join(BATCH_ITEM_STATES)}")
    row = conn.execute(
        "SELECT state FROM batch_item WHERE batch = ? AND ordinal = ?",
        (int(batch_id), int(ordinal))).fetchone()
    if row is None:
        raise ValueError(f"批次 {batch_id} 没有第 {ordinal} 条")
    before = str(row["state"])
    stamp = _now_text()
    conn.execute(
        "UPDATE batch_item SET state = ?, reason = ?, seq = ?, updated_at = ? "
        "WHERE batch = ? AND ordinal = ?",
        (state, reason, seq, stamp, int(batch_id), int(ordinal)))
    if before != BATCH_ITEM_PENDING or state == BATCH_ITEM_PENDING:
        # 已经不是 pending（重入/改写终态）：计数不再动，但 `updated_at` 仍然刷。
        conn.execute("UPDATE batch SET updated_at = ? WHERE id = ?", (stamp, int(batch_id)))
        return
    succeeded = 1 if state == BATCH_ITEM_OK else 0
    failed = 1 if state == BATCH_ITEM_FAILED else 0
    conn.execute(
        "UPDATE batch SET done = done + 1, succeeded = succeeded + ?, failed = failed + ?, "
        "updated_at = ? WHERE id = ?",
        (succeeded, failed, stamp, int(batch_id)))


def finish_batch(conn: sqlite3.Connection, batch_id: int, *,
                 interrupted_reason: str | None = None) -> str:
    """结算：按计数推出五个状态之一，写 `ended_at`。**不提交**。

    * 有 `interrupted_reason` ⇒ `interrupted`（**不是** failed：那是我们叫停的）；
    * `failed == 0` 且 `done == total` ⇒ `done`；
    * `succeeded == 0` 且 `failed > 0` ⇒ `failed`；
    * 其余（有成功也有失败，或还没跑完就结束）⇒ `partial`。
    """
    row = batch_row(conn, int(batch_id))
    total, done = int(row["total"]), int(row["done"])
    succeeded, failed = int(row["succeeded"]), int(row["failed"])
    if interrupted_reason is not None:
        state = BATCH_INTERRUPTED
    elif failed == 0 and done >= total:
        state = BATCH_DONE
    elif succeeded == 0 and failed > 0:
        state = BATCH_FAILED
    else:
        state = BATCH_PARTIAL
    conn.execute(
        "UPDATE batch SET state = ?, interrupted_reason = ?, ended_at = ?, updated_at = ? "
        "WHERE id = ?",
        (state, interrupted_reason, _now_text(), _now_text(), int(batch_id)))
    return state


def request_batch_stop(conn: sqlite3.Connection, batch_id: int) -> None:
    """协作式停止：置 `stop_requested`（worker 每处理一条查一次）。**不提交**。"""
    batch_row(conn, int(batch_id))
    conn.execute("UPDATE batch SET stop_requested = 1, updated_at = ? WHERE id = ?",
                 (_now_text(), int(batch_id)))


def note_batch_interrupt(conn: sqlite3.Connection, batch_id: int, *, reason: str) -> None:
    """硬杀/心跳判死之后补记原因（`killed` / `crash`）。**不提交**。"""
    conn.execute("UPDATE batch SET interrupted_reason = ?, updated_at = ? WHERE id = ?",
                 (reason, _now_text(), int(batch_id)))


def batches_by_state(conn: sqlite3.Connection, *, store_id: str) -> dict[str, int]:
    """按状态数一遍（`mm-batch --list` 的汇总行）。"""
    counts = {state: 0 for state in BATCH_STATES}
    for row in conn.execute("SELECT state, COUNT(*) AS n FROM batch WHERE store_id = ? "
                            "GROUP BY state", (store_id,)):
        counts[str(row["state"])] = int(row["n"])
    return counts


def config_get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row[0])


def config_int(conn: sqlite3.Connection, key: str) -> int:
    """读一个**整数**阈值。键不在表里 ⇒ `KeyError`：缺省值只由 `seed_config` 播种，
    读不到就是"这张表不完整"，兜底一个数会让"配额没生效"变成静默。

    值必须落在 `0 .. 2**63-1`（SQLite INTEGER 的范围）：负数当阈值会让"剩余额度"
    算成比额度还大，`10**100` 这种连 SQLite 都存不下——两者都只能是一句
    "这个 config 值不对"，不能硬转完就当它没事。
    """
    value = config_get(conn, key)
    if value is None:
        raise KeyError(f"config 里没有这个键：{key}")
    try:
        number = int(value)
    except (TypeError, ValueError):
        # 裸 `int()` 的 `invalid literal for int()` **不点键名**，而 T-i 起这个出口直接
        # 面向 `mm-ws-add` 用户（配额读不出来就拒绝）⇒ 用户拿到的必须是一句能指路的
        # 话。config 只存整数文本，坏值只能来自手工改表；不要兜底一个数（见上）。
        raise ValueError(
            f"config 的 {key} 必须是整数（收到 {value!r}）：这张表只存整数文本，"
            "坏值不会兜底成某个数") from None
    if not 0 <= number <= _SQLITE_INT_MAX:
        raise ValueError(
            f"config 的 {key} 必须是 0..2**63-1 的整数，收到 {value!r}")
    return number


def config_set(conn: sqlite3.Connection, key: str, value: str | int) -> None:
    """写一个阈值（幂等）。自己提交：阈值是"下一次命令就要读到"的值。"""
    with conn:
        conn.execute(
            "INSERT INTO config(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)))


# ------------------------------------------------------------------ principal / 口令


def require_password(password: str | None, *, hint: str = "") -> str:
    """口令的**唯一**判定：`None` / 空串都不算口令（app.db **没有默认口令**）。

    三个模块内调用点（`hash_password` / `create_principal` / `bootstrap_admin`）与
    CLI 的那一层都走这里——四处各写一句 `if not password` 的结果是有一天只改对三处。
    `hint` 只影响消息（CLI 用它点名 `--password` / `SENTIDB_PASSWORD`）。
    """
    if not password:
        suffix = f"（{hint}）" if hint else ""
        raise UsageError(f"口令不能为空：app.db **没有默认口令**{suffix}")
    return password


def _digest(salt: str, password: str) -> str:
    """`sha256(salt ‖ pwd)` 的**唯一**实现（`hash_password` 与 `verify_password` 共用）。"""
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    """返回 `(pwd_hash, salt)`；`salt` 不给就随机。

    ⚠️ 这里的"加盐"只是让两个相同口令不产生同一个摘要（彩虹表那一条），
    **不是**口令方案：没有 KDF、没有强度校验、没有传输加密（spec §10 明确不做）。
    """
    require_password(password)
    if salt is None:
        salt = secrets.token_hex(16)
    return _digest(salt, password), salt


def verify_password(pwd_hash: str, salt: str, password: str) -> bool:
    """按同一份规则重算并**常数时间**比较（`hmac.compare_digest`）。"""
    return hmac.compare_digest(_digest(salt, password), pwd_hash)


def migrate_request_columns(conn: sqlite3.Connection) -> list[str]:
    """老库补 `request.title`（N-08），返回**这次新加的**列。**不提交**。

    幂等靠"列在不在"（与 M2a / T-21 / N-10 同一条纪律）。老申请一律 `NULL`——它们是
    这一列之前提交的，**当时就没有人提供过标题**，所以展示层说"没提供"才是真话。
    """
    columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(request)")}
    if not columns or "title" in columns:
        return []
    conn.execute("ALTER TABLE request ADD COLUMN title TEXT")
    return ["title"]


def migrate_principal_columns(conn: sqlite3.Connection) -> list[str]:
    """老库补 `principal.status`（N-10），返回**这次新加的**列。**不提交**。

    幂等靠「列在不在」（`PRAGMA table_info` 逐列判）；老账号一律 `active`。`ALTER TABLE`
    那一支**不带 CHECK**，值域由写侧 `set_principal_status` 守（**只有一个写入口**）。
    """
    columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(principal)")}
    if not columns or "status" in columns:
        return []
    conn.execute("ALTER TABLE principal ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
    return ["status"]


def principal_status(conn: sqlite3.Connection, principal_id: int) -> str:
    """读一个 principal 的**当前**状态（每次现查，与 `principal_role` 同一条纪律）。

    **老库缺 `status` 列时返回 `active`，不抛 `no such column`。** 这是**迁移顺序**决定的：
    `_require_account_usable` 排在分派层、handler 之前，用裸 `appdb.connect` 开库（那个连接
    上没有迁移），而这一列出现之前根本没有「停用」这个概念。**判断「列在不在」而不是
    try/except 兜住**：后一种会把真的 SQL 错误也一起吞掉。
    """
    pid = _principal_id(principal_id)
    columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(principal)")}
    if "status" not in columns:
        row = conn.execute("SELECT id FROM principal WHERE id = ?", (pid,)).fetchone()
        if row is None:
            raise ValueError(f"没有这个账号：id={pid}（状态只能从 principal 表读）")
        return "active"
    row = conn.execute("SELECT status FROM principal WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise ValueError(f"没有这个账号：id={pid}（状态只能从 principal 表读）")
    return str(row["status"])


def set_principal_status(conn: sqlite3.Connection, principal_id: int, status: str) -> str:
    """改一个账号的**状态**，返回旧值。**不提交**。

    两条拒绝都在写之前：

    * 未知状态 —— 值域只有 `PRINCIPAL_STATUSES`；
    * **不许停用最后一个还能登录的 admin**：停用之后它不再能管理任何东西，而那之后
      `--init` 也不再可用（表非空）⇒ 永久只能读。与"删最后一个 admin"同一条理由，
      只是入口不同。
    """
    if status not in PRINCIPAL_STATUSES:
        raise ValueError(
            f"principal.status 只有 {' / '.join(PRINCIPAL_STATUSES)}：收到 {status!r}")
    row = conn.execute("SELECT role, status FROM principal WHERE id = ?",
                       (_principal_id(principal_id),)).fetchone()
    if row is None:
        raise ValueError(f"没有这个账号：id={principal_id}")
    before = str(row["status"])
    if (str(row["role"]) == "admin" and before == PRINCIPAL_ACTIVE
            and status != PRINCIPAL_ACTIVE):
        active_admins = int(conn.execute(
            "SELECT COUNT(*) FROM principal WHERE role = 'admin' AND status = ?",
            (PRINCIPAL_ACTIVE,)).fetchone()[0])
        if active_admins <= 1:
            # **用法错误（3）**，与"删最后一个 admin"同一档：这是权限/策略拒绝，不是数据出错。
            raise UsageError(
                "不许停用/降成只读最后一个还能登录的 admin：那之后没有任何人能管理这个库，"
                "而 `mm-account --init` 也不会再可用（表非空）——先 `--add --role admin` 一个人")
    conn.execute("UPDATE principal SET status = ? WHERE id = ?",
                 (status, _principal_id(principal_id)))
    return before


def change_password(conn: sqlite3.Connection, principal_id: int, password: str) -> None:
    """改口令：**换新盐**再算 `sha256(salt ‖ pwd)`。**不提交**。

    为什么必须换盐：旧盐是给**旧口令**用的，复用等于让两次口令共享同一份散列材料——旧散列
    一旦泄漏，它仍是新口令的一条旁路。盐的生成规则与 `create_principal` **同一份**。
    ⚠️ 会话失效**不在这里**：库里没有「在线」概念，删 session 文件是命令层的事，因为
    `appdb` 不持有 app.db 的路径。
    """
    require_password(password)
    pid = _principal_id(principal_id)
    if conn.execute("SELECT 1 FROM principal WHERE id = ?", (pid,)).fetchone() is None:
        raise ValueError(f"没有这个账号：id={pid}")
    # 盐的生成**复用** hash_password（secrets.token_hex(16) 只有那一处）：改口令与
    # 建账号走同一份规则，不另写一份"也差不多"的。
    pwd_hash, salt = hash_password(password)
    conn.execute("UPDATE principal SET salt = ?, pwd_hash = ? WHERE id = ?",
                 (salt, pwd_hash, pid))


def principal_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM principal").fetchone()[0])


#: 账号名的长度上限（**字符**数，不是字节）。64 是"人能给账号起名"的合理上界，也是
#: `--list` 表格不被一个名字撑破的保证；超长名在插入之前就拒（不留半条记录）。
#: `principal.status` 的三档（N-10）。**不许**用别的词：判断点有三处（登录、每条命令、
#: 审批/管理动作），各写一套词就会分叉。
PRINCIPAL_ACTIVE = "active"
PRINCIPAL_DISABLED = "disabled"
PRINCIPAL_READONLY = "readonly"
PRINCIPAL_STATUSES = (PRINCIPAL_ACTIVE, PRINCIPAL_DISABLED, PRINCIPAL_READONLY)

ACCOUNT_NAME_MAX = 64


def _account_name(name: str) -> str:
    """账号名的**唯一**校验：去空白后非空、不超长、无控制字符、**不是纯数字**。

    `create_principal` 与 `bootstrap_admin` 都调它，调用点不同不是重复实现：后者要在**建库
    文件之前**拒（否则一个全是空白的 `--init` 名字会在盘上留下一个只有 schema 的空库）。
    三条边界各有可红理由：**长度**（300 个字符能把 `--list` 的表格撕成好几行）；**控制字符**
    （换行 / 制表符会把表格、日志、`audit.who` 的快照一起撕开）；**纯数字**（`--principal`
    把数字优先当 id 解析 ⇒ 叫 `123` 的账号**永远无法按名字寻址**；名字与 id 的取值空间
    因此**不重叠**，这是收紧，不是「支持两种寻址」）。
    """
    account = (name or "").strip()
    if not account:
        raise UsageError("账号名不能为空")
    if len(account) > ACCOUNT_NAME_MAX:
        raise UsageError(
            f"账号名太长：{len(account)} 个字符，上限 {ACCOUNT_NAME_MAX}"
            "（再长会撑破 `--list` 的表格，也没有更长的必要）")
    if any(ord(char) < 32 or ord(char) == 127 for char in account):
        raise UsageError(
            "账号名不能含控制字符（换行 / 制表符等）：它们会把表格、日志与 `audit.who`"
            " 的快照一起撕开")
    if account.isascii() and account.isdigit():
        raise UsageError(
            f"账号名不能是纯数字（{account}）：`--principal` 会把数字优先当 id 解析，"
            "这样的名字永远无法按名字寻址——名字与 id 的取值空间不重叠")
    return account


def _principal_id(value: object) -> int:
    """`principal.id` 的**校验**（不是强转）：只收 `int`、拒 `bool`、拒 `<= 0`。

    `int()` 会把 `True` 变成 1、把 `1.9` 截成 1——那不是"容忍调用方传了别的类型"，
    而是把**一个错的 id** 静默算成另一个**真实存在的账号**。session 文件名与删账号
    都从身份拼路径/写 SQL，这类截断一次就足以越权。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"principal.id 必须是 int（bool / float / str 一律不接受）：收到 {value!r}")
    if value <= 0:
        raise ValueError(f"principal.id 必须是正整数：收到 {value}")
    return value


def create_principal(conn: sqlite3.Connection, name: str, password: str, *,
                     role: str = "user") -> int:
    """插一个账号，返回 `principal.id`。**不提交**：事务边界属于调用方。

    校验先于写：空名字 / 空口令 / 重名 / 没注册的角色都在插入之前拒（重名若交给
    `UNIQUE` 去撞，用户看到的是 `UNIQUE constraint failed: principal.name`，
    而真正要告诉他的是"这个名字已经有人用了"）。

    ⚠️ `role` 的缺省是 **`user`**，不是 `admin`：缺省值是最容易被忘掉的那条路，
    把最高权限放在那里，将来 `--add` 忘传一次就是**静默提权**。给 admin 必须显式传。
    """
    account = _account_name(name)
    if role not in ("admin", "user"):
        raise ValueError(f"没有这种角色：{role!r}（只有 admin / user）")
    require_password(password)
    if conn.execute("SELECT 1 FROM principal WHERE name = ?", (account,)).fetchone():
        raise UsageError(f"账号已存在：{account}")
    pwd_hash, salt = hash_password(password)
    cursor = conn.execute(
        "INSERT INTO principal(name, role, pwd_hash, salt, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (account, role, pwd_hash, salt, _now_text()))
    return int(cursor.lastrowid)


def bootstrap_admin(app_db: str | os.PathLike, name: str, password: str) -> int:
    """`mm-account --init <name>` 的核心：**仅当 `principal` 表为空**时引导第一个 admin。

    名字与口令的校验都在**建库文件之前**（先 `mkdir` 再校验会留下空库或空目录，「它到底建没
    建库」就查不清了）。这不是「未登录不许跑 `mm-*`」的漏洞，而是它的**唯一豁免**。
    ⚠️ **「判空表 + 插入」必须原子**：两条并发的 `--init` 各自读到 `count==0` 就会建出**两个**
    admin，而这是唯一不需要登录就能跑的命令 ⇒ 显式 `BEGIN IMMEDIATE`（Python 的隐式事务按
    `isolation_level`，autocommit 连接上等于没有）。
    """
    account = _account_name(name)               # 先校验：非法名字不许建文件
    require_password(password)
    target = Path(app_db)
    conn = connect(target, create_parents=True)
    try:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            if principal_count(conn) != 0:
                raise UsageError(
                    f"{target} 里已经有账号了：--init 只用于**空表**时引导第一个 admin"
                    "（已有账号就不许再重置引导，否则谁都能拿回管理员）")
            hook = _before_bootstrap_insert
            if hook is not None:
                hook()
            principal_id = create_principal(conn, account, password, role="admin")
            conn.commit()
            return principal_id
        except BaseException:
            conn.rollback()
            raise
    finally:
        conn.close()


def _now_text() -> str:
    """UTC 时间戳（`app.db` 里只存"发生了"这个事实，展示口径归显示层）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def business_day(now: datetime | None = None) -> str:
    """配额账的 `day` 列：**Asia/Shanghai** 的 `YYYY-MM-DD`（spec-3 §7.1）。

    不能直接用 UTC 日期：UTC 16:00 之后上海已经是第二天，跨日重置会在用户眼里
    提前/推迟 8 小时发生。`now` 是 naive 时按 UTC 解释（只给判据注入用）。
    """
    moment = datetime.now(timezone.utc) if now is None else now
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(_SHANGHAI).strftime("%Y-%m-%d")


# ------------------------------------------------------------------ 记账（只记账，不判阈值）


def _accumulate(conn: sqlite3.Connection, principal_id: int, book: str, day: str, *,
                cmds: int = 0, byte_count: int = 0) -> int:
    """`(subject, book, day)` 上累加，返回**这本账**累加后的那个数。

    两本账共用一个 upsert：分开写两份的话，"第一次插入 / 之后累加"这条规则会有
    两个实现，而它们迟早只在一个方向上被改对。
    """
    if book not in QUOTA_BOOKS:
        raise ValueError(f"没有这本账：{book!r}（只有 {' / '.join(QUOTA_BOOKS)}）")
    if byte_count < 0:
        raise ValueError(f"字节数不能为负：{byte_count}")
    if not isinstance(day, str) or not day.strip():
        raise ValueError(f"配额账的 day 必须是 YYYY-MM-DD 字符串：收到 {day!r}")
    subject = _principal_id(principal_id)
    conn.execute(
        "INSERT INTO quota(subject, book, day, used_cmds, used_bytes) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(subject, book, day) DO UPDATE SET "
        "  used_cmds = quota.used_cmds + excluded.used_cmds, "
        "  used_bytes = quota.used_bytes + excluded.used_bytes",
        (subject, book, str(day), cmds, byte_count))
    row = conn.execute(
        "SELECT used_cmds, used_bytes FROM quota "
        "WHERE subject = ? AND book = ? AND day = ?",
        (subject, book, str(day))).fetchone()
    return int(row[0]) if book == QUOTA_BOOK_CMD else int(row[1])


def _charge_command(conn: sqlite3.Connection, principal_id: int, day: str) -> int:
    """命令次数账 `+1`（"转申请那一刻"扣，`DECISIONS` D-25）。

    **只记账、不判阈值、不提交**：阈值与拒绝在 `create_request`（`require_command_quota`
    排在查重之后、本函数之前）；事务边界属于调用方（"扣配额 + 写申请"必须一起落）。
    本函数自己不判阈值是承重的：`test_charging_never_enforces_the_threshold` 钉住它，
    否则"判重先于扣配额"会被一个顺手的阈值检查毁掉。
    """
    return _accumulate(conn, principal_id, QUOTA_BOOK_CMD, day, cmds=1)


def _record_bytes(conn: sqlite3.Connection, principal_id: int, day: str, n: int) -> int:
    """raw 字节账 `+n`（抓取完成后回填到申请人）。

    **只记账、不判阈值、不提交**：唯一拒绝点在转申请那一刻，而那时字节数还不知道 ⇒
    「1 GiB 就拒绝」是一句永远红不了的条款。调用点是 `cli._persist_ingest_progress`（审批）
    与 `cli._record_fetch_bytes`；也**不许**在这里加阈值。
    ⚠️ **已知边界（不钳制）**：`used_bytes` 允许累加到超过 `2**63-1`（正常路径到不了），
    那时 SQLite 会把 INT 列**静默存成 REAL**；字节账**不参与任何拒绝**，所以溢出不改变任何
    判定，而钳制会让账与实际抓取量分叉（比溢出更难发现）。详见 D-60 ①。
    """
    return _accumulate(conn, principal_id, QUOTA_BOOK_BYTES, day, byte_count=int(n))


def _quota_used(conn: sqlite3.Connection, principal_id: int, book: str, day: str) -> int:
    """`(subject, book, day)` 这一格已用多少（没有那一行 ⇒ 0）。

    ⚠️ **已知边界**：`day` 只校验「非空字符串」，形状不合法（手工 SQL 写的 `abc`）会静默算
    成 0。CLI 侧 `day` 恒由 `business_day()` 生成 ⇒ 这条路径**不可达**；不在这里加形状校验，
    是因为真正的拒绝点是配额判定，不该被一条 day 解析挡在前面。详见 D-60 ①。
    """
    subject = _principal_id(principal_id)
    row = conn.execute(
        "SELECT used_cmds, used_bytes FROM quota "
        "WHERE subject = ? AND book = ? AND day = ?",
        (subject, book, str(day))).fetchone()
    if row is None:
        return 0
    return int(row[0]) if book == QUOTA_BOOK_CMD else int(row[1])


def commands_used_this_month(conn: sqlite3.Connection, principal_id: int, day: str) -> int:
    """本月（`day` 所在月）**按天求和**的命令次数（spec §9 的 10,000/月）。

    不能按"今天这一行"读：月额度是**跨日**的账，`quota` 的主键是
    `(subject, book, day)` ⇒ 同一个月的多行必须求和。`substr(day, 1, 7)` 而不是
    `LIKE day || '%'`：`day` 是 `YYYY-MM-DD`，取前 7 位就是月份键，没有通配符要转义。
    """
    subject = _principal_id(principal_id)
    if not isinstance(day, str) or not day.strip():
        raise ValueError(f"配额账的 day 必须是 YYYY-MM-DD 字符串：收到 {day!r}")
    row = conn.execute(
        "SELECT COALESCE(SUM(used_cmds), 0) FROM quota "
        "WHERE subject = ? AND book = ? AND substr(day, 1, 7) = ?",
        (subject, QUOTA_BOOK_CMD, day[:7])).fetchone()
    return int(row[0])


def list_quota(conn: sqlite3.Connection, *,
               subjects: list[int] | None = None) -> list[sqlite3.Row]:
    """读 `quota` 的明细行（`mm-quota` 的读口）：`subjects=None` = **所有 principal**。

    排序 `(subject, day DESC, book)`：同一个人按时间倒序，两本账相邻。
    **名字不在这里取**：`quota` 里只有 `subject = principal.id`（刻意不挂外键）⇒ 名字由调用
    方按 `principal_name` 取。`JOIN principal` 会让**已删账号的历史账**整行消失，而那正是
    「删账号保 quota」要保住的东西。`subjects` 由调用方给**已经解析过**的 id。
    """
    if subjects is None:
        return conn.execute(
            "SELECT subject, book, day, used_cmds, used_bytes FROM quota "
            "ORDER BY subject, day DESC, book").fetchall()
    ids = [_principal_id(pid) for pid in subjects]
    if not ids:
        return []
    placeholders = ", ".join("?" for _ in ids)
    return conn.execute(
        "SELECT subject, book, day, used_cmds, used_bytes FROM quota "
        f"WHERE subject IN ({placeholders}) ORDER BY subject, day DESC, book",
        ids).fetchall()


def command_quota_remaining(conn: sqlite3.Connection, principal_id: int,
                            day: str | None = None) -> int:
    """**还剩几次命令配额**（读，不扣）。批量之前用它预检"够不够"。

    日与本月的上限都算进去了：取**两个缺口里更小的那个**——因为
    `require_command_quota` 是"日没超**且**月没超才放行"，任何一本账见底都不能再扣。
    """
    subject = _principal_id(principal_id)
    moment = business_day() if day is None else day
    per_day = config_int(conn, CONFIG_QUOTA_CMD_PER_DAY)
    per_month = config_int(conn, CONFIG_QUOTA_CMD_PER_MONTH)
    used_day = _quota_used(conn, subject, QUOTA_BOOK_CMD, moment)
    used_month = commands_used_this_month(conn, subject, moment)
    return max(0, min(per_day - used_day, per_month - used_month))


def require_command_quota(conn: sqlite3.Connection, principal_id: int, day: str) -> None:
    """流程 B 的**唯一拒绝点**：命令次数撞上日/月额度 ⇒ `UsageError`（3）。

    调用点只有 `create_request`，而且必须在**查重之后、扣账之前**：同一个 key 第二次
    申请要走幂等分支（返回同一 `request_id`、不扣、**不报配额不足**）。阈值每次都从
    `config` 读（`CONFIG_QUOTA_CMD_PER_DAY` / `CONFIG_QUOTA_CMD_PER_MONTH`），所以
    "改 `config` 立刻生效"是这条命令的自然结果，不是缓存刷新的运气。

    **只看 `cmd` 这本账**：`used_bytes` 不参与任何拒绝（spec §9）。
    """
    subject = _principal_id(principal_id)
    if not isinstance(day, str) or not day.strip():
        raise ValueError(f"配额账的 day 必须是 YYYY-MM-DD 字符串：收到 {day!r}")
    per_day = config_int(conn, CONFIG_QUOTA_CMD_PER_DAY)
    per_month = config_int(conn, CONFIG_QUOTA_CMD_PER_MONTH)
    used_day = _quota_used(conn, subject, QUOTA_BOOK_CMD, day)
    used_month = commands_used_this_month(conn, subject, day)
    if used_day < per_day and used_month < per_month:
        return
    if used_day >= per_day:
        detail = f"今日已用 {used_day}/{per_day} 次"
        horizon = "明天 00:00（Asia/Shanghai）恢复"
    else:
        detail = f"本月已用 {used_month}/{per_month} 次"
        horizon = "下个月 1 号 00:00（Asia/Shanghai）恢复"
    raise UsageError(
        f"{QUOTA_EXHAUSTED_MESSAGE}（{detail}；阈值只从 config 读："
        f"{CONFIG_QUOTA_CMD_PER_DAY}={per_day}、{CONFIG_QUOTA_CMD_PER_MONTH}={per_month}；"
        f"{horizon}）")


# ------------------------------------------------------------------ session 路径


def session_dir(app_db: str | os.PathLike) -> Path:
    """session 目录：`<app-db 目录>/.sentidb`（与 `app.db` 同一个目录，便于一起搬走）。"""
    return Path(app_db).parent / SESSION_DIR_NAME


def session_path(app_db: str | os.PathLike, principal_id: int | str) -> Path:
    """`<app-db 目录>/.sentidb/<principal_id>.session` —— **每 principal 一个文件**。

    文件名直接由身份拼出来 ⇒ `principal_id` 必须先过 `_principal_id` 的**校验**：
    `int()` 只强转不校验（`True` 会变成 1、`1.9` 会截成 1），那等于把"传错了"
    静默算成"另一个真实存在的账号"；也把 `../` 交给调用方（session 文件是"我是谁"
    的凭据，能写到别处就能被别处读到）。
    """
    return session_dir(app_db) / f"{_principal_id(principal_id)}{SESSION_SUFFIX}"


# ------------------------------------------------------------------ session 内容


@dataclass(frozen=True)
class Session:
    """一份**已校验**的 session（身份 / 库 / 过期时间）。**不含口令**。

    `expires_at` 一律是 **UTC 的 aware datetime**：naive 时间在跨时区比较时会静默偏移，
    而过期与否正是"你能不能继续做事"的那一位。
    """

    principal_id: int
    store_id: str
    expires_at: datetime


def _utc(moment: datetime | None) -> datetime:
    """`now` 的**唯一**归一：`None` = 此刻；**naive 按 UTC 解释**。

    判据注入的 `now`（naive 也允许）与 `_load_session` 里那颗 `expires_at` 都走这里——**文件
    里的 naive 在那里就被拒了**，所以走到这里的那个一定已经带时区。
    """
    if moment is None:
        return datetime.now(timezone.utc)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def store_id(store: str | os.PathLike) -> str:
    """`store_id = sha256(store **绝对路径**)[:12]`（spec §5-1）。

    **先 resolve 再算**：`./store` 与 `/abs/store` 是同一个库，必须给出同一个 id；
    直接哈希用户敲的那个字符串，同一个库换个写法就是另一个 id，而 `member` / `request`
    的 `store_id` 就对不上了（登录会被自己的上一条命令判为"换了库"）。
    """
    text = str(Path(store).expanduser().resolve())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def session_ttl_seconds(raw: str | None = None) -> int:
    """session TTL（秒）：缺省 **32 天**，`SENTIDB_SESSION_TTL` 可注入。

    这是**唯一**吃环境变量的一处配置（阈值一律只从 `config` 表读）：TTL 不注入，
    "过期"这条判据就只能靠等 32 天，或者靠改系统时钟。
    非法值按**用法错误**拒：`1.5` / `abc` / 负数都不猜，直接说清收到的是什么。
    """
    value = os.environ.get(SESSION_TTL_ENV) if raw is None else raw
    if value is None:
        return SESSION_TTL_SECONDS
    text = str(value).strip()
    try:
        seconds = int(text)
    except ValueError:
        raise UsageError(
            f"{SESSION_TTL_ENV} 必须是整数秒：收到 {value!r}") from None
    if seconds < 0:
        raise UsageError(f"{SESSION_TTL_ENV} 不能为负：收到 {seconds}")
    return seconds


def _replace_atomically(path: Path, text: str) -> None:
    """把 `text` **原子地**落到 `path`（`.tmp` + `os.replace`）。

    ⚠️ 直接 `write_text` 会在崩在中途时留下**半截 JSON**，后果比「这份凭据读不了」重得多：
    `session_principals` 照样把它算成「目录里有一份 session」⇒ **别人的** `mm-login` 与无参
    `mm-logout` 都被它一起挡死。`.tmp` + `os.replace` 之后盘上只有两种状态：旧的完整文件或
    新的完整文件。临时名带 pid（两个进程写不同 principal 不撞名），且不在 `*.session` 的
    glob 里，半途失败也不会被当成凭据。
    """
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:                             # pragma: no cover - 临时文件删不掉
            pass
        raise


def write_session(app_db: str | os.PathLike, principal_id: int, *, store: str | os.PathLike,
                  now: datetime | None = None, ttl: int | None = None) -> Session:
    """写**这个 principal 自己的** session 文件，返回刚写下的那份 `Session`。

    ⚠️ **只写自己的文件**（路径由 `principal_id` 拼出来）：写别人的文件就是顶替别人的身份。
    内容只有三个键，**口令（连哈希）一个字节都不进这个文件**。返回 `Session` 而不是路径：
    调用方要的是「这次写下了什么身份/库/过期时间」。⚠️ **刚写下的这份不保证「此刻有效」**
    （`ttl=0` 就是立刻过期），所以这里**不**替调用方做校验。
    `expires_at` 按**秒**截断：判定是 `expires_at <= now`，截断只会让过期**早一点**发生
    （最多 1 秒）；返回值也截到秒，**与盘上那份逐位一致**。
    **过大的 TTL 按用法错误拒**（3）：`timedelta` / `now + it` 抛的 `OverflowError` 不在
    `main()` 的兜底元组里 ⇒ 用户看到的会是一段 Traceback。
    """
    pid = _principal_id(principal_id)
    seconds = session_ttl_seconds() if ttl is None else ttl
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 0:
        raise ValueError(f"session TTL 必须是 ≥0 的整数秒：收到 {seconds!r}")
    try:
        expires = _utc(now) + timedelta(seconds=seconds)
    except OverflowError:
        raise UsageError(
            f"session TTL 太大：{seconds} 秒之后超出了 datetime 能表示的范围"
            f"（`expires_at` 必须落在公元 9999 年以前；来自 {SESSION_TTL_ENV} 或 ttl 参数）"
        ) from None
    expires = expires.replace(microsecond=0)        # 与文件里的 timespec="seconds" 同一精度
    path = session_path(app_db, pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    session = Session(pid, store_id(store), expires)
    payload = {
        "principal_id": pid,
        "store_id": session.store_id,
        "expires_at": expires.isoformat(timespec="seconds"),
    }
    _replace_atomically(path, json.dumps(payload, ensure_ascii=False))
    return session


def _load_session(app_db: str | os.PathLike, principal_id: int | str, *,
                  now: datetime | None = None) -> tuple[Session, bool]:
    """读 session 文件并校验**形状与身份**，返回 `(session, 是否过期)`。

    **不因过期抛**：`read_session` 报错、`current_session` 要用它区分「全过期」与「未登录」。
    文件不在 ⇒ 3（「还没有登录」）；形状不对 ⇒ 3（「删掉再 `mm-login`」）——它们都要求用户
    去改命令/重新登录，不是「盘上的字节坏了」（4）。
    """
    pid = _principal_id(principal_id)
    path = session_path(app_db, pid)
    if not path.is_file():
        raise UsageError(
            f"还没有登录：{path} 不存在 —— 先跑 `mm-login <name>` 存下身份")
    try:
        raw = path.read_text("utf-8")
    except OSError as exc:
        raise UsageError(f"session 文件读不了：{path} —— {exc}") from None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise UsageError(f"session 文件不是合法 JSON：{path} —— 删掉它再 `mm-login`") from None
    if not isinstance(data, dict) or set(data) != set(SESSION_KEYS):
        raise UsageError(
            f"session 文件必须只有 {' / '.join(SESSION_KEYS)} 三个键：{path}"
            " —— 删掉它再 `mm-login`")
    try:
        stored = _principal_id(data["principal_id"])
    except ValueError as exc:
        raise UsageError(f"session 文件里的 principal_id 不合法：{path} —— {exc}") from None
    if stored != pid:
        # 文件名是身份、内容也是身份 ⇒ 两者不符只可能是有人手改过。
        raise UsageError(
            f"session 文件的身份与文件名不符：{path} 里写着 {stored}，文件名要求 {pid}"
            " —— 删掉它再 `mm-login`")
    shared = data["store_id"]
    if not isinstance(shared, str) or not shared.strip():
        raise UsageError(f"session 文件的 store_id 不合法：{path} —— 删掉它再 `mm-login`")
    try:
        expires = datetime.fromisoformat(str(data["expires_at"]))
    except ValueError:
        raise UsageError(
            f"session 文件的 expires_at 不是 ISO 时间：{path} —— 删掉它再 `mm-login`") from None
    if expires.tzinfo is None:
        # 盘上少一个偏移量时，"按 UTC 猜"与"按本地时区猜"会得出相差 8 小时的过期时刻，
        # 而两种读法都不会报错——最省事的处置是**不猜**，让人重新登录一次。
        raise UsageError(
            f"session 文件的 expires_at 必须带时区偏移（UTC，例如 +00:00）：{path}"
            " —— 删掉它再 `mm-login`")
    expires = _utc(expires)
    return Session(stored, shared, expires), expires <= _utc(now)


def _store_mismatch_message(found: str, current: str, *,
                            principal: str | None = None,
                            current_store: str | os.PathLike | None = None) -> str:
    """`store_id` 不符的**唯一**文案（`read_session` / `current_session` / 登录绑定共用）。

    能给的都给：是**谁**的凭据、两个 `store_id`、当前 `--store` 的**路径**（12 位十六进制
    用户没法拿它核对目录）。⚠️ 「当初绑的那个 store 的**路径**」给不出来：session 里只有
    哈希 id ⇒ 文案明说这一点，并给出唯一可行的动作：点名退出持有它的那个 principal。
    """
    who = f"{principal} 的 " if principal else ""
    where = ("当前 --store 路径 " + str(Path(current_store).expanduser().resolve())
             if current_store is not None else "当前 --store")
    return (f"{who}session 绑的 store 与当前这个不是同一个：session 里是 {found}、"
            f"当前 --store 是 {current}（{where}）。"
            "一个 app.db 只服务一个 store——`at_seq` / `request.seq` 都是某个库的 head，"
            "静默换库会让旧行指向新库的序号空间。"
            "⚠️ 当初绑的那个 store 的**路径**取不出来（session 按 spec §2 只有 "
            "`principal_id` / `store_id` / `expires_at` 三个键，store 只存哈希 id），"
            "所以清掉这条绑定的办法是点名退出持有它的那个 principal："
            "`mm-logout --principal <名字>`（就是这句开头的那个名字），"
            "或给命令换 --app-db")


def read_session(app_db: str | os.PathLike, principal_id: int | str, *,
                 store: str | os.PathLike | None = None,
                 now: datetime | None = None) -> Session:
    """读**这个 principal 的** session 并校验：**过期与 store 不符都 ⇒ `UsageError`（3）**。

    `store` 给了就校验 `session.store_id`（「一个 app.db 只服务一个 store」）。过期判定是
    **`expires_at <= now`**（含等号）：`ttl=0` 写出来的 session 在同一秒读就是过期的。
    """
    session, expired = _load_session(app_db, principal_id, now=now)
    if expired:
        raise UsageError(
            f"session expired：principal id={session.principal_id} 的凭据在 "
            f"{session.expires_at.isoformat()} 已过期（判定为 expires_at <= now）"
            " —— 再跑一次 `mm-login <name>`")
    if store is not None:
        current = store_id(store)
        if session.store_id != current:
            raise UsageError(_store_mismatch_message(
                session.store_id, current,
                principal=_session_labels(app_db, [session.principal_id]),
                current_store=store))
    return session


def session_status(app_db: str | os.PathLike, principal_id: int | str, *,
                   now: datetime | None = None) -> Session | None:
    """这个 principal 的**有效凭据**（`mm-account --list --status` 的「凭据」列）。

    有效 = 文件在、形状对、**未过期**。三种「不是有效凭据」都返回 `None`、**不抛**：一个坏
    文件就是不有效，而一条**看账号列表**的命令不该因为「某人的凭据文件坏了」整条退 3。
    **过期判定不在这里写第二份**：`_load_session` 已返回 `(session, 是否过期)`，两处各写一个
    `<=` 迟早只有一处被改对，症状是「列表说还有效、命令却说 session expired」。
    ⚠️ **这一列不等于「在线」**：session 是**凭据**，不是活连接，库里没有心跳概念。
    """
    try:
        session, expired = _load_session(app_db, principal_id, now=now)
    except UsageError:
        return None
    return None if expired else session


def delete_session(app_db: str | os.PathLike, principal_id: int | str) -> bool:
    """删**这个 principal 自己的** session 文件；返回是否真的删掉了一个。

    只删这一个：删整个 `.sentidb` 会把别人的凭据一起带走。用 `unlink()` + 捕
    `FileNotFoundError`（不是 `is_file()` 再 `unlink()`）：两步之间文件可能正好被另一个进程
    删掉，那样会抛出去变成 1/Traceback，而「本来就不在」正是要返回 `False` 的那一格。
    """
    path = session_path(app_db, principal_id)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def session_principals(app_db: str | os.PathLike) -> list[int]:
    """目录里**有 session 文件**的 principal id，**按数值升序**。

    ⚠️ 「升序」是**数值**升序，不是文件名字典序：`sorted(Path.glob())` 给出 `1, 10, 11, 2…`，
    而这个列表会进「≥2 有效」那条文案 ⇒ 顺序乱了会让人以为漏了谁。按文件名解析而不是按
    内容（「谁有凭据文件」是目录的事实）。
    ⚠️ **规范名只有一种**：`str(int(stem)) == stem`（`7.session`，不是 `007.session`）。
    非规范名 ⇒ `UsageError`（3）**而不是跳过**：跳过会让 `current_session` 报**「还没有登录」**，
    而文件明明在——那是一个把用户引向错误动作的诊断。
    """
    directory = session_dir(app_db)
    if not directory.is_dir():
        return []
    found: list[int] = []
    for path in sorted(directory.glob(f"*{SESSION_SUFFIX}")):
        stem = path.name[:-len(SESSION_SUFFIX)]
        if not (stem.isascii() and stem.isdigit()):
            raise UsageError(
                f"session 文件名不规范：{path} —— 它应是 `<principal_id>{SESSION_SUFFIX}`；"
                "改名或删掉它再试（`mm-login` 写出来的永远是规范名）")
        value = int(stem)
        if value <= 0 or str(value) != stem:
            raise UsageError(
                f"session 文件名不规范：{path} —— principal_id 要写规范的十进制"
                f"（不能有前导零、不能是 0），例如 `{max(value, 1)}{SESSION_SUFFIX}`；"
                "改名或删掉它再试")
        found.append(value)
    return sorted(found)                            # 数值升序，不是文件名字典序


def principal_name(conn: sqlite3.Connection, principal_id: int) -> str | None:
    """`principal.name`（给消息与回显用）。账号不在 ⇒ `None`。"""
    row = conn.execute("SELECT name FROM principal WHERE id = ?",
                       (_principal_id(principal_id),)).fetchone()
    return None if row is None else str(row[0])


#: `audit` 的九列里由写入方填的那八列（`id` 自增）+ `principal_id`（D-45 追加的可信一半）。
#: 顺序与 `record_audit` 的 `INSERT` 逐字一致，判据按这一份断"九列都填了"。
AUDIT_COLUMNS = ("at", "who", "cmd", "target_kind", "target_src_id", "seq",
                 "affected_rows", "note")

#: `record_audit` 的边界（R1 的复审 R7）：都是**宽松上界**，只挡"明显不是一条审计该有的
#: 东西"（换行会把表格/日志撕开、5000 字的 note 会把 `--json` 撑爆），不挡正常业务值。
AUDIT_WHO_MAX = 128
AUDIT_CMD_MAX = 64
AUDIT_NOTE_MAX = 4096

#: `audit.outcome` 的三个取值（T-21）：写侧 `record_audit` 守值域，读侧按它区分
#: "做成了" / "试过但失败" / "驳回或撤回"。
AUDIT_OK, AUDIT_FAILED, AUDIT_REJECTED = "ok", "failed", "rejected"
AUDIT_OUTCOMES = (AUDIT_OK, AUDIT_FAILED, AUDIT_REJECTED)


def _audit_text(value: object, *, what: str, maximum: int) -> str:
    """审计的一列文本：非空、无控制字符、长度 ≤ `maximum`。**不做 strip 改写**。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} 必须是非空字符串，收到 {value!r}")
    if len(value) > maximum:
        raise ValueError(f"{what} 太长：{len(value)} 个字符（上限 {maximum}）")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{what} 不能含控制字符（换行/制表符等）：收到 {value!r}")
    return value


def record_audit(conn: sqlite3.Connection, *, who: str, principal_id: int | None, cmd: str,
                 at: str | None = None, target_kind: str | None = None,
                 target_src_id: str | None = None, seq: int | None = None,
                 affected_rows: int | None = None, note: str | None = None,
                 outcome: str = AUDIT_OK) -> int:
    """写一行 `audit`（spec-3 §7.2 的**九列** + `principal_id`），**不提交**。

    **`who` 是快照名、`principal_id` 才是可信的那一半**：`who` 由命令层从 session 取，**不是**
    自报的 `observed_by`（自报串换一个值就是「另一个人做的」）；账号被删时触发器把
    `principal_id` 置 NULL、把 `who` 留下。本函数因此**要求 `who` 非空**。
    **九列怎么填（命令层给什么就填什么，不猜）**：`at` 写入时刻（UTC ISO）；`cmd` 命令名
    （**不是**进程 argv）；`target_kind` / `target_src_id` 被操作的实体；`seq` 这次写完成后的
    **库 head**（没有语料提交的动作给 `None`）；`affected_rows` 实际变动行数（幂等未命中给
    `0`）；`note` 自报的补充（**不许**冒充 `who`）。
    `principal_id=None` 只有一格：**执行者账号在同一个命令里被删了**——不能写一个已不存在的
    id（外键 `ON DELETE SET NULL` 只在删除那一刻有效）。
    **边界**：`who` / `cmd` 不许含控制字符；`who` ≤ 128、`cmd` ≤ 64、`note` ≤ 4096 字；
    `affected_rows` / `seq` 是 `None` 或**非负整数**（`bool` 不收）。
    ⚠️ **本函数只 INSERT**：事务边界属于调用方。
    """
    who = _audit_text(who, what="audit.who（会话里的 principal.name 快照）",
                      maximum=AUDIT_WHO_MAX)
    cmd = _audit_text(cmd, what="audit.cmd（命令名）", maximum=AUDIT_CMD_MAX)
    if note is not None:
        note = _audit_text(note, what="audit.note", maximum=AUDIT_NOTE_MAX)
    for value, what in ((affected_rows, "audit.affected_rows"), (seq, "audit.seq")):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(
                f"{what} 必须是 None 或非负整数（bool 不收），收到 {value!r}")
    if outcome not in AUDIT_OUTCOMES:
        raise ValueError(
            f"audit.outcome 只有 {' / '.join(AUDIT_OUTCOMES)}，收到 {outcome!r}"
            "（它区分\"做成了\" / \"试过但失败\" / \"驳回或撤回\"，别用别的词）")
    pid = None if principal_id is None else _principal_id(principal_id)
    stamp = _now_text() if at is None else _audit_text(at, what="audit.at", maximum=64)
    cursor = conn.execute(
        "INSERT INTO audit(at, who, cmd, target_kind, target_src_id, seq, affected_rows, "
        "note, principal_id, outcome) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (stamp, who, cmd, target_kind, target_src_id, seq, affected_rows, note, pid,
         outcome))
    return int(cursor.lastrowid)


def read_audit(conn: sqlite3.Connection, *, limit: int,
               who: str | None = None, cmd_prefix: str | None = None,
               kind: str | None = None) -> tuple[list[sqlite3.Row], int]:
    """读 `audit`（**最新在前**）；返回 `(这一页的行, 命中的总行数)`。**纯读、不提交**。

    `--who` 是 `who = ?` 的**等值**匹配，比的是**快照名**：账号被删之后照样查得到它干过
    什么，**不许 join `principal` 取名字**（那样这些行会消失或名字变空）。`--cmd` 是**前缀**，
    用 `substr(cmd, 1, length(?)) = ?` 而不是 `LIKE` 拼通配符：`LIKE` 会把输入里的 `%` / `_`
    当**通配符**（`--cmd mm-%` 会匹配全部）。`--kind` 是 `target_kind = ?`；排序 `id DESC`。
    **`limit` 的形状是承重的**：`LIMIT ?` **无条件拼上**，`limit=0` 落到 `LIMIT 0` ⇒ 一行都
    不返回（「只数不列」）；写成 `if limit:` 就等于把 `0` 当「不限」。总行数用**同一条
    WHERE** 的 `COUNT(*)` 单独查：`LIMIT` 会截断，`len(rows)` 不是总数。
    ⚠️ `audit` 除主键 `id` 外没有索引 ⇒ 这三个过滤是全表扫（课程规模可接受）。
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError(f"read_audit 的 limit 必须是 ≥0 的整数（bool 不收）：收到 {limit!r}")
    where: list[str] = []
    params: list[object] = []
    if who is not None:
        where.append("who = ?")
        params.append(str(who))
    if cmd_prefix is not None:
        where.append("substr(cmd, 1, length(?)) = ?")
        params.extend([str(cmd_prefix), str(cmd_prefix)])
    if kind is not None:
        where.append("target_kind = ?")
        params.append(str(kind))
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = int(conn.execute(f"SELECT COUNT(*) FROM audit{clause}", params).fetchone()[0])
    rows = conn.execute(
        "SELECT id, at, who, cmd, target_kind, target_src_id, seq, affected_rows, note, "
        "principal_deleted, outcome FROM audit"
        f"{clause} ORDER BY id DESC LIMIT ?",
        (*params, limit)).fetchall()
    return rows, total


def _session_labels(app_db: str | os.PathLike, ids: list[int], *,
                    conn: sqlite3.Connection | None = None) -> str:
    """把 principal id 列表写成 `alice / bob`（查不到名字就退回 `id=7`）。

    连接由调用方给就复用，否则自己开一个**只读**连接：消息要"可操作"，而
    "有 2 个有效 session（1 / 2）"对用户来说不如下一步该敲什么有用。
    """
    names: dict[int, str] = {}
    own = conn is None
    connection = None
    if own:
        try:
            connection = connect(app_db)
        except (ValueError, sqlite3.Error):
            connection = None
    else:
        connection = conn
    if connection is not None:
        try:
            names = {int(row[0]): str(row[1])
                     for row in connection.execute("SELECT id, name FROM principal")}
        except sqlite3.Error:
            names = {}
        finally:
            if own:
                connection.close()
    return " / ".join(names.get(pid, f"id={pid}") for pid in ids)


def current_session(app_db: str | os.PathLike, *, store: str | os.PathLike | None = None,
                    now: datetime | None = None,
                    conn: sqlite3.Connection | None = None) -> Session:
    """命令层的**身份解析**（D-49）：恰好一个**有效** session 才是当前身份。

    四种结局，**码相同（3）、文案不同**（用户要做的事不同）：没有文件 ⇒ 「还没有登录」；
    全过期 ⇒ 含 `session expired`；多个有效 ⇒ **列名字 + 指向 `mm-logout --principal`**、
    **绝不猜**（猜最近登录者 = 让 alice 的命令按 bob 的身份执行，那是越权不是便利）；
    恰好一个 ⇒ 就是它。
    ⚠️ **跳过过期项**：过期的**不参与**身份解析、也**不参与** `store` 校验（`continue` 在
    store 检查之前）。这与登录时的 `require_same_store` **故意不同**（那边含过期也算绑定）：
    身份只认有效凭据，而「这个 app.db 绑过哪个库」是**历史事实**。两条口径各自对应一个
    用户动作，别互相抄。
    `store` 给了就顺带校验：绑定不符是这个 app.db 的问题，所以**先**在逐个读取时就抛。
    """
    ids = session_principals(app_db)
    if not ids:
        raise UsageError(
            f"还没有登录：{session_dir(app_db)} 下没有任何 session 文件"
            " —— 先跑 `mm-login <name>` 存下身份")
    valid: list[Session] = []
    for pid in ids:
        session, expired = _load_session(app_db, pid, now=now)
        if expired:
            continue                                # 过期项不参与身份解析，也不参与 store 校验
        if store is not None:
            current = store_id(store)
            if session.store_id != current:
                raise UsageError(_store_mismatch_message(
                    session.store_id, current,
                    principal=_session_labels(app_db, [pid], conn=conn),
                    current_store=store))
        valid.append(session)
    if not valid:
        raise UsageError(
            f"session expired：{session_dir(app_db)} 下的 {len(ids)} 个 session 都已过期"
            " —— 再跑一次 `mm-login <name>`")
    if len(valid) > 1:
        who = _session_labels(app_db, [session.principal_id for session in valid], conn=conn)
        raise UsageError(
            f"无法确定身份：当前有 {len(valid)} 个有效 session（{who}）；"
            f"`--principal` 可填其中之一（名字）：{who}；"
            "请先 `mm-logout --principal <name>` 退出其中一个再继续")
    return valid[0]


def require_same_store(app_db: str | os.PathLike, store: str | os.PathLike, *,
                       conn: sqlite3.Connection | None = None) -> str:
    """登录时的**绑定检查**：这个 app.db 已经绑到别的 store ⇒ `UsageError`（3）。

    ⚠️ **它只检查、不写任何东西**（调用方必须在写新 session 之前调它）：被拒的登录不能留下
    半份状态——不新增 session 文件，也不碰已有的文件一个字节。**过期也算绑定**：
    `workspace.store_id` / `request` 行里记的还是那个 store，「过期了就可以换库」会让那些行
    静默指向新库。返回**当前**的 `store_id`。
    ⚠️ **与 `current_session` 的上报口径故意不同，别把两处「统一」掉**（那边跳过过期项，
    因为身份只认有效凭据）；两处各有可红用例。
    ⚠️ **已知边界（D-49）**：它与调用方的 `write_session` 合起来是 **check-then-act**——两个
    进程同时用不同 `--store` 登录可能各写一份，盘上于是出现两份绑不同 `store_id` 的凭据。
    不加大范围锁（多进程并发登录在「明确不做」里），后果是**失败关闭**：之后任何 `mm-login`
    与任何带 `--store` 的身份解析都被拒（3），清理靠逐个 `mm-logout --principal`。
    """
    current = store_id(store)
    for pid in session_principals(app_db):
        session, _expired = _load_session(app_db, pid)
        if session.store_id != current:
            raise UsageError(_store_mismatch_message(
                session.store_id, current,
                principal=_session_labels(app_db, [pid], conn=conn),
                current_store=store))
    return current


# ------------------------------------------------------------------ 口令校验（登录）


def authenticate(conn: sqlite3.Connection, name: str, password: str) -> int:
    """`mm-login <name>` 的核心：**账号存在 + 口令对**，返回 `principal.id`。

    账号不存在与口令不对**分开说**（"没有这个账号：bob" / "口令不对：alice"）：
    合成一句"账号或口令不对"在课程 demo 里没有任何安全收益，却让打错名字的人
    去怀疑自己的口令。两者都是 `UsageError`（3）——要用户改命令/重新输入，重试无用。
    """
    account = _account_name(name)
    require_password(password, hint="用 --password，或环境变量 SENTIDB_PASSWORD")
    row = conn.execute(
        "SELECT id, pwd_hash, salt, status FROM principal WHERE name = ?",
        (account,)).fetchone()
    if row is None:
        raise UsageError(
            f"没有这个账号：{account}（第一次用先 `mm-account --init {account}` 引导）")
    if not verify_password(str(row[1]), str(row[2]), password):
        raise UsageError(f"口令不对：{account}（口令由 admin 用 "
                         f"`mm-account --passwd {account}` 改；改完旧凭据一律失效）")
    # N-10：停用的账号**登录这一步就拒**（不是"登录进来再拒命令"）：口令对了也不开门，
    # 否则用户会拿到一个"什么都不能做"的凭据，比直接说"账号停用"更让人困惑。
    if str(row[3]) == PRINCIPAL_DISABLED:
        raise UsageError(
            f"账号已停用：{account}（status=disabled）。口令正确也不开门；"
            f"要恢复请 admin 用 `mm-account --enable {account}`")
    return int(row[0])


def _checked_principal_id(value: int) -> int:
    """`_principal_id` 的**命令层**包装：非法 id 在这里是**用法错误（3）**。

    `_principal_id` 抛 `ValueError`（数据层校验）；而 `--principal 0` 是用户敲错了一个参数，
    按码表该落 3，不是 1。两处收口只此一份，免得每条 `mm-*` 都要记得再写一遍。
    """
    try:
        return _principal_id(value)
    except ValueError as exc:
        raise UsageError(f"--principal 不合法：{exc}") from None


def resolve_principal(conn: sqlite3.Connection, value: str | int) -> int:
    """`--principal` 的**唯一**解析：数字按 **id**、其余按**名字**查表。

    id 那条路必须走 `_principal_id` 的校验（拒 `bool` / `float` / 负数 / 0，不 `int()` 强转）：
    `True` → 1、`1.9` → 1 会把「传错了」静默算成另一个真实账号，而这个值决定删谁的凭据。
    **非法值一律 `UsageError`（3）**（`_checked_principal_id` 就是这条收口）。
    """
    if isinstance(value, bool) or isinstance(value, float) or not isinstance(value, (int, str)):
        raise UsageError(
            f"--principal 必须是 principal 名字（str）或正整数 id（int）：收到 {value!r}")
    if isinstance(value, int):
        return _existing_principal_id(conn, _checked_principal_id(value))
    text = (value or "").strip()
    if not text:
        raise UsageError("--principal 不能为空：给 principal 名字或 id")
    if text.isascii() and text.isdigit():
        return _existing_principal_id(conn, _checked_principal_id(int(text)))
    row = conn.execute("SELECT id FROM principal WHERE name = ?", (text,)).fetchone()
    if row is None:
        raise UsageError(f"没有这个账号：{text}（--principal 收 principal 名字或 id）")
    return int(row[0])


def _existing_principal_id(conn: sqlite3.Connection, principal_id: int) -> int:
    """`--principal` 的**数字**路径：类型对了还要**存在**——不存在 ⇒ `UsageError`（3）。

    ⚠️ 两条路径必须**行为一致**：名字那条一直查表，数字那条只校验类型的话调用方会拿到一个
    **不存在的 id**（`mm-account --remove 999` 曾在 `row` 的 name 上打出一段栈）。「命令写错
    了」与「这个账号不存在」都是**重试无用**的用法错误 ⇒ 3，文案要说清下一步。
    """
    row = conn.execute("SELECT 1 FROM principal WHERE id = ?", (principal_id,)).fetchone()
    if row is None:
        raise UsageError(
            f"没有这个账号：id={principal_id}（`--principal` 收 principal 名字或 id；"
            "`mm-account --list` 能列出真实存在的 id）")
    return principal_id


# ------------------------------------------------------------------ workspace


def _workspace_name(name: str) -> str:
    """工作区名的**唯一**校验：去空白后非空、不超长、无控制字符、**不是 `main`**。

    与 `_account_name` **不是同一份规则**，别把两处「统一」掉：那里禁纯数字是因为
    `--principal` 把数字优先当 id，而工作区**只按 `ws_id` 寻址**、名字只用于显示 ⇒ 叫
    `2026` 没问题；长度与控制字符那两条一样要管。
    ⚠️ **`main` 不能当名字**：它是主工作区的**哨兵**（而主工作区不入表），允许一个区叫
    `main` 之后 `--select main` 会让用户以为「选错了」——两种东西抢同一个写法，只能禁一个。
    """
    label = (name or "").strip()
    if not label:
        raise UsageError("工作区名不能为空")
    if label == WORKSPACE_MAIN_SENTINEL:
        raise UsageError(
            f"{WORKSPACE_MAIN_SENTINEL!r} 是主工作区的哨兵名（`--select "
            f"{WORKSPACE_MAIN_SENTINEL}` = 切回主工作区），不能用作工作区名——换一个名字")
    if len(label) > WORKSPACE_NAME_MAX:
        raise UsageError(
            f"工作区名太长：{len(label)} 个字符，上限 {WORKSPACE_NAME_MAX}"
            "（再长会把 `--list` 的表格撑破）")
    if any(ord(char) < 32 or ord(char) == 127 for char in label):
        raise UsageError(
            "工作区名不能含控制字符（换行 / 制表符等）：它们会把表格与日志一起撕开")
    return label


def new_workspace_id() -> str:
    """`ws_id = "ws_" + 8hex`（32 位随机；`WS_ID_HEX_CHARS` 为奇数时也不会少一位）。

    **不**用自增数、**不**用名字：名字允许跨 owner 重名，而 `ws_id` 是寻址的唯一依据。
    ⚠️ 字节数用 `(n + 1) // 2` 再按字符数截断：写成 `n // 2` 的话，把常量改成奇数就会
    **静默少一位**（形状断言跟着放宽，而 id 空间缩小一半）。
    """
    return WS_ID_PREFIX + secrets.token_hex((WS_ID_HEX_CHARS + 1) // 2)[:WS_ID_HEX_CHARS]


def workspace_row(conn: sqlite3.Connection, ws_id: str, *,
                  store_id: str | None = None) -> sqlite3.Row | None:
    """按 `ws_id` 查一行（`None` = 没有这个区 / 不属于这个 store）。

    **不按名字查**（名字允许跨 owner 重名）。`store_id` 给了就**只认那个库的区**：换库之后
    旧区不该再被读到，否则它的 `member` 行会拿去过滤**新库**的序号空间。
    """
    query = ("SELECT ws_id, name, visibility, created_at, owner, store_id "
             "FROM workspace WHERE ws_id = ?")
    params: list = [ws_id]
    if store_id is not None:
        query += " AND store_id = ?"
        params.append(store_id)
    return conn.execute(query, params).fetchone()


def require_workspace(conn: sqlite3.Connection, ws_id: str, *,
                      store_id: str | None = None) -> sqlite3.Row:
    """按 `ws_id` 取一行；没有（或不属于这个 store）⇒ `UsageError`（3）。"""
    row = workspace_row(conn, ws_id, store_id=store_id)
    if row is None:
        if store_id is not None:
            other = workspace_row(conn, ws_id)
            if other is not None:
                raise UsageError(
                    f"工作区 {ws_id} 属于另一个 store（它的 store_id={other['store_id']}，"
                    f"当前 --store 的 store_id={store_id}）：一个 app.db 只服务一个库，"
                    "换库之后旧区不再可寻址（`mm-workspace --list` 也不会列它）")
        hint = ""
        if str(ws_id).strip().lower() == WORKSPACE_MAIN_SENTINEL:
            hint = (f"（主工作区的哨兵只认**小写** `{WORKSPACE_MAIN_SENTINEL}`："
                    "`--select main` 是切回主工作区）")
        raise UsageError(
            f"没有这个工作区：{ws_id}{hint} —— 工作区**只按 ws_id 寻址**（名字只用于显示，"
            "两个 owner 可以有重名）；`mm-workspace --list` 能看到你能用的 ws_id")
    return row


def principal_role(conn: sqlite3.Connection, principal_id: int) -> str:
    """读一个 principal 的**当前**角色（不是 session 里的：降级要立刻生效）。"""
    pid = _principal_id(principal_id)
    row = conn.execute("SELECT role FROM principal WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise ValueError(f"没有这个账号：id={pid}（角色只能从 principal 表读）")
    return str(row["role"])


def require_workspace_owner(conn: sqlite3.Connection, ws_id: str, principal_id: int, *,
                            action: str, store_id: str | None = None) -> sqlite3.Row:
    """**仅 owner** 的动作（改名 / 共享 / 取消共享）：admin 也**不能替别人改内容**。

    `action` 只影响消息（"改名" / "共享"），判定只有一条：`workspace.owner == 当前 principal`。
    `store_id` 给了就只认当前库的区（与 `workspace_row` 同一条口径）。
    """
    row = require_workspace(conn, ws_id, store_id=store_id)
    pid = _principal_id(principal_id)
    if int(row["owner"]) != pid:
        owner = principal_name(conn, int(row["owner"])) or f"id={row['owner']}"
        raise UsageError(
            f"只有 owner 能{action}这个工作区：{ws_id} 的 owner 是 {owner}，"
            f"当前 principal 是 id={pid}（admin 也不能替别人改内容）")
    return row


def require_workspace_deletable(conn: sqlite3.Connection, ws_id: str, principal_id: int, *,
                                admin: bool, store_id: str | None = None) -> sqlite3.Row:
    """**删**工作区：owner 或 admin。`admin` 由调用方从 `principal.role` 现查后传入。

    与 `require_workspace_owner` 的差别只有这一格：admin **能删**别人的区，但**不能**
    改名/共享它（spec §3 的"admin 只能删，不能替别人改内容"）。
    """
    row = require_workspace(conn, ws_id, store_id=store_id)
    pid = _principal_id(principal_id)
    if admin or int(row["owner"]) == pid:
        return row
    owner = principal_name(conn, int(row["owner"])) or f"id={row['owner']}"
    raise UsageError(
        f"只有 owner（或 admin）能删这个工作区：{ws_id} 的 owner 是 {owner}，"
        f"当前 principal 是 id={pid}")


def require_workspace_readable(conn: sqlite3.Connection, ws_id: str, principal_id: int, *,
                               admin: bool, store_id: str | None = None) -> sqlite3.Row:
    """**读**一个区：自己的、`shared` 的、或 admin 全见。`private` 的别人的区 ⇒ 3。

    ⚠️ **这不是 P11b**（那条说的是查询语言 `IN workspace` 的「拒绝 vs 空集」，仍 BLOCKED）：
    这里拒绝的是**命令行的 `--workspace` 地址**——读不到的区要报错，**不是**返回空集，空集
    会让人以为「这个区是空的」。admin 全见那一格**只在这里**（`--list` 不列别人的 private），
    这是 spec §3 可见性口径的已知不对称。
    """
    row = require_workspace(conn, ws_id, store_id=store_id)
    pid = _principal_id(principal_id)
    if admin or int(row["owner"]) == pid:
        return row
    if str(row["visibility"]) == WORKSPACE_SHARED:
        return row
    owner = principal_name(conn, int(row["owner"])) or f"id={row['owner']}"
    raise UsageError(
        f"工作区 {ws_id} 是 {owner} 的 private 区，没有共享给你：别人只能读 "
        f"visibility='shared' 的区（`mm-workspace --list` 只看得到自己的区与共享给你的）")


def _duplicate_workspace_name(conn: sqlite3.Connection, owner: int, label: str,
                              store_id: str) -> None:
    """同一个 owner 已有同名区 ⇒ 抛 `UsageError`；没有就返回（不写、不提交）。

    **两种文案必须分开**：`UNIQUE (owner, name)` 是**全局**的，换库之后用旧库用过的名字仍然
    撞键，而「只认当前库」的读写口径又让那个区在 `--list` 里看不见 ⇒ 不点名「另一个 store」，
    用户只会反复换名字，永远不知道要换回哪个库处理。
    """
    duplicate = conn.execute(
        "SELECT store_id FROM workspace WHERE owner = ? AND name = ?",
        (owner, label)).fetchone()
    if duplicate is None:
        return
    if str(duplicate["store_id"]) != store_id:
        raise UsageError(
            f"名字 {label!r} 已被你在**另一个 store** 里用过"
            "（`(owner, name)` 的唯一键是全局的）：换回那个库改名/删除，或换一个名字")
    raise UsageError(
        f"你已经有一个叫 {label!r} 的工作区了：同一 owner 不能重名"
        "（换一个名字，或 `--rename` 现有的那个）")


# ---- 区级锚 `corpus_seq`（D-02）与「上次进入」（N-04）----
#
# **「迁没迁过」的唯一标记就是「列在不在」**：老库没有这两列，`migrate_workspace_columns`
# 一次补上并写成基线 ⇒ 幂等是**构造出来的**。不另设版本号 / `config` 标记 / 第三张表：
# 那三样都会让「迁没迁过」与「列在不在」变成两份可以互相矛盾的状态。`store_head` 由
# **调用方**传（`appdb` 不持有语料库）。


def workspace_pin_columns_missing(conn: sqlite3.Connection) -> bool:
    """这个库的 `workspace` 表还缺 M2a 的两列？（缺 ⇒ 是本版之前建的老库）

    表本身不存在（还没 `ensure_schema`）也算"不缺"：没有可迁的东西，也不该在这里建表。
    """
    columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(workspace)")}
    if not columns:
        return False
    return not {"corpus_seq", "last_entered_at"} <= columns


def migrate_workspace_columns(conn: sqlite3.Connection, *, store_head: int) -> list[str]:
    """老库补上 `corpus_seq` / `last_entered_at` 两列，返回**这次新加的**列名。**不提交**。

    **老区的 `corpus_seq` 初值取当前 head，不是 0**：0 会让它们永远「落后于全部」——一条也
    看不见，而库里明明有内容。`last_entered_at` 保持 `NULL`（「从来没有进过」）。
    **幂等**：按 `PRAGMA table_info` 逐列判，已有的列一个字节都不动，第二次调用返回 `[]`。
    """
    head = _nonnegative_seq(store_head, what="store_head")
    columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(workspace)")}
    if not columns:                                  # 表还没有：没有可迁的
        return []
    added: list[str] = []
    if "corpus_seq" not in columns:
        conn.execute("ALTER TABLE workspace ADD COLUMN corpus_seq INTEGER NOT NULL DEFAULT 0")
        added.append("corpus_seq")
    if "last_entered_at" not in columns:
        conn.execute("ALTER TABLE workspace ADD COLUMN last_entered_at TEXT")
        added.append("last_entered_at")
    if "corpus_seq" in added:
        # 老区一律钉到**当前 head**（`last_entered_at` 不补：没进过就是 NULL）。
        conn.execute("UPDATE workspace SET corpus_seq = ?", (head,))
    return added


def _nonnegative_seq(value: object, *, what: str) -> int:
    """把调用方给的提交号归一成"非负整数"；`bool` / 负数 / 非整数当场报错（不猜）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} 必须是整数提交号：收到 {value!r}")
    if value < 0:
        raise ValueError(f"{what} 不能为负：收到 {value}")
    return value


def workspace_corpus_seq(conn: sqlite3.Connection, ws_id: str) -> int:
    """这个区**钉在**哪个提交上（D-02 的区级锚）。没有这个区 ⇒ `UsageError`（3）。

    单独一个读口（不并进 `workspace_row` 的 SELECT）：那一条的列清单与 `store_id`
    过滤是寻址判据的锚点，加一列会动到它表达的意思。调用方要判归属时**先**过
    `require_workspace*`，本函数只按 `ws_id` 读一个整数。
    """
    row = conn.execute("SELECT corpus_seq FROM workspace WHERE ws_id = ?",
                       (str(ws_id),)).fetchone()
    if row is None:
        raise UsageError(
            f"没有这个工作区：{ws_id} —— `mm-workspace --list` 能看到你能用的 ws_id")
    return int(row["corpus_seq"])


def set_workspace_corpus_seq(conn: sqlite3.Connection, ws_id: str, seq: int, *,
                             store_id: str | None = None) -> int:
    """把区的 `corpus_seq` 推到 `seq`，返回**推之前**的值。**不提交**。

    **只许往前推**（`seq < 当前` ⇒ `ValueError`）：`--update` 是"推到当前 head"，
    不是"回拨到某一版"——回拨要靠 `AS OF` 读，不该改区的锚（否则"我上周看的数"
    会在下一次 `--list` 里无声地变掉）。`seq == 当前` 时**不写任何字节**（幂等）。
    """
    target = _nonnegative_seq(seq, what="corpus_seq")
    row = require_workspace(conn, ws_id, store_id=store_id)
    ws = str(row["ws_id"])
    before = workspace_corpus_seq(conn, ws)
    if target < before:
        raise ValueError(
            f"区 {ws} 的 corpus_seq 不能往回拨：当前 {before}，收到 {target}"
            "（D-02 的 update 只往前推；要看旧版请用 `AS OF`）")
    if target == before:
        return before
    conn.execute("UPDATE workspace SET corpus_seq = ? WHERE ws_id = ?", (target, ws))
    return before


def create_workspace(conn: sqlite3.Connection, owner: int, name: str, *,
                     store_id: str, store_head: int | None = None) -> str:
    """建一个**个人工作区**（`visibility` 恒为 `private`），返回 `ws_id`。**不提交**。

    `store_head` 是**建区那一刻**读到的语料 head，落成这个区的 `corpus_seq`（D-02：看得见
    建区之前入库的一切、看不见之后的）。`None` 只给**拿不到 head 的调用方**：落 0，语义是
    「还没钉住」，下一次带 `--store` 的命令会把它补成当时的 head。
    三条边界都在写之前判：**每人区数上限**从 `config` 读（写死会让「阈值生效」不可判）；
    **重名**先查再插（交给 `UNIQUE` 去撞，用户看到的是 `UNIQUE constraint failed`）；
    **`ws_id` 碰撞**兜成一句中文，而不是让 `IntegrityError` 穿出 `main()` 变成 traceback。
    ⚠️ **建完不切过去**：切不切是用户的下一步（`--select`）。
    """
    pid = _principal_id(owner)
    label = _workspace_name(name)
    limit = config_int(conn, CONFIG_WORKSPACE_MAX_PER_PRINCIPAL)
    # 只数**这个库**的区：换库之后旧区的 `store_id` 还在盘上，但它们已经不可寻址
    # （`workspace_row` / `list_workspaces` 都按当前 store_id 过滤），拿它们占名额
    # 会让"每人 ≤ 20 区"在新库上提前触发。
    used = count_workspaces(conn, pid, store_id=store_id)
    if used >= limit:
        raise UsageError(
            f"工作区数量已达上限：每人最多 {limit} 个（当前 {used} 个）——"
            f"阈值来自 `config` 的 {CONFIG_WORKSPACE_MAX_PER_PRINCIPAL}；"
            "先 `mm-workspace --delete` 掉一个再建")
    _duplicate_workspace_name(conn, pid, label, store_id)
    row = conn.execute("SELECT name FROM principal WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise UsageError(f"没有这个账号：id={pid}（工作区的 owner 必须是真实账号）")
    for _attempt in range(8):
        candidate = new_workspace_id()
        if conn.execute("SELECT 1 FROM workspace WHERE ws_id = ?", (candidate,)).fetchone():
            continue                                     # 碰撞：换一个
        try:
            conn.execute(
                "INSERT INTO workspace(ws_id, name, visibility, created_at, owner, store_id, "
                "corpus_seq) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (candidate, label, WORKSPACE_PRIVATE, _now_text(), pid, store_id,
                 0 if store_head is None else _nonnegative_seq(store_head,
                                                               what="store_head")))
        except sqlite3.IntegrityError as exc:
            message = str(exc)
            if "workspace.ws_id" in message:
                continue                                 # 并发的同 id 插入：换一个
            if "workspace.owner" in message or "UNIQUE" in message:
                # 竞态下预检之后才撞键：走与预检**同一份**文案（含"另一个 store"那一档）
                _duplicate_workspace_name(conn, pid, label, store_id)
                raise ValueError(f"建工作区失败：{message}") from None
            raise ValueError(f"建工作区失败：{message}") from None
        return candidate
    raise ValueError(
        "连续 8 次生成的 ws_id 都撞上了已有的区——随机源不对劲，先检查再重试")


def rename_workspace(conn: sqlite3.Connection, ws_id: str, name: str, *,
                     store_id: str | None = None) -> None:
    """改工作区名（**不提交**）。权限由调用方先过 `require_workspace_owner`。

    ⚠️ **重名预检跨库**：`UNIQUE (owner, name)` 是全局的，而「只认当前库」的读写口径让那个区
    在 `--list` 里看不见 ⇒ 撞到**别的 store** 的同名区时文案必须点名。
    """
    row = require_workspace(conn, ws_id, store_id=store_id)
    label = _workspace_name(name)
    conflict = conn.execute(
        "SELECT store_id FROM workspace WHERE owner = ? AND name = ? AND ws_id <> ?",
        (int(row["owner"]), label, str(row["ws_id"]))).fetchone()
    if conflict is not None:
        if str(conflict["store_id"]) != str(row["store_id"]):
            raise UsageError(
                f"名字 {label!r} 已被你在**另一个 store** 里用过"
                "（`(owner, name)` 的唯一键是全局的）：换回那个库改名/删除，或换一个名字")
        raise UsageError(f"这个 owner 已经有一个叫 {label!r} 的工作区了：同一 owner 不能重名")
    conn.execute("UPDATE workspace SET name = ? WHERE ws_id = ?", (label, str(row["ws_id"])))


def set_workspace_visibility(conn: sqlite3.Connection, ws_id: str, visibility: str, *,
                             store_id: str | None = None) -> str:
    """把 `visibility` 改成 `private` / `shared` 之一，返回**落库后的值**（不提交）。

    幂等：已经是目标值 ⇒ 一句 SQL 都不写（`--share` 连敲两次不是错误，第二次什么都不做）。
    """
    if visibility not in WORKSPACE_VISIBILITIES:
        raise ValueError(
            f"没有这种可见性：{visibility!r}（只有 {' / '.join(WORKSPACE_VISIBILITIES)}）")
    row = require_workspace(conn, ws_id, store_id=store_id)
    current = str(row["visibility"])
    if current == visibility:
        return current
    conn.execute("UPDATE workspace SET visibility = ? WHERE ws_id = ?",
                 (visibility, str(row["ws_id"])))
    return visibility


def delete_workspace(conn: sqlite3.Connection, ws_id: str, *,
                     store_id: str | None = None) -> None:
    """删一个区：只删 `member` / `workspace` / 相关 `current_workspace` 行，**不提交**。

    另外把指向它的未决申请置 `rejected`（与删账号同一份实现、同一句 note）：`request.ws_id`
    没有外键，区没了那些行就成了悬空引用，而且仍占着 `request_open` 的部分唯一键 ⇒ 申请人
    **再也申请不了同一个 key**。**语料零字节变动**：这个函数只碰 `app.db`。
    """
    row = require_workspace(conn, ws_id, store_id=store_id)
    target = str(row["ws_id"])
    _reject_open_requests_for(conn, [target], note=WORKSPACE_DELETED_NOTE)
    _delete_workspace_rows(conn, [target])


def list_workspaces(conn: sqlite3.Connection, principal_id: int, *,
                    store_id: str | None = None) -> list[sqlite3.Row]:
    """**能看到的区**：自己的（任何可见性）+ `shared` 给自己的。别人的 `private` 不出现。

    主工作区**不在这里**：它不入表（`ws_id IS NULL`），由调用方合成一行。
    `store_id` 给了就只列**当前库**的区：换库之后旧区的 `member` 行不该再拿来过滤新库。
    """
    pid = _principal_id(principal_id)
    if store_id is None:
        return conn.execute(
            "SELECT ws_id, name, visibility, created_at, owner, store_id FROM workspace "
            "WHERE owner = ? OR visibility = ? ORDER BY created_at, ws_id",
            (pid, WORKSPACE_SHARED)).fetchall()
    return conn.execute(
        "SELECT ws_id, name, visibility, created_at, owner, store_id FROM workspace "
        "WHERE (owner = ? OR visibility = ?) AND store_id = ? ORDER BY created_at, ws_id",
        (pid, WORKSPACE_SHARED, store_id)).fetchall()


def list_all_workspaces(conn: sqlite3.Connection, *, store_id: str) -> list[sqlite3.Row]:
    """**当前库的全部工作区**（所有 owner、所有可见性）——`mm-workspace --all` 的读口。

    与 `list_workspaces` **故意是两个函数**：那个是 **P11a** 的唯一载体（别人的 `private` 不
    出现在 `--list` 里），合成一个带 `admin` 开关的函数之后，两条命令的可见性差别就只剩
    「调用点传了什么」。
    `store_id` **必填、没有默认值**：给默认值会让「漏传」变成「列出全部库」。
    读出来的 `owner` 是 `principal.id`，**名字由调用方取**：`INNER JOIN` 会让已删账号遗留的
    区消失，而「看得见才能处置」正是这条命令存在的理由。
    """
    if not isinstance(store_id, str) or not store_id.strip():
        raise ValueError(f"list_all_workspaces 的 store_id 必须是非空字符串：收到 {store_id!r}")
    return conn.execute(
        "SELECT ws_id, name, visibility, created_at, owner, store_id FROM workspace "
        "WHERE store_id = ? ORDER BY created_at, ws_id", (store_id,)).fetchall()


def count_workspaces(conn: sqlite3.Connection, principal_id: int, *,
                     store_id: str | None = None) -> int:
    """某人**拥有**的区数（"每人 ≤ N 区"那条上限的读数；`store_id` 给了就只数那个库）。"""
    pid = _principal_id(principal_id)
    if store_id is None:
        return int(conn.execute(
            "SELECT COUNT(*) FROM workspace WHERE owner = ?", (pid,)).fetchone()[0])
    return int(conn.execute(
        "SELECT COUNT(*) FROM workspace WHERE owner = ? AND store_id = ?",
        (pid, store_id)).fetchone()[0])


def current_workspace(conn: sqlite3.Connection, principal_id: int) -> str | None:
    """当前工作区：`None` = **主工作区**（含"一行都没有"这一格）。

    优先级由调用方按 spec §3.4 排：命令行 `--workspace`（覆盖、**不改表**）→ 这里 →
    `ws_id IS NULL` / 没有行 ⇒ 主工作区（**不是** `UsageError`）。
    """
    pid = _principal_id(principal_id)
    row = conn.execute(
        "SELECT ws_id FROM current_workspace WHERE principal = ?", (pid,)).fetchone()
    if row is None or row[0] is None:
        return None
    return str(row[0])


def set_current_workspace(conn: sqlite3.Connection, principal_id: int,
                          ws_id: str | None, *, store_id: str | None = None) -> None:
    """写当前工作区指针（`None` = 主工作区，落成 `ws_id IS NULL`）。**不提交**。

    第一次 `--select` 是 INSERT、之后是 UPDATE（`principal` 是主键，UPSERT 一句话收两格）。
    目标必须是**存在的、属于当前库的区**：写一个不存在的 `ws_id` 会让之后每条命令都拿到
    悬空指针，写另一个库的区会让它的 `member` 行去过滤新库。
    """
    pid = _principal_id(principal_id)
    target = None if ws_id is None else str(ws_id).strip()
    if target is not None:
        require_workspace(conn, target, store_id=store_id)
        # N-04「上次进入」：切当前区**就是**"进入"这个区，所以写点在这里（不是 `--list`：
        # 列一张表不等于进去过）。`--select main` 没有区可记（主工作区不入表）。
        conn.execute("UPDATE workspace SET last_entered_at = ? WHERE ws_id = ?",
                     (_now_text(), target))
    conn.execute(
        "INSERT INTO current_workspace(principal, ws_id) VALUES (?, ?) "
        "ON CONFLICT(principal) DO UPDATE SET ws_id = excluded.ws_id", (pid, target))


def resolve_workspace_target(conn: sqlite3.Connection, principal_id: int,
                             target: str | None, *, admin: bool,
                             store_id: str | None = None) -> str | None:
    """把命令行给的目标归一成 `ws_id` 或 `None`（主工作区）。

    `None`（没给）与 `main`（哨兵）都返回 `None`：主工作区**不是一个区**，它不入表。
    其余一律按 `ws_id` 查表；查不到 / 读不到 ⇒ `UsageError`（3）——**拒绝与空集必须分得开**。
    """
    if target is None:
        return None
    text = str(target).strip()
    if not text:
        raise UsageError(
            "工作区不能是空串：给 ws_id（`mm-workspace --list` 能看到），或 main = 主工作区")
    if text == WORKSPACE_MAIN_SENTINEL:
        return None
    if text.lower() == WORKSPACE_MAIN_SENTINEL:
        raise UsageError(
            f"主工作区的哨兵只认**小写** `{WORKSPACE_MAIN_SENTINEL}`：收到 {text!r}。"
            f"要切回主工作区请写 `{WORKSPACE_MAIN_SENTINEL}`")
    require_workspace_readable(conn, text, principal_id, admin=admin, store_id=store_id)
    return text


def workspace_members(conn: sqlite3.Connection, ws_id: str, *,
                      as_of: int | None = None) -> list[tuple[str, str, int]]:
    """该区的**活成员** `(kind, src_id, at_seq)`——折叠语义的**唯一实现**。

    `at_seq` 是这个 key **最后一条 `op=add` 行**的提交号（**是提交号，不是时间**）。
    算法照 spec §3.1：取该区的成员行，按 `(at_seq, m_id)` 升序，对每个 `(kind, src_id)`
    **保留最后一条 `op`**；`op=add` 即在集合里。
    `as_of`（M2b / D-02）：给了就**只认 `at_seq <= as_of` 的行**——**先按 `at_seq` 截，再
    折叠**，不是「折完之后再把新的扔掉」（后者在「某键在 as_of 之后被移出」时会把旧的 add
    留下）。`None` = 折叠全部行（「已写入状态」）。
    **为什么「全部行」与 `at_seq <= head` 是同一个集合**：生产写入口只有 `set_member`，它
    自己校验 `at_seq ≤ store_head` ⇒ 命令能产生的每一种状态里每一行都 `≤ head`（`D-57`）。
    手工 SQL 直插一行 `at_seq > head` 是夹具独有的状态——那时本函数给的是「**已写入状态**」。
    ⚠️ **不能写成「`op=add` 的行集合」**：跨 `at_seq` 的 add@8 + remove@9 两行并存，最后
    一条 op 是 remove ⇒ 它**不在**成员集里；按行取会把旧的 add 行算进来。同一个 `at_seq` 内
    add→remove 是**就地改 `op`**，所以那一格不会多算。
    `ORDER BY at_seq, m_id` 里承重的是 `at_seq`；`m_id` 只给同一 `at_seq` 内多行的稳定顺序。
    `workspace_member_keys` 是本函数的集合视图（`workspace_size` 再取 `len`）：折叠只在这里
    写一份，两份实现迟早只在某一侧被改对，症状是 `--list` 的规模与 `--members` 的条数对不上。
    **前置条件（调用方责任）**：`ws_id` **必须来自按当前 `store_id` 过滤过的查询**；本函数
    **不校验**归属——纯读加参数只会变成「签名里有、无人能违背」的装饰（`set_member` 是写
    入口，所以它收了 `store_id`）。
    """
    state: dict[tuple[str, str], tuple[str, int]] = {}
    if as_of is None:
        rows = conn.execute(
            "SELECT kind, src_id, op, at_seq FROM member WHERE ws_id = ? ORDER BY at_seq, m_id",
            (ws_id,))
    else:
        cutoff = _nonnegative_seq(as_of, what="as_of")
        rows = conn.execute(
            "SELECT kind, src_id, op, at_seq FROM member WHERE ws_id = ? AND at_seq <= ? "
            "ORDER BY at_seq, m_id", (ws_id, cutoff))
    for kind, src_id, op, at_seq in rows:
        state[(str(kind), str(src_id))] = (str(op), int(at_seq))   # 后写覆盖前写 = 最后一条 op
    members = [(kind, src_id, at_seq)
               for (kind, src_id), (op, at_seq) in state.items() if op == MEMBER_ADD]
    return sorted(members, key=lambda item: (item[2], item[0], item[1]))


def workspace_member_keys(conn: sqlite3.Connection, ws_id: str, *,
                          as_of: int | None = None) -> set[tuple[str, str]]:
    """该区的**成员集**（`(kind, src_id)`）——`workspace_members` 的**集合视图**。

    语义（折叠、`at_seq` 的取舍、`as_of` 的截断口径、**前置条件**：`ws_id` 必须来自按当前
    `store_id` 过滤过的查询）全部写在 `workspace_members` 的 docstring 里。**T-g 直接调用时
    必须先过 `require_workspace(conn, ws_id, store_id=...)`**。
    """
    return {(kind, src_id)
            for kind, src_id, _at_seq in workspace_members(conn, ws_id, as_of=as_of)}


def workspace_size(conn: sqlite3.Connection, ws_id: str, *,
                   as_of: int | None = None) -> int:
    """`--list` 的**规模** = 该区成员集里的 key 数（`workspace_member_keys` 的 `len`）。

    与成员集**同一份实现**（规模与过滤各读一个口径时，`--list` 会显示 1 而查询里 0 条，且
    两边都不报错）。不是 `COUNT(*)`：跨 `at_seq` 的 add@8 + remove@9 里有一行 `op=add`，但
    最后一条 op 是 remove ⇒ 它不在成员集里。**前置条件**同 `workspace_member_keys`。
    """
    return len(workspace_member_keys(conn, ws_id, as_of=as_of))


def _member_last_op(conn: sqlite3.Connection, ws_id: str, kind: str, src_id: str, *,
                    as_of: int) -> str | None:
    """`(ws, key)` 在 `as_of` 时刻的**最后一条 `op`**（没有行 ⇒ `None`）。

    `ORDER BY at_seq DESC, m_id DESC LIMIT 1` 就是 spec §3.1 那句"按 `(at_seq, m_id)`
    升序取最后一条"的取尾写法。同一个 `at_seq` 只有一行（`UNIQUE` 不含 `op`），所以
    `m_id` 不改变结果，只是把声明序写完整。
    """
    row = conn.execute(
        "SELECT op FROM member WHERE ws_id = ? AND kind = ? AND src_id = ? "
        "AND at_seq <= ? ORDER BY at_seq DESC, m_id DESC LIMIT 1",
        (ws_id, kind, src_id, int(as_of))).fetchone()
    return None if row is None else str(row[0])


def _member_check_seq(op: str, at_seq: int, store_head: int,
                      store_id: str) -> int:
    """**`at_seq ≤ 当前 head` 是强制，不是约定（D-57 的等价性靠它）**：`store_head` 是调用方
    在**同一次取景里**读到的语料 head。`at_seq` 比它大 ⇒ `ValueError`（调用方 bug）——只靠
    调用点自觉，那条等价性就不是不变式（教训：「注释说防了 ≠ 代码防了」）。T-g 若拿
    `request.seq` 当 `at_seq`，必须把**提交之后**读到的 head 一起传进来。"""
    if op not in MEMBER_OPS:
        raise ValueError(f"member.op 只有 {' / '.join(MEMBER_OPS)}，收到 {op!r}")
    seq = int(at_seq)
    if seq < 0:
        raise ValueError(f"at_seq 不能为负：收到 {at_seq}（它是库的 head）")
    head = int(store_head)
    if seq > head:
        raise ValueError(
            f"at_seq（{seq}）不能大于当前 head（{head}）：D-57 的『全部行 = at_seq ≤ head』"
            "要求没有一行超前于 head——调用方必须传**同一次取景里读到的那个 head**，"
            "不能是猜的、缓存的或上一次命令留下的")
    if not isinstance(store_id, str) or not store_id.strip():
        raise ValueError(
            f"store_id 必须是非空字符串（工作区按它判『属于哪个库』）：收到 {store_id!r}")
    return seq


def _member_check_quota(conn: sqlite3.Connection, target: str) -> None:
    """**每区 key 数上限**（`CONFIG_WORKSPACE_MAX_KEYS`，从 `config` 读）只在"把一个**还不是
    成员**的 key 加进来"时判：满员 ⇒ `UsageError`（3），一个字节都不写。已经满员的区里
    重复加**已有**成员不改规模，不该被拒。"""
    limit = config_int(conn, CONFIG_WORKSPACE_MAX_KEYS)
    used = workspace_size(conn, target)
    if used >= limit:
        raise UsageError(
            f"工作区 {target} 的成员已达上限：每区最多 {limit} 个 key（当前 {used} 个）"
            f"——阈值来自 `config` 的 {CONFIG_WORKSPACE_MAX_KEYS}；先移出一些 key 再加")


def _member_write_row(conn: sqlite3.Connection, target: str, kind: str,
                      text_id: str, op: str, seq: int) -> None:
    """**就地覆盖**：同一个 `at_seq` 上已经有行时走 `ON CONFLICT … DO UPDATE SET op`——
    `UNIQUE (ws_id, kind, src_id, at_seq)` **不含 `op`**，所以"同一个 head 内 移出→移回"
    是改这一行的 `op`，不是追加第二行（追加会撞唯一键、只能 `INSERT OR IGNORE`，于是
    命令报成功、成员却不在集合里）。"""
    hook = _before_member_write          # 只给判据用；生产路径恒 None
    if hook is not None:
        hook()
    conn.execute(
        "INSERT INTO member(ws_id, kind, src_id, op, at_seq) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(ws_id, kind, src_id, at_seq) DO UPDATE SET op = excluded.op",
        (target, kind, text_id, op, seq))
    if op == MEMBER_ADD:
        # D-02 第 3 条：`corpus_seq = max(corpus_seq, 新成员的入库 seq)`——抬上去之后**这个区
        # 才看得见它**，而且只抬到「能看见它」的位置。`op=remove` **不动**锚。
        conn.execute(
            "UPDATE workspace SET corpus_seq = MAX(corpus_seq, ?) WHERE ws_id = ?",
            (seq, target))


def set_member(conn: sqlite3.Connection, ws_id: str, kind: str, src_id: str, op: str, *,
               at_seq: int, store_head: int, store_id: str) -> bool:
    """把 `(ws, key)` 在 `at_seq` 这个 head 上的状态置成 `op`；返回**是否真的写了**。

    **作用域（D-56）**：`store_id` 必填，目标区必须属于这个库——这是「一个 app.db 只服务一
    个 store」在工作区**写侧**的唯一入口，T-g 复用本函数时**不能**绕开它。
    **不写的情况**（返回 `False`、一个字节都不落盘）：`at_seq ≤ 本次` 的最后一条 op **已经是
    目标态**（成员路径幂等）；`op=remove` 而这个 key **从没有过成员行**（没有状态可改）。
    **事务与并发**：`读 used → 判上限 → 写成员行` 必须在**同一个写事务**里。调用方没开事务
    时本函数自己 `BEGIN IMMEDIATE`（Python 的隐式事务按 `isolation_level`，autocommit 连接上
    不加锁的 check-then-act 会让两条并发的 `mm-ws-add` 双双写进去、超出上限几条）。
    ⚠️ **它自己不提交**：写成功时调用方**必须** `commit()`，否则 `close()` 回滚；「没写」的两
    档在本函数里 `rollback` 后返回 `False`。调用方**已经开着事务**时不再嵌套 `BEGIN`。
    ⚠️ **折叠口径与 `workspace_member_keys` 不同**：本函数按 `at_seq <= seq` 折叠（判的是
    **写入那一刻**的状态），那边按**全部行**折叠（D-57 的 `s`）；两者只在手工 SQL 直插
    `at_seq > head` 的夹具态下分叉，而本函数自己会拒那种写法。
    """
    seq = _member_check_seq(op, at_seq, store_head, store_id)
    target = str(require_workspace(conn, ws_id, store_id=store_id)["ws_id"])
    text_id = str(src_id)
    # 写锁先于判定：不加锁时两条并发调用会各自读到 `used == limit - 1`（见 docstring）。
    started = not conn.in_transaction
    if started:
        conn.execute("BEGIN IMMEDIATE")
    written = False
    try:
        last = _member_last_op(conn, target, kind, text_id, as_of=seq)
        if last == op:
            pass                                   # 幂等：最后一条 op 已是目标态
        elif op == MEMBER_REMOVE and last is None:
            pass                                   # 从没有过成员行：没有状态可改
        else:
            if op == MEMBER_ADD:
                _member_check_quota(conn, target)
            _member_write_row(conn, target, kind, text_id, op, seq)
            written = True
    except BaseException:
        if started:
            conn.rollback()
        raise
    if started and not written:
        conn.rollback()                            # 没写：别把写锁带到调用方那边
    return written


# ------------------------------------------------------------------ request


def request_row(conn: sqlite3.Connection, request_id: int, *,
                store_id: str | None = None) -> sqlite3.Row | None:
    """按 id 查一条申请（`None` = 没有 / 不属于这个 store）。

    申请**只按 id 寻址**：同一个 key 可以有多条历史（`cancelled` / `rejected` / `done`
    都放行），按 key 查会有一个"取哪条"的问题；id 没有。
    `store_id` 给了就只认当前库的申请（与 `workspace_row` 同一条作用域口径）。
    """
    sql = (f"SELECT {REQUEST_COLUMNS} FROM request WHERE id = ?")
    values: list = [int(request_id)]
    if store_id is not None:
        sql += " AND store_id = ?"
        values.append(store_id)
    return conn.execute(sql, values).fetchone()


def require_request(conn: sqlite3.Connection, request_id: int, *,
                   store_id: str | None = None) -> sqlite3.Row:
    """按 id 取一条申请；没有（或不属于这个 store）⇒ `UsageError`（3）。"""
    row = request_row(conn, request_id, store_id=store_id)
    if row is None:
        raise UsageError(
            f"没有这条申请：id={request_id} —— 申请按 id 寻址，`mm-request --list` / "
            "`--mine` 能看到 id；只认当前 store 的申请（`--store` 换了，旧申请不可寻址）")
    return row


def open_request(conn: sqlite3.Connection, *, store_id: str, requested_by: int,
                 kind: str, src_id: str) -> sqlite3.Row | None:
    """`(store_id, requested_by, kind, src_id)` 上**未结**的那一条（没有 ⇒ `None`）。

    "未结"就是 `request_open` 部分唯一索引覆盖的两档（`REQUEST_OPEN_STATES`）：这条查询
    与索引是**同一个集合**，否则"查重时看不见、插入时撞唯一键"会变成一次无消息的失败。
    **不看 `at_seq` / `seq`**（spec §6.2："申请路径幂等，不看 at_seq"）。
    """
    states = ",".join("?" * len(REQUEST_OPEN_STATES))
    return conn.execute(
        f"SELECT {REQUEST_COLUMNS} FROM request WHERE store_id = ? AND requested_by = ? "
        "AND kind = ? AND src_id = ? "
        f"AND state IN ({states})",
        (store_id, _principal_id(requested_by), str(kind), str(src_id),
         *REQUEST_OPEN_STATES)).fetchone()


def create_request(conn: sqlite3.Connection, *, requested_by: int, ws_id: str,
                   kind: str, src_id: str, task_key: str, store_id: str,
                   day: str, title: str | None = None) -> tuple[sqlite3.Row, bool]:
    """流程 B：**查重 → 配额判定 → 扣一次命令配额 → 写 `request(pending)`**；返回
    `(行, 是否新建)`。

    顺序是 spec §6.2 钉死的，三步都不能换：**查重先于配额判定**（同一个 key 第二次申请要
    返回**同一** `request_id` 且**不报配额不足**）；**配额判定先于扣账**（`require_command_quota`
    只看「已用」，先扣后判会让「被拒的那一次」也记一次命令）；**扣配额与写申请同一个事务**
    （分开落会留下「扣了钱没立项」或「立了项没扣钱」的半完成状态，`_after_charge` 就是证明
    它的注入点）。调用方没开事务时本函数自己 `BEGIN IMMEDIATE`；**它自己不提交**。
    `task_key` 必须由调用方算好（`corpus.make_task_key`）：没有它，`answer` 这类实体变不出可
    抓的 URL。命中已有申请时**一个字节都不写**，调用方必须把返回行的 `state` 打出来。
    **额度耗尽 ⇒ `UsageError`（3）**，消息模板见 `QUOTA_EXHAUSTED_MESSAGE`。
    """
    pid = _principal_id(requested_by)
    text_ws = str(ws_id)
    text_kind = str(kind)
    text_id = str(src_id)
    # 写入口自己也校验目标区属于这个库：调用方（`mm-ws-add`）已经做过 owner 判定，
    # 但"申请落在一个不存在/别的库的 ws_id 上"是一种悬空引用，不该靠调用方自觉。
    require_workspace(conn, text_ws, store_id=store_id)
    existing = open_request(conn, store_id=store_id, requested_by=pid,
                            kind=text_kind, src_id=text_id)
    if existing is not None:
        return existing, False
    hook = _before_request_insert          # 只给判据用；生产路径恒 None
    if hook is not None:
        hook()
    started = not conn.in_transaction
    if started:
        conn.execute("BEGIN IMMEDIATE")
    created = False
    try:
        existing = open_request(conn, store_id=store_id, requested_by=pid,
                                kind=text_kind, src_id=text_id)
        if existing is not None:
            row = existing                     # 另一个写者先到了：同一条，不重复扣
        else:
            # 唯一拒绝点（T-i）：撞上日/月额度 ⇒ UsageError。**排在查重之后**（上面两条
            # `open_request` 都是查重），所以幂等命中不会被"配额不足"顶掉。
            require_command_quota(conn, pid, day)
            _charge_command(conn, pid, day)    # 只记账、不判阈值（阈值在上一行）
            hook = _after_charge               # 只给判据用；生产路径恒 None
            if hook is not None:
                hook()
            cursor = conn.execute(
                "INSERT INTO request(requested_by, ws_id, kind, src_id, task_key, "
                "state, requested_at, store_id, title) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, text_ws, text_kind, text_id, str(task_key), REQUEST_PENDING,
                 _now_text(), store_id, None if title is None else str(title)))
            row = request_row(conn, int(cursor.lastrowid), store_id=store_id)
            created = True
            assert row is not None
    except BaseException:
        if started:
            conn.rollback()
        raise
    if started and not created:
        conn.rollback()                        # 没写：别把写锁带到调用方那边
    return row, created


def list_requests(conn: sqlite3.Connection, *, store_id: str,
                  requested_by: int | None = None) -> list[sqlite3.Row]:
    """当前库的申请（给了 `requested_by` 就只看这个人的），按 id 升序。"""
    query = (f"SELECT {REQUEST_COLUMNS} FROM request WHERE store_id = ?")
    params: list = [store_id]
    if requested_by is not None:
        query += " AND requested_by = ?"
        params.append(_principal_id(requested_by))
    query += " ORDER BY id"
    return list(conn.execute(query, params))


#: `set_request` 的"这一列不动"哨兵：`None` 表示**置空**（两个意思必须分得开）。
_KEEP = object()


def set_request(conn: sqlite3.Connection, request_id: int, *, state: str,
                decided_by: object = _KEEP, decided_at: object = _KEEP,
                seq: object = _KEEP, note: object = _KEEP) -> None:
    """`request` 状态的**唯一 UPDATE 语句**（不提交；事务边界属于调用方）。

    `_KEEP` 与 `None` 是两件事：前者"这一列不许动"，后者"把它置空"（`seq` 保持 NULL
    是"主库已有 ⇒ 直接加入"那一条的可观察结果）。写成 `if value:` 会把"置空"与"不动"
    混成一件事，而流程 C 的两条子路径差的就是这一格。
    """
    if state not in REQUEST_STATES:
        raise ValueError(f"request.state 只有 {' / '.join(REQUEST_STATES)}，收到 {state!r}")
    assignments = ["state = ?"]
    params: list = [state]
    for column, value in (("decided_by", decided_by), ("decided_at", decided_at),
                          ("seq", seq), ("note", note)):
        if value is _KEEP:
            continue
        assignments.append(f"{column} = ?")
        params.append(value)
    params.append(int(request_id))
    conn.execute(f"UPDATE request SET {', '.join(assignments)} WHERE id = ?", params)


def approve_request(conn: sqlite3.Connection, request_id: int, admin_id: int) -> None:
    """记 `approved` 这个**可续跑中间态**（抓取入库之前落，崩了重入能接着做）。"""
    set_request(conn, request_id, state=REQUEST_APPROVED,
                decided_by=_principal_id(admin_id), decided_at=_now_text())


def finish_request(conn: sqlite3.Connection, request_id: int, admin_id: int, *,
                   seq: int | None) -> None:
    """流程 C 的最后一步：`done` + `seq`。

    `seq=None` 是"主库已有 ⇒ 直接加入"那一条：**没有为它提交过语料**，所以这一列必须
    落成 NULL（不是 0、不是申请时的 head——那是另一条路径的数）。
    """
    set_request(conn, request_id, state=REQUEST_DONE, decided_by=_principal_id(admin_id),
                decided_at=_now_text(),
                seq=None if seq is None else int(seq), note=None)


def fail_request(conn: sqlite3.Connection, request_id: int, admin_id: int, *,
                 note: str) -> None:
    """流程 C 失败：`failed` + `note`（语料要么没写、要么已按"可续跑"的 `approved` 落过）。"""
    set_request(conn, request_id, state=REQUEST_FAILED, decided_by=_principal_id(admin_id),
                decided_at=_now_text(), note=str(note))


def reject_request(conn: sqlite3.Connection, request_id: int, admin_id: int, *,
                   note: str | None = None) -> None:
    """admin 拒绝：`rejected` + 审批人与时间（`note` 可为 None）。**不退配额**。

    配额在转申请那一刻已经扣过（spec §9：`used_cmds` 记申请日）；拒绝是审批结果、
    不是"这次申请没发生"——`--cancel` 同样不退（spec §7 明写），两条终结态保持一致。
    """
    set_request(conn, request_id, state=REQUEST_REJECTED,
                decided_by=_principal_id(admin_id), decided_at=_now_text(), note=note)


def cancel_request(conn: sqlite3.Connection, request_id: int) -> None:
    """申请人撤回：`cancelled`（放行 `request_open`，同一 key 可重新申请）。**不退配额**。"""
    set_request(conn, request_id, state=REQUEST_CANCELLED)


def _reject_open_requests_for(conn: sqlite3.Connection, ws_ids: list[str], *,
                              note: str) -> None:
    """把指向这些区的**未决**申请置 `rejected`（`pending` / `approved` 都算未决）。

    `decided_by` / `decided_at` **同时置 NULL**：这个 `rejected` 不是任何人做的决定
    （是区消失了），留着审批人就是一条新的悬空引用。`note` 为空/NULL 时不加前导分隔符。
    """
    if not ws_ids:
        return
    marks = ",".join("?" * len(ws_ids))
    states = ",".join("?" * len(REQUEST_OPEN_STATES))
    conn.execute(
        "UPDATE request SET state = 'rejected', decided_by = NULL, decided_at = NULL, "
        "note = CASE WHEN note IS NULL OR note = '' THEN ? ELSE note || '；' || ? END "
        f"WHERE state IN ({states}) AND ws_id IN ({marks})",
        [note, note, *REQUEST_OPEN_STATES, *ws_ids])


def _delete_workspace_rows(conn: sqlite3.Connection, ws_ids: list[str]) -> None:
    """只删这三处：`member` / `current_workspace`（指向它的行，**谁的都删**）/ `workspace`。

    **不删 `request`**：那是「谁申请过」的历史（删 `request` 只在删账号时做，因为账号本身
    没了）；删区的历史由 `_reject_open_requests_for` 收口。
    ⚠️ **`current_workspace` 那一句是「删区/删账号」共用的，会动到【别人】的指针**——这是
    **用户可见的行为变化**：别人的指针原本会留下成悬空引用（下次查询报 3），现在被清掉 ⇒
    受影响的用户从「报 3」变成「静默回主工作区（全库）」，而他不会收到任何提示。方向是修好
    悬空引用，代价是「取景被重置」从**报错**变成**静默**——如实登记的代价，不是「没发现」。
    """
    if not ws_ids:
        return
    marks = ",".join("?" * len(ws_ids))
    conn.execute(f"DELETE FROM member WHERE ws_id IN ({marks})", list(ws_ids))
    conn.execute(f"DELETE FROM current_workspace WHERE ws_id IN ({marks})", list(ws_ids))
    conn.execute(f"DELETE FROM workspace WHERE ws_id IN ({marks})", list(ws_ids))


# ------------------------------------------------------------------ 删账号


def _connected_db_path(conn: sqlite3.Connection) -> Path | None:
    """这个连接打开的**文件**路径（`:memory:` 时是 `None`）。"""
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            raw = row[2]
            return Path(raw) if raw else None
    return None


def _purge_principal(conn: sqlite3.Connection, principal_id: int) -> None:
    """删账号：**状态全删，历史全留**。调用方（`mm-account --remove`）在鉴权那一批。

    删什么：`workspace` / `member`（只限他拥有的区）/ `current_workspace` / `request`（他发起
    的）/ `principal` 那一行 / 他的 session 文件；另外把**别人发起的、指向这些区的未决申请**
    置 `rejected`。留什么：`audit` 行（「主体已删」由触发器置位，任何删除路径都成立）、
    `quota` 历史账。「这个人干过什么」不能因为他被删就消失。
    ⚠️ **别人的未决申请必须一起收掉**：`request.ws_id` 没有外键，区被删之后那些行是悬空引用，
    而且仍占着 `request_open` 的部分唯一键 ⇒ 申请人**再也申请不了同一个 key**。
    ⚠️ **也会清掉【别人】指向这些区的 `current_workspace` 指针**（与删区共用
    `_delete_workspace_rows`）⇒ 那些用户的下一次查询从「报 3」变成「静默回主工作区」。
    ⚠️ **它是全局动作**：删的是这个账号在**所有 store** 里的区，**不受当前 `store_id` 限制**
    ——这是「所有读写口按当前库过滤」的**唯一例外**（否则换回旧库时那些区会指向不存在的 owner）。
    ⚠️ **它是一个显式事务**（`BEGIN IMMEDIATE` … `commit`），**不依赖**连接的
    `isolation_level`：隐式事务在 autocommit 连接上等于没有，`with conn:` 会变成每条语句各自
    提交 ⇒ 中途失败就留下**半删**的账号。**前置条件：调用方没有未结事务。**
    **session 文件先删、DB 后提交**：倒过来的话 `unlink` 抛错时 DB 已提交 ⇒「账号没了、凭据
    还在」；按这个顺序最坏是「凭据没了、账号还在」（重新登录即可）。
    """
    pid = _principal_id(principal_id)
    row = conn.execute("SELECT name FROM principal WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise ValueError(f"没有这个账号：id={pid}（删一个不存在的账号不该静默成功）")
    db_path = _connected_db_path(conn)
    session = session_path(db_path, pid) if db_path is not None else None

    conn.execute("BEGIN IMMEDIATE")
    try:
        # 顺序是承重的：先收掉指向这些区的**别人的**未决申请，再删区（反过来就找不到
        # 「这些区」了）。收口与「删区」是**同一份实现**，别在别处再写一份 SQL。
        owned = [str(row[0]) for row in conn.execute(
            "SELECT ws_id FROM workspace WHERE owner = ?", (pid,))]
        _reject_open_requests_for(conn, owned, note=WORKSPACE_DELETED_NOTE)
        _delete_workspace_rows(conn, owned)
        conn.execute("DELETE FROM request WHERE requested_by = ?", (pid,))
        conn.execute("DELETE FROM current_workspace WHERE principal = ?", (pid,))
        # audit 的「主体已删」由 SCHEMA 里的 BEFORE DELETE 触发器置位，这里不必再写一份。
        conn.execute("DELETE FROM principal WHERE id = ?", (pid,))
        if session is not None and session.exists():
            session.unlink()                    # 先删凭据，再提交（见 docstring）
        conn.commit()
    except sqlite3.DatabaseError as exc:
        conn.rollback()
        raise ValueError(f"删账号失败（已回滚，账号与数据都没动）：{exc}") from None
    except BaseException:
        conn.rollback()
        raise
