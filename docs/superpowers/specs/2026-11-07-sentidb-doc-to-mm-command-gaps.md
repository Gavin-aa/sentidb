# doc 库命令在 mm 库里的缺口盘点

**日期**：2026-11-07
**性质**：盘点（review）。**不是 spec，不改任何契约**；结论只用于决定"下一步做哪几条命令"。

---

## 0. 一句话结论

**17 条 doc 命令里，8 条在 mm 侧没有对位物。其中 6 条是"我们没做"，2 条是"mm 现在做不到"。**

| 类别 | 条数 | 命令 |
|---|---|---|
| **A 只是没做出口**（引擎已齐） | 3 | `rebuild`、`verify`（doc 无此命令，同类）、`import`（就本仓的知乎数据而言） |
| **B 能做，但要先定契约** | 3 | `import`（任意 JSONL）、`events`、`timeline` |
| **C mm 里没有可承载的对象** | 2 | `explain`、`compact` |
| **D 本来就不该有** | 1 | `migrate` |

（`verify` 不在那 8 条里 —— 它和 `mm-verify` 是同一类缺口，一并记在这里免得下次又漏。）

---

## 1. 两个命令族的划分

注册表 **41 条 = 17 条 doc + 24 条 `mm-*`**。

判据不是"新旧"，是**库域**（`D-22` / `D-27`）：`mm-` 表示**这条命令不操作 doc 库**——要么打 `--store`（多模型语料库），要么打 `app.db`（旁路库）。可红判据 = 每条 `mm-` 命令的参数表里必须出现 `--store` 或 `--app-db` 之一。

| | doc 族（17） | mm 族（24） |
|---|---|---|
| 库域参数 | `--data-dir` | `--store` / `--app-db` |
| 存储引擎 | `Engine` / `SegmentDirectory` | `MultiModelStore` |
| 提交点 | 段目录自身的提交 | `commit.json` |
| 状态 | **被裁定为"读旧库的迁移工具"**，不再接收新数据 | 唯一落库去处 |

那条裁定的原文（`docs/superpowers/specs/2026-09-29-sentidb-multimodel-architecture.md` §"两个引擎"）：

> **`MultiModelStore` 是唯一的库。`commit.json` 是它唯一的提交点。**
> **`SegmentDirectory` 保留，但降级为"读旧库的迁移工具"，不再是任何写入路径的提交点。**
> 旧 `Engine` / `SegmentStore` 在 Task 14 之后退役。

**这句话是本文最重要的一句**：doc 族那 17 条命令**不是待迁移的欠账**，它们服务的库已经停止接收新数据。所以"doc 有、mm 没有"本身不等于缺陷。真正要问的是**那个能力在 mm 里还存不存在**，这正是下文四类的分法。

---

## 2. 逐条对位表

### 2.1 有对位的（9 条）

| doc | mm | 备注 |
|---|---|---|
| `info` | `mm-info` | **不是别名**：`info` 看 doc 库的 `--data-dir`，`mm-info` 看 `--store` |
| `query` | `mm-query` | |
| `hybrid` | `mm-hybrid` | |
| `relational` | `mm-relational` | doc 侧是关系表读写；mm 侧多了"按主码看一条" |
| `search` | `mm-vector --similar` | 语义 top-k，同义 |
| `update` | `mm-corpus-update` | |
| `delete` | `mm-corpus-delete` | mm 侧只对语料实体；`user` 走既有级联 |
| `analyze` | `mm-stats`（部分） | 列直方图在；"统计落盘"那套没搬（mm 的统计是现算的） |
| `segments` | `mm-stats`（部分） | 索引数 / 孤儿尾巴读数在；"段目录清单"这种形态没搬 |

### 2.2 没有对位的（8 条，外加 `verify`）

