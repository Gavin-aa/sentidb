# 05 探索与理解数据 —— 审查（研究面 05）

> **STATUS：审查完成。** 对象：`docs/superpowers/specs/research/05-explore.md`（680 行）、
> `docs/superpowers/plans/research/05-explore.md`（439 行）、`src/sentidb/mmcmd/profile.py`（1650 行）、
> `src/sentidb/webpages/profile.py`（910 行）、`tests/test_mm_profile.py`（1173 行 / 45 条）、
> `tests/test_web_profile.py`（908 行 / 27 条）、`scripts/mutation_research.py` 的 `MUTRES03`。
> **起点 HEAD `4305b30`**；审查中途另一路把 D-97 修复提交成 `da84a0a`（`relational/merge.py` 等），
> 我读的 `loader.py` 因此跨了两个版本（本文引用处都标了行号，两版在相关段落上一致）。
> 环境：Python 3.11（`C:\...\Python311\python.exe`）、`HF_HUB_OFFLINE=1`；
> 真库 `_scratch/bge/mm` + `_scratch/bge/app.db`（admin / demo1234，已登录）。
> **没有改任何源码**：六份在审文件（设计 / 计划 / 两处实现 / 两份用例）与 HEAD 逐字节相同
> （`git status` 对它们为空，设计稿与计划稿无改动）；9 次变异（7 条手工 + `MUTRES03` + 反向 canary）
> 逐条还原，`mmcmd/profile.py` 收尾 sha256 `A5BCCAC8…DC9FA`（= 开工时的值），
> `git status --porcelain -- src/sentidb/mmcmd/profile.py src/sentidb/webpages/profile.py
> src/sentidb/webpages/db_views.py tests/test_mm_profile.py tests/test_web_profile.py` **为空**。
> ⚠️ 工作树里另有**别人的**三处动静（不是我动的、也没被我提交）：`src/sentidb/storage/segments.py`
> 一句 `# MUTR02 反向 canary`（来自 `scripts/mutation_line5_task1_segment_kind.py`）、
> `docs/superpowers/reviews/research/` 下的 02 / 03 / 04 三份 的并发修改、以及 `da84a0a` 那次提交。
> 所以本文不拿"整棵树干净"当证据，只拿**这几个文件的字节和 sha** 当证据。

---

## 结论（一句话）

**"缺席被命名了"这一半做到了（三态 / 10 码 / 24 条 / 12 条 / `--kind` 只裁展示全部落地，真库读数可复算），
但这份说明书把三类"我们自己造成的缺席"写成了"数据的性质"——`structured_missing` 的 3 条
（粉丝数是被我们自己的合并规则抹掉的，不是这 39 人没有）、8 条 `all_null` 里的 3 条
（`user.voteup_count` / `thanked_count` / `found_via` 在装载器的投影里**从不被写**）、
以及 `follower_output=no` 的 `why`——而 12 条可问性里有 **5 条**的理由站不住（最刺眼的是
`bot_detection`：库里根本没有机器人标签，它却用"最近似的标注只有 18 个正例（要 ≥30）"来解释"不能答"，
同一句里还列出 `user.is_vip 184 个正例`）；判据侧 72 条全绿、7 条手工变异里 5 条被咬住，
但**我把 `structured_missing` 的因果改成相反的话，72 条仍然全绿**。**
⇒ "研究者读完它能不能正确判断我能做什么"：**能判断"现在能不能"，判断不了"为什么不能、能不能补救"**，
而后者恰好是 D-97 点名要改的那一句。

---

## spec 忠实度（表）

判据总量核对：`tests/test_mm_profile.py` **45 条**、`tests/test_web_profile.py` **27 条**，
合计 72 条 **71.36 s 全绿**（真库在位）。其中 **25 条**用 `@needs_real_library` 挂在
`_scratch/bge/mm` 上——真库不在的机器上它们全部 **skip**（见 P2-6）。

