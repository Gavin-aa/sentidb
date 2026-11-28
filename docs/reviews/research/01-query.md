# 01 · 数据查询（研究面）—— 审查报告

> 被审对象：`e854cdd` 的 `mm-relational` v2（D-95）· 设计 `docs/superpowers/specs/research/01-query.md` ·
> 计划 `docs/superpowers/plans/research/01-query.md` · 真相来源 `DECISIONS.md` D-95 / `00-integration.md` §4.5 §4.6
> 审查者：只读审查，**没有改任何源码**。真库 `_scratch/bge/mm` + `_scratch/bge/app.db`。
> 日期 2026-11-09。

**审查环境的两个先说明（否则下面的读数不可复现）**

1. 开工时工作树**不干净**（`M src/sentidb/appdb.py`，`# MUTX08 0 当不限`），审查过程中
   `cli.py` / `segment_store.py` / `exports.py` 又被别的 agent 反复改过（我读到过一次
   `cli.py` 里带 `# MUTX22 忽略 offset` 的变异体）。**这是共享工作树上的并发变异留下的**，不是本轮实现的缺陷，
   但它让"在主树上跑一次"这件事失去意义。所以我用 `git archive HEAD` 导出了一份**只读副本**
   （`_scratch/review01/head`），下面所有实测与全部手工变异都在副本里做；主树只多了本报告一个文件。
2. `pwsh` 的 `[exit code: N]` 是 PowerShell 的返回码，**不是**被调命令的退出码。本文所有退出码都是
   显式打的 `$LASTEXITCODE`。

复现用的两条环境设置（下面命令都从仓库根目录跑）：

```
$env:HF_HUB_OFFLINE=1
$py = C:\Users\23916\AppData\Local\Programs\Python\Python311\python.exe
& $py -m sentidb.cli mm-relational --store _scratch/bge/mm --app-db _scratch/bge/app.db ...
```

真库读数（这次重测，与设计 §2.0 一致）：`user 1139 / question 84 / answer 84 / article 178 / pin 271 / comment 0`，
`BgeEmbedding` 512 维。**注意 `article.voteup_count` 178/178 全是 `None`**（设计 §4.4 / §4.6 提过，但没人把它接到判据里）——它是下面 P1-2 的成因。

**数据前提（两条，都会影响"粉丝 / 产出"类读数）**

1. 本报告的每一条读数都取自 **`_scratch/bge/mm`（`BgeEmbedding`、512 维、head 2）**，**没有**用
   `_scratch/p02/mm_full`——那个库的 schema 记的是 `HashingEmbedding`，两者都报 512 维、肉眼分不出，
   任何语义/召回类结论在它上面都是废的。本报告不涉语义/召回读数，所以这一条只作登记。
2. `_scratch/bge/mm` 自己带着 **D-97** 的后果：抓过资料页的用户，其 `follower_count` 是被**覆盖**掉的，
   不是"没采到"。本库实测 `user.follower_count`：`None 39 / 0 70 / 有值 1030`。
   ⇒ 任何"作者影响力 / 粉丝数"类结论都不能拿这一列当基线；本文只在 P3-5 用它举例（"`None` 与空串都渲成 `—`"），
   **不用它做任何比较性结论**。

---

## 结论（一句话）

五个维度的**骨架真的落地了**（时间窗 / 谓词 / 宽表 / `--json` / 三态各有实测读数），但它在真库上有三处会「语法过了、结果不对」或直接崩
（`--where` 里写的表名被静默丢掉、谓词列遇 `None` 退 1、`--kind user --since` 退 1 且泄漏关系层表名），
而设计里三条承重契约（`--format tsv`、`unmatched` 计数、`mm-query` 与 `--statement` 同一入口）要么缺席、要么在真库上必须加一个对方没有的旗标才成立
—— **这一面今天还不能交给研究者**，且 29 条判据里有 3 条咬不住它们自己点名的那一处。

---

## spec 忠实度（表）

判定只用三档：**做到** / **不一样**（实现了但语义/形状与设计不同）/ **没做**。
设计 §11 的作者自述我**没有**当证据——下面每一条都自己核过（自述与实测一致的地方，我也只在实测那一列引用读数）。

### A. 做到（有实测）

