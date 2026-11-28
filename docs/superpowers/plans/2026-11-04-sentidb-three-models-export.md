# 三模型的独立出口：`mm-vector` 与 `mm-graph`（子项目 0.5）

> **执行方式**：本计划由主控撰写，**执行交给 subagent，一个 Task 一个**。
> 每步必须有**能红的行为判据**（charter §9 五原则），不许写成报告句。
> **写完一条判据必须能回答**："我把这一行改错，哪条用例会红？" 答不上来的，标「预期存活（等价变异）」+ 理由。

**Goal:** 给**向量**与**图**两个投影各自一条独立出口——`mm-vector`（纯向量 top-k，**不需要任何图条件**）与 `mm-graph`（多跳：BFS 分层 / 最短路）。命令计数 **34 → 36**（`mm-*` **17 → 19**），`mm-query` / `mm-hybrid` **一个字不改**。

**Spec（权威）:** `docs/superpowers/specs/2026-11-04-sentidb-three-models-export.md`（§5 是 V1–V7、G1–G9、X1–X3）
**上位:** `docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`
**前一份计划:** `docs/superpowers/plans/2026-11-04-sentidb-admin-read-surfaces.md`（子项目 0，**已收口**：34 / 十七条 / 26 项，`2779 passed / 1 deselected`）

> ⚠️ 引用 `DECISIONS.md` 时一律写 **`D-54` / `D-59` / `D-69`** 这种两位形式。
> ⚠️ 本文件**不写 `文件:行`**：本仓的规矩是注释与断言里不钉行号（行号会随下一次改动漂），计划里同理——定位用**函数名 / 常量名 / 语句原文**。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `master` @ **`63aeb6b`**（开工前用 `git log -1` 再确认） |
| 工作树 | 干净 |
| 测试 | `python -m pytest -q -p no:cacheprovider` → **`2784 passed, 1 deselected`**（约 450 s）。各 Task 的 `Expected` 一律记「当时基线 + 实测净增」，**绝对条数只作记录** |
| 注册表 | **34** 条 = **17** 条 `mm-*` + **17** 条 doc 库 |
| `DECISIONS` | 最大号 **`D-68`** ⇒ 本轮从 **`D-69`** 起，不许撞号 |
| 全库常量 | `INDEX_ORDER = 255`（`multimodel.py`；T-l2 从 32 提上来的，`D-41`） |
| 变异守卫 | `scripts/mutation_*.py` 实测 **45** 个 = **44 个真变异脚本 + 1 个 helper（`mutation_anchors.py`）**；`tests/test_mutation_anchors.py` 钉 `MUTATION_SCRIPT_COUNT = 45`。本计划新增 **1 个** ⇒ **46** |
| 变异闸门 | `--check` 会拒**空转变异**（去注释/空白后 `new == old`、锚点为空、变异体就是原文）；`REVERSE`/`空变异` canary 按名字豁免 |
| 文档引用守卫 | `python scripts/check_doc_references.py` 必须 `悬空 0`；干净 `git archive` 副本里 `tests/test_doc_references.py` 必须绿 |
| `src/` 铁律 | 不许出现 `MUT`、不许 import `scripts/`；`print` 只在 CLI 模块；不留临时文件 |
| **变异体放哪** | **承重的变异锚点要入库**（新起 `scripts/mutation_three_models_export.py`，必须过空转闸门）；**一次性探针**用 `_scratch/`（不受变异脚本"工作树必须干净"的闸门约束，但**证据只在报告里**） |

### 本计划新建的两个文件

| 文件 | 载体 |
|---|---|
| `tests/test_three_models_export.py`（新） | V1–V7 / G1–G9 的**行为判据**（共用一份"语料库 + app.db"夹具；G4 的 SQLite 真值也在这个文件里） |
| `scripts/mutation_three_models_export.py`（新） | **19 条变异体 + 1 条反向 canary**（`MUTV01–MUTV08` + `MUTG01–MUTG11` + `MUTXR01`） |

---

## ⚠️ 开工前必须知道的八处「spec 没写 / 实测与直觉不同」

**逐条核实过（`git grep` + 读源码 + 探针，不是照抄 brief）。** 前四条会直接影响判据怎么写，写错了就是恒真：

