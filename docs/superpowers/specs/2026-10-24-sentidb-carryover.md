# 裁定承接表（charter §4 / §7 → 六篇 spec）

- 日期：2026-10-24
- 状态：**索引**（不是裁定本体；裁定的权威在 charter，判据的权威在各自 spec）
- 为什么有这份：charter §0 纪律 2 要求"每条决定都写出能翻案它的度量"，而**六篇 spec 不可能把 charter 的每张表抄一遍**（抄了必然漂）。这份表把"裁定 → 落点 → 判据在哪一节"一次bind 死，**改动任一侧都要同步这里**。
- 维护规则：**新增裁定先加 charter，再加这里一行，再去 spec 里写判据**。三处缺一即视为未完成。

---

## 1. 不变式（§4.1）

| 编号 | 落点 | 判据承接 |
|---|---|---|
| I1 身份不带 seq | spec-1 §2.2 | "`seq` 在行上，不在身份上"；跨库/导出的身份表示见 spec-6 §4.5 |
| I2 一个提交点 | spec-1 §3.2、§10.2 | `AS OF 0` == 默认读（spec-1 §12-1）；**上限**"要并发写 ⇒ 换 WAL（重写）"由 charter 持有，spec 不重复 |
| I3 已提交 seq 单调/一名空间/不重用 | spec-1 §2.2（D-1/D-2） | K5"整个删除只让 `next_seq` 前进 1"（spec-2 §4.1） |
| I4 一库一嵌入 / 永不交叉 | spec-1 §8、spec-5 §7 | 跨库比较前**三条件**断言（`source_commit_seq` + 指纹 + `corpus_lineage`），spec-1 §8 末 |
| I5-a 字节永在（除 purge/重写） | spec-1 §4、**§11.1** | 重写后按 key 的 `(seq→内容)` 逐条相同（spec-1 §11.1-3） |
| I5-b 行号稳定 | **spec-1 §4.3** | 本 spec 新增；本轮"行号不变"，H10 后四本账重写 + `row_map_version` |
| I5-c 行号即身份（四本账） | **spec-1 §11.1** | 四本账一起重映射，逐条相同 |

## 2. 半可逆决定（§4.2）

| 编号 | 落点 | 判据承接 |
|---|---|---|
| H1 `commit_format 2` 六件事 | spec-1 §3.2 | 重开后同身份**不得两行活行**（spec-1 §12-3） |
| H2 `_DEL v2` + 文件头 | spec-1 §3.2 契约表 | 3 条旧格式（12 B）按新格式读**必须报错**（spec-1 §12-5） |
| H3 向量 `vector_dead.log`(born,dead) | spec-1 §4.2 | 向量的 (born,dead) 与行的 (born,dead) 逐条一致（spec-1 §12） |
| H4 重建等价两级 + 装载顺序规格 | spec-1 §3.4、**spec-6 §1.4** | 装载顺序规格**四条判据**（spec-6 §1.4）；"重建两次逐行相同"因 `sorted()` 恒真 ⇒ 只作烟测 |
| H5 `versions.log` 进 `lengths`、它才是真值 | spec-1 §6.2-2 | `committed_rows[kind] == Σ n_rows`（spec-1 §6.2-2 的对拍） |
| H6 `source_commit_seq` 进 `commit.json` + lineage 存清单 | spec-1 §8、**spec-6 §4.4** | 用 TSV 清单重算哈希 == 存储值（spec-6 §4.4） |
| H7 `vector_text` 声明式 + 每向量 sha | spec-5 §3.1 | 按 `vector_text_sha256` **能找回输入文本**（spec-5 §12-2） |
| H8 1:N（`n` + `key→list` + 杀全部 chunk） | spec-5 §4.2 | 每个身份 `n` 恰好 `0..k−1`；父行重写后旧 chunk 全死 |
| H9 memmap 零拷贝 + `matmul` | spec-5 §4.1 | top-k 与逐条 `_cosine` **集合相同、分差 ≤1e-5**（spec-5 §12-4） |
| H10 整库重写条款（四本账 + 换 inode） | **spec-1 §11.1** | 按 key 的 `(seq→内容)` 与墓碑集合逐条相同 |
| H11 `DataDirLock` 三点接线 | spec-1 §10.2 | 两进程同时开 ⇒ `BUSY`；快照也要锁（①②③④ 四条各自期望行为在 §10.2 表里） |
| H12 可见性水位 `committed_rows` | spec-1 §10.1、spec-3 §1.3 | 事务中途 `read_committed()` 看不到本批行；`delete_many` 补 `_begin`+`try/except` |
| H13 唯一序 = `(kind, _sort_key)` | **spec-3 §4.1**、spec-5 §2.0 | 与 `sorted(keys, key=_sort_key)` 逐条相同；外加"索引扫 vs 打分 tie 同序"一条（spec-5 §2.0 判据） |
| H14 `exhausted` / `pool_truncated` | spec-3 §4.2、§4.3 | 两种截断**分得开**；`k > n` 返 `min(k,n)` + `exhausted` |
| H15 `snapshot`（只 link 封存段） | spec-1 §8.1 | **活库再提交 N 次，快照字节与读数不变** |
| H16 完好性只对 raw（`zlib.crc32`） | spec-2 §5 | 抽 100 个一致；篡改一字节必须红并报文件名（spec-2 §9-1） |
| H17 成本常数按内核 | spec-2 §7.2 | `EXPLAIN` 估计与实测差 **< 2×** |
| H18 `purge` 条款（五步/执行七步） | **spec-3 §9**、spec-6 §6 | 旧目录在原子切换前**字节不变** |
| H19 新索引=追加 run；19 棵加前缀压缩 | **spec-5 §4.3**、spec-1 §9 | 新索引点查 ≤10 µs 且能进 `lengths`；`user.src_id` 单条 **≤60 B**；写入点清单（spec-1 §9） |

