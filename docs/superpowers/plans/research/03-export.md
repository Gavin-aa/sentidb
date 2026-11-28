# 计划：导出与交付（研究工作面 03）

> **状态**：待实施。本文件先于代码落盘；设计与读数见 `docs/superpowers/specs/research/03-export.md`（下称「spec-03」）。
> **上位**：`00-brief.md`。新裁定 `D-89` / `D-90`（本计划 T-7 落）。
> ⚠️ 本文件**不写 `文件:行`**：定位用**函数名 / 常量名 / 语句原文**。
> ⚠️ 数字只许来自引擎 API 或 CLI 自己的计数；spec-03 §9 列了每个读数的探针脚本。

---

## 0. 总表

| # | Task | 一句话 | 依赖 |
|---|---|---|---|
| ① | **T-1** | 引擎补 `_ReadAtView.all_rows(kind)`：**按版本整表读**（A1–A5） | — |
| ② | **T-2** | `sentidb/export.py`：一次取数 + 变量字典 + 出处 + **唯一** CSV/JSONL writer（X1–X8） | T-1（`--at` 那条路） |
| ③ | **T-3** | `mm-export` CLI + **六处清单 48 → 49**（Y1–Y8） | T-2 |
| ④ | **T-4** | `Download` 响应类型 + `/db/export` 页（W1–W6） | T-2/T-3 |
| ⑤ | **T-5** | 收口既有两处：查询控制台的 `&format=csv` 与审计页的 `data:` URI；`mm-audit --category` 把 5 次扫收成 1 次（Z1–Z5） | T-4 |
| ⑥ | **T-6** | `scripts/mutation_research_export.py`（**31 真 + 1 canary**），`MUTATION_SCRIPT_COUNT` 51 → 52 | T-1…T-5 |
| ⑦ | **T-7** | `D-89` / `D-90` + `migration/README.md` §8 的 48 → 49 + 完成报告 | 全部 |

**横切规则（一次都不许破）**

1. **每加一条 `mm-*`，同一个 Task 里同步六处清单**——`add_parser` 计数 / `set_defaults(handler)` / `main()` 的「缺少子命令（可用：…）」/ 模块 docstring 的中文数字 / `epilog` 两段 / `tests/test_cli.py` 的 `names` 与 `without_embedding` 两份手写清单。不改 ⇒ `test_the_subcommand_lists_agree_with_the_registry` 当场红。
2. **数字同源**：三件套里的每个数要么来自引擎属性、要么来自这一次真的发生了的 `HybridResult`；**不许**用 `len(rows)` 反推漏斗（spec-03 §3.4）。
3. **不许有二份实现**：CSV writer 一个、JSONL writer 一个、排序键一个（`cli._order_value`）、时间格式化一个（`cli._fmt_time`）、库身份一个（`appdb.store_id`）。谁想再写一份，先读 spec-03 §3.1 那张表。
4. **失败不留半成品**：落盘一律"临时文件 + `os.replace`"，失败时目标目录**零新文件、零 `.tmp`**。
5. **判据先看红**：每个 Task 的最后一步是"把该红的弄红一次"，见每 Task 的「先看红」。

---

## T-1 引擎：`_ReadAtView.all_rows(kind)`

**为什么必须先做这个**：spec-03 §2.5 实测——`read_at(head)` + 逐行 `get_row` 读 1756 行要 **10,875 ms**，而同一批数据 `all_rows` 只要 **43 ms**（**253×**）。原因是 `_ReadAtView.get_row` **从最新一行往回线性扫**（实测同一视图里：`user` 类首行 26.0 ms、末行 1.06 ms、中间 9.78 ms），全表导出是 O(N²)。没有批量口，"按版本交付一份数据集"在任何真实规模上都做不到（外推 50,000 行 ≈ 8 小时）。

**Files:** `src/sentidb/multimodel.py`、`tests/test_asof_all_rows.py`（新）

**步骤**

