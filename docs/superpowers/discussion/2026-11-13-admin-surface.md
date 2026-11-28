# 管理面调研：管理员到底能做什么

**日期**：2026-11-13
**性质**：只读调研。**没有改一个字节的代码、没有写库、没有跑 CLI**（见 §5）。
**输入**：`docs/superpowers/discussion/2026-11-10-cli-surface-survey.md`（只当总览用，本文不重复其结论）、`2026-11-10-workspace-integrity-survey.md`、`docs/superpowers/decisions.md`（D-01 / D-02 / D-03）、`src/sentidb/cli.py`、`src/sentidb/appdb.py`、`src/sentidb/mmcmd/{verify,rebuild,compact,imports,events}.py`、`src/sentidb/corpus.py`、`src/sentidb/cascade.py`、`src/sentidb/webpages/{collab,events_page}.py`、`src/sentidb/web_mm.py`；事件面另读 `src/sentidb/events/engine.py`、`src/sentidb/db.py`、`src/sentidb/pipeline.py`、`specs/migration/05-events.md`。
**不含**：界面设计建议。只写事实与缺口。

---

## §0 结论先行

1. **管理员一共 9 类能力，落在 14 条 `mm-*` 命令上**：语料三条（`mm-corpus-add` / `-update` / `-delete`）、审批一条（`mm-request`，5 个模式）、配额一条（`mm-quota`）、阈值一条（`mm-config`）、账号一条（`mm-account`，4 个模式）、审计一条（`mm-audit`）、工作区一条（`mm-workspace`，9 个模式，admin 只用 `--all` / `--delete`）、运维五条（`mm-verify` / `mm-rebuild` / `mm-compact` / `mm-snapshot` / `mm-import`）。
2. **但这 14 条不是同一个权限层。** 只有 9 条过 `_require_admin`（`mm-corpus-*` / `mm-request` 的三个审批模式 / `mm-quota --all|--principal` / `mm-config` / `mm-account` / `mm-audit` / `mm-workspace --all`）；**五条运维命令一条 `_require_admin` 都没有**，任何登录用户（role=user）都能跑（`src/sentidb/mmcmd/` 全目录 grep `_require_admin` 零命中；`mm-snapshot` 的 handler `cli.py:6210-6319` 也没有）。所以"管理员的能力"与"能改这个库的能力"**不是一个集合**。
3. **管理面没有机器可读输出。** 14 条里只有 4 条有 `--json`（`mm-verify` / `mm-rebuild` / `mm-compact` / `mm-import`，全在运维面），**治理面 9 条一条都没有**。项目自己的网页因此只能切文本（`web_mm._table_payload`，`webpages/time_ops.py:329`），`mm-config --list` 甚至连表头都没有（`webpages/collab.py:652` 明写这一点）。
4. **失败基本不落库。** `mm-corpus-add` / `mm-corpus-update` 抓取失败只打 stderr，**不写审计、不写申请行、不写任何表**（`cli.py:6010-6015`）；成功才写一条审计（`6020-6022`）。"上次哪几条失败了"这件事在盘上**查不到**。
5. **没有"批次"这种东西。** `app.db` 只有八张表，没有批次表（`appdb.py:168-177`；`appdb.py:5-7` 明写"导入批次"表归别的 spec、本轮不建）。审批、收录、重抓、删除、导入**全部是单条**。唯一的批在 Web 进程内存里（`web_mm.py:1171-1179` 的 `job-N`），重启即失。
6. **九个能力里只有 3 条真正不可逆**：`mm-corpus-delete`（墓碑，无恢复命令）、`mm-workspace --delete`（物理删成员行与区行）、`mm-account --remove`（删账号及其区、申请、凭据）。另外两条"会毁东西但不在管理面"：`mm-snapshot --force` 会 `rmtree` 目标目录（`cli.py:6281`），`mm-import` 失败会删半成品目录（`imports.py:201-208`）。
7. **重抓不覆盖旧版。** `mm-corpus-update` 只追加一个新版本，旧版仍在版本账里，`mm-history` 会连墓碑列一起列出来（`cli.py:2386-2396`），`mm-version --at <旧 seq>` 仍能读出旧列值（`cli.py:2663-2693`）。它是**只增**的。
8. **`--dry-run` 只有两条命令有**（`mm-rebuild`、`mm-compact`）。九类能力里**六个写操作没有预演**：收录、重抓、删除、审批、删区、删账号。
9. **一条最该先知道的事实**：`mm-corpus-add` 与 `mm-corpus-update` 是**同一份实现**，差别只在打印的那句话（`cli.py:6029-6036`）。对一条已在库的实体跑 `add`，效果与 `update` 完全相同——命令面上**没有"这是首次收录还是重抓"的意图区分**，只有输出句子里的一句"主库本来没有它"。

> **事件面不归管理面，单独写在 §4。** 那里的结论一句话：事件是**算出来的**，不是**指认得出来的**（不落库、编号是本次下标、没有按号取回或改动它的入口）。

---

## §1 九个能力逐条

阅读约定：「写进哪里」只列**持久化**的落点（stdout / stderr 单列）；「可逆吗」只判"有没有一条命令能把状态退回去"。

### 1.1 收录 —— `mm-corpus-add`（仅 admin）

注册 `cli.py:7584`，参数表 `7597-7608`：位置参数 `kind` `src_id`、`--store`（必填）、`--app-db`、`--strict-fields`。handler `cli.py:6083-6089` → `_corpus_write(mode="add")`（`5948`）。

| 项 | 事实 |
|---|---|
| 参数 | `kind` 只收实体（`follow` 被 `_member_entity` 在构造 key 前拒成 3，`cli.py:5287-5291`）；`src_id` 走 `EntityKey` 归一（`5991`） |
| 成功返回 | 一行中文 + 可能一句「忽略了这些没登记的平台字段」；退出 0（`6031-6032`、`6037-6039`）。没有 `--json` |
| 失败返回 | 1 + stderr 一句（`6010-6015`）。文案分两档，只按 **head 有没有前进** 判：`head` 没动 ⇒ 「语料零字节变动」；动了 ⇒ 「语料已提交（head N → M），索引阶段失败」（`5928-5945`） |
| 写进哪里 | 语料库：行投影 + 向量投影**同一个提交点**（`corpus.ingest_raw`，`5528-5529`）；`app.db`：`quota` 字节账 `_record_fetch_bytes`（`6017`）+ `audit` 一行（`6020-6022`） |
| 可逆吗 | **可逆（靠再抓一次）**。重新 `mm-corpus-add` 会写新版本、key 重新变活；但"撤销这次收录"没有命令 |
| 不发配额次数 | 不扣 `used_cmds`，只记 raw 字节到执行者名下（`5962-5967`、`6017`） |
| 已知必败 | `question` / `comment` 两个 kind 走分页端点，`parse_raw` 明确拒绝整页，命令必然失败且语料零字节（`corpus.py:35-45`） |

