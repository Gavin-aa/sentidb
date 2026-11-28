# 平台单实体响应 → 行投影（子项目 1.6）

> **执行方式**：本计划由子项目负责人撰写，**一个 Task 一个提交**。
> 每步必须有**能红的行为判据**（charter §9 五原则），不许写成报告句。
> **写完一条判据必须能回答**："我把这一行改错，哪条用例会红？" 答不上来的，标「预期存活（等价变异）」+ 理由。

**Goal:** 让 `mm-corpus-add` / `mm-corpus-update` / `mm-request --approve` 对**真实平台响应**
能成功入库：给 `user` / `question` / `answer` / `article` / `pin` 五个 kind 补上
「平台字段 → 列」的映射，并让 `corpus.parse_raw` 与 `relational.loader` 对同一个实体给出
**逐列相等**的行（**只有一份实现**）。

**Spec（权威）:** `docs/superpowers/specs/2026-11-05-sentidb-single-entity-mapping.md`
**上位:** `docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`（D-76 / D-59 ②）
**前一份计划:** `docs/superpowers/plans/2026-11-05-sentidb-engine-export-commands.md`（子项目 1.5，**已收口**）

> ⚠️ 引用 `DECISIONS.md` 时一律写 **`D-59` / `D-76`** 这种两位形式。
> ⚠️ 本文件**不写 `文件:行`**：本仓的规矩是注释与断言里不钉行号（行号会随下一次改动漂），计划里同理
> ——定位用**函数名 / 常量名 / 语句原文**。
> ⚠️ **不碰** `docs/superpowers/specs/2026-11-05-sentidb-mm-web-console*.md` 与
> `docs/superpowers/specs/2026-11-05-sentidb-crud-interaction.md`（主控正在改）。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `master` @ **`715d74a`**（开工前用 `git log -1` 与 `git status --porcelain` 再确认） |
| 工作树 | 干净 |
| 测试 | `python -m pytest -q -p no:cacheprovider` → **2953 passed / 3 skipped / 1 deselected（2957 collected）**（本机） |
| 注册表 | **39** 条（22 `mm-*` + 17 doc）——**本轮不加命令**，六处清单一个字不动 |
| `DECISIONS` | 最大号 **`D-75`** ⇒ 本轮登记 **`D-76`**（主表 + 分级表**各一次**） |
| 变异守卫 | `scripts/mutation_*.py` 实测 **48** = **47 个真变异脚本 + 1 个 helper**（`mutation_anchors.py`）；`MUTATION_SCRIPT_COUNT = 48`。本计划新增 **1 个** ⇒ **49** |
| `src/` 铁律 | 不许出现 `MUT`、不许 import `scripts/`；`print` 只在 CLI 模块；不留临时文件 |
| **`data/` 在 `.gitignore` 里** | 71812 个录制文件**不入库** ⇒ 干净 `git archive` 副本里没有它们。所以真实夹具必须**逐字节复制进** `tests/fixtures/zhihu/`（T-1 做），全量扫查用例在录制裁缺时 **skip**（理由写清） |
| **本机 `data/app.db` 是个目录** | 别假设默认路径可用；判据一律自造临时 `app.db` |

### 本计划新建的文件

| 文件 | 载体 |
|---|---|
| `tests/fixtures/zhihu/*.json`（6 个，约 7.5 KB） | **真实录制字节**（4 个逐字节复制、2 个从真实分页响应里摘出的实体对象），spec §7.1 有逐条出处 |
| tests/test_row_projection.py（新） | M1–M6 的**行为判据**（loader 半边 + corpus 半边 + 对拍 + 全量扫查） |
| scripts/mutation_line6_projection.py（新，T-4 落地） | **10 条真变异 + 1 条反向 canary**（`MP01`–`MP10` + `MPR01`） |
| `docs/superpowers/specs/2026-11-05-sentidb-single-entity-mapping.md` | 本轮 spec（**已落盘**） |

