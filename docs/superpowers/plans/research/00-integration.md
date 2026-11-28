# 研究工作面改造 · 集成顺序与裁决（总控）

> 这份文件不是设计，是**顺序与边界**。六份设计各自成立，但它们的"改动面"会互相踩：
> 都有人要改 `multimodel.py`、都要往 `cli.py` 加命令、都要改覆盖率分母。
> 这里一次性把**阶段、文件归属、D 号**定死，后面按它派活。

---

## 0. 基线（2026-11-08）

```
命令 48（31 条 mm-*）   网页 25 页   DECISIONS 最大号 D-88
全量 3495 passed / 3 skipped（上一轮干净副本 3469 passed / 29 skipped）
变异脚本 51 个   MUTATION_SCRIPT_COUNT = 51
真库 _scratch/bge/mm + _scratch/bge/app.db（admin/demo1234）
     532 条有正文内容 / 616 活向量 / 1138 用户 / 1151 关注边 / head 2
```

## 1. D 号分配（**由这里一次性发，实施者不许自己编号**）

| 号 | 归属 | 内容 |
|---|---|---|
| D-89 | 03 导出 | `mm-export` 的三件套契约（数据 + `codebook.csv` + `manifest.json`）；`as_of` 必须写成数字；三种空分开计数 |
| D-90 | 03 导出（引擎） | `_ReadAtView.all_rows(kind)` —— 逐行 `get_row` 是反向线性扫（1756 行 10.9 s vs `all_rows` 43 ms，253×） |
| D-91 | 04 分析 | 分布口径换成**分位数 + 缺失/零值分开**；`ColumnHistogram` 的 16 等宽桶**不再被当分布读**；`mm-stats --json` 瘦身 |
| D-92 | 04 分析 | `mm-events` 加 `--window-days`（边判定多一个 `‖Δt‖ ≤ W`）+ footer 五行读数 |
| D-93 | 05 探索 | `mm-profile`：可问性 + 缺口码（"缺席没有名字"这件事第一次被命名） |
| D-94 | 06 可复现 | `state_digest`（内容级）+ `state_tag`（提交点级，明写不证明内容）；`store_id` 退出可复现判定 |
| D-95 | 01 查询 | `mm-relational` 正经化（时间窗 / where / join / select / `--json`），`mm-query` 降为 `--statement` 的同一编译产物 |
| D-96 | 02 爬取 | 待 02 设计定稿后填（**保留号**） |

⚠️ 实施者若发现需要新裁定：**在报告里写明内容，由总控发号**，不许自行占用。

## 2. 阶段与文件归属（并发红线）

| 阶段 | 谁做 | 允许改的文件 | 不许碰 |
|---|---|---|---|
| **E 引擎**（串行，一个 agent） | 一个 engineer | `src/sentidb/multimodel.py`、`src/sentidb/relational/loader.py`、`src/sentidb/predicate.py`、新增 `src/sentidb/state_digest.py` | `cli.py` / `webpages/` / `mmcmd/` |
| **C1–C4 新命令**（并行 4 个） | 各一个 | 各自 `src/sentidb/mmcmd/<名>.py` + 各自测试 | `cli.py` / 别的 `mmcmd/*` / `multimodel.py` |
| **C5 查询面**（串行，一个） | 一个 | `src/sentidb/cli.py`（`mm-relational` 段）、`src/sentidb/querylang.py` | `mmcmd/*` / `multimodel.py` |
| **W 网页**（并行，按文件） | 各一个 | 各自 `src/sentidb/webpages/<区域>.py`；`web_mm.py` **只许加侧栏项** | 别的 `webpages/*` |
| **I 集成**（我） | 我 | `tests/test_cli.py`、`DECISIONS.md`、`frontend/08-coverage-matrix.md`、统计口径 | — |

**E 必须先做完**：C1（导出）要 `_ReadAtView.all_rows`、C2（聚合）要 `fold()`、C4（可复现）要 `state_digest`。
**C5 必须独自跑**：它改 `cli.py`，和 E 之后的任何 cli 改动都会撞。

## 3. 六份设计的交付面（对账用）

| 设计 | 新命令 | 网页 | 引擎诉求 |
|---|---|---|---|
| 01 查询 | 无（扩 `mm-relational`，降级 `mm-query`） | P15 补时间窗/宽表/`--json` 迹象 | 主码 O(1) 取行；谓词加区间节点；`scan_index` 类型强转 |
| 02 爬取 | 待定 | 待定 | 待定 |
| 03 导出 | `mm-export` | P17 结果旁「导出」 | `_ReadAtView.all_rows` |
| 04 分析 | `mm-agg` | **P25 `/db/analysis`** | `fold()` 流式折叠 |
| 05 探索 | `mm-profile` | **P28 `/db/profile`** | 无（只读既有 API） |
| 06 可复现 | `mm-repro` | P20 档案列表；P17 抬头；P19 说法订正；P21 一格 | `state_digest`；模型身份进 `schema.json`；`SNAPSHOT.json` 加 provenance |

