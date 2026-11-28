# 区页「内容」表：可识别列（子项目 3.5）实施计划

> **执行方式**：**一个 Task 一个提交**；先交本计划与 spec，再动代码。
> 每条判据必须能回答："我把这一行改错，哪条用例会红？"答不上来的标「预期存活（等价变异）」+ 理由。
> **不写 `文件:行`**：定位用函数名 / 常量名 / 语句原文。

**Goal:** `mm-workspace --members` 在既有四列之后补 `作者 / 摘要 / 赞数 / 时间`，区页「内容」列
渲染成 `回答 · 陈默` + 摘要 + `1.2 万赞 · 2024-03-12`；旧四列一个字不改。

**Spec（权威）:** `docs/superpowers/specs/2026-11-06-sentidb-workspace-members-identity.md`
**上位:** `charter` + `DECISIONS.md`（本轮 **D-83**）

---

## 执行基线（开工前逐条确认）

| | |
|---|---|
| 分支 / HEAD | `master` @ **`821d176`**（`git log -1` / `git status --porcelain`） |
| 工作树 | 干净 |
| 测试 | `tests/test_web_ui.py` **159 passed**；本机全量 **3014 collected / 3008 passed / 3 skipped / 3 deselected** |
| 注册表 | **41** 条（24 `mm-*` + 17 doc）——**本轮不加命令**，六处清单不动 |
| `DECISIONS` | 最大号 **D-82** ⇒ 本计划登记 **D-83**（主表 + 分级表**各一次**） |
| 变异守卫 | `scripts/mutation_*.py` = **50**（49 真 + 1 helper `mutation_anchors.py`）⇒ 本计划新增 1 个 ⇒ **51** |
| Python | `C:\Users\23916\AppData\Local\Programs\Python\Python311\python.exe`（PATH 里的 3.14 没有 numpy） |
| 调试库 | `_scratch/dbg/mm` + `_scratch/dbg/app.db`（区 `ws_62134e89`「真实样本」）；截图另起 **8014**，不许碰 8013 |

### 本计划新建 / 修改的文件

| 文件 | 动作 |
|---|---|
| `docs/superpowers/specs/2026-11-06-sentidb-workspace-members-identity.md` | 新建（T-0） |
| `docs/superpowers/plans/2026-11-06-sentidb-workspace-members-identity.md` | 新建（T-0，本文件） |
| `DECISIONS.md` | D-83 两处（T-0） |
| `src/sentidb/cli.py` | `_cmd_mm_workspace` 的 `--members` 分支 + 三个 helper（T-1） |
| `src/sentidb/web_mm.py` | `_members_table` + `_human_votes` + 少量 CSS（T-2） |
| 新增用例模块（T-1 落盘） | 新建：R1–R7（T-1 / T-2） |
| `tests/test_admin_read.py` | A17 的表头断言改成「前四列 + 新列」（T-1） |
| 新增变异脚本（T-3 落盘） | 新建：12 条真变异 + 1 条反向 canary（T-3） |
| `tests/test_mutation_anchors.py` | `MUTATION_SCRIPT_COUNT` **50 → 51**（T-3） |

---

## 实施前实测到的三件事（不要照直觉写）

| # | 直觉 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| ① | 作者 ID 一定是 `user` 主码 | **两套 schema**：装载器/真库的 `answer.author_id` 是 32 位 hex（= `user.src_id`）；默认 schema 的 `author_id` 存的是 `url_token` | `_member_author_map` **两个键都收**（`src_id` 与 `url_token`）；R2 的两条答案分别覆盖 |
| ② | 时间戳按 UTC 显示日期也差不多 | `Asia/Shanghai` 与 UTC 在跨日附近差一天 | 夹具用 `1710200000`（UTC 是 03-11、上海是 03-12），时区错必红 |
| ③ | `_table` 能容纳任意文本 | 单元格里的换行会**把一行拆成两行**，前端按列切时会错位 | 摘要先 `_snippet`（抹平空白）再截断；作者名也抹平空白 |
| ④ | 前端可以显示 `—` 作为空值 | 首页 W23 禁止 `\u2014`，但**区页**没有这条断言；本轮按用户要求在区页用 `—` | 只在 `_members_table` 用 `—`，**不改**首页的 `·` 口径 |

---

## Task 序（依赖；不许自行调整）

| 批 | Task | 内容 | 依赖 |
|---|---|---|---|
| ① | **T-0** | spec + plan + `D-83` 登记，一起提交 | — |
| ② | **T-1** | 后端四列 + R1/R2/R3/R4/R6/R7 判据 + 改 A17 | T-0 |
| ③ | **T-2** | 前端「内容」列 + R5 判据 + CSS | T-1 |
| ④ | **T-3** | 变异脚本 + 计数 50 → 51 + 完整跑一次 + 全量收口 | T-2 |

---

## Task T-0：spec / plan / D-83

**Files:** 两份新文档、`DECISIONS.md`

**步骤**

