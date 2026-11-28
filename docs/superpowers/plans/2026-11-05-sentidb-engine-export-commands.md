# 三条「引擎已在、只差接线」的命令：`mm-snapshot` / `mm-stats` / `mm-config`（子项目 1.5）

> **执行方式**：本计划由主控撰写，**一个 Task 一个提交**。
> 每步必须有**能红的行为判据**（charter §9 五原则），不许写成报告句。
> **写完一条判据必须能回答**："我把这一行改错，哪条用例会红？" 答不上来的，标「预期存活（等价变异）」+ 理由。

**Goal:** 把三处**引擎早已实现、`cli.py` 里 0 命中**的能力接出来——`mm-snapshot`（整库冷备）、`mm-stats`（结构读数一次打全）、`mm-config`（读写 `app.db` 的 5 个阈值）。注册表 **36 → 39**（`mm-*` **19 → 22**，doc 17 不变）。

**Spec（权威）:** `docs/superpowers/specs/2026-11-05-sentidb-engine-export-commands.md`
**上位:** `docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`
**前一份计划:** `docs/superpowers/plans/2026-11-04-sentidb-three-models-export.md`（子项目 0.5，**已收口**：36 / 十九条 / 27 项）

> ⚠️ 引用 `DECISIONS.md` 时一律写 **`D-43` / `D-54` / `D-72`** 这种两位形式。
> ⚠️ 本文件**不写 `文件:行`**：本仓的规矩是注释与断言里不钉行号（行号会随下一次改动漂），计划里同理——定位用**函数名 / 常量名 / 语句原文**。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `master` @ **`e47feac`**（开工前用 `git log -1` 再确认） |
| 工作树 | 干净 |
| 测试 | `python -m pytest -q -p no:cacheprovider` → **`2929 passed, 3 skipped, 1 deselected`**（约 540 s）。各 Task 的 `Expected` 一律记「当时基线 + 实测净增」，**绝对条数只作记录** |
| 注册表 | **36** 条 = **19** 条 `mm-*` + **17** 条 doc 库 |
| `DECISIONS` | 最大号 **`D-72`** ⇒ 本轮从 **`D-73`** 起，不许撞号 |
| 变异守卫 | `scripts/mutation_*.py` 实测 **47** 个 = **46 个真变异脚本 + 1 个 helper（`mutation_anchors.py`）**；`tests/test_mutation_anchors.py` 钉 `MUTATION_SCRIPT_COUNT = 47`。本计划新增 **1 个** ⇒ **48** |
| 变异闸门 | `--check` 会拒**空转变异**（去注释/空白后 `new == old`、锚点为空、变异体就是原文）；`REVERSE`/`空变异` canary 按名字豁免 |
| `src/` 铁律 | 不许出现 `MUT`、不许 import `scripts/`；`print` 只在 CLI 模块；不留临时文件 |
| **本机 `data/app.db` 是个目录** | 所以**别假设默认路径可用**；测 `mm-config` 一律自造临时 `app.db` |

### 本计划新建的三个文件

| 文件 | 载体 |
|---|---|
| `tests/test_engine_export.py`（新） | S1–S8 / T1–T8 / C1–C7 的**行为判据**（共用一份"语料库 + app.db"夹具） |
| `scripts/mutation_engine_export.py`（新） | **25 条变异体 + 1 条反向 canary**（`MS01–MS10` + `MT01–MT08` + `MC01–MC07` + `MXR01`） |
| `docs/superpowers/specs/2026-11-05-sentidb-engine-export-commands.md` | 本轮的 spec（已落盘） |

---

## ⚠️ 开工前必须知道的七处「spec 没写 / 实测与直觉不同」

**逐条核实过（读源码 + 探针，不是照抄 brief）：**

