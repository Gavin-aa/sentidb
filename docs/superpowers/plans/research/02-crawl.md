# 计划：数据爬取与入库（研究工作面 02）

> **状态**：待实施。本文件先于代码落盘；设计与读数见
> `docs/superpowers/specs/research/02-crawl.md`（下称「spec-02」）。
> **上位**：`00-brief.md`、`docs/superpowers/plans/research/00-integration.md`（下称「集成」）。
> **新裁定**：`D-96`（spec-02 §3 的"入库 = 一次有账的、可增量的、内容级幂等的提交"）。
> 需要总控**另发号**的两条写在 §T-8（`mm-verify` 的结论边界、`corpus` 的家族清单收口）。
> ⚠️ 本文件**不写 `文件:行`**：定位一律用**函数名 / 常量名 / 语句原文**。
> ⚠️ 数字只许来自引擎 API 或 CLI 自己的计数；spec-02 §9 列了每个读数的探针脚本。

---

## 0. 总表

| # | Task | 一句话 | 依赖 |
|---|---|---|---|
| ① | **T-1** | 装载器：**列级合并** + **按文件集合装载** + 漏斗读数（A1–A8） | — |
| ② | **T-2** | 新库 `sentidb/ingest`（拟建模块）：对账 + 四态 + 三张表，**唯一实现**（B1–B11） | T-1 |
| ③ | **T-3** | `mm-corpus-ingest` CLI + **六处清单 48 → 49**（C1–C9） | T-2 |
| ④ | **T-4** | 出处与边界：`ingest.jsonl` + `mm-info` 两行 + `mm-verify` 一句（D1–D6） | T-3 |
| ⑤ | **T-5** | 单条路径收口：`mm-corpus-add` 四个 kind、`mm-corpus-update user`、`corpus` 家族清单（E1–E7） | T-2 |
| ⑥ | **T-6** | `scripts/mutation_research_ingest.py`（**21 真 + 1 canary**），`MUTATION_SCRIPT_COUNT` 51 → 52 | T-1…T-5 |
| ⑦ | **T-7** | `D-96` + `migration/README.md` 的六处清单 + 完成报告 | 全部 |
| ⑧ | **T-8** | **需要总控发号的两条**（不许自己占号） | — |

**横切规则（一次都不许破）**

1. **每加一条 `mm-*`，同一个 Task 里同步六处清单**——`add_parser` 计数 /
   `set_defaults(handler)` / `main()` 的「缺少子命令（可用：…）」/ 模块 docstring 的中文数字 /
   `epilog` 两段 / `tests/test_cli.py` 的 `names` 与 `without_embedding`。
   不改 ⇒ `test_the_subcommand_lists_agree_with_the_registry` 当场红。
2. **不许有二份实现**：投影函数只有 `loader.project_*` + `pick_body` + `html_to_text` +
   `pin_to_text`；提交只有 `store.put_many`；取数只有 `loader._mm_*` 那六个；
   排序键只有 `cli._order_value`；时间只有 `cli._fmt_time`。谁想再写一份，先读 spec-02 §3.3。
3. **数字同源**：`--json` 的每个计数要么来自这次真的数过的对象，要么来自引擎属性；
   **不许**用 `len(rows)` 反推漏斗（那是恒真判据）。
4. **失败不留半批**：一批一次提交（`put_many`），失败时库里要么没有这一批、要么整批在。
   **绝不删库目录**（那是 `mm-import` 的规则，不是本命令的）。
5. **判据先看红**：每个 Task 的最后一步是"把该红的弄红一次"，见每 Task 的「先看红」。

---

## T-1 装载器：列级合并 + 按文件集合装载 + 漏斗读数

**为什么先做这个**：spec-02 §2.6 实测——`_mm_users` 的资料页分支把列表投影给的
`follower_count` 覆盖成 NULL，全量语料上 **7,473 个用户**受影响；`data/relational.db`
给出**同一批数**（`detail_state='full'` 的 32,811 行里 **0 行**有 `follower_count`），
所以那次"两份清单逐行相同"的迁移判据**对这处缺陷恒真**。
不做这一步，后面所有"用户属性"的分析都建立在一列被自己抹掉的数上。

**Files:** `src/sentidb/relational/loader.py`、`tests/test_loader_merge.py`（新）、
`tests/test_relational_loader.py`（既有：不改断言，只加两条）

**步骤**

1. **`user_columns` 的 `None` 不参与覆盖**。现在它返回 `dict.fromkeys(...)` + `update(...)`，
   `None` 会覆盖已有值。改法：返回**只有真的有值的键**（`payload.get(k) is not None` 才进），
   并把"这次观测能说哪些列"仍然由 `USER_PROFILE_COLUMNS` / `USER_LISTING_COLUMNS` 表达
   （**两份清单不动**，动的是"值缺席就别说"）。
   ⚠️ 反例要防：`is_org` / `is_vip` 用 `int(bool(...))`，`False` 是**有值**（0），
   不许被"None 过滤"顺手吃掉——判据 A2 钉这一条。
2. **`_mm_users` 的合并顺序不变**（先列表、后资料页），但资料页那一步改成"逐列比，
   只写有新值的列"。`detail_state` / `depth` 仍然由**资料页胜出**（它是"这条行最好的观测来源"），
   与 `follower_count` 那一列的去留是两件事。
3. **`load_all_multimodel` 增一个只进的参数**：`only: Sequence[str] | None = None`
   （文件名集合）。语义：**只读这些文件**，其余一律不看。实现上只改六个 `_mm_*` 取数函数的
   入口（`_glob` / `_list_bodies` / `_follow_edges` / `_mm_comments` 各自加一个 `only` 过滤），
   **不改它们的内部逻辑**。
