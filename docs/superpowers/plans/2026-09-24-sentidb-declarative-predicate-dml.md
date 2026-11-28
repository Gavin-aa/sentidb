# 线 1：声明式谓词统一 + 写操作走查询层 — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 `SELECT` / `DELETE` / `UPDATE` 共用同一套声明式谓词与同一处判定实现，使删除与更新从"按 doc_id 的单点操作"升级为"对一类数据的集合操作"。

**Architecture:** 新增一个自包含的谓词模块（词法 → 递归下降解析 → AST → `(doc, event_id) -> bool` 的判定函数）；`query.py` 把现有的掩码/候选过滤两处核心循环抽成"接受任意判定函数"的通用函数，`QueryFilters` 与新的谓词表达式都编译到同一条路径上；`db.py` 在其上提供 `delete_where` / `update_where`，`delete(doc_id)` / `update(doc_id)` 退化为它的单点语法糖。

**Tech Stack:** Python 3.11+、NumPy、pytest；不引入任何新依赖。

**上位文档：** `docs/superpowers/specs/2026-09-24-sentidb-database-identity-design.md`（§5.1 / §6 / §7）

---

## 范围与前置

**本计划覆盖 spec 的 §5.1 与 §5.3 的前置部分**（线 1）。线 2（统计/代价/EXPLAIN）、线 3（分段存储）、线 4（延伸）各自另有计划。

**本计划不动盘上格式**：不升 `format_version`、不改 `vectors.seg` / `docs.jsonl` / `tombstones.log` 的布局。这是它被排在第一位的原因（spec §6）。

**基线**：`python -m pytest -q` → `533 passed, 1 deselected`。**每个 Task 结束时这个数字只能涨，不能跌。**

> 各步写的 `Expected: NNN passed` 是当时算出来的**累计值**。若某个任务在实施中多加了测试
> （评审提缺陷是常事），后面所有任务的数字都要跟着平移——**判断标准始终是「比上一步只多不少」，
> 而不是那个绝对数字**。本计划已经因此整体平移过两次。

### 两条明确的设计边界（不是遗漏，是刻意的）

1. **`event` 不进谓词语言。** 事件归属不是文档字段，而是"文档 → 事件"的**派生映射**，需要经 `canonical_event` 解析别名——那是引擎层的职责。因此 `--event-id` 保留为独立参数，与 `--min-score`（分数谓词，要打完分才有）同一性质。谓词语言只覆盖**文档字段**：`doc_id` / `source` / `timestamp`（别名 `ts`）。
2. **`min_score` 不进谓词语言。** `query.py` 的模块文档已写明它是**分数谓词**，只能在打分之后生效；删除/更新不打分。强行塞进去会让"谓词"这个词同时指两种东西。

### `timeline` 的 `--since/--until`

spec §5.1 要求消掉"同名参数不同语义"的包袱。`timeline` 的 `--since/--until` 是**事件跨度重叠**语义，与文档级时间窗不同。做法：主名改为 `--overlap-since/--overlap-until`（名字本身说明语义），`--since/--until` 保留为**可用别名**（旧脚本/报告不破），README 一律改用新名。

---

## 实施中发现的问题（Tasks 1–8 已执行，这些教训对后续任务同样有效）

> 本计划是边实施边校正的。以下每一条都是**执行时踩到的真问题**，记在这里是为了让
> Tasks 9–16 不再踩一遍。

**1. 凡是要改 `_prefilter` / `_postfilter` 的任务，必须**逐个 call site** 检查。**
Task 8 的计划只写了"把建掩码那一处换成 `predicate_mask`"，但 `_prefilter` 里
**ivf 子分支**也单独调了一次 `passing_candidates`——只改暴力分支的话，
`--filter-mode pre --backend ivf` 会**静默忽略 `where=`**（结果照常返回，只是没过滤）。
一个函数里同一个判定被调用几次，就要改几次。

**2. 任何"给参数加类型校验"的 `elif` 分支都必须先判 `is not None`。**
Task 8 给 `where` 加类型校验时，写成
`if isinstance(where, str): ... elif not isinstance(where, _Base): raise`
会让**所有既有调用方**（`web.py`、`cli.py`、以及全部 `filters=` 的老用法，`where` 为
`None`）直接被拒——实测 **41 条测试变红**。正确写法是先
`if where is not None and not isinstance(where, (str, _Base)): raise`。

**3. 纯重构也必须给**被抽出来的核心**补直接测试，不能只靠"既有测试全绿"。**
Tasks 5/6 写的是"无新测试，既有测试即安全网"——这对**调用方**成立，对**被抽出的核心**
不成立：计划自己在 Task 6 的注意里描述的那个 bug（判定函数第二个实参传 `None`
而不是 `event_of(doc_id)`）恰恰是既有测试**抓不到**的。评审据此指出
`passing_predicate_candidates` 当时零调用零测试，且 `live=` 在这条路上没人钉——
已由 `a980d79` 补上（`test_query_where_excludes_tombstones_in_both_modes`）。
**后续每个新入口都要有一条直接覆盖它的测试。**

**4. "比较两次查询的结果"不算测试。**
Task 8 原本的四条 `where` 测试都只比较"`where` 的结果"与"`filters` 的结果"，
两边都没有非空断言——**把 `where=` 整条忽略掉，它们照样全绿**。
已由 `a980d79` 补强。写断言时问一句：**如果我这个特性完全没实现，这条测试会红吗？**
（验证手段：临时把特性短路掉再跑一遍，看有几条变红。补强后这个变异让 6 条测试变红。）

**5. Task 9 修正了计划里一处自相矛盾的测试（已裁定）**：
`test_delete_where_reports_already_deleted_separately`（计划 L1200）与
`test_delete_where_never_touches_already_deleted_rows`（L1226）、重跑用例（L1217）、
以及 Task 11 的用例（L1445）**要求相反的结果**。三条对一条，且"只匹配存活文档"是
本计划的硬约束，所以**错的是 #2 的 setup 而不是它的期望值**：在"只匹配存活"的前提下，
`already_deleted` 只可能在"目标算出来之后、删它之前那条被删掉"时非零。
现在的 #2 用一个鸭子类型的谓词节点在**判定过程中**删掉那条文档，造出真实的墓碑竞态，
期望值保持原样。**生产代码没有任何迁就。**

推论（Task 13 的 CLI 文案要注意）：续跑时 `already_deleted` **恒为 0**，
所以 `此前已删：{...} 条` 这行在续跑场景下永远打印 0——措辞要么改掉，
要么明确它只在竞态下非零。

**6. Task 10 又发现一处"计划写死了不可能的顺序"（已裁定）**：
`test_update_where_rewrites_a_class_of_documents` 断言存活行的来源序列等于
`["weibo_old", "zhihu"]`。**这做不到**：copy-on-write 把新版本追到最大的 doc_id，
而 `iter_documents` 按 doc_id 升序产出，所以被改写的那行永远排最后
（两种插入顺序都试过，都是 `['zhihu','weibo_old']`）。要得到计划里的顺序只能
"原地改写、复用旧 doc_id"——而那正是硬约束 1 禁止的。**这次连"改 setup"都救不了，
错的是断言里的顺序**。已把计划改成按内容断言（并补上 `new_doc_ids` 精确值、
未命中行未被动过、新行 doc_id > 0 等更强的断言）。

**教训（对 Tasks 11–16）**：凡断言"顺序"的地方都要先问一句
*这个顺序是哪个设计决定的？* 本项目的两条顺序约定是
①`iter_documents` / 索引按 doc_id 升序；②copy-on-write 的新版本在**末尾**。
两者叠加时，改写后的行必然在最后。

**7. Task 11 发现计划自相矛盾：`delete` 与 `delete_where` 会互相调用（已裁定）**：
Task 9 的 `delete_where` 是"逐个目标调 `self.delete(doc_id)`"（见本文件 L1320），
Task 11 Step 4 又把 `delete` 改成 `return self.delete_where(f"doc_id = {doc_id}")["deleted"] == 1`。
两者合起来是**无限递归**：`delete(0)` → `delete_where("doc_id = 0")` → `delete(0)` → …
实测（变异：把 `delete_where` 里的 `_tombstone` 调用换回 `self.delete`）＝
**24 failed, 1 error，全是 RecursionError**——计划字面组合根本跑不到 593。
**裁定：方向只能单向——谓词路径在下、单点语法糖在上。** 已把原 `delete` 的函数体抽成
`_tombstone(doc_id)`（删除路径上唯一写墓碑的地方），`delete_where` 的目标循环调它，
`delete` 退化成 `delete_where("doc_id = N")`。Task 9 那条竞态测试的语义**原样成立**：
`_tombstone` 返回 False 时照旧计入 `already_deleted`。

**8. Task 11 又一处断言与实现互斥：`update` 的越界 id（已裁定）**：
`test_update_on_a_deleted_or_missing_document_raises` 断言 `update(9)`（当时只有 1 条文档）
抛 `KeyError`，而计划 Step 5 要求 `update` 先做"类型 + 范围"检查。行号是**紧密**的：
`[0, n_docs)` 里每一行都真实存在（最多是被墓碑了），所以"从未存在"就等于"越界"——
**连改 setup 都救不了**：不存在"存在但从未写过"的 id。用户验收条件明写
"越界 id 必须 `ValueError` 且提到越界，**不是** `KeyError`"，所以这次错的是断言。
保留它钉的**全部事实**（越界与已删除都不许静默变出新行），只把越界那一侧的期待值换成
新契约，并补上负数越界与类型错误。`get_document` 的 `KeyError` 与 CLI `_cmd_update` 里
那句"库里没有这个 doc_id"因此退化成**兜底分支**（Task 13 写 CLI 文案时别再当主路径）。

**9. 教训（Task 11）：行为等价的重构，"比较两条路的结果"抓不住它。**
计划给 Task 11 的两条测试**改造前就全绿**（`delete(0)` 与 `delete_where("doc_id = 0")`
的等价性在改造前就成立），按教训 4 做变异（让 `delete` 绕过谓词路径）**一条都不会红**。
裁定：不新增测试函数（保持 593 的计数），改在测试里加**探针**——用 `SentiDB` 子类记录
`delete_where` 的实参，断言 `delete(0)` 进去时拼的是 `"doc_id = 0"`。
变异实测：绕过谓词路径 → 该测试红。**推论（对 Tasks 12–16）：一次改造越是"行为等价"，
行为断言越抓不住它——判据必须落到接口/调用关系上，否则"特性没实现"与"实现了"同绿。**

**10. 遗留的改进项（不阻塞，交给后续任务顺手做）**：
- `query.py` 的"无文档级谓词"快路是"结果 ± live 掩码"的**第三份**实现，且带着
  `n_docs` 校验的第二份拷贝。可抽一个 `_live_only_mask(n_docs, live)` 让两处共用
  （评审 Important 2）。
- `predicate.py` 的词法对 `doc_id = 1.` 会静默接受成 `1`，与同一次提交对 `7.9` 的
  零容忍不一致；数字形状校验应当下沉进词法（评审 Minor 3）。
- `mask_from_callable` / `pass_candidates_from_callable` 目前是公开名但只在本模块用，
  按本仓库风格应当加下划线。
- `query(where=<自定义节点>)` 会因为 `isinstance(where, _Base)` 报错，而
  `delete_where(<同一节点>)` 接受它（只要求有 `.evaluate`）。两者都是计划原文，
  统一会动到 `tests/test_query.py` 里钉住的报错文案，留给后续决定。

**11. Task 12 发现计划自相矛盾：`query --where` 与 `--min-score`/`--event-id` 无法共存（已裁定）**：
Task 12 Step 4 给 `_cmd_query` 的代码是
`database.query(..., where=args.where, filters=QueryFilters(min_score=args.min_score), ...)`
——**这行必炸**。`db.query` 的互斥检查是
`if where is not None and filters is not None: raise ValueError("where 与 filters 互斥")`，
即**只要两个参数同时非 None 就拒，不管 `filters` 里装的是什么**。
计划作者显然以为"`filters` 只装 min_score 就不构成互斥"——`db.py` 的 `query` docstring
L834-835 正是这么写的（"`min_score` 与 `where` 是条件与门槛的关系，**不构成上面那种互斥**"），
**但那是错的那一句**：它下面十行的实现与它相反，且
`tests/test_query.py::test_query_rejects_where_together_with_filters`（L926，传的是**空**
`QueryFilters()`）把它钉死了。Task 12 的硬约束又禁止改 `db.py` / `test_query.py`。

裁定：**只能承认这两个参数在当前接口下不能共存**，做法是在 `_check_query_args` 里把
"`--where` + `--min-score`"与"`--where` + `--event-id`"都拦成**参数错误（退出码 1 + 一句
说清该去掉哪个参数的中文）**。两条都不能改成"静默忽略"：后者会让输出写着
`过滤：事件=0`、实际按全库回答——**一句听起来生效、实际没生效的报告**，比报错坏得多
（实测确认过：只把 `filters` 置 None 时，`--where X --event-id 0` 确实照常打印
`过滤：事件=0` 并按全库返回）。坏谓词仍在**开库前**解析（本仓库 `_check_args` 的约定），
实测"库不存在 + 坏谓词"报的是谓词错误而不是"打不开库"。
变异（`where=None` 传给 `db.query`）实测 **5 条测试变红**。
（实施提交：`ec93ae4`；基线 593 → 596，未动 `predicate.py` / `query.py` / `db.py` / `web.py`。）

**11b. 这条裁定已被推翻（缺陷修复提交 `1aa4081`）**：互斥的范围不该是**整包** `filters`。
`filters` 里只有 `sources` / `time_range` 与谓词语言是"同一个文档字段条件写两遍"，才真正
无解；`min_score`（打分之后的门槛）与 `event_ids`（台账解析出来的"文档 → 事件"派生映射）
都不是文档字段，与 `where` 正交，同时给出时必须都生效。于是：
①`db.py` 的互斥判据改成 `query.needs_document_fields(filters)`（sources/time_range 的同一处
定义），报错文案点名"文档级谓词重复"；②`query.py` 的 `predicate_mask` /
`passing_predicate_candidates` 收 `event_ids=`（新增 `_and_event_membership` 把事件归属
合取进判定，语义逐条照抄 `compile_doc_predicate`：None=不过滤、空集=全不过、不在树里=
不命中），`db.py` 在 post 与 pre 两条路上都把已解析的集合传下去；③`_check_query_args` 的
两条拦截删掉，`filters` 与 `--where` 一起传给 `db.query`。
上面那句"`过滤：事件=0` 却按全库回答"因此不再成立——**那句报告现在是真的**（两条路径
共用同一处事件判定，这正是本裁定当初要防的那个失败模式，所以删除拦截与接入事件过滤
必须是同一次改动）。基线 596 → 602 passed；把事件 AND 变异成 no-op 时新增的 5 条用例全红。
推论①②随之作废：任何新入口（含 Task 15 的 Web 谓词输入框）都可以同时给文档谓词与
`min_score` / `event_ids`，仍然互斥的只有文档级 filters。

