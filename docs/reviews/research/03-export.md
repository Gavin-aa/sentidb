# 审查：导出与交付（研究面 03）

> **审的是**：`docs/superpowers/specs/research/03-export.md`（614 行）· `docs/superpowers/plans/research/03-export.md`（320 行）· `src/sentidb/mmcmd/exports.py`（1198 行，CRLF，sha256 `307d442488f6ea78…`）· `src/sentidb/multimodel.py` 的 `_ReadAtView.all_rows`（`7382–7451`）· `src/sentidb/webpages/time_ops.py` 的「导出」格（`1525–1827`）· `tests/test_mm_export.py`（28 条）· `tests/test_web_time_ops.py` 的 P21-7/P21-8 · `scripts/mutation_research.py` 的 MUTRES01。
> **裁定源**：`DECISIONS.md` 的 D-89 / D-90 · `plans/research/00-integration.md` §4.6。
> **基线**：HEAD `e854cdd`；`tests/test_mm_export.py` **28 passed / 16.3 s**；`tests/test_web_time_ops.py` 的 `-k p21` **24 passed / 18.7 s**。
> **本报告没改任何源码**：10 次手工改坏全部从内存原件逐字节还原，还原后 sha256 `307d442488f6ea78…` 与动手前一致，`git status --porcelain -- src/sentidb/mmcmd/exports.py` 空。
> ⚠️ **工作树并不干净，而且一直在变**：开工时是 `M src/sentidb/cli.py`（`_cmd_mm_workspace --members` 里一段带 `MUTX14 过滤当门` 注释的残留），收尾时变成 `M src/sentidb/storage/segment_store.py`（带 `MUTRF01 反向 canary` 注释）——**同一工作区里还有另一条审查线在做变异**。这两处都不是我改的，我也没替谁还原。我自己的十次改坏全部只落在 `src/sentidb/mmcmd/exports.py`，且每次都在 `finally` 里逐字节写回（sha256 复核一致）。

---

## 结论

**CLI 这一半做得相当扎实，网页那一半没有交付，而"口径"这一层有三处会误导合作者。**

1. **`mm-export` 本体是这一轮少见的"读数与设计对得上"的实现**：三件套齐、`as_of` 是数字、每文件 sha256、`--at` 真的钉住版本、`--force` 真的不 rmtree、多行正文在 CSV 里真是一个单元格（真库 62/84 多行、最长 182 行，`csv.reader` 读回 85 条记录、每条 15 格）。10 次手工改坏里 7 条被杀。
2. **设计稿 §3.6 那四件（`Download` 响应类型 / `/db/export` 三屏 / 控制台删 `&format=csv` / 审计页换 `Download`）一件都没落地**。`git grep 'class Download'` 0 命中，`/db/export` 0 命中；`webpages/query.py:616` 仍拼 `format=csv`，`webpages/time_ops.py:2826` 仍把整份 CSV 塞进 `data:text/csv;base64`。**D-89 的立论（"删掉再渲染一次那条路"）在网页上不成立**——研究者从网页拿到的仍是屏幕的截图。判据 E17 / E18 / E19 在本轮 28 条里**一条都没有**。
3. **"口径"这一层有硬伤**：manifest 说 14 列而文件是 15 列（`kind` 没算进去）；`n_distinct` 可以恒写 0 而全绿；`--kind --workspace` 的「区过滤」层没有任何判据（真实路径是对的，坏掉没人知道）；codebook 的 `unit` 只按列名猜（`user.depth` / `user.gender` 是 int，被标成 `text`）。
4. **spec 自己的两个"实测"数字对不上自己的规则**：`312,115 B / 05d5f8d2…` 是「行号序 + 无 `_sh`」算出来的，而 spec §3.5 要求 `src_id` 序、实现又按 X8 双写了两列 ⇒ 命令实际产出 **319,843 B / 371cd051…**。计划完成标准 #3 要求"这三个数必须与 spec-03 §1.3 对得上"，**从落地那天起就不可能达成**。我把两种口径都复算出来了（见 §2 第 12 行），差的 7,728 B 一分不差是那两列双写。

一句话：**能把数据集交出去，但还不能让一个只拿到文件的人判断"这是不是我要的那一版"。**

---

## 一、spec 忠实度（表）

图例：✅ 一致 · ⚠️ 偏离（实现有理由，但 spec / 计划没回写） · ❌ 未实现。

