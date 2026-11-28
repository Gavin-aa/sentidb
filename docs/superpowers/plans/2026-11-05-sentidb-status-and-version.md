# 未知平台字段「忽略但点名」+ 两条只读命令 `mm-status` / `mm-version`（子项目 2）

> **执行方式**：一个 Task 一个提交。
> 每步必须有**能红的行为判据**（charter §9 五原则），不许写成报告句。
> **写完一条判据必须能回答**："我把这一行改错，哪条用例会红？" 答不上来的，标「预期存活（等价变异）」+ 理由。

**Goal:** ① 把「未知平台字段 ⇒ 拒绝」改成「**默认忽略但点名** + `--strict-fields` 恢复拒绝」；② 新增两条**只读**命令 `mm-status` / `mm-version`。注册表 **39 → 41**（`mm-*` **22 → 24**，doc 17 不变）。

**Spec（权威）:** `docs/superpowers/specs/2026-11-05-sentidb-status-and-version.md`
**上位:** `docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`
**前一份计划:** `docs/superpowers/plans/2026-11-05-sentidb-single-entity-mapping.md`（子项目 1.6，**已收口**：39 / 二十二条 / 49 个变异文件）

> ⚠️ 引用 `DECISIONS.md` 时一律写 **`D-43` / `D-54` / `D-76`** 这种两位形式。
> ⚠️ 本文件**不写 `文件:行`**：本仓的规矩是注释与断言里不钉行号，计划里同理——定位用**函数名 / 常量名 / 语句原文**。
> ⚠️ **不碰** `docs/superpowers/specs/2026-11-05-sentidb-mm-web-console*.md` 与 `…crud-interaction.md`（主控正在改）。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `master` @ **`2a941a1`**（开工前已用 `git log -1` 确认） |
| 工作树 | 干净（`git status --porcelain` 空） |
| 测试 | **2993 collected / 2989 passed / 3 skipped / 1 deselected**（本机基线，`D-71` 的四个数） |
| 注册表 | **39** 条 = **22** 条 `mm-*` + **17** 条 doc 库 |
| `DECISIONS` | 最大号 **`D-76`** ⇒ 本轮从 **`D-77`** 起，不许撞号 |
| 变异守卫 | `scripts/mutation_*.py` 实测 **49** 个 = **48 条真变异脚本 + 1 个 helper（`mutation_anchors.py`）**；`tests/test_mutation_anchors.py` 钉 `MUTATION_SCRIPT_COUNT = 49`。本计划新增 **1 个** ⇒ **50** |
| 变异闸门 | `--check` 会拒**空转变异**（去注释/空白后 `new == old`、锚点为空、变异体就是原文）；`REVERSE`/`空变异` canary 按名字豁免 |
| `src/` 铁律 | 不许出现 `MUT`、不许 import `scripts/`；`print` 只在 CLI 模块；不留临时文件 |
| **本机 `data/app.db` 是个目录** | 所以**别假设默认路径可用**；所有判据自造临时 `app.db` |
| 实时抓取 | `data/.zhihu_cookie` 有效（实测：假 id ⇒ 404、真 id ⇒ 200；真响应的顶层 **25** 个键里有 `exposed_medal`） |

### 本计划新建的三个文件

| 文件 | 载体 |
|---|---|
| `tests/test_status_version.py`（新） | S1–S7 / V1–V7 的行为判据（共用一份"语料库 + app.db"夹具） |
| `scripts/mutation_status_version.py`（新） | **12 条变异体 + 1 条反向 canary**（`MA01–MA04` + `MS01–MS05` + `MV01–MV03` + `MVR01`） |
| `docs/superpowers/specs/2026-11-05-sentidb-status-and-version.md` | 本轮的 spec（已落盘） |

A 的判据 A1–A5 落在**既有** `tests/test_row_projection.py`（映射与四条闸的家），不另起文件。

---

## ⚠️ 开工前必须知道的七处「spec / 任务书写法 与 实测不同」

