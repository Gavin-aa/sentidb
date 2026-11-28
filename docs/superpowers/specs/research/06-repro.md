# 06 可复现与产出物 —— 把「这个数是在哪儿算的」写成一句别人能核对的话

> 领地：可复现与产出物。服务对象见 `00-brief.md` §1：网络认知工程的研究者。
> 本篇**不写实现代码**，只给设计、契约、边界与反例；全部读数来自真库实测（`_scratch/bge/mm` + `_scratch/bge/app.db`，admin / demo1234，2026-11-08）。
> 越界部分是刻意的：状态身份与模型身份只在引擎/装载器那一层才拿得到（§8），只加 CLI 做不出来。

---

## 0 一句话

**研究者交付的不是库，是断言。** 所以「可复现」的成本必须落在**每一次产出**上，不是交付那一刻；而今天这个库连"这份结果对应哪个状态"都说不出来。

三句判据（本篇按它们验收）：

- **J1** 拿到一张表/一份 CSV，能在一分钟内说出它对应**哪一份库的哪个状态**（不是"哪个目录"，是"哪批字节"）；
- **J2** 别人拿着这份数据 + 那句抬头，重跑能得到**逐字相同**的输出；不一样时，能自动指出**第一处不同在哪一层**；
- **J3** 证据不足时，结论必须是「**不可比**」，不能是「通过」。这条不是洁癖：`VerifyReport` 的 `ok` 与 `fully_verified` 分开说，就是同一个教训（`mmcmd/verify.py` 模块 docstring 第 18–20 行）。

---

## 1 先把「可复现」拆成三档（口径要站得住）

| 档 | 名字 | 要求 | 谁来判定 | 今天 |
|---|---|---|---|---|
| **R1** | 可核对（identifiable） | 结果能被贴上"状态 + 方法 + 工具版本"三个标签 | 人眼 | **不成立**（§2 E1/E2/E7/E8） |
| **R2** | 可重跑（re-runnable） | 同样的输入 ⇒ 同样的输出 | 运行者自己 | **部分成立**：同一库、同一命令、同一进程内逐字稳定（`lexsort` 的 `(-score, doc_id)` 契约，`storage/vector_index.py:111-112`），但**跨"同一个库的两种合法构造"就会变**（E6） |
| **R3** | 可判定（checkable） | 第三方能**自动**判断"我跑出来的和你的一样"，不一样时指出第一处 | 机器 | **完全没有**：没有任何命令能比对两份结果（E9） |

⚠️ 一条统计口径要先钉住：**「可复现」不是「可重复读取」**。同一个进程里连读两遍得到同一份答案，那是 R2 的下限，不能当证据——它连"换个人、换台机器"都还没跨过。学术上的 reproducible 至少要跨**人 + 机器 + 时间**。本篇只解决"跨人跨机器"的那一半（另一半是环境，见 B6）。

---

## 2 现状：十个实测（每条都给读数，不写"存在问题"）

> 全部命令的前缀省略：`python -m sentidb.cli`。两份 app.db 的路径不同，下面分别标出；
> 探针在 `_scratch/repro06/`（`_scratch/probe.py` / `_scratch/review/probe3.py` / `_scratch/repro06/appdb_probe.py`）——`.gitignore:12` 忽略 `_*/`，
> 所以它们**不进提交**，但路径写在这里是为了别人能照着重跑（本轮交付只有 spec 与 plan 两个文件）。