### 1.2 重抓 / 再观测 —— `mm-corpus-update`（仅 admin）

注册 `cli.py:7611`，参数表 `7621-7631`（与 add 逐字相同）。handler `6092-6099` → 同一个 `_corpus_write(mode="update")`。

| 项 | 事实 |
|---|---|
| 成功返回 | 一行中文，明写「新版本 seq=…；**member 一行未动**」（`6034-6036`）；退出 0 |
| 失败返回 | 与 add 完全同一档（`6010-6015`） |
| 写进哪里 | 与 add 相同：语料新版本 + 字节账 + 审计（`6017-6023`）；`member` **零行**（`6035` 自述） |
| 可逆吗 | **旧版不被覆盖**：版本账保留旧版，`mm-history` 可查（`2304-2313`、`2386-2396`），`mm-version --at` 可读旧列值；**但没有"回滚到旧版"命令**——唯一办法是再抓一次，而平台当前内容可能已不是旧版 |
| 与 add 的差别 | **只有那句文案**（`6029-6036`）。主库本来没有它时，`update` 照常入库并说「这次是首次入库、不是新版本」 |

### 1.3 删除 —— `mm-corpus-delete`（仅 admin + `--yes`）

注册 `cli.py:7634`，参数表 `7648-7658`。handler `6102-6200`。

| 项 | 事实 |
|---|---|
| 参数 | `kind` `src_id`、`--store`、`--app-db`、`--yes`（`7656`）。**没有 `--dry-run`** |
| 二次确认 | 排在**任何库打开之前**（`6132-6133`）。`--yes` 直接过；非 TTY 且没给 ⇒ 3；TTY 要打 `yes`；EOF（Windows `NUL` / Ctrl-D）⇒ 3（`6043-6080`） |
| 成功返回 | `user` ⇒ 一行级联清单（answers/articles/pins/comments/别人的评论/实体合计/行数，`6152-6158`）；其余 ⇒ 一行「行 N 条 + 向量 + 关联边」（`6166-6168`）；末尾一句「`member` 里指向它的行保留」（`6194-6195`）。退出 0 |
| 失败返回 | 权限 3（`6136`）；K6 自检失败 ⇒ **删除已提交、审计已记**，打 stderr 并退 **1**（`6189-6193`）。幂等未命中不是失败（退 0 + 一句「本来就不在」（`6170-6171`）） |
| 写进哪里 | 语料库：墓碑（`user` 走 K1–K6 级联 `cascade.delete_user`，`6142`；其余走 `delete_many`，`6164`）；`app.db`：**只有一条 audit**（`6185-6187`），`member` 一行不动 |
| 可逆吗 | **不可逆，也没有恢复命令**（全仓 grep `restore` / `undelete` 无对应命令）。字节仍在盘上（`multimodel.py:2709`「死行的字节永在」），`mm-version --at <删除前 seq>` 仍可读旧列值（`cli.py:2671-2693`）；重新收录会让 key 重新变活，但那是"新版本"，不是"撤销删除" |
| 连带 | `user` 会带走他自己的 answers / articles / pins / comments、挂在他回答下的**别人的**评论、follow 出边与入边（`6107-6113`）；`answer` **不带走评论**，只报「留下了 N 条」（`6172-6176`） |

### 1.4 审批 —— `mm-request --list / --approve / --reject`（仅 admin）

注册 `cli.py:7546`，参数表 `7561-7575`。handler `5851-5922`。

| 模式 | 参数 | 成功返回 | 失败返回 | 写进哪里 | 可逆吗 |
|---|---|---|---|---|---|
| `--list` | `--store`（必填）、`--app-db` | 表：`id/state/who/key/ws_id/seq/task_key/requested_at/note`（`5499-5507`）；退出 0 | 非 admin ⇒ 3（`5888`） | 不写（纯读） | — |
| `--approve <ID>` | 一个整数 id（`7570`） | 一行「已批准：…已入库（seq=…），并加入工作区（at_seq=…）」（`5698-5703`）；退出 0 | 见下"审批五条失败路径" | 语料（可能）+ `request`(state/seq/decided_by/decided_at) + `member` 一行 + `audit` 一行（`5668-5679`） | **不可撤销**：`done` 是终态（`5739-5742`），没有 un-approve；只能 `mm-ws-remove`（owner）解除成员、`mm-corpus-delete` 删语料 |
| `--reject <ID> [--note]` | 一个整数 id + `--note`（只此处可用，`5880`） | 一行「已拒绝…used_cmds 不退」（`5846-5847`）；退出 0 | 已结案 ⇒ 3（`5840-5842`） | **只写 `request`**（state/decided_by/decided_at/note，`5843`）；**不写 audit**（`5830-5848` 无 `_audit` 调用） | 不可撤销（放行同一 key 重新申请） |

`--approve` 的五条失败路径（这是全项目最细的一段状态机，`5707-5827`）：

| 情形 | 结果 | 位置 |
|---|---|---|
| 已是 `done` | 只打印状态，不重抓、不重写成员行，退 0 | `5739-5742` |
| 状态不是 `pending`/`approved` | 3（"已经结案"） | `5743-5746` |
| 目标区已被删 | `rejected` + note（**不抓取**）；若已有 `seq` 仍补一条审计 | `5748-5758` |
| `request.seq` 越界（<1 或 >head） | `failed` + note（fail-closed） | `5771-5777` |
| `request.seq` 指向的实体已不在库 | `failed` + note + 审计（`affected_rows=0`） | `5779-5786` |
| 主库已有该实体且 `seq` 为 NULL | 直接 `done` + 成员行，`seq` 保持 NULL（不抓取） | `5789-5792` |
| 抓取/入库失败 | `failed` + note（与语料命令**同一份文案**），`app.db` 只此一笔；`seq=None` ⇒ **不写审计** | `5804-5811`；`5617-5623` |
| 成员行写失败（如每区上限） | 回滚这一笔，`failed` + note；`seq` 非空则补审计（`affected_rows=0`） | `5680-5691`、`5607-5631` |

### 1.5 配额 —— `mm-quota`；阈值 —— `mm-config`

**`mm-quota`**（注册 `7694`，参数 `7707-7711`，handler `4516-4583`）：