| # | 直觉 / spec 的写法 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| **①** | spec §3.2 写「`TOKEN` 是人能读的 `url_token`……内部解析成 `EntityKey('user', token)`」 | **只在默认 schema 上字面成立**：`DEFAULT_SCHEMA` 的 `user` 主码就是 token 那一列（连 `url_token` 列都没有）。**装载器 schema（真库用的那个）的 `user` 主码是 32 位 hex `user_id`**，`url_token` 只是一列（`loader` 的 `user` 列清单里有它）。照字面实现 ⇒ 真库上**必然** 1（"总库里没有 user/home-alice"），而"库里没有这个人"与"解析没做"在读数上分不开 | 解析**两步**：先 `store.get_row(EntityKey("user", token))`（默认 schema 那条路）；查不到再扫 `user` 的 `url_token`（与 `querylang._resolve_follower` **同一口径**）。两条都不中才 1。这是**补空**，不改 spec 的对外语义 |
| **②** | 「两条新命令都不需要模型 ⇒ `without_embedding` 26 → 28」 | **错一半**：spec §3.1 的参数表里 `mm-vector` **有** `--embedding`（`--similar` 要用文本算向量）；`mm-graph` **没有**。`tests/test_cli.py` 的 `without_embedding` 是**按参数表算出来的**（`action.dest != "embedding"`），不是按"这条命令会不会用到模型" | 该清单 **26 → 27**（只加 `mm-graph`）。`mm-vector` 的 `--embedding` 是**契约的一部分**（V2 要它：没有模型 + `--similar` ⇒ 3，不许静默降级） |
| **③** | brief 写「`mutation_*.py` = 45 个脚本 + helper（共 46 个参数）」 | `Get-ChildItem scripts/mutation_*.py` = **45 个文件**，其中 1 个是 helper ⇒ **44 真 + 1 helper**；`MUTATION_SCRIPT_COUNT = 45` 数的就是 glob 结果 | 新增 1 个 ⇒ **46**（45 真 + helper），`MUTATION_SCRIPT_COUNT` 改 46。brief 的 46 把 helper 另算了一遍 |
| **④** | 「`--hops` / `--max-depth` 的缺省值」 | spec 的签名把 `--from TOKEN --hops N` 与 `--path A B --max-depth N` 写成**成对**的形式，但**没说缺省** | 本计划**要求成对给出**：`--from` 缺 `--hops`（或反之）⇒ **3**。给缺省就是替用户猜一个深度，而"深度猜错了"与"图就这么深"在读数上分不开 |
| **⑤** | 「只返回活行（V5）」 | 实测：`delete_many` 把**向量行**记进 `vector_dead.log`，`vector_live_rows()` 不再含它 ⇒ 已删实体的向量是**死行**。所以 V5 的守护点是"**候选从 `vector_live_rows()` 取**" | 一条「枚举 `vectors.ids` 全部身份 + 按行号读向量」的错实现会让墓碑复活 ⇒ MUTV05 就钉这一条 |
| **⑥** | `mm-vector --workspace` 的取景 | `_mm_workspace_view` 会**回落到 `current_workspace`**（那是 `mm-query` 的语义）。spec §3.1 只说"给了就只在该区成员集内" | 按 `mm-relational` 的「**给了才生效**」办：不给 `--workspace` ⇒ 全库，**不套当前区**。否则 `mm-workspace --select` 会静默改掉"全库最像的 10 条"的读数 |
| **⑦** | 分层口径 | **最短距离恰好 k**（每节点只出现一层），不是"恰好 k 步可达"（G110；真数据差 **1,145** 个节点） | 代码里写 `seen` 集合；**G3 专门区分**（A→B、A→C→B ⇒ B 只在第 1 层）；**G4 用 SQLite 递归 CTE 做独立真值**（自己跟自己对拍只能证明两条路一样错） |
| **⑧** | 「复用 `graph/traverse.py` 的 BFS」 | **不许**：它 `from sentidb.storage.csr import …`，节点是 `int` + doc 侧退役的 `GraphSegment`；mm 侧是 `EntityKey` + 自己的边段 | 新代码写在 `MultiModelStore` 的方法里（**不新起模块**，于是"新模块不许 import `storage/`"这条约束天然成立），只用本库的 `out_neighbors` / `in_neighbors` / `node_of` / `key_of` |

**另有两条不是"过时"，是范围边界：**

> **`mm-graph` 只做分层与最短路**：入度/出度统计报表、多关系聚合、按需分页/剪枝都**不做**（spec §4 / §6）。
> **`mm-vector` 的 IVF 走既有执行器**：本命令只按活向量暴力打分（与 `_vector_first` 同一个内核 `_cosine`），**不新增索引策略**（spec §6）。

---

## Task 序（依赖见下表；**不许自行调整**）

| 批 | Task | 内容 | 依赖 |
|---|---|---|---|
| ① | **T-1** | `mm-vector`：`MultiModelStore.vector_top_k` + `_cmd_mm_vector` + 六处清单改到 **35 / 十八**（`without_embedding` 仍 26）+ V1–V7 | — |
| ② | **T-2** | `mm-graph`：`MultiModelStore.graph_layers` / `shortest_path` + `_cmd_mm_graph` + 六处清单改到 **36 / 十九 / 27 项** + G1–G9 | T-1（六处清单与 `test_authz` 的未登录清单同一轮往后推） |
| ③ | **T-3** | 收口：`D-69` + 变异脚本完整跑 + 全量 + `--check` 全部 46 个 + 干净 `git archive` 副本 + 文档引用 + 完成标准 | T-2 |

> ⚠️ **横切规则（每个"新增 `mm-*`"的 Task 都必须做，不许推给收口）**：
> 每加一条 `mm-*` 命令，**同一个 Task 里**就要同步 **六处清单**——`add_parser` 计数、`set_defaults(handler)`、`main()` 的"可用：…"、模块 docstring 的名字与**中文计数**、`epilog` 两段、`tests/test_cli.py` 的 `names` 与 `without_embedding` 两份**手写**清单——否则 `test_the_subcommand_lists_agree_with_the_registry` **立刻红**。
> 涉及的 Task：**T-1**（`mm-vector` ⇒ 35 / 「三十五」/ `without_embedding` **仍 26**——它有 `--embedding`）、**T-2**（`mm-graph` ⇒ **36 / 「三十六」/ 「十九条」/ `without_embedding` 27 项**）。
> ⚠️ **不许把计数留到 T-3**：漏改就当场红。T-3 **不是"再改一遍数值"**，而是**对账 + 全量 + 干净副本 + 完成标准**。

---

## Task T-1：`mm-vector`（**纯向量 top-k**：全库最像这句话的 N 条，不需要任何图条件）

**为什么第一个做**：spec §1.1 的第一条实测——向量只能跟图条件**捆绑**出现（`mm-query` 缺 `SIMILAR` 直接 3、`mm-hybrid` 缺 `--follower` 直接 3）。于是"全库最像这句话的 10 条回答"今天**没有任何命令能做**。

**Files:** `src/sentidb/multimodel.py`（新方法 `vector_top_k`）、`src/sentidb/cli.py`（`_cmd_mm_vector` + parser + 六处清单）、`tests/test_three_models_export.py`（新）、`tests/test_cli.py`、`tests/test_authz.py`

