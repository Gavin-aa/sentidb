# 簇散点图去杂乱：调研与建议

> 范围：**只调研，不改代码**。本文只写这一个文件，`src/` 一个字节没动。
> 约束（产品决定，本文不挑战）：纯手写 SVG、无图表库；坐标口径 `mm-vector --all --project 2` 的
> PCA `px/py` 不动；位置「只用来铺开」；**不许让用户以为"没有"其实是"有但没画"**。
> 手里的数据：每点 `kind / src_id / px / py`（另有 `cid` / `at`），每簇 `{cid, n, first, last, lead, num}` +
> 成员列表（`views._projection_of`）。

---

## 结论先行（一页内可执行）

1. **单点簇：不画轮廓、只画点，但给"整层开关 + 计数 + 可点"三件套** —— 理由：367/396 的簇只含 1 条，
   给它们描边就是把噪声当结构画（Tableau 干脆把这类叫 "Not Clustered" 只上色不画形，见 D1）；
   代价：多一层 toggle 与一句计数文案，且必须默认可见（淡）而不是默认消失。
2. **轮廓：把"包住成员"的几何换成"面积 ∝ 条数"的定径徽标 / 圆** —— 理由：形态一旦由 bbox 决定，
   在 PC1 主导的狭长点云里**必然**拉出 800×32 的长条（长宽比可达 25:1），且这个长条在语义上什么都不是；
   代价：放弃"圈住每个成员"的精确感，成员靠点色 + hover 认领（而这本来就是我们写死的口径：位置不承载语义）。
3. **标签：只标 Top-K（K=6~8）+ 8 候选位贪心避让 + 剩下的编号进出侧栏列表** —— 理由：标签重叠是**布局**
   问题不是**内容**问题，贪心 + 候选位是 PFLP 文献里性价比最高的一档（D5），而"编号"这一档我们**已经有现成的
   列表**（`clusterResults` 的 24 行「簇 N「event_id」」可点）可以直接接管；代价：图上不再出现全部簇名。
4. **要不要额外交互：要，但只加三样（都是纯 SVG/DOM 能做的）**：① 单点/未归类图层开关；
   ② 一个"标出/收起标签"开关；③ `viewBox` 缩放两挡（1× / 1.8×，纯 viewBox 变换，不动任何坐标）。
   不建议加画布内拖拽式标签编辑、不建议加密度等高线（收益/成本比最差）。

一句话组合：**轮廓去几何化（定径徽标）+ 标签去全文（Top-K/编号）+ 噪声分层（可开关）+ 计数显式（可发现）**。

---

## 我们现在的图：基线读数（改之前先量清楚）

`workspace.js` 的 `distributionView` / `clBlobPath`：

| 项 | 现状 | 后果 |
|---|---|---|
| 轮廓形状 | 成员 bbox 半宽 +16 / 半高 +12，**下限 `rx≥24, ry≥16`**（`clBlobPath` 再抖 9 个点） | 2 条点的簇也是 48×32 的一坨；29 个多成员簇 → "满屏小圈" |
| 长团 | bbox 直接当半径，**无封顶** | 177 条那团横跨 808px 可用宽、`ry` 兜在 16 → 长宽比 ≈ **25:1** 的巨长椭圆 |
| 标签 | `labelled = order.slice(0,10)`（order 已按 `-n` 排），`by = max(4, cy - ry - 60)`，`bx` 夹在 `[4, W-190]` | **夹到 4 之后多张卡堆在顶部同一行**，互相压字；卡与卡之间**没有任何相交测试** |
| 点 | 固定 `r=3.2`、`fill-opacity .52` | 长带中段密度高处糊成一片，两端稀疏 |
| 可发现性 | 头部已有「其中 367 团只有 1 条 · 团块 29 团」，脚注已有「全部/≥2 条」计数 | **这一块已经合规**，改动时不许退化 |

结论：观感问题来自三个具体机制（下限半径、bbox 当半径、夹取后的堆叠），不是"数据不好看"。

---

## A. 单点 / 极小簇怎么处理

### A.1 主流做法（4 类，按"画不画"分）

