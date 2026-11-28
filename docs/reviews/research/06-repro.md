# 06 可复现与产出物 —— 审查（研究面 06）

> **STATUS：审查完成。** 对象 `e854cdd`（2026-11-09），Python 3.11 + `HF_HUB_OFFLINE=1`。
> 真库 `_scratch/bge/mm` + `_scratch/bge/app.db`（admin / demo1234）：`head 2`、`next_seq 3`、512 维、
> `schema.json` 的 `embedding` 段只有 `{"name": "BgeEmbedding"}`（**老库形状**）。
> 现场产物在 `_scratch/review06*`（导出、档案、两份副本、一份损坏库、变异脚本）。
> **没有改任何源码**：五份在审文件与 HEAD 逐字节相同（`git hash-object` 对照，见文末），
> 9 条变异逐条还原并校验 sha256。工作树里另有一句**别人的** `# MUTRF01` canary（`storage/segment_store.py`，
> 来自 `scripts/mutation_critical_fixes.py`，mtime 14:28:57，不是本次动的）——所以本文不拿 `git status` 当证据。

---

## 0 结论

1. **状态那一半是硬的，方法与产出那一半还是自述。** `state_digest` 在真库上可复算、跨路径不变、改一字节即变，
   "第一处不同"的顺序也对（0 / 1 / 3 / 4 四档都在真库上实测到；5 由 R6 覆盖）。但 `--check` **从不重跑**产生这条结果的命令：
   它把产出物重新哈希一遍，然后印「结果逐字相同」。我用一份**谁也没算过的 CSV**（两行编造的 answer）
   盖章再核对，得到「结论：相同 · 退出码 0 —— 已提交字节逐字节相同、结果逐字相同」（§3.8）。
2. **交付这一步仍要一套手续。** 同一份库搬到另一个目录，`--check` 先退 **3**（`app.db` 的 session 绑着按路径算的
   `store_id`）；补 `mm-account --init` + `mm-login` 两步之后才退 0（§3.4）。收件人拿到**归档**（没有 `.git`）时，
   同一条命令退 **1「不同」**，理由只是 `code.commit` 从 `e854cdd…` 变成 `None`（§3.7）。
3. **判据里有一条关键的恒真。** 计划 R2 声称"夹具里状态与结果都不同、顺序错了就报结果"——没有落地：
   R2 的坏副本只改库、不改产出物，"结果"那一级永远是"相同"。把 `_judge` 真改成"先比结果"，
   R2 **照样绿**（§2.2 M9）。另外两条（`state_tag` 的 `sorted`、`code` 的比对）也没有判据咬住。

⇒ "交给合作者能不能复现"：**部分**（§5）。

---

## 1 spec 忠实度（表）