| # | 直觉 / brief 的写法 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| **①** | `mm-config` 三条都带 `--store` | **不成立**：brief 自己的语法里 `mm-config` 没有 `--store`；而 `test_every_mm_command_that_needs_a_corpus_takes_store` 要求"不在 `MM_WITHOUT_CORPUS` 里的 `mm-*` 必须有 `--store`" | `mm-config` **不挂** `--store`、**进** `MM_WITHOUT_CORPUS`（4 → 5）。登记为 `D-75`，报告里点名（与 brief 唯一的契约偏差） |
| **②** | `mm-stats` 直接调 `store.column_statistics()` | **实测**：采集器逐 kind `all_rows(kind)`，而 `_rows_of()` 是 `create=not p.exists()` ⇒ **空库上跑一次会多出 6 个 0 字节 `<kind>.rows`**（`mm-info` 的 R3 同一个洞） | 统计采集走 **`recover="report"` 的第二句柄**（`_AbsentRowSegment` 不建文件）；结构读数仍走正常句柄（拿目录锁） |
| **③** | `vector_rows` 是方法 | 它是 **property**（`store.vector_rows`，不是 `store.vector_rows()`）；`vector_dead_records()` 才是方法 | 接线时按实际形状调；T6 直接与引擎对拍 |
| **④** | `--out` 非空 ⇒ 3 就够 | 若"先开库再判空"，源库已经被 `_recover` 碰过（可能截孤儿尾巴），而判据要求"源库零字节变动" | **`--out` 的全部检查排在 `_open_mm_store` 之前**；S8 用"`--store` 不存在 + `--out` 非空"钉顺序（先报 3，不是 1） |
| **⑤** | `snapshot()` 的 `RuntimeError` 会自己变成退出码 | `main()` 只接 `ValueError` 族 ⇒ `RuntimeError` 会**穿出成 traceback** | handler 里接住、归一成 **1**（数据状态：这是只读快照），消息给出下一步 |
| **⑥** | `--commits` 打 `seq → 时间` 随便什么格式 | 判据要求与 `mm-history` 的「入库时间」列**逐行一致**；那是 `_fmt_time`（`Asia/Shanghai`，带 `+08:00`） | 用**同一个** `_fmt_time`；`seq` 从 1 到 `head`，`committed_at(seq) is None` 的号**跳过**（提交点允许空洞） |
| **⑦** | `--json` 顺手带上 `analyzed_at` 更完整 | `analyzed_at` 是墙钟 ⇒ 两次运行不同 ⇒ T8（逐字节相同）红 | **不进** JSON、不进默认形态（spec §6.4） |

**另有两处范围边界：**

> **`--force` 由 CLI 实现**：引擎拒绝非空目标且没有 force 形参（那是它的安全契约）。CLI 在四道关系闸之后 `rmtree` 目标，再让引擎新建目录。
> **`mm-info` 一个字不改**：`mm-stats` 是它的超集，但 `mm-info` 的 8 行读数被既有判据钉着（R3），删它就是改既有契约。

---

## Task 序（依赖见下表；**不许自行调整**）

| 批 | Task | 内容 | 依赖 |
|---|---|---|---|
| ① | **T-0** | spec + plan 落盘并提交（**先于代码**） | — |
| ② | **T-1** | `mm-snapshot`：`_cmd_mm_snapshot` + parser + 六处清单改到 **37 / 二十**（`without_embedding` 27 → **28**）+ S1–S8 | T-0 |
| ③ | **T-2** | `mm-stats`：`_cmd_mm_stats` + `_open_mm_store` 的 report 分支 + 六处清单改到 **38 / 二十一**（28 → **29**）+ T1–T8 | T-1（六处清单与未登录清单同一轮往后推） |
| ④ | **T-3** | `mm-config`：`_cmd_mm_config` + parser + 六处清单改到 **39 / 二十二**（29 → **30**）+ `MM_WITHOUT_CORPUS` 4 → 5 + C1–C7 | T-2 |
| ⑤ | **T-4** | 收口：`D-73`–`D-75` + 变异脚本完整跑 + 全量 + `--check` 全部 48 个 + 干净 `git archive` 副本 + 完成标准 | T-3 |

