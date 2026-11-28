# 三条「引擎已在、只差接线」的命令：`mm-snapshot` / `mm-stats` / `mm-config`（子项目 1.5）

> **状态**：待实施（本文件先于代码落盘；实施顺序见同名 plan）。
> **上位**：`docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`（本轮从 `D-73` 起）。
> **前一份 spec**：`docs/superpowers/specs/2026-11-04-sentidb-three-models-export.md`（子项目 0.5，已收口：注册表 36 / 19 条 `mm-*`）。
>
> ⚠️ 本文件**不写 `文件:行`**（本仓的规矩：注释与断言里不钉行号，计划里同理）。定位一律用**函数名 / 常量名 / 语句原文**。
> ⚠️ 引用 `DECISIONS.md` 一律写两位形式：`D-43` / `D-54` / `D-72`。

---

## 1. 问题：这个项目最大的缺口是**入口**，不是能力

一份独立审计（只读、逐条实测）的结论：以下三处**引擎早就实现好了**，而 `cli.py` 里 `git grep` 命中 **0**。也就是说用户今天根本碰不到它们。

| 引擎方法 | 今天的状态 | 代价 |
|---|---|---|
| `MultiModelStore.snapshot(target)` | 实测产出 **20 个文件**的完整可打开副本（重开 `head=3 / live answer=4` ✅）。设计很讲究：`os.link` 共享已封存段的 inode、可追加文件按 `lengths` 只拷已提交段、`commit.json` **最后**落、`SNAPSHOT.json` 强制 `recover="report"` 禁写、失败不留半成品 | 库是**单进程独占锁**（`DataDirLock`）⇒ 连「停机 `cp -r`」都不安全（拷到一半的 `lengths` 与文件长度对不上，开库即 `Corrupt`）⇒ **今天零备份手段** |
| `edge_count` / `node_count` / `vector_rows` / `vector_dead_records` / `version_index_size` / `orphan_tail_bytes` / `column_statistics` / `committed_at` / `temporality_gaps` | `mm-info` 只打 **8 行**（库路径 / `store_id` / `head` / `next_seq` / 各 kind 活行 / 索引数）；上面这些**全部** `cli.py` 命中 0 | 「这个库现在到底长什么样」只能靠读源码或自己写脚本 |
| `appdb.config_get` / `appdb.config_set`（5 个键） | 配额阈值（`quota.cmd.per_day=500` 等）**只能手改 `sqlite3`** | spec 自己的判据 A11 要求「改 `config` ⇒ 立刻反映」，而**没有一条命令能改它** |

**所以本子项目的目标不是新能力，是三条门面**：把已经实现好的东西接出来。**引擎一行不改**（`multimodel.py` / `appdb.py` 的公开方法签名与行为都不动）。

---

## 2. 目标与非目标

**目标（本轮全部做完）**

1. `mm-snapshot --store DIR --out DIR [--force]`：整库冷备（**唯一**安全的备份手段）。
2. `mm-stats --store DIR [--kind KIND] [--commits] [--json]`：结构读数**一次打全**。
3. `mm-config --list | --set KEY VALUE`：读写 `app.db` 的 5 个阈值（**仅 admin**）。
4. 注册表 **36 → 39**（19 条 `mm-*` → **22** 条；doc 17 条不变），六处清单一轮改到 39。
5. 新增一个变异脚本（**25 条真变异 + 1 条反向 canary**），`MUTATION_SCRIPT_COUNT` **47 → 48**。
6. 新增 `D-73` / `D-74` / `D-75`（主表 + 分级表各登记一次）。

**非目标（明写，别在实施时顺手扩）**

* **不改引擎**：`snapshot()` 的 `--force` 由 **CLI** 实现（引擎的「目标非空 ⇒ `ValueError`」一个字不改——那是它的安全契约）；`mm-stats` 不新增 store 方法；`mm-config` 不新增 `appdb` 函数。
* **不做增量备份 / 备份轮转 / 远端存储**：`snapshot` 是一次全量冷备。
* **不做 Web 控制台入口**：`web_mm.py` 的 19 条命令包装不在本轮（子项目 1 的范围）。
* **不改 README**：README 的 `mm` 各节由 `tests/test_readme_mm_commands.py` 抽命令真跑，加节需要同步夹具；本轮六处清单里**没有** README，不顺手改（登记在 §7）。
* **不删 `mm-info`**：`mm-stats` 是它的**超集**，但 `mm-info` 的 8 行读数被既有判据钉着（R3 的「空库不多出段文件」），删它就是改既有契约。