---

## ⚠️ 开工前必须知道的七处「交接书没写 / 实测与直觉不同」

**逐条核实过（读源码 + 探针，不是照抄交接书）：**

| # | 直觉 / 交接书的写法 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| **①** | 交接书 M5 写"`author_id` 存的是 `url_token`，不是 hex `id`" | **反了**：`data/relational.db` 的 `answers.author_id` 是 `3616f808…`（= `author.id`）；`url_token` 是另一列（`1348675749`） | 按**装载器 + 真库**（`author_id ← author.id`）。改它 = 改 `relational` 的列语义 + 迁移 12 万行，不是本轮的事。**登记在 spec §8.2 并报告主控**（冲突只记录，不自己改契约） |
| **②** | `question` 也该有一条单实体映射并可用 | `questions/{id}` **实测 403**；`question` 走 `question_answers`（分页）⇒ `mm-corpus-add question` **仍然必然失败** | 映射照写（它由装载器的嵌套对象路径拥有，M2 用它），但**生产不可达**在 spec §5.3/§8 明说；M3 保住"仍然拒绝" |
| **③** | `article` / `pin` 的 `articles/{id}`、`pins/{id}` 有录制可验 | **没有**：爬虫只抓 `members/{token}/articles|pins` 的列表页 | 映射按**列表项**写（100% 带 `author.id`），单实体形状**登记为未验证**（spec §8.3）；M2 两侧都吃列表项 |
| **④** | `comment` 顺手也做掉 | 结构性不可行：`answer_id` **不在响应里**（从文件名取），且端点族是分页的 | **不映射**，理由写进 spec §5.7；`mm-corpus-add comment` 仍被分页闸拒（M3） |
| **⑤** | 真实 payload 只在"抓成功"时出现 | 录制里就有失败：`profile_p0` **614** 个 `{"error": …}`、`answer_detail_p0` **11** 个、`answers_p0` **35** 个 | 加**错误对象闸**（最先判，消息带 `error.code/name/message`）；全量扫查用例断言它们**被拒且拒得像那句话**，不是"格式错误" |
| **⑥** | 既有用例的夹具是"平台形状" | **不是**：`test_corpus_cli.py` 的 `_answer_body` 与 `test_request.py` 的 `_fake_raw` 造的是**列形状**（`author_id=` / `body_text=`）——**上一轮审批测试全绿而真实数据全失败就是这个原因** | 换成**平台形状**构造器（字段集取自真实录制，只覆写取值）。**原意全部保住**（那些用例断的是提交点 / 成员行 / 配额 / 审计）。改动清单见 T-3 |
| **⑦** | `parse_raw` 的"列名直通"可以保留给所有 kind | 保留它 = 留一个"审批测试能过、真实数据不能过"的世界 | 注册 kind **一律走映射**（列形状 payload 会被**明确拒绝**并提示"这看起来是行投影"）；直通只留给**没有映射**的 kind（自定义 schema）。spec §4.4 |

**另有两处范围边界：**

> **不加命令、不改参数表**：六处清单、`without_embedding`、`MM_WITHOUT_CORPUS`、未登录清单一律不动
> （本轮没有新命令）。唯一动到的既有契约是**分页闸的错误文案**（`D-59` → `D-76`），用例同步改。
> **向量投影一个字不改**：`ingest_raw` 的"行 + 向量同一提交点"与"没有文本按裁定①不欠向量"两条保持原样
> ——映射只决定**值**，不决定**投影形状**。

---

## Task 序（依赖见下表；**不许自行调整**）

