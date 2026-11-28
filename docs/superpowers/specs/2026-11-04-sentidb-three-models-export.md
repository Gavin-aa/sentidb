# 三模型的独立出口：`mm-vector` 与 `mm-graph`（子项目 0.5）

**日期**：2026-11-04
**前置**：plan-2 已合并入 `master`；子项目 0（`docs/superpowers/specs/2026-11-04-sentidb-admin-read-surfaces.md`）已落地六条只读表面，注册表 **34 条**（`mm-audit` / `mm-quota` / `mm-relational` 已加入）。
**本 spec**：注册表 **34 → 36**。

---

## 1. 问题（实测，逐条给证据）

「多模态」在本项目里指**三种数据模型共享一个提交点**（`MultiModelStore` + `commit.json`）。建构很扎实，但**利用瘸了两条腿**：

| 模型 | 建构 | 独立出口（能单独用它吗） |
|---|---|---|
| 关系 | ✅ 行段 + 声明索引 | ✅ 子项目 0 的 `mm-relational`（在此之前**零出口**：`all_rows` 只在 `mm-info` 里数个数） |
| **向量** | ✅ `vectors.seg` / `get_vector` / 打分内核 / IVF | **❌ 零独立出口** |
| **图** | ✅ `follow.edges/.in/.out` + `out/in_neighbors` | **❌ 只有一跳** |

### 1.1 向量：只能跟图条件**捆绑**出现
```
$ mm-query 'FIND answer FOLLOWING "u1" WHERE voteup_count > 0 TOP 10'
错误：这条语句没有向量条件：SIMILAR "…" 或 VECTOR … 二选一

$ mm-hybrid --follower u1            ← 缺 --query 直接是 argparse 用法错误
```
⇒ **「全库最像这句话的 10 条回答」今天做不到。**

### 1.2 图：**多跳在 mm 侧没有实现**（不是"没出口"）
```
mm 侧（multimodel.py）：out_neighbors / in_neighbors（一跳）、edge_count、seal_graph、edge_relations
git grep -cE 'bfs|shortest_path' -- src/sentidb/multimodel.py src/sentidb/querylang.py   ⇒ 0
```
而 `src/sentidb/graph/traverse.py`（7 KB，`bfs` + `shortest_path`）**绑的是 doc 侧的旧引擎**：
```
traverse.py:  from sentidb.storage.csr import checked_i64, checked_int
test_traverse.py:  from sentidb.storage.graph_segment import GraphSegment
```
⇒ **那份实现不能直接复用**（节点是 `int` + `GraphSegment`，而 mm 是 `EntityKey` + 自己的边段）。**但它的语义与教训必须继承**（见 §3.2 的 G110）。

### 1.3 用户视角的后果
| 问法 | 今天 |
|---|---|
| "u1 写的赞 > 100 的回答" | ✅ `mm-relational` |
| **"和这句话最像的 10 条回答"** | **❌** |
| **"u1 关注的人再关注的人写了什么"** | **❌** |
| "u1 的关注里、赞 > 100、最像这句" | ✅ `mm-query` |

⇒ 恰好是**最直觉的两个问法**没有出口。

---

## 2. 新增的两条命令

| # | 表面 | 模型 | `--store` | `--app-db` | 语义 |
|---|---|---|---|---|---|
| 1 | `mm-vector` | 向量 | 必需 | 可选 | **纯向量 top-k**：按相似度排序返回实体，**不需要任何图条件** |
| 2 | `mm-graph` | 图 | 必需 | 可选 | **多跳**：BFS 分层（`--from` + `--hops`）/ 最短路（`--path A B`） |

命令计数 **34 → 36**；`mm-*` **17 → 19**。`mm-query` / `mm-hybrid` **一个字不改**（它们的"三必填"是**混合查询的定义**，不是缺陷）。

---

## 3. 契约

### 3.1 `mm-vector`
```
mm-vector --store DIR (--similar TEXT | --vector "0.1, 0.2, …")
          [--kind KIND] [-k N] [--workspace WS_ID]
          [--embedding {hash,bge}] [--app-db PATH]
```
- **向量来源二选一**：`--similar`（文本，需要模型算向量）或 `--vector`（直接给，**不需要模型**）。两个都给或都不给 ⇒ **3**。
- `--kind` **可选**：给了只在该 kind 内检索；不给 ⇒ **跨全部 kind**（输出带 `kind` 列区分）。
- `-k` 默认 **10**；`-k 0` ⇒ 只出计数。
- 输出列：`score / kind / src_id / 摘要`（摘要取该 kind 的文本列，口径与 `mm-relational` 同一套）。
- **只返回活行**：墓碑与已删实体不出现（向量段里的死项要按既有可见性口径排除 —— 复用 `n_live` 那一套，不自己数）。
- **没有模型却给了 `--similar`** ⇒ **3** + 「这条命令要用文本算向量，需要 `--embedding`；或者改用 `--vector` 直接给向量」。**不许静默降级成 `--kind hash` 之类**。
- `--workspace WS_ID` ⇒ 只在该区成员集内（权限同 `mm-query --workspace`：owner / 收到 `shared` / admin）。
- ⚠️ **D-54 同类陷阱（必须登记在输出里）**：`--workspace` 的过滤发生在 **top-k 之后** ⇒ 区内成员若不在全库 top-k 里会看不到。本轮**不改**这个语义（改它等于把"取景"变成"先过滤"，是另一条路），但**必须在 `--workspace` 生效时于输出里给一行**：`⚠️ 区外成员可能占用 k 的名额（D-54）`。