| 项 | 事实 |
|---|---|
| 权限 | 默认模式**任何登录者**可用（只看自己的）；`--all` / `--principal NAME|ID` **仅 admin**（`4548-4551`） |
| 成功返回 | 表：`who/book/day/used_cmds/used_bytes`（`4571-4575`）+ 每人一行汇总 `今日次 X/日阈值 · 本月 Y/月阈值`（`4578-4580`） |
| 失败返回 | `--all` 与 `--principal` 同时给 ⇒ 3（`4539-4542`）；非 admin 用 opt-in ⇒ 3 |
| 写进哪里 | **不写、不 commit**（`4534-4537`） |
| 可逆吗 | 不适用（纯读） |
| 缺口 | **配额只能看不能调**：没有"补额度 / 清零 / 冻结"命令；两本账唯一的写点是转申请（`appdb.py:2294-2295`）与抓取完成（`appdb.py:826-841`） |

**`mm-config`**（注册 `7948`，参数 `7962-7966`，handler `6500-6580`）：

| 项 | 事实 |
|---|---|
| 参数 | `--list` 或 `--set KEY VALUE` **恰好一个**（`6537-6542`）；仅 admin（`6546-6547`） |
| 5 个键 | `quota.cmd.per_day=500` / `quota.cmd.per_month=10000` / `quota.bytes.per_day=1GiB` / `workspace.max_keys=1000` / `workspace.max_per_principal=20`（`appdb.py:192-198`，键名 `181-185`） |
| 成功返回 | `--list`：5 行 `键  值` + 一行说明（`6548-6554`，**无表头**）；`--set`：`# 已设置 KEY：旧 → 新`（`6576-6577`） |
| 失败返回 | 都不给/都给 3；未知键 3（消息列出 5 个键，`6556-6560`）；非十进制整数 3（`6561-6566`）；越界 `0..2**63-1` 3（`6567-6570`）；非 admin 3 |
| 写进哪里 | `app.db`：`config` 一行 + `audit` 一行（`6573-6575`，同一笔提交） |
| 可逆吗 | **可逆**（再 `--set` 回去）；旧值就在审计的 note 里 |

### 1.6 账号 —— `mm-account`（三个模式仅 admin）

注册 `cli.py:7338`，参数 `7356-7373`，handler `4630-4776`。

| 模式 | 参数 | 成功返回 | 失败返回 | 写进哪里 | 可逆吗 |
|---|---|---|---|---|---|
| `--init <name>` | `--password` 或 `SENTIDB_PASSWORD` | 一行「已引导管理员」（`4696-4697`） | 表非空 3（`appdb.py:750-753`）；没口令 3 且**不建库文件**（`4686-4691`）；带 `--role` 3（`4681-4685`） | 建 `app.db` + `principal` 一行；**不写 audit** | 不可逆（id 不自增复用，`appdb.py:343`） |
| `--add <name> [--role]` | `--password`、`--role admin|user`（缺省 user，`4721`） | 一行「已添加账号（id=…，role=…）」（`4726-4727`） | 重名 3（`appdb.py:716-717`）；没口令 3；非 admin 3 | `principal` 一行 + `audit` 一行（`4723-4725`） | 不可逆（只能 `--remove`） |
| `--list [--status]` | `--status` 是 `--list` 的附加开关（单独给 ⇒ 3，`4674-4679`） | 4 列 `id/name/role/created_at`（`4708-4712`）；加 `--status` 追加 5 列：工作区数/今日次/本月次/今日字节/凭据（`4622-4626`） | 非 admin 3 | 不写 | — |
| `--remove <name|ID>` | — | 一行「已删除账号…audit 与 quota 历史保留」（`4772-4773`） | 删最后一个 admin ⇒ 3（`4739-4746`）；账号不存在 3（`4735-4737`） | 删 `workspace`/`member`/`request`/`current_workspace`/`principal`/session 文件；保留 `audit`+`quota`；写一条 `audit`（`4758-4771`、`appdb.py:2452-2521`） | **不可逆**；别人的当前区指针会被静默清掉（`appdb.py:2414-2431`） |

**这一格里最大的两个洞**：**没有改口令的命令**，**没有改角色的命令**（`7338-7373` 的参数表里没有第三个；全仓 grep `UPDATE principal SET` / `set_password` **零命中**）。改角色只能"删了重建"，而重建拿到的是新 id（配额历史按 id 记，`appdb.py:402-409`）。

### 1.7 审计 —— `mm-audit`（仅 admin，纯读）

注册 `cli.py:7666`，参数 `7678-7686`（`--limit` 缺省 50、`--who` 等值、`--cmd` **前缀**、`--kind`），handler `4432-4488`。

| 项 | 事实 |
|---|---|
| 能查什么 | 9 列：`id / at / who / cmd / target_kind / target_src_id / seq / affected_rows / note`（`4481-4482`；列契约 `4449-4452`）。三个过滤**只有** who/cmd/kind，**没有时间范围、没有 offset/分页**（`7678-7686`、`appdb.py:1395-1405`）；`audit` 除主键无索引 ⇒ 全表扫（`appdb.py:1390-1391`） |
| 记了什么字段 | DDL 11 列：上面 9 列 + `principal_id`（可信的那一半）+ `principal_deleted`（`appdb.py:413-426`）。`who` 是**快照名**；删号后由触发器置 `principal_deleted=1`、`principal_id=NULL`，名字留着（`appdb.py:442-449`） |
| 成功返回 | 表 + `# 共 N 行，显示 M 行`（`4484-4485`）。`--limit 0` = 只数不列；负数 3（`4460-4463`） |
| 写进哪里 | **不写**（读命令不写审计，`4441-4445`） |
| 谁在写审计 | 只有 12 处：`mm-account --add`(4723) / `--remove`(4765)、`mm-workspace --create`(5199) `--rename`(5225) `--delete`(5238) `--share|--unshare`(5256)、`mm-ws-add`(5342/5407)、`mm-ws-remove`(5455)、`mm-request --approve`(5627/5674)、`mm-corpus-add|update`(6020)、`mm-corpus-delete`(6185)、`mm-config --set`(6573) |
| **谁不写** | `mm-account --init`、`mm-request --reject` / `--cancel`、`mm-workspace --select`、`mm-login` / `mm-logout`、**五条运维全部**、**语料命令的失败路径**。另：`mm-audit` / `mm-quota` / `mm-config --list` 按纪律不写 |

### 1.8 全部工作区 —— `mm-workspace --all / --delete / --share`

注册 `cli.py:7429`，参数 `7454-7483`，handler `5025-5266`。这里只列 admin 相关的三格（`--members` 也需要 admin 可读别人 private 区，见下）。