| 批 | Task | 内容 | 依赖 |
|---|---|---|---|
| ① | **T-0** | spec + plan + 真实夹具 + `D-76` 登记，一起提交（**先于代码**） | — |
| ② | **T-1** | **loader 拥有映射**：`project_user/question/answer/article/pin` + `PLATFORM_FIELDS` / `PLATFORM_IGNORED` / `PLATFORM_KINDS` / `project_payload`；`_mm_*` 改调同一批函数（行为不变）；新用例的 **loader 半边** | T-0 |
| ③ | **T-2** | **`corpus.parse_raw` 接线**：分页闸之后调 `project_payload`；错误对象/身份/类型/未知字段四道闸的错误文案；分页文案改 `D-76`；**M1 / M3 / M4 / M6** 的 CLI 判据 | T-1 |
| ④ | **T-3** | **M2 对拍**（`mm-corpus-add` vs `load_all_multimodel` 逐列相等，4 个 kind 走 CLI + `question` 走 `parse_raw`）+ **全量扫查**所有录制 + 声明诚实性 + **改写受影响的既有用例** | T-2 |
| ⑤ | **T-4** | 收口：scripts/mutation_line6_projection.py（新）+ `MUTATION_SCRIPT_COUNT` **48 → 49** + 完整跑一次变异 + `--check` 全部 49 个 + 全量 + 干净 `git archive` 副本 + 自审 | T-3 |

---

## Task T-0：spec / plan / 真实夹具 / `D-76` 落盘

**Files:** `docs/superpowers/specs/2026-11-05-sentidb-single-entity-mapping.md`（新）、
`docs/superpowers/plans/2026-11-05-sentidb-single-entity-mapping.md`（新）、
`tests/fixtures/zhihu/*.json`（新，6 个）、`DECISIONS.md`

**步骤**

1. spec：问题（实测报错原文）、事实基线（录制族与字段并集）、架构裁定（唯一实现在 loader + 被否掉的三个备选）、
   逐 kind 映射表（列 ← 平台字段 + 取值规则）、忽略清单（逐条，与代码同一份）、三道闸 + 未知字段闸、
   M1–M6、冲突与已知边界（§8 四条）、变异纪律、完成标准。
2. plan：执行基线、七处"实测与直觉不同"、Task 序、每 Task 的步骤 / Files / 判据表 / 变异锚点、完成标准。
3. **真实夹具**：4 个逐字节复制（`profile_p0` / `answer_detail_p0` / `answers_p0` / 一个 `{"error": …}`），
   2 个从真实分页响应摘 `data[0]`（article / pin）。出处写进 spec §7.1 的表格。
4. **`D-76`**：主表 6 格一行、分级表 3 格一行（`test_decisions_format.py` 的两条守卫都在跑）。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| 两份文件都在 `docs/superpowers/{specs,plans}/2026-11-05-sentidb-single-entity-mapping.md` | 放错目录 ⇒ 与既有 6 份的命名约定分叉 |
| plan 里 Task 序、依赖、"一个 Task 一个提交"三句齐 | 缺一句 ⇒ 执行者可以自行调整顺序（本仓反复栽过） |
| `D-76` 在主表**恰好一次**、分级表**至少一次** | 少一处 ⇒ `test_every_decision_is_registered_exactly_once_in_both_tables` 红 |
| `python scripts/check_doc_references.py` 退 0 | 夹具文件没落盘 / 文档引用了不存在的文件 ⇒ 退 1 |
| 6 个夹具的字节数与 spec §7.1 表格**逐条相同** | 复制错文件 / 摘错 `data[i]` ⇒ T-3 的 provenance 用例红（T-0 先自证：`Get-ChildItem` 的 Length） |

---

## Task T-1：映射的唯一实现放进装载器

**为什么先做它**：映射的**既有真值**在 `loader.py`（`html_to_text` / `pin_to_text` / `pick_body` 与三个
`_mm_*` 的取数段）。先把它抽成**逐实体**函数，再让 `parse_raw` 调它——顺序反过来就会先写一份"能用的
映射"、再想办法把它与装载器对齐（那正是交接书说的病）。

**Files:** `src/sentidb/relational/loader.py`、tests/test_row_projection.py（新）

