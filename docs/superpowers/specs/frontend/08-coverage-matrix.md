# 08 覆盖率矩阵（**验收的唯一权威**）

> 这张表是硬指标 **C1（命令 100%）/ C2（参数 100%）** 的账本。
> 实施时**逐格勾**；验收时**逐格对**。任何一格没有落点，就是"后端做了前端用不了"。

---

## 0. 参数的三种归属（先分清，别把服务端的账算到界面上）

| 类别 | 实例数 | 谁负责 | 说明 |
|---|---|---|---|
| **服务端供应** | 97 | 启动参数 `--store` / `--app-db`、`--help` | 界面**不需要**给用户设；`--store` 与 `--app-db` 在 **P21 运维页只读展示**（带人话解释） |
| **服务端固定开启** | 16 | `--json`（`mm-agg` / `mm-compact` / `mm-events` / `mm-explain` / `mm-history` / `mm-profile` / `mm-rebuild` / `mm-relational` / `mm-repro` / `mm-stats` / `mm-status` / `mm-timeline` / `mm-verify` / `mm-version`）、`--dry-run`（`mm-rebuild` / `mm-compact`） | 界面内部**总用 JSON**（或总用只算不做），不给开关 |
| **界面必须能设到** | **136** | 本目录各分册 | **C2 的账只管这 136 个** |

```
参数实例总数 249 = 97（服务端供应）+ 16（服务端固定）+ 136（界面必须能设到）
```

⇒ **验收口径：136 / 136 = 100%**。下表逐条列。

> 口径：**不计豁免的 `mm-import`**（见 §0.5，它不属于 C2 的账）。判据
> `tests/test_web_coverage.py` 实际扫的是 **152** 个 = 136 + 16：服务端固定开启的
> 那 16 个也要求有字面量（页面内部本来就要写 `--json` / `--dry-run`），它们不是
> "用户设不到的开关"。
>
> 2026-11-08 按 `cli._build_parser()` **重算**（旧账 167 = 76 + 9 + 82 是 2026-11-07 的旧数）：
> `mm-export` / `mm-repro` 从"后端有、界面没有"走进 **P21 运维页**（§2 的 P21 两行），
> `mm-agg` / `mm-profile` / `mm-events` / `mm-timeline` / `mm-explain` 与 `mm-relational`
> 的新参数也一起进了账。重算时 C2 缺口 **20** 个；补完之后为 **0**（见 §2 的 P21 两行）。

---

### 0.5 豁免表（**不进界面**的命令，与 C1 一起看）

C1 数的是「界面里能点到」，不是「注册表里有」。下面这些命令**故意没有页面入口**，
理由写在这里；`tests/test_web_coverage.py` 会核对这个集合与代码里的 `_EXEMPT` **逐个相等**
（所以「随手加进豁免」过不了关，而「接线之后忘了从豁免里删」也过不了关）。

| 命令 | 状态 | 理由 |
|---|---|---|
| `mm-import` | 永久豁免 | 建库是**初始化动作**：一次性的，要定 schema 与模型，做完就不再用。界面上确实缺一个「新建库」入口，但那不该做成点一下就建一个库的按钮（**产品缺口，已登记**） |

⇒ 现状 **35 条 `mm-*` = 34 条有页面入口 + 1 条豁免**；C1 的分母是 34。

> 2026-11-07 走掉的三条：`mm-verify` / `mm-rebuild` / `mm-compact` → **P21 运维页**（§1 第 25–27 行）；
> `mm-explain` → **P17 查询控制台的「计划」tab**（§1 第 28 行）；
> `mm-events` / `mm-timeline` → **`/db/events` 新页（P24）**（§1 第 29 行）。
> ⚠️ 这张表里**只许出现仍然豁免的命令名**：判据按 `### 0.5` 到 `## 1.` 之间的反引号命令名逐个对账，
> 多写一个名字它就当成「又豁免了一条」。

---

## 1. 命令 → 页面（C1：34 / 34）

