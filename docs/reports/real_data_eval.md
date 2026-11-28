# 真实数据上的事件提取评测与优化

> 用 pulsescope（此前自研的舆情分析项目）的真实数据，评测 SentiDB 内核
> （CF-Tree + EventEngine）的事件提取效果，并据此做了一轮有证据的优化。

## 1. 数据 API 探索结论

pulsescope 的数据 API = 6 个 `PlatformAdapter`（`search(query)` / `hot?()` / `checkCookie?()`），
带 Cookie 登录态抓取。2026-09-23 实测健康度：

| 平台 | Cookie | 关键词搜索 | 热榜 |
|---|---|---|---|
| 知乎 | ✅ 有效（山野雾灯） | ✅ 14 条（含正文/时间/互动量） | ✅ 30 条 |
| B 站 | ✅ 有效（爱吃菠萝八） | ✅ 36~42 条 | ✅ 30 条 |
| 微博 | ✅ 有效（51 条热搜） | ❌ 被重定向到 `login.sina.com.cn`（web 会话失效） | ✅ 51 条 |
| 小红书 | ✅ 已连接 | ❌ API 返回"登录已过期" | — |

**缺口**：原项目只有"报告（Markdown）导出"，没有**原始数据出口**——这正是本次扩展的部分。

## 2. 扩展：新增数据集导出能力

新增（pulsescope 侧）：

- 导出服务（在 pulsescope 自己的仓库里）：把三类数据源统一成 `SentiDoc{text, source, timestamp, metadata}`
  - 归档①：Session JSONL 的 executor 发现项
  - 归档②：SQLite `dashboard_cache` 热榜条目
  - 实时③：调用平台适配器 `search()` / `hot()`
  - 含**容错时间解析**（ISO / epoch 秒 / epoch 毫秒 / `Mon Jun 15 12:34:56 +0800 2026` / 中文相对时间）
- 导出 CLI（在 pulsescope 自己的仓库里）：`--mode archived|live|both --out --queries --platforms`
- API 健康与故障定位探针（同样在 pulsescope 自己的仓库里）

## 3. 复用：SentiDB 侧接入层

`src/sentidb/ingest/pulsescope.py`（12 项测试）：

- `load_pulsescope_jsonl` —— 校验必需字段、容错时间戳、按时间排序，返回 `(docs, report)`
- `merge_datasets` —— 多份导出合并 + 按 (来源, url) 去重
- `truncate_text` —— 向量化前截断（见 §5 优化）
- `describe` —— 数据画像
- CLI：`python -m sentidb.ingest.pulsescope <files...> --out merged.jsonl --max-chars 200`

**真实数据集**：`data/pulsescope/real_dataset.jsonl` —— **1460 条**

| 维度 | 分布 |
|---|---|
| 平台 | 微博 582 / B站 566 / 知乎 311 / 小红书 1 |
| 来源 | 热榜 631 / 发现项 567 / 实时搜索 205 / 实时热榜 57 |
| 时间 | 2024-05-21 ~ 2026-09-23（主密集窗口 2026-06-15~17 共 1115 条） |
| 文本长度 | 中位 57 字，最长 3327 字 |

两个评测窗口：

- **爆发窗口**：2026-06-15 ~ 06-18，1115 条（真实舆情爆发期，3 天）
- **实时窗口**：2026-09-23，209 条（当日抓取，标签干净：彩礼/世界杯/AI/高考 × 知乎/B站）

## 4. 评测方法

弱标签 = 数据源自带的查询/话题字段，经粗粒度归并成主题（彩礼 / 世界杯 / AI / 高考）。
指标：**纯度 purity**（每个事件内主导主题占比的加权平均）、**AMI / ARI**
（调整互信息 / 兰德指数，与 `twitter-incremental-clustering` 论文一致的事件检测指标）。

- 复现：`python scripts/eval_real_events.py ...` / `python scripts/eval_grid.py ...`
- Embedding：BGE-small-zh-v1.5（CPU），文本截断 200 字
- `sweep` 关闭（`sweep_every=0`）以隔离聚类本身的质量