> ⚠️ **横切规则（每个"新增 `mm-*`"的 Task 都必须做，不许推给收口）**：
> 每加一条 `mm-*` 命令，**同一个 Task 里**就要同步 **六处清单**——`add_parser` 计数、`set_defaults(handler)`、`main()` 的"可用：…"、模块 docstring 的名字与**中文计数**、`epilog` 两段、`tests/test_cli.py` 的 `names` 与 `without_embedding` 两份**手写**清单——否则 `test_the_subcommand_lists_agree_with_the_registry` **立刻红**。
> 涉及的 Task：**T-1**（37 / 「三十七」/ `without_embedding` **28**）、**T-2**（38 / 「三十八」/ **29**）、**T-3**（39 / 「三十九」/ **30**）。
> ⚠️ **不许把计数留到 T-4**：漏改就当场红。T-4 **不是"再改一遍数值"**，而是**对账 + 全量 + 干净副本 + 完成标准**。

---

## Task T-0：spec 与 plan 落盘

**Files:** `docs/superpowers/specs/2026-11-05-sentidb-engine-export-commands.md`（新）、`docs/superpowers/plans/2026-11-05-sentidb-engine-export-commands.md`（新）

**步骤**

1. spec：问题（三处引擎方法 + 代价）、目标/非目标、三条命令契约（参数表 / 输出形态 / 退出码）、判据 S1–S8 / T1–T8 / C1–C7、六处清单 36 → 39、冲突与边界（§6）、变异纪律、完成标准。
2. plan：执行基线、七处"实测与直觉不同"、Task 序、每个 Task 的 步骤 / Files / 判据表 / 变异锚点。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| 两份文件都在 `docs/superpowers/{specs,plans}/2026-11-05-…` 下 | 放错目录 ⇒ 与既有 5 份的命名约定分叉 |
| plan 里 Task 序、依赖、"一个 Task 一个提交"三句齐 | 缺一句 ⇒ 执行者可以自行调整顺序（本仓反复栽过） |

---

## Task T-1：`mm-snapshot`（**整库冷备**：今天唯一的备份手段）

**为什么第一个做**：库是**单进程独占锁** ⇒ 连"停机 `cp -r`"都不安全（拷到一半的 `lengths` 与文件长度对不上，开库即 `Corrupt`）。`snapshot()` 早就写好了，**唯一缺的是门面**。

**Files:** `src/sentidb/cli.py`（`_cmd_mm_snapshot` + parser + 六处清单）、`tests/test_engine_export.py`（新）、`tests/test_cli.py`、`tests/test_authz.py`

**步骤**

1. **`_cmd_mm_snapshot(args)`**，顺序钉死（顺序本身是判据）：
   1. `target = Path(args.out).expanduser().resolve()`、`source = Path(args.store).expanduser().resolve()`；
   2. **四道关系闸**（都在开库之前）：`target == source` ⇒ 3；`source.is_relative_to(target)`（target 是源库祖先）⇒ 3；`target.is_relative_to(source)`（target 在源库内部）⇒ 3；`target.exists() and not target.is_dir()` ⇒ 3；
   3. **非空判据**：`target` 是目录且 `any(target.iterdir())` ⇒ 没 `--force` 就 **3**（消息点名 `--force`），有 `--force` 就 `shutil.rmtree(target)` 并打印 `# --force：已清空目标目录 <target>`；
   4. `store = _open_mm_store(args)`（唯一库打开入口；正常打开持锁）；
   5. `store.snapshot(target)`；接住 `RuntimeError` ⇒ 归一成 `ValueError`（**1**），消息照抄引擎那句 + 下一步（"从正常打开的源库上做；或者直接文件系统复制一份快照——副本本身就是自洽的"）；
   6. 打印：`# 快照完成：<target>`、`# 源库：<source>（store_id <源库 id>）`、`head / next_seq`、每 kind 活行、`# 快照 store_id：<快照 id>（与源库的 <源库 id> **不同**——store_id 按库的绝对路径算）`、`# 用它：要么把整个目录放回 --store 的原路径，要么配一个新的 app.db（mm-account --init + mm-login）`、`# 打开它：MultiModelStore("<target>")（SNAPSHOT.json 强制 recover="report"，禁写）`、`# 快照不带派生索引…读会退化成扫描…`、`# 恢复：把整个目录拷回 --store 的位置即可`；
   7. `finally: store.close()`。
