# P5 索引对比实验报告：暴力基线 vs 自研 IVF-Flat

> 本报告的每个数字都来自 `scripts/experiment_index.py` 的一次真实运行（脚本 stdout
> 逐字记录 + 脚本直接渲染本文件），**没有估计、没有外推、没有手写**。
> 被跳过的规模、被降配的参数都在「实验设置」一节里显式列出；生成器自检与 σ 扫描
> 也在同一节（它们同样是本次运行的输出）。唯一例外是第 6 节引用的 P4 真实数据指标，
> 那里标注了出处（不是本次运行的数字）。

## 1. 运行环境与命令

| 项 | 值 |
|---|---|
| CPU | AMD Ryzen 7 8845HS w/ Radeon 780M Graphics（16 逻辑核） |
| 内存 | 31.31 GB |
| 操作系统 | Windows-10-10.0.26200-SP0 |
| Python / NumPy | 3.11.0 / 2.4.6 |
| 被测实现 | `BruteForceIndex`（基线） / `IVFIndex`（自研 IVF-Flat，纯 numpy） |
| 簇心来源 | `data/p4_verify/db` —— 1460 × 512 真实 BGE 向量（已 L2 归一化，范数 1.000000~1.000000） |
| 簇状生成参数 | 簇内逐坐标噪声 σ=0.08，簇心容量上限 256 点/簇心，合成簇心池 494 个随机单位方向（真实质心支持上限 373,760 点） |
| 随机种子 | 0 |
| top-k | 10 |
| 开始时间（UTC） | 2026-09-27T02:08:14Z |
| 实测墙钟总耗时 | 262.4 秒（4.4 分钟） |

```powershell
# 工作目录 = 仓库根
python scripts/experiment_index.py --out reports/p5_index_experiments.md --json-out .tmp_task16/p5_run3.json
```

本次实际跑的配置（由命令行回显，不是文档里的默认值）：

```
{
  "scales": [
    10000,
    50000,
    100000,
    500000
  ],
  "distributions": [
    "structured",
    "random"
  ],
  "nlist": 256,
  "nprobes": [
    1,
    4,
    16,
    64
  ],
  "probes_measured": [
    1,
    4,
    16,
    64,
    256
  ],
  "queries_base": 50,
  "queries_large": 20,
  "large_scale_threshold": 100000,
  "large_max_train_points": 50000,
  "large_max_kmeans_iters": 10,
  "top_k": 10,
  "cluster_sigma": 0.08,
  "max_points_per_center": 256,
  "sigma_sweep": [
    0.02,
    0.05,
    0.08,
    0.12,
    0.15,
    0.18
  ],
  "sigma_sweep_scales": [
    50000
  ],
  "skip_large": false,
  "skipped_scales": []
}
```

## 2. 实验设置

**数据生成**（两种分布，同一套接口）：

1. `structured`（**簇状混合**）：从 P4 验收库读 1460 条真实 BGE 向量当
   **簇心**；每条数据 = 随机抽一个簇心 + **逐坐标**高斯噪声
   （σ=0.08），最后 L2 归一化。同一簇内的点方向相近（同一主题）
   但彼此不是近重复：σ 决定簇内散布，簇心决定主题方向。簇心不够用时
   （目标规模 > 1460 × 容量上限 256 =
   373,760）用**随机单位方向**补齐，
   池按最大规模预生成、按前缀取用 ⇒ 各规模的簇心集合是嵌套的。
2. `random`：各维独立高斯采样后归一化 = 球面均匀随机方向 —— 没有簇结构，是 ANN 的
   最坏情况。（这一条与上一版实验**完全一致**，作为对照保持不变。）

**查询集**：与数据**同分布、独立随机流**生成（簇状 = 随机簇心 + 同 σ 噪声；随机 = 均匀
球面单位向量），条数见下表。查询不参与建库，因此 recall 衡量的是「对未见查询」的泛化。

**指标**：`recall@10` = |IVF top-10 ∩ 暴力 top-10| / 10，每个 (规模, 分布) 的暴力真值只算一次；延迟为每条查询单独计时（先预热一次不计时），p95 用 `np.percentile(..., 95)` 线性插值；内存取索引自报的 `memory_bytes()`；IVF 的 nprobe 序列含 `nprobe=nlist=256` 一列作为**等价性自检**（该列 recall 必须恰好为 1.0000，否则说明测量链路有问题）。

**生成器自检（正式测量之前跑；判据不通过则整轮中止，不产出报告）**

| 规模 | 分布 | top-k 距离均值 | top-k 距离 p95 | 随机点对距离 | 距离比 top-k/点对 | top-k 余弦均值 | 随机点对余弦均值 | top-k 同簇心比例 | 随机抽中同簇的概率 | 判据 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 万 | 随机 | 1.3072 | 1.3170 | 1.4129 | 0.925 | 0.1456 | 0.0011 | — | — | 通过 |
| 1 万 | 簇状 | 1.2245 | 1.2602 | 1.3578 | 0.902 | 0.2500 | 0.0773 | 0.370 | 0.00068 | 通过 |
| 50 万 | 随机 | 1.2730 | 1.2822 | 1.4143 | 0.900 | 0.1897 | -0.0006 | — | — | 通过 |
| 50 万 | 簇状 | 1.1617 | 1.1845 | 1.3832 | 0.840 | 0.3250 | 0.0423 | 0.830 | 0.00051 | 通过 |

| 判据（全 PASS 才继续） | 1 万 / 随机 | 1 万 / 簇状 | 50 万 / 随机 | 50 万 / 簇状 |
|---|---|---|---|---|
| top-k 距离明显小于随机点对距离（≤0.98×） | PASS | PASS | PASS | PASS |
| top-k 距离不是随机点对距离的零头（≥0.50×） | PASS | PASS | PASS | PASS |
| top-k 同簇心比例 ≥ 理论上限的一半（上限 = min(1, 每簇心点数 ÷ k)） | — | PASS | — | PASS |
| 簇状数据的 top-k 余弦 ≥1.25× 随机分布 | — | PASS | — | PASS |

判据的依据：随机数据同样能满足「top-k 比随机点对更近」（top-k 是极值样本，天然比平均点对近几个百分点），所以真正能区分「簇状」与「均匀随机」的是最后两条——簇结构必须在近邻统计上明显赢过随机分布，而且不能靠一个簇心的密集复制取胜。

**σ 扫描（在 5 万 规模上，回答「σ 取多大才算簇状」）**

| σ（簇内逐坐标噪声） | 距离比 top-k/点对 | top-k 余弦均值 | top-k 同簇心比例 | recall@10 nprobe=1 | recall@10 nprobe=4 | recall@10 nprobe=16 | recall@10 nprobe=64 |
|---|---|---|---|---|---|---|---|
| σ=0.02 | 0.467 | 0.8432 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| σ=0.05 | 0.781 | 0.4805 | 0.985 | 0.980 | 0.985 | 1.000 | 1.000 |
| σ=0.08 | 0.877 | 0.2909 | 0.820 | 0.600 | 0.745 | 0.900 | 0.975 |
| σ=0.12 | 0.905 | 0.2130 | 0.185 | 0.100 | 0.170 | 0.330 | 0.635 |
| σ=0.15 | 0.909 | 0.1960 | 0.065 | 0.010 | 0.075 | 0.175 | 0.505 |
| σ=0.18 | 0.910 | 0.1873 | 0.025 | 0.010 | 0.040 | 0.165 | 0.430 |
| 随机（参照） | 0.913 | 0.1669 | — | 0.000 | 0.035 | 0.180 | 0.470 |

每个规模的实际配置（含相对文档默认值的降配）：

| 规模 | 分布 | 查询数 | nlist | 训练采样上限 | k-means 迭代上限 | 偏差 |
|---|---|---|---|---|---|---|
| 1 万 | structured | 50 | 256 | 100000 | 25 | 无（用默认值） |
| 5 万 | structured | 50 | 256 | 100000 | 25 | 无（用默认值） |
| 10 万 | structured | 20 | 256 | 50000 | 10 | max_train_points=50000、max_kmeans_iters=10、查询数 20（默认 50） |
| 50 万 | structured | 20 | 256 | 50000 | 10 | max_train_points=50000、max_kmeans_iters=10、查询数 20（默认 50） |
| 1 万 | random | 50 | 256 | 100000 | 25 | 无（用默认值） |
| 5 万 | random | 50 | 256 | 100000 | 25 | 无（用默认值） |
| 10 万 | random | 20 | 256 | 50000 | 10 | max_train_points=50000、max_kmeans_iters=10、查询数 20（默认 50） |
| 50 万 | random | 20 | 256 | 50000 | 10 | max_train_points=50000、max_kmeans_iters=10、查询数 20（默认 50） |