| # | 设计条目（spec 行） | 代码落点 | 判 | 证据 / 复现 |
|---|---|---|---|---|
| 1 | 三件套 + 文件名 `<tag>-<stamp>`（§3.3 L266–277） | `bundle_names` `exports.py:756` | ✅ | 真库产出 `answer-20261109-1430.{jsonl,codebook.csv,manifest.json}`；`--from-query` 多一个 `.query.mmq` |
| 2 | `as_of` 是**数字**（§3.4 ③ L414） | `exports.py:793` | ✅ | 实测 `"as_of": 2`，`type(...) is int`；改坏成 `"head"` ⇒ 判据红（M1） |
| 3 | 每文件 sha256、manifest 自己不算（§3.4 ③ L415） | `exports.py:812` | ✅ | `files[]` 恰好 2 项；`test_every_file_sha256_matches_the_bytes_on_disk` 逐字节复核 |
| 4 | 三种空分开（E6 / §3.4 ②） | `exports.py:632–644` | ⚠️ | JSONL 三态可分（`null` / 缺键 / `""`）；但 `n_blank` 用的是 `not value.strip()`（`:641`），**把「全空白」并进「空串」** ⇒ 真库 `user.headline` 报 419，其中 418 个 `""` + 1 个 `'      '`（6 个空格） |
| 5 | CSV 方言：`\r\n` + 最小引用 + BOM（§3.4 ① L337–339） | `render_csv` `exports.py:554–568` | ✅ | `b'\xef\xbb\xbf'` 开头、`\r\n` 85 处、含逗号/引号的格子被引号包住（`test_csv_dialect_…` 逐字节断） |
| 5b | **方言唯一**（E2：整表导出与审计导出同一份 writer） | `time_ops.py:2780` 仍有一个 `csv.writer(..., lineterminator="\n")` | ❌ | `exports.py` 内 `csv.writer` 1 处（判据用 AST 数到了），**产品里还有第二份**；审计页根本没换 writer |
| 6 | `--at` 语义（§3.3 L304–305、E4/E5/E10） | `exports.py:311–316, 1029–1038` | ✅ | `--at 2` 与不给 `--at` 逐字节相同；`--at 3` ⇒ 3；`--at 0` ⇒ 0 行 + 警告 + `as_of: 0`；`MUTRES01` 那条真变异（as_of 写字符串）被杀 |
| 6b | 漏斗五层「活行/墓碑/区过滤/limit/导出」（§3.4 ③ L401–402、E7） | `exports.py:350–358` | ⚠️ | **历史版本少一层**：`--at 1` 的 funnel 只有 `活行/区过滤/limit/导出`（`:351` 的 `if at == head`），人话输出也**静默**少一段。模块 docstring `:111–113` 写了理由，但 D-89 / spec 没回写 |
| 7 | `--from-query` 漏斗取 `HybridResult` 自带读数（§3.4 ③ L420、E15） | `exports.py:372–391` | ✅ | 真库实测 `图遍历节点 22 → 关系侧候选 12 → 向量活行 616 → 真打分 11 → 返回 11 → 区过滤 0 → limit 0 → 导出 11`，五层互不相等 |
| 7b | 该漏斗层序（spec L423 只列七层） | 同上 | ⚠️ | 实现多一层 `limit`（无害，但 spec 未登记） |
| 8 | `--columns` 顺序即表头、未知列 ⇒ 3（E12） | `resolve_columns` `exports.py:229–267` | ✅ | 表头 `["src_id","body_text"]` 如给出；`nosuch` ⇒ 3 并列出该类列 |
| 8b | **时间列双写**（模块 docstring X8，spec 里没有） | `_with_time_companions` `exports.py:279–287`、`build_records:512–526` | ⚠️ 自造 | 每个 `*_at` 后插一列 `*_sh` ⇒ 真库 `answer` 从 12 声明列变 14 列；**spec 的通篇列数读数（12 列 / 312,115 B）因此全部对不上**（见第 12 行） |
| 9 | codebook 12 列 + 6 条 note（§3.4 ②） | `build_codebook` `exports.py:602–662`、`_column_note:715–731` | ✅ | 真库 `answer.excerpt` 84/84 null 的那句话逐字命中；`user.headline` "空串占 36.8%" |
| 9b | **codebook 表头要写死"CSV 里三态分不开"这件事**（§3.4 ① L341） | `exports.py:621–623` 明确**拒绝**写进去 | ❌ | docstring 自己写「本文件**不**把上面这段话写进 codebook 的表头」。后果是**单拿 codebook 也读不到这条警告**——它只在 `--help` / manifest / 源码注释里 |
| 9c | `unit` 按"列名规则 **+ 观测**"（§3.4 ② L360） | `_column_unit` `exports.py:700–712` | ⚠️ | 只按列名。真库 `user.depth`（int，值域 2 种）、`user.gender`（int）都被标成 `text`；`is_collapsed` 标成 `flag` 但它其实是 0/1 的 int，观感对、口径没有依据 |
| 9d | `n_distinct` 是本份导出去重数、>10000 写 `—`（§3.4 ② L359） | `exports.py:645–657` | ✅ 实现 / ❌ 无判据 | 真库 `headline` 715、`voteup_count` 67，与 spec 一致；但**判据里 `n_distinct` 只被断成 0**（`tests/test_mm_export.py:295,306`）⇒ 恒写 0 也全绿（M10 存活） |
| 10 | `--max-bytes` 先序列化、过闸、零文件零 `.tmp`（E11） | `exports.py:1063–1067` | ✅ | `--max-bytes 100` ⇒ 3、目录不存在、无 `.tmp`（M9 改上限被杀） |
| 10b | 闸的**范围** | 同上 | ⚠️ | 只闸数据文件；codebook / manifest 不计入 |
| 11 | `--out` / `--force` 语义（§3.3 L255–264、Y7） | `write_bundle` `exports.py:821–863` | ✅ | 手稿 `我的稿子.md` 在 `--force` 后原样；无 `--force` 同名 ⇒ 3（M7 被杀） |
| 12 | §1.3 的实测读数 `312,115 B / sha256 05d5f8d2…` | —— | ❌ 对不上（**spec 自己的口径也自相矛盾**） | 命令实际产出 **319,843 B / 371cd051…**。我按 `all_rows` 行号序 + 去掉 `*_sh` 重算 = **312,115 B / `05d5f8d21f6de270`**，与 spec 逐位相同 ⇒ spec 的读数是"行号序 + 无双写"，而 §3.5 要求 `src_id` 序、实现又双写。差额 7,728 B |
| 13 | 网页 §3.6 ① `Download` 响应类型 | 无 | ❌ | `grep 'class Download'` 0 命中；`webpages/__init__.py` 的 `render` 仍只有 2-tuple |
| 14 | 网页 §3.6 ② `/db/export` 三屏 + 先看漏斗再下 | 无（只做了 P21 的「导出」格，`time_ops.py:1525–1827`） | ❌ | `/db/export` 0 命中；P21 只在**导出之后**显示行数/列数/版本（`time_ops.py:1770–1803`），没有漏斗、没有四个下载链接 |
| 15 | 网页 §3.6 ③ 删掉控制台的 `&format=csv`（Z1/Z2） | `query.py:602,607,616` 全在 | ❌ | `tests/test_web_query.py:475` 的旧判据也还在、还绿——spec L467 明写它"要改指向 `/db/export`" |
| 16 | 网页 §3.6 ④ 审计页换 `Download`（Z3/E17） | `time_ops.py:2820–2834` | ❌ | `href = "data:text/csv;base64," + data`（`:2826`）原样；`_audit_csv`（`:2777`）照旧是第二份 CSV 方言 |
| 17 | `mm-audit --category` 把 5 次扫收成 1 次（E19/Z4） | 无 | ❌ | `grep -- '--category'` 0 命中 |
| 18 | 六处清单（E20，spec 的 48→49 / 31→32） | `cli._build_parser()` | ✅（按 00-integration 的口径） | 现注册表 **52 条 / 35 条 `mm-*`**，docstring 写「五十二」，epilog 写「三十五条」——spec 的 49/32 已被 §3 的 52/35 取代 |
| 19 | 计划 T-1 的 `tests/test_asof_all_rows.py`（计划 L36） | 实际在 `tests/test_engine_readat_rows.py` | ⚠️ | A1–A5 都在（8 条用例），只是文件名与计划的 "Files" 不一致；A2 的口径从"spy `_row_payload_from_blob` 计数"变成"spy `read_raw` ≤ 2N"（更强，但计划没回写） |
| 20 | D-90 的 `_ReadAtView.all_rows` | `multimodel.py:7382–7451` | ✅ | 一趟扫、形状门、`_visible_at` 单点、同身份多行不去重；真库 `read_at(2).all_rows` 与 `all_rows` 逐条相同 |

