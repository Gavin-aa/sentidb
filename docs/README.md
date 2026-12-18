# 文档系统

二十一篇当前文档 + 四份只读史料。**这一页是索引**：先读这里，再决定翻哪一篇。

> 编号文档在 **2026-12-18** 又跟着现行代码核过一轮：命令统一为 44 条 `mm-*`，引擎只讲
> `MultiModelStore`。旧的计划书（`docs/superpowers/plans/`）、规格书（`specs/`）、
> 调研记录（`discussion/`）与交接稿（`handoff/`）**物理上仍保留作历史证据，并未删除**；
> 它们记录当时打算怎么做，可能包含已删除的模块与命令，**不是今天的说明书**。查那段历史
> 可以看这些带日期的材料或 `git log` / `git show`；遇到冲突以现行代码、测试与编号文档为准。
>
> **2026-12-18 定位决定**：项目转入研究性/实验性阶段，`mm-ui` 停止功能迭代；待办里依赖前端
> 继续投入的条目已标为 `不做`，完成的文档项有证据。索引的"源码范围"只列现役实现；历史
> 实现只作普通叙述，不再出现在活链接里。

---

## 一、三条维护约定

1. **一篇文档 = 一个模块 = 一段源码范围。** 每篇开头都写明"源码在哪、测试在哪、
   关键命令是哪几条"，末尾有"我要改 X 该动哪个文件"的对照表。改代码的人先看那张表。
2. **路径与符号必须是真的。** 引用一律写成 `src/sentidb/multimodel.py:120-180` 这种形式
   （检查器认这个形状：冒号后是行号，削掉行号再判文件是否存在）。
   `scripts/check_doc_references.py` 会扫 `docs/`、`src/`、`tests/`、`scripts/`、
   `reports/` 与 `README.md`，**悬空引用直接让 `pytest` 变红**。
3. **数字必须能复现。** 文档里的读数都要带上"哪条命令、什么规模、什么时候"。
   会随数据变化的统计量不许写成常量；写常量就注明测量日期与库。

---

## 二、阅读顺序

不同的人从不同的地方进来，三条路：

| 你是谁 | 读什么 |
|---|---|
| 第一次接触这个项目 | [`01`](01-立项与核心设计.md) → [`02`](02-总体架构与代码地图.md) → 挑一个感兴趣的模块 |
| 要改一个功能 | [`02`](02-总体架构与代码地图.md) 的代码地图 → 对应模块文档第 6 节「我要改 X」 |
| 要接手运维/交接 | [`14`](14-运维与交接.md) → [`12`](12-数据资产.md) → [`13`](13-测试与质量.md) |

---

## 三、模块文档

