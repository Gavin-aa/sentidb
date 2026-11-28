# 区屏七处「语义」修复 · 停工交接（稿子锚点 + 已改到哪）

> 时间：2026-11-17 17:08:28（`datetime.now()`）
> 状态：**按 lead 指令停手**。代码停在"语法自洽、没有半截编辑"的位置。
> 这一份的用处：**下一位接手的人不用再 grep 一遍稿子**。每条都留了行号 + 原文。
> 我**没有**在浏览器里点过任何一条（所以清单里一条 `🔧 已修（待复验）` 都没敢写）。

## 0 · 一句话教训（先看这个）

我（以及上一轮）全部是 **grep 稿子的 HTML/CSS 文本、再用推理重建 JS 行为**。
重建必然发明。lead 的两次点击就否定了我推出来的 ①（`Shift+点` 是我们发明的，
稿子根本没有 modifier）。**接手请先开 `21-prototype-v7-io.html` 点一遍，再读代码。**

已核对的硬事实（可直接引用）：

* `21-prototype-v7-io.html` 全文 grep `shiftKey|ctrlKey|metaKey|altKey` ⇒ **0 命中**。
* 稿子是**静态原型、没有数据**：`TOTAL = 486213`、`张三/李四`、`publish: '2026-10-01'`、
  `((e1*31+e2*17) % 37) < 3` 的边、`clusterModel(items)` 自己算几何位置 —— 全是占位。
  **结构 / 类名 / 栅格 / 手势 / 文案口吻** 是规格；**数字 / 边 / 簇 / 名字** 要换成真的，
  且能追到一条命令。凡写「稿子没有 / 偏离稿子」的地方都要重想：是稿子**表达不了**（我们补），
  还是稿子**表达了但我们没做到**（照做）。

## 1 · 七条逐条状态

| # | 条目 | 状态 | 一句话 |
|---|---|---|---|
| ① | 六个类不能多选 | **改到一半** | 后端能收 `kind=ALL` 并按六类展开；**前端未改**（仍发单类、仍是替换+Shift） |
| ② | 左栏分面计数是区级 | **改到一半** | 后端三条分面改成 `filtered(skip)` 口径；**前端未改**（没发两条"去掉自己那维"的谓词） |
| ③ | `voteup_count` 能选但必报错 | **改到一半** | 后端加了逐类 `present_by_kind`；**前端未改**（option 还没 `disabled`） |
| ④ | 关系视图画真边 | **改到一半** | 后端 `_network_of()` + `network` 载荷已就位；**前端 `graphView()` 未改** |
| ⑤ | 分布视图位置无意义 / 点不开 | **未开始** | 只做了诊断（四条病因见 §5），一行代码没动 |
| ⑥ | 人模式与稿子不一样 | **未开始** | 只读了稿子的锚点（§6） |
| ⑦ | 「只看这一簇」回表页就崩 | **未开始** | 报错原文已复现、根因定位到行（§7） |

`pytest tests/test_ui.py` **没跑**（没到验收）。已过的两道门：`node --check workspace.js` OK
（本文件不改 JS）、`py -3.11 -c "import sentidb.ui.views"` OK。

**线上 8080 仍是旧代码**（PID 19400 启动后没重启过），所以我的后端改动**现在不生效**；
下一次重启才会带上。

## 2 · ① 六个类多选

**稿子原文（`runAction`，L4340-4346）**

```js
    case 'cls':
      var li = state.classes.slice();
      var ati = li.indexOf(ds.val);
      if (ati >= 0) li.splice(ati, 1); else li.push(ds.val);   // 每次点击都是 toggle
      state.classes = KIND_ORDER.filter(function(x){ return li.indexOf(x) >= 0; });
      render(); return;
```

（L4642-4646 是同一段逻辑的副本，走 `classChip` 那条路，也**没有** modifier。）

**「空数组」算什么 —— 稿子两处都回答了**

```js
// L1716  matchConds()
if (skip !== 'kind' && state.classes.length && state.classes.indexOf(it.kind) < 0) return false;
//        ↑ 空数组 ⇒ length 为 0 ⇒ 这个条件整个不生效 ⇒ 六类都留下
```