**步骤**
1. **`MultiModelStore.vector_top_k(self, *, text=None, vector=None, kind=None, k=10)`**：返回 `(hits, total)`，`hits = [(score, EntityKey, row), …]`（按 score 降序、同分按 `EntityKey` 升序），`total` = **参与打分的候选数**（`--kind` 过滤之后）。
   - **查询向量走既有的 `_query_vector(text, vector)`**：text/vector 二选一、维度校验、零向量拒绝都在那一处（**不写第二份**）。`text` 没有 `embedding=` 时它抛 `ValueError`——CLI 层**先**拦（见步骤 2 的 V2），不会走到这里。
   - **候选从 `self.vector_live_rows()` 取**（`⑤`：死行不在里面）⇒ 墓碑/已删实体天然不出现；**不许**枚举 `vectors.ids` 再按行号读向量。
   - 打分用模块内的 `_cosine`（与 `_vector_first` / `_score` **同一个内核**）；零向量候选**跳过**（与 `_vector_first` 同一条裁定②）。
   - 取前 k 时**再**用 `self.get_row(key)` 确认是活行（`None` ⇒ 跳过并继续往下走，**不是**"少返回一条"）；`k=0` ⇒ `hits=[]`，`total` 照算。
   - `kind` 给定时只在该 kind 内排序（**先过滤再排名**——这是"在 answer 里最像的 10 条"，不是"全库前 10 条里的 answer"）。
2. **`_cmd_mm_vector`**：校验 → 开库 → 打分 → 输出。顺序钉死：
   1. **V1**：`--similar` 与 `--vector` 恰好给一个，否则 `UsageError`（3）；
   2. `--vector` 解析（逗号分隔的浮点；坏值 ⇒ 3）；`-k` 为负 ⇒ 3；
   3. **V2**：`--similar` 且 `--embedding` 为 `None` ⇒ `UsageError`，消息含「这条命令要用文本算向量，需要 `--embedding`；或者改用 `--vector` 直接给向量」；**绝不**回退到 hash；
   4. `_open_mm_store(args)`（**唯一库打开入口**：`--store` 存在性 + 登录后的模型校验）；
   5. `--kind` 不是这个库的一类 ⇒ 3（消息列出 `store.kinds()`，与 `mm-relational` 同一句口径）；
   6. `hits, total = store.vector_top_k(...)`；
   7. **V7**：`--workspace` **只在给了的时候**走 `_mm_workspace_view(args)`（`⑥`：不套 `current_workspace`），拿到成员集后**在 top-k 之后**过滤；`members is not None` ⇒ 打印 `⚠️ 区外成员可能占用 k 的名额（D-54）`（**逐字**）。
   8. 输出表格 + 汇总行；`finally: store.close()`。
3. **输出**（列与 `mm-relational` 的摘要口径同一套：`_relational_summary_column(store.columns_of(kind))`）：
   ```
   score   kind    src_id  摘要
   1.0000  answer  1005    正文 1005
   ...
   # 命中 3 条（-k 10；候选 3 条活向量；--kind 全部）
   ```
   - `--kind` 给了 ⇒ 汇总里写 `--kind answer`；`-k 0` ⇒ **没有数据行**、汇总照出（`候选 N 条`）。
   - 摘要取不到（该 kind 没有文本列）⇒ `—`，**不许**为了凑一格编一个值。
4. **parser**：`--store`（required）、`--app-db`（可选，`_APP_DB_HELP`）、`--similar TEXT`、`--vector "0.1, 0.2, …"`、`--kind KIND`（可选）、`-k N`（默认 10）、`--workspace WS_ID`、`--embedding {hash,bge}`（可选，默认 `None`）；**没有** `--data-dir`。
5. **六处清单（35 / 「三十五」/ `without_embedding` 仍 26）**：`add_parser`、`set_defaults(handler=_cmd_mm_vector)`、`main()` 的"可用：…"、模块 docstring（**「三十六个子命令」留给 T-2；本轮改「三十五个」** + `mm-vector` 归"需要 Embedding"那一档并写明"只有 `--similar` 要它"）、`epilog` 第一段（把 `mm-vector --similar` 加进"必须指定 `--embedding`"的句子，**不加进** `without_embedding` 名单）+ 最后一段「**十八条** mm-*」、`tests/test_cli.py` 的 `names`（+`mm-vector`）与 `without_embedding`（**不动**）。
6. **`tests/test_authz.py` 的未登录清单**：`test_unlogged_mm_commands_are_refused_with_the_next_step` 加一条 `mm-vector --store … --vector "…"`（X3 的落点）。`MM_WITHOUT_CORPUS` **不加**它（`--store` 必填）。
7. 测试：`tests/test_three_models_export.py` 的 V1–V7（夹具见下）。

