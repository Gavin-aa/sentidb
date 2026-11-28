# spec-2：一致性模型与校验

- 日期：2026-10-24（v2，补齐 K1–K6 / 七条补充 / 崩溃矩阵五观察点）
- 状态：**spec**
- 上位：`2026-10-24-sentidb-charter.md`（下称 charter）
- 本 spec **拥有**：十六类不变量 + **七条补充**、`verify(...)` 的签名与代价、**级联 K1–K6 六条内容**、raw 完好性、`contents` 对拍与 id 碰撞、统计口径与 `stats_seq`、**H17 成本常数按内核**、崩溃矩阵的读数约定、损坏注入
- 本 spec **不拥有**：`seq` 与墓碑（spec-1）、`Scope`（spec-4）、编码与检索（spec-5）、raw 侧溯源（spec-6）

---

## 0 定什么

**"这个库是好的"——这句话由几条彼此独立、各自能红的陈述组成，以及每条陈述的代价。**

**不回答**：怎么修（本 spec 只判"红不红"）。

---

## 1 一致性与完好性是两件事

| | 一致性 | 完好性 |
|---|---|---|
| 命题 | 三个投影**互相**对得上 | 字节**没被改坏** |
| 今天的证据 | `verify()` 的键集比对 | **没有**（全库无校验和，charter M15） |
| 三处一起坏 | 查不出 | 也查不出（无 oracle） |
| 谁能查 | `verify()` | raw 的 CRC + 段的"行数×行长"对拍 |

**裁定**：报告里**不许**把"`verify` 绿"写成"数据没坏"。

**为什么**：`verify()` 的三方（行段 / `vectors.ids`+`vector_dead` / 边段+`nodes.map`）是**同一份字节的不同投影**；一起坏时比对仍通过。

---

## 2 十六类不变量

> 每条给：**判据** · **现状**。"待建" = 判据要等对应 spec 落地。

| # | 不变量 | 判据 | 现状 |
|---|---|---|---|
| 1 | **按 kind 的投影集一致** | 每个 key 在它**该有**的投影里都存在；同一身份不得两行活行 | ✅ 能跑；**不存在三种投影齐的 kind**（user = 行+图，五类内容 = 行+向量） |
| 2 | **墓碑一致** | 三套（`*.rows.del` / `vector_dead.log` / `*.edges.del`）各自合法（行号 < 该段行数、不重复、`seq` 单调）+ 与行段一致 | ⚠️ 能跑但**两头都错**（§2.3） |
| 3 | **提交点一致** | `lengths` == 盘上字节数 | ⚠️ 只在开库那一刻看；`_recover` 会截断使其恒真 |
| 4 | **级联一致** | 删用户后 `dangling_refs == []`（**口径：只针对本次删掉的键**，不是全库） | ⚠️ 实测孤儿 **59/37,236（0.16%）** ⇒ 零悬空 + 例外登记（§4.2） |
| 5 | **版本一致** | 每个 `(key, seq ≤ head)` 恰好一行；`versions.log` 的 `(start_row, n_rows)` 不重叠不空档 | ❌ 待建；今天**恒假**（行段无 `seq` 列） |
| 6 | **时态一致** | `AS OF 0` == 默认读（逐行）；`AS OF s` 与"在 s 那一刻真读一次"的结果逐行相同（后者落成 fixture 基线） | ❌ 待建；今天**不可测** |
| 7 | **跨库一致** | 差集 ⊆ 冻结快照后新增 **且** 每条能在 `raw_index` 找源 **且** 嵌入指纹相同 | ❌ 待建 |
| 8 | **派生索引一致** | 派生结构带 `source_commit_seq`；混合查询报 `min(seq)` | ❌ 待建；今天无该列 |
| 9 | **引用完整性** | DDL 声明 + 连接 `PRAGMA foreign_keys=ON` + 悬空清单 | ⚠️ **8 条 FK 已声明、PRAGMA 已是 ON、`foreign_key_check` 空**；悬空只来自**刻意未声明 FK 的两列**（`pins.source_pin_id` 1,257/1,274、`comments.answer_id` 59） |
| 10 | **派生表 = 源表** | **双向**差集空 + 计数恒等式 | ⚠️ 今天 0 处不同，**无机制**；且只查了单向 |
| 11 | **行 → 源可追溯** | 每行能说出"来自哪个 raw 文件" | ❌ 今天恒假；`found_via` 可回填 ≥65%（spec-6 §2.4），但"谁带进来的"≠"来自哪个文件" |
| 12 | **文本规范化一致** | 行段 / 向量侧 / FTS 侧同一串 | ❌ **357 条**含零宽（charter 附录 A） |
| 13 | **时间戳完备** | 每行至少一个应用时间，且 `updated_at ≥ created_at` | ❌ **`articles` 已有 93 行违反**；`users` 零时间列 |
| 14 | **Scope 一致** | 掩码长度 == 投影上界；`sum(mask)` == 候选实体在该投影的存在数 | ❌ 待建（`corpus_seq == as_of_seq` 是**定义**，不许占一条） |
| 15 | **导出一致** | manifest 的 sha256/rows/schema_version/`annotation_set_hash` 与库内一致 | ❌ 待建（spec-6） |
| 16 | **编码一致** | 查询侧走 `embed_query`；`vector_dim` 双处相等；归一化 | ❌ D1 现在就错（spec-5） |