| # | 做了什么 | 读数 | 说明 |
|---|---|---|---|
| **E1** | 同一份库拷到三个位置，各算一次身份 | `35925e8f8a17`（`_scratch/bge/mm`）· `b9c791b9ce11`（`repro06/snap1`）· `de1f9368cfe4`（`probe/snap1`） | `store_id = sha256(绝对路径)[:12]`（`mm-login --help`、D-49）。**内容相同、身份三个** |
| **E2** | `version_records()` 按 seq 分桶 / `read_at(1)` vs `read_at(2)` | 1756 条版本记录**全部**落在 seq 1；`read_at(1).all_keys()` 与 `read_at(2).all_keys()` **逐字相同**（1756 / 1756） | 真库 `head=2`，而 seq 2 **一条版本记录都没写**（`commits.log` 32 B = 2×16 B，`versions.log` 29852 B = 1756×17 B）。**两个"状态"在内容上不可分** |
| **E3** | 把快照目录 + 源 `app.db` 一起拿去用 | `mm-info --store _scratch/probe/snap1 --app-db _scratch/bge/app.db` ⇒ **3**：「session 里是 35925e8f8a17、当前 --store 是 de1f9368cfe4」 | 交付物**不是一个目录**，是"目录 + 一套手续"：新建 app.db ⇒ `mm-account --init` ⇒ `mm-login --store <新路径>`。实测走完这套手续才读得出 E4 |
| **E4** | 在快照上跑体检 | 源库：`结构：一致` / `实体：验了 2907 条，0 处缺口` / 退 **0**；快照：`结构：一致` / `实体：验了 2907 条，1756 处缺口`（全部是 `index:*`）/ 退 **4**，并给出下一步「`mm-rebuild` 重建索引」 | 而 `mm-rebuild` 在快照上退 **1**：「以 recover='report' 打开的…report 模式**绝对禁写**」。⇒ **交出去的那一份，第一次体检就是红的，而且它给的那一步做不到**。D-73 已把"任何带索引的库，快照的 `verify().ok` 必然为假"写成设计，但**命令没有把这句话说出来** |
| **E5** | 把快照复制一份，在 `answer.rows` 里改**一个字节**（`Q`→`R`，偏移 236；行数、文件长度、JSON 合法性、UTF-8 全不变），两份各跑一次体检 | 好：`ok=False checked=2907 gaps=1756 structural=0`；坏：**逐字相同** `ok=False checked=2907 gaps=1756 structural=0` | `verify()` 证明的是"派生结构与行段对得上"，**不是**"内容还是原来那份"。两份内容不同的库，体检读数**一个数都不差** |
| **E6** | 同一库、同一 `k`、同一段文本，只换查询向量的编码侧 | 两侧向量余弦 **0.8819**；top-10 第 1 名 **0.4728 vs 0.4230**；10 条里 **3 条不同**（第 8/9/10 位互换）；`hybrid(text=…)` 的 top-10 与**文档侧**逐条相同（`same=True`） | `multimodel.py:6024` 用的是 `model.embed([text])`（**文档侧**）；`BgeEmbedding` 的模块 docstring 第 6–9 行写的是"查询侧必须加指令前缀、不加检索质量明显下降"；而多模型这条线上 `embed_query` / `embed_queries` **0 调用**（全仓只有 `db.py:2830` 的 doc 库那条线用 `embed_queries`，走的是另一条取数路径）。`schema.json` 只记类名 `BgeEmbedding`，`model_name` 与 `query_instruction` 都是构造器参数 |
| **E7** | 找"哪一版代码算的" | `src/sentidb/__init__.py:3` → `__version__ = "0.1.0"`（**手写静态串**，与 git 无关）；全仓无 build/git 戳 | 同一个 `0.1.0` 可以对应任意一次提交。`mm-info` 的 13 行读数里也没有它 |
| **E8** | "我是怎么算的"有没有载体 | `audit` 表 **0 行**（真库整个建库过程没有任何审计）；读命令按 D-59 ⑧ **不写**审计 | 真库的两个提交**无法归因**：谁、用什么命令、算了哪一节都不存在。审计里能对上提交号的只有"写"与"管理"两类 |
| **E9** | 产出物的机器可读形态 | 31 条 `mm-*` 里 **12 条**有 `--json`；`mm-query` / `mm-hybrid` / `mm-relational` / `mm-graph` / `mm-info` / `mm-audit` / `mm-vector` **一条都没有** | 分数只打到 **4 位小数**（`cli.py:2214`）。P17/P13 的 CSV 导出（`frontend/03` §6.2、`frontend/05` §7）**没有抬头**：导出的表里没有一个字说明它是从哪个状态算的 |
| **E10** | 提交时间 | `committed_at(1)=1794102396`、`(2)=1794102399` → `2026-11-08T09:46:36+08:00` / `09:46:39+08:00`；`committed_at(0)` 与 `(3)` 都是 `None` | 秒级、**写者墙钟**（`multimodel.py:4370` 的口径：原样取自 `commits.log`）。同一秒内的两笔排不出先后；跨机器时钟不可比。"什么时候算的"只有秒级，且不是可验证事实 |

**这十条合起来说明一件事**：这个库的每一个读数都**属于库**，没有一个读数**属于结果**。所以"把研究交出去"今天只能交一份 README。

---

## 3 判断：缺的不是"更多读数"，是"每个读数属于谁"

现有读数已经不少（`mm-info` 13 行、`mm-stats` 一次打全、`verify()` 三块、`history_of` 逐版摘要）。它们全是**库的性质**：这个库有几个 kind、多少活行、有没有缺口。

缺的是**结果的性质**：这个数是在**哪批字节**上、用**哪一种算法口径**、由**哪一版代码**算出来的。三样都不存在，而三样都不是"再加一行 `mm-info`"能补的（§8）。

一条更硬的判断：**「库的身份」与「内容的状态」是两个不同的东西，今天被一个 `store_id` 顶替了。**
`store_id` 按路径算 ⇒ 换目录就换身份（E1），同路径换库不换身份（D-65 已登记）。它在**权限**那件事上是对的（app.db 只服务一个库，`workspace` / `request` 都按它过滤），在**可复现**这件事上是错的：可复现要的是"这批复用字节"，与它放在哪个盘上无关。

⇒ 本篇的做法不是替换 `store_id`，是**给它配一个同级的、按内容算的名字**（§4.1），并且规定**判定只用内容那个名字**（C7）。

---

## 4 设计

### 4.1 两级状态名（`state_tag` 与 `state_digest`）—— 一个便宜、一个硬

两级不是"以后再说"，是因为它们证明的事**不一样**，而混用会造出假证据（E5 就是长度级摘要在内容改动下**不变**的那个坑）。

**`state_tag`（提交点级，O(文件数)）**

