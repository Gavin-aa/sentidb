# 导出与交付（研究工作面 03）

> **状态**：设计稿（本轮**不写实现代码**，不改 `src/`，探针在 `_scratch/`）。
> **上位**：`docs/superpowers/specs/research/00-brief.md`。新裁定从 `D-89` 起——⚠️ **本篇占 `D-89` / `D-90`，号是暂定的**：同一轮的 01 与 04 分册也各自提出了 `D-89`，而 `DECISIONS.md` 的号是**全局**的。定稿时由总纲一次性分配（若 89/90 被别的分册先占，本篇顺延，正文里对这两条的引用同步改号）。
> **前例**：`docs/superpowers/specs/2026-11-05-sentidb-engine-export-commands.md`（`mm-snapshot` / `mm-stats` / `mm-config`）——那份的"导出"是**整库字节的冷备**，本篇的"导出"是**数据集**。两者不是同一个词，见 §2.4。
> ⚠️ 本文件**不写 `文件:行`**：定位一律用**函数名 / 常量名 / 语句原文**。
> ⚠️ 所有读数都带出处：**「探针」= 本轮在 `_scratch/bge/mm` 上实测**（脚本名在 §9），**「按代码算」= 读代码得出的可复算值**，**「外推」= 由实测值按公式推出**。三者不许混着标。

---

## 0. 一句话

研究者说的"交付"不是"下载一个 CSV"，是**三件能互相印证的东西**：**数据**（正文完整、类型不丢、缺失分得清）、**出处**（哪份库、哪个提交点、哪条语句、哪个版本、每一层筛掉多少）、**口径**（每列是什么、能不能用）。今天这三件**一件都没有**，而产品现有的两个"导出"恰好是这三个的反面：一个是屏幕的截图，一个是一段塞在 HTML 属性里的 base64。

**要改的那一层不是网页，是"取数"这一层。** 今天所有导出都是"把已经渲染好的东西再渲染一遍"，所以它们能拿到的只有渲染时恰好留在内存里的那几个字段；真正的修法是定义**一次取数**（`ExportRequest → 行 + 列 + 变量字典 + 漏斗 + 出处`），CLI 与网页都只调它一次。而这一层被一个**引擎缺口**卡住：`AS OF` 视图没有批量口（§2.5），所以"可复现的导出"今天只能是个说法。

---

## 1. 问题

### 1.1 研究者交出去的是什么

网络认知工程的研究者把一项研究交出去，落在别人手里的是三类东西，缺一类就引不了：

| 交付物 | 具体是什么 | 没有它，错在哪 |
|---|---|---|
| **数据集** | rows × columns，正文原文完整、数字仍是数字、缺失与空串分得开 | 下游算出来的每一个数都带着一个说不出口的偏差；审稿人问"你的 N 是多少"答不上来 |
| **出处** | 库身份 + 提交点 + 取数语句 + 每一层筛掉了多少 + 工具版本 | "我上个月导的那份"不可重建。同一句话今天跑、明天跑，库里多了一条回答，结果就变了，而两份文件**长得一模一样** |
| **口径** | 每列的类型/单位/缺失计数/能不能用 | `excerpt` 在真库里 84 行**全是 null**（§2.6）；导成 CSV 是一列空格子，看着像"这一列的值是空"，实际是"这一列从来没被填过"。拿它算缺失率、算填充策略、写进方法章，全是错的 |

### 1.2 今天能拿到的只有两张截图

全仓检索（`导出|下载|data:text/csv|format=csv`，覆盖 `src/sentidb/**`）的结果：产品里**只有两处**能往外拿数据。

1. **查询控制台**（`webpages/query.py`）：`&format=csv` 在 4 个 tab 上各有一支（查询 / 混合 / 相似 / 图 ×2）。产物 3 列或 4 列（差别见 §2.1）。
2. **审计页**（`webpages/time_ops.py`）：`?do=export` 把整份 CSV 做 base64 塞进一个 `data:text/csv;base64,…` 的 `href`。

其余每一处能看见数据的地方——`/db/rows`、`/db/row/{kind}/{src_id}`、搜索、区页、历史——**一行都拿不走**。

CLI 侧：**没有任何一条导出命令**。41 个顶层子命令（+ `mmcmd/` 注册的 7 个 = 48）里，"导出"这件事只以 `mm-snapshot`（整库字节冷备）的形式存在。

### 1.3 代价读数（真库，`_scratch/bge/mm`，`head=2`）

| 路径 | 时间 | 产物 | 备注 |
|---|---|---|---|
| 引擎 `all_rows` 六个 kind 全读 | **43.0 ms** | 1756 行在内存 | 这就是"取数"的真实成本 |
| 全列序列化成 CSV（不截断） | 15.2 ms | 1,247,704 B / 3,566 行 | 带 `body_html` |
| 全列序列化成 JSONL | 16.3 ms | 1,600,858 B / 1,756 行 | 带 `body_html` |
| 同上但**去掉** `body_html` | — | **1,086,661 B** | `body_html` 一个字段值 **514,197 B（×1.47）** |
| `mm-relational --id`（全列、单条） | **44.9 ms/行** | **24,379 B/行** | 产物绝大部分是补空格 |
| 外推 84 条 answer 全列 | **3.8 s** | ≈2.0 MB | 且表格被多行正文撕开（§2.3） |
| `read_at(head)` + 逐行 `get_row` | **10,875 ms** | 1756 行 | 对照 `all_rows` 43 ms ⇒ **253×**（§2.5） |
| `mm-stats --json` | 209 ms | **1,070,619 B** | 列直方图把 `user.headline` 的 715 个取值全打出来 |

> 一句话：**数据就在 43 毫秒里，而我们花了 10.9 秒还没端出去。**

---

## 2. 现状证据（逐处，带读数）

### 2.1 查询控制台的 CSV：屏幕的截图，不是数据

`_query_result` 的导出分支只回三列，其中"正文摘要"来自 `_parse_scored_rows` —— 而那个函数按**行**解析 CLI 的 stdout：

```
得分\t编号\t正文
```

**但 `body_text` 里有换行。** 真库 answer 类 **84 行里 62 行是多行正文**，最长一条 **182 行**。于是 CLI 的一条记录在 stdout 里占几十行，而 `_parse_scored_rows` 只认第一行（其余行不匹配 `\d+\.\d{4}` 开头，被静默丢掉）。

实测（`FIND answer FOLLOWING "wang-peng-89-66-61" WHERE voteup_count > 0 SIMILAR "数据库 索引 存储 引擎" TOP 40`）：

| 读数 | 值 |
|---|---|
| 命中条数（CLI 自己说：「只给出 35 条（要了 40 条）」） | **35** |
| CLI stdout 的行数 | **1,096** |
| 其中记录行（`\d+\.\d{4}\t` 开头） | 35 |
| 其中**正文续行** | **1,061** |
| 这 35 条的真值（引擎直读 `body_text` 合计） | **56,172 字** |
| `_parse_scored_rows` 交出来的合计 | **1,176 字** |
| **交付率** | **2.09%** |

也就是说：**CLI 把 56,172 字全打在 stdout 上了，是"一条记录 ≠ 一行"这个格式契约让它取不回来**，而取不回来的方式是**静默截断**——屏幕上那一格照样有字（`_snippet(text, 140)` 再加个省略号），下游照样能打开。

