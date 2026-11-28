# 前端 vs 命令面：机读核对

**日期**：2026-11-15
**方法**：`py -3.11 -m sentidb.cli <子命令> --help`（43 条 `mm-*` 逐条跑）+ 读 `specs/2026-11-14-frontend-master-design.md`。
**范围**：**只读 `--help`，不建库、不跑真数据、不读 HTML 稿子**。凡是"只能靠真跑才知道"的，一律进 §4，不在这里下结论。
**上一轮**（10 屏 × 全交互 × 真跑）中断无产出；这一轮收窄为命令面清单 + 总纲能力对表。

---

## §0 一句话结论

命令面**比总纲需要的还宽**——总纲 §6 里列的 12 条"画着但跑不起来"，其中 9 条现在有命令了。
真正的硬边界只剩三类：**批量**（入区 / 预检 / 审批）、**按实体反查**（用户→事件归属）、**全库分布类读数**（洛伦兹撞基数闸）。
另有一个**必须先修的缺陷**：`mm-vector --help` 直接崩（见 §1 末）。

---

## §1 命令面总表（43 条 `mm-*`）

**列义**：`读/写` = 是否动盘（含 `app.db`）；`输出` = 人读表 / `--json` / 制品（`--into`）/ 文件（`--out`）。
**所有 `mm-*` 都带 `--app-db PATH`**（§1 的表里不再重复列），要语料的还带 `--store`。

### 1.1 读面 · 查询（14 条）

| 命令 | 关键参数 | 读/写 | 输出 |
|---|---|---|---|
| `mm-query` | `--workspace` `--embedding` `--file` `--verify` `[语句…]` | 读 | 人读表（**无 `--json`**） |
| `mm-relational` | `--kind…` `--id` `--author` `--min-voteup` `--where` `--since` `--until` `--select` `--join` `--statement` `--file` `--limit` `--offset` `--random` `--random-seed` `--defect` `--order` `--workspace` `--from` `--event` `--among` `--among-via` `--allow-stale` `--into` `--force` `--json` | 读（`--into` 写制品） | 表 / JSON / 制品 |
| `mm-hybrid` | `--workspace` `--follower`（必填）`--min-voteup` `--query`（必填）`-k` `--order {auto,graph_first,relational_first,vector_first}` `--embedding` `--verify` `--explain` | 读 | 人读表（**无 `--json`**） |
| `mm-vector` | `--similar` `--vector` `--kind` `-k` `--workspace` `--project 2` `--select` `--allow-stale` `--from` `--into` `--force` `--embedding` | 读（`--into` 写） | 表 / 制品（**无 `--json`**） |
| `mm-events` | `--kind…` `--similarity` `--since` `--until` `--limit` `--workspace` `--into` `--force` `--json` | 读（`--into` 写） | 表 / JSON / 制品 |
| `mm-timeline` | `--kind…` `--since` `--until` `--bucket {day,week}` `--limit` `--workspace` `--json` | 读 | 表 / JSON |
| `mm-graph` | `--seed` `--hops` `--path A B` `--max-depth` `--relation` `--direction {out,in,both}` `--among` `--workspace` `--allow-stale` `--into` `--force` `--json` | 读（`--into` 写） | 表 / JSON / 制品 |
| `mm-graph-stats` | `--mode {degree,components,community}`（必填）`--relation` `--direction` `--among` `--workspace` `--allow-stale` `--into` `--force` `--json` | 读（`--into` 写） | 表 / JSON / 制品 |
| `mm-agg` | `--kind…` `--since` `--until` `--by DIM…`（0–2 个；列名 / `@day/@week/@month/@quarter/@year/@hour/@weekday/@len`）`--measure`（≤3：`count/sum:C/mean:C/p50:C/p90:C/p99:C/min:C/max:C/uniq:C`）`--top N` `--where` `--from` `--workspace` `--event` `--into` `--force` `--allow-stale` `--json` | 读（`--into` 写） | 表 / JSON / 制品 |
| `mm-explain` | `--similar` `--vector` `--kind` `--workspace` `-k` `--run` `--json` | 读 | 表 / JSON |
| `mm-info` | `--json` | 读 | 表 / JSON |
| `mm-stats` | `--kind` `--stale [天]` `--commits` `--json` | 读 | 表 / JSON |
| `mm-profile` | `--kind` `--json` | 读 | 表 / JSON |
| `mm-status` | `--kind`（必填，**单值**）`--src_id`（必填，**单条**）`--workspace WS_ID\|main` `--json` | 读 | 表 / JSON |

### 1.2 读面 · 版本与账（6 条）

| 命令 | 关键参数 | 读/写 | 输出 |
|---|---|---|---|
| `mm-history` | `kind src_id`（位置参数）`--as-of SEQ` `--json` | 读 | 表 / JSON |
| `mm-version` | `--kind` `--src_id` `--at SEQ` `--json` | 读 | 表 / JSON |
| `mm-audit` | `--limit` `--who` `--cmd` `--kind` `--json` | 读 | 表 / JSON（**无 `--outcome` 过滤**） |
| `mm-quota` | `--all` `--principal` `--json` | 读 | 表 / JSON |
| `mm-batch` | `--store` `--list` `--show B` `--limit` `--state` `--json` | 读 | 表 / JSON |
| `mm-repro` | `--stamp FILE \| --check FILE` `--command` `--statement` `--argv K=V` `--embedding-side` `--score-digits` `--score-column` `--json` | 读库 + 写档案 | 表 / JSON / 档案 |

