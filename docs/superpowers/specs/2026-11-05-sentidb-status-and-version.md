# 未知平台字段「忽略但点名」+ 两条只读命令 `mm-status` / `mm-version`（子项目 2）

> **状态**：待实施（本文件先于代码落盘；实施顺序见同名 plan）。
> **上位**：`docs/superpowers/specs/2026-10-24-sentidb-charter.md` + `DECISIONS.md`（本轮从 `D-77` 起）。
> **前一份 spec**：`docs/superpowers/specs/2026-11-05-sentidb-single-entity-mapping.md`（子项目 1.6，已收口：注册表 39 / 22 条 `mm-*`）。
> **关联但本轮不改**：`docs/superpowers/specs/2026-11-04-sentidb-mm-web-console.md`、
> `docs/superpowers/specs/2026-11-05-sentidb-crud-interaction.md`（主控正在改，本轮**一个字节都不碰**）。
>
> ⚠️ 本文件**不写 `文件:行`**：本仓的规矩是注释与断言里不钉行号（行号会随下一次改动漂）。定位一律用**函数名 / 常量名 / 语句原文**。
> ⚠️ 引用 `DECISIONS.md` 一律写两位形式：`D-43` / `D-54` / `D-76`。

---

## 1. 问题一：平台每加一个字段，入库就全线挂掉（A）

### 1.1 实测事实（不是推测）

| 事实 | 读数（2026-11-05，本机） |
|---|---|
| 实时响应里有 `exposed_medal` | 真发 HTTP 取 `members/000694b0d4a28fb13c524b5e1ce3d1a0` ⇒ 顶层 **25** 个键，`exposed_medal` **在** |
| 录制里有没有它 | `data/crawl/raw/*__profile_p0.json`（4.9 万份）逐份查 `exposed_medal` ⇒ **0 命中** |
| 同一个 id 用录制走装载器 | 子项目 1.6 的全量扫查 **0 失败**（录制里根本没有那个字段） |
| 同一个 id 走 `mm-corpus-add`（实时） | **失败**：`user 的响应里有**没登记**的平台字段：exposed_medal …` |

### 1.2 为什么"拒绝"在**这个**场景是错的默认

`project_payload` 的第 4 道闸（未登记字段）当初的理由是**对的**：「静默丢弃会让『这条数据缺了什么』永远查不出来」（`D-76` ④、M6）。但它把两件事合成了一件：

1. **我们读错/漏读了一个已知形状的字段**（例如平台把 `voteup_count` 改名）——这种必须响；
2. **平台新加了一个我们暂时不携带的字段**（`exposed_medal` 是展示装饰）——这种不该让**整条入库**停下来。

对"抓外部不断演化的 API"来说，第 2 种是**常态**，而当前的默认把常态变成了停机事故：**平台每加一个字段，入库就全线挂掉**。把 `exposed_medal` 单独塞进忽略表只是把下一次挂起延后（下一版平台再提名一个新字段，同一条路再挂一次）——那是治症状，不是治策略。

### 1.3 改成什么（三条，缺一不可）

1. **默认：忽略未登记字段，但必须点名。** 点名写进**返回值**（`ProjectedRow.ignored_fields`，见 §3.1）**与 CLI 输出**（`忽略了这些没登记的平台字段：…`）。**不许静默**：任何一条能让"忽略"这件事查不出来的实现都不合格。
2. **`--strict-fields` 开关：恢复拒绝。** 既有 M6 判据（"未知字段不许被当成列静默吃下"）改用这个开关跑，**原意一字不动**。
3. **登记 `D-77`**（主表 + 分级表各一次）：说清"为什么默认忽略、为什么保留严格档"，并 `supersedes` `D-76` ④ 那句"逐个报错"作为**默认**读法。

**不做**：不把 `exposed_medal` 加进 `PLATFORM_IGNORED`。忽略表是"**明确不携带**的已知字段清单"（带理由的分组），不是"任何没登记的字段都自动进这里"——把新字段塞进去会让忽略表失去"我们逐条看过它"的含义，也就是 `D-76` ④ 那条闸存在的意义。

---

## 2. 问题二：前端的两个 CRUD 设计缺两个只读出口（B）

