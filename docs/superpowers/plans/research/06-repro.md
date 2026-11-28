# 06 计划：可复现与产出物（spec 见 `docs/superpowers/specs/research/06-repro.md`）

> 前置：先读 spec。本篇每个判据都指向 spec 的某一节；**没有一条判据只靠"看起来对"**。
> 本轮**不写实现代码**（`00-brief.md` §5 第 7 条）：本文件只给 Task 分解、判据、锚点方向与落点。
> 探针（**不进提交**：`.gitignore:12` 忽略 `_*/`；路径留在这里为了能照着重跑）：
> `_scratch/repro06/probe.py`（库身份/提交时间/编码侧）、
> `_scratch/repro06/probe3.py`（一字节改动 vs 体检）、`_scratch/repro06/appdb_probe.py`（`audit` 行数）、
> `_scratch/repro06/count_subs.py`（`六处清单` 里的三个数）。

---

## 0 口径与前置读数（实现的人先跑一遍这几条，否则后面的数对不上）

```
环境   python = C:\Users\23916\AppData\Local\Programs\Python\Python311\python.exe
       HF_HUB_OFFLINE=1（语义向量；不设会联网卡死，D-87）
真库   --store _scratch\bge\mm --app-db _scratch\bge\app.db（admin / demo1234）
```

| 读数 | 值 | 来源 |
|---|---|---|
| 子命令总数 / `mm-*` 数 / 无 `--embedding` 的数 | **48 / 31 / 38** | `_scratch/repro06/count_subs.py`（从注册表算，不手抄） |
| 模块 docstring 的中文计数 | **四十八个子命令** | `cli.py:3` |
| 网页覆盖 C1 的分母 | **30**（31 个 `mm-*` 里 1 个豁免 = `mm-import`） | `tests/test_web_coverage.py:71` 的 `_EXEMPT` + `frontend/08` 豁免表 |
| `store_id`（源库 / 两份副本） | `35925e8f8a17` / `b9c791b9ce11` / `de1f9368cfe4` | `mm-info`、`mm-snapshot` 的输出 |
| `head` / `next_seq` / `vector_dim` | **2 / 3 / 512** | `commit.json` |
| `committed_at(1)` / `(2)` | `1794102396` / `1794102399`（`+08:00` 的 09:46:36 / 09:46:39） | `mm-stats --commits` |
| 版本记录 1756 条，**全部** seq 1 | seq 2 写了 0 条 | `version_records()` |
| `state_digest`（内容级，真库） | `1e00fd6d…`，`bytes_hashed = 3,086,664` | `_scratch/review/probe3.py` |
| 一字节改动后的 `state_digest` | `ad1eb544…`（变了）；`state_tag` **不变** | `_scratch/review/probe3.py` |
| 快照体检 | 1756 处缺口（全 `index:*`）、退 4；源库 0 处、退 0 | `mm-verify` 两侧 |
| 两条查询编码的余弦 / top-10 差异 | **0.8819** / **3 条不同**（第 1 名 0.4728 vs 0.4230） | `_scratch/probe.py` |
| `audit` 行数（真库） | **0** | `_scratch/repro06/appdb_probe.py` |

⚠️ 真库被一个 Web 进程（实测 pid 28708）长持目录锁 ⇒ **`mm-relational` 这类正常开库的命令会退 2**；`mm-info` / `mm-verify` / `mm-stats` 走 report 分支不受影响。判据一律用**夹具库**，真库只用来核读数（spec §0 的 J1/J2 两条各跑一次）。

---

## 1 Task 总表

| # | Task | 一句话 | 依赖 | 改动面 |
|---|---|---|---|---|
| ① | **T-0** | spec + plan 落盘提交（**先于代码**） | — | 两个 md |
| ② | **T-1** | 引擎两个只读口：`state_tag()` / `state_digest()`（**不改任何文件格式**） | T-0 | `src/sentidb/multimodel.py` |
| ③ | **T-2** | 模型身份进 `schema.json`（新键）；`_query_vector` 读声明；`--embedding-side` | T-0 | `src/sentidb/multimodel.py` / `relational/loader.py` / `src/sentidb/cli.py` |
| ④ | **T-3** | 抬头 plumbing（一处实现 + 8 条命令接上）+ 三条命令补 `--json` | T-1、T-2 | `src/sentidb/cli.py` |
| ⑤ | **T-4** | `mm-repro --stamp/--check`（三档 + 第一处不同） | T-3 | `src/sentidb/cli.py`（+ 六处清单） |
| ⑥ | **T-5** | 快照档案 `SNAPSHOT.json` 的 `provenance` 段 + 快照列表 + `mm-verify` 的 report 说法 | T-1 | `src/sentidb/multimodel.py` / `mmcmd/verify.py` / `webpages/time_ops.py` |
| ⑦ | **T-6** | 收口：D- 登记 + 变异脚本 + 全量 + 六处清单对账 + 网页覆盖 | T-1…T-5 | 全仓 |

---

## Task T-0：spec 与 plan 落盘

**Files:** `docs/superpowers/specs/research/06-repro.md`（新）、`docs/superpowers/plans/research/06-repro.md`（新）