> **引用下面任何一张表时都要连同 `sweep` 状态一起给。** 事件合并只发生在 `sweep()` 里，
> 而 `replay` 只在 `sweep_every > 0` 时驱动 sweep；所以：
>
> | 小节 | sweep | 复现命令必须带 |
> |---|---|---|
> | §5.1 阈值扫描、§5.2 塌缩、§5.3 截断、§5.4 `absorb_radius` | **关** | （默认） |
> | §5.5 合并距离 | **开** | `--sweep` |
>
> 不带 `--sweep` 时 `merge_distance` 给多少结果都**逐字相同**（实测 0.05 与 0.90 都是
> 1108 个事件），带 `--sweep` 才有区别（1108 vs 1077）。两组合并对比是可复现的，
> 但前提是命令写全。

## 5. 评测结果与优化

### 5.1 阈值扫描（爆发窗口 1115 条）

| threshold | 事件数 | 纯度 | AMI | ARI | 最大事件 |
|---|---|---|---|---|---|
| 0.9 | 489 | 0.996 | 0.525 | 0.484 | 258 |
| 1.0 | 381 | 0.985 | 0.710 | 0.922 | 410 |
| **1.1** | 271 | **0.985** | **0.840** | **0.961** | 398 |
| 1.15 | 148 | 0.985 | 0.643 | 0.544 | 272 |
| 1.2 | **1** | 0.715 | 0** | 0** | 1115 |

threshold=1.1 时的事件质量可直接核对：**事件 48 = 398 条，其中彩礼×385**
（跨微博/知乎/B站正确合并成同一个事件）；事件 85 = 82 条，世界杯×77。

### 5.2 塌缩：RMS 稀释的"失控"（阈值 ≥1.2）

`threshold ≥ 1.2` 时整棵树塌成 **1 个事件**、AMI 归零。原因正是 spec §10 第 17 条记录的
**RMS 直径稀释**：大簇吞掉异簇点后直径几乎不增长，于是继续吞，形成正反馈。

### 5.3 优化一：文本截断（已落地到接入层）

| 配置（实时窗口 209 条） | 事件数 | 纯度 | AMI | ARI | ms/条 |
|---|---|---|---|---|---|
| 全文 @1.0 | 69 | 0.868 | 0.633 | 0.603 | 21.0 |
| **200 字 @1.0** | 66 | **0.888** | **0.683** | 0.677 | **12.0** |
| 100 字 @1.0 | 69 | 0.895 | 0.668 | 0.652 | 9.2 |
| 50 字 @1.0 | 64 | 0.882 | 0.614 | 0.627 | 5.8 |

B 站简介/知乎长答动辄上千字，会稀释主题信号。**截断到 200 字：纯度 +2pt、AMI +5pt、耗时减半。**

### 5.4 优化二：新增 `absorb_radius` 硬半径（已落地到内核）

给吸收判定加了一个**不被规模稀释**的判据：除 RMS 直径外，再要求"新点到簇质心的距离 ≤ absorb_radius"。
默认 `None`（关闭，保持既有行为）；网格实验结果：

| threshold | absorb_radius | 事件数 | 纯度 | AMI | ARI |
|---|---|---|---|---|---|
| 1.05 | — | 332 | 0.976 | 0.742 | 0.922 |
| 1.05 | **1.0** | 315 | **0.991** | **0.806** | **0.953** |
| 1.10 | — | 271 | 0.985 | **0.840** | **0.961** |
| 1.20 | — | **1**（塌缩） | 0.715 | 0.000 | 0.000 |
| 1.20 | **1.0** | **23** | 0.878 | 0.561 | 0.598 |

- **防止塌缩**：`1.2` 从"1 个事件、AMI=0"变成"23 个事件、纯度 0.88"。
- **提升低阈值区间的质量**：`1.05` 时纯度 0.976→0.991、AMI 0.742→0.806（挡住被稀释误吸收的异簇点）。
- **让崩溃区间阈值不敏感**：实时窗口下 `r=0.8` 时，threshold 1.0/1.1/1.2/1.3 全部稳定在
  122 个事件、纯度 0.993——工程上更安全。
- **诚实的负结果**：在小数据集的最优点上它是惰性的甚至略负（实时窗口 @1.1：AMI 0.754 → 0.494）。
  簇还小的时候稀释不显著，此时不该开半径。**结论：作为"宽度阈值下的保险"，而不是默认开启。**

