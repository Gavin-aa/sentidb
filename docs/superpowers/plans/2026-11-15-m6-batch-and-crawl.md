# M6 批次与扩容（T-22 / T-24 / T-25 / T-26）实现方案 —— **只出方案，不写实现**

> 依据：`decisions.md` 的「待补清单」M6 一节。**这一轮只做判断**。
> 所有"现状"都带文件与行号，可以逐条复核——这一轮已经有三条待补条目被查出"本身是假的"，
> 所以下面每一条都先写**核实结果**，再写方案。

---

## 0 现状核实（2026-11-15）

| 事实 | 证据 |
|---|---|
| `app.db` **八张表**：`principal` / `workspace` / `member` / `request` / `current_workspace` / `config` / `quota` / `audit` | `appdb.py` 的 `SCHEMA`（`CREATE TABLE IF NOT EXISTS` 计数 = 8） |
| **没有批次表**，也没有任何"批次"概念 | 同上 |
| Web 层的作业是**内存对象**：`job-{app.job_seq}`、`app.jobs[job_id]`、`threading.Thread(daemon=True)` | `web_mm.py:1174`（`_start_job`） |
| 进程重启 ⇒ 上面那个 `jobs` 字典消失，**进度全丢** | 同上（没有落盘写点） |
| 扩库只有独立脚本：`scripts/crawl_zhihu.py`（54 KB）/ `crawl_poller.py` / `crawl_resume_check.py` | 实测三个文件都在 |
| 三个 crawl 脚本**都不碰** `app.db`、**都不查**配额（`grep quota` 零命中） | 逐文件 grep |
| `crawl_poller.py` 已经有 **PID + `taskkill /F /T`** 的停止实现（`_kill_tree`） | `crawl_poller.py:116-119` |
| `mm-snapshot` 只出不能回：**`mm-restore` 在全仓零命中** | `grep mm-restore` = 0 |
| 快照**不带派生索引**（`idx-*.btree` 不拷） | `cli.py:8117`（快照自己的输出就这么写） |
| 实体**没有**"最后观测时间"这一列：`appdb.py` / `multimodel.py` 里 `observ*` 零命中 | `grep observ` = 0 |

---

## T-22 批次（`app.db` 加表）

### 表结构

```sql
CREATE TABLE IF NOT EXISTS batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  store_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('crawl','approve','corpus','delete','import')),
  initiator INTEGER REFERENCES principal(id) ON DELETE SET NULL,
  initiator_name TEXT NOT NULL,          -- 快照名（删号之后仍答得出"谁发起的"）
  state TEXT NOT NULL
    CHECK (state IN ('running','done','partial','failed','interrupted')),
  total INTEGER NOT NULL DEFAULT 0,
  done INTEGER NOT NULL DEFAULT 0,       -- 已完成（成功 + 失败）
  succeeded INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  parent_batch INTEGER REFERENCES batch(id),   -- 重试批：(新批引用旧批)
  only_failed INTEGER NOT NULL DEFAULT 0 CHECK (only_failed IN (0,1)),
  params TEXT,                            -- JSON：这次跑的参数（kind / 窗口 / 上限 / 脚本 argv）
  note TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  updated_at TEXT NOT NULL,               -- 心跳：进度文件就是这一列
  ended_at TEXT
);
CREATE INDEX IF NOT EXISTS batch_store_state ON batch(store_id, state);
```

### 状态机（**五个状态，"部分成功"是独立状态**）

```
running ──全部成功──▶ done
        ──有失败有成功──▶ partial      ← **不是 failed 的一种**
        ──全部失败──▶ failed
        ──被叫停/进程没了──▶ interrupted
```

`partial` 是独立状态的理由（D-01 讨论里定过）：**"8000 条里 7990 条成功"与"8000 条全失败"
在管理页上要做的事完全不同**——前者是"重试那 10 条"，后者是"停手查原因"。
把前者显示成"失败"会让用户去查一个不存在的问题。

`interrupted` 与 `failed` 也分开：中断是**我们叫停的**（或进程被关掉），不是数据的问题。

### 逐条结果存哪

**单独一张子表**（不是同表一行）：