**步骤**
1. 两文件各 `git add`，**一次**提交：`docs(spec+plan): 研究工作面 06 可复现与产出物`。
2. 提交前自查：spec 与 plan 的**每个数字**都能在 §0 的表里找到出处；没有一句话是"应该会/一般来说"。

**判据**：无（这是文档 Task）。**但**有一条硬要求：T-1 的判据 S2 必须能引用 spec §2 E5 的夹具形状，写不出夹具的判据不许进 T-1。

---

## Task T-1：引擎两个只读口

**Files:** `src/sentidb/multimodel.py`（新方法，放在 `committed_at()` 之后、"HISTORY OF"之前，与 `commit.json` 的读口相邻）

**步骤**
1. `self._committed`（`multimodel.py:1521` 载入）上已经有 `lengths` 字段（第 7410 行）；**不新增缓存**，直接读它。
2. `state_tag()`：`canonical_json`（`sort_keys=True, separators=(",", ":")`, `ensure_ascii=False`）→ `sha256[:16]`。返回 `(tag, body)` 还是只返回 `str`？**只返回 `str`**，另给 `state_tag_body()` 供 `--json` 与判据用（一处算、两处读）。
3. `state_digest()`：按 `sorted(set(lengths) | {"schema.json"})` 逐个读 `[0:len]` 求 `sha256`，返回 `(digest, bytes_hashed)`；缺文件 ⇒ `Corrupt`（**不是** 0 字节，spec C3）；文件比 `len` 长 ⇒ 只读前缀。
4. **不许**改 `commit.json` 的格式（B1 已裁定：历史 `lengths` 没有载体，那是格式变更）。这一条是 T-1 的红线：动 `commit_format` 就整条回退。

**判据**（`tests/test_state_identity.py`）

| ID | 断言 | 改坏哪一行会红 | 死法 | 为什么不是恒真 |
|---|---|---|---|---|
| **S1** | 两份同内容副本（不同路径）的 `state_tag` 逐字相等 | `sorted` 去掉（键序不同的两份 `commit.json` 给出不同 tag） | 语义杀 | 夹具是**手工写出**的两份 `commit.json`（键序相反、内容相同）——不是从同一个 dict 复制 |
| **S2** | E5 夹具（1 字节 `Q`→`R`，行数/长度/JSON 全不变）：`state_digest` **不等** 且 `state_tag` **相等** | ① digest 退化成"长度级"（改 `sha256(bytes)` 为 `sha256(len)`）⇒ digest 相等 ⇒ 红；② 反过来把 tag 算成内容级 ⇒ tag 不等 ⇒ 红 | 语义杀 | 两半都要对才绿：只断"变了"对一个把 tag 当 digest 的实现恒真 |
| **S3** | 带 `idx-*.btree` 的库 vs 删掉它们的副本：`state_digest` 相等 | 把 `idx-*` 也纳入（快照永远判"不同"） | 语义杀 | 快照夹具（`snapshot()` 显式不拷 idx）与源库比 |
| **S4** | 在 `.rows` 尾部追加 4 KB 未提交字节：`state_digest` 不变 | 读整份文件（`read_bytes()`）而不是 `[:len]` | 语义杀 | 追加的字节在 `lengths` 之外，正确实现的读数**一个数都不变**，错误实现必变 |
| **S5** | 只在副本上改 `schema.json` 的 `indexed.answer` 一项：`state_digest` 变 | 摘要不带 `schema.json` | 语义杀 | 字节其它部分全同 ⇒ 只有一个变量 |
| **S6** | 删掉 `answer.rows`（`lengths` 里 > 0）：`Corrupt` | 改成"按 0 字节算"或"跳过" | **崩杀** | 断言 `pytest.raises(Corrupt)`；错误实现不抛 |
| **S7** | `bytes_hashed == sum(lengths.values()) + len(schema.json)` | 漏加 `schema.json` 或重复计入 | 语义杀 | 用**小夹具**（3 个 kind、两条向量）手算，不用真库 |

**变异锚点方向**：MR01（`sorted` → 原序，S1 红）、MR02（`sha256(bytes)` → `sha256(len)`，S2 红）、MR03（`[:len]` → 全文，S4 红）、MR04（漏 `schema.json`，S5/S7 红）、MR05（缺文件 ⇒ 0 字节，S6 红）。

**六处清单**：不新增命令 ⇒ 一个数都不动（48 / 31 / 38 不变）。**这是刻意的**：T-1 完全不碰接口契约，只加两个只读方法。

**网页落点**：无（`mm-stats` 接上它是 T-3 的事）。

---

## Task T-2：模型身份进 `schema.json`

**Files:** `src/sentidb/multimodel.py`（`create()` 的写入点 1638–1655；`_query_vector` 5994–6034）、`src/sentidb/relational/loader.py`（`create_multimodel_store` 的模型选择 471–476 一带）、`src/sentidb/cli.py`（`--embedding-side` 与 `mm-info` 的降级文案）