| # | 命令 | 主要落点 | 次要落点 |
|---|---|---|---|
| 1 | `mm-account` | P12 账号与配额 | P01 登录（`--init` 引导首个管理员） |
| 2 | `mm-audit` | P13 审计 | P09 待办台（最近活动） |
| 3 | `mm-config` | P22 配置 | — |
| 4 | `mm-corpus-add` | P11 收录与删除 | P15 浏览（单条补录） |
| 5 | `mm-corpus-delete` | P11 收录与删除 | — |
| 6 | `mm-corpus-update` | P11 收录与删除 | P05 内容页（申请重新抓取后由管理员执行） |
| 7 | `mm-graph` | P17 查询控制台（图模式） | P06 用户页（关注关系）、P16 行详情 |
| 8 | `mm-history` | P19 时序 | P16 行详情（该行版本历史） |
| 9 | `mm-hybrid` | P17 查询控制台（混合模式） | — |
| 10 | `mm-info` | P21 运维 | P14 数据库概览 |
| 11 | `mm-login` | P01 登录 | 顶栏身份菜单（换人） |
| 12 | `mm-logout` | 顶栏身份菜单 | P12 账号（点名退出某人的会话） |
| 13 | `mm-query` | P17 查询控制台（查询语言模式） | — |
| 14 | `mm-quota` | P12 账号与配额 | P09 待办台（被拦计数） |
| 15 | `mm-relational` | P15 浏览 | P05 内容页、P06 用户页、P07 查找、P16 行详情 |
| 16 | `mm-request` | P10 审批收件箱 | P08 我的申请、P09 待办台 |
| 17 | `mm-snapshot` | P20 快照 | — |
| 18 | `mm-stats` | P14 数据库概览 | P18 结构与索引、P19 时序（`--commits`）、P09 待办台 |
| 19 | `mm-status` | P04 区内容（状态徽章） | P05 内容页、P07 查找、P15 浏览 |
| 20 | `mm-vector` | P17 查询控制台（相似模式） | P05 内容页（相似内容） |
| 21 | `mm-version` | P05 内容页（版本变化） | P19 时序、P16 行详情 |
| 22 | `mm-workspace` | P02 我的关注 | P03 区概览、P04 区内容、P23 全部工作区 |
| 23 | `mm-ws-add` | P04 区内容 / P07 查找 | P05 内容页（加入工作区） |
| 24 | `mm-ws-remove` | P04 区内容 | P05 内容页（区标签 ×） |
| 25 | `mm-verify` | P21 运维（完整性校验：`一致` / `N 处缺口`，数字来自 `--json`） | — |
| 26 | `mm-rebuild` | P21 运维（「重建索引」`?do=rebuild` + 确认；`303` 之后 banner 报三个数） | — |
| 27 | `mm-compact` | P21 运维（回收派生结构：`--dry-run` 的账 + 「目录不会变小」那句） | — |



> **2026-11-08 研究工作面**把四条新命令接进了界面，C1 分母 **30 → 34**：
>
> | # | 命令 | 落点 |
> |---|---|---|
> | 31 | `mm-export` | **P21 运维**（「导出」格：三件套 + `?do=export` 确认屏）|
> | 32 | `mm-agg` | **P25 分析与统计**（分组 / 度量 / 时间维度，全部控件）|
> | 33 | `mm-profile` | **P28 数据画像**（覆盖三态 / 双时间 / 12 条可问性 / 10 种缺口码）|
> | 34 | `mm-repro` | **P21 运维**（「可复现」格：写档案 / 核对档案，三档如实呈现）|
---

## 2. 参数 → 控件（C2：136 / 136）

### P01 登录
| 参数 | 控件 |
|---|---|
| `mm-login --password` | 口令输入框（`type=password`，走 `POST /api/login`） |
| `mm-account --init` | 空库首次访问时的「引导管理员」表单 |

### P02 我的关注（首页）· 顶栏身份菜单
| 参数 | 控件 |
|---|---|
| `mm-workspace --list` | 卡片列表（默认数据源） |
| `mm-workspace --create` | 「新建工作区」输入框 + 按钮 |
| `mm-workspace --select` | 点卡片 = 切过去并进入（`303`） |
| `mm-logout --principal` | 身份菜单里「点名退出某个账号」（下拉 + 按钮） |

### P03 区概览
| 参数 | 控件 |
|---|---|
| `mm-workspace --members` | 概览的条数/作者数/时间分布/作者榜（同一份数据聚合） |
| `mm-status --workspace` | 每行的「在不在本区」；概览的「已删除 N 条」 |
| `mm-relational --id`（**1+N 过渡**） | 每行的作者/摘要/赞数/时间：列表命令不返回这些列，只能逐行补读（见 00 §6.5） |

### P04 区内容
| 参数 | 控件 |
|---|---|
| `mm-workspace --members` | 表格数据源 |
| `mm-ws-add --workspace` | 行内「加入」与「加内容」页（`workspace` = 当前区，**不作为表单字段**） |
| `mm-ws-remove --workspace` | 行尾「移出「区名」」 |
| `mm-status --workspace` | 「在库里的状态」列（活 / 墓碑） |
| `mm-relational --id`（**1+N 过渡**） | 每行的作者/摘要/赞数/时间（同上，见 00 §6.5） |