| # | 契约 | 判定 | 落点 / 证据 |
|---|---|---|---|
| 1 | spec §3.2 每列十四格、**一格都不许省** | **实现** | `mmcmd/profile.py:354-424`；真库 `len(columns)==64`、`{ok:44, too_many_values:3, all_null:8, no_rows:9}` |
| 2 | §3.2 缺席三态（+`mixed`）的名字 | **实现** | `:384-393`；真库四态都出现（`mixed` 只由夹具覆盖，`test_a06b`） |
| 3 | §3.2 `too_many_values` **仍然给精确 `n_distinct`** | **实现** | `:390-391`（只截 `top_values`，不丢计数）；`user.src_id 1139`、`user.name 1127` |
| 4 | §3.2 字段表"`top_values`：数值列 ⇒ 空" | **不一致（已登记）** | `:395-402` 对 `n_distinct ≤ 12` 的数值列也给取值表；docstring 登记 #3 承认与 §3.2 冲突，选了 §3.8（`{1:483、-1:383、0:273}`）。⚠️ 它同时让 `pin.source_pin_id` 的 19 位 id 进了取值表（见 P2-5） |
| 5 | §3.3 观测窗 = `committed_at` 逐号问，**不是 `head`** | **实现** | `:442-466`；真库 `commits 2 / span 3 / contiguous true`，夹具 `commits 5 / head 6`（`test_a10`） |
| 6 | §3.3 `span_days` / `covered_days`（北京切日）/ `newest_gap_days`+负值报警 | **实现** | `:489-513`；真库 36.4 天；负值 `clock_warning` 由 `test_a12` 咬住 |
| 7 | §3.4 **十二条**判据、`why` 从 `evidence` 拼 | **实现** | `:1213-1242`；真库 `3 yes / 3 partial / 6 no`，与计划 §6-15 逐条相同 |
| 8 | §3.4 **标题**写"十种问法" | **spec 自身矛盾** | `spec:343`（"十种问法"）vs `spec:350-361`（12 行）vs `spec:291`（"十二种"）。实现按 12 条做，正确 |
| 9 | §3.5 统计口径（nearest-rank / `n_missing=n_live-n_present` / 空串与 NULL 分开 / `False` 不是 0 / 不给 mean / 时区） | **实现** | `:230-240, :368-370, :415-419`；全仓无 `mean` 字段。`_nearest_rank` 用 `floor(x+0.5)` 显式避开银行家舍入 |
| 10 | §3.6 **十条码**、逐条由读数触发、每条带"会让什么变假" | **实现（措辞见 P0-1）** | `:199-204, :1248-1391`；真库 `24 条 / 10 种`，`Counter` 与 A-24 逐字相同 |
| 11 | §3.6 `heavy_tail` 触发式 = `max ≥ 100 × p50` | **不一致（已登记，且代价是漏报）** | `:1357` 多了 `max ≥ 10 × p90` + 主码豁免。登记 #1 说目的是"让本库恰好 2 条"；**后果**：`article.like_count`（234×）与 `article.favorite_count`（266×）被藏掉（P1-4） |
| 12 | §3.6 `structured_missing` = "同一列在两个 `detail_state`/`depth` 分组上 `missing_rate` 差 ≥ 50pp" | **实现（但语义见 P0-1）** | `:639-695`（分层列由数据算，无手写清单）+ `:1302-1314`；真库 3 条、`by=detail_state` |
| 13 | §3.7 JSON 形状 | **实现 + 6 个自造键** | `:1403-1432`。自造：`observation.missing_seq`、`columns[].long_text`、`temporality.{p25,p75,p90,n_months,invalid}`、`graph.{relations,relation_edges}`；`Gap.kind` 被刻意挡在 JSON 外（正确）。`clock_warning` / `missing_keys` 是计划 A-12 与 spec §3.7 要的，不算自造 |
| 14 | §3.7 硬约束 1：`--json` 里**不放墙钟** | **实现** | 两次运行 sha256 相同（`01D11D99…17E28`），42,715 B |
| 15 | §3.7 硬约束 2：`top_values` 最多 12 + `other` | **实现，但没有任何判据** | `:154`；M6 把它改成 1000，**72 条全绿**（P2-2） |
| 16 | §3.7 硬约束 3：长文本判定**由数据算**（`p90>64` 或 `vector_text` 指的正文列） | **实现** | `:381-382`；`test_a06b` 用一列改名的 250 字正文咬住"没有手写清单" |
| 17 | §3.8 人读形态逐行 | **实现** | `:1509-1621`；实测 **121 行 / 13,554 B**（spec 估 ≈113 行、上界"≤130"；A-30 断 ≤130 行 / <64 KB） |
| 18 | §4.1 `--kind` **只裁展示** | **实现** | `:1397-1432`；`--kind comment` ⇒ 9 格全 `no_rows`，而 `observation/vectors/graph/integrity/answerability/kinds` 与不带时**逐字相同**（`test_a31`；我把它改成"也裁 `vectors.by_kind`"，立刻红） |
| 19 | §4.1 `--app-db` "只读它算 `store_id`，**不需要登录**" | **未实现（已登记）** | docstring 登记 #4；实测 `--app-db <不存在的路径>` ⇒ **退 3**「app.db 不存在…先用 `mm-account --init`」——比 `mm-info` 那道门更前一步。研究者要拿到一份画像，先得有一个已登录的旁路库 |
| 20 | §4.2 空库：`commits=0`、每格 `no_rows`、`answerability` 全 `no`、**`gaps` 恰好 1 条 `no_rows`** | **实现（最后一条与字面不符）** | `test_a33`：只声明一类的空库 1 条；**六类全空的库 6 条**（每条 `no_rows` 按 kind 一条）。与 §3.6 的粒度规则自洽、与 §4.2 的字面冲突；测试 docstring 登记了，**模块 docstring 的六条登记里没有**（P2-4） |
| 21 | §4.2 `mixed` 不给范围类字段 | **实现** | `:374-379` 只在 `value_kind=="number"` 时排序取分位 ⇒ `min/max` 为 `None`；`test_a06b` 断 `rating.min is None` |
| 22 | §4.3 代价（全表扫 0.55 s / `--json` < 64 KB） | **实现（略慢）** | 实测 **0.61 s**、**42,715 B**（目标 <64 KB 达成；`mm-stats --json` 是 1,070,594 B） |
| 23 | §4.4 只读（不建空段、不写审计、不动 app.db） | **实现** | `test_a34`（真库目录逐字节）+ `test_a34b`（`comment.rows` 仍不存在） |
| 24 | §5.1 不做时间过滤、不引入观测序列 | **实现** | `--help` 无 `--since/--until`；`observation` 只读 `committed_at` |
| 25 | 计划 §0 / §5：采集器落 `src/sentidb/profile.py`、页面落 `webpages/db_views.py` | **不一致（一半登记）** | `src/sentidb/profile.py` **不存在**；采集器与门面同住 `mmcmd/profile.py`（docstring `:26-34` 登记了"文件边界只允许后者"）。页面落成新模块 `webpages/profile.py`——**这一处没登记** |
| 26 | 计划 T7 / **A-36**：P18 的 `entry is None` 那一支改成三态名 | **未实现** | `webpages/db_views.py:2268`（`live==0` 支）与 **`:2272`（`entry is None` 支）仍写「还没有行」**。P18 = `/db/schema`（`db_views.py:2196`）。⇒ spec §1.1 的病根只在**新页面**上治了，旧页面照旧对 11 列说假话 |
| 27 | 计划 T8 / **A-41**：P14 的「今天没有命令报出它」 | **未实现** | `db_views.py:453` 原文未动；`_info()` 只有 4 条正则 |
| 28 | 计划 T8-2：`mm-relational --author` 的 help | **实现（不在本文件内）** | `cli.py:7761-7763` 已改成「32 位 hex 主码…也收 url_token（本命令解析成主码）」 |

### 1.1 实现者自登记了六条，我补三条它没登记的

`mmcmd/profile.py:97-131` 有六条诚实的登记（heavy_tail 护栏 / bot 限定内容 kind / 数值列也给取值表 /
`--app-db` 要登录 / 两个"≥30"的门 / 分层各 ≥30 行）。**没登记的**：