### 2.1 七条补充（**代码里已有读数，只是没进目录**）

| # | 补充不变量 | 判据 | 今天 |
|---|---|---|---|
| ① | **向量字节数守恒** | `len(vectors.ids) × dim × 4 == vectors.seg` 的字节数 | ✅ 已实现（`_vector_readings`）；真库实测 **82,719 × 128 × 4 = 42,352,128 B** 成立（⚠️ 是**向量行数** 82,719，不是实体数 210,074） |
| ② | **节点映射与边端点一致** | 每条边的两端都在 `nodes.map` 的 `reverse` 里；`nodes_next` > 所有已分配节点号 | ⚠️ 已实现一半（`_edge_readings` 查端点），**`nodes_next` 上界未查** |
| ③ | **孤儿尾字节为零** | 每次 `_begin` **之前** `orphan_tail_bytes() == 0` | ✅ 读数已有（`:2071`），**时机（`_begin` 前）未断言** |
| ④ | **没有"提交过但盘上少了"** | `recovered_short` 为空 | ✅ 读数已有；开库时报告，**未进门禁** |
| ⑤ | **开库后 `_pending` 为空** | `store._pending == {}`（否则第一个写会撞"上一笔还没结束"） | ❌ 未断言（今天只在 `BUSY` 里被间接提到） |
| ⑥ | **墓碑记录合法** | `.del` / `vector_dead.log` 每条：行号 < 该段行数、不重复、`seq` 单调不减；**且文件长度为记录宽度的整倍数** | ⚠️ `.del` 残尾有测试；`vector_dead.log` 与"行号上界"未查 |
| ⑦ | **统计与数据同源** | `stats_seq` 的采集时刻 ≤ 当前 head，且行数与当时的 `committed_rows` 一致 | ❌ 未建（§7） |

### 2.2 第 3 条为什么不算"能违反的陈述"

`_recover` 在开库时按 `lengths` 截断 ⇒ "`lengths` == 盘上字节"**在开库之后恒真**。它是"已经执行过的动作"，不是判据。**能违反的时刻只有两个**：进程运行中（另一个进程截断，见 spec-1 §10.2）、以及开库截断之前（`recovered_short`，即补充④）。

### 2.3 第 2 条：边墓碑的两头错

**冲突**：`graph_gaps` 拿 CSR（**建时跳过死边**）对**全量** `edge_records()` ⇒ 一条封存过的边段一旦墓碑化就报**假缺口**；而 `GraphProjection._keys` 与 `_edge_readings` 走全量 ⇒ 死边仍算"有图投影"（**漏报**）。

**裁定**：三处调用点**同时**改 `live_edge_records()`，**并且**保留第二条对拍（全量 vs 全量）——只改一边会把"误报"换成"漏报"。

---

## 3 `verify(...)` 的签名与代价

### 3.1 今天

