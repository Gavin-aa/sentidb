# SentiDB 项目研读：除"数据缺口"之外的可改进之处

> 审阅范围：`src/sentidb/`（内核 + 门面 + CLI + Web）、`tests/`、`scripts/`、`tools/`、
> `docs/superpowers/specs/`、`reports/`、`pyproject.toml`、`.gitignore`、git 状态，
> 以及 `pulsescope/` 侧新增的数据集导出代码。
> 所有"已复现"的结论都给了可重跑的命令；**二手信息已明确标注**。
> 不含"多接数据/换更大数据集"这类数据侧建议（作者已知）。

---

## 0. 总体判断

> **2026-09-23 更新：本报告的多数问题已经修完**，逐条状态见文末 §9「修复状态」。
> 修完的标志是 `python -m pytest -q` → **533 passed, 1 deselected**（联网的 BGE 权重测试
> 默认跳过，`pytest -m network` 可显式启用）。

先说好的部分，因为它决定了下文该怎么读：**这是一个工程质量明显高于一般课程作业的项目**。
我实测确认站得住的地方（不是读代码"感觉对"，是跑出来的）：

| 抽查项 | 方法 | 结果 |
|---|---|---|
| CF-Tree 结构不变量 | 5 组参数（thr/bf/mle 组合）× 4000 次插入，检查"叶子等深 / 叶子注册表与可达叶子一致 / 父指针 / 各级聚合特征 = 子项之和 / n_points 对账" | **0 失败** |
| 崩溃恢复与存储契约 | 读 `storage/engine.py`、`vector_segment.py` + 复跑存储测试 | 与 spec §13 一致 |
| 混合查询 pre/post 一致性、墓碑一致性 | 读 `query.py` 模块文档与 `db.py` 掩码路径 | 设计上是"一处判定"，不是巧合对齐 |
| 代码整洁度 | `git grep TODO/FIXME/breakpoint/print`、AST 未使用导入扫描 | 无 TODO/FIXME、无调试残留、无未使用导入 |
| git 卫生 | `git log`、`git count-objects -vH` | 提交信息规范、624 个对象共 1.53 MiB、无大文件 |

**所以下面的清单不是"补作业"，而是"把已经做出来的深度兑现到交付面上"。**
按我的判断，前 5 条的价值远大于其余全部：

1. **事件引擎超参既不落盘、也不从 CLI/Web 暴露** → 交付出来的 CLI/Web 实际跑的是
   `threshold=0.5` 默认值，与报告里调优的 `1.1` 相差 **73 倍**（已复现）。
2. **README 承诺的 `python -m pytest -v` 在干净/离线机器上是红的**（已复现：`1 failed, 500 passed`）。
3. **BGE 检索侧的 query 指令前缀（spec 决策 #5）从未实现** → 检索是"文档侧编码"直接当查询用。
4. **评测报告的复现命令不完整**：`merge_distance` 那批结论必须带 `--sweep`，但文档命令没带（已复现）。
5. **重复 `import` 静默翻倍**：2000 条的文件导入两次 → 库里 4000 条，无警告（已复现）。

---

## 1. P0：直接影响交付与评分

### 1.1 事件引擎超参不落盘、CLI/Web 也无法指定 —— 报告调优在交付路径上全部失效 ★最高优先级

**事实**

- `meta.json` 只记 `format_version / dim / embedding / created_at`（`src/sentidb/storage/catalog.py:36-42`），
  **不记 `threshold` / `cooldown_seconds` / `merge_distance` / `absorb_radius` / `burst_min_size` /
  `merge_window_seconds` / `n_exemplars` / `branching_factor` / `max_leaf_entries`**。
- 全仓库 grep `--threshold|--cooldown|--merge|--absorb|--burst`：**CLI 与 Web 上一个都没有**。
  唯一能调参的入口是 Python 里的 `SentiDB(..., engine=..., engine_factory=...)`（`src/sentidb/db.py:90-94`）。
- `rebuild_events()` 在没给 `engine_factory` 时**直接 `EventEngine()`**（`src/sentidb/db.py:337`），
  即 `threshold=0.5`（`src/sentidb/events/engine.py:57`）——**不继承任何已调好的参数**。

**已复现的后果**

```powershell
# 用报告推荐参数建库：threshold=0.95（README 的 14 事件那一档）
python -c "from sentidb.db import SentiDB; from sentidb.embedding.hashing import HashingEmbedding; \
from sentidb.events.engine import EventEngine; \
db=SentiDB('.tmp/db2', HashingEmbedding(dim=512), create=True, \
            engine_factory=lambda: EventEngine(threshold=0.95)); \
print(db.import_jsonl('data/sample.jsonl', batch_size=128)['events'])"
# → 14      （与 README 第 34 行那张表一致）

# 然后只用 CLI 碰一下同一个库（delete/update/timeline/docs/web 都会走到这条路）
python -m sentidb.cli rebuild --data-dir .tmp/db2
# → 事件数：1030 | 文档数：2000      ← 14 → 1030，静默 73 倍差异，无任何警告
```

同一个坑在**开箱即用的演示库**上更直观：

```powershell
python -m sentidb.cli timeline --data-dir data\p4_verify\db --min-size 2 --limit 5
# → 共 1354 个事件（1460 条文档），全部 emerging，最大事件规模 4
```

`data/p4_verify/db` 是 `BgeEmbedding` 库（`meta.json` 的 `embedding` 字段），README 第 70 行说
同一份数据在 `threshold=1.1` 下是 **271 个事件**、最大事件 398 条。**交付的 CLI/Web 演示
展示的是"几乎一篇文档一个事件"的时间线**——而这是最可能被答辩/验收看到的那一屏。