**夹具（V 与 G 共用一份）**
- 一个 `app.db`（alice=**admin**、bob=user）+ 一个**真的**多模型库（装载器 schema，`user` 有 `url_token`）；
- 5 条 `answer`（1001–1005），正文与向量**已知**：用 `HashingEmbedding(dim=8)` 对 `正文 <src_id>` 算出来，并把每条向量存进夹具的字典；
- 5 个 `user`（`alpha` / `bravo` / `charlie` / `delta` / `echo`），主码是 hex、`url_token` 是这些名字；
- 登录用 `appdb.write_session`（**真的**建一份凭据，与 `tests/test_admin_read.py` 同一套）。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **V1**：`--similar` 与 `--vector` **都不给** ⇒ **3**；**都给** ⇒ **3**；两种消息都点名两个参数 | 缺省成某个来源（"没给就按文本"）⇒ 退 0 并返回一堆结果 ⇒ 红 |
| **V2**：`--similar "…"` **没有** `--embedding` ⇒ **3**，消息含 `--embedding` 与 `--vector`；**并且**同一个库上 `--vector` 不给 `--embedding` ⇒ **0**（正控制：证明这条命令不是"一律拒"） | 静默用 hash 算 ⇒ 返回一堆"看起来正常"的结果 ⇒ 红（**假读数**） |
| **V3**：`--vector` 给 1005 自己的向量 ⇒ **1005 排第一且 score 是 `1.0000`**；给 1001 的向量 ⇒ 1001 第一；两次的其余名次按 `_cosine` 的已知值排 | 打分方向反了（取负）⇒ 最不像的排第一 ⇒ 红；未归一 ⇒ score ≠ 1.0000 ⇒ 红 |
| **V4**：`-k 2` ⇒ **恰好 2 个数据行**且就是前 2 名；`-k 0` ⇒ **0 个数据行**、汇总行仍给出候选数；`-k -1` ⇒ **3** | 把 `-k 0` 当"不限"⇒ 列出全部 ⇒ 红；忽略 `-k` ⇒ 行数不对 ⇒ 红 |
| **V5**：删掉第一名（`delete_many` 写墓碑）⇒ 它**不出现**、第二名顶上来，且输出里没有它的 `src_id` | 从 `vectors.ids` 全量枚举（死行复活）⇒ 它还在 ⇒ 红 |
| **V6**：`--kind answer` ⇒ 只有 `answer`；不给 `--kind` ⇒ **跨 kind**（answer + question 两类都在）且表头有 `kind` 列；`--kind nosuchkind` ⇒ **3** + 列出这个库有的是哪些 | 不给 kind 时只查一个 kind（写死 answer）⇒ question 不出现 ⇒ 红；未知 kind 返回空表 + 0 ⇒ 红 |
| **V7**：`--workspace` 的区内成员 1 条 vs 全库 5 条 ⇒ 两个读数不同，且 `--workspace` 那次**有** `⚠️ 区外成员可能占用 k 的名额（D-54）` 这一行；不带 `--workspace` 时**没有**这一行 | 漏过滤 ⇒ 两次都是 5 ⇒ 红；漏提示行 ⇒ 红 |
| **V7b（D-54 的机制读数）**：`-k 1` 且**全库第一名在区外** ⇒ **0 个数据行** + 提示行 | 把过滤挪到 top-k 之前 ⇒ 区里那条被选中 ⇒ 1 个数据行 ⇒ 红（**这条才证明"过滤在 top-k 之后"**） |
| **只读**：跑前后语料库 `head` 不变；`app.db` 的 `audit` 行数不变（本命令不写审计） | 顺手写审计 / 建段 ⇒ 红 |
| **X2**：`mm-vector` 的参数表里有 `--store` 与 `--app-db`、有 `--embedding`，**没有** `--data-dir` | 少 `--store` / 多 `--data-dir` ⇒ 红 |

**变异锚点**：`--similar`/`--vector` 二选一不判（缺省成 similar）；无模型 + `--similar` 静默用 hash；打分取负；`-k 0` 当不限；候选从 `vectors.ids` 全量枚举（墓碑复活）；`--kind` 过滤失效（写死 answer）；`--workspace` 过滤挪到 top-k 之前；漏 D-54 提示行。

---

## Task T-2：`mm-graph`（**多跳**：BFS 最短距离分层 / 最短路）

**为什么第二个做**：spec §1.2——mm 侧**只有一跳**（`out_neighbors` / `in_neighbors`），多跳在 mm 侧**没有实现**（`git grep -cE 'bfs|shortest_path' src/sentidb/multimodel.py` ⇒ 0）。而"u1 关注的人再关注的人写了什么"正是最直觉的问法之一。

**Files:** `src/sentidb/multimodel.py`（`graph_layers` / `shortest_path` / `_walk_neighbors`）、`src/sentidb/cli.py`（`_cmd_mm_graph` + parser + 六处清单）、`tests/test_three_models_export.py`、`tests/test_cli.py`、`tests/test_authz.py`

**步骤**
1. **`MultiModelStore._walk_neighbors(self, key, direction, relation)`**：`out` ⇒ `out_neighbors`；`in` ⇒ `in_neighbors`；`both` ⇒ 两者并集（按"出边序 + 入边序"去重，顺序确定）。别的取值 ⇒ `ValueError`（**不兜底成 out**）。
2. **`graph_layers(self, start, *, hops, direction="out", relation="follow") -> dict[int, list[EntityKey]]`**：
   - `hops` 必须是 ≥0 的整数（`bool` / 非整数 / 负数当场报错）；**上限 6 在 CLI 层判**（那是命令契约）。
   - **BFS 按最短距离分层**（`⑦`）：`levels = {0: [start]}`、`seen = {start}`、`frontier = [start]`；每跳只把**没到过**的邻居放进这一层；`levels` 的键保证 `0..hops` 都在（不可达就是空列表）。
   - **不许**写成"每层重算 k 步可达"（那会让同一节点出现在多层里）；**不许**复用 `src/sentidb/graph/traverse.py`（`⑧`）。
3. **`shortest_path(self, source, target, *, max_depth, direction="out", relation="follow") -> list[EntityKey] | None`**：BFS + 父指针；`source == target` ⇒ `[source]`；`max_depth` 内到不了 ⇒ `None`（**不是抛异常**——"没有路"是合法结果）；同长度多解取**先被发现**的那条（发现顺序 = 边序，确定）。
4. **`_cmd_mm_graph`**：校验 → 开库 → 解析 token → 遍历 → 输出。顺序钉死：
   1. **G1**：`--from` / `--path` 恰好给一个，否则 `UsageError`（3）；
   2. 模式成对（`④`）：`--from` 必须配 `--hops`、`--path` 必须配 `--max-depth`，否则 3；
   3. **G8**：`hops` / `max_depth` 为负或 **> 6** ⇒ 3（消息点名上限 6）；`0` 合法；
   4. `_open_mm_store(args)`；
   5. **`_resolve_graph_user(store, token)`**（`①`）：先按主码、再扫 `url_token`；两条都不中 ⇒ `ValueError("总库里没有 user/<token>（按 url_token 与主码都找不到）")` ⇒ **1**；
   6. 分层模式：`layers = store.graph_layers(...)`；最短路模式：`path = store.shortest_path(...)`，`None` ⇒ 打印 `# 在 N 跳内没有路径：A → B` 并**退 0**（G6）；
   7. **只读**：一次 `commit` 都不许有、`_audit` 一次都不许调、`_edge_segment(create=True)` 一次都不许走。
