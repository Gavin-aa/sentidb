# 04 分析与统计 · 计划

> 配套设计：`docs/superpowers/specs/research/04-analysis.md`（下称 §X.Y 均指该文件）。
> 本计划**不写实现代码**，只定：改哪个文件的哪一处、判据红在哪、变异钉在哪儿。
> 全部判据用**夹具库**；真库 `_scratch/bge/mm` 只作**验收读数**（§9 的黄金表）。
> 依赖前提：D-88 已落地（`mm-events --similarity 0.72`、`_similarity_components`）。

---

## 0. 顺序、依赖与"不能并行"的地方

```
Task 0  口径原语（analysis.py）           ── 无依赖
Task 1  引擎 fold()                       ── 无依赖（只读口 + 折叠）
Task 2  mm-agg 命令                        ── 依赖 0、1
Task 3  mm-stats 三处修正                  ── 依赖 0（取值表格式化）
Task 4  mm-events footer + --window-days   ── 依赖 0（分位数/百分位原语）
Task 5  mm-timeline month/quarter/year + 摘要   ── 依赖 0（bucket 原语），与 Task 2 共用
Task 6  网页 P25 + /db/events + /db/schema ── 依赖 2、3、4、5（读数先有）
Task 7  收口：六处清单 / 变异 / 文稿引用    ── 依赖全部
```

**不能并行**：Task 2 与 Task 5 都要动"桶起点"的**唯一实现**（`analysis.bucket_start`），
必须 Task 0 先落地；Task 3 与 Task 6 共用"取值表格子"的**唯一实现**，
必须 Task 3 先落地（否则页面与 CLI 各改一次，就是 §2.1 那个病）。

---

## Task 0 · 口径原语：`src/sentidb/analysis.py`（新，纯函数，不 import store）

**Files**：`src/sentidb/analysis.py`（新）、`tests/test_analysis_primitives.py`（新）、
`src/sentidb/mmcmd/events.py`（改：删 `_bucket_of` / `_bucket_label`，改为 import）

**Steps**

1. `nearest_rank(values, q)`：`升序第 floor(q * (len - 1)) 个`；`q` 必须在 `(0,1]`，`values` 为空 ⇒ 返回
   `None`（**不是 0**：没有观测值时的中位数不存在，写 0 是编数）。**不插值、不取平均**。
2. `summarize(values)` → `{n, zeros, missing_unused, p50, p90, p99, mean, min, max}`。
   注意 `zeros` 必须是 `value == 0`（`0.0` 也算），并且**单独计数**，不与缺失混。
3. `BAND_EDGES = (50, 200, 1000)` + `band_of(text, edges)` → `"[0,50) / [50,200) / [200,1000) / [1000,∞)"`。
   边界**回显**用 `band_edges_text(edges)`。
4. `bucket_start(seconds, granularity, tz)`：
   `day` 当天 0 点 / `week` 周一 / `month` 1 日 / `quarter` 季首月 1 日 /  `year` 1 月 1 日；`bucket_label(start, granularity)`：
   `2026-09-01` / `2026-W36` / `2026-09` / `2026-Q3` / `2026`。**时区由调用方传入**（`cli._SHANGHAI`），
   本模块不 import `cli`（与 `src/sentidb/predicate.py` 同一条自包含纪律）。
5. `mmcmd/events.py` 的 `_bucket_of` / `_bucket_label` 改为薄委托（保留函数名，实现搬走）——
   **一处实现，两个门面**；`mm-timeline` 与 `mm-agg` 因此不可能给出不同的桶边界。

**判据**

