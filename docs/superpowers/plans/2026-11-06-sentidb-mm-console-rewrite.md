# mm 控制台外壳重写（子项目 3）：三级 IA、当前区、人话、管理台

> **执行方式**：一个 Task 一个提交；每完成一个 Task 用 `send_message` 报一句读数。
> **唯一权威**：`docs/superpowers/specs/2026-11-05-sentidb-mm-web-console-v2-shell.md`（外壳）、
> `docs/superpowers/specs/2026-11-05-sentidb-crud-interaction.md`（增删改查）、
> `docs/superpowers/specs/2026-11-04-sentidb-mm-web-console.md` 的 **§2 / §3 / §4 / §8.1–§8.3 / §11.1**（其余界面节已被前两份取代）。
>
> **写完一条判据必须能回答**：「我把这一行改错，哪条用例会红？」答不上来就重写这条判据。

**Goal:** 把「16 条命令 → 16 个页面」的命令行填空器重写成**三级信息架构**的控制台：未登录只有登录页；登录后是「我的工作区」；进区后当前区是页头常驻的一等公民；管理端是**另一个模式**（待办台 / 审批收件箱 / 收录与删除 / 账号与配额 / 审计）。U1–U52 逐条有可红用例，W1–W14 一条不退化。

**Architecture:** 外壳改为**服务端渲染的分级页面**（登录页 / 我的工作区 / 区页 / 管理模式各一份 HTML），导航按角色生成；页面数据一律经既有的 `_api_*`（最终仍是一次 `cli.main(argv)`，Web 层不算数）。JSON 端点一条不删（W5–W13 的判据面原地保留），新增状态预检 / 版本 / 配置 / 作业四组端点。审批与收录的慢操作进**进程内作业表**，每行自己的进度与终态按 `rid` / 作业 id 持久到页面刷新之后。

**Tech Stack:** Python 标准库（`http.server`、`html.escape`、`threading`）+ 单文件内联 CSS/JS；零依赖不变。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `master` @ **`a4e1a1f`**（`git log -1` 已确认） |
| 工作树 | 干净（`git status --porcelain` 空） |
| 测试 | **3014 collected / 3008 passed / 3 skipped / 3 deselected**（本机，四个数） |
| 注册表 | 41 = 24 `mm-*` + 17 doc |
| DECISIONS | 最大号 `D-78` ⇒ 本轮从 **`D-79`** 起 |
| 变异 | `scripts/mutation_*.py` = **50** = 49 真 + 1 helper；本轮新增 1 个 ⇒ **51** |
| 只改 | `src/sentidb/web_mm.py`、`tests/test_web_ui.py`（+ 新测试文件）；`scripts/mutation_web_console.py` 只**迁移锚点**（`D-82`） |
| 不碰 | 三份 spec、`cli.py` / `loader.py` / `corpus.py` / `appdb.py`、`tests/test_web.py` |

---

## 七处「任务书写法 与 实测不同」（逐条探过源码，不是照抄）