| 契约 | 判定 | 落点 / 证据 |
|---|---|---|
| **C1** 五行抬头，顺序定死 | **部分** | 只有 `mm-repro --stamp` 印（`mmcmd/repro.py:617-637`，8 行，前 5 行与 C1 同序）。`cli.py` 里没有 `_print_provenance` 这类函数；`mm-stats` 实测首行是「库路径：」 |
| C1 第 3 行必须含「不证明内容」 | 实现 | 常量 `state_digest.py:87`，`repro.py:625` 逐字用（没有各处手写一份） |
| C1 第 4 行 `# 库记录: embedding=` 前缀不改 | **部分** | `repro.py:604-614` 是"追加维数 + 查询侧"；`cli.py:2240` / `3748` 仍是旧的一行（无维数、无查询侧） |
| **C1 覆盖面：8 条结果命令** | **未实现** | 全仓 `状态标记：` 只出现在 `repro.py`（`mm-query` / `mm-stats` / … 一条都没有） |
| **C2** 三条命令补 `--json`（`provenance` 键序 `store/code/method/result`） | **未实现** | `mm-query --help` 里没有 `--json`；`repro._check_json`（`repro.py:972-987`）是核对结果，不是 provenance 对象 |
| **C3** 算法串 / `sorted` / 缺文件 `Corrupt` / 长文件只读前缀 | 实现 | `state_digest.py:83-92,119,126-145,160`；缺文件实测退 **4**（§3.10） |
| C3 的"算法名随读数一起输出" | 实现 | 档案里 `state_tag_algo` / `state_digest_algo` / `method_digest_algo` / `result.digest_algo` 四格都在 |
| **C3' 数字读数** | **不一致** | 计划 §0 与 spec §4.1/§4.4 记 `state_digest=1e00fd6d…`、`bytes_hashed=3,086,664`；实现给出 `25a7e54038e8d793` / `3,088,505`（原因见下） |
| **C4** `<artifact>.manifest.json` / 已存在 ⇒ 3 / `created_at` 带 `+08:00` | 实现 | `repro.py:1004-1023`（`.tmp` + `os.replace`）、`1035-1038`；实测 `2026-11-09T14:33:39+08:00` |
| **C5** 三档 + 状态→方法→结果 + `--check` 只读 + 只有 tag ⇒ 3 | 实现（**但顺序无判据**） | `repro.py:878-925`（`889` 先算状态）、`1191`（`recover="report"`）；R7 / R3 绿；§3.5 实测 |
| **C6** `query_side` 声明 + 命令层覆盖 + 抬头印覆盖值 | **半实现** | 声明：`relational/loader.py:494-535`、`multimodel.py:1324-1349`；覆盖只挂在 `mm-repro`（`cli.py` 无 `embedding_side`）；**引擎不读它**（`multimodel.py:6298` 无条件 `embed_queries`） |
| **C7** `store_id` 退出判定 | 实现 | `repro.py:332-334`（只写 `store_id_basis`）、`_print_check` 的说明行；§3.4 实测 `35925e8f8a17 → e7f9b68827f8` 仍 0 |
| **C9** CSV 头三行 `#`（tag / digest+算法+字节数 / method） | **未实现** | `mmcmd/exports.py` 0 处「状态标记」；导出的 CSV 首行就是列名（§3.1） |
| 4.3 模型身份六键 / 老库不可回填 / 缺格 `None` 不猜 | 实现 | `multimodel.py:1842-1858`；真库档案六格里五格 `null`（§3.2） |
| 4.3 的降级文案（plan M2：`BgeEmbedding（未记录模型身份）`） | **未实现** | `cli.py:2799` 只有 `向量模型：BgeEmbedding`——研究员在老库上看不出"模型身份没记" |
| 4.4-1 档案住产物旁边、不进 `app.db` | 实现 | R13 绿；实测 `audit` 0 行不变 |
| 4.4-2 抬头默认打印、没有开关 | **未实现** | 与 C1 覆盖面同一条：只有 `--stamp` 会打 |
| 4.5 5 = 格式不认识 / 4 = 库坏 | 实现 | R6 绿；§3.10 实测 4 |
| **8** `_query_vector` 读声明（越界说明表里的落点） | **未实现** | `multimodel.py:6293-6298` 写死走查询侧，`--embedding-side` 改不了行为 |
| 自造：`--stamp` 必给 `--command`；`--score-digits` / `--score-column` / `--embedding-side` 只挂在 `mm-repro` | 3 条，均在 `--help` 里说清理由 | `repro.py:146-181`；`--command` 的空值在 `_stamp` 里退 3（`repro.py:1029-1034`） |

### 1.1 为什么 `state_digest` 的数对不上（C3'）

- spec §4.1 的算法与实现**一致**：`name NUL len NUL sha256(bytes[0:len])`，键 = `lengths` ∪ `{schema.json}`。
- 但 `state_digest.py:178-180` 的注释说"段格式与 06 §4.1 的探针**逐字相同**（`probe3.py::bytes_digest`）"——
  **这句不成立**：`_scratch/repro06/probe3.py` 的 `bytes_digest` 只喂 `name` + `sha256(data).digest()`，
  **既没有 NUL/长度，也没有 `schema.json`**。所以实现与探针至少差三处，不是注释说的"只差 schema 一处"。
- 后果：计划 §0 表里那两格验收数（`1e00fd6d…`、`3,086,664`）**用实现算不出来**；
  而 spec §4.4 的档案样例把 `bytes_hashed: 3086664` 写死了。照着计划复核的人会以为实现错了。
  真库实测：`25a7e54038e8d793` / `3,088,505 B`（= `lengths` 3,086,664 + `schema.json` 1,841）。

---

## 2 判据质量

判据总量：`tests/test_mm_repro.py` **24 条**、`tests/test_state_digest.py` **17 条**（`--collect-only` 核对），
合计 41 条 **6.86 s 全绿**；P21-9 / P21-10 两条单跑也绿。

### 2.1 四种恒真形态

| 形态 | 结论 | 证据 |
|---|---|---|
| ① 恒抛 | **没有**：R1（同库 ⇒ 0）、R4（换路径 ⇒ 0）、R12（无查询文本 ⇒ 0）、S3/S7 都是正例 | 41 条里正例与反例成对 |
| ② 双侧过滤后的 set 差集 | **没有明显**：R4 的 `store_id` 不同是**对照**（`test_mm_repro.py:343`），不是判定项；P21-10 的"整页 0 处「相同」"是子串扫描，但同一条还断言了「结论：不可比」，不是空扫描 | — |
| ③ 断言取的值在正误实现下相同 | **有 4 处**：R2（见 M9）、`sorted`（M1）、`code` 比对（M6）、`test_mm_repro.py:655` 那条 `assert _manifest_json(...)["result"]["digest"] == original`（改的是 CSV，档案根本没被重写 ⇒ 恒真） | 见 2.2 |
| ④ 锚点钉在不执行的代码上 | **没有**：P21-9 走真 CLI（spy 抓 argv）、R14 走真档案、M5 用 `pytest.raises` | — |