1. 在 `_ReadAtView` 上新增 `all_rows(self, kind) -> list[tuple[EntityKey, dict]]`。**只做一件事**：按 `row_id` 升序一次扫完，对每一行判一次可见性、解一次 JSON。
2. **复用的四处，一个都不许重写**：
   * `self._segment(kind)`（`create=False`，绝不 unlink `.del`）；
   * `self._committed_rows_of(kind, segment)`（"截到哪一行"的唯一实现）；
   * `store._born_seq_table_for_as_of(kind)`（store 级缓存表，不逐行 `row_born_seq()`）；
   * `_visible_at(born_seq, segment.death_seq_of(row_id), self.seq)`（**全仓唯一的可见性比较**），以及 `store._check_row_segment_shape(...)` 那道形状门（段文件没了 ⇒ `Corrupt`，不是空）。
3. 顺序 = `row_id` 升序，与 `MultiModelStore.all_rows(kind)` **同一个顺序**（那是"逐条相同"的前提）。
4. **不给 `MultiModelStore` 加同名口**（`D-08` 的纪律：`all_rows` 在 store 上只有一个，`as_of` 那条只活在视图里）。
5. 更新 `read_at` 的 docstring：「视图的三个口」改成「四个口」，并写明第四个**只在导出这一条路上用**。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **A1** | 同一库、`seq = store.head`：`read_at(seq).all_rows(k)` 与 `all_rows(k)` **逐条相同**（`EntityKey` 与行内容、顺序都相同），每个 kind 都断一遍（含 `comment` 这种 0 行的） | 顺序按 `src_id` 而非 row_id、漏解某个 kind、0 行 kind 抛异常 |
| **A2** | **一次解码**：spy 计数 `_row_payload_from_blob` 的调用数 == 可见行数（±0） | 有人用"逐行 `get_row`"实现它 ⇒ 调用数 ≈ N × 半程（这条判据把 O(N²) 的实现在**结构上**挡掉，不靠时间） |
| **A3** | **可见性语义**：造 3 条 answer（seq 前生 / seq 后生 / seq 后死），`read_at(中间那个 seq).all_rows("answer")` 恰好只含第一条 | 漏判死行 / 漏判 born ⇒ 数量不对 |
| **A4** | **段缺失是 `Corrupt` 不是空**：在提交点说有过行、但盘上删掉 `<kind>.rows` 之后调它 ⇒ `Corrupt`（不是 `[]`） | 不判形状门 ⇒ "已提交的行丢了"伪装成"那一刻什么都没有" |
| **A5** | `store.close()` 之后调 ⇒ `ValueError`（与 `get_row` 同一条：句柄归 store） | 视图活得比 store 久 ⇒ Windows 上删不掉目录 |

**变异锚点方向**（写进 T-6 的 `MEA*`）

* 可见性判断换成 `born_seq <= seq`（漏 `death_seq`）⇒ A3 红；
* 顺序改 `reversed` 或不排序 ⇒ A1 红；
* 用逐行 `get_row` 做等价实现（"偷懒的正确实现"）⇒ A2 红；
* 去掉形状门 ⇒ A4 红；
* 把 `as_of` 忽略、直接转发 `store.all_rows` ⇒ A3 红。

**完成标准**：A1–A5 绿；`tests/test_asof*` 既有判据全绿（`read_at` 的语义一个字没变）；真库读数写进完成报告（1756 行的耗时，与 43 ms 同量级）。

---

## T-2 `sentidb/export.py`：一次取数 + 三件套

**Files:** `src/sentidb/export.py`（新）、`tests/test_export_dataset.py`（新）

**模块面（写死，别在实施时改名）**

```python
@dataclass(frozen=True)
class ExportRequest:
    kinds: tuple[str, ...]
    columns: tuple[str, ...] | None     # None = 该 kind 的全部声明列，去掉 body_html
    with_html: bool
    fmt: str                            # "csv" | "jsonl"
    vectors: str                        # "none" | "text" | "f32b64"
    at: int | None                      # None = store.head
    limit: int
    offset: int
    workspace: str | None
    allow_missing: bool
    bom: bool
    max_bytes: int

def read_rows(store, request) -> tuple[list[tuple[str, EntityKey, dict]], list[dict]]
    """→ (rows, funnel)。rows 的每一项带它属于哪个 kind。**唯一的取数口**。"""

def build_codebook(rows, columns, *, kind) -> list[dict]   # 每列一行（spec-03 §3.4 ②）
def build_manifest(...) -> dict                          # spec-03 §3.4 ③
def render_csv(headers, rows, *, bom=True) -> bytes      # **全仓唯一的 CSV writer**
def render_jsonl(rows) -> bytes                          # **全仓唯一的 JSONL writer**
def write_bundle(out_dir, files: dict[str, bytes], *, force: bool) -> list[Path]
```