1. **空库的 `no_rows` 条数**（§4.2 说 1 条，六类空库给 6 条）——只在 `test_a33` 的 docstring 里说了。
2. **页面的落点**（`webpages/profile.py` 而不是计划写的 `db_views.py`）。
3. **A-36 / A-41 两条计划判据没做**——不在任何登记里，而它们是 plan §0 写的
   "唯一允许越界到别处的改动"的一部分。做完的只有 T8-2。

### 1.2 spec 自己还有两处对不上（实现选了其中一边，都选对了）

- §3.6 的 `heavy_tail` 写"本库 2 条"，但按它自己的触发式 `max ≥ 100×p50` 会命中 **4 条**
  （多出 `article.like_count 234×`、`article.favorite_count 266×`，另有 `article.src_id` 1.9 亿×）。
  实现为了让读数对上"2"，加了一条 p90 护栏（登记 #1）——**用护栏去凑一个数，而不是去描述数据**，见 P1-4。
- §3.2 的字段表与 §3.8 的样例行对"数值列要不要取值表"给出相反答案（`gender` 那行）。
  实现选 §3.8，登记了。

---

## 判据质量（含你手工验过的）

### 2.1 四种恒真形态

| 形态 | 结论 | 证据 |
|---|---|---|
| ① 恒抛 | **没有** | A-33 断的是"退 0 + 具体读数"（`test_mm_profile.py:1075-1116`），没有 `pytest.raises`；A-28 是"整体 `json.loads` 成功" |
| ② 双侧过滤后的 set 差 | **有 1 处** | `test_a01b:430` 的 `assert n_present + n_missing == n_live` 是**按定义恒真**的（`n_missing := n_live - n_present`），任何实现都过；同一条里真正有牙的是 `:432` 的 `n_live == users["live"]` 与 `:433` 的 `== 30`。`test_a13b:688` 的 `covered_days == len(days)` 两侧都调 `profile._day`（同源），它能咬住只是因为前面 `:678` 另断了一次"北京 2 天 / UTC 1 天" |
| ③ 断言取的值在正误实现下相同 | **有 2 处确认**（另有 1 处半） | ① **A-25**（`:919-924`）扫的是**词汇**（`假答案/假话/无意义/少一条`），每条 note 都以"是假答案"结尾 ⇒ 因果写反也过（M5，见 2.2）；② **12 条上限**（`:154`）无判据（M6）；半处：**A-27** 的三个数（`:943-954`）只断"哪两列命中"，不断"护栏该不该有"——它接受的正好是护栏之后的输出 |
| ④ 锚点钉在不执行的代码上 | **没有** | `mutation_research.py` 的锚点全部从源码现取并断"恰好 1 次"；我另做的 7 条变异 `--check` 也逐条 `hits=1` |

### 2.2 手工改坏 9 条（逐条还原，sha256 校验）

> 方法：7 条手工变异每改一处前，先把 `mmcmd/profile.py` 整份拷到 `%TEMP%\review05\profile.py.bak`
> （sha256 `A5BCCAC8…DC9FA`），改 str 前先 `assert 命中 1 次`，跑完立刻整份拷回并**再算一次 sha256**；
> `MUTRES03` / `R0` 走 `scripts/mutation_research.py` 自己的备份与还原（它的还原也逐字校验通过）。
> 收尾 `git status --porcelain` 里这五个文件为空。

| # | 改坏什么（锚点行） | 点名判据 | 结果 |
|---|---|---|---|
| M1 | `n_missing = 0 if n_present else n_live`（`:368`，计划 M01） | A-01 / A-01b | **红（咬住）** `2 failed` |
| M2 | `"commits": head`（`:458`，计划 M06） | A-10（夹具） | **红（咬住）** `1 failed 4 passed`；真库侧的 A-10b 照旧绿——印证计划 §3 的"本库恒真" |
| M3 | 去掉 `heavy_tail` 的 p90 护栏（`:1357`，回到 spec 字面式） | A-27 / A-24 | **红（咬住）** `2 failed`（`article.like_count` 等进来，分布变了） |
| M4 | 让 `--kind` 也裁 `vectors.by_kind`（`:1424`，计划 M17 的邻居） | A-31 | **红（咬住）** `1 failed` |
| M5 | **把 `structured_missing` 的结论改成相反的话**（`:1313`）：原「按它做的任何比较都混了分组，结论是假答案」→「这些人在平台上本来就没有这个数（人群属性，不是我们的处理）…」 | 全部 72 条 | **绿（未被咬住）** `72 passed` —— **本次审查最重的一条判据缺陷** |
| M6 | `TOP_VALUES_LIMIT = 12` → `1000`（`:154`） | 全部 72 条 | **绿（未被咬住）** `72 passed`；`--json` 涨到 106,139 B 也没人管 |
| M7 | `bot_detection` 的候选去掉内容 kind 限定（`:1080`，计划式"存在二值列"） | A-22 / A-23 | **红（咬住）** `2 failed` |
| R3 | `scripts/mutation_research.py` 的 `MUTRES03`：三态塌成一种（`profile.py` 的 10 行状态机） | `test_web_profile.py::test_the_three_absences_look_different` | **KILLED**（`assert {'no_rows'} == {'all_null', ...}`）——**变异脚本本身是好的**，它改的是真代码、跑的是 PAGE 那条判据 |
| R0 | 反向 canary：`aggregate.py` 只加一句注释 | A1 | **SURVIVED**（设计如此）——证明"全杀"不是"把所有东西弄红" |

**M5 为什么最重**：`structured_missing` 是这份交付里唯一一条"解释数据生成机制"的读数，
也是 D-97 明文说"被污染"的那一条。它的 `note` 是**纯自然语言**，而判据只有 A-25 的词汇扫描。
于是：**因果写反 = 判据全绿**。这不是"少写了一条用例"，是"这一格的语义没有任何东西在管"——
而 spec §3.4 自己要求 `why` 必须由 `evidence` 拼（"否则文案与读数会漂，而漂了没人发现"），
`note` 走的却是反方向：先有文案，再没有人断。

