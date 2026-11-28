# M 系列（`adcf36d` → `4ccfd15`，31 个提交）独立审查

**审查者**：reviewer-m ／ **日期**：2026-11-15 ／ **范围**：31 个提交的**新增与修改**（重点：`result.py` / `eventstore.py` / `mmcmd/{rekey,graph_stats,event_entity,batch,crawl,restore}.py` / `projection.py` / `staleness.py` / `defects.py` 与 `cli.py` 的相应分支）。

## 方法（可复核）

- 依据先读：`docs/superpowers/decisions.md`（全文 952 行）、三份方案（M1 / M5 / M6）。
- 逐条**跑**过才写：凡下面出现"实测"的地方，都是在一个临时库上用 `py -3.11` 直接调 `main(argv)`（未改仓库代码，临时目录已删）。
- **没有**跑全量测试；只对单个行为做探针。
- 行号均为 `4ccfd15` 上的当前行号。

---

## §0 结论先行

| 类别 | 条数 | 一句话 |
|---|---|---|
| **阻塞** | **8** | 一条让**只读命令往库里写文件**（B-01）、三条让**功能在生产序列里走不通**（B-02/B-03/B-04）、两条让**动作被静默丢弃或留下假审计**（B-05/B-06）、两条让**回执与数据不一致**（B-07/B-08） |
| 应当修 | 16 | 并发、`--json` 纯度、读数语义（0 与"没算"）、死分支、`--limit 0` 的假文案等 |
| 只记录 | 5 | 措辞与死代码，不影响行为 |
| 测试问题 | 9 类 | 最值钱的一条：A-1 的关键断言**没有判别力**；符号规则的用例**恒真** |
| 文档不符 | 5 条（抽查 12 条 ✅：**2 条不成立 + 3 条需订正 + 7 条成立**） | 最硬的一条：`decisions.md:389` 那句可当场证伪 |

**最严重的三条**：

1. **B-01** `mm-stats --stale` 是只读读数，却往库里**写了 6 个 0 字节的 `<kind>.rows`**（实测；不带 `--stale` 就一个字节不写）。这正是 `defects.py:44-49` 专门绕开的 R3 洞，`staleness.py` 又原样踩了一遍。
2. **B-02 / B-03** 只要库长过一次，`mm-event-list` 的"未签字候选"**永久变成 0 组**（静默），而 `mm-event-sign --from` 同时被"陈旧闸"挡死、又**没有 `--allow-stale` 这个旗标**——错误消息教人加一个该命令上不存在的参数。事件签字这条链在生产序列（先扩库、后签字）里走不通。
3. **B-04** `mm-crawl --retry` **重试不了 `interrupted` 批次的未跑条目**：叫停时它们被标成 `cancelled`，而 `_retry` 只捞 `failed`/`pending`。实测：3 条里 1 条 ok、2 条 cancelled，`--retry --dry-run` 回你"没有可重试的条目（失败 0、未跑 0）"。

---

---

## §0.5 修复记录（2026-11-15 第二轮；`working-tree`，待提交时补 sha）

**8 条阻塞全部已修**，每条都有一条**能红**的用例（不是"跑完没报错"）。

| # | 状态 | 怎么修的 | 钉住它的用例 |
|---|---|---|---|
| **B-01** | ✅ 已修 | `staleness.live_last_write` 加 `live_rows(kind) > 0` 护栏（抄 `defects` 的）；`mm-stats --stale` 挪到 **`recover="report"` 只读句柄**上、且在 `close()` 之前算（人读与 `--json` 共用一份读数） | `test_m6_stale.py::test_stale_reading_writes_no_files_into_the_library`（**库目录文件清单逐字比**） |
| **B-02** | ✅ 已修 | `unsigned_candidates` 读候选制品改 `allow_stale=True`（候选本来就是"那一刻的聚类"）；被跳过的制品进 `skipped` 并在人读/JSON 里**点名** | `test_m5_event_entity.py::test_unsigned_candidates_survive_head_advance` |
| **B-03** | ✅ 已修 | `--allow-stale` 补到 7 条消费者（`mm-agg` / `mm-export` / `mm-crawl` / `mm-event-sign` / `mm-vector` / `mm-graph --among` / `mm-graph-stats --among`）——消息给的出路现在**真的能用** | `test_m5_event_entity.py::test_signing_after_head_advance_needs_the_documented_flag`、`::test_export_from_a_candidate_after_head_advance` |
| **B-04** | ✅ 已修 | `_retry` 的"未跑"口径加上 `cancelled`（那正是 `interrupted` 产生的那一档），文案改成"失败 0、未跑 0、叫停后未跑 0" | `test_m6_batch.py::test_retry_after_interrupt_picks_up_the_cancelled_items` |
| **B-05** | ✅ 已修 | 形态与动作**一次判完**：`--from` 下出现 `--withdraw/--add/--remove` ⇒ 3；`--from` 与 `--event` 同给 ⇒ 3 | `test_m5_event_entity.py::test_withdraw_is_not_silently_dropped_on_the_from_form` |
| **B-06** | ✅ 已修 | `eventstore.revise` 返回 `(record, changed)`；命令层用返回值当判据，**不再拿 `note` 文本当哨兵** | `test_m5_event_entity.py::test_a_no_change_revise_on_v2_writes_no_audit`（审计行数与版本数都断） |
| **B-07** | ✅ 已修 | `write_result` 收 `pin`，落进 manifest 的 `rows.pin`；读闸**有 pin 比 pin**（`chain.head` 不动）；`mm-relational` 的 `--workspace --into` 传锚 | `test_result.py::test_a_pinned_artifact_records_the_pin_and_the_gate_compares_it`；端到端实测 `pin: 3 / head: 4`，库再长一版后读 ⇒ 3，消息带"（按区取景，锚就在那一版）" |
| **B-08** | ✅ 已修 | `mm-event --version N` 的 JSON / 尾行 / 观测时间都取**被查询的那一版**（不给才取最新） | `test_m5_event_entity.py::test_version_one_receipt_matches_its_members` |

### "head 前进"夹具（本轮补的根部盲区）