| # | 文档 | 管什么 | 源码范围 | 测试 |
|---|---|---|---|---|
| 01 | [立项与核心设计](01-立项与核心设计.md) | 为什么做、研究定位、三条核心主张、创新点与边界 | ——（无源码） | —— |
| 02 | [总体架构与代码地图](02-总体架构与代码地图.md) | 分层、模块边界、一次调用的完整链路、文件→职责表 | 全部 | 全部 |
| 03 | [数据模型与三库身份](03-数据模型与三库身份.md) | 六类实体 + 关系 + 向量、实体键、schema、提交点、三份投影为何同源 | `multimodel.py` `identity.py` `storage/` | `test_identity` `test_i_model` `test_unified_commit` `test_row_segment` |
| 04 | [增删改查与一致性](04-增删改查与一致性.md) | 写路径（一次写=一次提交）、墓碑、copy-on-write、级联、幂等、审计 | `multimodel.py` `cascade.py` `storage/` | `test_delete_many` `test_cascade` `test_commit_point` `test_visibility` |
| 05 | [命令系统](05-命令系统.md) | 44 条 `mm-*` 的注册与分节、门与退出码、`--json` 约定、结果即制品 | `cli.py` `mmcmd/` `result.py` | `test_cli` `test_authz` `test_m7_json` `test_result` |
| 06 | [工作区与权限](06-工作区与权限.md) | 账号/角色、成员集、申请与审批、配额、租约、旁路库 | `appdb.py` | `test_authz` `test_workspace` `test_quota` `test_request` |
| 07 | [查询与优化器](07-查询与优化器.md) | 现行谓词/查询语言、关系连接、多模型混合选路；旧文档库 IVF 估算仅作离线模型与历史 | `predicate.py` `querylang.py` `optimizer/` `relational/` `storage/graph_segment.py` | `test_querylang` `test_executor` `test_join` `test_optimizer_cost` `test_optimizer_plan` |
| 08 | [事件与聚类](08-事件与聚类.md) | 现行余弦相似度图聚类、事件时间线、签字/撤回、二维投影；CF-tree 段仅作带标记的第一代史料 | `mmcmd/events.py` `mmcmd/event_entity.py` `eventstore.py` `projection.py` | `test_mm_events` `test_m5_event_entity` `test_t07_projection` |
| 09 | [时间性](09-时间性.md) | 版本链、as-of 读、`#N` 不示人、快照与恢复、陈旧检测 | `multimodel.py`（版本账）`staleness.py` `state_digest.py` `mmcmd/restore.py` `mmcmd/verify.py` | `test_as_of` `test_history` `test_versions_log` `test_snapshot` |
| 10 | [采集与语料](10-采集与语料.md) | 平台原文→行投影、抓取限速、cookie、扩库任务；旧断点续爬体检与 `ingest/` 仅见带日期的历史说明 | `corpus.py` `mmcmd/crawl.py` `scripts/crawl_zhihu.py` | `test_corpus_cli` `test_crawl_throttle` `test_m6_batch` |
| 11 | [前端](11-前端.md)（功能冻结） | 研究台既有三层（HTTP 壳 / 视图装配 / 每屏一个文件）、受控写面与维护边界；不再排功能迭代 | `ui/server.py` `ui/views.py` `ui/static/` | `test_ui` `test_ui_export` |
| 12 | [数据资产](12-数据资产.md) | `data/` 布局、库实例与规模、raw 录制、构建脚本、报告与设计稿 | `scripts/build_*` `data/` `docs/reports/` `docs/design/` | `test_demo_bootstrap` `test_reports` |
| 13 | [测试与质量](13-测试与质量.md) | 测试分层、变异测试、oracle 对拍、文档守卫、判据为什么这样写 | `tests/` `scripts/mutation_*` `scripts/check_*` | 全部 |
| 14 | [运维与交接](14-运维与交接.md) | 起服务、启动脚本、排障、常见坑、未完成清单 | 根目录脚本 / `.github/` / `pyproject.toml` | —— |
| 15 | [未接入界面的命令](15-未接入界面的命令.md) | 冻结前的历史评估：哪些命令能经 CLI 用但没有界面入口；入口路线已停止，不作为排期 | `src/sentidb/mmcmd/` | `test_m5_event_entity` 等 |
| 16 | [待办清单](16-待办清单.md) | **唯一的前线**：文档项已完成；现无排期待办，前端依赖项按冻结记 `不做` 与理由 | —— | —— |
| 17 | [简化与性能优化](17-简化与性能优化.md) | 本轮瘦身/重构/命令级性能/CRUD 放大分析；含事故、判据与下一阶段 | `src/` 全体 | `test_ui` `test_mm_verify` `test_mm_profile` 等 |
| 18 | [性能讨论：事实与已确认的决定](18-性能讨论事实与决定.md) | **只记事实**：开库/写/向量/解析/页缓存/一屏的实测分解、被否证的假设、已确认的四项改动、G1/G2 收益与改动量、36 条完整清单、待验证项 | `multimodel.py` `storage/` `derived_cache.py` `ui/server.py` | ——（测量脚本在 `_scratch/perf/`，未入库；原文带日期） |
| 19 | [本轮性能提升记录](19-本轮性能提升记录.md) | 十四项已落地性能改动、同机交替 A/B 实测、两条被实测否证的猜测与剩余项台账 | `multimodel.py` `derived_cache.py` `storage/` `optimizer/stats.py`（多模块，见原文 §1） | ——（实验记录） |
| 20 | [① 第二期：行载荷换紧凑二进制](20-①第二期-紧凑行设计.md) | `PACKED1` 的设计、兼容与开关、切法，以及原型实测的负结果与经验 | ——（设计与实测记录，原型在未入库目录） | —— |
| 21 | [全局加载条与操作反馈设计](21-全局加载条与操作反馈设计.md) | 全局加载条、三类操作反馈、并发竞态、可访问性与文件落点 | `ui/static/`、`ui/server.py` | `test_ui`（含渲染与静态资源检查） |