**推论（对 Tasks 13–16，尤其 Task 15 的 Web 部分）**：
①`db.query` 的"`where` 与 `filters` 互斥"比 docstring 说的严——**任何想同时用两者的新入口
都会撞上它**，别照着 db.py L834-835 那句写代码；
②Web 的**结构化表单**（`web.py` 的 `source/since/until/min_score`）不受影响，因为它走的是
`filters=` 一条路；一旦 Task 15 给 Web 加"谓词输入框"，它就会撞上这堵墙——
要么表单与谓词二选一，要么先动 `db.query` 的互斥语义（那会动 `tests/test_query.py`）；
③`_parse_sources`（`cli.py` L221）现在是**零调用的死函数**，计划 L1830 还要求 Task 13
"在 `_parse_sources` 附近"加 `_parse_set`——当时的裁定是"留着它，别删掉当锚点"。

> **（Task 17 更正，代码评审 Important 项）那条裁定已作废：函数已删除。**
> 锚点的用途只是"给 `_parse_set` 一个落点"，而 `_parse_set` 早已落地、有自己的位置
> （`update --where` 的赋值列表一节），锚点不再需要。反过来，留下的代价是真的：
> 它的 docstring 描述着 `--source` 这个**任何子命令都没有**的 flag，读代码的人会以为
> "CLI 还有按来源过滤这条路"，或者顺手把这只没人验过的函数接回某个分支——而消灭
> "同一个条件第二种写法"正是本计划的全部意义。`tests/test_cli.py` 现在有一条
> `test_the_removed_source_flag_helper_is_gone` 钉住它不会悄悄回来。

**12. 顺带记录（Task 12 的一处已有隐患，未在本任务修）**：`query` 的"窗口倒置"从
**参数错误**变成了**合法但谁都不命中**（`timestamp >= '2023-11-15' and timestamp <
'2023-11-14'` → 退出码 0 + "暂无命中"）。这不是回归而是取舍：谓词语言里没有"窗口"这个
概念，只有两个比较，"倒置"因此无从判定。旧的 `--since 11-15 --until 11-14` 会明确报
"窗口里没有任何时刻"，新写法只会安静地返回空——**空结果看起来太正常了**，
这正是 `_window_bounds` docstring 当年要拦的那种错误。`timeline` 的 `--since/--until`
仍在参数层拦（那条校验没动）。Task 16 的 README"谓词语言"一节应当写明这一点。

**13. Task 13 发现计划给出的 CLI 代码有三处跑不起来（已裁定，实施提交 `178e496`）**：

三处都是"计划原文照抄会坏"，而不是语义取舍：

- **批量改文本在计划里永远改不动**：Step 4 的 where 分支用 `_open_any(args)` 开库
  （`embedding=None`），于是 `update_where → update → _require_embedding` 一律报
  "需要 Embedding 模型"——**即使用户老老实实给了 `--embedding hash`**。计划注意 2 写的
  "这条由 `update_where → update → _require_embedding` 自动兜住"只在"库确实带着模型打开"
  时成立。裁定：批量路径改用 `_open(args)`（**没给 `--embedding` 时它与 `_open_any`
  完全等价**，都是 `embedding=None`，所以"没有模型就必须报错"这条契约一字未改），
  并把"给了模型之后 `--set "text = 'a, b, c'"` 里的逗号必须整体落盘"补成用例。
- **`args.sweep_every` 在 `update` 上不存在**：Step 4 的
  `update_where(..., sweep_every=args.sweep_every)` 照抄会 `AttributeError`，而 `main`
  只接 `ValueError/FileNotFoundError/RuntimeError/OSError`——用户看到的是一顿 traceback。
  `--sweep-every` 只挂在 timeline/docs/rebuild/query 上，`p_update` 的参数表里从来没有它
  （单条路径也没传）。裁定：批量路径同样不传，用门面层默认 256。
- **`_literal_value` 把引号里的时间当字符串返回**：计划自己的 docstring 例子
  `--set "source = 'zhihu', timestamp = '2026-06-15'"` 会把 `"2026-06-15"` 丢给
  `update(timestamp=...)`，`_finite` 抛的是英文的 `could not convert string to float`。
  同一份时间写法在 `--where "timestamp >= '2026-06-15'"` 里能用、在 `--set` 里不能用，
  而 CLI 的时间参数（`--timestamp` / `--since` / `--until`）一直是 ISO。裁定：`--set`
  按字段类型取值，`_SETTABLE` 与 `predicate._FIELDS` **同一套口径**（字符串字段必须加引号；
  `timestamp` 走谓词同一个 `parse_timestamp`，裸数字按 epoch 秒）。
  `_literal_value` 因此多一个 `field` 实参。

**推论（对 Tasks 14–16）**：计划凡给出"CLI 主体代码"的地方，都要按**这张参数表实际有什么**
核一遍——`args.X` 在别的子命令上存在，不代表在这里存在（这是第二处，第一处是 Task 12 的
`--where` + `filters` 必炸）。给出的时间写法一律用 ISO 字符串，并保持"`--set` 与谓词共用
同一个时间解析器"。

**另外（Task 13 顺手做的，不在计划原文里）**：

① 二选一落在 `_check_args`（argparse 只能表达"必须有"，表达不了"恰好一个"），坏谓词与坏
`--set` 都在**开库之前**解析（沿用 `_check_query_args` 的约定，新增一条用例钉住"库不存在 +
坏谓词"报的是谓词错）；② 两条路径的字段参数**不许串门**——`--text/--source/--timestamp/
--max-chars` 只属单条路径、`--set` 只属批量路径：串门的那个若被静默忽略，用户看到的是
"退出码 0 + 已更新"而改的根本不是他给的东西，按 Task 12 的裁定拦成参数错误；③ 计划 Step 1
的第 3 条用例（`test_delete_doc_id_keeps_its_contract`）**改造前就是绿的**——它钉的是既有
契约，按教训 9 属于回归网而不是新特性，所以 Step 2 的"Expected: FAIL"对它不成立：实测
**11 红 1 绿**。

**计数与变异（Task 13）**：基线 602 → **614 passed, 1 deselected**（新增 12 条用例，计划预计
607；多出来的 7 条钉的是上面三处裁定与"手打命令行"才会碰到的路径）。变异实测：
`_cmd_delete` 忽略 `--where`（落进 `--doc-id` 路径）→ **2 红**；`_cmd_update` 不给
`update_where` 传 `--set` → **3 红**；`_parse_set` 改用裸 `split(",")` → **2 红**；
去掉"`--where` 必须配 `--set`"的拦截 → **1 红**（只靠 `update_where` 兜底时错误信息里
没有 `--set`，且那时库已经打开了）。`_check_query_args` 的 docstring 里"Task 13 删掉了"
那两条拦截，实际是 Task 12 的缺陷修复 `1aa4081` 删的，已在这条提交里更正。

**14. Task 14 的 Step 3 少算了一个调用点，Step 1 的断言恒真（已裁定，实施提交 `1d38879`）**：

- **`args.since` / `args.until` 有三处读取点，计划只提了一处。** Step 3 只写"把
  `_cmd_timeline` 里所有 `args.since` / `args.until` 改掉"，实际还有 `_check_args` 的
  `elif command == "timeline"` 分支（`_window_bounds(args.since, args.until, …)`，
  管取值格式与窗口先后关系）、以及 `p_timeline` 的 `description`（`timeline --help`
  的第一段，写着"`--since/--until` 是**重叠**语义"）。这两个漏掉都不会有任何提示：
  前者是 `AttributeError`，而 `main` 只接 `ValueError/FileNotFoundError/RuntimeError/OSError`
  ——用户看到的是一顿 traceback；后者更安静，帮助文本会继续把旧名当主名，
  "改名是为了让名字说明语义"这件事只做了一半。**这是教训 1 的第二次现身**
  （同一个参数被几个地方读，就要改几处），所以 Step 4 那句 grep 不是走过场，
  它是这一步唯一的兜底。
- **Step 1 第一条用例里有一句恒真断言**：`assert "重叠" in out or "时间不限" not in out`。
  窗口一给上，`out` 里就是 `时间 [……]`，右半边永远成立；而 CLI 从来不打印"重叠"二字
  （那句话只活在帮助文本里），左半边永远不成立。所以这句在**任何情况下**都不会失败，
  真正钉住"新名字被认"的只有前面的 `code == 0`（argparse 不认新名 → 退出码 2）。
  按教训 4 改成对**取值**的断言：事件条数 + 窗口回显（`时间 [2023-11-14, 2023-11-15]`、
  `显示 0 个 / 共 4 个`），另补"只给日期的上界要覆盖整天"（数据全在 22:13~22:14，
  若 `until_exclusive` 丢了就是 0 个）——这三条合起来才证明得了"窗口真的生效"。
- **`_window_bounds` 的报错文案裁定为"一个字都不动"**：它报的是
  `--since（…）不能晚于 --until（…）`，而 `web.py` 的搜索表单（HTTP 查询串
  `since`/`until`）与 CLI **共用这一个实现**——改成 `--overlap-*` 会让网页上的报错指错路；
  对 CLI 而言旧名仍是别名，所以那句话对新写法同样成立。已加用例钉住"两种写法报同一句话"，
  并把这个理由写进 `_window_bounds` 的 docstring（下一个人会想改它）。
- **`web.py` 无需改动**（计划留了"若引用了旧名"的口子，实测不适用）：`/api/timeline`
  根本不收时间窗（只收 `limit/min_size/status`）；`web.py` 里的 `since`/`until` 是
  `/api/search` 的 HTTP 查询串与搜索表单的输入框名（文档级语义），与 argparse 的 dest
  是两个命名空间，改不到一起。

**计数与变异（Task 14）**：基线 614 → **619 passed, 1 deselected**（新增 5 条用例；
计划只给了 2 条，另 3 条钉的是"旧名是**同一个参数**而不是第二个参数"、"倒置窗口文案不变"、
"帮助文本自己说清语义并列出旧名"）。变异实测：①新名收了值但不生效
（`_window_bounds(None, None)` + `_window_text(None, None)`）→ **3 红**；②去掉旧名别名
（只留新名）→ **5 红**；③`_check_args` 留一处 `args.since` → **11 红** + 手打命令行
直接吐 `AttributeError` 的 traceback。①与②互补（①红的是"窗口没生效"、留下别名测试全绿；
②红的正是那些别名测试），合起来才覆盖了这次改名的两条硬约束。
直接验证：冻结一份改动前的 `cli.py`（`git show HEAD:…` 到临时目录 + `PYTHONPATH`），
新名 / 旧名 / 改动前三次调用在同一个库上的输出**逐行完全相同**（8 行），
倒置窗口的 stderr 也逐字相同。

**15. Task 15（Web `/api/search?where=`）没有发现"照抄会坏"的计划原文，但有三处小校正，
以及一处计划与用户验收条件的口径之争（已裁定，实施提交 `c9ade7e`）**：

- **11b 的推论①②在这条路上被实证**：`where` 与 `min_score` 一起给**能跑通**
  （`db.query` 的互斥判据是 `needs_document_fields(filters)`，只认 sources/time_range），
  所以 Web 侧的互斥检查**必须用同一个判据**，不能照 Step 3 那样看 `params.get("source")
  or params.get("since") or params.get("until")` 的**真值**——后者有两个偏差：①`since=`
  （空串，表单没填）不算给，但 `since=%20`（只有空格）会被当成"给了"，于是报一句"互斥"，
  而 `_time_range_param` 那边认为它没给；②"给没给"的定义从此在 Web 与门面层各有一份。
  改成 `needs_document_fields(filters)` 后，"Web 拦下的"与"门面层会拦下的"逐字是同一个集合。
- **错误文案里的 `--where` 是 CLI 的写法，不该出现在 URL 的报错里**：Step 3 给的是
  `RequestError(f"--where 表达式无法解析：{exc}")`。Web 的参数名是 `where`，改成
  `where 谓词无法解析：…`（解析器那句话连同**列号**原样保留）。
- **"算不算给了"看 strip 后的样子，"列号"必须对着原文**：`where=%20%20` 是"没填"
  （与 `_int_param`/`_sources_param` 同一套约定：空串 = 没传），但传给 `parse` 的必须是
  **原文**——`source = `（尾部有空格）报的是"第 10 列"，strip 之后再解析会变成第 9 列，
  列号就对不上用户写下的那串字符了。
- **口径之争（已裁定）：回显规范化后的谓词，不回显原文。** Step 3 写的是 `to_text()`，
  而用户验收条件说"CLI 回显它的谓词，Web 应当同样透明"，CLI 的 `_cmd_query` 却有一句
  明确的"回显**原文**（不规范化）：用户要对照的是自己写下的那行字"。两者不矛盾——
  CLI 那行是**打给人看**的独立一行，而 Web 的 `filters` 字典本来就是"这次实际按什么筛"
  的口径：旁边的 `sources` 已经是切好的列表、`since`/`until` 已经是 epoch 秒，把 `where`
  换成原文会让同一个字典里出现两种口径（`source = "weibo"` 与 `source = 'weibo'` 看起来
  像两个条件）。裁定：**按计划用 `to_text()`**，并用一条用例钉住规范化形式
  （析取回显 `(source = 'weibo') or (source = 'zhihu')`），将来想改成原文的人必须先改测试。
- **计划只提了 2 条用例，实际新增 9 条**：Step 1 那两条这次**都真的先红**
  （实测验前 9 条新用例全红，Step 2 的"Expected: FAIL"这次是准的）。多出来的 7 条钉的是：
  "谓词真的在筛"（严格少于不过滤时的条数 + 命中集合 + `filtered_out` + 匹配不到的对照）、
  析取、`where × min_score` 两个条件**各去掉一次**结果都变、三种结构化参数各自的互斥 400、
  以及"结构化那三个参数（`source`/`since`/`until`）一字未变地继续生效且 `where: None`"
  ——最后这条是纯回归网：**此前 `test_web.py` 里没有任何一条用例正面验过
  `/api/search` 的 `since`/`until`**（只有一条"坏 since 报 400"），Task 15 动这个函数时
  它是唯一能证明"没顺手改坏表单"的网。
- **计数与变异（Task 15）**：基线 619 → **628 passed, 1 deselected**（新增 9 条）。
  实测变异：①`db.query(where=None)`（解析照做、判定不生效）→ **4 红**（三条"筛得对"的
  加一条 `where × min_score`），而三条互斥用例与坏谓词用例照旧全绿——这正说明
  "拒绝类断言"与"生效类断言"必须都有；②去掉 Web 层的互斥拦截、让 `db.py` 兜底 →
  **3 红**（仍是 400，但文案不含"互斥"，也没点名两种写法），证明那句文案是被钉住的，
  不是恰好由门面层兜出来的。
- **给 Task 16 的提醒**：演示页面（`_PAGE`）**没有**加谓词输入框——计划的文件清单只写了
  `DemoApp.search`，而"Web 用表单、CLI 用手打谓词"这条分工本来就是这个形状（表单与谓词
  二选一时，页面上会需要一个"二选一"的交互，那不在本任务范围）。所以 README 写接口时
  要把 `where` 写清是 **URL 参数**，别写成"页面上有个谓词框"。

**16. Task 16（收尾任务）发现计划里的验收测试**两处断言一恒真、一恒假**（已裁定，实施提交 `dc9fbe9` + `f3fde14`）**：

- **`query --where` 会把谓词原文回显一行，于是"某某值在不在 stdout 里"量到的是回显，不是数据。**
  `_cmd_query` 有一句刻意的设计（Task 12）：`print(f"谓词：{args.where}（按此谓词过滤）")`。
  计划的验收测试因此两头都坏：
  - `assert code == 0 and "weibo_old" in out`（改完之后查）**恒真**——回显行里就有这串字符，
    哪怕 `update` 一条都没改，它也绿；
  - `assert code == 0 and "weibo_old" not in out`（删完之后查）**恒假**——实测的
    `AssertionError` 命中的正是 `谓词：source = 'weibo_old'（按此谓词过滤）` 那一行，
    而结果区明明是"暂无命中"。
  **这条测试照抄跑不到 PASS**（Step 2 的"Expected: PASS"不成立），与 Task 13/14 那两次
  "照抄会坏"是同一类。裁定：四类操作、四个谓词表达式原样保留，断言改成**去掉回显行之后**
  的子串判断 + 条数（`命中：1 条` / `匹配：1 条` / `已更新：1 条` / `已删除：1 条` / `暂无命中`）
  ——教训 4/14 的同一条：**判据要落到会跟着特性一起变的东西上**。
- **变异实测三处（全部变红）**：①`_cmd_delete` 忽略 `--where`（落进 `--doc-id` 路径）→
  红（`code == 1`，"doc_id 必须为 int，收到 None"）；②`_cmd_query` 把 `where=None` 传给
  `db.query` → 红（`命中：3 条` ≠ `命中：1 条`；**这一条同时证明了计划原文的
  `"weibo_old" in out` 抓不住"读路径忽略谓词"**）；③`_cmd_update` 丢掉 `--where`
  （换成 `doc_id < 999`）→ 红（`匹配：3 条`）。
- **Step 4 给的示例与 README 自己的 `data/mydb` 口径打架**：那三条命令都没写 `--embedding`，
  而 README 的 `data/mydb` 是 `import --embedding bge` 建的，`_open` 又规定"传了就必须与
  盘上一致（不传则默认 hash）"——照抄会直接撞上模型不一致。更麻烦的是 bge 权重在本机
  **不可得**（`huggingface.co` 连不上），那样写的例子**没法验证**。裁定：新增的"四类操作"一节
  改成**自足的离线示例**（`data/sample.jsonl` + 默认 hash，三个来源是 `微博`/`新闻`/`论坛`），
  四条命令逐字抄进 `pwsh -File` 跑过（退出码 0，输出见 Task 16 的实施报告）；
  `data/mydb` 那一节仍用 bge，只补一句"离线环境把 bge 换成 hash、data/mydb 换成 hash 建的库即可"。
- **Step 5 的 grep 预期口径偏松**：`--overlap-since/--overlap-until` 里的 `-since` 只有**一个**
  横线，Web 的 `source=`/`since=`/`until=` 连横线都没有，两者**都不匹配**
  `\-\-source\|\-\-since\|\-\-until`，所以改完之后本来就只剩"单条 `update --doc-id … --source`"
  （那条路没动）与新写的别名说明。
- **Step 5 的"全仓库搜一遍"确实捞到两处跑不起来的命令**：`reports/course_report.md` 的复现清单
  与 §8.2 各有一处 `query --source/--since/--until`，已换成**语义等价**的谓词写法
  （`--until 06-18` 是"到 18 号结束"⇒ `timestamp < '2026-06-19'`），并就地注明
  "换的是写法，实测数字一个都没动"（`10 条 / 候选 40 / 被过滤 24` 逐字保留）。
  `reports/p7_delete_verification.md` 那条是单条 `update --doc-id … --source`，仍然有效，未动。
- **计数（Task 16）**：基线 **628** → **629 passed, 1 deselected**（新增 1 条端到端用例；
  Step 6 写的"预计 606"是历史计数，早随 Tasks 12–15 平移）。`src/` **一字未动**——
  验收要的是"临时变异后还原"，已用 `git diff -- src/` 为空 + 文件哈希比对核对。

---

## 文件结构

**新增**

| 文件 | 职责 |
|---|---|
| `src/sentidb/predicate.py` | 谓词语言：词法、递归下降解析、AST、判定函数、时间字面量解析。**自包含**——不 import `query.py`（避免循环依赖） |
| `tests/test_predicate.py` | 谓词语言的单元测试（解析、求值、错误信息） |

**修改**

| 文件 | 改什么 |
|---|---|
| `src/sentidb/query.py` | 抽出 `mask_from_callable` / `pass_candidates_from_callable`（通用核心），新增 `predicate_mask` / `passing_predicate_candidates`；`doc_mask` / `passing_candidates` 改为薄包装 |
| `src/sentidb/db.py` | `query(where=...)`；`_target_ids`；`delete_where` / `update_where`；`delete` / `update` 改走谓词路径 |
| `src/sentidb/cli.py` | `query --where`（移除 `--source/--since/--until`）；`delete --where`；`update --where --set`；`timeline` 参数改名 |
| `src/sentidb/web.py` | `/api/search` 接受 `where` |
| `README.md` | 第一句改造（spec §2.3）、四类操作入口、谓词语法文档 |

---

## Task 1: 时间字面量解析下沉到 `predicate` 模块

**为什么先做这个**：谓词里的 `timestamp >= '2026-06-15'` 需要 ISO 解析，而现有实现是 `cli._iso_seconds`（私有、且 `cli` 是被依赖的上层）。谓词模块不能反过来 import `cli`，所以要把实现移下来，`cli` 改为引用它——**行为不变，名字不变**，所以既有的 CLI 测试应当原样全绿。

**Files:**
- Create: `src/sentidb/predicate.py`
- Modify: `src/sentidb/cli.py:184-204`（删除实现，改为 import 别名）
- Test: `tests/test_predicate.py`

- [ ] **Step 1: 写失败的测试**

创建 `tests/test_predicate.py`：

```python
"""谓词语言：解析、求值、错误信息。"""