4. **返回值加漏斗**：现在返回 `counts`（七类行数 + `answers_from_list` + `puts` + `seal_entries`）。
   加四个键：`read`（投影出的实体数）、`skipped`（`{"no_id": n, "no_author": n, "bad_payload": n}`）、
   `directives`（`{"error_pages": n}`，见 spec-02 §2.1 的 872 份 `error` 响应）、
   `pages`（每家族 `{pages, has_next, items, totals_sum, pages_with_totals, error_pages}`）。
   ⚠️ **不许**把 `read` 算成 `sum(rows)`——那是恒真。`read` 必须是"循环里真的处理过的条数"。
5. **`error` 响应要计数，不是默默 `continue`**：`_mm_users` 现在 `profile.get("id")` 为假就跳过，
   而 872 份错误响应的内容是 `{"error": {...}}`（105 B）。改成"认出 error 就进
   `counts["directives"]["error_pages"]`，其余仍按既有口径跳过"。
   **不改既有的跳过行为**——只让这件事**看得见**。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **A1** | **列级合并**：夹具是一个"既在 `followers_p0` 里、又有 `profile_p0`"的真用户 ⇒ 装完之后 `follower_count` / `answer_count` / `articles_count` **仍是列表投影的值**；`detail_state == "full"`、`depth == 0`（来源列照旧由资料页胜出） | `user_columns` 的 `None` 又参与覆盖（今天的行为）；或"整行不覆盖"（那 `detail_state` 也留成 list） |
| **A2** | **假值不是缺值**：一份 `profile_p0` 里 `is_org=False`、`is_vip=False`、`gender=0` ⇒ 装完之后这三列是 **0/0/0**（不是 None、不是被跳过） | 用 `if value:` 过滤（会把 `0` / `False` / `""` 一起扔掉） |
| **A3** | **空串与 NULL 分开**：`headline` 在真库有 **56,013 条空串**、**467 条 NULL** ⇒ 装完之后空串仍是 `""`、NULL 仍是 `None`，两边的行数分别是 56,013 / 467 | 把 `""` 当缺值过滤（空串全变 None，44.3% 的列值性质被改） |
| **A4** | **`only` 真的只读那几个文件**：给 `only=[一个 profile 文件]` ⇒ 装出来的库里**只有那一个用户**（其余 0 行），且 `counts["read"] == 1` | `only` 只用于过滤返回值而不用于过滤读取（那会读全目录） |
| **A5** | **`only` 不改变单文件结果**：同一个文件，`only=[它]` 与"整个目录里只有它"两种情形，装出来的行**逐列相同** | `only` 走了另一条合并路径（例如只做列表投影不做资料页） |
| **A6** | **`read` 不是 `sum(rows)`**：夹具里造一条**缺 `author.id` 的 answer** ⇒ `read` 包含它、`skipped.no_author == 1`、行数不含它 | `read = sum(rows.values())`（那就永远等于行数，是一条恒真读数） |
| **A7** | **`error_pages` 从响应体认**：夹具里放一份 `{"error":{"code":310000,…}}`（105 B 的真录制） ⇒ `directives.error_pages == 1`，且**不抛、不入行** | 用 `status` 判（那是队列里的字段，本层不读 `state.db`）；或让它抛（`parse_raw` 的行为，批量路径不该照抄） |
| **A8** | **迁移判据仍绿**：`data/relational.db` 的逐行对拍（`tests/test_oracle.py`）在改完之后**仍然通过** | 只改了多模型那一侧（两条路会给出不同的 `follower_count`，`test_oracle` 当场红） |

**先看红**：把 `user_columns` 的"只给有值的键"改回 `dict.fromkeys` ⇒ A1 红；
把 `if value is not None` 改 `if value` ⇒ A2/A3 红；把 `only` 的过滤只加在返回值上 ⇒ A4 红。

**变异锚点方向**（写进 T-6 的 `MA*`）

* `user_columns` 的 `None` 过滤删掉 ⇒ A1；
* `if value is not None` → `if value` ⇒ A2/A3；
* `only` 只在循环外过滤一次 ⇒ A4；
* `read` 改成 `sum(rows)` ⇒ A6；
* `error_pages` 恒 0 ⇒ A7。

**完成标准**：A1–A8 绿；`load_all_multimodel` 的**既有**返回值键一个不少（新键只增不改）；
真库读数：`_scratch/p02/mm_full` 重建一次之后，`depth=0` 的 32,811 个用户里
`follower_count` 有值的从 **0** 变成 **7,473**（spec-02 §2.6 的那个数，必须对上）。

---

## T-2 `sentidb/ingest`（拟建模块）：对账 + 四态 + 三张表

**Files:** `src/sentidb/ingest.py`（新）、`tests/test_ingest_core.py`（新）

**模块面（写死，别在实施时改名）**

```python
@dataclass(frozen=True)
class IngestRequest:
    raw_dir: Path
    kinds: tuple[str, ...]          # 空 = 六类全做
    dry_run: bool
    adopt: bool
    max_new: int

def scan_raw(raw_dir: Path) -> ScanResult
    """只数文件名与家族（不解析内容）：families / pages / page_gaps / bytes。"""

def project(raw_dir: Path, scan: ScanResult, kinds) -> ProjectedSources
    """③ 投影：调 loader 的六个 _mm_* 取数函数（**唯一一处**），回四张表。"""

def reconcile(store, sources) -> Reconciliation
    """④ 对账：逐 kind 建 {src_id: 行}，与库里现存行**逐列比** ⇒ 四态 + 三张表。"""

def commit(store, reconciliation, *, max_new) -> CommitResult
    """⑥ 写：实体批 + 边批，两笔。**未变的不写**。"""

def append_ledger(store_path: Path, entry: dict) -> None
    """⑦ 往 ingest.jsonl 追加一行（§T-4）。"""

def readings(...) -> dict
    """⑧ --json 的载荷（12 个顶层键，键集合固定）。"""
```

**步骤**