```js
// L2169-2172  cmdLines()
var kinds = state.classes.length
  ? KIND_ORDER.filter(function(k){ return state.classes.indexOf(k) >= 0; })
  : KIND_ORDER.slice();          // 空 ⇒ 六类全写进 --kind
```

⇒ **空 = 全选，且命令把它展开成六类**。不是"什么都不查"，也**不许**用"至少留一类"挡回去。

**我们原来（`screens/workspace.js` L1333-1358，连注释一起，注释就是那段发明）**

```js
  /** 「查哪些类」的点击语义：**点一下只看这一类**（换类）；**Shift+点**加到已选里（多选）。
   *  稿子是纯多选。但"我点「文章」想看文章"是最常见的那一下：… */
  function toggleClass(kind, additive) {
    if (additive) { … } else if (state.classes.length === 1 && state.classes[0] === kind) {
      band("已经是「只看这一类」了：再点一次不会把类清空（命令需要至少一类）", true); return;
    } else { state.classes = [kind]; }
```

**现在（后端，`views.py` `workspace()`）**

```python
    want_all_kinds = any(str(piece).upper() == "ALL" for piece in kinds)
    if want_all_kinds: kinds = []
    ...
    if want_all_kinds:
        pool = member_kinds or live_kinds or []
        kinds = sorted(pool, key=lambda one: CLASS_ORDER.index(one)
                       if one in CLASS_ORDER else len(CLASS_ORDER))
```

实测（`_views_workspace(C, {'ws_id':['ws_8cacb36d'],'kind':['ALL'],'only':['facets']})`）：

```
classes : ['answer', 'article', 'pin', 'comment', 'question', 'user']
```

**还剩什么（前端）**

1. `toggleClass()` L1339-1358 → 照 L4340 改成纯 toggle，删掉 `additive` 与那条 `band()` 拦截；
   全不勾时 `state.classes = []`。
2. `params()` L368 `if (state.classes.length) out.kind = …` → 空时发 `kind=ALL`。
3. 左栏 `facet(...)` 的 title（L2017-2018）删掉「Shift+点加到已选里」。
4. 六类全选 + 有时间条件时：`user` 没有 `created_at`，`shared_columns` 会把它剔掉、
   `clauseOf` 返回空串并 warn（这条**已经**实现了，见 L1400-1422 / L1465-1479）——
   但**年份分面会整条失败**，见 §3 的"已知不完整"。

## 3 · ② 左栏分面计数

**稿子原文（`renderRail` L3007-3009 + `filtered` L1734-1740 + `matchConds` L1715-1732）**

```js
  var kindItems = filtered('kind');
  var yearItems = filtered('year');
  var authorItems = filtered('author');
```

```js
function filtered(skip){
  var items = memberItems(), out = [];
  for (var i = 0; i < items.length; i++){
    if (matchConds(items[i], skip)) out.push(items[i]);
  }
  return out;
}
```

```js
function matchConds(it, skip){
  if (skip !== 'kind' && state.classes.length && state.classes.indexOf(it.kind) < 0) return false;
  for (i = 0; i < state.rows.length; i++){
    r = state.rows[i];
    if (skip === 'year'   && r.t === 'field' && r.field === 'created_at') continue;
    if (skip === 'author' && r.t === 'field' && r.field === 'author_id')  continue;
    if (!rowMatch(it, r)) return false;
  }
  …  orGrp 也要生效 …
}
```

⇒ 标准分面搜索：**每组计数 = 其它条件都生效、这一组自己不生效**的结果集。
三条的谓词各去掉自己那一维，**不是**在区级数上乘系数。

**我们原来（`views.py` L2407-2419 + L2428-2432 + L2470-2479，旧版）**

```python
    # 分面「类」：**从 --members 那一份数**（不另调命令 ⇒ 两处同源）
    for item in members: kind_counts[str(item.get("kind"))] += 1        # ← 区级，永不随筛选变
    …
    agg_code, agg_doc, agg_text = _json_of(run, ["mm-agg", "--json", *base,
        "--workspace", ws_id, "--kind", kind, "--by", "author_id", "@year", …])
        # ↑ 没有 --where / --since / --until ⇒ 年份与作者也是区级（这一类全部）
```