**为什么这是"非数据"改进里最值钱的一条**：报告用大量篇幅调出了推荐配置（spec §10 第 19 条、
`reports/real_data_eval.md` §5.6），但**调优结果没有任何一条通往交付界面**。评委按 README
敲命令，看到的是未调优的行为，反而会得出"聚类效果不好"的结论。

**建议（按性价比排序）**

1. `meta.json` 增一个 `event_params` 段（可全部可选、缺省即默认值），`rebuild_events()` /
   打开库时据此构造 `EventEngine`；`engine_factory` 仍可覆盖。这是**唯一能保证
   "同一个库在任何入口下事件划分一致"** 的做法（现在 rebuild 的确定性只在"同参数"下成立）。
2. CLI 给 `timeline / docs / rebuild / events / web` 加 `--threshold` 等少数关键参数
   （至少 `--threshold/--absorb-radius/--merge-distance/--cooldown`），并在 `info` 里回显"当前生效的参数"。
3. `info` 输出里加一行"事件参数：threshold=.. (来源：meta.json / CLI / 默认)"，
   让"我在用什么参数"变成可观测的东西——**当前这个信息在系统里完全不存在**。

> 附带问题：`delete` 的提示语说"事件树会在下次读到事件时重放重建"，但没说"重建会用默认参数"。
> 加了 `event_params` 之后这句话才真正成立。

### 1.2 README 承诺的测试命令在干净环境下是红的

**已复现**（本机、无网络证书、HF 缓存里没有 `models--BAAI--*`）：

```
$ python -m pytest -q
1 failed, 500 passed in 41.54s
FAILED tests/test_bge.py::test_bge_vectors_are_unit_norm - requests.exceptions.SSLError
（5 次 huggingface.co 重试后 SSLCertVerificationError）
```

`README.md:21` 把 `python -m pytest -v` 写成"全部单元测试"，`pip install -e ".[dev]"` 只装 pytest。
`tests/test_bge.py` 的跳过条件是 `find_spec("sentence_transformers") is None`——但
`sentence-transformers` **是装着的**（`embed` extra 装过），于是跳过不生效，测试真的去下载权重。

**影响**：任何人（尤其是评委）在干净机器上跑 README 的第一条命令就会看到红色。
**建议**（二选一，都是几行）：给网络测试打 `@pytest.mark.network` 并在
`[tool.pytest.ini_options]` 里 `addopts = "-m 'not network'"`；或把跳过条件改成
"权重未缓存 / `HF_HUB_OFFLINE=1`"。离线那条同契约测试（单位范数）本来就已经覆盖了同样的断言。

### 1.3 重复导入静默翻倍（无幂等、无断点、无 dedup）

**已复现**：

```powershell
python -m sentidb.cli import --data-dir .tmp\db --input data\sample.jsonl --embedding hash
python -m sentidb.cli import --data-dir .tmp\db --input data\sample.jsonl --embedding hash
python -m sentidb.cli info    --data-dir .tmp\db
# → 文档数：4000        （源文件只有 2000 条）
```

`create=True` 在已有库上**既不重置也不拒绝**（`src/sentidb/storage/engine.py:69-75` +
`catalog.ensure_meta`），`import_jsonl` 也无任何去重。
`_check_args` 里那段"输入文件必须在开库之前查"（`src/sentidb/cli.py:887-901`）保护的是
**文件是否存在**，不是**是否已经导过**。

真实场景下这很容易踩：批量装载跑到一半崩了（或 Ctrl-C），重跑一次就得到双份数据，
而**没有任何计数或校验会发现这件事**（`skipped=0`，`info` 一切正常）。

**建议**：`import` 检测到目标库非空时默认报错并提示 `--append`；或把源文件的
`(路径, 行数)` 记进 `meta.json` 的 `imports[]`，重导入时对账报警。
（顺带：导入没有断点续传能力，崩了只能整库重来——这也值得在报告里写明。）

---

## 2. P1：正确性与契约

### 2.1 BGE 的检索侧指令前缀从未实现（spec 决策 #5 被漏掉）

spec `docs/superpowers/specs/2026-09-22-sentidb-design.md:137-139` 明确决策：

> BGE 指令前缀：**文档侧不加前缀**（聚类是对称任务）；检索侧（P4）仅在 query 上加
> `为这个句子生成表示以用于检索相关文章：`，并在 `BgeEmbedding` 上补 `embed_query()`
> （该 API 在 P4 实现，此处先定决策，避免 P4 默认遗漏）

**实测**：全仓库 grep `embed_query|为这个句子生成表示|is_query|prefix` → **0 命中**。

- `src/sentidb/embedding/base.py:6-12` 的 `EmbeddingModel` Protocol 只有 `embed()`；
- `src/sentidb/embedding/bge.py:28-32` 只有 `embed()`，直接 `normalize_embeddings=True` 编码；
- `src/sentidb/db.py:636` 的 `_query_vector()` 走的也是 `embed([text])`。

BGE 是**非对称检索**模型：query 侧不加指令前缀会明显掉检索质量（BGE 系列的标准用法）。
这条恰好是"当初特意预防漏掉、结果还是漏掉了"的决策。

**建议**：Protocol 加可选 `embed_query(texts)`（默认回退到 `embed`，保证 Hashing 等实现不用改），
`BgeEmbedding` 实现前缀，`db._query_vector` 改调 `embed_query`。**注意**：加了之后
`reports/p4/p5/p7` 里的检索抽样数字与 P5 的 recall 曲线都会变，需要重跑一次或明确标注
"这些数字是加前缀前的"。另外 `meta.json` 应记一个"是否使用 query 前缀"的开关，
否则旧库/新库的检索口径会不一致。

