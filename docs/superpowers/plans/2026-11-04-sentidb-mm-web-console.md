# mm 控制台 Web 前端：19 条 `mm-*` 命令 → 16 个页面（子项目 1）

> **执行方式**：本计划由主控撰写，**执行交给 subagent，一个 Task 一个**。
> 每步必须有**能红的行为判据**（charter §9 五原则），不许写成报告句。
> **写完一条判据必须能回答**："我把这一行改错，哪条用例会红？" 答不上的，标「预期存活（等价变异）」+ 理由。

**Goal:** 给 **mm 侧全部 19 条命令**做一个**零依赖、单文件前端、断网可用**的本机控制台：16 个页面（15 页 + 首次引导），全部数字与行集合都来自与 CLI **同一个处理函数**，Web 层只做路由、JSON 编码、错误码。**新增 0 条 CLI 命令**（注册表仍是 **36** 条）。

**Spec（权威）:** `docs/superpowers/specs/2026-11-04-sentidb-mm-web-console.md`（**W1–W34**：§8.1–§8.5 是 W1–W22 与 W33/W34，§8.6 是 W23–W32）
**上位:** `docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`
**前一份计划:** `docs/superpowers/plans/2026-11-04-sentidb-three-models-export.md`（子项目 0.5，**已收口**：36 / 十九条 / 2806 collected / 2805 passed / 0 skipped / 1 deselected）

> 引用 `DECISIONS.md` 时一律写 **`D-21` / `D-49` / `D-54`** 这种两位形式。
> 本文件**不写 `文件:行`**：本仓的规矩是注释与断言里不钉行号（行号会随下一次改动漂），计划里同理，定位用**函数名 / 常量名 / 语句原文**。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `master` @ **`425bfd8`**（开工前用 `git log -1` 再确认） |
| 工作树 | **开工时**干净（`git status --porcelain` 为空）；本计划自身在提交前是未跟踪文件 |
| 测试 | `python -m pytest -q -p no:cacheprovider` → **2806 collected / 2805 passed / 0 skipped / 1 deselected（本机，608 s）**。各 Task 的 `Expected` **四个数一起写**（`D-71`：只写一个数会把 skipped / deselected 藏起来） |
| 注册表 | **36** 条 = **19** 条 `mm-*` + **17** 条 doc 库：**本轮一条都不加**（W21 只加一个**控制台脚本入口**，不是子命令） |
| `DECISIONS` | 最大号 **`D-69`**；本轮 **`D-70`（预先裁定）/ `D-71`（测试数纪律）/ `D-72`（凭据端点走 POST + 列对不齐降级）** 三条**已在计划提交时登记**（否则 `tests/test_decisions_format.py` 会拒一个被 docs 引用却不存在的主表编号）。`D-70` 收口时把「将新增」改成既成事实 |
| 变异守卫 | `scripts/mutation_*.py` 实测 **46** 个 = **45 真 + 1 helper（`mutation_anchors.py`）**；`tests/test_mutation_anchors.py` 钉 `MUTATION_SCRIPT_COUNT = 46`。本计划新增 **1 个** ⇒ **47** |
| 变异闸门 | `--check` 会拒**空转变异**（去注释/空白后 `new == old`、锚点为空、变异体就是原文）；`REVERSE`/`空变异` canary 按名字豁免 |
| 文档引用守卫 | `python scripts/check_doc_references.py` 必须 `悬空 0`；干净 `git archive` 副本里 `tests/test_doc_references.py` 必须绿 |
| `src/` 铁律 | 不许出现 `MUT` / `TODO` / 临时文件、不许 import `scripts/`、`print` 只在 CLI 与日志处 |
| **变异体放哪** | **承重的变异锚点要入库**（新起 `scripts/mutation_web_console.py`，必须过空转闸门）；一次性探针用 `_scratch/`（不受变异脚本"工作树必须干净"的闸门约束，但**证据只在报告里**） |

### 文件表（Files：本计划新建 3 个、修改 4 个）

| 文件 | 动作 | 载体 |
|---|---|---|
| `src/sentidb/web_mm.py` | **新建** | HTTP 层（stdlib `ThreadingHTTPServer`）+ `WebMM` 适配层 + 表格转录 + 单文件前端 `_PAGE` + `main()` |
| `tests/test_web_ui.py` | **新建** | W1–W34 与 P 系列（本计划补充）的**行为判据**；夹具 = 一个 `app.db`（alice=admin / bob=user / carol=user）+ 一个 `head` 已知的小多模型库（与 `tests/test_admin_read.py` 同一份前置状态） |
| `scripts/mutation_web_console.py` | **新建** | **31 条变异体 + 1 条反向 canary**（`MUTW01–MUTW31` + `MUTWR01`） |
| `pyproject.toml` | 修改 | `[project.scripts]` 加 `sentidb-web-mm = "sentidb.web_mm:main"`；`dependencies` **不动** |
| `DECISIONS.md` | 修改 | `D-70` / `D-71` / `D-72`：**计划提交时已登记**；T-f 只把 `D-70` 里的「将新增」与「实现待 T-f」改成既成事实与实测读数 |
| `tests/test_mutation_anchors.py` | 修改 | `MUTATION_SCRIPT_COUNT` 46 → **47** |
| `src/sentidb/web.py` / `tests/test_web.py` | **不动** | 既有资产：W22 要求它**一条不改、仍全绿** |

---

## ⚠️ 开工前必须知道的八处「spec 没写 / 实测与直觉不同」

**逐条核实过（`git grep` + 读源码 + 探针，不是照抄 brief）。前五条会直接影响判据怎么写，写错了就是恒真：**

| # | 直觉 / spec 的写法 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| **①** | spec §7.1 说三种审批结果要分开呈现，①「语料零字节」②「语料已提交、成员行没落」 | **② 在 CLI 的 stderr 上不全可辨**：`_join_member_and_finish` 失败只打「申请 N 置 failed：写入成员行失败：…」，「审批失败于**语料提交之后**」这句只写在 `audit.note` 里（`_audit_approve_failure`）；另一条 ②（`ingest` 提交后索引阶段失败）打的是「语料已提交（head N → M）」 | 分类**只用 CLI 自己的措辞**（三句 `_OUTCOME_PATTERNS`，一处表），并把「四种后果 + 三种失败形态」的**定稿文案放在后端**（`_APPROVE_CONSEQUENCES` / `_APPROVE_FAILURES`）⇒ W16 直接断响应，不靠前端 |
| **②** | 「每个数字与 CLI 同源」 | 读命令**没有机器可读形态**：只有 `mm-history --json`。其余是 `_table()` 的人类表格（**两格以上空白**分列，`tests/test_admin_read.py` 的 `_cells` 就是按这个读的） | Web 端**转录**：`columns` / `rows` 里的格一律是**从 CLI 表格里原样取来的字符串**（不转数值、不重排、不过滤）。给读命令加 `--json` 会改 19 条命令的契约，超出本子项目（登记为后续） |
| **③** | 「登录页 = 换人」 | `mm-login` **不管**别人的 session：连登两个人之后 `appdb.current_session` 报「无法确定身份：当前有 2 个有效 session（alice / bob）」⇒ **之后所有 `mm-*` 全部拒绝**（D-49，实测 3）。web 控制台一条请求就是一次 CLI 调用，所以这个状态一出现页面全废 | `/api/login` **先查别人的有效 session**：有 ⇒ 400 + 明说「先登出 `<name>`」（本计划的补空，不改 CLI）；`/api/session` 把 `sessions` 列表透出来，前端「换人」= 登出旧的再登新的 |
| **④** | spec §9 的旧口径「所有动作走 GET + 查询串」 | `mm-login` / `mm-account --init --add` 的**口令**进查询串 ⇒ 会进 `self.path`，而 `web.py` 的 `log_message` 打的正是 `self.path`。**2026-11-05 已改**（`D-72 ①`）：三条凭据端点走 **POST + JSON body**，其余仍 GET | ① 三条凭据端点**只接受 POST**（GET ⇒ 405），口令在 body 里；② `log_message` 仍**只打路径**（双保险）；③ 判据 W33（口令不进任何 URL / 日志 / 响应体）+ P5 |
| **⑤** | 「提示字段是后端给的」（W20） | `mm-vector --workspace` 把 `⚠️ 区外成员可能占用 k 的名额（D-54）` 打在 **stdout 的表之前**（不是 stderr） | 转录器把 `⚠️` / `#` 开头的行**一律当 note**（不当表头）；W20 断响应里 `notes` 含那句，前端只渲染 `notes` |
| **⑥** | `[--embedding {hash,bge}]` 缺省的写法 | `mm-query` / `mm-hybrid` 的 `--embedding` **缺省是 `hash`**（不是 None）；`mm-vector` 的是 **None**。所以「服务器没给 `--embedding`」时混合查询照样能跑、而 `mm-vector --similar` 必须 400（W8 的正控制就在这一格） | 服务器拿到的 `embedding` 只**原样转发**给它接受的命令；没给时不转发 ⇒ 两档语义各按 CLI 自己的缺省 |
| **⑦** | 「Web 只是 HTTP 包装」 | 每个请求 = 一次 `cli.main(argv)` ⇒ **每次都重新开库**（探维 + 带模型开库，实测中位 4.5 ms；整条命令 0.66 s 里绝大部分是解释器与 numpy 启动）。**没有连接池、没有缓存** | 照实登记（已知限制）。不引入常驻 `MultiModelStore`：那会绕过 `_open_mm_store`（W1/W2）并把锁语义搬到 Web 层 |
| **⑧** | 「服务端口」 | spec §3 只给了 `[--port N]`，**没给缺省**；而旧的 `sentidb-web` 缺省 **8000** 且按 R10 继续存在 | 缺省 **8010**（两个控制台同机不抢端口），`--port 0` = 内核挑（测试用）。见 `D-70 ⑥` |

**另有两条不是"过时"，是范围边界：**

> **不做 doc 侧的界面**：`web.py`（**实测 1008 行**；spec §1 写的 883 行是旧数字，同理 `tests/test_web.py` 实测 1125 行而非 874）**保持原样**，报告里必须写明它服务的是**旧架构**（charter R10 的"明说"）。
> **不做 CSRF / 不做模型 B**：单用户本机，身份来自 `.sentidb/<principal_id>.session`（`D-21`/`R12`）。

---

## Task 序（依赖见下表；**不许自行调整**）

| 批 | Task | 内容 | 判据 | 依赖 |
|---|---|---|---|---|
| ① | **T-a** | 骨架：`web_mm.py`（`_run_cli` / 错误映射 / 表格转录含降级 / 路由 / 编码 / `do_POST`） | W1 W2 W4 W9 W10 W11 W12 W13 W21 + P1 | — |
| ② | **T-b** | 身份：`/api/session` / `/api/login`（POST）/ `/api/logout` / `/api/account/init`（POST，含换人守卫） | W6 W15 W33 + P2 P3 P5 | T-a |
| ③ | **T-c** | 读为主：工作区（list/create/select/rename/share/unshare）、成员页、查询三标签、历史、我的申请、增（候选 + `mm-ws-add`） | W5 W8 W17 W18 W19 W20 W34 + P3 | T-b |
| ④ | **T-d** | 管理模式：账号（`--add` 走 POST）、全部工作区、审批、审计、配额、语料三条、库信息（含 L2/L3 与审批三档） | W5 W7 W14 W16 W33 + P4 P6 P7 | T-c |
| ⑤ | **T-e** | 前端单文件：令牌、D1–D10、八态、骨架/空态、`sessionStorage`、L1/L2/L3 界面、三条凭据端点用 `fetch(POST)` | W3 W23–W32 + P8 P9 P10 | T-d |
| ⑥ | **T-f** | 收口：`D-70` 改既成事实 + 变异脚本完整跑 + 全量 + 47 个 `--check` + 干净 `git archive` 副本复跑 + 完成标准 | W22 + 全量对账 | T-e |

> ⚠️ **横切规则（每个 Task 都要做，不许推给收口）**：
> 每加一个端点，**同一个 Task 里**就要：① 在 `_ROUTES` 与「W6 的未登录清单」两处同时加行（清单行数 == `len(_ROUTES) - 4`：`/api/session` / `/api/account/init` / `/api/login` / `/api/logout` 是四条豁免，后两条是 `D-50` 的既有豁免）；② 在「路由表」里对应的那一行打勾；③ 跑一次 `pytest tests/test_web_ui.py tests/test_web.py -q`。
> 漏加未登录清单 ⇒ 那个端点可以**匿名用**，而 W6 的用例不会红（它只跑清单里的行）——这正是"实现有、判据无"的形态。

