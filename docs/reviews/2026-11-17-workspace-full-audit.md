# 区（工作区）一屏：逐键对照与修复记录（2026-11-17）

> 稿子（唯一标准）：`docs/superpowers/design/mockups/21-prototype-v7-io.html`
> 实现：`src/sentidb/ui/static/screens/workspace.{js,css}` + `src/sentidb/ui/views.py::workspace` + `src/sentidb/ui/server.py::/api/workspace`
> 证据目录：`docs/superpowers/reviews/shots/2026-11-17-workspace-full/`（每个控件三拍：点 → 再点 → 再看）

## 0 · 这一轮怎么量的

1. **先把稿子的可点元素数清**：`2200–4300` 行（renderPanel / renderRail / renderRailPeople / 结果区 / 抽屉 / 浮层 / runAction 的地盘）里
   `data-act` 共 **134 处**、去重 **105 个动作名**；再加 `renderToolbar` 的动态两档（`view` / `viewoff`）= **107 个动作语义**。
2. **再把实现的可点元素数清**：无头浏览器把这一屏 DOM 里所有"看起来能点"的节点抽成清单（去重后 109 个节点，含 50 个结果行）。
3. **逐项三拍**：`scripts/ws_click_matrix.py`（新写的）对每个控件做「点 → 观察 → 再点 → 再观察」，每拍截图；
   判据是"屏面签名"（地址栏参数 + 各区块节点数 + 命中数 + 回执原文），不是眼睛。
4. **组合与边界**另跑 12 条深度流程（同一脚本的 D1–D12）：条件来回、全空列、两条条件叠加、
   条件+排序+分组、六个类逐个切、人模式四组分面、加东西浮层、选择器、关系条件、语义条件、簇图、批量条。

## 1 · 用户报的六个（+ 我复现的第七个）

| # | 现象 | 根因（实测） | 修法 | 状态 |
|---|---|---|---|---|
| ① | 聚类「0 团」/「只列了前 0 团」 | 不是读错键：`clusters.events` 一直在读。真因是**只有投影没有簇**的那一次局部请求（`only` 里缺 `clusters`）——`mm-events` 没跑，`projection.points[].cluster` 全是 null ⇒ 所有点落进「未归类」，`.clg` 为 0、标签写「前 0 团」 | 切「分布」时**强制取整份载荷**（`refresh(true)`），并在 `params()` 里让「重新分团」真的把 `similarity` 发出去；文案改成"共 X 团 / 只画最大的 Y 团"，X 取 `event_count` | 已修 |
| ② | 时间视图一片空白 + 一条虚线 | 时间视图读的是 `data.groups`，而 `groups` 只在「算·按月分桶」时才存在 ⇒ 默认路径永远是空桶 | 后端加 `months` 块（`mm-agg --by @month`，跟着当前谓词），前端切到「时间」时取它，按真月桶画柱；`--top` 截了组要在脚注说 | 已修 |
| ③ | 切「用户」类就崩（`--order created_at 不是这些 kind 的列`） | 前端切类时仍发 `sort=-created_at`；后端原样拼进 `--order` | 前端：三个 `.sk` 按 `mm-profile` 的共享列判"这一档这一类有没有"，没有就**不发**并标 `.sk.off` + reason；后端：`--order` 的 token 只在 `shared_columns` 里才拼 | 已修 |
| ④ | 文章没有赞数/评论数，条件一填就报错 | `article.voteup_count/comment_count` 是 `present=0/missing=2777`（`like_count` 才有值） | 字段下拉逐列标 `（这一类 0 条有值）` / `（N 条空）`；选到 `present=0` 的列时行下给 warn，并且**这条谓词不发出去**（`clauseOf` 返回空） | 已修 |
| ⑤ | `columns.items` 说 title 有值，`rows.table.rows[0].title` 是 null | **是投影的问题**：`_rows_of_table` 把 `body_text` 换成 `title`，而 `user` 行没有 `body_text` ⇒ title=null；内容行的 title 是"正文第一行"（回答本身没有 title 列） | `_rows_of_table` 在 title 为空时退到 `name`；`ROW_TEXT` 补 `user→name`；`ROW_SELECT` 补 `name/url_token`；结果行对用户行不再画 `author_id`/`created_at` 两格 | 已修 |
| ⑥ | 页头一行三个数来自两个口径（`199 条` 区级 + `0 位作者` 筛选级） | 作者数取的是**当前类**的 `mm-agg` 边际；选中「文章」（这个区 0 篇）⇒ 0 位作者 | 页头三个数统一成**区级**：`totals.content`（成员数）、`people.total_zone`（区里内容行的作者去重）、`time_span`（区级 `min/max:created_at`）；区级那份没算出来时才退筛选级并在字面上标「（当前筛选）」 | 已修 |
| ⑦ | 区屏「人 0 人」/「区里的人 0 人」 | 人名单来自**当前类**的 `author_counts`：切到没有内容的类（或任一筛掉全部行条件）⇒ 0 人 | 人名单改成**区级**（`mm-agg --by author_id` **不带 `--kind`**，只看成员里出现过的内容类），`people.scope/total_zone` 两个新字段把口径写进载荷；人模式的标题与左栏都用 `total_zone` | 已修 |