**计数**：20 个条目里 ✅ 9、⚠️ 6、❌ 5。❌ 全部落在**网页**与**spec 自己的读数**上，没有一条落在 `mm-export` 的取数/落盘主链上。

---

## 二、判据质量

### 2.1 四种恒真形态，各抓到一例

| 形态 | 在哪 | 为什么它恒真 |
|---|---|---|
| **正误同值（同一局部变量）** | `tests/test_mm_export.py:496` `assert manifest["counts"]["columns"] == len(manifest["source"]["columns"])` | 两个数在 `build_manifest`（`exports.py:799,809`）里**由同一个 `columns` 元组当场派生**，这条断言只能抓到"其中一个写错字"，抓不到"两个一起错"。而它们现在**就是一起错的**：文件 15 列、manifest 14 列 |
| **正误同值（复用被测函数）** | `:383` `record["created_at_sh"] == cli._fmt_time(1690000000)` | 实现与断言调的是同一个函数 ⇒ 只有 `:384` 的 `endswith("+08:00")` 在承重。可接受（spec 要求"不许自己 strftime"），但它不证明"时区对" |
| **取值域萎缩** | `:295/:306` `n_distinct == 0`（仅此两处） | 判据只见过 0 ⇒ 恒写 0 全绿（**M10 存活**）。真库 `headline=715`、`voteup_count=67` 这两个 spec 明写的读数**一条判据都没断** |
| **锚点不可达 / 夹具不覆盖** | `:279–306` 的 X4；`:724–761` 的区过滤 | ① X4 夹具（`:285–289`）里**没有"部分为 null"的列** ⇒ 把 `n_null == n_rows` 改成 `n_null > 0` 输出一个字节都不变（**M4 存活**），而用例 docstring `:282` 声称"改坏会红"。② 区过滤只在 `--from-query` 这条路上断过；`--kind --workspace` 与 `--from-ids --workspace` **零覆盖**（**M8 存活**） |

