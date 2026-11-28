# 研究工作面 05 · 探索与理解数据 · 实施计划

> 配套设计：`docs/superpowers/specs/research/05-explore.md`（下称 **spec-05**）。
> 本文只写**怎么落、怎么判红、改坏哪一行会红**。**本轮不写实现代码**（总纲 §5.7）。

---

## 0. 交付形状（一屏）

| 项 | 内容 |
|---|---|
| 新模块（采集器，纯函数） | `src/sentidb/profile.py` |
| 新命令（门面） | `src/sentidb/mmcmd/profile.py` 的 `register(sub)` → `mm-profile` |
| 新页面 | `src/sentidb/webpages/db_views.py` 的 P28 `/db/profile`（admin） |
| 注册表 | 48 → **49** 条；`mm-*` 31 → **32** 条 |
| 引擎 | **一行不改**（只读既有 API：`kinds` / `columns_of` / `live_rows` / `all_rows` / `vector_live_rows` / `vector_rows` / `vector_dead_records` / `edge_count` / `node_count` / `_edge_segment(...).edge_records()` / `committed_at` / `head` / `next_seq` / `vector_space_dim` / `embedding_recorded`） |
| `optimizer/stats.py` | **一行不改**（spec-05 §1.4 的三条理由） |
| `mm-stats` / `mm-info` / `mm-verify` | **一行不改**（D-74；`mm-info` 的 10 行被 MI-1 钉着） |

**唯一允许越界到别处的改动**：`db_views._info()` 的两条正则（EC-18）与 `mm-relational --author`
的 help 文案（EC-14）——两者都是"界面在说假话"，本计划的 Task 8 顺手治，**各带一条判据**。

---

## 1. Task 分解

八个 Task。T1–T5 是采集器（纯函数，无 IO），T6 是门面，T7 是页面，T8 是三处"假话"的收口。
**T1 之前先做 T0：造夹具**——没有夹具，下面每一条判据都只能在本库上跑，而本库
恰好缺"提交点有空洞 / 有死向量 / 有墓碑行"这三样（它们是真库上**恒真**的三格，见 §4）。

### T0 夹具（先做，因为它决定后面每一条判据能不能红）

在 `tests/test_mm_profile.py` 里建一份**六类俱全**的夹具库，**必须**覆盖：

| 难点 | 为什么必须有 | 本库有没有 |
|---|---|---|
| `commits.log` **有空洞**（seq 1 与 3，缺 2） | 否则「`commits` 数」恒等于 `head`，A-07 恒真 | ✗ 本库 1,2 连续 |
| 一条**死向量**（同身份换一次向量） | 否则 `vector_rows == vector_live`，把 `live` 写成 `rows` 不会红 | ✗ 本库 dead = 0 |
| 一条**墓碑行**（`delete_many` 之后） | 否则 `n_live - n_present` 与 `rows_in - n_present` 相同 | ✗ 本库删除 0 |
| 正文**多行**、含 `--`、含**空值**（D-84） | 折行会把一格拆成多行；`--` 撞 §0.1 禁项 | ✓ 真库有 |
| 一列**100% NULL**、一列**不同值 > 1024**、一类**0 行** | 缺席三态各要一个真实实例 | ✓ 真库有（8/3/9 列） |
| 一列**单值**、一列**二值且正例 2** | `single_value` / `rare_positive` | ✓ 真库有 |
| 一条**悬空外键** | `dangling_fk` | ✓ 真库有（`pin.source_pin_id`） |
| 两个 `detail_state` 分组上缺失率差 ≥ 50pp | `structured_missing` | ✓ 真库有（39/39 vs 0/1100） |

**判据 T0-1（语义杀）**：夹具自检——`commits != head`、`vector_rows != vector_live`、
`rows_in(kind) != live_rows(kind)` 三条**同时成立**。
红的样子：任何一条不成立 ⇒ 后面的判据全是恒真，这条必须先红着写。

---

### T1 覆盖段（`columns`）

**产物**：`profile.column_readings(store) -> list[ColumnReading]`，逐 kind × 列，
给 spec-05 §3.2 的十四个字段。

**实现纪律**

- 一次 `all_rows(kind)` 拿整表（与 `collect_relational` 同一份取数，**不另写扫描**）。
- `n_live` 来自 `store.live_rows(kind)`（**不是** `len(rows)`——两者在墓碑行上分叉）。
- `n_missing = n_live - n_present`，**不是** `count(None)`。
- `n_empty` 单独数（`value == ""` 且 `isinstance(value, str)`）。
- `n_distinct` 精确（`len(set(present))`）——这是与 `column_statistics` 的分水岭（EC-04）。
- **长文本判定由数据算**：`p90(len(value)) > 64` **或** 该列在 `store.vector_text.values()` 里
  ⇒ 只给 `text_len` + `n_distinct`，`top_values` 为 `None`。
  **不许**写一份"哪些是长文本"的手写清单（那是第二份口径）。