### 2.1 按钮"点之前"就要说出状态（`R2 状态先于动作`）

今天要回答"这条在不在库 / 在这个区 / 是不是墓碑 / 还在哪些区"，前端只能拼 `mm-relational --id` + `mm-workspace --members`：

* `mm-relational --id` 对"库里没有"与"墓碑"给的**不是预检语义**（它不是为"点按钮之前"设计的）；
* **"还在哪些区"拼不出来**——没有任何命令按 **key** 反查"哪些区里有它"（`mm-workspace --members` 的方向相反：给区、列成员）。

### 2.2 "看变化"没有 CLI 出口（"赞 98 → 赞 120"）

引擎有 `read_at(seq)`（`D-08` 明确"引擎层做、CLI 归 spec-4 的 plan"），而 `cli.py` 里 `read_at` **2 处注释、0 处调用**。前端要展示"上一版 vs 这一版哪一列变了"，今天只能自己读库。

### 2.3 两条命令的定位（**只读**）

| 命令 | 一句话 | 只读的证据 |
|---|---|---|
| `mm-status` | 一批 key 的**预检**：在库 / 墓碑 / 在不在给定区 / 还在哪些区 / 版本数 | 跑前后 `head` 不变、`audit` 行数不变 |
| `mm-version` | 某一刻**可见的那一版**的列值 + 与**上一版**的差异 | 同上 |

**"库里没有"不是错误**（`mm-status` rc=0）：预检报错就等于按钮无法先说话。这条与 S1 同义反复地钉住。

---

## 3. 契约 A：未知平台字段

### 3.1 `ProjectedRow`（点名**写进返回**）

`relational.loader.project_payload` 的返回值从一个裸 `dict` 变成 `ProjectedRow`（**`dict` 的子类**）：

* 对既有调用方**零行为变化**：`row["author_id"]`、`row == other`、`set(row)`、`json.dumps(row)`、`isinstance(row, dict)` 全部照旧（`MultiModelStore.put_row` 的形状门就是 `isinstance(values, dict)`）；
* 多一个属性 `ignored_fields: tuple[str, ...]`：这次**忽略掉的、没登记的平台字段名**（升序），默认空元组。

**为什么是返回值的属性而不是模块级状态**：模块级"最后一次忽略了什么"是第二份真值——两次调用之间、两个线程之间它会串，而且调用方**不需要记得问**。跟着返回值走，就没有"忘记取"的第二个入口。

### 3.2 `project_payload` 的第 4 道闸

```
unknown = sorted(set(payload) - contract.fields - contract.ignored)
```

* `strict_fields=False`（**默认**）⇒ 不抛；把 `unknown` 放进返回行的 `ignored_fields`。字段值**一个都不进列**（"忽略"= 不携带，不是"照收"）。
* `strict_fields=True` ⇒ **拒绝**（与原行为一致），消息仍点名 `PLATFORM_FIELDS` / `PLATFORM_IGNORED`，并加一句"这是 `--strict-fields` 的档"。

前 3 道闸（错误对象 / 身份 / 类型）**一个字不改**：未知字段是"平台演化的常态"，而错误对象与身份不一致是"这条响应不该被吃下"——两者不是一回事。

### 3.3 传播链（一份实现，四处转发）

`project_payload` → `corpus.parse_raw(..., strict_fields=False, ignored_out=None)` → `corpus.ingest_raw(..., strict_fields=False, ignored_out=None)` → `cli._corpus_fetch_and_ingest(..., strict_fields=False, ignored_out=None)` → `_corpus_write` / 审批路径打印。

* `parse_raw` 从返回行取 `ignored_fields`；`ignored_out` 给了就 extend（给调用方一个不依赖 `ProjectedRow` 的通道）；
* `_corpus_fetch_and_ingest` 的返回值**不变**（仍是 `(seq, raw_len)`）——它把清单写进调用方给的 `ignored_out`；
* `mm-corpus-add` / `mm-corpus-update` 的 handler 打印：`忽略了这些没登记的平台字段：exposed_medal（已入库；它们不落列。要拒绝请加 --strict-fields）`；
* `mm-request --approve` 走**同一个函数**：同样打印这句（审批路径没有 `--strict-fields`，默认档就是忽略+点名）。