另外：`tests/test_mm_export.py` 的模块 docstring 说"每条判据都先见过它红"，但仓库里**没有留下那次红的记录**；而 M4 证明**至少有一条声称会红的改动其实不红**。

### 2.2 十次手工改坏（改完逐字节还原）

方法：`_scratch/review03/mutate.py`（每条约 1 次字面替换，命中数必须恰好 1；跑点名的判据；`finally` 里从内存原件写回并核 sha256）。原件 `307d442488f6ea78…`，还原后同值，`git status` 对 `exports.py` 空。

| # | 改坏了什么 | 点名的判据 | 结果 |
|---|---|---|---|
| M1 | `manifest.as_of` 写成 `"head"` | `test_manifest_as_of_is_a_number_…` | **被杀**（1 failed） |
| M2 | `render_csv` 的 `lineterminator` 换成 `\n` | `test_csv_keeps_a_multiline_body_in_one_cell` | **被杀** |
| M3 | codebook 用 `row.get` 统一计数（三态压成一个） | `test_three_kinds_of_empty_get_three_counts` | **被杀** |
| M4 | note 规则 `n_null == n_rows` → `n_null > 0` | `test_codebook_six_note_rules_are_exact` | **存活**（1 passed）← 夹具没有"部分 null"的列 |
| M5 | 忽略 `--at`，永远读当前提交点 | `test_at_pins_the_old_head_after_a_new_commit` | **被杀** |
| M6 | 裸编号在两类里都有时猜第一个 | `test_a_bare_id_that_exists_in_two_kinds_…` | **被杀** |
| M7 | 同名文件已存在时照写（不用 `--force` 也覆盖） | `test_force_only_replaces_the_bundle_…` | **被杀** |
| M8 | 「区过滤」丢了几条一律记 0 | `test_the_workspace_filter_is_a_number_in_the_funnel` | **存活** ← 该用例走的是 `--from-query`，根本没碰 `_filter_rows` |
| M9 | 字节闸上限放宽 10 万倍 | `test_the_byte_gate_writes_nothing_…` | **被杀** |
| M10 | codebook 的 `n_distinct` 恒写 0 | `test_three_kinds_…` + `test_codebook_six_note_rules_…` | **存活** |

**7 杀 / 3 存活。** 三条存活都不是"实现坏了"，而是**判据没长在那条路上**——它们可以原样留着，等 spec 里那些读数被改坏时全绿放行。

### 2.3 M4 存活的真实后果（不只是判据问题）

把 `n_null > 0` 那句话放到**真库**上：`user.follower_count` 有 39 行 null、1100 行有值（`D-93` 记过这个 39），codebook 会写

```
user,follower_count,...,n_null=39,...,note=整列都是 null：这一列在库里从没被填过，不要拿它做统计
```

——一句**假话**，而且正是 D-89 立论要消灭的那种假话。今天的实现是对的（`n_null == n_rows`），但它对得**没有任何判据保护**。

---

## 三、合作者视角的真实体验（贴输出）

场景：我在 `_scratch/bge/mm`（admin/demo1234，head 2，1756 活行）上真的导了一份，然后**把 codebook 与 manifest 收走**，只留数据文件。

### 3.1 导的是什么（真库实跑）