- `top_values` 排序：`(-count, str(value))` —— 同计数时按字面序，保证两次跑逐字节相同。

**判据**

| 编号 | 断言 | 改坏哪一行会红 | 类型 |
|---|---|---|---|
| **A-01** | `user.follower_count` 的 `n_present == 1100`、`n_missing == 39`、`n_live == 1139` | 把 `n_missing` 改成 `count(None)`（在已跳过 `None` 的 `present` 上数）⇒ 39 → 0 | **语义杀** |
| **A-02** | 返回的格数 **==** `sum(len(columns_of(kind)))`（本库 64） | 把 `state != "ok"` 的格过滤掉（"没数据就不给"）⇒ 44 | **语义杀** |
| **A-03** | `user.voteup_count.state == "all_null"` 且 `n_present == 0`、`n_live == 1139` | 把 `all_null` 与 `no_rows` 判成同一支 ⇒ 值变成 `"no_rows"` | **语义杀** |
| **A-04** | `user.src_id.state == "too_many_values"` 且 `n_distinct == 1139` | 让"不同值过多"也返回 `None`（照抄 `COLUMN_VALUE_LIMIT` 那支）⇒ 那一格消失 + 计数拿不到 | **语义杀** |
| **A-05** | `user.headline` 的 `n_empty == 418`、`n_missing == 0`；`user.voteup_count` 的 `n_empty == 0`、`n_missing == 1139` | 把 `""` 计进 `n_missing` ⇒ 第一条变 0/418 | **语义杀** |
| **A-06** | `answer.body_text` 的 `top_values is None` 且 `text_len.p50 == 1035` | 把长文本判定写成"列名等于 body_text"（手写清单）⇒ 夹具里改名的正文列会漏 | **语义杀** |
| **A-07** | `answer.created_at` 的 `n_distinct == 84`（**不是 0**） | 照抄 `column_statistics` 让分桶列 `n_distinct = 0` | **语义杀** |
| **A-08** | `json.loads` 两次运行**逐字节相同**（不含墙钟） | 加 `analyzed_at` | **语义杀** |

**变异锚点方向（T1）**

- `M01`：`n_missing = 0 if n_present else n_live`（把"部分缺失"抹成"没缺失"）→ A-01 红。
- `M02`：`if n_present == 0: continue`（跳过空列）→ A-02/A-03 红。
- `M03`：`n_empty` 改数 `value is None or value == ""` → A-05 红。
- `M04`：分桶列 `n_distinct = 0`（照抄 optimizer 口径）→ A-07 红。

---

### T2 时间段（`temporality` + `observation`）

**产物**：`profile.temporality(store)`、`profile.observation(store)`。

**实现纪律**

- 只对列名叫 `created_at` / `updated_at` 的列做（**不写死 kind 清单**）。
- `min`/`max` 走**真排序**，不许用"扫到的第一行/最后一行"——实测四个 kind 的行序与时间序**都不同**：
  `answer` 第 1 行是 2025-12、末行是 2019-11，而 min 在 2018-10、max 在 2026-10。
- 观测窗：`commits = [seq for seq in 1..head if committed_at(seq) is not None]`，
  `contiguous = (len(commits) == head)`，`span_seconds = last - first`。
- `newest_gap_days = (observation.first - column.max) / 86400`，**负值要点名报警**。
- 时区：展示走 `cli._fmt_time`（**唯一时间口**，D-42）；`covered_days` 按 Asia/Shanghai 切日。

**判据**

| 编号 | 断言 | 改坏哪一行会红 | 类型 |
|---|---|---|---|
| **A-09** | `answer.created_at.min == min(row["created_at"] for row in all_rows("answer"))`（现算，逐字相等） | 换成 `rows[0]["created_at"]` ⇒ 2018-10 变 2025-12 | **语义杀** |
| **A-10** | 夹具上 `observation.commits == 2` **而** `head == 3`（seq 2 缺） | 把 `commits` 写成 `head` ⇒ 2 变 3 | **语义杀**（**本库上恒真**——本库 1,2 连续，所以只在夹具上有效） |
| **A-11** | `observation.contiguous is False` 且 `observation.span_seconds == <夹具差>` | 把 `contiguous` 恒写 `True` | **语义杀** |
| **A-12** | 夹具里造一条 `created_at` 晚于 `observation.last` 的行 ⇒ `newest_gap_days < 0` 且 JSON 里有 `clock_warning: true` | 把负值 `max(0, …)` 抹成 0 | **语义杀** |
| **A-13** | `answer.created_at.covered_days == 62` | 按 UTC 切日 ⇒ 跨日边界的两条会合并/拆开，62 变别的 | **语义杀**（夹具要有一条 23:xx 北京 / 15:xx UTC 的行） |