**步骤**

1. `read_rows` 按来源分支，但**只有三个分支、三条都落到同一个循环**：
   * `--kind`：`live_rows(kind) == 0` ⇒ 直接 0 行（**不调 `all_rows`**：`_rows_of` 是 `create=not p.exists()`，会在盘上懒建 0 字节段文件——`mm-info` 的 R3 同一个洞）；否则走 `all_rows`（当前版）或 `read_at(at).all_rows`（某一版）。
   * `--from-query`：`querylang.parse_query` → `Query.run(store)` → `list(result)`；漏斗直接用 `result.plan.m_rows` / `result.plan.n_live` / `result.work["vector_scored"]` / `result.work["graph_nodes"]` / `len(result)`；工作区过滤复用 `cli._mm_workspace_view` + `cli._filter_to_workspace`，**丢几条要自己记账**（那个函数只在"全丢"时才吭声）。
   * `--from-ids`：逐个 `get_row`（**一次一条是对的**：名单本来就是一条条给的），`None` ⇒ 进 `missing`。
2. `columns` 的解析：`--columns` 给的顺序就是表头的顺序；未知列 ⇒ 抛 `UsageError`（`main()` 打成 3），**消息列出该 kind 的列**。`src_id` 与 `kind` 是恒在列（`kind` 排在 `src_id` 前，与 JSONL 同序）。
3. `render_csv`：`csv.writer(f, lineterminator="\r\n")` 的**默认引用策略**（最小引用）+ 可选 BOM。**不许**传 `QUOTE_ALL`（现在是 `query._csv_cell` 的全引用 + `\r\n` 与 `time_ops._audit_csv` 的最小引用 + `\n` 两种方言，spec-03 §3.4 ①）。
4. `render_jsonl`：`json.dumps(..., ensure_ascii=False, sort_keys=True)`，一行一条。
5. `build_codebook`：每个 kind × 每列一行；三态计数逐行数；`unit` 按 `created_at` / `updated_at` / `*_count` / `is_*` / `src_id` / 其余文本这六条**规则**推（不写死列名表——`schema.json` 加了列不该让 codebook 漏行）；`note` 按 spec-03 §3.4 ② 那 6 条规则生成。
6. `build_manifest`：`store_id` 走 `appdb.store_id`、`head` 走 `store.head`、`vector_dim` 走 `store.vector_space_dim`、`embedding` 走 `store.embedding_recorded`、版本走 `sentidb.__version__`。**一次都不许调 `mm-stats`**（它的 `--json` 是 1,070,619 B / 209 ms）。
7. `write_bundle`：先拼内存、过 `max_bytes` 闸、再 `tempfile` + `os.replace`；同名已存在且没 `force` ⇒ `UsageError` 并列出是哪几个；`force` 只覆盖**本命令会写的那几个文件名**，目录里别的东西一个字节都不动。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **X1** | **三态可分**（spec-03 E6）：夹具三列（全 `null` / 有缺键 / 有空串）。JSONL 里分别是 `null`、**键不存在**、`""`；codebook 的 `n_null`/`n_absent`/`n_blank` 各自对上 | writer 把 `None` 与 `""` 都写 `""`；codebook 用 `row.get(c)` 统一计数（三态被压成一个数，而"缺失率"这个词会让读者不去怀疑） |
| **X2** | **CSV 往返**（E1）：夹具含多行正文 + 逗号 + `"` + 空值；`csv.reader` 读回记录数 == 记录数、每行 == 列数、多行正文的**第 2 行内容在同一个单元格里** | writer 用 `\n` 当终止符却不引用；或把正文的 `\n` 换成空格 |
| **X3** | **方言唯一**（E2）：`render_csv` 对"整表导出"与"审计导出"两种调用产出的换行符与引用形态一致；含逗号与不含逗号的格子被读成同样列数 | 有人另写一个 writer；或把 `QUOTE_ALL` 写死 |
| **X4** | **codebook 的 6 条 note 规则**：每条规则一个夹具，逐条比那一句人话（全 null / 有缺键 / 空串 ≥30% / mixed / all_null / 无条件） | 把 `n_null == n_rows` 写成 `> 0` ⇒ 全 null 那句会打到普通列上；规则少一条 ⇒ 那一行的 note 是空 |
| **X5** | **字节闸**（E11）：`max_bytes=1000` 在 1.25 MB 的库上 ⇒ `UsageError`、消息含"要写 N 字节 / 上限 1000"、**目标目录零文件、零 `.tmp`** | 先写盘后算大小；失败留临时文件 |
| **X6** | **零行不建段**（E9）：`kind="comment"`（真库 0 行）⇒ 导出 0 行、三件套照写、**盘上不多出 `comment.rows`** | 不判 `live_rows == 0` 就调 `all_rows` |
| **X7** | **排序键复用**：两个 id `999` 与 `1001` ⇒ `999` 在前（数字序）；`user` 的 32 位 hex 与数字混排时"数字在前、字符串在后"且稳定 | 用 `str` 排序 ⇒ `1001` 排到 `999` 前面 |
| **X8** | **时间列双写**：`created_at` 保留 epoch int，`created_at_sh` 是 `cli._fmt_time` 的形态（含 `+08:00`）；**不许**自己 `strftime` | 少了 `+08:00` ⇒ 同一个串会被读成 UTC，差 8 小时且没有任何判据会红（所以要专门钉） |