---

## 3. 命令契约

### 3.1 参数表

三条都带 `--app-db`（`mm-*` 一律要求登录，身份从 `<app-db 目录>/.sentidb/<principal_id>.session` 解析），**都没有** `--data-dir`（那是 doc 库的库域）。**三条都没有 `--embedding`**（一个向量都不读）。

| 命令 | 必填 | 可选 | 说明 |
|---|---|---|---|
| `mm-snapshot` | `--store DIR`、`--out DIR` | `--app-db PATH`、`--force` | `--out` 不存在 ⇒ 新建；存在且**空** ⇒ 允许；存在且**非空** ⇒ **3**（除非 `--force`） |
| `mm-stats` | `--store DIR` | `--app-db PATH`、`--kind KIND`、`--commits`、`--json` | `--kind` 只过滤**列直方图**那一段；`--commits` 追加「seq → 入库时间」表 |
| `mm-config` | `--list` **或** `--set KEY VALUE`（恰好一个） | `--app-db PATH` | **没有** `--store`（见 §6.1）；`--list` 与 `--set` 都**仅 admin** |

### 3.2 `mm-snapshot`：把「当前已提交状态」拷成一个独立目录

**顺序钉死（顺序本身就是判据）**：

1. **`--out` 的全部检查排在开库之前**——非空且没 `--force` ⇒ **3**，此时源库**一个字节都没被碰过**（连打开都没有）。先开库再判空，会在"用户只是敲错参数"的情况下先跑一次 `_recover`（可能截掉孤儿尾巴）。
2. 三道**目标与源的关系**闸（都在开库之前）：
   * `--out` 与 `--store` **同一个目录** ⇒ 3（快照写进自己）；
   * `--out` 是 `--store` 的**祖先** ⇒ 3（`--force` 会把源库整个删掉）；
   * `--out` 在 `--store` **内部** ⇒ 3（快照文件会混进源库的提交点视野）。
3. `--out` 存在且**不是目录** ⇒ 3。
4. `--force` 且目标非空 ⇒ **先 `rmtree` 目标**（打印一行说明），再走引擎；没有 `--force` 时**一个文件都不删**。
5. `_open_mm_store(args)`（唯一库打开入口：含 `--store` 存在性 + 登录后的模型校验；正常打开**持有目录锁**，`snapshot()` 复用它）。
6. `store.snapshot(target)`；`finally: store.close()`。
7. 引擎的 `RuntimeError`（"没有持有目录锁" ⇒ 典型来源：在**快照上再快照**，快照由 `SNAPSHOT.json` 强制 `report` 打开）⇒ 归一成 **1**，消息照抄引擎那句并给出下一步（"从正常打开的源库上做，或直接文件系统复制一份快照"）。**不许**让 `RuntimeError` 穿出 `main()`（本仓第三次踩「绝不吐 traceback」）。

**输出**（默认形态，人读）：

```
# 快照完成：<out>
# 源库：<store>（store_id <源库 id>）
head：3  next_seq：4
活行 answer：4  …（每个 kind 一行）
# 快照 store_id：<快照 id>（与源库的 <源库 id> **不同**——store_id 按库的绝对路径算）
# 用它：要么把整个目录放回 --store 的原路径，要么配一个新的 app.db（`mm-account --init` + `mm-login`）——同一个 app.db 的 session 绑的是**库身份**，打不开另一个 store_id
# 打开它：MultiModelStore("<out>")（SNAPSHOT.json 强制 recover="report"，禁写）
# 快照**不带派生索引**（idx-*.btree 不拷）：读会退化成扫描、答案不变；要索引就在**副本**上重建（副本里删掉 SNAPSHOT.json 再 rebuild_indexes()，因为快照自己带标记、打开即禁写）
# 恢复：把整个目录拷回 --store 的位置即可（快照本身就是自洽的库）
```

**两行不是装饰**（见 §6.9）：

* `# 快照 store_id：…` 说的是**快照自己的**身份。`store_id = sha256(库的绝对路径)[:12]` ⇒ 快照换了路径就换了身份，而 `app.db` 的 session 绑的是身份 ⇒ 拿同一个 `app.db` 去开快照，用户看到的是一段讲 session 绑定的长错误。输出必须给出**新** id 与两条出路（放回原路径 / 配一个新 `app.db`），**不许**把源库的 id 说成快照的。
* `# 快照不带派生索引…` 说的是"慢"不是"坏"：`idx-*.btree` 不拷，读退化成扫描、答案不变；而快照自己带 `SNAPSHOT.json`（打开即禁写）⇒ 要索引只能在**副本**上重建。