| 编号 | 断言 | 红的样子 | 杀法 |
|---|---|---|---|
| P1 | `nearest_rank([1,2,3,4], .5) == 2`；`nearest_rank([1,2,3,4], .9) == 3`（floor(2.7)=2 ⇒ 3） | 改成 `round` ⇒ 3 / 3；改成插值 ⇒ 2.5 | 语义杀 |
| P2 | `nearest_rank([], .5) is None`，且 `summarize([])` 的 `p50 is None`（**不是 0**） | 空返回 0 ⇒ 中位数在"没有观测"时变成一个数 | 语义杀 |
| P3 | `summarize([0,0,1])` ⇒ `n == 3`、`zeros == 2`；**缺失不进 `values`**（`summarize` 只收有值的，缺失由调用方另计、单独放在 `missing`） | `zeros` 用 `<= 0` ⇒ 与"缺失"混；`n` 用 `len(values)+missing` ⇒ 分母错 | 语义杀 |
| P4 | `bucket_label(bucket_start(ts, "quarter", tz), "quarter")` 在 2026-08-15 上是 `2026-Q3`（**不是 `2026-09`**） | quarter 分支复用 month ⇒ `2026-09` | 语义杀 |
| P5 | `mm-timeline --bucket month` 与 `mm-agg --by @month` 对同一份夹具给出**逐桶相同**的计数 | 两处各写一份桶起点 ⇒ 边界周/月错位 | 语义杀 |

**变异锚点方向**（`scripts/mutation_mmcmd.py`，新段）

* `MUTAGG00`：`floor` → `round`（`int(q*(n-1))` 改成 `int(round(q*(n-1)))`）—— 被 P1 杀。
* `MUTAGG01`：`zeros` 的判定 `== 0` → `<= 0`，或 `n` 改成"含缺失"—— 被 P3 杀。
* `MUTTML00`：`bucket_start` 的 `quarter` 分支返回月起点 —— 被 P4/P5 杀。

⚠️ 锚点必须钉在**被判据走到的分支**上：`quarter` 分支若没有 P4 就会变成"改了也不红"。

---

## Task 1 · 引擎：`MultiModelStore.fold()`（流式折叠）

**Files**：`src/sentidb/multimodel.py`（新增一个方法 + 一个返回结构）、
`tests/test_mm_fold.py`（新：差分对拍）

**Steps**

1. `fold(kind, *, columns=(), groups=None, measure=...)` —— 签名以"调用方要什么"为准，
   返回一个**不可变**结构（`Folded`），里面是 `groups: [Group]`，每个 `Group` 带
   `key / count / per_column {n, missing, zeros, sum, min, max, values_for_quantile}`。
2. **读口复用**：内部走 `self._rows_of(kind)` + `self._row_at(kind, row_id)`，
   **活行判定与 `all_rows()` 那一处完全一致**（`_row_at` 返回 `{}` ⇒ 跳过）。
   **不许**另写一个遍历；**不许**先 `all_rows()` 再折叠（那就是 v1 的病）。
3. **一趟**：一次 `range(len(seg))` 扫描里同时累计所有度量；`row_reads` 因此恰好 +行数。
4. **内存闸**：单组保留的观测值上限 `FOLD_QUANTILE_LIMIT = 200_000`；超限 ⇒ 该组该列退化为
   等宽 64 桶，并在 `Group.approximated` 里登记（**输出层必须打印出来**，不静默近似）。
5. 维度值取不到的行的处理：进 `Group.missing_dimension` 计数，**不丢**（"没有 created_at 的
   行去哪了"必须能回答，与 `mm-events` 的四类跳过计数同一纪律）。

**判据**

| 编号 | 断言 | 红的样子 | 杀法 |
|---|---|---|---|
| F1 | **差分对拍**：对同一份夹具，`fold()` 的 `count / n / missing / zeros / sum / min / max / p50` 与 `all_rows()` + 手算**逐条相同**（逐组、逐列） | 折叠里任何一处把 `None` 计入分母、或漏掉墓碑跳过 ⇒ 某一组的某个数不同 | 语义杀 |
| F2 | `fold(..., groups=[...])` 时 `store.row_reads` 的增量 == 该 kind 活行数（**恰好一趟**） | 按组重扫 ⇒ 增量 = 组数 × 行数 | 语义杀 |
| F3 | 夹具里放一条**墓碑行**：`fold` 的 `count` 不含它，且与 `all_rows` 相同 | 漏判墓碑 ⇒ count 多 1 | 语义杀 |
| F4 | 夹具里放一条 `created_at is None`：`missing_dimension == 1`，且它**不在**任何时间组里、**在** `count` 里（当 `--by` 不是时间维度时） | 静默丢 ⇒ 合计对不上 | 语义杀 |
| F5 | 造一列 > `FOLD_QUANTILE_LIMIT` 行（可用小上限 monkeypatch）⇒ `approximated` 为真且输出带那句"由 64 桶近似" | 静默换实现 ⇒ 读数是近似的但看起来精确 | 语义杀 |