于是"筛完只剩 6 条，左栏还写 684"。

**现在（`views.py`，新增块，注释里抄了稿子那两段）**

* `facet_where` = 页面给的完整谓词（**不含 kind**，kind 是单独的 `--kind`）→ 给**类**分面：
  `mm-agg --workspace <ws> --kind <区里全部类> --by kind [--where <facet_where>]`
* `facet_where_year` / `facet_where_author` = 页面给的"去掉自己那一维"的谓词 →
  分别给 `--by @year` 与 `--by author_id`
* 载荷新增：`facets.kind_zone_counts`（区级那份，留着对照）、`facets.kind_scope`
  （`filter` / `zone`）、`facets.where` / `where_year` / `where_author`、`facets.commands`（三条命令原文）
* 时区跟着 `--by @year` 那次一起回来（**没有**为问时区多跑一条命令）

**实测（in-process，同一份库）**

```
default(answer) counts {"user":10144,"pin":1331,"article":794,"answer":684,"question":628,"comment":329}
                years  [('2026',565),('2025',62),('2024',16)]   authors 10 + 43
kind=ALL        counts 同上（无筛选时与区级相同，符合预期）
                years []   authors 10 + 240   note: 年份分面：用法错误：--by @year 需要 created_at，
                                                      而 user 没有这一列…
```

默认单类路径**与旧读数逐字相同**（2026=565 / 作者 10+43），说明没把老行为改坏。

**已知不完整（必须接着做）**

1. 前端还没发 `facet_where_year` / `facet_where_author`。我**故意**让缺省时退到 `None`
   （= 这一维不设条件 = 旧行为），**没有**退到完整谓词 —— 后者会把年份条件套在年份分面上，
   点一下 2026 其它年份全变 0，比不修更坏。
2. `kind=ALL` 时 `--kind` 含 `user`，而 `user` 没有 `created_at`/`author_id`
   ⇒ `--by @year` 退 1、年份分面为空。**现在至少是"说出来"**（`facets.note` + `facets.error`，
   见 `views.py` 那段 `silent` 代码），不是静默给空。
   真修法：**facet 的 kind 集合要按"这一维有没有那一列"筛一遍**（`user` 剔掉；`author_id`
   还要剔 `question`）。这一步**没做**。
3. 验收口径（用户要的）：随便加一个条件把命中降到 N，**左栏每组的和 == N**（除被跳过那组）。
   现在后端已按此口径，但**没在页面上验过**。

## 4 · ③ `article.voteup_count` 能选但必报错

**稿子原文**

```js
// L2442-2455 fieldSelHTML：结构就是"禁用的 option + 括号里说清哪一类没有"
html += '<option value="' + c.k + '"' + (r.field === c.k ? ' selected' : '') +
  (en ? '' : ' disabled') + '>' + c.k + (miss ? '（' + miss + '没有这一列）' : '') + '</option>';
```

```js
// L1568-1579 colEnabled / colMissing：判据是"勾中的**每一个**类都要有这一列"
function colEnabled(col, classes){
  if (col.avail === 'user') return classes.length === 1 && classes[0] === 'user';
  if (col.avail === 'all') return true;
  return classes.every(function(k){ return col.avail.indexOf(k) >= 0; });
}
```

⚠️ 稿子的 `voteup_count` 写的是 `avail:'all'`（L1496），因为它**没有数据**、不知道
`article` 那一列全空。**这是稿子表达不了的一格**，不是它错。我们这边有读数。

**我量到的真读数（`mm-profile`，`_scratch/zone500/mm`）**

| 列 | 读数 |
|---|---|
| `article.voteup_count` | `n_present=0` / `n_missing=794` / `state=all_null` |
| `article.comment_count` | `n_present=0` / `n_missing=794` / `all_null` |
| `article.like_count` | 794 有值（`n_zero=468`） |
| `article.favorite_count` | 794 有值 |
| `answer.like_count` | **0 有值**（`mm-profile` 的 `cross_type_heat`：`{"kind":"answer","live":684,"missing":684,"n_present":0}`） |
| `user.follower_count` | 8220 有值 / **1924 是 None** |
| `user.answer_count` / `articles_count` | 9623 / **521 是 None** |
| `user.voteup_count` / `thanked_count` / `found_via` | 全 0 有值 |