## 3. 可逆决定（§4.3）

| 编号 | 落点 | 判据承接（翻案度量） |
|---|---|---|
| R1 编码器梯队 + 指纹六字段 | spec-5 §7 | small 的主题 nDCG@10 < 0.6 ⇒ 升 base |
| R2 评估四类 + pooling + 单标注 + Δ | spec-5 §6.1–§6.4 | 主题类 **< 50 条** ⇒ 主指标不成立；Δ=0.10 且 CI 下界 > 0 |
| R3 两库对照 | spec-5 §9 | 单库 > 1 小时 ⇒ **已触发**，四库不做 |
| R4 只切 answer（ceil 口径） | spec-5 §3.3 | 切块后主题 nDCG@10 提升 **< 0.05** ⇒ 不切块 |
| R5 trigram + <3 字降级 | spec-5 §5.2 | 先记降级腿 own 读数，2 字召回 **< 0.3** ⇒ 上 2-gram |
| R6 三条时间轴 | spec-1 §7 | ρ ≥ 0.5 才允许用抓取时间排序；今天算不出来（全在同一窗口） |
| R7 `mm-` 前缀 + 六处清单 | spec-3 §10 | 六处漏一处即红 |
| R8 `order_contract`（不写 sort_key 列） | spec-6 §4.5 | DuckDB 按 `order_contract` 重排与分页**逐条相同** |
| R9 统计不参与 `AS OF` + `stats_seq` | spec-2 §7.1 | 后端选择差异**不能由基数解释** |
| R10 demo 走 CLI + 处置 `web.py` | **spec-4 §7** | 九步 CLI 跑完即合格；`mm web` 留 S2 要在报告里写明 |
| R11 发布三条 | spec-6 §5.1 | 平台许可明确允许再分发才发 |
| R12 权限在外围 | spec-3 §8 | 出现第二个使用者 ⇒ 引擎层收 `principal` |
| R13 `annotation` sidecar（只写条款） | spec-4 §5.2 | 实现成本 > 3 天 ⇒ 只留条款 |
| R14 归一化三件事（禁 NFKC） | spec-5 §3.2 | `contents` 的 distinct 36,209 与共用 235 **不变** |
| R15 `found_via` 可回填 | spec-6 §2.4 | 回填率 **≥65%**；不得出现 `'unknown'`（FK 会红） |

## 4. 缺陷（§4.4）

| 编号 | 落点 | 修法与判据 |
|---|---|---|
| D1 查询侧绕过 `embed_queries` | spec-5 §2.1 | 3 行 + 一条用例（查询侧走、文档侧不走）；**不用重建库** |
| D2 无锁 + 两处无条件截断 | spec-1 §10.2 | 同 H11 |
| D3 未提交可读 + `verify` 含本批 | spec-1 §10.1、spec-3 §1.3 | 中途读不到本批行；`delete_many` 反向半删不得出现 |
| D5 `.del` 不在 `lengths` | spec-1 §3.2 | 回滚后 `.del` 长度 == 提交点长度 |
| D6 边墓碑两头错 | spec-2 §2.3 | 三处调用点同改 + 全量/活**双向对拍** |
| D7 成本常数跨内核 | spec-2 §7.2 | `EXPLAIN` 差 < 2×；`690` 不许出现 |
| D8 `put` 字节不幂等 | spec-3 §3、§3.1 | 导两遍：第二次 `rows == 0`，行段与 `vectors.seg` 字节不变 |
| D9 `ok` 不含 `unverified` | spec-2 §3.4 | 门禁与退出码改用 `fully_verified` |
| D10 `contents` 无机制 | spec-2 §6 | 双向差集 + 计数恒等式 + 三表 id 不碰撞 |
| D11 加载器覆盖 bug | spec-6 §1.4 | `COALESCE`；`follower_count` 93,030→≈101,990；两列从 0→非零；重装不回退 |