**步骤**
1. `create()` 写 `schema.json` 时，`embedding` 段从 `{"name": ...}` 扩成 spec 4.3 的六键。**`name` 一个字节不改**（它是 `__init__` 那道闸的比对对象，`multimodel.py:1514`）。
2. 新增只读属性（`embedding_identity`？命名与既有 `embedding_recorded` / `vector_space_dim` 同族），返回 `dict | None`：`None` = 老库（没有这一段）。**不改 `embedding_recorded` 的语义**（它是类名，被 `mm-info` 与 6 处判据钉着）。
3. `_query_vector`：`side` 从 `self` 的声明读（`embedding_identity.query_side`），**没有声明就按 `document` 并标记 `source="implementation-default"`**（不许静默）。`side == "query"` 时走 `embed_queries(model, texts)`（`embedding/base.py:30`——那一处已经有"模型没实现就回退"的口径，复用，不另写）。
4. `src/sentidb/cli.py` 加 `--embedding-side {document,query}`（默认 `None` = 用库的声明）。挂在哪几条？**`mm-query` / `mm-hybrid` / `mm-explain`** 三条有 `SIMILAR` 的命令；`mm-vector` 不挂（它不吃文本）。
5. `mm-info` 的 `向量模型：` 一行加降级说明：老库已记类名但没记模型 ⇒ `BgeEmbedding（未记录模型身份）`；连类名都没有 ⇒ 沿用 `未记录（老库）`。**行数不变**（仍 13 行），只改一行内的文案 ⇒ 不破 `tests/test_cli.py` 的 MI-1"与属性逐字相等"（它比的是属性，不是这行文案；实现时**先跑 MI-1 再改格式**）。

**判据**（`tests/test_embedding_identity.py`）

| ID | 断言 | 改坏哪一行会红 | 死法 | 为什么不是恒真 |
|---|---|---|---|---|
| **M1** | `create(embedding=HashingEmbedding(dim=8))` ⇒ `schema.json` 的 `embedding` 五键齐（`name/model/dim/normalize/query_side`），`model == "hash"` | 少写任一键 | 语义杀 | 逐键断，不整段比字典 |
| **M2** | 手写一份只有 `{"name": "BgeEmbedding"}` 的 `schema.json` ⇒ `embedding_identity is None`，且 `mm-info` 那行含「未记录模型身份」 | 把缺键读成默认值（`None` 冒充 `"BAAI/…"`） | 语义杀 | 老库夹具 vs 新库夹具，**两边的字符串不同**；只断"有这行"会恒真 |
| **M3** | 桩模型：库声明 `document` ⇒ `embed` 调 1 次、`embed_query` 0 次；声明 `query` ⇒ 反之 | 把默认写死成代码常量（`embed` 或 `embed_query`） | 语义杀 | 两个方向各一条断言；一条方向对一个只调一次的实现恒真 |
| **M4** | `--embedding-side query` 覆盖库声明 ⇒ 抬头第 4 行含「本次显式覆盖」 | 覆盖不打印 | 语义杀 | 覆盖值与被覆盖值不同（`document` vs `query`），不会两边一样 |
| **M5** | 既有闸门仍在：`BgeEmbedding` 库 + `HashingEmbedding` 打开 ⇒ `ValueError`（措辞含"不在同一个空间"） | 改 `schema.json` 段落时把这句丢了 | **崩杀** | `pytest.raises(ValueError)`；错误实现不抛（这条是回归，锚点钉在**执行**的 `__init__` 上，不是 docstring） |

**变异锚点**：MM01（`normalize` 写死 `True` 而不读模型属性）、MM02（`query_side` 不读声明）、MM03（覆盖不打印）、MM04（`embedding_identity` 缺键时填默认值）、MM05（`_query_vector` 改成 `embed_query` 而声明不跟着变——M3 在 `document` 方向红）。

**六处清单**：**不加命令**，但要改 `epilog` 吗？——`--embedding-side` 不是 `--embedding`，`without_embedding` 那 38 条**不变**；只改模块 docstring 的"参数表里有 `--embedding`"那一段的**下一句**（说明它现在还有一个 `side`）。⇒ 计数一个不动，`tests/test_cli.py` 的第 ④ 处判据不受影响。

**网页落点**：P21「模型与维度」那一格（`webpages/time_ops.py:1252` 的 `_model_cell`）——它读的是 `mm-info`/`mm-stats` 的 JSON，T-2 之后那格自然多一行「查询侧」。**不加新格**，只加一个子行；`_model_cell` 在 `code != 0` 时的那条降级路径不动。

---

## Task T-3：抬头 plumbing + 三条命令补 `--json`

**Files:** `src/sentidb/cli.py`（新函数 `_mm_provenance(args, store)` 一处 + 8 条 handler 的调用点 + 三条 `--json` 的 parser）