```
state_tag = sha256( canonical_json({
    "format_version": <int>, "head": <int>, "next_seq": <int>,
    "vector_dim": <int|null>, "committed_rows": {kind: n, …},
    "lengths": {name: n, …},                       # commit.json 里那一份，键排序
}) )[:16]
```

- 成本：一次 `commit.json` 读 + 一次排序。真库实测 < 1 ms。
- 证明：**"两份库的提交点是同一个形状"**（同一批文件、同样的长度表、同一个 head）。
- **不证明**：内容相同（E5：改一字节，`lengths` 与这份摘要**逐字不变**）。这句话必须印在那个读数旁边（C1 第 3 行），否则这个标签迟早被当成指纹用。

**`state_digest`（内容级，O(已提交字节)）**

```
state_digest = sha256( for name in sorted(lengths 的键 ∪ {"schema.json"}):
                          name NUL len NUL sha256(bytes[0:len]) )
```

- 覆盖面：`commit.json` 里 `lengths` 的每一个键（真库 12 个：6 个 `.rows`、`vectors.ids` / `vectors.seg`、`nodes.map`、`follow.edges`、`versions.log` / `versions-by-key.tsv`、`commits.log`）**加 `schema.json`**。
  - `.del` 也在 `lengths` 里（`multimodel.py:2655` / `2679` 的 O(1) 形状门就靠它），所以墓碑状态进摘要——真库没有删除，键才不出现。
  - **不进**：`idx-*.btree`（派生，`_index_if_present` 允许没有）、CSR `.out` / `.in`（派生，可由 `.edges` 重建）、`SNAPSHOT.json`（它是"怎么打开"的标记，不是数据）。
- 为什么把 `schema.json` 并进来：它记着**列集**与**二级索引声明**，而后者会改变 `verify()` 的结构口径与查询计划（`mmcmd/explain.py` 的计划读数）。两份"字节相同、声明不同"的库不是同一个状态。它建库后就冻结（`loader.py:471-476`：`create()` 是唯一合法写入时机）⇒ 并进来没有"摘要随运行时变"的风险。
- 成本：一次顺序读 `Σlen`。真库 **3,086,664 字节**，实测单次 < 1 s（`_scratch/review/probe3.py` 一轮里读了两遍还做了两份 `verify()`）。
- 实测：三份同内容副本的字节级摘要都是 `1e00fd6d…`（与 E1 的三个 `store_id` 形成对照）；E5 那种一字节改动 ⇒ `ad1eb544…`，**变了**。
- 证明：**两份库的已提交字节逐字节相同**。
- 不证明：结果相同（那要 `method_digest`）。
- 一条容易被读大的地方：把 `schema.json` 并进摘要，只能证明**两份库的声明逐字节相同**，不能证明"库里的向量真是这个模型算的"——今天**没有任何读数**能查这一条（`verify()` 只查"有没有向量投影"，不查"向量是谁算的"）。E6 就是"声明没变、实际换了编码侧"的现场。⇒ 摘要管"声明"，抬头管"实测用的哪一侧"（4.2 第 2 条），两件事分开写，不许互相冒充。

⚠️ 两条必须写进契约（C3）的口径：
1. **`state_digest` 不含派生索引** ⇒ 一份快照（不拷 `idx-*.btree`）与源库**同指纹**。这是对的：派生索引丢了不影响答案（`snapshot()` docstring 第 2846 行）。代价：`state_digest` 相同**不**蕴含"两边体检读数相同"——快照必然报 `index:*` 缺口（E4）。
2. **`schema.json` 的路径按名字进摘要**（`schema.json` 这个字符串本身进哈希），所以"没有 schema.json 的目录"不是库，不进这个话题。

### 4.2 `method_digest` —— 算法口径的唯一名字

```
method_digest = sha256( canonical_json({
  "command": "mm-query" | "mm-hybrid" | …,
  "statement": "<规范化后的语句原文，空白折叠>",       # mm-query 已有这一行（cli.py:2273）
  "argv": {参数名: 值, …},                          # 只放**影响答案**的参数
  "embedding": {"recorded": "BgeEmbedding", "model": "…|未记录",
                "dim": 512, "side": "document|query|unrecorded"},
  "code": {"version": "0.1.0", "commit": "<sha>|null", "dirty": true|false},
  "print": {"score_digits": 4}                       # 打印精度也是口径
}) )[:16]
```

三处判断值得单独说明：

1. **`print.score_digits` 是口径的一部分**。`cli.py:2214` 打 4 位小数 ⇒ `0.47281` 与 `0.47284` 在产出物里是同一个数。两个"看起来一样"的表可能在第六位不同。把打印精度写进方法指纹，等于说："我们比对的是**打印出来的那个数**，这是可协商的显式约定，不是隐藏的容差。"（B4 给出了为什么不用 float64 全精度：跨 BLAS 末几位没有保证。）
2. **`embedding.side` 今天只能填 `unrecorded`**（E6）。这不是设计缺陷，是**最有用的一条读数**：它让"这条结果的查询向量走的是文档侧"这件事出现在**每一条结果**上，而不是只出现在读过 `src/sentidb/embedding/bge.py` 的人的脑子里。等哪天实现修对了，这一格自然变成 `query`。
3. **`code.commit` 允许是 `null`，但必须给理由**（`commit_absent_reason`，例如"工作区没有 `.git`"）。`null` 与"没记"是两件事——本仓在 `mm-info` 的 `向量模型：未记录（老库）` 上已经立过这条规矩（`cli.py:2790`）。