**步骤**

1. **逐实体投影**（都放在 `loader.py`，与 `MM_SCHEMA` 同模块——真值不搬家）：
   - `project_user(payload, *, detail_state=…, depth=…, found_via=None, missing="raise")`；
   - `project_question(payload, *, missing="raise")`；
   - `project_answer(payload, *, list_text=None, missing="raise")`；
   - `project_article(payload, *, owner=None, missing="raise")`；
   - `project_pin(payload, *, owner=None, missing="raise")`。
   每个函数只做三件事：读平台字段 → 按 spec §5 的取值规则算列 → 回一个**只含该 kind 列**的 dict
   （**不含 `src_id`**；缺列显式写 `None`，与装载器今天的行逐列同形）。
   `missing="skip"` 时缺必需字段返回 `None`（装载器的批量策略），`"raise"` 时抛 `ValueError`（单实体策略）
   ——**必需字段清单只有一份**（函数体里那句 `if not …: return _missing(…)`），策略是参数。
2. **平台字段清单**：`PLATFORM_FIELDS: dict[str, frozenset[str]]`（每个 kind **读取**哪些平台字段）
   与 `PLATFORM_IGNORED: dict[str, frozenset[str]]`（逐条忽略清单，分组注释）。两者由 spec §5.8 逐字对应。
3. **`PLATFORM_KINDS`**：`kind → (project 函数, 期望的平台 type)`——`user → people`，其余与自己同名。
   `answer` 的 `project` 是 `functools.partial`/lambda 都不必：`project_answer` 的 `list_text` 默认 `None`。
4. **`project_payload(kind, src_id, payload)`（单实体严格入口）**，四道闸顺序钉死
   （spec §5.9）：① 错误对象（`error` 且无 `id`）⇒ 带 `code/name/message` 的 `ValueError`；
   ② 身份（有 `id`，且 `EntityKey(kind, payload["id"]) == EntityKey(kind, src_id)`）；
   ③ 类型（有 `type` 且 ≠ 期望）⇒ 拒；④ 未知字段（`set(payload) - fields - ignored`）⇒ 逐条列出并说清
   "登记到 `PLATFORM_FIELDS` 或 `PLATFORM_IGNORED`"；**列形状的 payload 另给一句专门的话**
   （"这看起来是一份行投影，而 `<kind>` 有平台映射"）。
   最后调 `PLATFORM_KINDS[kind][0](payload, missing="raise")` 并把 `id` 从行里剔掉（身份由 key 给）。
5. **装载器改调同一批函数**（行为一个字不变）：
   - `_mm_users` 的列表分支 → `project_user(payload, detail_state="list", depth=DEPTH_LIST, missing="skip")`
     只取它今天写的那些列（列表分支**不**写 `follower_count`? ——不，装载器**写**它，照原样）；
     资料分支 → `project_user(payload, missing="skip")` 后**只 update 今天 SET 里那九列**（保留列表投影的
     `answer_count` 等——这是 G6 的教训，`_mm_users` 的 docstring 有）；
   - `_mm_questions_and_answers` → `project_question` + `project_answer(payload, list_text=listing.get(id), missing="skip")`；
   - `_mm_articles` / `_mm_pins` → `project_article` / `project_pin`（带 `owner=文件名前缀`）。
   ⚠️ 装载器那两处"没有 `id` / 没有 `author` 就 `continue`"的守卫**保留**（它们是批量装载的跳过策略），
   只是**必需字段清单**现在只在 `project_*` 里写着。
