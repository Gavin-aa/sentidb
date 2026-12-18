"""代价模型：把一个执行计划换算成"估计延迟 + 估计召回"。

**为什么向量库的代价模型必须是二维的**：关系库里"用不用索引"只影响速度；这里不一样——向量
索引是**近似**的，选计划同时决定"算多久"和"能拿回多少真正该拿回的文档"。所以代价不是一
个数，而是一个点 `(估计延迟 ms, 估计召回)`，选择规则在平面上做（见 `plan.choose`）。

**两条链，别混**：生产只用 `hybrid_score_costs()`（关系先/向量先的选路）；`estimate`、
`candidates`、召回曲线与 `plan.choose` 是保留的**离线顾问模型**，原消费方第一代文档库
及其 `sentidb.query` 执行器已于 2026-12-18 删除。离线数字是实验档案与标定依据，不是
当前多模型库会执行 IVF 的声明。

**每个常数的出处只有三个，都写在下面对应的注释里**：`docs/reports/p5_index_experiments.md`
（2 分布 × 4 规模 × 5 nprobe 的真实测量）：每向量扫描成本、IVF 的每查询固定开销与每向量成本、
recall↔scan_ratio 曲线；线 1 计划 Task 11 的一次实测：全库掩码的每文档成本；
`docs/reports/p8_optimizer_experiments.md`（12000 条合成库上的计划选择实验）：`pre` 路径的
**全库顺序读**与**打分内核每向量成本**——它是"模型把 `pre` 与 `post` 当同一条路"这个错的修正。

凡**不是**实测的地方都标了近似/外推，并写明误差方向——一个说得出"我在哪里会错"的模型，比
一个看起来精确但说不出来处的模型安全得多。
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from numbers import Integral

# 2026-12-18：第一代文档库执行器 `sentidb.query` 已删除。生产路径只用
# `hybrid_score_costs()`；下面的常量与校验小函数保留在本模块，供离线计划估算与
# 其回归测试使用。计划空间里的后端与过滤模式不含 "auto"：那是查询参数的取值，
# 由调用方解析后传入具体模式。离线估算不再声称与某个现役执行器同步。

# ---- 离线计划模型的取值契约 ----

# 后过滤最多翻几轮。保留为模型输入：轮数是离线估计的假设，4 轮 = 最多放大 8 倍候选。
POST_ROUNDS = 4

#: 离线计划空间支持的过滤模式（post = 先取候选再过滤，pre = 先过滤再打分）。
PLAN_FILTER_MODES = ("post", "pre")
PLAN_BACKENDS = ("brute", "ivf")


def _positive_int(value, name: str) -> int:
    """校验 ≥1 的整数；bool 是 int 的子类，须单独拒绝，错误信息带参数名。"""
    if not isinstance(value, Integral) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{name} 必须为 ≥1 的整数，收到 {value!r}")
    return int(value)

# ---- 标定常数 ----

# 暴力扫描：每向量的"点积 + 排序"成本。P5 报告 8 次测量（2 分布 × 4 规模）的
# `brute.latency.mean_ms / n` 落在 1.0646 ~ 1.1292 µs，均值 1.0963 → 取 1.10。
# 模型 `ms = BRUTE_MS_PER_VEC × 行数` 对那 8 个点的最大相对误差 **3.3%**。
# 注意这是**外推**：本项目演示库是千条级，而 P5 最小规模是 1 万——但暴力扫描的成本
# 正比于行数（一次点积 + 一次排序），线性外推到更小的 N 是这份模型里最安全的一段。
#
# **重跑之后的实测漂移（G39 的处置，Task 16）**：同一条命令在**同一台机器**上重跑三轮
# （2026-09-27，scripts/experiment_index.py），这个量是 **1.0963 / 1.2329 / 1.2183 /
# 1.2334 µs**（HEAD 那一轮 + 三轮重跑），逐行最坏偏差 3.3% ~ 13.8%。也就是说"这台机器
# 换一天跑"就有 ~10% 的量级，而**常数保持 1.10 不变**（偏差是机器的，不是模型的）。
# 测试的容差因此按"实测跨轮极差 × 1.5"放到 **20%**（见 `tests/test_optimizer_cost.py`
# 上半部分那张表）：它仍然挡得住 2× / 0.5× / 0 / 负号 / 换成别的常数，挡不住 30% 以内
# 的偏差——那正是漂移本身的量级。**不要**为了让它更紧去改判据，也**不要**为了让它绿去
# 改这个常数（要改常数得有一次新的、同相位的标定）。
BRUTE_MS_PER_VEC = 1.10e-3

# IVF 检索的**每个建索引的段**各付一次的固定开销（算 nlist 个质心点积 + 拼桶 + 花式索引取
# 向量）：由 P5 每行"nprobe=1 与 nprobe=nlist 两点"解出的截距，在 n ≤ 10 万的 6 行里落在
# **0.270 ~ 0.364 ms**。这是**实测**；"分段之后每段各付一次"是从它直接推出来的**结构外推，
# 不是新测量**（P5 跑的是"一整库一个索引"；每段都小于单段规模 ⇒ 质心更少、缓存更友好，所以
# 这个乘数**可能略微高估**）。
#
# **重跑之后的实测漂移（G39）**：同一个两点解在三轮重跑里给出 0.1543 ~ 0.4225 / 0.1130 ~
# 0.4469 / 0.2700 ~ 0.4892 ms，与 0.30 的中位偏差 2.1% ~ 24.8%，**并集跨了 4 倍**。这不是
# 常数错了，是这个估计量的性质（"两个相近数之差"，被减数只有被减项的 2 ~ 6 倍）。所以常数
# **保持 0.30**，测试改成"落在多轮实测的信封 `[0.10, 0.50] ms` 里"，并如实写明分辨力上限：
# 0 / 负 / 0.9 / 换错常数会死，**2 倍偏低（0.15）活得下来**——那是实验本身的不确定度。
# G39 建议过改用五点最小二乘，那个估计量的截距区间是 0.27 ~ 2.29 ms（更散），所以没换。
#
# 方向：加进 `n_index_segments` 这一项**修正一个已知的低估**（改造前按"一次查询付一次"计价，
# 47 段时少算 46 × 0.30 ≈ 13.8 ms），方向是**往上抬 IVF**，而安全方向也跟着变好：一个被高估
# 的 IVF 只会输给暴力（更慢但召回 1.0）。**只有会建索引的段才付这笔钱**（存活行数 <
# `IVF_MIN_ROWS` 的小段走暴力，见 `segments_worth_indexing`）。
#
# **一条方向性结论**：这一项**翻不动** IVF 与暴力之间的胜负——每个建索引的段少扫
# `0.75 × 1024 × 1.10e-3 = 0.8448 ms` 的暴力钱，而它最多只加 `0.30 ms`（`64/256` 是计划空间里
# 最大的非满探测比值）。所以它修正的是**绝对估计值**，不是相对次序。
IVF_FIXED_MS = 0.30

# **每扫一段**各付一次的执行开销——**两个后端都付、每查询只付一次**（G95：不再乘轮数）。
#
# ## 出处（2026-09-27 收尾轮重新标定，scripts/measure_residency.py）
#
# 上一次这个常数取 **1.1**（p9 的"逐段增量" 1.1 ~ 4.8 ms/段，两点解截距之差），收尾轮把它
# 推翻了两次：scripts/measure_rounds.py 在同一份 p8 库上量到"打分之外"只有 0.058 ms/段
# （**19 倍**的差）；驻留实验（12000 行 × 512 维，封存阈值 2048/1024/512/256/128 ⇒
# 7/13/25/48/95 段）分开扫两个自变量，发现**页缓存不是那个自变量**：8 MB / 512 MB / 8 GB
# 三档逐格几乎相同（极差 ≤ 1.40× 且方向随机），因为这条路上根本没有页缓存——向量一律由
# 引擎逐条读入（`read_raw()` 的 seek+read，"顺序读、**绕过页缓存**"），resident 档连文件都不碰。
# 页大小按 `page_vectors × dim × 4` 算（512 维下一页是 64 × 512 × 4 = 128 KB，64 页 = **8 MB**）。
#
# `_segment_candidates` 里**没有正比于段数的项**：只改段数时 `candidates_ms` 的斜率是
# **−0.08 ~ −0.21 ms/段**（更细的段反而略便宜），0.058 那个读数不是这笔钱的所在地。真正随
# 段数线性增长的是**每次查询取一次段表快照**：量 `db.storage.segments()`（每段要取一次
# `count()` 与一次墓碑 bitset 才能报出 `live`）在 7 / 13 / 25 / 48 / 95 段上是 **4.07 / 5.97 /
# 15.15 / 29.68 / 52.45 ms**，斜率 **0.560 ms/段**、截距 0.41 ms（段数外推到 0 时它消失）；
# `query_ms − Σ candidates_ms` 这条独立读数给出 **0.55 ms/段**（两个估计量差 2%）。**它只付
# 一次**（快照在 `query()` 里取一次、一路带给选计划与 `_postfilter`），所以旧模型的
# `scan_ms × rounds` 结构是错的。
#
# ## 两轮读数（**常数按第一轮取，第二轮只记不动**——G39：不追机器）
#
# 段表快照斜率：收尾轮 **0.409 ms/段**（截距 −0.08），复评后重跑 0.560（截距 0.41），比值
# 1.37×；两点差分 0.44 → 0.55。裸 numpy 地板 1.024 → 1.183 ms 是机器标尺（1.16×），本轮
# `query` 自身极差 1.19 ~ 1.50× ⇒ 1.37× 分不出机器与机制，所以**没有重新标定**（改了要连带
# 重跑 p8 报告与消融，而它对**选计划是 no-op**）。取 **0.41**（第一轮直接量到的那个机制；
# 同一轮的另一个估计量 0.44 在同一档噪声内）。
#
# ## 误差方向（三条）
#
# * `n_scanned_segments` 是**本次扫的段数**，快照收的是**全表**：本项目当前只有 `strong` /
#   `eventual` 两档（差 ≤ 1 段），将来若出现"按区间跳段"，这一项会**低估**。
# * 它是每段的 **Python / 墓碑**开销，不是每段的向量字节开销：所以对段**大小**不敏感（实测
#   64 行的段与 2048 行的段同价），对**段数**敏感。与 `IVF_FIXED_MS` 分工明确——那一笔是
#   "这一段建了 IVF、查询要走一遍质心"，这一笔是"这一段在段表里、每次查询要报一次存活数"。
# * 有一条真实的"重读"代价本项**没有覆盖**：把 `backend` 钉成 `brute` 而段又够格建 IVF 时，
#   执行器走 `db._brute_group` → `storage.vectors_of` → `read_all()`，**每次调用把整段重读
#   一遍**。实测（同一份库、同一段数）：1024 行/段上 `backend=brute` 的 `candidates_ms`
#   **59.5 ms** 对 `backend=ivf` 的 **21.3 ms**（2.8×）。这一笔正比于**段字节数**、且每轮都
#   付，本模型里没有它 ⇒ 方向是"对『大数据段上钉死暴力后端』低估"。
SEGMENT_SCAN_MS = 0.41

# **每次查询**固定要付、与选了哪个计划无关的那一笔：选计划本身、结果物化、
# `statistics()`，以及段表快照里不属于"每段那一笔"的部分。出处与 `SEGMENT_SCAN_MS` 同一次
# 测量（scripts/measure_residency.py 的 `fixed_ms = query_ms − Σ candidates_ms` 减去上面
# 那一项的斜率）。
#
# **第一轮（常数出处，只有 64 页一档）**：7 / 13 / 25 / 48 / 95 段上 `fixed_ms` 是
# 2.44 / 6.86 / 11.04 / 33.67 / 41.25 ms，`SEGMENT_SCAN_MS × 段数` 是 2.9 / 5.3 / 10.3 /
# 19.7 / 39.0 ms——**两者几乎相等**，差（本常数要解释的那部分）在 0 ~ 3 ms 之间（中位
# **1.5 ms**）。**复评后重跑（64 页 = 8 MB 档，`ivf` 后端）**：差是 2.0 / 2.7 / 5.4 / 3.5 /
# 19.5 ms（中位 **3.5 ms**）；`brute` 的 7 段档 `fixed_ms = −5.18 ms`（`query_ms <
# candidates_ms`）是单次减法的噪声，如实留在 `docs/reports/p10_residency.json` 里。
# 取 **2.0**（第一轮中位 1.5 略高、第二轮中位 3.5 略低，方向仍是"宁可高估一点"）。
#
# **为什么必须有它**：G93 量到"总延迟 − 各轮之和 = 16.9 ~ 23.8 ms"而模型里一笔都没有；主体
# 其实是上面那个 0.41 ms/段（47 段 ⇒ 19.3 ms），剩下的制度性缺口是这一笔。**它对计划选择没有
# 任何影响**（每个候选加的同一个数），所以只改善绝对估计值与残差——也正因为如此，它必须与上面
# 那一笔**一起**改：只把 1.1 降到 0.41 会把"高估 post 的每轮那一笔"换成"整体系统性低估"。
QUERY_FIXED_MS = 2.0

# IVF 每扫一个向量的成本：同上一组两点解出的斜率，n ≤ 10 万的 6 行落在 1.7531 ~ 1.7919 µs，
# 取**上端**（宁可高估 IVF 的成本，不高估它的收益）。**单位是 ms/向量**：`estimate` 直接拿它
# 乘行数就得到毫秒，而 P5 报告与两点解给出的是 µs/向量——两者差 1000 倍（测试里用 `_us_to_ms`
# 显式换算）。50 万那一档实测斜率是 2.06 ~ 2.08 µs（缓存不友好，高约 16%）——模型因此**低估**
# 大库上的 IVF 延迟最多 16%。**重跑之后的漂移（G39）**：三轮重跑的斜率并集是
# **[1.7531, 2.0107] µs**，**常数 1.79 落在里面**（这个估计量比截距稳得多），测试用这个并集
# （外扩成 `[1.70, 2.05] µs`）当信封。**常数保持 1.79e-3 不变**。
IVF_MS_PER_VEC = 1.79e-3

# 读一条文档的成本（建掩码时读全库、过滤候选时逐条读命中候选）：线 1 计划 Task 11 的实测
# ——3000 条文档上建一次掩码中位 7.2 ms → 2.4 µs/文档。**单点测量、热缓存**，是这份模型里最
# 脆的一个常数：它同时决定 pre 与 post 的胜负（掩码 2.4 µs/文档 vs 打分 1.1 µs/向量）。
#
# **它已经被复核过一次，但没被改**（p8 报告 §9，2026-09-25 的重跑）：直接探针在 12000 条的库
# 上量到 4.40 ~ 5.68 µs/文档（带谓词的三个用例），是 2.40 的 1.8 ~ 2.4 倍。报告 §12 明说这**不
# 足以**判定标定错了（探针跑在"刚合成过 12000 条文档的同一个进程里"），能站住的只有**比价
# 方向**：模型给"读文档/扫向量"的定价是 2.40/1.10 = 2.18，而那次实测是 4.45/1.16 = 3.83
# ——**模型把读文档相对扫向量定得太便宜**。方向与 `PRE_MS_PER_VEC` 一致（pre 被低估），要改它
# 需要一次"不在合成进程里"的同相位测量。
MASK_MS_PER_DOC = 2.40e-3

# ---- pre 路径的两笔开销（p8 报告 §9 的直接探针，出处三：线 2 Task 14 的实测）----
#
# **为什么必须有这两个常数**：报告 §9 第 4 条把病根说死了——"一个常数管两条路站不住"。
# `post` 的打分内核是 `BruteForceIndex.search`（float32 **预归一化**矩阵上一次点积 + lexsort），
# 而 `pre` 的打分内核是 `query.score_subset`：每次查询都要 `storage.read_all_vectors()` →
# 花式索引 `full[ids]` → `normalize_rows`（float64 归一化，**只对被选中的行**）→ matmul。
# 旧模型里这条路上一笔钱都没有：1. **每次查询固定要付的全库顺序读**（`read_all_vectors`，与
# 选择性无关：谓词一条不命中时才连它都不读）——正比于**库的物理行数**，不能折进"每向量打分"；
# 2. **pre 打分内核的每向量成本**比 post 的高一个量级（归一化 + float64 matmul + 花式索引），
# 所以 `BRUTE_MS_PER_VEC` 不能两处通用。两个常数都取自 p8 报告 §9 那张"零件表"的两个相位
# （整轮查询**之前 / 之后**各一次；报告 §12 明说这一节里"比值与量级"最可信、绝对 µs 只当参考）。

# `read_all_vectors()`：16.156 / 13.254 ms（12000 条 × 512 维）→ 1.346 / 1.105 µs/文档。取
# **1.36e-3 ms/文档**（= 16.32 ms/12000 条）：比两个相位里大的那个还高约 1%，理由是这一笔只收
# "顺序读"，而 pre 路径上还有一笔花式索引 `full[ids]`（同一探针量到 7.72 / 5.40 ms）没有单独进
# 模型——它被折进了下面的每向量那一笔，所以这里取偏保守（宁可高估）的一侧。
# **这个探针是这份模型里最不稳的一个**：历次相位合起来量到 0.93 ~ 2.03 µs/文档（极差 2.2×），
# 所以相对不确定度约 **±30%**（分段之后偏高那一侧到了 +49%），方向按"宁可高估 pre"取上端；测试
# 里的带因此放到 **±60%**（见 `tests/test_optimizer_cost.py` 的同名用例），并且**不**要求它落在
# 实测极值之间。这一笔正比于**库的物理行数**（`read_all_vectors` 连已删行一起读，段里第 row 行
# 永远是 doc_id=row），而模型拿 `n_live`（存活数）乘它——**有墓碑时低估**，方向是"对 pre 略偏
# 乐观"，幅度是删除比例那一档；演示库与 p8 的合成库都没有删除。
PRE_SCAN_MS_PER_DOC = 1.36e-3

# `score_subset`（pre 的打分内核，**全 12000 行**）：81.981 / 81.137 ms → 6.832 / 6.761 µs/向量；
# 同一次探针里 `BruteForceIndex.search`（post 的内核，同一批向量）是 1.203 / 1.162 µs/向量，
# **两条内核的比值 5.68× / 5.82×**——而旧模型给两条路发的是同一个 `BRUTE_MS_PER_VEC`。取两相位的
# 中点 6.80e-3 ms/向量。**重跑读数（G39）**：6.03 ~ 6.26 µs/向量（偏差 8% ~ 11%），两条内核的
# 比值 4.90× ~ 5.53×（历次合起来 4.38× ~ 6.51×）。**常数保持 6.80e-3 不变**：偏差在这一档的
# 量级内，而且它取的是"宁可高估 pre"的那一侧。
#
# 这一笔里**含**花式索引与归一化的分摊（探针是整条 `score_subset` 一起计时的），所以它与
# `PRE_SCAN_MS_PER_DOC` 之间不是"零件相加"，而是"固定那一笔 + 每向量那一笔"的分解——**这个分解
# 不唯一**（一次测量只能定出 `a + b×12000` 的和）：选 a = `read_all_vectors` 是**唯一有独立测量
# 支撑**的选法（探针把这一步单独计了时），b 则吸收了剩下的全部；换一种拆法在 p8 那四条用例上
# **给出同一组选择**。
#
# **误差方向（三条）**：* 对 `pre + ivf` 小 nprobe：`read_all_vectors` 读的是**全库**，而这条路的
# 候选池只有被探测的那几个桶——模型因此**高估** `pre+ivf` 的延迟（12000 条上 nprobe=16 时约
# +9 ms，nprobe=64 时降到 +1 ms 量级），不改变任何一次选择。* 对 `pre + brute`：命中的行才做
# 归一化，所以 b 那一笔**正比于命中行数**（模型里就是 `selectivity × n_live`），与执行器的
# `normalize_rows(full[ids])` 逐字对应。* **`pre+brute` 在"没有文档级谓词"那一格上被高估**：那一
# 格的掩码走 `doc_mask(QueryFilters())` 的快路（一条文档都不读，实测 ~0.00 ms），而模型照样按
# `MASK_MS_PER_DOC × n_live` 收 28.8 ms；实测 107 ~ 119 ms 对模型 126.72 ms（+6% ~ +18%），方向
# 仍是"宁可高估 pre"，且**不改变**任何一次选择。* **分段之后 `pre+ivf` 被严重低估（缺口 5.4×）**：
# p8 的库在 v2 下有 47 个段、每段 256 行 < `IVF_MIN_ROWS`，于是**一段都不建 IVF**
# （`n_index_segments = 0`），`backend="ivf"` 在段内退化成逐段暴力——而**逐段那一笔固定开销**
# （段表快照 / 逐段掩码 / 归并，实测约 1 ms/段/次）模型里没有：实测 `pre+ivf@64` 270 ms 对模型
# 49.59 ms。这是**已知且被量出来的**结构性缺口（验收因此是"≤ 9 倍 + 方向"），方向仍是"低估
# pre+ivf"——与"宁可高估"相反，**如实记在这里**，不要把它读成"模型很准"。
PRE_MS_PER_VEC = 6.80e-3

# 召回目标的默认值：P5 报告 §5.3 用"达到 recall@10 ≥ 0.90 所需的最小 nprobe"作为"可用工作
# 点"的判据，这里沿用同一个数。它是**策略**，不是测量：调大计划更贵、更准，调小更省、更易漏。
DEFAULT_RECALL_TARGET = 0.90

# 计划空间里的 nprobe 取值 = **P5 实测过的那几个比值**（nlist=256 时就是 1/4/16/64/256），
# 截到 nlist：这样每个候选计划都落在报告里真有一格数据的位置上，不需要在没测过的 nprobe 上外推。
IVF_PROBE_GRID = (1, 4, 16, 64, 256)

# 召回曲线用的分布：本项目的真实数据是语义簇状（P4 验收库纯度 0.985），对应 P5 的 `structured`。
# `random` 那一列照样收在表里——它是最坏情况，实验脚本要拿它做对照，但**不参与在线决策**。
RECALL_DISTRIBUTION = "structured"

# 离线计划模型的默认 IVF 段数参数（第一代执行器已删；生产 hybrid 选路不用它）。
# 原先并排的 DEFAULT_NPROBE 没有任何引用，已于 2026-12-18 删除。
DEFAULT_NLIST = 256

# ---- 线 3（分段）：哪些段会付那笔"每段一次"的固定开销 ----

# "哪些段会建 IVF 索引"的门槛。**全仓只此一处定义**（数值不变，见文件顶部的说明）。
IVF_MIN_ROWS = 1024


def _segment_count(value, name: str) -> int:
    """段数是**计数**：`≥ 0` 的整数，`bool` 与非整数当场拒绝。

    为什么不复用执行层的 `_positive_int`（它要求 ≥1）：**"没有段建 IVF"是常态**，不是错误
    ——默认封存阈值 256 < `IVF_MIN_ROWS` = 1024，于是 `segments_worth_indexing`
    在演示库与 p8 的合成库上都返回 **0**，用"必须 ≥1"那把尺子量它会让整个默认配置的库在
    `estimate` 里抛异常。也不用 `value >= 0` 就地判：`True` 是 `int` 的子类（会变成"1 段"）、
    `1.5` 会算出非整数毫秒、负数会让那笔固定开销变成**负数**——三样都要在**空库早退之前**拦住。
    用 `numbers.Integral` 而不是 `int`：调用方递进来的可能是 numpy 的整数，本模块**刻意不依赖
    numpy**。
    """
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
        raise ValueError(f"{name} 必须为 ≥0 的整数，收到 {value!r}")
    return int(value)


def segments_worth_indexing(segments, nlist: int = DEFAULT_NLIST) -> int:
    """这一段表里有几个段会建 IVF 索引（= 模型需要的 `n_index_segments`）。
    规则与执行器**逐字相同**（`db._local_index` / `LocalIndex.build` 的那两半）：growing 段不建
    索引（它每条写入都变）；sealed 段里**存活**行数 ≥ `IVF_MIN_ROWS` **且** `nlist ≥ 2` 的才建
    （`LocalIndex.build` 的 `use_ivf`）。**`nlist` 必须收进来**：只按行数数会与执行器分家——
    `nlist=1` 时一段都不建，而"只数行数"的实现会报出 N 个，模型于是为不存在的索引付每段固定
    开销。**用 `live` 而不是 `rows`**：死行不进索引（`LocalIndex.build` 拿的是 `matrix[mask]`），
    两者在 delete-cleanup 之前相等，删过之后就分开了——而删除恰好是这条规则唯一会被触发的场景。
    **刻意放在 `cost.py`**：它是模型的一个输入，与"实际建了几个"必须来自同一条规则。
    """
    if _positive_int(nlist, "nlist") < 2:
        return 0
    threshold = max(int(IVF_MIN_ROWS), 2)
    count = 0
    for item in segments:
        if item["sealed"] and int(item["live"]) >= threshold:
            count += 1
    return count


def hybrid_score_costs(m_rows: int, n_live: int) -> dict:
    """**多模型查询**（关系 × 向量）两条顺序各自的**打分**代价（估计毫秒）+ 翻转点。

    两路都要顺序读一遍向量段（关系先按掩码取命中行、向量先要扫全库取 top-N），那一笔在两边
    **相同**，所以不参与比较——**只比"给多少行打分、用哪个打分内核"**：

        关系先  ms = PRE_MS_PER_VEC  × m       # pre 内核：花式索引 + float64 归一化 + matmul
        向量先  ms = BRUTE_MS_PER_VEC × n_live # post 内核（暴力扫全库）后再按关系过滤

    两个常数都取自本模块的实测（12000 条库上：`score_subset` 6.80 µs/向量、
    `BruteForceIndex.search` 1.10 µs/向量，两条内核实测差 **4.9× ~ 6.5×**）。它们**不是**为混合
    查询新标定的，所以这里给的是"两害相权"，不是延迟预测。翻转点
    `m* = BRUTE_MS_PER_VEC / PRE_MS_PER_VEC × n_live ≈ 0.162 × n_live`：关系条件筛掉 84% 以上
    时关系先更便宜。**代价只在"打分"这一笔上，与"哪条更准"是两件事**。

    **为什么在这里而不是在两个调用点各写一遍**（spec §1.2）：线 4 的
    `db.SentiDB.hybrid_query` 与线 5 的 `MultiModelStore.hybrid` 用的是**同一条决策规则**，两份
    实现之间没有机制决定谁说了算——不一致时两边都"能跑"，只是选了不同的路。所以算术留在这里
    一处，两边都调它（`db.hybrid_costs` 只是转发，保留是为了不改动线 4 的公开名）。
    """
    if m_rows < 0 or n_live < 0:
        raise ValueError(f"行数不能为负：m={m_rows!r}、n_live={n_live!r}")
    relational_ms = PRE_MS_PER_VEC * m_rows
    vector_ms = BRUTE_MS_PER_VEC * n_live
    return {
        "relational_ms": relational_ms,
        "vector_ms": vector_ms,
        "crossover_rows": (BRUTE_MS_PER_VEC / PRE_MS_PER_VEC) * n_live,
        "m_rows": m_rows,
        "n_live": n_live,
    }


# ---- P5 报告的两张 recall@10 表（逐格抄录）----
#
# 键 = 分布 → 规模 → `((scan_ratio, recall), ...)`，`scan_ratio = nprobe / nlist`。报告里的
# nprobe 网格是 nlist=256 下的 1/4/16/64/256，所以比值写成 `k / 256` 这种形式，免得 `1/256`
# 被手写成 0.0039 之后与计划空间的网格对不上。这张表由 `tests/test_optimizer_cost.py` 对着
# 报告的 JSON 附录逐格校验。
P5_RECALL_CURVE = {
    # §3 簇状数据（1460 个真实 BGE 簇心 + σ=0.08 簇内散布）
    "structured": {
        10_000: ((1 / 256, 0.2260), (4 / 256, 0.3780), (16 / 256, 0.6180),
                 (64 / 256, 0.8760), (256 / 256, 1.0000)),
        50_000: ((1 / 256, 0.6120), (4 / 256, 0.7320), (16 / 256, 0.8500),
                 (64 / 256, 0.9760), (256 / 256, 1.0000)),
        100_000: ((1 / 256, 0.7450), (4 / 256, 0.8500), (16 / 256, 0.9050),
                  (64 / 256, 0.9700), (256 / 256, 1.0000)),
        500_000: ((1 / 256, 0.4950), (4 / 256, 0.7450), (16 / 256, 0.8400),
                  (64 / 256, 0.9500), (256 / 256, 1.0000)),
    },
    # §4 随机单位向量（ANN 最坏情况：没有簇可切）
    "random": {
        10_000: ((1 / 256, 0.0260), (4 / 256, 0.0580), (16 / 256, 0.2000),
                 (64 / 256, 0.4760), (256 / 256, 1.0000)),
        50_000: ((1 / 256, 0.0040), (4 / 256, 0.0520), (16 / 256, 0.1740),
                 (64 / 256, 0.4920), (256 / 256, 1.0000)),
        100_000: ((1 / 256, 0.0150), (4 / 256, 0.0600), (16 / 256, 0.1650),
                  (64 / 256, 0.4700), (256 / 256, 1.0000)),
        500_000: ((1 / 256, 0.0250), (4 / 256, 0.0500), (16 / 256, 0.1950),
                  (64 / 256, 0.4550), (256 / 256, 1.0000)),
    },
}

_DISTRIBUTION_LABELS = {"structured": "簇状", "random": "随机"}
_SCALE_LABELS = {10_000: "1 万", 50_000: "5 万", 100_000: "10 万", 500_000: "50 万"}


@dataclass(frozen=True)
class Curve:
    """一条 P5 实测曲线：规模、分布、实测点，以及"它是不是外推"。
    `extrapolated` 为真 = **这次用的不是 `n_live` 自己那一档的实测数据**（小于最小实测规模
    1 万或大于最大实测规模 50 万都算）。`above` 记的是**哪个方向**——光看 `scale` 分不出来
    （两种情况都落在端点那一档上）。两个方向错得不一样：小于 1 万时模型在**更小**的库上套
    1 万那一行的召回（延迟一侧靠乘行数外推，最安全）；大于 50 万时**召回**估计还是 50 万
    那一档，而真值只会更差。
    """

    scale: int
    distribution: str
    points: tuple
    extrapolated: bool
    above: bool = False

    @property
    def note(self) -> str:
        """一行中文，`EXPLAIN` 直接打印：让"这次用的哪条曲线"能被核对。"""
        label = (f"P5 实测 {_SCALE_LABELS.get(self.scale, str(self.scale))}/"
                 f"{_DISTRIBUTION_LABELS.get(self.distribution, self.distribution)}")
        if not self.extrapolated:
            return label
        if self.above:
            return label + "（大于最大实测规模，是**外推**：库里更大，召回只会更差）"
        return label + "（低于最小实测规模，是**外推**）"


def curve_for(n_live: int, *, distribution: str = RECALL_DISTRIBUTION) -> Curve:
    """挑一条 P5 实测曲线：**不低于 `n_live` 的最小实测规模**。

    为什么向上取整而不是"就近"：**可追溯**比"更准"重要——报告只在 1 万 / 5 万 / 10 万 / 50 万
    四个规模上测过，而 `EXPLAIN` 会把挑中的那一行打印出来（"P5 实测 1 万/簇状"），任何一次
    选择都能回到报告里核对。`n_live` 小于 1 万或大于 50 万时取端点那一行，`extrapolated` 为真。
    """
    rows = P5_RECALL_CURVE[distribution]
    scales = sorted(rows)
    for scale in scales:
        if n_live <= scale:
            # 恰好落在实测规模上就不是外推；否则（只可能是低于 1 万）是外推
            return Curve(scale=scale, distribution=distribution, points=rows[scale],
                         extrapolated=n_live < scales[0])
    largest = scales[-1]
    return Curve(scale=largest, distribution=distribution, points=rows[largest],
                 extrapolated=True, above=True)


def curve_note(n_live: int, *, distribution: str = RECALL_DISTRIBUTION) -> str:
    """`curve_for(n_live).note` 的简写（调用点多半只想要那一行字）。"""
    return curve_for(n_live, distribution=distribution).note


def recall_at(scan_ratio: float, n_live: int, *,
              distribution: str = RECALL_DISTRIBUTION) -> float:
    """P5 曲线的**分段线性插值**，横轴取对数（实测点是 1/4/16/64/256，按 4 倍递增）。

    为什么不用解析式（例如 `1-(1-r)^γ`）：**拟合不上**。拿同一个 γ 去套簇状 1 万那一行的四个
    点，解出来的 γ 从 0.268 变到 0.096——曲线形状本身随 nprobe 变，硬套一个幂函数等于把"实测"
    换成"编的"。插值不引入任何新假设，代价是只在实测区间内可信（超出两端取端点值，不往外推）。
    """
    points = curve_for(n_live, distribution=distribution).points
    if scan_ratio <= points[0][0]:
        return points[0][1]
    if scan_ratio >= points[-1][0]:
        return points[-1][1]
    xs = [math.log(ratio) for ratio, _ in points]
    x = math.log(scan_ratio)
    index = bisect.bisect_left(xs, x)
    low_x, high_x = xs[index - 1], xs[index]
    low_recall, high_recall = points[index - 1][1], points[index][1]
    if high_x <= low_x:                 # pragma: no cover - 实测点比值互不相同，走不到
        return high_recall
    return low_recall + (high_recall - low_recall) * (x - low_x) / (high_x - low_x)


@dataclass(frozen=True)
class Plan:
    """一个候选执行计划 + 模型对它的估计。

    `backend` / `filter_mode` / `nlist` / `nprobe` 是**计划的身份**（`key()`），`milliseconds` /
    `recall` / `rounds` 是估计。放在同一个对象里，是因为"选计划"就是"比较这些估计"——拆成两个
    对象只会让调用方自己配对，而配错一次就是选错计划。
    """

    backend: str
    filter_mode: str
    nlist: int | None
    nprobe: int | None
    milliseconds: float
    recall: float
    rounds: int

    def key(self) -> tuple:
        """计划的身份（比较与排序都用它，**不含估计值**）。"""
        return (self.backend, self.filter_mode, self.nlist, self.nprobe)

    def to_text(self) -> str:
        """一行中文：`post+brute` / `pre+ivf(nlist=256, nprobe=16)`。"""
        if self.backend == "brute":
            return f"{self.filter_mode}+brute"
        return f"{self.filter_mode}+ivf(nlist={self.nlist}, nprobe={self.nprobe})"

    def to_dict(self) -> dict:
        """`EXPLAIN` 与查询结果里的形状（JSON 可序列化；估计值按显示精度取整）。"""
        return {
            "backend": self.backend,
            "filter_mode": self.filter_mode,
            "nlist": self.nlist,
            "nprobe": self.nprobe,
            "estimated_ms": round(self.milliseconds, 3),
            "estimated_recall": round(self.recall, 4),
            "rounds": self.rounds,
            "text": self.to_text(),
        }


def _rounds(selectivity: float, oversample: int) -> int:
    """后过滤要翻几轮：第 r 轮的候选量是 `k·oversample·2^(r-1)`，期望通过数是它的
    `selectivity` 倍；够 k 就收手，即 `selectivity·oversample·2^(r-1) ≥ 1`。取最小的 r，
    上限是执行器的轮数（`POST_ROUNDS`，与 `candidate_schedule` 同步）。`selectivity=0` 时
    取到上限而不是死循环——"谓词一条都不命中"是完全合法的输入（`timestamp < 0` 就长这样）。

    ## "每一轮都很贵"是**量过的**

    `estimate` 把 `post` 的延迟写成 `每轮那一笔 × rounds`，前提是"**每一轮都重扫一遍**"。
    它被直接量过（scripts/measure_rounds.py，p8 那份 12000 条 / 47 段的库）：把
    `SentiDB._segment_candidates` 与 `LocalIndex._exact_ranks` 包一层逐轮数下来，一轮一张表,
    每一轮都重新扫遍整个候选池（**11776 行 × 4 轮**），逐轮毫秒
    **15.08 / 14.69 / 15.91 / 17.82**（极差 1.21×，**平**）⇒ 乘轮数是对的，而
    tests/test_optimizer_segments.py::test_every_post_round_rescans_the_whole_pool 把这条
    钉成了用例。**但乘子对不等于估计对**：`zhihu + timestamp ≥ 中位` 那一格**模型估 2 轮、
    执行器只走 1 轮**（这份库近重复、前 40 名候选与谓词高度相关，而本函数的均匀独立假设在这里
    偏保守）。方向与 `_post_recall` 一致（宁可偏保守：多估轮数 ⇒ 高估 `post` ⇒ 更容易选
    `pre`，而 `pre` 不漏召回），所以**没有**为此改模型——要改它得先有一次"谓词与相似度的相关
    性"的测量，而 `estimate` 拿不到那个输入端。p8 §8 里 `post+brute` 一族在翻轮的格子上残差
    更大（0.40 ~ 0.61× 对不翻轮的 0.68 ~ 0.94×）就是这两件事叠起来的读数。
    """
    rounds = 1
    while rounds < POST_ROUNDS and selectivity * oversample * 2 ** (rounds - 1) < 1.0:
        rounds += 1
    return rounds


def _post_recall(selectivity: float, k: int, oversample: int, pool: float) -> float:
    """后过滤的召回估计：**均匀独立假设**下的"候选够不够 k 条"。

    后过滤最多取 `k·oversample·2^(POST_ROUNDS-1)` 条候选（且不超过候选池 `pool`），通过的期望
    条数是"候选量 × 选择率"；不够 k 就按比例估计能拿回多少。这条假设**确实会错**：候选不是随机
    的，而是"相似度最高的那几条"，谓词与相似度相关时（例如按来源筛，而来源与话题相关）真实召回
    会与它偏离。方向是**宁可偏保守**：低估 post 的召回 → 更容易选到 pre（更慢但不会漏）。
    """
    budget = min(k * oversample * 2 ** (POST_ROUNDS - 1), pool)
    return min(1.0, selectivity * budget / k)


def _doc_read_ms(count: float) -> float:
    """读 `count` 条文档的成本：每条都按 `MASK_MS_PER_DOC` 计。

    这条开销出现在三处，**必须都算上**——漏掉任何一处，模型都会系统性偏向"少读文档"的计划，
    而"读不读文档"正是 pre 与 post 之间最实在的差别：`pre + brute` 建全库掩码要读**每一条**存活
    文档（`mask_from_callable` 逐行 `read_doc`）；`post` 每轮把取回的候选逐条读出来判谓词
    （`pass_candidates_from_callable` 里那句 `read_doc(doc_id)`）；`pre + ivf` 把被探测桶里的
    **全部**向量当候选逐条读（`_prefilter` 的 ivf 分支把整个候选池交给 `passing_candidates`）。

    **近似之处**：多轮 post 会重复读同一批候选，这里只算一轮 ⇒ post 的文档读取成本在多轮时被
    低估，方向是"对 post 略偏乐观"，与模型其他部分的保守方向相反。**这一笔只是"掩码/候选判定"
    的钱，不含"读向量段"**：`pre` 那两支还要另收 `PRE_SCAN_MS_PER_DOC × n_live`（与谓词无关、
    每次查询都付），两者出处与量级都不同（2.40 µs/文档 对 1.36 µs/文档）。
    """
    return MASK_MS_PER_DOC * count


def _probe_grid(nlist: int, pinned: int | None) -> tuple:
    """nprobe 的候选取值：P5 实测过的那几个**比值**（`IVF_PROBE_GRID`），截到 `nlist`。钉了
    nprobe 就只留那一个（并校验 ≤ nlist——那是真实的参数错误，不是计划问题）。
    """
    if pinned is not None:
        value = _positive_int(pinned, "nprobe")
        if value > nlist:
            raise ValueError(
                f"nprobe（{value}）不能大于 nlist（{nlist}）：一共只有 {nlist} 个桶可扫")
        return (value,)
    return tuple(sorted({min(step, nlist) for step in IVF_PROBE_GRID}))


def estimate(*, backend: str, filter_mode: str, n_live: int, selectivity: float,
             k: int, oversample: int, nlist: int = DEFAULT_NLIST,
             nprobe: int | None = None, n_index_segments: int = 1,
             n_scanned_segments: int = 0) -> Plan:
    """估计一个具体计划的 `(延迟 ms, 召回, 后过滤轮数)`，返回带估计值的 `Plan`。

    **这是本模块唯一的估计入口**：`candidates` 枚举计划空间时逐个调它，所以"模型算一次"与
    "选一次计划"不可能各走一套（把本函数换成假的实现，选择就必须跟着变，见
    tests/test_db.py::test_the_choice_follows_the_cost_model_not_a_hardcoded_table）。

    **`n_live` 在分段之后是"本次真正会扫的存活行数"**：`Eventual` 一致性下 growing 段不参与
    扫描，所以门面层传的是"除 growing 段以外的存活行数"。模型因此知道**扫描范围**，但不需要
    知道"一共分了几段"——段不是执行策略。

    **`n_index_segments`**（默认 `1` = "只有一段"，与改造前语义逐字相同）只给 IVF 加一笔
    `IVF_FIXED_MS × n_index_segments`：**结构外推，不是新测量**（方向见该常数的注释）。取值由
    `segments_worth_indexing(段表快照, nlist)` 给出——**不是**段总数：小段走暴力，不付这笔钱。

    **`n_scanned_segments`**：本次要扫几段。两个后端**都**按它付一次 `SEGMENT_SCAN_MS ×
    n_scanned_segments`，**每查询一次、不乘轮数**——它买的是"每次查询取一次段表快照"。默认 `0`
    与 `n_index_segments` 的默认 `1` 描述的是**同一个虚构**（线 2 的单段世界，那一笔已摊在常数
    里），所以老调用方的估计值逐字不变；门面层每次都显式给真值。`QUERY_FIXED_MS` 是每个候选都
    加的那一笔：它**不改相对次序**，只影响绝对估计值与残差。

    ## n_index_segments == 0 时 ivf 候选**塌到** brute 候选上（不是近似，是同一条规则）

    一段 IVF 都不建时，执行器在每一段上做的**就是**暴力（`LocalIndex.search` 走 `_exact_ranks`，
    与 `brute_group` 是同一个内核）。所以 `backend="ivf"` 的扫描行数、召回、每段那一笔与
    `backend="brute"` **完全一样**——否则模型会算出 `IVF_MS_PER_VEC × n_live × nprobe / nlist`
    （12000 行 / nprobe=1 时 ≈ 46.9 行的钱）而执行器扫的是 **12000 行**：**256×** 的缺口，正是
    p8 那次选了实测更慢的计划的病根（模型 0.196 ms 对实测 63.5 ms）。塌过去之后两条候选的
    `(ms, recall)` 逐位相同，`plan.choose` 的并列规则按计划名取 `post+brute`——**恰好**是实测更
    快的那条。候选的**身份**不塌（`key()` 仍是 `post+ivf@k`），`EXPLAIN` 照旧逐行列出它们。

    两个维度各自的算法（细节见各常数注释与 `_doc_read_ms`）：**延迟** = 扫向量的钱 + 读文档的
    钱 + 与计划无关的两笔；`post` 每轮重扫一遍所以向量那笔乘轮数，`pre` 走**另一条内核**
    （`score_subset`）因而多两笔（全库顺序读 + 命中的每向量）。**召回**：暴力精确，会让它漏的
    只有 `post` 的**候选预算**，IVF 再乘 P5 实测的 `recall_at(scan_ratio)`。**段数不进召回**
    ——段是同一批向量的物理切分；这是刻意的近似，漏掉的"每段各查一次 IVF 的召回损失"记在 G76。
    """
    if backend not in PLAN_BACKENDS:
        raise ValueError(
            f"未知的检索后端 backend：{backend!r}（可选 {' / '.join(PLAN_BACKENDS)}；"
            f"'auto' 属于查询参数，要在门面层解析掉，不该走到这里）")
    if filter_mode not in PLAN_FILTER_MODES:
        raise ValueError(
            f"未知的过滤模式 filter_mode：{filter_mode!r}"
            f"（可选 {' / '.join(PLAN_FILTER_MODES)}）")
    nlist = _positive_int(nlist, "nlist")
    # 段数在**空库早退之前**校验：同一个坏参数报不报错不许取决于库里有不有数据
    # （G41 / G47 判过的那类病，"这段没数据"不能替一个坏参数背锅）。0 合法（常态）。
    n_index_segments = _segment_count(n_index_segments, "n_index_segments")
    n_scanned_segments = _segment_count(n_scanned_segments, "n_scanned_segments")
    if backend == "ivf":
        if nprobe is None:
            raise ValueError("ivf 计划必须给出 nprobe（候选取值由 `_probe_grid` 提供）")
        nprobe = _positive_int(nprobe, "nprobe")
        if nprobe > nlist:
            raise ValueError(
                f"nprobe（{nprobe}）不能大于 nlist（{nlist}）：一共只有 {nlist} 个桶可扫")
    k = _positive_int(k, "k")
    oversample = _positive_int(oversample, "oversample")
    if n_live < 0:
        raise ValueError(f"n_live 不能为负，收到 {n_live!r}")
    if n_live == 0:
        # 空库：没有东西可扫、也没有东西可漏。所有候选计划的估计都相同（0 ms / 召回 1.0），
        # 于是选择退化成按计划名的固定顺序（`plan.choose` 的 tie-break）——与改造前的默认值
        # 一致（post+brute）。与其让曲线表在 0 条上给出"nprobe=1 召回 0.226"这种没有意义的
        # 数，不如在这里把话说清楚。
        return Plan(backend=backend, filter_mode=filter_mode,
                    nlist=nlist if backend == "ivf" else None,
                    nprobe=nprobe if backend == "ivf" else None,
                    milliseconds=0.0, recall=1.0, rounds=1)

    selectivity = min(1.0, max(0.0, float(selectivity)))
    rounds = _rounds(selectivity, oversample)
    # 后过滤最多取回这么多候选（不超过候选池）：文档读取成本按它算
    budget = min(k * oversample * 2 ** (POST_ROUNDS - 1), n_live)
    # **每扫一段那一笔**（两个后端都付）：加在每个候选上的量相同——修的是绝对估计值，不是次序。
    scan_ms = SEGMENT_SCAN_MS * n_scanned_segments
    # 没有任何一段会建 IVF ⇒ 执行器逐段做的**就是**暴力（`LocalIndex.search` 走 `_exact_ranks`，
    # 与 `brute_group` 同一个内核），所以按暴力计价。见 docstring 那一节。
    effective = "brute" if backend == "ivf" and n_index_segments == 0 else backend
    if effective == "brute":
        pool = float(n_live)
        if filter_mode == "post":
            # 每一轮都要做一次**全量**点积再排序（`BruteForceIndex.search` 没有"只算前 N 行"
            # 这回事），所以乘轮数；读文档只发生在取回的候选上。
            milliseconds = (BRUTE_MS_PER_VEC * n_live * rounds
                            + _doc_read_ms(min(budget, pool)))
        else:
            # 先建全库掩码（读每一条文档），再走 `score_subset` 那条打分内核：它每次查询都要
            # 顺序读一遍**全库向量**（与选择性无关），只给命中的行做归一化 + 点积。三笔缺一
            # 不可——漏掉任何一笔，模型都会系统性偏向"少读文档/少算向量"的计划。
            milliseconds = (_doc_read_ms(n_live)
                            + PRE_SCAN_MS_PER_DOC * n_live
                            + PRE_MS_PER_VEC * selectivity * n_live)
        vector_recall = 1.0
    else:
        scanned = n_live * nprobe / nlist
        pool = float(scanned)
        # 每段各付一次固定开销（`n_index_segments` 个**建了索引的**段）+ 每向量成本，再一起乘
        # 轮数：`post` 的每一轮都会重算质心距离并重新拼桶（`IVFIndex.search` 没有跨轮缓存）；
        # `pre` 只扫一遍，所以不加轮数。
        unit = IVF_FIXED_MS * n_index_segments + IVF_MS_PER_VEC * scanned
        if filter_mode == "post":
            milliseconds = (unit * rounds + _doc_read_ms(min(budget, pool)))
        else:
            # pre + ivf 把探测到的桶**整个**当候选池逐条读（不看选择性）；向量那一侧走同一条
            # `score_subset` 内核，所以全库顺序读与 pre 的每向量成本**照样要收**，池子那一笔
            # 另算。**已知的高估**：全库读与池子大小无关而这里按 `n_live` 收，小 nprobe 上偏高。
            milliseconds = (unit + _doc_read_ms(pool)
                            + PRE_SCAN_MS_PER_DOC * n_live + PRE_MS_PER_VEC * scanned)
        vector_recall = recall_at(nprobe / nlist, n_live)
    # **最后这两笔两个后端、两种过滤模式、每一档轮数都加同一个数**（G95）：`scan_ms` 是段表快照
    # （**每查询一次**，快照在轮循环之外取，所以不乘轮数），`QUERY_FIXED_MS` 是选计划 / 物化 /
    # `statistics()`。放在括号之外写一遍就不可能漏。
    milliseconds += scan_ms + QUERY_FIXED_MS

    if filter_mode == "post":
        recall = vector_recall * _post_recall(selectivity, k, oversample, pool)
    else:
        recall = vector_recall
    return Plan(backend=backend, filter_mode=filter_mode,
                nlist=nlist if backend == "ivf" else None,
                nprobe=nprobe if backend == "ivf" else None,
                milliseconds=milliseconds, recall=recall, rounds=rounds)


def candidates(*, n_live: int, selectivity: float, k: int, oversample: int,
               nlist: int = DEFAULT_NLIST, backend: str | None = None,
               filter_mode: str | None = None, nprobe: int | None = None,
               n_index_segments: int = 1, n_scanned_segments: int = 0) -> list:
    """枚举计划空间：`{brute, ivf × nprobe 网格} × {post, pre}`。

    `backend` / `filter_mode` / `nprobe` 给上时**只留**那一条：用户指定的是**计划空间的限制**，
    不是"绕过优化器直接执行"。于是 `EXPLAIN` 永远是真实的——它解释的正是这次真正会被执行的
    计划（哪怕那个计划是用户钉死的，理由里也会写出来）。

    `n_index_segments`（默认 1）**不改计划空间的形状**，只是透传给 `estimate`：它描述的是"这些
    计划各自要付几笔每段固定开销"，不是一条新的执行策略轴（段的选择由 seal 策略与 compaction
    决定，用户与优化器都不能选）。`n_scanned_segments` 同理（默认 0 = 线 2 的老口径，见
    `estimate`）：它是"每扫一段那一笔"的乘数，不改候选的个数、顺序与**相对**次序（每个候选都
    加同样多）。`n_index_segments == 0` 时 ivf 那些候选的**估计值**会塌到对应的 brute 候选上，
    但它们的**身份**照旧留在列表里（键还是 `post+ivf@k`）。

    顺序固定（先 post 后 pre、再暴力后 IVF、nprobe 升序），同一个输入永远给出同一个列表
    ——`EXPLAIN` 的输出要能直接对拍。
    """
    nlist = _positive_int(nlist, "nlist")
    n_index_segments = _segment_count(n_index_segments, "n_index_segments")
    n_scanned_segments = _segment_count(n_scanned_segments, "n_scanned_segments")
    if backend is not None and backend not in PLAN_BACKENDS:
        raise ValueError(
            f"未知的检索后端 backend：{backend!r}（可选 {' / '.join(PLAN_BACKENDS)}）")
    if filter_mode is not None and filter_mode not in PLAN_FILTER_MODES:
        raise ValueError(
            f"未知的过滤模式 filter_mode：{filter_mode!r}"
            f"（可选 {' / '.join(PLAN_FILTER_MODES)}）")
    grid = _probe_grid(nlist, nprobe)
    plans = []
    for mode in PLAN_FILTER_MODES:
        if filter_mode is not None and mode != filter_mode:
            continue
        if backend is None or backend == "brute":
            plans.append(estimate(backend="brute", filter_mode=mode, n_live=n_live,
                                  selectivity=selectivity, k=k, oversample=oversample,
                                  nlist=nlist, n_index_segments=n_index_segments,
                                  n_scanned_segments=n_scanned_segments))
        if backend is None or backend == "ivf":
            for probe in grid:
                plans.append(estimate(backend="ivf", filter_mode=mode, n_live=n_live,
                                      selectivity=selectivity, k=k, oversample=oversample,
                                      nlist=nlist, nprobe=probe,
                                      n_index_segments=n_index_segments,
                                      n_scanned_segments=n_scanned_segments))
    return plans