### 4.3 模型身份：`schema.json` 的 `embedding` 段要记**模型**，不是记**类名**

今天（真库实测，1841 字节的 `schema.json`）：

```json
"embedding": {"name": "BgeEmbedding"}
```

类名不是模型身份。`BgeEmbedding.__init__` 有两个参数（`model_name="BAAI/bge-small-zh-v1.5"`、`query_instruction=<中文前缀>`，`bge.py:21-22`），两个都能改，而记录一个字都不变。`create()` 在 `multimodel.py:1650-1653` 只写 `{"name": self.embedding_recorded}`，`embedding_recorded` 取的是 `type(embedding).__name__`。

改成（新增键，`name` 保持不动——它是既有闸门 `multimodel.py:1514` 的比对对象）：

```json
"embedding": {
  "name": "BgeEmbedding",                          // 既有键，一个字节不改
  "model": "BAAI/bge-small-zh-v1.5",               // 新：权重身份
  "dim": 512,                                      // 新：构造时就确定的维数
  "normalize": true,                               // 新：`bge.py:54` 的 normalize_embeddings
  "query_instruction": "为这个句子生成表示以用于检索相关文章：",   // 新：null = 没开
  "query_side": "document"                         // 新：**声明**的查询侧；实测实现就是 document
}
```

- **老库不可回填**：`create()` 之后 `schema.json` 没有第二个合法写入时机（`loader.py:471-476`）。所以老库的 `model` / `normalize` / `query_instruction` / `query_side` 四格读成 **`未记录`**（`mm-info` 那一行显示 `BgeEmbedding（未记录模型身份）`，与今天连类名都没有时的 `未记录（老库）` 分开写）；`mm-repro` 把"模型未记录"判**3（不可比）**，不判"相同"。
- `query_side` 的取舍写在明处：它是**行为**不是**身份**，理论上该由命令层决定。把它写进 `schema.json` 的代价是"建库口径"与"查询口径"混在一处；收益是它终于**有地方记**。契约 C6 允许命令层用 `--embedding-side` 显式覆盖，覆盖时抬头必须印出覆盖值（不许静默用默认）。
- 一条**不需要新字段**的旁证：`commit.json` 里的 `vector_dim` 已经能挡住"换了个维数不同的模型"（`_query_vector` 的维数闸，`multimodel.py:6025`）。它挡不住的是**同维不同模型**与**同模型不同前缀**——正是 E6 那一格。

### 4.4 档案（manifest）：交付物的一部分，**不进库**

一个 JSON 文件，与产物同目录同名（`<artifact>.manifest.json`）：

```json
{"schema": "sentidb.study/1",
 "created_at": "2026-11-08T10:12:33+08:00",
 "store": {"store_id": "35925e8f8a17",
           "store_id_basis": "sha256(绝对路径)[:12]（只用于说明是另一份副本，不参与判定）",
           "head": 2, "next_seq": 3, "committed_at": 1794102399,
           "state_tag": "…16 位…", "state_tag_algo": "sha256/commit/1",
           "state_digest": "…16 位…", "state_digest_algo": "sha256/bytes+schema/1",
           "bytes_hashed": 3086664, "vector_dim": 512, "embedding": {…4.3…},
           "kinds": {"user": 1139, "question": 84, "answer": 84,
                     "article": 178, "pin": 271, "comment": 0}},
 "code": {"version": "0.1.0", "commit": null, "commit_absent_reason": "工作区没有 .git",
          "dirty": true},
 "method": {"command": "mm-query",
            "statement": "FIND answer FOLLOWING \"…\" SIMILAR \"…\" TOP 10",
            "argv": {"k": 10, "order": "auto", "workspace": "main", "min_voteup": 0},
            "method_digest": "…16 位…"},
 "result": {"n_rows": 10, "columns": ["score", "src_id", "body_text"],
            "score_digits": 4,
            "digest": "sha256 over rows, 每行 '\\t' 连接、'\\n' 分行、UTF-8",
            "sample": [[0.4728, "2080954828092616983", "…"], "…"]}}
```

**三条硬纪律**（本篇最重要的判断都在这里）：

1. **档案住产物旁边，不进 `app.db`。** 抬头必须跟着**交付物**走；写进库里的日志活在出题人的机器上，收件人没有它（E3 已经证明"收件人连库都打不开"）。这一条同时**绕开** D-59 ⑧ 的正面冲突：我们不写审计，我们写在产物上。⇒ **不需要**"读命令写审计"这个反转。
2. **抬头默认打印，没有开关。** 文本形态 5 行（C1），`--json` 形态一个 `provenance` 对象（C2）。理由见 §0：成本要落在每一次产出。给一个 `--no-stamp` 就等于给一个"以后再来补"的默认值，而补不了（B5）。
3. **拿不到的写 `未记录` + 原因，不写 `null`、不写猜测。** 沿用 P13/P21 的「暂不显示 · 后端没有记录」辞令（`frontend/00` §0 第 2 条），但**在档案里必须还能看见那一格存在**——`未记录` 不是"没有这一项"，是"这一项没有值"。