### 3.2 `mm-graph`
```
mm-graph --store DIR (--from TOKEN --hops N | --path A B --max-depth N)
         [--relation follow] [--direction out|in|both] [--app-db PATH]
```
- 两种模式**二选一**（都给 / 都不给 ⇒ **3**）：
  - **分层**：`--from TOKEN --hops N` ⇒ 从该用户出发，按跳输出可达节点集；
  - **最短路**：`--path A B --max-depth N` ⇒ 输出一条最短路径或"没有路径"。
- `TOKEN` 是**人能读的 `url_token`**（与 `FOLLOWING` 同口径），内部解析成 `EntityKey('user', token)`。
- `--direction` 默认 `out`（关注的方向）；`in` = 粉丝方向；`both` = 无向。
- `--relation` 默认 `follow`（今天只有这一种；参数保留给将来）。
- **`--hops` 上限 6、`--max-depth` 上限 6**（防爆）；`0` ⇒ 只有起点自己；负数 / 超上限 ⇒ **3**。
- **只读**：不写任何东西（不写审计、不建段、head 不变）。

#### ⚠️ 口径必须写死：分层 = **最短距离恰好 k**
这是 `graph/traverse.py` 与 `tests/test_traverse.py` 用一整轮换来的一条（计划里的 **G110**）：

| 量 | 定义 | 差别 |
|---|---|---|
| "恰好 k 步可达" | 长度**恰好** k 的路径的终点（起点可再现、同一节点可在多跳重复计数） | 错的那个 |
| **"最短距离恰好 k"** | 每个节点只出现一次，落在它**第一次到达**的那一层 | **本命令的语义** |

**两者在真数据上差 1,145 个节点**（`tests/test_traverse.py` 的 docstring 原文）。⇒ `mm-graph` 的分层**必须**是后者，且**必须有一条判据专门区分这两者**（见 §5 G3）。

#### 边界
| 情形 | 行为 |
|---|---|
| `--from` 的用户不在库里 | 退出 **1** + 「总库里没有 user/TOKEN」 |
| `--hops 0` | 只返回起点自己（第 0 层），退出 **0** |
| A == B（最短路） | 路径就是 `[A]`（长度 0），退出 **0** |
| 在 `--max-depth` 内没有路径 | 退出 **0** + 「在 N 跳内没有路径」（**合法结果，不是错误**） |
| 端点不存在（最短路） | 退出 **1** |

---

## 4. 不许做的事

| 不做 | 理由 |
|---|---|
| 改 `mm-query` / `mm-hybrid` 的必填语义 | 那是**混合查询的定义**；本 spec 用**两条新命令**给独立出口 |
| 让 `mm-vector` 在没有模型时静默降级 | 会给出**假读数**（用错的模型算出来的相似度看起来一切正常） |
| 复用 `src/sentidb/graph/traverse.py` 的**代码** | 它依赖 `storage/csr.py` + `GraphSegment`（doc 侧退役引擎）；**复用它的语义，不复用它的实现** |
| 辅 `--workspace` 的过滤提前到 top-k 之前 | 改的是取景语义（D-54），属另一条 |
| 写任何东西 | 两条命令都只读 |
| 给 `mm-graph` 做入度/出度的统计报表 | 本轮只要分层与最短路 |

---

## 5. 判据（每条给"改错哪一行会红"）

### `mm-vector`
| # | 判据 | 红了长什么样 |
|---|---|---|
| V1 | `--similar` 与 `--vector` **二选一**：都不给 ⇒ **3**；都给 ⇒ **3** | 缺省成某个来源 ⇒ 红 |
| V2 | **没有模型 + `--similar`** ⇒ **3** + 提到 `--embedding` / `--vector`；**不回退到别的模型** | 静默用 hash 算 ⇒ 返回一堆"看起来正常"的结果 ⇒ 红（**假读数**） |
| V3 | **拓扑正确**：造 3 条向量已知的实体，`--vector` 给其中一个的向量 ⇒ 它自己排第一、score 最高 | 打分方向反了 / 未归一 ⇒ 红 |
| V4 | `-k` 语义：`-k 2` ⇒ 恰好 2 行且是前 2 名；`-k 0` ⇒ 0 数据行 + 计数 | 把 `-k 0` 当"不限" ⇒ 红 |
| V5 | **只返回活行**：删掉第一名（墓碑）⇒ 它不出现，第二名顶上来 | 从向量段直接吐死项 ⇒ 红 |
| V6 | `--kind` 过滤：`--kind answer` ⇒ 只有 answer；不给 ⇒ **跨 kind** 且输出带 `kind` 列 | 不给 kind 时只查一个 kind ⇒ 红 |
| V7 | `--workspace` 作用域：区内 1 条 vs 全库 5 条；且 **输出了 D-54 的提示行** | 漏过滤 / 漏提示 ⇒ 红 |