**步骤**
1. **一处实现**：`_mm_provenance(args, store, *, result=None)` 返回 `dict`（spec 4.4 的四个顶层键）+ 一个 `print` 辅助 `_print_provenance(dict)`（文本五行，spec C1）。**八条命令不许各写一份**——各写一份的话，"哪条命令少印了一行"这种漂移不会有任何东西报错（本仓 F17 推论③就是这个形状）。
2. 接上的八条：`mm-query` / `mm-hybrid` / `mm-relational` / `mm-graph` / `mm-vector` / `mm-events` / `mm-timeline` / `mm-stats`。顺序：**抬头在结果之前**。
   ⚠️ 第 4 行**就是**既有的 `# 库记录: embedding=` 那一行（**追加**维数与查询侧两格，前缀一字不改）：`tests/test_querylang.py:259` 断的是 `"库记录:"` 在输出里、`tests/test_web_query.py` 有六处夹具逐字喂这一行。**不许换名字、不许另起一行**（换了就是改既有契约，而这条契约本来要说的正是同一件事）。
3. `mm-query` / `mm-hybrid` / `mm-relational` 补 `--json`：输出 = `{"provenance": {...}, "rows": [...], "plan": {...}|null}`。**文本形态一个字不改**（`tests/test_cli.py` 里那几条 TextMatch 必须仍然绿）。`--json` 的行与文本的行**同源**：一个 `_rows_payload(rows)` 函数，两处调用（防"两套取数"）。
4. `score_digits` 提成一个模块常量（`src/sentidb/cli.py` 顶部，与 `EXIT_*` 同族），打印那两处 `f"{row['score']:.4f}"`（`2214` / `2285`）与 `provenance` 都读它。
5. **`store_id` 在抬头里印，但在 P17/P19/P20 上不渲染**（spec C10）——这条由网页层负责，CLI 照印（CLI 是管理员/研究者的工具，不是公开页）。

**判据**（`tests/test_provenance_stamp.py`）

| ID | 断言 | 改坏哪一行会红 | 死法 | 为什么不是恒真 |
|---|---|---|---|---|
| **H1** | 八条命令各跑一次，输出里 C1 的**五行字段名与顺序**逐字（数值用正则） | 少一条命令接上 / 少一行 | 语义杀 | 遍历八条，**按字段名钉顺序**（不是断"含 state_tag"——那样漏印一行照样绿） |
| **H2** | 第 3 行必须含「不证明内容」 | 把这句删掉、或把 `state_tag` 改叫"状态指纹" | 语义杀 | 这是一条**文案判据**，但它钉的是一句**不能省的话**（spec 4.1 的免责）；错误实现（用 tag 冒充指纹）几乎必然顺手删掉它 |
| **H3** | `--json` 的 `provenance` 可 `json.loads`，顶层键序 `store/code/method/result` | 键序乱 / 多一层嵌套 | 语义杀 | 键序来自 `sort_keys=False` 的有序字面量；改成 `sort_keys=True` 必红 |
| **H4** | `mm-query` 同一次查询：`--json` 的 `rows` 与文本的行 **`src_id` 序列逐条相同** | 两条路各自取数（`--json` 走另一条） | 语义杀 | 断言的是**序列相等**（不是行数相等——行数相等对"重排"恒真） |
| **H5** | 老库夹具：模型 / 查询侧 / 代码提交 三处 `未记录` **各自**带原因，且**不是** `null` | 合并成一句 / 写成 `null` | 语义杀 | 三处的 `commit_absent_reason` 字符串**互不相同** |
| **H6** | `score_digits == 4` **且** `f"{0.47281:.4f}" == "0.4728"` | 档案写 6 位而屏幕打 4 位 | 语义杀 | 两个方向都要对；只断常量值对一个"打印不用它"的实现恒真 |
| **H7** | 八条命令的抬手里 `method.command` 各自正确（不是同一个硬编码值） | 复制粘贴时忘改 | 语义杀 | 八个值互不相同 |

**变异锚点**：MH01（某条命令不调 `_mm_provenance`，H1 红）、MH02（`sort_keys=True`，H3 红）、MH03（`--json` 另写一份 `all_rows`，H4 红）、MH04（`score_digits` 写成 6，H6 红）、MH05（`method.command` 硬编码 `"mm-query"`，H7 红）。

**六处清单**：加 `--json` **不改命令数**（48 / 31 / 38 不动）；但 `epilog` 要补一句"这 8 条现在也印抬头"——这句话**不进任何判据**（避免为了文案改判据），只作为 T-6 对账时的目视项。

**网页落点**
- **P17 查询台**（`webpages/query.py`）：结果区上方加"这次结果的抬头"（C1 五行，但**库身份那一行渲染成「这个库 · 身份见运维页」**，spec C10）；结果下方加两个按钮：`[下载档案]`（调 `mm-repro --stamp`）/ `[核对这份档案]`（跳到 P21 的核对格）。
- **P21 运维**（`_scratch/review/snapshot-1016/time_ops.py` 的 `render_db_ops`）：新增一格「可复现」——`state_tag` / `state_digest` / 字节数 / 算法串，外加 `mm-repro --check` 的入口。这是**唯一**允许并排出现 `store_id` 与 `state_digest` 的地方。

---

## Task T-4：`mm-repro`（三档 + 第一处不同）

**Files:** `src/sentidb/cli.py`（handler + parser + **六处清单**）