**新发现（比 ③ 本身更要紧）：「`present>0` 但含 None」照样会退 1，而且没有任何谓词能救**

```
$ mm-relational --kind user --where "follower_count >= 1000"
错误：user.follower_count 上的比较做不了：这一行里是 NoneType（None），而谓词里的字面量是 int（1000）。
      `表.列` 的字面量类型契约在 `relational/schema` 那一侧，本执行器不做隐式转换…
$ mm-relational --kind user --where "follower_count >= 1000 and follower_count != null"
用法错误：--where 解析失败：user.follower_count 后面需要一个值，收到 'null'
```

谓词语言**没有** null 判定（`src/sentidb/predicate.py` 里没有 `null` 字面量），
`executor.py` L494-532 的 `Compare` / `Between` 撞上 `None` 是 `TypeError → ValueError`。
`sentidb/relational/executor.py` L533 那条 `InSet` 走 `_loose_eq`、**不报错**——所以只有
`in` 是安全的。要在半空列上做区间，只能用 `src_id in [<有值的那批>]` 键集守卫
（区里 250 人只有 **8** 人有 `follower_count`，见 `mm-profile → follower_output`）。

**我们原来（`workspace.js` L1415-1427 + `clauseOf` L276-279 + `clauseWarn` L1473-1479）**

option 文案已经写「（这一类 0 条有值）」，`clauseOf` 也确实**不发**谓词，行下 warn 写清了原文。
**与稿子的差**：option **没有 `disabled`**（稿子是禁用的），而且判据只看**主类**
（`columns.items` 是 `column_present.get(kind)` 摊出来的）。

**现在（后端）**：`columns` 载荷新增 `present_by_kind` + `kinds`（`views.py`，注释写明
"多选类时页面要看这一列在**每一个**勾中的类上都有值吗"）。**前端未改**。

## 5 · ④ 关系视图：真边怎么取（含"为什么不是逐对查询"）

**稿子原文（`graphHTML` L3378-3429）**

```js
  var nodes = order.map(function(n){ return {name:n, n:counts[n]}; })
    .sort(function(a, b){ return b.n - a.n; }).slice(0, 30);          // L3386-3387
  …
    var ang = (j / nodes.length) * Math.PI * 2 - Math.PI / 2;         // L3391
    var rad = 132 + (j % 4) * 22 + ((j * 37) % 17);                   // L3392
    nodes[j].r = 5 + Math.sqrt(nodes[j].n) * 2.2;                     // L3395
  …
      if (((e1 * 31 + e2 * 17) % 37) < 3){                           // L3401 ← 占位
        edges += '<line … stroke="#DCD5C6" stroke-width="1"/>';        // L3402-3404
```

```js
// L3421 vizhead 自己就写着
'<span class="note2">节点 = 作者（最多 30）· 大小 = 条数 · 连线 = 假的关注关系 · 点节点按作者筛</span>'
```

⇒ `r = 5 + sqrt(n)*2.2`、线色 `#DCD5C6`、`data-act="node"`、`slice(0,30)` 是**外观与交互规格**；
那批边是"没有边数据时把网的样子表达出来"的占位。

**命令面能给的（我把四条都试过）**

| 命令 | 能给的 | 不能给的 |
|---|---|---|
| `mm-graph --seed X --hops N --json` | `layers[].nodes[]`（按最短距离分层） | **没有边列表** |
| `mm-graph --direction {out,in,both}` | 三档都有（`--help` 原文：out 关注 / in 粉丝 / both 无向） | — |
| `mm-graph --among NAME` | 诱导子图 | 要**制品**，`--into` 会写 `<store>/.results/` ⇒ UI 层禁写盘 |
| `mm-graph-stats --mode degree/components/community` | 度数 / 连通分量 / 社群 | **也没有边** |