### 4.5 `mm-repro`：三档结论，不是一个布尔

```
mm-repro --stamp FILE  --store DIR [--app-db P] [--statement/--argv …]   # 写档案
mm-repro --check FILE  --store DIR [--app-db P]                          # 核对
```

`--stamp` 与 `--check` 互斥必选其一（都不给 ⇒ 3，都给了 ⇒ 3）。

| 结论 | 码 | 条件 | 文案必须说的事 |
|---|---|---|---|
| **相同** | 0 | `state_digest` 与 `method_digest` 都能比且都比中，`result.digest` 也比中 | 明写"已提交字节逐字节相同、结果逐字相同"；并列出**没有比**的东西（例如 `store_id` 与路径） |
| **不同** | 1 | 有可比项，且不一致 | 按 **状态 → 方法 → 结果** 的顺序报**第一处不同**，并给该级两边的读数（例如"你的 `state_digest=ad1eb544…`、档案里是 `1e00fd6d…`"）。**顺序不能反**：状态不同时结果不同是必然，先报结果会把人引到错的地方（判据 R2 / 变异 MR06） |
| **不可比** | 3 | 缺读数：模型 `未记录`、老库无 `state_digest`、档案里的 `score_digits` 与本次命令不一致 | 逐格点名"缺哪一格、为什么补不出来、补它要动哪一层" |

码的取向理由（请评审按这条驳）：**3 = 这份档案不足以回答**（换一份档案/补一格就能做，重试无用），**1 = 两边的数据不一致**，**5 = 档案格式不认识**（`schema` 版本、不是 JSON、缺顶层键，与 `UnsupportedFormat` 同一档），**4 = 库坏了**（由 `_open_mm_store` 与 `main()` 给出）。把"不可比"并进 1 会让脚本分不出"没通过"与"没证据"——而那正是这个库反复栽的坑（`ok` vs `fully_verified`）。

**`store_id` 不参与判定**（C7）：交付 = 换目录 = 换 `store_id`（E1）。让它参与，每一次交付都会被判"不同"。

### 4.6 快照作为交付物：`SNAPSHOT.json` 加一段，`opens_with` 一个字节不改

现在（真库实测，31 字节）：

```json
{"opens_with": "report"}
```

它只回答"怎么打开"，不回答"这是谁的一份、什么时候的、原本是什么状态"。改成：

```json
{"opens_with": "report",
 "provenance": {
   "schema": "sentidb.snapshot/1",
   "created_at": "2026-11-08T10:12:33+08:00",
   "source": {"store_id": "35925e8f8a17", "head": 2,
              "state_tag": "…", "state_digest": "…", "bytes_hashed": 3086664},
   "embedding": {…4.3 的同一份…},
   "tool": {"version": "0.1.0", "commit": null, "dirty": true},
   "not_copied": ["idx-*.btree", "*.out", "*.in"],
   "verify_note": "这份副本不拷派生索引 ⇒ `mm-verify` 会逐条报 index:* 缺口（退 4），那是设计不是损坏（D-73）"}}
```

三条：
1. **`opens_with` 一字不改**（D-43 的机械约束：`__init__` 见到它强制 `recover="report"` 并禁写）。改它就是动安全契约。
2. **`state_digest` 必须在快照写完之后、用快照自己的字节算一遍**，再与源的比。这是"快照是自洽的"这句 docstring 的**机械证据**：今天只有 `head` 与活行数两个数，而 E2 证明 head 可以相同、内容可以不同。
3. **`verify_note` 是一句必须存在的话**：E4 说明收件人第一次体检会看到 1756 处缺口与一句做不到的"下一步"。那句话要么写在这儿，要么写进 `mm-verify` 自己的输出（**两处都写**，C8）。

### 4.7 快照列表 = 扫档案，不是新表

`frontend/09` B-3 那条（"`mm-snapshot` 只能创建，不能列出已有快照"）在档案之后**自然解决**：每个快照目录里都有一份带 `provenance` 的 `SNAPSHOT.json`，列表就是"读这些文件"。不需要 `app.db` 里的表，不需要"上次记得的那一份"。

今天 P20 的实况（`webpages/time_ops.py:1042-1049`）：「已有快照 · **暂不显示 · 后端没有记录** · 后端没有「列出快照」的命令，所以这里不列、也不猜有几份」；而 `_snapshot_result_html`（同文件 1021 行）说"**本实例内有效，重启即丢**"——它是进程内的 `app._p20_result`。档案落地之后这两句话都该换掉。

---

## 5 契约（逐条可验收）

### C1 抬头（文本形态，5 行，逐字）

```
# 库身份：store_id 35925e8f8a17（按库的绝对路径算；换目录即换身份）
# 提交点：head 2 · next_seq 3 · 入库时间 2026-11-08T09:46:39+08:00
# 状态标记：state_tag <16 位>（提交点级：head + 文件长度表；**不证明内容**——要内容级请看 mm-repro --stamp）
# 库记录: embedding=BgeEmbedding · 512 维 · 查询侧 unrecorded（按实现＝文档侧）
# 方法指纹：method_digest <16 位>
```