`verify(self, key: EntityKey | None = None)`——**只有一个 `key` 参数**。`VerifyReport` 已带 `ok` / `gaps` / `structural` / `checked` / `projections` / `unverified` / `fully_verified`。

**⇒ 冻结门禁今天只能用 `verify()` + `fully_verified` + `checked > 0`。**

### 3.2 本 spec 定义的目标签名

```
verify(scope="full", *, key=None, kinds=None, integrity=False, budget=2000) -> VerifyReport
```

| `scope` | 含义 | 什么时候跑 | 代价 |
|---|---|---|---|
| `batch` | 只验本批写入的 key | 每次提交后 | **随批线性**，与库总量无关 |
| `sample` | 按 kind 分层 + 每 kind 配额 `budget // n_kinds`，**缺省 `budget = 2000`**（定值，不是"如"） | 开库 / 每日 | 固定预算 |
| `full` | 全库 | 门禁 / 发布前 | **154 µs/行**：210k → 32.33 s；10⁶ → ≈2.6 min；10⁷ → **≈26 min** |

- `kinds=None` 的缺省 = **6 个有行段的 kind**（`user`/`question`/`answer`/`article`/`pin`/`comment`）；**不含 `follow`**（图投影没有行段、没有版本行 ⇒ 它由第 2 条的边端点判据覆盖，不参与 `committed_rows` 的求和）。⚠️ v1 写"7 个"，与 spec-1 §3.2 ②b 冲突，以 6 为准；
- `budget` 的分配：`base = budget // n_kinds`，**余数并入 `user` kind**；`VerifyReport.budget` 记**实际抽样条数**（= Σ 各 kind 实际条数），不是输入配额；
- `integrity=True` 另跑 raw 的 CRC 对拍（§5），代价 **I/O 级分钟**（751.9 MiB）；

### 3.3 判据只能引用"哪一条"

**裁定**：报告与门禁必须写清 `scope`（+ `integrity`）。**只写"verify 绿"是无效引用**。

### 3.4 `ok` 与 `fully_verified`（两个都要写定义，不能只引代码）

```
ok             = not gaps and not structural
fully_verified = ok and not unverified and checked > 0
```

- `gaps`：实体级缺口（某 key 在它该有的投影里缺了）；
- `structural`：结构级问题（字节数、CSR、提交点长度）；
- `unverified`：**该验却没接上 provider 的 kind**（不是"没发现问题"，是"没法发现问题"）；
- `checked`：本 run 实际校验的键数。

**裁定**：门禁与 CLI 退出码改用 **`fully_verified`**；`checked == 0` 或 `unverified` 非空时**必须打一行警告**（警告文本以 `unverified:` 开头，便于脚本判）。

**为什么四个量都要**：`ok` 能是 `true` 而 `fully_verified` 是 `false` —— 那正是"我没发现问题"与"我没全验"的区别（charter §3.4 的 D9）。

---

## 4 级联 K1–K6 与例外登记

### 4.1 六条内容（真身在 `cascade.py:11-20`，此处为规范表述）

| # | 规则 | 谁在做 | 判据 |
|---|---|---|---|
| **K1** | 删 U 的 `answers` / `articles` / `pins`（按 `author_id` 找） | 级联层 | 三张表里 `author_id = U` 的行数归零 |
| **K2** | 删 U 的 `comments` | 级联层 | `comments.author_id = U` 归零 |
| **K3** | 删**"挂在 K1 那些回答上的评论"**（别人写的） | 级联层 | 这些 `answer_id` 下不再有评论；**K3 ≠ K2**："他自己写的"与"别人写在他回答下的"是两件事，闭包必须分两格算 |
| **K4** | 删 U 的 `follows` **出边 + 入边** | **引擎**（`delete_many` 用 `incident_edges` 带走） | `follower_id = U` 与 `followee_id = U` 都归零 |
| **K5** | **一个提交点** | **引擎**（`delete_many` 只提交一次） | 整个删除只让 `next_seq` 前进 1 |
| **K6** | 删完**不存在**引用已删实体的行 | 级联层 `references_to()` + `delete_user()` 自检 | `dangling_refs == []`，**口径只针对本次删掉的键**（不是"全库无悬空"） |