### 1.3 事件（4 条）

| 命令 | 关键参数 | 读/写 | 输出 |
|---|---|---|---|
| `mm-event` | `--event E-001` `--version N` `--json` | 读 | 表 / JSON |
| `mm-event-list` | `--rebuild` `--json` | 读 | 表 / JSON |
| `mm-event-sign` | `--from` `--cluster 摘要` `--name` `--event` `--add` `--remove` `--withdraw` `--reason` `--dry-run` `--allow-stale` `--json` | **写** | 表 / JSON |
| （事件进条件） | 见 `mm-relational --event` / `mm-agg --event` | — | — |

### 1.4 制品 · 导入导出（7 条）

| 命令 | 关键参数 | 读/写 | 输出 |
|---|---|---|---|
| `mm-import` | `--from-raw DIR` `--from-jsonl FILE` `--embedding {hash,bge,semantic}` `--seal` `--json` | **写**（建新库） | 表 / JSON |
| `mm-export` | `--out DIR`（必填）`--kind…` `--from-query FILE` `--from-ids FILE` `--from NAME` `--format {jsonl,csv}` `--bundle {full,data}` `--columns` `--with-html` `--vectors {none,text,f32b64}` `--at SEQ` `--limit` `--offset` `--max-bytes` `--workspace` `--allow-stale` `--allow-missing` `--no-bom` `--force` `--embedding` | 读库 + **写文件** | 文件（**无 `--json`**） |
| `mm-snapshot` | `--out DIR`（必填）`--force` | 读库 + **写目录** | 人读表（**无 `--json`**） |
| `mm-restore` | `--from DIR` `--to DIR`（均必填）`--force` `--no-rebuild` `--dry-run` `--json` | **写** | 表 / JSON |
| `mm-rekey` | `--from NAME` `--via 列` `--kind` `--into` `--force` `--drop-missing` `--allow-stale` `--json` | 读（`--into` 写） | 表 / JSON / 制品 |
| `mm-crawl` | `--start` `--status` `--stop` `--retry B` `--batch B` `--from` `--ids` `--kind` `--task` `--limit` `--allow-stale` `--force` `--foreground` `--dry-run` `--json` | **写**（独立进程） | 表 / JSON |
| `mm-rebuild` | `--dry-run` `--json` | **写**（派生索引） | 表 / JSON |

### 1.5 运维（4 条）

| 命令 | 关键参数 | 读/写 | 输出 |
|---|---|---|---|
| `mm-compact` | `--dry-run` `--json` | **写** | 表 / JSON |
| `mm-verify` | `--kind` `--src_id` `--strict` `--json` | 读 | 表 / JSON |
| `mm-info` / `mm-stats` | 见 1.1 | 读 | — |

### 1.6 治理 · 身份与区（8 条）

| 命令 | 关键参数 | 读/写 | 输出 |
|---|---|---|---|
| `mm-account` | `--init NAME` `--add NAME` `--list` `--status` `--disable` `--enable` `--passwd` `--remove NAME\|ID` `--role {admin,user}`（**只用于 `--add`**）`--password` `--json` | 写 `app.db` | 表 / JSON |
| `mm-login` | `--store`（必填）`--password` + `name`（位置） | 写 session | 人读表（无 `--json`） |
| `mm-logout` | `--principal NAME\|ID` | 删 session | 人读表（无 `--json`） |
| `mm-workspace` | `--list` `--all` `--members WS_ID` `--create NAME` `--select WS_ID\|main` `--update WS_ID` `--dry-run` `--rename` `--delete` `--share` `--unshare` `--json` | 写 `app.db` | 表 / JSON |
| `mm-ws-add` | `--workspace WS_ID` `--title` `--json` + `kind src_id`（位置，**一次一个**） | 写 `app.db`（主库无 ⇒ 转申请 + 扣配额） | 表 / JSON |
| `mm-ws-remove` | `--workspace WS_ID` `--json` + `kind src_id`（**一次一个**） | 写 `app.db` | 表 / JSON |
| `mm-request` | `--mine` `--cancel REQ_ID` `--list` `--approve REQ_ID` `--reject REQ_ID` `--note` `--json` | 写 `app.db`（`--approve` 还会写语料） | 表 / JSON |
| `mm-config` | `--list` `--set KEY VALUE` `--json` | 写 `app.db` | 表 / JSON |

### 1.7 语料写（3 条）

| 命令 | 关键参数 | 读/写 | 输出 |
|---|---|---|---|
| `mm-corpus-add` | `--strict-fields` + `kind src_id`（位置） | **写**（仅 admin） | 人读表（**无 `--json`**） |
| `mm-corpus-update` | `--strict-fields` + `kind src_id` | **写**（仅 admin） | 人读表（**无 `--json`**） |
| `mm-corpus-delete` | `--yes`（必填）+ `kind src_id` | **写**（仅 admin） | 人读表（**无 `--json`**） |