同一份数据还有三个缺陷：

* **4 个导出点有 2 种表头，而且 `kind` 只在其中一个有**：`_query_result` 与 `_hybrid_result` 是 `得分,编号,正文摘要`（3 列，**无 kind**）；`_similar_result` 是 `得分,类型,编号,摘要`（4 列，有 kind，但列名从 `正文摘要` 变成了 `摘要`）。`_row_href(row["kind"], …)` 在页面上知道 kind，导出时丢掉了——而 `answer` 与 `pin` 的 `src_id` 是两套编号空间，下游既拼不回去，也分不清撞号。
* **查询跑了两次**。`_wants_run` 把 `format == "csv"` 也算成"要跑"，于是导出那一次是**另一个 HTTP 请求、第二次完整执行**（`_export_block` 的 docstring 写着"不第二次执行查询"，与代码相反）。两次执行之间库可以被 CLI 改掉；即使不改，同分并列的次序也不保证稳定。
* **`Content-Type` 是 `text/html`**。`_handler` 对页面的返回值只有一句 `self._send(body, "text/html; charset=utf-8", status)`，没有 `Content-Disposition`。前端必须靠 `dshDownload` 里那套 `fetch → Blob → a.click()` 才能下载——而那条路一旦失败（比如用户直接开链接），浏览器会把 CSV 当 HTML 渲染：真库 pin 类 **271 行里 116 行的 `body_text` 含 `<`，其中 77 行含 `<a `**；article 类 **178 行里 60 行含 `<`、31 行含 `<a `**。这不是"以后可能"，是库里现在就有的第三方内容。

### 2.2 审计导出：形状是对的，承重是错的

审计这一份**做对了两件**，全篇要继承：

* **时间双写**：`时间（上海）` 与 `原始记录（世界时）` 两列并列。因为审计按 UTC 记、配额账按上海日界分，同一个"昨天"是两段时间。
* **不全就不给导出**：`failed` 非空时按钮 `disabled`，并写"导一份不全的东西最误导人"。

但承重有两处硬伤：

**① 整个 CSV 塞进 HTML 属性。** `_audit_export_page` 把 CSV 做 base64 写进 `href`。按同一份 `_audit_csv`（**按代码算**，在 `_scratch` 里用 schema 合法的合成行跑出来的）：

| 行数 × note 长度 | CSV 字节 | href 字节（base64 + 前缀） |
|---|---|---|
| 200 × 40 字 | 27,916 | 37,245 |
| 2000 × 40 字 | 278,116 | **370,845** |
| 2000 × 4096 字（`AUDIT_NOTE_MAX` 的上界） | 8,390,116 | **11,186,845** |
| 20000 × 40 字 | 2,780,116 | 3,706,845 |

审计一行在 schema 上界下是 **4,434 B**。审计页的「一次取回」上限是 **20000**（`mm-audit` 自己没有上限，只由页面那一道闸挡着），而真库 `audit` 表 **0 行**（`principal` 1 / `workspace` 0 / `member` 0 / `quota` 0 / `request` 0）——**这条路从来没被真数据走过**。用一份 20,000 行副本实测：`mm-audit --limit 20000` 要 **2,172 ms**、stdout **2,829,136 B / 20,002 行**；而 `read_audit` 除主键外没有索引，每次调用是两次全表扫（`COUNT(*)` + `SELECT`）。

**②"导出这些行"其实是"导出这几段截断的并集"。** `_audit_fetch` 按 `_CATEGORIES` 的前缀发**多次**调用：`write` 类是 **5 次**、`admin` 类是 **4 次**，每次各带 `--limit N`，然后按 id 去重合并。实测（20,000 行副本）：`write` 类导出 **5 次调用 / 325 ms / 取回 2,010 行**。后果：选"近 7 天 + 写"时，导出的既可能**包含 7 天以前的**（脚本再筛掉），也可能**漏掉 7 天以内但落在某个前缀 N 条之后的**。页面对此只有一句"只含这次取回的行"——而**CSV 里一个字的交代都没有**。

### 2.3 `mm-relational` / `mm-version`：1+N 的"凑"

想把变量拿走的人今天只能"凑"：

* `mm-relational --kind answer --limit 1000` 的列表模式只打 **两列**：`src_id` + 一个"摘要列"（`_relational_summary_column` 挑出来的 `body_text`）。**`voteup_count` / `created_at` / `author_id` 一个都没有**。
* 要全列只能 `--id` 一次一条。实测 10 条 answer：**平均 44.9 ms、24,379 B**，最长一条 **184 行 / 98,043 B**。字节几乎全是 `_table` 的列对齐补空格（`body_html` 有 40 KB 宽，整张表的每一行都要补到那么宽）。
* 而且**多行正文会把列撕开**：`_table` 按行输出，一个含换行的格子会让它后面的列落到该格最后一行之后——`created_at` 出现在第 182 行末尾。**这条路连"人能读"都不成立，更不用说机器。**

`mm-version --json` 能拿全列 + 正文（实测单条 answer **55,987 B / 38.3 ms**），但它一次一条：**1756 行 × 38 ms ≈ 67 s**，且拿到的是"当前版"，不是"某一版"。

### 2.4 `mm-snapshot` 不是数据集

`mm-snapshot` 是这一轮之前最好的"往外拿"手段，但它交付的是**一份需要本引擎才能打开的库目录**：段落格式、`commit.json`、派生索引的缺口。它能被 `MultiModelStore(...)` 打开，不能被 pandas 打开。

**这不是它的缺陷**——冷备就该长这样。但它说明一件事：**"备份"与"交付"是两个词**，而产品只有前者。研究者的合作者拿到 `.rows` 文件是没有用的。

### 2.5 引擎缺口：`AS OF` 没有批量口（**本设计的前提**）

"可复现"的物理含义是**钉住一个提交点**：`AS OF seq` 说清楚"我这份数据是第 2 版"。

引擎有这个能力（`MultiModelStore.read_at(seq)`），但**它只有三个取数口**：`get_row` / `get_vector` / `all_keys`，**没有 `all_rows`**——`read_at` 的 docstring 明写「`all_keys` 只活在这个视图上——不往 `MultiModelStore` 上新增同名公开口（`D-08`：不许偷偷扩引擎面；store 上只有 `all_rows(kind)`）」。于是"在 `seq` 上导全表"只能逐行 `get_row`，而 `_ReadAtView.get_row` 的实现是：

> 从**最新一行往回**逐行扫，对每一行先判可见性、再 `_row_payload_from_blob` 解 JSON，直到 `row[PK_COLUMN] == key.src_id`。

所以它是 **O(该类行数)/次**，全表导出是 **O(N²)**。实测（`user` 类 1139 行）：

| 同一个 `read_at(2)` 视图里取一行 | 耗时 |
|---|---|
| 该类的**第 1 行**（行号 0，要扫完 1139 行才找到） | **26.0 ms** |
| 正中间那一行 | 9.78 ms |
| 该类的**最后一行**（往回第一行就命中） | **1.06 ms** |

单调随行号 ⇒ **反向线性扫**，确认。整体：

| 路径 | 1756 行 | 对比 |
|---|---|---|
| `all_rows`（不带版本） | **43.0 ms** | 1× |
| `read_at(head)` + 逐行 `get_row` | **10,875 ms** | **253×** |
| 普通 `store.get_row`（不带版本） | 399.7 ms | 9.3× |