**变异锚点方向**（`MX*`）

* 三态合一 ⇒ X1；codebook 用 `row.get` ⇒ X1；
* writer 换 `\n` 或不引用 ⇒ X2；全引用 ⇒ X3；
* note 规则 `==` 改 `>` ⇒ X4；
* 先写后判 ⇒ X5；写 0 行也 `all_rows` ⇒ X6；`str()` 排序 ⇒ X7；自己去 `strftime` ⇒ X8。

**完成标准**：X1–X8 绿；`export.py` 里 `csv.writer` 只出现 **1 次**、`json.dumps` 只出现 **1 次**（`grep` 数得出）。

---

## T-3 `mm-export`：CLI + 六处清单 48 → 49

**Files:** `src/sentidb/cli.py`、`tests/test_mm_export.py`（新）、`tests/test_cli.py`、`tests/test_authz.py`

**步骤**

1. `_cmd_mm_export(args)`：参数校验 → 来源三选一（不给或给两个 ⇒ 3）→ `_open_mm_store(args)`（**唯一库打开入口**，含登录后的模型校验）→ `export.read_rows` → 人读摘要（spec-03 §3.3 那种 6 行）→ `export.write_bundle`。
2. 参数表按 spec-03 §3.3；`--embedding` **在表里**但只有 `--from-query` 读它（与 `mm-vector` 只有 `--similar` 要它同一格）。
3. 退出码：3 = 用法/参数/未知列/`--at > head`/字节闸/同名文件；1 = 引擎 `ValueError` 之外的失败；2/4 由开库与引擎给。
4. **六处清单 48 → 49**：

   | 处 | 怎么改 |
   |---|---|
   | ① `add_parser` | `p_export = sub.add_parser("mm-export", …)` |
   | ② `set_defaults(handler=_cmd_mm_export)` | 一处 |
   | ③ `main()` 的「缺少子命令（可用：…）」 | **从解析器算**（`_subcommand_names`），只验证 49 个名字都在 |
   | ④ 模块 docstring | 「四十八个子命令」→「**四十九个**」；`mm-export` 归"需要 Embedding"那一档，写明**只有 `--from-query` 要它** |
   | ⑤ `epilog` 两段 | 「三十一条 `mm-*`」→「**三十二条**」；名字加进"有 `--embedding`"那段 |
   | ⑥ `tests/test_cli.py` | `names` **+1**；`without_embedding` **38 项不动**（参数表里有 `--embedding` ⇒ 不进清单，先例是 `mm-vector`） |
