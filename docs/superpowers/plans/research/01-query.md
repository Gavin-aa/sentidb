# 01 · 数据查询 —— 实施计划

> 设计：[`../../specs/research/01-query.md`](../../specs/research/01-query.md)（下称 **spec**）。
> 真库：`_scratch/bge/mm` + `_scratch/bge/app.db`（admin / demo1234）。探针：`_scratch/p01/`。
> **本计划不在本轮执行**（spec §0：本轮只落 spec/plan，`src/` 一个字节不改）。
> 判据一律先红后绿；每条判据都写明"改坏哪一行会红"与"靠什么读数证明它真的红过"。

---

## 0. 总则

1. **不许有二份实现**。本计划新增的每一行代码都要指认它复用的现成函数（spec §3.3）。做不到就说明设计错了，不是实现难。
2. **数字只能来自引擎或 CLI 自己的计数**。任何一个新读数要么来自 `store.row_reads` / `live_rows` / `column_statistics`，要么来自本次命令的计数器；拿不到就写「暂无读数」。
3. **判据分两档**：语义杀（值/集合/顺序不对 ⇒ 断言红）与崩杀（抛异常/退出码错）。每条至少一个语义杀。
4. **避开恒真四形态**（brief §5 第 5 条）：
   - 不许写"恒抛"的判据（如只断言 `pytest.raises(ValueError)` 而不判消息）；
   - 不许用"双侧过滤后的 set 差集"（`got - want == set()` 在 `got` 恒空时也成立）；
   - 不许取一个"正确/错误实现下相同"的值（如断言 `len(rows) == 0` 在空库上也成立）；
   - 锚点不许钉在不执行的代码上（每条变异锚点都要能被 `scripts/mutation_*.py` 的 `--only` 单独选中并**真的改变一个可观测读数**）。
5. **顺序**：先量基线（T0）→ 先加读数（T2/T8 的读数行）→ 再加能力（T3–T7）→ 最后动引擎（T9）。
   理由：读数先有，能力才有判据；引擎最后动，才能用"改前/改后同一批断言"证明引擎的改动**没有改变答案**、只改变了代价。

---

## T0 基线快照（先做，5 分钟，只为后面每条判据都有对照）

**做什么**：把 spec §2 的读数落成一份可 diff 的文件，提交进 `_scratch/`（不入库）。

```
python - <<'PY'            # 逐项调引擎读数，输出 JSON
kind/row：rows_in / live_rows / indexed_columns / vector_live_rows 计数
head / committed_at / temporality_gaps / vector_space_dim / embedding_recorded
row_reads：all_rows 各 kind、scan_index 各列、connection 的 fetches
PY
```

**判据**

| 编号 | 判据 | 读数 |
|---|---|---|
| T0-1 | 基线与 spec §2.0 逐项相等（6 个 kind 的行数、616 活向量、head=2、dim=512） | 差一个就说明库被人动过，后面的读数全部作废 |
| T0-2 | `answer` 的 84 条来自 **8** 个作者 | 这条决定所有"作者维度"的判据（样本只有 8 个，任何 per-author 结论都是 8 个点） |

---

## T1 时间窗搬家：`mmcmd/events.py::_day_bounds` / `_timestamp_of` → `mmcmd/_time.py`

**为什么先做**：spec §3.2 的时间窗与 §2.4 的"唯一一份实现"是同一件事。搬晚了两处会漂。

**步骤**

1. 新建 `src/sentidb/mmcmd/_time.py`，把 `_day_bounds` / `_parse_day` / `_day_start` / `_DAY` /
   `_utc_offset_text` / `_timestamp_of` **原样**搬过去（不改一行逻辑）。
2. `src/sentidb/mmcmd/events.py` 改成 `from sentidb.mmcmd._time import …`，**保留同名再导出**（`_day_bounds = _time.day_bounds`），
   这样 `tests/` 里既有的私有引用不会一次性全红。
3. 在 `_time`（拟建模块） 的模块 docstring 写明"这是时间窗与时间戳口径的**唯一**实现；`mm-timeline` 与
   `mm-relational` 都从这一处取"。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T1-1 | 语义杀 | 同一组 `--since/--until`，`mm-timeline --json` 的 `window.from/to/until_inclusive` 与新模块直算的值**逐值相等** | `_day_start` 的时区算错（+08:00 退成 UTC ⇒ 差 28800） |