**两个必须写进实现的坑**：

1. **K3 没有外键兜底**：`comments.answer_id` **刻意不设 FK** ⇒ 不做 K3，删回答会留下一批孤儿评论（实测 59 条就是这类残渣）；
2. **`_ident` 必须字符串化**：`src_id` 在不同 kind 上是 `int` 与 `str` 混的；不统一成字符串，**K3 一条评论都删不掉，而且什么都不报**（`cascade.py:52-57` 记的就是这个第一版事故）。

### 4.2 非 user 实体的删除（**不许发明级联**）

| kind | 规则 |
|---|---|
| `answer` | **不带走评论**（无 FK；73.4% 悬空是平台常态），但 `note` 必须记"留下了 N 条评论" |
| `question` / `article` / `pin` / `comment` | 只删实体 + `incident_edges` |

**为什么**：K1–K6 是**删用户**的规则；替别的 kind 发明级联 = 未授权的规则。

### 4.3 例外登记（不是缺陷）

实测孤儿 **59 条评论挂在 11 个 404 回答上**——这是**已知删失**：

- 判据是"**零悬空 + 例外登记表**"。登记表**落在 `data/app.db`**（与 `workspace`/`member`/`quota`/`audit` 同库——**不**放 `relational.db`：那张库是"事实层"，例外清单是治理数据，混进去会让重建时的八表对拍多一张不该有的表）**，且必须有 DDL**（v1 把第三列写成散文"为什么是例外"，DDL 写不出来）：

```sql
CREATE TABLE dangling_exception (
  kind      TEXT NOT NULL,          -- 'comment' 等
  src_id    TEXT NOT NULL,          -- 那条悬空行的身份
  ref_kind  TEXT NOT NULL,          -- 它引用了哪一类（'answer'）
  ref_id    TEXT NOT NULL,          -- 那个不存在的目标
  reason    TEXT NOT NULL,          -- 为什么是例外：'gone_410' / 'gone_404' / 'account_destroyed'
  first_seen TEXT NOT NULL,
  PRIMARY KEY (kind, src_id, ref_kind, ref_id)
);
```

- **互校规则**：`verify` 报出的 `dangling_refs` 与这张表做**双向差集**——报表里没登记的 = 新孤儿（红）；登记了但已不悬空的 = 过期条目（黄，要清理）；
- 清零就要删数据，而删数据会毁掉"这条评论曾经存在"的事实——那正是本研究要的。

---

## 5 raw 完好性

| 项 | 内容 |
|---|---|
| 算法 | **`zlib.crc32`**（`crc32c` / `google_crc32c` 本机 ImportError；`crc32` **不是** `crc32c`，口径必须写清） |
| 覆盖 | **只覆盖 raw**（71,812 文件 / 788,410,098 B）——唯一**不可重建**的一半 |
| 清单位置 | `data/crawl/raw_checksum.jsonl`（**JSONL**，每行 `{"name","bytes","crc32"}`，按 `name` 排序；v1 写成 `.json` + "每行"，自相矛盾） |
| 段侧 | 沿用既有"行数 × 行长 + 提交点长度"对拍 ⇒ **不新增检查**；但须诚实引用 `row_segment.py:38-44`（"把长度前缀改小"这类损坏本格式挡不住） |
| 时间基准 | **raw 文件自身的写入时刻**——不是 mm 的提交点（两者无绑定） |
| 批次定义 | **抓取日**：`date(updated_at)`（`Asia/Shanghai`）。⚠️ v1 写"同一 `run_id`"，而 `state.db.tasks` **没有 `run_id` 列**（实测列：`key/kind/user_id/url_token/page/state/status/n_bytes/attempts/note/updated_at/depth`）；清单滞后**一个抓取日**内算正常，跨两日算损坏 |

**判据**：任取 100 个 raw 文件 CRC 与清单一致；篡改一个字节 ⇒ 必须红且**报出文件名**。

---

## 6 `contents` 与三源表