**逐条核实过（读源码 + 探针，不是照抄任务书）：**

| # | 任务书 / 直觉的写法 | 实测 | 本计划怎么处理 |
|---|---|---|---|
| **①** | `mm-version --at > head ⇒ 3`「与 `mm-history --as-of` 同一条」 | `mm-history --as-of > head` 今天 `raise ValueError` ⇒ `main()` 归一成 **1**（`tests/test_history.py` 只断 `code != 0`） | `mm-version` 按**明确的 3** 实现（`UsageError`）；**不改** `mm-history` 的码（改它是改既有读数 ⇒ 属二级）。登记 spec §8 ①，报告里点名 |
| **②** | 把 `exposed_medal` 加进忽略表就行 | 实时响应的 25 个键**只有它**不在录制里；下一版平台还会加别的 | 改**策略**（默认忽略 + 点名 + 严格档），**不**加忽略表条目 |
| **③** | `without_embedding` 的口径是"会不会用模型" | 口径是「**参数表里有没有 `--embedding`**」（`tests/test_cli.py` 按 `action.dest != "embedding"` 算） | 两条新命令都**不挂** `--embedding` ⇒ **30 → 32**（不是 30 → 30） |
| **④** | 任务书说「39 → 41 必须在同一轮改到」 | 六处里 ③④⑤ 与 `tests/test_cli.py` 的两份清单都是**一个数**；只注册一条命令时那个数只能是 40 | **B1 / B2 合成一个提交**（同一份注册面），先写 `mm-status` 再写 `mm-version`，**六处一次到 41**。理由写在 Task T-2 |
| **⑤** | "只读"= 一个文件都不碰 | `_open_mm_store` 会拿目录锁、可能建 `LOCK`；`mm-history` / `mm-info` 同一条 | "只读"钉在**数据**上：`head` 与 `audit` 行数不变（S5 / V6） |
| **⑥** | "墓碑"= `get_row` 返回 `None` | 那和"库里没有"分不开 | 墓碑 = **不在库里 且 `history_of` 非空**（`mm-version` 的 1 用同一条的反面） |
| **⑦** | `mm-status` 的"还在哪些区"包含 admin 看得见的一切 | admin 能**读**别人的 private 区，但**枚举不到**（`list_workspaces` 只给自己的 + `shared`） | 只列**可枚举**的区（与 `--list` 同一份）；admin 拿 `--workspace <别人的 private>` 仍是 0（能读）。登记 spec §8 ② |

---

## Task 序（依赖见下表；**不许自行调整**）

| 批 | Task | 内容 | 依赖 |
|---|---|---|---|
| ① | **T-0** | spec + plan 落盘并提交（**先于代码**） | — |
| ② | **T-1** | **A**：`ProjectedRow` + `project_payload(strict_fields=…, ignored_out=…)` + `parse_raw` / `ingest_raw` / `_corpus_fetch_and_ingest` 转发 + `--strict-fields`（两条语料命令）+ 两句点名输出（语料命令与 `--approve`）+ A1–A5 + `D-77` | T-0 |
| ③ | **T-2** | **B1 + B2 同一笔提交**：`mm-status` / `mm-version` 的 handler + 两个 parser + **六处一次到 41**（`without_embedding` **32**、`MM_WITHOUT_CORPUS` 仍是 5、未登录清单 +2）+ S1–S7 + V1–V7 | T-1 |
| ④ | **T-3** | 收口：`scripts/mutation_status_version.py`（12 真 + 1 canary）+ `MUTATION_SCRIPT_COUNT` 49 → **50** + `--check` 全部 50 个 + 变异完整跑一次（`git archive` 副本，Python `tarfile` 解压）+ 全量 + 干净副本 + 完成标准 | T-2 |