| T1-2 | 语义杀 | `--since 2026-03-13 --until 2026-03-12` ⇒ **3**，消息里含"晚于" | 倒置判定从"按天"改成"按端点" |
| T1-3 | 崩溃杀 | `src/sentidb/mmcmd/events.py` 一行没删时，`tests/test_mm_events.py` **全绿**（搬家不改行为） | 搬的时候顺手改了 `_DAY` 或时区 |
| T1-4 | 语义杀 | `_timestamp_of("None")` ⇒ `(None, False)`（"有值但看不懂"），`_timestamp_of(None)` ⇒ `(None, True)`（"没有时间"） | 把两者合并（这是 spec §3.6 里 `no_time` / `bad_time` 要分开的根） |

**变异锚点**

| 锚点 | 变异 | 期望 |
|---|---|---|
| `_day_start` 的 `tzinfo` | 换成 `timezone.utc` | T1-1 红 |
| `_timestamp_of` 的 `isinstance(value, bool)` 分支 | 删掉 | T1-4 红（`True` 会被当成 1970-01-01） |

**反例**：若 `tests/test_mm_events.py` 里有 10 处以上直接 `from sentidb.mmcmd.events import _day_bounds`，
则第 2 步的"同名再导出"必须保留到下一轮，否则红的是测试不是行为——那就变成"改测试让它绿"。

---

## T2 结果形态：`--format table|tsv|json` + 转义 + 说明行 `#!`

**为什么排第二**：spec §2.2 的 1245 行/50 条是**唯一的硬伤**，而且它阻塞所有下游（03/04/06 都要读结果）。
先把"结果能被读"钉住，再谈条件。

**步骤**

1. `cli._table()` 不动（它有 30+ 个调用方）。**新增** `_render_table_cells()`：把单元格里的
   `\r\n`/`\n` ⇒ `⏎`、`\t` ⇒ `⇥`，并返回"被转义的格子数"。
2. 新增 `--format`，三个形态：
   - `table`：`_table()` + 转义 + 收尾行（含 `#! 3 个单元格含换行，已转义为 ⏎`）；
   - `tsv`：表头一行 + 每条记录一行，字段间 `\t`，**反斜杠转义**（`\\`/`\t`/`\n`/`\r`）；说明行进 stderr；
   - `json`：spec §3.5 形态 C 的全部键（`query/window/columns/rows/readings/store`）。
3. 说明行前缀 `#` → `#!`（spec §3.5 / spec §8 的 T4 待定项）。**只改本命令新产出的行**，不改既有命令的行。
4. `rows` 里的数字**原样字符串**（不 `float()`、不 `int()`）。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T2-1 | 语义杀 | `--format tsv --limit 50` 的输出**行数 == 1 + 50** | 删掉 `\n` 转义 ⇒ 1245 行（spec §2.2 的实测） |
| T2-2 | 语义杀 | 同一次查询，`tsv` 的每个单元格与 `json` 的 `rows[i][j]` **逐值相等**（列数、列序、列名都比） | 两种形态各写一份渲染（"二份实现"） |
| T2-3 | 语义杀 | 同一条件跑两次，`--format json` **逐字节相同** | `query` 里塞墙钟 / 塞 `Path` 的绝对形式 |
| T2-4 | 语义杀 | `src_id = 2031283337189381863`（19 位）在 json 里是**字符串**且逐字相等 | 转 float（`2.0312e18` ⇒ 改值） |
| T2-5 | 语义杀 | 正文含 `\n` 的行（真库 `1994799338472375535`，**181 个换行**；另取 `517645189` 的 17 个换行做小样本）在 tsv 里占**恰好一行** | 转义放在 `_table()` 里而不是渲染层（那会连 table 形态的正文一起毁） |
| T2-6 | 崩溃杀 | `--format csv` ⇒ **3**，消息列出 `table/tsv/json` | 加一个没实现的 choice |

**变异锚点**