1. **`scan_raw` 只读文件名**，不许 `json.load` 任何一个文件（对账的第一步要能在 3 秒内跑完）：
   解 `<id>__<family>_p<page>.json`，统计每家族 `pages` / `page_gaps`（例如 `p0` 在但 `p1` 缺）/
   **`unread_pages`**（盘上存在、但装载器的硬编码页号清单不会读的那些页：
   `answer_detail` 只读 p0、`profile` 只读 p0、`articles`/`pins` 只读 p0、
   `followees`/`followers` 读 p0–p1、`answer_comments` 读 `_p*` 全部）。今天实测 **0**。
   命名不符的文件进 `unrecognized`（`int` 计数，不是字典键）并**报数**（不静默）。
2. **`project` 一律走 `loader` 的现成函数**：`_mm_users` / `_mm_questions_and_answers` /
   `_mm_articles` / `_mm_pins` / `_mm_comments` / `_follow_edges`，把它们需要的 `only`
   集合传进去（T-1 的第 3 步）。**本模块不出现任何平台字段名**（`content` / `reaction` /
   `created_time` …）——那是判据 B-9 的 AST 断言。
3. **`only_listed` 的差集**：`_list_bodies` 见的 id 集合 − `answer_detail` 的 id 集合。
   ⚠️ 这条**只有 `answer` 有定义**（其余 kind 没有"列表 → 详情"的两级），
   其余给 `None`（不是 0）。
4. **`reconcile` 的比对**：逐 kind 读库里现存行（优先 `store.get_row(key)`；本批通常远小于
   210k，实测 0.386 ms/次）。逐列比要**跳过 `src_id`**（它是身份，不是列），
   并**跳过库里没有的列**（自定义 schema 的库）。
5. **`commit` 的两笔**：`put_many(实体)` → `put_many(边)`。实体批里**只放需要写的**
   （新增 + 更新），未变的一条都不放——这是 spec-02 §2.4 那 616 条 dead 向量的正面回答。
6. **`readings` 的恒等式自检**：`read == new + updated + unchanged + Σskipped`，
   不成立就抛 `RuntimeError`（**不许**打出去一个对不上的数）。
7. **截面**：`scan` → `project` → `reconcile` → （`dry_run` 就停）→ `commit` → `append_ledger` → `readings`。
   前三步在 `dry_run` 与真跑里**同一份代码、同一份读数**（差别只有 `head_after` 与"提交"那一行）。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **B1** | **对账恒等式**（spec-02 P-1）：`read == new + updated + unchanged + Σskipped`；`dry_run` 与真跑的 `read/new/updated/unchanged` **逐项相同** | dry-run 分支跳过"读库比对"（`unchanged` 恒 0、`new == read`） |
| **B2** | **只有列表版的差集**（P-2）：夹具里 2 条只在 `answers_p0` 出现 ⇒ `only_listed == 2`，且这 2 个 id **不在** `store.get_row` | 差集写成"列表页数 − 详情页数"；或把列表版也入行（`only_listed` 变 0） |
| **B3** | **`is_end` 是主信号**（P-3）：夹具一页 `is_end=false` **且无 `totals`** ⇒ `has_next == 1` 且 `pages_without_totals == 1` | `has_next` 写成 `bool(paging.get("totals"))` |
| **B4** | **`error` 页单列**（A7 的上游）：872 份里的一份进 `error_pages`，且**不进** `items`、**不进** `has_next` | 把 `error` 页数进 `has_next`（那 872 份会被读成"还有下一页"） |
| **B5** | **未变不写**（P-4 的一半）：第二次跑同一批 ⇒ `commit` 里的 `实体批 == []`、`边批 == []`，`store.head` 不变 | 恒放 `put_many`（head +2） |
| **B6** | **`only` 贯通**：`project(raw, scan, kinds=["answer"])` 之后，`users` 表里**仍然有**那些答案的作者（补行），但 `articles` / `pins` 为空 | 把 `only` 当"只投影这一类"用（那作者补行会漏，`verify()` 报缺 user 行） |
| **B7** | **列级比对的边界**：库里有一列本批没有（自定义 schema）⇒ 不比它、不报错；本批有列而库里没有 ⇒ 比它（该列不同 ⇒ 更新） | 用 `set(row) == set(old)` 比键集（那会永远"不同"⇒ 永远更新） |
| **B8** | **`--json` 的键集固定 + 恒等式**（P-13）：12 个顶层键齐；`json.loads(stdout)` 整份成功；`head_after is None` when dry-run | 往 JSON 里塞墙钟路径；或 `head_after = head_before` |
| **B9** | **无二份实现**（P-12）：`ingest.py` 的 AST 里不出现 `PLATFORM_FIELDS` 的字段名；`loader._mm_*` 的调用点 **6 个**；同一批录制，`ingest` 建出的行与 `load_all_multimodel` **逐列相同** | 在 `ingest.py` 里 `payload.get("content")` |
| **B10** | **`unread_pages` 可判定**（P-16）：夹具里放一份 `articles_p2` ⇒ `unread_pages == 1`、那一条**不进库**、`families["articles"]` 仍把它数进去 | 扫描只认"装载器会读的页"（恒 0）；或把 `_p2` 也读进去（与装载器行为分叉） |
| **B11** | **未识别的文件要报数**（P-17）：一份 `foo.json` ⇒ `raw.unrecognized == 1` | `os.listdir` 后 `continue` |

**先看红**：把 `reconcile` 的 `unchanged` 分支删掉 ⇒ B1/B5 红；把 `only_listed` 写成页面数差
⇒ B2 红；把 `has_next` 改成看 `totals` ⇒ B3 红；把 `unread_pages` 恒 0 ⇒ B10 红；
在 `ingest.py` 里写一句 `payload.get("content")` ⇒ B9 红。

**变异锚点方向**（`MB*`）