页面里**一条边都没有**。所以真边只能这样拿：**起点 + 它的 1 跳邻居**——
1 跳的每个节点**都**是起点的邻居，所以"起点→它"每条线都是真边；2 跳只保证"经由某个
1 跳节点可达"，直接连到起点就是**假**的（所以我只画 1 跳）。

**实测耗时**（这份库，绝大多数是解释器启动）：`mm-graph --hops 1` ≈ 1043ms、
`mm-agg` ≈ 774ms、`mm-graph-stats --mode degree` ≈ 981ms。
⇒ 逐个起点去凑 12~30 个节点的边 = 12~30s，**不能这么做**。

**现在（后端，`views.py` `_network_of()` + `workspace()` 的 `network` 块 + `server.py` 路由的
`net_seed` / `net_hops`）**

```
mm-graph --workspace <ws> --seed <url_token|主码> --hops 1 --direction both --json
→ network = {center, nodes[](邻居), edges[[起点,邻居],…], total, command, error}
```

`--workspace` 的语义是"**两端都在区里**"，与这一屏"区"的取景一致。
载荷 `network` 已挂在顶层（`"network": network`），只在页面给 `net_seed` 时算。

**还剩什么（前端 `graphView()` L3012-3078 未改）**

1. 现在是"10 个作者绕一圈 + 中心黑点 + `#E4DFD5` 的放射线"，线是**它自己画的**（不是边）。
2. 要改成：中心 = `network.center`，环 = `network.nodes`，线 = `network.edges`（真边），
   线色 `#DCD5C6`，半径 `5 + sqrt(该节点在当前结果里的条数)*2.2`（没有条数就是 0 ⇒ r=5），
   点节点 → 落 `author_id` 条件（`authorPicks`，稿子 `authorPicked`）。
3. **截断必须写出来**：稿子 `slice(0,30)`；邻居超过 30 时要写"只画 30 个，共 N 个"。
4. 起点怎么定：当前结果里条数最多的那位作者（`rows.table` 里数），或已选的 `authorPicks[0]`；
   换起点 = 一次 `mm-graph`（~1s），要放在显式动作上，不要每次重绘都发。

## 6 · ⑤ 分布视图：位置与簇无关 + 点不开（**未开始，但病因已定位**）

**稿子原文（`clusterModel` L3214-3305 + `clusterHTML` L3307-3373）**

```js
    var cells = clCells(k), vis = [];                       // L3249
    var cell = cells[i % cells.length];                     // L3255 ← 每个簇占一个格子
    gl.cx = cell.x + cell.w / 2;  gl.cy = cell.y + 100;     // L3256-3257
    gl.rx = Math.min(146, cell.w * 0.30);  gl.ry = 38;      // L3258-3259
    …
      var a = rnd() * Math.PI * 2;                          // L3280 ← 成员在椭圆内散开
      var rad = Math.pow(rnd(), 1.3) * 0.86;
      pts.push({x:gv.cx + Math.cos(a)*gv.rx*rad, y:gv.cy + Math.sin(a)*gv.ry*rad, it:gv.members[j]});
    …
  /* 未归类：空心灰点，落在团与团之间的空隙 */              // L3289-3301
```

```js
// L3372 图内说明
'<text class="clnote" x="14" y="' + (CH - 8) + '">位置只用来铺开，不承载含义</text>'
```

⇒ 稿子的做法是 **按簇分块摆放**（同簇一个格子、成员在椭圆内散开、簇与簇留白），
不是"把真实坐标画出来"。这条正是用户要的"看起来对"。

**我们原来（`distributionView()` L2749-3010 + `_projection_of()` `views.py` L1624-1671）**

点坐标 = `mm-vector --project 2` 的 `px/py`（PCA 合成列）；簇块 = 从这些点的 bbox 反算
（L2885-2890 `Math.min/max`）⇒ **位置与簇无关**，簇越界重叠。

**点不开的四条病因（读码 + 读 CSS 定的，未在浏览器复现）**

1. `workspace.css` L918 `.ws-screen .clwrap .cl-face{pointer-events:none}` ⇒
   **团块主体不接点击**，只有 3.2px 的点和标签能点中；551 团/600 点叠在一起时基本点不到。