**步骤**
1. `--stamp FILE` / `--check FILE` 互斥必选；都不给或都给 ⇒ 3。
2. `--stamp`：开库 → 算 `state_tag`/`state_digest` → 组装 4.4 的四段 → **目标存在 ⇒ 3，零字节不动** → 写（先 `.tmp` 再 `os.replace`，与 `mm-snapshot` 的写盘纪律同族）。
3. `--check`：读档案（不是 JSON / `schema` 不认识 ⇒ **5**）→ 开库（`recover="report"`，只读）→ **状态 → 方法 → 结果** 三级比（spec 4.5）→ 三档退出码。
4. `--check` 要能用**只有 `state_tag`** 的档案 ⇒ 结论 3（"只够判提交点形状"），**不许**退 0（spec C5）。
5. `store_id` 与路径**只进说明段**，不进判定（spec C7）。

**判据**（`tests/test_repro.py`）

| ID | 断言 | 改坏哪一行会红 | 死法 | 为什么不是恒真 |
|---|---|---|---|---|
| **R1** | 同库自比（stamp 后立刻 check）⇒ 0 | 任一级比错 | 语义杀 | 这是**正例**；只有它会把"永远退 1"的实现杀掉 |
| **R2** | 坏副本（1 字节）：退出 1，**文本首行**是状态那一级，`--json` 的 `first_mismatch == "state_digest"` | 先比结果再比状态（结果必然也不同 ⇒ 报"结果不同"） | 语义杀 | 夹具里**状态与结果都不同**——实现若顺序错，报的就是 `result`。只断"退 1"对一个顺序错的实现恒真（这正是 brief §5 形态③） |
| **R3** | 档案缺 `state_digest`（只有 tag）⇒ **3**，文案点名缺哪一格 | 判成 0（"tag 一样就算通过"） | 语义杀 | 与 R1 的夹具**同一份库**（tag 相同），只有档案少一格 ⇒ 正确实现必须给 3 而不是 0 |
| **R4** | 把库拷到**另一个路径**再 check ⇒ **0** | 把 `store_id` 纳入判定（⇒ 必退 1） | 语义杀 | 目录换了、内容没换（E1 的直接对着干）；这条是 spec C7 的唯一机械载体 |
| **R5** | 只改第 5 位小数 ⇒ 0；改第 4 位 ⇒ 1 | `result.digest` 用全精度算（第 5 位一变就红） | 语义杀 | **两条一起**断言：只断"改了就不同"对一个全精度实现恒真；只断"第 5 位不算"对一个"永远 0"的实现恒真 |
| **R6** | `schema: "sentidb.study/2"` ⇒ **5** | 不认识的版本当 1 号读 | 语义杀 | 夹具的正文是合法的 1 号体，只有版本号不同 ⇒ 只有"读版本"这一行能分辨 |
| **R7** | `--check` 只读：跑前后目录**逐文件字节**相同 | 顺手 `_recover`（缺省 `truncate` 会截孤儿尾巴） | 语义杀 | 夹具里**故意留一段孤儿尾巴**（`.rows` 后 4 KB）——正确实现不截、错误实现截；只比 `head` 对那个实现恒真 |
| **R8** | `--stamp` 目标已存在 ⇒ 3，且**零字节改动** | `open(..., "w")` 直接写 | **崩杀** | 断言"目标文件的 mtime/内容逐字节不变"+ 退 3；错误实现会先清空 |

**变异锚点**：MR06（比较顺序 `result→state`，R2 红）、MR07（`store_id` 进判定，R4 红）、MR08（缺 `state_digest` 判 0，R3 红）、MR09（`result.digest` 全精度，R5 前半红）、MR10（`--check` 用缺省 `recover`，R7 红）、MR11（`--stamp` 直接覆盖，R8 红）、MR12（`schema` 版本不校验，R6 红）。

**六处清单**（每条都必须**在同一个 Task 里**做完，否则 `test_the_subcommand_lists_agree_with_the_registry` 立刻红）：

| 处 | 改什么 | 从 → 到 |
|---|---|---|
| ① `add_parser` 注册表 | 新 `mm-repro` | 总 **48 → 49**、`mm-*` **31 → 32** |
| ② `set_defaults(handler=_cmd_mm_repro)` | 分派表 | 加一行 |
| ③ `main()` 的「可用：…」 | 手写清单 | 加 `mm-repro` |
| ④ 模块 docstring | 名字 + **中文计数** + 分档说明 | `四十八个子命令` → **`四十九个子命令`**；`mm-repro` 归到"只读"那一档 |
| ⑤ `epilog` 两段 | 无 `--embedding` 清单 + 「N 条 `mm-*`」的中文人数 | `without_embedding` **38 → 39**；`31 条` → **32 条** |
| ⑥ `tests/test_cli.py` | `names` 集合 + `without_embedding` 集合（两份**手写**清单） | 各加 `"mm-repro"`（38 → 39） |
| ⑦ `tests/test_web_coverage.py` | `mm-repro` 必须**在页面源码里出现字面量** | C1 分母 **30 → 31**；`_EXEMPT` **不动**（不豁免：它进 P21） |