**变异锚点方向**

* `MUTFOLD01`：`_row_at` 的空返回不跳过（`if not row: continue` 删掉）—— 被 F3 杀。
  ⚠️ 这条**不能**写在 `all_rows` 里，必须写在 `fold` 自己的循环里，否则锚点落在别的函数的
  执行路径上（恒真形态 ④）。
* `MUTFOLD02`：`None` 计入分母（`per_column[n] += 1` 放在判 `None` 之前）—— 被 F1/F4 杀。
* `MUTFOLD03`：按组重扫（把一趟拆成每组一趟）—— 被 F2 杀。

---

## Task 2 · `mm-agg`（新命令）

**Files**：`src/sentidb/mmcmd/agg.py`（新，`def register(sub)` + `_cmd_mm_agg`）、
`src/sentidb/mmcmd/__init__.py`（改：注册这一条）、`src/sentidb/cli.py`（**六处**）、
`tests/test_mm_agg.py`（新）、`tests/test_cli.py`（改：`names` + `without_embedding`）、
`tests/test_authz.py`（改：未登录清单）

**Steps**

1. 参数表：**可设的 7 个**（`--store` / `--app-db` 算服务端供应、C2 不计）——
   `--kind`（append+nargs，与 `mm-events` 同一写法，压平函数复用 `events._flatten_kinds`）、
   `--since` / `--until`（复用 `events._day_bounds`，**不另写一份时区逻辑**）、
   `--by`（append，0..2）、`--measure`（逗号分隔，≤3）、`--top`（缺省 20）、`--json`。
   其中 `--json` 不进界面控件（页面走 `raw_json` 的运行时构建器，C2 认那一路），
   所以 Task 6 需要 **6 个**控件。
2. 开库：`cli._open_mm_store(args, recover="report")`（理由与 `mm-events` 同一句：
   `all_rows` 会懒建 0 字节行段 ⇒ 只读必须走 report 句柄）。
3. 维度解析：列名 → `store.columns_of(kind)` 里查；特殊维度 → `@day/@week/@month/@quarter/
   @hour/@weekday/@len[:…]`。**基数闸**：`n_distinct / 行数 > 0.5` ⇒ 3，消息给这两个数。
4. 度量解析：`count` / `sum|mean|p50|p90|p99|min|max|uniq:C`；列不在所选 kind 上 ⇒ 3，
   消息按**三种理由**分列（没有这一列 / 列在但全空 / 有值）。
5. 走 `store.fold()`；**不自己写 `all_rows` 循环**（否则 Task 1 白做，且 F2 的"一趟"不再成立）。
6. 渲染：表头固定 8 列（组 / 计数 / 占比 / 有值 / 缺失 / 零值 / 度量…）；`合计` 仅在组数 ≥ 2 时打；
   组数 > `--top` 时打 `其余 N 组 X 条`；末尾打**口径三行**（§3.3，三个数现算）。
7. `--json`：`store / kinds / window{from,to,until_inclusive} / by / measures /
   groups[{key, count, share, per_measure{n,missing,zeros,p50,…}}] / total / denominator /
   sampling / skipped`。**组里只给 id，不给标签**（spec §8）。
8. 人读形态给标签：`--by` 里以 `_id` 结尾的维度，用 `store.get_row(EntityKey("user"|"question", id))`
   取 `name` / `title`；组数 > 100 时不解析并**打一行说明**（不静默）。

**六处清单**（README §8，每加一条命令都要改；本任务 48 → **49**、31 → **32**）

