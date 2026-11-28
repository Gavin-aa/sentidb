# spec-4：工作区 = cohort

- 日期：2026-10-24（v2：`mseq` 撤销，改为"成员写入时的 head"单一时钟）
- 状态：**spec**
- 上位：`2026-10-24-sentidb-charter.md`（下称 charter）
- 本 spec **拥有**：成员集与三张派生掩码、`Scope` / `ReadContext`、与 `AS OF` 的合成、`cohort` / `dataset_version`、`annotation` sidecar（**只写条款**）、抽样框与可推断域、demo 九步
- 本 spec **不拥有**：`seq` 与墓碑（spec-1）、`verify`（spec-2）、命令语法（spec-3）、`observation` 四态与导出（spec-6）

---

## 0 定什么

**"一个人看到的世界"**：读路径除了"哪个时刻"，还有"哪一组实体"。这一篇把后者定成**可存、可算、可复现**的对象。

**不回答**：谁能看（权限，spec-3 §8 已声明是外围约定）。

---

## 1 工作区 = cohort

| 工作区要什么 | cohort 要什么 | 同一个东西 |
|---|---|---|
| 隔离 | 子集 | 成员集 |
| "随时映射" | 可重算 | 掩码（按投影派生） |
| 删工作区不动总库 | 不动事实层 | 只删成员行 |

**⇒ 工作区 = cohort 的 UI**（charter §1.2 取舍规则下它唯一的合规形态）。

---

## 2 成员集与三张掩码

### 2.1 真值是"一组 `EntityKey`"

**冲突**：早期设计说"工作区 = 一个位图，坐标是 node 号"。**错**——两套坐标**交集为空**：

| 投影 | 坐标 | 上界 | 今天 |
|---|---|---|---|
| 向量 | `vectors.ids` 的已提交行序 | **82,719** | 全是 5 个内容 kind，**user 为 0** |
| 图 | `node` 号 | `nodes_next = 101,990` | **全是 user** |
| 关系 | 每 kind 的 `row_id` | 该 kind 行数 | **6 个有行段的 kind**（不含 `follow`，见 spec-1 §3.2 ②b） |

用 node 位图**表达不出"只看这几条回答"**；拿它去掩 82,719 行的 `scores` ⇒ `IndexError` 或**静默错位**。

### 2.2 掩码按投影派生（**dtype 必须写明，否则判据算不出来**）

| 投影 | 怎么建 | dtype | 长度 | 大小 |
|---|---|---|---|---|
| 向量 | `key → vector_row` 反查（`vectors.ids` 本来就有） | **`np.uint8`，`np.packbits` 打包** | **运行时取 `ceil(上界 / 8)`，上界 = `len(_committed_vector_ids())`（只算**已提交**行，不含本批）**（hashing 库 = `ceil(82,719/8)` = 10,340 B；切块库 = `ceil(106,280/8)` = **13,285 B**） | ≈ 10.1 KiB / 13.0 KiB |
| 图 | `node_of(key)`（内容实体没有 node ⇒ 图上本来也没有它们） | 同上，打包 | **运行时取 `ceil(nodes_next / 8)`**（hashing 库 = `ceil(101,990/8)` = 12,749 B） | ≈ **12.5 KiB** |
| 关系 | 按 kind 分别建，或直接 `key IN (…)` | **不建位图** | —— | 按 kind |

**`Scope.bits` 的类型签名**：`dict[str, np.ndarray]`，元素**必须是 `dtype=uint8` 的已打包数组**（不是 bool、不是解包后的）。**调用方拿到后要按位取用的，一律先 `np.unpackbits`。**

**两个投影名**（v1 没给键名，实现会各起一套）：**`"vector"`** 与 **`"graph"`**——**必须与 `verify` 的 `projections` 命名一致**（`RowProjection` / `VectorProjection` / `GraphProjection` 的 `name`），关系投影不建位图、不进 `bits`。

**⚠️ 长度是运行时量，不是常数**：v1 把 `ceil(82,719/8)` 写成固定值；切块库的 `vectors.ids` 是 **106,280** 行（spec-5 §3.3），常数判据会在 bge 库上必红。

### 2.3 四条不许含糊的规矩