### 3.4 参数表

`mm-corpus-add` / `mm-corpus-update` 各加一个 `--strict-fields`（`action="store_true"`）。**不加**在 `mm-request` 上：审批是"照申请单执行"，给不给严格档应当是**申请时**的决定（本轮不做申请字段，登记为边界，见 §8 ③）。

---

## 4. 契约 B1：`mm-status`

```
mm-status --store DIR --kind K --src_id N [--src_id M ...] [--workspace WS] [--json]
```

| 参数 | 必填 | 说明 |
|---|---|---|
| `--store` | ✅ | 多模型库（**必填**，所以不进 `MM_WITHOUT_CORPUS`） |
| `--kind` | ✅ | 实体类型（**不给 argparse choices**：合法集合取决于库的 schema，与 `mm-history` 同一条口径） |
| `--src_id` | ✅ | **可重复**（`action="append"`）；按**给入顺序**输出 |
| `--workspace` | — | `main` = 主工作区；其余按 `ws_id` 解析（`mm-workspace --list` 能看到） |
| `--json` | — | **只输出 JSON**（整份 `json.loads` 成功，与 `mm-history --json` 同一套纪律） |
| `--app-db` | — | 所有 `mm-*` 都有（session 靠它定位） |

### 4.1 每个 id 给出五件事

1. **在库里吗**（`store.get_row(key) is not None`）；
2. **是否墓碑**（不在库里 **且** `history_of(key)` 非空 ⇒ 曾经有过、被删了）；
3. **在不在 `--workspace` 指定的区**（**只有给了 `--workspace` 才出这一格**）；
4. **还在哪些区**（只列**当前身份能看见的**：自己的区 + 共享给自己的区——与 `mm-workspace --list` 同一份 `list_workspaces`）；
5. **版本数**（`len(history_of(key))`；不在库里 = 0）。

### 4.2 人读形态：**一个 id 一行**（顺序 = 给入顺序）

```
user/000694b0d4a28fb13c524b5e1ce3d1a0  在库里：是  墓碑：否  在区 ws-6a1b2c3d：是  版本数：2  还在这些区：ws-6a1b2c3d(我的区)
answer/1000002183                       在库里：否  墓碑：否  版本数：0  还在这些区：—
```

* 没给 `--workspace` 时**不出现** `在区 …` 那一格（"没问"与"问了、不在"必须可分）；
* `--workspace main` ⇒ 那一格是"在不在主工作区"，主工作区 = **全库** ⇒ 该格 == `在库里`（§8 ④ 登记）；
* `还在这些区` 为空写 `—`（**列不因空而消失**，`D-56 ⑥` 同一条理由）。

### 4.3 `--json` 形态

```json
{"items": [
  {"kind": "user", "src_id": "0006…", "in_store": true, "tombstone": false,
   "workspace": "ws-6a1b2c3d", "in_workspace": true, "versions": 2,
   "workspaces": [{"ws_id": "ws-6a1b2c3d", "name": "我的区"}]}
]}
```

`workspace` / `in_workspace` 在**没给** `--workspace` 时是 `null`（不是 `false`）——"没问"与"不在"必须可分。键序由 `sort_keys` 定死，整份 `json.loads`。

### 4.4 退出码

| 情况 | 码 | 依据 |
|---|---|---|
| 正常（**含"库里没有"**） | **0** | 这是**预检**；预检报错 = 按钮无法先说话 |
| `--workspace` 指**别人的 private 区** | **3** | 权限（`require_workspace_readable` 的判定；文案前加「权限不足：」） |
| `--workspace` 不存在 / 属于另一个 store / 大写 `MAIN` | **3** | `resolve_workspace_target` 的既有文案 |
| `--store` 不存在（已登录） | **1** | `D-52 ②` |
| 未登录 | **3** | `_require_mm_login`（分派层，排在一切预检之前） |
| `kind` 在这个库没有行形态（如默认 schema 的 `follow`） | **1** | 引擎 `history_of` 的话 |