6. 新用例（loader 半边）：`html_to_text` / `pin_to_text` / `pick_body` 的既有判据不动；
   新增"`project_*` 的取值规则"（时间 or 0、`favorites` 而非 `likes`、`is_*` 落 `0/1`、`body_text` 走
   纯文本、`missing="skip"` 返回 `None`、`missing="raise"` 抛）与"未知字段/身份/类型/错误对象"四条闸。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| **既有 loader 判据全绿**（`tests/test_relational_loader.py` / `tests/test_migrate.py` / `tests/test_oracle.py` 该跑的跑）：行数、`answers_from_list`、逐行对拍**一个数都不变** | 抽取时把某个 `or 0` / `1 if` 抄成另一档 ⇒ 逐行对拍红；把列表分支的九列写成整行覆盖 ⇒ 80 个用户的四列变 `NULL` ⇒ 行数相同但逐行对拍红 |
| **T1-1**：`project_answer` 的 `body_text` == `pick_body(list_text, html_to_text(content))[0]`；传 `list_text` 更长时取列表版 | 直接 `html_to_text(content)` ⇒ 这条红（也让 `answers_from_list` 变 0 ⇒ 既有判据红） |
| **T1-2**：`project_answer` 的 `author_id` == `payload["author"]["id"]`（hex），**不是** `url_token` | 取 `url_token` ⇒ 红 |
| **T1-3**：`like_count`/`favorite_count` 来自 `reaction.statistics.like_count`/`favorites`（`likes` 不给） | 取 `likes` ⇒ `favorite_count` 变 `None` ⇒ 红 |
| **T1-4**：`missing="skip"` 对"没有 `author`"的 answer 返回 `None`；`missing="raise"` 抛 | 两档写成同一档 ⇒ 一条红 |
| **T1-5**：`project_payload` 的四道闸各一条：错误对象 / 身份不一致 / 类型不符 / 未知字段（消息列出字段名） | 任一处漏判 ⇒ 对应的"被拒"断言红（得到行而不是异常） |
| **T1-6**：`PLATFORM_FIELDS ∪ PLATFORM_IGNORED` 恰好覆盖真实录制的字段并集（`user` 27 / `question` 8 / `answer` 35 / `article` 22 / `pin` 29），且两集合**不相交** | 少登记一个字段 ⇒ 全量扫查在那一条录制上报未知字段 ⇒ 红 |

**变异锚点**：`body_text` 那一行（`pick_body` / `html_to_text`）、`author_id` 那一行、
`like_count`/`favorite_count` 的 `.get("favorites")`、`is_collapsed` 的 `1 if … else 0`、
`PLATFORM_FIELDS["answer"]` 里的 `content`（诚实性/未知字段闸）、身份闸的比较行、
类型闸的比较行、错误对象闸的 `if "error" in payload and "id" not in payload`。

---

## Task T-2：`corpus.parse_raw` 接上映射（真实 payload 能入库）

**Files:** `src/sentidb/corpus.py`、tests/test_row_projection.py、`tests/test_corpus_cli.py`（只改写六处夹具与分页文案断言）

**步骤**

1. **`parse_raw` 的新形状**（顺序钉死，注释写清每一步为什么在这个位置）：
   1. `bytes` 校验 + JSON 解析 + "必须是对象"（**原文不动**）；
   2. **分页闸**（原文不动，只改文案：`D-59 ②` → `D-76`，并说清"分页响应不是单实体；单实体映射有 owner"）；
   3. 有映射的 kind ⇒ `values = loader.project_payload(kind, src_id, payload)`（**`corpus` 里不再有任何字段映射**）；
      没有映射的 kind ⇒ 保留原来的直通（`{str(k): v}` + `src_id` 比对/pop）；
   4. 直通分支的 `src_id` 比对**原文不动**（自定义 schema 的既有语义）。
2. **模块 docstring** 里"平台响应到行投影的字段映射**没有 spec 拥有**（D-59 ②）"那段改成：
   映射**有了 owner**（spec + `loader.project_*`），本模块只做"分页闸 + 调映射"；
   并把"真联网验收能证明什么"那一段的结论更新（**现在**：请求发出去 + 平台响应能被吃下，
   判据是 M1/M2；**仍然不能**证明的是"真实 cookie 下平台返回的形状与录制一致"——那是 §8.3 的边界）。