**只读**：源库的 `head` 与 `audit` 行数跑前跑后不变；`snapshot()` 不写源库任何字节。

### 3.3 `mm-stats`：结构读数一次打全

**默认形态**（人读；**不含任何 JSON 行**——与 `mm-history` 的 `--json` 同一套纪律，那是先例）：

```
库路径：<path>
store_id：<12 hex>
head：3  next_seq：4
活行 answer：4  …（每个 kind 一行）
索引数：13
实体行：4（活 3 · 删 1）
边：2（follow）  节点：3
向量行：4（活 3 · 死 1）
版本索引：3 组  孤儿尾巴：0 字节
时态差异：无
列直方图（13 列）：
kind    column         n_rows  n_distinct  形态
answer  voteup_count   3       1           取值 {500: 3}
…
# 机器可读形态加 --json（只输出 JSON；与上面的读数同一份）
```

* `--kind KIND` ⇒ **列直方图只列这个 kind**（其余结构读数是全库的，不裁）；`KIND` 不是这个库的一类 ⇒ **3** 并列出 `store.kinds()`（与 `mm-relational` 同一句口径）。
* `--commits` ⇒ 追加一段（在列直方图之后、提示行之前）：

```
# 提交时间（seq → 入库时间；与 `mm-history` 的「入库时间」列同一格式）
seq  入库时间
1    2026-11-05T15:00:00+08:00
2    …
```

  口径：`seq` 从 1 到 `store.head`，`committed_at(seq)` 为 `None` 的号**跳过**（提交点允许空洞——号可能跳）；时间用**唯一那个**格式化口 `_fmt_time`（`Asia/Shanghai`，带 `+08:00`）。`head=0` ⇒ 打 `# 暂无提交（head=0）`。
* `--json` ⇒ **只有** JSON（单行、`sort_keys`、`json.loads(stdout)` **整体**可解析）。键：

```json
{"store": "...", "store_id": "...", "head": 3, "next_seq": 4,
 "kinds": {"answer": 4}, "indexes": 13,
 "edges": 2, "relation": "follow", "nodes": 3,
 "vector_rows": 4, "vector_live": 3, "vector_dead": 1,
 "version_index_size": 3, "orphan_tail_bytes": 0,
 "temporality_gaps": [],
 "commits": [{"seq": 1, "committed_at": 1793846194}],
 "statistics": {"n_docs": 4, "n_live": 3, "n_deleted": 1,
                "sources": {"answer": 3},
                "columns": [{"kind": "answer", "column": "voteup_count",
                             "n_rows": 3, "n_distinct": 1, "integral": true,
                             "values": {"500": 3}, "edges": [], "counts": []}]}}
```

  `commits` 在**不给** `--commits` 时也照出（JSON 是完整读数；`--commits` 只影响人读形态），这是"机器形态一份、人读形态分两段"的取舍，写死在这里以免实施时两说。

**空库（0 条）**：`head=0`、各计数为 0、列直方图 0 列、`时态差异：无`，退 **0**，**不报错**。

**只读（两半，缺一不可）**：

* 结构读数走**正常打开**的句柄（拿目录锁 ⇒ 有别的进程在写时退 2，不是读一份撕裂的状态）；
* **统计采集**（`column_statistics()`）走一个 `recover="report"` 的**第二句柄**。理由：采集器 `optimizer.stats.collect_relational` 会逐 kind `all_rows(kind)`，而 `_rows_of()` 是 `create=not p.exists()` ⇒ 在**空库**上会懒建 6 个 0 字节的 `<kind>.rows`（`mm-info` 的 R3 就是这个洞，当时只修了 `live_rows`）。report 模式的 `_rows_of()` 对缺段返回 `_AbsentRowSegment`（只回答 0 行、**不建文件**）⇒ 采集器零副作用。两个句柄都在同一个 `try/finally` 里关。

### 3.4 `mm-config`：`app.db` 的 5 个阈值