### 1.8 两条必须先知道的缺陷

1. **`mm-vector --help` 崩。** 退出码 1，末尾是
   `ValueError: unsupported format character '?' (0x7167) at index 90` —— help 字符串里有未转义的 `%`（位置在"…照…"那句）。
   后果：**前端/人无法从 `--help` 读到这条命令的参数表**。本表的 `mm-vector` 那一行是靠
   `mm-vector`（不给参数）打出的 usage 补出来的。这不是"没命令"，是"命令的说明书打不开"。
2. **六条命令没有 `--json`**：`mm-query` / `mm-hybrid` / `mm-vector` / `mm-export` / `mm-snapshot` /
   `mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete`（共 8 条，其中 4 条是语料写）。
   界面要么解析人类表格，要么这 8 处拿不到结构化回执——与 `decisions.md` T-20（17 条治理面 `--json`）是**两批不同的命令**，别混。

---

## §2 总纲要的界面能力 → 有没有命令

**图例**：✅ 有命令（参数写全）｜🟡 半（能算出来，但要两条以上命令拼 / 或返回值不全 / 或只能逐条）｜❌ 没命令｜❓ 只看 `--help` 判不了（进 §4）

### 2.1 门口（01）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 账号 + 口令登录 | ✅ `mm-login --store S --password P name` | — |
| 登出 | ✅ `mm-logout --principal NAME` | — |
| 游客只读进总库 | 🟡 无 session 时白名单 4 条：`mm-info` / `mm-profile` / `mm-stats` / `mm-relational` | **分组（`mm-agg`）、聚类（`mm-events`）、走图（`mm-graph*`）不在白名单** ⇒ 游客进总库看得见仪表盘，**点不动"算"** |
| 规格带：实体行 / 边 / 向量 / 索引数 | ✅ `mm-stats`（`实体行 / 边 / 节点 / 向量行 / 版本索引 / 孤儿尾巴`）+ `mm-info`（`索引数`） | — |
| 规格带：观测窗 / 内容时间范围 | ✅ `mm-profile`（`观测窗：N 次提交 · t0 → t1`、`内容时间：min → max`，且逐 kind 一行） | — |
| 「357 份录制」这类抓取计数 | ❌ | 没有读 raw 目录的命令（`mm-import --from-raw` 只写） |
| 「不能回答什么」的清单 | ✅ `mm-profile` 的 10 种缺口码 + 12 条可问性 | — |

### 2.2 选区页（02）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 我建的区 / 别人 shared 给我的区 + 规模 + 当前区 | ✅ `mm-workspace --list` | — |
| 区卡片「上次进入」 | ✅ `mm-workspace --list`（`last_entered_at`） | — |
| 区卡片「N 条可更新」 | 🟡 `mm-workspace --update WS_ID --dry-run` 报「观测于 … · N 条可更新 → 更新到 …」 | **`--list` 不返回这个数**（`decisions.md` M2b 明写"N-03 只放在 `--update --dry-run` 上"）。要画 3 张卡就得跑 3 次 `--update --dry-run`。**缺的是 `--list` 的一个返回值，不是一条命令** |
| 区卡片「类型混比」 | 🟡 `mm-workspace --members WS_ID` 给每个成员的 kind | 逐条取回全部成员行（≤1000）再客户端计数；**没有"按 kind 计数的区读数"** |
| 新建区 | ✅ `mm-workspace --create NAME` | — |
| 我的申请（`2 条在等`） | ✅ `mm-request --mine` | — |
| 管理员「待批申请」数 | ✅ `mm-request --list`（仅 admin） | — |
| 管理员「抓取失败」数 | 🟡 `mm-audit`（`audit.outcome` 已在盘上） | **`mm-audit` 没有 `--outcome` 过滤**，只能取回再客户端筛 |
| 管理员「提交」数 | ✅ `mm-info`（`head` / `next_seq`） | — |
| 管理员「上次体检」时间 | ❌ | `mm-verify` 是**读命令、不写审计**（`decisions.md` M7a），盘上没有"上次体检是什么时候" |
| 管库四动作：收录 / 重抓 / 删除 / 全库查 | ✅ `mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete --yes` / `mm-relational`（不带 `--workspace`） | — |
| 入口：账号与配额 / 审计 / 全部工作区 / 体检与重建 | ✅ `mm-account --list` / `mm-quota --all` / `mm-audit` / `mm-workspace --all` / `mm-verify` `mm-rebuild` | — |