2. **parser**：`--store`（required）、`--app-db`（`_APP_DB_HELP`）、`--out`（required）、`--force`（`action="store_true"`）；**没有** `--embedding`、**没有** `--data-dir`。
3. **六处清单（37 / 「三十七」/ `without_embedding` 28）**：`add_parser`、`set_defaults(handler=_cmd_mm_snapshot)`、`main()` 的"可用：…"、模块 docstring（「三十七个」+ 归"不需要 Embedding"档、写明"读盘上已提交的字节"）、`epilog`（名字加进"参数表里没有 `--embedding`"那段 + 「**二十条** mm-*」）、`tests/test_cli.py` 的 `names`（+`mm-snapshot`）与 `without_embedding`（+`mm-snapshot` ⇒ 28）。
4. **`tests/test_authz.py` 的未登录清单**：加一行 `("mm-snapshot", "--store", …, "--app-db", …, "--out", …)`（`--out` 用 `tmp_path` 下不存在的路径；门在 handler 之前，所以任何合法 argv 都行）。`MM_WITHOUT_CORPUS` **不加**（必填 `--store`）。
5. 测试：`tests/test_engine_export.py` 的 S1–S8（夹具见下）。

**夹具（S / T / C 共用一份）**

* 一个 `app.db`（`alice`=**admin**、`bob`=user）+ 一个**真的**多模型库（`loader.create_multimodel_store`，`user` 有 `url_token`）；
* 4 条 `answer`（1001–1004，正文与向量已知，`HashingEmbedding(dim=8)`）、2 个 `user`（hex 主码 + `url_token`）、1 条 `follow` 边；
* 登录用 `appdb.write_session`（**真的**建一份凭据，与 `tests/test_admin_read.py` 同一套）；
* 另备：一个 `head=0` 的**空库**（`create_multimodel_store` 之后立刻关）、一个 `head=1` 的小库（只 `put` 一条）。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| **S1**：快照重开后 `head` / `next_seq` / 各 kind 活行 / 行内容 / 向量行数 与源库**逐项相同**；`MultiModelStore(快照)` 打开 rc=0；`verify().structural == ()` 且**所有** `gaps[].missing ⊆ {"index:*"}`；每条实体的缺口恰好是 `(PK_COLUMN,) + 声明的二级索引`；源库自己 `verify().ok`；**真实读**（`mm-relational --kind answer --limit 3`）在快照上 rc=0、数据行与源库逐行相同 | 拷漏一段 ⇒ `structural` 非空 / 出现实体级缺口；只拷 rows 不拷 vectors ⇒ `missing` 里出现 `vector:*`；读不出那 3 行 ⇒ 红。⚠️ **不能断 `verify().ok`**：引擎不拷 `idx-*.btree`、快照又被标记禁写 ⇒ 缺口补不上（spec §6.7） |
| **S2**：`SNAPSHOT.json` 存在且含 `"opens_with": "report"`；**缺省**打开快照也禁写（`put_row` 抛） | 标记不落 ⇒ 缺省打开会截共享 inode 的活库字节（D-43） |
| **S3**：`--out` 非空且没 `--force` ⇒ **3**；源库文件 `(size, mtime_ns)` 集合**逐项不变**；目标目录**原样**（文件集合不变） | 不判空（让引擎抛）⇒ 1；先开库再判 ⇒ 源库 mtime 变；`--force` 当缺省 ⇒ 目标被清空 |
| **S4**：`--out` == `--store` / 是源库祖先 / 在源库内部 ⇒ 各 **3**（**带 `--force`**，且逐闸断它自己那句话），源库文件集合不变 | 漏一道 ⇒ `--force` 把源库删了，或快照混进源库。⚠️ 不带 `--force` 时「非空」闸会替它们报 3 ⇒ 恒真（spec §6.8） |
| **S5**：`--out` 是已存在的**文件** ⇒ **3** | 漏判 ⇒ 1 或 `FileExistsError` 穿出 |
| **S6**：`--force` 且目标非空（先放一个垃圾文件）⇒ **0**；目标变成一份新快照（垃圾文件没了）、重开读数与源库相同 | 不清空 ⇒ 引擎抛 1；清了没重拷 ⇒ 读数不同 |
| **S7**：在**快照上**再跑 ⇒ **1**、消息含"目录锁"与 handler 补的"下一步 / 文件系统复制"、快照零字节变动 | 不接 `RuntimeError` ⇒ 走 `main()` 的兜底（码仍是 1，但少那句下一步）⇒ 只断"1 + 目录锁"会恒真（spec §6.8） |
| **S8**：`--store` 指向**不存在**的目录 + `--out` 非空 ⇒ 报的是 **3**（不是"store 不存在"的 1）；正常快照前后源库 `head` / `audit` 行数不变 | 顺序反了 ⇒ 报 1；顺手写审计 ⇒ audit 行数变 |
| **S9**：输出说清"快照是另一个库身份"：`# 快照 store_id：` 的**值** == `appdb.store_id(快照)`（不是源库的 id）；输出有两条出路（放回原路径 / 配新 app.db）与"派生索引不拷 ⇒ 读退化成扫描"那句 | 拿源库 id 冒充 ⇒ 值那段红；不打印出路 ⇒ 红；不说索引 ⇒ 红（spec §6.9） |