**S4 的「权限」二字**：`require_workspace_readable` 的既有文案是「是 X 的 private 区，没有共享给你」——它没有「权限」这两个字。`mm-status` 的预检要在**一眼**里分清"权限不够"与"没登录"，所以 `--workspace` 的解析里把**同一个判定**的结果前面加上「权限不足：」。**判定只有一份**（`require_workspace_readable`），这里只加前缀——不是第二套规则。

---

## 5. 契约 B2：`mm-version`

```
mm-version --store DIR --kind K --src_id N [--at SEQ] [--json]
```

| 参数 | 必填 | 说明 |
|---|---|---|
| `--store` / `--kind` / `--src_id` | ✅ | 与 `mm-history` 的 key 同一套（`EntityKey` 归一） |
| `--at` | — | **缺省 = `head`**；`type=int`；`> head` ⇒ **3**（见 §8 ①）；`< 0` ⇒ 3 |
| `--json` | — | 只输出 JSON |
| `--app-db` | — | 所有 `mm-*` 都有 |

### 5.1 语义

* `--at SEQ` 是**一个时刻**，不是"第 N 版"：该时刻**可见**的那一版 = `store.read_at(SEQ).get_row(key)` 的答案（引擎 `_visible_at` 的**同一个谓词**，不另写一份`);
* **缺省 `--at = head`** ⇒ 与显式 `--at <head>` **逐字节相同**；
* **上一版** = `history_of(key)` 里**排在可见那一版之前**的那一条（按 `seq` 升序；同一 `seq` 内按行号升序的既有口径）；
* **实体从没存在过**（`history_of(key)` 为空）⇒ **1**；
* 时刻早于第一版（如 `--at 0`）⇒ **0**，说「那一刻还没有这个实体的任何版本」（`mm-history --as-of 0` 的同一条口径：空序列是一个答案）；
* 该时刻实体已死（墓碑）⇒ **0**，说「该时刻不可见：实体在 seq N 被删」——"实体存在、这一刻你读不到"与"这个实体从没存在过"是两件事（后者才是 1）。

### 5.2 人读形态

```
# key: answer/1000002183
# at: 2（head=2；这一版是 seq=2）
# 版本数：2
列             值
src_id         1000002183
author_id      "3616f8081722e3a9d6278392df1789a6"
body_text      "…"
voteup_count   120
…
# 与上一版（seq=1）的差异：
voteup_count   6 → 120
```

* **列值**：该行**实际携带**的列，按库的**声明序**（`store.columns_of(kind)`）排列（未携带的列不编一个 `null` 出来——那会让"这一版没有这一列"看起来像"这一列的值是空"）；
* **差异只列变了的那几列**：`列名  旧值 → 新值`；旧值来自**上一版**那一行（`read_at(上一版的 seq).get_row`），不是"当前 head 的这一行"；
* **第一版** ⇒ `# 与上一版（seq=1）的差异：这是第一版`；
* 两版逐列相同 ⇒ `（没有列变化）`；
* 值一律 JSON 编码（`null` / `"字符串"` / 数字），于是空串与 NULL 分得开、换行与引号不破坏"一行一格"。

### 5.3 `--json` 形态

```json
{"key": "answer/1000002183", "at": 2, "head": 2, "version_seq": 2, "n_versions": 2,
 "columns": {"src_id": "1000002183", "author_id": "3616…", "voteup_count": 120},
 "previous_seq": 1, "changed": [{"column": "voteup_count", "old": 6, "new": 120}]}
```

* `columns` **就是** `read_at(at).get_row(key)` 那一份（不多不少）；
* 第一版 ⇒ `previous_seq: null`、`changed: []`；
* 该时刻不可见 ⇒ `columns: null`、`changed: []`、多一个 `"note": "墓碑：死在 seq N"`；
* `n_versions` = `len(history_of(key))`（**与 `mm-history` 的版本集合同一个 key**）。

### 5.4 退出码

| 情况 | 码 |
|---|---|
| 正常（含"第一版" / "没有列变化" / "已墓碑"） | **0** |
| `--at > head` / `--at < 0` | **3** |
| `--at` 不是整数（argparse） | **3** |
| 实体从没存在过 | **1** |
| `--store` 不存在（已登录） | **1** |
| 未登录 | **3** |

---

## 6. 判据

### 6.1 A（未知平台字段）