from __future__ import annotations

import pytest

from sentidb.predicate import parse_timestamp


def test_parse_timestamp_accepts_date_and_datetime():
    """只给日期表示"那一天零点"；带 Z/偏移的按 UTC 解释。"""
    assert parse_timestamp("2026-06-15") == parse_timestamp("2026-06-15T00:00:00Z")
    assert parse_timestamp("2026-06-15T08:00:00Z") - parse_timestamp("2026-06-15") == 8 * 3600


def test_parse_timestamp_treats_naive_as_utc():
    """不带时区的按 UTC 处理：静默按本地时区解释会让同一个脚本在两台机器上切出不同窗口。"""
    assert parse_timestamp("2026-06-15T00:00:00") == parse_timestamp("2026-06-15T00:00:00Z")


def test_parse_timestamp_rejects_garbage_with_actionable_message():
    with pytest.raises(ValueError, match="无法解析时间"):
        parse_timestamp("六月十五号")
    with pytest.raises(ValueError, match="不能为空"):
        parse_timestamp("   ")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_predicate.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.predicate'`

- [ ] **Step 3: 创建 `predicate.py` 并搬入实现**

创建 `src/sentidb/predicate.py`：

```python
"""谓词语言：把用户写的条件表达式编译成 `(文档, 事件 id) -> bool` 的判定函数。

这个模块存在的理由见设计文档 §5.1：`SELECT` / `DELETE` / `UPDATE` 必须共用**同一套**
谓词与**同一处**判定实现。此前只有读路径有谓词（`QueryFilters`），写路径只有一个
`--doc-id`——"删改落到实处"的技术含义就是把这个缺口补上。

**本模块刻意自包含**：不 import `query.py`（那边的 `QueryFilters` 是被本模块取代的
旧表示），否则两模块互相依赖。`query.py` 反过来 import 本模块。

字段只覆盖**文档字段**（`doc_id` / `source` / `timestamp`）；
事件归属是派生映射、分数要打完分才有，两者都**不是**文档字段，因此留在查询层
各自的参数里（设计文档 §5.1 的两条设计边界）。
"""

from __future__ import annotations

from datetime import datetime, timezone


def parse_timestamp(value: str) -> float:
    """ISO 时间 → epoch 秒；只给日期时表示**那一天**。

    谓词里的时间字面量与 CLI 的 `--where` 都走这里，而不是让用户填 epoch：
    人是按日期想的（"6 月 15 日之后"），要他自己换算成秒，得到的只会是一串用错的魔数。
    带 `Z`/偏移量的按 UTC 解释（与输出用的 `_fmt_time` 同一套），不带时区的**按 UTC
    处理**——静默按本地时区解释会让同一份脚本在两台机器上切出不同的窗口，
    而那种差异没人查得出来。
    """
    text = value.strip()
    if not text:
        raise ValueError("时间不能为空（要清空过滤就别写这个条件）")
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(
            f"无法解析时间：{value!r}（用 ISO 格式，如 2023-11-14 或 2023-11-14T22:13:20Z）"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()
```

- [ ] **Step 4: 把 `cli.py` 的实现换成引用**

在 `src/sentidb/cli.py` 中，**删除** `_iso_seconds` 的整个函数体（第 184-204 行），并在文件顶部的 import 区（`from sentidb.ingest.pulsescope import truncate_text` 附近）加入：

```python
# 时间字面量的解析已下沉到谓词模块（`--where` 也要用它）；这里保留别名，
# 因为 cli 内部与 web.py 都按 `_iso_seconds` 这个名字引用它
from sentidb.predicate import parse_timestamp as _iso_seconds
```

**注意**：`_DAY` 常量仍留在 `cli.py`（`_window_bounds` 的"只给日期就补一天"逻辑用它），不要一起删。

- [ ] **Step 5: 运行测试确认通过（含全部既有测试）**

Run: `python -m pytest -q tests/test_predicate.py && python -m pytest -q`
Expected: 新测试 9 passed；全量 `542 passed, 1 deselected`（533 + 9）

- [ ] **Step 6: 提交**

```bash
git add src/sentidb/predicate.py tests/test_predicate.py src/sentidb/cli.py
git commit -m "refactor(predicate): 时间字面量解析下沉到谓词模块（cli 改引用，行为不变）"
```

---

## Task 2: 谓词 AST —— 字段、字面量与比较运算

**Files:**
- Modify: `src/sentidb/predicate.py`
- Test: `tests/test_predicate.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_predicate.py`：

```python
from sentidb.predicate import parse

DOC = {"doc_id": 7, "text": "四川地震", "source": "weibo",
       "timestamp": 1700000000.0, "metadata": {}}


def test_parse_equality_on_source():
    pred = parse("source = 'weibo'")
    assert pred.evaluate(DOC, None) is True
    assert pred.evaluate(dict(DOC, source="zhihu"), None) is False


def test_parse_accepts_double_equal_and_double_quotes():
    assert parse('source == "weibo"').evaluate(DOC, None) is True


def test_parse_inequality_on_source():
    assert parse("source != 'zhihu'").evaluate(DOC, None) is True
    assert parse("source <> 'weibo'").evaluate(DOC, None) is False


def test_parse_numeric_comparisons_on_doc_id():
    assert parse("doc_id >= 7").evaluate(DOC, None) is True
    assert parse("doc_id > 7").evaluate(DOC, None) is False
    assert parse("doc_id <= 7").evaluate(DOC, None) is True
    assert parse("doc_id < 7").evaluate(DOC, None) is False


def test_parse_timestamp_accepts_iso_string_and_epoch_number():
    """时间字面量两种写法都收：ISO 字符串（人写的）与 epoch 秒（程序拼的）。"""
    iso = parse("timestamp >= '2023-11-14T22:13:20Z'")
    num = parse("timestamp >= 1700000000")
    assert iso.evaluate(DOC, None) is True
    assert num.evaluate(DOC, None) is True
    assert parse("timestamp > 1700000000").evaluate(DOC, None) is False


def test_ts_is_an_alias_of_timestamp():
    assert parse("ts >= 1700000000").evaluate(DOC, None) is True
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_predicate.py -k "equality or inequality or numeric or timestamp_accepts or alias"`
Expected: FAIL — `ImportError: cannot import name 'parse' from 'sentidb.predicate'`

- [ ] **Step 3: 实现词法分析 + 比较节点 + 解析入口**

追加到 `src/sentidb/predicate.py`（在 `parse_timestamp` 之后）：