| # | 任务书 / spec 的写法 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| ① | U47「每行可编辑**按人**的每日上限」 | `config` 只有 5 个**全站**键（`quota.cmd.per_day` 等），`quota` 表按人记用量、没有按人阈值；`mm-config` 也只认这 5 个键 | 账号页**顶部一个**「全站每日上限」编辑框（`mm-config --set quota.cmd.per_day`，审计留痕，明写「改一处所有人一起变」）；表格每行**只读**显示今日用量 + 「按这个全站上限今天会不会被拦」（两个数都来自 CLI）。按人阈值登记为后端缺口（`D-80`） |
| ② | U45「被拦 = 今天因配额被拒的次数（来自审计）」 | `require_command_quota` 抛 `UsageError` 时**不写审计**，`audit` 里没有这条 | 第三张卡显式写「暂不显示 · 后端没有记录」，仍可点（去审计页看写类动作），**不编数**（与 U49 同一条纪律，`D-80`） |
| ③ | U47 页底「凭据状态 / 上次成功 / 最近 5 次失败」 | 抓取通道**没有**任何状态命令；失败抓取不写审计（审计只记成功入库） | 「通道凭据状态」写「暂不显示 · 后端没有记录」；「上次成功入库」用 `mm-audit` 里最后一条语料写行（同源）；「最近 5 次失败」用 `mm-request --list` 的 failed 行（同源）并标明来源（`D-80` 列为需要新后端读能力的缺口） |
| ④ | U36「加入于 <日期>」 | `member` 表只有 `(ws_id, kind, src_id, op, at_seq)`，**不记时间**；`--members` 只给 `at_seq` | 关系条显示「加入于 ·（只记序号 at_seq=N）」+ 脚注「后端没记加入时间」；**不把序号换算成日期**（`D-80`） |
| ⑤ | U43/U51「后台队列、每行进度、可取消、刷新仍在」 | 后端是**单次同步调用**（`mm-request --approve` 最长 30 秒），没有 job 机制 | Web 进程内作业表：逐条入队、逐条跑 `cli.main`、逐条落终态；刷新/离开页面仍在；**进程重启即丢**（界面必须写「本实例内有效，重启即丢」）；只有 `queued` 的行渲染「取消」（`D-81`） |
| ⑥ | U30「数据不对？申请重新抓取」 | 没有「重新抓取申请」这种申请类型（`mm-request` 只有 `--mine/--cancel/--list/--approve/--reject`） | 页面上按钮在、文案在，点开是**如实说明**「后端暂未提供该申请类型；请联系管理员在『收录与删除』里重新抓取」，不给假承诺 |
| ⑦ | U19「三种页面骨架」与 U2/U3/U4/U5/U8 都是 DOM 判据 | v1 是客户端渲染的单页 SPA：不执行 JS 就只能扫到一段空壳 | **外壳改服务端渲染**（`D-79`）：登录页 / 列表页 / 详情页 / 表单页 / 管理台是不同 HTML 骨架，判据扫"服务出来的字节"就能红 |

---

## 架构（本计划锁死，实施时照此）

### 页面路由（服务端渲染；`GET`，未知路径 ⇒ JSON 404 保持 W9）

| 路径 | 页面骨架 | 说明 |
|---|---|---|
| `/` | 登录 / 选择 / 空态 | 未登录 ⇒ **只渲染登录页**；有账号无区 ⇒ 两个入口；否则「我的工作区」卡片列表 |
| `/w/<ws>` | 列表 | 区页：页头 `← 所有工作区 ｜ 区名 ｜ 切换`；成员行（含墓碑）+ 行内加入/移出 |
| `/w/<ws>/search` | 表单 + 列表 | 查找：字段式、范围可见且默认当前区 |
| `/w/<ws>/add` | 表单 | 加内容：粘贴/编号 → 预览 → 加入或申请 |
| `/w/<ws>/item/<kind>/<id>` | 详情 | 内容页：关系条（在哪些区 / 第几版 / 加入信息）、无「编辑」 |
| `/w/<ws>/history/<kind>/<id>` | 列表 | 版本清单（不承诺旧正文） |
| `/w/<ws>/members` | 列表 | 成员管理（只读区无写控件） |
| `/requests` | 列表 | 我的申请 |
| `/admin` | 待办台 | 三个可点数字 + 最近活动 + 通道黄条 |
| `/admin/inbox` | 收件箱 | 只看 pending、正序、分页、15 秒只刷计数 |
| `/admin/corpus` | 表单 + 结果 | 收录三步状态机 + 删内容（共用结果组件） |
| `/admin/accounts` | 表单 + 列表 | 账号 + 配额 + 抓取通道合一页 |
| `/admin/audit` | 列表 | 今天/昨天/近 7 天 + 人下拉 + 类别 + 导出 |
| `/about` | 详情 | 唯一允许露 `store_id` / 库路径的页面 |

非 admin 直达 `/admin*` ⇒ **403 说明页**（一句人话 + 「回我的工作区」，不含 `mm-` / `--`）。
未登录直达任一页面 ⇒ **登录页**（200，只渲染登录相关内容）。
区/管理页的写动作仍是 **GET + 查询串**（`W10` 的口径），成功后 `303` 回干净 URL，banner 由 `?flash=<码>` 决定（文案在服务端，不把用户数据塞进 URL）。

### 数据端点（JSON；W5–W13 判据面原样保留，新增四组）