| 判据 | 断什么 | 红了长什么样（改错哪一行会红） |
|---|---|---|
| **A1** | 带一个**没登记**的字段（`exposed_medal`）⇒ **rc=0**，且 stdout 点名「忽略了这些没登记的平台字段：exposed_medal」；`head` 前进 1、行读得出 | 把「打印」删掉 ⇒ 点名消失；把默认改成拒绝 ⇒ rc=1 |
| **A2** | **同一个 payload** 加 `--strict-fields` ⇒ **rc=1**，stderr 含 `PLATFORM_FIELDS` 与 `PLATFORM_IGNORED`，`head` 不动 | 严格档被忽略（永远走默认）⇒ rc=0；严格档把消息换掉 ⇒ 两个常量名消失 |
| **A3** | 既有 M6 判据改跑 `--strict-fields` / `strict_fields=True`，**逐条断言原意不变** | 把严格档做成"只对 CLI 生效"⇒ loader 层 M6 红；把断言放宽 ⇒ 变异 MP04 存活 |
| **A4** | **真实 id 的实时响应**（真发 HTTP，不用夹具）⇒ rc=0 并入库；输出点名 `exposed_medal` | 默认拒绝 ⇒ rc=1；用夹具冒充实时 ⇒ 测试自己断"响应里确实是 `exposed_medal` " |
| **A5** | `ProjectedRow` 是 `dict` 的子类，`ignored_fields` 升序、默认空；**被忽略的字段一个都不进列** | 把 `ProjectedRow` 换成"拆开返回 tuple" ⇒ 既有 16 处调用红；把忽略字段也塞进行 ⇒ A1 的"行里没有 exposed_medal 列"红 |

### 6.2 S（`mm-status`）

| 判据 | 断什么 | 红了长什么样 |
|---|---|---|
| **S1** | 库里没有 ⇒ **0** + 该行含「在库里：否」 | `raise ValueError` 改回 ⇒ 1；把"没有"打成表头缺失 ⇒ 那句话不在 |
| **S2** | 三种状态可分：**在库未加** / **已在区** / **墓碑**；且 `--workspace` **只影响"在不在这个区"那一格**（版本数与"还在哪些区"不变） | 把墓碑判成"没有"（`get_row is None` 就结束）⇒ 墓碑行与"没有"行一样；把 `--workspace` 顺手也过滤"还在哪些区" ⇒ 那一格变 |
| **S3** | 批量 3 个 id ⇒ **3 行**，顺序与给入一致（`--kind` 相同、id 乱序给） | `set` 去重 / `sorted` ⇒ 顺序或行数红 |
| **S4** | `--workspace` 指别人的 private ⇒ **3** + 含「权限」；正控制：同一个区 owner 跑 ⇒ 0 | 直接透传 `require_workspace_readable` 的原文 ⇒ 没有「权限」；把它做成 rc=0 + 不在区 ⇒ 3 消失 |
| **S5** | **只读**：跑前后 `head` 与 `audit` 行数不变 | 顺手写一行审计 / 顺手 `put` ⇒ 读数变 |
| **S6** | `--json`：整份 `json.loads`；没给 `--workspace` 时 `workspace/in_workspace` 是 `null`；给 `main` 时 `in_workspace == in_store` | 输出混一句 `#` 说明 ⇒ `json.loads` 失败；缺省写成 `false` ⇒ "没问"与"不在"不可分 |
| **S7** | 结构：两条新命令都有 `--app-db`、都有 `--store`、都没有 `--data-dir`；未登录 ⇒ 3 | 漏挂参数 ⇒ `tests/test_authz.py` 的命令表红 |

### 6.3 V（`mm-version`）