**M6 与 M3 是一对**：一条是"契约常数没人守"，一条是"为了凑 spec 的数而加的护栏没人审"。

### 2.3 另外三条判据弱点（不改代码也能看出来）

1. **A-22 亲手证明了 `bot_detection` 的规则是机械的**：夹具里把 `is_collapsed=1` 从 2 条改成 40 条，
   `bot_detection` 就从 `no` 变 `yes`（`:842-855`）。也就是说：**只要有任一内容侧二值列有 30 个正例，
   它就说"机器人检测可做"**，与"有没有机器人标签"完全无关。这条用例本意是"防恒真"，
   实际记录下了规则的荒谬。
2. **A-24 是这份用例里唯二真正承重的判据**（另一条是 A-02 的 64 格）。它断的是
   `Counter(code)` 逐字相等 + 若干 `(code, where)`，少报/多报/粒度漂都红。M3 就是被它顺手抓住的。
3. **25/45 条挂在真库上**：`_scratch/bge/mm` 是工作库、不进仓。换一台机器跑 `pytest tests/test_mm_profile.py`
   有 25 条 **skip**——包括 A-24（24 条缺口的分布）、A-27（三个重尾数）、A-31/A-32、A-34。
   夹具侧补了一半（`a01b/a02b/a06b/a13b/a24b/a27b/a34b`），但"真库 24 条 / 10 种码"这件事
   在别人的机器上**没有任何东西在证明**（P2-6）。

---

## 研究者视角的真实体验（贴输出）

> 全部在真库上跑：`python -m sentidb.cli mm-profile --store _scratch\bge\mm --app-db _scratch\bge\app.db`。
> 人读 **121 行 / 13,554 B / 0.61 s**；`--json` **42,715 B**、两次 sha256 相同。

### 3.1 首屏（前 19 行）

```
库路径：_scratch\bge\mm
store_id：35925e8f8a17
head：2  next_seq：3
实体行：1756（活 1756 · 删 0）
观测窗：2 次提交 · 2026-11-08T09:46:36+08:00 → 2026-11-08T09:46:39+08:00（3 秒）
内容时间：2014-04-03 → 2026-10-03 · 最新内容比首次入库早 36.4 天
  user       1139 行 · 暂不显示 —— 这一类没有时间列 created_at / updated_at
  question     84 行 · 2014-04-03 → 2026-09-29 · p50 2025-10-27 · 79 天有内容 · 44 个月
  answer       84 行 · 2018-10-24 → 2026-10-01 · p50 2026-08-20 · 62 天有内容 · 21 个月
  article     178 行 · 2016-09-20 → 2026-10-01 · p50 2024-12-08 · 156 天有内容 · 45 个月
  pin         271 行 · 2020-05-01 → 2026-10-03 · p50 2026-05-06 · 196 天有内容 · 50 个月
  comment       0 行 · 这一类没有行
覆盖（64 列：有值 47 · 全空 8 · 无行 9）：
kind      column               有值/活行  缺    空串  不同值  这一列长什么样
user      src_id               1139/1139  0     0     1139    取值过多（1139 个，只给计数）
user      url_token            1139/1139  0     0     1139    取值过多（1139 个，只给计数）
user      name                 1139/1139  0     0     1127    取值过多（1127 个，只给计数）
user      headline             1139/1139  0     0     715     715 个不同值
user      gender               1139/1139  0     0     3       {1:483、-1:383、0:273}
```

这一屏是**好的那一半**：三种"没有"各有名字，`0/1139` 与 `—/—` 不再混；两个时间并排；
"最新内容比入库早 36.4 天"是这一节最有用的一句（它单独就能否掉"按入库时间做事件轴"）。

### 3.2 缺口段（24 条里最要紧的那些；同形的合并成一行）

```
缺口（24 条 · 10 种码）：
  - [all_null] answer.excerpt：84 行全是 NULL（有值 0）：按它分组的答案是空集、求均值的答案是 0，两种都是假答案
  - [all_null] article.voteup_count：178 行全是 NULL（有值 0）：…
  - [all_null] user.voteup_count：1139 行全是 NULL（有值 0）：…
  - [all_null] user.thanked_count / user.found_via / answer.like_count / answer.favorite_count / article.comment_count（同形）
  - [dangling_fk] pin.source_pin_id：有值 2 条里 1 条指向不存在的 pin（例：1917192586822660245）：…
  - [heavy_tail] user.answer_count：max/p50 = 237（max 也是 p90 的 11.9 倍）：…
  - [heavy_tail] user.follower_count：max/p50 = 862,998（max 也是 p90 的 4,476.5 倍）：…
  - [identity_mismatch] user：answer.author_id、article.author_id、pin.author_id 存的是 32 位 hex（= user.src_id），
                        而 user 的唯一句柄是 url_token（1139 个里 0 个是 32 位 hex）——…
  - [missing_projection] answer/2087594052220932233：可向量化实体没有活向量（83/84 有）：…
  - [no_observation_window] 观测窗：只有 2 次提交、相隔 3 秒：…
  - [no_rows] comment：comment 这一类一行都没有（9 个声明列全都无从统计）：…
  - [rare_positive] answer.is_collapsed：二值列，少数类只有 2 / 84：任何分类指标（AUC / F1 / 召回）都无意义
  - [rare_positive] article.is_paid 18/178、pin.repin_count 4/271、pin.state 2/271、user.is_org 24/1139
  - [single_value] pin.is_deleted：271 行只有 1 个取值（0）：…
  - [structured_missing] user.answer_count：detail_state=full 的 39 行缺 37/39，detail_state=list 的 1100 行缺 0/1100
                        （缺失率差 94.9 个百分点）：按它做的任何比较都混了分组，结论是假答案
  - [structured_missing] user.articles_count：（同上，37/39 vs 0/1100）
  - [structured_missing] user.follower_count：detail_state=full 的 39 行缺 39/39，detail_state=list 的 1100 行缺 0/1100
                        （缺失率差 100.0 个百分点）：按它做的任何比较都混了分组，结论是假答案
```