> ⚠️ **T-2 为什么是一个提交**：任务书要求六处「**在同一轮**改到 41」。六处里 ③（docstring 的中文数字）与 ⑤（epilog 的「二十四条 `mm-*`」）**没有 40 这个合法中间态**——只注册 `mm-status` 时它们要么写 40（与任务书的 41 不符），要么写 41（与注册表不符、`test_the_subcommand_lists_agree_with_the_registry` 当场红）。所以**两条命令的注册面必须原子**。实施顺序仍按要求：**先 `mm-status`（B1）后 `mm-version`（B2）**，只是同一笔提交。
> "一 Task 一提交"没有被破坏：A / B / 变异收口各是一笔；B 内部两条命令按 B1 → B2 的顺序做。

---

## Task T-0：spec 与 plan 落盘

**Files:** `docs/superpowers/specs/2026-11-05-sentidb-status-and-version.md`（新）、`docs/superpowers/plans/2026-11-05-sentidb-status-and-version.md`（新）

**步骤**

1. spec：A 的实测事实与策略、A 的契约（`ProjectedRow` / 四道闸 / 传播链）、B1/B2 的参数表与输出形态与退出码、判据 A1–A5 / S1–S7 / V1–V7、六处清单 39 → 41、冲突与边界（§8）、变异纪律、完成标准。
2. plan：执行基线、七处"实测与直觉不同"、Task 序、每个 Task 的 Files / 步骤 / 判据 / 变异锚点。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| 两份文件都在 `docs/superpowers/{specs,plans}/2026-11-05-sentidb-status-and-version.md` | 放错目录 ⇒ 与既有命名约定分叉 |
| plan 里 Task 序、依赖、"一个 Task 一个提交"三句齐 | 缺一句 ⇒ 执行者可以自行调整顺序（本仓反复栽过） |
| spec 里**没有** `文件:行` 形式的定位 | 钉行号 ⇒ 下一次改动后过期且不报错（本仓的明文规矩） |

---

## Task T-1：未知平台字段从「拒绝」改成「忽略但点名」

**为什么第一个做**：它是**演示阻断级**——`mm-corpus-add` 对实时响应直接挂（平台新加的 `exposed_medal`），不修它，B 的两条命令也没有可演示的语料。

**Files:**

* `src/sentidb/relational/loader.py`（`ProjectedRow`、`project_payload` 的形参与第 4 道闸）
* `src/sentidb/corpus.py`（`parse_raw` / `ingest_raw` 的形参与转发）
* `src/sentidb/cli.py`（`_corpus_fetch_and_ingest`、`_corpus_write`、审批路径的点名输出、两个 parser 的 `--strict-fields`）
* `tests/test_row_projection.py`（A1–A5；既有的 M6 两条改成严格档）
* `DECISIONS.md`（`D-77`，主表 + 分级表）

**步骤**

1. `loader.py`：加 `ProjectedRow(dict)`（构造：`values` + `ignored_fields` 元组）。`project_payload(kind, src_id, payload, *, strict_fields=False, ignored_out=None)`：
   * 前 3 道闸不动；
   * `unknown = sorted(set(payload) - contract.fields - contract.ignored)`；
   * `strict_fields` ⇒ 原样抛（消息保留 `PLATFORM_FIELDS` / `PLATFORM_IGNORED`，加一句"这是 `--strict-fields` 的档"）；
   * 否则 ⇒ `row = ProjectedRow(contract.project(payload, missing="raise"), ignored_fields=tuple(unknown))`；`ignored_out` 给了就 extend。