* `--list`：按 `appdb.CONFIG_DEFAULTS` 的**声明序**逐行打 `键  值`，末尾汇总 `# 共 5 个键`。键集合**从 `CONFIG_DEFAULTS` 算出来**，不写死（写死就会有一天与 `seed_config` 分叉）。**只读**：不写审计、不 `commit`。
* `--set KEY VALUE`：
  * `KEY` 不在 `CONFIG_DEFAULTS` ⇒ **3**，消息**列出可用的 5 个键**（"不认识的键"与"可用的有哪些"必须一起给，否则用户只能去读源码）；
  * `VALUE` 不是十进制整数 ⇒ **3**（`int()` 的 `invalid literal` 不点键名，必须自己包一句）；
  * `VALUE` 不在 `0 .. 2**63-1` ⇒ **3**（与 `appdb.config_int` 的读侧同一区间：写侧放进一个读侧必炸的值，等于给下一次命令埋一颗雷）；
  * 通过 ⇒ `appdb.config_set`（幂等、自己提交）+ **写一行审计**（`cmd="mm-config --set"`，`note` 记 `旧值 → 新值`）。写命令写审计（`D-59 ⑧` 的反面：读命令不写审计）。
  * 打印 `# 已设置 <key>：<旧> → <新>（下一次命令立刻生效：阈值每次从 config 读，不缓存）`。
* `--list` 与 `--set` **都不给**、或**都给** ⇒ **3**（"一次只做一件"；与 `mm-quota` 的 `--all` / `--principal` 同一条裁定）。
* **仅 admin**（两个模式都拦）：非 admin ⇒ **3** + 消息含「权限」。判定用 `_require_admin`（查**库里的 role**，不是 session——降级要立刻生效）。

---

## 4. 判据（每条都要能说出"改错哪一行会红"）

### 4.1 `mm-snapshot`（S1–S7）

| # | 判据 | 红了长什么样 |
|---|---|---|
| **S1** | 快照目录重开后 `head` / `next_seq` / **各 kind 活行数** / 行内容 / 向量行数 与源库**逐项相同**；`MultiModelStore(快照)` 打开 rc=0；`verify().structural == ()`，且**所有** `gaps[].missing ⊆ {"index:*"}`（缺的只许是**派生索引**，不许缺行 / 向量 / 图）；每条实体的缺口**恰好**是 `(PK_COLUMN,) + 声明的二级索引`；源库自己 `verify().ok`；**一个真实读操作**在快照上出结果（`mm-relational --kind answer --limit 3` rc=0、数据行与源库逐行相同） | 拷漏一段 ⇒ 开库 `Corrupt` / `structural` 非空 / 出现实体级缺口；`snapshot()` 只拷 rows 不拷 vectors ⇒ `missing` 里出现 `vector:*` ⇒ 红；`mm-relational` 读不出那 3 行 ⇒ 红。⚠️ **`verify().ok` 不能断**：引擎显式不拷 `idx-*.btree`、快照又被标记禁写 ⇒ 缺口补不上，`ok` 必然为假（见 §6.7） |
| **S2** | 快照目录里 `SNAPSHOT.json` 存在、内容含 `"opens_with": "report"`；**缺省**参数打开它（不传 `recover=`）也**禁写**（`put_row` 抛） | 引擎不写标记 ⇒ 缺省打开会 `_recover` 截共享 inode 的活库字节（D-43）；这条由 `tests/test_snapshot.py` 既有判据 + 本命令的"重开后禁写"一起钉 |
| **S3** | `--out` 非空且**没** `--force` ⇒ **3**，且**源库零字节变动**（比文件 `(size, mtime_ns)` 集合）与目标目录**原样**（一个文件都没删） | 不判空（让引擎抛）⇒ 退 1 而不是 3；先开库再判 ⇒ 源库 mtime 变；`--force` 被当成缺省 ⇒ 目标被清空 |
| **S4** | `--out` 与 `--store` 同一个目录 / `--out` 是源库祖先 / `--out` 在源库内部 ⇒ **3**，且源库完好 | 漏一道 ⇒ `--force` 把源库删了（数据全灭）或快照混进源库 |
| **S5** | `--out` 存在且是**文件** ⇒ **3** | 漏判 ⇒ 引擎的 `ValueError` 变成 1，或 `mkdir` 抛 `FileExistsError`（非整数码穿出） |
| **S6** | `--force` 且目标非空 ⇒ **0**，目标变成一份**新**快照（旧文件不残留），且重开读数与源库相同 | `--force` 不清空 ⇒ 引擎抛 1；清了但没重拷 ⇒ 读数不同 |
| **S7** | 在**快照上**再跑 `mm-snapshot` ⇒ **1**（不是 traceback、不是 3），消息含"目录锁"与下一步；源快照零字节变动 | 不接 `RuntimeError` ⇒ traceback（`main()` 只接 `ValueError` 族）；吞成 0 ⇒ 假成功 |
| **S8** | 只读源库：跑前跑后源库 `head` 与 `audit` 行数不变；`--out` 非空失败那次连**开库都没发生**（用 `--store` 指向一个**不存在**的目录 + 非空 `--out`：先报的是 3 而不是"store 不存在"的 1） | 顺序反了 ⇒ 报 1 |
| **S9** | 输出说清"快照是**另一个库身份**"：`# 快照 store_id：` 那一段的**值** == `appdb.store_id(快照目录)`（且**不是**源库的 id，两者按路径算必然不同）；输出里有两条出路（放回原路径 / 配一个新 `app.db`）与"派生索引不拷 ⇒ 读退化成扫描"那句 | 拿源库的 `store_id` 顶上去 ⇒ 值那段红；不打印"用它"那句 ⇒ 两条出路那句红；不说索引 ⇒ 最后一句红（用户会把"慢"读成"坏"） |