**已知口径与局限（如实列出）**：

- 每种配置只跑一次，没有重复取平均：延迟抖动只在 p95 里体现，不构成置信区间。
- **两种分布都是合成数据，只服务于「规模」这一维**：真实检索质量另有测量（P4 验收评估 `reports/real_data_eval.md`：纯度 0.985 / AMI 0.840，**不是本次运行的数字**），两者不可互相外推。
- 大尺度（≥ 100,000）把查询数降到 20 条、`max_train_points` 降到 50,000、`max_kmeans_iters` 降到 10：这是**为控制总时长而做的降配**，会让大尺度的质心质量略低于小尺度（同 nprobe 的 recall 因此偏保守）。
- 延迟包含实现内部的 float32→float64 提升（`matrix @ float64 查询`），这是两个索引共同的实现属性，不是测量偏差。
- 暴力基线在大尺度上单条查询就是几百毫秒级（见下表），所以「算一次真值 + 测一遍延迟」本身就是本次实验最贵的一步：这不是脚本的缺陷，而正是要测的那个结论（暴力检索在 50 万规模上不可用）。
- IVF 的 `train` 在 50 万规模上被固定种子采样到 50,000 条：采样是 `rng.choice(replace=False)` 后排序，所以同 seed 完全可复现，但**不同规模之间的质心不是同一套**（规模不同 ⇒ 采样不同）。
- 单机、无并发、无后台负载控制；结果只在这台机器上有意义。

## 3. 簇状数据（1460 个真实 BGE 簇心 + σ=0.08 簇内散布）

实测行数：4 个规模（1 万、5 万、10 万、50 万）。

**构建时间与内存**

| 规模 | n | 查询数 | 暴力 build(s) | 暴力内存 | IVF train(s) | └ k-means(s) | IVF add(s) | IVF 合计(s) | IVF 内存 | 内存比 IVF/暴力 | 桶均长 | 桶最长 | 最长/均长 | 簇心数 | └ 合成质心 | 点数/簇心 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 万 | 10,000 | 50 | 0.04 | 19.5 MB | 0.57 | 0.52 | 0.06 | 0.62 | 20.1 MB | 1.030 | 39.1 | 185 | 4.7 | 1,460 | 0 | 6.8 |
| 5 万 | 50,000 | 50 | 0.22 | 97.7 MB | 3.51 | 3.30 | 0.26 | 3.77 | 98.5 MB | 1.009 | 195.3 | 690 | 3.5 | 1,460 | 0 | 34.2 |
| 10 万 | 100,000 | 20 | 0.44 | 195.3 MB | 2.22 | 1.76 | 0.54 | 2.76 | 196.6 MB | 1.006 | 390.6 | 1276 | 3.3 | 1,460 | 0 | 68.5 |
| 50 万 | 500,000 | 20 | 2.18 | 976.6 MB | 3.98 | 1.75 | 2.77 | 6.75 | 980.9 MB | 1.004 | 1953.1 | 6110 | 3.1 | 1,954 | 494 | 255.9 |

**recall@10（相对暴力真值）**

| 规模 | nprobe=1 | nprobe=4 | nprobe=16 | nprobe=64 | nprobe=256（全扫，自检） |
|---|---|---|---|---|---|
| 1 万 | 0.2260 | 0.3780 | 0.6180 | 0.8760 | 1.0000 |
| 5 万 | 0.6120 | 0.7320 | 0.8500 | 0.9760 | 1.0000 |
| 10 万 | 0.7450 | 0.8500 | 0.9050 | 0.9700 | 1.0000 |
| 50 万 | 0.4950 | 0.7450 | 0.8400 | 0.9500 | 1.0000 |

**查询延迟（毫秒，每格 = 均值 / 中位 / p95；查询条数见上一张表）**

| 规模 | 暴力 | nprobe=1 | nprobe=4 | nprobe=16 | nprobe=64 | nprobe=256（全扫，自检） |
|---|---|---|---|---|---|---|
| 1 万 | 12.57 / 12.17 / 16.65 | 0.53 / 0.49 / 0.84 | 0.85 / 0.79 / 1.46 | 2.12 / 2.11 / 2.85 | 6.49 / 6.24 / 8.94 | 20.46 / 19.90 / 26.32 |
| 5 万 | 60.65 / 58.97 / 72.42 | 0.77 / 0.65 / 1.29 | 3.06 / 2.76 / 5.03 | 7.53 / 7.42 / 9.45 | 27.61 / 26.96 / 36.21 | 97.92 / 96.75 / 108.26 |
| 10 万 | 121.17 / 118.14 / 133.83 | 1.16 / 1.08 / 1.94 | 4.07 / 4.03 / 6.01 | 14.93 / 15.05 / 18.31 | 54.48 / 53.46 / 64.68 | 195.95 / 194.42 / 210.08 |
| 50 万 | 630.35 / 628.69 / 652.50 | 4.67 / 4.49 / 7.63 | 20.43 / 20.66 / 27.86 | 78.28 / 81.83 / 97.10 | 287.52 / 296.78 / 318.80 | 1,005.61 / 1,007.23 / 1,029.58 |

**均值延迟加速比（暴力 ÷ IVF，>1 表示 IVF 更快）**

| 规模 | nprobe=1 | nprobe=4 | nprobe=16 | nprobe=64 | nprobe=256 |
|---|---|---|---|---|---|
| 1 万 | 23.9× | 14.7× | 5.9× | 1.9× | 0.61×（更慢） |
| 5 万 | 78.7× | 19.8× | 8.1× | 2.2× | 0.62×（更慢） |
| 10 万 | 104.2× | 29.8× | 8.1× | 2.2× | 0.62×（更慢） |
| 50 万 | 135.1× | 30.9× | 8.1× | 2.2× | 0.63×（更慢） |

## 4. 随机单位向量（ANN 最坏情况）

实测行数：4 个规模（1 万、5 万、10 万、50 万）。

**构建时间与内存**

| 规模 | n | 查询数 | 暴力 build(s) | 暴力内存 | IVF train(s) | └ k-means(s) | IVF add(s) | IVF 合计(s) | IVF 内存 | 内存比 IVF/暴力 | 桶均长 | 桶最长 | 最长/均长 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 万 | 10,000 | 50 | 0.05 | 19.5 MB | 0.27 | 0.23 | 0.06 | 0.33 | 20.1 MB | 1.030 | 39.1 | 54 | 1.4 |
| 5 万 | 50,000 | 50 | 0.23 | 97.7 MB | 3.30 | 3.09 | 0.28 | 3.58 | 98.5 MB | 1.009 | 195.3 | 226 | 1.2 |
| 10 万 | 100,000 | 20 | 0.44 | 195.3 MB | 2.26 | 1.81 | 0.55 | 2.81 | 196.6 MB | 1.006 | 390.6 | 433 | 1.1 |
| 50 万 | 500,000 | 20 | 2.17 | 976.6 MB | 3.99 | 1.73 | 2.81 | 6.80 | 980.9 MB | 1.004 | 1953.1 | 2119 | 1.1 |

**recall@10（相对暴力真值）**

| 规模 | nprobe=1 | nprobe=4 | nprobe=16 | nprobe=64 | nprobe=256（全扫，自检） |
|---|---|---|---|---|---|
| 1 万 | 0.0260 | 0.0580 | 0.2000 | 0.4760 | 1.0000 |
| 5 万 | 0.0040 | 0.0520 | 0.1740 | 0.4920 | 1.0000 |
| 10 万 | 0.0150 | 0.0600 | 0.1650 | 0.4700 | 1.0000 |
| 50 万 | 0.0250 | 0.0500 | 0.1950 | 0.4550 | 1.0000 |

**查询延迟（毫秒，每格 = 均值 / 中位 / p95；查询条数见上一张表）**

| 规模 | 暴力 | nprobe=1 | nprobe=4 | nprobe=16 | nprobe=64 | nprobe=256（全扫，自检） |
|---|---|---|---|---|---|---|
| 1 万 | 12.13 / 12.32 / 13.07 | 0.57 / 0.58 / 0.67 | 0.76 / 0.75 / 0.88 | 1.84 / 1.65 / 2.86 | 5.57 / 5.56 / 6.47 | 20.04 / 19.23 / 25.46 |
| 5 万 | 60.44 / 59.84 / 70.21 | 0.73 / 0.67 / 1.09 | 2.14 / 2.15 / 3.04 | 7.26 / 6.91 / 10.39 | 24.49 / 24.03 / 29.72 | 98.48 / 96.30 / 109.23 |
| 10 万 | 122.64 / 120.39 / 137.57 | 1.04 / 1.05 / 1.27 | 3.83 / 3.56 / 4.81 | 12.27 / 12.35 / 12.88 | 50.68 / 49.23 / 62.17 | 197.22 / 196.93 / 216.68 |
| 50 万 | 638.24 / 629.44 / 713.14 | 4.05 / 3.84 / 5.28 | 15.60 / 15.64 / 16.89 | 60.67 / 59.80 / 64.80 | 241.09 / 241.47 / 251.85 | 976.13 / 976.71 / 998.61 |