```sql
CREATE TABLE IF NOT EXISTS batch_item(
  batch INTEGER NOT NULL REFERENCES batch(id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL,              -- 批内序号（0 起）
  kind TEXT NOT NULL,
  src_id TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('pending','ok','failed','skipped','cancelled')),
  reason TEXT,                           -- 失败原因（一句话，落盘）
  seq INTEGER,                           -- 这次入库的提交号（成功才有）
  updated_at TEXT NOT NULL,
  PRIMARY KEY (batch, ordinal)
);
```

**8000 行可以接受，给数**：一行 5 个短列 + 两个文本 ⇒ 约 **120–200 B**（含索引与页开销），
8000 行 ≈ **1.0–1.6 MB**，SQLite 单表十万行量级仍是毫秒级插入。
**不可接受的是另一种写法**：把逐条结果塞进 `batch.params` 那个 JSON —— 8000 条会让
"更新一条"变成"重写整份 JSON"，而 **Web 每 2 秒轮询一次进度**就是 4000 次整份重写。

**为什么不做成"audit 一行一条"**：`audit` 是治理账（谁做了什么），8000 行会把审计表撑成
日志表，而 `mm-audit --limit 50` 是给人读的。**逐条结果归批次，治理动作归 audit**（一条批次
一行审计）。

### 只重试失败的

**新批次引用旧批次**（`parent_batch` + `only_failed=1`），把旧批里 `state='failed'` 的
条目按 `ordinal` 顺序灌进新批的 `pending`。

理由：不发明"批次可重入"这种状态——**批次的定义是"一次执行"**，重试是**另一次执行**。
这也是唯一能让"重试了三次"在管理页上分辨出来的形态。

### 命令（这一部分只出三个读口，写口留给 T-24）

```
mm-batch  --store S --app-db A [--list] [--show B] [--json]
```

**为什么先只做读**：T-24 的爬虫是**唯一的生产者**，没有生产者时写口没法验。
`mm-batch --show B` 给 `# 进度 7990/8000`（`--limit` 控制列几条逐条结果，`0` = 只数不列）。

---

## T-24 扩库任务（最麻烦的一条）

### 命令形态

**一族三条**，挂在 `mmcmd/crawl.py`：

```
mm-crawl start --store S --app-db A --kind answer --task <任务名> [--limit N]
               [--days N] [--dry-run] [--json]
mm-crawl status --store S --app-db A [--batch B] [--json]
mm-crawl stop   --store S --app-db A --batch B [--json]
mm-crawl retry  --store S --app-db A --batch B [--json]
```

**不用 `mm-corpus-crawl`**：`mm-corpus-*` 那三条是**单条语料**（add / update / delete），
扩库是**批次**，两者的参数表与生命周期都不一样；混进同一个前缀会让 `--kind` 一个词在
同族里指两件事（单条 vs 批量）。

### 任务跑在哪

**独立进程**（用户的原话："在电脑上弹出一个命令行窗口"）：

* `mm-crawl start` 用 `subprocess.Popen(..., creationflags=CREATE_NEW_CONSOLE)` 起
  `python -m sentidb.mmcmd.crawl _run --batch B`；
* **启动器立刻返回**（不阻塞、不 join）：它是"派活"，不是"干活"；
* 独立控制台窗口 = 用户能看见进度、也能 Ctrl+C —— 这与"页面关掉它还在跑"是同一件事。

### 界面怎么知道它在跑：**进度落在 `app.db`**

**单一真相 = `batch` 行 + `batch_item` 行**，不另造 json：

* 每处理完一条 ⇒ 更新 `batch_item`（`state` / `reason` / `seq`）+ 增量更新 `batch`
  的 `done` / `succeeded` / `failed` / `updated_at`；
* **每 N 条（N=20）或每 2 秒提交一次**（不是每条一次 commit）：8000 条逐条 commit
  在机械盘上会是几十秒的额外开销，而"进度晚 2 秒"对人没有影响；
* **心跳 = `batch.updated_at`**：`mm-crawl status` 与网页据此判"还在跑 / 断了"
  （`updated_at` 超过 60 秒没动 + 进程不在 ⇒ 标 `interrupted`）。

### 停止