```python
# ---- 字段表 ----
#
# 只列**文档字段**。表里同时给出取值器与"字面量该是什么类型"，
# 因为把 `source = 123` 或 `doc_id = 'abc'` 当成"永远不命中"是**静默的错误**：
# 用户看到的是空结果，而真正的原因是类型写错了。
_FIELDS: dict[str, tuple] = {
    "doc_id": (lambda doc: int(doc["doc_id"]), "number"),
    "source": (lambda doc: str(doc["source"]), "string"),
    "timestamp": (lambda doc: float(doc["timestamp"]), "time"),
    "ts": (lambda doc: float(doc["timestamp"]), "time"),
}

_COMPARE_OPS = ("==", "!=", "<>", "<=", ">=", "=", "<", ">")


class _Token:
    """一个词法单元：`kind` ∈ {ident, number, string, op, punct, eof}。"""

    __slots__ = ("kind", "value", "pos")

    def __init__(self, kind: str, value, pos: int) -> None:
        self.kind = kind
        self.value = value
        self.pos = pos

    def __repr__(self) -> str:                      # pragma: no cover - 仅调试用
        return f"_Token({self.kind!r}, {self.value!r}, {self.pos})"


def _tokenize(text: str) -> list[_Token]:
    """把表达式切成词法单元。位置信息保留下来，错误信息才能指到出错的那一列。"""
    tokens: list[_Token] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "'\"":
            quote, start = ch, i
            i += 1
            buf: list[str] = []
            while i < n and text[i] != quote:
                buf.append(text[i])
                i += 1
            if i >= n:
                raise ValueError(f"字符串没有闭合的引号（第 {start + 1} 列）")
            i += 1
            tokens.append(_Token("string", "".join(buf), start))
            continue
        if ch.isdigit() or (ch == "-" and i + 1 < n and text[i + 1].isdigit()):
            start = i
            i += 1
            while i < n and (text[i].isdigit() or text[i] == "."):
                i += 1
            raw = text[start:i]
            number = float(raw) if "." in raw else int(raw)
            tokens.append(_Token("number", number, start))
            continue
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (text[i].isalnum() or text[i] == "_"):
                i += 1
            tokens.append(_Token("ident", text[start:i], start))
            continue
        for op in ("<=", ">=", "!=", "<>", "==", "&&", "||"):
            if text.startswith(op, i):
                tokens.append(_Token("op", op, i))
                i += len(op)
                break
        else:
            if ch in "=<>()[],!":
                tokens.append(_Token("op" if ch == "=" else "punct", ch, i))
                i += 1
            else:
                raise ValueError(f"无法识别的字符 {ch!r}（第 {i + 1} 列）")
    tokens.append(_Token("eof", None, n))
    return tokens


def _coerce_literal(field: str, token: _Token):
    """把字面量按字段类型转换；类型不符当场报错（见 `_FIELDS` 的说明）。"""
    kind = _FIELDS[field][1]
    if kind == "number":
        if token.kind != "number":
            raise ValueError(f"{field} 需要数字，收到 {token.value!r}（第 {token.pos + 1} 列）")
        return int(token.value)
    if kind == "string":
        if token.kind != "string":
            raise ValueError(f"{field} 需要字符串（用引号），收到 {token.value!r}（第 {token.pos + 1} 列）")
        return token.value
    # time：字符串按 ISO 解析，数字按 epoch 秒
    if token.kind == "string":
        # 必须**包一层**再抛：`parse_timestamp` 的报错不带字段名与列号，
        # 而同一个函数里其他分支的报错都带（见上面两条）。不包的话
        # `timestamp >= '\u516d\u6708\u5341\u4e94\u53f7'` 会吐出一句与语法风格不一致的信息，
        # 而 Task 4 专门就是统一错误信息的——两条路会打架。
        try:
            return parse_timestamp(token.value)
        except ValueError as exc:
            raise ValueError(
                f"{field} 需要时间（ISO 字符串或 epoch 秒），"
                f"收到 {token.value!r}（第 {token.pos + 1} 列）：{exc}"
            ) from exc
    if token.kind == "number":
        return float(token.value)
    raise ValueError(f"{field} 需要时间（ISO 字符串或 epoch 秒），收到 {token.value!r}（第 {token.pos + 1} 列）")


class _Base:
    """所有谓词节点的公共行为。"""

    def evaluate(self, doc, event_id) -> bool:               # pragma: no cover - 由子类实现
        raise NotImplementedError

    def needs_document_fields(self) -> bool:
        """这个谓词需不需要读文档字段。

        当前语言只覆盖文档字段，所以恒为 `True`；保留它是为了与 `query.py` 的
        `needs_document_fields` 对齐——那边存在"只涉及事件"的谓词，可以不读盘。
        哪天给语言加上非文档字段（如事件 id），这里就要开始返回 False。
        """
        return True

    def to_text(self) -> str:                                # pragma: no cover - 由子类实现
        raise NotImplementedError


class Compare(_Base):
    """`字段 op 字面量`。"""

    __slots__ = ("field", "op", "value")

    def __init__(self, field: str, op: str, value) -> None:
        self.field = field
        self.op = op
        self.value = value

    def evaluate(self, doc, event_id) -> bool:
        left = _FIELDS[self.field][0](doc)
        right = self.value
        op = self.op
        if op in ("=", "=="):
            return left == right
        if op in ("!=", "<>"):
            return left != right
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        if op == ">":
            return left > right
        return left >= right

    def to_text(self) -> str:
        shown = repr(self.value) if isinstance(self.value, str) else self.value
        return f"{self.field} {self.op} {shown}"


def parse(text: str) -> _Base:
    """把表达式文本解析成谓词节点树。语法错误抛 `ValueError`（中文、带列号）。"""
    if not isinstance(text, str):
        raise ValueError(f"谓词必须是字符串，收到 {type(text).__name__}")
    tokens = _tokenize(text)
    node, pos = _parse_or(tokens, 0)
    if tokens[pos].kind != "eof":
        raise ValueError(
            f"表达式在 {tokens[pos].value!r} 之后多了内容（第 {tokens[pos].pos + 1} 列）")
    return node


def _at(tokens: list[_Token], pos: int, kind: str, value) -> bool:
    """当前位置是不是某个确定的记号。

    单独抽出来是为了**避免优先级把戏**：`a.kind == "ident" and a.value == "or" or (b)`
    这种写法正确但难读，而解析器里读错一个括号就是一个隐蔽的语法 bug。
    """
    token = tokens[pos]
    return token.kind == kind and token.value == value


def _parse_or(tokens: list[_Token], pos: int):
    left, pos = _parse_and(tokens, pos)
    while _at(tokens, pos, "ident", "or") or _at(tokens, pos, "op", "||"):
        right, pos = _parse_and(tokens, pos + 1)
        left = Or((left, right))
    return left, pos


def _parse_and(tokens: list[_Token], pos: int):
    left, pos = _parse_not(tokens, pos)
    while _at(tokens, pos, "ident", "and") or _at(tokens, pos, "op", "&&"):
        right, pos = _parse_not(tokens, pos + 1)
        left = And((left, right))
    return left, pos


def _parse_not(tokens: list[_Token], pos: int):
    if _at(tokens, pos, "ident", "not") or _at(tokens, pos, "punct", "!"):
        child, pos = _parse_not(tokens, pos + 1)
        return Not(child), pos
    return _parse_primary(tokens, pos)


def _parse_primary(tokens: list[_Token], pos: int):
    token = tokens[pos]
    if token.kind == "eof":
        # 措辞与 Task 4 的参数化用例一致（那条用例 match="需要一个条件"），
        # 且带上列号——与同函数其他分支的错误风格保持统一
        raise ValueError(
            f"表达式在这里就结束了，后面需要一个条件（第 {token.pos + 1} 列）")
    if _at(tokens, pos, "punct", "("):
        node, pos = _parse_or(tokens, pos + 1)
        if not _at(tokens, pos, "punct", ")"):
            raise ValueError(f"缺少右括号（第 {tokens[pos].pos + 1} 列）")
        return node, pos + 1
    if token.kind != "ident":
        raise ValueError(
            f"这里需要一个条件，收到 {token.value!r}（第 {token.pos + 1} 列）")
    return _parse_predicate(tokens, pos)


def _parse_predicate(tokens: list[_Token], pos: int):
    field_token = tokens[pos]
    field = field_token.value
    if field not in _FIELDS:
        raise ValueError(
            f"未知字段 {field!r}（第 {field_token.pos + 1} 列）；"
            f"可用字段：{', '.join(sorted(_FIELDS))}"
        )
    pos += 1
    token = tokens[pos]
    if _at(tokens, pos, "ident", "in"):
        raise ValueError("in 语法见 Task 3")            # Task 3 会替换掉这一行
    if token.kind in ("op", "punct") and token.value in _COMPARE_OPS:
        pos += 1
        literal_token = tokens[pos]
        if literal_token.kind not in ("string", "number"):
            raise ValueError(
                f"{field} 后面需要一个值，收到 {literal_token.value!r}"
                f"（第 {literal_token.pos + 1} 列）")
        return Compare(field, token.value, _coerce_literal(field, literal_token)), pos + 1
    raise ValueError(
        f"{field} 后面需要比较运算符（{' '.join(_COMPARE_OPS)}），"
        f"收到 {token.value!r}（第 {token.pos + 1} 列）")


class And(_Base):
    __slots__ = ("parts",)

    def __init__(self, parts: tuple) -> None:
        self.parts = tuple(parts)

    def evaluate(self, doc, event_id) -> bool:
        return all(part.evaluate(doc, event_id) for part in self.parts)

    def to_text(self) -> str:
        return " and ".join(f"({p.to_text()})" for p in self.parts)


class Or(_Base):
    __slots__ = ("parts",)

    def __init__(self, parts: tuple) -> None:
        self.parts = tuple(parts)

    def evaluate(self, doc, event_id) -> bool:
        return any(part.evaluate(doc, event_id) for part in self.parts)

    def to_text(self) -> str:
        return " or ".join(f"({p.to_text()})" for p in self.parts)


class Not(_Base):
    __slots__ = ("child",)

    def __init__(self, child) -> None:
        self.child = child

    def evaluate(self, doc, event_id) -> bool:
        return not self.child.evaluate(doc, event_id)

    def to_text(self) -> str:
        return f"not ({self.child.to_text()})"
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_predicate.py`
Expected: PASS（15 passed）

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/predicate.py tests/test_predicate.py
git commit -m "feat(predicate): 谓词语言骨架（词法 + 比较运算 + and/or/not/括号）"
```

---

## Task 3: `IN` 与 `NOT IN`

**Files:**
- Modify: `src/sentidb/predicate.py`（替换 `_parse_predicate` 里 Task 2 留的那行 `raise`）
- Test: `tests/test_predicate.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_predicate.py`：

```python
def test_parse_in_and_not_in():
    pred = parse("source in ['weibo', 'zhihu']")
    assert pred.evaluate(DOC, None) is True
    assert pred.evaluate(dict(DOC, source="bilibili"), None) is False

    neg = parse("source not in ['weibo']")
    assert neg.evaluate(DOC, None) is False
    assert neg.evaluate(dict(DOC, source="zhihu"), None) is True


def test_in_accepts_numbers_for_doc_id():
    pred = parse("doc_id in [7, 8, 9]")
    assert pred.evaluate(DOC, None) is True
    assert parse("doc_id in [1, 2]").evaluate(DOC, None) is False


def test_in_with_empty_list_matches_nothing():
    """空列表是"谁也不匹配"，不是"不过滤"——与 QueryFilters 里空 sources 的语义一致。"""
    assert parse("doc_id in []").evaluate(DOC, None) is False


def test_in_requires_brackets_and_at_least_one_value():
    with pytest.raises(ValueError, match="\\["):
        parse("source in 'weibo'")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_predicate.py -k "in_"`
Expected: FAIL — `ValueError: in 语法见 Task 3`

- [ ] **Step 3: 实现 `InSet` 并在 `_parse_predicate` 里接上**

在 `src/sentidb/predicate.py` 的 `Compare` 类之后加入：

```python
class InSet(_Base):
    """`字段 in [值, ...]` / `字段 not in [值, ...]`。

    空列表是"**谁也不匹配**"，不是"不过滤"——与 `QueryFilters` 里 `sources=()` 的
    语义一致（设计上"显式拒绝"与"不设条件"必须是两件事，否则一个解析结果为空的条件
    会静默放行整个库）。
    """

    __slots__ = ("field", "values", "negated")

    def __init__(self, field: str, values: tuple, negated: bool) -> None:
        self.field = field
        self.values = tuple(values)
        self.negated = negated

    def evaluate(self, doc, event_id) -> bool:
        hit = _FIELDS[self.field][0](doc) in self.values
        return (not hit) if self.negated else hit

    def to_text(self) -> str:
        head = f"{self.field} {'not in' if self.negated else 'in'} ["
        return head + ", ".join(
            repr(v) if isinstance(v, str) else str(v) for v in self.values) + "]"
```

把 `_parse_predicate` 里这一行：

```python
    if token.kind == "ident" and token.value == "in":
        raise ValueError("in 语法见 Task 3")            # Task 3 会替换掉这一行
```

替换为：

```python
    negated = False
    if token.kind == "ident" and token.value == "not" and \
            tokens[pos + 1].kind == "ident" and tokens[pos + 1].value == "in":
        negated, pos = True, pos + 1
        token = tokens[pos]
    if token.kind == "ident" and token.value == "in":
        pos += 1
        if not (tokens[pos].kind == "punct" and tokens[pos].value == "["):
            raise ValueError(
                f"in 后面需要 [ ... ]（第 {tokens[pos].pos + 1} 列）")
        pos += 1
        values = []
        if not (tokens[pos].kind == "punct" and tokens[pos].value == "]"):
            while True:
                values.append(_coerce_literal(field, tokens[pos]))
                pos += 1
                if tokens[pos].kind == "punct" and tokens[pos].value == ",":
                    pos += 1
                    continue
                break
        if not (tokens[pos].kind == "punct" and tokens[pos].value == "]"):
            raise ValueError(f"缺少右方括号（第 {tokens[pos].pos + 1} 列）")
        return InSet(field, tuple(values), negated), pos + 1
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_predicate.py && python -m pytest -q`
Expected: 新测试全过；全量 `552 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/predicate.py tests/test_predicate.py
git commit -m "feat(predicate): 支持 in / not in（空列表 = 谁也不匹配）"
```

---

## Task 4: 解析错误信息与类型校验

**为什么单独一个 Task**：谓词是**用户手写**的字符串，错误信息就是它的用户界面。`query.py` 的现有风格是"错误信息必须指向真正的原因"，这里要对齐。

**Files:**
- Modify: `src/sentidb/predicate.py`
- Test: `tests/test_predicate.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_predicate.py`：

```python
@pytest.mark.parametrize("text, match", [
    ("source =", "需要一个值"),
    ("source", "需要比较运算符"),
    ("= 'weibo'", "需要一个条件"),
    ("source = 123", "需要字符串"),
    ("doc_id = 'abc'", "需要数字"),
    ("nosuchfield = 1", "未知字段"),
    ("source = 'weibo' extra", "多了内容"),
    ("(source = 'weibo'", "缺少右括号"),
    ("source = 'weibo", "没有闭合的引号"),
    ("source ~ 'weibo'", "无法识别的字符"),
    ("source = 'a' and", "需要一个条件"),
])
def test_parse_errors_are_actionable(text, match):
    with pytest.raises(ValueError, match=match):
        parse(text)


def test_unknown_field_error_lists_available_fields():
    with pytest.raises(ValueError, match="doc_id"):
        parse("nosuchfield = 1")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_predicate.py -k actionable`
Expected: `source = 'a' and` 一条 FAIL（eof 分支当时给的措辞是「还缺一个条件」，
与用例期望的「需要一个条件」对不上——这正是本任务要修的其中之一）；
`source =` 已经通过（报的是「需要一个值」）

- [ ] **Step 3: 补上空表达式的错误信息**

本任务有两处改动：
1. `_parse_primary` 的 eof 消息改成 `表达式在这里就结束了，后面需要一个条件（第 N 列）`
   （Task 2 已写进代码块，见上）；
2. `parse()` 的**空表达式**判断——在 `if not isinstance(text, str)` 之后加入：

```python
    if not text.strip():
        raise ValueError("谓词不能为空（要清空条件就别传 --where）")
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_predicate.py && python -m pytest -q`
Expected: 全绿；全量 `566 passed, 1 deselected`（552 + 14）

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/predicate.py tests/test_predicate.py
git commit -m "feat(predicate): 可操作的解析错误信息（带列号、未知字段列出可用值）"
```

---

## Task 5: `query.py` 抽出通用核心（纯重构，零行为变化）

**这一步是"共用同一处实现"的关键落点。** 把 `doc_mask` 与 `passing_candidates` 的**循环体**抽成"接受任意判定函数"的通用函数；既有的两个函数变成薄包装。**行为必须逐字不变**——533 个既有测试是这一步的安全网。

**Files:**
- Modify: `src/sentidb/query.py:160-197`（`doc_mask`）、`src/sentidb/query.py:283-315`（`passing_candidates`）
- Test: 无新测试（既有测试即验证）

- [ ] **Step 1: 先跑一遍基线，记下数字**

Run: `python -m pytest -q`
Expected: `566 passed, 1 deselected`

- [ ] **Step 2: 抽出 `mask_from_callable`**

在 `src/sentidb/query.py` 的 `doc_mask` **之前**插入：