2. **单点团永远是死点**：单团走 L2854-2871 那支，只设 `state.clSel`；浮层只在 ≥2 条那支
   算 `selected`（L2894）⇒ 点了**不会出现浮层**。清单 #31 记的"点最大那团却开出单点团"
   也是这条：单点圆点叠在团块上面。
3. 标签只给**最大 8 团**（L2847-2850），其余团没有可点的文字面。
4. `.cl-dot` 只带 `data-id`、**没有点击处理**（L2908-2917）⇒ "点节点看这条内容"做不到；
   稿子同款是冒泡到 `.clg` 的 `clsel`（点=开团），所以"看内容"要靠浮层的「只看这一团」。

**改法（照稿子）**：簇先定格子（`clCells` 那种网格，按团大小排）、成员在椭圆内确定性散开
（用 `hashStr`+`mulberry32` 那种可复现随机器，别用 `Math.random`）、未归类点塞空隙；
`cl-face` 恢复可点（网格式布局后不会互相抢）、单团也给浮层、点团 → 浮层（簇 N · M 条 /
只看这一团 / 命名并确认 / 标记为不是一团 / ✕ —— 稿子 `.clpop` L3350-3358 四个按钮）。

> 提醒：那两个禁用按钮（命名并确认 / 标记为不是一团）是 `mm-event-sign` 的**写操作**，
> 只读层确实做不了。按新框架这要写"命令层的只读出口不存在"，不是"稿子多画了"。

## 7 · ⑥ 人模式（**未开始**，锚点已读全）

**左栏（`renderRailPeople` L2941-3003）**：四组 `bar()` 分面，标题文字分别是
`机构` / `性别` / `粉丝量级` / `是否有内容`；**每组的计数各来自自己的 `peopleFiltered(skip)`**：

```js
  var orgList  = peopleFiltered('org');      // L2943
  var genList  = peopleFiltered('gender');   // L2944
  var tierList = peopleFiltered('followers');// L2945
  var hasList  = peopleFiltered('content');  // L2946
```

```js
// L1840-1853  peopleFiltered：与 matchConds 一个口径，skip 掉自己那组
for (var j = 0; j < state.pRows.length; j++){
  if (!pRowMatch(list[i], state.pRows[j], skip)){ ok = false; break; }
}
```

四组的具体选项：机构(机构/个人) · 性别(`'1'`男 / `'-1'`女 / `'0'`其它 / `'u'`未知，L2977) ·
粉丝量级 4 档（`P_TIERS`，L2985）· 是否有内容(有内容/没有内容)。

**结果区四列栅格（CSS L540-541）**

```css
  .rhead.ppl{grid-template-columns:16px 1fr 64px 96px}
  .grow.ppl{grid-template-columns:16px 1fr 64px 96px}
```

**表头 / 行 / 分组（L3565-3604）**

```js
function peopleHeadHTML(){           // L3565
  return '<div class="rhead det"><span></span>' +
    '<span>昵称 · 主页段 · 粉丝 · 回答</span>' +
    '<span class="sorts">共 <b>' + (state._pusers || []).length + '</b> 人 · 按粉丝降序</span></div>';
}
function peopleRowHTML(u){           // L3571：昵称 + 机构/VIP 徽 + 主页段 · 粉丝 · 回答 · 区里 N 条 + 「移出」
function peopleGroupHTML(groups, total){   // L3588
  var head = '<div class="rhead grp ppl"><span></span><span>' + pGroupLabel(state.pGroup) +
    '</span><span class="r">人数</span><span class="r">' + mLabel + '</span></div>';
  … '<div class="grow ppl" data-act="pgroup-pick" data-key="…">' …
  return head + rows + '<div class="rfoot">' + groups.length + ' 组 · 共 ' + total + ' 人 · 按 ' + mLabel + ' 降序</div>';
}
```

**面板（`peoplePanelHTML` L2719 附近，lead 给过原文，我核过行号对得上）**