**外推**：若某一类有 50,000 行，单次 `get_row` 平均要扫半程（按实测 23 μs/行 ⇒ ≈0.58 s），全表就是 **≈8 小时**。没有批量口，"在某一版上交付一份数据集"这句话在任何真实规模上都做不到。

**这一处必须改引擎**，理由不是"性能"，是"能力"：**今天的引擎没有"按版本整表读"这个操作**，导出只是在替它拼。

### 2.6 真库的数据形状（导出必须扛住的输入）

这是夹具要覆盖的难点（`D-84`：多行、`--`、空值）。**全部实测**：

| 形状 | 读数 |
|---|---|
| 多行正文 | answer **62/84**；article 0/178；pin 0/271；question 0/84 |
| 单条正文最多几行 | answer **182 行** |
| 单条正文最长 | answer **6,169 字** |
| 正文含 `--` | answer 1/84、article 3/178 |
| 正文含 `"` | article 32/178、pin 77/271 |
| 正文含制表符 | **0**（今天恰好没有，但契约不能靠"恰好"） |
| 正文含原始 HTML | pin 116/271（77 含 `<a `）、article 60/178（31 含 `<a `）、answer 1/84；**`<script` 0** |
| 空值三态 | `answer.excerpt` **84/84 全是 `null`**；`article.voteup_count` **178/178 全是 `null`**；`pin.source_pin_id` 269/271 是 `null`；`user.headline` **419/1139 是空串**（不是 null）；`answer.body_text` 有 **1 条是空串**（键在、值是 `""`） |
| 类型 | `src_id` / `voteup_count` / `created_at` 是 **int**（`created_at` 是 epoch 秒）；`author_id` / `body_text` 是 str；另有 None |
| 规模 | 活行 **1756**（user 1139 / question 84 / answer 84 / article 178 / pin 271 / comment 0）；向量 **616**（512 维）；边 **1151**（只有 follow）；节点 1139 |
| 版本 | `head=2`、`next_seq=3`、`version_index_size=1756` ⇒ 每条实体约 1 版 |

**注意 `comment`：schema 里有这一类、列齐、`committed_rows` 是 0。** 导出必须能处理"某一类零行"而不建出 0 字节段文件（`mm-info` 的 R3 那个洞）。

---

## 3. 设计

### 3.1 分层与唯一实现

```
        ┌──────────────────────────────────────────────┐
        │  mm-export（CLI）        /db/export（页面）   │  ← 两个入口，**同一份取数**
        └───────────────┬──────────────────────────────┘
                        │
        ┌───────────────▼──────────────────────────────┐
        │  sentidb/export（拟建）                            │  ← 唯一实现
        │  ① 取数：ExportRequest → rows + columns       │
        │  ② 口径：codebook（每列三态计数 + 一句人话）    │
        │  ③ 出处：manifest（store_id/head/as_of/漏斗）  │
        │  ④ 写盘：一个 CSV writer + 一个 JSONL writer   │
        └───────────────┬──────────────────────────────┘
                        │
        ┌───────────────▼──────────────────────────────┐
        │  MultiModelStore                              │
        │  · all_rows(kind)            （已有，当前版） │
        │  · read_at(seq).all_rows(kind)（**新增，本设计的前提**）│
        │  · live_rows / rows_in / head / vector_space_dim │
        └──────────────────────────────────────────────┘
```

**三条"不许有二份实现"的落点**：

| 要做的事 | 复用哪一处 | 不许另写 |
|---|---|---|
| 读行 | `MultiModelStore.all_rows`（当前版）/ `_ReadAtView.all_rows`（某一版） | 不许在 `export.py` 里自己按行号 `read_raw` + 解 JSON |
| 排序键 | `cli._order_value`（数字优先，`999 < 1001`） | 不许自己写 `int()` |
| 时间格式化 | `cli._fmt_time`（`Asia/Shanghai` + `+08:00`） | 不许自己 `strftime` |
| 库身份 | `appdb.store_id`（`sha256(绝对路径)[:12]`） | 不许自己 hash |
| 查询执行 | `querylang.parse_query` + `Query.run(store)` | 不许为导出另写一条 hybrid |
| 工作区过滤 | `cli._mm_workspace_view` + `cli._filter_to_workspace` | 不许在导出里再写一份成员过滤 |
| 审计 CSV 的行序 | `appdb.read_audit`（最新在前） | 不许在页面里排序 |

### 3.2 引擎补一个方法（本设计唯一越界到引擎的地方）

```python
def _ReadAtView.all_rows(self, kind) -> list[tuple[EntityKey, dict]]
```

`AS OF seq` 的整表读，返回与 `MultiModelStore.all_rows(kind)` **逐条相同**（同一批行、同一个顺序、同样跳过墓碑），差别只在"看不见 `seq` 之后出生的行、看得见 `seq` 之后死掉的行"。

**为什么必须在这里改**：`_ReadAtView` 的三个口是刻意窄的（`D-08`：不许偷偷扩引擎面），而 `all_rows` 正是它缺的那一个——它不是"多一个便利方法"，它是"按版本整表读"这个操作本身。**给它一个循环逐行 `get_row` 不算实现**：那是 O(N²)（§2.5）。

**判据方向**：`--at head` 的导出与不带 `--at` 的导出**逐字节相同**（E5）；`--at 旧head` 在库又提交一笔之后仍与之前那份逐字节相同（E4）。

### 3.3 `mm-export` 命令契约

#### 参数表

```
mm-export --store DIR --out DIR
          ( --kind KIND [--kind KIND …] | --from-query FILE | --from-ids FILE )
          [--format jsonl|csv]      # 缺省 jsonl
          [--columns A,B,C]         # 缺省 = 该 kind 的全部声明列，**但去掉 body_html**
          [--with-html]             # 加上 body_html
          [--vectors none|text|f32b64]   # 缺省 none
          [--at SEQ]                # 缺省 = 当前 head
          [--limit N]               # 缺省 0 = 不限
          [--offset N]              # 缺省 0（只服务 --kind）
          [--max-bytes N]           # 缺省 268435456（256 MiB）
          [--workspace WS]          # 只服务 --kind / --from-ids
          [--allow-missing]         # --from-ids 有缺失时继续
          [--no-bom]                # CSV 不带 BOM
          [--force]                 # 覆盖同名三件套
          [--app-db PATH]
          [--embedding KIND]        # 只有 --from-query 用得到
```

**来源三选一，恰好一个**（不给或给两个 ⇒ **3**；与 `mm-config` 的 `--list|--set` 同一条裁定）。

`--embedding` 在表里，但**只有 `--from-query` 会读它**——与 `mm-vector`（只有 `--similar` 要它）同一格。所以 `without_embedding` 那份手写清单**不动**（§7）。

#### `--out` 与 `--force`：与 `mm-snapshot` **故意不同**

`mm-snapshot` 的 `--out` 语义是"这里要出现一份完整副本"，所以目标非空 ⇒ 3，`--force` ⇒ `rmtree`。导出的语义是"往一个目录里放三个文件"，所以：