5. `tests/test_authz.py`：未登录清单 **+1**（`mm-export` 要 `--store` 与 `--out`）；`MM_WITHOUT_CORPUS` **不加**（`--store` 必填）。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **Y1** | **`--at` 钉死版本**（E4）：导出（`at=head`）→ 提交一条新行 → 再 `at=旧head` ⇒ 两份数据文件 sha256 相同；`at=新head` ⇒ 不同 | 导出走 `all_rows`（永远读当前）而忽略 `at` |
| **Y2** | **`--at head` 与不给 `--at` 逐字节相同**（E5），且 `--at` 越界 ⇒ **3**、消息带真实 `head` | 越界落到引擎的 `ValueError` 之外；或悄悄夹到 `head` |
| **Y3** | **`--from-ids` 部分失败**（E8）：5 个 id 里 3 有 2 无 ⇒ 默认 **3**、**目标目录零文件**、消息列出**两个** id；`--allow-missing` ⇒ **0**、3 行、manifest `missing.ids` 恰好那两个 | 默认吞掉缺失（0 + 3 行）⇒ 少了 2 条却看不出来 |
| **Y4** | **墓碑当缺失**（E7）：名单里含墓碑 id ⇒ 默认进 `missing`（不是导成一行空） | `get_row(...) is None` 不判 |
| **Y5** | **`--at 0`**（E10）：`head > 0` 的库 ⇒ **0**、0 行、一行警告、manifest `as_of: 0` | 把 `0` 当"没给" |
| **Y6** | **列选择**（E12）：`--columns src_id,body_text` ⇒ 表头恰好两列且顺序如给出；`--columns nosuch` ⇒ **3** 并列出该 kind 的列 | 静默忽略未知列 |
| **Y7** | **`--force` 不动别人**：目标目录里先放一个 `我的稿子.md`，`--force` 之后它**还在**、内容不变 | 有人把 `--force` 写成 `rmtree`（那是 `mm-snapshot` 的语义，不是导出） |
| **Y8** | **六处清单**（E20）：49 / 32 条 `mm-*` / 「四十九个」/「三十二条」/ `names` 49 / `without_embedding` 38 | 漏一处 ⇒ 既有判据当场红 |

**变异锚点方向**（`MY*`）：默认吞缺失 ⇒ Y3；`0` 当没给 ⇒ Y5；未知列静默 ⇒ Y6；`--force` 清空目录 ⇒ Y7；六处里任一处不改 ⇒ Y8。

**完成标准**：Y1–Y8 绿；`python -m sentidb.cli --help` 的 epilog 与 docstring 里的数字对得上；`test_the_subcommand_lists_agree_with_the_registry` 绿。

---

## T-4 网页：`Download` 响应类型 + `/db/export`

**Files:** `src/sentidb/webpages/__init__.py`、`src/sentidb/web_mm.py`、`src/sentidb/webpages/export.py`（新）、`tests/test_web_export_page.py`（新）

**步骤**

1. `webpages/__init__.py` 加

   ```python
   class Download:
       """页面想返回一个**文件**而不是一页 HTML。"""
       __slots__ = ("body", "content_type", "filename", "status")
   ```

   并把 `PageSpec.render` 的返回类型标注成 `tuple[bytes, int] | Download`。