- 五行**必须都在**，顺序定死；一行一个读数（本仓的既有排法）。
- **第 4 行是在既有那一行上追加，前缀 `# 库记录: embedding=` 一字不改**：`tests/test_querylang.py:259` 断的是 `"库记录:"` 在输出里，`tests/test_web_query.py` 的六处夹具也逐字喂这一行。改成别的字段名就是**改既有契约**，而这一行本来的语义（"库记录着什么模型"）恰好就是我们要的那一格 ⇒ 只追加两格（维数、查询侧），不换名字。**这条是本节最容易被"顺手美化"破坏的地方**，写进判据（plan H1 按前缀断）。
- `未记录` 的三种写法（模型 / 查询侧 / 代码提交）**各自**给出原因，不许合并成一句"信息不足"。
- `state_tag` **不许**写成"状态指纹"；`state_digest` 出现时必须写"指纹"且带算法与字节数。
- 覆盖范围（**结果类**）：`mm-query` / `mm-hybrid` / `mm-relational` / `mm-graph` / `mm-vector` / `mm-events` / `mm-timeline` / `mm-stats`；**产出类**：CSV 导出（表头前的注释行）、`mm-snapshot`（写进 `SNAPSHOT.json`，不印第三份）、`mm-repro --stamp`。

### C2 `--json` 形态

`provenance` 是顶层键，键序定死（`store` / `code` / `method` / `result`），值类型见 4.4。**只输出 JSON** 的纪律沿用 `mmcmd/verify.py:38`：整份可 `json.loads`。`mm-query` / `mm-hybrid` / `mm-relational` 三条**必须**在这个 Task 里补上 `--json`（它们今天一个都没有，E9）；补的时候是**新增**，既有文本形态一个字不改。

### C3 `state_digest` 算法字符串与覆盖面

- 算法字符串：`sha256/commit/1`（tag）、`sha256/bytes+schema/1`（digest）。**算法名必须随读数一起输出**：换了算法，旧档案要被判"不可比"，而不是被判"不同"。
- 覆盖面 = `commit.json.lengths` 的键 ∪ `{"schema.json"}`；不排序的字典顺序**不算**实现（必须 `sorted`）。
- 缺文件（`lengths` 说有的文件盘上没有）⇒ **`Corrupt`**（退 4），不许按 0 字节算——这与 `_recover` 的 `want = lengths.get(name, 0)` 是两件事：那是"允许它不存在"，这是"你敢说它是这个状态就必须有它"。
- 文件比 `lengths` 长（孤儿尾巴）⇒ **只读前 `len` 字节**，不报错（这是合法状态：崩在一笔提交中间）。

### C4 档案文件名与写入时机

`<artifact>.manifest.json`，`--stamp` 显式给路径；不覆盖时存在 ⇒ 3（与 `mm-snapshot` 的"不许静默覆盖"同一个取向）。`created_at` 用 `Asia/Shanghai` + 偏移量（与 `_fmt_time`、`mm-stats --commits` 同一格式）。

### C5 `mm-repro` 的三档与"第一处不同"

见 4.5。附加两条：`--check` **只读**（开库走 `recover="report"`，与 `mm-verify` 同一档）；`--check` 必须能对**一个只有 `state_tag` 的档案**（没有 `state_digest`）给出 `3` 并说明"只够判提交点形状，不够判内容"。

### C6 编码侧的声明与覆盖

`schema.json` 的 `embedding.query_side` 是**声明**（4.3）。命令层可用 `--embedding-side document|query` 覆盖；覆盖时抬头第 4 行必须写 `查询侧 query（本次显式覆盖；库声明的是 document）`。**默认值来自库，不来自代码常量**——这条与本仓"库是权威"的既有口径一致（`cli.py:2163`「模型的维度按库记录的那个建」）。

### C7 `store_id` 退出判定

`mm-repro --check` **不比** `store_id`，也不比路径。两者只进"说明"段。⇒ 判定的三样东西是 `state_digest`（或 `state_tag`）、`method_digest`、`result.digest`。

### C8 快照的两种读者

`SNAPSHOT.json` 的 `provenance` 段是给**人和机器**读的；`mm-verify` 在 `recover="report"` 的库上**必须**多打一句：「这是只读副本：不拷派生索引是设计（D-73），所以 `index:*` 缺口不代表损坏；要重建索引请先在副本上删掉 `SNAPSHOT.json`」——并且**不许**再给"`mm-rebuild` 重建索引"这条做不到的下一步（E4）。判据是"那句话在/不在"，不是"文案好看"。

### C9 产出物（CSV）的抬头

CSV 头三行 `#` 注释：`# 状态标记`（tag）、`# 状态指纹`（digest + 算法 + 字节数）、`# 方法指纹`；正文列名不动。行数与屏幕那一次**逐行相同**（沿用 `frontend/03` §6.2「同一次查询的同一份数据」）。

