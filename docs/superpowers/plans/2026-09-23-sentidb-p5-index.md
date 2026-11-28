# SentiDB P5 实现计划：自研 IVF-Flat 索引 + 对比实验

> 逐任务执行；每批由实现者子代理实现 + 测试，再由独立审查复核。

**Goal:** 实现自研 IVF-Flat 近似最近邻索引，接入 `SentiDB` 检索路径，并产出报告核心实验：
不同数据规模下「暴力基线 vs IVF（不同 nprobe）」的 **recall@10 / 查询延迟 / 构建时间 / 内存** 曲线。

**Architecture:** `src/sentidb/storage/ivf_index.py`（k-means 粗量化 + 倒排桶 + nprobe 扫描），
与既有 `BruteForceIndex` 同接口（`build/search/from_segment`），可作为检索后端的可替换实现。

**关键正确性锚点：** `nprobe == nlist` 时 IVF 必须与暴力检索**结果完全一致**（同一排序），
这是最强的不变量测试；小 nprobe 时用 recall@k 量化近似损失。

---

## Task 1: IVF-Flat 索引

**Files:** Create `src/sentidb/storage/ivf_index.py`；Test `tests/test_ivf_index.py`

**接口（精确）：**

```python
class IVFIndex:
    def __init__(self, dim: int, nlist: int = 256, nprobe: int = 8, seed: int = 0,
                 max_kmeans_iters: int = 25, max_train_points: int = 100_000) -> None
    def train(self, vectors: np.ndarray) -> None          # k-means 求 nlist 个质心
    def add(self, vectors: np.ndarray) -> None            # 分配到最近质心的倒排桶，行号=doc_id
    def search(self, query: np.ndarray, k: int = 10) -> list[tuple[int, float]]
    def search_batch(self, queries: np.ndarray, k: int = 10) -> list[list[tuple[int, float]]]
    @property
    def dim(self) -> int
    @property
    def nlist(self) -> int
    @property
    def nprobe(self) -> int            # 可写：搜索时扫描的桶数（1..nlist）
    def __len__(self) -> int
    def memory_bytes(self) -> int
    def stats(self) -> dict            # nlist/nprobe/n_vectors/avg_list_len/max_list_len/train_seconds/memory_bytes
    @classmethod
    def from_vectors(cls, vectors: np.ndarray, *, nlist: int = 256, nprobe: int = 8,
                     seed: int = 0) -> "IVFIndex"
```

**行为要求：**
- 向量视为已 L2 归一化（与 `BruteForceIndex` 一致）；查询归一化；零向量/维度不符/`k<=0`/`nlist<1`/`nprobe` 越界 → ValueError。
- 未 `train` 就 `add`/`search` → RuntimeError（明确提示）。
- k-means：用 `max_train_points` 采样训练（默认 10 万，超出则固定种子随机采样）；空桶允许存在。
- `search`：算查询到 nlist 个质心的距离 → 取最近 `nprobe` 个桶 → 桶内精扫 → 合并 top-k（分数降序、同分按 doc_id 升序，与暴力索引一致）。
- `search_batch`：批量查询复用同一套逻辑（可逐条循环，保证与 `search` 结果一致）。
- `memory_bytes()`：向量本体 `n*dim*4` + 质心 `nlist*dim*4` + 倒排表索引（int64）估算。
- 哈希/随机性：`seed` 固定时构建结果**可复现**（同数据两次 train+add → 相同桶分配）。

**测试（`tests/test_ivf_index.py`）：**
1. **`nprobe == nlist` 与暴力索引结果完全一致**（随机 500×32、10 次查询、k=10，逐位置比对 doc_id 与分数）。
2. `nprobe=1` 的 recall@10 ≥ 0.3（随机数据下界，防"实现退化成只看一个桶却完全错"）；`nprobe` 增大 recall 单调不减（统计上，用多查询平均）。
3. 未训练报错、越界参数报错、空索引返回 `[]`、`k>n` 不报错。
4. 可复现性：同 seed 两次构建 → 桶分配一致（比较 `stats()` 与若干查询结果）。
5. `from_vectors` 与手工 `train+add` 一致；`stats()` 字段完整且 `avg_list_len*nlist ≈ n`。
6. 与暴力索引的分数偏差 ≤ 1e-6（同一向量集、`nprobe=nlist`）。

**Commit:** `feat(storage): 自研 IVF-Flat 索引（k-means 粗量化 + nprobe 扫描）`

---

## Task 2: 接入 SentiDB 检索路径

**Files:** Modify `src/sentidb/db.py`、`src/sentidb/cli.py`；Test 追加到 `tests/test_db.py`、`tests/test_cli.py`

**要求：**
- `SentiDB.search_similar(text, k=10, *, backend: str = "brute", nlist=256, nprobe=8)`：
  `backend="ivf"` 时用 IVF（懒构建 + 缓存 + 写后失效），`"brute"` 用暴力基线；两者返回结构一致。
- `SentiDB.stats()` 增加 `index_backend` 与 IVF 的 `stats()`（若已构建）。
- CLI `search` 增加 `--backend {brute,ivf}`、`--nlist N`、`--nprobe N`，输出显示 backend 与（IVF 时）nprobe。
- 测试：同一库下 `brute` 与 `ivf(nprobe=nlist)` 的 top-k doc_id 序列一致；`ivf` 在写后失效并重建；CLI 传参生效。

**Commit:** `feat(db): 检索后端可切换（brute / ivf）`

---

## Task 3: 对比实验脚本与报告

**Files:** Create `scripts/experiment_index.py`、`reports/p5_index_experiments.md`

**实验设计（必须产生可复现的数字）：**
- 规模：1 万 / 5 万 / 10 万 / 50 万（`--scales` 可配，默认全跑，50 万可 `--skip-large` 跳过）。
- 数据两种：
  1. **结构化**：真实 1460 条向量（从 `data/p4_verify/db` 读，若不存在则先用 P4 脚本导入）做种子，
     加高斯噪声（σ=0.02）复制扩展到目标规模，再 L2 归一化 —— 模拟"真实语义流形"。
  2. **随机**：均匀随机单位向量 —— ANN 最坏情况（无簇结构）。
- 指标：构建时间（暴力 build / IVF train+add）、内存、查询延迟（均值/中位/p95，100 次查询）、
  recall@10（相对暴力基线真值），IVF 取 `nprobe ∈ {1, 4, 16, 64}`（且 `nlist=256`）。
- 输出：控制台表格 + 写入 `reports/p5_index_experiments.md`（含每张表的原始数字与结论段落）。
- 结论要点预期：IVF 在小 nprobe 时延迟降 1~2 个数量级、recall 随 nprobe 上升；随机数据比结构化数据更难（同 recall 需更大 nprobe）。

**Commit:** `test(p5): 索引对比实验（recall/延迟/构建/内存，1万~50万）与报告`

---

## 完成定义（P5）

1. IVF 在 `nprobe=nlist` 时与暴力检索结果完全一致（有测试）。
2. `SentiDB`/CLI 可切换检索后端，且写后失效逻辑有测试。
3. 实验报告含 1 万~50 万规模的真实数字（recall@10 / 延迟 / 构建 / 内存），两种数据分布各一组。
4. 全量测试通过，无回归。