```js
var rowsHTML = state.pRows.length
  ? state.pRows.map(pRowHTML).join('')
  : '<div class="cnd-sub">还没有条件，命中就是这个区的全部用户。</div>';
var addRow =
  '<span class="addcond" data-act="paddfield">+ 字段条件</span>' +
  '<span class="addcond" data-act="paddrel">+ 关系条件</span>' +
  '<div class="cnd-sub">用户没有时间列，按时间筛不了</div>' +
  '<div class="cnd-sub">用户没有正文向量</div>';
```

**「算」四档 + 度量（`pGroup` L1404、`pGroupLabel` L1855-1857、`peopleGroups` L1859-1884）**：
`none/org/gender/tier`，`pGroup !== 'none'` 时多一个度量下拉 `[['avgFollow','平均粉丝'],['count','条数']]`，
组按 `measure` 降序（L1882）。

**可用字段（`P_FIELDS` L1797 起，8 个三档）**：`user` / `gender` / `is_org` / `is_vip` /
`follower_count` / `answer_count` / `articles_count` / `has_content`；下拉只给 6 档
（`user` 与 `has_content` 由点图 / 点分面冒出来）。

**关系行（`pRowHTML` L2666 起）**：`rowstart`（选一个区内用户）+ `rowhops`（1~3，缺省 2）+
`rowdir`（`out` 他关注的 / `in` 关注他的 / `both` 双向）。

**我们现在的（`workspace.js`）**：只有 `railPeople()` L2083-2122 的**四个固定 chip** +
`peopleFiltered(skip)` L2124-2150（这一支其实已经照了 skip 口径）+ `peopleGroupsOf` L3187。
**没有** `pRows` 条件行、两个 `addcond` 入口、8 字段与算子、`hops`/`dir`、度量下拉、那两句说明。

**命令面事实（我量过，接手直接用）**

* `mm-graph --direction {out,in,both}` 三档都支持 ⇒ 稿子的三档 dir 能做成真的。
* `mm-profile --kind user`：`follower_count` 8220/10144、`answer_count` 9623/521、
  `articles_count` 9623/521、`voteup_count` **0**、`thanked_count` **0**、`found_via` **0**；
  另有 `detail_state` / `depth`（UI 上仍照稿子，不新增字段）。
* **区内 250 人里只有 8 人有 `follower_count`**（`mm-profile → follower_output`：
  `{"authors":250,"missing":242,"with_follower_count":8}`）⇒ "按粉丝筛"在这个区几乎筛不动，
  必须当场写出来（`present` 的口径）。
* 半空列做区间会退 1（见 §4），要么用 `src_id in [...]` 键集守卫，要么在已取回的
  `people.rows`（这本身就是 `mm-relational` 的输出）上求值并把命令原文印出来。

## 8 · ⑦ 「只看这一簇」回表页就崩

**报错原文（我复现过，逐字）**

```
$ mm-relational --kind answer --where "src_id in ['2071244304811611237']"
用法错误：--where 里的 src_id 是**数字列**，而字面量 '2071244304811611237' 是字符串：
去掉引号写成 2071244304811611237（字符串比较会给出'错了但不报错'的答案：`11 > '100'` 在字符串序里是 True）
```

**引号是哪来的（前端，`composedWhere()` `workspace.js`）**

```js
    if (state.clusterPick) {                                       // L345-349
      parts.push("src_id in [" + state.clusterPick.src_ids.map(function (value) {
        return "'" + String(value).replace(/'/g, "") + "'";         // ← 无条件加引号
      }).join(",") + "]");
    }
```

`state.clusterPick.src_ids` 来自 `mm-events` 的 `events[].members[].src_id`（JSON 里是字符串），
而 `src_id` 是数字列 ⇒ 拼进 `in [...]` 就带上了引号。（`authorPicks` L340-344 同一写法，
但 `author_id` 是 hex 字符串列，那里**是对的**。）

**现成的正确助手（都有，只是没在这条路上用）**

* 前端 `quoted(name, value)` L250-254：`if (numericColumn(name) && /^-?\d+…$/.test(raw)) return raw;`
* 后端 `_literal(kind, src_id)` `views.py` L2988-2991：数字列不加引号 —— 但它只用在
  `_row_of()` 的单条点查上，**没有**用在任何 `in [...]` 列表上。