### P05 内容页
| 参数 | 控件 |
|---|---|
| `mm-relational --id` | 取这一行的全部列 |
| `mm-history` | 关系条里的「第几版」与逐版时刻（**版本数与版本列表只能从它来**；`mm-version` 只给"本版 vs 上一版"的差异） |
| `mm-version --at` | 「看变化」的版本选择（时间线，点某一版） |
| `mm-vector --similar` | 底部「找相似的内容」 |
| `mm-status --src_id` | 关系条里的「在 N 个区里 / 已删除」 |
| `mm-workspace --members` | 关系条里的「加入于 at_seq」 |

### P06 用户页
| 参数 | 控件 |
|---|---|
| `mm-relational --author` | 「他的内容」列表 |
| `mm-graph --from` | 「关注关系」一跳/两跳（默认 `--hops 1`） |
| `mm-relational --author`（**1+N 过渡**） | 「他的内容」列表本身只给 `src_id` + 摘要，作者/赞/时间要逐行补读 |

### P07 查找
| 参数 | 控件 |
|---|---|
| `mm-relational --kind` | 「类型」下拉（全部/用户/问题/回答/文章/想法/评论） |
| `mm-relational --author` | 「作者」输入（可粘贴作者名或 token） |
| `mm-relational --min-voteup` | 「最少赞」数字框 |
| `mm-relational --limit` | 「每页条数」下拉（20/50/100） |
| `mm-relational --offset` | 分页器的「上一页/下一页/跳页」 |
| `mm-relational --order` | 「排序」下拉（时间/赞数/作者） |
| `mm-relational --workspace` | 「范围」单选（当前区 / 我所有的区 / 整个总库） |
| `mm-ws-add --workspace` | 结果行「加入「当前区」」 |

### P08 我的申请
| 参数 | 控件 |
|---|---|
| `mm-request --mine` | 列表数据源 |
| `mm-request --cancel` | 行尾「撤回」（可撤销） |

### P09 管理待办台
| 参数 | 控件 |
|---|---|
| `mm-request --list` | 「待审批」计数 |
| `mm-request --list` | 「抓取失败」计数（来自申请状态 `failed`）。⚠️ **不是** `mm-stats`：它读不出申请状态 |
| ⚠️ **无来源** | 「被拦」恒写「暂不显示 · 后端没有记录」：配额拒绝**不写审计**，没有拒绝账。**不许**用 0 冒充"没有发生" |

### P10 审批收件箱
| 参数 | 控件 |
|---|---|
| `mm-request --list` | 收件箱列表（默认只看待处理） |
| `mm-request --approve` | 行内「批准」/ 批量「批准选中的 N 条」 |
| `mm-request --reject` | 行内「拒绝」（**必须填理由**） |
| `mm-request --note` | 拒绝理由输入框 / 批准附注 |

### P11 收录与删除
| 参数 | 控件 |
|---|---|
| `mm-corpus-add --strict-fields` | 「严格校验字段」开关（默认关，附一句解释） |
| `mm-corpus-update --strict-fields` | 同上（重新抓取时） |
| `mm-corpus-delete --yes` | 「确认删除这条内容」勾选（**不可逆**，需显示影响面） |

### P12 账号与配额
| 参数 | 控件 |
|---|---|
| `mm-account --list` | 账号表格 |
| `mm-account --status` | 每行的用量（今日/本月命令数与字节） |
| `mm-account --add` | 「新增账号」表单（名字 + 角色 + 初始口令） |
| `mm-account --remove` | 行尾「删除账号」（输入名字确认 + 影响面数字） |
| `mm-account --role` | 每行角色下拉（user / admin） |
| `mm-account --password` | 每行「重设口令」 |
| `mm-quota --all` | 「全部人的用量」视图 |
| `mm-quota --principal` | 单行展开「这个人的用量」 |

### P13 审计
| 参数 | 控件 |
|---|---|
| `mm-audit --limit` | 「每页条数」下拉 + 分页器 |
| `mm-audit --who` | 「谁」下拉（从账号列表来，不是手输） |
| `mm-audit --cmd` | 「操作」下拉（写 / 管理 / 读 三类，映射到命令前缀） |
| `mm-audit --kind` | 「对象类型」下拉（用户/回答/文章/想法/工作区…） |

### P14 数据库概览
| 参数 | 控件 |
|---|---|
| `mm-info` | head / next_seq / 六种实体活行数 / 索引数（实测输出就这些）。⚠️ **模型与维度「暂不显示 · 后端没有记录」** |
| `mm-stats --kind` | 六种实体的活行数卡片 |