**均值延迟加速比（暴力 ÷ IVF，>1 表示 IVF 更快）**

| 规模 | nprobe=1 | nprobe=4 | nprobe=16 | nprobe=64 | nprobe=256 |
|---|---|---|---|---|---|
| 1 万 | 21.4× | 15.9× | 6.6× | 2.2× | 0.61×（更慢） |
| 5 万 | 83.2× | 28.2× | 8.3× | 2.5× | 0.61×（更慢） |
| 10 万 | 118.0× | 32.0× | 10.0× | 2.4× | 0.62×（更慢） |
| 50 万 | 157.5× | 40.9× | 10.5× | 2.6× | 0.65×（更慢） |

## 5. 结论

### 1. IVF 省下多少延迟、代价是多少召回

- **簇状数据（最大规模 50 万，暴力 630.35 ms/条）**：nprobe=1 时 recall@10=0.495、135.1×；nprobe=4 时 recall@10=0.745、30.9×；nprobe=16 时 recall@10=0.840、8.1×；nprobe=64 时 recall@10=0.950、2.2×；nprobe=256 时 recall@10=1.000、0.63×（更慢）。
- 内存代价（簇状数据 50 万）：暴力 976.6 MB，IVF 980.9 MB（1.004×）——IVF 的额外开销只有质心 `nlist·dim·4` 与倒排表 `(n+nlist)·8`，因为桶里存的是 doc_id，向量本身仍然只存一份。
- **随机数据（最大规模 50 万，暴力 638.24 ms/条）**：nprobe=1 时 recall@10=0.025、157.5×；nprobe=4 时 recall@10=0.050、40.9×；nprobe=16 时 recall@10=0.195、10.5×；nprobe=64 时 recall@10=0.455、2.6×；nprobe=256 时 recall@10=1.000、0.65×（更慢）。
- 内存代价（随机数据 50 万）：暴力 976.6 MB，IVF 980.9 MB（1.004×）——IVF 的额外开销只有质心 `nlist·dim·4` 与倒排表 `(n+nlist)·8`，因为桶里存的是 doc_id，向量本身仍然只存一份。

结论的口径：recall 是「与暴力 top-10 的交集比例」，所以「省了 N 倍延迟」永远要连着「丢了哪些真近邻」一起读——小 nprobe 的加速比之所以漂亮，主要来自**只扫了 nprobe/nlist 的向量**，而不是来自任何近似压缩。

### 2. nprobe 是「召回 ↔ 延迟」的唯一旋钮

- 簇状 1 万（recall 跨度最大的一格）：nprobe 1 → 4 → 16 → 64 时 recall@10 = 0.226 → 0.378 → 0.618 → 0.876，均值延迟 0.53 → 0.85 → 2.12 → 6.49 ms（暴力 12.57 ms）。扫的桶数 ×64，延迟涨约 12×，召回增量没有变小（+0.152、+0.240、+0.258）—— 这个规模上每个簇心只摊到 6.8 条数据（见本节的表），一条查询的真近邻并没有全挤在最近的桶里，扫的桶越多才越能把它们成批捞回来；等规模变大、簇内变密之后，这条曲线才会转成「边际收益递减」的形状。
- 随机 5 万（recall 跨度最大的一格）：nprobe 1 → 4 → 16 → 64 时 recall@10 = 0.004 → 0.052 → 0.174 → 0.492，均值延迟 0.73 → 2.14 → 7.26 → 24.49 ms（暴力 60.44 ms）。扫的桶数 ×64，延迟涨约 34×，召回增量反而逐步变大（+0.048、+0.122、+0.318）—— 没有簇可切时，真近邻散落在许多桶里，必须扫到足够多的桶才会成批捞回来，所以这里是「线性延迟换超线性召回」。
- **全扫不是免费的**：簇状 50 万：nprobe=nlist=256 时 recall 恰好 1.0000（与暴力逐条一致，这是不变量），但均值延迟 1,005.61 ms **比暴力还慢**（0.63×（更慢））——多算了一遍质心点积，还要把全部桶的 doc_id 拼起来再按 id 花式索引取向量，等于「用更贵的方式做了同一件事」。这条也解释了为什么 IVF 只能靠**少扫**取胜。

### 3. 簇状数据拿到了预期优势，随机数据没有可用工作点

- 达到 recall@10 ≥ 0.90 所需的最小 nprobe（只报测过的取值）：簇状 —— nprobe=16 —— 10 万；nprobe=64 —— 5 万、50 万；nprobe=256（全扫） —— 1 万；随机 —— nprobe=256（全扫） —— 1 万、5 万、10 万、50 万。下表把两种分布并排放在一起（同一规模、同一 nlist、同一 nprobe 网格，唯一变量是数据的簇结构）：

| 规模 | 簇状 ≥0.90 | 簇状 ≥0.99 | 随机 ≥0.90 | 随机 ≥0.99 |
|---|---|---|---|---|
| 1 万 | nprobe=256 | nprobe=256 | nprobe=256 | nprobe=256 |
| 5 万 | nprobe=64 | nprobe=256 | nprobe=256 | nprobe=256 |
| 10 万 | nprobe=16 | nprobe=256 | nprobe=256 | nprobe=256 |
| 50 万 | nprobe=64 | nprobe=256 | nprobe=256 | nprobe=256 |

- **簇状数据：IVF 的预期优势成立**。最大规模（50 万）上，nprobe=1（只扫 1/256 的桶）拿到 recall@10=0.495、135.1×；存在「召回 ≥0.90 且比暴力快」的工作点：nprobe=64 时 recall@10=0.950、2.2×——**这就是倒排索引该有的形状**：真近邻挤在少数几个桶里，扫一小部分桶就能拿回大部分召回。
- 最大规模下的桶均匀度：簇状最长桶/均长 = 3.1，随机 = 1.1——簇状数据的桶明显不均（有几个「大簇桶」），随机数据几乎完全均匀，这正是「有簇可切 / 无簇可切」的直接形态。
- **随机数据：IVF 不具竞争力（直说）**。在最大规模（50 万）上，本次测过的最能打的一档是 nprobe=64（扫了 64/256 的桶），recall@10 只有 0.455（即 55% 的真近邻被丢掉），换来的加速比是 2.6×；而要把 recall 拉到 0.9 以上，在本次测过的取值里只有全扫（nprobe=256）能做到，那时它比暴力还慢（0.65×（更慢））。 **这是维度灾难，不是实现缺陷**：512 维均匀随机数据上近邻与次近邻的余弦差距极小（见第 2 节生成器自检表里随机分布那一行：随机点对余弦 -0.0006（±0.0434）、而 top-10 的余弦均值也只有 0.1897），倒排索引「选错桶」的概率高到无法用 nprobe 补救。工程结论：**均匀随机高维数据上不要用 IVF**——要么换索引族（图索引 / 量化），要么先做降维。
- 机制：簇状数据是「真实语义簇心 + 簇内散布」，近邻天然挤在一起，k-means 能用少数几个质心覆盖一整个语义簇，查询的真近邻大多落在同一个桶里；随机单位向量在 512 维里近乎两两正交（任意两条的余弦集中在 0 附近、方差极小），**没有簇可切**，真近邻均匀散落在许多桶中，只能靠多扫桶把它们捞回来。换句话说：簇状数据上 IVF 的收益来自「数据本身有结构」，随机数据上 nprobe 小就等于随机丢弃大部分候选。

### 4. 小 N 仍然该用暴力

- 1 万：暴力构建 0.04 秒、内存 19.5 MB；IVF 构建 0.62 秒（其中 train 0.57 秒）、内存 20.1 MB（1.03×）。
- 最快的 IVF 配置（nprobe=1）把均值延迟从暴力 12.57 ms 压到 0.53 ms（23.9×），但代价是 recall@10 从 1.000 掉到 0.226（约 77.4% 的真近邻丢失）；而暴力在这个规模上的绝对延迟只有 12.57 ms —— 对比最大规模（630.35 ms），这个量级本身还不需要优化。
- 判据不是「延迟数字绝对值」，而是「IVF 省下的那点毫秒，值不值得用召回损失 + 构建时间 + 额外内存换」。数据量小（万级）时暴力单条查询本就在毫秒级，省下来的绝对时间对端到端请求（含 BGE 编码，数十毫秒）没有意义。