| 锚点 | 变异 | 期望 |
|---|---|---|
| tsv 的 `\n` 转义 | 删掉 | T2-1 / T2-5 红 |
| tsv 的 `\\` 转义 | 删掉 | T2-2 红（正文含 `\` 的行被多解一层） |
| json 的 `rows` 元素类型 | 改成 `int(...)` | T2-4 红 |

**反例**：`--format tsv` 若选"引号转义"（RFC4180）而不是反斜杠，则 `wc -l` 不再等于行数 ⇒ T2-1 不成立。
这条**必须在实施时先跑一遍 `wc -l` 再决定**，不能凭偏好。

---

## T3 `--where`：交 `predicate.parse`，裸列名四条规则

**步骤**

1. 删掉 `querylang._min_voteup_from()` 与 `PUSHED_COLUMN` 那套形状检查（spec §5）。
2. 新增 `_qualify_bare(text, kinds, store)`：按 spec §3.2 的四条规则补前缀；
   规则 3（歧义）与规则 4（不存在）都抛 `UsageError`（退 3），消息列出候选。
3. 编译产物：`predicate.parse(qualified)` → 一个 `Node`；**保留原文**用于回显与 `--json` 的
   `query.where`（回显用户写的那行字，不是补完前缀的版本——两者都给：`where` 与 `where_qualified`）。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T3-1 | 语义杀 | `--where "answer.voteup_count > 100"` 与 `--min-voteup 100` **逐行相同**（同序、同列） | 编译成 `>=`（多一条 `=100`） |
| T3-2 | 语义杀 | 单 kind 时裸列名 `voteup_count > 100` 与限定名**逐行相同** | 规则 1 没实现（裸名交给 `predicate` 会被拒） |
| T3-3 | 语义杀 | 跨 kind（`--kind answer article pin`）写裸 `voteup_count` ⇒ **3**，消息含 `answer.voteup_count / article.voteup_count / pin.voteup_count` | 规则 3 退化成"取第一个" |
| T3-4 | 语义杀 | 跨 kind 写裸 `created_at` ⇒ **3**（4 个 kind 都有这一列）；写裸 `question_id` ⇒ **不报错**（只有 answer 有） | 规则 2 与 3 的顺序写反（先判歧义再判唯一） |
| T3-5 | 崩溃杀 | `--where "nosuchcol > 1"` ⇒ **3**，消息列出这些 kind 有的列（逐 kind 分组） | 直接交给 `predicate`（`Compare` 会构造成功，执行期才炸） |
| T3-6 | 语义杀 | `--where "answer.voteup_count > 100 and answer.comment_count = 0"` 的结果包含"只在第二支成立"的行 | 只按第一支的区间当答案（`executor` 的既有判据 `test_an_or_predicate_is_never_narrowed_by_one_of_its_branches` 的合取版） |

**变异锚点**

| 锚点 | 变异 | 期望 |
|---|---|---|
| 规则 3 的歧义分支 | 改成 `return first` | T3-3 红 |
| 规则 1 | 删掉（不补前缀） | T3-2 红 |
| `where` 与 `where_qualified` | 只回显后者 | T3-6 的"消息里给原文"那条红 |

---

## T4 投影：`--select` / 缺省列 / 排序键强制追加

**步骤**

1. `--select` 解析成 `列名列表`；列名一律规范成 `kind.column`（spec §3.4 规则 1）。
2. 缺省（不给 `--select`）：`_relational_summary_column()` 那一列 + `kind.src_id`（T3 待定项）。
3. **强制把 `--order` 的键追加到投影末尾**（spec §3.4）。
4. 跨 kind 缺列 ⇒ 该格 `∅`，并把 `skipped.missing_column` 计数（spec §3.6）。
5. `--select *` ⇒ 该 kind 的全部列（跨 kind 时并集，缺的写 `∅`）。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T4-1 | 语义杀 | `--order=-created_at --limit 1` 的输出**含 `created_at` 列** | 不做强制追加（spec §2.9 ② 就是今天的行为） |
| T4-2 | 语义杀 | 跨 kind 缺列写 `∅`（U+2205），**不是空字符串** | 写 `""`（"空"与"缺"混成一件事） |
| T4-3 | 语义杀 | `--select "任何 kind 都没有的列"` ⇒ **3** | 静默返回全 `∅` 的一列（那是假数据） |
| T4-4 | 语义杀 | `--select answer.body_text` 在 tsv 下仍是**一行一条记录** | 投影绕过 T2 的渲染层 |
| T4-5 | 语义杀 | 缺省投影与旧行为的关系：`--kind answer`（不给 select/order/where）的输出**包含**旧的 `src_id` + 摘要列（列序在前），多出来的列只可能来自 `--select`/`--order` | 把缺省列改得面目全非（向后不兼容） |

**变异锚点**

| 锚点 | 变异 | 期望 |
|---|---|---|
| "追加排序键到投影"那三行 | 删掉 | T4-1 红 |
| `∅` 常量 | 改成 `""` | T4-2 红 |

---

## T5 排序与分页（多键 + 强制 tie-break）

**步骤**

1. `--order` 收多键（可重复），每键 `column` 或 `-column`。
2. 用户键之后**一律追加** `kind.src_id ASC`（去重：若用户已经写了 `src_id`，不重复追加）。
3. 分页在排序之后：`matched → sort → [offset, offset+limit)`。
4. 收尾行印实际用的键：`#! 排序: answer.voteup_count DESC, answer.src_id ASC`。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T5-1 | 语义杀 | `--order=-voteup --limit 10 --offset 0` ∪ `--offset 10`（同条件）= `--limit 20` 的**前 20 条**，且**无重复** | 不追加 tie-break（真库 `voteup_count` 有 9 个取值并列、26 行） |
| T5-2 | 语义杀 | 缺省排序在两次运行间**稳定**（同一库、同一条件，逐行相同） | 用 `set` 或 `dict` 的迭代序当排序依据 |
| T5-3 | 语义杀 | 跨 kind 的多键排序：先按用户键、再按 `kind`、再按 `src_id`；两条不同 kind 的同值行顺序可复现 | tie-break 只追加 `src_id`（跨 kind 时 `src_id` 可能撞） |
| T5-4 | 崩溃杀 | `--order nosuch` ⇒ **3** | 直接 `row.get(...)`（`None` 会让排序抛 `TypeError`） |