```python
def mask_from_callable(predicate, *, n_docs: int, event_of: Callable[[int], EventId],
                       read_doc: Callable[[int], Doc], needs_doc: bool,
                       live: np.ndarray | None = None) -> np.ndarray:
    """把**任意** `(doc, event_id) -> bool` 判定函数编译成全库布尔掩码。

    `doc_mask` 与谓词语言（`predicates.predicate_mask`）共用这一处循环：
    "哪条文档算命中"只写一遍，是"两种过滤模式结果一致"与"读写谓词一致"的**唯一**保障。
    `needs_doc=False` 时连 `read_doc` 都不调用（谓词只涉及内存中的字段时省掉整库读盘）。
    """
    if not isinstance(n_docs, (int, np.integer)) or isinstance(n_docs, bool) or n_docs < 0:
        raise ValueError(f"n_docs 必须为 ≥0 的整数，收到 {n_docs!r}")
    n = int(n_docs)
    live_array = _live_array(live, n)
    if needs_doc:
        mask = np.fromiter((predicate(read_doc(i), event_of(i)) for i in range(n)),
                           dtype=bool, count=n)
    else:
        mask = np.fromiter((predicate(None, event_of(i)) for i in range(n)),
                           dtype=bool, count=n)
    return mask if live_array is None else mask & live_array
```

- [ ] **Step 3: 让 `doc_mask` 复用它**

把 `doc_mask` 函数体中**从** `if not isinstance(n_docs, ...)` **到** 最后的 `return mask if live_array is None else mask & live_array` 整段（第 177-197 行）替换为：

```python
    if filters.sources is None and filters.time_range is None and event_ids is None:
        # 没有任何文档级谓词：掩码 = 存活掩码（没有墓碑时就是全真）。连 event_of 都不必调
        #
        # 这里的判据是**已解析**的 `event_ids` 而不是 `filters.event_ids`：调用方可能把
        # 一个别名集合解析成空集（事件全被合并走了），那不是"不过滤"而是"谁也不许过"。
        # 看原始字段就会在这条路上放行整个库——正是"按事件过滤静默失效"的样子。
        n = int(n_docs)
        live_array = _live_array(live, n)
        return np.ones(n, dtype=bool) if live_array is None else live_array.copy()

    predicate = compile_doc_predicate(filters, event_ids=event_ids)
    return mask_from_callable(predicate, n_docs=n_docs, event_of=event_of,
                              read_doc=read_doc,
                              needs_doc=needs_document_fields(filters), live=live)
```

**注意：`doc_mask` 顶部那个两行的 `n_docs` 校验必须留着，不要删。**

计划的前一版说"它已搬进 `mask_from_callable`，删掉重复的"——**那是错的**：
`doc_mask` 在"没有任何文档级谓词"时走一条**提前返回**的快路（直接返回存活掩码），
根本不会调到 `mask_from_callable`。删掉之后：

* `doc_mask(QueryFilters(), n_docs=-1, ...)` 会撞上 `np.ones(-1)`，报
  `ValueError: negative dimensions are not allowed` —— 而
  `tests/test_query.py::test_doc_mask_covers_the_whole_doc_id_space` 断言的是
  `match="n_docs"`，于是**既有测试会红**；
* 那条快路还会静默接受 `n_docs=1.5` / `True` / `"3"`。

所以两处校验是**刻意各留一份**（快路绕过共用核心），在 `doc_mask` 里补一句注释说明。
`mask_from_callable` 本身仍是计划给出的原文。

- [ ] **Step 4: 运行测试，确认零行为变化**

Run: `python -m pytest -q`
Expected: `566 passed, 1 deselected`（与 Step 1 完全一致）

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/query.py
git commit -m "refactor(query): 抽出 mask_from_callable（doc_mask 复用，行为不变）"
```

---

## Task 6: `query.py` 抽出 `pass_candidates_from_callable`

**Files:**
- Modify: `src/sentidb/query.py`（`passing_candidates`）
- Test: 既有测试

- [ ] **Step 1: 抄下现状，作为"行为必须不变"的对照**

Run: `python -c "import inspect,sys; sys.path.insert(0,'src'); import sentidb.query as q; print(inspect.getsource(q.passing_candidates))"`

把输出**贴到临时笔记里**（不要留在仓库）。下面 Step 2 的替换必须让新旧实现在**每一行判定**上等价——尤其是：墓碑过滤、`min_score` 下界、以及判定函数第二个实参传的是 `event_of(doc_id)` 而不是 `None`。

- [ ] **Step 2: 抽取通用核心**

把 `passing_candidates` 的函数体（从 `predicate = compile_doc_predicate(...)` 到 `return passed`）替换为对下面这个新函数的调用，并在其**之前**插入新函数：

```python
def pass_candidates_from_callable(hits: list[tuple[int, float]], *, predicate,
                                  needs_doc: bool, min_score: float | None,
                                  read_doc: Callable[[int], Doc],
                                  live: np.ndarray | None = None,
                                  ) -> list[tuple[int, float]]:
    """在候选（已按分数降序）上应用**任意**判定函数与 `min_score`，返回全部通过的候选。

    与 `mask_from_callable` 配对：预过滤走掩码、后过滤走候选，但"什么算命中"由同一个
    判定函数说了算。刻意不截断到 k——调用方要用"通过了多少条"决定要不要扩大候选重试，
    也要用它算 `filtered_out`。
    """
    live_array = _live_array(live, None)
    passed: list[tuple[int, float]] = []
    for doc_id, score in hits:
        if live_array is not None and not _is_live(live_array, doc_id):
            continue
        if min_score is not None and score < float(min_score):
            continue
        if not predicate(read_doc(doc_id) if needs_doc else None, None):
            continue
        passed.append((doc_id, score))
    return passed
```

随后 `passing_candidates` 的主体变为：

```python
    predicate = compile_doc_predicate(filters, event_ids=event_ids)
    return pass_candidates_from_callable(
        hits, predicate=predicate, needs_doc=needs_document_fields(filters),
        min_score=filters.min_score, event_of=event_of, read_doc=read_doc, live=live)
```

**注意（计划里有两处必须同时改，只改一处会 TypeError）**：

1. 新函数 `pass_candidates_from_callable` 的签名要带
   `event_of: Callable[[int], EventId]`——原实现是把 `event_of(doc_id)` 当作判定函数的
   **第二个实参**传进去的（`predicate(doc, event_of(doc_id))`）。第一版草稿把它写成了
   `None`，那会让"按事件过滤"**静默失效**（判定函数收到 `event_id=None`，一律判为不命中）。
2. 上面 `passing_candidates` 的调用点也必须补上 `event_of=event_of`——只改签名不改调用点，
   会直接抛 `TypeError: missing required keyword-only argument`。

两处都改完之后，判定那一行应当是：

```python
        if not predicate(read_doc(doc_id) if needs_doc else None, event_of(doc_id)):
            continue
```

**这条不是纸上谈兵**：实现方验证过这个坑"有牙"——把第二个实参写成 `None` 之后，
`event_ids=frozenset({target})` 的查询返回 `[]`，而正确实现返回 `[0, 1, 2]`
（正好等于 `db.event_documents(target)`）。

- [ ] **Step 3: 运行测试确认通过**

Run: `python -m pytest -q`
Expected: `566 passed, 1 deselected`

- [ ] **Step 4: 提交**

```bash
git add src/sentidb/query.py
git commit -m "refactor(query): 抽出 pass_candidates_from_callable（passing_candidates 复用）"
```

---

## Task 7: `query.py` 暴露谓词语言的入口

**Files:**
- Modify: `src/sentidb/query.py`
- Test: `tests/test_query.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_query.py`：

```python
def test_predicate_mask_matches_doc_mask_for_an_equivalent_condition(db):
    """同一条件，走 QueryFilters 与走谓词语言必须给出**逐位相同**的掩码。

    这是"读写谓词共用同一处实现"的直接检验：两条路若各写一套判定，
    这里就会在某个边界上分开，而那种分开在业务上表现为"查询能看到的，删不掉"。
    """
    from sentidb.predicate import parse
    from sentidb.query import QueryFilters, doc_mask, predicate_mask

    n = db.storage.count()
    live = db._live_mask()
    kwargs = dict(n_docs=n, event_of=db._canonical_event_of,
                  read_doc=db.storage.get_document, live=live)

    by_filters = doc_mask(QueryFilters(sources=("weibo",)), event_ids=None, **kwargs)
    by_predicate = predicate_mask(parse("source = 'weibo'"), **kwargs)
    assert (by_filters == by_predicate).all()


def test_predicate_mask_on_a_disjunction_cannot_be_expressed_by_filters(db):
    """析取（or）表达不了 QueryFilters——谓词语言必须自己算对，而不是偷偷降级。"""
    from sentidb.predicate import parse
    from sentidb.query import predicate_mask

    n = db.storage.count()
    mask = predicate_mask(parse("source = 'weibo' or source = 'zhihu'"),
                          n_docs=n, event_of=db._canonical_event_of,
                          read_doc=db.storage.get_document, live=db._live_mask())
    sources = [db.storage.get_document(i)["source"] for i in range(n)]
    assert mask.tolist() == [s in ("weibo", "zhihu") for s in sources]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_query.py -k predicate_mask`
Expected: FAIL — `ImportError: cannot import name 'predicate_mask'`

- [ ] **Step 3: 实现两个入口**

在 `src/sentidb/query.py` 的 `doc_mask` 之后加入：

```python
def predicate_mask(predicate, *, n_docs: int, event_of: Callable[[int], EventId],
                   read_doc: Callable[[int], Doc],
                   live: np.ndarray | None = None) -> np.ndarray:
    """把谓词语言的节点编译成全库掩码。写操作（delete/update ... WHERE）与查询共用它。"""
    return mask_from_callable(predicate.evaluate, n_docs=n_docs, event_of=event_of,
                              read_doc=read_doc,
                              needs_doc=predicate.needs_document_fields(), live=live)


def passing_predicate_candidates(hits: list[tuple[int, float]], *, predicate,
                                 min_score: float | None,
                                 event_of: Callable[[int], EventId],
                                 read_doc: Callable[[int], Doc],
                                 live: np.ndarray | None = None,
                                 ) -> list[tuple[int, float]]:
    """后过滤路径上的谓词版本，与 `predicate_mask` 共用同一个判定函数。"""
    return pass_candidates_from_callable(
        hits, predicate=predicate.evaluate,
        needs_doc=predicate.needs_document_fields(), min_score=min_score,
        event_of=event_of, read_doc=read_doc, live=live)
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q`
Expected: `574 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/query.py tests/test_query.py
git commit -m "feat(query): predicate_mask / passing_predicate_candidates（与 doc_mask 共用核心）"
```

---

## Task 8: `SentiDB.query(where=...)`

**Files:**
- Modify: `src/sentidb/db.py`（`query` 方法签名与内部分支；`_postfilter` / `_prefilter` 接受谓词）
- Test: `tests/test_query.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_query.py`：

```python
def test_query_accepts_a_where_predicate(db):
    """`where=` 与 `filters=` 是同一个条件的两种写法，结果必须完全一致。"""
    from sentidb.predicate import parse
    from sentidb.query import QueryFilters

    by_filters = db.query("地震", k=3, filters=QueryFilters(sources=("weibo",)))
    by_where = db.query("地震", k=3, where="source = 'weibo'")
    assert [r["doc_id"] for r in by_where["results"]] == \
           [r["doc_id"] for r in by_filters["results"]]


def test_query_where_works_in_both_filter_modes(db):
    """谓词在 pre 与 post 两条路径上都必须成立——这是"共用同一处判定"的意义。"""
    post = db.query("地震", k=3, where="source = 'weibo'", filter_mode="post")
    pre = db.query("地震", k=3, where="source = 'weibo'", filter_mode="pre")
    assert [r["doc_id"] for r in post["results"]] == \
           [r["doc_id"] for r in pre["results"]]


def test_query_rejects_where_together_with_filters(db):
    with pytest.raises(ValueError, match="互斥"):
        db.query("地震", where="source = 'weibo'", filters=QueryFilters())


def test_query_where_with_a_disjunction_is_honoured(db):
    """析取表达式（QueryFilters 表达不了）也必须正确过滤，而不是被静默忽略。"""
    got = db.query("地震", k=10, where="source = 'weibo' or source = 'zhihu'")
    assert {r["source"] for r in got["results"]} <= {"weibo", "zhihu"}
    assert got["results"]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_query.py -k "where"`
Expected: FAIL — `TypeError: query() got an unexpected keyword argument 'where'`

- [ ] **Step 3: 实现**

在 `src/sentidb/db.py` 的 `query` 签名中加入 `where=None`（放在 `filters` 之后）：

```python
    def query(self, text: str | None = None, *, vector=None, k: int = 10,
              where=None, filters: QueryFilters | None = None,
              filter_mode: str = "post", backend: str = "brute",
              oversample: int = 4, nlist: int = 256, nprobe: int = 8) -> dict:
```

在方法体的 `if filters is None:` 一段**之前**插入：

```python
        if where is not None and filters is not None:
            raise ValueError(
                "where 与 filters 互斥：它们是同一个条件的两种写法，"
                "同时给会让『到底按哪个筛』无从判断")
        if isinstance(where, str):
            where = predicate_mod.parse(where)
```

并在文件顶部 import 区加入（`predicate_mod` 是新的一行；两个 `query` 名字要**并进已有的那一条** `from sentidb.query import (...)`，不要新起一行重复导入）：

```python
from sentidb import predicate as predicate_mod
from sentidb.query import (FILTER_MODES, QueryFilters, candidate_schedule, doc_mask,
                           pass_candidates_from_callable, passing_candidates,
                           passing_predicate_candidates, predicate_mask, score_subset)
```

把 `if filter_mode == "pre": ... else: ...` 两处调用改为传"过滤器"对象（一个同时带判定与元信息的轻量封装）：

```python
        if filter_mode == "pre":
            hits, candidates, passed = self._prefilter(
                query_vector, k, filters, event_ids, backend, nlist, nprobe,
                read_doc, self._canonical_event_of, where=where)
        else:
            hits, candidates, passed = self._postfilter(
                query_vector, k, filters, event_ids, backend, oversample, nlist, nprobe,
                read_doc, self._canonical_event_of, where=where)
```

`_prefilter` 内部把建掩码那一处改为：

```python
        if where is not None:
            mask = predicate_mask(where, n_docs=n_docs, event_of=event_of,
                                  read_doc=read_doc, live=live)
        else:
            mask = doc_mask(filters, n_docs=n_docs, event_ids=event_ids,
                            event_of=event_of, read_doc=read_doc, live=live)
```

`_postfilter` 内部把 `passing_candidates(...)` 那一处改为：

```python
            if where is not None:
                passed = passing_predicate_candidates(
                    hits, predicate=where, min_score=filters.min_score,
                    event_of=event_of, read_doc=read_doc, live=live)
            else:
                passed = passing_candidates(hits, filters=filters, event_ids=event_ids,
                                            event_of=event_of, read_doc=read_doc, live=live)