### 3.3 可问性段（原文，12 条）

```
可问性（12 条判据：3 能答 · 3 部分 · 6 不能答）：
  ✔ 语义检索 / 相似内容：616 条活向量 / 512 维 / 覆盖 616 of 617
  ✔ 话题聚类：语义检索可做（yes），内容活行 533 ≥ 200
  ~ 用户/内容节律：28 个作者（要 ≥30），最少 62 天有内容（要 ≥60），created_at 缺 0 行
  ✘ 事件扩散 / 观测序列：观测窗只有 2 次提交（相隔 3 秒）：事件扩散不可观察
  ✘ 传播路径（转发/引用）：只有 follow 关系：没有转发/引用边，传播路径不可做
  ✘ 影响力 / 大 V：最大入度只有 21（要 ≥1000），且没有传播边（diffusion_graph=no）
  ✔ 局部邻域 / 社区：1151 条边 / 最大出入度 21 ≤ 100
  ✘ 机器人 / 协同操纵：内容侧最近似标注的二值列 article.is_paid 只有 18 个正例（要 ≥30）；
                        user.is_org 24 个正例、user.is_vip 184 个正例、user.detail_state 39 个正例、
                        user.depth 39 个正例 ——用户表那几列是**采集来的属性**，当标注用是假答案
  ~ 跨类型热度比较：like_count 在 article、pin 有值，而 answer 84/84 全空；其余列没有共同口径
  ✘ 同一问题下的回答对比：84 条回答分在 84 组里，每组最多 1 条（每问恰好一答，无法对比）
  ✘ 粉丝 × 产出：28 个内容作者 follower_count 全空（0/28）：画不成散点
  ~ 全文分析（非摘要）：answer.body_text p50=1035 够做全文；answer.body_text 空串 1 / 缺失 0；
                        question.title p50=23、article.excerpt p50=127、pin.body_text p50=67 只够做摘要
```

### 3.4 一个没看过这个库的研究者会读错的五处

**① `structured_missing` 的因果是反的（P0-1，D-97 点名的那条）。**
输出说「`detail_state=full` 的 39 行缺 39/39 … 按它做的任何比较都混了分组」。
读者会得到两个结论：(a) 这 39 个人**本来就没有**粉丝数；(b) `detail_state` 是个需要控制的**协变量**。
两条都错在同一个地方：`detail_state` 不是人群属性，是**我们抓了几次**。
D-97（`DECISIONS.md`）：「平台的不同响应携带的字段不同（资料页没有 `follower_count`，列表页有），
而落盘是整行替换 ⇒ 先被列表页看见（有粉丝数）的 7,473 个用户，在被抓资料页之后粉丝数变成 NULL」，
并明确写「05 的「`follower_output=no` 是 MNAR」**有一半是这条 bug，不是缺失机制**」。
修复合成了 `da84a0a`（`relational/merge.py` 的规则①②）——但**只保住以后的装载**，
`_scratch/bge/mm` 里这 39 行的值已经没了。
⇒ 对研究者，这是"数据生成机制"与"采集 artifact"的区别：前者说"这个人群没有这个变量"，
后者说"我们把它弄丢了，重装入库能找回一部分"。**这份说明书说的是前者。**

**② 8 条 `all_null` 里 3 条是"装载器从不写"的列，不是平台没给。**
`user.voteup_count` / `thanked_count` / `found_via`：`user_columns()`（`relational/loader.py:657-686`）
能写的列只有 `USER_PROFILE_COLUMNS` / `USER_LISTING_COLUMNS` 两份清单里的那些，
而 `voteup_count` / `thanked_count` **两份清单都不含**；`found_via` 在建行时显式写 `None`
（`_mm_user_row`，`:1026-1028`），两条 SQL INSERT 的这三列位也都是 `NULL`/`None`（`:161-167`、`:193-208`），
全仓没有一处给它赋值。实测确认：1139 行里这三列 **100% 为 NULL**。
另外 `article.voteup_count` 是**写死的 `None`**（`loader.py:788-790` 注释自己说"这一列**恒 None**"，
因为"爬虫的 include 里没有它"）。
⇒ 研究者读「`article.voteup_count` 178 行全是 NULL ⇒ 求均值是 0 是假答案」会放弃"文章获赞"这条线；
真相是：**API 有这一列，我们的爬虫没请求它**。这是同一族错误的列级版本。

**③ `bot_detection` 的 `why` 自相矛盾，而且它假设了一个不存在的标签。**
同一句里先说"要 ≥30"，再说 `user.is_vip 184 个正例`，最后给 `no`——读者只能猜是不是 184 不算。
真正的原因（写死在文档里、没进输出）是"`user` 那几列被排除了"，而排除的理由是它们**不是标注**。
更根本的是：**这个库里没有任何机器人标签**。`article.is_paid`（付费文章）、`answer.is_collapsed`
（被折叠）与"机器人"没有语义关系，把它们叫"最近似的标注"会让人以为"正例够 30 就能做"——
A-22 亲手证明了这一点（40 条折叠答案 ⇒ `yes`）。
⇒ 正确的说法只有一句：「**这份库里没有任何一个机器人/协同操纵的标注列**；最接近的二值列是
`article.is_paid`（18 个正例，语义无关），无论正例多少都不能当机器人标签。」

**④ `diffusion_graph` 与同一份输出里的 `integrity` 互相矛盾。**
它说「只有 follow 关系：**没有转发/引用边**」，而同一份输出的缺口段里 `dangling_fk` 那一格写
「`pin.source_pin_id`：有值 **2** 条里 1 条指向不存在的 pin」。
`pin.source_pin_id` 就是转发（repin）引用——库里**有** 2 条，只是没有被物化成边段
（`edge_relations()` 只返回 `['follow']`）。⇒ 结论"传播研究做不了"是对的（有效边 1 条），
**理由"没有转发边"是假话**，而且是同一份输出的另一段在打它的脸。