> ①–⑥ 就是既有的"六处清单"（`tests/test_cli.py::test_the_subcommand_lists_agree_with_the_registry` 把 ①–⑤ 互相对齐，⑥ 是它自己那份手写清单）；⑦ 是另一条判据（网页覆盖），跟着一起改，不然 `test_web_coverage` 立刻红。

**网页落点**：P21 的「可复现」格（T-3 建的那一格）里加两个按钮：`[写一份档案]` / `[核对一份档案]`。**P20 不出现**（快照页不该出现 `mm-repro`——那里只有 `mm-snapshot`）。

---

## Task T-5：快照档案 + 快照列表 + `mm-verify` 的说法

**Files:** `src/sentidb/multimodel.py`（`_write_snapshot()` 2924+、`snapshot()` 2830 的收尾）、`src/sentidb/mmcmd/verify.py`（`_cmd_mm_verify` 的结论段 203–221）、`src/sentidb/webpages/time_ops.py`（`_snapshot_list_html` 1042 / `_snapshot_result_html` 1011 / `_snapshot_notes` 1052）

**步骤**
1. `_write_snapshot()` 写完数据文件之后、落 `commit.json` **之前**，写 `SNAPSHOT.json`（顺序不能反：`commit.json` 是"哪些字节算数"的唯一来源，spec `snapshot()` docstring 第 2849 行）。内容 = `{"opens_with": "report", "provenance": {...}}`，**`opens_with` 一字不改**（D-43）。
2. **两次写、一次校验**（顺序不能反）：先写 `SNAPSHOT.json`（`opens_with` + `provenance`，其中 `source.state_digest` 在**源库**上算），再落 `commit.json`（`snapshot()` docstring 第 2849 行：提交点必须最后落），**最后**在快照目录上以 `recover="report"` 重开一次、用快照自己的字节算一遍 digest 并与记下的源值比：不等 ⇒ `RuntimeError`（"快照不自洽"），并按"失败不留半成品"那条纪律**删掉目标目录**。⚠️ 这一步不能挪到 `commit.json` 之前——没有提交点就算不出摘要（`lengths` 还不存在），会得到一个恒假的"校验"。
3. `mm-verify`：在 `recover="report"` 的库上（判据：这个 store 是不是带 `SNAPSHOT.json`）多打 C8 那一句，并且**不再给**「`mm-rebuild` 重建索引」这条下一步；`gaps` 的读数一个数不改（退 4 不变）。
4. P20：`_snapshot_list_html` 改成扫 `<store 旁边的 snapshots/>*.json` 的 `provenance`（名字 / 源 head / digest 前 8 位 / 创建时间）；`_snapshot_result_html` 删掉"本实例内有效，重启即丢"，改成"档案在磁盘上"；`_snapshot_notes` 补一句 C8 的话。

**判据**（`tests/test_snapshot_provenance.py`）

| ID | 断言 | 改坏哪一行会红 | 死法 | 为什么不是恒真 |
|---|---|---|---|---|
| **P1** | 快照的 `provenance.source.state_digest` == 用**快照自己字节**算的 digest | 只抄源库的值、不在快照上复算（拷坏时两边仍相等） | 语义杀 | 夹具：在拷贝后**故意改一个字节**再重开复算 ⇒ 正确实现抛 `RuntimeError`，抄值的实现照样绿 |
| **P2** | `SNAPSHOT.json` 的顶层键**恰好**是 `{"opens_with", "provenance"}` | 顺手加第三个键 | 语义杀 | 断言的是**集合相等**，不是"含这两个键" |
| **P3** | 快照上 `mm-verify` 输出含 C8 那句、**不含**「`mm-rebuild` 重建索引」；退码仍是 4 | 删掉 C8 那句 / 保留那句做不到的下一步 | 语义杀 | "不含"这条对"两句话都印"的实现是红的；且断言的对象是**执行后的输出**，不是源码 |
| **P4** | 两个快照目录 ⇒ P20 列出两行，每行的 head 与 digest 前 8 位来自各自的 `provenance` | 列成一行 / 用当前 head 冒充 | 语义杀 | 两个快照分别在**不同 head** 上做（夹具造两次提交），两行数值必然不同 |
| **P5** | 空的 `snapshots/` ⇒ 「还没有快照」，**不是**「暂不显示 · 后端没有记录」 | 把"没有"写成"读不到" | 语义杀 | 这一条钉的是**区分**（`frontend/00` §0 第 2 条的反面）：两种状态的文案不同 |
| **P6** | 新进程里 P20 仍显示上一次的结果 | 仍用 `app._p20_result`（进程内存） | 语义杀 | 判据跑在**新进程**里；旧实现在新进程必然空 |

**变异锚点**：MP01（抄源库 digest 不复算，P1 红）、MP02（加第三个顶层键，P2 红）、MP03（保留 `mm-rebuild` 那句，P3 红）、MP04（列表用当前 head，P4 红）、MP05（没有快照 ⇒ 写「暂不显示」，P5 红）、MP06（仍用 `app._p20_result`，P6 红）。