**事实**：37,909 行 = answers 8,386 + pins 18,795 + articles 10,728，**0 处不同**；**235 段被 ≥2 owner 共用**；`content_id = owner_id` 且 `PRIMARY KEY (content_id)` ⇒ 三表**共用 id 空间**（实测区间重叠）。

**三条判据（缺一不可）**：

1. **双向差集**：`contents → 源` 与 `源 → contents` 都为空；
2. **计数恒等式**：`count(contents) == 三表非空正文行数之和`；
3. **id 不碰撞**：三表 `(owner_type, owner_id)` 联合唯一——撞号会让 `INSERT OR IGNORE` **静默丢一行**。

**定位**：这是"**能发现、不能修复**"的判据（charter §1.4 的 B1），不是缺陷。

---

## 7 统计口径、`stats_seq` 与成本常数

**事实（v1 说错了，此处更正）**：`optimizer/stats.py` 里给 mm 用的采集入口是 **`collect_relational(store)`**，它读的是 `MultiModelStore` 的 `<kind>.rows`（`stats.py:494-496`）——**统计不是建在 `relational.db` 上**。⇒ `stats_seq` **就是 mm 的 `seq`**，可比，不需要另立口径。

### 7.1 裁定

1. 统计是**估计**，**不参与** `AS OF`（`AS OF` 读旧版行，而统计永远来自 `head` 那一版）；
2. `EXPLAIN` 必须带 **`stats_seq`，其类型定死为 `(seq INT, collected_at TEXT, rows INT)`**：`seq` = 采集时的 `head`（因此**可比**），`collected_at` 是墙钟（ISO-8601 带偏移，仅用于展示），`rows` 是采集时的表行数；
3. 报告引用计划时必须同时引用 `stats_seq.seq`；
4. **载体**：`stats_seq` 是 `EXPLAIN` 输出的**一个顶层键**（不是 SQL 注释、不是另一张表）。

### 7.2 成本常数按内核给

**事实**：`cost.py` 的常数取自**线 3/4 的 numpy 内核**，而 mm 的 `pre`/`post` 两条腿用**同一个纯 Python `_cosine`** ⇒ 真实比值 **1:1**，模型却按 6.2:1 算；模型给翻转点 `13,383`，真值 ≈ `n_live`。

| kernel | `PRE_MS_PER_VEC` | `BRUTE_MS_PER_VEC` | 翻转点 |
|---|---|---|---|
| `numpy`（线 3/4，**沿用现值，不动**） | `6.80e-3` | `1.10e-3` | `0.162 × n_live` |
| `python`（mm，**新增**） | `≈11.9e-3`（128 维实测） | `≈11.9e-3`（同内核，**比值 1:1**） | **≈ `n_live`** |

**裁定**：`hybrid_score_costs(..., kernel=…)`；**不动** `BRUTE_MS_PER_VEC = 1.10e-3`（被 `test_optimizer_cost.py` 的信封夹住，且对线 3/4 是对的）；**排在 memmap 改造之后**（否则是给一个即将消失的内核标定）。

---

## 8 崩溃矩阵的读数约定

### 8.1 五个观察点（本 spec 定义；`stage` 参数必须映射到它们，映射表写进 plan）

| # | stage | 位置 | 这一格该验的是 |
|---|---|---|---|
| 1 | `after_append` | 数据已追加 + fsync，指针**未**翻 | 回滚后 `orphan_tail_bytes() == 0` |
| 2 | `after_flip` | 指针已翻，**索引未改、墓碑未写** | 重开后**同身份不得两行活行**；`verify` 不得报"缺投影" |
| 3 | `after_index` | 索引已改，**墓碑未写**（spec-1 H1 之后墓碑在 2 之前，此格变为"墓碑已写、索引未改"） | 行可见性正确；索引可重建 |
| 4 | `after_tombstone` | 墓碑已写 | 死行不可见；`AS OF` 边界正确 |
| 5 | `during_recover` | 开库截断中途 | `recovered_short` 记录正确；截断后 `lengths` 与实际一致 |

> ⚠️ spec-1 H1 把墓碑写入**移到翻指针之前** ⇒ 第 2 与第 3 格的内容会互换。**矩阵必须在 H1 落地后重算一遍**，不许沿用旧表。