2. `corpus.parse_raw(..., *, strict_fields=False, ignored_out=None)`：平台分支把两个形参转给 `project_payload`；未知 kind 的直通分支**不看** `strict_fields`（那里没有"平台字段"这回事）。`ingest_raw(..., strict_fields=False, ignored_out=None)`：把 `strict_fields` 转给 `parse_raw`；`values` 的 `ignored_fields` 写进 `ignored_out`。
3. `cli._corpus_fetch_and_ingest(store, key, task_key, *, strict_fields=False, ignored_out=None)`：转给 `ingest_raw`。返回值**不变**（`(seq, raw_len)`）。
4. `_corpus_write`：`ignored: list[str] = []`；成功后打印 `忽略了这些没登记的平台字段：{', '.join(ignored)}（已入库；它们不落列。要拒绝请加 --strict-fields）`。失败路径**不打印**（没有入库就没有"忽略了什么"）。
5. 审批路径（`_approve_request`）：同一句（不带"要拒绝请加 --strict-fields"——审批没有那个参数）。
6. 两个 parser：`p_corpus_add.add_argument("--strict-fields", action="store_true", help=…)`；`p_corpus_update` 同。**不加**在 `mm-request` 上。
7. 判据：A1（默认忽略 + 点名 + head 前进）、A2（严格档 rc=1 + 两个常量名 + head 不动）、A3（既有 M6 两条改严格档，**断言一条不改**）、A4（`@pytest.mark.network` 的真实抓取，见下）、A5（`ProjectedRow` 是 dict 子类、`ignored_fields` 升序、字段不进列）。
8. `D-77`：主表（`D-76` 之后）+ 分级表（末尾）各一行，`supersedes` 三件套指向 `D-76` ④ 的"逐个报错"作为默认读法。

**A4 的写法（硬要求）**

* `@pytest.mark.network`（默认 `addopts = -m 'not network'` 会**不跑**它 ⇒ 不对日常全量注入网络依赖）；
* 没有 `data/.zhihu_cookie` ⇒ `pytest.skip`（干净 `git archive` 副本里没有它）；
* **真发 HTTP**（不 monkeypatch `_http_get`、不喂夹具），跑 `mm-corpus-add user 000694b0d4a28fb13c524b5e1ce3d1a0`；
* 断言：rc=0、`exposed_medal` 在输出里、`head == 1`、行读得出；抓取失败（`RuntimeError`）⇒ `pytest.skip(f"网络不通：{exc}")` 并**在完成报告的实测读数里写明**；
* 报告里必须给：真的出网了吗 / 响应里有没有 `exposed_medal` / rc 是多少。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| A1 | 删掉点名打印 ⇒ 输出里没有 `忽略了这些没登记的平台字段`；默认档改回拒绝 ⇒ rc=1 |
| A2 | 严格档失效 ⇒ rc=0；消息删掉两个常量名 ⇒ 断言红 |
| A3 | 既有 M6 两条：`project_payload(..., strict_fields=True)` 与 `corpus_env.add(..., "--strict-fields")`，**其余断言逐字保留** |
| A4 | 见上（真出网） |
| A5 | `ProjectedRow` 不是 dict 子类 ⇒ 16 处调用红；`ignored_fields` 未排序 / 有值漏进列 ⇒ 红 |

**变异锚点（T-3 的脚本消费）**：`_UNKNOWN_GATE`（`unknown = sorted(set(payload) - contract.fields - contract.ignored)` 那两行）、`_PROJECT_RETURN`（`return ProjectedRow(...)`）、`_IGNORED_OUT`（extend 那一句）、`_NOTICE`（`_corpus_write` 的打印句）。

---

## Task T-2：`mm-status`（B1）与 `mm-version`（B2）——**同一笔提交**

**Files:**

* `src/sentidb/cli.py`（`_cmd_mm_status` / `_cmd_mm_version` / `_status_workspace_target` / 两个 parser / `main()` 可用清单 / 模块 docstring / epilog 两处）
* `tests/test_status_version.py`（新；S1–S7 / V1–V7）
* `tests/test_cli.py`（`names` 与 `without_embedding` 两份手写清单）
* `tests/test_authz.py`（未登录清单 +2 行）

**B1（先做）：`mm-status`**