## 5. 待定（§4.5）

| 编号 | 落点 | 现在 |
|---|---|---|
| P1 `HISTORY OF` 进 spec-1 | spec-1 §6.2 | 已展开：输出四字段 + `mm-history` + 版本 run 的键编码 |
| P2 `purge` 只写条款 | spec-3 §9、spec-6 §6 | 已展开：执行七步 + 四点必须齐 |
| P3 `annotation` 字段与保留期 | spec-4 §5.2、spec-6 §5.3 | 已展开：`annotation_set_hash` 序列化 + 数据集 `retention_until`；**标注自身的保留期并入数据集的** |

## 6. 不变量（§7 十六类）

落点全部在 **spec-2 §2**（逐条），补充七条在 **spec-2 §2.1**。这里只记"哪些已能跑"：

| # | 今天能跑？ |
|---|---|
| 1–2 | 能（但 #2 两头都错，见 spec-2 §2.3） |
| 3 | 开库那一刻才看（spec-2 §2.2） |
| 4 | 能（零悬空 + 例外登记，spec-2 §4.3） |
| 5、6、14、15、16 | 待建（判据已写在 §2 表里，标注"今天恒假/不可测"） |
| 7、8 | 待建（依赖 spec-1 §8/§9 与 spec-5 §4.3） |
| 9 | 能（8 条 FK + PRAGMA ON + `foreign_key_check` 空） |
| 10 | 能（spec-2 §6 三条判据） |
| 11 | 不能（今天恒假；回填 ≥65% 在 spec-6 §2.4） |
| 12 | 能（357 条） |
| 13 | 能（`articles` 93 行违反） |
| 补①–⑦ | spec-2 §2.1，每条带"今天什么状态" |

---

## 7. 这份表没承接的（如实登记）

| 项 | 为什么 |
|---|---|
| charter §4.1 各条的"**上限**"（何时必须整体换架构） | 它们是**架构级承诺**，写进 spec 会让 spec 变成第二份路线图 ⇒ **charter 独有** |
| charter §11 风险表 | 同上，属路线图 |
| `§2.3` 的勘误 E1–E9 | 勘误是历史记录，spec 引用修正后的说法即可 |

**判据**：本表每一行的"判据承接"列都指到**一个存在且非空的小节**；改 spec 时若删了那一节，这张表立即失效 ⇒ 应在 `verify`/文档检查里加一条"承接表指向的节存在"。

---

## 8. 开工顺序（v1 没钉死，两个 agent 会写出两种 Task 序）

**这一节是 plan 的骨架**，顺序不许自行调整；要改先改这里。

```
① 格式与契约（同一批，缺一即中间态有毒）
   T-a  vectors.ids 记录字段集（spec-1 §4.2）——它被 ①②③ 同时依赖
   T-b  _DEL v2（行 + 边，两极 version 字节）+ 墓碑写点挪到提交前   ← H1③ + H2
   T-c  versions.log（17 B 记录）+ versions-by-key.tsv
   T-d  vector_dead.log（20 B）+ 删 commit.json.vector_dead
   T-e  commit.json 三键（next_seq / committed_rows / source_commit_seq）
   ⇒ 五件**必须一起落**：`_DEL v2` 与 `.del` 进 lengths 分开做，中间的
     "4 B 旧格式 + 已进 lengths" 状态会让 `(len−4)%12` 校验对旧文件恒不成立。

② 读路径（依赖 ① 的全部字段存在）
   T-f  行级 born/dead 的取值：born 由 versions.log 的区间反查、dead 由 _DEL v2
   T-g  read_raw + AS OF（行 + 向量同判据）+ head/s=0 语义
   T-h  read_committed / read_uncommitted + uncommitted_rows（依赖 committed_rows）

③ HISTORY（依赖 ② 与 versions-by-key.tsv）
   T-i  mm-history + 四字段输出 + 演示库"只装过一次"夹具（依赖 D8 批次行）

④ 安全与运维（与 ② 并行即可）
   T-j  DataDirLock 三点接线 + 四条失效模式
   T-k  snapshot（只 link 封存段 / no-truncate 打开）
   T-l  索引前缀压缩（19 棵）+ 写入点清单

⑤ 重建（依赖 ①③ 与 spec-6 §1.4 的装载顺序规格）
   T-m  装载顺序规格 → D11 COALESCE → 重建一次（**同时**产出 vector_text 与版本行，
        不许为 spec-5 再重建第二次）
```

**钉死的几条先后**（有出处，不许改）：