### `mm-graph`
| # | 判据 | 红了长什么样 |
|---|---|---|
| G1 | 模式二选一：都不给 / 都给 ⇒ **3** | 缺省成某一种 ⇒ 红 |
| G2 | **分层基本形状**：A→B→C 的单链、`--hops 2` ⇒ 第 0 层 {A}、第 1 层 {B}、第 2 层 {C}；`--hops 0` ⇒ 只有第 0 层 | 层号错位 / 漏第 0 层 ⇒ 红 |
| **G3** | **"最短距离分层" vs "恰好 k 步可达"必须分开**：造一个 A→B、A→C→B 的图（B 有两跳可达但最短 1 跳）⇒ **B 只出现在第 1 层**，不出现在第 2 层 | 写成"每层重算 k 步可达" ⇒ B 在第 2 层也出现 ⇒ 红（**这正是 G110 的那个错**） |
| G4 | **与独立实现对拍**：把边导出到临时 SQLite，用 `WITH RECURSIVE` 算"每个节点的最短距离"作真值，与 `mm-graph` 的分层**逐层逐条**比对（含环、孤立点、自环） | 自己跟自己对拍只能证明"两条路一样错" ⇒ **必须独立实现** |
| G5 | 最短路：`--path A C` 在有路径时给出**一条**最短路径（长度等于 G4 真值里的距离）；`A == B` ⇒ `[A]` | 给出非最短路径 ⇒ 红 |
| G6 | **无路径** ⇒ **0** + 「在 N 跳内没有路径」（合法结果）；端点不存在 ⇒ **1** | 把"没路径"当错误（退 1）⇒ 红；把"端点不存在"当空结果 ⇒ 红 |
| G7 | `--direction in` 与 `out` **互为反向**：A→B 在 `out` 里 A 能到 B；同一图 `--direction in` 从 B 出发能到 A | 忽略 direction 参数 ⇒ 红 |
| G8 | `--hops` / `--max-depth` 的边界：`0` ⇒ 只起点；`7` ⇒ **3**；负数 ⇒ **3** | 无上限（可被 10 万条边打爆）⇒ 红 |
| G9 | **只读**：跑前后 `head` 不变、`audit` 行数不变、磁盘无新文件 | 建了段 / 写了审计 ⇒ 红 |

### 横切
| # | 判据 | 红了长什么样 |
|---|---|---|
| X1 | 注册表 **36**：docstring「**三十六**」/ epilog「**十九条 mm-***」/ `main()` 可用列表 / `add_parser` / `set_defaults(handler)` / `names` 与 `without_embedding` 两份**手写**清单 | 任一处漏改 ⇒ 红 |
| X2 | **R7**：两条命令都带 `--store`（`without_embedding` 的归属由实现者按该清单的既有语义判定，并在报告里说明算出来的数） | 少参数 ⇒ 红 |
| X3 | `--app-db` 与登录：`mm-` 一律要求登录（`--init` / `mm-login` / `mm-logout` 三条豁免之外）⇒ 未登录跑这两条 ⇒ **3** | 漏门 ⇒ 红 |

---

## 6. 已知限制（登记，不修）

| 限制 | 说明 |
|---|---|
| `mm-vector --workspace` 的 D-54 名次预算 | 过滤在 top-k 之后 ⇒ `-k` 要够大；本轮只给提示行，不改语义 |
| `mm-graph` 的跳数上限 6 | 防爆的硬上限；要更深得先有"按需分页/剪枝"的设计 |
| `mm-graph` 只支持 `follow` | `edge_relations()` 今天只有一种；参数保留 |
| 最短路**只给一条** | 等长多解时不列全部（列全部会让人以为"都是最优"） |
| `mm-vector` 的 IVF | 走哪条索引由既有执行器决定；本 spec 不新增索引策略 |

---

## 7. 与既有文档的关系

- **不改** `mm-query` / `mm-hybrid` 的任何判据。
- **不改** 子项目 0 的六条表面。
- `D-54`（取景在 top-k 之后）**继续成立** ⇒ V7 是它的守护者。
- `D-59 ⑧`（读命令不写审计）**继续成立** ⇒ G9 是它的守护者。
- `R7`（`mm-` 前缀）⇒ X2。
- `graph/traverse.py` 的 **G110 教训**（分层 = 最短距离恰好 k）**被本 spec 继承** ⇒ G3 是它的守护者。