**包里不写 `store_id`、不写路径**：CSV 是会被贴进论文与邮件的文件，`frontend/00` 的"库身份只在 P21"那条纪律在这里只会更该守（P21 是内部页面，论文不是）。库身份由**档案 JSON**（4.4，交付时一起给）承担，CSV 只承担"哪批字节 + 哪条计算"。

### C10 网页的可见文本纪律不变

`frontend/00` 的三条（数字同源 / 绝对路径与库身份只在 P21 / 人话）**一条都不破**。⇒ 抬头在 P17 / P19 / P20 上渲染成：

| 抬头行 | P17 查询台 | P19 时序 | P20 快照 | P21 运维 |
|---|---|---|---|---|
| 库身份（store_id） | **不出现**（写"身份见运维页"） | 不出现 | 不出现 | 出现（唯一） |
| 提交点（head/时间） | 出现 | 出现（本来就有） | 出现 | 出现 |
| 状态标记 | 出现 | 出现 | 出现 | 出现 |
| 状态指纹 | 出现（点"算指纹"才算，O(字节)） | 不出现 | 出现（快照档案里有） | 出现 |
| 库记录（模型/维数/查询侧） | 出现 | 不出现 | 出现 | 出现（本来就有） |
| 方法指纹 | 出现 | 不出现 | 出现（源） | 出现 |

`state_tag` 不是路径也不是 `store_id`，但它**是库的身份**——这一点我在 C10 里做了个取舍（P17/P19 可以显示），请评审驳：如果认为它也算"库身份"，那就只能进 P21，P17 的抬头会退化成"只有方法指纹"，可复现的价值会掉一半。

---

## 6 边界（写清不做什么；含一条 BLOCKED 与一条复活条件）

**B1 不做"某一历史提交的快照"（BLOCKED）。**
`commit.json` 只记**当前**提交点；历史 seq 的 `lengths` **没有任何载体**（`commits.log` 每笔 16 B，只有 `seq` + 时间，见 E10 的 32 B）。⇒ `mm-snapshot --at SEQ` 做不出来，`AS OF` 也不是它的替代品：`read_at(seq)` 是"**按现在的字节 + 版本账过滤**"，不是"回到当时的库"。要它得先给 `commits.log` 记长度表（**格式变更**，`commit_format` 要动）——归库格式那一侧，本轮不做。登记在这里，是为了不让下一个人以为"有 `read_at` 就有时间旅行"。

**B2 不做结果集的完整存档。** 那是 03（导出与交付）的事。本篇只定义**摘要**与**抬头**，并要求 03 的导出把 C9 那三行写进文件头。

**B3 不把 `store_id` 改成内容哈希。** 它被 `session` / `workspace` / `request` / `member` 四处引用（D-49 / D-56 / D-65），改它等于换库身份的命名空间；D-65 已登记"同路径换库不觉察"。本篇**新增**内容级名字，两者并存，各答一句（`store_id` 答"哪个库"，`state_digest` 答"哪批字节"）。

**B4 不做跨机器浮点保证。** `vector_index.py:111` 是 `float32 矩阵 @ float64 查询`；同一引擎上稳定，跨 BLAS / 跨 torch 版本末几位没有保证。所以 `result.digest` 用**打印精度**算，并把 `score_digits` 写进档案（4.2 的第 1 条）。**代价**：它会让"第六位不同"的两份结果被判"相同"。这是显式取舍，不是疏漏——判定口径必须写在纸面上，才有资格叫口径。

**B5 不记录查询日志（不进 `app.db`）。** 理由见 4.4 纪律 1。**代价照实登记**：不写档案的人，事后**没有任何办法**重建他的方法（E8 就是他留下的现场）。C1 的"默认打印"只能把成本降到零，不能把"人没存"这件事变成可能。

**B6 不管环境（模型权重版本、torch、CPU）。** `schema.json` 记 `model` 的名字，不记它的 revision（`SentenceTransformer(model_name)` 不锁 revision，`bge.py:30`）。⇒ 同名模型在两个时间点拉下来的权重可以不同，而这**不在本篇的闭环里**。它必须由 4.4 的 `code` 段旁边的另一格承担（登记为已知边界，不假装解决）。

**B7 `AS OF` 的可靠性依赖一条今天成立、将来会变的前提。**
`read_at(seq)` 之所以可信，是因为 `mm-compact` **v1 一条行段都不重写**（`mmcmd/compact.py:9-10`：只回收派生结构，行段/向量段重写排在 v2）。⇒ 一旦 v2 落地重写行段，本篇所有"`AS OF` 能回放"的论证都要重做一遍。写在这里，是给它钉一个复活条件。

**B8 不做"档案的档案"（签名的签名）。** 不做数字签名、不做可信时间戳。理由：单机、单用户、无网络，签名只会给出"看起来像证据"的东西。宁可诚实地说"这份抬头是**自述**，能被核对的是三个摘要，不是作者身份"。

---

## 7 反例（每条都用 §2 的读数钉住，不写"可能"）

