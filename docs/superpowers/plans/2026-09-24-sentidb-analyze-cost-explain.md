# 线 2：统计信息 + 代价模型 + 自动选计划 + EXPLAIN — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让系统自己决定一条查询怎么执行——`ANALYZE` 收集并持久化统计信息，一个建立在 P5 实测召回-延迟曲线上的**二维**代价模型在"速度 ↔ 召回"平面上比较候选计划，`EXPLAIN` 说出"选哪个、估计多少、为什么"，而 `--filter-mode`（以及 `--backend`/`--nprobe`）从用户界面降级为调试开关。

**Architecture:** 新增一个自包含的优化器包 `sentidb/optimizer/`（`stats` → `cost` → `plan`，单向依赖，只吃"存活条数 + 谓词选择率 + k"这样的标量）；`SentiDB` 负责把库的状态喂进去（`analyze()` / `statistics()` / `_resolve_plan()`），`query` 与 `explain` **共用**同一个 `_resolve_plan`，所以"EXPLAIN 说的"与"实际执行的"不可能是两件事；统计信息存在数据目录下的 `stats.json`，写入路径沿用既有的 `_invalidate_index` 失效点。

**Tech Stack:** Python 3.11+、NumPy、pytest；不引入任何新依赖。

**上位文档：** `docs/superpowers/specs/2026-09-24-sentidb-database-identity-design.md`（§0 最高目标 / §1 诊断第 2 条 / §3.1 脊柱 / §4.1(7) / §5.2 / §6 / §7 / §8）

**前置计划：** `docs/superpowers/plans/2026-09-24-sentidb-declarative-predicate-dml.md`（线 1：声明式谓词统一 + 写操作走查询层，16 个 Task 已全部执行完）

---

## 范围与前置

**本计划覆盖 spec §5.2 的全部四件事**（统计信息 + `ANALYZE`、代价模型、自动选计划、`EXPLAIN`），以及 spec §1 诊断第 2 条（"执行方式由用户指定"）的修。

**本计划不动盘上格式**：不升 `format_version`、不改 `vectors.seg` / `docs.jsonl` / `tombstones.log` 的布局。唯一新增的盘上文件是本计划自己的 `stats.json`（派生数据，删掉不影响任何查询的正确性）。

**基线**：`python -m pytest -q` → `639 passed, 1 deselected`。**每个 Task 结束时这个数字只能涨，不能跌。**

> 各步写的 `Expected: NNN passed` 是当时算出来的**累计值**。若某个任务在实施中多加了测试
> （评审提缺陷是常事），后面所有任务的数字都要跟着平移——**判断标准始终是「比上一步只多不少」，
> 而不是那个绝对数字**。线 1 的计划因为这类平移改过两次。

### 明确不做（不是遗漏，是刻意的）

1. **§5.3 的"迭代过滤替换翻倍重试"**：它是线 2 的**配套**，但**不在本计划里**。理由有两条：①它改的是执行器的重试策略（`query.candidate_schedule`），而本计划的代价模型正是按现有 `_POST_ROUNDS=4` 的候选预算在估 post 的召回（`cost._rounds` / `cost._post_recall`）——两件事放一起做，模型刚标定好就被自己改掉，谁也说不清哪一半是标定、哪一半是行为变更；②spec §6 的排序写的是"线 2 ├─ 配套"（配套在主线之后），而它需要的"谓词选择率"恰好是**本计划交付的东西**。做完本计划再单开一个计划，是依赖顺序上正确的做法。
2. **线 3 的全部内容**：Growing/Sealed 分段、多段归并、按段墓碑、compaction、一致性级别、后台建索引。本计划一行都不碰，也不为它们预留"以后好扩展"的结构。
3. **线 4 的延伸项**：分区裁剪、缓冲池替换策略、grouping search、量化、WAL。
4. **`search_similar` 的自动选计划**：它没有谓词这一维，计划空间只剩 `backend`/`nprobe`；而 P5 报告 §5.4 已经给出这个规模下的答案（万级数据就该用暴力）。本轮不做，`search --backend` 保持显式选择。
5. **HNSW / DiskANN / 混合检索**（spec §4.2、§5.6 已排除）。
6. **SQL 解析器**：`EXPLAIN` 是一个**子命令**（`sentidb explain …`），不是 `EXPLAIN SELECT …`。spec §10 的修订只承诺"够优化用的最小声明式谓词子集"，本计划不越界。

### 五个关键设计决定（连同理由）

**决定 1：统计信息放独立文件 `stats.json`，不塞进 `meta.json`。**
`storage/catalog.py` 的模块文档已经把 `meta.json` 的定位写死了——"库级、**极少变化**的信息"，创建时写一次、人也能读能改、`git diff` 看得出变化。统计信息两条都不满足：每次 `ANALYZE` 整份重写，而且它主要是一张 16 桶的直方图加一张来源计数表（几十个数字）。塞进去之后，`read_meta` 的每一个读者（`StorageEngine.__init__`、`cmd info`、`event_params` 校验）都要多扛一段与它无关的数据，而 `meta.json` 也会从"这份档案"变成"这份报表"。更实际的一条：`write_meta` / `ensure_meta` 的规则是"创建时写入、打开时不覆盖"，统计信息恰恰是**要反复覆盖**的——两者的写入语义相反，放同一个文件里迟早会互相破坏。

**决定 2：代价模型的每个常数都只有两个出处，且外推/近似全部标注方向。**
出处一：`reports/p5_index_experiments.md`（2 种分布 × 4 个规模 × 5 个 nprobe 的真实测量，第 6 节有 JSON 原始数据）。出处二：线 1 计划 Task 11 在实施中记下的一次实测（3000 条文档上建一次全库掩码 7.2 ms）。除此之外**没有第三个出处**：任何"看起来合理"的数都不许进模型。凡是**外推**（本项目演示库是千条级，而 P5 最小规模是 1 万）或**近似**（独立性假设、直方图摊分），一律在 docstring 里写明误差方向，并进"已知的取舍"。`tests/test_optimizer_cost.py` 会**打开 P5 报告重算一遍**，所以常数不可能被悄悄改掉。

**决定 3：`--filter-mode` / `--backend` / `--nprobe` 用"默认 `auto` + 显式即钉住"的方式退出用户界面。**
线 1 处理"同名不同义"用的是**改名 + 保留别名**（`timeline --overlap-since/--since`），因为那里要改的是**名字**、语义一个字没动。这里要改的是**默认行为**（用户不再指定），别名机制表达不了"没给 = 让系统决定"——两个名字都得继续接受 `post|pre`，等于什么都没变。所以做法是：三个开关都新增 `auto` 取值并把它设为默认；**显式给值**就等于"把计划空间限制在这一条上"（这是调试开关的语义，不是"绕过优化器"——`EXPLAIN` 照样解释它，理由里会写明"这是你指定的"）。旧脚本不破：显式传 `--filter-mode post` 的脚本得到的就是 `post`。**更关键的一条**：没跑过 `ANALYZE` 时，优化器的选择**恰好等于**改造前的默认值（`post` + `brute`，见决定 4），所以"升级了代码但没跑 ANALYZE"的用户行为逐字不变——这条有测试钉住（Task 8）。

**决定 4：没有可用统计信息时，选择率按 `1.0`（不过滤）估计。**
于是 `post` 的召回估计 = 1.0、延迟 = 一轮全量扫描；`pre` 要额外付全库掩码的钱却一点也没省下打分——`post+brute` 必然胜出，与改造前的默认值一致。这不是巧合，是**刻意的退化路径**：不认识的东西不改变行为。`EXPLAIN` 会把"统计信息缺失/已过期"如实打在输出里，并给出"跑一次 `analyze`"的提示——**降级但不隐瞒**。

**决定 5：`EXPLAIN` 建立在真实的计划选择之上（spec §8 风险 3 明令）。**
`query()` 与 `explain()` 调的是**同一个** `SentiDB._resolve_plan`，参数由同一处归一，所以两者不可能各选一套。**并且有变异测试盯着**：Task 7 的 `test_the_choice_follows_the_cost_model_not_a_hardcoded_table` 把 `cost.estimate` 换成"ivf 永远最便宜"的假实现，断言选中的计划随之变成 ivf——把选择写死成一张表，这条用例必红。

### 事实基线（本计划的数字来源，实施时可直接复核）

- `python -m pytest -q` → `639 passed, 1 deselected`（本计划写作时实测）。
- 代价模型 `brute: ms = 1.10e-3 × 行数`：对 P5 全部 8 次暴力测量（每向量 1.0646 ~ 1.1292 µs，均值 1.0963）的最大相对误差 **3.3%**。
- 代价模型 `ivf: ms = 0.30 + 1.79e-3 × 扫描行数`：截距与斜率由 P5 每行"`nprobe=1` 与 `nprobe=nlist` 两点"解出，`n ≤ 10 万` 的 6 行落在截距 0.270 ~ 0.364 ms、斜率 1.7531 ~ 1.7919 µs；50 万那一档斜率 2.06 ~ 2.08 µs（模型低估大库延迟最多 16%）。**整条模型在 nprobe 最小的几格上低估 IVF 延迟最多 32%**（如 1 万/簇状/nprobe=16：实测 2.032 ms，模型 1.419 ms），方向是"对 IVF 略偏乐观"，已写进"已知的取舍"。
- 计划空间里的 nprobe 取值 = P5 **实测过的那几个比值**（`{1, 4, 16, 64, 256}` 截到 `nlist`），所以每个候选计划都落在报告里真有一格数据的位置上。

### 两条明确的设计边界（不是遗漏，是刻意的）

1. **事件归属不进选择率估计的"统计信息"一侧。** 事件树是派生结构、不落盘、按需重放重建，给它做持久化统计等于给一个随时会变的东西建档案。做法：`event_ids` 那一半的选择率在**查询时**用内存里的反向视图（`_doc_event`）精确算出来，与 `stats.json` 无关（`SentiDB._event_fraction`）。树还没重建时按 `1.0`（"未知"）——**不能**返回 0，那会让计划无理由地偏向 `pre`。
2. **谓词选择率不存在盘上。** 它是**谓词的函数**，不是库的属性；`ANALYZE` 存的是算它所需的两样（来源计数 + 时间直方图），`estimate_selectivity` 每次现算。这一点在 spec §5.2 里写得含糊（"收集并列统计信息（各来源条数、时间分布直方图、谓词选择率）"把三样并列了），本计划按上述方式落实，并让 `EXPLAIN` 把算出来的选择率原样打印出来——"选择率"是**输出**，不是存档。

---

## 实施中发现的问题（执行本计划时，凡发现计划本身有缺陷，一律追加到本节）

> 线 1 的 16 个 Task **每一个**都在实施中发现了计划原文的真问题（自相矛盾的断言、照抄跑不起来的
> CLI 代码、少算的调用点、恒真的断言……），逐条记在它的 `## 实施中发现的问题` 里，后面才没有重踩。
> 本计划按同一套办法执行：**发现一条，追加一条**，写在下面"从线 1 继承的教训"之后，
> 格式跟线 1 一样——现象 + 实测数字 + 裁定 + 对后续 Task 的推论。改动**必须**与执行它的那次提交
> 一起进来（`docs(plan): …` 单独提交），不要攒到最后。

### 从线 1 继承的教训（这几条对本计划尤其有牙，先照着做）

**A. 同一个东西被几个地方读，就要改几处——计划只写一处，实施时必须 grep 一遍。**
线 1 因此踩了两次（`_prefilter` 的 ivf 子分支漏改、`args.since` 有三处读取点）。本计划的高风险位置：
`filter_mode` / `backend` / `nlist` / `nprobe` 在 `db.query`、`db._postfilter`、`db._prefilter`、
`_ivf_or_build`、`cli._cmd_query`、`cli._check_query_args`、`web.DemoApp.search` **七处**出现；
写完 Task 8 与 Task 11 之后都要 `grep -rn "filter_mode\|nprobe" src/sentidb/` 逐处确认。

**B. "比较两次的结果"不算测试；写完断言先做变异。**
每一处新断言都要问：*如果这个特性完全没实现，这条用例会红吗？*（手段：把特性短路掉再跑一遍，
数红了几条）。本计划里最容易写成"同义反复"的是：`explain()` 与 `query()` 的一致性（两边都调
`_resolve_plan`，所以"一致"是结构决定的——真正要钉的是**它们确实共用了那一处**）、以及
"计划随选择率变化"（若两条用例查的是同一个谓词选择率，就等于什么都没验）。

**C. 计划给出的 CLI 代码要按**参数表实际有什么**核一遍。**
线 1 因此发现三处"照抄会坏"（`args.sweep_every` 在 `update` 上不存在、`_open_any` 不带模型、
`--set` 里的时间字面量）。本计划新增两个子命令（`analyze` / `explain`）并改动 `query` 的参数表，
凡 `args.X` 都要回 `_build_parser` 里确认它在那张表上。

**D. 恒真 / 恒假的断言。**
线 1 抓到四处（`"重叠" in out or ...`、验收测试里 `"weibo_old" in out` 被回显行污染、
`--overlap-since` 里 `-since` 的 grep 口径）。
本计划的高风险位置：`EXPLAIN` 的输出里有大量数字，**断言要么钉在"会跟着特性一起变的数"上**
（如 `估计召回 0.533`），要么钉在条数/结构上；不要写 `assert "pree" not in out` 这类看名字很像、
其实永远成立的判断。

**E. 空库、空谓词、缺统计信息这三条路都要有用例。**
它们都是"看起来正常"的错答案的高发区（线 1 的教训 4/9 同源）。本计划里 `n_live=0` 会让
`1/n_live` 除零、`rounds` 的估算失去意义、`pre` 的掩码成本变成 0——Task 5 有专门用例。

### 本计划实施中的发现（`F` 前缀 = 本计划的发现；线 1 那 16 条用的是纯数字，这里加前缀免得两边混）

**F1. Task 1 Step 1 的 `time_counts[-1] == 3` 与同一步给出的 `_histogram` 实现互斥（已裁定，实施提交 `e976e10`）**

现象：Step 1 的 `test_collect_on_identical_timestamps_still_produces_a_usable_histogram` 断言
`stats.time_counts[-1] == 3   # 上界那条归末桶`，而 Step 3 给的 `_histogram` 在跨度退化时做的是
`lo, hi = lo - 1.0, hi + 1.0`（**上下界各**撑开 1 秒）。撑开之后那个时间戳已经**不在上界上**了
——它落在跨度正中。

实测（Step 3 的代码逐字实现后跑 Step 4）：

```
>       assert stats.time_counts[-1] == 3                 # 上界那条归末桶
E       assert 0 == 3
1 failed, 7 passed
```

`counts = (0,0,0,0,0,0,0,0,3,0,0,0,0,0,0,0)`：三条全在 `index 8 = bins // 2`，末桶是 0。
这是纯算术（`int((BASE_TS - (BASE_TS-1)) / 0.125) == 8`），与 `BASE_TS` 取什么值无关，
**改 setup 救不了**：只要"各撑开 1 秒"，质量就必然落在中桶。

裁定：**错的是那一条断言，不是实现**。三条证据——①`_histogram` 的 docstring 与**这条用例自己的
docstring** 都写着"上下界**各**撑开 1 秒"，两处 prose 与实现一致，只有那一行断言及它的行内注释
站在对面；②那句注释的前提（"上界那条"）在对称撑开之后已经不成立；③退化分支的两种可能写法里，
对称撑开让 `timestamp < 该时间戳` 估成 **0.0**（真值就是 0），"只撑下界"会让它估成 **1.0**
——而后者正是 Task 2 的 `_range_fraction` 走的那条路（`time_fraction(-inf, X)`），方向错得更贵。
所以**实现与两处 docstring 一字未动**，只把那一行换成两条更硬的断言：

```python
assert sum(stats.time_counts) == 3                       # 三条一个不落
assert stats.time_counts[stats.bins // 2] == 3           # 退化的点落在跨度正中
assert stats.time_fraction(-math.inf, BASE_TS) == 0.0    # 新增：严格早于 BASE_TS 一条都不命中
```

最后一条是**判别式**：把退化分支改成 `lo, hi = lo - 1.0, hi`（原文那条断言反而能过）时实测
**1 failed**——正是这条用例。两种读法从此被一条用例分开，而不是靠 docstring 表决心。

推论（对 Task 2/5/6）：`time_fraction` 的窗口是 `[lo, hi)`；退化直方图把质量放在**中桶**。
Task 2 那几条时间选择率的用例用的是 4 个互不相同的时间戳（不退化），不受影响。

**F2. Task 1 交付的 `StatsView`（以及 `time_fraction`）这一步既没有调用点、也没有用例——按教训 3/B 补了直接测试**

现象：`StatsView.of` 的第一个调用点是 Task 3 的 `SentiDB.statistics()`；`Statistics.time_fraction`
的第一次真实使用是 Task 2 的 `_range_fraction`。Task 1 的 8 条用例里 `StatsView` 一条都没有，
`time_fraction` 只被"完全覆盖 / 完全不沾"两个端点碰到——按教训 3（"既有测试全绿"不是未落地代码的
证据）与教训 B（写完断言先做变异）属于同一类空白。变异实测（对计划原文实现，共 17 条）：

| 变异 | 红 |
|---|---|
| `StatsView.of` 改成"只比 `n_live`" | **0** |
| `StatsView.of` 改成"永远判 fresh" | **0** |
| `StatsView.of` 丢掉"读不懂"的理由 | **0** |
| `time_fraction` 改成"沾边就算整个桶"（不摊分） | **0** |
| `_as_int` 不拦 `bool`（JSON 的 `true` → 1） | **0** |
| `Statistics` 不做输入快照（与调用方的 dict 别名共享） | **0** |

裁定：补 6 条直接测试，不新增文件——写在 Task 1 已经指定的 `tests/test_optimizer_stats.py` 里，
成节标注"超出计划原文的补充"。补的是：`time_fraction` 的摊分（手算 0.375 / 0.5 两格）、
`StatsView.of` 的三种状态（fresh；**三个计数一起比**——挑的正是"`n_live` 一样、文档与墓碑变了"
那一格；missing 的两种理由必须分得开）、`_as_int` 拦 `bool`、`Statistics` 的输入快照。
补完后同样这 17 条变异**每条至少红 1 条**（红 0 条的：无），其中"`_histogram` 越界的那条直接丢弃"
红 3 条。

推论（**对后续 Task 的计数**）：Task 1 的用例数从 8 变成 **14**，全量从计划的 `647` 变成
**`653 passed, 1 deselected`**（基线 639 + 14）。Task 2/3… 的 `Expected: NNN passed` 一律按
"比上一步只多不少"判断，绝对值要**平移 +6**。

**F3. Task 2 Step 1 的 `and` 断言被 `estimate_selectivity` 的下界夹住——`loaded`（4 条文档）容不下 0.125；这条用例想钉的三个数在同一个 fixture 上无法同时成立（已裁定，实施提交 `a27e2dd`）**

现象：Step 1 的 `test_selectivity_of_and_or_not_uses_the_independence_assumption` 在 `loaded`
（**4 条**存活文档）上要求 `source = 'weibo' and source = 'zhihu'` 估成 **0.125**，而 Step 3 给出的
`estimate_selectivity` 最后一行是 `min(1.0, max(1.0 / stats.n_live, raw))`——4 条文档的下界是
**0.25**。0.125 低于下界，**在这份 fixture 上不可能被返回**（恒假，与 F1 同一类）。

实测（Step 3 的代码逐字实现后跑 Step 1 的用例）：

```
>       assert optimizer_stats.estimate_selectivity(
E       assert 0.25 == 0.125 ± 1.2e-07
```
（`lib/python3.11/site-packages/_pytest/python_api.py`：`pytest.approx` 的**相对**容差 1e-6，
所以打印出来的容差是 0.125 的 1e-6，与来源那一节的 ±2.5e-07 是同一个机制。）

**更硬的一条：这条用例想钉的两个数在同一个 fixture 上无法同时成立。** `and` 要 0.125 需要
`1/n_live ≤ 0.125` ⇒ **n_live ≥ 8**；`or` 要 0.625 需要 `(1-a)(1-b) = 0.375` 且（计划原文自己
写的）`a + b = 0.75`，相除得 `ab = 0.375`，代入 `a + 0.375/a = 0.75` 只有 `a = 0.5, b = 0.25`
一组解，再要求"占比 × n_live 是整数"，最小解是 **n_live = 16**。

裁定：**错的是那条断言，不是实现**——三条证据：①下界是 `estimate_selectivity` 的公开契约，
docstring 明写"0 会让'谓词一条都不命中'与'统计说它不命中'混成一件事，还会在代价模型里引出
0/0"，删不得（计划自己那条 `source in ['a', 'b']` 的断言与它的行内注释"估计值落在**下界**上
（1/n_live），不是 0"正是同一条契约的正面表述）；②`loaded` 这条 fixture 本身没错（另外 5 条
用例用它，全部通过），错的是"在 4 条文档上钉一个 1/8 的数"；③**原文那句"不要为了让数字好看去
改这个断言"指的是别把 0.125 往真值 0 的方向挪**，而下界不是"数字好看"，是模块的公开契约——
把 fixture 的文档数提上去（0.125 仍在，下界退到它下面）比改实现的夹取更小、更贴原文的意图。
（顺带说明：原文的算术**没有**错，0.5 × 0.25 确实 = 0.125；错的是它挑的 fixture 容不下这个
乘积。我一开始以为"数与式打架"，复算后否掉了——记在这里免得下一个人白查一遍。）

做法：**`and`/`or`/`not` 三条一起挪到 `doubled`（16 条文档，占比与 `loaded` 逐项相同），
并把两个分支的来源定为 `weibo`（8/16 = 0.5）与 `nosuch`（4/16 = 0.25）**——
这样**计划原文那三个期望值一个都不用改**（0.125 / 0.625 / 0.5 全部原样），变的只是承接它们的
fixture。另补一条 `loaded` 上的 `or` 对照，证明这个误差在**真的 collect 出来的**快照上一样出现：

| 断言 | fixture | 估计 | 真值 | 这件事说明什么 |
|---|---|---|---|---|
| `weibo and nosuch` | `doubled`（16 条，下界 1/16） | 0.125 = 0.5 × 0.25 | **0** | 乘积**高于**真值——互斥被当成独立 |
| `weibo or nosuch` | `doubled` | 0.625 = 1-(1-0.5)(1-0.25) | **0.75** | 乘积的补**低于**真值（低估 0.125） |
| `not (weibo)` | `doubled` | 0.5 | 0.5 | 这一条是准的 |
| `weibo or zhihu` | `loaded`（**collect 出来的**） | 0.625 | **0.75**（3/4） | 上一条的误差与夹具无关 |

这个选择还有两个副作用，都是好的：①**两个分支的来源必须挑对**——第二个来源若用 `doubled`
里的 `zhihu`（2/16 = 0.125），`or` 会变成 1-(1-0.5)(1-0.125) = 0.5625，对不上 0.625
（我第一版就是这么写的，实测 `assert 0.5625 == 0.625` 红一条）；②`and` 与 `or` 用的都是
`weibo`+`nosuch` 这一对，于是两行的**误差方向相反**（偏高 / 偏低），比原文那一条更难被
"随手改对"。`doubled` 的占比与 `loaded` **逐项相同**（8/16 weibo、4/16 nosuch、2/16 zhihu、
2/16 bilibili），所以这不是"换一份数据把数字凑出来"，而是把同一组占比放到下界允许乘积存在的
那一档上。

顺带一处**必须记在明处的计划疏漏**：`estimate_selectivity` 的最后一次夹取会把好几处代码
**永远盖住**，谁也没法用用例钉它们（教训 3/B 的反面：这里不是"没测"，是**可证明测不出**）。
逐条实测（Task 2 的变异测试，共 26 条）：

```
 0 red | InSet 不夹 hits 上限（min(1.0, hits) 删掉）
 0 red | timestamp 等值返回 0.0
 0 red | doc_id 等值不按 n_docs（按 n_live）
 0 red | _clamp01 不夹上界（只留 max）／完全不夹
```
理由是纯算术，**与 fixture 大小无关**：非否定的 `in` 夹住是 1.0、不夹是 2.0，最后那次
`min(1.0, …)` 把两者都变成 1.0；否定的 `not in` 夹住是 0.0、不夹是 **-1.0**，最后那次
`max(1/n_live, …)` 把两者都提到下界。`_clamp01` 的下夹同理（负值 → 0 → 仍然被提到下界）。
**唯一在边界上真正干活的是 `estimate_selectivity` 那一次夹取**，所以那四条断言才是要写硬的
（实测：把最后那次夹取换成直接返回 `raw`，**11 条**用例变红）。

另一处**计划没能钉住的东西**（教训 B）：原文的 `not (source = 'weibo')` 期望 0.5，而
`source = 'weibo'` 自己的选择率**也是** 0.5——把 `Not` 分支改成"直接返回子树"（根本不取补）
照样能过，实测红 **0** 条。补了一条"换一个选择率不等于 0.5 的孩子"的用例（`not (nosuch)`
= 0.75），该变异随即红 1 条。

推论（**对后续 Task**）：①Task 3/5/6 的 `Expected` 数字再平移：Task 2 的用例数从 7 变成
**19**，全量从 `653` 变成 **`672 passed, 1 deselected`**；②`_selectivity` 的几条防御性夹取
不必再花力气用例（写了也钉不住），但**取补/相乘/相加这些"真的改变数值"的分支每条都要有
判别力**（判别式：换一个数值不同的操作数）；③**凡"估计值恰好落在下界上"的断言，先算一遍
`1/n_live`**——Task 5/6 里 `pre` 的掩码成本、`n_live=0` 的分支都有同一个陷阱（教训 E：空库、
空谓词、缺统计信息）；④**挑 fixture 时先算 `1/n_live`**：下界是"这个估计的分辨率"，
所有比它细的数字（如 1/8）在 4 条文档的库上都无从表达，这不是实现的毛病。

> **一处独立核对（Task 2 收尾时做的，不在计划里）**：拿一个 60 条文档的真库（跨 50 天、
> 3 个来源），把估计值与"直接读 `docs.jsonl` 逐条判定"的真值并排比了一遍——来源等值
> 0.5000/0.5000、覆盖全部 1.0000/1.0000、完全落空 0.0167/0（下界）、半开窗口 0.5000/0.5000、
> `weibo and ts<T` 0.2500/0.2500 全部一致；`or` 0.6667 vs 0.8333 偏低 20%（互斥被当成独立）。
> 时间那一维的偏差**恒在一个桶宽之内**（这库一桶 = 3.75 条 = 6.25%）。另造一份"rare 只出现在
> 最后 1.5 天"的 100 条库，`source='rare' and ts>=T_cut` 估 0.0100（= 下界）、真值 0.1000
> ——**低估 90%**，正是独立性假设在**完全相关**时该有的表现。这条结论对 Task 5/6 有用：
> 选择率偏小时 `pre` 会显得更划算，而模型**系统性地低估**相关的合取。

**F4. Task 3 的统计缓存（`self._stats`）计划原文里既没有"它在省读盘"的证据、也没有"盘变了它一定空"的证据——原文自己写的"所有用例仍然全绿"实测确实如此，但那条说明的是"没测"，不是"测得对"（已裁定，实施时补了直接测试）**

现象：计划 Step 4 的 `_invalidate_index` docstring 自己写着"**一条如实说明**：删掉
`self._stats = None` 这一行，**所有用例仍然全绿**……**不假装它被测试钉住了**"。
按教训 3/B，这句话不该是终点——它精确地指出了一处空白：**Task 3 交付了一个缓存，而
没有一条用例能说出它存在过**。原文又同时写着"顺手填缓存：紧接着的 explain/query 就不必
再读一次盘"，即它**声明**了省 I/O 的效果——一个声明了效果、又声明了没被验证的缓存，
正是 Task 5/6/7 会拿去估选择率、选计划、写理由的那份东西。

实测（计划 Step 1 的 7 条 + 补的 4 条，共 11 条；括号里是全量 348 条的表现）：

| 变异 | Step 1 的 7 条 | 全量 348 条 |
|---|---|---|
| `_invalidate_index` 不再丢统计缓存 | **0** | **0** |
| `analyze()` 不填缓存（`self._stats = None`） | **0** | **0** |
| `statistics()` 读回来不写回缓存 | **0** | **0** |
| `statistics()` 不按计数丢掉过期缓存 | **0** | **0** |
| 摘要的 `n_live` 用物理行数顶替 | **0** | **0** |

前四条是同一个东西的四个面：**这个缓存既没有被证明"在用"，也没有被证明"会失效"**。
第五条是另一件事（见下）。

裁定：**错的是"没有用例"，不是实现**——三条证据：①原文的 docstring 与它自己的承诺
（"explain/query 就不必再读一次盘"）互相拆台，而"删掉照样全绿"这句话在**每一个**有线 1
先例的 Task 里都被当成发现的起点而不是终点；②缓存的正确性在本 Task 里没有别的消费者
（Task 3 的 `analyze()` 返回值直接来自 `collect`，只有 `statistics()` 读缓存），所以
"它有没有生效"在**公开面上完全不可观测**——不补用例就等于把这件事永远交给注释；
③但**可以**观测：缓存省下的是 `optimizer_stats.read` 这一次调用，数它就行。

做法：**实现一行未动**（计划那几行是好的），补 **5** 条直接测试到
`tests/test_optimizer_stats.py`，成节标注"超出计划原文的补充"，并把两处 docstring 里
"没有用例钉得住"的断言改成如实的新说法（`_invalidate_index` 那条改成"既有用例仍然全绿，
所以新用例钉的是**这一行本身**"）。补的是：缓存命中的**读盘计数**（含一条冷启动正对照，
防止"0 次"由"计数器根本不触发"凑出来）、写入之后 `db._stats is None`、进程外换掉
`stats.json` 之后拿到的是盘上那份、摘要的存活/墓碑口径、以及"从没 ANALYZE 过"那条
`missing` 退化路径（设计决定 4 的入口，Task 7/8 都依赖它）。补完后**上面五条变异每条
至少红 1 条**（另加 `analyze()` 不填缓存那条，实测红 2 条）。

**顺带记下两件"可证明测不出"的事**（教训 3/B 的反面，与 F3 末尾同一类）：

* `statistics()` 里那句"缓存与当前存储不符就当它不存在"**没有任何用例能把它与"留着"
  分开**——`_invalidate_index` 已经保证进程内写入必然丢掉缓存，而盘上那份在结尾
  `StatsView.of` 里还要再比一次三计数，两处同时给出"不能用"的结论。实测把这一整段删掉，
  **348 条全绿**（包括那条"进程外把 `stats.json` 换成另一份"的新用例）。它的价值是
  "少读一次注定要作废的盘"，不是正确性的必要条件——已写进 `statistics()` 的 docstring。
* 反过来，`_invalidate_index` 里那句 `self._stats = None` **只能**靠"这一行本身"钉住
  （`db._stats is None`），因为"留着"的最终状态与"丢掉"逐字相同。这不影响它的地位：
  计划设计决定 6 要的是"写入 ⇒ 三样派生数据一起失效、只有一个落点"，那是**结构**上的
  要求，可观测就该有东西盯着。

**另一处必须记在明处的计划疏漏**：Step 1 的
`test_analyze_writes_stats_json_and_reports_a_summary` 断言
`(summary["n_docs"], summary["n_live"], summary["n_deleted"]) == (4, 4, 0)`，而 `loaded`
这条 fixture **没有墓碑**（物理行数 = 存活数 = 4）。于是"报了存活数"与"报了物理行数"在
这条用例上**是同一个数**：把 `analyze()` 的 `"n_live": stats.n_live` 改成
`stats.n_docs`，实测红 **0** 条（全量 348 条也红 0）。而 Task 7 的 `explain` 与 Task 9 的
`cli analyze` 都要把这份摘要打给人看，"存活"与"物理行"混起来是**报表改口**那一类错。
补了一条删掉一条文档的用例（4 = 3 + 1，两边分得开）把它钉住。

**最后订正 F2 那句计数推论里的一处对不上**（顺手记这里，免得它一路传下去）：F2 写
"Task 2/3… 的 `Expected` 一律平移 +6"，隐含"Task 3 交付 7 条"。**实测 Task 3 Step 1 交付的是
6 条**（加上 `tests/test_storage_engine.py` 里那条 `data_dir` 才是 7 条，而那条不属于
`test_optimizer_stats.py`）。所以按文件数对账是：`tests/test_optimizer_stats.py` 从 **33**
变成 **44**（+11，其中 Step 1 的 6 条 + 本节补的 5 条）、`tests/test_storage_engine.py`
**+1**，合计 **+12**；全量从 `672` 到 **`684 passed, 1 deselected`**（实测）。
两边的**绝对数**因此都比 F2 的平移少 1——但 F2 立的那条判据（"比上一步只多不少，不看
绝对值"）不受影响，这里只是把账记准。

推论（**对后续 Task 的计数**）：①Task 3 新增 **12** 条，全量从 `672` 变成
**`684 passed, 1 deselected`**（基线 639 + F2 的 6 + Task 2 的 12 + 本 Task 的 12，
逐项对得上）；Task 4 及以后的 `Expected: NNN passed` 一律按"比上一步只多不少"判断，
绝对值再**平移 +12**；②**`statistics()` 返回的那份对象从 Task 4 起有第二个消费者**
（Task 5/6 的代价模型要吃 `view.stats`），所以"缓存里那份是不是当前库的"从"省 I/O"
升级成"选计划的输入"——Task 6/7 写完后再回来看一眼本节的两条变异结论是否仍然成立；
③凡是**新建缓存**的地方，按本节的判别式先问一句"省掉的那次调用能不能数出来"，
数得出来就补用例，数不出来就写进 docstring 说清楚（不要留一句"不假装它被测试钉住了"
就过去）。Task 4 的三条计划缺陷见下面 F5/F6/F7。

**F5. Task 4 Step 1 的 `test_the_recall_curve_is_a_transcription_of_the_p5_table` 用 `==` 逐格比浮点，**8 行全红**；同一处用来"对报告重算"的 `±5%` 均值线**分辨率只有 ±5%**（已裁定，实施提交 `eb63be5`）**

现象一（**这条用例照抄跑不起来**）：Step 1 的期望值是
`(probe / row["nlist"], row["ivf"]["probes"][str(probe)]["recall_at_k"])`，与
`P5_RECALL_CURVE` 里的 `(16 / 256, 0.6180)` 这种**十进制字面量**做 `==`。而报告 JSON 里的
recall 是除法算出来的，带着**浮点表示残留**。实测（对报告第 6 节 JSON 附录逐格重算）：

```
结构化 n=10000: report (0.015625, 0.3780000000000001) != plan (0.015625, 0.378)
                report (0.25,     0.8759999999999999) != plan (0.25,     0.876)
...
40 格里 22 格不是同一个 bit；最大差 2.220e-16（= 1 ulp）
8 行全部 mismatch
```

比例那一列（`k / 256`）**全部 40 格精确相等**（都是二进制小数），所以坏的只有召回那一列。
这不是"报告与转录不一致"，而是**"逐位相等"这个口径在浮点数上放错了地方**。

现象二（同一处，另一半）：`test_brute_ms_per_vec_matches_the_p5_measurements` 的判据是
"常数与**均值**的相对误差 < 5%"。把常数换成一组候选值逐个实测（逐行最坏误差见括号）：

| 候选常数 | 只比均值 ±5% | 均值偏差（逐行最坏） |
|---|---|---|
| `1.10e-3`（实现取的值） | **PASS** | 0.34%（**3.32%**） |
| `1.0963e-3`（8 行实测均值本身） | **PASS** | 0.00%（2.98%） |
| `1.09e-3`（均值截断到 2 位） | **PASS** | 0.57%（3.47%） |
| `1.066e-3` | fail | 2.76%（5.60%） |
| `1.14e-3` | fail | 3.99%（7.08%） |

也就是说这条 5% 的线**分不出 `1.10e-3` 与"截断成 `1.09e-3`"**，而 `cost.py` 的注释向读者
承诺的是**逐行**那个数（3.3%）——**注释与断言不同口径**。

裁定：**错的是那两条口径，不是常数与转录值**。三条证据——①逐格值本身**一个都没错**：
40 格与报告逐格核对（JSON 取 4 位小数 == 曲线表）全部一致，与报告 §3/§4 两张散文表也
逐个数字一致（含 §5.1 引用的 0.495/0.745/0.840/0.950 与 0.025/0.050/0.195/0.455）；
②"报告与实现不一致就该红"这条纪律是对的，只是**实现比较的粒度必须与数据的来源粒度一致**
——转录的粒度是"报告印出来的第 4 位小数"，不是 IEEE 双精度的第 17 位；
③`0.3780000000000001` 与 `0.378` 的差别在执行器里也不可观测（召回是按命中条数算的整数比）。

做法（**常数与曲线表一字未动**）：

1. 比较函数 `_recall_matches` 改成 `round(x, _DISPLAY_PLACES) == round(y, _DISPLAY_PLACES)`
   （`_DISPLAY_PLACES = 4`，就是报告印出来的位数）。位数**必须**读常量：第一版把它写死成
   `round(..., 4)`，于是"把 `_DISPLAY_PLACES` 改成 1"这条变异实测 **14 条全绿**（函数根本
   没读那个常量）——现在它红 2 条。
2. 另加一条用例把口径的**两头**都钉死：`_DISPLAY_NOISE_BITES_ABOVE (2.3e-16) < 1e-9 <
   半个显示位 (5e-5)`，再把"差一个显示位算不算一致"写在行为上
   （`_recall_matches(0.4919, 0.492) is False`）。实测：`_DISPLAY_PLACES` 改成 1 → 红 2 条。
3. 暴力那条**加一条逐行断言**（`worst < 0.04`），与注释承诺的 3.32% 同口径。
   实测：`1.066e-3` 与 `1.14e-3` 因此变红（原本只比均值时也红，但 `1.09e-3` 那一格
   只有逐行线才管得住分辨率）。

**一处必须记在明处的**：把实现换回 `abs(差) <= 1e-9` 时**本文件 14 条一条都不红**
（实测）——在这个量级上两种口径对"抄错一位"的判别力**相同**（都被 5e-5 的显示位分开）。
所以本节的裁定不是"取整比绝对容差更严"，而是"取整直接表达'与报告印出来的数逐位相同'，
且不与来源粒度打架"。**不要**把它当成"容差越小越好"的先例。

顺带记下三处**"可证明测不出"**（教训 3/B 的反面），免得下一个人白花力气：

* 把报告那一格改成 `0.4919999999`（它**印在表上仍是 0.4920**）→ 绿。这不是漏洞：
  两者在转录粒度上是**同一个数**。
* 删除 `recall_at(1.5, …)` 那条探针 → 绿。**删除断言不会让自己的用例变红**，所以"删一条
  断言"不是有效的变异手法；它的判别力由**实现侧**的 `clamp_upper_removed` 证明（红 1 条）。
* 把 `brute` 的 `worst < 0.04` 放松到 `< 0.4` → 绿（实际只有 3.32%）。同理，**把阈值放到
  很松不构成"变异"**——真正在干活的判别式是 `1.066e-3`（红）对 `1.0963e-3`（绿）那一对。

推论（**对 Task 5/6/7**）：①`recall_at` 出来的召回值现在**保证**落在报告印出的那 4 位上
（实测点），所以后续 Task 里"`计划.recall == 0.226`"这类断言可以直接用 `pytest.approx`
写——Task 5 Step 1 那几条正是这么写的，逐条验过（nprobe=1/16/256 三格都成立）；
②**凡"对着测量重算"的断言，先问一句"这条线的分辨率是多少"**：`±5%` 这种量级只够挡住
"抄错一位有效数字"，挡不住"取哪个舍入"；
③**凡写死一个数字旁边有一个同名常量**（如 `round(x, 4)` 旁边有 `_DISPLAY_PLACES = 4`），
那就是一处"改了常量、行为不变"的假旋钮——按本节的做法让它真的读常量，再用变异确认。

**F6. Task 4 Step 1 的 `test_ivf_constants_lie_inside_the_p5_two_point_range` 拿 **µs/向量** 的区间去夹 **ms/向量** 的常数——差恒为 1000 倍，**恒红**（已裁定，实施提交 `eb63be5`）**

现象：Step 1 里 `_two_point_fit` 返回 `(..., slope * 1000.0)`，其中
`slope = (last - first) / (scanned_last - scanned_first)` 的单位是 **ms/向量**，
所以它返回的斜率单位是 **µs/向量**（1 ms/向量 = 1000 µs/向量）。而 Step 3 的常数是
`IVF_MS_PER_VEC = 1.79e-3`，从 Task 5 的算术看它的单位**必须**是 ms/向量
（`0.30 + 1.79e-3 × 扫描行数 = ms`）。于是断言 `min(slopes) <= cost.IVF_MS_PER_VEC <=
max(slopes)` 实际在比 `1.7531 ≤ 0.00179 ≤ 1.7919`。实测（Step 3 逐字实现后跑 Step 1）：

```
E       AssertionError: IVF_MS_PER_VEC=0.00179 不在实测区间 [1.7531, 1.7919] µs 内
E       assert 1.753074541278914 <= 0.00179
```

同时 `IVF_FIXED_MS`（截距，单位确实是 ms）那一条**是过的**——两条例外一过一红，正说明
坏的是**单位**，不是数值。

裁定：**错的是测试的单位，不是常数**。三条证据——①常数在 Task 5 的每一处算术里都当
ms/向量用（`unit = IVF_FIXED_MS + IVF_MS_PER_VEC * scanned`，随后与 `_doc_read_ms` 的 ms
相加），改常数为 `1.79` 会让 Task 5 一整节的期望值（11.77 / 18.97 / 2.374 / 5.110）全部作废；
②`1.79e-3 ms/向量` == `1.79 µs/向量`，**数值本身没错**，注释里写的"1.7531 ~ 1.7919 µs"
也对，缺的只是"常数用哪个单位"这句话；③`_two_point_fit` 的 docstring 自己就写着返回
**µs**，两边各自都对，是**接缝**错了。

做法：①测试里加一个 `_us_to_ms()` 显式换算，断言写成"换算后落在同一个单位区间内"，
错误信息同时印两个单位；②`cost.py` 里 `IVF_MS_PER_VEC` 的注释补上单位与换算
（"单位是 ms/向量；报告给的是 µs/向量，两者差 1000 倍"）；③另加一条
`test_the_two_point_fit_slope_uses_the_same_unit_as_the_constant`，把**单位**本身钉住
（而不是只钉区间）：`_two_point_fit` 若漏掉 `* 1000.0`，这条必红——而
"区间"那条因为跟着一起变，反而是**绿的**。实测：`fit_slope_scale_dropped` 红 2 条、
`ivf_slope_wrong_unit`（常数改成 1.79）红 2 条。

推论（**对 Task 5/6**）：①本模块的常数**一律以 ms / ms-per-向量 为单位**，凡是"外部测量
给的是 µs"的地方都要在**测试**里换算（不要为了省事把常数改成 µs——那会把 Task 5 的全部
手算数字改掉）；②`test_plan_defaults_match_the_index_defaults` 那条"两处各写一份会分叉"
的用例同属一类：**耦合要有人钉，区间钉不住单位**。

**F7. `curve_for` 的 docstring 与实现互相矛盾：docstring 承诺"大于 50 万时 `extrapolated` 也是 True"，实现只认下界——1000 万条会**静默**复用 50 万那一行的召回（已裁定，实施提交 `eb63be5`）**

现象：Step 3 的 `curve_for` docstring 写着"`n_live` 小于 1 万时用 1 万那一行（**外推**），
大于 50 万时用 50 万那一行（也是外推），**两种情况 `extrapolated` 都是 True**"，而实现是
`extrapolated=n_live < scales[0]`——只认下界。实测：`curve_for(10 ** 7).extrapolated` 是
**False**，`curve_note(10**7)` 打印"P5 实测 50 万/簇状"（没有任何"外推"字样）。
`Curve.note` 的措辞也预设了方向固定："（低于最小实测规模，是**外推**）"。

这条在**决定 2** 的语境里是要紧的：模型自称"凡外推一律标注方向"，而这里 1000 万条的召回
估计**悄悄**用了 50 万那一档的数字，方向还是"乐观"的那一侧（真值只会更差）。
`EXPLAIN` 因此会给出一个无法追溯到"实测规模 ≥ 库大小"的结论——正是决定 2 要防的事。

裁定：**错的是实现**（docstring 的承诺是对的），但**不能**用"把 50 万也判成外推"来修：
计划自己的用例断言 `curve_for(50_000).extrapolated is False`，而 50,000 **恰好是实测规模**，
把它判成外推是另一头错。能同时满足两处要求的写法只有一条：**"这次用的不是 `n_live` 自己
那一档的实测数据"即为外推**，即 `n_live not in 实测规模集合`。

做法：①`extrapolated` 改成这个语义（实测规模 → False；低于 1 万或高于 50 万 → True）；
②`Curve` 加一个 `above: bool` 记**方向**——光看 `scale` 分不出来（两种情况的 `scale` 都
落在端点那一档上：低于 1 万 → `scale=10_000`，高于 50 万 → `scale=500_000`，靠"比较
`scale` 与端点"判方向会在**两个方向上都判反**，第一版就是这么写的，实测
`curve_note(10**7)` 打出的是"低于最小实测规模"）；③`note` 两个方向分开措辞，上界那句
如实写"库里更大，召回只会更差"；④补一条用例同时钉住两个方向
（`curve_for(50_000).extrapolated is False`、`curve_for(10**7)` 的 scale+extrapolated+note）。

实测：`extrapolation_now_silent` 红 2 条、`above_flag_dropped` 红 1 条、
`above_flag_always` 红 1 条。

推论（**对 Task 6/7**）：①`Curve` 多了一个带默认值的字段 `above`，**调用点不受影响**
（`plan.py` 与 `EXPLAIN` 只看 `.note` / `.scale` / `.points`，Task 6 那句
`cost.curve_note(n_live)` 照用）；②`EXPLAIN` 的输出里现在会出现"大于最大实测规模"这一句，
**Task 7 的用例不要把它当成"低于最小实测规模"的另一种写法**；③凡是"诚实性"承诺
（标注方向、标注来源），都要有一条用例**从两个方向各打一次**——单向用例会漏掉整整一半。

**F5/F6/F7 的收尾账与变异计数（Task 4 实况，`eb63be5`）**

基线 `684 passed, 1 deselected` → **`698 passed, 1 deselected`**（+14 = 计划原文 Step 1 的
**5** 条 + 本节补的 **9** 条）。原 `Expected: 666 passed` 因此**平移 +32**；Task 5 及以后一律
按"比上一步只多不少"判断。（计划原文 Step 4 里那句"本文件合计 15 passed"是**把 Step 4 的 10
条手算进去了**——那 10 条属于 Task 5 的 Step 1，Task 4 只交付 5 条，所以"新测试 5 passed"
那句是对的，15 那句要等 Task 5 做完才成立。）

变异测试（**44 条，红 33 / 绿 11，与预期不符 0 条**；绿的那 11 条逐条有理由，见下）：

| 变异组 | 条数 | 红 | 说明 |
|---|---|---|---|
| 标定常数（brute / ivf 固定开销 / ivf 斜率 / 单位 / 召回目标） | 8 | 8 | 每条都有一套"对着报告重算"的用例接住 |
| 转录表（改一格 / 串行 / 随机列 / 改比例 / 改规模键） | 6 | 6 | 含"把报告那一格改掉"的 4 条（报告侧）也全红 |
| 标签表与曲线选取 / 插值 / 外推标注 | 12 | 12 | 含两个方向的外推标注 |
| 测试自己的口径（`_DISPLAY_PLACES`、取整 vs 绝对容差、噪声常量、比例精确比、`7.2/3000`） | 6 | 4 | 绿的 2 条是 F5 记下的"可证明测不出" |
| Task 5 的领地（`IVF_PROBE_GRID` / `POST_ROUNDS` / `PLAN_BACKENDS` 顺序） | 3 | 0 | **预期就是绿**：那三条用例属于 Task 5，本 Task 只声明常量 |
| 无关改动 / 过松阈值 / 删一条断言 | 4 | 0 | 预期绿；"删断言"不是有效变异手法（F5 已记） |
| 暴力常数的分辨率探针（实测均值 / 截断值 / 偏 3%） | 3 | 1 | `1.0963e-3`、`1.09e-3` 绿，`1.066e-3` 红——这就是 F5 那张表的来源 |

**计划原文的三条口径另有两处"数字对但没有出处"**（不是缺陷，但按决定 2 记在明处）：
`MASK_MS_PER_DOC` 的算式（`7.2 ms / 3000 条`）**只出现在线 1 的计划文档里**，P5 报告的
JSON 与任何一张表里都没有它——所以它的"可追溯"只能这么做：`tests/test_optimizer_cost.py`
里的一条用例**打开那份计划文档**核对算式还在不在（挪走/改数都会红）。
`DEFAULT_RECALL_TARGET` 同理，它对的是"P5 §5.3 用 ≥0.90 作可用工作点判据"这个**口径**，
用例断言的是"簇状 1 万上达到 0.90 的最小 nprobe 是 256"（与报告 §5.3 的表逐格一致），
不是某个拟合值。

**F8. Task 5 Step 1 的 `[:2]` 断言与同一步给出的 `candidates` 循环对不上——`plans[1]` 是 `ivf/post/1`，不是 `brute/pre`（已裁定，实施提交 `200488b`）**

现象：Step 1 的 `test_candidates_cover_the_grid_and_honour_pinned_axes` 里写着

```python
assert [plan.key() for plan in plans][:2] == [("brute", "post", None, None),
                                              ("brute", "pre", None, None)]
```

而 Step 3 给的 `candidates` 里 **filter_mode 是最外层**：

```python
for mode in PLAN_FILTER_MODES:          # post → pre
    if backend is None or backend == "brute": plans.append(brute)
    if backend is None or backend == "ivf":
        for probe in grid: plans.append(ivf)
```

于是 12 条计划的顺序是 `brute/post, ivf/post/1, ivf/post/4, ivf/post/16, ivf/post/64,
ivf/post/256, brute/pre, …`。实测（Step 3 逐字实现后跑 Step 1，同文件其余 23 条全绿）：

```
E       AssertionError: assert [('brute', 'p...ost', 256, 1)] == [('brute', 'p..., None, None)]
E         At index 1 diff: ('ivf', 'post', 256, 1) != ('brute', 'pre', None, None)
tests\test_optimizer_cost.py:453: AssertionError
```

裁定：**错的是那条断言，不是实现**。三条证据——①`candidates` 的 docstring 写的是"顺序固定
（先 post 后 pre、再暴力后 IVF、nprobe 升序）"，这三个键按**优先级**读正是 mode 最外层给出的顺序；
要让 `plans[:2]` 成为两条暴力计划，循环必须改成 backend 最外层，那时 `brute/pre` 会排到 `ivf/post`
前面，"先 post 后 pre"这句话反而不成立——**两处不能同时满足，而 docstring 与实现站在同一边**；
②这条断言的意图（用例 docstring 的"默认 2 个暴力计划 + 2 × 5 个 IVF 计划"）是**计数**，
`len(plans) == 12` 已经在管，"两条暴力计划在最前面"是它额外加的主张，而计划自己的架构里没有对应物；
③顺序的唯一消费者是 `EXPLAIN` 的对拍与 `plan.choose` 的并列裁决，而 Task 6 的 `choose` 自己会重排
（`ordered = tuple(sorted(pool, key=…))`），并列裁决键的最后一级也是 `item.key()`
——**选择结果与 `candidates` 的返回顺序无关**。

做法：**实现与两处 docstring 一字未动**，把 `[:2]` 换成整张顺序表（三个排序键一次钉全）：

```python
grid = [1, 4, 16, 64, 256]
assert [plan.key() for plan in plans] == (
    [("brute", "post", None, None)]
    + [("ivf", "post", 256, probe) for probe in grid]
    + [("brute", "pre", None, None)]
    + [("ivf", "pre", 256, probe) for probe in grid])
```

换完之后判别力是**实测**出来的（同一份实现、只换断言各跑一次）：

| 变异 | 计划原文的 `[:2]` 断言 | 换成整表断言之后 |
|---|---|---|
| 网格倒序（`reversed(grid)`） | 红 1 | 红 1 |
| **两个循环键互换（backend 最外层）** | **绿（看不见）** | **红 1** |

原文那条断言恰好只能抓住"网格顺序"这类改动，抓不住"两个循环键互换"——而后者才是会让 `EXPLAIN`
的输出与 docstring 打架的那种改动。

**F9. "每个候选计划都落在报告里真有一格数据的位置上"只对**默认网格 + `nlist=256`**成立——钉住 `nprobe`、或把 `nlist` 改小之后，模型走的是 `recall_at` 的插值（已核实为公开行为：实现不改，补用例钉住）**

现象：计划的"事实基线"写着"计划空间里的 nprobe 取值 = P5 实测过的那几个比值（`{1, 4, 16, 64, 256}`
截到 `nlist`），所以每个候选计划都落在报告里真有一格数据的位置上"。实测这句有三处不成立：

| 情形 | 网格 | 不在实测比例集里的 `nprobe/nlist` | 实测召回 |
|---|---|---|---|
| `nlist=256`（默认）、不钉 nprobe | 1/4/16/64/256 | 无 | ✅ 说法成立 |
| `nlist=256`、**钉住 `nprobe=8`** | `(8,)` | `8/256 = 0.03125` | **0.498**（4/256 的 0.378 与 16/256 的 0.618 的对数中点） |
| `nlist=32`（`db` 的 `--nlist` 能改） | 1/4/16/32 | `1/32`、`4/32`、`16/32` 三个 | pre 计划 0.498 / 0.747 / 0.938（全是从相邻实测格插出来的） |
| `nlist=16` | 1/4/16 | 无（**巧合**：1/16=16/256、4/16=64/256） | 计划 Step 1 挑的正是这一档 |
| `nlist=128` | 1/4/16/64/128 | `1/128`、`4/128`、`16/128`、`64/128` 四个 | pre 计划 0.302 / 0.498 / 0.747 / 0.938（同样全是插出来的） |

（实测：`cost.candidates(n_live=10_000, …, nlist=32)` 里的四个 ivf+pre 计划，
`nprobe=1/4/16/32` 的召回是 0.498/0.747/0.938/1.0、`nlist=128` 那五个是
0.302/0.498/0.747/0.938/1.0；而报告在 1 万那一行只有 0.226/0.378/0.618/0.876/1.0 五格。
`{16, 64, 256}` 恰好整除得干净，`{32, 128}` 不干净。）

裁定：**不改实现**。三条理由——①钉住 nprobe 是决定 3 明写的调试开关语义（"显式给值就等于把计划
空间限制在这一条上"），模型只能估**用户要的那个计划**；`recall_at` 的分段线性插值（横轴取 log）是
Task 4 自己文档化并有用例钉住的行为（`test_recall_at_interpolates_between_measured_probes`），
不是这里新引入的外推；②"不需要**外推**"这句承诺本身仍然成立：8/256 落在两个实测点**之间**（插值），
超出两端时 `recall_at` 取端点值、不往外推形状；③把钉住的 nprobe 吸到网格上才是更坏的选择——那会让
`--nprobe 8` 执行一个用户没要的计划，而 `EXPLAIN` 照着网格的数字解释它（形与实分家，spec §8 风险 3）。

做法：**把说法收窄 + 补三条直接测试**：

* `test_the_default_plan_space_never_needs_interpolation`：默认空间（`nlist=256` × 四个实测规模）里
  每个 IVF 计划的 `nprobe/nlist` 都**等于曲线表里的实测比例**，且 pre 计划的召回**逐格等于**表里那一格
  ——插值那段代码在默认计划空间里根本走不到；
* `test_a_pinned_off_grid_nprobe_uses_the_documented_interpolation`：钉住 8 时召回 == 公开的
  `recall_at(8/256, n_live)` == 0.498，严格夹在 0.378 与 0.618 之间，且 `8 not in IVF_PROBE_GRID`；
* `test_the_ivf_recall_walks_the_measured_rows_of_the_report`：4 规模 × 5 nprobe 逐格对着**报告 JSON**
  重算，其中 10 万 → 50 万那一格召回是**下降**的（0.745 → 0.495）——任何"随库变大而变好"或
  "只按 nprobe 查表"的实现都过不了。

实测变异：`vector_recall` 换成常数 1.0 → 红 8 条；换成"忽略 `n_live`（固定取 1 万那一行）"→ 红 2 条
（正是上面第二、三条）。

推论（对 Task 6/7/8/14）：①`EXPLAIN` 里"召回曲线来源"那一行说的是**规模与分布**（`cost.curve_note`），
它**不保证** nprobe 落在实测点上——Task 7 若要把"实测"写进输出，只能写成"默认网格内实测"；
②Task 8/11 的 CLI 校验（`--nprobe` 只校验 ≥1 且 ≤ nlist）与模型口径一致，**不要**再加"必须是
1/4/16/64/256 之一"——那会拒绝掉合法的调试取值；③`nlist` 是用户可改的（Task 8 的 `--nlist`、
Task 13 的 Web 表单），那些路径上"落在实测格上"更弱，Task 14 的实验脚本若要拿模型与实测对照，
得把 `nlist` 固定成 256（P5 的构型）；④`recall_at` 的 `distribution` 默认值是**函数定义时**绑定的
（`def recall_at(scan_ratio, n_live, *, distribution=RECALL_DISTRIBUTION)`），所以改
`cost.RECALL_DISTRIBUTION` 这个模块全局**不会**改变 `estimate` 的行为——Task 14 要用 `random`
那一列做对照，只能**显式传参**。

**F10. Task 5 的账：用例数 10 → 26、全量 698 → 724；变异 52 条红 48（4 条绿逐条有理由）；"没有调用点"的交付物补了 16 条直接测试（已并入 `200488b`）**

**（一）计数。** Step 1 交付 **10** 条，本节按教训 3/B 补 **16** 条，`tests/test_optimizer_cost.py`
从 Task 4 的 **14** 变成 **40**；全量从 `698 passed, 1 deselected` 变成
**`724 passed, 1 deselected`**（实测）。计划原文 Step 4 的 `676 passed` 因此平移 **+48**；
Task 6 及以后一律按"比上一步只多不少"判断。（Step 4 那句"新测试 10 passed（本文件合计 15 passed）"
是对着"Task 4 只交付 5 条"算的；Task 4 实际交付 14 条，所以本文件先到 24，再补 16 才是 40。）

**（二）为什么补 16 条。** Task 5 的交付物里**大部分在本 Task 结束时一个调用点都没有**——它们的
第一批调用方是 Task 6 的 `plan.choose` 与 Task 7/8 的 `EXPLAIN`/`query`。计划原文那 10 条一个字都
没提到 `Plan.to_text` / `Plan.to_dict` / `Plan.key` 的值语义 / `candidates` 自己的四个校验 /
`_probe_grid` 的钉住分支 / 空库分支的身份与轮数 / `_post_recall` 的候选池夹取 / `estimate` 的选择率
夹取。补的 16 条（成节标注"超出计划原文的补充"）：

| 补的用例 | 钉的是什么 | 判别式（实测红几条） |
|---|---|---|
| `…key_is_the_identity_not_the_estimate` | key 与估计解耦 | `key_includes_estimates` 红 5 |
| `…to_text_names_the_axes_the_plan_actually_has` | 两种后端的文本形状 | 暴力写死 `post` 红 1；ivf 两个数互换 红 1 |
| `…to_dict_is_the_explain_shape_and_is_json_serializable` | 键集 / JSON / 显示精度取整 | 不取整红 1、召回取 2 位红 1、少 `text` 红 1 |
| `test_a_plan_is_an_immutable_value` | `frozen=True`（本仓库第一条值对象不可变的用例） | `plan_not_frozen` 红 1 |
| `…candidates_validates_its_own_axes_and_nlist` | 两条轴 + nlist 的校验 | 删 backend 校验红 1、删 filter_mode 校验红 1 |
| `…a_pinned_nprobe_is_validated_at_the_plan_space_boundary` | 钉住分支的 ≥1 / ≤nlist | 删 ≤nlist 校验红 1、`int()` 顶替 `_positive_int` 红 1、忽略钉住红 2 |
| `…estimate_rejects_a_negative_n_live_and_a_missing_nprobe` | 两条**只有 `estimate` 有**的校验（看措辞） | 各红 1 |
| `…estimate_uses_the_executor_positive_int_rule_verbatim` | `k`/`oversample`/`nlist` 与执行层同一份规则（bool 当判别式） | 删 `estimate` 的 nlist 校验红 1 |
| `…empty_library_branch_keeps_every_plans_identity_and_one_round` | 空库的身份与轮数 | 轮数跟选择率走红 1、丢掉 ivf 身份红 1 |
| `…post_recall_stops_at_the_candidate_pool_not_the_budget` | 候选池夹取（小库；ivf 的池子是被探测的向量数） | 删池夹取红 2、池子写成 `n_live` 红 4 |
| `…pre_filtering_ignores_selectivity_and_post_does_not` | "pre+ivf 整个池子逐条读、不看选择性"这句承诺 | ivf+pre 乘选择性红 1；brute+pre 忽略选择性红 1 |
| `…the_ivf_recall_walks_the_measured_rows_of_the_report` | 逐格对着报告重算 + 50 万比 10 万低 | 召回常数红 8、忽略 `n_live` 红 2 |
| `…the_default_plan_space_never_needs_interpolation` | 默认空间不插值（F9） | 同上 |
| `…a_pinned_off_grid_nprobe_uses_the_documented_interpolation` | 钉住的 off-grid 值走公开插值（F9） | 同上 |
| `…selectivity_is_clamped_to_a_probability` | 选择率夹到 `[0, 1]` | 删夹取红 1 |
| `…the_cheaper_plan_can_have_strictly_worse_recall` | 二维平面的存在理由（最便宜的 ≠ 召回最高的） | `plan_rounds_hardcoded_1` 等 5 条连带 |

**（三）变异账：52 条，红 48 / 绿 4**（逐条实测；红 0 的四条下面逐条给理由）。

| 变异组 | 条数 | 红 | 说明 |
|---|---|---|---|
| 标定常数与两张表 | 5 | 4 | 唯一绿的是 `PLAN_BACKENDS` 顺序（见下） |
| `Plan` 的身份与呈现（key / to_text / to_dict / frozen） | 8 | 8 | 精度、键集、两种后端的文本、不可变 |
| `_rounds`（判据 / 上限 +1 / 上限改 2 / 起点 0） | 4 | 4 | `selectivity=0` 那条由"上限"接住 |
| `_post_recall`（池夹取 / 1.0 夹取 / k 差一） | 3 | 3 | |
| 延迟公式（brute 与 ivf 的分支、池子、选择性） | 7 | 7 | 掩码、轮数、扫描行数、池子 |
| 召回（常数 1.0 / 忽略 n_live / 丢掉向量维） | 3 | 3 | |
| 参数校验（`estimate` 4 / `candidates` 3 / `_probe_grid` 4 / 选择率夹取 1） | 12 | 11 | 唯一绿的是 `candidates` 自己那句 nlist 校验（见下） |
| 空库分支、计划身份与轮数 | 5 | 5 | |
| `candidates` 的顺序与裁剪（倒序 / 换循环键 / 忽略钉住的 filter_mode） | 3 | 3 | **F8 那条新断言是"换循环键"唯一的接住者** |
| **死代码夹取**（`budget` 的 `n_live` 夹取、brute 的池夹取） | 2 | 0 | 可证明测不出（见下） |

四条绿的逐条理由：

* **`PLAN_BACKENDS` 顺序互换（0 红）**：没有任何代码**迭代**这个元组——只有 `in` 判断与错误信息里的
  `' / '.join(...)`，所以顺序不承载语义。这与 `PLAN_FILTER_MODES` 正好相反：后者的顺序**就是**
  `candidates` 的输出顺序，互换它红 4 条（`test_plan_tables_match_the_executor` 用 `tuple(...)` 比）。
* **`budget` 丢掉 `min(…, n_live)`（0 红）**：可证明测不出，纯算术、与 fixture 无关——`budget` 只出现
  在两处，两处都写成 `min(budget, pool)`：暴力那支 `pool == n_live`（夹两次等于夹一次），ivf 那支
  `pool = n_live·nprobe/nlist ≤ n_live`（外层那个 `n_live` 永远够不着）。
* **brute 的文档读取丢掉 `min(budget, pool)`（0 红）**：同上（`pool == n_live`，而 `budget ≤ n_live`）。
* **`candidates` 丢掉 `_positive_int(nlist, "nlist")`（0 红）**：`estimate` 会拿着同一个 `nlist` 先报
  **逐字相同**的错（它的 `_positive_int(nlist, …)` 排在 nprobe 那一组之前），所以这一行是"更早、
  更贴调用点地报错"，不是可观测行为；测试里那条断言实际钉的是"非法 nlist 会当场报错"这个**行为**，
  用例里已如实写明。（同一类还有 `_probe_grid` 里那道 `nprobe > nlist` 校验：删掉它由 `estimate`
  里同一句话接住——但它在 `backend="brute"` 且钉住非法 nprobe 时**会**被观测到，所以实测红 1。）

**（四）一条过程教训，记在明处：变异脚本被中途杀掉会把变异留在源文件里。** 第一版
`_mutate_task5.py`（约 20 条时被环境杀掉）把 `while rounds <= POST_ROUNDS` 留在了 `cost.py` 里，
于是第二版把"被污染的那份"当成了原文，整张表都不可信（症状是**每条**变异都红同样那 3 条，
而其中一条是 `@dataclass(frozen=True)`）。第二版加了四条保护之后才是可信的：开始先用 pristine
自愈、每条跑完立刻还原、结果逐条 flush、结尾断言源文件与 pristine **逐字节相同**。后续 Task 若还要
做批量变异，按这四条来。

推论：①Task 6 拿到的 `candidates` 是"顺序固定但**选择结果与顺序无关**"的列表（F8），`choose`
可以放心自己重排；②Task 6 的 `recall_target` 比较会发生在一个**可能含插值召回**的计划空间里（F9），
所以"估计召回 ≥ 目标"这句话在钉住 off-grid nprobe 时说的是插值出来的数——理由里要如实带上曲线来源
（`cost.curve_note`），Task 6 的 `notes` 已经这么做了。

**F11. Task 6 Step 1 的 `post+brute` / `0.640` 断言挑错了"被否掉的那条计划"——`notes` 写的是「召回最接近目标」的那一条（`pre+ivf(nprobe=64)`，0.876）；Task 7 里同款的 `0.160` 断言跟着错（已裁定，实施提交见下）**

现象：Step 1 的第二条用例断言
`any("post+brute" in note and "0.640" in note for note in choice.notes)`，而 Step 3 的代码逐字实现后
实测**红**（同文件其余 8 条全绿）：

```
E       AssertionError: ('pre+ivf(nlist=256, nprobe=64) 的估计召回 0.876 低于目标 0.90，
                         所以没选它（它估计 1.83 ms，更快）',
                         '召回曲线来源：P5 实测 1 万/簇状（低于最小实测规模，是**外推**）')
E       assert False
```

`notes` 只有这两条，一个 `post+brute` 都没有。原因是纯算术：`short`（召回低于目标的那些计划）里
"差一点就被选上"的那条由 `max(short, key=(recall, -ms, key))` 挑出，而 `n_live=1460` 用的是
**1 万**那一行曲线——`nprobe=64` 的召回 0.876 明显高于 `post+brute` 的 0.640
（后者：`_rounds` 顶到 4 轮、`budget = min(10·4·8, 1460) = 320`，`0.02 × 320/10 = 0.640`）。
12 条候选里召回比 0.640 高的还有 `nprobe=64/256` 那一档，所以 `post+brute` **在任何一条**"最接近
目标"的口径下都不会被点名。

裁定：**错的是那条断言，不是实现，也不是那句注释**。三条证据——①实现里那句注释把规则写死了
（"把'差一点就被选上的那个'写出来：它是'为什么没选更快的计划'的答案"），而 0.876 那条确实
**更快**（1.83 ms 对选中的 3.54 ms），比 `post+brute`（7.19 ms，**更慢**）更能说明这条用例
想说的"为了召回牺牲速度"；②0.640 是**后过滤**一侧的数，它的位置在候选表与模型里
（`cost.estimate` 的那一格），从来没打算出现在 `notes` 里；③同一条错读在 Task 7 里又抄了一遍
（见推论），说明它是系统性的误读，不是一处笔误。

做法（**实现与两处 docstring 一字未动**）：把那一条断言换成三条——`notes` 点名的是
`pre+ivf(nlist=256, nprobe=64)` 与 `0.876`、并且它更快；`post+brute` 的 0.640 改从候选表里查
（`item.recall == approx(0.640)`），另补一句它**也更慢**（那正是用例 docstring 说的"两条判据同向"）。
判别力实测：把 `best_short` 的键从 `(recall, -ms, key)` 换成 `(ms, key)`（"挑最慢的那条"）
→ 红 1 条。

推论（**对 Task 7**）：Task 7 Step 1 的
`test_a_selective_predicate_makes_the_planner_pick_pre` 里那句
`any("post+brute" in note and "0.160" in note for note in tight["notes"])` 是同一个错读，
而且 Task 7 的 `explain` 把 `choice.notes` **原样**返回（`_resolve_plan` 之后只加了
`selectivity` / `statistics` 两个键，没有第二处追加计划相关的 note），所以它必红。
这一档（`n_live=200`、`selectivity=1/200`、`k=5`、`oversample=4`）实测的 `notes` 是：

```
pre+ivf(nlist=256, nprobe=64) 的估计召回 0.876 低于目标 0.90，所以没选它（它估计 0.51 ms，更慢）
召回曲线来源：P5 实测 1 万/簇状（低于最小实测规模，是**外推**）
```

`post+brute` 的 0.160（`min(1, 0.005 × 160/5)`）照旧是它被否掉的那个数，但要去
`candidates` 里查（它那一条是 `eligible=False`、`verdict="召回 0.160 < 目标 0.90"`）或直接问
`cost.estimate`，**不要**在 `notes` 里找。注意 200 条库也在 1 万曲线那一档，所以"最接近目标"的
同样是 `nprobe=64` 的 0.876。

顺带记两处 Step 2/Step 4 的账（都不影响"比上一步只多不少"这条判据）：①Step 2 写的是
`ModuleNotFoundError: No module named 'sentidb.optimizer.plan'`，实测是
`ImportError: cannot import name 'plan' from 'sentidb.optimizer'`——Task 1 已经把
`optimizer/__init__.py` 建好了（包在、名字不在），所以报的是"导不出这个名字"；②Step 4 写
"新测试 8 passed"，而 Step 1 那个代码块里有 **9** 个 `def test_`，实际交付 **9** 条。

**F12. 决定 4 的「`post+brute` 必然胜出」只在 `k ≤ n_live ≤ 1 万` 这一档成立——两头各有一条实测边界，而且计划自己的 Task 6 用例（10 万 + 选择率 1.0 → ivf）就站在对面（已裁定：代码不动，适用范围以本条目为准 + 两条边界用例）**

现象：`n_live=1460`（计划自己叫它"千条级、真实规模"）上，选择率按 1.0 估计时确实选
`post+brute`（2.374 ms / 召回 1.0），与改造前的默认值（`db.query` 的 `backend="brute"`、
`filter_mode="post"`）逐字相同。但把 `n_live` 扫一遍，**同一条规则**在两头都换人
（`k=10`、`oversample=4`，实测）：

| `n_live` | 选中的计划 | 估计（ms / 召回） | 为什么 |
|---|---|---|---|
| 1 ~ 9 | `pre+brute` | 0.0315 / 1.000（这一档上界 9 条那一格） | 候选池比 `k` 还小：post 的召回上限是 `min(1, n_live/k) ≤ 0.90`（1~8 条够不到目标；9 条恰好等于目标），而两者估计延迟**逐位相同**（`2.4e-3×9 + 1.1e-3×9`），并列裁决的第二级把召回 1.0 的 `pre` 顶上来 |
| 10 ~ 10 000 | `post+brute` | 2.374 / 1.000 | 决定 4 描述的那一档 |
| 10 001 ~ 50 000 | `post+ivf(nprobe=64)` | 5.543 / 0.976 | `curve_for` 向上取整到"不低于它的最小实测规模"：10 001 条库用的是 **5 万**那一行（`curve_note(10_001)` = "P5 实测 5 万/簇状"，**不带**外推字样），`nprobe=64` 的实测召回 0.976 过了 0.90 线 |
| 50 001 ~ | `post+ivf(nprobe=16)` | 6.662 / 0.905 | 换成 10 万那一行（0.745 / 0.850 / 0.905 / 0.970），最便宜的达标点是 16 |

裁定：**实现不改**。三条证据——①这四行都是 `cost.py` 与 `plan.py` 按计划原文算出来的，而
Task 6 自己的 `test_choose_takes_the_approximate_index_when_it_is_good_enough` 正是拿
"10 万 + 选择率 1.0"断言 `ivf` 的：**计划原文的 Step 1 与它自己的决定 4 互相矛盾**，
而 Step 1 是用例（有数字、可复核）、决定 4 是散文；②决定 4 真正要保的东西——"升级了代码但没跑
ANALYZE 的用户行为不变"——在**演示规模**上确实成立，而演示库就是千条级（`N_LIVE = 1_460`；
Task 8 的 `db` fixture 11 条配 `k=3`）；③"不认识的东西不改变行为"这条原则**不需要**"任何规模都不变"
这么强的表述：库里超过 1 万条时，模型知道 5 万那一档的 `nprobe=64` 召回 0.976 够用，选 IVF 是对的
——把它挡回去才是拿一个假承诺换一次真的性能损失。

做法：①代码与 `plan.py`/`cost.py` 的 docstring 一字未动；②补两条直接测试把边界钉住
（`test_the_degradation_choice_is_the_old_default_all_the_way_across_the_demo_scale`：10 / 11 / 200 /
1460 / 5000 / 10000 六档全落在 `post+brute`，且理由说的是"估计最快"而不是退路；
`test_the_degradation_path_is_scale_scoped_at_both_ends`：9 与 10 001 两条边界，含"延迟逐位相同"
与两句 `curve_note`）；③**适用范围以本条目为准**：决定 4 的结论在
`k ≤ n_live ≤ 1 万`（演示规模）内成立，两头各自换人（F9 立过同样的规矩：范围与前置里的话
不在事后改写，否则后来人看不出它原来写过什么——纠正一律进本节）。

推论（**对 Task 7/8/9/11/12**）：①Task 8/11 那两条"没跑过 ANALYZE 时选出来的是 `post+brute`"的
用例必须留在**演示规模**的库上（它们现在是：`db` fixture 11 条 × `k=3`），照写就对，
**不要**把它们挪到 1 万条以上的 fixture 上去——那里选择会翻成 `post+ivf`；②Task 7 的
`test_explain_does_not_need_an_embedding_model` 用的是 **1 条**文档 + `k=1`：`budget = min(1·4·8, 1) = 1`、
post 的召回 `min(1, 1×1/1) = 1.0`，延迟与 `pre+brute` 逐位相同而并列键取 `post`，所以
`payload["plan"]["backend"] == "brute"` 照过（若有人把那条用例的 `k` 改成 10，就会踩到下边界）；
③Task 12 的 README 与 `EXPLAIN` 的措辞："没跑 `ANALYZE` 时按不过滤估计，演示规模的库上选出来
就是旧默认值"，不要说成"任何库上行为逐字不变"。

**F13. Task 6 的账：用例数 9 → 18、全量 724 → 742；变异 25 条红 23（2 条绿逐条有理由）；`to_dict`/`_verdict` 与 `nlist` 这条轴在原文里一条用例都没有，补了 9 条直接测试**

**（一）计数。** Step 1 交付 **9** 条（不是 Step 4 写的 8 条，见 F11 末尾），本节按教训 3/B 补 **9** 条，
`tests/test_optimizer_plan.py` 合计 **18** 条；全量从 `724 passed, 1 deselected` 变成
**`742 passed, 1 deselected`**（实测）。计划原文 Step 4 的 `684 passed` 因此平移 **+58**；
Task 7 及以后一律按"比上一步只多不少"判断。

**（二）为什么补 9 条。** Task 6 的交付物里有两块在本 Task 结束时**一个调用点都没有**：
`Choice.to_dict()` 与它唯一的使用者 `_verdict()`（整个 `EXPLAIN` 的形状，第一个调用方是 Task 7 的
`SentiDB.explain()`）以及 `choose` 的 `nlist` 形参（`db` 会拿 `--nlist` 喂进来）。计划原文那 9 条
一个字都没提到它们——实测：把 `_verdict` 换成 `return ""`、把 `to_dict` 的 `eligible` 写死成
`True`、或者把 `to_dict` 的 `"candidates"` 键改名，原文那 9 条**一条都不红**。补的 9 条：

| 补的用例 | 钉的是什么 | 判别式（实测红几条） |
|---|---|---|
| `…to_dict_is_the_explain_shape_and_is_json_serializable` | 键集 / JSON / 候选表的排序（达标块在前，全场最快的 `nprobe=1` 排在第 9 位）/ 三种判词的**逐字**措辞 | `to_dict_drops_verdict` 红 2、`…eligible_hardcoded_true` 红 2、`verdict_gap_uses_absolute_ms` 红 1、`candidates_keep_enumeration_order` 红 1 |
| `…to_dict_says_so_when_nothing_is_eligible` | 退路那一条的判词是"（估计召回最高）" | `verdict_chosen_always_fastest` 红 1 |
| `…pinned_axes_all_show_up_in_the_notes_and_nlist_reaches_the_plan_space` | 三个开关都在 `notes` 里 / `nlist` 进 `key()` / off-grid 比例走插值（0.747） | `notes_drop_pinned_axes` 红 1、`choose_drops_nlist` 红 1 |
| `…choose_reads_the_cost_model_at_call_time_so_the_model_can_be_swapped` | Task 7 那条变异用例的**机制**：换成"ivf 永远最便宜"选择跟着变，换回来变回去 | `reason_hardcodes_post_brute` 红 2、`choice_hardcoded_to_first_plan` 红 5 |
| `…the_reason_is_specific_to_the_choice` | 四个选择四句不同的理由，各自点着自己的计划名与毫秒数 | `reason_is_a_constant` 红 5 |
| `test_a_choice_is_an_immutable_value` | `frozen=True` 与两个 tuple 字段 | `choice_not_frozen` 红 1 |
| `…the_degradation_choice_is_the_old_default_all_the_way_across_the_demo_scale` | 决定 4 端到端（6 档规模） | `choice_picks_fastest_overall` 红 12 |
| `…the_degradation_path_is_scale_scoped_at_both_ends` | F12 的两条边界 + 曲线来源两句话 | `choice_picks_max_recall_always` 红 4 |
| `…a_target_of_one_admits_only_the_exact_plans` | `recall_target` 的上端点 1.0 与"int 归一成 float" | `target_not_normalized_to_float` 红 1 |

**（三）变异账：25 条，红 23 / 绿 2**（逐条实测；脚本沿用 F10（四）那四条保护，结尾断言源文件与
pristine 逐字节相同）。**同一批变异在"原文那 9 条"上只红 8 条**——判别力是这么实测出来的
（同一个脚本、同一份实现，只换 `-k` 选哪些用例）：

| 变异组 | 原文 9 条 | 补完 18 条 |
|---|---|---|
| `to_dict` / `_verdict`（键集、`eligible`、判词的三种措辞与精度） | 7 条**全绿** | 7 条全红 |
| 候选表排序（改回枚举顺序 / 只按毫秒排） | 2 条**全绿** | 2 条全红 |
| `notes`（三个开关 / 曲线来源 / 退路说明） | 3 条红 1 | 3 条全红 |
| `nlist` 与钉住的 backend 透传 | 2 条红 1 | 2 条全红 |
| 理由的具体性（常量理由 / 写死计划名） | 2 条红 1 | 2 条全红 |
| 选择规则本身（写死第一条 / 无视召回线 / 只挑召回最高） | 3 条红 3 | 3 条全红 |
| 值对象与目标校验（`frozen` / bool / 区间 / int→float） | 4 条红 2 | 4 条全红 |
| 负对照（改 docstring、改局部变量名） | 2 条绿（预期） | 2 条绿（预期） |
| **合计** | **红 8 / 绿 17** | **红 23 / 绿 2** |

17 条绿里有 **15** 条是这次补的 9 条用例接住的（另外 2 条是刻意的负对照）：`to_dict` 3 +
`_verdict` 4 + 候选表排序 2 + `notes` 2 + `nlist` 1 + 写死理由 1 + `frozen` 1 + int→float 1。
唯一一条"本想让它红、实测绿"的是 `target_not_normalized_to_float`（删掉 `_validated_target` 里那句
`float(value)`）——它在比较与格式化上**可证明不可观测**（int `1` 与 `1.0` 在 `>=` 与 f-string 里
逐字相同），只有 `to_dict()["recall_target"]` 的类型会变，所以补了一条
`isinstance(choice.recall_target, float)` 把它变成可观测的（补完红 1；在补它之前，这条变异在
18 条上也红 **0**）。

---

### F14 —— Task 7 Step 1 用了一个没写来源的名字（照抄 `NameError`）

**现象**：Step 1 的用例里出现 `DEFAULT_RECALL_TARGET`，但同一段既没有 import 也没有说明它是
谁定义的。照抄那一步的代码，第一行断言就 `NameError`，而不是计划 Step 2 预期的
"`AttributeError: 'SentiDB' object has no attribute 'explain'`"。

**裁定**：这是**计划漏写 import**，不是断言错。定义处在 `sentidb.optimizer.cost`
（`cost.DEFAULT_RECALL_TARGET = 0.9`），实施时补上显式 import，并按 F2/F4 的口径
**从定义处 import 而不是从 `sentidb.db` 转一手**——这条用例要核对的恰恰是
"计划里的目标就是代价模型说的那个默认值"，转一手就把要验的东西验没了。

**推论（对 Tasks 8–16）**：计划里凡是出现常量名的地方，都要先确认它**在哪定义**；
`DEFAULT_NLIST` / `DEFAULT_NPROBE` / `PLAN_BACKENDS` 同样是 `cost.py` 定义的，
Task 11 的 CLI 默认值引用它们时不要从 `db` 转手。

---

### F15 —— Task 7 那条"防写死"的变异用例，单模型版本**接不住写死的实现**

这是本计划里最值得记的一条：**spec §8 风险 3 的守卫本身，差点是假的。**

**现象**：计划 Step 1 的 `test_the_choice_follows_the_cost_model_not_a_hardcoded_table`
只把代价模型换**一次**（"ivf 永远最便宜"），然后断言选中 ivf。实测：把
`_resolve_plan` 整个换成一句
`return Choice(plan=Plan("ivf", …, 0.001, 1.0))`——**完全不看模型**——那两条断言**照样全绿**。
换一次模型只证明了"结果与这一次的量级相容"，证明不了"结果跟着模型走"。

**修法**：让模型**说两次不同的话**。第二个假模型让 `pre` 成为"永远最便宜"，于是
`backend` / `filter_mode` / `estimated_ms` / `estimated_recall` 四项**全都**与第一个不同
——任何写死的返回都过不了。再补一条**自洽检查**：换成第一个模型后，被选中的必须是
**候选表里最便宜的达标项**（候选表是同一个模型算出来的），它挡的是
"选了模型、但没按模型的估计选"，即"选"与"报"必须同源。

**变异账（14 条，同一份实现、同一个脚本，只换 `-k`）**：

| 变异 | 原文 5 条 | 补的 9 条 | 全集 14 条 |
|---|---|---|---|
| `hardcode_resolver_to_post_brute`（不看 n_live/选择率/k 的写死表） | 红 5 | 红 8 | 红 13 |
| `explain_bypasses_resolver`（选择率与 nlist 都进不去） | 红 1 | 红 7 | 红 8 |
| `explain_prints_a_hardcoded_table`（**§8 风险 3 的字面场景**） | 红 2 | 红 1 | 红 3 |
| `selectivity_ignores_the_predicate` | 红 1 | 红 0 | 红 1 |
| `custom_predicate_branch_never_taken` | 红 1 | 红 0 | 红 1 |
| `event_half_always_one` | **红 0** | 红 2 | 红 2 |
| `statistics_summary_always_fresh_and_zeroed` | **红 0** | 红 3 | 红 3 |
| `nlist_not_passed_through` | **红 0** | 红 1 | 红 1 |
| `recall_target_ignored` | 红 1 | 红 0 | 红 1 |
| `no_degradation_reason_in_selectivity_note` | **红 0** | 红 2 | 红 2 |
| `_query_vector_hides_the_shared_contract` | **红 0** | 红 1 | 红 1 |
| `explain_reason_is_a_constant` | **红 0** | 红 1 | 红 1 |
| 负对照：只改 docstring / 只加注释 | 红 0（预期） | 红 0（预期） | 红 0（预期） |
| **合计** | **接住 6 / 12** | **接住 9 / 12** | **接住 12 / 12** |

**原文那 5 条只接住 12 条真实变异里的 6 条**，其中 **5 条完全接不住**
（事件那一半、统计摘要、nlist 透传、降级理由、`query` 是否共用契约）。
这与 F4（缓存 4 条变异红 0）、F2（`StatsView` 变异红 0）是同一个病：
**计划给的用例往往只验"形状对不对"，不验"值是不是从该来的地方来的"。**

**推论（对 Tasks 8–16）**：凡是计划里写"把 X 换成假的，Y 必须跟着变"这种
**防写死**用例，**都要至少换两次**，并且断言两次的结论**互不相同**。
换一次的版本是可以被一个常数满足的——那不是测试，是装饰。

---

### F16 —— Task 8 有三个真问题：切换用例没跑 `ANALYZE`（必红）、"旧脚本不受影响"的范围比 F12 说的更窄（4 条既有用例被改语义）、以及"执行的分支真的读了计划"一条用例都没验

**（一）`test_a_selective_predicate_switches_the_plan_to_pre_without_being_told` 照抄必红：
它的前提是"有统计信息"，而它用的 `db` fixture 从没跑过 `ANALYZE`。**

现象（Step 3 的代码逐字实现后跑 Step 1 的用例）：

```
>       assert tight["plan"]["text"] == "pre+brute"
E       AssertionError: assert 'post+brute' == 'pre+brute'
```

那份手算（`doc_id = 0` 的选择率 1/11 ⇒ post 的估计召回 0.333 < 0.90）**每一个数都对**，
缺的是入口条件：`_selectivity_of` 的第一条边界是"统计信息不可用 ⇒ 谓词那一半按 1.0"，
于是两次查询的选择率都是 1.0、两次都选 `post+brute`——这条用例要验的"谓词进了模型"
根本没被验到。计划 Step 1 给它的 docstring 写着手算，却没写这一步手算**要有统计才成立**。

裁定：**错的是用例缺一步前置，不是实现**。实测在用例开头加一句 `db.analyze()` 后
`tight["plan"]["text"] == "pre+brute"`、`tight["filter_mode"] == "pre"`、
`tight["results"]` 恰好是 `[0]`（与计划 Step 3 的预期逐字一致）。按"统计信息不可用 ⇒
1.0"是 Task 7 已经定下的边界（`test_no_statistics_degrades_…` 专门钉过），不能为了让这
条用例过而把它改掉。**实现一字未动，只给用例加了那一句和一句说明**。

推论（对 Tasks 9–16）：凡是断言"谓词影响了计划"的用例，都必须先 `db.analyze()`——
否则验的是降级路径，而它恰好**永远**给出 `post+brute`（比"什么都没验"更坏：它是绿的）。

**（二）F12 那条"没统计 ⇒ 旧默认值"的承诺只在没有文档级谓词时成立；`filters=` 一侧的
4 条既有用例因此换了语义（这是 Task 8 最贵的一处，必须在文档里说准）。**

计划 Step 1 的原话是"没有统计信息时选择率按 1.0 估计，选出来的一定义是 `post+brute`"，
F12 把它收窄成"演示规模"。**实测还要再收窄一次**：选择率为 1.0 时，模型在演示规模上
算出来的是

| 计划 | 估计延迟（`n_live=11`、`k=3`、`oversample=4`） |
|---|---|
| `post+brute` | `1.10e-3×11×1 + 2.40e-3×11 = 0.0385 ms` |
| `pre+brute` | `1.10e-3×11×1 + 2.40e-3×11 = 0.0385 ms` |

两者**恰好相等**（后过滤的候选预算 `min(k·oversample·8, 11) = 11` = 全库，于是两条路的
"扫多少向量 + 读多少文档"逐位相同），并列时按计划名取 `post` —— 所以"无谓词"那一档确实
是 `post+brute`，向后兼容成立。**但 `QueryFilters` 里的条件（sources / time_range /
min_score / event_ids）进不了选择率模型**（`_selectivity_of` 只看 `where` 那个谓词节点），
于是它们与无谓词**完全同档**：选择率 1.0。而只要选择率不是 1.0（`where` 那一侧在有统计时
估得出来），两种模式的成本就分开了：实测 `doc_id = 0`（选择率 1/11）下
`post+brute = 0.0627 ms`（召回被候选预算压到 0.333）而 `pre+brute = 0.0275 ms`（召回 1.0），
`pre+brute` 胜出。**`filters=` 的口径与 `where=` 不同**这件事本身就是这一节要记的东西。

实测（`db` fixture，11 条）：

```
sources weibo k50        plan=pre+brute   mode=pre   cand=  4 filtered_out=  0
min_score .9 k50         plan=pre+brute   mode=pre   cand= 11 filtered_out=  8
event_ids (999,)         plan=pre+brute   mode=pre   cand=  0 filtered_out=  0
event_ids ()             plan=pre+brute   mode=pre   cand=  0 filtered_out=  0
```

`candidates` 的**口径**两种模式不同（后过滤 = 本轮取回的候选数，预过滤 = 掩码命中的条数），
所以 `post → pre` 的切换会改这 4 条既有用例的两个报告值：全量实测 **4 failed**，正是
`test_exhausted_when_the_predicate_matches_too_few_documents`、
`test_event_ids_filter_resolves_aliases`、
`test_event_ids_filter_on_an_unknown_event_returns_nothing`、
`test_empty_event_ids_tuple_filters_everything_out`——计划 Step 1 预期"只有一条（结果字典的
键集）需要改"，**少算了这 4 条**。**结果本身不变**（候选充足时两种模式给出同一个 top-k，
这是 `query.py` 早就写明的契约；实测那 4 条的结果断言全部照过）。

裁定：**错的是"逐字相同"这句话的范围，不是实现**。四条证据——①把 `QueryFilters` 的条件
也接进选择率模型是**扩大模型输入**（Task 2/5 的标定与 `where`/`filters` 的分工都建立在
"只估谓词语言"上），属于本 Task 范围之外，且会改动 Task 9–16 依赖的行为；②这 4 条用例里
三条钉的是**后过滤的口径**（"候选池见底就收手"、"11 条候选里筛掉 5 条"），钉 `filter_mode`
本来就是它们的正确写法；③_CLI 一侧不受影响：`cli._cmd_query` 永远显式传 `--filter-mode`
（Task 11 才把它的默认值改成 `auto`），所以"旧脚本"这条路上没有任何变化；④`query()` 的
默认值改动**确实**为了实现线 2 的诊断第 2 条而有意改变行为，把 4 条用例改成"钉住模式"是
把它们的意图说得更准，不是迎合实现。于是**实现不动**，给那 4 条用例各加一处
`filter_mode="post"` + 一句说明。

**推论（对 Tasks 9–16）**：
①凡是断言"谓词影响了计划"的用例，都必须先 `db.analyze()`——否则验的是降级路径，而它恰好
**永远**给出 `post+brute`（比"什么都没验"更坏：它是绿的）；
②README 与 `EXPLAIN` 的措辞要写成"**没有谓词**、也没跑过 `ANALYZE` 时，演示规模的库上选
出来就是旧默认值"——不能写成"任何库上行为逐字不变"，也不能写成"旧脚本一个字都不变"；
③**给 Task 11 的预警**：CLI 现在之所以不受影响，是因为 `cli._cmd_query` **永远显式传**
`--filter-mode`（它的 `default="post"`）。Task 11 一旦把这个默认值改成 `auto`，
`tests/test_cli.py` 里那些断言 `candidates` / `filtered_out` / `filter_mode=…` 的用例
（`test_query_reports_backend_filter_mode_and_counts` 一类）会**按上面第（二）条的机制**
一起翻过去——那一步必须预留改这些既有断言的预算，不要按"只有结果字典的键集要改"来算。

**（三）计划原文那 8 条用例里，"`query` 执行的分支真的读了计划"一条都没验：把执行分支
短路掉（`if False:`），8 条全绿。**

现象（F15 的手法：同一条变异，只换选哪些用例。基准那一列是**把计划 Step 1 的 7 条逐字抄进
`tests/test_query.py` + `test_db.py` 那条 `same_plan`**——注意 HEAD 上并没有这 7 条，
Task 7 的同名占位用例在 `test_db.py`、Task 8 会把它们从那里删掉，所以"改造前那 8 条"只能
这样构造出来量）：

| 变异 | 计划原文的 7+1 条 | 补 1 条之后（9 条） |
|---|---|---|
| `executor_ignores_the_resolved_filter_mode`（`if filter_mode == "pre"` → `if False`） | **红 0** | 红 1 |
| `recall_target_dropped`（`recall_target` 不传给规划器） | **红 0** | 红 1 |
| `nlist_defaulted_instead_of_planned`（`nlist`/`nprobe` 不取自计划） | **红 0** | 红 1 |
| `hardcode_query_result_to_post_brute`（`plan` 换成写死的 `post+brute`） | 红 5 | 红 6 |
| `query_bypasses_resolver_entirely`（选择器整个绕过） | 红 6 | 红 8 |
| `executor_ignores_the_resolved_backend` | 红 4 | 红 5 |
| `backend_reported_as_a_constant` | 红 4 | 红 5 |
| `plan_dropped_from_the_result` | 红 7 | 红 8 |
| `defaults_stay_at_the_old_concrete_values` | 红 2 | 红 3 |
| **合计（13 条真变异）** | **接住 10/13** | **接住 13/13** |

（上表只列有差别的 9 条；`plan_reported_without_nlist_nprobe`、`plan_reason_dropped_…`、
`statistics_reported_as_a_constant`、`nprobe_dropped` 两列同为"红 3/3/1/1"，
两条负对照两列都是刻意绿。）

原因与 F15 同源，但**换了位置**：计划原文那 8 条钉的全是**报告**（`result["plan"]` /
`result["backend"]` / `result["filter_mode"]`），而"报告"与"真的走了哪条分支"是两件事——
一个先解析计划、再把 `filter_mode` 硬编码成 `"post"` 去执行的实现，报告与执行就分家了，
而设计文档 §8 风险 3 要防的正是这个。**还有两条同类的空隙**：`recall_target` 与
`nlist`/`nprobe` 的透传在原文那 8 条上一条都没接住（`recall_target` 那条是因为原文里
唯一验它的用例把 `backend="ivf", nprobe=1` 一起钉住了，"不传 `recall_target`"与
"传了但也达不到 0.99"在这组参数上给出同一句话）。

修法：按 F15 的"让模型说两次不同的话"，补一条
`test_the_plan_query_reports_is_the_one_it_executes`：两个假模型让**两次执行的模式不同**
（"ivf 永远最便宜"⇒ `post+ivf(…)`；"pre 永远最便宜"⇒ `pre+brute`），断言①两条命令的实际
分支不同、②每条命令的 `candidates` 与它**报告**的模式对得上。判别式是 `candidates` 的
口径（post 报 11、pre 报 1，实测两值可由 `filter_mode` 钉死跑出来），并先断言"两个参考值
确实不等"以免这条用例恒真。这一条同时接住了 `recall_target_dropped` 与
`nlist_defaulted_instead_of_planned`——因为两个假模型是从**真实模型**包装出来的，
`recall_target` / `nlist` / `nprobe` 任何一个没传下去，候选表与选中的那条都会变。

**（四）账。** Task 8 的用例数 8 → **9**（补的那一条），全量从 `756 passed, 1 deselected`
变成 **`765 passed, 1 deselected`**（实测：756 + 7 条 + 1 条 + 1 条 = 765）。15 条变异
（含 2 条刻意的负对照）在**全量**上接住 **13/15**——与"只跑 Task 8 这 9 条"的 13/15 一致；
在"计划原文那 7+1 条"上只接住 **10/15**。

---

### F17 —— Task 9 有三处真问题：列表用例断言了 Task 10 才有的 `explain`（Step 4 的"确认通过"做不到）、`--embedding` 那条照抄**恒真**、以及报告"存活数"用错计数器时原计划四条用例一条都不红

**（一）`test_analyze_and_explain_are_listed_in_help_and_usage` 断言 `explain` 也在清单里，
而 `explain` 是 Task 10 才落地的子命令——照抄必红，且 Step 4 明确要求"确认通过"。**

现象（Step 3 的代码逐字实现后跑 Step 1 的用例，Step 4 的关口）：

```
tests/test_cli.py::test_analyze_writes_the_stats_file_and_prints_a_summary PASSED
tests/test_cli.py::test_analyze_needs_no_embedding_flag PASSED
tests/test_cli.py::test_analyze_missing_db_exits_1 PASSED
tests/test_cli.py::test_analyze_and_explain_are_listed_in_help_and_usage FAILED
E       AssertionError: assert 'explain' in '...\n    analyze   收集统计信息并落盘（stats.json；不需要模型）\n...'
1 failed, 3 passed, 95 deselected
```

实测 `python -m sentidb.cli --help` 里 `analyze` 在、`explain` 不在（Task 9 只交付前者），
所以这不是实现缺了什么，而是**那条用例的断言范围跨到了下一个 Task**。计划让 Task 9 Step 4
"确认通过"、又在同一步的用例里要求一个 Task 10 的产物，两者不可能同时成立。

裁定：**错的是用例的范围，不是实现**。三条证据——①两个子命令各有自己的 Step 1/Step 3/Step 5，
Task 9 的提交信息（`feat(cli): analyze 子命令……`）里不含 `explain`；②`main()` 那句可用清单
确实是**两个调用点**之一（另一个是 `sub.add_parser` 的注册表），Task 9 只改了它；
③把 `explain` 那句留在 Task 9，唯一的效果是让 Task 9 的提交长期处于"红"状态，
而下一次能把它变绿的动作属于 Task 10。于是**只断言 `analyze`**，并在用例 docstring 里写明
"Task 10 Step 1 再把 `explain` 补进本用例"——`explain` 落地那一刻，这条用例会**自动**
开始替它把关（Task 10 必须回改这里，否则它就漏了）。

**（二）`test_analyze_needs_no_embedding_flag` 的那句 `!= 0` 是恒真的**——把 `analyze` 整个
不接上，它照样绿。这正是教训 B/6 说的"如果这个特性完全没实现，这条用例会红吗"。

现象：Step 2 的预期原文是"**前两条**退出码非 0（`analyze` 不是已知子命令，argparse 返回 2）"
——计划自己就写明了那时 `analyze` 还不是已知子命令。而"不是已知子命令"与"命令接上了、
只是不认 `--embedding`"**退出码都是非 0**，那句断言分不开两者。实测照抄那一版：

```
tests/test_cli.py::test_analyze_needs_no_embedding_flag PASSED       [ 50%]
3 failed, 1 passed, 95 deselected
```

——Step 2 说"前两条失败"，实际是"**只有一条**失败、这条绿"。它绿得毫无信息量：
`main([...]) != 0` 在当前 HEAD 上**永远**成立。

裁定：**断言换成 argparse 打出的那一句**：`unrecognized arguments: --embedding hash`
必须出现在 stderr 里；再补一句 `unrecognized arguments: analyze` **不能**出现。
两句话合起来只有一种实现能过——"`analyze` 接上了 **且** 它的参数表里没有 `--embedding`"
（只留第一句的话，"`analyze` 没接上"也满足它，见下面变异账的最后一行）。

**（三）`n_live` 与 `n_docs` 在 fixture 上相等 ⇒ "把存活数从 `n_docs` 取"这条变异红 0。**

`db_with_data` 是刚导入的干净库（3 条、无墓碑），`n_docs == n_live == 3`，所以那行
`分析完成：存活 {summary['n_live']} 条 | 墓碑 {summary['n_deleted']} 条 | 物理行 {summary['n_docs']} 条`
里**前两格与第三格逐字相同**，任何一格接错都看不出来；"墓碑"那一格更是从头到尾没被验过。
这与 F2/F4/F15 是同一个病：**计划给的用例只验"形状对不对"，不验"值是不是从该来的地方来的"。**

裁定：补两条直接测试——
`test_analyze_reports_the_three_counts_apart`（先 `delete --doc-id 0`，把三个数变成
**2 / 1 / 3** 两两不等，于是任一格接错都变形）与
`test_analyze_reports_the_bin_count_the_statistics_actually_have`（把收集器换成"只切 8 个桶"
的桩，让"这份统计的真实桶数"与常数 `HISTOGRAM_BINS == 16` **不相等**，于是"写死 16"与
"回头再读一次常数"两种实现都露馅）。

顺带记一条**踩过的坑**：第一版补丁是 `monkeypatch.setattr(optimizer_stats, "HISTOGRAM_BINS", 8)`，
**无效**——`collect` 调的是 `_histogram(stamps)`，而 `HISTOGRAM_BINS` 已经被 `_histogram`
的默认参数在**定义时**绑定住了，改模块属性不影响它（实测改完照旧 16 桶）。
判别式要打在**调用链真正读的那个位置**上，打在常量名上等于自欺。

**（四）账。** Task 9 的用例数 4 → **7**，全量从 `765 passed, 1 deselected` 变成
**`772 passed, 1 deselected`**（实测：765 + 7）。12 条变异（1 条刻意负对照、1 条
**证明为结构性不可观测**）在**全量**上接住 **10/10 可观测的**。逐条：

| 变异 | 计划原文那 4 条 | 补完这 7 条 |
|---|---|---|
| `analyze_subcommand_never_registered` | 红 4 | 红 6 |
| `analyze_missing_from_the_usage_hint` | 红 1 | 红 1 |
| `analyze_never_collects_anything` | 红 1 | 红 3 |
| `stats_land_somewhere_else` | 红 1 | 红 1 |
| `histogram_bins_printed_as_a_literal` | **红 0** | 红 1 |
| `histogram_bins_read_from_the_constant_not_the_collected_stats` | **红 0** | 红 1 |
| `sources_printed_as_an_unqualified_label` | 红 1 | 红 1 |
| `live_count_reported_from_the_wrong_counter` | **红 0** | 红 1 |
| `time_range_omitted_from_the_report` | 红 1 | 红 2 |
| `analyze_needs_no_embedding_flag` 那句 `!= 0` 单独看（不接子命令） | **红 0** | 红 1 |
| `observable_analyze_would_need_a_model_if_the_flag_came_back`（判别式，见下） | 红 0 | **红 2** |
| 负对照：只加一行注释 | 红 0（预期） | 红 0（预期） |
| **合计（11 条真变异）** | **接住 6/11** | **接住 11/11** |

**另一条必须写清楚的账：`_open_any` → `_open` 这个变异是"结构性不可观测"的，不是用例写漏了。**
它在本 Task 的 7 条用例上**红 0**，而且**换任何用例都红不了**——理由是读代码就能证明的：
`_open` 里那句是

```python
kind = getattr(args, "embedding", None)
embedding = _embedding(kind) if kind else None
```

而 `analyze` 的参数表里没有 `--embedding`，`getattr(..., None)` 拿到的就是 `None`，
于是 `_embedding` **一次都不会被调用**；实测两条路径的返回值逐字相同
（`_open_any` → `_embedding=None, _embedding_name='unknown'`；`_open` → 同）。
唯一会分叉的时刻是"**将来有人给 `analyze` 补上一个可选 `--embedding`**"，那时
`default="hash"` 会让 `kind` 非空、模型真的被装上。所以判据必须打在**那个组合**上：
`observable_analyze_would_need_a_model_if_the_flag_came_back`（同时改调用与参数表）
实测**红 2**——`test_analyze_needs_no_embedding_flag` 与
`test_analyze_never_even_touches_the_embedding_factory`（后者把 `cli._embedding` 换成
"被叫到就记一笔"的桩，断言调用数 **0**）两条一起把它拦下。**这就是"证明它为不可观测"的
意义：不是"测不出来就算了"，而是把能把它变成真实的组合写出来、并证明用例接得住。**

**推论（对 Tasks 10–16）**：
①**每个 Task 的 Step 1 只能断言本 Task 交付的东西**。Task 10 的 Step 1 要**回改**
`test_analyze_is_listed_in_help_and_usage`，把 `explain` 补进去（那一步它才存在）；
Task 11/12 同理——凡是"清单类"断言（子命令表、可用清单、`--help` 列表），
都要**只列到本 Task 为止**，否则该 Task 的 Step 4 永远做不到"确认通过"。
②凡是新子命令的"不需要模型/不需要某参数"用例，**不要写 `!= 0`**：那是恒真的。
要么断言 argparse 那一句（本文（二）），要么把"不该被调用的那件事"换成桩数调用次数（本文（四））。
③**"某个槽位接错了"这类变异，必须让两个槽位在同一份 fixture 上取不同值**：
`n_docs == n_live` 的干净库分不开它们，先删一条（或先降级一次）再断言。
④`cli.py` 里"子命令清单"有**两个调用点**（`sub.add_parser` 的注册表、`main()` 里那句
"缺少子命令（可用：…）"），Task 12 的"子命令清单收尾"要一次改全——漏掉后者不会有任何
东西报错，只会让提示里少一个能用的命令。

---

### F18 —— Task 10 有四处真问题：那条"不需要模型"的用例又是恒真的（F17 推论②刚判死过）、计划自己声明的"候选逐条列出"在它的 4 条用例上一条都没验、CLI 层的"EXPLAIN 说的 == query 做的"到本 Task 结束**还**做不到，以及 `explain` 的参数校验比 `query` 少一半

**（一）`test_explain_needs_no_embedding_flag` 照抄了 F17（二）刚判死的那句 `!= 0`——它在 Step 2 就是绿的。**

现象：计划 Step 1 的第 4 条逐字是

```python
def test_explain_needs_no_embedding_flag(cli, db_with_data):
    assert main(["explain", "--data-dir", str(db_with_data), "--query", "地震",
                 "--embedding", "hash"]) != 0
```

Step 2 要求它 FAIL，实测**它是绿的**：那一步 `explain` 还不是已知子命令，argparse 返回 **2**
（`invalid choice: 'explain'`，同一份 Step 2 输出里另外三条断言正是 `assert 2 == 0`），
而 `2 != 0` 恒成立。把"子命令根本没接上"这个变异打上去量了一遍：**原文那 4 条只红 3 条，
第 4 条照旧绿**——它连"这个特性完全没实现"都分不出来。附带两处小病：参数表里的 `cli`
fixture 一次都没用（所以输出也没被看到），`capsys` 也没接，argparse 打的那句话也就没人读。

裁定：照 Task 9 的修法换断言——stderr 里必须出现 `unrecognized arguments: --embedding hash`，
且**不能**出现 `unrecognized arguments: explain`（后者排除"子命令没接上"）。再补一条
`test_explain_never_even_touches_the_embedding_factory`（把 `cli._embedding` 换成计数桩，
断言调用 0 次），它才是"不需要模型"的判别式。

**（二）计划写着"候选逐条列出（含每条为什么没被选中）"，而原文那 4 条里没有一条会因此变红。**

现象：把候选表短路成空表（`for item in payload["candidates"]]` → `for item in []]`，
于是只打表头 + 选中项 + 理由），原文 4 条**全绿**：唯一提到候选表的那条只断言了
`"候选计划："` / `"估计召回"` / `"估计延迟"` 三个**标题词**，而这三样在空表上也照样打印
（"估计召回"甚至在理由那一行里还出现一次）。同类空洞还有两处：把打印出来的**选择率**
换成常数（原文 4 条红 0）、把 **`--recall-target`** 写成常数或干脆不传给规划器（红 0）
——都是"槽位接错了也看不出来"。

裁定：给第 1 条补两行**会跟着表体一起变**的断言：一条没被选中的候选
（`pre+ivf(nlist=256, nprobe=1)`）和它的判词（`召回 0.226 < 目标 0.90`）；再补
`test_explain_honours_the_recall_target`（默认目标 0.90 → `post+ivf(nlist=256, nprobe=256)`；
放宽到 0.50 → 更便宜的 `pre+ivf(nlist=256, nprobe=16)` 就达标了——`召回目标：` 与 `选择：`
两行**同时**翻过去）。

**（三）CLI 层的"EXPLAIN 说的 == query 做的"在本 Task 结束时只对"没有谓词"那条路成立；
带谓词的默认路径上两者仍然分家，因为 `query` 的三个开关还是钉死的默认值（Task 11 才降级）。**

现象（真实 CLI，2000 条演示库 `data/sample.jsonl`，已跑过 `analyze`）：

```
$ python -m sentidb.cli explain --data-dir DB --query 地震 -k 10 --where "doc_id = 0"
选择率：谓词 0.001（来源计数 + 时间直方图（and/or 用独立性假设））× 事件 1.000（不按事件过滤）→ 取 min 0.001
post+brute                       0.016     9.57 ms   召回 0.016 < 目标 0.90
pre+brute                        1.000     4.80 ms   选中（达标里最快）
选择：pre+brute

$ python -m sentidb.cli query --data-dir DB --query 地震 -k 10 --where "doc_id = 0"
查询：地震（embedding=hash，backend=brute，filter_mode=post，top-10）
暂无命中（候选 320 条，库内共 2000 条文档；谓词太严？试试放宽 --where/--min-score）
```

`explain` 说 pre（估计召回 1.000），`query` 实际走 post（模型给 post 的估计召回 **0.016**）
——**它真的一条都没查回来**，而那条文档确实在库里（同一组参数加 `--filter-mode pre` 就是
`命中：1 条 | 候选：1 条`）。两边都没有错：`p_explain` 的默认值是"交给代价模型"（`auto`），
而 `p_query` 此刻仍是 `post`（Task 11 要改的正是它）。这是**任务切分留下的窗口**：本 Task
交付的 `explain` 已经按新语义（自动选计划）回答，`query` 还没被降级——设计文档 §8 风险 3
那条不变量在 CLI 层的**默认路径**上要等 Task 11 才真正成立。

裁定：①**实现不动**——Task 11 的 Files 里写着 `p_query` / `_cmd_query` / `_check_args` /
`_check_query_args`，现在动它会把 F16 推论③预告的那批既有断言（`candidates` / `filtered_out`
口径）一起翻过去，那是 Task 11 的预算；②本 Task 用一条**显式给同一组开关**的用例把 CLI 层
的一致性钉住（`test_explain_prints_the_plan_the_query_really_executes`：钉 pre 与钉 post
各跑一次，断言两边报的是同一条计划，且两次的 `候选：` 口径不同——1 vs 3，免得"一致"是
同义反复）；③给 Task 11 留一条验收项：`query` 的默认值降到 `auto` 之后，上面那两条命令必须
给出**同一个**计划。

**（四）`explain` 的参数校验比 `query` 少一半：`--nlist` / `--nprobe` / `--recall-target`
的取值现在是在开库**之后**才被代价模型拦下的（计划 Step 3 那句注释说过头了）。**

现象：

```
$ python -m sentidb.cli query   --data-dir nope --query 地震 --nlist 0
错误：--nlist 必须为 ≥1 的整数，收到 0            ← 本文件"参数错在开库之前报"的约定
$ python -m sentidb.cli explain --data-dir nope --query 地震 --nlist 0
错误：打不开库：nope 不是 SentiDB 数据目录……      ← 同一个坏参数，先撞上 I/O
```

两条都是退出码 1 + 一句中文 + 无 traceback（验收不破），差的只是"报的是哪一句"。
计划 Step 3 给的注释写的是"`_check_query_args(args)` # 谓词、分数、三个执行开关、召回目标：
与 query 同一套"——**这一步它并不校验后两样**（那几条是 Task 11 Step 5 才并进去的），
照抄下来就是一句当场为假的注释。

裁定：①**不加**一遍重复校验：Task 11 Step 5 明确把这三条并进 `_check_query_args`，而本 Task
已经让 `explain` 走这一个函数，落差届时自动消失；在 explain 分支里再抄一份，Task 11 的补丁
不会删它，两份校验迟早分叉（正是本文件反复记的那类病）。②那句注释按**现状**改写：谓词与
分数在开库前校验，开关值与召回目标目前由代价模型在开库后拦（同样一句中文 + 退出码 1），
Task 11 并齐之后两条命令完全同一套。

**（五）两处小的文字问题。** ①Files 那行写"（`_cmd_explain`、`p_explain`、`p_analyze`
之后）"，而 Step 3 的代码块说 `p_explain` 加在"`p_query` 的**之后**"——两处指的不是同一个
位置。按代码块落地（`p_explain` 紧跟 `p_query`：两个命令的参数一一对应，摆在一起最好读，
`--help` 的顺序也就成了"query 之后就是 explain"）。②Step 4 的 `Expected: 新测试 4 passed；
全量 705 passed` 是旧的累计值（实际 **8** 条 / **780** 条）——计划开头已经说明过累计值会平移，
这里只记一笔，免得后面按 705 对账。另外"新测试 4 passed"这个口径本身也不够：Task 9 按 F17
推论①收窄的那条清单用例（本 Task **回改**它把 `explain` 补进去）也在这一次里变绿，
所以这条提交动的是 8 条用例。

**（六）账。** 用例数 4 → **8**，全量 `772 passed, 1 deselected` → **`780 passed,
1 deselected`**（实测：772 + 8）。**19 条变异**（1 条刻意负对照、1 条**证明为结构性不可观测**）
在**全量**上接住 **17/17 可观测的**；**计划原文那 4 条只接住 9/17**，其中 8 条完全接不住。
逐条：

| 变异 | 计划原文那 4 条 | 补完这 8 条 |
|---|---|---|
| `explain_subcommand_never_registered` | 红 3 | 红 9 |
| `explain_missing_from_the_usage_hint` | **红 0** | 红 1 |
| `explain_ignores_the_predicate` | 红 1 | 红 1 |
| `explain_ignores_k` | 红 1 | 红 2 |
| `explain_prints_a_hardcoded_plan`（**§8 风险 3 的字面场景**） | 红 1 | 红 4 |
| `explain_prints_a_hardcoded_statistics_note` | 红 1 | 红 1 |
| `explain_prints_a_hardcoded_selectivity` | **红 0** | 红 1 |
| `explain_lists_no_candidates` | **红 0** | 红 1 |
| `explain_drops_the_reason` | 红 1 | 红 1 |
| `explain_prints_a_constant_recall_target` | **红 0** | 红 1 |
| `recall_target_not_passed_through` | **红 0** | 红 1 |
| `explain_drops_the_debug_switches` | **红 0** | 红 1 |
| `explain_skips_the_event_tree_rebuild` | **红 0** | 红 1 |
| `explain_loses_its_event_param_flags` | **红 0** | 红 1 |
| `explain_open_any_swapped_for_open_alone` | 红 2 | 红 6 |
| `explain_needs_a_model_if_the_flag_came_back`（判别式） | 红 3 | 红 7 |
| `open_any_gains_the_model_loading_path`（判别式的另一半，见下） | 红 0 | **红 0（预期）** |
| `open_any_gains_the_model_path_and_the_flag_comes_back`（组合） | 红 1 | 红 2 |
| 负对照：只加一行注释 | 红 0（预期） | 红 0（预期） |
| **合计（17 条真变异）** | **接住 9/17** | **接住 17/17** |

**"结构性不可观测"的是哪一半，要写清楚。** `explain_open_any_swapped_for_open_alone`
（`_open_any(args)` → `_open(args)`）在本 Task 上**是能红的**（红 6），但红的原因是**返回值
形状**：`_open` 返回 `(database, embedding)`，于是 `database.explain` 直接 `AttributeError`
——它证明的是"这个调用点接错了会炸"，**不是**"它会不会偷偷装模型"。真正不可观测的是
**模型那一半**：`p_explain` 的参数表里没有 `--embedding`，`getattr(args, "embedding", None)`
拿到 None，`_embedding` 一次都不会被调，所以把 `_open_any` 的函数体换成 `_open` 的那套逻辑
（`open_any_gains_the_model_loading_path`）**红 0，且换任何用例都红不了**。会分叉的时刻只有
一个：**将来有人给 `explain` 补上 `--embedding`**——那时 `default="hash"` 会让 `kind` 非空、
模型真的被装上。所以判据打在**那个组合**上：`open_any_gains_the_model_path_and_the_flag_
comes_back` 实测**红 2**（`test_explain_needs_no_embedding_flag` 与
`test_explain_never_even_touches_the_embedding_factory` 一起把它拦下）。这与 F17（四）
对 `analyze` 的结论同款，只是这次连"单换调用点会怎样"也量了一遍。

**推论（对 Tasks 11–16）**：
①**Task 11 要补一条本 Task 钉不住的验收**：`query` 的 `--filter-mode` / `--backend` 默认值
降到 `auto` 之后，`explain` 与 `query` 在**默认路径**上必须给出同一个计划（本文（三））。
②Task 11 把 `--nlist` / `--nprobe` / `--recall-target` 并进 `_check_query_args` 之后，
`explain --data-dir <不存在的库> --nlist 0` 报的必须**变成**参数错误（本文（四））——
那一步是把"参数错在开库前"这条约定补齐，不是新增行为。
③Task 12 的"子命令清单收尾"仍要改**三处**：`--help` 的注册表（Task 10 已加）、`main()` 的
"可用：…"清单（Task 9 已加）、模块 docstring 与 `epilog` 的措辞（Task 12 自己那一步）
——Task 10 一个字都没动 docstring / epilog。
④凡是"打印一张表"的输出，断言要落在**表体**上（本 Task 给第一条用例补的就是这个）：只钉
标题词的话，"表头还在、表体空了"这种改法会一路绿到底。

---

### F19 —— Task 11：新增的开关**只写进参数表与校验，没写进调用**（静默失效）；以及一个"演示规模上不可观测"的默认值

**（一）`--recall-target` 照抄落地会是一个"能过校验、能被接受、然后被静默丢掉"的开关。**
Step 3 给了 `p_query.add_argument("--recall-target", …)`，Step 5 给了它在 `_check_query_args`
里的区间校验，但**两处都没写 `_cmd_query` 里那次 `database.query(...)` 调用点**。照抄的后果：
用户传 `--recall-target 0.5`，参数解析通过、区间校验通过、退出码 0、输出照常——
**而那个值从来没到过规划器**。`_cmd_explain` 一直传着它，两条命令的契约就此分家。

这是本仓库最忌讳的一类错（"听起来生效、实际没生效"），而且是本计划第二次栽在同一处：
F18（二）记过"槽位接错"，这次是"槽位根本没接"。**裁定**：实现补上 `recall_target=`，
并补一条用例专门钉它（去掉那个实参即红）。

**推论（对 Tasks 12–16）**：本计划凡是"新增一个参数"的步骤，都要问一句
**这个参数从命令行到最终调用点的完整路径上，哪几处必须改？** 只改参数表与校验不够；
Step 里没写调用点，不等于调用点不用改。

**（二）`--backend` 的默认值从 `brute` 改成 `auto`，在演示规模上不可观测。**
F12 已记：没有统计信息时选出来的就是 `post+brute`，与旧默认**处处相同**。所以
"默认值改对了没有"这件事，靠"跑一遍看看结果变没变"**永远验不出来**——把默认值改回
`brute`，全套用例照样绿。**裁定**：这半个默认值只能靠 F15 的办法钉——**让代价模型说两次
不同的话**，断言两次选出的计划不同；任何"跑一次看结果"的写法在这里都是同义反复。
（对照：`--filter-mode` 那半个默认值**是可观测的**，因为 `pre`/`post` 在演示规模上确实
给出不同计划——只有 `--backend` 这一半需要特殊处理。）

**（三）计划原文那 4 条用例接不住的另外两件事**（都是本 Task 自己的验收项，F18 的推论已交办）：
① 默认路径上 `explain` 与 `query` 必须给出同一个计划（F18 三实测过两者分家：
`explain` 说 `pre`、`query` 走 `post`、一条都没查回来）；② `explain` 的 `--nlist` /
`--nprobe` / `--recall-target` 必须与 `query` 同一套校验（F18 四：同一个坏参数，
一条报参数错误、另一条先撞上"打不开库"）。

### F20 —— Task 12 有四处真问题：Step 1 的两条用例**看不到本 Task 的另一半**（"子命令清单收尾"一条用例都没验）、"`十个` → `十二个`"这个起点与实际文件不符（文件里写着"十一个"）、照抄 Step 3 的 docstring 替换段会**删掉** Task 9 写的理由、以及"必须在这个 `try` 里"那条理由**实测不成立**

**（一）本 Task 的两半，只有一半有测试；另一半（模块 docstring / `epilog`）一条用例都没有。**

现象：Task 12 的标题与 Files 都写明这一步包含"子命令清单收尾（模块 docstring、`epilog`）"
（F18 推论③ 专门交办过），而 Step 1 只给了两条 `info` 的用例，Step 4 的关口是"跑测试"。
实测（对**计划原文那两条逐字**的用例，逐条回退这几处改动，在**全量**上数红）：

| 变异 | 计划原文那 2 条 | 补完 4 条 |
|---|---|---|
| `epilog_untouched`（epilog 整段退回 Task 12 之前） | **红 0** | 红 1 |
| `epilog_first_paragraph_loses_analyze_and_explain`（只摘第一段那份清单） | **红 0** | 红 1 |
| `docstring_count_back_to_eleven`（"十二个子命令"→"十一个"） | **红 0** | 红 1 |
| `explain_documented_nowhere_in_the_docstring` | **红 0** | 红 1 |
| `analyze_and_explain_documented_nowhere_in_the_docstring` | **红 0** | 红 1 |
| `info_help_line_drops_the_statistics_mention`（`info` 的 help 退回旧文案） | **红 0** | 红 1 |
| `analyze_missing_from_the_usage_hint`（`main()` 的清单漏掉 analyze） | 红 1 | 红 2 |

裁定：**补一条把四处清单互相对齐的用例**（`test_the_subcommand_lists_agree_with_the_registry`）
——注册表（`sub.add_parser` 的 `choices`）是唯一真值来源，`main()` 的"可用：…"提示、模块
docstring（名字一个不落 + 那句"N 个子命令"）与 `epilog` 都必须与它一致；那个 N 要**从注册表
数出来**再与 docstring 里的中文数字比对（在断言里再写一个数字的话，它会跟着下一个 Task
一起过期——Task 9/10 两次收尾踩的就是这个）。`epilog` 那一条更进一步：**按参数表算出来**
"谁的参数表里没有 `--embedding`"，再要求 `epilog` 的第一段（讲的就是这件事）逐条点到——
把散文变成可核对的契约，而不是钉住某一句原文。

**（二）Step 3 的括注"（`十个` → `十二个`）"与实际文件不符：文件里写的是"十一个"。**
实测 `grep -n "十个" src/sentidb/cli.py` **一处都没有**；真值是 Task 9 落地 `analyze` 时写下的
"十一个子命令……"（那时 `explain` 还没落地，所以当时是对的，Task 10 没动它）。**自己数一遍**：
`sub.add_parser` 一共 **12** 处（import / analyze / info / search / events / query / explain /
timeline / docs / rebuild / delete / update），所以改的是"十一 → 十二"。裁定：按实测现值改，
计划那句括注只是过期的元信息。**推论：这类"计划说某处写着 X"的话，落地前一律先 grep 现值**
——本计划已经因为"累计 `Expected` 数字平移"记过账，这是同一类漂移出现在**正文**里的样子。

**（三）Step 3 给的 docstring 替换段是"整段替换"，照抄会删掉 Task 9 的交付物。**
计划给的文本把 `analyze` 归进"不需要 Embedding"那一档就结束了；而现文件在那一段里还有
Task 9 写下的三句结论（`stats.json` 落在库目录里、只被规划器用来估谓词选择率、派生数据
删掉不影响任何查询的正确性）与"参数表里因此没有 `--embedding`，与 `info` / `events` 同一套"。
**照抄替换 = 把 Task 9 的理由删掉，而且没有任何用例会红**（这正是（一）那条病的另一面）。
裁定：按**合并**落地（保留 Task 9 那几句，把 `explain` 并进去），并把"每条子命令都要在
docstring 里露过脸 + 计数与注册表一致"写进上面那条用例——从这一条起，删掉一段 docstring
不再是无声的。

**（四）Step 3 那句"必须在这个 `try` 里：`close()` 之后 `statistics()` 会去碰已关闭的句柄"
——实测不成立。**

现象：把 `stats_view = database.statistics()` 整个挪到 `finally: database.close()` **之后**，
全量 **793 条一条都不红**。直接探针（三种状态都试过，逐字）：

```
analyze → close 之后 statistics()：fresh     （盘上有 stats.json，照样读得到）
delete  → close 之后 statistics()：stale     （三个计数照样比得出来）
从没 ANALYZE → close 之后 statistics()：missing（FileNotFoundError 被当成"没收集过"）
```

`StorageEngine.count()` 按路径读、`optimizer_stats.read(data_dir)` 也按路径读文件，两者都不
经过那个"已关闭的句柄"，所以关库之后再调用**行为逐字相同**——这条变异属于**结构性不可
观测**，不是用例写漏了（与 F18 那条 `_open_any` → `_open` 的结论同款，只是这次连状态都没变）。

裁定：**代码位置不动**（放在 `try` 里是对的，"这次打开要的东西一次取完"），但**注释必须说
实话**：`_cmd_info` 的 docstring 已改成"放同一个 `try` 里是纪律，不是这里会被测试守住的
边界（实测……）"。留一句假理由的代价是下一个人替它写一条恒真的用例，或者以为换个存储实现
就会炸。

**（五）计划那两条用例里的 `assert "analyze" in out` / `assert "存活 3" in out` 验的不是
"那一行"。** 它们只要输出**任何地方**出现那个词/数字就算数——`info` 的第一行就是库目录
路径，而路径来自 `tmp_path`（用例名会进路径，换个库名就能让第一句在"统计信息那一行什么
都没说"的情况下成立）。裁定：断言落到"以 `统计信息：` 开头的那一行"上（并要求**只有
一行**）；改完同一条用例多接住两个变异（只打印状态词、只在 fresh 时打印）。这一条与
F17（三）/F18（二）同源：**计划给的断言验的是"形状"，不是"那一格的值"。**

**（六）账。** 用例数 2 → **4**，全量 `789 passed, 1 deselected` → **`793 passed,
1 deselected`**（实测：789 + 4）。**17 条真变异**（外加 1 条刻意负对照）在**全量**上接住
**16/17**，唯一没接住的一条已**证明为结构性不可观测**（（四））；**计划原文那 2 条只接住
8/17**，其中"清单/措辞"这一半的 7 条里只接住 1 条（`analyze_missing_from_the_usage_hint`
——而那条红色来自 Task 10 留下的 `test_analyze_and_explain_are_listed_in_help_and_usage`，
不是 Task 12 自己的用例），其余 6 条全绿。逐条：

| 变异 | 计划原文那 2 条 | 补完 4 条 |
|---|---|---|
| `info_drops_the_statistics_line` | 红 2 | 红 3 |
| `info_prints_a_hardcoded_note` | 红 2 | 红 2 |
| `info_prints_only_the_state_word` | 红 2 | 红 2 |
| `stats_line_printed_to_stderr` | 红 2 | 红 3 |
| `info_ignores_staleness`（盘上有就当"已收集"） | 红 1 | 红 1 |
| `info_recollects_so_it_is_always_fresh` | 红 2 | 红 2 |
| `info_still_has_a_model_loaded_for_it`（info 的 `--embedding` 默认值改回 `hash`） | **红 0** | 红 1 |
| `statistics_fetched_after_close` | **红 0** | **红 0（结构性不可观测，见（四））** |
| `stats_line_printed_before_the_parameter_source` | **红 0** | 红 1 |
| `stats_line_only_printed_when_fresh` | 红 2 | 红 3 |
| `docstring_count_back_to_eleven` | **红 0** | 红 1 |
| `explain_documented_nowhere_in_the_docstring` | **红 0** | 红 1 |
| `analyze_and_explain_documented_nowhere_in_the_docstring` | **红 0** | 红 1 |
| `analyze_missing_from_the_usage_hint` | 红 1 | 红 2 |
| `epilog_untouched` | **红 0** | 红 1 |
| `epilog_first_paragraph_loses_analyze_and_explain` | **红 0** | 红 1 |
| `info_help_line_drops_the_statistics_mention` | **红 0** | 红 1 |
| 负对照：只加一行注释 | 红 0（预期） | 红 0（预期） |
| **合计（17 条真变异）** | **接住 8/17** | **接住 16/17（余下那条已证明不可观测）** |

两列都是实测：左列把 `tests/test_cli.py` 从 Task 12 那一节的节头之后整段换成**计划 Step 1
的两条（逐字）**再跑同一批变异（基线 `791 passed`），右列是补完 4 条之后的实测。另外记一笔
**变异自己写弱**的教训：`epilog_first_paragraph_loses_analyze_and_explain` 的第一版只摘了
"analyze / explain / events / …"那份清单，而**同一段的后半句仍写着**"（analyze 只读文档
字段，explain 的计划……）"——两个名字其实还在第一段里，于是"红 0"。重做成"整段退回 Task 12
之前"才红。**变异没红时，先怀疑变异本身打歪了**，别急着断言"用例接不住"。

**推论（对 Tasks 13–16）**：①"清单/计数/措辞"这类交付物**没有天然的判据**——它不像功能
那样一断就报错，所以每个还在改子命令或帮助文案的 Task 都要问一句"这条话说的是不是还是
真的"，Task 15 给 README 加那一节时同样适用（README 是这份清单的**第五处**，本 Task 的
用例管不到它：Task 15 的 Step 1 里写着"`info` 与 `query` 都会如实提示'已过期/未收集'"，
在 Task 12 之前那句话是**假的**）。②`--help` 里同一个词往往在 epilog 里也出现，断言要
**按行取**，全篇 `in` 等于什么都没验（本 Task 记过 `"统计信息"` 与 `"analyze"` 两例）。
③"计划给的注释里写的理由"也要实测一次：F19 记过"新增参数要问完整路径"，这一条记的是
"新增一行输出时，计划给的**位置理由**可能是编的"。

**（七）顺手记一条三处互相矛盾的说法**（本 Task 不改，交给 Task 15/16）：`query` 到底要不要
模型，同一个仓库里有三种说法。

* `src/sentidb/cli.py` 模块 docstring："`query`（P6）是唯一**看参数决定**的子命令：只给过滤
  条件（不给 `--event-id`）时它**完全不需要模型**，`--event-id` 要解析事件别名（需要事件树）
  才需要 `--embedding`"；
* 同一文件 `p_query` 自己的帮助："`--query` 查询文本（**要编码，需要 `--embedding`**）"，
  而 `--embedding` 默认 `hash`、`_cmd_query` 走 `_open(args)`（默认就把 hash 编码器装上）；
* `README.md` 第 117 行："**只有 `import`、`search` 与 `update --text` 需要 Embedding 模型**，
  其余子命令完全靠盘上已存的数据干活"——照这句，`query` 被划进"不需要"那一侧。

实测（打开已有库时**不给** embedding，再调 `query('地震')`）：

```
RuntimeError 需要 Embedding 模型：query 必须把文本编码成向量，打开库时请传入 embedding
```

——"只给过滤条件"这条路**照样要模型**（CLI 上默认用 hash）。裁定：**本 Task 不动它**。这三处
讲的是"哪条子命令需要模型"这份接口契约，改它要同时动 `README.md`（Task 15 的文件）与
docstring/epilog 的措辞，还要先裁定"模型"在这份契约里指什么（`bge` 这种要权重的，还是连
`hash` 也算——按 docstring 现在的分档写法，`import` 的默认值也是 hash，却被算作"需要
Embedding"）。Task 12 的清单收尾只保证"**12 条命令都在四处露过脸、计数一致**"，不改变任何
一条命令的档位归属。**推论（Task 15/16）**：Task 15 写 README 那一节时不要再抄"其余子命令
不需要模型"这个口径；要改就三处一次改齐，否则交付的仍是"文件之间互相矛盾"。

---

### F21 —— Task 13 有四处真问题：Step 1 的第一条用例对"默认值"没有判别力（F19（二）在 CLI 上量过的同一处病，Web 上又踩一次）、散文说"状态栏显示计划与理由"而 Step 3 的 JS 只显示了计划、Step 2 猜的失败现象与实测不符、以及"只给 nprobe"这条路上两层校验的分工没写清

**（一）`test_api_search_uses_the_automatic_plan_by_default` 对"默认值改对了没有"没有判别力。**

现象：这条用例断言 `body["backend"] == "brute"` 与 `body["plan"]["text"] == "post+brute"`，
而这两个值在**改造前后逐字相同**——演示规模（8 条 fixture）+ 没有统计信息时选择率按 1.0 估，
`auto` 与旧的 `brute` 选出的是同一条计划（F12/F16 记过的那条退化路径）。实测：把
`_choice_param(params, "backend", _BACKENDS, "auto")` 改回 `"brute"`（= Task 13 只做了一半），
**这一条照旧绿**。

这正是 F19（二）在 CLI 上量过的同一件事（`--backend` 的默认值在演示规模上不可观测），而且
**计划自己在同一步里就写着它无效的理由**：Step 1 的注释说"没有统计信息时 = 改造前的默认值"，
§"已知的取舍"第 11 条还写着"Web 的 `/api/search` 走的是 `query`，所以它自动"——要验的恰恰是
**不能靠结果验**的那一半。

裁定：那条用例**保留**（它钉的是"退化路径 = 旧默认值"这条向后兼容承诺，是真的，也要有人守），
但默认值那一半另找判据。按 F15 补一条
`test_the_web_default_is_chosen_by_the_cost_model_not_hardcoded`：让代价模型**说两次不同的话**
（模型甲"ivf 永远最便宜"⇒ 自动选出 `post+ivf(nlist=256, nprobe=1)`；模型乙"pre 永远最便宜"⇒
`pre+brute`），同一个假模型下再钉一次 `backend=brute`（显式开关必须仍把计划空间钉住）。三组结论
两两不同，任何写死的返回都过不了（实测：`default_backend_stays_brute` 这一条从**红 0** 变**红 1**）。

**（二）"响应里带上计划与理由，页面状态栏把它显示出来"是散文与代码互相矛盾——Step 3 的 JS 只读了计划，`plan_reason` 在页面上一个字都没读，而且没有任何用例会因此变红。**

现象：Task 13 的引言写着"响应里带上**计划与理由**，页面状态栏把它显示出来：设计文档 §7.2
第 2 问（"系统在哪些点上做了选择"）在演示页上也要看得见"，Step 1 那条用例的 docstring 也写着
"响应里必须带计划与理由（**页面要显示它**）"；而 Step 3 给的 JS 片段只有 `data.plan.text` /
`estimated_recall` / `estimated_ms`。同一份计划的"文件结构"表里写的又是"状态栏回显**计划**"
（与 JS 一致、与引言不一致）。CLI 那边是**两行**（`计划：…` / `理由：…`，`cli._cmd_query`），
Web 少了一半。

实测（把状态栏那一格整段退回旧文案、或只把理由那一格删掉）：原文 3 条**全绿**——`plan_reason`
只被"响应里有没有这个键"验过，"页面上看不看得见"没有人验。

裁定：**按引言与设计文档落地**——状态栏补一格 `"理由：" + data.plan_reason`（措辞与 CLI 的
`理由：` 逐字一致），并补一条**机械的 JS ↔ 响应契约检查**：从 `runSearch` 的函数体里把
`data.plan.*` / `data.*` 的读取点抠出来，要求 ① 页面必须读到 `plan` 与 `plan_reason`（少读一样
就红），② 读到的每个键在响应里都真的存在。后半句挡的是另一类真事故：JS 里写错一个键名
**不报错**，页面上只显示 `undefined`（变异 `status_bar_reads_a_wrong_key` 实测红 1）。
（Step 3 把原来那格"后端 X（Y 过滤）"换成计划，信息没有丢：`plan.text` 就是 `post+brute`
这种"模式 + 后端"，选中 ivf 时还带 `nlist`/`nprobe`——这一处按原文落地。）

**（三）Step 2 猜的失败现象与实测不符（计划自己要求"如实记录"）。**

实测（Step 1 那 3 条逐字抄进 `tests/test_web.py` 后跑 Step 2 给的那条命令）：

```
tests/test_web.py::test_api_search_uses_the_automatic_plan_by_default FAILED
>       assert body["plan"]["text"] == "post+brute"
E       KeyError: 'plan'
tests/test_web.py::test_api_search_accepts_nprobe_without_nlist FAILED
>       assert (body["plan"]["nlist"], body["plan"]["nprobe"]) == (256, 4)
E       KeyError: 'plan'
tests/test_web.py::test_api_search_still_reports_a_forced_plan FAILED
>       assert (body["plan"]["nlist"], body["plan"]["nprobe"]) == (4, 4)
E       KeyError: 'plan'
3 failed, 45 deselected in 1.11s
```

Step 2 猜第二条会"拿到 400"（nprobe > nlist），**实测不是**：改造前 `nlist` 默认填 256、
`nprobe=4` 不超过它，那条请求一路走到 `db.query` 并**成功返回**，红的原因与另外两条一样是
响应里还没有 `plan` 键。计划那句猜测的括号里自己就写了"请如实记录这一步实际看到的现象，
别照抄这句猜测"——照做了。

**（四）"只给 nprobe"这条路上两层校验的分工，计划一个字没写：Web 层只在**两个都给**时判 `nprobe > nlist`。**

Step 3 给的判断是 `if nprobe is not None and nlist is not None and nprobe > nlist`——也就是说
"只给 nprobe（不给 nlist）"时 Web 层**不判**，真正生效的 nlist 是规划器给的 256。这是**有意与
CLI 不同**的一处（`cli._check_query_args` 用 `DEFAULT_NLIST` 补上再判），理由必须写进代码注释，
否则下一个人会照 CLI "补齐"它。实测两条请求（真服务器）：`nprobe=999&nlist=8` 报的是 Web 层那句、
`nprobe=999`（不给 nlist）报的是 `cost._probe_grid` 那句，**都是 400 + 一句中文 + 无 traceback**；
两句话的模板逐字相同，只有数字不同。

顺带记一条**"256 是谁的"**：补的用例里有一条把门面层的默认值换成 64（`monkeypatch` 掉
`db.DEFAULT_NLIST`），要求"只给 nprobe"这条路**跟着 64 走**（`nprobe=200` → 400、`nprobe=64`
→ 计划 `nlist=64`）。这是 F17（四）那套办法的又一次应用：`nlist=None` 与在 Web 层填一个 `256`
在行为上逐字相同，**只有把规划器那份默认值换掉**才分得出"Web 层有没有自己抄一份 256"
（实测：没有这一步时，`nlist` 改回 `256` 这条变异在交付的 6 条上**红 0**；补完这条之后**红 1**）。

同时记一条**结构性不可观测**：把 Web 层那句 `nprobe > nlist` 整个短路掉（`if False:`），
**19 条变异里它红 0，且换任何用例都红不了**——理由是读代码能证明的：`cost._probe_grid` 在同一个
条件下抛同一句话（两处 f-string 逐字相同：`nprobe（X）不能大于 nlist（Y）：一共只有 Y 个桶可扫`），
而 HTTP 层把 `ValueError` 与 `RequestError` 都翻成 400 + `{"error": …}`，库又**已经开着**
（Web 是长驻服务，不存在"校验在开库之前"这个可观测差别）。保留它的理由不是"测得出"，而是
**请求层的参数错误就该在请求层判**（与 `_int_param` / `_choice_param` 同一套约定，
不依赖下层的异常兜底）。

**（五）账。** 用例数 3 → **7**（补 4 条：假模型判别式、"Web 不抄 nlist 默认值"、"页面默认值
原样提交 + JS↔响应键契约"、"Web 报的计划 == `explain` 报的计划"）；`tests/test_web.py` 收到
**52** 条，全量 `793 passed, 1 deselected` → **`800 passed, 1 deselected`**（实测：793 + 7）。
**19 条变异**（17 条真变异 + 2 条刻意负对照，脚本沿用 F10（四）那四条保护，结尾断言
`src/sentidb/web.py` 与 pristine **逐字节相同**——两次跑都是 `True`）在**全量**上接住 **16/17**
（唯一没接住的那条已证明不可观测，见（四））；**计划原文那 3 条只接住 6/17**，其中 11 条
完全接不住——"默认值"与"页面"这两半它一条都看不见。逐条：

| 变异 | 原文 3 条 | 交付 7 条 |
|---|---|---|
| `default_backend_stays_brute`（默认值改回 brute = 只做一半） | **红 0** | 红 1 |
| `auto_missing_from_the_backend_table`（`auto` 不在表里） | **红 0** | 红 1 |
| `nprobe_gets_a_default_again`（nprobe 默认 8） | **红 0** | 红 1 |
| `nlist_gets_the_planners_default_back`（nlist 默认 256） | **红 0** | 红 1（靠补的那条把门面层默认值换成 64） |
| `nlist_gets_a_wrong_default`（nlist 默认 128） | 红 1 | 红 3 |
| `nprobe_nlist_check_dropped`（Web 层那句校验短路） | 红 0 | **红 0（结构性不可观测，见（四））** |
| `nlist_nprobe_not_passed_through`（参数表改了、调用点没改 = F19 那条） | 红 2 | 红 4 |
| `backend_not_passed_through` | 红 2 | 红 4（全量 5） |
| `plan_dropped_from_the_payload` | 红 3 | 红 7 |
| `plan_reason_dropped_from_the_payload` | 红 1 | 红 4 |
| `plan_hardcoded_to_post_brute` | 红 2 | 红 6 |
| `plan_reason_replaced_by_a_constant` | **红 0** | 红 2 |
| `status_bar_drops_the_plan` | **红 0** | 红 1 |
| `status_bar_drops_the_reason` | **红 0** | 红 1 |
| `status_bar_reads_a_wrong_key`（JS 键名写错） | **红 0** | 红 1 |
| `page_select_default_goes_back_to_brute`（下拉框第一项退回 brute） | **红 0** | 红 1 |
| `page_nprobe_keeps_its_default_value`（输入框又带上 `value="8"`） | **红 0** | 红 1 |
| 负对照 ×2：只改 docstring / 只改一行注释 | 红 0（预期） | 红 0（预期） |
| **合计（17 条真变异）** | **接住 6/17** | **接住 16/17（余下那条已证明不可观测）** |

全量与"交付 7 条"两列只在 `backend_not_passed_through` 上差 1（多红的是既有的
`test_search_ivf_full_scan_matches_brute`）——也就是说**其余 30 多个用例里没有人顺手接住这些变异**，
交付的这 7 条是唯一防线。

**推论（对 Tasks 14–16）**：
① **Web 层的"默认值"和 CLI 的默认值一样，在演示规模上不可观测**（F19（二）在 Web 上重演）：
今后凡是在 Web 层改默认值/加旋钮，判据只能是"让模型说两次不同的话"，不能是"跑一遍看结果"。
② **"页面/报告上要显示 X"这类交付物必须有机械判据**：本 Task 的办法是"把页面 JS 读的键抠出来，
与真实响应逐键核对 + 断言它读到了该读的那几样"。只断"响应里有这个键"会漏掉"页面上根本没读它"
——Task 14 的 `reports/` 渲染与 Task 15 的 README 是同一类交付物。
③ **Step 2 那类"预期失败现象"是猜测**：照抄之前先跑一遍，实测是什么就记什么（计划自己已经这么
要求了）；这一次三条全红，但红的原因与猜的不是同一个。
④ **`nprobe=200`（只给 nprobe、不给 nlist）这一格要留着**：它是"Web 层没有自己抄一份 nlist
默认值"的唯一可观测判据，也是 Task 14 的对比实验里最容易被"顺手补个默认值"破坏的一格。

---

### F22 —— Task 14 有四处真问题：引子与 Step 3 要的两项核对（复核 `MASK_MS_PER_DOC`、核对 pre/post 的实测方向）**报告里一处都没有**、`--docs 0` 那句 `parser.error` 是**不可达代码**（照抄得到 `TypeError`）、`_synthesize` 不幂等（第二次跑出 24000 条而命令行写着 12000）、以及 F9 推论④ 交办给 Task 14 的 `random` 对照在原文里**一个 `distribution` 都没有**

**（一）引子与 Step 3 都要求复核 `MASK_MS_PER_DOC`、核对 pre/post 的实测方向，而 Step 1 的代码与 `_render` 一处都没做。**

现象：引子写着"脚本还要顺带复核 `MASK_MS_PER_DOC`——它是模型里最脆的一个常数（单点测量），
而这张表里有实测的 pre/post 延迟可以直接对照"；Step 3 的核对清单第 3 条是"**`pre` 与 `post`
的实测延迟差**是否与模型给的方向一致（高选择率时 pre 更快）"。而 Step 1 交付的 `_render` 只有 5
节（环境 / 三臂 / 固定策略 / 全量格 / JSON），第 5 节只存 `(延迟, 候选, 召回)`，**没有任何一节
把实测与模型估计并排**，也没有任何一处单独计时过"读一条文档"。照原文落地，那两条要求**在报告里
看不到任何痕迹**（数据在表里，但那个比较没有人做）。

裁定：**补三节（第 8/9/10 节）与两个直接探针**，把计划自己立的两条核对变成能被读到的表。
本 Task 交付版一个命令一次运行（30.6 秒）实测出来的**关键数字**：

| 项 | 实测（本 Task 交付版） | 模型 |
|---|---|---|
| 建一次全库掩码（`predicate_mask`，入参与 `_prefilter` 逐项相同），带谓词的三条用例 | 4.35 ~ 5.68 µs/文档（两个相位） | `MASK_MS_PER_DOC × n_live` = 28.800 ms |
| 同上，**没有文档级谓词**那一格 | **0.002 ~ 0.005 ms（一条文档都不读）** | 28.800 ms（照收） |
| `score_subset`（`pre` 的打分内核，12000 行） | 6.76 ~ 6.83 µs/向量 | 与下一行**同一个**常数 |
| `BruteForceIndex.search`（`post` 的打分内核，同一批向量） | 1.16 ~ 1.20 µs/向量 | `BRUTE_MS_PER_VEC` = 1.10 µs/向量 |
| 代价模型残差（实测 ÷ 模型），按计划族取中位 | `post+brute` **1.07×**、`post+ivf` **1.05×**、`pre+brute` **3.55×**、`pre+ivf` **3.05×** | — |

三条裁定级的读数：

* **Step 3 猜的嫌疑（`MASK_MS_PER_DOC`）不是主因**。`pre` 那一族被低估 3.1 ~ 3.6 倍，而多出来的
  钱不在读文档上：一条**没有谓词**的 `pre+brute` 掩码是免费的，实测仍比 `post+brute` 慢
  83.64 ms，而模型把这笔差记成 28.03 ms 并**全部**记在"读候选文档"上。零件表指出真正的钱在
  `normalize_rows`（单这一项 53.8 ~ 55.6 ms 量级）+ `read_all_vectors` + 花式索引 + float64
  matmul——这几笔在模型里**一笔都没有**。
* **Step 3 第 3 条问的那个方向实测不成立**："高选择率时 pre 更快"在这份库上**四条用例全是反的**
  （`pre+brute` 98 ~ 129 ms vs `post+brute` 14 ~ 44 ms）。原因就是上面那个缺失项。
* **一个常数管两条路站不住**：模型给 `pre` 与 `post` 发同一个 `BRUTE_MS_PER_VEC`，两条内核
  实测差 **5.7 ~ 5.8×**。

**（二）`--docs 0` 时那句 `parser.error` 是**不可达代码**，照抄得到的是一个 `TypeError` traceback。**

现象：Step 1 的 `main` 里这两句的顺序反了：

```python
data_dir = Path(args.data_dir) if args.docs == 0 else SYNTHETIC_DIR
if args.docs == 0 and args.data_dir is None:
    parser.error("--docs 0 时必须给 --data-dir")
```

`Path(None)` 先炸。实测（对 Step 1 的代码逐字实现后调用）：

```
A: TypeError expected str, bytes or os.PathLike object, not NoneType
```

那句中文报错**永远走不到**——用户看到的是一句英文 TypeError，而不是计划自己写好的
"--docs 0 时必须给 --data-dir"。裁定：两句互换（`parser.error` 挪到 `Path(...)` **之前**），
并在报告里记一笔；本 Task 交付版实测 `--docs 0`（不给 `--data-dir`）走的是 argparse 的
`error()`（退出码 2、中文那句）。

**（三）`_synthesize` **不幂等**：第二次跑 `--docs 12000` 得到 24000 条，而报告照样写着 `--docs 12000`。**

现象：`SentiDB(data_dir, ..., create=True)` 对**已有**库是"接着写"，不是"重建"。实测（40 条的
小库，同一份 `_synthesize` 调两次）：

```
B: after first synthesize n_live = 40
B: after second synthesize n_live = 80
```

这条直接打在 Task 14 自己的验收条件上（"脚本能从干净检出端到端跑"）：第二次跑出来的表描述的是一份
**与命令行不符**的库，而表里没有任何东西会露馅——`--docs 12000` 还在报告第一行，库却是 24000 条
（IVF 的桶、统计信息、召回曲线全都跟着变）。**而 Step 2 给的复跑方式（同一条命令再跑一次）正好
踩在这上面。**

裁定：加 `_prepare_synthetic`——合成前**删掉**同名库目录，但**只在该目录确实含 `meta.json`
（即确实是一个 SentiDB 库）时**；目录存在而不是库则报错退出（不静默删别人的东西）。再加一条
**合成自检**：`n_live != args.docs` 直接 `SystemExit`。理由：`data/` 是 `.gitignore` 里的脚本
产物、不是用户库；"同一条命令在任何一次运行上给出同一份数据"是这张表可复核的前提。

**（四）F9 推论④ 说"Task 14 要用 `random` 那一列做对照，只能显式传参"，而 Step 1 的代码里一个 `distribution` 都没有。**

现象：`grep -n distribution`（交付前的 `scripts/experiment_planner.py`）**零命中**；Step 1 只从
`cost` import 了 `DEFAULT_RECALL_TARGET`。F9 推论④ 明写这件事属于 Task 14（"Task 14 要用
`random` 那一列做对照，只能**显式传参**"）——交办到了，落地时不见了，而计划原文里没有任何判据会
发现它缺了。

裁定：补第 10 节——① 三条曲线的反事实（现状 / 强制 1 万那一行 / **显式
`distribution="random"`**），每一行的**计划是反事实算出来的、它落到的延迟与召回是实测值**；
② 把 F9（b）那句话本身量出来并写进报告：

```
直接调用 recall_at(0.015625, n_live=12000)          = 0.7320
先把 cost.RECALL_DISTRIBUTION 改成 "random" 再调用 = 0.7320   ← 逐位相同，改全局没用
显式传参 distribution="random"                      = 0.0520
```

实测还顺带否掉了 Step 3 的一个猜测方向：强制用 1 万那一行**不会**选更大的 nprobe，它会退到
`post+brute`（14.20 ~ 24.33 ms）与 `pre+brute`（100.95 ms），四条用例**全部更慢**——所以第 6 节
那 3.61 ~ 9.05× 的延迟损失**不是** `curve_for` 向上取整造成的。

**（五）顺带记一条本 Task 差点写进报告的错结论（自证伪）。** 第 9 节那个"掩码 µs/文档"探针第一版
只跑一次，量到 4.81 µs/文档，我一度要写成"`MASK_MS_PER_DOC` 偏低 2 倍"。把探针改成**两个相位**
（整轮查询之前 / 之后）之后才看清它有多不稳：**同一件事**（逐条读一遍 12000 条文档）在本次实施
的几次测量里落在 **39.8 ~ 71.6 ms** 这一档（≈ 3.3 ~ 6.0 µs/文档）——干净进程 39.8/40.0 ms，
带合成过 12000 条的脚本进程 58.5/65.4 与 63.9/59.8 ms，另一轮 67.2/71.6 ms；2.40 这个常数
正好落在这个区间的下端。裁定：两个相位并排写进报告，绝对 µs/文档 只当参考；能站住的只有
**同相位可比的比价**（模型 2.40 / 1.10 = **2.18** vs 实测 4.45 / 1.16 = **3.83**，方向一致：
模型把"读文档"相对"扫向量"定得太便宜，而 pre/post 的胜负正由这个比价决定）。记在这里是因为
它是教训 B/**D** 的另一种形态：**一个数只测了一次时，它看起来比实际更硬。**

**（六）账。** 本 Task **不新增测试**（计划明写，脚本的产物是实测报告而不是断言），全量
`800 passed, 1 deselected` → **`800 passed, 1 deselected`**（实测，与基线逐字相同）。脚本一次
运行 **30.6 秒**（脚本自记 `seconds=30.2`）、**全离线**（`hash` 桩 Embedding，不加载任何模型
权重、不联网）；`reports/p8_optimizer_experiments.md` 由脚本渲染，13 节、**12 张表** + 1 个可
`json.loads` 的原始数据块。

本次运行的 stdout 逐字（Step 2 的"Expected"在**用时**上比计划估的 1~3 分钟快，在**判据**上
多出一条 Step 1 没打印的判据②）：

```
[planner] 合成 12000 条到 data\p8_planner（seed=0）…
[planner] 库：12000 条 / 3 个来源；查询串取第 4000 条文档；20 个候选计划 × 4 个用例 × 5 次重复
[planner] 直接探针（相位 1/2：整轮测量之前）…
[planner] 不过滤: 自动=post+ivf(nlist=256, nprobe=64) 6.55 ms 召回 1.000 | 穷举最优=post+ivf(nlist=256, nprobe=4) 1.05 ms 召回 1.000 | 比值 6.23 | PASS（召回）；判据②FAIL（延迟 ≤ ×1.5）
[planner] source = 'zhihu'（宽松）: 自动=post+ivf(nlist=256, nprobe=64) 6.68 ms 召回 1.000 | 穷举最优=post+ivf(nlist=256, nprobe=4) 1.04 ms 召回 1.000 | 比值 6.40 | PASS（召回）；判据②FAIL（延迟 ≤ ×1.5）
[planner] zhihu + timestamp ≥ 中位（中等）: 自动=post+ivf(nlist=256, nprobe=64) 6.42 ms 召回 1.000 | 穷举最优=post+ivf(nlist=256, nprobe=8) 1.78 ms 召回 0.900 | 比值 3.61 | PASS（召回）；判据②FAIL（延迟 ≤ ×1.5）
[planner] timestamp < 十分位（高选择率）: 自动=pre+ivf(nlist=256, nprobe=64) 46.94 ms 召回 1.000 | 穷举最优=post+ivf(nlist=256, nprobe=16) 5.19 ms 召回 0.900 | 比值 9.05 | PASS（召回）；判据②FAIL（延迟 ≤ ×1.5）
[planner] 直接探针（相位 2/2：整轮测量之后）…
[planner] 判据② 不过滤：FAIL（6.23 > 1.5）
[planner] 判据② source = 'zhihu'（宽松）：FAIL（6.40 > 1.5）
[planner] 判据② zhihu + timestamp ≥ 中位（中等）：FAIL（3.61 > 1.5）
[planner] 判据② timestamp < 十分位（高选择率）：FAIL（9.05 > 1.5）
[planner] 报告已写入 reports\p8_optimizer_experiments.md
```

**判据①（召回）四条全 PASS、退出码 0；判据②（延迟 ≤ 达标里最快者 × 1.5）四条全 FAIL，
比值 3.61 ~ 9.05。** Step 3 对这种情况的要求是"把数字记下来，写进 `## 实施中发现的问题`"
——记在这里，并且**不动判据、不动召回真值、不改 `src/`**（本 Task 一个 `src/` 文件都没改）。
报告第 6 节给出四条用例**同一条**机制：模型对 IVF 召回的估计整体偏低（`nprobe=4/8/16` 估
0.732 / 0.791 / 0.850，实测全是 1.000），把实测能达标的计划判成不达标，规划器于是退到
`nprobe=64`；而这条偏差**既不是网格太粗**（穷举臂的最优解 4/8/8/16 全在 `IVF_PROBE_GRID`
里）、**也不是 `curve_for` 向上取整**（见（四））造成的，是**跨库迁移**：P5 的簇状曲线比这份
合成库悲观——而这份合成库比 P5 的簇状生成器更容易（近重复 1 条、top-10 余弦均值 0.7985 vs
随机点对 0.2616），这一点在报告第 2 节量出来并写进了结论的边界。

**推论（对 Tasks 15/16）**：
① README 若引用"高选择率时 `pre` 更快"，**必须限定条件**——本实验四条用例全是 `post` 更快，
且模型系统性低估 `pre`（族中位 3.05 ~ 3.55×）；
② **报告类交付物的验收判据应当是"数字与模型估计并排"**，不是"有一张表"：本 Task 两条计划要求
（复核常数、核对 pre/post 方向）在原文那张表里**一条都读不出来**；
③ 凡是"脚本自己建库"的实验，都要先问一句 **"第二次跑会怎样"**（（三））；凡是量一个**常数**的
探针，都要问一句 **"它会不会随机器状态漂移"**（（五））——两次都少问一次，结论就会写反。

---

### F23 —— Task 16 的验收测试**验的是"两边一致"，而"两边一致"是结构决定的**：实现根本不在选计划，它照样绿

**现象**：Step 1 的端到端验收测试核心断言是

```python
explained = _plan_text(out)              # 从 explain 的输出里取"选择：xxx"
assert f"计划：{explained}" in out        # query 说的必须与它一致
```

这条**在实现完全不选计划时也会通过**。`explain` 与 `query` 共用同一个 `_resolve_plan`
（这正是 Task 7 刻意造的结构），所以把选择换成"永远返回枚举里的第一条"（`post+brute`），
**两边会一起变成那个常数**，一致性断言照样全绿。实测：注入该变异后这条用例 **PASSED**。

**为什么会这样**：这条用例里 `explained` 是**运行时读出来的**，不是钉死的常量。
"两边相等"在这里表达的是*内部一致性*，而内部一致性由共用解析保证，与"选得对不对"
无关。**这与 F15 是同一个病**（"换一次假模型"接不住写死的实现），只是这次连"假模型"
都不需要——共用的结构自己就把两边拉到一起了。

**裁定**：把 `explained` 从"读出来的值"改成"钉死的期望值"。这条链挑的用例，
选择率 1/3 把 `post` 的估计召回压到 `0.333 < 0.90`，自动选**必然**是 `pre+brute`——
于是断言改成 `assert explained == "pre+brute"`。注入同一个变异后：**FAILED**（已复验）。

**一个附带的方法论坑（值得记）**：我第一次选的变异是"把 `query` 里
`backend, filter_mode = plan.backend, plan.filter_mode` 硬写成 `'brute', 'post'`"，
结果测试**依然绿**——因为 CLI 打印的 `计划：` 那一行取自 `result["plan"]`（真实的
`choice.plan`），而那个变异只改了**执行**用的局部变量，**没改报告出来的计划**。
也就是说：
> **"报告的计划"与"执行的计划"是两条独立的路，验"EXPLAIN 说的 == query 做的"
> 必须挑一个能同时打到这两者的变异**（改解析器的返回值），只改执行侧打不到报告侧。

**推论（对线 3 与以后所有计划）**：
1. 凡是断言"A 与 B 一致"的用例，先问一句 **"它们为什么会一致？如果这个原因与我想验的
   性质无关，这条断言就没有判别力"**。共用实现带来的"一致"是**同义反复**，不是证据。
2. 端到端验收用例（Step 1 那种）**必须至少钉住一个具体结果值**，不能整条都由
   "读出来的值"互相印证。验收用例是交付前的最后一道闸门，它自己同义反复等于没有闸门。
3. 挑变异时先确认 **"这个变异会不会改到断言真正读的那个东西"**——（上面的附带坑）。

---

### F24 —— p8 报告量到的"`pre` 与 `post` 同价"是模型的缺陷，而报告 §11/§12 把它写成了"结论"；重标定后残差与比值都变了（含两个新常数的出处与不确定度）

**现象（三条，都能逐格复核）**：

1. **模型把两条不同的打分内核当成同一条**。`pre` 走 `query.score_subset`
   （`read_all_vectors` → 花式索引 → `normalize_rows` → float64 matmul），`post` 走
   `BruteForceIndex.search`（float32 预归一化矩阵上点积 + lexsort）。p8 报告 §9 的直接探针
   量到两条内核 **5.68× / 5.82×**（第一版报告；四个相位合起来 4.38× ~ 6.51×），
   而 `cost.estimate` 给两条路发的是同一个 `BRUTE_MS_PER_VEC`，并且 `pre` 那次
   `read_all_vectors`（16.156 / 13.254 ms / 12000 条）在模型里**一笔都没有**。
   后果是 §8 的按族汇总：`pre+brute` 延迟倍率中位 **3.55×**（范围 2.35× ~ 3.89×）、
   `pre+ivf` **3.05×**（最高 5.00×）。
2. **报告的 §11 第 5 条与 §12 把这条缺陷写成了"模型的机制说明"**，读起来像
   "模型已经知道这件事"。原文："第 9 节给出机制：模型给 `pre` 与 `post` 发的是同一个
   per-vector 常数，而两条内核实测差 5.7×"——它描述的是**缺陷**，不是模型的性质；
   而 §11 第 4 条"自动选赢不过一个写死的策略"在高选择率那一格也**正是**这个缺陷造成的
   （模型把 `pre+ivf@64` 估成 12.87 ms，实测 46.94 ms，于是选了它）。
3. **报告的比值不可复现到两位有效数字**。同一条命令（`--docs 12000 --repeats 5`）
   连跑四次的自动选几何平均是 **6.01 / 5.53 / 4.85 / 5.33 / 5.13**，逐条最坏的一格
   （`不过滤`）在 5.14 ~ 8.69 之间跳。机制是"穷举最优"那一格本身只有 0.63 ~ 1.27 ms，
   落在 §3 末尾量到的噪声底（相对极差中位 26%、最大 92%）里。

**实测数字（重标定前后，同一条命令）**：

| 量 | 重标定前 | 重标定后 |
|---|---|---|
| 自动选几何平均（相对穷举最优） | 6.01× | 5.13×（四次 4.85 ~ 5.53） |
| 固定 `post+ivf@64` 几何平均 | 5.01× | 5.08×（四次 4.32 ~ 5.58） |
| 自动选落的计划 | 3 条 `post+ivf@64` + 1 条 `pre+ivf@64` | **四条全是 `post+ivf@64`** |
| §8 `pre+brute` 延迟倍率中位 | 3.55×（2.35× ~ 3.89×） | 1.45×（0.61× ~ 1.58×） |
| §8 `pre+ivf` 延迟倍率中位 | 3.05×（0.90× ~ 5.00×） | 0.22×（0.03× ~ 1.13×） |
| 模型对 `pre+ivf@64`（高选择率格） | 12.87 ms（实测 46.94） | 47.98 ms（实测 40.29 ~ 46.94） |

**裁定**：改的是常数，不是判据（"已知的取舍"第 2 条的原话）。新增两个常数
`PRE_SCAN_MS_PER_DOC = 1.36e-3`（ms/文档）与 `PRE_MS_PER_VEC = 6.80e-3`（ms/向量），
出处都是 p8 §9 的直接探针；`estimate` 的 `pre` 两支各收这两笔。
`MASK_MS_PER_DOC` 与召回曲线**没有动**——前者按 §12 的告诫不足以据此改标定，
后者需要"在本项目真实数据上按规模测一遍 recall↔nprobe"才能改，本次没有那种数据。

**推论（对"实验 → 系统"这条闭环的四条）**：

1. **"模型低估 pre"这条缺陷被修掉之后，四条用例的损失机制只剩一条**：模型对 IVF 召回的
   估计偏低（§6 四条用例的最优计划都被 0.732 / 0.791 / 0.850 < 0.90 挡在门外）。
   重标定**没有**改变任何一个召回估计，所以几何平均的改善（6.01 → 5.13）全部来自
   "不再选 `pre+ivf`"，而剩下的 3.77× ~ 7.14× 一条都归召回曲线。
   **这就是机制 2 的量化边界**：在拿到同规模的召回测量之前，规划器最好的表现就是
   "与写死的 `post+ivf@64` 打平"（本次实测：自动选与固定策略在四条用例上落到**同一条计划**，
   两行之间的差 5.13× 对 5.08× 全部是同一格两次独立测量的抖动）。
2. **要定下机制 2，需要的新测量是**：用**本项目自己的**数据（不是 p8 的合成库）在
   `n_live ∈ {1 万, 5 万, 10 万}` 上各测一遍 `recall@10 ↔ nprobe`（nlist=256，
   nprobe ∈ {1,4,16,64,256}），再决定是"把 p8 那一档的实测点补进 `P5_RECALL_CURVE`"
   还是"承认跨库迁移不可用、把曲线换成按目标库现场标定"。**在那之前不许拿 p8 的合成库
   去改曲线**——§12 第一条明说那份库比 P5 的簇状数据更容易，拿它调曲线就是拟合一份
   合成数据。
3. **新常数的出处与不确定度要一起记**：`PRE_MS_PER_VEC` 的探针稳（四个相位
   81.1 ~ 87.4 ms，±4%），`PRE_SCAN_MS_PER_DOC` 的探针**不稳**（11.1 ~ 16.2 ms，±19%，
   两次重跑都比上一次低），所以前者的相对不确定度约 ±10%、后者约 ±30%。
   测试里的带按这个写（`tests/test_optimizer_cost.py` 的三条新用例），
   并且**不要求** `PRE_SCAN_MS_PER_DOC` 落在本次实测极值之内（它按设计取偏保守的上端）。
4. **`pre+brute` 在"没有文档级谓词"那一格上被模型高估 29% ~ 65%**（模型 112.75 ~ 126.72 ms
   对实测 73.4 ~ 98.49 ms）：那一格的掩码走 `doc_mask(QueryFilters())` 的快路、
   一条文档都不读，而模型照样按 `MASK_MS_PER_DOC × n_live` 收 28.8 ms。
   **本次不修**：要修它得把"有没有文档级谓词"这一维带进 `estimate`，而
   `MASK_MS_PER_DOC` 在**带谓词**时又低估 1.8 ~ 2.4 倍（§9 第 2 条）——两个方向要一起解决，
   那是同一次新测量（"快路 vs 逐条读"分相位的掩码探针）的活，记在这里留给线 3。

---

## 文件结构

**新增**

| 文件 | 职责 |
|---|---|
| `src/sentidb/optimizer/__init__.py` | 优化器包的说明与依赖方向（`stats` → `cost` → `plan` 单向）。**只有 docstring，不做 re-export**——调用点一律写 `optimizer_cost.estimate(...)`，让"这是谁的函数"在代码里看得见 |
| `src/sentidb/optimizer/stats.py` | 统计信息：`Statistics` 值对象（库级计数 + 来源分布 + 时间直方图）、`collect`、`stats.json` 读写、新鲜度判定 `StatsView`、谓词选择率估计 `estimate_selectivity` |
| `src/sentidb/optimizer/cost.py` | 代价模型：P5 标定出来的常数与召回曲线表、`Plan`、`estimate`（一个计划 → `(ms, 召回, 轮数)`）、`candidates`（枚举计划空间） |
| `src/sentidb/optimizer/plan.py` | 计划选择：`Choice`、`choose`（按召回目标划一条线，达标的那半边里挑最快的，并给出可核对的中文理由） |
| `tests/test_optimizer_stats.py` | 统计收集/落盘/新鲜度/选择率的单元与集成测试 |
| `tests/test_optimizer_cost.py` | 标定一致性（对着 P5 报告重算）+ 代价估计的单元测试 |
| `tests/test_optimizer_plan.py` | 计划选择的单元测试（含"理由里的数字必须来自模型"） |
| `scripts/experiment_planner.py` | 自动选 vs 穷举最优 vs 固定策略的对比实验（自建库、实测延迟、算召回，渲染报告） |
| `reports/p8_optimizer_experiments.md` | 上面那次运行的产物（真实数字，与 P5 报告同一套写法） |

**修改**

| 文件 | 改什么 |
|---|---|
| `src/sentidb/storage/engine.py` | 加一个 `data_dir` 属性（统计要落在库目录里，而"这个目录是谁"只有存储层知道） |
| `src/sentidb/db.py` | `DEFAULT_NLIST` / `DEFAULT_NPROBE` / `QUERY_BACKENDS` / `QUERY_FILTER_MODES` 常量；`analyze()`；`statistics()`；`explain()`；`_resolve_plan()` / `_selectivity_of()` / `_event_fraction()` / `_normalize_query()` / `_statistics_summary()`；`_invalidate_index()` 顺带作废统计缓存；`query()` 的默认值改 `auto` 并在结果里带 `plan` / `plan_reason` / `statistics` |
| `src/sentidb/cli.py` | 新增 `analyze` / `explain` 两个子命令；`query` 的三个执行开关降级为调试开关（默认 `auto`）+ `--recall-target` + 计划回显；`info` 报告统计状态；模块 docstring 与用法清单更新 |
| `src/sentidb/web.py` | `/api/search` 的 `backend` 默认 `auto`（下拉框加一项）、`nlist`/`nprobe` 留空即交给规划器、响应带 `plan`、状态栏回显计划 |
| `README.md` | 新增"统计信息、代价模型与 EXPLAIN"一节；快速开始补 `analyze` / `explain` |
| `tests/test_storage_engine.py` | 加 `data_dir` 的用例 |
| `tests/test_db.py` | `analyze` / `statistics` / `explain` / 自动计划的用例 |
| `tests/test_query.py` | 结果字典的键集断言更新；自动计划相关的用例 |
| `tests/test_cli.py` | `analyze` / `explain` / `query` 开关降级的用例；受影响的既有断言就地改写 |
| `tests/test_web.py` | `/api/search` 自动计划与 `plan` 字段的用例 |

---

## Task 1: `stats.json` —— 统计信息的收集与落盘

**为什么先做这个**：后面每一层（选择率 → 代价 → 计划 → EXPLAIN）都以"有一份可信的统计"为前提，而"可信"的第一层含义是**口径自洽**：来源计数、时间直方图、存活数三者必须对得上。所以这个 Task 的代码里有一条硬不变量（`Statistics.__post_init__`），坏文件在读进来的时候就炸，而不是让规划器拿着一张假直方图去选计划。

**Files:**
- Create: `src/sentidb/optimizer/__init__.py`
- Create: `src/sentidb/optimizer/stats.py`
- Test: `tests/test_optimizer_stats.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_optimizer_stats.py`：

```python
"""统计信息：收集（`collect`）、落盘（`stats.json`）、新鲜度判定、谓词选择率估计。

这一层最怕的不是算错，而是**悄悄算错**：一张读不懂或过期的直方图不会让任何查询失败，
只会让规划器选出一个说不清理由的计划。所以下面的用例对着两件事：

1. **口径必须自洽**：来源计数、时间直方图、存活数三者对不上时，`Statistics` 直接拒绝构造
   （`n_docs = n_live + n_deleted`、`Σ 来源 = n_live`、`Σ 直方图 = n_live`、`edges = bins + 1`）。
2. **坏文件必须当场报错**：缺字段、版本不对、计数对不上的 `stats.json` 一律 `ValueError`，
   由上层当作"没有统计信息"处理，而不是缺省补 0 补成一张假直方图。

时间戳一律用 epoch 字面量（不写 ISO）：这一层不做日期解析，写 ISO 只会让测试与实现的
日期逻辑互相"印证"。Embedding 用 conftest 的 `KeywordEmbedding`（确定性、离线）。
"""

from __future__ import annotations

import json

import pytest

from sentidb.db import SentiDB
from sentidb.optimizer import stats as optimizer_stats

BASE_TS = 1700000000.0


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "db"


@pytest.fixture
def loaded(data_dir, keyword_embedding):
    """4 条文档（2 weibo / 1 zhihu / 1 bilibili），时间戳 0/10/20/30，无墓碑。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS + 0, sweep_every=0)
        db.add("地震B", "weibo", BASE_TS + 10, sweep_every=0)
        db.add("球赛A", "zhihu", BASE_TS + 20, sweep_every=0)
        db.add("台风A", "bilibili", BASE_TS + 30, sweep_every=0)
    return data_dir


def test_collect_counts_sources_live_and_tombstones(loaded, keyword_embedding):
    """三个口径必须一次算清：物理行、存活、墓碑；来源计数只数**存活**的。"""
    with SentiDB(loaded, keyword_embedding) as db:
        db.delete(1)
        stats = optimizer_stats.collect(db.storage)

    assert (stats.n_docs, stats.n_live, stats.n_deleted) == (4, 3, 1)
    assert stats.sources == {"weibo": 1, "zhihu": 1, "bilibili": 1}
    assert stats.source_count("weibo") == 1
    assert stats.source_count("nosuch") == 0          # 没见过的来源是 0 条，不是 None
    assert stats.bins == optimizer_stats.HISTOGRAM_BINS
    assert sum(stats.time_counts) == stats.n_live
    assert len(stats.time_edges) == stats.bins + 1


def test_collect_buckets_timestamps_by_value_not_by_insert_order(loaded, keyword_embedding):
    """直方图按**时间值**分桶：跨度为 [BASE_TS, BASE_TS+30]，四个点各占一个桶。"""
    with SentiDB(loaded, keyword_embedding) as db:
        stats = optimizer_stats.collect(db.storage)

    assert stats.time_edges[0] == pytest.approx(BASE_TS)
    assert stats.time_edges[-1] == pytest.approx(BASE_TS + 30)
    assert sum(stats.time_counts) == 4
    assert stats.time_counts[0] == 1                  # 最早那条落在第一个桶
    assert stats.time_counts[-1] == 1                 # 最晚那条落在最后一个桶（上界归末桶）
    assert stats.time_fraction(BASE_TS, BASE_TS + 30) == pytest.approx(1.0)
    assert stats.time_fraction(BASE_TS - 100, BASE_TS - 50) == 0.0


def test_collect_on_an_empty_database_is_all_zero(data_dir, keyword_embedding):
    """空库是合法状态：所有计数为 0、直方图仍然有合法的形状（不能是空元组）。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        stats = optimizer_stats.collect(db.storage)

    assert (stats.n_docs, stats.n_live, stats.n_deleted) == (0, 0, 0)
    assert stats.sources == {}
    assert stats.bins == optimizer_stats.HISTOGRAM_BINS
    assert set(stats.time_counts) == {0}
    assert stats.time_fraction(0.0, 1.0) == 0.0


def test_collect_on_identical_timestamps_still_produces_a_usable_histogram(
        data_dir, keyword_embedding):
    """所有时间戳相同（跨度退化为 0）时，上下界各撑开 1 秒：桶宽为 0 会让摊分除零。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        for i in range(3):
            db.add(f"地震{i}", "weibo", BASE_TS, sweep_every=0)
        stats = optimizer_stats.collect(db.storage)

    assert stats.time_counts[-1] == 3                 # 上界那条归末桶
    assert stats.time_edges[-1] > stats.time_edges[0]
    assert stats.time_fraction(BASE_TS - 0.5, BASE_TS + 0.5) == pytest.approx(1.0)


def test_stats_json_round_trips(loaded, keyword_embedding, tmp_path):
    """写出去再读回来，内容必须逐字段相同（含直方图与来源表）。"""
    with SentiDB(loaded, keyword_embedding) as db:
        stats = optimizer_stats.collect(db.storage)

    path = optimizer_stats.write(tmp_path, stats)
    assert path.name == optimizer_stats.STATS_NAME
    again = optimizer_stats.read(tmp_path)
    assert optimizer_stats.to_json(again) == optimizer_stats.to_json(stats)


def test_reading_a_missing_stats_file_raises_file_not_found(tmp_path):
    """没跑过 ANALYZE 与"文件坏了"必须是两种信号，前者是 FileNotFoundError。"""
    with pytest.raises(FileNotFoundError, match=optimizer_stats.STATS_NAME):
        optimizer_stats.read(tmp_path)


def test_a_corrupt_stats_file_is_rejected_loudly(tmp_path):
    """坏文件一律 ValueError：版本不对、JSON 坏、计数对不上，三种都算。"""
    path = tmp_path / optimizer_stats.STATS_NAME

    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        optimizer_stats.read(tmp_path)

    path.write_text(json.dumps({"format_version": 999}), encoding="utf-8")
    with pytest.raises(ValueError, match="format_version"):
        optimizer_stats.read(tmp_path)


def test_a_histogram_that_disagrees_with_n_live_is_rejected():
    """直方图之和与存活数对不上 = 这份统计自相矛盾，构造期就拒绝。"""
    with pytest.raises(ValueError, match="直方图"):
        optimizer_stats.Statistics(
            n_docs=3, n_live=3, n_deleted=0, sources={"weibo": 3},
            time_edges=(0.0, 1.0, 2.0), time_counts=(1, 1), analyzed_at="x", seconds=0.0)

    with pytest.raises(ValueError, match="来源"):
        optimizer_stats.Statistics(
            n_docs=3, n_live=3, n_deleted=0, sources={"weibo": 1},
            time_edges=(0.0, 1.0, 2.0), time_counts=(1, 2), analyzed_at="x", seconds=0.0)

    with pytest.raises(ValueError, match="n_docs"):
        optimizer_stats.Statistics(
            n_docs=9, n_live=3, n_deleted=0, sources={"weibo": 3},
            time_edges=(0.0, 1.0, 2.0), time_counts=(1, 2), analyzed_at="x", seconds=0.0)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_optimizer_stats.py`

Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.optimizer'`

- [ ] **Step 3: 建包并实现 `stats.py`**

创建 `src/sentidb/optimizer/__init__.py`：

```python
"""优化器（线 2）：统计信息 → 代价模型 → 计划选择 → `EXPLAIN`。

一包三个模块，各自只负责一件事，依赖方向是**单向**的：

    stats.py   统计信息（ANALYZE 收集什么、存在哪、什么时候算过期、选择率怎么估）
       ↓
    cost.py    代价模型（P5 标定出来的常数与召回曲线；把一个计划换算成 (ms, 召回)）
       ↓
    plan.py    计划选择（按召回目标划一条线，在达标的那半边里挑最快的，并给出理由）

这一包**刻意不认识** `SentiDB`、`StorageEngine` 与执行路径：它只吃"存活条数 + 选择率 + k"
这样的标量，吐出一个计划。好处有两个——它在测试里可以被单独验（几乎全是纯函数），
而门面层要做的只剩"把库的状态喂进来、照着选出来的计划执行"，于是 `EXPLAIN` 与真正的执行
不可能各说各的（设计文档 §8 风险 3）。

这里不做 re-export：调用点一律写 `optimizer_cost.estimate(...)` 这样的全名，
让"这个数是谁算的"在代码里一眼可见。
"""
```

创建 `src/sentidb/optimizer/stats.py`：

```python
"""库级统计信息（`stats.json`）：`ANALYZE` 收集什么、存在哪、什么时候算过期。

**为什么单独一个文件、不塞进 `meta.json`**：两者的变化频率与写入语义都不同。`meta.json`
是"这个库是什么"（维度、模型、事件参数），创建时写一次、极少变化，人也能读、`git diff`
看得出变化；统计信息是"这个库现在长什么样"，每次 `ANALYZE` 整份重写，而且主要是一张直方图
加一张来源表（几十个数字）。`storage/catalog.py` 的模块文档已经写明 meta 的定位是
"库级、**极少变化**的信息"——统计信息两条都不满足。更硬的一条理由：`write_meta` /
`ensure_meta` 的规则是"创建时写入、打开时不覆盖"，而统计信息恰恰要反复覆盖，两者的写入
语义相反。

**为什么统计信息不参与崩溃恢复**：它可以从 `docs.jsonl` 重算（`collect` 只读文档，
**一个向量都不读**）。丢了、旧了、读不懂了，最坏的后果都只是"规划器的输入变差"，
不会让查询给出错的答案——与事件树、向量索引同性质（spec 13.4 的派生结构原则）。
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

STATS_NAME = "stats.json"
STATS_FORMAT_VERSION = 1

# 时间直方图的桶数：16 桶在"千条级、跨几天"的数据上既能看出分布的峰，又不会多到每个桶里
# 只剩一两条（那样的直方图对选择率估计毫无帮助）。这是一个**建模选择**，不是测出来的数字。
HISTOGRAM_BINS = 16


def _as_int(value, name: str) -> int:
    """JSON 里的整数：bool 也拦下（它是 int 的子类，`True` 会悄悄变成 1）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{STATS_NAME} 的 {name} 必须是整数，收到 {value!r}")
    return int(value)


@dataclass(frozen=True)
class Statistics:
    """一次 `ANALYZE` 的结果：库级计数 + 来源分布 + 时间直方图。

    `n_docs` / `n_live` / `n_deleted` 三个计数同时是这份统计的**快照指纹**：重新打开库时
    拿它们与当前盘上的计数一比，就知道它是不是过期了（见 `StatsView.of`）。三者必须一起存
    ——只存 `n_live` 的话，"删了 10 条又加了 10 条"会被误判成没过期。

    构造期就校验四条不变量（见 `__post_init__`）：这份对象要么自洽，要么根本不该存在。
    一张自相矛盾的直方图不会让任何查询失败，只会让规划器选出一个理由说不通的计划。
    """

    n_docs: int
    n_live: int
    n_deleted: int
    sources: dict = field(default_factory=dict)     # 来源 → 存活条数
    time_edges: tuple = ()                          # 长度 = bins + 1
    time_counts: tuple = ()                         # 长度 = bins
    analyzed_at: str = ""                           # 带时区的 ISO 8601
    seconds: float = 0.0                            # 收集耗时（如实记录，不参与判断）

    def __post_init__(self) -> None:
        if self.n_docs != self.n_live + self.n_deleted:
            raise ValueError(
                f"统计信息自相矛盾：n_docs({self.n_docs}) != n_live({self.n_live}) "
                f"+ n_deleted({self.n_deleted})")
        if len(self.time_edges) != len(self.time_counts) + 1:
            raise ValueError(
                f"时间直方图自相矛盾：edges 有 {len(self.time_edges)} 个、"
                f"counts 有 {len(self.time_counts)} 个（edges 必须比 counts 多一个）")
        if sum(self.time_counts) != self.n_live:
            raise ValueError(
                f"时间直方图与存活数对不上：直方图合计 {sum(self.time_counts)}，"
                f"n_live {self.n_live}")
        if sum(self.sources.values()) != self.n_live:
            raise ValueError(
                f"来源计数与存活数对不上：来源合计 {sum(self.sources.values())}，"
                f"n_live {self.n_live}")
        # 只读约定：把传进来的 dict / 序列复制一份，调用方之后改它不会影响这份统计
        object.__setattr__(self, "sources", {str(k): int(v) for k, v in self.sources.items()})
        object.__setattr__(self, "time_edges", tuple(float(e) for e in self.time_edges))
        object.__setattr__(self, "time_counts", tuple(int(c) for c in self.time_counts))

    @property
    def bins(self) -> int:
        return len(self.time_counts)

    def source_count(self, source: str) -> int:
        """该来源的存活条数（没见过的来源返回 0——它的语义就是"零条"，不是"未知"）。"""
        return int(self.sources.get(str(source), 0))

    def time_fraction(self, lo: float, hi: float) -> float:
        """存活文档里时间戳落在 `[lo, hi)` 的比例（按桶**线性摊分**）。

        整桶落在窗口内就整桶计入；被窗口切开的桶按"该桶时间跨度里被覆盖的比例"摊分。
        这是直方图选择率估计的标准做法，精度受桶宽限制：**边界那两条最多差一个桶宽**。
        窗口完全落在直方图范围之外时返回 0 或 1，不报错——"这个谓词筛不到东西"是一个
        合法的估计结果。
        """
        if self.n_live <= 0 or not self.time_counts:
            return 0.0
        total = 0.0
        for index, count in enumerate(self.time_counts):
            if count == 0:
                continue
            bin_lo, bin_hi = self.time_edges[index], self.time_edges[index + 1]
            width = bin_hi - bin_lo
            if width <= 0.0:
                overlap = 1.0 if bin_lo >= lo and bin_lo < hi else 0.0
            else:
                covered = min(bin_hi, hi) - max(bin_lo, lo)
                overlap = 0.0 if covered <= 0.0 else min(1.0, covered / width)
            total += count * overlap
        return min(1.0, max(0.0, total / self.n_live))


def _histogram(stamps: list, *, bins: int = HISTOGRAM_BINS) -> tuple:
    """等宽直方图：返回 `(edges, counts)`，`edges` 长度 = `bins + 1`。

    时间范围退化（一条文档、或所有时间戳相同）时把上下界各撑开 1 秒：只给一个点的话桶宽
    为 0，后面按桶摊分的估算会除零——那种错会在很远的地方以"除零"的面目出现。
    恰好等于上界的那条归**最后一个桶**（否则它会被算到 bins 号桶外面去）。
    """
    if not stamps:
        return tuple([0.0] * (bins + 1)), tuple([0] * bins)
    lo, hi = min(stamps), max(stamps)
    if hi <= lo:
        lo, hi = lo - 1.0, hi + 1.0
    width = (hi - lo) / bins
    edges = [lo + width * index for index in range(bins + 1)]
    counts = [0] * bins
    for stamp in stamps:
        index = int((stamp - lo) / width)
        counts[bins - 1 if index >= bins else index] += 1
    return tuple(edges), tuple(counts)


def collect(storage, *, now: str | None = None) -> Statistics:
    """读一遍**存活文档**产出统计信息；`storage` 只需要 `count` 与 `iter_documents`。

    只读 `docs.jsonl`，不碰向量段：统计量全部来自文档字段（来源、时间），一遍顺序 I/O
    就够了，比读向量便宜一个数量级。这也意味着 `ANALYZE` 不需要 Embedding 模型
    （CLI 因此走 `_open_any`，与 `info` / `events` 同一档）。

    `now` 是给测试注入时间戳用的（默认取当前 UTC 时间）。
    """
    start = time.perf_counter()
    n_docs = int(storage.count())
    n_live = int(storage.count(include_deleted=False))
    sources: dict = {}
    stamps: list = []
    for doc in storage.iter_documents(include_deleted=False):
        source = str(doc["source"])
        sources[source] = sources.get(source, 0) + 1
        stamps.append(float(doc["timestamp"]))
    edges, counts = _histogram(stamps)
    return Statistics(
        n_docs=n_docs, n_live=n_live, n_deleted=n_docs - n_live,
        sources=sources, time_edges=edges, time_counts=counts,
        analyzed_at=now or datetime.now(timezone.utc).isoformat(),
        seconds=time.perf_counter() - start,
    )


def to_json(stats: Statistics) -> dict:
    """序列化成 `stats.json` 的内容（键名是**盘上格式**，改名等于升 format_version）。"""
    return {
        "format_version": STATS_FORMAT_VERSION,
        "analyzed_at": stats.analyzed_at,
        "seconds": stats.seconds,
        "n_docs": stats.n_docs,
        "n_live": stats.n_live,
        "n_deleted": stats.n_deleted,
        "sources": dict(stats.sources),
        "time": {"edges": list(stats.time_edges), "counts": list(stats.time_counts)},
    }


def from_json(payload) -> Statistics:
    """把 `stats.json` 的内容还原成 `Statistics`；结构不对**当场报错**。

    为什么不"尽力而为"地缺省补 0：一份读不懂的统计信息会让规划器拿着一张假直方图去估
    选择率，而它的表现是"计划选得莫名其妙"——错误离原因太远。宁可报错，让调用方把它当
    "没有统计信息"处理（`SentiDB.statistics()` 正是这么做的，并把原因带在提示里）。
    """
    if not isinstance(payload, dict):
        raise ValueError(f"{STATS_NAME} 的内容必须是一个对象，收到 {type(payload).__name__}")
    version = payload.get("format_version")
    if version != STATS_FORMAT_VERSION:
        raise ValueError(
            f"{STATS_NAME} 的 format_version 是 {version!r}，本版本只认 {STATS_FORMAT_VERSION}")
    block = payload.get("time")
    if not isinstance(block, dict):
        raise ValueError(f"{STATS_NAME} 缺少 time 段（或它不是对象），收到 {block!r}")
    sources = payload.get("sources")
    if not isinstance(sources, dict):
        raise ValueError(f"{STATS_NAME} 缺少 sources 段（或它不是对象），收到 {sources!r}")
    return Statistics(
        n_docs=_as_int(payload.get("n_docs"), "n_docs"),
        n_live=_as_int(payload.get("n_live"), "n_live"),
        n_deleted=_as_int(payload.get("n_deleted"), "n_deleted"),
        sources={str(key): _as_int(value, f"sources[{key}]") for key, value in sources.items()},
        time_edges=tuple(float(edge) for edge in (block.get("edges") or ())),
        time_counts=tuple(_as_int(count, "time.counts") for count in (block.get("counts") or ())),
        analyzed_at=str(payload.get("analyzed_at") or ""),
        seconds=float(payload.get("seconds") or 0.0),
    )


def write(data_dir, stats: Statistics) -> Path:
    """把统计信息写进库目录，返回写入的路径（**原子替换**：临时文件 + `os.replace`）。

    为什么不是直接覆盖：`ANALYZE` 可能被 Ctrl-C 打断，而半截 JSON 会让**下一次**打开库
    拿到一份读不懂的统计。临时文件与目标文件同目录，`os.replace` 在同一个卷上是原子的。
    """
    path = Path(data_dir) / STATS_NAME
    tmp = path.with_name(STATS_NAME + ".tmp")
    tmp.write_text(json.dumps(to_json(stats), ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)
    return path


def read(data_dir) -> Statistics:
    """读 `stats.json`；缺失 → FileNotFoundError，内容不对 → ValueError（两者要分得开）。"""
    path = Path(data_dir) / STATS_NAME
    if not path.is_file():
        raise FileNotFoundError(f"这个库还没有统计信息（缺少 {STATS_NAME}）：{path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{STATS_NAME} 不是合法的 JSON：{exc}") from exc
    return from_json(payload)


@dataclass(frozen=True)
class StatsView:
    """"现在能用哪份统计、为什么"——三种状态，语义互不重叠：

    * `fresh`：盘上那份统计的三个计数与**当前**存储完全一致，可以用；
    * `stale`：盘上有，但数据变过了（计数对不上）。**不拿它估选择率**——过期的直方图会让
      估计错，而错的表现是"计划选得莫名其妙"，没有任何东西会报错，查起来最贵；
    * `missing`：盘上没有（从没 ANALYZE 过），或者文件读不懂（`from_json` 报错时按 missing
      处理，但**把原因带上**：静默把它当成"没收集过"，用户就不知道该修文件还是该跑 ANALYZE）。

    `note` 是一句可以直接打印给人看的中文，`cli info` / `cli explain` / `EXPLAIN` 共用它。
    """

    stats: Statistics | None
    state: str
    note: str

    @classmethod
    def of(cls, stats: Statistics | None, *, n_docs: int, n_live: int, n_deleted: int,
           unreadable: str | None = None) -> "StatsView":
        if stats is None:
            reason = "从没跑过 ANALYZE" if unreadable is None else f"{STATS_NAME} 读不懂（{unreadable}）"
            return cls(None, "missing",
                       f"未收集（{reason}）：谓词选择率按 1.0（不过滤）估计，"
                       f"计划等价于默认值；跑一次 `analyze` 就好了")
        if (stats.n_docs, stats.n_live, stats.n_deleted) != (n_docs, n_live, n_deleted):
            return cls(None, "stale",
                       f"已过期（收集于 文档 {stats.n_docs} 存活 {stats.n_live} "
                       f"墓碑 {stats.n_deleted}；现在是 文档 {n_docs} 存活 {n_live} "
                       f"墓碑 {n_deleted}）：按 1.0（不过滤）估计；"
                       f"重跑一次 `analyze` 就好了")
        return cls(stats, "fresh",
                   f"已收集（{stats.analyzed_at}，存活 {stats.n_live} 条，"
                   f"{stats.bins} 桶时间直方图）")
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_optimizer_stats.py && python -m pytest -q`

Expected: 新测试 8 passed；全量 `647 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/optimizer/__init__.py src/sentidb/optimizer/stats.py tests/test_optimizer_stats.py
git commit -m "feat(optimizer): 统计信息的收集与落盘（stats.json，口径自洽才允许存在）"
```

---

## Task 2: 谓词选择率估计

**为什么单独一个 Task**：选择率是代价模型唯一从"统计信息"里拿的东西，而它是**估计**而不是测量——除了来源等值这一项精确以外，时间靠直方图摊分、`doc_id` 靠均匀假设、`and`/`or` 靠独立性假设。这些近似必须写清楚、也要有用例钉住"误差有多大"（下面对时间那一条用例故意钉了一个 0.333 对真值 0.5 的例子）。

**Files:**
- Modify: `src/sentidb/optimizer/stats.py`
- Test: `tests/test_optimizer_stats.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_optimizer_stats.py`（顶部 import 区补 `from sentidb.predicate import parse`）：

```python
from sentidb.predicate import parse


def test_selectivity_of_a_source_equality_is_exact(loaded, keyword_embedding):
    """`source = X` 是**精确**的：来源计数的定义就是"这个来源有多少条存活文档"。"""
    with SentiDB(loaded, keyword_embedding) as db:
        stats = optimizer_stats.collect(db.storage)

    assert optimizer_stats.estimate_selectivity(parse("source = 'weibo'"), stats) == pytest.approx(0.5)
    assert optimizer_stats.estimate_selectivity(parse("source != 'weibo'"), stats) == pytest.approx(0.5)
    assert optimizer_stats.estimate_selectivity(parse("source = 'nosuch'"), stats) == pytest.approx(0.25)


def test_selectivity_of_in_and_not_in_lists(loaded, keyword_embedding):
    """`in` 是各项之和（上限 1）；`not in` 是它的补。"""
    with SentiDB(loaded, keyword_embedding) as db:
        stats = optimizer_stats.collect(db.storage)

    assert optimizer_stats.estimate_selectivity(
        parse("source in ['weibo', 'zhihu']"), stats) == pytest.approx(0.75)
    assert optimizer_stats.estimate_selectivity(
        parse("source not in ['weibo']"), stats) == pytest.approx(0.5)
    # 列表里全是没见过的来源：估计值落在**下界**上（1/n_live），不是 0——
    # 0 会让"谓词一条都不命中"与"统计说它不命中"混成一件事，还会在代价模型里引出 0/0
    assert optimizer_stats.estimate_selectivity(
        parse("source in ['a', 'b']"), stats) == pytest.approx(0.25)


def test_selectivity_of_a_timestamp_range_uses_the_histogram(loaded, keyword_embedding):
    """时间比较靠直方图摊分，误差**最多一个桶宽**——这里把误差钉出来，免得下一个人以为它精确。

    4 条文档时间戳 0/10/20/30（相对 BASE_TS），16 个桶、桶宽 30/16=1.875：
    最早那条独占第 0 桶，`timestamp < BASE_TS+10` 只覆盖到第 0 桶与第 5 桶的一部分：
    (1 + (10-9.375)/1.875) / 4 = 1.333/4 = 0.333。真值是 2/4 = 0.5。
    差 0.167 = 桶宽内的确定性误差，这就是直方图统计的精度，用例把它记下来。
    """
    with SentiDB(loaded, keyword_embedding) as db:
        stats = optimizer_stats.collect(db.storage)

    assert optimizer_stats.estimate_selectivity(
        parse(f"timestamp < {BASE_TS + 10}"), stats) == pytest.approx(1.0 / 3.0, abs=1e-6)
    assert optimizer_stats.estimate_selectivity(
        parse(f"timestamp >= {BASE_TS + 10}"), stats) == pytest.approx(2.0 / 3.0, abs=1e-6)
    assert optimizer_stats.estimate_selectivity(
        parse("timestamp >= 0"), stats) == pytest.approx(1.0)


def test_selectivity_of_and_or_not_uses_the_independence_assumption(loaded, keyword_embedding):
    """`and` 相乘、`or` 取补的乘积、`not` 取补——独立性假设，标准做法，也会错。

    0.5 × 0.25 = 0.125（and）；1 - (1-0.5)(1-0.25) = 0.625（or）；1 - 0.5 = 0.5（not）。
    注意 `and` 那一条的两个分支互斥（来源不可能同时是 weibo 与 zhihu），真实选择率是 0，
    而模型给 0.125——这正是独立性假设的典型误差，用例把它**钉在明处**。
    """
    with SentiDB(loaded, keyword_embedding) as db:
        stats = optimizer_stats.collect(db.storage)

    assert optimizer_stats.estimate_selectivity(
        parse("source = 'weibo' and source = 'zhihu'"), stats) == pytest.approx(0.125)
    assert optimizer_stats.estimate_selectivity(
        parse("source = 'weibo' or source = 'zhihu'"), stats) == pytest.approx(0.625)
    assert optimizer_stats.estimate_selectivity(
        parse("not (source = 'weibo')"), stats) == pytest.approx(0.5)


def test_selectivity_of_a_custom_predicate_object_is_one(loaded, keyword_embedding):
    """认不出来的节点按 1.0（不过滤）估计：**不认识的东西不改变行为**。

    猜一个更小的值会让计划偏向 `pre`（更慢），而 `pre` 在只有这一条谓词时并不更准。
    """
    with SentiDB(loaded, keyword_embedding) as db:
        stats = optimizer_stats.collect(db.storage)

    class Custom:
        def evaluate(self, doc, event_id):                # pragma: no cover - 不会被调用
            return True

        def needs_document_fields(self) -> bool:
            return True

    assert optimizer_stats.estimate_selectivity(Custom(), stats) == 1.0


def test_selectivity_on_an_empty_library_is_zero(data_dir, keyword_embedding):
    """空库：选择率 0（`n_live <= 0` 时连下界 1/n_live 都无从谈起，直接返回 0）。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        stats = optimizer_stats.collect(db.storage)

    assert optimizer_stats.estimate_selectivity(parse("source = 'weibo'"), stats) == 0.0
```

> **注意（写测试时的一处措辞）**：上面 `and` 那一条钉的是一个**故意不准**的估计
> （真实 0，模型 0.125）。它存在的意义是让"独立性假设会错"这件事在代码里留下痕迹，
> **不要**为了让数字好看去改这个断言——那是模型的固有误差，不是 bug（见"已知的取舍"）。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_optimizer_stats.py -k selectivity`

Expected: FAIL — `AttributeError: module 'sentidb.optimizer.stats' has no attribute 'estimate_selectivity'`

- [ ] **Step 3: 实现估计器**

在 `src/sentidb/optimizer/stats.py` 的 import 区加入：

```python
from sentidb.predicate import And, Compare, InSet, Not, Or
```

在 `StatsView` **之前**加入（它要用的两个取值函数放在一起，读起来是完整的一节）：

```python
# ---- 谓词选择率估计 ----
#
# 只有一处是**精确**的：来源等值（来源计数的定义就是它）。其余都是标准近似：
# 时间靠直方图摊分、doc_id 靠均匀假设、and/or 靠独立性假设。它们都可能错
# （例如"来源与时间高度相关"时，`source = 'weibo' and timestamp < X` 的真实选择率
# 会明显偏离乘积），代价模型只拿它做**量级比较**，不拿它当结论——`EXPLAIN` 会把
# 估计值连同"它是怎么来的"一起打印出来，让"选错计划"至少是可解释、可核对的。


def estimate_selectivity(predicate, stats: Statistics) -> float:
    """估计谓词命中存活文档的比例 ∈ [0, 1]（空库为 0）。

    返回值有下界 `1/n_live`（除空库）：0 会让"谓词一条都不命中"与"统计说它不命中"
    混成一件事，还会在代价模型里引出 0/0。**下界不是"至少一条"的承诺**，而是
    "这个估计的分辨率到此为止"——多一条少一条本来就在噪声里。
    """
    if stats.n_live <= 0:
        return 0.0
    raw = _selectivity(predicate, stats)
    return min(1.0, max(1.0 / stats.n_live, raw))


def _selectivity(node, stats: Statistics) -> float:
    """按节点类型分派；**认不出来的节点返回 1.0**（见 `estimate_selectivity` 的说明）。"""
    if isinstance(node, And):
        value = 1.0
        for part in node.parts:
            value *= _selectivity(part, stats)
        return value
    if isinstance(node, Or):
        missing = 1.0
        for part in node.parts:
            missing *= (1.0 - _selectivity(part, stats))
        return 1.0 - missing
    if isinstance(node, Not):
        return 1.0 - _selectivity(node.child, stats)
    if isinstance(node, InSet):
        hits = 0.0
        for value in node.values:
            hits += _equality_fraction(node.field, value, stats)
        hits = min(1.0, hits)
        return 1.0 - hits if node.negated else hits
    if isinstance(node, Compare):
        if node.op in ("=", "=="):
            return _equality_fraction(node.field, node.value, stats)
        if node.op in ("!=", "<>"):
            return 1.0 - _equality_fraction(node.field, node.value, stats)
        return _range_fraction(node.field, node.op, node.value, stats)
    return 1.0


def _equality_fraction(field: str, value, stats: Statistics) -> float:
    """等值比较的命中比例：来源精确；doc_id 按均匀分布；时间戳按"每个时刻一条"估。"""
    if field == "source":
        return stats.source_count(str(value)) / stats.n_live
    if field == "doc_id":
        return 1.0 / stats.n_docs if stats.n_docs else 0.0
    # timestamp / ts：库里的时间戳几乎不会重复，等值比较的期望命中数就是一条左右
    return 1.0 / stats.n_live


def _range_fraction(field: str, op: str, value, stats: Statistics) -> float:
    """区间比较的命中比例。

    时间走直方图。`<` 与 `<=` **在这里不做区分**：直方图给不出单点的质量，而真实数据里
    时间戳重复的情况几乎不存在——这是直方图统计的固有精度，不是漏实现。
    doc_id 走"行号在 `[0, n_docs)` 上近似均匀"（段是定长紧密数组，这是格式的直接结论）。
    """
    number = float(value)
    if field in ("timestamp", "ts"):
        if op in ("<", "<="):
            return stats.time_fraction(-math.inf, number)
        return 1.0 - stats.time_fraction(-math.inf, number)
    if field == "doc_id":
        total = float(stats.n_docs)
        if total <= 0.0:
            return 0.0
        if op == "<":
            return _clamp01(number / total)
        if op == "<=":
            return _clamp01((number + 1.0) / total)
        if op == ">":
            return _clamp01((total - number - 1.0) / total)
        return _clamp01((total - number) / total)
    return 1.0


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_optimizer_stats.py && python -m pytest -q`

Expected: 新测试 7 passed；全量 `654 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/optimizer/stats.py tests/test_optimizer_stats.py
git commit -m "feat(optimizer): 谓词选择率估计（来源精确，时间/逻辑走标准近似并写明误差）"
```

## Task 3: `data_dir` + `SentiDB.analyze()` / `statistics()`

**为什么 `data_dir` 要由存储层给出来**：`stats.json` 必须落在**库目录**里（换目录打开库就必须看到另一份统计），而"这个目录是谁"只有 `StorageEngine` 知道——现在它只把这个路径塞在 `stats()["data_dir"]` 的字符串里，让上层去 `Path(...)` 再拼一遍是把"库的目录"这件事变成了一句约定。加一个属性，边界就清楚了。

**Files:**
- Modify: `src/sentidb/storage/engine.py`（加 `data_dir` 属性，放在 `repair_report` 之前）
- Modify: `src/sentidb/db.py`（`__init__` 里的 `_stats` 缓存、`analyze()`、`statistics()`、`_invalidate_index()`）
- Test: `tests/test_storage_engine.py`、`tests/test_optimizer_stats.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_storage_engine.py`（文件里已有 `data_dir` fixture 与 `DIM` / `EMB` 常量）：

```python
def test_data_dir_names_the_library_directory(data_dir):
    """`data_dir` 是"库级附加文件"的落点：统计信息（`stats.json`）要写在这里。

    存储层是唯一知道"这个目录归谁"的地方，所以由它把路径给出去，而不是让上层从
    `stats()["data_dir"]` 那个字符串里再拼一遍——那是把"库在哪"降级成一句约定。
    """
    with StorageEngine(data_dir, dim=DIM, embedding=EMB, create=True) as eng:
        assert eng.data_dir == data_dir
```

追加到 `tests/test_optimizer_stats.py`：

```python
# ---- SentiDB.analyze / statistics：收集、落盘与新鲜度 ----

def test_analyze_writes_stats_json_and_reports_a_summary(loaded, keyword_embedding):
    """`analyze()` 落盘 + 返回一份够 CLI 直接打印的摘要（含路径与耗时）。"""
    with SentiDB(loaded, keyword_embedding) as db:
        summary = db.analyze()

    assert (summary["n_docs"], summary["n_live"], summary["n_deleted"]) == (4, 4, 0)
    assert summary["sources"] == {"weibo": 2, "zhihu": 1, "bilibili": 1}
    assert summary["bins"] == optimizer_stats.HISTOGRAM_BINS
    assert summary["time_range"] == pytest.approx((BASE_TS, BASE_TS + 30))
    assert summary["seconds"] >= 0.0 and summary["analyzed_at"]
    assert summary["path"] == str(loaded / optimizer_stats.STATS_NAME)
    assert (loaded / optimizer_stats.STATS_NAME).is_file()


def test_statistics_is_fresh_right_after_analyze(loaded, keyword_embedding):
    with SentiDB(loaded, keyword_embedding) as db:
        db.analyze()
        view = db.statistics()

    assert view.state == "fresh"
    assert view.stats is not None and view.stats.n_live == 4
    assert "已收集" in view.note


def test_a_write_makes_the_statistics_stale(loaded, keyword_embedding):
    """写完一条之后那份统计就不再描述这个库了——**必须**判成过期，而不是接着用。

    判据是三个计数与当前存储是否一致，**不是**内存里的一个标志位：标志位在另一个进程、
    另一次打开里根本不存在，而计数比对在任何时候都成立。所以这条用例改的是"判据"，
    （把 `statistics()` 改成"文件在就算新鲜"）它必红。
    """
    with SentiDB(loaded, keyword_embedding) as db:
        db.analyze()
        assert db.statistics().state == "fresh"
        db.add("地震C", "weibo", BASE_TS + 40, sweep_every=0)
        view = db.statistics()

    assert view.state == "stale" and view.stats is None
    assert "已过期" in view.note and "存活 4" in view.note and "存活 5" in view.note


def test_reopening_the_library_still_finds_the_stats_file(loaded, keyword_embedding):
    """落盘的意义就在这里：换一次打开（新对象等价于新进程）它还在，而且仍然新鲜。"""
    with SentiDB(loaded, keyword_embedding) as db:
        db.analyze()

    with SentiDB(loaded, keyword_embedding) as reopened:
        view = reopened.statistics()

    assert view.state == "fresh" and view.stats.n_live == 4


def test_statistics_written_for_other_counts_are_stale(loaded, keyword_embedding):
    """往这个目录里塞一份"别的库"的统计：计数对不上就必须判过期，而不是照用。"""
    optimizer_stats.write(loaded, optimizer_stats.Statistics(
        n_docs=9, n_live=9, n_deleted=0, sources={"weibo": 9},
        time_edges=(0.0, 1.0, 2.0), time_counts=(4, 5),
        analyzed_at="2026-01-01T00:00:00Z", seconds=0.0))

    with SentiDB(loaded, keyword_embedding) as db:
        view = db.statistics()

    assert view.state == "stale" and view.stats is None


def test_an_unreadable_stats_file_is_treated_as_missing_with_a_reason(
        loaded, keyword_embedding):
    """坏文件按"没有统计信息"处理，但**原因要带上**：否则用户不知道该修文件还是跑 ANALYZE。"""
    (loaded / optimizer_stats.STATS_NAME).write_text("{not json", encoding="utf-8")

    with SentiDB(loaded, keyword_embedding) as db:
        view = db.statistics()

    assert view.state == "missing" and view.stats is None
    assert "读不懂" in view.note
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_storage_engine.py -k data_dir ; python -m pytest -q tests/test_optimizer_stats.py -k "analyze or stale or reopening or unreadable"`

Expected: FAIL — `AttributeError: 'StorageEngine' object has no attribute 'data_dir'`；`AttributeError: 'SentiDB' object has no attribute 'analyze'`

- [ ] **Step 3: 给存储层加 `data_dir`**

在 `src/sentidb/storage/engine.py` 的 `repair_report` 属性**之前**加入：

```python
    @property
    def data_dir(self) -> Path:
        """这个库的目录：`meta.json` / 向量段 / 文档 / 墓碑 / 统计信息都住在这里。

        暴露它是因为"库级附加文件"必须落在同一个目录里，而存储层是唯一知道这个目录是谁的
        地方。返回 `Path` 而不是 `str`：调用方要拿它拼文件名（`data_dir / STATS_NAME`），
        拼字符串会在 Windows 上被反斜杠坑一次。
        """
        return self._data_dir
```

- [ ] **Step 4: 给门面层加 `analyze()` / `statistics()`**

在 `src/sentidb/db.py` 的 import 区加入（**只加这一行**：`optimizer.cost` / `optimizer.plan` 要到 Task 4/6 才存在，那时再补各自的 import，免得这个提交一上来就 ImportError）：

```python
# 优化器（线 2）的统计信息模块。按**模块**引用而不是 from-import 具体函数，
# 是为了让调用点自己说出"这是谁算的"（也便于测试用 monkeypatch 换掉模型）。
from sentidb.optimizer import stats as optimizer_stats
```

在 `SentiDB.__init__` 的 `self._backend = "brute"` **之后**加入：

```python
        # 统计信息（`ANALYZE` 的产物）：懒加载——打开库时**不**读 stats.json，
        # 因为大多数查询（没有谓词的那些）根本不看它，开库路径越干净越好。
        # 写入路径经 `_invalidate_index` 把它丢掉；但"过期与否"的判据不是这个缓存，
        # 而是盘上那份统计的计数与当前计数是否一致（见 `statistics()`）。
        self._stats: optimizer_stats.Statistics | None = None
```

把 `_invalidate_index` 换成：

```python
    def _invalidate_index(self) -> None:
        """写入（add/import/delete/update）后作废缓存索引、行号映射**与统计缓存**。

        索引是"盘上存活向量的快照"，盘变了（多一条、少一条）它就已经过期；行号映射同理
        ——留着它只会让下一次检索把行号还原成错误的 doc_id。这里是**丢弃**而不是留着等
        下次重建：索引可能是 GB 级常驻内存，而它已经没用了。

        **统计信息也在这里一起丢**：它同样是"某个时刻的盘上快照"，写入之后不再成立。
        三样东西共用一个失效点，是因为它们失效的**原因**是同一个（盘变了）——再开一个
        `_invalidate_stats` 只会让下一个人漏调其中一个，而漏掉的表现是"计划用了过期统计"
        这种不报错的错。

        **一条如实说明**：删掉 `self._stats = None` 这一行，**所有用例仍然全绿**——
        因为"过期与否"的判据是计数比对（`statistics()` 每次都拿当前计数与快照比），
        与内存里留不留那份对象无关。留着它的价值是"不让过期对象常驻"以及"写入 ⇒ 失效
        只有一个落点"，不是正确性的必要条件。**不假装它被测试钉住了。**
        """
        self._index = None
        self._ivf = None
        self._index_ids = np.zeros(0, dtype=np.int64)
        self._stats = None
```

在 `stats()` 方法**之前**加入两个新方法：

```python
    # ---- 统计信息（线 2：ANALYZE）----

    def analyze(self) -> dict:
        """跑一次统计收集（`ANALYZE`）：读一遍存活文档，产出并落盘 `stats.json`。

        **不需要 Embedding 模型**：统计量全部来自文档字段（来源、时间），一个向量都不读。
        所以它能在"库是 bge 建的、这台机器上没有 bge 权重"的环境里照跑
        （`cli analyze` 因此走 `_open_any`，与 info/events 同一档）。

        与写路径的关系：这里**只读**——不写墓碑、不动派生结构、不改 doc_id。
        返回的是给 CLI 直接打印的摘要（不是盘上格式；盘上格式由
        `optimizer_stats.to_json` 定义，两者故意分开：摘要可以随 CLI 需要变，
        而 `stats.json` 一改就要升 `format_version`）。
        """
        stats = optimizer_stats.collect(self.storage)
        path = optimizer_stats.write(self.storage.data_dir, stats)
        self._stats = stats        # 顺手填缓存：紧接着的 explain/query 就不必再读一次盘
        return {
            "n_docs": stats.n_docs,
            "n_live": stats.n_live,
            "n_deleted": stats.n_deleted,
            "sources": dict(stats.sources),
            "bins": stats.bins,
            "time_range": None if not stats.bins else (stats.time_edges[0], stats.time_edges[-1]),
            "seconds": stats.seconds,
            "analyzed_at": stats.analyzed_at,
            "path": str(path),
        }

    def statistics(self) -> optimizer_stats.StatsView:
        """当前可用的统计信息（含"为什么可用/不可用"）。

        **过期即视为没有**：过期的直方图不会让查询失败，只会让规划器选出一个理由说不通的
        计划。所以这里不做"差得不多就用着"的妥协，而是严格对齐三个计数
        （`n_docs` / `n_live` / `n_deleted` 一起比：只比 `n_live` 的话，"删了 10 条又加了
        10 条"会被误判成没过期，见 `Statistics` 的说明）。

        判据只有这一处：**读的时候拿当前计数与快照比**。"写的时候打一个脏标记"做不到这件事
        ——那个标记在另一个进程、另一次打开里根本不存在。
        """
        unreadable = None
        if self._stats is None:
            try:
                self._stats = optimizer_stats.read(self.storage.data_dir)
            except FileNotFoundError:
                self._stats = None                  # 从没 ANALYZE 过，不是错误
            except (ValueError, OSError) as exc:
                # 读不懂的统计按"没有"处理，但**原因要带上**：静默当成"没收集过"会让
                # "文件坏了"与"从没跑过 ANALYZE"混成一句话，用户不知道该修哪个
                self._stats = None
                unreadable = str(exc)
        n_docs = self.storage.count()
        n_live = self.storage.count(include_deleted=False)
        return optimizer_stats.StatsView.of(self._stats, n_docs=n_docs, n_live=n_live,
                                            n_deleted=n_docs - n_live, unreadable=unreadable)
```

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest -q tests/test_optimizer_stats.py tests/test_storage_engine.py && python -m pytest -q`

Expected: 新测试 7 passed；全量 `661 passed, 1 deselected`

- [ ] **Step 6: 提交**

```bash
git add src/sentidb/storage/engine.py src/sentidb/db.py tests/test_optimizer_stats.py tests/test_storage_engine.py
git commit -m "feat(db): analyze() 收集并落盘统计信息，statistics() 按计数判新鲜度（写入即失效）"
```

---

## Task 4: `cost.py` —— 从 P5 报告标定出来的常数与召回曲线

**这个 Task 只做"数据"**：常数、曲线表、曲线的选取与插值。它们是整个代价模型的地基，所以配了一条**打开报告重算**的测试——常数一旦与报告脱钩，这条用例就红。

**Files:**
- Create: `src/sentidb/optimizer/cost.py`
- Test: `tests/test_optimizer_cost.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_optimizer_cost.py`：

```python
"""代价模型的标定与曲线：常数必须与 P5 报告对得上，曲线必须能追溯到具体哪一行。

这一层是项目里**唯一**一次"实验 → 系统"的闭环（spec §5.2："P5 报告里的 recall-延迟表，
正是代价模型需要的输入"）。所以前三条用例不测"函数好不好用"，而是**打开那份报告重算一遍**：
任何人改了常数、或者报告被重新生成过，这里都会红。

**不要**把"报告找不到"改成 skip：跳过等于让常数失去出处，而"每个常数都能指到一次真实测量"
正是这个模型敢上线的理由。报告与 `cost.py` 不一致时就该红——那时要做的是重新标定，
不是把测试关掉。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentidb.optimizer import cost

P5_REPORT = Path(__file__).resolve().parents[1] / "reports" / "p5_index_experiments.md"


def _p5_rows() -> list:
    """把 P5 报告第 6 节的 JSON 附录读出来（2 分布 × 4 规模 × 5 个 nprobe 的原始测量）。"""
    text = P5_REPORT.read_text(encoding="utf-8")
    start = text.index("```json") + len("```json")
    end = text.index("```", start)
    return json.loads(text[start:end])["rows"]


def _two_point_fit(row: dict) -> tuple:
    """用 `nprobe=1` 与 `nprobe=nlist` 两点解出 `(每次查询固定开销 ms, 每向量成本 µs)`。

    为什么用两点而不是最小二乘：这两点正好是"扫得最少"与"扫得最多"，相减把固定开销消掉，
    剩下的就是纯粹的每向量成本。最小二乘会把这层物理含义抹平——实测拟合出的截距甚至可以是
    负数（本机跑 5 点线性拟合时，8 行里有 1 行给出 `-8.77 ms` 的截距，那是共线性在作怪，
    不是物理量）。
    """
    n, nlist = row["scale"], row["nlist"]
    first = row["ivf"]["probes"]["1"]["latency"]["mean_ms"]
    last = row["ivf"]["probes"][str(nlist)]["latency"]["mean_ms"]
    scanned_first, scanned_last = n * 1.0 / nlist, float(n)
    slope = (last - first) / (scanned_last - scanned_first)
    return first - slope * scanned_first, slope * 1000.0


def test_brute_ms_per_vec_matches_the_p5_measurements():
    """暴力扫描的每向量成本必须与报告里 8 次测量一致（相对误差 < 5%）。"""
    ratios = [row["brute"]["latency"]["mean_ms"] / row["scale"] for row in _p5_rows()]
    derived = sum(ratios) / len(ratios)
    assert abs(cost.BRUTE_MS_PER_VEC - derived) / derived < 0.05, (
        f"BRUTE_MS_PER_VEC={cost.BRUTE_MS_PER_VEC} 与 P5 实测均值 {derived:.6f} 差得太多"
        f"（实测每向量 {min(ratios) * 1000:.4f} ~ {max(ratios) * 1000:.4f} µs）")


def test_ivf_constants_lie_inside_the_p5_two_point_range():
    """IVF 的固定开销与每向量成本必须落在报告里"两点解"的区间内（只用 n ≤ 10 万那几行）。"""
    fitted = [_two_point_fit(row) for row in _p5_rows() if row["scale"] <= 100_000]
    intercepts = [intercept for intercept, _ in fitted]
    slopes = [slope for _, slope in fitted]
    assert min(intercepts) <= cost.IVF_FIXED_MS <= max(intercepts), (
        f"IVF_FIXED_MS={cost.IVF_FIXED_MS} 不在实测区间 "
        f"[{min(intercepts):.4f}, {max(intercepts):.4f}] ms 内")
    assert min(slopes) <= cost.IVF_MS_PER_VEC <= max(slopes), (
        f"IVF_MS_PER_VEC={cost.IVF_MS_PER_VEC} 不在实测区间 "
        f"[{min(slopes):.4f}, {max(slopes):.4f}] µs 内")


def test_the_recall_curve_is_a_transcription_of_the_p5_table():
    """召回曲线的每一格都必须与报告第 3/4 节那张表逐个数字对得上。"""
    for row in _p5_rows():
        probes = sorted(int(key) for key in row["ivf"]["probes"])
        expected = tuple(
            (probe / row["nlist"], row["ivf"]["probes"][str(probe)]["recall_at_k"])
            for probe in probes)
        assert cost.P5_RECALL_CURVE[row["distribution"]][row["scale"]] == expected, (
            f"{row['distribution']}/{row['scale']} 那一行与报告对不上")


def test_curve_for_picks_the_smallest_measured_scale_at_or_above():
    """曲线按"不低于 n_live 的最小实测规模"挑，`note` 里如实说明是不是外推。"""
    assert cost.curve_for(1_460).scale == 10_000
    assert cost.curve_for(10_000).scale == 10_000
    assert cost.curve_for(10_001).scale == 50_000
    assert cost.curve_for(500_000).scale == 500_000
    assert cost.curve_for(10 ** 7).scale == 500_000

    assert cost.curve_for(1_460).extrapolated is True
    assert cost.curve_for(50_000).extrapolated is False
    assert "外推" in cost.curve_note(1_460)
    assert "外推" not in cost.curve_note(50_000)
    assert "P5" in cost.curve_note(50_000) and "簇状" in cost.curve_note(50_000)


def test_recall_at_interpolates_between_measured_probes():
    """实测点直接命中；两点之间按 `log(scan_ratio)` 线性插值（实测点按 4 倍递增）。"""
    assert cost.recall_at(1 / 256, 10_000) == pytest.approx(0.226)
    assert cost.recall_at(64 / 256, 10_000) == pytest.approx(0.876)
    assert cost.recall_at(1.0, 10_000) == pytest.approx(1.0)
    # 0.25 与 1.0 在 log 空间的中点是 4^0.5 = 2 倍，即 scan_ratio=0.5 → recall 取两者中位
    assert cost.recall_at(0.5, 10_000) == pytest.approx(0.938, abs=1e-3)
    # 超出两端就取端点值：不往外推曲线形状（外推已经是另一件事了，见 curve_for）
    assert cost.recall_at(0.0001, 10_000) == pytest.approx(0.226)
    assert cost.recall_at(9.0, 10_000) == pytest.approx(1.0)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_optimizer_cost.py`

Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.optimizer.cost'`

- [ ] **Step 3: 实现常数、曲线表与插值**

创建 `src/sentidb/optimizer/cost.py`：

```python
"""代价模型：把一个执行计划换算成"估计延迟 + 估计召回"。

**为什么向量库的代价模型必须是二维的**：关系库里"用不用索引"只影响速度；这里不一样——
向量索引是**近似**的，选计划同时决定"算多久"和"能拿回多少真正该拿回的文档"。所以代价不是
一个数，而是一个点 `(估计延迟 ms, 估计召回)`，选择规则在平面上做（见 `plan.choose`）。

**每个常数的出处只有两个，都写在下面对应的注释里**：
* `reports/p5_index_experiments.md`（2 分布 × 4 规模 × 5 nprobe 的真实测量，第 6 节有 JSON
  原始数据）：每向量扫描成本、IVF 的每查询固定开销与每向量成本、recall↔scan_ratio 曲线；
* 线 1 计划 Task 11 里记下的一次实测：全库掩码的每文档成本。

凡**不是**实测的地方都标了近似/外推，并写明误差方向——模型的诚实程度就是它的可用程度：
一个说得出"我在哪里会错"的模型，比一个看起来精确但说不出来处的模型安全得多。
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

from sentidb.query import FILTER_MODES, _POST_ROUNDS

# ---- 执行器的两个事实：模型必须跟着它们，不能自己说一套 ----

# 后过滤最多翻几轮（`query.candidate_schedule` 的轮数）。这里直接引用执行层的私有常量，
# 而不是抄一个 4 过来：抄一遍就会在"有人把轮数改成 5"的那天静默失配，而失配的表现是
# 召回估计偏乐观。`tests/test_optimizer_cost.py` 另有一条用例用公开的
# `candidate_schedule` 的**长度**钉住这个耦合。
POST_ROUNDS = _POST_ROUNDS

# 计划空间里的后端与过滤模式：这是**执行器**支持的取值，不含 "auto"——"auto" 是查询参数
# 的取值（含义是"让本模块选"），它在门面层就被解析掉了。`db._BACKENDS` 与它是同一张表，
# 但那边不能 import 这边（会成环），所以用一条用例钉住两者相等（见测试文件的最后一条）。
PLAN_BACKENDS = ("brute", "ivf")
PLAN_FILTER_MODES = FILTER_MODES

# ---- 标定常数 ----

# 暴力扫描：每向量的"点积 + 排序"成本。P5 报告 8 次测量（2 分布 × 4 规模）的
# `brute.latency.mean_ms / n` 落在 1.0646 ~ 1.1292 µs，均值 1.0963 → 取 1.10。
# 模型 `ms = BRUTE_MS_PER_VEC × 行数` 对那 8 个点的最大相对误差 **3.3%**。
# 注意这是**外推**：本项目演示库是千条级，而 P5 最小规模是 1 万——但暴力扫描的成本
# 正比于行数（一次点积 + 一次排序），线性外推到更小的 N 是这份模型里最安全的一段。
BRUTE_MS_PER_VEC = 1.10e-3

# IVF 检索的**每次查询固定开销**（算 nlist 个质心点积 + 拼桶 + 花式索引取向量）：
# 由 P5 每行"nprobe=1 与 nprobe=nlist 两点"解出的截距，在 n ≤ 10 万的 6 行里落在
# 0.270 ~ 0.364 ms。
IVF_FIXED_MS = 0.30

# IVF 每扫一个向量的成本：同上一组两点解出的斜率，n ≤ 10 万的 6 行落在
# 1.7531 ~ 1.7919 µs，取**上端**（宁可高估 IVF 的成本，不高估它的收益）。
# 50 万那一档实测斜率是 2.06 ~ 2.08 µs（缓存不友好，高约 16%）——模型因此**低估**
# 大库上的 IVF 延迟最多 16%，方向写在"已知的取舍"里。
IVF_MS_PER_VEC = 1.79e-3

# 读一条文档的成本（建掩码时读全库、过滤候选时逐条读命中候选）：线 1 计划 Task 11 的实测
# ——3000 条文档上建一次掩码中位 7.2 ms → 2.4 µs/文档。**单点测量、热缓存**，是这份模型里
# 最脆的一个常数：它同时决定 pre 与 post 的胜负（掩码 2.4 µs/文档 vs 打分 1.1 µs/向量），
# 所以 `scripts/experiment_planner.py` 会在真实库上复核它。
MASK_MS_PER_DOC = 2.40e-3

# 召回目标的默认值：P5 报告 §5.3 用"达到 recall@10 ≥ 0.90 所需的最小 nprobe"作为
# "可用工作点"的判据，这里沿用同一个数。它是**策略**，不是测量：调大计划更贵、更准，
# 调小更省、更容易漏。
DEFAULT_RECALL_TARGET = 0.90

# 计划空间里的 nprobe 取值 = **P5 实测过的那几个比值**（nlist=256 时就是 1/4/16/64/256），
# 截到 nlist。这样每个候选计划都落在报告里真有一格数据的位置上，模型不需要在没测过的
# nprobe 上外推——这是"实验到系统的闭环"最实在的一处体现。
IVF_PROBE_GRID = (1, 4, 16, 64, 256)

# 召回曲线用的分布：本项目的真实数据是语义簇状（P4 验收库纯度 0.985），对应 P5 的
# `structured`。`random` 那一列照样收在表里——它是最坏情况，实验脚本要拿它做对照，
# 但**不参与在线决策**。
RECALL_DISTRIBUTION = "structured"

# ---- P5 报告的两张 recall@10 表（逐格抄录）----
#
# 键 = 分布 → 规模 → `((scan_ratio, recall), ...)`。`scan_ratio = nprobe / nlist`，
# 报告里的 nprobe 网格是 nlist=256 下的 1/4/16/64/256，所以比值写成 `k / 256` 这种形式，
# 免得 `1/256` 被手写成 0.0039 之后与计划空间的网格对不上。
# 这张表由 `tests/test_optimizer_cost.py` 对着报告的 JSON 附录逐格校验。
P5_RECALL_CURVE = {
    # §3 簇状数据（1460 个真实 BGE 簇心 + σ=0.08 簇内散布）
    "structured": {
        10_000: ((1 / 256, 0.2260), (4 / 256, 0.3780), (16 / 256, 0.6180),
                 (64 / 256, 0.8760), (256 / 256, 1.0000)),
        50_000: ((1 / 256, 0.6120), (4 / 256, 0.7320), (16 / 256, 0.8500),
                 (64 / 256, 0.9760), (256 / 256, 1.0000)),
        100_000: ((1 / 256, 0.7450), (4 / 256, 0.8500), (16 / 256, 0.9050),
                  (64 / 256, 0.9700), (256 / 256, 1.0000)),
        500_000: ((1 / 256, 0.4950), (4 / 256, 0.7450), (16 / 256, 0.8400),
                  (64 / 256, 0.9500), (256 / 256, 1.0000)),
    },
    # §4 随机单位向量（ANN 最坏情况：没有簇可切）
    "random": {
        10_000: ((1 / 256, 0.0260), (4 / 256, 0.0580), (16 / 256, 0.2000),
                 (64 / 256, 0.4760), (256 / 256, 1.0000)),
        50_000: ((1 / 256, 0.0040), (4 / 256, 0.0520), (16 / 256, 0.1740),
                 (64 / 256, 0.4920), (256 / 256, 1.0000)),
        100_000: ((1 / 256, 0.0150), (4 / 256, 0.0600), (16 / 256, 0.1650),
                  (64 / 256, 0.4700), (256 / 256, 1.0000)),
        500_000: ((1 / 256, 0.0250), (4 / 256, 0.0500), (16 / 256, 0.1950),
                  (64 / 256, 0.4550), (256 / 256, 1.0000)),
    },
}

_DISTRIBUTION_LABELS = {"structured": "簇状", "random": "随机"}
_SCALE_LABELS = {10_000: "1 万", 50_000: "5 万", 100_000: "10 万", 500_000: "50 万"}


@dataclass(frozen=True)
class Curve:
    """一条 P5 实测曲线：规模、分布、实测点，以及"它是不是外推"。"""

    scale: int
    distribution: str
    points: tuple
    extrapolated: bool

    @property
    def note(self) -> str:
        """一行中文，`EXPLAIN` 直接打印：让"这次用的哪条曲线"能被核对。"""
        label = (f"P5 实测 {_SCALE_LABELS.get(self.scale, str(self.scale))}/"
                 f"{_DISTRIBUTION_LABELS.get(self.distribution, self.distribution)}")
        return label + ("（低于最小实测规模，是**外推**）" if self.extrapolated else "")


def curve_for(n_live: int, *, distribution: str = RECALL_DISTRIBUTION) -> Curve:
    """挑一条 P5 实测曲线：**不低于 `n_live` 的最小实测规模**。

    为什么向上取整而不是"就近"：**可追溯**比"更准"重要——报告只在 1 万 / 5 万 / 10 万 /
    50 万四个规模上测过，而 `EXPLAIN` 会把挑中的那一行打印出来（"P5 实测 1 万/簇状"），
    任何一次选择都能回到报告里核对。`n_live` 小于 1 万时用 1 万那一行（**外推**），
    大于 50 万时用 50 万那一行（也是外推），两种情况 `extrapolated` 都是 True。
    """
    rows = P5_RECALL_CURVE[distribution]
    scales = sorted(rows)
    for scale in scales:
        if n_live <= scale:
            return Curve(scale=scale, distribution=distribution, points=rows[scale],
                         extrapolated=n_live < scales[0])
    largest = scales[-1]
    return Curve(scale=largest, distribution=distribution, points=rows[largest],
                 extrapolated=True)


def curve_note(n_live: int, *, distribution: str = RECALL_DISTRIBUTION) -> str:
    """`curve_for(n_live).note` 的简写（调用点多半只想要那一行字）。"""
    return curve_for(n_live, distribution=distribution).note


def recall_at(scan_ratio: float, n_live: int, *,
              distribution: str = RECALL_DISTRIBUTION) -> float:
    """P5 曲线的**分段线性插值**，横轴取对数（实测点是 1/4/16/64/256，按 4 倍递增）。

    为什么不用解析式（例如 `1-(1-r)^γ`）：**拟合不上**。拿同一个 γ 去套簇状 1 万那一行的
    四个点，解出来的 γ 从 0.268 变到 0.096——曲线形状本身随 nprobe 变，硬套一个幂函数
    等于把"实测"换成"编的"。插值不引入任何新假设，代价是只在实测区间内可信
    （超出两端就取端点值，不往外推形状）。
    """
    points = curve_for(n_live, distribution=distribution).points
    if scan_ratio <= points[0][0]:
        return points[0][1]
    if scan_ratio >= points[-1][0]:
        return points[-1][1]
    xs = [math.log(ratio) for ratio, _ in points]
    x = math.log(scan_ratio)
    index = bisect.bisect_left(xs, x)
    low_x, high_x = xs[index - 1], xs[index]
    low_recall, high_recall = points[index - 1][1], points[index][1]
    if high_x <= low_x:                 # pragma: no cover - 实测点比值互不相同，走不到
        return high_recall
    return low_recall + (high_recall - low_recall) * (x - low_x) / (high_x - low_x)
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_optimizer_cost.py && python -m pytest -q`

Expected: 新测试 5 passed；全量 `666 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/optimizer/cost.py tests/test_optimizer_cost.py
git commit -m "feat(optimizer): 代价模型的标定常数与 P5 召回曲线（测试对着报告重算）"
```

## Task 5: `cost.py` —— 计划对象、二维估计与计划空间枚举

**这一 Task 是模型的"身体"**：把常数与曲线变成"某个具体计划要花多少、能拿回多少"。两条最容易写错的地方各有一个用例钉住：①`rounds` 必须与执行器的候选序列长度同步（`candidate_schedule` 的长度）；②空库不能让 `1/n_live` 除零或让曲线给出没有意义的召回。

**Files:**
- Modify: `src/sentidb/optimizer/cost.py`（import 区加 `query` 的两个名字；文件末尾追加本节）
- Test: `tests/test_optimizer_cost.py`

- [ ] **Step 1: 写失败的测试**

把 `tests/test_optimizer_cost.py` 的 import 区改成（新增 `candidate_schedule`）：

```python
from sentidb.optimizer import cost
from sentidb.query import candidate_schedule
```

追加到 `tests/test_optimizer_cost.py` 末尾：

```python
# ---- 计划对象与二维估计 ----
#
# 这一组的数字都是手算得出来的（常数在 cost.py 顶部，曲线在报告里），所以断言写的是
# **具体值**而不是"大概更快/更慢"——模型改了，哪一格数字动了就一目了然。


def test_the_plan_defaults_match_the_index_defaults():
    """计划层的 IVF 默认值必须与 `IVFIndex` 构造器的默认值一致（两处各写一份会分叉）。

    `cost.py` 不能 import `db`（db 要 import 它，会成环），所以这条耦合只能靠用例钉住。
    """
    from sentidb.storage.ivf_index import IVFIndex

    index = IVFIndex(dim=4)
    assert (index.nlist, index.nprobe) == (cost.DEFAULT_NLIST, cost.DEFAULT_NPROBE)


def test_plan_tables_match_the_executor():
    """计划空间里的后端/过滤模式必须与执行器认的那两张表一致，"auto" 不在其中。"""
    from sentidb.db import _BACKENDS
    from sentidb.query import FILTER_MODES

    assert set(cost.PLAN_BACKENDS) == set(_BACKENDS)
    assert tuple(cost.PLAN_FILTER_MODES) == tuple(FILTER_MODES)
    assert "auto" not in cost.PLAN_BACKENDS and "auto" not in cost.PLAN_FILTER_MODES


def test_post_rounds_follow_the_executor_schedule_length():
    """模型的轮数预算必须等于执行器的候选序列长度——执行器改了轮数，模型要跟着改。"""
    assert cost.POST_ROUNDS == len(candidate_schedule(10, 4))
    assert cost.POST_ROUNDS == len(candidate_schedule(3, 1))


def test_rounds_grow_as_the_predicate_gets_more_selective():
    """选择率越低，post 越要翻更多轮候选；`selectivity=0` 取到上限而不是死循环。"""
    def rounds_at(selectivity: float) -> int:
        return cost.estimate(backend="brute", filter_mode="post", n_live=10_000,
                             selectivity=selectivity, k=10, oversample=4).rounds

    assert [rounds_at(value) for value in (1.0, 0.25, 0.2, 0.1, 0.02)] == [1, 1, 2, 3, 4]
    assert rounds_at(0.0) == 4


def test_pre_and_post_trade_latency_against_recall():
    """二维平面的两个方向各验一次：选择性高时 pre 更准，不过滤时 post 更省。

    数字都手算得出来（`n_live=1460`、`k=10`、`oversample=4`、`POST_ROUNDS=4`，
    候选上限 `10·4·8 = 320`，每读一条文档 2.40e-3 ms、每个向量 1.10e-3 ms）：

    * 选择率 0.02：轮数取到上限 4 → post = 4×1.606 + 2.40e-3×320 = 7.19 ms，召回 0.64；
      pre = 2.40e-3×1460 + 1.10e-3×29 = 3.54 ms，召回 1.0；
    * 选择率 1.0：轮数 1 → post = 1.606 + 0.768 = 2.37 ms；pre = 3.504 + 1.606 = 5.11 ms。
    """
    tight_post = cost.estimate(backend="brute", filter_mode="post", n_live=1_460,
                               selectivity=0.02, k=10, oversample=4)
    tight_pre = cost.estimate(backend="brute", filter_mode="pre", n_live=1_460,
                              selectivity=0.02, k=10, oversample=4)
    assert tight_post.recall == pytest.approx(0.64)        # 0.02 × 320 / 10
    assert tight_pre.recall == 1.0
    assert tight_post.rounds == 4
    assert tight_pre.milliseconds < tight_post.milliseconds

    loose_post = cost.estimate(backend="brute", filter_mode="post", n_live=1_460,
                               selectivity=1.0, k=10, oversample=4)
    loose_pre = cost.estimate(backend="brute", filter_mode="pre", n_live=1_460,
                              selectivity=1.0, k=10, oversample=4)
    assert loose_post.recall == loose_pre.recall == 1.0
    assert loose_post.milliseconds == pytest.approx(2.374)   # 1.10×1460 + 2.40×320
    assert loose_pre.milliseconds == pytest.approx(5.110)    # 2.40×1460 + 1.10×1460
    assert loose_post.milliseconds < loose_pre.milliseconds


def test_ivf_full_scan_is_slower_than_brute_at_ten_thousand():
    """P5 §5.2 的结论之一必须在模型里复现：全扫不是免费的，它比暴力还慢。

    1 万条、`post`、`k=10`：暴力 = 1.10e-3×10000 + 2.40e-3×320 = 11.77 ms；
    IVF 全扫（`nprobe=nlist`）= 0.30 + 1.79e-3×10000 + 2.40e-3×320 = 18.97 ms。
    """
    brute = cost.estimate(backend="brute", filter_mode="post", n_live=10_000,
                          selectivity=1.0, k=10, oversample=4)
    full = cost.estimate(backend="ivf", filter_mode="post", n_live=10_000, nlist=256,
                         nprobe=256, selectivity=1.0, k=10, oversample=4)
    assert brute.milliseconds == pytest.approx(11.768)
    assert full.milliseconds == pytest.approx(18.968)
    assert full.milliseconds > brute.milliseconds
    assert full.recall == pytest.approx(1.0)        # 多花的钱一分召回都买不到


def test_the_ivf_estimate_walks_the_p5_probe_grid():
    """nprobe 越大，估计延迟与估计召回都单调增，且召回直接落在报告的那几格上。"""
    plans = [cost.estimate(backend="ivf", filter_mode="pre", n_live=10_000, nlist=256,
                           nprobe=probe, selectivity=1.0, k=10, oversample=4)
             for probe in (1, 4, 16, 64, 256)]
    assert [plan.nprobe for plan in plans] == [1, 4, 16, 64, 256]
    assert [plan.milliseconds for plan in plans] == sorted(p.milliseconds for p in plans)
    assert [plan.recall for plan in plans] == sorted(p.recall for p in plans)
    assert plans[0].recall == pytest.approx(0.226)  # 1 万/簇状/nprobe=1，与报告 §3 一致
    assert plans[-1].recall == pytest.approx(1.0)


def test_candidates_cover_the_grid_and_honour_pinned_axes():
    """默认 2 个暴力计划 + 2 × 5 个 IVF 计划；钉住某一轴就只留那一条。"""
    plans = cost.candidates(n_live=10_000, selectivity=0.5, k=10, oversample=4, nlist=256)
    assert len(plans) == 12
    assert [plan.key() for plan in plans][:2] == [("brute", "post", None, None),
                                                  ("brute", "pre", None, None)]
    assert {plan.nprobe for plan in plans if plan.backend == "ivf"} == {1, 4, 16, 64, 256}

    only_pre = cost.candidates(n_live=10_000, selectivity=0.5, k=10, oversample=4,
                               filter_mode="pre")
    assert {plan.filter_mode for plan in only_pre} == {"pre"}

    pinned = cost.candidates(n_live=10_000, selectivity=0.5, k=10, oversample=4,
                             backend="ivf", nprobe=8)
    assert [plan.key() for plan in pinned] == [("ivf", "post", 256, 8), ("ivf", "pre", 256, 8)]

    # nlist 比网格里的值还小时，网格要截到 nlist（不能出现 nprobe > nlist 的计划）
    small = cost.candidates(n_live=100, selectivity=0.5, k=3, oversample=4, nlist=16)
    assert {plan.nprobe for plan in small if plan.backend == "ivf"} == {1, 4, 16}


def test_estimate_on_an_empty_library_has_no_preference():
    """空库：所有计划的估计都是 0 ms / 召回 1.0（没有东西可扫，也没有东西可漏）。"""
    plans = cost.candidates(n_live=0, selectivity=1.0, k=10, oversample=4)
    assert {plan.milliseconds for plan in plans} == {0.0}
    assert {plan.recall for plan in plans} == {1.0}


def test_estimate_rejects_unknown_backend_or_mode():
    with pytest.raises(ValueError, match="backend"):
        cost.estimate(backend="hnsw", filter_mode="post", n_live=10, selectivity=1.0,
                      k=1, oversample=4)
    with pytest.raises(ValueError, match="filter_mode"):
        cost.estimate(backend="brute", filter_mode="sideways", n_live=10, selectivity=1.0,
                      k=1, oversample=4)
    with pytest.raises(ValueError, match="nprobe"):
        cost.estimate(backend="ivf", filter_mode="post", n_live=10, selectivity=1.0,
                      k=1, oversample=4, nlist=4, nprobe=5)
    with pytest.raises(ValueError, match="nprobe"):
        cost.estimate(backend="ivf", filter_mode="post", n_live=10, selectivity=1.0,
                      k=1, oversample=4, nlist=4)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_optimizer_cost.py -k "defaults or tables or rounds or trade or full_scan or probe_grid or candidates or empty_library or rejects"`

Expected: FAIL — `AttributeError: module 'sentidb.optimizer.cost' has no attribute 'DEFAULT_NLIST'`（第一条就会红）

- [ ] **Step 3: 实现 `Plan` / `estimate` / `candidates`**

在 `src/sentidb/optimizer/cost.py` 的 import 区，把 `from sentidb.query import ...` 换成：

```python
# 执行层的三个名字直接引用（不抄一遍）：`_POST_ROUNDS` 是后过滤的轮数预算，
# `_positive_int` 是"≥1 的整数"这条规则的**那一处**实现（`k` / `nlist` / `nprobe` 的
# 校验口径必须与执行器逐字相同，各写一份迟早在某个边界上分开）。
from sentidb.query import FILTER_MODES, _POST_ROUNDS, _positive_int
```

在 `RECALL_DISTRIBUTION = "structured"` **之后**加入：

```python
# IVF 的执行期默认值：与 `IVFIndex.__init__` 的形参默认值是同一个数（256 / 8），
# 但两者互不依赖——查询路径永远显式传值，`IVFIndex` 的默认只服务于直接构造它的调用方
# （例如 P5 的实验脚本）。这一处是本模块的默认值；`db` 从本模块 import 它，
# 所以"256"在库里只有一个定义。
DEFAULT_NLIST = 256
DEFAULT_NPROBE = 8
```

在文件**末尾**追加：

```python
@dataclass(frozen=True)
class Plan:
    """一个候选执行计划 + 模型对它的估计。

    `backend` / `filter_mode` / `nlist` / `nprobe` 是**计划的身份**（`key()`），
    `milliseconds` / `recall` / `rounds` 是估计。两者放在同一个对象里，是因为"选计划"
    就是"比较这些估计"——拆成两个对象只会让调用方自己配对，而配错一次就是选错计划。
    """

    backend: str
    filter_mode: str
    nlist: int | None
    nprobe: int | None
    milliseconds: float
    recall: float
    rounds: int

    def key(self) -> tuple:
        """计划的身份（比较与排序都用它，**不含估计值**）。"""
        return (self.backend, self.filter_mode, self.nlist, self.nprobe)

    def to_text(self) -> str:
        """一行中文：`post+brute` / `pre+ivf(nlist=256, nprobe=16)`。"""
        if self.backend == "brute":
            return f"{self.filter_mode}+brute"
        return f"{self.filter_mode}+ivf(nlist={self.nlist}, nprobe={self.nprobe})"

    def to_dict(self) -> dict:
        """`EXPLAIN` 与查询结果里的形状（JSON 可序列化；估计值按显示精度取整）。"""
        return {
            "backend": self.backend,
            "filter_mode": self.filter_mode,
            "nlist": self.nlist,
            "nprobe": self.nprobe,
            "estimated_ms": round(self.milliseconds, 3),
            "estimated_recall": round(self.recall, 4),
            "rounds": self.rounds,
            "text": self.to_text(),
        }


def _rounds(selectivity: float, oversample: int) -> int:
    """后过滤要翻几轮：第 r 轮的候选量是 `k·oversample·2^(r-1)`，期望通过数是它的
    `selectivity` 倍；够 k 就收手，即 `selectivity·oversample·2^(r-1) ≥ 1`。取最小的 r，
    上限是执行器的轮数（`POST_ROUNDS`，与 `candidate_schedule` 同步）。

    `selectivity=0` 时取到上限而不是死循环——"谓词一条都不命中"是完全合法的输入
    （`timestamp < 0` 就长这样）。
    """
    rounds = 1
    while rounds < POST_ROUNDS and selectivity * oversample * 2 ** (rounds - 1) < 1.0:
        rounds += 1
    return rounds


def _post_recall(selectivity: float, k: int, oversample: int, pool: float) -> float:
    """后过滤的召回估计：**均匀独立假设**下的"候选够不够 k 条"。

    后过滤最多取 `k·oversample·2^(POST_ROUNDS-1)` 条候选（且不超过候选池 `pool`），
    通过的期望条数是"候选量 × 选择率"；不够 k 就按比例估计能拿回多少。

    这条假设**确实会错**：候选不是随机的，而是"相似度最高的那几条"；当谓词与相似度相关时
    （例如按来源筛，而来源与话题相关）真实召回会与它偏离。方向是**宁可偏保守**：
    低估 post 的召回 → 更容易选到 pre（更慢但不会漏），而不是悄悄漏召回。
    """
    budget = min(k * oversample * 2 ** (POST_ROUNDS - 1), pool)
    return min(1.0, selectivity * budget / k)


def _doc_read_ms(count: float) -> float:
    """读 `count` 条文档的成本：每条都按 `MASK_MS_PER_DOC` 计。

    这条开销出现在三处，**必须都算上**——漏掉任何一处，模型都会系统性偏向"少读文档"的那个
    计划，而"读不读文档"正是 pre 与 post 之间最实在的差别：

    * `pre + brute` 建全库掩码：读**每一条**存活文档（`mask_from_callable` 逐行 `read_doc`）；
    * `post`：每轮把取回的候选逐条读出来判谓词（`pass_candidates_from_callable` 里那句
      `read_doc(doc_id)`）；
    * `pre + ivf`：把被探测桶里的**全部**向量当候选逐条读（`_prefilter` 的 ivf 分支把整个
      候选池交给 `passing_candidates`）。

    **近似之处**：多轮 post 会重复读同一批候选，这里只算一轮，所以 post 的文档读取成本在多轮
    时被低估——方向是"对 post 略偏乐观"，与模型其他部分的保守方向相反，如实记在"已知的取舍"里。
    """
    return MASK_MS_PER_DOC * count


def _probe_grid(nlist: int, pinned: int | None) -> tuple:
    """nprobe 的候选取值：P5 实测过的那几个**比值**（`IVF_PROBE_GRID`），截到 `nlist`。

    钉了 nprobe 就只留那一个（并且校验 ≤ nlist——那是一个真实的参数错误，不是计划问题）。
    """
    if pinned is not None:
        value = _positive_int(pinned, "nprobe")
        if value > nlist:
            raise ValueError(
                f"nprobe（{value}）不能大于 nlist（{nlist}）：一共只有 {nlist} 个桶可扫")
        return (value,)
    return tuple(sorted({min(step, nlist) for step in IVF_PROBE_GRID}))


def estimate(*, backend: str, filter_mode: str, n_live: int, selectivity: float,
             k: int, oversample: int, nlist: int = DEFAULT_NLIST,
             nprobe: int | None = None) -> Plan:
    """估计一个具体计划的 `(延迟 ms, 召回, 后过滤轮数)`，返回带估计值的 `Plan`。

    **这是本模块唯一的估计入口**：`candidates` 枚举计划空间时逐个调它，所以"模型算一次"
    与"选一次计划"不可能各走一套（把本函数换成假的实现，选择就必须跟着变，见
    `tests/test_db.py::test_the_choice_follows_the_cost_model_not_a_hardcoded_table`）。

    两个维度各自的算法：

    * **延迟** = "扫向量的钱" + "读文档的钱"（`_doc_read_ms`），两笔都算：
      向量那一笔——暴力是每向量成本 × 扫描行数，且 `post` 每一轮都要做一次全量点积再排序
      （`BruteForceIndex.search` 没有"只算前 N 行"这回事），所以乘轮数；`pre` 只给命中的行
      打分。IVF 是每次查询固定开销 + 每向量成本 × `n_live × nprobe / nlist`。
      文档那一笔——`pre + brute` 建掩码要读全库，`post` 读取回的候选，`pre + ivf` 读整个
      候选池。**两笔都算上很重要**：只算向量那一笔，模型会系统性偏向"少读文档"的计划
      （典型症状是让"全扫的 pre+ivf"看起来比 `pre+brute` 便宜，而它其实读了同样多的文档）。
    * **召回**：暴力是精确的（它是 P5 全部 recall 数字的分母），会让它漏的只有 `post` 的
      **候选预算**；IVF 再乘上 P5 实测的 `recall_at(scan_ratio)`。
    """
    if backend not in PLAN_BACKENDS:
        raise ValueError(
            f"未知的检索后端 backend：{backend!r}（可选 {' / '.join(PLAN_BACKENDS)}；"
            f"'auto' 属于查询参数，要在门面层解析掉，不该走到这里）")
    if filter_mode not in PLAN_FILTER_MODES:
        raise ValueError(
            f"未知的过滤模式 filter_mode：{filter_mode!r}"
            f"（可选 {' / '.join(PLAN_FILTER_MODES)}）")
    nlist = _positive_int(nlist, "nlist")
    if backend == "ivf":
        if nprobe is None:
            raise ValueError("ivf 计划必须给出 nprobe（候选取值由 `_probe_grid` 提供）")
        nprobe = _positive_int(nprobe, "nprobe")
        if nprobe > nlist:
            raise ValueError(
                f"nprobe（{nprobe}）不能大于 nlist（{nlist}）：一共只有 {nlist} 个桶可扫")
    k = _positive_int(k, "k")
    oversample = _positive_int(oversample, "oversample")
    if n_live < 0:
        raise ValueError(f"n_live 不能为负，收到 {n_live!r}")
    if n_live == 0:
        # 空库：没有东西可扫、也没有东西可漏。所有候选计划的估计都相同（0 ms / 召回 1.0），
        # 于是选择退化成按计划名的固定顺序（`plan.choose` 的 tie-break）——与改造前的默认值
        # 一致（post+brute）。与其让曲线表在 0 条上给出"nprobe=1 召回 0.226"这种没有意义的
        # 数，不如在这里把话说清楚。
        return Plan(backend=backend, filter_mode=filter_mode,
                    nlist=nlist if backend == "ivf" else None,
                    nprobe=nprobe if backend == "ivf" else None,
                    milliseconds=0.0, recall=1.0, rounds=1)

    selectivity = min(1.0, max(0.0, float(selectivity)))
    rounds = _rounds(selectivity, oversample)
    # 后过滤最多取回这么多候选（不超过候选池）：文档读取成本按它算
    budget = min(k * oversample * 2 ** (POST_ROUNDS - 1), n_live)
    if backend == "brute":
        pool = float(n_live)
        if filter_mode == "post":
            # 每一轮都要做一次**全量**点积再排序（`BruteForceIndex.search` 没有"只算前 N 行"
            # 这回事），所以乘轮数；读文档只发生在取回的候选上
            milliseconds = (BRUTE_MS_PER_VEC * n_live * rounds
                            + _doc_read_ms(min(budget, pool)))
        else:
            # 先建全库掩码（读每一条文档），再只给命中的行打分
            milliseconds = (_doc_read_ms(n_live)
                            + BRUTE_MS_PER_VEC * selectivity * n_live)
        vector_recall = 1.0
    else:
        scanned = n_live * nprobe / nlist
        pool = float(scanned)
        unit = IVF_FIXED_MS + IVF_MS_PER_VEC * scanned
        if filter_mode == "post":
            milliseconds = unit * rounds + _doc_read_ms(min(budget, pool))
        else:
            # pre + ivf 把探测到的桶**整个**当候选池逐条读（不看选择性）
            milliseconds = unit + _doc_read_ms(pool)
        vector_recall = recall_at(nprobe / nlist, n_live)

    if filter_mode == "post":
        recall = vector_recall * _post_recall(selectivity, k, oversample, pool)
    else:
        recall = vector_recall
    return Plan(backend=backend, filter_mode=filter_mode,
                nlist=nlist if backend == "ivf" else None,
                nprobe=nprobe if backend == "ivf" else None,
                milliseconds=milliseconds, recall=recall, rounds=rounds)


def candidates(*, n_live: int, selectivity: float, k: int, oversample: int,
               nlist: int = DEFAULT_NLIST, backend: str | None = None,
               filter_mode: str | None = None, nprobe: int | None = None) -> list:
    """枚举计划空间：`{brute, ivf × nprobe 网格} × {post, pre}`。

    `backend` / `filter_mode` / `nprobe` 给上时**只留**那一条：这就是调试开关的语义——
    用户指定的是**计划空间的限制**，不是"绕过优化器直接执行"。于是 `EXPLAIN` 永远是真实的：
    它解释的正是这次真正会被执行的计划（哪怕那个计划是用户钉死的，理由里也会写出来）。

    顺序固定（先 post 后 pre、再暴力后 IVF、nprobe 升序），同一个输入永远给出同一个列表
    ——`EXPLAIN` 的输出要能直接对拍。
    """
    nlist = _positive_int(nlist, "nlist")
    if backend is not None and backend not in PLAN_BACKENDS:
        raise ValueError(
            f"未知的检索后端 backend：{backend!r}（可选 {' / '.join(PLAN_BACKENDS)}）")
    if filter_mode is not None and filter_mode not in PLAN_FILTER_MODES:
        raise ValueError(
            f"未知的过滤模式 filter_mode：{filter_mode!r}"
            f"（可选 {' / '.join(PLAN_FILTER_MODES)}）")
    grid = _probe_grid(nlist, nprobe)
    plans = []
    for mode in PLAN_FILTER_MODES:
        if filter_mode is not None and mode != filter_mode:
            continue
        if backend is None or backend == "brute":
            plans.append(estimate(backend="brute", filter_mode=mode, n_live=n_live,
                                  selectivity=selectivity, k=k, oversample=oversample,
                                  nlist=nlist))
        if backend is None or backend == "ivf":
            for probe in grid:
                plans.append(estimate(backend="ivf", filter_mode=mode, n_live=n_live,
                                      selectivity=selectivity, k=k, oversample=oversample,
                                      nlist=nlist, nprobe=probe))
    return plans
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_optimizer_cost.py && python -m pytest -q`

Expected: 新测试 10 passed（本文件合计 15 passed）；全量 `676 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/optimizer/cost.py tests/test_optimizer_cost.py
git commit -m "feat(optimizer): 计划对象与二维代价估计（速度 × 召回），计划空间对齐 P5 的 nprobe 网格"
```

---

## Task 6: `plan.py` —— 在二维平面上选计划，并给出可核对的理由

**规则一句话**：先按召回目标划一条线，在达标的那半边里挑估计最快的。为什么不是加权求和——加权需要一个"召回换毫秒"的汇率，而那个汇率**没有任何实测依据**；定一个召回下限则不需要汇率，它是可以直接对用户复述的承诺。

**Files:**
- Create: `src/sentidb/optimizer/plan.py`
- Test: `tests/test_optimizer_plan.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_optimizer_plan.py`：

```python
"""计划选择：规则是否成立、理由里的数字是否来自模型、以及各种边界是否说清楚了。

"为什么这么选"是本层的**交付物之一**（spec §5.2："`EXPLAIN` 能说出'为什么选它'，
且理由可被数据验证"）。所以这里除了断言选中的计划，还要断言理由里出现的数字与模型算出来的
一致——理由要是模板里写死的，这些用例会红。
"""

from __future__ import annotations

import pytest

from sentidb.optimizer import cost, plan

# 一个"千条级、真实规模"的库：模型在这一档上的取舍最接近演示场景
N_LIVE = 1_460
K = 10
OVERSAMPLE = 4


def test_choose_prefers_the_fastest_eligible_plan():
    """没有任何过滤条件时选 post+brute：它估计最快，而且估计召回是 1.0。"""
    choice = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE)

    assert choice.plan.key() == ("brute", "post", None, None)
    assert choice.plan.recall == 1.0
    assert choice.recall_target == cost.DEFAULT_RECALL_TARGET
    assert "post+brute" in choice.reason and "估计最快" in choice.reason


def test_choose_drops_a_fast_plan_that_misses_the_recall_target():
    """选择性高的谓词：post 的候选预算不够，**宁可慢也要不漏**——选 pre+brute。

    这一档里 pre 连延迟都更省（掩码的钱 < 四轮全量扫描），所以两条判据同向；
    真正的"为了召回牺牲速度"在 IVF 那一侧（见下一个用例）。
    """
    choice = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE)

    assert choice.plan.key() == ("brute", "pre", None, None)
    assert choice.plan.recall == 1.0
    assert any("post+brute" in note and "0.640" in note for note in choice.notes), choice.notes


def test_choose_takes_the_approximate_index_when_it_is_good_enough():
    """十万级库：IVF 的 `nprobe=16` 在 P5 里就有 0.905 的召回，目标线放它过关——就该用它。

    **这才是"二维代价"的意义**：关系库里没有"用索引会算错"这回事；这里用近似索引要过一个
    召回下限，过了就该用，而它比暴力快一个数量级（模型：12.26 ms 对 110.77 ms）。
    """
    choice = plan.choose(n_live=100_000, selectivity=1.0, k=K, oversample=OVERSAMPLE)

    assert choice.plan.backend == "ivf"
    assert choice.plan.nprobe == 16
    assert choice.plan.recall >= choice.recall_target
    brute = [item for item in choice.candidates
             if item.backend == "brute" and item.filter_mode == "post"][0]
    assert choice.plan.milliseconds < brute.milliseconds


def test_a_tighter_recall_target_pushes_the_choice_back_to_the_exact_plan():
    """同一个库、同一个查询，只把召回目标从 0.90 提到 0.99：改选暴力（精确）。

    十万级的 P5 曲线在 `nprobe=64` 时召回 0.970——过得了 0.90，过不了 0.99；
    而唯一能到 1.0 的 IVF 配置是全扫（比暴力还慢）。所以目标线一动，选择就翻。
    """
    loose = plan.choose(n_live=100_000, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                        recall_target=0.90)
    strict = plan.choose(n_live=100_000, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                         recall_target=0.99)

    assert loose.plan.backend == "ivf"
    assert strict.plan.backend == "brute"
    assert any("低于目标" in note for note in strict.notes)


def test_the_reason_names_the_numbers_it_used():
    """理由里的数字必须来自模型本身（不是模板里写死的）。"""
    choice = plan.choose(n_live=N_LIVE, selectivity=0.4, k=K, oversample=OVERSAMPLE)

    assert f"{choice.plan.milliseconds:.2f} ms" in choice.reason
    assert f"{choice.plan.recall:.3f}" in choice.reason
    assert f"{choice.recall_target:.2f}" in choice.reason


def test_choose_falls_back_to_the_highest_recall_when_nothing_is_eligible():
    """没有计划达标时**不报错**：取估计召回最高的那个，并如实说明它也没达标。"""
    choice = plan.choose(n_live=10_000, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                         backend="ivf", nprobe=1, recall_target=0.9)

    assert choice.plan.recall == pytest.approx(0.226)
    assert choice.plan.recall < choice.recall_target
    assert "没有任何候选计划达到召回目标" in choice.reason
    assert any("也没达标" in note for note in choice.notes)


def test_pinned_axes_restrict_the_plan_space_and_are_reported():
    """调试开关限制的是**计划空间**，不是"绕过优化器"：选出来的仍走同一套规则，且被说明。"""
    choice = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE,
                         filter_mode="post")

    assert choice.plan.filter_mode == "post"
    assert all(item.filter_mode == "post" for item in choice.candidates)
    assert any("filter_mode=post 是你指定的" in note for note in choice.notes)


def test_choose_is_deterministic_and_handles_the_empty_library():
    """同一个输入永远给同一个计划；空库退化成 post+brute（改造前的默认值）。"""
    first = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE)
    second = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE)
    assert first.plan.key() == second.plan.key()
    assert first.reason == second.reason
    assert [item.key() for item in first.candidates] == \
           [item.key() for item in second.candidates]

    empty = plan.choose(n_live=0, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    assert empty.plan.key() == ("brute", "post", None, None)
    assert empty.plan.milliseconds == 0.0


def test_recall_target_is_validated():
    for bad in (0.0, -0.1, 1.1, None, True, "0.9"):
        with pytest.raises(ValueError, match="recall_target"):
            plan.choose(n_live=10, selectivity=1.0, k=1, oversample=4, recall_target=bad)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_optimizer_plan.py`

Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.optimizer.plan'`

- [ ] **Step 3: 实现 `Choice` 与 `choose`**

创建 `src/sentidb/optimizer/plan.py`：

```python
"""挑计划：在"速度 ↔ 召回"二维平面上做一次可解释的选择。

规则只有一句话：**先按召回目标划一条线，再在达标的那半边里挑估计最快的**。

为什么是"先约束召回、再优化延迟"，而不是"给两个目标加权"：加权需要一个把召回换算成毫秒的
汇率，而那个汇率**没有任何实测依据**（P5 给的是"某个 nprobe 下 recall 与延迟各是多少"，
不是"少一个百分点的召回值多少毫秒"）。定一个召回下限则不需要汇率：它是一句可以直接对用户
复述的承诺——"这次查询的估计召回不低于 0.90"。把目标做成参数而不是常数，是为了让这条线的
位置**可调、可测**（`scripts/experiment_planner.py` 就是拿它做对比实验的）。

**没有达标计划时不报错**：挑估计召回最高的那个（并列取最快的），并在 `notes` 里如实写明
"没有计划达到目标"。拒绝执行才是更坏的选择——用户要的是结果，而"质量没达标"可以连同结果
一起交代。这条在演示里真的会发生：把 `recall_target` 调到 0.99、同时钉住 `--backend ivf
--nprobe 1`，就是"你要的那个计划达不到你要的质量"。
"""

from __future__ import annotations

from dataclasses import dataclass

from sentidb.optimizer import cost


@dataclass(frozen=True)
class Choice:
    """选计划的结果：选中的计划 + 全部候选 + 一句可核对的中文理由。"""

    plan: cost.Plan
    candidates: tuple
    recall_target: float
    reason: str
    notes: tuple                    # 额外要如实说出来的话（强制开关、没达标、曲线来源…）

    def to_dict(self) -> dict:
        """`EXPLAIN` / 查询结果里的形状（JSON 可序列化；候选按"能达标 + 快"排序）。"""
        return {
            "plan": self.plan.to_dict(),
            "reason": self.reason,
            "notes": list(self.notes),
            "recall_target": self.recall_target,
            "candidates": [
                dict(item.to_dict(),
                     eligible=item.recall >= self.recall_target,
                     verdict=_verdict(item, self.plan, self.recall_target))
                for item in self.candidates
            ],
        }


def _verdict(item: cost.Plan, chosen: cost.Plan, target: float) -> str:
    """每个候选计划的一句话说明——`EXPLAIN` 表里的那一列，让理由可以逐行核对。"""
    if item.key() == chosen.key():
        return "选中" + ("（达标里最快）" if item.recall >= target else "（估计召回最高）")
    if item.recall < target:
        return f"召回 {item.recall:.3f} < 目标 {target:.2f}"
    return f"达标但慢 {item.milliseconds - chosen.milliseconds:.2f} ms"


def _validated_target(value) -> float:
    """召回目标必须是 `(0, 1]` 里的数：0 会让"达标"失去意义，>1 则永远没有计划达标。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"recall_target 必须是 (0, 1] 里的数，收到 {value!r}")
    target = float(value)
    if not 0.0 < target <= 1.0:
        raise ValueError(f"recall_target 必须落在 (0, 1]，收到 {value!r}")
    return target


def choose(*, n_live: int, selectivity: float, k: int, oversample: int,
           nlist: int = cost.DEFAULT_NLIST,
           recall_target: float = cost.DEFAULT_RECALL_TARGET,
           backend: str | None = None, filter_mode: str | None = None,
           nprobe: int | None = None) -> Choice:
    """在候选计划里选一个，并给出"为什么是它"。

    两步，都不需要"召回换毫秒"的汇率：

    1. **达标集合** = 估计召回 ≥ `recall_target` 的那些；在集合内取估计延迟最小的
       （并列取估计召回更高的，再并列按计划名——同一个输入永远给出同一个计划）；
    2. 一个都不达标时，取估计召回最高的（并列取最快的），并在 `notes` 里说明"没有计划
       达到目标"。

    `recall_target` 这里收的是**真正的数**（`None` 的含义"用默认值"由门面层解析掉）：
    两处都接受 None 的话，"没给"与"给错了"就会长成同一句话。
    """
    target = _validated_target(recall_target)
    pool = cost.candidates(n_live=n_live, selectivity=selectivity, k=k, oversample=oversample,
                           nlist=nlist, backend=backend, filter_mode=filter_mode,
                           nprobe=nprobe)
    eligible = [item for item in pool if item.recall >= target]
    if eligible:
        chosen = min(eligible, key=lambda item: (item.milliseconds, -item.recall, item.key()))
        reason = (f"达标（估计召回 ≥ {target:.2f}）的计划里 {chosen.to_text()} 估计最快"
                  f"（{chosen.milliseconds:.2f} ms，估计召回 {chosen.recall:.3f}）")
    else:
        chosen = min(pool, key=lambda item: (-item.recall, item.milliseconds, item.key()))
        reason = (f"没有任何候选计划达到召回目标 {target:.2f}；"
                  f"选估计召回最高的 {chosen.to_text()}"
                  f"（{chosen.recall:.3f}，估计 {chosen.milliseconds:.2f} ms）")

    notes = []
    short = [item for item in pool if item.recall < target]
    if eligible and short:
        # 把"差一点就被选上的那个"写出来：它是"为什么没选更快的计划"的答案
        best_short = max(short, key=lambda item: (item.recall, -item.milliseconds, item.key()))
        notes.append(
            f"{best_short.to_text()} 的估计召回 {best_short.recall:.3f} 低于目标 {target:.2f}，"
            f"所以没选它（它估计 {best_short.milliseconds:.2f} ms，"
            f"{'更快' if best_short.milliseconds < chosen.milliseconds else '更慢'}）")
    if not eligible:
        notes.append(f"已选的计划本身也没达标（{chosen.recall:.3f} < {target:.2f}）："
                     f"这是当前计划空间里能给出的最高估计召回")
    notes.append(f"召回曲线来源：{cost.curve_note(n_live)}")
    for axis, value in (("backend", backend), ("filter_mode", filter_mode),
                        ("nprobe", nprobe)):
        if value is not None:
            notes.append(f"{axis}={value} 是你指定的（调试开关）：计划空间被限制在这一条上，"
                         f"但选出来的计划仍然走同一套规则")

    ordered = tuple(sorted(pool, key=lambda item: (item.recall < target, item.milliseconds,
                                                   -item.recall, item.key())))
    return Choice(plan=chosen, candidates=ordered, recall_target=target,
                  reason=reason, notes=tuple(notes))
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_optimizer_plan.py && python -m pytest -q`

Expected: 新测试 8 passed；全量 `684 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/optimizer/plan.py tests/test_optimizer_plan.py
git commit -m "feat(optimizer): 计划选择（召回目标 + 最快达标），理由里的数字全部来自模型"
```

---

## Task 7: `SentiDB.explain()` —— 真实的计划选择，不是把写死的选择打印一遍

**为什么 `explain` 与 `query` 一定要共用一处**：设计文档 §8 风险 3 点名了这件事（"形与实一起长"）。做法是把"参数归一 + 选择率估计 + 选计划"抽成 `_resolve_plan`，`query` 与 `explain` 都调它——于是"EXPLAIN 说的"与"实际执行的"不可能分叉，而且这条不变量有一个**变异用例**盯着（Step 1 的最后一条）。

**Files:**
- Modify: `src/sentidb/db.py`（import 区、`_normalize_query`、`_resolve_plan`、`_selectivity_of`、`_event_fraction`、`_statistics_summary`、`_require_query_subject`、`explain`）
- Test: `tests/test_db.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_db.py`：

```python
# ---- 线 2：explain（真实的计划选择）----
#
# 这一组对着 spec §8 风险 3："EXPLAIN 必须建立在真实的计划选择之上，不做'把写死的选择
# 打印一遍'的假 EXPLAIN"。所以除了断言输出形状，还有一条**变异用例**：把代价模型换成
# "ivf 永远最便宜"的假实现，选中的计划必须跟着变成 ivf——写死一张表的话它必红。


@pytest.fixture
def analyzed(data_dir, keyword_embedding):
    """一个有统计信息的 200 条库：4 个来源各 50 条，时间戳逐条 +10 秒。

    200 这个规模不是随手挑的：它要**大于后过滤的候选上限** `k·oversample·2^(POST_ROUNDS-1)`
    （k=5 时是 160），这样 post 的"读候选文档"成本才小于"读全库"，两种模式在同一档上才有
    真正的取舍（规模小于 160 时 post 与 pre 的工作量完全相同，模型给的是同一个估计）。
    """
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        for index in range(200):
            source = ("weibo", "zhihu", "bilibili", "xhs")[index % 4]
            db.add(QUAKE_TEXTS[index % len(QUAKE_TEXTS)], source,
                   BASE_TS + index * 10, sweep_every=0)
        db.analyze()
        yield db


def test_explain_returns_the_plan_costs_and_reason(analyzed):
    payload = analyzed.explain("地震", k=5)

    assert payload["plan"]["backend"] == "brute"
    assert payload["plan"]["filter_mode"] == "post"
    assert payload["plan"]["estimated_recall"] == 1.0
    assert payload["plan"]["text"] == "post+brute"
    assert payload["recall_target"] == DEFAULT_RECALL_TARGET
    assert payload["reason"] and "估计最快" in payload["reason"]
    assert payload["statistics"]["state"] == "fresh"
    assert payload["selectivity"]["value"] == 1.0
    # 候选表里每一条都要有"为什么不是它"的判词，否则 EXPLAIN 就只是把候选列一遍
    assert len(payload["candidates"]) == 12
    assert all(item["verdict"] for item in payload["candidates"])
    # 12 条候选里只有 4 条达标：两个暴力计划（召回都是 1.0）+ 两个"全扫"的 IVF 计划
    # （1 万/簇状曲线在 nprobe=64 时召回 0.876 < 0.9，要 nprobe=256 才够）——这个数字
    # 会随着模型变化，所以它是"模型真的在算"的证据，不是装饰
    assert sum(1 for item in payload["candidates"] if item["eligible"]) == 4


def test_a_selective_predicate_makes_the_planner_pick_pre(analyzed):
    """200 条库里只有一个 doc_id 命中：post 的候选预算不够（估计召回 0.16），改选 pre。

    手算（`n_live=200`、`k=5`、`oversample=4`、`POST_ROUNDS=4`）：候选上限
    `5·4·8 = 160`（小于候选池 200），期望通过 `0.005 × 160 = 0.8` 条 < k=5，
    于是 post 的估计召回 = `min(1, 0.005×160/5) = 0.16` —— 被召回目标挡住。
    pre 的估计召回是 1.0，估计延迟也更低（读全库 200×2.40e-3 + 给 1 条打分 ≈ 0.481 ms，
    对比 post 的 4 轮全量扫描 + 读 160 条候选 = 4×0.22 + 0.384 ≈ 1.264 ms）。

    这条用例钉的是"选择率真的进了模型"：把统计信息拿掉（选择率退回 1.0）它就会翻成 post
    ——下一行那个 `doc_id >= 0` 的对照正是这个。
    """
    tight = analyzed.explain("地震", k=5, where="doc_id = 0")
    loose = analyzed.explain("地震", k=5, where="doc_id >= 0")

    assert tight["selectivity"]["value"] == pytest.approx(1 / 200)
    assert tight["plan"]["filter_mode"] == "pre"
    assert any("post+brute" in note and "0.160" in note for note in tight["notes"])
    assert loose["selectivity"]["value"] == pytest.approx(1.0)
    assert loose["plan"]["filter_mode"] == "post"


def test_the_choice_follows_the_cost_model_not_a_hardcoded_table(analyzed, monkeypatch):
    """把代价模型换成"ivf 永远最便宜"，选择必须跟着变（spec §8 风险 3 的变异用例）。"""
    import dataclasses

    from sentidb.optimizer import cost as cost_mod

    real = cost_mod.estimate

    def fake(**kwargs):
        item = real(**kwargs)
        if item.backend == "ivf":
            return dataclasses.replace(item, milliseconds=0.001, recall=1.0)
        return dataclasses.replace(item, milliseconds=999.0)

    monkeypatch.setattr(cost_mod, "estimate", fake)
    payload = analyzed.explain("地震", k=5)

    assert payload["plan"]["backend"] == "ivf"
    assert payload["plan"]["estimated_ms"] == 0.001


def test_explain_does_not_need_an_embedding_model(data_dir, keyword_embedding):
    """计划只取决于（存活条数、选择率、k），与查询向量无关——所以 explain 不需要模型。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS, sweep_every=0)

    with SentiDB(data_dir) as reopened:              # 不传 embedding
        payload = reopened.explain("地震", k=1)
        assert payload["plan"]["backend"] == "brute"
        with pytest.raises(RuntimeError, match="需要 Embedding 模型"):
            reopened.query("地震", k=1)


def test_explain_validates_the_same_arguments_as_query(analyzed):
    """`explain` 的参数契约与 `query` **逐字相同**：同一句话、同一类错误。

    互斥那句的文案是"文档级谓词重复"（Task 12 的缺陷修复 `1aa4081` 定下的口径，
    `db.query` 的 docstring 里写得很清楚），**不是**"互斥"——照着旧印象写断言会在这里红。
    """
    from sentidb.query import QueryFilters

    with pytest.raises(ValueError, match="text 与 vector 二选一"):
        analyzed.explain(k=1)
    with pytest.raises(ValueError, match="text 与 vector 二选一"):
        analyzed.explain("地震", vector=[0.1] * 8, k=1)
    with pytest.raises(ValueError, match="文档级谓词重复"):
        analyzed.explain("地震", where="source = 'weibo'",
                         filters=QueryFilters(sources=("weibo",)), k=1)
    with pytest.raises(ValueError, match="recall_target"):
        analyzed.explain("地震", k=1, recall_target=0.0)
    with pytest.raises(ValueError, match="backend"):
        analyzed.explain("地震", k=1, backend="hnsw")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_db.py -k "explain"`

Expected: FAIL — `AttributeError: 'SentiDB' object has no attribute 'explain'`；且 `DEFAULT_RECALL_TARGET` 尚未 import（`NameError`）

- [ ] **Step 3: 加 import 与共用的参数归一**

在 `src/sentidb/db.py` 的 import 区把 Task 3 加的那一行扩成：

```python
# 优化器（线 2）：统计信息 / 代价模型 / 计划选择。按**模块**引用而不是 from-import
# 具体函数，是为了让调用点自己说出"这是谁算的"（也便于测试用 monkeypatch 换掉模型）。
from sentidb.optimizer import plan as optimizer_plan
from sentidb.optimizer import stats as optimizer_stats
from sentidb.optimizer.cost import DEFAULT_NLIST, DEFAULT_NPROBE, DEFAULT_RECALL_TARGET
```

**两处插入位置要说准，别放错层**：

1. **模块级**函数 `_require_query_subject` 放进文件顶部的模块级辅助函数区（`_doc_id` 的**后面**、
   `class SentiDB` 的**前面**）——它不属于 `SentiDB`，写成类里的缩进会变成一个方法；
2. **三个方法** `_resolve_plan` / `_selectivity_of` / `_event_fraction`（以及
   `_statistics_summary`）放进类里，紧跟在 `_resolve_event_ids` **之后**；
3. `_normalize_query` 放在 `_query_vector` **之前**（同属"查询参数与向量"那一节）。

先写模块级的那一个：

```python
def _require_query_subject(text, vector) -> None:
    """`text` 与 `vector` 二选一——`query` 与 `explain` 共用这一句。

    单独抽出来不是因为省两行：`explain` 不需要把文本编码成向量（计划与向量无关），
    但它**必须**与 `query` 收同样形状的参数，否则"EXPLAIN 能跑、query 报错"就会出现，
    而用户照着 EXPLAIN 改参数只会更糊涂。
    """
    if (text is None) == (vector is None):
        raise ValueError(
            "query 需要 text 与 vector 二选一：都给无法确定用哪个，都不给就没有查询向量")
```

然后 `_query_vector` 的开头那一段改成调用它：

```python
    def _query_vector(self, text: str | None, vector):
        """把 `text` / `vector` 归一成一个查询向量（二选一，各校验各的）。

        维度与 NaN/Inf 在这里就拦下：预过滤路径**不经过索引**，若放到 numpy 里报错，
        用户看到的会是一句 `matmul` 的形状错误，而真正的原因是"查询维度和库不一致"。
        零向量的判定留给打分路径（索引与 `score_subset` 用的是同一句话），
        不在这里重复一遍——同一类错误只该有一种措辞。

        二选一那一句由 `_require_query_subject` 提供（`explain` 也用同一句）。
        """
        _require_query_subject(text, vector)
        if vector is None:
```

接着加入 `_normalize_query`（把 `query` 现有的参数校验与条件归一**原样搬过来**，一个字都不改语义）：

```python
    def _normalize_query(self, *, where, filters, backend, filter_mode, k, oversample):
        """`query` 与 `explain` 共用的参数归一：校验 + `where` / `filters` 的解析与互斥。

        返回 `(where, filters, k, oversample)`：`where` 是**已解析**的谓词节点（原来是字符串
        的话），`filters` 一定不是 None。`k` / `oversample` 也在这里校验——两个入口必须给出
        **同一句话**的错误，不然"EXPLAIN 通过、query 报错"就会出现在同一组参数上。

        下面这一大段（含注释）是**逐字**从 `query` 搬过来的，没有改语义：互斥只覆盖
        "文档级谓词"那一半，`min_score` 与 `event_ids` 与 `where` 是正交的合取。
        """
        if backend not in QUERY_BACKENDS:
            raise ValueError(
                f"未知的检索后端 backend：{backend!r}"
                f"（可选 {' / '.join(QUERY_BACKENDS)}）")
        if filter_mode not in QUERY_FILTER_MODES:
            raise ValueError(
                f"未知的过滤模式 filter_mode：{filter_mode!r}"
                f"（可选 {' / '.join(QUERY_FILTER_MODES)}）")
        k = _positive_int(k, "k")
        oversample = _positive_int(oversample, "oversample")

        if filters is None:
            # 没给 filters 时它仍是空条件：`min_score` 与事件过滤就住在这里，空条件的
            # 两样都是 None，即"不设下界、不按事件筛"
            filters = QueryFilters()
        elif not isinstance(filters, QueryFilters):
            raise ValueError(
                f"filters 必须是 QueryFilters，收到 {type(filters).__name__}"
                f"（构造它比手拼字典更安全：字段名写错会当场报错）")
        if where is not None and needs_document_fields(filters):
            raise ValueError(
                "where 与 filters 的文档级谓词重复：sources / time_range 与谓词语言是"
                "**同一个**『文档字段条件』的两种写法，同时给会让『到底按哪个筛』无从判断。"
                "请把文档条件写在 where 里，filters 只留 min_score / event_ids ——"
                "那两样不是文档字段（一个是打分后的门槛、一个是台账解析出的事件归属），"
                "与 where 正交，给了就一定会生效"
            )
        if isinstance(where, str):
            # 语法错误由 parse 抛 ValueError（中文、带列号）**原样往上冒**：这里再包一层
            # 只会把"第 12 列少了引号"这种真正有用的信息埋在一句套话后面
            where = predicate_mod.parse(where)
        elif where is not None:
            # 这里必须另行判 None（而不是让它落进 `elif`）：`where=None` 是最常见的调用
            # 形状——所有既有的 `query(filters=...)` 都长这样，把它当坏参数拦下会让
            # "没给 where"这条本应逐字不变的老路整体炸掉。
            where = self._as_predicate(where)
        return where, filters, k, oversample
```

`QUERY_BACKENDS` / `QUERY_FILTER_MODES` 两个常量放在 `_BACKENDS` 之后：

```python
# 执行器认的后端/过滤模式（不含 "auto"）：`search_similar` 只用这一张表，
# 而 `query` 多一档 "auto" —— 含义是"让优化器选"。
_BACKENDS = ("brute", "ivf")
...
# 查询参数层面允许的取值 = 执行器的那些 + "auto"（交给代价模型选）。
# `search_similar` 那条路**没有谓词这一维**，它的 backend 仍然必须是具体的
# （P5 结论 4 已经给出这个规模下的答案：用暴力），所以不在这里多一档。
QUERY_BACKENDS = ("auto",) + _BACKENDS
QUERY_FILTER_MODES = ("auto",) + FILTER_MODES
```

然后是三个选择相关的私有方法（插在 `_resolve_event_ids` 之后）：

```python
    # ---- 计划选择（线 2）----

    def _resolve_plan(self, *, where, event_ids, backend, filter_mode,
                      nlist, nprobe, k, oversample, recall_target):
        """把（条件 + 参数）变成"这一次要执行哪个计划"——`query` 与 `explain` **共用这一处**。

        设计文档 §8 风险 3 要求 `EXPLAIN` 建立在真实的计划选择之上；共用一个入口是唯一能
        保证这件事的做法（各写一份，"说的"与"做的"迟早分家）。返回 `(choice, selectivity)`，
        其中 `selectivity` 是要如实报告给用户的那一小段信息。

        收的是**已解析**的谓词节点与**已解析**的事件集合（`filters` 本身不进来：这里只需要
        `event_ids` 这一样，把整包条件传进来只会多一个用不到的形参）。

        `recall_target=None` 在这里被解析成默认值：`plan.choose` 只收真正的数
        （见那边的说明），"没给"与"给错了"不该长成同一句话。
        """
        view = self.statistics()
        value, note = self._selectivity_of(where, event_ids, view)
        choice = optimizer_plan.choose(
            n_live=self.storage.count(include_deleted=False),
            selectivity=value, k=k, oversample=oversample,
            nlist=DEFAULT_NLIST if nlist is None else nlist,
            recall_target=(DEFAULT_RECALL_TARGET if recall_target is None
                           else recall_target),
            backend=None if backend == "auto" else backend,
            filter_mode=None if filter_mode == "auto" else filter_mode,
            nprobe=nprobe)
        return choice, {"value": value, "note": note}

    def _selectivity_of(self, where, event_ids, view) -> tuple:
        """估计"谓词 × 事件"命中存活文档的比例，并如实说明它是怎么来的。

        三条边界，各自的理由：
        * **没有可用的统计信息**（没跑过 ANALYZE / 过期 / 读不懂）→ 谓词那一半按 1.0
          （不过滤）。这是**刻意的退化路径**（见 `plan` 的说明）：不认识的东西不改变行为，
          此时计划恰好等于改造前的默认值（post+brute），所以"升级了代码还没跑 ANALYZE"
          的用户行为逐字不变；
        * **自定义谓词对象**（`where` 不是谓词语言的节点，而是调用方自己写的判定对象）→
          同样 1.0：它的内部逻辑无从分析，猜一个小值只会让计划偏向更慢的 `pre`；
        * **事件那一半**用内存里的反向视图精确算（`_event_fraction`），与 `stats.json` 无关。
        两者取 `min`——合取的含义是"既要满足谓词、又要在事件里"。
        """
        stats = view.stats
        if where is None:
            predicate, predicate_note = 1.0, "没有文档级谓词"
        elif stats is None:
            predicate, predicate_note = 1.0, f"统计信息不可用（{view.state}），按不过滤估计"
        elif not isinstance(where, predicate_mod._Base):
            predicate, predicate_note = 1.0, "自定义谓词对象（无法分析），按不过滤估计"
        else:
            predicate = optimizer_stats.estimate_selectivity(where, stats)
            predicate_note = "来源计数 + 时间直方图（and/or 用独立性假设）"
        event_part, event_note = self._event_fraction(event_ids)
        value = min(predicate, event_part)
        note = (f"谓词 {predicate:.3f}（{predicate_note}）× 事件 {event_part:.3f}"
                f"（{event_note}）→ 取 min {value:.3f}")
        return value, note

    def _event_fraction(self, event_ids) -> tuple:
        """已解析事件集合覆盖的存活文档比例（用内存里的反向视图算，不读盘、不重建树）。

        `event_ids=None`（不按事件过滤）→ 1.0；视图为空（打开库后还没重建过树）→ 1.0 并
        注明"事件归属未知"——**不能**返回 0：那会把选择率估成 0，计划无理由地偏向 `pre`，
        而原因（树没建）与这个查询本身毫无关系。
        """
        if event_ids is None:
            return 1.0, "不按事件过滤"
        n_docs = self.storage.count()
        if n_docs == 0 or not self._doc_event:
            return 1.0, "事件归属未知（树还没重建），按不限制估计"
        live = self._live_mask()
        n_live = int(live.sum())
        if n_live == 0:
            return 1.0, "没有存活文档"
        hit = sum(1 for doc_id in range(n_docs)
                  if live[doc_id] and self._canonical_event_of(doc_id) in event_ids)
        return hit / n_live, f"反向视图里命中 {hit} 条"

    def _statistics_summary(self, view) -> dict:
        """统计信息的状态摘要（`EXPLAIN` 与查询结果共用同一份形状）。"""
        stats = view.stats
        return {
            "state": view.state,
            "note": view.note,
            "analyzed_at": None if stats is None else stats.analyzed_at,
            "n_live": None if stats is None else stats.n_live,
            "bins": None if stats is None else stats.bins,
        }
```

最后是公开的 `explain`（放在 `query` **之前**，因为它更"轻"）：

```python
    def explain(self, text: str | None = None, *, vector=None, k: int = 10,
                where=None, filters: QueryFilters | None = None,
                backend: str = "auto", filter_mode: str = "auto",
                oversample: int = 4, nlist: int | None = None, nprobe: int | None = None,
                recall_target: float | None = None) -> dict:
        """`EXPLAIN`：输出**这次查询会用的计划**、代价估计与选择理由。

        它必须建立在**真实的计划选择**之上（设计文档 §8 风险 3）：这里调的就是 `query`
        将要调的那一个 `_resolve_plan`，参数也由同一个 `_normalize_query` 备好。所以
        "EXPLAIN 说的"与"实际执行的"不可能是两件事——`tests/test_db.py` 里有一条用例专门
        钉住这一点，另有一条变异用例把代价模型换掉、断言选择跟着变。

        **不需要 Embedding 模型**：计划只取决于（存活条数、谓词选择率、k、召回目标），与
        查询向量无关；`text` / `vector` 仍要二选一，那是**参数契约**（与 `query` 同一句话），
        只是这里不需要真的把它们变成向量。CLI 的 `explain` 因此走 `_open_any`。

        返回的形状见 `_statistics_summary` 与 `optimizer_plan.Choice.to_dict`：
        `plan` / `reason` / `notes` / `recall_target` / `candidates`（含每条候选的
        `eligible` 与 `verdict`）/ `selectivity` / `statistics`。
        """
        target = DEFAULT_RECALL_TARGET if recall_target is None else recall_target
        where, filters, k, oversample = self._normalize_query(
            where=where, filters=filters, backend=backend, filter_mode=filter_mode,
            k=k, oversample=oversample)
        _require_query_subject(text, vector)
        event_ids = self._resolve_event_ids(filters.event_ids)
        choice, selectivity = self._resolve_plan(
            where=where, event_ids=event_ids, backend=backend,
            filter_mode=filter_mode, nlist=nlist, nprobe=nprobe, k=k,
            oversample=oversample, recall_target=target)
        payload = choice.to_dict()
        payload["selectivity"] = selectivity
        payload["statistics"] = self._statistics_summary(self.statistics())
        return payload
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_db.py && python -m pytest -q`

Expected: 新测试 5 passed（`test_explain_*` 三条 + 选择性那条 + 变异那条）；全量
`689 passed, 1 deselected`

（`query` 这一次还**没有**改成自动选计划，所以 `_normalize_query` 此刻只被 `explain` 与
`query` 的旧代码同时使用——Task 8 才把 `query` 接到 `_resolve_plan` 上。这一步之后
`query` 仍然吃 `backend="brute"` / `filter_mode="post"` 的老默认值，既有 639 条用例
一条都不该变。）

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/db.py tests/test_db.py
git commit -m "feat(db): explain() 输出计划/代价/理由，与 query 共用同一处计划选择"
```

## Task 8: `query()` 默认走自动计划（`--filter-mode` 从用户界面退场）

**这是"执行方式由用户指定"（spec §1 诊断第 2 条）被真正修掉的那一步**：`backend` / `filter_mode` 的默认值从 `"brute"` / `"post"` 变成 `"auto"`，`nlist` / `nprobe` 从 256 / 8 变成 `None`（交给规划器）。**向后兼容靠的是决定 4**：没有统计信息时选择率按 1.0 估计，选出来的一定义是 `post+brute`——与改造前逐字相同，所以既有的 639 条用例里只有一条（结果字典的键集）需要改。

**Files:**
- Modify: `src/sentidb/db.py`（`query` 的签名与主体）
- Test: `tests/test_query.py`、`tests/test_db.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_query.py`：

```python
# ---- 线 2：自动选计划 ----
#
# 这一组对着 spec §1 诊断第 2 条（"执行方式由用户指定"是最像脚本的特征）。要点有两个：
# ①默认不给任何开关时系统自己选；②**没有统计信息时选出来的一定是 post+brute**——
# 也就是改造前的默认值，旧脚本因此不受影响（这条有专门的用例钉住）。


def test_query_defaults_to_automatic_planning(db):
    """不给 `filter_mode` / `backend` 时系统自己选，并把选的结果如实报出来。"""
    result = db.query("地震", k=3)

    assert result["plan"]["text"] == "post+brute"
    assert result["plan"]["backend"] == "brute"
    assert result["plan"]["filter_mode"] == "post"
    assert result["backend"] == "brute" and result["filter_mode"] == "post"
    # 没跑过 ANALYZE：如实报告"统计信息未收集"，而不是假装有计划依据
    assert result["statistics"]["state"] == "missing"


def test_the_result_carries_the_plan_and_its_reason(db):
    """结果里带着计划与理由：调用方（CLI/Web）不必再问一遍"为什么"。"""
    result = db.query("地震", k=3)

    assert result["plan"]["estimated_recall"] == 1.0
    assert result["plan"]["estimated_ms"] > 0.0
    assert "估计最快" in result["plan_reason"]


def test_a_selective_predicate_switches_the_plan_to_pre_without_being_told(db):
    """同一个库、同一个查询串，只换谓词：系统自己从 post 换成 pre（用户一个开关都没给）。

    手算（`n_live=11`、`k=3`、`oversample=4`）：`doc_id = 0` 的选择率是 1/11，
    候选池只有 11 条，`budget = min(k·oversample·8, 11) = 11`，post 的估计召回
    `min(1, (1/11)×11/3) = 0.333 < 0.90` 被目标挡掉；pre 的估计召回是 1.0。
    """
    loose = db.query("地震", k=3)
    tight = db.query("地震", k=3, where="doc_id = 0")

    assert loose["plan"]["text"] == "post+brute"
    assert tight["plan"]["text"] == "pre+brute"
    assert tight["filter_mode"] == "pre"
    assert [hit["doc_id"] for hit in tight["results"]] == [0]


def test_a_forced_mode_is_honoured_and_reported(db):
    """显式给 `filter_mode` = 把计划空间钉在那一条上（调试开关），而不是"绕过优化器"。"""
    result = db.query("地震", k=3, filter_mode="pre")

    assert result["filter_mode"] == "pre"
    assert result["plan"]["text"] == "pre+brute"
    assert [hit["doc_id"] for hit in result["results"]] == \
           [hit["doc_id"] for hit in db.query("地震", k=3, filter_mode="post")["results"]]


def test_a_forced_backend_and_nprobe_pin_the_ivf_plan(db):
    """钉住 backend/nprobe 时计划就是那一条，且 `nlist` 用的是库默认值 256。"""
    result = db.query("地震", k=3, backend="ivf", nlist=4, nprobe=4)

    assert result["plan"]["backend"] == "ivf"
    assert (result["plan"]["nlist"], result["plan"]["nprobe"]) == (4, 4)
    assert result["backend"] == "ivf"


def test_recall_target_reaches_the_planner(db):
    """把目标调高、同时钉住 IVF 的低 nprobe：系统如实说"你要的计划达不到这个目标"。"""
    result = db.query("地震", k=3, backend="ivf", nprobe=1, recall_target=0.99)

    assert result["plan"]["backend"] == "ivf" and result["plan"]["nprobe"] == 1
    assert result["plan"]["estimated_recall"] < 0.99
    assert "没有任何候选计划达到召回目标" in result["plan_reason"]


def test_recall_target_is_validated(db):
    for bad in (0.0, 1.5, -1.0):
        with pytest.raises(ValueError, match="recall_target"):
            db.query("地震", k=3, recall_target=bad)
```

把 `tests/test_query.py` 里 `test_results_mirror_the_search_similar_shape` 的键集断言改成（**只改这一行**：结果里多了三样东西，理由见 `db.query` 的 docstring）：

```python
    assert set(result) == {"results", "candidates", "filtered_out", "backend",
                           "filter_mode", "exhausted", "plan", "plan_reason",
                           "statistics"}
```

追加到 `tests/test_db.py`（它已有 Task 7 的 `analyzed` fixture）：

```python
def test_explain_and_query_choose_the_same_plan(analyzed):
    """`explain` 说的必须就是 `query` 做的——两者共用 `_resolve_plan`，这里钉住它。

    为什么值得一条用例：一旦有人给 `explain` 抄一份参数归一、或者让 `query` 绕过选择直接
    执行，这条会立刻红；而"EXPLAIN 说得对、执行是另一回事"正是设计文档 §8 风险 3 点名
    要避免的。断言落在**逐字段相等**上，不落在"两边都能跑"上。
    """
    payload = analyzed.explain("地震", k=5, where="doc_id = 0")
    result = analyzed.query("地震", k=5, where="doc_id = 0")

    assert result["plan"] == payload["plan"]
    assert result["plan_reason"] == payload["reason"]
    assert result["backend"] == payload["plan"]["backend"]
    assert result["filter_mode"] == payload["plan"]["filter_mode"]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_query.py -k "automatic or carries or switches_the_plan or forced or recall_target" ; python -m pytest -q tests/test_db.py -k same_plan`

Expected: FAIL — `KeyError: 'plan'`（结果里还没有这个键）；`test_explain_and_query_choose_the_same_plan` 报 `KeyError: 'plan'`

- [ ] **Step 3: 把 `query` 接到 `_resolve_plan` 上**

把 `src/sentidb/db.py` 里 `query` 的签名改成：

```python
    def query(self, text: str | None = None, *, vector=None, k: int = 10,
              filters: QueryFilters | None = None, where=None, backend: str = "auto",
              filter_mode: str = "auto", oversample: int = 4,
              nlist: int | None = None, nprobe: int | None = None,
              recall_target: float | None = None) -> dict:
```

在它的 docstring 里（"条件的两种写法"那一段**之前**）插入一段：

```python
        **执行方式是系统选的**（线 2）：`backend` / `filter_mode` 的默认值是 `"auto"`，
        `nlist` / `nprobe` 默认是 `None`——由代价模型在"速度 ↔ 召回"平面上选
        （`sentidb.optimizer`）。显式给值 = **把计划空间限制在那一条上**（调试开关的语义），
        `EXPLAIN` 解释的仍然是这次真正会被执行的计划。

        **没跑过 `ANALYZE` 时与改造前逐字相同**：那时选择率按 1.0（不过滤）估计，
        `post+brute` 必然胜出——正好是这两个参数的旧默认值。所以"升级了代码但没跑 ANALYZE"
        的用户行为一个字都不变，旧脚本也不破。

        返回里因此多了三样：`plan`（计划 + 代价估计）、`plan_reason`（为什么是它）、
        `statistics`（这次用的统计信息是什么状态）。`backend` / `filter_mode` 报的仍是
        **实际执行**的那一组（"auto" 不会出现在返回值里）——"这次到底怎么查的"必须说得清。
```

把方法体开头那一段换成下面的版本。**替换的区间要说准**：从 `if backend not in _BACKENDS:`
那一行开始，到 `docs: dict[int, dict] = {}` 那一行**结束**（也就是连同 `query_vector` /
`event_ids` / `docs` 三行一起换掉——它们在这个新区块里**重新出现**，位置变了：计划选择要用
`event_ids`，所以 `event_ids` 必须排在它前面）。`def read_doc(doc_id: int) -> dict:` 及其后
的一切（`if filter_mode == "pre":` 两个分支、`results`、返回字典）**原样不动**——它们读的就是
下面解析出来的 `backend` / `filter_mode` / `nlist` / `nprobe`。

```python
        where, filters, k, oversample = self._normalize_query(
            where=where, filters=filters, backend=backend, filter_mode=filter_mode,
            k=k, oversample=oversample)

        query_vector = self._query_vector(text, vector)
        event_ids = self._resolve_event_ids(filters.event_ids)
        choice, selectivity = self._resolve_plan(
            where=where, event_ids=event_ids, backend=backend, filter_mode=filter_mode,
            nlist=nlist, nprobe=nprobe, k=k, oversample=oversample,
            recall_target=recall_target)
        plan = choice.plan
        # 计划落地成执行器要的三个具体值：`auto` 到这里已经解析完，执行路径只认具体取值
        backend, filter_mode = plan.backend, plan.filter_mode
        nlist = DEFAULT_NLIST if plan.nlist is None else plan.nlist
        nprobe = DEFAULT_NPROBE if plan.nprobe is None else plan.nprobe
        # 一次查询内缓存文档行：后过滤会跨轮反复碰到同一批候选，重复读盘没有意义
        docs: dict[int, dict] = {}
```

把返回字典改成：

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
        }
```

**注意（`filter_mode` 与 `backend` 在执行路径上还有别的读取点，逐个核一遍）**：
`_postfilter` / `_prefilter` 的签名里各有一个 `backend`（它们是**执行参数**，由上面解析后的值
传入，不需要改），`_ivf_or_build(nlist, nprobe)` 收的也是解析后的值。`grep -n "filter_mode\|nprobe"
src/sentidb/db.py` 应当只看到：`query` 的参数与解析、两个 `_xxxfilter` 的形参、`_ivf_or_build`
的形参与 `search_similar` 的那条独立路径（后者本轮不动）。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_query.py tests/test_db.py && python -m pytest -q`

Expected: 全绿；全量 `697 passed, 1 deselected`（新增 8 条：test_query.py 七条 + test_db.py 一条）

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/db.py tests/test_query.py tests/test_db.py
git commit -m "feat(db): query 默认自动选计划（auto），结果带 plan/plan_reason/statistics"
```

---

## Task 9: CLI `analyze` 子命令

**Files:**
- Modify: `src/sentidb/cli.py`（`_cmd_analyze`、`p_analyze`、`main` 的用法提示、模块 docstring）
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写失败的测试**

在 `tests/test_cli.py` 的 import 区加入：

```python
from sentidb.optimizer import stats as optimizer_stats
```

追加到 `tests/test_cli.py` 末尾：

```python
# ---- 线 2：analyze / explain ----
#
# 两条新子命令都属于"不需要模型"那一档（统计只读文档；计划只取决于存活条数、选择率与 k），
# 所以它们的参数表里**没有** `--embedding`——那一档是 `info` / `events` / `rebuild` / `delete`
# 的既有约定，新命令照同一套走。


def test_analyze_writes_the_stats_file_and_prints_a_summary(cli, db_with_data):
    code, out, err = cli("analyze", "--data-dir", str(db_with_data))
    assert code == 0, err
    assert "分析完成：存活 3 条" in out
    assert "来源分布（3 个）" in out
    for source in ("weibo", "zhihu", "bilibili"):
        assert source in out
    assert f"时间直方图：{optimizer_stats.HISTOGRAM_BINS} 桶" in out
    assert "已写入" in out and optimizer_stats.STATS_NAME in out
    assert (db_with_data / optimizer_stats.STATS_NAME).is_file()


def test_analyze_needs_no_embedding_flag(cli, db_with_data):
    """`--embedding` 不在 `analyze` 的参数表里：它一个向量都不读（与 info/events 同一档）。"""
    assert main(["analyze", "--data-dir", str(db_with_data), "--embedding", "hash"]) != 0


def test_analyze_missing_db_exits_1(cli, tmp_path):
    code, out, err = cli("analyze", "--data-dir", str(tmp_path / "nope"))
    assert code == 1 and "打不开库" in err and "Traceback" not in err


def test_analyze_and_explain_are_listed_in_help_and_usage(capsys):
    """`--help` 与"缺少子命令"的提示都要把新子命令列出来，否则等于没接上。"""
    assert main(["--help"]) == 0
    captured = capsys.readouterr()
    for name in ("analyze", "explain"):
        assert name in captured.out

    assert main([]) == 1
    captured = capsys.readouterr()
    for name in ("analyze", "explain"):
        assert name in captured.err
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_cli.py -k analyze`

Expected: FAIL — 前两条退出码非 0（`analyze` 不是已知子命令，argparse 返回 2）；列表那条在 `analyze` 上失败

- [ ] **Step 3: 实现 `analyze`**

在 `src/sentidb/cli.py` 的 `_cmd_info` **之前**加入：

```python
def _cmd_analyze(args: argparse.Namespace) -> int:
    """`ANALYZE`：收集统计信息并落盘（不需要模型：只读文档，一个向量都不读）。

    输出必须**够核对**：来源分布、时间直方图的桶数与覆盖区间、写到哪个文件、花了多久。
    统计信息是派生数据（删掉不影响任何查询的正确性），但"这份统计描述的是哪个时刻的库"
    只有靠这些数字才说得清。
    """
    database = _open_any(args)
    try:
        summary = database.analyze()
    finally:
        database.close()

    print(f"分析完成：存活 {summary['n_live']} 条 | 墓碑 {summary['n_deleted']} 条 | "
          f"物理行 {summary['n_docs']} 条")
    if summary["sources"]:
        rows = [[source, str(count), f"{count / summary['n_live'] * 100:.1f}%"]
                for source, count in sorted(summary["sources"].items(),
                                            key=lambda item: (-item[1], item[0]))]
        print(f"来源分布（{len(rows)} 个）：")
        for line in _table(["来源", "条数", "占比"], rows):
            print(line)
    else:
        print("来源分布：库里还没有文档")
    if summary["time_range"] is not None:
        low, high = summary["time_range"]
        print(f"时间直方图：{summary['bins']} 桶，覆盖 {_fmt_time(low)} ~ {_fmt_time(high)}")
    print(f"已写入 {summary['path']}（耗时 {summary['seconds']:.3f} s）")
    return 0
```

在 `_build_parser` 里 `p_info` 的**之前**加入参数表（`analyze` 排在 `import` 之后、`info` 之前，
与它在工作流里的位置一致）：

```python
    p_analyze = sub.add_parser(
        "analyze", help="收集统计信息并落盘（stats.json；不需要模型）",
        description="读一遍存活文档，统计来源分布与时间直方图，写进库目录下的 stats.json。"
                    "统计信息是**派生数据**：删掉它不影响任何查询的正确性，只会让规划器"
                    "失去估谓词选择率的依据（那时一律按'不过滤'估计）。"
                    "`analyze` 不需要 Embedding 模型——它一个向量都不读。")
    p_analyze.add_argument("--data-dir", required=True)
    p_analyze.set_defaults(handler=_cmd_analyze)
```

把 `main` 里那句"可用"清单改成：

```python
        print("错误：缺少子命令（可用：import / analyze / info / search / query / explain / "
              "timeline / docs / events / rebuild / delete / update）", file=sys.stderr)
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_cli.py -k analyze && python -m pytest -q`

Expected: 新测试 4 passed；全量 `701 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/cli.py tests/test_cli.py
git commit -m "feat(cli): analyze 子命令——收集统计信息并落盘（不需要模型）"
```

---

## Task 10: CLI `explain` 子命令

**Files:**
- Modify: `src/sentidb/cli.py`（`_cmd_explain`、`p_explain`、`p_analyze` 之后）
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_cli.py` 末尾：

```python
def test_explain_prints_the_plan_costs_and_reason(cli, db_with_data):
    code, out, err = cli("explain", "--data-dir", str(db_with_data), "--query", "地震", "-k", "3")
    assert code == 0, err
    assert "EXPLAIN：地震" in out
    assert "候选计划：" in out
    assert "估计召回" in out and "估计延迟" in out
    assert "选择：post+brute" in out
    assert "理由：" in out and "估计最快" in out
    assert "不需要 Embedding 模型" in out          # 说清这一条为什么不要模型


def test_explain_reports_missing_and_fresh_statistics_honestly(cli, db_with_data):
    """没跑过 ANALYZE 就明说"未收集、按不过滤估计"；跑过之后选择率真的参与决策。"""
    code, out, err = cli("explain", "--data-dir", str(db_with_data), "--query", "地震")
    assert code == 0, err
    assert "统计：未收集" in out and "analyze" in out

    assert cli("analyze", "--data-dir", str(db_with_data))[0] == 0

    code, out, err = cli("explain", "--data-dir", str(db_with_data), "--query", "地震",
                         "-k", "3", "--where", "doc_id = 0")
    assert code == 0, err
    assert "统计：已收集" in out
    assert "选择率：谓词" in out
    assert "选择：pre+brute" in out


def test_explain_rejects_a_bad_predicate_before_opening_the_db(cli, tmp_path):
    """坏谓词在**开库之前**报出来（与 query/delete/update 同一条约定）。"""
    code, out, err = cli("explain", "--data-dir", str(tmp_path / "nope"), "--query", "地震",
                         "--where", "source = ")
    assert code == 1 and "需要一个值" in err and "打不开库" not in err


def test_explain_needs_no_embedding_flag(cli, db_with_data):
    assert main(["explain", "--data-dir", str(db_with_data), "--query", "地震",
                 "--embedding", "hash"]) != 0
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_cli.py -k explain`

Expected: FAIL — 全部非 0 退出（`explain` 还不是已知子命令）

- [ ] **Step 3: 实现 `explain`**

在 `src/sentidb/cli.py` 的 `_cmd_query` **之后**加入：

```python
def _cmd_explain(args: argparse.Namespace) -> int:
    """`EXPLAIN`：这次查询会怎么执行、估计多少代价、以及为什么这么选。

    **不需要模型**：计划只取决于（存活条数、谓词选择率、k、召回目标），与查询向量无关，
    所以这里走 `_open_any`（与 info / analyze 同一档）。`--event-id` 例外——它要解析别名，
    仍然得先按已存向量重放建树（纯计算，同样不需要模型）。

    输出有意做成"一张表 + 三行结论"：候选逐条列出（含每条为什么没被选中），
    这样"为什么是它"可以被逐行核对，而不是只能相信最后那句总结。
    """
    from sentidb.query import QueryFilters

    database = _open_any(args)
    try:
        if args.event_id is not None:
            # 事件别名要经台账解析，而事件树不落盘：先重放出来（与 _cmd_query 同一步）
            _rebuild(database, args.sweep_every, announce=False)
        payload = database.explain(
            args.query, k=args.k, where=args.where, backend=args.backend,
            filter_mode=args.filter_mode, nlist=args.nlist, nprobe=args.nprobe,
            recall_target=args.recall_target,
            filters=QueryFilters(event_ids=None if args.event_id is None
                                 else (args.event_id,),
                                 min_score=args.min_score))
    finally:
        database.close()

    print(f"EXPLAIN：{args.query}（top-{args.k}，本命令不需要 Embedding 模型）")
    if args.where:
        print(f"谓词：{args.where}（按此谓词过滤）")
    print(f"统计：{payload['statistics']['note']}")
    print(f"选择率：{payload['selectivity']['note']}")
    print(f"召回目标：{payload['recall_target']:.2f}")
    rows = [[item["text"], f"{item['estimated_recall']:.3f}",
             f"{item['estimated_ms']:.2f} ms", item["verdict"]]
            for item in payload["candidates"]]
    print("候选计划：")
    for line in _table(["计划", "估计召回", "估计延迟", "说明"], rows):
        print(line)
    print(f"选择：{payload['plan']['text']}")
    print(f"理由：{payload['reason']}")
    for note in payload["notes"]:
        print(f"说明：{note}")
    return 0
```

在 `_build_parser` 里 `p_query` 的**之后**加入参数表：

```python
    p_explain = sub.add_parser(
        "explain", help="解释一条查询会怎么执行（计划 / 代价估计 / 选择理由；不需要模型）",
        description="输出这次查询会用哪个计划、估计多少延迟与召回、以及为什么选它。"
                    "参数与 `query` 一一对应（`--where` / `--event-id` / `--min-score` / "
                    "`--backend` / `--filter-mode` / `--nlist` / `--nprobe`），"
                    "**计划的取值与 `query` 相同**：显式给 `--backend` / `--filter-mode` "
                    "就是把这个计划空间钉死（调试开关）。它在执行前就把结论说清楚，"
                    "所以不需要 `--embedding`（计划与查询向量无关）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_explain.add_argument("--data-dir", required=True)
    p_explain.add_argument("--query", required=True, help="查询文本（只用于对齐 query 的参数契约）")
    p_explain.add_argument("-k", type=int, default=10, help="返回条数（默认 10）")
    p_explain.add_argument("--where", default=None, help="谓词表达式（与 query 同一套语法）")
    p_explain.add_argument("--event-id", type=int, default=None,
                           help="只在该事件（含已并入它的旧 id）里查：会先按已存向量重放建树")
    p_explain.add_argument("--min-score", type=float, default=None, help="相似度下界（含等号）")
    p_explain.add_argument("--backend", choices=["auto", "brute", "ivf"], default="auto",
                           help="auto 由代价模型选（默认）；显式给 = 把计划空间钉在这一条上")
    p_explain.add_argument("--filter-mode", choices=["auto", "post", "pre"], default="auto",
                           help="auto 由代价模型选（默认）；显式给 = 把计划空间钉在这一条上")
    p_explain.add_argument("--nlist", type=int, default=None,
                           help="IVF 倒排桶数（默认 256；显式给 = 钉住它）")
    p_explain.add_argument("--nprobe", type=int, default=None,
                           help="IVF 扫描桶数（默认由规划器在 P5 实测过的网格里挑）")
    p_explain.add_argument("--recall-target", type=float, default=None,
                           help="估计召回的下限（默认 0.90，取自 P5 报告 §5.3 的"
                                "'可用工作点'判据）")
    p_explain.add_argument("--sweep-every", type=int, default=256,
                           help="--event-id 重建事件树时每重放多少条 sweep 一次（默认 256）")
    add_event_param_args(p_explain)
    p_explain.set_defaults(handler=_cmd_explain)
```

在 `_check_args` 里加一个分支（放在 `elif command == "delete":` **之前**）：

```python
    elif command == "explain":
        if args.k < 1:
            raise ValueError(f"-k 必须为 ≥1 的整数，收到 {args.k}")
        _check_query_args(args)      # 谓词、分数、三个执行开关、召回目标：与 query 同一套
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_cli.py -k explain && python -m pytest -q`

Expected: 新测试 4 passed；全量 `705 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/cli.py tests/test_cli.py
git commit -m "feat(cli): explain 子命令——计划、代价估计与选择理由（逐条列出候选）"
```

---

## Task 11: `query` 的三个执行开关降级为调试开关

**这一步才真正把"用户告诉系统怎么执行"从界面上拿掉**：`--filter-mode` / `--backend` 的默认值变成 `auto`，`--nlist` / `--nprobe` 变成"不给我就自己挑"。旧脚本不破（显式给值仍然照给的那条执行），而且**没跑 `ANALYZE` 时选出来的一定是旧默认值**（Task 8 已钉）。

**Files:**
- Modify: `src/sentidb/cli.py`（`p_query`、`_cmd_query`、`_check_args`、`_check_query_args`、模块 docstring）
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_cli.py` 末尾：

```python
def test_query_reports_the_automatic_plan(cli, db_with_data):
    """默认全自动：输出必须有计划与理由；没有统计信息时要**明说**这一点。

    这条同时钉住向后兼容：没跑过 ANALYZE 时选出来的是 post+brute——改造前的默认值。
    """
    code, out, err = cli("query", "--data-dir", str(db_with_data), "--query", "地震", "-k", "3")
    assert code == 0, err
    assert "backend=brute" in out and "filter_mode=post" in out
    assert "计划：post+brute（估计召回 1.000" in out
    assert "理由：" in out
    assert "提示：未收集" in out and "analyze" in out


def test_query_switches_become_debug_overrides(cli, db_with_data):
    """显式给 `--filter-mode` = 把计划空间钉在那一条上；输出里的计划要跟着变。"""
    code, out, err = cli("query", "--data-dir", str(db_with_data), "--query", "地震",
                         "-k", "3", "--filter-mode", "pre")
    assert code == 0, err
    assert "filter_mode=pre" in out and "计划：pre+brute" in out


def test_query_switches_still_reject_bad_values(cli, db_with_data):
    """取值不在枚举里的由 argparse 拦（退出码 2）；取值不合理的是参数错误（退出码 1）。"""
    for extra in (["--filter-mode", "sideways"], ["--backend", "hnsw"]):
        assert main(["query", "--data-dir", str(db_with_data), "--query", "地震", *extra]) != 0
    for extra in (["--nprobe", "0"], ["--nprobe", "999"],
                  ["--nlist", "2", "--nprobe", "3"],
                  ["--recall-target", "0"], ["--recall-target", "1.5"]):
        code, out, err = cli("query", "--data-dir", str(db_with_data), "--query", "地震", *extra)
        assert code == 1, (extra, code, out, err)
        assert "Traceback" not in err


def test_query_plan_survives_a_written_document(cli, db_with_data):
    """写一条之后统计信息过期：输出要如实提示，而不是拿着过期统计继续选计划。"""
    assert cli("analyze", "--data-dir", str(db_with_data))[0] == 0
    code, out, err = cli("update", "--data-dir", str(db_with_data), "--doc-id", "0",
                         "--source", "weibo_moved")
    assert code == 0, err

    code, out, err = cli("query", "--data-dir", str(db_with_data), "--query", "地震",
                         "-k", "3", "--where", "source = 'zhihu'")
    assert code == 0, err
    assert "提示：已过期" in out
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_cli.py -k "automatic_plan or debug_overrides or plan_survives"`

Expected: FAIL — 第一条报 `assert "计划：post+brute（估计召回 1.000" in out`（还没有这一行）；第三条里 `--recall-target` 未被识别（argparse 返回 2）

- [ ] **Step 3: 改参数表**

在 `src/sentidb/cli.py` 的 `p_query` 定义里：

```python
    p_query.add_argument("--backend", choices=["auto", "brute", "ivf"], default="auto",
                         help="auto 由代价模型在'速度 ↔ 召回'平面上选（默认）；"
                              "显式给 brute/ivf = 把计划空间钉在这一条上（调试开关）")
    p_query.add_argument("--filter-mode", choices=["auto", "post", "pre"], default="auto",
                         help="auto 由代价模型选（默认）；显式给 post/pre = 把计划空间钉在"
                              "这一条上（调试开关：旧脚本显式传 post 得到的仍然是 post）")
    p_query.add_argument("--nlist", type=int, default=None,
                         help="IVF 倒排桶数（默认 256，只在选中 IVF 计划时生效；"
                              "显式给 = 钉住它）")
    p_query.add_argument("--nprobe", type=int, default=None,
                         help="IVF 扫描桶数（默认由规划器在 P5 实测过的网格 "
                              "{1,4,16,64,256} 截到 nlist 里挑；显式给 = 钉住它）")
    p_query.add_argument("--recall-target", type=float, default=None,
                         help="估计召回的下限，落在 (0, 1]（默认 0.90，取自 P5 报告 §5.3 的"
                              "'可用工作点'判据）：系统只在达标的计划里挑最快的")
```

并且把 `--filter-mode` / `--backend` 原来那两条 `add_argument` **删掉**（改名不改语义的两个帮助
文本已经在上面重写了，留着旧的会与 argparse 的"重复定义"冲突）。

- [ ] **Step 4: 改 `_cmd_query`**

把 `result = database.query(...)` 之后的输出段改成：

```python
    print(f"查询：{args.query}（embedding={args.embedding}，backend={result['backend']}，"
          f"filter_mode={result['filter_mode']}，top-{args.k}）")
    if args.where:
        # 回显原文（不规范化）：用户要对照的是自己写下的那行字。
        # 后半句是为了消除一个真实的歧义——下面那行"过滤："只说 min_score 与事件，
        # 谓词生效时它显示的仍是"无（纯向量检索）"（字面为真：filters 里确实没有条件），
        # 不点明就自相矛盾了
        print(f"谓词：{args.where}（按此谓词过滤）")
    # 计划那两行是线 2 新增的：既然"怎么执行"不再由用户说了算，就必须把它说出来
    print(f"计划：{result['plan']['text']}（估计召回 {result['plan']['estimated_recall']:.3f}，"
          f"估计 {result['plan']['estimated_ms']:.2f} ms，"
          f"后过滤 {result['plan']['rounds']} 轮）")
    print(f"理由：{result['plan_reason']}")
    if result["plan"]["backend"] == "ivf":
        print(f"IVF：nlist={result['plan']['nlist']}，nprobe={result['plan']['nprobe']}")
    print(f"过滤：{_filter_text(filters, canonical_event)}")
    if result["statistics"]["state"] != "fresh" and (args.where or args.event_id is not None):
        # 只在"本来可以靠统计选得更准"时提示：没有谓词时选择率恒为 1.0，统计信息帮不上忙，
        # 天天报一行噪音只会让人忽略它
        print(f"提示：{result['statistics']['note']}")
```

（原来那两行 `if args.backend == "ivf": print(f"IVF：nlist={args.nlist}，nprobe={args.nprobe}")`
**删掉**——`args.nlist` / `args.nprobe` 现在可能是 `None`，而真正生效的是计划里的值；
"这次到底扫了几个桶"必须报**实际**值，报用户敲的那个是另一回事。）

- [ ] **Step 5: 改 `_check_args` 与 `_check_query_args`**

`_check_args` 里 `elif command in ("search", "query"):` 那一段改成：

```python
    elif command in ("search", "query"):
        if args.k < 1:
            raise ValueError(f"-k 必须为 ≥1 的整数，收到 {args.k}")
        if command == "search":
            # search 的参数表没动：--nlist/--nprobe 有默认值，一律先校验
            # （`--nlist 0` 这种笔误不该因为"这次没走 IVF"就被静默接受）
            if args.nlist < 1:
                raise ValueError(f"--nlist 必须为 ≥1 的整数，收到 {args.nlist}")
            if args.nprobe < 1:
                raise ValueError(f"--nprobe 必须为 ≥1 的整数，收到 {args.nprobe}")
            if args.nprobe > args.nlist:
                raise ValueError(
                    f"--nprobe（{args.nprobe}）不能大于 --nlist（{args.nlist}）："
                    f"一共只有 {args.nlist} 个桶可扫"
                )
        else:
            _check_query_args(args)
```

`_check_query_args` 改成（在原有的谓词/分数两条校验**之后**追加三条关于执行开关的校验）：

```python
def _check_query_args(args: argparse.Namespace) -> None:
    """`query` / `explain` 共用的参数校验：谓词、分数下界、以及三个执行开关的取值。

    为什么谓词要在这里**真的解析一遍**（而不是等门面层去 parse）：本文件约定"参数根本不合理"
    必须在**开库之前**报出来（见 `_check_args` 的 docstring）。开库要读盘、要校验维度与模型名，
    坏谓词与库里的数据毫无关系——让用户先撞上"I/O 之后"的错误，真正的问题就被埋了。
    这里调的是 `predicate.parse` **本体**，不是手抄一遍语法规则。

    `--nlist` / `--nprobe` 现在**可选**（不给 = 交给规划器），所以只校验真的给了的那些；
    `nprobe ≤ nlist` 按"实际会用的 nlist"判——不给 nlist 时用 `DEFAULT_NLIST`。
    `--recall-target` 的取值也在这里拦：它决定计划，而 0 或 1.5 属于参数错误，不该等开完库。

    （关联记录：这里原本还有四条"不能一起给"，是 Task 12 的缺陷修复 `1aa4081` 删掉的
    ——那两条不是参数本身的矛盾，而是当时 `db.query` 把互斥扩大到整包 `filters` 上的产物。）
    """
    if args.where is not None:
        parse_predicate(args.where)
    if args.min_score is not None and not math.isfinite(args.min_score):
        raise ValueError(f"--min-score 必须是有限数，收到 {args.min_score}")

    nlist = DEFAULT_NLIST if args.nlist is None else args.nlist
    if args.nlist is not None and args.nlist < 1:
        raise ValueError(f"--nlist 必须为 ≥1 的整数，收到 {args.nlist}")
    if args.nprobe is not None:
        if args.nprobe < 1:
            raise ValueError(f"--nprobe 必须为 ≥1 的整数，收到 {args.nprobe}")
        if args.nprobe > nlist:
            raise ValueError(
                f"--nprobe（{args.nprobe}）不能大于 --nlist（{nlist}）："
                f"一共只有 {nlist} 个桶可扫"
            )
    if args.recall_target is not None and not 0.0 < args.recall_target <= 1.0:
        raise ValueError(
            f"--recall-target 必须落在 (0, 1]，收到 {args.recall_target}")
```

在 import 区加入（`sentidb.cli` 目前只在函数里 import `sentidb.db`，这一行是常量，放在模块级）：

```python
# IVF 的计划默认值：与 `db.query` / `IVFIndex` 用的是**同一个**常量（`optimizer.cost` 里
# 那一处定义），这里不另写一个 256——两处各写一份，"nprobe ≤ nlist"的校验迟早会按错的
# nlist 判。
from sentidb.optimizer.cost import DEFAULT_NLIST
```

把 `p_timeline` 的 `description` 里那句"与 query 的文档级时间窗不同"保留，并在模块 docstring
的 `query` 那一条上补一句（`--filter-mode` 不再需要用户指定）：

```python
* `query` 的执行方式**由系统选**（线 2）：`--backend` / `--filter-mode` / `--nlist` /
  `--nprobe` 的默认值都是"交给代价模型"（`auto` / 不填），输出里会打印选中的计划与理由；
  显式给值等于把计划空间钉在那一条上（调试开关，旧脚本显式传 `post` 得到的仍是 `post`）。
  让用户告诉系统"该怎么执行"是脚本的特征（设计文档 §1 诊断第 2 条），这一条改的就是它。
```

- [ ] **Step 6: 运行测试确认通过**

Run: `python -m pytest -q tests/test_cli.py && python -m pytest -q`

Expected: 全绿；全量 `709 passed, 1 deselected`（新增 4 条）

若有既有 CLI 用例因为输出多了一行"计划：/理由："而失败：**先读失败原因再改断言**——
`_t()`（表格正文行）只数"以数字开头的行"，`_query_rows()` 只剔掉"谓词："那行，两者都不该被
新行影响；真正会红的是那些断言了**输出行集合**的用例，那就把断言改成对新行同样成立的写法。

- [ ] **Step 7: 提交**

```bash
git add src/sentidb/cli.py tests/test_cli.py
git commit -m "feat(cli): query 的三个执行开关降级为调试开关（默认 auto），输出回显计划与理由"
```

## Task 12: `info` 报告统计状态 + 子命令清单收尾

**为什么 `info` 要报这一行**：spec §1 诊断第 4 条是"没有任何统计信息：任何 DBMS 都有'数据目录'（行数、值分布），库里这些数字一个都没存"。统计信息存下来之后，**看得见**才算真的补上了——`info` 是"看这个库"的那条命令，它必须说出"统计信息有没有、是什么时候的、还算不算数"。

**Files:**
- Modify: `src/sentidb/cli.py`（`_cmd_info`、模块 docstring、`_build_parser` 的 epilog）
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_cli.py` 末尾：

```python
def test_info_reports_the_statistics_state(cli, db_with_data):
    """`info` 必须说出统计信息在不在、新不新——它是"看这个库"的那条命令。"""
    code, out, err = cli("info", "--data-dir", str(db_with_data))
    assert code == 0, err
    assert "统计信息：未收集" in out
    assert "analyze" in out                      # 提示里要告诉用户下一步怎么做

    assert cli("analyze", "--data-dir", str(db_with_data))[0] == 0
    code, out, err = cli("info", "--data-dir", str(db_with_data))
    assert code == 0, err
    assert "统计信息：已收集" in out and "存活 3 条" in out


def test_info_reports_stale_statistics(cli, db_with_data):
    """写完一条之后统计就过期了：`info` 要说"已过期"并带上两个时刻的计数。"""
    assert cli("analyze", "--data-dir", str(db_with_data))[0] == 0
    assert cli("delete", "--data-dir", str(db_with_data), "--doc-id", "0")[0] == 0

    code, out, err = cli("info", "--data-dir", str(db_with_data))
    assert code == 0, err
    assert "统计信息：已过期" in out
    assert "存活 3" in out and "存活 2" in out
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_cli.py -k info_reports`

Expected: FAIL — `assert "统计信息：未收集" in out`（`info` 还没有这一行）

- [ ] **Step 3: 在 `info` 里加一行，并把文档串补齐**

`_cmd_info` 的 `try` 块里多取一样（**必须在这个 try 里**：`close()` 之后 `statistics()` 会去碰已关闭的句柄）：

```python
        stats = database.stats()
        params = database.engine.describe_config()
        source = database.event_params_source
        stats_view = database.statistics()      # 与上面几样同一个 try：关库之后不再碰句柄
```

打印部分在 `参数来源` 那一行**之后**加：

```python
    print(f"统计信息：{stats_view.note}")
```

模块 docstring 的第一段改成（`十个` → `十二个`，并把两条新命令归进"不需要模型"那一档）：

```python
十二个子命令按"要不要模型"分成两档，这不是实现细节而是**接口契约**，
所以直接写在 `--help` 里：

* 需要 Embedding：`import`（把文本编码成向量才能落盘）、`search`（查询串同样要编码），
  以及 `update --text`（改文本就必须重新编码，所以它要求显式给 `--embedding`）；
* 不需要 Embedding：`analyze`（统计只读文档，一个向量都不读）、`explain`（计划只取决于
  存活条数、选择率与 k，与查询向量无关）、`info` / `events` / `timeline` / `docs` /
  `rebuild` / `delete`，
  以及**不给 `--text` 的 `update`** —— 库里的向量就是事实来源，其中 `info` 允许用可选的
  `--embedding` 顺带校验"库是哪个模型建的"。而 `events` / `timeline` / `docs` 会**先静默
  `rebuild_events()`**（按 doc_id 重放已存向量重建事件树，纯计算、无需模型），因为事件树是
  派生结构、不落盘（spec 13.4）；这一步会在输出里说明。
```

`_build_parser` 的 `epilog` 里，在"delete / update 是 P7 的两条写子命令"那一段**之后**加一段：

```python
            "analyze / explain 是线 2 的两条只读子命令：analyze 把统计信息（各来源条数、"
            "时间直方图）写进库目录下的 stats.json，explain 打印一条查询会用的计划、"
            "代价估计与选择理由——两者都不需要模型。query 的执行方式由系统按代价模型选"
            "（--backend / --filter-mode 默认 auto），显式给值等于把计划空间钉死（调试开关）。\n"
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_cli.py && python -m pytest -q`

Expected: 新测试 2 passed；全量 `711 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/cli.py tests/test_cli.py
git commit -m "feat(cli): info 报告统计信息状态；子命令清单与文档串补齐（analyze/explain）"
```

---

## Task 13: Web `/api/search` 默认交给系统选

**Web 是演示页，旋钮摆出来给人看是有意义的**——但"默认"应当是"让系统决定"，而"后端/ nprobe"这些旋钮留空即表示不指定。响应里带上计划与理由，页面状态栏把它显示出来：设计文档 §7.2 第 2 问（"系统在哪些点上做了选择"）在演示页上也要看得见。

**Files:**
- Modify: `src/sentidb/web.py`（`_BACKENDS`、`DemoApp.search`、`_PAGE` 的后端下拉框与 nprobe 输入框、状态栏 JS）
- Test: `tests/test_web.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_web.py`（文件里已有 `web` fixture 与 `_api` / `_get_json` 两个辅助函数，照它们的既有用法写）：

```python
# ---- 线 2：自动选计划在 Web 上同样成立 ----

def test_api_search_uses_the_automatic_plan_by_default(web):
    """不传 backend 时由代价模型选；响应里必须带计划与理由（页面要显示它）。"""
    status, body = _get_json(_api(web, "/api/search", q="世界杯", k=5))

    assert status == 200
    assert body["backend"] == "brute"              # 没有统计信息时 = 改造前的默认值
    assert body["plan"]["text"] == "post+brute"
    assert body["plan_reason"]
    assert body["plan"]["rounds"] >= 1


def test_api_search_accepts_nprobe_without_nlist(web):
    """只给 nprobe 不再被当成"nprobe > nlist"：不给 nlist 时用默认值 256 填。"""
    status, body = _get_json(_api(web, "/api/search", q="世界杯", k=5,
                                  backend="ivf", nprobe=4))

    assert status == 200
    assert (body["plan"]["nlist"], body["plan"]["nprobe"]) == (256, 4)
    assert body["plan"]["backend"] == "ivf"


def test_api_search_still_reports_a_forced_plan(web):
    """显式给 backend/nlist/nprobe = 钉住计划（既有用法一个字都没变）。"""
    status, body = _get_json(_api(web, "/api/search", q="世界杯", k=5, backend="ivf",
                                  nlist=4, nprobe=4))

    assert status == 200
    assert body["backend"] == "ivf"
    assert (body["plan"]["nlist"], body["plan"]["nprobe"]) == (4, 4)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_web.py -k "automatic_plan or nprobe_without_nlist"`

Expected: FAIL — `KeyError: 'plan'`（响应里还没有这个键）；`test_api_search_accepts_nprobe_without_nlist` 拿到 400（`nprobe(4) > nlist(8?)` 不成立……实际是 400 里那句"nprobe 不能大于 nlist"，因为现在 nlist 默认被填成 256 而 nprobe 被显式给了 4——请如实记录这一步实际看到的现象，别照抄这句猜测）

- [ ] **Step 3: 实现**

`src/sentidb/web.py` 顶部的后端表改成：

```python
# 后端取值：比 `db._BACKENDS` 多一个 "auto" —— 含义是"让代价模型选"（线 2）。
# 演示页把它作为下拉框的第一项（默认项）：**默认不指定执行方式**，想看某个具体后端
# 时再手动选。
_BACKENDS = ("auto", "brute", "ivf")
```

`DemoApp.search` 里取参数的那三行改成：

```python
        backend = _choice_param(params, "backend", _BACKENDS, "auto")
        # nlist / nprobe 留空 = 交给规划器（`None`）；显式填了才钉住。
        # 注意不能在 nlist 也给默认值：那样每次请求都会把 nprobe 钉在表单的默认值上，
        # 规划器永远看不到自己挑 nprobe 的机会——"旋钮摆着但默认不拧"才是这里的意思。
        nlist = _int_param(params, "nlist", None)
        nprobe = _int_param(params, "nprobe", None)
        if nprobe is not None and nlist is not None and nprobe > nlist:
            raise RequestError(
                f"nprobe（{nprobe}）不能大于 nlist（{nlist}）：一共只有 {nlist} 个桶可扫")
```

调用与返回改成（`plan` / `plan_reason` 直接透出门面层给的那两个键）：

```python
            result = self.database.query(text, k=k, where=where, filters=filters,
                                         backend=backend, nlist=nlist, nprobe=nprobe)
```
```python
            "backend": result["backend"],
            "filter_mode": result["filter_mode"],
            "plan": result["plan"],
            "plan_reason": result["plan_reason"],
```

`_PAGE` 里后端下拉框与 nprobe 输入框改成：

```html
  <label>后端 backend<select id="backend">
    <option value="auto">auto（系统按代价模型选）</option>
    <option value="brute">brute（全量精确）</option>
    <option value="ivf">ivf（倒排近似）</option>
  </select></label>
  <label>nprobe<input type="number" id="nprobe" placeholder="留空 = 自动"></label>
```

状态栏那一段 JS 加上计划：

```javascript
    var parts = ["命中 " + data.results.length + " / 库内 " + data.n_docs + " 条",
                 "候选 " + data.candidates + " 条",
                 "被过滤 " + data.filtered_out + " 条",
                 "计划 " + data.plan.text
                   + "（估计召回 " + data.plan.estimated_recall.toFixed(3)
                   + " / " + data.plan.estimated_ms.toFixed(2) + " ms）"];
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_web.py && python -m pytest -q`

Expected: 全绿；全量 `714 passed, 1 deselected`（新增 3 条）

**若既有 Web 用例因为 nprobe 的默认值变化而失败**：先看失败是什么。`_int_param(params, "nprobe", None)`
与旧行为的分叉只在"参数没传"时出现（旧行为是填 8），而既有用例凡是要验 IVF 的都显式传了
`nprobe`。真正会红的是那些**依赖 `nlist=256` 默认值被填上**的断言——那说明它在验一个
"表单默认值"，把它改成显式传参即可（不是删掉）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/web.py tests/test_web.py
git commit -m "feat(web): /api/search 默认交给代价模型选计划，响应带 plan 与理由"
```

---

## Task 14: 对比实验 —— 自动选 vs 穷举最优 vs 固定策略

**这是 spec §5.2 "怎么算完成"第一条要的那张表**（"同一查询，系统自动选 vs 穷举最优 vs 固定策略，有延迟/扫描量对比表"）。三条臂必须在**同一批查询、同一份数据**上实测，否则表里的数字不可比。脚本还要顺带复核 `MASK_MS_PER_DOC`——它是模型里最脆的一个常数（单点测量），而这张表里有实测的 pre/post 延迟可以直接对照。

**Files:**
- Create: `scripts/experiment_planner.py`
- Create: `reports/p8_optimizer_experiments.md`（由脚本渲染）

> 本 Task **不新增测试**（与 `scripts/experiment_index.py` 一致：脚本的产物是**实测报告**，
> 不是断言）。它的正确性由下面第 2 步的实跑与第 3 步的报告核对保证。

- [ ] **Step 1: 写脚本**

创建 `scripts/experiment_planner.py`：

```python
#!/usr/bin/env python
"""自动选 vs 穷举最优 vs 固定策略：把代价模型放到真实的查询上比一比。

三条臂，同一批查询、同一份数据：

1. **自动选**：`db.query(..., backend="auto", filter_mode="auto")` —— 系统自己选；
2. **穷举最优**：在一个**比规划器的网格更细**的计划集合上逐个实测（暴力 × pre/post、
   IVF × nprobe ∈ {1,2,4,8,16,32,64,128,256} × pre/post），取"实测召回达标里最快的"。
   网格更细是有意的：自动选只在 P5 实测过的 5 个 nprobe 上挑，穷举臂要能发现它没考虑到的
   工作点——否则这张表就只是把自动选抄了一遍，什么也没验；
3. **固定策略**：三个"写死执行方式"的典型做法（永远 post+brute / 永远 pre+brute /
   永远 post+ivf@64），它们代表"用户自己指定怎么执行"时最可能的选择。

召回真值取 **pre+brute**：它扫的是"谓词命中的全部文档 + 精确打分"，就是这次查询在该条件下
的正确答案（与 P5 报告里"暴力真值"的角色相同）。

判据（脚本自己判定并打印，**只有召回那条是硬失败**）：
* ① 自动选的实际召回 ≥ min(目标, 该条件下的可达上限) − 0.05；
* ② 自动选的中位延迟 ≤ 达标计划里最快者的中位延迟 × 1.5。**这个 1.5 是拍的**（模型误差 +
  单机测量噪声的容差），所以只打印、不硬失败——把它写成硬判据只会制造假红灯。

若 ① 不达标：**不要改判据**。那说明代价模型或计划空间真有问题，把实测数字如实写进
`reports/p8_optimizer_experiments.md` 与计划文档的 `## 实施中发现的问题`，再决定改什么。
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentidb.cli import build_embedding                 # noqa: E402
from sentidb.db import SentiDB                          # noqa: E402
from sentidb.optimizer.cost import DEFAULT_RECALL_TARGET  # noqa: E402

BASE_TS = 1_700_000_000.0
K = 10
REPEATS = 5
DEFAULT_DOCS = 12_000
DEFAULT_NLIST = 256
SYNTHETIC_DIR = Path("data/p8_planner")

# 合成库用的主题词：HashingEmbedding 是**字符 bigram** 哈希，所以同一主题的文档共享大量
# bigram → 余弦高（簇状）。这是**为了给 IVF 一个公平的机会**：均匀随机数据上 IVF 本来
# 就不具竞争力（P5 报告 §5.3），拿那种数据比计划等于预设结论。
_TOPIC_WORDS = (
    "地震 余震 震级 台网 救援 灾区",
    "球赛 联赛 进球 球迷 主教练 客场",
    "台风 路径 登陆 预警 沿海 风力",
    "演唱会 门票 场馆 歌手 退票 音响",
    "油价 调价 汽油 炼厂 加油站 国际",
    "股市 指数 板块 涨停 成交量 北向",
)
_FILLER = "今日 报道 记者 现场 消息 数据 分析 影响 关注 后续".split()
_EXHAUSTIVE_PROBES = (1, 2, 4, 8, 16, 32, 64, 128, 256)


def _iso(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _synthesize(data_dir: Path, docs: int, seed: int) -> None:
    """造一个簇状合成库（同 seed 同数据）；建完顺手跑一次 ANALYZE。"""
    rng = np.random.default_rng(seed)
    with SentiDB(data_dir, build_embedding("hash"), create=True) as db:
        for index in range(docs):
            topic = _TOPIC_WORDS[index % len(_TOPIC_WORDS)]
            filler = " ".join(str(word) for word in rng.choice(_FILLER, size=4))
            db.add(f"{topic} 第{index}号样本 {filler}",
                   ("weibo", "zhihu", "bilibili")[index % 3],
                   BASE_TS + index * 7.0, sweep_every=0)
        db.analyze()


def _cases(db: SentiDB) -> list:
    """从库自己的数据里挑四类谓词：不过滤 / 宽松 / 中等 / 高选择率。

    谓词是**按数据算出来的**（最多的来源、时间的中位数与十分位），所以换一个库照样能跑，
    不需要手工改数字——这张表要能在别的库上复现。
    """
    documents = list(db.storage.iter_documents(include_deleted=False))
    stamps = sorted(float(doc["timestamp"]) for doc in documents)
    statistics = db.statistics().stats
    top_source = max(statistics.sources, key=lambda name: (statistics.sources[name], name))
    median = stamps[len(stamps) // 2]
    low = stamps[max(0, len(stamps) // 10)]
    return [
        ("不过滤", None),
        (f"source = '{top_source}'（宽松）", f"source = '{top_source}'"),
        (f"{top_source} + timestamp ≥ 中位（中等）",
         f"source = '{top_source}' and timestamp >= '{_iso(median)}'"),
        (f"timestamp < 十分位（高选择率）", f"timestamp < '{_iso(low)}'"),
    ]


def _specs(nlist: int) -> list:
    """穷举臂的计划集合：暴力 × 2 + IVF × (≤9 个 nprobe) × 2。"""
    plans = [{"backend": "brute", "filter_mode": mode} for mode in ("post", "pre")]
    for probe in _EXHAUSTIVE_PROBES:
        if probe > nlist:
            continue
        for mode in ("post", "pre"):
            plans.append({"backend": "ivf", "filter_mode": mode,
                          "nlist": nlist, "nprobe": probe})
    return plans


def _run(db: SentiDB, text: str, where, spec: dict, *, k: int, repeats: int) -> dict:
    """实测一个计划：**先预热一次不计时**（把索引建出来、页缓存焐热），再跑 repeats 次取中位。

    预热那一次不能省：IVF 的第一次检索包含 k-means 训练（秒级），把它算进去就不是
    "查询延迟"而是"建索引延迟"了（P5 报告同样做了预热）。
    """
    db.query(text, k=k, where=where, **spec)
    samples, ids, candidates = [], [], 0
    for _ in range(repeats):
        start = time.perf_counter()
        result = db.query(text, k=k, where=where, **spec)
        samples.append((time.perf_counter() - start) * 1000.0)
        ids = [hit["doc_id"] for hit in result["results"]]
        candidates = result["candidates"]
    return {"spec": spec, "ms": statistics.median(samples), "ids": ids,
            "candidates": candidates}


def _recall(ids: list, truth: list) -> float:
    if not truth:
        return 1.0                      # 这个条件下本来就没有正确答案：谁都不算漏
    return len(set(ids) & set(truth)) / len(truth)


def _find(measured: list, **spec) -> dict | None:
    for item in measured:
        if all(item["spec"].get(key) == value for key, value in spec.items()):
            return item
    return None


def _plan_text(spec: dict) -> str:
    if spec.get("backend", "brute") == "brute":
        return f"{spec.get('filter_mode', 'post')}+brute"
    return (f"{spec['filter_mode']}+ivf(nlist={spec['nlist']}, nprobe={spec['nprobe']})")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default=None, help="已有库的目录（--docs 0 时必给）")
    parser.add_argument("--docs", type=int, default=DEFAULT_DOCS,
                        help=f"合成一个这么大的库（0 = 用 --data-dir；默认 {DEFAULT_DOCS}）")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("-k", type=int, default=K)
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--nlist", type=int, default=DEFAULT_NLIST)
    parser.add_argument("--recall-target", type=float, default=DEFAULT_RECALL_TARGET)
    parser.add_argument("--out", default="reports/p8_optimizer_experiments.md")
    args = parser.parse_args(argv)
    # 报告里要逐字记下这次跑的是什么命令（P5 报告同样如此）：数字离开命令行就没法复核
    args.command_line = ("python scripts/experiment_planner.py "
                         + " ".join(sys.argv[1:]))

    data_dir = Path(args.data_dir) if args.docs == 0 else SYNTHETIC_DIR
    if args.docs == 0 and args.data_dir is None:
        parser.error("--docs 0 时必须给 --data-dir")
    if args.docs:
        print(f"[planner] 合成 {args.docs} 条到 {data_dir}（seed={args.seed}）…", flush=True)
        _synthesize(data_dir, args.docs, args.seed)

    with SentiDB(data_dir, build_embedding("hash")) as db:
        summary = db.analyze()          # 代价模型需要统计信息；这一步也顺带把库"定住"
        documents = list(db.storage.iter_documents(include_deleted=False))
        text = documents[len(documents) // 3]["text"]
        cases = _cases(db)
        specs = _specs(args.nlist)
        print(f"[planner] 库：{summary['n_live']} 条 / {len(summary['sources'])} 个来源；"
              f"查询串取第 {len(documents) // 3} 条文档；{len(specs)} 个候选计划 × "
              f"{len(cases)} 个用例 × {args.repeats} 次重复", flush=True)

        rows, verdicts = [], []
        for label, where in cases:
            truth = _run(db, text, where, {"backend": "brute", "filter_mode": "pre"},
                         k=args.k, repeats=args.repeats)
            measured = [_run(db, text, where, spec, k=args.k, repeats=args.repeats)
                        for spec in specs]
            for item in measured:
                item["recall"] = _recall(item["ids"], truth["ids"])
            auto = _run(db, text, where, {}, k=args.k, repeats=args.repeats)
            auto["recall"] = _recall(auto["ids"], truth["ids"])
            plan = db.explain(text, k=args.k, where=where)["plan"]

            eligible = [item for item in measured if item["recall"] >= args.recall_target]
            best = min(eligible, key=lambda item: item["ms"]) if eligible else None
            ceiling = max(item["recall"] for item in measured)
            need = min(args.recall_target, ceiling)
            ok_recall = auto["recall"] >= need - 0.05
            ratio = (auto["ms"] / best["ms"]) if best and best["ms"] > 0 else float("nan")
            rows.append({"label": label, "where": where, "auto": auto, "plan": plan,
                         "best": best, "ratio": ratio, "ceiling": ceiling,
                         "measured": measured})
            verdicts.append(ok_recall)
            print(f"[planner] {label}: 自动={plan['text']} {auto['ms']:.2f} ms "
                  f"召回 {auto['recall']:.3f} | 穷举最优="
                  f"{_plan_text(best['spec']) if best else '（无达标计划）'} "
                  f"{best['ms']:.2f} ms 召回 {best['recall']:.3f} | 比值 {ratio:.2f} | "
                  f"{'PASS' if ok_recall else 'FAIL'}（召回）", flush=True)

        _render(args, db, text, rows, specs, summary)

    failed = [row["label"] for row, ok in zip(rows, verdicts) if not ok]
    if failed:
        print(f"[planner] 判据①不达标：{failed}；**不要改判据**，先查代价模型与计划空间",
              file=sys.stderr)
        return 1
    return 0


def _render(args, db, text, rows, specs, summary) -> None:
    """把这次运行渲染成报告（与 P5 报告同一套写法：数字全部来自本次运行）。"""
    import json
    import platform

    out = Path(args.out)
    lines = [
        "# P8 计划选择实验报告：自动选 vs 穷举最优 vs 固定策略",
        "",
        "> 本报告的每个数字都来自 `scripts/experiment_planner.py` 的一次真实运行。",
        "> 数据是**合成**的簇状库（同一主题共享字符 bigram，HashingEmbedding 编码），",
        "> 只用来回答「同一查询下不同执行计划的延迟与召回差多少」；它不是检索质量评测",
        "> （那见 `reports/real_data_eval.md`），也不能用来支持任何关于真实语料的结论。",
        "",
        "## 1. 运行环境与口径",
        "",
        f"- 命令：`{args.command_line}`",
        f"- 库：{summary['n_live']} 条存活文档，{len(summary['sources'])} 个来源，"
        f"维度 {db.storage.stats()['dim']}；统计信息 `analyzed_at={summary['analyzed_at']}`",
        f"- 查询串：第 {len(list(db.storage.iter_documents(include_deleted=False))) // 3} 条文档"
        f"的正文；k={args.k}；nlist={args.nlist}；每条查询重复 {args.repeats} 次取**中位**",
        f"- 召回目标：{args.recall_target}（取自 P5 §5.3 的"可用工作点"判据）",
        "- **召回真值**：`pre+brute`（谓词命中的全部文档 + 精确打分）",
        "- 延迟含查询编码之外的全部执行开销；预热一次不计时（把 IVF 训练排除在外）",
        f"- 平台：{platform.platform()}；Python {platform.python_version()}",
        "",
        "## 2. 三条臂的对比",
        "",
        "| 用例 | 谓词 | 自动选（计划） | 中位延迟 | 候选 | 召回 | 穷举最优（达标） | "
        "中位延迟 | 召回 | 自动/最优 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        plan, auto, best = row["plan"], row["auto"], row["best"]
        lines.append(
            f"| {row['label']} | `{row['where'] or '（无）'}` | {plan['text']} | "
            f"{auto['ms']:.2f} ms | {auto['candidates']} | {auto['recall']:.3f} | "
            f"{_plan_text(best['spec']) if best else '（无达标计划）'} | "
            f"{best['ms']:.2f} ms | {best['recall']:.3f} | {row['ratio']:.2f} |")

    lines += ["", "## 3. 固定策略（用户的三种典型写法）", "",
              "| 用例 | post+brute 延迟/召回 | pre+brute 延迟/召回 | post+ivf@64 延迟/召回 | "
              "自动选 延迟/召回 |", "|---|---|---|---|---|"]
    for row in rows:
        cells = []
        for spec in ({"backend": "brute", "filter_mode": "post"},
                     {"backend": "brute", "filter_mode": "pre"},
                     {"backend": "ivf", "filter_mode": "post", "nlist": args.nlist,
                      "nprobe": 64}):
            item = _find(row["measured"], **spec)
            cells.append("（没测）" if item is None
                         else f"{item['ms']:.2f} ms / {item['recall']:.3f}")
        lines.append(f"| {row['label']} | " + " | ".join(cells)
                     + f" | {row['auto']['ms']:.2f} ms / {row['auto']['recall']:.3f} |")

    lines += ["", "## 4. 全部候选计划的实测数字", "",
              "| 用例 | " + " | ".join(_plan_text(spec) for spec in specs) + " |",
              "|---" * (len(specs) + 1) + "|"]
    for row in rows:
        cells = []
        for spec in specs:
            item = _find(row["measured"], **spec)
            cells.append("—" if item is None
                         else f"{item['ms']:.2f} / {item['recall']:.3f}")
        lines.append(f"| {row['label']} | " + " | ".join(cells) + " |")

    lines += ["", "## 5. 原始数据（JSON）", "",
              "供复核与二次分析：`(延迟 ms, 候选数, 召回)` 逐格记录。", "", "```json",
              json.dumps({"args": vars(args), "cases": [
                  {"label": row["label"], "where": row["where"],
                   "auto": {"plan": row["plan"], "ms": row["auto"]["ms"],
                            "candidates": row["auto"]["candidates"],
                            "recall": row["auto"]["recall"]},
                   "measurements": [
                       {"plan": _plan_text(item["spec"]), "ms": item["ms"],
                        "candidates": item["candidates"], "recall": item["recall"]}
                       for item in row["measured"]]} for row in rows]},
                  ensure_ascii=False, indent=2), "```", ""]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"[planner] 报告已写入 {out}", flush=True)
```

> **注意（`_render` 与 `main` 之间的两处对接口）**：`_render` 读 `row["measured"]`
> （第 4 节的逐格数字）与 `args.command_line`（第 1 节的命令），两者都必须由 `main` 备好
> ——上面的代码块里已经写好，实施时**不要**为了"少传一个字段"把它们删掉，否则渲染会
> `KeyError`，而那个错误发生在整轮测量跑完之后（最贵的位置）。

- [ ] **Step 2: 实跑**

Run: `python scripts/experiment_planner.py --docs 12000 --repeats 5`

Expected: 先打印合成与统计信息，再打印四条用例的 `[planner] …PASS（召回）`，最后
`报告已写入 reports/p8_optimizer_experiments.md`，退出码 0。整轮预计 1~3 分钟。

- [ ] **Step 3: 核对报告，特别是判据①与模型残差**

Run: `python -c "import pathlib;print(pathlib.Path('reports/p8_optimizer_experiments.md').read_text(encoding='utf-8')[:2000])"`

Expected: 报告里有四张表与第 5 节的 JSON；逐条核对：
* **判据①**（自动选的实际召回）四条全 PASS；
* **自动/最优比值**：若某条明显大于 1.5，说明代价模型在那一档选错了计划——把数字记下来，
  写进 `## 实施中发现的问题`（最可能的嫌疑是 `MASK_MS_PER_DOC`，它是单点测量）；
* **`pre` 与 `post` 的实测延迟差**是否与模型给的方向一致（高选择率时 pre 更快）；
* **IVF 与暴力的交叉点**：这张表里的实测数字应当与 P5 的结论同向（小 nprobe 快但召回低、
  全扫比暴力慢）。

**若判据①失败：不要改判据、也不要改召回真值。** 先把这次运行的完整输出与报告贴进
`## 实施中发现的问题`，再决定改模型还是改计划空间。

- [ ] **Step 4: 提交**

```bash
git add scripts/experiment_planner.py reports/p8_optimizer_experiments.md
git commit -m "test(experiments): 计划选择对比实验（自动选 vs 穷举最优 vs 固定策略）+ P8 报告"
```

## Task 15: README —— 让"统计 / 代价 / EXPLAIN"被正确地看见

**为什么这也是交付物**：spec §0.2 判据 1 是"任何人读完 README 前三段会把它归类为数据库系统"。统计信息、代价模型、`EXPLAIN` 是三个**最像 DBMS** 的东西——写进 README 才算真的补上了（README 里没有等于评委看不到）。

**Files:**
- Modify: `README.md`

- [ ] **Step 1: 在「四类操作」一节之后插入新的一节**

在 `README.md` 的 `### 四类操作：增 / 查 / 改 / 删共用同一套谓词` 那一节**之后**、`## 关键契约`
**之前**插入：

````markdown
## 统计信息、代价模型与 EXPLAIN（线 2）

**执行方式不再由用户指定**：`query` 的 `--backend` / `--filter-mode` / `--nlist` / `--nprobe`
默认全部"交给系统"。关系库里"用不用索引"只影响**速度**；向量索引是**近似**的，所以这里的
选择同时影响速度与**能拿回多少真正该拿回的文档**——代价因此是一个二维平面上的点
`(估计延迟, 估计召回)`，而不是一个数。显式给值等于把计划空间钉在那一条上（调试开关），
`EXPLAIN` 解释的永远是**真正会执行**的那个计划（两者共用同一处选择）。

```powershell
# 1) 收集统计信息（各来源条数 + 时间直方图）→ 库目录下的 stats.json（不需要模型）
python -m sentidb.cli analyze --data-dir data/mydb

# 2) 看一条查询会怎么执行：计划、代价估计、逐条候选与选择理由（也不需要模型）
python -m sentidb.cli explain --data-dir data/mydb --query "彩礼" --where "source = 'weibo'"

# 3) 查询按选出来的计划执行，输出里回显计划与理由
python -m sentidb.cli query --data-dir data/mydb --query "彩礼" --where "source = 'weibo'"
```

选计划的规则只有一句话：**先按召回目标划一条线（默认 0.90，取自 P5 报告 §5.3 的"可用工作点"
判据），再在达标的那半边里挑估计最快的**。一个都不达标时**不报错**：取估计召回最高的那个，
并在输出里如实说明"没有计划达到目标"——"质量没达标"可以连同结果一起交代，拒绝执行不行。

**没跑过 `ANALYZE` 时行为与改造前逐字相同**：那时选择率按 1.0（不过滤）估计，选出来的
一定是 `post+brute`（旧默认值）。所以旧脚本不破，而"跑一次 analyze"就是打开自动计划的开关。

### 常数从哪来（实验到系统的闭环）

| 常数 | 值 | 出处 |
|---|---|---|
| 暴力扫描每向量成本 | 1.10 µs | P5 报告 8 次测量（`brute.mean_ms / n` = 1.0646 ~ 1.1292 µs，均值 1.0963） |
| IVF 每次查询固定开销 | 0.30 ms | P5 报告每行用"`nprobe=1` 与 `nprobe=nlist` 两点"解出的截距（n ≤ 10 万：0.270 ~ 0.364） |
| IVF 每扫一个向量的成本 | 1.79 µs | 同上解出的斜率（n ≤ 10 万：1.7531 ~ 1.7919，取上端） |
| 全库掩码每文档成本 | 2.40 µs | 线 1 计划 Task 11 实测：3000 条文档建一次掩码中位 7.2 ms |
| recall ↔ scan_ratio 曲线 | 逐格抄录 | P5 报告 §3/§4 的两张 recall@10 表（簇状 / 随机 × 4 规模 × 5 个 nprobe） |

`tests/test_optimizer_cost.py` 会**打开 P5 报告重算一遍**：常数与报告对不上就红。凡不是实测的
地方（千条级库上的外推、`and/or` 的独立性假设、直方图的桶宽精度、`post` 召回估计的均匀独立
假设）都在代码注释与报告的"已知的取舍"里写明了误差方向。

### 统计信息放在哪、什么时候作废

`stats.json` 与 `meta.json` 是**两个文件**：后者是"这个库是什么"（维度/模型/事件参数，
创建时写一次、极少变化），前者是"这个库现在长什么样"（每次 `ANALYZE` 整份重写）。
统计信息是**派生数据**——删掉它不影响任何查询的正确性，只会让规划器失去估选择率的依据。

它也是**可过期的**：`n_docs` / `n_live` / `n_deleted` 三个计数一旦与当前存储对不上就判为过期，
**不再参与规划**（`info` 与 `query` 都会如实提示"已过期/未收集"，重跑一次 `analyze` 即可）。
写入即失效：任何 `add` / `delete` / `update` 都会让那份统计脱离现实，而这是**按计数比对判定**的，
不是靠一个内存标志——换一个进程、换一次打开，判据照样成立。
````

- [ ] **Step 2: 快速开始里补两行**

在 `## 快速开始` 的命令清单里（`import` 那条之后）插入：

```powershell
# 统计信息（各来源条数 + 时间直方图）与"这条查询会怎么执行"
python -m sentidb.cli analyze --data-dir data/mydb
python -m sentidb.cli explain --data-dir data/mydb --query "彩礼" --where "source = 'weibo'"
```

- [ ] **Step 3: 核对全仓库的旧说法**

Run: `grep -rn "\-\-filter-mode" README.md reports/ scripts/`

Expected: 只剩"默认 auto / 调试开关"的新说法；若还有"用 `--filter-mode` 决定谁先谁后"这种
**把执行方式交给用户**的旧文案，一并改掉（spec §1 诊断第 2 条要修的正是这句话）。
`reports/course_report.md` 里若有 `query --filter-mode post` 的用法，改写成"不指定即自动"，并
就地注明"换的是写法，实测数字一个都没动"。

- [ ] **Step 4: 提交**

```bash
git add README.md reports/course_report.md
git commit -m "docs(readme): 统计信息、代价模型与 EXPLAIN 一节（常数出处 + 调试开关的语义）"
```

---

## Task 16: 端到端验收 + 收尾

**Files:**
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写端到端验收测试**

追加到 `tests/test_cli.py` 末尾：

```python
def _plan_text(out: str) -> str:
    """从 `explain` 的输出里取出"选择：xxx"那一行的计划名。"""
    for line in out.splitlines():
        if line.startswith("选择："):
            return line[len("选择："):].strip()
    raise AssertionError(f"explain 的输出里没有"选择："那一行：\n{out}")


def test_analyze_explain_and_automatic_planning_end_to_end(cli, tmp_path, dataset):
    """线 2 的验收：建库 → EXPLAIN（未收集）→ ANALYZE → EXPLAIN/query 同一个计划 →
    强制开关照办 → 数据变了统计立刻判过期。

    这条链必须在**同一次 CLI 调用序列**里走通（不是几个独立用例）：它验的是
    "统计信息真的落盘了、EXPLAIN 与执行说同一件事、写完一条之后那份统计不再被使用"。
    """
    db = tmp_path / "db"
    assert cli("import", "--data-dir", str(db), "--input", dataset)[0] == 0

    code, out, err = cli("explain", "--data-dir", str(db), "--query", "地震", "-k", "3")
    assert code == 0, err
    assert "统计：未收集" in out
    assert "选择：post+brute" in out

    code, out, err = cli("analyze", "--data-dir", str(db))
    assert code == 0, err
    assert "已写入" in out

    code, out, err = cli("explain", "--data-dir", str(db), "--query", "地震", "-k", "3",
                         "--where", "doc_id = 0")
    assert code == 0, err
    assert "统计：已收集" in out
    explained = _plan_text(out)

    code, out, err = cli("query", "--data-dir", str(db), "--query", "地震", "-k", "3",
                         "--where", "doc_id = 0")
    assert code == 0, err
    assert f"计划：{explained}" in out          # EXPLAIN 说的就是 query 做的
    assert "命中：1 条" in out

    # 调试开关：把计划空间钉在 post 上，系统照办
    code, out, err = cli("query", "--data-dir", str(db), "--query", "地震", "-k", "3",
                         "--where", "doc_id = 0", "--filter-mode", "post")
    assert code == 0, err
    assert "filter_mode=post" in out and "计划：post+brute" in out

    # 数据变了：统计信息立刻判过期，并如实提示（而不是继续用过期统计选计划）
    assert cli("update", "--data-dir", str(db), "--doc-id", "0",
               "--source", "weibo_moved")[0] == 0
    code, out, err = cli("query", "--data-dir", str(db), "--query", "地震", "-k", "3",
                         "--where", "doc_id = 0")
    assert code == 0, err
    assert "提示：已过期" in out
```

- [ ] **Step 2: 跑验收测试与全量**

Run: `python -m pytest -q tests/test_cli.py -k end_to_end ; python -m pytest -q`

Expected: 验收用例 PASS；全量 `715 passed, 1 deselected`。若验收 FAIL，**先修实现**，
不要改这条测试的断言——它测的就是本计划的验收标准。

- [ ] **Step 3: 交付前的三条核对**

1. `grep -rn "filter_mode\|nprobe" src/sentidb/` → 逐处确认"计划怎么选的"与"怎么执行的"没有第二
   个岔路口（`search_similar` 那条独立路径是**刻意保留**的，不在本轮范围）。
2. `git diff --stat` → 确认没有碰 `storage/vector_segment.py` / `tombstones.py` /
   `events/`：**本计划不动盘上格式**（spec §6 把线 3 排在这之后）。
3. `python -m pytest -q` → `715 passed, 1 deselected`，且既有 639 条**一条都没被删**
   （只允许就地改写断言，见 Task 8 的那一条键集）。

- [ ] **Step 4: 提交**

```bash
git add tests/test_cli.py
git commit -m "test(cli): 线 2 端到端验收——ANALYZE → EXPLAIN → 自动选计划 → 过期提示"
```

---

## 完成标准（对应 spec §5.2 的"怎么算完成"）

- [ ] **统计信息 + `ANALYZE`：收集并持久化**（各来源条数、时间分布直方图）→ Task 1/2/3/9。
  谓词选择率不进盘上文件（它是**谓词的函数**，不是库的属性）：`ANALYZE` 存算它所需的两样，
  `estimate_selectivity` 现算，并由 `EXPLAIN` 打印出来。
- [ ] **代价模型是二维的**（速度 ↔ 召回）→ Task 4/5：每个候选计划给出 `(估计延迟, 估计召回)`；
  召回一侧来自 P5 实测曲线的插值，延迟一侧来自 P5 标定的每向量成本。
- [ ] **自动选择执行方式，`--filter-mode` 退出用户界面**（降级为调试开关）→ Task 8/11/13：
  `db.query` 与 CLI/Web 的默认值都变成"交给系统"；显式给值 = 钉住计划空间。
- [ ] **`EXPLAIN` 输出计划 + 代价估计 + 选择理由，且理由可被数据验证** → Task 6/7/10：
  理由是模型算出来的数字（含"哪条候选为什么没被选"），候选表逐条列出；`test_explain_and_query_
  choose_the_same_plan` 与 `test_the_choice_follows_the_cost_model_not_a_hardcoded_table`
  两条用例分别从"同一处选择"和"换掉模型选择就变"两个方向钉住它不是假 `EXPLAIN`。
- [ ] **同一查询，系统自动选 vs 穷举最优 vs 固定策略，有延迟/扫描量对比表** → Task 14 与
  `reports/p8_optimizer_experiments.md`（表里有中位延迟、候选数、召回、自动/最优比值）。
- [ ] `python -m pytest -q` 全绿，且既有 639 条测试**一条都没被删**（只允许改写成新写法）。
- [ ] README 让这三件事被看见（spec §0.2 判据 1）→ Task 15。

## 已知的取舍（要在报告里如实写）

1. **模型在 nprobe 小的几格上低估 IVF 延迟最多 32%**（实测 1 万/簇状/nprobe=16：2.032 ms，
   模型 1.419 ms），方向是**对 IVF 略偏乐观**。绝对值都在 3 ms 以内，且不改变"该不该用 IVF"
   的量级判断，但它是已知的系统性偏差。
2. **`MASK_MS_PER_DOC = 2.40 µs` 是单点测量**（线 1 计划里 3000 条文档、热缓存下的中位 7.2 ms），
   是这份模型里最脆的一个常数——它**决定 pre 与 post 的胜负**（掩码 2.4 µs/文档 vs 打分
   1.1 µs/向量）。Task 14 的实测表是它的复核手段；若实测与模型给的取舍方向不符，改的是这个常数，
   不是判据。**Task 14 复核过了，没有改它**（p8 报告 §9/§12：探针量到 3.25 ~ 5.68 µs/文档，
   但那个探针跑在刚合成过 12000 条文档的同一个进程里，不足以判定标定错了；能站住的只有
   比价方向）。同一次复核**改了 `pre` 路径的两个新常数**，见"实施中发现的问题" F24。
3. **`post` 的召回估计建立在"候选与谓词独立"的假设上**（`_post_recall`）。谓词与相似度相关时
   （按来源筛、而来源与话题相关）真实召回会偏离估计。方向是**宁可偏保守**（低估 post 的召回 →
   更容易选更慢但不会漏的 pre）。
4. **`and`/`or` 用独立性假设**：`source = 'weibo' and source = 'zhihu'` 的真实选择率是 0，模型给
   0.125（Task 2 的用例把这个误差钉在明处）。用得最多的形状（单字段区间 + 白名单）不受影响。
5. **时间直方图只有 16 桶**：靠窗口边界的桶摊分，误差最多**一个桶宽**（Task 2 的用例里有
   0.333 对真值 0.5 的例子）。桶宽随数据跨度变化，跨月的数据上这个误差是小时级。
6. **`min_score` 不进代价模型**：它是打分之后的门槛，会改变"通过了多少条"，但模型里的候选
   充足性只看选择率。带 `min_score` 的查询可能选到 `post` 而结果不足 k（那时 `exhausted=True`
   会如实报告）。`event_ids` 进了模型（用内存反向视图精确算），`min_score` 没有。
7. **千条级库上的延迟是外推**：P5 的最小规模是 1 万，而演示库是千条级。曲线一侧用 1 万那一行
   （`EXPLAIN` 会标注"是外推"）；延迟一侧的线性外推在暴力上最安全（成本正比于行数）。
8. **`recall_target` 默认 0.90 是策略，不是测量**（取自 P5 §5.3 的"可用工作点"判据）。调大更贵
   更准、调小更省更易漏；`EXPLAIN` 会把当前目标与"没达标"如实说出来。
9. **召回曲线取簇状那一列**（本项目真实数据是语义簇状）；`random` 那列只进标定表与对照实验，
   不参与在线决策。所以模型对"均匀随机的高维数据"是不适用的（P5 §5.3 的结论本来就写着
   那种数据上不要用 IVF）。
10. **`query` 的结果字典多了三个键**（`plan` / `plan_reason` / `statistics`）：这是一个**契约
    变更**，`tests/test_query.py` 的键集断言已就地改写。既有调用方读的是原来的键，不受影响。
11. **`search_similar` 不自动选计划**（明说）：它没有谓词这一维，`--backend` 仍是显式选择。
    Web 的 `/api/search` 走的是 `query`，所以它自动——两条路的差别是刻意的。
12. **统计信息不参与崩溃恢复、也不计入 `info` 的文件大小统计**：它是派生数据（可从 `docs.jsonl`
    重算），损坏时按"没有统计信息"处理并**带上原因**（`stats.json` 读不懂 ≠ 从没跑过 ANALYZE）。
13. **空库上所有候选计划的估计都相同**（0 ms / 召回 1.0），选择退化成按计划名的固定顺序
    （`post+brute`）。这是刻意的：让曲线表在 0 条数据上给出"nprobe=1 召回 0.226"没有意义。
14. **`stats.json` 的写入是原子的（临时文件 + `os.replace`），但没有 fsync**：与 `fsync=False`
    的段写入同一档（进程崩溃可恢复、掉电不行）。统计信息丢了只是重跑一次 `analyze`。
15. **`pre` 路径的两个常数（F24 重标定新增）各有自己的误差方向**：
    `PRE_SCAN_MS_PER_DOC = 1.36e-3`（每次 `pre` 查询固定收一遍全库顺序读）在
    `pre + ivf` 的小 nprobe 上**高估**（`read_all_vectors` 读的是全库，而那条路的候选池
    只有被探测的几个桶：12000 条上 nprobe=16 时约 +9 ms）；`PRE_MS_PER_VEC = 6.80e-3`
    （`pre` 的打分内核，比 `post` 的贵 5 ~ 6 倍）正比于**命中行数**，与执行器的
    `normalize_rows(full[ids])` 逐字对应。两者在"没有文档级谓词"那一格上一起把
    `pre+brute` **高估** 29% ~ 65%（掩码走了快路而模型照样收费）；反方向（带谓词时
    `MASK_MS_PER_DOC` 低估 1.8 ~ 2.4 倍）**本次没有修**，理由与所需的新测量写在 F24 推论 4。
    两个常数的相对不确定度：`PRE_MS_PER_VEC` 约 ±10%、`PRE_SCAN_MS_PER_DOC` 约 ±30%
    （后者那个探针四次相位量到 11.1 ~ 16.2 ms）。

## 与线 3 / 线 4 的边界（重申）

- **线 3（分段存储 + 多段归并 + 按段墓碑 + compaction）一行都不碰**：本计划不动盘上格式、
  不改 `format_version`、不动 `vectors.seg` / `docs.jsonl` / `tombstones.log` 的布局。
  线 3 落地之后，本计划的**计划空间会长出一个新维度**（扫几段），那时 `cost.candidates` 与
  `Plan` 需要扩展——这是设计上留好的口子（`Plan.key()` 就是"计划的身份"），但**现在不做**，
  也不为它预留空字段。
- **§5.3 的迭代过滤**单开一个计划（理由见"范围与前置"第 1 条）：它会改 `candidate_schedule`
  的轮数与候选策略，而本计划的 `_rounds` / `_post_recall` 正是按现有策略标定的。两件事同时
  做的话，"模型算错了"与"执行器改了"将无法区分。
- **重跑受影响的既有实验**（spec §6 最后一行）在本计划之后：P8 报告只覆盖计划选择，
  P4/P5/P7 与 `real_data_eval.md` 的数字都不受本计划影响（本计划不动存储与索引语义），
  但 README 与课程报告里凡出现 `--filter-mode` 的用法都要跟着改（Task 15 第 3 步）。