### 2.2 手工改坏 9 条（逐条还原，sha256 校验）

| # | 改坏什么 | 点名判据 | 结果 |
|---|---|---|---|
| M1 | `state_tag` 去掉 `lengths` 的 `sorted`（计划 S1 / MR01 的锚点） | 整个 `test_state_digest.py` | **绿（未被咬住）** `17 passed` |
| M2 | 摘要只哈希长度（`sha256(len)` 而非 `sha256(bytes)`） | `test_one_byte_inside_a_row…` | 红（咬住）`1 failed` |
| M3 | 覆盖面漏 `schema.json` | `test_the_schema_is_part_of_the_digest` | 红（咬住）`1 failed` |
| M4 | 打印顺序改成 结果 → 状态 | `test_r2…reports_the_state_level_first` | 红（咬住）`1 failed` |
| M5 | 缺 `state_digest` 时判"相同" | `test_r3…only_the_state_tag…` | 红（咬住）`1 failed` |
| M6 | 不再比对 `code`（`for key in ("version","commit","dirty")` → `()`） | 整个 `test_mm_repro.py` | **绿（未被咬住）** `24 passed` |
| M7 | `--check` 用缺省 `recover="truncate"` | `test_r7…not_even_an_orphan_tail` | 红（咬住）`1 failed` |
| M8 | `--stamp` 静默覆盖已有档案 | `test_r8…zero_bytes_touched` | 红（咬住）`1 failed` |
| M9 | 在 `_judge` 里**先算结果**、结果不同就先返回（计划 MR06 的忠实写法） | `test_r2…` | **绿（未被咬住）** `1 passed` |

**M9 是本次审查最重的一条判据缺陷。** 原因不是实现写错，而是夹具没把两个变量分开：

```
R2 的坏副本：只把 answer.rows 改一个字节   ← 状态变了
产出物 out.csv：一个字都没动              ← 结果那一级永远算"相同"
⇒ 无论先比哪一级，报出来的都是 state_digest
```

计划 R2 那一行写的是"夹具里**状态与结果都不同**——实现若顺序错，报的就是 `result`"（plan `T-4` 判据表）。
落地时只做了前半句。要咬住顺序，夹具必须让**两份都不同**：库改一个字节，**并且**产出物改一格分数。

**M1 是第二条**：计划 S1 要求"两份 `commit.json` 键序相反、内容相同 ⇒ tag 相等"，但它指向的
`tests/test_state_identity.py` 从未存在；`test_state_digest.py` 里也没有键序夹具。于是"跨机器序列化顺序不同也能同 tag"
这件事**没有任何东西在管**——而 `state_tag` 的全部价值就在这句话上。

**M6 是第三条**：`code` 的比对（`repro.py:795-803`）没有判据。它恰好是 §3.7 那个"归档被判不同"的机制，
也就是说：**已经在真库上咬到人的那条路径，测试一条都没有。**

---

## 3 合作者视角的真实体验（贴输出）

> 全部在真库上跑，命令前缀 `python -m sentidb.cli`，`$env:HF_HUB_OFFLINE=1`。

### 3.1 导一份 CSV（`mm-export`）

```
> mm-export --store _scratch\bge\mm --app-db _scratch\bge\app.db --out _scratch\review06\export --kind answer --format csv --limit 20

目标：_scratch\review06\export（新建）
库：_scratch\bge\mm（库身份 35925e8f8a17；当前第 2 版，导出第 2 版）
取数：answer 活行 84 条 · 墓碑 0 条 · 区过滤 0 条 · 超出限额 64 条 → 20 条；按编号升序
列：14 列（不含 body_html；要带它加 --with-html）
写：answer-20261109-1432.csv  59,785 字节  sha256 ff838b62…
  answer-20261109-1432.codebook.csv  998 字节  sha256 e1c86254…
  answer-20261109-1432.manifest.json  1,736 字节  sha256 395a7e11…
三件套：数据 + 变量字典 + 出处。……
```

CSV 的第一行（BOM 之后）：

```
kind,src_id,author_id,question_id,body_text,excerpt,created_at,…
```

**C9 要的三行 `#` 一行都没有。** 这份 CSV 贴进邮件/论文之后，**文件本身说不出它来自哪批字节**——
出处只在旁边的 JSON 里，而"旁边的 JSON"有两份（见 3.8）。

### 3.2 写档案（`--stamp`）