### 5.5 优化三：合并距离必须远小于阈值（参数指引）

> **本节实验的 `sweep` 是打开的**（合并只在 sweep 里发生，关掉时 `merge_distance` 完全不生效）。
> 复现命令见 §6 第 3) 步带 `--sweep` 的那一条。

`sweep` 的事件合并按**质心距离**触发。真实数据扫描（threshold=1.1，爆发窗口）：

| merge_distance | 事件数 | 纯度 | AMI | ARI | 最大事件 |
|---|---|---|---|---|---|
| 0.25（默认） | 271 | 0.985 | 0.840 | 0.961 | 398 |
| 0.30 / 0.35 | 271 | 0.985 | 0.840 | 0.961 | 398（仍未触发） |
| **0.40** | 270 | 0.985 | **0.848** | **0.962** | 398 |
| 0.45 | 265 | 0.902 | 0.783 | 0.913 | 398 |
| 0.60 | 250 | 0.737 | 0.094 | 0.085 | **807** |
| 0.90 | 13 | 0.715 | 0.000 | 0.000 | 1103 |
| ≥1.2 | 1 | 0.715 | 0.000 | 0.000 | 1115 |

结论：在 BGE 单位向量空间里，**merge_distance 必须远小于 threshold**；
`0.40`（≈ 质心 cos ≥0.92 才合并）有微弱正收益，`≥0.45` 起开始吞并不同事件，
`≥0.6` 会造成灾难性的巨型事件。默认 `0.25` 安全但基本惰性——想要清理碎片就调到 0.4，
不要更大。**这条经验已写进 README 的推荐配置。**

### 5.6 推荐配置

| 场景 | 文本 | threshold | absorb_radius | merge_distance | 预期 |
|---|---|---|---|---|---|
| 密集爆发期（推荐） | 截断 200 字 | 1.05 ~ 1.1 | 1.0（保险） | 0.4（或默认 0.25 关闭合并） | 纯度 ≈0.99，AMI ≈0.81~0.85（爆发窗口） |
| 小规模/当日 | 截断 200 字 | 1.0 ~ 1.1 | 关闭 | 默认 | 纯度 0.74~0.89，AMI 0.68~0.75 |
| 想要更细的事件粒度 | 截断 100 字 | 0.9 | 关闭 | 默认 | 纯度 ≈1.0，事件数多、单例多 |
| 宽阈值（≥1.2）| 截断 200 字 | 1.2 | **1.0 必开** | 默认 | 防塌缩：1 个事件 → 23 个事件 |

## 6. 复现命令

```powershell
# 1) 导出真实数据（pulsescope 侧）
cd D:\thinking\数据库\pulsescope
npx tsx --env-file=.env.local scripts/export-dataset.ts --mode archived --out "D:\thinking\数据库\data\pulsescope\archived.jsonl"
npx tsx --env-file=.env.local scripts/export-dataset.ts --mode live --out "D:\thinking\数据库\data\pulsescope\live.jsonl" --queries "彩礼,世界杯,人工智能,高考" --platforms zhihu,bilibili

# 2) 合并 + 截断（SentiDB 侧）
cd D:\thinking\数据库
python -m sentidb.ingest.pulsescope data/pulsescope/archived.jsonl data/pulsescope/live.jsonl --out data/pulsescope/real_dataset.jsonl --max-chars 200

# 3) 评测（AMI/ARI 需要 scikit-learn：pip install -e ".[eval]"）
#    a) 聚类本身的质量：sweep 关闭（与 §5.1~§5.4 对应）
python scripts/eval_real_events.py --start 2026-06-15 --end 2026-06-18 --thresholds 1.0,1.1 --max-chars 200 --out reports/eval_june_burst.md
python scripts/eval_grid.py --start 2026-06-15 --end 2026-06-18 --thresholds 1.05,1.1,1.2 --radii none,1.0 --max-chars 200 --out reports/grid_june.md
#    b) 事件合并（§5.5）**必须**加 --sweep，否则 --merge-distance 不生效
python scripts/eval_real_events.py --start 2026-06-15 --end 2026-06-18 --thresholds 1.1 --max-chars 200 `
  --sweep --merge-distance 0.25,0.30,0.35,0.40,0.45,0.60,0.90 --out reports/merge_june.md
```
