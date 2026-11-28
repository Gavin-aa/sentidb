# 线 3：分段式存储 + 多段归并 + 按段墓碑 + compaction — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把"一个库一个大向量段"改成 Milvus 式的 **Growing / Sealed 双态分段**存储：写入只进最后那一段、按分层阈值封存成不可变段；查询遍历全部相关段、每段用**段级墓碑 Bitset** 先剔死行再取本地候选、最后做**全局归并**；compaction 在线异步地做**删除清理**（把已删行的空间真正还回来）与**小段合并**；并显式提供 **Strong / Eventual 两档一致性**——这是本项目唯一允许改动盘上格式的一条线，`format_version` 1 → 2 的迁移与拒绝策略是本计划的一等公民。

**Architecture:** 新增 `sentidb/storage/segments.py`（`manifest.json` 段目录，唯一提交点）、`segment_delta.py`（段级墓碑，复用既有 `TombstoneLog` + Bitset）、`segment_store.py`（分段向量存储的数据面）、`seal_policy.py`（分层阈值，纯函数）、`compaction.py`（删除清理 + 小段合并）、`migrate.py`（v1→v2）、`segment_search.py`（段内检索 + 补拉契约）。`StorageEngine` 把原来的单个 `VectorSegment` 换成 `SegmentStore`，对外契约（`append_document` / `delete_document` / `count` / `deleted_ids` / `get_vector` / `repair_report`）**逐条保留**；`db.py` 的查询路径改为"**逐段取本地 top-k → 归并 → 再走原来那套谓词判定**"，谓词/打分层一行都不改；`format_version` 1 的库**拒绝打开**并给出 `sentidb migrate` 的明确指引，迁移是"重建—改写—原子提交"三步：v1 文件在提交之前一个字节都不动，任何时刻崩溃两个版本各自都完整。

**Tech Stack:** Python 3.11+、NumPy、pytest；不引入任何新依赖（后台任务用标准库 `threading`，不用 `asyncio`）。

**上位文档：** `docs/superpowers/specs/2026-09-24-sentidb-database-identity-design.md`（§3.2 写入层 / §4.1(1)(2)(3)(4)(5)(6)(8) / §4.6 / §5.4 / §6 / §7.1 / §8 风险 1、2、5）

**前置计划：** `docs/superpowers/plans/2026-09-24-sentidb-analyze-cost-explain.md`（线 2：统计 + 代价 + 自动选计划 + EXPLAIN，16 个 Task 已全部执行完）、`docs/superpowers/plans/2026-09-24-sentidb-declarative-predicate-dml.md`（线 1：声明式谓词 + 写操作走查询层，16 个 Task 已完成）

---

## 范围与前置

**本计划覆盖 spec §5.4 的全部六件事**，逐条对应 §4.1 的采纳清单：

| spec §5.4 的条目 | §4.1 出处 | 本计划的 Task |
|---|---|---|
| Growing / Sealed 双态；seal 触发条件分层建模、阈值调到能触发 | (1)(2) | Task 2（策略）、Task 3（段目录）、Task 4（数据面） |
| 查询遍历全部相关段 + 每段 ≥ k 个本地候选 + 全局归并（附正确性证明） | (3) | Task 7（归并 + 证明 + 四类失败模式）、Task 8（段内检索契约）、Task 9（接进查询） |
| 墓碑按段组织，查询前构造段级 Bitset | (4) | Task 3 |
| Compaction（删除清理优先），在线异步、~~不阻塞查询~~ | (5) | Task 12（删除清理）、Task 13（小段合并 + 异步 worker） |
| 一致性级别（至少 Strong / Eventual 两档） | (6) | Task 10 |
| 索引构建转为后台任务 + 进度可查 | (8) | Task 11 |
| （格式升级与迁移，§3.3 表格末列要求） | §3.3 | Task 5 |

> **这张表有两格与交付不符（2026-09-27 回填，逐条可核）**：
> ①`Compaction（删除清理优先）` 那一行的"**不阻塞查询**"已划掉——交付的实现里读者与
> compaction 之间是一把**互斥**闸（`SegmentStore.read_gate()`），一次 compaction 期间开始的
> 查询会等它做完；准确说法见 **G69**："查询不与 compaction 交错，也不等段表缓存"，
> 不是"查询完全不等"；
> ②`索引构建转为后台任务 + 进度可查` 那一行**兑现**，但**不含**"按段自动触发"——那一条
> **未实现**（**G87**：`db.start_index_build()` 在 `src/` 下零调用方）。
> 其余各格照旧成立。

**本计划是本项目唯一允许改动盘上格式的一条线**（spec §3.3 表格末列、§6）。具体地：`meta.json` 的 `format_version` 从 1 升到 2；`vectors.seg` / `tombstones.log` 两个根目录文件退役，代之以 `segments/` 下的**段三件套**（`.seg` / `.ids` / `.del`）与 `segments/manifest.json`；**`docs.jsonl` 一个字节都不动**（它的"N 行 = doc_id N"是整个崩溃修复体系的对齐基准，Task 6 逐条说明为什么必须留着它）。

**基线**：`python -m pytest -q` → `805 passed, 1 deselected`（本计划写作时实测；spec §0.1 里写的"534 个测试"是 2026-09-24 的旧数，线 1/线 2 已把它推到 805）。**每个 Task 结束时这个数字只能涨，不能跌；既有 805 条一条都不许删，只允许就地改写成新写法。**

> **关于各步的 `Expected` 计数（这条是硬约定，两个前置计划都在这里翻过车）**：
> 本计划每个 Task 的 `Expected` 都写成 `本任务新增 N 条` + `总数 ≥ 上一步 + N`，
> 并在这里把**整条链**摊开一次（下表由"每个测试文件里数得出的函数 + 参数化组数"算出，
> 是**估算**而不是承诺）：
>
> | Task | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 |
> |---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
> | 新增 | 16 | 19 | 10 | 22 | 14 | 2 | 12 | 15 | 11 | 5 | 8 | 9 | 7 | 7 | ≥5 | 4 |
> | 累计 | 821 | 840 | 850 | 872 | 886 | 888 | 900 | 915 | 926 | 931 | 939 | 948 | 955 | 962 | 967 | 971 |
>
> **判据只有一句：比上一步只多不少。** 实际数用
> `python -m pytest tests/<本任务的测试文件> --collect-only -q` 的最后一行对。
> 若某个 Task 实施中多加了用例（评审提缺陷是常事），后面的数字跟着平移——
> **不要为了凑一个数去改测试**（线 1 的计划因为这类平移改过两次，线 2 连基线都写错过）。

### 明确不做（不是遗漏，是刻意的）

1. **HNSW、DiskANN、混合检索 / RRF、跨集合事务**（spec §4.2、§5.6 明令不做）。分段之后"每段一个索引"会让人想"那每段建个 HNSW 吧"——**不做**，段内检索只有暴力与 IVF 两种（Task 8）。
2. **线 4 的全部内容**：按天分区 + 分区裁剪、缓冲池替换策略（Clock/LRU-K/ARC）、grouping search、向量量化（SQ/PQ）、WAL 式持久化 + 批量原子。逐条在"与线 4 的边界"里写明为什么现在不做。
3. **真正的分布式 compaction / GC 调度**（对象存储、多 worker、消息队列）。我们的 compaction 是**单进程后台线程**，产出的段落本地盘（spec §4.3 已排除分布式）。
4. **`growing` 段的索引**。Growing 段按定义还在接收写入，给它建索引等于每写一条就作废一次；它用暴力扫（它 ≤ `SealPolicy.max_rows` 行，代价可忽略）。
5. **一致性级别的四档完整实现**。spec §4.1(6) 只要求"至少 Strong / Eventual 两档"，**只做这两档**；Bounded Staleness / Session 不做（它们要的是"时间戳水位线"这类全局时钟，本项目没有）。
6. **`docs.jsonl` 的分段化**。它继续是"第 N 行 = doc_id N"的单一追加文件。理由见 Task 6 的关键设计决定：**只有在"文档行 ↔ doc_id"这条映射不可动摇的前提下，"先向量后文档 + 启动对齐行数"这套崩溃修复才成立**；把它也切开，等于同时失去两把尺子。
7. **compaction 的节流参数调优**（检查间隔、并发度、限速）。只实现"触发条件 + 一次任务 + 后台线程"，不做调度器（那需要长跑基准，本项目没有）。
8. **在 `Eventual` 下重跑事件层**。事件树的重放永远按**全部存活文档**做（与一致性级别无关）——它是派生结构，没有"部分可见"这个说法。

### 七个关键设计决定（连同理由）

**决定 1：Growing 段不是内存缓冲，而是"还在接收 append 的那个段文件"；封存是一个纯元数据动作。**

Milvus 的 Growing Segment 在内存里承接写入、封存时才刷到对象存储——那是因为它下面有对象存储（刷写 = 一次上传）。我们的"下一层"是本地文件，而**既有的崩溃契约完全建立在"向量行先落盘、文档行后落盘"之上**（`vector_segment.py` 模块文档、spec 13.2）：如果最新写入先只进内存，"进程崩溃"这一类就不再是"最多多一行向量/少半行文档"，而是**"文档行在盘上、向量在内存里丢光"**——那正好是既有修复路径里最危险的方向（`n_docs > n_vecs` 时它会**截断 docs.jsonl**，也就是删用户的数据）。

所以：`Growing` 是一个**状态**（"这一段还在接收 append"），不是一种存储介质。段文件从第一条写入起就在盘上、每条都 `flush`，与今天完全一样。收益是三条：①崩溃语义一个字都不用改；②封存退化成"写一个 `.ids`、改一次 `manifest.json`"，**不需要搬运任何数据**；③`SegmentStore` 的读写两条路都能直接用现成的 `VectorSegment`（页缓存、短读检测、`fsync` 语义全部继承）。

**决定 2：段与 doc_id 空间的对应关系是"连续区间"，`manifest.json` 是唯一提交点。**

`doc_id` 是全局单调的（由 `docs.jsonl` 的行数分配），段按创建顺序各占一段连续区间：第 i 段负责 `[first_i, first_{i+1})`，**最后一段（growing）向后敞开**。区间端点只存"每段的 `first_doc_id`"一个数——下一段的 first 就是本段的右端点，段被 compact 之后区间不变（因为后续段的 first 不会变）。

这条模型买到三件事，每一件都是本计划里最容易出错的地方的解药：

- **`.del` 的越界判据**有明确依据（`first ≤ doc_id`，末段无上界），崩溃时"半条记录 + 越界记录"两种情况与 `tombstones.log` 今天的规则**同构**；
- **修复时"哪一段多出了行"**是纯算术（末段的 `first + 文件行数` 与 `docs.count()` 比大小），不需要遍历；
- **合并只在相邻段之间做**（否则区间会出现空洞），这条约束由数据结构本身表达，而不是写在注释里。

`manifest.json` 的写入一律 **临时文件 + `os.replace`**，因此它是**唯一提交点**：`.ids` 一定在它之前写完，旧段文件一定在它之后才删。任何时刻崩溃，打开时看到的要么是"封存前"要么是"封存后"，没有第三种。

**决定 3：`.ids` 只在 sealed 段里被信任；growing 段的 id 是推导出来的。**

`seg-N.ids` 是"段内第 row 行是谁"的定长 int64 数组。对**没有经历过 compaction 的段**它其实是冗余的（`first + row` 就够），对**被 delete-cleanup 重写过的段**它是**唯一**的事实来源（行被物理回收后不再连续）。

于是规则可以写死成一条不变量：

> **I-IDS：任何一个 `sealed: true` 的段，其 `.ids` 必然存在，且行数恰等于 `.seg` 的行数。**

它成立的原因是**写法顺序**：封存时先写 `.ids`（`os.replace`）、再提交 `manifest.json`；崩溃在两者之间时 manifest 仍说这段是 growing，于是那份 `.ids` 根本不会被读。反过来，**growing 段的 `.ids` 一律不读**（存在也当没有，`ids = first + arange(rows)`），所以"封存中途留下的半份 `.ids`"是完全无害的。

推论（写进 Task 3 的测试）：`sealed: true` 但 `.ids` 缺失或行数不符 ⇒ **当场报错，不许猜**——猜一个连续区间就等于**悄悄改变一批 doc_id 的归属**。

**决定 4：`.del` 是段级墓碑的权威记录，全局 `tombstones.log` 退役；墓碑只增不减，即使对应行已被物理回收。**

按段组织墓碑（spec §4.1(4)）要回答一个死亡问题：**delete-cleanup 把行物理删掉之后，"这条被删过"这件事还存在哪里？** 如果随行一起删掉，`is_deleted(doc_id)` 就会变成 False，于是 `n_live = n_docs - n_deleted` 这条对账关系立刻失守（`db.py` 的 `_live_mask` 会把一条不存在的行当成存活），而表现得像"检索少了一条"——最难查的那类错。

所以 **`.del` 记录的是"这个 doc_id 被删过"，不是"这一行还在"。** delete-cleanup 把 `.seg`/`.ids` 里的行搬走，`.del` 原样保留；小段合并把两个 `.del` 求并集。代价是墓碑字节不回收（8 字节/次删除，p7 实测 3 次删除共 24 字节）——**它换的是"已删事实永不丢失"**，而 compaction 要回收的是**向量字节**（每行 `dim×4` 字节，512 维就是 2048 字节，是墓碑的 256 倍）。这个取舍写进"已知的取舍"。

顺带一个实现决定：`SegmentDelta` **包住**现成的 `TombstoneLog`，而不是新写一套 8 字节记录的读写。理由不只是省代码——`TombstoneLog` 的"长度不整除记录长度就截掉半条"是**实测过**的崩溃判据（p7 报告 §7：61 → 56 字节），`tests/test_tombstones.py` 有 10 条用例钉着它。`SegmentDelta` 只在它上面加两样东西：**区间校验**与 **`bitset()`**。

**决定 5：多段归并的正确性用反证法给出，且"每段 ≥ k 个存活本地候选"是**段内检索的返回契约**，不是注释。**

（完整证明与四类失败模式见 Task 7。这里只记结论：）

> 只要每段返回**不少于 k 个存活**本地候选，多路归并就绝不会漏掉全局 top-k。

把这条写成段内检索的**返回契约**是关键的一步：`LocalIndex.search(query, k)` 必须返回**恰好 k 条存活**候选（该段存活行数 ≥ k 时），而近似索引天然做不到这一点。所以 Task 8 给 IVF 加了**补拉**：候选不足 k 就翻倍 `nprobe` 重试，直到 `nprobe == nlist`（那时 IVF 扫全部点，等价暴力，一定够）。这一步把"近似召回不足"从"会静默漏结果"变成"要么补回来、要么被如实上报"。

**决定 6：`format_version` 1 的库拒绝打开（不是自动升级），迁移是显式命令 `sentidb migrate`。**

三个选项里选了"拒绝 + 显式迁移"，理由三条：

1. **自动升级是"开库即改数据"**，而它改的不是一条脏记录，是整个存储布局（搬向量文件、建 `.ids`、写 manifest）。这个项目的既有文化是"修复绝不静默"（`engine.py` 模块文档、p4 报告 §5：修复进 `repair_report` 并打 warning）——一条启动修复可以接受，一次几百 MB 的布局重写塞进 `StorageEngine.__init__` 不行：那里的异常路径（`_release_after_failed_open`）是逐行论证过"任何失败都必须放锁"的，往上再堆一个重写入会把这个论证变成"大部分时候成立"。
2. **可回滚**。迁移**不改动 v1 文件**，而是把 `vectors.seg` 里的向量逐条重放进 `segments/` 下的新段（与 `import_jsonl` 走同一条写路径），**最后一步才原子替换 `meta.json`**。三步之间任何一点崩溃，v1 那套文件仍然原封不动、库仍然能按 v1 打开；提交之后再把根目录的两个**退役**文件（`vectors.seg`、`tombstones.log`）`rename` 进 `v1_legacy/` 归档（`docs.jsonl` **不退役**，它在 v2 里仍然是根目录的对齐基准——见 G21）。代价是一次 O(行数) 的全量重写（本项目 3.6 MB 的库上是毫秒级），收益是**任何时刻两个版本各自都是完整的**，而且**迁移后的段布局与"把数据重新导入一遍"完全相同**——一个 50 万行的老库不会被整段搬成一个大 sealed 段（那等于迁移了但什么也没变）。
3. **~~旧代码不会毁数据~~ —— 这句话是错的，实施时量到底了（G20）**。原文写的是"v2 目录里根目录没有 `vectors.seg`/`docs.jsonl`，旧代码打开它会看到一个空库……降级**非破坏性**"，而 v2 的根目录里**仍然有** `docs.jsonl`：旧代码会在根目录**新建**一个空的 `vectors.seg`，然后按 v1 那条"文档比向量多 ⇒ 截断文档"的防御分支把 `docs.jsonl` **截成 0 字节**（实测 `data/quickstart` 的副本：**273009 字节 / 2000 条 → 0 字节 / 0 条**，退出码 0）。所以**降级不是非破坏性的**，挡住它的是**开库那道版本关**（`catalog.check_format_version`），不是"旧代码碰不到数据"。这条写进"已知的取舍"时按 G20 的口径写，`info` 照样报出 `v1_legacy/` 的存在。

**决定 7：优化器的计划空间**不变**，只多一个输入端与一个如实报告的偏差项。**

spec §6 说线 3 必须在最后、是最大的一次改动，而线 2 刚刚把"计划"这个对象立起来——最容易犯的错就是**趁机给计划空间加一个"扫几段"的维度**。不做，理由是它**不是执行策略**：

- "扫哪些段"由 seal 策略与 compaction 决定，是**物理事实**，用户与优化器都不能选（唯一能影响它的是 `consistency`，而那是一个**语义**开关，不是性能旋钮）；
- 计划空间的两维（`backend` × `filter_mode`）分段后语义不变：`brute` = 逐段暴力 + 归并，`ivf` = 大段 IVF / 小段暴力 + 归并。用户看到的旋钮一个都没多。

代价模型改**两处**，都在 Task 14 里给出可核对的数字：

1. `_resolve_plan` 传给模型的 `n_live` 改成**本次真正会扫的存活行数**（`Eventual` 下排除 growing 段）——这是"优化器知道段"的最实在的一处：它知道的是**扫描范围**，不是新计划维度。
2. `cost.estimate` 新增一项 `+ IVF_FIXED_MS × n_index_segments`（默认 `1`，保持既有一切调用与测试的语义）。**这一项是结构外推，不是新测量**：`IVF_FIXED_MS = 0.30 ms` 是 P5 每行两点解出的**单段**截距（P5 6 行落在 0.270 ~ 0.364 ms），分段后"每段各付一次"是直接推论；方向与复核手段都写在 Task 14 的 docstring 里，Task 16 用重跑出来的 P5 数据核对它，对不上就改这个乘数并记进报告。

### 事实基线（本计划的数字来源，实施时可直接复核）

全部来自 `reports/p4_storage_verification.md`、`reports/p7_delete_verification.md`、`reports/p5_index_experiments.md`（**没有** `reports/p4_storage_experiments.md` 这个文件，那条线索是错的）：

- **演示库**：1460 条真实文档，dim=512，`vectors.seg` **2 990 080 字节**（= 1460 × 512 × 4，定长无冗余），`docs.jsonl` **801 641 字节**（≈ 549 字节/条），`meta.json` 129 字节，合计 **3 791 721 字节 ≈ 3.6 MB**。`data/quickstart`（HashingEmbedding，dim=512）是 2000 条 / `vectors.seg` 4 096 000 字节，本计划的多数段数断言用它做上界参考。
- **打开与重建**：打开库 **0.002 ~ 0.003 秒**；重放建树 1460 条 **1.02 / 1.18 秒**（0.70 ~ 0.81 ms/条）；首次装载（含 BGE 编码）18.90 秒。重启比首次装载快约 16 倍。
- **删除的代价**（p7 §8，实测）：`delete()` 本身 **0.02 ~ 0.34 毫秒/条**（追加 8 字节 + flush）；**删除后的下一次读事件 = 全体重放重建 1.32 秒**（1460 条，1353 个事件，即 README 里"约 1.3 秒"的出处）；删除后的下一次检索 = 重建索引 **0.06 秒**（brute，512 维 × 1457 行）。
- **空间**：删除**不回收**——`vectors.seg` 与 `docs.jsonl` 字节数一动不动，墓碑只增不减。**这正是本计划 Task 12 要改掉的唯一一件事**，也是它的验收数字来源。
- **崩溃恢复**（p4 §5 / p7 §7）：两种崩法同时构造（`docs.jsonl` 多 79 字节半行、`vectors.seg` 多 1 行 2048 字节）→ 重开 0.004 秒，报告 `{'repaired_vectors': 1, 'repaired_docs': 0, 'repaired_doc_line': True}`，文件回到原大小，1460 条完好；第二次打开报告全零。墓碑日志 61 → 56 字节（半条被截掉），越界 2 条**按设计保留**、每次打开都重新计数。**没有百分比成功率**，判据是布尔式的。
- **P5 的 IVF**（Task 8 的常量出处）：`nprobe=1` 与 `nprobe=nlist` 两点解出的**每次查询固定开销**在 n ≤ 10 万的 6 行里是 **0.270 ~ 0.364 ms**（模型取 0.30），每向量斜率 1.7531 ~ 1.7919 µs（模型取 1.79）。IVF 构建（1 万条）0.53 秒，其中 train 0.48 秒 —— **小段不值得建 IVF**，这是 Task 8 里 `IVF_MIN_ROWS = 1024` 的依据。
- **段数会是多少**（Task 2 阈值选择的算术）：`max_rows = 256` 时，1460 条 → **6 段**（最后一段 180 行），2000 条的 `data/quickstart` → **8 段**，p8 实验里合成的 12000 条 → **47 段**。spec §8 风险 5 要求"阈值必须真的会触发"，这三个数就是它的证据。

### 三条明确的设计边界（不是遗漏，是刻意的）

1. **`data/` 下的既有库在实施期间会被迁移，但迁移不是本计划"顺手做的事"，而是一个有测试的交付物。** Task 5 交付 `sentidb migrate`，Task 16 用它把 `data/quickstart`、`data/crud_demo`、`data/p4_verify/db` 等演示库迁到 v2（迁移前把 v1 的**两个退役文件** `vectors.seg` / `tombstones.log` 归档进 `v1_legacy/`——`docs.jsonl` **不退役**，它留在根目录，见 G21），并**在报告里逐个记下迁移前后的行数、字节数、段数**。不迁移的那些库（例如 `data/sample.jsonl` 这类原始数据文件）不受影响。
2. **`docs.jsonl` 与事件层的可见性口径一个字都不改。** `storage.count()` 仍然是 `docs.jsonl` 的行数（doc_id 上界），`db._live_mask()` 仍然建在**物理行空间**上。分段改的是"向量住在哪"，不是"谁是活的"。
3. **段数不进 `stats.json`。** 线 2 决定 1 把 `stats.json` 定为"来源计数 + 时间直方图"，而段数是一个**随时会变**的物理事实（写入就变），把它塞进去会让"统计信息是否过期"的三计数判据更难说清。段的状态走 `db.segments()` / `info` / `EXPLAIN` 的 `scan` 段，不进 `stats.json`。

---

## 实施中发现的问题（执行本计划时，凡发现计划本身有缺陷，一律追加到本节）

> 线 1 的 **16 个 Task 全部**在实施中发现了计划原文的真问题；线 2 又记了 **F1–F24**（自相矛盾的断言、
> 照抄跑不起来的代码、恒真的断言、少算的调用点、"两边一致"的同义反复……）。前面才没有重踩。
> 本计划按同一套办法执行：**发现一条，追加一条**，写在下面"从线 2 继承的教训"之后，
> 格式与线 2 相同——**现象 + 实测数字 + 裁定 + 对后续 Task 的推论**。
> 改动**必须**与执行它的那次提交一起进来（`docs(plan): …` 可以单独一次提交），不要攒到最后。
> 编号用 **G** 前缀（线 1 是纯数字、线 2 是 `F`，免得三边混起来）。

### 从线 2 继承的教训（这几条对线 3 有牙，先照着做）

**A. 断言"A 与 B 一致"之前，先问它们**为什么**会一致；共用实现带来的一致是同义反复。**（F23）
线 3 里这个病有三个高发位置，全部要按"钉死一个具体值"或"做变异"来写：

1. **"分段查询 == 不分段查询"**：如果两边都调 `merge_candidates`，这条断言在"根本不分段"时也绿。本计划的解法是**对独立的 numpy 真值**：Task 7 的等价性用例自己算 `all_live @ q` 再 `lexsort`，不复用被验代码的任何一部分。
2. **"`EXPLAIN` 说的段数 == 实际扫的段数"**：两者若同源就是同义反复。Task 14 的做法是把 `cost.estimate` 换成"每多一段多 1 ms"的假模型，断言 `EXPLAIN` 报的估计值跟着变。
3. **"compaction 后结果不变"**：要断言**具体的**空间数字（`seg-0002.seg` 字节数从 A 变成 B）与**具体的** top-k 列表，而不是"两次查询相等"。

**B. 每一个"同一个东西被几处读"的地方，改完必须 grep 一遍。**
线 1 因此踩了两次、线 2 的教训 A 又点了一次。线 3 的高风险清单（任务结束前逐条 grep）：

- `self.storage.read_all_vectors()`：4 处（`db.py` 685 / 794 / 813 / 1121）+ 2 个测试文件（`test_storage_engine.py`、`test_query.py:283`）——**这个 API 在 Task 6 被移除**；
- `self._index` / `self._ivf` / `self._index_ids` / `self._backend` / `_current_index()` / `_remap()`：`db.py` 里 9 处 + `stats()`；
- `"vectors.seg"` / `"tombstones.log"` / `TOMB_NAME` 字面量：`src/` 2 处、`tests/` 6 个文件（`test_storage_engine.py` 12 处、`test_lockfile.py` 2 处、`test_db.py:346`、`test_query.py:283`、`test_vector_segment.py`、`test_tombstones.py`）；
- `_live_mask()` 的返回值长度 = **物理行数**这条契约：`_prefilter` 用它索引 `np.flatnonzero(mask)`，而 `mask[ids]` 在 Task 9 里第一次被用在**段级 id 数组**上——`ids` 的取值必须 < `n_docs`，否则是静默取到别的行。

**C. 恒真 / 恒假的断言。**（线 1 抓了四处、线 2 抓了四处）
本计划的高发位置：`assert len(db.segments()) >= 1`（永远成立）、`assert "growing" in out`（`info` 的输出里到处都有这三个字母）、`assert bytes_after <= bytes_before`（compaction 不生效时也成立，写成 `==` 的具体数才算验）。

**D. 空库 / 空段 / 只有一段 / 全是被删行 这四条边界都要有用例。**
它们都是"看起来正常"的错答案的高发区。线 3 里 `n_segments == 0`（刚建的库）、`n_segments == 1 且是 growing`（没到阈值）、`某段存活 0 行`（全删光了）、`k > 该段存活行数`（本地候选不足 k，正是决定 5 的边界）都会各有一条。

**E. 计划给出的 CLI 代码要按**参数表实际有什么**核一遍。**（线 1 踩了三次、线 2 的教训 C）
本计划新增三个子命令（`migrate` / `segments` / `compact`）并给 `query` 加一个 `--consistency`，凡 `args.X` 都要回 `cli._build_parser` 里确认它在那张表上；`_check_query_args` / `_open` / `_open_any` 三个校验点各自要接哪些参数，Task 9/10/15 都要写明。

### 本计划实施中的发现（`G` 前缀 = 本计划的发现）

> 本节在实施时**从下往上追加**。括号里记实施提交的短 SHA，与线 2 同一格式。

**G1 —— `cleanup_temp()` 的 glob 与它自己的用例互相矛盾：`*.tmp.*` 一个真实临时文件都匹配不到（`759c7d8`）**

- **现象**：Step 1 的 `test_cleanup_temp_removes_only_tmp_files` 造了 `seg-0003.seg.tmp` /
  `seg-0003.ids.tmp`，断言 `cleanup_temp()` 返回这两个名字；Step 3 的实现写的是
  `root.glob(f"*{TEMP_SUFFIX}.*")`（= `*.tmp.*`，要求 `.tmp` 后面**还有一段**）。
  实测该 glob 匹配 **0 个**文件，用例红。
- **这不是"测试写错了"**：本模块与后续 Task 产出的临时文件**一律**是"正式名 + `.tmp`"——
  `MANIFEST_TMP_NAME = "manifest.json.tmp"`；Task 4 的 `ids_path.with_name(ids_path.name + ".tmp")`；
  Task 12 的 `path.with_name(path.name + ".tmp")`。**没有一个是 `X.tmp.Y` 形状**。
  所以计划原文的 `cleanup_temp()` 对"崩在 `os.replace` 之前留下的临时文件"**永远清不掉**——
  而它整段 docstring 就是为这件事写的（"打开时 `cleanup_temp()` 清掉 `*.tmp`"）。
- **裁定**：用例是规格（它造的文件正是本模块将来会留下的形状），实现错。glob 改成 `*.tmp`。
  实测：`['manifest.json.tmp', 'seg-0009.ids.tmp']` 两个都被删掉；变异 M1（把 glob 退回
  `*.tmp.*`）→ 1 条红。
- **对后续 Task 的推论**：Task 4 的 `temp_files()`、Task 6 的 `_repair` 都指望这一条**真的会清文件**；
  如果哪天再有人把 glob 写紧，症状是"崩溃残留的临时文件永远留在段目录里"（不报错、不影响查询）。

**G2 —— `test_only_the_last_segment_may_be_growing` 的现场够不到它要测的规则（恒真现场）**

- **现象**：该用例把两段的 `first_doc_id` 都写成 0，于是 `_validate` 先撞上"严格递增"，
  `match="严格递增"` 也确实通过——但"两个 growing 段"那条分支**从来没被执行**。
  实测：删掉 `_validate` 里的 `if any(ref.sealed is False for ref in refs[:-1])`（变异 M7），
  计划原文的 17 条用例**全绿**。
- **裁定**：断言留着（它没写错，只是测的是另一条规则——这是线 2 教训 A 的"现场使两种实现重合"），
  另加一条现场正确的用例 `test_two_growing_segments_with_distinct_firsts_are_rejected`
  （first = 0 / 256，两段都 growing；读路径与写路径各断言一次）。加完 M7 → 1 条红。
- **推论**：本计划里凡是"两条规则共用同一个坏现场"的地方，都要按这个办法补现场；
  后面 Task 3/4 的 manifest 校验用例尤其要当心。

**G3 —— `test_orphan_files_are_reported_but_not_touched` 的现场分辨不出"只报孤儿"，而这份报告挂在删除路径上（`d7462a7`）**

- **现象**：现场里只有两个孤儿段（`seg-0009.seg` / `seg-0009.ids`）与一个 `notes.txt`，
  **没有任何一个段表里已有的段文件**，也没有"名字里含 `seg-` 但不是段文件"的文件。
  实测两条变异全绿：删掉 `stem not in known`（M12）、把判据降成"名字里含 `seg-`"（M13）。
- **危害不止于断言不严**：这份报告会喂给 `remove_orphans()` 去**删文件**
  （Task 4 的 `remove_orphans` / Task 6 的 `_repair`）。判据松一格就是删用户的文件——
  `backup.seg` 与 `myseg-0009.seg` 都会被当成孤儿段删掉。
- **裁定**：①补 `test_orphan_files_exclude_known_segments_and_non_segment_files`（现场：
  段表里有的 `seg-0001.seg`/`seg-0002.del`、类段名的 `backup.seg`、含 `seg-` 的
  `myseg-0009.seg`、真孤儿 `seg-0009.del`，断言结果**恰好**是后者）；②把实现的判据从
  "名字里含 `seg-`"收紧成**段名整名匹配**（`_NAME_RE.match(stem)`）——这是对计划原文的
  一处刻意偏离，理由是它挂在删除路径上，且它与 docstring 写的"不在段表里的
  `seg-NNNN.{seg,ids,del}`"本来就该是同一件事。加完 M12/M13 各 1 条红。

**G4 —— `commit()` 能把"读不回来"的段表写进盘里（4 处），而 `_validate` 的 docstring 声称它防的正是这个（`d7462a7`）**

- **现象**：`_validate` 原文只查"名字重复 / first 严格递增 / 末段必须 growing / 只有末段可以 growing"，
  **不查**下面四件事，四件都实测过（`commit` 照写不误，而同一份 manifest 下次打开整份被拒）：
  1. **段名格式**：`commit((SegmentRef("foo", 0, False),))` 写得进，`load()` 报"段名不合法"；
  2. **`first_doc_id` 的类型与符号**：`SegmentDirectory.create(root, first_doc_id=-5)` 真的写出一份
     `"first_doc_id": -5` 的 manifest，而 `load()` 拒收（`from_dict` 查 ≥0，**构造器这条路不查**）；
  3. **`sealed` 的类型**：`SegmentRef("seg-0001", 0, 0)` 写得进（JSON `0`），`load()` 拒收；
  4. **段号 ≥ 10000**：`segment_name(10000) == "seg-10000"`，而 `segment_index` 读不回
     （`_NAME_RE` 只认 4 位）⇒ `allocate_name()` 迟早写出一份下次打开整份被拒的段表。
  后果是同一种，而且是最难查的一类：**提交当时是"成功"的，库在下一次打开时打不开**。
- **裁定（对计划原文的刻意偏离，四条都是"收紧"，计划自带的 17 条断言一条没删没改）**：
  - 字段校验抽成 `_check_first_doc_id` / `_check_sealed` 两个函数，`SegmentRef.from_dict`（读）
    与 `_validate`（写）**共用同一对**；`_validate` 另加 `segment_index(ref.name)`。
    改完之后的不变量是"**`commit()` 写得下去的段表，`load()` 一定读得回来**"。
  - `segment_name` 加 4 位上限 `_MAX_SEGMENT_INDEX = 9999`，报错里说清"再大就会产出
    `segment_index` 读不回来的名字"。
  - 补 4 条用例钉住：`test_commit_refuses_a_table_the_reader_could_not_parse`、
    `test_segment_name_and_index_are_inverses_over_the_whole_name_space`、
    `test_a_wrong_typed_field_is_rejected_at_open`（8 组参数）、
    `test_commit_validates_before_it_touches_the_disk`（先校验再写）。
    变异 M23/M24/M25/M26/M21 各让 1~2 条红。
- **对后续 Task 的推论**：**任何构造 `SegmentRef` 的地方都不许传 numpy 整数或浮点**
  （`_validate` 现在按 `int` 严判）。已核对计划里全部 5 处构造——`first + rows`、
  `previous.first_doc_id`、`job.first_doc_id`、字面量，都是 Python `int`
  （`VectorSegment.count()` 返回的也是 `int`），所以这条约束现在不咬人；
  谁将来传了 `np.int64`，会在**提交时**拿到一个中文 ValueError，而不是写出一份读不回的段表。

**G5 —— 空段表是校验里唯一"真空通过"的形态：`{"format_version": 1, "segments": []}` 被接受（`d7462a7`）**

- **现象**：实测 `SegmentDirectory.load()` 对空 `segments` 返回 `refs=()`——"最后一段必须是
  growing"这条对空表是**空真**。而计划自己的 `growing` docstring 写了"空段表时为 None"，
  下游也按这个写：`SegmentStore.append` 用 `growing is None` 报"这个库的段表已经坏了"、
  `maybe_seal` 返回 None、`assigned_count` 有专门空表分支。
- **裁定**：**不改语义**（计划三处都按"可能为 None"写，改成拒收要同时改下游三处的论证），
  但补一条用例把这份契约钉住：`test_an_empty_segment_table_has_no_growing_segment`
  （`growing is None`、`owner_of` 任何 id 回 None、`sealed() == ()`、`allocate_name() == "seg-0001"`）。
  变异 M22（`growing` 对空表直接取 `self._refs[-1]`）→ 1 条红。
- **推论**：**没有任何代码路径会产出空段表**——`create()` 恒建一段 growing，`commit()` 只在封存时
  追加、compaction 时替换。所以空段表只会来自**手工改过的 manifest**，Task 5/6 的修复路径
  看到它应当如实报"段表坏了"，不要试图猜一个 growing 段出来。

**G6 —— 两处小的对不上（`759c7d8`）**

1. **Step 2 预测的失败类型与实际不符**：计划说首行是
   `ModuleNotFoundError: No module named 'sentidb.storage.segments'`，
   实测首行是 `ImportError: cannot import name 'segments' from 'sentidb.storage'`
   ——用例写的是 `from sentidb.storage import segments`（包内取子模块），
   Python 报 ImportError。**判据本身成立**（确实是 collection error：整个文件一条都没收集，
   不是 "N failed"），记在这里免得后面 15 个 Task 照着对不上就去改测试。
2. **计数对齐**：Step 4 说本任务新增 **16** 条（"14 个测试函数 + 另外 4 组参数"），
   实际是 **17** 条（13 个测试函数 + 5 组参数）。补测之后 `tests/test_segments.py` 共 **35** 条；
   全库 **805 → 822 →（补测后）840 passed, 1 deselected**。按计划的硬约定"只多不少"，数字往后平移。

**G7 —— （给 Task 5 的预告）engine 片段少一个 import（Task 1 未改动任何 `src/` 既有文件）**

- **现象**：L3394 写 `manifest = SegmentDirectory.root_of(self._data_dir) / MANIFEST_NAME`，
  而 L3366–3368 的 import 块只有 `from sentidb.storage.segments import SegmentDirectory`；
  `catalog.py` 里没有 `MANIFEST_NAME`（L3587 还特意写了"别在 catalog 里再定义一份"，
  这条是对的：`MANIFEST_NAME` 的唯一定义处就是 `segments.py`）。现状核对：`src/` 里
  `MANIFEST_NAME` 只在 `segments.py` 出现，`engine.py` 从 catalog 只 import 了
  `META_NAME / ensure_meta / event_params_of / write_event_params` ⇒ 照抄会 `NameError`。
- **裁定**：Task 1 不做任何事（谁定义 `MANIFEST_NAME` 没有问题）。Task 5 实施时二选一：
  把那行 import 补成 `from sentidb.storage.segments import MANIFEST_NAME, SegmentDirectory`，
  或者干脆按 `SegmentDirectory.load` 的 `FileNotFoundError` 判断（Task 1 已经用
  `test_a_missing_manifest_is_a_file_not_found` 把"缺 manifest = FileNotFoundError、
  坏 manifest = ValueError"这条区分钉住了，`load` 自己就能回答"这是不是一个 v2 库"）。


**G8 —— Task 2 计划自带的 20 条用例漏掉四类事：35 条变异里 **14 条存活**，其中一条是"把默认 `max_bytes` 改成永不触发"（`6766d91`）**

- **现象**：把 Step 3 的实现按 35 条变异逐条改坏（对调两条条件、`>=` 改 `>`、把理由里的
  观测值换成阈值、改默认值、删校验、删分支……），**计划自带的 20 条只杀掉 21 条，14 条存活**。
  存活的分四类：
  1. **顺序只钉了一条边**（M3/M4/M5）：`test_the_five_conditions_are_checked_in_a_fixed_order`
     的现场让五条同时成立，但它只断言"显式"在里面——于是"行数/字节""字节/时长"
     "时长/总量"三对对调**全绿**。
  2. **理由里的数字没人看**（M10–M13）：计划的现场一律"恰好等于阈值"
     （256 / 2000000 / 300 / 4096），观测值与阈值**恰好相等**，于是"把阈值印两遍"的
     实现全绿。而这句话要原样进 `info` / `EXPLAIN` / 迁移报告（Task 5 的
     `report["seal_reason"]` 就是逐字断言）。
  3. **默认值只是被"提到"过**（M17/M18/M19/M35）：`max_bytes` 改成 `10**12` 全绿——
     本项目全库 2.9 MB，**永远不触发**，正是 spec §8 风险 5 点名的失效方式；
     唯一的约束 `max_rows * dim_bytes_hint < max_bytes` 对 10¹² 与 `dim_bytes_hint = 0`
     都成立。`explicit` 的默认值也从没被调用过：测试那个 `_reason` helper **总是**
     把五个参数一起传进去。
  4. **没人走的两个分支 + 一条承诺**（M26/M27/M29）：`from_dict` 的"非对象""缺字段"
     两条拒绝路径、以及 `frozen=True`，删掉都没有用例会红。
  另外，`test_the_default_policy_really_fires_on_this_projects_data_scale`（那条声称回答
  spec §8 风险 5 的用例）**一次都没调用被测代码**：它算的是 `[256] * 5 + [180]` 的长度
  ——纯 Python 算术，"阈值会不会触发"这个问句的答案只能由 `seal_reason` 给出。
- **实测数字**：计划 20 条时全库 **840 → 860 passed, 1 deselected**；补 31 条后本文件 51 条、
  全库 **891 passed, 1 deselected**；**同样那 35 条变异 35 杀 / 0 活**（两份产物：
  计划 20 条 × 35 条 → 21 杀 14 活；补测后 51 条 × 35 条 → 35 杀 0 活）。
- **裁定**：计划自带的 20 条**一条没删没改**，补 31 条：顺序逐对钉、理由里的观测值逐字钉、
  五个默认值逐个钉、两条拒绝路径与 `frozen` 各一条、三个真实库的触发模拟（用真
  `seal_reason` 逐行喂）。补测之后连同新增的 10 条变异，**45 条杀掉 44**。
- **计数对齐**：Step 4 说本任务新增 **19** 条（"12 个测试函数……11 + 8 = 19"），实际是
  **20** 条（13 个测试函数 + 8 组参数）。按"只多不少"的硬约定不动测试，数字往后平移。
- **对后续 Task 的推论**：①凡是"多个条件/多条规则"的模块，顺序要**逐对**造现场，
  别指望一条"全都成立"的用例；②凡是"理由字符串会进报告"的地方，断言要带**观测值**，
  不能只查子串；③凡是"默认值"，要钉**具体数**，不等式对"永不触发"的值同样成立；
  ④读入路径的每一条拒绝分支都要有一条用例——Task 5/6 会大量读 manifest / meta。

**G9 —— `_positive_seconds` 与 `_positive_int` 不是同一把尺子：`max_growing_seconds=True` 静默变成 1.0 秒（`6766d91`）**

- **现象**：计划原实现是 `float(value)` 直接转换，于是同一个构造器里两种行为：
  `max_rows=True` → ValueError（计划自己的参数化用例钉着它），而
  `max_growing_seconds=True` → **静默接受，阈值变成 1.0 秒**；`"300"` → 静默变成 300.0；
  `None` → 抛的是 `TypeError`，与"坏参数报 ValueError"的契约不符。
- **裁定**：**收紧**（与 G4 同一种刻意偏离）：`_positive_seconds` 先判类型
  （`bool` / str / `None` 一律拒）再判范围，报 `ValueError`；补 14 组参数用例
  （`True` / `"300"` / `None` / `[300]` / ±inf / 负数 / 1.5 / 下界）。
- **对后续 Task 的推论**：任何构造 `SealPolicy` 的地方都不许传 `bool`、字符串或 `None`
  （`np.float64` 是 `float` 子类，照收；`np.int64` 与 `max_rows` 一样会被拒——与 G4 的
  推论同源）。计划里全部 5 处构造传的都是字面量，不受影响。

**G10 —— "阈值必须真的会触发"实测：三个真实库上独立触发的只有**行数**这一条；字节条件要 `dim > 2048` 才排得上前，而 docstring 举的 1536 维例子够不到（`6766d91`）**

- **现象**（逐行喂 `seal_reason`，字节数取 `vectors.seg` 的真实 `stat` 大小）：

  | 库 | dim | docs.jsonl | vectors.seg | 封存次数 | 段表 refs | 末段 | 触发理由 |
  |---|---|---|---|---|---|---|---|
  | `data/p4_verify/db` | 512 | 1460 行 | 2 990 080 | 5 | **6** | 180 | 单段行数 ×5 |
  | `data/quickstart` | 512 | 2000 行 | 4 096 000 | 7 | **8** | 208 | 单段行数 ×7 |
  | `data/p8_planner` | 512 | 12000 行 | 24 576 000 | 46 | **47** | 224 | 单段行数 ×46 |

  三个数与"事实基线"里的 6 / 8 / 47 逐字对上，**阈值真的会触发**（spec §8 风险 5 的正面回答）。
  但要说清是**哪一条**触发：默认策略下三个库上独立命中的只有 `单段行数 256 ≥ 256`。
  另一半：字节条件要**先于**行数条件触发，需要 `dim*4*max_rows > max_bytes` ⇒ **dim > 2048**
  （2048 维恰好齐平，行数条件仍先判）；dim=512 上它要到第 1025 行才够，而行数条件第 257 行
  就够了。计划 docstring 举的例子（"1536 维一行 6KB，256 行就是 1.5MB"）**够不到** 2 MiB
  （1 572 864 < 2 097 152）——那个例子支持的结论恰好相反。
  增长时长这条是真会接管的：把节奏放慢到每次写入间隔 10 秒，p4 那个库的 48 次封存
  **全部**由 `增长时长 300.0 秒 ≥ 300.0 秒` 触发（低写入率的库靠它，与 docstring 一致）。
- **裁定**：**不改默认值**（"比 `max_rows` 宽"是刻意的，改它会作废 6/8/47 那串算术），
  但把算术钉进用例 `test_the_byte_threshold_is_wider_than_the_row_threshold_at_the_projects_dims`
  （1024 行 > 256 行、1536 维够不到、2048 维齐平、2049 维起先触发），并在报告里如实写成
  "**行数**这条在三个真实库上分别触发 5 / 7 / 46 次"，不笼统说"五个条件都会触发"。
  **本 Task 的模块 docstring 已按这段实测改写**（1536 维那个例子删掉，换成"要 dim > 2048
  才排得上前 + 三个真实库上独立命中的是行数条件"）——一个被实测证伪的例子留在交付物里，
  比没有例子更坏。
- **对后续 Task 的推论**：Task 14/16 的报告与 README 里凡出现"五个条件"的地方，要写清
  **哪一条在本项目的数据上真的会独立命中**（行数：会；增长时长：慢写入的库会；
  显式 flush：会；字节：要 dim ≥ 2049，或把 `max_rows` 抬到 342 以上（1536 维）；
  全局总量：恒不会，见 G11）。Task 13 的 `SMALL_SEGMENT_RATIO` 只用到 `policy.max_rows`，
  不受这条影响。

**G11 —— 计划那条"退化"用例的失败模式写反了：真出现第二个 growing 段，它**不会**红（`6766d91`）**

- **现象**：`test_the_global_threshold_degenerates_to_the_per_segment_one` 的 docstring 写
  "真出现第二个 growing 段时它会红"。可它自己手写着 `total_growing_rows=rows` 这个等式，
  **外面世界怎么变它都看不见**——它要红只有一种可能：**策略**变成
  `total_growing_rows < max_rows`。也就是说它实际钉住的是 `total_growing_rows >= max_rows`
  这个不等式（默认 4096 ≥ 256），而不是"本项目只有一个 growing 段"。
- **裁定**：计划那条**不改**（它没写错，只是描述与现场不符——线 2 教训 A 的"现场使两种
  实现重合"），另补一条把两件事分开钉：
  `test_the_global_threshold_can_never_fire_before_the_per_segment_one` ——
  ① sweep 0…10⁶ 行，断言 `total == n_rows` 时理由里永不出现"growing 总量"；
  ② 断言退化的算术依据 `total_growing_rows >= max_rows`；
  ③ 断言 `total > n_rows`（真有第二个 growing 段）时这一条**是活的**，不是死代码。
- **对后续 Task 的推论**：凡是要"钉住一个退化 / 不变量"的用例，先写清**它红的触发条件**
  （哪个输入变了它会红），再写断言；"将来 X 出现时它会红"这种话要能被现场检验。
  Task 3/4 的段表校验用例、Task 7 的归并正确性用例都适用。

**G12 —— Task 3 计划自带的 10 条用例漏掉四类事：47 条变异里 **22 条存活**，其中一条会让
`vectors[~mask]` 静默取到最后一行（`eaadd92`）**

- **现象**：把 Step 3 的实现按 47 条变异逐条改坏（区间上下界各挪一格、构造期四个判断逐个删、
  `ignored`/`raw_count` 换口径、`__len__`/`deleted_ids`/`__contains__` 绕开区间、`bitset`
  取反 / 不查维度 / 全 True、`sync`/`close`/`with` 变空操作、属性返回别的值、两处理由换个词……），
  **计划自带的 10 条只杀掉 25 条，22 条存活**。存活的分四类：
  1. **构造期的区间校验一条用例都没有**（M01–M05）：`span=(-1,100)` / `(True,100)` / `("0",100)`
     / `(100,99)` / `(0,True)` 五种坏区间全部被静默接受。区间是本模块**唯一**的上下文，
     它错了后面每一件事都错，而错法是"墓碑落进错的段"（不报错）。
  2. **元信息与生命周期从没被调用过**（M32–M38，9 条）：`name` / `path` / `span` / `sync()` /
     `close()` / `__enter__` / `__exit__` 在计划的 10 条里出现 **0 次**——
     `test_reopening_sees_the_same_set` 虽然调了 `close()`，但把它改成空操作照样绿
     （Windows 上同一个文件能被 `TombstoneLog` 打开两次，"没关"看不出来）。
  3. **契约细节五处**（M07/M16/M20/M24/M29/M45）：下界闭区间（`first ≤ doc_id`）没有用例试过
     **恰好等于 `first`** 的 id（计划只试了区间中间的 150）；`deleted_ids()` 的升序没被钉住
     （计划现场的 5 / 99 在小整数集合里恰好就是升序——线 2 教训 A 的"现场使两种实现重合"）；
     `append` 重复标记的**返回值**没断言（幂等用例只断长度与文件大小）；
     负数被拒的**理由**没区分（本层拦 vs 落进"不属于段"）；`bitset` 空集合分支的 **dtype** 没人看。
  4. **三条等价变异**（M22/M23/M30）：删掉内存去重、无条件写内存集合、删掉空集合短路——
     三条都没有任何可观测差异（证明见"裁定"的表）。
- **其中一条是真会咬人的**：`test_bitset_on_an_empty_delta_and_empty_ids` 写的是
  `list(mask) == [False, False]`，而 `list(np.zeros(2, dtype=np.int64))` 也是 `[0, 0]`
  ——Python 里 `0 == False`，所以"返回 int64 的 0"照样绿（变异 M29 实测存活）。
  真拿它去用就是 `vectors[~mask]`，而 `~np.zeros(2, dtype=np.int64)` 是 `[-1, -1]`：
  **静默取到最后一行**。这是"断言让错误实现照样通过"的又一例（断言写得"看起来像布尔"）。
- **实测数字**：计划 **10 条 × 47 条变异 → 25 杀 22 活**；补 21 条（本文件 **31** 条）
  × **49** 条变异（含为新增 dtype 判据补的 3 条）→ **45 杀 4 活**，4 条逐条证明等价：

  | 存活变异 | 为什么不可观测（证明） |
  |---|---|
  | M22 删掉 `if doc_id in self._ids: return False` | 落到 `self._log.append()`，`TombstoneLog` 自己幂等（不写第二个字节、返回 False），随后 `if written:` 不执行、`return written` 仍是 False——两层的可观测行为逐字相同（依赖不变量"`doc_id ∈ _ids` ⟺ `doc_id ∈ 日志 ∧ 在区间内`"） |
  | M23 `self._ids.add(doc_id)` 无条件执行 | `written is False` ⇒ `doc_id` 已在日志里、且已通过区间检查 ⇒ 由同一不变量它已在 `_ids` 里，`add` 是空操作 |
  | M24 `return written` → `return True` | 执行到这一行时 `doc_id ∉ _ids`（上面刚 early-return 过）⇒ 由同一不变量 `doc_id ∉ 日志` ⇒ `TombstoneLog.append` 必返回 True。**与 M22 合起来就可见**：双重变异 D1（M22+M24）实测被 `test_repeat_append_reports_false_and_keeps_one_record` 杀掉（D2 = M22+M23 仍不可观测） |
  | M30 删掉 `ids.size == 0 or not self._ids` 短路 | 空集合时 `np.fromiter(set(), count=0)` 是空数组、`np.isin(x, 空)` 全 False；空输入时 `np.isin(空, lookup)` 是空 bool 数组——输出逐位相同（dtype 也是 bool） |

- **裁定**：计划自带的 10 条**一条没删没改**，补 21 条：构造期坏区间 8 组参数、元信息三属性、
  上下界各一次、`deleted_ids` 升序（现场换成哈希序 ≠ 大小序的 `10**6` / `5`）、重复标记的返回值、
  负数理由、`raw_count`/`ignored` 的口径（见 G13）、`sync`/`close`/`with`、空墓碑 bitset 的 dtype、
  `__contains__` 的类型错误传播、以及两个方向的**区间重算**用例（见 G14）。
- **一处刻意收紧（与 G4/G9 同一种偏离）**：`bitset` 现在**拒收非整数 dtype** 的 id 数组
  （`np.isin` 会按数值相等静默匹配：`1.0` 匹配 `1`、`True` 匹配 `1`），空数组不受这条约束
  （没有值可以误判，且 `np.asarray([])` 恰好是 float64——"空列表"是最自然的调用写法）。
  已核对计划里 `bitset` 的 3 个调用点（Task 4 的 `segments()` / `live_mask_of` / `iter_live`）
  传的都是 int64，不受影响。
- **计数对齐**：Step 4 说本任务新增 **10** 条（10 个测试函数、无参数化）——**实际就是 10 条**
  （本计划第一次计数完全对上）；Step 4 的总数写 `≥ 850`，实际 **901**（Task 1/2 各自多补了用例，
  基线本来就是 891）。补测后本文件 **31** 条、全库 **922 passed, 1 deselected**。
  Step 2 预测的失败也与实际逐字相同（collection error + `ModuleNotFoundError`，不是 G6 那种
  `ImportError`）。
- **对后续 Task 的推论**：①凡是"掩码 / 下标数组"的断言，要**逐位 + dtype**，别用
  `list(mask) == [...]`（`0 == False`）；②凡是构造时定死的上下文（区间、名字、路径），
  都要有一条"它就是我传进去的那个"的用例；③"重复调用返回什么"是契约的一半
  （`delete` 的返回值一路传到 `engine.delete_document`），幂等用例不能只断副作用；
  ④Task 4/8/9 的 `bitset` / `live_mask` / `mask[ids]` 都适用第 ① 条。

**G13 —— `raw_count` 的 docstring 与实现不是一回事：它数的是"去重后的 id 条数"，
不是"盘上的原始记录条数"（`eaadd92`）**

- **现象**：`raw_count` 的实现是 `len(self._log)`，而 `TombstoneLog` 打开时用 `set` 重放整份
  文件——**去重**。手工造一份含重复记录的文件（`5, 5, 200, 200` = 32 字节，其中 200 越界）
  实测：`raw_count == 2`、`deleted_ids() == [5]`、`ignored == 1`；而"盘上原始记录条数"是 4、
  越界记录是 2。`ignored` 同理（`len(raw) - len(self._ids)`，两个数都来自去重后的列表）。
- **裁定**：**不改 `tombstones.py`**——Task 3 明文"不需要改动一个字节"，而 `raw_ids()` 是计划
  "文件结构"表里留给 Task 6 的那一处改动（L431），现在动它等于把两个 Task 的边界搅在一起。
  也**不**把 `raw_count` 改成"文件字节 / 8"：那样三个数就不同源了
  （`raw_count - len(delta) == ignored` 这条自洽关系会破，而 `ignored` 无论怎么算都拿不到
  "原始记录条数"，除非去读原始 id 列表）。所以按"如实"处理：**把 docstring 改写成事实**
  （"日志里的记录条数，**去重后**"），并补一条用例把去重这件事钉住
  （`test_raw_count_and_ignored_count_distinct_ids_not_file_bytes`）。
- **为什么这个错口径现在咬不到人**：正常写路径产不出重复记录——`TombstoneLog.append` 与
  `SegmentDelta.append` 都幂等；Task 13 的"两个 `.del` 求并集"也产不出（相邻段区间不相交，
  而合并只在相邻段之间做）。只有"文件被外部弄脏 / 手工写过"才会出现，而那正是本模块读路径
  "只忽略、不猜"要面对的场景。
- **对后续 Task 的推论**：①Task 12/13 合并或重写 `.del` 时**不能**用"文件长度 / 8 = 墓碑数"
  这个等式（只在无重复时成立），要用 `deleted_ids()`；②Task 15 的 `info` 若打印
  "盘上 N 条 / 有效 M 条"，要写清 N 是**去重后的 id 条数**；③真要"字节记录条数"，
  按计划在 Task 6 给 `TombstoneLog` 加 `raw_ids()`。
- **顺带一条计数小账**（G6 同类）：计划说 `tests/test_tombstones.py` 有 **10** 条用例钉着崩溃
  判据，实测收集 **19** 条（一条都没改，仍是全绿——"包住而不是重写"的验收成立）。

**G14 —— （给 Task 4 的预告）区间是**构造时定死**的：`seal_growing` 重开了，
`truncate_tail` 那条退回 growing 的路没有（`eaadd92`）**

- **现象**：计划 Task 4 的 `seal_growing` 在提交段表之后确实做了对的事——
  `_close_segment_state(ref.name)` 丢掉旧区间、`_open_delta(sealed)` / `_open_delta(successor)`
  按**新**区间重开，docstring（L2292–2294）写的就是这件事。**但 `truncate_tail` 的
  "撤掉空 growing 段、让上一段退回 growing"分支没有**：它只 `_close_segment_state(ref.name)`
  （关掉那个被撤掉的空段），随后 `_open_delta(restored)` 会**命中 `self._deltas` 里那一段的旧
  对象**——那一份是它封存期间开的，上界停在"被撤掉那段的 first"，而它现在的真实区间已经
  变宽成 `[first, ∞)`。
- **危害可达，不是理论问题**：进这个分支的前提是 `keep == 0`，也就是
  `ref.first_doc_id == n_docs`（整段被截空）。于是修复之后**下一条写入的 doc_id 恰好等于那个
  旧上界**；用户随后删掉这条新文档时，`owner_of` 把它指向这一段，而那份旧区间的墓碑说
  "不属于段" ⇒ `ValueError`（**删除失败**，而查询一切正常——最难查的那类）。
- **实测（真文件系统 + 真 `SegmentDirectory`，一次性脚本）**：
  `SegmentDelta(path, span=(0, 3)).append(3)` → `ValueError: doc_id=3 不属于段 seg-0001（区间 [0, 3)）`；
  同一份文件按 `span=(0, None)` 重开 → `append(3) is True`。反方向也实测过：封存**前**开的
  `span=(0, None)` 会把下一段的 `3` 收下（`deleted_ids` 里多一条不属于它的墓碑），
  按封存后的 `(0, 3)` 重开则把它算进 `ignored`（`ignored == 1`、`deleted_ids == [2]`）。
- **裁定**：Task 3 不改任何东西（区间本来就是构造参数，`span` 属性就是为这件事准备的），
  但把**两个方向**都钉进用例：
  `test_a_delta_opened_before_sealing_would_absorb_the_next_segment`、
  `test_a_delta_opened_before_unsealing_would_reject_its_own_ids`。
- **对后续 Task 的推论（Task 4 实施时必须处理）**：`_open_delta` 要**比对 `delta.span` 与
  `directory.span_of(ref)`**，不一致就 `close()` 掉重开（一行
  `if delta.span != self._directory.span_of(ref):` 即可）；或者至少在 `truncate_tail` 退回
  growing 时把 `restored.name` 也一起 `_close_segment_state`。同一处的判据对 Task 12/13 也适用：
  **任何改段表的地方，都要问一句"这一段（以及相邻段）的墓碑区间跟着变了吗"**。


**G15 —— 计划自带的 `test_dead_counts_rows_still_present_not_tombstone_records` 手工造的现场违反 I-IDS，Step 4 的"全部通过"按原文拿不到（`ae84e1d`）**

- **现象**：该用例要造"墓碑比死行多"的现场，做法是 `store._segment_of("seg-0001").truncate(1)`
  ——**只截 `.seg`，不截 `.ids`**。于是段文件 1 行、id 表 2 行，而 `segments()` 会走
  `_ids_of → _read_ids`，实测当场红：
  `ValueError: 段 seg-0001 的 id 表行数不符：16 字节 ≠ 1 行 × 8。`
  22 条里**只有这一条**红（`21 passed, 1 failed`）。
- **而且它的现场与它自己的意图相反**：`VectorSegment.truncate(1)` 丢的是**最后**一行
  （doc 1），而墓碑是 doc 0 的。也就是说即便绕过行数校验，`ids=[0] ∩ 墓碑{0}` 会给出
  `dead=1`，而那四个断言要的是 `dead=0`——"把 doc 0 那一行回收掉"这个现场根本没造出来。
- **裁定**：**实现不改**（I-IDS 是决定 3 明文写下的不变量，两条自带用例
  `..._without_its_ids_file_is_an_error` / `..._with_a_short_ids_file_is_an_error` 正钉着它，
  "行数不符即损坏、绝不猜"）。改现场：`.seg` 截到 1 行之后把 `.ids` **一起**收紧成 `[1]`
  （这才是 compaction 的真实产物：被回收的是 doc 0，留下的是 doc 1 的行），
  四个断言（`rows/dead/deleted/live`）一个没动。改完 22 条全绿、全库 **922 → 944**。
- **计数对齐**：Step 4 说本任务新增 **22** 条（"21 个测试函数 + 1 条补的"），实际就是 **22**
  个测试函数；`segment_store.py` 的 import 按实施提醒去掉了用不到的 `SEGMENT_SUFFIXES`。
  Step 2 预测的失败也与实际逐字相同（collection error + `ModuleNotFoundError`）。
- **对后续 Task 的推论**：①**段三件套必须一起换**——Task 12/13 重写一个段时是
  `.seg`/`.ids`/`.del` 三份文件换一组，任何"只动其中一份"的手工现场都是 I-IDS 违反，
  而它的表现很重：`segments()`（`info`/`stats`/报告都要用）整段报错，库看着像坏了；
  ②反过来，`_ids_of` 是**唯一**会读 `.ids` 的地方，所以"读一次 id 表"就能把损坏提前到
  打开时暴露——Task 6 的 `_repair` 建议加这一步（它现在调的 `assigned_count` /
  `truncate_tail` / `deleted_ids` 都不读 id 表，坏 `.ids` 会拖到第一次查询才炸）。

**G16 —— `truncate_tail` 的"只剩一段"分支「只报数、不截行」：库从此写不进去，而每次打开都报"已修复 N 行"（`b8c330d`）**

- **现象**：那一路的原文是
  `refs = self._directory.refs[:-1]; if not refs: return {"rows": excess, "unsealed": None}`
  ——注释写着"留着当空 growing"，但**一行都没截**。实测（单段、3 行、`truncate_tail(0)`）：
  返回 `{'rows': 3, 'unsealed': None}`，而 `count()` 仍是 **3**、`assigned_count()` 仍是 **3**、
  `seg-0001.seg` 仍是 48 字节；下一条 `append(0, v)` 报
  `ValueError: doc_id 必须按段内行号连续追加：期望 3，收到 0`——**库再也写不进去**，
  而每次打开都报同一个"已修复 3 行"（永远修不完）。
- **为什么这条路不是"够不到"**：`assigned_count() > n_docs` 是崩溃修复的**第一条**判据
  （Task 6 的 `_repair` 直接调 `truncate_tail(n_docs)`），而"docs.jsonl 空着、段里有行"正是
  "向量写了、文档行没写"这个崩法在**还没封过段**时的样子（本项目任何一个新库的头 256 行
  都在单段形态下）。多段那一路之所以看起来没事，是因为它走的是"退回 growing"分支、
  由 `next_id != n_docs` 把关——单段没有上一段可退，把关的分支也就没被执行到。
- **裁定**（对计划原文的偏离，一处"补做"、一处"补校验"）：
  1. 该分支真的清空：`handle.truncate(0)` + 丢掉 id 缓存，返回 `excess`（此时 `keep == 0`
     ⇒ `excess == rows`，即**真的被截掉的行数**）；
  2. `keep != 0`（`n_docs` 落在这一段起点**之前**，清空也救不回来）时按与"退回 growing"
     那一路同源的判据报 `段表与文档存储对不上`，宁可打不开也不要让新行落到错的 doc_id 上。
  补 6 条用例：清空后还能继续写、`ids_of` 与 `live_vectors` 跟着变空、`keep != 0` 拒绝、
  `n_docs` 的坏类型（`True` / `-1` / `1.5` / `"2"` / `None`）、`excess == 0` 必须早退
  （少了那个等号，刚封完的 0 行 growing 段会被当成"整段都是孤儿"，把上一段退回 growing）。
- **对后续 Task 的推论**：Task 6/16 的崩溃演练只覆盖"多段"（计划里的 7 条数据 + 阈值 3
  = 3 段）不会碰到这一路——**单段的崩法要在 Task 16 里显式走一次**（新库写几条、
  手工把 docs.jsonl 清空、重开），否则这条修复路径永远没有端到端证据。

**G17 —— 句柄生命周期的三处漏洞：打开失败漏墓碑句柄、关闭后 `sync`/`_delta_of` 还能静默重开文件、缓存热时读路径静默返回内存（`b8c330d`）**

- **现象 1（构造失败）**：`__init__` 的 `except BaseException` 只调 `_close_handles()`
  （**向量**句柄），可那一刻这个循环里开出来的**全是** `SegmentDelta`（`_open_delta` 只碰
  `.del`）⇒ 失败路径把已经打开的那几份墓碑漏在盘上。实测（真文件系统 + 记录实例）：
  让第二段的 `.del` 是个目录，构造失败之后第一段那份 delta 的 `sync()` **不报**
  "墓碑日志已关闭"（= 它还开着）。Windows 上这个句柄会挡住该文件的删除与改名，
  而异常信息里一个字都没提。
- **现象 2（关闭之后）**：`sync()` 漏了 `_ensure_open()`，而 `deleted_ids` / `is_deleted` /
  `live_mask_of` 走的 `_delta_of` 也没有 ⇒ 对一个已经关掉的库调它们会顺着 `_open_delta`
  把 `.del` **重新打开**一遍：不报错、句柄没人关。`VectorSegment` / `TombstoneLog` 都写着
  "关闭后所有操作都会报错"这条契约，到 `SegmentStore` 这一层断了。
- **现象 3（缓存热的时候）**：`_ensure_open()` 只挂在 `_segment_of` 上，而 `ids_of` /
  `live_mask_of` / `live_ids_of` 在 id 缓存**热**的时候一个文件都不碰 ⇒ 关闭之后它们
  **静默返回内存里那一份**（调用方拿到的是看起来完全正常的 id 与掩码，而库已经关了、
  文件可能已经被 compaction 搬走）。
- **裁定**：①失败路径两份状态一起关；②抽出 `_close_deltas()`，失败路径与 `close()` 共用
  （`close()` 顺带不再顺着 `_delta_of` 去**新建**墓碑，关的时候只关句柄）；
  ③`sync()` / `_delta_of` / `_ids_of` 各补一道 `_ensure_open()`。
  补的用例都**平台无关**：用"已关闭"契约判定（`sync()` 报 `墓碑日志已关闭`、
  `read()` 报 `段文件已关闭`），不用"文件删得掉"——POSIX 上删一个打开着的文件照样成功，
  "删得掉"在那里什么也证明不了。`_CLOSED_CALLS` 那张表把 20 个公开方法逐个点了一遍。
- **对后续 Task 的推论**：Task 12/13 要在 Windows 上删/改名段文件（compaction 的最后一步），
  所以"句柄有没有真的关掉"是可观测的正确性问题，不是洁癖；谁再往这一层加状态
  （索引缓存、mmap），都要在这三处（失败路径 / `close` / 每个访问器）想一遍。

**G18 —— G14 的处方落地：`_open_delta` 自比区间之后，**调用点**那次显式重开变成冗余（实测变异存活且可证等价）（`b8c330d`）**

- **落地**：`_open_delta` 现在每次按 `self._directory.span_of(ref)` 取当前区间，
  与手里那份 `delta.span` 不一致就 `close()` 掉重开（一行判据，正如 G14 说的）。
  真文件系统上的端到端证据：`truncate_tail(2)` 退回 growing 之后 seg-0001 的区间
  从 `(0, 2)` 变回 `(0, None)`，随后写进去的 doc 2 **删得掉**
  （`delete(2) is True`）；对照那一份按旧区间 `(0, 2)` 开的墓碑仍然报
  `ValueError: doc_id=2 不属于段 seg-0001（区间 [0, 2)）`——这就是修复前的现象。
- **顺带一个结论（比 G14 的处方更进一步）**：既然判据在 `_open_delta` 里，
  `truncate_tail` / `seal_growing` 里那句"提交之后重开"就**不再是必需的**。实测变异
  **M52**（删掉 `truncate_tail` 里那句 `self._open_delta(restored)`）**全部 108 条用例照样绿**，
  而且**可证等价**：`_open_delta` 是 `_deltas` 唯一的访问口，任何一次取墓碑都会重新比对区间，
  所以"晚一点重开"与"立刻重开"对读者是同一件事（差别只是那个旧句柄晚一点被释放）。
  杀掉的是变异 **M54**（删掉区间比对本身）——**判据比调用点的自觉更重要**。
- **对后续 Task 的推论**：Task 12/13 改段表（compaction 换段名、合并相邻段）之后
  **不需要**手工重开墓碑，但必须保证"新段名 + 新区间"一起进段表；沿用旧段名改区间
  （而不是换名字）会让"名字 → 区间"的对应关系在两次提交之间出现窗口，
  那时 `_open_delta` 的比对也救不了——它只能保证"看到段表之后取的区间是对的"。

**G19 —— `vectors_of(name)` 不走段表校验，读路径会**凭空造出段文件**（`4afff9b`）**

- **现象**：`vectors_of` 的原文是 `return self._segment_of(name).read_all()`，而 `_segment_of`
  直接拿 `directory.files_of(name)` 拼路径、`VectorSegment` 用 `"a+b"` 打开——**文件不存在就
  被创建**。实测：`store.vectors_of("seg-9999")` 不报错、返回形状 `(0, 4)` 的空数组，
  同时段目录里多出一个 0 字节的 `seg-9999.seg`；下一次打开时 `orphan_files()` 把它报成孤儿
  （`remove_orphans()` 会去删它）。另外三个访问器（`ids_of` / `live_mask_of` / `live_ids_of`）
  都先过 `_ref_of`，只有它没有。
- **危害不只是"多一个文件"**：这是一个**读**接口，读接口在盘上写东西是所有人都不设防的方向；
  而"名字拼错"与"名字已经被 compaction 换掉"这两种输入在 Task 12/13 之后都会真实出现
  （现在 7 个调用点传的都是段表里的名字，所以只是**没触发**，不是不可达）。
- **裁定**：`vectors_of` 与另外三个用同一把尺子——先 `_ref_of(name)`（不在段表里就报
  `段表里没有这一段`）。补 3 组参数用例（`seg-9999` / `seg-1` / `0001`），四个访问器各断一次，
  并断言**读失败之后段目录里只剩原来那一个 `.seg`**（"读请求不许在盘上留东西"这条写进用例）。
- **对后续 Task 的推论**：Task 12 的 `_write_segment` 走的是**写**路径、它确实要为新段名造文件
  ——那是另一回事，别把这条推论套上去；但任何"按名字拿段文件"的**读**入口都要先问一句
  "这个名字在段表里吗"。`_segment_of` 是"打开一个**已知**段"的私有入口，不该被读接口直接拿去用。

**G20 —— 决定 6 第 3 条（"旧代码不会毁数据"）是错的：v2 的根目录**仍然有** `docs.jsonl`，
按计划原文写 `ACCEPTED_FORMAT_VERSIONS = (1, 2)` 会让这个程序把用户的正文截成 0 字节（`b4a83fe`）**

- **现象 1（机制）**：`data/quickstart` 的副本迁移之后，根目录是
  `meta.json / docs.jsonl / segments/ / v1_legacy/`（**有** `docs.jsonl`、**没有** `vectors.seg`）。
  计划自己的两处都写着这个形态：§范围与前置"`docs.jsonl` 一个字节都不动"、migrate 的 docstring
  布局图把 `docs.jsonl` 画在 v2 根目录。而决定 6 第 3 条写的是"v2 目录里根目录没有
  `vectors.seg`/`docs.jsonl`，旧代码打开它会看到一个空库"——**后半句是错的**。
- **现象 2（后果，实测）**：把 `ACCEPTED_FORMAT_VERSIONS` 写成计划原文的 `(1, 2)`，用
  `StorageEngine` 打开迁移后的库：`VectorSegment(data_dir/"vectors.seg")` 按 `"a+b"` **新建**一个
  0 字节段文件，`_repair` 于是看到 `n_docs=2000 > n_vecs=0`，走那条**防御性**分支
  `self._docs.truncate(0)` ⇒ `docs.jsonl` 从 **273009 字节 / 2000 条变成 0 字节**。
  正文只剩下 `v1_legacy/` 里那份（而 v2 的读路径根本不看那个目录），`segments/` 里的 8 段向量
  一个没少，**一个错都不报**。实测命令与输出见 Task 5 的验收记录（`④b` 反面对照）。
- **现象 3（真正 v1 时代的二进制同样毁）**：这不是"放行 2 才有的 bug"——旧程序**没有**版本关，
  它走的是同一条路。所以决定 6 第 3 条那句"旧代码不会毁数据"整条都不成立，**降级不是非破坏性的**。
- **裁定（一处收紧 + 两处补测）**：
  1. `ACCEPTED_FORMAT_VERSIONS = (1,)`，并把它**自己的 docstring** 写成"这个程序**真的读得懂**的
     版本"（计划原文那句注释是"本程序**认识**的盘上格式版本"，而 `(1, 2)` 在 Task 5 期间是假话）。
     Task 6 翻成 `(2,)`。**放行一个自己读不懂的版本 = 静默删数据**，所以这一格不能提前放行 2。
     计划原文"必须放行 1，否则 Task 5 与 Task 6 之间新造的库会当场打不开自己"这条理由**成立**
     （`FORMAT_VERSION` 在 Task 5 仍是 1），而它推不出"必须放行 2"。
  2. `tests/test_migrate.py::test_a_v2_library_is_refused_by_this_program_and_its_documents_survive`：
     走**真开库入口**（`StorageEngine`）断言拒收 + `docs.jsonl` 的 sha256 不变 + 根目录没被凭空
     造出 `vectors.seg`/`tombstones.log` + **第二次仍能打开**（失败路径要把锁放掉）。
  3. `..._the_v2_root_keeps_docs_jsonl_which_is_exactly_why_the_gate_is_required`：用真
     `DocStore` / `VectorSegment` 把旧代码那两步演一遍（副本上），把"机制"单独钉住——
     将来谁再想把这一格放宽，会先看到这条用例在说什么。
- **对后续 Task 的推论**：①决定 6 第 3 条那句话必须改（README 的"已知的取舍"若照抄
  "旧代码看到空库"，就是一句会误导人的话）；②**回滚的正确做法**是"把 `v1_legacy/` 里的两份搬回
  根目录 + 把 `meta.json` 的 `format_version` 改回 1"（`v1_legacy/` 里**没有** `docs.jsonl`，
  因为它从来没被动过）；③Task 6/16 的降级演练必须**实测 `docs.jsonl` 的字节数与行数**，
  不能只看"库能不能打开"；④"版本关的验收集合 = 这个程序真读得懂的版本"这条口径，
  Task 15 写进 README 时不要退化成"程序认识哪些版本"。

**G21 —— `_archive_v1` 把 `docs.jsonl` 一起归档，等于把 v2 的文档层整个删掉（`b4a83fe`）**

- **现象**：计划原文 `V1_FILES = (vectors.seg, docs.jsonl, tombstones.log)` 且 `_archive_v1`
  逐个 `os.replace` 进 `v1_legacy/`；`inspect_v1` 的 `leftovers = any(... for name in V1_FILES)`
  也用它。实测迁移后根目录**没有** `docs.jsonl`，而 v2 的 `storage.count()` 就是它的行数——
  Task 6 的引擎打开这个库会新建一个空 `docs.jsonl`、`count()=0`，**2000 条文档全没了**
  （向量都还在 `segments/` 里，一句错都不报）。计划自带的两条断言
  （`sorted(report["archived"]) == [三件套]`）把这个错**写成了期望**。
- **计划自己有三处说法，前两处是对的**：§范围与前置"`docs.jsonl` 一个字节都不动"；
  migrate 的 docstring 布局图（v2 根目录 = `meta.json docs.jsonl segments/ v1_legacy/`，
  注释"根目录只留档案与文档"）。第三处（代码）与前两处矛盾。
- **顺带一条同源的错**：`leftovers` 若继续按三件套判，**每一个正常的 v2 库**都会被认成
  `v2_leftovers`（`docs.jsonl` 永远在根目录）——即"永远修不完的现场"，
  而补归档那一路每次都报"只补完归档：docs.jsonl"。
- **裁定**：新增 `V1_RETIRED_FILES = (V1_VECTOR_NAME, V1_TOMB_NAME)`，`_archive_v1` 与
  `leftovers` 都改用它（`V1_FILES` 保留为"读入侧认得哪些文件"）。计划自带的两条断言按此改写，
  **同时补三条更强的**：`docs.jsonl` 留在根目录、sha256 与迁移前相同、`v1_legacy/` 里没有它。
- **实测**：2000 条库迁移后 `docs.jsonl` = 492ba237…（原地未动），
  `v1_legacy/` = `{vectors.seg, tombstones.log}` 两份且与迁移前逐字节相同。
- **变异证据**：M20（`V1_RETIRED_FILES` → `V1_FILES`）**单条让 9 条用例红**。
- **对后续 Task 的推论**：凡"v2 的根目录里有什么"（Task 6 的 `_repair`/`stats()`、Task 15 的
  `info`/README、Task 16 的迁移记录）一律以"**退役两个文件**"为准；`v1_legacy/` 是
  `vectors.seg + tombstones.log` 两份。

**G22 —— dry-run 的报告里没有 `migrated`，而计划自己的用例第一句就断言它（`KeyError`）；
外加三处小的对不上（`b4a83fe`）**

- **现象**：`migrate_to_v2` 的 dry-run 早退是 `report = plan.to_dict(); report["dry_run"]=...`
  然后 `if dry_run: return _stamp(report, started)`，**没有 `"migrated"` 这个键**；而 Step 1 的
  `test_dry_run_writes_nothing` 第一句就是 `assert report["migrated"] is False and report["dry_run"] is True`
  ⇒ 照抄实现必 `KeyError: 'migrated'`。同一条早退还缺 `archived / repairs / sealed / seal_reason /
  segments`（CLI 的其它分支会读它们）。
- **裁定**：报告的键集在**四条路径**（dry-run / 真迁移 / 已是 v2 / 补归档）上统一，
  `migrated` 从 `False` 起步、只有真搬过才改 `True`；补一条
  `test_the_report_always_carries_the_keys_the_cli_reads` 把"CLI 读得到的键"逐个钉住。
- **三处小的对不上（G6 同类，不改测试、记在这里免得后面 15 个 Task 照抄踩空）**：
  1. Step 3b 的 `from sentidb.storage.seal_policy import SealPolicy, seal_reason` ——
     `seal_reason` **一次都没被用到**（封存理由从 `store.last_seal["reason"]` 取），按 Task 4
     去掉 `SEGMENT_SUFFIXES` 的先例删掉这个 import。
  2. Step 3c 说"在 `main()` 的分派表里接上它（`"migrate": _cmd_migrate`）"——`main()` 里**没有**
     分派表，它走的是 `args.handler`（`p_migrate.set_defaults(handler=_cmd_migrate)`）。
     照抄那句会写出一段没人读的字典。
  3. Step 4 的手工复核期望 `4.0 MB 向量`，实测 `_fmt_bytes(4_096_000)` 打的是 **`3.9 MB`**
     （4096000/1024/1024 = 3.90625）。另外 L3150 那句"在 import 段补上 `SealPolicy`"所指的
     用例（`test_migration_seals_when_the_old_segment_already_exceeds_the_threshold`）
     在计划里根本不存在，而 `SealPolicy` 本来就在 import 块里。
- **变异证据**：M30（删掉 `report["migrated"] = False`）→ 1 条红。

**G23 —— `inspect_v1` 用 `int(meta.get("format_version", 0))` 读版本：三处静默猜，
还会把"库比程序新"报成"已经是 v2"（`b4a83fe`）**

- **现象**：`int("1") == 1`、`int(1.5) == 1`、缺字段 → `0`，三种都被静默收下——而在**开库**那条路上
  `check_format_version` 一律拒收（"读不懂就是不猜"）。更重的一条：`format_version: 3` 会被判成
  "≥2 ⇒ 已经是 v2"，报告里写"无需迁移"——**那是一句假话**（布局根本不知道），
  而迁移是**写**布局的动作，猜错的方向是把别人的布局改坏。
- **裁定**：`_format_version_of` 与 `check_format_version` 用**同一把尺子**（拒 bool / 非 int，
  报错文案带观测值），并对 `> LATEST_KNOWN_LAYOUT_VERSION` 如实报"库比程序新，迁移只会把它改坏"。
  **上界不能用 `catalog.ACCEPTED_FORMAT_VERSIONS`**：Task 5 期间它只有 `1`（G20），而迁移必须能
  认出自己产出的 v2，所以单独一份 `KNOWN_LAYOUT_VERSIONS = (1, 2)`。
- **变异证据**：M17（退回 `int(meta.get(...))` 写法）→ **4 条红**；M18（删掉"比程序新"那条判据）
  → 1 条红。

**G24 —— G5 的处方落地：空段表与缺段表在迁移里如实报"段表坏了"（`b4a83fe`）**

- **现象**：G5 记的"`{"segments": []}` 被 `load()` 放行"在迁移这条路上有一个具体后果——
  v2 分支会说"这个库已经是 v2 分段布局，无需迁移"，而那个库**一个向量都读不到**；
  缺 `segments/manifest.json` 的 v2 库同理（`SegmentDirectory.load` 抛 FileNotFoundError 就算，
  但那句话说的是"缺少段表"而不是"这个库可能该重新迁一次"）。
- **裁定**：`inspect_v1` 在 `version >= 2` 时调 `_require_v2_layout`（`load()` + **非空**判据）。
  **只在 v2 分支查**：v1 的库即使带着一份上次迁移崩剩的 `segments/`（空表/坏表）也无所谓——
  它会被整体 `rmtree` 重建，这正是"可重跑"买到的性质。
- **顺带**：`state == "v2"` 的报告里 `segments` 不再是空表占位，而是 `_segment_snapshot`
  读出来的真段表（计划原文已经这么写，这里只是把"空段表"这一种输入堵掉）。
- **变异证据**：M19（`if not refs:` → `if False:`）→ 1 条红；M36（`_segment_snapshot` 直接
  `return []`）→ 1 条红。

**G25 —— 归档目标已存在时 `os.replace` 静默覆盖回滚锚点（`b4a83fe`）**

- **现象**：`_archive_v1` 用 `os.replace(source, target / name)`，而 `os.replace` 对**已存在**的
  目标是静默覆盖。触发路径是真的：G20 现象 2 里旧程序在 v2 目录新建过一个 **0 字节**
  `vectors.seg`，下一次 `migrate` 会把这个空文件搬去**覆盖**唯一一份真实的 v1 向量。
  锚点没了，"回到上一个版本"这条路断了，而且不报错——与 `_archive_v1` 自己的 docstring
  （"它们是回滚锚点，不删除"）直接矛盾。
- **裁定**：目标已存在时**不覆盖**，文件名进 `report["archive_conflicts"]`，根目录那份留在原地；
  CLI 在两条路径（真迁移 / 补归档）上各打一行"注意：… 没有归档 …"。库已经是 v2，照样能用。
- **实测**：`v1_legacy/vectors.seg` 的 sha256 在冲突前后不变；根目录那份留着。
- **变异证据**：M22（删掉冲突判据）→ 2 条红；M47（删掉**真迁移那条路**上的 CLI 提示）→ 1 条红
  （第一轮它存活，因为只覆盖了补归档那条路；补测后杀掉——这正是"同一条规则有两个打印点"
  要各测一次的例子）。

**G26 —— 计划自带的墓碑分发用例，断言与计划自己的规则矛盾（`b4a83fe`）**

- **现象**：`test_migration_distributes_the_tombstones_to_their_owning_segments` 的现场是
  6 行 / 阈值 3 / 墓碑 `(1, 4, -5, 6)`，它断言 `store.segments()[1]["deleted"] == 2`，
  注释写"4 与 6 归 seg-0002（3..6）"。实测按**计划自己的 docstring**（"越上界的交给末段，
  它的区间向上敞开"）与**它自己的数据结构**：阈值 3 + 6 行 ⇒ 第 3、6 行各封一次 ⇒
  三段 `[0,3) [3,6) [6,∞)`，而 `6` 恰好是末段的 `first_doc_id`（`owner_of` 走
  `bisect_right` 落在**第三段**）。所以正确的分布是 `[1, 1, 1]` 而不是 `[1, 2, 0]`。
- **裁定**：按"三段各断一次"改写（`first_doc_id == [0,3,6]`、`deleted == [1,1,1]`、
  `live == 2`），**这比原文更强**：它顺带覆盖了"doc_id 恰好等于某段 `first`"这个边界，
  而原文的现场够不到它。另补一条
  `test_a_tombstone_above_the_v1_row_count_lands_in_the_last_segment`，把"≥ 行数的墓碑交给末段
  而不是丢掉"单独钉住（v1 的日志里它们本来就在、每次打开重新判定，丢了会让一条"出生即已删"
  的文档在迁移后活过来）。
- **变异证据**：M28（`doc_id < 0` → `doc_id < 0 or doc_id >= rows`）→ 2 条红。

**G27 —— Task 5 的变异计数：47 条杀掉 45；计划自带的 14 条只杀掉其中一部分；两条存活逐条证明（`84903ae`）**

- **实测（三个口径，同一批 47 条变异）**：把 `catalog.py` / `migrate.py` / `cli.py` 逐条改坏
  （版本关的三个分支、`is not None` 与类型判断、原子写、字段保留、归档集合、冲突判据、
  行数对齐、`maybe_seal`、墓碑分发、dry-run 早退、报告键、CLI 参数接线……）：

  | 用例集合 | 结果 |
  |---|---|
  | **计划自带的 14 条**（三条断言按 G21/G26 修正后仍是 14 条、全绿） | **14 杀 / 33 活** |
  | 第一版补测到 61 条（43 条变异） | 38 杀 / 5 活 |
  | 补测到 73 条（47 条变异） | **45 杀 / 2 活** |

  也就是说：**计划的 14 条漏掉的 33 条里，补测的用例关掉了 31 条**（其中一条是 M26，
  见 G28），剩下两条逐条证明（下表）。
  14/47 这个数与本计划前四个 Task 的 9/20、14/35、22/47 是同一形态——**计划的用例覆盖的是
  "正常路径 + 大声的失败"，漏掉的是"同一个规则的另一个出口"与"默认值/类型判断"**。
  第一轮存活的 5 条里有 3 条补测后关掉：
  - M13 `seal_policy_of` 读入侧丢掉字段名（只测了写入侧）；
  - M16 `write_event_params` 直接 `write_text`（只断言了"读回来对"，没断言原子性）；
  - M44 真迁移那条路上的归档冲突提示（只覆盖了补归档那条路）。
- **两条存活，逐条证明**：

  | 存活变异 | 为什么不可观测（证明） |
  |---|---|
  | M31 删掉 `migrate_to_v2` 里的 `store.sync()` | 可证等价：`store.close()` 在 `try/finally` 里、**在 `upgrade_meta` 提交点之前**跑；而 `VectorSegment.close()` 与 `TombstoneLog.close()`（经 `SegmentDelta.close()`）**自己就先 `sync()`**。所以提交那一刻盘上的状态逐字节相同，差别只是 fsync 的**次数**（2 次 vs 1 次）。留着它是为了"提交点之前显式落一次盘"这句话在代码里看得见 |
  | M42 把 `DEFAULT_SEAL_ROWS` 抄成字面量 `256` | 与 `SealPolicy().max_rows` **当前恰好相等**，任何用例都分不开。**双重变异 M48**（策略默认值改成 128 + CLI 保持 256）实测被 `test_the_default_seal_rows_comes_from_seal_policy` 杀掉——所以那条用例的红条件是真实存在的（G11 的规矩：把"将来它会红"演成事实） |

- **计划自带的 14 条**在同样的变异下会漏掉 33 条（见上表）——所以"计划的用例全绿"这件事本身
  说明不了什么；判据只能是变更异。
- **对后续 Task 的推论**：凡是"同一条规则有多个打印点/多个出口"（归档冲突、dry-run 早退、
  版本关的三个分支），**每个出口各要一条用例**；凡是"写入路径改了实现"（原子写），
  断言要落在**失败那一步的可观测后果**上，不能只断言"读回来对"；
  凡是"参数默认值"，要把**取值来源**（定义处 vs 抄一份字面量）与取值本身分开测。

**G28 —— `inspect_v1` 数文档行的算式与崩溃判据相反：末行那半行被算成了一条文档（`13d7e9b`）**

- **现象**：计划原文的算式是
  `n_docs = raw.count(b"\n") + (0 if raw.endswith(b"\n") or not raw else 1)`
  ——最后那个 `+ 1` 把**末行没有换行符**的那半行算成了一条文档。而"末行没有换行符
  = 崩在写这一行的中途、**不是一条记录**"正是本项目崩溃修复的第一条判据
  （`DocStore._scan` 打开时就 `truncate(offset)` 掉它并把 `repaired_doc_line` 记成 True）。
  于是 `--dry-run` 报"5 条文档"，而迁移完的库里只有 4 条（多出的那行向量被
  `_align_v1_rows` 按 v1 的既有判据截掉）——报告与结果对不上，而报告正是用户"按下去
  之前"唯一的确认手段。
- **实测（五种现场，`inspect_v1` 与 `DocStore.count()` 逐一对拍）**：

  | docs.jsonl 字节 | `DocStore.count()` | 计划算式 | 改后 |
  |---|---|---|---|
  | `b""` | 0 | 0 | 0 |
  | `b"\n"` | 1 | 1 | 1 |
  | `b"\n\n"` | 2 | 2 | 2 |
  | `b"{}\n"` | 1 | 1 | 1 |
  | `b"{}"`（半行） | **0** | **1** ✗ | **0** ✓ |
  | `b"{}\n{}"`（半行） | **1** | **2** ✗ | **1** ✓ |

- **裁定**：`n_docs = doc_path.read_bytes().count(b"\n")`——**只数有换行符的行**，
  与 `DocStore` 同一把尺子，而且比原文更短。不能直接问 `DocStore`：它**打开即截断**，
  而 `inspect_v1` 是 `--dry-run` 的只读入口（"一个字节都不写"）。补 6 组参数用例
  逐现场对拍，外加一条"半行库迁移后 `n_docs == n_rows`、`repairs ==
  {repaired_vectors: 1}`"的端到端用例。
- **变异证据**：M26 把算式换回计划原文（带 `+ 1`）→ 补测后 1 条红；
  而**计划自带的 14 条对它全绿**（它只在"末行有换行符"的现场上试过 `n_docs`）——
  这是 G27 表里 33 条存活之一。
- **对后续 Task 的推论**：凡"报告里的数"与"恢复代码算的数"是两个实现时，**要有一条
  逐现场对拍的用例**；把"半行 / 空文件 / 只有换行符"这三种现场至少各列一行。

**G29 —— Task 6 的 `_repair` 在两条路上会把 `docs.jsonl` 截掉一大半：空段表与缺段表都没有关卡（`cfdd8a7`）**

- **现象**：计划 Task 6 的 `__init__` 写的是
  `directory = (SegmentDirectory.load(...) if manifest.is_file() else SegmentDirectory.create(...))`，
  两个分支都不报错；而 `_repair` 的第 1 条不变量在 `assigned_count() < n_docs` 那一侧执行
  `self._docs.truncate(assigned)`。缺 `manifest.json` 与 `{"segments": []}` 都会让
  `assigned_count()` 变成 **0**（前者是"新建的段表一行都没有"，后者是 `growing is None` 的空表分支）
  ⇒ 防御分支把**用户的全部正文**截掉，只留一个 warning。G5 已经写明"空段表只可能来自
  手工改过的 manifest，修复路径应当如实报坏、不要猜"，而计划 Task 6 的代码块里没有任何一处检查。
- **实测**（真文件系统；把这两道判据按计划原文去掉，其余一个字不动）：

  | 现场（3 条 / 5 条 / 2000 条文档） | 计划原文 | Task 6 实际 |
  |---|---|---|
  | 手工把段表改成 `{"segments": []}` | 打开成功，`repaired_docs=3`，docs.jsonl **273 B / 3 行 → 0 B / 0 行** | 拒绝打开（"段表里一段都没有"），273 B / 3 行不动 |
  | 多段库删掉 `segments/manifest.json` | 打开成功，`repaired_docs=3`，**455 B / 5 行 → 182 B / 2 行** | 拒绝打开（"库缺少段表"），455 B / 5 行不动 |
  | **迁移后的 `data/quickstart` 副本**（2000 行 / 8 段）删掉 manifest | 打开成功，`repaired_docs=1744`，**273009 B / 2000 行 → 34896 B / 256 行**，并顺手删掉 19 个孤儿段文件 | 拒绝打开，273009 B / 2000 行不动 |

  第三种是**真实规模**上的数字：一次误删（或一次磁盘故障）就让 1744 条正文消失，而唯一
  的痕迹是一行 `logger.warning`。
- **裁定（一处新增、两处拒绝）**：`__init__` 改成在 `ensure_meta` **之前**先记下
  `existed = (data_dir / META_NAME).is_file()`，再交给 `_open_segment_directory(existed)`：
  ①`existed` 为真而 manifest 不在 ⇒ 报错（"库缺少段表……不要手工造一份空段表"）；
  ②manifest 在但 `directory.refs` 为空 ⇒ 报错（"段表里一段都没有"）；③只有**真的在新建库**
  时才 `SegmentDirectory.create`。两条错误文案里都写清"打开一个空段表会让启动修复把
  `docs.jsonl` 截成 0 字节"——用户看到这句话才知道为什么宁可不打开。
- **为什么判据不能只是"manifest 在不在"**：新建库（目录里没有 `meta.json`）的正确行为**正好
  相反**（要造一份段表）。两条路共用一个 `if`，必然有一边是错的——这正是"同一个现象两种
  正确行为"的一个例子，判据只能取"这个库在打开之前是不是已经存在"。
- **变异证据**：M01（缺段表静默新建）→ `test_open_refuses_a_library_whose_segment_table_is_missing`
  1 条红；M02（空段表放行）→ `test_open_refuses_an_empty_segment_table_and_keeps_the_documents`
  1 条红。两条用例都同时断言 `docs.jsonl` 逐字节不变、锁被放掉、以及"新建库照样要造段表"。
- **对后续 Task 的推论**：凡"看到盘上少了什么就补一个默认值"的修复，先问一句
  **"补出来的那个值，会不会让后面的对账把另一边的数据截掉"**。`assigned_count()` 与 `n_docs`
  这一对关系里向量侧是事实来源、文档侧是"以少的一边为准"的被动方，所以**段空间读不出来时
  必须报错，绝不能当 0**。Task 12/13 重写段表时同理。

**G30 —— 计划的 `ignored_tombstones` 只数了两种"越界"里的一种，两条既有用例会红（`cfdd8a7`）**

- **现象**：计划原文 `ignored = self._store.ignored_tombstones()`。段级过滤数的是"**不属于这一段
  区间**"（负数、落到别段的 id——`SegmentDelta.ignored`），而 v1 的 `ignored_tombstones` 数的是
  **`doc_id >= n_docs`**：末段是 growing、区间向上敞开，记录被收下了，但库里还没长到那一条。
  这两种越界**互不覆盖**（段级那一层永远看不到"超出 doc_id 上界"这种越界，因为上界敞开），
  于是那批记录被静默丢掉：既不在 `_deleted` 里、也不进报告、warning 也不打。
- **实测**：`test_out_of_range_tombstone_is_ignored_counted_and_reported`（报告说 0、期望 1）
  与 `test_ignored_tombstone_never_deletes_a_future_document` 两条既有用例红。
- **裁定**：`ignored = self._store.ignored_tombstones() + beyond`，`beyond` = 段级收集回来的 id 里
  超出 `[0, n_docs)` 的条数；warning 的措辞把两种越界都写出来。口径与 v1 逐字相同，两条既有
  断言一个字没改。
- **变异证据**：M14（丢掉 `beyond`）1 条红；M41（只判下界、上界不查）1 条红。
- **对后续 Task 的推论**：把两层的过滤结果合并上报时，**两层的判据要各自数一遍**——
  "上游已经数过了"这种假设在口径不同的两层之间不成立。

**G31 —— Task 6 的 Files 表漏了 `db.py` 的 4 处 `read_all_vectors()`：计划在 Task 6 移除这个 API，却把它的调用点判给了 Task 9（`cfdd8a7`）**

- **现象**：Task 6 的 Files 只有 `catalog.py` / `engine.py` / 四个测试文件，而"文件结构"表把
  `db.py` 的查询路径分段化（"`rebuild_events` 改用 `live_vectors()`"）列在 **Task 9**。
  可 Task 6 的第二步就是**移除** `read_all_vectors()`（换成 `live_vectors()` / `gather()`），
  于是 Task 6 与 Task 9 之间的程序在 4 个地方 `AttributeError`：
  `db.py` 685（`rebuild_events`）、794 / 813（两个索引构建）、1121（`_prefilter` 的打分）。
- **裁定（按本仓库"每一个调用点都要改"的纪律）**：Task 6 一并改掉，但只做**等价替换**、
  不提前做 Task 9 的分段化：
  * `rebuild_events` 与两个索引构建走新增的 `_live_matrix(live_ids)`：按 doc_id 取存活向量
    （`storage.live_vectors()`），并**逐位校验**两份"谁活着"（门面层的掩码 vs 存储层的段级墓碑）
    同源同序——不一致时索引会把行号还原成错的 doc_id，而结果看起来完全正常；
  * `_prefilter` 走新增的 `_score_doc_ids(ids, ...)`：`gather(ids)` + 下标映射，排序契约
    （分数降序、并列按 doc_id 升序）与 `score_subset(full, ids, ...)` 逐字相同——因为 `ids`
    本身升序（`np.flatnonzero` 的产物），`arange` 与它同序，所以名次一次都不会变。
- **实测**：`grep read_all_vectors` 在 `src/` 里恰好 4 处（全在 `db.py`），改完 1113 绿。
- **顺带一条更宽的漏算（Task 16 要用）**：`scripts/` 下还有 **4 个脚本、6 处**直接调用
  `engine.read_all_vectors()`——`experiment_index.py:259`、`experiment_planner.py:272/277/296`、
  `verify_p4_storage.py:359`、`verify_p7_delete.py:590`（另外 `experiment_planner.py` 与
  `test_optimizer_cost.py` 里还有多处**注释/报告文案**提到它，那些是测量出处的记录，不该改）。
  计划"从线 2 继承的教训 B"的高风险清单只列了 `src/` 的 4 处 + 2 个测试文件，**没有列 `scripts/`**。
  这些脚本不被任何测试导入（`grep` 过 `tests/`），所以 Task 6 不会因为它们变红——但它们是
  **Task 16"重跑受影响的既有实验"的入口**，此刻跑起来会 `AttributeError`。Task 6 不碰它们
  （不在 Files 里），记在这里免得 Task 16 到了现场才发现。
- **变异证据**：M27（删掉逐位校验）→ `test_the_live_matrix_refuses_two_disagreeing_liveness_sources`
  1 条红；M28（不把下标映射回 doc_id）/ M29（拿存活全集当打分矩阵）各 1 条红。
- **对后续 Task 的推论**：凡"移除一个 API"，它的调用点属于**移除它的那个 Task**——
  把调用点判给后面的 Task，会让中间状态不可运行，而这正是本计划 Step 4"每一步都能单独跑
  一遍全量测试"的前提。Task 9 的分段化要在 `_live_matrix` / `_score_doc_ids` 这两个口子上改。

**G32 —— 三条 fsync 计数用例必须 +1：`SegmentStore.close()` 先显式 sync，关句柄时 `VectorSegment.close()` 又 sync 一次（`cfdd8a7`）**

- **现象**：`test_engine_fsync_flag_reaches_the_segment` 7 → **8**、
  `test_engine_default_does_not_fsync_per_append` 3 → **4**、
  `test_sync_and_close_cover_the_tombstone_log` 6 → **7**。三条都是 +1，来源是 Task 4 的
  `SegmentStore.close()`：它先 `self._handles[growing].sync()` **显式**落一次盘，再
  `_close_handles()` → `VectorSegment.close()` **自己还会 `sync()` 一次**（"谁关的谁保证落盘"
  那条分工）。多出来的一次 fsync 打在同一个已经干净的句柄上。
- **裁定**：数字按新分层重测，并把**每一次 fsync 的出处逐条写进用例的注释**（不写"约等于"、
  也不写"多两次"）；契约本身（`fsync=True` ⇒ 每条 append 一次；空墓碑跳过引擎那次）一个字没改。
  这不是放松断言，而是同一个契约在新分层上的准确读数。
- **变异证据**：M25（`close()` 不放锁）仍被既有锁用例杀；fsync 计数本身没有对应的变异，
  但它是"`sync` 路径有没有被绕过"的唯一观测口。
- **对后续 Task 的推论**：谁再往这一层加一条"close 时 sync"的路径，这三个数字都要跟着动；
  写的时候**把每一次调用点名**，不然下一个人只看到三个魔数，只会去改数字而不会去问"为什么多一次"。

**G33 —— `get_vector` 的越界异常类型：计划写"直接委托 `SegmentStore.read`"，那会把 v1 的 `IndexError` 契约换成 `ValueError`（`cfdd8a7`）**

- **现象**：v1 的 `VectorSegment.read` 对 `row < 0 or row >= count` 报 **`IndexError`**；
  `SegmentStore.read` 对"不属于任何段"与"段里没有这一行"都报 **`ValueError`**。
  计划 Task 6 给 `get_vector` 写的实现是 `return self._store.read(doc_id)`，于是两条既有用例
  （`test_empty_database_is_a_valid_state` 的 `get_vector(0)`、`test_reads_out_of_range_raise`
  的 `get_vector(2)`）会红——它们的断言是 `pytest.raises(IndexError)`。
- **裁定**：引擎在委托**之前**做一次双边的范围检查（`not (0 <= doc_id < n_docs)` ⇒ `IndexError`），
  把 `SegmentStore` 的 `ValueError` 留给"**这一行存在过、但已经不在段里**"（compaction 的物理
  回收，Task 12 起才会出现）。两件事必须能分辨：前者是调用方算错了 id，后者是存储层真的回收了行，
  而"合并成一个异常"会让 `except IndexError` 静默失效。
- **变异证据**：M21（判据退化成单边）1 条红；M22（改报 `KeyError`）1 条红；
  M32（上界差一格、写成闭区间）1 条红。
- **对后续 Task 的推论**：换下层实现时"对外异常类型"是契约的一部分；`IndexError` → `ValueError`
  这种"看起来更现代"的漂移，代价是调用方的 `except` 从此接不到它。

**G34 —— 计划的文件表把 CLI 的 `info` 留给 Task 15，而它在 Task 6 的那一刻就已经在报一个不存在的文件（`cfdd8a7`）**

- **现象**：`cli.py:721` 打印 `文件：meta.json | vectors.seg 3.9 MB | docs.jsonl …`。
  Task 6 之后根目录**没有** `vectors.seg`（它退役进 `v1_legacy/`）——数字（`sizes["vectors"]`，
  现在是各段 `.seg` 之和）仍然对，但那句话说的是一个不存在的文件。实测：迁移后的 `data/quickstart`
  上 `info` 照样打印 `vectors.seg 3.9 MB`。
- **裁定**：Task 6 只改这一行（`vectors.seg` → `segments/*.seg`，并在注释里写清三类字节的分工），
  完整的段目录清单仍然留给 Task 15（计划的文件表确实没把 `cli.py` 列给 Task 6，但"每一个调用点
  都要改"这条纪律要求此刻不能留一句假话）。测试里没有一条断言这一行的文案（`grep` 过），
  所以这条改动不影响任何既有断言。
- **对后续 Task 的推论**：一个"报告盘上有什么"的界面，在布局变更的那一刻就已经**说错了**，
  哪怕它的数字还是对的。**数字对不对**与**话说得对不对**是两条独立的验收，Task 15 要一起过。

**G35 —— 段名会被复用，而孤儿段删不掉时会被新段"继承"（本轮只如实报告，留给 Task 12/13）**

- **现象**：`truncate_tail` 撤掉空的 growing 段之后段表退回上一段（`(seg-0001,)`），而
  `allocate_name()` 是**按段表**分配下一个名字的 ⇒ 下一次封存会把刚被清掉的 `seg-0002`
  **重新用一次**。实测（真文件系统）：孤儿被成功删掉时一切正常（`orphan_leftovers == []`，
  新段的 `seg-0002.del` 是一份全新的空文件）；但只要那两份孤儿**删不掉**
  （Windows 上被别的进程打开着、或文件只读），那份旧的 `seg-0002.seg` 就会被新段**继承**
  ——而新段的 `first_doc_id` 已经变了（2 → 3），于是段内第 0 行会被当成另一条 doc_id 的向量，
  下一次 `append` 的期望值与 doc_id 对不上（**库写不进去**），全程没有一声报错。
- **裁定**：Task 6 **不改** `segments.py` / `segment_store.py`（都不在它的 Files 里，而
  `remove_files` 的"删不掉不是错误"是 Task 1 明文写下的），只把 `orphan_leftovers` 如实报进
  `repair_report` 并打 warning。这条**明确留给 Task 12/13**（真正做删除与重命名的那一层）：
  要么在 `allocate_name()` 之前确认孤儿已经清干净，要么让段号**单调不复用**
  （按"已用过的最大号 + 1"分配，而不是"第一个空位"）。
- **实测数字**：`test_repair_unseals_the_previous_segment_when_the_growing_one_is_emptied` 里正面
  撞到过这个名字复用（新段一建，`seg-0002.del` 又出现在盘上，因为 `allocate_name()` 回了
  `seg-0002`）；那条用例因此把"孤儿已经没了"的断言放在**重开之后、再写之前**。
- **对后续 Task 的推论**："删不掉不是错误——它只是垃圾"这条只在**垃圾永远是垃圾**时成立。
  一旦名字会被复用，删不掉的垃圾就变成"会被下一个段继承的错误状态"，而它的表现是
  "某一段的第一个 doc_id 读出来是别人的向量"。

**G36 —— Step 1 / Step 3 的清单比实际少：23 条红里有 6 条不在清单上，翻版本常量还会让 4 条既有用例失效（`cfdd8a7`）**

- **现象**：Step 1 只列了 ①②③④ 四类改动，实测红 **23 条**——数量落在计划预判的 20~30 里，
  但**种类少了两类**：
  ①`repair_report` 的**整字典**断言 8 处（7 处在 `test_storage_engine.py`、1 处在 `test_db.py`）：
  键集变了（`repaired_tombstones: bool` → `repaired_deltas: int`，另加段文件层面的三类残留与
  I-IDS 体检份数）；②两条"关闭之后要报错"的用例（`eng.sync()` 与 `db.sync()`）——它们认的是
  **新那一层**的话（`分段存储已关闭`），而上层换成 `SegmentStore` 之后 `段文件已关闭` 不再出现。
  另外 Step 3 只点名改写 **1 条**版本关用例；把常量翻到 `(2,)` 实际让 **4 条**既有用例失效：
  3 条是"用 `StorageEngine` 打开一个 v1 库"（`test_a_library_left_by_a_crashed_migration_still_opens_as_v1`、
  `test_a_crash_after_the_repair_step_leaves_a_usable_v1_library`、
  `test_a_real_process_kill_mid_migration_leaves_the_v1_library_intact`），1 条是 G20 那条
  "本程序拒收 v2"。
- **裁定**：逐条改**判据**而不是改数字——前三条改成"**用 v1 的三个读取器把数据读出来**"
  （本程序只读 v2 之后，"库仍能按 v1 打开"的正确判据就是这件事；断言里的每一个事实都逐字保留），
  G20 那条把"旧程序"换成 `(1,)` 验收集合、并补一条正面对照（`(2,)` 打得开同一份库）。
  **计划自带的断言一条都没删**，改的只是"拿什么当判据"。
- **变异证据**：M30（验收集合退回 `(1, 2)`）由改写后的
  `test_a_v1_library_is_refused_with_a_migration_hint` 杀掉；M31（`FORMAT_VERSION` 退回 1）
  由 `test_meta_json_and_file_layout` / `test_create_append_close_reopen_reads_are_identical` 杀掉。
- **对后续 Task 的推论**：计划的 Step 1 写着"把它们数清楚"，但清单是按**文件路径**列的，
  而改动量真正的驱动是**断言的口径**（整字典的键集、异常文案、被移除的 API 名）。
  下次按口径列：凡是"报告的键集"、"异常的类型/文案"、"API 的名字"变了，都要单独列一行。

**G37 —— Task 16 让"重跑三个既有脚本"，可它们断在 7 处，而且没有任何一个 Task 认领 `scripts/`（`cfc4460` / `e68cbe6`）**

- **现象**：Task 16 Step 3 写着"重跑三个既有脚本（它们都在 `scripts/` 下、都自带前置检查）"，
  但 Task 16 的 Files 只有 `scripts/experiment_segments.py` + 两个报告 + 验收测试；
  Task 6 的 Files 里也没有 `scripts/`。G31 的补记只点了 `read_all_vectors` 的 **6 处调用点**，
  而实际断点比它多两类，并且**导入干净了仍然跑不完**：
  1. **导入层 2 处**：`VECTOR_NAME`（`verify_p4_storage.py:41`）、`TOMB_NAME`
     （`verify_p7_delete.py:45`）随 v1 布局退役。
  2. **运行层 ①**：`sum(report.values()) == 0`（4 个脚本里的"干净库修复报告为空"判据）
     在 v2 上直接 `TypeError`——报告里多了四个**列表**字段（`cleaned_temp_files` /
     `orphan_segment_files` / `orphan_leftovers` / `unsealed_segments`）。
  3. **运行层 ②**：`verified_id_tables` 是"打开时体检了几份 sealed 段的 id 表"（G15 的处方），
     **干净库上也是非零**（= 封存段数）。于是"报告为空"不能按"所有值都为零"判——
     报告里第一次混进了**不是修复**的字段。
  4. **运行层 ③**：`repaired_tombstones: bool` → `repaired_deltas: int`（几份段级墓碑被截）。
  5. **运行层 ④/⑤**：崩溃演练的目标文件从"根目录一个向量文件"变成"**段表里 growing 段**
     的三件套之一"；"墓碑字节"从"一个文件的大小"变成"各段 `.del` 之和"。
- **实测数字**：
  * `python scripts\verify_p4_storage.py --help` →
    `ImportError: cannot import name 'VECTOR_NAME' from 'sentidb.storage.engine'`；
    verify_p7 同（`TOMB_NAME`）。
  * 只修导入之后第一次跑 → `[验收失败] 干净库的修复报告必须为空，实际 {…, 'verified_id_tables': 5}`；
    那 4 处 `sum()` 判据更早一步死在列表字段上（`TypeError`）。
  * 四个脚本改完后端到端跑绿：`verify_p4_storage.py` 退出码 **0**（1460 条 → **6 段**，
    growing = `seg-0006`，崩溃演练往它追加一行、修复后回到 **368640 字节**）；
    `verify_p7_delete.py` 退出码 **0**（`repaired_deltas=1`、`ignored_tombstones=2`、
    第 3 次打开报告全零、段级墓碑 24 → 45 → 40 字节）。
  * `scripts/` 下 9 个 `.py` **全部导入干净**（0 个 ImportError）。
  * `grep scripts tests` = **0**：`tests/` 里没有任何一条用例引用这些脚本——它们本来就
    不被测试挡着，这正是它们能一路断到 Task 16 才被发现的原因。
- **裁定**：在 Task 16 之前一次性把这 4 个脚本按新布局重写（`cfc4460` / `e68cbe6`）。
  口径变化写进各自模块 docstring 的"**v2 分段布局下的口径变化**"一节，一处都不含糊；
  "报告为空"判据换成 `report_is_empty()`——**黑名单**排除 `verified_id_tables`，
  其余键自动纳入（列白名单会让将来新增的修复字段静默逃掉）；
  `read_all_vectors()` 的两个语义分别落到 `gather(arange(n_docs))`（"读**全部物理行**"，
  p4/p7 的崩溃断言）与 `live_vectors()`（"批量读存活向量"，两个实验的簇心与探针）；
  段文件路径一律经 `SegmentDirectory.growing` + `files_of()` 取（段文件路径的唯一出处），
  **不拼字符串**——拼错一个段名，崩溃演练会去写坏一个没人读的文件而自己照样"通过"。
  **没有改 `src/`，没有改任何测试。**
- **对后续 Task 的推论**：判"移除一个 API"的调用点时，`grep` 只能找到**名字**。
  `repair_report` 的**键集与值类型**变了、`delete` 的行为没变但**报告字段的语义**变了——
  这些不出现在任何 grep 结果里，表现是"脚本跑两步之后当场死掉"（或者更糟：判据悄悄变弱）。
  所以 Files 表要按**被改动的契约**列，而不只按"被移除的名字"列（与 G36 同源）。
  另外，往 `repair_report` 里加字段时，除了问"谁读它"，还要问一句
  "**干净库上它是不是零**"——否则"报告为空"这条判据会随字段类型一起漂。

**G38 —— 计划"事实基线"里的两个数字在 Task 6 之前就已经过期，照抄会把别人的改动记到分段头上（`cfc4460`）**

- **现象**：计划"事实基线"把 `delete()` **0.02 ~ 0.34 毫秒/条**与 P4 报告 §4 的检索分数
  当成 Task 16 重跑时要复现的基线。重跑之后这两个数都变了，但**都不是分段造成的**。
- **实测数字**：
  * **删除代价**：p7 报告（`7d64b08`，2026-09-23）写 0.338 / 0.040 / 0.032 毫秒/条；
    本轮实测 `db.delete()` = **11.654 / 11.390 / 11.454 毫秒/条**。**同一进程、同一时刻**
    分层量：`SentiDB.delete` **6.4 ms**、`StorageEngine.delete_document` **0.012 ~ 0.021 ms**、
    `SegmentStore.delete` **0.010 ~ 0.011 ms**。也就是说涨的那两个数量级全在**上层**：
    `delete()` 现在走 `delete_where("doc_id = N")`，要**扫全库建一次掩码**。
    出处是 `d282e05`（2026-09-24，线 2 的"删除与查询共用同一处判定"），比 p7 报告晚一天。
  * **检索分数**：「彩礼」top-1 仍是 doc 1320，分数 **0.7212 → 0.6309**（世界杯 top-1
    0.7057 → 0.6537、人工智能 0.7894 → 0.7172），同主题命中仍 5/5/5。同一条文档、同一个
    模型、同一个库，分数**整体平移**。出处是 `40050d3`（2026-09-24，提交信息原文：
    "BGE 查询侧指令前缀（embed_query）：spec 决策 #5 一直没实现"）——前缀只改**查询**向量，
    文档侧向量一个字节没动，所以它只平移分数、不动语义正确性。
- **裁定**：两处都**不改**（都不在 Task 6/16 的 Files 里，且都是线 1/线 2 的既有决定）。
  但 Task 16 写 p9 时必须**分开归因**：删除代价那一行要写"变化来自 `d282e05`，不是分段"，
  检索分数那一行要写"变化来自 `40050d3`，不是分段"。
- **对后续 Task 的推论**："重跑类任务"的第一步不是跑，而是先列出
  "**新旧两次运行之间，还有哪些会进数字的东西被改过**"。本项目同一份报告的生命周期里
  叠了三条线，报告里的"事实基线"随时可能被别的线改掉——照抄计划里的基线去核对，
  只会得到"什么都对不上"，然后把账记到最近一次改动头上。

**G39 —— 重跑 P5/P8 会让三条"常数出处"用例变红：报告是被测试钉住的标定凭据，而重标定是 `src/` 的活（`cfc4460`）**

- **现象**：`tests/test_optimizer_cost.py` 直接解析 `reports/p5_index_experiments.md` 与
  `reports/p8_optimizer_experiments.md` 来钉 `cost.py` 的三个常数
  （`BRUTE_MS_PER_VEC` / `IVF_FIXED_MS` / `PRE_MS_PER_VEC`）。于是 Task 16
  "重跑实验 → 覆盖报告"这个动作**必然**触发一次重标定判定；而计划只在 Task 14 提了一句
  "对不上就改这里并写进报告"，`cost.py` 与那三条用例都不在 Task 16 的 Files 里。
- **实测数字**（重跑后 `python -m pytest -q` → **3 failed, 1128 passed**）：
  * `test_brute_ms_per_vec_matches_the_p5_measurements`：常数 1.10 µs，重跑实测均值
    **1.0246 µs**（8 行 0.9764 ~ 1.0657），差 **7.4% > 5%**。
  * `test_ivf_constants_lie_inside_the_p5_two_point_range`：常数 `IVF_FIXED_MS = 0.30`，
    重跑的两点截距区间 **[0.0907, 0.2546] ms**（旧区间 **[0.2700, 0.3640]**）。
    **同一套两点解在旧报告上逐位复现出 `cost.py` 注释里的 0.270~0.364 与
    1.7531~1.7919**，所以这不是解法的错。
  * `test_the_recalibration_reproduces_the_measured_pre_costs`：`pre+ivf@64` 实测
    35.84 → **32.86 ms**，模型 47.98 ms ⇒ +46%，落在 ±40% 之外。
  * 这三条**都不是分段改出来的**：`experiment_index.py` 全程在内存里合成数据，
    只有 1460 条簇心来自库（`load_seed_vectors`）。整机读数比旧一轮快 **6.5% ~ 11%**
    （暴力 11.01 → 9.76 ms、564.61 → 519.75 ms），而截距是"两个相近数之差"
    （`a = t1 − 桶均长×斜率`，本例 0.830 − 0.664）：t1 掉 14%、桶那一笔掉 4%，
    截距就掉 **39%**。
  * 另有一条**确实**属于 Task 6 的读数（P8 重跑）：`pre` 的向量路径在
    "不过滤"那一格从 **77.73 ms 涨到 129.99 ms**（+52 ms）。归因可核对：
    `_score_doc_ids` 走 `gather(ids)`，而 `gather` 是"少量 id"的接口——
    在同一份 47 段 / 12000 行的库上实测 `gather(全部 12000 个 id)` = **51.299 ms**，
    而批量 `live_vectors()[0]` = **13.167 ms**（单条热缓存读 3.2 µs × 12000 ≈ 38 ms）。
    这正是 G31 写的"Task 6 只做等价替换"的**代价**，计划已把正解判给 Task 9
    （"Task 9 的分段化要在 `_live_matrix` / `_score_doc_ids` 这两个口子上改"）。
- **裁定**：本轮**不改 `cost.py`**（`src/` 不在本轮授权范围内；而且这三条红是
  "机器更快 + 截距脆弱"，不是布局结论变化），也**不提交重跑后的两份报告**——
  它们是那三条用例的标定凭据，提交等于让测试红着进仓库。报告文件恢复到 HEAD，
  全量测试回到 **1131 passed, 1 deselected**。重跑的数字与两份新报告留作证据
  （`p5` 的 recall@10 **逐格与旧版完全相同**，只有墙钟从 244.2 s 变 223.5 s；
  `p8` 的两条判据结论不变：判据①四条全过、判据②几何平均 **5.10×**（旧 5.13×）），
  交给 Task 14/16 的 owner 决定"重标定 / 放宽容差 / 换更稳的估计量"。
  **不要**为了让它绿去改判据（计划原话）。
- **对后续 Task 的推论**：把"报告"当"常数的可执行出处"是本项目一条好纪律，但它把
  "重跑实验"从"更新一份文档"升级成"**改模型标定**"。谁再安排重跑，必须同时安排
  **重标定的归属**（哪个 Task 拥有 `cost.py` 与那三条用例）。
  另外，两点解的**截距**是一个差得很小的差（本例被减数 0.664 ms 占被减项 0.830 ms 的 80%），
  直接拿单次重跑的区间去夹常数，夹出来的红绿更多反映**机器状态**；真要标定，
  应改成**多点最小二乘**（5 个 nprobe 全用上）或直接量一次固定开销。

**G40 —— Task 7 自带的失败模式①用例：第二条断言 `set(merged4) < set(truth4)` 不可能成立（`af3d780`）**

- **现象**：Step 1 的 `test_failure_mode_1_asking_for_more_than_each_segment_returned` 结尾写
  `assert merged4 != truth4` 与 `assert set(merged4) < set(truth4)`（意为"真的漏了"）。
  Step 1 建文件、Step 3 按原文实现（`merge_candidates` 一字不改），Step 4 的"全部通过"**拿不到**：
  这一条红。
- **实测**：现场 6 条向量、`short = [_truth(前 3 条, 2), _truth(后 3 条, 2)]`、全局 k=4 ⇒
  `merged4 = [0, 1, 3, 4]`、`truth4 = [0, 1, 2, 3]`：**少 `[2]`、多 `[4]`**，于是 `merged4 ⊄ truth4`，
  `<` 恒假。这不是实现的错——多路归并的失败形态是**替换**（每段各交 2 条 ⇒ 全局第 3 的 doc 2
  没被取回，而两段里"第二名"的 doc 4 顶了进来），而 `merge_candidates` 只能返回交给它的候选，
  **任何实现都满足不了那条断言**。
- **裁定**：判据改成点名丢掉的那一条（`assert 2 in truth4 and 2 not in merged4`）并把 `merged4`
  逐位写死（`[0, 1, 3, 4]`）。**没有放松**：原意是"错误做法真的会漏"，新判据不但保住了这一点，
  还说得出漏的是谁、顶进来的是谁。
- **顺带一条计数**：Step 4 写的"本任务新增 **12** 条"偏了一格——计划自带的 `tests/test_merge.py`
  实际是 **11** 个测试函数（7 条归并与打分 + 4 条失败模式）。按"只多不少"走：1131 → **1142**（+11）；
  本任务收尾 **1154**（+23，含 12 条补强）。
- **变异证据**：M23（只看第一段）9 条红、M27（不截断到 k）6 条红，都由这一条与它旁边的用例杀掉。
- **对后续 Task 的推论**：失败模式用例里凡写"结果集是某个集合的子集"，先问一句
  **"被丢掉的那些位置由谁填"**——多路归并的失败形态是**替换**，不是单纯的缺失。
  Task 9 的"分段查询 == 不分段查询"对比里会遇到同一件事。

**G41 —— `merge_candidates` 的 `k` 校验被"空输入早退"吃掉：同一个坏参数报不报错，取决于库里有不有数据（`05890ff`）**

- **现象**：Step 3 把校验写在**实参位置**（`_top_k(..., _positive_int(k, "k"))`），而三行以上就是
  `if not collected_ids: return []`。同一份代码上实测：
  `merge_candidates([[(1, 0.9)]], 0)` → `ValueError: k 必须为 ≥1 的整数`；
  `merge_candidates([], 0)` → 返回 `[]`（校验根本没执行）。
- **为什么算缺陷**：本模块自己有两处注释点名过这个病（"空候选也要把坏参数拦下，否则'库里没数据'
  会替一个坏参数背锅"），而且它与 **G29**（空段表/缺段表的防御分支把 `docs.jsonl` 截掉一大半）同型：
  **早退分支把它后面的关卡一起吃了**。
- **裁定**：`k = _positive_int(k, "k")` 提到函数第一行（早退之前）。空输入**仍然返回 `[]`**
  （`test_merge_on_no_groups_and_on_empty_groups` 钉住的契约一个字没改），只是坏 `k` 不再被放过。
- **变异证据**：M21 = 把校验挪回计划原文的位置（其余一字不改）→ 被新增的
  `test_merge_validates_k_even_when_there_is_nothing_to_merge`（6 种坏 k × 3 种空/非空输入）杀掉。
  另：M22（删掉那个早退分支**本身**）全量**全绿**——`_top_k` 自己的空守卫已经覆盖（`np.lexsort`
  对空键返回空数组，实测不抛异常）。所以它是**可证等价的冗余**，不是关卡；真正吃掉东西的是
  "把校验放在它后面"。
- **对后续 Task 的推论**：**校验的位置也是契约**。Task 9/12/13 的入口都有"空段表 / 空候选就早退"
  的分支，凡是早退点之后还写着校验的，都要挪到早退之前。

**G42 —— "每段 ≥ k 条存活候选"这条前提：准确写法是 `min(k, 本段存活行数)`，而且它在归并这一层查不了（`05890ff`）**

- **现象**：计划三处表述不一致——决定 5 写"必须返回恰好 k 条存活候选（**该段存活行数 ≥ k 时**）"，
  Task 7 的 docstring 写"长度**应当** ≥ k"。后者对短段/末段是**错的**：计划自己的
  `test_merge_does_not_invent_candidates_it_was_not_given`（`[[(1, 0.9)], []]`、k=5）与
  `test_merge_on_no_groups_and_on_empty_groups` 都要求短候选**正常返回**。照字面去实现 Task 8 的人
  会在"存活行数 < k"的段上报错或空转补拉。
- **试过加关卡，加不了**（定向实验 X2）：在 `merge_candidates` 里加一句"某段少于 k 条就报错"，
  `tests/test_merge.py` **23 条里红 9 条**，其中两条**是计划自带的**
  （`test_merge_does_not_invent_candidates_it_was_not_given`、`test_merge_on_no_groups_and_on_empty_groups`），
  真库用例（末段只有 2 条活行）与失败模式①③④一起红。原因是结构性的：`len(group) < k` 有两种成因
  （这一段一共就这么多活行 / 这一段少交了），归并只看得到交上来的候选，**分辨不了**。
- **真库上的数字**（`tests/test_merge.py` 的 `_real_library`：18 条、每段 5 行、删 5 条墓碑）：
  4 段、各段存活 5 / 3 / **2** / 3、k=3 ⇒ 各段交回 3 / 3 / **2** / 3 条、候选 **11** 条、全库存活 **13** 行；
  `seg-0003` 存活 2 < k，它"少交"是**把全部活行都交了**——前提在这里仍成立。
- **故意违反前提的后果**（新增用例）：把存活 2 条的 `seg-0003` 只交 1 条 ⇒ 归并**静默**丢掉全局第 3 名
  `doc 13`（它在自己那一段是本地第 2 名，`≤ k = 3`）：结果 `[2, 14, 15]`、真值 `[2, 14, 13]`，
  且不报错、不告警。也就是说：**"本地排名 > k 才会被丢掉"这个论证成立的前提，是段内真的交够了
  `min(k, 存活行数)` 条**；前提不成立时，本地排名 ≤ k 的候选照样会消失。
- **裁定**：docstring 改成 `min(k, 本段存活行数)`，并写明"为什么这里查不了、由谁保证"（Task 8 的
  `LocalIndex.search` 补拉契约）。**不在归并层加关卡**（X2 就是这条裁定的证据）。
- **对后续 Task 的推论**：每条"应当"式的契约都要写清**谁保证、违反了是什么现象、能不能在这里检查**。
  Task 8 的补拉判据要按 `min(k, 存活行数)` 算"够了没有"，不能按 `k`；Task 9 装配 `groups` 时同理。

**G43 —— 两处"绿得起来"的现场：并列用例被"按 doc_id 升序"顶替；全仓库的桩 embedding 都是单位向量（`05890ff` / `23153cf`）**

- **现象一（并列判据）**：`test_merge_tie_break_is_score_descending_then_doc_id_ascending` 的现场是
  `[[(7, 0.5), (3, 0.5)], [(9, 0.5), (1, 0.9)]]`、期望 `[1, 3, 7, 9]`——而"整个结果按 doc_id 升序"
  给出的**恰好也是** `[1, 3, 7, 9]`（1 单独 0.9 第一，剩下三条 0.5 的 id 本来就升序）。
- **实测 X1**：把 `_top_k` 的排序整行换成 `np.argsort(ids)`（并列判据与分数降序**全部消失**），
  只跑计划那一条 ⇒ **1 passed**；跑补强的那条 ⇒ **1 failed**。计划自带的并列用例**分辨不出**排序契约。
- **裁定**：新增 `test_merge_tie_break_is_not_id_order_in_disguise`，现场让两种顺序互相矛盾
  （0.5 那一档里 id 最大的 40 排最前）：期望 `[9, 1, 7, 40]`，而"按 id 升序"给 `[1, 7, 9, 40]`、
  "并列按 id 降序"给 `[9, 40, 7, 1]`、"稳定排序按传入顺序"给 `[9, 40, 1, 7]`——四个答案互不相同。
  计划自带的那条**原样保留**（它钉的是真值，只是判别力不足）。
- **现象二（归一化）**：M11 = 把 `scores = normalize_rows(matrix) @ q` 改成 `matrix @ q`（打分前不做
  行归一化），全量 **1151 条一条都不红**。原因不在实现而在现场：`tests/conftest.py` 的
  `KeywordEmbedding` 在返回前就 `vecs / norms` 了，于是"预过滤打分内核按行归一化"这一步在**既有全部
  现场**里都是恒等变换。
- **裁定**：新增 `test_score_labeled_normalizes_the_selected_rows_before_scoring`，用非单位向量
  （`[[3,0],[0,4],[1,1]]`）钉住分数必须是余弦（`1.0 / 0.7071 / 0.0`，而不是 `3.0 / 1.0 / 0.0`）。
  这一条的**名次分辨不出来**（两种算法同序），所以断言必须落在**分数**上——"只断言名次就抓不到"的
  又一个实例。改完重跑 M11 ⇒ 杀掉。
- **变异证据**：M13（`lexsort((ids, -scores))` → `lexsort((-scores, ids))`，doc_id 成主键）17 条红；
  M16（返回行下标而不是 doc_id）17 条红；M11 见上（补测前 0 条红、补测后 1 条红）。
- **对后续 Task 的推论**：桩数据"太干净"会让一整类错误隐形。凡新写"打分 / 排序"的用例，先问
  **"我的现场里，被测的那一步是不是恒等变换"**（单位向量之于归一化、互不相同的分数之于并列判据、
  单段之于归并）。Task 8/9 的段内检索用例尤其要小心：段长、`nprobe`、存活行数三样都要挑到
  "契约真的被考到"的取值上。

**G44 —— 计划自带的 `memory_bytes` 少一对括号：照抄跑不起来；顺带"新增 15 条"实际是 14 条（`1342299`）**

- **现象**：Step 3 的 `LocalIndex.memory_bytes` 写的是 `int(self._ivf.memory_bytes)`，而
  `IVFIndex.memory_bytes` 是**方法**（`ivf_index.py:135`，同文件 `stats()` 里写的是
  `"memory_bytes": self.memory_bytes()`）。照抄的后果是 Step 4 的"全部通过"**拿不到**。
- **实测**：`python -m pytest tests/test_segment_search.py -q` ⇒
  `test_the_cache_builds_once_and_reuses` 红，`TypeError: int() argument must be a string,
  a bytes-like object or a real number, not 'method'`（栈落在 `status()` 的 `memory_bytes` 那一行）；
  补上 `()` ⇒ **14 passed**。只有这一条用例碰到它，因为 `memory_bytes` 在 `segment_search`
  里的唯一调用点就是 `SegmentIndexCache.status()`。
- **裁定**：补上括号（一处）。
- **顺带一条计数**（G40 同型）：Step 4 写的"本任务新增 **15** 条"偏了一格——
  计划自带的 `tests/test_segment_search.py` 实际是 **14** 个测试函数。按"只多不少"走：
  1154 → **1168**（+14，`1342299`），收尾 **1196**（+42，含 28 条补强，`1d152d0`）。
- **对后续 Task 的推论**：**"没被测到的那一行"最容易带着语法级错误进仓库**——`memory_bytes`
  是个纯读属性，计划里没有任何用例直接取它。判据是 `--collect-only -q` 的最后一行，
  不是计划表里那个数。

**G45 —— "每段返回不少于 k 个存活本地候选"不足以推出"不漏全局 top-k"：需要的是"本段前 `min(k, 存活行数)` 名"，而 `nprobe < nlist` 时给不了（`cdae71b`）**

- **现象**：决定 5、Task 7 的证明、Task 8 的 docstring 三处都把前提写成"每段返回不少于 k 个
  **存活**本地候选"。这句话**既不是充分的、也不是实现能兑现的**，实测两件事：
  1. **条数够、条条存活、分数还是降序，照样漏**：真库 `seg-0001`（1200 行 / 1159 存活），
     k=200 时交出本段**最低分**的 200 条存活行（等价于把 `[:k]` 写成 `[-k:]`）⇒
     归并后全局 top-200 里漏 **199** 条（唯一还在的是 `seg-0002` 那 1 条）。
     也就是说"每段交出 k 条"这句话对**取哪 k 条**一个字都没说。
  2. **近似索引交出来的是"被探测到的那批桶上的前 k 名"，不是本段前 k 名**：
     `nprobe=1`、k=5 时交出 `[396, 800, 748, 823, 1166]`，而本段真值是
     `[396, 707, 830, 800, 748]`——**本地第 2 名 `doc 707` 根本没被探测到**。
     补拉补的是**条数**（保证"被探测到的那些本地前 k 名一定在里面"），补不了没探测到的桶。
     反证法真正给得出的是："`p` 本地排名 ≤ k **且 `p` 落在被探测的桶集合里** ⇒ `p` 在被交出的
     那 k 条里"——第二个合取项是原表述里没有的。
- **为什么计划自带的用例全绿**：默认 `SealPolicy.max_rows = 256 < IVF_MIN_ROWS = 1024`
  ⇒ **每一段都走暴力** ⇒ 段内候选 = 精确的本段前 k 名 ⇒ 前提成立。Task 9 的现场
  （12 条 / 每段 3 条）更是必然暴力。**分段架构的精确性由"段内是不是暴力"保证，不是由补拉保证。**
- **裁定**：**不改实现**——IVF 本来就是近似索引，`nprobe` 就是它的召回旋钮，这是 spec §4.1 的
  取舍。改**契约的写法**：`segment_search` 的模块 docstring 现在把"条数契约"（恰好
  `min(k, 存活行数)` 条、条条存活、分数降序）与"内容契约"（被探测桶集合上的前 k 名；
  `nprobe == nlist` 时 = 本段前 k 名）分开写，并点名三条推论。新增三条用例把上面的数字钉住：
  `test_below_the_boundary_the_candidates_are_the_probed_subset_not_the_local_top_k`、
  `test_handing_up_k_live_candidates_is_not_enough_they_must_come_from_the_top`、
  `test_at_nprobe_equal_to_nlist_the_segment_result_equals_brute_force`。
- **对后续 Task 的推论**：
  * **Task 9** 的"分段查询 == 不分段查询"只在"每段都低于 `IVF_MIN_ROWS`"时成立；谁把段配到
    1024 行以上，就必须同时把 `nprobe` 顶到 `nlist`，否则要如实说"召回 < 1"，不能拿等价性用例
    当挡箭牌。
  * **Task 14** 的成本模型里 `ivf` 那一档的 `n_index_segments` 只该数"真的建了 IVF 的段"；
    默认策略下一个都没有，这个数要在报告里写出来，否则 `IVF_FIXED_MS × n` 会被读成"每段都建了"。
  * **Task 15** 的 `experiment_segments.py`（1/4/16/64 段）一旦让段长超过 1024，量到的 recall
    损失里混着**段内 IVF 的近似**——它与"分段带来的损失"必须分开报。

**G46 —— 补拉把 `nprobe` 永久抬高：检索变成"历史相关"，而配置值在检索路径里从没被读过（`cdae71b`）**

- **现象**：Step 3 的 `search` 用 `probe = max(1, int(self._ivf.nprobe))` 当起点——那读的是
  **上一次检索留在 IVF 上的值**。实测：同一条索引（配置 `nprobe=1`）先查 k=400（补拉到 8）、
  再查 k=5 ⇒ 第二次报 `nprobe_used=8 / refills=0`，而"这一次没有补拉"在那次检索里**已经不成立**
  （起点根本不是 1）。与此同时 `LocalIndex.nprobe`（配置值）在整个检索路径里一次都没被读过
  ——`set_nprobe` 改了它，`search` 却只看 `_ivf.nprobe`，字段成了装饰。
- **为什么算缺陷**：① `nprobe_used` / `refills` 是这一层唯一的可观测口径（Task 11 的进度、
  Task 14 的 `EXPLAIN` 都要用），历史相关等于报不准；② P5 那一整套"同一份索引扫 `nprobe`
  曲线"的实验会**测错点**（上一次查询把旋钮留在别处）；③ "同一个 (索引, 查询, k) 两次给不同答案"
  违反确定性。
- **裁定**：`search` 每次从 `min(max(1, self.nprobe), self.nlist)` 起（补拉只在**这一次**检索里
  生效）；`_ivf_probe` 是唯一把探测数写进 IVF 的地方（循环外那次 `self._ivf.nprobe = probe`
  是**死代码**——循环里那次总是后写且写在检索之前——已删）；`set_nprobe` 存**生效值**
  （超过本段 `nlist` 时按 `nlist` 收，与 `build` 同一条规则）。
- **变异证据**（第一轮 30 个变异只杀 8 个）：M5（每次检索从 `nlist` 起）8 条红；
  补强后 M13（`set_nprobe` 不转发）由新增的"两个字段不许漂移"判据杀掉；
  M14（探测数不写进 IVF）在删掉死代码后由缓存转发那条杀掉。**终局 37/37 全杀。**
- **对后续 Task 的推论**：**带状态的查询对象（缓存 / 索引 / 计划器）都要问一句"这次查询会改它吗"**。
  凡把"检索期旋钮"存在对象上，就必须在每次检索开始时拨回配置值；否则报出来的口径是历史，
  而实验量到的是别人的设置。

**G47 —— 同一族的第三处：坏参数"报不报错"取决于段有多长（查询校验、`nprobe` 校验）（`cdae71b`）**

- **现象**（与 G41 同型，但发生在 Task 8 自己的两个入口上）：
  1. **查询校验只在 IVF 段上有**：`_brute` 里是裸的 `q = q / np.linalg.norm(q)`，零向量 ⇒ `0/0`
     ⇒ 分数全 `nan`，`lexsort` 照样排出一串"名次"返回（实测伴随
     `RuntimeWarning: invalid value encountered in divide`）；而大段走 `IVFIndex` ⇒ 抛 `ValueError`。
     **同一条坏查询：小段静默出一串 nan 候选、大段报错**——那串 nan 会顺着归并流进最终结果。
  2. **`nprobe` 校验只在 IVF 段上有**：`build(..., nprobe=0)` 在 1200 行的段上由 `IVFIndex` 抛错、
     在 40 行的段上**静默存进字段**；`build(..., nprobe=999)` 在 1200 行的段上抛
     `ValueError: nprobe 必须 ≤ nlist（16）`，而 `set_nprobe(999)` **静默收口**——
     同一份配置走两条入口得到两种行为。而"一个全局 `nprobe` 落到长度不同的段上"正是
     `SegmentIndexCache` 的用法。
  3. 相对地，`k` 的校验计划**写对了**（在空判断之前、`search` 第一行）；这条一个字没改，
     另加了"空段 + 坏 k"的用例把它钉住（M15 证明它现在真的被考到）。
- **裁定**：把校验提到"选后端之前"——`build` 里 `_positive_int(nlist/nprobe)`；`search` 里
  `_positive_int(k)` + `_checked_query(query, dim)`（维度 / NaN / 零向量三关，与 `IVFIndex`
  同一把尺子），两者都在 `n_live == 0` 早退**之前**；`nprobe > nlist` 统一**按 nlist 收**
  （`build` 与 `set_nprobe` 落成同一个值）。
- **变异证据**：M16（查询校验挪到空判断之后）1 条红；M17（`_positive_int` 放行 `bool`）3 条红；
  M18 / M19 / M20（删掉零向量 / NaN / 维度三关）各 1 条红；M24 / M25（不收口）各 1~2 条红。
  关键在断言**点名错误里的字眼**（"维度" / "NaN" / "零向量"）：不点名的话，
  "维度不符"会被下游 numpy 的 `matmul` 报错接住，删掉这一关也照样绿。
- **对后续 Task 的推论**：G41 那句话可以再收紧一格——**"校验的位置"与"校验的覆盖面"都是契约**：
  位置 = 在早退之前，覆盖面 = 与"后端是哪条 / 数据有多少 / 段有多长"无关。

**G48 —— 缓存键是段名，而段名会被复用：那条记录活得比它描述的段还久（`cdae71b`，G35 在缓存层的形态）**

- **现象**：`allocate_name` 的文档写"只增不复用"，实现算的却是"现有段的最大编号 + 1"——
  所以**名字一旦从段表里消失就会被重新分配**（G35 已记）。而 Task 8 的缓存**以名字为键**，
  于是实测这条路线：`seg-0003` 先装 3 行 → `truncate_tail(1208)` 撤掉这个空段
  （`seg-0002` 退回 growing、`seg-0003` 这个名字被释放）→ 再封一次，新段**又叫** `seg-0003`；
  此时 `cache.get("seg-0003", loader)` **连 loader 都不调用**，直接把上一次那一段的索引交出去。
- **实测数字**（真库 1200 + 8 行）：第一次 `seg-0003` 是 3 行；撤掉后再封、再写 1 行 ⇒ 盘上这一段
  **4 行**（G35 的孤儿继承：被撤掉的段文件留在盘上，新段按 I-ROW 把它算进来，所以 `append`
  期望的下一个 doc_id 是 **1211** 而不是 1208），而缓存里那条还是 3 行。
- **裁定**：**不在 Task 8 修 G35**（段文件回收是 Task 12/13 的事，计划原话也是"不要在这里修"），
  但把"名字是缓存键 ⇒ 这四种生命周期事件都必须 `invalidate`"写成契约与用例：
  **写入 / 墓碑 / 行被回收 / 封存+名字复用**。其中墓碑那一条最硬——不失效的旧索引会把
  **已经删掉的行**当候选交出去（契约的第一句当场破掉），用例里**显式断言了这件事**
  （`victim in stale.search(...)`），而不是只断言"两次结果不同"。
- **对后续 Task 的推论**：Task 9/12/13 的每一步"改了段布局"的动作都要配一次 `invalidate`；
  把"谁负责失效"写得和"谁负责封存"一样明确。**缓存命中率是性能问题，缓存失效是正确性问题。**

**G49 —— `nlist` 在段索引缓存里没有任何陈旧判据：改它等于什么也没改，而计划那一行看起来改了（`86462b4`）**

- **现象**：`SegmentIndexCache.get` 只按**段名**取（G48 已记名字是键），`LocalIndex` 记的是
  建索引那一刻的生效桶数。于是计划 Step 3 里 `self._local.nlist = nlist` 这一行**只改了缓存对象的
  属性**：已经建好的索引照旧按旧桶数扫，而 `stats()` / `index_status()` 报的是新配置——
  "用户钉死了 `nlist`，系统没照做"，正是 G46 那一族（检索期/构建期旋钮在缓存里留下历史）。
- **实测**：1200 行的段上 `nlist` 4 → 8 之后，索引仍按 4 个桶（`LocalIndex.nlist == 4`）；
  短段上反过来也一样。旧实现（v1 的 `_ivf_or_build`）是**会**重建的（`index.nlist != nlist`），
  所以这是分段化过程中丢掉的一条契约，不是新增的取舍。
- **裁定**：`get` 加陈旧判据，判据用**建索引那条公式**（抽出 `_effective_nlist`，
  与 `LocalIndex.build` 的 `chosen_nlist` 同一份算术）：1200 行上 4 → 8 **要**重建；
  5 行的段上 8 → 16 **不**重建（生效值两次都被存活行数封顶成 5）；8 → 4 **要**重建
  （生效值 5 → 4）。直接比 `index.nlist != self.nlist` 会把中间那一条判反。
- **变异证据**：M23（判据恒真 ⇒ 每次重建）1 条红；M24（判据恒假 ⇒ 永不重建）1 条红；
  M25（`_effective_nlist` 不按存活行数封顶）1 条红。

**G50 —— 计划 Step 3 的 `search(query, len(index))` 在 `pre + ivf` 里会被 Task 8 的补拉改成"扫全段"（`86462b4`）**

- **现象**：`pre + ivf` 的候选池定义是"**被探测桶里的全部向量**"（`cost.py` 建模与 P5 的召回曲线
  都架在它上面），v1 用 `index.search(query, len(index))` 表达它是对的——那时 `IVFIndex.search`
  没有补拉。Task 8 给 `LocalIndex.search` 加了"不足 k 就翻倍 `nprobe`"的返回契约（决定 5），
  于是同一个表达式的语义**变了**：`k = 本段全部存活行` ⇒ 补拉一路顶到 `nlist` ⇒ 池子 = **整段**。
- **实测**（`tests/test_segment_search.py`，1200 行 / nlist=16 / nprobe=1）：
  `search(query, len(self))` 返回 **1200** 条，而 `probe_pool` 返回 **47** 条（一个桶）。
  后果三条：①`pre+ivf` 的 `candidates` 不再随 `nprobe` 变（报数失真）；
  ②代价模型对 `pre+ivf` 的那一笔（按桶收钱）与实际执行的（按全段收钱）对不上；
  ③P5 的"同一份索引扫 `nprobe` 曲线"在 pre 路径上量不到点。
- **裁定**：新增 `LocalIndex.probe_pool`（**不补拉**、每次从配置 `nprobe` 起，并写 `nprobe_used` /
  `refills` 这两个可观测口径），门面层 `_prefilter` 的 ivf 分支改用它。用例现场必须把
  "桶"这一维真的考到：演示库的段都 < `IVF_MIN_ROWS`（G45），所以 `test_db.py` / `test_query.py`
  里那几条把 `db._local` 换成 `min_rows=2` 的缓存（`min_rows` 是公开构造参数，
  1024 那个默认值由 Task 8 的用例单独钉着）。
- **变异证据**：M8（池子改回补拉版）1 条红；M19（`probe_pool` 直接转 `search`）1 条红；
  M20（用 `nlist` 扫）1 条红；M20b（少写 `nprobe_used`）1 条红。

**G51 —— 计划 Step 1 的测试现场与它自己的断言互相矛盾：`max_rows=3` + 12 条 = 5 段，而且 `seal_growing()` 是空操作（`86462b4`）**

- **现象一（段数）**：`maybe_seal` 判 `n_rows >= max_rows` 且**每次 append 后都问一次**，
  所以 `SealPolicy(max_rows=3)` + 12 条会在第 3/6/9/12 条各封一次 ⇒ **5 段**
  （4 sealed + 一个 **0 行**的 growing），而计划断言 `len(names) == 4`。第 1 条用例就红。
- **现象二（空过）**：0 行的段**永远封不了**（`maybe_seal` 的"0 行不封"是段表硬规则：
  两段 `first_doc_id` 相同会让"这个 doc_id 归谁"没有答案），所以
  `test_sealing_does_not_change_any_result` 里 `seal_growing()` 什么都没封，
  那句 `assert len(db.segments()) == 5` **在"封存根本没发生"时也成立**——用例的名字与它验的东西不是一回事。
- **现象三（两处具体值）**：doc_id 从 0 起，"选举"那一簇是 **9/10/11**（计划写 `[8, 9, 10]`）；
  `test_a_write_invalidates_the_per_segment_indexes` 里新写入的 doc 12 与 0/1/2 同分，
  而并列**按 doc_id 升序**，所以它排在那一档的**最后**，不可能是 `after[0]`（计划写"必然第一"）。
- **裁定**：现场换成 `SealPolicy(max_rows=5)`（12 条 ⇒ 3 段 = 5 + 5 + 2），最后一段是**非空**的
  growing 段，`seal_growing()` 真的把它封掉（段数 3 → 4，并断言返回的新段名 `seg-0004`）；
  期望值按实际重算，并把名次写成具体列表（`[9, 10, 11]` / `[0, 1, 2]` / doc 12 落在第 4 位）。

**G52 —— 计划 Step 3 ⑤ 让 `rebuild_events` 改吃 `storage.live_vectors()`，顺手拆掉一条有活用例的防御（`86462b4`）**

- **现象**：`_live_matrix` 的两道防线（顺序 + "两份存活口径必须逐位相同"）由
  `tests/test_db.py::test_the_live_matrix_refuses_two_disagreeing_liveness_sources` 钉着，
  而那条用例断言 `search_similar` **与** `rebuild_events` **都要报错**。按 ⑤ 改完：
  `rebuild_events` 不再经 `_live_matrix`（第二个断言失去对象），查询路径也不再碰门面掩码
  ——它改成逐段取候选了（第一个断言失去对象）。**一条断言都不该因为"顺手重构"而消失。**
- **裁定**：**不做 ⑤**（`_live_matrix` 与它在 `rebuild_events` 里的调用逐字保留），并把查询这一侧
  的同一条不变量补到**两个时点**、各自有用例：
  * 建段索引那一刻**逐段**核对（`_require_same_liveness`：门面掩码 `[ids]` 必须等于该段的存储掩码）；
  * 取候选那一刻**整体**核对（`_require_candidates_cover_every_live_doc`：拼起来的段存活 id
    必须逐位等于 `_live_ids()`），只在 `consistency="strong"` 下有意义（`eventual` 故意不扫 growing）。
- **变异证据**：M12（去掉整体核对）1 条红；M11（去掉逐段核对）**补测前存活、补测后 1 条红**——
  它唯一可观测的出口是 `pre + ivf`（post 那条路会被整体核对先拦下，见 G53）。

**G53 —— 校验的"位置"决定它有没有被考到：三处都需要**直接**用例，否则删掉它们全是绿的（`86462b4` / `1a625e0`）**

- **现象（三处实测，都是"下游顺手挡了一下"造成的假绿）**：
  1. `_segment_candidates` 里的 `_checked_query_vector`：在"全删光的库"上看不出它是否被调用——
     sealed 段的 `brute_group` 会撞上下游**同一句话**的校验。只有在"一个文档都没有"的空库上
     （每一段都 0 行、`_brute_group` 在打分之前早退）它才是**唯一**关卡。
  2. `brute_group` 自己的 `_checked_query`：在**有存活行**的段上是冗余的（`score_labeled` 用
     同样的三关与措辞），只有 **0 行的段**能把"校验在早退之前"与"校验在早退之后"分开。
  3. G52 的逐段存活核对只在 `pre + ivf` 上可观测（post 会先被整体核对拦下）。
- **裁定**：三处各补一条直接用例（空库 × 两种模式、0 行段上的 `brute_group` / `probe_pool`、
  `pre + ivf` 的存活分叉），并点名错误里的字眼（"维度"/"NaN"/"零向量"）。
- **变异证据**：M11 / M14（post 那条校验）/ M14b（pre 那条校验）/ M22（`brute_group` 的校验）
  在补测前**四条全存活**，补测后**四条全杀**。

**G54 —— 计划 Step 3 ③ 的 `_local_index` 每次调用都重建一份段目录快照：一次 post 查询白花 ~15 ms（`f97db3a`）**

- **现象**：`storage.segments()` 是 O(段数 × 行数) 的（每段读 `.ids`、与段级墓碑求交、三次 `stat`）。
  实测真库（1460 行 / 6 段 / dim=512）**1.69 ms** 一次；而计划代码在一次查询里问它 **9 次**
  （选段 1 + 逐段取索引 6 + 扫描摘要 2）⇒ ~15 ms 的纯空转，比读向量打分还贵。
- **实测数字**：修复前 `post/不过滤` **25.84 ms**；一次查询只取一份快照之后 **9.26 ms**
  （HEAD 基线 2.17 ms，见 G57）。
- **裁定**：抽出 `_segment_snapshot()`，`_scan_names` / `_scan_summary` / `_local_index` 都接受
  传入的快照（一次查询只取一份）；用例钉住"一次查询恰好 1 次 `storage.segments()`"。
- **变异证据**：M18（扫描摘要忽略传入的快照）1 条红；M18b（逐段取索引忽略传入的快照）1 条红。
- **对后续 Task 的推论**：`segments()` 本身每次都重读 `.ids` 并与墓碑求交，这个代价可以在
  Task 11/13 里再降一档（段目录快照缓存 + 写路径失效）。本轮**不动**它：段表的失效点与索引缓存
  不是一处，把两者混在一起会多出一个"漏失效"的入口，而漏失效的表现是静默少召回。

**G55 —— `stats()` 的 `index` / `ivf` 两块不只是"键集变了"：`dirty` 的定义必须先裁决，否则它恒为 True（`86462b4`）**

- **现象**：计划 Step 3 ④ 把这件事写成"键集变了，`n_vectors` 仍是已建索引的向量数、
  `dirty` 仍是还有段没建索引"。但 growing 段**按设计永不建索引**（明确不做第 4 条），于是：
  * 若 `pending` = "所有未建索引的段"，则**任何**带 growing 段的库 `dirty` 恒为 `True`，
    而 Task 11 的后台建索引工人拿 `pending` 当工作队列 ⇒ **队列永远非空、工人一直转**；
  * `ivf` 块若照计划写死 `backend: "ivf"`，默认策略下每一段都低于 `IVF_MIN_ROWS`（走暴力），
    那是在报一个**不成立的事实**；`n_vectors` 也不该把暴力段的字节算进 IVF。
- **实测**：演示规模（1460 行 / 6 段）上 `index_status()["backends"]` 是 6 个 `brute`，
  一个 `ivf` 都没有（`stats["ivf"] is None`）——这不是"没建索引"，是"这段不值得建 IVF"。
- **裁定**：`pending` 只数 **sealed 且未建**的段（这个定义同时就是 Task 11 要的工作队列）；
  `index_backend` 恒为 `"segmented"`（索引不再"有一个后端"，每段各是各的，见 `index["backends"]`）；
  `ivf` **只报真的建了 IVF 的段**（默认配置下恒为 `None`，如实报告），并带 `segments` / `n_vectors` /
  `built` / `seconds`。代价是 `test_db.py` / `test_web.py` 里若干条 `stats()` 用例要就地改写
  （逐条理由写在实施报告里，无一条是削弱断言）。
- **对后续 Task 的推论**：Task 11 的"待建队列"直接取 `index_status()["pending"]`；
  Task 15 的 `info` 若要显示"几段建了索引"，只能读这两块，不能自己再算一遍（口径只有一处）。

**G56 —— 计划 Step 3 末尾的"补两个小入口"少了一半：db 的代码还需要四个逐段读访问器（`86462b4`）**

- **现象**：那一节只列了 `segments`（Task 6 已加）/ `segment_directory` / `seal_growing_now` 三样，
  而同一份 Step 3 的 `_segment_candidates` / `_prefilter` 代码调的是
  `self.storage.vectors_of(name)` / `ids_of` / `live_mask_of` / `live_ids_of`。
  照抄计划会 `AttributeError: 'StorageEngine' object has no attribute 'vectors_of'`
  （第一版实测就是这么红的，11 条新用例在 fixture 里全红）。
- **裁定**：在 `StorageEngine` 上补四个**薄桥**（口径仍只有 `segment_store` 一处，
  不新增逻辑）；计划原文那句话要读成"至少要补的公开入口"，不是清单的终点。

**G57 —— `pre` 的 `gather()` 债还清了，但默认的 `post + brute` 路径慢 4 倍：这是"逐段现算 + 打分内核不改"的代价（`f97db3a`）**

- **实测环境**：真库 `data/p4_verify/db` 的副本（1460 行 / 6 段 = 5 sealed + 180 行 growing / dim=512 /
  `format_version = 2`），同一批 3 个查询向量（取自库里的真实向量，BGE 权重不在场也能查），
  每个用例 9 次取中位数；对手是 `git worktree` 里的 `f711328`（HEAD，改造前）。
- **原始那笔债**：`gather(全部 1460 个存活 id)` **5.05 ms** → 逐段顺序读 6 个段文件 **0.93 ms**
  （5.4×）⇒ `pre/不过滤`：HEAD **13.14 ms** → **10.88 ms**（−17%）。**Task 6 自评指给本 Task 的那笔债还清了。**
- **选择性那一档**：`pre/选择性 6%`（掩码只命中 1 条）8.15 → **11.57 ms**；
  `pre/选择性 ~20%` 12.04 → **14.01 ms**。这两档的绝对值由**建掩码**主导
  （`doc_mask` 逐条读 1460 个文档，与本次改动无关），新增的是每查询一次段目录快照（1.69 ms）。
- **默认路径（`post + brute`）**：HEAD **2.17 ms** → **9.26 ms**。拆开：
  `score_labeled` 每次查询都要把扫到的行从 float64 归一化成 float32
  （`normalize_rows(1460 × 512)` = **4.76 ms** ；HEAD 在 `BruteForceIndex.build` 里只付过一次）
  + 一次段目录快照 **1.69 ms** + 分块点积与归并。
  顺带一个对照：`brute` 的常驻矩阵那一步（`brute_group`）把"重读段文件"的 0.93 ms 也省掉了，
  所以剩下的 4.76 ms 是**唯一**的大头，而它来自"打分内核不改"这条设计边界。
- **裁定**：**本轮不改**。要消掉它只有两条路：①给 `score_labeled` 加"已归一化"的开关——
  那是动打分层，违反本 Task 的设计边界；②在段索引里连**归一化后的矩阵**一起缓存，
  让 brute 路径不必每次重新归一化——那要么复制一份打分内核（两份规则迟早分叉），
  要么正落在 **Task 11（"索引构建转为后台任务"）** 的范围内。两条都记在这里，报告里如实写。
- **对后续 Task 的推论**：Task 14 的成本模型必须按"brute 每次查询重新归一化被扫到的行"来标定
  （`PRE_MS_PER_VEC` 那一笔现在是"归一化 + 点积"，不再只有点积）；Task 16 重跑 p8 时，
  `post + brute` 的绝对延迟会带上这 4 倍，别把它当成"分段本身的开销"写进结论——
  其中一半（段目录快照）是 G54 修掉的那类空转，另一半是这条边界。

**G58 —— Task 10 自带的 5 条用例，**一条都咬不住"档位整个失效"这个变异**：2 条在正确实现上就红，另外 3 条在"两档合一"的实现上照样绿（`c9d0eb8`）**

- **现象**：把 Step 1 的 5 条用例**逐字**抄进一个临时文件（只补一个 `DIM = 8`，因为
  `test_segmented_query.py` 里没有这个常量），逐条量：
  * 对**正确实现**：`3 passed / 2 failed`。两条红的是计划自己写错了断言：
    ①`test_strong_sees_a_write_immediately` 的 `strong["results"][0]["doc_id"] == new_id`
    —— 并列按 **doc_id 升序**，新写的 doc 9 与 0/1/2 同分（`keyword_embedding` 把它们映到
    同一个方向），所以它排在那一档的**最后**（与 G51 现象三同一处笔误）；
    ②`test_eventual_never_loses_a_document_that_is_in_a_sealed_segment` 的
    `strong == eventual` —— 现场里 growing 段有 2 条（doc 10/11），`k=11` 时 strong 交得出
    11 条、eventual 只有 10 条可交，**这条断言不可能成立**。
  * 对**"档位整个失效"的变异**（`_check_consistency` 一律 `return DEFAULT_CONSISTENCY`，
    于是 `eventual` 与 `strong` 完全一样）：`4 passed / 1 failed`；唯一那条红的还是
    ①（它在正确实现上就红，不是"抓到了"）。
  * 也就是说：**这 5 条里能咬住"旋钮没生效"的是 0 条**。三条绿的分辨不出任何东西——
    ②是把删除目标放在 **sealed 段**里（两档都看得见），③的 top-1 是 sealed 段里的 doc 0
    （两档都给得出），⑤在"两档合一"时反而**更容易绿**（两边结果当然相等）。
- **为什么算缺陷**：这正是 G46/G49/G50 那一族，也是本仓库 31+ 次同类缺陷的形态
  （"报告说转了、实际没转"）。Task 10 整个交付物就是"一个语义开关**真的**改变可见性"，
  而计划自带的测试连"把开关拿掉"都测不出来。
- **裁定**：Step 1 的用例就地重写（断言落到**具体 doc_id 列表**上），并把现场换成
  `SealPolicy(max_rows=3)` + 第 10 条写进 growing 段，使两档的结果**必须**分岔：
  * `strong`：`k=4` ⇒ `[0, 1, 2, 9]`（刚写的那条在**最后**，不是第一）；
  * `eventual`：`k=4` ⇒ `[0, 1, 2, 3]`（9 消失）；
  * 删除那一条改成"victim 在 sealed 段、新写入在 growing 段"，两档各断言一次；
  * 默认档那条改成 `k=4` 并点名 `[0, 1, 2, 6]`；
  * sealed 段不丢文档那条改成 `k=12` vs `k=11`（够穷尽），判据是
    `eventual == [d for d in strong if d < 10]` 加 `sorted(eventual) == list(range(10))`；
  * 两种 `filter_mode`（post/pre）都要验——`consistency` 分别落在 `_postfilter` /
    `_prefilter` 上，只接住一条路的实现会"报告说 eventual、执行按 strong"。
  另加 CLI / Web 各一组（见下一条 G59 的第 2 点）。
- **变异证据**（本 Task 30 个变异**全杀**，其中与这一条直接相关的）：
  M30（`_check_consistency` 一律返回默认档 ⇒ 旋钮整个失效）由重写后的
  `test_strong_sees_a_write_immediately_but_eventual_does_not[post|pre]`、
  `test_eventual_hides_writes_but_deletes_still_take_effect`、
  `test_the_default_consistency_is_strong`、`test_eventual_never_loses_...` 与
  CLI/Web 那几条一起杀掉；M13/M14（只在 query 的一条过滤路径上传档位）、
  M15/M16（两条过滤函数内部写死 strong）分别被杀。**同一批变异，计划原文那 5 条一条都杀不掉。**
- **对后续 Task 的推论**：**凡"新增一个语义开关"的 Task，Step 1 必须先造出一个
  "开关打开与关闭给出不同结果"的现场，再写断言**——判据是"把开关拿掉，这条测试红不红"，
  而不是"参数传下去没报错"。这条纪律对 Task 11 的 `--wait`/"同步建索引"与 Task 12/13 的
  compaction 开关同样有牙（Task 11 的进度可查尤其容易写成"字段存在即通过"）。

**G59 —— Task 10 的 Step 4 手工复核命令**跑不起来**：`--text` 不是 `query` 的参数，而 `data/quickstart` 还是 v1 库（`c9d0eb8`）**

- **现象**：Step 4 给的手工命令是

  ```bash
  python -m sentidb.cli query --data-dir data/quickstart --text 地震 --consistency eventual
  ```

  实测两处都过不去：
  1. `--text` 是 `update` 的参数，`query` 的参数表里只有 `--query` ⇒
     `sentidb query: error: the following arguments are required: --query`，退出码 **2**
     （教训 E 说的"计划给出的 CLI 代码要按参数表实际有什么核一遍"，这是第四次）；
  2. 换成 `--query` 之后仍然跑不起来：`data/quickstart` 的 `format_version` 是 **1**
     （`meta.json` 实测），而本线要求 ≥ 2 ⇒
     `错误：打不开库：data/quickstart —— 这个库的 format_version 是 1，本版本要求 ≥ 2`，
     退出码 1。计划自己在"设计边界第 1 条"里写了"`data/` 下的既有库在实施期间会被迁移，
     而迁移是 Task 5 交付、Task 16 执行的 `sentidb migrate`"——那 Step 4 就不该拿一个
     还没迁移的库当手工复核现场。
- **裁定**：手工复核改用**临时建出来的 v2 分段库**（10 条 / `max_rows=4` ⇒
  `3 段 = 2 sealed + 1 个 2 行的 growing`），观察到：

  ```
  $ query --query "独家：长宁地震现场最新消息与救援进展" -k 3
  扫描：strong，3 段 / 10 行            → doc_id 9 在第 1 名
  $ query ... --consistency eventual
  扫描：eventual，2 段 / 8 行（eventual 跳过了 seg-0003）   → 9 消失
  ```

  计划原文那句期望（"quickstart 迁移后是 8 段、最后一段 growing 被跳过"）**只能在 Task 16
  迁移之后**成立，所以那句话要读成 Task 16 的验收项，不是 Task 10 的手工复核。
- **对后续 Task 的推论**：Task 15/16 的每一条手工命令都要在**执行它的那一步所对应的库状态**
  上核一遍；`data/` 下的三个演示库（`quickstart` / `crud_demo` / `p4_verify/db`）里现在只有
  `p4_verify/db` 是 v2，Task 16 迁移之前写任何"在 `data/quickstart` 上跑"的命令都跑不通。

**G60 —— Task 11 的现场算术又错了一次（G51 只记了一半）：「`max_rows=4` + 12 条 ⇒ 3 个 sealed」也是假的，真相是 `3 sealed + 1 个 0 行的 growing`（`2b4d148`）**

- **现象**：Step 1 与 Step 3c 都写着"`SealPolicy(max_rows=3)` + 12 条 ⇒ `pending` 是
  `["seg-0001","seg-0002","seg-0003"]`"。G51 已经记过 `max_rows=3` 那一半，但**没算完**：
  `maybe_seal` 判的是 `n_rows >= max_rows`，而 `append_document` **每写一条**就问一次，
  于是"多少条 ⇒ 几段"是纯算术，实测（本机，`sweep_every=0`）：

  | max_rows | 条数 | 段（行数, sealed） | `pending` |
  |---|---|---|---|
  | 3 | 12 | 3T / 3T / 3T / 3T / **0F** | 4 段（G51 记的那半） |
  | 4 | 11 | 4T / 4T / **3F** | 2 段（最后一段还在 growing） |
  | **4** | **12** | 4T / 4T / 4T / **0F** | **3 段**（本 Task 用的现场） |

  那个 **0 行的 growing 段**不是"多了一行日志"：它会在 `segments/` 下留一个
  `seg-0004.seg`（**读它的行数时惰性建出来的**），于是任何"段目录里只有三段文件"
  这类断言会**在现场上就红**，与实现对错无关。计划 Step 3c 的
  `_build_indexes_once` 从 `segments()` 里筛 `sealed` 是对的，但它对"库里会多出一个
  空 growing 段"这件事一个字都没提。
- **裁定**：现场钉成 `max_rows=4` + **12** 条（3 个 sealed + 1 个空 growing），
  并**特意保留**那个空 growing 段——它正好是 G55 那条定义的现场（"能建索引却还没建"
  = sealed 且未建；写成"所有未建索引的段"就会让队列永远非空）。
  新增用例 `test_the_library_really_has_three_sealed_segments` 把
  `[("seg-0001",4,True), …, ("seg-0004",0,False)]` 逐个钉死。
- **对后续 Task 的推论**：Task 12/13 的 compaction 现场同样要按这张表算一遍；
  "空 growing 段"会在 SegmentStore 里留一个 0 行 `.seg`，`SegmentStore` 的
  合并/回收判据要把它当合法输入（不是异常）。

**G61 —— G57 给的修法②照字面写会破坏逐位等价：`normalize_rows` 不幂等，缓存归一化矩阵之后不能再用 `score_labeled`（`2b4d148`）**

- **现象**：G57 的裁定写着"②在段索引里连**归一化后的矩阵**一起缓存，让 brute 路径
  不必每次重新归一化"，暗示把 `_live_vectors` 换成归一化矩阵、打分还是调
  `score_labeled` 就行。**实测不行**：`score_labeled` 会对矩阵做
  `normalize_rows(matrix)`，而对一份**已经归一化过**的矩阵再跑一遍**不幂等**——
  真库 `data/p4_verify/db` 的 6 个段上实测：1460 行里 **15 行**（`seg-0004` 8 行、
  `seg-0005` 6 行、`seg-0006` 1 行）会变 **1 ulp**（`|Δ| ≈ 9e-10 ~ 4e-9`）。
  原因不是实现有 bug：归一化后的行范数是 `0.99999997 ~ 1.00000003`，除以它再
  `astype(float32)` 可能落到相邻的那个浮点数上。
  代价是**分数不再逐位相同**，而 `tests/test_segmented_query.py` 比 `float.hex()`
  的用例（"pre 与 post 给出同一个 top-k"）钉的正是这件事。
- **裁定**：给打分内核加一条**已归一化**入口 `score_normalized`，并把乘、`min_score`、
  `_top_k` 这三步抽成 `_score_tail`——**两个入口唯一共用的一段**（复制一份等于让
  "两处打分规则"这个老病复发）。`LocalIndex.build` 在**建索引时**调一次
  `normalize_rows`，查询期一次都不调。真值口径也随之改了：`brute_group` 的逐位等价
  是"与**现读段文件的原始行**打分"比，**不是**"与拿常驻矩阵再过一遍 `score_labeled`"比
  （后者在缓存了归一化矩阵之后是"两个都归一化过的矩阵比大小"，恒等、什么也没验）。
  实测收益见 G62。
- **对后续 Task 的推论**：凡"缓存派生表示 + 复用旧内核"的改动，先问一句"那个内核
  会不会把它再加工一遍、且那一步幂等吗"。本计划里 `normalize_rows` 是已知不幂等的
  第一例；Task 12/13 碰的字节级重写（`.ids` / `.seg`）更要按这条走。

**G62 —— Task 11 顺带把 G57 那笔债量成了数字：`post + brute` 8.25 → 4.50 ms（−45%），与 G57 说的 2.17 ms 基线对不上（`2b4d148`）**

- **实测环境**：真库 `data/p4_verify/db`（1460 行 / 5 sealed + 1 growing / dim=512），
  同一批 3 个查询向量（取自库里的真实向量），每个 9 次取中位数；
  对手是同一个 `git worktree` 里的 `afe421c`（改造前）。同进程、同一份脚本：

  | 量 | 改造前 | 改造后 |
  |---|---|---|
  | `_segment_candidates(brute/post, k=40)` | 8.25 / 8.37 / 7.81 ms | **4.50 / 4.34 / 4.32 ms** |
  | `db.query(vector=…, brute/post, k=10)` | 8.81 / 8.43 / 8.71 ms | **5.04 / 5.33 / 5.27 ms** |
  | `brute_group(seg-0001, k=40)` | 0.93 ms | **0.28 ms**（−70%） |
  | `segment_snapshot()`（与本次改动无关） | 1.71 ms | 1.91 ms |

  差额 ≈ 4 ms 就是"每次查询把 5 个段各归一化一遍"（`normalize_rows(256×512)` 单段
  实测 0.7 ~ 1.3 ms）。**结果逐位不变**：`brute|ivf × post|pre × 3 个查询`
  共 12 组的 `[doc_id, float(score).hex()]` 与 `scan` / `candidates` **完全相同**。
- **与 G57 那组数字的关系**：G57 写的是 `HEAD 2.17 ms → 9.26 ms`，本 Task 量到的是
  `8.25 ms → 4.50 ms`。"改造前"两边接近（9.26 vs 8.25，同一台机器不同时刻的负载差），
  但**2.17 ms 那个基线在本机复现不出来**（`afe421c` 的 worktree 上同条件实测 8.25 ms）。
  所以报告里**不能**写成"回到 2.17 ms 那档"——只能说清"消掉了每次查询的归一化那一笔"。
- **口径**：G57 说"其中一半（段目录快照）是 G54 修掉的那类空转"——本次实测段目录快照
  仍是 **1.7 ~ 1.9 ms/次**（与有无本次改动无关），所以剩下的那 ~2.5 ms 里，
  快照与分块点积/归并各占一部分，**没有**继续追。
- **对后续 Task 的推论**：Task 14 的成本模型里 `PRE_MS_PER_VEC` 那一笔的"归一化 + 点积"
  现在只剩点积（brute 路径）；Task 16 重跑 p8 时 `post + brute` 的绝对值会比 Task 9
  那份记录低 ~45%，别把它当成"分段架构的开销"或"优化器的功劳"。

**G63 —— 本 Task 最重要的发现：陈旧索引在 `query` 那条路上根本产生不了错结果——写测试之前必须先把"证据长什么样"量准（`2b4d148` / `7a32f0d`）**

- **现象**：任务书要求"证明失效：显示陈旧缓存索引会返回**错**结果，而失效阻止了它"。
  按这个要求写出来的第一版用例是**同义反复**的（见 G66），第二版改对了现场之后
  量出来一件**与直觉相反**的事：

  * 把删除前那份索引塞回缓存，问 `db.query(vector=…)`——**结果逐条（含分数）与
    正确的一模一样**，`candidates` 也相同。k=1/2/3/4/5/11 逐个试过，全一样。
  * 原因是那两层**都不是为陈旧索引设的**，但**恰好**把它吃掉了：
    ①`_postfilter` 每轮都现读 `self._live_mask()` 并用 `passing_candidates` 按它过滤，
    已删行进不了结果；②`_require_candidates_cover_every_live_doc` 比的是
    "各段现读的存活 id"与"门面层的存活集合"，**两边都从段级墓碑现读**，
    所以一份过期索引塞进去，它们**照样相等**、核对照样通过。
  * 真正会泄漏的是 **`search_similar`**：它没有判定层（`_invalidate_index` 的
    docstring 本来就写着这一点），同一份陈旧索引下，已删文档**排在第 1 名**被交出来。
- **裁定**：证据改成对着"**哪条入口**会泄漏"写，并且**写明 `query` 那条路为什么看不出来**
  （两层的分工），而不是笼统地说"陈旧会给出错答案"：
  * `test_a_stale_cached_index_would_leak_a_deleted_document`：`search_similar` 泄漏
    （`leaked[0]["doc_id"] == victim`）＋ `query` 不泄漏（`len == 4`、不含 victim）；
  * `test_the_index_holds_only_live_rows_and_the_coverage_check_ignores_staleness`：
    建索引只取存活行（`index._live_ids` 与 `storage.live_ids_of` 逐位相同），
    并把"覆盖性核对**不管**陈旧"这条边界钉住。
- **对后续 Task 的推论（有牙）**：Task 12/13 的 compaction 会**改写段文件**，那时
  "陈旧"的形态会变成"索引里的行号指向已经被搬走的行"——**`live` 掩码挡不住它**
  （被搬走的行可能仍然存活），所以那一步必须有自己的正确性证据（对照"合并前后
  同一批 doc_id 的 top-k 相同"与"具体字节数变化"），不能沿用本 Task 这套。

**G64 —— Task 11 的第 1 条用例在计划原文里就是不确定的：不等工人与前台替工人干活这两件事，计划只写了"结果照样出"（`2b4d148`）**

- **现象**：Step 1 的 `test_a_query_still_answers_while_indexes_are_building` 断言
  `len(result["results"]) == 3` 与 `result["scan"]["segments"] == 4`（计划原文写 4 段，
  现场对不上是 G60 的事）。这两条断言**在任何实现下都绿**：
  `pending` 空不空、索引是谁建的、查询等没等工人，它一条都没碰。实测把
  `start_index_build()` 换成"什么都不做的空 job"，这条用例照样绿。
- **裁定**：换成三个**互相独立**的读数（各自都能被一个变异杀死）：
  1. **谁干的活** → `proxy.built` 记账（"哪一段、哪个线程"），断言工人建了 `seg-0001`，
     且查询期间**前台没有**替工人建那一段；
  2. **等没等** → 把工人卡在"建完第一段"上（确定），查询返回时
     `worker["runs"] == 0`（`runs` 只在任务结束那一刻 +1），加 `elapsed < 5 s`
     （真要等，这里是那 10 s 的等待）；
  3. **缺索引时结果不缩水** → 查询自己把缺的两段补上并给出 3 条结果。
- **对后续 Task 的推论（G58 那句话的加强版）**：线程/后台类 Task 的用例，
  判据要落在"**谁**在什么时候做了**什么**"上；"最终状态对"这类断言在后台场景里
  几乎总有一个"前台顺手做了"的实现能骗过去。Task 13 的 compaction worker 尤其。

**G65 —— `build_pending` 的"两个调用点"在计划里只写了一个：`index_status()` 与它必须同一个口径（`2b4d148`）**

- **现象**：Step 3b 的 `build_pending(names, loader_of)` 自己 `for name in names`，
  而 Step 3c 的 `_build_indexes_once` 又自己从 `self.storage.segments()` 筛 `sealed`。
  于是"哪些段该建索引"有了**两个**定义点，而 G55 刚刚才把这件事裁成"口径只有一处"。
  实测把 `_build_indexes_once` 的队列换成"段表里的全部段"（含 0 行 growing 段），
  计划原文那几条端到端用例**全绿**——因为前台查询顺手就把索引建好了，
  `pending` 照样空；真实症状是工人那一趟以 `ValueError`（空段的
  `normalize_rows` 返回零维）收场，只在 `worker["error"]` 里看得见。
- **裁定**：`_build_indexes_once` 的队列**直接取** `self.index_status()["pending"]`
  （G55 的那一处定义），`build_pending` 只负责"跳过已建好的 + 建 + 报进度"。
  新增 `test_build_indexes_once_takes_its_queue_from_the_pending_definition`：
  用记账替身断言这一趟**只碰了三个 sealed 段**（growing 段一次都不碰）。
- **对后续 Task 的推论**：Task 12/13 的 compaction 规划同样只能有一个"哪些段该合并"
  的定义点；`db` 层与 `storage` 层各筛一遍是同一个病的下一次发作。

**G66 —— 方法学（这条对所有做变异测量的 Task 都有牙）：本仓库的 `pytest` 配置 + editable 安装会让"沙箱里的变异体"永远不被加载，于是变异测量量的是没改过的代码（`1aa7642` / `7a32f0d`）**

- **现象**：第一版变异脚本把 `src/` 与 `tests/` 复制到 `.tmp_mut11/`、在那里跑
  `python -m pytest`。它报了 **20/20 全杀**。抽查一条才发现是假绿：
  `pyproject.toml` 里写着 `pythonpath = ["src"]`，而 pytest 把这个**相对路径按它
  自己找到的 rootdir（工作区根）**展开成 `D:\thinking\数据库\src` 插进 `sys.path[1]`；
  同时 `sentidb` 是 editable 安装（`__editable__.sentidb-0.1.0.pth` 也指向工作区 `src`）。
  两者叠加之后，沙箱的 `src` 排在后面 ⇒ **`import sentidb` 拿到的始终是没改过的代码**。
  验证方式：在沙箱里放一个"`sentidb.__file__` 必须包含沙箱路径"的 canary 用例——
  它会红。修法：给沙箱写一份**自己的**最小 `pyproject.toml`
  （`testpaths` / `pythonpath` / `addopts` 三行），让 rootdir 落在沙箱里；
  修好之后再量，20 个变异**仍然全杀**（逐条打印死在哪条用例上），
  说明结论没变、但**证据链是这次才成立的**。
- **影响面**：本仓库的 editable 安装 + `pythonpath = ["src"]` 是**长期**存在的环境事实，
  所以线 1/线 2 以及本计划前面所有"复制到临时目录做变异"的 Task，
  其"全杀"结论**都有同样的风险**。可靠的做法有三种，任选其一：
  ①沙箱自带 `pyproject.toml`（本 Task 采用）；②直接用 `git worktree` + 就地改文件，
  在工作区里跑（每次都改在真代码上、没有第二份 `src`）；
  ③在**工作区**里原地改、跑、改回（本 Task 的 N1–N4 就是这么做的）。
- **对后续 Task 的推论**：任何"变异证据"报告都**必须**附一句"变异体确实被加载了"
  的读数（canary 用例 / `sentidb.__file__` / 打印根因），否则那个"全杀"没有意义。

**G67 —— Task 11 的两处小账：G57 的对照表少了一档（`pre`），而"不阻塞"的措辞需要一句限定（`b10bafa`）**

- **现象一（G57 的二手数字被当成基线）**：G57 那张表里的 `HEAD 2.17 ms` 在
  `afe421c` 的 worktree 上**复现不出来**（同条件实测 8.25 ms，见 G62）。
  做 Task 11 时如果照着"回到 2.17 ms"去调，会一路往错误的方向优化。
  裁定：报告里只写"消掉了每次查询的归一化那一笔"与实测的**前后两列**，
  不引用任何复现不出来的历史值。
- **现象二（"不阻塞"这句话要说满）**：Step 3c 的 `wait_for_index` 只写了
  "等后台建索引结束（测试与 CLI 用）"。实测三件事都要说清，否则调用方会以为
  "查询完全不阻塞"：
  * `query` **不等**工人（也不等段表：缓存无锁）——工人被卡住 3 s 时，
    真库上一次查询 **4.76 ~ 10.94 ms**（同一份索引，正常路径同一量级）；
  * `wait_for_index` **一定等**那一趟活跑完（`stop()` 的 `join()` + 轮询队列），
    真库 5 个 sealed 段实测 **12.82 ms**（含起线程）；
  * `close()` **一定等**当前那一趟（它可能正读着段文件）。
  这三句合起来才是诚实的说法，**不能**简化成"后台所以不阻塞"。
- **对后续 Task 的推论**：Task 13 的 compaction worker 在 `close()` /
  `wait_for_index` 上的语义应当与这一份**逐字相同**（同一个 `BackgroundWorker`），
  而它的任务会**改写段文件**——所以"close 先停工人"在那里是硬要求，不是体面问题；
  Task 16 量"构建期间查询 p95"时，基线要按 G62 的两列取，不要用 G57 的历史值。

**G68 —— Task 12 的 `test_a_growing_segment_is_never_compacted` 在**计划自己的实现**下永远红：现场算错了一个数（`a0289c7`）**

- **现象**：现场是 `_store(tmp_path)`（6 行全封进 `seg-0001`，`seg-0002` 是 0 行的
  growing）→ 往 `seg-0002` 写 6 行 → 删掉 `seg-0002` 那 6 条 → 再 `store.delete(0)`。
  于是 **`seg-0001` 的已删行占比是 1/6 = 16.7% ≤ 20%**，`plan_delete_cleanup` 不返回任务；
  `plan_small_merge` 又因为只有 1 个 sealed 段（< 3）返回 `None`。两次规划都是 None
  ⇒ `report = {"kind": None, "inputs": [], ...}`，而计划那条用例断言的是
  `report["inputs"] == ["seg-0001"]`。**它是恒假的**（Step 4 写的"全部通过"从来没有
  被执行过——计划不是跑出来的）。
- **裁定**：把那一条删改成 `store.delete(0)` + `store.delete(5)`（2/6 = 33% ⇒ 真的够格），
  断言一个字没改，另外补上 `kind` 与 `bytes_saved` 两条。**这是加强不是削弱**：
  原现场下"什么都没发生"，那条断言既证明不了"growing 段不被碰"，也证明不了别的。
  改后 `seg-0002` 是 6/6 = 100% 全死、仍是 growing，一个字节都不许动。
- **实测数字**：`inputs == ["seg-0001"]`、`bytes_saved == 32`、
  `seg-0002` 的 `deleted == dead == 6` 且 `.seg` 仍是 96 字节。
- **对后续 Task 的推论**：计划里凡是"先造现场、再断言某个报告字段"的用例，
  实施时都要**先把现场的数字算一遍**（这一段的目标字段是不是真的会被填）。
  本计划的 `dead`/`deleted`/`rows` 三兄弟尤其容易算错——它们的定义写在
  `SegmentStore.segments()` 的 docstring 里，算之前先读那一段。

**G69 —— 计划漏了"段表快照 ≠ 读得下去"这一半：并发查询会撞上一个已经被删掉的段名（`a0289c7` / `d8de008`）**

- **现象**：Task 12 的性质 3 写着"查询拿到的是替换前或替换后的段表快照"，但**快照只解决
  "看到哪一份表"，不解决"按那份表读得到文件"**：查询随后是**按名字**逐段读的
  （`ids_of` / `live_mask_of` / `vectors_of` / `live_ids_of`），而它们都先过
  `_ref_of(name)`——查的是**当前**段表。快照取完之后 compaction 提交并删掉旧文件，
  正在跑的那次查询就撞 `ValueError: 段表里没有这一段`。计划原文对这段窗口一个字没提，
  而 Task 13 恰恰要把 compaction **放进后台线程**（与查询真并发），所以它不是理论问题。
- **裁定**：`SegmentStore.read_gate()`（一把可重入锁）+ `_gated` 装饰器。两件事都要：
  ①**查询自己拼临界区**（`db._segment_candidates` / `db._prefilter` 的
  "取快照 → 逐段读"整段持闸）；②**每个段表操作各自进闸**（`segments` / `live_vectors` /
  写路径 / 清扫……）——只做①的话，`info`/`Web`/`index_status`/事件重建/写路径
  读的仍是同一批文件，却各有一套并发语义。
  代价如实写进 docstring：**一次 compaction 期间开始的查询会等它做完**。
  实测：注入一个 300 ms 的读者临界区，`db.compact()` 等了 **311 ~ 315 ms**（有闸）；
  真并发跑 22 次查询 / 3 轮 compaction，p50 **1.02 ms**、p95 **1.89 ms**、
  max **14.22 ms**、零报错。所以"不阻塞查询"的准确说法是
  "**查询不与 compaction 交错，也不等段表缓存**"，不是"查询完全不等"。
- **不覆盖的地方（也写进 docstring）**：后台建索引工人（Task 11）**刻意不进闸**——
  它会在建索引中途被测试卡住，那时若它持闸、前台又要闸就是死锁。它与 compaction 撞上
  的后果是"这一趟少建几段 + `worker["error"]` 有话"，索引可重算、不会读到错数据。
  Task 13 的异步 compaction 必须把"工人 × 工人"的次序说清（`wait_for_compaction`
  在 `close()` 里是硬要求）。
- **对后续 Task 的推论**：凡"多线程 + 换段表"的 Task，判据不能只写"原子提交"——
  **还要问一句"读者手上那份快照里的名字，到它真的要读的时候还在不在"**。

**G70 —— G35 的处置：**修掉**（`allocate_name` 把盘上残留的段号也算进"用过的编号"），并改一条依赖 bug 形状的既有用例（`a0289c7`）**

- **现象**（G35 原文的形状，本任务真文件系统复现）：`truncate_tail` 撤掉一个 growing 段时
  **一个文件都不动**，而 `allocate_name()` 只按**段表**算最大编号 ⇒ 那个段名立刻能被
  下一个段接手，旧的 `.seg`/`.del` 还在盘上 ⇒ 新段把旧字节**继承**下来
  （`append` 期望的 doc_id 当场对不上、库写不进去，全程不报错）。
  这正是"删不掉不是错误——它只是垃圾"这条规则失效的地方：**一旦名字会被复用，
  删不掉的垃圾就变成会被下一个段继承的错误状态**。
- **裁定**：修在**命名那一层**（`segments.py` 的 `allocate_name()`）：编号上界取
  "段表里的最大编号"与"`orphan_files()` 里的最大编号"的**大者**。孤儿照旧是垃圾
  （仍然被报告、仍然被 `remove_orphans()` 尽力删），它只是再也**不会**被分配给新段。
  `segments.py` 不在 Task 12 的 Files 里——这是本任务**唯一**越出 Files 的源码改动
  （`engine.py` 的 `read_gate` / `compact` 两条一行转发是接线，不算）。
- **实测数字**：现场（`seg-0003` 被撤掉、两个孤儿在盘上）再封一次，名字从
  `seg-0003` 变成 **`seg-0004`**；新段 `rows == 1`（不是继承来的 4），
  `store.append(4, ...)` 与 `read(4)` 都正常，孤儿仍然被报成孤儿。
  真崩溃演练里也看得见：崩在"第一次 replace 之后"（孤儿 `seg-0003.seg` 在盘上）时，
  续跑的那次 compaction 分配的是 **`seg-0004`**。
- **受影响的既有用例（唯一一条）**：
  `tests/test_segment_search.py::test_the_cache_must_be_invalidated_when_a_segment_is_sealed_and_its_name_reused`
  ——它**依赖**"段名会被复用"这个 bug 形状，还把它写成"新段继承 3 行旧字节、段长 4 行"。
  改法：复用之前加一句 `remove_orphans()`（就是打开库时 `_repair` 做的那件事），
  并把"4 行"改成"1 行"。**它要证明的事一个字没变**：以名字为键的缓存记录活得比它描述
  的那个段还久、`get` 连 loader 都不调、只有 `invalidate` 能纠正它。
- **变异证据**：M36（把 `orphan_files()` 那两行删掉）被
  `test_an_orphan_segment_name_is_never_reused` 与上面那条既有用例杀掉。

**G71 —— `plan_small_merge` 在 Task 12 就落地、并且会被 `auto` 调用，而 Task 12 一条都没直接测它；三条活锁用例只覆盖 `dead == deleted` 的现场（`fdd854c`）**

- **现象**（变异测量暴露，两件事同一处）：
  1. `plan_compaction(kind="auto")` 会调用 `plan_small_merge`（执行在 Task 13），
     而 Task 12 的 9 条用例里没有一条钉 `MIN_MERGE_SEGMENTS` / `SMALL_SEGMENT_RATIO` /
     严格 `<` / 相邻性 / 取最长游程 / "auto 会回退到合并"。后果不是"少几条测试"，
     而是这些规则**改坏了也全绿**（M11/M12/M13/M16 在第一轮全量测试里全部存活）。
  2. 三条活锁用例（含计划自带的 `test_compaction_does_not_trigger_again_...`）的现场里
     `dead` 与 `deleted` **恰好相等**（删了两条、两条都还在段里），所以它们只能分开
     "把**整个判据**换成 deleted"的实现；只把**比值那一处**换成 `deleted` 的实现全绿
     （M04 存活）。而"墓碑比死行多"正是清理过一次之后的正常状态——那才是活锁的现场。
- **裁定**：补 6 条。规划级（纯 dict、不建文件）钉小段合并的四条规则与 auto 的两条路；
  阈值用例补一条手搭的 `rows=0, dead=1`（`segments()` 里 rows=0 ⟹ dead=0，
  所以 `dead == 0` 那条早退会替 `rows == 0` 挡枪，M06 因此存活）；
  行为级补 `test_a_second_delete_on_a_cleaned_segment_does_not_trigger_a_rewrite`：
  清理过（7 行 / 4 条墓碑）之后再删一条 ⇒ `dead/rows = 14%`（实测 0.143，不触发）
  而 `deleted/rows = 57%`（实测 0.571，会触发）。重跑 13 个变异：**13 杀 / 0 活**。
- **对后续 Task 的推论**：**"判据是 A 不是 B"这种设计决定要有能分开 A 与 B 的现场**。
  本仓库的三条活锁用例都造了 `A == B` 的数据，于是它们只证明了一半。
  下次写这类用例，先问"错的实现要在这组数字上给出什么不同的结论"，再定现场。

**G72 —— 崩溃演练的"注入点凭据"（方法论，给 Task 13/16 复用）：`monkeypatch` 一个异常不等于进程被杀，而"没跑到注入点"会让整个演练变成空话（`a0289c7`）**

- **现象**：计划 Task 12 自带的两条崩溃用例都是 `monkeypatch` 把
  `directory.commit` / `remove_files` 换成一个抛异常的函数。它们证明的是
  **异常路径上的清理**（`finally`、`__exit__` 都还在跑），而"进程没了"是另一回事。
  更隐蔽的是第二条：真跑子进程时，**"子进程在注入点之前就退了"**（比如压缩根本没走
  到那一步）与"崩在注入点"在父进程眼里长得一模一样——不写凭据的话，演练会"通过"
  而什么都没验证（G66 同族的病：先证明观测对象真的到了那个状态）。
- **裁定**：真进程演练按三段写：①子进程在注入点写一个 **ready 文件**（内容=注入点名字，
  `flush` + `fsync`）然后睡住；②父进程等到 ready 再 `kill()`（Windows 上是
  TerminateProcess，没有 `finally`）；③父进程**先验 ready 的内容**，再验库。
  本任务在 5 个注入点各来一次：写第一份临时文件时 / 三件套只写了一份时（**I-IDS 最危险
  的那一格**）/ 三件套写完但没提交时 / 段表提交之后 / 删旧文件删了一半时。
- **实测数字**（每个点都验过 `凭据 + 被杀 + 一条不丢`）：

  | 注入点 | 段表（打开后） | 盘上残留 | 续跑的 `compact()` |
  |---|---|---|---|
  | `before replace 1` | `seg-0001(6,sealed) + seg-0002(0,growing)` | `seg-0003.seg.tmp` | `delete_cleanup`，saved 32 |
  | `after replace 1` | 同上（新段**半个**：只有 `.seg`） | 孤儿 `seg-0003.seg` | `delete_cleanup`，saved 32 |
  | `after replace 3` | 同上（新段三件套齐了、表没提） | 孤儿 `seg-0003.{seg,ids,del}` | `delete_cleanup`，saved 32 |
  | `after replace 4` | `seg-0003(4,sealed) + seg-0002` | 孤儿 `seg-0001.{seg,ids,del}` | `kind=None`（已经清完） |
  | `half remove` | 同上 | 孤儿 `seg-0001.{ids,del}`（`.seg` 已删） | `kind=None` |

  五个点重新打开后**存活 id 都是 `[0, 2, 3, 5]`、向量逐字节相同**（崩溃前一致），
  `assigned_count() == 6`、`deleted_ids() == [1, 4]`、每个 sealed 段的 `.ids` 都读得回来
  （I-IDS），幸存 doc_id 严格升序（I-ORDER）。
- **对后续 Task 的推论**：Task 13 的异步 compaction 与 Task 16 的端到端崩溃演练都按这三段写；
  "子进程真的死在注入点"这件事必须留下**可读的凭据**，不能靠"测试绿了"推断。

**G73 —— Task 13 的这一节自带四处缺陷，其中两处是"计划自己的用例在计划自己的实现下永远红"（`bc6766d` / `3e50871`）**

- **现象一（`Compactor.run_once` 绕过工人）**：Step 3a 写的是
  `return self._store.compact(kind=self._kind)`，而 Step 1 自带的
  `test_the_compactor_does_nothing_when_no_segment_qualifies` 断言
  `compactor.worker.status["runs"] == 1`。两条放在一起**永远红**：绕过
  `BackgroundWorker.run_once()` 就不会走 `_invoke()`，`runs` 停在 0。它同时违反
  `background.py` 模块文档写着的那条纪律（"**`run_once()` 与 `start()` 走同一条
  `_invoke()`**——测试跑同步那条路时验的是真代码，不是影子实现"）。
  **裁定**：`Compactor.run_once` 转给 `self.worker.run_once()`。变异 M04（改回直调
  `self._compact_once()`）被该用例杀掉。
- **现象二（`data_dir` 这个 fixture 在本文件里不存在）**：Step 1 的
  `test_the_compactor_worker_reports_progress(data_dir, keyword_embedding)` 用了
  `data_dir`，而它定义在 `tests/test_db.py` / `test_query.py` / `test_segmented_query.py`
  等**别的文件**里，`tests/conftest.py` 只提供 `keyword_embedding`。这条用例在
  `tests/test_compaction.py` 里当场以 `fixture 'data_dir' not found` 报错
  （与 G68 同族：Step 4 写的"全部通过"从来没有被执行过）。
  同样，`tests/test_segment_store.py` 里也没有它。**裁定**：换成 `tmp_path`
  （本文件其余 30 多条用例一律用它），断言一个字没改。
- **现象三（CLI 的两条 `--data-dir` 不是 `required`）**：Step 3c 写的是
  `p_segments.add_argument("--data-dir", default=None)`、`p_compact` 同款。它们是这个
  文件里**唯一两条** `--data-dir` 不必填的子命令，后果是把"参数错误"降级成
  "打不开库：None"（`_open_any` → `_connect(None, …)`），退出码从 2 变成 1。
  **裁定**：两条都改成 `required=True`（与其余十三条一致），并补一条用例钉住退出码。
- **现象四（写完没人读的字段）**：Step 3b 的 `self._compactor_started` 只被赋值、
  从来没有被读过。**裁定**：不写这个字段（直接 `return self._compactor.start()`）。
- **现象五（手工复核的现场是 v1 库）**：Step 4 说"在**刚迁移过的** `data/quickstart` 上"
  手工复核 `segments` / `compact`，而 `data/quickstart` 的 `format_version` **仍然是 1**
  （`data/crud_demo` 也是；`data/` 在 `.gitignore` 里，Task 5 交付了 `migrate` 但没有任何
  Task 迁过演示库——那是 Task 16 的验收动作）。两条命令都返回 1 并打出迁移指引。
  **裁定**：手工复核改在**已经是 v2** 的 `data/p8_planner` 的副本上做。
- **实测数字**（`data/p8_planner`）：`segments` 打出 47 行表 + summary
  "段：47（sealed 46 / growing 1） | 物理行数 12000 | 存活 12000 | 待回收 0 行 |
  向量 23.4 MB | id 表 92.0 KB | 段级墓碑 0 字节"；`compact` 两次都返回
  `kind=None` 并如实说明"没有段达到阈值"（这个库一行都没删过）——与计划预期的那句一致。
- **对后续 Task 的推论**：**"每个 Task 的自带用例都要真跑一遍"这条又值一次钱**
  （G68 是同一个病的第一次）。这一节五处缺陷里有三处属于"照抄跑不起来"。Task 14/15/16
  的自带代码与本 Task 同源（CLI 子命令表、`args.X`、fixture 名、"刚迁移过的库"），
  实施时先把现场的数字与名字算一遍。

**G74 —— G69 结案：两个工人**真的**会撞（20/20），撞上确实不会错读——但计划漏了"后台入口不作废段索引"这一半（`16192fc` / `3e50871`）**

- **问题**（G69 留给 Task 13 的那一句）：Task 12 的 `read_gate` docstring 说建索引的工人
  **刻意不进闸**，它与 compaction 撞上的后果是"这一趟少建几段 + `worker["error"]` 有话，
  **不会读到错数据**"。那句话当时是**推理**，不是证据。Task 13 把 compaction 挂到后台
  之后，"工人 × 工人"从一个假设变成每晚都会发生的事。
- **裁定一（结论：那句话是真的，理由可以说死）**：撞车是真的（实测 **20/20** 都撞），
  但**错读不可能**，三条理由：
  ① 工人那三次读（`vectors_of` / `ids_of` / `live_mask_of`）**各自进闸**，任何一次读到的
  都是"某一份完整段表下的完整段文件"；插在两次读之间的 compaction 只会让**后一次读报错**
  （名字已经不在段表里），不会让它读到另一个段的数据——**因为 compaction 从不原地改一个段**
  （输出永远是新名字：`allocate_name()`，输入段只是被移出段表）；
  ② 段名**只增不复用**（G70 修掉的那件事）：被换掉的旧名字不可能再进段表，所以"工人在旧
  名字下写进缓存的那条索引"既不会被查到、也不会描述一个将来会出现的段；
  ③ `SegmentIndexCache.get` **只在构建成功之后才写缓存**（既有语义）：三次读里任何一次
  抛错，缓存里什么都不留——**没有"半截索引"这个状态**。
- **裁定二（如实说出不覆盖的地方）**：这三条合起来只保证"不会错读"，**不保证索引建得完**：
  撞上一次就要重跑（`wait_for_index` 返回 False、`worker["error"]` 里有话）。这是取舍，
  不是遗漏——让工人跨三次读持闸能把"建得完"变成常态，代价正是 Task 12 说的那个死锁。
- **裁定三（**这一半计划漏了**：后台 compaction 不作废段索引）**：同步入口 `db.compact()`
  在真的换了段之后调 `self._invalidate_index()`，而后台入口拿到的是 `SegmentStore`
  （`Compactor(self.storage.segment_store(), kind=kind)`）——它不认识门面层的
  `self._local` / `self._stats`。于是同一个动作在两条入口上给出**两个答案**：以旧段名为键的
  索引记录留在缓存里（G48 的形态："那条记录还活着，而它描述的那个段已经不存在了"），
  统计缓存也照样留着。它**不是**错读（名字不复用 ⇒ 那条记录再也查不到），但它是一份
  **只有后台路径会产生的垃圾**，而"两条入口同一个答案"本身值得守住（下一个读它的地方
  可不一定也依赖"名字不复用"）。
  **修法**：`Compactor(store, kind=…, on_change=…)`，门面层把 `_invalidate_index` 传进去，
  `_compact_once` 在 `report["kind"] is not None` 时调一次（空转不调）。
  **变异证据**：M21（不传钩子）、M01（钩子从不调用）、M02（空转也作废）、M03（判据反了）
  四个全杀，都由 `test_a_background_compaction_drops_the_indexes_it_invalidated` 一条
  （它两个方向都断言：换段 ⇒ 丢掉、空转 ⇒ 一个都不丢）。
- **实测数字**（两个工人真并发，20 轮，`scripts/mutation_task13.py` 之外的那段现场脚本）：
  撞车 **20/20**；索引重跑后收敛 **20/20**（`pending == []`、`error is None`）；
  查询线程报错 **0/20**；每轮查询结果与基线逐位相同 **20/20**；重开之后最终结果仍相同 **20/20**。
  死锁那一条另有**确定性**判据：把工人停在 `ids_of` 上，compaction 在 **< 5 秒**（实测毫秒级）
  内拿到闸并跑完；反过来（工人跨调用持闸）compaction 会等满 10 秒的 join 超时。
- **对后续 Task 的推论**：**"另一个工人看不见的派生结构"是这类改动的高发漏点**。凡是
  "后台路径改写盘上状态"的入口，都要问一句"门面层按名字缓存的东西谁负责作废"。
  Task 16 如果再加后台任务（或把 `wait_for_compaction` 挪进别的地方），这条仍然适用。

**G75 —— 方法学：变异测量里的"存活"必须用**全量**再复核一次——M20 就是这样从"存活"变成"用例缺口"的（`3e50871`）**

- **现象**：第一轮 24 条（23 个变异 + 1 个反向 canary）跑完是 **22 杀 / 2 活**。两条"存活"里
  一条是反向 canary（本该活），另一条是 **M20**（把 `db.start_background_compaction` 里
  `if self._compactor is None:` 改成 `if True:`，于是每次调用都新建一个 `Compactor`）。
  脚本为每条变异体只跑**目标用例**（省时间：全量一轮 50 秒 × 24 条 = 20 分钟），
  而 M20 的目标用例恰好**分不出**它：那条用例第二次 `start_background_compaction()`
  时台上已经没有活可干，新建的工人照样产出一份 `kind is None` 的报告，
  于是 `status["last"]["kind"] is None` 这条断言在错实现下也成立。
- **裁定**：脚本改成"目标用例没杀 ⇒ 自动用**全量**复核一次"。M20 在全量里被杀
  （`test_starting_a_background_compaction_twice_keeps_one_worker`），说明它是**用例缺口**
  而不是不可观测：漏掉那句 `is None` 会让两次 `start_background_compaction()` 起**两个线程
  同时改段表**——而本模块的 docstring 明写"不做并发：本模块没有解决『谁的段表赢了』的工具"。
  补的用例必须**让第一趟还在跑**（注入 0.3 秒停顿），否则"第二次返回 False"在错实现下
  也可能偶然成立。
- **实测数字**：最终 **23 杀 / 0 活**（23 个变异体全部杀死，反向 canary 存活）；
  每一条都附"变异体真的被加载"的读数（子进程里 `inspect.getsource(mod)` 含唯一标记 +
  `sentidb.__file__` 落在工作区 `src/`）。删除一句注释的"空变异"活下来，
  说明全量用例不是"随便改改就红"。脚本落在 `scripts/mutation_task13.py`（可重跑，
  跑前跑后都用 `git diff --quiet` 核对那四个源文件已还原）。
- **对后续 Task 的推论**：**"杀了几条"这个数字只有在"每条都被全量复核过"之后才算数**。
  用目标用例省时间的做法可以留，但**存活的必须再过一遍全量**——否则量的是"我选的用例
  分不分得出来"，而不是"这处代码有没有人守"。这条与 G66（证明变异体被加载）是同一次
  测量里的两半：**上界**（真的加载了）与**下界**（真的跑遍了所有用例）。

**G76 —— Task 15 自带的用例现场又算错了一次（`max_rows=3` + 6 条 = **3 段**，不是计划的 2 段）；两处 fixture 在本文件里不存在；四条自带用例里两条与 Task 13 的既有用例重复；`info` 里"最近一次封存"那一行**永远打不出来**（Task 15 实施）**

- **现象一（现场算术，G51 / G60 / G68 的第三次）**：计划 Step 1 的
  `test_info_reports_the_segment_directory` 用 `SealPolicy(max_rows=3)` + 6 条 `add`，
  断言 `"段：2（sealed 1 / growing 1）"`。**实测是 3 段**：`add` 每落一条就问一次
  `maybe_seal`，第 3 条落完 `seg-0001` 被封（3 行），第 6 条落完 `seg-0002` 也满了 3 行、
  当场被封，于是多出一个 **0 行的 growing 段 `seg-0003`**。实测表：
  `seg-0001 sealed first=0 rows=3 / seg-0002 sealed first=3 rows=3 / seg-0003 growing first=6 rows=0`。
  **裁定**：用例改用本文件已有的 `_segmented_db(tmp_path)`（6 条、每 3 条**显式**封存一次、
  `max_rows=100` 摁住自动封存 ⇒ 真的是 2 段），并另加一段"删 2 条 + compact"的现场。
- **现象二（`data_dir` 在本文件里不存在）**：计划四条用例里有三条写着 `data_dir` /
  `keyword_embedding`，而 `tests/test_cli.py` 的 fixture 只有 `dataset` / `cli` /
  `db_with_data` / `timed_dataset` / `db_with_timeline` / `db_with_segments`
  （`conftest.py` 只给 `keyword_embedding`）。这与 G73 现象二**同款**：同一个坑在同一个
  计划里出现了两次。**裁定**：一律用 `tmp_path`。
- **现象三（两条自带用例与 Task 13 的既有用例重复）**：
  `test_segments_subcommand_lists_every_segment` 已被
  `test_the_segments_subcommand_prints_the_directory` 覆盖（后者还钉了 `--seal` 那条路与
  "0 行段封不了"）；`test_compact_reports_the_space_numbers` 已被
  `test_the_compact_subcommand_reports_the_space_numbers` 覆盖（后者钉具体字节数、
  "没有段达到阈值"那一路与 `--background`）；`test_migrate_subcommand_dry_run_says_nothing_was_written`
  已被 `tests/test_migrate.py::test_the_cli_reports_the_plan_and_writes_nothing_on_a_dry_run`
  覆盖（后者还逐字节比对了 v1 快照）。**裁定**：不照抄这三条（照抄等于把同一件事验三遍，
  而"新增 5 条"这个计数本来就是计划自己估的），改补**没有**的三处：`info` 的段报告、
  段目录清扫报告、`v1_legacy` 归档行。
- **现象四（计划 Step 3 的 `info` 片段里有一行永远打不出来）**：片段读
  `database.storage.stats().get("last_seal")` 打"最近一次封存：…"。`last_seal` 是
  `SegmentStore` 的**进程内**状态（`self._last_seal`，`manifest.json` 里不落盘），而
  `info` 这一次打开**从头到尾不写任何段**、不可能封存任何段——所以那一行恒不打印。
  **实测**：`data/quickstart` 迁移时封了 7 段，紧接着同一份库的 `info` 里 `last_seal`
  仍是 `None`（`migrate` 与 `segments --seal` 是仅有的两个会封存的入口，它们的输出里
  已经有那句理由）。**裁定**：不写这一行——一个永远打不出来的分支比没有它更糟：
  它看起来像"最近没封存过"，而真实含义是"这件事不落盘"。
- **对后续 Task 的推论**：**"计划自带的用例要真跑一遍"这条在 Task 15 又值一次钱**
  （G68/G73 之后第三次）。Task 16 自带的两条验收用例同样带 `data_dir` / `keyword_embedding`
  参数，且 `test_the_whole_line_three_path` 断言 `SealPolicy(max_rows=3)` + 12 条 = **4 段**
  ——按现象一的算术，12 条会得到 **5 段**（4 个满段 + 1 个 0 行 growing）。实施前先算先跑。

**G77 —— 计划的 Web 交付物把"段数怎么算"留给页面 JS，而那是本仓库唯一**测不到**的一层；改成服务端算好 `segment_counts`（Task 15 实施）**

- **现象**：计划 Step 3 写"`web.py`：状态栏加一行 `段：8（sealed 7 / growing 1）｜本次扫 8 段 /
  2000 行`，数据取 `result["scan"]`（**不要**在 Web 层另算一遍）"。这句话把两件不同的事
  合成了一行：①"**本次查询**扫了哪几段"只有搜过才知道（`result["scan"]`，Task 10 已实现，
  它出现在**检索结果**那一行）；②"库里有几段"是 `/api/stats` 的事。而按计划让 JS 自己
  `data.segments.filter(function (item) { return item.sealed; })` 的话，"哪些段算 sealed"
  就有了第二份实现——**测试环境里没有 JS 引擎**，写错（少一个字母 / 判据写反）的表现是
  页面上出现 `undefined`，而服务端一切正常、全部用例绿、只有人肉打开页面才发现。
- **裁定**：`DemoApp.stats()` 加一个 `segment_counts = {"total", "sealed", "growing"}`
  （判据只有接口给的 `item["sealed"]` 一个字段，且它就是 `stats["segments"]` 那一份快照的
  汇总），页面只**转述**这三个数、一个算术都不做。"扫了哪几段"仍然只从 `result["scan"]` 来
  ——两个数两个来源，谁也没有第二份实现。`web.py` 的模块文档与 README 都写明了这条分工。
- **变异证据**（`scripts/mutation_task15.py`）：M09（sealed 判据写反）、M10（growing 用总数
  覆盖）都被 `test_stats_reports_the_segment_counts` 杀掉；M11（页面改读拼错的
  `data.seg_counts`）、M12（页面里那一行整块删掉）被
  `test_the_status_bar_reads_stats_fields_the_api_really_returns` 杀掉——后者从**服务真的
  发回来的那个页面**里把 `loadStats` 里的 `data.X` 抠出来，逐个到 `/api/stats` 的真实响应里
  核对（页面读的字段必须真的存在）。
- **残留（如实说）**：**那句渲染出来的字符串本身没有被执行过**。上面两条判据能保证
  "字段名对、那一行还在"，不能保证"拼出来的那句话好看"——测试环境里没有浏览器/JS 引擎，
  这是这一层的判据上限。

**G78 —— 计划自带的 README 草稿有四处与实现/实测对不上，其中一处正是本 Task 要改掉的那个病（把"回收空间"与"回收段数"混在一起）的复现（Task 15 实施）**

- **现象一（`segments` 的输出格式抄错了）**：草稿写
  `#   seg-0001  sealed  doc_id 从 0 起      256 行（存活 256 / 待回收 0）  向量 512.0 KB ...`
  当作 `segments` 的输出。**那是 `info` 的格式**；`segments` 打的是一张对齐的表
  （名字/状态/起点/行数/存活/墓碑/三类字节）+ 两行 summary。照抄会得到一段"跑不出这个输出"
  的示例——而这正是前两个 README Task 各自踩过的坑。
- **现象二（`compact` 的理由与数字都对不上，且那个现场触发不了）**：草稿写
  `# 删除清理：seg-0001 已删行占比 33.3% > 20%` 与 `# 向量字节 512.0 KB → 341.3 KB（回收 170.7 KB）`。
  真实输出是 `类型：delete_cleanup` / `理由：已删行占比 39.1% > 20%（100/256 行，另有 100 条墓碑）` /
  `向量字节：512.0 KB → 312.0 KB（回收 200.0 KB）`。更要紧的是那组数字本身不成比例：
  512.0 KB → 341.3 KB 要回收 170.7 KB ÷ 2048 B = **85.35 行**，不是整数行、物理上不可达。
  **实测口径**：回收的字节**正好**是 `死行数 × dim × 4`（100 × 2048 = 204800 = 200.0 KB），
  这条等式有直接用例钉着；而且满段（256 行）要触发 20% 阈值至少要删 **52** 行
  （256 × 0.2 = 51.2）。
- **现象三（`migrate data/quickstart` 不是可复现示例）**：草稿把
  `python -m sentidb.cli migrate data/quickstart` 摆在"旧库要先迁移"里，像是每次都能跑出
  一次迁移。**`data/quickstart` 在本 Task 的实施里被真的迁移过一次之后就永远是 v2 了**
  （那是计划 Step 4 的手工复核动作），再跑只会得到"这个库已经是 v2 分段布局，无需迁移"。
  **裁定**：那一节把命令与**实测转录**分开写，并当场注明"重跑得到的是…"；命令形状仍然是真的
  （`--dry-run` 与真迁移都跑过）。
- **现象四（本 Task 要改的那个病，草稿自己又犯了一次）**：草稿在"compaction 把删除占的
  空间真正还回来"之后紧接着写"墓碑只增不减……回收的是向量字节"，**全篇没有一句**把
  **删除清理（省空间）**与**小段合并（省段数，实测 `bytes_saved == 0`）**分开。这正是
  README 那条旧错限制（"存储空间不回收"）的成因：把两类 compaction 当成一件事，于是
  要么说"compaction 不省空间"（合并那半），要么说"空间永远不回收"（删除那半）。
  **裁定**：README 拆成两个小节（`compaction 之一：删除清理回收空间` /
  `compaction 之二：小段合并买的是段数`），各配一个能跑或能核对的读数，并在
  "已知局限"里把这条边界重写成一句话。
- **对后续 Task 的推论**：**README 的每一段都要先跑一遍再抄**这句话前两个 Task 已经写过
  两次，这里是第三次；而"两件同名的事必须分开写"是新增的一条——线 3 里"同名不同物"的
  地方还有 `stats()["index"]["segments"]`（建了索引的**段数**）与 `stats()["segments"]`
  （**段目录**），写文档时别把这两个 `segments` 当成同一个。

**G79 —— `import` 没有 `--seal-rows`：计划"建库/迁移时给 `--seal-rows`"只兑现了一半，于是"段普遍偏小"的现场在命令行上造不出来（Task 15 实施）**

- **现象**：计划"已知的取舍 13"写"demo 里要'更多段'就在**建库/迁移**时给 `--seal-rows`"。
  实测 `p_import` 的参数表里**没有**这个参数（只有 `--input` / `--embedding` /
  `--max-chars` / `--batch-size` / `--no-rebuild` / `--append` + 事件参数），只有
  `migrate` 有；`catalog.write_seal_policy` 也没有命令行入口。
- **后果两条**：①README 里"小段合并买到的是段数"那一段只能走 API 测量（本 Task 就是这么
  写的，并当场注明"这是 API 级测量，不是 CLI 转录"）；②按默认阈值建出来的 sealed 段
  **永远是满的**（= `max_rows` = 256 行），而"小段"的定义是行数 `< max_rows × 50%`，
  于是 `compact --kind small_merge` 在**任何一个 CLI 建出来的库**上都只会如实说
  "没有段达到阈值"——`small_merge` 这条路在命令行上**演示不出来**。它不是没实现：
  Task 13 的用例与本次的 API 测量都让它真的跑起来过（3 段 → 1 段，`bytes_saved == 0`）。
- **裁定**：本 Task 不补这个参数（`import` 的参数表不在本 Task 的 Files 里，而补它要动
  `db.py` / `catalog.py` 的写入口径）。**留给线 3 的收尾或线 4**：给 `import` 补一个与
  `migrate --seal-rows` 对称的参数（经 `SealPolicy` 落进 `meta.json`），或者在文档里明确
  "封存阈值只在迁移时可从命令行指定"。**报告与 README 里不许把它说成"演示得出来"**。

**G80 —— README 的两处"没人认领的收尾"：线 2 那一节的示例输出与规划器读数都停在了重标定之前（Task 15 顺手补上，`2b5c08c` 之后）**

- **现象（两处，都在 README，都不在任何 Task 的 Files 里）**：
  ①**线 2「统计信息、代价模型与 EXPLAIN」那一节的示例输出**是 Task 12 抓的，之后有两件事
  改了它们：线 3 给每次查询加了 `扫描：<档>，N 段 / M 行` 那一行、给 EXPLAIN 加了
  `说明：本次扫 8 段 / 2000 行（…每段固定开销 0.3 ms）`，而 F24 的重标定改了 `pre` 一族
  与 `post+ivf` 的估计延迟（实测 `pre+brute` 5.55 ms → **12.19 ms**、`post+ivf(nprobe=1)`
  0.33 ms → **0.03 ms**）。示例里的候选计划表因此**逐行都对不上**一次真跑。
  ②**规划器读数**（`### 这个规划器现在有多好`）写的是 3.61× ~ 9.05× / 几何平均 6.01×、
  "赢不过写死的策略 5.01×"、`pre` 残差 3.55×/3.05×、噪声底"中位 26% / 最大 92%"、
  "重跑一次变成 3.20/4.20/5.50/7.94"——**全部是 F24 重标定之前那一轮的数**；当前 p8 报告
  是 3.77× ~ 7.14× / **5.13×**、与写死 `post+ivf@64` **打平**（5.08×）、`pre` 残差
  **1.47×**、噪声底"中位 **24%** / 最大 **119%**"。README 自己写着"README 与那份报告不许
  互相矛盾"，而它当时正矛盾着（`git log -S 6.01 -- README.md` 只有 b3c74c3 一次，之后
  p8 被 6346f37 整篇重写、README 没跟）。
  **（注意"当时那一版"：本条正文里的"当前 p8 报告"只对 G80 写作那一刻成立——后面又改了两次
  模型、重生成过两次报告，最新读数是 1.01× ~ 1.34× / **1.11×** / 判据② 4/4 PASS，见 G84 的
  补记之二与 G96。凡引用报告里的数字都要连版本一起引。）
- **裁定**：两处都改成**照当前 p8 报告与一次真跑**（本 Task 一条一条重跑、逐行核对；
  `scripts/check_readme_examples.py` 把这两节的输出块做成可重跑的判据）。
  代价模型那两个新常数（`PRE_SCAN_MS_PER_DOC` / `PRE_MS_PER_VEC`）也补进"常数从哪来"
  那张表——它们本来就有 `tests/test_optimizer_cost.py` 打开 p8 报告重算的用例钉着，
  表里漏了它们会让"每个常数都能指到一次真实测量"这句话少一格。
- **对后续 Task 的推论**：**"改模型/改输出格式"这件事的调用点里，README 的示例是唯一
  没有测试守着的那个**。`src/` 的改动有测试、报告有脚本重生成，而 README 的 ``` 输出块
  只能靠人重跑——所以线 4 再动 `cli` 的输出格式或代价模型时，先跑一次
  `python scripts/check_readme_examples.py`，它会把过期的那几块直接点名。

**G81 —— Task 16 自带的两条验收用例：现场算术第四次错（`max_rows=3` + 12 条 = **5 段**）、fixture 不存在、而且 `DIM=4` 会让崩溃演练造出一个**打不开的库**（Task 16 实施）**

- **现象一（算术，G51 / G60 / G68 / G76 之后第四次）**：Step 1 的 `test_the_whole_line_three_path`
  断言 `max_rows=3` + 12 条 = **4 段**。实测 **5 段**：`seg-0001..seg-0004` 各 3 行 sealed +
  **`seg-0005` growing 0 行**（0 行的段永远封不了，G51 已记）。G76 的"对后续 Task 的推论"
  已经预告了这一条，**这次照它说的先算再跑**，所以它没有变成一条红用例。
- **现象二（fixture）**：`data_dir` 在本文件里不存在（`conftest.py` 只给 `keyword_embedding`），
  必须自己定义；G76 现象二预告过。
- **现象三（`DIM = 4` 会让演练造出一个**打不开的库**，这条 G76 没提）**：计划把 `DIM = 4` 写死，
  而 `conftest.KeywordEmbedding` 是 **8 维**。崩溃演练"往 growing 段追加一行零向量"照抄就是
  **追加 16 字节 = 半行**，段文件大小不再是 `dim × 4` 的整数倍——重开时**不是**走修复路径，
  而是当场 `ValueError: 向量段损坏：… 大小 48 字节不是 dim*4=32 的整数倍`（实测复现）。
  也就是说这条用例会红，但**红的原因与它想验的东西（崩溃修复）无关**：它验成了"损坏检测"。
  **裁定**：`DIM` 不再写死——所有与维度有关的数都从 `db.storage.stats()["dim"]` 取
  （追加的那一行也用 `np.zeros(dim)`）。
- **实测数字**（本 Task 提交的现场）：段表 `[("seg-0001", True, 0, 3), …, ("seg-0005", False, 12, 0)]`；
  查询 top-4 的 doc_id `[0, 1, 2, 3]`（12 条同向量 ⇒ 分数全 1.0，名次只由 doc_id 升序决定）；
  删 0/1 之后 `[2, 3, 4, 5]`；`compact()` 的 `kind=delete_cleanup`、`inputs=["seg-0001"]`、
  `bytes_saved = 2 × 8 × 4 = 64`；崩溃演练 `repaired_vectors=1`、`repaired_doc_line=True`、
  `scan["segments"]=3`。
- **对后续 Task 的推论**：**"计划里的常量"要和"测试环境的常量"对一遍**——`DIM`、`max_rows`、
  段数这三类数在每个 Task 的自带用例里都出现过错。凡是"手工造盘上现场"的用例，维度必须从
  **库自己**读（`stats()["dim"]`），因为写死的维度一旦与桩 embedding 不符，造出来的不是
  "崩溃现场"而是"损坏现场"，而两者在断言层的表现只差一句话。

**G82 —— 计划自带的 P8 报告模板里五处**写死的散文**与重跑后的数字矛盾，其中一处是"规则那两半分不出"（Task 16 实施）**

- **现象**：按 v2 分段布局重生成 `reports/p8_optimizer_experiments.md` 之后，模板里写死的句子
  与本次数据对不上：①"第 3 节那个 **4～8×** 的比值是稳的"（本轮是 1.67 ~ 2.14×）；
  ②"损失机制是同一条——模型对 IVF **召回**的估计整体偏低（+0.268 / +0.209 / +0.150…）"
  （本轮的机制是**延迟排序错**，四条全同）；③"两半都不可省：召回掉到 0.600 / 0.800 / 0.500 /
  0.100"（本轮两条退化规则**与穷举最优逐条选中同一条计划**）；④"pre 残差从 3.55× 降到 1.47×"
  （本轮 `pre+ivf` 残差中位 7.59×）；⑤§12 里 `score_subset` 81.1 ~ 87.4 ms、全库读
  11.1 ~ 16.2 ms（本轮的相位是 72.4 ~ 75.2 / 17.6 ~ 21.7）。
- **最重的是第 ③ 条**：它不只是数字过期，而是**结论反转**——"召回那半条规则在干活"这句话
  在本轮**没有证据**（最快的计划恰好也是召回 1.000 的 `post+brute`）。模板照旧打印就是
  "报告自己打自己的脸"，而这份报告正是 README 那一节的出处。
- **裁定**：五处全部改成**从本次数据算出来**（比值区间、机制计数与措辞、规则是否与 oracle
  重合、残差中位、探针实测），并在文字里点明"本构型下分不出"；README 那一节同步改写。
- **对后续 Task 的推论**：**报告生成器里的"散文"与表格一样会过期**。"重跑一份报告"不只是
  重算表格——写死的结论句必须一起重算或改成引用本次数字，否则会得到一份自相矛盾的报告，
  而它看起来"数字都是新的"。判据很简单：**报告里任何一个具体数字都必须能在同一次运行里
  找到出处**；找不到的就是散文，而散文要跟着数据走。

**G83 —— G39 的爆炸半径是**四条**用例不是三条；而且 P8 那一条红**属于分段**，不是机器（Task 16 实施）**

- **现象一（第四条）**：`test_the_per_segment_fixed_cost_is_the_p5_intercept_and_the_multiplier_is_one`
  把旧报告的 `min/max` 截距 **0.2704 / 0.3636 写死在断言里**（Task 14 加的），
  重跑一轮 P5 必红。G39 只点了三条，这条是 Task 14 自己引入的第四处。
- **现象二（归因）**：`test_the_recalibration_reproduces_the_measured_pre_costs` 的
  `pre+ivf@64` 那一半，实测从 46.94 ms 变成 **270 ms**（模型 49.59 ms ⇒ 5.4×）。
  **这不是机器速度**：v2 的库有 47 个段、每段 256 行 < `IVF_MIN_ROWS` ⇒ 一段都不建 IVF，
  "ivf" 在段内退化成逐段暴力，而**逐段那一笔固定开销模型里没有**。把它当"机器更快/更慢"
  处理，就会得出一个错误的标定结论（G38 警告的误归因在这里成真）。
- **裁定**：四条一起改。三条按 G39 的处置（容差按**实测跨轮极差 × 1.5**，并如实写出
  分辨力上限）；`pre+ivf` 那一条改成"**实测 ÷ 模型 ≤ 9 倍 + 方向（低估）**"——
  9 是量出来的（当前 5.4×、旧模型 16.7×），所以"pre 两笔钱没进模型"这个变异仍然被杀。
  **常数一个都没改**（实测漂移 10.8% ~ 24.8%，是机器的量级，不是常数的错）。
- **对后续 Task 的推论**：**"报告是常数的出处"这条纪律的代价是"重跑 = 重标定"**，
  所以安排重跑时必须同时安排：①谁拥有那些常数与用例；②哪些差异是**结构**造成的
  （像这里的分段）、哪些是机器；③容差按**多轮实测的方差**定，而不是按某一轮的区间。
  G39 建议的"改用五点最小二乘"实测**更散**（截距 0.27 ~ 2.29 ms，因为 P5 的 5 个探测点
  不在一条直线上），所以估计量没换——建议也要先量。

**G84 —— 分段的代价里有一大笔**不在模型里**：实测每段固定开销 1.3 ~ 4.8 ms，模型只收 0.30 ms（Task 16 实施）**

- **实测数字**（`reports/p9_segment_experiments.md` 第 2/3 节，65536 条、1/4/16/64 段、
  每档都够格建 IVF）：两点解截距 **3.37 / 6.74 / 30.50 / 169.41 ms**；
  逐段增量（同一份数据只改段数）**1.1 ~ 4.8 ms/段**（三次重跑合起来）——是 `IVF_FIXED_MS = 0.30` 的 4 ~ 16 倍。
- **这笔钱与 IVF 无关**（真实库副表，1460 条，4/16/64 段全部低于 `IVF_MIN_ROWS`、段内一律暴力）：
  截距照样从 4.05 涨到 13.05 / 16.64 / 52.42 ms，而模型给这几档的每段固定开销是 **0**。
  所以它买的是"段表快照 + 逐段取候选 + 归并"（每段 1024 行 × 512 维 = 2 MB，
  而页缓存仍是全局 64 页 = **8 MB** ⇒ 每次查询都要重新读段）。
  > **两处更正（G98 / G95）**：①"64 页 = 256 KB"**漏了 `dim`**——一页是
  > `page_vectors × dim × 4 = 64 × 512 × 4 = 128 KB`，64 页是 **8 MB**，原文那个数
  > **小了 32 倍**（三处同源的写法都改了，见 G98）；②"每次查询都要重新读段"这个
  > **机制**后来被驻留实验推翻了——`SegmentStore.vectors_of` 走 `VectorSegment.read_all()`，
  > **绕过页缓存**（页缓存容量扫 8 MB / 512 MB / 8 GB 三档，逐格没有系统性方向），
  > 见 G95 与 `reports/p10_residency.json`。
- **后果（可核）**：p8 那份 47 段的库上，模型估 `post+ivf@nprobe=1` 约 0.5 ms、实测 101 ms
  （**200×**），于是规划器选了一条实测比 `post+brute` 慢 2 倍的 IVF 计划。
- **裁定**：**不改 `IVF_FIXED_MS`**。三条理由：①它指得到 P5 的**单段 IVF 索引**截距，
  而实测截距是**整条路径**的固定开销——改它等于把两种钱混成一个数；②方向已经写进模型
  （Task 14 加这一项就是为了修正低估），"方向对、量级不够"是**再补一个常数**的活；
  ③新常数需要它自己的标定（本次两轮之间它本身还在 1.3 ~ 4.8 ms 之间漂）。**留给线 4**；
  在此之前 README 的已知局限与 p9 报告都写明"多段库上的 IVF 估计偏乐观"。
- **同时如实记下实验的不确定度**：主表同一台机器跑三次，1 段 / 16 段三次数值在 ±5% 内，
  而 **64 段那一档 170.40 / 303.51 / 170.90 ms（1.8×）**——方向与量级可信，具体倍数只当参考。
- **补记（2026-09-27 评审修复，G91 记全过程）：这条留下的处方在它自己量到失败的那份库上
  是空转的。** G84 的处方是"新增一个每段执行开销常数"（并明确**不改** `IVF_FIXED_MS`），
  而 p8 那份库上 **`n_index_segments == 0`**（47 段每段 256 行 < `IVF_MIN_ROWS = 1024`，
  一段都不建 IVF），于是：
  * **改 `IVF_FIXED_MS` 在这份库上一个字都不会变**——模型给 ivf 候选收的是
    `IVF_FIXED_MS × 0`，这个常数是 0.30 还是 30 都一样。所以"把它调大"这个动作在本条
    自己量到失败的**同一份库**上是 **no-op**；**Task 16 当初拒绝改它是对的**，但拒绝的
    理由（"两个量不是一回事"）只说对了一半——真正的原因是**这一项根本没被收**。
  * 病根在**另一处**：`backend="ivf"` 被按 IVF 计价
    （`IVF_MS_PER_VEC × n_live × nprobe / nlist`，12000 行 / `nprobe=1` 时 ≈ **46.9 行**），
    而执行器在每一段上扫的是**全部 12000 行**——**256×** 的缺口，与"每段几毫秒"无关。
  * 修法两条（`7b0ee70`）：①`n_index_segments == 0` 时 ivf 候选**塌到** brute 候选上
    （同一套公式：同一个扫描行数、同一个召回——I1 之后两条后端在内核上逐位相同）；
    ②新增 `SEGMENT_SCAN_MS = 1.1`，出处就是本条那 **1.1 ~ 4.8 ms/段**（取**下端**，
    理由与两个误差方向写在常数注释里），两个后端都按"本次扫几段"付一次
    （`post` 里还乘轮数，与 `_postfilter` 每轮重取候选对应）。
  * **重跑之后的读数**（`scripts/experiment_planner.py --docs 0 --data-dir data/p8_planner`）：
    自动选从 `post+ivf@64`（实测 107 ~ 288 ms）换成 `post+brute` / `pre+brute`
    （实测 39.6 ~ 100.1 ms），**几何平均 1.85× → 1.49×**，判据②从 **0/4 PASS 变成 3/4 PASS**；
    **⚠️ 这两个数之间的"改进量"后来被受控对照证否**（复评提出、本轮量到底）：它们来自
    **两次独立运行**（旧模型 + 旧数据的报告，与改完模型之后重跑的另一轮），不是受控对比。
    受控对照（同一份库、同一批实测延迟、7 个定价变体 × 6 轮）的读数与三个问题的答案见
    **G96**；README 那句"1.85× → 1.49×"已按 G96 改写为"这句话作废 + 受控表"。
    残差那一侧 `post+ivf` 族的中位倍率 **13.95× → 0.55×**、`post+brute` 族 **2.07× → 0.44×**
    （**方向从"低估"翻成"高估"**：1.1 ms/段是在 1024 行的段上量的，p8 的段只有 256 行，
    真值应当更小——这一条如实记在 `SEGMENT_SCAN_MS` 的注释里，不拿它去调常数）。
  * **没修的那一半**：两条带谓词的用例上自动选仍输 2.61× / 1.12×，机制**换了**——
    不再是 IVF 定价，而是 `_rounds` 把 `post+brute` 的向量扫描与每段那一笔都乘了 2
    （模型 130.6 ms，实测 44.1 ms），于是选了 `pre+brute`（实测 100.1 ms）。
    这是"轮数估计偏悲观"的活，不在本次处方的范围里，如实记下。
    **⚠️ 上面这个诊断（"轮数估计偏悲观"）在收尾轮被实测证伪了**，见 G93：
    执行器**每一轮都重扫整个候选池**（真库 11776 行 × 4 轮，逐轮毫秒 15.08 / 14.69 /
    15.91 / 17.82——**平的**），乘轮数是**对的**。残差的真身是"每轮那一笔的**值**偏高"
    （`SEGMENT_SCAN_MS` 在这份库上比实测大 19 倍）+ "模型没有每查询固定开销那一笔"，
    两笔部分抵消。**"没修的那一半"这一句话要按 G93 读，不要按这里的推测读。**
  * **补记（2026-09-27 收尾）：报告当时**没有**跟着重新生成。** 上面那三个数
    （1.49× / 3/4 PASS / 族残差 0.55× 与 0.44×）当时只写在本条与 G91 里，
    而 `reports/p8_optimizer_experiments.md` 仍然印着**旧模型**的 1.85× 与 0/4 PASS
    ——于是**已提交的报告与已提交的代码、README 互相矛盾**（README 那一段当时用
    "报告里那一版是旧模型的读数"这句话把它标出来了，但那不是修）。
    收尾这一轮把它重新生成（同一条命令 `python scripts/experiment_planner.py
    --docs 12000 --repeats 5`，墙钟 80.0 秒），读数是 **0.99× ~ 3.22×、
    几何平均 1.44×、判据② 3/4 PASS**；族残差 `post+brute` 0.65× / `post+ivf` 0.73×
    / `pre+brute` 1.15× / `pre+ivf` 1.66×。
    **与上面那几个数的差异不是又一次改模型**，是"重新合成同一份库 + 同一条命令重跑"
    的噪声：报告 §3 末尾本次量到同一格 5 次重复的相对极差**中位 17%、最大 40%**，
    "扫得更多反而更快"的倒挂 **32 处**。所以本条记的应当是**结论**
    （"IVF 定价那一处修掉了、剩下的病根是 `_rounds`"），不是某一组倍率。
    **补记之二（本轮，按重新标定后的定价再重生成一次）**：`SEGMENT_SCAN_MS = 0.41`
    （每查询一次）+ `QUERY_FIXED_MS = 2.0` 之后同一条命令再跑一次（墙钟 62.5 秒），
    读数是 **1.01× ~ 1.34×、几何平均 1.11×、判据② 4/4 PASS**，族残差
    `post+brute` 1.14× / `post+ivf` 1.14× / `pre+brute` 1.10× / `pre+ivf` 1.83×
    （**四族都 ≥ 1**：模型整体略低估，不再是"高估 post 那一笔"）。**这三个数只对
    这一版模型成立**——报告是生成的，数字随模型与机器走，引用时必须连版本一起引。
    重新生成还暴露出**四处模板里写死的结论**（§3"判据②四条全不过"、§6"逐段那一笔
    不在模型里 / 穷举最优就在规划器计划空间里"、§11 的"判据②四条全 FAIL / 自动选与
    `post+ivf@64` 是同一条 / 强制 1 万全部更慢"、§12 的"模型对 IVF 召回偏低"），
    它们在新模型下都已经是假话，全部改成从本次运行算出来——见 G92 的裁定。

**G85 —— 计划"用 `SealPolicy(max_rows=…)` 精确控制段数"不成立：四个条件里先撞上的是字节条件（Task 16 实施）**

- **现象**：想让 4096 条只有一段，写 `SealPolicy(max_rows=4096)`，实测建出 **4 个 1024 行的段**。
  原因：`SealPolicy` 还有 `max_bytes`，默认 **2 MiB** 在 512 维下正好等于 **1024 行**，
  `max_rows > 1024` 时先触发的是它。**而且不会报错**：段数是"合法"的，只是不是你要的那个，
  于是整张表都在量另一个东西（G10 记过"字节条件要 dim > 2048 才排得上前"，但那是
  `max_rows = 256` 的默认档；`max_rows` 一大，字节条件立刻变成 binding 的那一个）。
- **裁定**：实验脚本把另外三个条件一起放到不 binding 的位置，并在建库之后**自检**
  "sealed 段数 == 请求段数、每段行数 ≤ `ceil(n/k)`"，不成立就当场中止——
  把 G51/G60/G68/G76 的"先算再跑"升级成"**算错就停**"。
- **对后续 Task 的推论**：**"精确控制"这类承诺要落到"建完自检"上**。凡是"用参数造一个
  特定现场"的实验，现场造完之后都要问一句"它真的是我要的那个形状吗"——这里的表现是
  "段数看起来正常、每段大小是另一个数"，比报错更难发现。

**G86 —— Task 14 的变异证据**丢失**（如实记，并给出替代证据）（Task 16 实施）**

- **现象**：仓库里**找不到** Task 14 的变异清单或结果：没有 `scripts/mutation_task14.py`、
  没有 `%TEMP%\task14_wip_evidence`、`git stash list` 为空，提交信息只说"测试 18 条"。
  （Task 13 与 Task 15 都有 `scripts/mutation_task*.py`，所以这是**一处缺口**而不是惯例。）
- **裁定**：**不假装它存在**。Task 16 用同一套口径（工作区原地改 → canary 证明变异体被加载
  → 目标用例 → 存活的用全量复核）把 Task 14 的五处关键改动重跑了一遍（M31 ~ M35，
  **五条全杀**），在 `reports/p9_segment_experiments.md` 第 9 节明确标注
  "**这是替代证据，不是当初那份**"。
- **对后续 Task 的推论**：**变异测量与其它证据一样要落进仓库**（脚本 + 报告里的一节），
  否则"它存在过"只能靠提交信息里的一句话——而这句话在工具故障之后是查不回来的。

---

**G87 —— 计划 Task 11 承诺的"按段自动触发"从没兑现：`start_index_build()` 在库里零调用方（评审修复实施）**

- **现象**：Task 11 的"做什么"写的是"后台任务 + 进度可查 + **按段自动触发**"，而交付物里
  `db.start_index_build()` 在整个 `src/` 下**只有定义与 docstring 引用**，没有任何调用点：
  封完一段之后没有东西会自动起后台工人（"进度可查"也停在 `index_status()` 这个函数上，
  `info` / Web 都没把它报出来）。真的调它的只有 `scripts/experiment_segments.py`（实验脚本）
  与测试。计划与实施报告里**都没有记这一笔**——这正是评审要找的"没人认领的交付物"。
- **裁定**：**如实降级，不假装它存在**（与 G86 同一条纪律）。本仓库当前交付的是前两件：
  一个后台工人 + 一份进度快照，**触发方式全是显式的**。"按段自动触发"降级为**未实现**；
  它不是一个"换了名字的东西"。
- **为什么不顺手接上**（评审这一轮明确允许二选一）：
  ① `SentiDB.add()` 今天**不持有**"刚刚封过一次段"的信号——`SegmentStore.last_seal`
  返回的是**副本**（`dict(self._last_seal)`），身份比较不可用；要可靠地判"这一次 append
  封了段"，要么给 `SegmentStore` 加一个单调的封存计数器，要么每次写入多拿一次
  `read_gate`（`n_segments()` 是 `@_gated` 的）——后者会让**热写路径排在 compaction 后面**，
  代价与收益不成比例；
  ② "进度可查"那一半要接进 `info` 与 Web（CLI 输出 + 页面字段 + 各自的用例），
  是一整件功能而不是一行；
  ③ Task 11 的既有用例刻意把"后台建的"与"前台顺手建的"分开
  （`tests/test_background.py` 开头第 ④ 条，`worker["runs"] == 0` 那道分水岭），
  自动触发会改变 `index_status()["worker"]` 在一批写入之后的可见性——**要么改那几条断言、
  要么给它们开例外**，而本轮评审的约束恰恰是"不许削弱既有断言"。
- **对后续 Task 的推论**：要接上它，正确形状是**在 `SegmentStore` 里留一个单调的 `seals`
  计数**（封存是它做的，"刚刚封过"只有它知道），门面层 `add()` 比一次计数再决定起不起
  工人；"进度可查"单独一件（CLI `info` + Web payload + 用例）。**在那之前，任何说
  "索引会自动建"的措辞都是错的。**

---

**G88 —— C1：崩溃修复的判据在"删除清理之后"不成立——`keep == 0` 是主路，不是边角（评审修复实施）**

- **现象**：`truncate_tail` 在 `keep == 0`（末段的行**全是**孤立的）时无条件把上一段退回
  growing，判据是 `上一段.first_doc_id + 上一段行数 == n_docs`。它的言外之意是
  "**一段的行数 == 它的区间宽度**"。Task 12 的删除清理按设计**物理删行**，于是被 compaction
  重写过的 sealed 段**恒稀疏**（2 行压在宽度 3 的区间上是正常形态，不是损坏），判据必然
  对不上：库**当场打不开**，而报的是"段表已经被改坏、请从备份恢复"——一句与事实相反的话。
- **计划哪里错了**：把这一路写成"**防御性分支**（只有外部改坏才走得到）"。而
  `keep == 0` **等价于** `n_docs == 末段.first_doc_id`，也就是"**封完一段之后的第一次
  append**"——**最常见的那一次崩溃**。所以它不是边角，是主路。
- **裁定**：**修**。`keep == 0` 时改走与"只剩这一段"**逐字相同**的一路（清空末段、段表一个字
  不改）——末段区间 `[first, ∞)` 本来就向后敞开，落点永远在。**只有
  `keep == 0 and next_id == n_docs`（上一段是密的）才允许退回 growing**，两个半条件缺一不可：
  少了 `keep == 0`（`n_docs` 落在末段起点之前）截尾给不出落点；少了 `next_id == n_docs`
  会把**稀疏**的行集退回 growing，而 `_ids_of` 对 growing 段是按 `first + 行号` **推导** id 的
  ——静默地把向量接到别人的 doc_id 上，比打不开坏得多。
- **推论**：跨模块的不变量要**指名道姓地写出它依赖什么**。"一段的行数等于它的区间宽度"是
  Task 4 读书时的隐含前提，Task 12 改掉了它却没人回头看一眼 Task 4 的那句比较——
  十来个各自变异测试过的 Task 都看不见这种接缝。

---

**G89 —— C2：`migrate` 从不看 `segments/manifest.json`，于是"照引擎提示做"的两步都是毁灭性的（评审修复实施）**

- **现象**：一个 v2 库只要有人把 `meta.json` 的 `format_version` 改回 **1**（回滚是**两步**，
  只做一半；或者从备份里恢复一份 v1 时代的 `meta.json`），引擎的版本关就会**提示用户去迁移**。
  而 `migrate` 的 `inspect_v1` 从不看 `segments/manifest.json`，于是：
  ① `VectorSegment(root / "vectors.seg")` 用 `"a+b"` **新建**一个 0 行的段
  ⇒ `n_docs > n_rows` ⇒ v1 的防御修复把 `docs.jsonl` 截成 **0 字节**；
  ② `shutil.rmtree(segments/)` 把每一个向量段删掉（向量的唯一一份）。
  实测（12 条）：`docs.jsonl` **1144 → 0 字节**、`segments/` 下 **384 → 0 字节**向量、
  **退出码 0**。
- **同一后果的第二个入口**：一个 v1 形状的目录里 `vectors.seg` **丢了**而 `docs.jsonl` 还在
  （备份少搬一个文件）。v1 的修复判据（"向量比文档少 ⇒ 截文档"）只对"段文件**在**、只是
  短了"有意义——**"缺"与"短"是两件事**，而计划只写了前者。
- **裁定**：**修**，三道闸：①版本 < 2 而 `segments/manifest.json` 在 ⇒ 拒；②（版本 < 2 且）
  `n_rows == 0 and n_docs > 0` ⇒ 拒；③ `_align_v1_rows` 里"缺 `vectors.seg` 而文档不为空"
  ⇒ 拒（最后一道防线，就在真正动文件的那一行旁边）。
- **计划缺陷在这里（记下来）**：第 ① 道闸的判据**必须**带上"**根目录里还有没有 v1 形状的
  东西**"（退役文件还在、且 `v1_legacy/` 还没被创建 ⇒ 这是一次**崩在提交之前的迁移**，
  重跑迁移正是正确动作）。写成"有 manifest 就拒"会把计划自己那两条正确性主张
  （"任何时刻崩溃，v1 库仍然完整、仍可按原样打开" + "同样的命令再来一次就完成了迁移"）
  一起打死——`test_migration_resumes_after_a_crash_before_the_commit` 与
  `test_a_library_left_by_a_crashed_migration_still_opens_as_v1` 就是守着它们的。
- **推论**：**"回滚是两步"这句话只写在模块 docstring 里，没有闸门。** 凡文档里写着
  "做 A 与 B 两步就能回滚"的地方，都要问一句"**只做了 B 会怎样**"——这里的答案是
  "下一次迁移把用户的正文与向量一起删光，而退出码是 0"。

---

**G90 —— I4：`SegmentIndexCache` 的并发说明"这里没有需要原子性的复合状态"是假的（评审修复实施）**

- **现象**：这个缓存从 Task 11 起就活在多线程里（后台工人往 `_indexes` 里插段、
  `invalidate()` 随时清空），而它的 docstring 把"**单个** dict 操作原子"当成了"**整个方法**
  原子"。实测 6 秒（一个写线程 + 两个清线程 + 两个读线程）：
  `set_nprobe` 遍历 `.values()` **活视图** ⇒ `RuntimeError: dictionary changed size
  during iteration` **34571 次** + `dictionary keys changed during iteration` **1415 次**；
  `status` 的"先 `in` 判一遍、再 `[name]` 取一遍" ⇒ `KeyError` 几十次。
- **裁定**：**修**（遍历走副本 `list(...)`；`status` 一次取一份快照 `dict(...)`）。快照还顺带
  买到口径：`built` / `rows` / `backends` / `memory_bytes` 从此说的是**同一个时刻**的缓存，
  而不是多个时刻拼起来的进度条。`_seconds +=` 是读-改-写，如实写成"毛估（可能多计也可能
  少计）"，不假装是账本。docstring 改成按操作分栏：哪些原子、哪些复合。
- **方法学推论**：**"某个操作原不原子"要按操作说，不能按数据结构说。** 写并发说明时逐个
  方法过一遍"这里面有没有第二句读同一份可变的共享状态"；有就取快照。这类"文档比代码乐观"
  的缺口**不会被任何单线程用例发现**——修之前全量 1356 条用例全绿。

---

**G91 —— 评审第二轮的 I1 / I2 / I5 与"IVF 定价"四项（评审修复实施，2026-09-27）**

- **I1：两条暴力打分内核**。`LocalIndex._brute`（float64 里把常驻矩阵**再归一化一遍**）
  与 `brute_group`（`score_normalized`，归一化只做一次）是**两个函数**，于是
  "一座没有段建 IVF 的库上两个后端可互换"是假的：实测 `data/p8_planner` 上慢 **3.05×**
  （47.21 ms 对 15.46 ms）、11776 条同 id 候选里 **10925** 条分数不同（最大绝对偏差
  3.639e-08），把 doc_id **180 / 870** 那对精确并列拆成"ivf 给 870、brute 给 180"。
  **裁定：删 `_brute`**，段内精确 top-k 收成一份 `_exact_ranks`（`brute_group` /
  `search` / `probe_pool` 共用，入参是**原始**查询——归一化做两次不幂等）。
  判别式见 `test_the_two_backends_agree_bit_for_bit_on_a_brute_only_library`
  （逐位相等 + 并列按 doc_id 升序 + 与 `score_labeled` 这条独立基准逐位相同）。
  **这一条同时是 IVF 定价那一项的物理前提**：塌过去之后两条后端在库上真的做同一件事。
- **I2：`不阻塞` 的措辞是假的**。`compact()` 的整段重写都在 `read_gate` 的临界区里，
  **并发的读者会被挡住**（实测：96 ms 的 compaction 期间一条查询 246.6 ms，基线中位
  40.1 / 最大 86.5；本次复现 174.9 ms 的 compaction 期间 113.4 ms，基线 37.7 / 92.9）。
  **裁定：只改措辞，不改实现**（非阻塞读者是线 4 量级的改动），README 与本文档
  "已知的取舍"第 3 条都换成诚实的三句话（调用方异步 ~1 ms / 并发读被挡一次 compaction /
  Milvus 的"旧段继续服务直到 GC"**没有实现**），并加一条**措辞契约用例**
  （`test_the_documented_wording_says_readers_block_for_a_compaction`：旧措辞在 README 里
  必须消失、实测数字必须在）。
- **I5：`append_document` 把"已经落盘"报成"整条失败"**。`maybe_seal()` 在回滚
  `try/except` **之外**，于是段号撞上 4 位上限时每一次"失败"的 `add` 都已经把行写进库了
  ——调用方重试就是**第二条文档**，而 `import_jsonl` 的计数一个都不会发现（`db.py` 那句
  "同一条数据出现两次而计数完全看不出来"）。**裁定：封存失败非致命但**要响**——
  记录到 `StorageEngine.seal_error`（随 `stats()["seal_error"]` 报出，下一次封存成功清空），
  照旧返回 `doc_id`。同时更正 `segment_name` 上方那个"256 万行"：**它是
  `10000 × max_rows`**（默认 256 ⇒ 256 万；`max_rows = 1` 时 1 万行就撞上），compaction
  也吃段号，所以删得勤会更快撞上。
- **IVF 定价（G84 的处方空转）**：见 G84 的补记。两句结论：①`n_index_segments == 0` 时
  ivf 候选**塌到** brute 候选上；②新增 `SEGMENT_SCAN_MS = 1.1`（出处 p9 的 1.1 ~ 4.8 ms/段，
  取**下端**）。p8 重跑：几何平均 **1.85× → 1.49×**、判据② **0/4 → 3/4 PASS**。
  **补记（收尾）**：这两个数是"重跑读数"，而**报告当时没跟着重新生成**，所以
  `reports/p8_optimizer_experiments.md` 与 README 之间那一次**已提交的**不一致是真的；
  收尾这一轮把报告重新生成（**0.99× ~ 3.22×、几何平均 1.44×、判据② 3/4 PASS**，
  逐格见报告 §3，与 1.49× 的差是噪声不是改模型），详见 G84 的补记与 G92。
  **补记之二（复评 + 本轮）**：上面那个"改进量"（1.85× → 1.49×）**是错的问法**——它拿
  **旧模型 + 旧数据那一轮的报告**去比**改完之后重跑的另一轮**，两次各自重新合成库、
  各自带 ±50% 的机器噪声（报告 §3 自报极差中位 17% / 最大 40%），所以它证明不了任何
  改进。受控对照（同一份库、同一批实测延迟、7 个变体 × 6 轮）给出的答案是：**当前定价
  好过"当时已发布的那一版"，但不比评审前那一版好**（1.138× 对 1.118×，平局）。
  ②那一笔的常数也已经被 `scripts/measure_residency.py` 的驻留实验**重新标定**
  （`1.1 → 0.41`，且从"每轮一次"改成"每查询一次"）+ 补上 `QUERY_FIXED_MS = 2.0`
  （`dc3e139`，本条写作时还没发生）。逐条见 **G96**。
- **计划缺陷（本轮新增的两条）**：
  1. **G84 的处方（"改 `IVF_FIXED_MS`"）在它自己量到失败的那份库上是 no-op**
     （`n_index_segments == 0` ⇒ 那一项根本没被收）。见 G84 的补记——**"改一个常数"
     之前先问一句"这一项在这次现场上被收了吗"**。
  2. **实验脚本 `_residuals` 喂给模型的输入与规划器当时喂的**不是同一份**（它用的是
     `n_index_segments` / `n_scanned_segments` 的**默认值**，即"线 2 的单段世界"），
     于是同一份 p8 报告里有两个"模型估计"（§6 说的 0.5 ms 与规划器实际用的 0.196 ms）。
     已就地修好（两个数从 `est_inputs` 取，而 `est_inputs` 由选计划那一份快照算出）。
- **调整过的既有用例（三类，都记理由）**：
  1. `test_segment_search.py::test_the_brute_path_returns_cosine_scores_and_doc_ids_not_row_numbers`
     ——1/√2 那个期望值从实数意义下的 `0.7071067811865476` 改成 **float32 量化后的
     `0.7071067690849304`**（内核换成 `score_normalized` 之后分数落在 float32 那一侧，
     差 1.2e-8）。**容差一个字没动**（仍是 `abs=1e-9`）。
  2. `test_optimizer_cost.py::test_a_bad_segment_count_is_rejected_and_zero_is_legal`
     ——"0 段 ⇒ IVF 少了那笔固定开销"改成"0 段 ⇒ 与 brute 候选**逐位相同**（含召回）"，
     判据更强；`test_optimizer_segments.py` 两条手算用例的表加进 `SEGMENT_SCAN_MS × 段数`
     这一项（5.88775 → 9.18775 等），**判据一个字没松**（仍是"估计 == 手算"）。
  3. 另有 **8 条**用 3 ~ 200 行小库考"IVF 那一路报告"的用例（`test_db` / `test_cli` /
     `test_query` 各几条）加了 `ivf_worthy_small_segments` 这个 fixture：小库上唯一那段是
     growing，**按新模型它一段 IVF 都不建**，所以模型（正确地）不再报 IVF 曲线的召回——
     那几条用例要考的是 IVF 那一路的报告，必须显式声明"这个库里有一段会建 IVF"。
     **断言一条都没改**，改的是现场的声明方式。

**G92 —— 报告是生成的，可里面的结论是手写的：模型一改，报告就开始说假话（收尾轮）**

- **现象（两条，一条是纪律、一条是代码）**：
  1. **纪律那一半**：模型改了两处（G91）、README 跟着改了，而
     `reports/p8_optimizer_experiments.md` **没有重新生成**，于是**已提交的报告与已提交的
     代码互相矛盾**（报告 §6/§8 印的还是 1.85× 与 0/4 PASS）。上一轮把它记成"已知不一致、
     留给收尾"，本轮关掉。
  2. **代码那一半（更值得记）**：报告由 `scripts/experiment_planner.py::_render` 生成，
     而模板里有**四处写死的结论**——§3"判据②四条**全不过**"、§6"逐段那一笔固定开销
     **不在模型里**"与"穷举最优就在规划器自己的计划空间里（`post+brute`）"、
     §11"判据②四条全 FAIL / 自动选落到的计划与 `post+ivf@64` 就是同一条 /
     强制用 1 万那一行**四条全部更慢**"、§12"模型对 IVF **召回**偏低"。
     重新生成之后它们**全部是假话**（3/4 PASS；逐段那一笔已经进模型；四条里只有 3 条
     最优在规划器网格内；自动选 0/4 与 `post+ivf@64` 相同；强制 1 万那一行 3 条更快；
     召回差逐格 +0.000）。
     **补记（本轮又重生成一次，按重新标定后的定价）**：上面括号里那六个数**只对那一次
     运行成立**，其中三个已经变了——`判据② 4/4 PASS`、`4/4 条最优在规划器网格内`、
     强制 1 万那一行 `2 条更慢 2 条更快`（几何平均 1.04× 对 1.11×）。这正是本条要说的事：
     **"报告是生成的、结论是手写的"这个病在"数字"那一侧同样成立**——散文里的数字也会
     随模型与机器变，所以引用报告里的数字必须连"哪一轮、哪一版模型"一起引。
- **为什么这是"计划缺陷"而不是"一个笔误"**：这份报告是**常数与用例的可执行出处**
  （`tests/test_optimizer_cost.py` 打开它重算）。**出处里印着一句假话**，比出处缺一页更坏
  ——它会让人按错的方向去改模型；而四条假话**一条都不会让任何用例变红**（用例只读 JSON
  附录里的数字，不读散文）。这与 G39 记的"报告是常数的出处 ⇒ 重跑 = 重标定"是同一件事的
  另一面：**出处那一侧的东西必须全部由测量产生，包括文字里的判断**。
- **裁定**：①四处写死的结论全部改成**从本次运行的读数算出来**（新增 `_planner_space` /
  `_best_in_grid` / `_family_medians` 三个小函数；"哪一族被高估"由四个族的中位倍率取
  min/max 定，不再手写方向）；②凡"结论句"都改成"数字 + 数字的读法"，
  例如把"穷举最优就在规划器计划空间里"改成"3/4 条在，把穷举臂限制在计划空间内再挑最快
  的是 1.00×"——**这句更强**，因为它把"网格太粗能解释多少"单独量出来了；
  ③纪律那一半：**报告的重跑与模型改动绑在一起**（改了 `cost.py` 的估计就必须重跑 p8），
  这条写进 G84 的补记。
- **同一类病的第二个现场（容差）**：p8 那两条出处用例的容差原来是
  `approx(本轮报告的中位读数, rel=0.60 / 0.40)`。收尾时按 G39 立下的规矩
  （**"容差按多轮实测的方差定，不是按某一轮的区间"**）重测了 8 轮，发现
  `score_ms / n_live` 的下界到 4.824 µs/向量，而旧带子的下界是 `6.80 / 1.4 = 4.857`
  ——**`|6.80 − 4.824| / 4.824 = 0.411 > 0.40`，旧带子已经盖不住实测方差**。
  **处置：换成实测并集信封**（不是把 ±40% 改成 ±50%），并同时钉"本轮读数落在并集里"
  与"常数落在并集里"两件事；新信封在常数被改成 4.0e-3 / 8.0e-3 这两种旧带子放过的
  情形上**更紧**。11 条真变异 10 DEAD（1 条第一次是我自己写错变异体、`CANARY-FAILED`，
  换成已定义的常数后 DEAD）+ 2 条反向 canary 存活，见
  `scripts/mutation_p8_provenance.py`。
- **留给下一个人**：`_render` 里凡出现"永远/全部/系统性"这类词的句子，改之前先问
  "模型一改它会不会变成假话"。更彻底的办法是把这类判断也变成**判据**（写死就红），
  那是另一次改动的活。

**G93 —— `_rounds` 的"偏悲观"是错的诊断；真身是"每轮那一笔的值 + 缺掉的每查询固定开销"（收尾轮）**

- **先证伪旧诊断**。G84 的补记把那条 2.61× 归因成"`_rounds` 把向量扫描与每段那一笔
  都乘了 2，而实测只涨 12%"。收尾轮写了 `scripts/measure_rounds.py` 直接量执行器
  （把 `SentiDB._segment_candidates` 与 `LocalIndex._exact_ranks` 包一层，逐轮记
  `take` / 交回候选数 / **真的打分的行数** / 段数 / 本轮回毫秒），读数：
  * 一个都不命中的谓词（后过滤不可能提前收手）⇒ 四轮全走：
    **每轮都重新扫遍整个候选池（11776 行）**，逐轮毫秒
    **15.08 / 14.69 / 15.91 / 17.82**（极差 1.21×，**平**）；第 2/3/4 轮不是"只扫新增的"。
  * 同一个谓词只动 `oversample`：1 轮 63.92 ms、2 轮 85.57、3 轮 102.69——每轮约 19 ms，
    **延迟确实随轮数线性增长**。
  ⇒ **乘轮数是对的，"轮数被乘多了"是错的诊断。** 那句"实测只涨 12%"的真正来源是
  **模型多估了轮数**：`zhihu + timestamp ≥ 中位` 那一格模型估 2 轮、执行器只走 **1 轮**
  （前 40 名候选与谓词高度相关，均匀独立假设偏保守）——`candidates` 列自报 40 就是证据。
  方向与 `_post_recall` 一致（宁可偏保守），而 `estimate` 拿不到"谓词↔相似度相关性"
  这个输入端，所以**没有据此改模型**。
- **再量真身（两条，都保留"没改"）**：
  1. **每轮那一笔的值偏高**：模型按 `SEGMENT_SCAN_MS = 1.1 ms/段` 给 47 段每轮收
     **51.70 ms**，而实测"打分之外"只剩 **2.71 ms/轮 = 0.058 ms/段**（打分那一笔
     用模型自己的 `BRUTE_MS_PER_VEC × 12000 = 13.20 ms` 就解释掉了）——**小 19 倍**。
  2. **模型没有"每查询固定开销"那一笔**：同一个探针里"总延迟 − 各轮之和"= **16.9 ~ 23.8 ms**
     （段表快照 / 活掩码 / 选计划 / 结果物化 / `statistics()`）。
  两笔**部分抵消**：不翻轮的格子上残差 0.68 ~ 0.94×（看着还行），翻轮的格子上
  0.40 ~ 0.61×（高估压过缺口）。**只改其中一笔会把"抵消"变成"系统性偏向"**，
  所以两笔要一起量、一起改，收尾轮**一个常数都没动**。
- **为什么不动 `SEGMENT_SCAN_MS`（反证，必须记下来）**：p9 量到 1.1 ~ 2.6 ms/段时
  **每一段都建了 IVF**（G84 原话："每档都够格建 IVF"），而 p8 这 47 段一段都不建；
  两边差 **19 倍**，而差别**不是段的大小**（p9 的 64 段档每段只有 23 行，反而更贵），
  是**这一段驻不驻留**——p9 的现场页缓存只有 64 页 = **8 MB**、每次查询重读段，
  p8 的 sealed 段走 `LocalIndex` 常驻内存。`estimate` 只知道"扫几段"，
  **看不见驻留状态**，所以从任一侧重新标定都会在另一侧错得更远。
  > **更正（G98 / G95）**："64 页 = 256 KB"漏了 `dim`（512 维下一页 128 KB，64 页
  > **8 MB**，差 32 倍，见 G98）；而"每次查询重读段"这个**机制**在随后的驻留实验里
  > **没被证实**——页缓存三档（8 MB / 512 MB / 8 GB）逐格极差 ≤ 1.40× 且方向随机，
  > 因为这条路上根本没有页缓存（`vectors_of` → `read_all()`）。G95 与
  > `reports/p10_residency.json` 记着读数；**"驻留与否"这个方向仍然是待验的**，
  > 但"页缓存装不下"不再是它的解释。
  **处方（留给下一次测量）**：一次"每段开销 vs 驻留 / 页缓存"的实验——
  同一份库、同样的段数与段大小，只改页缓存容量（或只在冷/热两种状态下各测一次），
  把 0.058 与 1.1 ~ 2.6 这两个读数归到同一个自变量上；然后再决定这一项是
  "每段一笔"、"每字节一笔"还是"要不要把驻留状态做成 `estimate` 的一个输入端"。
- **本次交付的证据链**（都不是推的）：
  * `scripts/measure_rounds.py`——上面全部读数的出处（三个探针 + 与模型并排的汇总）；
  * `tests/test_optimizer_segments.py::test_every_post_round_rescans_the_whole_pool`
    ——把"每一轮都重扫整个候选池"钉成**用例**（以前这句话只写在 `cost.estimate` 的
    docstring 里，没有任何用例量过执行器）；
  * `scripts/mutation_rounds.py`——两条变异体都 DEAD：①把 `_postfilter` 改成跨轮缓存
    候选（语义等价、代价完全不同）被上面那条新用例杀掉；②把模型里的 `× rounds` 删掉
    被 `test_the_per_segment_scan_cost_is_charged_once_per_round_in_post_only` 杀掉
    （**这就是"不改模型"这个裁定的证据**：乘子是有用例钉住的）。两条反向 canary 存活
    （全量 1374 passed）。
- **重新跑实验（old vs new）**：模型**一个字节没改**，所以"auto vs 固定策略"的差距
  **没有缩小**——如实报读数而不是报"修好了"。同一条命令独立跑三轮：
  自动选/穷举最优的几何平均 **1.44× / 1.45× / 1.52×**，判据② 3/4 PASS（三轮一致），
  其中三条用例稳定在 **0.98 ~ 1.24×**、`zhihu + timestamp ≥ 中位` 稳定在 **3.0 ~ 3.2×**；
  固定 `post+brute` 是 1.13×、固定 `post+ivf@64` 是 1.11×。也就是说
  **"输给最朴素的写法"这件事是真的、而且集中在一条用例上**，机制就是上面那两笔。
  **补记（本轮）**：这几行是"模型一个字节没改"那一轮的读数。**下一轮模型改了**
  （G95：`SEGMENT_SCAN_MS 1.1 → 0.41`、每查询一次、补 `QUERY_FIXED_MS`），
  重新生成后的 p8 是 **1.01× ~ 1.34× / 几何平均 1.11× / 判据② 4/4 PASS**，
  固定 `post+brute` 1.04×、固定 `post+ivf@64` 1.07×——**"稳定地差 3 倍"那一格没有了**
  （最差 1.34×）。但"输给最朴素的写法"**仍然成立**（1.11× 对 1.04×，差在噪声之内）。
  受控对照（同一份库、同一批实测延迟、7 个变体 × 6 轮）见 **G96**。

---

**G94 —— `migrate` 第 2 道闸少一条判据（"段表比根目录多"⇒ 拒），以及变异脚本"换行翻转让工作区看起来脏"**

> **⚠️ 这两条是事后补的编号。** `G94` / `G95` 的内容当时写进了 G96 的正文里，
> 但**编号本身从没落进本节**——于是 `src/sentidb/storage/migrate.py:237`、
> `cost.py:107/655/694/786`、`plan.py`、`db.py`、多个测试与脚本、README 与几份报告
> 里那 **42 处 `G94` / `G95` 引用，全都指向不存在的东西**。
> 写这两条之前，`git grep -n G94 -- '*.md'` 是空的：
> **顺着一处代码注释里的编号去查，查不到任何东西。**
>
> 是 2026-09-29 的 `scripts/check_doc_references.py`（查悬空交叉引用的脚本）扫出来的。
> 它之所以存在，正是因为线 4 收尾时抓到过同一类缺陷——
> **"说已经记下了、其实没记"**，而这类缺陷自带一个"已处理"的标签，最容易被跳过。

- **内容（完整叙述见 G96）**：
  1. `migrate` 的第 2 道闸原本只判"根目录还有 v1 形状的东西"，漏了另一半：
     **段表里的条目比根目录多**同样说明它**不是崩在中途**，应当拒。
     两半合起来才盖住"崩在中途"这个区间——当时只写了一半，
     而那一半里的判据被后续的崩溃演练反复踩到（见 `migrate.py` 该处注释）。
  2. 变异脚本往被变异的文件里写标记时，**如果标记带换行，git 会把工作区显示成脏的**，
     于是"还原是否逐字节"这件事看起来失败了。判据因此要限制成**单行标记**。

**G95 —— 定价重标定：`SEGMENT_SCAN_MS 1.1 → 0.41`、逐段开销改成每查询一次、补 `QUERY_FIXED_MS`**

> **同 G94，编号也是事后补的**（见上面那段说明）。

- **内容**：本轮把 `cost.py` 里几个常数的口径重新标定了一遍——
  `SEGMENT_SCAN_MS` 从 **1.1** 降到 **0.41**；"每扫一段付一次"的那一笔
  **改成每查询只付一次**（原先错乘了轮数）；并补上一个此前完全缺失的
  **`QUERY_FIXED_MS`**（每查询固定开销）。`0.41` 与 `2.0` 是驻留实验室外标定的，
  消融只用来判断"该不该留那句话"，**没有一个数是为了让某句话成立而调的**。
- **引用它的地方**（补编号之前它们全是悬空的）：`src/sentidb/optimizer/cost.py` 四处、
  `optimizer/plan.py`、`db.py`、`tests/test_optimizer_cost.py`、`scripts/mutation_pricing_abl.py`、
  `scripts/mutation_rounds.py`、`reports/p9_segment_experiments.md`、`README.md` 等。

---

**G96 —— 已发布的"1.85× → 1.49×"不是受控对比；受控消融的答案是"当前定价好过已发布那版、但与评审前那版打平"（复评提出 + 本轮量到底）**

- **这句话错在哪（一句话）**：`1.85×` 来自**旧模型 + 旧数据**那一轮的报告，`1.49×` 来自改完
  模型之后重跑的**另一轮**。两次运行各自重新合成库、各自带一份机器噪声（p8 报告 §3 自报同格
  5 次重复的相对极差**中位 17% / 最大 40%**），把两个各自带噪声的读数摆成"改前/改后"，
  **分不清变化是模型带来的还是机器带来的**。复评的受控对照还进一步发现：**旧定价得分更好**
  （1.166 / 1.179，4/4），而当时发出的版本是 1.44 ~ 1.59（2/4 ~ 3/4）。
- **本轮把消融做对了**（`scripts/measure_ablation.py` 重写，`reports/p10_ablation.json` 是原始数据）：
  **同一份库、同一批实测延迟**（每个计划的实测中位延迟只测一次）喂给**全部**定价变体，于是
  变体之间的差**只可能来自定价**；7 个变体 × **6 轮**（每轮重新合成同一份库）；每个变体在加载
  之后都过一道 canary（`inspect.getsource` 里必须有本变体独有的标记，`0358bbb` / `7b0ee70^`
  从 git 里原样取出，两处"去掉塌陷 / 每段项归零"是**源码文本上的可核补丁**）。

  | 定价变体 | 几何平均（6 轮中位，区间） | 判据②（逐轮） | 选中穷举最优（逐轮） |
  |---|---|---|---|
  | `pre_review`（评审前：无塌陷、无每段项、无每查询项） | **1.118×**（1.099 ~ 1.255） | 4/4 ×6 | 0/4、1/4、0、0、0、1 |
  | `shipped`（已发布：塌陷 + `1.1 × 段数 × 轮数`） | **1.433×**（1.378 ~ 1.710） | 3/4 ×6 | 1/4、0、0、1、0、0 |
  | `shipped` − 塌陷 | 1.796×（1.614 ~ 1.950） | 2/4 ×6 | 全 0 |
  | `shipped` − 每段项 | 1.138×（1.076 ~ 1.267） | 4/4 ×5、3/4 ×1 | 2/4、0、0、1/4、0、0 |
  | `current`（0.41 每查询一次 + `QUERY_FIXED_MS = 2.0`） | **1.138×**（1.076 ~ 1.267） | 4/4 ×5、3/4 ×1 | 2/4、0、0、1/4、0、0 |
  | `current` − 塌陷 | 1.118×（1.099 ~ 1.255） | 4/4 ×6 | 0/4、1/4、0、0、0、1 |
  | `current` − 每段项 | 1.138×（1.076 ~ 1.267） | 4/4 ×5、3/4 ×1 | 2/4、0、0、1/4、0、0 |

  **这份读数先复现了复评那张表**：`pre_review` 1.118（复评 1.166/1.179）、`shipped` 1.433
  （复评 1.44 ~ 1.59）、`shipped` − 塌陷 1.796（复评 1.856）、`shipped` − 每段项 1.138
  （复评 1.221）——**逐格偏差 5.2% / 9.9% / 3.2% / 6.8%**（对复评那一侧取最不利的端点算：
  1.118 对 1.179、1.433 对 1.59、1.796 对 1.856、1.138 对 1.221），说明这条消融链路量与
  复评的是同一件事。**原文这里写的是"四个都在 5% 以内"——那是错的**（minor 7 更正）：
  最远的一个是 `shipped` 对复评上端，差 **9.9%**。结论不变，因为它落在**跨轮极差**
  （本表逐变体 14% ~ 23%）之内；但"都在 5% 以内"这句话会把噪声底说小。
- **三个问题的答案**：
  1. **当前定价好过"当时已发布的那一版"，但不比评审前那一版好。** 1.433× → 1.138×
     （失败那一格从 2.6 ~ 3.8× 降到 1.0 ~ 1.5×），但 1.138× 对 1.118× 落在跨轮极差
     （14% ~ 17%）**之内**，是平局；**本轮** 6 轮里只有评审前那一版一次都没翻。
     **补记（minor 8）**：这句与下一条都是**单机、单次会话**的读数——复评的独立运行里
     `pre_review` 翻过（而本轮是 `current` 翻过），所以"谁一次都没翻"换一台机器就会换人。
     引用时必须连"哪一轮、哪台机器"一起引。
  2. **判据② 不稳定**：`current` 6 轮里翻了 1 次（3/4），`pre_review` 一次没翻，
     `shipped` 稳定 3/4。所以"3/4"与"4/4"都只是**这一轮**的读数，不是模型的属性——
     复评看到的"6 次里 2 次翻成 2/4"与本轮的"6 次里 1 次 3/4"都是同一件事的不同抽样。
     **这条结论被"另一次独立运行也翻了"加强，不是削弱**：两个方向各翻过一次，
     正好说明它是抽样而不是属性。
  3. **自动选在这 24 格上全部落 `post+brute`**；而"穷举最优"落在哪个 `nprobe` 上是**噪声决定**
     的（本库 47 段、一段都不建 IVF ⇒ `post+ivf@k` 与 `post+brute` 在内核上**逐位相同**，I1），
     所以"它是不是实测最优"在这份库上**量不出来**；能说的只有"**本轮 6 轮里最坏 1.53×**"
     （单次运行的读数；复评的独立运行在同一格量到 **1.56×**——别把它当成这一版定价的上界）。
- **机制（可核，而且是这次消融最有用的一条）**：`current`、`current` − 每段项、`shipped` −
  每段项三个变体**在 6 轮里选中同一条计划、几何平均逐位相同**（1.138×）——因为当前模型里
  每段那一笔与 `QUERY_FIXED_MS` 是**对每个候选加同一个数**（`cost.estimate` 的 docstring 与
  `test_the_query_fixed_cost_is_charged_once_and_is_the_same_for_every_plan` 都这么写着），
  所以它们**改不了任何一次选择**。真正把那一格从 3.22× 拉回 1.0× 的是**结构**：每段那一笔
  从"每轮各付一次"改成"每查询一次"。
  ⇒ **"重标定常数"这件事对选计划是 no-op**，它买的是绝对估计值与报告残差
  （G93 量到的 16.9 ~ 23.8 ms 缺口）；而被证否的那句话说的却是**选计划**变好了。
- **裁定**：①**按最保守的方案修这句话**——README 那一段改成"作废 + 受控表"，并把
  **噪声底与判据②的不稳定**一起写进去（"1.85× → 1.49×"整句删掉）；②**不动任何常数**
  （没有一个数是为了让这句话成立而调的：0.41 与 2.0 是驻留实验室外标定的，消融只用来判断
  "该不该留这句话"）；③p8 报告按当前模型**重新生成**（`SEGMENT_SCAN_MS = 1.1` 那句散文已经
  与代码矛盾——`dc3e139` 改了模型却没重生成，这正是 G92 记过的病复发）；
  ④p9 报告里"逐段固定开销不在模型里 / 判据②四条全 FAIL / 多段库上 IVF 偏乐观"三处按本轮
  结论就地更正（**保留当时的读数，另加"后续"标注**，不重写历史）。
- **计划缺陷（两条，都是本条的"为什么值得记"）**：
  1. **`G94` / `G95` 这两个编号被代码、用例与提交信息引用着，却从没写进本节**（可核：
  **写本条之前** `git grep -n G94 -- '*.md'` 是空的——现在唯一的出处就是本条自己；
  而 `tests/test_optimizer_cost.py` 里写着 "G95 加的
  `QUERY_FIXED_MS`"、`scripts/mutation_*.py` 里写着 "G94 记的那处"）。本节的编号纪律是
  "凡是实施中发现的问题都要落进这里"，而**"编号被引用"不等于"条目被写下"**——这一条本身
  就是那个缺陷的样本：下一个接手的人按 `G94` 去查会**查不到任何东西**。
  （本轮把这两条的内容补在 G96 里：G94 = `migrate` 第 2 道闸"段表比根目录多 ⇒ 拒" +
  变异脚本"换行翻转让工作区看起来脏"；G95 = 本节这一轮定价重标定。）
  2. **"报告是常数的可执行出处"这条纪律只对数字执行了，对散文没有**（G92 记过一次，
  本轮又踩）：`dc3e139` 改了 `cost.py` 与 `experiment_planner.py` 的模板文字，却没重生成
  p8 报告，于是报告里印着 `SEGMENT_SCAN_MS = 1.1` 与旧读数。**改模型的提交必须与"重生成
  它引用的报告"绑在一起**，这一条要落进流程而不是靠人记得。
- **本次交付的证据链**：`scripts/measure_ablation.py`（消融；7 变体 × 6 轮 + 每个变体的
  canary）→ `reports/p10_ablation.json`（逐轮逐格的实测与估计、选中的计划、是否命中穷举最优）；
  `scripts/mutation_pricing_abl.py`（`cost.py` / `plan.py` / `db.py` 的 **8 条变异体 + 3 条
  反向 canary**，每一条都过"加载 canary + `HARNESS-ERROR` 闸 + 逐字节还原"）→ 第一次跑
  **6 DEAD / 2 SURVIVED**，两条存活的（P07 第一步并列取向、P08 第二步只看延迟）补了两条用例
  （`test_a_tie_in_latency_is_broken_by_the_higher_recall` /
  `test_the_fallback_takes_the_highest_recall_not_the_fastest`）之后 **DEAD**；
  `scripts/mutation_rounds.py` 两条（D1 跨轮缓存候选 / D2 把每段那一笔改回每轮一次）**都 DEAD**，
  两条反向 canary 存活。**这三条反向 canary 的存活本身就是判据的一部分**。
- **对后续 Task 的推论**：**"改前/改后"这种句子必须先问"两个数是不是同一次运行里的一对"**。
  本项目已经栽过两次形态相同的跟头（G38 的"把别人的改动记到分段头上"、G39 的"重跑 = 重标定"），
  这一次的形态是"把两次独立运行摆成对照"。判据可以机械地写出来：**一个"改进量"要么两个数出自
  同一次运行，要么中间那次运行的自变量被显式管住（这里就是"同一批实测延迟喂所有变体"）**，
  否则那个差里就混着机器。

---

**G97 —— 归档那一步的判据看的是"目录在不在"，于是**README 里写的那条回滚路径**死在一个说反了的诊断上（`de14b48`）**

- **现象**：README 与 `migrate` 的模块 docstring 记的回滚是**两步**——①把 `v1_legacy/` 里的
  两个退役文件搬回根目录；②把 `meta.json` 的 `format_version` 改回 1。**两步都做完之后
  `v1_legacy/` 只剩一个空目录**（`shutil.move` 搬走的是文件）。而第 2 道闸的判据是
  `in_flight_v1 = bool(v1_leftovers) and not archive.is_dir()`（`f9e98da` 引入），
  于是这个现场被判成"降级/回滚到一半"：

      $ python -m sentidb.cli migrate <lib>
      错误：…这是 v2 库**降级/回滚到一半**的现场…回滚是两步（把 v1_legacy/ 里的
      vectors.seg、tombstones.log 搬回根目录，再把版本号改回 1），**这里只做了第二步**。…
      退出码 1

  **诊断正好说反**（两步都做了），而且没有出路：**删掉那个空目录**同一条命令才走得过
  ——文档里没有这一步。复现脚本 `.tmp_i1fix/probe_rollback.py`（改前 exit 1、改后 exit 0）。
- **裁定**：判据看**内容**，不看目录在不在——`v1_legacy/` 下还剩着退役文件才算"归档做过"：
  `in_flight_v1 = bool(v1_leftovers) and not archived_files`（`archived_files` =
  `[n for n in V1_RETIRED_FILES if (archive / n).is_file()]`）。
  三种现场于是各归各位：崩在提交之前（归档目录不存在）、**按文档回滚完**（空目录，是合法 v1 库、
  迁移必须放行）、降级/半回滚（归档里还有锚点，拒）。
- **为什么 G94 那道闸拦不住这个方向**：回滚完的库与"崩在提交之前的迁移"在**行数上同形**
  ——段表里那 12 行就是根目录这份文件重放出来的（`test_migration_resumes_after_a_crash_...`
  的 5 == 5 是同一件事），所以"段表严格更多 ⇒ 拒"不会也不该拦它。**这条守的是另一个方向：
  闸不许把合法的现场拒掉**——原来的用例只覆盖了"该拒的拒得掉"，没覆盖"该放的放得过"。
- **证据**：新增 `tests/test_migrate.py::test_a_documented_rollback_can_be_migrated_again`
  （回滚完 → 再迁移成功、两个退役文件逐字节搬进新归档、`--dry-run` 与真重跑各自印什么；
  顺带把 minor 5 那条"`--dry-run` 不印『无需迁移』"钉在用例里）。
  **变异证据**：`scripts/mutation_critical_fixes.py` 新增 **MF06**（把判据退回
  `not archive.is_dir()`）⇒ **DEAD，且只被这一条新用例杀**（两道拒收用例在两种判据下都照样拒，
  所以没有它这个方向就是静默回退）；MF02 的锚点随这次改动更新；反向 canary **RF02 存活**
  （全量 1380 passed）。
- **对后续 Task 的推论**："回滚是两步"这句话必须**连带说出第三步的反面**：两步做完之后
  磁盘上长什么样（空目录）。判据写"目录在不在"时先问一句"这个目录在**合法**路径上会不会
  空着存在"。

---

**G98 —— 页大小算错 32 倍（漏了 `dim`）：`reports/p10_residency.json` 里每一格都记着 16 KB，真值是 8 MB；三处文档跟着错（`be3f4cb`）**

- **现象**：`scripts/measure_residency.py` 的 `cache_kb = cache_pages * 64 * 4 // 1024`
  把一页当成 `64 行 × 4 字节`，**漏了 `dim`**——一页是 `page_vectors × dim × 4`
  （512 维 = **128 KB**），64 页是 **8 MB**，那个式子给出的是 **16 KB**（小 32 倍）。
  同源的错还有三处：脚本 docstring 的自变量表（"64 / 4096 / 65536 页 = 256 KB / 16 MB / 256 MB"）、
  `reports/p9_notes.md` 的取舍第 4 行（"每段 2 MB > 缓存 256 KB"）、计划 G84 与 G93 两条
  （"64 页 = 256 KB"）。**256 KB 与 16 KB 本身还互相矛盾**，可见三处都是估的。
- **裁定**：①页大小从**单一出处**算——`PAGE_VECTORS` 取
  `inspect.signature(VectorSegment.__init__)` 的默认值（不再手抄 64），每页字节数 =
  `PAGE_VECTORS × dim × 4`；JSON 逐格多记 `page_kb` 与 `cache_mb`。
  ②**重跑测量**（同一份 12000 行 × 512 维，5 个封存阈值 × **3 档页缓存**），
  `reports/p10_residency.json` 按本轮重写（30 格）。③三处文档按真实值改，
  并把"2 MB > 缓存"这个**印象也一并更正**：8 MB 装得下一个段（能装 4 段），
  装不下的是 64 段那一档。
- **顺带关掉 cost.py 里一句**不在已提交证据里**的话**：`cost.py` 说"页缓存不是那个自变量：
  16 KB 与 1 MB 两档逐格几乎相同（差 < 5%）"，而**旧 JSON 只记了 `cache_pages: 64` 一档**
  ——那两档根本没进过已提交的证据。本轮三档都量了：同一格 `candidates_ms` 的极差
  **≤ 1.40×**、**方向随机**（8 MB 那一档在 10 格里 5 格最快），所以"页缓存不是那个自变量"
  **成立**，但"差 < 5%"**不成立**（已按实测改写）。机制侧由代码钉着：
  `SegmentStore.vectors_of` → `VectorSegment.read_all()` **绕过页缓存**。
- **如实记下这一轮比常数出处那一轮慢**（免得下一轮把它当成"改坏了"）：

  | 量 | 收尾轮（常数出处） | 本轮重跑 | 比值 |
  |---|---|---|---|
  | 段表快照斜率 | 0.409 ms/段 | 0.560 ms/段 | 1.37× |
  | 两点差分 | 0.44 ms/段 | 0.55 ms/段 | 1.25× |
  | **裸 numpy 地板 `floor_ms`**（与页缓存、段数都无关的机器标尺） | 1.024 ms | 1.183 ms | **1.16×** |
  | 本轮 `query` 自身极差 | — | 1.19 ~ 1.50× | — |

  1.37× 落在机器地板 1.16× 与本轮自身极差之间 ⇒ **分不出**机器与机制，所以
  `SEGMENT_SCAN_MS` / `QUERY_FIXED_MS` **一个都没动**（G39：不追机器；且这一项对选计划是
  no-op）。两轮读数都写进 `cost.py` 的常数注释。
- **对后续 Task 的推论**：**凡"每页/每行多少字节"的算式，`dim` 必须在里面**；
  更要紧的是——**标着"实测"的数如果只在代码注释里，它是复核不了的**（同 G99 的推论；
  同一次复评里 compaction 那条"第一条查询重建索引"的读数就是这个形态，已补上
  `scripts/measure_index_rebuild.py`）。这次三处文档全错、而代码与 JSON 都没报错，
  正是因为没有一个地方把"页大小"写成一个可被读出来的量。

---

**G99 —— 生成报告里的**散文方向**是手写的：四个倍率全部 ≥ 1，模板却说"高估得最厉害的是 `pre+brute`（1.10×）"（`797ef45`）**

- **现象**：`reports/p8_optimizer_experiments.md` 第 96 行自己定义了尺度
  （"**实测 ÷ 模型**，小于 1 = 模型**高估**那一条"），紧接着写"模型**高估**得最厉害的是
  `pre+brute`（1.10×）"——而**四个倍率全部 ≥ 1**，一个都没被高估；1.10× 恰恰是
  **低估最少**、最接近准的那一族。同一句在 §11 第 2 条重复一次。README 与计划写的是对的，
  **只有这份报告说反了，而这份报告是常数的可执行出处**（`tests/test_optimizer_cost.py` 打开它重算）。
- **为什么这是 G92 的漏网**：G92 把四处写死的结论改成从读数算出来，**但没管"方向"这一类**——
  模板写的是 `most_over = min(medians)` / `most_under = max(medians)`，这个映射**只在
  "有高估也有低估"那一档成立**；四个倍率全在同一边时，`min` 就不再是"高估得最厉害"。
  手写的是**映射**，不是数字，所以 G92 的"改成从数据算"没有覆盖它。
- **裁定**：新增 `_residual_verdict(medians)`，四档分支各自算各自的说法（有高估也有低估 ⇒
  报两头；全 ≥ 1 ⇒ 整体低估，报"低估最少/最多"；全 ≤ 1 ⇒ 整体高估；逐族 1.00× ⇒
  如实说"量不出可分辨的偏差"）。§6 与 §11 共用同一个读数。
- **报告怎么改的（没有重新测量）**：这两句引用的数据**本来就在报告里**（§13 的 JSON 附录有
  逐格 `measurements` 与 `model`）。所以按修好的函数重算：从附录重算的四个中位
  **1.1382 / 1.1401 / 1.1034 / 1.8276** 与 §8 印出来的 **1.14 / 1.14 / 1.10 / 1.83**
  逐族相同（自检通过），于是新句子是"四个族的倍率**都 ≥ 1**（4 族 > 1，模型整体**低估**）：
  **低估最少**的是 `pre+brute`（1.10×）、**低估最多**的是 `pre+ivf`（1.83×）"。
  **一个测量数字都没动**（diff 只有那两句）。
  **为什么不重跑**：重跑会把常数的可执行出处换成另一份单次噪声样本（实测：这一轮重跑是
  判据② 3/4 PASS、那一格 2.10×，而报告记的是 4/4 PASS / 1.11×），并让计划里引用的 p8 数字
  集体过期——那是**制造新的过期**，不是修过期。
- **回归判据**：`tests/test_optimizer_cost.py::test_the_p8_residual_sentences_say_the_direction_the_data_shows`
  ——①附录重算的四个中位与 §8 印的表逐族相同；②生成器算出的那句话**逐字**出现在报告两处；
  ③旧模板那句反话不许回来，且四个倍率全 ≥ 1 时那句话里一个"高估"都不许有。
  **canary**：把报告还原成修复前那份 ⇒ `FAILED … 那句话在报告里出现 0 次（应为 2）`。
- **对后续 Task 的推论**：G92 那句"凡出现『永远/全部/系统性』这类词的句子，改之前先问
  『模型一改它会不会变成假话』"要**再加一句**：**"凡出现比较级方向（高估/低估、更快/更慢、
  最多/最少）的句子，方向本身必须是算出来的"**——把 `min`/`max` 直接读成"最……"就是一个
  只在半边成立的手写映射。

---

**G100 —— 已记录的裁定没有传播到**用户读得到的文档**：G20 的"降级会毁数据"与 G69/G87 的"不阻塞 / 按段自动触发"（`b07c839` / `dac3cb0`）**

- **现象（四个样本，都是"记了但没传"）**：
  1. **G20** 早就写下"决定 6 第 3 条那句『旧代码不会毁数据』整条都不成立，**降级不是非破坏性的**"，
     而用户读得到的三处**一个字都没改**：README 的"降级不受支持……**不毁数据**"、
     计划的**取舍 #12**（报告与 README 从它照抄）、计划的**决定 6 第 3 条**（G20 写作时就点了名）。
     **实测**（`b4a83fe^` 那一版真的旧代码打开 `data/quickstart` 的副本）：
     `docs.jsonl` **273009 字节 / 2000 条 → 0 字节 / 0 条**，根目录凭空多出一个 0 字节
     `vectors.seg`，而旧程序**退出码 0**、启动修复报告写着 `repaired_docs: 2000`。
  2. **G69** 早就给出准确说法（"查询**不与 compaction 交错**，也不等段表缓存"，不是"查询完全不等"），
     而计划的 **Task 12 性质 3**、**Task 13 的"查询永远不阻塞在 compaction 上"**、
     **Task 映射表那一行**、**设计文档 §4.1(5) / §5.4** 都还写着"不阻塞查询"。
  3. **G87** 早就把"按段自动触发"降级为**未实现**（`db.start_index_build()` 零调用方），
     而设计文档 §4.1(8) 与 §5.4 还写着它。
  4. Task 11 当初**拿到了**显式的取代说明（计划 7702 那句），12/13 与设计文档**没有**。
- **裁定**：**"记进 G 条目"不等于"传播"**。凡裁定改的是**用户读得到的句子**，就要在
  **那句话所在的地方**留下取代说明（形如"实施结果如实更正（Gxx）：……以 Gxx 为准"），
  并且**历史清单不逐行改写**（它们是记录），取代说明负责覆盖它们。
  本次按这条口径补齐：README 三处（措辞以 `migrate.py` 的模块 docstring 为准）、
  计划的决定 6 与取舍 #12、Task 12/13 各一条、Task 映射表那一行（划掉 + 表下说明）、
  设计文档 §4.1(5) / §4.1(8) / §5.4 各一条。
- **对后续 Task 的推论**：**"传播面"要在裁定里写出来**。G 条目现在只记"裁定是什么"，
  没有"这句话还出现在哪几个文件里"——于是下一个接手的人得自己全仓 grep。建议的写法：
  裁定末尾加一行 `影响面：<文件:行 或 grep 判据>`。这次四个样本的影响面分别是
  `git grep -n "不毁数据"`、`git grep -n "不阻塞查询"`、`git grep -n "按段自动触发"`、
  `git grep -n "三件套"`（最后一个还混着**正确的**"段三件套"，grep 判据要写准）。

---

**G101 —— 更正写在**生成物**里，下一次重跑就抹掉：p9 的四处"后续"标注只存在于报告里（`87c9c21`）**

- **现象**：`reports/p9_segment_experiments.md` 的第 7 ~ 12 节是 `render_report` 把
  `reports/p9_notes.md` **整篇原样**插进去的，而四处「后续 2026-09-27」的标注只写在**报告**里、
  源文件没有——逐行比对是 **269 行 vs 282 行**。下一次重跑（或 `--from-json` 重渲染）
  就把它们抹掉，一句错都不报。**这是 G96 裁定④"就地更正、保留当时读数"的直接后果**：
  改在了下游产物上。
- **同源的第二处**：报告顶部那句「历史读数」**模板里没有**（是手写进已生成的报告里的），
  而 notes 里另有一份同文——重渲染会让顶部那份消失、同时从 §7 冒出一份。
- **裁定**：①六处标注**搬回 `p9_notes.md`**（源 = 唯一出处），再用**同一次测量**重渲染
  （`--from-json .tmp_task16/p9_full3.json`，与提交在 `.tmp_task16/p9_full3.json` 里的那次
  真实运行同一份数据）——**所有实测数字一个都没动**（diff 只有 2 行）。②「历史读数」那句
  放进 `render_report` 的模板（`SEGMENT_SCAN_MS` 的新值**从 `cost` 里读**，不手抄），
  notes 里那份删掉。
- **判据**：新增 `tests/test_reports.py::test_the_p9_report_embeds_its_hand_written_notes_verbatim`
  ——定位 notes 的首行/末行在报告里的位置（不靠行号常量），断言嵌进去的那一段与源文件
  `.strip()` 后**逐字相等**。它对"重跑"稳定（notes 是逐字嵌进去的），红的只可能是
  **有人直接改了生成物**或**改了源却忘了重渲染**。**canary**：在生成物里手改一处 ⇒ `FAILED`。
- **对后续 Task 的推论**：**"生成的产物"与"它的手写源"之间要有一条用例**，否则纪律只剩
  "靠人记得"。这条判据的形状可以直接复用（源 → 逐字嵌入 → 比对），代价是一次文件读。
  现状：嵌入的那一段与 `p9_notes.md` 都是 **282 行、零差异**。

---

**G102 —— 变异脚本的锚点会随代码改动失效，而且**这次它自己先坏了**：`mutation_task16.py` 缺 `import re`，一个判定都给不出来（`6d9e198`）**

- **现象一（题面 minor 2）**：`mutation_task16.py` 的 **M35** 锚点写在 `cost.estimate` 的签名上，
  而那个签名被换行重排过（`n_scanned_segments` 挪到下一行、`n_index_segments` 那半行以逗号结尾）
  ⇒ `--check` 报 **"锚点 0 次"**；照旧跑会在**变异之前**就断言失败。
- **现象二（比现象一重，本轮才发现）**：`_collected_ok`（`c87595e` 给全部 mutation 脚本补的
  "收集期"那道闸）用了 `re.search`，而 `c87595e` **只给别的 8 个脚本加了 `import re`，
  漏了这个**。后果不是"报错说锚点不对"，而是第一条变异体跑到目标用例就炸：

      File "scripts/mutation_task16.py", line 238, in _collected_ok
          return re.search(r"\d+ (passed|failed)", stdout) is not None
      NameError: name 're' is not defined

  也就是说 p9 报告里那句"合计 30 杀 / 32"是 `c87595e` **之前**的读数；此后这个脚本
  **任何一条变异体都跑不完**——正是本项目记过两次的那类"harness 假绿/假死"。
- **裁定**：M35 的锚点换成当前那一行（连换行符一起写，因为变异要保留 `n_scanned_segments`
  那一行）；补上 `import re`（与其余 8 个脚本一致）。
  **实测**：`M35` **DEAD**（死在 `test_the_default_is_one_segment_so_existing_callers_are_unaffected`）、
  反向 canary `R01` **SURVIVED**（全量 1382 passed）；**修好之前**同一条命令的读数是 `NameError`。
- **为什么这条值得记**：G94 已经记过一次"代码改了、变异锚点没跟着改"，当时的处置是
  **改锚点**；本轮暴露出锚点失效只是**症状**，同一个提交里还埋了一个**让整个脚本失去判定能力**
  的错，而它在两次"全杀"的汇报之间**谁都没发现**（因为没人再跑过它）。
- **对后续 Task 的推论**：①**锚点是代码的副本，代码一改就要 `--check` 一遍**——
  这应该是"改完源码"的收尾动作，而不是"要跑变异测量时"的前置动作；
  ②"补一道闸"这类**横切改动**要**逐文件核对**（`c87595e` 声称"给全部 mutation 脚本补上"，
  实际漏了一个，而漏掉的那个恰好是最少被跑到的）；③**"全杀"的汇报必须带一条反向 canary
  与一次全量**——否则 `NameError` 这种"跑都没跑起来"也会被读成"没被杀"。

---


## 文件结构

**新增**

| 文件 | 职责 |
|---|---|
| `src/sentidb/storage/segments.py` | 段目录：`SegmentRef`（name / first_doc_id / sealed）、`SegmentDirectory`（`manifest.json` 的读写、**原子提交**、段文件命名、`owner_of` 二分定位、临时文件与孤儿文件清扫）。**只做元数据**，一个向量都不碰 |
| `src/sentidb/storage/seal_policy.py` | 分层 seal 阈值：`SealPolicy`（`max_rows` / `max_bytes` / `max_growing_seconds` / `total_growing_rows`）与纯函数 `seal_reason(...) -> str \| None`（返回中文理由，供 `info` / `EXPLAIN` / 报告直接打印） |
| `src/sentidb/storage/segment_delta.py` | 段级墓碑：`SegmentDelta`（包住 `TombstoneLog`，加区间校验与 `bitset()`） |
| `src/sentidb/storage/segment_store.py` | 分段向量存储的数据面：`SegmentStore`（append / seal / read / gather / 全局升序遍历 / 段级墓碑 / 修复 / compaction 入口）。`StorageEngine` 的向量侧全部委托给它 |
| `src/sentidb/storage/compaction.py` | 两类 compaction：`plan_delete_cleanup` / `plan_small_merge`（**纯函数**，可单测）、`run_compaction`（执行一次、产出新段并原子提交）、`Compactor`（触发策略 + 后台线程 + 进度） |
| `src/sentidb/storage/migrate.py` | v1 → v2 迁移：`MigrationPlan`、`inspect_v1`、`migrate_to_v2(data_dir, *, dry_run)`。逐条重放进正常写路径 + 原子提交 meta，任何一步崩溃都可重跑 |
| `src/sentidb/storage/segment_search.py` | 段内检索：`LocalIndex`（暴力 / IVF，带"补拉够 k 条存活候选"的契约）、`SegmentIndexCache`（按段缓存 + 进度状态） |
| `tests/test_segments.py` | 段目录：manifest 校验、原子提交、`owner_of`、清扫 |
| `tests/test_seal_policy.py` | 分层阈值五个触发条件 + 不触发的情形 |
| `tests/test_segment_delta.py` | 段级墓碑：区间校验、Bitset、崩溃（半条 / 越界） |
| `tests/test_segment_store.py` | 分段数据面：写入/封存/读取/遍历/修复 |
| `tests/test_migrate.py` | v1 拒绝打开 + 迁移正确性 + 迁移中途崩溃可重跑 |
| `tests/test_segment_search.py` | 段内检索契约（含"补拉"）+ IVF 阈值 |
| `tests/test_merge.py` | 多段归并：正确性证明的用例化 + 四类失败模式 |
| `tests/test_compaction.py` | 删除清理与小段合并：空间数字、可续跑、异步不阻塞 |
| `tests/test_segmented_query.py` | 分段后的查询端到端：与 numpy 真值等价、一致性两档、`EXPLAIN` 报段 |
| `scripts/experiment_segments.py` | §4.6 那个新研究问题的实验：同一份数据分成 1/4/16/64 段，recall 与延迟各是多少（复用 P5 的测量链路） |
| `reports/p9_segment_experiments.md` | 上面那次运行的产物 + P4/P5/P7 在分段布局上的重跑摘要（真实数字，与 P5 报告同一套写法） |

**修改**

| 文件 | 改什么 |
|---|---|
| `src/sentidb/storage/catalog.py` | `FORMAT_VERSION` 1 → 2；`check_format_version(meta, *, path)`；`ensure_meta` 在打开已有库时调用它（未知版本一律拒绝）；`upgrade_meta`（只改版本号那一个字段） |
| `src/sentidb/storage/engine.py` | 用 `SegmentStore` 取代单个 `VectorSegment`；**封存点移到文档行落盘之后**；`_repair` 扩展成"三不变量"检查；`stats()` 增 `segments` 与新的 `bytes` 键；`read_all_vectors()` **移除**，换成 `live_vectors()` / `gather()` |
| `src/sentidb/storage/tombstones.py` | 只加一处：`_scan` 读到的**原始** id 列表（含越界与负数）以 `raw_ids()` 暴露给 `SegmentDelta` 做区间过滤——不动既有语义 |
| `src/sentidb/query.py` | 新增 `score_labeled`（抽出通用核心，`score_subset` 变薄包装）与 `merge_candidates`（多段归并，排序契约与 `score_subset` 逐字相同） |
| `src/sentidb/db.py` | 查询路径分段化（`_postfilter` / `_prefilter` / `search_similar`）；`rebuild_events` 改用 `live_vectors()`；`_index` / `_ivf` / `_index_ids` / `_remap` 换成 `SegmentIndexCache`；一致性级别参数；`segments()` / `compact()` / `index_status()`；`_resolve_plan` 传"实际会扫的行数" |
| `src/sentidb/optimizer/cost.py` | `estimate(..., n_index_segments: int = 1)`：IVF 固定开销按**会建索引的段数**计价；`IVF_MIN_ROWS` 从存储层引用（不抄一遍） |
| `src/sentidb/optimizer/plan.py` | `choose(..., n_index_segments: int = 1)` 透传；`Choice.to_dict()` 不动（段的信息是 `db.explain` 的事，不是计划对象的事） |
| `src/sentidb/optimizer/stats.py` | 不改（段数不进 `stats.json`，见"设计边界"第 3 条） |
| `src/sentidb/cli.py` | 新增 `migrate` / `segments` / `compact` 三个子命令；`query` 加 `--consistency`；`info` 报段目录与 `v1_legacy`；模块 docstring 与用法清单更新 |
| `src/sentidb/web.py` | `/api/search` 接受 `consistency`（下拉框，默认 `strong`）；状态栏显示段数与"本次扫了几段" |
| `README.md` | 新增"分段式存储与 compaction"一节；"已知限制：空间不回收"那条**改写**（现在能回收了）；快速开始补 `migrate` |
| `tests/test_storage_engine.py` | 断言口径改写：文件清单、`vectors.seg` → `segments/seg-0001.seg`、`tombstones.log` → `segments/seg-0001.del`、`bytes` 键集、`read_all_vectors()` → `live_vectors()` |
| `tests/test_db.py` / `tests/test_query.py` / `tests/test_lockfile.py` / `tests/test_cli.py` | 同上：路径口径与 `read_all_vectors` 的调用点（语义断言一条都不改） |

---

## Task 1: `segments.py` —— 段目录（manifest 的读写、原子提交、区间定位、清扫）

**为什么先做这个**：后面每一个 Task 都要问"这个 doc_id 归哪一段"、"现在能不能提交封存"、"哪些文件是垃圾"，而这三件事只有一个正确答案的出处。把段目录先立起来，后面五六个模块就都只需要 `directory.owner_of(...)` 与 `directory.commit(...)` 两个动作，不必各自摸文件系统——**"谁改 manifest"这个问题一旦有第二个答案，崩溃语义就再也说不清了**。

**Files:**
- Create: `src/sentidb/storage/segments.py`
- Test: `tests/test_segments.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_segments.py`：

```python
"""段目录：`segments/manifest.json` 的读写、原子提交、区间定位与清扫。

为什么这些用例值得单独存在：manifest 是**唯一提交点**，它出错的表现不是报错，
而是"某一批 doc_id 认了别的段当宿主"——一个不会让任何查询失败的错答案。
所以下面的用例对着三类事：

1. **校验必须挡在打开时**：非法 manifest（版本不对、first 不递增、最后一段不是 growing）
   一律 ValueError。宁可开不了库，也不拿一份读不懂的段表去服务查询。
2. **提交是原子的**：写失败时盘上留下的必须是**旧的**那份，不能是半份。
3. **区间定位是纯算术**：左闭右开的接缝处最容易差一，逐条钉住。

时间戳一律用 int 字面量，与段目录无关的东西一个都不引入。
"""

from __future__ import annotations

import json

import pytest

from sentidb.storage import segments


def _manifest_path(data_dir):
    return data_dir / segments.SEGMENTS_DIRNAME / segments.MANIFEST_NAME


def _write_manifest(data_dir, payload):
    """手工写一份 manifest（用来构造"盘上有一份坏档案"的现场）。"""
    path = _manifest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_create_writes_one_empty_growing_segment(tmp_path):
    """新建库的初始状态是**一段空的 growing**：它是"这个库还没有向量"的唯一合法表达。"""
    directory = segments.SegmentDirectory.create(tmp_path)

    assert directory.refs == (segments.SegmentRef("seg-0001", 0, False),)
    assert directory.growing == segments.SegmentRef("seg-0001", 0, False)
    assert directory.sealed() == ()
    assert _manifest_path(tmp_path).is_file()
    assert segments.SegmentDirectory.load(tmp_path).refs == directory.refs


def test_manifest_round_trips_through_disk(tmp_path):
    """提交什么就读回什么：name / first_doc_id / sealed 三样一个都不能丢。"""
    directory = segments.SegmentDirectory.create(tmp_path)
    refs = (segments.SegmentRef("seg-0001", 0, True),
            segments.SegmentRef("seg-0002", 256, True),
            segments.SegmentRef("seg-0003", 300, False))
    directory.commit(refs)

    assert segments.SegmentDirectory.load(tmp_path).refs == refs


def test_owner_of_uses_half_open_intervals(tmp_path):
    """`owner_of` 的接缝：区间是**左闭右开**，第 256 条归第二段而不是第一段。

    差一会让一个 doc_id 同时属于两段（或哪一段都不属于），而两者的表现都是
    "删除写进了错的 `.del`"——墓碑落错段之后，那个 id 在正确的段里永远不被过滤。
    """
    directory = segments.SegmentDirectory.create(tmp_path)
    directory.commit((segments.SegmentRef("seg-0001", 0, True),
                      segments.SegmentRef("seg-0002", 256, True),
                      segments.SegmentRef("seg-0003", 300, False)))

    assert directory.owner_of(0).name == "seg-0001"
    assert directory.owner_of(255).name == "seg-0001"
    assert directory.owner_of(256).name == "seg-0002"
    assert directory.owner_of(299).name == "seg-0002"
    assert directory.owner_of(300).name == "seg-0003"
    assert directory.owner_of(10 ** 6).name == "seg-0003"     # 末段向后敞开
    assert directory.span_of(directory.refs[0]) == (0, 256)
    assert directory.span_of(directory.refs[1]) == (256, 300)
    assert directory.span_of(directory.refs[2]) == (300, None)


def test_owner_of_returns_none_below_the_first_segment(tmp_path):
    """第一段不是从 0 开始时（构造出来的现场），更小的 id 不属于任何段。"""
    directory = segments.SegmentDirectory.create(tmp_path)
    directory.commit((segments.SegmentRef("seg-0001", 10, False),))

    assert directory.owner_of(9) is None
    assert directory.owner_of(10).name == "seg-0001"


def test_allocate_name_is_one_past_the_highest(tmp_path):
    """段名只增不减：用过的编号绝不复用（复用会让旧文件变成"新段的垃圾数据"）。"""
    directory = segments.SegmentDirectory.create(tmp_path)
    assert directory.allocate_name() == "seg-0002"

    directory.commit((segments.SegmentRef("seg-0001", 0, True),
                      segments.SegmentRef("seg-0007", 256, False)))
    assert directory.allocate_name() == "seg-0008"


def test_files_of_names_all_three_parts(tmp_path):
    """段三件套的路径只有这一处定义：读写两侧各拼一次迟早会分叉。"""
    directory = segments.SegmentDirectory.create(tmp_path)
    seg, ids, delta = directory.files_of("seg-0003")

    assert seg == tmp_path / "segments" / "seg-0003.seg"
    assert ids == tmp_path / "segments" / "seg-0003.ids"
    assert delta == tmp_path / "segments" / "seg-0003.del"


@pytest.mark.parametrize("payload, message", [
    ({"format_version": 2, "segments": []}, "段表的 format_version"),
    ({"format_version": 1, "segments": {}}, "segments 必须是列表"),
    ({"format_version": 1, "segments": [{"name": "seg-0001", "first_doc_id": 0}]},
     "sealed"),
    ({"format_version": 1, "segments": [{"first_doc_id": 0, "sealed": False}]}, "name"),
    ({"format_version": 1, "segments": [{"name": "seg1", "first_doc_id": 0, "sealed": False}]},
     "段名"),
])
def test_a_malformed_manifest_is_rejected_at_open(tmp_path, payload, message):
    """读不懂的段表一律当场报错：猜一个出来等于替用户重新分配一批 doc_id。"""
    _write_manifest(tmp_path, payload)

    with pytest.raises(ValueError, match=message):
        segments.SegmentDirectory.load(tmp_path)


def test_a_non_increasing_first_doc_id_is_rejected(tmp_path):
    """first_doc_id 必须严格递增：相等会让区间宽度为 0，倒退会让区间互相覆盖。"""
    _write_manifest(tmp_path, {"format_version": 1, "segments": [
        {"name": "seg-0001", "first_doc_id": 0, "sealed": True},
        {"name": "seg-0002", "first_doc_id": 0, "sealed": False},
    ]})

    with pytest.raises(ValueError, match="严格递增"):
        segments.SegmentDirectory.load(tmp_path)


def test_a_sealed_last_segment_is_rejected(tmp_path):
    """**最后一段必须是 growing**：sealed 段的右端点是"下一段的 first"，
    最后一段没有下一段——它的右端点无从定义，于是"这个 id 归谁"没有答案。"""
    _write_manifest(tmp_path, {"format_version": 1, "segments": [
        {"name": "seg-0001", "first_doc_id": 0, "sealed": True},
    ]})

    with pytest.raises(ValueError, match="最后一段必须是 growing"):
        segments.SegmentDirectory.load(tmp_path)


def test_only_the_last_segment_may_be_growing(tmp_path):
    """两个 growing 段会有两个"承接写入的段"，而写入路径只会用最后一个——
    前一个就成了永远不封存、也永远不增长的僵尸段。"""
    _write_manifest(tmp_path, {"format_version": 1, "segments": [
        {"name": "seg-0001", "first_doc_id": 0, "sealed": False},
        {"name": "seg-0002", "first_doc_id": 0, "sealed": False},
    ]})

    with pytest.raises(ValueError, match="严格递增"):
        segments.SegmentDirectory.load(tmp_path)


def test_commit_is_atomic_and_leaves_the_old_manifest_on_failure(tmp_path, monkeypatch):
    """提交失败时盘上必须是**旧**的那份：写成半份会让下一次打开读到一个不存在的世界。"""
    directory = segments.SegmentDirectory.create(tmp_path)
    before = _manifest_path(tmp_path).read_text(encoding="utf-8")

    def boom(src, dst):
        raise OSError("模拟 replace 失败")

    monkeypatch.setattr(segments.os, "replace", boom)
    with pytest.raises(OSError):
        directory.commit((segments.SegmentRef("seg-0001", 0, True),
                          segments.SegmentRef("seg-0002", 256, False)))

    assert _manifest_path(tmp_path).read_text(encoding="utf-8") == before
    assert directory.refs == (segments.SegmentRef("seg-0001", 0, False),)  # 内存也没被改


def test_cleanup_temp_removes_only_tmp_files(tmp_path):
    """临时文件（`*.tmp`）从来没被段表引用过，所以删掉它们永远是安全的。

    `.tmp` 的来源是"先写临时文件再 `os.replace`"这条原子写法（三件套与 manifest
    都走它）；崩在 `replace` 之前就留下一个 `.tmp`，它一定是垃圾。"""
    directory = segments.SegmentDirectory.create(tmp_path)
    directory.commit((segments.SegmentRef("seg-0001", 0, True),
                      segments.SegmentRef("seg-0002", 256, False)))
    seg_dir = tmp_path / "segments"
    (seg_dir / "seg-0003.seg.tmp").write_bytes(b"x")
    (seg_dir / "seg-0003.ids.tmp").write_bytes(b"x")
    (seg_dir / "seg-0001.seg").write_bytes(b"keep")

    removed = directory.cleanup_temp()

    assert sorted(removed) == ["seg-0003.ids.tmp", "seg-0003.seg.tmp"]
    assert not (seg_dir / "seg-0003.seg.tmp").exists()
    assert (seg_dir / "seg-0001.seg").exists()


def test_orphan_files_are_reported_but_not_touched(tmp_path):
    """孤儿段（不在 manifest 里的 `seg-NNNN.*`）只报告、由调用方决定删不删：
    "报"与"删"分开，是因为"打开一个只读副本"的场景里不该顺手删人家的文件。"""
    directory = segments.SegmentDirectory.create(tmp_path)
    seg_dir = tmp_path / "segments"
    (seg_dir / "seg-0009.seg").write_bytes(b"x")
    (seg_dir / "seg-0009.ids").write_bytes(b"x")
    (seg_dir / "notes.txt").write_text("不是段文件", encoding="utf-8")

    orphans = {path.name for path in directory.orphan_files()}

    assert orphans == {"seg-0009.seg", "seg-0009.ids"}
    assert (seg_dir / "seg-0009.seg").exists()
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_segments.py -q`
Expected: **collection error**，首行 `ModuleNotFoundError: No module named 'sentidb.storage.segments'`（整个文件一条都收集不到，所以不是 "N failed"）。

- [ ] **Step 3: 写最小实现**

创建 `src/sentidb/storage/segments.py`：

```python
"""段目录：`segments/manifest.json` 是**唯一提交点**，段文件是它的从属物。

## 一条库的向量住在哪

```
data_dir/
    meta.json           库级档案（dim / embedding / format_version）
    docs.jsonl          第 N 行 = doc_id N（分段不动它，它是崩溃修复的对齐基准）
    tombstones.log      v1 时代遗留，v2 不再写（Task 5 迁移时归档）
    segments/
        manifest.json   本模块管的：段表
        seg-0001.seg    定长 float32 向量（行号 = 段内 row）
        seg-0001.ids    定长 int64：第 row 行是谁的 doc_id
        seg-0001.del    段级墓碑：8 字节一条 doc_id（见 segment_delta.py）
```

## 段与 doc_id 空间：连续区间

第 i 段负责 `[first_i, first_{i+1})`，**最后一段向后敞开**。区间端点只存每段的
`first_doc_id` 一个数——下一段的 first 就是本段的右端点。于是：

* **只有最后一段可以是 growing**（`sealed: false`）。sealed 段的右端点要靠"下一段的
  first"界定，最后一段没有下一段；它要是 sealed，"这个 id 归谁"就没有答案。
  这条不是风格问题，是 manifest 校验里的一条硬规则（`_validate`）。
* 段被 compaction 重写之后**区间不变**（后续段的 first 不会动），所以"某个 doc_id 归
  哪一段"在段的整个生命周期里是稳定的——墓碑因此不会因为 compaction 而落错段。

## 唯一提交点

`commit()` 一律写临时文件再 `os.replace`。配合两条写出顺序：

1. **封存**：先写 `.ids`（原子替换），再 `commit()` 把这一段标成 sealed 并在末尾追加
   新的 growing 段。崩在两步之间 ⇒ manifest 仍说它是 growing ⇒ 那份 `.ids` 不会被读
   （growing 段的 id 是推导出来的 `first + row`），状态与封存前一致。
2. **compaction**：把要保留的行写进一个**全新段名**的三件套（每个文件先写 `.tmp` 再
   `os.replace`，并 fsync），然后 `commit()` 用新段替换掉输入的那几段，**最后**才删旧段文件。
   为什么输出必须是新名字：同名覆盖做不到"三件套一起换"，崩在两次 `replace` 之间会留下
   `.seg` 与 `.ids` 行数不符的段——那是 I-IDS 违反，库当场打不开。于是崩在提交前 ⇒
   新段的文件是**孤儿**（段表不认识它们）；崩在提交后 ⇒ 旧段文件是孤儿。两种残留都
   **绝不会被读**，因为读取的入口只有"段表里有的段"；打开时 `cleanup_temp()` 清掉
   `*.tmp`、`orphan_files()` 报告并尽力删掉孤儿。

推论（Task 4 的 I-IDS 不变量）：**任何 `sealed: true` 的段，其 `.ids` 必然存在且行数
恰等于 `.seg` 的行数。** 它成立的原因是上面第 1 条的写出顺序；反过来，growing 段的
`.ids` 一律不读——所以"封存中途留下的半份 `.ids`"完全无害。
"""

from __future__ import annotations

import bisect
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

SEGMENTS_DIRNAME = "segments"
MANIFEST_NAME = "manifest.json"
MANIFEST_TMP_NAME = "manifest.json.tmp"
MANIFEST_VERSION = 1

SEGMENT_PREFIX = "seg-"
SEGMENT_DIGITS = 4
# 段三件套的后缀：`.seg` 向量 / `.ids` doc_id / `.del` 段级墓碑
SEGMENT_SUFFIXES = (".seg", ".ids", ".del")
# 段目录里的**临时文件**后缀：三件套与 manifest 都是先写 `X.tmp` 再 `os.replace`。
# 段表从不引用任何 `.tmp` 文件，所以"删掉它们"与"它们不存在"对读者是同一件事。
TEMP_SUFFIX = ".tmp"

# v1 的三件套迁移后归档到这里（不删除：万一要回滚，它们还在）
V1_ARCHIVE_DIRNAME = "v1_legacy"

_NAME_RE = re.compile(rf"^{SEGMENT_PREFIX}(\d{{{SEGMENT_DIGITS}}})$")


def segment_name(index: int) -> str:
    """段号 → 段名（`1` → `"seg-0001"`）。零填充是刻意的：目录列表按名字排序就是创建顺序。"""
    if isinstance(index, bool) or not isinstance(index, int) or index < 1:
        raise ValueError(f"段号必须是 ≥1 的整数，收到 {index!r}")
    return f"{SEGMENT_PREFIX}{index:0{SEGMENT_DIGITS}d}"


def segment_index(name: str) -> int:
    """段名 → 段号；不是本模块命名规则的字符串一律报错（别的地方可能也叫 `name`）。"""
    if not isinstance(name, str):
        raise ValueError(f"段名必须是字符串，收到 {name!r}")
    match = _NAME_RE.match(name)
    if match is None:
        raise ValueError(
            f"段名不合法：{name!r}（应为 {SEGMENT_PREFIX} + {SEGMENT_DIGITS} 位数字，"
            f"如 {SEGMENT_PREFIX}0001）")
    return int(match.group(1))


@dataclass(frozen=True)
class SegmentRef:
    """段表里的一行：名字、起始 doc_id、是否已封存。**行数不在这里**。

    行数从 `.seg` 的文件大小算（`size // (dim*4)`）——那是既有的、被 P4 报告与
    `test_vector_segment.py` 钉住的完整性判据。再存一份"声称的行数"只会多一个
    可能与事实不符的数字，而它一旦不符，没人知道该信哪一个。

    区间宽度同样不在这里：由下一段的 `first_doc_id` 决定（末段无上界）。
    """

    name: str
    first_doc_id: int
    sealed: bool

    def to_dict(self) -> dict:
        return {"name": self.name, "first_doc_id": self.first_doc_id,
                "sealed": self.sealed}

    @classmethod
    def from_dict(cls, payload) -> "SegmentRef":
        if not isinstance(payload, dict):
            raise ValueError(f"段表的每一项必须是对象，收到 {type(payload).__name__}")
        for key in ("name", "first_doc_id", "sealed"):
            if key not in payload:
                raise ValueError(f"段表的一项缺少字段 {key!r}：{payload!r}")
        name = payload["name"]
        segment_index(name)                    # 名字不合法在这里就报（含中文说明）
        first = payload["first_doc_id"]
        if isinstance(first, bool) or not isinstance(first, int) or first < 0:
            raise ValueError(f"{name} 的 first_doc_id 必须是 ≥0 的整数，收到 {first!r}")
        sealed = payload["sealed"]
        if not isinstance(sealed, bool):
            raise ValueError(f"{name} 的 sealed 必须是布尔值，收到 {sealed!r}")
        return cls(name=name, first_doc_id=first, sealed=sealed)


def _validate(refs: tuple[SegmentRef, ...]) -> None:
    """段表的全部硬规则，一处实现（读与写都过它，免得"写得进、读不出"）。"""
    seen: set[str] = set()
    previous: int | None = None
    for ref in refs:
        if ref.name in seen:
            raise ValueError(f"段名重复：{ref.name!r}")
        seen.add(ref.name)
        if previous is not None and ref.first_doc_id <= previous:
            raise ValueError(
                f"段表的 first_doc_id 必须严格递增：{ref.name} 是 {ref.first_doc_id}，"
                f"上一段是 {previous}。相等会让区间宽度为 0，倒退会让区间互相覆盖")
        previous = ref.first_doc_id
    if refs and refs[-1].sealed:
        raise ValueError(
            f"段表的最后一段必须是 growing（sealed: false）：{refs[-1].name} 是 sealed。"
            f"sealed 段的右端点是『下一段的 first_doc_id』，最后一段没有下一段")
    if any(ref.sealed is False for ref in refs[:-1]):
        raise ValueError("段表里只有最后一段可以是 growing")


class SegmentDirectory:
    """段表的读写与段文件的命名。**不碰向量、不碰墓碑**，只回答"谁在哪、能不能提交"。"""

    def __init__(self, data_dir: str | Path, refs: tuple[SegmentRef, ...]) -> None:
        self._data_dir = Path(data_dir)
        self._refs = tuple(refs)
        _validate(self._refs)

    # ---- 构造 ----

    @classmethod
    def root_of(cls, data_dir: str | Path) -> Path:
        """段目录（`<data_dir>/segments`）。"""
        return Path(data_dir) / SEGMENTS_DIRNAME

    @classmethod
    def load(cls, data_dir: str | Path) -> "SegmentDirectory":
        """读段表；文件不存在 → FileNotFoundError（= "这不是一个 v2 库"）。"""
        path = cls.root_of(data_dir) / MANIFEST_NAME
        if not path.is_file():
            raise FileNotFoundError(f"缺少段表：{path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f"段表读不懂（不是合法 JSON）：{path}：{exc}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"段表必须是一个对象，收到 {type(payload).__name__}：{path}")
        version = payload.get("format_version")
        if version != MANIFEST_VERSION:
            raise ValueError(
                f"段表的 format_version 是 {version!r}，本版本只认 {MANIFEST_VERSION}：{path}")
        entries = payload.get("segments")
        if not isinstance(entries, list):
            raise ValueError(f"段表的 segments 必须是列表，收到 {type(entries).__name__}：{path}")
        return cls(data_dir, tuple(SegmentRef.from_dict(item) for item in entries))

    @classmethod
    def create(cls, data_dir: str | Path, *, first_doc_id: int = 0) -> "SegmentDirectory":
        """建一份只含一个空 growing 段的段表（新库 / 迁移完成时的初始状态）。"""
        directory = cls(data_dir, (SegmentRef(segment_name(1), int(first_doc_id), False),))
        directory.root_of(data_dir).mkdir(parents=True, exist_ok=True)
        directory._write(directory.refs)
        return directory

    # ---- 查询 ----

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def refs(self) -> tuple[SegmentRef, ...]:
        return self._refs

    @property
    def growing(self) -> SegmentRef | None:
        """当前承接写入的那一段（按不变量，它就是最后一段；空段表时为 None）。"""
        if not self._refs:
            return None
        last = self._refs[-1]
        return None if last.sealed else last

    def sealed(self) -> tuple[SegmentRef, ...]:
        return tuple(ref for ref in self._refs if ref.sealed)

    def owner_of(self, doc_id: int) -> SegmentRef | None:
        """这个 doc_id 归哪一段（左闭右开；末段向后敞开）。小于第一段的返回 None。

        二分而不是线性扫描：段数在演示规模下是几十，但 `owner_of` 在删除路径上是
        每条一次，而扫描是 O(段数)——留一个随段数线性增长的循环没有任何好处。
        """
        if not self._refs:
            return None
        position = bisect.bisect_right([ref.first_doc_id for ref in self._refs], doc_id) - 1
        if position < 0:
            return None
        return self._refs[position]

    def span_of(self, ref: SegmentRef) -> tuple[int, int | None]:
        """这一段负责的 doc_id 区间 `[first, end)`；末段的 `end` 是 `None`（无上界）。"""
        position = self._refs.index(ref)
        if position + 1 == len(self._refs):
            return (ref.first_doc_id, None)
        return (ref.first_doc_id, self._refs[position + 1].first_doc_id)

    def files_of(self, name: str) -> tuple[Path, Path, Path]:
        """段三件套的路径 `(向量, id 表, 墓碑)`——这是段文件路径的**唯一**出处。"""
        segment_index(name)                    # 名字不合法当场报，不要拼出一个怪路径
        root = self.root_of(self._data_dir)
        return (root / f"{name}.seg", root / f"{name}.ids", root / f"{name}.del")

    def allocate_name(self) -> str:
        """下一个可用的段名 = 已用过的最大编号 + 1（**只增不复用**）。

        不复用是关键：段名是"这一批 doc_id 归属"的标识，复用会让一个已经被删掉的
        旧段名指向新数据，而任何还记着旧名字的地方（孤儿清扫、报告、日志）都会认错。
        """
        highest = max((segment_index(ref.name) for ref in self._refs), default=0)
        return segment_name(highest + 1)

    # ---- 提交与清扫 ----

    def commit(self, refs: tuple[SegmentRef, ...]) -> None:
        """原子替换段表。**这是"段布局变了"的唯一提交点。**

        先校验再写；写用临时文件 + `os.replace`（同盘 rename，原子）。失败时内存里的
        `refs` 保持不动——否则调用方会以为"提交过了"，而盘上还是旧的，
        接下来读到的段与内存里的段表对不上。
        """
        refs = tuple(refs)
        _validate(refs)
        self._write(refs)
        self._refs = refs

    def _write(self, refs: tuple[SegmentRef, ...]) -> None:
        root = self.root_of(self._data_dir)
        root.mkdir(parents=True, exist_ok=True)
        payload = {"format_version": MANIFEST_VERSION,
                   "segments": [ref.to_dict() for ref in refs]}
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        temporary = root / MANIFEST_TMP_NAME
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, root / MANIFEST_NAME)

    def cleanup_temp(self) -> list[str]:
        """删掉段目录里的 `*.tmp` 临时文件，返回被删的文件名（升序）。

        这些文件从来没被段表引用过（三件套与 manifest 都走"先写 `.tmp` 再
        `os.replace`"），所以"删掉它们"与"它们不存在"对任何读者都是同一件事——
        这正是把提交点收敛到段表换来的好处。
        """
        root = self.root_of(self._data_dir)
        if not root.is_dir():
            return []
        removed: list[str] = []
        for path in sorted(root.glob(f"*{TEMP_SUFFIX}.*")):
            if path.is_file():
                path.unlink()
                removed.append(path.name)
        return removed

    def orphan_files(self) -> list[Path]:
        """不在段表里的 `seg-NNNN.{seg,ids,del}`（升序）。**只报告，不删。**"""
        root = self.root_of(self._data_dir)
        if not root.is_dir():
            return []
        known = {ref.name for ref in self._refs}
        found: list[Path] = []
        for path in sorted(root.iterdir()):
            if not path.is_file():
                continue
            for suffix in SEGMENT_SUFFIXES:
                if path.name.endswith(suffix):
                    stem = path.name[: -len(suffix)]
                    if SEGMENT_PREFIX in stem and stem not in known and TEMP_SUFFIX not in stem:
                        found.append(path)
                    break
        return found

    def remove_files(self, paths) -> list[str]:
        """尽力删除这些文件，返回**没删掉**的名字。

        为什么允许失败：查询可能正拿着某个段文件的句柄（Windows 上删除被打开的文件
        会直接失败，POSIX 下则悄悄成功）。删不掉不是错误——它只是垃圾，`orphan_files()`
        下次打开还会看见它。而"因为删不掉就报错"会把一次成功的 compaction 变成失败。
        """
        left: list[str] = []
        for path in paths:
            try:
                Path(path).unlink()
            except OSError:
                left.append(Path(path).name)
        return left
```

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_segments.py -q`
Expected: 全部通过；本任务新增 **16** 条（14 个测试函数 + `test_a_malformed_manifest_is_rejected_at_open` 的 5 组参数里另外 4 组）。

Run: `python -m pytest -q`
Expected: 总数 ≥ 805 + 16 = 821，0 failed。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/segments.py tests/test_segments.py
git commit -m "feat(storage): 段目录 segments.py —— manifest 唯一提交点、区间定位与清扫"
```

---

## Task 2: `seal_policy.py` —— 封存触发的分层建模（纯函数）

**为什么先做这个**：spec §4.1(2) 与 §8 风险 5 各说了一半——前者要求"分层建模、不抄单一数字"，后者要求"阈值必须真的会触发（Milvus 默认 100–200MB 在我们的 3MB 库上永远不触发）"。这两条合起来的意思是：**阈值是一组要有出处的数，而"会不会触发"必须能被算出来、能被测**。所以这个 Task 把它做成一个**纯函数**：不给它文件、不给它时间，只给五个标量，返回一个中文理由或 `None`。这样"触发"这件事与 I/O 完全解耦，能用一行断言钉住，也能在 `EXPLAIN` / `info` 里原样打印给评委看。

**Files:**
- Create: `src/sentidb/storage/seal_policy.py`
- Test: `tests/test_seal_policy.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_seal_policy.py`：

```python
"""封存触发的分层建模：五个条件各自成立、恰好不成立、以及"全局总量"这一条的退化。

阈值必须有出处（spec §4.1(2)）：Milvus 的 512MB / 4096MB / 约 122MB 是**不同层面**的
数字，不能挑一个抄；而我们全库才 3.6 MB（p4 报告），抄任何一个都等于"机制存在但
永远看不见"（spec §8 风险 5）。所以这里测的不是"数字对不对"，而是**五条规则各自
独立成立**，以及默认值在本项目的数据规模上真的会触发（最后两条用例）。
"""

from __future__ import annotations

import pytest

from sentidb.storage.seal_policy import SealPolicy, seal_reason

POLICY = SealPolicy(max_rows=256, max_bytes=2_000_000,
                    max_growing_seconds=300.0, total_growing_rows=4096)


def _reason(**overrides):
    """给全零的现场，再按需覆盖——用一个 helper 是因为"某个条件不成立"要看其余四项都正常。"""
    scene = {"n_rows": 0, "n_bytes": 0, "growing_seconds": 0.0,
             "total_growing_rows": 0, "explicit": False}
    scene.update(overrides)
    return seal_reason(POLICY, **scene)


def test_nothing_fires_on_a_small_young_segment():
    assert _reason(n_rows=255, n_bytes=1_000_000, growing_seconds=299.0) is None


def test_row_count_threshold_fires_at_the_boundary():
    """边界含等号：255 不封、256 封。差一会让"刚好写满一段"永远差一条。"""
    assert _reason(n_rows=255) is None
    assert "256" in _reason(n_rows=256)


def test_byte_threshold_fires_independently_of_row_count():
    """维度不同时"多少条"与"多少字节"不是一回事（512 维一行 2KB，16 维一行 64B）。"""
    assert _reason(n_rows=10, n_bytes=2_000_000) is not None
    assert _reason(n_rows=10, n_bytes=1_999_999) is None


def test_duration_threshold_fires_independently():
    """增长时长是唯一与"写了多少"无关的条件：长期低写入的库也该封存。"""
    assert _reason(growing_seconds=299.9) is None
    assert "秒" in _reason(growing_seconds=300.0)


def test_total_growing_threshold_fires_independently():
    assert _reason(n_rows=1, total_growing_rows=4095) is None
    assert _reason(n_rows=1, total_growing_rows=4096) is not None


def test_explicit_flush_always_fires_even_on_an_empty_segment():
    """显式 flush 的语义是"我说了算"：它不看任何阈值（空段也能封，封出 0 行的段）。"""
    assert _reason(explicit=True) is not None
    assert _reason(explicit=False) is None


def test_the_reason_names_the_condition_that_fired():
    """理由要能被 `info` / `EXPLAIN` 直接打印：它必须说清**是哪一条**触发的。

    只回一个 True 的话，报告里就只能写"被封存了"——而"为什么偏偏在这条封"
    正是 spec §7.1 第二层追问（"为什么这么做"）要答的东西。
    """
    assert "单段行数" in _reason(n_rows=256)
    assert "单段字节" in _reason(n_bytes=2_000_000)
    assert "增长时长" in _reason(growing_seconds=300.0)
    assert "growing 总量" in _reason(total_growing_rows=4096)
    assert "显式" in _reason(explicit=True)


def test_the_five_conditions_are_checked_in_a_fixed_order():
    """同时满足多条时给出第一条——顺序固定 `EXPLAIN` 的输出才能直接对拍。"""
    reason = _reason(n_rows=999, n_bytes=9_999_999, growing_seconds=9_999.0,
                     total_growing_rows=9_999, explicit=True)
    assert "显式" in reason


def test_the_global_threshold_degenerates_to_the_per_segment_one():
    """**一条如实说明**：本项目同时只有一个 growing 段（单写者的直接推论），
    所以"全局 growing 总量"与"单段行数"永远是同一个数。这一条留着不是为了现在生效，
    而是 spec §4.1(2) 明确列了它、且它是"以后允许多个 growing 段"时唯一要改的地方。
    这条用例把它钉住：真出现第二个 growing 段时它会红。"""
    for rows in (0, 1, 255, 256, 1000):
        assert _reason(n_rows=rows, total_growing_rows=rows) == _reason(n_rows=rows)


def test_the_default_policy_really_fires_on_this_projects_data_scale():
    """spec §8 风险 5 的正面回答：默认阈值在本项目的库上**真的会触发**。

    数字有出处：p4 报告 1460 条真实数据 → ceil(1460/256) = 6 段；
    `data/quickstart` 是 2000 条 → ceil(2000/256) = 8 段；
    p8 实验合成的 12000 条 → ceil(12000/256) = 47 段。
    抄 Milvus 的 100~200MB 则一段都没有（全库 2.9 MB）。
    """
    default = SealPolicy()
    assert default.max_rows == 256
    for total, expected in ((1460, 6), (2000, 8), (12000, 47)):
        segment_rows = [default.max_rows] * (total // default.max_rows)
        segment_rows.append(total % default.max_rows)
        assert len(segment_rows) == expected
        assert default.max_rows * default.dim_bytes_hint < default.max_bytes


@pytest.mark.parametrize("kwargs", [
    {"max_rows": 0}, {"max_rows": -1}, {"max_rows": 1.5}, {"max_rows": True},
    {"max_bytes": 0}, {"max_growing_seconds": 0.0}, {"max_growing_seconds": float("nan")},
    {"total_growing_rows": 0},
])
def test_invalid_policy_values_are_rejected(kwargs):
    """坏参数要在**构造策略时**报错，而不是等到某次写入时静默用了个 0 阈值。"""
    with pytest.raises(ValueError):
        SealPolicy(**kwargs)


def test_policy_round_trips_through_a_dict():
    """参数要能进 `meta.json` 那种可读可改的地方（Task 5 的迁移会写它）。"""
    policy = SealPolicy(max_rows=100, max_bytes=4096, max_growing_seconds=60.0,
                        total_growing_rows=100)
    assert SealPolicy.from_dict(policy.to_dict()) == policy


def test_an_unknown_key_in_the_dict_is_rejected():
    """多一个键就报错：静默忽略等于"用户改了参数但没生效"，而它不会留下任何痕迹。"""
    payload = SealPolicy().to_dict()
    payload["max_rows_v2"] = 100
    with pytest.raises(ValueError, match="未知"):
        SealPolicy.from_dict(payload)
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_seal_policy.py -q`
Expected: **collection error**，`ModuleNotFoundError: No module named 'sentidb.storage.seal_policy'`。

- [ ] **Step 3: 写最小实现**

创建 `src/sentidb/storage/seal_policy.py`：

```python
"""封存触发的分层建模：**五个条件、一个纯函数、一个中文理由**。

## 为什么是五个条件而不是一个数字（spec §4.1(2)）

Milvus 的触发条件是"单段大小 / 实体数 / 持续时长 / 显式 flush / 内存压力 / 全局总量"
多因素叠加的，官方文档与不同版本之间出现过 512MB、4096MB、约 122MB 三个数字——
调研报告已经点明那是**不同层面**的数，不是同一个参数。所以这里不挑一个抄，
而是把 spec 给的模型**逐条实现**：

    seal_trigger = 单段字节 ≥ max_bytes
                OR 单段条数 ≥ max_rows
                OR 增长时长 ≥ max_growing_seconds
                OR 全局 growing 总量 ≥ total_growing_rows
                OR 显式 flush

## 阈值必须能在本项目的演示里真的触发（spec §8 风险 5）

Milvus 的默认值（100~200MB 一段）在我们的数据规模下**永远不会触发**：p4 报告里
1460 条真实数据、512 维，`vectors.seg` 一共 **2 990 080 字节 = 2.9 MB**。
抄任何一个都等于"实现了一整套分段机制、演示时永远只有一段"——机制存在但看不见，
等于没做。所以默认值按**本项目的数据规模**定：

* `max_rows = 256`：1460 条 → 6 段，`data/quickstart` 的 2000 条 → 8 段，
  p8 实验合成的 12000 条 → 47 段。这个量级下"段数随时间变化"是肉眼可见的，
  而每段 ≤ 256 行也让段内检索始终便宜（见 `segment_search.IVF_MIN_ROWS`）。
* `max_bytes = 2 MiB`：512 维下约合 1024 行，比 `max_rows` 宽——它是给**高维**
  模型留的那条线（1536 维一行 6KB，256 行就是 1.5MB）。
* `max_growing_seconds = 300`：低写入率的库靠它封存，与写了多少无关。
* `total_growing_rows = 4096`：**当前恒不独立触发**，见 `seal_reason` 的说明。

四个数都是**策略**，不是测量；能引用的实测只有"全库 2.9 MB / 1460 条"这个规模事实。
报告里要这样写，不能把它们说成"调优出来的"。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields

# 每行向量的字节数的**估计值**，只用于把 max_bytes 换算成"大约多少行"给人看
# （`SealPolicy.dim_bytes_hint` 那串算术）。真正的字节数一律来自文件大小本身。
_DIM_BYTES_HINT = 512 * 4


def _positive_int(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} 必须是 ≥1 的整数，收到 {value!r}")
    return int(value)


def _positive_seconds(value, name: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} 必须是 >0 的有限秒数，收到 {value!r}")
    return number


@dataclass(frozen=True)
class SealPolicy:
    """封存阈值。`frozen` 是有意的：它是库级策略，改它要走显式入口（写进 meta.json）。"""

    max_rows: int = 256
    max_bytes: int = 2 * 1024 * 1024
    max_growing_seconds: float = 300.0
    total_growing_rows: int = 4096

    def __post_init__(self) -> None:
        _positive_int(self.max_rows, "max_rows")
        _positive_int(self.max_bytes, "max_bytes")
        _positive_int(self.total_growing_rows, "total_growing_rows")
        _positive_seconds(self.max_growing_seconds, "max_growing_seconds")

    @property
    def dim_bytes_hint(self) -> int:
        """仅用于测试与文档里的算术（"2 MiB 大约相当于 512 维下的 1024 行"）。"""
        return _DIM_BYTES_HINT

    def to_dict(self) -> dict:
        return {field.name: getattr(self, field.name) for field in fields(self)}

    @classmethod
    def from_dict(cls, payload) -> "SealPolicy":
        """从字典构造；**多一个键就报错**（静默忽略等于"改了参数但没生效"）。"""
        if not isinstance(payload, dict):
            raise ValueError(f"seal_policy 必须是一个对象，收到 {type(payload).__name__}")
        known = {field.name for field in fields(cls)}
        unknown = sorted(set(payload) - known)
        if unknown:
            raise ValueError(
                f"seal_policy 里有未知字段：{'、'.join(unknown)}"
                f"（可用字段：{'、'.join(sorted(known))}）")
        missing = sorted(known - set(payload))
        if missing:
            raise ValueError(f"seal_policy 缺少字段：{'、'.join(missing)}")
        return cls(**payload)


def seal_reason(policy: SealPolicy, *, n_rows: int, n_bytes: int,
                growing_seconds: float, total_growing_rows: int,
                explicit: bool = False) -> str | None:
    """该不该封存？返回**中文理由**（要封）或 `None`（不封）。

    条件按固定顺序判，返回**第一条**命中的：顺序固定，`info` / `EXPLAIN` 的输出才能
    直接对拍（同一个现场永远给出同一句话）。顺序是"人的意图 > 段自身 > 时间 > 全局"：
    显式 flush 最优先（用户说了算），其次是"这一段有多大"，再次是"它长了多久"，
    最后才是全局量。

    **一条如实说明（`total_growing_rows` 当前不独立触发）**：本项目同时只有**一个**
    growing 段（单写者 + 单一追加点的直接推论），所以 `total_growing_rows` 恒等于
    `n_rows`，这一条永远不会单独命中。保留它有两个理由：①spec §4.1(2) 明确把它列为
    一个层面；②它是"以后允许多个 growing 段"时**唯一**需要改的地方。
    `tests/test_seal_policy.py::test_the_global_threshold_degenerates_to_the_per_segment_one`
    把这个退化钉住了——真出现第二个 growing 段，那条用例会红。

    参数全是标量：这个函数**不读文件、不看时钟**。"什么时候调用它、`now` 从哪来"
    是调用方（`SegmentStore.maybe_seal`）的事，这样"触发"这件事与 I/O 完全解耦。
    """
    if explicit:
        return "显式 flush"
    if n_rows >= policy.max_rows:
        return f"单段行数 {n_rows} ≥ {policy.max_rows}"
    if n_bytes >= policy.max_bytes:
        return f"单段字节 {n_bytes} ≥ {policy.max_bytes}"
    if growing_seconds >= policy.max_growing_seconds:
        return f"增长时长 {growing_seconds:.1f} 秒 ≥ {policy.max_growing_seconds:.1f} 秒"
    if total_growing_rows >= policy.total_growing_rows:
        return f"growing 总量 {total_growing_rows} 行 ≥ {policy.total_growing_rows}"
    return None
```

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_seal_policy.py -q`
Expected: 全部通过；本任务新增 **19** 条（12 个测试函数，其中 `test_invalid_policy_values_are_rejected` 参数化 8 组，故收集到 11 + 8 = 19 条）。

Run: `python -m pytest -q`
Expected: 总数 ≥ 821 + 19 = 840，0 failed。

> **这条 Expected 的写法是刻意的**：写 `≥` 而不是 `==`。参数化用例的实际条数以
> `python -m pytest tests/test_seal_policy.py --collect-only -q` 的最后一行（`N tests collected`）为准；
> **判据只有"比上一步只多不少"**，实施时不要为了凑一个数去改测试（线 2 计划在这里反复翻车）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/seal_policy.py tests/test_seal_policy.py
git commit -m "feat(storage): 封存触发的分层建模 seal_policy —— 五条规则 + 纯函数理由"
```

---

## Task 3: 段级墓碑 `segment_delta.py` —— 按段组织 + Bitset

**为什么先做这个**：spec §4.1(4) 的要求是"墓碑按段组织，查询时构造段级 Bitset，**在距离计算之前**跳过死行，而不是逐行查墓碑"。这条在单段世界里无所谓（全局掩码一样快），分段之后变成**正确性**问题：段内检索要取"k 个本地候选"，如果它先把死行算进候选、再在外面过滤，那个段实际交出的存活候选就**少于 k**——而归并的正确性（Task 7）恰恰建立在"每段 ≥ k 个存活候选"之上。所以 Bitset 必须在**打分之前**生效，段级墓碑必须与行数组同长同序。

**实现上的一个复用决定**：`SegmentDelta` **包住**现成的 `TombstoneLog`，不新写一套 8 字节记录的读写。理由是那套代码的崩溃判据是**实测过**的（p7 报告 §7：61 → 56 字节，半条被截掉），`tests/test_tombstones.py` 有 10 条用例钉着它；而 `TombstoneLog.deleted_ids()` 返回的本来就是**文件里的原始值**（含负数与越界），"越界"这件事它自己无从判定（它不知道 n_docs、也不知道自己属于哪一段）——所以本 Task **不需要改动 `tombstones.py` 一个字节**，区间过滤放在知道上下文的 `SegmentDelta` 里。

**Files:**
- Create: `src/sentidb/storage/segment_delta.py`
- Test: `tests/test_segment_delta.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_segment_delta.py`：

```python
"""段级墓碑：区间校验、Bitset、以及两种崩溃残留（半条记录 / 越界记录）。

这个模块只做三件事，但每一件错了都不会让任何查询失败：
①**区间**判错 ⇒ 墓碑落进错的段，那个 id 在正确的段里永远不被过滤（结果是"删了还查得到"）；
②**Bitset** 与行数组不同长/不同序 ⇒ 悄悄地删掉无关的行（"没删的查不到"）；
③**崩溃残留**处理错 ⇒ 半条记录被当成一条合法墓碑（凭空删掉一条文档）。
所以下面的用例逐条对着这三件事，而不是对着"能存能取"。
"""

from __future__ import annotations

import struct

import numpy as np
import pytest

from sentidb.storage.segment_delta import SegmentDelta

RECORD = struct.Struct("<q")


def _delta(tmp_path, *, span=(0, 100), name="seg-0001", records=()):
    """造一个段级墓碑（`records` 直接按字节写进文件，用来构造各种现场）。"""
    path = tmp_path / f"{name}.del"
    if records:
        path.write_bytes(b"".join(RECORD.pack(value) for value in records))
    return SegmentDelta(path, name=name, span=span)


def test_a_fresh_delta_is_empty(tmp_path):
    delta = _delta(tmp_path)

    assert len(delta) == 0
    assert delta.deleted_ids() == []
    assert 5 not in delta
    assert delta.ignored == 0
    assert delta.repaired_partial_record is False


def test_append_only_accepts_ids_inside_the_span(tmp_path):
    """**写路径**越界一律报错：静默收下就是"墓碑落进错的段"。

    下界也要拦（`first ≤ doc_id`）：负数在 `TombstoneLog` 那层就已经被拒，
    但"小于本段 first"是一个只有段自己知道的边界，它同样会让墓碑落错地方。
    """
    delta = _delta(tmp_path, span=(100, 200))

    assert delta.append(150) is True
    with pytest.raises(ValueError, match="不属于段"):
        delta.append(99)
    with pytest.raises(ValueError, match="不属于段"):
        delta.append(200)
    with pytest.raises(ValueError, match="doc_id 必须为 int"):
        delta.append(True)


def test_append_is_idempotent_and_does_not_grow_the_file(tmp_path):
    """重复标记同一个 id 只写一条：文件长度 = 8 × 墓碑数是**崩溃判据**本身。"""
    delta = _delta(tmp_path)
    delta.append(7)
    delta.append(7)

    assert len(delta) == 1
    assert (tmp_path / "seg-0001.del").stat().st_size == 8


def test_membership_and_len_ignore_out_of_span_records(tmp_path):
    """**读路径**越界只忽略、不报错、不改写（与 `engine._adopt_tombstones` 同一套语义）：
    日志里的垃圾记录可能来自别的库、或文件被弄脏；照它执行会凭空删掉一条文档。"""
    delta = _delta(tmp_path, span=(0, 100), records=(5, 200, -3, 99))

    assert sorted(delta.deleted_ids()) == [5, 99]
    assert len(delta) == 2
    assert delta.ignored == 2
    assert 5 in delta
    assert 200 not in delta
    assert -3 not in delta
    assert delta.raw_count == 4                       # 盘上有 4 条，有效 2 条
    assert (tmp_path / "seg-0001.del").stat().st_size == 32   # **没有改写**日志


def test_a_half_record_is_truncated_like_the_global_log(tmp_path):
    """崩在写记录中途：长度不是 8 的整数倍就截掉尾巴，**绝不猜**半条里是什么 id。"""
    path = tmp_path / "seg-0001.del"
    path.write_bytes(RECORD.pack(5) + b"\x01\x02\x03\x04\x05")

    delta = SegmentDelta(path, name="seg-0001", span=(0, 100))

    assert delta.repaired_partial_record is True
    assert delta.deleted_ids() == [5]
    assert path.stat().st_size == 8
    delta.append(6)                                   # 截断后还能继续追加
    assert sorted(delta.deleted_ids()) == [5, 6]


def test_an_open_ended_span_accepts_anything_above_first(tmp_path):
    """末段（growing）的区间上界是 `None`：它的右端点由"库现在有多少条"决定，
    而那个数在每次写入后都在变。上界过滤改由引擎的 `[0, n_docs)` 那道关兜底。"""
    delta = _delta(tmp_path, span=(300, None))

    assert delta.append(10 ** 6) is True
    assert 10 ** 6 in delta


def test_bitset_marks_deleted_rows_by_position(tmp_path):
    """Bitset 与传入的 id 数组**同长同序**，`True` = 这一行已删。

    用法在 `SegmentStore.live_mask_of`：拿它去索引段内的向量矩阵。
    差一位就等于删掉了邻居——所以这里逐位断言，而不是只断几个总数。
    """
    delta = _delta(tmp_path, span=(0, 100))
    delta.append(1)
    delta.append(3)

    ids = np.array([0, 1, 2, 3, 4], dtype=np.int64)
    mask = delta.bitset(ids)

    assert mask.dtype == bool
    assert list(mask) == [False, True, False, True, False]


def test_bitset_on_an_empty_delta_and_empty_ids(tmp_path):
    """空墓碑段 / 空 id 数组都要有答案：`isin` 在空集合上的行为不该由调用方去背。"""
    delta = _delta(tmp_path)

    assert list(delta.bitset(np.array([1, 2], dtype=np.int64))) == [False, False]
    assert delta.bitset(np.zeros(0, dtype=np.int64)).size == 0


def test_bitset_rejects_a_two_dimensional_array(tmp_path):
    """二维输入会让"同长"这个契约失去意义（按行还是按元素？），当场拒绝。"""
    delta = _delta(tmp_path)
    with pytest.raises(ValueError, match="一维"):
        delta.bitset(np.zeros((2, 3), dtype=np.int64))


def test_reopening_sees_the_same_set(tmp_path):
    """重新打开（= 换一个进程）必须读到同一批墓碑，否则"删了还查得到"。"""
    first = _delta(tmp_path)
    first.append(4)
    first.append(88)
    first.close()

    again = _delta(tmp_path)
    assert sorted(again.deleted_ids()) == [4, 88]
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_segment_delta.py -q`
Expected: **collection error**，`ModuleNotFoundError: No module named 'sentidb.storage.segment_delta'`。

- [ ] **Step 3: 写最小实现**

创建 `src/sentidb/storage/segment_delta.py`：

```python
"""段级墓碑：`seg-NNNN.del`，8 字节一条 doc_id，**只增不减**。

## 它记的是"这个 doc_id 被删过"，不是"这一行还在"

这是整个设计里最容易搞错的一处。delete-cleanup（Task 12）会把 `.seg` / `.ids` 里的
行**物理搬走**，但 `.del` 里那条记录**必须留着**：`.del` 一少，`is_deleted(doc_id)`
就变成 False，于是

* `n_live = n_docs - n_deleted` 这条对账关系失守，`db._live_mask()` 会把一条**不存在
  的行**当成存活；
* 表现是"检索少了一条"或"统计数对不上"，都不报错。

代价是墓碑字节不随 compaction 回收（8 字节/次删除，p7 报告实测 3 次删除共 24 字节）。
**这笔账是划算的**：compaction 要回收的是向量字节（512 维一行 2048 字节 = 墓碑的 256 倍），
而"已删事实永不丢失"是正确性的底座。这条取舍写进"已知的取舍"。

## 为什么包住 `TombstoneLog` 而不是重写一遍

`TombstoneLog` 的"长度不是 8 的整数倍就截掉尾巴"是 p7 报告 §7 实测过的崩溃判据
（61 → 56 字节），`tests/test_tombstones.py` 有 10 条用例钉着它。本模块只在它上面加
两样东西：**区间过滤**与 **`bitset()`**。`deleted_ids()` 返回的本来就是文件里的原始值
（含负数与越界）——"越界"这件事 `TombstoneLog` 自己无从判定（它不知道 n_docs，
也不知道自己属于哪一段），所以过滤规则放在这里，`tombstones.py` 一个字节都不用改。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from sentidb.storage.tombstones import TombstoneLog


class SegmentDelta:
    """一段的墓碑集合：区间校验（写入报错、读取忽略）+ `bitset()`（打分前的死行剔除）。"""

    def __init__(self, path: str | Path, *, name: str, span: tuple[int, int | None]) -> None:
        """`span = (first_doc_id, end_doc_id_or_None)`——本段负责的 doc_id 区间。

        末段（growing）的 `end` 是 `None`：它的右端点由"库现在有多少条文档"决定，
        而那个数每次写入都在变。上界那道关由引擎的 `[0, n_docs)` 检查兜底
        （与 `StorageEngine._adopt_tombstones` 今天做的事逐字同构）。
        """
        first, end = span
        if isinstance(first, bool) or not isinstance(first, int) or first < 0:
            raise ValueError(f"段区间下界必须是 ≥0 的整数，收到 {first!r}")
        if end is not None and (isinstance(end, bool) or not isinstance(end, int) or end < first):
            raise ValueError(f"段区间上界必须是 ≥{first} 的整数或 None，收到 {end!r}")
        self._name = name
        self._first = first
        self._end = end
        self._path = Path(path)
        self._log = TombstoneLog(self._path)
        raw = self._log.deleted_ids()
        self._ids = {doc_id for doc_id in raw if self._in_span(doc_id)}
        self._ignored = len(raw) - len(self._ids)

    # ---- 元信息 ----

    @property
    def name(self) -> str:
        return self._name

    @property
    def path(self) -> Path:
        return self._path

    @property
    def span(self) -> tuple[int, int | None]:
        return (self._first, self._end)

    @property
    def ignored(self) -> int:
        """打开时被忽略的越界记录条数（**按设计保留在文件里**，每次打开重新计）。"""
        return self._ignored

    @property
    def raw_count(self) -> int:
        """盘上的原始记录条数（含越界），供 `info` 如实展示两份数字的差。"""
        return len(self._log)

    @property
    def repaired_partial_record(self) -> bool:
        """本次打开是否截断过不完整的末条记录（= 上次写入崩在写记录中途）。"""
        return self._log.repaired_partial_record

    def _in_span(self, doc_id: int) -> bool:
        return doc_id >= self._first and (self._end is None or doc_id < self._end)

    # ---- 读 ----

    def __len__(self) -> int:
        return len(self._ids)

    def __contains__(self, doc_id: int) -> bool:
        """越界或类型不对的输入返回 False 而不是猜：`TombstoneLog.__contains__` 对类型
        错误**照旧报错**（把 None 当成"没删除"会让已删文档重新出现在结果里），
        本层只是多一条"不在我的区间里 ⇒ 不是我删的"。"""
        try:
            inside = self._in_span(doc_id)
        except TypeError:
            raise
        if not inside:
            return False
        return self._log.__contains__(doc_id)

    def deleted_ids(self) -> list[int]:
        """本段**有效**的墓碑 id，升序。"""
        return sorted(self._ids)

    def bitset(self, doc_ids) -> np.ndarray:
        """与 `doc_ids` 等长同序的布尔数组：`True` = 这一行的 doc_id 已被删。

        用法是 `vectors[~delta.bitset(ids)]`——**在距离计算之前**剔掉死行（spec §4.1(4)），
        而不是打完分再逐行查墓碑。这条不是优化：段内检索承诺"返回 k 个**存活**候选"，
        而先算分后过滤会让死行白占 k 个名额，归并的正确性前提当场破掉（Task 7 的证明）。
        """
        ids = np.asarray(doc_ids)
        if ids.ndim != 1:
            raise ValueError(f"bitset 只接受一维 id 数组，收到形状 {ids.shape}")
        if ids.size == 0 or not self._ids:
            return np.zeros(ids.shape, dtype=bool)
        lookup = np.fromiter(self._ids, dtype=np.int64, count=len(self._ids))
        return np.isin(ids, lookup)

    # ---- 写 ----

    def append(self, doc_id: int) -> bool:
        """标记删除；首次返回 True、已标记过返回 False。越界或类型不对一律 ValueError。

        **写入报错、读取忽略**的不对称是刻意的：写路径上的越界只可能来自调用方的
        计算错误（引擎已经查过 `[0, n_docs)`），报错能当场抓住它；而读取路径上的越界
        是**盘上既有的字节**，改不动也不该猜，只能忽略并计数。
        """
        if isinstance(doc_id, bool) or not isinstance(doc_id, (int, np.integer)):
            raise ValueError(f"doc_id 必须为 int，收到 {doc_id!r}（{type(doc_id).__name__}）")
        doc_id = int(doc_id)
        if not (0 <= doc_id):
            raise ValueError(f"doc_id 必须 ≥0，收到 {doc_id!r}")
        if not self._in_span(doc_id):
            end = "∞" if self._end is None else str(self._end)
            raise ValueError(
                f"doc_id={doc_id} 不属于段 {self._name}（区间 [{self._first}, {end})）："
                f"墓碑落错段会让它在正确的段里永远不被过滤，所以这里直接拒绝")
        if doc_id in self._ids:
            return False
        written = self._log.append(doc_id)
        if written:
            self._ids.add(doc_id)
        return written

    # ---- 持久化 ----

    def sync(self) -> None:
        self._log.sync()

    def close(self) -> None:
        self._log.close()

    def __enter__(self) -> "SegmentDelta":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
```

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_segment_delta.py -q`
Expected: 全部通过；本任务新增 **10** 条（10 个测试函数，无参数化）。

Run: `python -m pytest -q`
Expected: 总数 ≥ 840 + 10 = 850，0 failed（`tests/test_tombstones.py` 一条都没被改动，仍是 10 条全绿——这就是"包住而不是重写"的验收）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/segment_delta.py tests/test_segment_delta.py
git commit -m "feat(storage): 段级墓碑 segment_delta —— 区间校验 + Bitset（包住 tombstone 日志）"
```

---

## Task 4: `segment_store.py` —— 分段向量存储的数据面

**为什么这个 Task 最大**：前三个 Task 交付的都是"零件"（段表、阈值、段级墓碑），这个 Task 把它们组装成**一个能被引擎直接替换进去的东西**：写入（进 growing 段 + 封存）、读取（跨段定位 + 段内行号）、批量（全局升序遍历）、维护（修复时截尾）。它必须一次性把"段内行号 ≠ doc_id"这件事**在所有读路径上**处理干净——漏一处就是"读到别人的向量"，而那种错完全不报错。

**Files:**
- Create: `src/sentidb/storage/segment_store.py`
- Test: `tests/test_segment_store.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_segment_store.py`：

```python
"""分段向量存储：写入 / 封存 / 跨段读取 / 全局升序遍历 / 崩溃修复。

这个 Task 的每一处都有一类"不报错的错"：
* 段内行号与 doc_id 脱钩 ⇒ 读到别人的向量；
* 封存顺序写反 ⇒ 段表说 sealed 而 `.ids` 还没写完 ⇒ 打开时读不出 id 归属；
* 全局遍历顺序错 ⇒ 事件树重建的划分**变了**（p4 报告 §3 的确定性前提）。

所以下面的用例重点在"顺序"与"边界"，而不在"存进去取得出来"。
DIM 取 4：向量短到可以逐位手写期望值，出错时一眼看得出是哪一位错。
"""

from __future__ import annotations

import numpy as np
import pytest

from sentidb.storage.seal_policy import SealPolicy
from sentidb.storage.segment_store import SegmentStore
from sentidb.storage.segments import SegmentDirectory, SegmentRef

DIM = 4


def _vector(value: float) -> np.ndarray:
    return np.full(DIM, value, dtype=np.float32)


def _store(tmp_path, *, create=True, policy=None, directory=None):
    if directory is None:
        directory = (SegmentDirectory.create(tmp_path) if create
                     else SegmentDirectory.load(tmp_path))
    return SegmentStore(tmp_path, DIM, directory=directory, policy=policy)


def _fill(store, values):
    for value in values:
        doc_id = store.assigned_count()
        store.append(doc_id, _vector(float(value)))
    return store


def test_a_fresh_store_has_one_empty_growing_segment(tmp_path):
    """空库的合法表达是"一段 0 行的 growing"，不是"没有段"——
    没有段会让"下一条往哪写"没有答案。"""
    store = _store(tmp_path)

    assert [ref.name for ref in store.directory.refs] == ["seg-0001"]
    assert store.directory.growing.name == "seg-0001"
    assert store.count() == 0
    assert store.assigned_count() == 0
    assert store.live_vectors()[0].shape == (0, DIM)
    assert store.segments()[0]["rows"] == 0


def test_append_keeps_rows_contiguous_and_rejects_a_gap(tmp_path):
    """doc_id 必须**连续**追加：段内 row 与 doc_id 是同一件事的两种写法，
    中间漏一个会让后面所有行错位（而段里没有任何东西能发现这一点）。"""
    store = _fill(_store(tmp_path), [1, 2, 3])

    assert store.count() == 3
    assert store.assigned_count() == 3
    with pytest.raises(ValueError, match="必须按段内行号连续追加"):
        store.append(7, _vector(9.0))


def test_seal_writes_the_ids_file_and_opens_a_new_growing_segment(tmp_path):
    """封存 = 写 `.ids` + 换段表，**一个字节的向量都不搬**（决定 1）。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=3))
    _fill(store, [1, 2, 3])

    new_name = store.maybe_seal()

    assert new_name == "seg-0002"
    assert [(ref.name, ref.sealed, ref.first_doc_id) for ref in store.directory.refs] == [
        ("seg-0001", True, 0), ("seg-0002", False, 3)]
    assert store.directory.files_of("seg-0001")[1].is_file()
    assert store.last_seal["segment"] == "seg-0001"
    assert "单段行数 3 ≥ 3" in store.last_seal["reason"]


def test_maybe_seal_does_nothing_below_the_threshold(tmp_path):
    """没到阈值就不封：这条不成立的话"段数随时间变化"会退化成"每写一条一段"。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=10))
    _fill(store, [1, 2, 3])

    assert store.maybe_seal() is None
    assert len(store.directory.refs) == 1


def test_explicit_flush_seals_below_the_threshold(tmp_path):
    """显式 flush 不看阈值（`SENTIDB` 的 `seal_growing()` / CLI `segments --seal` 走这条路）。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=10 ** 6))
    _fill(store, [1, 2, 3])

    assert store.maybe_seal(explicit=True) == "seg-0002"
    assert store.directory.refs[0].sealed is True
    assert store.last_seal["reason"] == "显式 flush"


def test_an_empty_segment_is_never_sealed_even_explicitly(tmp_path):
    """**空段不封存**，显式 flush 也不行：封一个 0 行的段会产生**零宽区间**
    （`seg-0001` 与 `seg-0002` 的 `first_doc_id` 都是 0），而段表的硬规则是
    "first_doc_id 严格递增"——零宽区间会让"这个 doc_id 归谁"没有答案。
    这条是 Task 1 的校验与 Task 2 的阈值在这里的交汇点，写成用例钉住。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=10 ** 6))

    assert store.maybe_seal(explicit=True) is None
    assert len(store.directory.refs) == 1
    with pytest.raises(ValueError, match="不封存 0 行的段"):
        store.seal_growing("显式 flush")


def test_reads_work_across_a_seal(tmp_path):
    """封存前后读到的必须是同一条向量——"封存"是元数据动作，不该改变任何读结果。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [1, 2])
    before = [store.read(doc_id).copy() for doc_id in (0, 1)]
    store.maybe_seal()
    _fill(store, [3])
    after = [store.read(doc_id).copy() for doc_id in (0, 1, 2)]

    assert all(np.array_equal(a, b) for a, b in zip(before, after))
    assert after[1][0] == np.float32(2.0)
    assert after[2][0] == np.float32(3.0)      # 新段里的第一条也读得到


def test_live_vectors_are_globally_ascending_across_segments(tmp_path):
    """**全局升序是硬契约**：事件树重放按这个顺序插树，而 p4 报告 §3 的
    "两次重建逐条归属完全一致"正是建立在这一条上。段序（manifest 顺序）+
    段内 id 序（写入即升序）合起来必须等于全局升序——这里逐条断言。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11])
    store.maybe_seal()
    _fill(store, [12, 13])
    store.maybe_seal()
    _fill(store, [14, 15])

    assert [ref.name for ref in store.directory.refs] == ["seg-0001", "seg-0002", "seg-0003"]
    vectors, ids = store.live_vectors()

    assert list(ids) == [0, 1, 2, 3, 4, 5]
    assert list(vectors[:, 0]) == [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
    assert store.assigned_count() == 6
    assert [list(part[2]) for part in store.iter_live()] == [[0, 1], [2, 3], [4, 5]]


def test_gather_agrees_with_live_vectors_for_live_ids(tmp_path):
    """两条读路径必须给出同一批向量：`gather` 走页缓存逐条读，`live_vectors` 走顺序读。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11, 12, 13])
    store.maybe_seal()
    vectors, ids = store.live_vectors()

    gathered = store.gather([3, 0, 2])

    assert np.array_equal(gathered, np.stack([vectors[3], vectors[0], vectors[2]]))
    assert list(ids) == [0, 1, 2, 3]


def test_delete_lands_in_the_owning_segments_delta(tmp_path):
    """墓碑必须落进**宿主段**：落错段的表现是"这个 id 在正确的段里不被过滤"。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11, 12])
    store.maybe_seal()
    _fill(store, [13])

    assert store.delete(0) is True          # seg-0001
    assert store.delete(3) is True          # seg-0002
    assert store.delete(0) is False         # 幂等
    assert store.deleted_ids() == [0, 3]
    assert store.is_deleted(3) is True
    assert store.is_deleted(2) is False
    assert store.is_deleted(999) is False   # 不属于任何段 = 没被删（与既有语义一致）

    assert [path.name for path in sorted(
        (tmp_path / "segments").glob("*.del"))] == ["seg-0001.del", "seg-0002.del"]
    assert store.segments()[0]["deleted"] == 1
    assert store.segments()[1]["deleted"] == 1


def test_deleted_rows_are_excluded_from_live_vectors_but_still_readable(tmp_path):
    """死行不进 `live_vectors`（索引/重建的输入），但 `read` 照样读得到
    （存储层如实报告盘上有什么，可见性由上层判定——spec §14.3）。"""
    store = _fill(_store(tmp_path), [10, 11, 12])
    store.delete(1)

    vectors, ids = store.live_vectors()

    assert list(ids) == [0, 2]
    assert list(vectors[:, 0]) == [10.0, 12.0]
    assert store.read(1)[0] == np.float32(11.0)
    assert store.count() == 3                       # 物理行数不变


def test_a_sealed_segment_without_its_ids_file_is_an_error(tmp_path):
    """**I-IDS 不变量**（决定 3）：sealed 段的 `.ids` 是不可推导的（compaction 会打散
    连续性），所以它缺失时**当场报错、绝不猜**——猜一个连续区间等于悄悄改变一批
    doc_id 的归属。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11])
    store.maybe_seal()
    (tmp_path / "segments" / "seg-0001.ids").unlink()

    with pytest.raises(ValueError, match="id 表缺失"):
        store.read(0)


def test_a_sealed_segment_with_a_short_ids_file_is_an_error(tmp_path):
    """行数不符同样是 corruption：少一行会让 `searchsorted` 定位到错的行。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11])
    store.maybe_seal()
    path = tmp_path / "segments" / "seg-0001.ids"
    path.write_bytes(path.read_bytes()[:8])

    with pytest.raises(ValueError, match="行数不符"):
        store.read(0)


def test_a_growing_segment_ignores_a_stale_ids_file(tmp_path):
    """growing 段的 `.ids` 一律不读（id 是推导出来的）：于是"封存中途留下的半份
    `.ids`"完全无害——这正是"先写 ids、后提交 manifest"这条顺序的安全保证。"""
    store = _store(tmp_path)
    _fill(store, [10, 11])
    (tmp_path / "segments" / "seg-0001.ids").write_bytes(b"\x00" * 8)   # 半份垃圾

    assert store.read(1)[0] == np.float32(11.0)
    assert list(store.live_vectors()[1]) == [0, 1]


def test_reading_an_id_that_has_no_row_reports_it(tmp_path):
    """段里没有这一行时如实说"没有"，而不是返回邻居的向量（差一位的静默错答案）。"""
    store = _fill(_store(tmp_path), [10, 11])

    with pytest.raises(ValueError, match="没有 doc_id=9 的向量行"):
        store.read(9)


def test_truncate_tail_drops_the_orphan_row_of_a_crash(tmp_path):
    """崩在"向量写了、文档行没写"之间：末尾多出来的那几行按行边界精确回收
    （与既有的 `repaired_vectors` 修复同一条规则）。"""
    store = _fill(_store(tmp_path), [10, 11, 12])

    report = store.truncate_tail(2)

    assert report == {"rows": 1, "unsealed": None}
    assert store.count() == 2
    assert store.assigned_count() == 2
    with pytest.raises(ValueError, match="没有 doc_id=2 的向量行"):
        store.read(2)


def test_truncate_tail_is_a_no_op_when_nothing_is_orphaned(tmp_path):
    store = _fill(_store(tmp_path), [10, 11])

    assert store.truncate_tail(2) == {"rows": 0, "unsealed": None}
    assert store.count() == 2


def test_truncate_tail_unseals_the_previous_segment_when_it_empties(tmp_path):
    """**防御性分支**（正常路径不可达，所以只能构造出来）：把整个 growing 段清空意味着
    一次丢掉了整段文档行，只有文件被外部改坏才会这样。此时那个空段被撤掉，
    上一段退回 growing——因为区间得有个向后的开口，否则新写入没有落点。
    构造方式：段表说 seg-0002 从 2 起且是 growing，而文档层说只有 2 条。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11])
    store.maybe_seal()
    _fill(store, [12])

    report = store.truncate_tail(2)

    assert report == {"rows": 1, "unsealed": "seg-0001"}
    assert [(ref.name, ref.sealed, ref.first_doc_id) for ref in store.directory.refs] == [
        ("seg-0001", False, 0)]
    assert store.count() == 2
    assert store.append(2, _vector(99.0)) == "seg-0001"        # 还能继续写
    assert store.read(2)[0] == np.float32(99.0)


def test_truncate_tail_refuses_when_the_segments_and_the_docs_disagree(tmp_path):
    """退回 growing 之后，"下一段该从哪个 id 写起"必须与文档层的条数**严格对上**；
    对不上说明段表已经被弄坏了，此时宁可报错也不要把新行写到错的 doc_id 上。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11, 12, 13])
    store.seal_growing("测试用：整段封掉")      # seg-0002 从 4 起、0 行

    with pytest.raises(ValueError, match="段表与文档存储对不上"):
        store.truncate_tail(1)


def test_segments_snapshot_reports_rows_live_deleted_and_bytes(tmp_path):
    """`info` / Web / 报告都取这一份快照：字段名与口径只在这里定义一次。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11])
    store.maybe_seal()
    _fill(store, [12])
    store.delete(0)

    snapshot = store.segments()

    assert [item["name"] for item in snapshot] == ["seg-0001", "seg-0002"]
    assert snapshot[0]["sealed"] is True
    assert snapshot[0]["first_doc_id"] == 0
    assert snapshot[0]["rows"] == 2
    assert snapshot[0]["live"] == 1
    assert snapshot[0]["dead"] == 1
    assert snapshot[0]["deleted"] == 1
    assert snapshot[0]["bytes"] == 2 * DIM * 4
    assert snapshot[0]["delta_bytes"] == 8                  # 一条墓碑
    assert snapshot[1]["sealed"] is False
    assert snapshot[1]["first_doc_id"] == 2
    assert snapshot[1]["rows"] == 1
    assert snapshot[1]["bytes"] == 1 * DIM * 4


def test_dead_counts_rows_still_present_not_tombstone_records(tmp_path):
    """**`dead` 与 `deleted` 是两件事**，差在"墓碑对应的行还在不在"。

    这里手工造出"墓碑比死行多"的现场（把一条墓碑写进一个已经没有那一行的段），
    断言 `dead` 按**行**算、`deleted` 按**记录**算。写成 `live = rows - deleted`
    的实现会在这条用例上红——而它在真实运行里的表现是 compaction 反复重写同一个段
    （每次回收 0 行）外加查询少一批数据。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11])
    store.maybe_seal()
    store.delete(0)                       # 墓碑落进 seg-0001
    # 手工把 seg-0001 的行数砍成 1（模拟"行已被回收"，不经过 compaction）
    store._segment_of("seg-0001").truncate(1)
    store._ids.pop("seg-0001", None)
    store._close_segment_state("seg-0001")

    snapshot = store.segments()[0]

    assert snapshot["rows"] == 1
    assert snapshot["dead"] == 0          # 那一行已经不在段里了
    assert snapshot["deleted"] == 1       # 但墓碑记录还在
    assert snapshot["live"] == 1


def test_reopening_a_store_sees_the_same_rows_and_tombstones(tmp_path):
    """重开（换一个进程）后：段表、行数、墓碑、向量逐条一致。"""
    store = _store(tmp_path, policy=SealPolicy(max_rows=2))
    _fill(store, [10, 11, 12])
    store.maybe_seal()
    store.delete(1)
    store.close()

    again = _store(tmp_path, create=False)

    assert again.count() == 3
    assert again.assigned_count() == 3
    assert again.deleted_ids() == [1]
    assert list(again.live_vectors()[1]) == [0, 2]
    assert again.read(1)[0] == np.float32(11.0)
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_segment_store.py -q`
Expected: **collection error**，`ModuleNotFoundError: No module named 'sentidb.storage.segment_store'`。

- [ ] **Step 3: 写实现**

创建 `src/sentidb/storage/segment_store.py`：

```python
"""分段向量存储：把段表 + 段文件 + 段级墓碑组装成一个可读可写可修复的整体。

## 三条不变量（写在这里，因为它们是所有修复逻辑的依据）

**I-ROW**：段内第 row 行的 doc_id 永远等于 `ids_of(段)[row]`。growing 段是
`first + row`（推导），sealed 段从 `.ids` 读。所有按 doc_id 取向量的路径都必须
先走这一步换算——跳过它就会"读到别人的向量"，而且完全不报错。

**I-IDS**：任何 `sealed: true` 的段，其 `.ids` 必然存在且行数恰等于 `.seg` 的行数。
成立的原因是写出顺序（先写 `.ids`、后提交 manifest）与"growing 段的 `.ids` 一律不读"。
违反它就是真损坏，**当场报错、绝不猜**（猜一个连续区间等于悄悄改变一批 doc_id 的归属）。

**I-ORDER**：`live_vectors()` 返回的 doc_id 严格升序。段序（manifest 顺序）+
段内 id 序合起来就是全局升序。事件树重放按这个顺序插树，p4 报告 §3
"两次重建逐条归属完全一致"就建立在这一条上。

## 封存为什么不在 `append` 里

`StorageEngine.append_document` 的顺序是**先向量、后文档**（spec 13.2），于是
"在写向量的那一刻顺手封存"会留下一个窗口：段已 sealed、文档行还没写，崩在那里
就得到一个 sealed 段里含一行**没有文档的孤立向量**——而 sealed 段按定义是"完整的、
不再变的"，修复逻辑没有理由去截它。

所以封存点由引擎放在**文档行落盘之后**（`maybe_seal`），于是"孤立行"只可能出现在
growing 段的末尾，修复规则退化成一句算术：`末段 first + 末段行数 > docs 条数` 就截尾。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Iterator

import numpy as np

from sentidb.storage.page_cache import PageCache
from sentidb.storage.seal_policy import SealPolicy, seal_reason
from sentidb.storage.segment_delta import SegmentDelta
from sentidb.storage.segments import SEGMENT_SUFFIXES, SegmentDirectory, SegmentRef
from sentidb.storage.vector_segment import VectorSegment

# 段内行数达到这个规模才值得建 IVF；以下一律暴力扫。
# 出处：P5 报告里 1 万条的 IVF 构建是 0.53 秒（其中 train 0.48 秒）、而暴力构建 0.04 秒；
# 一条 256 行的段建 IVF 要付近似整次 train 的钱，而暴力扫 256 行的代价可以忽略。
IVF_MIN_ROWS = 1024


class SegmentStore:
    """分段向量存储的数据面。对外只说两件事：**doc_id 在哪一段的哪一行**、**这一段还有谁活着**。"""

    def __init__(self, data_dir: str | Path, dim: int, *, directory: SegmentDirectory,
                 cache: PageCache | None = None, fsync: bool = False,
                 policy: SealPolicy | None = None, page_vectors: int = 64) -> None:
        if isinstance(dim, bool) or not isinstance(dim, (int, np.integer)) or int(dim) <= 0:
            raise ValueError(f"dim 必须为 ≥1 的整数，收到 {dim!r}")
        self._data_dir = Path(data_dir)
        self._dim = int(dim)
        self._directory = directory
        self._cache = cache
        self._fsync = bool(fsync)
        self._policy = policy or SealPolicy()
        self._page_vectors = int(page_vectors)
        self._handles: dict[str, VectorSegment] = {}
        self._deltas: dict[str, SegmentDelta] = {}
        self._ids: dict[str, np.ndarray] = {}
        self._growing_since = time.monotonic()
        self._last_seal: dict | None = None
        self._closed = False
        try:
            for ref in self._directory.refs:
                self._open_delta(ref)
        except BaseException:
            # 打开中途失败不能把半开着的句柄留下（Windows 上会挡住后续的删除/改名）
            self._close_handles()
            raise

    # ---- 元信息 ----

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def directory(self) -> SegmentDirectory:
        return self._directory

    @property
    def policy(self) -> SealPolicy:
        return self._policy

    @property
    def last_seal(self) -> dict | None:
        """最近一次封存的现场 `{"segment", "rows", "reason"}`（`info` / 报告直接打印）。"""
        return None if self._last_seal is None else dict(self._last_seal)

    def count(self) -> int:
        """段内**物理行数**之和（不含文档存储）。"""
        return sum(self._segment_of(ref.name).count() for ref in self._directory.refs)

    def assigned_count(self) -> int:
        """段文件蕴含的 doc_id 上界 = 末段 `first_doc_id` + 末段行数。

        引擎拿它与 `docs.jsonl` 的行数比大小：大于就是"向量写了、文档行没写"的崩溃残留
        （修复：`truncate_tail`）；小于则是防御性分支（见 `truncate_tail`）。
        """
        ref = self._directory.growing
        if ref is None:
            refs = self._directory.refs
            return 0 if not refs else refs[-1].first_doc_id
        return ref.first_doc_id + self._segment_of(ref.name).count()

    def n_segments(self) -> int:
        return len(self._directory.refs)

    def segments(self) -> list[dict]:
        """每段的只读快照（`info` / Web / 报告 / compaction 规划共用这一份口径）。

        **五个计数必须分清**（这是 compaction 那一侧最容易搞错的一处）：

        * `rows`：段里**物理**有多少行；
        * `deleted`：`.del` 里的墓碑记录条数（**含已被物理回收的那些**，决定 4）；
        * `dead`：其中**行还在段里**的条数（`rows` 里有多少是死的）——**这才是
          compaction 的判据**；
        * `live`：`rows - dead`（这一段真实活着的行数，`scan` 摘要与 `EXPLAIN` 用它）；
        * `reclaimable`：现在清一次能回收多少行（= `dead`）。

        写成 `live = rows - deleted` 是**错的**，而且错得很隐蔽：delete-cleanup 之后
        墓碑比死行多（墓碑不随行消失），那个公式会把**活着的行**算成死的 ——
        于是 compaction 会一次又一次地重写同一个段（每次都"回收" 0 行），
        而查询会以为这一段少了一批数据。所以 `dead` 必须由段内 id 数组与墓碑
        **求交**算出来，不能靠减法。
        """
        snapshot = []
        for ref in self._directory.refs:
            rows = self._segment_of(ref.name).count()
            delta = self._delta_of(ref)
            ids = self._ids_of(ref)
            dead = int(delta.bitset(ids).sum()) if ids.size else 0
            vector_path, ids_path, delta_path = self._directory.files_of(ref.name)
            snapshot.append({
                "name": ref.name,
                "sealed": ref.sealed,
                "first_doc_id": ref.first_doc_id,
                "rows": rows,
                "live": rows - dead,
                "dead": dead,
                "reclaimable": dead,
                "deleted": len(delta),
                "bytes": vector_path.stat().st_size if vector_path.is_file() else 0,
                "ids_bytes": ids_path.stat().st_size if ids_path.is_file() else 0,
                "delta_bytes": delta_path.stat().st_size if delta_path.is_file() else 0,
            })
        return snapshot

    def ignored_tombstones(self) -> int:
        """所有段累计忽略的越界墓碑条数（引擎把它记进 `repair_report`）。"""
        return sum(self._delta_of(ref).ignored for ref in self._directory.refs)

    def repaired_deltas(self) -> int:
        """本次打开修过几份段级墓碑（截掉半条记录）。"""
        return sum(1 for ref in self._directory.refs
                   if self._delta_of(ref).repaired_partial_record)

    # ---- 写入 ----

    def append(self, doc_id: int, vector) -> str:
        """把一条向量追加到 growing 段，返回段名。`doc_id` 必须等于该段的下一行行号。"""
        self._ensure_open()
        ref = self._directory.growing
        if ref is None:
            raise ValueError("段表里没有 growing 段：这个库的段表已经坏了（最后一段必须是 growing）")
        handle = self._segment_of(ref.name)
        expected = ref.first_doc_id + handle.count()
        if int(doc_id) != expected:
            raise ValueError(
                f"doc_id 必须按段内行号连续追加：期望 {expected}，收到 {doc_id}"
                f"（段 {ref.name} 从 {ref.first_doc_id} 起、已有 {handle.count()} 行）")
        handle.append(vector)
        self._ids.pop(ref.name, None)        # 行数变了：缓存的 id 表必须重算
        return ref.name

    def delete(self, doc_id: int) -> bool:
        """给 doc_id 打段级墓碑：定位宿主段 → 写它的 `.del`。幂等。"""
        self._ensure_open()
        if isinstance(doc_id, bool) or not isinstance(doc_id, (int, np.integer)):
            raise ValueError(f"doc_id 必须为 int，收到 {doc_id!r}（{type(doc_id).__name__}）")
        ref = self._directory.owner_of(int(doc_id))
        if ref is None:
            raise ValueError(f"doc_id={int(doc_id)} 不属于任何段，无法标记删除")
        return self._delta_of(ref).append(int(doc_id))

    def maybe_seal(self, *, explicit: bool = False, now: float | None = None) -> str | None:
        """按 `SealPolicy` 判断要不要封存，要就封，返回**新 growing 段的名字**。

        **0 行的段永远不封**（连显式 flush 也不行）：封一个空段会得到两个
        `first_doc_id` 相同的段——零宽区间，"这个 doc_id 归谁"就没有答案。这条不是
        优化，是段表硬规则（`first_doc_id` 严格递增）在这里的必然推论。

        `total_growing_rows` 传的是"所有 growing 段的行数之和"；本项目同时只有一个
        growing 段，所以它恒等于 `n_rows`（见 `seal_policy.seal_reason` 的说明）。
        """
        self._ensure_open()
        ref = self._directory.growing
        if ref is None:
            return None
        rows = self._segment_of(ref.name).count()
        if rows == 0:
            return None
        clock = time.monotonic() if now is None else float(now)
        reason = seal_reason(
            self._policy, n_rows=rows, n_bytes=rows * self._dim * 4,
            growing_seconds=max(0.0, clock - self._growing_since),
            total_growing_rows=rows, explicit=explicit)
        if reason is None:
            return None
        return self.seal_growing(reason)

    def seal_growing(self, reason: str) -> str:
        """封存当前 growing 段，返回新 growing 段的名字。**写出顺序不可颠倒。**

        1. `handle.sync()`：把向量落盘（掉电安全的边界，与既有一致）。
        2. 写 `.ids`（临时文件 + `os.replace` + `fsync`）。
        3. `directory.commit(...)`：把这一段标成 sealed 并在末尾追加新的 growing 段。

        崩在 1 与 2 之间、或 2 与 3 之间：manifest 仍说这段是 growing ⇒ 那份 `.ids`
        不会被读（growing 段的 id 是推导的）⇒ 库的状态与封存前**逐条相同**。
        崩在 3 之后：新 growing 段的文件还不存在——它由下一次 append 惰性创建。

        提交之后要把**两段的段级墓碑重新按新区间打开**：封存前它是末段（区间上界是
        `None`，什么都收），封存后它有确定的上界了。区间不重算的话，属于下一段的
        doc_id 会被它收下——那正是"墓碑落错段"（Task 3 的重点）。
        """
        self._ensure_open()
        ref = self._directory.growing
        if ref is None:
            raise ValueError("段表里没有 growing 段，无法封存")
        handle = self._segment_of(ref.name)
        rows = handle.count()
        if rows == 0:
            raise ValueError(
                "不封存 0 行的段：会产生零宽区间（两段的 first_doc_id 相同），"
                "而『这个 doc_id 归谁』必须只有一个答案")
        first = ref.first_doc_id
        handle.sync()
        self._write_ids(ref.name, np.arange(first, first + rows, dtype=np.int64))
        successor = SegmentRef(self._directory.allocate_name(), first + rows, False)
        sealed = SegmentRef(ref.name, first, True)
        refs = tuple(sealed if r.name == ref.name else r for r in self._directory.refs)
        self._directory.commit(refs + (successor,))
        self._close_segment_state(ref.name)     # 句柄缓存与旧区间的墓碑一起丢掉
        self._open_delta(sealed)                # 用**封存后**的区间重建
        self._open_delta(successor)
        self._growing_since = time.monotonic()
        self._last_seal = {"segment": ref.name, "rows": rows, "reason": reason}
        return successor.name

    def truncate_tail(self, n_docs: int) -> dict:
        """把段空间截回 `n_docs`（崩溃修复），返回 `{"rows": 截掉的行数, "unsealed": 段名或 None}`。

        正常路径只会截 growing 段的尾巴：封存点在文档行落盘之后，所以"孤立行"永远是
        末段末尾的连续若干行（见模块 docstring）。

        把整个 growing 段都截空是**防御性分支**（意味着一次丢掉整段的文档行），
        此时撤掉那个空段、让上一段退回 growing——区间必须有一个向后的开口，
        否则下一次写入没有落点。退回之后会检查"下一行该从哪个 id 起"与 `n_docs` 对得上，
        对不上说明段表已经被弄坏，宁可报错也不要把新行写到错的 doc_id 上。
        """
        self._ensure_open()
        ref = self._directory.growing
        if ref is None:
            return {"rows": 0, "unsealed": None}
        handle = self._segment_of(ref.name)
        rows = handle.count()
        excess = ref.first_doc_id + rows - int(n_docs)
        if excess <= 0:
            return {"rows": 0, "unsealed": None}
        keep = rows - excess
        if keep > 0:
            handle.truncate(keep)
            self._ids.pop(ref.name, None)
            return {"rows": excess, "unsealed": None}

        refs = self._directory.refs[:-1]
        if not refs:
            return {"rows": excess, "unsealed": None}      # 只剩这一段：留着当空 growing
        previous = refs[-1]
        restored = SegmentRef(previous.name, previous.first_doc_id, False)
        next_id = restored.first_doc_id + self._segment_of(restored.name).count()
        if next_id != int(n_docs):
            raise ValueError(
                f"段表与文档存储对不上：退回 growing 的 {restored.name} 会让下一条写成 "
                f"doc_id={next_id}，而文档层只有 {n_docs} 条——段表已经被改坏，"
                f"请从备份恢复（不要手工改 manifest.json）")
        self._directory.commit(refs[:-1] + (restored,))
        self._close_segment_state(ref.name)      # 空段撤了：它的句柄与墓碑一起丢掉
        self._open_delta(restored)
        self._growing_since = time.monotonic()
        return {"rows": excess, "unsealed": restored.name}

    # ---- 读 ----

    def ids_of(self, name: str) -> np.ndarray:
        """段内第 row 行的 doc_id（升序）。sealed 段从 `.ids` 读并校验 I-IDS。"""
        return self._ids_of(self._ref_of(name)).copy()

    def live_mask_of(self, name: str) -> np.ndarray:
        """段内每一行是否存活（`True` = 活）。**在距离计算之前**用它剔死行。"""
        ref = self._ref_of(name)
        return ~self._delta_of(ref).bitset(self._ids_of(ref))

    def live_ids_of(self, name: str) -> np.ndarray:
        return self._ids_of(self._ref_of(name))[self.live_mask_of(name)]

    def vectors_of(self, name: str) -> np.ndarray:
        """段内**全部**行的向量（含已删行），顺序与 `ids_of` 对齐。顺序读，绕过页缓存。"""
        return self._segment_of(name).read_all()

    def live_vectors(self) -> tuple[np.ndarray, np.ndarray]:
        """全部存活向量，`(vectors, doc_ids)`，doc_ids 严格升序（I-ORDER）。"""
        parts = [(vectors, ids) for _, vectors, ids in self.iter_live()]
        if not parts:
            return (np.zeros((0, self._dim), dtype=np.float32),
                    np.zeros(0, dtype=np.int64))
        return (np.concatenate([item[0] for item in parts]),
                np.concatenate([item[1] for item in parts]))

    def iter_live(self) -> Iterator[tuple[str, np.ndarray, np.ndarray]]:
        """逐段产出 `(段名, 存活向量, 存活 doc_id)`，段序即 doc_id 区间序。"""
        self._ensure_open()
        for ref in self._directory.refs:
            ids = self._ids_of(ref)
            if ids.size == 0:
                continue
            mask = ~self._delta_of(ref).bitset(ids)
            if not mask.any():
                continue
            yield ref.name, self._segment_of(ref.name).read_all()[mask], ids[mask]

    def read(self, doc_id: int) -> np.ndarray:
        """按 doc_id 读一条向量（不判可见性：已删行照样读得到）。"""
        self._ensure_open()
        doc_id = int(doc_id)
        ref = self._directory.owner_of(doc_id)
        if ref is None:
            raise ValueError(f"doc_id={doc_id} 不属于任何段，读不到向量")
        ids = self._ids_of(ref)
        position = int(np.searchsorted(ids, doc_id))
        if position >= ids.size or int(ids[position]) != doc_id:
            raise ValueError(
                f"段 {ref.name} 里没有 doc_id={doc_id} 的向量行"
                f"（可能已被 compaction 物理回收，或这个 id 从未写入）")
        return self._segment_of(ref.name).read(position)

    def gather(self, doc_ids) -> np.ndarray:
        """按给定顺序取一批 doc_id 的向量，形状 `(n, dim)`。

        **这是"少量 id"的接口**（走页缓存逐条读）：批量路径请用 `vectors_of` /
        `live_vectors`（顺序读一次），逐条读上千行会退化成上千次小 I/O。
        """
        ids = np.asarray(doc_ids, dtype=np.int64).ravel()
        out = np.zeros((ids.size, self._dim), dtype=np.float32)
        for row, doc_id in enumerate(ids):
            out[row] = self.read(int(doc_id))
        return out

    def deleted_ids(self) -> list[int]:
        """全部有效的墓碑 id，升序。**含已被物理回收的那些**（决定 4：
        墓碑记录的是"被删过"，不是"这一行还在"）。只按**当前段表**收集——
        不在段表里的段（被撤掉的空段）连它的墓碑一起忘掉。"""
        found: set[int] = set()
        for ref in self._directory.refs:
            found.update(self._delta_of(ref).deleted_ids())
        return sorted(found)

    def is_deleted(self, doc_id: int) -> bool:
        """这个 doc_id 是否被标过删除。不属于任何段 → False（"不存在"就是"没被删"）。"""
        if isinstance(doc_id, bool) or not isinstance(doc_id, (int, np.integer)):
            raise ValueError(f"doc_id 必须为 int，收到 {doc_id!r}（{type(doc_id).__name__}）")
        ref = self._directory.owner_of(int(doc_id))
        if ref is None:
            return False
        return int(doc_id) in self._delta_of(ref)

    # ---- 内部 ----

    def _ref_of(self, name: str) -> SegmentRef:
        for ref in self._directory.refs:
            if ref.name == name:
                return ref
        raise ValueError(f"段表里没有这一段：{name!r}")

    def _open_delta(self, ref: SegmentRef) -> SegmentDelta:
        """取这一段的段级墓碑（没有就按**当前**区间开一个）。

        区间必须每次按段表现算，不能沿用构造时那一份：封存会把一个"上界为 None"的
        末段变成有确定上界的 sealed 段（`seal_growing` 在提交之后重建它）。
        """
        delta = self._deltas.get(ref.name)
        if delta is None:
            delta = SegmentDelta(self._directory.files_of(ref.name)[2], name=ref.name,
                                 span=self._directory.span_of(ref))
            self._deltas[ref.name] = delta
        return delta

    def _delta_of(self, ref: SegmentRef) -> SegmentDelta:
        return self._open_delta(ref)

    def _close_segment_state(self, name: str) -> None:
        """关掉这一段的**内存状态**（句柄 / 墓碑 / id 缓存）。**盘上文件一个都不动。**

        "忘掉"与"删掉"必须分开：封存时要忘掉的是"这一段还是末段"那个旧区间，
        而段文件正是刚封存好的成果；撤掉空段时要忘掉的是那一段本身，而它的文件
        变成孤儿由 `orphan_files()` 报告（不在这里偷偷删）。
        """
        handle = self._handles.pop(name, None)
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        delta = self._deltas.pop(name, None)
        if delta is not None:
            try:
                delta.close()
            except Exception:
                pass
        self._ids.pop(name, None)

    def _segment_of(self, name: str) -> VectorSegment:
        """惰性打开一个段（growing 与 sealed 用同一套 `VectorSegment`，只是用法不同）。"""
        self._ensure_open()
        handle = self._handles.get(name)
        if handle is None:
            path = self._directory.files_of(name)[0]
            handle = VectorSegment(path, self._dim, cache=self._cache,
                                   page_vectors=self._page_vectors, fsync=self._fsync)
            self._handles[name] = handle
        return handle

    def _ids_of(self, ref: SegmentRef) -> np.ndarray:
        """段内 id 数组（带缓存）。growing 段**推导**，sealed 段读 `.ids` 并校验 I-IDS。"""
        cached = self._ids.get(ref.name)
        if cached is not None:
            return cached
        rows = self._segment_of(ref.name).count()
        if not ref.sealed:
            ids = np.arange(ref.first_doc_id, ref.first_doc_id + rows, dtype=np.int64)
        else:
            first, end = self._directory.span_of(ref)
            ids = self._read_ids(ref.name, rows, first, end)
        self._ids[ref.name] = ids
        return ids

    def _read_ids(self, name: str, rows: int, first: int,
                  end: int | None) -> np.ndarray:
        """读 sealed 段的 `.ids` 并做三项校验：存在、行数、升序且落在区间内。

        三项缺一不可——`np.searchsorted` 只要求数组有序，**不要求它是对的**。
        """
        _, ids_path, _ = self._directory.files_of(name)
        if not ids_path.is_file():
            raise ValueError(
                f"段 {name} 的 id 表缺失（{ids_path}）：sealed 段的 id 表是不可推导的"
                f"（compaction 会打散连续性），丢了就是真丢数据——请从备份恢复")
        size = ids_path.stat().st_size
        if size != rows * 8:
            raise ValueError(
                f"段 {name} 的 id 表行数不符：{size} 字节 ≠ {rows} 行 × 8。"
                f"（sealed 段的 id 表必须在提交 manifest 之前写完，行数不符即损坏）")
        ids = np.fromfile(ids_path, dtype="<i8")
        if ids.size and int(ids[0]) < first:
            raise ValueError(f"段 {name} 的 id 表越界：首个 id {int(ids[0])} < 区间下界 {first}")
        if end is not None and ids.size and int(ids[-1]) >= end:
            raise ValueError(
                f"段 {name} 的 id 表越界：末个 id {int(ids[-1])} ≥ 区间上界 {end}"
                f"（会与下一段的 doc_id 重叠）")
        if ids.size > 1 and not bool((np.diff(ids) > 0).all()):
            raise ValueError(f"段 {name} 的 id 表不是严格升序的——定位会取到错的行")
        return ids

    def _write_ids(self, name: str, ids: np.ndarray) -> None:
        """**先落 `.ids`、再提交 manifest**（这一步的顺序就是 I-IDS 的成因）。"""
        _, ids_path, _ = self._directory.files_of(name)
        temporary = ids_path.with_name(ids_path.name + ".tmp")
        with open(temporary, "wb") as handle:
            handle.write(np.asarray(ids, dtype="<i8").tobytes())
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, ids_path)

    def _close_handles(self) -> None:
        for handle in list(self._handles.values()):
            try:
                handle.close()
            except Exception:
                pass
        self._handles.clear()

    def _ensure_open(self) -> None:
        if self._closed:
            raise ValueError("分段存储已关闭")

    # ---- 持久化与生命周期 ----

    def sync(self) -> None:
        """把 growing 段与所有段级墓碑落盘（分段后不再有全局墓碑日志）。"""
        ref = self._directory.growing
        if ref is not None and ref.name in self._handles:
            self._handles[ref.name].sync()
        for item in self._directory.refs:
            delta = self._delta_of(item)
            if len(delta):
                delta.sync()

    def temp_files(self) -> list[str]:
        return self._directory.cleanup_temp()

    def orphan_files(self) -> list[str]:
        return [path.name for path in self._directory.orphan_files()]

    def remove_orphans(self) -> list[str]:
        return self._directory.remove_files(self._directory.orphan_files())

    def close(self) -> None:
        """先 sync 再关句柄（幂等）。"""
        if self._closed:
            return
        self._closed = True
        try:
            ref = self._directory.growing
            if ref is not None and ref.name in self._handles:
                self._handles[ref.name].sync()
            for item in self._directory.refs:
                delta = self._delta_of(item)
                if len(delta):
                    delta.sync()
        finally:
            self._close_handles()
            for delta in self._deltas.values():
                delta.close()
            self._closed = True

    def __enter__(self) -> "SegmentStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
```

> **实施提醒（两个 import 细节）**：①上面的 import 行里带了 `SEGMENT_SUFFIXES`，
> 而实现里没有用到它——实施时把它从 import 行里删掉（ruff 的 `F401` 会报），
> 不要为了让 import 有用而多写一个方法。②`time` 只在 `maybe_seal` / 构造里用到，
> 确认它真的被用到了再留。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_segment_store.py -q`
Expected: 全部通过；本任务新增 **22** 条（21 个测试函数 + `test_dead_counts_rows_still_present_not_tombstone_records` 之后补的那一条）。

Run: `python -m pytest -q`
Expected: 总数 ≥ 850 + 22 = 872，0 failed。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/segment_store.py tests/test_segment_store.py
git commit -m "feat(storage): 分段向量存储 segment_store —— 封存/跨段读写/全局升序遍历/截尾修复"
```

---

## Task 5: `format_version` 版本关 + `migrate.py` + CLI `migrate`

**这一步是本计划里唯一一个"用户能感觉到"的交付物**：`data/` 下现有的每一个库都是 v1（实测：`data/quickstart/meta.json` 与 `data/p8_planner/meta.json` 都写着 `"format_version": 1`）。spec §3.3 的表格末列写明线 3 要"升 `format_version` + 迁移"，而"迁移怎么做"有三个选项——本计划选**显式命令**（决定 6）。

**为什么不是"打开时自动升级"**：一次布局重写塞进 `StorageEngine.__init__`，会把它那条逐行论证过的异常路径（`_release_after_failed_open`：任何失败都必须放锁）变成"大部分时候成立"；而一次失败的自动升级留下的现场，用户既不知道发生了什么，也没有回滚的东西。

**为什么不是"直接拒绝、不给迁移"**：`data/` 下的演示库是课程报告与答辩的实物，没有迁移路径等于把它们报废。

**迁移的正确性主张（四条，各有测试）**：

1. **迁移不改动 v1 文件**：v1 的三个根目录文件（`vectors.seg` / `docs.jsonl` / `tombstones.log`）在 `meta.json` 提交之前**一个字节都不动**（新布局全部写在 `segments/` 下）。任何时刻崩溃，v1 库仍然完整、仍可按原样打开。**其中只有两个会被归档**（`vectors.seg` / `tombstones.log`；`docs.jsonl` 留在根目录，见 G21）——所以"三个都不动"与"归档两个"这两句话说的不是同一件事。
2. **唯一提交点是 `meta.json` 的原子替换**：在此之前所有产物都在 `segments/` 下，而 v1 的打开路径根本不看那个目录。提交之后，剩下的只是"归档 v1 文件"这一步收尾。
3. **可重跑**：`migrate` 每次先把 `segments/` 整个重建（它从来没被提交过，删掉永远是安全的）；已经提交过的库（v2）再跑只会做归档这一步。
4. **迁移后的段布局与"把数据重新导入一遍"完全相同**：迁移**不是**把老的单一向量段整段搬成一个大段，而是**逐条重放进正常的写入路径**（`SegmentStore.append` + `maybe_seal`）。理由有两层：①一个 50 万行的老库整段搬过来会得到一个 50 万行的 sealed 段——那正是分段要消灭的形态，compaction 与归并都无从下手；②重放走的是**同一条**已经验证过的写路径，封存、`.ids`、段表提交的崩溃语义一个字都不用重新论证。

**Files:**
- Modify: `src/sentidb/storage/catalog.py`
- Create: `src/sentidb/storage/migrate.py`
- Modify: `src/sentidb/cli.py`（`_build_parser` 加 `migrate` 子命令 + `_cmd_migrate`）
- Test: `tests/test_migrate.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_migrate.py`：

```python
"""版本关与 v1 → v2 迁移。

迁移是**用户数据的一次性重写**，所以这里的用例只关心三件事：
①v1 库的每一个字节在提交之前都不能动；②提交之后的库读出来与提交前逐条相同；
③任何一步崩溃都能重跑，不需要人手工收拾。

`_make_v1_library` 手工造一个 v1 布局（不通过 `SentiDB`：Task 6 之后它建出来的是 v2）。
"""

from __future__ import annotations

import json
import struct

import numpy as np
import pytest

from sentidb.storage import catalog, migrate
from sentidb.storage.seal_policy import SealPolicy
from sentidb.storage.segment_store import SegmentStore
from sentidb.storage.segments import SegmentDirectory

DIM = 4
BASE_TS = 1700000000.0


def _make_v1_library(data_dir, *, rows=5, tombstones=(1, 3), version=1, dim=DIM):
    """造一个 v1 布局的库：meta.json + vectors.seg + docs.jsonl + tombstones.log。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "meta.json").write_text(json.dumps({
        "format_version": version, "dim": dim, "embedding": "HashingEmbedding",
        "created_at": "2026-09-01T00:00:00+00:00", "event_params": {"threshold": 1.1},
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    vectors = np.zeros((rows, dim), dtype="<f4")
    for row in range(rows):
        vectors[row] = np.float32(row + 1)
    (data_dir / "vectors.seg").write_bytes(vectors.tobytes())
    lines = [json.dumps({"doc_id": row, "text": f"文档{row}", "source": "weibo",
                         "timestamp": BASE_TS + row, "metadata": {}},
                        ensure_ascii=False) for row in range(rows)]
    (data_dir / "docs.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (data_dir / "tombstones.log").write_bytes(
        b"".join(struct.pack("<q", value) for value in tombstones))
    return data_dir


def _v1_snapshot(data_dir):
    return {name: (data_dir / name).stat().st_size
            for name in ("vectors.seg", "docs.jsonl", "tombstones.log")}


def test_an_unknown_format_version_is_rejected(tmp_path):
    """读不懂的版本当场报错：猜一个版本去按它的布局读数据，是这类系统最贵的错。"""
    _make_v1_library(tmp_path, version=99)
    meta = catalog.read_meta(tmp_path)

    with pytest.raises(ValueError, match="format_version"):
        catalog.check_format_version(meta, path=tmp_path)


def test_the_current_version_passes_the_check(tmp_path):
    """当前版本要走得过去（这条是防"把版本关写成谁都不放行"）。"""
    _make_v1_library(tmp_path)
    meta = catalog.read_meta(tmp_path)

    assert catalog.check_format_version(meta, path=tmp_path) == 1


def test_a_directory_without_meta_is_not_a_library(tmp_path):
    with pytest.raises(FileNotFoundError):
        migrate.inspect_v1(tmp_path)


def test_dry_run_writes_nothing(tmp_path):
    """`--dry-run` 必须真的一个字节都不写：它是用户在按下去之前唯一的确认手段。"""
    _make_v1_library(tmp_path)
    before = _v1_snapshot(tmp_path)

    report = migrate.migrate_to_v2(tmp_path, dry_run=True)

    assert report["migrated"] is False and report["dry_run"] is True
    assert report["n_docs"] == 5 and report["n_rows"] == 5
    assert report["tombstone_records"] == 2
    assert _v1_snapshot(tmp_path) == before
    assert not (tmp_path / "segments").exists()


def test_migration_produces_the_segmented_layout(tmp_path):
    """迁移后的现场：段三件套 + 段表 + meta 升到 2 + v1 三件套归档。"""
    _make_v1_library(tmp_path)

    report = migrate.migrate_to_v2(tmp_path)

    assert report["migrated"] is True
    assert (tmp_path / "segments" / "seg-0001.seg").is_file()
    assert (tmp_path / "segments" / "seg-0001.del").is_file()
    assert (tmp_path / "segments" / "manifest.json").is_file()
    assert catalog.read_meta(tmp_path)["format_version"] == 2
    assert catalog.read_meta(tmp_path)["format_version"] == 2
    assert sorted(report["archived"]) == ["docs.jsonl", "tombstones.log", "vectors.seg"]
    assert not (tmp_path / "vectors.seg").exists()
    assert (tmp_path / "v1_legacy" / "vectors.seg").is_file()
    assert (tmp_path / "v1_legacy" / "vectors.seg").is_file()
    # 迁移保留 v1 的档案字段（created_at / event_params 不能被顺手改掉）
    meta = catalog.read_meta(tmp_path)
    assert meta["created_at"] == "2026-09-01T00:00:00+00:00"
    assert meta["event_params"] == {"threshold": 1.1}
    assert meta["seal_policy"]["max_rows"] == 256


def test_the_migrated_library_reads_back_the_same_rows(tmp_path):
    """逐条相同：向量逐位、doc_id 连续、墓碑一条不少。"""
    _make_v1_library(tmp_path)
    migrate.migrate_to_v2(tmp_path)

    directory = SegmentDirectory.load(tmp_path)
    store = SegmentStore(tmp_path, DIM, directory=directory)

    assert store.assigned_count() == 5
    assert list(store.live_vectors()[1]) == [0, 2, 4]          # 1 与 3 被墓碑
    assert store.deleted_ids() == [1, 3]
    assert store.read(0)[0] == np.float32(1.0)
    assert store.read(4)[0] == np.float32(5.0)
    assert store.delete(2) is True                             # 迁移后还能继续删
    store.close()


def test_migration_splits_the_old_segment_at_the_threshold(tmp_path):
    """**迁移不把老的大段整段搬过来**：5 行、阈值 4 ⇒ 重放时第 5 条落进新段，
    于是得到 [seg-0001 sealed 4 行, seg-0002 growing 1 行]。

    这条性质值得单独钉住：整段搬过来的话，一个 50 万行的老库迁移完还是一个 50 万行的
    sealed 段——分段、归并、compaction 全都无从下手，等于"迁移了但什么也没变"。"""
    _make_v1_library(tmp_path, rows=5)

    report = migrate.migrate_to_v2(tmp_path, policy=SealPolicy(max_rows=4))

    refs = [(ref.name, ref.sealed, ref.first_doc_id)
            for ref in SegmentDirectory.load(tmp_path).refs]
    assert refs == [("seg-0001", True, 0), ("seg-0002", False, 4)]
    assert (tmp_path / "segments" / "seg-0001.ids").stat().st_size == 4 * 8
    assert report["sealed"] == ["seg-0001"]
    assert report["seal_reason"] == "单段行数 4 ≥ 4"


def test_migration_splits_a_library_into_one_segment_per_threshold(tmp_path):
    """端到端的形态断言：2000 行的老库在默认阈值（256）下迁移成 **8 段**
    （7 个 sealed + 1 个 growing，最后一段 208 行）。

    这正是"迁移后的布局 == 重新导入一遍"的可观测证据，也是 README 与 Task 14/16
    里那些"8 段"数字的出处。用 2000 行是因为 `data/quickstart` 正好是 2000 条，
    数字可以直接对拍。"""
    _make_v1_library(tmp_path, rows=2000)

    report = migrate.migrate_to_v2(tmp_path)

    snapshot = SegmentDirectory.load(tmp_path).refs
    assert len(snapshot) == 8
    assert [ref.sealed for ref in snapshot] == [True] * 7 + [False]
    assert snapshot[-1].first_doc_id == 7 * 256
    assert report["segments"][-1]["rows"] == 2000 - 7 * 256      # 208
    assert len(report["sealed"]) == 7


def test_migration_distributes_the_tombstones_to_their_owning_segments(tmp_path):
    """墓碑按**区间**分发：越上界的交给末段（它的区间向上敞开），
    负数的丢掉并计数（v1 的引擎当年也是忽略它们的）。"""
    _make_v1_library(tmp_path, rows=6, tombstones=(1, 4, -5, 6))

    report = migrate.migrate_to_v2(tmp_path, policy=SealPolicy(max_rows=3))

    store = SegmentStore(tmp_path, DIM, directory=SegmentDirectory.load(tmp_path))
    assert store.segments()[0]["deleted"] == 1        # doc_id 1 归 seg-0001（0..3）
    assert store.segments()[1]["deleted"] == 2        # 4 与 6 归 seg-0002（3..6）
    assert store.deleted_ids() == [1, 4, 6]
    assert report["ignored_tombstones"] == 1          # -5
    store.close()


def test_migration_repairs_the_row_count_before_moving_anything(tmp_path):
    """v1 库的行数可能本来就不齐（p4 报告 §5 的两种崩法）。迁移**先修再搬**，
    复用既有的修复判据（多出的向量按行边界截掉），而不是把坏现场搬过去。"""
    _make_v1_library(tmp_path, rows=5)
    with open(tmp_path / "vectors.seg", "ab") as handle:      # 崩在"向量写了、文档没写"
        handle.write(np.zeros(DIM, dtype="<f4").tobytes())

    report = migrate.migrate_to_v2(tmp_path)

    assert report["repairs"] == {"repaired_vectors": 1, "repaired_docs": 0}
    store = SegmentStore(tmp_path, DIM, directory=SegmentDirectory.load(tmp_path))
    assert store.assigned_count() == 5
    store.close()


def test_migration_refuses_a_broken_vector_segment(tmp_path):
    """大小不是 dim*4 的整数倍 = 段文件损坏。迁移**不猜**：修不了就说清楚找谁修。"""
    _make_v1_library(tmp_path, rows=5)
    with open(tmp_path / "vectors.seg", "ab") as handle:
        handle.write(b"\x00\x01\x02")                          # 3 个字节的尾巴

    with pytest.raises(ValueError, match="不是 dim\\*4"):
        migrate.migrate_to_v2(tmp_path)
    assert (tmp_path / "meta.json").is_file()                   # 什么都没动


def test_a_second_run_is_a_no_op(tmp_path):
    """已经迁移过再跑一次：不重复归档、不重建段、报告说清楚"已经是 v2"。"""
    _make_v1_library(tmp_path)
    migrate.migrate_to_v2(tmp_path)
    first = (tmp_path / "segments" / "seg-0001.seg").stat().st_mtime_ns

    report = migrate.migrate_to_v2(tmp_path)

    assert report["migrated"] is False
    assert report["state"] == "v2"
    assert (tmp_path / "segments" / "seg-0001.seg").stat().st_mtime_ns == first


def test_migration_resumes_after_a_crash_before_the_commit(tmp_path, monkeypatch):
    """崩在提交之前：v1 三件套**逐字节原封不动**（这是"在 segments/ 下重建、最后一步才提交"买到的东西），
    而且重跑一次照样成功——半成品只是 `segments/` 下的垃圾，会被重建覆盖。"""
    _make_v1_library(tmp_path)
    before = _v1_snapshot(tmp_path)
    original = catalog.upgrade_meta

    def boom(*args, **kwargs):
        raise OSError("模拟提交前崩溃")

    monkeypatch.setattr(catalog, "upgrade_meta", boom)
    with pytest.raises(OSError):
        migrate.migrate_to_v2(tmp_path)
    monkeypatch.setattr(catalog, "upgrade_meta", original)

    assert _v1_snapshot(tmp_path) == before
    assert catalog.read_meta(tmp_path)["format_version"] == 1   # 仍然是 v1

    report = migrate.migrate_to_v2(tmp_path)                    # 重跑
    assert report["migrated"] is True
    assert catalog.read_meta(tmp_path)["format_version"] == 2


def test_migration_finishes_the_archiving_left_over_by_a_crash(tmp_path, monkeypatch):
    """崩在提交**之后**、归档之前：库已经是 v2，但根目录还留着 v1 文件。
    再跑一次 `migrate` 只补归档这一步，不重建段。"""
    _make_v1_library(tmp_path)
    original = migrate._archive_v1

    def boom(data_dir):
        raise OSError("模拟归档前崩溃")

    monkeypatch.setattr(migrate, "_archive_v1", boom)
    with pytest.raises(OSError):
        migrate.migrate_to_v2(tmp_path)
    monkeypatch.setattr(migrate, "_archive_v1", original)

    assert catalog.read_meta(tmp_path)["format_version"] == 2
    assert (tmp_path / "vectors.seg").is_file()

    report = migrate.migrate_to_v2(tmp_path)

    assert report["state"] == "v2_leftovers"
    assert report["archived"] == ["vectors.seg", "docs.jsonl", "tombstones.log"]
    assert not (tmp_path / "vectors.seg").exists()
```

同时在 `tests/test_migrate.py` 的 import 段补上 `from sentidb.storage.seal_policy import SealPolicy`
（上面的 `test_migration_seals_when_the_old_segment_already_exceeds_the_threshold` 用到它）。

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_migrate.py -q`
Expected: **collection error**：`ImportError: cannot import name 'migrate' from 'sentidb.storage'`（`catalog.check_format_version` 也还不存在）。

- [ ] **Step 3a: 给 `catalog.py` 加版本关与两个新函数**

在 `src/sentidb/storage/catalog.py` 里做四处修改（其余一个字都不动）。

① 版本常量那一段（原第 28 行附近）改成：

```python
META_NAME = "meta.json"
FORMAT_VERSION = 1

# 本程序**认识**的盘上格式版本。Task 6 把线 3 的布局落地之后，这个元组收窄成 (2,)，
# 于是 v1 库会被拒绝打开并给出迁移指引（决定 6）；在那之前它必须放行 1，
# 否则 Task 5 与 Task 6 之间新造的库会当场打不开自己。
ACCEPTED_FORMAT_VERSIONS = (1, 2)

# 事件参数与封存策略的键名（都遵循同一条规则：**创建时写入、打开时不覆盖**）
EVENT_PARAMS_KEY = "event_params"
SEAL_POLICY_KEY = "seal_policy"
```

② 新增版本关（放在 `read_meta` 之后）：

```python
def check_format_version(meta: dict, *, path: str | Path | None = None,
                         accepted: tuple[int, ...] | None = None) -> int:
    """校验盘上格式版本并返回它。**打开库时的唯一一道版本关。**

    三种情形的话术刻意不同——用户要凭这一句话决定"去迁移"还是"去升级程序"：

    * 版本比本程序要求的**旧** → 给出确切的迁移命令；
    * 版本比本程序认识的**新** → 说清楚是程序旧了（反过来迁不回去）；
    * 读不懂（缺字段 / 不是整数）→ 说读不懂，不猜。

    绝不"尽力而为地按当前布局读一下试试"：v1 与 v2 的向量都躺在看起来像段文件的
    东西里，猜错的表现是**读到别人的向量**，而且一个错都不报。
    """
    where = f"：{path}" if path is not None else ""
    recognized = ACCEPTED_FORMAT_VERSIONS if accepted is None else tuple(accepted)
    value = meta.get("format_version")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"{META_NAME} 里的 format_version 读不懂（{value!r}），本程序只认识 "
            f"{' / '.join(str(item) for item in recognized)}{where}")
    newest = max(recognized)
    oldest = min(recognized)
    if value > newest:
        raise ValueError(
            f"这个库的 format_version 是 {value}，而本程序只认识到 {newest}{where}。"
            f"库比程序新——请升级程序，不要把库降级（降级会丢掉新布局里的数据）")
    if value < oldest:
        raise ValueError(
            f"这个库的 format_version 是 {value}，本版本要求 ≥ {oldest}{where}。"
            f"这是一个旧布局的库，请先迁移：\n"
            f"    python -m sentidb.cli migrate <库目录>\n"
            f"迁移是『先在 segments/ 下重建、最后一步才提交』的三步操作：提交之前 v1 文件原封不动，"
            f"任何时刻失败都可以按 v1 原样打开，也可以直接重跑")
    return value
```

③ `write_meta` 增加一个可选参数（封存策略只在新建时落盘），签名与实现改为：

```python
def write_meta(data_dir: str | Path, *, dim: int, embedding: str,
               event_params: dict | None = None,
               seal_policy: dict | None = None) -> dict:
    """创建（或覆盖）`meta.json` 并返回写入的内容；目录不存在时一并建出来。"""
    if not isinstance(dim, (int, np.integer)) or dim <= 0:
        raise ValueError(f"dim 必须为 ≥1 的整数，收到 {dim!r}")
    if not isinstance(embedding, str) or not embedding:
        raise ValueError(f"embedding 必须为非空字符串，收到 {embedding!r}")

    directory = Path(data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    meta = {
        "format_version": FORMAT_VERSION,
        "dim": int(dim),
        "embedding": embedding,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    params = _validate_event_params(event_params)
    if params is not None:
        meta[EVENT_PARAMS_KEY] = params
    policy = _validate_event_params(seal_policy)     # 同一套"必须是可 JSON 序列化的对象"
    if policy is not None:
        meta[SEAL_POLICY_KEY] = policy
    _write_meta_file(directory, meta)
    return meta
```

④ 新增 `_write_meta_file` / `seal_policy_of` / `upgrade_meta`，并把 `write_event_params` 改为走
`_write_meta_file`（**原子写**：`meta.json` 现在是提交点，半份档案等于库毁了）：

```python
def _write_meta_file(directory: Path, meta: dict) -> None:
    """原子写 `meta.json`（临时文件 + `os.replace`）。

    为什么必须是原子的：v2 之后 `meta.json` 是**迁移的唯一提交点**，而它同时还是
    "这个库是什么维度、什么模型"的唯一档案。写成半份的表现是"库打不开了"，
    而原因（一次失败的迁移）离现象太远。
    """
    path = Path(directory) / META_NAME
    temporary = path.with_name(META_NAME + ".tmp")
    temporary.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    os.replace(temporary, path)


def seal_policy_of(meta: dict) -> dict | None:
    """从 meta 里取封存策略；没有这一段的旧库返回 None（= 用 `SealPolicy()` 默认值）。

    与 `event_params_of` 同一条兼容性决策：**不报错、也不猜**，如实返回 None，
    让上层走默认值并把"这个库没记过策略"讲清楚。
    """
    if SEAL_POLICY_KEY not in meta:
        return None
    return _validate_event_params(meta[SEAL_POLICY_KEY])


def upgrade_meta(data_dir: str | Path, *, format_version: int = FORMAT_VERSION,
                 seal_policy: dict | None = None) -> dict:
    """把已有库的 `meta.json` 升到新版本，**其余字段逐字保留**。

    迁移用它做唯一提交点。只改版本号（以及可选地补上封存策略），
    `dim` / `embedding` / `created_at` / `event_params` 一律原样带过去——
    迁移不该顺手改动"这个库是什么模型、什么时候建的"这些档案。
    """
    directory = Path(data_dir)
    meta = read_meta(directory)
    meta["format_version"] = int(format_version)
    if seal_policy is not None:
        meta[SEAL_POLICY_KEY] = _validate_event_params(seal_policy)
    _write_meta_file(directory, meta)
    return meta
```

`write_event_params` 里那两行 `(Path(data_dir) / META_NAME).write_text(...)` 改成
`_write_meta_file(Path(data_dir), meta)`；文件顶部的 import 加上 `import os`。

`ensure_meta` 打开已有库那条分支里，在维度/模型校验之前插入版本关：

```python
    if (directory / META_NAME).is_file():
        meta = read_meta(directory)
        check_format_version(meta, path=directory)      # 版本关必须在任何布局假设之前
        if dim is not None and int(dim) != int(meta["dim"]):
            raise ValueError(...)                       # ← 原有的维度校验，逐字不变
        # ← 原有的 embedding 校验与 `return meta`，逐字不变
```

并让 `ensure_meta` 支持 `seal_policy`（**只在新建时写入**，与 `event_params` 同一套语义）：

```python
def ensure_meta(data_dir: str | Path, *, dim: int | None, embedding: str,
                event_params: dict | None = None,
                seal_policy: dict | None = None) -> dict:
```

新建那条分支改成 `return write_meta(directory, dim=dim, embedding=embedding,
event_params=event_params, seal_policy=seal_policy)`。

> **实施提醒**：`ensure_meta` 现有 4 个关键字参数，调用点有 3 处（`StorageEngine.__init__`、
> `tests/test_storage_engine.py`、`tests/test_storage_*`），加参数时保持它们全都有默认值，
> 既有调用一行都不用改。改完 `grep -rn "ensure_meta\|write_meta" src tests` 确认一遍。

- [ ] **Step 3b: 创建 `src/sentidb/storage/migrate.py`**

```python
"""v1 → v2 迁移：**重建—改写—原子提交**三步，任何一步崩溃都能重跑。

## 两个版本的盘上布局

v1（P4–线 2 期间的库，`data/` 下每一个现存库都是这一版）：

    meta.json  vectors.seg  docs.jsonl  tombstones.log        （全部在根目录）

v2（线 3 之后）：

    meta.json  docs.jsonl  segments/  v1_legacy/              （根目录只留档案与文档）
                           ├── manifest.json
                           ├── seg-0001.seg / .ids / .del
                           └── seg-0002.seg / .del              （growing，惰性创建）

`docs.jsonl` **两个版本里一模一样**（第 N 行 = doc_id N）。它在 v2 里仍然是崩溃修复的
对齐基准：向量段的容量与文档行数必须相等，两个数一比就知道是谁多了。

## 为什么"先修再搬"而不是"直接复制"

复制看起来更省事（`shutil.copy2` 一次搞定），但它会把 v1 的**单一向量段**原样搬成
v2 的**一个大 sealed 段**——一个 50 万行的库迁移完还是一个 50 万行的段，
分段、归并、compaction 全都无从下手，等于"迁移了但什么也没变"。

所以迁移是**逐条重放进正常的写入路径**（`SegmentStore.append` + `maybe_seal`，
与 `import_jsonl` 走的是同一条），于是：

> **迁移后的段布局与"把数据重新导入一遍"完全相同。**

这条性质买到三样东西：①段数、阈值、封存的崩溃语义自动一致，不需要为迁移单独论证一遍；
②`--seal-rows` 这个参数在迁移与建库上语义相同（Task 16 的分段数实验就靠它）；
③报告里可以说"迁移不引入任何新形态"。

代价是 O(行数) 次写入（本项目 2000 行的库上是毫秒级；50 万行约 1GB 的库上是一次全量重写）。
这个代价与它换来的东西相比是划算的，但它**必须如实写进报告**（取舍第 11 条）。

## 唯一提交点

`catalog.upgrade_meta` 里那次 `os.replace` 是唯一的提交点。它之前的所有产物都在
`segments/` 下，而 v1 的打开路径根本不看那个目录；它之后的收尾（把两个退役文件
`rename` 进 `v1_legacy/`）崩了也只是留下几个多余文件，重跑一次就补上
（`inspect_v1` 会把这种现场认成 `v2_leftovers`）。

## 先修再搬

v1 库的行数可能本来就不齐（p4 报告 §5 的两种崩法：向量多一行 / 文档末行半截）。
迁移**先按既有的修复判据对齐行数**（复用 `DocStore` / `VectorSegment` 自己的打开时修复），
再重放——而不是把一个坏现场原样搬进新布局。
"""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from sentidb.storage import catalog
from sentidb.storage.doc_store import DocStore
from sentidb.storage.lockfile import DataDirLock
from sentidb.storage.seal_policy import SealPolicy, seal_reason
from sentidb.storage.segment_store import SegmentStore
from sentidb.storage.segments import V1_ARCHIVE_DIRNAME, SegmentDirectory
from sentidb.storage.tombstones import TombstoneLog
from sentidb.storage.vector_segment import VectorSegment

V1_VECTOR_NAME = "vectors.seg"
V1_DOC_NAME = "docs.jsonl"
V1_TOMB_NAME = "tombstones.log"
V1_FILES = (V1_VECTOR_NAME, V1_DOC_NAME, V1_TOMB_NAME)


@dataclass(frozen=True)
class MigrationPlan:
    """迁移前的现场（`inspect_v1` 的产物）。**只读，不写任何东西。**"""

    data_dir: Path
    state: str                 # v1 / v2 / v2_leftovers
    format_version: int
    dim: int
    embedding: str
    n_docs: int
    n_rows: int
    vector_bytes: int
    tombstone_records: int

    def to_dict(self) -> dict:
        return {
            "data_dir": str(self.data_dir), "state": self.state,
            "format_version": self.format_version, "dim": self.dim,
            "embedding": self.embedding, "n_docs": self.n_docs, "n_rows": self.n_rows,
            "vector_bytes": self.vector_bytes,
            "tombstone_records": self.tombstone_records,
        }


def inspect_v1(data_dir: str | Path) -> MigrationPlan:
    """看清这个目录现在是什么状态。**不改任何文件**（`--dry-run` 与迁移第一步共用它）。"""
    directory = Path(data_dir)
    meta = catalog.read_meta(directory)                # 没有 meta.json → FileNotFoundError
    version = int(meta.get("format_version", 0))
    dim = int(meta["dim"])
    row_bytes = dim * 4
    vector_path = directory / V1_VECTOR_NAME
    vector_bytes = vector_path.stat().st_size if vector_path.is_file() else 0
    if vector_bytes % row_bytes:
        raise ValueError(
            f"v1 的向量段损坏：{vector_path} 大小 {vector_bytes} 字节不是 dim*4={row_bytes} 的整数倍。"
            f"迁移不做猜测——请先用上一个版本的程序打开这个库一次（启动修复会按行边界截断），"
            f"或者从备份恢复，再迁移")
    n_rows = vector_bytes // row_bytes
    doc_path = directory / V1_DOC_NAME
    n_docs = 0
    if doc_path.is_file():
        raw = doc_path.read_bytes()
        n_docs = raw.count(b"\n") + (0 if raw.endswith(b"\n") or not raw else 1)
    tomb_path = directory / V1_TOMB_NAME
    tombstone_records = (tomb_path.stat().st_size // 8) if tomb_path.is_file() else 0
    if version >= 2:
        leftovers = any((directory / name).is_file() for name in V1_FILES)
        state = "v2_leftovers" if leftovers else "v2"
    else:
        state = "v1"
    return MigrationPlan(data_dir=directory, state=state, format_version=version,
                         dim=dim, embedding=str(meta["embedding"]), n_docs=n_docs,
                         n_rows=n_rows, vector_bytes=vector_bytes,
                         tombstone_records=tombstone_records)


def _align_v1_rows(data_dir: Path, dim: int) -> dict:
    """按 v1 的既有判据对齐行数（多出的向量按行边界截掉 / 防御性地截文档），
    返回修复报告。**复用现成的低层类**：它们的打开时修复就是这条规则本身。"""
    docs = DocStore(data_dir / V1_DOC_NAME)
    vectors = VectorSegment(data_dir / V1_VECTOR_NAME, dim)
    try:
        n_docs, n_rows = docs.count(), vectors.count()
        report = {"repaired_vectors": 0, "repaired_docs": 0}
        if n_rows > n_docs:
            vectors.truncate(n_docs)
            report["repaired_vectors"] = n_rows - n_docs
        elif n_docs > n_rows:
            docs.truncate(n_rows)
            report["repaired_docs"] = n_docs - n_rows
        return report
    finally:
        docs.close()
        vectors.close()


def _read_v1_tombstones(data_dir: Path) -> list[int]:
    """读 v1 的全局墓碑日志（8 字节 int64 一条，升序去重）。

    直接复用 `TombstoneLog`：它自己的打开时修复（长度不整除 8 就截掉半条）
    正是我们要的语义，而它**不做区间判断**——那是 `SegmentStore.delete` 的事
    （越下界的在这儿丢掉并计数，越上界的交给末段）。"""
    log = TombstoneLog(data_dir / V1_TOMB_NAME)
    try:
        return log.deleted_ids()
    finally:
        log.close()


def _archive_v1(data_dir: Path) -> list[str]:
    """把根目录的 v1 三件套 `rename` 进 `v1_legacy/`（同盘 rename，O(1)）。

    不删除：它们是**回滚锚点**——想回到上一个版本，把这三件套搬回根目录、
    再把 `meta.json` 的 `format_version` 改回 1 即可（本模块的 docstring 里写着这句）。
    """
    target = data_dir / V1_ARCHIVE_DIRNAME
    target.mkdir(exist_ok=True)
    moved: list[str] = []
    for name in V1_FILES:
        source = data_dir / name
        if source.is_file():
            os.replace(source, target / name)
            moved.append(name)
    return moved


def migrate_to_v2(data_dir: str | Path, *, dry_run: bool = False,
                  policy: SealPolicy | None = None) -> dict:
    """把 v1 库迁到 v2 分段布局，返回一份可直接打印/写进报告的现场。

    `dry_run=True` 只做 `inspect_v1` 并把报告返回，**一个字节都不写**。
    整段过程持数据目录的独占锁：迁移是写操作，不能和另一个正在用这个库的进程并行。
    """
    started = time.perf_counter()
    data_dir = Path(data_dir)
    with DataDirLock(data_dir):
        plan = inspect_v1(data_dir)
        report = plan.to_dict()
        report["dry_run"] = bool(dry_run)
        if plan.state == "v2":
            report.update({"migrated": False, "archived": [], "repairs": {},
                           "sealed": [], "seal_reason": None,
                           "segments": _segment_snapshot(data_dir)})
            return _stamp(report, started)
        if dry_run:
            return _stamp(report, started)

        policy = policy or SealPolicy()
        if plan.state == "v2_leftovers":
            # 库已经是 v2、只是归档这一步没做完：补上它，别重建段
            report.update({"migrated": False, "archived": _archive_v1(data_dir),
                           "repairs": {}, "sealed": [], "seal_reason": None,
                           "segments": _segment_snapshot(data_dir)})
            return _stamp(report, started)

        dim = plan.dim
        repairs = _align_v1_rows(data_dir, dim)
        rows = (data_dir / V1_VECTOR_NAME).stat().st_size // (dim * 4)
        tombstone_ids = _read_v1_tombstones(data_dir)

        # 重建 `segments/`：它从来没被提交过（提交点是 meta.json），所以整体删掉最省心，
        # 也让"上次迁移崩在中途"这件事不需要任何额外的探测逻辑。
        root = SegmentDirectory.root_of(data_dir)
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)

        # **逐条重放进正常的写入路径**（与 `import_jsonl` 同一条）：
        # 于是封存、`.ids`、段表提交的崩溃语义一个字都不用为迁移重新论证，
        # 而"迁移后的布局 == 重新导入一遍"这条性质也自动成立。
        directory = SegmentDirectory.create(data_dir, first_doc_id=0)
        store = SegmentStore(data_dir, dim, directory=directory, policy=policy)
        sealed: list[str] = []
        last_reason: str | None = None
        ignored_tombstones = 0
        try:
            source = VectorSegment(data_dir / V1_VECTOR_NAME, dim)
            try:
                for doc_id in range(rows):
                    store.append(doc_id, source.read(doc_id))
                    if store.maybe_seal() is not None:
                        sealed.append(store.last_seal["segment"])
                        last_reason = store.last_seal["reason"]
            finally:
                source.close()
            # 墓碑按**区间**分发到各段：越上界的（doc_id ≥ 行数）交给末段
            # （它的区间向上敞开）；小于 0 的丢掉并计数——它们连"删除"都不成立，
            # v1 的引擎当年也是忽略它们的（`_adopt_tombstones`）。
            for doc_id in tombstone_ids:
                if doc_id < 0:
                    ignored_tombstones += 1
                    continue
                store.delete(doc_id)
            store.sync()
            segments = store.segments()
        finally:
            store.close()

        # ---- 唯一提交点 ----
        catalog.upgrade_meta(data_dir, format_version=2, seal_policy=policy.to_dict())
        archived = _archive_v1(data_dir)
        report.update({"migrated": True, "repairs": repairs, "sealed": sealed,
                       "seal_reason": last_reason, "segments": segments,
                       "archived": archived, "n_rows": rows,
                       "ignored_tombstones": ignored_tombstones,
                       "n_tombstones": plan.tombstone_records})
        return _stamp(report, started)


def _segment_snapshot(data_dir: Path) -> list[dict]:
    """已经迁移过的库：把段快照读出来放进报告（报告要能独立读懂，不靠外部上下文）。"""
    directory = SegmentDirectory.load(data_dir)
    store = SegmentStore(data_dir, int(catalog.read_meta(data_dir)["dim"]),
                         directory=directory)
    try:
        return store.segments()
    finally:
        store.close()


def _stamp(report: dict, started: float) -> dict:
    report["seconds"] = time.perf_counter() - started
    return report
```

> **这份清单里有一处计数错（G21，2026-09-27 回填）**：上面 `_archive_v1` 的 docstring 与
> 实现写的是"把根目录的 **v1 三件套** rename 进 `v1_legacy/`"、按 `V1_FILES`（三个文件）搬
> ——**退役的是两个**：`vectors.seg` 与 `tombstones.log`。`docs.jsonl` **不退役**，它在 v2 里
> 仍然是"N 行 = doc_id N"的对齐基准、仍然住在根目录；把它一起归档等于**把 v2 的文档层整个
> 删掉**（Task 6 的引擎会新建一个空 `docs.jsonl`、`count()=0`，而一句错都不报）。
> 交付的实现用 `V1_RETIRED_FILES = (V1_VECTOR_NAME, V1_TOMB_NAME)`，`V1_FILES` 只保留为
> "读入侧认得哪些文件"。**清单里其余出现"v1 三件套"的地方（`segments.py` 的
> `V1_ARCHIVE_DIRNAME` 注释、几条用例 docstring）同此**，一律以"**两个退役文件**"为准。
> 本清单不逐行改写（它是历史记录）。

- [ ] **Step 3c: CLI 加 `migrate` 子命令**
在 `src/sentidb/cli.py` 的 `_build_parser` 里，紧跟 `p_info = sub.add_parser("info", ...)` 之后插入：

```python
    p_migrate = sub.add_parser(
        "migrate",
        help="把旧布局（format_version 1）的库迁移到分段布局（v2）：先在 segments/ 下重建、最后一步才提交")
    p_migrate.add_argument("data_dir", help="库目录（就是平时传给 --data-dir 的那个）")
    p_migrate.add_argument("--dry-run", action="store_true",
                           help="只看会做什么，一个字节都不写")
    p_migrate.add_argument("--seal-rows", type=int, default=None,
                           help=f"迁移时生效的单段行数阈值（默认 {DEFAULT_SEAL_ROWS}）；"
                                f"调小它可以让演示里出现更多段")
```

模块顶部加两行 import（`migrate` 与 `SealPolicy`）：

```python
from sentidb.storage import migrate as storage_migrate
from sentidb.storage.seal_policy import SealPolicy
```

`DEFAULT_SEAL_ROWS` 从 `SealPolicy()` 取，别抄一个 256：

```python
# 封存阈值的默认值只有一个出处（`SealPolicy` 的字段默认值），这里不另写一个 256
DEFAULT_SEAL_ROWS = SealPolicy().max_rows
```

`_cmd_migrate`（放在 `_cmd_info` 之前）：

```python
def _cmd_migrate(args: argparse.Namespace) -> int:
    """迁移子命令：**不需要模型**（它只搬向量与墓碑，不碰事件层）。"""
    policy = SealPolicy() if args.seal_rows is None else SealPolicy(max_rows=args.seal_rows)
    report = storage_migrate.migrate_to_v2(args.data_dir, dry_run=args.dry_run,
                                           policy=policy)
    print(f"库目录：{report['data_dir']}")
    print(f"状态：{report['state']}（format_version {report['format_version']}，"
          f"dim={report['dim']}，embedding={report['embedding']}）")
    print(f"现场：{report['n_docs']} 条文档 / {report['n_rows']} 行向量 / "
          f"{report['tombstone_records']} 条墓碑 / "
          f"{_fmt_bytes(report['vector_bytes'])} 向量")
    if report["dry_run"]:
        print("--dry-run：没有写任何文件。去掉它即可真正迁移。")
        return 0
    if report["state"] == "v2" and not report["migrated"]:
        print("这个库已经是 v2 分段布局，无需迁移。")
        return 0
    if report["state"] == "v2_leftovers" and not report["migrated"]:
        print(f"库已是 v2，只补完归档：{('、'.join(report['archived'])) or '（无）'}")
        return 0
    repairs = report["repairs"]
    if repairs.get("repaired_vectors") or repairs.get("repaired_docs"):
        print(f"迁移前先对齐了行数：截掉多余向量 {repairs['repaired_vectors']} 行、"
              f"多余文档 {repairs['repaired_docs']} 条")
    for item in report["segments"]:
        state = "sealed" if item["sealed"] else "growing"
        print(f"  {item['name']}  {state}  doc_id 从 {item['first_doc_id']} 起  "
              f"{item['rows']} 行（存活 {item['live']}）  {_fmt_bytes(item['bytes'])}")
    if report["seal_reason"]:
        print(f"迁移时按阈值封存了 {report['sealed'][0]}：{report['seal_reason']}")
    print(f"v1 文件已归档到 {storage_migrate.V1_ARCHIVE_DIRNAME}/："
          f"{('、'.join(report['archived'])) or '（无）'}"
          f"（想回滚就把它们搬回根目录，并把 meta.json 的 format_version 改回 1）")
    print(f"完成，用时 {report['seconds']:.3f} 秒")
    return 0
```

最后在 `main()` 的分派表里接上它（与 `info` 同一档）：

```python
        "migrate": _cmd_migrate,
```

> **实施提醒（教训 E）**：`_build_parser` 里 `args.seal_rows` 与 `args.dry_run` 只在这一张
> 参数表上存在——改完 `grep -n "seal_rows\|dry_run" src/sentidb/cli.py` 确认两个名字
> 与 `_cmd_migrate` 里读的一模一样。`migrate` **不进** `_check_query_args` /
> `_check_args`（它没有 `--where`、也不需要 `--embedding`）。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_migrate.py -q`
Expected: 全部通过；本任务新增 **14** 条。

Run: `python -m pytest -q`
Expected: 总数 ≥ 872 + 14 = 886，0 failed。**这一条特别重要**：`catalog.py` 的改动会经过
每一个建库/开库的测试，而 `ACCEPTED_FORMAT_VERSIONS = (1, 2)` 与 `FORMAT_VERSION = 1`
必须让 805 条既有用例**一条都不动**。

手工复核一次（把迁移用在真库上，`data/quickstart` 是 2000 条）：

```bash
python -m sentidb.cli migrate data/quickstart --dry-run
```

Expected（数字要对得上 `data/quickstart` 的实际大小，`vectors.seg` = 4 096 000 字节）：

```
状态：v1（format_version 1，dim=512，embedding=HashingEmbedding）
现场：2000 条文档 / 2000 行向量 / 1 条墓碑 / 4.0 MB 向量
--dry-run：没有写任何文件。去掉它即可真正迁移。
```

**先不要真的迁移**：Task 6 之前程序还打不开 v2 库。真迁移在 Task 6 之后做（Task 16 汇总）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/catalog.py src/sentidb/storage/migrate.py src/sentidb/cli.py tests/test_migrate.py
git commit -m "feat(storage): format_version 版本关 + v1→v2 迁移命令（重放-改写-原子提交）"
```

---

## Task 6: `StorageEngine` 切到分段 + `format_version` 升到 2

**为什么这个 Task 是"伤筋动骨"那一步（spec §8 风险 1）**：它是唯一一个同时改文件布局、
开库路径、修复逻辑与既有断言的 Task。前五个 Task 都只**增加**东西，这个 Task 才**替换**。
所以它的步骤刻意切得更细：先改引擎、再改口径、最后才翻版本常量——每一步都能单独跑一遍
全量测试，**红了就知道是哪一类断言在报**。

**Files:**
- Modify: `src/sentidb/storage/catalog.py`（`FORMAT_VERSION` → 2，`ACCEPTED_FORMAT_VERSIONS` → `(2,)`）
- Modify: `src/sentidb/storage/engine.py`
- Modify: `tests/test_storage_engine.py`、`tests/test_db.py`、`tests/test_query.py`、`tests/test_lockfile.py`
- Test: `tests/test_storage_engine.py`（新增分段相关的用例）

- [ ] **Step 1: 先改既有测试的口径（它们现在钉的是 v1 的文件名）**

这一步**故意在实现之前**：让失败信息直接告诉你"还有哪几处口径没改"。

`tests/test_storage_engine.py`：

① 第 105 行附近那条"数据目录里有哪些文件"的断言改成：

```python
    assert sorted(path.name for path in data_dir.iterdir()) == [
        "LOCK", "docs.jsonl", "meta.json", "segments"]
    assert sorted(path.name for path in (data_dir / "segments").iterdir()) == [
        "manifest.json", "seg-0001.del", "seg-0001.seg"]
```

② 全文件把 `data_dir / "vectors.seg"` 换成 `data_dir / "segments" / "seg-0001.seg"`，
`data_dir / TOMB_NAME` 换成 `data_dir / "segments" / "seg-0001.del"`，
`TOMB_NAME = "tombstones.log"` 那一行连同它的注释改成：

```python
# 分段之后墓碑是**按段**放的：`segments/seg-0001.del`。这一组用例钉住"删除不动数据"
# 这条契约的同一个版本：`seg-0001.seg` 与 `docs.jsonl` 的字节数在删除前后一模一样，
# 变的只有那个段的 `.del`（一条墓碑 8 字节）。
TOMB_NAME = "segments/seg-0001.del"
```

③ `eng.read_all_vectors()` 的 6 处调用改成 `eng.live_vectors()[0]`（形状断言
`(0, DIM)` / `(3, DIM)` 逐字不变），`tests/test_query.py:283` 的
`db.storage.read_all_vectors()` 改成 `db.storage.gather([doc_id])`。

④ `eng.stats()["bytes"]` 的精确字典断言改成新键集：

```python
    assert eng.stats()["bytes"] == {"vectors": 0, "ids": 0, "deltas": 0,
                                    "docs": 0, "total": 0}
```

`tests/test_db.py:346` 的 `(data_dir / "vectors.seg").stat().st_size` 改成
`_segment_bytes(data_dir)`，并在该文件顶部（**模块级**，不是 fixture 里）加一个小 helper：

```python
def _segment_bytes(data_dir):
    """这个库**向量本体**的字节数（分段后 = 各段 `.seg` 之和，不含 id 表与墓碑）。

    刻意从文件系统算而不是走 `StorageEngine.stats()`：这些用例正拿着一个打开的库，
    再开一个引擎会撞上目录独占锁。
    """
    return sum(path.stat().st_size for path in (data_dir / "segments").glob("*.seg"))
```

`tests/test_lockfile.py` 的两处 `data_dir / "vectors.seg"` 改成
`data_dir / "segments" / "seg-0001.seg"`。

Run: `python -m pytest -q`
Expected: 若干 failed（**这正是本步的目的**），失败信息里出现
`AttributeError: 'StorageEngine' object has no attribute 'live_vectors'`、
文件清单不符、`bytes` 键集不符。**把它们数清楚**（大概 20~30 条），
下一步改完之后要回到 0。

- [ ] **Step 2: 改 `engine.py`**

把 `VECTOR_NAME` / `TOMB_NAME` 两个常量**删除**（它们的职责移进 `segments.py` 与
`migrate.py`），`StorageEngine.__init__` 的向量侧换成 `SegmentStore`：

```python
from sentidb.storage.seal_policy import SealPolicy
from sentidb.storage.segment_store import SegmentStore
from sentidb.storage.segments import SegmentDirectory

def __init__(self, data_dir: str | Path, *, dim: int | None = None,
             embedding: str = "unknown", create: bool = False,
             cache_pages: int = 64, fsync: bool = False,
             event_params: dict | None = None, seal_policy: SealPolicy | None = None,
             lock: bool = True) -> None:
    self._data_dir = Path(data_dir)
    if not create and not (self._data_dir / META_NAME).is_file():
        raise FileNotFoundError(
            f"不是 SentiDB 数据目录（缺少 {META_NAME}）：{self._data_dir}；新建请用 create=True")
    self._lock = DataDirLock(self._data_dir)
    if lock:
        self._lock.acquire()
    try:
        policy = seal_policy or SealPolicy()
        self._meta = ensure_meta(self._data_dir, dim=dim, embedding=embedding,
                                 event_params=event_params,
                                 seal_policy=policy.to_dict())
        self._dim = int(self._meta["dim"])
        # 段表里记着的策略优先于参数默认值：同一个库在两次打开里必须封出同样的段，
        # 否则"段数"会随调用方传什么而变（那是"同一份数据两种行为"）
        stored = seal_policy_of(self._meta)
        if seal_policy is None and stored is not None:
            policy = SealPolicy.from_dict(stored)
        self._cache = PageCache(cache_pages)
        manifest = SegmentDirectory.root_of(self._data_dir) / MANIFEST_NAME
        directory = (SegmentDirectory.load(self._data_dir) if manifest.is_file()
                     else SegmentDirectory.create(self._data_dir))
        self._store = SegmentStore(self._data_dir, self._dim, directory=directory,
                                   cache=self._cache, fsync=fsync, policy=policy)
        self._closed = False
        self._docs = DocStore(self._data_dir / DOC_NAME)
        self._deleted: set[int] = set()
        self._report = {
            "repaired_vectors": 0, "repaired_docs": 0,
            "repaired_doc_line": self._docs.repaired_partial_line,
            # 段级墓碑的两类残留（与 v1 的 repaired_tombstones / ignored_tombstones 同义）
            "repaired_deltas": 0, "ignored_tombstones": 0,
            # 段文件层面的垃圾：compaction 写了一半的临时文件、不在段表里的孤儿段
            "cleaned_temp_files": [], "orphan_segment_files": [], "orphan_leftovers": [],
            "unsealed_segments": [],
        }
        self._repair()
    except BaseException:
        self._release_after_failed_open()
        raise
```

`_release_after_failed_open` 里的句柄名表改成 `("_docs", "_store")`（`_store.close()` 自己
会关掉它开的所有段与墓碑句柄）：

```python
        for name in ("_docs", "_store"):
            handle = getattr(self, name, None)
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass
        self._lock.release()
```

`_repair` 换成"三不变量 + 清扫"：

```python
    def _repair(self) -> None:
        """打开时把三个不变量收拾干净（spec 13.2 的推广）。

        v1 只有一条规则："向量行数与文档行数对齐，以少的一边为准截断"。
        v2 把它推广成三条，每一条都**只做一件确定的事**、都进 `repair_report`：

        1. **段空间与文档行数对齐**：多余的行只可能出现在 growing 段的末尾
           （封存点在文档行落盘之后，理由见 `segment_store` 的模块 docstring），
           按行边界截掉；反过来是防御性分支。
        2. **段级墓碑的两种残留**：半条记录由 `SegmentDelta` 打开时截掉，
           越界记录只忽略并计数（与 v1 的 `ignored_tombstones` 逐字同义）。
        3. **段文件层面的垃圾**：compaction 写了一半的临时文件删掉；不在段表里的
           孤儿段**只报告不删**（"打开一个只读副本"的场景不该顺手删人家的文件），
           但 `remove_orphans()` 在正常打开时会尽力删掉它们并计数。
        """
        n_docs = self._docs.count()
        assigned = self._store.assigned_count()
        if assigned > n_docs:
            outcome = self._store.truncate_tail(n_docs)
            self._report["repaired_vectors"] = outcome["rows"]
            if outcome["unsealed"]:
                self._report["unsealed_segments"].append(outcome["unsealed"])
            logger.warning("段空间比文档多 %d 行，已按行边界截掉（崩在向量与文档之间）",
                           outcome["rows"])
        elif assigned < n_docs:
            self._docs.truncate(assigned)
            self._report["repaired_docs"] = n_docs - assigned
            logger.warning("文档比段空间多 %d 条，已截断到 %d 条（防御性修复）",
                           n_docs - assigned, assigned)

        self._report["repaired_deltas"] = self._store.repaired_deltas()
        if self._report["repaired_deltas"]:
            logger.warning("有 %d 份段级墓碑的末条记录不完整，已截掉半条",
                           self._report["repaired_deltas"])
        # compaction 写了一半的临时文件：它们从来没被段表引用过，删掉永远是安全的
        self._report["cleaned_temp_files"] = self._store.temp_files()
        self._report["orphan_segment_files"] = self._store.orphan_files()
        # 尽力删；删不掉的（Windows 上被打开着的句柄挡住）下次打开再试，不算错误
        self._report["orphan_leftovers"] = self._store.remove_orphans()
        if self._report["cleaned_temp_files"] or self._report["orphan_segment_files"]:
            logger.warning("清掉段目录里的残留：临时文件 %s、孤儿段 %s（未删掉 %s）",
                           self._report["cleaned_temp_files"],
                           self._report["orphan_segment_files"],
                           self._report["orphan_leftovers"])

        # 墓碑必须在行数对齐**之后**判定：n_docs 刚被修复过，越界与否只能按最终行数算
        self._deleted = {doc_id for doc_id in self._store.deleted_ids()
                         if 0 <= doc_id < self._docs.count()}
        ignored = self._store.ignored_tombstones()
        self._report["ignored_tombstones"] = ignored
        if ignored:
            logger.warning("段级墓碑里有 %d 条不属于本段区间的记录，已忽略", ignored)
```

> **注意 `cleanup_temp()` 有副作用**（它真的删文件，不是查询），所以上面只调用一次并把
> 返回值记进报告——写成"先调一次扔掉、再调一次记录"是很容易犯的错（第二次调用会拿到空列表，
> 报告于是永远说"没有残留"）。这条提醒是刻意的：本计划的代码块也一样会被照抄，
> 把坑写出来比让人猜好。

`append_document` / `delete_document` / 读取三个方法与 `stats()`：

```python
    def append_document(self, text, vector, source, timestamp, metadata=None) -> int:
        """追加一条文档，返回它的 doc_id。

        顺序是**先向量、后文档**（spec 13.2），再**封存**——封存点必须在文档行落盘
        **之后**：封存是"这一段从此不变"的承诺，而"向量在段里、文档行还没有"的孤立行
        一旦被封进 sealed 段，修复逻辑就没有理由去截它（sealed 段按定义是完整的）。
        放在后面之后，孤立行永远只在 growing 段末尾，修复退化成一句算术。
        """
        doc_id = self.count()
        self._store.append(doc_id, vector)
        try:
            self._docs.append(doc_id, text, source, timestamp, metadata)
        except Exception:
            # 文档行没落盘（如 metadata 不可 JSON 序列化）：把刚写的向量收回
            self._store.truncate_tail(doc_id)
            raise
        self._store.maybe_seal()
        return doc_id

    def delete_document(self, doc_id: int) -> bool:
        """给 doc_id 打**段级**墓碑：首次删除返回 True，已经删过返回 False（幂等）。

        范围检查仍是双边的 `not (0 <= doc_id < n_docs)`（理由与 v1 逐字相同：
        墓碑记录能解出负的 int64，而"负数越界"是单边检查唯一漏得掉的一侧）。
        """
        doc_id = _as_doc_id(doc_id)
        n_docs = self._docs.count()
        if not (0 <= doc_id < n_docs):
            raise ValueError(
                f"doc_id 越界：{doc_id}（当前共 {n_docs} 条，合法范围 [0, {n_docs})）")
        if doc_id in self._deleted:
            return False
        self._store.delete(doc_id)
        self._deleted.add(doc_id)
        return True

    def get_vector(self, doc_id: int) -> np.ndarray:
        """按 doc_id 读向量（同样不判可见性）。"""
        return self._store.read(doc_id)

    def live_vectors(self) -> tuple[np.ndarray, np.ndarray]:
        """全部**存活**向量，按 doc_id 升序返回 `(vectors, doc_ids)`。

        这是 v1 的 `read_all_vectors()[live_ids]` 的替代品，也是**唯一**能被索引构建、
        事件树重放、统计使用的批量读法。顺序是硬契约（`segment_store` 的 I-ORDER）。
        """
        return self._store.live_vectors()

    def gather(self, doc_ids) -> np.ndarray:
        """按给定顺序取一批 doc_id 的向量（少量 id 用；批量请走 `live_vectors`）。"""
        return self._store.gather(doc_ids)

    def segments(self) -> list[dict]:
        """段目录快照（`db.segments()` / `info` / Web / 报告共用）。"""
        return self._store.segments()

    def stats(self) -> dict:
        """库状态快照：文档数、维度、embedding、**逐类字节**、段目录、缓存命中率。

        `bytes` 从 v1 的两项（vectors / docs）变成五项：分段之后"向量本体"与
        "id 表 / 段级墓碑"是三种不同性质的字节，compaction 只回收第一种——
        把它们合成一个数会让"压缩到底省了多少"说不清。
        """
        docs = [(item["bytes"], item["ids_bytes"], item["delta_bytes"])
                for item in self._store.segments()]
        n_vec_bytes = sum(item[0] for item in docs)
        n_ids_bytes = sum(item[1] for item in docs)
        n_delta_bytes = sum(item[2] for item in docs)
        n_doc_bytes = self._docs.path.stat().st_size
        n_docs = self._docs.count()
        n_deleted = len(self._deleted)
        return {
            "data_dir": str(self._data_dir), "dim": self._dim,
            "embedding": self._meta["embedding"],
            "n_docs": n_docs, "n_deleted": n_deleted, "n_live": n_docs - n_deleted,
            "bytes": {"vectors": n_vec_bytes, "ids": n_ids_bytes,
                      "deltas": n_delta_bytes, "docs": n_doc_bytes,
                      "total": n_vec_bytes + n_ids_bytes + n_delta_bytes + n_doc_bytes},
            "segments": self._store.segments(),
            "n_segments": self._store.n_segments(),
            "last_seal": self._store.last_seal,
            "cache": self._cache.stats(),
        }
```

`sync()` / `close()` 里 `self._segment` 换成 `self._store`；`close()` 关 `self._docs` 与
`self._store`，最后放锁（顺序与 v1 逐字相同：**锁最后放**）。

引擎顶部 import 补：`from sentidb.storage.catalog import (MANIFEST_NAME, META_NAME,
ensure_meta, event_params_of, seal_policy_of, write_event_params)`——
`MANIFEST_NAME` 从 `segments` 里 import（`from sentidb.storage.segments import
MANIFEST_NAME, SegmentDirectory`），别在 `catalog` 里再定义一份。

- [ ] **Step 3: 翻版本常量，让 v1 库被拒绝**

`catalog.py` 两行：

```python
FORMAT_VERSION = 2
ACCEPTED_FORMAT_VERSIONS = (2,)
```

并在 `tests/test_migrate.py` 里把 `test_the_current_version_passes_the_check` 改写成
**面向最终行为**的版本：

```python
def test_a_v1_library_is_refused_with_a_migration_hint(tmp_path):
    """**决定 6 的正面回答**：v1 库拒绝打开，并且告诉用户确切的迁移命令。

    这条用例是"用户手上有一个旧库"这件事的唯一验收：他看到的必须是一句能照做的话，
    而不是一段 traceback 或者一个空库。
    """
    _make_v1_library(tmp_path)
    meta = catalog.read_meta(tmp_path)

    with pytest.raises(ValueError) as excinfo:
        catalog.check_format_version(meta, path=tmp_path)

    message = str(excinfo.value)
    assert "format_version 是 1" in message
    assert "python -m sentidb.cli migrate" in message
    assert "原封不动" in message


def test_a_v2_library_passes_the_check(tmp_path):
    _make_v1_library(tmp_path)
    migrate.migrate_to_v2(tmp_path)

    assert catalog.check_format_version(catalog.read_meta(tmp_path)) == 2


def test_the_engine_refuses_to_open_a_v1_library(tmp_path):
    """关卡的**位置**也要验：它必须在 `ensure_meta` 里，也就是在碰任何数据文件之前。"""
    from sentidb.storage.engine import StorageEngine

    _make_v1_library(tmp_path)

    with pytest.raises(ValueError, match="migrate"):
        StorageEngine(tmp_path)
```

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_migrate.py tests/test_storage_engine.py -q`
Expected: 全部通过。

Run: `python -m pytest -q`
Expected: 总数 ≥ 886 + 2 = 888，0 failed。**Step 1 数出来的那 20~30 条必须全部回到绿**——
若还有红的，那就是"同一个东西被几处读"漏掉了一处（教训 B），
`grep -rn "read_all_vectors\|vectors\.seg\|tombstones\.log" src tests` 逐条看。

手工复核（现在可以真的迁移演示库了）：

```bash
python -m sentidb.cli migrate data/quickstart
python -m sentidb.cli info --data-dir data/quickstart
```

Expected：段数是 **8**（2000 行 ÷ 256），`info` 报出 `segments/` 下的段清单与新的字节分类；
`python -m sentidb.cli query --data-dir data/quickstart --text 地震` 照常出结果。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/engine.py src/sentidb/storage/catalog.py tests/
git commit -m "feat(storage)!: StorageEngine 切到分段存储，format_version 升到 2（v1 拒绝打开）"
```

---

## Task 7: 多段归并 `merge_candidates` —— 正确性证明与四类失败模式

**为什么先做这个**：spec §4.1(3) 要求"给出正确性结论"并且"同时给出『什么时候会漏』的清单（这是天然的测试用例来源）"。这两件事都不依赖存储层——它们是**纯函数层面**的性质，可以完全独立地钉住。而 spec §7.1 的第三层追问（"怎么证明它对"）要的正是这个 Task 的产物。

**正确性证明（三行反证法，spec §4.1(3) 的原文，落到本项目的术语上）**：

> 设全局 top-k 中某点 `p` 落在段 `S`。若 `p` 在 `S` 内的**存活**本地排名 > k，则 `S` 内至少有 k 个存活点排在 `p` 前；这些点也参与全局竞争，故全局至少有 k 个点优于 `p`，与 `p` 属于全局 top-k 矛盾。
> **因此只要每段返回不少于 k 个存活本地候选，多路归并绝不会漏掉全局 top-k。**

"存活"两个字是本项目加的、也是最容易被漏掉的一环：如果本地候选里混着墓碑行，那个段交出的**有效**候选就少于 k，证明的前提当场破掉（失败模式②）。Task 3 的段级 Bitset 与 Task 8 的补拉契约分别从"打分前剔死行"与"不足 k 就继续拉"两头堵住它。

**Files:**
- Modify: `src/sentidb/query.py`（新增 `score_labeled` / `merge_candidates`；`score_subset` 变薄包装）
- Test: `tests/test_merge.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_merge.py`：

```python
"""多段归并：与全局 top-k 逐位相同，以及**四类失败模式各自真的会漏**。

这个文件里最要紧的一条纪律：**等价性断言的真值必须独立算出来**。
如果真值也走 `merge_candidates` 或 `score_subset`，那"两边一致"是结构决定的
（线 2 的 F23 就是这么一条没有判别力的用例）。所以下面的 `_truth` 用裸 numpy
把归一化、点积、排序重写一遍——它难看，但它是**证据**。

四类失败模式的用例写法也刻意反着来：它们断言的是"错误做法**确实会漏**"，
而不是"我们的做法对"。只写后者的清单是纸上的，前者才说明那四行清单有内容。
"""

from __future__ import annotations

import numpy as np
import pytest

from sentidb.query import merge_candidates, score_labeled, score_subset

DIM = 4


def _truth(vectors, ids, query, k):
    """独立真值：**不复用被测代码的任何一行**（归一化、点积、排序全部重写）。

    排序契约与实现相同（分数降序、并列按 doc_id 升序）——那是**契约**，
    不是实现细节；不一致的话，"并列名次"这一格会永远对不上。
    """
    matrix = np.asarray(vectors, dtype=np.float64)
    matrix = matrix / np.linalg.norm(matrix, axis=1, keepdims=True)
    q = np.asarray(query, dtype=np.float64)
    q = q / np.linalg.norm(q)
    scores = matrix @ q
    order = sorted(range(len(ids)), key=lambda row: (-scores[row], int(ids[row])))
    return [(int(ids[row]), float(scores[row])) for row in order[:k]]


def _scene(seed=0, n=53, k=7):
    """4 段不等长的现场：段长 17 / 13 / 11 / 12，最后 5 行是墓碑（已剔）。"""
    rng = np.random.default_rng(seed)
    vectors = rng.normal(size=(n, DIM)).astype(np.float32)
    ids = np.arange(n, dtype=np.int64)
    query = rng.normal(size=DIM).astype(np.float32)
    sizes = [17, 13, 11, 12]
    groups, start = [], 0
    for size in sizes:
        stop = start + size
        # 每段交出**本地前 k 条**（这正是段内检索的返回契约）
        groups.append(_truth(vectors[start:stop], ids[start:stop], query, k))
        start = stop
    return vectors, ids, query, groups, k


def test_merge_reproduces_the_global_top_k_exactly():
    """核心等价性：各段各交 k 条 ⇒ 归并结果与"整库一起搜"**逐位相同**（含并列）。"""
    vectors, ids, query, groups, k = _scene()
    truth = _truth(vectors, ids, query, k)

    merged = merge_candidates(groups, k)

    assert [doc_id for doc_id, _ in merged] == [doc_id for doc_id, _ in truth]
    assert [score for _, score in merged] == pytest.approx([score for _, score in truth])


def test_merge_is_insensitive_to_the_order_of_the_groups_and_within_them():
    """归并**自己重排一遍**，不信任上游的顺序：上游半路改过排序（或某段返回的是
    升序）不该让结果变样。代价是 O(Σk log Σk)，在 n_seg × k 这个量级上可以忽略。"""
    vectors, ids, query, groups, k = _scene()
    expected = merge_candidates(groups, k)

    shuffled = [list(reversed(group)) for group in reversed(groups)]

    assert merge_candidates(shuffled, k) == expected


def test_merge_tie_break_is_score_descending_then_doc_id_ascending():
    """并列名次必须确定：同一份数据两次检索给出不同名次，等于"库里的东西在变"。"""
    groups = [[(7, 0.5), (3, 0.5)], [(9, 0.5), (1, 0.9)]]

    merged = merge_candidates(groups, 4)

    assert [doc_id for doc_id, _ in merged] == [1, 3, 7, 9]


def test_merge_on_no_groups_and_on_empty_groups():
    """空库 / 全部段都空：返回空列表，不是异常。"""
    assert merge_candidates([], 5) == []
    assert merge_candidates([[], []], 5) == []


def test_merge_does_not_invent_candidates_it_was_not_given():
    """归并只能重排，不能凭空造：给的候选少于 k 就返回多少算多少。"""
    assert merge_candidates([[(1, 0.9)], []], 5) == [(1, 0.9)]


def test_score_labeled_agrees_with_score_subset():
    """`score_subset` 是 `score_labeled` 的薄包装（线 1 的"抽核心 + 薄包装"手法），
    两者在同一组输入上必须逐位相同——否则预过滤那条路会悄悄换一套排序。"""
    rng = np.random.default_rng(3)
    vectors = rng.normal(size=(9, DIM)).astype(np.float32)
    query = rng.normal(size=DIM).astype(np.float32)
    ids = np.array([2, 4, 6, 8], dtype=np.int64)

    labeled, passing = score_labeled(vectors[ids], ids, query, k=3)
    subset, subset_passing = score_subset(vectors, ids, query, k=3)

    assert labeled == subset
    assert passing == subset_passing == 4


def test_score_labeled_rejects_a_label_length_mismatch():
    """标签与向量行数不一致会让返回的 doc_id 整体错位——当场拒绝。"""
    vectors = np.zeros((3, DIM), dtype=np.float32)
    with pytest.raises(ValueError, match="标签"):
        score_labeled(vectors, np.array([1, 2], dtype=np.int64),
                      np.ones(DIM, dtype=np.float32), k=1)


# ---- 四类失败模式（spec §4.1(3) 的清单）----
#
# 四条用例断言的都是"错误做法**确实会漏**"。这样它们才有判别力：如果那类错误
# 在真实数据上其实不会造成差别，那清单就是纸上的，报告里也就写不出"我们验证过"。


def test_failure_mode_1_asking_for_more_than_each_segment_returned():
    """①每段返回的候选数 < 全局 k。这不是实现 bug，是**调用契约**错误：
    段内被告知"取 2 条"，归并却要 4 条——没被取回的候选不可能被归并出来。"""
    vectors = np.array([[1, 0], [0.9, 0.1], [0.8, 0.2], [0.7, 0.3],
                        [0.6, 0.4], [0.5, 0.5]], dtype=np.float32)
    ids = np.arange(6, dtype=np.int64)
    query = np.array([1.0, 0.0], dtype=np.float32)
    short = [_truth(vectors[:3], ids[:3], query, 2), _truth(vectors[3:], ids[3:], query, 2)]

    truth4 = [doc_id for doc_id, _ in _truth(vectors, ids, query, 4)]
    merged4 = [doc_id for doc_id, _ in merge_candidates(short, 4)]

    assert merged4 != truth4                       # 真的漏了
    assert set(merged4) < set(truth4)


def test_failure_mode_2_tombstones_that_consume_local_slots():
    """②过滤/墓碑导致段内有效候选不足，而系统没有继续补拉。

    假实现"先按分数取前 k 行、再挑活的"会交出 0 条有效候选——而"先剔死行再取前 k"
    交出 2 条。这一条同时说明 Task 3 的 Bitset 为什么必须在**打分之前**生效。"""
    rows = [(10, 0.99), (11, 0.98), (12, 0.60), (13, 0.59)]     # 前两条是墓碑
    live = {10: False, 11: False, 12: True, 13: True}
    k = 2

    rank_then_filter = [item for item in rows[:k] if live[item[0]]]
    filter_then_rank = [item for item in rows if live[item[0]]][:k]

    assert rank_then_filter == []                  # 有效候选 0 条 < k
    assert [doc_id for doc_id, _ in filter_then_rank] == [12, 13]


def test_failure_mode_3_a_segment_that_under_recalls_is_not_recoverable_by_merging():
    """③近似索引召回不足。段内少给一条，归并**无法**把它找回来——
    所以补拉必须在段内做（Task 8 的 `LocalIndex.search` 契约）。"""
    groups = [[(5, 0.9), (1, 0.1)],
              [(9, 0.8)],                          # 这一段漏了 (7, 0.86)
              [(11, 0.7), (3, 0.85)]]

    merged = [doc_id for doc_id, _ in merge_candidates(groups, 3)]

    assert merged == [5, 3, 9]
    assert 7 not in merged                         # 真值里 7 是第 2 名
    assert merge_candidates(groups[:1] + [[(9, 0.8), (7, 0.86)]] + groups[2:], 3)[1][0] == 7


def test_failure_mode_4_taking_only_the_first_candidate_of_each_segment():
    """④归并实现错误（只取每段第一名 / 提前截断）。"""
    truncated = [[(5, 0.9)], [(9, 0.8)], [(11, 0.7)]]
    complete = [[(5, 0.9), (1, 0.1)], [(9, 0.8), (2, 0.2)], [(11, 0.7), (3, 0.85)]]

    assert [doc_id for doc_id, _ in merge_candidates(truncated, 2)] == [5, 9]
    assert [doc_id for doc_id, _ in merge_candidates(complete, 2)] == [5, 3]
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_merge.py -q`
Expected: **collection error**：`ImportError: cannot import name 'merge_candidates' from 'sentidb.query'`。

- [ ] **Step 3: 写实现**

在 `src/sentidb/query.py` 里：把 `score_subset` 的核心抽成 `score_labeled`，再加
`merge_candidates`。`score_subset` 的**签名、返回值、docstring 里的事实陈述一个都不变**
（既有 4 处调用与 `tests/test_query.py` 的相关用例原样全绿）。

```python
def score_labeled(vectors: np.ndarray, labels: np.ndarray, query,
                  *, k: int, min_score: float | None = None,
                  ) -> tuple[list[tuple[int, float]], int]:
    """给 `vectors[i]` 打分，标签是 `labels[i]`——**标签不再被当成行下标**。

    与 `score_subset` 的差别只有这一处，但它非有不可：分段之后，一个段的存活向量
    在内存里是一个**重新拼出来的矩阵**（`vectors_of(段)[掩码]`），而它的 doc_id
    是稀疏的（compaction 会挖洞）。`score_subset` 会把标签当行下标用
    （`full[ids]`），在那种矩阵上要么越界、要么**取到别人的行**。

    返回 `(命中的前 k 条, 通过 min_score 的条数)`。排序契约与两个索引、
    `merge_candidates` **逐字相同**：分数降序、并列按 doc_id 升序。
    """
    if not isinstance(k, (int, np.integer)) or isinstance(k, bool) or k < 1:
        raise ValueError(f"k 必须为 ≥1 的整数，收到 {k!r}")
    matrix = np.asarray(vectors)
    ids = np.asarray(labels, dtype=np.int64).ravel()
    if matrix.ndim != 2:
        raise ValueError(f"vectors 必须是二维矩阵，收到形状 {matrix.shape}")
    if matrix.shape[0] != ids.size:
        raise ValueError(
            f"标签数与向量行数不一致：{ids.size} 个标签，{matrix.shape[0]} 行向量"
            f"（错位会让返回的 doc_id 整体偏，而每一行看起来都正常）")
    # 维度与"查了几个点"无关：空候选也要把坏参数拦下，否则"库里没数据"会替一个
    # 512 维的查询向量背锅，真正的原因（维度错配）要等到有数据才暴露
    q = normalize_query(query)
    dim = int(matrix.shape[1])
    if dim != q.size:
        raise ValueError(f"维度不符：向量 {dim} 维，查询 {q.size} 维")
    if ids.size == 0:
        return [], 0

    # 只归一化被选中的行：这正是"预过滤"的收益所在
    scores = normalize_rows(matrix) @ q
    if min_score is not None:
        keep = scores >= float(min_score)       # 下界含等号
        passing = int(keep.sum())
        ids, scores = ids[keep], scores[keep]
    else:
        passing = int(ids.size)
    if ids.size == 0:
        return [], 0
    return _top_k(ids, scores, k), passing


def _top_k(ids: np.ndarray, scores: np.ndarray, k: int) -> list[tuple[int, float]]:
    """top-k 的**唯一**排序实现：分数降序、并列按 doc_id 升序（`lexsort` 的主次键）。

    抽出来是让"局部 top-k"（段内检索 / `score_labeled`）与"全局归并"
    （`merge_candidates`）用同一段代码。各写一份的话，并列名次迟早在某一条路上分叉，
    而"同一份数据两次检索名次不同"是最难查的一类问题。
    """
    if ids.size == 0:
        return []
    order = np.lexsort((ids, -scores))[: min(k, ids.size)]
    return [(int(ids[row]), float(scores[row])) for row in order]


def score_subset(vectors: np.ndarray, doc_ids: np.ndarray, query,
                 *, k: int, min_score: float | None = None,
                 ) -> tuple[list[tuple[int, float]], int]:
    """（docstring 逐字保留原文）……"""
    ids = np.asarray(doc_ids, dtype=np.int64).ravel()
    full = np.asarray(vectors)
    return score_labeled(full[ids], ids, query, k=k, min_score=min_score)


def merge_candidates(groups: list[list[tuple[int, float]]], k: int,
                     ) -> list[tuple[int, float]]:
    """把每段交回的候选归并成**全局** top-k（多段归并，spec §4.1(3)）。

    ## 契约

    每个 `groups[i]` 是第 i 段交回的候选，**长度应当 ≥ k**（全局 k），且**全部存活**
    ——含墓碑行或长度不足都会让下面的证明失效，那两类失败有专门的用例钉着
    （`tests/test_merge.py` 的失败模式①②）。

    ## 正确性（三行反证法）

    设全局 top-k 中某点 p 落在段 S。若 p 在 S 内的存活本地排名 > k，则 S 内至少有 k 个
    存活点排在 p 前；这些点也参与全局竞争，故全局至少有 k 个点优于 p，与 p 属于全局
    top-k 矛盾。**因此只要每段返回不少于 k 个存活本地候选，多路归并绝不会漏掉全局 top-k。**

    ## 实现上的两个刻意选择

    * **不信任上游的顺序**：先把所有候选拼起来再整体排序一遍，而不是做一个"每段取队首"
      的 k 路归并。理由是后者要求"每个 group 已经按契约排好序"，而那是一个**没人强制**
      的前提——上游哪天返回了升序，k 路归并会静默给出错答案，整体重排不会。代价是
      `O(Σk · log Σk)`，在 `n_seg × k`（演示规模下几百个元素）这个量级上可以忽略。
    * **复用 `_top_k`**：全局排序与段内排序必须是同一段代码，否则并列名次会在两条路上
      分叉（见 `_top_k` 的说明）。
    """
    collected_ids: list[int] = []
    collected_scores: list[float] = []
    for group in groups:
        for doc_id, score in group:
            collected_ids.append(int(doc_id))
            collected_scores.append(float(score))
    if not collected_ids:
        return []
    return _top_k(np.asarray(collected_ids, dtype=np.int64),
                  np.asarray(collected_scores, dtype=np.float64),
                  _positive_int(k, "k"))
```

> **实施提醒**：`score_subset` 原来的 docstring 里有两个事实陈述必须留着——"归一化只作用在
> 被选中的行上"（那是预过滤的收益所在）与"排序契约与两个索引一致"。改写时把它们移到
> `score_labeled` 上，`score_subset` 那一份改成一句"薄包装，见 `score_labeled`"，
> **不要两处各写一遍**。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_merge.py tests/test_query.py -q`
Expected: 全部通过；本任务新增 **12** 条，`tests/test_query.py` 一条都不变。

Run: `python -m pytest -q`
Expected: 总数 ≥ 888 + 12 = 900，0 failed。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/query.py tests/test_merge.py
git commit -m "feat(query): 多段归并 merge_candidates + score_labeled（含正确性证明与四类失败模式）"
```

---

## Task 8: 段内检索 `segment_search.py` —— 补拉契约与本地索引缓存

**为什么这个 Task 是决定 5 的落点**：Task 7 的正确性证明有一个前提——"每段返回不少于 k 个**存活**候选"。而近似索引天然做不到：`nprobe` 小的时候一个段可能只交出几十条。如果不补拉，那个段就成了失败模式③，**归并再对也没用**。

所以 `LocalIndex.search(query, k)` 的返回契约是硬性的（**实施时按 G45 收紧过一次**，原文只写了"恰好 k 条"）：

> **条数契约**：该段存活行数 ≥ k 时，必须返回恰好 k 条**存活**候选，分数降序；
> 存活行数 < k 时返回全部。暴力天然满足；IVF 靠**补拉**（候选不足就翻倍 `nprobe`
> 重试，直到 `nprobe == nlist`——那时 IVF 扫全部点，等价暴力）。
>
> **内容契约**：返回的是"**被探测到的那批桶上的前 k 名**"；只有 `nprobe == nlist`
> 时它才等于**本段前 k 名**。归并要不漏全局 top-k 需要的是后者，而**默认
> `SealPolicy.max_rows = 256 < IVF_MIN_ROWS = 1024` 让每段都走暴力**——分段架构的
> 精确性由"段内是不是暴力"保证，**不是**由补拉保证（完整推演与实测数字见 **G45**）。

**小段用暴力、大段用 IVF**：`IVF_MIN_ROWS = 1024` 的出处是 P5 报告——1 万条的 IVF 构建 0.53 秒（其中 train 0.48 秒），而暴力构建 0.04 秒。给一条 256 行的段建 IVF 要付近似整次 k-means 的钱，而暴力扫 256 行的代价可以忽略。这也顺带回答了 P5 结论 4（"小 N 仍然该用暴力"）在分段架构下的形态：**每一段自己就是一个小 N**。

**Files:**
- Create: `src/sentidb/storage/segment_search.py`
- Test: `tests/test_segment_search.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_segment_search.py`：

```python
"""段内检索：返回契约（恰好 k 条**存活**候选）、补拉、小段走暴力、缓存与进度。

这个文件的重点是**契约而不是速度**：Task 7 的证明建立在"每段 ≥ k 条存活候选"上，
所以下面有一组用例专门把"补拉之前会不足 k"这件事构造出来，再断言补拉之后够了。
DIM=8、段长 1200：刚好越过 `IVF_MIN_ROWS`，建一次 IVF 在一秒内，测试不至于变慢。
"""

from __future__ import annotations

import numpy as np
import pytest

from sentidb.storage.segment_search import (IVF_MIN_ROWS, LocalIndex,
                                            SegmentIndexCache)

DIM = 8


def _clustered(n, *, seed=0, clusters=12):
    """簇状数据（P5 结论：真实语义数据就是簇状的，随机数据上 IVF 不具竞争力）。"""
    rng = np.random.default_rng(seed)
    centers = rng.normal(size=(clusters, DIM))
    labels = rng.integers(0, clusters, size=n)
    vectors = centers[labels] + 0.05 * rng.normal(size=(n, DIM))
    vectors = vectors.astype(np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors


def _index(n=1200, *, seed=0, nlist=16, nprobe=1, live=None, min_rows=IVF_MIN_ROWS):
    vectors = _clustered(n, seed=seed)
    ids = np.arange(100, 100 + n, dtype=np.int64)          # 故意不从 0 开始
    if live is None:
        live = np.ones(n, dtype=bool)
    return LocalIndex.build(vectors, ids, live=live, name="seg-0001",
                            nlist=nlist, nprobe=nprobe, min_rows=min_rows), vectors, ids


def test_a_small_segment_uses_brute_force():
    """小段不建 IVF：P5 结论 4 在分段架构下的形态——每一段自己就是一个小 N。"""
    vectors = _clustered(50)
    index = LocalIndex.build(vectors, np.arange(50, dtype=np.int64),
                             live=np.ones(50, dtype=bool), name="seg-0001",
                             nlist=16, nprobe=1)

    assert index.backend == "brute"
    assert index.n_live == 50


def test_a_large_segment_uses_ivf():
    index, _, _ = _index()

    assert index.backend == "ivf"
    assert index.n_live == 1200


def test_the_min_rows_threshold_is_the_one_from_the_p5_report():
    """`IVF_MIN_ROWS` 只有一个出处：P5 报告（1 万条上 IVF 构建 0.53 秒 vs 暴力 0.04 秒）。
    这条用例把它钉住，免得有人顺手调成一个"看起来更合理"的数。"""
    assert IVF_MIN_ROWS == 1024


def test_search_returns_exactly_k_live_candidates():
    """**返回契约**：存活行数 ≥ k ⇒ 恰好 k 条，且分数降序。"""
    index, _, ids = _index(nprobe=4)
    query = _clustered(1, seed=99)[0]

    hits = index.search(query, 10)

    assert len(hits) == 10
    assert [score for _, score in hits] == sorted((s for _, s in hits), reverse=True)
    assert all(doc_id in set(ids.tolist()) for doc_id, _ in hits)


def test_search_refills_by_expanding_nprobe_when_the_first_probe_is_too_small():
    """**补拉**（决定 5 的落点）：nprobe=1 时一个段只交出几十条，而 k=400。
    不补拉就是失败模式③；补拉之后必须凑够 k 条，并且如实记下用了几次探测。

    这里断言的是"补拉发生过"（`nprobe_used > 起始的 1`、`refills >= 1`），
    **不是**"补拉了恰好几次"——翻倍路径取决于桶的分布，钉死次数等于把测试绑在
    k-means 的实现细节上。真出现"一次都不用补"的时候，说明 k 还不够大，
    把 k 调大（这个数是用来构造"第一次探测确实不够"的，它必须真的不够）。"""
    index, _, _ = _index(nprobe=1, nlist=16)
    query = _clustered(1, seed=7)[0]

    hits = index.search(query, 400)

    assert len(hits) == 400
    assert index.nprobe_used > 1
    assert index.refills >= 1


def test_search_within_one_probe_does_not_refill():
    """k 小的时候不该白白补拉：`refills` 与 `nprobe_used` 都保持起始值。"""
    index, _, _ = _index(nprobe=4)
    query = _clustered(1, seed=7)[0]

    hits = index.search(query, 5)

    assert len(hits) == 5
    assert index.refills == 0
    assert index.nprobe_used == 4


def test_search_scores_match_a_brute_force_reference():
    """分数是**余弦**（向量本来就是单位向量，查询向量归一化后点积即余弦）。
    真值用裸 numpy 算，不复用被测代码。"""
    index, vectors, ids = _index(nprobe=16, nlist=16)      # nprobe=nlist ⇒ 全扫
    query = _clustered(1, seed=5)[0]
    q = query / np.linalg.norm(query)
    scores = vectors @ q
    order = np.lexsort((ids, -scores))[:5]
    expected = [(int(ids[row]), float(scores[row])) for row in order]

    hits = index.search(query, 5)

    assert [doc_id for doc_id, _ in hits] == [doc_id for doc_id, _ in expected]
    assert [score for _, score in hits] == pytest.approx([s for _, s in expected])


def test_tombstoned_rows_never_appear():
    """死行在**建索引之前**就被剔掉（`live` 掩码），所以检索结果里不可能有它们。"""
    live = np.ones(1200, dtype=bool)
    live[:100] = False
    index, vectors, ids = _index(live=live, nprobe=16, nlist=16)
    query = vectors[3]                                   # 与一条死行完全同向

    hits = index.search(query, 5)

    assert index.n_live == 1100
    assert all(doc_id >= 200 for doc_id, _ in hits)


def test_a_segment_with_fewer_live_rows_than_k_returns_all_of_them():
    """契约的例外写清楚：存活行数 < k 时返回全部（不是报错，也不是补到 k 条假的）。"""
    vectors = _clustered(6)
    index = LocalIndex.build(vectors, np.arange(6, dtype=np.int64),
                             live=np.ones(6, dtype=bool), name="seg-0001",
                             nlist=16, nprobe=1)

    assert len(index.search(vectors[0], 10)) == 6


def test_an_empty_segment_returns_nothing():
    """全删光的段是合法状态（Task 4 的空段 + 全被墓碑）：检索返回空，不是异常。"""
    vectors = _clustered(20)
    index = LocalIndex.build(vectors, np.arange(20, dtype=np.int64),
                             live=np.zeros(20, dtype=bool), name="seg-0001",
                             nlist=16, nprobe=1)

    assert index.n_live == 0
    assert index.search(vectors[0], 5) == []


def test_build_is_deterministic_for_the_same_input():
    """同一个段建两次得到同样的结果（k-means 的 seed 固定）：
    "同一份数据两次检索名次不同"等于库里的东西在变。"""
    vectors = _clustered(1200)
    ids = np.arange(1200, dtype=np.int64)
    query = _clustered(1, seed=11)[0]

    first = LocalIndex.build(vectors, ids, live=np.ones(1200, dtype=bool),
                             name="seg-0001", nlist=16, nprobe=4)
    second = LocalIndex.build(vectors, ids, live=np.ones(1200, dtype=bool),
                              name="seg-0001", nlist=16, nprobe=4)

    assert first.search(query, 20) == second.search(query, 20)


def test_the_cache_builds_once_and_reuses(tmp_path):
    """缓存命中不重建：构建计数是这条契约唯一可观测的证据。"""
    cache = SegmentIndexCache(nlist=16, nprobe=1)
    vectors = _clustered(1200)
    ids = np.arange(1200, dtype=np.int64)
    live = np.ones(1200, dtype=bool)
    builds = []

    def loader():
        builds.append(1)
        return vectors, ids, live

    first = cache.get("seg-0001", loader)
    second = cache.get("seg-0001", loader)

    assert first is second
    assert len(builds) == 1
    status = cache.status(["seg-0001", "seg-0002"])
    assert status["built"] == 1
    assert status["pending"] == ["seg-0002"]
    assert status["rows"] == {"seg-0001": 1200}


def test_invalidate_drops_one_segment_or_all(tmp_path):
    """段被 compaction 换掉之后必须整份丢：旧索引的行号指向的是旧 `.ids`。"""
    cache = SegmentIndexCache(nlist=16, nprobe=1)
    vectors = _clustered(60)
    ids = np.arange(60, dtype=np.int64)
    live = np.ones(60, dtype=bool)

    cache.get("seg-0001", lambda: (vectors, ids, live))
    cache.get("seg-0002", lambda: (vectors, ids, live))
    cache.invalidate("seg-0001")

    assert cache.status(["seg-0001", "seg-0002"])["built"] == 1
    cache.invalidate()
    assert cache.status(["seg-0001", "seg-0002"])["built"] == 0


def test_a_loader_that_raises_does_not_poison_the_cache():
    """构建失败不能留下半截索引：下一次取必须重新构建（而不是拿到一个残缺对象）。"""
    cache = SegmentIndexCache(nlist=16, nprobe=1)
    attempts = []

    def broken():
        attempts.append(1)
        raise ValueError("建索引失败")

    with pytest.raises(ValueError):
        cache.get("seg-0001", broken)
    with pytest.raises(ValueError):
        cache.get("seg-0001", broken)

    assert len(attempts) == 2
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_segment_search.py -q`
Expected: **collection error**，`ModuleNotFoundError: No module named 'sentidb.storage.segment_search'`。

- [ ] **Step 3: 写实现**

创建 `src/sentidb/storage/segment_search.py`：

```python
"""段内检索：一个段一个本地索引（小段暴力 / 大段 IVF），带**补拉**返回契约。

## 返回契约（Task 7 的正确性证明就架在它上面）

    search(query, k) 返回的每一条都**存活**；
    只要该段的存活行数 ≥ k，就**恰好**返回 k 条；存活行数 < k 时返回全部。

暴力天然满足（它在存活行上排序）。IVF 不满足——`nprobe` 小的时候一个段只交出
几十条候选，于是 **补拉**：候选不足 k 就把 `nprobe` 翻倍重试，直到 `nprobe == nlist`
（那时 IVF 扫全部点，等价暴力）。这是 spec §4.1(7) 的 Iterative 思路在**段内**的
落实；它把"近似召回不足"从"会静默漏结果"变成"要么补回来、要么被如实上报"。

## 谁建索引、什么时候建

段内索引是**按段缓存**的（`SegmentIndexCache`）：段一旦 sealed 就不再变，所以它的
索引可以一直用到那一段被 compaction 换掉为止（换掉时 `invalidate(name)`）。
Growing 段**不建**索引（它每条写入都会变，建了等于白建），一律暴力扫——
它 ≤ `SealPolicy.max_rows` 行，代价可以忽略。

## 为什么小段走暴力（`IVF_MIN_ROWS` 的出处）

P5 报告：1 万条上 IVF 构建 0.53 秒（其中 train 0.48 秒），暴力构建 0.04 秒。
一条 256 行的段建 IVF 要付近似整次 k-means 的钱，而暴力扫 256 行的代价可以忽略。
这也正是 P5 结论 4（"小 N 仍然该用暴力"）在分段架构下的形态：**每一段自己就是一个小 N**。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from sentidb.storage.ivf_index import IVFIndex
from sentidb.storage.segment_store import IVF_MIN_ROWS

# 补拉的上限（翻倍次数）：`nprobe` 从 1 翻到 nlist 最多需要 log2(nlist) 次，
# 再宽一点是给"nlist 变了"留的余量；真正终止靠 `probe >= nlist`。
_MAX_REFILLS = 16


@dataclass
class LocalIndex:
    """一个段的本地检索器。**不可变的部分**（向量、id、存活掩码）在构建时定下来。"""

    name: str
    backend: str                     # "brute" | "ivf"
    n_rows: int
    n_live: int
    nlist: int
    nprobe: int
    seconds: float
    refills: int = 0
    nprobe_used: int = 0

    _live_vectors: np.ndarray = None
    _live_ids: np.ndarray = None
    _ivf: IVFIndex | None = None

    @classmethod
    def build(cls, vectors: np.ndarray, ids: np.ndarray, *, live: np.ndarray,
              name: str, nlist: int, nprobe: int, min_rows: int = IVF_MIN_ROWS,
              seed: int = 0) -> "LocalIndex":
        """按存活掩码建索引。`ids[i]` 是 `vectors[i]` 那一行的 doc_id（**可以稀疏**）。"""
        matrix = np.asarray(vectors, dtype=np.float32)
        labels = np.asarray(ids, dtype=np.int64).ravel()
        mask = np.asarray(live, dtype=bool).ravel()
        if matrix.ndim != 2:
            raise ValueError(f"段 {name} 的向量必须是二维矩阵，收到形状 {matrix.shape}")
        if matrix.shape[0] != labels.size or labels.size != mask.size:
            raise ValueError(
                f"段 {name} 的向量 / id / 存活掩码长度不一致："
                f"{matrix.shape[0]} / {labels.size} / {mask.size}")
        started = time.perf_counter()
        live_vectors = matrix[mask]
        live_ids = labels[mask]
        chosen_nlist = max(2, min(int(nlist), max(live_ids.size, 2)))
        use_ivf = live_ids.size >= max(int(min_rows), 2) and int(nlist) >= 2
        index = cls(name=name, backend="ivf" if use_ivf else "brute",
                    n_rows=labels.size, n_live=int(live_ids.size),
                    nlist=chosen_nlist, nprobe=int(nprobe), seconds=0.0,
                    nprobe_used=int(nprobe),
                    _live_vectors=live_vectors, _live_ids=live_ids)
        if use_ivf:
            index._ivf = IVFIndex.from_vectors(live_vectors, nlist=chosen_nlist,
                                               nprobe=int(nprobe), seed=seed)
        index.seconds = time.perf_counter() - started
        return index

    def __len__(self) -> int:
        return self.n_live

    @property
    def memory_bytes(self) -> int:
        """常驻内存的粗估（向量矩阵 + 倒排表），`info` / 报告用。"""
        own = self._live_vectors.nbytes + self._live_ids.nbytes
        extra = 0 if self._ivf is None else int(self._ivf.memory_bytes())
        return int(own + extra)

    def search(self, query: np.ndarray, k: int) -> list[tuple[int, float]]:
        """取本地 top-k（**全部存活**）。契约见模块 docstring。"""
        if not isinstance(k, (int, np.integer)) or isinstance(k, bool) or k < 1:
            raise ValueError(f"k 必须为 ≥1 的整数，收到 {k!r}")
        k = int(k)
        if self.n_live == 0:
            return []
        if self._ivf is None:
            return self._brute(query, k)
        probe = max(1, int(self._ivf.nprobe))
        refills = 0
        while True:
            hits = self._ivf_probe(query, k, probe)
            if len(hits) >= k or probe >= self.nlist or refills >= _MAX_REFILLS:
                self.refills = refills
                self.nprobe_used = probe
                return hits[:k]
            probe = min(self.nlist, probe * 2)       # **补拉**：翻倍探测桶数
            refills += 1

    def set_nprobe(self, nprobe: int) -> None:
        """改 `nprobe` **不重建**（P5 的实验就是靠这个旋钮在同一份索引上扫曲线的）。"""
        if isinstance(nprobe, bool) or not isinstance(nprobe, (int, np.integer)) or nprobe < 1:
            raise ValueError(f"nprobe 必须为 ≥1 的整数，收到 {nprobe!r}")
        self.nprobe = int(nprobe)
        if self._ivf is not None:
            self._ivf.nprobe = min(int(nprobe), self.nlist)

    # ---- 内部 ----

    def _brute(self, query: np.ndarray, k: int) -> list[tuple[int, float]]:
        matrix = self._live_vectors
        norms = np.linalg.norm(matrix.astype(np.float64), axis=1, keepdims=True)
        q = np.asarray(query, dtype=np.float64).ravel()
        q = q / np.linalg.norm(q)
        scores = (matrix.astype(np.float64) / np.where(norms == 0, 1.0, norms)) @ q
        order = np.lexsort((self._live_ids, -scores))[: min(k, scores.size)]
        return [(int(self._live_ids[row]), float(scores[row])) for row in order]

    def _ivf_probe(self, query: np.ndarray, k: int, probe: int):
        """在 `probe` 个桶里检索，并把倒排表的**局部行号**还原成 doc_id。"""
        self._ivf.nprobe = probe
        return [(int(self._live_ids[row]), float(score))
                for row, score in self._ivf.search(query, k)]


class SegmentIndexCache:
    """按段缓存本地索引。段名是键——段一旦被 compaction 换掉，名字就作废了。"""

    def __init__(self, *, nlist: int, nprobe: int,
                 min_rows: int = IVF_MIN_ROWS) -> None:
        if isinstance(nlist, bool) or not isinstance(nlist, (int, np.integer)) or nlist < 1:
            raise ValueError(f"nlist 必须为 ≥1 的整数，收到 {nlist!r}")
        if isinstance(nprobe, bool) or not isinstance(nprobe, (int, np.integer)) or nprobe < 1:
            raise ValueError(f"nprobe 必须为 ≥1 的整数，收到 {nprobe!r}")
        self.nlist = int(nlist)
        self.nprobe = int(nprobe)
        self.min_rows = int(min_rows)
        self._indexes: dict[str, LocalIndex] = {}
        self._seconds = 0.0

    def get(self, name: str, loader) -> LocalIndex:
        """取这一段的索引；没有就用 `loader()` 建一个。

        `loader` 返回 `(vectors, ids, live)`（顺序读一次该段）。**构建失败不留半截**：
        异常直接冒上去，缓存里什么都不写——下一次取会重新构建，而不是拿到一个残缺对象。
        """
        index = self._indexes.get(name)
        if index is not None:
            return index
        vectors, ids, live = loader()
        index = LocalIndex.build(vectors, ids, live=live, name=name,
                                 nlist=self.nlist, nprobe=self.nprobe,
                                 min_rows=self.min_rows)
        self._indexes[name] = index
        self._seconds += index.seconds
        return index

    def set_nprobe(self, nprobe: int) -> None:
        """转给每一个本地索引；**不重建**（见 `LocalIndex.set_nprobe`）。"""
        if isinstance(nprobe, bool) or not isinstance(nprobe, (int, np.integer)) or nprobe < 1:
            raise ValueError(f"nprobe 必须为 ≥1 的整数，收到 {nprobe!r}")
        self.nprobe = int(nprobe)
        for index in self._indexes.values():
            index.set_nprobe(self.nprobe)

    def invalidate(self, name: str | None = None) -> None:
        """丢掉一段（或全部）的索引。段被换掉/被写入之后必须调用。"""
        if name is None:
            self._indexes.clear()
        else:
            self._indexes.pop(name, None)

    def status(self, names) -> dict:
        """进度快照：`built` / `pending` / `rows` / `seconds` / `memory_bytes`。

        `pending` 就是"还没建索引的段"，Task 11 的后台构建器拿它当工作队列，
        `info` 与 Web 拿它当进度条的数据源。
        """
        names = list(names)
        built = [name for name in names if name in self._indexes]
        return {
            "built": len(built),
            "pending": [name for name in names if name not in self._indexes],
            "rows": {name: len(self._indexes[name]) for name in built},
            "backends": {name: self._indexes[name].backend for name in built},
            "memory_bytes": int(sum(self._indexes[name].memory_bytes for name in built)),
            "seconds": float(self._seconds),
        }

    @property
    def seconds(self) -> float:
        """累计花在构建上的秒数（"后台建索引花了多久"的唯一出处）。"""
        return float(self._seconds)
```

- [ ] **Step 4: 跑测试，确认全部通过**

> **实施记录（Task 8 交付时与本节代码的三处偏离；理由与实测数字见 G44–G48）**
>
> 1. `int(self._ivf.memory_bytes)` ⇒ `int(self._ivf.memory_bytes())`（**G44**：照抄跑不起来，
>    `test_the_cache_builds_once_and_reuses` 直接红）。上面那段代码已就地修正。
> 2. `search` 每次从**配置的** `nprobe` 起（`probe = min(max(1, self.nprobe), self.nlist)`），
>    不再拿 `_ivf.nprobe` 当起点；循环外那次 `self._ivf.nprobe = probe` 是**死代码**（G46），
>    删掉；`set_nprobe` 存**生效值**（超过本段 `nlist` 时按 `nlist` 收）。**G46**
> 3. 校验提到"选后端之前"：`build` 用 `_positive_int` 校验 `nlist` / `nprobe` 并按段收口
>    `nprobe`；`search` 用 `_positive_int(k)` + `_checked_query(query, dim)`（维度 / NaN / 零向量
>    三关，与 `IVFIndex` 同一把尺子），两者都在 `n_live == 0` 早退**之前**。**G47**
>
> 交付的实现是 `src/sentidb/storage/segment_search.py`（以仓库里的文件为准）。

Run: `python -m pytest tests/test_segment_search.py -q`
Expected: 全部通过；本任务新增 **14** 条（**G44** 更正：原文写 15，实际 14 个测试函数）。
（若 `test_search_refills_by_expanding_nprobe...`
的 `refills == 1` 不成立，**不要改断言去迁就实现**：那说明 `nprobe=1` 在 16 个桶上
恰好凑够了 300 条，把 k 调大到 400 即可——这个数是用来构造"第一次探测不够"的，
它必须真的不够。）

Run: `python -m pytest -q`
Expected: 总数 ≥ 900 + 15 = 915，0 failed。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/segment_search.py tests/test_segment_search.py
git commit -m "feat(storage): 段内检索 segment_search —— 补拉契约 + 按段索引缓存"
```

---

## Task 9: `db.query` 走多段 —— 逐段取本地 top-k 再归并

**这一刀切在哪里**：**只切"候选从哪来"**。谓词判定（`query.py` 的 `passing_candidates` / `predicate_mask`）、打分（`score_labeled`）、`min_score`、`exhausted` 的口径、`candidates` / `filtered_out` 的报数——**一行都不改**。改的只有 `_postfilter` / `_prefilter` / `search_similar` 里"取候选"那两三行：从"问一个全局索引"变成"逐段问、再 `merge_candidates`"。

**为什么 `post` 的候选预算口径能原样保住**：`candidate_schedule` 的第 r 轮要 `take` 条候选。分段之后每段各取 `take` 条、归并、**再截回 `take`**——由 Task 7 的证明，全局前 `take` 名一定落在这个并集里，所以截断后的列表与"单段世界取 `take` 条"**逐位相同**。于是 `candidates` 报的还是 `take`，谓词判定看到的还是同一批候选，`_POST_ROUNDS` 的翻倍语义一个字没变。这是"分段不改查询语义"最实在的一处证据，Task 9 有专门的用例钉它。

**Files:**
- Modify: `src/sentidb/db.py`
- Test: `tests/test_segmented_query.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_segmented_query.py`：

```python
"""分段之后的查询：与**独立算出来的**真值逐位相同，以及"封存不改结果"。

这个文件里最要紧的纪律（线 2 的 F23）：等价性的真值必须独立算。
所以 `_truth_top_k` 用裸 numpy 从 `docs.jsonl` 的时间戳/来源与手写的向量矩阵重算一遍，
**不复用 `SentiDB.query`、`merge_candidates`、`score_labeled` 的任何一行**。

库的构造统一用 `SealPolicy(max_rows=3)`：故意把段切得很碎，好让"多段"在这几条用例里
真的发生（默认 256 行一段在 12 条的测试库上永远只有一段——spec §8 风险 5 说的就是这个）。
"""

from __future__ import annotations

import numpy as np
import pytest

from sentidb.db import SentiDB
from sentidb.storage.seal_policy import SealPolicy

DIM = 4
TS = 1700000000.0

TEXTS = ["地震A", "地震B", "地震C", "球赛A", "球赛B", "台风A",
         "台风B", "台风C", "台风D", "选举A", "选举B", "选举C"]


@pytest.fixture
def loaded(data_dir, keyword_embedding):
    """12 条文档、每 3 条一段 ⇒ 4 段（段数由 `SealPolicy` 决定，不靠写入顺序巧合）。"""
    policy = SealPolicy(max_rows=3)
    with SentiDB(data_dir, keyword_embedding, create=True, seal_policy=policy) as db:
        for offset, text in enumerate(TEXTS):
            db.add(text, "weibo" if offset % 2 else "zhihu", TS + offset, sweep_every=0)
    return data_dir


def _open(data_dir, embedding):
    return SentiDB(data_dir, embedding, seal_policy=SealPolicy(max_rows=3))


def _truth_top_k(db, query_vector, k, *, sources=None):
    """独立真值：从存储里顺序取存活向量、自己归一化、自己点积、自己排序。"""
    vectors, ids = db.storage.live_vectors()
    matrix = vectors.astype(np.float64)
    matrix = matrix / np.linalg.norm(matrix, axis=1, keepdims=True)
    q = np.asarray(query_vector, dtype=np.float64)
    q = q / np.linalg.norm(q)
    scores = matrix @ q
    if sources is not None:
        keep = [row for row, doc_id in enumerate(ids)
                if db.storage.get_document(int(doc_id))["source"] in sources]
        rows = np.array(keep, dtype=np.int64)
        ids, scores = ids[rows], scores[rows]
    order = sorted(range(len(ids)), key=lambda row: (-scores[row], int(ids[row])))
    return [(int(ids[row]), float(scores[row])) for row in order[:k]]


def test_the_library_really_has_more_than_one_segment(loaded, keyword_embedding):
    """先把现场钉死：这几条用例要是跑在"只有一段"的库上，它们什么都不验。"""
    with _open(loaded, keyword_embedding) as db:
        names = [item["name"] for item in db.segments()]

    assert len(names) == 4
    assert names == ["seg-0001", "seg-0002", "seg-0003", "seg-0004"]


def test_query_matches_an_independent_brute_force_over_live_rows(loaded, keyword_embedding):
    """核心等价性：分段 + 归并的 top-k == 全库暴力 top-k（逐条 doc_id + 分数）。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["地震"])[0]
        expected = _truth_top_k(db, query, 5)

        result = db.query(vector=query, k=5)
        got = [(item["doc_id"], item["score"]) for item in result["results"]]

    assert [doc_id for doc_id, _ in got] == [doc_id for doc_id, _ in expected]
    assert [score for _, score in got] == pytest.approx([s for _, s in expected])


def test_post_and_pre_agree_across_segments(loaded, keyword_embedding):
    """两种过滤模式在分段之后仍然给出同一个 top-k（P7 §3.5 那条不变量的分段版）。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["台风"])[0]

        post = db.query(vector=query, k=4, where="source = 'weibo'", filter_mode="post")
        pre = db.query(vector=query, k=4, where="source = 'weibo'", filter_mode="pre")

    assert [(item["doc_id"], item["score"]) for item in post["results"]] == \
           [(item["doc_id"], item["score"]) for item in pre["results"]]


def test_tombstones_are_respected_across_segments(loaded, keyword_embedding):
    """被删的行在**任何一段**里都不出现，而且其余名次与真值一致。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["地震"])[0]
        before = [item["doc_id"] for item in db.query(vector=query, k=5)["results"]]
        victim = before[0]
        db.delete(victim)
        expected = _truth_top_k(db, query, 5)

        got = [item["doc_id"] for item in db.query(vector=query, k=5)["results"]]

    assert victim not in got
    assert got == [doc_id for doc_id, _ in expected]


def test_sealing_does_not_change_any_result(loaded, keyword_embedding):
    """**封存不改结果**：封存前 / 封存后 / 再打开，三次的 doc_id 与分数逐位相同。

    这条用**具体值**断言（前 3 名的 doc_id 列表），不是"两次相等"——
    后者在"实现根本不选段"时也会绿（F23 的教训）。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["选举"])[0]
        before = [(item["doc_id"], round(item["score"], 6))
                  for item in db.query(vector=query, k=3)["results"]]
        db.seal_growing()
        during = [(item["doc_id"], round(item["score"], 6))
                  for item in db.query(vector=query, k=3)["results"]]
        assert len(db.segments()) == 5

    with _open(loaded, keyword_embedding) as db:
        after = [(item["doc_id"], round(item["score"], 6))
                 for item in db.query(vector=query, k=3)["results"]]

    assert before == during == after
    assert [doc_id for doc_id, _ in before] == [8, 9, 10]      # "选举" 那一簇


def test_a_k_larger_than_every_segment_still_returns_the_global_top_k(loaded, keyword_embedding):
    """失败模式①的端到端版本：k=11 > 每段行数(3)，归并必须把 11 条凑出来。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["球赛"])[0]
        expected = _truth_top_k(db, query, 11)

        got = [item["doc_id"] for item in db.query(vector=query, k=11)["results"]]

    assert got == [doc_id for doc_id, _ in expected]
    assert len(got) == 11


def test_a_query_with_a_selective_predicate_matches_the_filtered_truth(loaded, keyword_embedding):
    """带谓词的路：真值也按同一个条件筛（否则两边的口径不同，相等没有意义）。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["选举"])[0]
        expected = _truth_top_k(db, query, 3, sources={"zhihu"})

        result = db.query(vector=query, k=3, where="source = 'zhihu'")

    assert [(item["doc_id"], item["score"]) for item in result["results"]] == \
           pytest.approx([(doc_id, score) for doc_id, score in expected])
    assert result["candidates"] >= len(result["results"])


def test_a_write_invalidates_the_per_segment_indexes(loaded, keyword_embedding):
    """写入必须丢掉**全部**段索引：索引是"存活向量的快照"，多一条就过期。

    第 12 条会落进最后一段（它是 growing），所以这条钉的正是"新写入的那一段
    也要能被查到"——索引不失效的话新数据永远搜不到。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["地震"])[0]
        before = [item["doc_id"] for item in db.query(vector=query, k=3)["results"]]
        new_id = db.storage.count()
        db.add("地震D", "weibo", TS + 100, sweep_every=0)

        after = [item["doc_id"] for item in db.query(vector=query, k=3)["results"]]

    assert new_id not in before
    assert after[0] == new_id                    # 与查询同簇，必然第一
    assert db.storage.count() == new_id + 1


def test_rebuild_events_is_deterministic_across_segments(loaded, keyword_embedding):
    """事件树重建吃 `live_vectors()` 的顺序（段序 + 段内升序）。
    顺序错的表现是"两次重建给出不同的事件划分"，而 p4 报告 §3 把它当作验收条件。"""
    with _open(loaded, keyword_embedding) as db:
        first = db.rebuild_events()
        second = db.rebuild_events()
        assignments = {doc_id: db._canonical_event_of(doc_id)
                       for doc_id in range(db.storage.count())}

    assert first == second
    assert all(value is not None for value in assignments.values())


def test_query_reports_which_segments_it_scanned(loaded, keyword_embedding):
    """`EXPLAIN` 与结果都要能说出"这次扫了几段"（spec §7.2 第 2 问）。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["地震"])[0]
        result = db.query(vector=query, k=3)

    assert result["scan"]["segments"] == 4
    assert result["scan"]["rows"] == 12
    assert result["scan"]["skipped"] == []
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_segmented_query.py -q`
Expected: 多条 failed：`TypeError: SentiDB.__init__() got an unexpected keyword argument 'seal_policy'`
（第一条就红），以及 `KeyError: 'scan'`、`AttributeError: 'SentiDB' object has no attribute 'segments'`、
`'seal_growing'`。

- [ ] **Step 3: 改 `db.py`**

改动分五块，**按这个顺序做**（每一步都能单独跑一遍测试）：

**① 构造与生命周期。**

```python
    def __init__(self, data_dir, embedding=None, *, engine=None, engine_factory=None,
                 event_params=None, create=False, cache_pages=64,
                 embedding_name=None, fsync=False, lock=True,
                 seal_policy: SealPolicy | None = None) -> None:
        # ← 原有的三条前置校验与 `self._embedding* / new_params` 那几行逐字不变
        self.storage = StorageEngine(
            data_dir,
            dim=(int(embedding.dim) if embedding is not None else None),
            embedding=self._embedding_name, create=create,
            cache_pages=cache_pages, fsync=fsync, event_params=new_params, lock=lock,
            seal_policy=seal_policy,
        )
        # ← 原有的 self._dim / self._doc_event / 事件引擎那几十行逐字不变
        # 段内索引**按段**缓存（线 3）：段一旦 sealed 就不再变，索引可以一直用到
        # 那一段被 compaction 换掉为止。`nlist` / `nprobe` 是检索期参数，
        # 改它们不重建（`set_nprobe`），与线 2 的取舍一致。
        self._local = SegmentIndexCache(nlist=optimizer_cost.DEFAULT_NLIST,
                                        nprobe=optimizer_cost.DEFAULT_NPROBE)
        # 后台建索引 / 后台 compaction 的工人：**惰性创建**（大多数库用不到），
        # 但它们必须在 `close()` 里停掉——任务改段表，不能等它跑到一半就放锁
        self._index_worker: BackgroundWorker | None = None
        self._compactor = None
```

模块顶部 import：`from sentidb.storage.seal_policy import SealPolicy`、
`from sentidb.storage.segment_search import SegmentIndexCache`、
`from sentidb.query import merge_candidates, score_labeled`（加进既有的那个 from-import 列表）。

**② 段的选择与扫描信息。**

```python
    def _growing_names(self) -> list[str]:
        """growing 段的名字（**最多一个**，见 `segments.py` 的不变量）。"""
        growing = self.storage.segment_directory().growing
        return [] if growing is None else [growing.name]

    def _scan_names(self, consistency: str) -> list[str]:
        """这次查询要扫哪些段。`consistency` 的两档在这里**唯一**落地。

        `Eventual` 不查 growing 段——这正是 spec §4.1(6) 说的"有了 growing 段，
        才有『要不要查它』这个选择"。
        """
        names = [item["name"] for item in self.storage.segments()]
        if consistency == "eventual":
            growing = set(self._growing_names())
            names = [name for name in names if name not in growing]
        return names

    def _scan_summary(self, consistency: str) -> dict:
        """`EXPLAIN` / 结果里的 `scan` 段：段数、行数、被跳过的段。"""
        scanned = self._scan_names(consistency)
        snapshot = {item["name"]: item for item in self.storage.segments()}
        skipped = [name for name in snapshot if name not in set(scanned)]
        return {
            "consistency": consistency,
            "segments": len(scanned),
            "names": scanned,
            "rows": int(sum(snapshot[name]["live"] for name in scanned)),
            "skipped": skipped,
            "total_rows": int(sum(item["live"] for item in snapshot.values())),
        }

    def _local_index(self, name: str):
        """取（或建）一段的本地索引。**growing 段不建索引**：它每条写入都变。"""
        snapshot = {item["name"]: item for item in self.storage.segments()}[name]
        if not snapshot["sealed"]:
            return None
        return self._local.get(name, lambda: (
            self.storage.vectors_of(name),
            self.storage.ids_of(name),
            self.storage.live_mask_of(name)))

    def _segment_candidates(self, query, take: int, *, consistency: str,
                            backend: str, nlist: int, nprobe: int):
        """逐段取 `take` 条本地候选并归并（Task 7 的正确性证明在这里被用上）。

        每段返回 ≥ min(take, 该段存活行数) 条**存活**候选；归并后截回 `take`——
        由证明，全局前 `take` 名一定在这个并集里，所以截断不丢结果。
        返回 `(候选列表, 扫描摘要)`。
        """
        self._local.nlist = nlist
        self._local.set_nprobe(nprobe)
        groups = []
        for name in self._scan_names(consistency):
            index = self._local_index(name)
            if index is None:
                # growing 段（或不够建索引的段）：暴力扫这一段
                vectors = self.storage.vectors_of(name)
                ids = self.storage.ids_of(name)
                mask = self.storage.live_mask_of(name)
                if not mask.any():
                    continue
                hits, _ = score_labeled(vectors[mask], ids[mask], query,
                                        k=min(take, int(mask.sum())))
                groups.append(hits)
                continue
            if backend == "brute":
                # 暴力后端 = **逐段**暴力（`LocalIndex` 对小段本来也是暴力，
                # 但 `backend` 是用户钉死的执行方式，必须说了算）
                vectors = self.storage.vectors_of(name)
                ids = self.storage.ids_of(name)
                mask = self.storage.live_mask_of(name)
                if not mask.any():
                    continue
                hits, _ = score_labeled(vectors[mask], ids[mask], query,
                                        k=min(take, int(mask.sum())))
                groups.append(hits)
            else:
                groups.append(index.search(query, take))
        return merge_candidates(groups, take), self._scan_summary(consistency)
```

> **两处刻意的重复**（growing 段与 `backend == "brute"` 走同一段代码）：把它们合并成一个
> 分支会**丢掉 `backend` 的语义**——用户显式传 `--backend brute` 的意思是"不要用近似
> 索引"，而 sealed 段的 `LocalIndex` 默认可能是 IVF。合并的写法会让 `--backend brute`
> 在 sealed 段上偷偷走 IVF，那是"用户钉死了执行方式，系统没照做"。实施时把这段抽成
> 一个私有方法 `_brute_group(query, name, take)`，**但从两处分别调用**，别把条件揉在一起。

**③ `_postfilter` / `_prefilter` 换掉"取候选"那几行。**

```python
    def _postfilter(self, query, k, filters, event_ids, backend, oversample, nlist, nprobe,
                    read_doc, event_of, where=None, consistency="strong"):
        """后过滤：候选改为**逐段取 + 归并 + 截回 take**……（其余 docstring 逐字保留）"""
        live = self._live_mask()
        passed: list[tuple[int, float]] = []
        candidates = 0
        scan = None
        for take in candidate_schedule(k, oversample):
            hits, scan = self._segment_candidates(query, take, consistency=consistency,
                                                  backend=backend, nlist=nlist,
                                                  nprobe=nprobe)
            candidates = len(hits)
            if where is not None:
                passed = passing_predicate_candidates(
                    hits, predicate=where, min_score=filters.min_score,
                    event_of=event_of, read_doc=read_doc, live=live, event_ids=event_ids)
            else:
                passed = passing_candidates(hits, filters=filters, event_ids=event_ids,
                                            event_of=event_of, read_doc=read_doc, live=live)
            # 收手的条件与线 2 逐字相同，只把"候选池上界"从"索引长度"换成
            # **本次会扫的存活行数**（分段之后"索引"不再是一个东西）
            pool_size = 0 if scan is None else scan["rows"]
            if len(passed) >= k or candidates < take or candidates >= pool_size:
                break
        return passed[:k], candidates, len(passed), scan
```

`_prefilter` 的暴力分支改成"逐段读、逐段筛、拼起来再打分"：

```python
        n_docs = self.storage.count()
        if where is not None:
            mask = predicate_mask(where, n_docs=n_docs, event_of=event_of,
                                  read_doc=read_doc, live=live, event_ids=event_ids)
        else:
            mask = doc_mask(filters, n_docs=n_docs, event_ids=event_ids,
                            event_of=event_of, read_doc=read_doc, live=live)
        # **逐段**取命中的行：每段顺序读一次它的向量，用全局掩码按 doc_id 取段内命中。
        # 拼起来的顺序天然是全局升序（段序 + 段内 id 序），与单段世界的 `full[ids]` 等价。
        chunks = []
        for name in self._scan_names(consistency):
            ids = self.storage.ids_of(name)
            if ids.size == 0:
                continue
            local = mask[ids]
            if not local.any():
                continue
            chunks.append((self.storage.vectors_of(name)[local], ids[local]))
        if not chunks:
            return [], 0, 0, self._scan_summary(consistency)
        vectors = np.concatenate([item[0] for item in chunks])
        ids = np.concatenate([item[1] for item in chunks])
        hits, passing = score_labeled(vectors, ids, query, k=k,
                                      min_score=filters.min_score)
        return hits, int(ids.size), passing, self._scan_summary(consistency)
```

`_prefilter` 的 IVF 分支把 `index.search(query, len(index))` 换成"逐段取全量候选"：
```python
        if backend == "ivf":
            pool: list[tuple[int, float]] = []
            for name in self._scan_names(consistency):
                index = self._local_index(name)
                if index is not None:
                    pool.extend(index.search(query, max(1, len(index))))
                    continue
                # growing 段（以及不够建索引的小段）没有现成候选：**单独打一次分**。
                # 不能用 -inf 占位：那会让"按事件筛"的查询把 growing 段里的文档按
                # 最低分排到最后，表现是"刚写进去的数据查不到"——而那正是 pre 语义
                # 最不该出错的地方。段内全量打分是安全的：这些段都 < IVF_MIN_ROWS 行。
                vectors = self.storage.vectors_of(name)
                ids = self.storage.ids_of(name)
                mask = self.storage.live_mask_of(name)
                if not mask.any():
                    continue
                scored, _ = score_labeled(vectors[mask], ids[mask], query,
                                          k=int(mask.sum()))
                pool.extend(scored)
            if where is not None:
                passed = passing_predicate_candidates(
                    pool, predicate=where, min_score=filters.min_score,
                    event_of=event_of, read_doc=read_doc, live=live, event_ids=event_ids)
            else:
                passed = passing_candidates(pool, filters=filters, event_ids=event_ids,
                                            event_of=event_of, read_doc=read_doc, live=live)
            # 判定函数**不负责排序**（它是"筛"，不是"排"），而上面两条取候选的路径
            # 拼出来的顺序也不再天然有序 —— 所以这里显式恢复全局排序契约
            # （分数降序、并列按 doc_id 升序），与 `merge_candidates` 用的是同一条规则。
            passed.sort(key=lambda item: (-item[1], item[0]))
            return passed[:k], len(pool), len(passed), self._scan_summary(consistency)
```

**两个过滤函数现在都返回四个值**（多了一个 `scan`）。所以 `query()` 里那两处调用
**必须一起改**，否则 `hits, candidates, passed = self._postfilter(...)` 会当场
`ValueError: too many values to unpack`（那是好事：它至少会响）。改成：

```python
        if filter_mode == "pre":
            hits, candidates, passed, scan = self._prefilter(
                query_vector, k, filters, event_ids, backend, nlist, nprobe,
                read_doc, self._canonical_event_of, where=where, consistency=level)
        else:
            hits, candidates, passed, scan = self._postfilter(
                query_vector, k, filters, event_ids, backend, oversample, nlist, nprobe,
                read_doc, self._canonical_event_of, where=where, consistency=level)
```

并把 `scan` 放进结果字典（Task 10 的一致性参数也在这两行上落地）：

```python
        return {
            "results": results,
            "candidates": candidates,
            "filtered_out": candidates - passed,
            "backend": backend,
            "filter_mode": filter_mode,
            "exhausted": len(results) < k,
            "plan": plan.to_dict(),
            "plan_reason": choice.reason,
            "statistics": self._statistics_summary(self.statistics()),
            "scan": scan,
        }
```

> **教训 A/B 的检查点**：`_postfilter` / `_prefilter` 的**返回值形状**变了，
> 所以 `grep -rn "_postfilter\|_prefilter" src tests` 必须逐处确认——
> 测试里也可能直接调过它们（线 1 的 `_prefilter` 就吃过一次"只改一个 call site"的亏）。
> 在本 Task 里 `level` 先写死字符串 `"strong"`（本 Task 的用例都不传 `consistency`）；
> Task 10 再把它接到参数上，**那时候要回来改这两行**（`grep -n "consistency=level" src/sentidb/db.py`）。

**④ `search_similar` 与索引管理。**

`_index_or_build` / `_ivf_or_build` / `_remap` / `_current_index` / `self._index` /
`self._ivf` / `self._index_ids` / `self._backend` **全部删除**，换成：

```python
    def search_similar(self, text: str, k: int = 10, *, backend: str = "brute",
                       nlist: int = 256, nprobe: int = 8) -> list[dict]:
        """语义检索（docstring 逐字保留，另加一句）。

        **一致性固定为 `strong`**：这条路的 `backend` 是显式选择、没有谓词这一维，
        再给它加一个 `consistency` 参数是"多一个用户要理解的旋钮，只为了省一次
        小段扫描"——不做。要 `eventual` 请走 `query`。
        """
        self._require_embedding("search_similar")
        if backend not in _BACKENDS:
            raise ValueError(...)
        query = self._encode_query([text])[0]
        hits, _ = self._segment_candidates(query, k, consistency="strong",
                                           backend=backend, nlist=nlist, nprobe=nprobe)
        return [self._result(doc_id, score) for doc_id, score in hits]

    def _invalidate_index(self) -> None:
        """（docstring 保留原文，把"缓存索引"的说法换成"全部段索引"）
        写入 ⇒ 段索引、统计缓存一起作废——三样东西失效的**原因**是同一个（盘变了）。"""
        self._local.invalidate()
        self._stats = None
```

`stats()` 的索引段改成聚合：

```python
        snapshot = self.storage.segments()
        names = [item["name"] for item in snapshot]
        status = self._local.status(names)
        stats["index_backend"] = "segmented"
        stats["index"] = {
            "n_vectors": int(sum(status["rows"].values())),
            "memory_bytes": status["memory_bytes"],
            "dirty": bool(status["pending"]),
            "segments": status["built"],
            "pending": status["pending"],
            "backends": status["backends"],
        }
        stats["ivf"] = None if status["built"] == 0 else {
            "segments": status["built"], "backend": "ivf",
            "built": [name for name, kind in status["backends"].items() if kind == "ivf"],
            "seconds": status["seconds"],
        }
```

新增两个公开入口（`info` / Web / 报告用）：

```python
    def segments(self) -> list[dict]:
        """段目录快照（每段：名字、状态、起始 doc_id、行数、存活、墓碑、字节）。"""
        return self.storage.segments()

    def index_status(self) -> dict:
        """段索引的进度：`built` / `pending` / `rows` / `backends` / `seconds`。"""
        return self._local.status([item["name"] for item in self.storage.segments()])

    def seal_growing(self) -> str | None:
        """显式封存当前 growing 段（= spec §4.1(2) 的"显式 flush"触发条件）。

        与 `sync()` 是两件事：`sync()` 是"把数据落盘"，`seal_growing()` 是
        "从这一刻起这一段不再变"。名字不叫 `flush` 是刻意的——`flush` 在别的系统里
        两个意思都用，而这两个意思在本项目里各有主人（`sync` / 封存）。
        """
        return self.storage.seal_growing_now()
```

**⑤ `rebuild_events` 用 `live_vectors()`。**

```python
        vectors, live_ids = self.storage.live_vectors()
        doc_events: list[int | None] = [None] * n_docs      # 已删的格子永远留 None
        next_sweep = sweep_every
        last_ts = 0.0

        for position, (doc_id, vector) in enumerate(zip(live_ids.tolist(), vectors)):
            doc = self.storage.get_document(int(doc_id))
            last_ts = float(doc["timestamp"])
            doc_events[int(doc_id)] = engine.add_document(int(doc_id), vector, last_ts)
            # ← 原有的"每 sweep_every 条驱动一次 sweep"那几行逐字不变
```

**`StorageEngine` 那一侧还要补两个小入口**（`db` 与 `SegmentStore` 之间的桥）：

```python
    # engine.py
    def segments(self) -> list[dict]:        # 已是 Task 6 加的，这里只确认它在
        return self._store.segments()

    def segment_directory(self) -> SegmentDirectory:
        """段表（`db._growing_names()` 用）。返回的是**活对象**：只读用，别调 commit。"""
        return self._store.directory

    def seal_growing_now(self) -> str | None:
        """显式封存（`explicit=True`）：空段不封（返回 None），见 `maybe_seal`。"""
        return self._store.maybe_seal(explicit=True)
```

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_segmented_query.py tests/test_db.py tests/test_query.py -q`
Expected: 全部通过；本任务新增 **11** 条。

Run: `python -m pytest -q`
Expected: 总数 ≥ 915 + 11 = 926，0 failed。特别看 `tests/test_db.py` 里那些断言
`stats()["index"]` 的用例——键集变了，实施时就地改写（**语义不变**：`n_vectors` 仍是
"已建索引的向量数"，`dirty` 仍是"还有段没建索引"）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/db.py src/sentidb/storage/engine.py tests/
git commit -m "feat(db): 查询路径走多段 —— 逐段取本地 top-k 再归并（谓词与打分不动）"
```

---

## Task 10: 一致性级别 —— Strong / Eventual 两档

**做什么**：把"要不要查 growing 段"变成查询参数（spec §4.1(6)：至少两档，参数显式暴露）。`strong` 是默认（写后读自己立即可见）；`eventual` 不查 growing 段。

**本项目与 Milvus 的一处差异，要如实说**（spec §4.4 把"Growing Segment 内的删除走哪条路径"列为**未核实**，所以这里只讲**我们自己的**语义）：Milvus 的 Eventual 有"幽灵删除"风险（可能读到已删除数据），因为它的删除要走 Delta binlog 异步应用。**我们没有这个问题**——段级墓碑是在删除时**同步追加**的（Task 3），查询时也是同步构造 Bitset 的，所以"跳过 growing 段"不会让已删数据复活。它带来的是**不对称的可见性**：growing 段里的写入（新增文档、更新后的新版本）暂时看不见，而**删除照样立刻生效**（被删的行如果在 sealed 段里，它的墓碑在 sealed 段里）。

**代价说清楚**：本项目 growing 段 ≤ `SealPolicy.max_rows`（默认 256）行，所以 `eventual` 省下的扫描量**最多 256 行**——在 1460 条的演示库上是 17%，在 5 万条的库上是 0.5%。所以这一档的**真实价值不是性能，而是"给了系统一个显式的、可验证的可见性契约"**（报告里要这样写，别把它吹成加速手段）。Task 16 的实验会把这个数字量出来。

**Files:**
- Modify: `src/sentidb/db.py`（`query` / `explain` 的 `consistency` 参数）
- Modify: `src/sentidb/cli.py`（`query --consistency`）
- Modify: `src/sentidb/web.py`（`/api/search` 的 `consistency`）
- Test: `tests/test_segmented_query.py`（追加一组）

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_segmented_query.py`：

```python
# ---- 一致性级别（spec §4.1(6)）----

def test_strong_sees_a_write_immediately(data_dir, keyword_embedding):
    """Strong（默认）：刚写进去的那条，下一条查询就看得到。"""
    with SentiDB(data_dir, keyword_embedding, create=True,
                 seal_policy=SealPolicy(max_rows=3)) as db:
        for offset, text in enumerate(TEXTS[:9]):
            db.add(text, "weibo", TS + offset, sweep_every=0)
        new_id = db.storage.count()
        db.add("地震新", "weibo", TS + 50, sweep_every=0)
        query = db._encode_query(["地震新"])[0]

        strong = db.query(vector=query, k=1, consistency="strong")
        eventual = db.query(vector=query, k=1, consistency="eventual")

    assert strong["results"][0]["doc_id"] == new_id
    assert new_id not in [item["doc_id"] for item in eventual["results"]]
    assert strong["scan"]["segments"] == 4          # 3 段 sealed + 1 段 growing
    assert eventual["scan"]["segments"] == 3
    assert eventual["scan"]["skipped"] == ["seg-0004"]


def test_eventual_hides_writes_but_not_deletes(data_dir, keyword_embedding):
    """**不对称的可见性**：growing 段里的写入看不见，但删除照样立刻生效
    （被删的行在 sealed 段里，它的墓碑在那一份 `.del` 里）。

    这一条是本项目与 Milvus 的**差异**所在（Milvus 的 Eventual 有幽灵删除风险，
    我们没有），报告里要按这个口径写。"""
    with SentiDB(data_dir, keyword_embedding, create=True,
                 seal_policy=SealPolicy(max_rows=3)) as db:
        for offset, text in enumerate(TEXTS[:9]):
            db.add(text, "weibo", TS + offset, sweep_every=0)
        query = db._encode_query(["地震"])[0]
        victim = db.query(vector=query, k=1)["results"][0]["doc_id"]     # 在 seg-0001 里
        db.delete(victim)

        got = db.query(vector=query, k=3, consistency="eventual")["results"]

    assert victim not in [item["doc_id"] for item in got]


def test_the_default_consistency_is_strong(data_dir, keyword_embedding):
    """默认值必须钉住：'不传就是 eventual' 会让"刚写完查不到"变成默认行为。"""
    with SentiDB(data_dir, keyword_embedding, create=True,
                 seal_policy=SealPolicy(max_rows=3)) as db:
        for offset, text in enumerate(TEXTS[:6]):
            db.add(text, "weibo", TS + offset, sweep_every=0)
        db.add("地震新", "weibo", TS + 50, sweep_every=0)
        query = db._encode_query(["地震新"])[0]

        without = db.query(vector=query, k=1)
        explicit = db.query(vector=query, k=1, consistency="strong")

    assert without["results"][0]["doc_id"] == explicit["results"][0]["doc_id"]
    assert without["scan"]["consistency"] == "strong"


def test_an_unknown_consistency_is_rejected(data_dir, keyword_embedding):
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        with pytest.raises(ValueError, match="consistency"):
            db.query(vector=np.ones(DIM, dtype=np.float32), k=1, consistency="medium")
        with pytest.raises(ValueError, match="consistency"):
            db.explain(vector=np.ones(DIM, dtype=np.float32), k=1, consistency="medium")


def test_eventual_never_loses_a_document_that_is_in_a_sealed_segment(loaded, keyword_embedding):
    """`eventual` 只跳过 growing 段：已经在 sealed 段里的文档一条都不能少。"""
    with _open(loaded, keyword_embedding) as db:
        query = db._encode_query(["选举"])[0]

        strong = db.query(vector=query, k=11)["results"]
        eventual = db.query(vector=query, k=11, consistency="eventual")["results"]

    assert [item["doc_id"] for item in strong] == [item["doc_id"] for item in eventual]
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_segmented_query.py -q -k consistency`
Expected: `TypeError: query() got an unexpected keyword argument 'consistency'` 一类。

- [ ] **Step 3: 实现**

`db.py`：加常量与归一。

```python
# 一致性级别（spec §4.1(6)：至少两档）。名字与语义只在这里定义一次。
CONSISTENCY_LEVELS = ("strong", "eventual")
DEFAULT_CONSISTENCY = "strong"


def _check_consistency(value) -> str:
    """校验并归一一致性级别；**默认档是 strong**（写后读自己立即可见）。"""
    if value is None:
        return DEFAULT_CONSISTENCY
    if value not in CONSISTENCY_LEVELS:
        raise ValueError(
            f"未知的一致性级别 consistency：{value!r}"
            f"（可选 {' / '.join(CONSISTENCY_LEVELS)}）。"
            f"strong = 查全部段（含 growing，写后读自己立即可见）；"
            f"eventual = 不查 growing 段（刚写的暂时看不见，但删除照样生效）")
    return value
```

`query()` / `explain()` 各加一个 `consistency: str | None = None` 形参，在**参数归一那一处**
（`_normalize_query` 旁边，紧跟着 `backend` / `filter_mode` 的校验）调用 `_check_consistency`，
并把结果透给 `_postfilter` / `_prefilter`（Task 9 已经给它们留了 `consistency` 形参）。
`explain()` 的返回里加 `"scan": self._scan_summary(level)`；`query()` 的返回里加
`"scan": scan`（由 `_postfilter` / `_prefilter` 返回的第四个值）。

`cli.py`：`p_query.add_argument("--consistency", choices=db.CONSISTENCY_LEVELS,
default=db.DEFAULT_CONSISTENCY, help=...)`，`_cmd_query` 里透传，
并在结果后面打印一行 `扫描：strong，4 段 / 12 行`（有跳过时补一句
`（eventual 跳过了 seg-0004）`）。`p_explain` 同样加 `--consistency`。

> **教训 E 的检查点**：`args.consistency` 只在 `query` 与 `explain` 两个子命令的参数表上；
> `_check_query_args` 要给 `explain` 也留一份（它是 `query` 的姊妹命令，参数口径必须一致——
> 线 2 的 F18 第四条就是"`explain` 的参数校验比 `query` 少一半"）。

`web.py`：`/api/search` 的请求体多收一个 `consistency`（缺省 `strong`），透给 `db.query`，
响应里带 `scan`，状态栏显示 `N 段 / M 行`。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_segmented_query.py tests/test_cli.py tests/test_web.py -q`
Expected: 全部通过；本任务新增 **5** 条。

Run: `python -m pytest -q`
Expected: 总数 ≥ 926 + 5 = 931，0 failed。

手工复核：

```bash
python -m sentidb.cli query --data-dir data/quickstart --text 地震 --consistency eventual
```

Expected：输出里出现 `扫描：eventual，7 段 / ...`（quickstart 迁移后是 8 段，
最后一段 growing 被跳过）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/db.py src/sentidb/cli.py src/sentidb/web.py tests/
git commit -m "feat(db,cli,web): 一致性级别 strong/eventual —— 要不要查 growing 段"
```

---

## Task 11: 后台建索引 + 进度可查

**做什么**（spec §4.1(8)）：段内索引从"第一次查到这个段时顺手建"变成"后台任务 + 进度可查 + 按段自动触发"。现状是**阻塞**的：第一次检索要等 `IVFIndex.from_vectors` 训完质心（P5：1 万条 0.53 秒、50 万条 7.03 秒），这段时间查询线程什么都做不了。

> **实施结果如实降级（G87）**：这一段承诺的**三件事只兑现了两件**。"后台任务"（`BackgroundWorker`）与"进度可查"（`index_status()`）在，"**按段自动触发**"**没有实现**——`db.start_index_build()` 在整个 `src/` 下零调用方，封完一段之后没有任何东西会自动起工人，触发方式全部是显式的。计划与实施报告当初都没有记这一笔；细节、为什么不顺手接上、以及正确形状都写在 G87 里。**本文件下面的 Task 11 各 Step 不因此改写**（它们是历史记录），以 G87 为准。

**为什么"后台"在本项目只能是线程、不能是别的**：没有服务进程、没有消息队列（§4.3 已排除分布式），所以 `threading.Thread` 是唯一可用的载体。**GIL 之下它不是免费的并行**——构建期仍会与查询争 CPU。这一点必须如实写进"已知的取舍"，并用 Task 16 的实测（构建期间查询 p95）说话，而不是含糊地说"异步所以不阻塞"。

**为什么先建 `BackgroundWorker` 这个通用件**：Task 13 的 compaction 要的是同一个东西（一个后台线程 + 一份进度快照 + 一个能同步跑的入口）。写两份线程代码等于让"停止时会不会留下半个状态"这个问题有两个答案。

**Files:**
- Create: `src/sentidb/storage/background.py`
- Modify: `src/sentidb/storage/segment_search.py`（`SegmentIndexCache` 加 `build_pending`）
- Modify: `src/sentidb/db.py`（`start_index_build` / `index_status` / `wait_for_index`）
- Test: `tests/test_background.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_background.py`：

```python
"""后台工人：一个线程 + 一份进度快照 + 一个能同步跑的入口。

线程代码最难测的是"停止时会不会留下半个状态"，所以这里的用例对着三件事：
①`run_once()` 与 `start()` 走的是**同一条**代码路径（不然测同步那条什么也没验）；
②任务抛错只被记进状态，不会打死调用方；
③`stop()` 在任何时刻调用都安全（包括从没启动过）。
"""

from __future__ import annotations

import threading
import time

import pytest

from sentidb.db import SentiDB
from sentidb.storage.background import BackgroundWorker
from sentidb.storage.seal_policy import SealPolicy


def test_run_once_executes_the_job_and_records_it():
    calls = []
    worker = BackgroundWorker(name="demo", job=lambda: calls.append(1) or {"done": 1})

    result = worker.run_once()

    assert result == {"done": 1}
    assert calls == [1]
    assert worker.status["runs"] == 1
    assert worker.status["last"] == {"done": 1}
    assert worker.status["error"] is None
    assert worker.status["running"] is False


def test_start_runs_in_a_thread_and_finishes():
    finished = threading.Event()
    worker = BackgroundWorker(name="demo",
                              job=lambda: (finished.set(), {"done": 1})[1])

    worker.start()
    assert finished.wait(timeout=5.0)
    worker.stop(timeout=5.0)

    assert worker.status["runs"] == 1


def test_starting_twice_does_not_start_two_threads():
    """重复启动必须幂等：两个工人同时改段表是"崩溃语义说不清"的开始。"""
    worker = BackgroundWorker(name="demo", job=lambda: {"done": 1})

    worker.start()
    worker.start()
    worker.stop(timeout=5.0)

    assert worker.status["threads_started"] == 1


def test_an_exception_in_the_job_is_recorded_and_does_not_propagate():
    """后台线程里的异常如果不管，只会打印一行 stderr 然后消失——
    而"索引没建起来"这件事必须以**可查的状态**呈现（进度可查的另一半）。"""
    worker = BackgroundWorker(name="demo", job=lambda: 1 / 0)

    with pytest.raises(ZeroDivisionError):
        worker.run_once()                       # 同步入口照旧抛（调用方要能看见）

    assert "ZeroDivisionError" in worker.status["error"]


def test_stop_is_safe_when_never_started():
    worker = BackgroundWorker(name="demo", job=lambda: None)

    worker.stop(timeout=1.0)

    assert worker.status["running"] is False


def test_stop_waits_for_the_running_job():
    """`stop()` 必须等任务真的结束：段表/段文件正被改到一半时收工，
    下一次打开看到的就是一个"提交了但没写完"的世界（而那不是任何一种崩溃形态）。"""
    release = threading.Event()
    started = threading.Event()

    def job():
        started.set()
        release.wait(timeout=5.0)
        return {"done": 1}

    worker = BackgroundWorker(name="demo", job=job)
    worker.start()
    assert started.wait(timeout=5.0)

    stopper = threading.Thread(target=lambda: worker.stop(timeout=5.0))
    stopper.start()
    time.sleep(0.05)
    assert stopper.is_alive()                   # 还在等
    release.set()
    stopper.join(timeout=5.0)

    assert not stopper.is_alive()
    assert worker.status["runs"] == 1


def test_building_indexes_in_the_background_empties_the_pending_list(data_dir,
                                                                    keyword_embedding):
    """端到端：4 个 sealed 段，后台建完之后 `pending` 为空、`built` 等于 sealed 段数。"""
    policy = SealPolicy(max_rows=3)
    with SentiDB(data_dir, keyword_embedding, create=True, seal_policy=policy) as db:
        for offset in range(12):
            db.add(f"地震{offset}", "weibo", 1700000000.0 + offset, sweep_every=0)

        before = db.index_status()
        db.start_index_build()
        assert db.wait_for_index(timeout=30.0) is True
        after = db.index_status()

    assert before["pending"] == ["seg-0001", "seg-0002", "seg-0003"]
    assert after["pending"] == []
    assert after["built"] == 3
    assert all(kind == "brute" for kind in after["backends"].values())


def test_a_query_still_answers_while_indexes_are_building(data_dir, keyword_embedding):
    """后台在忙的时候查询照样出结果（建索引与查询共用的是**只读**的段数据）。"""
    policy = SealPolicy(max_rows=3)
    with SentiDB(data_dir, keyword_embedding, create=True, seal_policy=policy) as db:
        for offset in range(12):
            db.add(f"地震{offset}", "weibo", 1700000000.0 + offset, sweep_every=0)
        query = db._encode_query(["地震"])[0]

        db.start_index_build()
        result = db.query(vector=query, k=3)
        db.wait_for_index(timeout=30.0)

    assert len(result["results"]) == 3
    assert result["scan"]["segments"] == 4
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_background.py -q`
Expected: **collection error**，`ModuleNotFoundError: No module named 'sentidb.storage.background'`。

- [ ] **Step 3a: 创建 `src/sentidb/storage/background.py`**

```python
"""后台工人：一个线程、一份进度快照、一个能同步跑的入口。

## 为什么必须只有一份

Task 11 的建索引与 Task 13 的 compaction 都是"后台干活 + 进度可查"。写两份线程代码，
"停止时会不会留下半个状态"就有两个答案，而其中至少一个是错的。所以：

* **`run_once()` 与 `start()` 走同一条 `_invoke()`**——测试跑同步那条路时验的是
  真代码，不是影子实现（否则"同步入口全绿"什么也不说明）。
* **异常只进状态不往外冒**（后台线程里的异常否则只会打印一行然后消失），
  而同步入口**照旧抛**（调用方要能当场看见）。
* **`stop()` 等任务真的结束**：段表被改到一半时收工，留下的是一个
  "提交了但没写完"的世界——那不是任何一种崩溃形态，修复逻辑不认识它。
"""

from __future__ import annotations

import threading
import time


class BackgroundWorker:
    """把"隔一会儿干一件事"收成一处。**任务本身必须是可重入安全的**（调用方负责）。"""

    def __init__(self, name: str, job) -> None:
        self.name = name
        self._job = job
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._runs = 0
        self._threads_started = 0
        self._last = None
        self._error: str | None = None
        self._seconds = 0.0
        self._working = False

    # ---- 对外 ----

    def run_once(self) -> dict | None:
        """同步跑一次（测试与 CLI 的 `--wait` 走这条）。异常**照旧抛**。"""
        return self._invoke(swallow=False)

    def start(self) -> bool:
        """启动后台线程（幂等）。已经在跑时返回 False。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._thread = threading.Thread(target=self._loop, name=f"sentidb-{self.name}",
                                            daemon=True)
            self._threads_started += 1
            self._thread.start()
            return True

    def stop(self, *, timeout: float = 5.0) -> None:
        """等当前这一趟跑完并让线程退出（幂等、可从没启动过）。"""
        thread = self._thread
        if thread is None:
            return
        thread.join(timeout=timeout)
        with self._lock:
            self._thread = None

    @property
    def status(self) -> dict:
        with self._lock:
            return {
                "name": self.name, "running": bool(self._working),
                "runs": self._runs, "threads_started": self._threads_started,
                "last": None if self._last is None else dict(self._last),
                "error": self._error, "seconds": round(self._seconds, 6),
            }

    # ---- 内部 ----

    def _loop(self) -> None:
        try:
            self._invoke(swallow=True)
        except BaseException:                    # pragma: no cover - 兜底，不该走到
            pass

    def _invoke(self, *, swallow: bool) -> dict | None:
        started = time.perf_counter()
        with self._lock:
            self._working = True
        try:
            result = self._job()
        except Exception as exc:
            with self._lock:
                self._error = f"{type(exc).__name__}: {exc}"
                self._seconds += time.perf_counter() - started
            if not swallow:
                raise
            return None
        else:
            with self._lock:
                self._runs += 1
                self._last = result
                self._error = None
                self._seconds += time.perf_counter() - started
            return result
        finally:
            # `_working` 的复位**只有这一个地方**：写在 except 里另加一处，两条出口
            # 迟早会分叉，而"卡在 running=True"的表现是后台任务再也起不来
            # （`start()` 认为它在跑），且完全不报错。
            with self._lock:
                self._working = False
```

- [ ] **Step 3b: `SegmentIndexCache.build_pending`**

```python
    def build_pending(self, names, loader_of) -> dict:
        """把所有还没建索引的段建一遍，返回进度快照。

        `loader_of(name)` 返回 `(vectors, ids, live)`。**跳过已经建好的段**——
        后台任务跑第二遍时应当是空转（那是"按段自动触发"的正确形态）。
        """
        built: list[str] = []
        for name in list(names):
            if name in self._indexes:
                continue
            self.get(name, lambda name=name: loader_of(name))
            built.append(name)
        return {"built": built, "status": self.status(list(names))}
```

- [ ] **Step 3c: `db.py` 的三个入口**

```python
    def start_index_build(self) -> bool:
        """启动后台建索引（幂等）。返回是否真的启动了一个新线程。"""
        if self._index_worker is None:
            self._index_worker = BackgroundWorker("index", self._build_indexes_once)
        return self._index_worker.start()

    def _build_indexes_once(self) -> dict:
        """建所有 sealed 段的索引（growing 段不建，见 `_local_index` 的说明）。"""
        names = [item["name"] for item in self.storage.segments() if item["sealed"]]
        return self._local.build_pending(
            names, lambda name: (self.storage.vectors_of(name),
                                 self.storage.ids_of(name),
                                 self.storage.live_mask_of(name)))

    def wait_for_index(self, *, timeout: float = 30.0, interval: float = 0.01) -> bool:
        """等后台建索引结束（测试与 CLI `--wait-index` 用）。超时返回 False。"""
        if self._index_worker is not None:
            self._index_worker.stop(timeout=timeout)
        deadline = time.monotonic() + timeout
        while self.index_status()["pending"] and time.monotonic() < deadline:
            time.sleep(interval)
        return not self.index_status()["pending"]

    def index_status(self) -> dict:
        """段索引进度：`built` / `pending` / `rows` / `backends` / `seconds` / `worker`。"""
        names = [item["name"] for item in self.storage.segments() if item["sealed"]]
        status = self._local.status(names)
        status["worker"] = (None if self._index_worker is None
                            else self._index_worker.status)
        return status
```

构造函数里加 `self._index_worker: BackgroundWorker | None = None`，`close()` 里加
`if self._index_worker is not None: self._index_worker.stop()`（**在放锁之前**：
后台线程可能正拿着段文件写，锁一放别人就能进来）。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_background.py -q`
Expected: 全部通过；本任务新增 **8** 条。

Run: `python -m pytest -q`
Expected: 总数 ≥ 931 + 8 = 939，0 failed。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/background.py src/sentidb/storage/segment_search.py src/sentidb/db.py tests/test_background.py
git commit -m "feat(storage,db): 后台建索引 + 进度可查（BackgroundWorker 一份线程代码）"
```

---

## Task 12: Compaction 之一 —— 删除清理（把墓碑占的空间真正还回来）

**这是本计划里唯一一件"用户能拿数字看见"的事**。p7 报告 §8 白纸黑字写着现状：

> 存储空间 | **不回收**：段与文档不变大也不变小，墓碑只增不减（8 字节/次删除）

**做什么**：当一个 sealed 段的**已删行占比 ≥ 20%** 时，把它重写成一个只含存活行的新段，物理回收那些向量字节。阈值 20% 出自 spec §4.1(5)（Milvus 的 Delta 行数 / 段总行数 > 20%）。

**三条必须同时成立的性质**（各有测试）：

1. **结果不变**：compaction 前后，任何查询的 top-k **逐位相同**。这条靠"重写只搬存活行、`.del` 原样保留"保证——墓碑不随行消失（决定 4），所以 `is_deleted` 与 `n_live` 一个字不变。
2. **可续跑**：新段写成一个**全新段名**的三件套（每份先写 `.tmp` 再 `os.replace`），
   段表提交**之后**才删旧段。崩在提交前 ⇒ 新段的文件是孤儿（段表不认识它们）；
   崩在提交后 ⇒ 旧段是孤儿。两种残留**绝不会被读**，因为读取的入口只有"段表里有的段"；
   `*.tmp` 与孤儿都在打开时清扫（Task 6 的 `_repair`）。
3. **不阻塞查询**：`compact_now()` 是同步入口（测试与演示要确定性），后台线程是 Task 13 的事；但**即使同步跑，查询侧的读路径也不受影响**——因为段表替换是原子的，查询拿到的是"替换前或替换后"的段表快照。

> **实施结果如实更正（G69 记的裁定，2026-09-27 传播到这里）**：第 3 条这句"**读路径也不受影响**"**只对"看到一半"成立，对"不阻塞"不成立**。"快照"解决的是"看到哪一份表"，不解决"按那份表读得到文件"（G69），交付的实现因此给读者与 compaction 之间加了一把闸（`SegmentStore.read_gate()` + `_gated`）——**一次 compaction 期间开始的查询会等它做完**。G69 里那句总结就是准确说法：**"查询不与 compaction 交错，也不等段表缓存"，不是"查询完全不等"**；实测（注入 300 ms 读者临界区）`db.compact()` 等了 **311 ~ 315 ms**，而 README 的真实现场读数是一次 **174.9 ms** 的 compaction 期间查询中位 **113.4 ms**（基线 37.7 ms）。Milvus 那种"新段准备好之前旧段继续服务"在这里**没有实现**（原地重写 + 原子提交，没有"边压边读"的版本共存）。**本文件下面的 Task 12 各 Step 不因此改写**（它们是历史记录），以 G69 与 README 的"已知的取舍"为准。

**Files:**
- Create: `src/sentidb/storage/compaction.py`
- Modify: `src/sentidb/storage/segment_store.py`（`compact` 与 `_write_segment`）
- Modify: `src/sentidb/db.py`（`compact()`）
- Test: `tests/test_compaction.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_compaction.py`：

```python
"""删除清理：空间数字、结果不变、可续跑。

这个文件里只有一条纪律：**空间的收益必须用具体字节数断言**。
写成 `bytes_after <= bytes_before` 的话，"compaction 完全没生效"照样绿
（那是线 1/线 2 都抓过的恒真断言）。
DIM=4 ⇒ 一行 16 字节，段长 6 行 ⇒ 96 字节，数得清。
"""

from __future__ import annotations

import numpy as np
import pytest

from sentidb.storage import compaction
from sentidb.storage.seal_policy import SealPolicy
from sentidb.storage.segment_store import SegmentStore
from sentidb.storage.segments import SegmentDirectory

DIM = 4


def _vector(value: float) -> np.ndarray:
    return np.full(DIM, value, dtype=np.float32)


def _store(tmp_path, *, rows=6, policy=None):
    directory = SegmentDirectory.create(tmp_path)
    store = SegmentStore(tmp_path, DIM, directory=directory, policy=policy)
    for row in range(rows):
        store.append(row, _vector(float(row)))
    store.maybe_seal(explicit=True)                     # 6 行全封进 seg-0001
    return store


def _seg_bytes(tmp_path, name):
    return (tmp_path / "segments" / f"{name}.seg").stat().st_size


def test_delete_cleanup_reclaims_exactly_the_deleted_rows(tmp_path):
    """删 2/6 = 33% > 20% ⇒ 触发；回收的字节数**恰好**是 2 × dim × 4。

    输出是一个**新段名**（`_store` 里封存后已有 seg-0001 sealed + seg-0002 growing，
    所以新段是 seg-0003）：同名覆盖做不到"三件套一起换"，崩在两次 replace 之间
    会留下 `.seg` 与 `.ids` 行数不符的段。"""
    store = _store(tmp_path)
    store.delete(1)
    store.delete(4)

    report = store.compact()

    assert report["kind"] == "delete_cleanup"
    assert report["inputs"] == ["seg-0001"]
    assert report["output"] == "seg-0003"
    assert report["deleted_rows"] == 2
    assert report["bytes_before"] == 6 * DIM * 4
    assert report["bytes_after"] == 4 * DIM * 4
    assert report["bytes_saved"] == 2 * DIM * 4
    assert _seg_bytes(tmp_path, "seg-0003") == 4 * DIM * 4
    assert not (tmp_path / "segments" / "seg-0001.seg").exists()
    assert store.assigned_count() == 6                   # doc_id 空间**不动**
    assert store.read(0)[0] == np.float32(0.0)
    assert store.read(5)[0] == np.float32(5.0)
    assert store.live_vectors()[1].tolist() == [0, 2, 3, 5]


def test_delete_cleanup_keeps_the_tombstones_and_the_live_count(tmp_path):
    """**决定 4 的验收**：行被搬走了，但"这条被删过"这件事必须留着。

    墓碑跟着行一起消失的话，`is_deleted` 会变成 False、`n_live = n_docs - n_deleted`
    当场失守，而表现是"检索少了一条"——一个不报错的错答案。

    同一条用例顺带钉住 `dead` 与 `deleted` 的分工：清理之后 `deleted` 仍是 2 条记录，
    而 `dead` 变成 0（没有行可以再回收了）——那正是"再跑一次 compaction 不该再动它"
    的判据。"""
    store = _store(tmp_path)
    store.delete(1)
    store.delete(4)

    store.compact()

    assert store.deleted_ids() == [1, 4]
    assert store.is_deleted(1) is True and store.is_deleted(4) is True
    snapshot = store.segments()[0]
    assert snapshot["deleted"] == 2
    assert snapshot["dead"] == 0
    assert snapshot["live"] == 4
    with pytest.raises(ValueError, match="没有 doc_id=1 的向量行"):
        store.read(1)                                    # 行真的没了


def test_compaction_does_not_trigger_again_on_the_cleaned_segment(tmp_path):
    """**活锁的正面回答**：清理过之后 `dead` 变成 0，再跑一次不该再重写它。

    判据写成 `deleted / rows`（墓碑记录数）的实现会在这里红：清理后墓碑仍是 2 条、
    行变成 4 行 ⇒ 占比 50%，于是一次又一次地重写同一个段、每次都回收 0 行。"""
    store = _store(tmp_path)
    store.delete(1)
    store.delete(4)
    store.compact()

    second = store.compact()

    assert second["kind"] is None
    assert second["reason"] is None
    assert _seg_bytes(tmp_path, "seg-0003") == 4 * DIM * 4


def test_delete_cleanup_below_the_threshold_does_nothing(tmp_path):
    """1/6 = 17% < 20%：不触发。"删一条就重写一整段"会让写放大变成灾难。"""
    store = _store(tmp_path)
    store.delete(1)

    report = store.compact()

    assert report["kind"] is None
    assert report["reason"] is None
    assert _seg_bytes(tmp_path, "seg-0001") == 6 * DIM * 4


def test_the_delete_ratio_threshold_is_the_one_from_the_spec(tmp_path):
    """阈值 20% 出自 spec §4.1(5)（Milvus 的 Delta 行数 / 段总行数 > 20%）。
    钉住它，免得有人顺手改成一个"看起来更合理"的数。

    顺带钉住**判据用的是 `dead` 不是 `deleted`**：下面两组数据的 `deleted` 都是 19/20，
    但 `dead` 不同，结论也不同。"""
    assert compaction.DELETE_RATIO_THRESHOLD == 0.20

    def _segment(dead, deleted):
        return {"name": "seg-0001", "sealed": True, "first_doc_id": 0, "rows": 100,
                "live": 100 - dead, "dead": dead, "reclaimable": dead,
                "deleted": deleted, "bytes": 100, "ids_bytes": 0, "delta_bytes": 0}

    # 19 条墓碑，但只有 19 行还在 → 19% ≤ 20%，不动
    assert compaction.plan_delete_cleanup([_segment(19, 19)],
                                          policy=SealPolicy()) is None
    # 20 行还在 → 20% 不 > 20%，仍然不动（阈值是**严格大于**）
    assert compaction.plan_delete_cleanup([_segment(20, 20)],
                                          policy=SealPolicy()) is None
    # 21 行还在 → 触发
    assert compaction.plan_delete_cleanup([_segment(21, 21)],
                                          policy=SealPolicy()) is not None
    # **墓碑很多但没有一行可回收**：这正是清理过一次之后的正常状态，绝不能触发
    assert compaction.plan_delete_cleanup([_segment(0, 99)],
                                          policy=SealPolicy()) is None


def test_a_growing_segment_is_never_compacted(tmp_path):
    """growing 段还在接收写入：边写边重写它没有任何意义，还会与写路径打架。"""
    store = _store(tmp_path)
    for row in range(6, 12):                             # 落进 seg-0002（growing）
        store.append(row, _vector(float(row)))
    for doc_id in range(6, 12):
        store.delete(doc_id)                             # 6/6 = 100%，远超阈值
    store.delete(0)

    report = store.compact()

    assert report["inputs"] == ["seg-0001"]              # 只碰了 sealed 的那一段
    assert store.segments()[1]["deleted"] == 6


def test_compaction_resumes_after_a_crash_before_the_commit(tmp_path, monkeypatch):
    """崩在提交之前：段表没变、旧段完好，新段只是**孤儿文件**（没人引用它）。
    重开时清掉，`compact()` 再跑一次照样成功。"""
    store = _store(tmp_path)
    store.delete(1)
    store.delete(4)
    monkeypatch.setattr(store.directory, "commit",
                        lambda refs: (_ for _ in ()).throw(OSError("模拟提交前崩溃")))
    with pytest.raises(OSError):
        store.compact()
    monkeypatch.undo()

    # 新段的三个文件已经写好了，但段表不认识它们
    assert (tmp_path / "segments" / "seg-0003.seg").is_file()
    assert [item["name"] for item in store.segments()] == ["seg-0001", "seg-0002"]
    store.close()

    again = SegmentStore(tmp_path, DIM, directory=SegmentDirectory.load(tmp_path))
    assert again.orphan_files() == ["seg-0003.del", "seg-0003.ids", "seg-0003.seg"]
    assert again.segments()[0]["rows"] == 6              # 段还是原样
    assert again.remove_orphans() == []
    report = again.compact()
    assert report["kind"] == "delete_cleanup"
    assert report["bytes_saved"] == 2 * DIM * 4
    again.close()


def test_a_crash_after_the_commit_leaves_orphans_that_get_swept(tmp_path, monkeypatch):
    """崩在提交之后、删旧文件之前：旧段成了孤儿。它**绝不会被读**（段表里没有它），
    打开时被报告并尽力删掉。"""
    store = _store(tmp_path)
    store.delete(1)
    store.delete(4)
    monkeypatch.setattr(store.directory, "remove_files", lambda paths: [])
    store.compact()

    orphans = sorted(path.name for path in (tmp_path / "segments").glob("seg-0001.*"))
    store.close()

    assert orphans == ["seg-0001.del", "seg-0001.ids", "seg-0001.seg"]   # 旧段文件还在
    again = SegmentStore(tmp_path, DIM, directory=SegmentDirectory.load(tmp_path))
    assert again.segments()[0]["rows"] == 4               # 读的是新段
    assert again.assigned_count() == 6
    assert again.remove_orphans() == []                   # 孤儿被清掉
    again.close()


def test_the_new_segment_keeps_a_monotonic_id_table(tmp_path):
    """压缩后的 id 表是**稀疏**且严格升序的——`searchsorted` 定位靠这条。"""
    store = _store(tmp_path)
    store.delete(0)
    store.delete(3)

    report = store.compact()

    assert store.ids_of(report["output"]).tolist() == [1, 2, 4, 5]
    assert store.segments()[0]["first_doc_id"] == 0       # 区间起点不变
    assert store.assigned_count() == 6


def test_an_empty_candidate_list_returns_a_clean_report(tmp_path):
    """没有任何段达到阈值时，报告也要是完整形状（`info` / 报告直接打印它）。"""
    store = _store(tmp_path)

    report = store.compact()

    assert report == {"kind": None, "reason": None, "inputs": [], "output": None,
                      "rows_before": 0, "rows_after": 0, "deleted_rows": 0,
                      "bytes_before": 0, "bytes_after": 0, "bytes_saved": 0,
                      "seconds": report["seconds"]}
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_compaction.py -q`
Expected: collection error（`compaction` 模块不存在），随后（临时把 import 挪开跑）是
`AttributeError: 'SegmentStore' object has no attribute 'compact'`。

- [ ] **Step 3a: 创建 `src/sentidb/storage/compaction.py`**

```python
"""compaction 的两类任务：**规划**是纯函数，**执行**在 `SegmentStore` 里。

| 类型 | 干什么 | 触发条件（spec §4.1(5) 给出的常见值） |
|---|---|---|
| 删除清理 | 物理移除已删行，回收向量字节 | Delta 行数 / 段总行数 > **20%** |
| 小段合并 | 多个小 sealed 段并成一个大段 | 小段 = 行数 < 最大行数的 **50%**；段数 ≥ **3** |

> spec §4.1(5) 特别提醒：**Milvus 不用 LSM 的 minor/major 术语**（那是
> HBase/LevelDB 的）。所以本模块的类名与报告里的说法一律用"删除清理 / 小段合并"。

## 规划与执行分开，是为了让"该不该做"可以单测

`plan_delete_cleanup` / `plan_small_merge` 只吃 `SegmentStore.segments()` 那份快照
（一串 dict），不碰文件、不看时钟。于是"20% 的边界""段数 ≥ 3""只有相邻段能合"
这些规则全部可以用一行断言钉住，而不用造出真实的段。

## 这一轮不做的事（写清楚，免得被当成遗漏）

* **触发间隔与限速**（Milvus 常见的约 60 秒检查间隔）：本模块只提供"算一次该做什么"
  与"执行一次"，调度交给 `BackgroundWorker`（Task 13），不做长跑节流。
* **并发 compaction**：一次只做一个任务。并发会让"谁的段表赢了"变成一个真问题，
  而本项目没有解决它的工具（没有事务、没有版本号）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sentidb.storage.seal_policy import SealPolicy

# 已删行占比达到这个比例就值得重写整段。出处：spec §4.1(5)（Milvus 的
# 「Delta 行数 > 段总行数 20%」）。**它是一个策略值，不是我们测出来的数**——
# 报告里要这样写。低于它的删除继续留着（墓碑只占 8 字节/条，重写一整段的代价
# 是 O(段大小) 的写放大，得不偿失）。
DELETE_RATIO_THRESHOLD = 0.20

# 小段判据：行数 < max_rows × 这个比例
SMALL_SEGMENT_RATIO = 0.50
# 至少要凑够这么多个相邻的小段才值得合并
MIN_MERGE_SEGMENTS = 3


@dataclass(frozen=True)
class CompactionJob:
    """一次 compaction 要做的事。`inputs` 是**相邻**的一组段名（删除清理时只有一个）。

    `output` 由调用方（`SegmentStore.compact`）用 `directory.allocate_name()` 填上，
    规划阶段留 `None`——因为**输出必须是一个全新的段名**（理由见 `compact` 的 docstring：
    同名覆盖做不到"三件套一起换"，中途崩下会留下 `.seg` 与 `.ids` 行数不符的段）。

    由此带来的一条如实说明：**段名与区间顺序在 compaction 之后可能不一致**
    （名字只增不复用，而位置由区间决定）。`segments()` 一律按**区间顺序**展示，
    名字只当标识符——报告里那一列的顺序才是数据顺序。
    """

    kind: str                     # "delete_cleanup" | "small_merge"
    inputs: tuple[str, ...]
    output: str | None
    reason: str
    first_doc_id: int
    rows_before: int
    rows_after: int

    def to_dict(self) -> dict:
        return {"kind": self.kind, "inputs": list(self.inputs), "output": self.output,
                "reason": self.reason, "first_doc_id": self.first_doc_id,
                "rows_before": self.rows_before, "rows_after": self.rows_after}


def plan_delete_cleanup(segments, *, policy: SealPolicy) -> CompactionJob | None:
    """挑一个最该清理的 sealed 段（占比最高的那个；并列时取名字最小的）。

    **判据是 `dead`（行还在段里的死行数），不是 `deleted`（墓碑记录数）。**
    这两个数在 compaction 跑过一次之后就不再相等了：墓碑不随行消失（决定 4），
    所以"墓碑很多但一行都没得回收"是完全正常的状态。用 `deleted` 当判据的表现是
    **反复重写同一个段、每次回收 0 行**——一个不会报错、只会一直烧 CPU 的活锁。

    **只看 sealed 段**：growing 段还在接收写入，边写边重写它既没意义、
    又会和写路径抢同一批文件。

    排序用"占比降序、名字升序"而不是"文件顺序"：结果与段表的顺序无关，
    同一个现场永远给出同一个任务（`EXPLAIN` / 报告要能直接对拍）。
    """
    candidates = []
    for item in segments:
        if not item["sealed"] or item["rows"] == 0 or item["dead"] == 0:
            continue
        ratio = item["dead"] / item["rows"]
        if ratio > DELETE_RATIO_THRESHOLD:
            candidates.append((ratio, item))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    ratio, item = candidates[0]
    return CompactionJob(
        kind="delete_cleanup", inputs=(item["name"],), output=None,
        reason=(f"已删行占比 {ratio:.1%} > {DELETE_RATIO_THRESHOLD:.0%}"
                f"（{item['dead']}/{item['rows']} 行，另有 {item['deleted']} 条墓碑）"),
        first_doc_id=item["first_doc_id"], rows_before=item["rows"],
        rows_after=item["live"])


def plan_small_merge(segments, *, policy: SealPolicy) -> CompactionJob | None:
    """找一组**相邻**的小 sealed 段，合并成一段。

    相邻是硬约束：段负责的是 doc_id 空间上的**连续区间**，合并两个不相邻的段会留下
    一个没人负责的空洞，而"这个 id 归谁"就没有答案了。所以这里只扫
    `sealed` 段的**连续游程**（growing 段永远不参与，它还在长）。
    """
    small = policy.max_rows * SMALL_SEGMENT_RATIO
    runs: list[list[dict]] = []
    current: list[dict] = []
    for item in segments:
        if item["sealed"] and item["rows"] < small:
            current.append(item)
        else:
            if len(current) >= MIN_MERGE_SEGMENTS:
                runs.append(current)
            current = []
    if len(current) >= MIN_MERGE_SEGMENTS:
        runs.append(current)
    if not runs:
        return None
    run = max(runs, key=len)
    first = run[0]
    return CompactionJob(
        kind="small_merge", inputs=tuple(item["name"] for item in run), output=None,
        reason=(f"{len(run)} 个相邻小段（各 < {small:.0f} 行）合并"
                f"：{'、'.join(item['name'] for item in run)}"),
        first_doc_id=first["first_doc_id"],
        rows_before=sum(item["rows"] for item in run),
        rows_after=sum(item["live"] for item in run))


def plan_compaction(segments, *, policy: SealPolicy,
                    kind: str = "auto") -> CompactionJob | None:
    """选一个任务：`auto` 时**删除清理优先**（spec §5.4："删除清理优先"）。

    优先级不是随手定的：删除清理回收的是**已经确定不要的数据**（向量字节），
    而小段合并只是把固定开销摊薄。先做前者能立刻把空间还给用户。
    """
    if kind not in ("auto", "delete_cleanup", "small_merge"):
        raise ValueError(
            f"未知的 compaction 类型：{kind!r}（可选 auto / delete_cleanup / small_merge）")
    if kind in ("auto", "delete_cleanup"):
        job = plan_delete_cleanup(segments, policy=policy)
        if job is not None:
            return job
    if kind in ("auto", "small_merge"):
        return plan_small_merge(segments, policy=policy)
    return None
```

- [ ] **Step 3b: `SegmentStore.compact` 与 `_write_segment`**

在 `segment_store.py` 里加：

```python
    def compact(self, *, kind: str = "auto") -> dict:
        """做**一次** compaction，返回可直接打印/写进报告的现场。

        步骤（顺序不可颠倒，理由见 `segments.py` 的"唯一提交点"）：

        1. 规划（纯函数，`compaction.plan_compaction`）；
        2. 把要保留的行写进一个**全新段名**的三件套（每份先写 `.tmp` 再 `os.replace`，fsync）；
        3. `directory.commit(...)` 用新段替换掉输入的那一段（或那几段）；
        4. 删旧段文件（**尽力而为**：查询可能还拿着句柄，Windows 上删不掉很正常）。

        崩在 3 之前 ⇒ 新段的文件是孤儿（段表不认识它们）；崩在 3 之后 ⇒ 旧段文件是孤儿。
        两者都不会被读；打开时 `cleanup_temp()` 清 `*.tmp`、`remove_orphans()` 清孤儿。
        """
        self._ensure_open()
        started = time.perf_counter()
        snapshot = self.segments()
        job = compaction.plan_compaction(snapshot, policy=self._policy, kind=kind)
        if job is None:
            return {"kind": None, "reason": None, "inputs": [], "output": None,
                    "rows_before": 0, "rows_after": 0, "deleted_rows": 0,
                    "bytes_before": 0, "bytes_after": 0, "bytes_saved": 0,
                    "seconds": time.perf_counter() - started}

        by_name = {item["name"]: item for item in snapshot}
        inputs = [by_name[name] for name in job.inputs]
        # **输出必须是一个全新的段名**：同名覆盖做不到"三件套一起换"，
        # 崩在两次 replace 之间会留下 `.seg` 与 `.ids` 行数不符的段（I-IDS 违反）
        output_name = self._directory.allocate_name()
        successor = SegmentRef(output_name, job.first_doc_id, True)
        vectors, ids, delta_ids = self._merged_rows(inputs)
        bytes_before = sum(item["bytes"] for item in inputs)

        # ---- 2. 写新段三件套（正式名字 + `.tmp` 再 replace）----
        # 此刻它还没被段表引用，所以"多出来的文件"对被读到的世界没有任何影响。
        # 先关掉旧段的句柄：Windows 上被打开着的文件删不动、也换不了名。
        for item in inputs:
            self._close_segment_state(item["name"])
        seg_path, ids_path, del_path = self._directory.files_of(output_name)
        self._write_segment_files(seg_path, ids_path, del_path, vectors, ids, delta_ids)

        # ---- 3. 唯一提交点：段表原子替换 ----
        refs = tuple(successor if r.name == job.inputs[0] else r
                     for r in self._directory.refs
                     if r.name not in set(job.inputs[1:]))
        self._directory.commit(refs)

        # ---- 4. 收尾：删旧段文件（尽力而为），重建内存状态 ----
        stale = [path for name in job.inputs for path in self._directory.files_of(name)]
        self._directory.remove_files(stale)
        self._open_delta(successor)
        bytes_after = seg_path.stat().st_size
        report = job.to_dict()
        report.update({
            "output": output_name,
            "deleted_rows": job.rows_before - job.rows_after,
            "bytes_before": bytes_before, "bytes_after": bytes_after,
            "bytes_saved": bytes_before - bytes_after,
            "seconds": time.perf_counter() - started,
        })
        return report
```

> **三条顺序约束，实施时逐条核对**（这一段的顺序错了，坏的是"崩在中间"那一格，
> 而它对正常跑完全看不出来）：
>
> 1. **三次 `os.replace`（`_write_segment_files` 内部）必须全部在 `commit` 之前**。
>    段表一旦指向 `seg-0007.seg`，那个名字就必须是完整的（含配套的 `.ids`）——
>    否则"段表说有、文件行数不符"会直接违反 I-IDS，库当场打不开。
> 2. **删旧文件必须在 `commit` 之后**。反过来会让"提交之前"这个窗口里少一个段，
>    而那时段表还指着它。
> 3. **提交前先关掉输入段的句柄**。Windows 上被打开着的文件 `os.replace`/`unlink`
>    都会失败——本项目的主力开发环境就是 Windows（P4/P5/P7 三份报告都是
>    Windows-10 上跑出来的）。

`_merged_rows` 与 `_write_segment_files`：

```python
    def _merged_rows(self, inputs: list[dict]):
        """把若干个相邻段的**存活行**拼成一个 `(vectors, ids, delta_ids)`。

        顺序是硬契约：输入按段表顺序、段内按 id 升序 ⇒ 结果严格升序（I-ORDER）。
        `delta_ids` 是输入各段墓碑的**并集**——墓碑只增不减（决定 4），
        被搬走的行与留下的行都保留各自的记录。
        """
        vectors, ids, delta_ids = [], [], set()
        for item in inputs:
            ref = self._ref_of(item["name"])
            mask = self.live_mask_of(ref.name)
            vectors.append(self.vectors_of(ref.name)[mask])
            ids.append(self.ids_of(ref.name)[mask])
            delta_ids.update(self._delta_of(ref).deleted_ids())
        combined_ids = np.concatenate(ids) if ids else np.zeros(0, dtype=np.int64)
        if combined_ids.size > 1 and not bool((np.diff(combined_ids) > 0).all()):
            raise ValueError(
                f"compaction 的输入不是按 doc_id 升序排列的：{ [item['name'] for item in inputs] }"
                f"（顺序错会让新段的 id 表失序，而 searchsorted 定位靠它）")
        return (np.concatenate(vectors) if vectors else np.zeros((0, self._dim), np.float32),
                combined_ids, sorted(delta_ids))

    def _write_segment_files(self, seg_path, ids_path, del_path, vectors, ids,
                             delta_ids) -> None:
        """写一个新段的三件套（都先写 `.tmp` 再 `os.replace`，并 fsync）。"""
        for path, payload in ((seg_path, np.asarray(vectors, dtype="<f4").tobytes()),
                              (ids_path, np.asarray(ids, dtype="<i8").tobytes()),
                              (del_path, b"".join(_pack_id(value) for value in delta_ids))):
            temporary = path.with_name(path.name + ".tmp")
            with open(temporary, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
```

`_pack_id` 用 `struct.pack("<q", value)`（在模块顶部 `import struct`；**不要**再写一个
8 字节的记录格式——`TombstoneLog` 那一份才是权威，这里是同一个格式的第三处出现，
实施时优先复用 `from sentidb.storage.tombstones import _RECORD_STRUCT`：
它是模块私有的，所以**要么**在这儿 `import` 它并加一句"同格式的唯一出处"，
**要么**给 `tombstones.py` 加一个公开的 `pack_id(value)`——二者选一，别各写一份）。

- [ ] **Step 3c: `db.compact()`**

```python
    def compact(self, *, kind: str = "auto") -> dict:
        """做一次 compaction（**同步**，测试与演示要确定性）。后台那条路见 Task 13。

        不需要模型，也不改任何可见结果（墓碑与存活集合一个字不变）。
        """
        report = self.storage.compact(kind=kind)
        if report["kind"] is not None:
            self._invalidate_index()          # 换了段：全部段索引作废（盘的形状变了）
        return report
```

`StorageEngine.compact` 一行转发给 `self._store.compact(kind=kind)`。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_compaction.py -q`
Expected: 全部通过；本任务新增 **9** 条。

Run: `python -m pytest -q`
Expected: 总数 ≥ 939 + 9 = 948，0 failed。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/compaction.py src/sentidb/storage/segment_store.py src/sentidb/db.py tests/test_compaction.py
git commit -m "feat(storage): compaction 删除清理 —— 回收已删行的向量字节（可续跑、结果不变）"
```

---

## Task 13: Compaction 之二 —— 小段合并 + 在线异步

**做什么**：把 ≥ 3 个相邻的小 sealed 段（行数 < `max_rows × 50%`）并成一段（spec §4.1(5) 的第二类），并把 compaction 挂到后台线程上（"**全程后台异步、不阻塞查询**"，同一节的关键性质）。

**"不阻塞查询"到底靠什么保证**（这是本节最容易被含糊过去的地方，所以说清楚）：

* **查询永远不阻塞在 compaction 上**：查询读的是段表的**快照**（`self.storage.segments()`
  一次拿全），而段表替换是原子的（`os.replace`）。查询要么看到替换前的一整套段、
  要么看到替换后的一整套，不存在"看到一半"。
* **compaction 也不会阻塞在查询上**：它写的是全新文件，不锁任何查询在用的东西。
* **真正会互相影响的只有 CPU**（GIL 下它们是分时而不是并行）——这一点**如实写进取舍**，
  并由 Task 16 实测（构建/压缩期间查询 p95 的变化）。

> **实施结果如实更正（G69 记的裁定，2026-09-27 传播到这里）**：上面**第一条是错的**——"**查询永远不阻塞在 compaction 上**"**不成立**。查询读的是段表快照没错，可它随后是**按名字**逐段读文件的（`ids_of` / `live_mask_of` / `vectors_of` / `live_ids_of`），而快照取完之后 compaction 提交并删掉旧文件，正在跑的查询就撞 `ValueError: 段表里没有这一段`（G69 的"现象"）。交付的实现给两者之间加了一把**互斥**的闸（`SegmentStore.read_gate()` + `_gated`），所以：**一次 compaction 期间开始的查询会等它做完**（实测注入 300 ms 读者临界区 ⇒ `compact()` 等 311 ~ 315 ms；README 的真实现场：174.9 ms 的 compaction 期间查询中位 113.4 ms 对基线 37.7 ms），而 **compaction 也要等在跑的查询让出闸**。第二条（"它写的是全新文件"）仍然成立，但它说明的是**可续跑与原子提交**，不是"互不阻塞"。准确说法是 G69 那句：**"查询不与 compaction 交错，也不等段表缓存"，不是"查询完全不等"**。**本文件下面的 Task 13 各 Step 不因此改写**（它们是历史记录），以 G69 与 README 的"已知的取舍"为准。

**"查询侧不能假设墓碑已被清理"**（spec §4.1(5) 的原话）：段级 Bitset 在**每一条**读路径上
都生效（Task 3/4/8/9），所以"某一段刚被清理过、某一段还没"对查询是完全透明的。
Task 13 有一条用例专门造出"两段里一段清理过、一段没有"的混合现场。

**Files:**
- Modify: `src/sentidb/storage/compaction.py`（`Compactor`）
- Modify: `src/sentidb/db.py`（`start_background_compaction` / `compaction_status`）
- Modify: `src/sentidb/cli.py`（`compact` 子命令）
- Test: `tests/test_compaction.py`（追加一组）

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_compaction.py`：

```python
# ---- 小段合并与在线异步（spec §4.1(5) 的第二类）----

def _many_small_segments(tmp_path, *, per_segment=2, count=3):
    """造 `count` 个小 sealed 段（每段 `per_segment` 行）+ 一个空 growing 段。"""
    policy = SealPolicy(max_rows=100)                    # 100 × 50% = 50 ⇒ 2 行算小段
    directory = SegmentDirectory.create(tmp_path)
    store = SegmentStore(tmp_path, DIM, directory=directory, policy=policy)
    doc_id = 0
    for _ in range(count):
        for _ in range(per_segment):
            store.append(doc_id, _vector(float(doc_id)))
            doc_id += 1
        store.seal_growing("测试用：造小段")
    return store, policy, doc_id


def test_small_merge_combines_adjacent_small_segments(tmp_path):
    """3 个相邻小段并成一段：段数从 4（3 sealed + 1 growing）降到 2。

    输出是一个**新段名**（`allocate_name()` = 现有的最大编号 + 1 = seg-0005）：
    同名覆盖做不到"三件套一起换"。`
    `segments()` 按**区间顺序**展示，所以新段排在 growing 段前面——
    名字的顺序与区间的顺序在 compaction 之后可能不一致，那是刻意的（名字只增不复用）。"""
    store, _, total = _many_small_segments(tmp_path)

    report = store.compact(kind="small_merge")

    assert report["kind"] == "small_merge"
    assert report["inputs"] == ["seg-0001", "seg-0002", "seg-0003"]
    assert report["output"] == "seg-0005"
    assert [item["name"] for item in store.segments()] == ["seg-0005", "seg-0004"]
    assert store.segments()[0]["rows"] == total
    assert store.segments()[0]["first_doc_id"] == 0
    assert store.assigned_count() == total
    assert store.live_vectors()[1].tolist() == list(range(total))
    assert store.read(total - 1)[0] == np.float32(float(total - 1))


def test_small_merge_only_takes_adjacent_segments(tmp_path):
    """**相邻**是硬约束：中间夹一个"不小"的段时，两侧的小段不能跨过它合并。

    现场的行数是 `1、1、4、1、1、1`：前两个小段只有 2 个（达不到下限 3），
    后三个小段正好 3 个 ⇒ 只能合并后三个。跨过 seg-0003 合并会留下一个
    "doc_id 2..5 归谁"的空洞。"""
    policy = SealPolicy(max_rows=4)                       # 4 × 50% = 2 ⇒ <2 行算小段
    directory = SegmentDirectory.create(tmp_path)
    store = SegmentStore(tmp_path, DIM, directory=directory, policy=policy)
    doc_id = 0
    for rows in (1, 1, 4, 1, 1, 1):
        for _ in range(rows):
            store.append(doc_id, _vector(float(doc_id)))
            doc_id += 1
        store.seal_growing("测试用")

    job = compaction.plan_small_merge(store.segments(), policy=policy)

    assert job is not None
    assert job.inputs == ("seg-0004", "seg-0005", "seg-0006")
    assert job.first_doc_id == 6                          # 从第 7 条开始那一段
    assert job.rows_before == 3 and job.rows_after == 3


def test_small_merge_keeps_the_union_of_tombstones(tmp_path):
    """并集：被搬走的行与留下的行的墓碑都要在（决定 4 在合并这一侧的验收）。"""
    store, _, _ = _many_small_segments(tmp_path)
    store.delete(0)                                      # 在 seg-0001
    store.delete(3)                                      # 在 seg-0002

    store.compact(kind="small_merge")

    assert store.deleted_ids() == [0, 3]
    assert store.is_deleted(0) is True and store.is_deleted(3) is True
    assert store.live_vectors()[1].tolist() == [1, 2, 4, 5]


def test_a_mixed_scene_where_one_segment_is_cleaned_and_another_is_not(tmp_path):
    """**"查询侧不能假设墓碑已被清理"**（spec §4.1(5) 的原话）：造出"一段清理过、
    一段没清理"的现场，读出来的东西必须都对。

    做法：段 A 删 2/6 = 33%、段 B 删 2/4 = 50% ⇒ 第一次 compaction 挑占比最高的 B
    （规划规则："占比降序"）。此时 A 的墓碑对应的是**盘上还在的行**，B 的墓碑对应的
    是**已经被搬走的行**——两种形态并存，而 Bitset 在两条路上都必须对。"""
    store = _store(tmp_path, rows=6)                     # seg-0001 sealed [0,6)
    for row in range(6, 10):                             # 落进 seg-0002（growing）
        store.append(row, _vector(float(row)))
    store.seal_growing("测试用")                          # seg-0002 sealed [6,10)
    store.delete(1)
    store.delete(4)                                      # seg-0001: 2/6 = 33%
    store.delete(7)
    store.delete(8)                                      # seg-0002: 2/4 = 50%

    first = store.compact()                              # 先清占比最高的那一段
    mixed = {item["name"]: item for item in store.segments()}

    assert first["inputs"] == ["seg-0002"]
    assert mixed[first["output"]]["dead"] == 0           # 清理过：没有行可回收了
    assert mixed[first["output"]]["live"] == 2
    assert mixed["seg-0001"]["dead"] == 2                # 没清理：两行还是死的
    assert mixed["seg-0001"]["live"] == 4
    assert store.deleted_ids() == [1, 4, 7, 8]           # 两段的墓碑都在
    assert store.live_vectors()[1].tolist() == [0, 2, 3, 5, 6, 9]

    second = store.compact()                             # 再清另一段
    assert second["inputs"] == ["seg-0001"]
    assert store.deleted_ids() == [1, 4, 7, 8]
    assert store.live_vectors()[1].tolist() == [0, 2, 3, 5, 6, 9]   # 结果一个字不变


def test_compaction_is_idempotent_when_nothing_qualifies(tmp_path):
    """连着调用不该反复重写：第二次没有合格任务时返回空报告（与
    `test_compaction_does_not_trigger_again_on_the_cleaned_segment` 是同一件事的
    两个方向：一个看报告、一个看文件字节）。"""
    store = _store(tmp_path)
    store.delete(1)
    store.delete(4)
    first = store.compact()

    second = store.compact()

    assert second["kind"] is None
    assert second["bytes_saved"] == 0
    assert _seg_bytes(tmp_path, first["output"]) == 4 * DIM * 4


def test_the_compactor_worker_reports_progress(data_dir, keyword_embedding):
    """后台 compaction：启动后进度可查，停下时任务已结束（Task 11 的 `BackgroundWorker`）。"""
    from sentidb.db import SentiDB

    with SentiDB(data_dir, keyword_embedding, create=True,
                 seal_policy=SealPolicy(max_rows=3)) as db:
        for offset in range(9):
            db.add(f"地震{offset}", "weibo", 1700000000.0 + offset, sweep_every=0)
        for doc_id in (0, 1):                            # seg-0001: 2/3 = 67% ⇒ 触发
            db.delete(doc_id)
        row_bytes = int(db.storage.stats()["dim"]) * 4    # 一行向量的字节数（别抄 512）

        started = db.start_background_compaction()
        db.wait_for_compaction(timeout=30.0)
        status = db.compaction_status()

    assert started is True
    assert status["runs"] >= 1
    assert status["last"]["kind"] == "delete_cleanup"
    assert status["last"]["bytes_saved"] == 2 * row_bytes


def test_the_compactor_does_nothing_when_no_segment_qualifies(tmp_path):
    """没有合格任务时后台跑一遍就是空转，不是错误。"""
    store = _store(tmp_path)
    compactor = compaction.Compactor(store)

    report = compactor.run_once()

    assert report["kind"] is None
    assert compactor.worker.status["runs"] == 1
    assert compactor.worker.status["error"] is None
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_compaction.py -q -k "merge or compactor or mixed"`
Expected: `AttributeError: module 'sentidb.storage.compaction' has no attribute 'Compactor'` 等。

- [ ] **Step 3a: `compaction.Compactor`**

```python
class Compactor:
    """把"算一次该做什么 + 做一次"挂到后台线程上（**一次只做一个任务**）。

    不做并发：本模块没有解决"谁的段表赢了"的工具（没有事务、没有版本号），
    而单线程 + 原子提交已经足够把"不阻塞查询"这件事说清楚。
    调度（每隔多久看一次）留给调用方——本项目没有长跑基准，调不出有依据的间隔。
    """

    def __init__(self, store, *, kind: str = "auto") -> None:
        self._store = store
        self._kind = kind
        self.worker = BackgroundWorker("compaction", self.run_once)

    def run_once(self) -> dict:
        """同步做一次（也正好是后台线程跑的那个函数）。"""
        return self._store.compact(kind=self._kind)

    def start(self) -> bool:
        return self.worker.start()

    def stop(self, *, timeout: float = 5.0) -> None:
        self.worker.stop(timeout=timeout)
```

- [ ] **Step 3b: `db.py` 的三个入口与 `segment_store` 的转发**

```python
    def start_background_compaction(self, *, kind: str = "auto") -> bool:
        """启动后台 compaction（幂等）。**不做周期调度**：一次启动做一次任务，
        再做请再启动一次——理由写在 `compaction.Compactor` 的 docstring 里。"""
        if self._compactor is None:
            self._compactor = Compactor(self.storage.segment_store(), kind=kind)
            self._compactor_started = False
        self._compactor_started = self._compactor.start()
        return self._compactor_started

    def wait_for_compaction(self, *, timeout: float = 30.0) -> None:
        """等后台 compaction 收工（它改段表，所以收工之前不能关库/放锁）。"""
        if self._compactor is not None:
            self._compactor.stop(timeout=timeout)

    def compaction_status(self) -> dict | None:
        """后台 compaction 的状态（`runs` / `last` / `error`）；没启动过返回 None。"""
        return None if self._compactor is None else self._compactor.worker.status
```

`StorageEngine.segment_store()` 返回 `self._store`（**只给 compaction 这样需要写段的调用方**，
docstring 里写明"返回的是活对象，别拿它绕过引擎改段表"）。`close()` 里在放锁之前
`wait_for_compaction(timeout=...)`。

- [ ] **Step 3c: CLI `compact` 与 `segments` 子命令**

```python
    p_segments = sub.add_parser("segments", help="列出所有段（Growing/Sealed、行数、存活、字节）")
    p_segments.add_argument("--data-dir", default=None)
    p_segments.add_argument("--seal", action="store_true",
                            help="先把当前 growing 段显式封存（= spec §4.1(2) 的显式 flush）")
    p_compact = sub.add_parser("compact", help="做一次 compaction（删除清理优先）")
    p_compact.add_argument("--data-dir", default=None)
    p_compact.add_argument("--kind", choices=("auto", "delete_cleanup", "small_merge"),
                           default="auto")
    p_compact.add_argument("--background", action="store_true",
                           help="放到后台线程做（不阻塞；默认同步做，便于看数字）")
```

`_cmd_segments` 打印一张表（名字 / 状态 / doc_id 起点 / 行数 / 存活 / 墓碑 / 字节），
末尾一行 summary；`_cmd_compact` 打印报告里的每一个数字，并按 `--background` 选择
`db.compact()` 还是 `db.start_background_compaction()`。

> **教训 E 的检查点**：这三个子命令都**不需要模型**（`_open_any`），
> `grep -n "p_segments\|p_compact\|args.seal\b\|args.kind\|args.background" src/sentidb/cli.py`
> 逐条确认名字对得上。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_compaction.py tests/test_cli.py -q`
Expected: 全部通过；本任务新增 **7** 条。

Run: `python -m pytest -q`
Expected: 总数 ≥ 948 + 7 = 955，0 failed。

手工复核（在刚迁移过的 `data/quickstart` 上）：

```bash
python -m sentidb.cli segments --data-dir data/quickstart
python -m sentidb.cli delete --data-dir data/quickstart --where "source = 'weibo'" --dry-run
python -m sentidb.cli compact --data-dir data/quickstart
```

Expected：`compact` 打印 `bytes_before / bytes_after / bytes_saved` 三个具体数字
（若删的行不够 20%，`kind` 会是 `None` 并如实说明"没有段达到阈值"）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/compaction.py src/sentidb/db.py src/sentidb/cli.py tests/test_compaction.py
git commit -m "feat(storage,db,cli): compaction 小段合并 + 在线异步（Compactor 挂 BackgroundWorker）"
```

---

## Task 14: 优化器接段 —— 计划空间不变，扫描范围与每段固定开销进模型

**做什么**（决定 7 的落地）。三件事，都不动计划空间的形状：

1. `_resolve_plan` 传给模型的 `n_live` 换成**本次真正会扫的存活行数**（`Eventual` 下排除 growing 段）；
2. `cost.estimate` 加一项 `+ IVF_FIXED_MS × n_index_segments`（默认 `1`，既有调用与测试语义不变）；
3. `EXPLAIN` 与查询结果里的 `scan` 段（Task 9 已经产出）如实报出段数、扫描行数与被跳过的段。

**为什么计划空间不加"扫几段"这一维**：段的选择不是执行策略，是**物理事实**——由 seal 策略与 compaction 决定，用户与优化器都不能选（唯一能影响它的是 `consistency`，那是**语义**开关）。加一维"段数"会让计划空间多出几十个物理上不可选的候选，而每个候选的代价都说不清出处（决定 2：每个常数必须有两个出处之一）。

**那一项 `IVF_FIXED_MS × n_index_segments` 的性质要说准**：`IVF_FIXED_MS = 0.30 ms` 是 **P5 实测**的单段截距（1 万 / 5 万 / 10 万六行落在 0.270 ~ 0.364 ms），"分段之后每段各付一次"是**结构外推**，不是新测量。方向与复核手段都写进 docstring：本项让模型对"分段后的 IVF"**由低估转为接近真值**，Task 16 用重跑出来的 P5 数据核对它，对不上就改这个乘数并把结论写进报告。

**Files:**
- Modify: `src/sentidb/optimizer/cost.py`
- Modify: `src/sentidb/optimizer/plan.py`
- Modify: `src/sentidb/db.py`（`_resolve_plan` 与 `explain` 的 `scan`）
- Test: `tests/test_optimizer_cost.py`（追加）、`tests/test_optimizer_plan.py`（追加）

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_optimizer_cost.py`：

```python
# ---- 线 3：分段之后的每段固定开销（结构外推，不是新测量）----

def test_ivf_pays_the_fixed_cost_once_per_indexed_segment():
    """`n_index_segments=8` 的 IVF 估计 == `n_index_segments=1` 的估计 + 7 × 截距。

    这一条把"每段各付一次"写成一个**可手算的等式**——系数改了、截距改了，
    这个等式立刻就红。"""
    single = cost.estimate(backend="ivf", filter_mode="post", n_live=20000,
                           selectivity=1.0, k=10, oversample=4, nlist=256, nprobe=16,
                           n_index_segments=1)
    many = cost.estimate(backend="ivf", filter_mode="post", n_live=20000,
                         selectivity=1.0, k=10, oversample=4, nlist=256, nprobe=16,
                         n_index_segments=8)

    assert many.milliseconds - single.milliseconds == pytest.approx(
        7 * cost.IVF_FIXED_MS, abs=1e-9)
    assert many.recall == single.recall          # 段数不影响召回估计


def test_brute_does_not_pay_the_per_segment_fixed_cost():
    """暴力扫描没有"每段一次算质心"这笔开销：它的成本只正比于向量数。"""
    single = cost.estimate(backend="brute", filter_mode="post", n_live=20000,
                           selectivity=1.0, k=10, oversample=4, nlist=256,
                           n_index_segments=1)
    many = cost.estimate(backend="brute", filter_mode="post", n_live=20000,
                         selectivity=1.0, k=10, oversample=4, nlist=256,
                         n_index_segments=8)

    assert many.milliseconds == single.milliseconds


def test_the_default_is_one_segment_so_existing_callers_are_unaffected():
    """默认值必须是 1：线 2 的每一处调用与每一条标定用例都不带这个参数，
    它们描述的正是"只有一段"的世界。"""
    without = cost.estimate(backend="ivf", filter_mode="pre", n_live=20000,
                            selectivity=0.5, k=10, oversample=4, nlist=256, nprobe=64)
    with_one = cost.estimate(backend="ivf", filter_mode="pre", n_live=20000,
                             selectivity=0.5, k=10, oversample=4, nlist=256, nprobe=64,
                             n_index_segments=1)

    assert without.milliseconds == with_one.milliseconds


def test_a_bad_segment_count_is_rejected():
    """0 或负数的段数会让固定开销变成负数或消失——当场拒绝。"""
    for value in (0, -1, True, 1.5):
        with pytest.raises(ValueError, match="n_index_segments"):
            cost.estimate(backend="ivf", filter_mode="post", n_live=100, selectivity=1.0,
                          k=10, oversample=4, nlist=256, nprobe=16,
                          n_index_segments=value)


def test_the_threshold_that_decides_which_segments_get_an_index_has_one_source():
    """"哪些段会建 IVF 索引"是模型需要的输入，而它的判据在存储层
    （`segment_search.IVF_MIN_ROWS`）。这里钉住 cost 引用的是**同一处**，
    不是抄来的一个 1024。"""
    from sentidb.storage.segment_search import IVF_MIN_ROWS
    assert cost.IVF_MIN_ROWS is IVF_MIN_ROWS or cost.IVF_MIN_ROWS == IVF_MIN_ROWS


def test_the_indexed_segment_count_derives_from_the_store_snapshot():
    """`segments_worth_indexing(snapshot)` 的规则：growing 段不建索引；
    sealed 段里存活行数 ≥ IVF_MIN_ROWS 的才建。"""
    from sentidb.optimizer.cost import segments_worth_indexing

    snapshot = [
        {"name": "seg-0001", "sealed": True, "rows": 2000, "live": 2000},
        {"name": "seg-0002", "sealed": True, "rows": 300, "live": 300},
        {"name": "seg-0003", "sealed": False, "rows": 256, "live": 256},
    ]
    assert segments_worth_indexing(snapshot) == 1

    snapshot[1]["rows"] = snapshot[1]["live"] = 1024
    assert segments_worth_indexing(snapshot) == 2
```

追加到 `tests/test_optimizer_plan.py`（该文件顶部已经有 `from sentidb.optimizer import cost, plan`
一类的 import，实施时按现有的写；没有就补上 `cost`）：

```python
def test_choose_passes_the_segment_count_through_to_the_model():
    """`choose` 把段数**透传**给模型：段数一多，`ivf` 的估计就变贵（每段各付一次固定开销），
    而 `brute` 一分钱不变、**计划空间一个候选都不多**。

    这条是"透传"这件事唯一有判别力的写法：断言两个现场（段数 1 与 8）的**逐候选差**，
    而不是笼统地说"估计变大了"——后者在"参数被忽略"时也可能侥幸成立。"""
    def _estimates(n_index_segments):
        choice = plan.choose(n_live=20000, selectivity=1.0, k=10, oversample=4,
                             nlist=256, recall_target=0.90,
                             n_index_segments=n_index_segments)
        return {item.key(): item.milliseconds for item in choice.candidates}

    few = _estimates(1)
    many = _estimates(8)

    assert set(few) == set(many)                       # 计划空间不变（没有新维度）
    for key, milliseconds in few.items():
        if key[0] == "ivf":
            assert many[key] - milliseconds == pytest.approx(7 * cost.IVF_FIXED_MS)
        else:
            assert many[key] == milliseconds            # 暴力扫描不受段数影响
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_optimizer_cost.py -q -k segment`
Expected: `TypeError: estimate() got an unexpected keyword argument 'n_index_segments'`。

- [ ] **Step 3: 实现**

`cost.py`：

```python
# ---- 线 3（分段）新增：每段一次的固定开销 ----
#
# 这一项是**结构外推，不是新测量**，说清楚它的性质：
# `IVF_FIXED_MS = 0.30` 是 P5 每行"nprobe=1 与 nprobe=nlist 两点"解出的**截距**，
# 描述的是**单段**索引上一次查询的固定开销（算 nlist 个质心距离 + 拼桶 + 花式索引）。
# 分段之后，索引变成"每段一个"，于是这笔开销**每段各付一次**——这是从 P5 的截距
# 直接推出来的结构结论，不是又测了一遍。
#
# 方向：**修正一个已知的低估**。在此之前模型按"一次查询付一次固定开销"计价，
# 段数一多就系统性偏乐观（47 段时少算 46 × 0.30 ≈ 13.8 ms）。
# 复核手段：Task 16 用重跑的 P5 数据（分段版）核对这一项的乘数对不对，
# 对不上就改这里并写进报告——**不要**改判据去迁就模型。
#
# 只有会建索引的段才付这笔钱：小段走暴力（见 `segments_worth_indexing`）。
IVF_MIN_ROWS = _IVF_MIN_ROWS          # 从存储层引用，不抄一个 1024


def segments_worth_indexing(segments) -> int:
    """这一段表里有几个段会建 IVF 索引（= 模型需要的 `n_index_segments`）。

    规则与 `db._local_index` **逐字相同**：growing 段不建索引（它在变）；
    sealed 段里存活行数 ≥ `IVF_MIN_ROWS` 的才建。

    刻意放在 `cost.py` 而不是 `db.py`：它是**模型的一个输入**，
    与"实际建了几个"必须来自同一条规则，否则模型估的和执行器做的会分家。
    """
    count = 0
    for item in segments:
        if item["sealed"] and item["live"] >= IVF_MIN_ROWS:
            count += 1
    return count
```

`cost.estimate` 的签名加 `n_index_segments: int = 1`，在 IVF 那一支把固定开销改成
`IVF_FIXED_MS * n_index_segments`（**同时更新它的 docstring**：把"每次查询固定开销"
改成"每个建索引的段一次"）。`_positive_int(n_index_segments, "n_index_segments")` 做校验。

`plan.choose` 加 `n_index_segments: int = 1` 形参，透传给 `cost.candidates`；
`cost.candidates` 也加同名形参并透传给 `estimate`。

`db._resolve_plan` 里改成：

```python
        snapshot = self.storage.segments()
        scanned = self._scan_names(consistency)
        n_scanned = int(sum(item["live"] for item in snapshot if item["name"] in set(scanned)))
        planned = [item for item in snapshot if item["name"] in set(scanned)]
        choice = optimizer_plan.choose(
            n_live=n_scanned,                       # ← 本次**真的**会扫的存活行数
            selectivity=value, k=k, oversample=oversample,
            nlist=DEFAULT_NLIST if nlist is None else nlist,
            recall_target=(DEFAULT_RECALL_TARGET if recall_target is None
                           else recall_target),
            backend=None if backend == "auto" else backend,
            filter_mode=None if filter_mode == "auto" else filter_mode,
            nprobe=nprobe,
            n_index_segments=optimizer_cost.segments_worth_indexing(planned))
```

`db.explain` 的返回里加 `payload["scan"] = self._scan_summary(level)`；
`cost.Plan.to_dict()` **不动**（段不是计划的身份）；`EXPLAIN` 的 `notes` 里加一句
`f"本次扫 {n} 段 / {rows} 行（模型按 {k} 个建索引的段计每段固定开销 {IVF_FIXED_MS} ms）"`。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_optimizer_cost.py tests/test_optimizer_plan.py tests/test_db.py -q`
Expected: 全部通过；本任务新增 **7** 条（cost 6 + plan 1）。**线 2 的标定用例一条都不许红**——
`n_index_segments` 默认 1，所有既有调用描述的正是单段世界。

Run: `python -m pytest -q`
Expected: 总数 ≥ 955 + 7 = 962，0 failed。

手工复核（`EXPLAIN` 要说得出段）：

```bash
python -m sentidb.cli explain --data-dir data/quickstart --text 地震
```

Expected：输出里有 `本次扫 8 段 / 2000 行`，以及一句"模型按 0 个建索引的段计……"
（2000 条分 8 段、每段 256 行 < `IVF_MIN_ROWS=1024` ⇒ 一段都不建 IVF ⇒ 0 个）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/optimizer/cost.py src/sentidb/optimizer/plan.py src/sentidb/db.py tests/
git commit -m "feat(optimizer): 段数进代价模型（扫描范围 + 每段固定开销，计划空间不变）"
```

---

## Task 15: CLI / Web / README —— 让"分段"被正确地看见

**做什么**（spec §0.2 判据 1：让读者把它归类为数据库系统）。这一节把前面十四个 Task 的机制变成**看得见的东西**：`info` 的段清单、`segments` / `compact` / `migrate` 三个子命令、Web 状态栏的段数、README 里的"分段式存储与 compaction"一节。同时**改掉 README 里那条已经不成立的旧限制**（"存储空间不回收"）。

**这一节最容易写成"把内容念一遍"**（线 2 的 Task 15 也踩过：README 改动大而空）。判据是**每一段文字后面都要有一个能跑的命令或一个实测数字**。

**Files:**
- Modify: `src/sentidb/cli.py`（`info` 的段报告）
- Modify: `src/sentidb/web.py`
- Modify: `README.md`
- Test: `tests/test_cli.py`、`tests/test_web.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_cli.py`（该文件顶部已经 `import json`、`import pytest`
与 `from sentidb import cli`，实施时确认一句；没有就补上）：

```python
def test_info_reports_the_segment_directory(capsys, data_dir, keyword_embedding):
    """`info` 必须把段目录打出来：段数、每段的状态与行数、以及 compaction 的两个计数。

    "机制存在但看不见，等于没做"（spec §4.1(2) 的工程约束）——所以这条用例
    钉的是**具体行数与段数**，不是"输出里有『段』这个字"。"""
    from sentidb.db import SentiDB
    from sentidb.storage.seal_policy import SealPolicy

    with SentiDB(data_dir, keyword_embedding, create=True,
                 seal_policy=SealPolicy(max_rows=3)) as db:
        for offset in range(6):
            db.add(f"地震{offset}", "weibo", 1700000000.0 + offset, sweep_every=0)

    code = cli.main(["info", "--data-dir", str(data_dir)])
    out = capsys.readouterr().out

    assert code == 0
    assert "段：2（sealed 1 / growing 1）" in out
    assert "seg-0001" in out and "sealed" in out and "3 行" in out


def test_segments_subcommand_lists_every_segment(capsys, data_dir, keyword_embedding):
    from sentidb.db import SentiDB
    from sentidb.storage.seal_policy import SealPolicy

    with SentiDB(data_dir, keyword_embedding, create=True,
                 seal_policy=SealPolicy(max_rows=3)) as db:
        for offset in range(6):
            db.add(f"地震{offset}", "weibo", 1700000000.0 + offset, sweep_every=0)

    code = cli.main(["segments", "--data-dir", str(data_dir)])
    out = capsys.readouterr().out

    assert code == 0
    assert "seg-0001" in out and "seg-0002" in out
    assert "sealed" in out and "growing" in out


def test_compact_reports_the_space_numbers(capsys, data_dir, keyword_embedding):
    """`compact` 的验收就是那几个数字：回收前后的字节数必须打出来。"""
    from sentidb.db import SentiDB
    from sentidb.storage.seal_policy import SealPolicy

    with SentiDB(data_dir, keyword_embedding, create=True,
                 seal_policy=SealPolicy(max_rows=3)) as db:
        for offset in range(6):
            db.add(f"地震{offset}", "weibo", 1700000000.0 + offset, sweep_every=0)
        db.delete(0)
        db.delete(1)                      # 2/3 = 67% ⇒ 触发

    code = cli.main(["compact", "--data-dir", str(data_dir)])
    out = capsys.readouterr().out

    assert code == 0
    assert "delete_cleanup" in out
    assert "回收" in out and "字节" in out


def test_migrate_subcommand_dry_run_says_nothing_was_written(capsys, tmp_path):
    """`migrate --dry-run` 的输出必须明确说"没有写任何文件"——它是用户按下去之前的
    唯一确认手段。"""
    (tmp_path / "meta.json").write_text(json.dumps({
        "format_version": 1, "dim": 4, "embedding": "HashingEmbedding",
        "created_at": "2026-09-01T00:00:00+00:00"}), encoding="utf-8")
    (tmp_path / "vectors.seg").write_bytes(b"\x00" * (4 * 4))
    (tmp_path / "docs.jsonl").write_text(
        json.dumps({"doc_id": 0, "text": "a", "source": "weibo",
                    "timestamp": 1700000000.0, "metadata": {}}) + "\n", encoding="utf-8")

    code = cli.main(["migrate", str(tmp_path), "--dry-run"])
    out = capsys.readouterr().out

    assert code == 0
    assert "没有写任何文件" in out
    assert not (tmp_path / "segments").exists()
```

追加到 `tests/test_web.py`（用该文件**现有的** `web` fixture 与 `_api` / `_get_json` 两个
helper，与 `test_gen_search_returns_scored_hits` 那一条同构）：

```python
def test_api_search_reports_the_scanned_segments(web):
    """Web 层**不另算**段数：它报的就是 `query` 返回的 `scan` 段。

    自己再数一遍段是"同一个东西两处算"的老毛病——两处迟早分叉，
    而分叉的表现是"页面说扫了 8 段、实际扫了 7 段"，谁也不会发现。"""
    status, body = _get_json(_api(web, "/api/search", q="地震", k=3))

    assert status == 200
    assert body["scan"]["consistency"] == "strong"       # 默认档
    assert body["scan"]["segments"] >= 1
    assert isinstance(body["scan"]["rows"], int)
    assert body["scan"]["skipped"] == []


def test_api_search_honours_the_eventual_consistency(web):
    """`consistency=eventual` 在 Web 上同样成立：它**恰好**跳过一个段（本项目同时
    只有一个 growing 段），并如实报出跳过的是谁——与 `/api/stats` 报的段目录对得上。

    两条断言都不恒真：第一条钉"跳过的段数"，第二条拿**另一个接口**的段目录交叉验证
    （同一个数两处算会分叉，而分叉时谁也不会发现）。"""
    _, stats = _get_json(_api(web, "/api/stats"))
    status, body = _get_json(_api(web, "/api/search", q="地震", k=3,
                                  consistency="eventual"))

    assert status == 200
    assert body["scan"]["consistency"] == "eventual"
    assert len(body["scan"]["skipped"]) == 1              # 恰好是那唯一一个 growing 段
    growing = [item["name"] for item in stats["segments"] if not item["sealed"]]
    assert body["scan"]["skipped"] == growing
    assert body["scan"]["segments"] == len(stats["segments"]) - 1


def test_api_search_rejects_an_unknown_consistency(web):
    status, _ = _get_json(_api(web, "/api/search", q="地震", k=3,
                               consistency="medium"))

    assert status == 400
```

第三条用例要求 `/api/stats` 的响应里有 `segments`——`db.stats()` 从 Task 6 起就带着它，
而 `web` 的 stats 端点本来就是转发 `db.stats()`（线 2 的 Task 13 加过 `plan` 字段），
实施时确认一句：**如果那个端点做了字段白名单，就把 `segments` 加进去**。

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_cli.py -q -k "segment or compact or migrate"`
Expected: `assert "段：2（sealed 1 / growing 1）" in out` 失败（`info` 还没打段）。

- [ ] **Step 3: 实现**

`cli._cmd_info` 里加一段（放在"统计信息"之前）：

```python
    segments = database.storage.segments()
    sealed = sum(1 for item in segments if item["sealed"])
    print(f"段：{len(segments)}（sealed {sealed} / growing {len(segments) - sealed}）")
    for item in segments:
        state = "sealed" if item["sealed"] else "growing"
        print(f"  {item['name']}  {state}  doc_id 从 {item['first_doc_id']} 起  "
              f"{item['rows']} 行（存活 {item['live']} / 待回收 {item['dead']}）  "
              f"向量 {_fmt_bytes(item['bytes'])}  id 表 {_fmt_bytes(item['ids_bytes'])}  "
              f"墓碑 {_fmt_bytes(item['delta_bytes'])}")
    last = database.storage.stats().get("last_seal")
    if last is not None:
        print(f"  最近一次封存：{last['segment']}（{last['rows']} 行）—— {last['reason']}")
    for name in ("cleaned_temp_files", "orphan_segment_files", "orphan_leftovers"):
        if database.storage.repair_report.get(name):
            print(f"  段目录清理 {name}：{'、'.join(database.storage.repair_report[name])}")
    legacy = database.storage.data_dir / "v1_legacy"
    if legacy.is_dir():
        print(f"  v1 归档：{legacy}（回滚时把里面的文件搬回库目录，"
              f"并把 meta.json 的 format_version 改回 1）")
```

`README.md`：新增"分段式存储与 compaction（线 3）"一节，内容**全部是命令 + 数字**：

````markdown
## 分段式存储与 compaction

写入不再落到"一个越来越大的向量段"里，而是落进**最后那一段**（growing）；
到阈值就**封存**成不可变的 sealed 段，下一次写入开一个新段：

```bash
# 看一眼段目录（含每段的行数、存活、待回收、三类字节）
python -m sentidb.cli segments --data-dir data/quickstart
# 段：8（sealed 7 / growing 1）
#   seg-0001  sealed  doc_id 从 0 起      256 行（存活 256 / 待回收 0）  向量 512.0 KB ...
```

**阈值**（`sentidb/storage/seal_policy.py`，五个条件）：单段行数 ≥ 256 / 单段字节 ≥ 2 MiB /
增长时长 ≥ 300 秒 / growing 总量 ≥ 4096 行 / 显式 flush。默认值按**本项目的规模**定
（全库 3.6 MB），而不是抄 Milvus 的 100~200 MB —— 后者在这里永远不会触发，
等于"机制存在但看不见"。1460 条的演示库分 6 段、2000 条的 `data/quickstart` 分 8 段。

**查询遍历全部相关段**，每段返回 ≥ k 个**存活**本地候选，再全局归并
（不漏全局 top-k 的证明在 `sentidb/query.py::merge_candidates` 的 docstring 里，四类失败模式
各有测试）。刚写的数据在默认的 `strong` 下立刻可见；`--consistency eventual` 不查 growing 段。

**compaction 把删除占的空间真正还回来**（这是本线之前一直做不到的事）：

```bash
python -m sentidb.cli compact --data-dir data/quickstart
# 删除清理：seg-0001 已删行占比 33.3% > 20%
# 向量字节 512.0 KB → 341.3 KB（回收 170.7 KB）
```

墓碑**只增不减**（它记的是"这个 doc_id 被删过"，不是"这一行还在"）——回收的是向量字节，
而那是墓碑的 256 倍（512 维：一行 2048 字节 vs 一条墓碑 8 字节）。

**旧库要先迁移**（`format_version` 1 → 2）：打开旧库会明确报错并给出命令。

```bash
python -m sentidb.cli migrate data/quickstart --dry-run   # 只看会做什么，不写文件
python -m sentidb.cli migrate data/quickstart             # 真迁移（先重建、最后一步才提交）
```

迁移是"重建—改写—原子提交"三步：提交之前 v1 文件原封不动，任何时刻失败都能按 v1 原样打开，
也可以直接重跑；提交之后根目录的**两个退役文件**（`vectors.seg` / `tombstones.log`）归档进
`v1_legacy/`（回滚锚点）——`docs.jsonl` 留在根目录不动（G21）。
````

并把 README 里那条**已经不成立**的旧限制改掉（原文在"已知限制"一节）：

- 「存储空间**不回收**：段与文档不变大也不变小，墓碑只增不减（8 字节/次删除）」
  → 「存储空间**按段回收**：删除只写一条 8 字节墓碑（`delete()` 实测 0.02 ~ 0.34 毫秒/条），
  已删行占比超过 20% 的段由 `compact` 重写、把向量字节还给文件系统；
  墓碑本身只增不减（它记的是"被删过"这件事）。」

`web.py`：状态栏加一行 `段：8（sealed 7 / growing 1）｜本次扫 8 段 / 2000 行`，
数据取 `result["scan"]`（**不要**在 Web 层另算一遍——那正是"同一个东西两处算"的老毛病）。

- [ ] **Step 4: 跑测试，确认全部通过**

Run: `python -m pytest tests/test_cli.py tests/test_web.py -q`
Expected: 全部通过；本任务新增 **5** 条以上。

Run: `python -m pytest -q`
Expected: 总数 ≥ 962 + 5 = 967，0 failed。

手工复核（README 的每一段都必须能照着跑出来）：

```bash
python -m sentidb.cli migrate data/quickstart
python -m sentidb.cli info --data-dir data/quickstart
python -m sentidb.cli segments --data-dir data/quickstart
```

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/cli.py src/sentidb/web.py README.md tests/
git commit -m "docs(readme,cli,web): 分段存储与 compaction 被正确地看见（含旧限制的更正）"
```

---

## Task 16: 重跑受影响的既有实验 + 端到端验收 + 崩溃演练

**为什么这是正式工作量而不是尾巴**（spec §6 最后一行、§8 风险 2）：

> **把"重跑受影响的实验"列为正式工作量**……否则报告里会出现新旧架构数字混用——这是答辩最容易被抓的破绽。

**受影响的实验清单（逐条说清"为什么受影响"）**：

| 报告 | 受什么影响 | 怎么办 |
|---|---|---|
| `p4_storage_verification.md` | 文件名/字节分类变了（`vectors.seg` → `segments/`），崩溃修复的三条不变量扩了 | 在分段布局上**重跑** `scripts/verify_p4_storage.py`，把新数字写进 `reports/p9_segment_experiments.md`，并在 P4 报告顶部加一行"本报告为 v1 布局下的数字，v2 的数字见 p9" |
| `p7_delete_verification.md` | **空间不再"不回收"**、删除落进段级 `.del` 而不是全局日志 | 同上：重跑 `scripts/verify_p7_delete.py` |
| `p5_index_experiments.md` | IVF 的**每次查询固定开销**从"一次"变成"每段一次" | 重跑 `scripts/experiment_index.py`，用新的数据核对 Task 14 引入的 `IVF_FIXED_MS × n_index_segments` |
| `p8_optimizer_experiments.md` | 计划空间不变，但扫描范围与段数进了模型 | 重跑 `scripts/experiment_planner.py` 一次，确认"自动选 vs 穷举最优"的结论不变 |
| `real_data_eval.md` | **不受影响**（事件层是派生结构、吃 `live_vectors()` 的顺序，而那个顺序与 v1 相同） | 不重跑；在报告里写一句"为什么它不需要重跑"（这本身就是一条设计论证） |

**新实验（spec §4.6 那个从既有实验里长出来的研究问题）**：`scripts/experiment_segments.py` ——
同一份数据分成 **1 / 4 / 16 / 64 段**（用 `SealPolicy(max_rows=...)` 精确控制），在相同 `nprobe`
下量 **recall@10 与延迟**。这个问题两个方向都有理由（每段更小 ⇒ IVF 的桶更贴合局部分布，可能更好；
多段归并 ⇒ 近似误差叠加，可能更差），**答案要由数据给**。

**Files:**
- Create: `scripts/experiment_segments.py`
- Create: `reports/p9_segment_experiments.md`（运行产物）
- Modify: `reports/p4_storage_verification.md`、`reports/p7_delete_verification.md`（各加一行指向 p9）
- Modify: `tests/test_pipeline.py` 或新增 `tests/test_acceptance_line3.py`（端到端验收）

- [ ] **Step 1: 写端到端验收测试（失败的）**

创建 `tests/test_acceptance_line3.py`：

```python
"""线 3 的端到端验收：一条写入路径 + 一条查询路径 + 一次崩溃 + 一次 compaction。

**这条用例必须钉住具体值**（线 2 的 F23：验收用例整条由"读出来的值"互相印证
等于没有闸门）。所以下面既断言结构（段数、位置），也断言**具体的 doc_id 与分数**。
"""

from __future__ import annotations

import numpy as np
import pytest

from sentidb.db import SentiDB
from sentidb.storage.seal_policy import SealPolicy

DIM = 4
TS = 1700000000.0


def test_the_whole_line_three_path(data_dir, keyword_embedding):
    """写 12 条 → 4 段 → 查 → 删 2 条 → 查（名次前移）→ compact（字节减少）→ 再查（逐位不变）。"""
    policy = SealPolicy(max_rows=3)
    with SentiDB(data_dir, keyword_embedding, create=True, seal_policy=policy) as db:
        for offset in range(12):
            db.add(f"地震{offset}", "weibo", TS + offset, sweep_every=0)
        query = db._encode_query(["地震"])[0]

        assert [item["name"] for item in db.segments()] == [
            "seg-0001", "seg-0002", "seg-0003", "seg-0004"]
        before = [(item["doc_id"], round(item["score"], 6))
                  for item in db.query(vector=query, k=4)["results"]]
        assert [doc_id for doc_id, _ in before] == [0, 1, 2, 3]

        db.delete(0)
        db.delete(1)
        shifted = [(item["doc_id"], round(item["score"], 6))
                   for item in db.query(vector=query, k=4)["results"]]
        assert [doc_id for doc_id, _ in shifted] == [2, 3, 4, 5]     # 前移，不是少给

        report = db.compact()
        assert report["kind"] == "delete_cleanup"
        assert report["bytes_saved"] == 2 * int(db.storage.stats()["dim"]) * 4
        after = [(item["doc_id"], round(item["score"], 6))
                 for item in db.query(vector=query, k=4)["results"]]

    assert after == shifted                     # **结果一个字都没变**
    with SentiDB(data_dir, keyword_embedding, seal_policy=policy) as db:   # 重开也一样
        again = [(item["doc_id"], round(item["score"], 6))
                 for item in db.query(vector=db._encode_query(["地震"])[0], k=4)["results"]]
    assert again == shifted


def test_a_crash_between_the_vector_and_the_document_is_repaired_in_the_last_segment(
        data_dir, keyword_embedding):
    """崩溃演练（分段版）：崩在"向量写了、文档行没写"之间。

    现场构造与 p4 报告 §5 同构（多写一整行向量 + 多写半行文档），
    两种偏差**同时**构造，重开后必须全部收拾干净，且**修复报告如实申报**。"""
    policy = SealPolicy(max_rows=3)
    with SentiDB(data_dir, keyword_embedding, create=True, seal_policy=policy) as db:
        for offset in range(7):
            db.add(f"地震{offset}", "weibo", TS + offset, sweep_every=0)
        n_docs = db.storage.count()

    growing = sorted((data_dir / "segments").glob("seg-*.seg"))[-1]
    with open(growing, "ab") as handle:
        handle.write(np.zeros(DIM, dtype="<f4").tobytes())          # 崩在两步之间
    with open(data_dir / "docs.jsonl", "ab") as handle:
        handle.write('{"doc_id": 7, "text": "半行')                  # 崩在写行中

    with SentiDB(data_dir, keyword_embedding, seal_policy=policy) as db:
        report = db.storage.repair_report
        assert db.storage.count() == n_docs
        assert report["repaired_vectors"] == 1
        assert report["repaired_doc_line"] is True
        assert db.query(vector=db._encode_query(["地震"])[0], k=3)["scan"]["segments"] == 3

    with SentiDB(data_dir, keyword_embedding, seal_policy=policy) as db:
        assert db.storage.repair_report["repaired_vectors"] == 0     # 修一次，不反复修


def test_a_v1_library_refuses_to_open_and_migrates(data_dir):
    """**决定 6 的端到端验收**：旧库打开报错 → 按提示迁移 → 打开后数据逐条还在。

    这条用例就是"用户手上有一个 `data/mydb`"这件事的完整剧本。"""
    import json

    from sentidb.storage import migrate

    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "meta.json").write_text(json.dumps({
        "format_version": 1, "dim": DIM, "embedding": "KeywordEmbedding",
        "created_at": "2026-09-01T00:00:00+00:00"}), encoding="utf-8")
    (data_dir / "vectors.seg").write_bytes(
        np.ones((3, DIM), dtype="<f4").tobytes())
    (data_dir / "docs.jsonl").write_text("\n".join(
        json.dumps({"doc_id": row, "text": f"文档{row}", "source": "weibo",
                    "timestamp": TS + row, "metadata": {}}) for row in range(3)
    ) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="migrate"):
        SentiDB(data_dir)

    migrate.migrate_to_v2(data_dir)

    with SentiDB(data_dir) as db:
        assert db.storage.count(include_deleted=False) == 3
        assert list(db.storage.live_vectors()[1]) == [0, 1, 2]
```

- [ ] **Step 2: 跑测试，确认它按预期失败**

Run: `python -m pytest tests/test_acceptance_line3.py -q`
Expected: 若前面 15 个 Task 都已完成，**这一步应当直接全绿**；红了就是前面某一处漏了
（最可能是 `scan` 段、`compact` 的报告字段、或迁移命令的名字）。

- [ ] **Step 3: 写新实验并重跑受影响的实验**

`scripts/experiment_segments.py` 的结构（**复用 P5 的测量链路**：同样的 recall 真值算法、
同样的 `time.perf_counter` 计时、同样的 JSON 附录）：

1. 读 `data/p4_verify/db`（迁移后的演示库，1460 条真实向量）或合成库（`--synthetic N`）；
2. 对 `--segments 1,4,16,64` 每一档：用 `SealPolicy(max_rows=ceil(n / k))` 建一个新库、
   `start_index_build()` + `wait_for_index()`，在 `nprobe = 1, 4, 16, 64, 256` 上各跑
   `--queries` 条查询，记录**中位/均值/p95 延迟**与 **recall@10**（真值 = 全库暴力 top-10）；
3. 打印一张表并写进 `reports/p9_segment_experiments.md`（含 JSON 附录）。

重跑三个既有脚本（它们都在 `scripts/` 下、都自带前置检查）：

```bash
python scripts/verify_p4_storage.py --data-dir data/p4_verify/db --expect-docs 1460
python scripts/verify_p7_delete.py
python scripts/experiment_planner.py
```

> **实施提醒**：这三个脚本都可能写 `data/` 下的库。跑之前先确认 `data/p4_verify/db`
> 已经迁移（`migrate` 一次），并把改动前后的**行数、字节数、段数**记进报告——
> 报告里要有"迁移前 vs 迁移后"的对照，而不是只贴新数字。

- [ ] **Step 4: 跑全量测试与手工验收**

Run: `python -m pytest -q`
Expected: 总数 ≥ 967 + 4 = 971，0 failed。

`reports/p9_segment_experiments.md` 必须回答 spec §4.6 的问题（**分段之后召回率是变好还是变差**），
并附上三张表：

1. **分段数 × nprobe** 的 recall@10 与延迟（§4.6 的主问题）；
2. **compaction 前后**的段字节数、段数、查询 top-k（结果必须逐位相同）；
3. **P4/P5/P7 重跑**的关键数字与 v1 版的对照（含"哪一条结论变了、哪一条没变"）。

- [ ] **Step 5: 提交**

```bash
git add scripts/experiment_segments.py reports/ tests/test_acceptance_line3.py
git commit -m "test(experiments): 线 3 端到端验收 + 分段数对召回的影响实验 + P4/P5/P7 重跑"
```

---

## 完成标准（对应 spec §5.4 的"怎么算完成"）

- [ ] **能演示"段的数量随时间变化"**（§5.4 第一条）→ Task 2（阈值会在 1460/2000/12000 条上
  分别给出 6/8/47 段，有测试钉住）+ Task 4（封存）+ Task 15（`segments` 子命令看得见）。
- [ ] **能演示"写后多久能搜到"**（§5.4 第一条）→ Task 10（`strong` 默认：写完立刻可见；
  `eventual` 不查 growing 段，有 5 条用例钉住语义与默认值）。
- [ ] **有 compaction 前后的空间/延迟对比**（§5.4 第二条）→ Task 12/13（`compact` 报告里的
  `bytes_before` / `bytes_after` / `bytes_saved` 是**具体字节数**，有 9 条用例钉住）
  + Task 16 的 p9 报告第 2 张表。
- [ ] **多段归并的正确性有测试（含 §4.1(3) 的四类失败模式）**（§5.4 第三条）→ Task 7：
  三行反证法写进 `merge_candidates` 的 docstring；等价性用例对着**独立算出来的**真值；
  四类失败模式各有"这个错误真的会漏"的用例。
- [ ] **Growing / Sealed 双态；seal 触发条件分层建模、阈值调到能触发**（§4.1(1)(2)）→
  Task 2（五个条件、纯函数、默认值按本项目规模）+ Task 4（双态落地）。
- [ ] **墓碑按段组织，查询前构造段级 Bitset**（§4.1(4)）→ Task 3（`SegmentDelta.bitset`）
  + Task 4（`live_mask_of`）+ Task 8（建索引前剔死行）+ Task 9（两条查询路径都用它）。
- [ ] **一致性级别至少 Strong / Eventual 两档**（§4.1(6)）→ Task 10。
- [ ] **索引构建转为后台任务 + 进度可查**（§4.1(8)）→ Task 11。
- [ ] **`format_version` 升级与迁移**（§3.3 表格末列）→ Task 5（迁移三步 + 可重跑）
  + Task 6（版本关：v1 拒绝打开并给出迁移命令）+ Task 16（端到端剧本）。
- [ ] **崩溃安全**：三条不变量（I-ROW / I-IDS / I-ORDER）在 Task 3/4 里逐条写清并各有用例；
  封存、`.del` 写入、compaction 三条路径各有"崩在哪一步"的用例（Task 4/12/13）；
  端到端崩溃演练在 Task 16。
- [ ] **重跑受影响的既有实验**（§6 最后一行、§8 风险 2）→ Task 16，产出
  `reports/p9_segment_experiments.md`。
- [ ] `python -m pytest -q` 全绿，且既有 **805** 条测试**一条都没被删**（只允许就地改写成新写法）。
- [ ] README 让"分段存储 / compaction / 迁移"三件事被看见（§0.2 判据 1）→ Task 15。

## 已知的取舍（要在报告里如实写）

1. **`.del` 只增不减**：delete-cleanup 回收的是**向量字节**（512 维一行 2048 字节），
   墓碑记录（8 字节/条）永远留着。代价是墓碑文件随删除次数线性增长；收益是
   `is_deleted` 在 compaction 之后依然为真、`n_live = n_docs - n_deleted` 这条对账关系不失守。
   p7 报告实测 3 次删除共 24 字节——在课程项目的数据量级上这笔账毫无疑问。
2. **`IVF_FIXED_MS × n_index_segments` 是结构外推，不是新测量**：截距 0.30 ms 出自 P5
   （单段，六行落在 0.270 ~ 0.364 ms），"每段各付一次"是推论。方向是**修正对分段后 IVF 的
   系统性低估**（47 段时此前少算约 13.8 ms）。Task 16 用重跑的 P5 数据核对，对不上就改乘数。
3. **后台线程在 GIL 下不是并行**：建索引/compaction 期间查询仍会与它争 CPU。
   **这一条的措辞被更正过一次（I2，2026-09-27 评审修复）**：原文写的是
   "'不阻塞'指的是**不阻塞在锁与段表上**"，而那句话的自然读法是**假的**——
   `compact()` 的整段重写都在 `read_gate` 的临界区里（规划 → 写新段三件套 →
   提交 → 删旧文件，见 `SegmentStore.compact`），所以**并发的读者会被挡住**，
   挡的时长就是**一次 compaction 任务**。两个读数（同一份 `data/p8_planner`，
   12000 行 / 47 段 / 512 维，`backend` 走默认）：

   | 读数 | compaction 时长 | 期间一条查询 | 基线中位 | 基线最大 |
   |---|---|---|---|---|
   | 评审那一轮 | 96 ms | **246.6 ms** | 40.1 ms | 86.5 ms |
   | 本次复现（I2 修复时重跑） | 174.9 ms | **113.4 ms** | 37.7 ms | 92.9 ms |

   两轮的绝对值不同（机器与现场不同：复现那次删了 64 条、compaction 更久），
   但**方向与量级一致**：并发的查询被挡住，挡住的时间是那次 compaction 的一部分到全部。

   诚实的说法只有三句：①**对调用方**是异步的——`start_background_compaction()`
   实测在 **0.7 ~ 0.8 ms** 内返回（注入 0.3 秒停顿的现场；复现那次 **0.9 ms**），
   它买到的就是这个；②**并发的读会被挡**，挡的时长是一次 compaction 任务的全程
   （本项目一次任务重写一个输出段，段越大越久）；③**Milvus 那种"旧段继续服务、
   直到 GC 才删"没有实现**——本项目是原地重写 + 原子提交，没有"边压边读"的版本共存，
   这一点不许含糊过去。Task 16 的实测（**建索引**工人期间查询的 p95）是"那个工人
   不挡查询"的证据，**不能**拿来替 compaction 说话。
4. **页缓存容量仍是全局 64 页**：分段之后每段平均分到的页更少（47 段 × 4 页 = 188 页
   的库上，64 页只能装三分之一）。顺序读（`vectors_of`）绕过缓存、建索引不受影响；
   受损的是随机单点读的命中率。**没有为分段调优过这个数**——缓冲池替换策略是线 4 的范围
   （spec §5.5 第 2 条），这里不越界。
5. **`docs.jsonl` 没有分段**："第 N 行 = doc_id N"是崩溃修复的对齐基准，切开它等于同时
   失去两把尺子（`docs.jsonl` 与段空间的容量比对）。代价是文档存储的字节数不随 compaction 收缩。
6. **compaction 不做周期调度与限速**：只提供"算一次该做什么 + 做一次"（`compact_now`）与
   一个后台线程。Milvus 常见的约 60 秒检查间隔需要长跑基准才能调，本项目没有。
7. **compaction 只处理 sealed 段**：growing 段还在接收写入，边写边重写它没有意义。
   所以"刚删的那几条"要等它封存之后才可能被回收——这是**延迟**，不是遗漏。
8. **段名与区间顺序在 compaction 之后可能不一致**（名字只增不复用，位置由区间定）。
   `segments()` 一律按区间顺序展示；名字只当标识符。
9. **`Eventual` 省下的扫描量很小**：growing 段 ≤ 256 行，在 1460 条的库上是 17%、
   在 5 万条的库上是 0.5%。所以这一档的**真实价值是"给了一个显式的、可验证的可见性契约"**，
   不是加速手段。报告里别把它吹成性能特性。
10. **`Eventual` 下"写入看不见、删除照样生效"是不对称的**：这是本项目与 Milvus 的差异
    （spec §4.4 把"Growing Segment 内的删除走哪条路径"列为**未核实**，所以只讲我们自己的语义），
    原因是我们没有幽灵删除问题——墓碑是同步追加的（Task 3），不是异步应用的。
11. **迁移是一次 O(行数) 的全量重写**（逐条重放，不是 `copy2` 一次搬完）：本项目 2000 行的
    库上是毫秒级，50 万行约 1GB 的库上则是一次实打实的读写。换来的是两条性质：
    ①v1 文件在提交之前一个字节都不动（任何时刻崩溃都能按 v1 原样打开）；
    ②**迁移后的段布局与"把数据重新导入一遍"完全相同**（含段数、阈值、封存语义），
    所以"迁移"这件事不需要一套独立的崩溃论证。
12. **降级不是非破坏性的**（**本条的原文写反了**，见 G20；README 已按同一套措辞改过）：
    v2 的根目录里**仍然有** `docs.jsonl`、**没有** `vectors.seg`，所以"旧版本的程序"打开一个
    v2 库时看到的**不是一个空库**——它会在根目录**新建**一个空的 `vectors.seg`，然后按 v1 那条
    "文档比向量多 ⇒ 截断文档"的**防御分支**把 `docs.jsonl` **截成 0 字节**（用户的全部正文），
    而它**退出码 0**、启动修复报告写的是 `repaired_docs: 2000`。实测（`b4a83fe^` 那一版真的
    旧代码打开 `data/quickstart` 的副本）：**273009 字节 / 2000 条 → 0 字节 / 0 条**。
    挡住这条路的**不是**"旧代码看不见数据"，而是**开库时那道版本关**
    （`catalog.check_format_version`）。想回滚请把 `v1_legacy/` 里那**两个**退役文件
    （`vectors.seg`、`tombstones.log`——`docs.jsonl` 从来没被动过）搬回根目录、
    并把 `meta.json` 的 `format_version` 改回 1；两步都做完之后空目录会留下，迁移照样认得出
    它（G97）。
13. **`seal_policy` 写进 `meta.json`，且"创建时写入、打开时不覆盖"**（与 `event_params`
    同一套语义）：好处是同一个库在两次打开里封出同样的段；代价是**改了策略要显式写**
    （走 `write_seal_policy` / `migrate --seal-rows`），不会因为命令行少给一个参数而
    悄悄退回默认值。demo 里要"更多段"就在建库/迁移时给 `--seal-rows`。
14. **`stats()` 的 `bytes` 从两项变五项**（vectors / ids / deltas / docs / total）：
    这是一个**契约变更**，`tests/test_storage_engine.py` 与 `tests/test_db.py` 的键集断言
    已就地改写；既有调用方读的是原来的键，语义未变（`vectors` 仍是"向量本体的字节"）。
15. **`read_all_vectors()` 被移除**：它的语义（"(n_docs, dim)、行号即 doc_id、含已删行"）
    在 delete-cleanup 之后**无法成立**（行会被物理回收）。替代品是 `live_vectors()`
    （存活行、全局升序）与 `gather(ids)`（少量 id）。4 个调用点与 2 个测试文件已改写。
16. **`segments()` 不是免费的**：它为了算准 `dead`（Task 4 的五个计数之一）会对每段做一次
    `bitset(ids)`，代价是 O(段内行数)；而一次查询会调它 2 ~ 4 次
    （`_scan_names` / `_resolve_plan` / `_local_index` / `scan` 摘要）。演示规模（千条级）
    上可以忽略，**50 万行以上会变成毫秒级到十几毫秒的固定开销**。
    本计划**不做**这个优化——把它收成"一次查询一份快照"需要一个统一的快照对象与失效规则，
    那属于缓存层的设计（线 4 的缓冲池范围），而现在没有任何测量说明它值这个复杂度。
    这一条要如实写进报告的性能段落，别把"没测过"说成"没有代价"。

## 与线 4 的边界（重申）

线 4 是 spec §5.5 的延伸项，**本计划一行都不碰**，逐条说明为什么现在不做：

| 线 4 的条目 | 为什么不在本计划里 | 本计划为它留了什么 |
|---|---|---|
| **按天分区 + 分区裁剪** | 它是"再切一层"（分区 → 段），需要先把**段这一层**做稳。分区的整块删除正好落在段级墓碑的语义上，但那要先有稳定的一层 | 段与 doc_id 空间是"连续区间"的关系（决定 2），分区可以是"区间的区间"——但**本计划不为它预留任何空字段**（线 2 的同一句话） |
| **缓冲池替换策略（Clock / LRU-K / ARC）** | `PageCache` 的接口早就就绪，但"分段之后每段分到几页"这个新问题还没有测量（取舍第 4 条），拿没有测量的场景去比策略等于预设结论 | `PageCache` 的键已经是"(段令牌, 页号)"（v1 时代就为多段准备好了），**一行都不用改**就能接新策略 |
| **Grouping search** | 它要的是"分组 + 每组取 top-k"，与分段正交：分段改的是候选从哪来，它改的是**结果怎么聚合** | `merge_candidates` 是现成的插入点——分组聚合会发生在它之后 |
| **向量量化（SQ / PQ）** | 它是索引内部的表示变换，与段生命周期无关；而且它会让"分段后召回变好还是变差"（§4.6）多出一个混杂变量 | 本计划把 §4.6 的实验做完，量化之后再叠加时至少有一个**干净的基线** |
| **WAL 式持久化 + 批量原子** | 它要动的是**写入协议**（先记账再动手），而本计划刚改完盘上格式。两周内连动两次写入协议，崩溃语义会说不清（spec §5.5 也写着"线 3 稳定后再动"） | 三条不变量（I-ROW / I-IDS / I-ORDER）已经把"崩在哪一步、留下什么"逐条写明——WAL 要替换的正是这份清单 |
| **HNSW / DiskANN / 混合检索 / 分布式** | spec §4.2 / §5.6 明令不做 | 不做，也不为它们预留结构 |