**变异锚点方向（T2）**

- `M05`：`min/max` 用 `rows[0]` / `rows[-1]` → A-09 红。
- `M06`：`commits = head` → A-10 红（**只在有空洞的夹具上**；本库不红，这是刻意的——它证明本库不能当夹具）。
- `M07`：`newest_gap_days = abs(...)` → A-12 红。

---

### T3 向量 / 图 / 完整性（`vectors` / `graph` / `integrity`）

**实现纪律**

- `expected`（可向量化实体）= **`store.vector_text` 里登记过的 kind** 的活行之和；
  **没有登记文本列的 kind（本库 `user`）不计**。这一条必须读盘上的 `vector_text`，
  **不许**从 `loader.MM_VECTOR_TEXT` 再抄一份（那份是写侧口径；老库没有这一段）。
- `by_kind[].missing_keys` 最多列 20 条（够定位，不做全量转储）。
- 图：`_edge_segment("follow", create=False).edge_records()` 一次读完，出/入度各算一份；
  `zero` 用 `len(kinds_of_users) - len(deg)`，**不是** `nodes - len(deg)`（两者的差是"有节点但没边的人"，
  本库是 0，所以本库上**恒真**）。
- 完整性：只查**声明的外键**（一张固定表：`answer.author_id/question_id`、`article.author_id`、
  `pin.author_id/source_pin_id`、`comment.answer_id/author_id`）。目标集合用**活行**（`src_id`），
  **不用** `rows_in` 的行号空间——墓碑必须让目标"不存在"。

**判据**

| 编号 | 断言 | 改坏哪一行会红 | 类型 |
|---|---|---|---|
| **A-14** | `vectors.expected == 617`、`live == 616`、`by_kind[answer].missing == 1`、`missing_keys == ["2087594052220932233"]` | 把 `live` 换成 `vector_rows`（含死行）⇒ 只在有死向量的夹具上红；把 `expected` 算上 `user` ⇒ 617 变 1756 | **语义杀** |
| **A-15** | 夹具上 `vector_dead == 1` 且 `live == rows - dead` | 把 `dead` 恒写 0 | **语义杀**（**本库 dead = 0 ⇒ 恒真**，只在夹具有效） |
| **A-16** | `graph.out.max == 21`、`graph.in.max == 21`、`out.zero == 530`、`in.zero == 547` | 把出/入弄反 ⇒ 530 与 547 互换 | **语义杀**（本库这两个数**恰好不同**，差 17 —— 挑它就是为了这一条能红） |
| **A-17** | `integrity[pin.source_pin_id].dangling == 1` 且 `examples == ["1917192586822660245"]` | 目标集合改用 `rows_in`（行号空间）⇒ 悬空数变 0（墓碑被当成存在） | **语义杀**（**要夹具里有墓碑**才红） |
| **A-18** | 夹具里所有外键都合法的那一类 `dangling == 0`，且 `integrity` **仍然有那一格**（不许"没问题就不给"） | 过滤掉 `dangling == 0` 的格 | **语义杀** |

**变异锚点方向（T3）**

- `M08`：`expected` 用 `sum(live)` 全 kind → A-14 红。
- `M09`：出度/入度交换 → A-16 红。
- `M10`：`dangling` 用 `rows_in` 的目标集 → A-17 红。

---

### T4 可问性（`answerability`）

**产物**：`profile.answerability(readings) -> list[Verdict]`，**纯函数**：入参就是前面三段的读数，
出参是 12 条 `(id, verdict, why, evidence)`。

**实现纪律**

- **判据表在 spec-05 §3.4，一行一条，写进代码里的常量**（一个 `dict[id, rule]`）。
  规则是 `lambda r: (verdict, evidence)`。
- `why` **不是手写文案**，从 `evidence` 拼：`f"观测窗只有 {n} 次提交（相隔 {s} 秒）"`。
  判据：改 `evidence` 里的一个数 ⇒ `why` 跟着变（A-21 钉这一条）。
- **不许**出现"我们支持 X"这种没有读数的措辞——C-3 的判据会扫。

**判据**