| doc | mm 侧现状 | 类别 |
|---|---|---|
| `import` 批量装载建库 | 库里有 `loader.load_all_multimodel`，**没有 CLI** | A（就知乎 raw 而言）/ B（任意 JSONL） |
| `rebuild` 重建派生结构 | 引擎有 `MultiModelStore.rebuild_indexes()`，**没有 CLI** | A |
| ——（doc 无此命令） | 引擎有 `MultiModelStore.verify()`，**没有 `mm-verify`** | A |
| `events` 列事件 | **无**。`multimodel.py` 里 `event` / `事件` 零命中 | B |
| `timeline` 事件时间线 | **无**（同上） | B |
| `docs` 列文档 | 部分 = `mm-relational --kind`；**"按事件看文档"没有**（依赖 `events`） | B（依赖） |
| `explain` 查询计划 | **无**。它解释的是 IVF 的 `nlist` / `nprobe` / `recall_target` | C |
| `compact` 压缩段 | **无**。`multimodel` 里 `compact` 只在注释里被提过一次 | C |
| `migrate` 布局迁移 | **无对位**，且它是 doc 布局 v1→v2 的迁移 | D |

---

## 3. 四类逐一说明（每条都带可核对的证据）

### A. 只是没做出口

引擎或库函数**已经写好、有判据、在被别处调用**，缺的只是一层 CLI 外壳。

**`rebuild`** —— `MultiModelStore.rebuild_indexes()` 是正经 API：关掉并删掉全部 `idx-*.btree`，再从行段重建，返回写进去的条目数；它带 `_refuse_write` 守卫（只读句柄会拒）。**没有 `mm-rebuild`。**

这条不是"锦上添花"，它有真实需求：索引里指向墓碑行的旧条目**读路径只能跳过、谁也不会再回收**（`index_entries()` 的 docstring 就是这么写的）——于是"没下掉"不改结果、只让索引每换一行就长一条。回收它的唯一手段就是 `rebuild_indexes()`，而今天没有命令能触发它。

**`verify`** —— `MultiModelStore.verify()` 返回 `VerifyReport`（结构缺口 + 逐实体缺口）。它是我在 `mm-snapshot` 那轮唯一能判定"快照缺的是派生索引、不是数据"的手段，**但只能用 Python 调，没有 CLI**。

**`import`（就本仓的知乎数据而言）** —— `loader.load_all_multimodel(store, raw_dir, embedding=…, seal=False)` 完整可用：先合并后写、每个实体一次 `put`、`follows` 走 `put_edge`、`contents` 派生。我实测用它把 `data/crawl/raw/` 里 40 个账号（324 份录制）装成一个库：用户 1139、回答 84、问题 84、文章 178、想法 271、关注边 1151。

**它今天只被 `scripts/make_mm_demo.py` 调用** —— 也就是说，除了演示脚本，**没有任何受支持的入口能批量建一个 mm 库**。我每次造调试数据都得写一个临时 Python 脚本。

### B. 能做，但要先定契约

这三条**不是工作量问题，是"没有答案"问题**。

**`import`（任意 JSONL）** —— mm 库**没有"文档"这个概念**：它只有 kind + 一份声明好的列（`create(schema=…)`）。自定义 schema 是支持的，所以技术上完全可行。

但缺两样：

1. **一行 JSONL 怎么声明自己是哪个 kind、有哪些列** —— 没有这个契约，"导入"就无从下手；
2. **kind 必须在 `create()` 时一次声明完**（`schema.json` 里那一份；引擎没有 `add_kind`）。所以"先导入、再想 schema"这条路不存在。

**`events` / `timeline`** —— 事件引擎是**存储无关**的：`EventEngine`（`src/sentidb/events/engine.py`）的入口是 `add_document(doc_id, vector, timestamp)`，它不认任何库。doc 侧之所以能用，是因为 `SentiDB` 在 `_insert` 里把"本文档的向量 + 时间"喂给它。

mm 里向量（可向量化的实体）与时间（`created_at`）都有，**理论上把两者喂进去就能跑**。但先要回答三件事：

| # | 要回答的问题 | 为什么 mm 比 doc 难 |
|---|---|---|
| 1 | **哪些 kind 算"文档"** | doc 库里只有一种记录（document）；mm 有 5 种实体，`user` 显然不算 |
| 2 | **多版本实体用哪一版的向量** | doc 库没有"同一条被重新观测"这回事；mm 里同一个 key 有 v1/v2… |
| 3 | **事件归属要不要持久化** | doc 库是纯派生（重开重放重建）；mm 里如果要存，就得设计落在哪、与 `commit.json` 什么关系 |

