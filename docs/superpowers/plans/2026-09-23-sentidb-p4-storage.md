# SentiDB P4 实现计划：存储层 + 暴力检索 + 数据导入

> **For agentic workers:** REQUIRED SUB-SKILL: 用 subagent-driven-development 逐任务执行本计划；
> 每个任务由实现者子代理实现 + 测试，再由 spec 审查与代码质量审查两道关卡复核。

**Goal:** 把 SentiDB 从"纯内存流水线"变成真正的数据库：数据落盘、崩溃可恢复、按 doc_id 随机访问、
派生结构（索引/事件树）可从存储重建，并提供批量装载与增量插入两条写入路径。

**Architecture:** 新增 `src/sentidb/storage/`（向量段 + 文档存储 + 页面缓冲池 + 目录元数据 + 暴力索引）
与 `src/sentidb/db.py`（`SentiDB` 门面）；事件树不持久化，由 `rebuild_events()` 重放已存向量重建
（设计见 spec 第 13 节）。

**Tech Stack:** Python 3.11 / NumPy / pytest；沿用既有 `events/`、`embedding/`、`ingest/`。

**环境约定：**
- 测试：`python -m pytest tests/xxx.py -v`（工作目录 = 仓库根）
- 真实模型测试需要：`$env:HF_HOME = "C:\Users\23916\AppData\Local\Temp\dsh-fZWccX\sentidb_hf"; $env:HF_HUB_OFFLINE = "1"`
- 真实数据：`data/pulsescope/real_dataset.jsonl`（1460 条，已截断 200 字）
- 提交：每个任务一次 commit，消息用中文

---

## 文件地图

| 文件 | 职责 |
|---|---|
| `src/sentidb/storage/__init__.py` | 包导出 |
| `src/sentidb/storage/page_cache.py` | 页级 LRU 缓冲池（命中统计） |
| `src/sentidb/storage/vector_segment.py` | 定长 float32 向量段：追加/按行读/截断 |
| `src/sentidb/storage/doc_store.py` | 文档 JSONL 存储 + 主索引（doc_id → 偏移） |
| `src/sentidb/storage/catalog.py` | `meta.json` 读写与校验 |
| `src/sentidb/storage/engine.py` | `StorageEngine`：组合三者，负责崩溃修复与统计 |
| `src/sentidb/storage/vector_index.py` | 暴力检索索引（余弦 top-k） |
| `src/sentidb/db.py` | `SentiDB` 门面：add / import_jsonl / rebuild_events / search_similar / stats |
| `src/sentidb/cli.py` | CLI：import / info / search / events / rebuild |
| `tests/test_page_cache.py` 等 7 个测试文件 | 见各任务 |

---

## Task 1: 页面缓冲池

**Files:** Create `src/sentidb/storage/__init__.py`、`src/sentidb/storage/page_cache.py`；Test `tests/test_page_cache.py`

**接口（精确）：**

```python
class PageCache:
    def __init__(self, capacity: int) -> None:        # capacity ≥ 1，否则 ValueError
    def get(self, key: int, loader: Callable[[int], np.ndarray]) -> np.ndarray
    def invalidate(self, key: int) -> None
    def clear(self) -> None
    def stats(self) -> dict   # {"capacity","size","hits","misses","evictions","hit_rate"}
    @property
    def hits(self) -> int
    @property
    def misses(self) -> int
    @property
    def evictions(self) -> int
```

**行为要求：**
- LRU：`get` 命中要把该键移到最近使用端；容量满时淘汰最久未用者并 `evictions += 1`。
- `loader(key)` 只在未命中时调用一次（测试用计数器验证）。
- `hit_rate = hits / (hits + misses)`，无访问时返回 `0.0`。
- `invalidate` 删除指定键（不存在则无操作）；`clear` 清空但**不重置**统计。

**测试用例（`tests/test_page_cache.py`）：** 命中/未命中计数正确；loader 只调用一次；
淘汰顺序为 LRU；`invalidate` 后再次 get 会重新加载；`capacity=0` 抛 ValueError；`stats` 字段完整。

**Commit:** `feat(storage): 页级 LRU 缓冲池`

---

## Task 2: 向量段文件

**Files:** Create `src/sentidb/storage/vector_segment.py`；Test `tests/test_vector_segment.py`

**接口（精确）：**

```python
class VectorSegment:
    def __init__(self, path: str | Path, dim: int, cache: PageCache | None = None,
                 page_vectors: int = 64) -> None
    @property
    def dim(self) -> int
    @property
    def path(self) -> Path
    def count(self) -> int
    def append(self, vector: np.ndarray) -> int          # 返回行号（= doc_id）
    def read(self, row: int) -> np.ndarray               # 返回副本
    def read_all(self) -> np.ndarray                     # (n, dim) float32
    def truncate(self, count: int) -> None               # 崩溃恢复用
    def close(self) -> None                              # 支持 context manager
```