**两条并存**，先软后硬：

1. **协作式**：`mm-crawl stop` 把 `batch.note` 置 `stop_requested`（或 `state` 保持
   `running`、写 `note='stop_requested'`）；爬虫每处理一条查一次 ⇒ 立刻收尾、标 `interrupted`。
   这条路**保证进度落盘**（它自己写的）。
2. **硬杀**：`.crawl/<batch>.pid` 里记 PID；`mm-crawl stop --force` 用
   `taskkill /F /T /PID`（`crawl_poller.py:116-119` 已有实现，照抄）。
   硬杀之后由 `start`/`status` 的**心跳判定**把它标成 `interrupted`。

**中断不是失败**：`interrupted` 的批次不进 `partial`/`failed` 的统计。

### 续跑

`mm-crawl retry --batch B` = 新批次 + `parent_batch=B` + `only_failed=1`，
只把 `state IN ('failed','pending')` 的条目灌进去。**与 T-22 的"只重试失败的"是同一套机制**
（批次是执行，重试是另一次执行）。

### 配额

**扩库不消耗用户命令配额**（判断，理由要写进审计 note）：

* 配额的用途是**防普通用户滥用**（spec §9：转申请那一刻扣一次），而扩库是 **admin 的运维动作**；
* 它真正的闸门是**admin 门 + 批次上限**（`--limit`）；
* 但 **raw 字节账照记**（`_record_bytes`，`D-60 ①` 的口径不变）——否则"这个月抓了多少"
  这件事在扩展库之后就不准了。

⚠️ 这条会改变"配额只按命令计"的直觉，**要在 decisions 里记一笔**，不能只在代码注释里写。

### 与 T-19 的关系

扩库是运维命令 ⇒ **要有 admin 门、要写审计**：

* `mm-crawl start/stop/retry` 三条写命令进 `GOVERNANCE_COMMANDS`（门与审计一起就位）；
* 审计**一条批次一行**（`affected_rows = total`，`note` 记批次号 / 类型 / 上限 /
  "不消耗命令配额"），**不是每条一行**（理由见 T-22）；
* `mm-crawl status` 是读命令 ⇒ 不写审计。

### 并发风险（**必须在方案里说破**）

爬虫进程与 Web 进程会**同时**写 `app.db`。现在 `app.db` 是默认 journal（DELETE），
写者互斥时会 `database is locked`。三条对策，按代价排：

1. **`busy_timeout`**（已有，`appdb.py:572`）——短冲突能自愈；
2. **批量提交**（上面那条）——把冲突窗口从 8000 次降到 400 次；
3. **`PRAGMA journal_mode=WAL`**——读不挡写。⚠️ 这会改 `app.db` 的盘上形态（多出 `-wal`），
   **要单独拍**：`mm-snapshot` 只拷 store、不拷 `app.db`，所以它不影响快照；但"`app.db` 是
   一个文件"这条假设会被打破。**建议：先只做 1+2，把 WAL 留作观测到真实冲突后的下一步。**

---

## T-25 恢复命令

```
mm-restore --store S --app-db A --from <快照目录> --to <目标目录>
           [--force] [--dry-run] [--json]
```

### 五个判断

1. **自动 rebuild：要**。快照不带 `idx-*.btree`（`cli.py:8117` 明写），恢复后不建索引
   就是"能读但慢 N 倍"。`mm-restore` 结尾调一次 `rebuild_indexes()` 并**在输出里说明**
   （"索引已重建：13 个"）。`--no-rebuild` 留给"我知道我在干什么"的场景。
2. **目标存在时**：**拒绝**（与 `mm-snapshot` 的"目标非空"同一取向），`--force` 才覆盖，
   而 `--force` 只覆盖**快照拥有的东西**（`SNAPSHOT.json` 标记 + 六种段文件）——
   **不清空目标目录里的陌生文件**（那是"顺手删了别人的东西"）。
3. **恢复要审计：能，写当前的 `app.db`**（不是快照里的）。理由：审计记的是"这个库的
   治理历史"，而快照里的 `app.db` 是**另一份**（store_id 不同）。note 里写清快照的
   `store_id` 与恢复到的路径。