| # | 位置 | 改什么 | 漏了会怎样 |
|---|---|---|---|
| 1 | `mmcmd/agg.py` 的 `register` | `sub.add_parser("mm-agg", …)` + `set_defaults(handler=…)` | 命令不存在 |
| 2 | `src/sentidb/cli.py` `main()` 的"缺少子命令（可用：…）" | 由注册表算**不用手改**，但 `tests/test_cli.py` 的 `names` 硬清单要加 | `tests/test_cli.py` 红 |
| 3 | `src/sentidb/cli.py` 模块 docstring 的中文数字 | 「四十八个子命令」→「四十九个」（用例用 `[一二三四五六七八九十]+个子命令` 抓，再与注册表数对拍） | 红 |
| 4 | `src/sentidb/cli.py` `_build_parser()` 的 `epilog` **两段** | 第一段要出现 `mm-agg`（它没有 `--embedding`）；第二段「三十一条 `mm-*`」→「三十二条」 | 两条断言分别红 |
| 5 | `src/sentidb/cli.py` 里那些"哪些命令没有 `--embedding`"的散句 | `mm-agg` 加进同一句（第一段） | 与 §4 同一条断言，红 |
| 6 | `tests/test_cli.py` 的 `names` 硬清单 + `without_embedding` 硬集合 | 两处都加 `mm-agg` | 两条断言红；`without_embedding` 那份是**按参数表算出**的集合与硬清单比对，加命令不改必红 |

**另两处（不在六处里，但会红）**

* `tests/test_authz.py`：`mm-agg` 打 `--store` ⇒ **不进** `MM_WITHOUT_CORPUS`；但**要进**
  未登录拒绝清单（读库命令一律要登录）。
* `tests/test_web_coverage.py`：C1/C2 见 Task 6。

**判据**

| 编号 | 断言 | 红的样子 | 杀法 |
|---|---|---|---|
| A1–A9 | 见 spec §6 同名条目（floor 分位数、零值分母、跨 kind 不可用、fold 对拍、基数闸、窗口边界、长尾守恒、口径三行现算、空库 rc=0） | 同 spec §6 | 语义杀 |
| A10 | 人读有标签、`--json` 只有 id：同一份夹具里 `--by author_id` 的人读首列是名字，`--json["groups"][0]["key"]["author_id"]` 是 hex | JSON 里混进标签 ⇒ 脚本拿到会漂的键 | 语义杀 |
| A11 | `--by` 给 3 个 ⇒ 3；`--measure` 给 4 个 ⇒ 3；`--top 0` ⇒ 3 | 静默只取前两个 / 前三个 | 崩杀（消息里必须含实际收到的个数） |

**变异锚点方向**

* `MUTAGG02`：`--top` 截断后不打"其余 N 组"—— 被 A7 杀。
* `MUTAGG03`：跨 kind 的"不可用"用 `0` 代替 —— 被 A3 杀。
* `MUTAGG04`：口径三行的作者数写死 —— 被 A8 杀（换夹具必红）。

---

## Task 3 · `mm-stats`：取值表与"未统计的列"

**Files**：`src/sentidb/cli.py`（改 `_mm_histogram_shape` 附近，新增 `_histogram_cells`）、
`src/sentidb/optimizer/stats.py`（改 `_column_histogram` 与 `ColumnHistogram` 的 `values_truncated`）、
`src/sentidb/webpages/db_views.py`（改 `_values_text` 为委托）、
`tests/test_mm_stats_columns.py`（新）、`tests/test_optimizer_stats.py` / `tests/test_web_db_views.py`（改）

**Steps**

1. `ColumnHistogram` 加两个可选字段：`values_truncated: dict | None`（`{shown, dropped, reason}`）与
   `samples: tuple[str, ...] | None`。构造期校验（**不靠调用方自觉**）：`values` 超过 64 个 ⇒ 报错；
   `values` 与 `samples` **同时非空 ⇒ 报错**（一个是分布、一个是示例，不能既又）。
2. **判序写死**（四条规则会互相盖，顺序本身就是口径）：
   **① 源码列（`body_html`）→ ② 内存闸（`n_distinct > COLUMN_VALUE_LIMIT`）→
   ③ 比率闸（`n_distinct / n_rows > 0.5`）→ ④ 64 上限**。
   于是 `user.name`（1139/1139）落 ②`over_limit`（仍给 `n_distinct`），
   `answer.body_text`（84/84）落 ③`distinct_ratio`（给 `samples`），两者不会互相冒充。
3. **分布 / 示例的分界**（本任务的核心口径）：③ 的列**不是分布**（每格都是 1）⇒ `values = {}`、
   `values_truncated = {shown:0, dropped:n_distinct, reason:"distinct_ratio"}`、
   `samples = 前 3 个值各截 40 字`。
   **不许**把"截断过的取值表"当分布交出去（那比不给更糟：它把任意 64 条正文摆在"最常见"的位置）。