之前整组夹具**全程 head 不变**，四种行为零覆盖。现在 `test_m5_event_entity.py` 有一个
`_grow(env)`：往库里真 `put` 一条新内容（head +1，不动任何制品），上面 B-02 / B-03 /
B-07 的用例都在"增长之后"跑。写法刻意与生产序列一致：**先写候选 → 再扩库 → 再签字**。

### 测试问题两条（必须修的）

| 问题 | 改成了什么 |
|---|---|
| **A-1 的 ③ 没有判别力**（`people` 恰好是 12 条的作者集，`--among` 失效也通过） | 追加一个**真子集** keyset（只含 `u1`），断言 `--among` 后恰好 **2 条**——`--among` 被忽略会得到 12 条（`test_m1_acceptance.py`） |
| **符号规则用例恒真**（`a > 0 or abs(...) > 0`） | 重写成三条：`_fix_sign([-2,0.5]) == [2,-0.5]`；**把 `_fix_sign` 换成恒等函数后坐标必须变**（判别力）；数据层面最大绝对值分量为正（`test_t07_projection.py`） |

### 应当修（16 条）本轮处理

**已修**：S-01（四处 `--dry-run/--json` 与协作式 `--stop --json` 改成纯 JSON）、
S-02（事件制品不再重复声明 `kind/src_id`）、S-03（`crash` 有了生产者：`--status` 心跳判死后
落盘 `interrupted/crash`）、S-04（`mm-event --json` 带 `present`）、S-05（`--defect` 不给
`--kind` ⇒ 3，不再 `IndexError`）、S-06（没算的列渲染 `—`，不是 0）、S-07（`_communities`
docstring 与轮数一致 + 输出报**是否收敛**）、S-09 / S-10（`--limit 0` 的文案不再自相矛盾）、
S-14（`mm-info` 两条路共用一份、都在 `close()` 之前算）、S-15（`_dangling` 只算一次；
`last_write_seqs` 的 docstring 与行为对齐）、S-16（心跳窗口引常量）。

**未修（本轮，附原因）**：
* **S-08**（`mm-graph-stats` 取边是"每节点一次遍历"、不报代价）：改法要碰读边实现，
  且"大库要跑多久"需要真实数据支撑——留给 M6 之后单独一轮（先加计时读数，再谈换实现）。
* **S-11 / S-12**（事件写入无排他、worker 不认领条目）：都要**一次独占创建**的设计
  （`O_CREAT|O_EXCL` 或锁文件）。本轮只修了 `tmp` 名带 pid（S-11 的一半）；
  真正的排他要动 `eventstore` 的写协议与 `crawl` 的认领语义，不该顺手改。
* **S-13**（`mm-restore --dry-run` 绕过 admin 门；重复恢复的安全边界）：
  第一条与 `decisions.md` 的"`--dry-run` 不单独放开"冲突，但它今天只泄露**文件清单**；
  第二条需要先定"重复恢复到同一目录"的策略。**两条都该由你拍**，我没有自作主张改门。

## §1 阻塞（会让功能或数据出错）

### B-01 `mm-stats --stale` 往库目录里写 6 个 0 字节段文件

- **位置**：`src/sentidb/staleness.py:86-87`；`src/sentidb/cli.py:8280`（`store.close()`）、`:8313`、`:8348`
- **现象**（实测，两次：空库、只有 3 条 answer 的库）：

  ```
  空库建库后:        ['LOCK', 'commit.json', 'schema.json']
  空库 mm-stats（无 --stale） → 新增: {}
  空库 mm-stats --stale      → 新增: {'answer.rows':0,'article.rows':0,'comment.rows':0,
                                     'pin.rows':0,'question.rows':0,'user.rows':0}
  有 answer 的库 --stale     → 新增: {'article.rows':0,'comment.rows':0,'pin.rows':0,
                                     'question.rows':0,'user.rows':0}
  ```
- **为什么错**：两条错误叠加。
  1. `staleness.live_last_write` 对 `store.kinds()` 的**每一个** kind 调 `store.all_rows(kind)`（`staleness.py:86-87`），没有 `live_rows > 0` 的护栏。`_rows_of()` 是 `create=not p.exists()` ⇒ 空 kind 被**懒建**出 0 字节段——`defects.py:44-49` 的注释把这条洞写得一字不差（"空 kind 一个字节都不碰"），`cli.py:8228-8232` 也写了同样的理由给 `column_statistics()` 配了只读句柄，**但 `--stale` 这一支走的是普通（写）句柄**。
  2. 更糟的是它跑在**已关闭**的句柄上：`cli.py:8279-8280` 已经 `store.close()`，`:8313`/`:8348` 才调 `_stale_payload(store, …)`。同一个文件 `cli.py:2836-2838` 自己写着"在 `close()` 之前取出来——关掉的句柄上读这两个属性是另一件事"。今天它能读出数（所以测试全绿），但"读一个关掉的写句柄"这件事本身就是靠不住的。
- **怎么修**：`live_last_write` 抄 `defects.defect_sets` 的护栏（`live_rows(kind) > 0` 才碰）；`mm-stats` 把 `--stale` 挪进 `recover="report"` 的那个只读句柄（或干脆挪到 `close()` 之前）。

### B-02 库长过一次之后，`mm-event-list` 的"未签字候选"永远报 0 组（静默）

- **位置**：`src/sentidb/eventstore.py:312-314`（`read_result` 无 `allow_stale`，异常被 `except Exception: continue` 吞掉）
- **现象**（实测）：写完候选制品 → 往库里加一条内容（head 前进）→

  ```
  增长前 unsigned: [('4d5a8677', 1), ('5f4d7f40', 1)]
  增长后 unsigned: []            # head 从 6 → 7
  mm-event-list  →  # 未签字的候选：0 组（`mm-events --into` 之后这里会出现还没签的那几团）
  ```
- **为什么错**：候选制品是"那一刻的聚类结果"，读它天然要 `allow_stale=True`——这与 `eventstore.py:174-175`（`member_keys` 读成员时已经加了 `allow_stale=True`）是**同一个理由**，两处却采取相反的做法。而 `except Exception: continue` 让 `UsageError`（陈旧）和"制品坏了"变成同一件事：**读数消失，没有任何一行说它为什么消失**。`mm-event-list` 的整个第二半（D-05 说的"巡"）从此永久失效——而"巡"恰恰是在**库已经长过之后**才有意义的那个动作。
- **怎么修**：`unsigned_candidates` 里 `read_result(store, name, allow_stale=True)`；`except` 里至少留一句 `# 跳过 <name>：…`（或把被跳过的名字放进返回结构）。