* 恒等式自检删掉 ⇒ B1；`only_listed` 换成页面差 ⇒ B2；`has_next` 换判据 ⇒ B3；
  `error` 页并进 `has_next` ⇒ B4；`commit` 恒调 `put_many` ⇒ B5；`only` 只筛投影 ⇒ B6；
  键集比对 ⇒ B7；`head_after` 填旧值 ⇒ B8；`unread_pages` 恒 0 ⇒ B10；
  `unrecognized` 不计数 ⇒ B11。

**完成标准**：B1–B11 绿；`ingest.py` 里 `put_many` 出现 **2 次**（实体批、边批）、
`store.get_row` 出现 **1 次**（`grep` 数得出）；在 `_scratch/p02/mm_full` 上跑一次
`--dry-run`，输出与 spec-02 §3.7 形态 A 的十二行**逐行对得上**（数字按实际，不照抄）。

---

## T-3 `mm-corpus-ingest`：CLI + 六处清单 48 → 49

**Files:** `src/sentidb/mmcmd/ingest.py`（新）、`src/sentidb/mmcmd/__init__.py`（**`MODULES` +1**）、
`tests/test_mm_corpus_ingest.py`（新）、`src/sentidb/cli.py`（**只加注册**，不改既有命令）、
`tests/test_cli.py`、`tests/test_authz.py`

**步骤**

1. **`mmcmd/__init__.py` 的 `MODULES` 加 `"ingest"`**。⚠️ 这一处是 02 独有的账：
   `97a39da`（"预登记四个新命令模块 + 空占位"）只登记了 03/04/05/06 的四个模块
   （`exports` / `aggregate` / `profile` / `repro`），**02 的模块不在里面**——因为当时 02 的命令
   还是"待定"。所以本轮**必须**自己加，否则 `register_all()` 永远不会导入它，
   而表现是"模块写了、命令不存在"（没有任何东西会报错）。
2. `mmcmd/ingest.py` 里 `def register(sub)`，参数表按 spec-02 §3.2：
   `--store`（必填）/ `--from-raw`（必填）/ `--kinds`（多值）/ `--dry-run` / `--json` /
   `--max-new`（缺省 50000）/ `--adopt`。**没有** `--embedding`（模型建库时定死）、
   **没有** `--seal`（封存与增量互斥）、**没有** `--force`。
3. `_cmd_mm_corpus_ingest(args)` 的顺序**必须**是：`_open_app_db` → `_require_identity` →
   （非 dry-run 时）`_require_admin` → `_open_mm_store` → `ingest.*`。理由：权限判在开库之前
   （`mm-corpus-*` 的既有纪律，P1 的"被拒的调用连 LOCK 都不建"）。
4. **`--dry-run` 只要已登录、不限 admin**；写要 admin。两条门在同一处判，**不许**在 handler 里散开。
5. 退出码：3 = 用法/输入/闸（见 spec-02 §3.8 的清单）；1 = 装载中途抛（**库目录还在**）；
   2 = `Busy`；4/5 由开库给。`--max-new` 触发是 **3**（拒绝，不是截断）。
6. **六处清单 48 → 49（`mm-*` 31 → 32）**：

   | 处 | 怎么改 |
   |---|---|
   | ① `add_parser` | `sub.add_parser("mm-corpus-ingest", …)`（在 `mmcmd/ingest.py` 的 `register` 里）**+ `mmcmd/__init__.py` 的 `MODULES` 加 `"ingest"`** —— 合成一处，漏任一半都是"模块写了、命令不存在" |
   | ② `set_defaults(handler=_cmd_mm_corpus_ingest)` | 一处 |
   | ③ `main()` 的「缺少子命令（可用：…）」 | **已经是派生的**（`_subcommand_names`），只验证 49 个名字都在 |
   | ④ 模块 docstring | 「四十八个子命令」→「**四十九个**」；`mm-corpus-ingest` 归"语料写"那一档，并写明**没有 `--embedding`** |
   | ⑤ `epilog` 两段 | 「三十一条 `mm-*`」→「**三十二条**」；名字加进"语料"那一段 |
   | ⑥ `tests/test_cli.py` | `names` **+1**（49）；`without_embedding` **38 → 39**（本命令参数表里没有 `--embedding` ⇒ **进**清单。先例是 `mm-relational` / `mm-stats`） |

7. `tests/test_authz.py`：未登录清单 **+1**；`MM_WITHOUT_CORPUS` **不加**（`--store` 必填，且它写语料）。
8. **`mm-import` 的 help 加一句**（不改行为）："要增量请用 `mm-corpus-ingest`"。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **C1** | **封存预检在任何写盘之前**（P-8）：sealed 库 ⇒ **3**，且 `head` / `version_records()` / 目录里每个文件的 mtime **一个都不动** | 预检排在 `put_many` 之后（今天的行为：实体批已提交、`head` 2→3） |
| **C2** | **失败不删库**（P-9）：注入装载中途抛错 ⇒ **1**，库目录**还在**、`head` 不变、不留半批 | 抄 `mm-import` 的 `_discard()` |
| **C3** | **`--max-new` 是拒绝不是截断**（P-10）：`new+updated > max` ⇒ **3**、`head` 不变、目录 mtime 不变 | 截断到 max 再写 |
| **C4** | **`--store` 不是库 ⇒ 3**（P-18），消息点名"建库请用 mm-import"；**不是 1、不是 `Corrupt`** | 直接 `MultiModelStore(path)` |
| **C5** | **`--from-raw` 空目录 ⇒ 3**（P-19），不是"空跑成功 0 条" | 扫描结果不判空 |
| **C6** | **权限**：未登录 ⇒ **3**；非 admin 跑写 ⇒ **3**；非 admin 跑 `--dry-run` ⇒ **0**（能对账） | 把 dry-run 也判 admin（那就没人能先看）；或写不判 admin |
| **C7** | **半截 JSON ⇒ 跳过不中止**（P-20）：一份坏录制 ⇒ `skipped.bad_payload == 1`、其余照装、退 **0** | 抄 `--from-jsonl` 的"整批中止" |
| **C8** | **`--kinds` 里一个家族都没有 ⇒ 0**（P-21）：只有 `profile` 的目录 + `--kinds answer` ⇒ 0 行 + 一句"这一类 0 份录制" | 把"这一类没有录制"读成用法错误 |
| **C9** | **六处清单**：49 / 32 条 `mm-*` / 「四十九个」/「三十二条」/ `names` 49 / `without_embedding` **39**，**外加 `mmcmd/__init__.py` 的 `MODULES` 里有 `"ingest"`** | 漏一处 ⇒ 既有判据当场红；漏 `MODULES` ⇒ **一条判据都不红**，而命令就是不存在（所以要专门加一条断 `"ingest" in mmcmd.MODULES` 的用例） |