```
> mm-repro --stamp _scratch\review06\export\answer-20261109-1432.csv --command mm-export --argv kind=answer --argv limit=20 --store _scratch\bge\mm --app-db _scratch\bge\app.db

# 库身份：store_id 35925e8f8a17（按库的绝对路径算；换目录即换身份）
# 提交点：head 2 · next_seq 3 · 入库时间 2026-11-08T09:46:39+08:00
# 状态标记：state_tag 4cf831c73f4997de（提交点级：head + 文件长度表；**不证明内容**——要内容级请看 content_digest）
# 库记录: embedding=BgeEmbedding · 512 维 · 查询侧 未用到（这次方法里没有查询文本）
# 方法指纹：method_digest fe4808e18bf09d52（sha256/method/1）
# 状态指纹：state_digest 25a7e54038e8d793（sha256/bytes+schema/1，3,088,505 B）
# 结果指纹：result.digest 9626b47e7bea4e75（20 行，sha256/rows/1，score_digits 4）
# 代码：sentidb 0.1.0 · 提交 e854cdd185cb（工作区有未提交改动）
# 档案：_scratch\review06\export\answer-20261109-1432.csv.manifest.json
```

档案里的六格：

```json
"embedding": {"name": "BgeEmbedding", "model": null, "dim": null,
              "normalize": null, "query_instruction": null, "query_side": null}
```

这正是**老库如实说"我没记"**的样子（好的那一半）。但 `mm-info` 上仍只写 `向量模型：BgeEmbedding`——
研究员在老库上看不出这五格是空的，要等到写档案才发现。

### 3.3 原地核对 ⇒ 0

```
状态：相同 — state_digest 25a7e54038e8d793（sha256/bytes+schema/1，3,088,505 B：已提交字节逐字节相同）
方法：相同 — method_digest fe4808e18bf09d52（sha256/method/1；command/statement/argv 是**自述**，指纹证明的是档案没被改过）
结果：相同 — result.digest 9626b47e7bea4e75（20 行，sha256/rows/1，score_digits 4）
结论：相同 · 退出码 0 —— 已提交字节逐字节相同、结果逐字相同
# 没有比的：store_id 35925e8f8a17（只说明是哪一份副本，换目录即换身份；06 的 C7）· 库路径
```

这一屏是**诚实的**：方法行自己写了"command/statement/argv 是自述"。

### 3.4 换一个目录的同一份库 ⇒ 先是 **3**，办完手续才 0

把 `mm` 拷到 `_scratch\review06\elsewhere`，**其余一个字不改**：

```
> mm-repro --check …\answer-20261109-1432.csv --store _scratch\review06\elsewhere --app-db _scratch\bge\app.db

用法错误：admin 的 session 绑的 store 与当前这个不是同一个：session 里是 35925e8f8a17、
当前 --store 是 e7f9b68827f8（当前 --store 路径 D:\thinking\数据库\_scratch\review06\elsewhere）。
一个 app.db 只服务一个 store——`at_seq` / `request.seq` 都是某个库的 head，静默换库会让旧行指向新库的序号空间。
⚠️ 当初绑的那个 store 的**路径**取不出来……要么 `mm-logout --principal <名字>`，要么给命令换 --app-db
EXIT=3
```

照它的提示走"一套手续"（spec §2 E3 说过的那个）：

```
> mm-account --init admin --password demo1234 --app-db _scratch\review06\app.db
已引导管理员：admin（id=1，app.db：_scratch\review06\app.db）
> mm-login admin --store _scratch\review06\elsewhere --app-db _scratch\review06\app.db --password demo1234
已登录：admin（id=1，store_id=e7f9b68827f8，过期时间 2026-12-11T06:34:53+00:00）
凭据文件：_scratch\review06\.sentidb\1.session
```

再核对：

```
状态：相同 — state_digest 25a7e54038e8d793（…：已提交字节逐字节相同）
方法：相同 — method_digest fe4808e18bf09d52（…）
结果：相同 — result.digest 9626b47e7bea4e75（…）
结论：相同 · 退出码 0 —— 已提交字节逐字节相同、结果逐字相同
# 没有比的：store_id e7f9b68827f8（…）
EXIT=0
```

**判据本身是对的**（`store_id` 换了、判定没换，C7 成立）；**但"换目录仍 0"需要收件人先做两步与库无关的手续**，
而档案、抬头、README 都没写这两步。另外，session 文件落在 `<app-db 的目录>/.sentidb/`（见上面的"凭据文件"），
所以**同一个目录里的两个 `app.db` 共用一个 session**——我第二次 `--init` 到同目录的 `app2.db` 时，
登录直接被上面那条错误挡住（缺陷 D6 的后半段）。

### 3.5 改库里的一个字节 ⇒ 1，且第一处不同是**状态**

在副本的 `answer.rows` 偏移 **758505** 把 `CE Publications` 的 `C` 改成 `D`（长度不变、只差 1 字节）：