**行为要求：**
- 打开时若文件大小 `% (dim*4) != 0` → `ValueError("向量段损坏：…")`；`dim ≤ 0` → ValueError。
- `append`：维度不符 / 含 NaN/Inf → ValueError；写入 float32 小端并 flush；返回旧 `count()`；有缓存时 `invalidate(所在页)`。
- `read(row)`：越界 → `IndexError`；有缓存时按页取（页内切片后**拷贝**返回，外部改写不得污染缓存）。
- `read_all`：顺序读全量（绕过缓存），返回 `(count, dim)` 的 float32 数组。
- `truncate(count)`：`0 ≤ count ≤ count()`，否则 ValueError；截断文件并 `cache.clear()`。
- 关闭后重开可读回全部数据（持久化）。

**测试用例：** 追加/读回一致（`np.allclose`）；`count` 正确；重开后数据仍在；
越界 IndexError；维度与 NaN/Inf 报错；坏文件大小报错；`truncate` 后 count 与内容正确；
用缓存与不用缓存结果一致，且连续读同一页只加载一次（loader 计数）；
`read` 返回的是副本（改写返回值不影响后续读取）。

**Commit:** `feat(storage): 定长向量段（追加/按行读/截断/页缓存）`

---

## Task 3: 文档存储 + 主索引

**Files:** Create `src/sentidb/storage/doc_store.py`；Test `tests/test_doc_store.py`

**接口（精确）：**

```python
class DocStore:
    def __init__(self, path: str | Path) -> None
    def append(self, doc_id: int, text: str, source: str, timestamp: float,
               metadata: dict | None = None) -> None
    def get(self, doc_id: int) -> dict          # {"doc_id","text","source","timestamp","metadata"}
    def iter_all(self) -> Iterator[dict]
    def count(self) -> int
    def truncate(self, count: int) -> None
    def close(self) -> None
    @property
    def repaired_partial_line(self) -> bool     # 打开时是否截断过不完整行
```

**行为要求：**
- 一行一条 JSON（`ensure_ascii=False`），追加后 flush；`doc_id` 必须等于当前 `count()`，否则 ValueError（保证行号=doc_id 的不变量）。
- 打开时扫一遍建立**主索引** `doc_id → 字节偏移`；最后一行若无换行符 → 截断该行并置 `repaired_partial_line=True`。
- `get`：先查偏移索引，seek 读一行；未知 doc_id → `KeyError`。
- `truncate(count)`：截断到第 count 条并重建索引。
- 元数据缺省为空 dict；非 dict 的 metadata 原样包成 `{"raw": ...}`。

**测试用例：** 追加/读回字段一致；`get` 未知 id 抛 KeyError；`iter_all` 顺序与条数正确；
重开后索引可用（不做全表扫描的证明：`get` 只读一行——用 monkeypatch 统计 readlines 次数或断言偏移索引大小）；
doc_id 乱序追加抛 ValueError；不完整末行被截断且标志位为 True；
`truncate` 后 count/get 正确。

**Commit:** `feat(storage): 文档 JSONL 存储 + 主索引（doc_id→偏移）`

---

## Task 4: 目录元数据 + 存储引擎（含崩溃修复）

**Files:** Create `src/sentidb/storage/catalog.py`、`src/sentidb/storage/engine.py`；Test `tests/test_storage_engine.py`

**接口（精确）：**

```python
# catalog.py
def write_meta(data_dir, *, dim: int, embedding: str) -> dict
def read_meta(data_dir) -> dict            # 缺失 → FileNotFoundError
def ensure_meta(data_dir, *, dim: int | None, embedding: str) -> dict
    # 不存在则用 dim 创建（dim 为 None → ValueError）；存在则校验 dim/embedding 一致，不一致 → ValueError

# engine.py
class StorageEngine:
    def __init__(self, data_dir, *, dim: int | None = None, embedding: str = "unknown",
                 create: bool = False, cache_pages: int = 64) -> None
    def append_document(self, text: str, vector: np.ndarray, source: str,
                        timestamp: float, metadata: dict | None = None) -> int
    def get_document(self, doc_id: int) -> dict
    def get_vector(self, doc_id: int) -> np.ndarray
    def read_all_vectors(self) -> np.ndarray
    def count(self) -> int
    def stats(self) -> dict     # dim/embedding/n_docs/files/cache
    def close(self) -> None
    @property
    def repair_report(self) -> dict   # {"repaired_vectors":n,"repaired_docs":n,"repaired_doc_line":bool}
```