1. **掩码字节长度必须等于 `ceil(上界 / 8)`** —— 不一致**当场抛 `ValueError`**（这是内部不变量，不是用户输入，所以不走 `USAGE`）。**不许** `mask[:len(scores)]` 裁一刀；
2. **判据必须解包后再数**：`int(np.unpackbits(mask).sum()) == "候选实体在该投影里实际存在的条数"`。
   ⚠️ v1 写的是 `sum(mask)`——**在 packed uint8 上那是"非零字节数"，不是"1 的个数"**，会静默给错答案；
3. **尾部位（padding）必须为 0**：`unpackbits(mask)[上界:]` 全零，否则同样抛 `ValueError`——不许让"多出来的 1"混进候选集；
4. **主工作区 = `bits = None` 哨兵**（全见），**不是**全 1 位图。

**补一句（2026-10-25，`DECISIONS` D-24）**：主工作区 = **取景的全集**，**不是保密边界**。普通用户对主工作区只读 ⇒ 他本来就能读全库；个人工作区的唯一作用是**把范围缩小**，不是"把数据藏起来"。若将来要做保密，那是另一条裁定，且 `bits = None` 的缺省语义要跟着改。

**为什么这三条必须一起**：用户有 node 但没有向量、评论有向量但没有 node ⇒ 两个投影的 `sum` **天然不等**，所以"互相比较"是错的判据；只能各自与**该投影的真实存在数**比。

### 2.4 置位单位（v1 只说"各一位"，1:N 之后必须说清）

| 投影 | 坐标 | 一个成员置几位 |
|---|---|---|
| 向量 | **向量行**（不是 key） | 该 key 的**全部 chunk 行**（`key → [row…]`）都置 1——否则切块库上只有第一个 chunk 可见 |
| 图 | `node` 号 | 1 位 |
| 关系 | 不建位图 | —— |

⇒ 改成员仍是 O(1) 级：向量侧是"一个 key 对应的 k 行"，k = 该 key 的 chunk 数（最长 answer 328）。**不是**"一个全局位图改一位"，也**不是**"一个 key 只改一行"。

**"条数"的口径**：`sum(mask)` 在向量投影上是**向量行数**（切块库那一档是 106,280），**不是实体数**；判据一律按行数比。

---

## 3 成员表与"当时谁能看见"

### 3.1 撤销 `mseq`（v1 的致命错）

**冲突**：v1 说"成员变更不进数据 `seq`，成员表自带单调 `mseq`；`AS OF` 用 `mseq ≤ s` 的快照"。**这不成立**：`mseq` 与 `seq` 是**两个计数器**，`≤` 是跨命名空间比较；而 `ReadContext` 里只有一个 `as_of_seq`，**没有成员时间的位子**。

### 3.2 裁定：单一时钟——"成员写入时的 head"

> **`workspace` / `member` / `request` / `principal` / `current_workspace` 的 DDL 只写在
> `docs/superpowers/specs/2026-10-25-sentidb-roles-and-workspace.md`（下称**补充篇**）§5 **一处**——
> 两处写 DDL 就是两份真值。本节只定义**成员语义**：

> **在 `s` 时刻的成员集** = 取所有 `at_seq ≤ s` 的行，按 `(at_seq, m_id)` 升序，对每个 `(ws_id, kind, src_id)` 保留**最后一条** `op`；`op='add'` 即在集合里。
>
> **`at_seq` 的唯一定义** = **成员行写入时 store 的 `head`**；成员行在语料提交**之后**写 ⇒ 审批路径上 `at_seq == request.seq`（补充篇 §3）。

**写入守卫**：定义与理由**只在补充篇 §3**（一条写入时检查 + "已存在的成员行不因主库变化而失效"）。本节不复述——第一版在这里抄了一遍全称不变量「`∀ key ∈ member: key 在主库有活行`」，它**与合法的 `mm-corpus-delete` 冲突**（删掉别人区里装着的实体之后，成员行就合法地指向一个主库没有的 key）⇒ 校验恒红。

**`ws_id` 的生成规则**（v1 只说"重命名不改 `ws_id`"，没说它长什么样）：`ws_id = "ws_" + 8 位小写 hex`（`os.urandom(4)`），**全局唯一、永不重用、与 `name` 无关**；`name` 只用于显示，允许重名（§10）。

**`m_id` 的自增语义**：`AUTOINCREMENT` 保证**同一库内单调**，删除行不让号回退 ⇒ `(at_seq, m_id)` 是**全序**，同一 `at_seq` 内的先后由此确定。

**语义**：