| 模式 | 参数 | 成功返回 | 失败返回 | 写进哪里 | 可逆吗 |
|---|---|---|---|---|---|
| `--all` | `--store`（必填）、`--app-db` | 表：`ws_id/name/owner/visibility/created_at/规模`（`5116-5121`）+ 一句说明（`5122-5123`） | 非 admin 3（`5110`） | 不写 | — |
| `--delete WS_ID` | `--store`、`--app-db` | 一行「已删除工作区…未决申请置 rejected；语料零字节变动」（`5241-5242`） | 不是 owner 也不是 admin ⇒ 3（`5233-5234`）；`main` ⇒ 3（`5232`） | `member` 物理 DELETE、`current_workspace`（**谁的都删**）、`workspace` 行（`appdb.py:2432-2437`）；未决申请置 `rejected`（`appdb.py:2396-2411`）；`audit` 一行（`5238-5239`） | **不可逆**：没有回收站、没有恢复命令；成员可 `mm-ws-add` 补回，但 `ws_id`/名字/创建时间没了 |
| `--share WS_ID` / `--unshare WS_ID` | — | 「已共享/已取消共享：visibility A → B」（`5260-5263`） | **仅 owner**（admin 也不行）⇒ 3（`5251-5252`） | `workspace.visibility` + `audit`（`5254-5258`） | 可逆（互相切） |
| `--members WS_ID` | — | 4 列：`kind / src_id / 加入于 at_seq / 在库里的状态`（`5144`） | 不可读 ⇒ 3（`5129-5130`） | 不写（只读语料 `get_row`） | — |

两点必须一起看：**`--delete` 没有二次确认**（对比 `mm-corpus-delete` 的 `--yes`，`6043-6080`）；**删区动别人的状态**——任何 `--select` 过这个区的人，指针被清、静默回主工作区（`appdb.py:2420-2430` 自述"如实登记的代价"）。

### 1.9 运维 —— 五条（**都不写审计、都不限 admin**）

| 命令 | 参数 | 成功返回 | 失败返回 | 写进哪里 | 可逆吗 |
|---|---|---|---|---|---|
| `mm-verify`（`mmcmd/verify.py:58`） | `--store`、`--kind`+`--src_id`（必须成对，`101-103`）、`--strict`、`--json` | 三块读数（结构/实体/未验）+ 结论；`--json` 整份可解析（`143-161`） | 有缺口 ⇒ **4**；`--strict` 且有未验 ⇒ 4；参数不合规 3（`137-141`） | **零写**（只读句柄，`105-106`、`34-36`） | 不适用 |
| `mm-rebuild`（`rebuild.py:46`） | `--store`、`--dry-run`、`--json` | `--dry-run`：每个索引的条目/活行/差，明写"一个字节都没改"（`135-159`）；真跑：重建前后合计与"少了 N 条"（`193-208`） | 只读库真跑 ⇒ 1（引擎 `_refuse_write` 原样上抛，`162-164`）；打不开 1 / 忙 2 / 损坏 4 / 版本不识 5 | 只动派生索引（`idx-*.btree`），行段/向量/版本账零字节（`51-52`）；**不写 audit** | 可重跑（幂等），但回收掉的索引项不可"恢复"——它是派生结构 |
| `mm-compact`（`compact.py:270`） | `--store`、`--dry-run`、`--json` | 账五行 + 回收行 + 结论（必含 `SIZE_NOTE`「目录不会变小」，`77`、`224`） | 只读库 1 / 忙 2 / 损坏 4 / 版本 5（`56-64`） | 调**同一个** `rebuild_indexes()`（`256`）；不回收行段/死向量日志（`9-10`）；不写 audit | 同上 |
| `mm-snapshot`（`cli.py:7885`） | `--store`、`--out`（必填）、`--force` | 快照目录 + 源库/目标 `store_id` + 各 kind 活行（`6303-6318`） | 目标非空且无 `--force` ⇒ 3；四道关系闸（同目录/祖先/内部/是文件）⇒ 3（`6259-6280`）；在快照上再快照 ⇒ 1（`6287-6291`） | 写**目标目录**；源库零字节；不写 audit（`6252-6255`） | **`--force` 不可逆**：先 `rmtree` 目标（`6281`）。快照本身不带索引（`6315`） |
| `mm-import`（`imports.py:111`） | `--store`（必须不存在或空）、`--from-raw`/`--from-jsonl` 二选一、`--embedding`、`--seal`、`--json` | 六种实体行数/边/向量/head/耗时；`--json` 键集合固定（`100-106`） | 目标非空 3（`253-273`）；JSONL 坏行 3 并报行号（`298-319`）；一条都没装进去 3（`192-197`）；中途失败 1 且**半成品目录被删**（`201-208`）；锁被占 2 | 建一个新库；**不写 `app.db`、不写 audit** | 成功即新库；失败无残留（除 `Busy`） |

---

## §2 四个问题的答案

### A. 有没有"批次"这种东西？——**不存在**（CLI 与 `app.db` 都没有）

逐个查：

| 场景 | 有没有"批" | 证据 |
|---|---|---|
| **审批** | **没有**。一次一个 `REQ_ID`（`type=int`，`cli.py:7570`）；`request` 每行是"一个人申请一个 key 进一个区"，没有 group/parent/batch 列（DDL `appdb.py:372-390`） | `cli.py:5899-5901` |
| **收录** | **没有**。位置参数恰好两个，`kind` 与 `src_id` 都不是 `nargs`（`cli.py:7597-7602`） | 同上 |
| **重抓** | **没有**。同形（`7621-7625`） | — |
| **删除** | **没有**。同形（`7648-7652`） | — |
| **导入** | **没有"批次号"落库**。一次一个文件/目录；失败**整批中止并报行号**（`imports.py:55-62`、`318-319`）——这是"批"的**语义**，不是"批的**记录**"；库建好之后就只剩行，没有"这是第几次导入" | `imports.py:171-217` |

**结构性证据**：`app.db` 八张表里没有批次表（`appdb.py:168-177`），而 `appdb.py:5-7` 明写「`annotation` / **导入批次** / `dangling_exception` 三张仍归各自 spec、**本轮不建**」。`audit` 也没有 group 列（`appdb.py:413-426`），所以连"这一次操作了 12 条"这种聚合都拼不出来——只能按 `who` + 时间肉眼归堆。

**唯一的例外，且在进程内存里**：Web 层有 `job-N`（`web_mm.py:1171-1179`，`collab.py:777-786`），`items` 里每条有自己的 `state / verdict / error / failure_kind`（`web_mm.py:1120-1168`，`collab.py:736-752`），审批页还按 `data-batch` 分组渲染（`collab.py:1252-1280`）。但它**不落盘**：`app.jobs` 是实例字典、`job_seq` 是进程内计数器，重启即失，也没有"这一批的第 3 条失败"能事后查的地方。**每一条仍是单独一次 CLI 进程**（`collab.py:730-735`）。

### B. 失败是怎么被记录的？