### 2.3 工作区（21）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 身份条：条数 | ✅ `mm-workspace --list`（规模） | — |
| 身份条：作者数 / 内容时间 | 🟡 `mm-agg --store S --workspace W --by kind`（分母）+ `mm-agg --workspace W --by @year` | 作者数要 `--by author`——见下方基数闸；内容时间用 `@year/@month` 分桶近似 |
| 身份条：`观测于 11-08 14:22 · 库已到 11-13 22:41` | 🟡 `mm-workspace --update --dry-run`（区的观测时间）+ `mm-stats --commits`（`seq → 入库时间`） | 两个数**两个来源**；`--list` 里拿不到区的观测时间 |
| 「更新」= 推到 head | ✅ `mm-workspace --update WS_ID`（仅 owner） | — |
| 类型 chip / 字段条件 / 时间窗 / 数值区间 | ✅ `mm-relational --kind … --where "…" --since … --until …` | — |
| 或组 | ❓ `mm-relational --where` | `--where` 收不收 `or` 只看 help 判不了 |
| 语义条件（种子文本 + 阈值 + top-k） | 🟡 `mm-vector --similar "…" -k N`（`--kind` / `--workspace` 可加）；或 `--statement` 里的 `SIMILAR` | `mm-vector` **没有阈值参数**（只有 `-k`）；`SIMILAR` 走 `--statement`，**不是 `--where` 的一行条件**，与条件构建器"一行一条"的形状对不上 |
| 关系条件（此人 N 跳内 + 方向） | 🟡 两步：`mm-graph --seed T --hops N --direction out --into g` → `mm-relational --among g --among-via author_id` | **没有一条命令能"图条件 × 行条件"一次算完**（`--among` 吃的是制品，不是 `--seed`） |
| 混合模板（`auto/graph_first/…`） | 🟡 `mm-hybrid --follower --min-voteup --query -k --order …` | 它是**固定管道**（两个条件必填、只有两个关系参数），不能作为条件构建器里的一行被组合 |
| 算：分组（作者 / 年 / 类型 / 月桶 / 两维） | ✅ `mm-agg --by author` `--by @year` `--by kind` `--by @month` `--by kind @year` | — |
| 算：聚类 | ✅ `mm-events --similarity S --workspace W --into ev` | — |
| 算：走图读数（度数 / 连通分量 / 社群） | ✅ `mm-graph-stats --mode degree\|components\|community --workspace W` | — |
| 算：分布视图的真坐标 | ✅ `mm-vector --project 2`（`px`/`py` 进合成列，可 `--into` 带走） | — |
| 执行按钮带命中数 | ❓ `mm-relational --limit 0` / `--json` 的 `readings` | 只看 help 判不了"只算数不取行" |
| 结果头四样（命中 / 显示 / 扫了多少行 / 用时） | ❓ `mm-relational --json`（`readings`）；`mm-explain` 给计划与代价 | `mm-relational` **没有 `--explain`**；`mm-explain` 是另一条命令、参数面不同，且不含"用时" |
| 排序 | ✅ `mm-relational --order=-voteup`（`-` 前缀降序，负值要写成 `--order=-x`） | — |
| 「再给 50 条」 | ✅ `--limit 50 --offset 50` | — |
| 随机抽 50 条 | ✅ `mm-relational --random 50 --random-seed 20261114` | — |
| 左栏分面：类型 / 年份计数 | ✅ `mm-agg --by kind` / `--by @year` | — |
| 左栏分面：**作者计数** | ❌（全库）/ ✅（区内小基数） | `mm-agg` 有**基数闸：组数 > 10000 ⇒ 退 3**。总库 12.6 万作者 ⇒ **"作者"这一档分面在总库上跑不出来**。区内（≤1000 键）可以 |
| 完好度 8 个标签点穿 | 🟡 `mm-relational --defect no_vector\|dangling\|multi_version`（`dangling:answer.author_id` 逐列） | **只有 3 个码**。稿子上的 `stale`（恒空列）/ `tomb`（墓碑）/ `pending` / `approved` / `rejected` **都不是行条件**（`mm-profile` 有 `all_null` 读数但筛不了行；申请状态在 `mm-request` 里，不在内容行上） |
| 选中批量：加进区 | 🟡 `mm-ws-add --workspace W --title T kind src_id`（**一次一个**） | 无批量入口；N 条 = N 次调用，且主库无的每条都会扣一次配额 |
| 选中批量：移出 | 🟡 `mm-ws-remove --workspace W kind src_id`（**一次一个**） | 同上 |
| 选中批量：导出 | ✅ `mm-export --out D --from-ids FILE --format csv --bundle data` | — |
| 选中批量：命名 | ❌ | 没有"给一批键起名"的实体（制品 `--into NAME` 是命名**结果**，不是命名**选区**） |
| 撤销上一个动作 | ❌ | 没有 undo 命令；`mm-ws-remove` 能反向抵消，但那不是撤销（配额/审计不回退） |
| 加东西：键预检（在库 / 要抓 / 不认得） | 🟡 `mm-status --kind K --src_id ID`（**单值、单条**） | 200 行 CSV ⇒ 200 次调用；**没有批量预检** |
| 加东西：CSV 导入名单 | 🟡 同上（逐条 `mm-ws-add`） | 无 `--ids FILE` 入区入口 |
| 加东西：去总库里找（语义 / 字面 / 年份） | ✅ 字面 = `mm-relational --where 'body_text contains "…"'`；语义 = `mm-vector --similar "…" -k N`；年份 = `--since/--until` | — |
| 加东西：全加入 | 🟡 同"选中批量：加进区" | 逐条 |