4. 剩下的列：`values` 上限 `VALUES_SHOWN = 64`（按计数降序、同数按 `str(key)` 排），超出记
   `{shown:64, dropped:n_distinct-64}`。
5. **源码列**：`body_html` 不进 `values`（`reason:"source"`），也不给 `samples`
   —— 与 P18 已有的"源码列：略"同一裁定，这次让 CLI/JSON 跟上，人读打 `源码列：略`（与页面**逐字相同**）。
6. 人读的取值表：`cli._histogram_cells(entry)` 给最多 **6** 个值、每个 **24** 字，后面跟
   `（共 N 个不同值）`；`distinct_ratio` 的列打 `取值太散（267/271 每行一个值）· 示例「…」`；
   `over_limit` 的列打 `不同值 1139（超过 1024，不给取值表）`。
   `db_views._values_text` 改成调用它（**一处实现**）。
7. `mm-stats` 人读多一段「未统计的列」：逐列 `kind.column  reason`，`reason ∈ {0 行, 全空}`
   （共 17 条）；`--json` 多一个 `statistics.columns_absent: [{kind, column, reason}]`
   —— `over_limit` 的列**不在这张表里**，它在主表里带着 `n_distinct` 出现（S3b）。
8. 人读形态**不再**在任何一格里输出超过 40 字的原文（原值只在 `samples` 里、且截断）。

**判据**

| 编号 | 断言 | 红的样子 | 杀法 |
|---|---|---|---|
| S1 | 夹具有一行 `body_html` ⇒ 人读 `源码列：略`；`--json` 的 `values == {}`、`values_truncated.reason == "source"` | 漏特判 ⇒ 513 KB 回来 | 语义杀 |
| S2 | 300 行 / 300 不同值的列 ⇒ `values == {}`、`reason == "distinct_ratio"`、`samples` 3 条各 ≤40 字 | 只看 `n_distinct` ⇒ 给 64 个"每格为 1"的假分布 | 语义杀 |
| S2b | **同一份夹具**里 300 行 / 3 不同值的列 ⇒ `values` 给全部 3 个、`samples` 不存在 | 一刀切 ⇒ 分类列的完整真值被吞 | 语义杀 |
| S3 | `columns_absent` 里 `comment.*` 9 条 `reason == "0 行"`、全空 8 条 `reason == "全空"`（共 **17** 条） | 只打 `（44 列）` | 语义杀 |
| S3b | `user.name`（1139/1139，比率 1.0 且超内存闸）⇒ 主表**有这一行**，`n_distinct == 1139`、`values == {}`、`reason == "over_limit"`；它**不在** `columns_absent` 里 | 走"直接返回 None" ⇒ 这一行消失，读者以为这一列没数据 | 语义杀 |
| S4 | 真库形状夹具的 `--json` < **40 KB**（真库收口后实测 **15,535** 字节） | 放开取值表 ⇒ 逾 40 KB | 语义杀 |
| S5 | `db_views._values_text` 与 CLI 对**同一份 entry** 输出逐字相同 | 两边各写一份 ⇒ 一边多/少 `（共 N 个不同值）` | 语义杀 |
| S6 | 构造期校验：`values` 70 个 ⇒ 抛错；`values` 与 `samples` 同时非空 ⇒ 抛错 | 无校验 ⇒ 某条路径能把两种形态混着塞出去 | 崩杀 |
| S7 | 真库人读形态：**最长行 ≤ 300 字**（今天 318,488 字）、总行数 ≤ **120**（今天 1,866） | 漏掉任一列 ⇒ 最长行立刻破万 | 语义杀 |

**变异锚点方向**

* `MUTSTAT01`：删掉 `body_html` 特判 —— 被 S1/S7 杀。
* `MUTSTAT02`：比率闸改成只看 `n_distinct`（`n_distinct / n_rows > 0.5` → `n_distinct > 0`）—— 被 S2 杀。
  反向的 `MUTSTAT02b`：把比率闸删掉、只保留"截断到 64" —— 同样被 S2 杀（64 个每格为 1 的假分布）。