### 2.2 `_encode()` 不校验 L2 归一化，而整个几何都建立在它上面

`src/sentidb/db.py:884-894` 校验了形状与 NaN/Inf，**没有校验范数**。
但"关键契约"第一条（README:161）是"所有 Embedding 输出 L2 归一化：单位向量下欧氏距离与
余弦相似度单调等价，CF-Tree 因而可用欧氏几何"——`EmbeddingModel` 是 Protocol，
用户可以塞进任意实现；`BruteForceIndex.build` 会重新归一化（`vector_index.py:76-83`），
但 **CF-Tree 不会**：未归一化的向量会让 RMS 直径阈值 `threshold` 的语义漂移，
而失败是静默的（聚类"看起来在工作"，只是划分不对）。

**建议**：创建库 / 首次编码时对**一批**输出做 `|‖v‖-1| < 1e-6` 检查，不满足就给明确警告或报错
（放批量装载入口即可，代价是 O(n·d) 一次，可忽略）。这是一条把"口头契约"变成"机器可检"的低成本做法。

### 2.3 单写者只是文档约定，没有任何锁

`src/sentidb/storage/vector_segment.py:27-32` 坦率地写了"一个数据目录只允许一个打开着的段……
段自己不做文件锁，多写者会互相覆盖"。全仓库 grep `fcntl|msvcrt|flock|FileLock|O_EXCL` → **0 命中**。

进程内是安全的（Web 用 `threading.Lock` 串行化所有请求，`src/sentidb/web.py:202`），
但**跨进程没有任何保护**：`cli import` 与 `cli delete` 同时跑会交错追加 `vectors.seg` /
`docs.jsonl`，后果是 doc 行与向量行错位——而启动修复只对齐**行数**，对不上内容。

**建议**：`StorageEngine` 打开时在 `data_dir` 里抢一个 `LOCK` 文件（`O_CREAT|O_EXCL` 或
`msvcrt.locking`），失败就明确报"库已被另一个进程占用"；Web 只读模式可以开共享读锁。
即使不做完整实现，**至少把"单写者"从 docstring 提升为一条可测的运行时检查**。

### 2.4 `update()` 不推进 sweep 计数器（与 `add()` 不对称）

`add()` 会 `self._since_sweep += 1` 并在到点时 sweep（`src/sentidb/db.py:184-187`）；
`update()` 调了 `self.engine.add_document(...)`（`db.py:256`）却**没有**推进 `_since_sweep`、
也不 sweep。于是"连续 update 几百条"这条路径永远不会触发归档/合并，**事件生命周期静默不运行**——
这恰好是 spec §10 第 13 条特意警告过的失败模式（"sweep 必须有驱动点"）。

**建议**：把 `add()` 里那三行抽成一个 `_after_insert(ts, sweep_every)` 私有方法，
`add` / `update` / `import_jsonl` 共用，避免以后再加写路径时又漏一次。

### 2.5 时间戳语义混用，且原始时间被丢弃

真实数据集的时间跨度是 **854 天**（`2024-05-21 ~ 2026-09-23`），其中 9 条散落在 2026-06 之前——
查证后是**真实的老知乎回答**被搜索命中（如"那些你认识的高考严重超常发挥…"发布于 2024-05-21）。
它们不是解析错误，而是**"内容发布时间"与"讨论发生时间"被当成同一个字段**：

- 事件引擎的 `cooldown_seconds=86400` 是按"讨论时间"设计的；用发布时间会让这类文档
  一进来就被归档，还会在时间线上排到爆发窗口之前；
- `cooldown` / `merge_window` 的语义因此对这批数据是不成立的。

更麻烦的是**无法事后修**：导出的 metadata 里**没有保留原始 `publishTime` 字符串**
（`pulsescope/src/server/dataset/sentidb-export.ts:110-118` 只写 kind/url/author/likes/comments
+ 平台原始 metadata；实测 metadata 的键集合里没有 `publishTime`），
`ingest/pulsescope.py` 也只存解析后的 float。**时间戳的溯源信息在链路上丢失了。**

**建议**：
1. 导出时保留 `publish_time_raw`（原始字符串）与 `crawled_at`（抓取时刻，热榜路径本来就有
   `last_fetched_at` 做 fallback），
2. `describe()` 增加"时间戳离群点"报告（例如相对主窗口 ±N 天的条数），
3. 让 `import` / `replay` 能选 `--time-basis publish|crawl`，或至少在使用 publish 时警告一次。

### 2.6 `truncate()` 清空整个共享页缓存

`src/sentidb/storage/vector_segment.py:150-154`：截断时 `self._cache.clear()` 清的是**整池**，
连累共用同一 `PageCache` 的其它段。注释说"只是性能损失"，就正确性而言对；
但 `truncate` 不只用于崩溃恢复——`StorageEngine.append_document` 的**回滚路径**也会调它
（`storage/engine.py:169-175`）。也就是说"某条 metadata 不可 JSON 序列化"这种日常错误，
会把整池缓存清掉。建议按"受影响页号区间"逐页失效，或在恢复路径与回滚路径上用两种不同的截断语义。

---

## 3. P1：评测与实验的可复现性

### 3.1 `merge_distance` 的结论必须带 `--sweep`，但文档命令没带