### B-03 库长过之后，7 条消费制品的命令被"陈旧闸"挡死，而错误消息推荐的 `--allow-stale` 在这些命令上不存在

- **位置**：闸在 `src/sentidb/result.py:445-449`；被挡的调用点：`mmcmd/exports.py:391`（`mm-export --from`）、`mmcmd/aggregate.py:1557`（`mm-agg --from`）、`mmcmd/crawl.py:129`（`mm-crawl --start --from`）、`mmcmd/event_entity.py:139`（签字）、`:187`（加/移成员）、`cli.py:4732`（`mm-vector --from`）、`cli.py:4985` / `mmcmd/graph_stats.py:112`（`--among`）；**只有** `cli.py:9862`（`mm-relational`）与 `mmcmd/rekey.py:86` 提供了这个旗标
- **现象**（实测，制品在第 2 版算、库到第 3 版）：

  ```
  mm-relational --from snap                rc=3  …或者加 `--allow-stale` 认下这批行
  mm-relational --from snap --allow-stale  rc=0  ✓
  mm-agg      --from snap                  rc=3  同上文案
  mm-rekey    --from snap                  rc=3  同上文案
  mm-export   --from snap                  rc=3  同上文案
  mm-vector   --from snap                  rc=3  同上文案
  mm-crawl --start --from snap             rc=3  同上文案
  mm-event-sign --from snap                rc=3  同上文案
  mm-agg --allow-stale                     rc=3  「命令行参数有误」   ← 建议的旗标不存在
  mm-export --allow-stale                  rc=3  「命令行参数有误」
  mm-event-sign --allow-stale              rc=3  「命令行参数有误」
  ```
- **为什么错**：闸本身是对的（D-01 的"快照不是指针"），错在两件事：
  1. **可操作性是假的**：消息给出唯一出路是加一个旗标，而 5 条命令不认它。用户照着改会得到 `命令行参数有误`。
  2. **交付面被彻底堵死**：`mm-export --from`（D-01 验收第 3 条"任意中间结果 → 交付"）在库长过一次之后**再也跑不了**，而且没有出路。`mm-event-sign` 同理——"先扩库、后签字"这个最自然的生产序列直接断掉（与 B-02 叠加之后，候选看不见、签也签不了）。
- **怎么修**：把 `--allow-stale` 提到公共参数（9 条消费者同一个形状），或者让消息按命令生成（"这条命令没有 `--allow-stale`，请先 `--into NAME --force` 重跑上一步"）。

### B-04 `mm-crawl --retry` 重试不了 `interrupted` 批次的未跑条目

- **位置**：`src/sentidb/mmcmd/crawl.py:229-236`（只捞 `BATCH_ITEM_FAILED` / `BATCH_ITEM_PENDING`）；`_cancel_pending` / `_cancel_leftover` 把剩下的标成 `cancelled`（`crawl.py:323-327`、`:441-446`）；帮助文案 `crawl.py:56`「只带旧批里**失败/未跑**的那些」；方案 `plans/2026-11-15-m6-batch-and-crawl.md:170` 写的是 `state IN ('failed','pending')`，而同一份方案 `:335` 说"没跑到的条目是 `cancelled`"
- **现象**（实测：3 条，跑 1 条后叫停）：

  ```
  批次状态: interrupted user  done/total: 1 3
  逐条: ['ok', 'cancelled', 'cancelled']
  mm-crawl --retry 2 --dry-run →  # 批次 2 没有可重试的条目（失败 0、未跑 0）—— 不用重试
  ```
- **为什么错**：`interrupted`（D-05 / T-22 里被反复强调"不是失败"的那个状态）恰恰是**产生 `cancelled` 的唯一路径**，而 `--retry` 认 `failed`/`pending`。于是"中断"之后唯一的恢复动作看不见那 2 条；帮助文案说的"未跑"和实现说的"pending"是两件事。方案自己的两行（`:170` / `:335`）互相矛盾——这不是实现跑偏，是口径没定。
- **怎么修**：`_retry` 把 `cancelled` 一起算进"未跑"，并在文案上把 `only_failed` 改成"失败 + 未跑"（或直接改字段语义）。

### B-05 `mm-event-sign --from … --withdraw`（或 `--add` / `--remove`）被静默丢弃，并**签出一个新事件**

- **位置**：`src/sentidb/mmcmd/event_entity.py:77-88`（形态校验）、`:99-110`（分派）；`:82` 只在 `--event` 给了时才检查动作，`:87` 只在 `--dry-run` 时才拦
- **现象**（实测）：

  ```
  mm-event-sign --from cand --cluster <摘要> --name A --withdraw
  → rc 0，输出「# E-001「A」v1：4 条成员（+4 / -0）…」    ← 撤回被无视，签了个新事件
  ```
- **为什么错**：`--withdraw` 的语义是"标记撤回"，结果执行了"签字"。这不是"少一个校验"，是**把一个破坏性动作做成了另一个不相关的动作**，而且 rc 0、输出正常。同一条路径也让 `--from X --add Y` 变成"签一个只含 X 成员的新事件"（Y 被丢掉）。项目纪律里"收下却不用就是撒谎"（`decisions.md:774`）在这里是**执行了另一件事**，比撒谎更坏。
- **怎么修**：把"形态"与"动作"一次判完：`--from` 形态下出现 `--withdraw/--add/--remove`（非 `--event`）⇒ 3；`--event` 形态下给 `--from` ⇒ 3。现在三个 if 各自只管一半。

### B-06 无变化的 revise 在 v2 及以后写出**假审计行** + 假回执