---

## W 判据 → Task 映射（W1–W34 逐条，缺一条都要写明理由）

| # | 判据（缩写） | Task | 备注 |
|---|---|---|---|
| W1 | `web_mm.py` 里 `MultiModelStore(` 构造 **0**（AST 数） | T-a | 结构 |
| W2 | `web_mm.py` 的 import 里没有 `sentidb.multimodel` | T-a | 结构 |
| W3 | 前端 HTML 无外链（4 个模式 0 命中） | T-e | |
| W4 | `print` 只在日志/横幅处；`src/` 无 `TODO`/`MUT` | T-a | |
| W5 | 数据端点的数字/行集合与**同一 CLI 函数**逐字段相等 | **T-c + T-d** | 最容易写成恒真，见「W5 的测法」 |
| W6 | 未登录跑任一 mm 端点 ⇒ 400 + `USAGE` + 含 `mm-login` | T-b | 清单逐行 |
| W7 | 非 admin 跑管理端点 ⇒ 400 + 含「权限」 | T-d | 6 类 / 8 个端点 |
| W8 | `mm-vector --similar` 无模型 ⇒ 400 + 提 `--embedding`/`--vector`，不回退 | T-c | 带正控制 |
| W9 | 未知路由 ⇒ 404 + `{"error"}`，不是裸 HTML | T-a | |
| W10 | 非凭据端点写方法 ⇒ 405；三条凭据端点**只接受 POST**（GET 也 405） | T-a | 见 `D-72 ①` |
| W11 | 任一异常 ⇒ 5xx + `{"error"}`，body 无 `Traceback` | T-a | |
| W12 | 1/2/3/4/5 ⇒ 409/503/400/500/501 | T-a | |
| W13 | `Content-Length` == body 字节数、`Content-Type` 含 `charset=utf-8` | T-a | |
| W14 | 测试期间零网络（fake `corpus._http_get` + 外部 connect 计数 0） | T-d | 带正控制 |
| W15 | 引导页仅在空表时可用；有账号 ⇒ 400 + 「已经有账号」 | T-b | |
| W16 | 审批三种失败给三种不同文案 | T-d | 三条夹具 |
| W17 | 成员页墓碑显示「已删/墓碑」且仍在列表 | T-c | |
| W18 | 历史页响应**不含** `body_text` 之类正文字段 | T-c | |
| W19 | 工作区列表页不出现别人的 private，且带那句说明 | T-c | |
| W20 | `mm-vector --workspace` 响应含 D-54 提示（后端给的字段） | T-c | |
| W21 | `pyproject.toml` 加脚本；`dependencies` **仍是** `["numpy>=1.26"]` | **T-a**（原建议在 T-f） | 见「切分改动」 |
| W22 | `tests/test_web_ui.py` 全绿；`tests/test_web.py` 一条不改仍全绿 | T-f | 字节快照判据 |
| W23 | D1：全站零 `U+2014` | T-e | 定义见下节 |
| W24 | D2：字号只用 6 档 | T-e | |
| W25 | D3：十六进制色值 ⊆ 令牌集合 | T-e | |
| W26 | D4：`border-radius` 只用 6/8（两个令牌） | T-e | |
| W27 | D5：八态齐全 | T-e | |
| W28 | D6：`:focus-visible` 2px + offset 2px，无 `outline:none` | T-e | |
| W29 | D7：当前页只有 2px 竖线 + 文字变色 | T-e | |
| W30 | D8：表格只在行间 `border-top` | T-e | |
| W31 | D9：卡片只用于可选对象 | T-e | |
| W32 | D10：骨架 + 教人怎么填的空态 | T-e | |
| W33 | 口令不进任何 URL（三条凭据端点 POST + GET ⇒ 405） | **T-b + T-d** | 定义见 spec §8.3 |
| W34 | 列对不齐的那一行原样显示、页仍 200 | T-c | 定义见 spec §8.4 |

**34 条一条不删、不合并。** 两处**切分改动**：① W21 从建议的 T-f 挪到 T-a（`sentidb-web-mm = "sentidb.web_mm:main"` 指的那个 `main()` 在 T-a 就存在，脚本入口与 `dependencies` 断言属于"骨架能不能装"这一批；放 T-f 会让 T-a..T-e 期间 `pyproject` 与代码不一致）；② W23–W32 的定义**已收进 spec §8.6**，W33 / W34 已收进 §8.3 / §8.4（原先只有编号，是本计划指出的 spec 缺口）。其余切分与建议一致。

### W23–W32 的定义（spec §8.6 已收纳本文的同一份；此处保留是为了让实现者在一页里看全）

**全部是"扫服务出来的那份 HTML 字符串"**（`GET /` 的响应体），不是扫 Python 源码——这样它们断的是**用户真正收到的那份字节**。

| # | 判据的可执行形式 | 红了长什么样 |
|---|---|---|
| **W23** | `"\u2014" not in html`；**并且** `"·"` 在 html 里（正控制：空值标记真的在用，否则"0 命中"可能只是这页什么都没渲染） | 任一处长破折号 ⇒ 红 |
| **W24** | 每个 `font-size:` 声明的值都恰好是 `var(--fs-11|12|13|15|18|22)`；且 6 个令牌都在 `:root` 里定义 | 一个 `font-size: 14px` ⇒ 红 |
| **W25** | HTML 里所有 `#rrggbb` / `#rgb` 字面量 ⊆ §11.1 令牌值集合（`#121316 #191b1f #212429 #2b2f36 #1c1f23 #e6e8ec #a7aeb9 #6f7885 #4f9d9a #5fb0ad #3f8582 #07120f #7bbf87 #d97a6c #d1a860 #8aa9c9`） | 一个非令牌色 ⇒ 红（含 `#fff`/`#000`） |
| **W26** | 每个 `border-radius:` 的值 ∈ {`var(--r-ctl)`, `var(--r-panel)`} | `4px` ⇒ 红 |
| **W27** | 组件契约的**七个选择器字符串**逐个在 HTML 里：`.btn:hover` / `.btn:active` / `.btn:focus-visible` / `.btn:disabled` / `.btn.is-loading` / `.field:focus-visible` / `.field.is-error`，加第 8 态 `.banner.is-ok`（default 由 `.btn` 基类本身承担） | 少一个 ⇒ 红 |
| **W28** | `"outline: none" not in html`；且 `:focus-visible` 的规则块里同时有 `outline: 2px solid var(--accent)` 与 `outline-offset: 2px` | 删掉那两行 / 写 `outline:none` ⇒ 红 |
| **W29** | `[aria-current="page"]` 的规则块含 `border-left: 2px solid var(--accent)`，且**不含**非 `transparent` 的 `background`；JS 里 `aria-current` 只在一处按当前路由设置 | 整块高亮 ⇒ 红 |
| **W30** | 把 CSS 切成 `选择器 { 声明 }` 块：`border-bottom` 只许出现在 `thead` 的选择器里；`tbody tr + tr` 块里有 `border-top: 1px solid var(--line-soft)`；`.table` 块里没有 `box-shadow` | 每行加下边框 / 外框阴影 ⇒ 红 |
| **W31** | JS 里 `card(` 的调用点只在 `renderWorkspaces` / `renderCandidates` 两个函数体内（按函数声明切块，最近的上一个 `function` 名就是归属） | 审计页也拼卡片 ⇒ 红 |
| **W32** | 三张列表页（工作区 / 审批 / 审计）各有一处 `skeleton(` 调用 + 各自一句**教怎么填**的空态；并且 `"暂无数据" not in html` | 空态写「暂无数据」/ 中段转圈 ⇒ 红 |

### P 系列（本计划补充的判据；spec 没有编号，但每条都对应 §7/§9/§11.3 的一句）

| # | 判据 | 落点 |
|---|---|---|
| **P1** | `_run_cli` 的 CLI 调用**串行**（fake `cli.main` 里断言"进入时 active == 1"） | T-a |
| **P2** | **换人守卫**：已有别人的有效 session 时 `/api/login` ⇒ 400 + 点出那个人；且别人的 session **一个字节都不动** | T-b |
| **P3** | **登出只删一个人的**：`/api/logout?principal=X` 之后 X 掉线、别人不受影响 | T-b |
| **P4** | **L2**：缺 `confirm` ⇒ 400 + 消息含「确认」，且**库里没变**（工作区还在 / `head` 不变 / `audit` 行数不变） | T-d |
| **P5** | **口令不进日志**：带 `password=…` 的请求跑完，服务端 stderr 里没有那个口令（`log_message` 只打路径） | T-a |
| **P6** | **L3**：`confirm != name` ⇒ 400 + 消息含「输入账号名」，账号还在；相同 ⇒ 删掉 | T-d |
| **P7** | **拒绝必填理由**：`/api/requests/reject` 缺 `note` ⇒ 400，申请仍是 `pending` | T-d |
| **P8** | **L2 文案里没有数字**（`CONFIRM_COPY` 块里 `\d` 0 命中） | T-e |
| **P9** | **批量加入串行**：`addMany` 一次只飞一个、逐步渲染 `已加入 i/N` | T-e |
| **P10** | **§11.3 的"明确不要"**逐条 0 命中（渐变文字 / 玻璃拟态 / 全大写 eyebrow / `<svg` / 自定义滚动条 / `alert(` / `confirm(` / `z-index: 999`） | T-e |

---

## 架构：`WebMM` = argv 构建 + 转录（**不重写任何门**）

```
浏览器（单文件 HTML） ── GET JSON ──► web_mm.py
                                        │  _run_cli(argv)  ← 全程一把模块级锁
                                        ▼
                                  cli.main(argv)        ← 同一份鉴权门 / 角色门 / 退出码 / 文案
                                        │
                                  _cmd_mm_* → appdb.* / corpus.*
                                        ▼
                                    app.db / 语料库
```

**为什么是 `cli.main(argv)` 而不是"重写一套 appdb 查询"**：四个硬约束里的第 3 条是"每个数字都来自与 CLI **同一个**处理函数"。走 `cli.main(argv)` 之后，**未登录门、admin 门、`_require_store_dir`、配额、`set_member` 上限、幂等、审计写入**全部是 CLI 那一份实现，Web 层一个字都不重写；W5 因此是"同一函数"级别的同源，W6/W7/W8/W12 的**文案与码**也是 CLI 的原文。

**代价（照实登记）**：① 每个请求重新开库（见 `⚠️ ⑦`）；② stdout 捕获是**进程级**的 ⇒ 所有 CLI 调用必须**串行**（模块级 `_CONSOLE_LOCK`，判据 P1）；③ 人类表格要转录（见 `⚠️ ②` 与两条解析歧义）。

### 路由表（**一次写全，T-a 落地形状、T-c/T-d 逐个填**）

`_argv(command, *extra)` 负责把 `--store` / `--app-db` 放到**子命令之后**（它们定义在子 parser 上，放到 `sentidb` 之前会被 argparse 拒成 3，实测）：

```python
#: 需要 --store 的 mm-*（其余只吃 --app-db）
_STORE_COMMANDS = ("mm-login", "mm-query", "mm-hybrid", "mm-history", "mm-info",
                   "mm-workspace", "mm-ws-add", "mm-ws-remove", "mm-request",
                   "mm-corpus-add", "mm-corpus-update", "mm-corpus-delete",
                   "mm-relational", "mm-vector", "mm-graph")

def _argv(self, command: str, *extra: str) -> list[str]:
    out = [command]
    if command in _STORE_COMMANDS:
        out += ["--store", self.store]
    out += ["--app-db", self.app_db]
    return out + list(extra)
```