| 判据 | 断什么 | 红了长什么样 |
|---|---|---|
| **V1** | `--at SEQ` 的列值与 `MultiModelStore.read_at(SEQ).get_row(key)` **逐列相等**（JSON 的 `columns` 与引擎对象直接比） | 走 `get_row`（默认读，取最新版）⇒ 旧 seq 的结果错；自己再写一份可见性判断 ⇒ 边角格不等 |
| **V2** | 缺省 `--at` 与显式 `--at head` **结果逐字节相同** | 缺省写成 `0` / `seq-1` ⇒ 版本选错 |
| **V3** | 两版实体只改 `voteup_count` ⇒ `changed` **只有**那一列，且 `old` == 上一版的值（不是 head 的值） | 拿 `head` 那一行当旧值 ⇒ `changed` 为空；把"上一版"取成"第一版" ⇒ 三版时旧值错 |
| **V4** | `n_versions` == `mm-history --json` 的 `len(versions)`（同一个 key） | 自己数 `versions.log` / 跳过墓碑 ⇒ 不等 |
| **V5** | `--at > head` ⇒ **3**（消息点名 head） | 让引擎 `read_at` 抛 `ValueError` 直接穿出 ⇒ **1** |
| **V6** | **只读**：`head` 与 `audit` 行数不变 | 同上 |
| **V7** | 实体从没存在过 ⇒ **1**；`--at 0`（早于第一版）⇒ **0** + 说清"那一刻还没有任何版本"；墓碑在 `--at head` ⇒ **0** + 说清死在哪 | 三种状态合并 ⇒ 至少一条红 |

---

## 7. 六处清单：注册表 **39 → 41**（22 条 `mm-*` → **24** 条）

| # | 位置 | 改前 | 改后 |
|---|---|---|---|
| ① | `sub.add_parser("mm-status")` / `("mm-version")`（+ `set_defaults(handler=…)`） | 39 个子解析器 | **41** |
| ② | `main()` 里「缺少子命令（可用：…）」 | 39 个名字 | **41** 个名字 |
| ③ | 模块 docstring：`三十九个子命令` + 两条命令的分档说明 | 三十九 | **四十一**（两条都进"不需要 Embedding"那一档） |
| ④ | `epilog` 里「… / mm-login / mm-logout 的参数表里根本没有它」清单 | 无两条新命令 | 加 `mm-status` / `mm-version` |
| ⑤ | `epilog` 里「所以**二十二条** `mm-*` 的参数表里都有 `--app-db`」 | 二十二 | **二十四** |
| ⑥ | `tests/test_cli.py` 的 `names` 与 `without_embedding` 两份**手写**清单 | 39 / 30 | **41 / 32** |

* `without_embedding` 的口径是「**参数表里有没有 `--embedding`**」（`tests/test_cli.py` 按 `action.dest != "embedding"` 算），不是"会不会用模型"。两条新命令都**不**挂 `--embedding` ⇒ **30 → 32**；
* `tests/test_authz.py` 的 `MM_WITHOUT_CORPUS`：两条都带 `--store` ⇒ **不进**（仍是 5 条）；未登录清单 **+2 行**；
* `test_the_subcommand_lists_agree_with_the_registry` 会**从注册表算**这些数并互相对齐——漏任何一处当场红，不需要新写守卫。

---

## 8. 冲突与边界（只记录，不自行改契约）

**① `mm-history --as-of > head` 今天是 1，不是 3。** 本 Task 书对 `mm-version` 写的是「`> head` ⇒ **3**（与 `mm-history --as-of` 同一条）」。实测 `_cmd_mm_history` 在 `as_of > head` 时 `raise ValueError`，`main()` 归一到 **1**；`tests/test_history.py` 只断 `code != 0`。本 Task 按**明确的 3** 实现 `mm-version`（`UsageError`），**不改** `mm-history` 的退出码（那会改一条既有契约的读数）。"同一条"按**语义**读：`AS OF` 只回答已提交的时刻、越界报错而不是空集。已在完成报告里点名。

**② `mm-status` 的"还在哪些区"只列**可枚举**的区**：自己的（任何可见性）+ `shared` 给自己的（`list_workspaces`，与 `--list` 同一份）。admin 能**读**任何人的 private 区（`require_workspace_readable`），但**枚举不到**它——所以给 admin 的 `--workspace <别人的 private>` 是 0（能读），而"还在哪些区"里不会出现"没人告诉过他的别人的 private 区"。这是 `D-56 ⑥` 那条可见性口径的同一形状，不新立规则。

**③ 审批路径没有 `--strict-fields`**：严格档加在 `mm-corpus-add` / `mm-corpus-update` 上；`mm-request --approve` 走同一个入库函数但只打印点名（默认档）。"申请时就声明严格"要改 `request` 表（加一列），本轮**不做**——登记为边界。

