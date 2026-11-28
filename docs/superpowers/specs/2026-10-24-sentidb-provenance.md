# spec-6：溯源与导出

- 日期：2026-10-24
- 状态：**spec**
- 上位：`2026-10-24-sentidb-charter.md`（下称 charter）
- 本 spec **拥有**：`raw_index`、`raw_history`、`observation`、`raw_sha256`、`found_via` 回填、导出契约与 manifest、拟名化与保留期、`purge` 的 raw 删除路径
- 本 spec **不拥有**：`seq` 与墓碑（spec-1）、`verify` 与 raw CRC（spec-2）、命令语法（spec-3）、`dataset_version`（spec-4）、编码（spec-5）

---

## 0 定什么

**"这一行是从哪来的、什么时候看到的、能不能发出去"** —— 三件事，一件比一件难。

**不回答**：怎么查（spec-3）、怎么判好坏（spec-2）。

---

## 1 `raw_index` 与 `raw_history`（**布局一个字节都不动**）

### 1.1 硬约束（先于一切设计）

`data/crawl/raw/` 的**命名与位置不许改**：`relational/loader.py` 有 **14 处**按文件名 glob，其中 **2 处从文件名里取 `answer_id`**（`path.name.split("__")[0]`）。改了 ⇒ **loader 装 0 行，而且不报错**。

**⇒ 本轮只做索引，不做改名、不做搬迁。**

### 1.2 形状

| 件 | 位置 | 内容 |
|---|---|---|
| **最新一版** | `data/crawl/raw/<task_key>.json`（**不动**） | 继续是"最新版"，loader 照旧读 |
| **历史版本** | `data/crawl/raw_history/<task_key>/<n>.json`（**子目录**） | `n` = 该 key 的第几次观测（**不是** `seq`：爬虫写文件时还没有 `seq`） |
| **索引** | `data/crawl/raw_index.db` | 表 `raw_index(key, n, sha256, n_bytes, created_at, PRIMARY KEY(key, n))` |

**为什么 `raw_history/` 是子目录**：`raw_dir.glob("*.json")` **非递归** ⇒ 不会误读历史文件（但**禁止**把历史文件平铺进 `raw/`——同样命名会被当同一批数据重复装载）。

**两表的分工（v1 把两个 `n` 混成一个，这里分清）**：

| 表 | 主键 | `n` 是什么 |
|---|---|---|
| `raw_index` | `(key, n)` | **观测序号**：同一个 `key` 的第几次抓取（`0` = 版本化之前的存量） |
| `observation` | `(key, observed_at, attempts)` | **没有 `n`**；页号另存 `page` 列 |

**join 只用 `key`**；要"这一行来自哪一份响应"，路径是 `行.raw_sha256` → `raw_index(key, n)`（按 sha 反查）→ `observation(key).seq`。**`raw_history/<key>/<n>.json` 的 `n` 就是 `raw_index.n`**，两者一致。

### 1.3 三个必须写清的点

1. **回填不编造 `seq`**：存量文件全部 `(key, 0)`，`0` = "版本化之前的观测"（charter D-2）；
2. **原子写**：tmp + `os.replace`（与仓库既有惯例一致）；
3. **判据**：回填前后 `raw_index` 的字节总数与原目录一致；按 `(key, 0)` 能取回**每一个**原文件。

### 1.4 装载顺序规格（spec-1 §3.4 的 H4 判据依赖这张表）

**为什么必须有它**：`depth` 与 `follower_count` 是**装载通路顺序**的函数，同一份 raw 换一个 kind 次序就会得到不同的元数据。表如下（**实现必须照此**）：

| 序 | 通路 | 写 `depth` | 写 `detail_state` | `follower_count` | 冲突策略 |
|---|---|---|---|---|---|
| 1 | `profile_p*`（详情页） | `0` | `'full'` | **不写**（端点不返回） | **只补空字段**（`COALESCE(excluded.x, users.x)`，见 D11） |
| 2 | `followers_p*` / `followees_p*`（列表投影） | `1` | `'list'` | **写**（列表项带计数） | **身份列 `INSERT OR IGNORE`；计数列 `ON CONFLICT DO UPDATE` + `COALESCE(excluded.x, users.x)`**（v1 只写 `IGNORE` 是错的：先由通路 1 建出的行会永远拿不到计数，判据 3 的 101,990 也就不可达） |
| 3 | 正文里捎带的提及（`answer_detail` / `comments` 的 `author`） | `2` | `'list'` | **不写** | `INSERT OR IGNORE` |