**统一改法**：一个函数 `predicateLiteral(column, value)`（数字列不加引号），
`clusterPick`（L345-349）、`authorPicks`（L340-344）、年份区间（L335-339）、
人模式 `between` 全部走它；后端把 `views.py` 里散着的 `"'" + … + "'"`（如 `author_clause`
L2252 附近、`_author_ids_where`）也收口到 `_literal` 的同一判据上。

**附带那条「面板语句 ≠ 实际执行语句」**

* 面板是**页面自己拼**的：`commandLines()` L1830-1876（`where` 走 `composedWhere()`，
  但 `--kind` 用的是 `state.classes.join(" ") || "…"`，关系条件落成的那段 `author_id in [...]`
  **根本没进预览**）。
* 真正执行的是服务端：`rows.command` / `rows.where`（`views.py` 载荷里已经在）、
  `semantics.command`、以及我这次新加的 `facets.commands`。
* 而且 `composedWhere()` → `clauseOf()` L267-279 会**静默丢掉**两类条件：
  `present=0` 的列、切类后"这一类没有的列" ⇒ 预览里有、执行里没有（或反之）。
* **改法**：预览直接读服务端回显（`data.rows.command` / `data.semantics.command` /
  `data.facets.commands`），不要在前端重拼一遍。这样"显示的 = 执行的"是结构保证，不是自觉。

## 9 · 我发现了但**没修**的（下一个坑，按危险度排）

1. **半空列根本没法用谓词表达**（§4）：`follower_count` 这类 `present>0 & missing>0` 的列，
   `>=`/`between` 必退 1，语言里没有 null 判定，`in` 才是安全的。这会影响 ③⑥ 两条的实现方式。
2. **`mm-agg --by @year` 撞上 `user`**：六类全选时年份分面整条失败（§3）。需要"facet 的 kind
   集合按这一维的可用列过滤"。
3. **`only=` 局部请求会让 `columns_by_kind` 为空**：我这次的 `missing_facet_columns` 判据
   已改成"没算 ≠ 没有"，但同类写法别处还有（`shared_columns` 在 `only=facets` 时也是空，
   `clauseWarn` 的判据会跟着退化）。
4. **`_projection_of` 用 `--kind kinds[0]` + `-k 600`**：多类时只有第一个类进投影，
   其余类的点会被静默丢掉（分布视图会显示"这一类"的点）。
5. **稿子 `.clpop` 是四个按钮**（L3350-3358：只看这一团 / 命名并确认 / 标记为不是一团 / ✕），
   我们把后两个做成 `disabled` + title。这是 `mm-event-sign` 的写操作，只读层做不了 —— 按新框架
   要写成"命令层没有只读出口"，不是"稿子多画了"。
6. **`peopleGraphHTML`（L3608-3648）也是同一套伪随机边** + `data-act="pnode"`，
   人模式的"关系"那一档要么同 ④ 一样画真边，要么照稿子说不画。**没碰**。

## 10 · 我改动过的文件（方便回滚/继续）

| 文件 | 改了什么 | 风险 |
|---|---|---|
| `src/sentidb/ui/views.py` | `workspace()` 新增 4 个 kwarg（`facet_where_year` / `facet_where_author` / `net_seed` / `net_hops`）；`kind=ALL` 展开成六类；分面块整体改成三条 `mm-agg`（`facet_agg` / `by_kind_counts`）；`_network_of()` 新增；`columns.present_by_kind` / `columns.kinds` 新增；`facets` 载荷新增 `kind_zone_counts`/`kind_scope`/`where*`/`commands`；顶层 `network` | **前端没跟上**：`net_seed` 不发 ⇒ `network=None`；两条 facet 谓词不发 ⇒ 年份/作者仍是旧口径（故意） |
| `src/sentidb/ui/server.py` | `/api/workspace` 路由透传 `facet_where_year` / `facet_where_author` / `net_seed` / `net_hops` | 低（纯透传） |
| `screens/workspace.js` / `.css` | **一个字都没改** | 无 |

改动性质：全部是**只读命令的编排**，不写盘、不碰 `mainlib.*` / `reader.*` / `admin.*` / `app.js`。
`_scratch/zone500` 的数据**没动过**（没有加/删任何成员）。