| # | 设计契约 | 证据（文件:行 + 实测） |
|---|---|---|
| A1 | 时间窗 = 上海自然日、含首含尾、**一个区间节点** | `cli.py:3034` `_window_node` → `predicate.py:345 Between`。实测 `--kind answer --since 2026-04-01 --until 2026-04-30` ⇒ **3 行**，`#! 取数：row_reads=3（answer:index idx_answers_created）`，`window.from/to` = `1774972800.0 / 1777564800.0` |
| A2 | `--where` 交 `predicate.parse`，裸列名唯一时补前缀 | `cli.py:2942 _qualify_bare_where` / `3012 _where_node`。实测 `--where "voteup_count > 100"` 与 `--min-voteup 100` **都是 39 行** |
| A3 | 三种空态措辞分开 | `cli.py:3452`。实测三条互不相同（原文见 §研究者体验 ⑤） |
| A4 | `--json` 整份可解析、同条件两次逐字节相同、19 位主码是字符串 | `cli.py:3492-3521`。实测六顶层键 `columns/query/readings/rows/store/window`；`rows` 里 `"2031283337189381863"` 是**字符串**（不是数字） |
| A5 | 单元格换行转义 ⇒ 一行一条记录 | `cli.py:3123 _relational_cell`。真库 `--kind answer --limit 50`：**57 行**（旧 1245 行），`#! 转义：36 个单元格…` |
| A6 | 裸列名歧义 / 没有任何 kind 有的列 / 类型族 ⇒ **3** | `cli.py:2934`、`2931`、`3297`。实测歧义 `exit=3` 且消息含两个候选 |
| A7 | `--author` 两种写法是同一个过滤（00-integration §4.5①） | `cli.py:3075`。实测 hex ⇒ 12 条；`35-92-93-8` ⇒ 12 条 + `#! --author '35-92-93-8' 是 018591f… 的 url_token（已解析成主码再过滤）` |
| A8 | 主码等值快路径 | `executor.py:557/653`（门槛 `PRIMARY_LOOKUP_MIN_ROWS=16`，`executor.py:160`）。实测 `answer⋈user` `row_reads=92`（84 基表 + 8 去重作者） |
| A9 | `mm-query` 与 `--statement` 同一编译产物 | `cli.py:3712 _run_statement` 被两条命令共用。实测两条命令 stdout **sha256 相同**（`F3F008CA…`），见下面 C4 的限定 |
| A10 | 锁被占 ⇒ 2 | 并发变异期间真实撞到：`exit=2`，中文消息 + `当前持有者：pid=…` |

### B. 不一样（设计与实现对不上，且**设计没说**）

| # | 设计说 | 实际做 | 证据 |
|---|---|---|---|
| B1 | §3.4 规则 1：列名**一律** `kind.column` | 缺省投影仍是 `src_id` + 摘要列（不带前缀） | `cli.py:3216-3255`；实测表头 `src_id  body_text`。作者理由（网页 `_parse_list` 依赖）我核过是真的：`db_views.py:807` 用 `_column_starts(header, ["src_id", summary])` |
| B2 | §3.4：`--order` 的键**强制追加**到投影 | 只在给了 `--select` 或 `--json` 时追加 | `cli.py:3624-3625`；实测 `--kind answer --order=-created_at --limit 1` **仍无 `created_at` 列**（设计 §2.9② 那条缺陷在缺省形态下**原样还在**） |
| B3 | §3.6：`skipped.no_time` / `bad_time` 逐行计数、"该行不入选" | 两个键恒 0，且坏时间行让整条查询**退 1** | `cli.py:3648`（硬编码 0）；`executor.py:504-517`（`Between` 撞 `None`/`str` 抛 `ValueError`）。见 P2-3 |
| B4 | §3.5 形态 C：`readings.unmatched` / `truncated` | **两个键都不存在** | 实测 `readings` 九键：`index/limit/matched/offset/per_kind/returned/scanned/skipped/total` |
| B5 | §3.5 第 1 条：`window` 的键**逐字沿用 `mm-timeline --json`**（可逐值对拍） | 多出 `timezone` / `utc_offset`（timeline 把它们放在**顶层**） | `cli.py:3052-3065`；实测 `rel.window == tl.window → False`，`only-rel: ['timezone','utc_offset']` |
| B6 | §3.4：缺省排序 `kind ASC, src_id ASC`，且实际用的键**印在收尾行** | 代码确实是 kind 优先（`cli.py:3424`），但收尾行印的是 `src_id ASC` | `cli.py:3561`；实测 `--kind answer article --limit 6` 六行**全是 answer**，而收尾行写 `#! 排序：src_id ASC` |
| B7 | §3.4：跨类时 `base+joins ≤ 4` 超了 ⇒ 3 | **没有这个闸** | `cli.py:3147-3189` 只校验"基表唯一"，`RELATIONAL_MAX_*` 里也没有 join 数（`cli.py:2856-2857`） |
| B8 | §3.2 的 `EXPLAIN`：只打计划、不打行 | 语句里的 `EXPLAIN` 只把 `limit` 置 0，**照样取数**，且不打任何计划 | `querylang.py:520`、`cli.py:3800`。实测 `EXPLAIN FIND answer WHERE voteup_count > 100 …` ⇒ `row_reads=39`（真的读了），输出是空表 + 常规说明行 |
| B9 | §4.1 Q-8：`--author` 收 hex，`url_token` ⇒ **3** | 两种都收（这是 00-integration §4.5① 授权的"解析 token"路线） | `cli.py:3075`。**spec 这条判据已过时**，D-95 里也没写它被推翻 |
| B10 | §5：`WHERE` 交 `predicate.parse`、`FOLLOWING` 改可选 | 混合语句里 `FOLLOWING` 仍必填、`WHERE` 仍只认 `voteup_count > N`（自述 #13 给了理由） | `querylang.py:62/446/595`；实测 `WHERE voteup_count >= 4` ⇒ 退 1 + 「只支持 `voteup_count > <非负整数>`」 |

### C. 没做（设计/计划里有，代码里没有）