5. **输出**（G4 要能逐层逐条对拍，所以用**一行一节点**的表）：
   ```
   层  token
   0   alpha
   1   bravo
   1   charlie
   # 共 3 个节点（--hops 2、--direction out；第 0 层 = 起点自己）
   ```
   - `token` 取该用户的 `url_token`；取不到（边端点没有 user 行）⇒ 退回 `src_id`——**不许**因为"没有行"把它从层里删掉（它在图上**是**一个节点）。
   - 最短路：`路径（2 跳）：alpha → charlie → echo`，再接一行 `# --max-depth 6、--direction out`。
6. **parser**：`--store`（required）、`--app-db`（可选）、`--from TOKEN`（`dest="from_token"`）、`--hops N`、`--path A B`（`nargs=2`）、`--max-depth N`、`--relation follow`（默认）、`--direction {out,in,both}`（默认 `out`）；**没有** `--data-dir` / `--embedding`。
7. **六处清单（36 / 「三十六」/ 「十九条」/ `without_embedding` 27 项）**：同 T-1 的六处；`mm-graph` 归"不需要 Embedding"那一档（参数表里没有 `--embedding`）。`MM_WITHOUT_CORPUS` **不加**它（`--store` 必填）。
8. **`tests/test_authz.py` 的未登录清单**：加一条 `mm-graph --store … --from alpha --hops 1`（X3）。
9. 测试：G1–G9（G4 的 SQLite 真值见判据）。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **G1**：都不给 / 都给 ⇒ **3**；消息点名 `--from` 与 `--path` 二选一 | 缺省成分层模式 ⇒ 退 0 ⇒ 红 |
| **G2**：A→B→C 单链、`--hops 2` ⇒ 第 0 层 `{A}`、第 1 层 `{B}`、第 2 层 `{C}`；`--hops 0` ⇒ **只有**第 0 层（B/C 不出现） | 层号错位（第 0 层漏起点 / 第 1 层装成 A、B）⇒ 红 |
| **G3（G110 的守护者）**：A→B、A→C→B、`--hops 2` ⇒ **B 只在第 1 层**、第 2 层为空 | 写成"每层重算 k 步可达"⇒ B 在第 2 层也出现 ⇒ 红（**这正是 G110 的那个错**） |
| **G4**：把边导出到临时 SQLite（`src/dst` 两列），用 `WITH RECURSIVE` + `MIN(hop) GROUP BY uid` 算**每个节点的最短距离**作真值，与 `mm-graph` 的分层**逐层逐条**比对；图里**必须有环、孤立点、自环**；对**每个起点**都跑（不是只跑一个） | 自己跟自己对拍只能证明"两条路一样错" ⇒ **必须独立实现**；漏环 ⇒ 同一节点多层出现时真值能抓到 ⇒ 红 |
| **G5**：`--path A C` 给出**一条**路径，且 `长度 == G4 真值里 A→C 的最短距离`；路径上相邻两节点在边集里**真的有一条边**；`A == B` ⇒ `[A]`（长度 0） | 给出非最短路径 ⇒ 长度对不上 ⇒ 红；`A == B` 返回空 / 报错 ⇒ 红 |
| **G6**：`--max-depth` 内没有路径 ⇒ **0** + 「在 N 跳内没有路径」；端点不存在 ⇒ **1** + 「总库里没有 user/…」 | 把"没路径"当错误（退 1）⇒ 红；把"端点不存在"当空结果（退 0）⇒ 红（**拒绝必须与空结果分得开**） |
| **G7**：A→B 在 `--direction out` 里从 A 能到 B；**同一张图** `--direction in` 从 **B** 出发能到 A；`both` 从 A 能到 B、从 B 也能到 A | 忽略 `--direction`（永远 out）⇒ in 那条 0 个节点 ⇒ 红 |
| **G8**：`--hops 0` ⇒ 只起点；`--hops 7` ⇒ **3**；`--hops -1` ⇒ **3**；`--max-depth 7` / `-1` ⇒ **3** | 无上限（可被 10 万条边打爆）⇒ 7 退 0 ⇒ 红；负数当 0 ⇒ 红 |
| **G9（`D-59 ⑧` 的守护者）**：跑前后 `head` 不变、`audit` 行数不变、语料库目录的**文件路径集合**不变、数据文件（**除 `LOCK` 外**）的 `(size, mtime_ns)` 不变 | 建了段（`_edge_segment(create=True)`）/ 写了审计 ⇒ 红。⚠️ `LOCK` 是开库时任何命令都会重写的**锁持有者记录**（`mm-info` 同样），所以它不在比较里——**不是**放过"顺手写盘" |
| **X2**：`mm-graph` 的参数表里有 `--store`、**没有** `--embedding` / `--data-dir` | 少 `--store` / 多 `--embedding` ⇒ 红 |
| **只读的机制读数**：跑一条**图里没有边**的库 ⇒ 不许多出 `<relation>.edges` / 0 字节段文件 | `_edge_segment(create=True)` ⇒ 盘上多一个文件 ⇒ 红 |

**变异锚点**：模式二选一不判；分层写成「恰好 k 步可达」（G3）；漏第 0 层（G2）；最短路不按 BFS（给非最短）；无路径退 1（G6）；端点不存在退 0（G6）；忽略 `--direction`（G7）；跳数上限拆掉（G8）；顺手写审计（G9）；只读命令建段（G9）。

---

## Task T-3：收口（命令计数 36 的对账 + `D-69` + 变异脚本 + 全量）