3. **M1**：committed 真实夹具 + 注入传输层 ⇒ `mm-corpus-add user <hex>` / `answer <id>` 各 **0**，
   `get_row` 读得出、关键列对得上（`url_token`、`body_text` 不含 `<p>`、`author_id` 是 hex、`created_at` == `created_time`）。
4. **M4**：`answer` 缺 `author` ⇒ **1**、消息点名字段、"语料零字节"；缺 `question` ⇒ 行里 `question_id is None`；
   缺 `content` ⇒ `body_text == ""`、`body_html is None`，**且不写向量行**（裁定①，`vector_live_rows()` 里没有它）。
5. **M6**：给 `answer` 喂一个多一个未登记字段的 payload ⇒ **1** + 消息里有那个字段名；
   给 `answer` 喂**列形状** payload ⇒ **1** + 消息说"这看起来是一份行投影"。
6. 改写 `test_the_paginated_endpoint_families_refuse_a_page_as_a_row_projection` 里对 `D-59` 的字面断言。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| **M1**：两条命令 rc=0、行读得出（spec §7 的"M1 红了长什么样"） | 映射没接线 / 拿列名当字段 ⇒ rc=1 |
| **M3**：`question` / `comment` 仍然失败且消息含"分页对象"；`{"data": […]}`（无 `paging`）在**未注册的 kind** 上仍按行投影处理 | 谁把闸挪到映射之后、或对注册 kind 保留直通 ⇒ 这条红 |
| **M4**：三条（缺 `author` 拒 / 缺 `question` 默认 / 缺 `content` 默认且不写向量） | 静默写 `author_id=None` ⇒ 红；缺 `content` 报错 ⇒ 红 |
| **M6**：未知字段 ⇒ 1 + 名字；列形状 ⇒ 1 + "行投影"那句话 | 静默丢弃 ⇒ 0 ⇒ 红 |
| **M1'**：失败的两种（错误对象夹具 / 身份不一致）都是 **1**、消息各自说清，且语料零字节 | 把错误对象报成"不是 UTF-8 JSON" ⇒ 红 |

**变异锚点**：`parse_raw` 里"有映射就调 `project_payload`"那一句（改成无脑直通）、
分页闸（既有 M09 继续锚它）、未知字段闸、错误对象闸、`body_text`/`author_id`（与 T-1 共用锚点）。

---

## Task T-3：M2 对拍 + 全量扫查 + 既有夹具改写

**为什么 M2 是本轮最重要的一条**：它是"不许有第二份映射"的**可判定表述**——同一个实体，
两条路必须给出逐列相同的行。它也是唯一能同时抓住"时间单位 / `or 0` / `1 if` / `favorites` /
`pick_body`"这五类漂移的判据（单一侧的用例抓不全）。

**Files:** tests/test_row_projection.py、`tests/test_corpus_cli.py`、`tests/test_request.py`、`tests/conftest.py`

**步骤**

1. **M2（4 个 kind 走 CLI）**：
   - 夹具：`tests/fixtures/zhihu/` 的 answer / user / article / pin 四个真实对象；
   - 一侧：`mm-corpus-add <kind> <id>`（注入传输层返回夹具字节）⇒ `get_row`；
   - 另一侧：把**同一份字节**放进临时 raw 目录（文件名 `<id>__answer_detail_p0.json` 等）⇒
     `loader.load_all_multimodel(同一个 embedding 的 store)` ⇒ `get_row`；
   - 断言：两个 dict **相等**（`left == right`）——逐列相等就是字面意思。
2. **M2（`question` 走 `parse_raw`）**：夹具 answer 里的嵌套 `question` 对象 ⇒
   `corpus.parse_raw("question", qid, json.dumps(question))` 与装载器装同一份 answer_detail 得到的
   `question` 行**相等**（生产不可达，见 spec §5.3，所以只能在函数层比）。