> **S8 的后半句是"顺序判据"**：两条错都发生时先报哪一条，是**可观测**的契约。`--out` 非空 ⇒ 3 必须排在 `_open_mm_store`（`_require_store_dir` 的 1）之前。

### 4.2 `mm-stats`（T1–T8）

| # | 判据 | 红了长什么样 |
|---|---|---|
| **T1** | 删 1 条实体（`delete_many`）后：`n_deleted` **+1** 且 `vector_dead` **+1**（两个数都要动） | 只动一个（死行数写死 0 / `n_deleted` 用 `n_live` 冒充）⇒ 另一个不变 ⇒ 红 |
| **T2** | `--kind answer` ⇒ 列直方图**只有** `answer` 的行；不给 `--kind` ⇒ `answer` 与 `user` 都在；`--kind nosuchkind` ⇒ **3** + 列出这个库的 kind | 过滤失效 ⇒ `user.*` 混进 `--kind answer`；未知 kind 当"全部" ⇒ 0 而不是 3 |
| **T3** | `--commits` 的 `seq → 入库时间` 与 `mm-history` 的「入库时间」列**逐行一致**（同一个库、同一个 key、同一批 seq） | 用裸 epoch / 另一个时区 ⇒ 与 `mm-history` 逐字不同 ⇒ 红 |
| **T4** | `--json` ⇒ 整份 stdout `json.loads` 成功且键齐全（§3.3 的键一个不少）；**默认形态**里**没有**可解析成 JSON 的行（`json.loads` 整份失败、逐行也没有以 `{` 开头的行） | 默认形态附带一行 JSON ⇒ 脚本必须切最后一行（`mm-history` 已经栽过，D-67）；`--json` 混表格 ⇒ `json.loads` 失败 |
| **T5** | 空库（0 条，`create_multimodel_store` 之后直接关）⇒ **0**、各计数 0、不报错；**且盘上不多出任何文件**（空库开跑前只有 `LOCK` / `commit.json` / `schema.json`） | 采集走可写句柄 ⇒ 多出 6 个 0 字节 `<kind>.rows` ⇒ 红（R3 同一个洞） |
| **T6** | 结构读数与引擎逐项一致：`edges` / `nodes` / `vector_rows` / `vector_dead` / `version_index_size` / `orphan_tail_bytes` / `temporality_gaps` 与同一进程里直接调引擎方法的结果相同 | 某一行写死 0 / 抄错方法 ⇒ 红 |
| **T7** | `head=0` 且给 `--commits` ⇒ 打「暂无提交」、退 0（不是空表也不是报错） | `range(1, head)` 的 off-by-one 让 `head=1` 空表 ⇒ 红（用 `head=1` 的库钉：必须有 1 行） |
| **T8** | `--json` 两次运行**逐字节相同**（同一份库、无时间戳） | 把 `analyzed_at` 打进 JSON ⇒ 两次不同 ⇒ 红 |

> **T7 的口径**：`head=1` 的库必须有**恰好 1 行**（`seq=1`）；`head=0` 的库必须有「暂无提交」。`range(1, head)` 与 `range(1, head + 1)` 在这一对上分得开。

### 4.3 `mm-config`（C1–C7）