```

两个私有方法的签名末尾都加 `, where=None`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q`
Expected: `581 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/db.py tests/test_query.py
git commit -m "feat(db): query(where=...) 接受谓词语言，与 filters 互斥且共用同一处判定"
```

---

## Task 9: `_target_ids` + `delete_where`

**Files:**
- Modify: `src/sentidb/db.py`
- Test: `tests/test_db.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_db.py`：

```python
def test_delete_where_removes_a_whole_class_of_documents(data_dir, keyword_embedding):
    """本计划的核心能力：按条件删掉"一类"数据，而不是一条一条敲 doc_id。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS)
        db.add("地震B", "zhihu", BASE_TS + 1)
        db.add("球赛A", "weibo", BASE_TS + 2)

        report = db.delete_where("source = 'weibo'")
        assert report == {"matched": 2, "deleted": 2, "already_deleted": 0}
        assert db.stats()["n_docs"] == 1
        assert db.stats()["n_deleted"] == 2
        assert db.search_similar("地震", k=5)          # 知乎那条还在
        assert [r["source"] for r in db.search_similar("地震", k=5)] == ["zhihu"]


def test_delete_where_reports_already_deleted_separately(data_dir, keyword_embedding):
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS)
        db.add("地震B", "weibo", BASE_TS + 1)
        db.delete(0)

        report = db.delete_where("source = 'weibo'")
        assert report == {"matched": 2, "deleted": 1, "already_deleted": 1}


def test_delete_where_is_idempotent_and_resumable(data_dir, keyword_embedding):
    """批量删除必须**幂等**：重跑一次匹配数不变、删除数为 0。

    这条替代了"批量删除是原子的"那个承诺——线 1 不做事务（设计文档 §5.5 把
    WAL 与批量原子排在后面）。可恢复性由"重跑即续跑"提供，这一点必须写清楚、
    也必须有测试钉住，否则崩在中途就真成了"删了一半说不清"。
    """
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        for i, text in enumerate(QUAKE_TEXTS):
            db.add(text, "weibo", BASE_TS + i)

        first = db.delete_where("source = 'weibo'")
        second = db.delete_where("source = 'weibo'")
        assert first["deleted"] == len(QUAKE_TEXTS)
        assert second == {"matched": 0, "deleted": 0, "already_deleted": 0}


def test_delete_where_never_touches_already_deleted_rows(data_dir, keyword_embedding):
    """墓碑行不该出现在"匹配"里：匹配口径是**存活**文档，否则报告数字会骗人。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS)
        db.add("地震B", "weibo", BASE_TS + 1)
        db.delete(0)
        assert db.delete_where("source = 'weibo'")["matched"] == 1


def test_delete_where_rejects_an_empty_match(data_dir, keyword_embedding):
    """一条都没匹配上不是错误（与 SELECT 一致），但要如实报 0。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS)
        assert db.delete_where("source = 'nosuch'") == {
            "matched": 0, "deleted": 0, "already_deleted": 0}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_db.py -k delete_where`
Expected: FAIL — `AttributeError: 'SentiDB' object has no attribute 'delete_where'`

- [ ] **Step 3: 实现**

在 `src/sentidb/db.py` 的 `delete` 方法**之前**加入：

```python
    def _target_ids(self, where) -> list[int]:
        """把谓词编译成"命中的**存活** doc_id 列表"（升序）。

        这是写操作与查询共用的那一处：谓词怎么解析、掩码怎么建、墓碑怎么排除，
        统统在 `query.predicate_mask` 里，本方法只负责"把掩码变成 id 列表"。

        口径是**存活**文档：已删的行不该出现在"匹配"里，否则 `--where` 匹配数与
        实际可删数对不上，用户会以为删漏了。要把已删的也算进来（例如审计），
        传 `live=None` 即可——但本模块没有这样的调用方。
        """
        where = self._as_predicate(where)
        n_docs = self.storage.count()
        mask = predicate_mask(where, n_docs=n_docs,
                              event_of=self._canonical_event_of,
                              read_doc=self.storage.get_document,
                              live=self._live_mask())
        return [int(i) for i in np.flatnonzero(mask)]

    @staticmethod
    def _as_predicate(where):
        """字符串 → 谓词节点；已经是节点就原样返回（供 CLI 与 Python API 共用）。"""
        if isinstance(where, str):
            return predicate_mod.parse(where)
        if not hasattr(where, "evaluate"):
            raise ValueError(
                f"where 需要谓词或表达式字符串，收到 {type(where).__name__}"
                f"（用 `--where \"source = 'weibo'\"` 这种写法）")
        return where

    def delete_where(self, where) -> dict:
        """按条件删除**一类**文档，返回 `{"matched", "deleted", "already_deleted"}`。

        语义与 `delete(doc_id)` 完全一致（只追加墓碑、段文件与 doc_id 不动），
        区别只是"目标"由谓词决定而不是由调用方逐个指定。

        **幂等、可续跑，但不是原子的**：崩在中途会留下"删了一部分"的状态，
        重跑同一条命令即可续上（已删的会落进 `already_deleted` 而不会重复计数）。
        批量原子性要等日志/WAL（设计文档 §5.5），这里如实标注、不假装有。
        """
        targets = self._target_ids(where)
        deleted = 0
        already = 0
        for doc_id in targets:
            if self.delete(doc_id):
                deleted += 1
            else:
                already += 1
        return {"matched": len(targets), "deleted": deleted, "already_deleted": already}
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q`
Expected: `587 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/db.py tests/test_db.py
git commit -m "feat(db): delete_where —— 按谓词删除一类文档（幂等可续跑，非原子）"
```

---

## Task 10: `update_where`

**Files:**
- Modify: `src/sentidb/db.py`
- Test: `tests/test_db.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_db.py`：

```python
def test_update_where_rewrites_a_class_of_documents(data_dir, keyword_embedding):
    """按条件批量改来源/时间——copy-on-write 语义与单条 update 完全一致。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS)
        db.add("地震B", "zhihu", BASE_TS + 1)

        report = db.update_where("source = 'weibo'", source="weibo_old")
        assert report == {"matched": 1, "updated": 1, "new_doc_ids": [2]}

        docs = {d["doc_id"]: d for d in db.storage.iter_documents(include_deleted=False)}
        # **不能断言顺序**：copy-on-write 把新版本追到**最大的 doc_id**，
        # 而 iter_documents 按 doc_id 升序产出，所以被改写的那行永远排在最后。
        # 想得到 ["weibo_old", "zhihu"] 这个顺序，只有"原地改写、复用旧 doc_id"
        # 才可能——而那正是硬约束 1 禁止的。按内容断言，不按顺序。
        assert {d["source"] for d in docs.values()} == {"weibo_old", "zhihu"}
        assert set(docs) == {1, 2}                   # 存活仍是 2 条
        assert docs[1]["source"] == "zhihu" and docs[1]["text"] == "地震B"   # 未命中的那条没被动过
        assert docs[2]["source"] == "weibo_old"
        assert docs[2]["text"] == "地震A"            # 没给的字段沿用旧值
        assert docs[2]["doc_id"] > 0                 # 是新行，不是原地改写
        assert db.stats()["n_deleted"] == 1          # 旧版本被墓碑
        assert db.stats()["n_docs"] == 2             # 存活仍是 2 条


def test_update_where_reuses_the_old_vector_when_text_is_absent(data_dir,
                                                               keyword_embedding):
    """不给 text 就不该加载模型——与单条 update 同一条契约。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add(QUAKE_TEXTS[0], "weibo", BASE_TS)

    with SentiDB(data_dir) as reopened:              # 不传 embedding
        report = reopened.update_where("source = 'weibo'", timestamp=BASE_TS + 9)
        assert report["updated"] == 1
        assert np.array_equal(reopened.storage.get_vector(report["new_doc_ids"][0]),
                              reopened.storage.get_vector(0))


def test_update_where_requires_an_embedding_to_change_text(data_dir, keyword_embedding):
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add(QUAKE_TEXTS[0], "weibo", BASE_TS)

    with SentiDB(data_dir) as reopened:
        with pytest.raises(RuntimeError, match="需要 Embedding 模型"):
            reopened.update_where("source = 'weibo'", text="改写后的文本")


def test_update_where_with_no_fields_is_rejected(data_dir, keyword_embedding):
    """一个字段都不改的话，这条 UPDATE 什么也没做——报错比静默追加一堆新版本好。"""
    with SentiDB(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS)
        with pytest.raises(ValueError, match="至少要给一个要改的字段"):
            db.update_where("source = 'weibo'")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_db.py -k update_where`
Expected: FAIL — `AttributeError: 'SentiDB' object has no attribute 'update_where'`

- [ ] **Step 3: 实现**

在 `src/sentidb/db.py` 的 `update` 方法**之后**加入：

```python
    def update_where(self, where, *, text: str | None = None, source: str | None = None,
                     timestamp: float | None = None, metadata: dict | None = None,
                     sweep_every: int = 256) -> dict:
        """按条件批量更新，返回 `{"matched", "updated", "new_doc_ids"}`。

        语义与 `update(doc_id, ...)` **完全一致**（copy-on-write：追一条新版本 +
        墓碑旧版本），只是目标由谓词决定。逐个调用同一个 `update`，所以
        "没给 text 就复用旧向量、不需要模型"这条契约自动继承下来。

        **至少要给一个要改的字段**：一个字段都不改的话，这条 UPDATE 的净效果是
        "把匹配到的每条文档都复制一份并墓碑原件"——规模翻倍、内容不变，
        而用户以为自己只是执行了一条查询。宁可报错。

        **目标集合在改动前一次性定好**：`update` 会追加新版本（新 doc_id），
        若边扫边改，新追加的行可能被再次匹配到，于是一条文档被无限改写。
        """
        if text is None and source is None and timestamp is None and metadata is None:
            raise ValueError(
                "update_where 至少要给一个要改的字段（text / source / timestamp / metadata）")
        targets = self._target_ids(where)          # 先定目标，再改——见 docstring
        new_ids: list[int] = []
        for doc_id in targets:
            new_ids.append(self.update(doc_id, text=text, source=source,
                                       timestamp=timestamp, metadata=metadata,
                                       sweep_every=sweep_every))
        return {"matched": len(targets), "updated": len(new_ids),
                "new_doc_ids": new_ids}
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q`
Expected: `591 passed, 1 deselected`

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/db.py tests/test_db.py
git commit -m "feat(db): update_where —— 按谓词批量更新（copy-on-write，目标先定后改）"
```

---

## Task 11: `delete(doc_id)` / `update(doc_id)` 改走谓词路径

**为什么**：设计文档 §5.1 的完成判据是"删/改的谓词与查询共用**同一处**实现"。只要 `delete(doc_id)` 还留着一条绕过谓词的直通路径，这条判据就不成立。做法：让 `doc_id` 也变成一个谓词（`doc_id = N`），但**保留越界报错契约**——那是 `delete` 独有的、对"用户点名了一个 id"的校验。

**Files:**
- Modify: `src/sentidb/db.py`（`delete`、`update`）
- Test: `tests/test_db.py`（既有契约测试必须全绿）

- [ ] **Step 1: 写一条把两条路径钉在一起的测试**

> **执行记录（Task 11）**：计划原文的这两条测试**改造前就全绿**，按教训 4 做变异时
> 一条都不会红（"按 id 直通存储层"与"走谓词路径"行为完全等价）。所以实际提交的版本
> 在第一条里加了一个**探针类**（`SentiDB` 子类记录 `delete_where` 的实参），
> 用"单点删除必须真的从 `delete_where` 进去、且谓词是 `doc_id = N`"当判据。
> 仍未新增测试函数，总数保持 593。详见前面第 9 条。

追加到 `tests/test_db.py`：

```python
class _RecordsDeleteWhere(SentiDB):
    """记录 `delete_where` 被谁、用什么谓词调到——钉住 `delete(doc_id)` 走的是谓词路径。

    为什么非要有这么一个探针：改造前后**行为完全等价**（同一套越界 ValueError、同一套
    幂等返回值、同一批被墓碑的行），所以"比较两条路的结果"这种写法在"按 id 直通存储层"
    的实现上照样全绿——而"两条路各写一套"正是本 Task 要消灭的东西。
    于是判据只能落在**接口**上：单点删除有没有真的从 `delete_where` 进去、
    以及它拼出来的谓词是不是 `doc_id = N`（Task 8 的教训 4：问一句"如果这个特性完全
    没实现，这条测试会红吗"——答案是只有探针能红）。
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.where_calls: list[str] = []

    def delete_where(self, where) -> dict:
        self.where_calls.append(where)
        return super().delete_where(where)


def test_delete_by_id_goes_through_the_same_predicate_path(data_dir, keyword_embedding):
    """`delete(doc_id)` 与 `delete_where("doc_id = N")` 必须落到同一处判定。

    这条用"两条路的报告完全一致"来钉住它们没有各写一套：只要 `delete` 还留着
    一条按 id 直通的旁路，两者的匹配口径迟早会在某个边界上分开
    （比如一条已被墓碑的 id：直通路径说"已删"、谓词路径说"不匹配"）。
    """
    with _RecordsDeleteWhere(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS)
        db.add("地震B", "weibo", BASE_TS + 1)

        assert db.delete(0) is True
        assert db.storage.is_deleted(0) is True         # 真的写下了墓碑，不只是报了个 True
        # 单点删除没有旁路：它就是 `delete_where("doc_id = 0")` 这一条谓词
        assert db.where_calls == ["doc_id = 0"]
        assert db.delete_where("doc_id = 0") == {
            "matched": 0, "deleted": 0, "already_deleted": 0}
        assert db.where_calls == ["doc_id = 0", "doc_id = 0"]


def test_delete_by_id_still_rejects_out_of_range(data_dir, keyword_embedding):
    """`--doc-id` 指着不存在的 id 是**数据错误**（退出码 1），不是"匹配 0 条"。

    这条契约必须保住：用户点名了一个 id，系统说"没匹配上"会让他以为 id 是对的、
    只是数据不对；而真正的问题是 id 算错了。

    越界检查因此留在门面层、**不交给谓词**（`doc_id = 5` 本身完全合法，只是没人匹配）：
    探针断言它压根没进 `delete_where`——"交给谓词"的实现只会安静地返回 False。
    """
    with _RecordsDeleteWhere(data_dir, keyword_embedding, create=True) as db:
        db.add("地震A", "weibo", BASE_TS)

        with pytest.raises(ValueError, match="越界"):
            db.delete(5)
        assert db.where_calls == []                     # 越界在进谓词路径之前就被挡下
        assert db.stats()["n_deleted"] == 0             # 坏请求没留下任何墓碑
```

- [ ] **Step 2: 运行测试确认当前行为**

Run: `python -m pytest -q tests/test_db.py -k "by_id"`

> **执行记录**：计划原文这里写"Expected: 第一条 FAIL"，但紧接着的说明又说
> "若测试通过，说明口径已经对了"。**实测两条都通过**（计划原文版两条都绿，
> 加了探针后第一条才红）：`_target_ids` 的口径是存活文档，已删的 doc 0 本来就
> 不会匹配，`matched` 已经是 0。所以这一步在本 Task 里没有"先红"的信号可看——
> 红灯由探针提供（见第 9 条）。