| 顺序 | 出处 |
|---|---|
| 可见性水位依赖 H1 的 `committed_rows` | charter H12 |
| 崩溃矩阵必须在 H1 落地后**重算** | spec-2 §8.1 注 |
| H17（成本常数按内核）排在 H9（memmap）之后 | charter H17 |
| 装载顺序规格先于"重建等价"判据 | spec-1 §3.4 |
| `AS OF` 与 `HISTORY` 同批 | spec-1 §1 |
| `delete_many` 补 `_begin`/`try/except` 与 H1 同批 | spec-3 §1.3 |
| D11 与重建同批（否则覆盖率判据要重建两次） | spec-6 §1.4-3 |
| D1（查询侧 `embed_queries`）先于评估集冻结 | spec-5 §2.1 |

## 9. 局部待定（不阻塞 plan，写 Task 时现场定，一句话即可）

| 项 | 现场怎么定 |
|---|---|
| `schema.json` 没有列类型 | 写一张常量表（`*_count`/`created_at` 整数、`is_*` 布尔、其余文本），或给 `schema.json` 加 `types` 段 |
| `quota.subject` 取值 | 用 `observed_by` 原值（自报字符串），与 `audit.who` 同源 |
| 批次表落在哪 | `data/app.db`（与 `quota`/`audit`/`workspace` 同库） |
| `dangling_exception` 落在哪 | 同上，`data/app.db` |
| `pool_truncated` 的 N 默认值 | `N = max(1000, 10*k)` |
| `IN WINDOW` 边界 | 两端**闭**，`t1 > t2` 报 `USAGE` |
| `stats_seq` 落在哪 | `EXPLAIN` 输出的 `stats_seq` 键 |
| `budget` 的余数 | 余数并入 `user` kind |
| `suppressed` 的输入 | 取 `answers.is_collapsed`（`tasks` 表里没有这个信号） |
| `schema_version` 取值 | 初值 `1`，`schema.json` 形状变才 +1 |
| `cohort_id` | 主工作区用 `"main"` 字面量，其余 = `ws_id` |
| `truncated` 标志落点 | `vectors.ids` 每行（与 `n`/`text_sha256` 同层） |
| `revision` 字面量 | 取模型卡 commit hash，写进 `embedding` 段；取不到就写 `null` 并在 manifest 标 `unpinned` |
| 评估类任务的形态 | **不进 FAIL-first 门禁**：Task 只产出 `data/eval/*.json` 读数，门禁由报告判 |

---

## 10 补充篇与 2026-10-25 的六条裁定（本节是索引，不是裁定本体）

**新增一篇**：`docs/superpowers/specs/2026-10-25-sentidb-roles-and-workspace.md`
—— **角色 / 权限 / 工作区**的规范本体。它**不占六篇 spec 的编号**，是 **spec-3 §8** 与 **spec-4 §3.2 / §4** 的共同上位补充。

| 裁定 | 落点 | 判据承接 |
|---|---|---|
| D-21 身份进机制、授权留命令层（`--as` 作废） | charter §4.3-R12、spec-3 §8、补充篇 §2 / §4 | `spec-3 §8` 的两条判据（未登录 ⇒ `USAGE`；user 跑 `mm-corpus-delete` ⇒ 拒绝且三计数不变）、补充篇 §8 的 P1–P12 |
| D-22 `mm-` = 库域（`--store`） | charter §4.3-R7、spec-3 §10 | 六处清单守卫（`test_cli.py` 的 `names` / `without_embedding`） |
| D-23 `commits.log`（`seq` → 入库时间） | spec-1 §6.3、§7 | `commits.log` 四条判据、`updated_at` 缺则 `null` |
| D-24 角色与工作区模型 | 补充篇全文、spec-4 §3.2（`owner` 列） | 补充篇 §8 的 P1–P12；spec-4 的"个人工作区 ⊆ 主库"不变量 |
| D-25 配额记在"申请"名下 | spec-3 §7.1 | 补充篇 P10 |
| D-26 `mm-search` 不新增、并入 `mm-query` | spec-3 §13 | 六处清单（少一条命令） |
| **D-27 自审更正**（`mm-` 判据 / 不变量降级为写入守卫 / `request.ws_id` / `at_seq` 定义） | 补充篇 §3 / §5 / §6.1 / §7；本文件 §10 | 补充篇 §8 的 P4 / P6 / P7 / P8 |

> ⚠️ **D-27 覆盖了 D-22 与 D-24 的两处正文**（`mm-` 的判据、全称不变量）——上表里那两行按 D-27 读，**不要**照 D-22 / D-24 的字面实现。

**⚠️ 与 §8 的一处冲突**：§8 的 ⑤「重建」（T-m）已被 **D-09 整体移出 plan-1**（归 spec-6 的 plan）。本表不重复那条裁定，只在此点名，免得下一轮又照 §8 去排 T-m。