**同一规则还作用于另外两列**（v1 只写了 `follower_count`，漏了这两列）：`users.voteup_count` 与 `users.thanked_count` —— **126,308 行全 NULL**，是**同一个**覆盖 bug（profile 行对这四个计数一律传 `None`）。修复后判据：`sum(voteup_count is not null) > 0`，且重装一遍后**不回退到 0**。

**四条判据**：

1. 每条 `users` 行的 `depth` **必须等于**按此表算出的来源码；
2. `follower_count` 非空 **⟺** 该用户至少走过第 2 条通路；
3. **D11 修复后**：`follower_count` 覆盖率应从 **93,030 → ≈101,990**（差额 = 8,960 个只在列表投影里出现过、却被 profile 行用 `NULL` 覆盖掉的用户）；`voteup_count`/`thanked_count` 从 **0 → 非零**；
4. **重装不得回退**：同一 raw 导两遍，上述三列的非空行数**单调不减**（`COALESCE` 的语义）。

> ⚠️ 这张表是"重建等价"的**唯一可执行判据**（spec-1 §3.4）；没有它，"同一 raw 重建两次逐行相同"因为 `_glob` 已 `sorted()` 而**恒真**，测不出任何东西。

---

## 2 `observation`：不要新造，`state.db.tasks` 已经是这个形状

### 2.1 冲突

早期设计说"删除只在重抓时被观测"。**实测不成立**：`state.db.tasks` 里 `state='gone'` 有 **878** 条（profile 615、followees/followers 各 108、answers 36、answer_detail 11），**首抓就观测到了**；其中 `status` 410 ×866、404 ×12。

而更糟的是：**信号在落库时被丢掉了**——`state.db.users.gone` **33,427 行全 0**（从不置位），`relational.db.users` **连 `gone`/`seen` 列都没有**。

### 2.2 裁定

**把 `state.db.tasks` 导成 `observation`**（落在 **`data/crawl/observation.db`**，与 `raw_index.db` 分开），字段映射：

| `observation` | 类型 | 来自 `tasks` / 说明 |
|---|---|---|
| `key` | TEXT | `key`（`<prefix>__<endpoint>_p<n>`） |
| `kind` | TEXT | `kind` |
| **`page`** | INTEGER NULL | 从 `key` 解析出的页号（`_p<n>`）——**只是派生列**，用于分层与稳定排序。⚠️ **v1 把它叫 `n`，与 `raw_index.n`（观测序号）撞名，已改名** |
| **`seq`** | INTEGER NULL | 该 `key` 被**导入**时的提交号；未导入为 `NULL`。**两表 join 的键只有 `key`**（`raw_index.key` ↔ `observation.key`），`n` 与 `page` 都不参与 join |
| `observed_at` | TEXT | `updated_at` |
| `attempts` | INTEGER | `attempts` |
| **`seen`** | INTEGER | `1` = 该 `key` 至少成功观测过一次（`state='done'`）；`0` = 从未成功。**"未见"与"已删"靠它分开** |
| **`observed_by`** | TEXT | **`crawler:import`**（导入器统一——`state.db.tasks` **没有 `job_id` 列**，做不到 job 级粒度）/ `user:<account_id>`（用户 `update`）；**自报，标 `self_declared`** |
| `outcome` | TEXT | **由 `state` + `status` 派生**（见 §2.3） |

**表定义（v1 只有字段映射、没有主键，而 §10 又要求"一条一行、追加不压缩" ⇒ 自相矛盾，此处补全）**：

```sql
CREATE TABLE observation (
  key         TEXT    NOT NULL,
  kind        TEXT    NOT NULL,
  page        INTEGER,                   -- 从 key 的 `_p<n>` 解析；解析不出为 NULL（不是 0）
  seq         INTEGER,
  observed_at TEXT    NOT NULL,
  attempts    INTEGER NOT NULL,
  seen        INTEGER NOT NULL CHECK (seen IN (0,1)),
  observed_by TEXT    NOT NULL,          -- 取值域见下：crawler:import / user:<account_id>
  outcome     TEXT    NOT NULL CHECK (outcome IN ('alive','deleted','unseen')),
  PRIMARY KEY (key, observed_at, attempts)   -- 追加式：同一 key 可有多行，靠 (observed_at, attempts) 定序
);
CREATE INDEX observation_by_key ON observation(key, observed_at);
```