* `MUTSTAT03`：`values_truncated` 不写 `dropped` —— 被 S2 杀（人是按 `dropped` 判"截了多少"的）。
* `MUTSTAT04`：`distinct_ratio` 的列**同时**给 `values` 与 `samples` —— 被 S6 的构造期校验杀。
  ⚠️ 锚点必须落在 `_column_histogram` 里**真会走到**的那个 `elif` 分支上；写在一个夹具走不到的分支
  上就是恒真形态 ④。

---

## Task 4 · `mm-events`：footer 五行 + `--window-days`

**Files**：`src/sentidb/mmcmd/events.py`（改 `_similarity_components` 的返回值 + `_cmd_mm_events` 的
渲染 + 参数表）、`docs/superpowers/specs/migration/05-events.md`（改：§3 语法、§4 行为、§6 判据、
§8 不做）、`tests/test_mm_events.py`（改）

**Steps**

1. `_similarity_components` **返回一个累加器**（`ComponentResult`）：`{groups, pairs_total, pairs_at_
   threshold, similarity_below_threshold, nearest:[…]}` —— 一趟 O(n²) 里顺便把 §2.6 的读数留下。
   **不新增第二趟**（这是本任务的硬约束：真库 141,246 对，1.83 s）。
2. footer 五行（数字全部来自上面那个累加器 + groups）：
   规模分布/单例率、跨度（中位/最大/>30 天占比）、基线百分位、近重复率、同作者占比。
3. `--window-days W`：边判定加 `|Δt| ≤ W*86400`；`W` 不是正整数 ⇒ **3**；`--json` 加
   `window_days`；不限时该键为 `null`（**不是 0**）。
4. 文案：不加 `--window-days` 时 footer 那行必须写 `这是话题簇，不是"一件事"`（§4.6 的第 3 行）。
5. `/db/events` 页面同步（Task 6）。

**判据**

| 编号 | 断言 | 红的样子 | 杀法 |
|---|---|---|---|
| E1–E3 | 见 spec §6 | 同 spec §6 | 语义杀 |
| E4 | `--json` 的 foot 数与 人读逐条相同（同一份 payload） | 两处各算一遍 ⇒ 迟早不一致 | 语义杀 |
| E5 | `--window-days 7` 的边数 ≤ 不限时边数；且 `--json["window_days"] == 7`；不给时 `is None` | 忘了把 W 参与边判定 ⇒ 两组数相同 | 语义杀 |
| E6 | 五行 footer 的**存在性**：`--json` 里 `scale/singleton_rate/span/percentile/duplicates/
   same_author` 六个键齐 | 少一键 ⇒ 页面取不到（KeyError 在页面里，不在 CLI 里） | 崩杀 |

**变异锚点方向**

* `MUTEVT01`：百分位的分子分母互换（`below/total` → `at_or_above/total`）—— 被 E2 杀。
* `MUTEVT02`：`size == 1` → `size <= 1` —— 被 E1 杀（分母是"组数"，不是"行数"）。
* `MUTEVT03`：`--window-days` 的正数校验删掉（负数当不限）—— 被 W2 杀。

---

## Task 5 · `mm-timeline`：`month`/`quarter`/`year` + 桶摘要

**Files**：`src/sentidb/mmcmd/events.py`（改 `BUCKETS`、`_cmd_mm_timeline` 的渲染）、
`tests/test_mm_events.py`（改）

**Steps**

1. `BUCKETS = ("day","week","month","quarter","year")`；`_bucket_of` → `analysis.bucket_start`；
   `_bucket_label` → `analysis.bucket_label`。
2. 末尾一行**桶分布摘要**：`171 个桶：99 个只有 1 条（57.9%），最大 36 条`；并给**下一个粒度建议**
   （当 `只有 1 条的桶 / 桶数 > 0.5` 且还有更粗的粒度 ⇒ 建议那一档，并说明"这一档读不出形状"）。
3. `--json` 加 `bucket_summary: {buckets, single_item_buckets, max, suggested}`。
4. **不动**既有契约：时区文案、含首含尾、`--limit` 只裁明细、`outside_window` 计数。

**判据**

| 编号 | 断言 | 红的样子 | 杀法 |
|---|---|---|---|
| T1–T3 | 见 spec §6 | 同 spec §6 | 语义杀 |
| T4 | 既有判据全部保持绿：桶标签 ≤ 既有 case、`--limit` 不改桶、0 条时 rc=0 | 顺手改了默认粒度 ⇒ 既有断言红 | 语义杀 |