1. spec：问题（用户看到的四列读数）、契约（八列逐字 + 取值表 + 墓碑/user）、前端渲染规则、
   R1–R7 与恒真四形态、已知边界。
2. plan：本文件。
3. `D-83`：
   - 主表一行：裁定 = `--members` 追加四列 + 区页渲染；依据 = 用户实测"只有 kind+src_id 认不出"；
     落在哪 = `cli._cmd_mm_workspace` / `web_mm._members_table`；supersedes = —；
   - 分级表一行：**二级（用户本 Task 明示要求；已实施）**，理由 = 既有命令的**用户可见输出
     契约**变了（加列；旧列名一个字不改，属向后兼容的扩展）+ 区页呈现方式变化。

**判据**

| 判据 | 红的样子 |
|---|---|
| 两份文档在 `docs/superpowers/{specs,plans}/2026-11-06-sentidb-workspace-members-identity.md` | 放错目录 / 复用别人的文件名 |
| `D-83` 在主表**恰好一次**、分级表**至少一次** | `tests/test_decisions_format.py` 红 |
| `python scripts/check_doc_references.py` 退 0 | 文档引用了不存在的文件 |

---

## Task T-1：后端四列（与行投影同源）

**Files:** `src/sentidb/cli.py`、新增用例模块（T-1 落盘）（新）、
`tests/test_admin_read.py`

**实现（唯一一处取值）**

1. 常量：`_MEMBER_IDENTITY_HEADERS = ["作者", "摘要", "赞数", "时间"]`、
   `_MEMBER_SUMMARY_LIMIT = 40`、`_MEMBER_VOTE_COLUMNS = {"answer": "voteup_count",
   "article": "like_count", "pin": "like_count"}`。
2. `_member_author_map(store)`：`user` 没有活行 ⇒ `{}`（不 `all_rows` 物化空段）；
   每个 `user` 行登记 `src_id → name or url_token`，并 `setdefault(url_token, 同一个值)`。
3. `_member_summary(store, kind, row)`：`_relational_summary_column(store.columns_of(kind))`
   选列（**与 `mm-relational` 同一份**）；值空 ⇒ `—`；否则 `_snippet(value, 40)`。
4. `_member_votes(kind, row)`：按 kind 取列，`_audit_cell(row.get(column))`（`None`/空 ⇒ `—`，
   `0` 保留 `0`）。
5. `_member_date(value)`：空 ⇒ `—`；`_fmt_time(float(value))[:10]`；坏值接住 ⇒ `—`。
6. `--members` 分支：`row = store.get_row(...)` 只取**一次**，既判活行也供四列读值；
   墓碑 ⇒ `["已删除"] * 4`；活行 ⇒ 上面四个 helper。表头 = 旧四列 + 新四列。
   既有 `alive` 与「已删/墓碑」文案**不动**。

**测试**（新增用例模块（T-1 落盘））

夹具：`app.db`（alice=admin）+ `loader.create_multimodel_store` 小库：
- `user` hex A（`name="陈默"`、`url_token="chen-mo"`、`headline="一句话简介"`）；
- `answer 2001`：`author_id=A`、长正文（> 40 字，含 `**重点**`）、`voteup_count=12000`、
  `created_at=1710200000`；
- `answer 2002`：`author_id="chen-mo"`（**token 形态**）、`body_text="<script>alert(1)</script>正文"`、
  `voteup_count=0`；
- `article 3001`：`author_id=A`、`title="一篇文章的标题"`、`like_count=8600`、`created_at=1710200000`；
- `pin 4001`：`author_id=A`、`body_text="一条想法"`、`like_count=0`、`created_at=1710200000`。
- 成员：answer 2001 / 2002、article 3001、pin 4001、user A。

用例：R1（八列逐字）、R2（answer 2001 + article 3001 与 `mm-relational --id` 对拍；
answer 2002 的作者按 `url_token` 解析；时间用上海日期）、R3（删 2001 后四列 `已删除`）、
R4（user 成员 rc=0 + 四列）、R6（长正文摘要 ≤ 41 且 `…` 结尾）、R7（旧四列仍在、名字未改）。

**改既有用例**：`test_admin_read.py::test_a17_members_of_an_empty_workspace_is_zero_not_an_error`
的表头断言从"恰好四列"改成"前四列逐字 + 后四列逐字"（八列整体）。

**判据 / 红的样子**

| 判据 | 改错哪一行会红 |
|---|---|
| R1 | 表头少/多/改名、新列插到前面 |
| R2 | 另写一套摘要选择 / 赞数列写错 / 时区用 UTC / 不截断 / 只认 src_id |
| R3 | 墓碑被过滤 / 四列给 `—` / 只改一列 |
| R4 | 对 `user` 取 `author_id` 或 `created_at` 抛异常 |
| R6 | `_snippet` 的 limit 写成 41 / 不截断 |
| R7 | 改了 `kind` / `src_id` / `加入于 at_seq` / `在库里的状态` |

---

## Task T-2：前端「内容」列