| 编号 | 断言 | 改坏哪一行会红 | 类型 |
|---|---|---|---|
| **A-19** | 12 条**恰好 12 条**，id 集合逐字相等（固定集合，不许多也不许少） | 删一条 / 加一条 | **语义杀** |
| **A-20** | 本库 `observation_series == "no"` 且 `evidence == {"commits": 2, "span_seconds": 3}` | 把判据写成 `commits >= 2` ⇒ 变 `yes` | **语义杀** |
| **A-21** | 把 `readings["observation"]["commits"]` 改成 5 再调一次 ⇒ `verdict == "yes"` **且** `why` 里出现 `5` | `why` 写死文案 | **语义杀** |
| **A-22** | `bot_detection == "no"`；把夹具里那个二值列的正例从 2 改成 30 ⇒ `"yes"` | 判据写成"存在二值列就算能" | **语义杀** |
| **A-23** | 12 条的 `verdict` **不全相同**（至少一个 `yes`、一个 `partial`、一个 `no`） | 判据恒返回同一个值 | **语义杀**（防"恒真"：全 `no` 的实现在本库上也能过前三条） |

**变异锚点方向（T4）**

- `M11`：`observation_series` 判据去掉 `span_seconds` → 只在夹具（3 次提交 / 3 秒）上红。
- `M12`：`verdict` 恒 `"no"` → A-23 红（本库有 3 个 `yes`）。
- `M13`：`why` 改成静态字符串 → A-21 红。

---

### T5 缺口码（`gaps`）

**产物**：`profile.gaps(readings) -> list[Gap]`，十条码（spec-05 §3.6），每条 `(code, where, reading, note)`。

**实现纪律**

- 十条码的判据**只有一处**（`gaps()`）；页面与 CLI 都只渲染，不重新判断。
- 每条 `note` 必须包含"会让哪个结论变假"的一句——判据 A-25 扫这一句里的**动词**（"假答案"/"无意义"/"少一条"）。
- 排序：`(code, where)`，保证逐字节稳定。

**判据**

| 编号 | 断言 | 改坏哪一行会红 | 类型 |
|---|---|---|---|
| **A-24** | 本库 `gaps` 的 `Counter(code)` **逐字等于** `{no_rows:1, all_null:8, single_value:1, rare_positive:5, structured_missing:3, dangling_fk:1, missing_projection:1, heavy_tail:2, identity_mismatch:1, no_observation_window:1}`（共 24 条） | 任何一条判据写错 / 粒度漂（把 8 条 `all_null` 归并成 1 条也会红） | **语义杀**（断的是分布，不是"根数 ≥ N"——后者在少报 10 条时照样绿） |
| **A-25** | 每条 `note` 里都有"会让……变假/无意义/少一条"那一句（非空且不是模板串） | 只给 code 不给后果 | **语义杀** |
| **A-26** | `single_value` 的触发列恰好是 `pin.is_deleted`（本库唯一零方差列）；把夹具里某列改成两值 ⇒ 它从 gaps 里消失 | 判据写成 `n_distinct <= 1`（空列也算）⇒ `user.voteup_count` 那条全空列会同时被报成单值 | **语义杀**（这一条是"全空 vs 单值"的分界，必须两边各一个夹具实例） |
| **A-27** | `heavy_tail` 命中 `user.follower_count`（`max / p50 = 862,998`）与 `user.answer_count`（237），**不**命中 `answer.voteup_count`（59） | 阈值写成 10 ⇒ voteup（59）也命中；阈值写成 1e6 ⇒ follower 漏掉 | **语义杀**（三个数一上两下，挑它们就是为了判据能分得开） |

**变异锚点方向（T5）**

- `M14`：`single_value` 用 `n_distinct <= 1` → A-26 红。
- `M15`：`heavy_tail` 阈值 100 → 10 → A-27 红。
- `M16`：`structured_missing` 比较 `depth` 而不是 `detail_state`（两列同信息）⇒ 在夹具里只改一列时红。

---

### T6 命令门面（`mmcmd/profile.py`）

**产物**：`-m sentidb.cli mm-profile --store … [--kind …] [--json]`。

**实现纪律**

- 开库走 `cli._open_mm_store` 的 `recover="report"` 分支（**唯一**库打开入口，`tests/test_authz.py`
  数的是"每次构造是否都在那一个函数里"）。**不新增`MultiModelStore(` 构造点** ⇒ 那个 3 不变。
- 不写审计、不取写锁、不建段。
- 人读形态的每一行来自 spec-05 §3.8 的模板；**表宽由列名算**（`_table` 既有件）。
- 数字**一个都不现算**：全部来自 `profile.py` 的读数；`store_id` 走 `appdb.store_id`。

**六处清单**（`tests/test_cli.py` 的 ①→②③④④b④c 逐条钉着，漏一处红一处）