| 端点 | 用途 |
|---|---|
| `/api/status`（新） | `mm-status --json`：批量状态预检（在库/墓碑/在不在本区/还在哪些区/版本数） |
| `/api/version`（新） | `mm-version --json`：字段值 + 与上一版的差异 + 版本数 |
| `/api/config`、`/api/config/set`（新，仅 admin） | `mm-config --list` / `--set` |
| `/api/requests/count`（新，仅 admin） | 只回 `{"pending": N}`（供 15 秒只刷计数） |
| `/api/jobs`、`/api/jobs/approve`、`/api/jobs/corpus-add`、`/api/jobs/cancel`（新，仅 admin） | 进程内作业：逐条批准 / 三步收录 / 取消未开始条目 |
| `/api/switch`（新，仅登录者） | 一次提交换人：先清别人的 session 再 `mm-login`（U50） |
| `/api/audit/export`（新，仅 admin） | 与审计页同一套筛选，`text/csv` |

### 文案与数据的分层

* `notes` = **人话化后**的备注（`_human_note`：去反引号 / 去 `mm-` 命令名 / 去 `--flag` / `ws_id`→「这个工作区」/ epoch→上海日期 / 绝对路径→「（路径已隐藏）」/ `**x**`→`<strong>x</strong>` / 行首 `# ` 去井号）；
* `raw_notes` = CLI 原文（只做转录对拍，**页面不渲染它**，W5/W34 用它钉同源）；
* `rows` / `columns` = 数据字段（按 §4.2 渲染，U1 的扫描豁免，见判据说明）；
* 页面文案里的 markdown 一律 `_markdown_lite`：**先 `html.escape` 再加 `<strong>`**，其余按纯文本。

### 作业表

`WebMM.jobs: dict[str, dict]` + `WebMM.approval_results: dict[str, dict]`，一把 `threading.Lock` 守全部变更；worker 线程逐条跑（`_run_cli` 的 `_CONSOLE_LOCK` 保证与页面请求串行）。每条目状态：`queued / running / ok / failed`，带 `started_at / ended_at / outcome / error / next_action`。审批终态按 `rid` 记忆，刷新后收件箱重建同样的结果块。

---

## U1–U52 逐条落点