**变异锚点方向**

* `MUTTML01`：桶摘要的分母用"明细条数"而不是"桶数"—— 被 T2 杀。
* `MUTTML02`：建议粒度的条件用 `>=` 换成 `>`（边界）—— 被 T2 的夹具（4 桶 2 单例 = 恰好 0.5）杀。

---

## Task 6 · 网页落点（**三处**，两处改、一处新）

| 页面 | 落什么 | 为什么是这里 |
|---|---|---|
| **P25 `/db/analysis`（新）** | `mm-agg` 的分析台：左表单（kind 多选 / 起止日期 / 维度 1–2 个 / 度量 1–3 个 / top）、右表格（8 列 + 口径三行）、底部"下一步"两个链接（导出 CSV → 03 导出；看事件 → `/db/events`） | "分析"是一个独立动词；它要 6 个控件与一张宽表，塞进 P14 概览会把那张"卡片墙"变成表单 |
| **P24 `/db/events`（改）** | footer 五行 + 阈值旁边的"第 99.77 百分位" + `窗口` 输入（`--window-days`） | 阈值是在这一页选的，基线就该在这一页出现 |
| **P18 `/db/schema`（改）** | 取值表的"（共 N 个不同值）" + 「未统计的列」段（逐列给理由） | 这一页本来就在讲列；20 列"没有理由地消失"是这一页的洞 |

**C1/C2 的代价（必须显式认账）**

* `tests/test_web_coverage.py::test_c1…` 要求**每个 `mm-*` 在页面代码的字面量里出现** ⇒
  P25 里必须写出 `mm-agg` 字面量；C1 分母 **30 → 31**（32 = 31 有页面 + 1 豁免 `mm-import`），
  `docs/superpowers/specs/frontend/08-coverage-matrix.md` 的 §0.5 / §1 / 命令→页面表都要加一行。
* `test_c2…` 要求**每个非隐藏参数都能在界面设到** ⇒ `mm-agg` 的 `--kind / --since / --until /
  --by / --measure / --top` **六个**都要有控件；`--json` 由 `raw_json(...)` 的运行时构建器覆盖
  （`_dynamic_option_proofs` 认这一路）。
  **这也是我把参数压到 6 个可设项的原因**：每多一个参数就多一个控件 + 一条 C2 证据。

**判据**

| 编号 | 断言 | 红的样子 | 杀法 |
|---|---|---|---|
| C1 | P25 的页面代码出现 `"mm-agg"` 字面量；C1 全绿 | 页面漏名字 ⇒ C1 红 | 语义杀（既有判据） |
| C2 | 六个参数各有一条"填值 → 抓 argv → 断言旗子在里面"的运行时证据 | 漏一个 ⇒ C2 红 | 语义杀（既有判据） |
| C3 | P25 在"0 组"与"夹具空库"两种状态下都渲染出"下一步"，不渲染空表 | 打一张空表 ⇒ 用户以为查询成功但没数据 | 语义杀 |
| C4 | P24 的百分位数字与 `mm-events --json` 逐字相同（页面不重算） | 页面自己算 ⇒ 迟早与 CLI 不同 | 语义杀 |
| C5 | P18 的"未统计的列"条数 == `--json` 的 `columns_absent` 条数 | 页面自己推断 ⇒ 口径漂 | 语义杀 |

---

## Task 7 · 收口

1. **`DECISIONS.md` 加 D-89**（D-88 已被事件层占用）：分位数 `floor` 最近秩、三态分母
   （计数 / 有值 / 零值）、口径三行必带抽样、`fold` 流式折叠、`mm-stats` 的"分布 vs 示例"分界（比率闸 / 源码列排除 / 64 上限）、`mm-events` 的"话题簇 vs 窗口事件"。**判据**：D-89 里点到的每个文件
   都真实存在（`tests/test_doc_references.py` 的既有机制）。
2. **`docs/superpowers/specs/migration/05-events.md`** 补 §4.4（footer 五行 + `--window-days`）与
   §9（"事件"与"话题簇"的用词）。**不改** T2/T3/T4。