| # | 位置 | 改什么 |
|---|---|---|
| ① | 子命令注册表（`mmcmd/profile.py` 的 `register`，被 `mmcmd/__init__.py` 收） | 新增 `mm-profile` |
| ② | `main()` 的「可用：…」提示 | **不用改**（8827232 起从解析器算），但要跑一遍确认它在 |
| ③ | `src/sentidb/cli.py` **模块 docstring**：名字要露脸 + 「四十八个子命令」→「**四十九个**」 | 加一段 `mm-profile` 的说明 + 改计数 |
| ④ | `parser.epilog`：每个名字都要露脸 | 加一句 |
| ④b | epilog **第一段**（"哪些子命令的参数表里没有 `--embedding`"） | `mm-profile` 没有 `--embedding` ⇒ 加进那段 |
| ④c | epilog 里「**三十一条** mm-*」→「**三十二条** mm-*」 | 改计数 |

> ②④b 是**算出来的**（从 `subs` 的 `_actions` 与解析器），③④④c 是**写出来的**——
> 这正是"名字都在、人数写旧了"的那类病，所以 ③ 与 ④c 的判据必须**同时断名字与计数**。

**判据**

| 编号 | 断言 | 改坏哪一行会红 | 类型 |
|---|---|---|---|
| **A-28** | `mm-profile --store <真库> --json` 退 0，且 `json.loads(stdout)` 成功、`format_version == 1` | 混一行人读输出 | **崩杀**（`JSONDecodeError`） |
| **A-29** | 同一条命令跑两次，stdout **逐字节相同** | 加墙钟 / 用 `set` 迭代序 | **语义杀** |
| **A-30** | 人读形态**不含** `body_html` 的任何子串（`data-pid`）且字节 < 64 KB | 把 values 全量打到 stdout | **语义杀**（本库现状 `mm-stats` 是 1.05 MB） |
| **A-31** | `--kind comment`：`columns` 只剩 `comment.*` 的 9 格且全 `no_rows`；而 `observation` / `vectors` / `graph` 与不带 `--kind` 时**逐字相同** | 让 `--kind` 也裁结构读数（D-74 ② 的反面） | **语义杀** |
| **A-32** | `--kind 不存在` ⇒ 3，且错误消息里列出 `store.kinds()` 的六类 | 退 1 或消息不带清单 | **语义杀** + 退码 |
| **A-33** | 空库（`head=0`）：退 0、`observation.commits == 0`、`gaps` 恰好 1 条 `no_rows`、`answerability` 全 `no` | 空库上抛异常 / 打空白 | **崩杀** |
| **A-34** | 跑完前后 `_scratch/bge/mm` 目录**逐字节相同**（含文件数不变） | 走 `create=True` 的段 / 建空段 | **语义杀**（`mm-info` R3 的老洞） |

**变异锚点方向（T6）**

- `M17`：`--kind` 也裁 `observation` → A-31 红。
- `M18`：`print(json.dumps(...))` 前多打一行标题 → A-28 崩杀。
- `M19`：`sorted()` 换成 `set` 迭代 → A-29 红（在有多列的夹具上必红）。

---

### T7 网页落点：P28 `/db/profile`

**落点**：`src/sentidb/webpages/db_views.py`，`@page("/db/profile", "p28-db-profile", admin=True)`。

**侧栏**：`web_mm._nav_html` 的 db 组 **9 → 10** 项，插在「概览」与「浏览」之间：
`概览 / 数据画像 / 浏览 / 查询控制台 / 结构与索引 / 时序 / 事件 / 快照 / 运维 / 配置`。
理由：画像回答"先看有什么"，属于看完规模之后的第二眼（`01-shell-and-nav.md` 的分组理由）。

**页面元素**（四块，全部由**一次** `mm-profile --json` 供给）

1. 四格摘要：实体行 / 有值格 / 缺失格 / 缺口数；
2. 覆盖表：缺席三态各一个**可断言的徽标**（`data-state="all_null|no_rows|too_many_values"`），
   每行显示 `n_present/n_live`、`n_missing`、`n_empty`、`n_distinct`；
3. 时间条：每 kind 一条 `<time data-min data-max>`，观测窗一个独立标记（`data-observation="1"`）；
4. 可问性表 + 缺口清单（`data-verdict` / `data-code`，便于判据按属性抓）。

**判据**