| # | 判据 | 红了长什么样 |
|---|---|---|
| **C1** | `--set quota.cmd.per_day 2` 之后，第 3 次 `mm-ws-add`（主库没有的实体 ⇒ 转申请）⇒ **3** 且消息含「配额不足」；`--set` 回 500 ⇒ 恢复 0 | 阈值写死 / 改了不生效（缓存）⇒ 第 3 次仍 0 ⇒ 红；`mm-config --set` 不真写 ⇒ 同上 |
| **C2** | 非 admin（bob）跑 `--list` 与 `--set` ⇒ 各 **3** + 消息含「权限」 | 漏 admin 门 ⇒ 0（普通用户能改自己的配额）⇒ 红 |
| **C3** | 未知键 ⇒ **3** + 消息里**列出 5 个可用键**（逐个点名，不是"见文档"） | 照写 ⇒ `config` 多一个没人读的键 ⇒ 0；只报"不认识"不列可用 ⇒ 用户只能读源码 |
| **C4** | 值不是整数（`abc` / `1.5` / 空串）⇒ **3**；负数 / `2**63` ⇒ **3** | 兜底成 0 / 让 `config_int` 在**下一次命令**才炸 ⇒ 红 |
| **C5** | `--list` 打出的键与 `appdb.CONFIG_DEFAULTS` 的 5 个**完全一致**（不多不少，顺序按声明序） | 写死 4 个 / 多打一个 `quota.cmd.total` ⇒ 红 |
| **C6** | `--list` 与 `--set` 都不给 / 都给 ⇒ **3** | 缺省成 `--list` ⇒ 0（"我什么都没说，它却打了一张表"） |
| **C7** | `--set` 写**恰好一行** `audit`（`cmd="mm-config --set"`、`note` 含旧值→新值）；`--list` **不写**审计 | 不写审计 ⇒ 阈值被谁改过永远查不到；`--list` 也写 ⇒ 读命令写审计（`D-59 ⑧`） |

---

## 5. 注册表与六处清单：36 → 39

| 处 | 位置 | 现在 | 本轮 |
|---|---|---|---|
| ① | `add_parser` 计数 | 36（19 + 17） | **39**（**22** `mm-*` + 17 doc） |
| ② | `set_defaults(handler=…)` | 36 | **39**（三条各一处） |
| ③ | `main()` 的「可用：…」 | 36 个名字 | **+3** |
| ④ | 模块 docstring：名字分档 + 中文数字 | 「**三十六**个子命令」 | 「**三十九**个子命令」；三条新命令各归"不需要 Embedding"那一档并写明"一个向量都不读" |
| ⑤ | `epilog` 两段 | 「**十九**条 mm-*」 | 「**二十二**条 mm-*」；三条名字加进"参数表里没有 `--embedding`"那段（并说清 `mm-snapshot` / `mm-stats` 读的是 `--store`、`mm-config` 读的是 `app.db`） |
| ⑥ | `tests/test_cli.py` 的 `names` 与 `without_embedding` | 36 / **27** 项 | 39 / **30** 项 |

**`without_embedding` 的算法**（口径是"**参数表里有没有 `--embedding`**"，测试按 `action.dest != "embedding"` 算，**不是**"会不会用到模型"）：

* 现在 27 项 = 11 条 doc（`analyze` / `explain` / `relational` / `events` / `timeline` / `docs` / `rebuild` / `delete` / `migrate` / `segments` / `compact`）+ 16 条 `mm-*`（`mm-history` / `mm-account` / `mm-login` / `mm-logout` / `mm-workspace` / `mm-ws-add` / `mm-ws-remove` / `mm-request` / `mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete` / `mm-info` / `mm-audit` / `mm-quota` / `mm-relational` / `mm-graph`）；
* 三条新命令的参数表里**都没有** `--embedding`（`mm-snapshot` / `mm-stats` 读盘上已提交的字节，`mm-config` 只读 `app.db`）⇒ **27 → 30**。

**`tests/test_authz.py`**：

* `MM_WITHOUT_CORPUS`：**`mm-config` 进**（它只读写 `app.db` 的 `config` 表，不打开语料库——与 `mm-quota` / `mm-audit` 同一格）；`mm-snapshot` / `mm-stats` **不进**（两条都必填 `--store`）。⚠️ 这一条与交接书里「三条都带 `--store`」冲突，见 §6.1。
* 未登录清单：三条**各加一行**（`mm-` 一律要求登录；`mm-snapshot` 要 `--out`、`mm-stats` 要 `--store`、`mm-config` 要 `--list`）。

---

## 6. 冲突与已知边界（登记，不在本轮解决）

### 6.1 `mm-config` 没有 `--store`（与交接书的一句冲突）

交接书写「三条都带 `--store` ⇒ 三条都不进 `MM_WITHOUT_CORPUS`」，而它自己给的语法里 `mm-config` 只有 `--list | --set KEY VALUE`。**两句话只能选一句**：