```
状态：不同 — state_digest 档案里 25a7e54038e8d793 / 这次 9c16b7954abf0d97（sha256/bytes+schema/1）
方法：未比（状态这一级已经不同——先证明输入是同一批字节，再谈方法）
结果：未比（状态这一级已经不同——先证明输入是同一批字节，再谈结果）
结论：不同 · 退出码 1 —— 第一处不同在 state_digest
EXIT=1
```

**这条完全符合 spec 4.5**：报状态、不报结果、下面两级记"未比"。这是整篇最值钱的一条读数。

### 3.6 让合作者只拿 CSV + manifest

```
> mm-repro --check _scratch\review06\export\answer-20261109-1432.csv
sentidb mm-repro: error: the following arguments are required: --store
用法错误：命令行参数有误（上面那条提示由 argparse 给出）
EXIT=3
```

**不能。** `--check` 必须同时有库。所以"CSV + manifest"这份最小交付**连核对都发不起来**。
加上库之后，还缺三样：

1. **可重放的命令行**：档案里只有 `{"kind": "answer", "limit": 20}`，而真命令是
   `mm-export … --format csv --at 2 --columns …`。`--at` 尤其致命——导的是**哪一版**这件事不在档案里
   （`store.head` 只说明库的当前头）。`mm-export` 自己的 manifest 里倒是有 `tool.command` 全文，
   可 `mm-repro` 不读它（见 3.8）。
2. **代码版本怎么拿到**：档案记了 `e854cdd…`，但没记仓库地址、没记依赖版本；收件人只被告知"不是这一版"。
3. **数据快照本体**：`--check` 要的就是库本身。库不在，`state_digest` 无从复算。

### 3.7 收件人拿到的是**归档**（没有 `.git`）⇒ 被判「不同」

把 `src/sentidb` 拷到 `%TEMP%\review06\src`（没有任何 `.git` 祖先目录），`PYTHONPATH` 指过去，再核对同一份档案：

```
状态：相同 — state_digest 25a7e54038e8d793（…：已提交字节逐字节相同）
方法：不同 — method_digest fe4808e18bf09d52（…）
  · code.commit 档案里 'e854cdd185cb7d376700df25845ce4650753615f' / 这次 None
结果：未比（方法这一级已经不同——结果不参与结论）
结论：不同 · 退出码 1 —— 第一处不同在 method.code.commit
EXIT=1
```

**数据一个字节没变、状态判"相同"，却因为"代码是以压缩包交付的"被判"不同"。**
按 spec 自己的口径（4.5 码表：1 = 两边的数据不一致，3 = 这份档案不足以回答），这应当是 **3**。
现在它会把收件人引去"重算一遍/换一份库"，而真正的原因是交付形态。

同一机制还有第二个触发点：`dirty`。本次盖章时 `git status` 非空（CRLF 假改动也算），
档案里 `"dirty": true`；按 `_judge_method` 的比对（`repro.py:795-803`），一个**干净检出**的同提交收件人会算得
`dirty false ≠ true` ⇒ 又是 1。（证据：`git hash-object src/sentidb/cli.py` 与 `git rev-parse HEAD:…` 相同，
内容一字未改，而 `dirty` 为真。）

### 3.8 一份**谁也没算过**的 CSV ⇒ 判「相同」

```
> mm-repro --stamp _scratch\review06\fabricated.csv --command mm-export --argv kind=answer --store _scratch\bge\mm …
# 结果指纹：result.digest 972366eab9482b63（2 行，sha256/rows/1，score_digits 4）
> mm-repro --check _scratch\review06\fabricated.csv --store _scratch\bge\mm …

状态：相同 — state_digest 25a7e54038e8d793（…：已提交字节逐字节相同）
方法：相同 — method_digest 20b99fcbc7657fab（…）
结果：相同 — result.digest 972366eab9482b63（2 行，…）
结论：相同 · 退出码 0 —— 已提交字节逐字节相同、结果逐字相同
```

这份 CSV 的两行是 `answer,999001,这条正文在这个库里根本不存在` / `answer,999002,第二行也是编的`。
**库里没有这两行，结论仍然说"结果逐字相同"。** 模块 docstring 老实写了"这不是重跑一遍"，
但**结论行**才是会被引用的那一句；它比实际证明的多。

顺带：这份 CSV 盖完章之后，目录里现在有**两份 manifest**：

```
answer-20261109-1432.csv            59,785 B   ← 数据
answer-20261109-1432.manifest.json   1,736 B   ← mm-export 的（sentidb-export/1，有完整命令行，无 state_digest）
answer-20261109-1432.csv.manifest.json 4,007 B ← mm-repro 的（sentidb.study/1，有 state_digest，无完整命令行）
```

同名同目录、格式互不相认、谁也不引用谁。收件人问"哪份是档案"时，`--check` 只认后者（前者被静默忽略）。

### 3.9 `--embedding-side` 只是"声明"——会不会让"可复现"变成空话