**变异锚点**

| 锚点 | 变异 | 期望 |
|---|---|---|
| tie-break 追加 | 删掉 | T5-1 红 |
| 排序键的 `-` 解析 | 全部当升序 | T5-1 红（顺序反了） |

---

## T6 跨类合并

**步骤**

1. `--kind` 收多值（`action="append"` + `nargs="+"`，压平——复用 `mmcmd/events.py::_flatten_kinds` 的**同一份**写法，不重写）。
2. 逐 kind 跑 `executor.execute`，各自得 `(matched_kind, scanned_kind)`。
3. 按 `kind.column` 的键空间合并成一张表；缺列 `∅`。
4. `readings.per_kind[kind] = {live, matched}`。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T6-1 | 语义杀 | `--kind answer article pin --limit 0` 的 `total` == 三个 kind 各自 `matched` 之和 | 合并时按 dict 覆盖（同 `src_id` 撞车丢行——真库 answer 与 pin 的 `src_id` 首尾不同，但跨库会撞） |
| T6-2 | 语义杀 | `per_kind` 的分母等于 `live_rows(kind)`（不是"有向量的行"） | 误用 `_collect()`（它的分母是 532/533，spec §2.4） |
| T6-3 | 语义杀 | `--kind comment`（0 活行）⇒ 空表 + **第一种**措辞（"这一类在这个库里 0 行"） | 三种空态合并成一句 |
| T6-4 | 崩溃杀 | `--kind nosuch` ⇒ **3**，消息列 `store.kinds()` | 直接 `all_rows("nosuch")`（会懒建 0 字节段——`mm-info` 的 R3 那个洞） |
| T6-5 | 语义杀 | `--kind` 给 7 个 ⇒ **3** | 上限闸失效 |

**变异锚点**

| 锚点 | 变异 | 期望 |
|---|---|---|
| `total` 的求和 | 改成 `max` | T6-1 红 |
| 上限闸 | 删掉 | T6-5 红 |

---

## T7 宽表：自动补连接

**步骤**

1. `--select` 里出现 `别的kind.列` ⇒ 走 `join.execute_join(store, base=主 kind, joins=[…], where=node,
   aliases=…, selectivity_of=stats.selectivity_of)`。
2. `joins` 由**已声明的引用**推出来，不写第二份外键表——**但先要定"读哪一份声明"**（spec §2.8：两份差三条）。
   本计划的裁定：**以 `relational/schema.FOREIGN_KEYS` 为准**（它是 SQL 侧的声明，且是 `planner.affinity_of` 已经在读的那一份），
   并把 `cascade.REFERENCES` 缺的 `answer.question_id` 与 `users.found_via` **补进 `cascade`**（一处，判据 T7-3）。