| # | 设计条目 | 实测 |
|---|---|---|
| C1 | `--format table\|tsv\|json`（§3.2、§3.5 形态 B） | `--format tsv` ⇒ `unrecognized arguments: --format tsv`，`exit=3`。**tsv 整段缺席 ⇒ 判据 Q-5 / T2-1 无法成立**（只做了 table 的转义 + 一个 `--json` 开关） |
| C2 | `--count-only`、`--max-rows`、`--explain` 三个旗标（§3.2/§3.4） | 三个都 `unrecognized arguments`，`exit=3`。上限做成常量 `RELATIONAL_MAX_ROWS`（`cli.py:2856`），`--limit 999999999` ⇒ 3 且不取数（这条**做到**了） |
| C3 | `--select 列 \| "*"`（§3.2） | `--select '*'` ⇒ 3：「`*` 不是这些 kind 的列」 |
| C4 | Q-11：`mm-query X` 与 `mm-relational --statement X` **逐字节相同** —— 在真库上等价 | 真库是 bge 建的：`mm-query "FIND article TOP 2"`（**纯关系语句**）⇒ **退 1**，消息是「这个库是用 BgeEmbedding 建的，这次给的是 HashingEmbedding」；`--statement` 同一句 ⇒ 0。加 `--embedding bge` 后两者 sha256 相同（`F3F008CA…`），但 `mm-relational` 的参数表里**没有**这个旗标（`test_a26` 钉着）⇒ 「两条命令是同一个入口」只在"你多给一个对方没有的旗标"时成立 |
| C5 | Q-12：`--kind user --since` ⇒ **3** + 「有时间的 kind：question / answer / …」 | 实测 **退 1**：`错误：表 users 没有这一列：created_at（可用：answer_count, articles_count, …）` —— 既是错码，又把关系层的 `表 users` 漏给了用户 |
| C6 | 计划 T7：`joins` **由已声明的引用推出来**（自动补连接），T7-4「`--select user.name` 而 `--kind question` ⇒ 3 并说明路径」 | 必须手写 `--join answer:author_id=user:src_id`；`--select user.name` 不带 `--join` ⇒ 3「`user` 不是这次查询的 kind」。自动补连接**未实现**，T7-4 那条判据随之作废 |
| C7 | 计划 T1：`_day_bounds`/`_timestamp_of` 搬到 `mmcmd/_time.py`；§3.3 `selectivity_of=stats.selectivity_of` 注入 | 都没做（自述 #4/#14，我核了代码：`cli.py:3057` 仍 `from sentidb.mmcmd import events`；`executor.execute(store, node_kind, table=kind)` 没传 `selectivity`） |

### D. 计划/文档本身的账没对

| # | 现象 |
|---|---|
| D1 | `00-integration.md:87`（§4.6 对账表）仍写 **「01 查询 … 进行中（C5），判据 —，提交 —，见 C5 报告」** —— 实现已落 `ab03a9e`，这一行没回填。§4.6 是本文指定的真相来源之一 |
| D2 | 计划 T12 要新增 **D-89/90/91** 三条裁定；实际只落了 **D-95** 一条（`DECISIONS.md:138`）。三条的编号与内容都没有对应物 |
| D3 | 计划 **T12-2**「`mm-relational --help` 里**不再出现** `url_token` 作为 `--author` 的取值说明」与实施**方向相反**（实施选了"解析 token"，help 反而把两种写法都写上，`cli.py:7760-7763`）⇒ 照 T12-2 判，现在就是红的 |
| D4 | 计划 DoD #4「真库上 spec §1 的五个问题**五个都能用一条命令回答**」不成立：Q1 跨 answer+pin 的「赞数」做不到（见 P1-2），Q5 的语句形态不能分页（见 P3-2） |

---

## 判据质量（含你手工验过的）

`tests/test_query_face.py` **29 条** + `tests/test_web_db_views.py` **80 条**，在 HEAD 副本上
`109 passed in 78.87s`（基线绿）。

**手工变异的做法**：改 `_scratch/review01/head/src/sentidb/cli.py` → 跑 `pytest tests/test_query_face.py`
→ 逐字节还原 → 校验 sha256。11 条变异体全部还原，副本 sha256 回到 `b8813a2a…`；
**主树 `git status` 里没有我改的任何源码**（只有别的 agent 的并发改动 + 本报告）。