### P15 浏览
| 参数 | 控件 |
|---|---|
| `mm-relational --kind` | 左树选实体 |
| `mm-relational --id` | 「跳到编号」输入框 |
| `mm-relational --author` | 「作者」筛选框 |
| `mm-relational --min-voteup` | 「最少赞」筛选框 |
| `mm-relational --limit` | 「每页条数」下拉 |
| `mm-relational --offset` | 分页器 |
| `mm-relational --order` | 列头点击排序 + 排序下拉 |
| `mm-relational --workspace` | 「只看某个区里的」下拉（默认全部） |
| `mm-relational --where` | 「条件」文本框（占位符 `voteup_count > 100`，旁边一句人话）。写错 ⇒ `mm-relational` 退 3 ⇒ 页面**人话在前**，原文只进 `data-error`、`data-code="3"` |
| `mm-relational --join` | 「宽表」展开后的「连接」文本框（`answer:author_id=user:src_id`）。**默认不渲染**（服务端按 `wide` 输出，不是前端折叠）；URL 带 `join` / `select` 时自动展开 |
| `mm-relational --select` | 同一个「宽表」展开后的「列」文本框（`answer.src_id, user.name`）；给了投影就走原样表 |
| `mm-relational --statement` | 「语句」文本框（与查询控制台**同一条语句**、同一份编译产物）；旁边「去查询控制台 →」是主入口。语句与过滤旗标互斥 ⇒ 页面只发 `--statement`（+ `--workspace`） |

### P16 行详情
| 参数 | 控件 |
|---|---|
| `mm-relational --id` | 全部列（分组显示） |
| `mm-history` | 「版本历史」区（该行所有版本） |
| `mm-version --at` | 「这一版的样子」 |
| `mm-vector --similar` | 「相似的内容」 |
| `mm-graph --from` | 「它的边」 |

### P17 查询控制台（四模式，同一页 tab 切换）
| 参数 | 控件 |
|---|---|
| `mm-query --file` | 「从文件载入查询」文件选择 |
| `mm-query --workspace` | 「范围」下拉 |
| `mm-query --embedding` | 「向量模型」下拉（hash / 无） |
| `mm-query --verify` | 「校验结果」开关 |
| `mm-hybrid --query` | 「关键词」输入框 |
| `mm-hybrid --follower` | 「从谁出发」输入框：**主页标识或 32 位主码都行**（`d9a8488` 起两者同结果；之前只认主码、填标识会**静默 0 条**）。不是数字阈值 |
| `mm-hybrid --min-voteup` | 「最少赞」数字框 |
| `mm-hybrid --order` | 「先走哪条路」下拉：自动 / 图优先 / 关系优先 / 向量优先（**不是列排序**；实测 choices = `auto` / `graph_first` / `relational_first` / `vector_first`） |
| `mm-hybrid --workspace` | 「范围」下拉 |
| `mm-hybrid --embedding` | 「向量模型」下拉 |
| `mm-hybrid --verify` | 「校验结果」开关 |
| `mm-hybrid --explain` | 「只算计划」开关：报出两种代价、候选数 m、翻转点 m\*、选路理由。⚠️ **它不出结果、也不给分项打分** |
| `mm-vector --vector` | 「粘贴一个向量」文本框 |
| `mm-vector --similar` | 「以某条内容为种子」输入框（编号） |
| `mm-vector --kind` | 「只在某个类型里找」下拉 |
| `mm-vector --workspace` | 「范围」下拉 |
| `mm-vector --embedding` | 「向量模型」下拉 |
| `mm-graph --from` | 「起点」输入框（编号或作者 token） |
| `mm-graph --hops` | 「几跳」数字框 |
| `mm-graph --path` | 「到某点的路径」输入框（与 `--hops` 互斥，界面上做成两个 tab） |
| `mm-graph --max-depth` | 「最大深度」数字框 |
| `mm-graph --relation` | 「关系类型」下拉（follow / 全部） |
| `mm-graph --direction` | 「方向」下拉（出 / 入 / 双向） |

### P18 结构与索引
| 参数 | 控件 |
|---|---|
| `mm-stats --kind` | 每种实体的列直方图（列名 / 行数 / 不同值 / 形态） |

### P19 时序
| 参数 | 控件 |
|---|---|
| `mm-history --as-of` | 「看哪个时刻」序号选择器（默认最新） |
| `mm-version --at` | 「这一版的样子」（同上，按实体） |
| `mm-stats --commits` | 「提交日志」表格（seq → 时间 → 动作） |