* `--out` 不存在 ⇒ 新建；
* 存在、是目录 ⇒ 允许（导出的产物就是三个文件，不是目录树）；
* 存在、**不是目录** ⇒ **3**；
* 目标里**已经有本命令会写的同名文件**且没 `--force` ⇒ **3**，消息列出是哪几个；有 `--force` ⇒ 只 `os.replace` 这三个，**目录里别的东西一个字节都不动**（`--force` 在这里不是 `rmtree`）。

**绝不 rm 整个目录**：导出的目标是用户自己的工作目录，可能已经有他上一版的手稿。

#### 产物三件套（文件名钉死）

设 `--out D`、来源第一个 kind 记作 `<tag>`（`--from-query` / `--from-ids` 时 `<tag>` = `query` / `ids`）、时间戳 `<stamp>` = `YYYYMMDD-HHMM`（**上海**，复用 `query._now_text` 的口径）：

| 文件 | 内容 | 何时没有 |
|---|---|---|
| `D/<tag>-<stamp>.<jsonl\|csv>` | 数据 | 永不（0 行也写，只有表头 / 空文件） |
| `D/<tag>-<stamp>.codebook.csv` | 变量字典 | 永不（0 行也写，只有表头 + 每列一行） |
| `D/<tag>-<stamp>.manifest.json` | 出处 | 永不 |
| `D/<tag>-<stamp>.query.mmq` | 语句原文 | 只有 `--from-query` |

**四个文件一个 `<stamp>`**：同一秒里的两次导出会撞名 ⇒ 第二次没 `--force` 就 **3**（可观测，不是覆盖）。

#### 输出（默认形态，人读）

```
目标：_scratch/out（新建）
库：_scratch/bge/mm  store_id 35925e8f8a17  head 2  AS OF 2（缺省 = 当前提交点）
取数：answer 活行 84 · 墓碑 0 · 区过滤 0 ⇒ 84；order src_id
列：12（不含 body_html；--with-html 会加上它——全库量级见 §1.3）
写：answer-20261108-1120.jsonl            312,115 B  sha256 05d5f8d21f6de270…
    answer-20261108-1120.codebook.csv       ⟨实际字节⟩
    answer-20261108-1120.manifest.json      ⟨实际字节⟩
# 三件套：数据 / 变量字典 / 出处。少一件就引不了——manifest 钉着 store_id + AS OF 2 + 命令原文 + 每个文件的 sha256
# 复现这一份：同一条命令 + 同一个 --at 2 ⇒ 数据文件的 sha256 应当相同
# 机器形态就是 manifest（本命令不给 --json：导出本来就落三个文件，再加一种机器形态就是两份）
```

（`312,115 B` 与 `05d5f8d2…` 是**实测**：84 行 answer、12 列、不含 `body_html` 的 JSONL。`codebook` / `manifest` 的字节数本轮**没有实测**，实施时按真写出的文件填——本文件里凡写 `⟨实际字节⟩` 的地方都不许预先编一个数。）

#### 空 / 错 / 部分失败

| 情形 | 退出码 | 行为 |
|---|---|---|
| `--kind` 不是这个库的一类 | **3** | 消息列出 `store.kinds()`（与 `mm-relational` 同一句口径） |
| `--columns` 里有这个 kind 没有的列 | **3** | 列出该 kind 的列（**绝不静默忽略**：表头少一列却没人报） |
| `--kind comment`（这一类零行） | **0** | 三件套照写；数据文件 0 行；**盘上不多出 0 字节 `comment.rows`** |
| 空库（`head=0`） | **0** | `AS OF 0`；三件套照写；manifest `rows: 0` |
| `--at SEQ` 且 `SEQ > head` | **3** | 引擎 `read_at` 抛 `ValueError`，`main()` 打成 3；消息带 `head` 的实际值 |
| `--at 0` 且 `head > 0` | **0** | 导 0 行 + 一行警告（`0` 是回填快照，新库上它是空的）+ manifest `as_of: 0` |
| `--from-ids` 名单里有不存在的 id | **3** | **一个文件都不写**，消息列出**全部**缺失 id（不止第一个） |
| 同上 + `--allow-missing` | **0** | 导存在的；manifest `missing.ids` 与 `missing.n` 各记一份 |
| 序列化后超过 `--max-bytes` | **3** | 消息给"要写 N 字节、上限 M"；**目标目录零文件、无 `.tmp` 残留** |
| 库被别的进程占着 | **2** | 开库时由引擎抛（`mm-*` 一律如此） |
| `--from-query` 语句语法错 | **3** | `QuerySyntaxError` 是 `ValueError` 子类，`main()` 打成 3；消息里是**用户写的那一句**（复用 `query._where_fragment` 的口径） |

**部分失败只有一种，而且是开关打开才有的**：`--from-ids --allow-missing`。默认**宁停不混**——一份"少了 3 条但长得一模一样"的数据集是最难发现的错，而研究者点一个开关就能接受它，代价写在他眼前。

#### 上限与代价

* **行的上界**：`--limit` 缺省 0 = 不限。真库 1756 行全量 43 ms，课程规模不需要闸。
* **字节的上界**：`--max-bytes` 缺省 256 MiB。**先序列化到内存、过闸、再用临时文件 + `os.replace` 落盘**（`mm-snapshot` 的"最后落提交点"同一条顺序纪律：失败不留半成品）。
* **`--vectors` 的代价**：616 条 × 512 维，文本（`%.6f`）**3,001,781 B**、f32-base64 **≈1.7 MB**（2048 B 原始 ⇒ 2732 B base64，×616）。默认 `none`。
* **`--with-html` 的代价**：1,086,661 B → 1,600,858 B（**+514,197 B**）。
* **不调 `mm-stats`**：它的 `--json` 是 **1,070,619 B / 209 ms**，是整份 manifest 的一千倍。manifest 的每个数都从引擎属性直接读（`head` / `vector_space_dim` / `embedding_recorded` / `live_rows` / `rows_in`）。

### 3.4 三件套的格式

#### ① 数据文件

**JSONL（缺省）**：一行一条记录，`sort_keys=True`、`ensure_ascii=False`。

```json
{"kind": "answer", "src_id": 517645189, "author_id": "02885f65…", "question_id": 296027310, "body_text": "美国劳工部…\nCE Publications…", "created_at": 1690000000, "created_at_sh": "2023-07-22T10:26:40+08:00", "voteup_count": 1784, "…": "…"}
```

* `kind` 与 `src_id` 是**恒在的两列**（`src_id` 保持 int，不转字符串）。
* `created_at` / `updated_at` **双写**：原值（epoch 秒 int）+ `*_sh`（`cli._fmt_time`，`Asia/Shanghai` + `+08:00`）。理由抄审计页：同一个时刻在两个口径下不是同一段时间。
* `vector` / `vector_b64` 按 `--vectors` 出现或不出现。
* **键的缺失是有信息的**：这一行没有这个键 ⇒ 不写它（不是写 `null`）。

**CSV**：RFC 4180 + BOM（`--no-bom` 关）。`\r\n` 换行、`"` 双写、**最小引用**（只在含 `,` `"` `\r` `\n` 时引用）。

**为什么是"最小引用"而不是"全引用"**：`query._csv_cell` 现在是**全引用 + `\r\n`**，`time_ops._audit_csv` 是**最小引用 + `\n`** —— 同一个产品里两种方言。**方言只有一个，而且必须是 `csv.writer` 的默认**：默认值不需要写参数，两处各写一次就会漂；要"全引用"就得在两处都显式写 `QUOTE_ALL`，那是迟早会漏的一行。