1. `_cmd_mm_status(args)`：
   * `keys = [EntityKey(args.kind, src) for src in args.src_id]`（`--src_id` 是 list，顺序即给入顺序）；
   * `path, conn = _open_app_db(args)` → `_require_identity(path, conn, store=args.store)` → `admin`（`principal_role`）；
   * `target_ws = _status_workspace_target(conn, pid, args.workspace, admin=admin, store_id=appdb.store_id(args.store))`；
   * 可枚举可见区：`list_workspaces(conn, pid, store_id=…)`，逐区 `workspace_member_keys` 建 `{(kind, src_id): [ws_id, …]}`（**顺序 = `list_workspaces` 的 created_at 序**）；
   * `store = _open_mm_store(args)`，逐 key：`history = store.history_of(key)`、`row = store.get_row(key)`；`in_store = row is not None`、`tombstone = (not in_store and bool(history))`、`versions = len(history)`；
   * `in_workspace`：`target_ws is None`（没给或 `main`）⇒ `None`（没给）/ `in_store`（给了 `main`）；否则 `(key.kind, str(key.src_id)) in workspace_member_keys(conn, target_ws)`；
   * 输出：人读**一个 id 一行**；`--json` **只有** JSON（`sort_keys`，`separators=(",", ":")`）。
2. `_status_workspace_target`：**判定只有一份**。先 `workspace_row` + `require_workspace_readable`（读不到 ⇒ `UsageError("权限不足：" + 原文)`），再 `resolve_workspace_target`（`main` / 空串 / 不存在 / 别的 store / 大写 `MAIN` 的既有文案）。**不复制**可读性谓词。
3. `_open_mm_store` 之前**不写**任何 `app.db`；handler 全程不 `_audit`（S5）。

**B2（后做）：`mm-version`**

1. `_cmd_mm_version(args)`：
   * `key = EntityKey(args.kind, args.src_id)`；`store = _open_mm_store(args)`；
   * `head = store.head`；`at = head if args.at is None else args.at`；`at > head` 或 `at < 0` ⇒ `UsageError`（**3**，消息点名 head 与 `--at`）；
   * `versions = store.history_of(key)`；为空 ⇒ `ValueError`（**1**，点名 kind/src_id 与"从没入库"）；
   * `view = store.read_at(at)`；`row = view.get_row(key)`；
   * 可见那一版 = `versions` 里 `seq <= at` 的**最后一条**（同 seq 取行号靠后的那条 ⇒ 用 `history_of` 的既有顺序，反转找第一个 `seq <= at`）；上一版 = 它前面那一条；
   * 列顺序 = `store.columns_of(kind)` 里**该行实际有**的那些（外加未声明的键按名字排序）；差异 = 上一版行与这一版行**逐列比**（列集合 = 两行键的并集）只留 `old != new`；
   * 输出：人读 `# key:` / `# at:` / `# 版本数：` + 列值表 + `# 与上一版（seq=N）的差异：`；`--json` 只有 JSON。
2. **可见性判定不另写**：`row` 只从 `read_at(at).get_row(key)` 来（V1 直接与引擎对拍）。
3. 该时刻 `row is None` 且 `at >= 第一版的 seq` ⇒ 墓碑（**0** + 说明死在哪个 seq）；`at < 第一版的 seq` ⇒ "那一刻还没有任何版本"（**0**）。

**六处（同一笔一次到 41）**

| # | 位置 | 改法 |
|---|---|---|
| ① | 两个 `sub.add_parser` + `set_defaults` | 39 → **41** |
| ② | `main()` 的「可用：…」 | 加 `mm-status / mm-version` |
| ③ | 模块 docstring | `三十九个子命令` → **`四十一个子命令`**；"不需要 Embedding"那一档加两条的说明 |
| ④ | `epilog` 第一段的"没有 `--embedding`"清单 | 加 `mm-status / mm-version` |
| ⑤ | `epilog` 的「**二十二条** `mm-*`」 | → **二十四** |
| ⑥ | `tests/test_cli.py` 的 `names` / `without_embedding` | 39 → **41** / 30 → **32** |

**判据**