3. **全量扫查**（`data/crawl/raw/` 在时跑，不在时 `pytest.skip` 并写清理由）：
   33425 个 `profile_p0` + 8421 个 `answer_detail_p0` + `answers_p0` / `articles_p0` / `pins_p0` 的每个实体对象：
   - 有效 payload ⇒ **全部投影成功**（任何一条抛 ⇒ 红，消息带文件名）；
   - `{"error": …}` 的 ⇒ **全部被错误对象闸拒**（且消息含 `code`）；
   - **声明诚实性**：按每个**不同键集**抽样，用"只含 `PLATFORM_FIELDS` 声明字段"的子集 payload 投影一次，
     结果必须与全 payload 相同（证明"声明的读取字段 ⊇ 实际读的字段"）。
4. **既有夹具改写**（spec §8.5 的清单，原意逐条保住）：
   - `tests/conftest.py` 加 `answer_detail_payload(**overrides)` 与 `user_profile_payload(**overrides)`
     ——**骨架取自真实夹具**（拷一份真 payload 再覆写字段），所以"形状是真实的、取值是可控的"；
   - `test_corpus_cli.py` 的 `_answer_body` / `_fake_raw`（user 那处）→ 用上面两个构造器；
   - `test_request.py` 的 `_fake_raw`（12 处）→ `answer_detail_payload`（同名前缀，diff 最小）；
   - `test_parse_raw_refuses_a_page_only_when_paging_is_present_and_names_the_kind` 的 ①② → 未注册 kind；
   - `test_parse_raw_refuses_a_src_id_that_disagrees_with_the_key` → 平台形状（`id`）。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| **M2**（`answer`）：两边的行**相等**。列清单 = `MM_SCHEMA["answer"]` 的 13 列（含 `src_id`） | 时间单位 / `or 0` / `favorites` / `1 if` / `body_text` 任一处漂 ⇒ 那一列不等（报告里写清是哪一列） |
| **M2**（`user`）：同上 | `depth`/`detail_state` 抄错 ⇒ 红 |
| **M2**（`article` / `pin`）：同上，但**形状 UNVERIFIED**——两侧都吃**列表项**形状（单实体端点没有录制） | `voteup_count` 硬编码（article）、`pin_to_text` 没走（pin）⇒ 红 |
| **M2**（`question`）：`parse_raw` 与装载器的问题行相等（命令不可用，只能在函数层比） | `created` 与 `created_time` 搞混 ⇒ 红 |
| **M2**（`question`）：`parse_raw` 与装载器的 `question` 行相等 | `created` 与 `created_time` 搞混 ⇒ `created_at` 不等 |
| **全量扫查**：有效 payload 0 失败、错误对象全部被拒、诚实性 0 不符 | 忽略清单漏一个字段 ⇒ 文件名+字段名当场打出来 |
| **既有用例**：全绿，且 `answers_from_list == 1` 那个读数不变 | 夹具改写把列表版正文弄丢 ⇒ 那个读数变 0 ⇒ 红（原意保住的证据） |

**变异锚点**：`project_user` 的 `depth`/`detail_state`、`project_article` 的 `voteup_count=None`、
`project_pin` 的 `pin_to_text`、`project_question` 的 `created`（vs `created_time`）、
`created_time` 的 `or 0`、`is_collapsed` 的 `1 if`、`stats.get("favorites")`。

---

## Task T-4：收口

**Files:** scripts/mutation_line6_projection.py（新）、`tests/test_mutation_anchors.py`、tests/test_row_projection.py（如有缺口）

**步骤**