| 变异（改坏哪一处） | 用例自称该红 | 实测 | 判定 |
|---|---|---|---|
| **M1** `_window_node`：`Between` → `And((>=low),(<high))` | `test_the_window_reads_only_the_rows_inside_it`（docstring：「把 `Between` 换成两个 `Compare` 的 `And` ⇒ 这个数会随合取支顺序在 58/29 之间跳」） | **29 passed** | **恒真**（③④：锚点已被引擎消解） |
| **M2** `_relational_fetch`：把时间窗排到谓词**前面**（内部合取顺序真的变了） | `test_the_window_readings_are_identical_when_the_conjuncts_are_swapped` | **29 passed** | **恒真**（④：CLI 旗标顺序根本不进代码；`parts` 顺序是写死的） |
| **M3** `_resolve_column`：歧义分支改成"取第一个" | `test_an_ambiguous_bare_column_is_refused_with_every_candidate` | **1 failed** | **能咬** |
| **M4** `_relational_sort_rows`：删掉 tie-break 的初始排序 | `test_pages_made_of_ties_do_not_overlap_or_drop_rows`（docstring：「红的样子：删掉那趟稳定排序」） | **29 passed** | **恒真**（③：夹具的插入序恰好就是 `(kind, src_id)` 序） |
| **M5** `_relational_cell`：删掉 `\n` 转义 | `test_a_multiline_body_still_takes_exactly_one_line` | **5 failed** | **能咬**（连坐 5 条，说明这条断言真的在盯渲染） |
| **M6** `_relational_empty_note`：恒 `return None` | 三条空态用例 | **3 failed** | **能咬** |
| **M7** `_check_literal_family`：删掉 | 两条类型族用例 | **2 failed** | **能咬** |
| **M8** `_author_value`：删掉 url_token 解析（第 2 步） | `test_the_author_takes_the_hex_id_and_the_url_token_alike` | **1 failed** | **能咬** |
| **M9** 忽略 `--offset`（`ordered[0:limit]`，= 仓里 `MUTX22`） | `test_pages_made_of_ties…` | **1 failed** | **能咬**（但它咬的是 offset，不是它 docstring 说的 tie-break） |
| **M10** `readings["scanned"] = len(records)`（= spec T8-3 的反面） | 应让"scanned 是引擎计数器"变假 | **1 failed**，红的只有 `test_the_wide_table_matches_get_row_for_every_row` | **半恒真**（窗口那条 `scanned==4` 与 `matched==4` 同值，抓不到） |
| **M11** `_window_node`：`Between(column, low, None)`（只保留下界） | 4 条窗口/空态用例 | **4 failed** | **能咬** |

**逐条结论**

1. **Q-2「时间窗的 scanned 必须是区间内行数，不是 58」—— 半恒真。**
   它咬得住"丢掉上界"（M11 红），但**咬不住它点名的那个变异**（M1 全绿）。
   根因不在用例，在引擎：`executor._merged_pushdown`（`executor.py:387-431`）已经把同一列的多支区间取**交集**。
   我直接量了三种写法（真库、同一窗口）：

   ```
   >=lo and <hi    rows=3 row_reads=3 action=index
   <hi and >=lo    rows=3 row_reads=3 action=index
   Between         rows=3 row_reads=3 action=index
   ```

   ⇒ 设计 §2.6 的 **58 / 29 / 3 在 HEAD 上已经不可复现**。设计用那一组数字论证"必须加 `Between`"，
   而这条论证今天只对"代码更干净"成立，不对"代价"成立。**这是本轮被实测推翻的一条设计**（plan DoD #5 要的就是这一条）。

2. **Q-3「交换合取支顺序 scanned 不变」—— 恒真。**
   `--where` 与 `--since/--until` 在命令行上的先后**不进任何数据结构**：`_relational_fetch` 里
   `parts` 的顺序是写死的（`cli.py:3363-3373`）。所以这条用例在两种实现下都必定绿。
   我把**代码里**的顺序真的对调（M2），它仍然绿——因为它两次跑的是同一份代码。
   **这一条应当删掉或改成断言"内部两种拼法代价相同"**，否则它只会给人"顺序无关性已被保护"的错觉。

3. **Q-4 / T5-1「tie-break + 分页拼接」—— 恒真（对 tie-break），但顺手钉住了 offset。**
   夹具里 `ANSWERS` 的插入序恰好就是 `(kind, src_id)` 序，所以把 tie-break 整段删掉（M4），
   两页拼起来仍然等于整页。真正让这条用例红的是 M9（忽略 offset）。
   ⇒ 它**不是**"并列处切错"的判据。要咬住 tie-break，夹具必须让插入序**不等于** `(kind, src_id)` 序
   （例如先插 1005 再插 1001）。

4. **Q-5「一行一条记录」—— 能咬**（M5 红 5 条）。但设计要的是 `--format tsv` 的"行数 == 1 + returned"，
   而 tsv 不存在（C1）；现在的用例断的是 table 形态的"数据行数 == 6"。

5. **Q-7 歧义 / Q-9 三态 / Q-13 类型族 / §4.5① author —— 四条都能咬**（M3 / M6 / M7 / M8 各红）。

6. **T8-3「scanned 是引擎计数器」—— 没有独立判据。** M10 只被宽表那条抓到（它断 `scanned == 6+3`）。
   窗口那条 `scanned == 4` 与 `matched == 4` 同值，任何"用行数冒充 scanned"的实现都能过。

7. **判据面之间的空洞**（这些缺陷今天**没有任何用例**会红，等于没判据）：

   | 未覆盖的契约 | 对应缺陷 |
   |---|---|
   | `--kind user --since` ⇒ 3（Q-12） | P1-3 |
   | 谓词列里有 `None` 时怎么办（§3.6 部分失败） | P1-2 |
   | `readings.scanned` 与 `--author` 预扫（T8-3） | P2-1 |
   | 多 kind 的 `#! 取数` 索引名（§3.5） | P2-2 |
   | `window` 与 `mm-timeline` 逐值对拍（T1-1） | P2-4 |
   | `readings.unmatched` / `truncated`（§3.6） | P2-5 |
   | 缺省多类排序的收尾行（§3.4） | P2-6 |
   | `--select "*"`（§3.2） | P3-1 |
   | P15 的新入口必须走 `--json`（T11-1） | P2-6 |