```console
$ python -m sentidb.cli mm-export --store _scratch/bge/mm --app-db _scratch/bge/app.db \
      --out _scratch/review03/real --kind answer
目标：_scratch\review03\real（新建）
库：_scratch/bge/mm（库身份 35925e8f8a17；当前第 2 版，导出第 2 版）
取数：answer 活行 84 条 · 墓碑 0 条 · 区过滤 0 条 · 超出限额 0 条 → 84 条；按编号升序
列：14 列（不含 body_html；要带它加 --with-html）
写：answer-20261109-1430.jsonl  319,843 字节  sha256 371cd051902278ef4cf3f605f1da68903fa7f4afa9231207503cf24465074cbf
  answer-20261109-1430.codebook.csv  998 字节  sha256 363eae913c5da3ccdfda731d4e29110e78782cb70903fcf73722817dbeb30d89
  answer-20261109-1430.manifest.json  1,707 字节  sha256 bd8d4a11a79518bd09929b5038b2e4a63c6934f3bd81b87760b600824dc656f2
```

跨进程复现（E3）成立：同一参数在两个子进程里跑，数据文件 sha256 都是 `2ae6ebde6d55…`、codebook 都是 `363eae91…`（manifest 不同，因为它含 `generated_at`——这是对的）。

### 3.2 只有 CSV、没有 codebook 时，我会误读什么

`pandas.read_csv`（2.3.3）真读一遍：

```python
>>> df = pd.read_csv('_scratch/review03/csv/answer-20261109-1430.csv')
>>> df.shape
(84, 15)
>>> df.dtypes[['excerpt','like_count','favorite_count','body_text']]
excerpt           float64
like_count        float64
favorite_count    float64
body_text          object
>>> df['excerpt'].isna().sum(), df['body_text'].isna().sum(), (df['body_text']=='').sum()
(84, 1, 0)
```

三句误读，全都会写进方法章：

1. **`excerpt` 缺失率 100%** —— 我会写成"84 条回答的摘要全部缺失"。真相是**这列从来没被写过**（`84/84 null`，codebook 那句"不要拿它做统计"才说得清）。同一份文件里 `like_count` / `favorite_count` 也是一样，而它们连"缺失"都不是，是**这个采集管线没这一项**。
2. **`body_text` 有 1 条缺失** —— pandas 读到 1 个 NaN，我会当成"有一条正文没抓到"。真相是那条正文是**空串**（`""`，键在、值空）——"抓到了但内容是空"，与"没抓到"在库里是两个状态，进了 CSV 变成同一个空单元格。
3. **`kind` 不在 manifest 的列清单里** —— 我按 `manifest.source.columns`（14 个）去对表头，对的却是 15 个。

只有 codebook 能救的三件事，都在这张表里（真库 `--kind user`）：

```csv
kind,column,declared,json_type,n_rows,n_present,n_null,n_blank,n_absent,n_distinct,unit,note
user,headline,Y,str,1139,1139,0,419,0,715,text,空串占 36.8%：空串是「抓到了但内容是空」，不是缺失
user,follower_count,Y,int,1139,1139,39,0,0,750,count,
user,voteup_count,Y,all_null,1139,1139,1139,0,0,0,count,整列都是 null：这一列在库里从没被填过，不要拿它做统计
user,found_via,Y,all_null,1139,1139,1139,0,0,0,text,整列都是 null：这一列在库里从没被填过，不要拿它做统计
```

**但 codebook 自己也有一个说不圆的地方**：它说 `headline` 空串 **419**，而 pandas 只看到 **418** 个 NaN。差的那一个不是 bug，是 `'      '`（6 个空格）——它被 `not value.strip()` 算成"空串"，但在 CSV 里是一个**有内容**的格子：

```python
>>> u = pd.read_csv('_scratch/review03/user/user-20261109-1440.csv')
>>> u['headline'].isna().sum(), (u['headline']=='').sum()
(418, 0)
>>> sorted({repr(v) for v in u['headline'] if isinstance(v,str) and v.strip()==''})
["'      '"]
```

⇒ **`n_blank=419` 与"空串占 36.8%"这句话差一个**。按 codebook 做填充策略，N 会与按文件做的差 1。

### 3.3 多行正文 / 逗号 / 引号 / 中文：真的没坏

```python
>>> rows = list(csv.reader(open(p, encoding='utf-8-sig', newline='')))
>>> len(rows), {len(r) for r in rows}
(85, {15})
>>> multi = [r for r in rows[1:] if '\n' in r[4]]
>>> len(multi), max(r[4].count('\n')+1 for r in multi)
(62, 182)
>>> multi[0][4].split('\n')[:3]
['第一行', '第二行, 有逗号', '第三行 -- 与 "引号" 和 <a href="x">链接</a>']
>>> raw = open(p,'rb').read(); raw[:3], raw.count(b'\r\n')
(b'\xef\xbb\xbf', 85)
```