`docs` 的"按事件看文档"就是被这三条挡住的。

### C. mm 里连可承载的对象都没有

这两条**不是"补个命令"，是要先补底层能力**。

**`explain`** —— 它解释的是 ANN 索引的计划选择：候选逐条列出、每条为什么没被选中，参数是 `nlist` / `nprobe` / `recall_target` / `consistency`。

```
在 src/sentidb/multimodel.py 里搜 nlist | nprobe | ivf | recall_target ⇒ 零命中
```

**mm 没有 ANN 索引**，向量检索是暴力扫。所以 `explain` 在 mm 里**没有可解释的对象**——做一个出来只会打印一张写死的表，而 doc 侧那条命令的 docstring 特意警告过"绝不能打印一张写死的表"，且有用例钉着"计划与真正执行的是同一个 `_resolve_plan`"。

⇒ 要 `mm-explain`，得先给 mm 做索引。那是另一个项目。

**`compact`** —— 需求是真的，机制没有：

| 现象 | 证据 |
|---|---|
| 死向量记录只增不减 | `VECTOR_DEAD`（`vector_dead.log`）只被 append 与读取，**从不截断、从不重写** |
| 索引旧项只在重建时清 | `index_entries()` 的 docstring：指向墓碑行的旧条目"谁也不会再回收" |
| 段合并只有一处、且只服务图 | `seal_graph()` 封边段；**没有通用段重写 / 合并** |

⇒ 库只增不减。要 `mm-compact` 得新写"重写段 + 推进提交点 + 重建索引 + 崩溃安全"这一整块，不是补命令。

### D. 本来就不该有

**`migrate`** —— 它是 **doc 库布局 v1→v2**（把 `vectors.seg` / `tombstones.log` 迁进分段布局、把旧文件归档进 `v1_legacy/`）的迁移。mm 库没有这个布局问题，所以不适用。

**"doc 库 → mm 库"的迁移：不需要做，但要记一条风险。**

- **不需要**：本仓真正的迁移路径是「`data/crawl/raw/` → `MultiModelStore`」，对拍物是 `data/relational.db`（裸 `sqlite3` 只读当真值）。这条已经做过并有脚本（`scripts/migrate_line5_task14.py`）。原始录制还在盘上，**重装比迁移更可靠**。
- **风险**：如果某份语料**只存在于 doc 库里、原始 JSONL 丢了**，那么它今天没有出路（`timeline` / `events` 那套还能读旧库，但数据不会进 mm）。本仓不是这种情况。

---

## 4. 反方向：mm 有 24 条，doc 从来没有

这一层是**账号 / 工作区 / 权限 / 审批 / 审计 / 配额**，doc 库完全没有对应物：

```
mm-account / mm-login / mm-logout
mm-workspace / mm-ws-add / mm-ws-remove / mm-request
mm-audit / mm-quota / mm-config
mm-snapshot / mm-stats / mm-info
mm-status / mm-version / mm-history
mm-query / mm-hybrid / mm-relational / mm-vector / mm-graph
mm-corpus-add / mm-corpus-update / mm-corpus-delete
```

所以这不是单向丢失：**丢了 8 条，多了 24 条**，且多出来的那 24 条里有 9 条（账号/区/申请/审计/配额/配置）是 doc 时代根本不存在的产品层。

---

## 5. 三个风险（按严重度）

| # | 风险 | 说明 |
|---|---|---|
| **1** | **批量建库没有受支持的入口** | 只有 `make_mm_demo.py` 一个脚本在调 `load_all_multimodel`。要重建线上那种规模的库，今天只能写临时脚本。这是 A 类里最该先补的 |
| **2** | **库只增不减** | 死向量、墓碑索引项都不回收。短期无感，长期是"库越来越大、读越来越慢、只能重建" |
| **3** | **引擎能力没有可观测入口** | `verify()` / `rebuild_indexes()` 都只能从 Python 调。排查问题时（比如我判 `mm-snapshot` 缺索引那次）只能用一次性脚本 |