---

## 四、档案与史料（只读，不维护）

| 目录 | 是什么 | 为什么留着 |
|---|---|---|
| [`reviews/`](reviews/) | 逐轮审计报告与实操截图（`shots/` 下 1200+ PNG，约 110MB） | 每一次"像素对不上"的证据链都在这里；争议时它是唯一裁判 |
| [`reports/`](reports/) | 实验报告（p4–p11）+ 课程报告 | 每一条性能/正确性结论的原始转录；课程报告要引它 |
| [`design/mockups/`](design/mockups/) | 24 份可运行的 HTML 设计原型（另有 00-index.md 索引） | **改界面前的设计对照**；原型不是当前产品代码 |
| [`superpowers/`](superpowers/) | 旧计划书、规格书、调研记录与交接稿（`plans/` `specs/` `discussion/` `handoff/`） | 记录 2026-11-18 体系重写时"当时打算怎么做"；**保留不等于现行承诺**，其中的路径、命令数和模块可能已被删除 |

这四处**不随代码更新**：它们记录的是某一天发生了什么。引用它们时要带日期；不要把旧计划
当待办或现行规格。当前模块文档和待办分别看本页 §三与 [`16`](16-待办清单.md)。

---

## 五、模块之外的文档

| 位置 | 内容 |
|---|---|
| `DECISIONS.md`（根目录） | **只读历史**（2026-11-18 起）：`D-01 … D-100`，只追加、不改写。格式 `编号｜日期｜裁定｜依据｜落在哪｜supersedes`。**它记的是"当时为什么这样定"，不再是待办** —— 接下来做什么看 [16 待办清单](16-待办清单.md)。有测试钉住它的表格形状与跨文档引用 |
| `src/sentidb/ui/static/screens/README.md` | 屏文件的接口契约（`window.SCREENS` 的形状、`ctx` 提供什么、CSS 三条规矩） |
| `tests/fixtures/zhihu/README.md` | 抓取夹具的来历与脱敏说明 |
| 各模块首行 docstring | 单文件的"为什么这么写"，比模块文档更细；两者冲突时**以 docstring 与代码为准**，并回头修文档 |

---

## 六、这个文档系统怎么长出来的（给未来的维护者）

重写前有 147 份 markdown、约 90MB，其中 2.8MB 是计划书、728KB 是规格书、
110MB 是截图。问题不是"多"，而是**三个失效模式**：

1. **计划书当说明书用。** 计划书描述的是"打算建什么"，代码长完之后它就变成错的；
   而它写得最细，于是最容易被当成权威。
2. **同一事实有五个版本。** `mm-*` 的数量在文档里出现过 41 / 44 / 48 / 35 四个值，
   每个都有出处 —— 于是"数字"这件事在文档里失去信用。
3. **判据与文档脱钩。** 有 `check_doc_references.py` 这种自动判据却没人跑，
   于是注释里的悬空引用一路涨到 96 处（重写时实测）。

所以这一版的结构是：**一篇文档只管一段源码**，开头写死人名与路径，末尾给出
"改哪里"的对照表，并且**所有引用都要能过检查器**。新增功能时同步改那一篇，
不要新开一份"某某设计方案.md"。