**⑤ `influence` 把"影响力"等同于图的入度，忽略了它自己刚打出来的那一列。**
它说「最大入度只有 21（要 ≥1000），且没有传播边 ⇒ 影响力不可做」，
而同一份输出的覆盖表写着 `user.follower_count 1100/1139 · p50=451 · max=389,212,315`。
粉丝数正是最直接的影响力读数，1100 个人有值。
⇒ 结论「影响力 / 大 V 不能答」**是错的**；能答的那部分（粉丝量级、头部集中度）它一个字不提。

### 3.5 24 条缺口的误报 / 漏报

**误报：0 条**（"误报"= 那条读数在库里不成立；措辞错位另见 P2-1）。24 条的每一个读数我都在库里核过
（`--json` 对拍 + 直接开库数）：
`comment` 确实 0 行；8 列确实全 NULL；`user.src_id/url_token/name` 确实 1139/1139/1127 个不同值；
`pin.is_deleted` 确实只有 `{0:271}`；5 条 `rare_positive` 的少数类确实是 2/2/4/18/24；
`pin.source_pin_id` 确实 2 有值 1 悬空；缺向量确实只有那一条；重尾的两列比值确实是 862,998 / 237；
32-hex 与 `url_token` 确实互斥；观测窗确实是 2 次 / 3 秒。

**漏因（读数对、原因错）：7 条。** `structured_missing` 3 条（P0-1）+ `all_null` 里 4 条
（`user.voteup_count` / `thanked_count` / `found_via` / `article.voteup_count`，P1-5）。
这 7 条不是"数错了"，是"这份说明书没告诉研究者该怪谁"。

**漏报（库里成立、码里没有）：3 类。**

| 漏报 | 证据（真库实测） | 为什么该报 |
|---|---|---|
| **两列是同一条信息的镜像** | `user.detail_state` = `{list:1100, full:39}`，`user.depth` = `{1:1100, 0:39}`；逐行对拍 `(detail_state=="full") == (depth==0)` **1139/1139 成立** | 研究者会把两列都放进模型（完全共线）。spec **EC-10 自己写了**"两列同一条信息的两份副本"，十条码里却没有一条管它 |
| **没有编辑史 / 版本史** | `version_index_size == 活行之和 1756`（EC-06），每个实体恰好一条版本区间 | 任何"标题改过吗 / 回答改过几次"的问题都是**无数据**，而 `head/next_seq` 那三行不解释这件事。`no_observation_window` 只覆盖"事件序列"，不覆盖"版本史" |
| **采集 artifact 本身没有码** | 见 P0-1 / P1-5：`structured_missing` 把 artifact 说成机制；`all_null` 不区分"平台没给"与"我们从不写" | 十条码全是"数据长什么样"，没有一条是"这是谁造成的"。这正是 D-97 的教训，也是这份交付最该有的一维 |

### 3.6 12 条可问性逐条

| id | 本库 | 结论对不对 | 理由站不站得住 |
|---|---|---|---|
| `semantic_search` | yes | 对（616/617、512 维、`dim` 非空） | **站得住**。覆盖率是按"实体条数"算的，不是按"向量质量"，但它没声称质量 |
| `topic_cluster` | yes | 对（533 条有向量） | **站得住，但门槛偏松**：`≥200 行`这个数不预测"聚类有没有结构"——同仓 D-88 的实测是 532 条 → 420 个事件、最大 22 条，也就是近八成是单点。它说"能答"技术上没错，研究设计上会偏乐观 |
| `temporal_rhythm` | partial | **半对**：内容节律（62 天 / 0 缺失时间戳 / 4 个 kind）**可做**；用户节律样本薄 | **站不住**：卡住它的是"28 个作者 < 30"——一个两位数的圆整数；真正该问的是"时间戳覆盖够不够"（62 天 ≥60 已过）。而且 `question`（79 天）因为**没有 `author_id`** 被整类排除在"内容节律"之外（`:861-862`），说明这条判据把"用户"和"内容"混在一个门槛里 |
| `observation_series` | no | 对（2 次 / 3 秒） | **站得住**。这条是整份输出里最硬的一条 |
| `diffusion_graph` | no | 对（有效传播边 1 条，做不了） | **站不住**：见 3.4-④，理由与本份输出的 `integrity` 相反 |
| `influence` | no | **错**（粉丝侧可做，1100 人有值、max 3.9 亿） | **站不住**：见 3.4-⑤ |
| `local_subgraph` | yes | 对（1151 边、最大度 21 ≤ 100） | **站得住** |
| `bot_detection` | no | 对（没有标签） | **站不住**：见 3.4-③（自相矛盾 + 假设了不存在的标签 + A-22 证明规则机械） |
| `cross_type_heat` | partial | 对（`like_count` 在 article/pin 有值、answer 全空；`voteup_count` 只在 answer） | **站得住**。这是 EC-15 的正确落地，也是整份输出里最好的一条"跨类型不可比"证据 |
| `same_question_compare` | no | 对（84 问 84 答，最大组 1） | **站得住** |
| `follower_output` | no | **对**（这份快照 0/28） | **站不住**：`why`「画不成散点」把 artifact 说成数据性质；不说"这 28 人正是 `structured_missing` 那 39 人"、不说"其中一部分值是被合并规则抹掉的（D-97）、不说"重装入库可能找回"。研究者会放弃一个**本可补救**的研究 |
| `full_text` | partial | 对（answer p50=1035 够全文；article 的正文是 `excerpt` p50=127） | **站得住** |

**⇒ 12 条里判为站不住：5 条**（`temporal_rhythm` / `diffusion_graph` / `influence` / `bot_detection` /
`follower_output`）；其中**结论本身也错的 1 条**（`influence`），另 1 条结论半对（`temporal_rhythm`）。

### 3.7 页面（P28 `/db/profile`）翻了一遍