**CSV 的三态宿命**：`null` / 缺键 / 空串在 CSV 里**都只能是空单元格**。所以 **CSV 必须配 codebook**（下面那个文件就是为此存在的），而且 codebook 的表头要写死这件事。

#### ② `codebook.csv`（变量字典）

列固定：

```
kind,column,declared,json_type,n_rows,n_present,n_null,n_blank,n_absent,n_distinct,unit,note
```

| 列 | 含义 | 从哪来 |
|---|---|---|
| `declared` | 这一列在 `schema.json` 里声明过（Y/N） | `store.columns_of(kind)` |
| `json_type` | 本份导出里观测到的类型集合：`int` / `str` / `float` / `mixed` / `all_null` | 逐值 `type()` |
| `n_present` | 键在行里的行数 | 逐行 |
| `n_null` | 键在、值是 `null` | 逐行 |
| `n_blank` | 键在、值是空串（`""` 或全空白） | 逐行 |
| `n_absent` | 行里**没有**这个键 | 逐行 |
| `n_distinct` | 本份导出去重后的取值数；**行数 > 10000 时写 `—` 并在 `note` 说"太大不算"** | 逐值 |
| `unit` | `epoch_s`（时间）/ `count`（计数）/ `id` / `text` / `flag`（0/1）/ 空 | **按列名规则 + 观测**，不是手写表 |
| `note` | **一句人话**，见下 | 规则生成 |

`note` 的生成规则（写死，可判，这是 codebook 的灵魂——它是"口径"而不是元数据）：

| 条件 | `note` |
|---|---|
| `n_null == n_rows` 且 `n_rows > 0` | `整列都是 null：这一列在库里从没被填过，不要拿它做统计` |
| `n_absent > 0` | `这 N 行没有这个键（与 null 不同：键不存在）` |
| `n_blank >= 0.3 × n_rows` | `空串占 X%：空串是「抓到了但内容是空」，不是缺失` |
| `json_type == mixed` | `同一列出现多种类型：下游按文本读会静默转型` |
| `json_type == all_null` | 同第一条 |
| 以上都不满足 | 空 |

**真库上的样子**（三态计数是实测；`n_distinct` 只有 `headline` 那一个是实测的 715，其余写 `…`）：

```
kind,column,declared,json_type,n_rows,n_present,n_null,n_blank,n_absent,n_distinct,unit,note
answer,excerpt,Y,all_null,84,84,84,0,0,0,text,整列都是 null：这一列在库里从没被填过，不要拿它做统计
article,voteup_count,Y,all_null,178,178,178,0,0,0,count,整列都是 null：这一列在库里从没被填过，不要拿它做统计
user,headline,Y,str,1139,1139,0,419,0,715,text,空串占 36.8%：空串是「抓到了但内容是空」，不是缺失
answer,body_text,Y,str,84,84,0,1,0,…,text,
pin,source_pin_id,Y,mixed,271,271,269,0,0,…,id,同一列出现多种类型：下游按文本读会静默转型
```

**注意 `n_distinct` 的口径**：它是**本份导出内**的去重数，不是 `mm-stats --json` 列直方图里的那个（那个按 kind 全表算）。同一列，筛过的导出与全表可以给出两个数——这不矛盾，但**要写在 codebook 的表头那一行里**，否则两个页面各说一个数，用户会以为其中一个是错的。

（`answer.body_text` 的 `n_blank=1` 就是那条空串。实施时按代码算，**不许照抄本表**：本表是"输入长什么样"的说明，不是期望值。）

#### ③ `manifest.json`

> 形状示意：`store_id` / `head` / `as_of` / `rows` / 数据文件的 `312115` 与 `05d5f8d2…` 是**实测**；`codebook` 的 `1412` 是**示意**（本轮没量），实施时按真写出的文件填。

```json
{
  "format": "sentidb-export/1",
  "tool": {"name": "sentidb", "version": "0.1.0", "command": "mm-export --store … --kind answer --out …"},
  "store": {"path": "_scratch/bge/mm", "store_id": "35925e8f8a17", "head": 2, "as_of": 2,
            "embedding": "BgeEmbedding", "vector_dim": 512},
  "source": {"kinds": ["answer"], "columns": ["src_id", "author_id", "…"],
             "query": null, "workspace": null, "format": "jsonl", "vectors": "none"},
  "funnel": [{"stage": "活行", "n": 84}, {"stage": "墓碑", "n": 0},
             {"stage": "区过滤", "n": 0}, {"stage": "limit", "n": 0}, {"stage": "导出", "n": 84}],
  "counts": {"rows": 84, "columns": 12, "bytes": 312115},
  "missing": {"n": 0, "ids": []},
  "files": [{"name": "answer-20261108-1120.jsonl", "bytes": 312115, "sha256": "05d5f8d21f6de270…"},
            {"name": "answer-20261108-1120.codebook.csv", "bytes": 1412, "sha256": "…"}],
  "generated_at": "2026-11-08T11:20:00+08:00",
  "generated_at_utc": "2026-11-08T03:20:00Z"
}
```

三条硬要求：

1. **`as_of` 是数字，不是 `"head"`**。写 `"head"` 的 manifest 明天仍然"对"，而数据已经变了——那是最坏的一种对。
2. **`files[].sha256` 覆盖数据文件与 codebook**（manifest 自己不算：它含 `generated_at`，两次必然不同）。这就是"逐字节可复现"的可判形态：**跨进程跑两次，两个 sha256 相同**。
3. **`command` 是原文**，从 `sys.argv` 抄一份空格拼接的形态（不重新拼参数表：重拼的那一份迟早与实际执行的不同）。

`funnel` 的每一层**必须是这一次真的发生了的读数**，不许用 `len(rows)` 反推（那会让五层恒等，是一条恒真判据）。

`--from-query` 的漏斗用 `HybridResult` 自带的那一份（`plan.m_rows` / `plan.n_live` / `work.vector_scored` / `work.graph_nodes` / `len(result)`），**不重算**：

```
图遍历节点 → 关系侧候选 m → 向量活行 n_live → 真打分 vector_scored → 返回 k → 区过滤 -x → 导出 n
```

`区过滤` 这一层今天是**静默的**：`_filter_to_workspace` 只在"全被丢掉"时才往 stderr 打一句。丢 10 条里的 7 条，什么都不说——而导出的数据集里就是只有 3 条。**漏斗是这一块的立命之处**，不是装饰。

### 3.5 顺序与逐字节可复现

* 记录顺序：按 `(kind 在 --kind 给出的顺序, cli._order_value(src_id))`。`--from-query` 保序（查询自己的名次），不重排。
* `--kind` 多选时，kind 之间的顺序 = **命令行给出的顺序**（不是 `store.kinds()` 的顺序：那个顺序来自 `DEFAULT_SCHEMA` 的声明序，与用户写的无关）。
* 两次导出的 sha256 相同是判据（E3），且必须**跨进程**测（同进程测，dict 插入序会让它假绿）。

### 3.6 网页落点

#### ① 一个 `Download` 响应类型（`webpages/__init__.py`）