**变异锚点**：非空判据整段（`any(target.iterdir())`）；`--force` 的 `rmtree`；`target == source` 那道闸；`RuntimeError` 的 `except`；`--out` 是文件那道闸；"检查在开库之前"这个顺序（把 `_open_mm_store` 挪到判空之前）；**快照自己的 `store_id`**（拿源库的冒充）；**"用它"那句出路提示**（S9）。

---

## Task T-2：`mm-stats`（**结构读数一次打全**）

**为什么第二个做**：`mm-info` 只打 8 行；审计点名的 9 个读数（`edge_count` / `node_count` / `vector_rows` / `vector_dead_records` / `version_index_size` / `orphan_tail_bytes` / `column_statistics` / `committed_at` / `temporality_gaps`）在 `cli.py` 里**全部 0 命中**。

**Files:** `src/sentidb/cli.py`（`_cmd_mm_stats` + `_open_mm_store` 的 report 分支 + parser + 六处清单）、`tests/test_engine_export.py`、`tests/test_cli.py`、`tests/test_authz.py`

**步骤**

1. **`_open_mm_store(args, *, recover="truncate")`**：`recover="report"` 时**直接**用 `MultiModelStore(args.store, recover="report")` 并返回（不探维、不建段、不取锁）；docstring 里"`MultiModelStore(` 恰好两处"改成"三处"并写明第三处只服务 `mm-stats` 的统计采集。
2. **`_cmd_mm_stats(args)`**：
   1. `store = _open_mm_store(args)`（正常句柄：拿锁）；
   2. `kinds = store.kinds()`；`args.kind` 给了且不在 `kinds` ⇒ **3**，消息列出 `store.kinds()`（与 `mm-relational` 同一句口径）；
   3. 结构读数（逐项）：`head` / `next_seq` / 每 kind `live_rows` / `indexes`（`sum(len(indexed_columns(k)))`）/ `edges = edge_count()` / `nodes = node_count()` / `vector_rows`（**property**）/ `dead = len(vector_dead_records())` / `version_index_size()` / `orphan_tail_bytes()` / `temporality_gaps()`；
   4. `commits = [(seq, store.committed_at(seq)) for seq in range(1, head + 1) if ... is not None]`；
   5. `finally: store.close()`；
   6. **统计采集**：`stats_store = _open_mm_store(args, recover="report")` ⇒ `stats = stats_store.column_statistics()` ⇒ `finally: stats_store.close()`（**第二个句柄**，理由见 spec §3.3：采集器会懒建空段）；
   7. `--json` ⇒ **只有** JSON（§3.3 的键；`values` 的键转字符串；**不含 `analyzed_at`**）；
   8. 默认形态 ⇒ §3.3 的表；`--kind` 只过滤列直方图；`--commits` 追加 `seq → _fmt_time(committed_at)` 表；`head=0` ⇒ `# 暂无提交（head=0）`；末尾 `# 机器可读形态加 --json（只输出 JSON；与上面的读数同一份）`。