**判据**：任取一条 `observation`，它的 `key` 能在 `raw_index` 找到（**join 只用 `key`**，`page` 与 `raw_index.n` 都不参与）；`seq` 非空时该 `seq` 的提交点确实包含这个 `key`；同一 `(key, observed_at, attempts)` **不许重复**（追加幂等）；`page` 为 `NULL` ⟺ `key` 里没有 `_p<n>`。

### 2.3 四种状态（**不许合并**）

| `outcome` | 判据 | 语义 |
|---|---|---|
| `alive` | `state='done'` 且响应有正文 | 存在 |
| `suppressed`（**派生，不进 `observation`**） | **在 relational 侧查询时判**：`answers.is_collapsed = 1` / `pins.state = 'muted'` —— `state.db.tasks` 里**没有**这两个信号（它只有 `state ∈ pending/done/gone/failed`）⇒ 三个存储态 + 这一个查询态，合起来才是"四态可分辨" | **内容仍在**，平台不展示（仍进向量） |
| `deleted` | `state='gone'`（410 / 404）或错误体 `310000`（已注销） | 平台侧不存在 |
| `unseen` | 从未抓过，或抓取失败但**非** 410/404 | **我们不知道**——不许并入 `deleted` |

**判据**：`HISTORY` 与任何"消失率"输出必须**四态可分辨**；今天 `read()` 返回 `None` 把"未见"与"已删"混成一个，必须分开。

### 2.4 `found_via` 回填（**R15 已撤"不可回填"**）

| 源 | 覆盖 |
|---|---|
| `state.db.users.found_via` | **33,426 / 33,427** |
| `raw` 文件名 `<seed>__followees_p*.json` | **100,503** 个用户，其中 **82,782（82.4%）来源唯一** |

**⇒ 回填 ≥65%。** **不得塞 `'unknown'`**——`found_via` **有 FK** 指向 `users.user_id`，塞字符串会造 **126,308 条悬空**。剩下填不到的部分写 `NULL` 并**声明覆盖**。

**⚠️ 口径雷**：`state.db.users.depth` 是 **BFS 层**（0/1/2 = 1/29,254/4,172），`relational.users.depth` 是**来源码**（32,811/93,030/467）——**同名异义**，任何跨库搬运都要改名（charter M23）。

---

## 3 `raw_sha256` 与行

**目标**：任意一行能回到**具体哪一份响应**。

**裁定**：

1. 行 payload 增加 `raw_sha256`（**内容哈希**，不是路径）；
2. 一份 `raw` 文件 ↔ 多行（一页列表含多条实体）⇒ 是**多对一**，不是一对一；
3. "来自哪个文件"由 `raw_index(key, n)` + `observation(key, n → seq)` **两跳**重建——**不是**行内直存路径。

**为什么不直存路径**：路径会随目录布局变，而布局归 §1.1 的死约束；存哈希则与位置解耦。

**判据**：抽 100 行，按 `raw_sha256` 能在 `raw_index` 找到 `(key, n)`，再按 `observation` 找到 `seq`，最终能打开原文件且 sha 相同。

---

## 4 导出契约与 manifest

### 4.1 契约

```
export(dataset_version) → parquet 目录 + manifest.json
```

**`dataset_version = (cohort_id, seq, manifest_hash)`**（spec-4 §5.3）。

### 4.2 manifest 必含字段

| 字段 | 含义 |
|---|---|
| `schema_version` | 与 `commit_format` **分开**的版本号（见 §4.3） |
| `rows` | 每表行数 |
| `columns` | 每列 `{dtype, sha256}` |
| `corpus_lineage` | 见 §4.4 |
| `source_commit_seq` | 导出时的 `as_of` |
| `annotation_set_hash` | 标注集的哈希；**不含标注时必须是 `null`**（不是缺字段） |
| **`order_contract`** | **固定字符串 `"H13"`**（见 §4.5） |
| `deleted_policy` | `drop` 或 `tombstone_only`（见 §4.6） |
| **`dataset_version`** | 三元组 `[cohort_id, seq, manifest_hash]`（自身也写进去，便于互相校验） |
| **`commit_format`** | mm 提交点的格式号（**与 `schema_version` 分开**，见 §4.3） |
| **`retention_until`** | 见 §5.3；到期后 `revoked: true` |
| **`salt_id`** | 盐的哈希前 8 位（**盐本身不出现**），见 §5.2 |
| **`observed_by_basis`** | 固定 `"self_declared"`（spec-3 §7.2 要求，审计只证明操作发生） |
| `revoked` | 布尔，缺省 `false` |