2. `web_mm.WebMM.render` 的返回类型同样放宽；`_handler` 里**唯一那一处** `body, status = self.server.app.render(parsed.path, params)` 后加一支 `if isinstance(body, Download): self._send_download(body); return`。
3. `_send_download`：走 `_send` 的同一套头（`Content-Length` 按**字节**、`no-store`）+ `Content-Disposition: attachment; filename*=UTF-8''<percent-encoded>`。**别复制一份 `_send`**：`_send` 加一个 `extra_headers` 参数，两处共用"字节数不是字符数 + no-store"那两行。
4. `webpages/export.py`：三屏（来源 / 列与向量 / 漏斗与下载），`@page("/db/export", "db-export", admin=True)`。页面**只放计数与列名**，不放 base64、不放数据行。
5. 下载：`?do=download&format=csv|jsonl` 与 `?do=download&which=codebook|manifest|query`，一律 `Download`，内容由 `export` 模块产出（**页面不拼 CSV**）。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **W1** | **响应头**（E17）：`/db/export?do=download&format=csv` 的 `Content-Type` 是 `text/csv; charset=utf-8`、有 `Content-Disposition`（含 `attachment`）、body 首行是 CSV 表头 | 返回 2-tuple ⇒ 仍是 `text/html` |
| **W2** | **页面不内联数据**（E17）：页面 HTML 里**不含** `data:text/csv`，也不含任何 CSV 行（用一条特征正文去 `in` 断言） | 有人又把 CSV 放回 `href` |
| **W3** | **页面与 CLI 同源**（E18）：同一参数下页面下到的 CSV 与 `mm-export` 写的**逐字节相同** | 页面自己拼一份 |
| **W4** | **25 个既有页面不改**：`webpages.load()` 后 `FAILED` 为空，且既有页面的返回值仍是 2-tuple（`test_web_registry` / `test_web_ui` 全绿） | 把 `render` 的签名改成强制 3-tuple ⇒ 25 页一起红 |
| **W5** | **漏斗先看再下**：页面在"下载"之前就展示五层数（活行/墓碑/区过滤/limit/导出），且与下载到的 manifest 里的 `funnel` **逐项相等** | 页面自己算一遍（两份真值迟早不一致） |
| **W6** | **超大下载不崩**：`--with-html` 全库（1.6 MB 量级）下载 ⇒ 200、`Content-Length` 与 body 字节数相等 | 用字符数当 `Content-Length`（中文响应会"声明比实际多"，客户端按声明读就挂住） |

**变异锚点方向**（`MW*`）：返回 2-tuple ⇒ W1；页面拼 CSV ⇒ W3；`_send_download` 不写 `Content-Disposition` ⇒ W1；`Content-Length` 用 `len(str)` ⇒ W6；页面自己算漏斗 ⇒ W5。

**网页落点（成品长什么样）**

```
/db/export
┌ ① 从哪来 ────────────────────────────────┐
│ ○ 整表     ☑ answer  ☑ pin  ☐ user …     │
│ ○ 一条语句 [FIND answer FOLLOWING "…"]   │
│ ○ 一列编号 [粘贴，每行一个]               │
└──────────────────────────────────────────┘
┌ ② 要哪些列 ──────────────────────────────┐
│ ☑ src_id ☑ body_text ☑ created_at …      │
│ ☐ body_html（全库 +514,197 字节）         │
│ 向量：○ 不带 ○ 文本(3.0 MB) ○ f32(1.7 MB) │
└──────────────────────────────────────────┘
┌ ③ 先看清，再下载 ────────────────────────┐
│ 活行 84 → 墓碑 0 → 区过滤 0 → 导出 84     │
│ AS OF 2（head 2）  store 35925e8f8a17     │
│ [下载数据] [下载变量字典] [下载出处]       │
└──────────────────────────────────────────┘
```

**完成标准**：W1–W6 绿；`/db/export` 在数据库视角侧栏可见（`test_web_coverage` 的分母跟着动 —— 若该轮已收口就登记豁免，**不许**悄悄改 `>=`）。

---

## T-5 收口既有两处

**Files:** `src/sentidb/webpages/query.py`、`src/sentidb/webpages/time_ops.py`、`src/sentidb/cli.py`、`src/sentidb/appdb.py`、`tests/test_web_query.py`、`tests/test_web_time_ops.py`

**步骤**