3. **parser**：`--store`（required）、`--app-db`、`--kind`、`--commits`（store_true）、`--json`（store_true）；**没有** `--embedding` / `--data-dir`。
4. **六处清单（38 / 「三十八」/ `without_embedding` 29）**：同上六处 + `tests/test_cli.py` 的 `without_embedding` **+`mm-stats`**。
5. **`tests/test_authz.py` 的未登录清单**：加一行 `("mm-stats", "--store", …, "--app-db", …)`。
6. 测试：T1–T8。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| **T1**：`delete_many([EntityKey("answer", 1001)])` 后 `n_deleted` **+1** 且 `vector_dead` **+1** | 死行数写死 0 / `n_deleted` 用 `n_live` 冒充 ⇒ 只动一个 |
| **T2**：`--kind answer` ⇒ 列直方图只有 `answer`；不给 ⇒ `answer` + `user` 都在；未知 kind ⇒ **3** + 列出 kind | 过滤失效 ⇒ `user.*` 混进来；未知当"全部" ⇒ 0 |
| **T3**：`--commits` 的 `seq → 时间` 与 `mm-history` 的「入库时间」列**逐行一致** | 裸 epoch / 别的时区 ⇒ 逐字不同 |
| **T4**：`--json` 整份可 `json.loads` 且键齐全；**默认形态**没有可解析成 JSON 的行 | 默认附带一行 JSON（D-67 栽过）；`--json` 混表格 |
| **T5**：空库 ⇒ **0**、各数 0、不报错，**且盘上不多出任何文件**（开跑前只有 `LOCK`/`commit.json`/`schema.json`） | 采集走可写句柄 ⇒ 多出 6 个 0 字节 `<kind>.rows` |
| **T6**：`edges`/`nodes`/`vector_rows`/`vector_dead`/`version_index_size`/`orphan_tail_bytes`/`temporality_gaps` 与**同一进程直接调引擎**的结果逐项相同 | 某行写死 0 / 抄错方法 |
| **T7**：`head=1` 的库 `--commits` ⇒ **恰好 1 行**；`head=0` ⇒ 「暂无提交」 | `range(1, head)` 的 off-by-one ⇒ `head=1` 空表 |
| **T8**：`--json` 两次运行**逐字节相同** | 把 `analyzed_at` 打进 JSON ⇒ 每次都不同 |

**变异锚点**：`--kind` 过滤；未知 kind 的 3；`vector_dead` 那个数；`n_deleted`；`--json` 分支（默认形态混 JSON）；`_fmt_time`（改裸 epoch）；统计采集的句柄（report → 正常）；`range(1, head + 1)` 的边界。

---

## Task T-3：`mm-config`（**`app.db` 的 5 个阈值**）

**为什么第三个做**：配额阈值今天**只能手改 `sqlite3`**，而 spec 自己的判据 A11 要求"改 `config` ⇒ 立刻反映"——没有写入口，那条判据只能靠手改表来验。

