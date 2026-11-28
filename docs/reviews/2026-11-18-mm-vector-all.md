# `mm-vector --all`：投影「作用域内全部活行」（2026-11-18）

**缺口**：区屏「分布」视图要把**每条语料**的语义向量点都画出来（让簇自然浮现），而
`mm-vector --project 2` 的批量只能来自 `--similar` / `--vector`——也就是"最像某句话的
前 k 条"。`--project 2 --workspace ws_x --kind answer` 不给来源 ⇒ 退 3（用法错误）。
于是**投影不了作用域内的全部**。

---

## 1. 改了什么

| 文件 | 改动 |
| --- | --- |
| `src/sentidb/cli.py` | `mm-vector` 新增 `--all`；新增 `_check_vector_all` / `_vector_all_hits` / `_live_entity_keys` / `_ExplicitIntAction`；`-k` 记 `k_given`；`_vector_project(..., fast=)`；`--all` 的 `--workspace` 提示换掉 D-54 那句（`--all` 没有 k 名额这回事） |
| `src/sentidb/projection.py` | `project_2d(vectors, *, fast=False)`：新增 **numpy 数值后端**（`fast=True`）；符号规则 `_fix_sign`、收尾口径 `_finish` **两条路共用**；缺省 `fast=False` ⇒ 既有 `px`/`py` 逐字节不变 |
| `tests/test_t07_projection.py` | 新增 4 条（见 §7） |
| `src/sentidb/ui/**` | **一个字节都没碰**（`views.py` 那句 `point["cluster"]` 只读来查证据） |

### 语义

`--all` = **不按相似度排序、不截断**，候选是作用域内**全部向量活行**：

* 作用域 = `vector_live_rows()` ∩（`--kind`，若有）∩（`--workspace` 成员集，若有）
  ∩（`--from` 制品键集，若有）；顺序按 `EntityKey` 升序 ⇒ **两次跑点的顺序一样**；
* 活行守卫：一趟 `fold` 收"实体还在"的身份集（与 `vector_top_k` 的 `get_row` 守卫等价，
  但**不物化行**——`answer` 一行 9.8 KB，82,719 行全物化是几百 MB）。逐行 `get_row`
  实测 **23.3 s**，`fold` 全库 5 个 kind 合计 ≈ 2.8 s；
* `hits` 里 `score=None`、`row=None`：`--all` 没有查询方向，"多像"不存在，**不编 0.0**；
  行内容投影一个字段都不读（`--all` 只服务投影，见下面的第 3 条冲突）；
* **不需要 `--embedding`**：一条文本都不编码，所以也没有"降级成 hash"这回事
  （那条判据管的是 `--similar`）。既有判据一条没动：`--similar` 无模型仍退 3。

### 为什么动了 `projection.py`（任务书没列这个文件，这里说清）

纯 Python 的 `_covariance` 是 `O(n·d²)` 次解释器内循环。实测（bge_full，512 维）：

| n | 纯 Python `project_2d` | numpy（`fast=True`） |
| --- | --- | --- |
| 1,500 | **20.53 s**（实测） | 0.1 s 级 |
| 8,386（answer） | ≈115 s（按线性外推，实测命令去掉 `--all` 不可得） | 命令总耗时 **3.5 s** |
| 82,719（全库） | ≈32 min（外推） | 命令总耗时 **21.2 s** |

慢到跑不完时唯一的"省时间"办法就是少投点——那是静默降级。所以加了 numpy 后端，而不是
砍样本。**不是第二套 PCA**：`_fix_sign` 与 `_finish`（解释方差 / 零方差 / 低可信）两条路
共用同一段代码，差别只有"用谁算浮点"；一致性由
`test_the_two_backends_agree` 钉住（同一批数据坐标差 < 1e-6、符号一致）。
`numpy` 本来就是 `pyproject.toml` 的运行依赖（`numpy>=1.26`）。

---

## 2. 四种冲突实测（全部退 **3**，消息可读）

命令统一为 `mm-vector --store _scratch/bge_full/mm --app-db _scratch/bge_full/app.db …`：