| 失败 | 记在哪 | 文件:行号 |
|---|---|---|
| **抓取失败**（`mm-corpus-add` / `-update`） | **只打 stderr**，退出 1。不写 `request`（没有申请）、不写 `audit`、不写 `quota` | `cli.py:6010-6015`；文案 `5928-5945` |
| **入库已提交、索引阶段失败**（语料命令） | **同样只打 stderr**（句子不同：「语料已提交（head N → M）」），**仍然不写 audit、字节账也没记**（`6017` 在异常之后，走不到） | `cli.py:5942-5944`、`6010-6015` |
| **抓取失败**（审批路径） | `request.state='failed'` + **`request.note`**（`appdb.fail_request`）；stderr 同一句；**`seq` 为 NULL ⇒ 不写 audit** | `cli.py:5804-5811`；`appdb.py:2373-2377`；不写审计的理由 `cli.py:5617-5623` |
| **审批：成员行写失败** | 回滚这一笔 → `request.note` + **audit 一行**（`affected_rows=0`，`seq=request.seq`）+ stderr | `cli.py:5680-5691`、`5607-5631` |
| **审批：目标区已删** | `request.state='rejected'` + note（`WORKSPACE_DELETED_NOTE`）；`seq` 非空则补审计 | `cli.py:5748-5758`；`appdb.py:228` |
| **审批：`seq` 越界 / 指向的实体不在库** | `request.note`；后者另加审计 | `5771-5786` |
| **删除后 K6 自检失败** | **audit 的 note** + stderr + 退出 1；删除已提交 | `6182-6193` |
| **拒绝 / 撤回** | 只写 `request.note`（`--note` 是唯一的用户输入落点）；**无 audit** | `5843`、`appdb.py:2380-2393` |
| **配额不足**（`mm-ws-add` 转申请） | **一行都不写**：`UsageError` 直接退 3，消息里有"今日已用 X/Y" | `appdb.py:907-935`；调用点 `appdb.py:2294` |
| **导入失败** | stderr + **删掉半成品目录**；无 audit | `imports.py:201-208` |
| **运维失败**（verify/rebuild/compact/snapshot） | 只有退出码 + stderr；`mmcmd/` 全目录 `_audit` **零命中** | §1.9 |
| **写操作在 Web 里的失败** | `item["error"] / verdict / failure_kind`，**进程内存**，刷新尚在、重启即失 | `collab.py:736-752`、`web_mm.py:1160-1162` |

**一句话**：失败分三档——**审批路径进 `request.note`**（唯一有持久化落点的），**语料/运维路径只有 stderr**，**配额拒绝连 stderr 之外什么都没有**。`audit` 只覆盖"已经造成了后果"的失败（语料已提交、删除已提交），不覆盖"什么都没做成"的失败。

### C. 哪些操作不可逆？

| 操作 | 不可逆到什么程度 | 有没有退路 | 证据 |
|---|---|---|---|
| `mm-corpus-delete`（非 user） | **墓碑**：行不被物理删除（`死行的字节永在`），但任何查询都看不到 | **没有恢复命令**；`mm-version --at <删除前 seq>` 仍能读旧列值；重新抓取会写新版本、key 重新变活 | `cli.py:6162-6176`、`2671-2693`；`multimodel.py:2709` |
| `mm-corpus-delete user` | **级联墓碑**：他自己的四类实体 + 挂在他回答下的**别人的评论** + follow 出入边，一个提交点 | 同上；被带走的"别人的评论"没有任何命令能单独恢复 | `cli.py:6141-6158`；`cascade.py:143-151` |
| `mm-corpus-update`（重抓） | **不覆盖旧版**：追加新版本，旧版留在版本账，`mm-history` 连墓碑列一起列出 | 可读旧版列值（`mm-version --at`），但**没有"回滚"命令**；旧版内容不会自动回来 | `cli.py:2386-2396`、`2663-2693` |
| 审批撤销 | **没有这个动作**。`done` 是终态，重复 `--approve` 只打印（`5739-5742`）；`--reject` 只对 `pending`/`approved` 生效（`5840-5842`） | 只能 `mm-ws-remove`（**仅 owner**，admin 也不行，`5312-5314`）+ `mm-corpus-delete`。配额**不退**（`5834-5837`） | 同左 |
| `mm-workspace --delete` | **物理删除**：`member` 行（`appdb.py:2435`）、`workspace` 行（`2437`）、**任何人的** `current_workspace` 指针（`2436`）；未决申请置 `rejected`（`2407-2411`） | 语料零字节变动；成员可重加；**区本身（ws_id / 名字 / 创建时间 / 可见性）没有恢复命令**；被重置的别人的取景**静默**（`2420-2430`） | `cli.py:5231-5243`；`appdb.py:1881-1894`、`2414-2437` |
| `mm-account --remove` | 删 `workspace` / `member` / `request` / `current_workspace` / `principal` / session 文件；**保留** `audit` 与 `quota` 历史 | **没有恢复命令**；id 不自增复用（`appdb.py:343`），重建同名账号是新 id，旧配额历史挂在新 id 之外 | `appdb.py:2452-2521`、`2503-2514` |
| `mm-config --set` | **可逆** | 旧值在审计 note 里（`6573-6574`），再 set 回去即可 | — |
| `mm-snapshot --force` | **`rmtree` 目标目录**（先删再写） | 无 | `cli.py:6275-6282` |
| `mm-rebuild` / `mm-compact` | 只动派生索引；可重跑 | 索引可由行段重建 | `rebuild.py:51-52` |

### D. 有没有 dry-run / 预检？

**有 `--dry-run` 的只有两条**（管理面）：

| 命令 | 开关 | 语义 | 位置 |
|---|---|---|---|
| `mm-rebuild` | `--dry-run` | 走 `recover="report"` 只读句柄：不取锁、不截孤儿尾巴、不建段；只出"每个索引条目数/活行数/差" | `rebuild.py:65`、`96-97`、`114-160` |
| `mm-compact` | `--dry-run` | 同上，只出账（`account`），`after=None` 而不是编一个 0 | `compact.py:277`、`232-244`、`196-197` |

（`migrate` 也有 `--dry-run`，那是 doc 库那条路，不在本次范围：`cli.py:6754`。）

**没有 `--dry-run`、但有前置校验的**：