**先看红**：把封存预检挪到 `commit` 之后 ⇒ C1 红；给 `_discard` 加一句 ⇒ C2 红；
把 `--max-new` 的 `raise` 改 `break` ⇒ C3 红；把 dry-run 判 admin ⇒ C6 红。

**变异锚点方向**（`MC*`）：预检顺序 ⇒ C1；`_discard` ⇒ C2；截断 ⇒ C3；非库目录 ⇒ C4；
空目录 ⇒ C5；权限两门 ⇒ C6；整批中止 ⇒ C7；六处漏一处 ⇒ C9。

**完成标准**：C1–C9 绿；`python -m sentidb.cli --help` 的 epilog 与 docstring 里的数对得上；
`test_the_subcommand_lists_agree_with_the_registry` 绿；在真库（`_scratch/p02/mm_full`）
上 `--dry-run` 跑一次 **45 秒量级**、真跑一次同一批 324 份录制 **12 秒量级**（spec-02 §2.2 的读数）。

---

## T-4 出处与边界：`ingest.jsonl` + `mm-info` 两行 + `mm-verify` 一句

**为什么单独一个 Task**：这三件事分别是"来源可追溯""规模可读""结论不可误读"，
它们都**不是**入库命令自己的输出，而是**别的命令读到它之后要说的话**。
spec-02 §2.11 实测：两种库（324 份 / 71,812 份）的 `mm-verify` 打**同一句话**。

**Files:** `src/sentidb/ingest.py`（`append_ledger` / `read_ledger`）、
`src/sentidb/mmcmd/ingest.py`、`src/sentidb/cli.py`（`_cmd_mm_info`、`_cmd_mm_verify`）、
`src/sentidb/mmcmd/verify.py`、`tests/test_mm_info.py`、`tests/test_ingest_ledger.py`（新）

**步骤**

1. **`append_ledger`**：往 `<store>/ingest.jsonl` 追加一行（一个 JSON 对象 + `\n`），
   键按 spec-02 §3.10。**原子追加**：`open("a")` + 一次 `write` + `flush` + `os.fsync`
   （不是"读全文再重写"——那会在并发下丢行）。
2. **`read_ledger(store_path)`**：逐行 `json.loads`；坏行**跳过并计数**（`bad_lines`）；
   返回 `{"entries": n, "bad_lines": n, "last": {...} | None}`。
   **文件不存在与文件为空是两件事**：不存在 ⇒ `entries=None`（"未记录"）；
   存在且 0 字节 ⇒ `entries=0` 但 `last=None` 且**带一句 "账本为空（可能来自 mm-snapshot）"**。
3. **`mm-info` 加两行**（位置：`next_seq` 之后、活行之前）：
   ```
   入库：3 次 · 最近 2026-11-08T12:18:08+08:00（录制 71,812 份，head 0 → 2）
   ```
   与 `入库：未记录（这份库可能来自 mm-snapshot，或建于 mm-corpus-ingest 之前）`。
   `--json` 的形态（若该命令已有）加一个 `ingest` 对象；**缺账时 `null`**。
4. **`mm-verify` 加一句边界**（位置：**结论行之前**，并让结论句带限定词）：
   ```
   # 边界：本命令验的是"派生结构 vs 事实来源"。录制覆盖率不在这里——
   #       要问"这批录制有多少进了库"，跑 mm-corpus-ingest --dry-run。
   结论：没发现问题（**仅限派生结构**）。
   ```
   ⚠️ 把限定词放进**结论句本身**（spec-02 §7 的最后一条反例：只加说明行的话，
   读者只看最后一行）。
5. **`mm-corpus-ingest` 在无账的库上默认 3**，`--adopt` 才接手（并把这次写成第 1 次，
   `"adopted": true`）。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **D1** | **出处可读**（P-11）：跑一次真入库 ⇒ `mm-info` 打出"入库：1 次 · 最近 …（录制 71,812 份，head 0 → 2）"，且四个数与 `ingest.jsonl` 的第一行**逐项相等** | `mm-info` 自己算一遍（两份真值迟早不一致） |
| **D2** | **账缺失是读数**：删掉 `ingest.jsonl` ⇒ `mm-info` 打「未记录」；`mm-corpus-ingest` 退 **3**；`--adopt` 之后写成第 1 次 | 把缺失读成"0 次"；或 `json.loads("")` 崩成 1 |
| **D3** | **账本为空 ≠ 不存在**：把 `ingest.jsonl` 截成 0 字节 ⇒ `mm-info` 说"账本为空（可能来自 mm-snapshot）"，**不说**"未记录" | 两个分支合并（那就分不出"没记过"与"被快照清空了"——而那正是 `snapshot()` 的 0 字节规则） |
| **D4** | **坏行不崩**：账本里插一行半截 JSON ⇒ `mm-info` 照常打、坏行计入 `bad_lines` | `json.loads` 崩出去 |
| **D5** | **`mm-verify` 的边界声明在结论之前**，且结论句含"仅限派生结构" | 只加说明行、结论句不改（读者只看最后一行） |
| **D6** | **两句话必须同时出现**（P-14）：`mm-verify` 的那句边界 **与** 同一份库上 `--dry-run` 的 `only_listed > 0` 同时可见 | 只有声明没有读数（空话）；只有读数没有声明（看不到） |