- **62 条多行正文、最长 182 行**，在 CSV 里**各自仍是一个单元格**；`csv.reader` 记录数 85 = 表头 + 84，没有一条被撕开。E1 在**真库**上成立（不只是夹具）。
- BOM 在、`\r\n` 恰好 85 处（= 记录数），格子里的裸 `\n` 只来自被引号包住的正文。
- 中文、逗号、双引号、`<a href="x">` 全部原样往返。

> ⚠️ 一个附带的观察：默认只去掉 `body_html` **列**，不去掉**正文里内嵌的标记**。实测本次 answer 的 84 条里有 **1 条 `body_text` 含 `<`、0 条含 `<a `**（设计稿 §2.6 记的是 pin 116/271、article 60/178 那一档）。对"原文"来说这不算错，但下游分词前必须自己剥，codebook 里没有一个字提到这件事。

### 3.4 `manifest.json` 能不能让我独立判断"是不是我要的那一版"？

**能答一半。**

```json
  "store": {"as_of": 2, "head": 2, "store_id": "35925e8f8a17",
            "embedding": "BgeEmbedding", "vector_dim": 512, "path": "_scratch/bge/mm"},
  "tool": {"command": "mm-export --store _scratch/bge/mm --app-db … --kind answer", ...},
  "files": [{"name": "answer-….jsonl", "bytes": 319843, "sha256": "371cd051…"},
            {"name": "answer-….codebook.csv", "bytes": 998, "sha256": "363eae91…"}]
```

- **答得了**：`as_of` 是数字（不是 `"head"`）、命令原文在、两个文件的 sha256 在 ⇒ 我能核对"我到手这份没被人改过"，也能说"这是第 2 版"。
- **答不了**：`as_of` 只是**这个库自己的提交序号**。两个不同的库都可以是 `as_of: 2`；同一个库明天再导一次也还是 `as_of: 2`，而 `head` 会变。manifest 里**没有内容级指纹**（`state_digest.content_digest` 在 `src/sentidb/state_digest.py:191` 已经有了，导出没用它）。
- **更糟的是 `store_id` 是路径的哈希，不是内容的**。同一批字节拷到别的目录：

```python
>>> appdb.store_id('_scratch/bge/mm'), appdb.store_id('_scratch/review03/mmcopy')
('35925e8f8a17', '991311fb6812')
>>> open('_scratch/bge/mm/commit.json','rb').read() == open('_scratch/review03/mmcopy/commit.json','rb').read()
True
```

⇒ 我把库拷一份给合作者，他手上的 manifest 说的库身份与我的**不同**，而内容一个字节没变（`D-94` 已经点过这条，但导出没接上 `state_tag` / `content_digest`）。**结论：manifest 能证明"文件没被改"，不能证明"库是哪一份"。**

### 3.5 两处会当场把人绊住的输出

```console
$ mm-export … --from-query q2.mmq --embedding bge
取数：语句返回 11 条 · 区过滤 0 条 · 超出限额 0 条 → 11 条；按查询名次保序
…
复现：同一条命令 + 同一个 --at 2 ⇒ 数据文件的 sha256 应当相同。      ← 叫你加 --at 2

$ mm-export … --from-query q2.mmq --embedding bge --at 2
用法错误：--from-query 不接受 --at：查询跑的是**当前提交点**，…      ← 加了就退 3
```

最后一行还带着 Markdown 星号（这条只进 stderr，没被"人话"判据关住）。

```console
$ mm-export … --kind answer --at 1
取数：answer 活行 84 条 · 区过滤 0 条 · 超出限额 0 条 → 84 条      ← 「墓碑」那一层消失了
$ python -c "…['funnel']"
['活行', '区过滤', 'limit', '导出']                                  ← 四层，不是五层
```

---

## 四、缺陷清单

分级：**P0** 让 D-89 的立论不成立 / **P1** 会让合作者得出错误结论或无判据保护 / **P2** 口径瑕疵。

### P0-1 网页交付面整体缺席（spec §3.6 四件 + E17/E18/E19）