| 命令 | 前置校验 | 在开库之前？ | 位置 |
|---|---|---|---|
| `mm-corpus-delete` | `--yes` / TTY 打 `yes` | **是**（取消时一个字节不写，连 LOCK 都不建） | `6132-6133`、`6062` |
| `mm-snapshot` | 目标非空、同目录/祖先/内部/是文件四道闸 | **是** | `6221-6228`、`6259-6280` |
| `mm-import` | 目标必须不存在或空；JSONL 整份先解析 | 是（连目录都不建） | `253-273`、`177-179` |
| `mm-request --approve` | 状态机 + `seq` 合法区间 fail-closed | 否（先开 `app.db`） | `5736-5746`、`5766-5786` |
| `mm-workspace --delete` | 只有权限判定 | 否 | `5232-5234` |
| `mm-account --remove` | 只有"不许删最后一个 admin" | 否 | `4739-4746` |

**没有 dry-run、也没有二次确认的**：收录、重抓、审批、删区、删账号、`--set` 阈值。删语料是唯一有确认的写操作（`--yes`）。

**读侧预检**有三条，但它们不是"写前预演"：`mm-verify`（体检，只看派生结构，`verify.py:223-231` 明写不回答数据缺口）、`mm-status`（一批 key 的状态，**唯一可重复给键的入口**，`cli.py:7270`）、`mm-audit`（事后）。

---

## §3 界面上画不出来的东西

只列命令面上**缺的**，不列怎么补。

| # | 缺什么 | 事实 | 证据 |
|---|---|---|---|
| 1 | **任何 admin 写命令都不收一批键** | 收录/重抓/删除各收一个 `kind src_id`；审批/拒绝各收一个 `REQ_ID`。全 CLI 唯一可重复键的是 `mm-status --src_id`（只读预检）与 `mm-export --from-ids`（导出） | `7597-7602`、`7621-7625`、`7648-7652`、`7570-7573`、`7270` |
| 2 | **"只重试失败的"没有入口** | `mm-request --list` 没有任何状态过滤（`appdb.list_requests` 只按 `store_id` + `requested_by`，按 id 升序）；`--approve` 对 `failed` 直接退 3（"已经结案"） | `appdb.py:2316-2325`、`cli.py:5743-5746` |
| 3 | **失败的收录/重抓查不到** | 失败只有 stderr；`audit` 里没有这一行；`request` 里也没有（这两条命令不建申请） | `6010-6015`、§2 B |
| 4 | **没有批次编号 / 逐条结果表** | 八张表里没有；`app.db:5-7` 明写"导入批次"表未建。Web 的 `job-N` 只在内存 | `appdb.py:168-177`、`5-7`；`web_mm.py:1171-1179` |
| 5 | **审批不可撤销** | `done` 终态；没有 un-approve / revoke | `5739-5742` |
| 6 | **账号改不了角色、改不了口令** | `mm-account` 只有四个模式；全仓无 `UPDATE principal SET` / `set_password` | `7357-7373`；grep 零命中 |
| 7 | **配额不能调、不能补** | 只有两本账的读口 + 阈值的写口；没有"给某人加额度/清零/冻结" | `4516-4583`、`6548-6575` |
| 8 | **审计没有时间范围、没有分页** | 三个过滤是 who/cmd-prefix/kind；只有 `--limit`，没有 `--since/--until/--offset`；无索引 ⇒ 全表扫 | `7678-7686`、`appdb.py:1390-1405` |
| 9 | **运维命令既不限 admin，也不留痕** | 五条都只要"已登录"；都不写 `audit`。所以"谁重建过索引""谁做过快照"在盘上**没有记录** | `mmcmd/` 无 `_require_admin`/`_audit`；`cli.py:6210-6319` |
| 10 | **`--all` 之后没有单区详情入口** | `--all` 只给 `ws_id/name/owner/visibility/created_at/规模`；成员明细只有 `--members`（一次一个区），没有"全部区的成员" | `5116-5121`、`7465-7468` |
| 11 | **`--members` 只有四列** | `kind / src_id / 加入于 at_seq / 在库里的状态`；没有作者/摘要/赞数/时间（spec 的八列未实现，见另一份调研 `2026-11-10-workspace-integrity-survey.md:118`） | `cli.py:5144` |
| 12 | **管理员看不到"某个 key 在哪些区"的全貌** | 成员表只有 `(ws_id, kind, src_id)`；反向查询只有 `mm-status`，而它只列当前身份**能枚举**的区（admin 也枚举不到别人的 private 区） | `cli.py:2477-2486` |
| 13 | **收录与重抓在命令面无法区分意图** | 同一份实现，只差一句文案；`add` 对已在库的实体就是 `update` | `6029-6036` |
| 14 | **治理面没有机器可读输出** | 9 条治理命令全部没有 `--json`；`mm-config --list` 连表头都没有（Web 只能按两列切） | `6548-6554`、`webpages/collab.py:652` |
| 15 | **没有"谁改了 config 的哪一项"的专门视图** | 只能从 `mm-audit --cmd "mm-config"` 里捞 note 的 `旧 → 新` 文本 | `6573-6574` |

---

## §4 事件面

**这一节只在 mm 库域（`--store`）说话。** doc 族（`--data-dir`）另有一套事件实现，凡与 mm 侧不同处单独标注——它们是两套东西，不能互相引用。

### A. 命令清单：mm 侧只有两条

| 命令 | 参数 | 返回什么形状 | 位置 |
|---|---|---|---|
| `mm-events` | `--store`（必填）、`--app-db`、`--kind`（可重复/可多值）、`--similarity`（默认 0.72）、`--threshold`（**隐藏**别名）、`--since`、`--until`、`--limit`（默认 20）、`--json` | 文本：候选数 / 跳过数 / 阈值 / 事件数 + 每事件一行「事件 N：成员 M 条 \| 首见 ~ 末见 \| 代表 a、b、c」；JSON：`event_count` + `events[]`，每个 event 带**全部** `members[]` | 注册 `mmcmd/events.py:160-200`；参数 `175-199`；文本 `782-817`；JSON `734-780` |
| `mm-timeline` | `--store`、`--app-db`、`--kind`、`--since`、`--until`、`--bucket day\|week`、`--limit`、`--json` | 文本：桶计数（方块图）+ 前 N 条明细表（时间/kind/编号/版本/摘要）；JSON：`buckets[]` + `items[]` | 注册 `202-233`；handler `848-943`；JSON `873-908` |

**其余 mm 命令都不碰事件**：`mm-agg` 只在读数里报一句"事件候选 N 条 = 同时有向量与 `created_at`"（`mmcmd/aggregate.py:943`、`1627`），不按事件分组；`mm-profile` 只判断"这件事能不能做"（`mmcmd/profile.py:76`）。`mmcmd/` 目录里除 `events.py` 之外，`event` 只出现在 `__init__.py` 的模块注册表与这两处注释里——都是对 `mm-events` 的引用，不是事件能力。