- [ ] **Step 3: 在 `db.py` 里补一个本层的 `_doc_id` 校验**

存储层有一个同名的私有函数 `storage/engine.py::_as_doc_id`，但**不要 import 它**——那是另一个模块的私有实现，而且存储层自己的文档里写明"两层各自挡住非法输入正是这里想要的"。所以在 `src/sentidb/db.py` 的模块级辅助函数区（`_finite` 附近）加入：

```python
def _doc_id(value) -> int:
    """校验 doc_id 是整数并归一成 int（接受 `np.integer`，拒绝 bool/浮点/字符串）。

    规则与存储层的同名函数一致，但**刻意各写一份**：存储层那道防线保证"落盘之前
    不被污染"，这道防线保证"越界检查不会先撞上 TypeError"——`0 <= "abc"` 抛的是
    TypeError，而用户需要看到的是"doc_id 必须是整数"。
    """
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"doc_id 必须为 int，收到 {value!r}（{type(value).__name__}）")
    return int(value)
```

- [ ] **Step 4: 让 `delete` 走谓词路径**

把 `src/sentidb/db.py` 里 `delete` 方法体开头改为：

```python
        doc_id = _doc_id(doc_id)                    # 类型校验先于任何状态判断
        n_docs = self.storage.count()
        if not 0 <= doc_id < n_docs:
            raise ValueError(
                f"doc_id 越界：{doc_id}（当前共 {n_docs} 条，合法范围 [0, {n_docs})）")
        # 走与 `delete_where` **同一处**判定：`doc_id = N` 就是一个谓词。
        # 越界检查留在上面、而不是交给谓词，因为"点名了一个不存在的 id"是数据错误，
        # 而"谓词匹配 0 条"是正常结果——两者必须给出不同的信号。
        return self.delete_where(f"doc_id = {doc_id}")["deleted"] == 1
```

在 `delete` 的 docstring **末尾**补上取舍说明：

> **执行记录（必须与上一步一起做，否则无限递归）**：`delete_where` 原本是
> `for doc_id in targets: if self.delete(doc_id): ...`（Task 9 的写法）。
> 只按上面改 `delete`、不动 `delete_where`，两者就互相调用 → 实测
> **24 failed, 1 error，全是 RecursionError**。实际实现把原 `delete` 的函数体抽成
> `_tombstone(doc_id)`，`delete_where` 的循环改成调它（`already_deleted` 语义不变）。
> 详见前面第 7 条。

```python
        **性能取舍**：这条路径现在要扫全库建一次掩码（原来直接戳墓碑）。换来的是
        "删一条"与"删一类"共用同一处判定；单条删除的绝对耗时仍是毫秒级，
        而这条线的目标场景本来就是批量删除。
        """
```

（实测这句"毫秒级"是诚实的：3000 条文档上量到中位 **7.2 ms**，而旧路径直接戳墓碑是
0.009 ms——慢了约 780 倍，但绝对值确实还在毫秒级。）

- [ ] **Step 5: 让 `update` 的越界检查用上同一个 `_doc_id`**

在 `update` 方法体的 `if self.storage.is_deleted(doc_id):` **之前**插入：

```python
        doc_id = _doc_id(doc_id)
        n_docs = self.storage.count()
        if not 0 <= doc_id < n_docs:
            raise ValueError(
                f"doc_id 越界：{doc_id}（当前共 {n_docs} 条，合法范围 [0, {n_docs})）")
```

（`update` 其余逻辑不变——它本来就是"对确定的一条做 copy-on-write"，与
`update_where` 共用同一个实现，判定已经统一。）

> **执行记录（这一步会让一条既有测试变红，已裁定）**：
> `test_update_on_a_deleted_or_missing_document_raises` 断言 `update(9)` 抛 `KeyError`
> （那时库里有 1 条文档）。加了范围检查后它变成 `ValueError` 越界——**这次错的是断言**，
> 因为行号紧密、不存在"存在但从未写过"的 id，连改 setup 都救不了。
> 已保留该测试要钉的全部事实并补上负数越界 / 类型错误。详见前面第 8 条。
> 顺带：`cli.py` 里两处说明被本 Task 改动作废（`_cmd_delete` 的"存储层抛 ValueError"、
> `_cmd_update` 的"'从未存在'是 KeyError"），已在下一个提交里更正为门面层 + 兜底分支。

- [ ] **Step 6: 运行测试确认全绿**

Run: `python -m pytest -q`
Expected: `593 passed, 1 deselected`

若有既有测试因为 `delete` 现在扫全库而变慢或失败，**先看失败原因再改测试**：契约（越界报错、幂等、报告数字）都不该变。

> **执行记录**：实测唯一的红灯**不是**"变慢"，而是 Step 5 的范围检查让
> `test_update_on_a_deleted_or_missing_document_raises` 的 `KeyError` 期待落空
> （裁定见 Step 5 与第 8 条）。删除本身在 3000 条文档上中位 7.2 ms，
> 没有任何测试因为扫全库而超时或失败。改完那条断言后：`593 passed, 1 deselected`。

- [ ] **Step 7: 提交**

```bash
git add src/sentidb/db.py tests/test_db.py
git commit -m "refactor(db): delete(doc_id) 改走谓词路径（doc_id = N），越界契约保留"
```

---

## Task 12: CLI `query --where`

**Files:**
- Modify: `src/sentidb/cli.py`（`_cmd_query`、`p_query` 参数表、`_check_query_args`）
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_cli.py`：

```python
def test_query_where_replaces_the_old_filter_flags(cli, db_with_data):
    """`--where` 是谓词的唯一入口；旧的 --source/--since/--until 已从 query 移除。

    移除而不是并存，是因为"同一个条件有两种写法"本身就是这次要消灭的东西
    （README 里那句"别把两者当同一个东西"的警告就是它的产物）。
    """
    code, out, err = cli("query", "--data-dir", str(db_with_data), "--query", "地震",
                         "--where", "source = 'weibo'")
    assert code == 0, err
    assert "weibo" in out

    # 旧参数必须被 argparse 拒绝（退出码 2 = 用法错误），而不是被静默忽略
    import pytest as _pytest
    with _pytest.raises(SystemExit):
        main(["query", "--data-dir", str(db_with_data), "--query", "地震",
              "--source", "weibo"])


def test_query_where_reports_a_bad_expression_with_exit_1(cli, db_with_data):
    code, out, err = cli("query", "--data-dir", str(db_with_data), "--query", "地震",
                         "--where", "source = ")
    assert code == 1
    assert "需要一个值" in err and "Traceback" not in err


def test_query_where_disjunction_is_honoured(cli, db_with_data):
    code, out, err = cli("query", "--data-dir", str(db_with_data), "--query", "地震",
                         "--where", "source = 'weibo' or source = 'zhihu'")
    assert code == 0, err
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_cli.py -k query_where`
Expected: FAIL — `--where` 未被识别

- [ ] **Step 3: 改参数表**

在 `src/sentidb/cli.py` 的 `p_query` 定义里：
- **删除** `--source`、`--since`、`--until`、`--min-score` 之外的三个（保留 `--min-score`，它是分数谓词）
- **新增**：

```python
    p_query.add_argument("--where", default=None,
                         help="谓词表达式（文档字段：doc_id / source / timestamp）。"
                              "例：\"source in ['weibo','zhihu'] and timestamp >= '2026-06-15'\"。"
                              "支持 and/or/not、比较运算、in/not in 与括号")
```

- [ ] **Step 4: 改 `_cmd_query`**

**先读现状**：Run: `python -c "import inspect,sys; sys.path.insert(0,'src'); from sentidb.cli import _cmd_query, _check_query_args; print(inspect.getsource(_cmd_query)); print(inspect.getsource(_check_query_args))"`

把构造 `QueryFilters` 的那一段替换为：

```python
    filters = QueryFilters(min_score=args.min_score)
    database, _ = _open(args)
    try:
        result = database.query(args.query, k=args.k, where=args.where, filters=filters,
                                filter_mode=args.filter_mode, backend=args.backend,
                                nlist=args.nlist, nprobe=args.nprobe)
```

并在输出里回显生效的谓词（便于对照）：

```python
    if args.where:
        print(f"谓词：{args.where}")
```

`_check_query_args` 里凡引用 `args.source` / `args.since` / `args.until` 的校验**一并删除**
（参数没了，校验留着会在运行时抛 `AttributeError`）；`--min-score` / `-k` /
`--nlist` / `--nprobe` / `--filter-mode` 的校验保留。

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest -q tests/test_cli.py && python -m pytest -q`
Expected: 全绿

**若既有 CLI 测试因 `--source/--since/--until` 被删而失败**：那些测试是在验证旧接口，应当**改写成 `--where` 形式**（不是删掉）——它们测的是"过滤确实生效"，那件事仍然要测。

- [ ] **Step 6: 提交**

```bash
git add src/sentidb/cli.py tests/test_cli.py
git commit -m "feat(cli): query --where 取代 --source/--since/--until（谓词语言成为唯一过滤入口）"
```

---

## Task 13: CLI `delete --where` / `update --where --set`

**Files:**
- Modify: `src/sentidb/cli.py`（`_cmd_delete`、`_cmd_update`、两个参数表）
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_cli.py`：

```python
def test_delete_where_removes_a_class_and_reports_counts(cli, db_with_data):
    code, out, err = cli("delete", "--data-dir", str(db_with_data),
                         "--where", "source = 'weibo'")
    assert code == 0, err
    assert "匹配" in out and "已删除" in out


def test_delete_requires_exactly_one_of_where_and_doc_id(cli, db_with_data):
    """`--where` 与 `--doc-id` 二选一：两个都给、都不给都是参数错误。"""
    assert cli("delete", "--data-dir", str(db_with_data))[0] == 1
    assert cli("delete", "--data-dir", str(db_with_data),
               "--where", "source = 'weibo'", "--doc-id", "0")[0] == 1


def test_delete_doc_id_keeps_its_contract(cli, db_with_data):
    """单条删除的既有契约（越界=退出码 1、重复删=幂等成功）必须原样保住。"""
    assert cli("delete", "--data-dir", str(db_with_data), "--doc-id", "0")[0] == 0
    assert cli("delete", "--data-dir", str(db_with_data), "--doc-id", "0")[0] == 0
    assert cli("delete", "--data-dir", str(db_with_data), "--doc-id", "999")[0] == 1


def test_update_where_set_changes_fields(cli, db_with_data):
    code, out, err = cli("update", "--data-dir", str(db_with_data),
                         "--where", "source = 'weibo'", "--set", "source = 'weibo_old'")
    assert code == 0, err
    assert "已更新" in out

    code, out, err = cli("query", "--data-dir", str(db_with_data), "--query", "地震",
                         "--where", "source = 'weibo_old'")
    assert code == 0 and "weibo_old" in out


def test_update_set_rejects_unknown_field(cli, db_with_data):
    code, out, err = cli("update", "--data-dir", str(db_with_data),
                         "--where", "source = 'weibo'", "--set", "nosuch = 1")
    assert code == 1
    assert "Traceback" not in err and "nosuch" in err
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_cli.py -k "delete_where or requires_exactly or update_where_set"`
Expected: FAIL — `--where` 未被识别

- [ ] **Step 3: 实现 `--set` 解析**

在 `src/sentidb/cli.py` 的 `_parse_sources` 附近加入：

```python
_SETTABLE = ("text", "source", "timestamp")


def _parse_set(value: str | None) -> dict:
    """把 `--set "source = 'zhihu', timestamp = '2026-06-15'"` 解析成字段字典。

    复用谓词语言的词法（`predicate.parse`）来切分与取值：手写 split(",") 会在
    值里含逗号时静默切错，而"值里含逗号"对文本字段是常态。
    """
    if value is None:
        return {}
    assignments: dict = {}
    for part in _split_assignments(value):
        field, _, literal = part.partition("=")
        field = field.strip()
        if field not in _SETTABLE:
            raise ValueError(
                f"--set 不认识字段 {field!r}；可改的字段：{', '.join(_SETTABLE)}")
        assignments[field] = _literal_value(literal.strip())
    if not assignments:
        raise ValueError("--set 不能是空的赋值列表")
    return assignments


def _split_assignments(text: str) -> list[str]:
    """按**顶层**逗号切分赋值列表：引号内的逗号不切。"""
    parts, buf, quote = [], [], None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            buf.append(ch)
            continue
        if ch == ",":
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    parts.append("".join(buf))
    return [p for p in (part.strip() for part in parts) if p]


def _literal_value(text: str):
    """`'zhihu'` → `zhihu`；`1700000000` → `1700000000.0`（时间）/ `7`（整数）。"""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    try:
        number = float(text)
    except ValueError as exc:
        raise ValueError(
            f"无法解析赋值右侧 {text!r}：字符串要加引号，数字直接写") from exc
    return int(number) if number.is_integer() and "." not in text else number
```

- [ ] **Step 4: 改 `_cmd_delete` 与 `_cmd_update`**

`_cmd_delete`：把 `--doc-id` 从 `required=True` 改为 `default=None`，新增 `--where`；主体改为：

```python
    database = _open_any(args)
    try:
        if args.where is not None:
            report = database.delete_where(args.where)
            print(f"匹配：{report['matched']} 条 | 已删除：{report['deleted']} 条 | "
                  f"此前已删：{report['already_deleted']} 条")
            print("（墓碑只追加、不回收空间；事件树会在下次读到事件时按存活文档重建）")
            stats = database.storage.stats()
        else:
            deleted = database.delete(args.doc_id)
            stats = database.storage.stats()
            print(f"{'已删除' if deleted else '未删除（幂等）'}：doc_id={args.doc_id}")
    finally:
        database.close()
    print(f"库状态：存活 {stats['n_live']} 条 | 墓碑 {stats['n_deleted']} 条")
    return 0
```

`_cmd_update`：同样把 `--doc-id` 改可选、新增 `--where` 与 `--set`，主体改为：

```python
def _cmd_update(args: argparse.Namespace) -> int:
    """更新文档：`--doc-id` 单条 / `--where` 一批；字段由 `--set` 给出。"""
    assignments = _parse_set(args.set)
    if args.where is not None:
        database = _open_any(args)
        try:
            report = database.update_where(
                args.where, text=assignments.get("text"),
                source=assignments.get("source"),
                timestamp=assignments.get("timestamp"),
                sweep_every=args.sweep_every)
            print(f"匹配：{report['matched']} 条 | 已更新：{report['updated']} 条"
                  f"（copy-on-write：每条都追了一个新版本并墓碑了旧版本）")
            print(f"新版本 doc_id：{report['new_doc_ids'][:5]}"
                  + (" …" if len(report['new_doc_ids']) > 5 else ""))
            print("提示：事件树会在下次读到事件时按存活文档重建")
        finally:
            database.close()
        return 0
    # 单条路径保持原样（见 Step 2 之前读到的现状）
    database, _ = _open(args)
    try:
        new_id = database.update(args.doc_id, text=args.text, source=args.source,
                                 timestamp=_iso_seconds(args.timestamp) if args.timestamp else None,
                                 metadata=None, sweep_every=args.sweep_every)
    finally:
        database.close()
    print(f"旧版本已墓碑：doc_id={args.doc_id}")
    print(f"新版本：doc_id={new_id}")
    return 0