- **现象**：`Download` 类型、`/db/export` 页、控制台删 `&format=csv`、审计页换 `Download`、`mm-audit --category`——**一项都没有**。网页上"导出"仍只有 `query.py` 的 3 列截图与 `time_ops.py` 的 base64。
- **复现**：`git grep -n 'class Download'` / `git grep -n '/db/export'` 均为 0 命中；`sed -n 616p src/sentidb/webpages/query.py`；`sed -n 2826p src/sentidb/webpages/time_ops.py`。
- **期望**：spec §3.6 的四个落点，或把 §3.6 从 spec 里删掉并在 D-89 里写明"网页这一轮不做"。
- **影响**：D-89 的立论是"删掉再渲染一次那条路"；不删，研究者从网页拿到的仍是**交付率 2.09%** 的截图，而 CLI 修得再好也救不了那两条路。判据表里 E17/E18/E19 三条**没有对应用例**，却仍被 `00-integration` §4.6 记作"判据 28"。

### P1-1 manifest 的列数与文件差一（`counts.columns` / `source.columns`）

- **现象**：`--kind answer` 的 CSV 表头 15 列、`pandas` 读回 `(84, 15)`，manifest 写 `counts.columns: 14`；`--columns src_id,body_text` 的 JSONL 有 3 个键（`kind` 恒在），manifest 写 2。
- **复现**：`python -m sentidb.cli mm-export … --kind answer --format csv`，再 `pandas.read_csv(...).shape`；或 `--columns src_id,body_text` 后看第一条记录 `sorted(rec)`。
- **期望**：`counts.columns` 计入 `kind`，或明写 `"columns_excluding_kind"`；codebook 也给 `kind` 一行（`declared=N`）。
- **影响**：合作者按 manifest 核对表头，永远差一。这条正好被 §2.1 那条恒真断言（`test_mm_export.py:496`）遮住。

### P1-2 `n_distinct` 没有任何正向判据

- **现象**：判据只断过 `n_distinct == 0`（全 null 列与 0 行 kind）。把实现改成恒写 0，28 条全绿（M10 存活）。
- **复现**：`_scratch/review03/mutate.py` 的 M10；或手改 `exports.py:657`。
- **期望**：至少一条夹具断一个**非零**值（例如 `user.headline` 715 / `voteup_count` 67 这种 spec 已经写出来的读数）。
- **影响**：codebook 的第四列（去重值数）坏了没人知道，而"这一列有多少种取值"是研究者判断"能不能当类别变量"的第一眼。

### P1-3 `--kind` / `--from-ids` 的「区过滤」层无判据

- **现象**：`_filter_rows`（`exports.py:473–479`）把丢弃数硬编码成 0 也全绿（M8 存活）——唯一断过区过滤的用例走的是 `--from-query` 的 `cli._filter_to_workspace`。
- **复现**：M8；真库上 `--kind answer --workspace ws_5fd9dedf` 实测是对的（`活行 84 → 区过滤 83 → 导出 1`），说明**路径本身没问题，只是没人看着它**。
- **期望**：一条 `--kind … --workspace WS` 的用例断 `区过滤 83 / 导出 1`（真库数可直接搬，或夹具造 3 丢 2）。
- **影响**：spec 说"漏斗是这一块的立命之处"；这条路上它现在可以是假的。

### P1-4 X4 的夹具缺"部分为 null"的列 ⇒ 声称的红不会发生

- **现象**：`tests/test_mm_export.py:282` 声称"`n_null == n_rows` 改成 `> 0` 会红"，实测**不红**（M4）。夹具五列里只有 `all_null` 有 null，且是全覆盖。
- **复现**：M4；真实后果见 §2.3（`follower_count` 39/1139 会被写成"整列都是 null"）。
- **期望**：夹具加一列"3 行有值 + 1 行 null"，并断那一行的 note 是**空**。
- **影响**：D-89 的核心承诺（"从没填过"与"值是空"分开）在**部分缺失**这个最常见的情形上没有防线。

### P1-5 历史版本的漏斗少一层且静默

- **现象**：`--at 1` 的 funnel 是 `['活行','区过滤','limit','导出']`，`墓碑` 那一层不存在；人话输出也**不说**少了它。
- **复现**：`mm-export --kind answer --at 1`，看 stdout 与 manifest。
- **期望**：要么给「墓碑」一个诚实口径（例如"这一版不可算"写 `—` 并在 note 说清），要么在 spec §3.4 / E7 里把"历史版本不报"写成裁定（现在只写在模块 docstring `:111–113`）。
- **影响**：两份导出（`--at 2` 与 `--at 1`）的 manifest 形状不同，而合作者拿它做脚本时会 `KeyError` 或静默读 0。

### P1-6 manifest 缺内容级指纹，`store_id` 是路径哈希