| U | 判据名（`tests/test_web_ui.py`） | Task |
|---|---|---|
| U1 | `test_u1_no_forbidden_tokens_in_served_pages_or_human_copy` | T-a |
| U2 | `test_u2_a_logged_out_visit_renders_only_the_login_page` | T-b |
| U3 | `test_u3_a_plain_users_page_contains_no_admin_links` | T-b |
| U4 | `test_u4_direct_admin_url_for_a_plain_user_is_a_403_page` | T-b |
| U5 | `test_u5_the_zone_header_carries_the_zone_name` + `test_u5_a_refresh_keeps_the_current_zone` | T-b / T-c |
| U6 | `test_u6_zone_pages_never_render_a_target_zone_field` | T-c |
| U7 | `test_u7_no_workspace_identifier_in_main_path_copy_but_once_in_the_delete_confirmation` | T-c / T-h |
| U8 | `test_u8_zero_workspace_home_offers_two_entries` | T-b |
| U9 | `test_u9_ws_add_without_a_zone_is_400_and_never_calls_the_cli` | T-c |
| U10 | `test_u10_adding_a_member_that_is_already_there_says_so` | T-d |
| U11 | `test_u11_creating_a_zone_says_only_that_it_was_created_and_switched` | T-b |
| U12 | `test_u12_after_unsharing_the_card_and_the_button_agree` | T-b |
| U13 | `test_u13_a_missing_entity_becomes_a_request_visible_to_both_sides` | T-g |
| U14 | `test_u14_removing_a_member_and_withdrawing_a_request_are_undoable` | T-d |
| U15 | `test_u15_clicking_add_twice_gives_a_different_message` | T-d |
| U16 | `test_u16_every_error_has_error_code_and_optional_next_action` + `test_u16_the_fallback_never_leaks_the_raw_message` | T-a |
| U17 | `test_u17_every_short_field_is_narrower_than_600px` | T-i |
| U18 | `test_u18_text_and_secondary_text_contrast_at_least_4_5` | T-i |
| U19 | `test_u19_at_least_three_page_skeletons` | T-i |
| U20 | `test_u20_slow_actions_show_a_skeleton_or_progress` | T-i |
| U21 | 既有 `test_w1…`–`test_w14…` 全绿（不新增用例，靠全量） | T-j |
| U22 | `test_u22_the_old_web_tests_are_untouched_and_green`（`git diff --quiet HEAD -- tests/test_web.py`） | T-j |
| U23 | 既有 `test_w3_…`（无外链）+ `test_w21_…`（零依赖） | T-j |
| U24 | `test_u24_no_epoch_or_absolute_path_in_any_served_page` | T-a |
| U25 | `test_u25_the_nav_has_no_single_character_actions_and_at_most_four_items` | T-b |
| U26 | `test_u26_row_buttons_name_the_zone_and_state_is_decided_before_click` | T-d |
| U27 | `test_u27_adding_a_member_twice_says_it_was_already_in` | T-d |
| U28 | `test_u28_removing_has_no_confirmation_and_says_the_content_stays` | T-d |
| U29 | `test_u29_undo_puts_the_same_row_back_through_the_same_path` | T-d |
| U30 | `test_u30_the_item_page_has_no_edit_only_request_refetch` | T-d |
| U31 | `test_u31_a_tombstone_row_stays_in_the_list_and_can_still_be_removed` | T-d |
| U32 | `test_u32_a_shared_zone_has_no_write_controls_but_offers_joining_your_own` | T-d |
| U33 | `test_u33_the_search_title_names_the_scope_and_defaults_to_the_zone` | T-e |
| U34 | `test_u34_zero_results_offer_a_submission_request` | T-e |
| U35 | `test_u35_the_request_card_says_it_is_not_an_add` | T-e |
| U36 | `test_u36_the_relationship_bar_shows_zones_version_and_join_info_but_not_who` | T-d |
| U37 | `test_u37_batch_adding_has_a_preflight_summary` | T-e |
| U38 | `test_u38_batch_results_are_reported_per_item` | T-e |
| U39 | 既有 `tests/test_status_version.py::test_s5_status_is_read_only` + `test_v6_version_is_read_only` | 已有（T-j 复核） |
| U40 | 既有 `tests/test_status_version.py::test_v4_the_version_count_is_the_same_set_as_mm_history` | 已有（T-j 复核） |
| U41 | `test_u41_the_human_table_maps_only_the_five_exit_codes` + `test_u41_approval_outcome_wins_over_the_code_table` | T-a |
| U42 | `test_u42_a_failed_approval_row_keeps_buttons_and_the_result_survives_a_refresh` | T-f |
| U43 | `test_u43_batch_approval_runs_in_the_background_with_per_row_progress` | T-f |
| U44 | `test_u44_the_inbox_shows_only_pending_oldest_first_and_polls_only_the_count` | T-f |
| U45 | `test_u45_the_admin_home_is_a_todo_desk` | T-f |
| U46 | `test_u46_corpus_and_approval_share_one_result_component` | T-g |
| U47 | `test_u47_the_page_edits_the_site_wide_daily_limit_and_says_whether_today_would_be_blocked` + `test_u47_the_channel_panel_names_what_the_backend_cannot_answer` | T-g |
| U48 | `test_u48_audit_filters_by_day_person_and_category_in_shanghai_time` + `test_u48_the_export_reuses_the_same_filters` | T-h |
| U49 | `test_u49_the_four_dangerous_actions_share_one_component_with_impact_numbers` | T-h |
| U50 | `test_u50_switching_identity_is_one_submit_and_lands_on_my_workspaces` | T-b |
| U51 | `test_u51_a_slow_action_is_a_job_that_can_be_left_and_cancelled` | T-g |
| U52 | `test_u52_long_text_fields_are_wider_but_under_900px` | T-i |

> U21 / U22 / U23 靠既有用例 + 全量；U39 / U40 已被子项目 2 的用例覆盖（本轮只复核，不重复写）。

---

## Task 序（一 Task 一提交）

| Task | 内容 | 依赖 |
|---|---|---|
| **T-a** | 人话翻译层：`_HUMAN` / `_APPROVAL_OUTCOME` / 错误契约 / `_human_note` / markdown-lite + U1/U16/U24/U41 | — |
| **T-b** | 三级 IA + 服务端渲染外壳 + 路由 + 权限门 + 403 + 零区双入口 + 管理模式 + 换人（U2/U3/U4/U5/U8/U11/U12/U25/U50） | T-a |
| **T-c** | 当前区一等公民：页头常驻、区表单无目标区字段、`ws` 缺失 400 且不调 CLI、刷新保持（U5/U6/U7/U9） | T-b |
| **T-d** | 行内加入/移出 + 状态预检 + 撤销 + 墓碑 + 只读区 + 内容页关系条（U10/U14/U15/U26–U32/U36） | T-c |
| **T-e** | 查找：字段式 + 范围可见 + 结果状态 + 0 结果给申请 + 作者可点 + 批量预检/按条报（U33/U34/U35/U37/U38） | T-d |
| **T-f** | 管理待办台 + 审批收件箱 + 作业表（U42/U43/U44/U45） | T-e |
| **T-g** | 收录三步状态机 + 账号/配额/通道合一页 + 共用结果组件（U13/U46/U47/U51） | T-f |
| **T-h** | 审计三问 + 导出 + 危险动作统一组件（U7 后半/U48/U49） | T-g |
| **T-i** | 视觉：令牌/八态/骨架/空态/对比度/输入宽度/三种骨架（U17/U18/U19/U20/U52；W23–W32 保持） | T-b（随页推进） |
| **T-j** | 收口：U1–U52 逐条能红、W1–W14 全绿、`test_web.py` 未改、变异脚本（新 14 条 + 迁移 v1 前端锚点）、全量、干净副本 | 全部 |