`merge` 只在 `sweep()` 里发生（`events/engine.py:186-213`），而 `replay` 只在
`sweep_every > 0` 时驱动 sweep（`pipeline.py:75-79`），`eval_real_events.evaluate()` 传的是
`sweep_every=(256 if sweep else 0)`（`scripts/eval_real_events.py:93`），**`--sweep` 默认关闭**
（`:180`，`action="store_true"`）。

**已复现**（同一份数据，只改 `--merge-distance`）：

```
# 不带 --sweep：
--merge-distance 0.05  → 事件=1108
--merge-distance 0.90  → 事件=1108      ← 完全相同，参数是惰性的
# 带 --sweep：
--merge-distance 0.05  → 事件=1108
--merge-distance 0.90  → 事件=1077      ← 才有效果
```

而 `reports/real_data_eval.md:158-159` 与 `README.md:61-63` 给出的复现命令
**都没有 `--sweep`**。也就是说 §5.5 那张 merge_distance 表（以及 README 第 80-81 行的
"0.4 有微弱收益 / 0.6 灾难"结论）**用文档里的命令跑不出来**；同一份报告里
§5.1（271 事件，sweep 关）与 §5.5（271 事件，sweep 开）用的是**两种不同的 sweep 设置**，
但表格上没有任何标注。

**建议**：每张结果表标注 `sweep=on/off`（这是结论的成立条件，不是细节）；
复现命令补上 `--sweep`；README 那张"三个重要发现"表同样标注。

### 3.2 `eval_grid.py` 根本不支持 sweep / merge 参数

`scripts/eval_grid.py:48` 把 `sweep_every=0` **写死**，命令行也没有 `--sweep` /
`--merge-distance`（`:84-91`）。所以 README 里"`eval_grid` 做网格实验"的能力边界
（只在关闭生命周期的前提下评聚类本身）没有写在帮助文本或 README 里。
建议要么加这两个参数透传，要么在 `--help` 与 README 里写明"本脚本一律关闭 sweep"。

### 3.3 purity 会退化，且弱标签有循环性

- **purity 退化**：`threshold=0.5` 时实测 `纯度=1.0 / 单例=1102 / AMI=0.0017`
  ——"每篇文档自成一个事件"也能拿纯度 1.0。README 第 68-73 行的总结表把**纯度加粗放在首列**，
  容易让读者高估效果（AMI/ARI 也在表里，但视觉权重低）。
  建议：purity 旁附上事件数/单例数，或加一列不随簇数退化的指标（V-measure、pairwise F1）。
- **弱标签循环性**：标签来自"抓这条数据时用的 query/topic"（`eval_real_events.py:43-52`），
  而 query 又是检索/聚类的输入信号。它衡量的是"同主题是否同簇"，
  不等于"同一事件是否同簇"（事件 ≠ 主题）。这一点值得在报告里显式写成 limitation，
  否则"纯度 0.985"容易被读成"事件提取准确率 98.5%"。
- **只统计有标签的子集**：`labeled_docs` 之外的文档完全不进指标。报告里应给出覆盖率。

### 3.4 `sklearn` 是未声明的依赖，而它是 README 数字的来源

`pyproject.toml` 的 `dependencies` 只有 `numpy`，`dev` 只有 `pytest`（`:10,13`）；
AMI/ARI 来自 `sklearn`（`scripts/eval_real_events.py:117`、`scripts/eval_grid.py:63`）。
`eval_real_events` 把 import 包在 try/except 里（失败就静默 `ami=None`），
而 **`eval_grid.py:63` 没有保护**，缺 sklearn 直接 `ModuleNotFoundError`。

**建议**：加 `eval = ["scikit-learn>=1.3"]` extra（并在 README 的评测章节写
`pip install -e ".[eval]"`），顺手把 `eval_grid.py:63` 也包起来保持两个脚本行为一致。
（另：`scripts/experiment_index.py:130,162` 用了 `psutil`，同样未声明，只是有 fallback。）

---

## 4. P2：内核与算法可以继续完善（都不是"数据"问题）

### 4.1 事件树不落盘 → 每次"打开/删除后第一次读事件"都要全量重放

设计取舍本身是对的（spec §13.4：树是派生结构，只有一条恢复路径）。但随着规模上去，
代价变成硬伤：官方数字是 1460 条约 1.0~1.3 秒（`reports/p7_delete_verification.md`），
50 万条外推约 6 分钟。而 `stats()` → `event_count()` → `_ensure_events()` 会**隐式触发**这次重建
（`db.py:824`），也就是说**一次"看统计"可能付 6 分钟**。
建议方向（都不破坏"存储是事实来源"）：把事件树当作**可丢弃的缓存**落盘
（`events.cache` + 版本号/参数指纹，对不上就重建）——这正是真实 DBMS 对派生索引的常规做法；
或至少给 `stats()` 加 `rebuild_events=False` 参数，别让统计接口有重副作用。

### 4.2 IVF 索引不落盘 → 每个进程启动都重训 k-means

`storage/ivf_index.py` 只有 `build`/`search`，grep `save|load|pickle` → 0 命中。
k-means 是有 seed 的（`:82,178,319`，确定性没问题），但每次 `python -m sentidb.cli search --backend ivf`
都要重训一遍；50 万规模这是分钟级开销。
**对课程项目而言这是很自然的加分项**：把 `centroids + 倒排表` 落成 `ivf.idx`，
配 `meta.json` 里的模型/维度指纹，做"索引持久化 + 失效重建"，正好呼应 4.1。

### 4.3 删除不回收空间，且没有 compaction