**先看红**：把 `read_ledger` 的"不存在"与"0 字节"合并 ⇒ D3 红；把边界声明放到结论之后 ⇒ D5 红；
让 `mm-info` 自己数一遍归档 ⇒ D1 红。

**变异锚点方向**（`MD*`）：`mm-info` 自算 ⇒ D1；缺账读成 0 ⇒ D2；两分支合并 ⇒ D3；
不吞坏行 ⇒ D4；声明位置 ⇒ D5。

**网页落点（成品长什么样）**：**不加新页**（25 页不动）。在**数据库视角的概览页**
（`webpages/db_views.py` 的 `_info()` 那一段）加**三行**——它现在只有 4 条正则
（活行 / head / next_seq / 索引数），05 的 EC-18 已经在骂它过期：

```
入库：3 次 · 最近 2026-11-08T12:18:08+08:00 · 录制 71,812 份
覆盖：answer 8,410（另有 43,536 条只有列表版）· comment 37,236
截断：answers 1,739/2,530 页有下一页 · 38,221 页里 872 份是"账号已注销"
```

**为什么不做成页面**：入库是一次 45 秒到 11 分钟的写操作，不该在 HTTP 请求里跑；
而"看账"只需要三行字。**这是有意的取舍**，写进 docstring。

---

## T-5 单条路径收口（四处）

**Files:** `src/sentidb/corpus.py`、`src/sentidb/mmcmd/imports.py`（加一句 help）、
`src/sentidb/cli.py`（`_cmd_mm_corpus_add` / `_cmd_mm_corpus_update` 的 help 与 `_corpus_write`）、
`tests/test_corpus_cli.py`、`tests/test_mm_corpus_ingest.py`

**步骤**

1. **`mm-corpus-add` 拒绝必然失败的 kind**：`question` / `comment` ⇒ **3**，消息说
   "`questions/{id}/answers` 与 `comment_v5/.../root_comment` 是**分页**响应，一次返回一页实体；
   单实体入口只对 `user` / `answer` 成立（`article` / `pin` 的单实体形状**没有录制、未验证**）；
   要入这些，用 `mm-corpus-ingest --from-raw`"。
   ⚠️ **不要**改成"支持分页"——那是 `parse_raw` 的契约之外（一页多条不是一条实体）。
2. **`--help` 的 positional 描述**改成：
   `user / answer（已验证）；article / pin（单实体形状未验证）；question / comment（端点族是分页，本命令不支持）`。
3. **`mm-corpus-update user` 走列级合并**：`corpus.ingest_raw` 现在从空行起、`put_row` 整行替换。
   改法：**只对 `user`**，先 `store.get_row(key)`，把新投影**叠在旧行上**（`None` 不覆盖，与 T-1 同一句），
   再 `put_row`。**只对 `user`**：其余 kind 的投影是"整条实体"，没有任何列只由另一条路提供；
   给它们也叠旧行会把"平台删了一列"伪装成"没变"。
4. **`corpus` 的族名收口**（spec-02 §5 砍 1、§2.9 的"处置"）：`TASK_ENDPOINTS` 的**两个值**
   改成爬虫的族名——`members` → `profile`、`answers` → `answer_detail`（其余四个已经一致）。
   ⚠️ **端点与家族不是一一对应**：`members/{id}` 是爬虫的 `profile` 家族，
   `answers/{id}` 是爬虫的 `answer_detail` 家族（而 `answers` 那个名字在爬虫里是"某人的回答列表"）。
   所以 `FETCH_PATHS` 的键跟着改（**URL 模板一个字不动**），`TASK_ENDPOINTS` 与 `FETCH_PATHS`
   仍然一一对应。**`src/sentidb/corpus.py` 的 docstring 里那句「与 `state.db.tasks` 对齐」删掉**，
   换成"族名与爬虫同一份；URL 模板只有本模块一份；页号基准不同（本模块 1 起、录制侧 0 起），
   不指望文件名能对齐——`mm-corpus-*` 不落盘"。
5. **页号基准不动**（`page ≥ 1`，`split_task_key` 仍拒 `_p0`）——那是一条有理由的既有裁定
   （`offset = 20×(page−1)`；`_p0` 会算成 −20）。替代品是**把"装载器不读的页"报出来**：
   `scan_raw` 产出 `unread_pages`，`--json` 给 `raw.unread_pages`（今天实测 **0**，
   判据 B-10 用一个 `articles_p2` 的夹具把它咬住）。
6. **加一条判据**（防再分叉）：`corpus.TASK_ENDPOINTS` 的族名集合 ⊆
   `scripts/crawl_zhihu.py` 的家族集合（用 `ast` 读 `SPEC` / `ROOT_SPEC` 的字面量，
   **不 import 脚本**）。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **E1** | **四个 kind 的处置**（P-15）：`question` / `comment` ⇒ **3** 且消息含"分页"；`article` / `pin` 的 help 含"未验证" | 维持今天"help 列六个、四个不行" |