**序列化规则**（"可重算"的前提）：JSON **键按字典序**、UTF-8、无缩进、浮点不用（全部走整数与字符串）；`null` 只出现在 `annotation_set_hash`。

**`manifest_hash` 的定义（v1 缺，且它被写进 `dataset_version` 会自指）**：

> `manifest_hash = sha256(把本表**除 `dataset_version` 与 `revoked` 之外**的全部字段按字典序序列化后的 UTF-8 字节)`
>
> 算完**之后**再写 `dataset_version = [cohort_id, seq, manifest_hash]`——**这一步不参与哈希**，自指由此打断。`revoked` 不入哈希，否则"到期撤回"会让同一份数据变一个版本。

**`columns.sha256` 的输入**：该列**按 `order_contract` 排序后**、每值取 `str()`、以 `U+001F` 分隔、UTF-8 编码的字节流；`NULL` 写成 `U+0000`。

**判据**：同 `dataset_version` 跑两遍，`manifest_hash` 相同；把 `revoked` 从 `false` 改 `true`，`manifest_hash` **不变**。

### 4.3 两套版本号不许混

`schema_version`（`schema.json` 的形状）与 `commit_format`（提交点的形状）是**两件事**。manifest 里只写 `schema_version`，并另写 `commit_format` 一行。

### 4.4 `corpus_lineage` 必须存清单

**只存哈希不够**：raw 一长（本项目在持续爬），旧哈希就算不回来 ⇒ "跨库断言相同"变成一句无法核对的声明。

**裁定**（v1 的 `<清单文件路径>` 是占位符，此处落地）：

```
corpus_lineage = {
  "hash":     "<sha256 of the TSV below>",
  "manifest": "data/crawl/lineage/<dataset_id>.tsv"
}
```

TSV 每行 **`<sha256>\t<文件名>\t<字节数>`**，**按文件名升序**、UTF-8、`\n` 行尾；`hash = sha256(整个 TSV 的字节)`。

**`dataset_id` 的生成规则（v1 从未定义，而清单路径依赖它）**：`dataset_id = sha256(f"{cohort_id}:{seq}")[:12]`。同一 `(cohort, seq)` 恒定；换盐时它就是新 id 的种子（§5.2-2）。

**与 spec-1 §8 的分工**：**同一份文件**——spec-1 §8 只负责"能重算并比对"，本节负责"进 manifest"。两处**不许各定义一次**（v1 犯过）。

### 4.5 `order_contract`（不是 `sort_key` 列）

**冲突**：草案写"导出显式写 `sort_key` 列"。
**裁定**：**不写列**，写 `order_contract: "H13"`，其语义是"按 `(kind, _sort_key(src_id))` 排序"。

**为什么**：文本族里 `_sort_key` **直接返回原值** ⇒ 那一列会成为**第三份真值**（与库、与导出数据并存）。

**判据**：导出后在 DuckDB 里按 `order_contract` 重排，与 store 的分页结果**逐条相同**。

### 4.6 `deleted_policy`

导出时必须声明对已删除实体的处理：

| 取值 | 语义 | 代价 |
|---|---|---|
| `drop` | 剔除（下游看不到它曾经存在） | `dataset_version` 与 `AS OF` 对不上 |
| `tombstone_only` | 只留墓碑（`(kind, src_id, dead_seq)`，不含内容） | "曾经存在"本身也是信息（可研究的删失信号） |

**默认 `tombstone_only`**——因为它保住了研究最需要的那一维。

---

## 5 拟名化与保留期

### 5.1 三条发布纪律

| 发布物 | 发不发 | 为什么 |
|---|---|---|
| **原文 Parquet** | **不发** | 版权 + 个人信息 |
| **向量** | **不发** | **可反演**（embedding inversion）——发布 512 维向量等于发布文本指纹 |
| 假名 + 标注 + 聚合 | **发** | 这才是可发表的那一半 |