代码事实：

- `cli.py` 里**没有** `embedding_side`（`grep` 空）——这个旗子只存在于 `mm-repro`；
- `_query_vector`（`multimodel.py:6293-6298`）**无条件** `embed_queries`，不读任何声明、也不接受覆盖；
- `--check` 比的是"档案里的 `side`"与"库声明（或本次同样的覆盖）"，**从不与引擎实际行为对照**。

测试自己承认了这一点：R11 用一个**没有 `embed_query`** 的 `DocSideEmbedding`，声明 `document`，
再 `--embedding-side query`，断言抬头出现"本次显式覆盖"并且指纹变了——**这个覆盖在物理上不可能发生**
（模型没有查询侧），而测试把它当作正确行为固化下来。

我的判断：**它会让"方法"那一半变成空话，但没让整件事变成空话。**

- 不会：`state_digest` 是硬的（§3.5），`result.digest` 至少钉住了打印精度的口径；这两样承担了 90% 的重量。
- 会：`side` 这一格是**自述且可被核对器背书**。两个人可以在同一个"错误但一致"的声明上得到 0 分结论，
  而 `--check` 会说"方法：相同"。这不是"记录了一个不确定值"，是"把一个不确定值验证成了确定值"。
- 正确的做法不是删掉旗子，而是让 `--check` 在 `side_source == "explicit"` 时**降一档**
  （记 3 或至少不把这一格算进"相同"），并在抬头写"这一格是声明，不是实测"。

### 3.10 库少一个文件 ⇒ 4（这条是对的）

```
库损坏：CORRUPT：提交点说 versions-by-key.tsv 有 73605 字节，而盘上没有这个文件（…\versions-by-key.tsv）——
「你敢说它是这个状态就必须有它」，不许按 0 字节算：……
EXIT=4
```

C3 的"缺文件 ⇒ Corrupt"在命令层落到了 4，且文案说了"为什么不能按 0 算"。这条不用改。

### 3.11 真库上的**查询类**产出物：永远 3

同一份 CSV，按"它是一条查询的结果"来写档案（`--statement` 里有 `SIMILAR`）：

```
# 注意：这份档案不足以判「相同」——method.embedding.model：模型身份未记录……
# 注意：这份档案不足以判「相同」——method.embedding.dim：模型维数未记录……
# 注意：这份档案不足以判「相同」——method.embedding.side：查询侧未记录……

状态：相同 — state_digest 25a7e54038e8d793（…：已提交字节逐字节相同）
方法：不可比 — method_digest dabed5aaad1ece63（…）
结果：相同 — result.digest 9626b47e7bea4e75（20 行，…）
结论：不可比 · 退出码 3 —— 缺 3 格读数，这份档案不足以回答「是否相同」
# 缺的格：method.embedding.model —— 模型身份未记录：…
# 缺的格：method.embedding.dim —— 模型维数未记录：同上，补不出来
# 缺的格：method.embedding.side —— 查询侧未记录：…
EXIT=3
```

这是**正确行为**（没证据不判通过），但它有一个研究者必须提前知道的下场：
**真库是迁移来的老库，模型身份补不出来**（`create()` 是唯一写入时机），
所以在这份库上，**任何带查询文本的产出物都不可能被判"相同"**——永远 3。
"可复现"在这一格上不是"做没做对"，而是"这份库天生回答不了"，除非重建一个新库（重新建库 = 重新算向量 = 另一批字节）。

---

## 4 缺陷清单

### D1【严重】R2 不分离"状态"与"结果"，"第一处不同"的顺序没有判据

- **现象**：把 `_judge` 真改成"先比结果"，`test_r2…` 仍然绿（§2.2 M9）。
- **复现**：在 `repro.py:889` 前插一段"先算 `_judge_result`、不同就返回"，跑 `pytest tests/test_mm_repro.py::test_r2…` ⇒ `1 passed`。
- **期望**：坏副本同时改库与产出物（库改一字节 + 分数改第 4 位），让"顺序"成为唯一变量；或直接断言
  `first_mismatch` 在两份都不同时必须是 `state_digest`。
- **影响**：这是 spec J2 的核心承诺（"不一样时能自动指出第一处不同在哪一层"）。现在它只被"打印循环的顺序"挡着，
  真正的判定顺序可以反过来而全绿。

### D2【高】`state_tag` 的 `sorted` 没有任何判据

- **现象**：去掉 `lengths` 的 `sorted`，`tests/test_state_digest.py` 17 条全绿。
- **复现**：`state_digest.py:119` 改成 `dict(point["lengths"])` ⇒ 17 passed。
- **期望**：计划 S1 那份"两份键序相反的 `commit.json` ⇒ 同 tag"的夹具（`tests/test_state_identity.py` 从未存在）。
- **影响**：跨机器/跨 Python 版本时键序可能不同；一旦实现丢了 `sorted`，"同一份库两台机器同 tag"这句话就不成立，
  而没有东西会报错。