**doc 族另有四条 + 三个入口**（库域是 `--data-dir`，与本节结论无关，列全只为回答"还有没有别的"）：`events`（`cli.py:6776`）、`timeline`（`6895`）、`docs`（`6928`，事件下钻）、`rebuild`（`6939`，重放重建事件树），以及 `query --event-id`（`6812`）、`explain --event-id`（`6869`）、`docs --event-id`（`6932`）。

### B. 事件有没有持久化？——**不持久化**

| 证据 | 内容 |
|---|---|
| 契约 | 「**T4 不落库**。纯派生，每次重放。落库就有第二份真相，与 `commit.json` 是唯一提交点冲突」（`mmcmd/events.py:14-15`）；输出最后一行自述（`816`）；spec 明写「不把事件写进库」（`specs/migration/05-events.md:186`） |
| 句柄 | 两条命令都用 `cli._open_mm_store(args, recover="report")`（`708`、`855`）——report 模式不取锁、不截尾巴、不建段，所以"跑完文件集合不变"是结构性的（`42-45`） |
| 库里没有落点 | 多模型库整份 `multimodel.py` grep `event` **零命中**：没有事件段、没有事件索引、没有事件 id 列。`app.db` 八张表也没有事件表（`appdb.py:168-177`） |
| 结果活在哪 | 只在本次进程内存里：`_similarity_components()` 返回一个 `dict[int, list[_Candidate]]`（`465-509`），打印完就随进程消失 |
| Web 也不缓存 | 页面每次打开都重跑一次 `mm-events … --json`（`webpages/events_page.py:444-448`） |

**doc 侧同样不落盘**：「事件树不落盘，参数必须跟着库走」（`db.py:344-345`）；落盘的只有**参数**（`meta.json`，由 `import` 或 `rebuild --save-params` 写入：`cli.py:1638-1644`、`6947-6949`）。

### C. `event_id` 是怎么产生的、稳不稳定

**产生方式：它是"本次候选数组里的下标"，不是内容的摘要。**

1. 候选先按 `(created_at, kind, str(src_id))` 排序（`_ordering`，`events.py:402-409`；排序在 `715` 处执行）。
2. 时间窗 `--since/--until` 在排序**之后**过滤（`719-723`）⇒ 进聚类的数组 `inside` 是"排序后的一段"。
3. Union-Find 的根**永远取较小的下标**（`491-497`），分组键就是这个根 ⇒ **事件号 = 组内最小下标**（注释原文 `469-471`）。
4. 下标是"候选数组里的第几个"，所以它跟**本次参数与当前数据**绑死。

**稳定性逐档说：**

| 情形 | 事件号会不会变 | 依据 |
|---|---|---|
| 同一份库、同一套参数（`--kind/--since/--until/--similarity` 全同）跑两次 | **不变**（逐条相同） | `14-15` 的 T4 可判定表述；`52-60`；`816` |
| 打乱输入顺序 / 用相反插入顺序装同一批数据 | **不变**（连通分量是图的属性，根取最小下标） | `52-60`、`491-497` |
| 改 `--kind`（候选集合变了） | **会变**：数组重排，被移除条目之后的号整体平移（哪些号变取决于它们排在哪） | `346-364`（`_selected_kinds`）、`402-409` |
| 改 `--since/--until` | **会变**：窗口在排序后切，`inside` 的起点变了 | `719-723` |
| 库里新增/删除任意一条排序更早的内容 | **会变**：那条插进数组前部，之后所有下标 +1 | `402-409` + `469-471` |
| 改 `--similarity` | **会变**（分组本身变了，根也跟着变） | `499-509` |

**具体的反例（由代码直接推出，不需要跑）**：候选 `[A, B, C]`，`B`、`C` 相似 ⇒ 组根 = 1（B 的下标）⇒ `event_id=1`。此时收录一条发布时间早于 A 的新内容 `Z`（与谁都不相似），排序变成 `[Z, A, B, C]`，`B` 的下标变 2 ⇒ **同一个事件（B+C）的 `event_id` 从 1 变成 2**，而它的成员一条没变。这是"编号即下标"的直接后果。

⚠️ 一条容易误读的边界：`--limit` **不影响** `event_id`（它只在渲染时截断：`806`；JSON 里遍历全部 `views`，`757-758` 只把 `shown` 当成一个读数）。所以"少显示几个"是安全的，"少算几个"没有入口。

### D. `canonical_event` 是什么？——**doc 侧事件树的别名解析器，与 mm 事件无关**

| 项 | 事实 |
|---|---|
| 定义 | `events/engine.py:341-347`：`while event_id in self._alias: event_id = self._alias[event_id]`（`336-339` 是私有实现） |
| 别名从哪来 | `_merge()` 把被并入者的 id 写进 `_alias`，并在 Event 上记 `merged_into`（`409-414`；字段定义 `engine.py:33`） |
| 它意味着什么 | **确实意味着"事件有别名合并"这回事**——但只发生在 doc 侧的 BIRCH / CF-tree 增量引擎里：两个质心过近的活跃事件会被合并，旧 id 变成别名，指向存续事件（合并条件见 `356-397`，状态 `MERGED` 见 `18-22`） |
| 谁在用 | `db.py:558`、`2326`、`2554`、`2589`（文档→事件反查每次都要过一遍）；`pipeline.py:107-118`；`web.py:437`；`cli.py:1262`（`query --event-id`）、`1447`（`docs` 下钻，还会打印「事件 N 已并入 M」，`1458-1459`） |
| mm 侧用不用 | **零使用**：`mmcmd/events.py` 里没有 `canonical_event`；连通分量没有"合并"这个动作、没有 `MERGED` 状态、没有别名表（`465-509`） |

**所以不能把它当成 mm 事件的别名机制。** 它是"两套事件实现"里那一套的内部细节：doc 侧的事件是**增量累积**出来的（有出生、合并、归档、回燃），mm 侧的事件是**一次性切**出来的（没有生命周期）。同一个词在两处指的不是同一件事。

### E. 有没有"事件成员列表"能查或导出？——**能整批拿，不能按号查**

| 能力 | 有没有 | 证据 |
|---|---|---|
| 一次拿到**所有**事件的成员 | **有**：`mm-events --json` 的每个 event 都带 `members[]`（`kind` / `src_id` / `created_at` / `version_seq`），且 `--limit` 不裁剪 JSON | `758-775`、`757`、`197` |
| 「给一个 `event_id`，只列它的成员」 | **没有**：`mm-events` 不收 `--event-id`（参数表 `175-199`）。唯一办法是用**完全相同的参数**重跑整条命令，再按号去 `events[]` 里挑——而号本身按 C 会漂 | 同左 |
| 文本形态看全部成员 | **没有**：只打「代表」= 组内时间最早的 3 条 | `522-529`、`806-811` |
| 导出成制品 | **没有**：`mm-export` 的三个来源是 `--kind` / `--from-query` / `--from-ids`，没有"事件"这一源 | `mmcmd/exports.py:205-212` |
| doc 侧有没有"按事件列成员" | **有**，但那是另一个库：`docs --event-id <ID>`（`--data-dir`，`required=True`）列出该事件（含别名）下的文档，按时间升序，输出 `# / doc_id / 来源 / 时间 / 文本片段` | `cli.py:6928-6937`、`1427-1474` |
| Web 页面怎么显示 | 用 `--json` 的 `members` 渲染「全部 N 条」（`<details>` 折叠），成员链到 `/db/row/<kind>/<src_id>` | `webpages/events_page.py:487-502`、`422-428` |