> **在 `s` 时刻的成员集** = 取所有 `at_seq ≤ s` 的行，按 `(at_seq, m_id)` 升序，对每个 `(ws_id, kind, src_id)` 保留**最后一条** `op`；`op='add'` 即在集合里。

**为什么这样就没有跨时钟比较**：`at_seq` 记录的**就是数据 `seq`**，不是第二套计数器 ⇒ `≤ s` 是同一命名空间内的比较。成员表**自己不是提交点的一部分**（在 `data/app.db`），但它引用的每个 `at_seq` 都指向一个**已提交**的世界。

**为什么不进语料 `seq`**：别人的建工作区动作会让你的历史读数换坐标（v1 已裁：不进）。

### 3.3 三条推论（都是判据）

| 场景 | 结果 |
|---|---|
| 先建区、后抓语料，回看 `s` 早于建区 | 成员集为空 ⇒ **空结果，不是错** |
| 成员在 `at_seq = 5` 被移除，回看 `s = 4` | 该成员**可见** |
| 同一 `(ws, s)` 隔天再查 | **逐条相同**（这就是本节的判据） |

**注意**：`at_seq` 是"写入时的 head"，因此**同一 `at_seq` 内可能有多条**（一次提交间隔里加了 5 个成员）⇒ 必须有 `m_id` 定序，否则"最后一条 op"不唯一。

---

## 4 `Scope` 与 `ReadContext`

```python
@dataclass(frozen=True)
class Scope:
    ws_id: str
    bits: dict[str, np.ndarray] | None   # 投影名 → 该投影行序上的掩码；None = 主工作区
    corpus_seq: int                      # 掩码是按哪个提交点建的

@dataclass(frozen=True)
class ReadContext:
    as_of_seq: int
    scope: Scope
```

**四条硬规矩**：

1. **没有默认值**：`def query(self, context: ReadContext, …)` —— 位置参数必填；
2. **不许** `=None` 当"全见"的替身；
3. **强制 `scope.corpus_seq == as_of_seq`**，不等就**重建**（语料长了，旧掩码短）。**重建触发条件只有四个**：`corpus_seq != as_of_seq`、成员集变了、`vectors.ids` 行数变了、`nodes_next` 变了；重建代价 = 一次成员集查询 + 两次 `packbits`（≈ 22.6 KiB），**量级是毫秒**，不需要缓存淘汰策略；
4. **必改入口清单**（漏一处不报错、只看到别人的数据）：`db.py` 的 `query`/`search_similar`/`hybrid_query`、`multimodel.py` 的 `hybrid`/`out_neighbors`/`in_neighbors`/`get_row`/`all_rows`、`relational/translate.py` 的 `to_sql`（关系侧**唯一**注入点）、`web.py` 的 search、CLI 的 `query`/`search`/`hybrid`/`mm-hybrid`。

**不需要成员时间字段**：`as_of_seq` 同时驱动"数据取哪版"与"成员取哪版"（§3.2 的语义）。

---

## 5 `annotation`（**课程期只写条款，不实现**）

### 5.1 冲突

`roadmap` §4.2.1 裁定"标注应该是同一套段里的新 kind"。但：

1. **tuple 身份进不了索引**——`_family_of` 只认 `str` 与非负 int，`composite` 空间硬绑"恰好两个 USER id"，而标注身份是 `(target_ref, annotator)`；
2. **标注要行级权限**（双人标注 → κ，裁决前不该看见对方的标注），而 `Scope` 是**按实体**的掩码。

### 5.2 裁定

> `annotation` 放 **sidecar**（`data/app.db` 的 `annotation` 表），**不是**语料库里的新 kind。
> **本轮只写条款、不实现**（charter R13）；导出 manifest 若不含标注，必须写 `annotation_set_hash: null`。

**表形状（条款，供后续实现）**：

```
annotation(scheme TEXT, target_kind TEXT, target_src_id TEXT,
           who TEXT, label TEXT, at TEXT,
           PRIMARY KEY (scheme, target_kind, target_src_id, who))
```

**`annotation_set_hash` 定义**（本 spec 拥有算法）：把全部行按 `(scheme, target_kind, target_src_id, who, label, at)` 升序，每行用 **U+001F 分隔、U+001E 结尾**序列化成 UTF-8，拼接后取 `sha256`。

- **`at` 参与**（v1 §10 的"倾向参与"已定为此处：**参与**）；
- 空值一律写成**空字符串**（不是 `null`），否则同一逻辑集会有两种序列化。