### 5. 生成器修正：v1 为什么失真、σ 怎么定下来的

- **v1 的规则（σ=0.02「复制种子」）为什么测不出东西**：扫描表里 σ=0.02 那一行就是它的复现（同一套随机流 ⇒ 生成的数据与 v1 逐位相同）——5 万 规模上 recall@10 曲线是 1.000 → 1.000 → 1.000 → 1.000，**最小的 nprobe 就已经是满分**。原因是「同一条种子的副本」彼此余弦≈1（σ=0.02 时簇内散布小到方向几乎没变），查询的 top-10 全是同一份方向的副本，它们必然落在同一个桶里——曲线被数据生成方式压成了一条平线，这半张实验表因此无法刻画 IVF 的近似损失。
- **为什么不是「把 σ 调大就行」**：σ 是**逐坐标**噪声，噪声向量的模长是 σ·√dim —— σ=0.18 时它是簇心模长（1.0）的 4.1 倍，簇心信息直接被淹没。扫描表上能直接看到这个拐点：σ=0.12 的 top-10 余弦 0.2130、同簇心比例 0.185；σ=0.15 的 top-10 余弦 0.1960、同簇心比例 0.065；σ=0.18 的 top-10 余弦 0.1873、同簇心比例 0.025，而随机分布（参照行）的 top-10 余弦只有 0.1669——σ≥0.12 之后簇状数据在近邻统计上已经与随机数据基本重合，用这种 σ 测出来的只会是「随机数据」那一组结论，等于换一种方式让这半张表失效。
- **本次取 σ=0.08**（`--cluster-sigma`）：扫描表里 top-10 余弦 0.2909、同簇心比例 0.820（随机抽中同簇的概率 ≈0.00068），top-10 距离 / 随机点对距离 = 0.877（既不是 v1 那种零头，也没有塌到随机数据的 0.913），recall@10 曲线跨度 0.600 → 0.745 → 0.900 → 0.975——近邻「同主题但不同文」，这正是真实嵌入式数据该有的形状，也是唯一能让 nprobe ↔ recall 取舍可测的形状。
- 生成规则的其余部分：**簇心**取 P4 验收库里的真实 BGE 向量（不足时补随机单位方向，每个簇心最多支撑 256 条），**逐坐标**高斯噪声，最后 L2 归一化（索引本身只按余弦检索，归一化是接口约定）；查询与数据同分布、独立随机流；种子固定 ⇒ 同一命令行永远得到同一份数据。

### 6. 口径与局限（如实列出）

- **两种分布都是合成数据，只用来做「规模」这一维的实验**：它们的近邻结构可控、可复现，适合回答「暴力 vs IVF 的 recall / 延迟 / 构建 / 内存如何随 N 变化」；但它们不是真实语料，不能用来回答「真实检索质量」。真实数据上的质量另有测量：P4 验收评估（`reports/real_data_eval.md`，**不是本次运行的数字**）在阈值 1.1 上得到纯度 0.985 / AMI 0.840 / ARI 0.961——那组数字衡量的是「嵌入 + 聚类/吸收」的语义质量，和本报告衡量的「索引近似损失」是两件事，不要互相外推。
- 簇状数据的簇心容量上限是 `--max-points-per-center=256`：1460 个真实质心 × 上限 = 373,760 点，超过这个规模的部分用随机单位方向质心补齐（各规模实际用到的合成质心数见第 3 节的表）。这条上限是为了避免「规模越大簇越密 ⇒ 近邻越来越像 ⇒ 曲线又变平」；代价是**最大规模的簇心集合里混了随机方向**，解读最大规模时要记住这一点。
- 每种配置只跑一次，没有重复取平均：延迟抖动只在 p95 里体现，不构成置信区间；查询数少（大尺度只有 20 条）时 recall 的粒度是 1/(查询数×k)，相邻规模之间零点零几的差别不该过度解读。
- 大尺度（≥ 100,000）把查询数降到 20 条、max_train_points 降到 50,000、max_kmeans_iters 降到 10：这是为控制总时长做的降配，会让大尺度的质心质量略低于小尺度（同 nprobe 的 recall 因此偏保守）。
- 单机、无并发、无后台负载控制；两个索引共用同一套 numpy/BLAS 路径，结果只在这台机器上有意义。IVF 的 `train` 在大尺度上采样训练集，**不同规模的质心不是同一套**（规模不同 ⇒ 采样不同），所以跨规模比较的是「同一套数据生成规则 + 同一套索引参数」下的趋势，不是同一个索引的缩放。

## 6. 附录：全部原始测量数据（JSON）

下表之外的一切数字（生成耗时、RSS 采样、min/max、桶统计、每格配置）都在这里，供复核与二次分析：