| **E2** | **`update user` 不抹列**（P-7）：夹具里"列表页有 `answer_count=5` / `articles_count=24`、资料页无这两列" ⇒ `ingest_raw(user)` 之后**仍是 5 / 24** | `put_row` 整行替换（今天的行为：两列变 NULL，实测就是这个数） |
| **E3** | **只对 `user` 叠旧行**：`ingest_raw(answer)` 之后，答案行里**没有**旧行残留的列（例如旧行的某个自定义列不出现） | 把"叠旧行"应用到所有 kind |
| **E4** | **族名一份**：`TASK_ENDPOINTS` 的族名集合 ⊆ 爬虫家族集合（判据直接读 `scripts/crawl_zhihu.py` 的 `SPEC` / `ROOT_SPEC` 常量，**不 import 脚本**——用 `ast` 解析那几个字面量） | 有人又加了一个 `members` 之类的自造族名 |
| **E5** | **页号基准"不同但可判"**：`make_task_key(kind, id)` 仍产出 `_p1`（**不改**）；`split_task_key` 仍拒 `_p0`；同时 `scan_raw` 的 `unread_pages` 在夹具里放一份 `articles_p2` 时 == **1**（B-10 同一条读数在两处出现，值必须相同） | 为了对齐去改 `page ≥ 1`（会打掉一条有理由的既有裁定与它的用例）；或把 `unread_pages` 恒 0（恒真） |
| **E6** | **`corpus` 的 docstring 不再声称对齐 `state.db.tasks`**，改成新那句话 | 只改代码不改声明（下一轮又有人照声明写） |
| **E7** | **既有的 M2 对拍仍绿**：同一份录制，`parse_raw` 与装载器的行逐列相同（`tests/test_row_projection.py` / `tests/test_oracle.py`） | 改了 `project_user` 的合并却没有同时改批量那一侧 |

**先看红**：把 `question` 的拒绝删掉 ⇒ E1 红；把 `user` 的 `put_row` 改回整行 ⇒ E2 红；
把族名集合改回 `members` ⇒ E4 红；把 `unread_pages` 恒 0 ⇒ E5 红。

**变异锚点方向**（`ME*`）：四个 kind 的处置 ⇒ E1；`update user` 的合并 ⇒ E2；
"只对 user"的 kind 判断 ⇒ E3；族名 ⇒ E4；`unread_pages` 恒 0 ⇒ E5。

---

## T-6 变异脚本与"全杀"测量

**Files:** `scripts/mutation_research_ingest.py`（新）、
`tests/test_mutation_anchors.py`（`MUTATION_SCRIPT_COUNT` 51 → 52）

**面与数量（23 真变异 + 1 反向 canary = 24 条）**

| 面 | 条数 | 钉的是 |
|---|---|---|
| **MA**（T-1 装载器） | 5 | `None` 过滤、假值、空串、`only`、`read` 的恒真 |
| **MB**（T-2 库） | 10 | 恒等式、`only_listed`、`has_next`、`error` 页、未变不写、`only` 贯通、键集比对、`head_after`、`unread_pages`、`unrecognized` |
| **MC**（T-3 CLI） | 5 | 封存预检顺序、不删库、`--max-new` 拒绝、非库目录、六处漏一处 |
| **MD**（T-4 出处） | 2 | 缺账读成 0、两分支合并 |
| **ME**（T-5 单条） | 1 | `update user` 的合并 |
| **MIR01** | 1 | **反向 canary**（只加一句注释）必须存活 |

脚本**必须**继承既有三条纪律（`_scratch/clean_final/scripts/mutation_engine_export.py` 是先例）：
每条变异体带唯一标记、先在子进程里 `import` 目标模块并从 `inspect.getsource` 确认标记在、
打印 `sentidb.__file__`（必须是工作区那份）；`--check` 只核锚点不动字节；
**反向 canary 必须活**。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **M1** | `--check` 退 0，且 `MUTATION_SCRIPT_COUNT` == 52 | 漏登记 ⇒ `test_mutation_anchors` 红 |
| **M2** | 23 条真变异**全部被杀**（每条至少让一条点名用例红） | 有一条"存活" ⇒ 那条判据不存在 |
| **M3** | `MIR01` **存活** | 它被杀 ⇒ "全杀"只是把所有东西弄红了，不证明任何判据存在 |

**完成标准**：三张表（真变异 × killed、canary × survived、每条变异对应的判据编号）写进完成报告。

---

## T-7 文档与裁定

**Files:** `DECISIONS.md`、`docs/superpowers/specs/migration/README.md`、完成报告

1. **`D-96`（**一级：改的是"入库"的定义**）**：入库 = **一次有账的、可增量的、内容级幂等的提交**，
   不是"从零建一个新库"。五条：
   ① **每次入库写一行账**（`ingest.jsonl`：`head_before` / `head_after` / 录制根 / 文件数 /
   `raw_digest`（**文件名 + 大小**，不是内容哈希）/ 四态计数 / 截断读数）；**账缺失是一条读数**
   （"未记录"），不是默认 0；
   ② **合并按列**：一次观测只改**它说得到的列**，`None` 不参与覆盖——资料页不得把
   `follower_count` / `answer_count` / `articles_count` 写成 NULL（实测 7,473 例）；
   ③ **内容级幂等**：同一身份、同一行值 ⇒ **不写**（不推进 `head`、不产生新版本、不追加向量）；
   ④ **增量只加不减**：边是并集，取关**检测不到**（要删只有 `mm-corpus-delete`）；
   ⑤ **封存的库拒绝增量**，且**在任何写盘之前**预检。
   位置：`DECISIONS.md` 主表 + 分级表各登记一次。
2. **`migration/README.md` §8 的六处清单**：48 → **49**，`mm-*` 31 → **32**，并把
   `mm-corpus-ingest` 归到"**没有 `--embedding`**"那一档（它进 `without_embedding`：38 → 39）。
3. **完成报告必须含三条诚实边界**：
   * **入库账不在提交点里**（spec-02 §3.10 第 4 条 / §6.1）：先提交两批、再写账，
     中间崩掉会少一行账。缓解是幂等，不是事务。
   * **`mm-snapshot` 会把账拷成 0 字节**（引擎的 `lengths.get(name, 0)` 规则）：
     所以"账本为空"必须与"未记录"分开（D3）。
   * **`follower_count` 的修复不会自动修好已经建好的库**：要重建一次（全量 11 分 44 秒）。
     不许把这条写成"改一行"。
4. **完成报告另加一段**（对账读数，供后续所有分册引用）：
   ```
   真库 _scratch/bge/mm：324 份录制（0.45%）· 1,139 用户 · 84 回答 · 0 评论
   全量库 _scratch/p02/mm_full：71,812 份录制 · 126,308 用户 · 8,410 回答 · 37,236 评论
   差集：43,536 条回答只有列表版（没有详情录制，且不在队列里）
   ```