墓碑只增不减、段文件永不收缩（spec §14.1 已声明）。当前是"如实告知"，但一个数据库系统
长期没有 GC 路径是结构性缺失。低成本补法：`stats()` 报出"墓碑占比"，并在
`墓碑数 / 物理行数 > 阈值` 时提示 `compact`；实现上可以在 compaction 时重写段文件并重建
doc_id 映射（那是一次"离线重写"，与现有 append-only 路径不冲突）。

> **（线 3 已实现）**：`compact` 已落地，按段做两件事——**删除清理**回收**向量字节**
> （实测 2000 条的库上删 100 条：512.0 KB → 312.0 KB，正好是死行数 × 每行字节），
> **小段合并**回收**段数**（`bytes_saved == 0`，别把这两件事混起来）。墓碑仍然只增不减：
> 它记的是"这个 doc_id 被删过"，`is_deleted` 在压缩之后必须照样为真。现场、命令与实测
> 见 README「分段式存储与 compaction（线 3）」。本条自此是**历史发现**。

### 4.4 索引层停在 IVF-Flat

spec §6 把 HNSW 列为 M3（可选），P5 只做了 IVF。另外**没有任何向量压缩**：
50 万 × 512 维 float32 ≈ 1 GB 常驻（spec §13.6 自己算过）。
报告里若要把"mini-Milvus"这个定位立住，**PQ/OPQ 或至少标量量化**是比 HNSW 更划算的下一步
（内存直接降一个量级，且与 IVF 组合是标准做法）。

### 4.5 "新生"判定用的是累计规模，不是 spec 说的时间窗增速

spec §7 定义"新生：某区域**单位时间**文本增速超阈值 → 判定新事件爆发"。
实现是 `ev.size >= burst_min_size`（`events/engine.py:120-121`），`size` 是**累计**值。
后果：一个话题在三个月的长尾里慢慢攒够 5 条，也会被标成 ACTIVE——"爆发"语义丢失。
建议：把 `burst_min_size` 扩成"时间窗 + 窗口内计数"（滑动窗口或简单的
`(last_seen - first_seen)` 衰减），或新增 `burst_window_seconds` 参数。
这属于**报告里最该主动写出来的"实现与设计的偏差"**，而不是留给人问。

### 4.6 `Event.centroid` 每次插入都按条目重算，且有线性扫描