- **位置**：`src/sentidb/mmcmd/event_entity.py:216`（用 `latest["note"] == "签字"` 当"没变化"的哨兵）；幂等返回在 `src/sentidb/eventstore.py:231-232`
- **现象**（实测，E-001 已是 v2，再 `--add` 一份已在名单里的制品）：

  ```
  新审计行: [{'cmd': 'mm-event-sign',
              'note': 'E-001 v2：+1 / -0，共 5 条成员', 'outcome': 'ok'}]
   stdout:   # E-001「A」v2：5 条成员（+1 / -0）；观测于 … / # 制品：evt-E-001.v2
  ```
  实际磁盘上**没有**新版本、成员一条没动（`eventstore.revise` 直接 `return record`）。
- **为什么错**：`note == "签字"` 只有 v1 成立；一旦事件有过任何修订，"没变化"就再也匹配不上，于是走进"写审计 + 打印新版本回执"的分支。后果是审计账里出现一条**不存在的版本变更**（`outcome='ok'`），而审计是"谁做成了什么"的唯一账（`decisions.md:458-464`）。回执里的 `evt-E-001.v2` 也不是这一次产生的。
- **怎么修**：让 `revise()` 返回"有没有改"（`(record, changed)` 或 `record["versions"][-1] is before`），别用 note 文本当哨兵——文本是给人看的，判据不该依赖它。

### B-07 按区取景写出的制品，manifest 记的是**当前 head**，`rows` 里没有 pin ⇒ 新鲜度闸对"内容来自旧版"完全失明

- **位置**：`src/sentidb/result.py:365-381`（manifest 由 `repro._state_readout(store)` 的当前 head 构成）；`src/sentidb/cli.py:3858-3890`（`_write_artifact` 的 `argv` 里没有 workspace / pin）
- **现象**（实测：区 pin=2，head=3）：

  ```
  按区写制品 mm-relational --kind answer --workspace ws --into art   rc=0
  行内容: [{'kind':'answer','src_id':'1000','body_text':'正文 0'}]     ← 按第 2 版读的
  manifest: store.head = 3   chain.head = 3   rows = {origin, columns, synthetic, limit, offset, total}
  mm-relational --kind answer --from art       rc=0  ← 闸放行，输出「from=制品 art（1 行；第 3 版）」
  ```
- **为什么错**：`store.head` 被两处当成不同意思用：写盘时它是"写盘那一刻库到了第几版"，读闸时它是"这份制品是在第几版上算的"（`result.py:222-226` 的 `Result.head` docstring 就写的是后者）。D-02 让这两个意思分家的那一刻（按锚读），闸就再也拦不住"内容来自旧版、标注是当前版"的制品；`--allow-stale` 也救不了（它比的是两个都等于 3 的数）。**这一条不是理论风险**：`mm-relational` / `mm-agg` / `mm-events` / `mm-graph-stats` 的 `--workspace --into` 全都走 `write_result`，全都一样。
- **怎么修**：`write_result` 收一个 `pin` / `observed_at`，落进 manifest 的 `rows` 段（并进 `_write_artifact` 的 argv）；`read_result` 的闸 3 在有 pin 时改比 pin。**不要**把它塞进 `chain.head`——那是另一件事。

### B-08 `mm-event --version N` 的回执与人读尾行报的是**最新**版号，不是被查询的那一版

- **位置**：`src/sentidb/mmcmd/event_entity.py:339-341`（按 `--version` 取成员）、`:353-359`（JSON 的 `version` 取 `versions[-1]`）、`:361-368`（尾行取 `latest`）
- **现象**（实测，E-001 有 v1/v2，查 v1）：

  ```
  mm-event --event E-001 --version 1 --json  → {"version": 2, "members": [4 条 v1 成员]}
  人读尾行: # E-001「A」v2：4 条成员；观测于 …（签字 alice / …）
  ```
- **为什么错**：一份回执里 `version` 与 `members` 指向**两个不同的版本**。`--json` 的消费者（管理页）拿它当"我打开的是哪一版"的唯一依据，会显示 v2 + v1 的名单——正是 `decisions.md:684` 那条"不写 `#N`、一律给观测时间"要防的那类错位的另一种形态（这里是版本号错位，观测时间也不对）。
- **怎么修**：`--version` 给定时，`version` / `observed_at` / 尾行都取那一版的条目；不给时才取 `versions[-1]`。

---

## §2 应当修（不阻塞，但不该留）

### S-01 四处 `--json` 不是纯 JSON（`json.loads(stdout)` 会失败）

| 位置 | 命令 | 实测 stdout |
|---|---|---|
| `crawl.py:164-166` | `mm-crawl --start --dry-run --json` | `# --dry-run：会建一个 crawl 批次，共 6 条…`（**没有** JSON） |
| `crawl.py:271-274` | `mm-crawl --stop --batch N --dry-run --json` | 同上（没有 JSON） |
| `crawl.py:277-283` | `mm-crawl --stop --batch N --json`（协作式） | `# 已请求停止批次 1 …` / `# worker 不响应（> 30 秒）…` |
| `event_entity.py:198-199` + `:116-127` | `mm-event-sign --event E-001 --add X --dry-run --json` | 人读两行 + JSON（`JSONDecodeError`） |
| `restore.py:203-230` | `mm-restore --dry-run --json` | 7 行人读 + JSON（`JSONDecodeError`） |

项目的契约写在两处：`cli.py:8248`（"`--json` ⇒ **只有** JSON"）、`cli.py:2893-2894`（"`json.loads(stdout)` 必须整体成功，那是脚本唯一的用法"）。同一批里 `mm-graph-stats` 做对了（`graph_stats.py:321` 用 `_note_artifact(..., json_mode=args.json)` 把提示推去 stderr），说明这不是无解，是没收口。

### S-02 事件制品的 manifest 把 `kind`/`src_id` 各写了两遍

- **位置**：`src/sentidb/result.py:319`（`header = (*IDENTITY_COLUMNS, *columns, *synthetic)`）+ `src/sentidb/mmcmd/eventstore.py:187`（`columns=("kind","src_id")`）
- **现象**（实测）：`evt-E-001` 的 `manifest["result"]["columns"] == ['kind','kind','src_id','src_id']`，而 `rows.columns` 是 `['kind','src_id']`。
- **为什么错**：`result.columns` 是 `mm-repro --check` 的指纹列序来源（`result.py:355-364` 刻意按 `sorted(header)` 铺格），重复列名让"这一行有四个格子"成为 manifest 里的正式说法；今天指纹自洽所以不报错，但任何按 `result.columns` 长度对账的代码（或将来改指纹算法）都会撞上它。`origin="keys"` 的列本来就该由 `IDENTITY_COLUMNS` 提供，调用方不该再传一份。