```

**注意两处**：
1. `--where` 模式下 `--text` 与 `--set` 里的 `text` 是同一个东西，`_check_args` 必须拦住"两个都给"。`_parse_set` 的字段名已经包含 `text`，所以 `--set "text = '新文本'"` 就够，不必再加 `--text`。
2. `--where` 模式下改文本同样需要 `--embedding`——这条由 `update_where → update → _require_embedding` 自动兜住，CLI 不必重复判断。

`_check_args` 里为新参数补校验：

```python
    elif command == "delete":
        if (args.where is None) == (args.doc_id is None):
            raise ValueError("delete 需要 --where 或 --doc-id **二选一**："
                             "前者删一类，后者删一条")
    elif command == "update":
        if (args.where is None) == (args.doc_id is None):
            raise ValueError("update 需要 --where 或 --doc-id **二选一**")
        if args.where is not None and args.text is not None:
            raise ValueError("给了 --where 时请用 --set 给出要改的字段"
                             "（--text 是单条路径的参数）")
        if args.where is not None and not args.set:
            raise ValueError("给了 --where 就必须给 --set（否则这条 UPDATE 什么也不改）")
```

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest -q tests/test_cli.py && python -m pytest -q`
Expected: 全绿

- [ ] **Step 6: 提交**

```bash
git add src/sentidb/cli.py tests/test_cli.py
git commit -m "feat(cli): delete/update 支持 --where 集合操作与 --set 赋值"
```

---

## Task 14: `timeline` 参数改名（消掉同名不同义）

**Files:**
- Modify: `src/sentidb/cli.py`（`p_timeline`、`_cmd_timeline`）、`src/sentidb/web.py`（若引用了旧名）
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_cli.py`：

```python
def test_timeline_window_flags_state_their_overlap_semantics(cli, db_with_timeline):
    """`timeline` 的时间窗是"事件跨度与窗口重叠"，参数名必须说出来。

    旧的 `--since/--until` 与 `query` 的文档级时间窗同名不同义——README 专门为此
    写过一句警告，那句警告的存在本身就是接口有问题的证据。
    """
    code, out, err = cli("timeline", "--data-dir", str(db_with_timeline),
                         "--overlap-since", "2023-11-14", "--overlap-until", "2023-11-15")
    assert code == 0, err
    # 原计划这里是 `assert "重叠" in out or "时间不限" not in out`——**恒真**：
    # 窗口给上以后 out 里就是 `时间 [……]`，右半边永远成立，而 CLI 从不打印"重叠"
    # 二字（那句话只活在帮助文本里），左半边永远不成立。按教训 4 换成对**取值**
    # 的断言（见下方 #14）。
    assert "显示 4 个 / 共 4 个" in out
    assert "时间 [2023-11-14, 2023-11-15]" in out


def test_timeline_old_flag_names_keep_working_as_aliases(cli, db_with_timeline):
    """旧名保留为别名：既有脚本与报告不必跟着改（改名是为了说清楚，不是为了破坏）。"""
    code, out, err = cli("timeline", "--data-dir", str(db_with_timeline),
                         "--since", "2023-11-14", "--until", "2023-11-15")
    assert code == 0, err
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_cli.py -k timeline_window or timeline_old`
Expected: FAIL — `--overlap-since` 未被识别

- [ ] **Step 3: 实现**

在 `p_timeline` 中把：

```python
    p_timeline.add_argument("--since", default=None, help="窗口下界（ISO，含）")
    p_timeline.add_argument("--until", default=None, ...)
```

改为：

```python
    p_timeline.add_argument("--overlap-since", "--since", dest="overlap_since", default=None,
                            help="窗口下界（ISO，含）。语义是**事件跨度与窗口重叠**："
                                 "事件只要有一段时间落在这个窗口里就会命中，"
                                 "与 query 的文档级时间窗不同")
    p_timeline.add_argument("--overlap-until", "--until", dest="overlap_until", default=None,
                            help="窗口上界（ISO；只给日期表示到那天结束）")
```

并把 `_cmd_timeline` 里所有 `args.since` / `args.until` 改为 `args.overlap_since` / `args.overlap_until`。

**注意（实施时更正）**：读这两个参数的**不止 `_cmd_timeline`**——`_check_args` 的
`elif command == "timeline"` 分支里还有一次 `_window_bounds(args.since, args.until, …)`
（管取值格式与窗口先后关系），`p_timeline` 的 `description` 也点着旧名（它是
`timeline --help` 的第一段）。三处都要改；漏掉 `_check_args` 那一处不会被任何机制
提示，只会漏成 `AttributeError` 的 traceback（`main` 不接这个异常）。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q && grep -rn "args.since\|args.until" src/sentidb/`
Expected: 全绿；grep 无输出（没有残留的旧引用）

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/cli.py tests/test_cli.py
git commit -m "refactor(cli): timeline 时间窗改名 --overlap-since/--overlap-until（旧名保留为别名）"
```

---

## Task 15: Web `/api/search?where=`

**Files:**
- Modify: `src/sentidb/web.py`（`DemoApp.search`）
- Test: `tests/test_web.py`

- [ ] **Step 1: 写失败的测试**

追加到 `tests/test_web.py`（文件里已有 `web` / `web_no_embedding` / `web_with_deletion`
三个 fixture，以及 `_api(base, path, **params)` 与 `_get_json(url) -> (status, dict)`
两个辅助函数——**照它们的既有用法写**）：

```python
def test_api_search_accepts_a_where_predicate(web):
    """CLI 与 Web 是同一个库的两个门，谓词语言必须两边都通。"""
    status, body = _get_json(_api(web, "/api/search", q="地震", k=3,
                                  where="source = 'weibo'"))
    assert status == 200
    assert body["results"]
    assert all(r["source"] == "weibo" for r in body["results"])
    assert body["filters"]["where"] == "source = 'weibo'"


def test_api_search_reports_a_bad_predicate_as_400(web):
    """URL 里的谓词写错了是**请求问题**（400），不是服务端错误（500）。"""
    status, body = _get_json(_api(web, "/api/search", q="地震", where="source = "))
    assert status == 400
    assert "需要一个值" in body["error"]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/test_web.py -k "where_predicate or bad_predicate"`
Expected: FAIL — `where` 被忽略，`body["filters"]` 里没有 `where` 键（第一条）；第二条拿到 200 而不是 400

- [ ] **Step 3: 实现**

在 `DemoApp.search` 里，把构造 `QueryFilters` 与调用 `database.query` 之间插入：

```python
        where = params.get("where")
        if where:
            # 参数来自 URL，语法错误是**请求问题**（400）而不是服务端错误（500）
            try:
                where = predicate_mod.parse(where)
            except ValueError as exc:
                raise RequestError(f"--where 表达式无法解析：{exc}") from exc
        if where is not None and (params.get("source") or params.get("since")
                                  or params.get("until")):
            raise RequestError(
                "where 与 source/since/until 互斥：它们是同一个条件的两种写法")
```

调用改为 `self.database.query(text, k=k, where=where, filters=filters, ...)`，并在返回的 `filters` 字典里加上 `"where": None if where is None else where.to_text()`。

> 注意：Web 的 `source/since/until` 参数**保留**（Web 是演示界面，下拉框/日期框拼谓词反而更麻烦）。这与 CLI 的处理不同是有理由的：CLI 是人手打命令（谓词更省事），Web 是表单（结构化参数更省事）。两者最终都编译到同一处判定——**统一的是判定，不是输入形式**。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/test_web.py && python -m pytest -q`
Expected: 全绿

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/web.py tests/test_web.py
git commit -m "feat(web): /api/search 接受 where 谓词（与结构化参数互斥）"
```

---

## Task 16: README 改造 + 端到端验收

**Files:**
- Modify: `README.md`
- Test: `tests/test_cli.py`（端到端）

- [ ] **Step 1: 写端到端验收测试**

追加到 `tests/test_cli.py`：

```python
def test_crud_four_operations_share_one_predicate_language(cli, tmp_path, dataset):
    """四类操作（增/查/改/删）用**同一套谓词**走完一遍——本计划的验收测试。

    这条测试同时是"切题"的证据：四类操作都有声明式入口，且过滤条件写法一致。
    """
    db = tmp_path / "db"
    assert cli("import", "--data-dir", str(db), "--input", dataset)[0] == 0      # Create
    assert cli("query", "--data-dir", str(db), "--query", "地震",
               "--where", "source = 'weibo'")[0] == 0                            # Read
    assert cli("update", "--data-dir", str(db), "--where", "source = 'weibo'",
               "--set", "source = 'weibo_old'")[0] == 0                          # Update
    code, out, err = cli("query", "--data-dir", str(db), "--query", "地震",
                         "--where", "source = 'weibo_old'")
    assert code == 0 and "weibo_old" in out
    assert cli("delete", "--data-dir", str(db),
               "--where", "source = 'weibo_old'")[0] == 0                        # Delete
    code, out, err = cli("query", "--data-dir", str(db), "--query", "地震",
                         "--where", "source = 'weibo_old'")
    assert code == 0 and "weibo_old" not in out
```

- [ ] **Step 2: 运行验收测试**

Run: `python -m pytest -q tests/test_cli.py -k crud_four`
Expected: PASS。若 FAIL，先修实现，**不要改这条测试的断言**——它测的就是本计划的验收标准。

- [ ] **Step 3: 改造 README 第一句（spec §2.3）**

把 README 第 3-4 行改为：

```markdown
数据库系统课程大作业。一个**面向文本流的向量数据库内核**：自研存储引擎（定长段 +
页式缓冲池 + 墓碑删除 + 崩溃修复）、自研向量索引（IVF-Flat）、声明式混合查询与
代价优化，以及在其上物化的**事件层索引**（CF-Tree）——把流式文本组织成可查询的事件空间。
```

- [ ] **Step 4: 在 README 加"谓词语言"与"四类操作"两节**

在"P4–P7 用法"之后插入：

```markdown
### 四类操作：同一套谓词

增 / 查 / 改 / 删都接受**同一个谓词表达式**（文档字段：`doc_id` / `source` / `timestamp`）：

```powershell
python -m sentidb.cli query  --data-dir data/mydb --query "彩礼" --where "source in ['weibo','zhihu'] and timestamp >= '2026-06-15'"
python -m sentidb.cli update --data-dir data/mydb --where "source = 'xhs'" --set "source = 'xhs_archived'"
python -m sentidb.cli delete --data-dir data/mydb --where "timestamp < '2026-06-01'"
```

语法：比较（`= == != <> < <= > >=`）、集合（`in` / `not in`）、逻辑（`and`/`&&`、
`or`/`||`、`not`）、括号。时间字面量可以写 ISO 字符串（`'2026-06-15'`）或 epoch 秒。

**事件与相似度为什么不在谓词里**：事件归属是"文档 → 事件"的**派生映射**（要解析合并
别名），相似度要打完分才有——两者都不是文档字段，因此留在各自的参数里
（`--event-id` / `--min-score`）。

> **批量删除是幂等、可续跑，但还不是原子的**：崩在中途会留下"删了一部分"的状态，
> 重跑同一条命令即可续上（已删的落进"此前已删"而不重复计数）。批量原子性要等日志/WAL。
```

- [ ] **Step 5: 更新旧示例**

全仓库搜一遍旧写法并改掉：

Run: `grep -rn "\-\-source\|\-\-since\|\-\-until" README.md reports/ scripts/`
Expected: 只剩 `timeline --overlap-since/--overlap-until` 与 Web 表单参数；`query` 的旧写法全部改掉

- [ ] **Step 6: 全量测试 + 提交**

Run: `python -m pytest -q`
Expected: 全绿（预计 `606 passed, 1 deselected`）

```bash
git add README.md tests/test_cli.py
git commit -m "docs+test: README 改造（第一句/四类操作/谓词语言）+ 四类操作端到端验收"
```

---

## 完成标准（对应 spec §5.1 的"怎么算完成"）

- [ ] 四类操作都有声明式入口；删/改能对"一类数据"操作 → Task 9/10/13/16
- [ ] 删/改的谓词与查询共用同一处实现（有测试钉住）→ Task 5/6/7 的抽取 + Task 7 的一致性测试 + Task 11 的路径统一
- [ ] 统一之后不再存在"同名参数不同语义" → Task 12（query 移除旧 flag）+ Task 14（timeline 改名）
- [ ] `python -m pytest -q` 全绿，且既有 533 条测试**一条都没被删**（只允许改写成新写法）
- [ ] README 第一句读起来像数据库系统（spec §0.2 判据 1）

## 已知的取舍（要在报告里如实写）

1. **`delete(doc_id)` 现在会扫全库建掩码**，比直接戳墓碑慢。换来的是一处判定。单条删除的绝对耗时仍在毫秒级，但这是真实的性能取舍。
2. **批量删除非原子**：靠"幂等可续跑"提供可恢复性，不是靠事务。真正的批量原子性排在 spec §5.5（WAL）。
3. **`metadata` 不在 `--set` 里**：JSON 字面量的书写体验差，且它不是 线 1 的目标场景。需要时走 Python API（`db.update(doc_id, metadata={...})`）。
4. **事件与分数不在谓词语言里**：这是设计边界（见"范围与前置"），不是遗漏。
5. **仓库里还有第二个 ISO 解析器，而且裸时间的规则与本模块相反**：
   `ingest/pulsescope.py::_coerce_timestamp` 对**不带时区**的输入按**本地时区**解释
   （`fromisoformat(...).timestamp()`，没有 tzinfo 补齐），而 `predicate.parse_timestamp`
   按 **UTC**。同一台 UTC+8 机器上，`2026-06-15T08:00:00` 两者相差 28800 秒。
   **这是既有行为、不是本次引入的**，而且导出格式带 `Z`，所以实际数据走不到那条分支；
   `_coerce_timestamp` 也不能直接换成本模块（它还要认 epoch 数字/毫秒，且失败返回 `None`
   而不是抛错）。**本计划不动它**——理由：任务 1 的"行为不变"是它可评审的前提，
   顺手改数据摄入路径会让这个提交再也说不清。**要在报告里如实写出这条分歧**，
   或者单开一个任务把 ISO 分支收敃过来（那时才是抽 `sentidb/timeparse.py` 的时机）。
6. **`parse_timestamp` 的空输入提示语变了**（`时间参数不能为空（要清空过滤就别传这个参数）`
   → `时间不能为空（要清空过滤就别写这个条件）`）：这是任务 1 唯一的用户可见行为差异，
   由计划规定（该函数现在同时服务 `--where`，"别传这个参数"不再准确）。
   没有测试依赖旧文案，但严格说"行为不变"这句话对这一个字符串不成立——如实记在这里。