3. 内连接丢的行 ⇒ `unmatched["answer.question_id→question"] = n`（spec §3.6）。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T7-1 | 语义杀 | `--select src_id,user.name --kind answer` 的 84 行里，`user.name` **逐条等于** `get_row(user, author_id).name` | 连接键写反（`author_id` vs `src_id`） |
| T7-2 | 语义杀 | `unmatched` 计数 == 手工数的未命中数（真库今天 **0/84、0/178、0/271**） | 内连接丢行不计数 |
| T7-3 | 语义杀 | `cascade.REFERENCES` 与 `relational.schema.FOREIGN_KEYS` 在"kind 列 → kind"这一层**逐条相等**（今天差 3 条） | 只补一半 |
| T7-4 | 崩溃杀 | `--select user.name` 但 `--kind question`（无 `author_id`）⇒ **3**，消息说"question 到 user 没有声明引用，路径是 question ← answer.author_id" | 猜一条路径 |
| T7-5 | 语义杀 | 宽表的行数等于基表行数（今天 84 == 84） | 内连接 + 去重逻辑写错 |

**变异锚点**

| 锚点 | 变异 | 期望 |
|---|---|---|
| `unmatched` 计数 | 恒 0 | T7-2 红（需造一条缺作者的 answer 的夹具） |
| `joins` 的列对 | 交换 src/dst | T7-1 红 |

**夹具**：真库引用完整（0 未命中），所以 T7-2 **必须用合成夹具**造一条 `author_id` 指向不存在用户的
answer（写进临时库，不碰真库）。这一条不写清就一定会写出恒真判据（`0 == 0`）。

---

## T8 三态措辞与读数行

**步骤**

1. 三种空态（spec §3.6）逐字实现，措辞当**契约**（判据里做子串断言，不做全等——但 `#!` 前缀与三个关键词
   `0 行` / `窗口` / `筛掉` 必须出现）。
2. `readings` 六个键：`scanned / matched / total / returned / per_kind / skipped`；`skipped` 四个子键全给 0（不缺键）。
3. 部分失败一律退 0，但任何一项 >0 必须出现在 table 收尾行里。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T8-1 | 语义杀 | 三种空态的输出**两两不同**（用 `comment` 0 行 / 窗口内 0 行 / 谓词筛空三个夹具） | 三种都走"匹配 0 条" |
| T8-2 | 语义杀 | 第三种（谓词筛空）必须印出 `before_predicate`（窗口后 3、谓词后 0） | 只印 0 |
| T8-3 | 语义杀 | `scanned` == `store.row_reads` 的差值（引擎计数器，不是自己数的） | 用 `len(rows)` 冒充（那是 matched） |
| T8-4 | 语义杀 | `--format json` 的 `readings` 里 `skipped` 一定有四个键（全 0 也给） | 省略 0 值 |
| T8-5 | 崩溃杀 | 部分失败（有 `bad_time` 行）退 **0** | 退 1（把"跑通了有缺口"当失败） |

**变异锚点**

| 锚点 | 变异 | 期望 |
|---|---|---|
| 三种空态的分支 | 合并成一个 | T8-1 红 |
| `scanned` 的取值 | 换成 `len(rows)` | T8-3 红 |

---

## T9 引擎三件（最后做，用 T0 的基线当护栏）

### T9-a 主码索引 / 主码等值快路径

**先看清"快"是从哪来的**（避免优化错的东西）：`get_row` 一次 **0.181 ms**，但它**不是 O(1)**——
`_row_ids_of` 的 docstring 明写"有主键索引就查它，**没有就全表扫**"，本库没有主键索引。
它快是因为只读行号、只解析命中那一行；而 `execute_join` 的探测走 `executor.execute`，
每探一次要把 1139 行**逐行 `json.loads`**（`_row_at` 一行一次）⇒ 25 ms/次 × 8 = **201.10 ms**。

**所以这条的验收量是 `fetches`（回表次数），不是"`get_row` 变快了多少"**。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T9-a1 | 语义杀 | `answer⋈user` 的 `fetches['user']` **从 9112 降到 ≤ 20**（① 走索引 ⇒ 8；② 走 `get_row` ⇒ 按"探测次数"计，仍须 ≤ 20） | 探测仍走"读整表" |
| T9-a2 | 语义杀 | 同一连接的 84 行结果**逐行不变**（与 T0 基线逐列相等，含顺序） | 快路径改变了行序或丢了行 |
| T9-a3 | 语义杀 | `rebuild_indexes()` 之后 `verify().ok` 仍为真（新索引是派生结构，能被重建与核对） | 索引没登记进 schema ⇒ `verify` 报 `index:<col>` 缺口 |
| T9-a4 | 崩溃杀 | 快照（`mm-snapshot`）出来的库里**没有** `idx-*.btree` 时，`get_row` 与连接**仍然工作**（只是慢） | 把主码读口改成"必须有索引" |
| T9-a5 | 语义杀 | 连接的单次探测耗时中位数从 ~25 ms 降到 < 1 ms（用 8 次探测的墙钟除出来，不是拍脑袋） | 只把 `fetches` 的计数器改小（那就是假读数） |