**Files:** `src/sentidb/cli.py`（docstring / epilog 的对账）、`tests/test_cli.py`、`tests/test_authz.py`、`DECISIONS.md`（`D-69`）、`scripts/mutation_three_models_export.py`（新）、`tests/test_mutation_anchors.py`（`MUTATION_SCRIPT_COUNT` 45 → 46）、本计划（勾完成标准）

**步骤**
1. **命令计数 36 的六处逐处对**（T-1 / T-2 落地时**已经**改到位——本 Task 只**对账**，不重改）：
   | # | 处 | 今天 | 收口后 |
   |---|---|---|---|
   | ① | `sub.add_parser(...)` 的调用数 | 34 | **36** |
   | ② | `set_defaults(handler=...)` | 34 | **36** |
   | ③ | `main()` 的"可用：…" | 34 个名字 | **36 个** |
   | ④ | 模块 docstring 的「三十四个子命令」+ 两条新命令的分档说明 | 三十四 | **三十六** |
   | ⑤ | `epilog` 两段（第一段的 `without_embedding` 名单；最后一段的「**十七条** mm-*」） | 十七条 | **十九条** |
   | ⑥ | `tests/test_cli.py` 的 `names`（手写集合）与 `without_embedding`（手写期望，**26 → 27** 项） | 34 / 26 | **36 / 27** |
2. **`tests/test_authz.py` 的 `MM_WITHOUT_CORPUS`**：**两条都不加**（两条新命令都 `--store` 必填 ⇒ 需要语料）。落点是 `test_every_mm_command_that_needs_a_corpus_takes_store` 的逐行命令表。
3. **`DECISIONS.md` 的 `D-69`**（主表 6 格 + 分级表 3 格，两条都要有）：登记四件事——① `mm-vector` 有 `--embedding` ⇒ **不在** `without_embedding`（该清单 26 → **27**，只加 `mm-graph`），理由是清单按参数表算；② `--workspace` **只在给了时生效**且过滤在 top-k 之后（`D-54` 的同类陷阱，本轮只加提示行、不改取景语义）；③ `mm-graph` 的分层 = **最短距离恰好 k**（继承 G110），最短路只给一条；④ `TOKEN` 的解析是"先主码、再 `url_token` 扫描"（`①` 的补空，不改 spec 的对外语义）。分级：**一级（补空 + 登记已知限制，不改契约）**。
4. **`scripts/mutation_three_models_export.py`**：**19 条变异体 + 1 条反向 canary**（T-1 的 8 条 + T-2 的 11 条 + `MUTXR01`）。结构与 `scripts/mutation_admin_read.py` **逐节同形**：`--check` 只用 `gate_problems`、跑变异时用 `clean_tree_problem` 的脏树闸门、每条带唯一标记、`_canary` 断言"模块来自本工作区 `src` 且源码里带标记且不是从 `.pyc` 加载"、`finally` 还原。
   - **为什么新起一个脚本、不并进 `mutation_admin_read.py`**：那个脚本的自述是"子项目 0 的管理只读表面（24 条锚点）"；本轮是**两条新命令**（跨 `multimodel.py` 与 `cli.py` 两个文件、18 条），并进去会让"一个脚本 = 一件事"的边界消失。
5. **`tests/test_mutation_anchors.py` 的 `MUTATION_SCRIPT_COUNT`**：45 → **46**（注释里写清"45 真 + helper"这个口径）。
6. **全量**：`python -m pytest -q -p no:cacheprovider`，按「基线 **2784** + 实测净增」报。
7. **`--check` 全部脚本**：**46 个**（45 个既有 + 1 个新增；`mutation_anchors.py` 也在参数化里），逐个跑 `--check`。
8. **干净 `git archive` 副本**：副本内 `git init && git add -A && git commit`，在里面**完整跑一次** `scripts/mutation_three_models_export.py`（真跑，不是 `--check`）——证明"全杀"不是只在脏工作区里成立。⚠️ 解包必须用 **python `tarfile`**（Windows `bsdtar` 会解坏非 ASCII 文件名 ⇒ 假红），且 `extractall()` 在 3.11 上**没有** `filter=` 参数。
9. `python scripts/check_doc_references.py` ⇒ 悬空 **0**；干净副本里 `tests/test_doc_references.py` 绿。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **X1-注册表**：`_subcommands()` 有 **36** 条，其中 `mm-` 前缀 **19** 条 | 少一条 ⇒ 红 |
| **X1-names**：`tests/test_cli.py` 的手写 `names` 集合 == 注册表集合（36 个） | 从注册表生成期望 ⇒ 恒真 ⇒ 红；漏一个名字 ⇒ 红 |
| **X1-计数**：docstring 那句中文数 == 36（`_chinese_number("三十六")`） | 改漏 ⇒ 红 |
| **X1-可用**：`main([])` 的"可用：…"里恰好 36 个名字 | 漏 ⇒ 红 |
| **X1-epilog**：第一段含全部 `without_embedding`（**27** 项）；最后一段那句「十九条 mm-*」的 19 == `mm-` 条数 | 漏一条 `without_embedding` ⇒ 红；写「十七条」/「十八条」⇒ 红 |
| **X1-门面**：`without_embedding` == **27** 项的手写期望集（26 + `mm-graph`；**没有** `mm-vector`——它有 `--embedding`） | 从注册表生成 ⇒ 恒真 ⇒ 红；把 `mm-vector` 塞进去 ⇒ 红 |
| **X2-归属**：`MM_WITHOUT_CORPUS` 仍 == `{"mm-account","mm-logout","mm-audit","mm-quota"}`，两条新命令**都不在**其中；且 `test_every_mm_command_that_needs_a_corpus_takes_store` 对 19 条逐行全过 | 把新命令塞进那个集合 ⇒ 它们的 `--store` 不再被检查 ⇒ 红 |
| **X3**：未登录跑两条新命令 ⇒ **3** + 「登录」/`mm-login`（`test_unlogged_mm_commands_are_refused_with_the_next_step` 的清单里各有一条） | 漏门 ⇒ 匿名可用 ⇒ 红 |
| **46 个 `mutation_*.py` 的 `--check` 全绿** | 任一锚点过期 / 空转 ⇒ 红 |
| **19/19 变异体全杀**（工作区一次 + 干净副本一次），**反向 canary 存活** | 只在脏工作区全杀 ⇒ 红；canary 也被杀 ⇒ 测量装置不可信 ⇒ 红 |
| 全量用例：基线 **2784** + 净增，**既有用例一条不删、不放宽** | 删/放宽 ⇒ 红（"比上一步只多不少"） |
| `check_doc_references.py` 悬空 **0** | 计划承诺的文件没建 ⇒ 红 |
| `git status` 干净（**不提交 spec 文档**） | 多提交了 spec / 临时文件 ⇒ 红 |