```python
class Download:
    """页面想返回一个**文件**而不是一页 HTML。"""
    __slots__ = ("body", "content_type", "filename", "status")
```

* `web_mm.render_page` 的返回类型从 `tuple[bytes, int]` 放宽成 `tuple[bytes, int] | Download`；
* `_handler` 里**唯一那一处** `body, status = self.server.app.render(...)` 后面加一支：`if isinstance(body, Download): self._send_download(body); return`；
* `_send_download` = `_send` + `Content-Disposition: attachment; filename*=UTF-8''<percent-encoded>`。

**为什么不是"把 base64 塞 href"**：§2.2 的表已经算清了——2000 行就到 370 KB，schema 上界下 11.19 MB。浏览器的 `data:` URL 有自己的长度上限（**外部常识，不是本库读数**），而这个上限一旦触发是**静默不下载**：按钮还在、点了没反应。

**25 个既有页面一行不改**：它们仍返回 2-tuple。

#### ② 新页 `/db/export`（`webpages/export.py`，数据库视角，admin）

三屏、一条路：

1. **选来源**：`--kind`（多选，勾 checkbox）/ 粘一条语句 / 粘一列 id。
2. **列与向量**：列默认全选但 `body_html` 默认**不勾**（旁边写它会加多少字节：全库量级 **+514,197**）；向量三档，写清文本档 3.0 MB / f32 档 1.7 MB。
3. **看漏斗 + 下载**：漏斗就是 manifest 里那几层，**先看再下**。下载给四个链接（数据 / codebook / manifest / 语句）。

页面**不内联任何数据**：没有 base64、没有 `<table>` 的数据行、没有把 1756 行渲染成 HTML。页面只有计数与列名。

#### ③ 查询控制台：`③ 导出` 改语义（**这一处要删代码**）

* 按钮从"下载 CSV"改成"把这次结果做成数据集"，链接从 `?…&format=csv` 改成 `/db/export?from=query&statement=…`；
* **删掉** `_wants_run` 里的 `params.get("format") == "csv"` 那一支，以及 5 处 `if params.get("format") == "csv": return "", _csv_text(...)`。

这是本篇唯一"删"的地方，也是最容易被放过的地方：删了它，既有那条 `format=csv` 判据（`test_console_export_is_the_same_data_as_the_table`，断的是 `"得分","类型","编号","摘要"` 这份全引用表头）会红 —— **那条判据要改指向 `/db/export`**，不是删掉。

#### ④ 审计页：`?do=export` 换 `Download`

* 不再拼 `data:text/csv;base64`，改成返回 `Download`（`text/csv; charset=utf-8`，文件名沿用现有的 `审计-<stamp>（上海时间）.csv` 口径）；
* `_audit_csv` 的 writer 换成唯一那一份（§3.4 的方言）；列名一个字不改（`时间（上海）` / `原始记录（世界时）` 那两列**要保留**，那是全篇唯一做对的时间双写）；
* 给 `mm-audit` 加 `--category write|admin`（内部 = 那几个前缀的 OR），把那 5 次 / 4 次调用收成 **1 次**（实测 325 ms → 预计 ~1 次 220 ms 量级，见 §2.2）。

---

## 4. 判据（E1–E20）

每条都要能说出"改坏哪一行会红"，并区分**语义杀**（断言红）与**崩杀**（异常/非预期退出码）。

| # | 判据 | 改坏哪一行会红 | 类型 |
|---|---|---|---|
| **E1** | 夹具含**多行正文 + 逗号 + `"` + 空值**（`D-84`）：`csv.reader` 读回的记录数 == 记录数、每行 == 列数、某条正文里的换行**原样在单元格里** | writer 用 `\n` 当终止符却不引用；或把正文里的 `\n` 替换成空格 | 语义杀 |
| **E2** | **方言唯一**：从"整表导出"与"审计导出"两条路取同一份 writer，产出的换行符与引用形态一致（`\r\n` + 最小引用 + BOM）；含逗号的格子与不含的格子被 `csv.reader` 读成同样列数 | 有人再造一个 writer；或把 `QUOTE_ALL` 写死 | 语义杀 |
| **E3** | **逐字节可复现（跨进程）**：同一 store、同一 `--at`、同一参数在**两个子进程**里跑两次，数据文件与 codebook 的 `sha256` 相同 | 顺序来自 `set` 迭代 / 字符串序排 `src_id` / 把 `generated_at` 写进数据文件 | 语义杀 |
| **E4** | **`--at` 钉死版本**：导出（`--at head=2`）→ 提交一条新行 → 再 `--at 2` ⇒ 两份 sha256 相同；`--at 3` ⇒ 不同 | 导出走 `all_rows`（永远读当前）而忽略 `--at` | 语义杀 |
| **E5** | **`AS OF` 批量口与 `all_rows` 同口径**：同一库、`--at head` 与不给 `--at` 的导出**逐字节相同**；`read_at(seq).all_rows(kind)` 与 `all_rows(kind)` 逐条相同（含顺序、含跳墓碑） | 新方法漏墓碑过滤 / 顺序按行号而非 `src_id` | 语义杀 |
| **E6** | **缺失三分**：夹具三列（全 null 一列 / 有缺键一列 / 有空串一列）。JSONL 里全 null 是 `null`、缺键的**没有那个键**、空串是 `""`；codebook 的 `n_null` / `n_absent` / `n_blank` 各自对上 | writer 把 `None` 与 `""` 都写 `""`；codebook 用 `row.get(c)` 一律计数（三态被压成一个数） | 语义杀 |
| **E7** | **墓碑**：`--kind answer` 在有墓碑的库上导出 n 行、manifest `funnel` 的「墓碑」一层等于 `rows_in(kind) - live_rows(kind)`、那条 id **不出现**；`--from-ids` 名单里含墓碑 id ⇒ 当缺失处理（默认 3） | 「墓碑」那一层写死 0；`--from-ids` 那条路不判 `get_row(...) is None` | 语义杀 |
| **E8** | **`--from-ids` 部分失败**：5 个 id 里 3 有 2 无 ⇒ 默认 **3**、**目标目录零文件**、消息列出**两个** id；`--allow-missing` ⇒ **0**、3 行、manifest `missing.ids` 恰好是那两个 | 默认吞掉缺失（0 + 3 行）⇒ 少了 2 条却看不出来 | 语义杀 |
| **E9** | **零行与空库**：`--kind comment`（真库 0 行）⇒ **0**、三件套照写、数据文件 0 行、codebook 只有表头 + 每列一行、manifest `rows: 0`；**盘上不多出 0 字节 `comment.rows`** | 不判 `live_rows(kind) == 0` 就调 `all_rows`（`_rows_of` 是 `create=not p.exists()` ⇒ 懒建段文件，`mm-info` 的 R3 同一个洞） | 语义杀 + 文件系统断言 |
| **E10** | **`--at 0`**：`head > 0` 的库 ⇒ **0**、0 行、一行警告、manifest `as_of: 0` | 把 `0` 当"没给" ⇒ 悄悄改成 `head` | 语义杀 |
| **E11** | **字节闸**：`--max-bytes 1000` 在 1.25 MB 的库上 ⇒ **3**、消息含"要写 N 字节 / 上限 1000"、**目标目录零文件**、**无 `.tmp` 残留** | 先写盘再算大小；失败留临时文件 | 语义杀 |
| **E12** | **列选择**：`--columns src_id,body_text` ⇒ 表头恰好这两列且**顺序如给出**；`--columns nosuch` ⇒ **3** 并列出该 kind 的列 | 静默忽略未知列（表头少一列，没人报） | 语义杀 |
| **E13** | **`body_html` 默认不出**：默认三件套里没有它；`--with-html` 后数据文件恰好大出「本份导出里所有 `body_html` 值的序列化字节数」（真库**全库**量级是 **+514,197 B**；夹具按实际算，**不许把 514,197 写成常量**） | 默认带上 ⇒ 文件 ×1.47 | 语义杀 |
| **E14** | **向量编码**：`--vectors f32b64` 解 base64 → `struct.unpack('<512f')` 与 `get_vector` 逐元素差 < 1e-6；`--vectors text` 的列能被 `float()` 解成 512 个数；维度取 `vector_space_dim`（**不是写死 512**） | 大端 / 维度写死 | 语义杀 |
| **E15** | **漏斗不说谎**：一条 `FOLLOWING + TOP 40`（真库实际 35 条）的查询，manifest 五层数与 `HybridResult` 的 `plan.m_rows` / `plan.n_live` / `work.vector_scored` / `len(result)` 逐一相等；**区过滤丢 7 条时 `n=7`** | 用 `len(rows)` 反推五层（五层恒等 = 恒真判据）；区过滤丢失仍不记 | 语义杀 |
| **E16** | **manifest 不调 `mm-stats`**：spy 断"导出过程中 `mm-stats` 调用 0 次"；manifest 的 `head` / `store_id` / `vector_dim` 与引擎属性逐一相等 | 图省事把 `mm-stats --json`（1.07 MB / 209 ms）塞进去 | 语义杀 |
| **E17** | **页面不塞 base64**：`/db/export?do=download&format=csv` 的响应 `Content-Type` 是 `text/csv; charset=utf-8`、有 `Content-Disposition`、body 首行是 CSV 表头；页面 HTML 里**不含** `data:text/csv` | 有人又把 CSV 放回 href | 语义杀 |
| **E18** | **页面与 CLI 同源**：同一参数下页面下到的 CSV 与 `mm-export` 写的**逐字节相同** | 页面自己再拼一份 CSV | 语义杀 |
| **E19** | **审计收成一次**：`--category write` 的导出只发起 **1 次** `mm-audit` 调用（spy），取回行 = 5 个前缀的并集（去重后） | 仍发 5 次（20k 行副本实测 325 ms / 5 次全表扫） | 语义杀 |
| **E20** | **六处清单**：49 条 / 32 条 `mm-*` / docstring「四十九」/ epilog「三十二条」/ `names` +1 / `without_embedding` **仍 38** | 漏一处 ⇒ 既有 `test_the_subcommand_lists_agree_with_the_registry` 当场红 | 语义杀 |