**Files:** `src/sentidb/cli.py`（`_cmd_mm_config` + parser + 六处清单）、`tests/test_engine_export.py`、`tests/test_cli.py`、`tests/test_authz.py`

**步骤**

1. **`_cmd_mm_config(args)`**：
   1. `has_list = bool(args.list)`、`has_set = args.set is not None`；`has_list == has_set` ⇒ **3**（"一次只做一件"）；
   2. `path, conn = _open_app_db(args)`；`session = _require_identity(path, conn)`；`_require_admin(conn, session.principal_id, command="mm-config", mode="--list" / "--set")`；
   3. `--list`：按 `appdb.CONFIG_DEFAULTS` 声明序打 `键  值`（`config_get`；缺值打 `—`），末尾 `# 共 N 个键（`config` 表；只读，不写审计）`；**不 commit、不写审计**；
   4. `--set`：`key` 不在 `CONFIG_DEFAULTS` ⇒ **3** + **列出 5 个可用键**；`int(raw)` 失败 ⇒ **3**（自己包一句，不吐 `invalid literal`）；越界 `0 .. 2**63-1` ⇒ **3**；通过 ⇒ 记 `before = config_get`、`appdb.config_set(conn, key, value)`、`_audit(conn, session, "mm-config --set", affected_rows=1, note=f"{key}：{before} → {value}")`、`conn.commit()`；打印 `# 已设置 <key>：<before> → <value>（阈值每次从 config 读，不缓存）`；
   5. `finally: conn.close()`。
2. **parser**：`--app-db`、`--list`（store_true）、`--set KEY VALUE`（`nargs=2`, `metavar=("KEY","VALUE")`）；**没有** `--store`（spec §6.1）、没有 `--embedding`、没有 `--data-dir`。
3. **六处清单（39 / 「三十九」/ `without_embedding` 30）**：同上六处 + `tests/test_cli.py` 的 `without_embedding` **+`mm-config`**。
4. **`tests/test_authz.py`**：`MM_WITHOUT_CORPUS` **+`mm-config`**（4 → 5，并改那句"只有这两条"的过时注释）；未登录清单加一行 `("mm-config", "--app-db", …, "--list")`。
5. 测试：C1–C7（C1 要一个**真的** `mm-ws-add` 转申请流程：主库没有的实体 + 配额阈值 2）。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| **C1**：`--set quota.cmd.per_day 2` ⇒ 第 3 次 `mm-ws-add`（转申请）⇒ **3** + 消息含「配额不足」；`--set` 回 500 ⇒ 恢复 0 | 阈值写死 / 不真写 / 缓存 ⇒ 第 3 次仍 0 |
| **C2**：非 admin 跑 `--list` / `--set` ⇒ 各 **3** + 消息含「权限」 | 漏 admin 门 ⇒ 普通用户能改自己的配额 |
| **C3**：未知键 ⇒ **3** + 列出 5 个可用键 | 照写 ⇒ 多一个没人读的键；只报"不认识" ⇒ 用户只能读源码 |
| **C4**：`abc` / `1.5` / 空串 / 负数 / `2**63` ⇒ 各 **3** | 兜底成 0 / 让 `config_int` 下一次才炸 |
| **C5**：`--list` 的键与 `CONFIG_DEFAULTS` 的 5 个**完全一致**（声明序） | 写死 4 个 / 多打一个 |
| **C6**：`--list` 与 `--set` 都不给 / 都给 ⇒ **3** | 缺省成 `--list` ⇒ 0 |
| **C7**：`--set` 写**恰好一行** `audit`（`cmd="mm-config --set"`、`note` 含旧→新）；`--list` **不写** | 不写 ⇒ 阈值被谁改过查不到；`--list` 也写 ⇒ 读命令写审计 |

**变异锚点**：admin 门；未知键的 3；整数的 3；`--list` 的键清单（写死 4 个）；`--list`/`--set` 二选一；`--set` 的 `_audit` 调用。

---

## Task T-4：收口