| 编号 | 断言 | 改坏哪一行会红 | 类型 |
|---|---|---|---|
| **A-35** | 侧栏标签逐项相等（9 → 10） | 加页忘改侧栏 | **语义杀**（`tests/test_web_query.py:368` 的逐项相等断言，**不许放宽成 `>= 9`**） |
| **A-36** | P18 的 **`entry is None and live > 0`** 那一支不再说「还没有行」，改成三态名（`全空` / `不同值过多` / `这一类没有行`）；`live == 0` 那一支**一个字不改**（`tests/test_web_db_views.py:1015` 钉的是**另一句**「还没有行，索引还没建（写入第一行时建）」，不许碰） | 保留 `db_views.py:1943` 的 `entry is None → "还没有行"` | **语义杀**（EC-01） |
| **A-37** | P28 的脚注写的 CLI 调用次数 **== 1**（`_counting(app)` 记账） | 页面偷偷再调一次 `mm-info` | **语义杀** |
| **A-38** | 覆盖表的行数 **==** `len(columns)`（64），且每行 `data-state` 非空 | 过滤掉非 `ok` 的格 | **语义杀** |
| **A-39** | `mm-profile` 出现在页面代码的字面量里（C1 要求） | 命令没接进界面 | **语义杀**（`tests/test_web_coverage.py:93`） |
| **A-40** | `--json` 与 `--kind` 两个旗子都在页面代码里出现（C2 要求，非 `_SERVER`） | 忘了写 `--json` → C2 红 | **语义杀**（`tests/test_web_coverage.py:106`） |

**C1 分母**：`frontend/08-coverage-matrix.md` §0.5 的 30 → **31**（`mm-profile` 有页面）；
豁免表**不动**（31 条 mm-* = 31 有页面 + 1 豁免 `mm-import` 这条关系要重写成
「32 = 31 + 1」）。**这一条要改文档与判据两处**，否则 D-86 的双向对账判据会红。

---

### T8 三处"界面在说假话"的收口（各一条判据）

| # | 位置 | 现状（实测） | 改成 | 判据 | 类型 |
|---|---|---|---|---|---|
| 1 | `db_views._info()` + P14 `db_views.py:452` | 硬编码「建库用的向量模型：暂不显示（今天没有命令报出它）」，而 `mm-info` 从 55522ca 起就打了 | `_info` 加两条正则（`向量模型：` / `向量维度：`），P14 直接印；拿不到 ⇒ 「暂不显示」**且带原因** | **A-41**：P14 的 HTML 里有 `BgeEmbedding` 且**不含**「今天没有命令报出它」 | 语义杀 |
| 2 | `src/sentidb/cli.py` 的 `mm-relational --author` help | 写「那里存的是 url_token，不是 hex id」；实测列里是 32 位 hex（EC-14） | 改成「32 位 hex（= `user.src_id`）；`url_token` 请先用 `--kind user --id` 查出 hex」；`require_column` 的报错同样补这一句 | **A-42**：传 `url_token` ⇒ 退 0 但**输出里有一行**「这一列存的是 32 位 hex，你给的看起来像 url_token」 | 语义杀 |
| 3 | `mm-stats` **人读**形态的取值转储 | 1 MB，99.1% 是正文（EC-16） | 只给 top-6 + 其他（`--json` 不动） | **A-43**：`mm-stats` 人读输出 < 64 KB 且不含 `data-pid` | 语义杀 |

> #3 会改 `mm-stats` 的人读输出 ⇒ **与 D-74 的"一个字不改"冲突**，所以它**不在本计划的实施范围**，
> 只登记为建议（spec-05 §5.2-1）。#1 / #2 改的是**假话**（不是读数），可以在本计划里做。

---

## 2. 判据总表（按"先看红"的顺序）

写用例的顺序：**先写断言、跑一遍确认它红、再写实现**。下表"红的样子"是给实现者的第一步。

| 组 | 编号 | 一句话 | 红的时候最先怀疑 |
|---|---|---|---|
| 覆盖 | A-01…A-08 | 缺失/空串/不同值/长文本 | 把 `n_present` 当 `n_live` |
| 时间 | A-09…A-13 | 真排序 + 观测窗 + 时区切日 | 用行序当时间序 |
| 结构 | A-14…A-18 | 向量覆盖/出入度/悬空外键 | `expected` 算进 `user` |
| 可问 | A-19…A-23 | 12 条判据 + `why` 由读数拼 | 判据写成常量 |
| 缺口 | A-24…A-27 | 十条码 + 后果句 | 全空被算成单值 |
| 命令 | A-28…A-34 | JSON 纯净 / 逐字节稳定 / `--kind` 口径 / 只读 | 多打一行、`set` 序 |
| 页面 | A-35…A-40 | 侧栏 10 项 / 三态名字 / 一次调用 | 放宽 `>= 9` |
| 收口 | A-41…A-43 | 两处假话 | 硬编码文案 |

**崩杀 vs 语义杀**：A-28 / A-33 是**崩杀**（`JSONDecodeError` / 空库抛异常），其余全是**语义杀**。
两者都要有——只留语义杀会让"崩了但没断言到"的路径漏出去；只留崩杀则会把错误实现判绿。

---

## 3. 避开恒真四形态（逐条对着本库点名）