**变异锚点**（`scripts/mutation_three_models_export.py`，**MUTV01–MUTV08 + MUTG01–MUTG11 + MUTXR01**）：
`--similar`/`--vector` 二选一不判 / 无模型 + `--similar` 静默用 hash / 打分取负 / `-k 0` 当不限 / 候选从 `vectors.ids` 全量枚举 + 不做活行守卫（墓碑复活）/ `--kind` 过滤失效 / top-k 预算放大（`-k 1` 时区外第一名仍占名额）/ 漏 `--workspace` 过滤 + 漏 D-54 提示行 / 模式二选一不判 / 漏第 0 层 / 分层写成「恰好 k 步可达」/ `A == B` 也给一条边 / 父指针全指回起点 / 无路径退 1 / 端点不存在退 0 / 忽略 `--direction` / 跳数上限拆掉 / 只读路径建段 / 读命令写审计；**MUTXR01** = `cli.py` 里只加一句注释（空变异，必须**存活**）。

---

## 判据原则（spec §5 的 19 条 + 本仓三条纪律）

1. **每条判据都要给"改错哪一行会红"**：写不出 = 这条判据不存在（每个 Task 都配了变异锚点，T-3 把它们落成脚本）。
2. **"变异被杀"要区分语义杀与崩杀**：看**失败消息**，不只看 `[KILLED]`。`int(None)` 的 `TypeError`、SQL 里混进 `#` 的 `unrecognized token`、测试自己的 `KeyError` 都"看起来杀掉了"但不证明任何语义 —— 报告里逐条标注。
3. **恒真有四种形态**：① 恒抛（`pytest.raises` 对任何输入都抛）；② 双侧过滤后的 `set` 差集；③ **断言取的值在"正确实现"与"错误实现"下相同**；④ **锚点钉在不会被执行的代码上**（变异体"存活"其实是因为那条路径没跑）。
4. **"等价变异" ≠ "当前用例不可判"**：前者任何用例都区分不了（**不需要**用例），后者有真实风险只是没造注入点（**应该**补用例）。
5. **实现有、判据无 = 没做**：每条新守卫都要有一条"删掉它就红"的用例。
6. **拒绝必须与"空结果"分得开**：G1 / G6 的 `3` 与"0 个节点"是两件事；V6 的未知 kind `3` 与"空表"也是两件事。
7. **不许把约定写成机制**：`mm-graph` 只支持 `follow`（今天只有一种关系）、最短路只给一条、`mm-vector --workspace` 的 `-k` 要够大——报告照实写。

---

## 完成标准

> ⚠️ **这一节必须保留未勾选的 `- [ ]`**：`scripts/check_doc_references.py` 用「`## 完成标准` 里有没有未勾选的框」判定计划**是否还在执行中**；写成编号列表会被判成"已完成"，于是本计划承诺新建的文件（`tests/test_three_models_export.py` / `scripts/mutation_three_models_export.py`）会被报成**悬空**。**全部做完后逐条勾上**。

- [x] V1–V7 逐条有能红的用例，且报告里逐条给出**实测读数**（不是"绿了"三个字）；**实测：20 条新用例全绿，V1–V7 的读数由 `tests/test_three_models_export.py` 逐条打印**；
- [x] G1–G9 逐条有能红的用例；**G3** 用 A→B / A→C→B 的图证明"最短距离分层"与"恰好 k 步可达"不是一回事（实测：exact-k 的第 2 层多出 `bravo`、第 1 层还多出 `alpha`）；**G4** 的真值来自**临时 SQLite 的 `WITH RECURSIVE`**（独立实现），逐层逐条比对（含环、孤立点、自环），**实测对拍 21 个节点-层对 / 5 个起点**；
- [x] 每个 Task 的判据全绿，**每条都能指出"改错哪一行会红"**（变异杀灭记录见 `scripts/mutation_three_models_export.py`）；
- [x] 全量按「基线 2784 + 实测净增」报，**绝对条数只作记录**（收口 **2805 passed / 1 deselected**，净增 **+21** = 20 条新用例 + `test_mutation_anchors.py` 为新脚本多出的 1 条参数化）；
- [x] `tests/test_mutation_anchors.py` 全绿（钉 **46** 个 `mutation_*.py` = 45 个真脚本 + 1 个 helper；含新变异体过空转闸门；**实测 46/46 个 `--check` 绿**）；
- [x] `check_doc_references.py` 悬空 **0**；干净 `git archive` 副本的 `test_doc_references.py` 绿（副本内 `git init && git add -A && git commit` 之后跑）；
- [x] 注册表 **36** 条（**19 条 `mm-*` + 17 条 doc 库**），六处清单逐处对上（含 epilog 的「十九条」、`without_embedding` **27** 项、`MM_WITHOUT_CORPUS` 仍 4 条）；
- [x] `D-69` 在主表与分级表各恰好一行（`tests/test_decisions_format.py` 绿）；
- [x] `src/` 不留 `TODO` / 临时文件；`import scripts/` = **0**；`print` 只在 CLI；
- [x] **19/19 变异体全杀**：工作区一次 + **干净 `git archive` 副本一次**（两次都是 19/20，R01 存活、退出码 0）；每条都核对过**失败消息**——**19 条全是语义杀（AssertionError），没有崩杀**；
- [x] `git status` 干净（**不提交 spec 文档**）。