### 5.3 `dataset_version`

```
dataset_version = (cohort_id, seq, manifest_hash)
```

- `seq` = 导出时的 `as_of`；
- `manifest_hash` 覆盖的字段**以 spec-6 §4.2 为准**（本 spec 不另立清单）；
- 重跑判据：同 `dataset_version` 跑两遍，`manifest_hash` 相同。

---

## 6 抽样框与可推断域（**研究底座的前提**）

### 6.1 实测

| 事实 | 值 |
|---|---|
| 图上的"种子" | **1 个根**（`state.db.users.found_via IS NULL` 恰 1 行） |
| 被展开邻接表的账号 | **2,531**（`followees` 5,062 文件 ÷ 2 页）；`state.db.users.expanded=1` 是 **6,889**，其中 **4,411 无任何 `done` 的 follows 任务** ⇒ **口径必须写明用哪个** |
| 只在队列里、无任何抓取任务 | **92,881** |
| 有详情页 | 33,425 次尝试，**成功 32,811**（614 个注销错误体） |
| 每侧截断 | 出度恰好 40 的 **1,531** 人、入度恰好 40 的 **1,155** 人；max 出 143 / 入 247 ⇒ 截断**按批次**施加 |
| 队列未完成 | `tasks.pending` **164,248 / 236,067 = 69.6%** |
| 重抓 | `attempts` ≥2 只有 **16 条** |

**⚠️ 雪球不是划分**：1 + 2,531 + 92,881 = 95,413 ≠ 126,308。真实划分 = **92,881（无任务）+ 32,811（profile 成功）+ 616（614 错误体 + 2 个无 profile 的队列用户）**。

### 6.2 四条硬规矩

1. **度数 / 中心性 / 传播类指标不可报**——理由是"**每侧 ≤40 截断 + 雪球抽样**"，不是"1 跳双向"；
2. **给定某个被展开账号的邻域清单可报**，但必须标 `censored_at: 40`；
3. 分布类结论必须声明可推断域 = "**一次未完成（69.6%）的雪球抓取**"，并附 `relational.users.depth`（0/1/2 = 详情页/列表/正文）的**来源分层表**；**不要**用 `state.db.users.depth`（BFS 层，同名异义）；
4. **消失率不可报**：只有一次抓取、16 条重抓 ⇒ 死亡区间宽度 = 整个 15 天窗口（零分母）。

### 6.3 "消失"的四态

**载体与定义归 spec-6**（`observation.outcome` 的 `alive` / `suppressed` / `deleted` / `unseen`，见 spec-6 §2.3）。本 spec 只规定**读侧的义务**：任何面向研究的读接口**不得**把 `unseen` 与 `deleted` 混成一个 `None`——必须能分辨。

---

## 7 demo（**走 CLI，不走页面**）：**九步 + 三步新增**

> **2026-10-25**：核心仍是那九步，**编号一个都不动**（"九步"这个说法继续可用）；
> 本模型新增的三步用 **0 / 5b / 8b** 插进去。命令名按 `DECISIONS` D-22 / D-24 / D-26 更新。

**`mm-workspace` 的四个模式**（2026-10-25：`new`/`use` 改成 `--create`/`--select`，与 `delete` 的"二选一 mode"风格统一；**不建父命令**）：

| 命令 | 行为 |
|---|---|
| `mm-workspace --list` | 列**主工作区（合成一行，`ws_id=None`）+ 自己的区 + `shared` 给自己的区**，标出当前工作区（`*`）与实体数；**不列别人的 `private` 区**——否则 P11 的"拒绝"能被 `--list` 绕过 |
| `mm-workspace --create <name>` | 生成 `ws_id = "ws_" + 8hex`，插一行（**`owner` = 当前 principal**）；**不自动切过去** |
| `mm-workspace --select <name\|ws_id>` | 写 `current_workspace(principal)` 那一行 ⇒ **切换是持久化的**（demo 第 6/7 步靠它）。⚠️ **每人一行**（主键 `principal`），**不是单行表**——单行表会让"后登录的人静默顶替前一个人的当前区"。DDL 见补充篇 §5 |
| `mm-workspace --rename` / `--delete` | 改名 / 删（只删 `member`、`workspace`、`current_workspace` 行，**语料一个字节不动**）；**仅 `owner`** |