> T9-a4 是承重的：`snapshot()` **显式不拷索引**（`D-73` 的订正里写着）。
> 任何"主码靠索引"的改动都必须先证明"没索引时也不坏"。
> T9-a5 是防"把计数器当指标"的那一条：`fetches` 是可以被人为改小的，墙钟不行。

### T9-b 区间节点 `Between`

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T9-b1 | 语义杀 | 时间窗的 `scanned` **== 窗口内行数**（3），不是 58 | `Between` 退化成只下界 |
| T9-b2 | 语义杀 | 把 `--where` 的两个合取支交换顺序，`scanned` **不变** | 只取一支（今天 58 / 29） |
| T9-b3 | 语义杀 | `Between` 与等价的 `And((>=lo),(<hi))` 在**同一批数据**上给出同一批 src_id | 端点开闭搞错（`hi` 写成闭区间，多一条 0 点的行） |
| T9-b4 | 崩溃杀 | `translate.to_sql(Between(...))` **不抛**且渲染成一个 `BETWEEN ? AND ?`（或等价的 `>= ? AND < ?`） | 只加执行器不加渲染 ⇒ 回到 `src/sentidb/relational/executor.py` docstring 里的第 ⑨ 条那个病 |

### T9-c 类型族：端点 vs 列

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T9-c1 | 崩溃杀 | `scan_index('answer','voteup_count','100')` ⇒ `ValueError`，消息给"这一列存的是 int" | 今天的静默 0 行 |
| T9-c2 | 语义杀 | `--where "answer.voteup_count > '100'"` ⇒ **3**（不是 0 行） | 查询层不做归一 |
| T9-c3 | 语义杀 | `--where "answer.voteup_count > 100"` 与 `--min-voteup 100` 逐行相同 | 归一把 `'100'` 转成 `100` 后忘了 `>` vs `>=` |

---

## T10 `--statement` 并轨（`mm-query` 降级为别名）

**步骤**

1. `querylang` 的子句集扩成 `spec §3.2` 那套（`FIND` 多 kind、`FOLLOWING` → 可选 `IN FOLLOWEES OF`、
   `SELECT` / `ORDER` / `SINCE` / `UNTIL` 四个新子句）。
2. `Query` 编译成**与旗标形态同一个中间表示**（`_CompiledQuery`），渲染层共用。
3. `mm-query` 的实现改成"把语句丢给 `mm-relational --statement` 的那条编译"，只保留自己的入口与回显。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T10-1 | 语义杀 | `mm-query "<语句>"` 与 `mm-relational --statement "<语句>"` 输出**逐字节相同**（stdout 与 stderr 都比） | 两处各留一份编译 |
| T10-2 | 语义杀 | `IN FOLLOWEES OF "<url_token>"` 与 `_relational_candidates` 的 `InSet(author_id)` 给出**同一批 src_id** | 两套图过滤 |
| T10-3 | 语义杀 | 旧的 `FIND answer FOLLOWING "x" WHERE voteup_count > 100 SIMILAR "..."` 语法**仍然能跑**（别名期） | 一上来就删旧语法（会让既有测试全红，而那不该是本轮的事） |
| T10-4 | 语义杀 | `FIND article` **不再报错**（spec §5 的替换路径第一条） | 忘了放开 `KINDS = ("answer",)` |
| T10-5 | 崩溃杀 | `--statement` 与旗标同时给 ⇒ **3** | 两个都收（引出"谁覆盖谁"） |

---

## T11 网页落点：P17 `/db/query` 加第 6 个 tab「表格查询」

**为什么在这里**：brief 要求每个设计写"网页落点"。P17 是 `@page("/db/query", "p17-db-query", admin=True)`，
今天有五个 tab（查询语言 / 混合检索 / 相似检索 / 图遍历 / 计划）。