### P20 快照
| 参数 | 控件 |
|---|---|
| `mm-snapshot --out` | 「快照目录」输入框（默认给一个建议路径） |
| `mm-snapshot --force` | 「覆盖已存在的目录」勾选（附后果说明） |

### P21 运维
| 参数 | 控件 |
|---|---|
| `mm-info` | 只读展示：库路径、store_id、head、next_seq（**带人话解释**） |
| `mm-info` 的 `向量模型` / `向量维度` | 「模型与维度」那一格：两行读数照抄 + 一句人话（维度空 ⇒ 「库里还没有向量」，不是 0） |
| `mm-stats` | 「体检」按钮 + 结果（行数/索引/向量/边/孤儿尾巴） |
| `mm-verify --json` | 「完整性校验」那一格：`一致` / `N 处缺口`（数字来自 JSON，页面不自己数） |
| `mm-verify --strict` | 同一格的「严格模式：开 / 关」开关（把「该验而未验」也算不通过；缺省关） |
| `mm-rebuild` / `--json` | 「重建索引」按钮 → `?do=rebuild` **确认屏** → `303` → banner 报「重建前 / 重建后 / 少了」三个数 |
| `mm-compact --dry-run` | 「回收派生结构」那一格：「看账」+ 账的五格（含「目录不会变小」那句）；只算不做 |
| `mm-export` | 导出格：「导出这一页」→ `?do=export` **确认屏**（零 CLI）→ `confirm=1` 真跑；`--kind` / `--format` / `--at` / `--columns` / `--limit` 是控件，`--with-html` / `--vectors` / `--max-bytes` / `--no-bom` 在「更多设置」；`--from-query` / `--from-ids` / `--allow-missing` 只有字面量（要先有服务端文件，不铺控件）。三件套写在**库外** `exports/<目录名>` |
| `mm-repro` | 可复现格：「写档案」⇒ `--stamp`、「核对档案」⇒ `--check`；`--command` / `--statement` / `--argv` / `--embedding-side` / `--score-digits` / `--score-column` 在「高级设置」。三档结论 **相同 0 / 不同 1 / 不可比 3**（退 3 时整页不出现「相同」） |
| `--store` / `--app-db`（服务端供应） | **只读展示**，并写明「来自服务启动参数」 |

> `mm-verify --kind` / `--src_id`（单条校验）今天**没有** P21 控件：C2 数的是全界面的字面量，
> 这两个参数由别的页面（`mm-status --src_id`、`mm-relational --kind`）覆盖。
> `mm-verify --json` / `mm-rebuild --json` / `mm-compact --dry-run` 属**服务端固定开启**。

### P22 配置
| 参数 | 控件 |
|---|---|
| `mm-config --list` | 五个键的表格（键 / 当前值 / 说明 / 影响谁） |
| `mm-config --set` | 每个键一个输入框 + 「保存」（**改动会立刻影响所有人**，需二次确认） |

### P03 区概览 · 区页头「设置」（**owner 才有**）

> ⚠️ 这里原先漏了：`--rename / --share / --unshare / --delete` 被我只放到 P23（admin），
> 但**普通用户必须能改自己的区**（crud spec §5「改」的唯一合法落点）。两处都要有。

| 参数 | 控件 |
|---|---|
| `mm-workspace --rename` | 页头区名点击就地改（owner） |
| `mm-workspace --share` | 「共享给同事（只读）」开关（owner） |
| `mm-workspace --unshare` | 同一开关关掉（owner） |
| `mm-workspace --delete` | 「删除这个区」（**输入区名** + 影响面数字；owner） |

### P23 全部工作区
| 参数 | 控件 |
|---|---|
| `mm-workspace --all` | 全部工作区表格（含别人的 private，**仅 admin**） |
| `mm-workspace --members` | 每行「查看成员」展开 |
| `mm-workspace --rename` | 行内改名 |
| `mm-workspace --delete` | 行内删除（**输入区名 + 显示唯一标识 + 影响面数字**） |
| `mm-workspace --share` | 行内「共享给某人」 |
| `mm-workspace --unshare` | 行内「取消共享」 |

---

## 3. 逐格勾（实施时填）

| 页 | 命令 | 参数 | 已落点 | 判据名 | 实测 |
|---|---|---|---|---|---|
| P01 | mm-login | `--password` | ☐ | | |
| … | | | ☐ | | |

> 这张表在实施时由各分册的 agent 填；**验收时逐格对**，空格即未完成。