3. **`docs/superpowers/specs/frontend/08-coverage-matrix.md`**：C1 分母 30 → 31、加 `mm-agg` 一行、
   加 C2 的六条控件对照。
4. **变异总表**：`scripts/mutation_mmcmd.py` 加 `MUTAGG00–04 / MUTSTAT01–04 / MUTEVT01–03 /
   MUTTML00–02 / MUTFOLD01–03`；每条都要在注释里写明**被哪条判据杀**。
   **守卫**：`tests/test_mutation_anchors.py` 要求"每个锚点在一次真实运行里被走到"——
   跑锚点必须过这一关（否则就是恒真形态 ④）。
5. **不跑全量**：本计划这一轮**不实施**。实施轮的验收见 §9。

---

## 8. 六处清单（汇总，与 README §8 对齐）

加一条命令要同步的**六处**（漏一处即红）：① `add_parser` ② `set_defaults(handler=…)`
③ `main()` 的"可用：…" ④ 模块 docstring 的中文数字 ⑤ `epilog` 两段（含「N 条 `mm-*`」）
⑥ `tests/test_cli.py` 的 `names` + `without_embedding`。
**另两处**：`tests/test_authz.py`（要不要登录 / 打不打 `--store`）、`tests/test_web_coverage.py`（C1/C2）。
⚠️ 上一轮已出过两次"清单漏一项"，所以这六处里**能从解析器算的一律算**（④⑤ 的中文数字、
`without_embedding` 的集合都是"按注册表数出来再对拍"，不是手抄）。

---

## 9. 验收：真库黄金读数（实施完在 `_scratch/bge/mm` 上逐条对）

| 命令 | 必须出现 |
|---|---|
| `mm-agg --kind user --measure p50:follower_count,p90:follower_count` | `1100 有值 / 39 缺失 / 70 零值 / p50 448 / p90 86945` |
| `mm-agg --by kind --measure count,p50:comment_count` | `84 / 178 / 271`，article 那行 `—（这一列在这类行上全空）`，合计 `533 / 355 / 178 / 205` |
| `mm-agg --by @year --measure count` | 2016 `6` … 2026 `320`（60.0%），合计 `533` |
| `mm-agg --kind pin --measure mean:like_count` | `有值 271 / 零值 140 / mean 73.7` |
| `mm-agg --kind pin --by body_text` | **3**，消息含 `267` / `271` |
| `mm-timeline --bucket week` 末行 | `171 个桶：99 个只有 1 条（57.9%），最大 36 条` |
| `mm-timeline --bucket month` | `78 个桶`（`--bucket quarter` ⇒ `36`） |
| `mm-events`（默认 0.72）footer | `396/420（94.3%）`、`跨度中位 99.65 天 / 最大 2233.1 天 / >30 天 16 个（66.7%）`、`p99 0.595`、`第 99.7706 百分位`、`≥0.95：25 对 / 19 条（3.6%）`、`同作者 2/25（8.0%）` |
| `mm-events --window-days 7` footer | `73 条边 / 488 组 / 单例 96.1% / 跨度中位 3.17 天 / 最大 22.7 天` |
| `mm-stats` | 人读 ≤ **120 行 / 最长行 ≤ 300 字**（今天 1,866 行 / 最长 318,488 字）、`--json` ≤ **40 KB**（今天 1,070,599 字节；按"分布 vs 示例"分离后实测估算 **15,535** 字节）、`源码列：略` 出现、`取值太散（267/271 每行一个值）· 示例` 出现、`未统计的列` 段有 **17 条**（9 `0 行` + 8 `全空`；另有 3 条 `over_limit` 在主表里带着 `n_distinct` 出现 ⇒ 17 + 3 = 今天那 20 列，一条不少） |
| `mm-stats --json` | `columns_absent` 17 条；`answer.body_html` 的 `values_truncated.reason == "source"`；`pin.body_text` 与 `answer.body_text` 的 `reason == "distinct_ratio"` 且 `samples` 各 3 条；`pin.state` 的 `values` 仍给 `{normal:269, muted:2}` 全表 |

> 这些数是**验收读数**，不是单测断言：单测用夹具（D-84 的多行 / `--` / 空值），
> 真库用上面这张表人工核一遍。**真库读数变了不改判据，改这张表并写清为什么变**。