### D3【高】`code` 的比对没有判据，而它已经在真库上咬错了人

- **现象**：M6（去掉 `version/commit/dirty` 比对）⇒ 24 条全绿；同时 §3.7 的"归档判不同"正是它造成的。
- **复现**：`repro.py:795` 的元组改成空 ⇒ `24 passed`；另用无 `.git` 的副本核对 ⇒ 退 1。
- **期望**：① 一条"改提交号 ⇒ 判什么"的判据；② 缺失 `code.commit` 应当判 **3**（不可比）而不是 1。
- **影响**：交付形态（源码包/安装包）直接把"可复现"判成"数据不一致"。

### D4【高】C1 的五行抬头没有落到八条结果命令

- **现象**：`mm-stats` / `mm-query` 的输出里没有 `状态标记` / `状态指纹` / `方法指纹`；全仓只有 `mm-repro --stamp` 印。
- **复现**：`mm-stats --store _scratch\bge\mm …` 首行是「库路径：」；`grep 状态标记 src/sentidb/**/*.py` 只命中 `repro.py`。
- **期望**：一处 `_provenance()` + 八条命令接上（plan T-3）；`mm-query --json` 的 `provenance` 键序 `store/code/method/result`。
- **影响**：spec §0 的核心主张"成本落在**每一次产出**"没有成立。研究员跑完一条查询，手上没有任何能贴进论文的抬头；
  只有额外记得去跑 `mm-repro --stamp` 的人才有。

### D5【高】C9：导出的 CSV 没有抬头

- **现象**：`answer-….csv` 首行是 `kind,src_id,...`；`mmcmd/exports.py` 里 0 处「状态标记」。
- **复现**：§3.1。
- **期望**：CSV 头三行 `#`（tag / digest+算法+字节数 / method），正文列名不动。
- **影响**：真正会被转发的那个文件（CSV）**自身没有任何出处**；转发一次就和库脱钩。

### D6【高】"换目录仍 0"需要一套没写下来的手续；session 按目录共享

- **现象**：同一份库换目录 ⇒ `--check` 退 3（session/store 不匹配）；补 `mm-account --init` + `mm-login` 才 0。
  且 `<app-db 目录>/.sentidb/<id>.session` 是按**目录**放的，同目录第二个 `app.db` 直接被上一条 session 挡住。
- **复现**：§3.4；`_scratch/review06/app2.db` 那次登录失败。
- **期望**：档案/抬头里印出"收件人第一次核对要先做这两步"；或 `--check` 在无 session 时给一个**专用**提示
  （现在混在"用法错误"里）。session 文件按 `app.db` 名区分。
- **影响**：C7 的机械保证（R4）在测试里靠 `env.login()` 绕过去了；真实交付的第一步就卡住。

### D7【高】"结果逐字相同"只证明"文件没被改"，编造的 CSV 也判 0

- **现象**：§3.8。两行不存在的 answer，盖章后核对 ⇒ 0，并印"结果逐字相同"。
- **期望**：结论句降级为"产出物与档案一致（未重跑）"，或者在 `method.argv` 里记可重放的命令行并**实际重跑**一次。
- **影响**：这句是会被复制进论文/邮件的。它现在比实际证明的强一档。

### D8【中】两份 manifest 撞名、分工、互不引用

- **现象**：`<stem>.manifest.json`（mm-export，`sentidb-export/1`）与 `<artifact>.manifest.json`（mm-repro，`sentidb.study/1`）
  同目录并存；前者有 `tool.command` 全文、无 digest；后者有 digest、无命令行。`--check` 只认后者。
- **期望**：一份档案两种视图，或 `--check` 至少把 export manifest 的 `tool.command` 抄进说明段。
- **影响**：收件人要判断"该信哪个"；而"怎么重跑"恰好只写在被忽略的那一份里。

### D9【中】`--embedding-side` 是纯标签，且 `--check` 会给它背书

- **现象**：§3.9。引擎不读；`cp` 无此旗子；R11 把"物理上不可能的覆盖"固化成正确行为。
- **期望**：`side_source == "explicit"` 时不计入"相同"（判 3），抬头写"声明，不是实测"。
- **影响**：方法那一半从"没记录"升级成"记录了并且被验证通过"——比空白更危险。

### D10【中】P21「可复现」格的两端都住在进程内存里

- **现象**：`_repro_result_html` 读 `app._p21_repro`（`time_ops.py:1951`）、"最近一次导出"读 `app._p21_export`（`:1834`）；
  重启 Web 进程后，磁盘上的 CSV + manifest 还在，页面却说"这次还没有可核对的产出物"。