| 做法 | 代表 | 效果 |
|---|---|---|
| **不画轮廓，只画点**（点即成员，色即归属） | Tableau 聚类只上 Color、不画形；[scikit-learn 聚类对比图](https://scikit-learn.org/stable/auto_examples/cluster/plot_cluster_comparison.html)整张图没有一条轮廓线 | 噪声降得最干净，零成本 |
| **按簇规模分级描边**（n<k 不描、k≤n<m 淡描、n≥m 实描） | 制图学/地图分级符号的常规做法；我们已有 ≥2 才画的门槛 | 中间态，仍会留一堆小圈 |
| **最小簇规模阈值 + "未归类/噪声"单列一层** | HDBSCAN/DBSCAN 的 `-1` 噪声标签（[hdbscan 文档](https://hdbscan.readthedocs.io/en/latest/frequently_asked_questions.html)）、Tableau 的 "Not Clustered"（D1） | 结构清晰，但"1 条的簇"从"簇"变成"噪声"，**语义被改名** |
| **只画簇心 + 光晕，成员不描边** | Kepler.gl 的 Cluster 图层（按半径聚合、暴露 Cluster Size，见 D3） | 尺度感最好，轮廓噪声归零 |

### A.2 哪些是"隐藏信息"，哪些只是"减噪但仍可查"

**只是减噪（点还在、能点、能数）**：不画轮廓只画点 / 按规模分级描边 / 未归类单独视觉层（灰、空心、`pointer-events` 保留）。

**真的隐藏了（必须补可发现性）**：最小簇规模阈值把 1 条簇并入"未归类"（**簇身份消失**）、
只标 Top-K 标签（**簇名消失**）、缩放后同屏只画一部分（**点消失**）。

**绝对不能做**：过滤掉单点簇却不报数（我们的老问题就是"看起来没有"）。

### A.3 "可发现"三件套（我们项目可落地的形态）

1. **计数**：`vizhead` 已有「共 396 团 · 其中 367 团只有 1 条 · 团块 29 团」——保留这句，任何新增隐藏都往这句加数（如「标签只标 8 团 · 其余 388 团见右侧列表」）。
2. **开关**：`单点/未归类（367 + N）` 与 `标签（8/396）` 两个 chip，`aria-pressed`，点一下真的增删图层并播报（`band()`）。
3. **直达**：单点簇的成员点 `title` 写 `簇 N · 1 条`，点开就是已有的 `.clpop` 预览（现在已能点，缺的是"它属于哪一团"这句话）。

> 判定口径写死一句：**凡是没画出来的，必须在"计数 / 开关 / hover"三条里至少有一条出口**。这句话建议直接写进 `vizhead` 的 title。

---

## B. 椭圆 / 轮廓怎么画才不乱

### B.1 五种方案对比（重点是"狭长点云"下的表现）

| 方案 | 会不会出巨长形状 | 纯 SVG 手写成本 | 信息真实性 | 备注 |
|---|---|---|---|---|
| **固定半径椭圆**（半径由 `n` 定，不看 bbox） | **不会**，永远 1:1 或封顶比例 | 极低（一个 `<ellipse>` 或我们现有 `clBlobPath`） | 面积 ∝ 条数是**真**的；形状不是 | 最省事的一档 |
| **成员点凸包 + padding** | **会**：凸包对狭长/蛇形簇就是长条 | 中（Andrew monotone chain ~20 行；[d3.polygonHull](https://d3js.org/d3-polygon) 是同一算法） | 形状真，但"圈住谁"是假承诺 | [ggalt::geom_encircle](https://github.com/hrbrmstr/ggalt/issues/57) = 凸包 → 沿质心外扩 → xspline 圆滑，正是"凸包 + padding"的成熟实现 |
| **密度等高线**（KDE + marching squares） | 不会巨长条，但会碎成多块、且**受网格分辨率摆布** | 高（~150 行 + 带宽选择） | 最"像分布"，但与"簇"的定义（连通分量）不是同一个东西 | [deck.gl 之外的 Vega-Lite `density`](https://vega.github.io/vega-lite/docs/density.html)、[d3-contour](https://d3js.org/d3-contour)；性价比最差 |
| **标准差 / 协方差椭圆**（±kσ） | **最容易**出巨长：长短轴比 = √(λ1/λ2)，PC1 主导时 λ1/λ2 可到 100+ | 低（2×2 协方差特征分解 ~15 行） | 统计意义真（[matplotlib 置信椭圆例](https://matplotlib.org/stable/gallery/statistics/confidence_ellipse.html)、[ggplot2 `stat_ellipse(level=.95)`](https://search.r-project.org/CRAN/refmans/ggplot2/html/stat_ellipse.html)），**但图上没人读得出"这是 95% 分位"** | 我们现在的 bbox 版是它的更差版本 |
| **只画簇心 + 光晕**（半径 ∝ √n） | **不会** | 极低 | 只承诺"这里有一团、多大"，不承诺形状 | 与 Kepler Cluster 图层同思路 |

### B.2 为什么我们必然被拉长（一句话物理）

PCA 的第一主成分吃掉绝大部分方差 ⇒ 点云本体就是一条带；任何"包住成员"的几何（bbox / 凸包 / σ 椭圆）
在数学上**必须**覆盖这条带。**这不是画法问题，是"轮廓 = 成员外包"这个前提的问题**。
既然口径已定「位置只用来铺开、不承载语义」，那么"精确形状"本来就没有语义可承载——
**把轮廓从"包络"改成"标尺"是唯一自洽的解**。

### B.3 有没有"限制长宽比 / 分位数裁剪"的成熟做法？

- **分位数裁剪**：有，且是成熟做法，但形态是"**概率裁剪**"而不是"多边形裁剪"：
  - `stat_ellipse(level=0.95)` 用 F/t 分布的置信水平代替"包围所有点"，天然裁掉长尾（[文档](https://search.r-project.org/CRAN/refmans/ggplot2/html/stat_ellipse.html)）；
  - 拟合协方差前先做**稳健估计**（`MinCovDet`，[sklearn 稳健协方差](https://scikit-learn.org/stable/auto_examples/covariance/plot_robust_vs_empirical_covariance.html)）或先按 5%–95% 分位裁点，否则一个离群点就把椭圆拉得更长；
  - 我们的等价最小实现：**逐轴取 5% / 95% 分位当 bbox**（一行排序），再算半径。
- **限制长宽比**：没有现成库参数叫 "max aspect ratio"。工程上等价的两条路是：
  1. **半径封顶**（`r = clamp(a + b√n, lo, hi)`，形状恒定 1:1）——Kepler 的 cluster 半径就是这个思路；
  2. **断开轮廓**：允许一个簇画**多块**，每块自己有界。文献里这正是"非凸/不连通点簇"的标准答案：
     α-shape、χ-shape（[Duckham 等, χ-shape](http://duckham.org/wp-content/uploads/2020/12/Characterizing-the-shapes-of-noisy-non-uniform-and-disconnected-point-clusters-in-the-plane-1.pdf)）、
     χ-outline（[CEUS 2016](https://www.sciencedirect.com/science/article/abs/pii/S0198971516300035)，明确处理"有离群点、密度不均"的点簇，产出**可能不连通**的 footprint）。
     我们的落地版不需要那么重：**沿长轴按成员数分 2~3 段，每段画一个小 blob**（分段点用中位数，不用 k-means）。

### B.4 建议（本项目的落点）

1. **每个多成员簇一个"定径徽标"**：`r = clamp(7 + 3.2·√n, 9, 40)`（px），圆或 `clBlobPath` 的 9 点抖动版；
   面积 ∝ n ⇒ 177 条那团 ≈ 半径 40，5 条那团 ≈ 14，视觉层级立刻出来。
2. **想保留"方向感"就画胶囊但封顶**：主轴方向 ±1σ，`长轴 ≤ 3.2 × 短轴`，超出就按 3.2 截断。
   （"这条带是斜的"这件事仍然可见，但不再横贯全屏。）
3. **`n ≥ 40` 的单团允许拆 2~3 块**（B.3 第 2 条），每块一个徽标，共同一个簇号。
4. **取消 `rx≥24/ry≥16` 的下限**：下限是"小圈满屏"的直接成因；改用 `n` 决定大小后不需要下限。

---

## C. 标签防重叠

### C.1 五种做法，按"纯 SVG 手写"的性价比排

| 做法 | 效果 | 手写成本 | 代价 |
|---|---|---|---|
| **只标 Top-K** | 立刻不乱 | ~5 行（我们的 `slice(0,10)` 已经是这个） | 其余簇"没名字"，必须靠编号/列表补 |
| **四/八候选位 + 贪心避让** | 剩下 K 个也基本放得下 | ~60 行 + `getBBox` | 需要测量文本宽高；放不下的要"降级"而不是硬放 |
| **编号代替全文 + hover/列表** | 最省版面，天然不重叠（编号是 14px 的小圆） | ~30 行 | 得有一张可点的对照表（**我们已有**） |
| **力导向去重叠**（`d3.forceCollide` 那套 / Gephi 的 Label Adjust） | 视觉最"自动"，但会**移动标签离锚点很远** | ~100 行（自己写 repel 迭代） | 引线必画，且迭代不稳（同一份数据两次渲染位置不同）；Gephi 把它做成一个"布局"，跑完节点位置会变（[说明](https://stackoverflow.com/questions/12721535/avoid-label-overlapping-in-gephi)）——我们不能动点 |
| **模拟退火 / 遗传算法**（PFLP 最优档） | 质量最好 | ~200 行 + 参数 | 过杀；[PFLP 实证研究](https://www.merl.com/publications/TR94-12)的结论档位是"贪心最便宜、退火最好但慢几个数量级" |

**结论：C.1 的第 2 + 第 3 档组合，性价比最高。** 力导向只在"标签必须都显示、且允许离锚点很远"时才值；
我们恰恰相反（少标、标近、其余进列表）。真实产品里最成熟的纯碰撞实现是 deck.gl 的
[CollisionFilterExtension](https://deck.gl/docs/api-reference/extensions/collision-filter-extension)：
**网格碰撞 + `getCollisionPriority`（-1000..1000，"高的留下"）**——这正是"贪心 + 优先级"的工业版，
我们可以照抄它的语义（优先级 = 条数降序，选中簇插队），不必照抄 GPU 实现。

### C.2 推荐算法（可直接抄成函数）

```js
/* 输入：cards = [{cid, n, cx, cy, w, h, selected}]，画布 W×H，margin=2
   输出：每张卡的 (x,y) 或 hidden=true  // hidden 的簇进「未标出」计数 */
function placeLabels(cards, W, H) {
  var order = cards.slice().sort(function (a, b) {
    if (a.selected !== b.selected) return a.selected ? -1 : 1;  // 选中的插队
    return b.n - a.n;                                          // 其余按条数降序
  });
  var placed = [];
  order.forEach(function (c) {
    // 8 个候选位：4 正位 + 4 斜角；dx/dy 相对锚点，含 4px 间隙
    var CAND = [[0,-1,'m'], [1,0,'s'], [0,1,'n'], [-1,0,'n'],
                [1,-1,'sw'], [1,1,'nw'], [-1,1,'ne'], [-1,-1,'se']];
    for (var i = 0; i < CAND.length; i += 1) {
      var box = anchorBox(c, CAND[i], 4);          // 依候选位摆，必要时翻到另一侧
      if (box.x < 2 || box.y < 2 || box.x + c.w > W - 2 || box.y + c.h > H - 2) continue;
      if (hits(placed, box, 2)) continue;          // 矩形相交（含 margin）
      placed.push(box);
      c.box = box; c.hidden = false;
      return;
    }
    c.hidden = true;                               // ★ 降级，不硬放
  });
  return cards;
}
```

要点（每一条都对应一个已知坑）：

1. **先量后放**：宽度别用 `len * 7` 猜。把文本 `append` 进 SVG 后 `getBBox()` 拿真宽高（纯 DOM，零依赖），
   量完再定 `x/y`。我们的标签卡是 3 行（186×48），**量一次就够**（同字体同内容长度相近）。
2. **候选位要"翻边"**：锚点在右半屏时优先试左/上，否则一夹就全挤到 `y=4`（我们现在正是这样）。
3. **放不下就降级，不要 clamp**：`clamp` 是重叠的根源。降级有三级：
   3 行卡 → 1 行卡（`簇 N · M 条`，高度 48→16）→ **编号气球**（14×14 圆里写 `N`）→ 不画（计入「未标出」）。
4. **引线**：卡与锚点距离 > 14px 画一条 1px 折线（`M anchor L mid L box`），颜色取簇色 30%。
5. **优先级 = 条数降序**（与 deck.gl 的 `getCollisionPriority` 同语义）。我们 `order` 已经是 `-n` 排序，白拿。
6. **K 怎么取**：`K = min(8, 屏上能放下的)`。贪心本身会告诉你"放得下几张"——`hidden` 的数量就是答案，
   直接写进 `vizhead`：「标出 6 团 · 其余 390 团见列表 / 点编号」。

### C.3 小簇能不能"聚成一个编号气球"？

能，而且是**我们已经有一半**的方案：`clusterResults` 那张表已经把前 24 团列成
「簇 N「event_id」」并且可点（点了落成 `src_id in [...]` 的真条件）。所以：

- 图上：只给"放得下的簇"画卡；放不下的画**编号圆**（`N`，簇色描边，直径随 n 的 √ 变化）；
- 图下：表里 `簇 N` 与图上编号**同号**（`info[cid].num` 已经是 1..396 的稳定编号），点表行 = 点图上编号；
- 想再省：编号圆按"屏幕网格聚簇"再合并（每 80×60 一格最多一个气球，气球里写 `3 团`）——
  这是 Mapbox supercluster 的"聚合球"套路（[cluster 示例](https://docs.mapbox.com/mapbox-gl-js/example/cluster/)：
  球上写条数、放大后自动裂开），我们只借"球 + 计数 + 点开裂"的**语义**，不借它的实现。

---

## D. 真实产品 / 库怎么做的（5 例，含代价）

### D1. Tableau · 「Find Clusters in Data」
- **做了**：k-means 结果只上 **Color**（[官方文档](https://help.tableau.com/current/pro/desktop/en-us/clustering.htm)），
  **不画任何轮廓、不在画布上写簇名**；簇身份 = 图例里的 `Cluster 1..N`；
  拟合不进去的点进 **"Not Clustered"** 单独一类（不是消失）；要细看就图例上 `Keep Only` → 转成表格。
- **对大量单点簇**：不管——因为"单点"在这里根本不会成为一个簇（k≤50 的 k-means 没有单点簇）。
- **对标签重叠**：不画标签，因此不重叠。文字信息全部搬到图例 + "Describe Clusters" 表。
- **对长条点云**：不处理，因为没有形状。
- **代价**：图上看不出"这一团包含哪些点"；作者要看成员必须走 `Keep Only` → 表格（多一步）。

### D2. scikit-learn · 「Comparing different clustering algorithms on toy datasets」
（[例子](https://scikit-learn.org/stable/auto_examples/cluster/plot_cluster_comparison.html)）
- **做了**：一类一色，**噪声/离群单独一种颜色**（历史版本明确写 `# add black color for outliers (if any)`），
  团块**不画轮廓、不写字**；簇身份只在色 + 轴标题里。
- **对大量单点簇**：DBSCAN/HDBSCAN 把"1 条"直接归到噪声色——**语义上叫"噪声"，不叫"簇"**。
- **对标签重叠**：没有标签，只有子图标题。
- **对长条点云**：图里专门有一格 `aniso`（各向异性拉伸的 blobs），结论是"算法该扛住"，**画法不扛**。
- **代价**：读者拿不到任何计数与成员；它要证明的是算法差异，不是数据内容。

### D3. Kepler.gl · Cluster 图层
（[图层文档](https://docs.kepler.gl/docs/user-guides/c-types-of-layers#cluster)）
- **做了**：按**地理半径**把点聚成球，球暴露 `Cluster Size`（半径/计数），球是**定径圆**不是外包形状；
  单点不聚合时就是一个点。
- **对大量单点簇**：球的数量由半径参数控制——**用"半径"这一个人参数同时控制"多少个圈"**，很聪明。
- **对标签重叠**：靠缩放层级（zoom 越大球越少、标签越少）。
- **对长条点云**：不适用（它按半径聚，不是按连通分量），但"**半径决定一切**"这条正好是我们要的。
- **代价**：半径是全局参数，跨数据集要调；细节靠 zoom 才出来。

### D4. Mapbox GL JS · GeoJSON cluster（supercluster）+ 标签碰撞
（[cluster 示例](https://docs.mapbox.com/mapbox-gl-js/example/cluster/)；[碰撞开关 `text-allow-overlap`](https://maplibre.org/maplibre-style-spec/layers/#text-allow-overlap)）
- **做了**：聚成一个**带数字的圆**（"编号气球"的工业原型），点一下/放大就裂成子球；
  标签放置是**全局碰撞检测 + 优先级**，放不下的**直接不显示**。
- **对大量单点簇**：聚合球吸收掉，`cluster-count` 把"有多少"写在球上（**这就是"隐藏但可发现"的标准形态**）。
- **对标签重叠**：碰撞剔除 + `text-allow-overlap` 让作者自己决定"宁重叠不消失"。
- **对长条点云**：不管。
- **代价**：不显示即"静默丢弃"——Mapbox 自己也得靠 `cluster-count` 与图例把"有东西"补回来；
  这正是我们要抄的**一半**（球 + 计数），要拒的**另一半**（静默丢弃）。

### D5. 制图学 PFLP 文献 + Gephi 的 Label Adjust
（[Christensen/Marks/Shieber, ACM TOG 1995 / MERL TR94-12](https://www.merl.com/publications/TR94-12)；
[Gephi 实践说明](https://stackoverflow.com/questions/12721535/avoid-label-overlapping-in-gephi)）
- **做了**：把"点要素注记"定义成组合优化：每个要素 **4 或 8 个候选位**，目标是重叠最少；
  实证比较了贪心、模拟退火、遗传算法等——**贪心最便宜，退火质量最好但慢几个数量级**。
  Gephi 把"标签不重叠"做成一个**布局算法**（Label Adjust，本质是力导向 repel），跑完标签就不再压字。
- **对大量单点簇**：文献里靠"**优先级 + 只标一部分**"（我们的 Top-K）。
- **对标签重叠**：这一例就是正题。
- **对长条点云**：不管。
- **代价**：Gephi 的 Label Adjust **会移动节点**（它改的是布局）；我们不能动点，只能动标签 ⇒
  **只能借"repel 只作用于标签"这一半**，而且要知道它不保证收敛到同一结果。

> 另有一例值得单独记：**Obsidian 的 Graph view** 把"隐藏要可发现"做成了产品级范式——
> 节点标签按缩放**淡出**（不是突然消失），孤儿节点由 **Filters → Orphans** 显式开关控制
> （[帮助文档](https://github.com/obsidianmd/obsidian-help/blob/master/en/Plugins/Graph%20view.md)）。
> 它承认"关掉的东西存在"，因为这开关就在用户眼前。

---

## 一份具体的实现步骤（按我们的约束）

**约束复述**：纯 SVG / 无库 / 坐标不许改（`px/py` 直接映射）/ 隐藏必须可发现 / 只用手里的
`kind·src_id·px·py·cid·at` + 簇摘要。**不动 `views.py` 的数据形状**（`groups[].num` 已经是稳定编号）。

### 方案 A：最小改动版（估计 **2–4 小时**，只碰 `workspace.js` + `workspace.css`）

目标：把三个成因（下限半径 / bbox 当半径 / clamp 叠卡）逐个掐掉，其余不动。

1. **轮廓改成定径徽标**（~20 行，改 `distributionView` 里 `rx/ry` 那段）
   ```js
   var r = Math.max(9, Math.min(40, 7 + 3.2 * Math.sqrt(members.length)));
   var rx = r, ry = r;              // 面积 ∝ 条数；不再读 bbox
   ```
   删除 `Math.max(24, …)` / `Math.max(16, …)` 两个下限。
   若想保留方向感：`ry = Math.min(r, 6)`、`rx = r`，并把 `clBlobPath` 的 9 点抖动幅度按 `n` 收（小簇少抖）。
2. **`n < 3` 不描边**（~4 行）：`if (members.length < 3) return;`（1 条的本来就 return 了，把 2 条的也放进去）。
   它们的点走 ② 那一段（现在只处理 `members.length <= 1`，改成 `<= 2`）。
3. **标签：只标 Top-8 + 一行化 + 贪心避让**（~60 行）
   - `labelled = order.slice(0, 6)`（`order` 已按 `-n`）；
   - 卡片从 186×48 三行版降到 **1 行**：`簇 N · M 条`，`w = 8 + 7.2*len`（或 `getBBox`），`h = 16`；
   - 用 C.2 的 `placeLabels`（8 候选位 + `hits()` 矩形相交 + 越界跳过 + **失败就 `hidden`**）；
   - 已选中的簇（`state.clSel`）永远插队并允许覆盖一个更低优先级的卡（先占位）。
4. **把"没标出来的"写进头部那句话**（~3 行）：
   `… · 标签标出 6 团（其余 390 团：点编号或右侧列表）`。这一步是**硬规矩的兑现**，不许省。
5. **脚注补一句 hover 语义**：`点一个点 = 这一条；点徽标 = 这一团`。
   （点簇徽标 = 现有的 `state.clSel` 浮层，逻辑不动，只是把点击目标从 `.cl-face` 扩到整个 `<g>`。）

工作量：半天内可交付。**验收**：无 25:1 长椭圆；无叠字卡；头部能读到"其他 390 团在哪"。

### 方案 B：完整版（估计 **1–1.5 人日**，仍只碰 `workspace.js` / `workspace.css`）

在 A 之上：

6. **编号气球层**（~50 行）
   - 所有 `n ≥ 2` 的簇：若卡放不下 → 画 14×14 编号圆（`meta.num`，簇色描边，白底）；
   - 编号圆的落点也走同一个 `placeLabels`（把卡与球放进**同一个** `placed` 数组 ⇒ 卡与球互不压）；
   - 球太小放不下序号时：`<title>` 兜住（`簇 N · M 条`），并计入「未标出」。
   - 网格再聚合（可选，~25 行）：60×48 一格最多 1 个球，多出来的写 `+K`。语义同 supercluster。
7. **单点 / 未归类独立图层 + 开关**（~35 行 + CSS）
   - 抽出 `layerSingle()`，`points.filter(p => !p.cid || (byCluster[p.cid]||[]).length <= 2)`；
   - `vizhead` 加 chip：`单点 367 团 · 未归类 N 点`（`aria-pressed`，默认 **开**，样式极淡：`r=2.4, opacity .35`）；
   - 关掉时**这一层变成半透明轮廓占位**（不是消失），或至少顶部计数保留 + chip 自身显示 `（已隐藏）`。
8. **`viewBox` 缩放两挡**（~25 行）：`1× / 1.8×`，改 `viewBox` 的 `x/y/w/h`（**不动任何 `px/py` 映射**），
   缩放后重跑 `placeLabels`（标签数自然变多）。给一个 `reset`。纯属性，不引入任何库。
9. **密度补偿**（~25 行，可砍）：`r = 2.2 + 1.8 * (1 - min(1, cellCount/6))`，`cellCount` 用 24px 网格
   现算（480 格，一次 `forEach`）。或者更省事的"双层点"：外圈 `r=6 opacity .10` + 芯 `r=2.2 opacity .7`。
10. **长簇拆块**（~40 行，可选）：`n ≥ 40` 的单团按主轴排序、取 33%/66% 分位切成 3 段，
    每段一个定径徽标，`<title>` 写 `簇 N · M 条（第 k/3 段）`——这是 B.3 的 χ-shape 思路的极简版。

工作量：A（半天）+ 6/7/8（约半天~1 天）+ 9/10（2–3 小时，可延后）。

### 落地顺序与"不许退化"清单

| 顺序 | 改什么 | 为什么先做 | 不许退化的既有事实 |
|---|---|---|---|
| 1 | 半径从 bbox → `√n` 封顶 | 一个变量解决"巨长"与"小圈"两个症状 | 团的条数仍由 `members.length` 说话 |
| 2 | 卡片一行化 + 贪心 + 失败降级 | 解决"叠字"，且天然产出"标出几张"的数 | 簇号仍是 `meta.num`，列表仍能对上 |
| 3 | 头部句子补"其余 N 团在哪" | **硬规矩**：隐藏必须可发现 | 原有 396 / 367 / 29 / 未归类 N 四个数一个不许少 |
| 4 | 编号气球 + 点球 = `state.clSel` | 让"没标签的簇"也有入口 | `.clpop` 的四个按钮语义不变（两个 disabled 的仍是 disabled） |
| 5 | 单点层开关 / 缩放 | 交互增益 | 坐标仍是 `mm-vector --all --project 2` 的 `px/py`，命令串照旧显示在脚注 |

### 验收判据（可执行、能红）

1. **无长条**：任一 `clBlobPath` 的外接框 `max(w,h)/min(w,h) ≤ 3.3`（对全部 396 团扫一遍，`console.assert` 就够）。
2. **无叠卡**：任意两张卡的矩形不相交（`placed` 数组本身可以断言），且都不出画布。
3. **可发现**：`vizhead` 文本里能同时匹配到 `共 \d+ 团`、`\d+ 团只有 1 条`、`标出 \d+ 团`、`其余 \d+ 团`，
   且四数满足 `标出 + 其余 == 团数`。
4. **坐标未动**：脚注的命令串与点数（676）与改前逐字一致；`placeX/placeY` 函数体只允许改 `padX/padY`。
5. **无新依赖**：`workspace.js` 顶部不新增任何 `import` / `require`；只允许 `createElementNS` 与 `getBBox`。

---

## 来源

- scikit-learn · Comparing different clustering algorithms on toy datasets —
  https://scikit-learn.org/stable/auto_examples/cluster/plot_cluster_comparison.html
- scikit-learn · Robust vs Empirical covariance estimate（MinCovDet） —
  https://scikit-learn.org/stable/auto_examples/covariance/plot_robust_vs_empirical_covariance.html
- matplotlib · Plot a confidence ellipse of a two-dimensional dataset —
  https://matplotlib.org/stable/gallery/statistics/confidence_ellipse.html
- ggplot2 · `stat_ellipse`（`level=0.95`，改自 `car::dataEllipse`） —
  https://search.r-project.org/CRAN/refmans/ggplot2/html/stat_ellipse.html
- ggalt · `geom_encircle` 的算法（凸包 → 外扩 → xspline） —
  https://github.com/hrbrmstr/ggalt/issues/57
- hdbscan · 文档（噪声/`-1` 与"大部分点被判成噪声"的 FAQ） —
  https://hdbscan.readthedocs.io/en/latest/frequently_asked_questions.html
- d3-polygon · `polygonHull`（Andrew monotone chain） — https://d3js.org/d3-polygon
- d3-contour（marching squares，密度等高线同源） — https://d3js.org/d3-contour
- Vega-Lite · `density` transform — https://vega.github.io/vega-lite/docs/density.html
- Duckham 等 · χ-shape（不连通/非凸点簇的 footprint） —
  http://duckham.org/wp-content/uploads/2020/12/Characterizing-the-shapes-of-noisy-non-uniform-and-disconnected-point-clusters-in-the-plane-1.pdf
- CEUS 2016 · χ-outline（含离群点、密度不均的点簇轮廓） —
  https://www.sciencedirect.com/science/article/abs/pii/S0198971516300035
- Christensen, Marks, Shieber · An Empirical Study of Algorithms for Point Feature Label Placement（MERL TR94-12 / ACM TOG 14(3) 1995） —
  https://www.merl.com/publications/TR94-12
- deck.gl · CollisionFilterExtension（网格碰撞 + `getCollisionPriority`） —
  https://deck.gl/docs/api-reference/extensions/collision-filter-extension
- MapLibre Style Spec · `text-allow-overlap` / `text-ignore-placement` —
  https://maplibre.org/maplibre-style-spec/layers/#text-allow-overlap
- Mapbox GL JS · Cluster（带计数的聚合球，放大裂开） —
  https://docs.mapbox.com/mapbox-gl-js/example/cluster/
- mapbox/polylabel（"最大内接圆圆心"，长条形里放字比质心靠谱） —
  https://github.com/mapbox/polylabel
- geovation/labelgun（前端标签碰撞的轻量实现） — https://github.com/geovation/labelgun
- d3-force 插件清单（`d3.bboxCollide`：矩形标签避让） —
  https://github.com/vasturiano/d3-force-registry
- Tableau · Find Clusters in Data（只上 Color、不画轮廓、"Not Clustered"） —
  https://help.tableau.com/current/pro/desktop/en-us/clustering.htm
- Kepler.gl · Layers（Cluster 图层：按半径聚合、暴露 Cluster Size） —
  https://docs.kepler.gl/docs/user-guides/c-types-of-layers#cluster
- Power BI · High-Density Sampling in Scatter Charts（密点抽样的官方口径） —
  https://learn.microsoft.com/en-us/power-bi/visuals/power-bi-visualization-high-density-sampling
- Gephi · Label Adjust（把"标签不重叠"做成布局；会移动节点） —
  https://stackoverflow.com/questions/12721535/avoid-label-overlapping-in-gephi
- Obsidian · Graph view（标签按缩放淡出、Orphans 显式开关） —
  https://github.com/obsidianmd/obsidian-help/blob/master/en/Plugins/Graph%20view.md
- UMAP（McInnes et al. 2018，嵌入图的展示惯例：色 + 图例，不画轮廓） —
  https://arxiv.org/abs/1802.03426