| # | argv 片段 | 退出码 | 消息（原文） |
| --- | --- | --- | --- |
| 1 | `--all --project 2 --similar 数据库 --embedding bge --kind answer` | **3** | ``--all`` 与 ``--similar`` 不能同时给：``--all``（作用域内**全部**活行）与 ``--similar``（按文本算查询向量、再取前 k 条）是**两个条件源**，叠在一起说不清这批点是「全部」还是「最像的前 k 条」。要全部：``--all --project 2``；要前 k 条：去掉 ``--all`` |
| 2 | `--all --project 2 --vector 0.1,0.2,0.3` | **3** | 同上句法，`--vector`（按给定的查询向量取前 k 条）也是**两个条件源** |
| 3 | `--all --kind answer`（不给 `--project`） | **3** | ``--all`` 必须与 ``--project 2`` 一起给：``--all`` 只对**投影**有意义（「作用域内全部活行」投到二维）。不给 ``--project`` 的 ``--all`` 等于另开一个「列全部向量」的入口，而 ``mm-vector`` 的表格形态是 top-k——那会变成第二条真值 |
| 4 | `--all --project 2 -k 10 --kind answer` | **3** | ``--all`` 与 ``-k`` 不能同时给：取前 k 与取全部冲突（``--all`` 已经把点数定成作用域内全部活行，``-k`` 只能改一条不存在的名次） |

第 4 条特意用 **`-k 10`（与缺省值相同）**：靠"值 != 缺省"判会把它放过去，所以 `-k` 换了
一个 Action，真的出现就记 `k_given=True`。`--all --similar X --vector Y`（两个来源都给）
也退 3，命中第 1 条同一句话。

---

## 3. 两个库的点数与耗时（真实输出）

### ① `_scratch/bge_full/mm`（全量语义库，82,719 条活向量 / 512 维）

```
mm-vector --store _scratch/bge_full/mm --app-db _scratch/bge_full/app.db \
          --all --project 2 --kind answer
```
`exit=0`，**points = 8,386**，**elapsed = 3.54 s**（含解释器与 numpy 启动）：

```
# 作用域：全部活行（--all；--kind answer），不按相似度排序、不截断
kind    src_id               px       py
answer  18728976             -0.2242  -0.0649
…
# 投影：8386 个点 × 2 维（解释方差 5.0% + 3.1% = 8.1%）
# 符号是确定的（每个主成分里绝对值最大的分量取正）：两次跑同号，界面不会左右翻转
```

`8386` 与 `vector_live_rows()` 里 `answer` 的行数**逐字相等**（`mm-info` 口径同源）。
顺带测了全库（不给 `--kind`）：**82,719 点 / 21.16 s / exit 0**（解释方差 3.4% + 2.8%）。

### ② `_scratch/zone500bge/mm`（现役区库 ws_26d9a236，**先停了 8080**）

```
mm-vector --store _scratch/zone500bge/mm --app-db _scratch/zone500bge/app.db \
          --all --project 2 --workspace ws_26d9a236 --kind answer
```
`exit=0`，**points = 676**，**elapsed = 0.91 s**：

```
# 工作区 ws_26d9a236：`--all` 直接按成员集取全部，没有『区外成员占用 k 名额』这回事
# 作用域：全部活行（--all；--kind answer），不按相似度排序、不截断
# 投影：676 个点 × 2 维（解释方差 9.3% + 3.5% = 12.8%）
```

**676 与"684 个回答成员"的差**（8 条）不是丢点：这个库里 `answer` 的向量活行只有 676 条
（全库向量活行 3,699 = pin 1274 / article 792 / answer 676 / question 628 / comment 329），
`ws_26d9a236` 的 13,910 个成员里 684 个是 answer，其中 676 条有向量。`--all` 的判据是
"**作用域内的向量活行**"，所以 676 就是全量（`defects._no_vector` 正好量这类"有行没向量"）。
顺带确认：`--workspace` 的钉版（`pin=30`）**没有**让点数变少（676 全在），坐标仍按当前版
向量算（与 `--project` 既有口径一致）。