**崩杀**（异常而非断言）只留给这几种，其余一律要求"有话说、有码给"：

* `--out` 指向一个已存在的**文件** ⇒ 3（不是 `FileExistsError` 穿出去）；
* 序列化中途 `MemoryError` / `OSError` ⇒ 1，**目标目录零文件、无 `.tmp`**；
* 引擎的 `Corrupt` ⇒ 4（`_open_mm_store` 与 `read_at` 已有的形状门，不在导出里重写）。

---

## 5. 边界与不做

**不做**（每条都写清为什么，免得实施时顺手扩）：

1. **不做 Parquet / 压缩包 / 增量导出。** CSV 与 JSONL 是"不用装东西就能打开"的两档，第三档要引依赖（课程规模：1756 行 1.09 MB，压缩省不下任何实际问题）。
2. **不导出派生结果**（事件、时间线、列直方图）。它们的形状归 04（统计口径）与 06（产出物）；本命令只导"引擎里有的行"。要导事件表，先用 04 定的形状落成 row，再走 `--from-ids`。
3. **不改 `mm-snapshot`。** 它是冷备，语义正确，别合并。
4. **不给 `mm-export` 加 `--json`。** manifest 就是它的机器形态；再加一种就是两份机器形态，迟早分叉。
5. **不做远端上传 / 对象存储。** 交付的边界是"文件落在用户自己的目录里"。
6. **不改 `_table`。** 表格是给人读的展示层，导出不经过它——这正是本篇的立论（§2.3 的 98,043 B 就是"让展示层干交付的活"的代价）。
7. **不动 25 个既有页面的返回类型。** `Download` 是**新增**的一种返回，2-tuple 那 25 处一行不改。

**与既有命令的边界**：

| 命令 | 关系 |
|---|---|
| `mm-relational` | 导出**不替代**它。它是"看一个 kind 有哪些行、按作者/赞数筛"的浏览口（两列）。要变量仍走它去看，要交付走 `mm-export` |
| `mm-query` / `mm-hybrid` | 导出**不重写查询**。`--from-query` 就是把语句交给 `parse_query` + `Query.run`，与 CLI 同一条管道 |
| `mm-version` / `mm-history` | 单条的全列与版本序列仍归它们；导出只导"某一版的一批行" |
| `mm-audit` | 加 `--category`（收 5 次调用），行的形状不动 |
| `mm-snapshot` | 冷备，不是数据集 |
| `mm-stats` | **导出不许调它**（E16） |

---

## 6. 冲突与已知边界（登记，不在本轮解决）

### 6.1 `D-84` 的夹具要求在导出这块的具体形态

夹具**必须**包含：多行正文（一条 ≥3 行、一条 **≥180 行**——后者是为了跨过"一行一条记录"这个错误假设，真库最长一条是 182 行）、含 `--`、含 `,`、含 `"`、含 `<a href=…>`、三种空（全 null / 缺键 / 空串）、一个**零行的 kind**、一条**墓碑**、一条**整数与字符串同名主键**（`user` 是 32 位 hex、其余是十进制数字）。

只造"一行一句、无引号、无空值"的夹具，测出来的是"简单输入下能跑"——这正是 `D-84` 点名的那个错。

### 6.2 `--from-query` 的名次不稳定（不在本轮解决）

`hybrid` 在同一批同分候选上的次序取决于内部迭代顺序。导出**保序**（照抄查询给的顺序），但**不承诺**两次查询给同一个顺序。所以 `--from-query` 的"逐字节可复现"只在**同一次查询结果**上成立：要严格可复现，得把结果集先落成 id 清单（`--from-ids`），再导。**这条写进 `manifest.source`**：`source.stable_order: false`。这是诚实的边界，不是缺陷。

### 6.3 `audit` 表的过滤没有索引（既有，不改）

`read_audit` 除主键外没有索引，三个过滤是全表扫（它自己的 docstring 已登记）。本轮只把"5 次扫"收成"1 次扫"，不建索引——建索引是 `appdb` 的 DDL 变更，影响 `audit` 的写入路径，不属导出。

### 6.4 真库里 `workspace` / `member` / `audit` 都是 0 行

所以"区过滤""审计导出""审批"这三条路**从来没有被真数据走过**。本轮的判据只能靠夹具证明它们**没坏**，不能证明它们**在真实使用下对**。这一条要写进完成报告，**不许**用"实测通过"含混过去。

### 6.5 `body_html` 的去留是产品判断，不是技术判断