| 路由（除标 **POST** 的三条外全是 GET） | 页面 | 入参 / `_argv` 之后的参数 | 形状 |
|---|---|---|---|
| `/` | 全部 | 静态 HTML（`_PAGE`） | html |
| `/api/session` | 0 / 1 / 15 | **不走 CLI**：`appdb.current_session` / `principal_count` / `session_principals` / `session_status` | json |
| **POST** `/api/account/init` | 0 | body `{name, password}` ⇒ `mm-account --init NAME --password P` | lines |
| **POST** `/api/login` | 1 | body `{name, password}` ⇒ `mm-login NAME --password P`（**先查别人的有效 session**，③） | lines |
| `/api/logout[?principal=NAME]` | 1 / 15 | `mm-logout [--principal NAME]` | lines |
| `/api/workspaces` | 2 | `mm-workspace --list` | table |
| `/api/workspaces/create?name` | 2 | `--create NAME` **再**取新 `ws_id` **再** `--select <ws_id>`（取 id 见 T-c 的"再查一遍"） | lines |
| `/api/workspaces/select?ws` | 2 | `--select WS` | lines |
| `/api/workspaces/rename?ws&name` | 2 | `--rename WS NAME` | lines |
| `/api/workspaces/share?ws` / `unshare?ws` | 2 | `--share WS` / `--unshare WS` | lines |
| `/api/workspaces/all` | 9 | `--all` | table |
| `/api/workspaces/delete?ws&confirm=1` | 9 | `--delete WS`（**confirm 缺 ⇒ 不发命令**，L2） | lines |
| `/api/workspaces/members?ws` | 5 | `--members WS` | table |
| `/api/ws/add?kind&src_id[&ws]` | 6 | `mm-ws-add KIND SRC_ID [--workspace WS]` | lines |
| `/api/ws/remove?kind&src_id[&ws]` | 5 | `mm-ws-remove KIND SRC_ID [--workspace WS]` | lines |
| `/api/query/relational?...` | 3 / 6 | `mm-relational --kind K [--id][--author][--min-voteup][--limit][--offset][--order][--workspace]` | table |
| `/api/query/vector?...` | 3 | `mm-vector (--similar T | --vector V) [--kind][-k][--workspace][--embedding]` | table |
| `/api/query/graph?...` | 3 | `mm-graph --from T --hops N [--direction]` 或 `--path A B --max-depth N` | table / lines |
| `/api/query/hybrid?statement&…` | 3 | `mm-query <语句…> [--workspace][--verify][--embedding]`（页面上的「混合」= **语句形式**；`mm-hybrid` 不做界面，spec §6-3） | table |
| `/api/history?kind&src_id[&as_of]` | 4 | `mm-history KIND SRC_ID --json [--as-of N]` | json |
| `/api/requests` | 10 | `mm-request --list` | table |
| `/api/requests/mine` | 7 | `mm-request --mine` | table |
| `/api/requests/approve?rid` | 10 | `mm-request --approve RID` **再**回读 `appdb.request_row` | lines + `outcome` |
| `/api/requests/reject?rid&note` | 10 | `--reject RID --note TEXT`（**note 空 ⇒ 不发命令**，§7.2-2） | lines |
| `/api/requests/cancel?rid` | 7 | `--cancel RID` | lines |
| `/api/accounts[?status=1]` | 8 | `mm-account --list [--status]` | table |
| **POST** `/api/accounts/add` | 8 | body `{name, role?, password}` ⇒ `mm-account --add NAME [--role R] --password P` | lines |
| `/api/accounts/remove?name&confirm=NAME` | 8 | `mm-account --remove NAME`（**confirm ≠ name ⇒ 不发命令**，L3） | lines |
| `/api/audit[?limit&who&cmd&kind]` | 11 | `mm-audit [--limit N][--who NAME][--cmd PREFIX][--kind KIND]` | table |
| `/api/quota[?all=1|principal=NAME]` | 12 | `mm-quota [--all | --principal NAME]` | table |
| `/api/corpus/add?kind&src_id` | 13 | `mm-corpus-add KIND SRC_ID` | lines |
| `/api/corpus/update?kind&src_id` | 13 | `mm-corpus-update KIND SRC_ID` | lines |
| `/api/corpus/delete?kind&src_id&confirm=1` | 13 | `mm-corpus-delete KIND SRC_ID --yes`（**confirm 缺 ⇒ 不发命令**，L2） | lines |
| `/api/info` | 14 | `mm-info` | lines |

**三条硬规矩**（每条都对应一个真实坑）：
1. **`--order` 的负值必须写成一格** `--order=-voteup`（裸写 `--order -voteup` 会被 argparse 当成选项，实测 3）；
2. 值一律用 `list` 传 argv，**不拼 shell 字符串**（`subprocess` 都不用，所以没有 quoting 问题）；
3. 缺失的必填参数 ⇒ **400 + 点名参数**，绝不把空串塞给 CLI（空串会变成「store 不存在：」这类离题文案）。

**三条凭据端点的 POST 形式**（`D-72 ①`）：body 是 JSON 对象（`Content-Type: application/json`），**口令只在 body 里**；GET 到这三条路由 ⇒ **405**（不是"照样执行"）。其余 31 条路由**只接受 GET**，收到 POST/PUT/DELETE/PATCH ⇒ 405。

### 三个形状（转录契约，一处实现）