5. **更新 `00-integration.md` 的两处数**（这一步由总控做，本计划只**指出**）：
   命令 **48 → 53**（不是 52：02 多了一条）；网页 **25 → 27 不变**（02 不加页）；
   `MUTATION_SCRIPT_COUNT` **51 → 52**；`without_embedding` **38 → 39 + 其余分册各自的增量**
   （02 贡献 **+1**：它的参数表里没有 `--embedding`）。

**判据**：`D-96` 在主表与分级表各出现一次；`test_doc_references` 绿；
`migration/README.md` 里的数与本计划的数一致。

---

## T-8 需要总控发号的两条（**不许自己占号**）

这两条是实施时**必然**要做的裁定，但 `D-96` 只有一个号。按集成 §1 的规矩，
**内容写在这里，号由总控发**：

| # | 内容 | 为什么它需要一条裁定 |
|---|---|---|
| **R1** | **`mm-verify` 的结论句必须带适用范围**：由「结论：没发现问题。」改为「结论：没发现问题（**仅限派生结构**）」，并加一句边界说明指向 `mm-corpus-ingest --dry-run` | 它改的是**一条既有命令的结论口径**，而 05 的 §5 与 D-73 都引用过那句结论。spec-02 §2.11 实测：324 份与 71,812 份两份库打**同一句话** |
| **R2** | **`corpus` 的族名收口到爬虫那一份**：`TASK_ENDPOINTS` 的两个值 `members` → `profile`、`answers` → `answer_detail`（`FETCH_PATHS` 的键跟改、URL 模板不动），并删掉"与 `state.db.tasks` 对齐"的错误声明；**页号基准不改**（`page ≥ 1` 是一条有理由的既有裁定），改为要求入库报 `unread_pages` | 它改的是 `task_key` 的**外部形状**（`mm-request.request.task_key` 存在 `app.db` 里，改形状会让既有申请行与新拼出来的不同）。spec-02 §2.9 实测 2 个族名分叉 + 页号基准差 1 |

---

## 完成标准（全轮）

1. T-1…T-5 的判据全绿；**每一条判据都有一次"见过它红"**（T-6 的三张表是证据）。
2. `python -m pytest` 全量绿；`scripts/mutation_*.py` 的 52 个脚本 `--check` 全退 0。
3. **真库对账**（spec-02 §2 的读数必须逐项对上，对不上说明实施时改了列集或家族集，
   要说明为什么）：
   * `_scratch/p02/mm_full --dry-run` ⇒ `only_listed == 43,536`；
   * `follower_count` 有值的用户在重建后从 **0/32,811** 变成 **7,473/32,811**；
   * 同一批录制连跑两次 ⇒ 第二次 `new == 0 and updated == 0`，且 `head` / `version_records` /
     `vector_rows` / dead 四个数不动；
   * sealed 库 ⇒ 3 且 `head` 不动。
4. **一条端到端的"抓 → 入 → 问"**：把 `data/crawl/raw` 的一份新录制（复制一份改名）
   放进一个新的小目录 ⇒ `mm-corpus-ingest --from-raw 那个目录` ⇒ `新增 1` ⇒
   `mm-relational --id <它>` 读到的行与源录制一致。
5. 干净副本可跑：`git archive` 出来的树 + 一个空 `_scratch` ⇒ 单测全绿
   （不许依赖 `data/crawl/` 的 71,812 份录制——**夹具必须能自带**，
   所以 `_scratch/p02/mini_raw/` 那 12 份要落成 `tests/fixtures/crawl/` 的**受版本控制的副本**）。

---

## 一句提醒（给实施的人）

这块**最容易被做成"看起来能用"**：一个 `--dry-run` 打出"新增 0 / 未变 210,074"，
一个 `--from-raw` 把行写进去，`mm-info` 照样八行、`mm-verify` 照样说"没发现问题"。
它骗得过人的原因很具体——**它确实真的读完了 7 万份文件、真的比对过、真的写对了**。
而它骗人的地方是三个**不会报错**的项：

1. **对账的分母是"录制里能投影出什么"，不是"平台声明有多少"**。
   今天真库说"84 条回答"，全量录制说"51,957 个 id、平台声明 135.7 万条"。
   一个只数录制里的文件、不读 `paging` 的实现会给出一个**完全自洽且完全无信息**的对账。
   所以判据不能是"对账跑通了"，必须是"`only_listed == 43,536`"（B2）。
2. **"幂等"只在行集上成立**。重跑一次，行数、查询结果、`mm-stats` 的每个数都不变——
   而 `head` 前进、版本翻倍、**向量段多 616 条 dead 记录**（§2.4）。
   所以判据不能是"两次行数相同"，必须是"四个数（`head` / `version_records` /
   `vector_rows` / dead）一个都不动"（P-4）。
3. **`follower_count` 的 NULL 看起来像"没抓到"**。全量库 32,811 个抓过资料页的用户里
   **一个都没有**这个值，而"没抓到"这个解释**在切片上是真的**（39/39）。
   所以判据不能是"这个库有 `follower_count` 这一列"，必须是"**7,473 个用户的值在装完之后
   仍然在**"（A1）——那个数只在全量语料上出现，在 324 份的切片上**一例都没有**。

还有两个更狡猾的：

4. **用 `len(rows)` 反推漏斗**。五层恒等，是一条第 5 类恒真形态
   （"断言取的值在正确/错误实现下相同"）。`read` 必须是循环里真的数过的（A6）。
5. **把 `--dry-run` 当成"真跑之前的一个打印"**。若它走的是另一条分支（比如不读库、直接
   假设 `new = read`），那"先看后写"看到的就是**另一份东西**。判据是 B1：
   dry-run 与真跑的 `read/new/updated/unchanged` **逐项相同**。