- **期望**：像 spec 4.7 要求 P20 那样**扫磁盘上的档案**，而不是记在 `app` 上。
- **影响**：这正是 06 §4.7 批评 P20「本实例内有效，重启即丢」的同一种形状，换了个页面又长了一遍。

### D11【中】`mm-info` 对老库不提示"模型身份没记"

- **现象**：真库 `mm-info` 的「向量模型：」一行只有 `BgeEmbedding`；plan M2 / spec 4.3 要求 `BgeEmbedding（未记录模型身份）`。
- **影响**：研究员看到类名会以为"模型已知"，直到写档案才发现 `model/dim/normalize/query_instruction/query_side` 五格是空的。

### D12【低】口径与命名的不一致（文档级，但会误导复核）

- 计划 §0 / spec §4.1/§4.4 的 `1e00fd6d…`、`3,086,664` 用实现算不出来（§1.1）；
- `state_digest.py:178-180` 声称与 `probe3.py::bytes_digest` "逐字相同"——探针没有 NUL/长度、也没有 `schema.json`；
- 同一个东西四个名字：spec/D-94 叫 `state_digest`、D-94 正文叫 `content_digest`、函数 `content_digest()`、
  常量 `CONTENT_DIGEST_ALGO`、档案键 `state_digest`、抬头文案「状态指纹」。
- **影响**：复核的人第一件事就是拿计划里的数去对，然后得出"实现错了"的结论。

---

## 5 交给合作者能不能复现：**部分**

**能的部分（真做到了）**

- "这份结果对应**哪批字节**"——`state_digest` 跨路径不变、一字节即变、缺文件即 4，且算法串/字节数随读数走；
- "不一样时先看状态"——实测退 1 且首行是状态，下面两级记"未比"；
- "没证据不许说通过"——只有 tag 的档案退 3、老库带查询文本退 3（R3/R10）；
- 档案确实住在产物旁边、确实不进 `app.db`。

**不能的部分（缺什么）**

1. **产出物本身没有出处**（C9 未实现）：CSV 转发一次就脱钩；
2. **档案里没有可重放的命令行**：`argv` 是转述，`--at` 这类"哪一版"的参数不在里面；
3. **`--check` 不重跑**：它证明"你手上这份 CSV 就是我盖章的那份"，不证明"这 20 个数字算得对"；
4. **交付形态会误判**：无 `.git` 的归档退 1，而不是 3；
5. **换目录要先办两步手续**，而这一步没有写在任何交付物上；
6. **方法里的"哪一侧"是自述**，且会被核对器背书。

一句话：**它能回答"我们说的是不是同一批字节"，还不能回答"你是怎么算出这 20 行的"。**
对"论文附录里放一份 CSV + 一份 JSON"这个目标，第 2、3 条是硬伤。

---

## 6 下一步（3 条）

1. **先修判据，再谈别的**：R2 的夹具同时改库与产出物（让顺序成为唯一变量）；补 S1（键序相反的两份 `commit.json`）
   与 `code` 比对的两条判据，否则删掉 `code` 比对——现在它是"没有判据、却已经误判过一次"的代码。
2. **把"重放"补上**：`method.argv` 记完整可重放命令行（或直接引用 `mm-export` manifest 的 `tool.command`），
   并给 `--check` 一个 `--rerun`（默认不做）：重跑一次产出的 `result.digest` 与档案比，结论句才配写"结果逐字相同"。
   同时 C9 的三行 `#` 必须进 CSV——否则产物本身永远说不出话。
3. **给"不可比"扩两格**：`code.commit` 缺失（归档/安装包）与 `side_source == "explicit"` 都判 **3**，不判 1、也不计入"相同"；
   并把"换目录核对前要 `mm-account --init` + `mm-login`"写进 `--check` 的说明段与档案的 `store` 段。

---

## 附：还原与工作树证据

- 在审五份文件与 HEAD 逐字节相同（`git hash-object` vs `git rev-parse HEAD:<path>`）：
  `state_digest.py` / `mmcmd/repro.py` / `multimodel.py` / `relational/loader.py` / `webpages/time_ops.py`。
- 9 条变异全部在 `try/finally` 里逐字节还原，并校验 sha256（`_scratch/review06/mutate.py` 的输出里每条都带"还原=逐字节相同"）。
- 工作树在审查期间不是干净的：`src/sentidb/storage/segment_store.py` 里有一句
  `# MUTRF01 反向 canary：这一行什么都不改`（来自 `scripts/mutation_critical_fixes.py:189`，mtime 14:28:57，
  不是本次审查动的）。审查早期 `git status` 还报过 `cli.py` / `migrate.py` / `aggregate.py`，
  那些是 `core.autocrlf=true` 造成的行尾假差异（`git diff --ignore-cr-at-eol` 后为空）。
  **所以本文不用 `git status` 判断"干净"，用对象哈希。**