### 2.4 内容抽屉（12）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 读一条（列值 + 正文全文） | ✅ `mm-relational --kind answer --id ID --select body_text,created_at,voteup_count` | — |
| 发布钟（`created_at`） | ✅ 同上 | — |
| 观测钟（这条最后一次被看是什么时候） | ✅ `mm-history answer ID`（每条一版、带入库时间） | — |
| 「共 N 个版本 · 你看的是哪一版 · 库已到哪一版」 | ✅ `mm-history`（版本序列 + `seq`）+ `mm-version --at SEQ` + `mm-stats --commits`（`seq → 时间`，把 `#N` 换成观测时间，符合 D-02 显示口径） | — |
| 出处（`从问题 X 第 1 页抓到`） | ❌ | N-11：抓取路径只在 `request.task_key` 上，**挂在 request 行、没落到内容行**；`mm-request --list` 也只在审批时看得到。内容抽屉里**这一行没有来源** |
| 移出这个区 | ✅ `mm-ws-remove --workspace W answer ID` | — |
| 加进另一个区 | ✅ `mm-ws-add --workspace W2 --title T answer ID` | — |
| 「没有打开完整页」（D-04） | —（设计如此，不需要命令） | — |

### 2.5 人的抽屉（13）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 名字 / url_token / 机构 / VIP / 粉丝 | ✅ `mm-relational --kind user --id ID --select name,url_token,is_org,is_vip,follower_count` | — |
| 「抓取：资料页 + 一跳关系」 | ✅ `mm-relational --kind user --id ID --select depth,detail_state`（`depth 0/1/2` + `full/list`） | 这是**近似**：`depth` 是抓取深度，不是"抓了哪几页" |
| 「他在你这个区里 5 条」 | ✅ `mm-relational --kind answer --author TOKEN --workspace W --limit 0`（或 `--json` 数行） | 时间范围要客户端从行里取 min/max |
| 「在库里 340 条回答、12 篇文章」 | ✅ 两次 `mm-relational --kind answer\|article --author TOKEN`（数行）；或 `--kind user --select answer_count,articles_count` | 两个数**不同源**：`user.answer_count` 是平台自报，`--author` 数出来的是**库里真有**的条数。稿子写"在库里"，必须用后者 |
| 关注 4 / 被 2 | ✅ `mm-graph-stats --mode degree --among <只有他的键集>`（或 `mm-graph --seed --hops 1 --direction out/in` 数行） | — |
| 「其中在本区 3 人」 | 🟡 `mm-graph --seed T --hops 1 --direction out --workspace W` | `--workspace` 的语义是"两端都在区里"（`decisions.md` M2c），所以**起点不在区里时结果是 0**，不是"邻居里在区的有几个" |
| 「只看他」 | ✅ `mm-relational --author TOKEN` | — |
| 「他在这区里的 5 条」列表 | ✅ `mm-relational --kind answer --author TOKEN --workspace W --order=-created_at --limit 5` | — |

### 2.6 人的完整页（22）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 「他说了什么」表格 | ✅ `mm-relational --author TOKEN [--workspace W] --order=-created_at` | — |
| 表格右上导出 | ✅ `mm-export --out D --from-ids FILE --format csv`（`--bundle full\|data`） | — |
| 「关系」页签：他关注的人 + 粉丝数 | 🟡 两步：`mm-graph --seed T --hops 1 --direction out --into g` → `mm-relational --from g --kind user --select name,follower_count` | 图上节点只有 `kind/src_id/url_token`，**名字与粉丝要回表** |
| 「关系」页签：在区里 / 在库里 / 没有记录 | 🟡 `mm-status --kind user --src_id ID --workspace W`（逐条） | 三态要靠逐条 `mm-status`；没有批量 |
| 「事件」页签（他属于哪些簇） | ❌ | **按实体反查事件归属没有命令**：`mm-event --event E-001` 是"给号取成员"，反向（给成员找号）没有。`mm-event-list --json` 的 `unsigned` 只给候选摘要与成员数，**不给成员键** |
| 「时间」页签（340 条按月，区里/库里两色） | 🟡 两次 `mm-agg --kind answer --author TOKEN --by @month`（带 / 不带 `--workspace`） | 两色 = **两个数两个来源**，§2⑧ 的"同一事实两处不同数"风险在这 |
| 「他在库里还有 335 条不在你的区里」 | 🟡 库里总数 − 区内数（两条命令相减） | 相减本身没有命令；且见上一条的"两个来源" |
| 「全部投影进来」 | ❌ | 无批量入区：`mm-ws-add` 一次一个，335 条 = 335 次调用（主库无的还会各扣一次配额 + 走申请） |