```json
{
  "env": {
    "cpu_model": "AMD Ryzen 7 8845HS w/ Radeon 780M Graphics",
    "cpu_count": 16,
    "memory_bytes": 33618251776,
    "platform": "Windows-10-10.0.26200-SP0",
    "python": "3.11.0",
    "numpy": "2.4.6",
    "seed_db": "data/p4_verify/db",
    "seed_count": 1460,
    "seed_dim": 512,
    "seed_norm_min": 0.9999998807907104,
    "seed_norm_max": 1.0000001192092896,
    "started_at": "2026-09-27T02:08:14Z",
    "seed": 0,
    "top_k": 10,
    "nlist": 256,
    "cluster_sigma": 0.08,
    "max_points_per_center": 256,
    "synthetic_center_pool": 494,
    "support_limit_real_centers": 373760
  },
  "config": {
    "scales": [10000, 50000, 100000, 500000],
    "distributions": ["structured", "random"],
    "nlist": 256,
    "nprobes": [1, 4, 16, 64],
    "probes_measured": [1, 4, 16, 64, 256],
    "queries_base": 50,
    "queries_large": 20,
    "large_scale_threshold": 100000,
    "large_max_train_points": 50000,
    "large_max_kmeans_iters": 10,
    "top_k": 10,
    "cluster_sigma": 0.08,
    "max_points_per_center": 256,
    "sanity_queries": 20,
    "sanity_pair_samples": 4096,
    "sigma_sweep": [0.02, 0.05, 0.08, 0.12, 0.15, 0.18],
    "sigma_sweep_scales": [50000],
    "skip_large": false,
    "skipped_scales": [],
    "command": "python scripts/experiment_index.py --out reports/p5_index_experiments.md --json-out .tmp_task16/p5_run3.json"
  },
  "sanity": [
    {
      "kind": "random",
      "scale": 10000,
      "sigma": 0.08,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": null,
      "top_k_distance_mean": 1.3071870803833008,
      "top_k_distance_p95": 1.3170469999313354,
      "top_k_cosine_mean": 0.14559471879193991,
      "pair_distance_mean": 1.412899136543274,
      "pair_cosine_mean": 0.0011210889788344502,
      "pair_cosine_std": 0.04700853303074837,
      "pair_samples": 4096,
      "distance_ratio": 0.9251807332038879,
      "same_center_share": null,
      "chance_share": null,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true
      },
      "ok": true
    },
    {
      "kind": "structured",
      "scale": 10000,
      "sigma": 0.08,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": 6.8493150684931505,
      "top_k_distance_mean": 1.2244844436645508,
      "top_k_distance_p95": 1.2602006196975708,
      "top_k_cosine_mean": 0.24997758734286762,
      "pair_distance_mean": 1.3577771186828613,
      "pair_cosine_mean": 0.07728832960128784,
      "pair_cosine_std": 0.05290984734892845,
      "pair_samples": 4096,
      "distance_ratio": 0.9018301963806152,
      "same_center_share": 0.37,
      "chance_share": 0.0006849315068493151,
      "same_center_floor": 0.3424657534246575,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true,
        "topk_mostly_same_cluster": true,
        "clustered_nearer_than_random_data": true
      },
      "ok": true,
      "random_top_k_cosine_mean": 0.14559471879193991,
      "cosine_vs_random": 1.7169413109008067,
      "cosine_floor": 0.1819933984899249
    },
    {
      "kind": "random",
      "scale": 500000,
      "sigma": 0.08,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1954,
      "top_k": 10,
      "points_per_center": null,
      "top_k_distance_mean": 1.272985816001892,
      "top_k_distance_p95": 1.2822097539901733,
      "top_k_cosine_mean": 0.18972275303179842,
      "pair_distance_mean": 1.4142858982086182,
      "pair_cosine_mean": -0.0005743129877373576,
      "pair_cosine_std": 0.04344482719898224,
      "pair_samples": 4096,
      "distance_ratio": 0.9000908732414246,
      "same_center_share": null,
      "chance_share": null,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true
      },
      "ok": true
    },
    {
      "kind": "structured",
      "scale": 500000,
      "sigma": 0.08,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1954,
      "top_k": 10,
      "points_per_center": 255.88536335721597,
      "top_k_distance_mean": 1.1617369651794434,
      "top_k_distance_p95": 1.184458613395691,
      "top_k_cosine_mean": 0.3250402868826053,
      "pair_distance_mean": 1.3832216262817383,
      "pair_cosine_mean": 0.042346350848674774,
      "pair_cosine_std": 0.061719391494989395,
      "pair_samples": 4096,
      "distance_ratio": 0.8398776650428772,
      "same_center_share": 0.8299999999999998,
      "chance_share": 0.0005117707267144319,
      "same_center_floor": 0.5,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true,
        "topk_mostly_same_cluster": true,
        "clustered_nearer_than_random_data": true
      },
      "ok": true,
      "random_top_k_cosine_mean": 0.18972275303179842,
      "cosine_vs_random": 1.713238300037355,
      "cosine_floor": 0.23715344128974802
    }
  ],
  "sigma_sweep": [
    {
      "kind": "structured",
      "scale": 50000,
      "sigma": 0.02,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": 34.24657534246575,
      "top_k_distance_mean": 0.559746503829956,
      "top_k_distance_p95": 0.5826449394226074,
      "top_k_cosine_mean": 0.8432478418567823,
      "pair_distance_mean": 1.1983299255371094,
      "pair_cosine_mean": 0.2780652940273285,
      "pair_cosine_std": 0.10017205029726028,
      "pair_samples": 4096,
      "distance_ratio": 0.467105507850647,
      "same_center_share": 1.0,
      "chance_share": 0.0006849315068493151,
      "same_center_floor": 0.5,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": false,
        "topk_mostly_same_cluster": true
      },
      "ok": false,
      "recalls": {
        "1": 1.0,
        "4": 1.0,
        "16": 1.0,
        "64": 1.0
      },
      "sweep_probes": [1, 4, 16, 64]
    },
    {
      "kind": "structured",
      "scale": 50000,
      "sigma": 0.05,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": 34.24657534246575,
      "top_k_distance_mean": 1.0190534591674805,
      "top_k_distance_p95": 1.0552871227264404,
      "top_k_cosine_mean": 0.48047698394144556,
      "pair_distance_mean": 1.3056269884109497,
      "pair_cosine_mean": 0.14645418524742126,
      "pair_cosine_std": 0.0634852945804596,
      "pair_samples": 4096,
      "distance_ratio": 0.7805088758468628,
      "same_center_share": 0.985,
      "chance_share": 0.0006849315068493151,
      "same_center_floor": 0.5,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true,
        "topk_mostly_same_cluster": true
      },
      "ok": true,
      "recalls": {
        "1": 0.9800000000000001,
        "4": 0.985,
        "16": 1.0,
        "64": 1.0
      },
      "sweep_probes": [1, 4, 16, 64]
    },
    {
      "kind": "structured",
      "scale": 50000,
      "sigma": 0.08,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": 34.24657534246575,
      "top_k_distance_mean": 1.1906338930130005,
      "top_k_distance_p95": 1.2292777299880981,
      "top_k_cosine_mean": 0.29089893146517315,
      "pair_distance_mean": 1.3576538562774658,
      "pair_cosine_mean": 0.0777198001742363,
      "pair_cosine_std": 0.04951784759759903,
      "pair_samples": 4096,
      "distance_ratio": 0.8769789934158325,
      "same_center_share": 0.8200000000000001,
      "chance_share": 0.0006849315068493151,
      "same_center_floor": 0.5,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true,
        "topk_mostly_same_cluster": true
      },
      "ok": true,
      "recalls": {
        "1": 0.6,
        "4": 0.745,
        "16": 0.9,
        "64": 0.975
      },
      "sweep_probes": [1, 4, 16, 64]
    },
    {
      "kind": "structured",
      "scale": 50000,
      "sigma": 0.12,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": 34.24657534246575,
      "top_k_distance_mean": 1.2544779777526855,
      "top_k_distance_p95": 1.273828148841858,
      "top_k_cosine_mean": 0.2130158005150817,
      "pair_distance_mean": 1.3856916427612305,
      "pair_cosine_mean": 0.03940179944038391,
      "pair_cosine_std": 0.04501642286777496,
      "pair_samples": 4096,
      "distance_ratio": 0.905308187007904,
      "same_center_share": 0.18500000000000003,
      "chance_share": 0.0006849315068493151,
      "same_center_floor": 0.5,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true,
        "topk_mostly_same_cluster": false
      },
      "ok": false,
      "recalls": {
        "1": 0.10000000000000002,
        "4": 0.17000000000000004,
        "16": 0.32999999999999996,
        "64": 0.635
      },
      "sweep_probes": [1, 4, 16, 64]
    },
    {
      "kind": "structured",
      "scale": 50000,
      "sigma": 0.15,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": 34.24657534246575,
      "top_k_distance_mean": 1.2679859399795532,
      "top_k_distance_p95": 1.2841459512710571,
      "top_k_cosine_mean": 0.19602138001032712,
      "pair_distance_mean": 1.3952243328094482,
      "pair_cosine_mean": 0.026172656565904617,
      "pair_cosine_std": 0.04421855881810188,
      "pair_samples": 4096,
      "distance_ratio": 0.9088043570518494,
      "same_center_share": 0.06500000000000002,
      "chance_share": 0.0006849315068493151,
      "same_center_floor": 0.5,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true,
        "topk_mostly_same_cluster": false
      },
      "ok": false,
      "recalls": {
        "1": 0.01,
        "4": 0.075,
        "16": 0.17500000000000002,
        "64": 0.505
      },
      "sweep_probes": [1, 4, 16, 64]
    },
    {
      "kind": "structured",
      "scale": 50000,
      "sigma": 0.18,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": 34.24657534246575,
      "top_k_distance_mean": 1.2748477458953857,
      "top_k_distance_p95": 1.2894972562789917,
      "top_k_cosine_mean": 0.18731341882521918,
      "pair_distance_mean": 1.4007298946380615,
      "pair_cosine_mean": 0.018485674634575844,
      "pair_cosine_std": 0.043957822024822235,
      "pair_samples": 4096,
      "distance_ratio": 0.91013103723526,
      "same_center_share": 0.025,
      "chance_share": 0.0006849315068493151,
      "same_center_floor": 0.5,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true,
        "topk_mostly_same_cluster": false
      },
      "ok": false,
      "recalls": {
        "1": 0.01,
        "4": 0.039999999999999994,
        "16": 0.16500000000000004,
        "64": 0.43
      },
      "sweep_probes": [1, 4, 16, 64]
    },
    {
      "kind": "random",
      "scale": 50000,
      "sigma": null,
      "n_queries": 20,
      "n_samples": 200,
      "n_centers": 1460,
      "top_k": 10,
      "points_per_center": null,
      "top_k_distance_mean": 1.290765643119812,
      "top_k_distance_p95": 1.3010324239730835,
      "top_k_cosine_mean": 0.16692861938141346,
      "pair_distance_mean": 1.4133034944534302,
      "pair_cosine_mean": 0.0008078601094894111,
      "pair_cosine_std": 0.04367367550730705,
      "pair_samples": 4096,
      "distance_ratio": 0.9132968783378601,
      "same_center_share": null,
      "chance_share": null,
      "checks": {
        "topk_distance_below_random_pair": true,
        "topk_distance_not_near_zero": true
      },
      "ok": true,
      "recalls": {
        "1": 0.0,
        "4": 0.034999999999999996,
        "16": 0.18,
        "64": 0.47000000000000003
      },
      "sweep_probes": [1, 4, 16, 64]
    }
  ],
  "rows": [
    {
      "scale": 10000,
      "distribution": "structured",
      "n_queries": 50,
      "dim": 512,
      "top_k": 10,
      "nlist": 256,
      "nprobes": [1, 4, 16, 64, 256],
      "full_probe": 256,
      "max_train_points": 100000,
      "max_kmeans_iters": 25,
      "cluster_sigma": 0.08,
      "n_centers": 1460,
      "n_synthetic_centers": 0,
      "points_per_center": 6.8493150684931505,
      "gen_seconds": 0.08608100001583807,
      "query_gen_seconds": 0.0008651000098325312,
      "rss_after_data_bytes": 78962688,
      "brute": {
        "build_seconds": 0.043324500002199784,
        "memory_bytes": 20480000,
        "rss_bytes": 99459072,
        "latency": {
          "n": 50,
          "mean_ms": 12.568325999309309,
          "median_ms": 12.174100003903732,
          "p95_ms": 16.646584993577562,
          "min_ms": 9.728800010634586,
          "max_ms": 17.23259998834692
        }
      },
      "ivf": {
        "train_seconds": 0.567000699986238,
        "kmeans_seconds": 0.5201677000150084,
        "add_seconds": 0.055714799993438646,
        "build_seconds": 0.6227154999796767,
        "memory_bytes": 21086336,
        "rss_bytes": 120147968,
        "stats": {
          "nlist": 256,
          "n_vectors": 10000,
          "avg_list_len": 39.0625,
          "max_list_len": 185
        },
        "probes": {
          "1": {
            "recall_at_k": 0.226,
            "latency": {
              "n": 50,
              "mean_ms": 0.5263879988342524,
              "median_ms": 0.48570000217296183,
              "p95_ms": 0.8363999862922354,
              "min_ms": 0.3099000023212284,
              "max_ms": 1.1540999985300004
            },
            "scan_ratio": 0.00390625
          },
          "4": {
            "recall_at_k": 0.3780000000000001,
            "latency": {
              "n": 50,
              "mean_ms": 0.8521759981522337,
              "median_ms": 0.7933500164654106,
              "p95_ms": 1.457675005076453,
              "min_ms": 0.397599971620366,
              "max_ms": 1.7636999837122858
            },
            "scan_ratio": 0.015625
          },
          "16": {
            "recall_at_k": 0.618,
            "latency": {
              "n": 50,
              "mean_ms": 2.124243999714963,
              "median_ms": 2.111399997374974,
              "p95_ms": 2.852729994629044,
              "min_ms": 1.1385000252630562,
              "max_ms": 3.087900026002899
            },
            "scan_ratio": 0.0625
          },
          "64": {
            "recall_at_k": 0.8759999999999999,
            "latency": {
              "n": 50,
              "mean_ms": 6.491888001910411,
              "median_ms": 6.2392499967245385,
              "p95_ms": 8.943250014272051,
              "min_ms": 5.064299999503419,
              "max_ms": 11.242300010053441
            },
            "scan_ratio": 0.25
          },
          "256": {
            "recall_at_k": 1.0,
            "latency": {
              "n": 50,
              "mean_ms": 20.456472001387738,
              "median_ms": 19.898800004739314,
              "p95_ms": 26.317655012826425,
              "min_ms": 17.869200004497543,
              "max_ms": 30.18020000308752
            },
            "scan_ratio": 1.0
          }
        }
      },
      "full_probe_recall": 1.0,
      "full_probe_ok": true
    },
    {
      "scale": 50000,
      "distribution": "structured",
      "n_queries": 50,
      "dim": 512,
      "top_k": 10,
      "nlist": 256,
      "nprobes": [1, 4, 16, 64, 256],
      "full_probe": 256,
      "max_train_points": 100000,
      "max_kmeans_iters": 25,
      "cluster_sigma": 0.08,
      "n_centers": 1460,
      "n_synthetic_centers": 0,
      "points_per_center": 34.24657534246575,
      "gen_seconds": 0.40058200000203215,
      "query_gen_seconds": 0.0006884000031277537,
      "rss_after_data_bytes": 162123776,
      "brute": {
        "build_seconds": 0.2185186999849975,
        "memory_bytes": 102400000,
        "rss_bytes": 264732672,
        "latency": {
          "n": 50,
          "mean_ms": 60.651008001877926,
          "median_ms": 58.968650017050095,
          "p95_ms": 72.41773500427371,
          "min_ms": 53.563900000881404,
          "max_ms": 75.50050001009367
        }
      },
      "ivf": {
        "train_seconds": 3.509411999984877,
        "kmeans_seconds": 3.3032096000097226,
        "add_seconds": 0.264648499985924,
        "build_seconds": 3.774060499970801,
        "memory_bytes": 103326336,
        "rss_bytes": 366329856,
        "stats": {
          "nlist": 256,
          "n_vectors": 50000,
          "avg_list_len": 195.3125,
          "max_list_len": 690
        },
        "probes": {
          "1": {
            "recall_at_k": 0.6120000000000001,
            "latency": {
              "n": 50,
              "mean_ms": 0.7704279996687546,
              "median_ms": 0.6504500051960349,
              "p95_ms": 1.289695010927971,
              "min_ms": 0.31529998523183167,
              "max_ms": 1.8414999940432608
            },
            "scan_ratio": 0.00390625
          },
          "4": {
            "recall_at_k": 0.7319999999999998,
            "latency": {
              "n": 50,
              "mean_ms": 3.05644599837251,
              "median_ms": 2.7612999983830377,
              "p95_ms": 5.031169991707429,
              "min_ms": 1.2946000206284225,
              "max_ms": 6.290099991019815
            },
            "scan_ratio": 0.015625
          },
          "16": {
            "recall_at_k": 0.8499999999999999,
            "latency": {
              "n": 50,
              "mean_ms": 7.534233999904245,
              "median_ms": 7.418349996441975,
              "p95_ms": 9.445939995930528,
              "min_ms": 5.4570999927818775,
              "max_ms": 12.439400015864521
            },
            "scan_ratio": 0.0625
          },
          "64": {
            "recall_at_k": 0.9759999999999998,
            "latency": {
              "n": 50,
              "mean_ms": 27.61209600022994,
              "median_ms": 26.9620000035502,
              "p95_ms": 36.20560998970177,
              "min_ms": 21.326799993403256,
              "max_ms": 41.081199975451455
            },
            "scan_ratio": 0.25
          },
          "256": {
            "recall_at_k": 1.0,
            "latency": {
              "n": 50,
              "mean_ms": 97.91555200121365,
              "median_ms": 96.75229999993462,
              "p95_ms": 108.25933498708764,
              "min_ms": 87.18480000970885,
              "max_ms": 111.04580000392161
            },
            "scan_ratio": 1.0
          }
        }
      },
      "full_probe_recall": 1.0,
      "full_probe_ok": true
    },
    {
      "scale": 100000,
      "distribution": "structured",
      "n_queries": 20,
      "dim": 512,
      "top_k": 10,
      "nlist": 256,
      "nprobes": [1, 4, 16, 64, 256],
      "full_probe": 256,
      "max_train_points": 50000,
      "max_kmeans_iters": 10,
      "cluster_sigma": 0.08,
      "n_centers": 1460,
      "n_synthetic_centers": 0,
      "points_per_center": 68.4931506849315,
      "gen_seconds": 0.795729500008747,
      "query_gen_seconds": 0.0004219000111334026,
      "rss_after_data_bytes": 264957952,
      "brute": {
        "build_seconds": 0.4357728000031784,
        "memory_bytes": 204800000,
        "rss_bytes": 470609920,
        "latency": {
          "n": 20,
          "mean_ms": 121.1746349974419,
          "median_ms": 118.14459998277016,
          "p95_ms": 133.83340000582393,
          "min_ms": 112.49639999005012,
          "max_ms": 141.37830000254326
        }
      },
      "ivf": {
        "train_seconds": 2.2247185000160243,
        "kmeans_seconds": 1.764408100018045,
        "add_seconds": 0.5378735999984201,
        "build_seconds": 2.7625921000144444,
        "memory_bytes": 206126336,
        "rss_bytes": 675143680,
        "stats": {
          "nlist": 256,
          "n_vectors": 100000,
          "avg_list_len": 390.625,
          "max_list_len": 1276
        },
        "probes": {
          "1": {
            "recall_at_k": 0.7450000000000001,
            "latency": {
              "n": 20,
              "mean_ms": 1.162840002507437,
              "median_ms": 1.076799992006272,
              "p95_ms": 1.9395599942072295,
              "min_ms": 0.5749999836552888,
              "max_ms": 1.9882000051438808
            },
            "scan_ratio": 0.00390625
          },
          "4": {
            "recall_at_k": 0.85,
            "latency": {
              "n": 20,
              "mean_ms": 4.068580000603106,
              "median_ms": 4.033300006994978,
              "p95_ms": 6.009134989290033,
              "min_ms": 2.2049999970477074,
              "max_ms": 6.849600002169609
            },
            "scan_ratio": 0.015625
          },
          "16": {
            "recall_at_k": 0.905,
            "latency": {
              "n": 20,
              "mean_ms": 14.933510002447292,
              "median_ms": 15.045349995489232,
              "p95_ms": 18.306884987396188,
              "min_ms": 10.431700007757172,
              "max_ms": 19.984299986390397
            },
            "scan_ratio": 0.0625
          },
          "64": {
            "recall_at_k": 0.9700000000000001,
            "latency": {
              "n": 20,
              "mean_ms": 54.476710001472384,
              "median_ms": 53.46460001601372,
              "p95_ms": 64.68140999495519,
              "min_ms": 42.89789998438209,
              "max_ms": 78.40150000993162
            },
            "scan_ratio": 0.25
          },
          "256": {
            "recall_at_k": 1.0,
            "latency": {
              "n": 20,
              "mean_ms": 195.94674999971176,
              "median_ms": 194.41789999837056,
              "p95_ms": 210.0767200012342,
              "min_ms": 177.1178999915719,
              "max_ms": 213.69280002545565
            },
            "scan_ratio": 1.0
          }
        }
      },
      "full_probe_recall": 1.0,
      "full_probe_ok": true
    },
    {
      "scale": 500000,
      "distribution": "structured",
      "n_queries": 20,
      "dim": 512,
      "top_k": 10,
      "nlist": 256,
      "nprobes": [1, 4, 16, 64, 256],
      "full_probe": 256,
      "max_train_points": 50000,
      "max_kmeans_iters": 10,
      "cluster_sigma": 0.08,
      "n_centers": 1954,
      "n_synthetic_centers": 494,
      "points_per_center": 255.88536335721597,
      "gen_seconds": 4.120118000020739,
      "query_gen_seconds": 0.00047050000284798443,
      "rss_after_data_bytes": 1088815104,
      "brute": {
        "build_seconds": 2.178645600011805,
        "memory_bytes": 1024000000,
        "rss_bytes": 2112839680,
        "latency": {
          "n": 20,
          "mean_ms": 630.3549150004983,
          "median_ms": 628.6939499987056,
          "p95_ms": 652.4965350021375,
          "min_ms": 604.0175000089221,
          "max_ms": 657.3535999923479
        }
      },
      "ivf": {
        "train_seconds": 3.9784176999819465,
        "kmeans_seconds": 1.7483177999965847,
        "add_seconds": 2.7671927000046708,
        "build_seconds": 6.745610399986617,
        "memory_bytes": 1028526336,
        "rss_bytes": 3139801088,
        "stats": {
          "nlist": 256,
          "n_vectors": 500000,
          "avg_list_len": 1953.125,
          "max_list_len": 6110
        },
        "probes": {
          "1": {
            "recall_at_k": 0.495,
            "latency": {
              "n": 20,
              "mean_ms": 4.667360000894405,
              "median_ms": 4.49155000387691,
              "p95_ms": 7.628360006492585,
              "min_ms": 2.462600008584559,
              "max_ms": 8.032299985643476
            },
            "scan_ratio": 0.00390625
          },
          "4": {
            "recall_at_k": 0.745,
            "latency": {
              "n": 20,
              "mean_ms": 20.431795000331476,
              "median_ms": 20.65740000398364,
              "p95_ms": 27.857335015141874,
              "min_ms": 9.755400009453297,
              "max_ms": 31.114600016735494
            },
            "scan_ratio": 0.015625
          },
          "16": {
            "recall_at_k": 0.8400000000000002,
            "latency": {
              "n": 20,
              "mean_ms": 78.28148500120733,
              "median_ms": 81.83250000001863,
              "p95_ms": 97.09854999673553,
              "min_ms": 41.1694000067655,
              "max_ms": 101.11040002084337
            },
            "scan_ratio": 0.0625
          },
          "64": {
            "recall_at_k": 0.95,
            "latency": {
              "n": 20,
              "mean_ms": 287.52309999836143,
              "median_ms": 296.7849500128068,
              "p95_ms": 318.80105499440106,
              "min_ms": 202.1758999908343,
              "max_ms": 322.4861999915447
            },
            "scan_ratio": 0.25
          },
          "256": {
            "recall_at_k": 1.0,
            "latency": {
              "n": 20,
              "mean_ms": 1005.609969998477,
              "median_ms": 1007.2290500102099,
              "p95_ms": 1029.5805099929566,
              "min_ms": 951.1170999903698,
              "max_ms": 1030.48509999644
            },
            "scan_ratio": 1.0
          }
        }
      },
      "full_probe_recall": 1.0,
      "full_probe_ok": true
    },
    {
      "scale": 10000,
      "distribution": "random",
      "n_queries": 50,
      "dim": 512,
      "top_k": 10,
      "nlist": 256,
      "nprobes": [1, 4, 16, 64, 256],
      "full_probe": 256,
      "max_train_points": 100000,
      "max_kmeans_iters": 25,
      "cluster_sigma": null,
      "n_centers": null,
      "n_synthetic_centers": null,
      "points_per_center": null,
      "gen_seconds": 0.07668730002478696,
      "query_gen_seconds": 0.0007358999864663929,
      "rss_after_data_bytes": 79110144,
      "brute": {
        "build_seconds": 0.0488234999938868,
        "memory_bytes": 20480000,
        "rss_bytes": 99684352,
        "latency": {
          "n": 50,
          "mean_ms": 12.129418000695296,
          "median_ms": 12.323400005698204,
          "p95_ms": 13.066714991873596,
          "min_ms": 9.839900012593716,
          "max_ms": 16.71850000275299
        }
      },
      "ivf": {
        "train_seconds": 0.27454969999962486,
        "kmeans_seconds": 0.23045790000469424,
        "add_seconds": 0.05735469999490306,
        "build_seconds": 0.3319043999945279,
        "memory_bytes": 21086336,
        "rss_bytes": 120397824,
        "stats": {
          "nlist": 256,
          "n_vectors": 10000,
          "avg_list_len": 39.0625,
          "max_list_len": 54
        },
        "probes": {
          "1": {
            "recall_at_k": 0.026000000000000002,
            "latency": {
              "n": 50,
              "mean_ms": 0.5655720015056431,
              "median_ms": 0.5792500014649704,
              "p95_ms": 0.6651000076089985,
              "min_ms": 0.39110000943765044,
              "max_ms": 0.7393000123556703
            },
            "scan_ratio": 0.00390625
          },
          "4": {
            "recall_at_k": 0.05800000000000002,
            "latency": {
              "n": 50,
              "mean_ms": 0.7642080023651943,
              "median_ms": 0.7524500106228516,
              "p95_ms": 0.8760750031797215,
              "min_ms": 0.655800016829744,
              "max_ms": 0.9667999984230846
            },
            "scan_ratio": 0.015625
          },
          "16": {
            "recall_at_k": 0.19999999999999993,
            "latency": {
              "n": 50,
              "mean_ms": 1.837924003484659,
              "median_ms": 1.6513500013388693,
              "p95_ms": 2.8627199906622973,
              "min_ms": 1.189300004625693,
              "max_ms": 4.049599985592067
            },
            "scan_ratio": 0.0625
          },
          "64": {
            "recall_at_k": 0.4760000000000001,
            "latency": {
              "n": 50,
              "mean_ms": 5.572077999822795,
              "median_ms": 5.557549986406229,
              "p95_ms": 6.474134999734814,
              "min_ms": 3.9296999748330563,
              "max_ms": 12.370999989798293
            },
            "scan_ratio": 0.25
          },
          "256": {
            "recall_at_k": 1.0,
            "latency": {
              "n": 50,
              "mean_ms": 20.04255599982571,
              "median_ms": 19.232649996411055,
              "p95_ms": 25.45795999030815,
              "min_ms": 16.772600007243454,
              "max_ms": 30.88259999640286
            },
            "scan_ratio": 1.0
          }
        }
      },
      "full_probe_recall": 1.0,
      "full_probe_ok": true
    },
    {
      "scale": 50000,
      "distribution": "random",
      "n_queries": 50,
      "dim": 512,
      "top_k": 10,
      "nlist": 256,
      "nprobes": [1, 4, 16, 64, 256],
      "full_probe": 256,
      "max_train_points": 100000,
      "max_kmeans_iters": 25,
      "cluster_sigma": null,
      "n_centers": null,
      "n_synthetic_centers": null,
      "points_per_center": null,
      "gen_seconds": 0.32194610001170076,
      "query_gen_seconds": 0.000437700015027076,
      "rss_after_data_bytes": 161075200,
      "brute": {
        "build_seconds": 0.2320295000099577,
        "memory_bytes": 102400000,
        "rss_bytes": 264388608,
        "latency": {
          "n": 50,
          "mean_ms": 60.43545000022277,
          "median_ms": 59.836649990756996,
          "p95_ms": 70.20614500506781,
          "min_ms": 53.48599998978898,
          "max_ms": 72.47430001734756
        }
      },
      "ivf": {
        "train_seconds": 3.300109000003431,
        "kmeans_seconds": 3.090816099982476,
        "add_seconds": 0.27681400001165457,
        "build_seconds": 3.5769230000150856,
        "memory_bytes": 103326336,
        "rss_bytes": 369123328,
        "stats": {
          "nlist": 256,
          "n_vectors": 50000,
          "avg_list_len": 195.3125,
          "max_list_len": 226
        },
        "probes": {
          "1": {
            "recall_at_k": 0.004,
            "latency": {
              "n": 50,
              "mean_ms": 0.7263900019461289,
              "median_ms": 0.6688499852316454,
              "p95_ms": 1.0869050092878747,
              "min_ms": 0.44589999015443027,
              "max_ms": 1.6844999918248504
            },
            "scan_ratio": 0.00390625
          },
          "4": {
            "recall_at_k": 0.05200000000000001,
            "latency": {
              "n": 50,
              "mean_ms": 2.1394780016271397,
              "median_ms": 2.153649998945184,
              "p95_ms": 3.039594998699613,
              "min_ms": 1.472600008128211,
              "max_ms": 3.4571999858599156
            },
            "scan_ratio": 0.015625
          },
          "16": {
            "recall_at_k": 0.17399999999999996,
            "latency": {
              "n": 50,
              "mean_ms": 7.264904002076946,
              "median_ms": 6.91100001859013,
              "p95_ms": 10.391864994016942,
              "min_ms": 5.747699993662536,
              "max_ms": 13.387099985266104
            },
            "scan_ratio": 0.0625
          },
          "64": {
            "recall_at_k": 0.4919999999999999,
            "latency": {
              "n": 50,
              "mean_ms": 24.492836000863463,
              "median_ms": 24.026400002185255,
              "p95_ms": 29.71780499210581,
              "min_ms": 20.356400025775656,
              "max_ms": 39.389100013067946
            },
            "scan_ratio": 0.25
          },
          "256": {
            "recall_at_k": 1.0,
            "latency": {
              "n": 50,
              "mean_ms": 98.47632000048179,
              "median_ms": 96.29510001104791,
              "p95_ms": 109.22766498406418,
              "min_ms": 89.06990001560189,
              "max_ms": 119.11390000022948
            },
            "scan_ratio": 1.0
          }
        }
      },
      "full_probe_recall": 1.0,
      "full_probe_ok": true
    },
    {
      "scale": 100000,
      "distribution": "random",
      "n_queries": 20,
      "dim": 512,
      "top_k": 10,
      "nlist": 256,
      "nprobes": [1, 4, 16, 64, 256],
      "full_probe": 256,
      "max_train_points": 50000,
      "max_kmeans_iters": 10,
      "cluster_sigma": null,
      "n_centers": null,
      "n_synthetic_centers": null,
      "points_per_center": null,
      "gen_seconds": 0.6869555000157561,
      "query_gen_seconds": 0.00022620000527240336,
      "rss_after_data_bytes": 264474624,
      "brute": {
        "build_seconds": 0.4439010999922175,
        "memory_bytes": 204800000,
        "rss_bytes": 470994944,
        "latency": {
          "n": 20,
          "mean_ms": 122.64156499877572,
          "median_ms": 120.38624999695458,
          "p95_ms": 137.56724001723342,
          "min_ms": 111.83959999470972,
          "max_ms": 138.25010001892224
        }
      },
      "ivf": {
        "train_seconds": 2.256664799991995,
        "kmeans_seconds": 1.8106711999862455,
        "add_seconds": 0.5487779999966733,
        "build_seconds": 2.8054427999886684,
        "memory_bytes": 206126336,
        "rss_bytes": 675131392,
        "stats": {
          "nlist": 256,
          "n_vectors": 100000,
          "avg_list_len": 390.625,
          "max_list_len": 433
        },
        "probes": {
          "1": {
            "recall_at_k": 0.015000000000000003,
            "latency": {
              "n": 20,
              "mean_ms": 1.0393500022473745,
              "median_ms": 1.048850012011826,
              "p95_ms": 1.2709600094240159,
              "min_ms": 0.7384999771602452,
              "max_ms": 1.2854000087827444
            },
            "scan_ratio": 0.00390625
          },
          "4": {
            "recall_at_k": 0.06,
            "latency": {
              "n": 20,
              "mean_ms": 3.8296400001854636,
              "median_ms": 3.560200013453141,
              "p95_ms": 4.806864987767768,
              "min_ms": 2.8618999931495637,
              "max_ms": 6.265400006668642
            },
            "scan_ratio": 0.015625
          },
          "16": {
            "recall_at_k": 0.16500000000000004,
            "latency": {
              "n": 20,
              "mean_ms": 12.266429993906058,
              "median_ms": 12.354200007393956,
              "p95_ms": 12.884699973801617,
              "min_ms": 10.494499991182238,
              "max_ms": 12.956899998243898
            },
            "scan_ratio": 0.0625
          },
          "64": {
            "recall_at_k": 0.47000000000000003,
            "latency": {
              "n": 20,
              "mean_ms": 50.67618500179378,
              "median_ms": 49.23084999609273,
              "p95_ms": 62.17111498990562,
              "min_ms": 45.924600010039285,
              "max_ms": 66.62690002121963
            },
            "scan_ratio": 0.25
          },
          "256": {
            "recall_at_k": 1.0,
            "latency": {
              "n": 20,
              "mean_ms": 197.21629500127165,
              "median_ms": 196.9253999995999,
              "p95_ms": 216.68201501306612,
              "min_ms": 181.8026999826543,
              "max_ms": 221.65650001261383
            },
            "scan_ratio": 1.0
          }
        }
      },
      "full_probe_recall": 1.0,
      "full_probe_ok": true
    },
    {
      "scale": 500000,
      "distribution": "random",
      "n_queries": 20,
      "dim": 512,
      "top_k": 10,
      "nlist": 256,
      "nprobes": [1, 4, 16, 64, 256],
      "full_probe": 256,
      "max_train_points": 50000,
      "max_kmeans_iters": 10,
      "cluster_sigma": null,
      "n_centers": null,
      "n_synthetic_centers": null,
      "points_per_center": null,
      "gen_seconds": 3.2367365999962203,
      "query_gen_seconds": 0.0004518000059761107,
      "rss_after_data_bytes": 1087528960,
      "brute": {
        "build_seconds": 2.167182299977867,
        "memory_bytes": 1024000000,
        "rss_bytes": 2112032768,
        "latency": {
          "n": 20,
          "mean_ms": 638.2353400011198,
          "median_ms": 629.4438499899115,
          "p95_ms": 713.1365400055074,
          "min_ms": 592.0855999866035,
          "max_ms": 723.8209999923129
        }
      },
      "ivf": {
        "train_seconds": 3.9875252000056207,
        "kmeans_seconds": 1.72578480001539,
        "add_seconds": 2.8141508999979123,
        "build_seconds": 6.801676100003533,
        "memory_bytes": 1028526336,
        "rss_bytes": 3140141056,
        "stats": {
          "nlist": 256,
          "n_vectors": 500000,
          "avg_list_len": 1953.125,
          "max_list_len": 2119
        },
        "probes": {
          "1": {
            "recall_at_k": 0.025,
            "latency": {
              "n": 20,
              "mean_ms": 4.052389996650163,
              "median_ms": 3.843999991659075,
              "p95_ms": 5.281225002545398,
              "min_ms": 3.3568999788258225,
              "max_ms": 5.836500000441447
            },
            "scan_ratio": 0.00390625
          },
          "4": {
            "recall_at_k": 0.049999999999999996,
            "latency": {
              "n": 20,
              "mean_ms": 15.597170002001803,
              "median_ms": 15.6390000047395,
              "p95_ms": 16.886734979925677,
              "min_ms": 13.85439999285154,
              "max_ms": 17.02230001683347
            },
            "scan_ratio": 0.015625
          },
          "16": {
            "recall_at_k": 0.19500000000000006,
            "latency": {
              "n": 20,
              "mean_ms": 60.67353499965975,
              "median_ms": 59.80030000500847,
              "p95_ms": 64.79835000063758,
              "min_ms": 55.57930000941269,
              "max_ms": 73.02630000049248
            },
            "scan_ratio": 0.0625
          },
          "64": {
            "recall_at_k": 0.45499999999999996,
            "latency": {
              "n": 20,
              "mean_ms": 241.0870949999662,
              "median_ms": 241.46794999251142,
              "p95_ms": 251.85206000460312,
              "min_ms": 230.7200999930501,
              "max_ms": 253.55180000769906
            },
            "scan_ratio": 0.25
          },
          "256": {
            "recall_at_k": 1.0,
            "latency": {
              "n": 20,
              "mean_ms": 976.133425005537,
              "median_ms": 976.7050500086043,
              "p95_ms": 998.6098450171994,
              "min_ms": 931.3764000253286,
              "max_ms": 1006.7921000008937
            },
            "scan_ratio": 1.0
          }
        }
      },
      "full_probe_recall": 1.0,
      "full_probe_ok": true
    }
  ],
  "wall_seconds": 262.43809680000413
}
```