---

## Task T-a：人话翻译层

**Files:** `src/sentidb/web_mm.py`、`tests/test_web_ui.py`

**实现**
1. `_HUMAN: dict[str, tuple[tuple[str, str, dict | None], ...]]`，键**只有** `"ERROR" / "BUSY" / "USAGE" / "CORRUPT" / "UNSUPPORTED"`（即 code 1–5）；桶内按 CLI 消息里的稳定子串匹配；每桶带兜底句。匹配函数 `_human_error(code, message) -> (text, next_action | None)`。
2. `_APPROVAL_OUTCOME: dict[str, dict]`（`fetch_failed` / `committed_index_failed` / `committed_join_failed` / `ok` / `rejected_dangling` / `noop_done` / `error`）→ `{error, next_action}`；`_translate_failure(code, message, outcome=None)` **先查 outcome 表**，命中即返回，再查 `_HUMAN`。
3. `CliFailure` / `RequestError` 的响应统一补 `next_action`（有明确下一步时）；`_respond` 的兜底句固定为「这个操作没成功。可以重试一次；还不行就看「关于这个库」里的说明。」，**不透传原文**（`message` 只进 `_HUMAN` 的匹配键，不进 body）。
4. `_human_note(text)`：去反引号、去 `mm-` 命令名、去 `--flag`、`ws_[0-9a-f]{8}`→「这个工作区」、10 位以上纯数字→上海日期、绝对路径→「（路径已隐藏）」、`**x**`→`<strong>x</strong>`（先转义）、行首 `# ` 去井号；`_table_payload` 产出 `notes`（人话）+ `raw_notes`（原文）。
5. `_markdown_lite(text)`：`html.escape` 后只加 `<strong>` 与去掉行首 `# `；供页面渲染自由文本用。

**判据**
```python
def test_u41_the_human_table_maps_only_the_five_exit_codes():
    assert set(web_mm._HUMAN) == {"ERROR", "BUSY", "USAGE", "CORRUPT", "UNSUPPORTED"}
    for bucket in web_mm._HUMAN.values():
        for needle, text, next_action in bucket:
            assert needle and text and _clean(text)      # _clean = §4.1 全禁项 0 命中

def test_u41_approval_outcome_wins_over_the_code_table(monkeypatch):
    monkeypatch.setitem(web_mm._HUMAN, "ERROR",
                        (("语料零字节变动", "错误桶先命中", None),))
    text, _ = web_mm._translate_failure(1, "以示：语料零字节变动", outcome="fetch_failed")
    assert text == web_mm._APPROVAL_OUTCOME["fetch_failed"]["error"]

def test_u16_every_error_has_error_code_and_optional_next_action(web):
    for path in ("/api/ws/add?kind=answer&src_id=1", "/api/nope"):
        status, body, _ = _json(web + path)
        assert status >= 400 and body["error"] and body["code"]
        assert "next_action" in body or "重试" in body["error"]

def test_u16_the_fallback_never_leaks_the_raw_message(web, monkeypatch):
    raw = "Traceback: store_id=deadbeef /abs/path --store mm-x"
    # 注入一条匹配不上的 CLI 失败，断言 body["error"] 是兜底句且不含 raw 的任一片段
```