1. **查询控制台**：`_export_block` 的链接改成 `/db/export?from=query&statement=…`，按钮文案从"下载 CSV"改成"把这次结果做成数据集"；**删掉** `_wants_run` 里的 `format == "csv"` 那一支与 5 处 `if params.get("format") == "csv": return "", _csv_text(...)`；删掉 `_csv_cell` / `_csv_text` / `_csv_filename`（搬进 `export` 的 `render_csv`，只留一份）。
2. **审计页**：`?do=export` 改成返回 `Download`（正文由 `export.render_csv` 产出），文件名沿用 `审计-<stamp>（上海时间）.csv`；`_audit_csv` 保留"时间双写"两列（`时间（上海）` / `原始记录（世界时）`），writer 换成 `export.render_csv`。
3. **`mm-audit --category write|admin`**：`appdb.read_audit` 的 `cmd` 参数从 `str` 收成 `Sequence[str]`（内部 OR，仍是全表扫但**只扫一遍**）；`_audit_fetch` 从"5 次/4 次调用"收成 **1 次**。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **Z1** | **控制台不再有第二份 CSV**：`webpages/query.py` 里 `grep` 不到 `csv.`；`&format=csv` 不再触发出一次查询（spy `cli.main` 调用数在导出请求里为 **0**） | 留着 `format == "csv"` 那一支 ⇒ 导出又变成"第二次执行查询" |
| **Z2** | **既有判据改指向而非删除**：`tests/test_web_query.py` 的 `test_console_export_is_the_same_data_as_the_table`（docstring 里叫 `console_export_same_data`，现在断的是 `"得分","类型","编号","摘要"` 这份全引用表头）改成断"链接指向 `/db/export`"，并新增一条"页面下到的 CSV 与 `mm-export` 同源"（= W3 的那条，换个入口） | 直接把用例删掉 ⇒ 判据数量掉了（这是"看起来收口"的典型） |
| **Z3** | **审计页无 base64**（E17）：`?do=export` 的响应 `Content-Type` 是 `text/csv`、有 `Content-Disposition`；页面 HTML 里不含 `data:text/csv` | 仍拼 `href` |
| **Z4** | **审计导出收成一次**（E19）：`--category write` 只发起 **1 次** `mm-audit` 调用（spy），取回行 == 5 个前缀的并集（去重后）；真库/20k 副本上耗时从 325 ms 降到"1 次全表扫"量级（读数记进完成报告，**不写进判据**） | 仍发 5 次 |
| **Z5** | **审计 CSV 的列不变**：表头那 8 列与现在**逐字相同**（`时间（上海）` / `原始记录（世界时）` / `谁` / `操作` / `对象类型` / `对象编号` / `影响的行数` / `原始说明`） | 顺手改了列名/列序 ⇒ 下游的既有脚本全断 |

**变异锚点方向**（`MZ*`）：审计页仍塞 base64 ⇒ Z3；`--category` 只取第一个前缀 ⇒ Z4（并集会少）；`read_audit` 收 `Sequence` 之后仍循环调 5 次 ⇒ Z4；改列名 ⇒ Z5。

**完成标准**：Z1–Z5 绿；`webpages/query.py` 与 `webpages/time_ops.py` 里都不再有 `csv` 模块的直接使用（`grep` 数得出）。

---

## T-6 变异脚本与"全杀"测量

**Files:** `scripts/mutation_research_export.py`（新）、`tests/test_mutation_anchors.py`（`MUTATION_SCRIPT_COUNT` 51 → 52）

**面与数量（31 真变异 + 1 反向 canary = 32 条）**

| 面 | 条数 | 钉的是 |
|---|---|---|
| **MEA**（T-1 引擎） | 5 | 可见性、顺序、O(N²) 的等价实现、形状门、store 关闭后 |
| **MX**（T-2 库） | 11 | 三态、CSV 方言、往返、note 规则 ×3、字节闸、零行建段、排序键、时间双写、writer 唯一性 |
| **MY**（T-3 CLI） | 8 | `--at`、越界、缺失默认、墓碑、`--at 0`、未知列、`--force`、六处漏一处 |
| **MW**（T-4 网页） | 5 | 响应头、页面拼 CSV、`Content-Length`、页面自算漏斗、2-tuple 冒充 |
| **MZ**（T-5 收口） | 2 | 审计 base64、`--category` 少前缀 |
| **MXR01** | 1 | **反向 canary**（只加一句注释）必须存活 |

脚本**必须**继承既有三条纪律（`_scratch/clean_final/scripts/mutation_engine_export.py` 是先例）：每条变异体带唯一标记、先在子进程里 `import` 目标模块并从 `inspect.getsource` 确认标记在、打印 `sentidb.__file__`（必须是工作区那份）；`--check` 只核锚点不动字节；**反向 canary 必须活**。

**判据**

| # | 判据 | 红的样子 |
|---|---|---|
| **M1** | `--check` 退 0，且 `MUTATION_SCRIPT_COUNT` == 52 | 漏登记 ⇒ `test_mutation_anchors` 红 |
| **M2** | 31 条真变异**全部被杀**（每条至少让一条点名用例红） | 有一条"存活" ⇒ 那条判据不存在 |
| **M3** | `MXR01` **存活** | 它被杀 ⇒ "全杀"只是把所有东西弄红了，不证明任何判据存在 |