1. **10 条真变异**（`MP01`–`MP10`，锚在 `loader.py` / `corpus.py` 的新代码上）+ **1 条反向 canary**
   （`MPR01`：`loader.py` 里只加一句注释，语义一个字不改）：
   | id | 变异 | 目标判据 |
   |---|---|---|
   | MP01 | `author_id` 取 `url_token` | M5 / M2(answer) |
   | MP02 | `body_text` 取 `body_html` 原样（跳过 `html_to_text`） | M5 / M1 |
   | MP03 | `body_text` 不看 `list_text`（`pick_body` 的那一半被拆掉） | T1-1 + 既有 `answers_from_list == 1` |
   | MP04 | 去掉未知字段闸（未登记字段照收） | M6 |
   | MP05 | `PLATFORM_FIELDS["answer"]` 少登记 `content` | 诚实性 / 全量扫查 |
   | MP06 | 去掉身份闸（不比 `id` 与 key） | M1'（身份不一致那条） |
   | MP07 | 去掉类型闸 | T1-5 / T2 的类型那条 |
   | MP08 | `is_collapsed` 直接返回原始布尔 | M2(answer) |
   | MP09 | `favorite_count` 取 `likes` 而不是 `favorites` | M2(answer 列表版) |
   | MP10 | 去掉错误对象闸 | M1'（错误对象那条） |
2. **`tests/test_mutation_anchors.py`**：`MUTATION_SCRIPT_COUNT` **48 → 49** + 一行历史注释
   （`2026-11-05：子项目 1.6 新增 mutation_line6_projection.py（48 → 49；10 条真变异 + 1 条 canary）`）。
3. **完整跑一次**：

   ```
   python scripts/mutation_line6_projection.py
   ```

   每条记**语义杀 / 崩杀**（看失败消息，
   不只看 `[KILLED]`）。
4. **`--check` 全部 49 个**：`Get-ChildItem scripts/mutation_*.py | % { python $_ --check }` 全 `OK`。
5. **全量**：`python -m pytest -q -p no:cacheprovider`（记四个数）。
6. **干净 `git archive` 副本**：`git archive HEAD | python -c "import tarfile,sys; tarfile.open(fileobj=sys.stdin.buffer).extractall(...)"`
   （**解压用 Python `tarfile`，不许 Windows `bsdtar`**）；副本里 `git init && git add -A && git commit`，
   再跑全量，记「X collected / Y passed / Z skipped / W deselected」（真实录制缺席 ⇒ 两条 skip 增加）。
7. 自审：`src/` 无 `TODO`/`MUT`/临时文件、无 `import scripts/`、`print` 只在 CLI；`git status` 干净。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| `MUTATION_SCRIPT_COUNT` = 49 且 glob 实测 49 | 漏同步 ⇒ `test_there_are_mutation_scripts_to_check` 红 |
| 10 条真变异**全部语义杀**、canary **存活** | 有存活 ⇒ 那条判据不存在（要补判据，不许删变异） |
| `--check` 49 个全 0 | 任一 `BAD` ⇒ 锚点过期/空转 |
| 全量净增 = 新增用例数（不是"至少绿"） | 少绿/多红都要给出名字 |
| 干净副本四个数都写 | 副本里 import 到原仓库 / 夹具没跟着走 ⇒ 数不对 |

---

## 完成标准

1. M1–M6 每条都有**实测读数**。
2. **映射只有一份**：`git grep` 在 `src/` 里找不到第二处"平台字段 → 列"的映射；`corpus.py` 里没有字段名表。
3. 五个 kind 的映射与 spec §5 逐列一致；`PLATFORM_FIELDS ∪ PLATFORM_IGNORED` 覆盖真实字段并集。
4. 全量扫查：`data/crawl/raw/` 在时 0 失败、错误对象全部被拒。
5. 变异：10 条语义杀 + 1 条 canary 存活，每条写清语义杀还是崩杀；`--check` 全部 49 个。
6. 全量 + 干净副本各四个数（collected / passed / skipped / deselected）。
7. `D-76` 主表 + 分级表各一次；`MUTATION_SCRIPT_COUNT` 49。
8. `git status` 干净；不许 `--amend`；`git add` 逐个列文件（不许 `-A`）。