⇒ 命令 **48 → 52**（新增 4 条；`mm-*` 31 → 35，已达成）；网页 **25 → 27**（P25 分析 / P28 画像；P25 进行中）。⚠️ 02 的第二批（`mm-corpus-ingest`）会把命令推到 **53**，那是下一阶段。
⇒ 覆盖率 C1 分母 **30 → 34**；`without_embedding` 与两份手写清单同步；`MUTATION_SCRIPT_COUNT` 51 → 52。

## 4. 每阶段的验收（不是"跑绿了"，是"黄金读数对得上"）

| 阶段 | 硬验收 |
|---|---|
| E | 每条引擎新 API 都有单元判据 + **一条同源对拍**（`all_rows` 与逐行 `get_row` 逐列相等）；`fold()` 与 `all_rows` 聚合值相等；`state_digest` 在"改一个字节"后必须变（06 已给读数：`ed1e17a0…` 不变、`1e00fd6d…`→`ad1eb544…`） |
| C1 | 多行正文在 CSV 里**第 2 行仍在同一格**；新增一行后 `--at 旧head` 导出**逐字节相同**；三种空各一个计数；`Content-Type: text/csv` + `Content-Disposition` |
| C2 | 聚合值 == 手工从导出 CSV 算的；`@day` 分桶按上海自然日；缺失与零值分开 |
| C3 | 每条缺口码在本库能产出；`p50` 等分位数与手工分位一致（最近秩，不插值） |
| C4 | 同一库同一查询两次 `state_digest` 相同；改一个字节则不同且退 1；不可比退 3 |
| C5 | `mm-relational --statement` 与 `mm-query` 输出**逐字节相同**；时间窗边界按上海自然日；`--json` 整份可解析 |
| W | 每页 `data-view` 与 01 §6 一致；0 处「暂不显示」是假话的地方 |
| I | 全量 + 干净副本 + 悬空 0 + 树干净 + C1 34/34 |

## 4.5 C5 阶段必须一并修掉的既有缺陷（我已实测确认）

1. **`mm-relational --author` 只认主码、但 help 说收主页标识**：`--author 018591f0a41ff6ffcdf9b634a39eabd9` ⇒ 匹配 12 条；`--author 35-92-93-8`（同一个人）⇒ 匹配 **0 条且退 0**。这是"静默给空集"的老病（与已修的 `mm-hybrid --follower` 同型）：要么解析 token、要么改 help，**不许两种情况都给 0 条还退 0**。
2. **`mm-query` 的输出格式**：01 实测 `FIND article` 退 1、`FOLLOWING` 必填、默认 `min_voteup=100` 让首次使用者大概率看到 0 条 —— C5 若要降级它，必须给"降级后旧写法仍按原样工作"的判据（否则用户的脚本会静默变空）。

## 4.6 实际交付对账（2026-11-08 收口时填）

| 设计 | 命令 | 判据 | 提交 | 实测招牌读数 |
|---|---|---|---|---|
| 03 导出 | `mm-export` | 28 | `76021c9`（主实现被 `0faf254` 扫入） | 182 行正文在 CSV 里仍是**一个单元格**；全库 1756 行 1,143,425 B；三种空 `excerpt` 84/84 null · `voteup_count` 178/178 null · `headline` 419 空串 |
| 04 分析 | `mm-agg` | 32 | `0faf254` | 533 = answer 84 + article 178 + pin 271；`follower_count` 有值 1100 / 缺失 39 / p50 448 / p90 86945 |
| 05 探索 | `mm-profile` | 45 | `5f835fd` `77e80b4` `8c208f6` | 覆盖 64 列 = 有值 47 + 全空 8 + 无行 9；缺口 **24 条 / 10 种码**；可问性 3 能答 / 3 部分 / 6 不能答 |
| 06 可复现 | `mm-repro` | 24 | `bd380db`（主实现被 `0faf254` 扫入） | 改一个字节 ⇒ `--check` 退 1、首处不同是 `state_digest`；同内容换目录 ⇒ 0；只有 tag 的档案 ⇒ 3 |
| 01 查询 | （扩 `mm-relational`） | 进行中（C5） | — | 见 C5 报告 |
| 02 爬取 | `mm-corpus-ingest`（拟建） | 设计已交 | — | `02-crawl.md` 998 行 + 计划 518 行 |

## 4.7 一次并不干净的提交（如实记在这里，历史不改）

`0faf254` 这一个提交里混进了四个人的东西（`aggregate.py` / `exports.py` / `repro.py` / `profile.py` 与它们的三份测试 + 十份 docs）。原因：总控先 `git add <目录>`，随后一条**不带 pathspec 的 `git commit`** 把当时索引里的全部内容一起提交了（并行 agent 已把各自的文件 `git add` 好，正等着自己提交）。

- **内容是对的**（三个 agent 都核对过工作区与 HEAD 零差异、sha256 一致）；错的只是提交信息。
- **不改历史**（本项目禁 `--amend`）。此后所有提交一律 `git commit -m … -- <文件…>`。
- 四个 agent 里有三个主动报告了这件事 —— 这是"报出来"而不是"掩盖"的样子。