| 形态 | 本计划里差点踩到的三处 | 处置 |
|---|---|---|
| ① 恒抛 | A-33 空库如果写成 `pytest.raises` 就变成"恒抛也算过" | 断言**退 0 + 具体读数**，不 `raises` |
| ② 双侧过滤后的 set 差集 | A-24 的"gaps ⊇ 6 条"两侧都从同一份读数来，写成 `set(gaps) - set(expected)` 会因两边同源而恒真 | 断言**逐条的 `where` 与 `reading`**，不是集合包含 |
| ③ 断言取的值在正确/错误实现下相同 | **A-10（`commits == head`）**：本库 1,2 连续 ⇒ 两种实现都得 2。**A-15（`dead == 0`）**、**A-17（墓碑）** 同理 | 三条都**只在夹具上有效**，spec 已标注；本库读数只作"基线快照"，不作判据 |
| ④ 锚点钉在不执行的代码上 | `M06` 锚 `commits = head` 的那一行——若实现写成 `commits = len(list)` 就锚空了 | 变异脚本先 `assert` 锚点串**恰好命中一次**（`scripts/mutation_anchors.py` 既有件） |

**再补一条本仓特有的坑**：`_empty_bucket` 那类"两个键都接受"的实现（`db_views.py:1799` 同时认 `""` 与 `"—"`）
会让"空串 vs 空值"的判据在**只造其中一种**的夹具上恒真。所以 T0 的夹具必须**两种都造**，
且 A-05 断的是**两个数各自的值**（418 / 0 与 0 / 1139），不是"两者不同"。

---

## 4. 变异脚本（`scripts/mutation_mm_profile.py`）

格式照既有 51 个脚本：每条变异 = `(前缀, 文件, 锚点串, 替换串, 期望红的判据编号)`，
外加 **1 条 canary**（把返回值的类型改成 `None`，期望**全部**相关判据红——用来证明脚本真的在改代码）。

| 前缀 | 锚点方向 | 期望红 |
|---|---|---|
| M01 | `n_missing = 0 if n_present else n_live` | A-01 |
| M02 | `if n_present == 0: continue` | A-02 / A-03 |
| M03 | `n_empty` 把 `None` 也算进去 | A-05 |
| M04 | 分桶列 `n_distinct = 0` | A-07 |
| M05 | `min/max` 用 `rows[0]` / `rows[-1]` | A-09 |
| M06 | `commits = head` | A-10 |
| M07 | `newest_gap_days = abs(...)` | A-12 |
| M08 | `expected` 用全 kind 活行之和 | A-14 |
| M09 | 出度/入度交换 | A-16 |
| M10 | 悬空判定用 `rows_in` 的目标集 | A-17 |
| M11 | `observation_series` 去掉 `span_seconds` | A-20（夹具） |
| M12 | `verdict` 恒 `"no"` | A-23 |
| M13 | `why` 改静态字符串 | A-21 |
| M14 | `single_value` 用 `n_distinct <= 1` | A-26 |
| M15 | `heavy_tail` 阈值 100 → 10 | A-27 |
| M16 | `structured_missing` 比较 `depth`（同信息列） | A-24 |
| M17 | `--kind` 也裁 `observation` | A-31 |
| M18 | `--json` 前多打一行标题 | A-28 |
| M19 | `sorted()` → `set` 迭代 | A-29 |
| **R01** | **canary**：把 `column_readings()` 的返回改成 `None` | 全部覆盖类判据（用于证明脚本在跑） |

**计数要跟着改**：`tests/test_mutation_anchors.py` 的 `MUTATION_SCRIPT_COUNT` **51 → 52**。

---

## 5. 文件清单（谁改了什么，一行一处）

| 文件 | 改动 | 判据 |
|---|---|---|
| `src/sentidb/profile.py` | **新增**：五段读数 + 12 条可问性 + 10 条缺口码，全纯函数 | A-01…A-27 |
| `src/sentidb/mmcmd/profile.py` | **新增**：`register(sub)` + `_cmd_mm_profile` + 人读模板 | A-28…A-34 |
| `src/sentidb/mmcmd/__init__.py` | 收 `profile` 模块的 `register` | A-28 |
| `src/sentidb/cli.py` | 六处清单 ③④④b④c + `mm-relational` 的 `--author` help（T8-2） | A-42 + `test_cli` 六处 |
| `src/sentidb/webpages/db_views.py` | **新增** P28；P18 的三态名字（A-36）；`_info` 两条正则 + P14 那行（A-41） | A-35…A-41 |
| `src/sentidb/web_mm.py` | db 侧栏 9 → 10 项 | A-35 |
| `docs/superpowers/specs/frontend/08-coverage-matrix.md` | C1 分母 30 → 31；"32 = 31 + 1 豁免" | D-86 双向对账 |
| `tests/test_mm_profile.py` | **新增**：T0 夹具 + A-01…A-34 | — |
| `tests/test_web_profile_page.py` | **新增**：A-35…A-41 | — |
| `tests/test_cli.py` | `names` 加一条、`without_embedding` 加一条、docstring 计数、epilog 计数 | 六处 |
| `tests/test_web_query.py` | 侧栏 9 项 → 10 项（**逐项相等，不许放宽**） | A-35 |
| `tests/test_web_coverage.py` | 断言不变（C1/C2 自动覆盖新命令与新旗子） | A-39 / A-40 |
| `tests/test_mutation_anchors.py` | 脚本数 51 → 52 | R01 |
| `scripts/mutation_mm_profile.py` | **新增**：M01–M19 + R01 | — |