### S-03 `interrupted_reason` 的第三个值 `crash` 从来没有生产者

- **位置**：文档 `src/sentidb/appdb.py:441`、`:684`、`:818-821`（"`killed` / `crash`"，"心跳判死之后补记"）；实现 `src/sentidb/mmcmd/crawl.py:348-350`（只算 `stale`）、`:362`（只打一句"进程可能已经没了"）；方案 `plans/2026-11-15-m6-batch-and-crawl.md:163`（"硬杀之后由 `start`/`status` 的**心跳判定**把它标成 `interrupted`"）
- **现状**：`grep crash src/sentidb` 只有注释；`note_batch_interrupt` 的唯一调用点是 `crawl.py:286`，理由写死 `"killed"`。进程崩了 ⇒ 批次永远停在 `running`，`mm-batch --list` 的汇总里也永远是 `running 1`。
- **为什么该修**：五个状态里有一个不可能出现的值，而它对应的正是"进程没了"这个最常见的情况；`--status` 已经算出了 `stale`（超 60 秒），只差两行去落盘（`note_batch_interrupt(…, "crash")` + `finish_batch`）。

### S-04 `mm-event --json` 丢掉"在库里的状态"（墓碑在 JSON 里不可见）

- **位置**：`src/sentidb/mmcmd/event_entity.py:353-359`（JSON 只有 `event_id/name/version/observed_at/members`）；人读表在 `:362-364` 有「在库里的状态」列
- **为什么该修**：`decisions.md:711` 把"成员被删后仍然列出并标出"当成 D-05 的一条落地判据；JSON 里丢了这一格，管理页拿到的就是"这 4 条都还在"。

### S-05 `mm-relational --defect …` 不给 `--kind` ⇒ `IndexError` traceback

- **位置**：`src/sentidb/cli.py:4483`（`kind = kinds[0]`，`kinds` 由 `--kind` 过滤而来，可为空）；参数定义 `cli.py:9783`（`--kind` 非必填）
- **现象**（实测）：`mm-relational --defect dangling --limit 0` → `IndexError: list index out of range`（退出码 1，无用法说明）。
- **说明**：崩溃那行 `git blame` 是 `ab03a9ed`（2026-11-08），**早于本批**；但 `--defect` / `--event` / `--random` 都是本批新增的、都允许不给 `--kind`，于是"仪表盘那个数点穿"这个新流程的默认写法就会撞上它。要么给 `--kind` 补必填校验（3 + 列出库里的 kind），要么缺省取全部 kind。

### S-06 `mm-graph-stats --direction out` 把 `in_degree` 打成 0（不是"没算"）

- **位置**：`src/sentidb/mmcmd/graph_stats.py:163-166`
- **为什么该修**：`--direction out` 时 `in_degree` 一列照打 `0`。按本项目自己的纪律（T-17「空白格子有两种意思」、`decisions.md:774`「收下却不用就是撒谎」），"没算这一列"与"算出来是 0"必须可分辨；今天读表的人分不出"这个人在这一批里没有人关注"与"你只让我算入度"。

### S-07 `_communities` 的 docstring 说"三轮就够了"，代码跑 8 轮且不报是否收敛

- **位置**：`src/sentidb/mmcmd/graph_stats.py:221`（"三轮就够了"）vs `:231`（`for _round in range(8)`）；`decisions.md:776` 又说"最多 8 轮"
- **为什么该修**：一句 docstring 与两处真实口径都不一致；更要紧的是 `_readings()`（`:260-276`）**不报有没有收敛**——8 轮没收敛的结果与收敛的结果在输出上一模一样。一条长度为 9 的链在 8 轮内传不到头，于是"社群"取决于轮数上限而没人看得出来。

### S-08 `mm-graph-stats` 的取边是"每个节点一次图遍历"，且输出不提示代价

- **位置**：`src/sentidb/mmcmd/graph_stats.py:137-146`（`for key in sorted(keys): store.graph_layers(key, hops=1, direction="out", …)`）
- **量级**：`readings["nodes"]` 在真库是 12.7 万（`decisions.md:921`），即 12.7 万次 `graph_layers` 调用。`--mode degree` 只是要每条边一次，却按节点逐个走图。输出里（`:285-295`）只写"只读：不写审计、不提交、不建段"，一个字都没说"这个数在大库上要跑很久"——而本项目连"恢复要报耗时"（`restore.py:182`）都做了。

### S-09 / S-10 `--limit 0` 在 `mm-batch` 上给出的是假话

| 位置 | 现象（实测） |
|---|---|
| `batch.py:91-92` | `mm-batch --list --limit 0` → `# 这个库还没有批次（…）`，**紧接着**下一行 `# 按状态：running 1 / done 0 …` |
| `batch.py:127-128` | `mm-batch --show 1 --limit 0` → `# 逐条结果：没有（--limit 0 = 只数不列）`，而这一批有 2 条 |

`appdb.batch_items(limit=0)` 的语义是"一行都不返回"（`appdb.py:725-737`），于是"没有数据"和"你让我别列"用了同一句文案——正是 T-17 那条"空白格子有两种意思"的翻版，而且第一条自相矛盾（同一屏里既说没有批次又说 running 1）。

### S-11 事件写入的并发面：tmp 名不带 pid + `allocate_id` 无排他

- **位置**：`src/sentidb/eventstore.py:85-87`（`tmp = path.with_suffix(".json.tmp")`，固定名，再 `os.replace`）、`:152-156`（`allocate_id` = `max+1`）、`:183-188`（`write_result(..., force=True)`）
- **与谁不一致**：`src/sentidb/result.py:286-294` 的 `_atomic_write` 用 `f"{path.name}.tmp-{os.getpid()}"`——同一批里两处写盘，一处带 pid 一处不带。
- **后果**：两个进程同时签字 ⇒ 都算出 `E-001`，一个覆盖另一个；`E-001.json.tmp` 同名 ⇒ 两份 json 交错写进同一个临时文件，再被 `os.replace` 成一条撕裂的记录。项目对并发并不陌生（`crawl.py:384-390` 为 SQLite 的锁写了整段注释），这里却没有任何一次独占创建（`os.open(..., O_CREAT|O_EXCL)`）或锁。