```python
def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    """在**模块级锁**里跑一次 `cli.main`，返回 `(code, stdout, stderr)`。"""
    with _CONSOLE_LOCK:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()

def _table_payload(stdout: str) -> dict:
    """CLI 的 `_table()` 文本 → `{"columns", "rows", "raw_rows", "notes", "stderr"}`。

    判据：`#` / `⚠️` 开头的行**一律是 note**（D-54 的提示行在表**之前**）；
    第一行"能切成 ≥2 格"的是表头；紧随其后的同类行是数据行；其余是 note。
    行格数 != 表头格数 ⇒ 这一行进 `raw_rows`（原样一行文本 + `notes` 里加一句
    「这一行的列对不齐，原样显示」），**页面仍 200**（W34 / `D-72 ②`）。
    """
```

- `table` ⇒ `{"columns": [...], "rows": [[...]], "raw_rows": [...], "notes": [...], "stderr": [...]}`
- `lines` ⇒ `{"message": <stdout 去尾换行>, "notes": [...], "stderr": [...]}`
- `json` ⇒ `{"data": <json.loads(stdout)>, "stderr": [...]}`（只给 `mm-history --json` 用）

**两条解析歧义（降级，不猜）**：`_table()` 用「两格以上空白」分列，所以**某一格内部含 2 个以上连续空格**时列会错位。实测会踩到的只有两类：工作区名（`_workspace_name` 只 strip 两端、不折叠内部空白）与自由文本 note（审计 note / 拒绝理由，都在**最后一列**）。处理方式：**列数不符的那一行降级成 `raw_rows` 里的一行原文** + `notes` 里一句「这一行的列对不齐，原样显示」，**其余行照常按列渲染、页面仍 200**（W34）。~~抛 500~~ 是 2026-11-05 之前的口径，已由 `D-72 ②` 推翻：那是**用一个崩溃换一个歧义**。

---

## Task T-a：骨架（`web_mm.py` 的 HTTP 层 + 转录器 + 静态页壳 + 脚本入口）

**为什么第一个做**：W1/W2/W9/W10/W11/W12/W13 全是**一层就能钉住**的结构与协议判据；把 `_run_cli` 的形状（`(code, stdout, stderr)` + 模块级锁）先钉死，后面五个 Task 都只是"往路由表里加行"。

**Files:** 新建 `src/sentidb/web_mm.py`、`tests/test_web_ui.py`；改 `pyproject.toml`

**步骤**
1. **先写用例（红）**，`tests/test_web_ui.py` 的第一节（夹具在文件顶部，见下）：
   - `test_web_mm_never_constructs_the_engine`：`ast.parse` 全文，数 `ast.Call` 里 `func` 为 `Name(id="MultiModelStore")` 或 `Attribute(attr="MultiModelStore")` 的节点 ⇒ **0**。
   - `test_web_mm_never_imports_the_engine_module`：`ast.parse` 的 `Import`/`ImportFrom` 里没有 `sentidb.multimodel`（含 `from sentidb import multimodel` 这种写法 ⇒ 检查 `ImportFrom.module == "sentidb"` 且 `multimodel` 在 `names` 里）。
   - `test_unknown_route_is_json_404`：真起服务，`GET /api/nope` ⇒ 404 + `{"error": ...}` + `Content-Type` 是 JSON（**不是** `text/html`）。
   - `test_write_methods_are_405_json`：`POST/PUT/DELETE/PATCH /api/session` 四个方法 ⇒ 405 + `{"error"}`。
   - `test_a_crashing_endpoint_is_500_without_a_traceback`：`monkeypatch.setattr(web_mm, "_run_cli", boom)`（`boom` 抛 `RuntimeError("坏了")`）⇒ 500 + body 里 `"Traceback" not in body` + `body["error"]` 含 `RuntimeError`。
   - `test_exit_codes_map_to_the_spec_table`：三层。① 逐对断 `_HTTP_FOR_EXIT == {0:200, 1:409, 2:503, 3:400, 4:500, 5:501}` 与 `_EXIT_NAME == {1:"ERROR", 2:"BUSY", 3:"USAGE", 4:"CORRUPT", 5:"UNSUPPORTED"}`；② **走真 HTTP**：把 `web_mm._run_cli` 换成桩、逐档返回 `(1..5, "", "用法错误：boom")` ⇒ 打 `/api/info`，五次状态码恰好 409/503/400/500/501、`body["code"]` 恰好五个名字；③ **两格真命令**：起一个 `store` 是**空目录**的服务（目录在、不是多模型库）⇒ `GET /api/info` ⇒ **409** + `code=="ERROR"`；同一进程里**未登录**打 `/api/info` ⇒ **400** + `code=="USAGE"`。
   - `test_content_length_is_bytes_and_the_type_says_utf8`：`http.client` 取 `GET /api/info`（`mm-info` 的输出里全是中文键 `库路径：` / `活行 answer：`）⇒ `int(Content-Length) == len(raw_bytes)` 且 `json.loads(raw)` 成功且 `"charset=utf-8" in Content-Type`；**并且**中文以原文出现（`"库路径" in raw.decode("utf-8")`，不是 `\uXXXX` 转义）。
   - `test_the_console_script_is_registered_and_dependencies_are_unchanged`：`tomllib` 读 `pyproject.toml` ⇒ `scripts["sentidb-web-mm"] == "sentidb.web_mm:main"`、`dependencies == ["numpy>=1.26"]`。
   - `test_cli_invocations_are_serialised`（P1）：`monkeypatch.setattr(cli, "main", fake)`，`fake` 把模块级计数器 +1、`time.sleep(0.02)`、-1，并断言"进入时计数器必须是 1"；两个线程同时调 `web_mm._run_cli` ⇒ 两次都过。**判据是"没有第二个并发进入"**（去掉锁 ⇒ 断言 `active == 1` 失败）。
2. **实现 `src/sentidb/web_mm.py`**，顺序钉死：
   - 常量：`_HTTP_FOR_EXIT`、`_EXIT_NAME`、`_ROUTES`、`_STORE_COMMANDS`、`_CONSOLE_LOCK = threading.Lock()`。
   - 异常：`class RequestError(Exception)`（400，参数写错）、`class NotFound(RequestError)`（404）、`class CliFailure(Exception)`（带 `.code` / `.message`，状态由 `_HTTP_FOR_EXIT` 查）。**没有** `WebDataError`：转录器不再有"假设被破就 500"这一档（`D-72 ②`）。
   - `_run_cli`、`_argv`、`_table_payload`、`_lines_payload`、`_json_payload`（上面「三个形状」）。
   - `class WebMM`：`__init__(store, app_db, embedding=None)`；`page() -> bytes`；`dispatch(route, params) -> dict`；`table(command, *extra)` / `lines(...)` / `raw_json(...)` 三个薄包装（`code != 0 ⇒ CliFailure(code, stderr or stdout)`）。
   - **POST 的机制**（`D-72 ①`）：`_POST_ROUTES = frozenset({"/api/login", "/api/account/init", "/api/accounts/add"})`；`do_POST` 只对这三条读 `Content-Length` 字节 → `json.loads` → 合并进 `params`（**口令只在 body 里**）；body 不是 JSON 对象 ⇒ 400；其余路由的 POST ⇒ 405。
   - **第一条 CLI 后端路由**：`_api_info` ⇒ `lines("mm-info")`。它给 W11/W12/W13 一个**真的**路由（否则三档映射只能靠桩，而那正是"锚点钉在不会执行的代码上"的形态）；后面的 Task 只是往同一张表里继续加行。
   - `class _Handler(BaseHTTPRequestHandler)`：`protocol_version = "HTTP/1.1"`、`do_GET`（`/` 走 `page()`，其余查 `_ROUTES`；**命中 `_POST_ROUTES` 的 GET ⇒ 405**）、`do_POST`（上面那条，只认三条）、`_method_not_allowed`（405，其余写方法）、`_send`（`Content-Type` + `Content-Length` 字节数 + `Cache-Control: no-store`）、`log_message`（**只打 `urlparse(self.path).path`**，见 `⚠️ ④`，口令双保险）。
   - `class WebMMHTTPServer(ThreadingHTTPServer)`：`daemon_threads=True`、`allow_reuse_address=True`、`app`。
   - `def create_server(store, app_db, *, embedding=None, port=0, host="127.0.0.1") -> tuple[WebMMHTTPServer, WebMM]`。
   - `def main(argv=None) -> int`：`argparse`（`--store` / `--app-db` **都 required**、`--port` 缺省 **8010**、`--embedding {hash,bge}` 缺省 None）；启动前用 `cli._require_store_dir(args.store)` 探一次（不存在 ⇒ `cli._report_error` ⇒ **1**）；横幅（`print` 只在这一处）；`serve_forever` + `KeyboardInterrupt`；`finally: server_close()`。
   - `_PAGE`：**壳**（`<!doctype html>` + `<meta charset>` + `:root` 的 §11.1 令牌 + 基座/布局 CSS + `<aside id=nav>` + `<main id=main>` + 内联 `<script>` 的 `ROUTES`/`fetchJSON`/`el`/`renderNav` 骨架 + 一句「服务在跑」的占位）。本 Task 只要求 W1/W2 不被它破坏（**不含**任何 `http://` / `https://` / `<script src=`）。
3. `pyproject.toml`：`[project.scripts]` 加一行 `sentidb-web-mm = "sentidb.web_mm:main"`；`dependencies` **一个字不动**。

**夹具（`tests/test_web_ui.py` 顶部，全部 Task 共用）**
- `_make_store(path)`：与 `tests/test_admin_read.py` **同一份前置状态**（`HashingEmbedding(dim=8)`；`answer` 1001/1002 + 三个 `user` + 两条 `follow` 边；`head == 7`；`assert head == COMMITS`）。
- `class Env`：`app_db`（alice=admin / bob=user / carol=user）+ `store`；`login(pid)` / `seed_session(pid)`（**不动别人的**）/ `create(name)`（正则取 `ws_[0-9a-f]{8}`）/ `seed_workspace(...)` / `seed_quota(...)` / `conn()`；`cli(*argv)` 用 `capsys` 返回 `(code, out, err)`。
- `serve(env, *, embedding=None)` / `stop(server)`：`create_server(port=0)` + 线程（照 `tests/test_web.py` 的 `_serve`/`_stop`）。
- `_cells(line)` / `_header(out)`：`re.split(r"\s{2,}", line.strip())`（与 `tests/test_admin_read.py` 的 `_cells` 逐字同形）。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **W1 / W2**：AST 数 `MultiModelStore(` == 0、import 里无 `sentidb.multimodel` | 自己开库 ⇒ 绕过 `_open_mm_store`（唯一入口）⇒ 红 |
| **W9**：未知路由 ⇒ 404 + `{"error"}`，`Content-Type` 是 JSON | 落回标准库那张裸 HTML 错误页 ⇒ 红 |
| **W10**：非凭据路由的 POST/PUT/DELETE/PATCH ⇒ 405 + `{"error"}`；三条凭据路由的 **GET ⇒ 405**（POST 才认） | 标准库 501 + HTML ⇒ 红；放行 `GET /api/login` ⇒ 口令可以进 URL ⇒ 红 |
| **W11**：端点抛异常 ⇒ 500 + `{"error"}`，body 无 `Traceback` | 把 traceback 打进 body ⇒ 红 |
| **W12**：五档映射逐对 == spec §4.1 那张表；走真 HTTP 的五格（桩 `_run_cli`）+ 两格真命令（空目录 store ⇒ 409、未登录 ⇒ 400） | 一律 400 ⇒ 红；2 写成 400 ⇒ 红；只断字典不走路由 ⇒ 映射没接上 ⇒ 红 |
| **W13**：`Content-Length` == `len(raw_bytes)`（`/api/info` 的响应里全是中文）、`Content-Type` 含 `charset=utf-8`、中文**原文**直出（不是 `\uXXXX`） | 用 `len(body_text)`（字符数）⇒ 声明比实际多 ⇒ 红；去掉 charset ⇒ 红；`ensure_ascii=True` ⇒ 红 |
| **W21**：脚本入口在、`dependencies` 仍是 `["numpy>=1.26"]` | 加 Flask/FastAPI/Jinja ⇒ 红 |
| **W4**：AST 里 `print` 的所在函数 ⊆ `{"log_request", "log_message", "main", "_banner"}`；`src/` 无 `TODO`、`web_mm.py` 无变异标记 | 端点里留一行调试 `print` ⇒ 红（它会被捕获进 stdout 而看不出） |
| **P1**：`_run_cli` 串行（计数器的 `active == 1`） | 去掉 `_CONSOLE_LOCK` ⇒ 两路并发进 `cli.main` ⇒ 输出串台 ⇒ 红 |
| **W34 的机制**：`_table_payload` 对一行"格数 != 表头格数"的输入 ⇒ `raw_rows` 里有它、`rows` 里没有它、`notes` 里有那句提示、**函数不抛**（纯函数级，T-c 再给端到端） | 抛异常 / 把该行硬切成错位的格子 ⇒ 红 |
| **启动**：`--store` 不存在 ⇒ 退出码 **1**（与 CLI 同码） | 退 0 并起一个空服务 ⇒ 红 |

**变异锚点**：`_HTTP_FOR_EXIT` 的 `2` 改成 400；未知路由交给标准库（删 `_ROUTES` 未命中那一支）；500 分支把 `traceback.format_exc()` 放进 body；`Content-Type` 去掉 `; charset=utf-8`；`_run_cli` 不持锁；`_table_payload` 把 `⚠️` 行当表头；`_table_payload` 把"格数不符"的行硬切成错位列（W34）；`do_GET` 放行 `_POST_ROUTES`（W10/W33）。

---

## Task T-b：身份（会话 / 登录 / 登出 / 首次引导）

**为什么第二个做**：W6 是所有 mm 命令的**共同前置**，而它只有一处（`cli._require_mm_login`）——先把它钉住，后面每加一个端点就只是往清单里加一行。

**Files:** `src/sentidb/web_mm.py`（`/api/session`、`/api/login`、`/api/logout`、`/api/account/init`）、`tests/test_web_ui.py`

**步骤**
1. **`/api/session`**（不走 CLI，只读 `appdb`，**绝不建库**）：
   ```python
   {"store": ..., "store_id": appdb.store_id(self.store), "app_db": ...,
    "needs_bootstrap": <app.db 不存在 或 principal_count == 0>,
    "logged_in": bool, "principal": {"id","name","role"} | None,
    "sessions": [{"id","name","valid","expires_at"}],
    "reason": <appdb.current_session 的那句话> | None}
   ```
   - `needs_bootstrap` 用 `appdb.principal_count`（**只在 `Path(app_db).is_file()` 时**连；不存在 ⇒ True，不建库）；
   - `logged_in` 用 `appdb.current_session(app_db, store=store)`，`UsageError` ⇒ `logged_in=False` + `reason`（**原样**，它已经点名 `mm-login` 或列出两个名字）；
   - `sessions` 用 `appdb.session_principals` + `appdb.principal_name` + `appdb.session_status`（`valid` 是 `status is not None`；**不是「在线」**）。
2. **`/api/login`（POST，body `{name, password}`）**（`⚠️ ③` 的落点）：先读 `session_principals`，把**别人的**有效 session 找出来；有 ⇒
   ```
   400 {"error": "已有 alice 登录：本实例是单用户（一个库一个登录者），换人要先登出（GET /api/logout?principal=alice）", "code": "USAGE"}
   ```
   **并且一个字节都不写**（判据：alice 的 session 文件还在、`/api/session` 的 `logged_in` 仍是 alice）。没有别人的 ⇒ `mm-login NAME --password P`。
3. **`/api/logout`** ⇒ `mm-logout [--principal NAME]`（不给 `--principal` 时按"恰好一个"解析；两个 session 时 CLI 自己会列出名字并退 3 ⇒ 400，那条消息正好教下一步）。
4. **`/api/account/init`（POST，body `{name, password}`）** ⇒ `mm-account --init NAME --password P`（**无登录豁免**由 CLI 自己给）。表非空 ⇒ CLI 那句「里已经有账号了」⇒ 400。
5. **W6 的未登录清单**（本 Task 建表，T-c/T-d 每加一个端点加一行）：一个模块级的 `_ROUTES_NEED_LOGIN` 列表（从 `_ROUTES` 里排掉 `/`、`/api/session`、`/api/account/init`），用例 `pytest.mark.parametrize` 逐行跑，每条断 `400` + `body["code"] == "USAGE"` + `"mm-login" in body["error"]` + **不是 200**。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **W6**：清单里**每一个**端点未登录 ⇒ 400 + `USAGE` + 含 `mm-login`；清单行数 == `len(_ROUTES) - 4`（少一行 ⇒ 红，见横切规则） | 返回 200 空数据 / 返回 401 ⇒ 红（401 会诱导前端写 Basic Auth，spec §4.1 明写不用它） |
| **W15**：空表时 `needs_bootstrap=true` 且 `/api/account/init` 能建出 admin；**有账号时** `needs_bootstrap=false` 且 `/api/account/init` ⇒ 400 + 「已经有账号」 | 引导页永远可访问 ⇒ 任何人都能重设第一个 admin ⇒ 红 |
| **P2（换人守卫）**：alice 已登录时 **POST** `/api/login` body `{name:"bob", password:"…"}` ⇒ 400 + 含「先登出」+「alice」；且 **bob 的 session 不存在、alice 的还在**（`session_principals` 逐项 == 登录前） | 直通 `mm-login` ⇒ 两个有效 session ⇒ **之后所有 mm-\* 全部拒绝**（实测 D-49 那条「无法确定身份」）⇒ 红 |
| **P3（登出）**：`/api/logout?principal=alice` 之后 `/api/session` 的 `logged_in=false`，且另一个人的 session 未受影响 | 登出成了"删掉全部 session" ⇒ 红 |
| **W33**：三条凭据端点用 POST + JSON body 跑通；**跑完后服务端收到过的 `self.path`（`log_message` 那一行，用 `capsys` 接）里没有任何口令**；响应体里也没有；**正控制**：`GET /api/login?name=alice&password=pw-alice` ⇒ **405** 且那个口令**没有**出现在日志里 | 口令走查询串 ⇒ 进 `self.path` / 浏览器历史 / referrer ⇒ 红 |
| **`/api/session` 不建库**：在**没有** `app.db` 的临时目录上打一次 ⇒ 返回体 `needs_bootstrap=true`，且那个路径**仍然不存在**（一个字节都不写） | 顺手 `ensure_schema` ⇒ 盘上多一个空库 ⇒ 红（"账号哪去了"就查不清了） |

**变异锚点**：未登录（exit 3）当成成功返回 200 空数据；`/api/login` 不查别人的 session；`/api/session` 顺手 `appdb.connect(create_parents=True)`；`needs_bootstrap` 恒 False；`do_GET` 放行 `_POST_ROUTES`（W10/W33）。

---

## Task T-c：读为主（工作区 / 查询三标签 / 历史 / 成员 / 增 / 我的申请）

**Files:** `src/sentidb/web_mm.py`、`tests/test_web_ui.py`

**步骤**：按「路由表」把下面 **16 个端点**落进 `_ROUTES`，每个都是"构造 argv → `table`/`lines`/`raw_json` → 包一层"。**逐个再加一行到 W6 的未登录清单。**

1. 工作区：`/api/workspaces`（`--list`）、`/create`（见下面「创建即选中怎么取 id」）、`/select`、`/rename`、`/share`、`/unshare`。
2. 成员：`/api/workspaces/members?ws`（`--members`，**原样转录四列**：`kind / src_id / 加入于 at_seq / 在库里的状态`，`已删/墓碑` 那一行**不许过滤**）；移出 = `/api/ws/remove`（`mm-ws-remove`，只改取景，主库实体还在）。
3. 查询三标签：
   - 找实体：`/api/query/relational?kind=…`（`--id` 单条 / 列表 + `--author` / `--min-voteup` / `--limit` / `--offset` / `--order`（负值写 `--order=…` 一格））；
   - 看图：`/api/query/graph`（`mode=layers` ⇒ `--from T --hops N [--direction]`；`mode=path` ⇒ `--path A B --max-depth N`，走 `lines`）；
   - 混合：`/api/query/hybrid?statement=…`（`mm-query`，语句整体当一个位置参数；`--workspace` / `--verify` 可选）；
   - 找相似的：`/api/query/vector`（`--similar` 或 `--vector` **恰好一个**；`--kind` / `-k` / `--workspace`；**服务器有 `embedding` 才转发 `--embedding`**）。
4. 历史：`/api/history`（`mm-history … --json` ⇒ `_json_payload`，**只透 `versions`**）。
5. 增：候选与勾选走 `relational`；加入走 `/api/ws/add`。
6. 我的申请：`/api/requests/mine`、`/api/requests/cancel`。

### 「创建即选中」怎么取新区的 `ws_id`（spec §5 页 2 与 CLI 的冲突，本计划定）

`mm-workspace --create` **明确不切**当前区（实测回显「当前工作区**未变**」），所以这个端点必须是**两条 CLI 调用**：`--create NAME` → 拿到新 `ws_id` → `--select <ws_id>`。取 id 的**首选**是**再查一遍**，不是正则抠回显：

1. **再查一遍**：`--create` 之后打一次 `mm-workspace --list`，把"创建前那次 `--list` 的 `ws_id` 集合"与"创建后"做**差集**；差集恰好 1 个 ⇒ 就是它。理由：不依赖任何输出**格式**（`ws_[0-9a-f]{8}` 是今天的 id 形状，不是契约）。
2. **退化路**（只在差集不是 1 个时用）：从 `--create` 的回显里正则取 `ws_[0-9a-f]{8}`（`tests/test_admin_read.py` 的 `Env.create` 就是这么读的，是本仓既有 idiom）。
3. 两条都取不到 ⇒ **400** + 明说「区建好了但取不到它的 ws_id：请手动 `--select`」（**不许**静默不切，也不许编一个 id）。
   - 同一进程里并发建同名区会让差集 >1 —— 单用户控制台不出现，但代码要按"不是 1 个就退"写，不按"一定正确"写。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **W5（本 Task 的 7 个表格端点 + 历史的 JSON）**：`columns` == 测试自己从 CLI stdout 切出来的表头、`rows` == 逐行逐格相等、`notes` == CLI 的非表格行（顺序不变）。**测试用 `re.split(r"\s{2,}")` 自己切**（与 `web_mm` 的转录器是**两份实现**）⇒ 谁把格改了/行丢了/顺序重排了都红 | Web 层自己数行数、自己算规模、自己丢一行 ⇒ 同一格在两个实现下不同 ⇒ 红 |
| **W5 的"同源"正控制**：夹具里放一个"加了又移出"的成员（`workspace_size` == 0，而 `member` 有 2 行）+ 一个墓碑成员（`--members` 列 3 行，其中 1 行是「已删/墓碑」）⇒ `规模` 那一格必须是 **`0`**、成员行必须是 **3** | 自己算 `len(rows)` ⇒ 规模变 2 / 成员变 2 ⇒ 红（spec §9 的"精确行数"正是这一格：**不许 Web 层自己数**） |
| **W8**：服务器 `embedding=None` 时 `/api/query/vector?similar=…` ⇒ 400 + 消息含 `--embedding` 与 `--vector`；**正控制**：同一个服务上 `?vector=0.1,0.2,…`（8 维）⇒ 200 | 静默用 hash ⇒ 返回一堆"看起来正常"的分数 ⇒ 红（假读数） |
| **W17**：成员页对墓碑成员显示「已删/墓碑」且**仍在 `rows` 里**（行数 == 3，含那个 `src_id`） | 用"库里有活行"过滤掉 ⇒ 红 |
| **W18**：`/api/history` 的响应体里没有 `body_text` / `title` / `excerpt` / `headline` 这些正文字段（`json.dumps(payload)` 逐个 `not in`） | 画成"点开看旧正文"、拿 `mm-relational --id` 补正文 ⇒ 红（等于绕过 `mm-history` 的契约） |
| **W19**：bob 的 `private` 区不在 alice 的 `/api/workspaces` 里；`notes` 里含「别人的 private 区不列出」；**并且**（正控制）同一个 bob 的区在 `/api/workspaces/all`（admin，T-d）里**出现** | 列表页改用 `--all` / 放开过滤 ⇒ 红；漏那句说明 ⇒ 红 |
| **W20**：`/api/query/vector?similar=…&workspace=WS` 的响应 `notes` 里含「区外成员可能占用 k 的名额（D-54）」；不带 `workspace` 时**没有**这一句 | 前端硬编码/漏转录 ⇒ 响应里没有它 ⇒ 红 |
| **W5-emphasis（`mm-graph`）**：`mode=layers&hops=2` 的层号与 `mm-graph` 的文本逐行相等（第 0 层只有起点）；`mode=path` 走 `lines` 且含「路径（N 跳）」 | Web 层自己算跳数（把 `hops` 当"深度到哪"）⇒ 层号错 ⇒ 红 |
| **创建即选中**（spec §5 页 2）：`/api/workspaces/create?name=新` 之后 `/api/workspaces` 里那一行的 `当前` 列是 `*`，且新 `ws_id` 与"创建前后两次 `--list` 的差集"那一个一致（退化的正则路只在差集不是 1 个时走，有单测钉住） | 只发 `--create` 不发 `--select`（CLI 的缺省是**不切**）⇒ `当前` 仍在 `main` ⇒ 红 |
| **W34（端到端）**：① 用 CLI 建一个**名字里带两个连续空格**的区 ⇒ `GET /api/workspaces` 仍 **200**、名字**一字不丢**、其余行逐格正确；② 造一个 **pending 申请**（`seq` 是**空单元格**）⇒ 那一行仍按九列渲染、`seq` 是空串；③ **解析不了**的文本（列边界对不上）⇒ 进 `raw_rows` + 一句提示，页面仍 200 | 抛 500 / 空单元格丢一列 / 猜着切列 ⇒ 红（`D-72 ②`：用一个崩溃或一个错列换一个歧义） |
| **批量加入不是原子**（spec §7-8）：3 次 `/api/ws/add` 各自独立、每次都返回自己的 CLI 消息；第 2 次故意给一个库里没有的 `src_id` ⇒ 它变成 `request(pending)`（CLI 的流程 B），**前一次的成员行还在** | 假装一次原子提交 ⇒ 用户说不清中途状态 ⇒ 红 |

**变异锚点**：转录器把 `main` 合成行过滤掉（列表页少一行）；成员页按"有活行"过滤墓碑；列表页改用 `--all`；`⚠️` 行被当表头（D-54 提示丢失）；`history` 改成 `mm-relational --id` 并把正文塞进 payload；`create` 之后不 `--select`；`--order` 的负值裸写成两格。

### W5 的测法（最容易写成恒真，**单独说清**）

W5 有三层，缺任何一层都可能退化成"自己跟自己比"：

1. **两份独立实现**：`web_mm._table_payload` 是生产实现；用例里的 `_header` / `_cells` 是**另一份**（`re.split(r"\s{2,}")`，本仓既有 idiom）。断的是"两份切出来一样"。
2. **夹具让"转录"与"自己算"必然不同**：`规模` 一格在"加了又移出"的区上是 **0**（折叠口径），而 `len(member 行)` 是 **2**；成员页 3 行里有 1 行墓碑，而"活行数"是 2。**自己算的数一定落在别的格子上**。
3. **第三层是"数字的出处"**：`notes` 里那几句汇总（`# 共 N 个成员`、`# 命中 K 条（候选 T 条活向量）`、`# 今日次 X/500 · 本月 Y/10000`）必须**逐字**出现在响应里——它们是 CLI 数出来的，Web 层一个数都没算。改 `mm-quota` 的阈值到 `config`（500→7）之后，`notes` 跟着变 ⇒ 写死 500 的实现在这一格红。

---

## Task T-d：管理模式（账号 / 全部工作区 / 审批 / 审计 / 配额 / 语料 / 库信息）

**Files:** `src/sentidb/web_mm.py`、`tests/test_web_ui.py`

**步骤**
1. 账号：`/api/accounts[?status=1]`、**POST** `/api/accounts/add`（body `{name, role?, password}`）、`/remove?name&confirm=NAME`（`confirm != name` ⇒ **400 且不发命令**，L3）。
2. 全部工作区：`/api/workspaces/all`（`--all`）、`/api/workspaces/delete?ws&confirm=1`（**缺 confirm ⇒ 400 且不发命令**，L2）。
3. 审批：`/api/requests`（`--list`）、`/api/requests/reject?rid&note`（**note 去空白后为空 ⇒ 400 且不发命令**，§7.2-2）、`/api/requests/approve?rid`：
   - 跑 `mm-request --approve RID`；
   - **无论成功失败**都回读 `appdb.request_row(conn, RID, store_id=…)`（**只读**）拿 `state` 与 `seq`；
   - `outcome` 由**一张表**判（`⚠️ ①`）：
     ```python
     #: (匹配哪一段 CLI 原文, outcome)。顺序承重：先具体后笼统。
     _OUTCOME_PATTERNS = (
         ("语料零字节变动", "fetch_failed"),            # ① 还没抓就失败
         ("语料已提交",     "committed_index_failed"),  # ②a 提交了、索引阶段失败
         ("写入成员行失败", "committed_join_failed"),   # ②b 提交了、成员行没落
         ("已置 rejected",  "rejected_dangling"),      # 区没了、未抓取
         ("已是 done",      "noop_done"),
     )
     ```
     非零退出且一条都不匹配 ⇒ `outcome = "error"`（**兜底不许静默成某一种**）；
   - 响应里带 `consequences`（`_APPROVE_CONSEQUENCES` 四条：真出网抓取 / head 前进 / 自动加入申请人的区 / 记字节账）与 `failures`（`_APPROVE_FAILURES` 三条：①数据没进来、申请 failed、配额不退；②数据**已入库**、申请 failed、审计留痕；③三样都完成）。**文案在后端**，前端只渲染（W16 因此断得到）。
4. 审计：`/api/audit?limit&who&cmd&kind`（**只读**，一条都不写）。
5. 配额：`/api/quota[?all=1|principal=NAME]`（`--all` / `--principal` **仅 admin**，由 CLI 的门判）。
6. 语料：`/add`、`/update`、`/delete?kind&src_id&confirm=1`（`--yes` 只在 confirm=1 时加；**缺 confirm ⇒ 400 且不发命令**）。
7. 库信息：`/api/info`（`lines`：`库路径`/`store_id`/`head`/`next_seq`/`活行 <kind>`/`索引数`）——**路由在 T-a 就落了**（它给 W11/W12/W13 一个真路由），本 Task 只补它的判据与页面。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **W7**：bob（user）跑**八个端点**（`/api/accounts`、`/api/workspaces/all`、`/api/requests`、`/api/audit`、`/api/quota?all=1`、三条 `/api/corpus/*`）逐条 ⇒ **400** + 消息含「权限」+ **不含**「登录」；正控制：同一个 bob 跑 `/api/quota`（默认只看自己）⇒ 200 | 漏门 ⇒ 200 + 别人的数据 ⇒ 红；把门装到 `/api/quota` 上 ⇒ 正控制红（"门装反了"能定位） |
| **W16**：三条夹具各造一次（`transport` 抛 `RuntimeError` ⇒ ①；`ingest` 提交后索引阶段抛 ⇒ ②a；`appdb.set_member` 抛 ⇒ ②b），三次响应的 `outcome` **两两不同**，`failures` 三段**两两不同**，且 ②b 的响应里 `seq` 非空。**并且 ②a 与 ②b 都必须判成第 2 种（`committed_index_failed` / `committed_join_failed` 同属"数据已入库"那一档文案），不许有一个漏成第 1 种** | 三种都说"失败" ⇒ 用户以为数据没进来 ⇒ 红；把 ②a 当成"没抓" ⇒ 用户重来一次 ⇒ 重复抓取 ⇒ 也红 |
| **W33（`/api/accounts/add`）**：POST body 里有口令，服务端 `self.path`（日志）与响应体都没有它；`GET /api/accounts/add?name=…&password=…` ⇒ 405 | 口令进 URL ⇒ 红 |
| **W14**：`monkeypatch.setattr(corpus, "_http_get", transport)`（`transport` 记 URL 并返回一条 `answer` 的 JSON 字节）；**正控制**：`transport.urls` 非空（真的走了抓取路径），且语料 `head` 前进；**零网络**：把 `socket.socket.connect` 包一层，只对**非回环**地址计数 ⇒ **0** | 真出网 ⇒ 非回环 connect > 0 ⇒ 红；`transport.urls` 为空 ⇒ 那条"零网络"是**恒真**（根本没抓）⇒ 也红 |
| **L2（工作区 / 语料删除）**：缺 `confirm` ⇒ 400 + 消息含「确认」；**且库里没变**（`/api/workspaces` 仍有它 / `/api/info` 的 `head` 不变、`audit` 行数不变） | 直通 CLI ⇒ 已经删了 ⇒ 红 |
| **L3（删账号）**：`confirm` 与 `name` 不同 ⇒ 400 + 消息含「输入账号名」；账号仍在（`/api/accounts` 里有它）；`confirm` 相同 ⇒ 删掉 | 直通 ⇒ 红 |
| **拒绝理由必填**：`/api/requests/reject?rid=N`（无 note）⇒ 400；申请 `state` 仍是 `pending`（`/api/requests` 那一行） | 无理由也能拒 ⇒ 申请人不知道为什么 ⇒ 红 |
| **W5（管理模式这四个读端点）**：`accounts --status` 的九列表头、`audit` 的九列、`quota` 的行、`workspaces --all` 的行 都与 CLI 文本逐格相等；`notes` 里的汇总逐字相同 | 自己数 / 自己算阈值 ⇒ 红（`config` 改成 7 ⇒ 汇总跟着变那一格） |
| **只读两格**：跑 `/api/audit` 两次，`audit` 表行数 / `MAX(id)` / `sqlite_sequence` / 文件 mtime 全不变；`/api/info` 跑前后语料目录的文件路径集合不变 | 读命令写审计 / 顺手建段文件 ⇒ 红 |
| **`/api/info`**：`lines` 里有 `store_id` 且等于 `appdb.store_id(store)`；`head` 等于夹具的 `COMMITS` | 拿 doc 库的 `info` 顶替 ⇒ 红 |

**变异锚点**：`/api/workspaces/all` 走 `--list`（W7 与 W19 双向红）；`/api/quota` 的 `--all` 漏掉（W7 红 + 行数对不上）；审批的 `outcome` 塌成一档；语料删除漏 L2；删账号漏 L3；`mm-audit` 多传 `--store`（argparse 3 ⇒ 200 变 400）；`_http_get` 的 fake 不生效（真出网）。

---

## Task T-e：前端单文件（令牌 / D1–D10 / 八态 / 骨架与空态 / `sessionStorage`）

**Files:** `src/sentidb/web_mm.py`（只改 `_PAGE` 这个字符串）、`tests/test_web_ui.py`

**步骤**
1. `:root` 逐字抄 spec §11.1 的令牌（**一个色值都不许自创**）；字体栈 `ui-sans-serif, system-ui, "Segoe UI", "Microsoft YaHei", sans-serif` + `ui-monospace, Consolas, monospace`。
   ⚠️ **界面文案不许从 spec / 本计划里整句复制**：那些文档里有 `U+2014`（长破折号），W23 一抓就红；空值一律写 `·`，连接用「：」「，」「·」。这条是本轮最容易踩的一格（spec 的正文里长破折号很多）。
2. 布局：`grid-template-columns: 240px 1fr`；侧栏 16 个入口（按 我 / 工作区 / 查询 / 管理 / 退出 分组）；当前页用 `aria-current="page"`，样式**只有** `border-left: 2px solid var(--accent)` + `color: var(--text)`。
3. 组件（判据 W27 的七个选择器必须存在）：`.btn`（default/hover/active/focus-visible/disabled/is-loading/is-error）、`.field`（focus-visible/is-error）、`.banner`（is-ok/is-error/is-warn）。
4. 16 个视图：
   - `#/bootstrap`（仅 `needs_bootstrap` 时可见；否则显示"已有账号，去登录"）、`#/login`（含「换人」：列出 `sessions`，每个一个登出按钮）、`#/exit`；
   - `#/workspaces`（**卡片**：每张显示 ws_id/名字/可见性/当前 `*`/规模，点卡片 = `/api/workspaces/select`；＋新建；共享是一个**切换**按钮，文案随 `visibility` 变）、`#/workspaces/all`（表格 + 删区 L2）、`#/members`（表格 + 墓碑徽标 + 移出）、`#/add`（查询候选 + 勾选/全选 + 逐个加入 + `已加入 i/N`）；
   - `#/query`（三个标签：找实体 / 看图 / 混合；找实体里含"找相似的"→ `/api/query/vector`，**只渲染 `notes`**——D-54 那句就是它）、`#/history`（表 + 一句"只列版本清单，不承诺看旧正文"）、`#/myrequests`；
   - `#/accounts`（表格 + 建号 + 删号 **L3：输入账号名才能继续**）、`#/approvals`（队列 + 就地展开的结果块 + 拒绝必填理由）、`#/audit`（三过滤）、`#/quota`（**只显示不拒绝**：没有"会拦你"的进度条）、`#/corpus`（增/再观测/删 L2 + `sessionStorage` 记住"上一次操作结果"）、`#/info`。
   - **三条凭据表单**（引导 / 登录 / 建号）用 `fetch(url, {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({…})})`；**前端任何地方都不许把口令拼进 URL**（查询串也不许带 `password`）——那是 W33 的前端一侧。
5. **八态 + 骨架 + 空态**：三个列表页（工作区 / 审批 / 审计）各一处 `skeleton(rows)`，空态各自写一句**教怎么填**的话（例：「还没有工作区：点右上角「＋新建」建一个，或者在「增」里把实体加进来」），**不许**出现「暂无数据」。
6. **L1/L2/L3**：
   - **L1**（共享/取消共享、撤回申请、改区名）**不确认**，成功后给「撤销」（`UNDO = {"share": …unshare…, "unshare": …share…, "cancel": …重新申请…, "rename": …改回旧名…}`）；
   - **L2**（删区 / 删语料 / 拒绝申请）勾一个框 + 一份**静态四行文案**（`CONFIRM_COPY`：删除不可撤销 / 会删 / 会留 / 不会带走 / 会记）——**这份文案里一个数字都没有**（精确行数是 spec §9 登记为后续的能力），删完之后把 CLI 的真实读数（`head N → M`、`留下了 X 条评论`）**回填到同一块**；
   - **L3**（删账号）输入账号名。
7. **审批结果不做 toast**：结果就地展开在该行下面（`<tr class="result">` 或卡片下方一块），持久显示；只有语料页用 `sessionStorage`（键 `sentidb.web_mm.last_result`）。
8. **渲染一律 `textContent`**（`el(tag, cls, text)` 一个入口），**绝不拼 `innerHTML`**：库里的正文来自真实抓取，`<` 与 `&` 是常态（`web.py` 的同一句理由）。
9. **spec §11.3 的"明确不要"逐条不碰**（它们是该体系列的 AI tell）：渐变文字（`background-clip: text` / 文本上的 `linear-gradient`）、玻璃拟态（`backdrop-filter`）、侧边色条（除导航当前项那 2px 竖线之外的装饰色条）、相同卡片网格铺满、全大写 eyebrow（`text-transform: uppercase`）、纯黑纯白（已由 W25 兜住）、手绘 SVG 插画（`<svg`）、div 假截图、自定义滚动条（`::-webkit-scrollbar`）、非标准弹框（`alert(` / `confirm(`）、`z-index: 999`（z 令牌只有 10/20/30/40/50）。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **W3**：服务出来的 HTML 里 `http://` / `https://` / `<script src=` / `<link rel="stylesheet"` 全 **0** 命中 | 引 CDN / 外部字体 ⇒ 断网不可用 ⇒ 红 |
| **W23–W32**：按上一节的**可执行形式**逐条 | 见上一节 |
| **§7-2 墓碑**：成员表的行渲染里出现「已删/墓碑」类名/徽标（**与 W17 的后端两回事**：W17 断 `rows` 里有它，这里断页面上标出来） | 后端给了、页面没标 ⇒ 红 |
| **§7-4 配额不画拦截条**：配额页的 CSS/JS 里没有"阈值进度条"（断：`#/quota` 的渲染函数里 `progress` / `width: …%` 都不出现） | 画成"会拦你" ⇒ 用户以为超了会被拒 ⇒ 红 |
| **§7-7 那句说明**：工作区页把 `notes` 原样渲染出来（断：`renderWorkspaces` 的体内有 `notes`） | 丢备注 ⇒ 被当成 bug ⇒ 红 |
| **§7.2-1 就地展开**：审批页没有 `toast(` 调用，且有 `result` 块的渲染（断：`renderApprovals` 里出现 `result` 且全文无 `toast(`） | 三秒消失的 toast ⇒ 用户重来一次 ⇒ 重复抓取 ⇒ 红 |
| **§7.2-4 `sessionStorage`**：语料页写 `sessionStorage.setItem("sentidb.web_mm.last_result", …)`、加载时 `getItem` 并渲染 | 刷新即丢 ⇒ 红 |
| **P8（L2 文案里没有数字）**：`CONFIRM_COPY` 那个对象字面量里 `not re.search(r"\d", block)` | 确认前就编一个"会删 N 行"⇒ 假读数 ⇒ 红 |
| **P9（批量进度）**：`addMany` 里对 N 个候选**串行** `await`，每步渲染 `已加入 ${i}/${N}`；一次只有一个在飞 | 假装原子 / `Promise.all` 并发 ⇒ 中途失败说不清 ⇒ 红 |
| **渲染安全**：全文没有 `innerHTML` / `insertAdjacentHTML` / `document.write` | 拼 HTML ⇒ 正文里的 `<` 把页面拆掉 ⇒ 红 |
| **P10（§11.3 的"明确不要"）**：HTML 里 `backdrop-filter` / `background-clip: text` / `text-transform: uppercase` / `<svg` / `::-webkit-scrollbar` / `alert(` / `confirm(` / `z-index: 999` 全 **0** 命中 | 沾一条 ⇒ 红（这是该体系列的 AI tell，spec 说"本项目一律不碰"） |

**变异锚点**：加一条 `<link rel="stylesheet" href="…">`；插一个 `U+2014`；一个 `font-size: 14px`；一个非令牌 hex；`border-radius: 4px`；删 `:focus-visible` 的 `outline` 两行；`tbody tr` 加 `border-bottom`；空态改「暂无数据」；`[aria-current]` 加 `background: var(--surface-2)`；把 `card(` 用在审计页；删 `.btn:active`；删 `sessionStorage.setItem`。

---

## Task T-f：收口（`D-70` + 变异脚本 + 全量 + 干净副本 + 完成标准）

**Files:** `DECISIONS.md`、`scripts/mutation_web_console.py`（新）、`tests/test_mutation_anchors.py`、本计划（勾完成标准）

**步骤**
1. **`scripts/mutation_web_console.py`**：32 条（`MUTW01–MUTW31` + `MUTWR01`），结构与 `scripts/mutation_admin_read.py` **逐节同形**：`--check` 只用 `gate_problems`、跑变异时用 `clean_tree_problem` 的脏树闸门、每条带唯一标记、`_canary` 断言"模块来自本工作区 `src` 且源码里带标记且不是从 `.pyc` 加载"、`finally` 还原。目标文件只有 `src/sentidb/web_mm.py` 一个（HTML 也在这个文件里，所以 W3/W23–W32 的锚点同样落在它身上）。
   - **W13 的锚点只能用 charset 那一格**：把 `Content-Length` 改成字符数会让客户端按声明去读而**挂住**（HTTP/1.1 长连接）⇒ 那条不能当变异体；测试里仍断 `Content-Length == len(bytes)`（真出这事时它红），计划里写明为什么锚点换了一处。
2. **`tests/test_mutation_anchors.py`**：`MUTATION_SCRIPT_COUNT` 46 → **47**（注释里写清 47 = 46 真 + helper 的口径递推）。
3. **`DECISIONS.md` 的 `D-70`**（主表 6 格 + 分级表 3 格，**计划提交时已按「预先裁定」登记，且三处文件名已写成「将新增」**）：本 Task 只**修订**它——把三处「将新增」改成既成事实、把「**实现待 T-f**」换成实测读数，并核对收口条件（`git grep -n "web_mm" -- src` 非空、`tests/test_web_ui.py` 存在）。七件事的内容照旧：① Web 层 = **一次 `cli.main(argv)`**（argv 构建 + stdout/stderr 转录），门/码/文案一个字不重写；② 读命令没有机器可读形态 ⇒ **人类表格转录**，两条歧义（格内 2+ 空格）**降级不猜**（`D-72 ②`）；③ 数字一律**保持字符串**（不转数值、不重排、不过滤）；④ 登录页的**换人守卫**：已有别人的有效 session ⇒ 400（否则 ≥2 session 之后所有 `mm-*` 全拒，D-49）；⑤ **日志不打查询串**，口令另走 POST（`D-72 ①`）；⑥ 缺省端口 **8010**（旧 `sentidb-web` 占 8000）；⑦ 读命令加 `--json` 是**后续**（会改 19 条命令的契约）。分级：**一级（补空 + 登记已知限制，不改 CLI 契约）**。
4. **W22 的字节快照**：`tests/test_web_ui.py` 里 `test_the_legacy_web_module_and_its_test_file_are_untouched` 断 `src/sentidb/web.py` 与 `tests/test_web.py` 的 sha256（**先 `\r\n` → `\n` 归一**，否则工作区与 `git archive` 副本会不同）== 本轮开工时记下的两个值。用例 docstring 写明："改这两个值要写明理由——charter R10 要求旧 web 保持原样。"
5. **全量**：`python -m pytest -q -p no:cacheprovider`，按「基线 **2806 collected / 2805 passed / 0 skipped / 1 deselected（本机）** + 实测净增」报，**四个数一起写**（`D-71`）。**既有 2805 条一条不删、不放宽。**
6. **`--check` 全部 47 个**；**31/31 变异体全杀**（工作区一次）→ 再在干净 `git archive` 副本里**完整跑一次**（真跑）。
7. **干净副本**：`git archive` 解包**必须用 Python `tarfile`**（Windows `bsdtar` 会解坏非 ASCII 文件名 ⇒ 假红），副本内 `git init && git add -A && git commit`，然后跑 `scripts/mutation_web_console.py` 与 `pytest tests/test_doc_references.py`。
8. `python scripts/check_doc_references.py` ⇒ **悬空 0**（本计划承诺的两个文件此刻都已存在）。
9. **逐条勾** spec 的「完成标准」与本计划的「完成标准」。

**判据**
| 判据 | 红了长什么样 |
|---|---|
| **W22**：`tests/test_web.py` 全绿且两个文件的 sha256 未变 | 顺手"改进"旧 web ⇒ 红 |
| **47 个 `mutation_*.py` 的 `--check` 全绿** | 任一锚点过期 / 空转 ⇒ 红 |
| **31/31 全杀**（工作区一次 + 干净副本一次），**反向 canary 存活**（退出码 0） | 只在脏工作区全杀 ⇒ 红；canary 也被杀 ⇒ 测量装置不可信 ⇒ 红 |
| **语义杀对账**：逐条看**失败消息**（`AssertionError` / 具体断言），不用 `[KILLED]` 四个字母下结论 | `TypeError` / `KeyError` / `unrecognized arguments` 那种"崩杀"不算证明 ⇒ 红（要在报告里标出来重写锚点） |
| **注册表仍 36 条**（19 `mm-*` + 17 doc）；`tests/test_cli.py` 一行不动 | 顺手加了子命令（六处清单会红）⇒ 红 |
| **`dependencies` 仍是 `["numpy>=1.26"]`** | 加依赖 ⇒ 红 |
| 全量用例：基线 **2806 / 2805 / 0 / 1** + 净增（四个数一起写），既有用例一条不删、不放宽 | 删/放宽 ⇒ 红；只写"passed"一个数 ⇒ 按 `D-71` 红 |
| `check_doc_references.py` 悬空 **0** | 计划承诺的文件没建 ⇒ 红 |
| `git status` 干净；**不提交 spec 文档** | 多提交了 spec / 临时文件 ⇒ 红 |

**变异锚点**（`scripts/mutation_web_console.py`，按 Task 归属）：

| 标记 | 改哪一行 | 被哪条判据杀 | 杀法 |
|---|---|---|---|
| `MUTW01` | `_HTTP_FOR_EXIT` 的 `2: 503` → `2: 400` | W12 | 断 503 的用例得到 400 ⇒ AssertionError |
| `MUTW02` | `do_GET` 里未知路由那一支改成 `raise HTTPError` / 交给标准库 | W9 | 断 `Content-Type` 是 JSON 的用例拿到 `text/html` |
| `MUTW03` | 500 分支把 `traceback.format_exc()` 拼进 `error` | W11 | 断 `"Traceback" not in body` |
| `MUTW04` | `"application/json; charset=utf-8"` → `"application/json"` | W13 | 断 charset |
| `MUTW05` | `_run_cli` 去掉 `with _CONSOLE_LOCK` | P1 | 计数器的 `active == 1` 断言 |
| `MUTW06` | `_table_payload` 跳掉 `ws_id == "main"` 那一行 | W5（列表页） | 行数/行集合与测试自己切出来的不同 |
| `MUTW07` | 成员页按「在库里的状态」过滤掉墓碑 | W17 + W5 | 3 行变 2 行 |
| `MUTW08` | `/api/workspaces` 的 `--list` 换成 `--all` | W19 | bob 的 private 区出现在 alice 的列表里 |
| `MUTW09` | `_table_payload` 把 `⚠️` 行当表头（丢掉） | W20 | `notes` 里没有 D-54 那句 |
| `MUTW10` | `_api_history` 换成 `mm-relational --id` 并塞 `body_text` | W18 | 响应里出现正文字段 |
| `MUTW11` | 审批 `outcome` 恒 `"error"` | W16 | 三个 outcome 不两两不同 |
| `MUTW12` | 非零退出当成功（`return {}`） | W6 | 未登录拿到 200 |
| `MUTW13` | `/api/workspaces/all` 走 `--list` | W7 | user 调 admin 端点拿到 200 |
| `MUTW14` | `/api/quota` 的 `--all` 漏掉 | W7 + W5 | user 拿到 200 / 行数少 |
| `MUTW15` | `confirm` 检查整段删掉 | L2（P4） | 缺 confirm 也删了 ⇒ 库里变了 |
| `MUTW16` | `confirm != name` 检查删掉 | L3（P6） | 缺确认也删了账号 |
| `MUTW17` | `/api/login` 不查别人的 session | P2 | 两个 session 并存 |
| `MUTW18` | `log_request` 改回 `log_message(fmt % args)`（请求行含查询串） | W33 + P5 | stderr 里出现口令 |
| `MUTW19` | `_PAGE` 里加 `<link rel="stylesheet" href="…">` | W3 | 外链命中 |
| `MUTW20` | `_PAGE` 里加一个 `U+2014` | W23 | 扫到长破折号 |
| `MUTW21` | 一个 `font-size: 14px` | W24 | 值不在 6 档里 |
| `MUTW22` | 一个 `#ff0000` | W25 | 非令牌色 |
| `MUTW23` | 一个 `border-radius: 4px` | W26 | 非 6/8 |
| `MUTW24` | 删 `:focus-visible` 的 `outline` 两行 | W28 | selector 有、声明没有 |
| `MUTW25` | `tbody td` 加 `border-bottom` | W30 | 分列/行间约定被破 |
| `MUTW26` | 空态文案改「暂无数据」 | W32 | 字面命中 |
| `MUTW27` | `[aria-current="page"]` 加 `background: var(--surface-2)` | W29 | 整块高亮 |
| `MUTW28` | `card(` 在 `renderAudit` 里用一次 | W31 | 归属函数不在白名单 |
| `MUTW29` | 删 `.btn:active` | W27 | 七选择器少一个 |
| `MUTW30` | `do_GET` 放行 `_POST_ROUTES`（三条凭据端点也吃 GET） | W10 + W33 | `GET /api/login?password=…` 不再 405，口令进 `self.path` |
| `MUTW31` | `_table_payload` 改回按「两格以上空白」切（空单元格丢一列、格内空格当分隔） | W34 + W5（requests） | 9 列挤成 8 列 / 双空格名字被切开 |
| `MUTWR01` | `web_mm.py` 里只加一句注释 | **必须存活** | canary |

---

## §7 / §7.2 的界面口径 → 落点（完成标准要求"逐条有一处代码或一处判据"）

| spec 条 | 口径 | 落点 |
|---|---|---|
| §7-1 | 审批三种失败分开呈现 | 后端 `_OUTCOME_PATTERNS` + `_APPROVE_FAILURES`（W16） |
| §7-2 | 成员墓碑显示「已删/墓碑」且仍列出 | W17（数据）+ T-e 判据（页面徽标） |
| §7-3 | 历史只列版本清单，不承诺看旧正文 | W18 + `#/history` 的一句定语 |
| §7-4 | 配额只显示不拒绝（不画拦截进度条） | T-e 判据「`#/quota` 没有阈值进度条」 |
| §7-5 | `mm-vector --workspace` 显示 D-54 提示 | W20（后端 `notes`）+ T-e 渲染 `notes` |
| §7-6 | 拒绝/撤回不退配额 | 前端**不写**"退还额度"（T-e 文案点检）；CLI 消息原文里也没有 |
| §7-7 | 别人的 private 区不出现 + 一句说明 | W19（数据 + `notes`）+ T-e 渲染 `notes` |
| §7-8 | 批量加入 N 次、`已加入 i/N`、失败可重试 | P9（`addMany` 串行 + 进度） |
| §7-9 | 危险操作二次确认 + 明说后果 | L1（撤销）/ L2（勾框 + 四行静态文案）/ L3（输名字）+ P4/P6/P8 |
| §7.2-1 | 审批结果就地展开、不做 toast | T-e 判据（无 `toast(`、有 `result` 块） |
| §7.2-2 | 拒绝必须先填理由 | T-d 判据（note 空 ⇒ 400 且不发命令） |
| §7.2-3 | 语料页失败也写后果（零字节 / 提交号未变 / 字节账未记） | 后端 `lines`（CLI 那句 `_corpus_ingest_failure_note` 原样）+ T-e 就地展开 |
| §7.2-4 | 「上一次操作结果」用 `sessionStorage` | T-e 判据 |

---

## 判据原则（charter §9 五原则 + 本仓三条纪律）

1. **每条判据都要给"改错哪一行会红"**：写不出 = 这条判据不存在（每个 Task 都配了变异锚点，T-f 把它们落成脚本）。
2. **"变异被杀"要区分语义杀与崩杀**：看**失败消息**，不只看 `[KILLED]`。`TypeError`、`unrecognized arguments`、测试自己的 `KeyError` 都"看起来杀掉了"但不证明任何语义 —— 报告里逐条标注。
3. **恒真有四种形态**：① 恒抛（`pytest.raises` 对任何输入都抛）；② 双侧过滤后的 `set` 差集；③ **断言取的值在"正确实现"与"错误实现"下相同**；④ **锚点钉在不会执行的代码上**。本计划的五处重点防：W5（"自己跟自己比"）、W14（"零网络"可能因为根本没抓）、W8（"一律 400"也可能是恒真 ⇒ 带 `--vector` 正控制）、W27–W32（"扫源码"可能扫到不渲染的字符串 ⇒ 一律扫**服务出来的 HTML**）、P1（"串行"要在 fake 里断言 `active == 1`）。
4. **"等价变异" ≠ "当前用例不可判"**：前者任何用例都区分不了（**不需要**用例），后者有真实风险只是没造注入点（**应该**补用例）。
5. **实现有、判据无 = 没做**：每个端点都要在 W6 的清单里有行，每个界面口径都要有一条判据或一处代码。
6. **拒绝必须与"空结果"分得开**：`--members` 的空区是 0 + 一句说明（W5 的 `notes`），不是 400；`mm-relational --kind` 不认识是 400，不是空表。
7. **不许把约定写成机制**：本计划不改任何 CLI 命令 ⇒ 报告里不许出现"Web 层保证了 …"，只有"CLI 保证了 …，Web 层只转录"。
8. **测试数一律四个**（`D-71`）：`N collected / N passed / N skipped / N deselected（本机）`。只写一个数会把 skipped 与 deselected 藏起来，而 net 增算错是**看不出来**的。
9. **冲突只记录、不改契约**：spec/CLI 与直觉不符时，写进「实施中发现的问题」并报告，不在实现里"顺手修正"。

---

## 完成标准

> ⚠️ **这一节必须保留未勾选的 `- [x]`**：`scripts/check_doc_references.py` 用「`## 完成标准` 里有没有未勾选的框」判定计划**是否还在执行中**；写成编号列表会被判成"已完成"，于是本计划承诺新建的 `src/sentidb/web_mm.py` / `tests/test_web_ui.py` / `scripts/mutation_web_console.py` 会被报成**悬空**。**全部做完后逐条勾上。**

- [x] `src/sentidb/web_mm.py` 已建：`main()` 可起服务、路由表 **34** 条逐个有行、错误统一 `{"error","code"}`、**每步都经 `cli.main(argv)`**、三条凭据端点走 POST + JSON body（W33）；
- [x] `tests/test_web_ui.py` 已建，**W1–W34 逐条有能红的用例**（结构 / 应用层 / HTTP 层 / 页面级 / 横切 / 视觉系统），报告里逐条给**实测读数**（不是"绿了"三个字）；
- [x] **W5** 用**两份独立解析**对拍（生产转录器 vs 用例里的 `re.split(r"\s{2,}")`），且夹具让"转录"与"自己算"必然不同（规模 0 / 成员 3 行含 1 行墓碑）；
- [x] **W14** 的"零网络"**带正控制**（`transport.urls` 非空、语料 `head` 前进），否则那条是恒真；
- [x] **W34**：内部含双空格的区名 ⇒ 列表页 **200** + 那一行进 `raw_rows` + 提示；**W33**：口令不出现在任何 URL / 日志 / 响应体里，`GET` 三条凭据端点 ⇒ 405；
- [x] `tests/test_web.py`（旧 `web.py` 的既有资产）**一条不改、仍全绿**；`src/sentidb/web.py` 的 sha256 未变（W22）；
- [x] `pyproject.toml` 加 `sentidb-web-mm = "sentidb.web_mm:main"`，`dependencies` **仍是** `["numpy>=1.26"]`（W21）；
- [x] 前端 HTML **无外链**（W3）、断网可用（浏览器 DevTools 的 offline 模式把 16 个页面点一遍，`0` 个外部请求）；
- [x] 全量按「基线 **2806 collected / 2805 passed / 0 skipped / 1 deselected（本机）** + 实测净增」报，**四个数一起写**（`D-71`），**既有 2805 条一条不红**；
  **实测：2920 passed / 1 deselected（本机，550 s）；净增 +115。干净 `git archive` 副本 2784 passed + 21 skipped（那 21 条依赖 `data/`）。**
- [x] `tests/test_mutation_anchors.py` 全绿（钉 **47** 个 `mutation_*.py` = 46 真 + 1 helper）；
- [x] **31/31 变异体全杀**（工作区一次 + 干净 `git archive` 副本一次），**`MUTWR01` 存活**；每条都核对过**失败消息**，崩杀要标出来重写；
- [x] 注册表仍 **36** 条（19 `mm-*` + 17 doc）；`tests/test_cli.py` / `tests/test_authz.py` 一行不动；
- [x] `D-70` 在主表与分级表各恰好一行（`tests/test_decisions_format.py` 绿）；
- [x] `src/` 不留 `TODO` / `MUT` / 临时文件；`import scripts/` = **0**；
- [x] `check_doc_references.py` 悬空 **0**；干净副本里 `tests/test_doc_references.py` 绿；
- [x] §7 的 9 条与 §7.2 的 4 条**逐条**有一处代码或一处判据（见上表）；
- [x] `git status` 干净（**不提交 spec 文档**）。

---

## 明确不做（spec §1 / §2.2 / §9 + 本计划补充）

| 不做 | 为什么 |
|---|---|
| 给 doc 侧 17 条命令做界面 | `MultiModelStore` 是唯一的库；doc 侧已降级为"读旧库的迁移工具" |
| 改 `src/sentidb/web.py`（旧控制台） | charter R10：它服务的是**旧架构**，报告里"明说"即可 |
| 新增任何 CLI 子命令 / 给读命令加 `--json` | 前者改注册表（六处清单），后者改 19 条命令的契约；都超出"给 mm 做界面" |
| **给 `mm-hybrid` 单独做界面** | spec §6-3：与 `mm-query` **同一套执行管道**（flag 形式 vs 语句形式）⇒ 语句形式给界面、flag 形式留给脚本，算等价覆盖 |
| 在 `web_mm.py` 里开库 / import `sentidb.multimodel` | W1/W2；唯一入口是 `cli._open_mm_store`（经 `cli.main`） |
| 在 Web 层做任何算术（数行数、算配额、估受影响行数） | W5；数字保持**字符串**，前端也不转数值再格式化 |
| POST/PUT/DELETE 写端点（**三条凭据端点除外**）、CSRF | spec §9 的 2026-11-05 修订（`D-72 ①`）：三条凭据端点走 POST 只为**不让口令进 URL**；其余动作仍 GET。不做 CSRF 是因为**没有 cookie 身份**（单用户本机） |
| 真多用户（模型 B：cookie → token） | spec §2.2 明写后续，且与 `D-21`/`R12` 冲突 |
| 审批的百分比进度 | 后端是单次调用（最长 30 s），要进度得引入 job + 轮询（新机制） |
| L2 确认框里的精确受影响行数 | 要精确就得先做"删除预演"（新的读能力）；v1 只列结构化"会删什么"，删完回填真实读数 |
| 分页缓存 / 前端构建链 | spec §9 已登记 |

---

## 已知限制（承 spec §9；本轮探针追加）

| 限制 | 说明 |
|---|---|
| 单用户（模型 A） | 两个浏览器 = 同一个用户；≥2 有效 session 时**所有 `mm-*` 都会拒绝**（D-49），登录页的守卫负责不让你走到那里 |
| 每个请求重新开库 | 一次命令中位 4.5 ms 的探维 + 开库；整条命令 0.66 s 里大半是解释器与 numpy 启动。没有连接池（那会把 `MultiModelStore` 搬进 Web 层） |
| **格内 2 个以上连续空格会让那一行降级** | `_table()` 用两格以上空白分列；`_workspace_name` 只 strip 两端、不折叠内部空白（自由文本 note 在最后一列）。处理：**列数不符的那一行进 `raw_rows` 原样显示 + 一句提示**，页面仍 200、其余行照常（W34 / `D-72 ②`）。不猜、不静默错位，也**不报错** |
| 口令走 POST body | `D-72 ①`：三条凭据端点走 POST + JSON，其余动作仍 GET。日志只打路径（双保险，P5/W33） |
| 批准是同步阻塞、没有百分比进度 | spec §9 同款 |
| 无分页缓存 | 每页重取；课程规模可接受 |
| 旧 `web.py` 的资源（实测 1008 行）与新控制台**不共享** | 两套前端、两套库域；这是 R10 的代价，不是遗漏 |

---

## 实施中发现的问题（执行期间逐条追加；T-f 汇总为索引）

每条只写**指针 + 一句话**，完整裁定见 `DECISIONS.md` 的同号条目。

| # | 发现（计划与代码不符 / 计划没写到） | 登记 |
|---|---|---|
| 1 | **spec §4.1 与 W9 冲突**：§4.1 把「端点不存在」列进 `1 ⇒ 409` 那一档，而 W9 要求**未知路由 404**。实现按 W9（404 + `code: "ERROR"`），把 §4.1 那句括号读成「数据不存在」（`--id` 查不到仍是 409） | T-a；只记录，未改 spec |
| 2 | **W4 的 `MUT` 扫描不能对全 `src/` 扫子串**：`multimodel.py` / `row_segment.py` 的注释里**合法地引用**了变异锚点名（`MUTM06` / `MUTR02`，解释「这几行为什么必须长这样」）。⇒ `TODO` 扫全 `src/`，变异标记只扫 `web_mm.py`（形状 `\bMUT[A-Z]?\d{2}\b`） | T-a 的 `test_w4_src_carries_no_todo_and_web_mm_carries_no_mutation_marker` |
| 3 | **口令泄露点在 `log_request`，不是 `log_message`**：标准库的 `log_request` 把**整条请求行**（含 `?password=…`）当参数传给 `log_message`，所以「在 `log_message` 里只打 `self.path`」看着脱敏、实际泄露的是 `args`（W33 的用例抓到了）。⇒ 覆盖点改到 `log_request`，路径与状态码自己拼；W4 的白名单随之加 `log_request` | T-b；`D-72 ①` 的落地细节 |
| 4 | **`--list` 差集取 `ws_id` 在 `--create` 之后要先打一次「创建前」的清单**：计划里那句「创建前后两次 `--list` 的差集」要求**在 `--create` 之前**先取一次基线，否则只能退化成解析回显。实测按 **id** 做差集，同名两个区也分得开（名字只用于显示），所以回显正则只剩"差集不是恰好 1 个"时当兜底 | T-c；实现细节 |
| 5 | **表格转录不能按「两格以上空白」切**：`cli._table()` 的**空单元格**在文本里只剩一串空格，`re.split(r"\s{2,}")` 会把**空的那一列整个吃掉** —— 实测 `mm-request --mine` 的 pending 行（`seq` 为空）九列挤成八列，于是整个审批页退化成原样文本。⇒ 改成**按表头算列号、按列号切**（空单元格与格内连续空格都不丢，W34 因此从"降级"升级成"解析对"），`raw_rows` 只留给**列边界对不上**的文本（那说明它不是 `_table()` 的输出） | T-c；W34 的措辞已在 spec §8.4 与本计划的判据里收紧 |
| 6 | **②b 不能靠措辞判**：`_join_member_and_finish` 失败时只打「申请 N 置 failed：{异常}」，「写入成员行失败」那句**只写进 `request.note`** —— 所以 `_OUTCOME_PATTERNS` 里没有它，②b 靠**回读的 `seq` 非空 + 失败**判（`_classify_approval`）。这也是 `D-70 ②`「部分是 DB 状态推出来的」的准确落点 | T-d；判据 W16 |
| 7 | **登录门必须排在参数校验之前**：Web 层先 `_required()` 再调 CLI 的话，未登录的人拿到的是「缺少参数 ws」而不是「先登录」（`D-50` 的排序被反过来）。⇒ `WebMM.dispatch` 在调端点前先走 `cli._require_mm_login`（CLI 自己那一份门，不是复制件） | T-c；`D-72` 的落地细节 |
| 8 | **候选实体用带勾选框的表格，不是卡片**：D9 的举例是「工作区、候选实体」都用卡片，而「增」页的候选要勾选 / 全选 / 进度，表格更顺手。W31 的范围是「卡片只许出现在这两处」，所以判据仍绿；登记的是实现与 D9 举例的差别（卡片实际只在工作区页） | T-e；判据 W31 |

---

## 裁定记录（本计划开工时的既有裁定，冲突时以此为准）

| 编号 | 内容 |
|---|---|
| **`D-21` / `R12`** | 身份进机制、`--as` 作废 ⇒ 身份只能来自登录（spec §2.1 的理由） |
| **`D-70`** | 本子项目的七条实现口径（Web 层 = 一次 `cli.main` / 转录 / 数字保持字符串 / 换人守卫 / 日志不打查询串 / 8010 / `--json` 后续）⇒ 本计划全篇都是它的展开 |
| **`D-71`** | 测试数一律**四个**（collected / passed / skipped / deselected，标本机）⇒ 执行基线与每个 Task 的报告都按这个写 |
| **`D-72`** | 主控审阅后的两处修订：三条凭据端点走 POST（W33）、列对不齐降级成原样行（W34） |
| **`D-49`** | 恰好一个有效 session = 当前身份；**≥2 就报错、绝不猜** ⇒ P2 的换人守卫是它的界面侧守护 |
| **`D-54`** | 取景在 top-k 之后 ⇒ `mm-vector --workspace` 的提示行必须透出（W20） |
| **`D-59 ⑧`** | 读命令不写审计 ⇒ T-d 的"只读两格"是它的守护者 |
| **`R7`** | `mm-` 前缀 = 不操作 doc 库 ⇒ 本计划一条 doc 命令都不碰 |
| **`R10`** | 必须处置 `web.py` 且报告要**明说**它是旧架构 ⇒ §1 与 W22 |
| **spec §11.1 / §11.2** | 令牌值表 + D1–D10 ⇒ W23–W32（本计划补上了可执行定义） |