它占全库列字符的 **49.1%**（318,018 / 647,055），而 `body_text` 是它的 3.2 分之一（99,418）。默认不导出它，理由是"研究者要的是文本不是标记"；但**判据只钉"默认没有、`--with-html` 有、差额等于实测字节"**，不钉"它对所有人都没用"。

---

## 7. 六处清单：48 → 49（31 条 `mm-*` → 32 条）

| 处 | 位置 | 现在 | 本轮 |
|---|---|---|---|
| ① | `add_parser` 计数 | 48（31 + 17） | **49**（**32** `mm-*` + 17 doc） |
| ② | `set_defaults(handler=_cmd_mm_export)` | 48 | **49** |
| ③ | `main()` 的「缺少子命令（可用：…）」 | 48 个名字 | **+1** |
| ④ | 模块 docstring 的中文数字 | 「四十八个子命令」 | 「**四十九个**」；`mm-export` 归"需要 Embedding"那一档并写明**只有 `--from-query` 要它** |
| ⑤ | `epilog` 两段 | 「三十一条 `mm-*`」 | 「**三十二条** `mm-*`」；名字加进"有 `--embedding`"那段 |
| ⑥ | `tests/test_cli.py` 的 `names` 与 `without_embedding` | 48 / **38** 项 | 49 / **38 项（不动）** |

**`without_embedding` 为什么不动**：口径是"参数表里有没有 `--embedding`"（测试按 `action.dest != "embedding"` 算），不是"会不会用到模型"。`mm-export` 的参数表里有 `--embedding` ⇒ 它不进那份清单。先例是 `mm-vector`（只有 `--similar` 要模型，但参数表里有 `--embedding` ⇒ 也不进）。

`tests/test_authz.py`：未登录清单 **+1**；`MM_WITHOUT_CORPUS` **不加**（`--store` 必填）。

---

## 8. 反例：这块最容易被做成"看起来能用"

**最容易被做成的样子：一个表头 + 几行数据 + 一个下载按钮。** 它骗得过人的原因很具体——**它确实打得开、看得出对**。而它骗人的地方恰好是三个**看不见**的项：

1. **正文在多行处被截断。** 今天已经这样了：真库 35 条命中，交付率 **2.09%**（§2.1）。屏幕上有字、CSV 里有字、文件能打开——**没有任何一处会报错**。所以判据不能是"文件里有正文"，必须是"某条已知多行正文的第 2 行第 3 行的内容在单元格里"（E1）。
2. **没有出处。** 表里没有 `as_of`，今天的 CSV 也没有。明天再导一次，库里多了 3 条回答，两份文件**长得一模一样**，而第二份是"另一个数据集"。所以判据不能是"manifest 里有 store_id"，必须是"**提交一条新行之后，`--at 旧head` 仍逐字节相同**"（E4）。
3. **缺失被压成一个空。** `excerpt` 84 行全 null，导出来是一列空格子。读者看到的是"这一列的值是空的"，真相是"这一列从来没被填过"。这两件事在下游的后果完全不同（一个是"数据缺失"，一个是"这个采集管线根本没跑"）。所以判据不能是"codebook 有 `n_null`"，必须是"**三种空各有一个计数，且夹具里三者都可区分**"（E6）。

还有三个更狡猾的：

4. **"两次导出 sha256 相同"在同进程里测。** dict 插入序会让它绿，换台机器/换个 kind 顺序就红。**必须跨进程**（E3）。
5. **漏斗用 `len(rows)` 反推每一层。** 五层恒等，是一条第 5 类恒真形态（"断言取的值在正确/错误实现下相同"）。必须与 `HybridResult` 自带的那一份逐项比（E15）。
6. **把 CSV 塞进 `<a href="data:…">` 也叫"能下载"。** 2000 行 371 KB 时它真的能下，所以本地一测就绿；到 20,000 行（页面上限）或 note 到 schema 上界（11.19 MB）就**静默不下载**——按钮还在，点了没反应，**没有任何错误提示**。判据必须是"响应的 `Content-Type` 是 `text/csv` 且有 `Content-Disposition`"（E17），不是"点了能下"。

---

## 9. 读数出处（探针脚本，均在 `_scratch/`）

| 脚本 | 量的是什么 | 本文件用到它的地方 |
|---|---|---|
| `_scratch/probe_03_scale.py` | 开库、六类 `all_rows`、正文形状（多行/`--`/空值/制表符/引号）、CSV 与 JSONL 序列化、`read_at` 全表、向量与图规模 | §1.3、§2.6 |
| `_scratch/probe_03_pipeline.py` | `mm-stats --json` 的体量与耗时；`_parse_scored_rows` 与 `mm-query` stdout 的行数关系；`read_at` 的规模曲线 | §1.3、§2.1、§2.5 |
| `_scratch/probe_03_loss.py` | 真库一次 `TOP 40` 查询的 35 条命中：stdout 1,096 行 / 记录 35 行 / 续行 1,061 行；取回 1,176 字 vs 真值 56,172 字 | §2.1 |
| `_scratch/probe_03_phantom.py` | 每类的正文行数分布（最长 182 行）、"以 `\d+\.\d{4}` 开头的续行"（真库 0 条 ⇒ **结构风险，不是现存数据**）、最长正文 6,169 字 | §2.1、§2.6 |
| `_scratch/probe_03_cols.py` | `body_html` 与 `body_text` 的字符比（318,018 / 99,418）、`body_html` 占全列字符 49.1%、`app.db` 各表行数（`audit` 0） | §1.3、§2.2、§6.4 |
| `_scratch/probe_03_audit.py` | `_audit_csv` 在 200/2000/20000 行 × note 0/40/200/4096 下的字节数与 base64 href 字节数；单行 schema 上界 4,434 B | §2.2 |
| `_scratch/probe_03_audit_scale.py` | 20,000 行 `audit` **副本**上 `mm-audit --limit 200/2000/20000` 的耗时与字节；`write` 类 5 次调用的耗时 | §2.2 |
| `_scratch/probe_03_asof.py` | `read_at(2).get_row` 的首/中/末行耗时（26.0 / 9.78 / 1.06 ms）、`all_keys`、`get_vector`、向量导出体量 | §2.5、§3.3 |
| `_scratch/probe_03_types.py` | 三种空的分布（`excerpt` 84 全 null、`headline` 419 空串、`source_pin_id` 269 null）、`created_at` 是 epoch int | §2.6、§3.4 |
| `_scratch/probe_03_rel2.py` | `mm-relational --id` 10 条的逐条耗时与字节（平均 44.9 ms / 24,379 B） | §2.3 |
| `_scratch/probe_03_sizes.py` | 五类各自与全库的 JSONL/CSV 字节数（不含 `body_html` 时全库 1,086,661 B）与 sha256 前 16 位 | §1.3、§3.3 |
| `_scratch/probe_03_html.py` | 正文里的原始 HTML（pin 116/271、article 60/178、`<script` 0）；`mm-history --json` 只有 252 B 无正文；`mm-version --json` 55,987 B / 38.3 ms | §2.1、§2.3 |

**复跑**：`HF_HUB_OFFLINE=1`（向量权重在本地；语义向量要它，否则联网卡住）。python 用
`C:\Users\23916\AppData\Local\Programs\Python\Python311\python.exe`。