### S-12 `mm-crawl` 的 worker 不"认领"条目，同一批次跑两个 worker 会重复抓同一批键

- **位置**：`src/sentidb/mmcmd/crawl.py:398-400`（一次性取 `pending` 列表）、`:404-418`（逐条处理，无 CAS）
- **现状**：`appdb.step_batch_item` 只在 `pending → 终态` 那一次加计数（`appdb.py:772-781`），所以计数不会被推过 `total`——这一点做得对；但**抓取动作**会做两遍（两条 worker 各自看到同一批 `pending`），第二遍的 `step_batch_item` 只是不再计数。`_spawn` 写的 pid 文件（`crawl.py:212-213`）从来没有被任何地方读过（`_kill` 只在 `--stop --force` 读），所以"这个批次已经有人跑"这件事没有判据。

### S-13 `mm-restore`：`--dry-run` 绕过 admin 门；`--force` 可能留下上一版快照的段

- **位置**：`src/sentidb/restore.py:101-103`（`--dry-run` 在 `_require_identity` / `_require_admin`（`:106-110`）**之前** return）；`:116-119`（只拷 `owned`，目标里多出来的文件一个不删）
- **第一条**与 `decisions.md:555` 的裁决冲突："`--dry-run` 不单独放开——否则权限表从**命令 × 角色**退化成**命令 × 模式 × 角色**"。今天一个未登录/非 admin 的用户能拿到恢复的全部文件清单与 target 处理方式。
- **第二条**是设计选择（"陌生文件一个都不删"，`restore.py:18`），但它在"覆盖同一目标两次"时会失效：第一次恢复留下了 `<kind>.rows`，第二次恢复的快照里没有那个 kind ⇒ 旧段文件留在目标里而 `commit.json` 说没有它，恢复出来的库**半新半旧**。这条需要一句话说清（"重复恢复到同一目录不安全，请先清空"），或者按快照清单删自己的文件。

### S-14 `mm-info` 的人读路径在 `close()` **之后**算缺陷，`--json` 路径在 `close()` **之前**

- **位置**：`src/sentidb/cli.py:2844-2850`（JSON：`defect_sets` 在 `try` 里，close 之前）、`:2872-2875`（人读：close（`:2852`）之后才调）；`cli.py:2836-2838` 自己写着"在 `close()` 之前取出来"
- **为什么不阻塞**：今天关掉的句柄仍能读（实测 `mm-info` 的 2/2/2 与 `--defect` 的 2/2/2 相等），但两条路读的是**两个不同时刻的句柄状态**，而"仪表盘那个数与筛出来的行数同源"是 N-05 的唯一判据。把缺陷读数统一挪到 close 之前（两个分支共用一份）就一致了。

### S-15 `defects.defect_sets` 把 `_dangling` 算两遍；`staleness.last_write_seqs` 的 docstring 与行为相反

- `src/sentidb/defects.py:57-58`：`_dangling(live_rows, live_ids)` 连调两次（一次取并集、一次取逐列），每次都是全表扫。注释（`:40-41`）说"一次扫描里把活行取一遍给三处共用"，但没说自己也被算了两遍。
- `src/sentidb/staleness.py:47-48`：docstring 写"**只含活行之外的全部键**，活行在调用方筛"——函数实际返回**全部**键（`:55-61`）。这句反过来读会让人以为过期数据不在里面。

### S-16 `mm-crawl --status` 把心跳窗口写死成 60 秒

- **位置**：`src/sentidb/mmcmd/crawl.py:349-350`（比较用 `appdb.BATCH_HEARTBEAT_SECONDS`）、`:362`（文案写死 `超过 60 秒没动`）
- 改常量不改文案，输出就开始撒谎。文案应引同一个常量。

### 只记录（不影响行为）

- `graph_stats.py:334-336` `_community_rows` 只是 `_communities` 的一层转发。
- `graph_stats.py:124-127` 的 `elif args.workspace is not None: keys = set()` 分支走不到：`_workspace_every`（`cli.py:6522-6531`）给了 `--workspace` 时恒返回成员集（可能是空集，但不是 `None`）。
- `eventstore.py:227` `latest = record["versions"][-1]` 赋值后从未使用。
- `src/sentidb/projection.py:130-132` 第二条主成分的迭代起点取**原**协方差矩阵的列（矩阵已是 deflated 的）；不影响正确性（起点任意），但注释里"通常已经接近第一主成分"是反的——它恰恰最该避开第一主成分。
- `crawl.py:203`/`:217` `_app_db_path` 只是 `Path(...)` 的包装；`_pid_path` 落在 `app.db` 同级的 `.sentidb/`，与库目录无关——`--app-db` 换一个目录，pid 文件就找不到（`--stop --force` 会静默返回 `killed=False`）。

---

## §3 测试问题

### 自证式（期望值来自被测代码本身）

- **`tests/test_m3c_defect.py:121-132`**：`test_counts_come_from_the_single_judgement_function` 拿 `defects.counts(store)` 当期望值去比 `mm-info` 打印的数——两者本来就是同一个函数，这条用例**只可能**在格式化出错时失败。同一文件 `:113-118` 用硬编码的 1/2/1 钉真数，所以危害有限，但这条用例的名字（"不是各算一遍"）与它实际能证明的事（同源）正好相反：同源恰好意味着**判据错了两边都错**（`decisions.md:423` 自己写过这句）。
- **`tests/test_m6_stale.py:101-108`**：`expected` 是从 `stale["buckets"]` 现算的，且断言 `== 0`；它不能发现"分桶把 30 天整放错桶"这类错。
- **`tests/test_t07_projection.py:102`**：

  ```python
  assert max(first["points"])[0] > 0 or abs(max(first["points"], key=abs)[0]) > 0
  ```

  这个 `or` 的后半句在"存在任何非零坐标"时恒真 ⇒ 这条以"符号规则"命名的用例**什么都没有钉**。真正的符号判据（每列绝对值最大的分量取正）没有一条断言；`_fix_sign` 改成 `[-v for v in …]` 或直接删掉，这条用例仍绿。