---

## 明确不做（spec §4 / §6 + 本计划补充）

| 不做 | 为什么 |
|---|---|
| 改 `mm-query` / `mm-hybrid` 的必填语义 | 那是**混合查询的定义**；本计划用**两条新命令**给独立出口 |
| 让 `mm-vector` 在没有模型时静默降级成 hash | 会给出**假读数**（用错的模型算出来的相似度看起来一切正常） |
| 复用 `src/sentidb/graph/traverse.py` 的代码 | 它依赖 `storage/csr.py` + `GraphSegment`（doc 侧退役引擎）；**复用它的语义，不复用它的实现** |
| 把 `--workspace` 的过滤提前到 top-k 之前 | 改的是取景语义（`D-54`），属另一条 |
| 写任何东西 | 两条命令都只读 |
| 给 `mm-graph` 做入度/出度的统计报表 | 本轮只要分层与最短路 |
| `mm-vector` 的新索引策略 / IVF 调参 | 走既有执行器；spec §6 已登记 |
| `mm-graph` 的跳数上限放宽到 6 以上 | 防爆的硬上限；要更深得先有"按需分页/剪枝"的设计 |

---

## 已知限制（承 spec §6；本轮实测追加）

| 限制 | 说明 |
|---|---|
| `mm-vector --workspace` 的 `D-54` 名次预算 | 过滤在 top-k 之后 ⇒ 区内成员若不在全库 top-k 里会看不到；`-k` 要够大。本轮只给提示行，不改语义 |
| `mm-graph` 的跳数上限 6 | 防爆的硬上限 |
| `mm-graph` 只支持 `follow` | `edge_relations()` 今天只有一种；`--relation` 参数保留 |
| 最短路**只给一条** | 等长多解时不列全部（列全部会让人以为"都是最优"） |
| **（实测追加①）`TOKEN` 的解析是两次查** | 默认 schema 按主码；装载器 schema 要扫 `url_token`（线性扫描，与 `FOLLOWING` 同一个代价）；`url_token` 没有索引 |
| **（实测追加②）`LOCK` 在每次开库时被重写** | 那是锁持有者记录（`mm-info` 同样），不是数据；G9 的比较因此排除它 |
| **（实测追加③）`mm-graph` 的节点显示名** | `url_token` 取不到（边端点没有 user 行）时退回 `src_id`；**不从层里删掉** |

---

## 实施中发现的问题（执行期间逐条追加；T-3 汇总为索引）

每条只写**指针 + 一句话**，完整裁定见 `DECISIONS.md` 的同号条目。

| # | 发现（计划与代码不符 / 计划没写到） | 登记 |
|---|---|---|
| 1 | `TOKEN` 的解析：spec §3.2 的「`EntityKey('user', token)`」只在默认 schema 字面上成立（装载器 schema 的 `user` 主码是 hex） | 计划 `①`；`D-69 ④`（补空，不改对外语义） |
| 2 | `without_embedding` 的归属：`mm-vector` 有 `--embedding` ⇒ **不**进该清单；26 → **27** | 计划 `②`；`D-69 ①` |
| 3 | brief 的「45 脚本 + helper = 46 参数」与实测（45 个文件 = 44 真 + helper）差一个口径 | 计划 `③`；`MUTATION_SCRIPT_COUNT` 45 → **46** |
| 4 | **V05 的变异体第一次存活**：实现有**两道**可见性闸（候选取 `vector_live_rows()` + 取前 k 时 `get_row` 活行守卫）。只破第一道时，第二道仍把墓碑挡住 ⇒ 变异体存活，而"只返回活行"这个**结果**依然成立。锚点改成两处一起破（MUTV05）后才被杀。这是"存活 ≠ 判据不存在"的一个真实样本（G75） | 计划 T-1 的 V5 判据不变；变异锚点已改（`MUTV05`） |
| 5 | **既有锚点 `mutation_line5_task9_unified_commit.py` 的 M18 被我的新代码撞坏**：它的锚点是**子串** `'        if row is None:'`（8 空格），而新代码里 `            if row is None:`（12 空格）也包含它 ⇒ 计数 1 → 2、`--check` 报 BAD。**不改**既有脚本（那是既有契约）；把新代码改成 `if not row:`（语义相同：`get_row` 只返回 `None` 或非空 dict） | 计划本行；`src/sentidb/multimodel.py` 的 `vector_top_k` 活行守卫 |

---

## 裁定记录（本计划开工时的既有裁定，冲突时以此为准）

| 编号 | 内容 |
|---|---|
| **`D-54`** | 取景在 top-k 之后 ⇒ `mm-vector --workspace` 只加提示行，不改语义（V7 / V7b 是它的守护者） |
| **`D-59 ⑧`** | 读命令**不写审计** ⇒ G9 是它的守护者 |
| **`R7`** | `mm-` 前缀 = 不操作 doc 库 ⇒ X2（两条新命令都接受 `--app-db`、都没有 `--data-dir`） |
| **G110** | 分层 = **最短距离恰好 k**（不是"恰好 k 步可达"）⇒ G3 是它的守护者，G4 用独立真值 |
| **`D-41`** | `INDEX_ORDER = 255`（T-l2 从 32 提上来的；本轮不碰索引） |
| **「六处清单」口径** | 沿用 plan-2 的 T-j / T-k：`add_parser` / `set_defaults(handler)` / `main()` 的"可用：…" / 模块 docstring（名字 + 中文计数）/ `epilog` 两段 / `tests/test_cli.py` 的 `names` 与 `without_embedding` 两份**手写**清单 |