**变异锚点**（进 `scripts/mutation_web_console_v2.py`）
| id | 变异 | 应当被杀的用例 |
|---|---|---|
| MU2-01 | `_HUMAN` 查找忽略 code（任意桶都命中） | `test_u41_the_human_table_maps_only_the_five_exit_codes` |
| MU2-02 | `_translate_failure` 先查 code 再查 outcome | `test_u41_approval_outcome_wins_over_the_code_table` |
| MU2-03 | `RequestError` 分支不补 `next_action` | `test_u16_every_error_has_error_code_and_optional_next_action` |
| MU2-04 | 兜底句改成透传 `exc` 原文 | `test_u16_the_fallback_never_leaks_the_raw_message` |
| MU2-05 | `_markdown_lite` 不转 `**` | `test_u1_data_markdown_is_rendered_not_leaked` |
| MU2-06 | `notes` 直接给原文（不 `_human_note`） | `test_u1_no_forbidden_tokens_in_served_pages_or_human_copy` |

---

## Task T-b：三级 IA + 路由 + 权限

**实现**
1. `_page_context(app)`：`(logged_in, principal, role, workspaces, current_ws)`，只读 `appdb.*`（与 CLI 同一份函数）。
2. `render_page(path, params)` → `(html, status)`：`_CSS` + `_JS` + 按 view 生成的 `<body>`；`<html data-view="login|chooser|zone|item|form|admin|403">` 供 U19 分组。
3. 未登录：任何页面 → 登录页（有账号）/ 引导页（`principal` 空表）；**不渲染导航**。
4. 登录后 `/`：卡片 = `--list` 的区（排除 `main`）+ 合成的主工作区卡（「全库 · 只读」）；零区 ⇒ 两个入口（建区内联表单 + 「先看看全库」链接）。
5. 管理组导航**只在 admin 的 DOM 里生成**（`/admin*` 与顶栏「管理模式」入口）；非 admin 页面里 0 命中。
6. `/admin*` 非 admin ⇒ 403 页（`回我的工作区` 按钮，正文无 `mm-` / `--`）。
7. 换人：用户菜单 `<details>` 里账号 + 口令 + 一个「切换」提交 → `POST /api/switch`（一次提交：删别人的 session + `mm-login`）→ 303 `/`。
8. 新建区：`/` 上 `?do=create&name=` → `--create` + `--select` → 303 `/w/<id>?flash=created`；banner 只有一句「已建好并切到它」。
9. 共享切换：区卡片上的「共享 / 取消共享」→ 完成后卡片文案与按钮同一次渲染（不出现「已共享 [撤销]」）。

**判据**：U2（未登录三路径都只出登录页）、U3（非 admin 页面无 `/admin` href）、U4（`/admin` 403 + 人话 + 回我的工作区，且无 `mm-`/`--`）、U5（`/w/<ws>` 的 `<header>` 含区名）、U8（零区首页两个入口）、U11（新建成 banner 无「未变」且只有一句）、U12（取消共享后卡片「私有」+ 按钮「共享」）、U25（导航项无单字动作、普通用户 ≤ 4 项）、U50（一次提交、落回 `/`、登出后无身份）。

---

## Task T-c：当前区一等公民

**实现**
1. 页头常驻（区页 / 查找 / 历史 / 成员 / 加内容 / 内容页都有）。
2. 区相关表单**不渲染**目标区字段（`<input name="ws">` 0 个）。
3. `/api/ws/add|remove`、`/api/workspaces/members|rename|share|unshare` 的 `ws` **必填**：缺 ⇒ 400「先选一个工作区」，**在 `_run_cli` 之前**（测试用 `monkeypatch cli.main` 计数 0）。
4. 刷新保持：区页读 `current_workspace`（per-principal，既有持久），再访问仍同区。

**判据**：U5（刷新后 header 仍是区名、`current_workspace` 未变）、U6（各页面 HTML 无 `name="ws"` / 「目标区」）、U7（主路径 0 个 `ws_` 标识）、U9（缺 `ws` ⇒ 400 且 `cli.main` 调用 0）。

---

## Task T-d：加入 / 移出闭环

**实现**
1. 区页每行先批量 `_api_status`（一次 `mm-status`）再渲染：按钮文案在**点之前**就写状态：
   * `加入「区名」` / `已在「区名」` / `已删除，不能加入` / `加入我自己的区`（只读区）。