### 2.7 问题抽屉（15）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 编号 / 标题 / 提问时间 / 更新时间 | ✅ `mm-relational --kind question --id ID --select src_id,title,created_at,updated_at` | — |
| 「你在区里收了它的 8 个回答」 | ✅ `mm-relational --kind answer --workspace W --where 'question_id = "ID"'` | 时间范围客户端取 min/max |
| 「在库里共 87 个回答」 | ✅ 同上不带 `--workspace` | — |
| 「答的人：87 个回答来自 43 个人 · 前 3 位占 31%」 | ✅ `mm-agg --kind answer --where 'question_id = "ID"' --by author --measure count --top 3`（`--top` 会把其余合成一行「其余 N 组 X 条」） | 占比要客户端拿"其余"反算；**注意**：总纲 §3.7 说"一个人对一个问题只有一条回答 ⇒ 回答数 = 答主数"，而这张稿写 87 回答 / 43 人——**稿子与总纲自相矛盾**，见 §3 |
| 「区里的这几条代表」 | ✅ `mm-relational --kind answer --workspace W --where 'question_id = "ID"' --order=-voteup --limit 3` | — |

### 2.8 问题的完整页（23）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 「回答」表格 + 导出 | ✅ `mm-relational --kind answer --where 'question_id = "ID"'` + `mm-export --from-ids` | — |
| 「回答者」：答主 + 粉丝 + 他那条的赞 + 状态 | 🟡 `mm-relational --kind answer --where 'question_id = "ID"' --join answer:author_id=user:src_id` | 连接后**行身份仍是 answer**；"在区里/在库里/没有记录"三态还要逐条 `mm-status` |
| 「87 个回答 · 87 位答主」 | ✅ `mm-agg --by author`（组数 = 答主数） | — |
| 「前 3 条回答合计占 12% 的赞」 | 🟡 `mm-relational --order=-voteup --limit 3` + 全量 `sum:voteup_count`（`mm-agg --measure sum:voteup_count`） | 两个数相除；**总纲 §3.8 明写这一页"没有头部集中度"**，稿子却画了——见 §3 |
| 「时间」两色 | 🟡 同 2.6 最后一条 | 同 |

### 2.9 总库（20）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 头带：条数 / 人数 / 边数 / 索引 / 向量 / 维度 | ✅ `mm-stats`（实体行 / 边 / 节点 / 向量行 / 版本索引）+ `mm-info`（索引数 / 向量维度 / 模型） | 人数 = `mm-stats` 的 `活行 user`；**总条数没有单数**，要自己加六个 kind |
| 头带：提交 #N / 观测时间 | ✅ `mm-info`（`head`）+ `mm-stats --commits`（`seq → 入库时间`） | — |
| ① 时间折线（内容按发布月） | ✅ `mm-agg --by @month --measure count` | — |
| ① 观测刻度带 | ✅ `mm-stats --commits` | 它是**表**，画刻度带要客户端算坐标 |
| ② 洛伦兹（谁在说：作者累计占比） | ❌ | 需要**全库作者的内容数分布**；`mm-agg --by author` 撞**基数闸 10000 组 ⇒ 退 3**（12.6 万作者）。没有"给个累积分布/分位数"的读数 |
| ② 关注网度数分布 | 🟡 `mm-graph-stats --mode degree` 给**每行一个用户 + 度数** | 直方图要客户端对 10 万行分桶；**没有 `--histogram` / `--by` 分桶参数** |
| ③ 工作区 84 根条带 | 🟡 `mm-workspace --all`（**仅 admin**） | **普通用户拿不到全库工作区列表** ⇒ 总库仪表盘这块对普通用户是空的（而总纲 §1 说"管理员进总库看到的和普通用户完全一样"） |
| ③ 完好度读数矩阵 | 🟡 `mm-info` 的「缺陷：」一行（3 个数）+ `mm-profile` 的缺口码 | 同 2.3 的"8 个标签只有 3 个能点穿" |
| 结果态左栏分面（命中集的构成） | ✅ `mm-agg --by kind --where <同一个谓词>` | 要与结果**同源**：`--where` 必须逐字相同 |
| 结果头四样 | ❓ | 同 2.3 |
| 「再给 50 条」 | ✅ `--limit/--offset` | — |
| 「✕ 回仪表盘」 | —（界面状态） | — |

### 2.10 库的管理（24）