---

## 4. 回归对照（改前 / 改后）

| 场景 | 对照方式 | 结果 |
| --- | --- | --- |
| `--similar`（hash 库 `_scratch/regress/mm`，10 条） | `git show HEAD:src/sentidb/{cli,projection}.py` 铺到 `_scratch/mmvec_before/src`，同一条 argv 两边跑 | **逐字节相同**（表格形态与 `--project 2` 形态都比了） |
| `--vector`（真库 bge_full，`--kind answer -k 10`，真 512 维向量） | 同上 | **逐字节相同**（分数与名次都在里面） |
| 既有测试 | `py -3.11 -m pytest -q tests/ -k "vector"` | **200 passed** |

`--similar` 那条的实跑输出（改后，与改前 diff 为空）：

```
score   kind    src_id  摘要
1.0000  answer  5000    数据库系统概论
0.3333  answer  5007    事务与并发控制
0.3086  answer  5001    分布式数据库原理
0.3086  answer  5008    索引结构与 B+ 树
0.1826  answer  5004    舆情感知方法
# 命中 5 条（-k 5；候选 10 条活向量；--kind answer）
```

（说明：真库 bge_full / zone500bge 记录的是 `BgeEmbedding`，`--similar` 要加载 bge 模型，
本次实测**卡在模型加载 >12 min 无输出**，所以真库的回归改用同一份 bge 向量走 `--vector`，
打分内核与 `--similar` 完全同一条 `vector_top_k`；`--similar` 的字节级对照在小库上完成。）

---

## 5. `points[].cluster` 是谁算的 —— **`mm-vector` 不算，是界面填的**

**结论：`mm-vector --project 2` 的输出里根本没有 `cluster`。** 它的点只有
`{kind, src_id, px, py}`（`cli.py:_vector_project` 里 `rows.append({...})` 就这四个键），
`src/sentidb/cli.py` 全文件没有一处 `cluster`。

那个 `"cluster": 10` 是 **`src/sentidb/ui/views.py:_projection_of()`** 在拼 JSON 时加的：

```python
owner = (clusters or {}).get("owner") or {}
for point in points:
    point["cluster"] = owner.get(str(point["src_id"]))
```

而 `clusters["owner"]` 来自 `_clusters_of()`（`views.py:2053`）：

```python
for index, entry in enumerate((document or {}).get("events") or []):
    for member in entry.get("members") or []:
        owner.setdefault(str(member.get("src_id")), index)
```

也就是 **`mm-events --workspace … --similarity … --json` 的连通分量数组下标**
（这份库自己报的方法名是 `cosine-graph/connected-components`）。

**这回答了两个担心的点：**

1. **没有第二套聚类**。`cluster` 用的就是「算·聚类」那一份 `mm-events` 读数——界面要的
   正是它，两套编号混用的事**不存在**（`mm-vector` 侧一个簇也不产生）。
2. **但那个数字不是稳定的簇 id**，是 `events` 数组里的**位置**：阈值 `--similarity` 一变、
   或作用域（`--workspace` / `--kind`）一变，同一团的序号就可能变；不在任何簇里的点拿到
   `null`。要用它必须**与产生它的那一次 `mm-events` 同一次响应**配对显示（`views.py` 现在
   就是这样：坐标与簇在同一个 document 里成对下发）。

`--all` 不改这一层：`points` 仍是 `kind/src_id/px/py`，`cluster` 仍由界面从 `mm-events` 填。

---

## 6. `mm-graph --among NAME` 的制品怎么写

**结论（实测 + 读码）：**

1. **怎么产生**：`mm-agg --by author_id --into NAME`（推荐再叠 `--kind answer` /
   `--where` 这类窗口把键集缩小）。写在 `mmcmd/aggregate.py:_write_into()`：实体维度分组
   （`--by author_id` ⇒ `LABEL_TARGETS` 给 `kind="user"`）落 `origin="rows"`，行里带
   `kind="user"`、`src_id=<user 主码>`，另带合成列 `subject_kind / subject_id`。