**做法**

1. 新 tab 只做一件事：**把表单编译成 `mm-relational` 的一条命令，然后从 `--format json` 取数**。
   ⇒ 这一页**不许**再写 `_parse_*` 这类正则（`webpages/query.py` 里已有 8 个：`_parse_plan` /
   `_parse_scored_rows` / `_parse_vector_rows` / `_parse_counts` / `_parse_layers` / `_parse_path` /
   `_parse_jobs_total` / `_parse_statement_echo`）。新 tab 再多一个就是**第九份猜测**。
2. 结果表复用 `_table_html()`（它已经做了 `_esc` 与 `data-row`）；CSV 导出复用 `_csv_cell()`。
3. 状态三档沿用页面的既有约定：`_blocked` / `_error_block` / 空态（`<tr data-empty="1">`）。

**判据**

| 编号 | 类 | 判据 | 改坏哪一行会红 |
|---|---|---|---|
| T11-1 | 语义杀 | 页面里的行数 == `--format json` 的 `returned`（**不是**从文本里数出来的） | 用正则解析表格 |
| T11-2 | 语义杀 | 正文含换行的行（`1994799338472375535`，181 个换行）在页面上是**一行**，且 `data-row` 计数 == `returned` | 复用了 `_parse_vector_rows` 的"格内换行算续行" |
| T11-3 | 崩溃杀 | 命令退 3（谓词写错）⇒ 页面上是"参数不合规 + 原文回显"，不是 500 | 只 catch 了 `ValueError` 之外的东西 |
| T11-4 | 语义杀 | 已有五个 tab 的 URL 与输出**不变**（新 tab 不许改旧 tab 的参数名） | 顺手"统一"了旧 tab 的旗标 |
| T11-5 | 语义杀 | 侧栏/覆盖矩阵：`/db/query` 仍是 **1** 个页面（不新增页面） | 把新 tab 注册成新 `@page` ⇒ C1 的分母从 30 变 31 |

---

## T12 文档与裁定

**要改的文件**

| 文件 | 改什么 |
|---|---|
| `DECISIONS.md` | 新增 **D-89**：`mm-relational` 的输出契约（`--format`、`∅`、`#!` 说明行、tie-break 强制、`kind.column` 键空间）；**D-90**：`author_id` 的 help 从"url_token"改成 hex（`D-76` 的落地，今天 help 与裁定相反）；**D-91**：`querylang` 降级为 `--statement` 别名（否掉"单形状查询语言"） |
| `docs/superpowers/specs/migration/README.md` §3 | 时间窗口径从"只在 timeline"改成"两处共用 `_time`（拟建模块）"，并加一句"两个命令的 `window` 键逐字相同" |
| `src/sentidb/mmcmd/__init__.py` 的 `MODULES` | **不动**（不新增模块；`_time`（拟建模块） 不是命令模块，不该进 `MODULES`） |

**判据**

| 编号 | 类 | 判据 |
|---|---|---|
| T12-1 | 语义杀 | `tests/test_every_decision_referenced_in_docs_and_src_exists`（既有）绿：D-89/90/91 三行都要被 docs 与 src 同时点到 |
| T12-2 | 语义杀 | `mm-relational --help` 里**不再出现** `url_token` 作为 `--author` 的取值说明（spec §2.9 ①） |

---

## 六处清单（本设计**不新增命令**，所以只有第 1 处改——"其余六项不变"本身就是判据）

| # | 位置 | 本设计 | 判据 |
|---|---|---|---|
| 1 | `src/sentidb/cli.py` 的 `p_relational.add_argument(...)` 段（约 6737–6761） | **改**：加 `--where/--select/--since/--until/--format/--count-only/--max-rows/--statement/--file/--explain`，`--kind` 从单值改多值 | T3/T4/T2 各判据 |
| 2 | `set_defaults(handler=_cmd_mm_relational)` | **不变** | 注册表里 48 个仍是 48 |
| 3 | `main()` 的"缺少子命令（可用：…）" | **不变** | `tests/test_cli.py` 的 `names` 硬清单（第 2496 行起）绿 |
| 4 | `src/sentidb/cli.py` 模块 docstring 的中文数字（`四十八条`） | **不变** | `test_cli.py::test_docstring_chinese_number`（第 2574 行）绿 |
| 5 | `epilog` 的「三十一条 mm-*」（第 5683 行） | **不变** | `tests/test_cli.py` 第 2579 行的 epilog 覆盖断言绿 |
| 6 | `tests/test_cli.py` 的 `names` 与 `without_embedding`（第 2584 行起） | **不变**（`mm-relational` 仍无 `--embedding`） | 同上 |
| + | `tests/test_authz.py` 的 `MM_WITHOUT_CORPUS` / 未登录清单 | **不变**（`--store` 仍必填） | 该文件绿 |