**六处清单**：不加命令（计数不动）。但 `SNAPSHOT.json` 的格式**变了** ⇒ 这是一条**二级契约变更**，走 D- 登记（T-6 的 D 条目），并在 `docs/superpowers/specs/frontend/04-temporality.md` 的 P20 段就地标注"已被 D-xx 扩写"。

**网页落点**：P20（列表 / 结果卡 / 常驻说明三处，见上）。**P19 不动**——但它有一句话必须改（见 T-6 的"顺带订正"）。

---

## Task T-6：收口

**步骤**
1. **D- 登记**（至少五条，逐条写"为什么不是随手定的"）：
   - `state_tag` 与 `state_digest` 两级并存、**tag 不证明内容**；
   - `schema.json` 的 `embedding` 段扩六键（**老库不可回填**，D-73 之后的第二条"快照/建库不可逆"）；
   - `store_id` **退出**可复现判定（与 D-65"同路径换库不觉察"互补：那条说它挡不住换库，本条说它挡不住搬家）；
   - `SNAPSHOT.json` 增 `provenance`（**supersedes** D-43 的"只有 `opens_with`"这一半，`opens_with` 本身不动）；
   - 档案住产物旁边、**不进 `app.db`**（这是对 D-59 ⑧"读命令不写审计"的**尊重**而不是推翻：写审计是库的事，写抬头是产物的事）。
2. **顺带订正（一句话，但必须做）**：P19 的"那一刻的样子"当前的说法会让人以为 `read_at` 是时间旅行。改成："看的是**现在这批字节**里、那一刻可见的那些行——它不等于当时的库文件"（spec B1/B7）。落点是 `webpages/time_ops.py` 的 `_tab_asof` 说明行 + `frontend/04` 的 P19 段。
3. **变异脚本** `scripts/mutation_repro.py`：MR01–MR12 + 1 条反向 canary（必须红）。跑法沿用既有：`--check` 全部 51 个脚本（这一条会动到计数 ⇒ 52，**在同一个提交里**改）。
4. **全量**：`pytest` 四数写法（D-71）：`N collected / N passed / N skipped / N deselected（本机）`。
5. **干净副本**：`git archive` 到一个临时目录再跑一遍全量（防"工作区里有个没提交的夹具"）。
6. **六处清单对账**：48→49、31→32、38→39、`四十八`→`四十九`、C1 分母 30→31、豁免表 1 条不变。

**判据**：这一 Task 的判据是**对账**（不是新断言）：`test_the_subcommand_lists_agree_with_the_registry` 与 `tests/test_web_coverage.py` 必须绿；`--check` 覆盖 52 个脚本全绿、29 条锚点全绿、canary 必红。

---

## 2 变异锚点总表（`scripts/mutation_repro.py`）

| ID | 改哪一行 | 哪条判据红 | 死法 | 一句话 |
|---|---|---|---|---|
| MR01 | `state_tag` 的 `sorted` 去掉 | S1 | 语义杀 | 键序不同的两份 `commit.json` 必须同 tag |
| MR02 | `sha256(bytes)` → `sha256(len)` | S2 | 语义杀 | 长度级摘要看不见一字节改动（E5） |
| MR03 | `[:len]` → 读全文 | S4 | 语义杀 | 孤儿尾巴不许进摘要 |
| MR04 | 摘要漏 `schema.json` | S5 / S7 | 语义杀 | 声明也是状态 |
| MR05 | 缺文件 ⇒ 按 0 字节 | S6 | 崩杀 | 该 `Corrupt` 就 `Corrupt` |
| MM01 | `normalize` 写死 `True` | M1 | 语义杀 | 记的是模型属性，不是常量 |
| MM02 | `query_side` 不读声明 | M3 | 语义杀 | 默认值来自库 |
| MM03 | 覆盖不打印 | M4 | 语义杀 | 覆盖必须可见 |
| MM04 | `embedding_identity` 缺键填默认 | M2 | 语义杀 | `未记录` 不许变默认值 |
| MM05 | `_query_vector` 改走 `embed_query` 而声明不跟着变 | M3（`document` 方向） | 语义杀 | 声明与实际必须一起改 |
| MH01 | 某条命令不调 `_mm_provenance` | H1 | 语义杀 | 八条一条不许漏 |
| MH02 | `sort_keys=True` | H3 | 语义杀 | 键序是契约 |
| MH03 | `--json` 另写一份取数 | H4 | 语义杀 | 同一次查询 |
| MH04 | `score_digits` 写 6 | H6 | 语义杀 | 打印精度是口径 |
| MH05 | `method.command` 硬编码 `"mm-query"` | H7 | 语义杀 | 八条命令的指纹要各不相同 |
| MR06 | 比较顺序 `result→state` | R2 | 语义杀 | 先证明输入不同 |
| MR07 | `store_id` 进判定 | R4 | 语义杀 | 搬家不是变化 |
| MR08 | 缺 `state_digest` 判 0 | R3 | 语义杀 | 没证据 ≠ 通过 |
| MR09 | `result.digest` 全精度 | R5 前半 | 语义杀 | 口径写在纸上 |
| MR10 | `--check` 用缺省 `recover` | R7 | 语义杀 | 只读要真的是只读 |
| MR11 | `--stamp` 直接覆盖 | R8 | 崩杀 | 不许静默覆盖 |
| MR12 | `schema` 版本不校验 | R6 | 语义杀 | 不认识的格式退 5 |
| MP01–MP06 | 见 T-5 | P1–P6 | 语义杀 ×5 + 1 | 快照那一组 |
| **CANARY** | 把 `state_digest` 直接 `return state_tag` | S2 **必须红** | 语义杀 | 反向 canary：这条如果没有红，说明整组变异跑的是空气 |