| 能力 | 命令 | 缺什么 |
|---|---|---|
| 申请收件箱：四态 + 列表 | 🟡 `mm-request --list`（仅 admin） | 四态里"抓取失败"要靠 `mm-audit`（无 `--outcome` 过滤） |
| 逐条 批准 / 驳回 | ✅ `mm-request --approve REQ_ID` / `--reject REQ_ID --note` | — |
| 「全部通过 N 条 · 会真抓 N 次」 | ❌ | 无批量审批；`--approve` 一次一个 |
| 扩容（种子 / 手段 / 上限 / 预估 → 长任务） | ✅ `mm-crawl --start --from/--ids --kind --limit --task`（独立进程）+ `--status` / `--stop` | 「预估」没有读数（只看 help 判不了，进 §4） |
| 处理（收一批键 → 预检 → 收录 / 重抓 / 删除） | 🟡 逐条：`mm-status`（预检）+ `mm-corpus-add` / `--update` / `--delete --yes` | **三个写动作没有批次壳**（`mm-batch` 只读）；"同一份名单三种动作认的行不一样"要靠客户端比对 `mm-status` 的逐条结果 |
| 体检 / 整理索引 / 备份 / 恢复 | ✅ `mm-verify` / `mm-rebuild --dry-run` → `mm-rebuild` / `mm-compact` / `mm-snapshot --out` / `mm-restore --from --to` | **恢复不再是灰的**（T-25 已落地）；总纲 §2⑥ 那张"灰着的三处"要减一处 |
| 审计 / 配额 / 账号 | ✅ `mm-audit` / `mm-quota --all` / `mm-account --list --status` | — |
| 账号改角色 | ❌ | `mm-account --role` **只能配 `--add`**；已有账号没有改角色的入口（N-10：`role` 只有 admin\|user，且无改法） |
| 改口令 / 停用 / 启用 | ✅ `mm-account --passwd` / `--disable` / `--enable` | — |
| 调配额 | ✅ `mm-config --set KEY VALUE`（5 个**全局**阈值） | "每人上限"这个概念不存在（`decisions.md` M7d），界面不能画成"调一个人的配额" |
| 删区 / 删账号 | ✅ `mm-workspace --delete` / `mm-account --remove` | — |
| 批次 / 进行中 / 只重试失败 | ✅ `mm-batch --list` `--show B` `--state` + `mm-crawl --retry B` | "只重试失败的那部分"只在 **crawl 批次**上有（`--retry B`）；收录/重抓/删除没有批次 |
| 「旧了」陈旧读数 | ✅ `mm-stats --stale [天]`（`last_write_at` 分桶 30/90/365） | 它是**库级**的，不是"这个区钉在哪一版" |
| 失败原因 | 🟡 `audit.note` / `audit.outcome` 已在盘上 | **`mm-audit` 不显示 `outcome`/`note`，也不能按它们过滤**（T-20 只加了 `--json` 外壳，没加这两列进读口） |
| 结构化数据（`--json`） | 🟡 43 条里 35 条有 | 8 条没有：`mm-query` / `mm-hybrid` / `mm-vector` / `mm-export` / `mm-snapshot` / `mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete` |

---

## §3 写前端时的硬边界（这些交互现在必须灰着 / 或换形态）

**判据**：不是"做得不够好"，是**命令面给不出这一屏要的那个东西**。灰着要写明原因（总纲 §2⑥）。

| # | 界面上的东西 | 为什么做不了 | 处置 |
|---|---|---|---|
| B-1 | **「全部投影进来」（335 条 / 79 个回答 / CSV 200 行）** | 入区只有 `mm-ws-add`，一次一个 `kind src_id`。没有 `--ids FILE` 批量入口。逐条还会各扣一次配额、主库无的各走一次申请 | 灰着，写 `批量入区还没有命令（mm-ws-add 一次一条）`；或改成"最多一次 20 条，逐条执行并显示进度" |
| B-2 | **「加东西」的逐行预检（200 行）** | `mm-status` 的 `--kind`/`--src_id` 都是**单值**。没有批量预检 | 同上：改成分批执行，每行一个 `mm-status` |
| B-3 | **「全部通过 N 条」** | 审批只有 `mm-request --approve` 一次一条 | 灰着（总纲 §3.10 已经要求它是描边、且文案要说破；现在还得再加一句"这条命令也不存在"） |
| B-4 | **内容抽屉的「出处」行** | N-11：出处只在 `request.task_key` 上，且只覆盖走申请的内容，挂在 request 行、没落到内容行 | **整行拿掉**，不是灰着——灰着会暗示"以后会有"。总纲 §3.4 的"出处版本"那一段要改 |
| B-5 | **完好度的 `恒空列 / 墓碑 / 申请待批 / 申请已批 / 申请被拒` 五个标签** | `--defect` 只有 `no_vector` / `dangling` / `multi_version`；后三个是**申请状态**、不是内容行属性，`tomb` 也没有对应码 | 五个数字**不许带下划线**（点不动），并写明"这个数没有可筛的入口" |
| B-6 | **洛伦兹（总库「谁在说」）** | `mm-agg --by author` 撞基数闸 10000 组 ⇒ 退 3 | 要么换成"前 N 位作者占多少"（`--by author --top N` 可跑），要么灰着 |
| B-7 | **总库仪表盘的「工作区 84 根」** | `mm-workspace --all` **仅 admin**；普通用户没有全库工作区列表 | 对普通用户**整块不出现**（不是灰），并说明"工作区列表是管理面" |
| B-8 | **游客进总库后的「算」** | 游客白名单只有 `mm-info/mm-profile/mm-stats/mm-relational` | 分组 / 聚类 / 走图三档对游客灰着 |
| B-9 | **「按用户查事件归属」（人页「事件」页签）** | 无反向命令；`mm-event-list --json` 的候选只给摘要与成员数、不给成员键 | 这一档继续空着，但**把缺的命令名改掉**：稿子写"见 T-05"，T-05（图读数）已经 ✅ 落地，真正缺的是"按实体反查事件归属" |
| B-10 | **「命名」选中（给一批键起名）** | 没有这个实体。`--into NAME` 命名的是**结果制品**，不是选区 | 按钮拿掉 |
| B-11 | **「撤销」** | 没有 undo；`mm-ws-remove` 是反向动作、不回退配额与审计 | 收条里的"撤销"改成"再移回来"（明确是第二个动作） |
| B-12 | **命令预览里那些参数** | 稿子里的 `--pin` / `--zone` / `--view` / `--group-by` / `--question` / `--author`（`mm-export` 上）/ `--scope` / `--subgraph` / `--format csv`（在 `mm-export` 上是对的）**都不存在**。`mm-export` 的真参数是 `--out` `--from-ids` `--from` `--from-query` `--workspace` `--format` `--bundle` … | **预览必须由命令面语法生成，不能手写字符串**；否则"复制命令"这个按钮会复制出一条跑不通的命令 |
| B-13 | **账号「改角色」** | `mm-account --role` 只配 `--add` | 灰着（总纲 §2⑥ 已列，仍需保留） |
| B-14 | **「上次体检」** | `mm-verify` 是读命令、不写审计，盘上没有这个时间 | 灰着，写"体检不留时间戳" |
| B-15 | **`mm-vector --help` 崩** | `ValueError: unsupported format character '?' (0x7167)` | 前端**不要**在运行时调 `--help` 去发现参数；参数表要么写死、要么先修这条 |