## 2 · `mm-events` 的相似度语义（实测）

```
$ mm-events --kind answer --similarity 0.82 --json
method = "cosine-graph/connected-components"
candidate_count = 3381   event_count = 2983   shown = 20/24
最大一团 size = 343      skipped.no_vector = 2
```

* **不是 k-means、不是层次聚类**：两条内容的余弦相似度 ≥ 阈值就**连一条边**，然后取**连通分量**（single-linkage）。
  所以"看起来挨着的点没被合并"可以有两层原因：阈值不够低（边没连上），或者**PCA 二维投影里挨着 ≠ 高维里近**（`px/py` 只是合成列）。
* **单链会把两团并成一团**：这也是为什么团数不随阈值单调（0.82→0.78 有时团数反而更多）。
* 页面怎么让它"看起来对"：
  1. 图标题写清 `method` 原文（`cosine-graph/connected-components`）与当前阈值；
  2. 写「**共 X 团** / 只画最大的 Y 团」（X=`event_count`，Y=`events.length`），不再让"列出 24 团"冒充"只有 24 团"；
  3. 脚注写清 `px/py` 是 PCA 合成坐标、**距离没有语义读法**，并给出"最大一团 N 条 / 单点团 M 个"两个**从载荷算出来**的数（删掉了原来那句手写的"几乎一条一团"）；
  4. 「重新分团」换阈值时**真的重发** `mm-events` 与 `mm-vector`（以前只改了内存里的一个数）。

## 3 · 逐项对照表（稿子 107 个动作语义 → 实现）

图例：**✓** 一致（三拍验过） · **✓修** 这一轮修的 · **灰** 真做不了，`reason` 写在按钮 `title` 里 · **差** 缺（这一轮没补，见第 5 节）