**Files:** `DECISIONS.md`、`tests/test_mutation_anchors.py`、`scripts/mutation_engine_export.py`（新）

**步骤**

1. **`scripts/mutation_engine_export.py`**：25 条真变异（`MS01–MS10` + `MT01–MT08` + `MC01–MC07`，见 spec §7 与上三张"变异锚点"）+ 1 条反向 canary（`MXR01`，`cli.py` 里只加一句注释）；`--check` 只核锚点、不动字节、不调 git；跑变异时才有那道 `git diff --quiet HEAD` 闸门；canary 断言 `import` 到的模块**在本工作区 `src` 下**且源码里有变异标记（G66 的纪律）；被杀时打出的**不是** `1 failed in …` 而是 pytest 的 `E …` 那一行——崩杀与语义杀在这一行上分得开。
2. **`tests/test_mutation_anchors.py`**：`MUTATION_SCRIPT_COUNT` **47 → 48** + 一行历史注释（`2026-11-05：子项目 1.5 新增 mutation_engine_export.py（47 → 48；25 条锚点）`）。
3. **`DECISIONS.md`**：`D-73`（`mm-snapshot` 的 `--force` 由 CLI 实现 + 四道关系闸 + `RuntimeError` ⇒ 1）、`D-74`（`mm-stats` 的双句柄 + `analyzed_at` 不进 JSON + `--kind` 只过滤列直方图）、`D-75`（`mm-config` 不挂 `--store`、进 `MM_WITHOUT_CORPUS`——**与交接书的唯一偏差**）；主表 + 「既有条目的分级」表**各登记一次**。
4. **完整跑变异**：`python scripts/mutation_engine_export.py`（约 20 × 目标用例耗时）；每条记「语义杀 / 崩杀」。
5. **`--check` 全部 48 个**：`Get-ChildItem scripts/mutation_*.py | % { python $_ --check }` 全 `OK`。
6. **全量**：`python -m pytest -q -p no:cacheprovider`（约 540 s + 新增）。
7. **干净 `git archive` 副本**：`git archive HEAD | python -c "import tarfile,sys; tarfile.open(fileobj=sys.stdin.buffer).extractall(...)"`（**解压用 Python `tarfile`，不许 Windows `bsdtar`**）；副本内 `git init && git add -A && git commit`，再跑全量，记「X collected / Y passed / Z skipped」。
8. 自审：`src/` 无 `TODO`/`MUT`/临时文件、无 `import scripts/`、`print` 只在 CLI；`git status` 干净。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| `MUTATION_SCRIPT_COUNT` = 48 且 glob 实测 48 | 漏同步 ⇒ `test_there_are_mutation_scripts_to_check` 红 |
| 25 条真变异**全部被杀**、canary **存活** | 有存活 ⇒ 那条判据不存在；canary 被杀 ⇒ 测量装置坏了 |
| `--check` 48 个全 0 | 任一 `BAD` ⇒ 锚点过期/空转 |
| 全量净增 = 新增用例数（不是"至少绿"） | 少绿/多红都要给出名字 |
| 干净副本 `X collected / Y passed / Z skipped` | 副本里 import 到原仓库 ⇒ 数不对 |

---

## 完成标准

1. 注册表 **39**（22 `mm-*` + 17 doc）；六处清单同一份清单、同一个数。
2. `without_embedding` **30**；`MM_WITHOUT_CORPUS` **5**；未登录清单 **+3 行**。
3. S1–S8 / T1–T8 / C1–C7 全部有**实测读数**。
4. 变异：25 条语义杀 + 1 条 canary 存活，每条写清语义杀还是崩杀。
5. 全量：基线 `2929 passed / 3 skipped / 1 deselected` → 实测净增；干净副本 `X collected / Y passed / Z skipped`。
6. `--check`：全部 **48** 个。
7. `DECISIONS.md`：`D-73` / `D-74` / `D-75` 主表 + 分级表各一次。
8. `git status` 干净；不许 `--amend`；`git add` 逐个列文件。