27 条判据全绿：四段都在（`data-section`）、覆盖表 64 行、三种缺席的文案/徽标/`data-state`/形状四处分家、
**一次** `mm-profile --json` 供全页、空库教下一步、普通用户 403、只读、真实 HTTP 200。
页面确实只做"转录 + 按命令给的 `state`/`verdict`/`code` 计数"。**问题不在页面，在它转录的内容**——
而且它把同一个错因果**抄了第二份**：`webpages/profile.py:144-145` 的缺口人话是
「缺失不是随机的，而是由**另一个分组（采集深度）**决定的：按它做的比较混了两件事」。
CLI 的 `note` + 页面的这一段，是同一句话的两个拷贝（P2-7）。

---

## 缺陷清单（分级）

### P0

**P0-1 `structured_missing` 的因果说反了（3 条），且 D-97 已点名、spec / plan / 实现三处都没改。**
- **现象**：输出「`detail_state=full` 的 39 行缺 39/39 … ⇒ 按它做的任何比较都混了分组」，
  页面对应的人话是「缺失…由另一个分组（采集深度）决定」。读者得到的是"这 39 人没有粉丝数"。
- **复现**：
  ```
  python -m sentidb.cli mm-profile --store _scratch\bge\mm --app-db _scratch\bge\app.db | Select-String structured_missing
  python -m sentidb.cli mm-profile ... --json   # 再看 answerability.follower_output 的 why
  ```
  真库实测：`full 39/39`、`list 0/1100`、`差 100.0 pp`；`follower_output.why = "28 个内容作者 follower_count 全空（0/28）：画不成散点"`。
- **真相**：`DECISIONS.md` D-97 ——「资料页没有 `follower_count`，列表页有，而落盘是整行替换 ⇒
  先被列表页看见的 7,473 个用户在抓资料页之后粉丝数变成 NULL」，并写明「05 的『`follower_output=no`
  是 MNAR』有一半是这条 bug，不是缺失机制」。修复 `da84a0a` 只保住以后的装载。
- **期望**：这 3 条的 `note` 改成"采集 artifact"口径（谁抹的、值曾经在不在、能不能重装上找回），
  并把 `follower_output` 的 `why` 与它交叉引用；`cause` 进 `gaps()` 的字段（见"下一步"第 1 条）。
- **影响**：研究者会把它当 MNAR 处理（控制 `detail_state`、或宣称"作者群体没有粉丝数"），
  而不是"这份快照坏了、去重装"。这是**结论级**错误，不是措辞问题。
- **为什么判 P0 而不是 P1**：它是 spec §3.6 + EC-12 + D-97 三处交叉的唯一一条，且直接决定
  "粉丝×产出"这个问题在这份数据上到底算不算有答案。

### P1

**P1-1 `bot_detection` 的 `why` 自相矛盾，并把"语义无关的二值列"叫"最近似的标注"**
（`profile.py:1099-1105`）。同一句里「要 ≥30」+「`user.is_vip` 184 个正例」+ `no`；
A-22 证明规则是机械的（40 条 `is_collapsed` ⇒ `yes`）。
**期望**：先说"库里没有任何机器人标签"，再说明那些二值列为什么不能当标签（不是"正例不够"）。
**影响**：12 条里最容易被当成"再攒点数据就能做"的一条。

**P1-2 `diffusion_graph` 的理由与本份输出的 `integrity` 相反**（`:1039-1041` vs `:1317-1326`）：
说"没有转发/引用边"，而 `pin.source_pin_id` 有值 2 条（1 条悬空）。**期望**："有 2 条 repin 引用
（1 条悬空），没有物化成边段，有效传播边 1 条 ⇒ 做不了传播研究"。**影响**：自相矛盾的输出会让读者
不信任整份读数（而这份交付的全部价值就是"可信的缺席"）。

**P1-3 `influence` 只看图入度，忽略 `user.follower_count`**（`:1044-1057`）。**期望**：至少给
"粉丝侧可做（1100 人有值）／图侧不可做（入度 21）"两句话，或把它拆成两条判据。
**影响**：一个本来能做的研究（头部集中度、粉丝-产出）被判死。

**P1-4 `heavy_tail` 的 p90 护栏把两条真重尾藏了起来**（`:1357` + 登记 #1）。
`article.like_count`：`p50=1 / p90=36 / max=234`（234×）；`article.favorite_count`：`3 / 192 / 799`（266×）。
两条都不报。**期望**：护栏只用来排除"主码/标识符"，不要排除"中位数小但极值大的计数列"；
若确要保留，`note` 里要写"这两列按 `max/p50` 算也是重尾，但 `max/p90 < 10`，所以不报"。
**影响**：任何"文章平均获赞"的结论都会被单点支配，而说明书说"没有重尾"。
**这条的根因值得单独说**：护栏是为了让读数**对上 spec 写的"2 条"**而在实现阶段加的——
判据 A-27 断的又正好是"只命中这两列"，于是"凑数"被固化成判据。

**P1-5 `all_null` 不区分"平台没给"与"我们从不写"**（`:1271-1277`）。
`user.voteup_count` / `thanked_count` / `found_via` 在 `user_columns()` 的两份列清单里都不存在
（`loader.py:649-686`）；`_mm_user_row` 建行时把整行置 `None` 再显式 `found_via: None`
（`:1026-1028`），两条 SQL INSERT 的 `voteup_count`/`thanked_count`/`found_via` 位也直接是
`NULL`/`None`（`:161-167`、`:193-208`），全仓没有一处给这三列赋值；
`article.voteup_count` 写死 `None`（`:788-790`）。**期望**：`all_null` 的 `note` 带一句"这一列在装载器的投影里恒为 None ⇒ 重爬/补映射可得"，
或新增一个码。**影响**：三个"用户声望"类研究被误判为"数据里没有"。

**P1-6 计划 A-36 / A-41 未实现，spec §1.1 的病根在新页之外还在**。
`webpages/db_views.py:2268` 与 **`:2272`** 仍写「还没有行」（P18 = `/db/schema`，`:2196`）；
`db_views.py:453` 仍写「建库用的向量模型：暂不显示（今天没有命令报出它）」。
**复现**：`python -m sentidb.cli mm-profile` 修好了新页面；打开 `/db/schema?kind=user` 看
`voteup_count` 那一行——仍说"还没有行"（表里有 1139 行）。
**影响**：一个研究者如果从"结构与索引"页进入（那是他看列定义的地方），得到的还是那句假话。