---

## 研究者视角的真实体验（贴输出）

五个典型动作，全部在真库上跑。

### ① 某作者 2026 年的全部回答 + 作者名 + 问题标题（宽表）—— **能用**

```
$ mm-relational --store _scratch/bge/mm --app-db _scratch/bge/app.db --kind answer \
    --author 018591f0a41ff6ffcdf9b634a39eabd9 --since 2026-01-01 --until 2026-12-31 \
    --join "answer:author_id=user:src_id" --join "answer:question_id=question:src_id" \
    --select "answer.src_id,answer.created_at,answer.voteup_count,user.name,question.title" --order=-voteup_count

answer.src_id        answer.created_at  answer.voteup_count  user.name  question.title
2019476265271318001  1774260661         3                    无话可说   为什么网上有人说"才过几年就开始岁月史书了"？
2086939879326348338  1790345240         2                    无话可说   为什么普通中国护照免签的国家这么少？
2015037293438718019  1773202328         1                    无话可说   女孩花五十元买五朵玫瑰送妈妈，…
…
#! 分母：answer 活行 84 → 匹配 9 → 合计 9 → 本页 9
#! 取数：row_reads=79（join:answer+user/question）
# 全库：匹配 9 条，本页 9 条（--limit 50、--offset 0、--order -voteup_count；`--limit 0` = 只数不列）
```

**别扭的地方**：`created_at` 是 **epoch 秒**（`1774260661`），不是设计 §3.5 示例里的 `2026-04-25`。
整份实现里 `_fmt_time` 只用在窗口说明行和空态跨度上，**行里的时间从不格式化**，
`--json` 也一样（因为契约要求"数字原样字符串"）。研究者要自己 `date -d @1774260661`。
全部 answer 只来自 **8 个作者**（设计 §2.0），做 per-author 比较时看着"挺齐"，但设计 §2.0 自己写了这是**重尾抓取窗口**
（2026-08+09 占 28.4%）——命令输出里**没有**任何边界提示，只有"匹配 9 条"。

### ② 某时间窗内赞数 > 100 的内容 —— **answer 能用；跨 article/pin 必崩或必拒**

```
$ mm-relational … --kind answer --since 2026-01-01 --until 2026-12-31 --where "voteup_count > 100" \
    --select "answer.src_id,answer.created_at,answer.voteup_count" --order=-voteup_count
2087643949074859865  1790513104  5579
2082241308530422697  1789225014  2513
…
#! 分母：answer 活行 84 → 匹配 32 → 合计 32 → 本页 10
#! 取数：row_reads=39（answer:index idx_answers_voteup）
```

同样的意思换成跨类，**两种失败**：

```
$ … --kind answer article --where "voteup_count > 100" --select "answer.src_id,article.src_id,…"
错误：article.voteup_count 上的比较做不了：这一行里是 NoneType（None），而谓词里的字面量是 int（100）。
     `表.列` 的字面量类型契约在 `relational/schema` 那一侧，本执行器不做隐式转换…
exit=1

$ … --kind article --min-voteup 100 --limit 3
（同上，逐字一样；exit=1）

$ … --kind answer pin --where "voteup_count > 100" --limit 1
用法错误：--where 里的 `voteup_count` 在 pin 里没有这一列——谓词是**行条件**，跨类查询要求每一列在每一个 kind 里都有
（这次是 answer / pin）。只查有这一列的那一类：--kind answer（原文：voteup_count > 100）
exit=3
```

**这就是设计 §1 Q1 那句「回答和想法里赞数上 50 的」**：`pin` 的赞在 `like_count`、`article` 的 `voteup_count` 178/178 是 NULL。
一条命令做不到，而且跨类那条**不是给 3、是崩 1**。这是本报告最贵的一条。

### ③ 跨类型（answer+article+pin）按天看量 —— **只能拿到总数，按天要自己算**

```
$ … --kind answer article pin --since 2026-09-01 --until 2026-09-30 --limit 0
#! 分母：answer 活行 84 → 匹配 32 → article 活行 178 → 匹配 17 → pin 活行 271 → 匹配 58 → 合计 107 → 本页 0
#! 取数：row_reads=481（answer:index idx_answers_created）

$ … --kind answer article pin --since 2026-09-01 --until 2026-09-30 --select "answer.created_at,article.created_at,pin.created_at" --limit 4
answer.created_at  article.created_at  pin.created_at
1788323384         ∅                   ∅
…
```

三个问题一次比一次重：

1. **没有 `GROUP BY`**（设计 §3.7 明确把聚合推给 04），所以"按天"只能拿行 + 自己桶。行里的时间是 epoch，
   而三种类的时间在**三列**里，每列各有 2/3 是 `∅`——导出去以后要 `coalesce` 三列，这一步**没有任何提示**告诉研究者该这么做。