* 给 `mm-config` 挂一个**没人读的** `--store`，正是 `test_authz.py` 自己点名的洞（"挂一个没人读的参数"）；
* `mm-config` 读写的是 `app.db` 的 `config` 表，**与 `mm-quota` 同一张表、同一个 `app.db` 绑定**，而 `mm-quota` 没有 `--store`。

**裁定**：`mm-config` **不挂** `--store`，**进** `MM_WITHOUT_CORPUS`（4 → 5 项）。这是本子项目与交接书唯一的**契约偏差**，已登记为 `D-75`，并在完成报告里点名。语义上它与 `mm-quota` / `mm-audit` 是同一格（"只动旁路库"），不是"需要语料但没有 `--store`"。

### 6.2 `mm-snapshot --force` 的语义

引擎的 `snapshot()` **拒绝非空目标**（`ValueError`），且没有 force 形参——那是它的安全契约，**不改**。所以 `--force` 由 CLI 实现：**先 `rmtree` 目标**（只在 §3.2 的四道关系闸全过之后），再让引擎"新建目录"。语义写死：**`--force` = 我要用这次快照替换那个目录里的一切**。没有 `--force` 时 CLI 一个文件都不删（S3 的"目标原样"就是钉这一条）。

### 6.3 `mm-stats` 为什么要两个句柄

见 §3.3 的"只读（两半）"。**不新增 store 方法**是硬约束（本轮是"接线"，不是"造引擎"）；`recover="report"` 正是引擎为"一个字节都不写"准备的那条路（`D-43` 的同一套机制）。代价：`MultiModelStore(` 在 `_open_mm_store` 里从 **2 处变 3 处**，`tests/test_authz.py` 数的是"每处构造**所在的函数**"，仍然全部落在这一个函数里 ⇒ 判据不红（但 docstring 里"恰好两处"那句话要改成"三处"并写明第三处的用途）。

### 6.4 `mm-stats` 不打印 `analyzed_at`

`Statistics.analyzed_at` 是采集时刻的 ISO 时间戳。**不进 JSON、不进默认形态**：`--json` 两次运行逐字节相同是契约（T8），一个墙钟字段会让它每次都不同，而"读数一样"才是脚本能 diff 的东西。

### 6.5 快照上再快照 ⇒ 1（不是 0、不是 3）

`snapshot()` 要求复用开库时那把目录锁；快照由 `SNAPSHOT.json` **强制** `report` 打开（不取锁）⇒ 在快照上再快照会 `RuntimeError`。**码取 1**：这是**数据状态**（"你指的这个库是只读快照"），与 `_require_store_dir` 的"路径不存在"同一档（D-52 ②）；3 是"命令行写法错，重试无用"，而这里换个 `--store` 就能做。

### 6.6 不在本轮：README / Web 控制台

`README.md` 的 `mm` 各节由 `tests/test_readme_mm_commands.py` **从 README 抽命令真跑**；加三条命令的节需要新夹具（`mm-snapshot` 要一个 `--out`、`mm-config` 要一个 admin `app.db`），且六处清单里没有 README ⇒ **不顺手改**，登记在这里。`web_mm.py` 同理（子项目 1 的 19 条包装）。

### 6.7 快照的 `verify().ok` **不可能**为真（交接书判据的订正）

交接书写「用 `MultiModelStore(快照目录)` 打开 rc=0，且 `verify().ok`」。实测：`snapshot()` **显式不拷** `idx-*.btree`（"读路径允许没有索引、答案不变"是它的设计），而 `verify()` 会把每个缺的索引逐条报成 `index:<列>` ⇒ **任何带索引的库**（默认 schema 就有 12 个），快照的 `verify().ok` 都是 **False**。这不是缺陷，是 `snapshot()` docstring 写死的行为，而本轮**不改引擎**。

**订正后的判据**（S1）：① 实体级缺口 0（缺的**只有** `index:*`）；② 每条实体的缺口**恰好**是 `(PK_COLUMN,) + 该 kind 声明的二级索引`（`indexed_columns()` **不含主键索引**，而 `verify()` 查的是 `(PK_COLUMN,) + 声明的二级索引`——两处口径的差就是它）；③ `verify().structural == ()`（派生结构与事实来源对得上——这一条**独立**于"索引没拷"，`structural` 里出现的东西不是缺索引能解释的）；④ 源库自己 `verify().ok`（证明"不 ok"来自快照少索引，不是源库本来就坏）；⑤ **一个真实读操作**在快照上出结果：`mm-relational --kind answer --limit 3` rc=0、数据行与源库**逐行相同**（没索引 ⇒ 退化成扫描，答案不变）。原意（**快照是一份完整可用的副本**）由这五条保住，且比"ok"更可执行。