### 过宽 / 无判别力

- **`tests/test_m1_acceptance.py:145-148`**（A-1 的 ③）：`theirs` 的期望是"全部 12 条回答"，而 `people` 恰好是这 12 条的作者集 ⇒ **`--among` 完全失效也会得到 12 条**，这条断言通过。`decisions.md:133` 把它记成"theirs 与手算的 12 条完全相同"，读起来是很强的判据，实际不判别。反例守卫在 A-2（`:172-192`）里做了，A-1 没有。
- **`tests/test_m6_batch.py:102-111`**：`test_the_batch_tables_exist_and_ensure_schema_is_idempotent` 在 `finally: conn.close()` 之后 `assert conn is not None`——**恒真**；"幂等"只被证明成"不抛异常"（表清单是在 `ensure_schema` 之前取的）。
- **`tests/test_m1_acceptance.py:267-269`**：`run("mm-events", …, "--json")` 的结果被丢掉，紧接着又跑两次——第一次是死代码（也说明这条用例跑 3 次同样的东西）。

### 缺分支（每一条都对应 §1 里的一个真 bug）

| 缺的用例 | 对应的 §1 缺陷 |
|---|---|
| `interrupted` 批次上跑 `--retry` | **B-04**（现有 `test_retry_…`（`test_m6_batch.py:229-257`）只测 `partial` 批次） |
| 库长过一次之后再 `mm-event-list` | **B-02**（`test_m5_event_entity.py:258-276` 全程 head 不变） |
| 库长过一次之后再 `mm-event-sign --from` | **B-03**（没有任何一条用例在 head 前进后签字） |
| `mm-event-sign --from … --withdraw`（无 `--event`） | **B-05** |
| v2 事件上的无变化 revise（审计行数前后不变） | **B-06** |
| `mm-event --version 1` 的 JSON / 尾行 | **B-08** |
| `--workspace --into` 的 manifest（`rows` 里有没有 pin） | **B-07** |
| `mm-stats --stale` 前后**库目录逐文件**不变 | **B-01**（`test_m6_stale.py` 只断输出） |
| 四个 `--dry-run/--json` 组合的 `json.loads(stdout)` | **S-01** |
| 两个 worker 同一批次（或至少"pid 文件已存在时拒绝再起一个"） | **S-12** |
| `--defect` 不给 `--kind` | **S-05**（`test_m3c_defect.py` 的 `env.defect()` 恒带 `--kind answer`） |
| `--limit 0` 的文案 | **S-09/S-10** |

### mock / 对拍

- `test_m6_batch.py:87-96` 把 `_corpus_fetch_and_ingest` 整个换掉——对这一组（测进度与状态机）是合理的，代价是"抓取→入库→计数"这条真实链路一次也没有端到端跑过（`seq` 是假的 `900+n`）。
- `tests/test_t12_event_condition.py:123-145` 的三处对拍确实能抓住"两套口径"，但抓不住"共同判据错"（`_event_scope` 一处错，三个数一起错）——文件头 `:19` 自己写了这一点，是诚实的。
- `test_m1_acceptance.py:318-335` 的"库 vs 制品折叠对拍"同理：只证明两条路一致，不证明数对（没有绝对值的断言）。

---

## §4 文档不符（抽查 12 条标 ✅ 的：2 条不成立 + 3 条需订正 + 7 条成立）

| # | 文档 | 核实结果 |
|---|---|---|
| **D-01** | `decisions.md:389`："`'FIND answer SIMILAR "x"'` **仍然报「FOLLOWING」**，既有判据全绿" | **假**。实测 `parse_statement('FIND answer SIMILAR "x"')` 返回 `RelationalStatement(similar="x")`，rc 0。之所以"既有判据全绿"是因为那条判据钉的是 `parse_query`（`tests/test_querylang.py:132-160` 直接调 `parse_query`），**不是 `parse_statement`**——恰好绕开了判别键改动的影响面。这句话要么删掉，要么改成"`parse_query` 那条路一个字没动"。 |
| **D-02** | `decisions.md:860`（T-17 标 ✅）："保留，但展示层**必须**标「平台不提供」而不是「空」" | **零实现**。`grep 平台不提供 src/` 只命中 `relational/schema.py:54-55` 的注释与 `storage/lockfile.py:249` 的无关文案；没有任何代码路径把 `like_count`/`favorite_count` 标成"平台不提供"。若表头的 ✅ 意思是"已落地"（`decisions.md:824` 的复核说明就是这么写的），这条不成立；若不成立的是定义，则该订正表头。 |
| **D-03** | `decisions.md:713-719`（T-12）："`--event` **只认已签字**；判定只有一处 `cli._event_scope`；三处都调它" | **成立**（`cli.py:2900-2929` 一处实现；`event_entity.py:337`、`cli.py:4577`、`aggregate.py` 的 `--event` 分支都走它）。实测三处条数相等。 |
| **D-04** | `decisions.md:769`（T-05）："`community` **必须固定种子**（用键的哈希），同一份数据两次跑结果必须一模一样" | **成立**（`graph_stats.py:205-214` blake2b；`:231-254` 排序迭代 + 按最小键重编号，无 `random`）。但"必须固定种子"这句话有歧义：真正的确定量是**排序**，哈希只是标签起点；S-07 的收敛问题不在这一条承诺里。 |
| **D-05** | `decisions.md:791`（T-07）："三条退化边界：`n<2` ⇒ 3；零方差 ⇒ 坐标全 0 + 标「零方差」；解释方差 < 5% ⇒ 坐标照给 + 标「低可信」" | **成立**（实测三条都按写的走）。附带：**正交性我也验了**（两个主成分拟合方向点积 5.8e-8），但**没有任何用例**钉它（见 §3）。 |
| **D-06** | `decisions.md:853`（T-14/T-15）："现在是 **60** 条、`mm-*` **43** 条" | **成立**。从注册表算：子命令 60、`mm-*` 43。`decisions.md:869` 的"全库 **33** 条 `--json`"也成立（实测 33，且 33 条全是 `mm-*`）。 |
| **D-07** | `decisions.md:815`（M6 标 ✅）：`mm-stats --stale`（`last_write_at` 分桶） | **能力有，但读数会写盘**（B-01）。按"补上之后界面上哪一处从不能变能"这条判据它算兑现了，只是兑现的方式破坏了"只读命令不写库"。 |
| **D-08** | `decisions.md:873`（T-24 标 ✅）"`mm-crawl --start/--status/--stop/--retry`" | **命令都在**，但 `--retry` 的语义与帮助文案不符（B-04）；`crash` 这个状态写不出来（S-03）。 |
| **D-09** | `decisions.md:497-504`（M7c）：写命令回执统一 `{"command","mode","outcome",…}` | **新增的 7 条 `--json` 命令没有一条用这个信封**：`mm-crawl`（`crawl.py:178-182`）、`mm-event-sign`（`event_entity.py:116-127`）、`mm-restore`（`restore.py:161-173`）、`mm-batch`（`batch.py:73-79`）、`mm-graph-stats`（`graph_stats.py:322-327`）都是手搓 `json.dumps`，没有 `command`、没有 `outcome`。`_json_out`（`cli.py:2888-2897`）只服务治理面。 |
| **D-10** | `decisions.md:110`（C4）："`webpages/db_views.py` **还按旧列名 `token` 取显示列**……改名必须扫全仓调用方" | **已修**（`db_views.py:1629-1632` 用 `columns.index("url_token")`）。这条是它自证抓到的，记一笔。 |
| **D-11** | `decisions.md:707`（M5）："索引条目构造抽成 `_index_entry`（重建与无索引回退共用）" | **成立**（`eventstore.py:104-120`，两处调用在 `:127`、`:148`）。 |
| **D-12** | `decisions.md:22-68`（D-01 写盘纪律）："manifest **最后**落 ⇒ 看得见 manifest 就意味着 jsonl 完整；失败路径删掉 tmp" | **成立**（`result.py:344`、`:382-390`；`_atomic_write` 用 pid 后缀）。**但**这条纪律只在 `result.py` 里成立：`eventstore.write_record`（`eventstore.py:85-87`）的 tmp 名不带 pid（S-11），而事件记录与成员制品是两份写盘。 |