### 5.2 假名化：四件事的**答案**（v1 只写了问题，此处给裁决）

| # | 问题 | 裁定 |
|---|---|---|
| 1 | **盐由谁管** | **数据集 owner 本人持有**，存**仓库之外的** `~/.sentidb/salt/<dataset_id>`（0600）；**不进 git、不与数据集同包**。`salt_id`（盐的哈希前 8 位）写进 manifest，**盐本身不写** |
| 2 | **换盐怎么办** | 换盐 = 换 `dataset_id` + 新 manifest，**旧数据集就地标 `revoked`**（不删，保留可审计），并声明"**新旧不可关联**" |
| 3 | **覆盖列清单** | 全部 **8 列**：`url_token` / `name` / `headline` / `found_via` / `source_pin_id` / `author_id`（各表）/ `follower_id` / `followee_id`；**`src_id` 本身也换**（否则可回查平台） |
| 4 | **k-匿名下限** | **k = 5**：(depth, gender, is_org) 组合不足 5 个账号时，把 `gender` 并入"其它"桶；仍不足则并入 (depth, "*") |

**判据**：导出物里 `url_token` 出现 0 次；同一 `(depth, gender, is_org)` 组合的账号数 ≥ 5；`salt_id` 在 manifest 里、`salt` 不在任何导出文件里。

**假名算法（v1 只说"已定"，规则缺失 → 此处定死）**：

```
pseudonym(raw) = hex( HMAC-SHA256(key = salt, msg = norm(raw)) )[:32]
norm(s)        = unicodedata.NFKC(s).strip().casefold()
```

- **只折首尾空白与大小写，不折中间空白**（`"a  b"` 与 `"a b"` 是不同值——中间折叠会让两个不同原值撞成同一假名）；
- 数字 id 先 `str()`；`NULL` 不参与（仍为 `NULL`，不生成假名）；
- **`norm` 也算契约**：manifest 另记 `norm_version: 1`，改任何一步都要 bump，否则旧数据集不可复现。

**判据**：同一原值两次导出得同一假名；`norm` 改动而不 bump `norm_version` ⇒ 判"不可复现"（红）。

### 5.3 保留期

**裁定**：`retention_until`（ISO-8601 日期，`YYYY-MM-DD`）**写在 manifest，不进 `dataset_version`**——`dataset_version` 是身份（三元组），保留期是属性，混进去会让同一份数据因延期而"变成另一个版本"。

**谁写、何时校验**：**导出侧写**（`export()` 的参数，缺信 `+365 天`）；**校验侧只读不写**——`verify(integrity=True)` 见到 `retention_until` 已过且 `revoked != true` 时打警告，**不自动撤回**（撤回要人批）。

**到期行为**：**`revoke`**（默认，且本轮只实现这一种）——manifest 标 `revoked`、`salt` 保留以便审计、数据集不再分发。`re-publish with new salt` 留作后续选项，**本轮不写**。

---

## 6 `purge` 的 raw 删除路径（条款，不实现）

**关键事实**：`raw` 是**一页一份文件**（一个 `<md5>__answers_p0.json` 含多条实体）⇒ **按"实体"做引用计数会误删整页**。

**裁定**（执行**七步**；spec-3 §9 的"四点必须齐"是**清单项**，这里是**执行步**，两者不是同一颗粒——v1 把两者写成"四步"，读者会以为少做了三步）：

1. **以文件为单位**引用计数：仅当该文件里的**全部**实体都在 purge 集合里，才可删该文件；
2. 同时处置 `raw_history/<task_key>/` 与 `raw_index` 的对应行；
3. 显式处置 `data/*.bak_*`（实测有 5 个 10–60 MB 的 `relational.db.bak_2026*`）、`-wal`、`-shm`——否则"不可恢复"物理上不成立；
4. **先导出 `observation` 再删 raw**：删了 raw，删失证据永久消失，"死亡区间"再也算不出来；
5. **段级重写**（spec-1 §11.1 的条款，= 整库重写 ≈ 319 MB，四本账一起重映射）；
6. **新目录 + 一次原子切换**（`os.replace` 整个目录指针）：中途失败 = **旧库无损**，重跑幂等；
7. **purge 审计**：一条 `audit(cmd='purge', affected_rows, note)`（spec-3 §7.2 的表），记"谁批、删了什么、影响多少行"。另登记 artifact 清单：`snapshot` 目录（H15 的 `os.link` 会让它持有旧字节）、`data/*.bak_*`、`-wal`/`-shm`。