## 4.8 收口记录（2026-11-09）

### 最终账

| 项 | 数 |
|---|---|
| 命令 / `mm-*` | **52 / 35**（`mmcmd.FAILED == {}`）|
| 网页 | **27**（`webpages.FAILED == {}`；数据库视角侧栏 11 项）|
| 覆盖率 | **C1 34/34 · C2 152/152** |
| 决策 | **D-89 … D-99**（11 条，每条带实测依据）|
| 变异脚本 | **52 个**；干净副本里 `--check` **51/51 全部 0 个坏锚点** |
| 全量（干净副本 `_scratch/clean_r3`，HEAD `eeb7cae`）| **3828 passed / 58 skipped / 3 deselected / exit 0**（16 分 40 秒）|
| 悬空引用 | **0**（11,083 / 11,083）|

### 六份审查 → 已修的

| 来源 | 问题 | 修复 |
|---|---|---|
| 03 导出 | manifest 列数与文件差一（15 vs 14）| `6f7776c` + `2100d6d`：三方都取 `_with_time_companions` 后的完整列 |
| 03 导出 | 三条判据恒真（部分 null / 区过滤 / `n_distinct`）| `5a19ca5`：加"部分 null"形状、真工作区、精确 `n_distinct` |
| 06 可复现 | 三条判据恒真（状态优先 / `state_tag` 键序 / `code` 段）| `c133e4d`：造"库与产出物都变"的夹具等 |
| 05 画像 | **P0** `structured_missing` 因果反了（把采集 artifact 说成数据性质），页面抄了第二份 | `e18d68a` + `eeb7cae`：note 按读数分三支；页面改成读命令给的 note |
| 02 爬取 | **D-97 未修**（活 bug）+ 未登记的"子目录二次装载会降级" | `da84a0a`：合并收成 `relational/merge.py` 一处，两条写入路径都调它 |

### 审查指出、**还没修**的（如实留在这里）

| 级别 | 问题 | 出处 |
|---|---|---|
| P1 | `heavy_tail` 的 p90 护栏为凑 spec 的"2 条"藏掉两条真重尾（`article.like_count` 234×、`favorite_count` 266×），而 A-27 断的正好是护栏之后的输出 | 05 审查 |
| P1 | 8 条 `all_null` 里 3 条是"装载器从不写"的列（`user.voteup_count` / `thanked_count` / `found_via`）⇒ 被误读成"数据里没有" | 05 审查 |
| P1 | 12 条可问性里 5 条理由站不住；其中 `influence` 的**结论本身错**（说影响力不可做，而 `follower_count` 有值 1100 人、max 3.9 亿）| 05 审查 |
| P0/P1 | spec §3.6 要求的四件网页侧（`Download` 响应类型 / `/db/export` 三屏 / 控制台删 `&format=csv` / 审计页换 `Download`）**一件没做**；研究者从网页拿到的仍是"整份 CSV 塞 `data:` URI"的老路 | 03 审查 |
| P1 | `mm-repro --check` **不重跑**：它只证明"这份文件与当时那份一致"，不证明"这些行真的在库里"；一份两行编造内容的 CSV 盖章后也能核对为 0 | 06 审查 |
| P1 | 从**没有 `.git`** 的源码副本跑 `--check` ⇒ 退 **1**（按码表应是 **3 不可比**）| 06 审查 |
| P1 | `--embedding-side` 是纯标签（不改引擎行为），但 `--check` 会给它背书 | 06 审查 |
| P2 | 02 爬取整块**只有设计**（998 行 spec + 518 行 plan），`mm-corpus-ingest` 未实现 | — |

### 两次自己造成的坑（写在这里免得再犯）

1. **`0faf254` 混进了四个人的东西**：`git add <目录>` 之后一条**不带 pathspec** 的 `git commit` 把并发 agent 已暂存的文件全带走了。内容对、信息错，历史未改写。此后一律 `git commit -m … -- <文件…>`。
2. **一次跑 3 小时的变异任务污染了主树**：它每跑一条变异就临时改 `src/` 再还原，与全量测试、与三个审查 agent 并发 ⇒ 期间派生的"残留变异"（`# MUTK11` / `# MUTR01` / `# MUTT10M30` …）全是它留下的，而且让一次全量跑作废。此后变异**只在 `_scratch/` 的干净副本里跑**，且串行。

## 5. 已知的"账要一起改"的地方（漏一处就会红）

```
① cli.py：`main()` 的可用清单已经是**派生**的（勿再手写）；docstring 中文数字「四十八」→「五十二」
② epilog：「三十一条 mm-*」→「三十五条」
③ tests/test_cli.py：`names` 硬清单 + `without_embedding`（按参数表算）
④ frontend/08-coverage-matrix.md：§0.5 豁免表 + §1 C1 分母 30→34 + §2 参数账
⑤ tests/test_web_coverage.py 的 `_EXEMPT` 与它的一致性判据
⑥ tests/test_mutation_anchors.py：MUTATION_SCRIPT_COUNT 51→52
```