| # | 会被误当成"证明"的一句话 | 反在哪 | 实测依据 |
|---|---|---|---|
| **X1** | "`head` 一样就是同一个状态" | 两个方向都反：内容相同可以不同身份（E1），`head` 不同可以内容相同（E2：`read_at(1)` ≡ `read_at(2)`） | E1 / E2 |
| **X2** | "`mm-verify` 通过就能当信任凭据" | 两份**内容不同**的库，体检读数**逐字相同**；而交出去的那一份**恒不通过** | E4 / E5 |
| **X3** | "`store_id` 就是库指纹" | 改个目录名就换身份；同一路径换一份库不换身份（D-65 已登记） | E1 / D-65 |
| **X4** | "模型名记成 `BgeEmbedding` 就够了" | 构造器两个参数都能改而记录不变；两侧编码的 top-10 有 3 条不同、第 1 名差 0.05 | E6 |
| **X5** | "同一条命令跑两遍一样 ⇒ 可复现" | 那只是 R2 的下限；换个人（换 app.db、换编码侧）就不同，且没有任何办法判定 | E6 / E9 |
| **X6** | "把库和快照一起发过去，别人就能接着做" | 收件人第一步就打不开（session 绑 `store_id`），第二步体检是红的，第三步被告知去重建索引（做不到） | E3 / E4 |

---

## 8 为什么必须动引擎与装载器（越界说明）

只加一层 CLI 做不出本篇的三样东西，逐条说清"卡在哪一行"：

| 需要 | 为什么 CLI 拿不到 | 落点 |
|---|---|---|
| `state_digest` | 它是"按 `commit.json.lengths` 逐文件读前 N 字节"——`_committed.lengths` 是引擎的知识（`multimodel.py:1521` 载入、第 7410 行的 `lengths` 字段），CLI 侧要重现它就得**再解析一遍 commit.json**，那就是第二份真值 | `MultiModelStore.state_digest()` / `state_tag()`（**只读方法**，不改任何文件格式） |
| 模型身份 | `schema.json` 只有 `create()` 一个合法写入点（`loader.py:471-476`、`multimodel.py:1638-1653`）；CLI 事后写它就是绕过冻结 | `create()` 的写入点 + `embedding_recorded` 的降级读 |
| 编码侧 | `_query_vector`（`multimodel.py:5994-6034`）是唯一决定"用哪一侧"的地方；CLI 只能看到"用了哪个模型" | `_query_vector` 读 `schema.json` 的声明，CLI 只传覆盖旗标 |
| 快照档案 | `_write_snapshot()`（`multimodel.py:2924+`）是唯一写 `SNAPSHOT.json` 的地方（`SNAPSHOT_MARKER`，第 284 行） | 引擎写，CLI 只打印 |
| `method_digest` | 这一格**可以**全在 CLI（它只需要"这次跑的是什么"），但 `embedding.side` 那一格来自引擎 | CLI 为主，读引擎两格 |

⇒ 本篇的改动横跨 **引擎（3 个只读/写入点）+ 装载器（1 个写入点）+ CLI（抬头与 `mm-repro`）+ 网页（4 处）**。这不是"顺手越界"，是"不这么改就只能造假读数"。

---

## 9 与其它分册的接缝（明确谁靠谁）

| 分册 | 交给它的 | 从它那里要的 |
|---|---|---|
| **03 导出与交付** | C9 的三行抬头、C4 的档案文件名 | "导出的行集合"必须能被 `result.digest` 复算（否则 03 的 CSV 与档案对不上） |
| **04 分析与统计** | `score_digits` 的口径（B4） | 统计量的**抽样口径**要进 `method.argv`（例如"分桶边界"必须写成参数，不是隐含实现） |
| **05 探索与理解** | `state_tag` 作为"我现在看的是哪一版"的便宜标签 | "看一版"与"交一版"的区别要在界面上说清（前者 tag 够，后者要 digest） |
| **02 爬取与入库** | 入库动作要带 `committed_at` 与（将来的）批次号 | 真库 `audit` 0 行（E8）：入库路径必须能给"这一节是哪次抓的"留下至少一句 |
| **01 数据查询** | `--json`（C2 的三条） | 查询参数必须能被 `method.argv` 完整表达（今天 `--workspace` 的成员集折叠与 `k` 的关系还没写清） |

---

## 10 完成标准（这一篇算结束的条件）

1. `mm-stats --json` 里能读到 `state_tag` 与 `state_digest`（带算法串与字节数），且三份同内容副本的 `state_digest` 逐字相同、`store_id` 三个不同（E1 的双向对照）。
2. 一条结果命令的抬头上能读出 C1 的五行；`--json` 里 `provenance` 可 `json.loads`。
3. `mm-repro --stamp` / `--check` 的三档各自有一条能红的判据（plan 的 R1–R8），且"不可比"不退 0。
4. 快照上 `mm-verify` 会多打 C8 那句，且不再给 `mm-rebuild` 这条做不到的下一步。
5. `SNAPSHOT.json` 的 `provenance` 段里 `source.state_digest` 与"用快照自己的字节算出的 digest"相等（这是"快照自洽"的机械证据）。
6. 判据里**没有**一条恒真四形态（`00-brief.md` §5 第 5 条）：每条锚点都写明改坏哪一行会红、以及那是语义杀还是崩杀（见 plan 的变异锚点表）。