**行为要求：**
- `create=True` 时若目录/文件不存在则创建（并写 `meta.json`）；`create=False` 且目录不存在 → FileNotFoundError。
- **写入顺序固定：先 append 向量、后 append 文档**（spec 13.2）。
- 打开时修复（并把结果记入 `repair_report`，同时 `logging.warning` 输出）：
  - 向量行数 > 文档数 → `segment.truncate(doc_count)`
  - 文档数 > 向量行数 → `docstore.truncate(vector_count)`
  - 文档末行不完整 → 由 `DocStore` 自行截断（标志位透传）
- `stats()` 含 `n_docs`、`dim`、`embedding`、`cache`（来自 PageCache.stats）、`data_dir`、`bytes`（两文件大小）。
- `close()` 关闭两个文件句柄；支持 context manager。

**测试用例：**
- 新建目录 → append 若干 → 重开读取一致；`meta.json` 内容正确。
- 维度不一致：用 dim=4 建，再用 dim=8 打开 → ValueError；embedding 名不一致 → ValueError。
- **崩溃修复三条路径**（手工构造文件状态）：
  1. 向量多一行（模拟崩在两步之间）→ 打开后 `repaired_vectors==1`，count 与文档数一致；
  2. 文档多一行 → `repaired_docs==1`（用 monkeypatch 或手工写文件构造）；
  3. 文档末行半截 → `repaired_doc_line` 为 True 且该行不可见。
- `stats()` 字段完整；`cache_pages` 生效（连续读同页命中率上升）。

**Commit:** `feat(storage): 存储引擎 + 目录元数据 + 崩溃修复`

---

## Task 5: 暴力检索索引（基线）

**Files:** Create `src/sentidb/storage/vector_index.py`；Test `tests/test_vector_index.py`

**接口（精确）：**

```python
class BruteForceIndex:
    def __init__(self, dim: int) -> None
    def build(self, vectors: np.ndarray) -> None      # (n, dim) float32/float64
    def search(self, query: np.ndarray, k: int = 10) -> list[tuple[int, float]]
    def __len__(self) -> int
    @property
    def dim(self) -> int
    def memory_bytes(self) -> int
    @classmethod
    def from_segment(cls, segment, *, limit: int | None = None) -> "BruteForceIndex"
```

**行为要求：**
- 向量**行号即 doc_id**；`search` 返回按余弦相似度降序的 `(doc_id, score)`，`k > n` 时返回 n 条；空索引返回 `[]`。
- 查询向量会做 L2 归一化（索引内向量若已归一化则直接用）；零向量 → ValueError。
- 维度不符 → ValueError；`k ≤ 0` → ValueError。
- 实现用矩阵点积（float32 存储、float64 计算可选），`memory_bytes()` 返回 `n*dim*4`。
- 这是 P5 的对比基线，务必**正确**：测试要与逐条 numpy 参考实现比对（随机数据，`np.allclose`）。

**测试用例：** 与逐条参考实现一致（含并列分数的稳定性）；`k>n`、`k=1`、空索引；
维度/零向量/k≤0 报错；`from_segment` 与直接 build 一致；`memory_bytes` 正确。

**Commit:** `feat(storage): 暴力检索索引（余弦 top-k，P5 基线）`

---

## Task 6: SentiDB 门面

**Files:** Create `src/sentidb/db.py`；Test `tests/test_db.py`

**接口（精确）：**

```python
class SentiDB:
    def __init__(self, data_dir, embedding=None, *, engine=None, create: bool = False,
                 cache_pages: int = 64, embedding_name: str | None = None) -> None
    def add(self, text: str, source: str, timestamp: float,
            metadata: dict | None = None, *, sweep_every: int = 256) -> int
    def import_jsonl(self, path, *, batch_size: int = 32, truncate_chars: int | None = None,
                     progress_every: int = 500, rebuild: bool = True) -> dict
    def rebuild_events(self, *, sweep_every: int = 256) -> int      # 返回事件数
    def search_similar(self, text: str, k: int = 10) -> list[dict]  # {"doc","score"}
    def events(self, status=None) -> list
    def event_detail(self, event_id: int) -> dict
    def stats(self) -> dict
    def close(self) -> None
```

**行为要求：**
- 用 `embedding.dim` 建库（`create=True`）；已有库则不要求 embedding（`rebuild_events`/`search_similar` 才需要）。
- `add`：embed → `engine.append_document` → `engine.add_document`（事件树）→ 按 `sweep_every` 节奏 sweep；返回事件 id。
- `import_jsonl`：用 `sentidb.ingest.pulsescope.load_pulsescope_jsonl` 读入（同一格式），
  分批 embed 后顺序追加；返回 `{"imported":n,"skipped":n,"seconds":x,"docs_per_second":y}`；
  `rebuild=True` 时装载完调用 `rebuild_events()`。