### 6.8 两条判据曾经是恒真（第③种形态），改法写死在这里

* **S4 的"同一目录"**：删掉那道闸会被"祖先"闸接住（`a.is_relative_to(a)` 为真）⇒ 只断退出码 = 3 时，**错误实现照样绿**。改成**逐闸断言它自己那句话**（"同一个目录" / "祖先" / "内部" / "不是一个目录"），并把三个路径闸都带上 `--force`（不带时"非空"闸会替它们报 3）。
* **S7 的"在快照上再快照"**：`main()` 的兜底元组里本来就有 `RuntimeError`（映射成 1）⇒ 只断"1 + 目录锁"时，删掉 handler 里那个 `except RuntimeError` 照样绿。改成断 handler **自己补的**那句"下一步 / 文件系统复制"。

### 6.9 快照的两条**已知限制**（登记，不在本轮解决）

**① 快照是另一个库身份（`store_id` 按绝对路径算）。** `store_id = sha256(库的绝对路径)[:12]` ⇒ 快照换了路径就换了身份，而 `app.db` 的 session 绑的是身份（`session.store_id`）⇒ **同一个 `app.db` 打不开快照**，报的是一段讲 session 绑定 / `at_seq` / `request.seq` 的长错误（三百字，离真实原因很远）。两条出路：把整个快照目录**放回 `--store` 的原路径**（身份不变），或者**配一个新的 `app.db`**（`mm-account --init` + `mm-login` 绑到快照的路径）。`mm-snapshot` 的输出必须把这件事说出来（S9）——这是本轮的**补空**，不是新契约。

**② 快照不带派生索引，读退化成扫描。** `snapshot()` 显式不拷 `idx-*.btree`（"读路径允许没有索引、答案不变"是它的设计），而快照自带 `SNAPSHOT.json` ⇒ 打开即 `recover="report"`、**禁写** ⇒ 在快照里 `rebuild_indexes()` 当场被 `_refuse_write` 拒。所以：**读得动，只是慢**（全表扫）；要索引就在**副本**上重建（副本里删掉 `SNAPSHOT.json` 再 `rebuild_indexes()`——副本的 inode 与活库不共享，删标记是安全的）。输出里那句"快照不带派生索引…"就是钉这一条（S9 的最后一段）。

---

## 7. 变异测量（25 条真变异 + 1 条反向 canary）

新脚本 `scripts/mutation_engine_export.py`，全部锚在 `src/sentidb/cli.py`（本轮**不改引擎** ⇒ 没有 `multimodel.py` 的锚点）。逐条见 plan 的变异锚点表。

**纪律（本仓反复栽过的四条）**：

1. **"变异被杀"要区分语义杀与崩杀**：看**失败消息**，不只看 `[KILLED]`。`TypeError` / SQL 里混 `#` / 测试自己的 `KeyError` / 替换文本里没写变异标记（`MUTANT NOT LOADED`）都不是判据成立。
2. **恒真有四种形态**：① 恒抛；② 双侧过滤后的 `set` 差集；③ 断言取的值在"正确实现"与"错误实现"下相同；④ 锚点钉在不会执行的代码上。
3. **每条判据都要能说出"改错哪一行会红"**；给不出 = 这条判据不存在。
4. **写完后手工套上变异跑一次那条用例**，确认它真的红（"判据写对了" ≠ "咬得住这个变异"）。

---

## 8. 完成标准

1. 注册表 **39**（22 `mm-*` + 17 doc）；六处清单同一份清单、同一个数；`test_the_subcommand_lists_agree_with_the_registry` 绿。
2. `without_embedding` **30**；`MM_WITHOUT_CORPUS` **5**（+`mm-config`）；未登录清单 **+3 行**。
3. S1–S8 / T1–T8 / C1–C7 全部有**实测读数**（不是"绿了"）。
4. 变异脚本：`--check` 全部 `OK`；完整跑一次，**25 条语义杀 + 1 条 canary 存活**，每条写清"语义杀还是崩杀"。
5. 全量：基线 `2929 passed / 3 skipped / 1 deselected` → 实测净增；干净 `git archive` 副本里 `X collected / Y passed / Z skipped`。
6. `--check`：**全部 48 个** `mutation_*.py`。
7. `DECISIONS.md`：`D-73` / `D-74` / `D-75` 主表 + 分级表各一次。
8. `git status` 干净；不许 `--amend`；`git add` 逐个列文件。