> 总表 12（MR）+ 5（MM）+ 5（MH）+ 6（MP）+ 1 canary = **29 条**。脚本文件数 **51 → 52**（新脚本 1 个，内含 28 条锚点 + 1 条 canary）；这个数在 T-6 的**同一个提交**里改，不许留到下一轮。

---

## 3 反恒真自查（对照 `00-brief.md` §5 第 5 条）

| 形态 | 本篇怎么避开 |
|---|---|
| ① **恒抛** | 每条判据都有**正例**：S3（相等）、M3（两方向各一次）、R1（退 0）、R4（换路径仍 0）、R5（第 5 位不算）。没有一条只在"抛异常"上成立 |
| ② **双侧过滤后的 set 差集** | H1 按**字段名与顺序**断，不比"命中集合"；P4 断两行**数值互不相同**，不比"列表长度"；M5 断异常类型，不比"错误文案包含某个词" |
| ③ **断言取的值在正确/错误实现下相同** | 每张判据表都有"为什么不是恒真"一列，逐条说清**夹具里哪个变量是分开的**（S2 的 tag/digest 是两个量、R2 的 state/result 都不同但顺序决定报哪个、R5 的第 4/第 5 位是两件事） |
| ④ **锚点钉在不执行的代码上** | M5 钉 `__init__` 的闸（执行）；P3 钉**命令输出**（执行）而不是源码字符串；P6 钉**新进程**（执行）；MH02 钉 `json.dumps` 的实际参数效果（`json.loads` 之后的键序）而不是源码里的关键字 |

**另外两条本仓特有的坑**：
- **夹具不许只覆盖"干净库"**：D-84 要求正文多行、含 `--`、含空值。`test_state_identity.py` 的夹具正文必须同时含这三样（否则 S2 的"改一个字节"可能改在没被读到的位置）。
- **不许用真库当夹具**：真库有 3 MB 与一个长持锁的 Web 进程（§0）；判据里出现 `_scratch/bge/mm` 一律算错（它对被人挪走/重建都无抵抗力）。

---

## 4 网页落点总表

| 页 | 改什么 | 数据来源（同源纪律） | 不许出现 |
|---|---|---|---|
| **P17 查询台** | 结果区上方「这次结果的抬头」（5 行，库身份那行降级成"身份见运维页"）；下方 `[下载档案]` / `[核对这份档案]` | 抬头的 `provenance`（同一次 CLI 输出，不重算） | `store_id`、绝对路径、`mm-`/`--参数`（`frontend/00` §0 第 3 条） |
| **P19 时序** | `_tab_asof` 的说明行改成 spec B1/B7 的说法（"看的是现在这批字节里那一刻可见的行"） | 既有 `mm-version` 输出，不新增读数 | 同上 |
| **P20 快照** | ①列表读档案（真读数，替掉「暂不显示 · 后端没有记录」）②结果卡删掉"重启即丢" ③常驻说明补 C8 那句 | 快照目录里的 `SNAPSHOT.json`（**不是** `mm-snapshot` 的输出——那份只在创建那一刻存在） | 同上 |
| **P21 运维** | 新格「可复现」：`state_tag` / `state_digest` / 字节数 / 算法串 + `mm-repro` 两个入口 | `mm-stats --json` 的 `state` 段 | ——（唯一允许 `store_id` 与路径的页） |

**覆盖判据**：`tests/test_web_coverage.py` 要求 31 条 `mm-*` 里 30 条在页面源码里露面（1 条豁免 = `mm-import`）。`mm-repro` 进 P21 ⇒ 分母 **30 → 31**，豁免表**一条不动**。

---

## 5 完成标准（这一轮算结束的条件）

1. 六处清单的六个数字**同时**是对的：48→**49**、31→**32**、38→**39**、`四十八`→**`四十九`**、C1 分母 30→**31**、豁免 1 条不变。
2. `pytest` 四数报出来（D-71 的写法），且 `-m network` 之外 0 skipped。
3. `--check` 的脚本总数（52）与 `scripts/mutation_*.py` 的文件数一致；29 条锚点全绿、canary 必红。
4. 真库上跑一次 spec §10 的六条（每条留读数在完成报告里）：`state_digest` 三副本相同、`store_id` 三个不同（E1 的双向对照）、五行抬头、`mm-repro` 三档、快照的 `provenance.source.state_digest`、`mm-verify` 的 C8 那句。
5. **没有一条判据引用真库**（§3 的第二条坑）。
6. 干净 `git archive` 副本上全量绿。