- `rebuild_events`：清空事件引擎，按 doc_id 顺序把**已存向量**重新插入（不再编码），
  每 `sweep_every` 条以当前文档时间戳为 `now` 驱动 sweep，收尾再补一次；返回事件数。
- `search_similar`：embed 查询 → 暴力索引 top-k → 回填文档（返回 dict 列表，含 text/source/timestamp/score）。
- 索引懒加载：首次 search 时构建；`add`/`import` 后标记失效，下次 search 重建。
- 无 embedding 时调用 `add`/`search_similar`/`import_jsonl` → RuntimeError（明确提示需要 embedding）。

**测试用例（用 `KeywordEmbedding` 桩，`tests/conftest.py` 已有）：**
- `add` → 落盘 → 重开（不传 embedding）→ `stats`/`events`/`search_similar`（传 embedding）一致；
- `import_jsonl` 用临时 JSONL（含中文文本）→ 计数正确、`rebuild=False` 时事件数 0；
- `rebuild_events` 幂等且确定性：连续两次重建得到相同事件划分与事件数；
- `search_similar` 返回自身为 top-1（与库内文本完全一致时），`k>n` 不报错；
- 无 embedding 的写操作抛 RuntimeError；
- 维度不匹配的库用不同 dim 的 embedding 打开 → ValueError。

**Commit:** `feat(db): SentiDB 门面（存储 + 事件树重建 + 语义检索）`

---

## Task 7: CLI

**Files:** Create `src/sentidb/cli.py`；Test `tests/test_cli.py`

**子命令（精确）：**

```
python -m sentidb.cli import --data-dir DIR --input FILE.jsonl [--embedding hash|bge]
                           [--max-chars N] [--batch-size N] [--no-rebuild]
python -m sentidb.cli info    --data-dir DIR [--embedding ...]
python -m sentidb.cli search  --data-dir DIR --query "文本" [-k N] [--embedding ...]
python -m sentidb.cli events  --data-dir DIR [--status active] [--min-size N] [--limit N]
python -m sentidb.cli rebuild --data-dir DIR [--sweep-every N] [--embedding ...]
```

**要求：** 输出人类可读的表格/摘要；`info` 显示 n_docs/dim/embedding/文件大小/**缓存命中率**/**修复报告**；
`import` 显示导入条数与吞吐；`search` 显示 doc_id、score、来源、时间、文本片段；
`events` 显示事件 id、状态、规模、时间跨度、代表文本；退出码：成功 0、参数/数据错误 1。

**测试用例（`main(argv)` 形式，便于直接调用）：** 用 `tmp_path` 建库 → CLI import → info → search → events → rebuild
全链路跑通并断言关键输出片段；未知子命令返回非 0；缺 `--input` 报错非 0。

**Commit:** `feat(cli): import/info/search/events/rebuild 子命令`

---

## Task 8: 真实数据验证（P4 出口）

**Files:** Create `scripts/verify_p4_storage.py`、`reports/p4_storage_verification.md`

**步骤：**
1. 用 `data/pulsescope/real_dataset.jsonl`（1460 条）建库（`--max-chars 200`），记录导入耗时与吞吐。
2. `info`：确认 n_docs=1460、dim=512、缓存命中率、修复报告为空。
3. `rebuild`：重放建树，记录耗时与事件数；**再 rebuild 一次**，断言两次事件划分完全一致（确定性）。
4. `search`：用 3 个真实查询（彩礼/世界杯/人工智能）各取 top-5，人工核对语义相关性。
5. **崩溃恢复演练**：手工复制一份库 → 追加半条文档行 + 多出一条向量行 → 重新打开 → 断言修复报告与数据一致性。
6. 把上述数字写进 `reports/p4_storage_verification.md`。

**Commit:** `test(p4): 真实数据存储验证（导入/重建/检索/崩溃恢复）`

---

## 完成定义（P4）

1. 全量测试通过（含真实模型那项）；新增测试覆盖：缓冲池、向量段、文档存储、存储引擎崩溃修复、暴力索引、门面、CLI。
2. 真实数据集 1460 条可导入、可重开、可重建事件树、可语义检索；重建确定性有测试钉住。
3. 崩溃恢复三条路径都有自动化测试，且真实演练过一次。
4. `reports/p4_storage_verification.md` 有实测数字（导入吞吐、重建耗时、命中率、检索样例）。