> **7 个模式（含 `--share` / `--unshare`）的完整清单只在补充篇 §6.1**；本节这张表是它的子集，不许当成第二份权威。

| 步 | 动作（CLI） | 期望 |
|---|---|---|
| **0** | `mm-login admin` | 进入 admin 身份，session 落盘（**不含口令**）。**未登录时任何 `mm-*` 命令 ⇒ `USAGE`（退出码 3）**，消息点名 `mm-login` |
| **0b** | `mm-account --add alice`（admin）→ `mm-login alice` | 库里出现第二个 principal（user 角色）。⚠️ **没有这一步，整张表就只有一个身份** ⇒ 5b 变成"admin 给自己申请"、P10/P11 失去对象 |
| 1 | `mm-info --store build/mm_real_v3/mm` | 打印 `format_version` / `vector_dim` / 行数，退出码 0 |
| 2 | `mm-workspace --list` | 有「主工作区」（`bits=None`）+ 自己的空工作区 |
| 3 | `mm-workspace --create caseA`，然后 `mm-workspace --select caseA` | 新工作区是**空的**（0 个实体）。⚠️ **`--create` 不自动切过去**——不 `--select` 的话第 4 步会写进**主工作区** |
| **3b** | `mm-workspace --create caseB`（alice 的第二个区） | 第 6 步要用它。⚠️ **v1 从没建过 `caseB`**，第 6 步会指向一个不存在的区（要么 `USAGE`，要么空掩码把"隔离"演成"空集"） |
| 4 | `mm-ws-add user <token>`（用**主库里已有**的 token） | **立刻**可查：`mm-query` 能返回该用户。其状态由 **`referential.classify_users` 现算**，取值域 = **`referential.USER_STATES = ("referenced", "metadata", "crawled")`**（⚠️ **不是** `users.detail_state` 的 `full`/`list`；也**不是** `users.depth` 的 0/1/2——那是**来源深度**）；**时限 1 s** |
| **5b** | `mm-ws-add user <主库里没有的 token>` | **不报错**，返回 `request_id`；`commit.json` 的 `head` **不变**（⚠️ `head` 这个键今天还不存在，见补充篇 §8 前提 2）；该 key **不进** `caseA`；`mm-request --mine` 能看到它 `state='pending'` |
| 5 | `mm-query "… TOP 10" --workspace caseA`（**条数写在语句里**——`mm-query` 实测**没有** `--limit`） | 给 k 条；候选不足必须打印 `exhausted: true` 或 `pool_truncated: true` |
| 6 | 切到 `caseB`：`IN workspace "caseB"` 的查询 | **看不到**那个用户 —— 这就是「隔离」的可演示形式 |
| 7 | 切回主工作区 | 看得到 |
| **9** | `mm-ws-remove user <token> --workspace caseB`（**必须先做**，见下） | **只有** `caseB` 看不见；主库**行数/向量数/边数一字不变** |
| **8b** | `mm-request --approve <id>`（**注入 fake 抓取器**，不联网） | 抓取入库；该实体首次出现于**批准那一次的 `seq`**（`AS OF (seq−1)` 查不到）；**自动**出现在 `request.ws_id` 那个区（`member(op='add', at_seq == request.seq)`） |
| 8 | `mm-corpus-delete user <token>`（admin，二次确认） | 确认后所有工作区看不见；主库有带 `seq` 的墓碑 |

**第 9 步是这套设计的签名**（前后对比三个计数），必须自动化。

> ⚠️ **第 9 步必须排在删除之前**：v1 把 `mm-corpus-delete`（第 8 步）放在"移出"（第 9 步）**前面**，于是第 9 步的"三计数一字不变"**恒真**（实体早被墓碑删了），而"只有 `caseB` 看不见"是**假的**（所有人都看不见）——那条签名判据变成"永远不能红"（charter §9 原则 2）。

**第 5b 与 8b 是权限模型的签名**，同样必须自动化：5b 证明"user 撞到主库没有的东西**不报错、只转申请**"；8b 证明"批准才产生 `seq`，且自动回到申请人的取景里"。

> ⚠️ **本表里出现的 `--workspace <name>` 一律读作"先 `mm-workspace --select <ws_id>`，再跑不带该标志的命令"**。
> 理由（2026-10-25 核过）：`--workspace` 这个 flag **今天不存在**（`src/` 里 `workspace` 零命中），`IN workspace` 的语句形态**也还没实现**（`querylang` 的 `_KEYWORDS` 只有 `EXPLAIN/FIND/FOLLOWING/WHERE/SIMILAR/VECTOR/TOP/PLAN`）。所以取景切换的**唯一**载体是 `--select` 写进 `current_workspace`。第 5/6/9 步都按这条改写。