| 判据 | 红了长什么样 |
|---|---|
| S1 | "库里没有"抛错 ⇒ 1；那一行没有 `在库里：否` ⇒ 红 |
| S2 | 墓碑判成"没有" ⇒ 三种状态塌成两种；`--workspace` 顺手过滤"还在哪些区" ⇒ 那一格变 |
| S3 | `set` / `sorted` ⇒ 3 行变 1 行或顺序乱 |
| S4 | 透传 `require_workspace_readable` 原文 ⇒ 没有「权限」；做成 rc=0 ⇒ 3 消失；正控制 owner ⇒ 0 |
| S5 | 顺手 `_audit` ⇒ `audit` 行数变 |
| S6 | 缺省时 `workspace/in_workspace` 写成 `false` ⇒ "没问"与"不在"不可分；混 `#` 行 ⇒ `json.loads` 失败 |
| S7 | 漏 `--app-db` / 漏 `--store` / 挂 `--data-dir` ⇒ `tests/test_authz.py` 命令表红；未登录清单少两行 ⇒ 红 |
| V1 | 用 `get_row`（最新版）⇒ 旧 seq 的列值错；自己算可见性 ⇒ 边角格不等 |
| V2 | 缺省写 `0` ⇒ 红 |
| V3 | 旧值取 `head` ⇒ `changed` 空；"上一版"取成"第一版" ⇒ 三版时旧值错 |
| V4 | 自己数 `versions.log` / 跳过墓碑 ⇒ 与 `mm-history` 不等 |
| V5 | 引擎 `ValueError` 穿出 ⇒ 1 不是 3 |
| V6 | 写了审计 ⇒ 行数变 |
| V7 | 三种状态合并 ⇒ 至少一条红 |

**变异锚点**（与 `scripts/mutation_status_version.py` 里的常量名**逐字一致**；T-3 收口时已对齐）：`_IN_STORE`（"库里没有"的 `in_store = row is not None`）、`_TOMBSTONE`（`bool(history)` 那一行的整条 dict 项）、`_LOOP`（`for key in keys`）、`_PERMISSION`（`权限不足：` 前缀那一句 `raise`）、`_PAIR`（MS05 在它**之前**插入 `_audit(...) + conn.commit()`——"只读被打破"是**加**一行，不是删一行）、`_DEFAULT_AT`（`head if args.at is None else args.at`）、`_PREVIOUS`（`_row_at_seq(store, previous.seq, key)` 那一行）、`_BOUND`（`if at < 0 or at > head:`）。

---

## Task T-3：变异脚本 + 收口

**Files:**

* `scripts/mutation_status_version.py`（新；12 真 + 1 canary）
* `tests/test_mutation_anchors.py`（`MUTATION_SCRIPT_COUNT` 49 → **50** + 历史注释）

**步骤**

1. 照 `scripts/mutation_line6_projection.py` 的形状写（`MUTANTS` / `REVERSE` / `--check` / `_canary` / `clean_tree_problem` 前后各一次）。
2. 每条变异**点名**它要杀的用例（`tests/test_row_projection.py::…` 与 `tests/test_status_version.py::…`）；`KILLED/语义杀` 与 `KILLED/崩杀` 分开打印。
3. `--check` 全部 50 个脚本退 0；`MUTATION_SCRIPT_COUNT = 50`（50 = 49 真 + 1 helper）。
4. 完整跑一次：在 `git archive` 出来的副本里（**Python `tarfile` 解压**，不许 Windows `bsdtar`），脚本内 `ROOT` 自动指向副本。
5. 收口：全量测试、`git status --porcelain` 空、完成报告。

**判据**

| 判据 | 红了长什么样 |
|---|---|
| 脚本 `--check` 退 0 | 任一锚点过期 ⇒ 退 1 并打印 BAD |
| `MUTATION_SCRIPT_COUNT` == 实扫数 | 少写一个脚本 ⇒ `test_there_are_mutation_scripts_to_check` 红 |
| 12 条真变异全杀、canary 存活 | 有 `SURVIVED` / `CANARY-FAILED` ⇒ 退 1 |
| 完成后工作树干净 | 变异没还原 ⇒ `git status` 非空 |