2. **`#! 取数：row_reads=481（answer:index idx_answers_created）` 这句话只说了第一个 kind 的索引**（`cli.py:3399-3404`：
   `if readings["index"] is None` 才写）。481 里有 178+271 是 **article / pin 的全表扫**，但读的人会以为"走了 created_at 索引"。
3. **同一库同一窗，`mm-timeline` 说 106**：

   ```
   $ mm-timeline … --kind answer article pin --since 2026-09-01 --until 2026-09-30 --json
   candidate_count 532  in_window 106  counts {'answer': 83, 'article': 178, 'pin': 271}  skipped {'no_vector': 1, …}
   ```

   107 vs 106，差的 1 条是"没有向量"。设计 §2.4 说「两边都不会主动说这件事」，设计 §3.7 要求「两处数字差 1
   必须在各自输出里说得清」——两边都**没有**说。研究者在图上看 106，在表里数出 107，会以为自己筛错了。

### ④ 一条语句形态的查询 —— **能用，但别名在真库上先撞墙**

```
$ mm-relational … --statement "FIND answer SINCE 2026-09-01 UNTIL 2026-09-30 WHERE voteup_count > 100 \
    SELECT answer.src_id,answer.created_at ORDER voteup_count DESC TOP 5"
answer.src_id        answer.created_at  answer.voteup_count
2087643949074859865  1790513104         5579
…
#! 分母：answer 活行 84 → 匹配 15 → 合计 15 → 本页 5
# 全库：匹配 15 条，本页 5 条（--limit 5、--offset 0、--order voteup_count DESC；`--limit 0` = 只数不列）

$ mm-query … <同一句>
错误：这个库是用 BgeEmbedding 建的，这次给的是 HashingEmbedding——两个模型的向量**不在同一个空间**里…
exit=1
```

`mm-query` 只要补 `--embedding bge` 就与 `--statement` **逐字节相同**（sha256 都是 `F3F008CA…`）。
但一条**纯关系**语句也要先过"向量模型"这一关，说明"别名"只在"我知道该补哪个旗标"时成立——
设计 §3.7 说的「`mm-query` 降级为 `mm-relational --statement` 的别名」在真库上不是替换关系。

另外语句形态**不能分页、不能只数**：

```
$ … --statement "FIND answer TOP 2" --offset 2   ⇒ 用法错误：`--statement` 与这些旗标不能同时给：--offset（exit=3）
$ … --statement "FIND answer TOP 2" --limit 0    ⇒ 用法错误：…：--limit（exit=3）
$ … --statement "FIND answer TOP 0"              ⇒ TOP 要正整数（querylang.py:617）
```

⇒ 设计 §1 Q5「把这次查询原样记下来，明天再跑一次还是同一张表」只对**第 1 页**成立。

### ⑤ 三种空态 —— **这一条做得好，实测三条互不相同**

```
$ … --kind comment --limit 0
#! kind=comment 在这个库里 0 行（这个库有的是：user 1139 / question 84 / answer 84 / article 178 / pin 271 / comment 0）

$ … --kind answer --since 2013-01-01 --until 2013-12-31 --limit 0
#! 窗口 2013-01-01..2013-12-31 内 answer 0 行；全库 answer 84 行，时间跨度 2018-10-24..2026-10-01
   （最早 2018-10-24T23:32:23+08:00、最晚 2026-10-01T14:08:59+08:00）

$ … --kind answer --since 2026-04-01 --until 2026-04-30 --where "voteup_count > 99999" --limit 0
#! 窗口内 3 行，谓词 筛掉 3 行（过滤后 0 行）
```

第三句有个小瑕疵：`谓词 筛掉` 中间多一个空格（`cli.py:3488` 的 f-string 拼接），而且**没印出是哪个谓词**
（设计 §3.6 的措辞里有 `answer.voteup_count > 100`）。要往上读一行 `#! 查询：…；where=…` 才能对上。

---

## 缺陷清单（分级）

### P1（会给出**看起来对的错答案**，或让主线动作直接崩）

**P1-1 `--where` 里写的表名被静默丢掉 ⇒ 查错表还给结果**

- 现象：`--kind answer --where "article.voteup_count > 5000"` 被当成 `answer.voteup_count > 5000` 执行，**不报错**。
- 成因：`_check_where_columns`（`cli.py:2992-3009`）取 `field.split(".")[-1]` 只核**列名**；
  `_rewrite_fields`（`cli.py:2975-2986`）按当前 kind **重写前缀**，把用户的 `article.` 扔掉。
- 复现：
  ```
  $ … --kind answer --where "article.voteup_count > 5000" --limit 0
  #! 分母：answer 活行 84 → 匹配 1 → 合计 1 → 本页 0
  #! 取数：row_reads=1（answer:index idx_answers_voteup）
  $ … --kind answer --where "answer.voteup_count  > 5000" --limit 0
  #! 分母：answer 活行 84 → 匹配 1 → 合计 1 → 本页 0        ← 逐字相同
  ```