2. **`--top 30` 对制品无效**（重要）：`--into` 写的是**全部组**，`--top` 只影响屏幕渲染。
   实测 `--by author_id --top 30 --into follow30` 写出 **1,988 行**（= 有内容的全部作者），
   不是 30 行。要小键集请用 `--kind` / `--where` / `--since`，别指望 `--top`。
3. **NAME 落在哪**：`<store>/.results/<NAME>.jsonl`（JSONL，一行一个键）+
   `<store>/.results/<NAME>.jsonl.manifest.json`（出处/指纹，`mm-repro --check` 认它）。
   实测：`_scratch/bge_full/mm/.results/follow30.jsonl`（394,740 B / 1,988 行）。
4. **`--among` 吃什么形状**：`read_result()` 读回制品，取 `result.keys` =
   `((kind, src_id), …)`（`result.py:212`），**每一行的 `kind` 必须是 `user`**——不是就退 3：
   「``--among`` 要一份 **user** 的键集：这份制品里有 … 先用换身份那一步把它变成 user」。
   然后 `keys = {EntityKey("user", src_id)}`，再 `--workspace` 取交（若给了），逐键走一跳，
   **两端都在 keys 里**才留（`cli.py:5314` 那一句就是"诱导"）。
5. **实测边表**（`--among fewauthors`，68 个作者）：

```
from                  to
28-26-21-77-24        zhi-hu-ri-bao-51-41
feng-su-wen-63        lu-chen-xi-9-98
…
# 共 41 条边：两端都在 `fewauthors` 的 68 个键里（--direction out、--relation follow）；0 行不是错误
exit=0
```

6. **代价（如实登记）**：68 个键 **135.6 s / 141.7 s（两次实测）**，约 **2 s/键**
   ——1,988 个键的制品按比例 ≈ 1 小时，画"作者关注网"时**别直接喂全量作者制品**：
   先用 `--workspace` 取交或 `--where` 收窄。显示名走 `url_token`（`_user_token_map`
   一次全表 126,308 用户 ≈ 3.5 s），取不到就退回主码。

---

## 7. 加了哪些测试（`tests/test_t07_projection.py`，+4 条，13 passed）

1. `test_all_projects_every_live_vector_row_in_scope` —— 点数 **== `vector_live_rows()`
   里该 kind 的行数**（从库里数，**不写死**），且顺序逐个对得上；不需要 `--embedding`；
   两次跑**逐字节相同**。
2. `test_all_without_a_kind_covers_every_kind` —— 不给 `--kind` ⇒ 跨全部 kind 的全量
   （同样与 `vector_live_rows()` 对拍）。
3. `test_all_conflicts_are_all_usage_errors` —— 四条冲突各退 3，且消息点名开关
   （`-k 10` 也在里面，钉的是 `k_given`）。
4. `test_the_two_backends_agree` —— `fast=True` 与纯 Python 坐标差 < 1e-6、符号与
   解释方差一致（防止"换后端"变成悄悄换坐标）。

跑法：`py -3.11 -m pytest -q tests/test_t07_projection.py` ⇒ **13 passed**；
`py -3.11 -m pytest -q tests/ -k "vector"` ⇒ **200 passed, 3996 deselected, 40.96 s**。

---

## 8. 给界面那边的三条（只写结论，不改界面）

1. `--all` 的 argv 形态：`mm-vector --store … --workspace WS --kind answer --project 2 --all`
   ——**不要**再带 `--similar` / `-k` / `--embedding`（前两个退 3，`--embedding` 无用）。
2. `--project 2` 输出仍是表格 `kind src_id px py`（`#` 开头是说明行）；`points` 与
   `command` 那个 JSON 形状由界面自己拼——**`command` 要照抄真实 argv**，否则"可复现"是假的。
3. `cluster` 只能来自**同一次** `mm-events` 的 `events` 下标，别跨请求缓存它当 id 用。
4. 8080 已按任务书**起回**（`mm-ui --store _scratch/zone500bge/mm --app-db … --port 8080`）。