4. **`store_id` 会变（按绝对路径算）** —— 要明确表态：
   **恢复出来的不是"同一个库"**，是"同一份数据、另一个库身份"。这与 `mm-snapshot` 输出
   已经写死的那段（"快照 store_id 与源库不同"）是同一件事。**不许**把 store_id 伪装成
   源库的：`app.db` 的 session 绑定、制品的 `store_id` 全都按身份走，伪装会让"这份制品
   是哪份库算的"永远答不准。
5. **恢复完要不要提示绑定**：要。输出末行给"用这个库要先 `mm-login`（app.db 的 session
   绑的是旧库身份）"。

---

## T-26 陈旧读数 —— **这条要改法，不是加列**

### 核实结果

* **没有**"实体最后观测时间"这一列（`observ*` 在 `appdb.py` / `multimodel.py` 零命中）。
* **但数据是有的**：`versions.log` / `versions-by-key.tsv` 记着每个键的**每次写入**，
  每条区间带 `seq`；`commits.log` 把 `seq` 换成入库时间（`history_of` 的
  `committed_at()` 走的就是这一份）。

### 结论：**不是假条目，但"加一列 + 采集侧写入"这个处方是错的**

`T-26` 的正确落法是**派生读数**：

```
一次扫描 versions.log（或 versions-by-key.tsv 的区间表）→ 每个键的 max(seq)
→ commits.log 把 seq 换成时间 → 按"最久没被写过"排序
```

* 代价 **O(版本条目)**，与 `defects.multi_version` 同一类扫描（那一条已经证明这个代价可接受）；
* **不需要新列、不需要采集侧写入**（采集侧写入意味着每一条内容都要多写一个时间戳，
  而那个时间戳只是 `commits.log` 的副本——**第二份真值**）。

### 但有一处必须说清（这是真正的未决）

**"最后写入"不等于"最后观测"**：

* 装载器/抓取器 `put` 一次 ⇒ 版本账记一笔 ⇒ 那是**我们最后一次看到它**（观测）；
* 但如果一条内容**一直在库里、我们很久没再抓它** ⇒ 版本账说"上次写入是三年前"，
  而真实语义是"上次抓取是三年前"——**这两者在今天的数据上恰好相等**（因为我们只在抓取时写），
  但**将来**（比如加"重抓"功能）就不再相等。

所以 v1 的读数**必须叫 `last_write_at`，不许叫"最后观测"**；等真的有了"重抓但不改内容"
的动作，那时才需要"观测时间"这一列（并且那时它必须是**采集侧写入**的，不能从版本账推）。

**这一条建议直接改 decisions 的措辞**：T-26 从"加一列"降级为"派生读数 `last_write_at`"。

---

## 分轮建议（三轮，不是一个模块一轮）

| 轮 | 内容 | 理由 |
|---|---|---|
| **R1** | T-22（batch 表 + `mm-batch --list/--show`）+ T-24 的 `mm-crawl` 三条与进度落盘 | 没有 batch 表，爬虫的进度无处可写；两者是同一件事的两半 |
| **R2** | T-25 `mm-restore` | 独立、风险集中（写盘/覆盖/rebuild），单独一轮好回滚 |
| **R3** | T-26 派生读数（`mm-stale` 或 `mm-stats` 的一节）+ decisions 措辞修订 | 最小、但要先定"叫 last_write_at" |

**不建议**把 T-24 的 `stop` 与 `retry` 拆到第三轮：停止是"进度落盘"的直接验证手段，
分开做会让 R1 的进度机制没法被真正验证。

---

## 判据（先写这些，再写实现）

1. **批次状态机**：8000 条里 10 条失败 ⇒ `state='partial'`，**不是** `failed`；
   全部失败 ⇒ `failed`；叫停 ⇒ `interrupted`。
2. **进度不丢**：`mm-crawl start` 之后**关掉启动它的进程**（模拟"页面关了"），
   再开一个终端 `mm-crawl status --batch B` ⇒ 仍看得到进度（因为它在 `app.db` 里）。