2. 加入 `?do=add&kind&id`：调 `--ws-add`；CLI 说「已在工作区…的成员集里」⇒ banner「它本来就在这个区里」；否则「已加入「区名」」+「查看成员」。
3. 移出 `?do=remove&kind&id`：无确认；banner「已从「区名」移出。内容还在总库。」+「撤销」；撤销 = 同一路径的 `--ws-add`（`?do=undo-remove`，**同一条路径**）。
4. 墓碑行保留、灰显、标「已删除」、仍可移出；区页顶部「清理已删除的条目（N）」（N 来自 CLI 状态）。
5. 只读（别人共享）区：不渲染「移出 / 改名 / 设置」，但有「加入我自己的区」（选一个自己的区）。
6. 内容页关系条：`_api_status` 的 `workspaces` → 「在 N 个区里 [区名 ×]」+「第 N 版」+「加入于 ·」+ 脚注（不显示谁加的）；底部「加入工作区 ▾」/「已在「…」」/「加入我自己的区」；无「编辑」，有「申请重新抓取」（如实说明没有该申请类型）。
7. 加一条已在区内的提示「本来就在」（U10/U15）：第二次点击的 banner 与第一次**不同**。

**判据**：U10/U15/U26/U27/U28/U29/U30/U31/U32/U36/U14。

---

## Task T-e：查找

**实现**
1. 表单：编号 / 作者 / 最少赞 / 类型（`自动` 或缺省）；占位文案「输入编号、作者名，或粘贴一条链接」。
2. 范围单选：`当前区`（默认，`--workspace`）/ `整个总库`；结果标题「在「X」里找到 N 条」/「整个总库找到 N 条」（N 来自 CLI 备注行）。
3. 结果行：作者 · 赞数 · 所属问题 · 时间 · 摘要（`mm-relational --id` / `mm-version --json` 同源）+ 状态徽章 + 「加入「区名」」；作者可点（带 `author` 重查、范围跟随）。
4. 0 结果 ⇒ 「提交收录申请」（`--ws-add` 转申请）；申请卡写清三件事（批准前不出现 / 批准后进哪个区 / 当前状态）。
5. 批量：勾选 + 「全选本页」+ 预检摘要「N 条可以加入，M 条已经在里面，K 条已删除」+ 逐条 `addMany` 报结果、失败给「重试这 N 条」。

**判据**：U33/U34/U35/U37/U38；`test_search_placeholder_never_promises_full_text`。

---

## Task T-f：管理待办台 + 审批收件箱

**实现**
1. `/admin`：三个可点卡片（待审批 = pending 行数；抓取失败 = failed 行数；被拦 = 「暂不显示 · 后端没有记录」）+ 最近 10 条审计 + 通道黄条（`D-80`）。
2. `/admin/inbox`：默认 `state=pending`，按 `requested_at` **正序**，每页 10；行内申请人 / 相对时间 / 内容 / 预检结论；「全选本页」「全选全部待处理」两个分开写。
3. 作业：`/api/jobs/approve?rids=a,b,c` ⇒ 逐条 `mm-request --approve`，每条自己的进度与终态；失败行保留按钮（重试 / 告诉申请人 / 看审计）；终态按 rid 记忆，刷新后页面重建同样的结果块。
4. 15 秒只刷计数：`setInterval(..., 15000)` 调 `/api/requests/count`，**不整表重载**；刷新失败不打断正在进行的作业。

**判据**：U42/U43/U44/U45 + `test_7_2_1…`（结果就地、无 toast）。

---

## Task T-g：收录三步 + 账号/配额/通道

**实现**
1. `/admin/corpus`：① 校验（类型在库 schema 里、编号是整数；通道状态写「暂不显示」）② 后台 job（显示已用时间、可取消未开始条目）③ 三档结果 + 下一步（重试 / 告诉申请人 / 看审计）。
2. 审批与收录**共用** `_THREE_TIER_RESULT` 文案（`_APPROVAL_FAILURES` 同一份），U46 断言两处字符串逐字相等。
3. `/admin/accounts`：行内「每日上限」= 全站 `quota.cmd.per_day`（`mm-config --set`，审计留痕，明写全站）、「今天会不会被拦」= 该行今日次 vs 阈值；页底：凭据状态（暂不显示）· 上次成功入库（审计）· 最近 5 次失败（申请行）· 「试抓一条」（kind + 编号 + 会出网/会耗时的说明）。
4. 建号 / 删号（输入账号名）/ 改角色表单（仅 admin 挂载）。
5. U13：申请人提交一条库里没有的 ⇒ `我的申请` 出现、admin 的审批出现（同一条 `request` 行）。

**判据**：U13/U46/U47（两个用例）/U51。

---

## Task T-h：审计三问 + 危险动作