### 8.2 每格三个读数

| 读数 | 绿的条件 |
|---|---|
| `orphan_tail_bytes()` | == 0（回滚真的发生了） |
| `recovered_short` | 为空（没有"提交过但盘上少了"） |
| `verify()` | 绿，且 `fully_verified` 真 |

### 8.3 口径

矩阵的崩溃是**进程级 kill**（页缓存还在）。**断电**不在覆盖范围——提交点只保证原子、不保证断电后存活（charter I2）。这句写进矩阵表的题注。

规模：**3 个注入钩子 × 5 观察点 × 2 个模型（行 / 边）= 30 格**。

---

## 9 损坏注入（三条，必须各红一次、各绿一次）

| # | 注入 | 必须报出什么 |
|---|---|---|
| 1 | 篡改某段一个字节 | 报**文件名 + 位置**（靠 §5 的 CRC 或行长度对拍） |
| 2 | 把某 `.del` 截成非整条（1–3 B 残尾） | 报残尾长度；**不许静默截掉** |
| 3 | 删掉一份 CSR（`follow.in` / `follow.out`） | 报"CSR 与边段不符"，且级联判据仍绿（CSR 是派生结构） |

---

## 10 明确不做

| 不做 | 为什么 |
|---|---|
| 增量 `verify` 的"聪明"版本 | 三条命名读数已够；再加"局部可信"的绿等于把口径搞复杂 |
| 段级 CRC | 段已有"行数×行长"对拍；给 319 MB 段加 CRC 的收益不抵成本 |
| 修 `contents` 的 id 空间 | 要改 DDL 与 37,909 行（charter §8） |
| 给 `comments.answer_id` 补 FK | 孤儿是**平台语义**，补 FK 会禁掉合法数据 |
| 统计参与 `AS OF` | 会把"计划"变成时态对象，成本远高于收益 |

---

## 11 与 spec-1 / spec-5 的接口

| 接口 | 谁定义 | 谁消费 |
|---|---|---|
| `committed_rows`（可见性水位） | spec-1 §10 | 本 spec 第 3、7 条 |
| `vector_dead.log`（`row, born, dead`） | spec-1 §4 | 本 spec 第 2、6 条、补充⑥ |
| `versions.log`（进 `lengths`） | spec-1 §6 | 本 spec 第 5 条 |
| `min(seq)`（派生索引） | spec-1 §9 | 本 spec 第 8 条 |
| FTS 索引的 `source_commit_seq` | **spec-5 §4.3** | 本 spec 第 8 条 |
| 向量字节数守恒 | 本 spec 补充① | spec-5 §4.1（memmap 视图的前提） |

## 12 判据五原则（本 spec 专属）

1. `verify` 的每条判据必须能**单独**红（造一条只违反它的数据）；
2. 门禁只认 `fully_verified`；
3. 崩溃矩阵每格三读数，且 **H1 落地后重算**（§8.1 的注）；
4. 损坏注入三条各红各绿；
5. 报告引用必须写清 `scope` 与 `integrity`。

## 13 本轮不开放（原"开放项"已全部落到正文）

| 原开放项 | 处置 |
|---|---|
| `verify` 抽样策略 | **已定**：§3.2 按 kind 分层 + 每 kind 配额 `budget // n_kinds` |
| `sample` 预算与 `head` | **已定**：`budget = 2000`，只抽 `≤ head` 的行 |
| `stats_seq` 字段 | **已定**：§7.1 `(collected_at, rows)` |

**补充⑤（`_pending` 为空）的适用条件**——v1 把它写成"留到 spec-1 定稿后确认"，**已由 spec-1 答完**：

- spec-1 §10.2 **不承诺** `--read-only`（那个模式不存在）；
- spec-1 §13 已定义 `recover="report"` 的 no-truncate 打开方式。

⇒ **裁定**：⑤ 只在 `recover="truncate"`（缺省）的打开模式下断言；`recover="report"` 只读打开时，⑤ 改为**警告**（因为那种打开本来就允许看到别人未提交的尾巴）。**没有未定项了。**