3. **中断不是失败**：`stop` 之后 `state='interrupted'`，且 `partial`/`failed` 计数不变。
4. **只重试失败的**：`retry` 出来的批次 `parent_batch` 指向旧批、条目数 = 旧批的失败数。
5. **不消耗命令配额**：`mm-crawl start` 前后 `quota` 的命令账不变；**字节账增加**。
6. **审计一条批次一行**：批次结束之后 `audit` 里只有一行 `mm-crawl start`（不是 8000 行）。
7. **恢复会 rebuild**：`mm-restore` 之后 `idx-*.btree` 存在且 `mm-verify` 一致；
   `--no-rebuild` 时不建索引、输出里说明。
8. **`store_id` 变了**：恢复出来的库 `store_id != 源库`，且 `mm-restore` 输出里说明了。
9. **`last_write_at` 是派生的**：同一条内容再 `put` 一次，它的 `last_write_at` 变新；
   **没有新列**（`PRAGMA table_info` 前后一致）。

---

## 风险与未决

1. **最不确定：T-24 的并发写**。爬虫进程与 Web 进程同时写 `app.db`，今天只有
   `busy_timeout` + 批量提交挡着。**WAL 要不要开**需要单独拍（它改盘上形态）。
   如果实测冲突频繁，R1 的验收就得加一条"Web 轮询 10 分钟不报 database is locked"。
2. **T-24 的"独立进程"在 Windows 上的窗口**：`CREATE_NEW_CONSOLE` 在服务/无桌面会话里
   不弹窗（那就变成后台进程）。这一点要在文档里写清：**"弹窗"是桌面场景的保证，
   不是所有场景的保证**。
3. **T-22 的 `params` JSON**：现在只放参数。**不许**把逐条结果塞进去（理由见上）；
   这条要写成判据（"`params` 的字节数与条目数无关"）。
4. **T-25 的 `--force` 边界**：只覆盖快照自己的文件，**不清空陌生文件**。
   这条写进方案，但需要"目标目录里有陌生文件"的一条用例来钉。

---

## 附录 A：手工核对清单（真机，验 `CREATE_NEW_CONSOLE`）

自动化测试只跑 `--foreground`：CI 里没有桌面会话，`CREATE_NEW_CONSOLE` 不会弹窗（它会
退化成后台进程）。**"弹出一个命令行窗口"是用户点名要的东西**，所以这条路必须有手动核对。

在一台**有桌面**的 Windows 上，按顺序做（约 5 分钟）：

1. **准备**：`mm-account --init` → `mm-login`；再 `mm-events --into cand`（或任一份
   `origin=rows` 的制品）当候选池。
2. **起任务**：`mm-crawl --start --from cand`（**不要**加 `--foreground`）。
   - 弹出一个新的控制台窗口；
   - 启动它的那个终端**立刻**回到提示符（命令不等爬虫）；
   - `<app.db 目录>/.sentidb/crawl-<批次号>.pid` 存在（只有真的 spawn 才会写）。
3. **另开一个终端看进度**：`mm-crawl --status --batch <号>`；再 `mm-batch --show <号>`。
   - 进度与逐条结果跟窗口里的一致（**证明进度不在内存里**）。
4. **叫停（协作式）**：第三个终端 `mm-crawl --stop --batch <号>`。
   - worker 在几条之内收尾；`--status` 里 `state=interrupted`、
     `interrupted_reason=user`；没跑到的条目是 `cancelled`。
5. **叫停（硬杀）**：再起一个批次，`mm-crawl --stop --batch <号> --force`。
   - 窗口消失；`interrupted_reason=killed`，与第 4 步的 `user` **不同**。
6. **关窗口模拟崩溃**：起一个批次，直接点窗口右上角关闭；等 60 秒以上再 `--status`。
   - 心跳超时可见（`# 心跳：N 秒前更新（超过 60 秒没动 ⇒ 进程可能已经没了）`）。
7. **记录一条限制**：在**服务 / 计划任务 / 无桌面会话**里跑时不会弹窗——那时 `--start`
   等价于后台进程。这一条要写进用户文档，不要假装"总会弹窗"。

> 第 2 步如果没弹窗但命令立刻返回、`.pid` 也在，先看是不是在无桌面会话里跑（第 7 条），
> 再看 `CREATE_NEW_CONSOLE` 是否被安全软件拦了。