**另**：`purge` 换 `seq` 命名空间 ⇒ 引用旧 `seq` 的 artifact 一律作废，须在报告里声明。

---

## 7 与 spec-4 的 manifest 边界

| 谁定 | 什么 |
|---|---|
| **本 spec** | manifest 的**全部字段与格式** |
| spec-4 | `dataset_version` 的三元组、`annotation_set_hash` 的计算口径 |

**同一字段不许两处定义**：`annotation_set_hash` 的**算法**归 spec-4；**它在 manifest 里的位置与 `null` 语义**归本 spec。

---

## 8 保留期与清理（本轮只写条款）

| 动作 | 谁触发 | 证据 |
|---|---|---|
| 到期撤回 | 数据集 owner | `manifest.retention_until` |
| 清理临时目录 | 任何长操作结束时（`snapshot` / 重建） | 临时目录 + 一次 `os.replace` |
| 清理孤儿 `raw_history` | 手动 + 一条审计 | `raw_index` 与实际文件集合的差集 |

---

## 9 明确不做

| 不做 | 为什么 |
|---|---|
| 改 `raw/` 的命名或位置 | §1.1：14 处 glob，2 处取 `answer_id`，改了**装 0 行且不报错** |
| `raw_object` 内容寻址存储 | 与 §1.1 死约束冲突；本轮的溯源 = **索引 + 历史副本**，不是内容寻址存储 |
| `purge` 的实现 | 只用条款 |
| 发布原文 / 向量 | §5.1 |
| 多平台溯源 | 单平台（charter I1 的上限） |

---

## 10 本轮不再留未定项（原三条已定）

| 原未定项 | 裁定 |
|---|---|
| `observation` 的保留粒度 | **已定**：一条 task 一行、**追加不压缩**；本轮不清理（`§8` 的清理动作只对 `raw_history`） |
| `raw_history` 的清理阈值 | **已定**：**保留全部代次，本轮无上限**；超过 **20 GB** 告警（不自动删——历史版本是溯源证据，删了不可恢复） |
| 假名算法 | **已定**：`HMAC-SHA256(key=salt, msg=规范化后的原值)` 取 hex 前 32 位；**每数据集一份盐**（不是每平台——否则两份数据集的假名可关联，等于"没假名"） |

**仅剩一条真未定**：盐的**具体托管实现**（`~/.sentidb/salt/` 是否要加密到 OS keychain）——属部署选择，不影响本 spec 的任何判据。

---

## 11 与 H19 索引的接口

`raw_index` 与 `observation` 都是**追加式**结构，但它们是 **SQLite 表**（不在 mm 的提交点内）⇒ 必须各自携带"何时写入"的时间基准（`created_at` / `observed_at`），且**不许**与 mm 的 `seq` 互相推断。

**两条口径（v1 写得过强，会与 §2.2 的判据打架）**：

1. **允许**断言的等式：`observation.seq` 非空 ⇒ 该 `seq` 的提交点里**确实包含这个 `key`**（这是溯源判据的一半，必须能断言）；
2. **禁止**的等式：把 `raw` 的文件写入时刻（mtime）或 `raw_index.created_at` 当作 `seq`，或反过来由 `seq` 推出抓取时刻——**这两条轴只做合取，不互相推断**。

**判据**：`(observation.seq → 提交点包含 key)` 能测；`(mtime ↔ seq)` 在任何地方**都不出现**（写出来即口径错）。

## 12 判据五原则（本 spec 专属）

1. **布局不动**：改任何 `raw/` 相关代码后跑 `build_relational_db.py`，**八张表行数不变**；
2. **回填幂等**：`raw_index` 回填两遍，行数与字节总数不变；
3. **四态可分辨**：`alive` / `suppressed` / `deleted` / `unseen` 各有一条用例；
4. **`found_via` 回填**：回填率 ≥65%，且**无一条字符串 `'unknown'`**（FK 会红）；
5. **manifest 可重算**：同 `dataset_version` 跑两遍，`manifest_hash` 相同；`order_contract` 重排后与 store 分页逐条相同。