**完成标准**：三张表（真变异 × killed、canary × survived、每条变异对应的判据编号）写进完成报告。

---

## T-7 文档与裁定

**Files:** `DECISIONS.md`、`docs/superpowers/specs/migration/README.md`、完成报告（交接书末尾或独立一节）

1. **`D-89`（一级：改的是"交付"的定义）**：导出 = **三件套**（数据 / 变量字典 / 出处），不是"一个 CSV"。并明确**删掉**"再渲染一次"那条路（查询控制台的 `&format=csv`）：它交付的是屏幕的截图，实测正文交付率 **2.09%**（35 条命中、1,176 / 56,172 字），且表头在 4 个导出点里已经是 2 种写法。
2. **`D-90`（一级：改的是引擎面）**：新增 `_ReadAtView.all_rows(kind)`。这不是"多一个便利方法"——**"按版本整表读"这个操作今天不存在**，而"可复现的交付"必须钉住提交点。实测依据：逐行 `get_row` 读 1756 行 10,875 ms vs `all_rows` 43 ms（253×），且单次 `get_row` 是反向线性扫（同类首行 26.0 ms / 末行 1.06 ms）。`D-08`（不扩引擎面）不冲突：扩的是**视图**上那个本来就缺的口，不是 store 上的同名口。
3. 两条都按既有规矩**主表 + 分级表各登记一次**。⚠️ **号是暂定的**：同一轮的 01（`D-89`）与 04（`D-89`）两册也各自提了同一个号，而 `DECISIONS.md` 的号是全局的 ⇒ **由总纲一次性分配**，本篇顺延或前移时正文引用同步改号（`grep D-89` / `grep D-90` 在这两个文件里应当只剩一处说明与两处正文引用）。
4. `migration/README.md` §8 的「六处清单 41 → 48」那一段：**48 → 49**，并把 `mm-export` 归到"有 `--embedding`（只有 `--from-query` 用）"那一档。
5. 完成报告必须含 spec-03 §6.4 那条**诚实边界**：真库 `workspace` / `member` / `audit` 都是 **0 行**，所以区过滤、审计导出、审批这三条路**从没被真数据走过**；本轮判据只能证明它们**没坏**，不能证明它们**在真实使用下对**。**不许**用"实测通过"含混过去。

**判据**：`D-89` / `D-90` 在主表与分级表各出现一次；`test_doc_references` 绿；`migration/README.md` 里的数与本计划的数一致。

---

## 完成标准（全轮）

1. T-1…T-7 的判据全绿；**每一条判据都有一次"见过它红"**（T-6 的三张表是证据）。
2. `python -m pytest` 全量绿；`scripts/mutation_*.py` 的 52 个脚本 `--check` 全退 0。
3. 三件套在真库上产出一次，读数是：`--kind answer` → JSONL **312,115 B**（12 列、不含 `body_html`）、sha256 前 16 位 `05d5f8d21f6de270`；`--with-html` 后全库 **1,600,858 B** vs 不带 **1,086,661 B**。**这三个数必须与 spec-03 §1.3 对得上**（对不上说明实施时改了列集，要说明为什么）。
4. `webpages/query.py` 与 `webpages/time_ops.py` 里 `csv` 模块的直接使用 **0 处**；`export.py` 里 `csv.writer` **1 处**、`json.dumps` **1 处**。
5. 干净副本可跑：`git archive` 出来的树 + 一个空 `_scratch` ⇒ 单测全绿（不许依赖工作区里的中间产物）。

---

## 一句提醒（给实施的人）

这块**最容易被做成"看起来能用"**：一个表头 + 几行数据 + 一个下载按钮，它打得开、看得出对，而正文在多行处被截断（真库实测那次 35 条命中只交付了 **2.09%** 的字符）、没有 `as_of`、三种空压成了一个空——**这三件事都不会报错**。所以判据一律钉在可观测的硬线上：**多行正文的第 2 行在同一个单元格里**（X2）、**提交一条新行之后 `--at 旧head` 仍逐字节相同**（Y1）、**三种空各有一个计数**（X1）、**响应的 `Content-Type` 是 `text/csv` 且有 `Content-Disposition`**（W1）。"点了能下"不是判据，"文件里有正文"也不是。