- 期望：表名不在本次 kind（也不在 `--join` 的 outer）里 ⇒ **3**，与 `--select` 的规则一致（`--select article.x` 就是 3）。
- 影响：这正是设计反复要防的「猜一个 kind 就是'语法过了、结果不对'」（§3.2 规则 3、§4.1 Q-7）。
  `--select` 防住了，`--where` 没有——**同一条规矩在两条路上不一致**。

**P1-2 谓词列里有 `None` ⇒ 整条查询退 1（真库上 `article` 必然触发）**

- 现象：`--kind answer article --where "voteup_count > 100"` 与 `--kind article --min-voteup 100` 都退 **1**。
- 成因：`article.voteup_count` **178/178 全是 `None`**；`executor._matches` 的 `Compare`/`Between` 撞 `None` 抛 `ValueError`
  （`executor.py:489-517`），CLI 把它当"数据/结构错"退 1。
- 复现：
  ```
  $ … --kind article --min-voteup 100 --limit 3
  错误：article.voteup_count 上的比较做不了：这一行里是 NoneType（None）…  exit=1
  ```
- 期望：设计 §3.6 说"部分失败**不许退非 0**，跑通了就是跑通了，任何一项 > 0 都要出现在输出里"。
  这里应当"该行不入选 + 计数"，或至少 **3**（写法错）+ "这一列在这个库里全空，换个条件"。
- 影响：**设计 §1 Q1 的招牌动作（回答和想法里的高赞）在真库上做不出来**；`--min-voteup` 这个既有旗标在 `article`/跨类上直接废掉。

**P1-3 `--kind user --since` 退 1，并泄漏关系层表名（Q-12 未实现）**

- 复现：
  ```
  $ … --kind user --since 2026-04-01
  错误：表 users 没有这一列：created_at（可用：answer_count, articles_count, depth, …）  exit=1
  ```
- 期望：设计 §3.2 / §4.2 Q-12：**3**，消息列出"有时间的 kind"（从 schema 算）。
- 影响：错码（1 = 数据错，3 = 用法错）+ 泄漏 `users` 这个关系层命名（用户看到的是 `user`）；
  同一条命令对 `user` 明明能正常工作，只是不能加时间窗。

**P1-4 `mm-query` 在真库上不是 `mm-relational --statement` 的别名**

- 复现：`mm-query … "FIND article TOP 2"` ⇒ 退 1（模型空间不符），而 `--statement` 同一句 ⇒ 0。
- 期望：纯关系语句一个向量都不读（`RelationalStatement.wants_vectors()` 恒 `False`），**不该碰模型**；
  或者 `mm-query` 也走"按库记录的模型"（`_recorded_embedding_flag`，`--statement` 已经在这么做）。
- 影响：设计 §3.7 / Q-11 / 计划 T10-1 的"同一编译产物"在真库上不成立；`test_the_two_entry_points…`
  用的是 hash 库，永远看不到这条。

### P2（读数说了假话 / 契约缺一块，不直接给错答案）

**P2-1 `readings.scanned` 漏算 `--author` 的整表预扫（168 报 84）**

- 现象：`--author <hex>` 的收尾行写 `row_reads=84`，实际这次命令读了 **168** 行。
- 成因：`_author_value`（`cli.py:3075-3120`）先 `store.all_rows(kind)` 扫一遍；`_relational_fetch` 的
  `before = store.row_reads`（`cli.py:3376`）在这之后才取。
- 复现（在进程内把 `row_reads` 前后相减）：
  ```
  --author hex         exit=0  实际 row_reads 差值=168  打印=#! 取数：row_reads=84（answer:scan）
  ```
- 期望：T8-3「scanned == `store.row_reads` 的差值」——差值要覆盖整条命令。
- 影响：设计 §3.5/§3.6 把 `readings` 当"这次真的读了什么"的凭据，交给 04/06 当分母与可复现依据。这一条让它对 `--author` 撒谎一倍。

**P2-2 多 kind 的 `#! 取数` 只报第一个 kind 的索引**

- 现象：`row_reads=481（answer:index idx_answers_created）`，实际只有 answer 走了索引，article/pin 全表扫。
- 成因：`cli.py:3399` `if readings["index"] is None:` —— 只记第一次。
- 期望：按 kind 逐个报（`per_kind` 里已经有 `scanned`，只差索引名），或报 `混合：answer:index / article:scan / pin:scan`。

**P2-3 `skipped.no_time` / `bad_time` 恒 0，`unmatched` / `truncated` 不存在**

- 证据：`cli.py:3648` 硬编码；实测 `readings` 里没有 `unmatched` / `truncated`。
- 影响：设计 §3.6 说"任何一项 > 0 都必须出现在输出里"——这三项**永远不可能 > 0**，所以那句话对它们是空的。
  真库今天确实 0 未命中 / 0 坏时间，但契约值不在于今天的读数，而在于"下次出现时会不会被看见"。

**P2-4 `window` 与 `mm-timeline --json` 不能逐值对拍（+ 107 vs 106 无解释）**

- 证据：`rel.window = {from,to,until_inclusive,timezone,utc_offset}`，`tl.window = {from,to,until_inclusive}`；
  `rel.window == tl.window → False`。实测同窗 107（relational）vs 106（timeline）。
- 期望：设计 §3.5 第 1 条要的是"键逐字沿用"，这样两个命令的窗口只有一份真值。