**不改**：`src/sentidb/multimodel.py` / `optimizer/stats.py` / `src/sentidb/relational/loader.py` / `src/sentidb/appdb.py` / `mmcmd/` 里其它七条。
库上不需要任何一个新 API——这一条本身要写进完成报告（"引擎一行不改"是可验证的：
`git diff --stat src/sentidb/multimodel.py` 为空）。

---

## 6. 真库上的验收读数（实施完必须逐条对上）

这是本计划的**基线快照**。实施后 `mm-profile --store _scratch/bge/mm --json` 必须给出这些数；
**任何一个对不上，先怀疑实现，再怀疑数据变过**（数据变过就重拍这一节，不许改判据迁就）。

| # | 读数 | 期望 |
|---|---|---|
| 1 | `kinds` | user 1139 / question 84 / answer 84 / article 178 / pin 271 / comment 0 |
| 2 | `len(columns)` | **64**（有值 47 · 全空 8 · 无行 9） |
| 3 | `columns[user.follower_count]` | `n_present 1100 / n_missing 39 / n_distinct 750 / p50 451 / max 389212315` |
| 4 | `columns[user.voteup_count]` | `state all_null / n_present 0 / n_missing 1139` |
| 5 | `columns[user.src_id]` | `state too_many_values / n_distinct 1139 / top_values null` |
| 6 | `columns[user.headline]` | `n_empty 418 / n_distinct 715 / n_missing 0` |
| 7 | `columns[answer.body_text]` | `n_empty 1 / text_len.p50 1035 / top_values null` |
| 8 | `observation` | `commits 2 / span_seconds 3 / contiguous true` |
| 9 | `answer.created_at` | `min 2018-10-24 / max 2026-10-01 / covered_days 62` |
| 10 | `question.created_at` | `min 2014-04-03 / max 2026-09-29` |
| 11 | `newest_gap_days` | ≈ **36.4**（2026-10-03 → 2026-11-08） |
| 12 | `vectors` | `rows 616 / live 616 / dead 0 / dim 512 / expected 617 / answer.missing 1` |
| 13 | `graph` | `edges 1151 / nodes 1139 / out.max 21 / in.max 21 / out.zero 530 / in.zero 547` |
| 14 | `integrity` | 只有 `pin.source_pin_id` 一条：`present 2 / dangling 1` |
| 15 | `answerability` | `yes`: semantic_search, topic_cluster, local_subgraph；`partial`: temporal_rhythm, full_text, cross_type_heat；`no`: observation_series, diffusion_graph, influence, bot_detection, same_question_compare, follower_output |
| 16 | `gaps` | **24 条 / 10 种码**，`Counter(code)` 见 A-24 |
| 17 | `--json` 字节 | < 64 KB（现状对照：`mm-stats --json` 1,070,594 B） |
| 18 | 人读行数 | ≤ 130（本库 ≈ 113：64 列 + 24 条缺口 + 12 条可问性 + 头尾） |
| 19 | 用时 | < 1.5 s（实测基线 0.55 s，探针） |

---

## 7. 风险与不做的事

| 风险 | 处置 |
|---|---|
| 精确不同值在 50k 行的库上吃内存 | 峰值与 `collect_relational` 同量级（它本就整表进内存）；spec §4.3 如实写"外推 ≈ 15 s"，**不写成实测** |
| `--kind` 不省时间会被当成 bug | 写进 help 与 spec §4.3；与 D-74 ② 同一条纪律 |
| 12 条可问性会被当成"产品承诺" | docstring + spec §3.4 写死：**它是判据，不是承诺**；判据随读数变 |
| 页面与 CLI 各算一遍 | 页面**只调一次** `mm-profile --json`，脚注照实写调用次数（A-37） |
| `mm-stats` 那 1 MB 的转储让人以为"画像要更多" | spec §5.2-1 已登记为建议；**本计划不改** `mm-stats` |

**本轮不做**（与 spec-05 §7 对齐）：抽样与置信区间、近重复检测、列间相关、
`--since/--until`（属取数面，交接给 01/04）、任何 schema / 标注 / 采集字段的改动。