---

## 8 与 spec-3 的边界

| 谁定 | 什么 |
|---|---|
| spec-3 | `IN workspace` 的**语法位置**与优先级 |
| **本 spec** | 掩码怎么建、`corpus_seq` 怎么强制、成员集在 `s` 时刻怎么算（§3.2） |

**同一句话不许两处定义**。

---

## 9 明确不做

| 不做 | 为什么 |
|---|---|
| 成员变更进数据 `seq` | §3.2：会让别人的动作改你的历史坐标 |
| `annotation` 进语料库 | §5.1：tuple 身份进不了索引 + 需要行级权限 |
| `annotation` 的**实现** | R13：只写条款 |
| 工作区嵌套 / 继承 | 会引入"掩码的掩码"，课程期内看不到收益 |
| 跨库的工作区 | 跨库一致还没成立（spec-2 第 7 条待建） |
| 成员表的分布式锁 | 单写者即可 |

---

## 10 本轮不再留未定项（原三条已定）

| 原未定项 | 裁定 |
|---|---|
| 成员表存哪 | **`data/app.db` 的 `workspace` / `member` 两表**，列见 §3.2 |
| `cohort` 名字唯一性 | `ws_id` 主键、`name` **不唯一**（允许重名，显示层消歧）；重命名 = 改 `workspace.name` 一行，**不改 `ws_id`** ⇒ `dataset_version` 稳定 |
| `annotation_set_hash` 的 `at` 是否参与 | **参与**（§5.2 已定），原"倾向"删除 |
| 「2,531 还是 6,889」（§6.1 的展开账号数） | **以 2,531 为准**（`followees` 5,062 文件 ÷ 2 页，是**实际抓到的邻接表数**）；`expanded=1` 的 6,889 是**标记**，其中 4,411 没有 `done` 的 follows 任务 ⇒ 不能当"已展开"。**凡本 spec 与报告引用"展开账号数"，一律 2,531。** |
| 主工作区有没有一行 | **没有**（2026-10-25 改，`DECISIONS` D-24）：主工作区是 `bits = None` 哨兵，**不是表里的行** ⇒ 它没有 `ws_id`、没有 `owner`、也没有 `member` 行。`mm-workspace --list` 由它**合成**一行显示（`ws_id = None`、实体数 = 全库）。⚠️ v1 写的是"**有**：建库时插一行 `workspace(ws_id='main', name='主工作区', visibility='private')`"——那条 INSERT 在本轮加了 `owner TEXT NOT NULL` 之后**直接违反约束**，且与"哨兵"语义自相矛盾 |
| `cohort_id` 与 `ws_id` 的关系 | **同值**（`cohort_id = ws_id`）；主工作区**没有 `ws_id`** ⇒ 它的 `cohort_id` 用字面量 `"main"`（carryover §9 已定），`dataset_version` 的三元组里 `cohort_id` 仍有确定取值 |
| `mm-ws-add` 写不写 member | **写**：`member(op='add', kind, src_id, at_seq = 写成员时的 head, m_id=自增)`。**成员行在语料提交之后写** ⇒ 它就等于提交后的 `head`；审批路径上 **`at_seq == request.seq`**（不是"提交前"，v1 那句"不是提交后的"是错的：取提交前会让 `AS OF (seq−1)` 这一刀上"成员里有、主库没有"，直接违反写入守卫） |

## 11 判据五原则（本 spec 专属）

1. **掩码三条各自能红**：长度不等 / `unpackbits().sum()` 与真实存在数不等 / padding 位非零，各造一条数据；
2. **隔离可自动断言**：`remove` 前后对比行数 / 向量数 / 边数三个计数，**必须一字不变**；
3. **成员快照可复现**：同一 `(ws_id, s)` 隔天再查**逐条相同**（这条是"可复现" claim 的载体）；
4. **主工作区是全见**：`bits=None` 下结果集等于不加 `Scope` 的结果集，**逐条相同**；
5. **`dataset_version` 可重算**：同一版本导出两遍，`manifest_hash` 相同（该 hash 的定义在 spec-6 §4.2）。