**P2-5 缺省多类排序的收尾行与实际排序不符**

- 证据：`cli.py:3561` 印 `order_keys or [("src_id", False)]`，而 `_relational_sort_rows` 的第一趟是 `(kind, src_id)`。
  实测 `--kind answer article --limit 6` 六行全是 `answer`，收尾行却写 `#! 排序：src_id ASC`。
- 影响：`--json` 的 `query.order` 是 `[]`，靠收尾行/说明重建查询的人会得到**另一个顺序**。

**P2-6 P15 三个新入口仍从「文本」取数（新增第 9/10 个 `_parse_*`）**

- 证据：`db_views.py:611 _native_args` **不加 `--json`**；`635 _native_table` 切文本表；`652 _native_total`
  用正则 `匹配\s*(\d+)\s*条，本页\s*(\d+)\s*条` 从**中文文案**取总数；`1157-1158` 是唯一的取数处。
- 实测（把真库命令的输出喂给这两个函数）：
  ```
  page columns : ['answer.src_id', 'answer.voteup_count', 'user.name']
  page rows    : 5 [['517645189', '959', 'talich'], …]
  page total   : 84            ← 来自 '# 全库：匹配 84 条，本页 5 条'
  ```
- 与计划的关系：T11-1 原话「页面里的行数 == `--format json` 的 `returned`（**不是**从文本里数出来的）」、
  「这一页**不许**再写 `_parse_*` 这类正则」。实现正好相反。现有 8 条 P15 用例钉的是
  argv 透传 / 表头照命令 / 人话层，**没有一条**要求页面走 `--json`。
- 影响：设计 §2.2 的整段诊断（"文案一改，网页的读数静默变化"）在**新代码**里被复制了一遍。
  目前 `test_p15_where_reaches_cli` 断言 `共 2 条`，所以文案一改会红——**是运气，不是契约**。

### P3（能力缺口 / 小瑕疵）

| # | 现象 | 复现 | 影响 |
|---|---|---|---|
| P3-1 | 设计 §3.2/§3.5 的 `--format`、`--count-only`、`--max-rows`、`--explain`、`--select "*"` 全都没有 | `--format tsv` ⇒ `unrecognized arguments`，`exit=3` | 判据 Q-5/T2-1 的 tsv 那一半无法成立；`--limit 0` 只能靠记忆 |
| P3-2 | `--statement` 不能分页、不能只数（`TOP` 必须 > 0） | `--statement … --offset 2` ⇒ 3 | 语句形态记不下"第 2 页" |
| P3-3 | `--author` 每次先整表扫一遍（文本等值无法用 `author_id` 索引） | 见 P2-1 的 168 | 84 行的库多付一倍；生产 12.6 万行时是**每次查询多一次全表** |
| P3-4 | `--join` 表数没有 ≤4 的闸 | 代码里只有"基表唯一"检查（`cli.py:3161`） | 设计 §3.4 的上限没落地 |
| P3-5 | 空串与 `NULL` 都渲成 `—`（`cli.py:3132-3136`） | `user.headline` 418 个空串、`user.follower_count` 39 个 NULL（见文首「数据前提」第 ② 条），**没有一个列同时有两者** ⇒ 今天无实例 | 设计 §3.4 说"空与缺是两件事"，这里把"空串"与"缺值"合成了一件 |
| P3-6 | 说明行 `#! 转义：0 个单元格…` 只数**本页** | `--limit 0` 时恒 0 | 小；但它是一句"读数"，读的人会当成整次查询 |
| P3-7 | 语句里的谓词错误退 **1**，旗标里的同一种错退 **3** | `mm-query 'FIND answer FOLLOWING "x" WHERE voteup_count >= 4 SIMILAR "…"'` ⇒ 1 | 两个条件源两种码，脚本无法统一判"我写错了" |

---

## 我建议下一步做什么（3 条以内）

1. **先修"会给出错答案"的三处，再谈功能**：`--where` 的表名必须校验（不在 kind/outer 里 ⇒ 3）；
   谓词列遇 `None` 走"该行不入选 + 计数"（或至少 3），别让整条查询退 1；`--kind user --since` 归 3 并列出有时间的 kind。
   这三条都在 `cli.py` 一层能改完，且每一条都能写成"改坏会红"的判据。
2. **把"读数说假话"的四格补齐**：`readings.scanned` 改成命令级差值（含 `--author` 预扫）、`#! 取数` 按 kind 逐个报索引、
   `window` 的键对齐 `mm-timeline`（并把 107/106 那 1 条写进输出）、缺省多类排序的收尾行印**真实**的键。
   理由：01 交给 04/06 的是**分母**，分母错一次，后面所有比率都是错的。
3. **补三条真能咬的判据，删一条假的**：tie-break 的夹具要让插入序 ≠ `(kind,src_id)` 序；
   `Between` 那条必须能红（现在 M1 全绿——要么改断言"内部两种拼法代价相同"，要么把它降级为"语义等价"）；
   删掉"交换 CLI 旗标顺序"的那条（它恒真），换成"P15 走 `--json`、行数来自 `returned`"——那才是 T11-1 要的东西。