| 块 | 稿子动作 | 实现 | 判 |
|---|---|---|---|
| 页头 | `noop`×3（去看总库 / 切换区 / 身份） | `#/mainlib` / 区菜单（开→关→开）/ `#/admin` | ✓ |
| 页头 | `update` | `mm-workspace --update --dry-run --json` | ✓ |
| 工具栏 | `togglepanel` | 查面板收起/展开（`#qpanel` 在/不在） | ✓ |
| 工具栏 | `addmodal` | 加东西浮层 | ✓ |
| 工具栏 | `view`×4 / `viewoff` | 四档视图；人模式下 分布/时间 `off`+reason | ✓ |
| 查面板 | `qmode`×2 | 内容 / 人（并清选中、清浮层） | ✓ |
| 查面板 | `cls`×6 | 六类 chip（Shift 多选） | ✓ |
| 查面板 | `addfield` / `addrel` / `addsem` / `addhybrid` | 四条条件行 + 混合模板 | ✓ |
| 查面板 | `oradd` / `orfield` / `orrel` / `orsem` | 或组 + 组内三档 | ✓ |
| 查面板 | `rowfield` / `rowop` / `rowv` / `rownum` / `rowdate` / `delval` / `delrow` | 列/运算符/值/删值/删行 | ✓ |
| 查面板 | `rowfind` / `relstart` / `expandrel` / `rowhops` / `rowdir` | 键值选择器 + 关系展开 | ✓ |
| 查面板 | `semgap`（语义行"看更细的清单"） | **没有**这个开关（命中数/命令在行内直接给） | 差 |
| 查面板 | `setcompute`×4 / `apply` | 选中即生效（稿子要按"应用"）；`应用` 按钮仍在，回执带说清 | ✓（语义不同） |
| 查面板 | `togglecmd` / `copycmd` / `toggleplan` | 命令预览 / 复制 / 执行计划 | ✓ |
| 左栏 | `facet` kind×6 / year×N / author×10 | 三类分面（再点取消；作者多选） | ✓ |
| 结果 | `sort`×3 | created_at / 赞同 / 加入（同键翻转；不可用档 `.off`+reason） | ✓修 |
| 结果 | `toggle` / `openrow` / `rowout` / `drill` | 勾选 / 抽屉 / 移出 1 条 / 只看这一组 | ✓ |
| 结果 | `togglegroup`（分组行整组勾选） | 没有组级 `.cb`（只有 `drill`） | 差 |
| 结果 | `node`（关系图点作者） | 已接：点节点 = 作者分面（同一条 `author_id in […]`） | ✓修 |
| 结果 | `tl`（时间柱点年） | 已接：点月柱 = 那一年的 `created_at` 半开区间 | ✓修 |
| 簇图 | `clsel` / `clclose` / `clonly` / `clrecluster` | 点团 / ✕ / 只看这一团 / 重新分团（真重发阈值） | ✓修 |
| 簇图 | `clconfirm` / `clreject` | 灰：`mm-event` 是事件层的写（签字 / 否掉），这一层只读 | 灰 |
| 批量 | `zonemenu` / `pickzone`×2 / `removesel` / `clearsel` | 加进区▾ / 两个区项 / 移出 / ✕ | ✓ |
| 批量 | `exportsel` / `namesel` / `namesave` | 灰：`mm-export` 写盘、命名没有命令出口（`reason` 有原文） | 灰 |
| 批量 | `undo`（回执带"撤销"） | **没有**撤销按钮（回执带只有 ✕） | 差 |
| 人模式 | `pfacet`×6（机构/性别/粉丝量级/有内容） | 四组分面，每项点→再点取消 | ✓ |
| 人模式 | `pgroup`×4 | 不分组 / 机构 / 性别 / 粉丝量级 | ✓ |
| 人模式 | `paddfield` / `paddrel` / `pdelrow` / `prowfield` | **没有**人模式的条件构建器（四个字段由分面覆盖） | 差 |
| 人模式 | `pgroup-pick`（分组行整组选中） | 没有 | 差 |
| 人模式 | `pnode`（人模式关系图） | 关系视图只给名单 + 明说"没有边可画" | 差 |
| 人模式 | `userout`（人行"移出"） | 没有（批量移出只对内容行） | 差 |
| 加东西 | `addtab` / `addtype` / `addkeyin` / `addkeyadd` / `addurlin` / `addurladd` | 手填：类型/键/加；URL/全放进待签收 | ✓ |
| 加东西 | `addfind`（类型=用户/问题时的"找…"） | **没有** | 差 |
| 加东西 | `csvopen` / `csvfile`（从 CSV 导入） | **没有**（写操作：`mm-import` 是另一条路） | 差 |
| 加东西 | `addsearch` / `addback` / `addq` / `skind` / `sy0` / `sy1` / `addpick` / `addall` / `cartdel` / `addcommit` | 搜索 tab 全套 + 待签收车 | ✓ |
| 加东西 | `smode`（语义 / 字面） | 已接：语义走 `--statement … SIMILAR`，字面走 `--where contains` | ✓修 |
| 浮层 | `overlay`（点遮罩） | 稿子这支也是 `return`（不关）；实现同 | ✓ |
| 浮层 | `closemodal`×2 / `pkclose` / `pkovl` / `pkq` / `pksort` / `pkpick` | 关掉两处 / 选择器四件 | ✓ |
| 抽屉 | `openrow` / `closedrawer` / `drawerremove` / `drawerzone` / `drawerzone2` / `unproj` | 开 / ✕·Esc / 移出（真写）/ 加进另一个区▾ / 两个区项 / 未投影加进 | ✓ |
| 空态 | `clearall` | 清除全部条件 | ✓ |

**数**：稿子 107 个动作语义 → **一致 84**（其中 8 个是这一轮修的）、**灰 5**（都有 `reason` 原文）、**差 13**（第 5 节逐条说明）。