**P1-7 没有任何判据咬住 `note` 的语义（M5）**。把 3 条 `structured_missing` 的结论改反，72 条全绿；
A-25 只扫词汇。**期望**：至少一条判据断"这三条的 `note` 必须含 `采集` 或 `合并` 这类成因词，
且不得含 `人群/本来就没有`"——**这是可判定的**，不需要自然语言理解。
**影响**：P0-1 这类错误下次还会以同样方式进来。

### P2

- **P2-1 `rare_positive` 的 `note` 在 4/5 条上错位**（`:1296-1300`）：`pin.state`（状态枚举）、
  `pin.repin_count`（计数）、`user.is_org` / `user.is_vip`（账号属性）不是"标注"，
  "AUC/F1/召回无意义"对它们是错位的——真正该说的是"几乎无方差，当特征没有区分度"。
- **P2-2 `TOP_VALUES_LIMIT = 12` 没有任何判据**（M6：改成 1000，72 条全绿，`--json` 涨到 106 KB）。
  spec §3.7 硬约束 2 是契约，契约没有牙齿。
- **P2-3 重复列无码**：`detail_state` ↔ `depth` 逐行镜像（1139/1139 验证）。EC-10 写了，十条码没有。
- **P2-4 空库 `no_rows` 与 spec §4.2「恰好 1 条」不符**：六类空库给 6 条（按 kind 一条，与 §3.6 自洽）。
  测试 docstring 登记了，模块 docstring 的六条登记里没有。
- **P2-5 标识符被当度量印**：`answer.question_id` 的 `p50=1,966,246,814,282,917,526`、
  `p90=2,082,235,671,696,106,367`；`pin.source_pin_id` 的取值表 `{1,748,977,195,069,136,896:1、…}`。
  分位数与千分位对 id 没有意义，读者会把它们读成计数。`heavy_tail` 已经有"主码不算度量"的护栏，
  同一个护栏没有覆盖到别的 id 列。
- **P2-6 25/45 条判据挂在真库上**：换台机器这 25 条全 skip（含 A-24 的 24 条分布、A-27 的三个数、
  A-31/A-32/A-34）。夹具补了一半，但"真库 24 条 / 10 种码"在别人机器上无人证明。
- **P2-7 页面的缺口人话是同一错因果的第二份拷贝**（`webpages/profile.py:144-145`）——
  改 P0-1 时两处都要改。
- **P2-8 `--kind` 时首行"实体行：1756"仍是全库**，而提示行只列了"观测窗/向量/图/完整性/可问性"，
  没说"实体行"也是全库（`profile.py:1516-1519`）。

---

## 我建议下一步做什么（3 条以内）

1. **给 `gaps()` 加一维"谁造成的"，先治 P0-1 + P1-5。**
   每条缺口带 `cause: data | collection | ingest`，`note` 里说清"值曾经在不在、能不能重装上找回"。
   `structured_missing` 的 3 条与 `follower_output` 的 `why` 按 D-97 改写（"我们去看过主页的人，
   粉丝数被整行替换抹掉了；修复只保住以后的装载"）。**同时补一条判据：把 `note` 改成相反的话必须红**
   ——现在 72 条全绿（M5）。这一步不动任何读数，只动"读数解释"，风险最低、收益最大。

2. **修 3 条可问性理由 + 还原 2 条重尾告警。**
   `bot_detection`（没有标签就说没有标签，不要"最近似标注"）、`diffusion_graph`（有 2 条 repin 引用，
   只是没物化成边；与 `integrity` 对齐）、`influence`（粉丝侧可做 / 图侧不可做，分两句说）；
   `heavy_tail` 的 p90 护栏只留"标识符不算度量"，让 `article.like_count`（234×）与
   `favorite_count`（266×）重新进缺口清单，并把 spec §3.6 的"2 条"改成"4 条"——
   **要让读数服从数据，不是让护栏服从 spec 的旧数**。

3. **把 A-36 / A-41 做完（P1-6），并给 `TOP_VALUES_LIMIT` 补一条判据。**
   前者是 spec §1.1 的病根（P18 仍在说「还没有行」，P14 仍在说「今天没有命令报出它」），
   计划里已经写好判据，只是没做；后者是唯一一条"写在契约里、没有任何东西在守"的常数（M6）。

---

## 附：这一轮的现场与还原（可核）

- 真库读数：`mm-profile` 人读 `121 行 / 13,554 B / 0.61 s`；`--json` `42,715 B`，
  两次运行 sha256 同为 `01D11D9939C09CB5B2042CB3C3E0B845137C5034EC0F273AC7AE290DA2F17E28`。
- 变异的还原：7 条手工变异每改一处前，先把 `mmcmd/profile.py` 整份拷到 `%TEMP%\review05\profile.py.bak`，
  还原后逐次核 sha256；`MUTRES03` / `R0` 由脚本自己还原，跑完再核一次文件 sha256。
  9 次改动的还原全部回到 `A5BCCAC8945B064E8F22584A037980526181CDA1CE37BF70EF5E16D47AADC9FA`；
  收尾 `git status --porcelain` 对这五个在审文件为空。
- 不是我动的、也没被我提交的三处：`src/sentidb/storage/segments.py` 的一句
  `# MUTR02 反向 canary`（`scripts/mutation_line5_task1_segment_kind.py` 的产物，审查期间出现）、
  `docs/superpowers/reviews/research/02-crawl.md` / `03-export.md` / `04-analysis.md` 的并发修改、
  以及另一路把 D-97 修复提交成的 `da84a0a`（我引用的 `loader.py` 行号以 `da84a0a` 为准，
  相关段落在 `4305b30` 上一致，`merge.py` 的规则①正是 D-97 的实现）。