事件层（`events` / `timeline`）不在风险表里：它丢的是**分析能力**，不是**运维能力**，而且它是被 B 类的三个契约问题挡住的，不是被工作量挡住的。

---

## 6. 建议的补法（四批，按性价比）

| 批次 | 内容 | 成本 | 前置 |
|---|---|---|---|
| **第一批** | `mm-import`（知乎 raw）、`mm-verify`、`mm-rebuild` | 低（引擎全齐，只加 CLI 外壳 + 六处清单 41→44） | 无 |
| **第二批** | `mm-import` 支持自定义 schema 的 JSONL | 中（要先定"一行 JSONL 怎么声明 kind 与列"这个契约） | 第一批 |
| **第三批** | `mm-compact`（回收死行 / 死向量 / 墓碑索引项） | 高（段重写 + 提交点 + 索引重建 + 崩溃安全） | 无（但要独立 spec） |
| **第四批** | 事件层（`mm-events` / `mm-timeline`） | 高（先定 B 类那三个契约） | 无 |
| **之后** | `mm-explain` | 取决于是否给 mm 做 ANN 索引 | 索引 |

**每批的判据方向**（写 plan 时展开）：

- `mm-import`：同一个 `raw_dir`，`mm-import` 装出来的库与 `loader.load_all_multimodel` 直接调用的结果**逐列相等**（这条同时防止"CLI 里另写一份装载逻辑"）。
- `mm-verify`：退出码按 `VerifyReport` 分档（`ok` ⇒ 0；有缺口 ⇒ 非 0 且逐条点名）；**只读**（`head` 与 `audit` 行数不变）。
- `mm-rebuild`：索引条目数在重建前后**从"含墓碑旧项"变成"只含活行"**；**只读句柄必须拒写**（沿用 `_refuse_write` 那条既有语义）。
- `mm-compact`：压缩前后 `live_rows` 逐列不变、`verify().structural == ()`、未被引用的死记录减少；**中途 kill 后重开仍能恢复**。

---

## 7. 证据索引（怎么复核）

| 结论 | 去哪看 |
|---|---|
| 41 = 17 + 24，且两份清单集合相等 | `tests/test_cli.py` 的 `names` 硬清单（断言与注册表相等，所以它是权威事实） |
| doc 族被裁定为迁移工具 | `docs/superpowers/specs/2026-09-29-sentidb-multimodel-architecture.md` §"两个引擎"的裁定块 |
| `mm-` 判据 = 不操作 doc 库 | `DECISIONS.md` 的 `D-27` |
| `rebuild_indexes()` / `verify()` 存在但无 CLI | `src/sentidb/multimodel.py` 里的同名方法 |
| 批量装载可用 | `src/sentidb/relational/loader.py` 的 `load_all_multimodel`；唯一调用方 `scripts/make_mm_demo.py` |
| 事件引擎存储无关 | `src/sentidb/events/engine.py` 的 `EventEngine.add_document(doc_id, vector, timestamp)` |
| mm 没有事件层 | `src/sentidb/multimodel.py` 里 `event` / `事件` 零命中 |
| mm 没有 ANN 索引 | `src/sentidb/multimodel.py` 里 `nlist` / `nprobe` / `ivf` / `recall_target` 零命中 |
| 死向量只增不减 | `vector_dead.log`（`VECTOR_DEAD`）只被 append 与读取 |
| schema 必须在建库时声明 | `MultiModelStore.create(schema=…)`；没有 `add_kind` |
| 已有迁移路径 | `scripts/migrate_line5_task14.py`（`data/crawl/raw/` → mm，对拍 `data/relational.db`） |

**本盘点不含行号**：本仓已经为"坐标假"付过多次代价，能引名字就引名字。

---

## 8. 一句话收尾

doc 族剩下的 17 条命令**不是欠账**——它们服务的库按裁定已经只作"读旧库的迁移工具"。

真正要补的是**能力**，不是**命令**：批量建库（A）、回收（C）、事件层（B）。其中只有 A 类是"今天就能做、成本很低"的。