`add_document` 每来一条文档就：
`if not any(e is entry for e in ev._entries)`（O(#entries) 线性扫描，`engine.py:109`）
+ `ev.centroid = _weighted_centroid(ev._entries)`（O(#entries·dim)，`:114`）。
`_merge` 里的条目合并也是 `any(...)` 嵌套 → O(|a|·|b|)（`:232-234`）。
在 `threshold` 较大的配置下（正是报告推荐的那一档）单个事件可以持有大量树条目，
这条路径会从"常数"退化成"随事件规模线性/平方增长"。
**建议**：条目集合用 `dict`/`set`（按 `id(entry)` 或 `event_id`）做 O(1) 去重；
质心改成增量更新：`centroid = (centroid*n + v) / (n+1)`（`n` 用条目规模之和维护），
`_weighted_centroid` 只在 merge 时调用一次。

### 4.7 数据模型里的"事件关键词摘要"没有实现

spec §5 的事件字段是
`event_id, parent_id, 质心, 半径, 规模, 时间跨度, 关键词摘要, 状态(新生/持续/合并/消亡)`。
实现里 `Event` 只有 `event_id/status/first_seen/last_seen/size/centroid/merged_into/exemplars/entries`
（`events/engine.py:25-35`）——**没有关键词摘要**，前端展示只能靠 `exemplar_texts`。
`parent_id` 也没有（事件树层级没有向上暴露成"主题域 → 事件 → 子事件"的 API，
spec §5 说"顶层 = 主题域"，但 `event_detail` 不返回层级）。
这两条都是**spec 写了、报告没提、代码没做**的缺口，属于"要么补上、要么在局限里明说"。

### 4.8 RMS 稀释的缓解还可以再走一步

`absorb_radius` 是正确的方向（spec §10 第 19 条 ⑤），但默认关闭、且报告承认在小数据集上略负。
可以考虑：① 按事件规模自适应半径（`r = r0 * f(size)`）；② 对"离群点"加一次
"到**最近两个**条目的距离比"守卫（类似球树剪枝），比单一硬半径更不容易误伤；
③ 直接把阈值改成半径类判据 `R`（BIRCH 原文同时提供 R 和 D，当前只用了 D）。
这些都会让"宽阈值不再塌缩"变成默认行为，而不是需要用户记得开保险。

---

## 5. P3：工程基建（便宜、但没有会显得不完整）

| 项 | 现状 | 建议 | 值得做吗 |
|---|---|---|---|
| CI | 无 `.github/` | 12 行 workflow：`pip install -e ".[dev]"` + `pytest -q` | **值得**——它会直接抓到 1.2 的红色测试和 3.4 的缺依赖 |
| 类型检查 | `pyright` 已装但无配置；`pyright src` 报 33 错（二手信息，其中 18 条是 numpy 解析假阳性） | 加 `[tool.pyright]`（`extraPaths=["src"]`），修 2-3 处真实 Optional 收窄 | 值得 |
| Lint/format | 无 ruff/black 配置 | `ruff` 最小配置（`E,F,I,UP,B`），主要是防回归与 import 排序 | 可选 |
| 依赖锁定 | 无 lockfile，`numpy>=1.26` 无上界 | 加 `requirements.lock` 或给 numpy 加上界 | 值得（评委环境可复现） |
| 入口脚本 | 无 `[project.scripts]` | `sentidb = "sentidb.cli:main"`、`sentidb-web = "sentidb.web:main"` | 便宜，建议做 |
| `LICENSE` | 缺失，而 README:173-177 明确致谢了 BSD-3 与 **GPL-3.0** 项目 | 补一个 LICENSE | 值得（学术诚信相关） |
| `[project]` 元数据 | 无 `readme/license/authors/classifiers` | 至少加 `readme = "README.md"` | 可选 |
| `py.typed` | 缺失（全项目都有类型注解） | 加空文件 | 可选 |
| `demo` extra | 声明了 `matplotlib`，README:22 只写"（需 matplotlib）"、从不提 `[demo]` | README 补 `pip install -e ".[demo]"` | 便宜 |
| `.gitignore` | 缺 `_*/`、`.review_scratch/`、`.ruff_cache/`、`.mypy_cache/`、`.pyright/` | 追加几行 | 便宜 |
| 日志 | `storage/engine.py:48` 用 `logging` 报修复警告，但全项目无 `basicConfig`/handler/level | CLI 加 `--verbose` 或 `main()` 里 `basicConfig` | 便宜 |

> 二手信息说明：以上"无 CI / pyright 33 错 / 无 lockfile / wheel 能正常构建 / 无 TODO 与调试残留"
> 中有几项来自我派出的一个工程卫生审阅子代理（它给出了确切的命令与输出），
> 我**亲自复核**过的只有：pytest 结果（1.2）、`pyproject.toml` 内容、`.gitignore`、
> `git log`/`git status`、无 `[project.scripts]`、无 sklearn 声明。

---

## 6. 文档漂移清单（逐条可改）

| # | 位置 | 漂移内容 |
|---|---|---|
| 1 | `events/engine.py:186-193` | `_merge_close_events` 的 docstring 说"默认时真正起限流作用的是上限"、"2 万条回放多数轮次会因超上限而跳过"；而 spec §10 第 15 条说"候选上限 500 **从不触发**（实测 `skipped_merges=0`，覆盖 2/5/10 万条）"。两处直接矛盾。我实测真实数据 1460 条 `skipped_merges=1`——**两者都只在各自配置下成立，代码注释与 spec 应统一口径并附配置** |
| 2 | `events/cftree.py:253` vs spec 第 10 条 | 代码是 `min_size = min(k // 2, 2)`（k=3 时为 1），spec 说"`branching_factor=2` 时三孩子节点无法分成两组各 ≥2"——按代码 k=3 时下限是 1，是分得开的。描述与实现不一致，需复核 |
| 3 | `README.md:32-37` 表格 | 表里 `HashingEmbedding(dim=512) + threshold=0.95 → 14 事件`，而 `cli --embedding hash` 也是 `HashingEmbedding(dim=512)`（`cli.py` 里 `HASH_DIM = 512`，**维度一致**），但 `EventEngine()` 用默认 `threshold=0.5` → 实测 **1030 事件**。全部差异来自阈值，而阈值从 CLI 不可达（见 1.1）。（初稿误写成"CLI 用 dim=128"，已更正。） |
| 4 | `README.md:61-63`、`reports/real_data_eval.md:158-159` | 复现命令缺 `--sweep`，跑不出 §3.1 里的 merge 结论 |
| 5 | `reports/real_data_eval.md` §5.1 vs §5.5 | 同一报告混用 sweep 关/开两种设置，表格未标注 |
| 6 | `README.md:22` | 提到需 matplotlib 但未给 `[demo]` extra 的安装命令 |
| 7 | `README.md:42-63` | 真实数据章节的全部数字依赖被 gitignore 的 `pulsescope/` 与 `data/`——**从 clone 无法复现**。建议加一段"哪些命令能干净复现、哪些需要私有导出" |
| 8 | `spec §5` vs `events/engine.py:25-35` | 事件模型的"关键词摘要""parent_id"未实现（见 4.7） |
| 9 | `spec §7` vs `events/engine.py:120` | "单位时间增速" vs "累计规模"（见 4.5） |
| 10 | spec 决策 #5 vs 全仓库 | BGE query 前缀未实现（见 2.1） |

---

## 7. 若只做 5 件事

按"投入产出比 × 对最终评价的影响"排序：

1. **把事件参数写进 `meta.json`，并在 CLI/Web 暴露 `--threshold` 等**（1.1）。
   半天工作量，直接决定评委看到的聚类效果是"271 个干净事件"还是"1354 个碎片"。
2. **让 `pytest` 在离线环境绿**（1.2）。十分钟，避免"README 第一条命令就报错"。
3. **修好文档里的复现命令 + 给每张结果表标注 sweep 开关**（3.1、3.2、6.3、6.4）。
   一小时，把"报告里的数字"变成"可验证的数字"。
4. **补 BGE query 前缀**（2.1）。一小时，提升的是项目核心卖点（检索质量）本身。
5. **加 CI + 声明 sklearn**（5、3.4）。半小时，防回归并让评委一条命令跑通评测。

---

## 8. 审阅过程留下的痕迹

- 复现用的临时目录（`.tmp_review/`、`.tmp_fix/`、`.tmp_e2e/` 等）都已删除；工作区只剩本次的代码改动。
- 我派出的子代理留下过一个未跟踪目录 `.review_scratch/`：当时它被两个孤儿进程占着删不掉。
  **现已查明并清理**——那两个进程是我指令里让子代理起的 `python -m sentidb.web`
  演示服务（一个跑在 `data/p4_verify/db` 的 8765 端口上，一个跑在 `.review_scratch/db_ok` 上），
  子代理中途失败后它们成了孤儿，一直持有文件句柄。两者已结束，`.review_scratch/` 已删除。
  同时清掉了两个我自己留下的孤儿 `pip install` 进程（后台任务被 kill 后子进程存活）。
- **有一个进程我刻意没有动**：pid 65732 `python tools\belief_run.py --variants V5_gate10,V7_nogate`。
  它不属于本项目（`tools/` 下没有这个文件），启动时间也与我无关——那是用户自己的任务。
- `data/sample.jsonl` 被脚本按确定性规则重新生成过（内容不变，且该目录已 gitignore）。
- 所有"已复现"结论都写了可重跑的命令；从子代理处获得、我未亲自复核的结论已在 §5 末尾集中标注。

---

## 9. 修复状态（2026-09-23）

全部改动都跑过完整测试：`python -m pytest -q` → **533 passed, 1 deselected**
（那 1 条是需要下载 BGE 权重的联网测试，`pytest -m network` 可显式启用）。

### 已修

| # | 问题 | 修法 | 落点 |
|---|---|---|---|
| 1.1 | 事件参数不落盘、CLI/Web 不可指定 | `meta.json` 增 `event_params`；`EventEngine.config()/from_config()/normalize_config()`；`SentiDB(event_params=...)` 解析优先级（显式 > 注入引擎 > meta > 默认）；`rebuild_events` 用当前生效参数；CLI 十个开关 + `--save-params`；Web 同套开关；`info`/`timeline`/`rebuild`/页面回显"参数 + 来源" | `events/engine.py`、`storage/catalog.py`、`storage/engine.py`、`db.py`、`cli.py`、`web.py` |
| 1.2 | `pytest` 在离线环境是红的 | 真实模型测试改判"权重是否已缓存"，并打 `@pytest.mark.network` + `addopts = -m 'not network'` | `tests/test_bge.py`、`pyproject.toml` |
| 1.3 | 重复 `import` 静默翻倍 | 非空库默认拒绝（提示 `--append`/`append=True`），显式允许才续灌 | `db.py:import_jsonl`、`cli.py --append` |
| 2.1 | BGE query 前缀未实现 | `EmbeddingModel` 增 `embed_query`；`BgeEmbedding.embed_query` 加前缀、`embed` 不加；`embed_queries()` 对对称模型回退；检索路径改走 `_encode_query` | `embedding/base.py`、`bge.py`、`hashing.py`、`db.py` |
| 2.2 | `_encode` 不校验 L2 归一化 | 抽出 `_check_vectors`，文档侧与查询侧共用，范数偏差 > 1e-4 报错 | `db.py` |
| 2.3 | 跨进程无锁 | 新增 `storage/lockfile.py`（`flock`/`msvcrt.locking` 内核级独占锁，进程退出自动释放）；`StorageEngine` 默认抢锁、失败路径保证释放；`SentiDB(lock=...)` | `storage/lockfile.py`、`storage/engine.py`、`db.py` |
| 2.4 | `update()` 不推进 sweep | 抽出 `_after_tree_insert()`，`add`/`update` 共用 | `db.py` |
| 3.1 | `merge_distance` 结论复现命令缺 `--sweep` | README 与 `real_data_eval.md` 补 `--sweep`；两处都加"引用必须带 sweep 状态"的对照表；脚本在不带 `--sweep` 时主动打警告 | `README.md`、`reports/real_data_eval.md`、`scripts/eval_real_events.py` |
| 3.2 | `eval_grid.py` 不支持 sweep/merge | 加 `--sweep` / `--merge-distances` 透传，输出与报告标注 sweep 状态 | `scripts/eval_grid.py` |
| 3.4 | `sklearn` 未声明依赖 | 新增 `eval` extra；两个脚本都给可操作报错（不再静默 `None`） | `pyproject.toml`、两个评测脚本 |
| 4.x | 评测脚本的隐含顺序前提 | `load_docs` 显式排序，把"replay 内部会排序"这条隐含前提写成本地不变量 | `scripts/eval_real_events.py` |
| 6.1 | `_merge_close_events` 注释与 spec 矛盾 | 改成两个方向都测过的结论：真正起限流的是**数据的时间局部性**，`skipped_merges` 必须连配置一起引用 | `events/engine.py` |
| 6.3/6.4/6.5 | 文档漂移 | README 表格、sweep 标注、复现命令、`[demo]`/`[eval]` extra、单写者说明、局限清单全部补齐 | `README.md` |
| — | `skipped_merges` 完全不可观测 | 进 `stats()`；非 0 时 `info` 打印并给出可操作的参数提示 | `db.py`、`cli.py` |
| — | 事件参数没有机器可检的覆盖性 | 新增 `test_engine_config_roundtrip`（比对 `__init__` 签名与 `CONFIG_FIELDS`，防止以后加参数漏持久化） | `tests/test_db.py` |
| 4.6 | `Event.centroid` 每次插入 O(#entries·dim) 重算 + `_entries` 线性判重；`_merge` 里 O(\|a\|·\|b\|) 的 `any` 去重 | 改成增量记账（`refresh_entry` / `absorb_entries_of`），单条目事件走零运算快路径、多条目维护 `Σ(质心×规模)`，判重改字典 | `events/engine.py` |

新增测试：`tests/test_lockfile.py`（9 条，含**真实跨进程**验证与"开库失败不得锁死目录"）、
`tests/test_db.py` 的事件参数契约组（8 条，含**显式参数只覆盖不替换**）、
`tests/test_cli.py` 的事件参数端到端组（6 条）、`tests/test_bge.py` 的
"查询侧加前缀、文档侧不加"（3 条）、`tests/test_engine.py` 的质心增量等价性（3 条）、
`tests/test_cftree_split.py` 的分裂下限不变量（3 条）、`tests/test_web.py` 的
"库被占用时不许吐 traceback"（1 条）。测试总数 **501 → 534**（其中联网的 1 条默认跳过）。

### 自己复查时又发现并修掉的 4 个缺陷

第一轮修完之后我重新审了一遍自己的改动，又抓出四个——都是**修复本身引入的**，
其中两个正好是这一轮要消灭的那类"静默分歧换个入口再来一次"：

| # | 缺陷 | 后果 | 修法 |
|---|---|---|---|
| S1 | `PageCache(...)` / `VectorSegment(...)` 夹在两段清理逻辑中间，是裸的 | 段文件损坏时锁留在自己手里 → 这个目录**在没有进程使用它的情况下一直打不开**。而且时灵时不灵：不引用异常对象时靠 GC 碰巧释放，异常被日志/异常链引用住就必现（已实测复现） | 把 `acquire()` 之后的**全部**初始化放进同一个 `try/except BaseException`，统一走 `_release_after_failed_open()` |
| S2 | 显式事件参数被当成**整体替换**而不是覆盖 | `rebuild --threshold 0.9` 会把库里调好的 `absorb_radius` / `merge_distance` 悄悄打回默认值，`--save-params` 还能把这份被削过的配置持久化 —— **和"参数不落盘"是同一类事故，只是换了个入口**（已实测复现） | `_resolve_event_params` 改成 `{**meta, **explicit}` |
| S3 | `web.py main` 的 except 清单里没有 `RuntimeError` | 库被占用时 Web 入口吐**整页 traceback**，而 CLI 早就接住了（两个入口共用同一条"绝不吐 traceback"契约） | 异常清单与 `cli.main` 对齐 |
| S4 | `stats()["event_params"]` 在门面层是 dict、在 Web 层被覆盖成 str | 同一个键两种类型，读的人必然踩一次 | 门面层同时给 `event_params`（dict）与 `event_params_text`（一行摘要）；Web 不再覆盖 |

另外把 `Event._contrib` 的键从 `id(entry)` 换成 `entry.event_id`：`id()` 是内存地址，
对象回收后会被复用，届时"这个条目已经记过账"会误判成真，而质心会静默算错。
当前设计里条目确实不会被回收，但那是需要靠推理维持的前提，换成终身不变的 id 之后就不需要了。

### 复查时重新验证过的断言

- **CF-Tree 结构不变量**：5 组参数 × 4000 次插入，叶子等深 / 叶子注册表 / 父指针 /
  聚合特征对账 / `n_points` 对账 —— **0 失败**（改动后重跑）。
- **质心增量维护 vs 参考实现**：三种配置（含最坏情况单个事件 1079 个条目）偏差
  全部为 **0.0e+00**（逐位相同）。
- **核心修复端到端**：同一台库 → `import` / `rebuild`（两次）/ `timeline` **四条路径
  全部给出 14 个事件**，且 `meta.json` 里记着 `{"threshold": 0.95}`。
- 全部 CLI 子命令 `--help` 正常；`--threshold` 出现在 8 个碰事件树的子命令上，
  而 `search` / `delete`（不碰树）上没有——与设计一致。

### 未修（明确留作后续工作，已写进 README「已知局限」）

以下都是**架构级**改动，不是修 bug，且都不影响当前正确性；已在 README 里如实列出：

- **事件树与向量索引不落盘**：`stats()` 会**隐式**触发全量重放（4.1）。建议方向：把派生结构
  当可丢弃缓存落盘，配参数/维度指纹失效重建。
- **IVF 索引不落盘**：每次进程启动重训 k-means（4.2）。
- **删除不回收空间、无 compaction**（4.3）——**线 3 已实现**（见该节的更新框）。
- **索引层停在 IVF-Flat**，无量化压缩（4.4）。
- **`burst_min_size` 用累计规模而非时间窗速率**（4.5）——这是 spec §7 与实现的偏差，
  建议至少在报告里显式写成 limitation（README 尚未写，因为改了会动到已发布的评测口径）。
- **`Event.centroid` 每次插入 O(entries) 重算 + `entries` 线性去重**（4.6）。
  已修：同进程 A/B（各跑 3 次取中位数，1460 条真实数据 + Hashing）——

  | 配置 | 单个事件最大条目数 | 改动前 | 现在 | 加速 |
  |---|---|---|---|---|
  | 常见 `thr=1.1 merge=0.25` | 1 | 2.09s | 2.22s | 0.94× |
  | 碎簇 `thr=0.05 merge=0.9` | 265 | 5.90s | 5.78s | 1.02× |
  | 激进合并 `merge=1.4` | **1079** | 3.94s | **1.22s** | **3.23×** |

  三种配置下"增量质心"与参考实现（`_weighted_centroid` 从零重算）的偏差都是 **0.0e+00**
  （逐位相同），并由 3 条测试钉住。
- **事件模型的"关键词摘要"/`parent_id` 未实现**（4.7）。
- **purity 退化与弱标签循环性**（3.3）：已写进 README 局限；彻底解决需要人工标注的事件级真值。
- **时间戳语义混用**（2.5）：已写进 README；彻底解决要在 `pulsescope` 导出侧同时保留
  `publish_time_raw` 与 `crawled_at`，属于数据侧改动。
- **CI / ruff / pyright 配置 / lockfile**（§5）：属于仓库基建，未动。