- **现象**：同一批字节拷到别的目录，`store_id` 从 `35925e8f8a17` 变 `991311fb6812`；manifest 里没有 `state_digest` / `state_tag`。
- **复现**：`appdb.store_id` 对两个目录各算一次；对比 `commit.json` 逐字节相同。
- **期望**：`manifest.store` 加 `state_digest`（`src/sentidb/state_digest.py:191`，06 已交付）与 `state_tag`，两者都带算法名；`store_id` 保留但标明"路径身份，不是内容身份"。
- **影响**：这是"这份是不是我要的那一版"的**唯一**可判形态；现在只能靠 `as_of` 这个库内序号 + 对路径的信任。

### P2-1 `--from-query` 的收尾提示叫用户加一个会被拒的参数

- 现象/复现：见 §3.5。落点 `exports.py:992`（无条件印）与 `:922–926`（拒绝）。顺带那条消息里有未经处理的 `**…**`。
- 期望：`source == "query"` 时不印 `--at`，改印"要固定时刻请先落成 id 清单"。

### P2-2 codebook 的 `unit` 只按列名，不"观测"

- 现象：`user.depth` / `user.gender`（int）标 `text`；spec §3.4 ② 明写"按列名规则 **+ 观测**"。
- 落点：`exports.py:700–712`。期望：`_column_unit` 收一个 `json_type` 参数（int + 名字不命中 → `count` 或 `—`，别撒谎）。

### P2-3 `n_blank` 把"全空白"并进"空串"，note 也跟着算

- 现象/复现：见 §3.2（419 vs 418；`'      '`）。落点：`exports.py:641`、`:722–724`。
- 期望：`n_blank` 只数 `""`，另开 `n_whitespace`（或 note 里写"其中 1 个是全空白"）。

### P2-4 codebook 的表头没有那句"CSV 里三态分不开"

- 现象：spec §3.4 ① L341 要求写进表头；实现 `exports.py:621–623` 明确拒绝。
- 影响：codebook 单独流传时（最常见的流传方式），"三态在 CSV 里合并"这条前提**不在文件里**。可改成在 `note` 列对三列各写一句，或加一行 `#` 注释（CSV 解析器读成一行 12 列仍是合法的）。

### P2-5 字节闸只闸数据文件

- 现象：`--max-bytes 100` 在 codebook 有 998 B 时仍可能通过（它只比 `len(data)`）。落点 `exports.py:1063`。
- 期望：把 codebook+manifest 的字节一起算，或把参数名改成 `--max-data-bytes`。

### P2-6 `--from-ids --at` 仍是 O(N²)

- 现象：`_get_row`（`exports.py:459–461`）在 `view` 非空时逐条 `view.get_row`（反向线性扫）；D-90 的批量口只在 `--kind` 这条路上用。一个 1000 条的名单在 `--at 旧版` 上就是 1000 次半程扫。
- 期望：`--from-ids --at` 时先 `view.all_rows` 建索引（或至少写明这条路的代价）。

---

## 五、下一步（3 条）

1. **先把网页面这一刀补上或砍掉**：补 = `Download` + `/db/export` + 删 `query.py` 的 `format=csv` + 审计页换 writer（E17/E18/E19 各来一条判据）；砍 = 从 spec §3.6 删掉四节、在 D-89 里写"本轮只交付 CLI"，并把 `00-integration` §4.6 的"判据 28"改成"CLI 判据 28 / 网页 0"。**两件事必须选一件**——现在是"写着有、实际没有"。
2. **把 manifest / codebook 与文件的口径对齐**：`counts.columns` 计入 `kind`、`unit` 接上观测、`n_blank` 拆出全空白、`store` 加 `state_digest` + `state_tag`。这四项都是合作者**第一眼**就要用的读数，改动面都在 `build_codebook` / `build_manifest` 两个函数里。
3. **补三条判据、回写两处读数**：① `n_distinct` 断一个非零值；② `--kind --workspace` 断 `区过滤 83 / 导出 1`；③ X4 夹具加"部分 null"的列。同时把 spec §1.3 的 `312,115 B / 05d5f8d2…` 与 §3.5 的顺序规则对齐（要么改读数，要么改「行号序」的规则），并把计划完成标准 #3 的那个数改成命令实际能产出的 `319,843 B / 371cd051…`（或明确写"不含双写列时 312,115 B"）。

---

### 附：本报告用到的现场产物（都在 `_scratch/review03/`，已 gitignore）

```
real/   answer …jsonl 319,843 B · codebook 998 B · manifest 1,707 B
csv/    answer …csv（pandas 读回 84×15）
user/   user …csv（headline 419 blank 的来源）
html/   --with-html 834,040 B（差额 514,197 B，与 spec 逐字节相同）
all/    六类 1756 行 · 38 列 · 1,143,425 B（与 00-integration §4.6 一致）
at0/ at1/ query2/ ws/ col2/ mmcopy/  mutate.py  app_copy.db
```