**④ `--workspace main` ⇒ "在不在这个区" == "在不在库里"**：主工作区 = 全库（`D-24`），它不入表、没有成员行；所以它在**这一格**只能是"在库里"。不给这句，用户会以为 `main` 也是一个可以查成员集的区。

**⑤ 两条命令都**打开**语料库（拿目录锁），"只读"说的是**数据**：`head` 与 `audit` 不变（S5 / V6）。`_open_mm_store` 会建/复用 `LOCK`，那是既有入口的行为（`mm-history` / `mm-info` 同一条），不是本轮新增的写。

**⑥ `mm-status` 的「墓碑」判据是"不在库里且有版本"**：`get_row` 只看活行（`D-44` / `D-38` 之后的默认读），所以"库里没有"与"删掉了"必须靠 `history_of` 分开；`history_of` 为空才是"从没存在过"（`mm-version` 的 1 用同一条）。

**⑦ 时间不必显示**：`mm-version` 不引入第二个时间格式化口；本轮输出**没有**时间列（`committed_at` 若要看走 `mm-history`）。这不是遗漏——`D-42` 的唯一时区口只给需要显示时间的命令用。

---

## 9. 变异纪律（本轮的 12 条真变异 + 1 条反向 canary）

新脚本 `scripts/mutation_status_version.py`，`MUTATION_SCRIPT_COUNT` **49 → 50**（49 = 48 真 + 1 helper ⇒ 50 = 49 真 + 1 helper）。锚点一律钉在 `src/sentidb/relational/loader.py` 与 `src/sentidb/cli.py` 的**函数体语句**上。

| 变异 | 语义 | 应当被杀它的判据 |
|---|---|---|
| MA01 | 忽略但不点名（`ignored_fields` 恒空） | A1 / A5 |
| MA02 | 严格档失效（`strict_fields` 不看） | A2 / A3-M6 |
| MA03 | 严格档变成默认（`strict_fields=True`） | A1 / A4 / M1 |
| MA04 | 被忽略的字段照样进列（`row.update({k: None …})`） | A5 / M2 |
| MS01 | "库里没有" ⇒ 抛错（预检退 1） | S1 |
| MS02 | 墓碑判成"没有"（不看 `history_of`） | S2 |
| MS03 | 批量按 `set` 去重 + 排序 | S3 |
| MS04 | `--workspace` 的权限前置被删（透传原文） | S4 |
| MS05 | 顺手写一行审计（"只读"被打破） | S5 |
| MV01 | `--at` 缺省写成 `0` | V2 |
| MV02 | 旧值取 `head` 那一行（不是上一版） | V3 |
| MV03 | `--at > head` 交给引擎 `ValueError`（落 1） | V5 |
| MVR01 | **反向 canary**：只加注释，语义一个字不改 | 必须存活 |

⚠️ **"KILLED" 要分语义杀 / 崩杀**：看失败消息，不只看标记；`CANARY-FAILED` / `HARNESS-ERROR` 一律算没杀成。

---

## 10. 完成标准

1. A1–A5、S1–S7、V1–V7 全部有**能红**的判据，且 A1–A4 在完成报告里给**实测读数**（不是"绿了"）。
2. A4 **真的出网**：`data/.zhihu_cookie` 有效、响应里确实有 `exposed_medal`、`rc=0`；网络不通就 skip 并写明（**不许用夹具冒充实时**）。
3. 六处清单一轮改到 **41 / 二十四 / without_embedding 32**；`test_the_subcommand_lists_agree_with_the_registry` 绿。
4. 变异脚本 13 条（12 真 + 1 canary）**完整跑一次**（`git archive` 副本里，Python `tarfile` 解压），每条写清语义杀还是崩杀；`--check` 全部 50 个脚本退 0。
5. 本机全量：`2993 collected / 2989 passed / 3 skipped / 1 deselected` → **实测新读数**（四个数一起写，`D-71`）。
6. 工作树干净；`git status --porcelain` 空。
7. `D-77` 主表 + 分级表各一次；`supersedes` 三件套齐（`D-76` ④ 的"逐个报错"作为默认读法被覆盖）。