**实现**
1. `/admin/audit`：今天 / 昨天 / 近 7 天（按 **Asia/Shanghai** 划日，页面标明「上海时间」）；人用 `<select>`（账号列表 + 审计里出现过的名字）；类别 写 / 管理 / 读（命令前缀表）；分页；导出 `/api/audit/export` 走同一套筛选。
2. `_AUDIT_CATEGORY`：写 = `mm-ws-add/mm-ws-remove/mm-corpus-*`；管理 = `mm-account/mm-workspace/mm-request/mm-config`；读 = 其余（今天审计里没有读行，照实说明）。
3. 危险动作统一组件 `_danger(...)`：删内容（`mm-status` 给「在 N 个区里」）、删账号（工作区数来自 `--status`；成员行/未决申请 **暂不显示**）、删区（勾选 + 显示唯一标识）、移出（无确认 + 撤销）。拿不到的数字一律「暂不显示」，不编。

**判据**：U48（跨 UTC 日界样本：`2026-11-05T23:30+00:00` 在「今天」=上海 11-06 命中、在「昨天」不命中）、U48 导出、U49、U7（唯一标识在确认框里恰好一次）。

---

## Task T-i：视觉

**实现/保持**
1. §11.1 令牌原样（`--accent:#4f9d9a` 等 16 色、6 档字号、6/8 圆角、八态、焦点环、行间 `border-top`）；v1 的 W23–W32 判据名与断言保留（页面仍是同一份 CSS）。
2. 输入宽度：`.field { max-width: 220px }`、`.field.wide { max-width: 520px }`；不出现 100% 宽的输入框。
3. 对比度：正文 `--text`、次要 `--text-2`、强调 `--accent`、语义色在 `--bg` / `--surface` 上的对比度 ≥ 4.5:1；`--text-3` **只定义不使用**（用它就红）。
4. 三种以上骨架：`data-view` 分组（login / chooser / zone / item / form / admin / 403）≥ 3 组不同签名。
5. 骨架屏在列表页；空态教怎么填（`暂无数据` 0 命中）；慢操作有进度元素。

**判据**：U17/U18/U19/U20/U52 + 既有 W23–W32。

---

## Task T-j：收口

1. `scripts/mutation_web_console_v2.py`（新）：14 条真变异（上表 6 条 + 8 条：路由/权限/加入/移出/审计/配额）+ 1 条反向 canary。
2. `scripts/mutation_web_console.py`：前端 10 条锚点迁移到新页面（判据/用例名不变），Python 22 条原样。
3. `MUTATION_SCRIPT_COUNT` 50 → **51**。
4. 全部 `--check`；新变异在 `git archive` 副本里完整跑一次（Python `tarfile` 解压）；全量；`test_web.py` 未改仍全绿；干净副本。
5. 视觉验收：`--port 8011` 另起实例，playwright headed 截图（登录页 / 我的工作区 / 区页 / 查找 / 内容页 / 待办台 / 审批 / 审计），确认 U17/U18/U19 与"每页不再同一个骨架"。

---

## 完成标准

- [ ] U1–U52 逐条有用例且跑过；W1–W14 全绿；`tests/test_web.py` 一条不改仍全绿；
- [ ] `_HUMAN` 只映射 code、`_APPROVAL_OUTCOME` 优先；数据 markdown 不直出；错误体一律 `{error, code, next_action?}`；
- [ ] 未登录只出登录页；非 admin 无管理导航、直达 403；零区双入口；管理模式是另一个模式；
- [ ] 当前区页头常驻、区表单无目标区字段、缺 `ws` ⇒ 400 且不调 CLI、刷新保持；
- [ ] 加入/移出闭环 + 状态先于点击 + 撤销 + 墓碑 + 只读区 + 关系条；
- [ ] 查找范围可见且默认当前区、0 结果给申请、批量预检/按条报；
- [ ] 待办台三个可点数字 + 最近活动 + 通道黄条；审批 pending/正序/分页/只刷计数/后台作业/失败行保留按钮/结果持久；
- [ ] 收录三步与审批共用结果组件；账号页全站上限可编辑 + 会不会被拦 + 通道面板（拿不到就「暂不显示」）；
- [ ] 审计三问 + 人下拉 + 类别 + 导出 + 上海时间标明；危险动作统一组件且显示影响面数字；
- [ ] 视觉令牌/八态/骨架/对比度/输入宽度/三种骨架；`dependencies` 不变、无外链；
- [ ] 变异 51 个脚本 `--check` 全绿；新脚本完整跑一次全杀；全量四数报告；干净副本。