---

## §5 确认过没问题的方面（也说清查了什么）

- **`result.py` 的原子写与五道闸**：写路径 `data → manifest` 的顺序、`os.replace`、失败时删掉两个文件（`result.py:344-391`），以及名字/schema/head/列/origin 五道闸（`:421-471`）都在位且消息含两个数（`:445-449`）；`test_result.py:233-245` 真的能红（monkeypatch `_repro` 后目录零文件）。**列契约**（`:237-265`）在写读两侧共用同一函数，我按 `groups`/`keys`/`rows` 三种 origin 各推了一遍，不会出现"写进去读不出来"。
- **事件的冻结语义**：`_write_members` 按 `evt-E-<nnn>[.vN]` 命名（`eventstore.py:53-56`、`:183-188`），v2 永远写另一个文件，v1 的文件从未被打开写；`member_keys(version=1)` 在加成员后逐条不变（实测 + `test_m5_event_entity.py:170-200`）。
- **`defects` 的空 kind 护栏**：`mm-info` 在空库上跑完，库目录**零新增文件**（实测）；`_decode_sort_key`（`defects.py:134-143`）与 `multimodel._sort_key`（`multimodel.py:1005-1023`）是严格互逆的，而 `_versions_by_key` 的键确实是 `(kind, _sort_key(src_id))`（`multimodel.py:4760-4763`）⇒ `multi_version` 的读数与筛选同源、且**不会**"读数 1、筛出 0 行"（`test_m3c_defect.py:156-160` 钉的就是这条）。
- **`mm-stats --stale` 的阈值口径**：`--stale` 只收桶边界（`cli.py:8170-8174`），`--stale 60` ⇒ 3；边界值上的合计等于对应桶之和（实测 3 条全在"30 天内"、`--stale 30` 得 0）。**"正好 30 天"落在第一个桶**（`staleness.py:100` 用 `days <= upper`），与 `--stale 30` 的"超过 30 天"不冲突——但桶的**标签**（"30 天内" vs "30–90 天"）在 30 这一点上重叠，读的人会以为 30 属第二个桶。这条我没算作缺陷，只记在这里。
- **`projection.py`**：`n<2` 抛（`projection.py:112-115`）、零方差全 0 + 明说（实测）、秩 1 数据 `explained=(1.0, 0.0)`、`py` 全 0、第一/第二主成分正交（拟合方向点积 **5.8e-8**）、两次跑逐字节相同（`test_t07_projection.py:105-109`）。
- **`store.head` / `chain.head` 的其它用法**：`mm-events` / `mm-rekey` / `mm-graph` / `mm-agg` 的 `--into` 都在同一 head 上写、`mm-repro --check` 判"相同"（`test_m1_acceptance.py:210-258` 六条生产者全过）；`--among` 空制品 ⇒ 0 行不是全表（`:194-204`）。
- **`mm-restore` 的成功路径**（实测）：快照 → 恢复目录，`SNAPSHOT.json` 被删、15 个索引条目重建、`store_id` 变了且如实说出来，恢复出来的库能被 `mm-info` 正常打开；`--json` 成功路径是纯 JSON。
- **`mm-graph-stats` 的两条空边界**：无节点 ⇒ 0 行退 0；有节点无边 ⇒ 每点各自一组（`graph_stats.py:175-202`，`components` / `community` 都按无向处理，`--direction out` ⇒ 3 在 `:299-302` 校验）。
- **`mm-agg --event × --workspace` 取交**（`aggregate.py:1543-1552`）与 `mm-relational` 的互斥口径（`cli.py:4459-4470`）——代码读了两遍，与 `decisions.md:716-717` 一致（`mm-agg` 的这条分支没有用例，列入 §3）。
- **`--bundle data`（N-06）**：`mm-export --kind … --bundle data` 只出一个 `.jsonl`，输出里明说"这不是交付物 / 没有变量字典"（`test_m1_acceptance.py:348-357` 钉着）。