**注意**：现有页面从头到尾**不显示 `event_id`**（`webpages/events_page.py` 全文 grep `event_id` **零命中**；成员链接用的是 `kind/src_id`，`422-428`）。也就是说今天没有任何地方把"事件号"当成一个可以给用户看、可以复述的标识。

### F. 有没有"确认 / 命名 / 标记 / 删除事件"？——**一条都没有**

| 想做的事 | 有没有入口 | 证据 |
|---|---|---|
| 确认（confirm）/ 忽略 | 没有 | 两条命令都是只读句柄（`708`、`855`），参数表里没有写开关（`175-199`、`218-232`） |
| 命名 / 打标签 | 没有 | 同上；`_Candidate.label` 是 `kind/src_id` 字符串（`248-251`），不是用户可写的标签 |
| 改状态 / 删除事件 | 没有 | 库里没有事件表可写（§4.B） |
| doc 侧有没有 | 只有"重放重建"与"把**参数**存进 meta.json"：`rebuild`（`6939-6950`，`--save-params`）、`import`（`6731`）；没有"确认/命名/删除某个事件"的命令 | 同左 |

**所以人只能看事件，不能对事件做任何决定。** 它甚至不能"被否定"——没有一个地方能记录"这个簇不是一件事"。

### G. 散落在各命令上的事件相关参数

**mm 侧（只有这两条，且没有 `--event-id`）：**

| 命令 | 事件相关参数 | 位置 |
|---|---|---|
| `mm-events` | `--kind`、`--similarity`、`--threshold`（隐藏别名）、`--since`、`--until`、`--limit`、`--json` | `175-199` |
| `mm-timeline` | `--kind`、`--since`、`--until`、`--bucket`、`--limit`、`--json` | `215-232` |

**mm 侧没有任何命令接受 `--event-id` / `--event-ids` / `--event-of`**（`cli.py` 的 `mm-*` 参数表里 grep 零命中；`event_id` 只作为 `_EventView` 的字段与输出键出现：`416`、`760`、`809`）。

**doc 侧（`--data-dir`）才有事件参数，两类：**

| 类 | 参数 | 挂在哪 |
|---|---|---|
| 指定"哪个事件" | `--event-id` | `query`（`cli.py:6812`）、`explain`（`6869`）、`docs`（`6932`，**必填**） |
| 指定"事件树怎么切"（10 个） | `--threshold`、`--absorb-radius`、`--merge-distance`、`--cooldown-seconds`、`--burst-min-size`、`--merge-window-seconds`、`--merge-max-candidates`、`--n-exemplars`、`--branching-factor`、`--max-leaf-entries`（`1603-1628`） | `import`(6731)、`info`(6747)、`events`(6785)、`query`(6853)、`explain`(6892)、`timeline`(6925)、`docs`(6936)、`rebuild`(6949)、`update`(7012) |

后 10 个是"树怎么切"，不是"哪个事件"——它们与 mm 侧的 `--similarity` 是**两套不可互换的坐标系**（CF 半径 vs 余弦阈值，`1605-1606` 与 `events.py:19-20`）。

### §4 的一句判断

> **事件在这个库里，现在是"一次算出来的东西"，不是一个"可以指认的东西"。**

三句依据：**①库里没有它的任何字节**（§4.B，report 句柄 + 无落点）；**②它的编号是本次候选数组的下标**，改 `--kind` / 改时间窗 / 库里多一条更早的内容，号就整体平移，而成员一条没变（§4.C）；**③除了"整批重算再按号挑"，没有任何入口能按号取回它，也没有任何入口能对它做决定**（§4.E / §4.F）。

---

## §5 只读声明

- **改了 0 个字节的代码、动了 0 条数据。** 本文是本轮唯一写出的文件。
- **没有跑 CLI**（`python -m sentidb.cli …` 一次都没有）：跑 `mm-*` 会 `ensure_schema` 建表、`--init` 会建库、`mm-login` 会写 session 文件——都不属于"只读"。所以本文所有参数表、返回形状、退出码都是**源码事实**（`add_parser` / `add_argument` / handler / DDL / docstring），不是运行时实测。
- 没有碰 `data/`、`app.db`、`_scratch/`、`build/`。

**明确"未找到"的十二项**（否定性结论，供质疑）：

| 找什么 | 结果 |
|---|---|
| `app.db` 里的批次表 / batch_id 列 | **未找到**（八张表 `appdb.py:168-177`；`5-7` 明写批次表未建） |
| 任何"撤销审批 / un-approve / revoke" | **未找到**（`done` 是终态，`5739-5742`） |
| 任何"恢复已删语料 / 撤销墓碑 / undelete" | **未找到**（全仓 grep `undelete` / `restore` 只有存储层崩溃恢复与界面"恢复默认"） |
| 任何"改口令 / 改角色" | **未找到**（无 `UPDATE principal SET`、无 `set_password`） |
| admin 命令上的批量键入参 | **未找到**（除只读的 `mm-status --src_id` 与导出的 `--from-ids`） |
| `mm-request --list` 的状态/时间过滤 | **未找到**（`appdb.py:2316-2325`） |
| `mm-audit` 的时间范围 / offset | **未找到**（`7678-7686`） |
| 治理面命令的 `--json` | **未找到**（只有 `mm-verify`/`mm-rebuild`/`mm-compact`/`mm-import` 有） |
| 事件表 / 事件段 / 事件 id 列（任何持久化落点） | **未找到**（`multimodel.py` 全文无 `event`；`app.db` 八张表无事件；§4.B） |
| 任何命令按 `event_id` 取回一个事件（mm 侧） | **未找到**（`mm-events` / `mm-timeline` 参数表无 `--event-id`，`175-199`、`215-232`） |
| 事件的确认 / 命名 / 标记 / 删除 | **未找到**（两条命令只读；§4.F） |
| `mm-export` 的"事件"来源 | **未找到**（三个来源 `--kind` / `--from-query` / `--from-ids`，`exports.py:205-212`） |