> **这一条要写成显式判据**：改完 T3–T8 之后，**除了第 1 处，六处清单的其余项必须逐字未变**。
> 理由：偷加一条命令最容易在这六处露馅（`migration/README.md` 记着"上一轮已经出过两次清单漏一项"）。
> 反过来也有用：若实施者为了让某个测试绿而去改 `names`，那就说明他加/删了命令——与设计不符。

---

## 网页落点总表

| 页面 | 路由 | 本设计对它做什么 |
|---|---|---|
| P17 查询控制台 | `/db/query` | **加第 6 个 tab「表格查询」**（T11）。**不新增页面**（C1 分母 30 不变） |
| P24 事件与时间线 | `/db/events` | **不动**。但它与本设计共用 `_day_bounds` ⇒ 判据 T1-1 同时覆盖这一页的输入（`--since/--until`） |
| P21 运维 | （三格接线） | **不动** |
| 侧栏 | —— | **不动**（仍是 9 项） |

---

## 风险与顺序

| 风险 | 表现 | 处置 |
|---|---|---|
| **搬迁 `_day_bounds` 把时间线弄红** | `tests/test_mm_events.py` 大量私有 import 断裂 | T1 第 2 步的"同名再导出"必须保留一整轮；不许为了让测试绿去改测试的 import |
| **引擎改动改变答案** | T9-a/T9-b 之后 84 行的**顺序**变了 | T9 的每条判据都比"改前基线"的**逐行相等**（T0 那份），不比 `len()` |
| **`--select` 与 `--order` 的列名空间混乱** | 一半带 `kind.`、一半不带 | 一个形状（spec §3.4 规则 1），单 kind 也带前缀；`--json` 的 `columns` 逐字就是投影 |
| **跨 kind 的 `total` 被当成"全库匹配数"** | 用户拿它当分母 | `per_kind` 必须给；`total` 的语义写进收尾行（"= 逐 kind matched 之和"） |
| **网页又长出一个正则解析器** | 第九个 `_parse_*` | T11-1 的判据钉"行数来自 `returned`"；`--format json` 是本设计给网页的唯一入口 |
| **把 `--limit` 的闸做成静默截断** | 分页分母是假的 | T9 里没有这条，但 T3 的 `--max-rows` ⇒ **3**（spec §3.4） |

**可并行的四组**（互不碰同一个文件）：

| 组 | Task | 主要文件 |
|---|---|---|
| A | T1 | `mmcmd/_time.py`（新）、`mmcmd/events.py` |
| B | T2 | `src/sentidb/cli.py` 的渲染段（新函数） |
| C | T3–T6、T8 | `src/sentidb/cli.py` 的 `_cmd_mm_relational` 一段 |
| D | T9 | `src/sentidb/multimodel.py` / `relational/executor.py` / `relational/translate.py` / `src/sentidb/predicate.py` |

T7 依赖 C 与 D（宽表要 `select` 与连接快路径）；T10 依赖 C；T11 依赖 B；T12 最后。

---

## 完成定义（DoD）

1. spec §4 的 **Q-1 … Q-15** 全部有对应用例，且**每条都在变异后真的红过**（`scripts/mutation_*.py` 的 `--only <锚点>` 各跑一次，把红的那次贴进报告）。
2. 六处清单里"其余六项逐字未变"有一条独立的对账判据（见「六处清单」末）。
3. `mm-relational --format json` 的输出**能被 03/04/06 直接吃**（至少：`columns` 与 `rows` 的对齐、`readings` 的六个键、`window` 与 `mm-timeline` 逐值相同）。
4. 真库上跑一遍 spec §1 的五个问题，**五个都能用一条命令回答**，且每条命令的输出里都能读到"分母 / 匹配 / 本页 / 取数"四个数。
5. 报告里点明**哪一条设计被实测推翻了**（spec §7 的反例表就是给这个用的：如果一条都没被推翻，说明反例写得不够硬）。