**Files:** `src/sentidb/web_mm.py`、新增用例模块（T-1 落盘）（追加 R5）

**实现**

1. `_human_votes(value)`：`—` / 空 / `0` ⇒ `—`；`>= 10000` ⇒ `f"{n/10000:.1f}".rstrip("0").rstrip(".")
   + " 万赞"`；否则 `f"{n} 赞"`。非数字原样。
2. `_members_table` 用列名取 `作者 / 摘要 / 赞数 / 时间`（缺列时退 `—`，旧 CLI 也不崩）。
3. 内容单元格：
   - 首行 `_h(_kind_label(kind)) + " · " + _h(author)`；
   - 摘要非空且不是 `—` 时一行 `_markdown_lite(summary)`（先转义，`**` 变 `<strong>`）；
   - `votes != "—" or date != "—"` 时一行 `votes + (" · " + _h(date) if date != "—" else "")`；
   - 墓碑：首行作者位 `已删除`、摘要位 `已删除`、元信息 `已删除 · 已删除`（共四次）。
4. CSS：`.member-title` / `.member-excerpt` / `.member-meta` 三个类，只用既有 token。
5. 脚注改成「加入（序号）是提交号，不是日期；内容上的日期是创建时间」。

**R5**：用 `WebMM(store, app_db).page("/w/<ws>")` 渲染**不**起 socket；断言：
- 含 `陈默` 与 `&lt;script&gt;`（不含裸 `<script>alert(1)`）；
- 不含 `\b\d{10,}\b`；不含裸 `**`（摘要里的 `**重点**` 变成 `<strong>`）；
- 空摘要成员（article 的 title 不为空，改用一条 `body_text=None` 的成员或 user 无 headline）
  的行里**没有**空的 `member-excerpt` div；
- 墓碑行的内容里 `已删除` 恰好在四个位置（作者/摘要/赞数/时间），整行 `is-tombstone`。

**红的样子**：不转义 / 赞数不人话 / 空摘要也加 div / 墓碑少一个 `已删除` / 用 `_h` 而不是
`_markdown_lite`（裸 `**`）。

---

## Task T-3：变异 + 收口

**Files:** 新增变异脚本（T-3 落盘）（新）、`tests/test_mutation_anchors.py`

12 条真变异 + 1 条反向 canary，逐条点名 T-1/T-2 的用例：

| # | 变异 | 期望杀 |
|---|---|---|
| MI01 | 表头删掉 `作者` | R1 |
| MI02 | 新列插到旧列前面 | R1 |
| MI03 | 墓碑四列写 `—`（不是 `已删除`） | R3 |
| MI04 | 作者取 `url_token`（不优先 `name`） | R2 |
| MI05 | 摘要不截断 | R6 |
| MI06 | 摘要列写死 `excerpt`（answer 的 excerpt 为空） | R2 |
| MI07 | 时间按 UTC 出日期 | R2 |
| MI08 | 作者映射只收 `src_id`、不认 `url_token` | R2（answer 2002） |
| MI09 | `article` 的赞数取 `voteup_count` | R2（article） |
| MI10 | 墓碑成员从表里跳过 | R3 |
| MI11 | 赞数不给原始值（`None`/`0` 都写成 `—`） | R2（pin 0） |
| MI12 | 摘要只改第一段，长正文不截断（用 `str`） | R6 |
| MIR01 | 空变异（只加注释） | 必须存活 |

前端变异 4 条（MF01–MF04）也在同一脚本里：

| # | 变异 | 期望杀 |
|---|---|---|
| MF01 | 赞数不人话化（`"12000 赞"`） | R5 |
| MF02 | `0` 显示 `0 赞` | R5 |
| MF03 | 摘要原样输出（不转义） | R5 |
| MF04 | 空摘要也渲染 `member-excerpt` div | R5 |

> 总条数：**16 条真变异 + 1 条 canary**；若某条实测存活，**补判据**而不是删变异。
> 最终条数以脚本实际为准，报告里写清。

**收口**

1. `MUTATION_SCRIPT_COUNT` **50 → 51**。
2. 干净副本：`git archive HEAD | tarfile 解压` → `git init && git add -A && git commit`（变异脚本的
   脏树闸门要求是仓库）→ 在新脚本上**完整跑一次**；记录语义杀 / 崩杀。
3. `--check` **全部** 51 个脚本。
4. 全量测试；`test_web_ui.py` 单独跑。
5. 真实库 `_scratch/dbg/mm` 上跑 `--members`，取一条真回答的四列值写报告。
6. 起 **8014**（不是 8013），截图区页。

---

## 完成标准

- R1–R7 各一条能红判据；`test_web_ui.py` 159 → 159 + 新增 R5（其他条不修改）；
- 全量 `3014 → 3020 左右`（新增 6 条），无既有用例放宽；
- 新变异脚本完整跑：真变异全杀、canary 存活；
- `--check` 全部脚本退 0；`git status` 干净；注册表 41 / 六处清单不动。