**另外三处"稿子 vs 总纲"自相矛盾**（不是命令问题，是文档问题，写前端前必须定）：

1. **区身份条显示 `钉在 #N`**（`21-prototype-v7-io` 的 `renderHead`）与 **D-02 的显示口径**（"界面上不出现 `#N`，一律显示观测时间"）冲突。命令面给的是 `seq`（`mm-info` 的 `head`）+ `seq→时间`（`mm-stats --commits`），**换成时间是做得到的**，所以按 D-02 做。
2. **问题抽屉/问题页的「87 个回答来自 43 个人」**与总纲 §3.7/§3.8 的"一个人对一个问题只有一条回答 ⇒ 回答数 = 答主数"冲突。命令面两边都能算，**但两个说法不能同时是设计**。
3. **问题页的「前 3 条回答合计占 12% 的赞」**与总纲 §3.8 的"这一页没有头部集中度"冲突。

---

## §4 需要真跑才能确认的清单（这一轮不追）

这些**不是**"没命令"，是"`--help` 判不了"。写前端时随手验，或留给下一轮。

| # | 要确认什么 | 怎么验 | 影响哪一处 |
|---|---|---|---|
| Q-1 | `mm-relational --limit 0` 是否给"命中 N 条"而不取行 | 建小库跑一次，看 `--json` 的 `readings` | 执行按钮上的 `查 · 19,935 条` |
| Q-2 | `mm-relational --json` 的 `readings` 里有没有"扫了多少行 / 用了哪个索引 / 用时" | 同上 | 结果头四样（总纲 §2⑨） |
| Q-3 | `mm-relational --where` 收不收 `or` / 括号（或组） | 拿一条 `a or b` 跑 | 「或组」那一块 |
| Q-4 | `--defect` 与 `--workspace` 能不能同时给 | 同 Q-1 | 「本区 412 条中 113 条没有向量」 |
| Q-5 | 区内缺向量的**条数**怎么拿（`--defect no_vector --workspace` 取回全量行再数？有没有上限） | 同 Q-1 | 语义条件下那行缺口读数（T-08 的残余） |
| Q-6 | `mm-agg --by author` 在区内（≤1000 键）是否稳过基数闸 | 建一个 800 键的区 | 左栏"作者"分面 |
| Q-7 | `mm-workspace --list --json` 到底返回哪些字段（有没有观测时间 / 可更新数） | 有库就能看 | 区卡片 |
| Q-8 | `mm-graph --among` 空集是 0 行还是报错（`decisions.md` 说 0 行） | 给一个空制品 | 「关系」视图的边界 |
| Q-9 | `mm-crawl --start` 的"预估"读数是哪个字段 | 看 `--start --dry-run` 的输出 | 管理页「扩容」的预估 |
| Q-10 | `mm-audit` 的输出里到底有没有 `outcome` / `note` 两列 | 跑一次 | 管理页"失败原因" |
| Q-11 | `mm-status` 能否一次给一批（虽然 `--src_id` 是单值，`--json` 是不是也能批量） | 跑一次 | B-2 |
| Q-12 | `mm-vector` 有没有阈值参数（usage 里没有，但可能藏在 `--similar` 的语法里） | 修好 `--help` 后重看 | 语义条件的 `≥ 0.82` |

---

## 附：这一轮的口径声明

- **"有命令"= `--help` 里能读到这个参数**，**不等于**它真能跑通、真能给对。§2 的 ✅ 只表示"命令面有这一格"，语义与边界仍需真跑（§4）。
- **"半"= 能拼出来，但要 2 条以上命令、或返回值不全、或只能逐条**。写前端时这一列要当作"两次请求 + 客户端聚合"来估工时，不要当成一次调用。
- **没读 HTML 稿子**：§3 里引到的稿子细节（`钉在 #N`、`87/43`、`前 3 条占 12%`、`--pin/--zone`）来自上一轮已读过的稿子与总纲 §3 的对照，本轮**没有重新核对 HTML**。
